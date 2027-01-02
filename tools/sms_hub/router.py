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


class MultiUpstreamRouter:
    """多上游接码统一调度中心（只读比对 + 显式下单 + 实测账本闭环）。"""

    def __init__(self, cfg: HubConfig | None = None) -> None:
        self.cfg = cfg or load_hub_config()
        self.ledger = DeliverabilityLedger(self.cfg.ledger_db_path)
        self.providers: dict[str, BaseSmsProvider] = build_all_providers(self.cfg)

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
        only_key_ready: bool = False,
        only_funded: bool = False,
        balances_map: dict[str, ProviderBalance] | None = None,
    ) -> list[ScoredQuote]:
        """核心择优算法：融合自家 24h 实测账本 + 官方实时率 + 真实含损耗成本，排出全局最优顺序。"""
        quotes = self.fetch_all_quotes(canonical_app, pool_type=pool_type)
        excluded = exclude_pairs or set()
        c_filter = country_filter.strip().lower()

        scored: list[ScoredQuote] = []
        for q in quotes:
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
            if c_filter and c_filter not in q.country_code.lower() and c_filter not in q.country_name.lower():
                continue
            if max_price_cny is not None and q.effective_cost_cny > max_price_cny:
                continue
            if q.stock <= 0:
                continue

            # 5SIM 反封号保护：近 1 小时取消占比 > 75% 且完结 >= 8 单时自动暂停该上游避免触发 1 小时封禁
            if prov.capability.cancel_ban_sensitive:
                tot_1h, cancel_pct = self.ledger.get_provider_cancel_ratio(q.provider, window_sec=3600)
                if tot_1h >= 8 and cancel_pct >= 75.0:
                    continue

            # msg688 等 pay_on_issue 红线保护：近期官方成功率低于红线时不进入高优先推荐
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

            # 连续失败 3 次以上的脏线路直接严厉惩罚
            if tel.recent_consecutive_failures >= 3:
                continue

            # 融合成功率：自家实测越多权重越高（达到 20 单后占 80% 主导权）
            official_sr = q.official_success_rate
            if official_sr is not None:
                # 防止 SMSPool 无样本量冷门小国 100% 霸榜：confidence != high 时保守封顶参与排序
                if q.sample_confidence == "medium" and official_sr > 74.0:
                    official_sr = 74.0
                elif q.sample_confidence == "low" and official_sr > 62.0:
                    official_sr = 62.0

            if tel.attempts > 0 and tel.success_rate is not None:
                local_w = min(0.85, tel.attempts / 20.0)
                if official_sr is not None:
                    blended = tel.success_rate * local_w + official_sr * (1.0 - local_w)
                    reason = f"融合(自家{tel.attempts}单 {tel.success_rate:.0f}% + 官方{q.official_success_rate:.0f}%)"
                else:
                    blended = tel.success_rate * local_w + 55.0 * (1.0 - local_w)
                    reason = f"自家实测({tel.attempts}单 {tel.success_rate:.0f}%)"
            elif official_sr is not None:
                blended = official_sr
                reason = f"官方实时率({q.official_success_rate:.0f}%, 置信:{q.sample_confidence})"
            else:
                # 无官方实时率且尚无自家实测记录的上游（Grizzly/Redline/TextVerified/NonVoIP）：
                # 给中性冷启动分 58 分，需先通过小流量自测点亮自家账本后再升权（绝不盲压高确信线路）
                blended = 58.0
                reason = "冷启动待自测(无官方实时率)"

            # 综合性价比分：大样本高确信线路加权优先，长效池按更温和的价格系数避免误伤 30 天长租卡
            price_weight = 1.5 if q.pool_type == "long_term" else 8.0
            price_penalty = q.effective_cost_cny * price_weight
            conf_bonus = 6.0 if (tel.attempts >= 10 or q.sample_confidence == "high") else 0.0
            stock_bonus = 4.0 if q.stock >= 1000 else (2.0 if q.stock >= 100 else 0.0)
            # 过滤官方明确极低成功率（<35%）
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

    def acquire_best(
        self,
        canonical_app: str,
        *,
        pool_type: PoolType = "disposable",
        max_price_cny: float | None = None,
        country_filter: str = "",
        exclude_pairs: set[tuple[str, str]] | None = None,
        card_code: str = "",
        max_attempts: int = 3,
    ) -> SmsOrder:
        """显式下单：按实时排名依次尝试已配密钥且余额充足的最优上游，并自动写入自家实测账本。"""
        balances = {b.provider: b for b in self.get_all_balances()}
        ranked = self.rank_quotes(
            canonical_app,
            pool_type=pool_type,
            max_price_cny=max_price_cny,
            country_filter=country_filter,
            exclude_pairs=exclude_pairs,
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
                    extra={"item_key": q.service_key, "service_key": q.service_key},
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
