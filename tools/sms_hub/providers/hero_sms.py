# -*- coding: utf-8 -*-
"""Hero-SMS 上游适配器（官方 .com / .io 自动互备 + REST v1 实时送达率与报价）。"""
from __future__ import annotations

import re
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

_CODE_RE = re.compile(r"\b(\d{4,8})\b")


class HeroSmsProvider(BaseSmsProvider):
    capability = ProviderCapability(
        provider_id="hero_sms",
        display_name="Hero-SMS",
        pool_type="disposable",
        billing_model="pay_on_sms",
        currency="USD",
        has_live_success_rate=True,
        min_cancel_wait_sec=120,
        supports_cancel_refund=True,
        supports_reuse=True,
        supports_long_term=False,
        cancel_ban_sensitive=False,
        max_recommended_swaps_per_card=6,
        notes="自带近12h/24h实时送达率与样本量档位；满2分钟可取消全额退余额；支持 .com/.io 域名自动互备",
    )

    def __init__(self, hub_cfg: HubConfig, account_cfg: ProviderAccountConfig) -> None:
        super().__init__(hub_cfg, account_cfg)
        primary = account_cfg.base_url or "https://hero-sms.com"
        fallbacks = account_cfg.fallback_base_urls or ("https://hero-sms.io",)
        self.transport = PooledHttpTransport(
            self.provider_id,
            [primary, *fallbacks],
            proxy=account_cfg.proxy,
            timeout_sec=hub_cfg.timeout_sec,
        )

    def _get_countries_map(self) -> dict[int, dict[str, Any]]:
        assert self.transport is not None
        payload = self.transport.get_json(
            "/stubs/handler_api.php",
            params={"action": "getCountries"},
            cache_key="hero:countries",
            cache_ttl_sec=3600.0,
        )
        items = list(payload.values()) if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
        out: dict[int, dict[str, Any]] = {}
        for item in items:
            if isinstance(item, dict) and "id" in item:
                out[int(item["id"])] = item
        return out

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
                    meta={"active_base_url": self.transport.active_base_url},
                )
            return ProviderBalance(self.provider_id, False, key_configured=True, error=txt[:160])
        except ProviderError as exc:
            return ProviderBalance(self.provider_id, False, key_configured=True, error=exc.message)

    def fetch_quotes(self, canonical_app: str) -> list[MarketQuote]:
        meta = CANONICAL_APP_CATALOG.get(canonical_app) or {}
        service_code = meta.get("hero_sms")
        if not service_code or not self.is_key_configured:
            return []
        assert self.transport is not None
        headers = {"Authorization": f"ApiKey {self._require_key()}"}
        cmap = self._get_countries_map()

        # 只取 medium(>=50次成功) 大样本送达率，防止 1 单中 1 单的小样本污染首选
        deliv_payload = self.transport.get_json(
            "/api/v1/stats/deliverability",
            params={
                "services[]": service_code,
                "interval": 24,
                "successCount": "medium",
                "size": 25,
                "withOperators": "false",
            },
            headers=headers,
            cache_key=f"hero:deliv:{service_code}",
            cache_ttl_sec=float(self.hub_cfg.quote_cache_ttl_sec),
        )
        container = deliv_payload.get("data") if isinstance(deliv_payload, dict) and isinstance(deliv_payload.get("data"), dict) else deliv_payload
        rows = (container.get(service_code) if isinstance(container, dict) else []) or []
        rate_by_cid: dict[int, float] = {}
        for r in rows:
            if isinstance(r, dict) and "country" in r:
                rate_by_cid[int(r["country"])] = float(r.get("successRate") or 0.0)
        if not rate_by_cid:
            return []

        offers_payload = self.transport.get_json(
            "/api/v1/activations/offers/sms",
            params={"services": service_code, "countries": ",".join(str(c) for c in rate_by_cid)},
            headers=headers,
            cache_key=f"hero:offers:{service_code}",
            cache_ttl_sec=float(self.hub_cfg.quote_cache_ttl_sec),
        )
        ocont = offers_payload.get("data") if isinstance(offers_payload, dict) and isinstance(offers_payload.get("data"), dict) else offers_payload
        by_country = (ocont.get(service_code) if isinstance(ocont, dict) else {}) or {}

        quotes: list[MarketQuote] = []
        for cid, rate in rate_by_cid.items():
            info = by_country.get(str(cid))
            if not isinstance(info, dict):
                continue
            price_map = info.get("map") if isinstance(info.get("map"), dict) else {}
            valid_prices = [float(p) for p, cnt in price_map.items() if str(cnt).isdigit() and int(cnt) > 0]
            counts = info.get("counts") if isinstance(info.get("counts"), dict) else {}
            stock = int(counts.get("total") or 0) if not (price_map and not valid_prices) else 0
            if stock <= 0:
                continue
            min_usd = min(valid_prices) if valid_prices else float((info.get("prices") or {}).get("min") or 0.0)
            if min_usd <= 0:
                continue
            cinfo = cmap.get(cid) or {}
            eng_name = str(cinfo.get("eng") or "").strip()
            cname = " ".join(p for p in (str(cinfo.get("chn") or "").strip(), eng_name) if p) or f"Country#{cid}"
            cny = round(min_usd * self.hub_cfg.usd_to_cny, 3)
            quotes.append(
                MarketQuote(
                    provider=self.provider_id,
                    pool_type="disposable",
                    billing_model="pay_on_sms",
                    canonical_app=canonical_app,
                    service_key=service_code,
                    country_code=str(cid),
                    country_name=cname,
                    dial_code=lookup_dial_code(eng_name),
                    operator_or_tier="any",
                    nominal_price_raw=min_usd,
                    currency="USD",
                    nominal_price_cny=cny,
                    effective_cost_cny=cny,
                    stock=stock,
                    official_success_rate=round(rate, 2),
                    sample_confidence="high" if rate > 0 else "medium",
                    duration_label="一次性(20分钟)",
                    raw_meta={"country_id": cid},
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
        service_code = meta.get("hero_sms")
        if not service_code:
            raise ProviderError(self.provider_id, "UNSUPPORTED_APP", f"Hero-SMS 不支持 {canonical_app}")
        assert self.transport is not None
        params: dict[str, Any] = {
            "action": "getNumberV2",
            "api_key": self._require_key(),
            "service": service_code,
            "country": int(country_code),
        }
        if operator_or_tier and operator_or_tier != "any":
            params["operator"] = operator_or_tier
        if max_price_cny is not None and max_price_cny > 0:
            params["maxPrice"] = f"{max_price_cny / self.hub_cfg.usd_to_cny:.4f}"
        resp = self.transport.request("GET", "/stubs/handler_api.php", params=params, idempotent=False)
        txt = (resp.text or "").strip()
        if resp.status_code >= 400 or txt == "NO_NUMBERS" or not txt.startswith("{"):
            raise ProviderError(self.provider_id, txt[:40] or f"HTTP_{resp.status_code}", txt[:200], status_code=resp.status_code)
        payload = resp.json()
        full, dial, local = split_phone(str(payload.get("phoneNumber") or ""), str(payload.get("countryPhoneCode") or ""))
        cost_usd = float(payload.get("activationCost") or 0.0)
        now = int(time.time())
        return SmsOrder(
            provider=self.provider_id,
            order_id=str(payload["activationId"]),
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
            operator_or_tier=str(payload.get("activationOperator") or operator_or_tier),
            reusable=True,
            raw_meta=payload,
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
        if resp.status_code >= 400:
            raise ProviderError(self.provider_id, f"HTTP_{resp.status_code}", txt[:200], status_code=resp.status_code)
        if txt.startswith("{"):
            data = resp.json()
            sms = data.get("sms") if isinstance(data.get("sms"), dict) else {}
            code = str(sms.get("code") or "").strip()
            msg = str(sms.get("text") or "").strip()
            if code:
                return SmsPollResult(state="received", code=code, messages=(msg,) if msg else (code,), raw_status=txt[:120])
            if msg:
                m = _CODE_RE.search(msg)
                return SmsPollResult(state="received", code=m.group(1) if m else "", messages=(msg,), raw_status=txt[:120])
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

    def request_reuse(self, order: SmsOrder) -> bool:
        assert self.transport is not None
        resp = self.transport.request(
            "GET",
            "/stubs/handler_api.php",
            params={"action": "setStatus", "api_key": self._require_key(), "id": order.order_id, "status": 3},
            idempotent=True,
        )
        return resp.status_code < 400 and "ACCESS_RETRY_GET" in (resp.text or "")
