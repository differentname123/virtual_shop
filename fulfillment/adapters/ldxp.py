# -*- coding: utf-8 -*-
"""链动小铺（wzyp.cn / ldxp.cn）平台适配器（真实实时询价 + 公开订单反查 + 商户钱包查询；自动下单严格 Fail-Closed）。"""
from __future__ import annotations

import re
from typing import Any, Optional

import httpx

from fulfillment.adapters.base import (
    UpstreamAdapter,
    format_cards_display_text,
    parse_float,
    parse_int,
)
from fulfillment.schema import BalanceResult, PurchaseOutcome, PurchaseResult, QuoteResult

_GOODS_KEY_RE = re.compile(r"(?:goods|item|detail)/([A-Za-z0-9_-]{3,40})", re.I)


def extract_ldxp_goods_key(remote_sku_id: str) -> str:
    """从纯 goods_key（如 2kntfp）或链动商品链接中提取精确 goods_key。"""
    raw = str(remote_sku_id or "").strip()
    if not raw:
        return ""
    if "://" in raw or "/" in raw:
        m = _GOODS_KEY_RE.search(raw)
        if m:
            return m.group(1).strip()
        tail = raw.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1].strip()
        return tail
    return raw


class LdxpUpstreamAdapter(UpstreamAdapter):
    """
    链动小铺（wzyp.cn）适配器。
    实证边界（2026-12-13 核实）：
    - quote()：真实调用公开接口 POST /shopApi/Shop/goodsInfo（通过 Chrome TLS 指纹通道）；
    - query_order()：真实调用公开接口 POST /shopApi/Order/info 按单号查单；
    - check_balance()：复用既有 channels.ldxp_merchant 会话并读取 /merchantApi/wallet/info；
    - buy()：平台结算接口 /shopApi/Pay/order 仅支持支付宝/微信等外部支付通道，无纯余额自动代采 API，
      故严格 Fail-Closed 返回 NOT_CHARGED，绝不误判或假成功。
    """

    adapter_type = "ldxp"
    display_name = "链动小铺（实时询价 / 查单 / 钱包查询，无自动下单 API）"
    supports_auto_buy = False
    requires_upstream_config = False
    sku_hint = "填链动商品 goods_key（如 2kntfp）或完整商品链接"
    notes = "支持公开实时询价、公开按单查单与商户钱包余额检测；因无纯余额自动代采 API，自动采购将安全返回未扣款并跳过。"
    config_fields = (
        {"key": "base_url", "label": "平台根地址", "required": False, "secret": False, "placeholder": "默认 https://wzyp.cn"},
        {"key": "token", "label": "Merchant-Token(可选)", "required": False, "secret": True, "placeholder": "留空则自动复用本机链动商家会话"},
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
        return str(self.config.get("base_url") or "https://wzyp.cn").strip().rstrip("/")

    def _post_public_json(self, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        url = f"{self._base_url()}{path}"
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json;charset=UTF-8",
            "Origin": self._base_url(),
            "Referer": f"{self._base_url()}/",
        }
        if self._injected_client is not None:
            resp = self._injected_client.post(url, json=body, headers=headers)
            try:
                data = resp.json()
            except Exception:
                data = {}
            return resp.status_code, data if isinstance(data, dict) else {}

        proxy = str(self.config.get("proxy_url") or "").strip() or None
        # 优先使用 curl_cffi Chrome TLS 指纹穿透阿里云 ESA，失败再回退 httpx
        try:
            from curl_cffi import requests as curl_requests  # type: ignore

            proxies = {"http": proxy, "https": proxy} if proxy else None
            resp = curl_requests.post(
                url,
                json=body,
                headers=headers,
                impersonate="chrome124",
                timeout=15,
                proxies=proxies,
            )
            try:
                data = resp.json()
            except Exception:
                data = {}
            return int(resp.status_code), data if isinstance(data, dict) else {}
        except ImportError:
            kwargs: dict[str, Any] = {"timeout": 15.0, "follow_redirects": True}
            if proxy:
                kwargs["proxy"] = proxy
            with httpx.Client(**kwargs) as client:
                resp = client.post(url, json=body, headers=headers)
                try:
                    data = resp.json()
                except Exception:
                    data = {}
                return resp.status_code, data if isinstance(data, dict) else {}

    def quote(self, remote_sku_id: str) -> QuoteResult:
        goods_key = extract_ldxp_goods_key(remote_sku_id)
        if not goods_key:
            return QuoteResult(available=False, error_code="INVALID_SKU", error_msg="链动 goods_key 不能为空")

        try:
            status_code, payload = self._post_public_json("/shopApi/Shop/goodsInfo", {"goods_key": goods_key})
        except Exception as exc:
            return QuoteResult(
                available=False,
                error_code="QUOTE_HTTP_ERROR",
                error_msg=f"链动公开询价异常: {exc}",
            )

        if status_code != 200 or parse_int(payload.get("code")) != 1:
            msg = str(payload.get("msg") or f"查询失败 (HTTP {status_code})").strip()
            return QuoteResult(
                available=False,
                error_code="SKU_NOT_FOUND",
                error_msg=msg,
                raw_payload=payload,
            )

        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        price = parse_float(
            data.get("real_price") if data.get("real_price") not in (None, "") else data.get("price")
        )
        stock_val = parse_int(
            data.get("stock")
            if data.get("stock") is not None
            else (data.get("card_count") if data.get("card_count") is not None else data.get("surplus"))
        )
        status_val = parse_int(data.get("status"))
        # 链动商品 status == 1 为在售；若接口未返回库存字段，按在售状态放行但仍要求有明确价格
        is_on = True if status_val is None else (status_val == 1)
        in_stock = stock_val is None or stock_val > 0
        available = is_on and in_stock and (price is not None)
        return QuoteResult(
            available=available,
            unit_price=price,
            currency="CNY",
            stock=stock_val,
            title=str(data.get("name") or "").strip(),
            raw_payload={
                "goods_key": data.get("goods_key") or goods_key,
                "goods_type": data.get("goods_type"),
                "status": status_val,
                "stock": stock_val,
            },
            error_code="" if available else "OUT_OF_STOCK",
            error_msg="" if available else "链动该商品已下架或无库存",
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
                    f"模拟试跑：链动实时询价={'可用 ' + str(q.unit_price) + ' CNY' if q.available else q.error_msg}，"
                    "但平台无纯余额自动代采 API，正式提货时将安全跳过此源。"
                ),
            )
        return PurchaseResult(
            outcome=PurchaseOutcome.NOT_CHARGED,
            error_code="AUTO_BUY_UNSUPPORTED",
            error_msg=(
                "链动小铺（wzyp.cn）未开放商户余额自动代采 API（前台 /shopApi/Pay/order 仅走支付宝/微信付款）；"
                "已安全返回未扣款并跳过此源。"
            ),
        )

    def query_order(
        self,
        *,
        upstream_order_id: str = "",
        request_id: str = "",
    ) -> PurchaseResult:
        del request_id
        trade_no = str(upstream_order_id or "").strip()
        if not trade_no:
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                error_code="MISSING_TRADE_NO",
                error_msg="链动查单需要订单号 trade_no",
            )
        try:
            status_code, payload = self._post_public_json("/shopApi/Order/info", {"trade_no": trade_no})
        except Exception as exc:
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                upstream_order_id=trade_no,
                error_code="QUERY_NETWORK_ERROR",
                error_msg=f"链动查单异常: {exc}",
            )
        if status_code >= 500:
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                upstream_order_id=trade_no,
                error_code=f"HTTP_{status_code}",
                error_msg="链动查单服务端异常",
                raw_payload=payload,
            )
        if parse_int(payload.get("code")) != 1:
            msg = str(payload.get("msg") or "订单不存在或未付款").strip()
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                upstream_order_id=trade_no,
                error_code="ORDER_NOT_FOUND",
                error_msg=msg,
                raw_payload=payload,
            )
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        cost = parse_float(data.get("real_price") or data.get("total_price") or data.get("price"))
        cards = data.get("cards") or data.get("card_list") or data.get("content") or data.get("secret")
        display_text = format_cards_display_text(cards)
        if display_text:
            return PurchaseResult(
                outcome=PurchaseOutcome.SUCCESS,
                display_text=display_text,
                upstream_order_id=trade_no,
                actual_cost=cost,
                currency="CNY",
                raw_payload=data,
            )
        return PurchaseResult(
            outcome=PurchaseOutcome.AMBIGUOUS,
            upstream_order_id=trade_no,
            actual_cost=cost,
            currency="CNY",
            error_code="NOT_DELIVERED_YET",
            error_msg="链动订单已查询到但尚未返回卡密内容",
            raw_payload=data,
        )

    def check_balance(self) -> BalanceResult:
        try:
            from channels.ldxp_merchant import LdxpMerchantChannel
            from channels.schema import ChannelAuthError
        except Exception as exc:
            return BalanceResult(ok=False, message=f"加载链动商户通道模块失败: {exc}")

        token_override = str(self.config.get("token") or "").strip() or None
        channel = LdxpMerchantChannel(
            token=token_override,
            base_url=self._base_url(),
            auto_refresh_auth=False,
        )
        try:
            health = channel.verify_auth()
            wallet_bal: Optional[float] = None
            wallet_raw: dict[str, Any] = {}
            try:
                wallet_body = channel._post_envelope("/merchantApi/wallet/info", {})
                wdata = wallet_body.get("data") if isinstance(wallet_body.get("data"), dict) else {}
                wallet_raw = dict(wdata)
                wallet_bal = parse_float(
                    wdata.get("money")
                    if wdata.get("money") is not None
                    else (wdata.get("balance") if wdata.get("balance") is not None else wdata.get("usable_money"))
                )
            except Exception:
                pass
            return BalanceResult(
                ok=bool(health.ok),
                balance=wallet_bal,
                currency="CNY",
                account_name=health.merchant_id or "链动商户",
                message=f"{health.detail}（注：仅支持实时询价、查单与货架运维，无自动代采 API）",
                raw_payload=wallet_raw or dict(health.extra or {}),
            )
        except ChannelAuthError as exc:
            return BalanceResult(
                ok=False,
                currency="CNY",
                message=f"链动商户会话已失效（请重新运行登录刷新会话）: {exc}",
            )
        except Exception as exc:
            return BalanceResult(ok=False, currency="CNY", message=f"链动连通检查失败: {exc}")
