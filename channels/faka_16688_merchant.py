# -*- coding: utf-8 -*-
"""16688 卡网商家后台 (/merchantApi/*) 统一货架运维客户端（支持建品、改价、急停下架、自动补兑换码）。"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import time
from typing import Any, Mapping, Optional, Sequence
from urllib.parse import urlsplit

from supply.base import clean_text
from supply.faka_16688 import (
    FAKA_16688_DEFAULT_BASE_URL,
    _load_faka_16688_source_config,
    extract_faka_16688_credentials_headless,
    normalize_faka_16688_token,
)

from channels.base import ChannelClient, sanitize_card_lines
from channels.schema import (
    ChannelApiError,
    ChannelAuthError,
    ChannelCardBatchResult,
    ChannelCardItem,
    ChannelCardStockPage,
    ChannelCategory,
    ChannelGoods,
    ChannelGoodsSpec,
    ChannelHealthResult,
    ChannelNotFoundError,
    ChannelStatusResult,
    ChannelValidationError,
)

logger = logging.getLogger("virtual_shop.channels.faka_16688")

FAKA_16688_OPENAPI_DEFAULT_GATEWAY = "https://www.16688.com.cn/openApi"

_CARD_STATUS_FILTER_MAP: dict[str, int] = {
    "unsold": 0,
    "sold": 1,
    "invalid": 3,
    "expired": 4,
}
_CARD_ITEM_STATUS_LABELS: dict[int, str] = {
    0: "unsold",
    1: "locked",
    2: "sold",
    3: "invalid",
    4: "expired",
}


def _to_int(val: Any, default: Optional[int] = None) -> Optional[int]:
    if val is None or val == "":
        return default
    try:
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _to_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _normalize_sign_value(value: Any) -> Any:
    """复刻 16688 Open API 文档 PHP `normalize_sign_value` 规范化规则。"""
    if isinstance(value, list):
        return [_normalize_sign_value(item) for item in value]
    if isinstance(value, Mapping):
        return {str(k): _normalize_sign_value(value[k]) for k in sorted(value.keys(), key=str)}
    return value


def _canonical_sign_value(value: Any) -> str:
    """复刻 16688 Open API 文档 PHP `canonical_value`（含 `10.0 -> "10"` 标量一致化）。"""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, Mapping)):
        return json.dumps(_normalize_sign_value(value), ensure_ascii=False, separators=(",", ":"))
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def sign_16688_openapi_params(
    controller: str,
    action: str,
    params: Mapping[str, Any],
    secret: str,
    *,
    method: str = "POST",
) -> str:
    """按 16688 Open API 官方文档生成 HMAC-SHA256 十六进制签名（保留作平台恢复探测诊断用）。"""
    clean_params = {str(k): v for k, v in params.items() if str(k) != "sign"}
    parts = [f"{k}={_canonical_sign_value(clean_params[k])}" for k in sorted(clean_params.keys())]
    plain = f"{method.strip().upper()}\n{controller.strip().lower()}\n{action.strip().lower()}\n" + "&".join(parts)
    return hmac.new(str(secret).encode("utf-8"), plain.encode("utf-8"), hashlib.sha256).hexdigest()


class Faka16688MerchantChannel(ChannelClient):
    """
    16688 商家后台 (`/merchantApi/*`) 货架运维客户端。
    注：2026-12-07 实测 16688 `/openApi/*` 全站停运，因此本客户端统一走已实测稳定的 `/merchantApi/*`。
    """

    platform = "faka_16688"

    def __init__(
        self,
        *,
        token: Optional[str] = None,
        cookie: Optional[str] = None,
        device_key: Optional[str] = None,
        visitor_key: Optional[str] = None,
        base_url: Optional[str] = None,
        profile_dir: Optional[str] = None,
        http_client: Optional[Any] = None,
        request_interval_seconds: float = 0.4,
        timeout: float = 15.0,
        use_proxy: bool = False,
        auto_refresh_auth: bool = False,
    ) -> None:
        cfg = _load_faka_16688_source_config() if any(
            v is None for v in (token, cookie, device_key, visitor_key, base_url, profile_dir)
        ) else {}

        raw_tok = cfg.get("token", "") if token is None else token
        self.token = normalize_faka_16688_token(raw_tok)
        self.cookie = str((cfg.get("cookie", "") if cookie is None else cookie) or "").strip()
        self.device_key = str((cfg.get("device_key", "") if device_key is None else device_key) or "").strip()
        self.visitor_key = str((cfg.get("visitor_key", "") if visitor_key is None else visitor_key) or "").strip()
        self.profile_dir = str((cfg.get("profile_dir", "") if profile_dir is None else profile_dir) or "").strip()

        resolved_base = (base_url if base_url is not None else cfg.get("base_url")) or FAKA_16688_DEFAULT_BASE_URL
        super().__init__(
            base_url=str(resolved_base),
            http_client=http_client,
            request_interval_seconds=request_interval_seconds,
            timeout=timeout,
            use_proxy=use_proxy,
            auto_refresh_auth=auto_refresh_auth,
        )

    def _has_credentials(self) -> bool:
        return bool(self.token or self.cookie)

    def _build_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json;charset=UTF-8",
            "Origin": self.base_url,
            "Referer": f"{self.base_url}/merchant/goods/list",
        }
        if self.token:
            headers["Merchant-Token"] = self.token
        if self.device_key:
            headers["device-key"] = self.device_key
        if self.visitor_key:
            headers["visitor-key"] = self.visitor_key
        if self.cookie:
            headers["Cookie"] = self.cookie
        return headers

    def refresh_auth_headless(self) -> bool:
        res = extract_faka_16688_credentials_headless(
            profile_dir=self.profile_dir or None,
            base_url=self.base_url,
            save_to_config=True,
            verify=True,
            use_proxy=self.use_proxy,
        )
        if not res.get("ok"):
            logger.warning("[faka_16688] 无头续签登录态失败: %s", res.get("error") or res.get("status"))
            return False
        self.token = normalize_faka_16688_token(res.get("token"))
        self.cookie = str(res.get("cookie") or "").strip()
        self.device_key = str(res.get("device_key") or self.device_key).strip()
        self.visitor_key = str(res.get("visitor_key") or self.visitor_key).strip()
        return bool(self.token or self.cookie)

    def verify_auth(self) -> ChannelHealthResult:
        try:
            self._post_envelope("/merchantApi/Auth/checkToken", {})
        except ChannelAuthError:
            raise
        except ChannelApiError as exc:
            raise ChannelAuthError(f"[faka_16688] Token 校验失败: {exc.msg}") from exc

        info_body = self._post_envelope("/merchantApi/Auth/merchantInfo", {})
        info = info_body.get("data") if isinstance(info_body.get("data"), Mapping) else {}
        merchant_no = clean_text(info.get("merchant_no"))
        auth_obj = info.get("auth") if isinstance(info.get("auth"), Mapping) else {}
        # 严格脱敏：绝不拷贝 realname / realcard / contact_mobile 等个人实名信息
        return ChannelHealthResult(
            platform=self.platform,
            ok=True,
            merchant_id=merchant_no,
            auth_valid=True,
            detail=f"商户 {merchant_no or '-'} 登录态在线",
            extra={
                "auth_status": _to_int(auth_obj.get("auth_status")),
                "auth_type": _to_int(auth_obj.get("auth_type")),
            },
        )

    def probe_openapi_status(
        self,
        *,
        app_id: str = "",
        secret: str = "",
        gateway: str = FAKA_16688_OPENAPI_DEFAULT_GATEWAY,
    ) -> dict[str, Any]:
        """只读探测 16688 `/openApi/merchant/balance` 是否恢复可用（未传凭证时先读后台 `/merchantApi/OpenApi/detail`）。"""
        aid = str(app_id or "").strip()
        sec = str(secret or "").strip()
        gw = str(gateway or FAKA_16688_OPENAPI_DEFAULT_GATEWAY).strip().rstrip("/")
        if not aid or not sec:
            detail_body = self._post_envelope("/merchantApi/OpenApi/detail", {})
            d = detail_body.get("data") if isinstance(detail_body.get("data"), Mapping) else {}
            aid = aid or str(d.get("app_id") or "").strip()
            sec = sec or str(d.get("secret") or "").strip()
            gw = str(d.get("gateway") or gw).strip().rstrip("/")
        if not aid or not sec:
            return {"available": False, "code": 0, "msg": "未配置 OpenAPI app_id/secret"}

        params: dict[str, Any] = {
            "app_id": aid,
            "timestamp": str(int(time.time())),
            "nonce": secrets.token_hex(12),
        }
        params["sign"] = sign_16688_openapi_params("merchant", "balance", params, sec)
        resp = self._client.post(
            f"{gw}/merchant/balance",
            use_proxy=self.use_proxy,
            headers={"Accept": "application/json", "Content-Type": "application/json;charset=UTF-8"},
            json_body=params,
            timeout=self.timeout,
        )
        if resp.error:
            return {"available": False, "code": None, "msg": str(resp.error)}
        try:
            body = json.loads(resp.text or "{}")
        except Exception:
            return {"available": False, "code": None, "msg": f"HTTP {resp.status_code} 非 JSON"}
        return {
            "available": body.get("code") == 1,
            "code": body.get("code"),
            "msg": clean_text(body.get("msg")),
        }

    def generate_cover(self, text: str) -> str:
        """调用 `/merchantApi/Common/cover` 自动生成 1080×1080 封面图 URL。"""
        label = clean_text(text)[:80]
        if not label:
            raise ChannelValidationError("生成文字封面的文本不能为空")
        body = self._post_envelope("/merchantApi/Common/cover", {"text": label})
        data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
        url = clean_text(data.get("url"))
        if not url:
            raise ChannelApiError("missing_cover_url", "Common/cover 未返回有效的 url", path="/merchantApi/Common/cover")
        return url

    def list_categories(self) -> list[ChannelCategory]:
        body = self._post_envelope("/merchantApi/GoodsCategory/list", {"page_no": 1, "page_size": 100})
        data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
        rows = data.get("list") if isinstance(data.get("list"), list) else []
        if not rows:
            opt_body = self._post_envelope("/merchantApi/GoodsCategory/options", {})
            opt_data = opt_body.get("data") if isinstance(opt_body.get("data"), Mapping) else {}
            rows = opt_data.get("list") if isinstance(opt_data.get("list"), list) else []
        out: list[ChannelCategory] = []
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            cid = clean_text(row.get("goods_category_no"))
            name = clean_text(row.get("name"))
            if not cid:
                continue
            out.append(
                ChannelCategory(
                    platform=self.platform,
                    category_id=cid,
                    name=name or cid,
                    status=_to_int(row.get("status"), default=1) or 0,
                    sort=_to_int(row.get("sort"), default=0) or 0,
                    raw=dict(row),
                )
            )
        return out

    def list_source_categories(self) -> list[dict[str, Any]]:
        """获取平台货源分类树（开启代理分销时必填 `source_category_id`）。"""
        body = self._post_envelope("/merchantApi/SourceCategory/tree", {})
        data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
        rows = data.get("list") if isinstance(data.get("list"), list) else []
        return [dict(r) for r in rows if isinstance(r, Mapping)]

    def _parse_goods(self, row: Mapping[str, Any]) -> ChannelGoods:
        goods_no = clean_text(row.get("goods_no"))
        cat_obj = row.get("category") if isinstance(row.get("category"), Mapping) else {}
        cat_id = clean_text(cat_obj.get("goods_category_no") or row.get("goods_category_no"))
        stock_obj = row.get("goodsStock") if isinstance(row.get("goodsStock"), Mapping) else {}
        stock_count = _to_int(stock_obj.get("available_quantity") if stock_obj else row.get("available_quantity"))
        parent_goods_id = _to_int(row.get("parent_goods_id"), default=0) or 0
        agent_status = 1 if _to_int(row.get("agent_status"), default=0) == 1 else 0
        agent_price = _to_float(row.get("agent_price"), default=0.0) if agent_status == 1 else None
        shop_url_item = f"{self.base_url}/goods/{goods_no}" if goods_no else ""
        return ChannelGoods(
            platform=self.platform,
            goods_id=goods_no,
            name=clean_text(row.get("name")),
            price=_to_float(row.get("price"), default=0.0),
            cost_price=_to_float(row.get("cost_price"), default=0.0),
            status=_to_int(row.get("status"), default=0) or 0,
            audit_status=_to_int(row.get("audit_status")),
            category_id=cat_id,
            image=clean_text(row.get("image")),
            stock_count=stock_count,
            agent_status=agent_status,
            agent_price=agent_price,
            is_proxy=parent_goods_id > 0,
            item_url=shop_url_item,
            raw=dict(row),
        )

    def list_goods(
        self,
        *,
        keywords: str = "",
        status: Optional[int] = None,
        page: int = 1,
        page_size: int = 20,
        self_only: bool = True,
    ) -> tuple[int, list[ChannelGoods]]:
        payload: dict[str, Any] = {
            "page_no": max(1, int(page or 1)),
            "page_size": max(1, min(100, int(page_size or 20))),
            "keywords": str(keywords or "").strip(),
        }
        if status in (0, 1):
            payload["status"] = int(status)
        body = self._post_envelope("/merchantApi/Goods/list", payload)
        data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
        rows = data.get("list") if isinstance(data.get("list"), list) else []
        items = [self._parse_goods(r) for r in rows if isinstance(r, Mapping)]
        if self_only:
            items = [item for item in items if not item.is_proxy]
        if status in (0, 1):
            items = [item for item in items if item.status == int(status)]
        total = _to_int(data.get("total"), default=len(items)) or 0
        return total, items

    def get_goods(self, goods_id: str) -> ChannelGoods:
        gid = str(goods_id or "").strip()
        if not gid:
            raise ChannelValidationError("16688 商品编号 goods_no 不能为空")
        body = self._post_envelope("/merchantApi/Goods/detail", {"goods_no": gid}, allow_not_found=True)
        data = body.get("data")
        if not isinstance(data, Mapping) or not clean_text(data.get("goods_no")):
            raise ChannelNotFoundError(f"[faka_16688] 商品不存在: {gid}")
        return self._parse_goods(data)

    def _build_goods_payload(self, spec: ChannelGoodsSpec, *, goods_no: str, image_url: str) -> dict[str, Any]:
        return {
            "goods_no": goods_no,
            "name": clean_text(spec.name),
            "image": image_url,
            "description": str(spec.description or ""),
            "goods_category_no": str(spec.category_id or "").strip(),
            "price": round(float(spec.price), 2),
            "cost_price": round(float(spec.cost_price), 2),
            "agent_status": int(spec.agent_status),
            "agent_price": round(float(spec.agent_price), 2) if int(spec.agent_status) == 1 else 0,
            "source_category_id": int(spec.source_category_id or 0) if int(spec.agent_status) == 1 else 0,
            "sort": int(spec.sort),
            "delivery_method": 1,
            "delivery_order": int(spec.delivery_order),
            "limit_quantity": int(spec.limit_quantity),
            "warning_stock_quantity": int(spec.warning_stock),
            "content": "",
            "instruction": str(spec.instruction or ""),
            "manual_instruction": "",
            "remark": str(spec.remark or ""),
            "fee_payer": int(spec.fee_payer),
        }

    def create_goods(self, spec: ChannelGoodsSpec) -> ChannelGoods:
        spec.validate(self.platform)
        image_url = clean_text(spec.image)
        if not image_url:
            image_url = self.generate_cover(spec.auto_cover_text or spec.name)

        payload = self._build_goods_payload(spec, goods_no="", image_url=image_url)
        body = self._post_envelope("/merchantApi/Goods/update", payload)
        data = body.get("data")
        goods_no = ""
        if isinstance(data, Mapping):
            goods_no = clean_text(data.get("goods_no"))

        if not goods_no:
            _, candidates = self.list_goods(keywords=clean_text(spec.name), page=1, page_size=20, self_only=True)
            exact = [g for g in candidates if g.name == clean_text(spec.name)]
            if exact:
                goods_no = exact[0].goods_id

        if not goods_no:
            raise ChannelApiError("missing_goods_no", "创建商品成功但未返回 goods_no", path="/merchantApi/Goods/update")

        latest = self.get_goods(goods_no)
        # Fail-Closed：保证创建后的最终线上状态严格符合 spec.status（默认 0 下架）
        if latest.status != int(spec.status):
            self.set_goods_status(goods_no, on_shelf=(int(spec.status) == 1), verify=True)
            latest = self.get_goods(goods_no)
        return latest

    def update_goods(self, goods_id: str, spec: ChannelGoodsSpec) -> ChannelGoods:
        gid = str(goods_id or "").strip()
        if not gid:
            raise ChannelValidationError("goods_id 不能为空")
        spec.validate(self.platform)

        existing = self.get_goods(gid)
        if existing.is_proxy:
            raise ChannelValidationError(f"[faka_16688] {gid} 为外部铺货商品，禁止用自营全量字段接口覆盖")

        image_url = clean_text(spec.image) or existing.image
        if not image_url:
            image_url = self.generate_cover(spec.auto_cover_text or spec.name)

        payload = self._build_goods_payload(spec, goods_no=gid, image_url=image_url)
        self._post_envelope("/merchantApi/Goods/update", payload)
        latest = self.get_goods(gid)
        if latest.status != int(spec.status):
            self.set_goods_status(gid, on_shelf=(int(spec.status) == 1), verify=True)
            latest = self.get_goods(gid)
        return latest

    def set_goods_status(self, goods_id: str, on_shelf: bool, *, verify: bool = True) -> ChannelStatusResult:
        gid = str(goods_id or "").strip()
        if not gid:
            raise ChannelValidationError("goods_id 不能为空")
        target_status = 1 if on_shelf else 0
        body = self._post_envelope(
            "/merchantApi/Goods/changeStatus",
            {"goods_no": gid, "status": target_status},
            allow_not_found=True,
        )
        verified = False
        actual_status = target_status
        if verify:
            latest = self.get_goods(gid)
            actual_status = latest.status
            if actual_status != target_status:
                raise ChannelApiError(
                    "status_mismatch",
                    f"商品 {gid} 目标状态={target_status}，但读回状态={actual_status}",
                    path="/merchantApi/Goods/changeStatus",
                )
            verified = True
        return ChannelStatusResult(
            platform=self.platform,
            goods_id=gid,
            status=actual_status,
            verified=verified,
            msg=clean_text(body.get("msg")),
            raw=body,
        )

    def delete_goods(self, goods_id: str) -> bool:
        gid = str(goods_id or "").strip()
        if not gid:
            raise ChannelValidationError("goods_id 不能为空")
        self._post_envelope("/merchantApi/Goods/delete", {"goods_no": gid}, allow_not_found=True)
        return True

    def add_cards(
        self,
        goods_id: str,
        cards: Sequence[str],
        *,
        first: bool = False,
        remove_repeat: bool = True,
        verify: bool = True,
    ) -> ChannelCardBatchResult:
        gid = str(goods_id or "").strip()
        if not gid:
            raise ChannelValidationError("goods_id 不能为空")
        clean_lines = sanitize_card_lines(cards)
        body = self._post_envelope(
            "/merchantApi/StockSecretBatch/add",
            {
                "goods_no": gid,
                "content": "\n".join(clean_lines),
                "split_type": 1,
                "first": 1 if first else 0,
                "remove_repeat": 1 if remove_repeat else 0,
                "expire_time": 0,
            },
            allow_not_found=True,
        )
        data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
        imported = _to_int(data.get("import_count") or data.get("success_count"))
        dup_cnt = _to_int(data.get("stock_dup_count") or data.get("duplicate_count"))
        avail = _to_int(data.get("available_quantity"))

        if verify or avail is None:
            latest = self.get_goods(gid)
            if latest.stock_count is not None:
                avail = latest.stock_count

        return ChannelCardBatchResult(
            platform=self.platform,
            goods_id=gid,
            requested_count=len(clean_lines),
            imported_count=imported,
            duplicate_count=dup_cnt,
            available_stock=avail,
            msg=clean_text(body.get("msg")),
            raw=body,
        )

    def list_cards(
        self,
        goods_id: str,
        *,
        status: Optional[str] = None,
        keywords: str = "",
        page: int = 1,
        page_size: int = 20,
    ) -> ChannelCardStockPage:
        gid = str(goods_id or "").strip()
        if not gid:
            raise ChannelValidationError("goods_id 不能为空")

        payload: dict[str, Any] = {
            "goods_no": gid,
            "page_no": max(1, int(page or 1)),
            "page_size": max(1, min(100, int(page_size or 20))),
            "keywords": str(keywords or "").strip(),
        }
        if status is not None and str(status).strip().lower() != "all":
            st_key = str(status).strip().lower()
            if st_key in _CARD_STATUS_FILTER_MAP:
                payload["status"] = _CARD_STATUS_FILTER_MAP[st_key]
            elif st_key.isdigit():
                payload["status"] = int(st_key)
            else:
                raise ChannelValidationError(f"不支持的卡密状态筛选: {status!r}")

        body = self._post_envelope("/merchantApi/StockSecret/list", payload, allow_not_found=True)
        data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
        rows = data.get("list") if isinstance(data.get("list"), list) else []

        stat_body = self._post_envelope("/merchantApi/StockSecret/statistics", {"goods_no": gid}, allow_not_found=True)
        stat_data = stat_body.get("data") if isinstance(stat_body.get("data"), Mapping) else {}

        items: list[ChannelCardItem] = []
        for r in rows:
            if not isinstance(r, Mapping):
                continue
            st_code = _to_int(r.get("status"))
            items.append(
                ChannelCardItem(
                    platform=self.platform,
                    goods_id=gid,
                    card_id=str(r.get("id") or ""),
                    content=str(r.get("secret") or r.get("secret_code") or r.get("content") or ""),
                    status_code=st_code,
                    status_label=_CARD_ITEM_STATUS_LABELS.get(st_code, "unknown") if st_code is not None else "unknown",
                    first=_to_int(r.get("first"), default=0) == 1,
                    order_no=clean_text(r.get("trade_no")),
                    raw=dict(r),
                )
            )

        return ChannelCardStockPage(
            platform=self.platform,
            goods_id=gid,
            total=_to_int(data.get("total"), default=len(items)) or 0,
            unsold_count=_to_int(stat_data.get("unsold")),
            sold_count=_to_int(stat_data.get("sold")),
            items=items,
            raw={"list_data": dict(data), "statistics": dict(stat_data)},
        )

    def clear_unsold_cards(self, goods_id: str, *, reason: str = "") -> dict[str, Any]:
        gid = str(goods_id or "").strip()
        if not gid:
            raise ChannelValidationError("goods_id 不能为空")
        body = self._post_envelope(
            "/merchantApi/StockSecret/batchInvalidateAll",
            {"goods_no": gid},
            allow_not_found=True,
        )
        page_info = self.list_cards(gid, status="unsold", page=1, page_size=1)
        remaining = page_info.unsold_count if page_info.unsold_count is not None else page_info.total
        if remaining and remaining > 0:
            raise ChannelApiError(
                "clear_incomplete",
                f"清空全部未售卡密后仍有 {remaining} 张剩余未售",
                path="/merchantApi/StockSecret/batchInvalidateAll",
            )
        return {
            "ok": True,
            "platform": self.platform,
            "goods_id": gid,
            "remaining_unsold": remaining or 0,
            "msg": clean_text(body.get("msg")),
            "reason": str(reason or "").strip(),
        }

    def invalidate_cards(self, goods_id: str, card_ids: Sequence[int | str], *, reason: str = "") -> dict[str, Any]:
        """按卡密 ID 精确作废指定未售卡密（每次最多 200 条）。"""
        gid = str(goods_id or "").strip()
        if not gid:
            raise ChannelValidationError("goods_id 不能为空")
        clean_ids: list[int] = []
        seen: set[int] = set()
        for raw_id in card_ids or ():
            val = _to_int(raw_id)
            if val is not None and val > 0 and val not in seen:
                seen.add(val)
                clean_ids.append(val)
        if not clean_ids:
            raise ChannelValidationError("待作废卡密 ids 不能为空")
        if len(clean_ids) > 200:
            raise ChannelValidationError("单次最多作废 200 张卡密")

        body = self._post_envelope(
            "/merchantApi/StockSecret/batchInvalidate",
            {"goods_no": gid, "ids": clean_ids, "invalid_reason": clean_text(reason)[:255]},
            allow_not_found=True,
        )
        return {"ok": True, "platform": self.platform, "goods_id": gid, "ids": clean_ids, "msg": clean_text(body.get("msg"))}
