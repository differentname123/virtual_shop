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
from contextlib import ExitStack
import copy
from datetime import datetime
import inspect
import json
import math
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any, Callable, Deque, Dict, List, Mapping, Optional, Tuple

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
from core.logging_utils import is_file_logging_disabled
from core.paths import DEFAULT_LOG_DIR
from tools.antigravity_verify_link import (
    AntigravityOAuthSession,
    check_cloudcode_status_by_access_token,
    inspect_antigravity_verify_page,
)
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
from tools.google_qr_sms.admin_live_verify import AdminLiveVerifyManager
from tools.google_qr_sms.auto_worker import (
    DEFAULT_AUTO_VERIFY_HK_MAX_ATTEMPTS,
    DEFAULT_AUTO_VERIFY_INTERVAL_SEC,
    DEFAULT_AUTO_VERIFY_MAX_NEW_CARDS,
    DEFAULT_AUTO_VERIFY_US_MAX_ATTEMPTS,
    AutoVerifyWorker,
)
from tools.google_qr_sms.key_store import (
    AUTO_VERIFY_SKIP_PRECHECK_STATUSES,
    DEFAULT_CHECKIN_PROFILE_BASE_DIR,
    DEFAULT_HK_PROXY_URL,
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
# 单次登记核验总时限 10 分钟（覆盖完整长链路），单步发呆交互上限 3 分钟（防 4 个发呆用户堵死整站槽位）
MAX_TASK_DURATION_SEC = 600.0
INTERACTION_TIMEOUT_SEC = 180.0
HEARTBEAT_TIMEOUT_SEC = 45.0
SUPPORT_CONTACT = f"售后 QQ：{SUPPORT_QQ}"

# 反重力已登录订单后台定时自动过验（随本服务同进程启停；检测到人脸双选项自动跳过写备注，仅实锤通过才改状态）
AUTO_VERIFY_ENABLED = True
# 双阶段自动过验策略：先走香港 7892 低成本通道最多 3 次，均未通过（或香港通道不可用）再自动切美区 7891 租号发信最多 2 次
AUTO_VERIFY_EXECUTOR = "aipax"
AUTO_VERIFY_HK_PROXY: Optional[str] = DEFAULT_HK_PROXY_URL     # 自由猫香港专用副端口 7892
AUTO_VERIFY_HK_MAX_ATTEMPTS = DEFAULT_AUTO_VERIFY_HK_MAX_ATTEMPTS  # 香港低成本最多尝试 3 次
AUTO_VERIFY_FALLBACK_EXECUTOR = "textverified"
AUTO_VERIFY_FALLBACK_PROXY: Optional[str] = PROXY              # 美区兜底固定走自由猫 7891 美国节点
AUTO_VERIFY_US_MAX_ATTEMPTS = DEFAULT_AUTO_VERIFY_US_MAX_ATTEMPTS  # 美区租号发信兜底最多尝试 2 次
AUTO_VERIFY_INTERVAL_SEC = DEFAULT_AUTO_VERIFY_INTERVAL_SEC    # 每 60 秒扫描一次
AUTO_VERIFY_MAX_ATTEMPTS = AUTO_VERIFY_HK_MAX_ATTEMPTS + AUTO_VERIFY_US_MAX_ATTEMPTS
AUTO_VERIFY_MAX_NEW_CARDS = DEFAULT_AUTO_VERIFY_MAX_NEW_CARDS  # 美区兜底单账号累计最多新租 1 张卡

# 前台客户交互全链路留痕账本（每笔提交落盘 1 条脱敏结构化记录，便于次日复盘交互卡点与异常率）
DEFAULT_CHECKIN_INTAKE_AUDIT_PATH = DEFAULT_LOG_DIR / "checkin_intake_audit.jsonl"
_INTAKE_AUDIT_LOCK = threading.Lock()

# 登录成功后自动触发同会话反重力 OAuth 授权并把长期凭证（RT）绑定保存到当前卡密：
# 若授权阶段触发 2FA/弹窗/确认，直接复用当前前端交互通道让用户当场完成，彻底消除后台二次授权拦截
ANTIGRAVITY_OAUTH_ON_LOGIN_ENABLED = True

# 登录阶段遇到扫码（可切手机）或自由输手机号页时，对所有订单统一调用线上接码服务自动过掉登录验证
AUTO_LOGIN_SMS_FALLBACK_ENABLED = True
# 登录阶段自动接码落态开关：
# 生产开启 ANTIGRAVITY_OAUTH_ON_LOGIN_ENABLED=True 时，普通登录成功不会提前标通过；
# 仅当「接码通过且 Google 直接提示账号已停用/锁定 + 截图确证露出客户邮箱」这一确定性终态时，
# 自动将前台状态标为「验证已通过 · 账号被封」并附带客户截图（缺邮箱图则仍保守保留待人工）。
AUTO_LOGIN_SMS_AUTO_UPDATE_STATUS = True
ONLINE_SMS_SERVICE_BASE_URL = DEFAULT_ONLINE_SMS_BASE_URL
ONLINE_SMS_CODES_PATH = DEFAULT_ONLINE_SMS_CODES_PATH
ONLINE_SMS_MAX_ATTEMPTS = 5
ONLINE_SMS_WAIT_TIMEOUT_SEC = DEFAULT_SMS_WAIT_TIMEOUT_SEC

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


class AdminLiveActionRequest(BaseModel):
    type: str
    x: Optional[float] = None
    y: Optional[float] = None
    dy: Optional[float] = None
    text: str = ""
    key: str = ""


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
    """在登录引擎执行期间暂存终态，交由业务包装器按 `error_tag` 统一产出单一终态，避免先闪红再变绿；同时轻量统计交互节点。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._defer_terminal = False
        self._entry_mode = ""
        self._error_tag = ""
        self._interaction_counts: Dict[str, int] = {}
        self._state_timeline: List[str] = []
        self._last_recorded_state = ""

    def begin_runner_scope(self) -> None:
        with self._lock:
            self._defer_terminal = True

    def end_runner_scope(self) -> None:
        with self._lock:
            self._defer_terminal = False

    def _track_state_locked(self, state: str) -> None:
        st = str(state or "").strip()
        if not st:
            return
        if st != self._last_recorded_state:
            self._last_recorded_state = st
            if len(self._state_timeline) < 30:
                self._state_timeline.append(st)
            if st.startswith("need_"):
                self._interaction_counts[st] = self._interaction_counts.get(st, 0) + 1

    def interaction_summary(self) -> Tuple[Dict[str, int], List[str]]:
        with self._lock:
            return dict(self._interaction_counts), list(self._state_timeline)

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
        with self._lock:
            self._track_state_locked(state)
            if state in ("success", "failed") and self._defer_terminal and not self.timed_out:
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


class _CheckinOAuthProbeSession:
    """薄适配层：把 `AntigravityOAuthSession`、RT 重试换码、1 秒接口体检与验证页预检解耦组合，供登录引擎透明调用。"""

    def __init__(
        self,
        oauth_sess: Any,
        *,
        store: CheckinKeyStore,
        access_key: str,
        email: str,
        proxy: Optional[str],
        enable_verify_probe: bool = True,
        cloudcode_checker: Callable[[str, Optional[str]], Tuple[str, str, str]] = check_cloudcode_status_by_access_token,
        page_inspector: Callable[[Any], Tuple[str, str]] = inspect_antigravity_verify_page,
    ) -> None:
        self._oauth = oauth_sess
        self._store = store
        self._access_key = str(access_key or "").strip()
        self._email = str(email or "").strip()
        self._proxy = proxy
        self._enable_verify_probe = bool(enable_verify_probe)
        self._cloudcode_checker = cloudcode_checker
        self._page_inspector = page_inspector
        self._oauth_done = False
        self.exchange_attempted = False
        self.oauth_tok: Optional[Dict[str, Any]] = None
        self.exchange_error: str = ""
        self.rt_saved = False
        self.precheck_status = ""

    @property
    def auth_url(self) -> str:
        return str(getattr(self._oauth, "auth_url", "") or "")

    @property
    def callback_url_pattern(self) -> str:
        return str(getattr(self._oauth, "callback_url_pattern", "") or "")

    @property
    def callback_error(self) -> str:
        return str(getattr(self._oauth, "callback_error", "") or "")

    def record_callback_url(self, url: str) -> bool:
        matched = bool(self._oauth.record_callback_url(url))
        if matched and bool(self._oauth.is_done()):
            self._oauth_done = True
        return matched

    def is_done(self) -> bool:
        if self._oauth_done:
            return True
        if bool(self._oauth.is_done()):
            self._oauth_done = True
            return True
        return False

    def exchange_tokens_once(self, *, deadline_mono: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """确保单次会话只换取一次 Token（带 3 次瞬态网络自动重试），拿到 RT 立即落库，未下发 RT 显式留痕。"""
        if self.exchange_attempted:
            return self.oauth_tok
        self.exchange_attempted = True
        ex_fn = getattr(self._oauth, "exchange_tokens", None)
        if not callable(ex_fn):
            return None
        try:
            ex_kwargs: Dict[str, Any] = {"proxy": self._proxy}
            if _runner_accepts_param(ex_fn, "max_retries"):
                ex_kwargs["max_retries"] = 3
            if deadline_mono is not None and _runner_accepts_param(ex_fn, "deadline_mono"):
                ex_kwargs["deadline_mono"] = deadline_mono
            tok = ex_fn(**ex_kwargs)
        except Exception as exc:
            self.exchange_error = f"{type(exc).__name__}: {exc}"
            checkin_audit_logger.warning(
                f"[AntigravityOAuth/换码失败] key={self._access_key or '-'} | email={self._email} | {self.exchange_error}"
            )
            return None
        self.oauth_tok = tok if isinstance(tok, dict) else None
        if self.oauth_tok and self._access_key:
            rt_val = str(self.oauth_tok.get("refresh_token") or "").strip()
            if rt_val:
                self._store.save_antigravity_rt(self._access_key, rt_val)
                self.rt_saved = True
            else:
                ts = datetime.now(tz=TZ_CN).strftime("%m-%d %H:%M")
                self.precheck_status = "oauth_no_rt"
                self._store.save_ag_precheck_status(
                    self._access_key,
                    "oauth_no_rt",
                    note_line=f"[预检 {ts}] 授权完成但 Google 未下发 RT（长期凭证），后台已标记「无RT(未下发)」。",
                )
                checkin_audit_logger.warning(
                    f"[AntigravityOAuth/无RT] key={self._access_key} | email={self._email} | 授权成功但 Google 未下发 refresh_token"
                )
        return self.oauth_tok

    def resolve_next_probe_url(self, *, deadline_mono: Optional[float] = None) -> str:
        """OAuth 回调后由登录引擎调用：立刻换取保存 RT + 1 秒查反重力接口；仅在需验证时返回验证入口链接。"""
        if not self.is_done() or self.callback_error:
            return ""
        tok = self.exchange_tokens_once(deadline_mono=deadline_mono)
        if not tok or not self._enable_verify_probe:
            return ""
        access_token = str(tok.get("access_token") or "").strip()
        if not access_token:
            return ""
        ts = datetime.now(tz=TZ_CN).strftime("%m-%d %H:%M")
        try:
            api_state, validation_url, detail = self._cloudcode_checker(access_token, self._proxy)
        except Exception as exc:
            self.precheck_status = "precheck_error"
            if self._access_key:
                self._store.save_ag_precheck_status(
                    self._access_key,
                    "precheck_error",
                    note_line=f"[预检 {ts}] 反重力接口预检异常（{type(exc).__name__}），已保留登录态与 RT。",
                )
            checkin_audit_logger.warning(
                f"[AntigravityPrecheck/接口异常] key={self._access_key or '-'} | email={self._email} | {type(exc).__name__}: {exc}"
            )
            return ""

        if api_state == "ok":
            self.precheck_status = "no_verification_needed"
            if self._access_key:
                self._store.save_ag_precheck_status(
                    self._access_key,
                    "no_verification_needed",
                    note_line=f"[预检 {ts}] 反重力接口检测无需验证（正常可用）。",
                )
            return ""
        if api_state == "forbidden":
            self.precheck_status = "forbidden"
            if self._access_key:
                self._store.save_ag_precheck_status(
                    self._access_key,
                    "forbidden",
                    note_line=f"[预检 {ts}] 反重力接口返回账号受限/无权：{str(detail or '')[:120]}",
                )
            return ""
        if api_state == "validation_required" and str(validation_url or "").strip():
            return str(validation_url).strip()
        self.precheck_status = "precheck_error"
        if self._access_key:
            self._store.save_ag_precheck_status(
                self._access_key,
                "precheck_error",
                note_line=f"[预检 {ts}] 反重力接口预检返回异常（{api_state}: {str(detail or '')[:100]}），已保留登录态与 RT。",
            )
        return ""

    def inspect_verify_probe_page(self, page: Any) -> Tuple[str, str]:
        return self._page_inspector(page)

    def record_verify_probe_outcome(self, status: str, detail: str, shot_path: str = "") -> None:
        clean_st = str(status or "").strip().lower()
        if not clean_st:
            return
        self.precheck_status = clean_st
        if not self._access_key:
            return
        ts = datetime.now(tz=TZ_CN).strftime("%m-%d %H:%M")
        shot_name = Path(shot_path).name if str(shot_path or "").strip() else ""
        shot_hint = f"（截图：{shot_name}）" if shot_name else ""
        label_map = {
            "face_ready": "已直达反重力扫脸/一验选择页（未发短信）",
            "qr_ready": "已直达反重力扫码验证页（未发短信）",
            "already_verified": "打开验证页后直接通过验证",
            "disabled": "验证页显示账号/服务已停用",
            "probe_blocked": "验证入口页预检未到达终点",
        }
        summary = label_map.get(clean_st, clean_st)
        extra = f"：{str(detail or '')[:100]}" if str(detail or "").strip() else ""
        self._store.save_ag_precheck_status(
            self._access_key,
            clean_st,
            note_line=f"[预检 {ts}] {summary}{extra}{shot_hint}",
        )


def _append_intake_audit_record(
    path: Optional[Path],
    record: Mapping[str, Any],
    *,
    is_default_path: bool = True,
) -> None:
    """追加 1 条脱敏的前台客户交互留痕记录（严禁含密码、2FA 密钥或 RT 原文）。"""
    if path is None:
        return
    if is_default_path and is_file_logging_disabled():
        return
    line = json.dumps(dict(record), ensure_ascii=False) + "\n"
    with _INTAKE_AUDIT_LOCK:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass


def _build_verify_intake_runner(
    base_runner: Callable[..., Any],
    store: CheckinKeyStore,
    *,
    antigravity_oauth_enabled: bool = ANTIGRAVITY_OAUTH_ON_LOGIN_ENABLED,
    oauth_session_factory: Optional[Callable[..., Any]] = None,
    antigravity_verify_probe_enabled: bool = True,
    cloudcode_checker: Callable[[str, Optional[str]], Tuple[str, str, str]] = check_cloudcode_status_by_access_token,
    verify_page_inspector: Callable[[Any], Tuple[str, str]] = inspect_antigravity_verify_page,
    login_sms_fallback_enabled: bool = False,
    login_sms_auto_update_status: bool = AUTO_LOGIN_SMS_AUTO_UPDATE_STATUS,
    login_sms_provider: Optional[Any] = None,
    login_sms_max_attempts: int = ONLINE_SMS_MAX_ATTEMPTS,
    login_sms_wait_timeout_sec: float = ONLINE_SMS_WAIT_TIMEOUT_SEC,
    intake_audit_path: Optional[Path | str] = None,
) -> Callable[..., Any]:
    """业务边界适配器：统一前台登录接码、全量同会话反重力 OAuth 拿 RT、验证页直达预检与全节点留证。"""
    resolved_audit_is_default = intake_audit_path is None
    resolved_audit_path: Optional[Path] = (
        DEFAULT_CHECKIN_INTAKE_AUDIT_PATH
        if intake_audit_path is None
        else (Path(intake_audit_path) if str(intake_audit_path).strip() else None)
    )
    accepts_max_duration = _runner_accepts_param(base_runner, "max_task_duration_sec")
    accepts_issue_desc = _runner_accepts_param(base_runner, "issue_desc", allow_var_keyword=False)
    accepts_qr_sms = _runner_accepts_param(base_runner, "qr_sms_fallback_provider")
    accepts_qr_handoff = _runner_accepts_param(base_runner, "on_qr_handoff")
    accepts_qr_complete = _runner_accepts_param(base_runner, "on_qr_sms_complete")
    accepts_wait_frontend = _runner_accepts_param(base_runner, "wait_frontend_during_qr_sms", allow_var_keyword=False)
    accepts_require_full_totp = _runner_accepts_param(base_runner, "require_full_totp_secret", allow_var_keyword=False)
    accepts_totp_captured = _runner_accepts_param(base_runner, "on_totp_secret_captured", allow_var_keyword=False)
    accepts_evidence_cb = _runner_accepts_param(base_runner, "on_evidence_screenshot", allow_var_keyword=False)
    accepts_post_login_oauth = _runner_accepts_param(base_runner, "post_login_oauth", allow_var_keyword=False)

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

        t0_intake = time.monotonic()
        handed_off_to_bg = False
        bg_handoff_mode = ""
        qr_sms_verified_disabled = False
        totp_captured_live = False
        sms_audit: Dict[str, Any] = {
            "attempted": False,
            "ok": False,
            "status": "",
            "attempts_used": 0,
            "has_email_shot": False,
        }
        recorded_evidence_stages: set[str] = set()
        recorded_evidence_order: List[str] = []

        def _handle_evidence_screenshot(stage: str, label: str, shot_path: str) -> None:
            if not clean_access_key or not str(shot_path or "").strip():
                return
            shot_p = Path(str(shot_path).strip())
            if not shot_p.is_file():
                return
            try:
                img_bytes = shot_p.read_bytes()
            except OSError:
                return
            if store.append_evidence_screenshot(
                clean_access_key,
                stage=stage,
                label=label,
                image_bytes=img_bytes,
            ) is not None:
                st_clean = str(stage or "")
                recorded_evidence_stages.add(st_clean)
                if st_clean and st_clean not in recorded_evidence_order:
                    recorded_evidence_order.append(st_clean)

        def _handle_qr_handoff(pdir: str, qr_shot: str, handoff_mode: str = "qr_verify") -> None:
            nonlocal handed_off_to_bg, bg_handoff_mode
            handed_off_to_bg = True
            eff_mode = handoff_mode if handoff_mode in HANDOFF_ERROR_TAGS else "qr_verify"
            bg_handoff_mode = eff_mode
            queue_msg = store.build_queue_message(ensure_email_included=email)
            if isinstance(ctrl, VerifyIntakeController):
                ctrl.emit_terminal(
                    "success",
                    queue_msg,
                    profile_dir=pdir,
                    screenshot_path=qr_shot,
                    entry_mode=eff_mode,
                )
            if callable(on_background_handoff):
                on_background_handoff(eff_mode, queue_msg, qr_shot)

        def _handle_qr_sms_complete(outcome: Dict[str, Any]) -> None:
            """登录自动接码记账（与后台定时过验完全解耦）：只写备注、按需升级登录态，绝不碰 auto_status / auto_attempts。"""
            nonlocal qr_sms_verified_disabled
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
            sms_audit["attempted"] = True
            sms_audit["ok"] = ok_flag
            sms_audit["status"] = str(outcome.get("status") or "").strip()
            sms_audit["attempts_used"] = used_cnt
            sms_audit["has_email_shot"] = has_email

            shot_bytes: Optional[bytes] = None
            if shot_str:
                shot_p = Path(shot_str)
                if shot_p.is_file():
                    try:
                        shot_bytes = shot_p.read_bytes()
                    except OSError:
                        shot_bytes = None
            proof_bytes: Optional[bytes] = shot_bytes if (ok_flag and has_email and shot_bytes) else None
            outcome_status = str(outcome.get("status") or "").strip()

            # 若上游未通过 on_evidence_screenshot 写入该节点图，补存一份进证据相册（绝不双写）
            sms_stage = (
                "login_sms_disabled"
                if (ok_flag and outcome_status == "verified_disabled")
                else ("login_sms_verified" if ok_flag else "login_sms_failed")
            )
            if shot_bytes and sms_stage not in recorded_evidence_stages:
                sms_label = (
                    "接码通过·账号已停用"
                    if sms_stage == "login_sms_disabled"
                    else ("接码登录成功" if sms_stage == "login_sms_verified" else "登录接码未通过")
                )
                if store.append_evidence_screenshot(
                    clean_access_key,
                    stage=sms_stage,
                    label=sms_label,
                    image_bytes=shot_bytes,
                ) is not None:
                    recorded_evidence_stages.add(sms_stage)

            # 仅在未开启后续反重力流程，或账号已停用（且截图确证露出客户邮箱）时才允许登录接码自动改前台状态
            can_auto_approve = bool(
                login_sms_auto_update_status
                and proof_bytes is not None
                and (not antigravity_oauth_enabled or outcome_status == "verified_disabled")
            )

            if ok_flag and outcome_status == "verified_disabled":
                qr_sms_verified_disabled = True
                if can_auto_approve:
                    note_line = (
                        f"[登录自动接码 {ts}] 第 {used_cnt}/{max_cnt} 次通过线上短信验证，登录后 Google 提示账号已停用/锁定"
                        f"（卡密 {code_mask}，{phone_tail}），已保留带客户邮箱截图{shot_hint}，"
                        "已自动更新前台状态为「验证已通过 · 账号被封」。"
                    )
                elif has_email and proof_bytes:
                    note_line = (
                        f"[登录自动接码 {ts}] ✅ 第 {used_cnt}/{max_cnt} 次通过线上短信验证，登录后 Google 提示账号已停用/锁定"
                        f"（卡密 {code_mask}，{phone_tail}），已保留带客户邮箱截图{shot_hint}。"
                    )
                else:
                    miss_desc = "但截图保存失败未能落盘" if (has_email and not proof_bytes) else f"但未能确认截图内露出客户邮箱{shot_hint}"
                    note_line = (
                        f"[登录自动接码 {ts}] 第 {used_cnt}/{max_cnt} 次短信验证已通过且页面提示账号已停用/锁定"
                        f"（卡密 {code_mask}，{phone_tail}），{miss_desc}。"
                    )
                store.record_login_sms_result(
                    clean_access_key,
                    note_line=note_line,
                    upgrade_entry_mode="verified_disabled" if handed_off_to_bg else "",
                    mark_approved=can_auto_approve,
                    target_review_status=REVIEW_STATUS_VERIFIED_DISABLED,
                    review_image_bytes=proof_bytes if can_auto_approve else None,
                )
            elif ok_flag:
                if can_auto_approve:
                    note_line = (
                        f"[登录自动接码 {ts}] 第 {used_cnt}/{max_cnt} 次通过线上短信自动验证登录成功"
                        f"（卡密 {code_mask}，{phone_tail}），已确认截图露出客户邮箱{shot_hint}，"
                        "已自动更新前台状态为「验证已通过」。"
                    )
                elif has_email and proof_bytes:
                    note_line = (
                        f"[登录自动接码 {ts}] ✅ 第 {used_cnt}/{max_cnt} 次通过线上短信自动验证登录成功"
                        f"（卡密 {code_mask}，{phone_tail}），已确认截图露出客户邮箱{shot_hint}。"
                    )
                else:
                    miss_desc = (
                        "但已确认露出客户邮箱，仅截图保存超时未能落盘"
                        if (has_email and not proof_bytes)
                        else f"但未能确认截图内露出客户邮箱{shot_hint}"
                    )
                    note_line = (
                        f"[登录自动接码 {ts}] 第 {used_cnt}/{max_cnt} 次短信验证已登录成功"
                        f"（卡密 {code_mask}，{phone_tail}），{miss_desc}。"
                    )
                store.record_login_sms_result(
                    clean_access_key,
                    note_line=note_line,
                    upgrade_entry_mode="logged_in" if handed_off_to_bg else "",
                    mark_approved=can_auto_approve,
                    review_image_bytes=proof_bytes if can_auto_approve else None,
                )
            else:
                note_line = (
                    f"[登录自动接码 {ts}] 未通过：{detail or outcome.get('status') or '失败'}"
                    f"{shot_hint}，已保留待人工处理。"
                )
                store.record_login_sms_result(
                    clean_access_key,
                    note_line=note_line,
                )

        def _handle_totp_captured(sec: str) -> None:
            nonlocal totp_captured_live
            totp_captured_live = True
            if clean_access_key:
                store.update_totp_secret(clean_access_key, sec)

        if accepts_require_full_totp:
            call_kwargs["require_full_totp_secret"] = True
        if accepts_totp_captured and clean_access_key:
            call_kwargs["on_totp_secret_captured"] = _handle_totp_captured
        if accepts_evidence_cb:
            call_kwargs["on_evidence_screenshot"] = _handle_evidence_screenshot

        # 统一对所有订单启用登录阶段自动接码（不依赖客户勾选的问题类型），客户留在本页等待并在通过后继续拿 RT
        if (
            login_sms_fallback_enabled
            and accepts_qr_sms
            and login_sms_provider is not None
        ):
            rem_fn = getattr(login_sms_provider, "count_remaining_codes", None)
            rem_codes = rem_fn() if callable(rem_fn) else 1
            if rem_codes > 0:
                call_kwargs["qr_sms_fallback_provider"] = login_sms_provider
                if _runner_accepts_param(base_runner, "qr_sms_max_attempts"):
                    call_kwargs["qr_sms_max_attempts"] = max(1, int(login_sms_max_attempts))
                if _runner_accepts_param(base_runner, "qr_sms_wait_timeout_sec"):
                    call_kwargs["qr_sms_wait_timeout_sec"] = max(10.0, float(login_sms_wait_timeout_sec))
                if accepts_wait_frontend:
                    call_kwargs["wait_frontend_during_qr_sms"] = True
                if accepts_qr_handoff:
                    call_kwargs["on_qr_handoff"] = _handle_qr_handoff
                if accepts_qr_complete:
                    call_kwargs["on_qr_sms_complete"] = _handle_qr_sms_complete
            else:
                checkin_audit_logger.warning(
                    f"[LoginSmsFallback/跳过] 本地短信卡密池为空，本次按常规扫码入队 | email={email}"
                )

        oauth_probe: Optional[_CheckinOAuthProbeSession] = None
        oauth_fail_tag = ""
        oauth_fail_msg = ""

        def _write_intake_audit(
            *,
            final_result: str,
            entry_mode: str = "",
            error_tag: str = "",
            message: str = "",
            shot_path: str = "",
        ) -> None:
            interactions, timeline = (
                ctrl.interaction_summary()
                if isinstance(ctrl, VerifyIntakeController)
                else ({}, [])
            )
            rt_saved_flag = bool(oauth_probe and oauth_probe.rt_saved)
            oauth_done_flag = bool(oauth_probe and (oauth_probe.is_done() or oauth_probe.rt_saved))
            precheck_st = str(oauth_probe.precheck_status or "") if oauth_probe is not None else ""
            if sms_audit["attempted"]:
                login_mode = "auto_sms"
            elif "login_reused" in recorded_evidence_stages:
                login_mode = "reused"
            elif "login_self_ok" in recorded_evidence_stages or entry_mode == "logged_in":
                login_mode = "self_login"
            else:
                login_mode = ""
            anomalies: List[str] = []
            if final_result == "timeout":
                anomalies.append("task_timeout")
            elif final_result == "cancelled":
                anomalies.append("client_cancelled")
            if handed_off_to_bg:
                anomalies.append("detached_to_bg")
            if entry_mode == "logged_in" and antigravity_oauth_enabled and not rt_saved_flag:
                anomalies.append("logged_in_without_rt")
            if precheck_st in ("oauth_no_rt", "precheck_error", "probe_blocked"):
                anomalies.append(precheck_st)
            if sms_audit["attempted"] and not sms_audit["ok"]:
                anomalies.append("login_sms_failed")
            if oauth_fail_tag:
                anomalies.append(oauth_fail_tag)
            _append_intake_audit_record(
                resolved_audit_path,
                {
                    "ts": datetime.now(tz=TZ_CN).strftime("%Y-%m-%d %H:%M:%S"),
                    "access_key": clean_access_key,
                    "email": email,
                    "issue_desc": clean_issue_desc,
                    "had_initial_totp": bool(str(call_kwargs.get("totp_secret") or "").strip()),
                    "totp_captured_live": bool(totp_captured_live),
                    "final_result": final_result,
                    "entry_mode": entry_mode,
                    "login_mode": login_mode,
                    "error_tag": error_tag,
                    "message": str(message or "")[:160],
                    "handed_off_to_bg": bool(handed_off_to_bg),
                    "login_sms": dict(sms_audit),
                    "oauth_enabled": bool(antigravity_oauth_enabled),
                    "oauth_done": oauth_done_flag,
                    "rt_saved": rt_saved_flag,
                    "ag_precheck_status": precheck_st,
                    "interactions": interactions,
                    "state_timeline": timeline,
                    "evidence_stages": list(recorded_evidence_order),
                    "screenshot": Path(str(shot_path)).name if str(shot_path or "").strip() else "",
                    "anomalies": anomalies,
                    "duration_sec": round(max(0.0, time.monotonic() - t0_intake), 2),
                },
                is_default_path=resolved_audit_is_default,
            )

        def _append_no_action_reminder_if_needed(precheck_st: str) -> None:
            """当登录阶段未触发我方自动接码、且后台也不会再自动过验时，显式写入未过验提醒，避免人工误判为已处理完成。"""
            if not clean_access_key or sms_audit["attempted"]:
                return
            clean_st = str(precheck_st or "").strip().lower()
            if clean_st and clean_st not in AUTO_VERIFY_SKIP_PRECHECK_STATUSES:
                return
            ts = datetime.now(tz=TZ_CN).strftime("%m-%d %H:%M")
            login_fact = (
                "直接复用已有登录态（未重新验证、我方未接码）"
                if "login_reused" in recorded_evidence_stages
                else "客户自行完成登录（未触发登录扫码/我方未接码）"
            )
            if clean_st in AUTO_VERIFY_SKIP_PRECHECK_STATUSES:
                note_line = (
                    f"[未过验提醒 {ts}] 本单登录阶段{login_fact}，且后台自动过验已按预检结果跳过"
                    "——我方尚未替客户执行任何过验操作，请勿误判为已处理，需人工核实。"
                )
            else:
                note_line = (
                    f"[未过验提醒 {ts}] 本单登录阶段{login_fact}"
                    "——我方尚未替客户执行任何过验操作，请勿误判为已处理，需人工核实。"
                )
            store.save_ag_precheck_status(clean_access_key, "", note_line=note_line)

        if isinstance(ctrl, VerifyIntakeController):
            ctrl.begin_runner_scope()
        try:
            with ExitStack() as stack:
                if antigravity_oauth_enabled and accepts_post_login_oauth:
                    sess_factory = oauth_session_factory or AntigravityOAuthSession
                    try:
                        raw_oauth_sess = stack.enter_context(sess_factory(email=email, force_consent=True))
                        oauth_probe = _CheckinOAuthProbeSession(
                            raw_oauth_sess,
                            store=store,
                            access_key=clean_access_key,
                            email=email,
                            proxy=call_kwargs.get("proxy"),
                            enable_verify_probe=bool(antigravity_verify_probe_enabled),
                            cloudcode_checker=cloudcode_checker,
                            page_inspector=verify_page_inspector,
                        )
                        call_kwargs["post_login_oauth"] = oauth_probe
                    except Exception as exc:
                        checkin_audit_logger.warning(
                            f"[AntigravityOAuth/初始化失败] key={clean_access_key or '-'} | email={email} | {type(exc).__name__}: {exc}"
                        )
                        fail_msg = "授权服务凭据暂未配置或启动失败，请联系售后处理"
                        if isinstance(ctrl, VerifyIntakeController):
                            ctrl.emit_terminal("failed", fail_msg, error_tag="oauth_config_error")
                        _write_intake_audit(
                            final_result="failed",
                            error_tag="oauth_config_error",
                            message=fail_msg,
                        )
                        return GoogleLoginResult(False, fail_msg, "", error_tag="oauth_config_error")

                res = base_runner(**call_kwargs)

                # 登录成功且启用了同会话反重力 OAuth：校验授权回调并确保 RT 已换取落库（已换过则直接复用结果）
                if (
                    not handed_off_to_bg
                    and isinstance(res, GoogleLoginResult)
                    and res.success
                    and oauth_probe is not None
                ):
                    cb_err = oauth_probe.callback_error.strip()
                    if cb_err:
                        if "access_denied" in cb_err.lower():
                            oauth_fail_tag = "oauth_denied"
                            oauth_fail_msg = "您取消了授权确认，请重新提交并点击「继续 / 允许」完成登记"
                        else:
                            oauth_fail_tag = "oauth_callback_error"
                            oauth_fail_msg = f"授权确认未完成（{cb_err}），请重新提交重试"
                    elif not oauth_probe.is_done():
                        oauth_fail_tag = "oauth_incomplete"
                        oauth_fail_msg = "账号已登录，但未能完成授权确认，请重新提交重试（无需重新输入密码）"
                    else:
                        tok = oauth_probe.exchange_tokens_once()
                        if tok is None:
                            oauth_fail_tag = "oauth_exchange_failed"
                            oauth_fail_msg = "授权确认已完成，但换取凭证时网络波动，请重新提交重试"
        except Exception as exc:
            _write_intake_audit(
                final_result="exception",
                error_tag=type(exc).__name__,
                message=str(exc),
            )
            raise
        finally:
            if isinstance(ctrl, VerifyIntakeController):
                ctrl.end_runner_scope()

        if handed_off_to_bg:
            bg_entry = (
                "verified_disabled"
                if qr_sms_verified_disabled
                else ("logged_in" if sms_audit["ok"] else (bg_handoff_mode or "qr_verify"))
            )
            _write_intake_audit(
                final_result="detached_bg",
                entry_mode=bg_entry,
                error_tag=str(getattr(res, "error_tag", "") or ""),
                message=str(getattr(res, "message", "") or ""),
                shot_path=str(getattr(res, "screenshot_path", "") or ""),
            )
            return res

        if not isinstance(res, GoogleLoginResult):
            return res

        tag = str(getattr(res, "error_tag", "") or "").strip()
        is_timed_out = bool(ctrl and ctrl.is_timed_out())
        is_cancelled = bool(ctrl and ctrl.is_cancelled())

        if oauth_fail_tag and not is_timed_out and not is_cancelled:
            if isinstance(ctrl, VerifyIntakeController):
                ctrl.emit_terminal(
                    "failed",
                    oauth_fail_msg,
                    profile_dir=res.profile_dir,
                    screenshot_path=res.screenshot_path,
                    error_tag=oauth_fail_tag,
                )
            _write_intake_audit(
                final_result="failed",
                error_tag=oauth_fail_tag,
                message=oauth_fail_msg,
                shot_path=res.screenshot_path,
            )
            return GoogleLoginResult(
                False,
                oauth_fail_msg,
                res.profile_dir,
                res.screenshot_path,
                error_tag=oauth_fail_tag,
            )

        if res.success:
            if not is_timed_out:
                _append_no_action_reminder_if_needed(oauth_probe.precheck_status if oauth_probe is not None else "")
            queue_msg = store.build_queue_message(ensure_email_included=email)
            if isinstance(ctrl, VerifyIntakeController) and not is_timed_out:
                ctrl.emit_terminal(
                    "success",
                    queue_msg,
                    profile_dir=res.profile_dir,
                    screenshot_path=res.screenshot_path,
                    entry_mode="logged_in",
                )
            _write_intake_audit(
                final_result="timeout" if is_timed_out else "queued_logged_in",
                entry_mode="logged_in",
                error_tag="task_timeout" if is_timed_out else "",
                message=queue_msg,
                shot_path=res.screenshot_path,
            )
            return GoogleLoginResult(
                True,
                queue_msg,
                res.profile_dir,
                res.screenshot_path,
                error_tag="",
            )

        # 维度分离：谷歌已登录成功，但反重力 OAuth 授权页受阻 -> 保留 logged_in 绝不覆盖，独立记录无RT(授权受阻)
        if tag in ("oauth_qr_verify", "oauth_challenge_blocked") and not is_timed_out and not is_cancelled:
            if clean_access_key:
                ts = datetime.now(tz=TZ_CN).strftime("%m-%d %H:%M")
                block_desc = "触发扫码验证" if tag == "oauth_qr_verify" else "触发暂不支持的验证方式"
                store.save_ag_precheck_status(
                    clean_access_key,
                    "oauth_blocked",
                    note_line=f"[预检 {ts}] 谷歌已登录（有本地目录），但反重力授权确认阶段{block_desc}，暂未获取到 RT。",
                )
                _append_no_action_reminder_if_needed("oauth_blocked")
            if oauth_probe is not None and not oauth_probe.precheck_status:
                oauth_probe.precheck_status = "oauth_blocked"
            queue_msg = store.build_queue_message(ensure_email_included=email)
            if isinstance(ctrl, VerifyIntakeController):
                ctrl.emit_terminal(
                    "success",
                    queue_msg,
                    profile_dir=res.profile_dir,
                    screenshot_path=res.screenshot_path,
                    entry_mode="logged_in",
                )
            _write_intake_audit(
                final_result="queued_logged_in",
                entry_mode="logged_in",
                error_tag=tag,
                message=queue_msg,
                shot_path=res.screenshot_path,
            )
            return GoogleLoginResult(
                True,
                queue_msg,
                res.profile_dir,
                res.screenshot_path,
                error_tag="",
            )

        # 自动接码已验证通过，但登录后 Google 提示账号已停用/锁定 -> 使用独立标签 verified_disabled 绝不冒充 logged_in
        if tag == "account_disabled" and qr_sms_verified_disabled and not is_timed_out and not is_cancelled:
            queue_msg = store.build_queue_message(ensure_email_included=email)
            if isinstance(ctrl, VerifyIntakeController):
                ctrl.emit_terminal(
                    "success",
                    queue_msg,
                    profile_dir=res.profile_dir,
                    screenshot_path=res.screenshot_path,
                    entry_mode="verified_disabled",
                )
            _write_intake_audit(
                final_result="queued_verified_disabled",
                entry_mode="verified_disabled",
                error_tag="verified_disabled",
                message=queue_msg,
                shot_path=res.screenshot_path,
            )
            return GoogleLoginResult(
                True,
                queue_msg,
                res.profile_dir,
                res.screenshot_path,
                error_tag="verified_disabled",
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
            _write_intake_audit(
                final_result="queued_handoff",
                entry_mode=tag,
                error_tag=tag,
                message=queue_msg,
                shot_path=res.screenshot_path,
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
        _write_intake_audit(
            final_result="timeout" if (is_timed_out or tag == "task_timeout") else ("cancelled" if (is_cancelled or tag == "cancelled") else "failed"),
            error_tag="task_timeout" if is_timed_out else ("cancelled" if is_cancelled else tag),
            message=str(res.message or ""),
            shot_path=res.screenshot_path,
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
    antigravity_oauth_enabled: bool = ANTIGRAVITY_OAUTH_ON_LOGIN_ENABLED,
    oauth_session_factory: Optional[Callable[..., Any]] = None,
    antigravity_verify_probe_enabled: bool = True,
    cloudcode_checker: Callable[[str, Optional[str]], Tuple[str, str, str]] = check_cloudcode_status_by_access_token,
    verify_page_inspector: Callable[[Any], Tuple[str, str]] = inspect_antigravity_verify_page,
    login_sms_fallback_enabled: bool = AUTO_LOGIN_SMS_FALLBACK_ENABLED,
    login_sms_auto_update_status: bool = AUTO_LOGIN_SMS_AUTO_UPDATE_STATUS,
    login_sms_provider: Optional[Any] = None,
    login_sms_max_attempts: int = ONLINE_SMS_MAX_ATTEMPTS,
    login_sms_wait_timeout_sec: float = ONLINE_SMS_WAIT_TIMEOUT_SEC,
    intake_audit_path: Optional[Path | str] = None,
) -> LoginTaskManager:
    """构建绑定 CheckinKeyStore 与验证入队适配器的任务管理器。"""
    store = key_store or CheckinKeyStore()
    effective_sms_provider = login_sms_provider
    if login_sms_fallback_enabled and effective_sms_provider is None:
        effective_sms_provider = OnlineSmsPhoneProvider(
            codes_path=ONLINE_SMS_CODES_PATH,
            base_url=ONLINE_SMS_SERVICE_BASE_URL,
        )
    wrapped_runner = _build_verify_intake_runner(
        task_runner or login_google_account,
        store,
        antigravity_oauth_enabled=bool(antigravity_oauth_enabled),
        oauth_session_factory=oauth_session_factory,
        antigravity_verify_probe_enabled=bool(antigravity_verify_probe_enabled),
        cloudcode_checker=cloudcode_checker,
        verify_page_inspector=verify_page_inspector,
        login_sms_fallback_enabled=bool(login_sms_fallback_enabled),
        login_sms_auto_update_status=bool(login_sms_auto_update_status),
        login_sms_provider=effective_sms_provider,
        login_sms_max_attempts=login_sms_max_attempts,
        login_sms_wait_timeout_sec=login_sms_wait_timeout_sec,
        intake_audit_path=intake_audit_path,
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
    live_verify_manager: Optional[AdminLiveVerifyManager] = None,
) -> FastAPI:
    """仅本机 127.0.0.1 可访问的极简审核与凭证上传后台（与公网 8089 物理隔离，拒绝任何反代转发头）。"""
    store = key_store or CheckinKeyStore()
    live_mgr = live_verify_manager or AdminLiveVerifyManager(store=store, proxy=PROXY)
    if live_verify_manager is None:
        atexit.register(live_mgr.shutdown)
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

    @admin_app.get("/api/admin/orders/{access_key}/evidence/{item_id}")
    def admin_get_evidence_item(access_key: str, item_id: str) -> Response:
        img_pair = store.get_admin_evidence_item_bytes(access_key, item_id)
        if img_pair is None:
            raise HTTPException(status_code=404, detail="未找到该关键节点截图")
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

    @admin_app.post("/api/admin/orders/{access_key}/live-verify/start")
    def admin_start_live_verify(access_key: str) -> JSONResponse:
        try:
            snap = live_mgr.start_session(access_key)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        return JSONResponse(content={"ok": True, "live": snap}, headers={"Cache-Control": "no-store"})

    @admin_app.get("/api/admin/live-verify/state")
    def admin_get_live_verify_state() -> JSONResponse:
        return JSONResponse(
            content={"ok": True, "live": live_mgr.get_state()},
            headers={"Cache-Control": "no-store"},
        )

    @admin_app.post("/api/admin/live-verify/action")
    def admin_push_live_verify_action(req: AdminLiveActionRequest) -> JSONResponse:
        try:
            res = live_mgr.push_action(req.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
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
    if AUTO_LOGIN_SMS_FALLBACK_ENABLED:
        login_sms_provider = OnlineSmsPhoneProvider(
            codes_path=ONLINE_SMS_CODES_PATH,
            base_url=ONLINE_SMS_SERVICE_BASE_URL,
        )
    _console_log(
        f"[AntigravityOAuth] 登记登录后自动同会话授权获取 RT: {'已开启' if ANTIGRAVITY_OAUTH_ON_LOGIN_ENABLED else '已关闭'}"
    )
    if ANTIGRAVITY_OAUTH_ON_LOGIN_ENABLED:
        try:
            from tools.antigravity_verify_link import _load_oauth_client_credentials

            _load_oauth_client_credentials()
            _console_log("[AntigravityOAuth] OAuth 凭据自检通过")
        except Exception as exc:
            _console_log(f"[AntigravityOAuth/警告] {exc}")
    if AUTO_LOGIN_SMS_FALLBACK_ENABLED:
        status_mode_txt = (
            "自动改前台状态=开启"
            if AUTO_LOGIN_SMS_AUTO_UPDATE_STATUS
            else "自动改前台状态=关闭（观察期：正常保存截图与写备注，不改前台状态）"
        )
        _console_log(
            f"[LoginSmsFallback] 已开启：全量订单登录弹扫码/自由输手机号自动接码 | {status_mode_txt} | 服务={ONLINE_SMS_SERVICE_BASE_URL} "
            f"| 卡密池={ONLINE_SMS_CODES_PATH}（剩余 {login_sms_provider.count_remaining_codes() if login_sms_provider else 0} 张）"
            f" | 最多尝试 {ONLINE_SMS_MAX_ATTEMPTS} 次 | 单次等码 {ONLINE_SMS_WAIT_TIMEOUT_SEC:.0f}s"
        )
    else:
        _console_log(
            "[LoginSmsFallback] 默认关闭（AUTO_LOGIN_SMS_FALLBACK_ENABLED = False），"
            "登录弹扫码维持原入队流程"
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
            antigravity_oauth_enabled=ANTIGRAVITY_OAUTH_ON_LOGIN_ENABLED,
            login_sms_fallback_enabled=AUTO_LOGIN_SMS_FALLBACK_ENABLED,
            login_sms_auto_update_status=AUTO_LOGIN_SMS_AUTO_UPDATE_STATUS,
            login_sms_provider=login_sms_provider,
            login_sms_max_attempts=ONLINE_SMS_MAX_ATTEMPTS,
            login_sms_wait_timeout_sec=ONLINE_SMS_WAIT_TIMEOUT_SEC,
        )
    else:
        fallback_proxy = get_proxy_url()
        task_manager = create_checkin_task_manager(
            proxy=None,
            proxy_health_checker=make_cached_proxy_checker(fallback_proxy),
            antigravity_oauth_enabled=ANTIGRAVITY_OAUTH_ON_LOGIN_ENABLED,
            login_sms_fallback_enabled=AUTO_LOGIN_SMS_FALLBACK_ENABLED,
            login_sms_auto_update_status=AUTO_LOGIN_SMS_AUTO_UPDATE_STATUS,
            login_sms_provider=login_sms_provider,
            login_sms_max_attempts=ONLINE_SMS_MAX_ATTEMPTS,
            login_sms_wait_timeout_sec=ONLINE_SMS_WAIT_TIMEOUT_SEC,
        )

    run_app = create_checkin_app(task_manager)
    admin_store = task_manager.key_store if isinstance(task_manager.key_store, CheckinKeyStore) else CheckinKeyStore()
    admin_app = create_local_admin_app(admin_store)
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
        worker_us_proxy = AUTO_VERIFY_FALLBACK_PROXY if AUTO_VERIFY_FALLBACK_PROXY is not None else (PROXY if PROXY is not None else get_proxy_url())
        worker_hk_proxy = AUTO_VERIFY_HK_PROXY
        if worker_hk_proxy:
            hk_ok, hk_ms, hk_err = probe_proxy_connectivity(worker_hk_proxy, timeout_sec=6.0)
            if hk_ok:
                _console_log(f"[Proxy/HK] 香港专用端口 {worker_hk_proxy} 连通性自检通过 (Google 响应 {hk_ms}ms)")
            else:
                _console_log(f"[Proxy/HK 警告] 香港专用端口 {worker_hk_proxy} 暂未连通 ({hk_err})，自动过验遇阻时将自动切美区兜底")
        auto_worker = AutoVerifyWorker(
            admin_store,
            executor=AUTO_VERIFY_EXECUTOR,
            proxy=worker_hk_proxy,
            fallback_executor=AUTO_VERIFY_FALLBACK_EXECUTOR,
            fallback_proxy=worker_us_proxy,
            primary_max_attempts=AUTO_VERIFY_HK_MAX_ATTEMPTS,
            fallback_max_attempts=AUTO_VERIFY_US_MAX_ATTEMPTS,
            interval_sec=AUTO_VERIFY_INTERVAL_SEC,
            max_new_cards_per_order=AUTO_VERIFY_MAX_NEW_CARDS,
            show_browser=False,
        )
        auto_worker.start()
        _console_log(
            f"[google_qr_sms] 反重力自动过验定时任务已启动："
            f"香港主通道={AUTO_VERIFY_EXECUTOR}@{worker_hk_proxy}（最多 {AUTO_VERIFY_HK_MAX_ATTEMPTS} 次）"
            f" -> 美区兜底={AUTO_VERIFY_FALLBACK_EXECUTOR}@{worker_us_proxy}（最多 {AUTO_VERIFY_US_MAX_ATTEMPTS} 次，最多新租 {AUTO_VERIFY_MAX_NEW_CARDS} 张卡）"
            f" | 每 {AUTO_VERIFY_INTERVAL_SEC:.0f}s 扫描一次 | 人脸双选项自动跳过 | 全链路留痕落盘"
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
        if auto_worker is not None:
            auto_worker.stop(timeout=3.0)
        if login_sms_provider is not None:
            login_sms_provider.close()
        admin_server.should_exit = True
        admin_thread.join(timeout=3.0)
        tunnel.stop()
