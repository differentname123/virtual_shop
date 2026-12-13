# -*- coding: utf-8 -*-
"""16688 卡网平台适配器（真实实时询价 + 商户态/余额检查；自动下单严格 Fail-Closed）。"""
from __future__ import annotations

import re
from typing import Any, Optional

import httpx

from fulfillment.adapters.base import UpstreamAdapter, parse_float, parse_int
from fulfillment.schema import BalanceResult, PurchaseOutcome, PurchaseResult, QuoteResult

_GOODS_NO_RE = re.compile(r"(?:goods[/=]|goods_no=)([A-Za-z0-9_-]{4,64})", re.I)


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

    def _make_client(self) -> tuple[httpx.Client, bool]:
        if self._injected_client is not None:
            return self._injected_client, False
        proxy = str(self.config.get("proxy_url") or "").strip() or None
        kwargs: dict[str, Any] = {
            "timeout": 15.0,
            "follow_redirects": True,
            "headers": {
                "Accept": "application/json, text/plain, */*",
                "Content-Type": "application/json;charset=UTF-8",
                "Origin": self._base_url(),
                "Referer": f"{self._base_url()}/",
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
            },
        }
        if proxy:
            kwargs["proxy"] = proxy
        return httpx.Client(**kwargs), True

    def quote(self, remote_sku_id: str) -> QuoteResult:
        goods_no = extract_16688_goods_no(remote_sku_id)
        if not goods_no:
            return QuoteResult(available=False, error_code="INVALID_SKU", error_msg="16688 goods_no 不能为空")

        client, should_close = self._make_client()
        try:
            resp = client.post(
                f"{self._base_url()}/shopApi/goods/detail",
                json={"goods_no": goods_no},
            )
            payload = resp.json() if resp.status_code == 200 else {}
        except Exception as exc:
            return QuoteResult(
                available=False,
                error_code="QUOTE_HTTP_ERROR",
                error_msg=f"16688 公开询价异常: {exc}",
            )
        finally:
            if should_close:
                client.close()

        if not isinstance(payload, dict) or parse_int(payload.get("code")) != 1:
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
        stock_status = parse_int(data.get("stock_available_status"))
        in_stock = (stock_qty is None or stock_qty > 0) and (stock_status is None or stock_status != 0)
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
                "stock_available_status": stock_status,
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
