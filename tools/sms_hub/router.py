# -*- coding: utf-8 -*-
"""统一多上游实时比对、动态打分与跨平台调度路由引擎。

核心设计（严格遵循“两个独立池 + 真实含损耗成本 + 自家实测账本优先 + 跨上游换号”）：
1. 池子 A（disposable / pay_on_sms）：Hero-SMS / 5SIM / SMSPool / TextVerified / NonVoIP / GrizzlySMS / Redline，
   收不到码自动退余额，按「自家24h实测成功率 + 官方实时成功率 + 库存深度 + 单价」综合打分；
2. 池子 B（long_term / pay_on_issue）：msg688 美英实卡长效（2-30天无限复收）与 NonVoIP 30天长效；
   对 pay_on_issue（出号不退）强制按 `标价 ÷ 实时成功率` 折算真实成本，低于红线自动告警熔断！
3. 支持并行跨不同上游域名拉取行情（同一域名内部仍由 HostTrafficGuard 严格串行防封），
   支持换号时自动排除已失败的 `(provider, country_code)` 实现跨平台换号！
"""
from __future__ import annotations

import concurrent.futures
import logging
import re
from typing import Any, Iterable

from .config import CANONICAL_APP_CATALOG, HubConfig, load_hub_config
from .ledger import DeliverabilityLedger
from .models import (
    MarketQuote,
    PoolType,
    ProviderBalance,
    ProviderError,
    ScoredQuote,
    SmsOrder,
    SmsPollResult,
)
from .providers import BaseSmsProvider, build_all_providers

logger = logging.getLogger("sms_hub.router")


_US_NAME_RE = re.compile(r"\b(?:us|usa|united\s+states)\b", re.IGNORECASE)
_UK_NAME_RE = re.compile(r"\b(?:uk|gb|england|united\s+kingdom)\b", re.IGNORECASE)


def _matches_country_filter(q: MarketQuote, country_filter: str) -> bool:
    """精确词边界/别名国家匹配，严禁普通子串误伤（例如 'US' 绝不能误匹配 'Mauritius'/'Russia'/'Austria'）。"""
    cf = country_filter.strip().lower()
    if not cf:
        return True
    code_l = q.country_code.strip().lower()
    name_l = q.country_name.strip().lower()

    if cf in {"us", "usa", "united states", "美国"}:
        if code_l in {"us", "usa", "united states"}:
            return True
        return bool(_US_NAME_RE.search(name_l) or "美国" in q.country_name)

    if cf in {"uk", "gb", "england", "united kingdom", "英国"}:
        if code_l in {"uk", "gb", "england", "united kingdom"}:
            return True
        return bool(_UK_NAME_RE.search(name_l) or "英国" in q.country_name)

    if code_l == cf:
        return True
    if any(ord(ch) > 127 for ch in cf):
        return cf in name_l
    return bool(re.search(rf"\b{re.escape(cf)}\b", name_l))


class MultiUpstreamRouter:
    """多上游接码统一调度中心（只读比对 + 显式下单 + 实测账本闭环）。"""

    def __init__(
        self,
        cfg: HubConfig | None = None,
        *,
        providers: dict[str, BaseSmsProvider] | None = None,
        ledger: DeliverabilityLedger | None = None,
    ) -> None:
        self.cfg = cfg or load_hub_config()
        self.ledger = ledger if ledger is not None else DeliverabilityLedger(self.cfg.ledger_db_path)
        self.providers: dict[str, BaseSmsProvider] = (
            dict(providers) if providers is not None else build_all_providers(self.cfg)
        )

    def close(self) -> None:
        for prov in self.providers.values():
            prov.close()

    def get_all_balances(self) -> list[ProviderBalance]:
        """并行查询所有已启用上游的余额与低水位告警（按不同主机并发、互不阻塞）。"""
        enabled = [p for p in self.providers.values() if p.account_cfg.enabled]
        if not enabled:
            return []
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(enabled)) as ex:
            return list(ex.map(lambda p: p.get_balance(), enabled))

    def fetch_all_quotes(
        self,
        canonical_app: str,
        *,
        pool_type: PoolType | None = None,
        provider_ids: Iterable[str] | None = None,
    ) -> list[MarketQuote]:
        """并发拉取所有适配该业务的上游实时行情（依赖各上游有界缓存，通常 0~3 秒返回）。"""
        if canonical_app not in CANONICAL_APP_CATALOG:
            raise ValueError(f"未知业务名 {canonical_app!r}，可选: {', '.join(CANONICAL_APP_CATALOG)}")

        allowed_set = set(provider_ids) if provider_ids else None
        targets = [
            p for pid, p in self.providers.items()
            if p.account_cfg.enabled
            and (allowed_set is None or pid in allowed_set)
            and (pool_type is None or p.capability.pool_type == pool_type or (pool_type == "long_term" and p.capability.supports_long_term))
        ]
        if not targets:
            return []

        def _safe_fetch(p: BaseSmsProvider) -> list[MarketQuote]:
            try:
                rows = p.fetch_quotes(canonical_app)
                if pool_type is not None:
                    rows = [r for r in rows if r.pool_type == pool_type]
                return rows
            except ProviderError as exc:
                logger.warning("[%s] 拉取 %s 行情失败: %s", p.provider_id, canonical_app, exc.message)
                return []
            except Exception as exc:
                logger.warning("[%s] 拉取 %s 行情异常: %s", p.provider_id, canonical_app, exc)
                return []

        out: list[MarketQuote] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(targets)) as ex:
            for batch in ex.map(_safe_fetch, targets):
                out.extend(batch)
        return out

    def rank_quotes(
        self,
        canonical_app: str,
        *,
        pool_type: PoolType = "disposable",
        max_price_cny: float | None = None,
        country_filter: str = "",
        exclude_pairs: set[tuple[str, str]] | None = None,
        provider_ids: Iterable[str] | None = None,
        only_key_ready: bool = False,
        only_funded: bool = False,
        balances_map: dict[str, ProviderBalance] | None = None,
        preloaded_quotes: list[MarketQuote] | None = None,
    ) -> list[ScoredQuote]:
        """核心择优算法（极简稳健版）：
        1. 严禁因单个买家换号全局拉黑健康线路（仅通过 exclude_pairs 在本单内避开刚试过的国家/上游）；
        2. 有官方实时成功率的平台按「官方率 + 大样本置信加权 - 价格惩罚」公平竞争，有自家实测记录后平滑融合；
        3. 无官方实时成功率的平台（TextVerified / NonVoIP / 灰熊 / 红线）保留冷启动分参与候选与换号补位；
        4. 支持按商品维度白名单 provider_ids 精准控制采购来源。
        """
        quotes = (
            list(preloaded_quotes)
            if preloaded_quotes is not None
            else self.fetch_all_quotes(canonical_app, pool_type=pool_type, provider_ids=provider_ids)
        )
        allowed_set = set(provider_ids) if provider_ids is not None else None
        excluded = exclude_pairs or set()
        c_filter = country_filter.strip().lower()

        scored: list[ScoredQuote] = []
        for q in quotes:
            if q.pool_type != pool_type:
                continue
            if allowed_set is not None and q.provider not in allowed_set:
                continue
            prov = self.providers.get(q.provider)
            if prov is None:
                continue
            if only_key_ready and not prov.is_key_configured:
                continue
            if only_funded and balances_map is not None:
                bal = balances_map.get(q.provider)
                if bal is None or not bal.ok or bal.balance_cny < q.nominal_price_cny:
                    continue
            if (q.provider, q.country_code.lower()) in excluded:
                continue
            if c_filter and not _matches_country_filter(q, c_filter):
                continue
            if max_price_cny is not None and q.effective_cost_cny > max_price_cny:
                continue
            if q.stock <= 0:
                continue

            # 5SIM 反封号保护：近 1 小时账户级取消占比 >= 75% 且完结 >= 8 单时自动暂停该上游，防触发 1 小时封禁
            if prov.capability.cancel_ban_sensitive:
                tot_1h, cancel_pct = self.ledger.get_provider_cancel_ratio(q.provider, window_sec=3600)
                if tot_1h >= 8 and cancel_pct >= 75.0:
                    continue

            # pay_on_issue 红线保护（仅当使用出号不退上游时生效）
            if q.billing_model == "pay_on_issue" and q.official_success_rate is not None:
                if q.official_success_rate < self.cfg.pay_on_issue_min_success_rate:
                    reason = f"低成功率熔断({q.official_success_rate:.1f}%<{self.cfg.pay_on_issue_min_success_rate:.0f}%)"
                    scored.append(
                        ScoredQuote(
                            quote=q,
                            score=-100.0,
                            blended_success_rate=q.official_success_rate,
                            local_attempts_24h=0,
                            local_success_rate_24h=None,
                            local_p50_latency_sec=None,
                            effective_cost_cny=q.effective_cost_cny,
                            reason=reason,
                        )
                    )
                    continue

            tel = self.ledger.get_route_telemetry(q.provider, canonical_app, q.country_code, window_sec=86400)

            # 融合成功率：无官方成功率时给中性分参与候选/换号补位；自家积累真实样本后平滑提升权重
            official_sr = q.official_success_rate
            if official_sr is not None:
                # 防止 SMSPool 无样本量冷门小国 100% 霸榜：confidence != high 时保守封顶参与排序
                if q.sample_confidence == "medium" and official_sr > 74.0:
                    official_sr = 74.0
                elif q.sample_confidence == "low" and official_sr > 62.0:
                    official_sr = 62.0

            if tel.attempts >= 5 and tel.success_rate is not None:
                local_w = min(0.80, tel.attempts / 25.0)
                if official_sr is not None:
                    blended = tel.success_rate * local_w + official_sr * (1.0 - local_w)
                    reason = f"融合(自家{tel.attempts}单 {tel.success_rate:.0f}% + 官方{q.official_success_rate:.0f}%)"
                else:
                    blended = tel.success_rate * local_w + 58.0 * (1.0 - local_w)
                    reason = f"自家实测({tel.attempts}单 {tel.success_rate:.0f}%)"
            elif official_sr is not None:
                blended = official_sr
                reason = f"官方实时率({q.official_success_rate:.0f}%, 置信:{q.sample_confidence})"
            else:
                blended = 58.0
                reason = "无官方实时率(按低价/补位/人工开启参与)"

            price_weight = 1.5 if q.pool_type == "long_term" else 8.0
            price_penalty = q.effective_cost_cny * price_weight
            conf_bonus = 6.0 if (tel.attempts >= 10 or q.sample_confidence == "high") else 0.0
            stock_bonus = 4.0 if q.stock >= 1000 else (2.0 if q.stock >= 100 else 0.0)
            if blended < 35.0:
                continue
            final_score = round(blended + conf_bonus + stock_bonus - price_penalty, 2)

            scored.append(
                ScoredQuote(
                    quote=q,
                    score=final_score,
                    blended_success_rate=round(blended, 2),
                    local_attempts_24h=tel.attempts,
                    local_success_rate_24h=tel.success_rate,
                    local_p50_latency_sec=tel.p50_latency_sec,
                    effective_cost_cny=q.effective_cost_cny,
                    reason=reason,
                )
            )

        scored.sort(key=lambda s: (-s.score, s.effective_cost_cny))
        return scored

    def get_dual_view_for_app(
        self,
        canonical_app: str,
        *,
        allowed_providers: Iterable[str],
        max_price_cny: float | None = None,
        country_filter: str = "",
        balances_map: dict[str, ProviderBalance] | None = None,
        top_n: int = 5,
    ) -> dict[str, list[ScoredQuote]]:
        """双视图排名（供管理台与核心观测日志使用）：
        - theoretical_top: 不看余额，全网允许来源里的理论前 N 名（用于观察谁一直排第一，决定给谁充钱）
        - actionable_top:  只看已配置密钥且当前余额够买的前 N 名（当前真正下单会买谁）
        - unrated_cheapest: 无官方实时成功率上游（TextVerified/NonVoIP/灰熊/红线）的实时最低价前 N 名
        """
        allowed_list = list(allowed_providers)
        raw_quotes = self.fetch_all_quotes(canonical_app, pool_type="disposable", provider_ids=allowed_list)
        bmap = balances_map if balances_map is not None else {b.provider: b for b in self.get_all_balances()}

        theoretical = self.rank_quotes(
            canonical_app,
            pool_type="disposable",
            max_price_cny=max_price_cny,
            country_filter=country_filter,
            provider_ids=allowed_list,
            only_key_ready=False,
            only_funded=False,
            preloaded_quotes=raw_quotes,
        )
        actionable = self.rank_quotes(
            canonical_app,
            pool_type="disposable",
            max_price_cny=max_price_cny,
            country_filter=country_filter,
            provider_ids=allowed_list,
            only_key_ready=True,
            only_funded=True,
            balances_map=bmap,
            preloaded_quotes=raw_quotes,
        )
        # 无官方实时率上游各挑 1 条最便宜报价，防止低价机会被淹没
        unrated_by_p: dict[str, ScoredQuote] = {}
        for item in theoretical:
            if item.quote.official_success_rate is not None:
                continue
            prev = unrated_by_p.get(item.quote.provider)
            if prev is None or item.effective_cost_cny < prev.effective_cost_cny:
                unrated_by_p[item.quote.provider] = item
        unrated_sorted = sorted(unrated_by_p.values(), key=lambda x: x.effective_cost_cny)

        return {
            "theoretical_top": theoretical[:top_n],
            "actionable_top": actionable[:top_n],
            "unrated_cheapest": unrated_sorted[:top_n],
        }

    def acquire_best(
        self,
        canonical_app: str,
        *,
        pool_type: PoolType = "disposable",
        max_price_cny: float | None = None,
        country_filter: str = "",
        exclude_pairs: set[tuple[str, str]] | None = None,
        provider_ids: Iterable[str] | None = None,
        card_code: str = "",
        max_attempts: int = 3,
        balances_map: dict[str, ProviderBalance] | None = None,
    ) -> SmsOrder:
        """显式下单：按实时排名依次尝试已启用、已配密钥且余额充足的最优上游，并自动写入自家实测账本。"""
        balances = balances_map if balances_map is not None else {b.provider: b for b in self.get_all_balances()}
        ranked = self.rank_quotes(
            canonical_app,
            pool_type=pool_type,
            max_price_cny=max_price_cny,
            country_filter=country_filter,
            exclude_pairs=exclude_pairs,
            provider_ids=provider_ids,
            only_key_ready=True,
            only_funded=True,
            balances_map=balances,
        )
        # 严格 Fail-Closed：rank_quotes 仅保留 score <= -100 的熔断线路用于界面提示，真实下单绝不可触发扣款！
        eligible = [item for item in ranked if item.score > -100.0]
        if not eligible:
            raise ProviderError("router", "NO_ELIGIBLE_UPSTREAM", f"当前没有余额充足且未触发熔断红线的上游可承接 {canonical_app}")

        last_err: Exception | None = None
        tried: set[tuple[str, str]] = set()
        for item in eligible:
            q = item.quote
            pair = (q.provider, q.country_code.lower())
            if pair in tried:
                continue
            tried.add(pair)
            prov = self.providers[q.provider]
            try:
                order = prov.buy_number(
                    canonical_app,
                    country_code=q.country_code,
                    operator_or_tier=q.operator_or_tier,
                    max_price_cny=max_price_cny,
                    extra={
                        **q.raw_meta,
                        "item_key": q.service_key,
                        "service_key": q.service_key,
                        "country_name": q.country_name,
                        "dial_code": q.dial_code,
                    },
                )
                self.ledger.record_issued(
                    provider=order.provider,
                    canonical_app=canonical_app,
                    country_code=order.country_code,
                    order_id=order.order_id,
                    cost_cny=order.cost_cny,
                    billing_model=order.billing_model,
                    operator_or_tier=order.operator_or_tier,
                    card_code=card_code,
                )
                return order
            except ProviderError as exc:
                last_err = exc
                logger.warning("[%s] 下单失败自动切下一家 (%s/%s): %s", q.provider, canonical_app, q.country_code, exc.message)
                if len(tried) >= max_attempts:
                    break

        raise ProviderError("router", "ALL_ATTEMPTS_FAILED", f"尝试 {len(tried)} 条线路均未拿到号: {last_err}")

    def poll_and_record(self, order: SmsOrder) -> SmsPollResult:
        """查询验证码并在收到码/取消/超时时自动回写自家实测账本。"""
        prov = self.providers[order.provider]
        res = prov.poll_code(order)
        if res.state in ("received", "cancelled", "expired"):
            self.ledger.record_outcome(provider=order.provider, order_id=order.order_id, status=res.state)
        return res

    def swap_order(
        self,
        current_order: SmsOrder,
        *,
        card_code: str,
        swap_reason: str = "no_sms",
        previously_failed: set[tuple[str, str]] | None = None,
        max_price_cny: float | None = None,
        country_filter: str = "",
    ) -> SmsOrder:
        """跨上游安全换号：后端强制校验 120s 冷静期与单卡上限，自动跳过失败的 (上游,国家) 切新通道。"""
        max_swaps = (
            self.cfg.default_max_swaps_long_term
            if current_order.pool_type == "long_term"
            else self.cfg.default_max_swaps_disposable
        )
        ok, msg, _ = self.ledger.check_swap_allowed(
            card_code=card_code,
            order_created_at=current_order.created_at,
            min_wait_sec=self.cfg.min_swap_wait_sec,
            max_swaps=max_swaps,
        )
        if not ok:
            raise ProviderError("router", "SWAP_DENIED", msg)

        prov = self.providers[current_order.provider]
        if prov.capability.supports_cancel_refund:
            prov.cancel_order(current_order)
        self.ledger.record_outcome(
            provider=current_order.provider,
            order_id=current_order.order_id,
            status="cancelled",
            swap_reason=swap_reason,
        )

        excludes = set(previously_failed or set())
        excludes.add((current_order.provider, current_order.country_code.lower()))
        return self.acquire_best(
            current_order.canonical_app,
            pool_type=current_order.pool_type,
            max_price_cny=max_price_cny,
            country_filter=country_filter,
            exclude_pairs=excludes,
            card_code=card_code,
        )
