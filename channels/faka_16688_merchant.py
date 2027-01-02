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
    ChannelChallengeError,
    ChannelCardBatchResult,
    ChannelCardItem,
    ChannelCardStockPage,
    ChannelCategory,
    ChannelComplaintItem,
    ChannelDockResult,
    ChannelGoods,
    ChannelGoodsSpec,
    ChannelHealthResult,
    ChannelNotFoundError,
    ChannelOrderItem,
    ChannelStatusResult,
    ChannelSupplyItem,
    ChannelValidationError,
    ChannelWalletOverview,
    infer_proxy_pricing_mode,
    resolve_proxy_pricing,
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
_ORDER_STATUS_LABELS: dict[int, str] = {
    0: "待支付",
    1: "待发货",
    2: "已关闭",
    3: "已退款",
    4: "已发货",
    5: "已完成",
}
_COMPLAINT_STATUS_LABELS: dict[int, str] = {
    0: "待处理",
    1: "平台介入中",
    2: "已完结",
    3: "已撤销",
}
_DELIVERY_METHOD_LABELS: dict[int, tuple[str, str]] = {
    1: ("card", "自动发卡"),
    2: ("resource", "内容直发"),
    3: ("manual", "人工发货"),
}


def _to_opt_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        num = float(val)
        return round(num, 4)
    except (TypeError, ValueError):
        return None


def _fmt_unix_ts(val: Any) -> str:
    ts = _to_int(val)
    if ts is None or ts <= 0:
        return ""
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))
    except Exception:
        return ""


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
            "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
            "Content-Type": "application/json;charset=UTF-8",
            "Origin": self.base_url,
            "Referer": f"{self.base_url}/merchant/goods/list",
            "Sec-Fetch-Site": "same-origin",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Dest": "empty",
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

    # ------------------------------------------------------------------
    # 高频经营：钱包概览 / 平台订单 / 售后投诉 / 货源实时采集 / 一键对接铺货
    # ------------------------------------------------------------------
    def get_wallet_and_overview(self) -> ChannelWalletOverview:
        wallet_body = self._post_envelope("/merchantApi/Wallet/info", {})
        w_data = wallet_body.get("data") if isinstance(wallet_body.get("data"), Mapping) else {}
        plat_w = w_data.get("platform") if isinstance(w_data.get("platform"), Mapping) else {}
        dep_w = w_data.get("deposit") if isinstance(w_data.get("deposit"), Mapping) else {}

        wp_data: dict[str, Any] = {}
        try:
            wp_body = self._post_envelope("/merchantApi/dashboard/workplace", {})
            if isinstance(wp_body.get("data"), Mapping):
                wp_data = dict(wp_body["data"])
        except ChannelChallengeError:
            raise
        except Exception as exc:
            logger.debug("[faka_16688] workplace 读取降级跳过: %s", exc)

        topbar = wp_data.get("topbar") if isinstance(wp_data.get("topbar"), Mapping) else {}
        stats = wp_data.get("statistics") if isinstance(wp_data.get("statistics"), Mapping) else {}

        avail = _to_opt_float(plat_w.get("available_money"))
        if avail is None:
            avail = _to_opt_float(topbar.get("platform_money"))
        freeze = _to_opt_float(plat_w.get("freeze_money"))
        if freeze is None:
            freeze = _to_opt_float(topbar.get("unfreeze_amount"))

        return ChannelWalletOverview(
            platform=self.platform,
            available_money=round(avail, 2) if avail is not None else None,
            freeze_money=round(freeze, 2) if freeze is not None else None,
            deposit_money=_to_opt_float(dep_w.get("available_money")),
            today_amount=_to_opt_float(stats.get("today_amount")),
            today_count=_to_int(stats.get("today_count")),
            yesterday_amount=_to_opt_float(stats.get("yesterday_amount")),
            yesterday_count=_to_int(stats.get("yesterday_count")),
            pending_orders=_to_int(topbar.get("order_pending_count"), default=0) or 0,
            pending_complaints=_to_int(topbar.get("complaint_count"), default=0) or 0,
            risk_count=_to_int(topbar.get("risk_count"), default=0) or 0,
            raw={"wallet": dict(w_data), "topbar": dict(topbar), "statistics": dict(stats)},
        )

    def list_orders(
        self,
        *,
        page: int = 1,
        page_size: int = 20,
        status: Optional[int] = None,
        keywords: str = "",
    ) -> tuple[int, list[ChannelOrderItem]]:
        payload: dict[str, Any] = {
            "page_no": max(1, int(page or 1)),
            "page_size": max(1, min(100, int(page_size or 20))),
            "keywords": str(keywords or "").strip(),
        }
        if status is not None and str(status).strip() != "":
            payload["status"] = int(status)
        body = self._post_envelope("/merchantApi/Order/list", payload)
        data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
        rows = data.get("list") if isinstance(data.get("list"), list) else []
        items: list[ChannelOrderItem] = []
        for r in rows:
            if not isinstance(r, Mapping):
                continue
            st_code = _to_int(r.get("status"))
            parent_gid = _to_int(r.get("parent_goods_id"), default=0) or 0
            items.append(
                ChannelOrderItem(
                    platform=self.platform,
                    trade_no=clean_text(r.get("trade_no")),
                    goods_id=clean_text(r.get("goods_no") or r.get("goods_id")),
                    goods_name=clean_text(r.get("goods_name")),
                    quantity=_to_int(r.get("quantity"), default=1) or 1,
                    total_amount=_to_float(r.get("total_amount"), default=0.0),
                    cost_amount=_to_opt_float(r.get("cost_amount")),
                    profit_amount=_to_opt_float(r.get("profit_amount")),
                    refund_amount=_to_float(r.get("refund_amount"), default=0.0),
                    status_code=st_code,
                    status_label=_ORDER_STATUS_LABELS.get(st_code, f"状态{st_code}") if st_code is not None else "未知",
                    is_proxy=parent_gid > 0,
                    contact=clean_text(r.get("contact_email")),
                    created_at=_fmt_unix_ts(r.get("create_time")),
                    raw=dict(r),
                )
            )
        total = _to_int(data.get("total"), default=len(items)) or 0
        return total, items

    def list_complaints(
        self,
        *,
        page: int = 1,
        page_size: int = 20,
        pending_only: bool = False,
        keywords: str = "",
    ) -> tuple[int, list[ChannelComplaintItem]]:
        payload: dict[str, Any] = {
            "page_no": max(1, int(page or 1)),
            "page_size": max(1, min(100, int(page_size or 20))),
            "keywords": str(keywords or "").strip(),
            "status": 0 if pending_only else "",
        }
        body = self._post_envelope("/merchantApi/Complaint/list", payload)
        data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
        rows = data.get("list") if isinstance(data.get("list"), list) else []
        items: list[ChannelComplaintItem] = []
        for r in rows:
            if not isinstance(r, Mapping):
                continue
            st_code = _to_int(r.get("status"))
            order_obj = r.get("order") if isinstance(r.get("order"), Mapping) else {}
            is_pend = st_code in (0, 1)
            items.append(
                ChannelComplaintItem(
                    platform=self.platform,
                    complaint_no=clean_text(r.get("complaint_no")),
                    trade_no=clean_text(r.get("trade_no")),
                    goods_name=clean_text(order_obj.get("goods_name")),
                    reason=clean_text(r.get("reason")),
                    status_code=st_code,
                    status_label=_COMPLAINT_STATUS_LABELS.get(st_code, f"状态{st_code}") if st_code is not None else "未知",
                    is_pending=is_pend,
                    amount=_to_opt_float(order_obj.get("total_amount")),
                    contact=clean_text(r.get("contact_email")),
                    created_at=_fmt_unix_ts(r.get("apply_time")),
                    expire_at=_fmt_unix_ts(r.get("expire_time")),
                    unread_count=_to_int(r.get("unread_count"), default=0) or 0,
                    raw=dict(r),
                )
            )
        total = _to_int(data.get("total"), default=len(items)) or 0
        return total, items

    def search_supply_goods(
        self,
        *,
        keywords: str = "",
        dock_code: str = "",
        page: int = 1,
        page_size: int = 20,
        sort: str = "composite",
    ) -> tuple[int, list[ChannelSupplyItem]]:
        kw = str(keywords or "").strip()
        raw_dock = str(dock_code or "").strip()
        merchant_no = ""
        if raw_dock:
            if len(raw_dock) >= 5 and raw_dock[0].upper() == "M" and raw_dock[1:].isdigit():
                merchant_no = raw_dock.upper()
            else:
                res = self._post_envelope(
                    "/merchantApi/Supply/resolveDockCode",
                    {"dock_code": raw_dock.upper()},
                    allow_not_found=True,
                )
                d = res.get("data") if isinstance(res.get("data"), Mapping) else {}
                merchant_no = clean_text(d.get("merchant_no"))
                if not merchant_no:
                    raise ChannelNotFoundError(f"[faka_16688] 未找到对接码 {raw_dock} 对应的供货商")

        valid_sort = sort if sort in ("composite", "sales_desc", "price_asc", "price_desc", "new") else "composite"
        payload: dict[str, Any] = {
            "page_no": max(1, int(page or 1)),
            "page_size": max(1, min(100, int(page_size or 20))),
            "source_category_id": 0,
            "keywords": kw,
            "merchant_no": merchant_no,
            "sort": valid_sort,
        }
        body = self._post_envelope("/merchantApi/SourceGoods/list", payload)
        data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
        rows = data.get("list") if isinstance(data.get("list"), list) else []

        items: list[ChannelSupplyItem] = []
        for r in rows:
            if not isinstance(r, Mapping):
                continue
            gno = clean_text(r.get("goods_no"))
            if not gno:
                continue
            m_obj = r.get("merchant") if isinstance(r.get("merchant"), Mapping) else {}
            s_obj = r.get("supply") if isinstance(r.get("supply"), Mapping) else {}
            cat_obj = r.get("sourceCategory") if isinstance(r.get("sourceCategory"), Mapping) else {}
            mno = clean_text(m_obj.get("merchant_no")) or merchant_no
            dm = _to_int(r.get("delivery_method"), default=1) or 1
            g_type, g_label = _DELIVERY_METHOD_LABELS.get(dm, ("card", "自动发卡"))
            wholesale = _to_opt_float(r.get("agent_price"))
            retail = _to_opt_float(r.get("price"))
            if wholesale is None:
                wholesale = retail
            items.append(
                ChannelSupplyItem(
                    platform=self.platform,
                    goods_id=gno,
                    name=clean_text(r.get("name")),
                    wholesale_price=wholesale,
                    retail_price=retail,
                    min_retail_price=None,
                    stock_count=None,  # 16688 SourceGoods/list 不返库存，不臆造数字
                    sales_count=_to_int(r.get("sales_count")),
                    goods_type=g_type,
                    delivery_label=g_label,
                    supplier_id=mno,
                    supplier_name=clean_text(s_obj.get("nickname")) or mno,
                    category_name=clean_text(cat_obj.get("name")),
                    image=clean_text(r.get("image")),
                    item_url=f"{self.base_url}/goods/{gno}",
                    dock_page_url=f"{self.base_url}/merchant/source/merchant?merchant_no={mno}" if mno else f"{self.base_url}/merchant/source",
                    linked=bool(r.get("linked", False)),
                    description="",
                    raw=dict(r),
                )
            )
        total = _to_int(data.get("total"), default=len(items)) or 0
        return total, items

    def update_proxy_goods_pricing(
        self,
        goods_id: str,
        *,
        pricing_mode: Optional[str] = None,
        markup_rate: Optional[float] = None,
        markup_amount: Optional[float] = None,
        target_price: Optional[float] = None,
        category_id: Optional[str] = None,
        sort: Optional[int] = None,
        remark: Optional[str] = None,
        fee_payer: Optional[int] = None,
    ) -> ChannelGoods:
        """
        基于 16688 `GoodsEdit` (`index.a8776af6.js`) 实证契约更新已铺货代理商品的定价：
        - 强制校验 `existing.is_proxy == True`（Fail-Closed，绝不误改自营商品）；
        - 支持 `markup_type=0`（加价百分比 0~25%）与 `markup_type=1`（固定金额加价，上限 floor(cost*25%)）。
        """
        gid = str(goods_id or "").strip()
        if not gid:
            raise ChannelValidationError("16688 商品编号 goods_no 不能为空")
        eff_mode = infer_proxy_pricing_mode(
            pricing_mode,
            markup_rate=markup_rate,
            markup_amount=markup_amount,
            target_price=target_price,
        )
        if eff_mode == "markup_rate" and markup_rate is None:
            raise ChannelValidationError("更新代理定价必须显式指定 markup_rate、markup_amount、target_price 或 pricing_mode='match_retail'")
        existing = self.get_goods(gid)
        if not existing.is_proxy:
            raise ChannelValidationError(f"[faka_16688] {gid} 为自营商品，禁止使用代理商品改价接口")

        raw = existing.raw or {}
        cost_val = _to_opt_float(raw.get("cost_price"))
        if cost_val is None or cost_val <= 0:
            cost_val = existing.cost_price if existing.cost_price > 0 else None
        retail_val = _to_opt_float(raw.get("parent_price"))
        resolved = resolve_proxy_pricing(
            self.platform,
            pricing_mode=eff_mode,
            markup_rate=markup_rate,
            markup_amount=markup_amount,
            target_price=target_price,
            cost_price=cost_val,
            retail_price=retail_val,
        )
        if not resolved.valid:
            raise ChannelValidationError(resolved.error_msg or "代理改价参数校验失败")

        cat_no = existing.category_id if category_id is None else str(category_id or "").strip()
        sort_val = (_to_int(raw.get("sort"), default=0) or 0) if sort is None else int(sort)
        remark_val = str(raw.get("remark") or "") if remark is None else str(remark)
        fp_raw = _to_int(raw.get("fee_payer"), default=-1)
        fp_val = (fp_raw if fp_raw in (-1, 0, 1) else -1) if fee_payer is None else int(fee_payer)

        payload: dict[str, Any] = {
            "goods_no": gid,
            "markup_type": int(resolved.markup_type),
            "markup_rate": round(float(resolved.markup_rate), 2) if resolved.markup_type == 0 else 0,
            "markup_money": round(float(resolved.markup_money), 2) if resolved.markup_type == 1 else 0,
            "goods_category_no": cat_no,
            "sort": sort_val,
            "remark": remark_val,
            "fee_payer": fp_val,
        }
        self._post_envelope("/merchantApi/Goods/update", payload)
        return self.get_goods(gid)

    def _find_docked_proxy_goods(
        self,
        *,
        source_numeric_id: Optional[int] = None,
        target_name: str = "",
    ) -> Optional[ChannelGoods]:
        """铺货后精确读回本店代理商品（严禁无依据兜底取首条，防误改他人商品）。"""

        def _scan(keywords: str, *, max_pages: int) -> list[ChannelGoods]:
            matched: list[ChannelGoods] = []
            for page in range(1, max_pages + 1):
                total, rows = self.list_goods(
                    keywords=keywords,
                    page=page,
                    page_size=100,
                    self_only=False,
                )
                proxy_rows = [g for g in rows if g.is_proxy]
                if source_numeric_id and source_numeric_id > 0:
                    for g in proxy_rows:
                        if (_to_int(g.raw.get("parent_goods_id"), default=0) or 0) == source_numeric_id:
                            return [g]
                elif target_name:
                    matched.extend(g for g in proxy_rows if g.name == target_name)
                if len(rows) < 100 or page * 100 >= total:
                    break
            return matched

        kw = target_name[:20] if target_name else ""
        if source_numeric_id and source_numeric_id > 0:
            found = _scan(kw, max_pages=3)
            if found:
                return found[0]
            if kw:
                found = _scan("", max_pages=3)
                if found:
                    return found[0]
            return None

        if target_name:
            found = _scan(kw, max_pages=3)
            if len(found) == 1:
                return found[0]
        return None

    def dock_supply_goods(
        self,
        *,
        source_goods_id: str,
        supplier_id: str = "",
        markup_rate: float = 10.0,
        pricing_mode: Optional[str] = None,
        markup_amount: Optional[float] = None,
        target_price: Optional[float] = None,
        category_id: str = "",
        name: str = "",
        description: str = "",
        cost_price: Optional[float] = None,
        retail_price: Optional[float] = None,
        min_retail_price: Optional[float] = None,
        auto_apply_agent: bool = True,
        update_if_linked: bool = False,
    ) -> ChannelDockResult:
        raw_gid = str(source_goods_id or "").strip()
        if raw_gid.lower().startswith(("http://", "https://")) and "/goods/" in raw_gid.lower():
            raw_gid = urlsplit(raw_gid).path.rstrip("/").rsplit("/", 1)[-1].strip()
        gid = raw_gid.upper() if raw_gid.lower().startswith("g") else raw_gid
        if not gid:
            raise ChannelValidationError("16688 货源商品编号 goods_no 不能为空")

        eff_mode = infer_proxy_pricing_mode(
            pricing_mode,
            markup_rate=markup_rate,
            markup_amount=markup_amount,
            target_price=target_price,
        )

        mno = str(supplier_id or "").strip()
        target_name = clean_text(name)
        eff_cost = _to_opt_float(cost_price)
        eff_retail = _to_opt_float(retail_price)
        source_numeric_id: Optional[int] = None

        # 本地可判定的非法参数先在发起任何外部请求之前 Fail-Closed 拦截
        can_precheck = (
            eff_mode == "markup_rate"
            or (eff_cost is not None and (eff_mode != "match_retail" or eff_retail is not None))
        )
        if can_precheck:
            pre_resolved = resolve_proxy_pricing(
                self.platform,
                pricing_mode=eff_mode,
                markup_rate=markup_rate,
                markup_amount=markup_amount,
                target_price=target_price,
                cost_price=eff_cost,
                retail_price=eff_retail,
                min_retail_price=min_retail_price,
            )
            if not pre_resolved.valid:
                raise ChannelValidationError(pre_resolved.error_msg or "代理定价参数非法")

        # 凡涉及后续精调改价（非纯比例模式或 update_if_linked）或缺少供货商编号，均读取货源详情获取精确 source_numeric_id
        need_detail = (
            not mno
            or eff_mode != "markup_rate"
            or bool(update_if_linked)
        )
        if need_detail:
            det_body = self._post_envelope("/merchantApi/SourceGoods/detail", {"goods_no": gid}, allow_not_found=True)
            det = det_body.get("data") if isinstance(det_body.get("data"), Mapping) else {}
            m_obj = det.get("merchant") if isinstance(det.get("merchant"), Mapping) else {}
            mno = mno or clean_text(m_obj.get("merchant_no") or det.get("merchant_no"))
            target_name = target_name or clean_text(det.get("name"))
            source_numeric_id = _to_int(det.get("id"))
            if eff_cost is None:
                eff_cost = _to_opt_float(det.get("agent_price") or det.get("cost_price") or det.get("price"))
            if eff_retail is None:
                eff_retail = _to_opt_float(det.get("price"))

        # 第 0 步：本地 Fail-Closed 校验定价规则（在发起任何写接口之前拦截超限/非法价格）
        resolved = resolve_proxy_pricing(
            self.platform,
            pricing_mode=eff_mode,
            markup_rate=markup_rate,
            markup_amount=markup_amount,
            target_price=target_price,
            cost_price=eff_cost,
            retail_price=eff_retail,
            min_retail_price=min_retail_price,
        )
        if not resolved.valid:
            raise ChannelValidationError(resolved.error_msg or "代理定价参数非法")

        if not mno:
            raise ChannelValidationError(f"无法解析货源商品 {gid} 所属供货商编号 merchant_no")

        # 第 1 步：核查并按需自动建立免审代理关系
        chk_body = self._post_envelope("/merchantApi/SourceMerchant/checkAgent", {"merchant_no": mno})
        chk = chk_body.get("data") if isinstance(chk_body.get("data"), Mapping) else {}
        if bool(chk.get("is_self")):
            raise ChannelValidationError("该商品属于当前账号自有店铺，不能自我对接铺货")

        is_agent = bool(chk.get("is_agent"))
        ag_status = _to_int(chk.get("status")) if is_agent else None
        if not is_agent:
            if not auto_apply_agent:
                raise ChannelApiError("agent_required", "尚未建立该供货商的代理关系，请先申请代理")
            try:
                self._post_envelope("/merchantApi/SourceMerchant/applyAgent", {"merchant_no": mno})
            except ChannelApiError as exc:
                if not any(k in exc.msg for k in ("已是", "已申请", "已存在", "重复")):
                    raise
            rechk_body = self._post_envelope("/merchantApi/SourceMerchant/checkAgent", {"merchant_no": mno})
            chk = rechk_body.get("data") if isinstance(rechk_body.get("data"), Mapping) else {}
            is_agent = bool(chk.get("is_agent"))
            ag_status = _to_int(chk.get("status")) if is_agent else None

        if ag_status == 0 or not is_agent:
            return ChannelDockResult(
                platform=self.platform,
                ok=True,
                source_goods_id=gid,
                supplier_id=mno,
                pending_approval=True,
                msg="已自动向该供货商提交代理申请，该供货商开启了人工审代理，审核通过后点击「一键对接」即可完成铺货。",
                raw={"check_agent": dict(chk)},
            )
        if ag_status == 2:
            reason = clean_text(chk.get("reject_reason"))
            raise ChannelApiError("agent_rejected", f"该供货商拒绝了代理申请{('：' + reason) if reason else ''}")

        # 第 2 步：执行官方 batchLink 铺货（固定加价/目标价先按近似比例铺货，再精调为固定加价）
        cat_no = str(category_id or "").strip()
        link_payload: dict[str, Any] = {
            "merchant_no": mno,
            "scope": "selected",
            "goods_nos": [gid],
            "markup_rate": round(float(resolved.initial_markup_rate), 2),
            "category_mode": "assign" if cat_no else "clone",
            "goods_category_no": cat_no if cat_no else "",
        }
        link_body = self._post_envelope("/merchantApi/SourceGoods/batchLink", link_payload)
        ldata = link_body.get("data") if isinstance(link_body.get("data"), Mapping) else {}
        succ_cnt = _to_int(ldata.get("success_count"), default=0) or 0
        skip_cnt = _to_int(ldata.get("skip_count"), default=0) or 0
        fail_cnt = _to_int(ldata.get("fail_count"), default=0) or 0
        fail_list = ldata.get("fail_list") if isinstance(ldata.get("fail_list"), list) else []
        if fail_cnt > 0 and succ_cnt == 0 and skip_cnt == 0:
            first_err = ""
            if fail_list and isinstance(fail_list[0], Mapping):
                first_err = clean_text(fail_list[0].get("msg"))
            raise ChannelApiError("dock_failed", first_err or "16688 一键铺货失败", path="/merchantApi/SourceGoods/batchLink")

        # 第 3 步：读回本店代理商品（精确匹配 parent_goods_id / 标题）
        already = bool(succ_cnt == 0 and skip_cnt > 0)
        must_reprice = (not already and resolved.markup_type == 1) or (already and bool(update_if_linked))

        docked_item: Optional[ChannelGoods] = None
        try:
            docked_item = self._find_docked_proxy_goods(
                source_numeric_id=source_numeric_id,
                target_name=target_name,
            )
        except Exception as exc:
            if must_reprice:
                raise
            logger.debug("[faka_16688] 铺货后读回本店商品失败（不影响铺货本身）: %s", exc)

        if must_reprice and docked_item is None:
            raise ChannelApiError(
                "dock_reprice_target_not_found",
                f"货源商品 {gid} 已对接，但未在店铺商品列表中精确匹配到对应代理商品，已中止改价以防误改其他商品（请手动核对定价）",
                path="/merchantApi/Goods/update",
            )

        repriced = False
        if must_reprice and docked_item is not None:
            if resolved.markup_type == 1:
                docked_item = self.update_proxy_goods_pricing(
                    docked_item.goods_id,
                    pricing_mode="markup_amount",
                    markup_amount=resolved.markup_money,
                    category_id=cat_no if cat_no else None,
                )
            else:
                docked_item = self.update_proxy_goods_pricing(
                    docked_item.goods_id,
                    pricing_mode="markup_rate",
                    markup_rate=resolved.markup_rate,
                    category_id=cat_no if cat_no else None,
                )
            repriced = True

        if already and repriced:
            msg_cn = f"该商品此前已铺货，已原地更新定价为 ¥{(docked_item.price if docked_item else resolved.final_price or 0):.2f}"
        elif already:
            msg_cn = "该商品此前已铺货到本店（已自动跳过重复对接）"
        elif resolved.markup_type == 1:
            msg_cn = f"已按固定加价 +¥{resolved.markup_money:.2f}（目标价 ¥{(docked_item.price if docked_item else resolved.final_price or 0):.2f}）对接到本店"
        else:
            msg_cn = f"已按 +{resolved.markup_rate:g}% 加价对接到本店（买家付款后平台自动向上游采购发货）"

        return ChannelDockResult(
            platform=self.platform,
            ok=True,
            source_goods_id=gid,
            supplier_id=mno,
            docked_goods_id=docked_item.goods_id if docked_item else "",
            docked_goods_name=docked_item.name if docked_item else target_name,
            docked_price=docked_item.price if docked_item else resolved.final_price,
            docked_item_url=docked_item.item_url if docked_item else "",
            pending_approval=False,
            already_linked=already,
            msg=msg_cn,
            raw={"batch_link": dict(ldata), "repriced": repriced, "pricing_mode": resolved.pricing_mode},
        )
