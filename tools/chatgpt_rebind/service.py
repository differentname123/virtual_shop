# -*- coding: utf-8 -*-
"""换绑任务生命周期编排服务（单一职责）。

只负责：
1. 严格校验表单输入（2FA 强制要求长期固定密钥、硬拒 6 位临时动态码）并原子锁定/留档卡密；
2. 并发去重（同原账号互斥）、防猜码限频、有界线程池调度可插拔执行器；
3. 桥接前端中途补填 2FA 密钥（实时落库）与新邮箱验证码回填、及时响应取消指令；
4. 任务结束后原子结算卡密（仅成功核销；我方网络/风控故障不扣客户重试次数）+ 写统计。

不碰具体浏览器 DOM，也不碰 FastAPI HTTP 细节。
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import inspect
import logging
import re
import threading
import time
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, urlparse
import uuid

from tools.google_login.totp import extract_direct_totp_code, normalize_totp_secret

from .browser_flow import execute_rebind, get_account_profile_dir
from .config import RebindConfig
from .models import (
    ERR_ACCOUNT_BUSY,
    ERR_CANCELLED,
    ERR_INVALID_INPUT,
    ERR_INVALID_KEY,
    ERR_QUEUE_FULL,
    ERR_RATE_LIMITED,
    INFRA_ERROR_CODES,
    RebindPayload,
    RebindResult,
    RebindServiceError,
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_VERIFYING_2FA,
    STATUS_VERIFYING_EMAIL_CODE,
    STATUS_WAITING_2FA,
    STATUS_WAITING_EMAIL_CODE,
    TERMINAL_STATUSES,
    TaskView,
    extract_email_domain,
    mask_email,
)
from .store import RebindStore, normalize_key

logger = logging.getLogger("chatgpt_rebind.service")

_EMAIL_RE = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")
_CODE_6_RE = re.compile(r"^\d{6}$")
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")

# 内存中最多保留的历史任务快照数；去掉在长时间运行后会导致内存无限增长
MAX_STORED_TASKS = 200
# 单 IP 防爆破猜卡密阈值（与 google_login 一致）；去掉会导致公网恶意遍历猜测有效卡密
BAD_KEY_LIMIT = 10
BAD_KEY_WINDOW_SEC = 300.0
BAD_KEY_MAX_TRACKED_IPS = 512

ExecutorFn = Callable[..., RebindResult]


def sanitize_contact_qq(raw: str) -> str:
    """清洗客户选填的联系 QQ（去空白与控制字符，限长 32）。"""
    return _CTRL_CHARS_RE.sub("", str(raw or "")).strip()[:32]


def _extract_secret_from_input(raw: str) -> str:
    """兼容客户直接粘贴 `otpauth://totp/...?secret=XXXX` 导出串，自动抽取其中的 secret。"""
    text = str(raw or "").strip()
    if text.lower().startswith("otpauth://"):
        qs = parse_qs(urlparse(text).query)
        vals = qs.get("secret") or qs.get("SECRET") or []
        if vals:
            return str(vals[0] or "").strip()
    return text


def validate_totp_secret(
    raw_totp: str,
    *,
    allow_empty: bool = True,
    support_qq: str = "",
) -> str:
    """单一真源：严格校验 2FA 固定密钥，硬拒 6 位临时动态码（与 google_qr_sms 口径一致）。"""
    extracted = _extract_secret_from_input(raw_totp)
    qq_tip = f"；如无固定密钥请联系售后 QQ：{support_qq}" if support_qq else ""

    if not extracted:
        if allow_empty:
            return ""
        raise RebindServiceError(
            ERR_INVALID_INPUT,
            f"请填写完整的 2FA 固定密钥（16~32 位字母数字，不支持 6 位临时动态码）{qq_tip}",
        )

    if extract_direct_totp_code(extracted):
        raise RebindServiceError(
            ERR_INVALID_INPUT,
            f"不能填写 6 位临时动态码（30 秒即过期，无法完成全程自动换绑与后续兜底），"
            f"请填写身份验证器的完整 2FA 固定密钥（16~32 位字母数字）{qq_tip}",
        )

    try:
        padded = normalize_totp_secret(extracted)
        decoded = base64.b32decode(padded, casefold=True)
        if len(decoded) < 8:
            raise ValueError("密钥长度不足，请确认填写的是完整 16~32 位固定密钥")
    except ValueError as exc:
        raise RebindServiceError(
            ERR_INVALID_INPUT,
            f"2FA 固定密钥格式有误（{exc}），请填写完整的 Base32 固定密钥，不能填 6 位动态码{qq_tip}",
        ) from exc

    return re.sub(r"[\s\-]+", "", extracted).upper()


def validate_payload(
    *,
    access_key: str,
    old_email: str,
    password: str,
    totp_secret: str,
    new_email: str,
    contact_qq: str = "",
    support_qq: str = "",
) -> RebindPayload:
    """校验前端表单输入并规范化（Fail-Closed；2FA 有填则必须是完整固定密钥，绝不放行 6 位动态码）。"""
    key = normalize_key(access_key)
    old_e = str(old_email or "").strip()
    pwd = str(password or "")
    new_e = str(new_email or "").strip()
    qq = sanitize_contact_qq(contact_qq)

    if not key:
        raise RebindServiceError(ERR_INVALID_INPUT, "请填写卡密")
    if not _EMAIL_RE.fullmatch(old_e):
        raise RebindServiceError(ERR_INVALID_INPUT, "原账号邮箱格式不正确")
    if not pwd.strip():
        raise RebindServiceError(ERR_INVALID_INPUT, "请填写原账号密码")
    clean_totp = validate_totp_secret(totp_secret, allow_empty=True, support_qq=support_qq)
    if not _EMAIL_RE.fullmatch(new_e):
        raise RebindServiceError(ERR_INVALID_INPUT, "目标新邮箱格式不正确")
    if old_e.lower() == new_e.lower():
        raise RebindServiceError(ERR_INVALID_INPUT, "目标新邮箱不能与原账号邮箱相同")

    return RebindPayload(
        access_key=key,
        old_email=old_e,
        password=pwd,
        totp_secret=clean_totp,
        new_email=new_e,
        contact_qq=qq,
    )


class _TaskSession:
    """单个任务在内存中的轻量同步桥（对外视图严格脱敏，绝不暴露密码/2FA/QQ）。"""

    def __init__(self, task_id: str, key_code: str, old_email: str, new_email: str, client_ip: str) -> None:
        now = time.time()
        self.task_id = task_id
        self.key_code = key_code
        self.old_email_lower = str(old_email or "").strip().lower()
        self.old_email_domain = extract_email_domain(old_email)
        self.new_email_domain = extract_email_domain(new_email)
        self.client_ip = client_ip
        self.lock = threading.Lock()
        self.totp_event = threading.Event()
        self.code_event = threading.Event()
        self.cancel_event = threading.Event()
        self.pending_totp: str = ""
        self.pending_code: str = ""
        self.stage_before_totp: str = "login"
        self.view = TaskView(
            task_id=task_id,
            status=STATUS_QUEUED,
            stage="queued",
            message="已进入队列，正在分配独立浏览器槽位…",
            old_email_masked=mask_email(old_email),
            new_email=new_email,
            created_at=now,
            updated_at=now,
        )

    def snapshot(self) -> TaskView:
        with self.lock:
            return TaskView(**self.view.to_dict())

    def set_progress(self, stage: str, message: str, *, status: Optional[str] = None) -> None:
        with self.lock:
            if self.view.status in TERMINAL_STATUSES:
                return
            if status is not None:
                self.view.status = status
            elif self.view.status in (STATUS_QUEUED, STATUS_VERIFYING_2FA):
                self.view.status = STATUS_RUNNING
            self.view.stage = stage
            self.view.message = message
            if stage == "verifying_email_code":
                self.view.status = STATUS_VERIFYING_EMAIL_CODE
                self.view.code_error = ""
            self.view.updated_at = time.time()

    def set_waiting_totp(self, reason: str, expires_at: float) -> None:
        with self.lock:
            if self.view.status in TERMINAL_STATUSES:
                return
            if self.view.stage not in ("waiting_2fa", ""):
                self.stage_before_totp = self.view.stage
            self.pending_totp = ""
            self.totp_event.clear()
            self.view.status = STATUS_WAITING_2FA
            self.view.stage = "waiting_2fa"
            self.view.message = reason
            self.view.totp_error = reason
            self.view.totp_expires_at = expires_at
            self.view.updated_at = time.time()

    def provide_totp(self, clean_secret: str) -> None:
        with self.lock:
            if self.view.status != STATUS_WAITING_2FA:
                raise RebindServiceError(ERR_INVALID_INPUT, "当前阶段暂不需要补充 2FA 固定密钥", http_status=409)
            self.pending_totp = clean_secret
            self.view.totp_error = ""
            self.view.totp_expires_at = 0.0
            self.view.status = STATUS_VERIFYING_2FA
            self.view.stage = self.stage_before_totp or "login"
            self.view.message = "已收到 2FA 固定密钥并留档，正在自动算码提交验证…"
            self.view.updated_at = time.time()
            self.totp_event.set()

    def wait_for_totp(self, reason: str, deadline_wall: float) -> Optional[str]:
        self.set_waiting_totp(reason, deadline_wall)
        while not self.cancel_event.is_set():
            remaining = deadline_wall - time.time()
            if remaining <= 0:
                return None
            if self.totp_event.wait(timeout=min(0.5, remaining)):
                with self.lock:
                    val = self.pending_totp
                    self.pending_totp = ""
                    self.totp_event.clear()
                if val:
                    return val
        return None

    def set_waiting_code(self, expires_at: float) -> None:
        with self.lock:
            if self.view.status in TERMINAL_STATUSES:
                return
            self.pending_code = ""
            self.code_event.clear()
            self.view.status = STATUS_WAITING_EMAIL_CODE
            self.view.stage = "waiting_email_code"
            self.view.code_expires_at = expires_at
            self.view.updated_at = time.time()

    def set_code_error(self, feedback_msg: str) -> None:
        with self.lock:
            if self.view.status in TERMINAL_STATUSES:
                return
            self.view.code_error = feedback_msg
            self.view.updated_at = time.time()

    def provide_code(self, code: str) -> None:
        with self.lock:
            if self.view.status != STATUS_WAITING_EMAIL_CODE:
                raise RebindServiceError(ERR_INVALID_INPUT, "当前阶段暂不需要输入新邮箱验证码", http_status=409)
            self.pending_code = code
            self.view.code_error = ""
            self.view.status = STATUS_VERIFYING_EMAIL_CODE
            self.view.stage = "verifying_email_code"
            self.view.message = "已收到新邮箱验证码，正在提交验证…"
            self.view.updated_at = time.time()
            self.code_event.set()

    def wait_for_code(self, deadline_wall: float) -> Optional[str]:
        self.set_waiting_code(deadline_wall)
        while not self.cancel_event.is_set():
            remaining = deadline_wall - time.time()
            if remaining <= 0:
                return None
            if self.code_event.wait(timeout=min(0.5, remaining)):
                with self.lock:
                    code = self.pending_code
                    self.pending_code = ""
                    self.code_event.clear()
                if code:
                    return code
        return None

    def cancel(self) -> None:
        self.cancel_event.set()
        with self.lock:
            if self.view.status == STATUS_QUEUED:
                self.view.status = STATUS_CANCELLED
                self.view.stage = "cancelled"
                self.view.message = "任务已取消（卡密未消耗）。"
                self.view.error_code = ERR_CANCELLED
                self.view.updated_at = time.time()
            elif self.view.status not in TERMINAL_STATUSES:
                self.view.message = "正在取消任务并安全关闭浏览器…"
                self.view.updated_at = time.time()
        self.totp_event.set()
        self.code_event.set()

    def finish(self, result: RebindResult, *, key_consumed: bool) -> None:
        with self.lock:
            if result.success:
                self.view.status = STATUS_COMPLETED
            elif result.error_code == ERR_CANCELLED:
                self.view.status = STATUS_CANCELLED
            else:
                self.view.status = STATUS_FAILED
            self.view.stage = result.stage
            self.view.message = result.message
            self.view.error_code = result.error_code
            self.view.key_consumed = key_consumed
            self.view.totp_expires_at = 0.0
            self.view.code_expires_at = 0.0
            self.view.updated_at = time.time()


class RebindService:
    """管理换绑任务提交、防重防猜码、进度查询、2FA/验证码回填与卡密结算。"""

    def __init__(
        self,
        config: RebindConfig,
        store: RebindStore,
        *,
        executor_fn: Optional[ExecutorFn] = None,
    ) -> None:
        self.config = config
        self.store = store
        self._executor_fn: ExecutorFn = executor_fn or execute_rebind
        self._pool = ThreadPoolExecutor(
            max_workers=config.max_concurrent,
            thread_name_prefix="chatgpt-rebind",
        )
        self._lock = threading.Lock()
        self._sessions: dict[str, _TaskSession] = {}
        self._task_order: list[str] = []
        self._active_count: int = 0
        self._active_emails: set[str] = set()
        self._bad_key_hits: dict[str, list[float]] = {}
        self._closed: bool = False

        recovered = self.store.recover_stale_active_keys()
        if recovered:
            logger.info("[恢复] 启动时释放了 %d 张遗留占位卡密", recovered)

    def _check_bad_key_rate(self, client_ip: str) -> None:
        ip = str(client_ip or "").strip()
        if not ip:
            return
        now = time.monotonic()
        with self._lock:
            hits = [t for t in self._bad_key_hits.get(ip, []) if (now - t) < BAD_KEY_WINDOW_SEC]
            if hits:
                self._bad_key_hits[ip] = hits
            else:
                self._bad_key_hits.pop(ip, None)
            if len(hits) >= BAD_KEY_LIMIT:
                raise RebindServiceError(
                    ERR_RATE_LIMITED,
                    "卡密错误次数过多，请 5 分钟后再试",
                    http_status=429,
                )

    def _record_bad_key_hit(self, client_ip: str) -> None:
        ip = str(client_ip or "").strip()
        if not ip:
            return
        now = time.monotonic()
        with self._lock:
            hits = [t for t in self._bad_key_hits.get(ip, []) if (now - t) < BAD_KEY_WINDOW_SEC]
            hits.append(now)
            self._bad_key_hits[ip] = hits
            if len(self._bad_key_hits) > BAD_KEY_MAX_TRACKED_IPS:
                stale = [k for k, v in self._bad_key_hits.items() if not any((now - t) < BAD_KEY_WINDOW_SEC for t in v)]
                for k in stale:
                    self._bad_key_hits.pop(k, None)

    def _clear_bad_key_hits(self, client_ip: str) -> None:
        ip = str(client_ip or "").strip()
        if not ip:
            return
        with self._lock:
            self._bad_key_hits.pop(ip, None)

    def _executor_accepts_kwarg(self, name: str) -> bool:
        try:
            sig = inspect.signature(self._executor_fn)
        except (TypeError, ValueError):
            return False
        for param in sig.parameters.values():
            if param.name == name or param.kind == inspect.Parameter.VAR_KEYWORD:
                return True
        return False

    def create_task(
        self,
        *,
        access_key: str,
        old_email: str,
        password: str,
        totp_secret: str,
        new_email: str,
        contact_qq: str = "",
        client_ip: str = "",
    ) -> TaskView:
        self._check_bad_key_rate(client_ip)
        # 卡密尚未验证通过前绝不在报错里暴露售后 QQ，避免被误判为未验证页面引流
        payload = validate_payload(
            access_key=access_key,
            old_email=old_email,
            password=password,
            totp_secret=totp_secret,
            new_email=new_email,
            contact_qq=contact_qq,
            support_qq="",
        )

        old_lower = payload.old_email.lower()
        max_inflight = self.config.max_concurrent + self.config.max_queued
        # 在同一把锁内原子预占槽位与同原账号互斥，消除并发竞态与 300s 文件锁死等
        with self._lock:
            if self._closed:
                raise RebindServiceError(ERR_QUEUE_FULL, "服务正在停止，请稍后再试", http_status=503)
            if old_lower in self._active_emails:
                raise RebindServiceError(
                    ERR_ACCOUNT_BUSY,
                    "该原账号已有换绑任务正在进行中，请等待当前任务完成，勿重复提交",
                    http_status=409,
                )
            if self._active_count >= max_inflight:
                raise RebindServiceError(
                    ERR_QUEUE_FULL,
                    "当前同时换绑人数较多，请等待 1 分钟后再提交",
                    http_status=429,
                )
            self._active_count += 1
            self._active_emails.add(old_lower)

        task_id = uuid.uuid4().hex[:16]
        profile_dir = get_account_profile_dir(payload.old_email, self.config.resolve_profile_base_dir())
        try:
            acquired = self.store.acquire_key(
                payload.access_key,
                task_id,
                old_email=payload.old_email,
                password=payload.password,
                totp_secret=payload.totp_secret,
                new_email=payload.new_email,
                contact_qq=payload.contact_qq,
                profile_dir=profile_dir,
                client_ip=client_ip,
            )
        except RebindServiceError as exc:
            with self._lock:
                self._active_count = max(0, self._active_count - 1)
                self._active_emails.discard(old_lower)
            if exc.code == ERR_INVALID_KEY:
                self._record_bad_key_hit(client_ip)
            raise
        except Exception:
            with self._lock:
                self._active_count = max(0, self._active_count - 1)
                self._active_emails.discard(old_lower)
            raise

        self._clear_bad_key_hits(client_ip)
        # 若同原账号重试时用户留空 2FA 但库里已留档过固定密钥，自动续用省去重复填写
        if not payload.totp_secret and acquired.totp_secret:
            payload = replace(payload, totp_secret=acquired.totp_secret)

        session = _TaskSession(task_id, payload.access_key, payload.old_email, payload.new_email, client_ip)
        with self._lock:
            self._sessions[task_id] = session
            self._task_order.append(task_id)
            self._prune_history_locked()

        try:
            self._pool.submit(self._run_task, session, payload)
        except Exception:
            with self._lock:
                self._active_count = max(0, self._active_count - 1)
                self._active_emails.discard(old_lower)
            self.store.settle_key(payload.access_key, task_id, success=False, count_attempt=False)
            raise

        return session.snapshot()

    def get_task(self, task_id: str) -> TaskView:
        with self._lock:
            session = self._sessions.get(str(task_id or "").strip())
        if session is None:
            raise RebindServiceError(ERR_INVALID_INPUT, "未找到该换绑任务（可能已过期或服务已重启）", http_status=404)
        return session.snapshot()

    def submit_totp(self, task_id: str, raw_secret: str) -> TaskView:
        # 先确认 task_id 属于已验卡通过的真实会话，再做格式校验并附带售后 QQ 提示（防止伪造 task_id 套取售后 QQ）
        with self._lock:
            session = self._sessions.get(str(task_id or "").strip())
        if session is None:
            raise RebindServiceError(ERR_INVALID_INPUT, "未找到该换绑任务", http_status=404)

        # 严守第一性原理：补填 2FA 同样硬拒 6 位临时动态码，只接受完整固定密钥，且收到立即落库
        clean_secret = validate_totp_secret(
            raw_secret,
            allow_empty=False,
            support_qq=self.config.support_qq,
        )

        session.provide_totp(clean_secret)
        self.store.update_key_totp(session.key_code, session.task_id, clean_secret)
        return session.snapshot()

    def submit_email_code(self, task_id: str, raw_code: str) -> TaskView:
        cleaned = re.sub(r"[\s\-]+", "", str(raw_code or "").strip())
        if not _CODE_6_RE.fullmatch(cleaned):
            raise RebindServiceError(ERR_INVALID_INPUT, "请输入新邮箱收到的 6 位纯数字验证码")

        with self._lock:
            session = self._sessions.get(str(task_id or "").strip())
        if session is None:
            raise RebindServiceError(ERR_INVALID_INPUT, "未找到该换绑任务", http_status=404)
        session.provide_code(cleaned)
        return session.snapshot()

    def cancel_task(self, task_id: str) -> TaskView:
        with self._lock:
            session = self._sessions.get(str(task_id or "").strip())
        if session is None:
            raise RebindServiceError(ERR_INVALID_INPUT, "未找到该换绑任务", http_status=404)
        session.cancel()
        return session.snapshot()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            sessions = list(self._sessions.values())
        for sess in sessions:
            sess.cancel()
        self._pool.shutdown(wait=False, cancel_futures=True)

    def _prune_history_locked(self) -> None:
        while len(self._task_order) > MAX_STORED_TASKS:
            oldest_id = self._task_order[0]
            sess = self._sessions.get(oldest_id)
            if sess is not None and sess.view.status not in TERMINAL_STATUSES:
                break
            self._task_order.pop(0)
            self._sessions.pop(oldest_id, None)

    def _run_task(self, session: _TaskSession, payload: RebindPayload) -> None:
        proxy_url = self.config.resolve_proxy()
        proxy_mode = "proxy" if proxy_url else "direct"
        result: Optional[RebindResult] = None
        try:
            # 排队期间已被取消的任务直接结算退出，绝不浪费资源启动 Chrome
            if session.cancel_event.is_set():
                result = RebindResult(
                    success=False,
                    stage="cancelled",
                    message="任务已取消（卡密未消耗）。",
                    error_code=ERR_CANCELLED,
                )
            else:
                session.set_progress("running", "正在初始化浏览器并开始自动登录…", status=STATUS_RUNNING)
                exec_kwargs: dict[str, Any] = {
                    "proxy": proxy_url,
                    "headless": self.config.headless,
                    "profile_base_dir": self.config.resolve_profile_base_dir(),
                    "screenshot_dir": self.config.screenshot_dir,
                    "max_screenshots": self.config.max_screenshots,
                    "totp_timeout_sec": self.config.totp_timeout_sec,
                    "email_code_timeout_sec": self.config.email_code_timeout_sec,
                    "task_timeout_sec": self.config.task_timeout_sec,
                    "on_progress": lambda stage, msg: session.set_progress(stage, msg),
                    "wait_totp": lambda reason, dl: session.wait_for_totp(reason, dl),
                    "wait_email_code": lambda _email, dl: session.wait_for_code(dl),
                    "on_code_feedback": lambda msg: session.set_code_error(msg),
                    "is_cancelled": lambda: session.cancel_event.is_set(),
                }
                if self._executor_accepts_kwarg("cloudflare_timeout_sec"):
                    exec_kwargs["cloudflare_timeout_sec"] = self.config.cloudflare_timeout_sec
                result = self._executor_fn(payload, **exec_kwargs)
        except Exception as exc:
            logger.exception("[服务异常] task=%s err=%s", session.task_id, type(exc).__name__)
            result = RebindResult(
                success=False,
                stage="internal_error",
                message="换绑执行过程出现内部异常，卡密未消耗，请重试。",
                error_code="INTERNAL_ERROR",
            )
        finally:
            if result is None:
                result = RebindResult(
                    success=False,
                    stage="cancelled",
                    message="任务已中止（卡密未消耗）。",
                    error_code=ERR_CANCELLED,
                )
            # 只有明确成功才核销卡密；用户主动取消以及我方网络/风控/超时异常不扣减客户重试次数
            count_attempt = (
                (not result.success)
                and (result.error_code != ERR_CANCELLED)
                and (result.error_code not in INFRA_ERROR_CODES)
            )
            key_consumed = self.store.settle_key(
                session.key_code,
                session.task_id,
                success=result.success,
                new_email=payload.new_email if result.success else "",
                count_attempt=count_attempt,
                stage=result.stage,
                error_code=result.error_code,
                error_message=result.message,
                profile_dir=result.profile_dir,
                screenshot_path=result.screenshot_path,
                cloudflare_hit=result.cloudflare_hit,
                reauth_triggered=result.reauth_triggered,
            )
            self.store.record_run(
                task_id=session.task_id,
                key_code=session.key_code,
                old_email_domain=session.old_email_domain,
                new_email_domain=session.new_email_domain,
                proxy_mode=proxy_mode,
                success=result.success,
                stage=result.stage,
                error_code=result.error_code,
                cloudflare_hit=result.cloudflare_hit,
                reauth_triggered=result.reauth_triggered,
                old_email_locked=result.old_email_locked,
                duration_sec=result.duration_sec,
                client_ip=session.client_ip,
            )
            session.finish(result, key_consumed=key_consumed)
            with self._lock:
                self._active_count = max(0, self._active_count - 1)
                self._active_emails.discard(session.old_email_lower)
