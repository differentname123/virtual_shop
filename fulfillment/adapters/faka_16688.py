# -*- coding: utf-8 -*-
"""16688 卡网平台适配器（真实实时询价 + 商户态/余额检查；自动下单严格 Fail-Closed）。"""
from __future__ import annotations

import json
import re
from typing import Any, Optional
from urllib.parse import quote as url_quote
import uuid

import httpx

from core.config_loader import get_source_proxy_url
from core.human_http import READ_CACHE, SESSION_POOL
from fulfillment.adapters.base import UpstreamAdapter, parse_float, parse_int
from fulfillment.schema import BalanceResult, PurchaseOutcome, PurchaseResult, QuoteResult

_GOODS_NO_RE = re.compile(r"(?:goods[/=]|goods_no=)([A-Za-z0-9_-]{4,64})", re.I)

_16688_ORDER_STATUS_LABELS: dict[int, str] = {
    0: "待支付",
    1: "已付款待发卡",
    2: "已关闭",
    3: "已退款",
    4: "已发卡",
    5: "已完成",
}


def build_alipay_deeplink(pay_url: str) -> str:
    """将标准支付宝 H5/收银台链接封装为手机端一键唤起支付宝 App 的 scheme。"""
    raw = str(pay_url or "").strip()
    if not raw:
        return ""
    if raw.lower().startswith("alipays://"):
        return raw
    if raw.lower().startswith(("http://", "https://")):
        return f"alipays://platformapi/startapp?appId=20000067&url={url_quote(raw, safe='')}"
    return ""


def _extract_16688_card_lines(raw_cards: Any) -> list[str]:
    """将 16688 /shopApi/order/detail 返回的 cards 数组严格规整为逐张卡密列表。"""
    lines: list[str] = []
    if isinstance(raw_cards, str):
        for ln in raw_cards.splitlines():
            s = ln.strip()
            if s:
                lines.append(s)
        return lines
    if isinstance(raw_cards, list):
        for entry in raw_cards:
            if isinstance(entry, str):
                s = entry.strip()
                if s:
                    lines.append(s)
            elif isinstance(entry, dict):
                val = (
                    entry.get("code")
                    or entry.get("card")
                    or entry.get("secret")
                    or entry.get("content")
                    or entry.get("card_secret")
                    or entry.get("card_info")
                )
                card_no = str(entry.get("card_no") or entry.get("account") or "").strip()
                if val not in (None, ""):
                    text = str(val).strip()
                    if card_no and card_no not in text:
                        lines.append(f"{card_no}----{text}")
                    elif text:
                        lines.append(text)
    return lines


def extract_16688_goods_no(remote_sku_id: str) -> str:
    """从纯商品编号（如 G64112613）或 16688 商品链接中提取精确 goods_no。"""
    raw = str(remote_sku_id or "").strip()
    if not raw:
        return ""
    if "://" in raw or "/" in raw or "goods_no=" in raw:
        m = _GOODS_NO_RE.search(raw)
        if m:
            return m.group(1).strip()
        # 兜底取路径最后一段（不含 query）
        tail = raw.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1].strip()
        return tail
    return raw


class Faka16688UpstreamAdapter(UpstreamAdapter):
    """
    16688 卡网适配器。
    实证边界（2026-12-13 核实）：
    - quote()：真实调用公开接口 POST /shopApi/goods/detail 获取实时价格、库存与发货方式；
    - check_balance()：复用既有 channels.faka_16688_merchant 登录会话检测商户在线状态；
    - buy()：16688 未开放商户余额自动代采 API（openApi 已停用，前台下单需外部微信/支付宝支付），
      故严格 Fail-Closed 返回 NOT_CHARGED，绝不伪造下单或误扣款。
    """

    adapter_type = "faka_16688"
    display_name = "16688 卡网（实时询价 / 商户检测，无自动下单 API）"
    supports_auto_buy = False
    requires_upstream_config = False
    sku_hint = "填 16688 商品编号 goods_no（如 G64112613）或完整商品链接"
    notes = "支持无需登录实时询价与既有会话登录态检查；因平台无余额自动下单 API，自动采购时将安全返回未扣款并跳过。"
    config_fields = (
        {"key": "base_url", "label": "平台根地址", "required": False, "secret": False, "placeholder": "默认 https://www.16688.com.cn"},
        {"key": "token", "label": "Merchant-Token(可选)", "required": False, "secret": True, "placeholder": "留空则自动复用本机 16688 商家会话"},
        {"key": "proxy_url", "label": "代理地址(可选)", "required": False, "secret": False, "placeholder": "通常留空直连"},
    )

    def __init__(
        self,
        upstream_id: str = "",
        config: Optional[dict[str, Any]] = None,
        *,
        store: Any = None,
        http_client: Optional[httpx.Client] = None,
    ) -> None:
        super().__init__(upstream_id, config, store=store)
        self._injected_client = http_client

    def _base_url(self) -> str:
        return str(self.config.get("base_url") or "https://www.16688.com.cn").strip().rstrip("/")

    def _post_shop_api(
        self,
        path: str,
        body: dict[str, Any],
        *,
        visitor_key: str = "",
        referer_goods_no: str = "",
    ) -> tuple[int, dict[str, Any], str]:
        """
        统一公开接口请求入口：
        - 生产模式走 `core/human_http.py` 进程级 Chrome TLS 长连接会话池 + 域名级拟人节流与冷却熔断；
        - 离线测试模式使用注入的 `_injected_client` 保持单测确定性。
        """
        vk = str(visitor_key or "").strip()
        extra_headers: dict[str, str] = {"Content-Type": "application/json;charset=UTF-8"}
        if vk:
            # 实证：16688 前端拦截器同时发送 visitor_key 与 visitor-key，建单与查单保持一致即可免邮箱验证码直读卡密
            extra_headers["visitor_key"] = vk
            extra_headers["visitor-key"] = vk

        url = f"{self._base_url()}{path}"
        referer = f"{self._base_url()}/goods/{referer_goods_no}" if referer_goods_no else f"{self._base_url()}/"

        if self._injected_client is not None:
            resp = self._injected_client.post(url, json=body, headers=extra_headers)
            try:
                payload = resp.json()
            except Exception:
                payload = {}
            return int(resp.status_code), (payload if isinstance(payload, dict) else {}), ""

        proxy = get_source_proxy_url("faka_16688", self.config)
        http_resp = SESSION_POOL.request_chrome(
            "POST",
            url,
            pool_key=f"pub16688:{self._base_url()}",
            headers=extra_headers,
            json_body=body,
            proxy_url=proxy,
            timeout=15.0,
            referer=referer,
            is_json_api=True,
        )
        if http_resp.challenge and http_resp.challenge.blocked:
            return http_resp.status_code or 429, {}, http_resp.challenge.detail or "触发平台临时风控冷却"
        if http_resp.error:
            return 0, {}, str(http_resp.error)
        try:
            payload = json.loads(http_resp.text or "{}")
        except Exception:
            payload = {}
        return int(http_resp.status_code), (payload if isinstance(payload, dict) else {}), ""

    def _fetch_goods_detail(
        self,
        goods_no: str,
        *,
        visitor_key: str = "",
        force_refresh: bool = False,
    ) -> tuple[int, dict[str, Any], str]:
        """读取商品详情（生产态 30s 有界只读缓存 + Singleflight，避免算价后立刻建单重复打接口）。"""
        def _do() -> tuple[int, dict[str, Any], str]:
            return self._post_shop_api(
                "/shopApi/goods/detail",
                {"goods_no": goods_no},
                visitor_key=visitor_key,
                referer_goods_no=goods_no,
            )

        if self._injected_client is not None:
            return _do()
        return READ_CACHE.get_or_fetch(
            f"pub16688:detail:{self._base_url()}:{goods_no}",
            ttl_seconds=30.0,
            fetch_fn=_do,
            should_cache=lambda r: r[0] == 200 and parse_int(r[1].get("code")) == 1,
            force_refresh=force_refresh,
        )

    def _fetch_payment_list(
        self,
        shop_no: str,
        goods_no: str,
        *,
        visitor_key: str = "",
        force_refresh: bool = False,
    ) -> tuple[int, dict[str, Any], str]:
        """读取店铺支付通道列表（生产态 10 分钟缓存：同店支付通道极少变更，大幅削减无谓请求）。"""
        def _do() -> tuple[int, dict[str, Any], str]:
            return self._post_shop_api(
                "/shopApi/payment/list",
                {"shop_no": shop_no, "goods_no": goods_no},
                visitor_key=visitor_key,
                referer_goods_no=goods_no,
            )

        if self._injected_client is not None:
            return _do()
        return READ_CACHE.get_or_fetch(
            f"pub16688:paylist:{self._base_url()}:{shop_no}:{goods_no}",
            ttl_seconds=600.0,
            fetch_fn=_do,
            should_cache=lambda r: r[0] == 200 and parse_int(r[1].get("code")) == 1,
            force_refresh=force_refresh,
        )

    @staticmethod
    def _pick_payment_channel(channels: list[Any], preferred_code: str = "alipay") -> Optional[dict[str, Any]]:
        pref = str(preferred_code or "alipay").strip().lower()
        valid = [c for c in channels if isinstance(c, dict) and c.get("id") is not None]
        if not valid:
            return None
        for ch in valid:
            ptype = ch.get("paytype") if isinstance(ch.get("paytype"), dict) else {}
            code = str(ptype.get("code") or ch.get("code") or "").strip().lower()
            name = str(ch.get("name") or ch.get("show_name") or "").strip().lower()
            if code == pref or (pref == "alipay" and ("alipay" in code or "支付宝" in name)) or (pref == "wxpay" and ("wx" in code or "微信" in name)):
                return ch
        return valid[0]

    def quote_checkout(
        self,
        remote_sku_id: str,
        *,
        quantity: int = 1,
        channel_code: str = "alipay",
        visitor_key: str = "",
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """
        16688 真实公开结算计价（零登录、零验证码、长连接复用 + 元数据缓存）：
        复用了 30s 商品详情与 10min 通道列表缓存，切数量时仅发 1 次长连接 quotePrice 请求。
        """
        goods_no = extract_16688_goods_no(remote_sku_id)
        qty = max(1, int(quantity or 1))
        if not goods_no:
            return {"ok": False, "error_code": "INVALID_SKU", "error_msg": "16688 商品编号 goods_no 不能为空"}

        try:
            sc1, p1, err1 = self._fetch_goods_detail(goods_no, visitor_key=visitor_key, force_refresh=force_refresh)
            if err1:
                return {"ok": False, "error_code": "RATE_LIMITED_OR_NET", "error_msg": err1}
            if sc1 != 200 or parse_int(p1.get("code")) != 1:
                return {
                    "ok": False,
                    "error_code": "SKU_NOT_FOUND",
                    "error_msg": str(p1.get("msg") or f"商品详情查询失败 (HTTP {sc1})"),
                }
            gdata = p1.get("data") if isinstance(p1.get("data"), dict) else {}
            shop_no = str(gdata.get("shop_no") or "").strip()
            goods_name = str(gdata.get("name") or goods_no).strip()
            base_price = parse_float(gdata.get("price"))
            stock_qty = parse_int(gdata.get("stock_available_quantity"))
            raw_stock_status = str(gdata.get("stock_available_status") or "").strip().lower()
            # 16688 实证：limit_quantity 为「起购数量」（如默认 1），并非单笔上限！
            min_qty = max(1, parse_int(gdata.get("limit_quantity")) or 1)
            delivery_method = str(gdata.get("delivery_method") or "").strip()
            in_stock = (stock_qty is None or stock_qty > 0) and (
                raw_stock_status not in ("0", "out", "empty", "sold_out")
            )

            if not shop_no or base_price is None:
                return {"ok": False, "error_code": "INCOMPLETE_GOODS", "error_msg": "16688 商品缺少 shop_no 或价格字段"}

            sc2, p2, err2 = self._fetch_payment_list(shop_no, goods_no, visitor_key=visitor_key, force_refresh=force_refresh)
            if err2:
                return {"ok": False, "error_code": "RATE_LIMITED_OR_NET", "error_msg": err2}
            raw_list = p2.get("data") if (sc2 == 200 and parse_int(p2.get("code")) == 1) else []
            channels = raw_list if isinstance(raw_list, list) else (raw_list.get("list") if isinstance(raw_list, dict) else [])
            chosen = self._pick_payment_channel(channels if isinstance(channels, list) else [], channel_code)
            if chosen is None:
                return {
                    "ok": False,
                    "error_code": "NO_PAYMENT_CHANNEL",
                    "error_msg": str(p2.get("msg") or "该商品当前没有可用的在线支付通道"),
                }

            channel_id = parse_int(chosen.get("id"))
            chosen_ptype = chosen.get("paytype") if isinstance(chosen.get("paytype"), dict) else {}
            chosen_code = str(chosen_ptype.get("code") or chosen.get("code") or channel_code).strip().lower()
            chosen_name = str(chosen.get("show_name") or chosen.get("name") or chosen_code).strip()

            sc3, p3, err3 = self._post_shop_api(
                "/shopApi/payment/quotePrice",
                {
                    "shop_no": shop_no,
                    "goods_no": goods_no,
                    "quantity": qty,
                    "channel_id": channel_id,
                    "coupon_code": "",
                },
                visitor_key=visitor_key,
                referer_goods_no=goods_no,
            )
            if err3:
                return {"ok": False, "error_code": "RATE_LIMITED_OR_NET", "error_msg": err3}
            qdata = p3.get("data") if (sc3 == 200 and parse_int(p3.get("code")) == 1 and isinstance(p3.get("data"), dict)) else {}
            unit_price = parse_float(qdata.get("unit_price"))
            if unit_price is None:
                unit_price = base_price
            goods_amount = parse_float(qdata.get("goods_amount"))
            if goods_amount is None:
                goods_amount = round(unit_price * qty, 2)
            fee = parse_float(qdata.get("fee"))
            if fee is None:
                fee = 0.0
            total_amount = parse_float(qdata.get("total_amount"))
            if total_amount is None:
                total_amount = round(goods_amount + fee, 2)

            return {
                "ok": True,
                "supports_api_create": True,
                "platform": "faka_16688",
                "goods_no": str(gdata.get("goods_no") or goods_no),
                "shop_no": shop_no,
                "goods_name": goods_name,
                "item_url": f"{self._base_url()}/goods/{gdata.get('goods_no') or goods_no}",
                "quantity": qty,
                "unit_price": round(float(unit_price), 4),
                "goods_amount": round(float(goods_amount), 2),
                "fee": round(float(fee), 2),
                "total_amount": round(float(total_amount), 2),
                "currency": "CNY",
                "stock": stock_qty,
                "in_stock": bool(in_stock and (stock_qty is None or stock_qty >= qty)),
                "min_quantity": min_qty,
                "limit_quantity": min_qty,
                "delivery_method": delivery_method,
                "channel_id": channel_id,
                "pay_channel": chosen_code,
                "pay_channel_name": chosen_name,
                "available_channels": [
                    {
                        "id": parse_int(c.get("id")),
                        "code": str((c.get("paytype") or {}).get("code") if isinstance(c.get("paytype"), dict) else (c.get("code") or "")).lower(),
                        "name": str(c.get("show_name") or c.get("name") or ""),
                    }
                    for c in (channels if isinstance(channels, list) else [])
                    if isinstance(c, dict)
                ],
            }
        except Exception as exc:
            return {"ok": False, "error_code": "QUOTE_HTTP_ERROR", "error_msg": f"16688 结算计价异常: {exc}"}

    def create_direct_order(
        self,
        remote_sku_id: str,
        *,
        quantity: int = 1,
        contact_email: str,
        channel_code: str = "alipay",
        visitor_key: str = "",
        prefetched_quote: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """
        16688 真实公开自营直采建单（零登录、零验证码、长连接复用）：
        若调用方已传入刚核验的 `prefetched_quote`，直接复用 shop_no/channel_id 零冗余请求建单！
        """
        email = str(contact_email or "").strip()
        if not email or "@" not in email:
            return {"ok": False, "error_code": "INVALID_EMAIL", "error_msg": "16688 下单需要填写有效联系邮箱（用于查单兜底）"}
        vk = str(visitor_key or "").strip() or uuid.uuid4().hex
        qty = max(1, int(quantity or 1))

        quote_info = (
            prefetched_quote
            if (
                isinstance(prefetched_quote, dict)
                and prefetched_quote.get("ok")
                and prefetched_quote.get("shop_no")
                and prefetched_quote.get("channel_id") is not None
                and int(prefetched_quote.get("quantity") or 0) == qty
            )
            else self.quote_checkout(remote_sku_id, quantity=qty, channel_code=channel_code, visitor_key=vk)
        )
        if not quote_info.get("ok"):
            return quote_info
        if not quote_info.get("in_stock"):
            return {
                "ok": False,
                "error_code": "INSUFFICIENT_STOCK",
                "error_msg": f"16688 该商品库存不足（当前余量 {quote_info.get('stock')}，需要 {qty}）",
            }
        min_qty = max(1, int(quote_info.get("min_quantity") or 1))
        if qty < min_qty:
            return {
                "ok": False,
                "error_code": "BELOW_MIN_QUANTITY",
                "error_msg": f"该商品最低起购 {min_qty} 件，请调大采购数量",
            }

        try:
            sc, payload, err_net = self._post_shop_api(
                "/shopApi/order/create",
                {
                    "shop_no": quote_info["shop_no"],
                    "goods_no": quote_info["goods_no"],
                    "quantity": qty,
                    "contact_email": email,
                    "channel_id": quote_info["channel_id"],
                    "extend": {"visitor_key": vk},
                },
                visitor_key=vk,
                referer_goods_no=str(quote_info["goods_no"]),
            )
            if err_net:
                return {"ok": False, "error_code": "RATE_LIMITED_OR_NET", "error_msg": err_net}
            if sc != 200 or parse_int(payload.get("code")) != 1:
                return {
                    "ok": False,
                    "error_code": "ORDER_CREATE_FAILED",
                    "error_msg": str(payload.get("msg") or f"16688 建单失败 (HTTP {sc})"),
                    "raw": payload,
                }
            odata = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            trade_no = str(odata.get("trade_no") or odata.get("order_no") or "").strip()
            pay_url = str(odata.get("pay_url") or odata.get("url") or "").strip()
            if not trade_no:
                return {
                    "ok": False,
                    "error_code": "MISSING_TRADE_NO",
                    "error_msg": "16688 建单响应缺少订单号 trade_no",
                    "raw": payload,
                }
            alipay_scheme = build_alipay_deeplink(pay_url) if quote_info.get("pay_channel") == "alipay" else ""
            return {
                "ok": True,
                "trade_no": trade_no,
                "pay_url": pay_url,
                "alipay_scheme": alipay_scheme,
                "visitor_key": vk,
                "shop_no": quote_info["shop_no"],
                "goods_no": quote_info["goods_no"],
                "goods_name": quote_info["goods_name"],
                "item_url": quote_info["item_url"],
                "quantity": qty,
                "unit_price": quote_info["unit_price"],
                "fee": quote_info["fee"],
                "total_amount": quote_info["total_amount"],
                "pay_channel": quote_info["pay_channel"],
                "paytype_product": str(odata.get("paytype_product") or ""),
                "raw": odata,
            }
        except Exception as exc:
            return {"ok": False, "error_code": "ORDER_CREATE_HTTP_ERROR", "error_msg": f"16688 建单请求异常: {exc}"}

    def check_direct_order_status(self, trade_no: str, *, visitor_key: str = "") -> dict[str, Any]:
        """轮询 16688 订单支付状态（/shopApi/order/status）：status in (1,4,5) 确认为已付款。"""
        tno = str(trade_no or "").strip()
        if not tno:
            return {"ok": False, "paid": False, "closed": False, "error_msg": "订单号 trade_no 不能为空"}
        try:
            sc, payload, err_net = self._post_shop_api("/shopApi/order/status", {"trade_no": tno}, visitor_key=visitor_key)
            if err_net:
                return {"ok": False, "paid": False, "closed": False, "error_msg": err_net}
            if sc != 200 or parse_int(payload.get("code")) != 1:
                return {
                    "ok": False,
                    "paid": False,
                    "closed": False,
                    "error_msg": str(payload.get("msg") or f"查询订单状态失败 (HTTP {sc})"),
                    "raw": payload,
                }
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            st = parse_int(data.get("status"))
            paid = st in (1, 4, 5)
            closed = st in (2, 3)
            return {
                "ok": True,
                "paid": paid,
                "closed": closed,
                "status_code": st,
                "status_label": _16688_ORDER_STATUS_LABELS.get(st, f"状态{st}") if st is not None else "未知",
                "raw": data,
            }
        except Exception as exc:
            return {"ok": False, "paid": False, "closed": False, "error_msg": f"查询状态异常: {exc}"}

    def fetch_direct_order_cards(self, trade_no: str, *, visitor_key: str = "") -> dict[str, Any]:
        """
        付款后自动提卡（/shopApi/order/detail）：
        因请求携带建单时绑定的同一 visitor_key，16688 免邮箱验证码直接返回 data.cards 与 data.instruction。
        """
        tno = str(trade_no or "").strip()
        vk = str(visitor_key or "").strip()
        if not tno:
            return {"ok": False, "paid": False, "cards": [], "error_msg": "订单号 trade_no 不能为空"}
        try:
            body: dict[str, Any] = {"trade_no": tno}
            if vk:
                body["visitor_key"] = vk
            sc, payload, err_net = self._post_shop_api("/shopApi/order/detail", body, visitor_key=vk)
            if err_net:
                return {"ok": False, "paid": False, "cards": [], "error_msg": err_net}
            if sc != 200 or parse_int(payload.get("code")) != 1:
                return {
                    "ok": False,
                    "paid": False,
                    "cards": [],
                    "error_msg": str(payload.get("msg") or f"提取卡密失败 (HTTP {sc})"),
                    "raw": payload,
                }
            data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
            st = parse_int(data.get("status"))
            paid = st in (1, 4, 5)
            cards = _extract_16688_card_lines(data.get("cards"))
            instruction = str(data.get("instruction") or data.get("use_instructions") or "").strip()
            total_amount = parse_float(data.get("total_amount") or data.get("pay_amount") or data.get("amount"))
            needs_unlock = bool(
                data.get("need_unlock")
                or data.get("delivery_locked")
                or (paid and not cards and st in (4, 5))
            )
            return {
                "ok": True,
                "paid": paid,
                "closed": st in (2, 3),
                "status_code": st,
                "status_label": _16688_ORDER_STATUS_LABELS.get(st, f"状态{st}") if st is not None else "未知",
                "cards": cards,
                "instruction": instruction,
                "total_amount": total_amount,
                "needs_unlock": needs_unlock,
                "raw": data,
            }
        except Exception as exc:
            return {"ok": False, "paid": False, "cards": [], "error_msg": f"提取卡密异常: {exc}"}

    def quote(self, remote_sku_id: str) -> QuoteResult:
        goods_no = extract_16688_goods_no(remote_sku_id)
        if not goods_no:
            return QuoteResult(available=False, error_code="INVALID_SKU", error_msg="16688 goods_no 不能为空")

        try:
            sc, payload, err_net = self._fetch_goods_detail(goods_no)
        except Exception as exc:
            return QuoteResult(
                available=False,
                error_code="QUOTE_HTTP_ERROR",
                error_msg=f"16688 公开询价异常: {exc}",
            )
        if err_net:
            return QuoteResult(
                available=False,
                error_code="RATE_LIMITED_OR_NET",
                error_msg=err_net,
            )

        if sc != 200 or not isinstance(payload, dict) or parse_int(payload.get("code")) != 1:
            msg = str(payload.get("msg") or f"查询失败 (code={payload.get('code')})").strip() if isinstance(payload, dict) else "响应格式无效"
            return QuoteResult(
                available=False,
                error_code="SKU_NOT_FOUND",
                error_msg=msg,
                raw_payload=payload if isinstance(payload, dict) else {},
            )

        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        price = parse_float(data.get("price"))
        stock_qty = parse_int(data.get("stock_available_quantity"))
        raw_stock_status = str(data.get("stock_available_status") or "").strip().lower()
        in_stock = (stock_qty is None or stock_qty > 0) and (
            raw_stock_status not in ("0", "out", "empty", "sold_out")
        )
        available = (price is not None) and in_stock
        return QuoteResult(
            available=available,
            unit_price=price,
            currency="CNY",
            stock=stock_qty,
            title=str(data.get("name") or "").strip(),
            raw_payload={
                "goods_no": data.get("goods_no") or goods_no,
                "shop_no": data.get("shop_no"),
                "delivery_method": data.get("delivery_method"),
                "stock_available_quantity": stock_qty,
                "stock_available_status": data.get("stock_available_status"),
            },
            error_code="" if available else "OUT_OF_STOCK",
            error_msg="" if available else "16688 该商品当前无库存",
        )

    def buy(
        self,
        remote_sku_id: str,
        request_id: str,
        buyer_input: Optional[dict[str, str]] = None,
        *,
        dry_run: bool = False,
    ) -> PurchaseResult:
        del request_id, buyer_input
        if dry_run:
            q = self.quote(remote_sku_id)
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                error_code="AUTO_BUY_UNSUPPORTED",
                error_msg=(
                    f"模拟试跑：16688 实时询价={'可用 ' + str(q.unit_price) + ' CNY' if q.available else q.error_msg}，"
                    "但平台未开放余额自动采购 API，正式提货时将安全跳过此源。"
                ),
            )
        return PurchaseResult(
            outcome=PurchaseOutcome.NOT_CHARGED,
            error_code="AUTO_BUY_UNSUPPORTED",
            error_msg=(
                "16688 未开放商户余额自动代采 API（openApi 已停用，前台结算需外部扫码付款）；"
                "已安全返回未扣款并跳过此源。"
            ),
        )

    def query_order(
        self,
        *,
        upstream_order_id: str = "",
        request_id: str = "",
    ) -> PurchaseResult:
        del upstream_order_id, request_id
        return PurchaseResult(
            outcome=PurchaseOutcome.NOT_CHARGED,
            error_code="QUERY_ORDER_UNSUPPORTED",
            error_msg="16688 无独立 API 代采订单可反查",
        )

    def check_balance(self) -> BalanceResult:
        # 复用既有 channels.faka_16688_merchant 的会话与鉴权机制，不复制双胞胎逻辑
        try:
            from channels.faka_16688_merchant import Faka16688MerchantChannel
            from channels.schema import ChannelAuthError
        except Exception as exc:
            return BalanceResult(ok=False, message=f"加载 16688 商户通道模块失败: {exc}")

        token_override = str(self.config.get("token") or "").strip() or None
        channel = Faka16688MerchantChannel(
            token=token_override,
            base_url=self._base_url(),
            auto_refresh_auth=False,
        )
        try:
            health = channel.verify_auth()
            return BalanceResult(
                ok=bool(health.ok),
                balance=None,
                currency="CNY",
                account_name=health.merchant_id or "16688商户",
                message=f"{health.detail}（注：仅支持实时询价与货架运维，平台无自动代采 API）",
                raw_payload=dict(health.extra or {}),
            )
        except ChannelAuthError as exc:
            return BalanceResult(
                ok=False,
                currency="CNY",
                message=f"16688 商户会话已失效（请重新运行登录刷新会话）: {exc}",
            )
        except Exception as exc:
            return BalanceResult(ok=False, currency="CNY", message=f"16688 连通检查失败: {exc}")
