"""多上游一次性接码平台端到端核心回归测试（零真钱消耗、纯内存假上游）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tools.hero_sms.config import AppConfig, DEFAULT_PLANS
from tools.hero_sms.market_radar import MarketRadar
from tools.hero_sms.multi_service import MultiSmsService
from tools.hero_sms.service import CANCEL_COOLDOWN_SEC, ServiceError
from tools.hero_sms.store import SmsStore
from tools.hero_sms.web_server import IpGuard, create_app
from tools.sms_hub.config import HubConfig, ProviderAccountConfig
from tools.sms_hub.ledger import DeliverabilityLedger
from tools.sms_hub.models import (
    MarketQuote,
    ProviderBalance,
    ProviderCapability,
    ProviderError,
    SmsOrder,
    SmsPollResult,
)
from tools.sms_hub.providers.base import BaseSmsProvider
from tools.sms_hub.router import MultiUpstreamRouter


def _mk_quote(
    provider: str,
    app: str,
    service_key: str,
    country_code: str,
    country_name: str,
    dial_code: str,
    price_cny: float,
    official_rate: float | None,
    stock: int,
) -> MarketQuote:
    return MarketQuote(
        provider=provider,
        pool_type="disposable",
        billing_model="pay_on_sms",
        canonical_app=app,
        service_key=service_key,
        country_code=country_code,
        country_name=country_name,
        dial_code=dial_code,
        operator_or_tier="any",
        nominal_price_raw=round(price_cny / 6.7, 4),
        currency="USD",
        nominal_price_cny=price_cny,
        effective_cost_cny=price_cny,
        stock=stock,
        official_success_rate=official_rate,
        sample_confidence="high" if official_rate is not None else "unknown",
    )


class _FakeProvider(BaseSmsProvider):
    """可控余额、报价、出号、退号与收码的纯本地假上游。"""

    def __init__(
        self,
        hub_cfg: HubConfig,
        provider_id: str,
        *,
        balance_cny: float = 0.0,
        quotes_by_app: dict[str, list[MarketQuote]] | None = None,
        key_configured: bool = True,
    ) -> None:
        super().__init__(hub_cfg, ProviderAccountConfig(enabled=True, api_key="k" if key_configured else ""))
        self.capability = ProviderCapability(
            provider_id=provider_id,
            display_name=provider_id,
            pool_type="disposable",
            billing_model="pay_on_sms",
            currency="USD",
            has_live_success_rate=provider_id in {"hero_sms", "5sim", "smspool"},
            min_cancel_wait_sec=120,
            supports_cancel_refund=True,
            supports_reuse=False,
            supports_long_term=False,
        )
        self.balance_cny = balance_cny
        self.quotes_by_app = quotes_by_app or {}
        self.buy_calls: list[tuple[str, str]] = []
        self.cancel_calls: list[str] = []
        self.finish_calls: list[str] = []
        self.order_states: dict[str, SmsPollResult] = {}
        self._seq = 0

    def get_balance(self) -> ProviderBalance:
        return ProviderBalance(
            provider=self.provider_id,
            key_configured=self.is_key_configured,
            ok=self.is_key_configured,
            balance_raw=round(self.balance_cny / 6.7, 4),
            currency="USD",
            balance_cny=self.balance_cny,
            low_balance=self.balance_cny < 10.0,
            meta={"rating": 96} if self.provider_id == "5sim" else {},
        )

    def fetch_quotes(self, canonical_app: str) -> list[MarketQuote]:
        return list(self.quotes_by_app.get(canonical_app, []))

    def buy_number(
        self,
        canonical_app: str,
        *,
        country_code: str,
        operator_or_tier: str = "",
        max_price_cny: float | None = None,
        extra: dict[str, Any] | None = None,
    ) -> SmsOrder:
        matched = [q for q in self.quotes_by_app.get(canonical_app, []) if q.country_code.lower() == country_code.lower()]
        if not matched:
            raise ProviderError(self.provider_id, "NO_NUMBERS", "无号")
        q = matched[0]
        if self.balance_cny < q.nominal_price_cny:
            raise ProviderError(self.provider_id, "NO_BALANCE", "余额不足")
        self._seq += 1
        oid = f"{self.provider_id}-ord-{self._seq}"
        self.buy_calls.append((canonical_app, q.country_code))
        self.order_states[oid] = SmsPollResult(state="waiting")
        return SmsOrder(
            provider=self.provider_id,
            order_id=oid,
            canonical_app=canonical_app,
            service_key=q.service_key,
            country_code=q.country_code,
            country_name=q.country_name,
            phone_full=f"{q.dial_code.lstrip('+')}70000{self._seq:03d}",
            dial_code=q.dial_code,
            phone_local=f"70000{self._seq:03d}",
            cost_cny=q.nominal_price_cny,
            billing_model="pay_on_sms",
            pool_type="disposable",
            created_at=1_700_000_000,
            expires_at=1_700_001_200,
        )

    def poll_code(self, order: SmsOrder) -> SmsPollResult:
        return self.order_states.get(order.order_id, SmsPollResult(state="waiting"))

    def cancel_order(self, order: SmsOrder) -> bool:
        self.cancel_calls.append(order.order_id)
        self.order_states[order.order_id] = SmsPollResult(state="cancelled")
        return True

    def finish_order(self, order: SmsOrder) -> bool:
        self.finish_calls.append(order.order_id)
        return True


def _build_fake_stack(tmp_path: Path, clock: list[int]) -> dict[str, Any]:
    hub_cfg = HubConfig(
        ledger_db_path=str(tmp_path / "hub_ledger.db"),
        providers={
            pid: ProviderAccountConfig(enabled=True, api_key="k")
            for pid in ("hero_sms", "5sim", "grizzlysms", "textverified")
        },
    )
    p_hero = _FakeProvider(
        hub_cfg,
        "hero_sms",
        balance_cny=15.0,
        quotes_by_app={
            "google": [
                _mk_quote("hero_sms", "google", "go", "76", "安哥拉 Angola", "+244", 0.70, 88.0, 200),
                _mk_quote("hero_sms", "google", "go", "117", "葡萄牙 Portugal", "+351", 1.15, 84.0, 150),
            ],
            "openai": [
                _mk_quote("hero_sms", "openai", "dr", "6", "印度尼西亚 Indonesia", "+62", 0.85, 82.0, 300),
            ],
        },
    )
    p_5sim = _FakeProvider(
        hub_cfg,
        "5sim",
        balance_cny=0.0,  # 初始零余额，但官方胜率最高！
        quotes_by_app={
            "google": [
                _mk_quote("5sim", "google", "google", "england", "英国 England", "+44", 1.05, 95.0, 500),
            ],
            "openai": [
                _mk_quote("5sim", "openai", "openai", "indonesia", "印度尼西亚 Indonesia", "+62", 0.90, 93.0, 400),
            ],
        },
    )
    p_grizzly = _FakeProvider(
        hub_cfg,
        "grizzlysms",
        balance_cny=0.0,
        quotes_by_app={
            "google": [
                _mk_quote("grizzlysms", "google", "go", "22", "印度 India", "+91", 0.45, None, 1000),
            ],
        },
    )
    p_tv = _FakeProvider(
        hub_cfg,
        "textverified",
        balance_cny=30.0,
        quotes_by_app={
            "openai": [
                _mk_quote("textverified", "openai", "openai", "US", "美国 United States", "+1", 2.00, None, 100),
            ],
        },
    )

    router = MultiUpstreamRouter(
        hub_cfg,
        providers={
            "hero_sms": p_hero,
            "5sim": p_5sim,
            "grizzlysms": p_grizzly,
            "textverified": p_tv,
        },
        ledger=DeliverabilityLedger(tmp_path / "hub_ledger.db"),
    )
    store = SmsStore(tmp_path / "app.db")
    plans = {k: DEFAULT_PLANS[k] for k in ("google", "openai", "openai_us", "claude", "cursor")}
    radar = MarketRadar(
        router=router,
        store=store,
        plans=plans,
        refresh_interval_sec=1800,
        log_jsonl_path=tmp_path / "market_radar.jsonl",
    )
    svc = MultiSmsService(
        router=router,
        radar=radar,
        store=store,
        plans=plans,
        now_fn=lambda: clock[0],
    )
    return {
        "router": router,
        "store": store,
        "radar": radar,
        "svc": svc,
        "providers": {"hero_sms": p_hero, "5sim": p_5sim, "grizzlysms": p_grizzly, "textverified": p_tv},
        "jsonl": tmp_path / "market_radar.jsonl",
    }


def test_auto_balance_activation_and_zero_global_blacklist_swap(tmp_path: Path) -> None:
    """验证 3 条核心底线：
    1. 5SIM 零余额时只展示为理论第 1 名，实际自动买有余额的 Hero-SMS；一旦给 5SIM 充钱，下一单自动切到 5SIM；
    2. 买家 A 换号只在本单跳过安哥拉，绝不全局拉黑——买家 B 领号依然优先拿到安哥拉；
    3. 严格执行 122 秒换号冷却与默认 5 次上限。
    """
    clock = [1_700_000_000]
    env = _build_fake_stack(tmp_path, clock)
    store: SmsStore = env["store"]
    radar: MarketRadar = env["radar"]
    svc: MultiSmsService = env["svc"]
    p_hero: _FakeProvider = env["providers"]["hero_sms"]
    p_5sim: _FakeProvider = env["providers"]["5sim"]

    snap = radar.refresh_once(persist_log=True)
    g_view = next(p for p in snap["plans"] if p["plan_id"] == "google")
    assert g_view["theoretical_top"][0]["provider"] == "5sim"
    assert g_view["actionable_top"][0]["provider"] == "hero_sms"
    assert g_view["actionable_top"][0]["country_code"] == "76"
    assert g_view["unrated_cheapest"][0]["provider"] == "grizzlysms"

    # 买家 A 领号 -> 自动买 Hero-SMS 安哥拉
    code_a, code_b, code_c = store.create_codes("google", count=3, prefix="GG", max_swaps=5, now=clock[0])
    v_a1 = svc.acquire(code_a)
    assert v_a1.status == "waiting"
    assert v_a1.country_name == "安哥拉 Angola"

    # 未满 122 秒禁止换号
    with pytest.raises(ServiceError) as cd_err:
        svc.swap(code_a)
    assert cd_err.value.code == "CANCEL_COOLDOWN"

    # 满 122 秒换号 -> 退掉安哥拉，换成葡萄牙（仅本单跳过安哥拉）
    clock[0] += CANCEL_COOLDOWN_SEC
    v_a2 = svc.swap(code_a)
    assert v_a2.country_name == "葡萄牙 Portugal"
    assert v_a2.swap_count == 1
    assert len(p_hero.cancel_calls) == 1

    # 买家 B 领号 -> 依然能拿到安哥拉！（证明绝无全局拉黑误伤！）
    v_b = svc.acquire(code_b)
    assert v_b.country_name == "安哥拉 Angola"

    # 模拟收码永久保存（验证开头 0 不丢失）
    act_b = store.get_latest_activation_for_code(code_b)
    assert act_b is not None
    p_hero.order_states[act_b.activation_id] = SmsPollResult(state="received", code="042819", messages=("G-042819",))
    done_b = svc.poll(code_b)
    assert done_b.status == "received"
    assert done_b.sms_code == "042819"
    assert act_b.activation_id in p_hero.finish_calls

    # 模拟站长往 5SIM 充了 50 元 -> 余额缓存过期后，买家 C 自动切换到 5SIM（无需改代码重启！）
    p_5sim.balance_cny = 50.0
    radar._balances_updated_at = 0
    v_c = svc.acquire(code_c)
    assert v_c.country_name == "英国 England"
    assert p_5sim.buy_calls == [("google", "england")]


def test_admin_console_source_control_logs_and_prefix_gen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """验证管理台 4 大能力：
    1. 按商品实时勾选/取消采购来源，持久化到数据库且立刻生效（0 次多余外部发包）；
    2. 观测日志写入 SQLite + JSONL 且统计夺冠次数；
    3. 后台批量发卡自动使用商品专属前缀（GG-/OA-/OAU-/CL-）；
    4. 卡密查询返回来源上游与人民币成本。
    """
    monkeypatch.delenv("VIRTUAL_SHOP_LOG_DIR", raising=False)
    clock = [1_700_000_000]
    env = _build_fake_stack(tmp_path, clock)
    svc: MultiSmsService = env["svc"]
    p_tv: _FakeProvider = env["providers"]["textverified"]

    slug = "ops_test_9x7m2k4p"
    cfg = AppConfig(admin_path=slug, plans=svc.plans)
    app = create_app(service=svc, config=cfg, ip_guard=IpGuard(write_limit=100, poll_limit=100))

    with TestClient(app) as tc:
        # 1. 手动刷新行情 -> 落盘 SQLite + JSONL
        ref = tc.post(f"/{slug}/api/radar/refresh")
        assert ref.status_code == 200
        body = ref.json()
        assert body["ok"] is True
        assert env["jsonl"].exists()
        jsonl_lines = [json.loads(line) for line in env["jsonl"].read_text(encoding="utf-8").splitlines() if line.strip()]
        assert len(jsonl_lines) == len(svc.plans)

        # 2. 观测日志与夺冠统计接口（同时验证全商品无筛选与单商品筛选）
        all_logs = tc.get(f"/{slug}/api/logs", params={"hours": 24})
        assert all_logs.status_code == 200
        assert len(all_logs.json()["snapshots"]) == len(svc.plans)

        logs = tc.get(f"/{slug}/api/logs", params={"plan_id": "google", "hours": 24})
        assert logs.status_code == 200
        ldata = logs.json()
        assert len(ldata["snapshots"]) == 1
        assert ldata["win_stats"]["google"][0]["provider"] == "5sim"
        assert ldata["win_stats"]["google"][0]["wins"] == 1

        # 3. 批量发卡：验证不同商品自动用不同前缀（OA- / OAU-）
        gen_oa = tc.post(f"/{slug}/api/gen", json={"plan_id": "openai", "count": 2, "note": "测试批"})
        assert gen_oa.status_code == 200
        oa_codes = gen_oa.json()["codes"]
        assert len(oa_codes) == 2 and all(c.startswith("OA-") for c in oa_codes)

        gen_oau = tc.post(f"/{slug}/api/gen", json={"plan_id": "openai_us", "count": 1})
        assert gen_oau.status_code == 200
        assert gen_oau.json()["codes"][0].startswith("OAU-")

        # 4. 来源控制：把 openai 的允许来源改为仅勾选 textverified（剔除 hero_sms / 5sim）
        upd = tc.post(
            f"/{slug}/api/plan-settings",
            json={"plan_id": "openai", "allowed_providers": ["textverified"], "max_price_cny": 2.50},
        )
        assert upd.status_code == 200
        oa_plan_view = next(p for p in upd.json()["overview"]["plans"] if p["plan_id"] == "openai")
        assert oa_plan_view["allowed_providers"] == ["textverified"]
        assert oa_plan_view["actionable_top"][0]["provider"] == "textverified"

        # 立刻用 OA 卡密领号 -> 必须从 textverified 购买（绝不走被关闭的 hero_sms）
        acq = tc.post("/api/sms/acquire", json={"code": oa_codes[0]})
        assert acq.status_code == 200
        assert acq.json()["data"]["country_name"] == "美国 United States"
        assert p_tv.buy_calls == [("openai", "US")]

        # 查询该卡密明细 -> 展示来源上游名称与人民币成本
        insp = tc.get(f"/{slug}/api/inspect", params={"code": oa_codes[0]})
        assert insp.status_code == 200
        act0 = insp.json()["key"]["activations"][0]
        assert act0["provider"] == "textverified"
        assert act0["cost_cny"] == pytest.approx(2.00)

        # 若管理员把该商品的所有来源全部取消勾选 -> Fail-Closed 拒绝买号
        upd_empty = tc.post(
            f"/{slug}/api/plan-settings",
            json={"plan_id": "openai", "allowed_providers": [], "max_price_cny": 2.50},
        )
        assert upd_empty.status_code == 200
        fail_acq = tc.post("/api/sms/acquire", json={"code": oa_codes[1]})
        assert fail_acq.status_code == 503
        assert fail_acq.json()["error"] == "NO_SOURCE_ENABLED"


def test_us_country_filter_never_matches_mauritius_or_other_substrings() -> None:
    """回归：'US' 地区筛选严禁子串误匹配 Mauritius / Russia / Austria / Cyprus / Ukraine。"""
    from tools.sms_hub.router import _matches_country_filter

    # 必须拒绝的非美国国家
    for code, name, dial in [
        ("157", "Mauritius", "+230"),
        ("0", "Russia", "+7"),
        ("50", "Austria", "+43"),
        ("77", "Cyprus", "+357"),
        ("1", "Ukraine", "+380"),
        ("36", "Canada", "+1"),
        ("175", "Australia", "+61"),
    ]:
        q = _mk_quote("smspool", "openai", "671", code, name, dial, 0.80, 100.0, 500)
        assert not _matches_country_filter(q, "US"), f"不应误匹配 {name}"

    # 必须准确命中的美国写法（覆盖 7 家上游各自返回格式）
    for prov, code, name in [
        ("smspool", "1", "United States"),
        ("textverified", "US", "美国实卡 USA (Non-VoIP)"),
        ("nonvoip", "US", "美国三大运营商实卡 USA"),
        ("grizzlysms", "187", "美国 USA"),
        ("5sim", "usa", "usa"),
    ]:
        q = _mk_quote(prov, "openai", "openai", code, name, "+1", 1.50, None, 100)
        assert _matches_country_filter(q, "US"), f"应当命中 {prov} / {name}"

