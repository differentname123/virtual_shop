# -*- coding: utf-8 -*-
"""NonVoIP V1 上游适配器（美国 AT&T / T-Mobile / Verizon 实体卡，单次不收码不扣费 + 30天长效）。

2027-01-02 实时登录实测契约验证：
- GET  /api/v1/account -> {"success": true, "data": {"name", "email", "balance"}}
- GET  /api/v1/products?type=short-term | long-term -> 含 offers[{offer_id, customer_price, availability_label, is_recommended}]
- POST /api/v1/orders (Header: Idempotency-Key) -> {"type", "service_id", "offer_id", "quoted_price"}
"""
from __future__ import annotations

import re
import time
import uuid
from typing import Any

from ..config import CANONICAL_APP_CATALOG, HubConfig, ProviderAccountConfig
from ..http_transport import PooledHttpTransport
from ..models import (
    MarketQuote,
    ProviderBalance,
    ProviderCapability,
    ProviderError,
    SmsOrder,
    SmsPollResult,
    split_phone,
)
from .base import BaseSmsProvider

_STOCK_NUM_RE = re.compile(r"(\d+)")


def _parse_stock_label(label: str, available: bool) -> int:
    if not available:
        return 0
    m = _STOCK_NUM_RE.search(str(label or ""))
    if m:
        return int(m.group(1))
    return 50 if "limited" in str(label or "").lower() else 100


class NonVoipProvider(BaseSmsProvider):
    capability = ProviderCapability(
        provider_id="nonvoip",
        display_name="NonVoIP (美国三大运营商实卡)",
        pool_type="disposable",
        billing_model="pay_on_sms",
        currency="USD",
        has_live_success_rate=False,  # 无官方成功率百分比，需靠自家成交账本打分
        min_cancel_wait_sec=120,
        supports_cancel_refund=True,
        supports_reuse=True,
        supports_long_term=True,
        cancel_ban_sensitive=False,
        max_recommended_swaps_per_card=5,
        notes="美区 AT&T/T-Mobile/Verizon 真卡；单次 OpenAI/Cursor/Apple/微软/TikTok $0.27、Google/Claude $0.29 且收不到不扣费；加密货币 0% 手续费",
    )

    def __init__(self, hub_cfg: HubConfig, account_cfg: ProviderAccountConfig) -> None:
        super().__init__(hub_cfg, account_cfg)
        base = account_cfg.base_url or "https://nonvoip.com"
        self.transport = PooledHttpTransport(
            self.provider_id,
            [base],
            proxy=account_cfg.proxy,
            timeout_sec=max(20.0, hub_cfg.timeout_sec),
        )

    def _auth_headers(self, *, extra: dict[str, str] | None = None) -> dict[str, str]:
        h = {"Authorization": f"Bearer {self._require_key()}", "Accept": "application/json"}
        if extra:
            h.update(extra)
        return h

    def get_balance(self) -> ProviderBalance:
        if not self.is_key_configured:
            return ProviderBalance(self.provider_id, False, key_configured=False, error="未配置 Bearer API Key")
        assert self.transport is not None
        try:
            payload = self.transport.get_json("/api/v1/account", headers=self._auth_headers())
            data = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else {}
            if not payload.get("success"):
                return ProviderBalance(self.provider_id, False, key_configured=True, error=str(payload.get("error"))[:160])
            bal = float(data.get("balance") or 0.0)
            cny = round(bal * self.hub_cfg.usd_to_cny, 2)
            return ProviderBalance(
                provider=self.provider_id,
                ok=True,
                balance_raw=bal,
                currency="USD",
                balance_cny=cny,
                low_balance=cny < self.account_cfg.low_balance_threshold_cny,
                key_configured=True,
                meta={"email": data.get("email"), "name": data.get("name")},
            )
        except ProviderError as exc:
            return ProviderBalance(self.provider_id, False, key_configured=True, error=exc.message)

    def _load_products(self, order_type: str) -> list[dict[str, Any]]:
        assert self.transport is not None
        payload = self.transport.get_json(
            "/api/v1/products",
            params={"type": order_type},
            headers=self._auth_headers(),
            cache_key=f"nonvoip:products:{order_type}",
            cache_ttl_sec=max(300.0, float(self.hub_cfg.quote_cache_ttl_sec)),
        )
        data = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else {}
        items = data.get("items")
        return items if isinstance(items, list) else []

    def _match_product_item(self, canonical_app: str, items: list[dict[str, Any]]) -> dict[str, Any] | None:
        # 精确关键词匹配，严格防止指鹿为马（如 google 不误匹配 google voice）
        target_map: dict[str, tuple[str, ...]] = {
            "openai": ("chatgpt / openai", "openai", "chatgpt"),
            "google": ("google", "gmail"),
            "google_voice": ("google voice",),
            "claude": ("claude", "anthropic"),
            "cursor": ("cursor",),
            "apple": ("apple",),
            "microsoft": ("microsoft",),
            "tiktok": ("tiktok",),
            "instagram": ("instagram",),
            "facebook": ("facebook",),
            "paypal": ("paypal",),
            "ebay": ("ebay",),
            "discord": ("discord",),
            "whatsapp": ("whatsapp",),
        }
        keywords = target_map.get(canonical_app)
        if not keywords:
            return None
        for kw in keywords:
            for it in items:
                nm = str(it.get("name") or it.get("service_name") or "").strip().lower()
                if nm == kw:
                    return it
        for kw in keywords:
            for it in items:
                nm = str(it.get("name") or it.get("service_name") or "").strip().lower()
                if kw in nm:
                    if canonical_app == "google" and any(bad in nm for bad in ("voice", "pay", "play", "cloud", "ads", "business", "chat")):
                        continue
                    if canonical_app == "apple" and any(bad in nm for bad in ("wallet", "pay", "credit", "fcu", "bank")):
                        continue
                    return it
        return None

    def fetch_quotes(self, canonical_app: str) -> list[MarketQuote]:
        meta = CANONICAL_APP_CATALOG.get(canonical_app) or {}
        if not meta.get("nonvoip") or not self.is_key_configured:
            return []

        quotes: list[MarketQuote] = []
        for order_type, pool_type, dur_label in (
            ("short-term", "disposable", "美区实卡10分钟(收不到退)"),
            ("long-term", "long_term", "美区实卡30天长效"),
        ):
            try:
                items = self._load_products(order_type)
            except ProviderError:
                continue
            item = self._match_product_item(canonical_app, items)
            if not item or not item.get("available"):
                continue
            service_id = str(item.get("service_id") or "")
            offers = item.get("offers") if isinstance(item.get("offers"), list) else []
            for off in offers:
                if not isinstance(off, dict) or not off.get("available", True):
                    continue
                price_usd = float(off.get("customer_price") or 0.0)
                if price_usd <= 0:
                    continue
                stk = _parse_stock_label(str(off.get("stock_label") or off.get("availability_label") or ""), True)
                cny = round(price_usd * self.hub_cfg.usd_to_cny, 3)
                quotes.append(
                    MarketQuote(
                        provider=self.provider_id,
                        pool_type=pool_type,  # type: ignore[arg-type]
                        billing_model="pay_on_sms" if order_type == "short-term" else "pay_on_issue",
                        canonical_app=canonical_app,
                        service_key=service_id,
                        country_code="US",
                        country_name="美国三大运营商实卡 USA",
                        dial_code="+1",
                        operator_or_tier=str(off.get("offer_label") or off.get("offer_id") or ""),
                        nominal_price_raw=price_usd,
                        currency="USD",
                        nominal_price_cny=cny,
                        effective_cost_cny=cny,
                        stock=stk,
                        official_success_rate=None,
                        sample_confidence="unknown",
                        duration_label=dur_label,
                        raw_meta={
                            "order_type": order_type,
                            "service_id": service_id,
                            "offer_id": str(off.get("offer_id") or ""),
                            "quoted_price": str(off.get("customer_price") or ""),
                            "is_recommended": bool(off.get("is_recommended")),
                        },
                    )
                )
        return quotes

    def buy_number(
        self,
        canonical_app: str,
        *,
        country_code: str,
        operator_or_tier: str = "",
        max_price_cny: float | None = None,
        extra: dict[str, Any] | None = None,
    ) -> SmsOrder:
        extra = extra or {}
        order_type = str(extra.get("order_type") or "short-term")
        service_id = str(extra.get("service_id") or "")
        offer_id = str(extra.get("offer_id") or "")
        quoted_price = str(extra.get("quoted_price") or "")

        if not (service_id and offer_id and quoted_price):
            pool = "disposable" if order_type == "short-term" else "long_term"
            cands = [q for q in self.fetch_quotes(canonical_app) if q.pool_type == pool]
            if operator_or_tier:
                exact = [q for q in cands if q.operator_or_tier == operator_or_tier]
                if exact:
                    cands = exact
            if not cands:
                raise ProviderError(self.provider_id, "NO_OFFER", f"NonVoIP 暂无 {canonical_app} 可用报价")
            chosen = min(cands, key=lambda q: q.nominal_price_cny)
            if max_price_cny is not None and chosen.nominal_price_cny > max_price_cny:
                raise ProviderError(self.provider_id, "OVER_MAX_PRICE", f"报价 ¥{chosen.nominal_price_cny} 超出上限 ¥{max_price_cny}")
            service_id = str(chosen.raw_meta["service_id"])
            offer_id = str(chosen.raw_meta["offer_id"])
            quoted_price = str(chosen.raw_meta["quoted_price"])

        assert self.transport is not None
        idem_key = f"smshub-{canonical_app}-{uuid.uuid4().hex[:16]}"
        resp = self.transport.request(
            "POST",
            "/api/v1/orders",
            headers=self._auth_headers(extra={"Content-Type": "application/json", "Idempotency-Key": idem_key}),
            json_body={
                "type": order_type,
                "service_id": service_id,
                "offer_id": offer_id,
                "quoted_price": quoted_price,
            },
            idempotent=False,
        )
        payload = resp.json() if (resp.text or "").strip().startswith("{") else {}
        if resp.status_code >= 400 or not payload.get("success"):
            raise ProviderError(self.provider_id, f"BUY_HTTP_{resp.status_code}", str(payload.get("error") or resp.text)[:220], status_code=resp.status_code)
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        full, dial, local = split_phone(str(data.get("phone_number") or data.get("number") or ""), "+1")
        price_usd = float(data.get("price") or quoted_price or 0.0)
        now = int(time.time())
        return SmsOrder(
            provider=self.provider_id,
            order_id=str(data.get("order_id") or data.get("id") or ""),
            canonical_app=canonical_app,
            service_key=service_id,
            country_code="US",
            country_name="美国三大运营商实卡 USA",
            phone_full=full,
            dial_code=dial or "+1",
            phone_local=local,
            cost_cny=round(price_usd * self.hub_cfg.usd_to_cny, 3),
            billing_model="pay_on_sms" if order_type == "short-term" else "pay_on_issue",
            pool_type="disposable" if order_type == "short-term" else "long_term",
            created_at=now,
            expires_at=now + (600 if order_type == "short-term" else 86400 * 30),
            operator_or_tier=operator_or_tier,
            reusable=True,
            raw_meta=data,
        )

    def poll_code(self, order: SmsOrder) -> SmsPollResult:
        assert self.transport is not None
        payload = self.transport.get_json(f"/api/v1/orders/{order.order_id}", headers=self._auth_headers())
        data = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else {}
        status = str(data.get("status") or "").lower()
        code = str(data.get("code") or data.get("otp") or "").strip()
        msgs_raw = data.get("messages") if isinstance(data.get("messages"), list) else []
        msgs = tuple(str(m.get("body") or m.get("text") or m) for m in msgs_raw) if msgs_raw else ((code,) if code else ())
        if code or msgs:
            return SmsPollResult(state="received", code=code, messages=msgs, raw_status=status)
        if "cancel" in status or "refund" in status:
            return SmsPollResult(state="cancelled", raw_status=status)
        if "expire" in status or "timeout" in status:
            return SmsPollResult(state="expired", raw_status=status)
        return SmsPollResult(state="waiting", raw_status=status)

    def cancel_order(self, order: SmsOrder) -> bool:
        assert self.transport is not None
        resp = self.transport.request(
            "POST",
            f"/api/v1/orders/{order.order_id}/cancel",
            headers=self._auth_headers(),
            raw_content=b"",
            idempotent=True,
        )
        return resp.status_code < 400

    def request_reuse(self, order: SmsOrder) -> bool:
        assert self.transport is not None
        resp = self.transport.request(
            "POST",
            f"/api/v1/orders/{order.order_id}/reuse",
            headers=self._auth_headers(),
            raw_content=b"",
            idempotent=True,
        )
        return resp.status_code < 400
