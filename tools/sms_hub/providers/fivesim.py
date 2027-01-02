# -*- coding: utf-8 -*-
"""5SIM 上游适配器（API1 JWT 协议 + 按国家/运营商粒度实时成功率与账户信用分监控）。"""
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
    lookup_dial_code,
    split_phone,
)
from .base import BaseSmsProvider


class FiveSimProvider(BaseSmsProvider):
    capability = ProviderCapability(
        provider_id="5sim",
        display_name="5SIM",
        pool_type="disposable",
        billing_model="pay_on_sms",
        currency="USD",
        has_live_success_rate=True,
        min_cancel_wait_sec=120,
        supports_cancel_refund=True,
        supports_reuse=False,
        supports_long_term=False,
        cancel_ban_sensitive=True,  # 实证：频繁取消会扣 rating 信用分并触发 1 小时封号
        max_recommended_swaps_per_card=5,
        notes="实时返回国家+运营商精确成功率；支持支付宝(2.9%)/USDT-BEP20；严控取消频率防信用分下降",
    )

    def __init__(self, hub_cfg: HubConfig, account_cfg: ProviderAccountConfig) -> None:
        super().__init__(hub_cfg, account_cfg)
        base = account_cfg.base_url or "https://5sim.net"
        self.transport = PooledHttpTransport(
            self.provider_id,
            [base],
            proxy=account_cfg.proxy,
            timeout_sec=hub_cfg.timeout_sec,
        )

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._require_key()}", "Accept": "application/json"}

    def get_balance(self) -> ProviderBalance:
        if not self.is_key_configured:
            return ProviderBalance(self.provider_id, False, key_configured=False, error="未配置 API1 JWT Key")
        assert self.transport is not None
        try:
            data = self.transport.get_json("/v1/user/profile", headers=self._auth_headers())
            bal = float(data.get("balance") or 0.0)
            rating = data.get("rating")
            cny = round(bal * self.hub_cfg.usd_to_cny, 2)
            return ProviderBalance(
                provider=self.provider_id,
                ok=True,
                balance_raw=bal,
                currency="USD",
                balance_cny=cny,
                low_balance=cny < self.account_cfg.low_balance_threshold_cny,
                key_configured=True,
                meta={
                    "rating": rating,
                    "frozen_balance": data.get("frozen_balance"),
                    "active_orders": data.get("total_active_orders"),
                },
            )
        except ProviderError as exc:
            return ProviderBalance(self.provider_id, False, key_configured=True, error=exc.message)

    def fetch_quotes(self, canonical_app: str) -> list[MarketQuote]:
        meta = CANONICAL_APP_CATALOG.get(canonical_app) or {}
        prod = meta.get("5sim")
        if not prod:
            return []
        assert self.transport is not None
        try:
            payload = self.transport.get_json(
                "/v1/guest/prices",
                params={"product": prod},
                cache_key=f"5sim:prices:{prod}",
                cache_ttl_sec=float(self.hub_cfg.quote_cache_ttl_sec),
            )
        except ProviderError:
            return []

        # 实证结构：{"google": {"england": {"virtual66": {"cost": 0.15, "count": 3894, "rate": 56.5}}}}
        by_country = payload.get(prod) if isinstance(payload, dict) else None
        if not isinstance(by_country, dict):
            return []

        quotes: list[MarketQuote] = []
        for country_name, operators in by_country.items():
            if not isinstance(operators, dict):
                continue
            for op_name, info in operators.items():
                if not isinstance(info, dict):
                    continue
                stock = int(info.get("count") or 0)
                cost_usd = float(info.get("cost") or 0.0)
                rate = info.get("rate")
                if stock < 10 or cost_usd <= 0:
                    continue
                rate_val = float(rate) if rate is not None else None
                cny = round(cost_usd * self.hub_cfg.usd_to_cny, 3)
                quotes.append(
                    MarketQuote(
                        provider=self.provider_id,
                        pool_type="disposable",
                        billing_model="pay_on_sms",
                        canonical_app=canonical_app,
                        service_key=prod,
                        country_code=str(country_name).lower(),
                        country_name=str(country_name),
                        dial_code=lookup_dial_code(str(country_name)),
                        operator_or_tier=str(op_name),
                        nominal_price_raw=cost_usd,
                        currency="USD",
                        nominal_price_cny=cny,
                        effective_cost_cny=cny,
                        stock=stock,
                        official_success_rate=round(rate_val, 2) if rate_val is not None else None,
                        sample_confidence="high" if (rate_val is not None and stock >= 50) else "medium",
                        duration_label="一次性(15-20分钟)",
                        raw_meta={"operator": op_name},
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
        prod = meta.get("5sim")
        if not prod:
            raise ProviderError(self.provider_id, "UNSUPPORTED_APP", f"5SIM 不支持 {canonical_app}")
        assert self.transport is not None
        op = operator_or_tier or "any"
        params = {}
        if max_price_cny is not None and max_price_cny > 0:
            params["maxPrice"] = f"{max_price_cny / self.hub_cfg.usd_to_cny:.4f}"
        resp = self.transport.request(
            "GET",
            f"/v1/user/buy/activation/{country_code.lower()}/{op}/{prod}",
            params=params,
            headers=self._auth_headers(),
            idempotent=False,
        )
        if resp.status_code >= 400 or not (resp.text or "").strip().startswith("{"):
            raise ProviderError(self.provider_id, f"BUY_FAIL_{resp.status_code}", (resp.text or "")[:200], status_code=resp.status_code)
        data = resp.json()
        dial_hint = lookup_dial_code(str(data.get("country") or country_code))
        full, dial, local = split_phone(str(data.get("phone") or ""), dial_hint)
        price_usd = float(data.get("price") or 0.0)
        now = int(time.time())
        return SmsOrder(
            provider=self.provider_id,
            order_id=str(data["id"]),
            canonical_app=canonical_app,
            service_key=prod,
            country_code=str(country_code).lower(),
            country_name=str(data.get("country") or country_code),
            phone_full=full,
            dial_code=dial,
            phone_local=local,
            cost_cny=round(price_usd * self.hub_cfg.usd_to_cny, 3),
            billing_model="pay_on_sms",
            pool_type="disposable",
            created_at=now,
            expires_at=now + 900,
            operator_or_tier=str(data.get("operator") or op),
            reusable=False,
            raw_meta=data,
        )

    def poll_code(self, order: SmsOrder) -> SmsPollResult:
        assert self.transport is not None
        data = self.transport.get_json(f"/v1/user/check/{order.order_id}", headers=self._auth_headers())
        status = str(data.get("status") or "").upper()
        sms_list = data.get("sms") if isinstance(data.get("sms"), list) else []
        if sms_list:
            latest = sms_list[-1]
            code = str(latest.get("code") or "").strip()
            msgs = tuple(str(x.get("text") or x.get("code") or "") for x in sms_list if isinstance(x, dict))
            return SmsPollResult(state="received", code=code, messages=msgs, raw_status=status)
        if status in ("CANCELED", "BANNED"):
            return SmsPollResult(state="cancelled", raw_status=status)
        if status == "TIMEOUT":
            return SmsPollResult(state="expired", raw_status=status)
        return SmsPollResult(state="waiting", raw_status=status)

    def cancel_order(self, order: SmsOrder) -> bool:
        assert self.transport is not None
        resp = self.transport.request("GET", f"/v1/user/cancel/{order.order_id}", headers=self._auth_headers(), idempotent=True)
        return resp.status_code < 400

    def finish_order(self, order: SmsOrder) -> bool:
        assert self.transport is not None
        resp = self.transport.request("GET", f"/v1/user/finish/{order.order_id}", headers=self._auth_headers(), idempotent=True)
        return resp.status_code < 400
