# -*- coding: utf-8 -*-
"""链动小铺商家后台 (wzyp.cn / ldxp.cn `/merchantApi/*`) 统一货架运维客户端。"""
from __future__ import annotations

import logging
import math
import re
import time
from typing import Any, Mapping, Optional, Sequence

from supply.base import clean_text
from supply.ldxp_square import (
    LDXP_DEFAULT_BASE_URL,
    _load_ldxp_source_config,
    extract_ldxp_credentials_headless,
    normalize_ldxp_token,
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

logger = logging.getLogger("virtual_shop.channels.ldxp")

_CARD_STATUS_FILTER_MAP: dict[str, Any] = {
    "unsold": 0,
    "sold": 1,
    "all": "",
}
_CARD_ITEM_STATUS_LABELS: dict[int, str] = {
    0: "unsold",
    1: "sold",
}
_LDXP_ORDER_STATUS_LABELS: dict[int, str] = {
    0: "待支付",
    1: "已支付",
    2: "已发货",
    3: "已完成",
    4: "已退款",
    5: "已关闭",
    -1: "已关闭",
}
_LDXP_GOODS_TYPE_LABELS: dict[str, str] = {
    "card": "自动发卡",
    "equity": "直充/权益",
    "resource": "数字资源",
    "article": "图文/教程",
}
_IMPORT_COUNT_RE = re.compile(r"(?:成功|导入|添加)\D*?(\d+)\s*[条张个]?", re.I)
_DUP_COUNT_RE = re.compile(r"重复\D*?(\d+)\s*[条张个]?", re.I)


def _to_opt_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    try:
        return round(float(val), 4)
    except (TypeError, ValueError):
        return None


def _fmt_ts_or_str(val: Any) -> str:
    if val is None or val == "":
        return ""
    if isinstance(val, (int, float)) or (isinstance(val, str) and val.strip().isdigit()):
        ts = _to_int(val)
        if ts and ts > 1_000_000_000:
            try:
                return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))
            except Exception:
                return ""
        return ""
    return clean_text(val)[:19]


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


def _parse_positive_int_id(raw_id: Any, label: str = "goods_id") -> int:
    text = str(raw_id or "").strip()
    if not text:
        raise ChannelValidationError(f"链动小铺 {label} 不能为空")
    try:
        val = int(text)
    except ValueError as exc:
        raise ChannelValidationError(f"链动小铺 {label} 必须为正整数，收到: {raw_id!r}") from exc
    if val <= 0:
        raise ChannelValidationError(f"链动小铺 {label} 必须 > 0，收到: {val}")
    return val


class LdxpMerchantChannel(ChannelClient):
    """
    链动小铺商家后台 (`wzyp.cn` / `ldxp.cn`) 纯 HTTP 货架运维客户端。
    默认走 `curl_cffi` Chrome TLS 指纹通道以匹配阿里云 ESA 防护要求。
    """

    platform = "ldxp"

    def __init__(
        self,
        *,
        token: Optional[str] = None,
        cookie: Optional[str] = None,
        base_url: Optional[str] = None,
        profile_dir: Optional[str] = None,
        http_client: Optional[Any] = None,
        request_interval_seconds: float = 0.4,
        timeout: float = 15.0,
        use_proxy: bool = False,
        auto_refresh_auth: bool = False,
    ) -> None:
        cfg = _load_ldxp_source_config() if any(
            v is None for v in (token, cookie, base_url, profile_dir)
        ) else {}

        raw_tok = cfg.get("token", "") if token is None else token
        self.token = normalize_ldxp_token(raw_tok)
        self.cookie = str((cfg.get("cookie", "") if cookie is None else cookie) or "").strip()
        self.profile_dir = str((cfg.get("profile_dir", "") if profile_dir is None else profile_dir) or "").strip()

        resolved_base = (base_url if base_url is not None else cfg.get("base_url")) or LDXP_DEFAULT_BASE_URL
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
        if self.cookie:
            headers["Cookie"] = self.cookie
        return headers

    def refresh_auth_headless(self) -> bool:
        res = extract_ldxp_credentials_headless(
            profile_dir=self.profile_dir or None,
            base_url=self.base_url,
            save_to_config=True,
            verify=True,
            use_proxy=self.use_proxy,
        )
        if not res.get("ok"):
            logger.warning("[ldxp] 无头续签登录态失败: %s", res.get("error") or res.get("status"))
            return False
        self.token = normalize_ldxp_token(res.get("token"))
        self.cookie = str(res.get("cookie") or "").strip()
        return bool(self.token or self.cookie)

    def verify_auth(self) -> ChannelHealthResult:
        try:
            body = self._post_envelope("/merchantApi/user/userinfo", {})
        except ChannelAuthError:
            raise
        except ChannelApiError as exc:
            raise ChannelAuthError(f"[ldxp] 用户凭证校验未通过: {exc.msg}") from exc

        data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
        uid = clean_text(data.get("id") or data.get("user_id"))
        nickname = clean_text(data.get("nickname"))
        if not uid:
            # 兜底用只读分类接口验证权限
            self._post_envelope("/merchantApi/GoodsCategory/listAll", {"goods_type": "card"})
        # 严格脱敏：绝不拷贝 token / mobile / email / weixin_openid 等敏感信息
        return ChannelHealthResult(
            platform=self.platform,
            ok=True,
            merchant_id=uid,
            auth_valid=True,
            detail=f"店铺 {nickname or uid or '-'} 登录态在线",
            extra={
                "nickname": nickname,
                "agent_key": clean_text(data.get("agent_key")),
                "agent_status": _to_int(data.get("agent_status")),
            },
        )

    def list_categories(self) -> list[ChannelCategory]:
        body = self._post_envelope(
            "/merchantApi/goodsCategory/list",
            {"current": 1, "pageSize": 100, "goods_type": "card", "name": ""},
        )
        data = body.get("data")
        rows: list[Any] = []
        if isinstance(data, Mapping) and isinstance(data.get("list"), list):
            rows = list(data["list"])

        out: list[ChannelCategory] = []
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            cid = clean_text(row.get("id"))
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
        if out:
            return out

        all_body = self._post_envelope("/merchantApi/GoodsCategory/listAll", {"goods_type": "card"})
        all_data = all_body.get("data")
        if isinstance(all_data, list):
            for row in all_data:
                if not isinstance(row, Mapping):
                    continue
                cid = clean_text(row.get("value"))
                name = clean_text(row.get("label"))
                if not cid:
                    continue
                out.append(
                    ChannelCategory(
                        platform=self.platform,
                        category_id=cid,
                        name=name or cid,
                        status=1,
                        sort=0,
                        raw=dict(row),
                    )
                )
        return out

    def _parse_goods(self, row: Mapping[str, Any], *, override_stock: Optional[int] = None) -> ChannelGoods:
        gid = clean_text(row.get("id"))
        extend = row.get("extend") if isinstance(row.get("extend"), Mapping) else {}
        stock_count = override_stock if override_stock is not None else _to_int(extend.get("stock_count"))
        parent_id = _to_int(row.get("parent_id"), default=0) or 0
        agent_status = 1 if _to_int(row.get("agent_status"), default=0) == 1 else 0
        agent_price = _to_float(row.get("agent_price1"), default=0.0) if agent_status == 1 else None
        goods_key = clean_text(row.get("goods_key"))
        item_url = clean_text(row.get("link")) or (f"{self.base_url}/item/{goods_key}" if goods_key else "")
        return ChannelGoods(
            platform=self.platform,
            goods_id=gid,
            name=clean_text(row.get("name")),
            price=_to_float(row.get("price"), default=0.0),
            cost_price=_to_float(row.get("cost_price"), default=0.0),
            status=_to_int(row.get("status"), default=0) or 0,
            audit_status=_to_int(row.get("verify")),
            category_id=clean_text(row.get("category_id")),
            image=clean_text(row.get("image")),
            stock_count=stock_count,
            agent_status=agent_status,
            agent_price=agent_price,
            is_proxy=parent_id > 0,
            item_url=item_url,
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
            "current": max(1, int(page or 1)),
            "pageSize": max(1, min(1000, int(page_size or 20))),
            "goods_type": "card",
            "status": int(status) if status in (0, 1) else 999,
            "name": str(keywords or "").strip(),
        }
        if self_only:
            payload["is_proxy"] = 0
        body = self._post_envelope("/merchantApi/Goods/list", payload)
        data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
        rows = data.get("list") if isinstance(data.get("list"), list) else []
        items = [self._parse_goods(r) for r in rows if isinstance(r, Mapping)]
        if self_only:
            items = [item for item in items if not item.is_proxy]
        total = _to_int(data.get("total"), default=len(items)) or 0
        return total, items

    def _get_goods_raw(self, goods_id: str, *, fetch_stock: bool = True) -> ChannelGoods:
        gid_int = _parse_positive_int_id(goods_id)
        body = self._post_envelope("/merchantApi/Goods/info", {"id": gid_int}, allow_not_found=True)
        data = body.get("data")
        if not isinstance(data, Mapping) or not clean_text(data.get("id")):
            raise ChannelNotFoundError(f"[ldxp] 商品不存在: {gid_int}")
        goods = self._parse_goods(data)
        if fetch_stock and goods.stock_count is None and not goods.is_proxy:
            page_info = self.list_cards(str(gid_int), status="unsold", page=1, page_size=1)
            goods = self._parse_goods(data, override_stock=page_info.total)
        return goods

    def get_goods(self, goods_id: str) -> ChannelGoods:
        return self._get_goods_raw(goods_id, fetch_stock=True)

    def _build_goods_payload(
        self,
        spec: ChannelGoodsSpec,
        *,
        goods_id: int,
        image_url: str,
        existing_raw: Optional[Mapping[str, Any]] = None,
    ) -> dict[str, Any]:
        ext_old = existing_raw.get("extend") if (existing_raw and isinstance(existing_raw.get("extend"), Mapping)) else {}
        agent_p1 = round(float(spec.agent_price), 2) if int(spec.agent_status) == 1 else 0
        agent_p2 = round(float(spec.agent_price2 or spec.agent_price), 2) if int(spec.agent_status) == 1 else 0
        agent_p3 = round(float(spec.agent_price3 or spec.agent_price), 2) if int(spec.agent_status) == 1 else 0
        agent_lim = round(float(spec.agent_price_limit), 2) if int(spec.agent_status) == 1 else 0

        return {
            "goods_type": "card",
            "id": int(goods_id),
            "name": clean_text(spec.name),
            "image": image_url,
            "category_id": int(spec.category_id),
            "price": round(float(spec.price), 2),
            "market_price": _to_float((existing_raw or {}).get("market_price"), default=0.0),
            "description": str(spec.description or ""),
            "sort": int(spec.sort),
            "coupon_status": _to_int((existing_raw or {}).get("coupon_status"), default=1) or 1,
            "status": int(spec.status),
            "fee_payer": int(spec.fee_payer),
            "show": _to_int((existing_raw or {}).get("show"), default=1) or 1,
            "contact_format": clean_text((existing_raw or {}).get("contact_format")) or "any",
            "agent_status": int(spec.agent_status),
            "agent_price1": agent_p1,
            "agent_price2": agent_p2,
            "agent_price3": agent_p3,
            "agent_price_limit": agent_lim,
            "description_sync": 0,
            "name_sync": 0,
            "parent_id": 0,
            "cost_price": round(float(spec.cost_price), 2),
            "add_type": 1,
            "add_rate": 0,
            "add_price": 0,
            "extend": {
                "instructions": str(spec.instruction or ""),
                "stock_notice": int(spec.warning_stock),
                "lock_card": _to_int(ext_old.get("lock_card"), default=0) or 0,
                "limit_count": int(spec.limit_quantity),
                "limit_count_max": _to_int(ext_old.get("limit_count_max"), default=0) or 0,
                "show_stock_type": _to_int(ext_old.get("show_stock_type"), default=0) or 0,
                "send_order": int(spec.delivery_order),
                "query_password_status": _to_int(ext_old.get("query_password_status"), default=0) or 0,
            },
        }

    def create_goods(self, spec: ChannelGoodsSpec) -> ChannelGoods:
        spec.validate(self.platform)
        payload = self._build_goods_payload(spec, goods_id=0, image_url=clean_text(spec.image))
        body = self._post_envelope("/merchantApi/Goods/update", payload)
        data = body.get("data")
        created_id = ""
        if isinstance(data, Mapping) and clean_text(data.get("id")):
            created_id = clean_text(data.get("id"))
        elif isinstance(data, (int, str)) and str(data).strip().isdigit() and int(str(data).strip()) > 0:
            created_id = str(data).strip()

        if not created_id:
            _, candidates = self.list_goods(keywords=clean_text(spec.name), page=1, page_size=20, self_only=True)
            exact = [g for g in candidates if g.name == clean_text(spec.name)]
            if exact:
                created_id = exact[0].goods_id

        if not created_id:
            raise ChannelApiError("missing_goods_id", "链动小铺创建商品成功但未能解析商品 ID", path="/merchantApi/Goods/update")

        latest = self._get_goods_raw(created_id, fetch_stock=True)
        if latest.status != int(spec.status):
            self.set_goods_status(created_id, on_shelf=(int(spec.status) == 1), verify=True)
            latest = self._get_goods_raw(created_id, fetch_stock=True)
        return latest

    def update_goods(self, goods_id: str, spec: ChannelGoodsSpec) -> ChannelGoods:
        gid_int = _parse_positive_int_id(goods_id)
        spec.validate(self.platform)

        existing = self._get_goods_raw(str(gid_int), fetch_stock=False)
        if existing.is_proxy:
            raise ChannelValidationError(f"[ldxp] {gid_int} 为外部铺货商品，禁止用自营接口全量覆盖")

        image_url = clean_text(spec.image) or existing.image
        payload = self._build_goods_payload(
            spec,
            goods_id=gid_int,
            image_url=image_url,
            existing_raw=existing.raw,
        )
        self._post_envelope("/merchantApi/Goods/update", payload)
        latest = self._get_goods_raw(str(gid_int), fetch_stock=True)
        if latest.status != int(spec.status):
            self.set_goods_status(str(gid_int), on_shelf=(int(spec.status) == 1), verify=True)
            latest = self._get_goods_raw(str(gid_int), fetch_stock=True)
        return latest

    def set_goods_status(self, goods_id: str, on_shelf: bool, *, verify: bool = True) -> ChannelStatusResult:
        gid_int = _parse_positive_int_id(goods_id)
        target_status = 1 if on_shelf else 0
        body = self._post_envelope(
            "/merchantApi/Goods/statusUpdate",
            {"id": gid_int, "status": target_status},
            allow_not_found=True,
        )
        verified = False
        actual_status = target_status
        if verify:
            latest = self._get_goods_raw(str(gid_int), fetch_stock=False)
            actual_status = latest.status
            if actual_status != target_status:
                raise ChannelApiError(
                    "status_mismatch",
                    f"商品 {gid_int} 目标状态={target_status}，但读回状态={actual_status}",
                    path="/merchantApi/Goods/statusUpdate",
                )
            verified = True
        return ChannelStatusResult(
            platform=self.platform,
            goods_id=str(gid_int),
            status=actual_status,
            verified=verified,
            msg=clean_text(body.get("msg")),
            raw=body,
        )

    def delete_goods(self, goods_id: str) -> bool:
        gid_int = _parse_positive_int_id(goods_id)
        self._post_envelope("/merchantApi/Goods/delete", {"id": gid_int}, allow_not_found=True)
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
        gid_int = _parse_positive_int_id(goods_id)
        clean_lines = sanitize_card_lines(cards)
        body = self._post_envelope(
            "/merchantApi/GoodsCardStorage/add",
            {
                "goods_id": gid_int,
                "content": "\n".join(clean_lines),
                "first": 1 if first else 0,
                "remove_repeat": 1 if remove_repeat else 0,
            },
            allow_not_found=True,
        )
        msg_text = clean_text(body.get("msg"))
        data = body.get("data") if isinstance(body.get("data"), Mapping) else {}

        imported = _to_int(data.get("import_count") or data.get("success_count"))
        dup_cnt = _to_int(data.get("duplicate_count") or data.get("repeat_count"))
        if imported is None:
            m_imp = _IMPORT_COUNT_RE.search(msg_text)
            if m_imp:
                imported = int(m_imp.group(1))
        if dup_cnt is None:
            m_dup = _DUP_COUNT_RE.search(msg_text)
            if m_dup:
                dup_cnt = int(m_dup.group(1))

        avail = _to_int(data.get("available_quantity") or data.get("stock_count"))
        if verify or avail is None:
            stock_page = self.list_cards(str(gid_int), status="unsold", page=1, page_size=1)
            avail = stock_page.total

        return ChannelCardBatchResult(
            platform=self.platform,
            goods_id=str(gid_int),
            requested_count=len(clean_lines),
            imported_count=imported,
            duplicate_count=dup_cnt,
            available_stock=avail,
            msg=msg_text,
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
        gid_int = _parse_positive_int_id(goods_id)
        st_raw = "all" if status is None else str(status).strip().lower()
        if st_raw in _CARD_STATUS_FILTER_MAP:
            mapped_status = _CARD_STATUS_FILTER_MAP[st_raw]
        elif st_raw.isdigit():
            mapped_status = int(st_raw)
        else:
            raise ChannelValidationError(f"不支持的链动卡密状态筛选: {status!r}")

        body = self._post_envelope(
            "/merchantApi/goodsCardStorage/list",
            {
                "goods_id": gid_int,
                "current": max(1, int(page or 1)),
                "pageSize": max(1, min(200, int(page_size or 20))),
                "keywords": str(keywords or "").strip(),
                "status": mapped_status,
                "first": "",
            },
            allow_not_found=True,
        )
        data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
        rows = data.get("list") if isinstance(data.get("list"), list) else []
        total = _to_int(data.get("total"), default=len(rows)) or 0

        items: list[ChannelCardItem] = []
        for r in rows:
            if not isinstance(r, Mapping):
                continue
            st_code = _to_int(r.get("status"))
            items.append(
                ChannelCardItem(
                    platform=self.platform,
                    goods_id=str(gid_int),
                    card_id=str(r.get("id") or ""),
                    content=str(r.get("secret") or r.get("content") or ""),
                    status_code=st_code,
                    status_label=_CARD_ITEM_STATUS_LABELS.get(st_code, "unknown") if st_code is not None else "unknown",
                    first=_to_int(r.get("first"), default=0) == 1,
                    order_no=clean_text(r.get("order_no")),
                    raw=dict(r),
                )
            )

        unsold_count: Optional[int] = total if mapped_status == 0 and not keywords else None
        if unsold_count is None:
            unsold_body = self._post_envelope(
                "/merchantApi/goodsCardStorage/list",
                {"goods_id": gid_int, "current": 1, "pageSize": 1, "keywords": "", "status": 0, "first": ""},
                allow_not_found=True,
            )
            unsold_data = unsold_body.get("data") if isinstance(unsold_body.get("data"), Mapping) else {}
            unsold_count = _to_int(unsold_data.get("total"), default=0)

        return ChannelCardStockPage(
            platform=self.platform,
            goods_id=str(gid_int),
            total=total,
            unsold_count=unsold_count,
            sold_count=None,
            items=items,
            raw=dict(data),
        )

    def clear_unsold_cards(self, goods_id: str, *, reason: str = "") -> dict[str, Any]:
        gid_int = _parse_positive_int_id(goods_id)
        body = self._post_envelope(
            "/merchantApi/GoodsCardStorage/batchClear",
            {"goods_id": gid_int},
            allow_not_found=True,
        )
        stock_page = self.list_cards(str(gid_int), status="unsold", page=1, page_size=1)
        if stock_page.total > 0:
            raise ChannelApiError(
                "clear_incomplete",
                f"清空全部未售卡密后仍有 {stock_page.total} 张剩余未售",
                path="/merchantApi/GoodsCardStorage/batchClear",
            )
        return {
            "ok": True,
            "platform": self.platform,
            "goods_id": str(gid_int),
            "remaining_unsold": stock_page.total,
            "msg": clean_text(body.get("msg")),
            "reason": str(reason or "").strip(),
        }

    def delete_cards(self, goods_id: str, card_ids: Sequence[int | str]) -> dict[str, Any]:
        """按 ID 批量删除指定卡密。"""
        gid_int = _parse_positive_int_id(goods_id)
        clean_ids: list[int] = []
        seen: set[int] = set()
        for raw_id in card_ids or ():
            val = _to_int(raw_id)
            if val is not None and val > 0 and val not in seen:
                seen.add(val)
                clean_ids.append(val)
        if not clean_ids:
            raise ChannelValidationError("待删除卡密 ids 不能为空")
        body = self._post_envelope(
            "/merchantApi/goodsCardStorage/batchDelete",
            {"goods_id": gid_int, "ids": clean_ids},
            allow_not_found=True,
        )
        return {"ok": True, "platform": self.platform, "goods_id": str(gid_int), "ids": clean_ids, "msg": clean_text(body.get("msg"))}

    # ------------------------------------------------------------------
    # 高频经营：钱包概览 / 平台订单 / 售后投诉 / 货源实时采集 / 一键对接铺货
    # ------------------------------------------------------------------
    def get_wallet_and_overview(self) -> ChannelWalletOverview:
        wallet_body = self._post_envelope("/merchantApi/wallet/info", {})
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
            logger.debug("[ldxp] workplace 读取降级跳过: %s", exc)

        topbar = wp_data.get("topbar") if isinstance(wp_data.get("topbar"), Mapping) else {}
        stats = wp_data.get("statistics") if isinstance(wp_data.get("statistics"), Mapping) else {}

        avail = _to_opt_float(plat_w.get("available_money") if plat_w else None)
        if avail is None:
            avail = _to_opt_float(plat_w.get("money") if plat_w else None)
        if avail is None:
            avail = _to_opt_float(topbar.get("platform_money") or topbar.get("money"))

        freeze = _to_opt_float(plat_w.get("freeze_money") if plat_w else None)
        if freeze is None:
            freeze = _to_opt_float(topbar.get("unfreeze_amount") or topbar.get("freeze_money"))

        dep = _to_opt_float(dep_w.get("available_money") if dep_w else None)
        if dep is None:
            dep = _to_opt_float(dep_w.get("money") if dep_w else None)

        return ChannelWalletOverview(
            platform=self.platform,
            available_money=round(avail, 2) if avail is not None else None,
            freeze_money=round(freeze, 2) if freeze is not None else None,
            deposit_money=round(dep, 2) if dep is not None else None,
            today_amount=_to_opt_float(stats.get("today_amount") or stats.get("today_money")),
            today_count=_to_int(stats.get("today_count") or stats.get("today_order_count")),
            yesterday_amount=_to_opt_float(stats.get("yesterday_amount") or stats.get("yesterday_money")),
            yesterday_count=_to_int(stats.get("yesterday_count") or stats.get("yesterday_order_count")),
            pending_orders=_to_int(topbar.get("order_pending_count") or topbar.get("wait_send_count"), default=0) or 0,
            pending_complaints=_to_int(topbar.get("complaint_count") or topbar.get("complain_count"), default=0) or 0,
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
        kw = str(keywords or "").strip()
        payload: dict[str, Any] = {
            "current": max(1, int(page or 1)),
            "pageSize": max(1, min(100, int(page_size or 20))),
            # 链动 /merchantApi/order/list 实证必传 status=999 代表全部状态
            "status": int(status) if (status is not None and str(status).strip() != "") else 999,
        }
        if kw:
            payload["trade_no"] = kw
        body = self._post_envelope("/merchantApi/order/list", payload)
        data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
        rows = data.get("list") if isinstance(data.get("list"), list) else []
        items: list[ChannelOrderItem] = []
        for r in rows:
            if not isinstance(r, Mapping):
                continue
            st_code = _to_int(r.get("status"))
            st_text = clean_text(r.get("status_text")) or (
                _LDXP_ORDER_STATUS_LABELS.get(st_code, f"状态{st_code}") if st_code is not None else "未知"
            )
            parent_id = _to_int(r.get("parent_id") or r.get("parent_goods_id"), default=0) or 0
            goods_obj = r.get("goods") if isinstance(r.get("goods"), Mapping) else {}
            items.append(
                ChannelOrderItem(
                    platform=self.platform,
                    trade_no=clean_text(r.get("trade_no") or r.get("order_no")),
                    goods_id=clean_text(r.get("goods_id") or goods_obj.get("id")),
                    goods_name=clean_text(r.get("goods_name") or goods_obj.get("name")),
                    quantity=_to_int(r.get("quantity") or r.get("count") or r.get("num"), default=1) or 1,
                    total_amount=_to_float(r.get("total_price") if r.get("total_price") is not None else (r.get("total_amount") or r.get("pay_price")), default=0.0),
                    cost_amount=_to_opt_float(r.get("cost_price") if r.get("cost_price") is not None else r.get("cost_amount")),
                    profit_amount=_to_opt_float(r.get("profit") if r.get("profit") is not None else r.get("profit_amount")),
                    refund_amount=_to_float(r.get("refund_amount") or r.get("refund_money"), default=0.0),
                    status_code=st_code,
                    status_label=st_text,
                    is_proxy=parent_id > 0,
                    contact=clean_text(r.get("contact") or r.get("contact_email") or r.get("email")),
                    created_at=_fmt_ts_or_str(r.get("create_time") or r.get("created_at")),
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
        # 链动前端 index.ed82d98a.js 实证：待处理筛选值为 "Pedding"（官方原拼写）
        payload: dict[str, Any] = {
            "current": max(1, int(page or 1)),
            "pageSize": max(1, min(100, int(page_size or 20))),
            "page_status": "Pedding" if pending_only else "",
            "trade_no": str(keywords or "").strip(),
        }
        body = self._post_envelope("/merchantApi/complaint/list", payload)
        data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
        rows = data.get("list") if isinstance(data.get("list"), list) else []
        items: list[ChannelComplaintItem] = []
        for r in rows:
            if not isinstance(r, Mapping):
                continue
            st_code = _to_int(r.get("status"))
            st_text = clean_text(r.get("status_text") or r.get("page_status")) or (
                "待处理" if (pending_only or st_code in (0, 1)) else "已处理"
            )
            order_obj = r.get("order") if isinstance(r.get("order"), Mapping) else {}
            is_pend = bool(pending_only or st_code in (0, 1) or "待" in st_text or "处理中" in st_text)
            items.append(
                ChannelComplaintItem(
                    platform=self.platform,
                    complaint_no=clean_text(r.get("complaint_no") or r.get("id") or r.get("trade_no")),
                    trade_no=clean_text(r.get("trade_no")),
                    goods_name=clean_text(r.get("goods_name") or order_obj.get("goods_name")),
                    reason=clean_text(r.get("reason") or r.get("type") or r.get("content")),
                    status_code=st_code,
                    status_label=st_text,
                    is_pending=is_pend,
                    amount=_to_opt_float(r.get("money") if r.get("money") is not None else order_obj.get("total_price")),
                    contact=clean_text(r.get("contact") or r.get("contact_email")),
                    created_at=_fmt_ts_or_str(r.get("create_time") or r.get("created_at")),
                    expire_at=_fmt_ts_or_str(r.get("expire_time")),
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
        agent_key = str(dock_code or "").strip()
        cur = max(1, int(page or 1))
        ps = max(1, min(100, int(page_size or 20)))

        if agent_key:
            body = self._post_envelope(
                "/merchantApi/MyParent/parentGoodsList",
                {
                    "agent_key": agent_key,
                    "current": cur,
                    "pageSize": ps,
                    "name": kw,
                    "goods_type": "card",
                    "category_id": 0,
                },
            )
        else:
            if not kw:
                raise ChannelValidationError("链动小铺货源搜品请输入关键词或供货商代理码")
            body = self._post_envelope(
                "/merchantApi/MyParent/searchGoodsList",
                {
                    "current": cur,
                    "pageSize": ps,
                    "name": "",
                    "goods_type": "card",
                    "keywords": kw,
                },
            )

        data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
        rows = data.get("list") if isinstance(data.get("list"), list) else []
        items: list[ChannelSupplyItem] = []
        for r in rows:
            if not isinstance(r, Mapping):
                continue
            gid = clean_text(r.get("id"))
            if not gid:
                continue
            user_obj = r.get("user") if isinstance(r.get("user"), Mapping) else {}
            cat_obj = r.get("category") if isinstance(r.get("category"), Mapping) else {}
            child_obj = r.get("child") if isinstance(r.get("child"), Mapping) else None
            ak = clean_text(user_obj.get("agent_key") or r.get("agent_key")) or agent_key
            g_type = clean_text(r.get("goods_type")).lower() or "card"
            raw_cost = _to_opt_float(r.get("cost_price"))
            ap1 = _to_opt_float(r.get("agent_price1"))
            wholesale = raw_cost if (raw_cost is not None and raw_cost > 0) else ap1
            retail = _to_opt_float(r.get("price"))
            min_limit = _to_opt_float(r.get("agent_price_limit"))
            if min_limit is not None and min_limit <= 0:
                min_limit = None
            gkey = clean_text(r.get("goods_key"))
            item_url = clean_text(r.get("link")) or (f"{self.base_url}/item/{gkey}" if gkey else "")
            dock_url = f"{self.base_url}/merchant/my_parent/parent_goods?agent_key={ak}" if ak else f"{self.base_url}/merchant/my_parent/source_square"
            items.append(
                ChannelSupplyItem(
                    platform=self.platform,
                    goods_id=gid,
                    name=clean_text(r.get("name")),
                    wholesale_price=wholesale,
                    retail_price=retail,
                    min_retail_price=min_limit,
                    stock_count=_to_int(r.get("stock_count")),
                    sales_count=_to_int(r.get("sales_count") or r.get("sale_count")),
                    goods_type=g_type,
                    delivery_label=_LDXP_GOODS_TYPE_LABELS.get(g_type, g_type),
                    supplier_id=ak,
                    supplier_name=clean_text(user_obj.get("nickname")) or ak,
                    category_name=clean_text(cat_obj.get("name")),
                    image=clean_text(r.get("image")),
                    item_url=item_url,
                    dock_page_url=dock_url,
                    linked=child_obj is not None,
                    description=str(r.get("description") or ""),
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
        """更新链动小铺已代理对接商品的定价（Fail-Closed：严禁操作非代理自营商品）。"""
        gid_int = _parse_positive_int_id(goods_id)
        eff_mode = infer_proxy_pricing_mode(
            pricing_mode,
            markup_rate=markup_rate,
            markup_amount=markup_amount,
            target_price=target_price,
        )
        if eff_mode == "markup_rate" and markup_rate is None:
            raise ChannelValidationError("更新代理定价必须显式指定 markup_rate、markup_amount、target_price 或 pricing_mode='match_retail'")
        existing = self._get_goods_raw(str(gid_int), fetch_stock=False)
        if not existing.is_proxy:
            raise ChannelValidationError(f"[ldxp] {gid_int} 为自营商品，禁止使用代理商品改价接口")

        raw = existing.raw or {}
        parent_id = _to_int(raw.get("parent_id"), default=0) or 0
        if parent_id <= 0:
            raise ChannelValidationError(f"[ldxp] 商品 {gid_int} 缺少 parent_id，无法更新代理定价")

        cost_val = _to_opt_float(raw.get("cost_price"))
        if cost_val is None or cost_val <= 0:
            cost_val = existing.cost_price if existing.cost_price > 0 else None
        retail_val = _to_opt_float(raw.get("parent_price"))
        min_lim = _to_opt_float(raw.get("agent_price_limit"))
        if min_lim is not None and min_lim <= 0:
            min_lim = None

        resolved = resolve_proxy_pricing(
            self.platform,
            pricing_mode=eff_mode,
            markup_rate=markup_rate,
            markup_amount=markup_amount,
            target_price=target_price,
            cost_price=cost_val,
            retail_price=retail_val,
            min_retail_price=min_lim,
        )
        if not resolved.valid:
            raise ChannelValidationError(resolved.error_msg or "链动代理改价参数非法")

        cat_int = _to_int(existing.category_id, default=0) or 0
        if category_id is not None and str(category_id).strip():
            cat_int = _parse_positive_int_id(category_id, "店内分类 ID")

        payload: dict[str, Any] = {
            "goods_id": parent_id,
            "name": existing.name,
            "name_sync": _to_int(raw.get("name_sync"), default=1) or 0,
            "description": str(raw.get("description") or ""),
            "description_sync": _to_int(raw.get("description_sync"), default=1) or 0,
            "category_id": cat_int,
            "add_type": int(resolved.ldxp_add_type),
            "add_rate": round(float(resolved.markup_rate), 3) if resolved.ldxp_add_type == 1 else 0,
            "add_price": round(float(resolved.markup_money), 2) if resolved.ldxp_add_type == 2 else 0,
            "price": round(float(resolved.final_price or 0.0), 2),
        }
        self._post_envelope("/merchantApi/MyParent/connectGoods", payload)
        return self._get_goods_raw(str(gid_int), fetch_stock=False)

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
        gid_int = _parse_positive_int_id(source_goods_id, "货源商品 ID")
        eff_mode = infer_proxy_pricing_mode(
            pricing_mode,
            markup_rate=markup_rate,
            markup_amount=markup_amount,
            target_price=target_price,
        )

        resolved = resolve_proxy_pricing(
            self.platform,
            pricing_mode=eff_mode,
            markup_rate=markup_rate,
            markup_amount=markup_amount,
            target_price=target_price,
            cost_price=cost_price,
            retail_price=retail_price,
            min_retail_price=min_retail_price,
        )
        if not resolved.valid:
            raise ChannelValidationError(resolved.error_msg or "链动代理定价参数非法")

        cat_int = 0
        if str(category_id or "").strip():
            cat_int = _parse_positive_int_id(category_id, "店内分类 ID")

        payload: dict[str, Any] = {
            "goods_id": gid_int,
            "name": clean_text(name),
            "name_sync": 1,
            "description": str(description or ""),
            "description_sync": 1,
            "category_id": cat_int,
            "add_type": int(resolved.ldxp_add_type),
            "add_rate": round(float(resolved.markup_rate), 3) if resolved.ldxp_add_type == 1 else 0,
            "add_price": round(float(resolved.markup_money), 2) if resolved.ldxp_add_type == 2 else 0,
            "price": round(float(resolved.final_price or 0.0), 2),
        }
        body = self._post_envelope("/merchantApi/MyParent/connectGoods", payload)

        # 读回本店商品（含代理铺货品），精确匹配 parent_id == gid_int 拿到新建本店链接
        docked_item: Optional[ChannelGoods] = None
        try:
            _, my_goods = self.list_goods(keywords=clean_text(name)[:20] if name else "", page=1, page_size=50, self_only=False)
            for g in my_goods:
                if g.is_proxy and _to_int(g.raw.get("parent_id")) == gid_int:
                    docked_item = g
                    break
            if docked_item is None and name:
                for g in my_goods:
                    if g.is_proxy and g.name == clean_text(name):
                        docked_item = g
                        break
        except Exception as exc:
            logger.debug("[ldxp] 对接后读回本店商品失败（不影响对接本身）: %s", exc)

        if resolved.ldxp_add_type == 2:
            msg_cn = f"已按固定加价 +¥{resolved.markup_money:.2f}（售价 ¥{(docked_item.price if docked_item else resolved.final_price or 0):.2f}）对接到链动小铺"
        elif resolved.ldxp_add_type == 3:
            msg_cn = "已按「与货源零售价一致」对接到链动小铺"
        else:
            msg_cn = f"已按 +{resolved.markup_rate:g}% 加价对接到链动小铺（买家付款后平台自动向上游拿货直发）"
        return ChannelDockResult(
            platform=self.platform,
            ok=True,
            source_goods_id=str(gid_int),
            supplier_id=clean_text(supplier_id),
            docked_goods_id=docked_item.goods_id if docked_item else "",
            docked_goods_name=docked_item.name if docked_item else clean_text(name),
            docked_price=docked_item.price if docked_item else resolved.final_price,
            docked_item_url=docked_item.item_url if docked_item else "",
            pending_approval=False,
            already_linked=False,
            msg=clean_text(body.get("msg")) or msg_cn,
            raw=dict(body),
        )
