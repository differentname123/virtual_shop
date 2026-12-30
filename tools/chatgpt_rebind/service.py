# -*- coding: utf-8 -*-
"""换绑任务生命周期编排服务（单一职责）。

只负责：
1. 校验 5 栏独立输入并锁定卡密；
2. 用有界线程池调度可插拔执行器（默认 `browser_flow.execute_rebind`，未来可无缝切其他渠道）；
3. 桥接前端实时提交的 6 位新邮箱验证码与取消指令；
4. 任务结束后原子结算卡密（仅成功核销）+ 写脱敏统计 + 清理内存凭据。

不碰具体浏览器 DOM，也不碰 FastAPI HTTP 细节。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging
import re
import threading
import time
from typing import Any, Callable, Optional
import uuid

from tools.google_login.totp import extract_direct_totp_code, normalize_totp_secret

from .browser_flow import execute_rebind
from .config import RebindConfig
from .models import (
    ERR_CANCELLED,
    ERR_INVALID_INPUT,
    ERR_QUEUE_FULL,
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

# 内存中最多保留的历史任务快照数；去掉在长时间运行后会导致内存无限增长
MAX_STORED_TASKS = 200

ExecutorFn = Callable[..., RebindResult]


def validate_payload(
    *,
    access_key: str,
    old_email: str,
    password: str,
    totp_secret: str,
    new_email: str,
) -> RebindPayload:
    """校验前端 5 栏独立输入并规范化（Fail-Closed）。"""
    key = normalize_key(access_key)
    old_e = str(old_email or "").strip()
    pwd = str(password or "")
    totp = str(totp_secret or "").strip()
    new_e = str(new_email or "").strip()

    if not key:
        raise RebindServiceError(ERR_INVALID_INPUT, "请填写卡密")
    if not _EMAIL_RE.fullmatch(old_e):
        raise RebindServiceError(ERR_INVALID_INPUT, "原账号邮箱格式不正确")
    if not pwd.strip():
        raise RebindServiceError(ERR_INVALID_INPUT, "请填写原账号密码")
    if totp and not extract_direct_totp_code(totp):
        try:
            normalize_totp_secret(totp)
        except ValueError as exc:
            raise RebindServiceError(ERR_INVALID_INPUT, f"2FA 密钥格式有误：{exc}") from exc
    if not _EMAIL_RE.fullmatch(new_e):
        raise RebindServiceError(ERR_INVALID_INPUT, "目标新邮箱格式不正确")
    if old_e.lower() == new_e.lower():
        raise RebindServiceError(ERR_INVALID_INPUT, "目标新邮箱不能与原账号邮箱相同")

    return RebindPayload(
        access_key=key,
        old_email=old_e,
        password=pwd,
        totp_secret=totp,
        new_email=new_e,
    )


class _TaskSession:
    """单个任务在内存中的轻量同步桥（不落盘任何密码或 2FA 密钥）。"""

    def __init__(self, task_id: str, key_code: str, old_email: str, new_email: str, client_ip: str) -> None:
        now = time.time()
        self.task_id = task_id
        self.key_code = key_code
        self.old_email_domain = extract_email_domain(old_email)
        self.new_email_domain = extract_email_domain(new_email)
        self.client_ip = client_ip
        self.lock = threading.Lock()
        self.totp_event = threading.Event()
        self.code_event = threading.Event()
        self.cancel_event = threading.Event()
        self.pending_totp: str = ""
        self.pending_code: str = ""
        self.settled: bool = False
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
            self.pending_totp = ""
            self.totp_event.clear()
            self.view.status = STATUS_WAITING_2FA
            self.view.stage = "waiting_2fa"
            self.view.message = reason
            self.view.totp_error = reason
            self.view.totp_expires_at = expires_at
            self.view.updated_at = time.time()

    def provide_totp(self, secret_or_code: str) -> None:
        with self.lock:
            if self.view.status != STATUS_WAITING_2FA:
                raise RebindServiceError(ERR_INVALID_INPUT, "当前阶段暂不需要重新输入 2FA", http_status=409)
            self.pending_totp = secret_or_code
            self.view.totp_error = ""
            self.view.totp_expires_at = 0.0
            self.view.status = STATUS_VERIFYING_2FA
            self.view.stage = "login"
            self.view.message = "已收到 2FA 信息，正在自动提交验证…"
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
    """管理换绑任务提交、进度查询、验证码回填与卡密结算。"""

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
        self._closed: bool = False

        recovered = self.store.recover_stale_active_keys()
        if recovered:
            logger.info("[恢复] 启动时释放了 %d 张遗留占位卡密", recovered)

    def create_task(
        self,
        *,
        access_key: str,
        old_email: str,
        password: str,
        totp_secret: str,
        new_email: str,
        client_ip: str = "",
    ) -> TaskView:
        payload = validate_payload(
            access_key=access_key,
            old_email=old_email,
            password=password,
            totp_secret=totp_secret,
            new_email=new_email,
        )

        max_inflight = self.config.max_concurrent + self.config.max_queued
        with self._lock:
            if self._closed:
                raise RebindServiceError(ERR_QUEUE_FULL, "服务正在停止，请稍后再试", http_status=503)
            if self._active_count >= max_inflight:
                raise RebindServiceError(
                    ERR_QUEUE_FULL,
                    "当前同时换绑人数较多，请等待 1 分钟后再提交",
                    http_status=429,
                )

        task_id = uuid.uuid4().hex[:16]
        # 原子校验并锁定卡密（失败直接抛 RebindServiceError）
        self.store.acquire_key(payload.access_key, task_id)

        session = _TaskSession(task_id, payload.access_key, payload.old_email, payload.new_email, client_ip)
        with self._lock:
            self._active_count += 1
            self._sessions[task_id] = session
            self._task_order.append(task_id)
            self._prune_history_locked()

        try:
            self._pool.submit(self._run_task, session, payload)
        except Exception:
            with self._lock:
                self._active_count = max(0, self._active_count - 1)
            self.store.settle_key(payload.access_key, task_id, success=False, count_attempt=False)
            raise

        return session.snapshot()

    def get_task(self, task_id: str) -> TaskView:
        with self._lock:
            session = self._sessions.get(str(task_id or "").strip())
        if session is None:
            raise RebindServiceError(ERR_INVALID_INPUT, "未找到该换绑任务（可能已过期或服务已重启）", http_status=404)
        return session.snapshot()

    def submit_totp(self, task_id: str, raw_secret_or_code: str) -> TaskView:
        cleaned = str(raw_secret_or_code or "").strip()
        if not cleaned:
            raise RebindServiceError(ERR_INVALID_INPUT, "请填写 32 位 2FA 密钥或当前 6 位动态验证码")
        if not extract_direct_totp_code(cleaned):
            try:
                normalize_totp_secret(cleaned)
            except ValueError as exc:
                raise RebindServiceError(ERR_INVALID_INPUT, f"2FA 密钥格式有误：{exc}") from exc

        with self._lock:
            session = self._sessions.get(str(task_id or "").strip())
        if session is None:
            raise RebindServiceError(ERR_INVALID_INPUT, "未找到该换绑任务", http_status=404)
        session.provide_totp(cleaned)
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
            session.set_progress("running", "正在初始化浏览器并开始自动登录…", status=STATUS_RUNNING)
            result = self._executor_fn(
                payload,
                proxy=proxy_url,
                headless=self.config.headless,
                profile_base_dir=self.config.resolve_profile_base_dir(),
                screenshot_dir=self.config.screenshot_dir,
                max_screenshots=self.config.max_screenshots,
                totp_timeout_sec=self.config.totp_timeout_sec,
                email_code_timeout_sec=self.config.email_code_timeout_sec,
                task_timeout_sec=self.config.task_timeout_sec,
                on_progress=lambda stage, msg: session.set_progress(stage, msg),
                wait_totp=lambda reason, dl: session.wait_for_totp(reason, dl),
                wait_email_code=lambda _email, dl: session.wait_for_code(dl),
                on_code_feedback=lambda msg: session.set_code_error(msg),
                is_cancelled=lambda: session.cancel_event.is_set(),
            )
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
            # 只有明确成功才核销卡密；用户主动取消也不计入失败次数
            count_attempt = (not result.success) and (result.error_code != ERR_CANCELLED)
            key_consumed = self.store.settle_key(
                session.key_code,
                session.task_id,
                success=result.success,
                new_email=payload.new_email if result.success else "",
                count_attempt=count_attempt,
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
