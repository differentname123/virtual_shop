# -*- coding: utf-8 -*-
"""msg688 美国 T-Mobile / 英国 3UK 实体卡长效仓适配器。

核心实证红线（2027-01-02 登录后台与官方文档双重确认）：
- 计费模型为 pay_on_issue（出号即扣费，未收到验证码不退款，不支持 /api/open/change 换号）；
- 公开 /api/market 返回每个项目的实时近期到码率（success_rate_recent）与 low_success 告警标记；
- 因此计算真实单次成本时必须按 `标价 ÷ 实时成功率` 折算损耗，且 cancel_order 严格 Fail-Closed！
"""
from __future__ import annotations

import time
from typing import Any

from ..config import CANONICAL_APP_CATALOG, HubConfig, ProviderAccountConfig
from ..http_transport import PooledHttpTransport
from ..models import (
    MarketQuote,
    NotSupportedError,
    ProviderBalance,
    ProviderCapability,
    ProviderError,
    SmsOrder,
    SmsPollResult,
    split_phone,
)
from .base import BaseSmsProvider


class Msg688Provider(BaseSmsProvider):
    capability = ProviderCapability(
        provider_id="msg688",
        display_name="msg688 (美国T-Mobile实卡)",
        pool_type="long_term",
        billing_model="pay_on_issue",
        currency="USDT",
        has_live_success_rate=True,
        min_cancel_wait_sec=0,
        supports_cancel_refund=False,  # 严格实证：出号即扣费，不支持取消退款！
        supports_reuse=True,           # 有效期内 2~30 天不限次复收，且支持到期后续费
        supports_long_term=True,
        cancel_ban_sensitive=False,
        max_recommended_swaps_per_card=3,
        notes="美区 T-Mobile 长效实体卡(2~30天无线复收+支持续费)；出号不退，必须按实时成功率折算损耗！",
    )

    def __init__(self, hub_cfg: HubConfig, account_cfg: ProviderAccountConfig) -> None:
        super().__init__(hub_cfg, account_cfg)
        base = account_cfg.base_url or "https://msg688.com"
        self.transport = PooledHttpTransport(
            self.provider_id,
            [base],
            proxy=account_cfg.proxy,
            timeout_sec=max(20.0, hub_cfg.timeout_sec),
        )

    def _auth_headers(self) -> dict[str, str]:
        return {"X-Api-Key": self._require_key()}

    def get_balance(self) -> ProviderBalance:
        if not self.is_key_configured:
            return ProviderBalance(
                self.provider_id,
                False,
                key_configured=False,
                error="平台规则要求先充值至少 1 USDT(或 ¥10 卡)后方可点击生成 X-Api-Key",
            )
        assert self.transport is not None
        try:
            data = self.transport.get_json("/api/open/balance", headers=self._auth_headers())
            bal = float(data.get("balance") or data.get("usdt") or 0.0)
            cny = round(bal * self.hub_cfg.usdt_to_cny, 2)
            return ProviderBalance(
                provider=self.provider_id,
                ok=True,
                balance_raw=bal,
                currency="USDT",
                balance_cny=cny,
                low_balance=cny < self.account_cfg.low_balance_threshold_cny,
                key_configured=True,
            )
        except ProviderError as exc:
            return ProviderBalance(self.provider_id, False, key_configured=True, error=exc.message)

    def fetch_quotes(self, canonical_app: str) -> list[MarketQuote]:
        meta = CANONICAL_APP_CATALOG.get(canonical_app) or {}
        matchers = tuple(str(x).lower() for x in (meta.get("msg688_match") or ()))
        if not matchers:
            return []
        assert self.transport is not None
        try:
            data = self.transport.get_json(
                "/api/market",
                cache_key="msg688:market",
                cache_ttl_sec=float(self.hub_cfg.quote_cache_ttl_sec),
            )
        except ProviderError:
            return []
        items = data.get("items") if isinstance(data, dict) else []
        if not isinstance(items, list):
            return []

        quotes: list[MarketQuote] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            pname = str(it.get("name") or "")
            low_name = pname.lower()
            if not any(m in low_name for m in matchers):
                continue
            # 避免 Google 误匹配 Google Voice 或 RCS
            if canonical_app == "google" and ("voice" in low_name or "rcs" in low_name):
                continue
            sr_raw = it.get("success_rate_recent")
            sr_pct = round(float(sr_raw) * 100.0, 2) if sr_raw is not None else None
            low_flag = bool(it.get("low_success"))
            country_str = str(it.get("country") or "USA T-Mobile")
            cc = "GB" if "uk" in country_str.lower() else "US"
            dial = "+44" if cc == "GB" else "+1"
            orders_cnt = int(it.get("order_count") or 0)

            for tier in (it.get("tiers") or []):
                if not isinstance(tier, dict):
                    continue
                stk = int(tier.get("count") or 0)
                price_u = float(tier.get("price") or 0.0)
                if stk <= 0 or price_u <= 0:
                    continue
                nominal_cny = round(price_u * self.hub_cfg.usdt_to_cny, 3)
                # 关键：出号不退上游必须按实测到码率折算「包接码真实成本」
                if sr_pct is not None and sr_pct >= 5.0:
                    eff_cny = round(nominal_cny / (sr_pct / 100.0), 3)
                else:
                    eff_cny = round(nominal_cny * 4.0, 3)  # 未知或极低成功率保守按 25% 折算（Fail-Closed）
                quotes.append(
                    MarketQuote(
                        provider=self.provider_id,
                        pool_type="long_term",
                        billing_model="pay_on_issue",
                        canonical_app=canonical_app,
                        service_key=str(tier.get("item_key") or it.get("item_key") or ""),
                        country_code=cc,
                        country_name=country_str,
                        dial_code=dial,
                        operator_or_tier=str(tier.get("label") or ""),
                        nominal_price_raw=price_u,
                        currency="USDT",
                        nominal_price_cny=nominal_cny,
                        effective_cost_cny=eff_cny,
                        stock=stk,
                        official_success_rate=sr_pct,
                        sample_confidence="high" if orders_cnt >= 30 else ("medium" if orders_cnt >= 5 else "low"),
                        duration_label=f"长效实卡({tier.get('label') or ''})",
                        low_success_flagged=low_flag,
                        raw_meta={"order_count": orders_cnt, "project_name": pname},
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
        item_key = str((extra or {}).get("item_key") or (extra or {}).get("service_key") or "").strip()
        if not item_key:
            # 按档位从行情中精确查找 item_key（绝不盲买）
            candidates = [
                q for q in self.fetch_quotes(canonical_app)
                if q.country_code == country_code.upper()
                and (not operator_or_tier or q.operator_or_tier == operator_or_tier)
            ]
            if not candidates:
                raise ProviderError(self.provider_id, "NO_MATCHING_TIER", f"未找到 msg688 对应档位: {canonical_app}/{operator_or_tier}")
            chosen = min(candidates, key=lambda q: q.nominal_price_cny)
            if max_price_cny is not None and chosen.nominal_price_cny > max_price_cny:
                raise ProviderError(self.provider_id, "OVER_MAX_PRICE", f"报价 ¥{chosen.nominal_price_cny} 超出上限 ¥{max_price_cny}")
            item_key = chosen.service_key
        assert self.transport is not None
        payload: dict[str, Any] = {"item_key": item_key, "quantity": 1}
        if extra and extra.get("prefix"):
            payload["prefix"] = str(extra["prefix"])
        resp = self.transport.request(
            "POST",
            "/api/open/buy",
            headers=self._auth_headers(),
            json_body=payload,
            idempotent=False,
        )
        data = resp.json() if (resp.text or "").strip().startswith("{") else {}
        if resp.status_code >= 400 or not data.get("ok"):
            raise ProviderError(self.provider_id, f"BUY_FAIL_{resp.status_code}", str(data or resp.text)[:200], status_code=resp.status_code)
        nums = data.get("numbers") or []
        num_str = str(nums[0] if nums else data.get("number") or "")
        dial_hint = "+44" if country_code.upper() == "GB" else "+1"
        full, dial, local = split_phone(num_str, dial_hint)
        cost_u = float(data.get("total_price") or data.get("price") or 0.0)
        now = int(time.time())
        return SmsOrder(
            provider=self.provider_id,
            order_id=str(data.get("order_id") or num_str),
            canonical_app=canonical_app,
            service_key=item_key,
            country_code=country_code.upper(),
            country_name="USA T-Mobile" if country_code.upper() == "US" else "UK-3UK",
            phone_full=full,
            dial_code=dial,
            phone_local=local,
            cost_cny=round(cost_u * self.hub_cfg.usdt_to_cny, 3),
            billing_model="pay_on_issue",
            pool_type="long_term",
            created_at=now,
            operator_or_tier=operator_or_tier,
            reusable=True,
            raw_meta=data,
        )

    def poll_code(self, order: SmsOrder) -> SmsPollResult:
        assert self.transport is not None
        # 按官方文档要求使用长轮询 wait=5 降低请求频次，严禁 wait=0 每秒刷
        data = self.transport.get_json(
            "/api/open/code",
            params={"number": order.phone_full, "wait": 5},
            headers=self._auth_headers(),
        )
        if data.get("has_sms") and data.get("code"):
            code = str(data["code"]).strip()
            msg = str(data.get("content") or data.get("text") or code).strip()
            return SmsPollResult(state="received", code=code, messages=(msg,), raw_status="has_sms")
        return SmsPollResult(state="waiting", raw_status="waiting")

    def poll_codes_batch(self, numbers: list[str], *, item_key: str = "") -> dict[str, SmsPollResult]:
        """官方推荐的 50 号批量取码接口（不回源上游，将请求量降至 1/50）。"""
        assert self.transport is not None
        params: dict[str, Any] = {"numbers": ",".join(numbers[:50])}
        if item_key:
            params["item_key"] = item_key
        data = self.transport.get_json("/api/open/codes", params=params, headers=self._auth_headers())
        out: dict[str, SmsPollResult] = {}
        for row in (data.get("items") or []):
            num = str(row.get("number") or "")
            if row.get("has_sms") and row.get("code"):
                code = str(row["code"]).strip()
                out[num] = SmsPollResult(state="received", code=code, messages=(code,), raw_status="has_sms")
            else:
                out[num] = SmsPollResult(state="waiting", raw_status="waiting")
        return out

    def cancel_order(self, order: SmsOrder) -> bool:
        raise NotSupportedError(self.provider_id, "msg688 出号即扣费，官方不支持取消退款或 API 换号")
