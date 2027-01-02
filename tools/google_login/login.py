# -*- coding: utf-8 -*-
"""
精简可靠的 Google 账号安全登录与分账号持久化目录模块 (`google_login/login.py`)。

特性：
- 使用 Patchright + 本机正版 Chrome（默认后台 `--headless=new` 零窗口静默核验，零桌面焦点抢占；无脚本注入，拟真物理键鼠操作）
- 每个账号使用独立目录持久化保存登录态（默认 `W:\\temp\\google_accounts\\<账号目录>`）
- 遇到验证码、密码错误、风控拦截或异常时，仅保存 PNG 截图并返回清晰中文原因
- 支持通过 `LoginInteractionController` 对接前端白名单交互（人机画面点击 / 绑定手机号 / 短信验证码）
"""
import base64
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
import inspect
import os
from pathlib import Path
import queue
import random
import re
import sys
import threading
import time
from typing import Any, Callable, Dict, FrozenSet, Iterator, List, Optional, Sequence, Set, Tuple, Union
from urllib.parse import urlparse

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from patchright.sync_api import sync_playwright

from core.config_loader import get_proxy_url
from core.logging_utils import setup_logger
from core.paths import (
    DEFAULT_LOG_DIR,
    DEFAULT_SESSION_ROOT,
    resolve_cross_platform_path,
)
from tools._browser_lock import USER_DATA_LOCK_TIMEOUT_SEC, _user_data_dir_lock
from tools.google_login.totp import extract_direct_totp_code, normalize_totp_secret, resolve_totp_code

_LOGIN_LOG_APP_NAME = os.environ.get("GOOGLE_LOGIN_LOG_NAME", "").strip() or "google_login"
logger = setup_logger(app_name=_LOGIN_LOG_APP_NAME)

GOOGLE_VERIFY_URL = "https://myaccount.google.com/personal-info"
GOOGLE_LOGIN_URL = (
    "https://accounts.google.com/ServiceLogin"
    "?continue=https%3A%2F%2Fmyaccount.google.com%2Fpersonal-info"
)
DEFAULT_PROFILE_BASE_DIR = r"W:\temp\google_accounts"
_LOGIN_SCREENSHOT_DIR_NAME = (
    os.environ.get("GOOGLE_LOGIN_SCREENSHOT_DIR_NAME", "").strip() or "google_login_screenshots"
)
SCREENSHOT_DIR = DEFAULT_LOG_DIR / _LOGIN_SCREENSHOT_DIR_NAME

_AUTH_COOKIE_NAMES = frozenset(
    {"SID", "HSID", "SSID", "SAPISID", "__Secure-1PSID", "__Secure-3PSID"}
)
_CORE_SID_COOKIES = frozenset({"SID", "__Secure-1PSID", "__Secure-3PSID"})
_AUTH_COOKIE_DOMAINS = frozenset({"google.com", "accounts.google.com", "myaccount.google.com"})
# Google 短信核验 (/challenge/iap/verify) 通过后常见只下发 myaccount.google.com 的 OSID/__Secure-OSID
# （部分节点还将 SID 落在区域 ccTLD 如 .google.com.ar 而非 .google.com），需单独识别以防误判短信失败。
_MYACCOUNT_OSID_COOKIES = frozenset({"OSID", "__Secure-OSID"})
_MYACCOUNT_OSID_DOMAINS = frozenset({"myaccount.google.com"})
# myaccount.google.com 下需排除的非已登录终态路径：
# - /intro: 未登录落地页
# - /verification/: 登录后自拍/安全引导页（如 /verification/selfie/precollection），需先点“Not now”跳过
# - /accounts/: SetOSID 等跳转中间端点
_MYACCOUNT_NON_LOGGED_IN_PREFIXES = ("/intro", "/verification/", "/accounts/")
_EMAIL_RE = re.compile(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", re.IGNORECASE)
_TRY_ANOTHER_WAY_RE = re.compile(r"(尝试其他方式|试试其他方式|嘗試其他方式|試試其他方式|try another way)", re.IGNORECASE)
_QR_MORE_WAYS_RE = re.compile(
    r"(尝试其他方式|试试其他方式|嘗試其他方式|試試其他方式|其他验证方式|更多方式|更多选项|try another way|more ways)",
    re.IGNORECASE,
)
_PHONE_BIND_SELECTION_RE = re.compile(
    r"(?:(?:通过|使用|向|透過).{0,30}(?:接收验证码|获取验证码|发送验证码|接收短信|接收驗證碼|取得驗證碼|獲取驗證碼)"
    r"|(?:接收|获取|发送|取得|獲取|發送).{0,12}(?:短信|簡訊)?(?:验证码|驗證碼)"
    r"|(?:输入|绑定|使用|验证).{0,12}(?:手机号|电话号码|手机号码|電話號碼)"
    r"|短信验证码|短信驗證碼|text message|\bsms\b"
    r"|get a verification code|text a verification code|enter.{0,12}phone number|use.{0,12}phone number)",
    re.IGNORECASE,
)
_DISMISS_RE = re.compile(
    r"^\s*(以后再说|暂不|稍后再说|跳过|跳过此步|取消|不了|不需要|not now|skip|skip for now|cancel|no thanks|no, thanks|remind me later|later|don't save)\s*$",
    re.IGNORECASE,
)
_OAUTH_APPROVE_SELECTORS = (
    'button:has-text("Sign in")',
    'button:has-text("Continue")',
    'button:has-text("Allow")',
    'button:has-text("登录")',
    'button:has-text("继续")',
    'button:has-text("允许")',
    'button:has-text("登入")',
    'button:has-text("繼續")',
    'button:has-text("允許")',
    'button:has-text("ログイン")',
    'button:has-text("続行")',
    'button:has-text("許可")',
    "#submit_approve_access button",
    "#submit_approve_access",
)
_GDS_CONFIRM_FALLBACK_RE = re.compile(
    r"^\s*(确认|完成|confirm|done)\s*$",
    re.IGNORECASE,
)
_SPEEDBUMP_RE = re.compile(
    r"^\s*(我了解|我明白了|接受|同意|继续|确认|i understand|accept|agree|continue|confirm)\s*$",
    re.IGNORECASE,
)
_PHONE_SUBMIT_RE = re.compile(
    r"^\s*(下一步|获取验证码|发送|继续|验证|next|send|get code|verify|continue)\s*$",
    re.IGNORECASE,
)
_PHONE_SMS_CHOICE_BTN_RE = re.compile(
    r"^\s*(短信|发送短信|通过短信发送|text|text me|send text|发送|send)\s*$",
    re.IGNORECASE,
)
_SMS_SELECTION_INCLUDE_RE = re.compile(
    r"(?:(?:通过|使用|向|透過).{0,30}(?:接收验证码|获取验证码|发送验证码|接收短信|接收驗證碼|取得驗證碼|獲取驗證碼)"
    r"|(?:接收|获取|发送|取得|獲取|發送).{0,12}(?:短信|簡訊)?(?:验证码|驗證碼)"
    r"|接收短信|接收簡訊"
    r"|get a verification code|text a verification code|send.{0,18}(?:text|sms).{0,12}code"
    r"|\btext\s+[•*·●‧∙\d]{2,})",
    re.IGNORECASE,
)
_SMS_SELECTION_EXCLUDE_RE = re.compile(
    r"(?:@|电子邮件|電子郵件|邮箱|郵箱|\bemail\b|\bmail\b"
    r"|接听来电|来电|致电|接聽來電|來電|二维码|二維碼|身份验证器|身份驗證器|安全码|安全碼"
    r"|备用验证码|備用驗證碼|backup code|一次性安全码|一次性安全碼|one-time"
    r"|确认您的辅助电话号码|確認您的備援電話號碼|confirm your recovery phone"
    r"|authenticator|security code|\bcall\b|\bvoice\b|\bqr\b|tap yes)",
    re.IGNORECASE,
)
_TOTP_SELECTION_RE = re.compile(r"(?:身份验证器|身份驗證器|authenticator)", re.IGNORECASE)
_QR_CHOICE_RE = re.compile(r"(?:二维码|二維碼|\bqr\b)", re.IGNORECASE)
_QR_OR_META_CHOICE_RE = re.compile(
    r"(?:二维码|二維碼|\bqr\b|尝试其他方式|试试其他方式|try another way)",
    re.IGNORECASE,
)
# 明确属于非扫码输入/交互型挑战的 URL 路径：在 Google Material SPA 切页过渡瞬间，
# URL 可能已切到这些路径而旧选择页 DOM 仍残存“扫描二维码”文案，必须以目标挑战路径为准，防止误杀为 qr_verify。
_NON_QR_CHALLENGE_URL_HINTS = (
    "/challenge/ipe",
    "/challenge/iae",
    "/challenge/iap",
    "/challenge/totp",
    "/challenge/bc",
    "/challenge/kpe",
    "/challenge/pwd",
    "/challenge/dp",
    "/challenge/ootp",
    "/challenge/captcha",
    "/challenge/recaptcha",
)
_USABLE_NON_QR_NO_TOTP_RE = re.compile(
    r"(?:接收验证码|获取验证码|发送验证码|接收短信|接收驗證碼|取得驗證碼|獲取驗證碼"
    r"|get a verification code|text a verification code|verification code|send.{0,18}code"
    r"|点按.{0,18}是|點按.{0,18}是|tap yes"
    r"|备用验证码|備用驗證碼|backup code|8\s*位数|8-digit"
    r"|确认您的辅助|確認您的備援|confirm your recovery"
    r"|安全码|安全碼|security code"
    r"|接听来电|接聽來電|call your phone"
    r"|通行密钥|安全密钥|passkey|security key"
    r"|输入.{0,6}密码|enter your password)",
    re.IGNORECASE,
)
_USABLE_NON_QR_SELECTION_RE = re.compile(
    r"(?:" + _USABLE_NON_QR_NO_TOTP_RE.pattern + r"|身份验证器|身份驗證器|authenticator)",
    re.IGNORECASE,
)
_MASKED_EMAIL_RE = re.compile(
    r"([a-z0-9._%+-]*[•*·●‧∙]+[a-z0-9._%+-]*@[a-z0-9.-]+\.[a-z]{2,})",
    re.IGNORECASE,
)
_RATE_LIMITED_CHALLENGE_HINTS = (
    "尝试的失败次数过多",
    "尝试次数过多",
    "嘗試失敗次數過多",
    "请等待几小时",
    "请过几小时后重试",
    "請稍候幾小時",
    "too many failed attempts",
    "wait a few hours",
    "try again in a few hours",
    "unavailable because of too many failed attempts",
    "没有提供足够的信息",
    "didn't provide enough info",
    "couldn't verify it's you",
    "无法验证您的身份",
)
_DISABLED_OPTION_RE = re.compile(
    r"(?:暂时无法访问|暫時無法存取|找不到符合要求|不可用|暂不可用|unavailable|can't be reached|cannot be reached|not available|no eligible)",
    re.IGNORECASE,
)
_SMS_SUBMIT_RE = re.compile(
    r"^\s*(下一步|验证|确认|继续|next|verify|confirm|continue)\s*$",
    re.IGNORECASE,
)
_PHONE_SELECTORS = (
    "input#phoneNumberId",
    'input[name="phoneNumber"]',
    "input#knowledge-preregistered-phone-response",
    'input[name="knowledgePreregisteredPhoneResponse"]',
    'input[autocomplete="tel"]',
)
_SMS_CODE_SELECTORS = (
    "input#idvAnyPhonePin",
    'input[name="pin"]',
    "input#idvPin",
    'input[name="idvPin"]',
    'input[name="Pin"]',
    "input#backupCodePin",
    'input[name="backupCodePin"]',
    "input#code",
    'input[autocomplete="one-time-code"]',
    'input[name*="idvPin" i]',
    'input[id*="idvPin" i]',
)
_DISMISS_INTERSTITIAL_HINTS = (
    "passkeyenrollment",
    "/interstitials",
    "gds.google.com/web/",
    "/verification/selfie",
)
_SELFIE_BODY_HINTS = (
    "添加人脸视频",
    "面部短视频",
    "人脸视频",
    "add a selfie",
    "take a selfie",
    "selfie video",
    "short video of your face",
)
_DISMISS_BODY_HINTS = ("passkey", "通行密钥", *_SELFIE_BODY_HINTS)
_SPEEDBUMP_URL_HINT = "speedbump"
_INTERSTITIAL_HINTS = (*_DISMISS_INTERSTITIAL_HINTS, _SPEEDBUMP_URL_HINT)
_CN_OPTION_RE = re.compile(r"(\+86|中国|China)", re.IGNORECASE)
_MASKED_PHONE_RE = re.compile(r"(?:[•*·●‧∙]{2,}[\s\-]*)+(?:[•*·●‧∙]+)?(\d{2,4})")
_WRONG_PASSWORD_HINTS = (
    "wrong password",
    "incorrect password",
    "password was changed",
    "密码错误",
    "密码有误",
    "发生了更改",
)
_PHONE_RETRYABLE_HINTS = (
    "次数过多",
    "换个电话号码",
    "换一个",
    "无法用于",
    "已被使用",
    "不可用",
    "格式",
    "无效",
    "不正确",
    "不匹配",
    "不一致",
    "有误",
    "错误",
    "国家/地区",
    "未能识别",
    "国际拨号",
    "too many",
    "already used",
    "different phone",
    "different number",
    "try another",
    "cannot be used",
    "can't be used",
    "already in use",
    "not valid",
    "enter a valid",
    "invalid",
    "does not match",
    "doesn't match",
    "wrong number",
    "incorrect",
    "country",
    "recognize",
    "recognise",
    "international",
)
_CODE_RETRYABLE_HINTS = (
    "错误",
    "有误",
    "不正确",
    "位数",
    "重试",
    "失效",
    "过期",
    "wrong",
    "invalid",
    "incorrect",
    "digits",
    "try again",
    "didn't work",
    "expired",
)
_KNOWN_ERROR_HINTS = (
    *_PHONE_RETRYABLE_HINTS,
    *_CODE_RETRYABLE_HINTS,
    *_WRONG_PASSWORD_HINTS,
    "找不到",
    "couldn't find",
    "暂不可用",
    "暂时无法",
    "无法完成",
    "无法",
    "出错",
    "失败",
    "问题",
    "unavailable",
    "something went wrong",
    "error",
    "couldn't",
    "problem",
    "blocked",
)
_GENERIC_NOTICE_PREFIXES = (
    "验证身份",
    "账号恢复",
    "两步验证",
    "为了保护您的账号安全",
    "为了保障您的账号安全",
    "verify it's you",
    "verify your identity",
    "account recovery",
    "2-step verification",
    "to help keep your account safe",
    "google wants to make sure it's really you",
    "confirm it's you",
)
_MAX_PHONE_ATTEMPTS = 5
_MAX_CODE_ATTEMPTS = 3
DEFAULT_MAX_TASK_DURATION_SEC = 300.0
HARD_KILL_GRACE_SEC = 3.0
CAPTCHA_FRAME_JPEG_QUALITY = 82
CAPTCHA_SCREENCAST_QUALITY = 82
CAPTCHA_SCREENCAST_MAX_WIDTH = 1280
CAPTCHA_SCREENCAST_MAX_HEIGHT = 820
CAPTCHA_LOOP_PUMP_MS = 30
CAPTCHA_DOM_CHECK_INTERVAL_SEC = 0.40
CAPTCHA_IDLE_CAPTURE_SEC = 1.2
CAPTCHA_BURST_CAPTURE_SEC = 0.25
CAPTCHA_BURST_WINDOW_SEC = 2.5


def _format_task_timeout_message(max_task_duration_sec: float) -> str:
    sec = float(max_task_duration_sec)
    if abs(sec - 300.0) < 1.0:
        return "本次验证已超过 5 分钟总时限，已自动停止"
    rounded = max(1, int(round(sec)))
    if sec >= 60.0 and rounded % 60 == 0:
        return f"本次验证已超过 {rounded // 60} 分钟总时限，已自动停止"
    return f"本次验证已超过 {rounded} 秒总时限，已自动停止"


def _remaining_budget(deadline_mono: Optional[float], cap_sec: Optional[float] = None) -> float:
    if deadline_mono is None:
        return float(cap_sec) if cap_sec is not None else DEFAULT_MAX_TASK_DURATION_SEC
    rem = max(0.0, float(deadline_mono) - time.monotonic())
    if cap_sec is not None:
        return min(rem, float(cap_sec))
    return rem


def _is_deadline_exceeded(deadline_mono: Optional[float]) -> bool:
    return deadline_mono is not None and time.monotonic() >= float(deadline_mono)


def _extract_user_data_dir_arg(cmdline: Sequence[str]) -> Optional[str]:
    args = list(cmdline or [])
    for idx, raw in enumerate(args):
        arg = str(raw or "")
        if arg.startswith("--user-data-dir="):
            return arg.split("=", 1)[1].strip().strip('"')
        if arg == "--user-data-dir" and idx + 1 < len(args):
            return str(args[idx + 1] or "").strip().strip('"')
    return None


def _force_terminate_profile_browsers(profile_dir: str) -> int:
    """仅精准终止绑定当前 profile_dir 的 Chrome 进程，绝不误伤宿主机其他窗口。"""
    if not str(profile_dir or "").strip():
        return 0
    try:
        import psutil
    except ImportError:
        return 0

    target_dir = os.path.normcase(os.path.abspath(profile_dir))
    matched = []
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            name = str(proc.info.get("name") or "").lower()
            if "chrome" not in name and "chromium" not in name:
                continue
            arg_dir = _extract_user_data_dir_arg(proc.info.get("cmdline") or [])
            if not arg_dir:
                continue
            if os.path.normcase(os.path.abspath(arg_dir)) == target_dir:
                matched.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
        except Exception:
            continue

    if not matched:
        return 0

    for proc in matched:
        try:
            proc.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    _, alive = psutil.wait_procs(matched, timeout=1.0)
    for proc in alive:
        try:
            proc.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    logger.warning(f"[GoogleLogin] 会话超时强杀残留浏览器进程 | dir={profile_dir} | count={len(matched)}")
    return len(matched)


_INTERACTIVE_ACTION_STATES = frozenset(
    {"need_captcha", "need_phone", "need_sms_code", "need_totp", "need_device_prompt"}
)
_EXTERNAL_WAIT_STATES = frozenset(
    {"need_phone", "need_sms_code", "need_totp", "need_device_prompt"}
)
ACTIVE_TASK_STATES = frozenset({"queued", "running", *_INTERACTIVE_ACTION_STATES})


@dataclass
class GoogleLoginResult:
    """单次 Google 登录调用结果。"""

    success: bool
    message: str
    profile_dir: str
    screenshot_path: str = ""
    error_tag: str = ""


class LoginInteractionController:
    """线程安全的前后端交互控制器：严格按白名单暴露页面帧或输入请求，并支持心跳、全局时限与实时推送监听。"""

    def __init__(
        self,
        email: str,
        profile_dir: str = "",
        *,
        heartbeat_timeout_sec: float = 0.0,
        external_heartbeat_timeout_sec: Optional[float] = None,
        on_event: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self._lock = threading.Lock()
        self.email = email
        self.state = "queued"
        self.message = "已提交请求，正在排队等待..."
        self.profile_dir = profile_dir
        self.screenshot_path = ""
        self.context_screenshot_bytes = b""
        self.context_screenshot_seq = 0
        self.live_frame_bytes = b""
        self.frame_seq = 0
        self.frame_format = "jpeg"
        self.cancelled = False
        self.timeout_requested = False
        self.timed_out = False
        self.heartbeat_timeout_sec = max(0.0, float(heartbeat_timeout_sec))
        if external_heartbeat_timeout_sec is not None:
            self.external_heartbeat_timeout_sec = max(0.0, float(external_heartbeat_timeout_sec))
        elif self.heartbeat_timeout_sec >= 10.0:
            self.external_heartbeat_timeout_sec = max(self.heartbeat_timeout_sec, 120.0)
        else:
            self.external_heartbeat_timeout_sec = self.heartbeat_timeout_sec
        self.last_poll_mono = time.monotonic()
        self.action_deadline_mono: Optional[float] = None
        self.task_deadline_mono: Optional[float] = None
        self._on_event = on_event
        self._listeners: List[Callable[[str], None]] = []
        self.click_queue: "queue.Queue[Tuple[float, float]]" = queue.Queue()
        self.input_queue: "queue.Queue[Tuple[str, str]]" = queue.Queue()

    def add_listener(self, callback: Callable[[str], None]) -> None:
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[str], None]) -> None:
        with self._lock:
            self._listeners = [cb for cb in self._listeners if cb is not callback]

    def _notify_listeners(self, kind: str) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for cb in listeners:
            try:
                cb(kind)
            except Exception:
                pass

    def touch_poll(self) -> None:
        with self._lock:
            self.last_poll_mono = time.monotonic()

    def set_action_deadline_until(self, deadline_mono: Optional[float]) -> None:
        with self._lock:
            self.action_deadline_mono = float(deadline_mono) if deadline_mono is not None else None

    def set_action_deadline(self, timeout_sec: Optional[float]) -> None:
        if timeout_sec is not None and float(timeout_sec) > 0:
            self.set_action_deadline_until(time.monotonic() + float(timeout_sec))
        else:
            self.set_action_deadline_until(None)

    def set_task_deadline_until(self, deadline_mono: Optional[float]) -> None:
        with self._lock:
            if deadline_mono is None:
                self.task_deadline_mono = None
            else:
                val = float(deadline_mono)
                if self.task_deadline_mono is None or val < self.task_deadline_mono:
                    self.task_deadline_mono = val
        self._notify_listeners("state")

    def start_task_deadline(self, duration_sec: Optional[float]) -> Optional[float]:
        if duration_sec is not None and float(duration_sec) > 0:
            self.set_task_deadline_until(time.monotonic() + float(duration_sec))
        with self._lock:
            return self.task_deadline_mono

    def _active_heartbeat_limit_locked(self) -> float:
        if self.state in _EXTERNAL_WAIT_STATES:
            return self.external_heartbeat_timeout_sec
        return self.heartbeat_timeout_sec

    def is_timed_out(self) -> bool:
        with self._lock:
            if self.timed_out or self.timeout_requested:
                return True
            if self.task_deadline_mono is not None and time.monotonic() >= self.task_deadline_mono:
                return True
            return False

    def request_timeout(self, message: str = "") -> None:
        """发出内部超时中断信号但不立即推 failed 关 WS，留出宽限窗口供工作线程拍完现场截图。"""
        with self._lock:
            if self.state == "success" or self.timed_out:
                return
            self.timeout_requested = True
            self.cancelled = True
            if message and not self.message:
                self.message = message

    def mark_timed_out(self, message: str, *, screenshot_path: str = "") -> bool:
        with self._lock:
            if self.state == "success" or self.timed_out:
                return False
            self.timeout_requested = True
            self.timed_out = True
            self.cancelled = True
            self.state = "failed"
            self.message = message
            if screenshot_path:
                self.screenshot_path = screenshot_path
            self.context_screenshot_bytes = b""
            self.live_frame_bytes = b""
            self.action_deadline_mono = None
        self.record_audit("failed", message)
        self._notify_listeners("state")
        return True

    def is_heartbeat_stale(self) -> bool:
        with self._lock:
            limit = self._active_heartbeat_limit_locked()
            if limit <= 0:
                return False
            return (time.monotonic() - self.last_poll_mono) > limit

    def record_audit(self, state: str, note: str) -> None:
        cb = self._on_event
        if callable(cb):
            try:
                cb(state, note)
            except Exception:
                pass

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
            if self.timed_out:
                if state == "failed" and screenshot_path:
                    self.screenshot_path = screenshot_path
                    if profile_dir is not None:
                        self.profile_dir = profile_dir
                else:
                    return
                self.context_screenshot_bytes = b""
            else:
                self.state = state
                self.message = message
                if profile_dir is not None:
                    self.profile_dir = profile_dir
                if screenshot_path is not None:
                    self.screenshot_path = screenshot_path
                if state in _EXTERNAL_WAIT_STATES:
                    if context_screenshot_bytes is not None:
                        self.context_screenshot_bytes = bytes(context_screenshot_bytes)
                        if self.context_screenshot_bytes:
                            self.context_screenshot_seq += 1
                else:
                    self.context_screenshot_bytes = b""
                if clear_frame and state != "need_captcha":
                    self.live_frame_bytes = b""
                if state not in _INTERACTIVE_ACTION_STATES:
                    self.action_deadline_mono = None
        if not self.timed_out:
            self.record_audit(state, message)
        self._notify_listeners("state")

    def get_context_screenshot_bytes(self) -> bytes:
        with self._lock:
            if self.state not in _EXTERNAL_WAIT_STATES:
                return b""
            return self.context_screenshot_bytes

    def update_frame(self, frame_bytes: bytes, fmt: str = "jpeg") -> None:
        updated = False
        with self._lock:
            if self.state == "need_captcha" and not self.cancelled and not self.timed_out and not self.timeout_requested:
                new_bytes = bytes(frame_bytes or b"")
                # 仅当画面字节实际发生变化时递增帧号，静止画面不触发前端重复下载
                if new_bytes and new_bytes != self.live_frame_bytes:
                    self.live_frame_bytes = new_bytes
                    self.frame_format = str(fmt or "jpeg").lower()
                    self.frame_seq += 1
                    updated = True
        if updated:
            self._notify_listeners("frame")

    def get_live_frame_with_meta(self) -> Tuple[bytes, int, str]:
        with self._lock:
            self.last_poll_mono = time.monotonic()
            if self.state != "need_captcha":
                return b"", 0, self.frame_format
            return self.live_frame_bytes, self.frame_seq, self.frame_format

    def get_live_frame_with_seq(self) -> Tuple[bytes, int]:
        frame, seq, _fmt = self.get_live_frame_with_meta()
        return frame, seq

    def get_live_frame(self) -> bytes:
        frame, _ = self.get_live_frame_with_seq()
        return frame

    def push_click(self, nx: float, ny: float) -> bool:
        with self._lock:
            self.last_poll_mono = time.monotonic()
            if self.state != "need_captcha" or self.cancelled or self.timed_out or self.timeout_requested:
                return False
        cx = max(0.0, min(1.0, float(nx)))
        cy = max(0.0, min(1.0, float(ny)))
        self.click_queue.put((cx, cy))
        return True

    def push_input(self, expected_state: str, kind: str, value: str) -> bool:
        with self._lock:
            self.last_poll_mono = time.monotonic()
            if self.state != expected_state or self.cancelled or self.timed_out or self.timeout_requested:
                return False
            # 收到用户输入立即切回 running 并清空倒计时，防止前端回弹或重复提交
            self.state = "running"
            self.message = "已提交信息，请稍候..."
            self.context_screenshot_bytes = b""
            self.action_deadline_mono = None
        self.input_queue.put((kind, str(value or "").strip()))
        self._notify_listeners("state")
        return True

    def cancel(self) -> None:
        with self._lock:
            self.cancelled = True
            self.context_screenshot_bytes = b""
            self.live_frame_bytes = b""
        self._notify_listeners("state")

    def is_cancelled(self) -> bool:
        with self._lock:
            if self.cancelled or self.timed_out or self.timeout_requested:
                return True
            if self.task_deadline_mono is not None and time.monotonic() >= self.task_deadline_mono:
                return True
            limit = self._active_heartbeat_limit_locked()
            if limit > 0 and (time.monotonic() - self.last_poll_mono) > limit:
                self.cancelled = True
                self.live_frame_bytes = b""
                return True
            return False

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            now = time.monotonic()
            task_remaining_sec: Optional[int] = None
            if self.task_deadline_mono is not None and self.state not in ("success", "failed"):
                task_remaining_sec = max(0, int(round(self.task_deadline_mono - now)))

            effective_deadline: Optional[float] = None
            if self.state in _INTERACTIVE_ACTION_STATES:
                candidates = [d for d in (self.action_deadline_mono, self.task_deadline_mono) if d is not None]
                if candidates:
                    effective_deadline = min(candidates)
            elif self.state == "running" and self.task_deadline_mono is not None:
                effective_deadline = self.task_deadline_mono

            remaining_sec: Optional[int] = None
            if effective_deadline is not None and (
                self.state in _INTERACTIVE_ACTION_STATES or self.state == "running"
            ):
                remaining_sec = max(0, int(round(effective_deadline - now)))

            return {
                "state": self.state,
                "message": self.message,
                "has_live_frame": bool(self.state == "need_captcha" and self.live_frame_bytes),
                "frame_seq": self.frame_seq if self.state == "need_captcha" else 0,
                "frame_format": self.frame_format,
                "has_screenshot": bool(
                    (self.state == "failed" and self.screenshot_path)
                    or (self.state in _EXTERNAL_WAIT_STATES and self.context_screenshot_bytes)
                ),
                "screenshot_seq": (
                    self.context_screenshot_seq
                    if (self.state in _EXTERNAL_WAIT_STATES and self.context_screenshot_bytes)
                    else 0
                ),
                "remaining_sec": remaining_sec,
                "task_remaining_sec": task_remaining_sec,
                "timed_out": self.timed_out,
            }


def _notify_controller(
    controller: Optional[LoginInteractionController],
    state: str,
    message: str,
) -> None:
    if controller is not None:
        controller.set_state(state, message)


def get_account_profile_dir(
    email: str,
    profile_base_dir: str = DEFAULT_PROFILE_BASE_DIR,
) -> str:
    """为每个 Google 账号生成独立的持久化浏览器目录路径。"""
    clean_email = str(email or "").strip().lower()
    if not clean_email or "@" not in clean_email:
        raise ValueError(f"无效的 Google 邮箱: {email!r}")
    folder_name = re.sub(r"[^a-z0-9_-]+", "_", clean_email).strip("_-")
    base_root = resolve_cross_platform_path(
        profile_base_dir,
        DEFAULT_SESSION_ROOT / "google_accounts",
    )
    return str(Path(base_root) / folder_name)


def _save_screenshot(page: Any, email: str, tag: str, timeout_ms: int = 4000) -> str:
    """仅保存 PNG 问题现场截图并返回绝对路径。"""
    if page is None:
        return ""
    try:
        if page.is_closed():
            return ""
        SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        safe_email = re.sub(r"[^a-z0-9_-]+", "_", str(email or "account").lower()).strip("_-")
        safe_tag = re.sub(r"[^a-z0-9_-]+", "_", str(tag or "error").lower()).strip("_-")
        out_path = SCREENSHOT_DIR / f"{safe_email}_{safe_tag}_{int(time.time() * 1000)}.png"
        try:
            page.screenshot(path=str(out_path), full_page=False, timeout=timeout_ms)
        except TypeError:
            page.screenshot(path=str(out_path), full_page=False)
        return str(out_path.resolve())
    except Exception as exc:
        logger.warning(f"[GoogleLogin] 保存截图失败: {exc}")
        return ""


def _capture_screenshot_bytes(page: Any, timeout_ms: int = 4000, *, wait_settle: bool = True) -> bytes:
    """采集当前页面内存截图字节（不落盘），供需用户配合输入或确认时展示原始页面参考截图。"""
    if page is None:
        return b""
    try:
        if page.is_closed():
            return b""
        if wait_settle and _is_page_visually_busy(page):
            for _ in range(6):
                _human_pause(180, 240, page=page)
                if page.is_closed():
                    return b""
                if not _is_page_visually_busy(page):
                    break
            _human_pause(180, 240, page=page)
        try:
            raw = page.screenshot(full_page=False, timeout=timeout_ms)
        except TypeError:
            raw = page.screenshot(full_page=False)
        return bytes(raw) if raw else b""
    except Exception as exc:
        logger.debug(f"[GoogleLogin] 采集交互参考截图失败: {exc}")
        return b""


@lru_cache(maxsize=1)
def _detect_desktop_chrome_ua() -> Optional[str]:
    """读取本机已安装 Chrome 主版本号并构造一致的桌面 User-Agent（消除 --headless=new 下的 HeadlessChrome 标识）。"""
    if os.name != "nt":
        return None
    major: Optional[str] = None
    try:
        import winreg

        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for sub in (r"SOFTWARE\Google\Chrome\BLBeacon", r"SOFTWARE\WOW6432Node\Google\Chrome\BLBeacon"):
                try:
                    with winreg.OpenKey(root, sub) as key:
                        ver, _ = winreg.QueryValueEx(key, "version")
                        m = re.match(r"^(\d+)\.", str(ver or ""))
                        if m:
                            major = m.group(1)
                            break
                except OSError:
                    continue
            if major:
                break
    except Exception:
        pass

    if not major:
        for env_key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(env_key, "")
            app_dir = os.path.join(base, "Google", "Chrome", "Application") if base else ""
            if app_dir and os.path.isdir(app_dir):
                vers = [n for n in os.listdir(app_dir) if re.match(r"^\d+\.\d+\.\d+\.\d+$", n)]
                if vers:
                    latest = max(vers, key=lambda v: tuple(int(p) for p in v.split(".")))
                    major = latest.split(".", 1)[0]
                    break

    if not major:
        return None
    return (
        f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36"
    )


def _build_chrome_launch_options(
    profile_dir: str,
    proxy: Optional[str],
    *,
    headless: bool = True,
) -> Dict[str, Any]:
    """构建 Patchright Chrome 启动参数；后台静默模式使用 --headless=new 零桌面窗口且不抢占前台焦点。"""
    effective_proxy = get_proxy_url() if proxy is None else (proxy.strip() or None)
    args = [
        "--disable-restore-session-state",
        "--no-default-browser-check",
        "--mute-audio",
    ]
    if headless:
        args.extend(
            [
                "--headless=new",
                "--window-size=1280,820",
                "--disable-renderer-backgrounding",
                "--disable-background-timer-throttling",
                "--disable-backgrounding-occluded-windows",
            ]
        )
        desktop_ua = _detect_desktop_chrome_ua()
        if desktop_ua:
            args.append(f"--user-agent={desktop_ua}")

    launch_kwargs: Dict[str, Any] = {
        "user_data_dir": profile_dir,
        "channel": "chrome",
        "headless": False,
        "no_viewport": True,
        "args": args,
    }
    if effective_proxy:
        # 强制本地回环直连绕过代理，防止直出型代理端口把 127.0.0.1 OAuth 回调转发至远端触发 HTTP 502
        launch_kwargs["proxy"] = {"server": effective_proxy, "bypass": "127.0.0.1,localhost,::1"}
    return launch_kwargs


@contextmanager
def _open_safe_chrome(
    profile_dir: str,
    proxy: Optional[str],
    *,
    headless: bool = True,
    lock_timeout_sec: float = USER_DATA_LOCK_TIMEOUT_SEC,
) -> Iterator[Tuple[Any, Any]]:
    """使用 Patchright + 本机正版 Chrome 打开指定账号目录，退出时自动释放资源与锁。"""
    os.makedirs(profile_dir, exist_ok=True)
    launch_kwargs = _build_chrome_launch_options(profile_dir, proxy, headless=headless)

    with _user_data_dir_lock(profile_dir, timeout=max(0.1, float(lock_timeout_sec))):
        with sync_playwright() as pw:
            context = pw.chromium.launch_persistent_context(**launch_kwargs)
            try:
                context.set_default_timeout(45000)
                context.set_default_navigation_timeout(60000)
                page = context.pages[0] if context.pages else context.new_page()
                for extra_page in list(context.pages):
                    if extra_page != page:
                        try:
                            extra_page.close()
                        except Exception:
                            pass
                yield context, page
            finally:
                try:
                    context.close()
                except Exception:
                    pass


def _human_pause(min_ms: int, max_ms: int, page: Any = None) -> None:
    ms = random.randint(min_ms, max_ms) if max_ms > min_ms else max(0, min_ms)
    if ms <= 0:
        return
    wait_fn = getattr(page, "wait_for_timeout", None)
    if callable(wait_fn):
        try:
            wait_fn(ms)
            return
        except Exception:
            pass
    time.sleep(ms / 1000.0)


def _human_click(page: Any, locator: Any) -> None:
    locator.wait_for(state="visible", timeout=10000)
    try:
        locator.scroll_into_view_if_needed(timeout=4000)
    except Exception:
        pass
    _human_pause(120, 260, page=page)

    box = None
    try:
        box = locator.bounding_box()
    except Exception:
        box = None

    mouse = getattr(page, "mouse", None)
    if isinstance(box, dict) and float(box.get("width", 0)) > 2 and float(box.get("height", 0)) > 2 and mouse is not None:
        tx = float(box["x"]) + float(box["width"]) * random.uniform(0.25, 0.75)
        ty = float(box["y"]) + float(box["height"]) * random.uniform(0.25, 0.75)
        mouse.move(tx, ty, steps=random.randint(8, 15))
        _human_pause(60, 150, page=page)
        mouse.down()
        _human_pause(40, 100, page=page)
        mouse.up()
        return

    locator.click(timeout=10000)


def _safe_click(page: Any, locator: Any, *, desc: str = "") -> bool:
    """容错点击辅助函数：页面在探测后瞬时跳转时记录日志并返回 False，避免整单未捕获崩溃。"""
    if locator is None:
        return False
    try:
        scroll_fn = getattr(locator, "scroll_into_view_if_needed", None)
        if callable(scroll_fn):
            try:
                scroll_fn(timeout=1500)
            except Exception:
                pass
        _human_click(page, locator)
        return True
    except Exception as exc:
        logger.warning(f"[GoogleLogin] 点击元素跳过（页面可能已跳转）| target={desc or '-'} | err={exc}")
        return False


def _human_type(page: Any, locator: Any, text: str) -> None:
    _human_click(page, locator)
    _human_pause(100, 220, page=page)
    try:
        if locator.input_value(timeout=1500):
            locator.press("Control+A", timeout=2000)
            locator.press("Backspace", timeout=2000)
            _human_pause(60, 140, page=page)
    except Exception:
        pass

    pos = 0
    val = str(text or "")
    while pos < len(val):
        chunk = val[pos : pos + random.randint(1, 2)]
        pos += len(chunk)
        delay_ms = random.randint(35, 85)
        try:
            locator.press_sequentially(chunk, delay=delay_ms, timeout=30000)
        except AttributeError:
            locator.type(chunk, delay=delay_ms, timeout=30000)


def _first_visible(page: Any, selectors: Sequence[str], timeout_ms: int = 200) -> Optional[Any]:
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=timeout_ms):
                return loc
        except Exception:
            continue
    return None


def _visible_button(page: Any, pattern: re.Pattern) -> Optional[Any]:
    for maker in (
        lambda: page.get_by_role("button", name=pattern),
        lambda: page.get_by_role("link", name=pattern),
        lambda: page.locator("button, [role='button'], a").filter(has_text=pattern),
    ):
        try:
            group = maker()
            for idx in range(min(group.count(), 5)):
                cand = group.nth(idx)
                if cand.is_visible(timeout=200):
                    return cand
        except Exception:
            continue
    return None


def _body_text(page: Any) -> str:
    try:
        body = page.locator("body").first
        if body.count() > 0:
            return str(body.inner_text(timeout=1500) or "")
    except Exception:
        pass
    try:
        return str(page.inner_text("body", timeout=1500) or "")
    except Exception:
        return ""


def _normalize_text(text: str) -> str:
    """统一大小写与英文弯引号，避免 Google 不同语言/标点变体漏检。"""
    return str(text or "").replace("’", "'").replace("‘", "'").lower()


def _snapshot_alert_texts(page: Any) -> Set[str]:
    """提交前采集页面已有的提示容器文案，用于区分静态说明与提交后新产生的报错。"""
    seen: Set[str] = set()
    for sel in (".Ekjuhf", '[jsname="B34EJ"]', '[id$="-error"]', ".o6cuMc", '[role="alert"]', '[aria-live="assertive"]'):
        try:
            nodes = page.locator(sel)
            for idx in range(min(nodes.count(), 4)):
                item = nodes.nth(idx)
                if item.is_visible(timeout=100):
                    txt = re.sub(r"\s+", " ", str(item.inner_text(timeout=300) or "")).strip()
                    if txt:
                        seen.add(_normalize_text(txt))
        except Exception:
            continue
    return seen


def _extract_google_error_text(page: Any, *, ignore_texts: Optional[Set[str]] = None) -> str:
    """读取页面字段级内联错误提示（strict 错误容器优先；通用 ARIA 播报区仅采信含明确错误信号的内容，杜绝把 SPA 新页标题误判为报错）。"""
    ignored = ignore_texts or set()
    strict_selectors = (".Ekjuhf", '[jsname="B34EJ"]', '[id$="-error"]', ".o6cuMc")
    fallback_selectors = ('[role="alert"]', '[aria-live="assertive"]')
    for selectors, require_error_hint in ((strict_selectors, False), (fallback_selectors, True)):
        for sel in selectors:
            try:
                nodes = page.locator(sel)
                for idx in range(min(nodes.count(), 4)):
                    item = nodes.nth(idx)
                    if item.is_visible(timeout=150):
                        txt = re.sub(r"\s+", " ", str(item.inner_text(timeout=500) or "")).strip()
                        if not txt:
                            continue
                        low_txt = _normalize_text(txt)
                        has_known_err = any(h in low_txt for h in _KNOWN_ERROR_HINTS)
                        if require_error_hint and not has_known_err:
                            continue
                        if low_txt.startswith(_GENERIC_NOTICE_PREFIXES) and not has_known_err:
                            continue
                        if low_txt in ignored and not has_known_err:
                            continue
                        return txt[:150]
            except Exception:
                continue

    low_body = _normalize_text(_body_text(page))
    for phrase in (
        "此号码用于验证的次数过多。请换个电话号码",
        "此电话号码无法用于进行验证",
        "此电话号码无法用于验证",
        "this phone number has already been used too many times",
        "this phone number cannot be used for verification",
        "this phone number can't be used",
        "位数不正确",
        "验证码错误",
        "验证码有误",
        "wrong number of digits",
        "wrong code",
        "incorrect code",
    ):
        if phrase in low_body:
            return phrase
    return ""


def _is_non_sms_input_element(loc: Any) -> bool:
    """排除邮箱/密码/2FA TOTP/手机号输入框，防止泛化输入选择器误撞。"""
    try:
        el_id = str(loc.get_attribute("id") or "").lower()
        el_name = str(loc.get_attribute("name") or "").lower()
        el_type = str(loc.get_attribute("type") or "").lower()
    except Exception:
        return False
    combined = f"{el_id} {el_name}"
    if any(tok in combined for tok in ("totp", "passwd", "password", "identifier", "phonenumber")):
        return True
    if el_type in ("password", "email"):
        return True
    return False


def _detect_sms_code_input(
    page: Any,
    *,
    low_body: Optional[str] = None,
    low_url: Optional[str] = None,
) -> Optional[Any]:
    if low_url is None:
        low_url = str(getattr(page, "url", "") or "").lower()
    if "/challenge/totp" in low_url or _first_visible(page, ("input#totpPin", 'input[name="totpPin"]')) is not None:
        return None
    if _first_visible(page, _PHONE_SELECTORS) is not None:
        return None
    if _first_visible(page, ("input#identifierId", 'input[name="Passwd"]', 'input[type="password"]')) is not None:
        return None
    parsed = urlparse(low_url)
    if parsed.netloc == "gds.google.com":
        return None

    if low_body is None:
        low_body = _normalize_text(_body_text(page))
    if "身份验证器" in low_body or "authenticator" in low_body:
        return None

    direct = _first_visible(page, _SMS_CODE_SELECTORS)
    if direct is not None and not _is_non_sms_input_element(direct):
        return direct

    if "/challenge/selection" in low_url or "/challenge/dp" in low_url:
        return None

    # 新版 Material 短信/邮箱/备用码/安全码核验页可能不带固定 id/name，结合页面上下文兜底识别
    is_idv_page = any(h in low_url for h in ("/challenge/iap", "/challenge/ipp", "/challenge/idv", "/challenge/ootp", "/challenge/iae", "/challenge/bc"))
    has_code_hint = any(
        h in low_body
        for h in (
            "g-",
            "验证码",
            "安全码",
            "verification code",
            "security code",
            "backup code",
            "enter the code",
            "enter code",
            "6-digit",
            "8-digit",
            "6 位数",
            "6位数",
            "8 位数",
            "8位数",
            "text message",
        )
    )
    if is_idv_page or has_code_hint:
        cand = _first_visible(page, ('input[type="tel"]', 'input[type="number"]', 'input[type="text"]'))
        if cand is not None and not _is_non_sms_input_element(cand):
            return cand
    return None


def _detect_recovery_email_input(
    page: Any,
    *,
    low_url: Optional[str] = None,
    low_body: Optional[str] = None,
) -> Optional[Any]:
    """识别挑战页中的辅助邮箱确认输入框（如 /challenge/kpe），与登录首页邮箱输入严格隔离。"""
    if low_url is None:
        low_url = str(getattr(page, "url", "") or "").lower()
    if "/challenge/" not in low_url or "/challenge/pwd" in low_url:
        return None
    if low_body is None:
        low_body = _normalize_text(_body_text(page))
    if _is_selection_menu_page(low_url, low_body):
        return None
    if _first_visible(page, ("input#identifierId", "input#totpPin", 'input[name="totpPin"]', 'input[name="Passwd"]', 'input[type="password"]')) is not None:
        return None

    direct = _first_visible(
        page,
        ("input#knowledge-preregistered-email-response", 'input[name="knowledgePreregisteredEmailResponse"]'),
    )
    if direct is not None:
        return direct

    has_recovery_hint = (
        "/challenge/kpe" in low_url
        or "辅助邮箱" in low_body
        or "備援電子郵件" in low_body
        or "recovery email" in low_body
    )
    if not has_recovery_hint or "验证码" in low_body or "verification code" in low_body:
        return None

    cand = _first_visible(page, ('input[type="email"]', 'input[name*="email" i]', 'input[type="text"]'))
    if cand is None:
        return None
    try:
        el_id = str(cand.get_attribute("id") or "").lower()
        el_name = str(cand.get_attribute("name") or "").lower()
        combined = f"{el_id} {el_name}"
        if any(tok in combined for tok in ("identifier", "passwd", "password", "totp", "phonenumber", "idvpin", "backupcode")):
            return None
    except Exception:
        pass
    return cand


def _is_selection_menu_page(low_url: str, low_body: str) -> bool:
    return (
        "/challenge/selection" in low_url
        or "选择您想要使用的登录方式" in low_body
        or "choose how you want to sign in" in low_body
    )


def _is_choice_disabled(cand: Any, txt: str = "") -> bool:
    try:
        if str(cand.get_attribute("aria-disabled") or "").lower() == "true":
            return True
        if cand.get_attribute("disabled") is not None:
            return True
        # 若外层容器（如 <li>）包着 aria-disabled="true" 的子按钮，也视为不可用项
        sub_loc = getattr(cand, "locator", None)
        if callable(sub_loc) and sub_loc('[aria-disabled="true"], [disabled]').count() > 0:
            return True
    except Exception:
        pass
    return bool(txt and _DISABLED_OPTION_RE.search(txt))


def _find_selection_choice(
    page: Any,
    include_re: re.Pattern,
    *,
    exclude_re: Optional[re.Pattern] = None,
) -> Optional[Any]:
    """在登录方式选择页中按交互优先级匹配首个启用且符合规则的选项行。"""
    for maker, allow_empty_text in (
        (lambda: page.get_by_role("link", name=include_re), True),
        (lambda: page.get_by_role("button", name=include_re), True),
        (lambda: page.locator('[data-challengetype], [role="link"], [role="button"], button, li'), False),
    ):
        try:
            group = maker()
            for idx in range(min(group.count(), 12)):
                cand = group.nth(idx)
                if not cand.is_visible(timeout=150):
                    continue
                txt = re.sub(r"\s+", " ", str(cand.inner_text(timeout=250) or "")).strip()
                if txt:
                    if len(txt) > 180:
                        continue
                    if _is_choice_disabled(cand, txt):
                        continue
                    if not include_re.search(txt):
                        continue
                    if exclude_re is not None and exclude_re.search(txt):
                        continue
                    return cand
                if allow_empty_text and not _is_choice_disabled(cand, ""):
                    return cand
        except Exception:
            continue
    return None


def _find_totp_selection_choice(page: Any, *, selection_mode: bool = False) -> Optional[Any]:
    """优先匹配可用的 Google 身份验证器 (2FA) 入口；在选择页兼容无固定 data-challengetype 的文案兜底。"""
    try:
        tiles = page.locator('[data-challengetype="6"]')
        for idx in range(min(tiles.count(), 4)):
            cand = tiles.nth(idx)
            if not cand.is_visible(timeout=150):
                continue
            txt = re.sub(r"\s+", " ", str(cand.inner_text(timeout=200) or "")).strip()
            if not _is_choice_disabled(cand, txt):
                return cand
    except Exception:
        pass

    if not selection_mode:
        return None
    return _find_selection_choice(page, _TOTP_SELECTION_RE)


def _is_safe_live_challenge_url(url: str) -> bool:
    """仅允许在 accounts.google.com 的非密码 /challenge/ 页面开放受控实时点击交互，绝不暴露已登录页或账密页。"""
    low_url = str(url or "").strip().lower()
    if not low_url:
        return False
    parsed = urlparse(low_url)
    if parsed.netloc != "accounts.google.com":
        return False
    path = parsed.path or ""
    if "/challenge/" not in path:
        return False
    if "/challenge/pwd" in path or "/challenge/iap/error" in path:
        return False
    return True


def _is_rate_limited_challenge(low_body: str) -> bool:
    return any(h in low_body for h in _RATE_LIMITED_CHALLENGE_HINTS)


def _is_email_code_page(low_url: str, low_body: str) -> bool:
    """识别向辅助邮箱发送验证码后的输码页（如 /challenge/iae 或 /challenge/ipe/verify），区别于短信验证码页。"""
    if "/challenge/iae" in low_url or "/challenge/ipe/verify" in low_url:
        return True
    has_send_hint = any(
        h in low_body
        for h in (
            "通过电子邮件发送",
            "透過電子郵件傳送",
            "发送到您的辅助邮箱",
            "已发送到邮箱",
            "sent to your recovery email",
            "email with a verification code",
            "verification code was just sent to",
            "code was just sent to",
        )
    )
    if not has_send_hint:
        return False
    return "@" in low_body or any(h in low_body for h in ("电子邮件", "電子郵件", "邮箱", "郵箱", "email"))


def _is_backup_code_page(low_url: str, low_body: str, loc: Any = None) -> bool:
    """识别 8 位备用验证码输入页（/challenge/bc）。"""
    if "/challenge/bc" in low_url:
        return True
    if loc is not None:
        try:
            combined = f"{loc.get_attribute('id') or ''} {loc.get_attribute('name') or ''}".lower()
            if "backupcode" in combined:
                return True
        except Exception:
            pass
    return any(
        h in low_body
        for h in (
            "8 位数备用验证码",
            "8位数备用验证码",
            "备用验证码",
            "備用驗證碼",
            "8-digit backup code",
            "backup codes",
            "backup code",
        )
    )


def _extract_masked_email_hint(body_text: str) -> str:
    m = _MASKED_EMAIL_RE.search(str(body_text or ""))
    return m.group(1).strip() if m else ""


def _has_usable_selection_choice(page: Any, *, exclude_totp: bool = False) -> bool:
    """判断选择登录方式页是否存在至少 1 个启用且非纯扫码/非“试试其他方式”的可交互验证入口。"""
    try:
        tiles = page.locator("[data-challengetype]")
        for idx in range(min(tiles.count(), 16)):
            cand = tiles.nth(idx)
            if not cand.is_visible(timeout=150):
                continue
            ct = str(cand.get_attribute("data-challengetype") or "").strip()
            txt = re.sub(r"\s+", " ", str(cand.inner_text(timeout=200) or "")).strip()
            if _is_choice_disabled(cand, txt):
                continue
            if txt and (_QR_CHOICE_RE.search(txt) or _TRY_ANOTHER_WAY_RE.search(txt)):
                continue
            if exclude_totp and (ct == "6" or (txt and _TOTP_SELECTION_RE.search(txt))):
                continue
            return True
    except Exception:
        pass

    incl = _USABLE_NON_QR_NO_TOTP_RE if exclude_totp else _USABLE_NON_QR_SELECTION_RE
    excl = (
        re.compile(
            r"(?:二维码|二維碼|\bqr\b|尝试其他方式|试试其他方式|try another way|身份验证器|身份驗證器|authenticator)",
            re.IGNORECASE,
        )
        if exclude_totp
        else _QR_OR_META_CHOICE_RE
    )
    if _find_selection_choice(page, incl, exclude_re=excl) is not None:
        return True
    return False


def _find_sms_selection_choice(page: Any) -> Optional[Any]:
    """在登录方式选择页中优先匹配“通过 ••• 接收验证码”等短信验证码入口（排除来电/扫码/安全码/备用码/不可用项）。"""
    try:
        sms_attrs = page.locator('[data-sendmethod="SMS"]')
        for idx in range(min(sms_attrs.count(), 6)):
            cand = sms_attrs.nth(idx)
            if not cand.is_visible(timeout=150):
                continue
            txt = re.sub(r"\s+", " ", str(cand.inner_text(timeout=200) or "")).strip()
            if not _is_choice_disabled(cand, txt) and not _SMS_SELECTION_EXCLUDE_RE.search(txt):
                return cand
    except Exception:
        pass

    return _find_selection_choice(page, _SMS_SELECTION_INCLUDE_RE, exclude_re=_SMS_SELECTION_EXCLUDE_RE)


def _is_web_security_code_page(low_body: str) -> bool:
    """识别 Google 跨设备网页安全码挑战（前往 g.co/sc 获取验证码）。"""
    return "g.co/sc" in low_body


def _is_strong_qr_verify_page(low_url: str, low_body: str) -> bool:
    """明确且不可误判的强扫码页特征：URL 含 /qrcode 或正文出现 g.co/verify/ 短链。"""
    return "/qrcode" in low_url or "g.co/verify/" in low_body


def _is_qr_verify_page(low_url: str, low_body: str) -> bool:
    if _is_strong_qr_verify_page(low_url, low_body):
        return True
    if any(h in low_url for h in _NON_QR_CHALLENGE_URL_HINTS):
        return False
    return any(
        h in low_body
        for h in (
            "扫描二维码",
            "使用您的手机扫描二维码",
            "扫描上方二维码",
            "scan the qr",
            "scan qr code",
            "scan this qr",
        )
    )


def _is_device_security_code_page(low_url: str, low_body: str) -> bool:
    if "/challenge/ootp" in low_url:
        return True
    if "安全码" in low_body and any(
        h in low_body for h in ("设置应用", "安全性与登录", "管理您的 google 账号", "打开您的")
    ):
        return True
    if "security code" in low_body and any(
        h in low_body for h in ("settings app", "manage your google account", "signing in to google", "security")
    ):
        return True
    return False


def _extract_device_name(body_text: str) -> str:
    txt = str(body_text or "")
    for pat in (
        r"打开您的\s*([^\r\n•·]{2,36})",
        r"open the settings app on your\s+([^\r\n.,;]{2,36})",
        r"on your\s+([^\r\n.,;]{2,36}),?\s+open",
    ):
        m = re.search(pat, txt, re.IGNORECASE)
        if m:
            dev = re.sub(r"\s+", " ", m.group(1)).strip(" .,:;，。：")
            if dev and "google" not in dev.lower() and "设置" not in dev:
                return dev
    return ""


def _extract_masked_phone_tail(body_text: str) -> str:
    txt = str(body_text or "")
    m = _MASKED_PHONE_RE.search(txt)
    if m:
        return m.group(1)
    m2 = re.search(r"(?:尾号(?:为)?\s*|ending\s+in\s+)(\d{2,4})\b", txt, re.IGNORECASE)
    if m2:
        return m2.group(1)

    clean = _EMAIL_RE.sub("", txt)
    m_na = re.search(r"\(\d{3}\)\s*\d{3}[\s\-]\d{4}", clean)
    if m_na:
        digits = re.sub(r"\D+", "", m_na.group(0))
        if len(digits) >= 4:
            return digits[-4:]

    m_intl = re.search(r"\+\d{1,3}(?:[\s\-]?\(?\d{1,4}\)?){2,}", clean)
    if m_intl:
        digits = re.sub(r"\D+", "", m_intl.group(0))
        if 7 <= len(digits) <= 15:
            return digits[-4:]

    m_sent = re.search(r"(?:发送到了|发送至|發送到了|發送至|sent\s+to|向)\s*([+\d(\s\-)]{7,22})", clean, re.IGNORECASE)
    if m_sent:
        digits = re.sub(r"\D+", "", m_sent.group(1))
        if 7 <= len(digits) <= 15:
            return digits[-4:]

    return ""


def _cookie_names_for_domains(
    context: Any,
    urls: Sequence[str],
    allowed_domains: FrozenSet[str],
) -> Set[str]:
    """读取上下文在指定域名集合内的非空 Cookie 名称（兼容测试桩未带 domain 字段的简化字典）。"""
    try:
        cookies = list(context.cookies(list(urls)) or [])
    except TypeError:
        cookies = list(context.cookies() or [])
    except Exception:
        cookies = []

    names: Set[str] = set()
    for c in cookies:
        if not isinstance(c, dict) or not str(c.get("value") or "").strip():
            continue
        domain = str(c.get("domain") or "").strip().lower().lstrip(".")
        if domain and domain not in allowed_domains:
            continue
        names.add(str(c.get("name") or ""))
    return names


def _has_auth_cookies(context: Any) -> bool:
    names = _cookie_names_for_domains(
        context,
        ("https://accounts.google.com", "https://myaccount.google.com"),
        _AUTH_COOKIE_DOMAINS,
    )
    auth_names = names & _AUTH_COOKIE_NAMES
    return len(auth_names) >= 2 and bool(auth_names & _CORE_SID_COOKIES)


def _has_myaccount_osid_cookies(context: Any) -> bool:
    """检查浏览器上下文是否已持有 myaccount.google.com 的完整 OSID + __Secure-OSID 会话 Cookie。"""
    names = _cookie_names_for_domains(
        context,
        ("https://myaccount.google.com",),
        _MYACCOUNT_OSID_DOMAINS,
    )
    return _MYACCOUNT_OSID_COOKIES.issubset(names)


def _canonical_email(email: str) -> str:
    """按 Gmail 规则归一化邮箱：Gmail/Googlemail 忽略用户名点号及 +tag。"""
    clean = str(email or "").strip().lower()
    if "@" not in clean:
        return clean
    local, domain = clean.split("@", 1)
    if domain in ("gmail.com", "googlemail.com"):
        local = local.split("+", 1)[0].replace(".", "")
        domain = "gmail.com"
    return f"{local}@{domain}"


def _is_device_prompt_page(low_url: str, low_body: str) -> bool:
    """识别 Google 手机推送确认（点按通知中的"是"/数字）挑战页。"""
    if any(h in low_url for h in ("/challenge/selection", "/challenge/totp", "/challenge/pwd")):
        return False
    if "/challenge/dp" in low_url:
        return True
    if "/challenge/" not in low_url:
        return False
    has_zh = ("查看您的" in low_body) and ("点按" in low_body or "通知中的是" in low_body)
    has_en = ("check your" in low_body) and ("tap yes" in low_body or "notification" in low_body)
    return has_zh or has_en


def _extract_device_prompt_info(body_text: str) -> Tuple[str, str]:
    """从手机推送确认页提取目标设备型号与匹配数字（如 `15`），不误取型号中的数字。"""
    txt = str(body_text or "")
    device = ""
    for pat in (
        r"查看您的\s*([^\r\n]{1,40})",
        r"check your\s+([^\r\n.]{1,40})",
    ):
        m = re.search(pat, txt, re.IGNORECASE)
        if m:
            cand = re.sub(r"\s+", " ", m.group(1)).strip(" .,:;，。：\"'“”")
            if cand and "google" not in cand.lower():
                device = cand
                break

    number = ""
    for pat in (
        r"点按\s*(\d{1,3})\b",
        r"tap\s+(\d{1,3})\s+on\s+your",
        r"(?:^|\n)\s*(\d{1,3})\s*(?:\r?\n)+\s*(?:查看您的|check your)",
    ):
        m = re.search(pat, txt, re.IGNORECASE)
        if m:
            number = m.group(1).strip()
            break
    return device, number


def _is_myaccount_authenticated_url(url: str) -> bool:
    parsed = urlparse(str(url or ""))
    if parsed.netloc.lower() != "myaccount.google.com":
        return False
    return not parsed.path.lower().startswith(_MYACCOUNT_NON_LOGGED_IN_PREFIXES)


def _page_matches_account_email(page: Any, email: str) -> bool:
    target = str(email or "").strip().lower()
    if not target:
        return False
    target_canon = _canonical_email(target)
    body_low = _body_text(page).lower()
    if target in body_low:
        return True
    if target_canon and any(_canonical_email(found) == target_canon for found in _EMAIL_RE.findall(body_low)):
        return True

    try:
        nodes = page.locator('a[aria-label*="@"], button[aria-label*="@"]')
        for idx in range(min(nodes.count(), 5)):
            label = str(nodes.nth(idx).get_attribute("aria-label") or "").lower()
            if target in label:
                return True
            matched = _EMAIL_RE.findall(label)
            if matched:
                return any(_canonical_email(found) == target_canon for found in matched)
    except Exception:
        pass

    return False


def _is_logged_in(page: Any, context: Any, email: str) -> bool:
    if not _is_myaccount_authenticated_url(str(getattr(page, "url", "") or "")):
        return False
    if not _has_auth_cookies(context):
        return False
    return _page_matches_account_email(page, email)


def _is_osid_logged_in(page: Any, context: Any, email: str) -> bool:
    """识别已进入 myaccount 个人页且账号匹配、但暂仅持有 OSID/__Secure-OSID（缺 .google.com SID）的已登录态。"""
    if not _is_myaccount_authenticated_url(str(getattr(page, "url", "") or "")):
        return False
    if not _has_myaccount_osid_cookies(context):
        return False
    return _page_matches_account_email(page, email)


def _classify_page(
    page: Any,
    context: Any = None,
    email: str = "",
) -> Tuple[str, Any]:
    """
    单一真源页面状态分类器：一次采样 URL 与页面正文，按互斥优先级判定当前页面所属状态，
    消除多步骤函数重复探测导致的竞态误判（如 TOTP/SMS 串台、GDS 引导页误跳重输邮箱）。
    """
    url = str(getattr(page, "url", "") or "")
    low_url = url.lower()
    parsed = urlparse(low_url)
    host = parsed.netloc
    path = parsed.path or ""

    if (parsed.hostname or "") in ("127.0.0.1", "localhost") and path == "/oauth-callback":
        return "oauth_callback", None

    body_text = _body_text(page)
    low_body = _normalize_text(body_text)

    if context is not None and email and _is_logged_in(page, context, email):
        return "logged_in", None

    if context is not None and email and _is_osid_logged_in(page, context, email):
        return "logged_in_osid_only", None

    # 1. 终局拦截（不可自动通过，需明确提示并截图交给售后）
    if "/disabled" in low_url or any(
        h in low_body
        for h in (
            "your account has been disabled",
            "account disabled",
            "account is disabled",
            "your account is locked",
            "account has been locked",
            "account is locked",
            "账号已停用",
            "您的账号已停用",
            "您的账号已被停用",
            "账号已被停用",
            "账号已锁定",
            "您的账号已锁定",
            "您的账号已被锁定",
            "账号已被锁定",
            "访问权限已被锁定",
        )
    ):
        return "account_disabled", "该 Google 账号已被停用或锁定（账号本身异常，按规则不予退款）"

    if "/signin/rejected" in low_url or any(
        h in low_body
        for h in (
            "this browser or app may not be secure",
            "try using a different browser",
            "couldn't sign you in",
            "此浏览器或应用可能不安全",
            "请尝试使用其他浏览器",
            "无法让您登录",
        )
    ):
        return "browser_rejected", "当前账号暂无法通过自动验证，请稍后重试或联系客服"

    if any(h in low_body for h in ("couldn't find your google account", "找不到您的 google 账号", "找不到您的google账号")):
        return "account_not_found", "未找到该 Google 账号，请核对邮箱"

    pwd_loc = _first_visible(page, ('input[name="Passwd"]', 'input[type="password"]'))
    if (
        ("/challenge/pwd" in low_url or pwd_loc is not None)
        and any(h in low_body for h in _WRONG_PASSWORD_HINTS)
    ):
        if "发生了更改" in low_body or "was changed" in low_body:
            err_detail = _extract_google_error_text(page)
            return "wrong_password", err_detail or "账号密码已更改，请核对最新密码后重试"
        return "wrong_password", "账号密码错误，请核对后重试"

    # 先探测登录方式选择页的可用入口（TOTP / 短信 / 邮箱 / 备用码 / 手机点击等），
    # 仅当没有任何可用非扫码选项时，才因“扫码”选项触发 qr_verify 快速失败
    selection_mode = _is_selection_menu_page(low_url, low_body)
    auth_tile = _find_totp_selection_choice(page, selection_mode=selection_mode)
    sms_selection_el = (
        _find_sms_selection_choice(page)
        if (selection_mode and auth_tile is None)
        else None
    )
    has_usable_non_qr = bool(
        selection_mode
        and (
            auth_tile is not None
            or sms_selection_el is not None
            or _has_usable_selection_choice(page, exclude_totp=False)
        )
    )

    # 2. 扫码验证直接失败交售后（明确出现 /qrcode 或 g.co/verify 强特征，或无可见输入框时命中扫码文案/纯扫码选择页）
    strong_qr = _is_strong_qr_verify_page(low_url, low_body)
    weak_qr = (
        not strong_qr
        and _is_qr_verify_page(low_url, low_body)
        and (not selection_mode or not has_usable_non_qr)
    )
    if strong_qr or (
        weak_qr
        and pwd_loc is None
        and _first_visible(
            page,
            (
                "input#totpPin",
                'input[name="totpPin"]',
                "input#idvAnyPhonePin",
                'input[name="pin"]',
                "input#idvPin",
                'input[name="idvPin"]',
                "input#backupCodePin",
                "input#phoneNumberId",
                "input#knowledge-preregistered-email-response",
            ),
        )
        is None
    ):
        return "qr_verify", "当前账号触发手机扫码验证，系统暂不支持自动处理，请联系售后协助"

    # 3. 登录后引导/资料补全页（必须在邮箱/密码/手机选择器之前判定，防止 GDS 辅助邮箱框撞登录框）
    if (
        any(h in low_url for h in _DISMISS_INTERSTITIAL_HINTS)
        or (
            host in ("accounts.google.com", "gds.google.com")
            and "/challenge/" not in low_url
            and any(h in low_body for h in _DISMISS_BODY_HINTS)
        )
        or (
            host in ("accounts.google.com", "gds.google.com", "myaccount.google.com")
            and "/challenge/selection" not in low_url
            and any(h in low_body for h in _SELFIE_BODY_HINTS)
        )
    ):
        return "interstitial_dismiss", None

    if _SPEEDBUMP_URL_HINT in low_url and "/challenge/" not in low_url:
        return "interstitial_speedbump", None

    if host == "myaccount.google.com" and parsed.path.startswith("/intro"):
        return "intro_unauth", None

    # 4. 标准登录/2FA 步骤（TOTP 严格优先于 SMS 与 reCAPTCHA）
    totp_loc = _first_visible(page, ("input#totpPin", 'input[name="totpPin"]'))
    if "/challenge/totp" in low_url or totp_loc is not None:
        if any(h in low_body for h in ("wrong code", "invalid code", "验证码有误", "代码有误", "验证码错误")):
            return "invalid_totp", "两步验证码有误或已过期，请核对 2FA 密钥或重新获取 6 位验证码后重试"
        if totp_loc is not None:
            return "totp_input", totp_loc

    if pwd_loc is not None:
        return "password_input", pwd_loc

    if host != "gds.google.com" and "/challenge/captcha" not in low_url and "/challenge/recaptcha" not in low_url:
        email_selectors = (
            ("input#identifierId",)
            if "/challenge/" in low_url
            else ("input#identifierId", 'input[type="email"]')
        )
        email_loc = _first_visible(page, email_selectors)
        if email_loc is not None:
            return "email_input", email_loc

    is_oauth_consent_path = (
        host == "accounts.google.com"
        and ("/signin/oauth" in path or "/o/oauth2" in path)
        and "/challenge/" not in path
        and "chooseaccount" not in low_url
    )

    if (
        "/accountchooser" in low_url
        or "oauthchooseaccount" in low_url
        or (not is_oauth_consent_path and _first_visible(page, ("[data-identifier]",)) is not None)
    ):
        return "account_chooser", None

    if host == "accounts.google.com" and "/confirmidentifier" in low_url:
        return "confirm_identifier", None

    if is_oauth_consent_path:
        approve_btn = _first_visible(page, _OAUTH_APPROVE_SELECTORS)
        if approve_btn is not None:
            return "oauth_consent", approve_btn

    if auth_tile is not None:
        return "totp_selection", auth_tile

    # 5. 白名单交互挑战（reCAPTCHA / 手机 / 短信 / 设备安全码）
    if (
        "/challenge/captcha" in low_url
        or "/challenge/recaptcha" in low_url
        or _first_visible(page, ('iframe[src*="recaptcha"]', 'iframe[title*="reCAPTCHA"]', "#captchaimg", 'input[name="ca"]'))
        is not None
        or any(
            h in low_body
            for h in ("type the text you hear or see", "confirm you're not a robot", "请输入您看到或听到的文字", "人机身份验证", "证明您不是自动程序")
        )
    ):
        return "captcha", "触发 Google 人机验证（reCAPTCHA），需要人工处理"

    phone_loc = _first_visible(page, _PHONE_SELECTORS)
    if phone_loc is not None:
        return "phone_input", phone_loc

    recovery_email_loc = _detect_recovery_email_input(page, low_url=low_url, low_body=low_body)
    if recovery_email_loc is not None:
        return "recovery_email_input", recovery_email_loc

    sms_loc = _detect_sms_code_input(page, low_body=low_body, low_url=low_url)
    if sms_loc is not None:
        if _is_web_security_code_page(low_body):
            return "web_security_code", sms_loc
        if _is_device_security_code_page(low_url, low_body):
            return "device_security_code", sms_loc
        if _is_backup_code_page(low_url, low_body, sms_loc):
            return "backup_code_input", sms_loc
        if _is_email_code_page(low_url, low_body):
            return "email_code_input", sms_loc
        return "sms_code_input", sms_loc

    if _is_web_security_code_page(low_body):
        return "web_security_code", None

    if selection_mode and has_usable_non_qr:
        return "challenge_selection", sms_selection_el

    if sms_selection_el is not None:
        return "phone_send_choice", sms_selection_el

    if "/challenge/" in low_url and "/challenge/selection" not in low_url:
        has_send_target = bool(_MASKED_PHONE_RE.search(body_text)) or (
            "将验证码发送到" in low_body or "send a verification code to" in low_body or "get a verification code" in low_body
        )
        if has_send_target:
            choice_btn = _visible_button(page, _PHONE_SMS_CHOICE_BTN_RE)
            if choice_btn is not None and not _is_choice_disabled(choice_btn):
                return "phone_send_choice", choice_btn

    if any(h in low_url for h in ("/challenge/iap", "/challenge/ipp", "/challenge/idv", "/challenge/ootp")):
        return "phone_unknown", None

    if _is_device_prompt_page(low_url, low_body):
        return "device_prompt", None

    if "/challenge/" in low_url:
        return "other_challenge", None

    return "loading", None


def _detect_blocker(page: Any) -> Optional[Tuple[str, str]]:
    """兼容旧调用方与单测：直接基于 `_classify_page` 单一真源投影为阻断标签。"""
    kind, payload = _classify_page(page)
    if kind in ("account_disabled", "browser_rejected", "account_not_found", "wrong_password", "invalid_totp", "captcha", "qr_verify"):
        return kind, str(payload)
    if kind in (
        "phone_input",
        "phone_send_choice",
        "sms_code_input",
        "email_code_input",
        "backup_code_input",
        "recovery_email_input",
        "device_security_code",
        "web_security_code",
        "phone_unknown",
    ):
        return "phone_verify", "需要完成手机验证"
    return None


def _is_page_visually_busy(page: Any) -> bool:
    """探测页面是否仍处于加载进度条或 Material SPA 淡入淡出过渡态（不干扰简化测试桩返回值）。"""
    eval_fn = getattr(page, "evaluate", None)
    if not callable(eval_fn):
        return False
    try:
        res = eval_fn(
            """() => {
                if (document.readyState === 'loading') return { busy: true };
                const vis = (el) => {
                    const st = window.getComputedStyle(el);
                    if (!st || st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') < 0.05) {
                        return false;
                    }
                    const r = el.getBoundingClientRect();
                    return r.width > 2 && r.height >= 1;
                };
                const bars = document.querySelectorAll('[role="progressbar"], [aria-busy="true"]');
                for (const el of bars) {
                    if (el.getAttribute('aria-hidden') === 'true') continue;
                    if (vis(el)) return { busy: true };
                }
                const anchor = document.querySelector('h1') || document.querySelector('main');
                if (anchor) {
                    let cur = anchor;
                    for (let i = 0; i < 6 && cur && cur !== document.body; i++) {
                        const op = parseFloat(window.getComputedStyle(cur).opacity || '1');
                        if (op > 0 && op < 0.92) return { busy: true };
                        cur = cur.parentElement;
                    }
                }
                return { busy: false };
            }"""
        )
    except Exception:
        return False
    if isinstance(res, dict) and isinstance(res.get("busy"), bool):
        return bool(res["busy"])
    return False


def _probe_email_page_ready(page: Any) -> Optional[bool]:
    """探测 Google 登录首页前端脚本是否已就绪（W3C readyState=complete 或页面 JS 已自动聚焦 #identifierId）。

    返回值：
    - `True`  : 核心登录脚本已就绪，可安全输入并点击下一步；
    - `False` : 页面仍处于 SSR 初始态，外部核心 JS 尚在下载/初始化；
    - `None`  : 无法探测（如离线测试桩返回不相关结构），调用方应立即放行避免空等。
    """
    eval_fn = getattr(page, "evaluate", None)
    if not callable(eval_fn):
        return None
    try:
        res = eval_fn(
            """() => {
                const state = String(document.readyState || '');
                const activeId = (document.activeElement && document.activeElement.id) ? String(document.activeElement.id) : '';
                return {
                    email_ready: (state === 'complete') || (activeId === 'identifierId'),
                    ready_state: state,
                    active_id: activeId,
                };
            }"""
        )
    except Exception:
        return None
    if isinstance(res, dict) and isinstance(res.get("email_ready"), bool):
        return bool(res["email_ready"])
    return None


def _wait_email_page_ready(
    page: Any,
    *,
    timeout_sec: float = 28.0,
    controller: Optional[LoginInteractionController] = None,
    task_deadline: Optional[float] = None,
    loading_tip: str = "",
) -> str:
    """可取消地等待 Google 登录页核心脚本就绪，避免在弱网下抢跑点击无响应的 SSR 按钮。

    返回状态：`"ready"`（立即就绪）、`"ready_waited"`（等待后就绪）、`"timeout"`、`"task_timeout"`、`"cancelled"`。
    """
    initial = _probe_email_page_ready(page)
    if initial is None or initial is True:
        return "ready"

    if loading_tip:
        _notify_controller(controller, "running", loading_tip)
    start = time.monotonic()
    deadline = start + max(0.5, float(timeout_sec))
    if task_deadline is not None:
        deadline = min(deadline, float(task_deadline))

    while time.monotonic() < deadline:
        if _is_deadline_exceeded(task_deadline) or (controller is not None and controller.is_timed_out()):
            return "task_timeout"
        if controller is not None and controller.is_cancelled():
            return "cancelled"
        state = _probe_email_page_ready(page)
        if state is None or state is True:
            waited = time.monotonic() - start
            logger.info(f"[GoogleLogin] 登录页前端组件就绪 | waited={waited:.2f}s")
            return "ready_waited"
        _human_pause(180, 240, page=page)

    if _is_deadline_exceeded(task_deadline) or (controller is not None and controller.is_timed_out()):
        return "task_timeout"
    if controller is not None and controller.is_cancelled():
        return "cancelled"
    logger.warning(f"[GoogleLogin] 登录页前端组件等待达上限 ({timeout_sec:.0f}s)，继续尝试提交")
    return "timeout"


def _is_email_submit_busy(page: Any) -> bool:
    """判断点击邮箱下一步后页面是否仍处于有效提交加载态（复用进度条探测 + 按钮禁用态检测）。"""
    if _is_page_visually_busy(page):
        return True
    eval_fn = getattr(page, "evaluate", None)
    if not callable(eval_fn):
        return False
    try:
        res = eval_fn(
            """() => {
                const btn = document.querySelector('#identifierNext button');
                const disabled = !!(btn && (btn.disabled || btn.getAttribute('aria-disabled') === 'true'));
                return { submit_busy: disabled };
            }"""
        )
    except Exception:
        return False
    if isinstance(res, dict) and isinstance(res.get("submit_busy"), bool):
        return bool(res["submit_busy"])
    return False


def _terminal_body_rendered(kind: str, low_body: str) -> bool:
    """判断 URL 抢先触发型的终局页面是否已渲染出真实业务正文（避免仅凭页脚语言栏提前截出白卡/旧页）。"""
    if kind == "account_disabled":
        return any(
            h in low_body
            for h in (
                "your account has been disabled",
                "account disabled",
                "account is disabled",
                "your account is locked",
                "account has been locked",
                "account is locked",
                "账号已停用",
                "您的账号已停用",
                "您的账号已被停用",
                "账号已被停用",
                "账号已锁定",
                "您的账号已锁定",
                "您的账号已被锁定",
                "账号已被锁定",
                "访问权限已被锁定",
                "遭到停用",
                "停用",
                "锁定",
                "disabled",
                "locked",
            )
        )
    if kind == "browser_rejected":
        return any(
            h in low_body
            for h in (
                "无法登录",
                "无法让您登录",
                "couldn't sign you in",
                "couldn't sign in",
                "not be secure",
                "不安全",
                "其他浏览器",
                "different browser",
                "不足以",
                "enough info",
                "无法验证您的身份",
                "couldn't verify",
            )
        )
    if kind == "qr_verify":
        return any(h in low_body for h in ("二维码", "二維碼", "qr", "g.co/verify", "扫描", "掃描", "scan"))
    return bool(low_body)


def _wait_screenshot_ready(
    page: Any,
    kind: str,
    *,
    task_deadline: Optional[float] = None,
) -> None:
    """等待 SPA 加载条/淡出过渡结束及目标终局正文就绪后再截图留证。"""
    needs_target_text = kind in ("account_disabled", "browser_rejected", "qr_verify")
    max_polls = 16 if needs_target_text else 7
    for idx in range(max_polls):
        if page is None or page.is_closed() or _is_deadline_exceeded(task_deadline):
            return
        busy = _is_page_visually_busy(page)
        low_body = _normalize_text(_body_text(page))
        text_ok = _terminal_body_rendered(kind, low_body) if needs_target_text else True
        if text_ok and not busy:
            if idx == 0:
                return
            _human_pause(180, 240, page=page)
            if _is_deadline_exceeded(task_deadline) or not _is_page_visually_busy(page):
                return
        _human_pause(200, 260, page=page)


def _wait_state_change(
    page: Any,
    context: Any,
    email: str,
    from_kind: str,
    *,
    timeout_sec: float = 15.0,
    controller: Optional[LoginInteractionController] = None,
    task_deadline: Optional[float] = None,
    ignore_alerts: Optional[Set[str]] = None,
    done_check: Optional[Callable[[], bool]] = None,
) -> Tuple[str, Any, str]:
    """提交后等待页面离开当前状态或出现明确错误提示。返回 `(new_kind, payload, err_text)`。"""
    start = time.monotonic()
    deadline = start + timeout_sec
    if task_deadline is not None:
        deadline = min(deadline, float(task_deadline))
    while time.monotonic() < deadline:
        if _is_deadline_exceeded(task_deadline) or (controller is not None and controller.is_timed_out()):
            return "task_timeout", None, ""
        if controller is not None and controller.is_cancelled():
            return "cancelled", None, ""
        if done_check is not None:
            try:
                if done_check():
                    return "external_done", None, ""
            except Exception:
                pass
        kind, payload = _classify_page(page, context, email)
        if kind != from_kind and kind not in ("loading", "phone_unknown"):
            return kind, payload, ""
        elapsed = time.monotonic() - start
        if elapsed >= 0.8:
            err_txt = _extract_google_error_text(page, ignore_texts=ignore_alerts)
            if err_txt:
                # 实测 /challenge/iap 退回或二次试号时，旧报错 [role="alert"] 会残留在 DOM 中直至 RPC 返回；
                # 若命中提交前已存在的旧报错或页面仍在加载过渡，必须顺延等待，避免把上一次报错误判为本次被拒。
                is_stale_err = bool(ignore_alerts and _normalize_text(err_txt) in ignore_alerts)
                if is_stale_err and (elapsed < 3.0 or _is_page_visually_busy(page)):
                    _human_pause(150, 240, page=page)
                    continue
                if not is_stale_err and _is_page_visually_busy(page) and elapsed < 2.5:
                    _human_pause(150, 240, page=page)
                    continue
                re_kind, re_payload = _classify_page(page, context, email)
                if re_kind != from_kind and re_kind not in ("loading", "phone_unknown"):
                    return re_kind, re_payload, ""
                if from_kind == "totp_input":
                    # Material SPA 跳转过渡期内，旧页 input#totpPin 可能与新页提示短暂并存；
                    # 稍等片刻再复核，避免把已经跳往手机验证页的正常提交误判成 2FA 过期。
                    _human_pause(350, 450, page=page)
                    re_kind, re_payload = _classify_page(page, context, email)
                    if re_kind != from_kind and re_kind not in ("loading", "phone_unknown"):
                        return re_kind, re_payload, ""
                    err_txt = _extract_google_error_text(page, ignore_texts=ignore_alerts)
                    if not err_txt:
                        continue
                return re_kind, re_payload, err_txt
        _human_pause(150, 240, page=page)
    if _is_deadline_exceeded(task_deadline) or (controller is not None and controller.is_timed_out()):
        return "task_timeout", None, ""
    kind, payload = _classify_page(page, context, email)
    err_txt = _extract_google_error_text(page, ignore_texts=ignore_alerts)
    return kind, payload, err_txt


def _is_saved_session_page_active(page: Any, context: Any) -> bool:
    """判断页面是否处于带登录 Cookie 的有效 Google 已登录页面（不依赖邮箱文本精确匹配）。"""
    url = str(getattr(page, "url", "") or "").lower()
    parsed = urlparse(url)
    if not parsed.netloc:
        return False
    if "accounts.google.com" in parsed.netloc:
        return False
    if parsed.netloc == "myaccount.google.com" and parsed.path.startswith(_MYACCOUNT_NON_LOGGED_IN_PREFIXES):
        return False
    if _has_auth_cookies(context):
        return True
    return parsed.netloc == "myaccount.google.com" and _has_myaccount_osid_cookies(context)


def _wait_until_browser_closed(context: Any, page: Any, email: str = "") -> bool:
    """保持浏览器打开直到用户手动关闭窗口，期间检测窗口内是否已处于登录态。"""
    logged_in = False
    while True:
        try:
            pages = list(context.pages or [])
        except Exception:
            break
        if not pages:
            break

        if not logged_in:
            try:
                active = _is_logged_in(page, context, email) if email else _is_saved_session_page_active(page, context)
                if active:
                    logged_in = True
                    target_desc = email or "saved_profile"
                    logger.info(f"[GoogleLogin] 检测到窗口内已处于登录态，关闭浏览器即可保存退出 | target={target_desc}")
            except Exception:
                pass

        try:
            pages[-1].wait_for_event("close", timeout=1000)
        except Exception:
            continue
    return logged_in


def _submit_with_next(page: Any, next_selectors: Sequence[str], input_loc: Any) -> None:
    btn = _first_visible(page, next_selectors, timeout_ms=800)
    if btn is not None:
        _human_click(page, btn)
        return
    try:
        input_loc.press("Enter", timeout=3000)
    except Exception:
        page.keyboard.press("Enter")


def _read_viewport_size(page: Any) -> Tuple[float, float]:
    """查询一次浏览器 CSS 视口宽高，供高频率点击坐标映射复用。"""
    vw, vh = 1280.0, 720.0
    eval_fn = getattr(page, "evaluate", None)
    if callable(eval_fn):
        try:
            dims = eval_fn("() => ({w: window.innerWidth || 1280, h: window.innerHeight || 720})")
            if isinstance(dims, dict):
                vw = max(100.0, float(dims.get("w") or 1280.0))
                vh = max(100.0, float(dims.get("h") or 720.0))
        except Exception:
            pass
    return vw, vh


def _click_normalized_viewport(
    page: Any,
    nx: float,
    ny: float,
    *,
    viewport: Optional[Tuple[float, float]] = None,
) -> None:
    """将前端归一化坐标 (0~1) 映射到浏览器 CSS 视口坐标并执行拟真低延迟物理点击。"""
    vw, vh = viewport if viewport is not None else _read_viewport_size(page)
    tx = max(1.0, min(vw - 1.0, float(nx) * vw))
    ty = max(1.0, min(vh - 1.0, float(ny) * vh))
    mouse = page.mouse
    mouse.move(tx, ty, steps=random.randint(3, 5))
    _human_pause(15, 35, page=page)
    mouse.down()
    _human_pause(20, 45, page=page)
    mouse.up()


def _interact_live_challenge(
    page: Any,
    context: Any,
    email: str,
    controller: LoginInteractionController,
    *,
    stay_kinds: Sequence[str],
    initial_prompt: str,
    done_prompt: str,
    timeout_tag: str = "captcha_timeout",
    timeout_error: str = "人机验证等待超时，请重试",
    require_challenge_path: bool = False,
    timeout_sec: float = 300.0,
    task_deadline: Optional[float] = None,
    timeout_msg: str = "本次验证已超过 5 分钟总时限，已自动停止",
    last_frame_out: Optional[List[bytes]] = None,
    done_check: Optional[Callable[[], bool]] = None,
) -> Optional[Tuple[str, str]]:
    """
    受控实时点击交互引擎（单一真源）：通过 CDP Screencast 推流并中继点击，直到页面离开 `stay_kinds`。
    当 `require_challenge_path=True` 时，仅允许在 `accounts.google.com/.../challenge/...`（非密码页）推流与点击。
    """
    if require_challenge_path and not _is_safe_live_challenge_url(str(getattr(page, "url", "") or "")):
        return None

    now_start = time.monotonic()
    effective_deadline = now_start + timeout_sec
    if task_deadline is not None:
        effective_deadline = min(effective_deadline, float(task_deadline))

    controller.set_action_deadline_until(effective_deadline)
    controller.set_state("need_captcha", initial_prompt)

    viewport = list(_read_viewport_size(page))
    cdp: Any = None
    pending_frames: List[Tuple[int, str, Dict[str, Any]]] = []
    got_screencast_frame = False

    new_cdp_fn = getattr(context, "new_cdp_session", None)
    if callable(new_cdp_fn):
        try:
            cdp = new_cdp_fn(page)

            def _on_screencast_frame(params: Dict[str, Any]) -> None:
                # 仅入队不重入 cdp.send，避免 Playwright 同步 greenlet 回调冲突
                sid = params.get("sessionId")
                data = params.get("data")
                if sid is not None and data:
                    pending_frames.append((int(sid), str(data), dict(params.get("metadata") or {})))

            cdp.on("Page.screencastFrame", _on_screencast_frame)
            cdp.send(
                "Page.startScreencast",
                {
                    "format": "jpeg",
                    "quality": CAPTCHA_SCREENCAST_QUALITY,
                    "maxWidth": CAPTCHA_SCREENCAST_MAX_WIDTH,
                    "maxHeight": CAPTCHA_SCREENCAST_MAX_HEIGHT,
                    "everyNthFrame": 1,
                },
            )
        except Exception as exc:
            logger.debug(f"[GoogleLogin] CDP Screencast 启动降级为截图轮询: {exc}")
            if cdp is not None:
                try:
                    cdp.detach()
                except Exception:
                    pass
                cdp = None

    next_capture_mono = 0.0
    burst_until_mono = 0.0
    next_dom_check_mono = 0.0
    last_url = str(getattr(page, "url", "") or "")
    entered_mono = time.monotonic()
    allowed_stay = tuple(stay_kinds)

    try:
        while time.monotonic() < effective_deadline:
            if controller.is_timed_out() or _is_deadline_exceeded(task_deadline):
                return "task_timeout", timeout_msg
            if controller.is_cancelled():
                controller.set_state("running", "任务已取消")
                return "cancelled", "核验任务已取消"

            if require_challenge_path and not _is_safe_live_challenge_url(str(getattr(page, "url", "") or "")):
                controller.set_state("running", done_prompt)
                return None

            now_mono = time.monotonic()
            had_click = False
            try:
                nx, ny = controller.click_queue.get_nowait()
                try:
                    _click_normalized_viewport(page, nx, ny, viewport=(viewport[0], viewport[1]))
                    had_click = True
                except Exception as exc:
                    logger.warning(f"[GoogleLogin] 转发前端点击失败: {exc}")
            except queue.Empty:
                pass

            if had_click:
                now_mono = time.monotonic()
                next_capture_mono = 0.0
                burst_until_mono = now_mono + CAPTCHA_BURST_WINDOW_SEC
                next_dom_check_mono = min(next_dom_check_mono, now_mono + 0.15)

            if cdp is not None and pending_frames:
                batch = list(pending_frames)
                pending_frames.clear()
                for sid, _data, _meta in batch:
                    try:
                        cdp.send("Page.screencastFrameAck", {"sessionId": sid})
                    except Exception:
                        pass
                _last_sid, last_b64, last_meta = batch[-1]
                try:
                    dw = float(last_meta.get("deviceWidth") or 0)
                    dh = float(last_meta.get("deviceHeight") or 0)
                    if dw > 100.0 and dh > 100.0:
                        viewport[0] = dw
                        viewport[1] = dh
                    jpg = base64.b64decode(last_b64)
                    if last_frame_out is not None and jpg:
                        last_frame_out[:] = [jpg]
                    controller.update_frame(jpg, fmt="jpeg")
                    got_screencast_frame = True
                except Exception:
                    pass

            need_fallback_capture = (cdp is None) or (
                not got_screencast_frame and (now_mono - entered_mono) >= 0.12
            )
            if need_fallback_capture and (had_click or now_mono >= next_capture_mono):
                try:
                    if cdp is not None:
                        res = cdp.send(
                            "Page.captureScreenshot",
                            {"format": "jpeg", "quality": CAPTCHA_FRAME_JPEG_QUALITY},
                        )
                        jpg = base64.b64decode(res["data"])
                    else:
                        jpg = page.screenshot(
                            type="jpeg",
                            quality=CAPTCHA_FRAME_JPEG_QUALITY,
                            full_page=False,
                        )
                    if last_frame_out is not None and jpg:
                        last_frame_out[:] = [jpg]
                    controller.update_frame(jpg, fmt="jpeg")
                except Exception:
                    pass
                interval = CAPTCHA_BURST_CAPTURE_SEC if now_mono < burst_until_mono else CAPTCHA_IDLE_CAPTURE_SEC
                next_capture_mono = time.monotonic() + interval

            cur_url = str(getattr(page, "url", "") or "")
            if cur_url != last_url or now_mono >= next_dom_check_mono:
                last_url = cur_url
                next_dom_check_mono = now_mono + CAPTCHA_DOM_CHECK_INTERVAL_SEC

                if done_check is not None:
                    try:
                        if done_check():
                            controller.set_state("running", done_prompt)
                            return None
                    except Exception:
                        pass
                kind, _payload = _classify_page(page, context, email)
                if kind in ("logged_in", "logged_in_osid_only"):
                    controller.set_state("running", done_prompt)
                    return None
                if kind not in allowed_stay:
                    controller.set_state("running", done_prompt)
                    return None

            if controller.click_queue.empty():
                t_pump0 = time.monotonic()
                wait_fn = getattr(page, "wait_for_timeout", None)
                if callable(wait_fn):
                    try:
                        wait_fn(CAPTCHA_LOOP_PUMP_MS)
                    except Exception:
                        time.sleep(CAPTCHA_LOOP_PUMP_MS / 1000.0)
                else:
                    time.sleep(CAPTCHA_LOOP_PUMP_MS / 1000.0)
                if (time.monotonic() - t_pump0) < 0.005:
                    time.sleep(0.01)
    finally:
        if cdp is not None:
            try:
                cdp.send("Page.stopScreencast")
            except Exception:
                pass
            try:
                cdp.detach()
            except Exception:
                pass

    if _is_deadline_exceeded(task_deadline) or controller.is_timed_out():
        return "task_timeout", timeout_msg
    return timeout_tag, timeout_error


def _interact_captcha(
    page: Any,
    context: Any,
    email: str,
    controller: LoginInteractionController,
    timeout_sec: float = 300.0,
    *,
    task_deadline: Optional[float] = None,
    timeout_msg: str = "本次验证已超过 5 分钟总时限，已自动停止",
    done_check: Optional[Callable[[], bool]] = None,
) -> Optional[Tuple[str, str]]:
    """白名单 1：通过 CDP Screencast 推流人机验证画面并中继用户点击，直到脱离人机验证页。"""
    return _interact_live_challenge(
        page,
        context,
        email,
        controller,
        stay_kinds=("captcha", "loading"),
        initial_prompt="请直接在下方画面中点击验证框或按提示选图",
        done_prompt="人机验证已通过，正在继续下一步...",
        timeout_tag="captcha_timeout",
        timeout_error="人机验证等待超时，请重试",
        require_challenge_path=False,
        timeout_sec=timeout_sec,
        task_deadline=task_deadline,
        timeout_msg=timeout_msg,
        done_check=done_check,
    )


def _wait_user_input_any(
    controller: LoginInteractionController,
    expected_kinds: Sequence[str],
    timeout_sec: float,
    *,
    deadline_mono: Optional[float] = None,
    should_abort: Optional[Callable[[], bool]] = None,
    abort_check_interval_sec: float = 0.3,
) -> Optional[Tuple[str, str]]:
    expected = set(expected_kinds)
    deadline = deadline_mono if deadline_mono is not None else (time.monotonic() + timeout_sec)
    check_interval = max(0.05, float(abort_check_interval_sec))
    next_abort_check = time.monotonic() + check_interval
    while time.monotonic() < deadline:
        if controller.is_cancelled() or controller.is_timed_out():
            return None
        now = time.monotonic()
        if should_abort is not None and now >= next_abort_check:
            try:
                if should_abort():
                    return None
            except Exception:
                pass
            next_abort_check = time.monotonic() + check_interval
        rem = max(0.02, min(0.25, deadline - time.monotonic()))
        try:
            kind, val = controller.input_queue.get(timeout=rem)
            if kind in expected and val:
                return kind, val
        except queue.Empty:
            continue
    return None


def _wait_user_input(
    controller: LoginInteractionController,
    expected_kind: str,
    timeout_sec: float,
    *,
    deadline_mono: Optional[float] = None,
    should_abort: Optional[Callable[[], bool]] = None,
    abort_check_interval_sec: float = 0.3,
) -> Optional[str]:
    item = _wait_user_input_any(
        controller,
        (expected_kind,),
        timeout_sec,
        deadline_mono=deadline_mono,
        should_abort=should_abort,
        abort_check_interval_sec=abort_check_interval_sec,
    )
    return item[1] if item is not None else None


def normalize_phone_number(raw_phone: str) -> Tuple[str, bool]:
    """
    规范化手机号并默认补全中国区号 `+86`。
    返回 `(规范化国际格式手机号, 是否为中国号码)`。
    """
    cleaned = re.sub(r"[\s\-()]+", "", str(raw_phone or "").strip())
    if not cleaned:
        raise ValueError("手机号不能为空")

    if cleaned.startswith("+"):
        digits = re.sub(r"\D+", "", cleaned[1:])
        if not digits:
            raise ValueError("手机号格式无效")
        return f"+{digits}", digits.startswith("86")

    if cleaned.startswith("00") and len(cleaned) > 2:
        digits = re.sub(r"\D+", "", cleaned[2:])
        if not digits:
            raise ValueError("手机号格式无效")
        return f"+{digits}", digits.startswith("86")

    digits = re.sub(r"\D+", "", cleaned)
    if not digits:
        raise ValueError("手机号格式无效")
    if len(digits) == 13 and digits.startswith("861"):
        return f"+{digits}", True
    return f"+86{digits}", True


def _select_china_country(page: Any) -> None:
    """若页面存在国家/地区选择框且当前非中国(+86)，优先切换为中国(+86)。"""
    # 1. 原生 <select> 下拉框（经典 Google 验证页）
    for sel in ("select#countryList", 'select[name="country"]', 'select[aria-label*="国家"]', 'select[aria-label*="Country"]', "select"):
        try:
            loc = page.locator(sel).first
            if loc.count() == 0 or not loc.is_visible(timeout=200):
                continue
            eval_fn = getattr(loc, "evaluate", None)
            if callable(eval_fn):
                cn_val = eval_fn(
                    """(s) => {
                        const opts = Array.from(s.options || []);
                        const match = opts.find(o => o.value === 'CN' || /\\+86|中国|China/i.test(o.text || ''));
                        return match ? match.value : '';
                    }"""
                )
                if cn_val:
                    loc.select_option(value=str(cn_val))
                    _human_pause(250, 450, page=page)
                    return
        except Exception:
            continue

    # 2. Material 自定义下拉框（新版 Google 手机验证页）
    trigger = _first_visible(
        page,
        (
            '[aria-label*="国家"]',
            '[aria-label*="Country"]',
            '[aria-label*="country"]',
            'div#countryList[role="listbox"]',
            'div[role="listbox"]',
            '[role="combobox"]',
        ),
        timeout_ms=200,
    )
    if trigger is None:
        return
    try:
        cur_txt = f"{trigger.get_attribute('aria-label') or ''} {trigger.inner_text(timeout=300) or ''}"
        if _CN_OPTION_RE.search(cur_txt):
            return
        _human_click(page, trigger)
        _human_pause(300, 500, page=page)

        for opt_sel in ('[role="option"][data-value="CN"]', '[data-country-code="CN"]', 'li[data-value="CN"]'):
            opt = _first_visible(page, (opt_sel,), timeout_ms=400)
            if opt is not None:
                _human_click(page, opt)
                _human_pause(250, 450, page=page)
                return

        opts = page.locator('[role="option"], li[role="menuitem"], [data-value]').filter(has_text=_CN_OPTION_RE)
        for idx in range(min(opts.count(), 5)):
            cand = opts.nth(idx)
            if cand.is_visible(timeout=300):
                _human_click(page, cand)
                _human_pause(250, 450, page=page)
                return

        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
    except Exception:
        pass


def _format_phone_retry_prompt(err_txt: str) -> str:
    low = _normalize_text(err_txt)
    if any(k in low for k in ("次数过多", "too many", "already used", "already been used")):
        return "该手机号用于验证次数过多，请换一个新手机号重试（默认 +86，直接填 11 位即可；其他国家请加 +区号）"
    if any(k in low for k in ("不一致", "不匹配", "does not match", "doesn't match")):
        return f"{err_txt} — 请核对原绑定号码后重试（海外号码务必以 +区号 开头，如美国 +1）"
    if err_txt:
        return f"{err_txt} — 请换一个新手机号重试（默认 +86，直接填 11 位即可；其他国家请加 +区号）"
    return "该手机号无法通过验证，请换一个新手机号重试（默认 +86，直接填 11 位即可；其他国家请加 +区号）"


def _mask_phone_tail(phone: str) -> str:
    digits = re.sub(r"\D+", "", str(phone or ""))
    return f"尾号{digits[-4:]}" if len(digits) >= 4 else "未知号码"


def _format_code_retry_prompt(
    err_txt: str,
    *,
    is_device_security_code: bool = False,
    is_web_security_code: bool = False,
    code_mode: str = "",
) -> str:
    mode = code_mode or (
        "web_security_code"
        if is_web_security_code
        else ("device_security_code" if is_device_security_code else "sms")
    )
    prefix = f"{err_txt} — " if err_txt else ""
    if mode == "web_security_code":
        return f"{prefix}请核对 g.co/sc 页面显示的验证码后重新输入"
    if mode == "device_security_code":
        return f"{prefix}请核对手机上的 10 位安全码后重新输入（注意区分数字 0 与字母 O）"
    if mode == "email":
        return f"{prefix}请核对邮箱收到的验证码后重新输入"
    if mode == "backup_code":
        return f"{prefix}请核对保存的 8 位备用验证码后重新输入"
    if mode == "recovery_email":
        return f"{prefix}请核对完整辅助邮箱地址后重新输入"
    if err_txt:
        return f"{err_txt} — 请核对短信验证码后重新输入"
    return "验证码校验未通过，请核对后重新输入"


def _interact_phone_input(
    page: Any,
    context: Any,
    email: str,
    controller: LoginInteractionController,
    timeout_sec: float = 300.0,
    *,
    task_deadline: Optional[float] = None,
    timeout_msg: str = "本次验证已超过 5 分钟总时限，已自动停止",
) -> Optional[Tuple[str, str]]:
    """白名单 2：输入手机号（支持原绑定尾号提醒、基线去重报错及有限次原地换号）。"""
    body_now = _body_text(page)
    masked_tail = _extract_masked_phone_tail(body_now)
    if masked_tail:
        if re.search(r"\(\s*[•*·●‧∙]{3}\s*\)", body_now):
            prompt_msg = (
                f"Google 需要确认您账号原绑定的手机号（尾号 {masked_tail}），"
                "请填写完整手机号（北美/海外号码请务必以 +区号 开头，如美国填 +1...；中国大陆默认 +86）"
            )
        else:
            prompt_msg = (
                f"Google 需要确认您账号原绑定的手机号（尾号 {masked_tail}），"
                "请填写完整手机号（默认 +86，直接填 11 位即可；其他国家请以 +区号 开头，如美国 +1）"
            )
    else:
        prompt_msg = "需要验证手机短信，默认 +86（直接填 11 位手机号即可；其他国家请以 +区号 开头）"

    stage_deadline = time.monotonic() + timeout_sec
    if task_deadline is not None:
        stage_deadline = min(stage_deadline, float(task_deadline))

    attempts_used = 0
    while attempts_used < _MAX_PHONE_ATTEMPTS:
        if controller.is_timed_out() or _is_deadline_exceeded(task_deadline):
            return "task_timeout", timeout_msg
        if time.monotonic() >= stage_deadline:
            return "phone_timeout", "等待输入手机号超时"

        phone_loc = _first_visible(page, _PHONE_SELECTORS, timeout_ms=3000)
        if phone_loc is None:
            cur_kind, _ = _classify_page(page, context, email)
            if cur_kind not in ("phone_input", "loading"):
                return None
            return "phone_input_missing", "当前页面需要手机或身份验证，请查看下方截图"

        shot_bytes = _capture_screenshot_bytes(page)
        controller.set_action_deadline_until(stage_deadline)
        controller.set_state("need_phone", prompt_msg, context_screenshot_bytes=shot_bytes)
        raw_phone = _wait_user_input(controller, "phone", timeout_sec, deadline_mono=stage_deadline)
        if not raw_phone:
            if controller.is_timed_out() or _is_deadline_exceeded(task_deadline):
                return "task_timeout", timeout_msg
            if controller.is_cancelled():
                return "cancelled", "页面已关闭或已取消验证"
            return "phone_timeout", "等待输入手机号超时"

        try:
            phone_number, is_china = normalize_phone_number(raw_phone)
        except ValueError as exc:
            prompt_msg = f"{exc}，请重新输入手机号（默认 +86，直接填 11 位数字即可）"
            continue

        attempts_used += 1
        tail = _mask_phone_tail(phone_number)
        controller.record_audit("phone_submit", f"第{attempts_used}次提交手机号({tail})")
        controller.set_state("running", "正在提交手机号并发送验证码，请稍候...")

        pre_alerts = _snapshot_alert_texts(page)
        if is_china:
            _select_china_country(page)
        # 用户等待期间页面可能已自动跳转，提交前必须重新获取可见手机号输入框
        phone_loc = _first_visible(page, _PHONE_SELECTORS, timeout_ms=2000)
        if phone_loc is None:
            cur_kind, _ = _classify_page(page, context, email)
            if cur_kind not in ("phone_input", "loading"):
                return None
            return "phone_input_missing", "当前页面需要手机或身份验证，请查看下方截图"
        _human_type(page, phone_loc, phone_number)
        _human_pause(220, 420, page=page)

        next_btn = _first_visible(page, ("#idvanyphonecollectNext button", "#idvanyphonecollectNext"))
        if next_btn is not None:
            _human_click(page, next_btn)
        else:
            btn = _visible_button(page, _PHONE_SUBMIT_RE)
            if btn is not None:
                _human_click(page, btn)
            else:
                try:
                    phone_loc.press("Enter", timeout=3000)
                except Exception:
                    page.keyboard.press("Enter")

        new_kind, _payload, err_txt = _wait_state_change(
            page,
            context,
            email,
            "phone_input",
            timeout_sec=15.0,
            controller=controller,
            task_deadline=task_deadline,
            ignore_alerts=pre_alerts,
        )
        if new_kind == "task_timeout":
            return "task_timeout", timeout_msg
        if new_kind == "cancelled":
            return "cancelled", "验证已取消"
        if new_kind not in ("phone_input", "loading", "phone_unknown") and not err_txt:
            return None

        if controller.is_timed_out() or _is_deadline_exceeded(task_deadline):
            return "task_timeout", timeout_msg

        can_retry_phone = (
            attempts_used < _MAX_PHONE_ATTEMPTS
            and time.monotonic() < stage_deadline
            and _first_visible(page, _PHONE_SELECTORS, timeout_ms=400) is not None
            and (not err_txt or any(h in _normalize_text(err_txt) for h in _PHONE_RETRYABLE_HINTS))
        )
        if can_retry_phone:
            prompt_msg = _format_phone_retry_prompt(err_txt)
            controller.record_audit("phone_rejected", f"第{attempts_used}次手机号({tail})被拒: {err_txt or '未进入短信页'}")
            logger.warning(
                f"[GoogleLogin] 手机号不可用，回退等待换号 ({attempts_used}/{_MAX_PHONE_ATTEMPTS}) | email={email} | 提示={err_txt}"
            )
            continue

        return "phone_submit_failed", f"手机号提交失败：{err_txt or '该手机号暂无法接收验证码，请换号重试或查看截图'}"

    return "phone_submit_failed", "多次更换手机号均未通过验证，请查看下方截图"


def _interact_code_input(
    page: Any,
    context: Any,
    email: str,
    controller: LoginInteractionController,
    *,
    is_device_security_code: bool = False,
    is_web_security_code: bool = False,
    code_mode: str = "",
    initial_notice: str = "",
    context_screenshot_bytes: bytes = b"",
    fallback_phone_tail: str = "",
    timeout_sec: float = 300.0,
    task_deadline: Optional[float] = None,
    timeout_msg: str = "本次验证已超过 5 分钟总时限，已自动停止",
    done_check: Optional[Callable[[], bool]] = None,
) -> Optional[Tuple[str, str]]:
    """白名单 3：输入短信/邮箱/备用码/安全码/辅助邮箱确认（支持对应参考截图展示及“换其他验证方式”）。"""
    mode = code_mode or (
        "web_security_code"
        if is_web_security_code
        else ("device_security_code" if is_device_security_code else "sms")
    )
    body_text = _body_text(page)
    page_tail = ""
    shot_bytes = b""
    if mode == "web_security_code":
        prompt_msg = "当前需要一次性验证码：请按下方截图提示，在另一台已登录设备或新窗口打开 g.co/sc 获取验证码后输入"
        running_msg = "正在校验一次性验证码，请稍候..."
        fail_prefix = "验证码校验失败"
        expected_kind = "web_security_code"
        shot_bytes = _capture_screenshot_bytes(page)
    elif mode == "device_security_code":
        dev = _extract_device_name(body_text)
        dev_hint = f"「{dev}」" if dev else "已绑定手机"
        prompt_msg = (
            f"当前需要设备安全码（非短信）：请打开您 {dev_hint} 的"
            "「设置 → Google → 管理您的 Google 账号 → 安全性与登录 → 安全码」，输入显示的 10 位安全码"
        )
        running_msg = "正在校验设备安全码，请稍候..."
        fail_prefix = "设备安全码校验失败"
        expected_kind = "device_security_code"
        shot_bytes = _capture_screenshot_bytes(page)
    elif mode == "email":
        masked_email = _extract_masked_email_hint(body_text)
        email_hint = f"（{masked_email}）" if masked_email else ""
        prompt_msg = f"邮箱验证码已发送{email_hint}，请查看邮箱收件箱（含垃圾邮件）并输入收到的验证码"
        running_msg = "正在校验邮箱验证码，请稍候..."
        fail_prefix = "邮箱验证码校验失败"
        expected_kind = "email_code_input"
        shot_bytes = _capture_screenshot_bytes(page)
    elif mode == "backup_code":
        prompt_msg = "当前需要 8 位备用验证码，请查看下方截图并输入您保存的 8 位数备用验证码"
        running_msg = "正在校验备用验证码，请稍候..."
        fail_prefix = "备用验证码校验失败"
        expected_kind = "backup_code_input"
        shot_bytes = _capture_screenshot_bytes(page)
    elif mode == "recovery_email":
        masked_email = _extract_masked_email_hint(body_text)
        email_hint = f"（提示：{masked_email}）" if masked_email else ""
        prompt_msg = f"请确认该账号绑定的完整辅助邮箱{email_hint}，可对照下方截图输入"
        running_msg = "正在验证辅助邮箱，请稍候..."
        fail_prefix = "辅助邮箱验证失败"
        expected_kind = "recovery_email_input"
        shot_bytes = _capture_screenshot_bytes(page)
    else:
        page_tail = _extract_masked_phone_tail(body_text)
        tail = page_tail or str(fallback_phone_tail or "").strip()
        tail_hint = f"（尾号 {tail}）" if tail else ""
        current_shot = _capture_screenshot_bytes(page)
        # 若自动点击了“通过 ••• 接收验证码”但后续输码页未直接展示尾号数字，优先展示含完整号码的选择页截图
        if page_tail and current_shot:
            shot_bytes = current_shot
        elif context_screenshot_bytes:
            shot_bytes = context_screenshot_bytes
        else:
            shot_bytes = current_shot
        if shot_bytes:
            prompt_msg = f"验证码短信已发送{tail_hint}，请查看下方截图确认接收号码后输入收到的短信验证码"
        else:
            prompt_msg = f"验证码短信已发送{tail_hint}，请输入收到的短信验证码"
        running_msg = "正在校验短信验证码，请稍候..."
        fail_prefix = "短信验证码校验失败"
        expected_kind = "sms_code_input"

    if initial_notice:
        prompt_msg = f"{initial_notice} — {prompt_msg}"

    code_kinds = (
        "sms_code_input",
        "email_code_input",
        "backup_code_input",
        "recovery_email_input",
        "device_security_code",
        "web_security_code",
    )
    stage_deadline = time.monotonic() + timeout_sec
    if task_deadline is not None:
        stage_deadline = min(stage_deadline, float(task_deadline))

    def _find_active_input() -> Optional[Any]:
        return _detect_recovery_email_input(page) if mode == "recovery_email" else _detect_sms_code_input(page)

    for attempt in range(1, _MAX_CODE_ATTEMPTS + 1):
        if controller.is_timed_out() or _is_deadline_exceeded(task_deadline):
            return "task_timeout", timeout_msg
        if time.monotonic() >= stage_deadline:
            return "sms_timeout", "等待输入验证码超时"

        sms_loc = _find_active_input()
        if sms_loc is None:
            cur_kind, _ = _classify_page(page, context, email)
            if cur_kind not in (*code_kinds, "loading"):
                return None
            return "sms_input_missing", "未能识别输入框，请查看下方截图"

        if attempt > 1:
            shot_bytes = _capture_screenshot_bytes(page) or shot_bytes

        controller.set_action_deadline_until(stage_deadline)
        controller.set_state("need_sms_code", prompt_msg, context_screenshot_bytes=shot_bytes)
        in_item = _wait_user_input_any(controller, ("sms_code", "sms_action"), timeout_sec, deadline_mono=stage_deadline)
        if in_item is None:
            if controller.is_timed_out() or _is_deadline_exceeded(task_deadline):
                return "task_timeout", timeout_msg
            if controller.is_cancelled():
                return "cancelled", "页面已关闭或已取消验证"
            return "sms_timeout", "等待输入验证码超时"

        in_kind, raw_val = in_item
        if in_kind == "sms_action" and raw_val == "try_another_way":
            controller.set_state("running", "正在尝试切换其他验证方式...")
            return "switch_method", ""

        if mode == "recovery_email":
            clean_code = raw_val.strip()
        else:
            clean_code = re.sub(r"^\s*g-\s*", "", raw_val, flags=re.IGNORECASE).strip()
            clean_code = re.sub(r"[\s\-]+", "", clean_code) or raw_val.strip()
        controller.set_state("running", running_msg)

        pre_alerts = _snapshot_alert_texts(page)
        # 提交前重新探测验证码输入框，防止等待期间页面已跳走导致对旧句柄超时报错
        sms_loc = _find_active_input()
        if sms_loc is None:
            cur_kind, _ = _classify_page(page, context, email)
            if cur_kind not in (*code_kinds, "loading"):
                return None
            return "sms_input_missing", "未能识别输入框，请查看下方截图"
        _human_type(page, sms_loc, clean_code)
        _human_pause(220, 420, page=page)

        sms_next = _first_visible(page, ("#idvPreregisteredPhoneNext button", "#idvanyphoneverifyNext button"))
        if sms_next is not None:
            _human_click(page, sms_next)
        else:
            btn = _visible_button(page, _SMS_SUBMIT_RE)
            if btn is not None:
                _human_click(page, btn)
            else:
                try:
                    sms_loc.press("Enter", timeout=3000)
                except Exception:
                    page.keyboard.press("Enter")

        new_kind, _payload, err_txt = _wait_state_change(
            page,
            context,
            email,
            expected_kind,
            timeout_sec=15.0,
            controller=controller,
            task_deadline=task_deadline,
            ignore_alerts=pre_alerts,
            done_check=done_check,
        )
        if new_kind == "task_timeout":
            return "task_timeout", timeout_msg
        if new_kind == "cancelled":
            return "cancelled", "验证已取消"
        if new_kind not in (*code_kinds, "loading", "phone_unknown") and not err_txt:
            return None

        if controller.is_timed_out() or _is_deadline_exceeded(task_deadline):
            return "task_timeout", timeout_msg

        retry_hints = (
            (*_CODE_RETRYABLE_HINTS, "不匹配", "不符", "找不到", "match")
            if mode == "recovery_email"
            else _CODE_RETRYABLE_HINTS
        )
        can_retry_code = (
            attempt < _MAX_CODE_ATTEMPTS
            and time.monotonic() < stage_deadline
            and bool(err_txt)
            and any(h in _normalize_text(err_txt) for h in retry_hints)
            and _find_active_input() is not None
        )
        if can_retry_code:
            prompt_msg = _format_code_retry_prompt(
                err_txt,
                code_mode=mode,
            )
            controller.record_audit("code_rejected", f"第{attempt}次验证输入被拒: {err_txt}")
            continue

        return "sms_code_failed", f"{fail_prefix}：{err_txt or '校验未通过，请查看截图'}"

    return "sms_code_failed", f"{fail_prefix}：多次输入均未通过，请查看下方截图"


def _click_try_another_way(
    page: Any,
    context: Any,
    email: str,
    from_kind: str,
    *,
    controller: Optional[LoginInteractionController] = None,
    task_deadline: Optional[float] = None,
    timeout_sec: float = 10.0,
) -> Tuple[str, Any, str]:
    """尝试滚动页面并点击“试试其他方式”，等待页面真正离开当前挑战。"""
    try:
        eval_fn = getattr(page, "evaluate", None)
        if callable(eval_fn):
            eval_fn("() => window.scrollTo(0, document.body ? document.body.scrollHeight : 9999)")
    except Exception:
        pass

    try_btn = _visible_button(page, _TRY_ANOTHER_WAY_RE)
    if try_btn is None:
        return "not_found", None, ""

    pre_alerts = _snapshot_alert_texts(page)
    clicked = _safe_click(page, try_btn, desc="try_another_way")
    if not clicked:
        try:
            try_btn.click(timeout=5000)
            clicked = True
        except Exception as exc:
            logger.warning(f"[GoogleLogin] 点击试试其他方式失败: {exc}")
            return "click_failed", None, ""

    return _wait_state_change(
        page,
        context,
        email,
        from_kind,
        timeout_sec=timeout_sec,
        controller=controller,
        task_deadline=task_deadline,
        ignore_alerts=pre_alerts,
    )


def _find_bindable_phone_selection_choice(page: Any) -> Optional[Any]:
    """在点击“更多方式”后的验证方式选择页，寻找可绑定/输入新手机号的短信入口（复用单一选择遍历器并直接跳过锁死尾号项）。"""
    exclude_masked = re.compile(
        f"(?:{_SMS_SELECTION_EXCLUDE_RE.pattern}|{_MASKED_PHONE_RE.pattern})",
        re.IGNORECASE,
    )
    cand = _find_selection_choice(page, _PHONE_BIND_SELECTION_RE, exclude_re=exclude_masked)
    if cand is None:
        return None
    try:
        txt = re.sub(r"\s+", " ", str(cand.inner_text(timeout=250) or "")).strip()
    except Exception:
        txt = ""
    if _extract_masked_phone_tail(txt):
        return None
    return cand


def _mask_code_short(code: str) -> str:
    s = str(code or "").strip()
    if len(s) <= 8:
        return (s[:3] + "****") if s else "-"
    return f"{s[:7]}****{s[-4:]}"


def _is_email_visually_shown(page: Any, email: str) -> bool:
    """严格判定客户邮箱是否已真实可见地渲染在页面正文或展开的账号浮窗内（不依赖不可见的 aria-label）。"""
    target = str(email or "").strip().lower()
    if not target or page is None:
        return False
    target_canon = _canonical_email(target)

    def _text_has_email(raw_text: str) -> bool:
        low = str(raw_text or "").lower()
        if target in low:
            return True
        if target_canon and any(_canonical_email(found) == target_canon for found in _EMAIL_RE.findall(low)):
            return True
        return False

    if _text_has_email(_body_text(page)):
        return True

    try:
        frames = getattr(page, "frames", None) or ()
        main_frame = getattr(page, "main_frame", None)
        for fr in frames:
            if fr is main_frame:
                continue
            try:
                frame_el_fn = getattr(fr, "frame_element", None)
                if callable(frame_el_fn):
                    box = frame_el_fn().bounding_box()
                    if not box or box.get("width", 0) < 100 or box.get("height", 0) < 100:
                        continue
                if _text_has_email(str(fr.inner_text("body") or "")):
                    return True
            except Exception:
                continue
    except Exception:
        pass
    return False


def _capture_email_proof_screenshot(
    page: Any,
    email: str,
    *,
    task_deadline: Optional[float] = None,
) -> Tuple[str, bool]:
    """登录成功后尽量确保停留在包含客户邮箱的个人信息页（或点开右上角账号卡片）再截图，返回 `(截图路径, 是否确认露出邮箱)`。"""
    if page is None:
        return "", False
    try:
        if page.is_closed():
            return "", False
    except Exception:
        return "", False

    try:
        cur_url = str(getattr(page, "url", "") or "").lower()
        if "myaccount.google.com/personal-info" not in cur_url and not _is_email_visually_shown(page, email):
            nav_ms = int(min(15.0, max(3.0, _remaining_budget(task_deadline, 15.0))) * 1000)
            page.goto(GOOGLE_VERIFY_URL, wait_until="domcontentloaded", timeout=nav_ms)
            _human_pause(500, 800, page=page)
    except Exception as exc:
        logger.debug(f"[GoogleLogin/QR->SMS] 跳转个人信息页取证跳过: {exc}")

    email_visible = False
    wait_end = min(time.monotonic() + 5.0, float(task_deadline)) if task_deadline is not None else (time.monotonic() + 5.0)
    while time.monotonic() < wait_end:
        if _is_email_visually_shown(page, email):
            email_visible = True
            break
        _human_pause(300, 450, page=page)

    if not email_visible:
        avatar = _first_visible(page, ('a[aria-label*="@"]', 'button[aria-label*="@"]'), timeout_ms=800)
        if avatar is not None and _safe_click(page, avatar, desc="account_avatar_proof"):
            pop_end = min(time.monotonic() + 4.0, float(task_deadline)) if task_deadline is not None else (time.monotonic() + 4.0)
            while time.monotonic() < pop_end:
                if _is_email_visually_shown(page, email):
                    email_visible = True
                    _human_pause(350, 500, page=page)
                    break
                _human_pause(300, 450, page=page)

    shot = _save_screenshot(page, email, "qr_sms_verified", timeout_ms=15000)
    if not shot:
        _human_pause(800, 1200, page=page)
        shot = _save_screenshot(page, email, "qr_sms_verified", timeout_ms=15000)
    return shot, email_visible


def _is_iap_out_of_quota(page: Any) -> Tuple[bool, str]:
    """基于实测 Google IAP 锁定态 DOM 判断当前会话/账号是否已触发限额锁定（语言无关优先，防无效连烧卡密）。"""
    low_url = str(getattr(page, "url", "") or "").lower()
    if "/challenge/iap/error" in low_url:
        return True, "页面进入 /challenge/iap/error（尝试次数过多或无法验证）"
    if _first_visible(page, ("#assistiveActionOutOfQuota",), timeout_ms=150) is not None:
        return True, "触发 Google 限额锁定（assistiveActionOutOfQuota）"
    low_body = _normalize_text(_body_text(page))
    if _is_rate_limited_challenge(low_body):
        return True, "触发 Google 尝试次数过多限额，请数小时后重试"
    # 语言无关兜底：若当前处于手机号输入页但提交按钮已被 Google 置灰禁用，说明表单已锁定
    if _first_visible(page, _PHONE_SELECTORS, timeout_ms=150) is not None:
        submit_btn = _first_visible(page, ("#idvanyphonecollectNext button", "#idvanyphonecollectNext"), timeout_ms=150)
        if submit_btn is None:
            submit_btn = _visible_button(page, _PHONE_SUBMIT_RE)
        if submit_btn is not None and _is_choice_disabled(submit_btn):
            return True, "手机号提交按钮已被 Google 置灰禁用（表单已锁定）"
    return False, ""


def _try_qr_to_sms_fallback(
    page: Any,
    context: Any,
    email: str,
    provider: Any,
    *,
    max_attempts: int = _MAX_PHONE_ATTEMPTS,
    sms_wait_timeout_sec: float = 60.0,
    task_deadline: Optional[float] = None,
    from_phone_input: bool = False,
    controller: Optional[LoginInteractionController] = None,
    on_client_disconnected: Optional[Callable[[], None]] = None,
    get_deadline: Optional[Callable[[], Optional[float]]] = None,
) -> Tuple[str, Dict[str, Any]]:
    """
    在扫码验证页或自由输手机号页不关闭浏览器的前提下，执行统一的自动手机号收码流程（按真实页面 DOM 实证版）：
    1. 若来自扫码页（`from_phone_input=False`），先排除锁死原尾号的 `/challenge/ipp/`，点击「试试其他方式 / Try another way」进入自由输号页；
       若原本就在自由输号页（`from_phone_input=True`），直接复用同一套 5 次自动换号接码主循环；
    2. 最多统一尝试 `max_attempts` 次（默认 5 次）：每次从本地池取 1 张新卡密，直接填入 `+区号+号码` 提交；
       - 若触发 Google 限额锁定（`#assistiveActionOutOfQuota` / `/challenge/iap/error` / 提交按钮置灰），立刻止损不再烧卡；
       - 若 Google 仅拒收当前号码且输入框仍可用，不等 2 分钟直接换下一张新卡密重试；
    3. 若进入 `/challenge/iap/verify`（实测输入框 `input#idvAnyPhonePin` / `name="pin"`），等待最多 `sms_wait_timeout_sec`（默认 60 秒）收码并提交；
       - 若 60 秒未收到短信或校验未通过且未达上限，**绝不点击 `/verify` 页的「试试其他方式」**（实测会直接锁死会话跳 `/error`），
         而是直接 `goto(saved_phone_input_url)` 回到输号页继续换新卡密重试，直至成功、限额锁定或用满 5 次；
    4. 若前台等待期间客户提前关闭页面（`controller.is_cancelled()`），通过 `on_client_disconnected` 无缝转入后台静默跑完，绝不中断正在进行的接码。

    返回 `(status, meta)`：`status` 为 `"progressed"` / `"no_phone_input"` / `"failed"` / `"task_timeout"`。
    """
    limit = max(1, int(max_attempts or _MAX_PHONE_ATTEMPTS))
    wait_cap = max(10.0, float(sms_wait_timeout_sec or 60.0))
    detached_flag = {"done": False}

    def _audit(tag: str, msg: str) -> None:
        logger.info(f"[GoogleLogin/QR->SMS] {tag} | email={email} | {msg}")

    def _record_outcome(num_obj: Any, outcome: str, detail: str = "") -> None:
        rec_fn = getattr(provider, "record_attempt_outcome", None)
        if callable(rec_fn):
            try:
                rec_fn(num_obj, outcome=outcome, detail=detail, context_label=email)
            except Exception as exc:
                logger.warning(f"[GoogleLogin/QR->SMS] 记录卡密结果异常: {exc}")

    def _check_disconnect_and_deadline() -> Optional[float]:
        if (
            not detached_flag["done"]
            and controller is not None
            and controller.is_cancelled()
            and callable(on_client_disconnected)
        ):
            detached_flag["done"] = True
            try:
                on_client_disconnected()
            except Exception as exc:
                logger.warning(f"[GoogleLogin/QR->SMS] 前端离场转后台交接异常: {exc}")
        if callable(get_deadline):
            return get_deadline()
        return task_deadline

    def _should_stop() -> bool:
        return _is_deadline_exceeded(_check_disconnect_and_deadline())

    start_scene = "自由输手机号页" if from_phone_input else "扫码验证页切手机号"
    _audit("qr_sms_fallback_start", f"开始自动手机号收码（来源={start_scene}，最多 {limit} 次，单次等码 {wait_cap:.0f}s）")

    if not from_phone_input:
        # 0. 实测纠偏（2026-12-29）：/challenge/ipp/qrcode（IdvPreregisteredPhone）锁死原绑定手机号尾号，
        # 点「试试其他方式」只会在 /ipp/qrcode 与 /ipp/consent（给原绑尾号发短信）之间循环，绝无新手机号输入框，直接 0 耗卡退出。
        cur_qr_url = str(getattr(page, "url", "") or "").lower()
        qr_locked_tail = _extract_masked_phone_tail(_body_text(page))
        if "/challenge/ipp/" in cur_qr_url or qr_locked_tail:
            tail_desc = f"尾号 {qr_locked_tail}" if qr_locked_tail else "原绑定手机号"
            reason = f"扫码页为 /challenge/ipp（锁死{tail_desc}，仅支持原绑手机扫码或收码），无法改绑新接码号码"
            _audit("qr_sms_ipp_locked", reason)
            return "no_phone_input", {"attempts_used": 0, "max_attempts": limit, "detail": reason, "screenshot_path": ""}

        # 实测扫码页底部可能存在圆形「向下滚动 / Scroll down」浮层遮挡「试试其他方式」，先点开再点切换按钮
        scroll_down_btn = _first_visible(
            page,
            ('button[aria-label*="向下滚动"]', 'button[aria-label*="Scroll down" i]'),
            timeout_ms=250,
        )
        if scroll_down_btn is not None:
            if _safe_click(page, scroll_down_btn, desc="qr_scroll_down"):
                _human_pause(600, 900, page=page)

        # 1. 不关闭当前页面，点击“试试其他方式 / Try another way”（实测 SPA 过渡约 2.5~4s）
        switched_kind, _np, _sw_err = _click_try_another_way(
            page,
            context,
            email,
            "qr_verify",
            controller=None,
            task_deadline=_check_disconnect_and_deadline(),
            timeout_sec=12.0,
        )
        if switched_kind == "not_found":
            more_btn = _visible_button(page, _QR_MORE_WAYS_RE)
            if more_btn is not None:
                pre_alerts = _snapshot_alert_texts(page)
                if _safe_click(page, more_btn, desc="qr_more_ways"):
                    switched_kind, _np, _sw_err = _wait_state_change(
                        page,
                        context,
                        email,
                        "qr_verify",
                        timeout_sec=12.0,
                        controller=None,
                        task_deadline=_check_disconnect_and_deadline(),
                        ignore_alerts=pre_alerts,
                    )

        if switched_kind == "task_timeout":
            return "task_timeout", {"attempts_used": 0, "max_attempts": limit, "detail": "切换更多验证方式超时", "screenshot_path": ""}

        # 若跳转到了验证方式列表页，点选未锁死固定尾号的短信/手机号选项
        if switched_kind in ("challenge_selection", "phone_send_choice"):
            bind_choice = _find_bindable_phone_selection_choice(page)
            if bind_choice is not None:
                pre_alerts = _snapshot_alert_texts(page)
                if _safe_click(page, bind_choice, desc="qr_sms_bind_choice"):
                    switched_kind, _np, _sw_err = _wait_state_change(
                        page,
                        context,
                        email,
                        switched_kind,
                        timeout_sec=12.0,
                        controller=None,
                        task_deadline=_check_disconnect_and_deadline(),
                        ignore_alerts=pre_alerts,
                    )
                    if switched_kind == "task_timeout":
                        return "task_timeout", {"attempts_used": 0, "max_attempts": limit, "detail": "点击手机号选项超时", "screenshot_path": ""}

    # 2. 确认是否出现可绑定新手机号的输入框（排除锁死原绑定尾号页面及已限额锁定页）
    phone_loc = _first_visible(page, _PHONE_SELECTORS, timeout_ms=3500)
    if phone_loc is None:
        cur_kind, _ = _classify_page(page, context, email)
        if cur_kind in ("logged_in", "logged_in_osid_only", "interstitial_dismiss", "interstitial_speedbump"):
            _audit("qr_sms_fallback_ok", f"切换方式后页面已直接推进至 {cur_kind}")
            return "progressed", {"attempts_used": 0, "max_attempts": limit, "redeem_code_mask": "-", "phone_tail": "-", "detail": f"切换方式后直接推进至 {cur_kind}"}
        reason = f"未出现可输入新手机号的输入框（当前状态={cur_kind}）"
        _audit("qr_sms_no_phone", reason)
        return "no_phone_input", {"attempts_used": 0, "max_attempts": limit, "detail": reason, "screenshot_path": ""}

    masked_tail = _extract_masked_phone_tail(_body_text(page))
    if masked_tail:
        reason = f"手机号页锁死原绑定尾号（{masked_tail}），无法绑定新接码号码"
        _audit("qr_sms_no_phone", reason)
        return "no_phone_input", {"attempts_used": 0, "max_attempts": limit, "detail": reason, "screenshot_path": ""}

    locked_init, lock_reason_init = _is_iap_out_of_quota(page)
    if locked_init:
        shot = _save_screenshot(page, email, "qr_sms_out_of_quota")
        _audit("qr_sms_out_of_quota", lock_reason_init)
        return "failed", {"attempts_used": 0, "max_attempts": limit, "detail": lock_reason_init, "screenshot_path": shot}

    # 保存原始 /challenge/iap 手机号输入页 URL，供 60s 未收码时直接跳回换号（绝不点 /verify 页的「试试其他方式」）
    phone_input_url = str(getattr(page, "url", "") or "").strip()

    def _return_to_phone_input() -> Tuple[bool, str]:
        low_saved = phone_input_url.lower()
        if not (
            phone_input_url.startswith(("https://", "http://"))
            and "/challenge/iap" in low_saved
            and "/qrcode" not in low_saved
            and "/verify" not in low_saved
            and "/error" not in low_saved
        ):
            return False, "未保存可返回的 /challenge/iap 手机号输入页地址"
        try:
            cur_dl = _check_disconnect_and_deadline()
            nav_ms = int(min(20.0, max(5.0, _remaining_budget(cur_dl, 20.0))) * 1000)
            page.goto(phone_input_url, wait_until="domcontentloaded", timeout=nav_ms)
            _human_pause(900, 1300, page=page)
        except Exception as exc:
            return False, f"跳回手机号输入页异常:{type(exc).__name__}"
        locked_now, lock_msg = _is_iap_out_of_quota(page)
        if locked_now:
            return False, lock_msg
        if _first_visible(page, _PHONE_SELECTORS, timeout_ms=3000) is None:
            re_kind, _ = _classify_page(page, context, email)
            return False, f"跳回后未出现手机号输入框({re_kind})"
        return True, ""

    # 3. 单一总次数循环（最多 limit=5 次）：每次 1 张新卡密，直接填 +区号+号码（Google 自动切换国旗）
    attempt_traces: List[str] = []
    for attempt in range(1, limit + 1):
        if _should_stop():
            return "task_timeout", {"attempts_used": len(attempt_traces), "max_attempts": limit, "detail": "后台自动接码超时", "screenshot_path": ""}

        locked_pre, lock_reason_pre = _is_iap_out_of_quota(page)
        if locked_pre:
            attempt_traces.append(f"#{attempt}:止损({lock_reason_pre})")
            _audit("qr_sms_out_of_quota", lock_reason_pre)
            break

        phone_loc = _first_visible(page, _PHONE_SELECTORS, timeout_ms=2500)
        if phone_loc is None:
            cur_kind, _ = _classify_page(page, context, email)
            if cur_kind in ("logged_in", "logged_in_osid_only", "interstitial_dismiss", "interstitial_speedbump"):
                _audit("qr_sms_fallback_ok", f"第 {attempt} 次前页面已推进至 {cur_kind}")
                return "progressed", {"attempts_used": attempt - 1, "max_attempts": limit, "redeem_code_mask": "-", "phone_tail": "-", "detail": f"已推进至 {cur_kind}"}
            attempt_traces.append(f"#{attempt}:未找到手机号输入框({cur_kind})")
            break

        try:
            sms_num = provider.acquire_next_number(context_label=email)
        except Exception as exc:
            err_code = str(getattr(exc, "code", "") or type(exc).__name__)
            err_msg = str(getattr(exc, "message", "") or exc)
            trace = f"#{attempt}:取号失败({err_code}:{err_msg[:50]})"
            attempt_traces.append(trace)
            _audit("qr_sms_acquire_failed", trace)
            # 仅坏卡密类错误计入 5 次并继续试下一张；通道缺号/限流/卡池空立刻停止
            if getattr(exc, "retryable_with_new_key", False) and not getattr(exc, "channel_blocked", False):
                continue
            break

        code_mask = _mask_code_short(getattr(sms_num, "redeem_code", ""))
        e164 = str(getattr(sms_num, "e164", "") or "").strip()
        if not e164:
            raw_full = re.sub(r"\D+", "", str(getattr(sms_num, "phone_full", "") or ""))
            e164 = f"+{raw_full}" if raw_full else ""
        country_name = str(getattr(sms_num, "country_name", "") or "").strip()
        tail = _mask_phone_tail(e164)

        if not e164:
            _record_outcome(sms_num, "invalid_phone", "线上服务返回空号码")
            attempt_traces.append(f"#{attempt}:{code_mask}空号码")
            continue

        _audit(
            "qr_sms_phone_try",
            f"第 {attempt}/{limit} 次尝试 | 卡密={code_mask} | 国家={country_name or '-'} | 号码={tail}",
        )

        # 直接填入带 +区号 的完整国际号码（实测美/波/英/希 4 国均由 Google 自动识别并切换国旗）
        _human_type(page, phone_loc, e164)
        _human_pause(220, 400, page=page)
        pre_alerts = _snapshot_alert_texts(page)

        next_btn = _first_visible(page, ("#idvanyphonecollectNext button", "#idvanyphonecollectNext"))
        if next_btn is not None and not _is_choice_disabled(next_btn):
            _human_click(page, next_btn)
        else:
            btn = _visible_button(page, _PHONE_SUBMIT_RE)
            if btn is not None and not _is_choice_disabled(btn):
                _human_click(page, btn)
            else:
                try:
                    phone_loc.press("Enter", timeout=3000)
                except Exception:
                    page.keyboard.press("Enter")

        new_kind, _payload, err_txt = _wait_state_change(
            page,
            context,
            email,
            "phone_input",
            timeout_sec=15.0,
            controller=None,
            task_deadline=_check_disconnect_and_deadline(),
            ignore_alerts=pre_alerts,
        )
        if new_kind == "task_timeout":
            _record_outcome(sms_num, "task_timeout", "提交手机号后超时")
            return "task_timeout", {"attempts_used": attempt, "max_attempts": limit, "detail": "提交手机号后超时", "screenshot_path": ""}

        if new_kind == "phone_send_choice":
            sms_btn = _visible_button(page, _PHONE_SMS_CHOICE_BTN_RE)
            if sms_btn is not None:
                pre_choice_alerts = _snapshot_alert_texts(page)
                if _safe_click(page, sms_btn, desc="qr_sms_send_choice"):
                    new_kind, _payload, err_txt = _wait_state_change(
                        page,
                        context,
                        email,
                        "phone_send_choice",
                        timeout_sec=12.0,
                        controller=None,
                        task_deadline=_check_disconnect_and_deadline(),
                        ignore_alerts=pre_choice_alerts,
                    )
                    if new_kind == "task_timeout":
                        _record_outcome(sms_num, "task_timeout", "选择短信发送后超时")
                        return "task_timeout", {"attempts_used": attempt, "max_attempts": limit, "detail": "选择短信发送后超时", "screenshot_path": ""}

        if new_kind in ("logged_in", "logged_in_osid_only", "interstitial_dismiss", "interstitial_speedbump"):
            _record_outcome(sms_num, "verified_ok", f"提交手机号后直接推进至 {new_kind}")
            _audit("qr_sms_fallback_ok", f"第 {attempt}/{limit} 次成功推进至 {new_kind} | 卡密={code_mask} | 号码={tail}")
            return "progressed", {
                "attempts_used": attempt,
                "max_attempts": limit,
                "redeem_code_mask": code_mask,
                "phone_tail": tail,
                "detail": f"第 {attempt}/{limit} 次提交手机号后直接推进至 {new_kind}",
            }

        # Google 拒绝手机号：先判断是否已触发账号/会话级限额锁定，锁定则立刻止损不再烧卡；否则不等 2 分钟直接换新卡密重试
        if new_kind != "sms_code_input":
            locked_post, lock_reason_post = _is_iap_out_of_quota(page)
            visible_err = err_txt or _extract_google_error_text(page)
            reject_reason = lock_reason_post if locked_post else (visible_err or f"未进入输码页(state={new_kind})")
            _record_outcome(sms_num, "out_of_quota" if locked_post else "phone_rejected", reject_reason)
            trace = f"#{attempt}:{code_mask}({tail}){'限额锁定止损' if locked_post else '被拒'}:{reject_reason[:60]}"
            attempt_traces.append(trace)
            _audit("qr_sms_out_of_quota" if locked_post else "qr_sms_phone_rejected", trace)
            if locked_post:
                break
            if attempt < limit and _first_visible(page, _PHONE_SELECTORS, timeout_ms=800) is not None:
                continue
            break

        # 4. 已进入短信验证码输入页：等待最多 60 秒接收短信
        cur_wait_dl = _check_disconnect_and_deadline()
        wait_budget = min(wait_cap, _remaining_budget(cur_wait_dl, wait_cap))
        try:
            sms_code = provider.wait_for_sms_code(
                sms_num,
                timeout_sec=wait_budget,
                deadline_mono=cur_wait_dl,
                should_stop=_should_stop,
                context_label=email,
            )
        except Exception as exc:
            err_detail = f"查码异常:{type(exc).__name__}:{str(exc)[:60]}"
            _record_outcome(sms_num, "poll_error", err_detail)
            attempt_traces.append(f"#{attempt}:{code_mask}({tail}){err_detail}")
            _audit("qr_sms_poll_error", attempt_traces[-1])
            break

        if not sms_code:
            if _should_stop():
                _record_outcome(sms_num, "stopped_waiting", "等待短信期间触发超时")
                return "task_timeout", {"attempts_used": attempt, "max_attempts": limit, "detail": "等待短信超时", "screenshot_path": ""}
            _record_outcome(sms_num, "sms_timeout", f"等待 {wait_budget:.0f}s 未收到短信")
            trace = f"#{attempt}:{code_mask}({tail})等待{wait_budget:.0f}秒未收到短信"
            attempt_traces.append(trace)
            _audit("qr_sms_timeout", trace)
            if attempt < limit:
                returned, ret_err = _return_to_phone_input()
                if returned:
                    _audit("qr_sms_return_phone_ok", f"第 {attempt}/{limit} 次未收码，已通过原输号页 URL 退回准备换号")
                    continue
                attempt_traces.append(f"退回换号中止:{ret_err[:60]}")
                _audit("qr_sms_return_phone_failed", ret_err)
            break

        # 5. 填入收到的短信验证码并提交（实测 G- 为框外前缀，输入框 id="idvAnyPhonePin" / name="pin"）
        clean_code = re.sub(r"^\s*g-\s*", "", str(sms_code), flags=re.IGNORECASE).strip()
        clean_code = re.sub(r"[\s\-]+", "", clean_code) or str(sms_code).strip()
        sms_loc = _detect_sms_code_input(page)
        if sms_loc is None:
            _record_outcome(sms_num, "sms_input_missing", "收到短信后未找到验证码输入框")
            attempt_traces.append(f"#{attempt}:{code_mask}({tail})未找到输码框")
            break

        pre_code_alerts = _snapshot_alert_texts(page)
        _human_type(page, sms_loc, clean_code)
        _human_pause(220, 400, page=page)

        sms_next = _first_visible(page, ("#idvPreregisteredPhoneNext button", "#idvanyphoneverifyNext button"))
        if sms_next is not None and not _is_choice_disabled(sms_next):
            _human_click(page, sms_next)
        else:
            btn = _visible_button(page, _SMS_SUBMIT_RE)
            if btn is not None and not _is_choice_disabled(btn):
                _human_click(page, btn)
            else:
                try:
                    sms_loc.press("Enter", timeout=3000)
                except Exception:
                    page.keyboard.press("Enter")

        after_kind, _after_payload, after_err = _wait_state_change(
            page,
            context,
            email,
            "sms_code_input",
            timeout_sec=15.0,
            controller=None,
            task_deadline=_check_disconnect_and_deadline(),
            ignore_alerts=pre_code_alerts,
        )
        if after_kind == "task_timeout":
            _record_outcome(sms_num, "task_timeout", "提交短信验证码后超时")
            return "task_timeout", {"attempts_used": attempt, "max_attempts": limit, "detail": "提交短信验证码后超时", "screenshot_path": ""}

        if (
            after_kind not in ("sms_code_input", "loading", "phone_unknown")
            or (after_kind == "loading" and _detect_sms_code_input(page) is None)
        ) and not after_err:
            _record_outcome(sms_num, "verified_ok", f"短信提交通过，进入 {after_kind}")
            _audit(
                "qr_sms_fallback_ok",
                f"第 {attempt}/{limit} 次短信验证提交通过（状态={after_kind}）| 卡密={code_mask} | 号码={tail}",
            )
            return "progressed", {
                "attempts_used": attempt,
                "max_attempts": limit,
                "redeem_code_mask": code_mask,
                "phone_tail": tail,
                "detail": f"第 {attempt}/{limit} 次短信验证通过({after_kind})",
            }

        locked_after, lock_reason_after = _is_iap_out_of_quota(page)
        err_reason = lock_reason_after if locked_after else (after_err or f"短信校验未通过(state={after_kind})")
        _record_outcome(sms_num, "out_of_quota" if locked_after else "code_rejected", err_reason)
        attempt_traces.append(f"#{attempt}:{code_mask}({tail})验码失败:{err_reason[:60]}")
        _audit("qr_sms_code_rejected", attempt_traces[-1])
        if locked_after:
            break
        if attempt < limit:
            returned, ret_err = _return_to_phone_input()
            if returned:
                _audit("qr_sms_return_phone_ok", f"第 {attempt}/{limit} 次验码未过，已退回原输号页准备换号")
                continue
            attempt_traces.append(f"退回换号中止:{ret_err[:60]}")
            _audit("qr_sms_return_phone_failed", ret_err)
        break

    summary = f"自动手机短信验证未通过（共尝试 {len(attempt_traces)}/{limit} 次）：" + "；".join(attempt_traces)
    shot = _save_screenshot(page, email, "qr_sms_fallback_failed")
    logger.warning(f"[GoogleLogin/QR->SMS] {summary} | email={email} | 截图={shot}")
    return "failed", {
        "attempts_used": len(attempt_traces),
        "max_attempts": limit,
        "detail": summary,
        "screenshot_path": shot,
    }


def _interact_totp_input(
    page: Any,
    context: Any,
    email: str,
    controller: LoginInteractionController,
    *,
    initial_prompt: str = "",
    had_prior_error: bool = False,
    require_full_totp_secret: bool = False,
    on_secret_accepted: Optional[Callable[[str], None]] = None,
    timeout_sec: float = 300.0,
    task_deadline: Optional[float] = None,
    timeout_msg: str = "本次验证已超过 5 分钟总时限，已自动停止",
    prior_err_grace_sec: float = 2.5,
    done_check: Optional[Callable[[], bool]] = None,
) -> Optional[Tuple[str, str]]:
    """白名单 4：到达 2FA 页时实时弹窗让用户输入两步验证凭据（支持严格要求完整 Base32 密钥模式）。"""
    if initial_prompt:
        prompt_msg = initial_prompt
    elif require_full_totp_secret:
        prompt_msg = "检测到账号开启了 2FA，必须输入完整的 2FA 密钥（16~32 位字母数字，不能填 6 位验证码），没有请加售后客服"
    else:
        prompt_msg = "当前账号需要两步验证，请输入验证器当前显示的 6 位验证码（或 2FA 密钥）"
    stage_deadline = time.monotonic() + timeout_sec
    if task_deadline is not None:
        stage_deadline = min(stage_deadline, float(task_deadline))

    def _page_left_totp() -> bool:
        cur_kind, _ = _classify_page(page, context, email)
        return cur_kind not in ("totp_input", "invalid_totp", "loading")

    attempts_used = 0
    prior_err_active = bool(had_prior_error)
    while attempts_used < _MAX_CODE_ATTEMPTS:
        if controller.is_timed_out() or _is_deadline_exceeded(task_deadline):
            return "task_timeout", timeout_msg
        if time.monotonic() >= stage_deadline:
            return "totp_timeout", "等待输入两步验证码超时"

        totp_loc = _first_visible(page, ("input#totpPin", 'input[name="totpPin"]'), timeout_ms=2000)
        if totp_loc is None:
            cur_kind, _ = _classify_page(page, context, email)
            if cur_kind not in ("totp_input", "invalid_totp", "loading"):
                return None
            return "invalid_totp", "未能识别两步验证码输入框，请查看下方截图"

        shot_bytes = _capture_screenshot_bytes(page)
        controller.set_action_deadline_until(stage_deadline)
        controller.set_state("need_totp", prompt_msg, context_screenshot_bytes=shot_bytes)
        raw_totp = _wait_user_input(
            controller,
            "totp_code",
            timeout_sec,
            deadline_mono=stage_deadline,
            should_abort=_page_left_totp,
        )
        if not raw_totp:
            if controller.is_timed_out() or _is_deadline_exceeded(task_deadline):
                return "task_timeout", timeout_msg
            if controller.is_cancelled():
                return "cancelled", "页面已关闭或已取消验证"
            if _page_left_totp():
                controller.set_state("running", "页面已自动跳转，正在继续...")
                return None
            return "totp_timeout", "等待输入两步验证码超时"

        accepted_secret = ""
        if require_full_totp_secret:
            if extract_direct_totp_code(raw_totp):
                prompt_msg = "不能填 6 位验证码！必须输入完整的 2FA 密钥（16~32 位字母数字），没有完整密钥请加售后客服"
                continue
            try:
                norm_sec = normalize_totp_secret(raw_totp)
                if len(base64.b32decode(norm_sec, casefold=True)) < 8:
                    raise ValueError("长度不足")
                code, is_direct = resolve_totp_code(norm_sec)
                accepted_secret = re.sub(r"[\s\-]+", "", str(raw_totp or "").strip()).upper()
            except ValueError:
                prompt_msg = "2FA 密钥格式有误！请输入完整的 Base32 2FA 密钥（不能填 6 位验证码），没有请加售后客服"
                continue
        else:
            try:
                code, is_direct = resolve_totp_code(raw_totp)
                if not is_direct:
                    accepted_secret = re.sub(r"[\s\-]+", "", str(raw_totp or "").strip()).upper()
            except ValueError as exc:
                prompt_msg = f"{exc}，请直接输入验证器当前 6 位数字或有效的 Base32 密钥"
                continue

        # 等待用户输入期间页面可能已完成向手机页或主页的 SPA 跳转，输入前重查当前输入框
        totp_loc = _first_visible(page, ("input#totpPin", 'input[name="totpPin"]'), timeout_ms=1000)
        if totp_loc is None:
            if _page_left_totp():
                return None
            return "invalid_totp", "未能识别两步验证码输入框，请查看下方截图"

        attempts_used += 1
        controller.record_audit("totp_submit", f"第{attempts_used}次提交2FA({ '6位码' if is_direct else '密钥算码' })")
        controller.set_state("running", "正在校验两步验证码，请稍候...")

        pre_alerts = _snapshot_alert_texts(page)
        _human_type(page, totp_loc, code)
        _human_pause(200, 380, page=page)
        _submit_with_next(page, ("#totpNext button", "#totpNext"), totp_loc)

        wait_start = time.monotonic()
        wait_deadline = wait_start + 12.0
        if task_deadline is not None:
            wait_deadline = min(wait_deadline, float(task_deadline))

        settled_next = False
        err_txt = ""
        last_kind = "totp_input"
        while time.monotonic() < wait_deadline:
            if controller.is_timed_out() or _is_deadline_exceeded(task_deadline):
                return "task_timeout", timeout_msg
            if controller.is_cancelled():
                return "cancelled", "页面已关闭或已取消验证"
            if done_check is not None:
                try:
                    if done_check():
                        settled_next = True
                        break
                except Exception:
                    pass

            cur_kind, _cur_payload = _classify_page(page, context, email)
            last_kind = cur_kind
            if cur_kind not in ("totp_input", "invalid_totp", "loading", "phone_unknown"):
                settled_next = True
                break

            elapsed = time.monotonic() - wait_start
            cand_err = _extract_google_error_text(page, ignore_texts=pre_alerts)
            norm_err = _normalize_text(cand_err) if cand_err else ""
            if cand_err:
                is_stale_err = prior_err_active and norm_err in pre_alerts
                if not is_stale_err and elapsed >= 0.4:
                    err_txt = cand_err
                    break
                if is_stale_err and elapsed >= prior_err_grace_sec:
                    err_txt = cand_err
                    break
            elif cur_kind == "invalid_totp":
                if not prior_err_active and elapsed >= 0.6:
                    err_txt = "两步验证码有误或已过期"
                    break
                if prior_err_active and elapsed >= prior_err_grace_sec:
                    err_txt = "两步验证码有误或已过期"
                    break

            _human_pause(150, 240, page=page)

        if settled_next:
            if accepted_secret and callable(on_secret_accepted):
                try:
                    on_secret_accepted(accepted_secret)
                except Exception as exc:
                    logger.warning(f"[GoogleLogin] 保存实时 2FA 密钥回调异常: {exc}")
            return None
        if controller.is_timed_out() or _is_deadline_exceeded(task_deadline):
            return "task_timeout", timeout_msg

        prior_err_active = True
        can_retry = (
            attempts_used < _MAX_CODE_ATTEMPTS
            and time.monotonic() < stage_deadline
            and _first_visible(page, ("input#totpPin", 'input[name="totpPin"]'), timeout_ms=400) is not None
        )
        if can_retry:
            prompt_msg = (
                "该 2FA 密钥校验未通过，请核对后重新输入完整的 2FA 密钥（不能填 6 位验证码），没有请加售后客服"
                if require_full_totp_secret
                else "两步验证码有误或已过期，请重新获取并输入最新的 6 位验证码"
            )
            controller.record_audit("totp_rejected", f"第{attempts_used}次2FA被拒: {err_txt or last_kind}")
            continue

        return "invalid_totp", err_txt or (
            "填写的 2FA 密钥校验未通过，请核对完整密钥后重试或联系售后客服"
            if require_full_totp_secret
            else "两步验证码有误或已过期，请核对 2FA 密钥或重新获取 6 位验证码后重试"
        )

    return "invalid_totp", "多次输入两步验证凭据均未通过，请查看下方截图"


def _format_device_prompt_message(device: str, number: str) -> str:
    dev_txt = f"「{device}」" if device else "已登录的手机"
    if number:
        return f"请打开手机{dev_txt}收到的 Google 通知，点按「是」并点击数字【{number}】"
    return f"请打开手机{dev_txt}收到的 Google 通知，点按「是」以确认登录"


def _interact_device_prompt(
    page: Any,
    context: Any,
    email: str,
    controller: LoginInteractionController,
    *,
    timeout_sec: float = 120.0,
    task_deadline: Optional[float] = None,
    timeout_msg: str = "本次验证已超过 5 分钟总时限，已自动停止",
    done_check: Optional[Callable[[], bool]] = None,
) -> Optional[Tuple[str, str]]:
    """白名单 5：手机端点击 Google 通知确认（点按是/匹配数字），支持实时等待确认或切其他方式。"""
    prompt_timeout = min(float(timeout_sec or 120.0), 120.0)
    stage_deadline = time.monotonic() + max(5.0, prompt_timeout)
    if task_deadline is not None:
        stage_deadline = min(stage_deadline, float(task_deadline))

    dev, num = _extract_device_prompt_info(_body_text(page))
    last_msg = _format_device_prompt_message(dev, num)
    shot_bytes = _capture_screenshot_bytes(page)
    controller.set_action_deadline_until(stage_deadline)
    controller.set_state("need_device_prompt", last_msg, context_screenshot_bytes=shot_bytes)

    while time.monotonic() < stage_deadline:
        if controller.is_timed_out() or _is_deadline_exceeded(task_deadline):
            return "task_timeout", timeout_msg
        if controller.is_cancelled():
            return "cancelled", "页面已关闭或已取消验证"

        try:
            in_kind, in_val = controller.input_queue.get_nowait()
            if in_kind == "device_prompt_action" and in_val == "try_another_way":
                controller.set_state("running", "正在尝试切换其他验证方式...")
                return "switch_method", ""
        except queue.Empty:
            pass

        if done_check is not None:
            try:
                if done_check():
                    controller.set_state("running", "手机端已确认，正在继续...")
                    return None
            except Exception:
                pass

        cur_kind, _ = _classify_page(page, context, email)
        if cur_kind not in ("device_prompt", "loading"):
            controller.set_state("running", "手机端已确认，正在继续...")
            return None

        if cur_kind == "device_prompt":
            cur_dev, cur_num = _extract_device_prompt_info(_body_text(page))
            cur_msg = _format_device_prompt_message(cur_dev, cur_num)
            if cur_msg != last_msg:
                last_msg = cur_msg
                controller.set_state(
                    "need_device_prompt",
                    cur_msg,
                    context_screenshot_bytes=_capture_screenshot_bytes(page),
                )

        _human_pause(220, 340, page=page)

    if _is_deadline_exceeded(task_deadline) or controller.is_timed_out():
        return "task_timeout", timeout_msg
    return "device_prompt_timeout", "等待手机端点击确认超时，请重试或尝试其他验证方式"


def login_google_account(
    email: str,
    password: str,
    totp_secret: str = "",
    *,
    profile_base_dir: str = DEFAULT_PROFILE_BASE_DIR,
    proxy: Optional[str] = None,
    login_url: Optional[str] = None,
    keep_open_on_captcha: bool = False,
    interaction_timeout_sec: float = 300.0,
    max_task_duration_sec: float = DEFAULT_MAX_TASK_DURATION_SEC,
    headless: Optional[bool] = None,
    controller: Optional[LoginInteractionController] = None,
    qr_sms_fallback_provider: Optional[Any] = None,
    qr_sms_max_attempts: int = _MAX_PHONE_ATTEMPTS,
    qr_sms_wait_timeout_sec: float = 60.0,
    wait_frontend_during_qr_sms: bool = False,
    require_full_totp_secret: bool = False,
    on_totp_secret_captured: Optional[Callable[[str], None]] = None,
    on_evidence_screenshot: Optional[Callable[[str, str, str], None]] = None,
    on_qr_handoff: Optional[Callable[[str, str], None]] = None,
    on_qr_sms_complete: Optional[Callable[[Dict[str, Any]], None]] = None,
    post_login_oauth: Optional[Any] = None,
    _hard_kill_grace_sec: float = HARD_KILL_GRACE_SEC,
) -> GoogleLoginResult:
    """
    使用安全真实浏览器完成指定 Google 账号安全核验并留存到该账号的独立目录。

    :param email: Google 邮箱
    :param password: 登录密码
    :param totp_secret: 2FA Base32 密钥（可含空格）或直接提供的 6 位两步验证数字
    :param profile_base_dir: 账号留存根目录（每个账号自动落盘在独立子目录）
    :param proxy: 代理地址；`None` 使用 `config/config.json` 默认代理，`""` 表示直连
    :param keep_open_on_captcha: 遇人机/手机验证时是否保持窗口开启等待人工查看或关闭
    :param interaction_timeout_sec: 单次人机/手机交互最大等待秒数
    :param max_task_duration_sec: 整段核验会话最大总时长（默认 300 秒，超时无条件停止）
    :param headless: 是否后台无窗静默运行；`None` 时 Web 交互模式或无需本地弹窗时自动静默
    :param controller: 可选交互控制器（供 Web 前端白名单交互使用）
    """
    clean_email = str(email or "").strip()
    clean_password = str(password or "").strip()
    if not clean_email or "@" not in clean_email:
        msg = f"邮箱格式无效：{email!r}"
        _notify_controller(controller, "failed", msg)
        return GoogleLoginResult(False, msg, "", error_tag="invalid_email")
    if not clean_password:
        msg = "账号密码不能为空"
        _notify_controller(controller, "failed", msg)
        return GoogleLoginResult(False, msg, "", error_tag="invalid_password")

    effective_login_url = str(login_url or "").strip() or GOOGLE_LOGIN_URL
    has_custom_login_url = bool(str(login_url or "").strip())
    effective_headless = (
        bool(headless)
        if headless is not None
        else (True if controller is not None else not bool(keep_open_on_captcha))
    )
    profile_dir = get_account_profile_dir(clean_email, profile_base_dir)

    max_dur = float(max_task_duration_sec) if max_task_duration_sec is not None else 0.0
    task_deadline: Optional[float] = (time.monotonic() + max_dur) if max_dur > 0 else None
    timeout_msg = _format_task_timeout_message(max_dur if max_dur > 0 else DEFAULT_MAX_TASK_DURATION_SEC)

    if controller is not None:
        if task_deadline is not None:
            controller.set_task_deadline_until(task_deadline)
            with controller._lock:
                if controller.task_deadline_mono is not None:
                    task_deadline = controller.task_deadline_mono
        controller.set_state("running", "正在准备验证，请稍候...", profile_dir=profile_dir)

    done_event = threading.Event()
    timeout_triggered = threading.Event()
    force_killed = threading.Event()

    def _session_watchdog() -> None:
        if task_deadline is None:
            return
        wait_sec = max(0.0, task_deadline - time.monotonic())
        if done_event.wait(timeout=wait_sec):
            return
        timeout_triggered.set()
        logger.warning(f"[GoogleLogin] 会话达到总时限上限，触发强制停止 | email={clean_email} | limit={max_dur:.1f}s")
        if controller is not None:
            controller.request_timeout(timeout_msg)
        grace = max(0.0, float(_hard_kill_grace_sec))
        if done_event.wait(timeout=grace):
            return
        force_killed.set()
        if controller is not None:
            controller.mark_timed_out(timeout_msg)
        _force_terminate_profile_browsers(profile_dir)

    watchdog_thread: Optional[threading.Thread] = None
    if task_deadline is not None:
        watchdog_thread = threading.Thread(target=_session_watchdog, name="glogin-watchdog", daemon=True)
        watchdog_thread.start()

    logger.info(
        f"[GoogleLogin] 开始核验/登录 | email={clean_email} | silent={effective_headless} "
        f"| max_sec={max_dur:.0f} | dir={profile_dir}"
    )

    current_page: Any = None
    active_totp_secret = str(totp_secret or "").strip()
    osid_verified_once = False
    osid_upgrade_started = False
    in_oauth_phase = False
    in_verify_probe_phase = False
    in_post_qr_background = False
    qr_sms_fallback_attempted = False
    qr_sms_source_tag = "qr_verify"
    post_qr_sms_progressed = False
    post_qr_sms_meta: Dict[str, Any] = {}
    post_qr_reported = False
    post_qr_proof_shot = ""
    post_qr_init_shot = ""
    login_evidence_captured = False
    login_ok_shot = ""
    post_qr_done_event = threading.Event()
    post_qr_watchdog: Optional[threading.Thread] = None

    def _emit_evidence(stage: str, label: str, shot_path: str) -> None:
        if not shot_path or on_evidence_screenshot is None:
            return
        try:
            on_evidence_screenshot(str(stage or ""), str(label or ""), str(shot_path))
        except Exception as exc:
            logger.warning(f"[GoogleLogin] 记录关键节点截图回调异常 ({stage}): {exc}")

    def _report_post_qr_once(
        *,
        ok: bool,
        status: str,
        detail: str,
        screenshot_path: str = "",
        screenshot_has_email: bool = False,
    ) -> None:
        nonlocal post_qr_reported
        if not (in_post_qr_background or qr_sms_fallback_attempted) or post_qr_reported or on_qr_sms_complete is None:
            return
        post_qr_reported = True
        payload_out = {
            "ok": bool(ok),
            "status": str(status or ""),
            "attempts_used": int(post_qr_sms_meta.get("attempts_used") or 0),
            "max_attempts": int(post_qr_sms_meta.get("max_attempts") or qr_sms_max_attempts or _MAX_PHONE_ATTEMPTS),
            "redeem_code_mask": str(post_qr_sms_meta.get("redeem_code_mask") or "-"),
            "phone_tail": str(post_qr_sms_meta.get("phone_tail") or "-"),
            "detail": str(detail or post_qr_sms_meta.get("detail") or ""),
            "screenshot_path": str(screenshot_path or ""),
            "screenshot_has_email": bool(screenshot_has_email),
        }
        try:
            on_qr_sms_complete(payload_out)
        except Exception as exc:
            logger.warning(f"[GoogleLogin/QR->SMS] 回调后台结果回写异常: {exc}")

    def _ensure_post_qr_proof_reported(local_msg: str = "自动接码登录成功") -> None:
        """自动接码登录成功后、离开 myaccount 页面之前立即拍下露出邮箱的干净凭证图并回写。"""
        nonlocal post_qr_proof_shot
        if not post_qr_sms_progressed or post_qr_reported:
            return
        proof_shot, has_email = _capture_email_proof_screenshot(
            current_page,
            clean_email,
            task_deadline=task_deadline,
        )
        post_qr_proof_shot = proof_shot
        if proof_shot:
            _emit_evidence(
                "login_sms_verified",
                "接码登录成功(含邮箱)" if has_email else "接码登录成功",
                proof_shot,
            )
        _report_post_qr_once(
            ok=True,
            status="verified",
            detail=str(post_qr_sms_meta.get("detail") or local_msg),
            screenshot_path=proof_shot,
            screenshot_has_email=has_email,
        )
        logger.info(
            f"[GoogleLogin/QR->SMS] 自动接码登录成功并已留证 | email={clean_email} "
            f"| has_email_shot={has_email} | bg={in_post_qr_background} | 截图={proof_shot}"
        )

    def _finish_verify_probe_blocked(reason: str, shot: str = "", *, skip_shot: bool = False) -> GoogleLoginResult:
        """验证页预检阶段（登录与 RT 已成功）遇阻时，保留已成功登录与 RT，记录预检受阻截图并正常收尾。"""
        final_shot = shot
        if not skip_shot and not final_shot and not force_killed.is_set() and current_page is not None:
            final_shot = _save_screenshot(current_page, clean_email, "ag_probe_blocked", timeout_ms=8000)
        if final_shot:
            _emit_evidence("ag_probe_blocked", "反重力验证页受阻", final_shot)
        rec_fn = getattr(post_login_oauth, "record_verify_probe_outcome", None)
        if callable(rec_fn):
            try:
                rec_fn("probe_blocked", reason, final_shot)
            except Exception as exc:
                logger.warning(f"[GoogleLogin] 记录验证页预检受阻回调异常: {exc}")
        _notify_controller(controller, "success", "验证已通过，现在您可以自行登录该账号了")
        logger.info(f"[GoogleLogin] 登录与授权已完成，验证页预检受阻留痕 ({reason}) | email={clean_email} | 截图={final_shot}")
        return GoogleLoginResult(True, "登录与授权已完成，验证页预检未到达终点", profile_dir, final_shot)

    def _succeed_login(local_msg: str = "登录成功，会话已保存到指定目录", shot_path: str = "") -> GoogleLoginResult:
        _ensure_post_qr_proof_reported(local_msg)
        final_shot = shot_path or post_qr_proof_shot or login_ok_shot
        if in_post_qr_background:
            return GoogleLoginResult(True, local_msg, profile_dir, final_shot)
        _notify_controller(controller, "success", "验证已通过，现在您可以自行登录该账号了")
        logger.info(f"[GoogleLogin] {local_msg} | email={clean_email} | dir={profile_dir}")
        return GoogleLoginResult(True, local_msg, profile_dir, final_shot)

    def _finish_timeout() -> GoogleLoginResult:
        if in_verify_probe_phase:
            return _finish_verify_probe_blocked("验证页预检超时")
        if osid_verified_once:
            logger.info(
                f"[GoogleLogin] 已确认 myaccount OSID 登录有效，补齐主域 Cookie 超时直接按成功返回 | email={clean_email}"
            )
            return _succeed_login()
        shot = ""
        if not force_killed.is_set() and current_page is not None:
            shot = _save_screenshot(current_page, clean_email, "task_timeout", timeout_ms=2500)
        if in_post_qr_background:
            _report_post_qr_once(
                ok=False,
                status="task_timeout",
                detail="后台自动接码阶段超时",
                screenshot_path=shot,
                screenshot_has_email=False,
            )
            return GoogleLoginResult(False, "后台自动接码阶段超时", profile_dir, shot, error_tag=qr_sms_source_tag)
        if controller is not None:
            if not controller.mark_timed_out(timeout_msg, screenshot_path=shot) and shot:
                controller.set_state("failed", timeout_msg, screenshot_path=shot)
        return GoogleLoginResult(False, timeout_msg, profile_dir, shot, error_tag="task_timeout")

    def _fail_with_shot(tag: str, cn_msg: str, *, wait_render: bool = True) -> GoogleLoginResult:
        if in_verify_probe_phase:
            shot_p = (
                _save_screenshot(current_page, clean_email, f"ag_probe_{tag}", timeout_ms=8000)
                if (current_page is not None and not force_killed.is_set())
                else ""
            )
            return _finish_verify_probe_blocked(cn_msg or tag, shot=shot_p)
        if in_oauth_phase and tag in ("unsupported_challenge", "phone_input_missing"):
            if wait_render:
                _wait_screenshot_ready(current_page, tag, task_deadline=task_deadline)
            _human_pause(350, 550, page=current_page)
            oauth_shot = _save_screenshot(current_page, clean_email, f"oauth_{tag}")
            if oauth_shot:
                _emit_evidence("oauth_challenge_blocked", "反重力授权受阻", oauth_shot)
            oauth_msg = f"账号已登录，但授权确认受阻：{cn_msg}"
            if controller is not None:
                controller.set_state("failed", oauth_msg, screenshot_path=oauth_shot)
            return GoogleLoginResult(False, oauth_msg, profile_dir, oauth_shot, error_tag="oauth_challenge_blocked")
        if osid_verified_once and tag != "cancelled":
            logger.info(
                f"[GoogleLogin] 已确认 myaccount OSID 登录有效，跳过退化失败 ({tag}) 直接按成功返回 | email={clean_email}"
            )
            return _succeed_login()
        if tag != "cancelled":
            if wait_render:
                _wait_screenshot_ready(current_page, tag, task_deadline=task_deadline)
            _human_pause(350, 550, page=current_page)
        shot = _save_screenshot(current_page, clean_email, tag)
        if tag == "qr_verify" and shot:
            _emit_evidence("login_qr_verify", "登录弹扫码", shot)
        elif tag == "phone_verify" and shot:
            _emit_evidence("login_phone_verify", "登录弹输手机号", shot)
        logger.error(f"[GoogleLogin] 核验受阻 | email={clean_email} | 原因={cn_msg} | 截图={shot}")
        if in_post_qr_background:
            _report_post_qr_once(
                ok=False,
                status=tag,
                detail=cn_msg,
                screenshot_path=shot,
                screenshot_has_email=False,
            )
            return GoogleLoginResult(False, cn_msg, profile_dir, shot, error_tag=qr_sms_source_tag)
        if controller is not None:
            controller.set_state("failed", cn_msg, screenshot_path=shot)
        return GoogleLoginResult(False, cn_msg, profile_dir, shot, error_tag=tag)

    exception_shot = ""

    @contextmanager
    def _capture_exception_shot(active_page: Any) -> Iterator[None]:
        nonlocal exception_shot
        try:
            yield
        except Exception:
            if (
                not force_killed.is_set()
                and not timeout_triggered.is_set()
                and not _is_deadline_exceeded(task_deadline)
            ):
                exception_shot = _save_screenshot(active_page, clean_email, "exception")
            raise

    try:
        lock_budget = _remaining_budget(task_deadline, float(USER_DATA_LOCK_TIMEOUT_SEC))
        if lock_budget <= 0:
            return _finish_timeout()

        open_kwargs: Dict[str, Any] = {"headless": effective_headless}
        if lock_budget < float(USER_DATA_LOCK_TIMEOUT_SEC):
            open_kwargs["lock_timeout_sec"] = lock_budget

        with _open_safe_chrome(profile_dir, proxy, **open_kwargs) as (context, page), _capture_exception_shot(page):
            current_page = page
            if timeout_triggered.is_set() or _is_deadline_exceeded(task_deadline):
                return _finish_timeout()

            email_submits = 0
            pwd_submits = 0
            totp_submits = 0
            used_initial_totp = False
            chooser_clicks = 0
            confirm_identifier_clicks = 0
            totp_selection_clicks = 0
            try_another_way_clicks = 0
            phone_choice_clicks = 0
            pending_sms_context_shot = b""
            pending_sms_context_tail = ""
            pending_code_notice = ""
            interstitial_clicks = 0
            interstitial_url_clicks: Dict[str, int] = {}
            intro_clicks = 0
            oauth_consent_clicks = 0
            action_steps = 0
            pending_since: Optional[float] = None
            pending_kind = ""

            def _on_totp_secret_accepted(new_secret: str) -> None:
                nonlocal active_totp_secret, used_initial_totp
                clean_sec = str(new_secret or "").strip()
                if not clean_sec:
                    return
                active_totp_secret = clean_sec
                used_initial_totp = False
                if on_totp_secret_captured is not None:
                    try:
                        on_totp_secret_captured(clean_sec)
                    except Exception as exc:
                        logger.warning(f"[GoogleLogin] 持久化实时 2FA 密钥异常: {exc}")

            def _reset_phase_counters() -> None:
                nonlocal email_submits, pwd_submits, totp_submits, used_initial_totp
                nonlocal chooser_clicks, confirm_identifier_clicks, totp_selection_clicks
                nonlocal try_another_way_clicks, phone_choice_clicks, interstitial_clicks
                nonlocal intro_clicks, oauth_consent_clicks, action_steps, pending_since, pending_kind
                email_submits = 0
                pwd_submits = 0
                # 若初始填的是 6 位一次性动态码且已在登录阶段消耗过，切入新阶段绝不复用旧 6 位码；
                # 若是可重复算码的 Base32 密钥则重置计数允许自动算新码。
                consumed_one_time_totp = bool(used_initial_totp and extract_direct_totp_code(active_totp_secret))
                totp_submits = 1 if consumed_one_time_totp else 0
                used_initial_totp = consumed_one_time_totp
                chooser_clicks = 0
                confirm_identifier_clicks = 0
                totp_selection_clicks = 0
                try_another_way_clicks = 0
                phone_choice_clicks = 0
                interstitial_clicks = 0
                interstitial_url_clicks.clear()
                intro_clicks = 0
                oauth_consent_clicks = 0
                action_steps = 0
                pending_since = None
                pending_kind = ""

            def _detach_qr_sms_to_background(initial_shot: str) -> None:
                """将正在进行的自动接码切换到独立后台阶段与全新时间预算（仅触发一次）。"""
                nonlocal controller, in_post_qr_background, task_deadline, post_qr_watchdog
                if in_post_qr_background:
                    return
                done_event.set()
                if on_qr_handoff is not None:
                    try:
                        sig_params = list(inspect.signature(on_qr_handoff).parameters.values())
                        accepts_3 = (
                            len(sig_params) >= 3
                            or any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig_params)
                        )
                        if accepts_3:
                            on_qr_handoff(profile_dir, initial_shot, qr_sms_source_tag)
                        else:
                            on_qr_handoff(profile_dir, initial_shot)
                    except Exception as exc:
                        logger.warning(f"[GoogleLogin/QR->SMS] 交接回调异常: {exc}")
                controller = None
                in_post_qr_background = True
                post_qr_budget = max(
                    120.0,
                    float(max(1, int(qr_sms_max_attempts or _MAX_PHONE_ATTEMPTS)))
                    * (float(qr_sms_wait_timeout_sec or 60.0) + 30.0)
                    + 60.0,
                )
                task_deadline = time.monotonic() + post_qr_budget
                timeout_triggered.clear()

                def _post_qr_watchdog_fn(budget_sec: float = post_qr_budget) -> None:
                    if post_qr_done_event.wait(timeout=budget_sec):
                        return
                    timeout_triggered.set()
                    logger.warning(
                        f"[GoogleLogin/QR->SMS] 后台自动接码达到独立时限上限 ({budget_sec:.0f}s)，触发停止 | email={clean_email}"
                    )
                    grace = max(0.0, float(_hard_kill_grace_sec))
                    if post_qr_done_event.wait(timeout=grace):
                        return
                    force_killed.set()
                    _force_terminate_profile_browsers(profile_dir)

                post_qr_watchdog = threading.Thread(
                    target=_post_qr_watchdog_fn,
                    name="glogin-postqr-watchdog",
                    daemon=True,
                )
                post_qr_watchdog.start()

            def _run_auto_sms_flow(source_kind: str, fallback_msg: str) -> Optional[GoogleLoginResult]:
                """统一处理登录阶段的扫码/自由输手机号自动接码；支持客户前端等待（离场自动无缝转后台）与全程关键节点截证。"""
                nonlocal qr_sms_fallback_attempted, qr_sms_source_tag, post_qr_init_shot
                nonlocal post_qr_sms_progressed, post_qr_sms_meta, pending_kind
                qr_sms_fallback_attempted = True
                from_phone = source_kind == "phone_verify"
                qr_sms_source_tag = "phone_verify" if from_phone else "qr_verify"
                _wait_screenshot_ready(page, qr_sms_source_tag, task_deadline=task_deadline)
                init_shot = _save_screenshot(page, clean_email, qr_sms_source_tag)
                post_qr_init_shot = init_shot
                _emit_evidence(
                    "login_phone_verify" if from_phone else "login_qr_verify",
                    "登录弹输手机号" if from_phone else "登录弹扫码",
                    init_shot,
                )

                stay_on_frontend = bool(
                    wait_frontend_during_qr_sms
                    and controller is not None
                    and not controller.is_cancelled()
                )
                if stay_on_frontend:
                    _notify_controller(
                        controller,
                        "running",
                        "正在自动完成谷歌安全验证，请留在本页勿关闭（约 1~2 分钟）...",
                    )
                else:
                    _detach_qr_sms_to_background(init_shot)

                fb_status, fb_meta = _try_qr_to_sms_fallback(
                    page,
                    context,
                    clean_email,
                    qr_sms_fallback_provider,
                    max_attempts=qr_sms_max_attempts,
                    sms_wait_timeout_sec=qr_sms_wait_timeout_sec,
                    task_deadline=task_deadline,
                    from_phone_input=from_phone,
                    controller=controller if stay_on_frontend else None,
                    on_client_disconnected=(lambda: _detach_qr_sms_to_background(init_shot)) if stay_on_frontend else None,
                    get_deadline=lambda: task_deadline,
                )
                post_qr_sms_meta = dict(fb_meta)
                if fb_status == "progressed":
                    post_qr_sms_progressed = True
                    pending_kind = ""
                    return None
                final_shot = str(fb_meta.get("screenshot_path") or init_shot)
                if final_shot and final_shot != init_shot:
                    _emit_evidence("login_sms_failed", "登录接码未通过", final_shot)
                fb_detail = str(fb_meta.get("detail") or fb_status)
                _report_post_qr_once(
                    ok=False,
                    status=fb_status,
                    detail=fb_detail,
                    screenshot_path=final_shot,
                    screenshot_has_email=False,
                )
                return GoogleLoginResult(
                    False,
                    f"{fallback_msg}（{fb_detail}）",
                    profile_dir,
                    final_shot,
                    error_tag=qr_sms_source_tag,
                )

            def _enter_oauth_phase() -> Optional[GoogleLoginResult]:
                """登录完成后在同一已登录会话内进入通用 OAuth 授权确认阶段（复完整套交互挑战能力）。"""
                nonlocal in_oauth_phase, osid_verified_once, osid_upgrade_started
                if post_login_oauth is None or in_oauth_phase or in_verify_probe_phase:
                    return None
                in_oauth_phase = True
                osid_verified_once = False
                osid_upgrade_started = False
                _reset_phase_counters()

                def _intercept_oauth(route: Any) -> None:
                    req_url = str(getattr(getattr(route, "request", None), "url", "") or "")
                    if post_login_oauth.record_callback_url(req_url):
                        route.fulfill(
                            status=200,
                            content_type="text/html; charset=utf-8",
                            body="<html><body>OK</body></html>",
                        )
                        return
                    route.continue_()

                route_fn = getattr(page, "route", None)
                if callable(route_fn) and getattr(post_login_oauth, "callback_url_pattern", ""):
                    route_fn(post_login_oauth.callback_url_pattern, _intercept_oauth)

                _notify_controller(
                    controller,
                    "running",
                    "账号已登录，正在进行授权确认，如弹出验证请按提示操作...",
                )
                logger.info(f"[GoogleLogin] 登录完成，进入同会话 OAuth 授权阶段 | email={clean_email}")
                oauth_nav_ms = int(max(1.0, _remaining_budget(task_deadline, 60.0)) * 1000)
                try:
                    page.goto(post_login_oauth.auth_url, wait_until="domcontentloaded", timeout=oauth_nav_ms)
                except Exception as exc:
                    if post_login_oauth.is_done():
                        return _on_oauth_complete()
                    logger.warning(f"[GoogleLogin] 打开 OAuth 授权页失败 | email={clean_email} | err={exc}")
                    return _fail_with_shot("oauth_goto_failed", "打开授权确认页失败，请重试")
                _human_pause(300, 500, page=page)
                post_login_oauth.record_callback_url(str(getattr(page, "url", "") or ""))
                if post_login_oauth.is_done():
                    return _on_oauth_complete()
                return None

            def _is_verify_probe_settled() -> bool:
                if not in_verify_probe_phase or post_login_oauth is None:
                    return False
                inspect_fn = getattr(post_login_oauth, "inspect_verify_probe_page", None)
                if not callable(inspect_fn):
                    return False
                st, _dtl = inspect_fn(page)
                return bool(st and st != "continue")

            def _enter_verify_probe_phase(probe_url: str) -> Optional[GoogleLoginResult]:
                """拿到 RT 且接口确认需验证后，趁客户仍在线用独立短预算推开验证入口页直至直达扫脸/扫码页。"""
                nonlocal in_oauth_phase, in_verify_probe_phase, task_deadline
                now_m = time.monotonic()
                # 独立短预算（最多 90s 且严格早于全局总时限至少 15s 主动收尾），确保绝不触发外层超时翻盘
                outer_safe_cap = (float(task_deadline) - 15.0) if task_deadline is not None else (now_m + 90.0)
                probe_deadline = min(now_m + 90.0, outer_safe_cap)
                if probe_deadline <= now_m + 5.0:
                    return _finish_verify_probe_blocked("剩余会话时间不足，跳过验证页预检", skip_shot=True)
                in_oauth_phase = False
                in_verify_probe_phase = True
                task_deadline = probe_deadline
                _reset_phase_counters()
                _notify_controller(
                    controller,
                    "running",
                    "授权已完成，正在确认验证环境，如弹出验证请按提示操作...",
                )
                logger.info(f"[GoogleLogin] 授权完成，进入同会话验证页预检阶段 | email={clean_email}")
                probe_nav_ms = int(max(5.0, _remaining_budget(task_deadline, 45.0)) * 1000)
                try:
                    page.goto(probe_url, wait_until="domcontentloaded", timeout=probe_nav_ms)
                except Exception as exc:
                    logger.warning(f"[GoogleLogin] 打开验证预检页异常 | email={clean_email} | err={exc}")
                    return _finish_verify_probe_blocked(f"打开验证页失败:{type(exc).__name__}")
                _human_pause(400, 650, page=page)
                return None

            def _on_oauth_complete() -> Optional[GoogleLoginResult]:
                """OAuth 回调完成后的统一收口：若调用方提供验证页预检入口则无缝进入预检阶段，否则直接成功。"""
                resolve_probe_fn = getattr(post_login_oauth, "resolve_next_probe_url", None)
                if callable(resolve_probe_fn):
                    _notify_controller(controller, "running", "授权已完成，正在检测验证状态...")
                    try:
                        sig_params = list(inspect.signature(resolve_probe_fn).parameters.values())
                        accepts_dl = any(
                            p.name == "deadline_mono" or p.kind == inspect.Parameter.VAR_KEYWORD
                            for p in sig_params
                        )
                        next_url = str(
                            (resolve_probe_fn(deadline_mono=task_deadline) if accepts_dl else resolve_probe_fn())
                            or ""
                        ).strip()
                    except Exception as exc:
                        logger.warning(f"[GoogleLogin] 授权后预检入口解析异常: {exc}")
                        next_url = ""
                    if next_url:
                        return _enter_verify_probe_phase(next_url)
                return _succeed_login("登录并授权成功，会话已保存到指定目录")

            def _on_google_login_complete(already_logged_in: bool = False) -> Optional[GoogleLoginResult]:
                """统一收口：先在 myaccount 拍完登录态留证图（自动接码或常规登录各留一证）；后台离场单直接收尾，否则进入 OAuth。"""
                nonlocal login_evidence_captured, login_ok_shot
                _ensure_post_qr_proof_reported()
                if (
                    not post_qr_sms_progressed
                    and not login_evidence_captured
                    and on_evidence_screenshot is not None
                    and current_page is not None
                    and not force_killed.is_set()
                    and _is_myaccount_authenticated_url(str(getattr(current_page, "url", "") or ""))
                ):
                    login_evidence_captured = True
                    ev_stage = "login_reused" if already_logged_in else "login_self_ok"
                    ev_label = "复用已有登录态(未接码)" if already_logged_in else "客户自行登录成功(未接码)"
                    # 此时页面已停留在 myaccount.google.com/personal-info，就地 1 次快拍留证，零额外跳转
                    shot = _save_screenshot(current_page, clean_email, ev_stage, timeout_ms=5000)
                    if shot:
                        login_ok_shot = shot
                        _emit_evidence(ev_stage, ev_label, shot)
                if in_post_qr_background:
                    return _succeed_login()
                if post_login_oauth is not None and not in_oauth_phase and not in_verify_probe_phase:
                    return _enter_oauth_phase()
                if already_logged_in:
                    local_msg = "已处于登录状态，无需重复登录"
                    _notify_controller(controller, "success", "验证已通过，现在您可以自行登录该账号了")
                    logger.info(f"[GoogleLogin] {local_msg} | email={clean_email}")
                    return GoogleLoginResult(True, local_msg, profile_dir, login_ok_shot)
                return _succeed_login()

            _notify_controller(controller, "running", "正在打开验证页面...")
            nav_ms = int(max(1.0, _remaining_budget(task_deadline, 60.0)) * 1000)
            if _has_auth_cookies(context):
                page.goto(GOOGLE_VERIFY_URL, wait_until="domcontentloaded", timeout=nav_ms)
                _human_pause(300, 500, page=page)
                if _is_logged_in(page, context, clean_email):
                    done_res = _on_google_login_complete(already_logged_in=True)
                    if done_res is not None:
                        return done_res
                elif "myaccount.google.com/intro" in str(page.url or "").lower():
                    signin_link = (
                        None
                        if has_custom_login_url
                        else _first_visible(page, ('a[href*="accounts.google.com/ServiceLogin"]',), timeout_ms=800)
                    )
                    if signin_link is not None:
                        _human_click(page, signin_link)
                    else:
                        nav_ms = int(max(1.0, _remaining_budget(task_deadline, 60.0)) * 1000)
                        page.goto(effective_login_url, wait_until="domcontentloaded", timeout=nav_ms)
                    _human_pause(300, 500, page=page)
            else:
                # 首次无鉴权 Cookie 的账号直接进入登录页，跳过 myaccount -> intro 二次重定向节省 3~5 秒
                page.goto(effective_login_url, wait_until="domcontentloaded", timeout=nav_ms)
                _human_pause(300, 500, page=page)

            def _try_switch_challenge(from_kind: str, running_tip: str = "") -> Tuple[str, Optional[GoogleLoginResult]]:
                """统一封装“试试其他方式”切换，避免在多个挑战分支里重复抄写超时/取消与状态判断。"""
                nonlocal try_another_way_clicks
                try_another_way_clicks += 1
                if running_tip:
                    _notify_controller(controller, "running", running_tip)
                switched_kind, _np, _err = _click_try_another_way(
                    page,
                    context,
                    clean_email,
                    from_kind,
                    controller=controller,
                    task_deadline=task_deadline,
                )
                if switched_kind == "task_timeout":
                    return "abort", _finish_timeout()
                if switched_kind == "cancelled":
                    return "abort", _fail_with_shot("cancelled", "页面已关闭或已取消验证")
                if switched_kind not in (from_kind, "not_found", "click_failed", "loading", "phone_unknown"):
                    return "switched", None
                return "stayed", None

            def _enter_live_challenge(
                stay_kinds: Sequence[str],
                *,
                initial_prompt: str,
                done_prompt: str,
                timeout_tag: str,
                timeout_error: str,
                save_sms_context: bool = False,
            ) -> Tuple[bool, Optional[GoogleLoginResult]]:
                """在安全的 Google /challenge/ 页受控开启实时点击交互（受全局总时限与心跳回收保护）。"""
                nonlocal pending_sms_context_shot, pending_sms_context_tail, pending_kind
                if (
                    controller is None
                    or not _is_safe_live_challenge_url(str(getattr(page, "url", "") or ""))
                ):
                    return False, None
                sel_tail = _extract_masked_phone_tail(_body_text(page)) if save_sms_context else ""
                initial_shot = _capture_screenshot_bytes(page) if save_sms_context else b""
                captured_frames: List[bytes] = []
                resolved = _interact_live_challenge(
                    page,
                    context,
                    clean_email,
                    controller,
                    stay_kinds=stay_kinds,
                    initial_prompt=initial_prompt,
                    done_prompt=done_prompt,
                    timeout_tag=timeout_tag,
                    timeout_error=timeout_error,
                    require_challenge_path=True,
                    timeout_sec=interaction_timeout_sec,
                    task_deadline=task_deadline,
                    timeout_msg=timeout_msg,
                    last_frame_out=captured_frames if save_sms_context else None,
                    done_check=_is_verify_probe_settled if in_verify_probe_phase else None,
                )
                if resolved is None:
                    if save_sms_context:
                        final_shot = captured_frames[-1] if captured_frames else initial_shot
                        if final_shot:
                            pending_sms_context_shot = final_shot
                        if sel_tail:
                            pending_sms_context_tail = sel_tail
                    pending_kind = ""
                    return True, None
                r_tag, r_msg = resolved
                if r_tag == "task_timeout":
                    return True, _finish_timeout()
                return True, _fail_with_shot(r_tag, r_msg)

            def _click_phone_send_target(btn_loc: Any) -> Optional[GoogleLoginResult]:
                nonlocal phone_choice_clicks, pending_kind, pending_sms_context_shot, pending_sms_context_tail
                choice_text = ""
                try:
                    choice_text = str(btn_loc.inner_text(timeout=300) or "")
                except Exception:
                    pass
                choice_tail = _extract_masked_phone_tail(choice_text) or _extract_masked_phone_tail(_body_text(page))
                if kind != "phone_send_choice":
                    choice_shot = _capture_screenshot_bytes(page)
                    if choice_shot:
                        pending_sms_context_shot = choice_shot
                else:
                    # 不把自动点击“短信/致电”前的按钮页旧截图覆盖到后续输码页，避免误导用户以为尚未发送
                    pending_sms_context_shot = b""
                if choice_tail:
                    pending_sms_context_tail = choice_tail
                run_tip = (
                    f"已选择通过（尾号 {choice_tail}）接收验证码，正在跳转..."
                    if choice_tail
                    else "正在触发手机短信验证码..."
                )
                _notify_controller(controller, "running", run_tip)
                pre_alerts = _snapshot_alert_texts(page)
                _human_click(page, btn_loc)
                phone_choice_clicks += 1
                new_kind, _np, _err = _wait_state_change(
                    page,
                    context,
                    clean_email,
                    kind,
                    timeout_sec=12.0,
                    controller=controller,
                    task_deadline=task_deadline,
                    ignore_alerts=pre_alerts,
                )
                if new_kind == "task_timeout":
                    return _finish_timeout()
                if new_kind == "cancelled":
                    return _fail_with_shot("cancelled", "页面已关闭或已取消验证")
                pending_kind = ""
                return None

            # 单次核验最多执行 50 步有效状态动作（不含纯 loading 轮询，loading 由 15s pending_since 超时独立兜底），
            # 外层 400 次总循环上限防止异常页面在 loading 与其他状态间高频抖动导致无限循环。
            for _loop in range(400):
                if timeout_triggered.is_set() or _is_deadline_exceeded(task_deadline):
                    return _finish_timeout()
                if controller is not None and controller.is_cancelled():
                    if in_verify_probe_phase:
                        return _finish_verify_probe_blocked("验证页预检期间页面已关闭")
                    if post_qr_sms_progressed and not in_post_qr_background and not in_oauth_phase and not post_qr_reported:
                        # 自动接码已提交通过、尚未完成 myaccount 截证前客户关页绝不丢单，无缝转后台完成截证与收尾
                        _detach_qr_sms_to_background(post_qr_init_shot)
                        continue
                    return _fail_with_shot("cancelled", "页面已关闭或已取消验证")

                if in_verify_probe_phase and post_login_oauth is not None:
                    inspect_fn = getattr(post_login_oauth, "inspect_verify_probe_page", None)
                    if callable(inspect_fn):
                        probe_status, probe_detail = inspect_fn(page)
                        if probe_status and probe_status != "continue":
                            probe_labels = {
                                "face_ready": "反重力已达扫脸页",
                                "qr_ready": "反重力已达扫码页",
                                "already_verified": "反重力验证已通过",
                                "disabled": "反重力验证页账号停用",
                            }
                            probe_shot = _save_screenshot(page, clean_email, f"ag_{probe_status}", timeout_ms=15000)
                            if probe_shot:
                                _emit_evidence(
                                    f"ag_{probe_status}",
                                    probe_labels.get(probe_status, f"反重力预检({probe_status})"),
                                    probe_shot,
                                )
                            rec_fn = getattr(post_login_oauth, "record_verify_probe_outcome", None)
                            if callable(rec_fn):
                                try:
                                    rec_fn(probe_status, str(probe_detail or ""), probe_shot)
                                except Exception as exc:
                                    logger.warning(f"[GoogleLogin] 记录验证页预检结果异常: {exc}")
                            return _succeed_login("登录、授权与验证预检已完成", shot_path=probe_shot)

                if in_oauth_phase and post_login_oauth is not None:
                    post_login_oauth.record_callback_url(str(getattr(page, "url", "") or ""))
                    if post_login_oauth.is_done():
                        done_oauth = _on_oauth_complete()
                        if done_oauth is not None:
                            return done_oauth
                        continue

                kind, payload = _classify_page(page, context, clean_email)

                if kind == "oauth_callback" and in_oauth_phase and post_login_oauth is not None:
                    post_login_oauth.record_callback_url(str(getattr(page, "url", "") or ""))
                    if post_login_oauth.is_done():
                        done_oauth = _on_oauth_complete()
                        if done_oauth is not None:
                            return done_oauth
                        continue
                    _human_pause(150, 240, page=page)
                    continue

                if kind in ("logged_in", "logged_in_osid_only") and (in_oauth_phase or in_verify_probe_phase):
                    if pending_kind != kind:
                        pending_kind = kind
                        pending_since = time.monotonic()
                    if pending_since is not None and (time.monotonic() - pending_since) >= 12.0:
                        if in_verify_probe_phase:
                            return _finish_verify_probe_blocked("验证页预检意外回落到账号主页超时")
                        return _fail_with_shot("oauth_goto_failed", "授权页未正常跳转，请重试")
                    _human_pause(220, 350, page=page)
                    continue

                if kind == "logged_in":
                    done_res = _on_google_login_complete()
                    if done_res is not None:
                        return done_res
                    continue

                if kind == "logged_in_osid_only":
                    osid_verified_once = True
                    # 仅在首次遇到 OSID-only 且剩余总预算充足（>=20s，避免临近总时限补 Cookie 引发超时）时，
                    # 执行 1 次静默 ServiceLogin 补齐 .google.com 主域 SID/LSID Cookie；任何阻力均立刻按已验证成功返回。
                    if (
                        not osid_upgrade_started
                        and clean_password
                        and _remaining_budget(task_deadline, 30.0) >= 20.0
                    ):
                        osid_upgrade_started = True
                        email_submits = 0
                        pwd_submits = 0
                        chooser_clicks = 0
                        confirm_identifier_clicks = 0
                        intro_clicks = 0
                        pending_kind = ""
                        _notify_controller(controller, "running", "验证已通过，正在同步登录状态...")
                        logger.info(
                            f"[GoogleLogin] 检测到 myaccount OSID 已登录态，执行 1 次静默登录补齐主域 Cookie | email={clean_email}"
                        )
                        try:
                            nav_ms = int(min(15.0, max(1.0, _remaining_budget(task_deadline, 15.0))) * 1000)
                            page.goto(effective_login_url, wait_until="domcontentloaded", timeout=nav_ms)
                            _human_pause(300, 500, page=page)
                            continue
                        except Exception as exc:
                            logger.warning(
                                f"[GoogleLogin] OSID 静默补齐主域 Cookie 导航异常，直接按已登录成功返回 | email={clean_email} | err={exc}"
                            )
                            done_res = _on_google_login_complete()
                            if done_res is not None:
                                return done_res
                            continue
                    done_res = _on_google_login_complete()
                    if done_res is not None:
                        return done_res
                    continue

                # 一旦已在 myaccount 确认 OSID 有效登录，静默补 Cookie 阶段仅允许无交互步骤继续；
                # 若遇任何交互挑战或异常状态，绝不打扰/降级已通过核验的用户，直接返回成功（或进入 OAuth 阶段）。
                _OSID_UPGRADE_SILENT_KINDS = (
                    "loading",
                    "intro_unauth",
                    "account_chooser",
                    "confirm_identifier",
                    "email_input",
                    "password_input",
                    "interstitial_dismiss",
                    "interstitial_speedbump",
                )
                if osid_verified_once and not in_oauth_phase and not in_verify_probe_phase and kind not in _OSID_UPGRADE_SILENT_KINDS:
                    logger.info(
                        f"[GoogleLogin] OSID 静默补 Cookie 遇到非静默状态 ({kind})，直接按已登录成功返回 | email={clean_email}"
                    )
                    done_res = _on_google_login_complete()
                    if done_res is not None:
                        return done_res
                    continue

                if kind != "loading":
                    action_steps += 1
                    if action_steps > 50:
                        break

                if kind == "oauth_consent" and in_oauth_phase:
                    if oauth_consent_clicks < 2:
                        _notify_controller(controller, "running", "正在自动确认授权...")
                        clicked_ok = _safe_click(page, payload, desc="oauth_consent_approve")
                        oauth_consent_clicks += 1
                        if clicked_ok:
                            new_kind, _np, _err = _wait_state_change(
                                page,
                                context,
                                clean_email,
                                "oauth_consent",
                                timeout_sec=10.0,
                                controller=controller,
                                task_deadline=task_deadline,
                            )
                            if new_kind == "task_timeout":
                                return _finish_timeout()
                            if new_kind == "cancelled":
                                return _fail_with_shot("cancelled", "页面已关闭或已取消验证")
                            pending_kind = ""
                            continue
                        _human_pause(300, 500, page=page)
                        continue
                    cur_oauth_parsed = urlparse(str(getattr(page, "url", "") or "").lower())
                    if (
                        controller is not None
                        and cur_oauth_parsed.netloc == "accounts.google.com"
                        and ("/signin/oauth" in (cur_oauth_parsed.path or "") or "/o/oauth2" in (cur_oauth_parsed.path or ""))
                    ):
                        resolved = _interact_live_challenge(
                            page,
                            context,
                            clean_email,
                            controller,
                            stay_kinds=("oauth_consent", "loading"),
                            initial_prompt="请在下方画面中点击「继续 / 允许」完成授权确认",
                            done_prompt="已点击授权确认，正在完成登记...",
                            timeout_tag="oauth_consent_timeout",
                            timeout_error="等待授权确认超时，请重试",
                            require_challenge_path=False,
                            timeout_sec=interaction_timeout_sec,
                            task_deadline=task_deadline,
                            timeout_msg=timeout_msg,
                        )
                        if resolved is None:
                            pending_kind = ""
                            continue
                        r_tag, r_msg = resolved
                        if r_tag == "task_timeout":
                            return _finish_timeout()
                        return _fail_with_shot(r_tag, r_msg)
                    return _fail_with_shot("oauth_consent_timeout", "授权确认页面未响应，请重试")

                if kind == "invalid_totp" and controller is not None:
                    if _first_visible(page, ("input#totpPin", 'input[name="totpPin"]'), timeout_ms=400) is not None:
                        resolved = _interact_totp_input(
                            page,
                            context,
                            clean_email,
                            controller,
                            initial_prompt=(
                                "2FA 密钥校验未通过，请输入完整的 2FA 密钥（16~32 位字母数字，不能填 6 位验证码），没有请加售后客服"
                                if require_full_totp_secret
                                else "两步验证码有误或已过期，请输入验证器当前最新的 6 位验证码"
                            ),
                            had_prior_error=True,
                            require_full_totp_secret=require_full_totp_secret,
                            on_secret_accepted=_on_totp_secret_accepted,
                            timeout_sec=interaction_timeout_sec,
                            task_deadline=task_deadline,
                            timeout_msg=timeout_msg,
                            done_check=_is_verify_probe_settled if in_verify_probe_phase else None,
                        )
                        if resolved is None:
                            pending_kind = ""
                            continue
                        r_tag, r_msg = resolved
                        if r_tag == "task_timeout":
                            return _finish_timeout()
                        return _fail_with_shot(r_tag, r_msg)

                if kind == "qr_verify":
                    cur_low_url = str(getattr(page, "url", "") or "").lower()
                    cur_low_body = _normalize_text(_body_text(page))
                    if not _is_strong_qr_verify_page(cur_low_url, cur_low_body):
                        # 非强特征扫码页（无 /qrcode URL 且无 g.co/verify/ 短链）可能是从 /challenge/selection
                        # 点击其他验证方式后的 SPA 过渡帧（旧菜单瞬间置灰或旧文案未卸载）；短暂稳定复核 2 次再终局拦截，
                        # 避免误杀邮箱验证码/短信验证等正常跳转。
                        stayed_qr = True
                        for _ in range(2):
                            if timeout_triggered.is_set() or _is_deadline_exceeded(task_deadline):
                                return _finish_timeout()
                            if controller is not None and controller.is_cancelled():
                                return _fail_with_shot("cancelled", "页面已关闭或已取消验证")
                            _human_pause(350, 450, page=page)
                            re_kind, _re_payload = _classify_page(page, context, clean_email)
                            if re_kind != "qr_verify":
                                stayed_qr = False
                                break
                        if not stayed_qr:
                            pending_kind = ""
                            continue
                    if in_verify_probe_phase:
                        # 2026-12-29 实盘纠偏（xavierdavid35）：Google 常在 /signin/continue 过渡页提前渲染
                        # 「扫描二维码 + 使用您的手机自拍」双选项；预检期绝不可绕过 inspect_verify_probe_page
                        # 仅凭「扫描二维码」字样抢跑标成 qr_ready，必须复核权威探针或确认已到强特征扫码页。
                        inspect_fn = getattr(post_login_oauth, "inspect_verify_probe_page", None) if post_login_oauth is not None else None
                        p_status, p_detail = ("", "")
                        if callable(inspect_fn):
                            try:
                                p_status, p_detail = inspect_fn(page)
                            except Exception:
                                p_status, p_detail = ("", "")
                        if p_status and p_status != "continue":
                            probe_labels = {
                                "face_ready": "反重力已达扫脸页",
                                "qr_ready": "反重力已达扫码页",
                                "already_verified": "反重力验证已通过",
                                "disabled": "反重力验证页账号停用",
                            }
                            probe_shot = _save_screenshot(page, clean_email, f"ag_{p_status}", timeout_ms=15000)
                            if probe_shot:
                                _emit_evidence(
                                    f"ag_{p_status}",
                                    probe_labels.get(p_status, f"反重力预检({p_status})"),
                                    probe_shot,
                                )
                            rec_fn = getattr(post_login_oauth, "record_verify_probe_outcome", None)
                            if callable(rec_fn):
                                try:
                                    rec_fn(p_status, str(p_detail or ""), probe_shot)
                                except Exception as exc:
                                    logger.warning(f"[GoogleLogin] 记录验证页预检结果异常: {exc}")
                            return _succeed_login("登录、授权与验证预检已完成", shot_path=probe_shot)
                        if not _is_strong_qr_verify_page(cur_low_url, cur_low_body):
                            _human_pause(300, 450, page=page)
                            continue
                        probe_shot = _save_screenshot(page, clean_email, "ag_qr_ready", timeout_ms=15000)
                        if probe_shot:
                            _emit_evidence("ag_qr_ready", "反重力已达扫码页", probe_shot)
                        rec_fn = getattr(post_login_oauth, "record_verify_probe_outcome", None)
                        if callable(rec_fn):
                            try:
                                rec_fn("qr_ready", "验证页已直达扫码二维码页", probe_shot)
                            except Exception as exc:
                                logger.warning(f"[GoogleLogin] 记录验证页预检结果异常: {exc}")
                        return _succeed_login("登录、授权与验证预检已完成", shot_path=probe_shot)
                    if in_oauth_phase:
                        _wait_screenshot_ready(page, "oauth_qr_verify", task_deadline=task_deadline)
                        oauth_qr_shot = _save_screenshot(page, clean_email, "oauth_qr_verify")
                        if oauth_qr_shot:
                            _emit_evidence("oauth_qr_blocked", "反重力授权弹扫码", oauth_qr_shot)
                        oauth_qr_msg = "账号已登录，但授权确认触发扫码验证"
                        if controller is not None:
                            controller.set_state("failed", oauth_qr_msg, screenshot_path=oauth_qr_shot)
                        return GoogleLoginResult(False, oauth_qr_msg, profile_dir, oauth_qr_shot, error_tag="oauth_qr_verify")
                    if qr_sms_fallback_provider is not None and not qr_sms_fallback_attempted:
                        auto_sms_res = _run_auto_sms_flow("qr_verify", str(payload))
                        if auto_sms_res is not None:
                            return auto_sms_res
                        continue

                if kind == "account_disabled" and post_qr_sms_progressed:
                    _wait_screenshot_ready(current_page, "account_disabled", task_deadline=task_deadline)
                    _human_pause(350, 550, page=current_page)
                    has_email = _is_email_visually_shown(current_page, clean_email)
                    shot = _save_screenshot(current_page, clean_email, "qr_sms_verified_disabled", timeout_ms=15000)
                    if not shot:
                        _human_pause(800, 1200, page=current_page)
                        shot = _save_screenshot(current_page, clean_email, "qr_sms_verified_disabled", timeout_ms=15000)
                    if shot:
                        _emit_evidence(
                            "login_sms_disabled",
                            "接码通过·账号已停用(含邮箱)" if has_email else "接码通过·账号已停用",
                            shot,
                        )
                    _report_post_qr_once(
                        ok=True,
                        status="verified_disabled",
                        detail="短信验证已通过，登录后 Google 提示账号已停用/锁定",
                        screenshot_path=shot,
                        screenshot_has_email=has_email,
                    )
                    logger.info(
                        f"[GoogleLogin/QR->SMS] 自动接码验证已通过，但账号已被 Google 停用/锁定 | email={clean_email} "
                        f"| has_email_shot={has_email} | 截图={shot}"
                    )
                    return GoogleLoginResult(False, str(payload), profile_dir, shot, error_tag="account_disabled")

                if kind in ("account_disabled", "browser_rejected", "account_not_found", "wrong_password", "invalid_totp", "qr_verify"):
                    return _fail_with_shot(kind, str(payload), wait_render=True)

                if kind != pending_kind:
                    pending_kind = kind
                    pending_since = time.monotonic()

                if kind == "loading":
                    if pending_since is not None and (time.monotonic() - pending_since) >= 15.0:
                        logger.warning(f"[GoogleLogin] email_timeout | url={page.url}")
                        return _fail_with_shot("email_timeout", "验证页面加载超时，请重试")
                    _human_pause(180, 260, page=page)
                    continue

                if kind == "interstitial_dismiss":
                    cur_url = str(getattr(page, "url", "") or "").lower()
                    url_key = cur_url.split("?", 1)[0]
                    if interstitial_clicks >= 5 or interstitial_url_clicks.get(url_key, 0) >= 3:
                        logger.warning(f"[GoogleLogin] confirm_timeout | url={page.url}")
                        return _fail_with_shot("confirm_timeout", "验证结果确认超时，请重试")
                    _notify_controller(controller, "running", "正在确认验证结果...")
                    btn = _visible_button(page, _DISMISS_RE)
                    if btn is None and "gds.google.com/web/" in cur_url:
                        btn = _visible_button(page, _GDS_CONFIRM_FALLBACK_RE)
                    if btn is not None and _safe_click(page, btn, desc="interstitial_dismiss"):
                        interstitial_clicks += 1
                        interstitial_url_clicks[url_key] = interstitial_url_clicks.get(url_key, 0) + 1
                        prev_raw_url = str(getattr(page, "url", "") or "")
                        for _w in range(10):
                            if str(getattr(page, "url", "") or "") != prev_raw_url:
                                break
                            if _classify_page(page, context, clean_email)[0] != "interstitial_dismiss":
                                break
                            _human_pause(220, 320, page=page)
                        continue
                    if pending_since is not None and (time.monotonic() - pending_since) >= 15.0:
                        logger.warning(f"[GoogleLogin] confirm_timeout | url={page.url}")
                        return _fail_with_shot("confirm_timeout", "验证结果确认超时，请重试")
                    _human_pause(220, 350, page=page)
                    continue

                if kind == "interstitial_speedbump":
                    cur_url = str(getattr(page, "url", "") or "").lower()
                    url_key = cur_url.split("?", 1)[0]
                    if interstitial_clicks >= 5 or interstitial_url_clicks.get(url_key, 0) >= 3:
                        logger.warning(f"[GoogleLogin] confirm_timeout | url={page.url}")
                        return _fail_with_shot("confirm_timeout", "验证结果确认超时，请重试")
                    _notify_controller(controller, "running", "正在确认验证结果...")
                    btn = _visible_button(page, _SPEEDBUMP_RE) or _visible_button(page, _DISMISS_RE)
                    if btn is not None and _safe_click(page, btn, desc="interstitial_speedbump"):
                        interstitial_clicks += 1
                        interstitial_url_clicks[url_key] = interstitial_url_clicks.get(url_key, 0) + 1
                        prev_raw_url = str(getattr(page, "url", "") or "")
                        for _w in range(10):
                            if str(getattr(page, "url", "") or "") != prev_raw_url:
                                break
                            if _classify_page(page, context, clean_email)[0] != "interstitial_speedbump":
                                break
                            _human_pause(220, 320, page=page)
                        continue
                    if pending_since is not None and (time.monotonic() - pending_since) >= 15.0:
                        logger.warning(f"[GoogleLogin] confirm_timeout | url={page.url}")
                        return _fail_with_shot("confirm_timeout", "验证结果确认超时，请重试")
                    _human_pause(220, 350, page=page)
                    continue

                if kind == "intro_unauth":
                    if intro_clicks >= 2:
                        logger.warning(f"[GoogleLogin] email_timeout | url={page.url}")
                        return _fail_with_shot("email_timeout", "验证页面加载超时，请重试")
                    _notify_controller(
                        controller,
                        "running",
                        "验证已通过，正在同步登录状态..." if osid_upgrade_started else "正在打开登录页面...",
                    )
                    signin_link = (
                        None
                        if has_custom_login_url
                        else _first_visible(page, ('a[href*="accounts.google.com/ServiceLogin"]',), timeout_ms=800)
                    )
                    if signin_link is not None:
                        _safe_click(page, signin_link, desc="intro_signin")
                    else:
                        nav_ms = int(max(1.0, _remaining_budget(task_deadline, 60.0)) * 1000)
                        page.goto(effective_login_url, wait_until="domcontentloaded", timeout=nav_ms)
                    intro_clicks += 1
                    _human_pause(350, 600, page=page)
                    continue

                if kind == "account_chooser":
                    if chooser_clicks >= 3:
                        logger.warning(f"[GoogleLogin] email_timeout | url={page.url}")
                        return _fail_with_shot("email_timeout", "验证页面加载超时，请重试")
                    _notify_controller(
                        controller,
                        "running",
                        "验证已通过，正在同步登录状态..." if osid_upgrade_started else "正在提交账号...",
                    )
                    items = page.locator("[data-identifier]")
                    clicked = False
                    target_canon = _canonical_email(clean_email)
                    for idx in range(min(items.count(), 10)):
                        item = items.nth(idx)
                        ident = str(item.get_attribute("data-identifier") or "").strip()
                        if _canonical_email(ident) == target_canon and item.is_visible(timeout=300):
                            clicked = _safe_click(page, item, desc="account_chooser_item")
                            if clicked:
                                break
                    if not clicked:
                        other = _visible_button(
                            page, re.compile(r"(使用其他账号|使用另一个账号|use another account)", re.IGNORECASE)
                        )
                        if other is not None:
                            clicked = _safe_click(page, other, desc="use_another_account")
                    chooser_clicks += 1
                    if clicked:
                        new_kind, _np, _err = _wait_state_change(
                            page,
                            context,
                            clean_email,
                            "account_chooser",
                            timeout_sec=12.0,
                            controller=controller,
                            task_deadline=task_deadline,
                        )
                        if new_kind == "task_timeout":
                            return _finish_timeout()
                        if new_kind == "cancelled":
                            return _fail_with_shot("cancelled", "页面已关闭或已取消验证")
                        pending_kind = ""
                    else:
                        _human_pause(350, 600, page=page)
                    continue

                if kind == "confirm_identifier":
                    # 同一会话最多点击 2 次 confirmidentifier 重登确认页，防止页面无响应形成死循环。
                    if confirm_identifier_clicks >= 2:
                        logger.warning(f"[GoogleLogin] email_timeout(confirm_identifier) | url={page.url}")
                        return _fail_with_shot("email_timeout", "验证页面加载超时，请重试")
                    body_emails = _EMAIL_RE.findall(_body_text(page).lower())
                    target_canon = _canonical_email(clean_email)
                    if body_emails and not any(_canonical_email(found) == target_canon for found in body_emails):
                        # 确认页显示的不是目标账号时，不点击确认，改为跳转标准登录页重新选择/输入目标邮箱
                        _notify_controller(
                            controller,
                            "running",
                            "验证已通过，正在同步登录状态..." if osid_upgrade_started else "正在切换目标账号...",
                        )
                        nav_ms = int(max(1.0, _remaining_budget(task_deadline, 30.0)) * 1000)
                        page.goto(effective_login_url, wait_until="domcontentloaded", timeout=nav_ms)
                        confirm_identifier_clicks += 1
                        _human_pause(350, 600, page=page)
                        pending_kind = ""
                        continue
                    _notify_controller(
                        controller,
                        "running",
                        "验证已通过，正在同步登录状态..." if osid_upgrade_started else "正在确认账号信息...",
                    )
                    next_btn = _first_visible(
                        page, ("#identifierNext button", "#identifierNext"), timeout_ms=800
                    ) or _visible_button(page, re.compile(r"^\s*(下一步|继续|next|continue)\s*$", re.IGNORECASE))
                    confirm_identifier_clicks += 1
                    if next_btn is not None and _safe_click(page, next_btn, desc="confirm_identifier_next"):
                        new_kind, _np, _err = _wait_state_change(
                            page,
                            context,
                            clean_email,
                            "confirm_identifier",
                            timeout_sec=12.0,
                            controller=controller,
                            task_deadline=task_deadline,
                        )
                        if new_kind == "task_timeout":
                            return _finish_timeout()
                        if new_kind == "cancelled":
                            return _fail_with_shot("cancelled", "页面已关闭或已取消验证")
                        pending_kind = ""
                    else:
                        _human_pause(350, 600, page=page)
                    continue

                if kind == "email_input":
                    if email_submits >= 2:
                        logger.warning(f"[GoogleLogin] after_email_timeout | url={page.url}")
                        return _fail_with_shot("after_email_timeout", "账号信息验证超时，请重试")

                    # 弱网/冷启下 Google 核心登录脚本（~3.5MB）可能尚未下载就绪；先可取消地等待就绪，
                    # 防止抢跑点击尚未绑定事件的按钮导致无响应（节点快或缓存命中时 0ms~2s 立即放行）。
                    ready_state = _wait_email_page_ready(
                        page,
                        timeout_sec=28.0,
                        controller=controller,
                        task_deadline=task_deadline,
                        loading_tip=(
                            "验证已通过，正在同步登录状态..."
                            if osid_upgrade_started
                            else "正在加载验证页面组件，请稍候..."
                        ),
                    )
                    if ready_state == "task_timeout":
                        return _finish_timeout()
                    if ready_state == "cancelled":
                        return _fail_with_shot("cancelled", "页面已关闭或已取消验证")
                    if ready_state in ("ready_waited", "timeout"):
                        re_kind, re_payload = _classify_page(page, context, clean_email)
                        if re_kind != "email_input":
                            pending_kind = ""
                            continue
                        payload = re_payload

                    _notify_controller(
                        controller,
                        "running",
                        "验证已通过，正在同步登录状态..." if osid_upgrade_started else "正在提交账号...",
                    )
                    logger.info(f"[GoogleLogin] 正在输入邮箱: {clean_email}")
                    pre_alerts = _snapshot_alert_texts(page)
                    _human_type(page, payload, clean_email)
                    try:
                        typed_val = str(payload.input_value(timeout=1500) or "")
                    except Exception:
                        typed_val = clean_email
                    if typed_val != clean_email:
                        logger.warning(
                            f"[GoogleLogin] 邮箱输入回读不一致，清空重填 | expected_len={len(clean_email)} | actual_len={len(typed_val)}"
                        )
                        _human_type(page, payload, clean_email)
                    _human_pause(200, 380, page=page)
                    _submit_with_next(page, ("#identifierNext button", "#identifierNext"), payload)
                    email_submits += 1
                    new_kind, new_payload, err_txt = _wait_state_change(
                        page,
                        context,
                        clean_email,
                        "email_input",
                        timeout_sec=15.0,
                        controller=controller,
                        task_deadline=task_deadline,
                        ignore_alerts=pre_alerts,
                    )
                    # 15s 时若页面进度条/按钮仍处于加载态（慢节点请求仍在途），不强杀，顺延最多 15s 等其自然返回
                    if new_kind == "email_input" and not err_txt and _is_email_submit_busy(page):
                        logger.info(f"[GoogleLogin] 邮箱提交仍在加载中，顺延等待最多 15s | email={clean_email}")
                        new_kind, new_payload, err_txt = _wait_state_change(
                            page,
                            context,
                            clean_email,
                            "email_input",
                            timeout_sec=15.0,
                            controller=controller,
                            task_deadline=task_deadline,
                            ignore_alerts=pre_alerts,
                        )
                    if new_kind == "task_timeout":
                        return _finish_timeout()
                    if new_kind == "cancelled":
                        return _fail_with_shot("cancelled", "页面已关闭或已取消验证")
                    if new_kind == "account_not_found":
                        return _fail_with_shot("account_not_found", str(new_payload))
                    if new_kind == "email_input" and err_txt:
                        if any(h in _normalize_text(err_txt) for h in ("couldn't find", "找不到")):
                            return _fail_with_shot("account_not_found", "未找到该 Google 账号，请核对邮箱")
                        return _fail_with_shot("after_email_timeout", err_txt)
                    if new_kind == "email_input":
                        # 首次无报错超时多由核心 JS 下载断流或按钮事件未响应引起：刷新页面补齐资源后自愈重试 1 次
                        if email_submits < 2 and _remaining_budget(task_deadline, 30.0) >= 20.0:
                            logger.warning(
                                f"[GoogleLogin] 首次提交邮箱无响应，刷新登录页重试 (1/2) | email={clean_email} | url={page.url}"
                            )
                            _notify_controller(
                                controller,
                                "running",
                                (
                                    "验证已通过，正在同步登录状态..."
                                    if osid_upgrade_started
                                    else "验证页面响应较慢，正在自动刷新重试..."
                                ),
                            )
                            reload_fn = getattr(page, "reload", None)
                            nav_ms = int(max(1.0, _remaining_budget(task_deadline, 30.0)) * 1000)
                            try:
                                if callable(reload_fn):
                                    reload_fn(wait_until="domcontentloaded", timeout=nav_ms)
                                else:
                                    page.goto(effective_login_url, wait_until="domcontentloaded", timeout=nav_ms)
                            except Exception as exc:
                                logger.warning(f"[GoogleLogin] 邮箱页自动刷新异常，继续原地重提 | err={exc}")
                            _human_pause(300, 500, page=page)
                            pending_kind = ""
                            continue
                        logger.warning(f"[GoogleLogin] after_email_timeout | url={page.url}")
                        return _fail_with_shot("after_email_timeout", "账号信息验证超时，请重试")
                    pending_kind = ""
                    continue

                if kind == "password_input":
                    if pwd_submits >= 2:
                        logger.warning(f"[GoogleLogin] password_timeout | url={page.url}")
                        return _fail_with_shot("password_timeout", "密码验证页面超时，请重试")
                    _notify_controller(
                        controller,
                        "running",
                        "验证已通过，正在同步登录状态..." if osid_upgrade_started else "正在校验密码...",
                    )
                    logger.info(f"[GoogleLogin] 正在输入密码: {clean_email}")
                    pre_alerts = _snapshot_alert_texts(page)
                    _human_type(page, payload, clean_password)
                    _human_pause(200, 380, page=page)
                    _submit_with_next(page, ("#passwordNext button", "#passwordNext"), payload)
                    pwd_submits += 1
                    new_kind, new_payload, err_txt = _wait_state_change(
                        page,
                        context,
                        clean_email,
                        "password_input",
                        timeout_sec=12.0,
                        controller=controller,
                        task_deadline=task_deadline,
                        ignore_alerts=pre_alerts,
                        done_check=_is_verify_probe_settled if in_verify_probe_phase else None,
                    )
                    if new_kind == "task_timeout":
                        return _finish_timeout()
                    if new_kind == "cancelled":
                        return _fail_with_shot("cancelled", "页面已关闭或已取消验证")
                    if new_kind == "wrong_password":
                        return _fail_with_shot("wrong_password", str(new_payload))
                    if new_kind == "password_input" and err_txt:
                        norm_err = _normalize_text(err_txt)
                        if any(h in norm_err for h in _WRONG_PASSWORD_HINTS):
                            if "发生了更改" in norm_err or "was changed" in norm_err:
                                return _fail_with_shot("wrong_password", err_txt)
                            return _fail_with_shot("wrong_password", "账号密码错误，请核对后重试")
                        return _fail_with_shot("password_timeout", err_txt)
                    pending_kind = ""
                    continue

                if kind == "totp_selection":
                    if (
                        controller is not None
                        and not str(active_totp_secret or "").strip()
                        and _has_usable_selection_choice(page, exclude_totp=True)
                    ):
                        handled_live, live_res = _enter_live_challenge(
                            ("challenge_selection", "totp_selection", "loading"),
                            initial_prompt="请在下方画面中直接点击您要使用的验证方式",
                            done_prompt="已选择验证方式，正在进入下一步...",
                            timeout_tag="selection_timeout",
                            timeout_error="等待选择验证方式超时，请重试",
                            save_sms_context=True,
                        )
                        if live_res is not None:
                            return live_res
                        if handled_live:
                            continue
                    if not str(active_totp_secret or "").strip() and controller is None:
                        return _fail_with_shot("missing_totp", "该账号需要两步验证，请填写完整的 2FA 密钥后重试")
                    if totp_selection_clicks >= 3:
                        return _fail_with_shot("confirm_timeout", "验证结果确认超时，请重试")
                    _notify_controller(controller, "running", "正在进入两步验证...")
                    clicked_tile = _safe_click(page, payload, desc="totp_selection")
                    totp_selection_clicks += 1
                    if clicked_tile:
                        new_kind, _np, _err = _wait_state_change(
                            page,
                            context,
                            clean_email,
                            "totp_selection",
                            timeout_sec=10.0,
                            controller=controller,
                            task_deadline=task_deadline,
                        )
                        if new_kind == "task_timeout":
                            return _finish_timeout()
                        if new_kind == "cancelled":
                            return _fail_with_shot("cancelled", "页面已关闭或已取消验证")
                    else:
                        _human_pause(350, 600, page=page)
                    pending_kind = ""
                    continue

                if kind == "totp_input":
                    need_interactive_totp = (
                        not str(active_totp_secret or "").strip()
                        or (require_full_totp_secret and bool(extract_direct_totp_code(active_totp_secret)))
                    )
                    if need_interactive_totp:
                        if controller is None:
                            return _fail_with_shot("missing_totp", "该账号需要两步验证，请填写完整的 2FA 密钥后重试")
                        resolved = _interact_totp_input(
                            page,
                            context,
                            clean_email,
                            controller,
                            require_full_totp_secret=require_full_totp_secret,
                            on_secret_accepted=_on_totp_secret_accepted,
                            timeout_sec=interaction_timeout_sec,
                            task_deadline=task_deadline,
                            timeout_msg=timeout_msg,
                            done_check=_is_verify_probe_settled if in_verify_probe_phase else None,
                        )
                        if resolved is None:
                            pending_kind = ""
                            continue
                        r_tag, r_msg = resolved
                        if r_tag == "task_timeout":
                            return _finish_timeout()
                        return _fail_with_shot(r_tag, r_msg)

                    if controller is not None and used_initial_totp:
                        resolved = _interact_totp_input(
                            page,
                            context,
                            clean_email,
                            controller,
                            had_prior_error=True,
                            require_full_totp_secret=require_full_totp_secret,
                            on_secret_accepted=_on_totp_secret_accepted,
                            timeout_sec=interaction_timeout_sec,
                            task_deadline=task_deadline,
                            timeout_msg=timeout_msg,
                            done_check=_is_verify_probe_settled if in_verify_probe_phase else None,
                        )
                        if resolved is None:
                            pending_kind = ""
                            continue
                        r_tag, r_msg = resolved
                        if r_tag == "task_timeout":
                            return _finish_timeout()
                        return _fail_with_shot(r_tag, r_msg)

                    is_direct_totp = bool(extract_direct_totp_code(active_totp_secret))
                    if totp_submits >= (1 if is_direct_totp else 2):
                        err_hint = (
                            "6 位两步验证码有误或已过期，请获取最新 6 位验证码后重试"
                            if is_direct_totp
                            else "两步验证码有误或已过期，请核对 2FA 密钥是否正确"
                        )
                        return _fail_with_shot("invalid_totp", err_hint)
                    try:
                        code, is_direct_totp = resolve_totp_code(active_totp_secret)
                    except ValueError as exc:
                        if controller is not None:
                            used_initial_totp = True
                            resolved = _interact_totp_input(
                                page,
                                context,
                                clean_email,
                                controller,
                                initial_prompt=(
                                    "填写的 2FA 密钥格式有误，请输入完整的 Base32 2FA 密钥（不能填 6 位验证码），没有请加售后客服"
                                    if require_full_totp_secret
                                    else "填写的 2FA 密钥格式有误，请直接输入验证器当前 6 位数字（或正确密钥）"
                                ),
                                require_full_totp_secret=require_full_totp_secret,
                                on_secret_accepted=_on_totp_secret_accepted,
                                timeout_sec=interaction_timeout_sec,
                                task_deadline=task_deadline,
                                timeout_msg=timeout_msg,
                                done_check=_is_verify_probe_settled if in_verify_probe_phase else None,
                            )
                            if resolved is None:
                                pending_kind = ""
                                continue
                            r_tag, r_msg = resolved
                            if r_tag == "task_timeout":
                                return _finish_timeout()
                            return _fail_with_shot(r_tag, r_msg)
                        return _fail_with_shot("invalid_totp_secret", str(exc))
                    _notify_controller(controller, "running", "正在校验两步验证码...")
                    if is_direct_totp:
                        logger.info(f"[GoogleLogin] 正在填入用户提供的 6 位 2FA 验证码: {clean_email}")
                    else:
                        logger.info(f"[GoogleLogin] 正在输入 2FA 6位验证码: {clean_email}")
                    pre_alerts = _snapshot_alert_texts(page)
                    _human_type(page, payload, code)
                    _human_pause(200, 380, page=page)
                    _submit_with_next(page, ("#totpNext button", "#totpNext"), payload)
                    totp_submits += 1
                    used_initial_totp = True
                    new_kind, new_payload, err_txt = _wait_state_change(
                        page,
                        context,
                        clean_email,
                        "totp_input",
                        timeout_sec=12.0,
                        controller=controller,
                        task_deadline=task_deadline,
                        ignore_alerts=pre_alerts,
                        done_check=_is_verify_probe_settled if in_verify_probe_phase else None,
                    )
                    if new_kind == "task_timeout":
                        return _finish_timeout()
                    if new_kind == "cancelled":
                        return _fail_with_shot("cancelled", "页面已关闭或已取消验证")
                    if new_kind == "invalid_totp" or (new_kind == "totp_input" and err_txt):
                        if controller is not None:
                            resolved = _interact_totp_input(
                                page,
                                context,
                                clean_email,
                                controller,
                                initial_prompt=(
                                    "之前填写的 2FA 密钥校验未通过，请核对后重新输入完整的 2FA 密钥（不能填 6 位验证码），没有请加售后客服"
                                    if require_full_totp_secret
                                    else "之前填写的两步验证码已过期或有误，请输入验证器当前最新的 6 位验证码"
                                ),
                                had_prior_error=True,
                                require_full_totp_secret=require_full_totp_secret,
                                on_secret_accepted=_on_totp_secret_accepted,
                                timeout_sec=interaction_timeout_sec,
                                task_deadline=task_deadline,
                                timeout_msg=timeout_msg,
                                done_check=_is_verify_probe_settled if in_verify_probe_phase else None,
                            )
                            if resolved is None:
                                pending_kind = ""
                                continue
                            r_tag, r_msg = resolved
                            if r_tag == "task_timeout":
                                return _finish_timeout()
                            return _fail_with_shot(r_tag, r_msg)
                        if new_kind == "invalid_totp":
                            return _fail_with_shot(
                                "invalid_totp",
                                "6 位两步验证码有误或已过期，请获取最新 6 位验证码后重试"
                                if is_direct_totp
                                else str(new_payload),
                            )
                        return _fail_with_shot(
                            "invalid_totp",
                            "6 位两步验证码有误或已过期，请获取最新 6 位验证码后重试"
                            if is_direct_totp
                            else "两步验证码有误或已过期，请核对 2FA 密钥或重新获取 6 位验证码后重试",
                        )
                    pending_kind = ""
                    continue

                if kind == "captcha":
                    if controller is None:
                        if keep_open_on_captcha:
                            shot = _save_screenshot(page, clean_email, "captcha")
                            done_event.set()
                            notice = "已保留截图，浏览器窗口保持打开供你查看/处理；关闭浏览器窗口后程序自动结束。"
                            logger.info(f"[GoogleLogin] {notice}")
                            print(notice)
                            if _wait_until_browser_closed(context, page, clean_email):
                                return GoogleLoginResult(True, "人工处理后已登录成功，会话已保存到指定目录", profile_dir)
                            return GoogleLoginResult(False, str(payload), profile_dir, shot, error_tag="captcha")
                        return _fail_with_shot("captcha", str(payload))
                    resolved = _interact_captcha(
                        page,
                        context,
                        clean_email,
                        controller,
                        timeout_sec=interaction_timeout_sec,
                        task_deadline=task_deadline,
                        timeout_msg=timeout_msg,
                        done_check=_is_verify_probe_settled if in_verify_probe_phase else None,
                    )
                    if resolved is None:
                        pending_kind = ""
                        continue
                    r_tag, r_msg = resolved
                    if r_tag == "task_timeout":
                        return _finish_timeout()
                    return _fail_with_shot(r_tag, r_msg)

                if kind == "challenge_selection":
                    if controller is not None:
                        handled_live, live_res = _enter_live_challenge(
                            ("challenge_selection", "loading"),
                            initial_prompt="请在下方画面中直接点击您要使用的验证方式",
                            done_prompt="已选择验证方式，正在进入下一步...",
                            timeout_tag="selection_timeout",
                            timeout_error="等待选择验证方式超时，请重试",
                            save_sms_context=True,
                        )
                        if live_res is not None:
                            return live_res
                        if handled_live:
                            continue
                        return _fail_with_shot("unsupported_challenge", "多次选择验证方式后仍未完成，请查看下方截图或联系售后协助")
                    if payload is not None and phone_choice_clicks < 2:
                        click_res = _click_phone_send_target(payload)
                        if click_res is not None:
                            return click_res
                        continue
                    if keep_open_on_captcha:
                        shot = _save_screenshot(page, clean_email, "phone_verify")
                        done_event.set()
                        notice = "已保留截图，浏览器窗口保持打开供你查看/处理；关闭浏览器窗口后程序自动结束。"
                        logger.info(f"[GoogleLogin] {notice}")
                        print(notice)
                        if _wait_until_browser_closed(context, page, clean_email):
                            return GoogleLoginResult(True, "人工处理后已登录成功，会话已保存到指定目录", profile_dir)
                        return GoogleLoginResult(False, "当前账号需要选择验证方式", profile_dir, shot, error_tag="unsupported_challenge")
                    return _fail_with_shot("unsupported_challenge", "当前账号触发暂不支持的验证方式，请查看下方截图或联系售后协助")

                if kind == "phone_send_choice":
                    if in_verify_probe_phase:
                        return _finish_verify_probe_blocked("验证页触发手机/短信选择，已停止（未发短信）")
                    if phone_choice_clicks < 2:
                        click_res = _click_phone_send_target(payload)
                        if click_res is not None:
                            return click_res
                        continue
                    return _fail_with_shot("phone_input_missing", "当前页面需要手机或身份验证，请查看下方截图")

                if kind == "phone_input":
                    if in_verify_probe_phase:
                        return _finish_verify_probe_blocked("验证页触发手机号输入，已停止（未发短信）")
                    if (
                        not in_oauth_phase
                        and qr_sms_fallback_provider is not None
                        and not qr_sms_fallback_attempted
                        and not _extract_masked_phone_tail(_body_text(page))
                    ):
                        auto_sms_res = _run_auto_sms_flow("phone_verify", "当前页面需要手机短信验证")
                        if auto_sms_res is not None:
                            return auto_sms_res
                        continue
                    if controller is None:
                        if keep_open_on_captcha:
                            shot = _save_screenshot(page, clean_email, "phone_verify")
                            done_event.set()
                            notice = "已保留截图，浏览器窗口保持打开供你查看/处理；关闭浏览器窗口后程序自动结束。"
                            logger.info(f"[GoogleLogin] {notice}")
                            print(notice)
                            if _wait_until_browser_closed(context, page, clean_email):
                                return GoogleLoginResult(True, "人工处理后已登录成功，会话已保存到指定目录", profile_dir)
                            return GoogleLoginResult(False, "需要完成手机验证", profile_dir, shot, error_tag="phone_verify")
                        return _fail_with_shot("phone_verify", "需要完成手机验证")
                    resolved = _interact_phone_input(
                        page,
                        context,
                        clean_email,
                        controller,
                        timeout_sec=interaction_timeout_sec,
                        task_deadline=task_deadline,
                        timeout_msg=timeout_msg,
                    )
                    pending_sms_context_shot = b""
                    pending_sms_context_tail = ""
                    if resolved is None:
                        pending_kind = ""
                        continue
                    r_tag, r_msg = resolved
                    if r_tag == "task_timeout":
                        return _finish_timeout()
                    return _fail_with_shot(r_tag, r_msg)

                if kind in (
                    "sms_code_input",
                    "email_code_input",
                    "backup_code_input",
                    "recovery_email_input",
                    "device_security_code",
                    "web_security_code",
                ):
                    if in_verify_probe_phase and kind == "sms_code_input":
                        return _finish_verify_probe_blocked("验证页触发短信验证码输入，已停止（未发短信）")
                    should_auto_switch = try_another_way_clicks < 1 and (
                        kind == "web_security_code"
                        or (kind == "device_security_code" and bool(str(active_totp_secret or "").strip()))
                    )
                    if should_auto_switch:
                        sw_status, sw_res = _try_switch_challenge(
                            kind,
                            "正在切换至两步验证或其他验证方式...",
                        )
                        if sw_res is not None:
                            return sw_res
                        if sw_status == "switched":
                            pending_kind = ""
                            continue
                    if payload is None:
                        return _fail_with_shot("unsupported_challenge", "当前账号触发暂不支持的验证方式，请查看下方截图或联系售后协助")
                    if controller is None:
                        if keep_open_on_captcha:
                            shot = _save_screenshot(page, clean_email, "phone_verify")
                            done_event.set()
                            notice = "已保留截图，浏览器窗口保持打开供你查看/处理；关闭浏览器窗口后程序自动结束。"
                            logger.info(f"[GoogleLogin] {notice}")
                            print(notice)
                            if _wait_until_browser_closed(context, page, clean_email):
                                return GoogleLoginResult(True, "人工处理后已登录成功，会话已保存到指定目录", profile_dir)
                            return GoogleLoginResult(False, "需要完成手机验证", profile_dir, shot, error_tag="phone_verify")
                        return _fail_with_shot("phone_verify", "需要完成手机验证")
                    code_mode = {
                        "sms_code_input": "sms",
                        "email_code_input": "email",
                        "backup_code_input": "backup_code",
                        "recovery_email_input": "recovery_email",
                        "device_security_code": "device_security_code",
                        "web_security_code": "web_security_code",
                    }[kind]
                    notice_now = pending_code_notice
                    pending_code_notice = ""
                    resolved = _interact_code_input(
                        page,
                        context,
                        clean_email,
                        controller,
                        is_device_security_code=(kind == "device_security_code"),
                        is_web_security_code=(kind == "web_security_code"),
                        code_mode=code_mode,
                        initial_notice=notice_now,
                        context_screenshot_bytes=(pending_sms_context_shot if kind == "sms_code_input" else b""),
                        fallback_phone_tail=(pending_sms_context_tail if kind == "sms_code_input" else ""),
                        timeout_sec=interaction_timeout_sec,
                        task_deadline=task_deadline,
                        timeout_msg=timeout_msg,
                        done_check=_is_verify_probe_settled if in_verify_probe_phase else None,
                    )
                    pending_sms_context_shot = b""
                    pending_sms_context_tail = ""
                    if resolved is None:
                        pending_kind = ""
                        continue
                    r_tag, r_msg = resolved
                    if r_tag == "task_timeout":
                        return _finish_timeout()
                    if r_tag == "switch_method":
                        sw_status, sw_res = _try_switch_challenge(kind, "正在尝试切换其他验证方式...")
                        if sw_res is not None:
                            return sw_res
                        if sw_status == "switched":
                            pending_kind = ""
                            continue
                        pending_code_notice = "当前页面未提供其他验证方式，请继续按下方截图完成输入"
                        pending_kind = ""
                        continue
                    return _fail_with_shot(r_tag, r_msg)

                if kind == "device_prompt":
                    if str(active_totp_secret or "").strip() and try_another_way_clicks < 1:
                        sw_status, sw_res = _try_switch_challenge("device_prompt", "正在切换至两步验证...")
                        if sw_res is not None:
                            return sw_res
                        if sw_status == "switched":
                            pending_kind = ""
                            continue
                    if controller is None:
                        if keep_open_on_captcha:
                            shot = _save_screenshot(page, clean_email, "device_prompt")
                            done_event.set()
                            notice = "已保留截图，浏览器窗口保持打开供你查看/处理；关闭浏览器窗口后程序自动结束。"
                            logger.info(f"[GoogleLogin] {notice}")
                            print(notice)
                            if _wait_until_browser_closed(context, page, clean_email):
                                return GoogleLoginResult(True, "人工处理后已登录成功，会话已保存到指定目录", profile_dir)
                            return GoogleLoginResult(False, "需要在手机端确认登录", profile_dir, shot, error_tag="device_prompt")
                        if pending_since is not None and (time.monotonic() - pending_since) >= 4.0:
                            return _fail_with_shot("unsupported_challenge", "当前账号触发暂不支持的验证方式，请查看下方截图或联系售后协助")
                        _human_pause(220, 350, page=page)
                        continue
                    resolved = _interact_device_prompt(
                        page,
                        context,
                        clean_email,
                        controller,
                        timeout_sec=min(float(interaction_timeout_sec or 120.0), 120.0),
                        task_deadline=task_deadline,
                        timeout_msg=timeout_msg,
                        done_check=_is_verify_probe_settled if in_verify_probe_phase else None,
                    )
                    if resolved is None:
                        pending_kind = ""
                        continue
                    r_tag, r_msg = resolved
                    if r_tag == "task_timeout":
                        return _finish_timeout()
                    if r_tag == "switch_method":
                        sw_status, sw_res = _try_switch_challenge("device_prompt")
                        if sw_res is not None:
                            return sw_res
                        if sw_status == "switched":
                            pending_kind = ""
                            continue
                        return _fail_with_shot("unsupported_challenge", "当前账号未提供可用的其他验证方式，请查看下方截图或联系售后协助")
                    return _fail_with_shot(r_tag, r_msg)

                if kind in ("other_challenge", "phone_unknown"):
                    if kind == "other_challenge" and str(active_totp_secret or "").strip() and try_another_way_clicks < 1:
                        sw_status, sw_res = _try_switch_challenge("other_challenge", "正在切换其他验证方式...")
                        if sw_res is not None:
                            return sw_res
                        if sw_status == "switched":
                            pending_kind = ""
                            continue
                    elapsed_pending = (time.monotonic() - pending_since) if pending_since is not None else 0.0
                    if elapsed_pending >= 1.0 and _is_rate_limited_challenge(_normalize_text(_body_text(page))):
                        return _fail_with_shot("rate_limited", "该账号近期验证尝试过多或暂时受限，请稍后再试或查看下方截图")
                    settle_sec = 2.0 if kind == "phone_unknown" else 1.2
                    if (
                        controller is not None
                        and elapsed_pending >= settle_sec
                        and _is_safe_live_challenge_url(str(getattr(page, "url", "") or ""))
                    ):
                        handled_live, live_res = _enter_live_challenge(
                            (kind, "loading"),
                            initial_prompt="当前验证页需要您手动操作，请直接点击下方画面中的对应选项或按钮",
                            done_prompt="操作已响应，正在继续下一步...",
                            timeout_tag="challenge_timeout",
                            timeout_error="等待验证页手动操作超时，请重试",
                            save_sms_context=True,
                        )
                        if live_res is not None:
                            return live_res
                        if handled_live:
                            continue
                    if elapsed_pending >= 4.0:
                        if kind == "phone_unknown":
                            return _fail_with_shot("phone_input_missing", "当前页面需要手机或身份验证，请查看下方截图")
                        return _fail_with_shot("unsupported_challenge", "当前账号触发暂不支持的验证方式，请查看下方截图或联系售后协助")
                    _human_pause(200, 320, page=page)
                    continue

            return _fail_with_shot("max_rounds", "多次尝试后仍未完成验证，请查看下方截图")
    except Exception as exc:
        if in_verify_probe_phase:
            logger.warning(
                f"[GoogleLogin] 验证页预检阶段发生异常，保留已登录与 RT 正常收尾 | email={clean_email} | err={exc}"
            )
            return _finish_verify_probe_blocked(f"验证页预检异常:{type(exc).__name__}", shot=exception_shot)
        if osid_verified_once:
            logger.warning(
                f"[GoogleLogin] 已确认 myaccount OSID 登录有效，忽略补 Cookie 阶段异常并按成功返回 | email={clean_email} | err={exc}"
            )
            return _succeed_login()
        if timeout_triggered.is_set() or _is_deadline_exceeded(task_deadline):
            return _finish_timeout()
        shot = exception_shot
        if not shot and not force_killed.is_set():
            shot = _save_screenshot(current_page, clean_email, "exception")
        logger.exception(f"[GoogleLogin] 核验过程发生异常: {exc} | 截图={shot}")
        if in_post_qr_background:
            _report_post_qr_once(
                ok=False,
                status="exception",
                detail=f"后台自动接码异常：{type(exc).__name__}: {str(exc)[:100]}",
                screenshot_path=shot,
                screenshot_has_email=False,
            )
            return GoogleLoginResult(False, f"后台自动接码异常：{exc}", profile_dir, shot, error_tag="qr_verify")
        ui_msg = "验证过程出现临时异常，请稍后重试"
        if controller is not None:
            controller.set_state("failed", ui_msg, screenshot_path=shot)
        return GoogleLoginResult(
            False,
            ui_msg if controller is not None else f"登录过程发生异常：{exc}",
            profile_dir,
            shot,
            error_tag="exception",
        )
    finally:
        done_event.set()
        post_qr_done_event.set()
        if watchdog_thread is not None and watchdog_thread.is_alive():
            watchdog_thread.join(timeout=0.5)
        if post_qr_watchdog is not None and post_qr_watchdog.is_alive():
            post_qr_watchdog.join(timeout=0.5)


class _ProfileSelectionCancelled(Exception):
    """用户在交互式选择留存目录时主动取消。"""


def _resolve_saved_profile_target(
    profile_target: Optional[Union[str, Sequence[str]]] = None,
    *,
    index: Optional[int] = None,
    profile_base_dir: str = DEFAULT_PROFILE_BASE_DIR,
    input_fn: Callable[[str], str] = input,
) -> Tuple[str, str]:
    """
    解析要打开的已留存账号目录：支持直接传目录路径、传邮箱、传目录列表+序号，或自动扫描根目录交互选择。
    返回 `(resolved_dir, email_hint)`；目录不存在或序号非法时 Fail-Closed 抛出异常（绝不新建空目录）。
    """
    candidates: Optional[List[str]] = None
    if profile_target is None:
        base_root = Path(
            resolve_cross_platform_path(profile_base_dir, DEFAULT_SESSION_ROOT / "google_accounts")
        )
        if not base_root.is_dir():
            raise FileNotFoundError(f"账号留存根目录不存在：{base_root}")
        candidates = [
            str(d)
            for d in sorted(
                (p for p in base_root.iterdir() if p.is_dir()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
        ]
        if not candidates:
            raise FileNotFoundError(f"目录下没有任何已留存账号文件夹：{base_root}")
    elif not isinstance(profile_target, (str, bytes, os.PathLike)):
        candidates = [str(item or "").strip() for item in profile_target if str(item or "").strip()]
        if not candidates:
            raise ValueError("提供的账号目录列表为空")

    if candidates is not None:
        if index is not None:
            if isinstance(index, bool) or not isinstance(index, int):
                raise ValueError(f"目录序号必须为整数：{index!r}")
            if not (0 <= index < len(candidates)):
                raise ValueError(f"目录序号超出范围：{index}（有效范围 0~{len(candidates) - 1}）")
            chosen_raw = candidates[index]
            logger.info(f"[GoogleLogin] 按序号选择留存目录 [{index}] -> {chosen_raw}")
        else:
            print("可选已留存账号目录列表：")
            for idx, item in enumerate(candidates):
                print(f"  [{idx}] {item}")
            raw_choice = str(
                input_fn(f"请输入要打开的目录序号 (0~{len(candidates) - 1}，回车默认 0，输入 q 取消): ") or ""
            ).strip()
            if raw_choice.lower() in ("q", "quit", "exit"):
                raise _ProfileSelectionCancelled("用户已取消选择")
            if raw_choice == "":
                chosen_idx = 0
            else:
                try:
                    chosen_idx = int(raw_choice)
                except ValueError as exc:
                    raise ValueError(f"输入序号无效：{raw_choice!r}") from exc
                if not (0 <= chosen_idx < len(candidates)):
                    raise ValueError(f"目录序号超出范围：{chosen_idx}（有效范围 0~{len(candidates) - 1}）")
            chosen_raw = candidates[chosen_idx]
    else:
        chosen_raw = os.fspath(profile_target).strip()
        if not chosen_raw:
            raise ValueError("目录路径或邮箱不能为空")

    email_hint = ""
    if os.path.isdir(chosen_raw):
        resolved_dir = str(Path(chosen_raw).resolve())
    elif "@" in chosen_raw and "/" not in chosen_raw and "\\" not in chosen_raw:
        email_hint = chosen_raw
        resolved_dir = get_account_profile_dir(chosen_raw, profile_base_dir)
    else:
        resolved_dir = str(Path(resolve_cross_platform_path(chosen_raw, chosen_raw)).resolve())

    if not os.path.isdir(resolved_dir):
        raise FileNotFoundError(f"留存账号目录不存在（未新建空目录）：{resolved_dir}")
    return resolved_dir, email_hint


def open_saved_profile_browser(
    profile_target: Optional[Union[str, Sequence[str]]] = None,
    *,
    index: Optional[int] = None,
    profile_base_dir: str = DEFAULT_PROFILE_BASE_DIR,
    proxy: Optional[str] = None,
    start_url: str = GOOGLE_VERIFY_URL,
    lock_timeout_sec: float = 10.0,
    input_fn: Callable[[str], str] = input,
) -> GoogleLoginResult:
    """
    以可见桌面 Chrome 窗口直接打开已留存登录态的账号目录供人工查看/使用，直到手动关闭窗口后保存退出。

    :param profile_target: 目标目录路径、账号邮箱，或目录/邮箱列表（传列表或 `None` 时支持按 `index` 或控制台交互选择）
    :param index: 当 `profile_target` 为列表或 `None` 时指定 0 起的下标；传 `None` 时在控制台输出列表交互选择
    :param profile_base_dir: 传邮箱或扫描全部目录时的根目录，默认 `W:\\temp\\google_accounts`
    :param proxy: 代理地址；`None` 使用 `config/config.json`/日常默认代理（如 `7890`），`""` 直连，也可显式传 `"http://127.0.0.1:7891"`
    :param start_url: 打开后默认跳转地址，默认 `https://myaccount.google.com/personal-info`
    :param lock_timeout_sec: 目录独占锁等待秒数（防与后台并发核验任务同时写同一目录）
    """
    try:
        resolved_dir, _email_hint = _resolve_saved_profile_target(
            profile_target,
            index=index,
            profile_base_dir=profile_base_dir,
            input_fn=input_fn,
        )
    except _ProfileSelectionCancelled:
        msg = "已取消打开留存目录浏览器"
        print(msg)
        return GoogleLoginResult(False, msg, "", error_tag="cancelled")
    except FileNotFoundError as exc:
        msg = str(exc)
        logger.error(f"[GoogleLogin] {msg}")
        print(msg)
        return GoogleLoginResult(False, msg, "", error_tag="profile_not_found")
    except ValueError as exc:
        msg = str(exc)
        logger.error(f"[GoogleLogin] {msg}")
        print(msg)
        return GoogleLoginResult(False, msg, "", error_tag="invalid_selection")

    target_url = str(start_url or GOOGLE_VERIFY_URL).strip() or GOOGLE_VERIFY_URL
    logger.info(f"[GoogleLogin] 准备打开留存账号浏览器 | dir={resolved_dir} | url={target_url}")

    try:
        with _open_safe_chrome(resolved_dir, proxy, headless=False, lock_timeout_sec=lock_timeout_sec) as (context, page):
            nav_error = ""
            try:
                page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
                _human_pause(350, 550, page=page)
            except Exception as exc:
                nav_error = str(exc)
                logger.warning(f"[GoogleLogin] 打开留存目录页面失败 | dir={resolved_dir} | err={exc}")
                print(f"页面打开失败（请检查代理或网络）：{exc}")

            initial_active = _is_saved_session_page_active(page, context)
            has_cookies = _has_auth_cookies(context) or _has_myaccount_osid_cookies(context)
            if initial_active:
                status_tip = "当前目录检测到有效登录态，浏览器窗口将保持打开；关闭全部窗口后自动保存并退出。"
            elif has_cookies:
                status_tip = f"当前目录存在登录 Cookie（当前页：{getattr(page, 'url', '')}），关闭全部窗口后自动退出。"
            else:
                status_tip = "当前窗口已打开（暂未检测到活跃登录页，如会话过期可在窗口内确认）；关闭全部窗口后退出。"
            logger.info(f"[GoogleLogin] {status_tip} | dir={resolved_dir}")
            print(f"[{resolved_dir}] {status_tip}")

            # 传入空 email 让 _wait_until_browser_closed 基于通用登录 Cookie+域名判定（兼容点号归一化与纯目录入参）
            runtime_active = _wait_until_browser_closed(context, page, "")
            if nav_error and not (initial_active or runtime_active):
                return GoogleLoginResult(
                    False,
                    f"打开页面失败：{nav_error}",
                    resolved_dir,
                    error_tag="navigation_failed",
                )
            if initial_active or runtime_active:
                return GoogleLoginResult(True, "已确认处于登录状态，关闭窗口后会话已保存", resolved_dir)
            return GoogleLoginResult(
                False,
                "浏览器已关闭；打开期间未检测到有效 Google 登录态",
                resolved_dir,
                error_tag="not_logged_in",
            )
    except Exception as exc:
        msg = f"打开留存浏览器失败：{exc}"
        logger.exception(f"[GoogleLogin] {msg} | dir={resolved_dir}")
        return GoogleLoginResult(False, msg, resolved_dir, error_tag="open_failed")


if __name__ == "__main__":
    # ==================== 方式一：打开已通过账号的本地留存目录（默认开启） ====================
    # 仅保留最高会员等级（Google AI Ultra）的 9 个已登录账号（前 8 个已完成 3×3 免费 API Key，末位 1 个免费 API 受限 403）
    # 修改 SELECTED_INDEX（0 起）或设为 None 在控制台交互选择即可直接打开
    SAVED_PROFILE_DIRS =  [
    r"W:\temp\google_checkin_accounts\chaunnesseycostacamps_gmail_com"
    r"",  # 本人付费共享中 (3人组, Jan 20)
    r"W:\temp\google_accounts\sakthivelthangavel18021989_gmail_com",       # 家庭组管理员 (4人组, Jan 18)
    # r"W:\temp\google_accounts\brynnebedford_gmail_com",         # 共享成员 (3人组, Shakera共享)
]
    SELECTED_INDEX = 0            # 填 0~8 直接打开对应目录；设为 None 则运行时让你输入序号选择
    OPEN_PROXY = "http://127.0.0.1:7892"

    RUN_MODE = "open_profile"     # "open_profile"=打开上面选中的留存目录浏览器；"login"=执行下方单账号登录测试

    if RUN_MODE == "open_profile":
        total = len(SAVED_PROFILE_DIRS)
        if not total:
            raise SystemExit("目录列表为空。")

        start = SELECTED_INDEX

        # 如果设为 None，则手动选择起始索引
        if start is None:
            for i, path in enumerate(SAVED_PROFILE_DIRS):
                print(f"[{i}] {path}")

            raw = input(f"请输入起始索引（0~{total - 1}）：").strip()
            start = int(raw) if raw.isdecimal() else None

        # 检查索引是否合法
        if type(start) is not int or not 0 <= start < total:
            raise SystemExit(f"起始索引必须是 0~{total - 1} 之间的整数。")

        try:
            # 从指定索引开始，依次打开浏览器
            for index in range(start, total):
                print(f"\n正在打开索引 {index}，最后一个索引为 {total - 1}")

                # 当前浏览器关闭后，函数才会返回，循环才会继续
                result = open_saved_profile_browser(
                    SAVED_PROFILE_DIRS,
                    index=index,
                    proxy=OPEN_PROXY,
                )

                print(f"打开结果: {result.success}")
                print(f"状态说明: {result.message}")
                print(f"使用目录: {result.profile_dir}")

            print("已遍历完所选目录。")

        except KeyboardInterrupt:
            print("\n已停止，不再打开下一个目录。")