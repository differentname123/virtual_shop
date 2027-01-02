# -*- coding: utf-8 -*-
"""独角数卡 Next（Dujiao-Next）官方上游 API 适配器（HMAC-SHA256 签名，支持实时询价/自动下单/查单/连通检测）。"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any, Optional
from urllib.parse import urlsplit

import httpx

from core.human_http import CHROME_USER_AGENT, READ_CACHE, SESSION_POOL, TRAFFIC_GUARD, extract_host
from fulfillment.adapters.base import (
    UpstreamAdapter,
    format_cards_display_text,
    parse_float,
    parse_int,
)
from fulfillment.schema import BalanceResult, PurchaseOutcome, PurchaseResult, QuoteResult

_LOW_BALANCE_HINTS = ("balance", "insufficient", "wallet", "credit", "余额不足", "余额不够")
_FULFILLED_STATUSES = {"delivered", "completed", "fulfilled", "finished", "success"}
_PROCESSING_STATUSES = {"pending", "processing", "paid", "delivering", "waiting"}
_NOT_CHARGED_STATUSES = {"canceled", "cancelled", "failed", "closed", "refunded", "expired"}


def sign_dujiao_next_request(
    method: str,
    path: str,
    body_bytes: bytes,
    api_secret: str,
    *,
    timestamp: Optional[int] = None,
) -> tuple[str, str]:
    """
    按 Dujiao-Next 官方上游契约计算 HMAC-SHA256 签名：
    sign_str = "{METHOD}\\n{PATH}\\n{TIMESTAMP}\\n{BODY_MD5}"
    """
    ts = str(int(time.time()) if timestamp is None else int(timestamp))
    clean_path = urlsplit(path).path or path
    body_md5 = hashlib.md5(body_bytes or b"").hexdigest()
    sign_str = f"{method.upper()}\n{clean_path}\n{ts}\n{body_md5}"
    sig = hmac.new(
        str(api_secret).encode("utf-8"),
        sign_str.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    return ts, sig


def _parse_sku_spec(remote_sku_id: str) -> tuple[str, Optional[int]]:
    """支持 '123' 或 'product-slug:123' 两种定位格式。"""
    raw = str(remote_sku_id or "").strip()
    if ":" in raw:
        slug_part, sku_part = raw.rsplit(":", 1)
        return slug_part.strip(), parse_int(sku_part)
    return "", parse_int(raw)


def _extract_cards_payload(data: dict[str, Any]) -> str:
    """从 Dujiao-Next 订单响应中统一提取卡密/交付文本。"""
    for field in ("cards", "card_secrets", "secrets", "delivery_content", "fulfillment"):
        val = data.get(field)
        if val not in (None, "", [], {}):
            if isinstance(val, dict):
                # 嵌套 fulfillment 对象里常含 payload / cards / content
                for sub in ("cards", "payload", "content", "secret", "text"):
                    if val.get(sub) not in (None, "", [], {}):
                        text = format_cards_display_text(val.get(sub))
                        if text:
                            return text
            text = format_cards_display_text(val)
            if text:
                return text
    return ""


class DujiaoNextUpstreamAdapter(UpstreamAdapter):
    """独角数卡 Next 官方对接协议适配器。"""

    adapter_type = "dujiao_next"
    display_name = "独角数卡 Next（官方 API 自动采购）"
    supports_auto_buy = True
    supports_catalog = True
    requires_upstream_config = True
    sku_hint = "填 SKU 数字 ID（如 105），或 '商品slug:SKU_ID'（如 gpt-plus:105，询价更快）"
    notes = "使用官方 HMAC-SHA256 /api/v1/upstream/* 协议；支持自动下单、短轮询等出货与超时反查。"
    config_fields = (
        {"key": "base_url", "label": "站点根地址", "required": True, "secret": False, "placeholder": "https://shop.example.com"},
        {"key": "api_key", "label": "API Key", "required": True, "secret": True, "placeholder": "上游后台生成的 ApiKey"},
        {"key": "api_secret", "label": "API Secret", "required": True, "secret": True, "placeholder": "上游后台生成的 ApiSecret"},
        {"key": "currency", "label": "默认币种(可选)", "required": False, "secret": False, "placeholder": "如 CNY / USD，留空自动从站点读取"},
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

    def _timeout(self) -> float:
        parsed = parse_float(self.config.get("timeout_seconds"))
        return max(3.0, min(parsed or 15.0, 60.0))

    def _poll_seconds(self) -> float:
        parsed = parse_float(self.config.get("poll_seconds"))
        return max(0.0, min(parsed if parsed is not None else 12.0, 30.0))

    def _make_client(self) -> tuple[httpx.Client, bool]:
        if self._injected_client is not None:
            return self._injected_client, False
        # 遵循 AGENTS.md §八：复用持久 Keep-Alive httpx 长连接池并携带现代浏览器 UA（杜绝暴露脚本特征与频繁握手）
        proxy = str(self.config.get("proxy_url") or "").strip()
        pool_key = f"dj:{self.upstream_id or extract_host(self._base_url())}"
        return SESSION_POOL.get_httpx_client(pool_key, proxy_url=proxy, timeout=self._timeout()), False

    def _signed_request(
        self,
        method: str,
        path: str,
        payload: Optional[dict[str, Any]] = None,
    ) -> tuple[int, dict[str, Any], str]:
        base = self._base_url()
        proxy = str(self.config.get("proxy_url") or "").strip()
        if self._injected_client is None:
            TRAFFIC_GUARD.wait_turn(base, proxy_url=proxy)
        api_key = str(self.config.get("api_key") or "").strip()
        api_secret = str(self.config.get("api_secret") or "").strip()
        body_bytes = (
            json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            if payload is not None
            else b""
        )
        ts, sig = sign_dujiao_next_request(method, path, body_bytes, api_secret)
        headers = {
            "User-Agent": CHROME_USER_AGENT,
            "Dujiao-Next-Api-Key": api_key,
            "Dujiao-Next-Timestamp": ts,
            "Dujiao-Next-Signature": sig,
            "Accept": "application/json",
        }
        if payload is not None:
            headers["Content-Type"] = "application/json"

        client, should_close = self._make_client()
        try:
            resp = client.request(
                method.upper(),
                f"{base}{path}",
                content=body_bytes if body_bytes else None,
                headers=headers,
            )
            if self._injected_client is None:
                TRAFFIC_GUARD.observe_response(
                    f"{base}{path}",
                    resp.status_code,
                    dict(resp.headers),
                    resp.text,
                    proxy_url=proxy,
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

    def _public_get_json(self, path: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        base = self._base_url()
        proxy = str(self.config.get("proxy_url") or "").strip()
        if self._injected_client is None:
            TRAFFIC_GUARD.wait_turn(base, proxy_url=proxy)
        client, should_close = self._make_client()
        try:
            resp = client.get(
                f"{base}{path}",
                params=params,
                headers={"Accept": "application/json", "User-Agent": CHROME_USER_AGENT},
            )
            if self._injected_client is None:
                TRAFFIC_GUARD.observe_response(
                    f"{base}{path}",
                    resp.status_code,
                    dict(resp.headers),
                    resp.text,
                    proxy_url=proxy,
                )
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, dict) else {}
        finally:
            if should_close:
                client.close()

    def _detect_currency(self, payload: dict[str, Any]) -> str:
        for key in ("currency", "default_currency"):
            val = str(payload.get(key) or "").strip().upper()
            if val:
                return val
        cfg_cur = str(self.config.get("currency") or "").strip().upper()
        if cfg_cur:
            return cfg_cur
        try:
            if self._injected_client is not None:
                cfg_resp = self._public_get_json("/api/v1/public/config")
            else:
                cfg_resp = READ_CACHE.get_or_fetch(
                    f"dj:pubcfg:{self._base_url()}",
                    ttl_seconds=600.0,
                    fetch_fn=lambda: self._public_get_json("/api/v1/public/config"),
                    should_cache=lambda d: isinstance(d, dict) and bool(d),
                )
            cfg_data = cfg_resp.get("data") if isinstance(cfg_resp.get("data"), dict) else cfg_resp
            for key in ("currency", "default_currency"):
                val = str(cfg_data.get(key) or "").strip().upper()
                if val:
                    return val
        except Exception:
            pass
        return ""

    def quote(self, remote_sku_id: str) -> QuoteResult:
        base = self._base_url()
        if not base:
            return QuoteResult(available=False, error_code="CONFIG_MISSING", error_msg="未配置站点 base_url")

        slug_hint, sku_id = _parse_sku_spec(remote_sku_id)
        if sku_id is None and not slug_hint:
            return QuoteResult(available=False, error_code="INVALID_SKU", error_msg="remote_sku_id 格式无效")

        matched_product: Optional[dict[str, Any]] = None
        matched_sku: Optional[dict[str, Any]] = None

        try:
            if slug_hint:
                resp = self._public_get_json(f"/api/v1/public/products/{slug_hint}")
                prod = resp.get("data") if isinstance(resp.get("data"), dict) else resp
                if isinstance(prod, dict) and prod:
                    matched_product = prod
                    matched_sku = self._pick_sku(prod, sku_id)

            if matched_sku is None and sku_id is not None:
                # 兜底遍历公开商品目录（最多 5 页，避免无界扫描）
                for page in range(1, 6):
                    resp = self._public_get_json(
                        "/api/v1/public/products",
                        params={"page": page, "page_size": 100},
                    )
                    items = self._extract_product_list(resp)
                    if not items:
                        break
                    for prod in items:
                        sku = self._pick_sku(prod, sku_id)
                        if sku is not None:
                            matched_product = prod
                            matched_sku = sku
                            break
                    if matched_sku is not None or len(items) < 100:
                        break
        except Exception as exc:
            return QuoteResult(
                available=False,
                error_code="QUOTE_HTTP_ERROR",
                error_msg=f"询价请求异常: {exc}",
            )

        if matched_product is None or matched_sku is None:
            return QuoteResult(
                available=False,
                error_code="SKU_NOT_FOUND",
                error_msg=f"未在 Dujiao-Next 公开目录中找到 SKU {remote_sku_id}",
            )

        price = parse_float(
            matched_sku.get("price")
            or matched_sku.get("price_amount")
            or matched_product.get("price_amount")
            or matched_product.get("price")
        )
        currency = self._detect_currency(matched_sku) or self._detect_currency(matched_product)

        is_active = matched_sku.get("is_active", True) and matched_product.get("is_active", True)
        stock = self._parse_sku_stock(matched_sku, matched_product)
        available = bool(is_active) and (stock is None or stock > 0) and (price is not None)

        title = self._extract_title(matched_product, matched_sku)
        return QuoteResult(
            available=available,
            unit_price=price,
            currency=currency,
            stock=stock,
            title=title,
            raw_payload={"product_id": matched_product.get("id"), "sku": matched_sku},
            error_code="" if available else "OUT_OF_STOCK",
            error_msg="" if available else "商品已下架或暂无库存",
        )

    @staticmethod
    def _extract_product_list(resp: dict[str, Any]) -> list[dict[str, Any]]:
        data = resp.get("data")
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
        if isinstance(data, dict):
            for k in ("items", "list", "products", "rows"):
                if isinstance(data.get(k), list):
                    return [x for x in data[k] if isinstance(x, dict)]
        return []

    @staticmethod
    def _pick_sku(prod: dict[str, Any], sku_id: Optional[int]) -> Optional[dict[str, Any]]:
        skus = prod.get("skus")
        if isinstance(skus, list) and skus:
            if sku_id is not None:
                for sku in skus:
                    if isinstance(sku, dict) and parse_int(sku.get("id")) == sku_id:
                        return sku
                return None
            first = skus[0]
            return first if isinstance(first, dict) else None
        if sku_id is not None and parse_int(prod.get("id")) == sku_id:
            return prod
        return None

    @staticmethod
    def _parse_sku_stock(sku: dict[str, Any], prod: dict[str, Any]) -> Optional[int]:
        for obj in (sku, prod):
            if obj.get("stock_unlimited") is True or obj.get("is_unlimited") is True:
                return None
            for key in ("available_stock", "stock", "stock_count", "auto_stock_available", "manual_stock_total"):
                if key in obj and obj.get(key) is not None:
                    val = parse_int(obj.get(key))
                    if val is not None:
                        return None if val < 0 else val
        return None

    @staticmethod
    def _extract_title(prod: dict[str, Any], sku: dict[str, Any]) -> str:
        raw_title = prod.get("title") or prod.get("name") or ""
        if isinstance(raw_title, dict):
            raw_title = raw_title.get("zh-CN") or raw_title.get("en-US") or next(iter(raw_title.values()), "")
        sku_title = sku.get("title") or sku.get("name") or sku.get("sku_code") or ""
        if isinstance(sku_title, dict):
            sku_title = sku_title.get("zh-CN") or sku_title.get("en-US") or next(iter(sku_title.values()), "")
        title = str(raw_title or "").strip()
        sub = str(sku_title or "").strip()
        return f"{title} / {sub}" if (title and sub and sub != title) else (title or sub)

    def buy(
        self,
        remote_sku_id: str,
        request_id: str,
        buyer_input: Optional[dict[str, str]] = None,
        *,
        dry_run: bool = False,
    ) -> PurchaseResult:
        base = self._base_url()
        api_key = str(self.config.get("api_key") or "").strip()
        api_secret = str(self.config.get("api_secret") or "").strip()
        if not base or not api_key or not api_secret:
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                error_code="CONFIG_MISSING",
                error_msg="Dujiao-Next 缺少 base_url / api_key / api_secret 配置",
            )

        _, sku_id = _parse_sku_spec(remote_sku_id)
        if sku_id is None:
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                error_code="INVALID_SKU",
                error_msg=f"Dujiao-Next 下单需要数字 SKU ID，当前为: {remote_sku_id}",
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
                display_text=f"[模拟试跑] Dujiao-Next SKU={sku_id} 报价 {q.unit_price} {q.currency}（未真实下单）",
                upstream_order_id=f"dryrun_dj_{sku_id}",
                actual_cost=q.unit_price,
                currency=q.currency,
            )

        body: dict[str, Any] = {
            "sku_id": sku_id,
            "quantity": 1,
            "request_no": str(request_id),
        }
        if buyer_input:
            body["manual_form_data"] = dict(buyer_input)

        try:
            status_code, resp, raw_text = self._signed_request("POST", "/api/v1/upstream/orders", body)
        except Exception as exc:
            # 网络异常/超时无法确定上游是否已扣款，必须保守返回 AMBIGUOUS
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                error_code="NETWORK_AMBIGUOUS",
                error_msg=f"Dujiao-Next 下单网络异常/超时（结果不明，严禁重复切源）: {exc}",
            )

        if status_code >= 500:
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                error_code=f"HTTP_{status_code}",
                error_msg=f"Dujiao-Next 服务端返回 {status_code}: {raw_text}",
                raw_payload=resp,
            )

        ok_flag = resp.get("ok")
        if ok_flag is False or status_code in (400, 401, 403, 404, 422):
            err_code = str(resp.get("error_code") or f"HTTP_{status_code}").strip()
            err_msg = str(resp.get("error_message") or resp.get("msg") or resp.get("message") or raw_text).strip()
            low_bal = any(h in f"{err_code} {err_msg}".lower() for h in _LOW_BALANCE_HINTS)
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                error_code=err_code,
                error_msg=err_msg,
                low_balance=low_bal,
                raw_payload=resp,
            )

        data = resp.get("data") if isinstance(resp.get("data"), dict) else resp
        parsed = self._interpret_order_data(data)
        if parsed.outcome != PurchaseOutcome.AMBIGUOUS or not parsed.upstream_order_id:
            return parsed

        # 上游已受理正在异步出卡：短轮询等待出卡，避免立刻返回不明状态
        deadline = time.monotonic() + self._poll_seconds()
        while time.monotonic() < deadline:
            time.sleep(1.5)
            polled = self.query_order(upstream_order_id=parsed.upstream_order_id, request_id=request_id)
            if polled.outcome != PurchaseOutcome.AMBIGUOUS:
                return polled
        return parsed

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
                outcome=PurchaseOutcome.AMBIGUOUS,
                error_code="MISSING_TRADE_NO",
                error_msg="Dujiao-Next 查单需要 upstream_order_id (trade_no)",
            )
        try:
            status_code, resp, raw_text = self._signed_request(
                "GET",
                f"/api/v1/upstream/orders/{trade_no}",
            )
        except Exception as exc:
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                upstream_order_id=trade_no,
                error_code="QUERY_NETWORK_ERROR",
                error_msg=f"查单网络异常: {exc}",
            )

        if status_code == 404:
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                upstream_order_id=trade_no,
                error_code="ORDER_NOT_FOUND",
                error_msg="上游确认订单不存在",
                raw_payload=resp,
            )
        if status_code >= 500 or not resp:
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                upstream_order_id=trade_no,
                error_code=f"HTTP_{status_code}",
                error_msg=f"查单返回异常状态 {status_code}: {raw_text}",
                raw_payload=resp,
            )

        data = resp.get("data") if isinstance(resp.get("data"), dict) else resp
        return self._interpret_order_data(data, fallback_trade_no=trade_no)

    def _interpret_order_data(
        self,
        data: dict[str, Any],
        *,
        fallback_trade_no: str = "",
    ) -> PurchaseResult:
        trade_no = str(
            data.get("trade_no") or data.get("order_no") or data.get("id") or fallback_trade_no
        ).strip()
        status = str(data.get("status") or "").strip().lower()
        cost = parse_float(data.get("amount") or data.get("total_amount") or data.get("price"))
        currency = str(data.get("currency") or self.config.get("currency") or "").strip().upper()
        display_text = _extract_cards_payload(data)

        if display_text and status not in _NOT_CHARGED_STATUSES:
            return PurchaseResult(
                outcome=PurchaseOutcome.SUCCESS,
                display_text=display_text,
                upstream_order_id=trade_no,
                actual_cost=cost,
                currency=currency,
                raw_payload=data,
            )
        if status in _NOT_CHARGED_STATUSES:
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                upstream_order_id=trade_no,
                actual_cost=cost,
                currency=currency,
                error_code=f"ORDER_{status.upper()}",
                error_msg=f"上游订单状态为 {status}",
                raw_payload=data,
            )
        if status in _FULFILLED_STATUSES and not display_text:
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                upstream_order_id=trade_no,
                actual_cost=cost,
                currency=currency,
                error_code="EMPTY_DELIVERY_PAYLOAD",
                error_msg="上游显示已履约但未返回卡密内容，需人工核查上游订单",
                raw_payload=data,
            )
        return PurchaseResult(
            outcome=PurchaseOutcome.AMBIGUOUS,
            upstream_order_id=trade_no,
            actual_cost=cost,
            currency=currency,
            error_code=f"ORDER_{status.upper() or 'PROCESSING'}",
            error_msg="上游订单仍在处理中，请稍后查单核实",
            raw_payload=data,
        )

    def check_balance(self) -> BalanceResult:
        base = self._base_url()
        api_key = str(self.config.get("api_key") or "").strip()
        api_secret = str(self.config.get("api_secret") or "").strip()
        if not base or not api_key or not api_secret:
            return BalanceResult(ok=False, message="缺少 base_url / api_key / api_secret")
        try:
            status_code, resp, raw_text = self._signed_request("POST", "/api/v1/upstream/ping", {})
        except Exception as exc:
            return BalanceResult(ok=False, message=f"连通测试异常: {exc}")
        if status_code >= 400 or resp.get("ok") is False:
            msg = str(resp.get("error_message") or resp.get("message") or raw_text or f"HTTP {status_code}")
            return BalanceResult(ok=False, message=f"签名或鉴权失败: {msg}", raw_payload=resp)
        data = resp.get("data") if isinstance(resp.get("data"), dict) else resp
        bal = parse_float(data.get("balance") or data.get("wallet_balance"))
        cur = str(data.get("currency") or self.config.get("currency") or "").strip().upper()
        acct = str(data.get("site_name") or data.get("merchant") or self.upstream_id or base)
        return BalanceResult(
            ok=True,
            balance=bal,
            currency=cur,
            account_name=acct,
            message="Dujiao-Next 签名与连通性正常",
            raw_payload=resp,
        )

    def list_catalog(self, *, keyword: str = "", limit: int = 100) -> dict[str, Any]:
        """拉取独角数卡 Next 公开在售商品与 SKU 列表。"""
        base = self._base_url()
        if not base:
            return {
                "ok": False,
                "supported": True,
                "source_mode": "public",
                "items": [],
                "total": 0,
                "message": "请先配置站点根地址 (base_url)",
            }
        cap = max(1, min(int(limit or 100), 200))
        kw = str(keyword or "").strip().lower()
        try:
            resp = self._public_get_json("/api/v1/public/products", params={"page": 1, "page_size": 100})
        except Exception as exc:
            return {
                "ok": False,
                "supported": True,
                "source_mode": "public",
                "items": [],
                "total": 0,
                "message": f"拉取独角数卡商品列表失败: {exc}",
            }

        prods = self._extract_product_list(resp)
        items: list[dict[str, Any]] = []
        for prod in prods:
            slug = str(prod.get("slug") or "").strip()
            skus = prod.get("skus") if isinstance(prod.get("skus"), list) and prod.get("skus") else [prod]
            for sku in skus:
                if not isinstance(sku, dict):
                    continue
                sku_id = parse_int(sku.get("id"))
                title = self._extract_title(prod, sku)
                price = parse_float(
                    sku.get("price") or sku.get("price_amount") or prod.get("price_amount") or prod.get("price")
                )
                currency = self._detect_currency(sku) or self._detect_currency(prod) or "CNY"
                stock = self._parse_sku_stock(sku, prod)
                is_active = bool(sku.get("is_active", True) and prod.get("is_active", True))
                in_stock = is_active and (stock is None or stock > 0)
                binding_sku = f"{slug}:{sku_id}" if (slug and sku_id is not None) else str(sku_id or slug)
                if kw and not all(tok in f"{title} {binding_sku}".lower() for tok in kw.split()):
                    continue
                items.append(
                    {
                        "id": sku_id,
                        "name": title,
                        "category": str(prod.get("category_name") or "").strip(),
                        "price": price,
                        "currency": currency,
                        "stock_raw": stock,
                        "stock_label": "充足" if (stock is None and in_stock) else (str(stock) if stock is not None else "缺货"),
                        "in_stock": in_stock,
                        "delivery_way": "auto",
                        "shared_code": str(sku_id or ""),
                        "binding_sku": binding_sku,
                        "needs_detail": False,
                        "cover": "",
                    }
                )
        return {
            "ok": True,
            "supported": True,
            "source_mode": "public",
            "items": items[:cap],
            "total": len(items),
            "message": f"已拉取 {len(items)} 个独角数卡 SKU",
        }
