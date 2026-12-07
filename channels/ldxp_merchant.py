# -*- coding: utf-8 -*-
"""链动小铺商家后台 (wzyp.cn / ldxp.cn `/merchantApi/*`) 统一货架运维客户端。"""
from __future__ import annotations

import logging
import re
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
_IMPORT_COUNT_RE = re.compile(r"(?:成功|导入|添加)\D*?(\d+)\s*[条张个]?", re.I)
_DUP_COUNT_RE = re.compile(r"重复\D*?(\d+)\s*[条张个]?", re.I)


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
            "Content-Type": "application/json;charset=UTF-8",
            "Origin": self.base_url,
            "Referer": f"{self.base_url}/merchant/goods/list",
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
