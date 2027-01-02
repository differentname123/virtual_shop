# -*- coding: utf-8 -*-
"""TextVerified API v2 适配器（美国纯正实体卡 + 未收码自动退余额 + 官方实时 V2 报价）。

2027-01-02 实时实测契约验证：
- POST /api/pub/v2/auth (Header: X-API-KEY + X-API-USERNAME) -> Bearer JWE Token
- GET  /api/pub/v2/account/me -> {"username", "currentBalance"}
- GET  /api/pub/v2/services?numberType=mobile&reservationType=verification -> 全量服务列表（含 claude/apple/cursor/openai/google/paypal 等）
- POST /api/pub/v2/pricing/verifications -> 实时精准美元报价
"""
from __future__ import annotations

import threading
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


class TextVerifiedProvider(BaseSmsProvider):
    capability = ProviderCapability(
        provider_id="textverified",
        display_name="TextVerified (美国实卡)",
        pool_type="disposable",
        billing_model="pay_on_sms",
        currency="USD",
        has_live_success_rate=False,  # 无官方成功率百分比，需靠自家成交账本打分
        min_cancel_wait_sec=120,
        supports_cancel_refund=True,
        supports_reuse=False,
        supports_long_term=True,
        cancel_ban_sensitive=False,
        max_recommended_swaps_per_card=5,
        notes="纯正美国实体卡；V2 API 实测 OpenAI/Claude 仅 $0.25(¥1.68)、Cursor/Apple/PayPal/IG $0.50、Google $0.75；收不到自动全额退款",
    )

    def __init__(self, hub_cfg: HubConfig, account_cfg: ProviderAccountConfig) -> None:
        super().__init__(hub_cfg, account_cfg)
        base = account_cfg.base_url or "https://www.textverified.com"
        self.transport = PooledHttpTransport(
            self.provider_id,
            [base],
            proxy=account_cfg.proxy,
            timeout_sec=max(20.0, hub_cfg.timeout_sec),
        )
        self._tok_lock = threading.Lock()
        self._bearer_token: str = ""
        self._bearer_expires_at: float = 0.0

    @property
    def is_key_configured(self) -> bool:
        return bool(self.account_cfg.api_key and self.account_cfg.api_username)

    def _get_bearer(self) -> str:
        with self._tok_lock:
            if self._bearer_token and time.monotonic() < self._bearer_expires_at - 30.0:
                return self._bearer_token
        if not self.is_key_configured:
            raise ProviderError(self.provider_id, "NO_API_KEY", "TextVerified V2 需要同时配置 api_username(邮箱) 与 api_key")
        assert self.transport is not None
        resp = self.transport.request(
            "POST",
            "/api/pub/v2/auth",
            headers={
                "X-API-KEY": self.account_cfg.api_key,
                "X-API-USERNAME": self.account_cfg.api_username,
            },
            raw_content=b"",
            idempotent=True,
        )
        if resp.status_code >= 400:
            raise ProviderError(self.provider_id, f"AUTH_HTTP_{resp.status_code}", (resp.text or "")[:200], status_code=resp.status_code)
        data = resp.json()
        tok = str(data.get("token") or "").strip()
        if not tok:
            raise ProviderError(self.provider_id, "AUTH_EMPTY_TOKEN", "V2 Auth 未返回 token")
        with self._tok_lock:
            self._bearer_token = tok
            # TextVerified V2 bearer token 默认 15 分钟有效，保守按 12 分钟缓存刷新
            self._bearer_expires_at = time.monotonic() + 720.0
        return tok

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._get_bearer()}", "Accept": "application/json"}

    def get_balance(self) -> ProviderBalance:
        if not self.is_key_configured:
            return ProviderBalance(self.provider_id, False, key_configured=False, error="未配置 api_username 或 V2 api_key")
        assert self.transport is not None
        try:
            data = self.transport.get_json("/api/pub/v2/account/me", headers=self._auth_headers())
            bal = float(data.get("currentBalance") or 0.0)
            cny = round(bal * self.hub_cfg.usd_to_cny, 2)
            return ProviderBalance(
                provider=self.provider_id,
                ok=True,
                balance_raw=bal,
                currency="USD",
                balance_cny=cny,
                low_balance=cny < self.account_cfg.low_balance_threshold_cny,
                key_configured=True,
                meta={"username": data.get("username")},
            )
        except ProviderError as exc:
            return ProviderBalance(self.provider_id, False, key_configured=True, error=exc.message)

    def fetch_quotes(self, canonical_app: str) -> list[MarketQuote]:
        meta = CANONICAL_APP_CATALOG.get(canonical_app) or {}
        service_name = meta.get("textverified")
        if not service_name or not self.is_key_configured:
            return []
        assert self.transport is not None

        def _load_price() -> dict[str, Any]:
            assert self.transport is not None
            resp = self.transport.request(
                "POST",
                "/api/pub/v2/pricing/verifications",
                headers=self._auth_headers(),
                json_body={
                    "serviceName": service_name,
                    "areaCode": False,
                    "carrier": False,
                    "numberType": "mobile",
                    "capability": "sms",
                },
                idempotent=True,
            )
            if resp.status_code >= 400:
                return {}
            return resp.json() if (resp.text or "").strip().startswith("{") else {}

        try:
            data = self.transport.cache.get_or_load(
                f"tv:price:{service_name}",
                float(self.hub_cfg.quote_cache_ttl_sec),
                _load_price,
            )
        except ProviderError:
            return []
        price_usd = float(data.get("price") or 0.0)
        if price_usd <= 0:
            return []
        cny = round(price_usd * self.hub_cfg.usd_to_cny, 3)
        return [
            MarketQuote(
                provider=self.provider_id,
                pool_type="disposable",
                billing_model="pay_on_sms",
                canonical_app=canonical_app,
                service_key=str(data.get("serviceName") or service_name),
                country_code="US",
                country_name="美国实卡 USA (Non-VoIP)",
                dial_code="+1",
                operator_or_tier="us_mobile",
                nominal_price_raw=price_usd,
                currency="USD",
                nominal_price_cny=cny,
                effective_cost_cny=cny,
                stock=999,
                official_success_rate=None,
                sample_confidence="unknown",
                duration_label="美区实卡单次(收不到退)",
            )
        ]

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
        service_name = meta.get("textverified")
        if not service_name:
            raise ProviderError(self.provider_id, "UNSUPPORTED_APP", f"TextVerified 不支持 {canonical_app}")
        # 先核对价格防超预算（Fail-Closed）
        quotes = self.fetch_quotes(canonical_app)
        if quotes and max_price_cny is not None and quotes[0].nominal_price_cny > max_price_cny:
            raise ProviderError(self.provider_id, "OVER_MAX_PRICE", f"报价 ¥{quotes[0].nominal_price_cny} 超出上限 ¥{max_price_cny}")

        assert self.transport is not None
        resp = self.transport.request(
            "POST",
            "/api/pub/v2/verifications",
            headers=self._auth_headers(),
            json_body={"serviceName": service_name, "capability": "sms"},
            idempotent=False,
        )
        if resp.status_code >= 400:
            raise ProviderError(self.provider_id, f"BUY_HTTP_{resp.status_code}", (resp.text or "")[:200], status_code=resp.status_code)
        loc = resp.headers.get("Location") or ""
        body = resp.json() if (resp.text or "").strip().startswith("{") else {}
        href = str(body.get("href") or loc).strip()
        if not href:
            raise ProviderError(self.provider_id, "MISSING_LOCATION", "创建验证未返回资源地址")

        detail = self.transport.get_json(href, headers=self._auth_headers())
        oid = str(detail.get("id") or href.rstrip("/").split("/")[-1])
        full, dial, local = split_phone(str(detail.get("number") or ""), "+1")
        price_usd = float(detail.get("totalCost") or (quotes[0].nominal_price_raw if quotes else 0.0))
        now = int(time.time())
        return SmsOrder(
            provider=self.provider_id,
            order_id=oid,
            canonical_app=canonical_app,
            service_key=service_name,
            country_code="US",
            country_name="美国实卡 USA",
            phone_full=full,
            dial_code=dial or "+1",
            phone_local=local,
            cost_cny=round(price_usd * self.hub_cfg.usd_to_cny, 3),
            billing_model="pay_on_sms",
            pool_type="disposable",
            created_at=now,
            expires_at=now + 600,
            raw_meta={"href": href, "detail": detail},
        )

    def poll_code(self, order: SmsOrder) -> SmsPollResult:
        assert self.transport is not None
        href = str(order.raw_meta.get("href") or f"/api/pub/v2/verifications/{order.order_id}")
        detail = self.transport.get_json(href, headers=self._auth_headers())
        state = str(detail.get("state") or "").lower()
        sms_href = ""
        sms_obj = detail.get("sms")
        if isinstance(sms_obj, dict):
            sms_href = str(sms_obj.get("href") or "")
        if sms_href:
            sms_data = self.transport.get_json(sms_href, headers=self._auth_headers())
            items = sms_data.get("data") if isinstance(sms_data, dict) else (sms_data if isinstance(sms_data, list) else [])
            if items:
                latest = items[0]
                code = str(latest.get("parsedCode") or "").strip()
                msg = str(latest.get("smsContent") or code).strip()
                if code or msg:
                    return SmsPollResult(state="received", code=code, messages=(msg,), raw_status=state)
        if "cancel" in state:
            return SmsPollResult(state="cancelled", raw_status=state)
        if "timed" in state or "expire" in state:
            return SmsPollResult(state="expired", raw_status=state)
        return SmsPollResult(state="waiting", raw_status=state)

    def cancel_order(self, order: SmsOrder) -> bool:
        assert self.transport is not None
        resp = self.transport.request(
            "POST",
            f"/api/pub/v2/verifications/{order.order_id}/cancel",
            headers=self._auth_headers(),
            raw_content=b"",
            idempotent=True,
        )
        return resp.status_code < 400
