"""定时多上游行情雷达与核心观测日志模块（严格零花费、纯只读）。

单一职责：
1. 后台每隔固定周期刷新全部 7 家一次性上游的余额、实时行情与双视图排名；
2. 忠实将每轮拉取结果落盘到 SQLite (market_snapshots) 与 logs/market_radar.jsonl，
   供站长在不提前充钱的前提下，观察几小时到数天哪家平台稳居第 1 名且价格最优，再精准充值；
3. 为购号调度层提供最新余额快照与每个服务的实时来源生效配置。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from tools.sms_hub.models import ProviderBalance, ScoredQuote
from tools.sms_hub.router import MultiUpstreamRouter

from .config import DISPOSABLE_PROVIDER_IDS, PROVIDER_DISPLAY_NAMES, PlanConfig
from .store import SmsStore

logger = logging.getLogger("hero_sms.radar")


def _serialize_scored(item: ScoredQuote) -> dict[str, Any]:
    q = item.quote
    return {
        "provider": q.provider,
        "provider_name": PROVIDER_DISPLAY_NAMES.get(q.provider, q.provider),
        "country_code": q.country_code,
        "country_name": q.country_name,
        "dial_code": q.dial_code,
        "operator_or_tier": q.operator_or_tier,
        "price_cny": round(q.nominal_price_cny, 2),
        "official_rate": q.official_success_rate,
        "stock": q.stock,
        "score": item.score,
        "reason": item.reason,
    }


def _serialize_balance(b: ProviderBalance) -> dict[str, Any]:
    return {
        "provider": b.provider,
        "provider_name": PROVIDER_DISPLAY_NAMES.get(b.provider, b.provider),
        "key_configured": b.key_configured,
        "ok": b.ok,
        "balance_raw": round(b.balance_raw, 4),
        "currency": b.currency,
        "balance_cny": round(b.balance_cny, 2),
        "low_balance": b.low_balance,
        "meta": b.meta,
        "error": b.error,
    }


class MarketRadar:
    """定时拉取 7 家上游行情与余额，维护双视图快照与核心观测日志。"""

    def __init__(
        self,
        *,
        router: MultiUpstreamRouter,
        store: SmsStore,
        plans: dict[str, PlanConfig],
        refresh_interval_sec: int = 1800,
        log_jsonl_path: str | Path | None = None,
    ) -> None:
        self.router = router
        self.store = store
        self.plans = dict(plans)
        self._refresh_interval_sec = max(60, int(refresh_interval_sec))
        self._log_jsonl_path = Path(log_jsonl_path) if log_jsonl_path else None
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._balances: dict[str, ProviderBalance] = {}
        self._balances_updated_at: int = 0
        self._last_quotes_by_app: dict[str, list[Any]] = {}
        self._plan_views: dict[str, dict[str, Any]] = {}
        self._last_refreshed_at: int = 0
        self._last_error: str = ""
        self._refreshing: bool = False

    def get_effective_plan_rule(self, plan_id: str) -> tuple[tuple[str, ...], float]:
        """返回某个服务当前生效的 (允许采购来源列表, 最高采购封顶价元)，优先取后台管理页保存的覆盖值。"""
        plan = self.plans[plan_id]
        overrides = self.store.get_plan_overrides()
        ov = overrides.get(plan_id)
        if ov is not None:
            return ov.allowed_providers, ov.max_price_cny
        return plan.allowed_providers, plan.max_price_cny

    def refresh_balances_if_stale(self, *, max_age_sec: int = 120) -> dict[str, ProviderBalance]:
        """查询最新余额（缓存未过期直接复用；过期或首次则刷新，确保刚充值 2 分钟内自动启用购号）。"""
        now = int(time.time())
        with self._lock:
            if self._balances and (now - self._balances_updated_at) < max_age_sec:
                return dict(self._balances)

        all_bals = self.router.get_all_balances()
        bmap = {b.provider: b for b in all_bals if b.provider in DISPOSABLE_PROVIDER_IDS}
        with self._lock:
            self._balances = bmap
            self._balances_updated_at = int(time.time())
        return dict(bmap)

    def _append_jsonl_log(self, record: dict[str, Any]) -> None:
        if self._log_jsonl_path is None or os.environ.get("VIRTUAL_SHOP_LOG_DIR", "").strip() == "-":
            return
        try:
            self._log_jsonl_path.parent.mkdir(parents=True, exist_ok=True)
            with self._log_jsonl_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError as exc:
            logger.debug("[雷达] 写入 JSONL 行情日志失败（已忽略）: %s", exc)

    def _compute_plan_view(
        self,
        pid: str,
        plan: PlanConfig,
        *,
        allowed: tuple[str, ...],
        ceiling_cny: float,
        app_quotes: list[Any],
        bmap: dict[str, ProviderBalance],
        ts: int,
    ) -> dict[str, Any]:
        theoretical = self.router.rank_quotes(
            plan.canonical_app,
            pool_type="disposable",
            max_price_cny=ceiling_cny,
            country_filter=plan.country_filter,
            provider_ids=allowed,
            only_key_ready=False,
            only_funded=False,
            preloaded_quotes=app_quotes,
        )
        actionable = self.router.rank_quotes(
            plan.canonical_app,
            pool_type="disposable",
            max_price_cny=ceiling_cny,
            country_filter=plan.country_filter,
            provider_ids=allowed,
            only_key_ready=True,
            only_funded=True,
            balances_map=bmap,
            preloaded_quotes=app_quotes,
        )

        # 无官方实时率上游各选 1 条最便宜报价单列，便于判断低价渠道是否值得充钱试测
        unrated_by_p: dict[str, ScoredQuote] = {}
        for item in theoretical:
            if item.quote.official_success_rate is not None:
                continue
            prev = unrated_by_p.get(item.quote.provider)
            if prev is None or item.effective_cost_cny < prev.effective_cost_cny:
                unrated_by_p[item.quote.provider] = item
        unrated_top = sorted(unrated_by_p.values(), key=lambda x: x.effective_cost_cny)[:5]

        return {
            "plan_id": pid,
            "plan_name": plan.name,
            "canonical_app": plan.canonical_app,
            "key_prefix": plan.key_prefix,
            "country_filter": plan.country_filter,
            "default_max_swaps": plan.default_max_swaps,
            "allowed_providers": list(allowed),
            "max_price_cny": ceiling_cny,
            "theoretical_top": [_serialize_scored(x) for x in theoretical[:5]],
            "actionable_top": [_serialize_scored(x) for x in actionable[:5]],
            "unrated_cheapest": [_serialize_scored(x) for x in unrated_top],
            "sampled_at": ts,
        }

    def recompute_plan_view(self, plan_id: str) -> dict[str, Any] | None:
        """管理员修改某个商品的来源或封顶价后，纯本地重算该商品双视图（0 次外部发包）。"""
        plan = self.plans.get(plan_id)
        if plan is None:
            return None
        allowed, ceiling_cny = self.get_effective_plan_rule(plan_id)
        with self._lock:
            app_quotes = self._last_quotes_by_app.get(plan.canonical_app)
            if app_quotes is None:
                return None
            bmap = dict(self._balances)
            ts = self._last_refreshed_at or int(time.time())
        view = self._compute_plan_view(
            plan_id,
            plan,
            allowed=allowed,
            ceiling_cny=ceiling_cny,
            app_quotes=app_quotes,
            bmap=bmap,
            ts=ts,
        )
        with self._lock:
            self._plan_views[plan_id] = view
        return view

    def refresh_once(self, *, persist_log: bool = True) -> dict[str, Any]:
        """立即执行一轮全 7 家上游余额 + 全商品双视图行情拉取，并写入核心观测日志。"""
        with self._lock:
            if self._refreshing:
                return self.get_dashboard_snapshot()
            self._refreshing = True

        ts = int(time.time())
        try:
            bmap = self.refresh_balances_if_stale(max_age_sec=0)
            overrides = self.store.get_plan_overrides()

            # 按 canonical_app 复用同业务行情拉取，减少对外发包次数（AGENTS.md Rule VIII.2）
            quotes_by_app: dict[str, list[Any]] = {}
            for plan in self.plans.values():
                if self._stop_event.is_set():
                    return self.get_dashboard_snapshot()
                if plan.canonical_app not in quotes_by_app:
                    quotes_by_app[plan.canonical_app] = self.router.fetch_all_quotes(
                        plan.canonical_app,
                        pool_type="disposable",
                        provider_ids=DISPOSABLE_PROVIDER_IDS,
                    )
            if self._stop_event.is_set():
                return self.get_dashboard_snapshot()

            new_views: dict[str, dict[str, Any]] = {}
            for pid, plan in self.plans.items():
                ov = overrides.get(pid)
                allowed = ov.allowed_providers if ov is not None else plan.allowed_providers
                ceiling_cny = ov.max_price_cny if ov is not None else plan.max_price_cny
                app_quotes = quotes_by_app.get(plan.canonical_app, [])

                view = self._compute_plan_view(
                    pid,
                    plan,
                    allowed=allowed,
                    ceiling_cny=ceiling_cny,
                    app_quotes=app_quotes,
                    bmap=bmap,
                    ts=ts,
                )
                new_views[pid] = view
                theo_ser = view["theoretical_top"]
                act_ser = view["actionable_top"]
                unr_ser = view["unrated_cheapest"]

                if persist_log:
                    t0 = theo_ser[0] if theo_ser else None
                    a0 = act_ser[0] if act_ser else None
                    self.store.record_market_snapshot(
                        sampled_at=ts,
                        plan_id=pid,
                        canonical_app=plan.canonical_app,
                        theoretical_provider=t0["provider"] if t0 else "",
                        theoretical_country=t0["country_name"] if t0 else "",
                        theoretical_rate=t0["official_rate"] if t0 else None,
                        theoretical_price_cny=t0["price_cny"] if t0 else None,
                        actionable_provider=a0["provider"] if a0 else "",
                        actionable_country=a0["country_name"] if a0 else "",
                        actionable_price_cny=a0["price_cny"] if a0 else None,
                        payload={
                            "theoretical_top": theo_ser[:3],
                            "actionable_top": act_ser[:3],
                            "unrated_cheapest": unr_ser[:3],
                        },
                    )
                    self._append_jsonl_log(
                        {
                            "time": datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S"),
                            "plan_id": pid,
                            "canonical_app": plan.canonical_app,
                            "max_price_cny": ceiling_cny,
                            "theoretical_top1": t0,
                            "actionable_top1": a0,
                            "unrated_cheapest": unr_ser[:3],
                        }
                    )

            with self._lock:
                self._last_quotes_by_app = quotes_by_app
                self._plan_views = new_views
                self._last_refreshed_at = ts
                self._last_error = ""
            logger.info("[行情雷达] 完成一轮 7 上游观测刷新（共 %d 个商品，已记录观测日志）", len(new_views))
        except Exception as exc:
            with self._lock:
                self._last_error = str(exc)
            logger.warning("[行情雷达] 本轮刷新异常: %s", exc)
        finally:
            with self._lock:
                self._refreshing = False

        return self.get_dashboard_snapshot()

    def get_dashboard_snapshot(self) -> dict[str, Any]:
        """返回管理台实时展示所需的全量只读视图。"""
        with self._lock:
            bals = [
                _serialize_balance(self._balances[pid])
                for pid in DISPOSABLE_PROVIDER_IDS
                if pid in self._balances
            ]
            # 尚未刷新过时补出静态占位，保证前端开关始终可见
            if not bals:
                bals = [
                    {
                        "provider": pid,
                        "provider_name": PROVIDER_DISPLAY_NAMES.get(pid, pid),
                        "key_configured": self.router.providers[pid].is_key_configured if pid in self.router.providers else False,
                        "ok": False,
                        "balance_raw": 0.0,
                        "currency": "USD",
                        "balance_cny": 0.0,
                        "low_balance": False,
                        "meta": {},
                        "error": "等待首次刷新",
                    }
                    for pid in DISPOSABLE_PROVIDER_IDS
                ]

            overrides = self.store.get_plan_overrides()
            plans_list: list[dict[str, Any]] = []
            for pid, plan in self.plans.items():
                cached = self._plan_views.get(pid)
                ov = overrides.get(pid)
                allowed = list(ov.allowed_providers) if ov is not None else list(plan.allowed_providers)
                ceiling = ov.max_price_cny if ov is not None else plan.max_price_cny
                if cached:
                    item = dict(cached)
                    item["allowed_providers"] = allowed
                    item["max_price_cny"] = ceiling
                else:
                    item = {
                        "plan_id": pid,
                        "plan_name": plan.name,
                        "canonical_app": plan.canonical_app,
                        "key_prefix": plan.key_prefix,
                        "country_filter": plan.country_filter,
                        "default_max_swaps": plan.default_max_swaps,
                        "allowed_providers": allowed,
                        "max_price_cny": ceiling,
                        "theoretical_top": [],
                        "actionable_top": [],
                        "unrated_cheapest": [],
                        "sampled_at": 0,
                    }
                plans_list.append(item)

            return {
                "last_refreshed_at": self._last_refreshed_at,
                "last_refreshed_text": datetime.fromtimestamp(self._last_refreshed_at).strftime("%Y-%m-%d %H:%M:%S")
                if self._last_refreshed_at
                else "尚未刷新",
                "refresh_interval_sec": self._refresh_interval_sec,
                "refreshing": self._refreshing,
                "last_error": self._last_error,
                "all_providers": [
                    {"id": pid, "name": PROVIDER_DISPLAY_NAMES.get(pid, pid)}
                    for pid in DISPOSABLE_PROVIDER_IDS
                ],
                "balances": bals,
                "plans": plans_list,
            }

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            self.refresh_once(persist_log=True)
            wait_sec = self._refresh_interval_sec if not self._last_error else min(300, self._refresh_interval_sec)
            self._stop_event.wait(wait_sec)

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._run_loop, name="sms-market-radar", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=5.0)
