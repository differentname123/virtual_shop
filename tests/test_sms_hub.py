# -*- coding: utf-8 -*-
"""统一多上游接码调度中心核心回归测试（零网络依赖、确定性验证）。"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import pytest

from tools.sms_hub.config import HubConfig, ProviderAccountConfig
from tools.sms_hub.ledger import DeliverabilityLedger
from tools.sms_hub.models import (
    MarketQuote,
    NotSupportedError,
    ProviderBalance,
    ProviderCapability,
    ProviderError,
    SmsOrder,
    SmsPollResult,
    split_phone,
)
from tools.sms_hub.providers.base import BaseSmsProvider
from tools.sms_hub.providers.msg688 import Msg688Provider
from tools.sms_hub.router import MultiUpstreamRouter


class _FakeProvider(BaseSmsProvider):
    def __init__(
        self,
        hub_cfg: HubConfig,
        cap: ProviderCapability,
        quotes: list[MarketQuote],
        *,
        balance_cny: float = 50.0,
    ) -> None:
        super().__init__(hub_cfg, ProviderAccountConfig(enabled=True, api_key="fake-key"))
        self.capability = cap
        self._quotes = quotes
        self._balance_cny = balance_cny
        self.cancelled_ids: list[str] = []

    def get_balance(self) -> ProviderBalance:
        return ProviderBalance(
            provider=self.provider_id,
            ok=True,
            balance_raw=self._balance_cny,
            currency="CNY",
            balance_cny=self._balance_cny,
            key_configured=True,
        )

    def fetch_quotes(self, canonical_app: str) -> list[MarketQuote]:
        return [q for q in self._quotes if q.canonical_app == canonical_app]

    def buy_number(
        self,
        canonical_app: str,
        *,
        country_code: str,
        operator_or_tier: str = "",
        max_price_cny: float | None = None,
        extra: dict[str, Any] | None = None,
    ) -> SmsOrder:
        now = int(time.time())
        return SmsOrder(
            provider=self.provider_id,
            order_id=f"{self.provider_id}-{country_code}-{now}",
            canonical_app=canonical_app,
            service_key="svc",
            country_code=country_code,
            country_name=country_code,
            phone_full="15550001111",
            dial_code="+1",
            phone_local="5550001111",
            cost_cny=1.0,
            billing_model=self.capability.billing_model,
            pool_type=self.capability.pool_type,
            created_at=now,
        )

    def poll_code(self, order: SmsOrder) -> SmsPollResult:
        return SmsPollResult(state="received", code="012345", messages=("Your code is 012345",))

    def cancel_order(self, order: SmsOrder) -> bool:
        self.cancelled_ids.append(order.order_id)
        return True


def test_split_phone_and_leading_zero_preserved() -> None:
    full, dial, local = split_phone("+1 (415) 555-0199", "1")
    assert full == "14155550199"
    assert dial == "+1"
    assert local == "4155550199"
    res = SmsPollResult(state="received", code="004291")
    assert res.code == "004291" and isinstance(res.code, str)


def test_ledger_backend_120s_and_max_swaps_enforced(tmp_path: Path) -> None:
    ledger = DeliverabilityLedger(tmp_path / "ledger.db")
    now = int(time.time())

    # 未满 120 秒必须被后端拦截（绝不能只靠前端灰按钮）
    ok, msg, rem = ledger.check_swap_allowed(
        card_code="CARD-1",
        order_created_at=now - 45,
        min_wait_sec=120,
        max_swaps=3,
    )
    assert not ok
    assert 70 <= rem <= 76
    assert "120" in msg

    # 满 120 秒但已达换号次数上限必须拦截
    for i in range(3):
        ledger.record_issued(provider="5sim", canonical_app="google", country_code="GB", order_id=f"o{i}", cost_cny=1.0, card_code="CARD-1")
        ledger.record_outcome(provider="5sim", order_id=f"o{i}", status="cancelled", swap_reason="no_sms")

    ok2, msg2, _ = ledger.check_swap_allowed(
        card_code="CARD-1",
        order_created_at=now - 150,
        min_wait_sec=120,
        max_swaps=3,
    )
    assert not ok2
    assert "上限" in msg2


def test_router_pay_on_issue_circuit_breaker_and_cross_provider_swap(tmp_path: Path) -> None:
    cfg = HubConfig(ledger_db_path=str(tmp_path / "hub.db"), min_swap_wait_sec=120, pay_on_issue_min_success_rate=50.0)
    router = MultiUpstreamRouter(cfg)
    try:
        cap_a = ProviderCapability("hero_sms", "Hero", "disposable", "pay_on_sms", "USD", True, 120, True, True, False)
        cap_b = ProviderCapability("smspool", "Pool", "disposable", "pay_on_sms", "USD", True, 120, True, False, False)
        cap_lt = ProviderCapability("msg688", "msg688", "long_term", "pay_on_issue", "USDT", True, 0, False, True, True)

        q_hero = MarketQuote("hero_sms", "disposable", "pay_on_sms", "openai", "dr", "GB", "UK", "+44", "any", 0.10, "USD", 0.67, 0.67, 5000, 62.0, "high")
        q_pool = MarketQuote("smspool", "disposable", "pay_on_sms", "openai", "671", "US", "US", "+1", "best", 0.11, "USD", 0.74, 0.74, 1500, 56.0, "medium")
        q_msg_bad = MarketQuote("msg688", "long_term", "pay_on_issue", "openai", "k1", "US", "USA T-Mobile", "+1", "2-10天", 0.10, "USDT", 0.67, 2.73, 7000, 24.5, "high", "长效", True)

        router.providers = {
            "hero_sms": _FakeProvider(cfg, cap_a, [q_hero]),
            "smspool": _FakeProvider(cfg, cap_b, [q_pool]),
            "msg688": _FakeProvider(cfg, cap_lt, [q_msg_bad]),
        }

        # 1. msg688 OpenAI 今日仅 24.5% (< 50% 红线) 必须触发低成功率熔断打分 -100
        lt_ranked = router.rank_quotes("openai", pool_type="long_term")
        assert len(lt_ranked) == 1
        assert lt_ranked[0].score == -100.0
        assert "熔断" in lt_ranked[0].reason

        # 2. 单次池首单命中 Hero-SMS GB
        order1 = router.acquire_best("openai", pool_type="disposable", card_code="CDK-99")
        assert order1.provider == "hero_sms" and order1.country_code == "GB"

        # 3. 模拟已过 130 秒，触发跨上游换号 -> 自动跳过 (hero_sms, GB) 切到 smspool US！
        old_order = SmsOrder(**{**order1.__dict__, "created_at": int(time.time()) - 130})
        order2 = router.swap_order(old_order, card_code="CDK-99", swap_reason="no_sms")
        assert order2.provider == "smspool" and order2.country_code == "US"
    finally:
        router.close()


def test_5sim_high_cancel_ratio_auto_protects_account(tmp_path: Path) -> None:
    cfg = HubConfig(ledger_db_path=str(tmp_path / "hub5.db"))
    router = MultiUpstreamRouter(cfg)
    try:
        cap_5 = ProviderCapability("5sim", "5SIM", "disposable", "pay_on_sms", "USD", True, 120, True, False, False, cancel_ban_sensitive=True)
        q5 = MarketQuote("5sim", "disposable", "pay_on_sms", "google", "google", "england", "England", "+44", "v66", 0.15, "USD", 1.0, 1.0, 2000, 70.0, "high")
        router.providers = {"5sim": _FakeProvider(cfg, cap_5, [q5])}

        # 正常情况下 5SIM 可用
        assert len(router.rank_quotes("google", pool_type="disposable")) == 1

        # 模拟近 1 小时连续 8 次取消 -> 取消占比 100% (>=75%) -> 自动熔断保护防 1 小时封禁！
        for i in range(8):
            router.ledger.record_issued(provider="5sim", canonical_app="google", country_code="england", order_id=f"c{i}", cost_cny=1.0)
            router.ledger.record_outcome(provider="5sim", order_id=f"c{i}", status="cancelled")

        assert len(router.rank_quotes("google", pool_type="disposable")) == 0
    finally:
        router.close()


def test_msg688_cancel_is_fail_closed() -> None:
    cfg = HubConfig()
    prov = Msg688Provider(cfg, ProviderAccountConfig(enabled=True, api_key="sk_test"))
    try:
        dummy = SmsOrder("msg688", "1", "google", "k1", "US", "USA", "12025550123", "+1", "2025550123", 3.6, "pay_on_issue", "long_term", int(time.time()))
        with pytest.raises(NotSupportedError):
            prov.cancel_order(dummy)
    finally:
        prov.close()
