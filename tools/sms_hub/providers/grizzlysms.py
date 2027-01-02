# -*- coding: utf-8 -*-
"""GrizzlySMS（灰熊接码）上游适配器（SMS-Activate 兼容协议 + V3 分卡商报价查询）。"""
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


class GrizzlySmsProvider(BaseSmsProvider):
    capability = ProviderCapability(
        provider_id="grizzlysms",
        display_name="GrizzlySMS (灰熊)",
        pool_type="disposable",
        billing_model="pay_on_sms",
        currency="USD",
        has_live_success_rate=False,  # 无公开实时成功率 API，需结合自家成交账本打分
        min_cancel_wait_sec=120,
        supports_cancel_refund=True,
        supports_reuse=False,
        supports_long_term=False,
        cancel_ban_sensitive=False,
        max_recommended_swaps_per_card=6,
        notes="登录后台实测 Claude/PayPal/OpenAI/TikTok 价格极低；加密货币充值0手续费(支付宝12%)；需靠自家账本过滤低质卡商",
    )

    def __init__(self, hub_cfg: HubConfig, account_cfg: ProviderAccountConfig) -> None:
        super().__init__(hub_cfg, account_cfg)
        base = account_cfg.base_url or "https://api.grizzlysms.com"
        self.transport = PooledHttpTransport(
            self.provider_id,
            [base],
            proxy=account_cfg.proxy,
            timeout_sec=hub_cfg.timeout_sec,
        )

    def _get_countries_map(self) -> dict[str, dict[str, Any]]:
        assert self.transport is not None
        payload = self.transport.get_json(
            "/stubs/handler_api.php",
            params={"action": "getCountries", "api_key": self._require_key()},
            cache_key="grizzly:countries",
            cache_ttl_sec=3600.0,
        )
        return payload if isinstance(payload, dict) else {}

    def get_balance(self) -> ProviderBalance:
        if not self.is_key_configured:
            return ProviderBalance(self.provider_id, False, key_configured=False, error="未配置 API Key")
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
                bal = float(txt.split(":", 1)[1].strip())
                cny = round(bal * self.hub_cfg.usd_to_cny, 2)
                return ProviderBalance(
                    provider=self.provider_id,
                    ok=True,
                    balance_raw=bal,
                    currency="USD",
                    balance_cny=cny,
                    low_balance=cny < self.account_cfg.low_balance_threshold_cny,
                    key_configured=True,
                )
            return ProviderBalance(self.provider_id, False, key_configured=True, error=txt[:160])
        except ProviderError as exc:
            return ProviderBalance(self.provider_id, False, key_configured=True, error=exc.message)

    def fetch_quotes(self, canonical_app: str) -> list[MarketQuote]:
        meta = CANONICAL_APP_CATALOG.get(canonical_app) or {}
        service_code = meta.get("grizzlysms")
        if not service_code or not self.is_key_configured:
            return []
        assert self.transport is not None
        try:
            cmap = self._get_countries_map()
            payload = self.transport.get_json(
                "/stubs/handler_api.php",
                params={"action": "getPricesV3", "api_key": self._require_key(), "service": service_code},
                cache_key=f"grizzly:pricesv3:{service_code}",
                cache_ttl_sec=float(self.hub_cfg.quote_cache_ttl_sec),
            )
        except ProviderError:
            return []
        if not isinstance(payload, dict):
            return []

        quotes: list[MarketQuote] = []
        for cid_str, svc_map in payload.items():
            if not isinstance(svc_map, dict):
                continue
            info = svc_map.get(service_code)
            if not isinstance(info, dict):
                continue
            stock = int(info.get("count") or 0)
            price_usd = float(info.get("price") or info.get("cost") or 0.0)
            if stock < 20 or price_usd <= 0:
                continue
            cinfo = cmap.get(str(cid_str)) or {}
            eng_name = str(cinfo.get("eng") or "").strip()
            cname = " ".join(p for p in (str(cinfo.get("chn") or "").strip(), eng_name) if p) or f"Country#{cid_str}"
            cny = round(price_usd * self.hub_cfg.usd_to_cny, 3)
            quotes.append(
                MarketQuote(
                    provider=self.provider_id,
                    pool_type="disposable",
                    billing_model="pay_on_sms",
                    canonical_app=canonical_app,
                    service_key=service_code,
                    country_code=str(cid_str),
                    country_name=cname,
                    dial_code=lookup_dial_code(eng_name),
                    operator_or_tier="any",
                    nominal_price_raw=price_usd,
                    currency="USD",
                    nominal_price_cny=cny,
                    effective_cost_cny=cny,
                    stock=stock,
                    official_success_rate=None,
                    sample_confidence="unknown",
                    duration_label="一次性(20分钟)",
                    raw_meta={"provider_count": len(info.get("providers") or {})},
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
        service_code = meta.get("grizzlysms")
        if not service_code:
            raise ProviderError(self.provider_id, "UNSUPPORTED_APP", f"GrizzlySMS 不支持 {canonical_app}")
        assert self.transport is not None
        params: dict[str, Any] = {
            "action": "getNumberV2",
            "api_key": self._require_key(),
            "service": service_code,
            "country": str(country_code),
        }
        if max_price_cny is not None and max_price_cny > 0:
            params["maxPrice"] = f"{max_price_cny / self.hub_cfg.usd_to_cny:.4f}"
        resp = self.transport.request("GET", "/stubs/handler_api.php", params=params, idempotent=False)
        txt = (resp.text or "").strip()
        if resp.status_code >= 400 or not txt.startswith("{"):
            raise ProviderError(self.provider_id, "BUY_FAIL", txt[:200], status_code=resp.status_code)
        data = resp.json()
        full, dial, local = split_phone(str(data.get("phoneNumber") or ""), str(data.get("countryPhoneCode") or ""))
        cost_usd = float(data.get("activationCost") or 0.0)
        now = int(time.time())
        return SmsOrder(
            provider=self.provider_id,
            order_id=str(data["activationId"]),
            canonical_app=canonical_app,
            service_key=service_code,
            country_code=str(country_code),
            country_name=str((extra or {}).get("country_name") or country_code),
            phone_full=full,
            dial_code=dial or str((extra or {}).get("dial_code") or ""),
            phone_local=local,
            cost_cny=round(cost_usd * self.hub_cfg.usd_to_cny, 3),
            billing_model="pay_on_sms",
            pool_type="disposable",
            created_at=now,
            expires_at=now + 1200,
            raw_meta=data,
        )

    def poll_code(self, order: SmsOrder) -> SmsPollResult:
        assert self.transport is not None
        resp = self.transport.request(
            "GET",
            "/stubs/handler_api.php",
            params={"action": "getStatus", "api_key": self._require_key(), "id": order.order_id},
            idempotent=True,
        )
        txt = (resp.text or "").strip()
        if txt.startswith("STATUS_OK:"):
            code = txt.split(":", 1)[1].strip()
            return SmsPollResult(state="received", code=code, messages=(code,), raw_status=txt)
        if "STATUS_CANCEL" in txt:
            return SmsPollResult(state="cancelled", raw_status=txt)
        return SmsPollResult(state="waiting", raw_status=txt)

    def cancel_order(self, order: SmsOrder) -> bool:
        assert self.transport is not None
        resp = self.transport.request(
            "GET",
            "/stubs/handler_api.php",
            params={"action": "setStatus", "api_key": self._require_key(), "id": order.order_id, "status": 8},
            idempotent=True,
        )
        return resp.status_code < 400 and "ACCESS_CANCEL" in (resp.text or "")

    def finish_order(self, order: SmsOrder) -> bool:
        assert self.transport is not None
        resp = self.transport.request(
            "GET",
            "/stubs/handler_api.php",
            params={"action": "setStatus", "api_key": self._require_key(), "id": order.order_id, "status": 6},
            idempotent=True,
        )
        return resp.status_code < 400
