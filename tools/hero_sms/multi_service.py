"""统一多上游一次性接码业务编排层（极简、低耦合、零全局拉黑）。

单一职责：只做 3 件事——领号（acquire）、查码（poll）、换号（swap），
并严格守住 5 条底线：
1. 按卡密级细粒度锁防并发重买（绝不因为 A 买家慢请求卡住 B 买家）；
2. 每次买号严格遵守管理台为该商品勾选的「允许采购来源」与「采购封顶价」，且自动只从当前有余额上游买号
   （只要站长给任意已勾选上游充钱，余额刷新后自动生效，无需改代码重启）；
3. 换号前后端双校验满 122 秒冷却与默认最多免费换 5 次；
4. 换号只在本单内跳过刚试过的 (上游, 国家) 组合，兑现“免费换 5 次全新国家”，绝不误杀全局健康线路；
5. 收到验证码永远按纯文本保留（不丢开头 0）并永久落库。
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Callable

from tools.sms_hub.models import ProviderError, SmsOrder
from tools.sms_hub.router import MultiUpstreamRouter

from .config import PROVIDER_DISPLAY_NAMES, PlanConfig
from .market_radar import MarketRadar
from .service import (
    ACTIVATION_WINDOW_SEC,
    CANCEL_COOLDOWN_SEC,
    FRESH_ACQUIRE_GRACE_SEC,
    ServiceError,
    SmsSessionView,
)
from .store import ActivationRecord, RedeemCodeRecord, SmsStore, normalize_code

logger = logging.getLogger("hero_sms.multi_service")


def _provider_err_to_service_error(err: ProviderError) -> ServiceError:
    if err.local_cooldown or err.transient:
        return ServiceError(
            "UPSTREAM_TEMPORARY_ERROR",
            "上游接码通道暂时繁忙，请稍等几秒重试（您的卡密和当前号码不受影响）",
            http_status=503,
        )
    if err.code in {"NO_ELIGIBLE_UPSTREAM", "NO_NUMBERS", "ALL_ATTEMPTS_FAILED"}:
        return ServiceError("NO_NUMBERS", "当前暂时无可用号码，请稍等片刻再试", http_status=503)
    return ServiceError(err.code or "UPSTREAM_ERROR", f"接码通道暂时异常（{err.code}），请稍后重试", http_status=502)


def _activation_to_sms_order(act: ActivationRecord, canonical_app: str) -> SmsOrder:
    try:
        raw_meta = json.loads(act.raw_meta_json) if act.raw_meta_json else {}
        if not isinstance(raw_meta, dict):
            raw_meta = {}
    except Exception:
        raw_meta = {}
    return SmsOrder(
        provider=act.provider or "hero_sms",
        order_id=act.activation_id,
        canonical_app=canonical_app,
        service_key=act.service,
        country_code=act.country_code or str(act.country_id),
        country_name=act.country_name,
        phone_full=act.phone_full,
        dial_code=act.dial_code,
        phone_local=act.phone_local,
        cost_cny=act.cost_cny,
        billing_model="pay_on_sms",
        pool_type="disposable",
        created_at=act.created_at,
        expires_at=act.expires_at,
        operator_or_tier=act.operator,
        raw_meta=raw_meta,
    )


class _PerCodeLockPool:
    """有界按卡密细粒度锁：单卡严格串行防重买，不同卡密完全并行互不阻塞。"""

    def __init__(self, max_locks: int = 2048) -> None:
        self._guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}
        self._max_locks = max(64, int(max_locks))

    def get(self, code: str) -> threading.Lock:
        with self._guard:
            lock = self._locks.get(code)
            if lock is None:
                if len(self._locks) >= self._max_locks:
                    # 仅清理当前空闲的锁
                    for k in list(self._locks.keys()):
                        if not self._locks[k].locked():
                            self._locks.pop(k, None)
                            if len(self._locks) < self._max_locks // 2:
                                break
                lock = threading.Lock()
                self._locks[code] = lock
            return lock


class MultiSmsService:
    """多上游一次性短信验证码自助服务编排器。"""

    def __init__(
        self,
        *,
        router: MultiUpstreamRouter,
        radar: MarketRadar,
        store: SmsStore,
        plans: dict[str, PlanConfig],
        usd_to_cny: float = 6.70,
        now_fn: Callable[[], int] | None = None,
    ) -> None:
        self.router = router
        self.radar = radar
        self.store = store
        self.plans = dict(plans)
        self.usd_to_cny = max(1.0, float(usd_to_cny))
        self._now = now_fn or (lambda: int(time.time()))
        self._code_locks = _PerCodeLockPool()
        # 兼容管理页作废/备注路径持锁
        self._lock = threading.Lock()

    def _load(self, raw_code: str, *, action: str, client_ip: str = "") -> tuple[RedeemCodeRecord, PlanConfig]:
        code = normalize_code(raw_code)
        if not code:
            raise ServiceError("EMPTY_CODE", "请输入卡密", http_status=400)
        rec = self.store.get_code(code)
        if rec is None:
            logger.info("[拒绝] action=%s code=%s ip=%s reason=INVALID_CODE", action, code, client_ip or "-")
            raise ServiceError("INVALID_CODE", "卡密不存在，请核对是否输入完整", http_status=404)
        if rec.status == "voided":
            logger.info("[拒绝] action=%s code=%s ip=%s reason=CODE_VOIDED", action, code, client_ip or "-")
            raise ServiceError("CODE_VOIDED", "该卡密已作废", http_status=403)
        if rec.status == "expired":
            logger.info("[拒绝] action=%s code=%s ip=%s reason=CODE_EXPIRED", action, code, client_ip or "-")
            raise ServiceError("CODE_EXPIRED", "该卡密自首次领号起已超过 1 小时有效期，已自动失效", http_status=410)
        plan = self.plans.get(rec.plan_id)
        if plan is None:
            raise ServiceError("PLAN_NOT_CONFIGURED", "商品套餐未配置，请联系商家", http_status=500)
        return rec, plan

    def _view(
        self,
        rec: RedeemCodeRecord,
        plan: PlanConfig,
        *,
        act: ActivationRecord | None = None,
        message: str = "",
        now: int,
    ) -> SmsSessionView:
        country_name = act.country_name if (act and act.country_name) else (act.country_code if act else "")
        dial_code = act.dial_code if act else ""
        code_expires_in = (
            max(0, (rec.first_used_at + plan.default_ttl_sec) - now)
            if (plan.default_ttl_sec > 0 and rec.first_used_at > 0 and rec.status != "completed")
            else 0
        )

        if rec.status == "completed":
            return SmsSessionView(
                code=rec.code,
                plan_id=plan.plan_id,
                plan_name=plan.name,
                country_name=country_name,
                status="received",
                phone_full=act.phone_full if act else "",
                dial_code=dial_code,
                phone_local=act.phone_local if act else "",
                sms_code=rec.sms_code,
                sms_text=rec.sms_text,
                swap_count=rec.swap_count,
                max_swaps=rec.max_swaps,
                message=message or "验证码已收到并永久保存，刷新页面仍可凭此卡密查看。",
            )

        if rec.status == "active" and act is not None:
            cooldown_left = max(0, (act.created_at + CANCEL_COOLDOWN_SEC) - now)
            expires_in = max(0, act.expires_at - now)
            if code_expires_in > 0:
                expires_in = min(expires_in, code_expires_in)
            swaps_left = rec.max_swaps == 0 or rec.swap_count < rec.max_swaps
            return SmsSessionView(
                code=rec.code,
                plan_id=plan.plan_id,
                plan_name=plan.name,
                country_name=country_name,
                status="waiting",
                phone_full=act.phone_full,
                dial_code=dial_code,
                phone_local=act.phone_local or act.phone_full,
                swap_count=rec.swap_count,
                max_swaps=rec.max_swaps,
                cooldown_left_sec=cooldown_left,
                expires_in_sec=expires_in,
                code_expires_in_sec=code_expires_in,
                can_swap=cooldown_left == 0 and swaps_left,
                message=message or plan.anti_mistake_tip or f"号码已分配（{country_name} {dial_code}），请填写接收短信。",
            )

        return SmsSessionView(
            code=rec.code,
            plan_id=plan.plan_id,
            plan_name=plan.name,
            country_name=country_name,
            status="unused",
            swap_count=rec.swap_count,
            max_swaps=rec.max_swaps,
            code_expires_in_sec=code_expires_in,
            message=message or plan.anti_mistake_tip or "卡密有效，点击获取号码即可开始接收验证码。",
        )

    def _save_received(
        self,
        rec: RedeemCodeRecord,
        plan: PlanConfig,
        act: ActivationRecord,
        *,
        sms_code: str,
        sms_text: str,
        message: str,
        client_ip: str = "",
        now: int,
    ) -> SmsSessionView:
        done_rec, done_act = self.store.mark_received(
            rec.code,
            act.activation_id,
            sms_code=sms_code,
            sms_text=sms_text,
            now=now,
        )
        self.router.ledger.record_outcome(provider=done_act.provider, order_id=done_act.activation_id, status="received")
        prov = self.router.providers.get(done_act.provider)
        if prov is not None:
            try:
                prov.finish_order(_activation_to_sms_order(done_act, plan.canonical_app))
            except Exception:
                pass
        logger.info(
            "[成单] code=%s plan=%s provider=%s ip=%s act=%s country=%s phone=+%s swap=%d cost=¥%.2f sms_code=%s",
            rec.code,
            plan.plan_id,
            done_act.provider,
            client_ip or done_act.client_ip or "-",
            done_act.activation_id,
            done_act.country_name or done_act.country_code,
            done_act.phone_full,
            done_rec.swap_count,
            done_act.cost_cny,
            sms_code,
        )
        return self._view(done_rec, plan, act=done_act, message=message, now=now)

    def _sync_active(
        self,
        rec: RedeemCodeRecord,
        plan: PlanConfig,
        act: ActivationRecord,
        *,
        client_ip: str = "",
        now: int,
    ) -> tuple[str, RedeemCodeRecord, SmsSessionView | None]:
        prov = self.router.providers.get(act.provider)
        if prov is None:
            raise ServiceError("PROVIDER_UNAVAILABLE", "上游渠道未启用，请联系商家", http_status=503)
        try:
            res = prov.poll_code(_activation_to_sms_order(act, plan.canonical_app))
        except ProviderError as err:
            raise _provider_err_to_service_error(err) from err

        if res.state == "received":
            sms_text = res.messages[0] if res.messages else res.code
            view = self._save_received(
                rec,
                plan,
                act,
                sms_code=res.code,
                sms_text=sms_text,
                message="验证码已收到，请尽快使用！",
                client_ip=client_ip,
                now=now,
            )
            return "received", rec, view

        if res.state in ("cancelled", "expired"):
            released = self.store.mark_released(rec.code, act.activation_id, activation_status=res.state, now=now)
            self.router.ledger.record_outcome(provider=act.provider, order_id=act.activation_id, status=res.state)
            return "cancelled", released, None

        return "waiting", rec, None

    def _enforce_code_ttl(
        self,
        rec: RedeemCodeRecord,
        plan: PlanConfig,
        *,
        client_ip: str = "",
        now: int,
    ) -> SmsSessionView | None:
        if rec.status == "completed" or plan.default_ttl_sec <= 0 or rec.first_used_at <= 0:
            return None
        if now < rec.first_used_at + plan.default_ttl_sec:
            return None

        act_id = ""
        if rec.status == "active" and rec.active_activation_id:
            act = self.store.get_activation(rec.active_activation_id)
            if act is not None:
                act_id = act.activation_id
                prov = self.router.providers.get(act.provider)
                if prov is not None:
                    try:
                        order = _activation_to_sms_order(act, plan.canonical_app)
                        st = prov.poll_code(order)
                        if st.state == "received":
                            return self._save_received(
                                rec,
                                plan,
                                act,
                                sms_code=st.code,
                                sms_text=st.messages[0] if st.messages else st.code,
                                message="验证码已收到并已为您保留！",
                                client_ip=client_ip,
                                now=now,
                            )
                        if st.state == "waiting" and prov.capability.supports_cancel_refund:
                            prov.cancel_order(order)
                    except Exception:
                        pass

        self.store.mark_expired(rec.code, activation_id=act_id, now=now)
        mins = max(1, plan.default_ttl_sec // 60)
        raise ServiceError("CODE_EXPIRED", f"该卡密自首次领号起已超过 {mins} 分钟有效期，已自动失效", http_status=410)

    def _buy_next_number(
        self,
        rec: RedeemCodeRecord,
        plan: PlanConfig,
        *,
        client_ip: str,
        now: int,
        message_template: str,
        is_swap: bool = False,
    ) -> SmsSessionView:
        allowed_providers, max_price_cny = self.radar.get_effective_plan_rule(plan.plan_id)
        if not allowed_providers:
            raise ServiceError("NO_SOURCE_ENABLED", "该商品后台未勾选任何采购来源，请在管理页启用", http_status=503)

        # 仅排除本张卡密之前已试过的 (上游, 国家)，绝不影响其他买家的全局排序
        prev_acts = self.store.list_activations_for_code(rec.code)
        exclude_pairs = {(a.provider, (a.country_code or str(a.country_id)).lower()) for a in prev_acts}

        # 读取近期余额快照（超过 120 秒自动刷新），充值后自动启用购买
        bmap = self.radar.refresh_balances_if_stale(max_age_sec=120)
        try:
            order = self.router.acquire_best(
                plan.canonical_app,
                pool_type="disposable",
                max_price_cny=max_price_cny,
                country_filter=plan.country_filter,
                exclude_pairs=exclude_pairs,
                provider_ids=allowed_providers,
                card_code=rec.code,
                max_attempts=4,
                balances_map=bmap,
            )
        except ProviderError as err:
            # 容错：若因为本单排除过多导致无新线路，放宽一次仅排除上一个刚失败的 (上游, 国家)
            if is_swap and len(exclude_pairs) > 1 and prev_acts:
                last_a = prev_acts[-1]
                last_only = {(last_a.provider, (last_a.country_code or str(last_a.country_id)).lower())}
                try:
                    order = self.router.acquire_best(
                        plan.canonical_app,
                        pool_type="disposable",
                        max_price_cny=max_price_cny,
                        country_filter=plan.country_filter,
                        exclude_pairs=last_only,
                        provider_ids=allowed_providers,
                        card_code=rec.code,
                        max_attempts=3,
                        balances_map=bmap,
                    )
                except ProviderError as err2:
                    raise _provider_err_to_service_error(err2) from err2
            else:
                raise _provider_err_to_service_error(err) from err

        cid_int = int(order.country_code) if str(order.country_code).isdigit() else 0
        cost_usd = round(order.cost_cny / self.usd_to_cny, 4)
        new_rec, new_act = self.store.record_new_activation(
            rec.code,
            activation_id=order.order_id,
            service=order.service_key,
            country_id=cid_int,
            operator=order.operator_or_tier,
            phone_full=order.phone_full,
            dial_code=order.dial_code,
            phone_local=order.phone_local or order.phone_full,
            cost_usd=cost_usd,
            expires_at=order.expires_at or (now + ACTIVATION_WINDOW_SEC),
            client_ip=client_ip,
            provider=order.provider,
            country_code=order.country_code,
            country_name=order.country_name or order.country_code,
            cost_cny=order.cost_cny,
            raw_meta_json=json.dumps(order.raw_meta, ensure_ascii=False),
            now=now,
        )
        tag = f"[换号 {new_rec.swap_count}/{new_rec.max_swaps}]" if is_swap else "[领号]"
        logger.info(
            "%s code=%s plan=%s provider=%s ip=%s act=%s country=%s phone=+%s cost=¥%.2f",
            tag,
            rec.code,
            plan.plan_id,
            PROVIDER_DISPLAY_NAMES.get(order.provider, order.provider),
            client_ip or "-",
            new_act.activation_id,
            new_act.country_name,
            new_act.phone_full,
            new_act.cost_cny,
        )
        msg = message_template.format(country=new_act.country_name, dial=new_act.dial_code)
        return self._view(new_rec, plan, act=new_act, message=msg, now=now)

    def acquire(self, raw_code: str, *, client_ip: str = "") -> SmsSessionView:
        code_key = normalize_code(raw_code)
        with self._code_locks.get(code_key):
            now = self._now()
            rec, plan = self._load(raw_code, action="acquire", client_ip=client_ip)
            if rec.status == "completed":
                return self._view(rec, plan, act=self.store.get_activation(rec.active_activation_id), now=now)

            rescued = self._enforce_code_ttl(rec, plan, client_ip=client_ip, now=now)
            if rescued is not None:
                return rescued

            if rec.status == "active":
                act = self.store.get_activation(rec.active_activation_id)
                if act is not None:
                    if now - act.created_at < FRESH_ACQUIRE_GRACE_SEC:
                        return self._view(rec, plan, act=act, message="已恢复您当前正在等待短信的号码。", now=now)
                    state, updated_rec, ready_view = self._sync_active(rec, plan, act, client_ip=client_ip, now=now)
                    if ready_view is not None:
                        return ready_view
                    if state == "waiting":
                        return self._view(rec, plan, act=act, message="已恢复您当前正在等待短信的号码。", now=now)
                    rec = updated_rec

            return self._buy_next_number(
                rec,
                plan,
                client_ip=client_ip,
                now=now,
                message_template="号码已分配（{country} {dial}），请先在验证页选对国家再粘贴纯手机号。",
            )

    def poll(self, raw_code: str, *, client_ip: str = "") -> SmsSessionView:
        code_key = normalize_code(raw_code)
        with self._code_locks.get(code_key):
            now = self._now()
            rec, plan = self._load(raw_code, action="poll", client_ip=client_ip)
            if rec.status == "completed":
                return self._view(rec, plan, act=self.store.get_activation(rec.active_activation_id), now=now)

            rescued = self._enforce_code_ttl(rec, plan, client_ip=client_ip, now=now)
            if rescued is not None:
                return rescued

            if rec.status != "active":
                return self._view(rec, plan, now=now)

            act = self.store.get_activation(rec.active_activation_id)
            if act is None:
                return self._view(rec, plan, now=now)

            state, updated_rec, ready_view = self._sync_active(rec, plan, act, client_ip=client_ip, now=now)
            if ready_view is not None:
                return ready_view
            if state == "cancelled":
                return self._view(
                    updated_rec,
                    plan,
                    message="上一个号码已超时关闭并退回，点击「获取号码」即可重新分配。",
                    now=now,
                )
            return self._view(rec, plan, act=act, message="正在等待短信验证码，收到后将自动显示。", now=now)

    def swap(self, raw_code: str, *, client_ip: str = "") -> SmsSessionView:
        code_key = normalize_code(raw_code)
        with self._code_locks.get(code_key):
            now = self._now()
            rec, plan = self._load(raw_code, action="swap", client_ip=client_ip)
            if rec.status == "completed":
                return self._view(rec, plan, act=self.store.get_activation(rec.active_activation_id), message="该卡密已成功收到验证码，无需换号。", now=now)

            rescued = self._enforce_code_ttl(rec, plan, client_ip=client_ip, now=now)
            if rescued is not None:
                return rescued

            if rec.status == "unused":
                return self._buy_next_number(
                    rec,
                    plan,
                    client_ip=client_ip,
                    now=now,
                    message_template="已为您匹配新号码（{country} {dial}）。",
                )

            act = self.store.get_activation(rec.active_activation_id)
            if act is None:
                raise ServiceError("STATE_MISMATCH", "未找到当前活跃号码，请联系商家", http_status=500)

            if rec.max_swaps > 0 and rec.swap_count >= rec.max_swaps:
                raise ServiceError(
                    "SWAP_LIMIT_REACHED",
                    f"该卡密已达到免费换号次数上限（{rec.max_swaps} 次），可继续等待当前号码或联系商家",
                    http_status=400,
                )

            cooldown_left = max(0, (act.created_at + CANCEL_COOLDOWN_SEC) - now)
            if cooldown_left > 0:
                raise ServiceError(
                    "CANCEL_COOLDOWN",
                    f"号码刚分配，请等待 {cooldown_left} 秒后再免费换号",
                    http_status=409,
                    detail={"cooldown_left_sec": cooldown_left},
                )

            state, updated_rec, ready_view = self._sync_active(rec, plan, act, client_ip=client_ip, now=now)
            if ready_view is not None:
                return ready_view

            if state == "waiting":
                prov = self.router.providers.get(act.provider)
                cancelled_ok = False
                if prov is not None and prov.capability.supports_cancel_refund:
                    try:
                        cancelled_ok = prov.cancel_order(_activation_to_sms_order(act, plan.canonical_app))
                    except ProviderError as err:
                        raise _provider_err_to_service_error(err) from err

                if not cancelled_ok:
                    post_state, post_rec, post_view = self._sync_active(rec, plan, act, client_ip=client_ip, now=now)
                    if post_view is not None:
                        return post_view
                    if post_state != "cancelled":
                        raise ServiceError(
                            "CANCEL_RETRY_LATER",
                            "上游暂未放行退号，请等待几秒后重试",
                            http_status=409,
                            detail={"cooldown_left_sec": 5},
                        )
                    updated_rec = post_rec
                else:
                    updated_rec = self.store.mark_released(
                        rec.code,
                        act.activation_id,
                        activation_status="cancelled",
                        increment_swap=True,
                        now=now,
                    )
                    self.router.ledger.record_outcome(provider=act.provider, order_id=act.activation_id, status="cancelled")

            return self._buy_next_number(
                updated_rec,
                plan,
                client_ip=client_ip,
                now=now,
                message_template="已为您更换新号码（{country} {dial}），请留意更新验证页的国家区号。",
                is_swap=True,
            )
