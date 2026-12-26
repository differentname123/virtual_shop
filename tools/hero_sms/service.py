"""接码核心业务编排层（极简可靠版）。

单一职责：只做 3 件事——领号（acquire）、查码（poll）、换号（swap）。
用最简单、最朴素的机制守住所有安全边界：
1. 冷却期直接设 125 秒（官方 120 秒 + 5 秒安全缓冲），自然避开踩点时钟偏差；
2. 凡涉及状态裁决（是否已来码、是否已到期关闭、取消被拒怎么办），统一以 get_status 一次查询为唯一真源；
3. 全局串行锁保证单卡绝不并发买重号，无任何复杂锁表回收逻辑；
4. 缺号/超封顶价自动顺延下一条线路；换号自动切到下一条独立国家线路。
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable

from .client import Activation, HeroSmsClient, HeroSmsError
from .config import PlanConfig, RouteConfig
from .store import ActivationRecord, RedeemCodeRecord, SmsStore, normalize_code

logger = logging.getLogger("hero_sms.service")

# Hero-SMS 官方限制 120 秒内不可退号，额外仅留 2 秒微小缓冲（与官方 2 分钟体验基本一致且避开时钟差）
CANCEL_COOLDOWN_SEC = 122
# Hero-SMS 标准 20 分钟接码窗口（仅用于前端倒计时展示，实际终态以上游 get_status 为准）
ACTIVATION_WINDOW_SEC = 1200
# 刚领号 5 秒内重复点击领号直接回显当前号，省去无意义的二次上游查询
FRESH_ACQUIRE_GRACE_SEC = 5
# 仅对“当前线路暂时无货/超价/不可用”顺延下一条线路；余额不足或限流立刻停止
_FALLBACK_ERRORS = frozenset({"NO_NUMBERS", "WRONG_MAX_PRICE", "SERVICE_NOT_AVAILABLE"})


class ServiceError(Exception):
    """面向调用边界的结构化业务异常。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int = 400,
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.detail = detail or {}


@dataclass(frozen=True)
class SmsSessionView:
    """面向前端买家的纯净会话视图（不暴露上游成本价与内部单号）。"""

    code: str
    plan_id: str
    plan_name: str
    country_name: str
    status: str  # unused | waiting | received
    phone_full: str = ""
    dial_code: str = ""
    phone_local: str = ""
    sms_code: str = ""
    sms_text: str = ""
    swap_count: int = 0
    max_swaps: int = 0
    cooldown_left_sec: int = 0
    expires_in_sec: int = 0
    code_expires_in_sec: int = 0
    can_swap: bool = False
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _to_service_error(err: HeroSmsError) -> ServiceError:
    if err.transient:
        return ServiceError(
            "UPSTREAM_TEMPORARY_ERROR",
            "上游接码通道暂时繁忙，请稍等几秒重试（您的卡密和当前号码不受影响）",
            http_status=503,
        )
    if err.code == "NO_NUMBERS":
        return ServiceError("NO_NUMBERS", "当前暂时缺号，请稍等片刻再试", http_status=503)
    if err.code == "WRONG_MAX_PRICE":
        return ServiceError("PRICE_ABOVE_LIMIT", "当前暂时无可用号码，请稍后再试", http_status=503)
    if err.code in {"NO_BALANCE", "BAD_KEY", "NO_KEY", "ACCOUNT_INACTIVE", "BANNED"}:
        return ServiceError("SERVICE_UNAVAILABLE", "接码通道暂时不可用，请联系商家处理", http_status=503)
    return ServiceError(err.code or "UPSTREAM_ERROR", f"上游通道返回异常（{err.code}），请稍后重试", http_status=502)


def _route_order(routes: list[RouteConfig], *, after_country_id: int | None = None) -> list[RouteConfig]:
    if after_country_id is None or len(routes) <= 1:
        return list(routes)
    for idx, route in enumerate(routes):
        if route.country_id == after_country_id:
            start = (idx + 1) % len(routes)
            return list(routes[start:]) + list(routes[:start])
    return list(routes)


class HeroSmsService:
    """一次性短信验证码自助服务编排器。"""

    def __init__(
        self,
        *,
        client: HeroSmsClient,
        store: SmsStore,
        plans: dict[str, PlanConfig],
        route_provider: Callable[[PlanConfig], list[RouteConfig]] | None = None,
        country_name_lookup: Callable[[int], str] | None = None,
        now_fn: Callable[[], int] | None = None,
    ) -> None:
        self.client = client
        self.store = store
        self.plans = dict(plans)
        self._route_provider = route_provider
        self._country_name_lookup = country_name_lookup
        self._now = now_fn or (lambda: int(time.time()))
        self._lock = threading.Lock()

    def _current_routes(self, plan: PlanConfig) -> list[RouteConfig]:
        if self._route_provider is not None:
            dynamic = self._route_provider(plan)
            if dynamic:
                return list(dynamic)
        return list(plan.routes)

    def _load(
        self,
        raw_code: str,
        *,
        action: str = "unknown",
        client_ip: str = "",
    ) -> tuple[RedeemCodeRecord, PlanConfig]:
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
        if plan is None or not plan.routes or any(r.max_price <= 0 for r in plan.routes):
            raise ServiceError("PLAN_NOT_CONFIGURED", "服务线路未正确配置，请联系商家", http_status=500)
        return rec, plan

    def _country_label(self, plan: PlanConfig, act: ActivationRecord | None) -> tuple[str, str]:
        if act is None:
            return "", ""
        for route in self._current_routes(plan):
            if route.country_id == act.country_id:
                return route.country_name, act.dial_code or route.dial_code
        preset = plan.find_route(act.country_id)
        if preset is not None:
            return preset.country_name, act.dial_code or preset.dial_code
        if self._country_name_lookup is not None:
            looked_up = self._country_name_lookup(act.country_id)
            if looked_up:
                return looked_up, act.dial_code
        return f"国家 #{act.country_id}", act.dial_code

    def _enforce_code_ttl(
        self,
        rec: RedeemCodeRecord,
        plan: PlanConfig,
        *,
        client_ip: str = "",
        now: int,
    ) -> SmsSessionView | None:
        """校验卡密自首次使用起是否已满有效期（默认 1 小时）。

        若未超时返回 None；若已超时且仍有活跃号码，先查一次上游防止漏交压哨短信，
        确认未收码后尽力退号并将卡密永久标为 expired 后抛出 410 CODE_EXPIRED。
        """
        if rec.status == "completed" or plan.default_ttl_sec <= 0 or rec.first_used_at <= 0:
            return None
        if now < rec.first_used_at + plan.default_ttl_sec:
            return None

        act_id = ""
        act_phone = ""
        if rec.status == "active" and rec.active_activation_id:
            act = self.store.get_activation(rec.active_activation_id)
            if act is not None:
                act_id = act.activation_id
                act_phone = act.phone_full
                try:
                    st = self.client.get_status(act.activation_id)
                    if st.state == "received":
                        return self._save_received(
                            rec,
                            plan,
                            act,
                            sms_code=st.code,
                            sms_text=st.text,
                            message="验证码已收到并已为您保留！",
                            client_ip=client_ip,
                            now=now,
                        )
                    if st.state == "waiting":
                        self.client.cancel_activation(act.activation_id)
                except HeroSmsError:
                    pass

        self.store.mark_expired(rec.code, activation_id=act_id, now=now)
        mins = max(1, plan.default_ttl_sec // 60)
        logger.info(
            "[失效] code=%s ip=%s act=%s phone=%s reason=TTL_%dm",
            rec.code,
            client_ip or "-",
            act_id or "-",
            f"+{act_phone}" if act_phone else "-",
            mins,
        )
        raise ServiceError(
            "CODE_EXPIRED",
            f"该卡密自首次领号起已超过 {mins} 分钟有效期，已自动失效",
            http_status=410,
        )

    def _view(
        self,
        rec: RedeemCodeRecord,
        plan: PlanConfig,
        *,
        act: ActivationRecord | None = None,
        message: str = "",
        now: int,
    ) -> SmsSessionView:
        country_name, dial_code = self._country_label(plan, act)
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
                message=message or f"号码已分配（{country_name} {dial_code}），请填写接收短信。",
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
            message=message or "卡密有效，点击获取号码即可开始接收验证码。",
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
        try:
            self.client.complete_activation(act.activation_id)
        except HeroSmsError:
            pass
        country_name, _ = self._country_label(plan, done_act)
        sms_preview = " ".join(sms_text.split())
        logger.info(
            "[成单] code=%s ip=%s act=%s country=%s phone=+%s swap=%d cost=$%.4f sms_code=%s sms_text=%r",
            rec.code,
            client_ip or done_act.client_ip or "-",
            done_act.activation_id,
            country_name,
            done_act.phone_full,
            done_rec.swap_count,
            done_act.cost_usd,
            sms_code,
            sms_preview,
        )
        return self._view(done_rec, plan, act=done_act, message=message, now=now)

    def _buy_next_number(
        self,
        rec: RedeemCodeRecord,
        plan: PlanConfig,
        *,
        client_ip: str,
        now: int,
        message_template: str,
        after_country_id: int | None = None,
    ) -> SmsSessionView:
        last_err: HeroSmsError | None = None
        chosen: RouteConfig | None = None
        upstream: Activation | None = None

        for route in _route_order(self._current_routes(plan), after_country_id=after_country_id):
            try:
                upstream = self.client.request_number(
                    plan.service,
                    route.country_id,
                    operator=route.operator,
                    max_price=route.max_price,
                    fixed_price=route.fixed_price,
                )
                chosen = route
                break
            except HeroSmsError as err:
                if err.code in _FALLBACK_ERRORS:
                    last_err = err
                    continue
                logger.warning("[异常] action=buy code=%s ip=%s err=%s", rec.code, client_ip or "-", err.code)
                raise _to_service_error(err) from err

        if upstream is None or chosen is None:
            assert last_err is not None
            logger.warning("[异常] action=buy_all_failed code=%s ip=%s err=%s", rec.code, client_ip or "-", last_err.code)
            raise _to_service_error(last_err) from last_err

        dial_code = upstream.dial_code or chosen.dial_code
        new_rec, new_act = self.store.record_new_activation(
            rec.code,
            activation_id=upstream.activation_id,
            service=upstream.service,
            country_id=upstream.country_id,
            operator=upstream.operator,
            phone_full=upstream.phone_full,
            dial_code=dial_code,
            phone_local=upstream.phone_local or upstream.phone_full,
            cost_usd=upstream.cost_usd,
            expires_at=now + ACTIVATION_WINDOW_SEC,
            client_ip=client_ip,
            now=now,
        )
        tag = f"[换号 {new_rec.swap_count}/{new_rec.max_swaps}]" if after_country_id is not None else "[领号]"
        logger.info(
            "%s code=%s ip=%s act=%s country=%s phone=+%s cost=$%.4f",
            tag,
            rec.code,
            client_ip or "-",
            new_act.activation_id,
            chosen.country_name,
            new_act.phone_full,
            upstream.cost_usd,
        )
        msg = message_template.format(country=chosen.country_name, dial=dial_code)
        return self._view(new_rec, plan, act=new_act, message=msg, now=now)

    def _sync_active(
        self,
        rec: RedeemCodeRecord,
        plan: PlanConfig,
        act: ActivationRecord,
        *,
        client_ip: str = "",
        now: int,
    ) -> tuple[str, RedeemCodeRecord, SmsSessionView | None]:
        """向唯一真源 get_status 同步活跃号码状态，返回 (state, updated_rec, ready_view)。"""
        try:
            st = self.client.get_status(act.activation_id)
        except HeroSmsError as err:
            logger.warning(
                "[异常] action=status code=%s ip=%s act=%s err=%s",
                rec.code,
                client_ip or act.client_ip or "-",
                act.activation_id,
                err.code,
            )
            raise _to_service_error(err) from err

        if st.state == "received":
            view = self._save_received(
                rec,
                plan,
                act,
                sms_code=st.code,
                sms_text=st.text,
                message="验证码已收到，请尽快使用！",
                client_ip=client_ip,
                now=now,
            )
            return "received", rec, view

        if st.state == "cancelled":
            released = self.store.mark_released(rec.code, act.activation_id, activation_status="cancelled", now=now)
            logger.info(
                "[超时释号] code=%s ip=%s act=%s phone=+%s",
                rec.code,
                client_ip or act.client_ip or "-",
                act.activation_id,
                act.phone_full,
            )
            return "cancelled", released, None

        return "waiting", rec, None

    def acquire(self, raw_code: str, *, client_ip: str = "") -> SmsSessionView:
        """凭卡密领号（幂等：已完成回显短信，活跃中先同步状态，已过期退号则自动重买）。"""
        with self._lock:
            now = self._now()
            rec, plan = self._load(raw_code, action="acquire", client_ip=client_ip)

            if rec.status == "completed":
                logger.info("[回显成单] code=%s ip=%s sms_code=%s", rec.code, client_ip or "-", rec.sms_code)
                return self._view(rec, plan, act=self.store.get_activation(rec.active_activation_id), now=now)

            rescued = self._enforce_code_ttl(rec, plan, client_ip=client_ip, now=now)
            if rescued is not None:
                return rescued

            if rec.status == "active":
                act = self.store.get_activation(rec.active_activation_id)
                if act is not None:
                    if now - act.created_at < FRESH_ACQUIRE_GRACE_SEC:
                        logger.info(
                            "[恢复号码] code=%s ip=%s act=%s phone=+%s",
                            rec.code,
                            client_ip or "-",
                            act.activation_id,
                            act.phone_full,
                        )
                        return self._view(rec, plan, act=act, message="已恢复您当前正在等待短信的号码。", now=now)
                    state, updated_rec, ready_view = self._sync_active(rec, plan, act, client_ip=client_ip, now=now)
                    if ready_view is not None:
                        return ready_view
                    if state == "waiting":
                        logger.info(
                            "[恢复号码] code=%s ip=%s act=%s phone=+%s",
                            rec.code,
                            client_ip or "-",
                            act.activation_id,
                            act.phone_full,
                        )
                        return self._view(rec, plan, act=act, message="已恢复您当前正在等待短信的号码。", now=now)
                    rec = updated_rec  # 上游已超时退号，直接顺手给买家领新号

            return self._buy_next_number(
                rec,
                plan,
                client_ip=client_ip,
                now=now,
                message_template="号码已分配（{country} {dial}），请先在验证页选择对应国家再粘贴纯手机号。",
            )

    def poll(self, raw_code: str, *, client_ip: str = "") -> SmsSessionView:
        """轮询短信状态。"""
        with self._lock:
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
            return self._view(
                rec,
                plan,
                act=act,
                message="正在等待短信验证码，收到后将自动显示。",
                now=now,
            )

    def swap(self, raw_code: str, *, client_ip: str = "") -> SmsSessionView:
        """免费换号：满 122 秒 -> 查码 -> 确认退款 -> 自动切下一条国家线路买新号。"""
        with self._lock:
            now = self._now()
            rec, plan = self._load(raw_code, action="swap", client_ip=client_ip)

            if rec.status == "completed":
                return self._view(
                    rec,
                    plan,
                    act=self.store.get_activation(rec.active_activation_id),
                    message="该卡密已成功收到验证码，无需换号。",
                    now=now,
                )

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
                logger.info(
                    "[换号拦截] code=%s ip=%s act=%s reason=SWAP_LIMIT_REACHED(%d/%d)",
                    rec.code,
                    client_ip or "-",
                    act.activation_id,
                    rec.swap_count,
                    rec.max_swaps,
                )
                raise ServiceError(
                    "SWAP_LIMIT_REACHED",
                    f"该卡密已达到免费换号次数上限（{rec.max_swaps} 次），可继续等待当前号码或联系商家",
                    http_status=400,
                )

            cooldown_left = max(0, (act.created_at + CANCEL_COOLDOWN_SEC) - now)
            if cooldown_left > 0:
                logger.info(
                    "[换号拦截] code=%s ip=%s act=%s reason=CANCEL_COOLDOWN(%ds)",
                    rec.code,
                    client_ip or "-",
                    act.activation_id,
                    cooldown_left,
                )
                raise ServiceError(
                    "CANCEL_COOLDOWN",
                    f"号码刚分配，请等待 {cooldown_left} 秒后再免费换号",
                    http_status=409,
                    detail={"cooldown_left_sec": cooldown_left},
                )

            # 第 1 步：退号前先同步一次，已来码直接交付，已自动退号直接买新号
            state, updated_rec, ready_view = self._sync_active(rec, plan, act, client_ip=client_ip, now=now)
            if ready_view is not None:
                return ready_view

            prev_country = act.country_id
            if state == "waiting":
                # 第 2 步：向上游发取消退款
                try:
                    cancelled_ok = self.client.cancel_activation(act.activation_id)
                except HeroSmsError as err:
                    logger.warning(
                        "[异常] action=cancel code=%s ip=%s act=%s err=%s",
                        rec.code,
                        client_ip or "-",
                        act.activation_id,
                        err.code,
                    )
                    raise _to_service_error(err) from err

                if not cancelled_ok:
                    # 取消未获明确放行时，统一再查一次权威状态：刚来码就抢救交付，仍在等就保留不动
                    post_state, post_rec, post_view = self._sync_active(rec, plan, act, client_ip=client_ip, now=now)
                    if post_view is not None:
                        return post_view
                    if post_state != "cancelled":
                        logger.info(
                            "[换号拦截] code=%s ip=%s act=%s reason=CANCEL_RETRY_LATER",
                            rec.code,
                            client_ip or "-",
                            act.activation_id,
                        )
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
                    logger.info(
                        "[退号] code=%s ip=%s act=%s phone=+%s swap=%d/%d",
                        rec.code,
                        client_ip or "-",
                        act.activation_id,
                        act.phone_full,
                        updated_rec.swap_count,
                        updated_rec.max_swaps,
                    )

            return self._buy_next_number(
                updated_rec,
                plan,
                client_ip=client_ip,
                now=now,
                after_country_id=prev_country,
                message_template="已为您更换新号码（{country} {dial}），请留意更新验证页的国家区号。",
            )
