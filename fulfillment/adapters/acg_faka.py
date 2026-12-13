# -*- coding: utf-8 -*-
"""次元发卡（ACG-Faka）官方对接 API 适配器（MD5 ASCII 升序签名，支持询价/自动下单/按单反查）。"""
from __future__ import annotations

import hashlib
from typing import Any, Mapping, Optional

import httpx

from fulfillment.adapters.base import (
    UpstreamAdapter,
    format_cards_display_text,
    parse_float,
    parse_int,
)
from fulfillment.schema import BalanceResult, PurchaseOutcome, PurchaseResult, QuoteResult

_LOW_BALANCE_HINTS = ("余额不足", "余额不够", "insufficient", "balance")


def sign_acg_faka_params(params: Mapping[str, Any], app_key: str) -> str:
    """
    按 ACG-Faka 官方 Shared API 约定计算签名：
    1. 移除 sign 字段及空字符串/None 字段；
    2. 按参数名 ASCII 升序拼接 k1=v1&k2=v2...；
    3. 末尾拼接 &key={app_key} 并取小写 MD5（app_key 绝不随请求体发送）。
    """
    pairs: list[tuple[str, str]] = []
    for k, v in params.items():
        key = str(k).strip()
        if not key or key == "sign" or v is None:
            continue
        val = str(v)
        if val == "":
            continue
        pairs.append((key, val))
    pairs.sort(key=lambda item: item[0])
    query = "&".join(f"{k}={v}" for k, v in pairs)
    sign_source = f"{query}&key={app_key}" if query else f"key={app_key}"
    return hashlib.md5(sign_source.encode("utf-8")).hexdigest()


def _parse_acg_sku_spec(remote_sku_id: str) -> tuple[Optional[int], str, str]:
    """
    支持三种远程 SKU 定位格式：
    - 'CODE123'                    -> (None, 'CODE123', '')
    - '42:CODE123'                 -> (42, 'CODE123', '')
    - '42:CODE123:月卡规格'          -> (42, 'CODE123', '月卡规格')
    """
    raw = str(remote_sku_id or "").strip()
    if not raw:
        return None, "", ""
    parts = [p.strip() for p in raw.split(":")]
    if len(parts) == 1:
        as_int = parse_int(parts[0])
        return as_int, parts[0], ""
    if len(parts) == 2:
        return parse_int(parts[0]), parts[1], ""
    return parse_int(parts[0]), parts[1], ":".join(parts[2:]).strip()


class AcgFakaUpstreamAdapter(UpstreamAdapter):
    """次元发卡（ACG-Faka）官方对接接口适配器。"""

    adapter_type = "acg_faka"
    display_name = "ACG-Faka 次元发卡（官方 API 自动采购）"
    supports_auto_buy = True
    requires_upstream_config = True
    sku_hint = "填对接码（如 CODE123），或 '商品ID:对接码'，或 '商品ID:对接码:规格名'"
    notes = "使用官方 /shared/commodity/trade 与 queryByRequest 协议，MD5 签名；超时会自动按 request_no 反查一次防重复扣款。"
    config_fields = (
        {"key": "base_url", "label": "站点根地址", "required": True, "secret": False, "placeholder": "https://faka.example.com"},
        {"key": "app_id", "label": "对接商户 ID (app_id)", "required": True, "secret": False, "placeholder": "商户后台 app_id"},
        {"key": "app_key", "label": "对接密钥 (app_key)", "required": True, "secret": True, "placeholder": "仅本地签名，绝不发送"},
        {"key": "currency", "label": "币种", "required": False, "secret": False, "placeholder": "默认 CNY"},
        {"key": "proxy_url", "label": "代理地址(可选)", "required": False, "secret": False, "placeholder": "http://127.0.0.1:7890"},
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
        return str(self.config.get("base_url") or "").strip().rstrip("/")

    def _currency(self) -> str:
        return str(self.config.get("currency") or "CNY").strip().upper() or "CNY"

    def _timeout(self) -> float:
        parsed = parse_float(self.config.get("timeout_seconds"))
        return max(3.0, min(parsed or 15.0, 60.0))

    def _make_client(self) -> tuple[httpx.Client, bool]:
        if self._injected_client is not None:
            return self._injected_client, False
        proxy = str(self.config.get("proxy_url") or "").strip() or None
        kwargs: dict[str, Any] = {
            "timeout": self._timeout(),
            "follow_redirects": True,
            "headers": {"User-Agent": "virtual-shop-fulfillment/1.0"},
        }
        if proxy:
            kwargs["proxy"] = proxy
        return httpx.Client(**kwargs), True

    def _signed_post(self, path: str, params: dict[str, Any]) -> tuple[int, dict[str, Any], str]:
        base = self._base_url()
        app_id = str(self.config.get("app_id") or "").strip()
        app_key = str(self.config.get("app_key") or "").strip()
        form = dict(params)
        form["app_id"] = app_id
        form["sign"] = sign_acg_faka_params(form, app_key)

        client, should_close = self._make_client()
        try:
            resp = client.post(
                f"{base}{path}",
                data=form,
                headers={"Accept": "application/json"},
            )
            try:
                data = resp.json()
                if not isinstance(data, dict):
                    data = {"raw": data}
            except Exception:
                data = {}
            return resp.status_code, data, resp.text[:400]
        finally:
            if should_close:
                client.close()

    def quote(self, remote_sku_id: str) -> QuoteResult:
        base = self._base_url()
        if not base:
            return QuoteResult(available=False, error_code="CONFIG_MISSING", error_msg="未配置 base_url")

        commodity_id, shared_code, _ = _parse_acg_sku_spec(remote_sku_id)
        if commodity_id is None and not shared_code:
            return QuoteResult(available=False, error_code="INVALID_SKU", error_msg="remote_sku_id 不能为空")

        # 优先使用公开详情接口（无需登录，单次直查）
        if commodity_id is not None:
            client, should_close = self._make_client()
            try:
                resp = client.get(
                    f"{base}/user/api/index/commodityDetail",
                    params={"id": commodity_id},
                    headers={"Accept": "application/json"},
                )
                payload = resp.json() if resp.status_code == 200 else {}
            except Exception as exc:
                return QuoteResult(available=False, error_code="QUOTE_HTTP_ERROR", error_msg=f"询价异常: {exc}")
            finally:
                if should_close:
                    client.close()

            data = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else {}
            if payload.get("code") == 200 and data:
                return self._build_quote_from_item(data)

        # 回退使用签名货源目录接口按 shared_code 精确查找
        app_id = str(self.config.get("app_id") or "").strip()
        app_key = str(self.config.get("app_key") or "").strip()
        if not app_id or not app_key:
            return QuoteResult(
                available=False,
                error_code="QUOTE_UNAVAILABLE",
                error_msg="未查到商品详情，且缺少 app_id/app_key 无法查询对接列表",
            )
        try:
            _, resp, _ = self._signed_post("/shared/commodity/items", {})
        except Exception as exc:
            return QuoteResult(available=False, error_code="QUOTE_HTTP_ERROR", error_msg=f"对接列表询价异常: {exc}")

        items = resp.get("data") if isinstance(resp.get("data"), list) else []
        for item in items:
            if not isinstance(item, dict):
                continue
            item_code = str(item.get("shared_code") or item.get("code") or "").strip()
            if shared_code and item_code == shared_code:
                return self._build_quote_from_item(item)
            if commodity_id is not None and parse_int(item.get("id")) == commodity_id:
                return self._build_quote_from_item(item)
        return QuoteResult(
            available=False,
            error_code="SKU_NOT_FOUND",
            error_msg=f"未在 ACG-Faka 中找到对接商品 {remote_sku_id}",
        )

    def _build_quote_from_item(self, item: dict[str, Any]) -> QuoteResult:
        price = parse_float(
            item.get("shared_price")
            if item.get("shared_price") not in (None, "")
            else (item.get("user_price") if item.get("user_price") not in (None, "") else item.get("price"))
        )
        stock = parse_int(
            item.get("card_count")
            if item.get("card_count") is not None
            else item.get("stock")
        )
        status_val = item.get("status")
        # ACG-Faka 中 status == 1 通常表示上架
        is_on = True if status_val is None else (str(status_val) in ("1", "true", "True"))
        available = is_on and (price is not None) and (stock is None or stock > 0)
        return QuoteResult(
            available=available,
            unit_price=price,
            currency=self._currency(),
            stock=stock,
            title=str(item.get("name") or "").strip(),
            raw_payload=item,
            error_code="" if available else "OUT_OF_STOCK",
            error_msg="" if available else "商品已下架或无库存",
        )

    def buy(
        self,
        remote_sku_id: str,
        request_id: str,
        buyer_input: Optional[dict[str, str]] = None,
        *,
        dry_run: bool = False,
    ) -> PurchaseResult:
        base = self._base_url()
        app_id = str(self.config.get("app_id") or "").strip()
        app_key = str(self.config.get("app_key") or "").strip()
        if not base or not app_id or not app_key:
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                error_code="CONFIG_MISSING",
                error_msg="ACG-Faka 缺少 base_url / app_id / app_key 配置",
            )

        _, shared_code, sku_spec = _parse_acg_sku_spec(remote_sku_id)
        if not shared_code:
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                error_code="INVALID_SKU",
                error_msg="remote_sku_id 缺少对接码 shared_code",
            )

        if dry_run:
            q = self.quote(remote_sku_id)
            if not q.available:
                return PurchaseResult(
                    outcome=PurchaseOutcome.NOT_CHARGED,
                    error_code=q.error_code or "UNAVAILABLE",
                    error_msg=f"模拟试跑失败: {q.error_msg}",
                )
            return PurchaseResult(
                outcome=PurchaseOutcome.SUCCESS,
                display_text=f"[模拟试跑] ACG-Faka code={shared_code} 报价 {q.unit_price} {q.currency}（未真实下单）",
                upstream_order_id=f"dryrun_acg_{shared_code}",
                actual_cost=q.unit_price,
                currency=q.currency,
            )

        params: dict[str, Any] = {
            "shared_code": shared_code,
            "num": 1,
            "request_no": str(request_id),
        }
        if sku_spec:
            params["sku"] = sku_spec
        if buyer_input:
            if buyer_input.get("contact"):
                params["contact"] = buyer_input["contact"]
            for k, v in buyer_input.items():
                if k not in params and str(v).strip():
                    params[k] = str(v).strip()

        try:
            status_code, resp, raw_text = self._signed_post("/shared/commodity/trade", params)
        except Exception as exc:
            # 超时/断网时先按 request_no 反查一次，避免盲目判失败或双花
            recovered = self.query_order(request_id=request_id)
            if recovered.outcome == PurchaseOutcome.SUCCESS:
                return recovered
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                error_code="NETWORK_AMBIGUOUS",
                error_msg=f"ACG-Faka 下单超时且补查未确认: {exc}",
            )

        if status_code >= 500:
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                error_code=f"HTTP_{status_code}",
                error_msg=f"ACG-Faka 服务端返回 {status_code}: {raw_text}",
                raw_payload=resp,
            )

        code = parse_int(resp.get("code"))
        if code != 200:
            msg = str(resp.get("msg") or resp.get("message") or raw_text).strip()
            low_bal = any(h in msg.lower() for h in _LOW_BALANCE_HINTS)
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                error_code=f"ACG_{code if code is not None else status_code}",
                error_msg=msg or "ACG-Faka 拒绝下单",
                low_balance=low_bal,
                raw_payload=resp,
            )

        data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
        return self._interpret_trade_data(data)

    def query_order(
        self,
        *,
        upstream_order_id: str = "",
        request_id: str = "",
    ) -> PurchaseResult:
        if str(request_id or "").strip():
            path = "/shared/commodity/queryByRequest"
            params: dict[str, Any] = {"request_no": str(request_id).strip()}
        elif str(upstream_order_id or "").strip():
            path = "/shared/commodity/query"
            params = {"trade_no": str(upstream_order_id).strip()}
        else:
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                error_code="MISSING_ORDER_ID",
                error_msg="ACG-Faka 查单需要 request_id 或 upstream_order_id",
            )

        try:
            status_code, resp, raw_text = self._signed_post(path, params)
        except Exception as exc:
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                upstream_order_id=upstream_order_id,
                error_code="QUERY_NETWORK_ERROR",
                error_msg=f"ACG-Faka 查单网络异常: {exc}",
            )

        if status_code >= 500 or not resp:
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                upstream_order_id=upstream_order_id,
                error_code=f"HTTP_{status_code}",
                error_msg=f"ACG-Faka 查单服务端异常: {raw_text}",
                raw_payload=resp,
            )

        code = parse_int(resp.get("code"))
        if code != 200:
            msg = str(resp.get("msg") or resp.get("message") or "").strip()
            # 只有明确提示“订单不存在”才可判 NOT_CHARGED；其他不明错误保守判 AMBIGUOUS
            if any(k in msg for k in ("不存在", "未找到", "not found", "NOT_FOUND")):
                return PurchaseResult(
                    outcome=PurchaseOutcome.NOT_CHARGED,
                    upstream_order_id=upstream_order_id,
                    error_code="ORDER_NOT_FOUND",
                    error_msg=msg,
                    raw_payload=resp,
                )
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                upstream_order_id=upstream_order_id,
                error_code=f"ACG_QUERY_{code}",
                error_msg=msg or "查单结果不明确",
                raw_payload=resp,
            )

        data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
        return self._interpret_trade_data(data, fallback_trade_no=upstream_order_id)

    def _interpret_trade_data(
        self,
        data: dict[str, Any],
        *,
        fallback_trade_no: str = "",
    ) -> PurchaseResult:
        trade_no = str(data.get("trade_no") or data.get("order_no") or fallback_trade_no).strip()
        cost = parse_float(data.get("amount") or data.get("total_amount") or data.get("price"))
        display_text = format_cards_display_text(
            data.get("secret") or data.get("cards") or data.get("card") or data.get("content")
        )
        if display_text:
            return PurchaseResult(
                outcome=PurchaseOutcome.SUCCESS,
                display_text=display_text,
                upstream_order_id=trade_no,
                actual_cost=cost,
                currency=self._currency(),
                raw_payload=data,
            )
        return PurchaseResult(
            outcome=PurchaseOutcome.AMBIGUOUS,
            upstream_order_id=trade_no,
            actual_cost=cost,
            currency=self._currency(),
            error_code="EMPTY_SECRET",
            error_msg="上游已返回订单但尚未出卡，需稍后查单核实",
            raw_payload=data,
        )

    def check_balance(self) -> BalanceResult:
        base = self._base_url()
        app_id = str(self.config.get("app_id") or "").strip()
        app_key = str(self.config.get("app_key") or "").strip()
        if not base or not app_id or not app_key:
            return BalanceResult(ok=False, message="缺少 base_url / app_id / app_key")
        try:
            status_code, resp, raw_text = self._signed_post("/shared/commodity/items", {})
        except Exception as exc:
            return BalanceResult(ok=False, message=f"连通测试异常: {exc}")
        if status_code >= 400 or parse_int(resp.get("code")) != 200:
            msg = str(resp.get("msg") or resp.get("message") or raw_text or f"HTTP {status_code}")
            return BalanceResult(ok=False, message=f"ACG-Faka 鉴权失败: {msg}", raw_payload=resp)
        items = resp.get("data") if isinstance(resp.get("data"), list) else []
        return BalanceResult(
            ok=True,
            balance=None,
            currency=self._currency(),
            account_name=f"app_id={app_id}",
            message=f"ACG-Faka 签名鉴权正常，可读取 {len(items)} 个对接商品",
            raw_payload={"item_count": len(items)},
        )
