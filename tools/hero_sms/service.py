"""接码核心业务编排层。

单一职责：胶合 HeroSmsClient、SmsStore 与 PlanConfig，维护四大核心不变量：
1. 单卡单飞（同卡密并发请求串行化，杜绝连点买重号）；
2. 价格封顶（严格按套餐 max_price 下单，Fail-Closed 防爆价）；
3. 先退后买（换号前必须收到上游确认取消退款，若瞬间来码则抢救交付）；
4. 瞬态隔离（上游网络/限流抖动返回 503，绝不误判为取消或重置卡密）。

不依赖 FastAPI 或命令行框架。
"""

from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any, Callable

from .client import HeroSmsClient, HeroSmsError
from .config import PlanConfig
from .store import ActivationRecord, RedeemCodeRecord, SmsStore, normalize_code

# Hero-SMS 官方硬性限制：买号后 120 秒内无法免费取消（返回 409 EARLY_CANCEL_DENIED）
CANCEL_COOLDOWN_SEC = 120
# Hero-SMS 标准单次接码窗口（20 分钟），仅在上游未返回 activationEndTime 时兜底使用
DEFAULT_ACTIVATION_TTL_SEC = 1200
# 单卡锁表有界阈值；去掉会导致长运行进程中按卡密累积的 Lock 对象持续增长
MAX_LOCK_ENTRIES = 4096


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
    """面向前端买家的纯净会话视图（隔离上游成本价与内部激活单 ID）。"""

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
    can_swap: bool = False
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _parse_iso_epoch(raw: str) -> int | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        return int(datetime.fromisoformat(text).timestamp())
    except ValueError:
        return None


def _translate_upstream_error(err: HeroSmsError) -> ServiceError:
    if err.transient:
        return ServiceError(
            "UPSTREAM_TEMPORARY_ERROR",
            "上游接码通道暂时繁忙，请稍后几秒重试（您的卡密和当前号码不受影响）",
            http_status=503,
        )
    if err.code == "NO_NUMBERS":
        return ServiceError(
            "NO_NUMBERS",
            "当前地区暂时缺号，请稍等片刻再试",
            http_status=503,
        )
    if err.code == "WRONG_MAX_PRICE":
        return ServiceError(
            "PRICE_ABOVE_LIMIT",
            "当前上游号码价格临时高于套餐保护上限，已暂停分配，请稍后再试",
            http_status=503,
        )
    if err.code in {"NO_BALANCE", "BAD_KEY", "NO_KEY", "ACCOUNT_INACTIVE", "BANNED"}:
        return ServiceError(
            "SERVICE_UNAVAILABLE",
            "接码通道暂时不可用，请联系商家处理",
            http_status=503,
        )
    return ServiceError(
        err.code or "UPSTREAM_ERROR",
        f"上游通道返回异常（{err.code}），请稍后重试",
        http_status=502,
    )


class HeroSmsService:
    """一次性短信验证码自助服务编排器。"""

    def __init__(
        self,
        *,
        client: HeroSmsClient,
        store: SmsStore,
        plans: dict[str, PlanConfig],
        now_fn: Callable[[], int] | None = None,
    ) -> None:
        self.client = client
        self.store = store
        self.plans = dict(plans)
        self._now_fn = now_fn or (lambda: int(time.time()))
        self._locks_guard = threading.Lock()
        self._code_locks: dict[str, threading.Lock] = {}

    def _get_code_lock(self, code: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._code_locks.get(code)
            if lock is None:
                if len(self._code_locks) >= MAX_LOCK_ENTRIES:
                    # 仅回收当前未持锁的条目，保证并发安全性且内存有界
                    idle_keys = [k for k, lk in self._code_locks.items() if not lk.locked()]
                    for k in idle_keys[: MAX_LOCK_ENTRIES // 2]:
                        self._code_locks.pop(k, None)
                lock = threading.Lock()
                self._code_locks[code] = lock
            return lock

    def _load_valid_code_and_plan(self, raw_code: str) -> tuple[RedeemCodeRecord, PlanConfig]:
        code = normalize_code(raw_code)
        if not code:
            raise ServiceError("EMPTY_CODE", "请输入卡密", http_status=400)
        rec = self.store.get_code(code)
        if rec is None:
            raise ServiceError("INVALID_CODE", "卡密不存在，请核对是否输入完整", http_status=404)
        if rec.status == "voided":
            raise ServiceError("CODE_VOIDED", "该卡密已作废", http_status=403)
        plan = self.plans.get(rec.plan_id)
        if plan is None:
            raise ServiceError(
                "PLAN_NOT_CONFIGURED",
                f"该卡密对应套餐（{rec.plan_id}）未启用，请联系商家",
                http_status=500,
            )
        if plan.max_price <= 0:
            raise ServiceError(
                "INVALID_PLAN_LIMIT",
                "套餐缺少安全价格上限配置，已拒绝下单",
                http_status=500,
            )
        return rec, plan

    def _build_view(
        self,
        rec: RedeemCodeRecord,
        plan: PlanConfig,
        *,
        activation: ActivationRecord | None = None,
        message: str = "",
        now: int | None = None,
    ) -> SmsSessionView:
        ts = self._now_fn() if now is None else now
        if rec.status == "completed":
            return SmsSessionView(
                code=rec.code,
                plan_id=plan.plan_id,
                plan_name=plan.name,
                country_name=plan.country_name,
                status="received",
                phone_full=activation.phone_full if activation else "",
                dial_code=activation.dial_code if activation else plan.dial_code,
                phone_local=activation.phone_local if activation else "",
                sms_code=rec.sms_code,
                sms_text=rec.sms_text,
                swap_count=rec.swap_count,
                max_swaps=rec.max_swaps,
                message=message or "验证码已收到并永久保存，刷新页面仍可凭此卡密查看。",
            )

        if rec.status == "active" and activation is not None:
            cooldown_left = max(0, (activation.created_at + CANCEL_COOLDOWN_SEC) - ts)
            expires_in = max(0, activation.expires_at - ts)
            swaps_available = rec.max_swaps == 0 or rec.swap_count < rec.max_swaps
            return SmsSessionView(
                code=rec.code,
                plan_id=plan.plan_id,
                plan_name=plan.name,
                country_name=plan.country_name,
                status="waiting",
                phone_full=activation.phone_full,
                dial_code=activation.dial_code or plan.dial_code,
                phone_local=activation.phone_local or activation.phone_full,
                swap_count=rec.swap_count,
                max_swaps=rec.max_swaps,
                cooldown_left_sec=cooldown_left,
                expires_in_sec=expires_in,
                can_swap=cooldown_left == 0 and swaps_available,
                message=message or "号码已分配，请前往目标页面填号触发短信，系统将自动轮询验证码。",
            )

        return SmsSessionView(
            code=rec.code,
            plan_id=plan.plan_id,
            plan_name=plan.name,
            country_name=plan.country_name,
            status="unused",
            dial_code=plan.dial_code,
            swap_count=rec.swap_count,
            max_swaps=rec.max_swaps,
            message=message or "卡密有效，点击获取号码即可开始接码。",
        )

    def _finalize_received(
        self,
        rec: RedeemCodeRecord,
        plan: PlanConfig,
        activation: ActivationRecord,
        *,
        sms_code: str,
        sms_text: str,
        message: str,
        now: int,
    ) -> SmsSessionView:
        saved_rec, saved_act = self.store.mark_received(
            rec.code,
            activation.activation_id,
            sms_code=sms_code,
            sms_text=sms_text,
            now=now,
        )
        # 通知上游完成激活单属尽力而为；即便网络抖动也不能妨碍把已到手的验证码展示给买家
        try:
            self.client.complete_activation(activation.activation_id)
        except HeroSmsError:
            pass
        return self._build_view(saved_rec, plan, activation=saved_act, message=message, now=now)

    def _purchase_fresh_number(
        self,
        rec: RedeemCodeRecord,
        plan: PlanConfig,
        *,
        client_ip: str,
        now: int,
        message: str,
    ) -> SmsSessionView:
        try:
            upstream = self.client.request_number(
                plan.service,
                plan.country_id,
                operator=plan.operator,
                max_price=plan.max_price,
                fixed_price=plan.fixed_price,
            )
        except HeroSmsError as err:
            raise _translate_upstream_error(err) from err

        parsed_end = _parse_iso_epoch(upstream.activation_end_time)
        expires_at = parsed_end if (parsed_end is not None and parsed_end > now) else (now + DEFAULT_ACTIVATION_TTL_SEC)
        dial_code = upstream.dial_code or plan.dial_code
        phone_local = upstream.phone_local or upstream.phone_full

        new_rec, new_act = self.store.record_new_activation(
            rec.code,
            activation_id=upstream.activation_id,
            service=upstream.service,
            country_id=upstream.country_id,
            operator=upstream.operator,
            phone_full=upstream.phone_full,
            dial_code=dial_code,
            phone_local=phone_local,
            cost_usd=upstream.cost_usd,
            expires_at=expires_at,
            client_ip=client_ip,
            now=now,
        )
        return self._build_view(new_rec, plan, activation=new_act, message=message, now=now)

    def _safe_cancel_active(
        self,
        rec: RedeemCodeRecord,
        plan: PlanConfig,
        activation: ActivationRecord,
        *,
        increment_swap: bool,
        release_status: str,
        now: int,
    ) -> tuple[RedeemCodeRecord | None, SmsSessionView | None]:
        """先向 Hero-SMS 确认取消/退款，若瞬间来码则抢救返回视图。

        返回 (released_record, rescued_view) 二选一；取消被拒或瞬态故障直接抛 ServiceError。
        """
        try:
            cancel_res = self.client.cancel_activation(activation.activation_id)
        except HeroSmsError as err:
            raise _translate_upstream_error(err) from err

        if cancel_res.state == "otp_received":
            rescued = self._finalize_received(
                rec,
                plan,
                activation,
                sms_code=cancel_res.code,
                sms_text=cancel_res.text,
                message="取消前刚好收到验证码，已自动为您保留！",
                now=now,
            )
            return None, rescued

        if cancel_res.state == "early_denied":
            cooldown_left = max(1, (activation.created_at + CANCEL_COOLDOWN_SEC) - now)
            wait_sec = min(cancel_res.wait_seconds, cooldown_left) if cooldown_left > 0 else cancel_res.wait_seconds
            raise ServiceError(
                "CANCEL_COOLDOWN",
                f"号码刚分配未满 2 分钟，请等待 {wait_sec} 秒后再操作",
                http_status=409,
                detail={"cooldown_left_sec": wait_sec},
            )

        if cancel_res.state == "not_active":
            # 严禁猜测终态：必须向 get_status 复核是“已来码”还是“已取消/超时”
            try:
                status_res = self.client.get_status(activation.activation_id)
            except HeroSmsError as err:
                raise _translate_upstream_error(err) from err

            if status_res.state == "received":
                rescued = self._finalize_received(
                    rec,
                    plan,
                    activation,
                    sms_code=status_res.code,
                    sms_text=status_res.text,
                    message="该号码已收到验证码，已为您自动取回！",
                    now=now,
                )
                return None, rescued

            if status_res.state != "cancelled":
                raise ServiceError(
                    "CANCEL_STATE_UNCERTAIN",
                    "当前号码状态未确认结束，请先刷新状态后再试",
                    http_status=409,
                )

        # state == "cancelled" 或 not_active 复核确认为 cancelled
        released = self.store.mark_released(
            rec.code,
            activation.activation_id,
            activation_status=release_status,
            increment_swap=increment_swap,
            now=now,
        )
        return released, None

    def acquire(self, raw_code: str, *, client_ip: str = "") -> SmsSessionView:
        """凭卡密获取号码（幂等：已完成直接回显短信，活跃中直接返回当前号码）。"""
        code = normalize_code(raw_code)
        if not code:
            raise ServiceError("EMPTY_CODE", "请输入卡密", http_status=400)

        with self._get_code_lock(code):
            now = self._now_fn()
            rec, plan = self._load_valid_code_and_plan(code)

            if rec.status == "completed":
                act = self.store.get_activation(rec.active_activation_id)
                return self._build_view(rec, plan, activation=act, now=now)

            if rec.status == "active":
                act = self.store.get_activation(rec.active_activation_id)
                if act is not None and now < act.expires_at:
                    return self._build_view(
                        rec,
                        plan,
                        activation=act,
                        message="已恢复您当前正在等待短信的号码。",
                        now=now,
                    )
                if act is not None:
                    # 本地记录已超过有效期：先核查是否压哨来码，确认终止后再申请新号
                    released, rescued = self._safe_cancel_active(
                        rec,
                        plan,
                        act,
                        increment_swap=False,
                        release_status="expired",
                        now=now,
                    )
                    if rescued is not None:
                        return rescued
                    rec = released  # type: ignore[assignment]

            return self._purchase_fresh_number(
                rec,
                plan,
                client_ip=client_ip,
                now=now,
                message="号码已分配，请前往目标页面填写本地号码触发短信。",
            )

    def poll(self, raw_code: str) -> SmsSessionView:
        """轮询卡密对应的短信验证码。"""
        code = normalize_code(raw_code)
        if not code:
            raise ServiceError("EMPTY_CODE", "请输入卡密", http_status=400)

        with self._get_code_lock(code):
            now = self._now_fn()
            rec, plan = self._load_valid_code_and_plan(code)

            if rec.status == "completed":
                act = self.store.get_activation(rec.active_activation_id)
                return self._build_view(rec, plan, activation=act, now=now)

            if rec.status != "active":
                return self._build_view(rec, plan, now=now)

            act = self.store.get_activation(rec.active_activation_id)
            if act is None:
                return self._build_view(rec, plan, now=now)

            try:
                status_res = self.client.get_status(act.activation_id)
            except HeroSmsError as err:
                raise _translate_upstream_error(err) from err

            if status_res.state == "received":
                return self._finalize_received(
                    rec,
                    plan,
                    act,
                    sms_code=status_res.code,
                    sms_text=status_res.text,
                    message="验证码已收到，请尽快使用！",
                    now=now,
                )

            if status_res.state == "cancelled":
                released = self.store.mark_released(
                    rec.code,
                    act.activation_id,
                    activation_status="expired" if now >= act.expires_at else "cancelled",
                    increment_swap=False,
                    now=now,
                )
                return self._build_view(
                    released,
                    plan,
                    message="上一个号码已超时关闭并退回，您可以直接重新获取新号码。",
                    now=now,
                )

            return self._build_view(
                rec,
                plan,
                activation=act,
                message="正在等待短信到达，请保持页面开启（每 5 秒自动刷新）。",
                now=now,
            )

    def swap(self, raw_code: str, *, client_ip: str = "") -> SmsSessionView:
        """免费换号：严格满 120 秒、先确认取消退款（防重复扣费/抢救压哨来码），再分配新号。"""
        code = normalize_code(raw_code)
        if not code:
            raise ServiceError("EMPTY_CODE", "请输入卡密", http_status=400)

        with self._get_code_lock(code):
            now = self._now_fn()
            rec, plan = self._load_valid_code_and_plan(code)

            if rec.status == "completed":
                act = self.store.get_activation(rec.active_activation_id)
                return self._build_view(
                    rec,
                    plan,
                    activation=act,
                    message="该卡密已成功收到验证码，无需换号。",
                    now=now,
                )

            if rec.status == "unused":
                return self._purchase_fresh_number(
                    rec,
                    plan,
                    client_ip=client_ip,
                    now=now,
                    message="已为您分配新号码。",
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

            released, rescued = self._safe_cancel_active(
                rec,
                plan,
                act,
                increment_swap=True,
                release_status="cancelled",
                now=now,
            )
            if rescued is not None:
                return rescued

            assert released is not None
            return self._purchase_fresh_number(
                released,
                plan,
                client_ip=client_ip,
                now=now,
                message="旧号码已免费取消，已为您分配全新号码！",
            )

    def release(self, raw_code: str) -> SmsSessionView:
        """取消当前号码并保留卡密（满 120 秒后可取消退款，卡密恢复 unused 供稍后使用）。"""
        code = normalize_code(raw_code)
        if not code:
            raise ServiceError("EMPTY_CODE", "请输入卡密", http_status=400)

        with self._get_code_lock(code):
            now = self._now_fn()
            rec, plan = self._load_valid_code_and_plan(code)

            if rec.status == "completed":
                act = self.store.get_activation(rec.active_activation_id)
                return self._build_view(
                    rec,
                    plan,
                    activation=act,
                    message="该卡密已收到验证码，无法取消。",
                    now=now,
                )

            if rec.status != "active":
                return self._build_view(rec, plan, now=now)

            act = self.store.get_activation(rec.active_activation_id)
            if act is None:
                return self._build_view(rec, plan, now=now)

            cooldown_left = max(0, (act.created_at + CANCEL_COOLDOWN_SEC) - now)
            if cooldown_left > 0:
                raise ServiceError(
                    "CANCEL_COOLDOWN",
                    f"号码刚分配，请等待 {cooldown_left} 秒后再取消",
                    http_status=409,
                    detail={"cooldown_left_sec": cooldown_left},
                )

            released, rescued = self._safe_cancel_active(
                rec,
                plan,
                act,
                increment_swap=False,
                release_status="cancelled",
                now=now,
            )
            if rescued is not None:
                return rescued

            assert released is not None
            return self._build_view(
                released,
                plan,
                message="当前号码已取消，卡密已保留，您可以随时再次点击获取号码。",
                now=now,
            )
