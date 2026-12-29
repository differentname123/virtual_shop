# -*- coding: utf-8 -*-
"""
Google 账号验证与进度查询 Web 服务 (`tools/google_qr_sms/web_server.py`)。

极简职责边界（高内聚、低耦合）：
- 承接 `https://gemini.easyeverything.cn`（独立端口 `127.0.0.1:8089`、`GM-` 密钥、`logs/google_checkin_audit.db`、`W:\\temp\\google_checkin_accounts`）
- 100% 复用 `tools.google_login` 登录与 WebSocket 交互底座，零侵入 `login.py`
- 本层只负责 3 件业务边界职责：
  1. 凭据核验入队归类（登录成功与抵达 `HANDOFF_ERROR_TAGS` 验证页均统一受理入队，密码错/缺 2FA/取消等仍退回重提）
  2. `POST /api/progress` 进度查询与 `POST /api/contact_qq` 联系 QQ 绑定/更新
  3. 轻量有界单 IP 滑动窗口限流中间件，防止单 IP 高频刷接口
"""
from __future__ import annotations

import atexit
import base64
import binascii
from collections import deque
import copy
from datetime import datetime
import inspect
import math
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable, Deque, Dict, Optional, Tuple

if __name__ == "__main__":
    os.environ.setdefault("GOOGLE_LOGIN_LOG_NAME", "google_checkin")
    os.environ.setdefault("GOOGLE_LOGIN_SCREENSHOT_DIR_NAME", "google_checkin_screenshots")

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel
import uvicorn

from core.config_loader import get_proxy_url
from tools.google_login.key_store import KeyRejectedError, TZ_CN
from tools.google_login.login import (
    DEFAULT_MAX_TASK_DURATION_SEC,
    GoogleLoginResult,
    LoginInteractionController,
    login_google_account,
)
from tools.google_login.proxy_manager import (
    get_windows_system_proxy_conflict,
    make_cached_proxy_checker,
    probe_proxy_connectivity,
)
from tools.google_login.web_server import (
    LoginTaskManager,
    TunnelSupervisor,
    _resolve_client_ip,
    create_app,
    get_lan_ipv4_addresses,
)
from tools.google_qr_sms.auto_worker import (
    DEFAULT_AUTO_VERIFY_INTERVAL_SEC,
    DEFAULT_AUTO_VERIFY_MAX_ATTEMPTS,
    DEFAULT_AUTO_VERIFY_MAX_NEW_CARDS,
    AutoVerifyWorker,
)
from tools.google_qr_sms.key_store import (
    DEFAULT_CHECKIN_PROFILE_BASE_DIR,
    DEFAULT_PROXY_URL,
    HANDOFF_ERROR_TAGS,
    MAX_REVIEW_IMAGE_BYTES,
    QUEUE_DISPLAY_BASE,
    REVIEW_STATUS_VERIFIED_DISABLED,
    SUPPORT_QQ,
    CheckinKeyStore,
    checkin_audit_logger,
    format_queue_message,
)
from tools.google_qr_sms.live_qr_hold import LiveQrSessionRegistry
from tools.google_qr_sms.online_sms_client import (
    DEFAULT_ONLINE_SMS_BASE_URL,
    DEFAULT_ONLINE_SMS_CODES_PATH,
    DEFAULT_SMS_WAIT_TIMEOUT_SEC,
    OnlineSmsPhoneProvider,
)
from tools.google_qr_sms.run import DEFAULT_QR_EXECUTOR

# ==============================================================================
# 服务配置（与 tools/google_login/web_server.py :8088 物理隔离）
# ==============================================================================
PROFILE_BASE_DIR = DEFAULT_CHECKIN_PROFILE_BASE_DIR
PROXY: Optional[str] = DEFAULT_PROXY_URL  # 统一走 7891 美区代理端口
HOST = "127.0.0.1"
PORT = 8089
# 仅本机可访问的后台审核与凭证上传端口（不配置 frpc 穿透，公网物理不可达）
ADMIN_HOST = "127.0.0.1"
ADMIN_PORT = 8090

MAX_CONCURRENT_BROWSERS = 4
MAX_QUEUED_TASKS = 10
BACKGROUND_HEADLESS = True
MAX_TASK_DURATION_SEC = DEFAULT_MAX_TASK_DURATION_SEC
INTERACTION_TIMEOUT_SEC = 300.0
HEARTBEAT_TIMEOUT_SEC = 45.0
SUPPORT_CONTACT = f"售后 QQ：{SUPPORT_QQ}"

# 反重力已登录订单后台定时自动过验（随本服务同进程启停；检测到人脸双选项自动跳过写备注，仅实锤通过才改状态）
AUTO_VERIFY_ENABLED = True
# 反重力扫码下游执行器："aipax"（默认，qr.aipax.xyz 固定单卡，需香港 7891）| "textverified"（备用，美区自租卡，需美区 7891）
AUTO_VERIFY_EXECUTOR = DEFAULT_QR_EXECUTOR
AUTO_VERIFY_INTERVAL_SEC = DEFAULT_AUTO_VERIFY_INTERVAL_SEC    # 每 60 秒扫描一次
AUTO_VERIFY_MAX_ATTEMPTS = DEFAULT_AUTO_VERIFY_MAX_ATTEMPTS    # 每账号最多自动尝试 2 次
AUTO_VERIFY_MAX_NEW_CARDS = DEFAULT_AUTO_VERIFY_MAX_NEW_CARDS  # 每账号累计最多付费 1 次（aipax 扣次 / textverified 租卡）

# 正常谷歌登录触发扫码验证时，是否原地点击「试试其他方式」并调用线上接码服务自动绑定手机号收码
# 仅在用户明确选择「正常谷歌登录弹验证」时触发，不影响反重力与既有扫码流程
AUTO_LOGIN_SMS_FALLBACK_ENABLED = True
# 正常谷歌登录自动接码观察期开关：
# False（当前观察期）：照常全自动切手机号接码、保存露出客户邮箱的成功/被封截图并把截图名与详情写入后台备注，
# 但绝不自动修改前台订单状态（保持「处理中」），也不向前台客户展示凭证图；
# 次日抽检确认实跑效果稳定后，仅需把本开关改为 True 即可自动改前台状态（approved / verified_disabled）并附带截图。
AUTO_LOGIN_SMS_AUTO_UPDATE_STATUS = False
# 实号现场联调保活开关（默认关闭 False，正式自动运行期间必须保持关闭，确保自动接码结束后及时释放浏览器）
QR_LIVE_TAKEOVER_HOLD_ENABLED = False
ONLINE_SMS_SERVICE_BASE_URL = DEFAULT_ONLINE_SMS_BASE_URL
ONLINE_SMS_CODES_PATH = DEFAULT_ONLINE_SMS_CODES_PATH
ONLINE_SMS_MAX_ATTEMPTS = 5
ONLINE_SMS_WAIT_TIMEOUT_SEC = DEFAULT_SMS_WAIT_TIMEOUT_SEC

LIVE_QR_REGISTRY = LiveQrSessionRegistry()

# 单 IP 滑动窗口防刷保护（去掉该限制的可验证风险：单 IP 恶意并发刷写接口耗尽 SQLite 锁、浏览器槽位或带宽）
IP_RATE_LIMIT_WINDOW_SEC = 60.0
IP_WRITE_LIMIT_PER_MIN = 30
IP_GENERAL_LIMIT_PER_MIN = 180
# 单 IP 限流审计日志折叠窗口（去掉该限制的可验证风险：单 IP 连点或刷量导致审计日志被重复 WARNING 刷屏）
IP_RATE_LIMIT_LOG_COOLDOWN_SEC = 30.0
# 限流表最大追踪键数（去掉该上限的可验证风险：伪造大量不同来源 IP 导致内存无界增长）
IP_RATE_LIMIT_MAX_KEYS = 2000
_WRITE_RATE_LIMIT_PATHS = frozenset({"/api/tasks", "/api/progress", "/api/progress/image", "/api/contact_qq", "/api/supplement"})

AUTO_START_TUNNEL = True
TUNNEL_DIR = Path(__file__).resolve().parent / "tunnel"
_LOCAL_FRPC_EXE = TUNNEL_DIR / ("frpc.exe" if sys.platform == "win32" else "frpc")
_SHARED_FRPC_EXE = (
    _PROJECT_ROOT
    / "tools"
    / "google_login"
    / "tunnel"
    / ("frpc.exe" if sys.platform == "win32" else "frpc")
)
FRPC_EXE_PATH = _LOCAL_FRPC_EXE if _LOCAL_FRPC_EXE.is_file() else _SHARED_FRPC_EXE
FRPC_CONFIG_PATH = TUNNEL_DIR / "frpc.toml"
PUBLIC_CHECKIN_URL = "https://gemini.easyeverything.cn"

STATIC_INDEX_PATH = Path(__file__).resolve().parent / "static" / "index.html"
STATIC_ADMIN_PATH = Path(__file__).resolve().parent / "static" / "admin.html"
STATIC_REVOKE_PATH = Path(__file__).resolve().parent / "static" / "revoke.html"
SUCCESS_CHECKIN_MESSAGE = format_queue_message(QUEUE_DISPLAY_BASE)


class ProgressQueryRequest(BaseModel):
    access_key: str
    email: str


class ContactQqRequest(BaseModel):
    access_key: str
    email: str
    contact_qq: str


class SupplementSubmitRequest(BaseModel):
    access_key: str
    email: str
    supplement_type: str = "other"
    supplement_value: str


class AdminOrderUpdateRequest(BaseModel):
    access_key: str
    email: str = ""
    review_status: Optional[str] = None
    review_message: Optional[str] = None
    admin_note: Optional[str] = None
    image_base64: str = ""
    clear_image: bool = False


class AdminRevokeKeyRequest(BaseModel):
    access_key: str
    reason: str = "售后退款作废"
    admin_note: str = ""


class AdminLiveQrActionRequest(BaseModel):
    session_id: str = ""
    action: str = "inspect"
    text: str = ""
    exact: bool = False
    selector: str = ""
    index: int = 0
    value: str = ""
    press_enter: bool = False
    key: str = "Enter"
    url: str = ""
    wait_ms: int = 1500
    save_screenshot: bool = True
    max_attempts: int = ONLINE_SMS_MAX_ATTEMPTS
    wait_timeout_sec: float = ONLINE_SMS_WAIT_TIMEOUT_SEC
    command_timeout_sec: float = 180.0


class _IpRateLimiter:
    """线程安全、内存有界的单 IP 滑动窗口限流器（按写接口与常规请求分桶，并自带同 IP 限流日志折叠）。"""

    def __init__(
        self,
        *,
        window_sec: float = IP_RATE_LIMIT_WINDOW_SEC,
        write_limit: int = IP_WRITE_LIMIT_PER_MIN,
        general_limit: int = IP_GENERAL_LIMIT_PER_MIN,
        max_keys: int = IP_RATE_LIMIT_MAX_KEYS,
        log_cooldown_sec: float = IP_RATE_LIMIT_LOG_COOLDOWN_SEC,
    ) -> None:
        self.window_sec = max(1.0, float(window_sec))
        self.write_limit = max(1, int(write_limit))
        self.general_limit = max(1, int(general_limit))
        self.max_keys = max(64, int(max_keys))
        self.log_cooldown_sec = max(0.0, float(log_cooldown_sec))
        self._lock = threading.Lock()
        self._hits: Dict[Tuple[str, str], Deque[float]] = {}
        self._log_state: Dict[Tuple[str, str], Tuple[float, int]] = {}

    def allow(self, client_ip: str, *, is_write: bool) -> Tuple[bool, int, bool, int]:
        """返回 `(allowed, retry_after_sec, should_log, suppressed_count)`。"""
        now = time.monotonic()
        cutoff = now - self.window_sec
        bucket = "write" if is_write else "general"
        limit = self.write_limit if is_write else self.general_limit
        key = (bucket, str(client_ip or "unknown"))

        with self._lock:
            q = self._hits.get(key)
            if q is not None:
                while q and q[0] <= cutoff:
                    q.popleft()
                if not q:
                    self._hits.pop(key, None)
                    q = None

            if q is not None and len(q) >= limit:
                retry_after = max(1, int(math.ceil(q[0] + self.window_sec - now)))
                should_log, suppressed = self._record_reject_log_locked(key, now)
                return False, retry_after, should_log, suppressed

            if q is None:
                if len(self._hits) >= self.max_keys:
                    self._evict_locked(cutoff)
                q = deque()
                self._hits[key] = q
            q.append(now)
            prev_log = self._log_state.get(key)
            if prev_log is not None and (now - prev_log[0]) >= max(self.window_sec, self.log_cooldown_sec):
                self._log_state.pop(key, None)
            return True, 0, False, 0

    def _record_reject_log_locked(self, key: Tuple[str, str], now: float) -> Tuple[bool, int]:
        prev = self._log_state.get(key)
        if prev is None:
            self._log_state[key] = (now, 0)
            return True, 0
        last_logged, suppressed = prev
        if self.log_cooldown_sec <= 0.0 or (now - last_logged) >= self.log_cooldown_sec:
            self._log_state[key] = (now, 0)
            return True, suppressed
        self._log_state[key] = (last_logged, suppressed + 1)
        return False, 0

    def _evict_locked(self, cutoff: float) -> None:
        stale = [k for k, dq in self._hits.items() if not dq or dq[-1] <= cutoff]
        for k in stale:
            self._hits.pop(k, None)
            self._log_state.pop(k, None)
        while len(self._hits) >= self.max_keys:
            oldest_key = min(self._hits, key=lambda k: self._hits[k][-1] if self._hits[k] else 0.0)
            self._hits.pop(oldest_key, None)
            self._log_state.pop(oldest_key, None)


class VerifyIntakeController(LoginInteractionController):
    """在登录引擎执行期间暂存终态，交由业务包装器按 `error_tag` 统一产出单一终态，避免先闪红再变绿。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._defer_terminal = False
        self._entry_mode = ""
        self._error_tag = ""

    def begin_runner_scope(self) -> None:
        with self._lock:
            self._defer_terminal = True

    def end_runner_scope(self) -> None:
        with self._lock:
            self._defer_terminal = False

    def set_state(
        self,
        state: str,
        message: str,
        *,
        profile_dir: Optional[str] = None,
        screenshot_path: Optional[str] = None,
        context_screenshot_bytes: Optional[bytes] = None,
        clear_frame: bool = True,
    ) -> None:
        if state in ("success", "failed"):
            with self._lock:
                if self._defer_terminal and not self.timed_out:
                    if profile_dir:
                        self.profile_dir = profile_dir
                    if screenshot_path:
                        self.screenshot_path = screenshot_path
                    return
        super().set_state(
            state,
            message,
            profile_dir=profile_dir,
            screenshot_path=screenshot_path,
            context_screenshot_bytes=context_screenshot_bytes,
            clear_frame=clear_frame,
        )

    def emit_terminal(
        self,
        state: str,
        message: str,
        *,
        profile_dir: Optional[str] = None,
        screenshot_path: Optional[str] = None,
        entry_mode: str = "",
        error_tag: str = "",
    ) -> None:
        with self._lock:
            self._defer_terminal = False
            self._entry_mode = str(entry_mode or "")
            self._error_tag = str(error_tag or "")
        super().set_state(
            state,
            message,
            profile_dir=profile_dir,
            screenshot_path=screenshot_path,
            clear_frame=True,
        )

    def snapshot(self) -> Dict[str, Any]:
        snap = super().snapshot()
        with self._lock:
            if self._entry_mode:
                snap["entry_mode"] = self._entry_mode
            if self._error_tag:
                snap["error_tag"] = self._error_tag
        return snap


def is_normal_login_issue(issue_desc: str) -> bool:
    """严格判定用户选择的是「正常谷歌登录弹验证」场景（Fail-Closed：反重力或未明确说明登录验证均返回 False）。"""
    text = str(issue_desc or "").strip()
    if not text:
        return False
    low = text.lower()
    if "反重力" in low or "antigravity" in low:
        return False
    return text == "正常谷歌登录弹验证" or (
        "登录" in text and ("弹验证" in text or "验证码" in text or "扫码" in text)
    )


def _runner_accepts_param(fn: Callable[..., Any], name: str, *, allow_var_keyword: bool = True) -> bool:
    try:
        for param in inspect.signature(fn).parameters.values():
            if param.name == name:
                return True
            if allow_var_keyword and param.kind == inspect.Parameter.VAR_KEYWORD:
                return True
    except (TypeError, ValueError):
        return False
    return False


def _build_verify_intake_runner(
    base_runner: Callable[..., Any],
    store: CheckinKeyStore,
    *,
    login_sms_fallback_enabled: bool = False,
    login_sms_auto_update_status: bool = AUTO_LOGIN_SMS_AUTO_UPDATE_STATUS,
    login_sms_provider: Optional[Any] = None,
    login_sms_max_attempts: int = ONLINE_SMS_MAX_ATTEMPTS,
    login_sms_wait_timeout_sec: float = ONLINE_SMS_WAIT_TIMEOUT_SEC,
    qr_live_takeover_hold_enabled: bool = False,
    live_qr_registry: Optional[LiveQrSessionRegistry] = None,
) -> Callable[..., Any]:
    """业务边界适配器：把登录成功与已到达目标验证页（HANDOFF_ERROR_TAGS）统一受理为入队成功。"""
    accepts_max_duration = _runner_accepts_param(base_runner, "max_task_duration_sec")
    accepts_issue_desc = _runner_accepts_param(base_runner, "issue_desc", allow_var_keyword=False)
    accepts_qr_sms = _runner_accepts_param(base_runner, "qr_sms_fallback_provider")
    accepts_qr_handoff = _runner_accepts_param(base_runner, "on_qr_handoff")
    accepts_qr_complete = _runner_accepts_param(base_runner, "on_qr_sms_complete")
    accepts_qr_hold = _runner_accepts_param(base_runner, "on_qr_hold_handler")

    def _runner(
        *,
        issue_desc: str = "",
        access_key: str = "",
        on_background_handoff: Optional[Callable[..., None]] = None,
        **kwargs: Any,
    ) -> Any:
        ctrl = kwargs.get("controller")
        email = str(kwargs.get("email") or "")
        clean_issue_desc = str(issue_desc or "")
        clean_access_key = str(access_key or "").strip()
        call_kwargs = dict(kwargs)
        if not accepts_max_duration:
            call_kwargs.pop("max_task_duration_sec", None)
        if accepts_issue_desc:
            call_kwargs["issue_desc"] = clean_issue_desc

        handed_off_to_bg = False

        def _handle_qr_handoff(pdir: str, qr_shot: str) -> None:
            nonlocal handed_off_to_bg
            handed_off_to_bg = True
            queue_msg = store.build_queue_message(ensure_email_included=email)
            if isinstance(ctrl, VerifyIntakeController):
                ctrl.emit_terminal(
                    "success",
                    queue_msg,
                    profile_dir=pdir,
                    screenshot_path=qr_shot,
                    entry_mode="qr_verify",
                )
            if callable(on_background_handoff):
                on_background_handoff("qr_verify", queue_msg, qr_shot)

        def _handle_qr_sms_complete(outcome: Dict[str, Any]) -> None:
            if not clean_access_key:
                return
            ts = datetime.now(tz=TZ_CN).strftime("%m-%d %H:%M")
            ok_flag = bool(outcome.get("ok"))
            has_email = bool(outcome.get("screenshot_has_email"))
            shot_str = str(outcome.get("screenshot_path") or "").strip()
            shot_name = Path(shot_str).name if shot_str else ""
            shot_hint = f"（截图：{shot_name}）" if shot_name else ""
            used_cnt = int(outcome.get("attempts_used") or 0)
            max_cnt = int(outcome.get("max_attempts") or login_sms_max_attempts)
            code_mask = str(outcome.get("redeem_code_mask") or "-")
            phone_tail = str(outcome.get("phone_tail") or "-")
            detail = str(outcome.get("detail") or "").strip()

            internal_bytes: Optional[bytes] = None
            if shot_str:
                shot_p = Path(shot_str)
                if shot_p.is_file():
                    try:
                        internal_bytes = shot_p.read_bytes()
                    except OSError:
                        internal_bytes = None
            proof_bytes: Optional[bytes] = internal_bytes if (ok_flag and has_email and internal_bytes) else None

            outcome_status = str(outcome.get("status") or "").strip()
            if ok_flag and outcome_status == "verified_disabled" and has_email and proof_bytes:
                if login_sms_auto_update_status:
                    note_line = (
                        f"[登录自动接码 {ts}] 第 {used_cnt}/{max_cnt} 次通过线上短信验证，登录后 Google 提示账号已停用/锁定"
                        f"（卡密 {code_mask}，{phone_tail}），已保留带客户邮箱截图{shot_hint}，"
                        "已自动更新前台状态为「验证已通过 · 账号被封」。"
                    )
                    store.record_auto_verify_outcome(
                        clean_access_key,
                        auto_status="done",
                        note_line=note_line,
                        new_cards_rented=0,
                        mark_approved=True,
                        target_review_status=REVIEW_STATUS_VERIFIED_DISABLED,
                        review_image_bytes=proof_bytes,
                        internal_image_bytes=internal_bytes,
                    )
                else:
                    note_line = (
                        f"[登录自动接码 {ts}] ✅ 第 {used_cnt}/{max_cnt} 次通过线上短信验证，登录后 Google 提示账号已停用/锁定"
                        f"（卡密 {code_mask}，{phone_tail}），已保留带客户邮箱截图{shot_hint}。"
                        "【观察期未自动改前台状态，核对截图后可标为「验证已通过 · 账号被封」】"
                    )
                    store.record_auto_verify_outcome(
                        clean_access_key,
                        auto_status="done",
                        note_line=note_line,
                        new_cards_rented=0,
                        mark_approved=False,
                        internal_image_bytes=internal_bytes,
                    )
            elif ok_flag and outcome_status == "verified_disabled":
                note_line = (
                    f"[登录自动接码 {ts}] 第 {used_cnt}/{max_cnt} 次短信验证已通过且页面提示账号已停用/锁定"
                    f"（卡密 {code_mask}，{phone_tail}），但未能确认截图内露出客户邮箱{shot_hint}，"
                    "暂不自动改前台状态，请人工复核截图后标为「验证已通过 · 账号被封」。"
                )
                store.record_auto_verify_outcome(
                    clean_access_key,
                    auto_status="paused",
                    note_line=note_line,
                    new_cards_rented=0,
                    mark_approved=False,
                    internal_image_bytes=internal_bytes,
                )
            elif ok_flag and has_email and proof_bytes:
                if login_sms_auto_update_status:
                    note_line = (
                        f"[登录自动接码 {ts}] 第 {used_cnt}/{max_cnt} 次通过线上短信自动验证登录成功"
                        f"（卡密 {code_mask}，{phone_tail}），已确认截图露出客户邮箱{shot_hint}，"
                        "已自动更新前台状态为「验证已通过」。"
                    )
                    store.record_auto_verify_outcome(
                        clean_access_key,
                        auto_status="done",
                        note_line=note_line,
                        new_cards_rented=0,
                        mark_approved=True,
                        review_image_bytes=proof_bytes,
                        internal_image_bytes=internal_bytes,
                    )
                else:
                    note_line = (
                        f"[登录自动接码 {ts}] ✅ 第 {used_cnt}/{max_cnt} 次通过线上短信自动验证登录成功"
                        f"（卡密 {code_mask}，{phone_tail}），已确认截图露出客户邮箱{shot_hint}。"
                        "【观察期未自动改前台状态，核对截图后可标为「验证已通过」】"
                    )
                    store.record_auto_verify_outcome(
                        clean_access_key,
                        auto_status="done",
                        note_line=note_line,
                        new_cards_rented=0,
                        mark_approved=False,
                        internal_image_bytes=internal_bytes,
                    )
            elif ok_flag:
                note_line = (
                    f"[登录自动接码 {ts}] 第 {used_cnt}/{max_cnt} 次短信验证已登录成功"
                    f"（卡密 {code_mask}，{phone_tail}），但未能确认截图内露出客户邮箱{shot_hint}，"
                    "暂不自动改前台状态，请人工复核。"
                )
                store.record_auto_verify_outcome(
                    clean_access_key,
                    auto_status="paused",
                    note_line=note_line,
                    new_cards_rented=0,
                    mark_approved=False,
                    internal_image_bytes=internal_bytes,
                )
            else:
                note_line = (
                    f"[登录自动接码 {ts}] 未通过：{detail or outcome.get('status') or '失败'}"
                    f"{shot_hint}，已保留待人工处理。"
                )
                store.record_auto_verify_outcome(
                    clean_access_key,
                    auto_status="paused",
                    note_line=note_line,
                    new_cards_rented=0,
                    mark_approved=False,
                    internal_image_bytes=internal_bytes,
                )

        if (
            qr_live_takeover_hold_enabled
            and accepts_qr_hold
            and live_qr_registry is not None
            and is_normal_login_issue(clean_issue_desc)
        ):
            if accepts_qr_handoff:
                call_kwargs["on_qr_handoff"] = _handle_qr_handoff

            def _hold_handler(page_obj: Any, ctx_obj: Any, em: str, pdir: str, qr_shot: str) -> Dict[str, Any]:
                return live_qr_registry.hold_live_page(
                    page_obj,
                    ctx_obj,
                    email=em,
                    access_key=clean_access_key,
                    profile_dir=pdir,
                    qr_screenshot=qr_shot,
                    sms_provider=login_sms_provider,
                    on_sms_complete=_handle_qr_sms_complete,
                )

            call_kwargs["on_qr_hold_handler"] = _hold_handler
        elif (
            login_sms_fallback_enabled
            and accepts_qr_sms
            and login_sms_provider is not None
            and is_normal_login_issue(clean_issue_desc)
        ):
            rem_fn = getattr(login_sms_provider, "count_remaining_codes", None)
            rem_codes = rem_fn() if callable(rem_fn) else 1
            if rem_codes > 0:
                call_kwargs["qr_sms_fallback_provider"] = login_sms_provider
                if _runner_accepts_param(base_runner, "qr_sms_max_attempts"):
                    call_kwargs["qr_sms_max_attempts"] = max(1, int(login_sms_max_attempts))
                if _runner_accepts_param(base_runner, "qr_sms_wait_timeout_sec"):
                    call_kwargs["qr_sms_wait_timeout_sec"] = max(10.0, float(login_sms_wait_timeout_sec))
                if accepts_qr_handoff:
                    call_kwargs["on_qr_handoff"] = _handle_qr_handoff
                if accepts_qr_complete:
                    call_kwargs["on_qr_sms_complete"] = _handle_qr_sms_complete
            else:
                checkin_audit_logger.warning(
                    f"[LoginSmsFallback/跳过] 本地短信卡密池为空，本次按常规扫码入队 | email={email}"
                )

        if isinstance(ctrl, VerifyIntakeController):
            ctrl.begin_runner_scope()
        try:
            res = base_runner(**call_kwargs)
        finally:
            if isinstance(ctrl, VerifyIntakeController):
                ctrl.end_runner_scope()

        if handed_off_to_bg:
            return res

        if not isinstance(res, GoogleLoginResult):
            return res

        tag = str(getattr(res, "error_tag", "") or "").strip()
        is_timed_out = bool(ctrl and ctrl.is_timed_out())
        is_cancelled = bool(ctrl and ctrl.is_cancelled())

        if res.success:
            queue_msg = store.build_queue_message(ensure_email_included=email)
            if isinstance(ctrl, VerifyIntakeController) and not is_timed_out:
                ctrl.emit_terminal(
                    "success",
                    queue_msg,
                    profile_dir=res.profile_dir,
                    screenshot_path=res.screenshot_path,
                    entry_mode="logged_in",
                )
            return GoogleLoginResult(
                True,
                queue_msg,
                res.profile_dir,
                res.screenshot_path,
                error_tag="",
            )

        if tag in HANDOFF_ERROR_TAGS and not is_timed_out and not is_cancelled:
            queue_msg = store.build_queue_message(ensure_email_included=email)
            if isinstance(ctrl, VerifyIntakeController):
                ctrl.emit_terminal(
                    "success",
                    queue_msg,
                    profile_dir=res.profile_dir,
                    screenshot_path=res.screenshot_path,
                    entry_mode=tag,
                )
            return GoogleLoginResult(
                True,
                queue_msg,
                res.profile_dir,
                res.screenshot_path,
                error_tag=tag,
            )

        if isinstance(ctrl, VerifyIntakeController) and not is_timed_out:
            ctrl.emit_terminal(
                "failed",
                str(res.message or "暂未完成验证提交，请核对信息后重试"),
                profile_dir=res.profile_dir,
                screenshot_path=res.screenshot_path,
                error_tag=tag,
            )
        return res

    return _runner


def create_checkin_task_manager(
    *,
    key_store: Optional[CheckinKeyStore] = None,
    profile_base_dir: str = PROFILE_BASE_DIR,
    proxy: Optional[str] = PROXY,
    max_concurrent: int = MAX_CONCURRENT_BROWSERS,
    max_queued: int = MAX_QUEUED_TASKS,
    headless: bool = BACKGROUND_HEADLESS,
    interaction_timeout_sec: float = INTERACTION_TIMEOUT_SEC,
    max_task_duration_sec: float = MAX_TASK_DURATION_SEC,
    heartbeat_timeout_sec: float = HEARTBEAT_TIMEOUT_SEC,
    task_runner: Optional[Callable[..., Any]] = None,
    proxy_health_checker: Optional[Callable[[], Tuple[bool, str]]] = None,
    login_sms_fallback_enabled: bool = AUTO_LOGIN_SMS_FALLBACK_ENABLED,
    login_sms_auto_update_status: bool = AUTO_LOGIN_SMS_AUTO_UPDATE_STATUS,
    login_sms_provider: Optional[Any] = None,
    login_sms_max_attempts: int = ONLINE_SMS_MAX_ATTEMPTS,
    login_sms_wait_timeout_sec: float = ONLINE_SMS_WAIT_TIMEOUT_SEC,
    qr_live_takeover_hold_enabled: bool = False,
    live_qr_registry: Optional[LiveQrSessionRegistry] = None,
) -> LoginTaskManager:
    """构建绑定 CheckinKeyStore 与验证入队适配器的任务管理器。"""
    store = key_store or CheckinKeyStore()
    effective_sms_provider = login_sms_provider
    if (login_sms_fallback_enabled or qr_live_takeover_hold_enabled) and effective_sms_provider is None:
        effective_sms_provider = OnlineSmsPhoneProvider(
            codes_path=ONLINE_SMS_CODES_PATH,
            base_url=ONLINE_SMS_SERVICE_BASE_URL,
        )
    wrapped_runner = _build_verify_intake_runner(
        task_runner or login_google_account,
        store,
        login_sms_fallback_enabled=bool(login_sms_fallback_enabled),
        login_sms_auto_update_status=bool(login_sms_auto_update_status),
        login_sms_provider=effective_sms_provider,
        login_sms_max_attempts=login_sms_max_attempts,
        login_sms_wait_timeout_sec=login_sms_wait_timeout_sec,
        qr_live_takeover_hold_enabled=bool(qr_live_takeover_hold_enabled),
        live_qr_registry=(live_qr_registry if live_qr_registry is not None else LIVE_QR_REGISTRY),
    )
    return LoginTaskManager(
        key_store=store,
        profile_base_dir=profile_base_dir,
        proxy=proxy,
        max_concurrent=max_concurrent,
        max_queued=max_queued,
        headless=headless,
        interaction_timeout_sec=interaction_timeout_sec,
        max_task_duration_sec=max_task_duration_sec,
        heartbeat_timeout_sec=heartbeat_timeout_sec,
        task_runner=wrapped_runner,
        proxy_health_checker=proxy_health_checker,
        support_contact=SUPPORT_CONTACT,
        controller_factory=lambda *args, **kwargs: VerifyIntakeController(*args, **kwargs),
    )


def create_checkin_app(
    task_manager: Optional[LoginTaskManager] = None,
    *,
    rate_limit_enabled: bool = True,
    write_limit_per_min: int = IP_WRITE_LIMIT_PER_MIN,
    general_limit_per_min: int = IP_GENERAL_LIMIT_PER_MIN,
    log_cooldown_sec: float = IP_RATE_LIMIT_LOG_COOLDOWN_SEC,
) -> FastAPI:
    holder: Dict[str, Optional[LoginTaskManager]] = {"mgr": task_manager}
    mgr_lock = threading.Lock()
    rate_limiter = (
        _IpRateLimiter(
            window_sec=IP_RATE_LIMIT_WINDOW_SEC,
            write_limit=write_limit_per_min,
            general_limit=general_limit_per_min,
            log_cooldown_sec=log_cooldown_sec,
        )
        if rate_limit_enabled
        else None
    )

    def _get_or_create_manager() -> LoginTaskManager:
        if holder["mgr"] is None:
            with mgr_lock:
                if holder["mgr"] is None:
                    holder["mgr"] = create_checkin_task_manager()
        return holder["mgr"]

    fastapi_app = create_app(
        task_manager=task_manager,
        task_manager_factory=_get_or_create_manager,
        index_html_path=STATIC_INDEX_PATH,
        app_title="Google 账号验证",
        shop_from_prefix="checkin",
        audit_log=checkin_audit_logger,
    )

    if rate_limiter is not None:

        @fastapi_app.middleware("http")
        async def _ip_rate_limit_middleware(request: Request, call_next: Any) -> Any:
            client_ip = _resolve_client_ip(request)
            path = request.url.path.rstrip("/") or "/"
            is_write = request.method.upper() == "POST" and path in _WRITE_RATE_LIMIT_PATHS
            allowed, retry_after, should_log, suppressed = rate_limiter.allow(client_ip, is_write=is_write)
            if not allowed:
                if should_log:
                    extra = f" | 期间另拦截 {suppressed} 次" if suppressed > 0 else ""
                    checkin_audit_logger.warning(
                        f"[Audit/单IP限流] ip={client_ip} | method={request.method} | path={path} | retry={retry_after}s{extra}"
                    )
                return JSONResponse(
                    status_code=429,
                    content={"detail": "当前请求过于频繁，请稍后再试"},
                    headers={"Retry-After": str(retry_after)},
                )
            return await call_next(request)

    @fastapi_app.post("/api/progress")
    def query_progress(req: ProgressQueryRequest, request: Request) -> Dict[str, Any]:
        manager = _get_or_create_manager()
        client_ip = _resolve_client_ip(request)
        manager._check_bad_key_rate(client_ip)

        clean_key = str(req.access_key or "").strip()
        clean_email = str(req.email or "").strip()
        if not clean_key:
            raise HTTPException(status_code=400, detail="请输入访问密钥")
        if not clean_email or "@" not in clean_email:
            raise HTTPException(status_code=400, detail="请输入有效的 Google 账号邮箱")

        store = manager.key_store
        if not isinstance(store, CheckinKeyStore):
            raise HTTPException(status_code=500, detail="当前台账不支持进度查询")

        try:
            res = store.query_progress(clean_key, clean_email, client_ip=client_ip)
        except KeyRejectedError as exc:
            if exc.status_code == 403 and "不存在" in exc.detail:
                manager._record_bad_key_hit(client_ip)
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)

        manager._clear_bad_key_hits(client_ip)
        return res

    @fastapi_app.post("/api/contact_qq")
    def update_contact_qq(req: ContactQqRequest, request: Request) -> Dict[str, Any]:
        manager = _get_or_create_manager()
        client_ip = _resolve_client_ip(request)
        manager._check_bad_key_rate(client_ip)

        store = manager.key_store
        if not isinstance(store, CheckinKeyStore):
            raise HTTPException(status_code=500, detail="当前台账不支持绑定联系 QQ")

        try:
            res = store.update_contact_qq(
                req.access_key,
                req.email,
                req.contact_qq,
                client_ip=client_ip,
            )
        except KeyRejectedError as exc:
            if exc.status_code == 403 and "不存在" in exc.detail:
                manager._record_bad_key_hit(client_ip)
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)

        manager._clear_bad_key_hits(client_ip)
        return res

    @fastapi_app.post("/api/supplement")
    def submit_supplement(req: SupplementSubmitRequest, request: Request) -> Dict[str, Any]:
        manager = _get_or_create_manager()
        client_ip = _resolve_client_ip(request)
        manager._check_bad_key_rate(client_ip)

        store = manager.key_store
        if not isinstance(store, CheckinKeyStore):
            raise HTTPException(status_code=500, detail="当前台账不支持补充验证资料")

        try:
            res = store.submit_supplement_info(
                req.access_key,
                req.email,
                supplement_type=req.supplement_type,
                supplement_value=req.supplement_value,
                client_ip=client_ip,
            )
        except KeyRejectedError as exc:
            if exc.status_code == 403 and "不存在" in exc.detail:
                manager._record_bad_key_hit(client_ip)
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)

        manager._clear_bad_key_hits(client_ip)
        return res

    @fastapi_app.post("/api/progress/image")
    def query_progress_image(req: ProgressQueryRequest, request: Request) -> Response:
        """凭密钥 + 绑定邮箱鉴权返回该订单专属的结果凭证截图（绝不泄露文件路径或越权读他人截图）。"""
        manager = _get_or_create_manager()
        client_ip = _resolve_client_ip(request)
        manager._check_bad_key_rate(client_ip)

        store = manager.key_store
        if not isinstance(store, CheckinKeyStore):
            raise HTTPException(status_code=500, detail="当前台账不支持查询截图")

        try:
            img_pair = store.get_review_image_bytes(req.access_key, req.email, client_ip=client_ip)
        except KeyRejectedError as exc:
            if exc.status_code == 403 and "不存在" in exc.detail:
                manager._record_bad_key_hit(client_ip)
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)

        manager._clear_bad_key_hits(client_ip)
        if img_pair is None:
            raise HTTPException(status_code=404, detail="该订单暂无结果截图")
        img_bytes, mime = img_pair
        return Response(
            content=img_bytes,
            media_type=mime,
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    return fastapi_app


def _decode_base64_image(raw_b64: str) -> bytes:
    text = str(raw_b64 or "").strip()
    if not text:
        return b""
    if "," in text and text.lower().startswith("data:"):
        text = text.split(",", 1)[1].strip()
    # 先按 base64 编码膨胀比例做粗估拦截，防止超大 payload 占内存
    if len(text) > int(MAX_REVIEW_IMAGE_BYTES * 1.45):
        raise HTTPException(status_code=400, detail="图片体积超过 10 MB 上限，请压缩后再上传")
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="图片数据格式异常，请重新选择或粘贴截图") from exc


def create_local_admin_app(
    key_store: Optional[CheckinKeyStore] = None,
    *,
    allow_testclient: bool = False,
    live_qr_registry: Optional[LiveQrSessionRegistry] = None,
) -> FastAPI:
    """仅本机 127.0.0.1 可访问的极简审核与凭证上传后台（与公网 8089 物理隔离，拒绝任何反代转发头）。"""
    store = key_store or CheckinKeyStore()
    qr_reg = live_qr_registry if live_qr_registry is not None else LIVE_QR_REGISTRY
    admin_app = FastAPI(title="Google 账号验证 · 本机管理台", docs_url=None, redoc_url=None)
    allowed_peers = {"127.0.0.1", "::1"} | ({"testclient"} if allow_testclient else set())

    @admin_app.middleware("http")
    async def _localhost_only_middleware(request: Request, call_next: Any) -> Any:
        peer = request.client.host if request.client else ""
        has_proxy_hdr = any(
            request.headers.get(h)
            for h in ("x-forwarded-for", "x-real-ip", "forwarded")
        )
        if peer not in allowed_peers or has_proxy_hdr:
            return JSONResponse(status_code=403, content={"detail": "仅允许本机直连访问"})
        return await call_next(request)

    @admin_app.get("/", response_class=HTMLResponse)
    def admin_index() -> HTMLResponse:
        if not STATIC_ADMIN_PATH.is_file():
            raise HTTPException(status_code=500, detail="本机管理页面文件缺失")
        return HTMLResponse(content=STATIC_ADMIN_PATH.read_text(encoding="utf-8"))

    @admin_app.get("/revoke", response_class=HTMLResponse)
    def admin_revoke_page() -> HTMLResponse:
        if not STATIC_REVOKE_PATH.is_file():
            raise HTTPException(status_code=500, detail="卡密作废页面文件缺失")
        return HTMLResponse(content=STATIC_REVOKE_PATH.read_text(encoding="utf-8"))

    def _summarize_key_info(info: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "access_key": info.get("access_key", ""),
            "status": info.get("status", ""),
            "bound_email": info.get("bound_email", ""),
            "contact_qq": info.get("contact_qq", ""),
            "used_attempts": int(info.get("used_attempts") or 0),
            "max_attempts": int(info.get("max_attempts") or 0),
            "review_status": info.get("review_status", ""),
            "note": info.get("note", ""),
            "admin_note": info.get("admin_note", ""),
            "last_error": info.get("last_error", ""),
            "updated_at": info.get("updated_at", ""),
        }

    @admin_app.get("/api/admin/keys/inspect")
    def admin_inspect_key(access_key: str = "") -> JSONResponse:
        clean_key = str(access_key or "").strip()
        if not clean_key:
            raise HTTPException(status_code=400, detail="请输入要查询的卡密")
        info = store.inspect_key(clean_key)
        if info is None:
            raise HTTPException(status_code=404, detail=f"未找到卡密：{clean_key}")
        return JSONResponse(
            content={"ok": True, "key": _summarize_key_info(info)},
            headers={"Cache-Control": "no-store"},
        )

    @admin_app.post("/api/admin/keys/revoke")
    def admin_revoke_key(req: AdminRevokeKeyRequest) -> Dict[str, Any]:
        clean_key = str(req.access_key or "").strip()
        if not clean_key:
            raise HTTPException(status_code=400, detail="请输入要作废的卡密")
        before = store.inspect_key(clean_key)
        if before is None:
            raise HTTPException(status_code=404, detail=f"未找到卡密：{clean_key}")
        already_revoked = str(before.get("status") or "") == "revoked"
        clean_reason = str(req.reason or "").strip()[:120] or "售后退款作废"
        clean_note = str(req.admin_note or "").strip()
        if not already_revoked or clean_note:
            effective_reason = str(before.get("last_error") or "").strip() or clean_reason if already_revoked else clean_reason
            store.revoke_key(clean_key, reason=effective_reason, admin_note=clean_note)
        after = store.inspect_key(clean_key) or before
        return {
            "ok": True,
            "already_revoked": already_revoked,
            "key": _summarize_key_info(after),
        }

    @admin_app.get("/api/admin/orders")
    def admin_list_orders(limit: int = 60, status: str = "") -> JSONResponse:
        try:
            orders = store.list_admin_orders(limit=min(200, max(1, int(limit))), status=status)
        except KeyRejectedError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)
        return JSONResponse(
            content={"orders": orders},
            headers={"Cache-Control": "no-store"},
        )

    @admin_app.get("/api/admin/orders/{access_key}/image")
    def admin_get_order_image(access_key: str) -> Response:
        img_pair = store.get_admin_order_image_bytes(access_key)
        if img_pair is None:
            raise HTTPException(status_code=404, detail="暂无凭证截图")
        img_bytes, mime = img_pair
        return Response(
            content=img_bytes,
            media_type=mime,
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @admin_app.get("/api/admin/orders/{access_key}/internal-image")
    def admin_get_internal_image(access_key: str) -> Response:
        img_pair = store.get_admin_internal_image_bytes(access_key)
        if img_pair is None:
            raise HTTPException(status_code=404, detail="暂无内部留痕截图")
        img_bytes, mime = img_pair
        return Response(
            content=img_bytes,
            media_type=mime,
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @admin_app.post("/api/admin/orders/update")
    def admin_update_order(req: AdminOrderUpdateRequest) -> Dict[str, Any]:
        img_bytes: Optional[bytes] = None
        if req.image_base64 and not req.clear_image:
            img_bytes = _decode_base64_image(req.image_base64)
        try:
            updated = store.save_review_update(
                req.access_key,
                email=req.email,
                review_status=req.review_status,
                review_message=req.review_message,
                admin_note=req.admin_note,
                image_bytes=img_bytes,
                clear_image=bool(req.clear_image),
            )
        except KeyRejectedError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)
        return {
            "ok": True,
            "order": {
                "access_key": updated.get("access_key", ""),
                "bound_email": updated.get("bound_email", ""),
                "review_status": updated.get("review_status_canon") or updated.get("review_status", ""),
                "badge": updated.get("badge", ""),
                "review_message": updated.get("review_message", ""),
                "admin_note": updated.get("admin_note", ""),
                "effective_message": updated.get("effective_message", ""),
                "has_review_image": bool(updated.get("has_review_image")),
                "reviewed_at": updated.get("reviewed_at", ""),
                "updated_at": updated.get("updated_at", ""),
            },
        }

    @admin_app.get("/api/admin/live_qr/status")
    def admin_live_qr_status() -> JSONResponse:
        return JSONResponse(
            content={
                "ok": True,
                "hold_enabled": bool(QR_LIVE_TAKEOVER_HOLD_ENABLED),
                "sessions": qr_reg.list_sessions(),
            },
            headers={"Cache-Control": "no-store"},
        )

    @admin_app.post("/api/admin/live_qr/inspect")
    def admin_live_qr_inspect(req: AdminLiveQrActionRequest) -> JSONResponse:
        res = qr_reg.dispatch(
            {"action": "inspect", "save_screenshot": bool(req.save_screenshot)},
            session_id=req.session_id,
            timeout_sec=min(60.0, max(5.0, float(req.command_timeout_sec))),
        )
        return JSONResponse(content=res, headers={"Cache-Control": "no-store"})

    @admin_app.post("/api/admin/live_qr/action")
    def admin_live_qr_action(req: AdminLiveQrActionRequest) -> JSONResponse:
        cmd = {
            "action": req.action,
            "text": req.text,
            "exact": req.exact,
            "selector": req.selector,
            "index": req.index,
            "value": req.value,
            "press_enter": req.press_enter,
            "key": req.key,
            "url": req.url,
            "wait_ms": req.wait_ms,
            "save_screenshot": req.save_screenshot,
            "max_attempts": req.max_attempts,
            "wait_timeout_sec": req.wait_timeout_sec,
        }
        res = qr_reg.dispatch(
            cmd,
            session_id=req.session_id,
            timeout_sec=min(600.0, max(5.0, float(req.command_timeout_sec))),
        )
        return JSONResponse(content=res, headers={"Cache-Control": "no-store"})

    return admin_app


app = create_checkin_app()


def _console_log(msg: str) -> None:
    """统一输出带东八区时间戳的控制台日志，与审计日志及 uvicorn 访问日志格式对齐。"""
    ts = datetime.now(tz=TZ_CN).strftime("%Y-%m-%d %H:%M:%S")
    for line in str(msg).splitlines() or [""]:
        if line.strip():
            print(f"{ts} [WebServer] {line}", flush=True)


def _build_timestamped_uvicorn_log_config() -> Dict[str, Any]:
    """为 uvicorn 默认日志与 HTTP 访问日志补全 `YYYY-MM-DD HH:MM:SS` 时间戳，并统一输出到 stdout 避免乱序。"""
    cfg: Dict[str, Any] = copy.deepcopy(uvicorn.config.LOGGING_CONFIG)
    formatters = cfg.setdefault("formatters", {})
    default_fmt = formatters.get("default")
    if isinstance(default_fmt, dict):
        default_fmt["fmt"] = "%(asctime)s [%(levelname)s] %(message)s"
        default_fmt["datefmt"] = "%Y-%m-%d %H:%M:%S"
        default_fmt["use_colors"] = False
    access_fmt = formatters.get("access")
    if isinstance(access_fmt, dict):
        access_fmt["fmt"] = '%(asctime)s [ACCESS] %(client_addr)s - "%(request_line)s" %(status_code)s'
        access_fmt["datefmt"] = "%Y-%m-%d %H:%M:%S"
        access_fmt["use_colors"] = False
    handlers = cfg.setdefault("handlers", {})
    default_handler = handlers.get("default")
    if isinstance(default_handler, dict):
        default_handler["stream"] = "ext://sys.stdout"
    return cfg


if __name__ == "__main__":
    usable_cnt = CheckinKeyStore().count_usable_keys()
    _console_log(f"当前可用验证密钥数: {usable_cnt}")
    _console_log(f"浏览器运行模式: {'后台零窗口静默（不抢占主机焦点）' if BACKGROUND_HEADLESS else '可见窗口模式'}")
    if usable_cnt == 0:
        _console_log("[提示] 当前暂无可用验证密钥，请运行 python tools/google_qr_sms/key_store.py --generate 20 生成密钥")
    _console_log(f"本机访问地址: http://127.0.0.1:{PORT}")
    for lan_ip in get_lan_ipv4_addresses():
        _console_log(f"手机/局域网访问地址: http://{lan_ip}:{PORT}")

    login_sms_provider: Optional[OnlineSmsPhoneProvider] = None
    if AUTO_LOGIN_SMS_FALLBACK_ENABLED or QR_LIVE_TAKEOVER_HOLD_ENABLED:
        login_sms_provider = OnlineSmsPhoneProvider(
            codes_path=ONLINE_SMS_CODES_PATH,
            base_url=ONLINE_SMS_SERVICE_BASE_URL,
        )
    if QR_LIVE_TAKEOVER_HOLD_ENABLED:
        _console_log(
            f"[LiveQrTakeover] 已开启现场测试保活模式（QR_LIVE_TAKEOVER_HOLD_ENABLED = True）："
            f"「正常谷歌登录弹验证」到达扫码页时不关浏览器，原地保活供本机 http://{ADMIN_HOST}:{ADMIN_PORT}/api/admin/live_qr/status 接管 "
            f"| 线上接码卡池剩余 {login_sms_provider.count_remaining_codes() if login_sms_provider else 0} 张"
        )
    elif AUTO_LOGIN_SMS_FALLBACK_ENABLED:
        status_mode_txt = (
            "自动改前台状态=开启"
            if AUTO_LOGIN_SMS_AUTO_UPDATE_STATUS
            else "自动改前台状态=关闭（观察期：正常保存截图与写备注，不改前台状态）"
        )
        _console_log(
            f"[LoginSmsFallback] 已开启：正常登录扫码自动切手机收码 | {status_mode_txt} | 服务={ONLINE_SMS_SERVICE_BASE_URL} "
            f"| 卡密池={ONLINE_SMS_CODES_PATH}（剩余 {login_sms_provider.count_remaining_codes() if login_sms_provider else 0} 张）"
            f" | 最多尝试 {ONLINE_SMS_MAX_ATTEMPTS} 次 | 单次等码 {ONLINE_SMS_WAIT_TIMEOUT_SEC:.0f}s"
        )
    else:
        _console_log(
            "[LoginSmsFallback] 默认关闭（AUTO_LOGIN_SMS_FALLBACK_ENABLED = False），"
            "正常登录弹扫码维持原入队流程"
        )

    if PROXY is not None:
        _console_log(f"[Proxy] 使用指定代理: {PROXY or '直连'}")
        conflict_tip = get_windows_system_proxy_conflict(PROXY)
        if conflict_tip:
            _console_log(f"[Proxy/省流警告] {conflict_tip}")
        ok, ms, probe_err = probe_proxy_connectivity(PROXY, timeout_sec=6.0)
        if ok:
            _console_log(f"[Proxy] 代理连通性自检通过 (Google 响应 {ms}ms)")
        else:
            _console_log(f"[Proxy/警告] 代理暂未连通 ({probe_err})，客户提交时将提示联系售后")
        task_manager = create_checkin_task_manager(
            proxy=PROXY,
            proxy_health_checker=make_cached_proxy_checker(PROXY),
            login_sms_fallback_enabled=AUTO_LOGIN_SMS_FALLBACK_ENABLED,
            login_sms_auto_update_status=AUTO_LOGIN_SMS_AUTO_UPDATE_STATUS,
            login_sms_provider=login_sms_provider,
            login_sms_max_attempts=ONLINE_SMS_MAX_ATTEMPTS,
            login_sms_wait_timeout_sec=ONLINE_SMS_WAIT_TIMEOUT_SEC,
            qr_live_takeover_hold_enabled=QR_LIVE_TAKEOVER_HOLD_ENABLED,
            live_qr_registry=LIVE_QR_REGISTRY,
        )
    else:
        fallback_proxy = get_proxy_url()
        task_manager = create_checkin_task_manager(
            proxy=None,
            proxy_health_checker=make_cached_proxy_checker(fallback_proxy),
            login_sms_fallback_enabled=AUTO_LOGIN_SMS_FALLBACK_ENABLED,
            login_sms_auto_update_status=AUTO_LOGIN_SMS_AUTO_UPDATE_STATUS,
            login_sms_provider=login_sms_provider,
            login_sms_max_attempts=ONLINE_SMS_MAX_ATTEMPTS,
            login_sms_wait_timeout_sec=ONLINE_SMS_WAIT_TIMEOUT_SEC,
            qr_live_takeover_hold_enabled=QR_LIVE_TAKEOVER_HOLD_ENABLED,
            live_qr_registry=LIVE_QR_REGISTRY,
        )

    run_app = create_checkin_app(task_manager)
    admin_store = task_manager.key_store if isinstance(task_manager.key_store, CheckinKeyStore) else CheckinKeyStore()
    admin_app = create_local_admin_app(admin_store, live_qr_registry=LIVE_QR_REGISTRY)
    admin_server = uvicorn.Server(
        uvicorn.Config(
            admin_app,
            host=ADMIN_HOST,
            port=ADMIN_PORT,
            log_level="warning",
            log_config=_build_timestamped_uvicorn_log_config(),
        )
    )
    # 子线程启动 uvicorn 时跳过主线程信号注册，避免 Windows/POSIX 报 signal only works in main thread
    admin_server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
    admin_thread = threading.Thread(target=admin_server.run, name="gverify-local-admin", daemon=True)
    admin_thread.start()

    auto_worker: Optional[AutoVerifyWorker] = None
    if AUTO_VERIFY_ENABLED:
        worker_proxy = PROXY if PROXY is not None else get_proxy_url()
        auto_worker = AutoVerifyWorker(
            admin_store,
            executor=AUTO_VERIFY_EXECUTOR,
            proxy=worker_proxy,
            interval_sec=AUTO_VERIFY_INTERVAL_SEC,
            max_attempts_per_order=AUTO_VERIFY_MAX_ATTEMPTS,
            max_new_cards_per_order=AUTO_VERIFY_MAX_NEW_CARDS,
            show_browser=False,
        )
        auto_worker.start()
        _console_log(
            f"[google_qr_sms] 反重力自动过验定时任务已启动："
            f"执行器={AUTO_VERIFY_EXECUTOR} | 每 {AUTO_VERIFY_INTERVAL_SEC:.0f}s 扫描一次 "
            f"| 单账号最多 {AUTO_VERIFY_MAX_ATTEMPTS} 次尝试 "
            f"| 单账号累计最多付费 {AUTO_VERIFY_MAX_NEW_CARDS} 次 | 人脸双选项自动跳过写备注并存内部截图"
        )

    tunnel = TunnelSupervisor(
        exe_path=FRPC_EXE_PATH,
        config_path=FRPC_CONFIG_PATH,
        public_url=PUBLIC_CHECKIN_URL,
    )
    if AUTO_START_TUNNEL and tunnel.start():
        _console_log(f"已随服务自动拉起内网穿透 -> 公网地址: {PUBLIC_CHECKIN_URL}")
        atexit.register(tunnel.stop)
    elif AUTO_START_TUNNEL:
        _console_log(f"[提示] 未检测到内网穿透文件 ({FRPC_EXE_PATH} / {FRPC_CONFIG_PATH})，当前仅本机/局域网可访问")

    display_host = "127.0.0.1" if HOST in ("0.0.0.0", "::", "") else HOST
    _console_log(f"[google_qr_sms] 本机前台页面（点击访问）: http://{display_host}:{PORT}")
    _console_log(f"[google_qr_sms] 本机专用审核与传图后台（仅本机可访问，未做公网穿透）: http://{ADMIN_HOST}:{ADMIN_PORT}")
    try:
        uvicorn.run(
            run_app,
            host=HOST,
            port=PORT,
            workers=1,
            log_config=_build_timestamped_uvicorn_log_config(),
        )
    finally:
        LIVE_QR_REGISTRY.release_all()
        if auto_worker is not None:
            auto_worker.stop(timeout=3.0)
        if login_sms_provider is not None:
            login_sms_provider.close()
        admin_server.should_exit = True
        admin_thread.join(timeout=3.0)
        tunnel.stop()
