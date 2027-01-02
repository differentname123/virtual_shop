# -*- coding: utf-8 -*-
"""SMSPool 上游适配器（覆盖 1,478 项全业务含 Cursor/Claude/GV + 免登录公开实时成功率接口）。"""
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


class SmsPoolProvider(BaseSmsProvider):
    capability = ProviderCapability(
        provider_id="smspool",
        display_name="SMSPool",
        pool_type="disposable",
        billing_model="pay_on_sms",
        currency="USD",
        has_live_success_rate=True,
        min_cancel_wait_sec=120,
        supports_cancel_refund=True,
        supports_reuse=False,
        supports_long_term=True,
        cancel_ban_sensitive=False,
        max_recommended_swaps_per_card=6,
        notes="1,478 项全覆盖（原生支持 Cursor/Claude/GV）；公开实时成功率但无样本量字段，冷门小国需配合自家账本过滤",
    )

    def __init__(self, hub_cfg: HubConfig, account_cfg: ProviderAccountConfig) -> None:
        super().__init__(hub_cfg, account_cfg)
        base = account_cfg.base_url or "https://api.smspool.net"
        self.transport = PooledHttpTransport(
            self.provider_id,
            [base],
            proxy=account_cfg.proxy,
            timeout_sec=hub_cfg.timeout_sec,
        )

    def get_balance(self) -> ProviderBalance:
        if not self.is_key_configured:
            return ProviderBalance(
                self.provider_id,
                False,
                key_configured=False,
                error="待用户在 SMSPool 开发者页通过邮箱验证码查看主 API Key 后填入",
            )
        assert self.transport is not None
        try:
            resp = self.transport.request(
                "POST",
                "/request/balance",
                form_data={"key": self._require_key()},
                idempotent=True,
            )
            data = resp.json()
            if "balance" in data:
                bal = float(data["balance"])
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
            return ProviderBalance(self.provider_id, False, key_configured=True, error=str(data)[:160])
        except Exception as exc:
            return ProviderBalance(self.provider_id, False, key_configured=True, error=str(exc)[:160])

    def fetch_quotes(self, canonical_app: str) -> list[MarketQuote]:
        meta = CANONICAL_APP_CATALOG.get(canonical_app) or {}
        sid = meta.get("smspool")
        if not sid:
            return []
        assert self.transport is not None
        try:
            rows = self.transport.get_json(
                "/request/success_rate",
                params={"service": sid},
                cache_key=f"smspool:sr:{sid}",
                cache_ttl_sec=float(self.hub_cfg.quote_cache_ttl_sec),
            )
        except ProviderError:
            return []
        if not isinstance(rows, list):
            return []

        quotes: list[MarketQuote] = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            stock = int(r.get("stock") or 0)
            low_p = float(r.get("low_price") or r.get("price") or 0.0)
            std_p = float(r.get("price") or low_p)
            sr = float(r.get("success_rate") or 0.0)
            if stock < 20 or low_p <= 0:
                continue
            sn = str(r.get("short_name") or r.get("country_id") or "").upper()
            cname = str(r.get("name") or sn)
            # SMSPool 未提供样本量，保守标 medium（极高库存大池可信度更高，但 100% 仍由路由器防小样本加权）
            conf = "medium" if stock >= 500 else "low"
            cny = round(low_p * self.hub_cfg.usd_to_cny, 3)
            quotes.append(
                MarketQuote(
                    provider=self.provider_id,
                    pool_type="disposable",
                    billing_model="pay_on_sms",
                    canonical_app=canonical_app,
                    service_key=str(sid),
                    country_code=sn,
                    country_name=cname,
                    dial_code=lookup_dial_code(sn, cname),
                    operator_or_tier="best_pool",
                    nominal_price_raw=low_p,
                    currency="USD",
                    nominal_price_cny=cny,
                    effective_cost_cny=cny,
                    stock=stock,
                    official_success_rate=round(sr, 2),
                    sample_confidence=conf,
                    duration_label="一次性(15-20分钟)",
                    raw_meta={"country_id": r.get("country_id"), "std_price_usd": std_p},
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
        sid = meta.get("smspool")
        if not sid:
            raise ProviderError(self.provider_id, "UNSUPPORTED_APP", f"SMSPool 不支持 {canonical_app}")
        assert self.transport is not None
        form: dict[str, Any] = {
            "key": self._require_key(),
            "country": country_code.upper(),
            "service": int(sid),
            "pricing_option": 1,  # 优先高成功率池
        }
        if max_price_cny is not None and max_price_cny > 0:
            form["max_price"] = f"{max_price_cny / self.hub_cfg.usd_to_cny:.3f}"
        resp = self.transport.request("POST", "/purchase/sms", form_data=form, idempotent=False)
        data = resp.json() if (resp.text or "").strip().startswith("{") else {}
        if resp.status_code >= 400 or int(data.get("success") or 0) != 1:
            raise ProviderError(self.provider_id, "BUY_FAIL", str(data.get("message") or resp.text)[:200], status_code=resp.status_code)
        full, dial, local = split_phone(str(data.get("phonenumber") or data.get("number") or ""), str(data.get("cc") or ""))
        price_usd = float(data.get("cost") or data.get("price") or 0.0)
        now = int(time.time())
        return SmsOrder(
            provider=self.provider_id,
            order_id=str(data["orderid"]),
            canonical_app=canonical_app,
            service_key=str(sid),
            country_code=country_code.upper(),
            country_name=str(data.get("country") or country_code),
            phone_full=full,
            dial_code=dial,
            phone_local=local,
            cost_cny=round(price_usd * self.hub_cfg.usd_to_cny, 3),
            billing_model="pay_on_sms",
            pool_type="disposable",
            created_at=now,
            expires_at=now + int(data.get("time_left") or 1200),
            operator_or_tier=str(data.get("pool") or operator_or_tier),
            reusable=False,
            raw_meta=data,
        )

    def poll_code(self, order: SmsOrder) -> SmsPollResult:
        assert self.transport is not None
        resp = self.transport.request(
            "POST",
            "/sms/check",
            form_data={"key": self._require_key(), "orderid": order.order_id},
            idempotent=True,
        )
        data = resp.json() if (resp.text or "").strip().startswith("{") else {}
        status = int(data.get("status") or 0)
        # SMSPool status: 1=pending, 2=expired, 3=completed, 6=refunded
        if status == 3 or data.get("sms"):
            code = str(data.get("sms") or "").strip()
            full_sms = str(data.get("full_sms") or code).strip()
            return SmsPollResult(state="received", code=code, messages=(full_sms,) if full_sms else (code,), raw_status=str(status))
        if status == 6:
            return SmsPollResult(state="cancelled", raw_status=str(status))
        if status == 2:
            return SmsPollResult(state="expired", raw_status=str(status))
        return SmsPollResult(state="waiting", raw_status=str(status))

    def cancel_order(self, order: SmsOrder) -> bool:
        assert self.transport is not None
        resp = self.transport.request(
            "POST",
            "/sms/cancel",
            form_data={"key": self._require_key(), "orderid": order.order_id},
            idempotent=True,
        )
        data = resp.json() if (resp.text or "").strip().startswith("{") else {}
        return resp.status_code < 400 and int(data.get("success") or 0) == 1
