# -*- coding: utf-8 -*-
"""Redline（红线接码）上游适配器（人民币直接结算 + 冻结不扣费 + 同号复收 + 双域名互备）。"""
from __future__ import annotations

import time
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


class RedlineProvider(BaseSmsProvider):
    capability = ProviderCapability(
        provider_id="redline",
        display_name="Redline (红线接码)",
        pool_type="disposable",
        billing_model="pay_on_sms",
        currency="CNY",
        has_live_success_rate=False,  # 有热门国家排行但无公开百分比，需结合自家成交账本打分
        min_cancel_wait_sec=120,
        supports_cancel_refund=True,
        supports_reuse=True,          # 官方支持 reactivate 同号复收
        supports_long_term=False,
        cancel_ban_sensitive=False,
        max_recommended_swaps_per_card=6,
        notes="人民币直接结算(满¥5调接口)；取号只冻结收到码才扣费；支持 api.redline.fun / api.gersi.net 双域名互备",
    )

    def __init__(self, hub_cfg: HubConfig, account_cfg: ProviderAccountConfig) -> None:
        super().__init__(hub_cfg, account_cfg)
        primary = account_cfg.base_url or "https://api.redline.fun"
        fallbacks = account_cfg.fallback_base_urls or ("https://api.gersi.net",)
        self.transport = PooledHttpTransport(
            self.provider_id,
            [primary, *fallbacks],
            proxy=account_cfg.proxy,
            timeout_sec=hub_cfg.timeout_sec,
        )

    def get_balance(self) -> ProviderBalance:
        if not self.is_key_configured:
            return ProviderBalance(
                self.provider_id,
                False,
                key_configured=False,
                error="待用户在红线后台设置安全 PIN 码查看 Token 并开启 API 购买开关后填入",
            )
        assert self.transport is not None
        try:
            resp = self.transport.request(
                "GET",
                "/stubs/handler_api.php",
                params={"action": "getBalance", "api_key": self._require_key()},
                idempotent=True,
            )
            txt = (resp.text or "").strip()
            if resp.status_code < 400 and txt.startswith("ACCESS_BALANCE:"):
                bal_cny = float(txt.split(":", 1)[1].strip())
                return ProviderBalance(
                    provider=self.provider_id,
                    ok=True,
                    balance_raw=bal_cny,
                    currency="CNY",
                    balance_cny=round(bal_cny, 2),
                    low_balance=bal_cny < self.account_cfg.low_balance_threshold_cny,
                    key_configured=True,
                )
            return ProviderBalance(self.provider_id, False, key_configured=True, error=txt[:160])
        except ProviderError as exc:
            return ProviderBalance(self.provider_id, False, key_configured=True, error=exc.message)

    def fetch_quotes(self, canonical_app: str) -> list[MarketQuote]:
        meta = CANONICAL_APP_CATALOG.get(canonical_app) or {}
        service_id = meta.get("redline")
        if not service_id or not self.is_key_configured:
            return []
        assert self.transport is not None
        try:
            payload = self.transport.get_json(
                "/stubs/handler_api.php",
                params={"action": "getPrices", "api_key": self._require_key(), "service": service_id},
                cache_key=f"redline:prices:{service_id}",
                cache_ttl_sec=float(self.hub_cfg.quote_cache_ttl_sec),
            )
        except ProviderError:
            return []
        if not isinstance(payload, dict):
            return []

        quotes: list[MarketQuote] = []
        for cid, svc_map in payload.items():
            if not isinstance(svc_map, dict):
                continue
            info = svc_map.get(str(service_id)) or (next(iter(svc_map.values())) if len(svc_map) == 1 else None)
            if not isinstance(info, dict):
                continue
            cnt = int(info.get("count") or 0)
            cost_cny = float(info.get("cost") or info.get("price") or 0.0)
            if cnt <= 0 or cost_cny <= 0:
                continue
            quotes.append(
                MarketQuote(
                    provider=self.provider_id,
                    pool_type="disposable",
                    billing_model="pay_on_sms",
                    canonical_app=canonical_app,
                    service_key=str(service_id),
                    country_code=str(cid),
                    country_name=f"Country#{cid}",
                    dial_code="",
                    operator_or_tier="any",
                    nominal_price_raw=cost_cny,
                    currency="CNY",
                    nominal_price_cny=round(cost_cny, 3),
                    effective_cost_cny=round(cost_cny, 3),
                    stock=cnt,
                    official_success_rate=None,
                    sample_confidence="unknown",
                    duration_label="一次性(冻结扣费)",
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
        meta = CANONICAL_APP_CATALOG.get(canonical_app) or {}
        service_id = meta.get("redline")
        if not service_id:
            raise ProviderError(self.provider_id, "UNSUPPORTED_APP", f"Redline 不支持 {canonical_app}")
        assert self.transport is not None
        params: dict[str, Any] = {
            "action": "getNumberV2",
            "api_key": self._require_key(),
            "service": str(service_id),
            "country": str(country_code),
        }
        if max_price_cny is not None and max_price_cny > 0:
            params["maxPrice"] = f"{max_price_cny:.2f}"
        resp = self.transport.request("GET", "/stubs/handler_api.php", params=params, idempotent=False)
        txt = (resp.text or "").strip()
        if resp.status_code >= 400 or not txt.startswith("{"):
            raise ProviderError(self.provider_id, "BUY_FAIL", txt[:200], status_code=resp.status_code)
        data = resp.json()
        full, dial, local = split_phone(str(data.get("phoneNumber") or ""), str(data.get("countryPhoneCode") or ""))
        now = int(time.time())
        return SmsOrder(
            provider=self.provider_id,
            order_id=str(data["activationId"]),
            canonical_app=canonical_app,
            service_key=str(service_id),
            country_code=str(country_code),
            country_name=str(country_code),
            phone_full=full,
            dial_code=dial,
            phone_local=local,
            cost_cny=round(float(data.get("activationCost") or 0.0), 3),
            billing_model="pay_on_sms",
            pool_type="disposable",
            created_at=now,
            expires_at=now + 1200,
            reusable=True,
            raw_meta=data,
        )

    def poll_code(self, order: SmsOrder) -> SmsPollResult:
        assert self.transport is not None
        resp = self.transport.request(
            "GET",
            "/stubs/handler_api.php",
            params={"action": "getStatusV2", "api_key": self._require_key(), "id": order.order_id},
            idempotent=True,
        )
        txt = (resp.text or "").strip()
        if txt.startswith("{"):
            data = resp.json()
            sms = data.get("sms") if isinstance(data.get("sms"), dict) else {}
            code = str(sms.get("code") or "").strip()
            msg = str(sms.get("text") or "").strip()
            if code:
                return SmsPollResult(state="received", code=code, messages=(msg,) if msg else (code,), raw_status=txt[:120])
        if "STATUS_CANCEL" in txt:
            return SmsPollResult(state="cancelled", raw_status=txt)
        if txt.startswith("STATUS_OK:"):
            code = txt.split(":", 1)[1].strip()
            return SmsPollResult(state="received", code=code, messages=(code,), raw_status=txt)
        return SmsPollResult(state="waiting", raw_status=txt)

    def cancel_order(self, order: SmsOrder) -> bool:
        assert self.transport is not None
        resp = self.transport.request(
            "GET",
            "/stubs/handler_api.php",
            params={"action": "cancelActivation", "api_key": self._require_key(), "id": order.order_id},
            idempotent=True,
        )
        return resp.status_code < 400

    def request_reuse(self, order: SmsOrder) -> bool:
        assert self.transport is not None
        resp = self.transport.request(
            "GET",
            "/stubs/handler_api.php",
            params={"action": "reactivate", "api_key": self._require_key(), "id": order.order_id},
            idempotent=True,
        )
        return resp.status_code < 400
