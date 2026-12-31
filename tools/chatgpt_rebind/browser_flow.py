# -*- coding: utf-8 -*-
"""ChatGPT 自动登录与邮箱换绑浏览器执行器（单一职责）。

本模块只负责：接收一次换绑任务的纯输入载荷与回调函数，按原账号邮箱生成独立持久化 Chrome 目录
（默认 `W:\\temp\\chatgpt_accounts\\<账号目录>`，与 `google_login` 一致，方便出错后手动打开调试），
用 Patchright 完成「自动登录原账号 -> 发起换绑发码 -> 等待并填入新邮箱 6 位码 -> 确认完成」。

严格边界：
- 不知道卡密、SQLite 数据库或 Web 框架的任何细节；
- 遇到 Cloudflare / 人机安全验证页**不再立即停止**：持续观察页面变化，等待无交互校验自然放行；
  若页面要求点击明确的确认按钮（或 Turnstile 勾选框）则按冷却节奏点击确认；不破解图形点选类验证码；
  仅受 `task_timeout_sec` 总任务时限与用户取消指令约束（防止极端死循环永久占用浏览器槽位）；
- 严禁在日志中打印密码或 2FA 密钥明文；
- 通过 `_user_data_dir_lock` 对同一账号目录加独占锁，退出时确定性关闭 Chrome 并释放锁；
- 提供 `execute_login(...)` 只执行登录这一段（不改邮箱、不进换绑流程），供登录稳定性压测复用。
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import random
import re
import time
from typing import Any, Optional
from urllib.parse import urlparse

from patchright.sync_api import sync_playwright

from core.paths import DEFAULT_SESSION_ROOT, resolve_cross_platform_path
from tools._browser_lock import USER_DATA_LOCK_TIMEOUT_SEC, UserDataDirLockTimeoutError, _user_data_dir_lock
from tools.google_login.totp import get_totp_code

from .config import DEFAULT_PROFILE_BASE_DIR

from .models import (
    ERR_ACCOUNT_NOT_FOUND,
    ERR_ACCOUNT_UNAVAILABLE,
    ERR_BROWSER_ERROR,
    ERR_CANCELLED,
    ERR_CLOUDFLARE_BLOCKED,
    ERR_EMAIL_CODE_FAILED,
    ERR_EMAIL_CODE_TIMEOUT,
    ERR_EMAIL_EDIT_UNAVAILABLE,
    ERR_NEW_EMAIL_REJECTED,
    ERR_OLD_EMAIL_LOCKED,
    ERR_TASK_TIMEOUT,
    ERR_UPSTREAM_RATE_LIMITED,
    ERR_VERIFY_UNCERTAIN,
    ERR_WRONG_2FA,
    ERR_WRONG_PASSWORD,
    CancelCheckCallback,
    CodeFeedbackCallback,
    EvidenceCallback,
    ProgressCallback,
    RebindPayload,
    RebindResult,
    WaitEmailCodeCallback,
    WaitTotpCallback,
)

logger = logging.getLogger("chatgpt_rebind.browser")

CHATGPT_HOME_URL = "https://chatgpt.com/"
CHATGPT_ACCOUNT_URL = "https://chatgpt.com/settings/account"

# 页面特征词（基于 2026-12-30 chatgpt.com / auth.openai.com 真实页面抓证）
_CLOUDFLARE_HINTS = (
    "正在进行安全验证",
    "防护恶意自动程序",
    "verify you are human",
    "just a moment",
    "attention required! | cloudflare",
    "checking your browser",
    "performing security verification",
    "challenges.cloudflare.com",
    "cf-turnstile",
)
_CREATE_ACCOUNT_HINTS = (
    "创建密码",
    "设置密码",
    "创建你的账户",
    "create a password",
    "create your account",
    "sign up for",
)
_ACCOUNT_UNAVAILABLE_HINTS = (
    "account has been deactivated",
    "account was deleted",
    "account is suspended",
    "账户已停用",
    "账户已被封禁",
    "账号已停用",
    "账号已被封禁",
    "does not have an account",
    "找不到该账户",
)
_WRONG_PASSWORD_HINTS = (
    "wrong email or password",
    "incorrect password",
    "wrong password",
    "密码不正确",
    "密码错误",
    "电子邮箱或密码错误",
    "电子邮件或密码错误",
)
_WRONG_2FA_HINTS = (
    "invalid code",
    "incorrect code",
    "code has expired",
    "wrong code",
    "验证码无效",
    "代码无效",
    "代码不正确",
    "无效代码",
    "无效的代码",
    "验证码不正确",
    "验证码错误",
    "验证码已过期",
)
_AUTH_2FA_HINTS = (
    "身份验证器",
    "authenticator",
    "one-time code",
    "一次性验证码",
    "two-factor",
    "多因素",
    "enter the code from your",
    "输入身份验证器",
)
_AUTH_EMAIL_CODE_HINTS = (
    "检查你的收件箱",
    "check your inbox",
    "发送的验证码",
    "sent a code to",
    "sent a verification code",
    "重新发送电子邮件",
    "resend email",
)
_LOGIN_MODAL_HINTS = (
    "登录或注册",
    "log in or sign up",
    "欢迎回来",
    "welcome back",
    "使用 google 账户继续",
    "continue with google",
)
# 精确文本匹配登录按钮：不能用 `button:has-text("登录")`，它会同时命中已登录页面的“退出登录”，
# 既会把 `/settings/account` 误判为未登录，还可能真的点下“退出登录”把已登录账号登出。
_LOGIN_BUTTON_SELECTORS = (
    '[data-testid="login-button"]',
    'button:text-is("登录")',
    'button:text-is("Log in")',
)
# 严格区分「目标新邮箱真实不可用」与「OpenAI 发码临时频控（请求过多）」：
# 临时频控允许自动冷却重试，且绝不能误报成“新邮箱已被注册”或扣减客户重试次数。
_NEW_EMAIL_RATE_LIMIT_HINTS = (
    "too many",
    "rate limit",
    "次数过多",
    "请求过多",
    "请稍后再试",
    "请稍后重试",
)
_NEW_EMAIL_ERROR_HINTS = (
    "already in use",
    "already associated",
    "already registered",
    "cannot use this email",
    "invalid email",
    "已被使用",
    "已关联",
    "已注册",
    "无法使用此电子邮箱",
    "电子邮箱无效",
)
SEND_EMAIL_RATE_LIMIT_RETRIES = 2
SEND_EMAIL_RATE_LIMIT_COOLDOWN_SEC = 15.0


def classify_new_email_dialog_error(dialog_text: str) -> str:
    """将编辑邮箱弹窗内的报错归类为 `rate_limit`（瞬态频控）、`rejected`（新邮箱不可用）或空串。"""
    low = str(dialog_text or "").lower()
    if any(h in low for h in _NEW_EMAIL_RATE_LIMIT_HINTS):
        return "rate_limit"
    if any(h in low for h in _NEW_EMAIL_ERROR_HINTS):
        return "rejected"
    return ""


def evaluate_email_verify_result(
    verify_status: int,
    verify_body: str,
    *,
    signout_seen: bool = False,
    body_text: str = "",
) -> bool:
    """新邮箱 6 位码提交后的严格终态判定（Fail-Closed，基于真实 OpenAI 协议实证）。

    真实协议：POST /backend-api/accounts/change_email/verify 返回 HTTP 200 {"success": true}，
    随后页面弹出「电子邮箱已验证」并触发 POST /api/auth/signout (200)。
    严禁仅凭页面退回未登录态就判成功，避免会话过期导致的误扣卡密。
    """
    status = int(verify_status or 0)
    if status >= 400:
        return False
    if 200 <= status < 300:
        raw = str(verify_body or "").strip()
        if raw:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict) and "success" in parsed:
                    return bool(parsed.get("success") is True)
            except Exception:
                pass
        return True
    # 极少数情况页面跳转过快未捕获到 verify 响应时，仅认明确的官方成功提示或紧随其后的 signout 200
    text = str(body_text or "")
    return bool(signout_seen or "电子邮箱已验证" in text or "email verified" in text.lower())
_EMAIL_CODE_ERROR_HINTS = (
    "invalid",
    "incorrect",
    "expired",
    "验证码无效",
    "验证码不正确",
    "验证码错误",
    "验证码已过期",
    "代码无效",
)
_VERIFY_EMAIL_MODAL_HINTS = (
    "验证电子邮箱",
    "verify email",
    "verify your email",
    "6 位验证码",
    "6-digit",
    "将在所有设备上退出",
    "所有设备上退出登录",
    "sign you out",
)
_EDIT_EMAIL_MODAL_HINTS = (
    "编辑电子邮箱",
    "edit email",
    "change email",
    "请输入新的电子邮箱",
    "enter a new email",
    "发送验证电子邮件",
    "send verification email",
)

# 新邮箱 6 位验证码与在线补填 2FA 最多允许重试次数；去掉会在填错码时无限死循环挂起浏览器
MAX_EMAIL_CODE_RETRIES = 3
MAX_2FA_INTERACTIVE_RETRIES = 3

# 人机验证处理节奏（只点击明确确认按钮 / Turnstile 勾选框，不破解图形点选验证码）：
# - 前 HUMAN_VERIFY_FIRST_CLICK_DELAY_SEC 秒纯观察等待自动放行，避免误打断正在进行的非交互式校验；
# - 仍出现明确确认控件时按 HUMAN_VERIFY_CLICK_INTERVAL_SEC 冷却点击；
# - 单段连续人机验证最多点击 HUMAN_VERIFY_MAX_CLICKS_PER_EPISODE 次，之后只等不点，直到总任务时限或取消。
# 去掉这些上限的可验证风险：已发 token 但跳转缓慢/硬封禁页面会被无限连点，触发二次风控并永久占用浏览器槽位。
HUMAN_VERIFY_FIRST_CLICK_DELAY_SEC = 8.0
HUMAN_VERIFY_CLICK_INTERVAL_SEC = 12.0
HUMAN_VERIFY_MAX_CLICKS_PER_EPISODE = 5
# 单段连续人机验证默认止损上限（秒）；去掉会导致卡死的人机验证占满整单 420s 拖垮全站 2 路并发槽位
DEFAULT_CLOUDFLARE_TIMEOUT_SEC = 120.0

# 登录表单幂等重试与状态确认窗口（秒）：
# 慢网络 / CF 放行后页面可能回跳到原表单，一次性布尔开关会导致不再重新输入而死等；但无间隔重发又会打断在途请求。
# 去掉冷却的风险：在页面正常跳转中重复提交表单触发 OpenAI 限流；冷却过短（<10s）会对慢响应页面反复打断提交。
AUTH_EMAIL_RETRY_COOLDOWN_SEC = 15.0
AUTH_PASSWORD_RETRY_COOLDOWN_SEC = 20.0
AUTH_2FA_RETRY_COOLDOWN_SEC = 25.0
# 提交 2FA 后的报错静默观察窗（秒）：实测 OpenAI 校验 2FA 跳回主页需 4~10s，期间上次失败留下的红字尚未卸载；
# 去掉该缓冲窗会在用户改填正确密钥后 1.6s 立即把旧红字当成新报错，把已成功的登录强行卡死。
AUTH_2FA_ERR_GRACE_SEC = 10.0
# 401 二次重验等待离开设置页的耐心窗口（秒）：真机实测 change_email/begin 返回 401 后，网页需约 4.8s 才跳去 auth.openai.com；
# 去掉该窗口会让重验循环看到尚未关闭的编辑邮箱弹窗就误判“重验已完成”，继而强行跳回设置页打断官方重验。
REAUTH_LEAVE_WAIT_SEC = 12.0
MAX_PASSWORD_LINK_CLICKS = 6
# 无“使用密码继续”入口时需持续确认才判原邮箱锁定：实测 `/email-verification` 渲染延迟可达 10~20s，
# 1.5s 就判死会把正常慢加载或 CF 回跳误判为永久风控锁；20s 上限避免真锁死时无限挂起。
AUTH_EMAIL_LOCKED_CONFIRM_SEC = 20.0
# 登录卡在未预期状态的停滞判死阈值：需明显大于正常 OAuth + CF JSD 跳转时间（实测可达 40s），且 CF 期间不计停滞。
AUTH_STAGNANT_TIMEOUT_SEC = 45.0


def get_account_profile_dir(
    email: str,
    profile_base_dir: str = DEFAULT_PROFILE_BASE_DIR,
) -> str:
    """为每个 ChatGPT 账号生成独立的持久化 Chrome 目录路径（命名规则与 google_login 一致）。"""
    clean_email = str(email or "").strip().lower()
    if not clean_email or "@" not in clean_email:
        raise ValueError(f"无效的邮箱地址: {email!r}")
    folder_name = re.sub(r"[^a-z0-9_-]+", "_", clean_email).strip("_-")
    base_root = resolve_cross_platform_path(
        profile_base_dir,
        DEFAULT_SESSION_ROOT / "chatgpt_accounts",
    )
    return str(Path(base_root) / folder_name)


def open_saved_profile(
    profile_dir: str,
    *,
    proxy: str = "",
    start_url: str = CHATGPT_ACCOUNT_URL,
    lock_timeout_sec: float = 10.0,
) -> str:
    """以可见 Chrome 窗口打开指定账号留存目录供手动查看与调试，直到用户关闭窗口后保存退出。"""
    resolved = str(Path(profile_dir).resolve())
    if not os.path.isdir(resolved):
        raise FileNotFoundError(f"账号目录不存在（未自动新建空目录）：{resolved}")

    launch_kwargs = _build_launch_options(resolved, proxy, headless=False)
    with _user_data_dir_lock(resolved, timeout=max(0.1, float(lock_timeout_sec))):
        with sync_playwright() as pw:
            context = pw.chromium.launch_persistent_context(**launch_kwargs)
            try:
                context.set_default_timeout(30000)
                page = context.pages[0] if context.pages else context.new_page()
                try:
                    page.goto(start_url or CHATGPT_ACCOUNT_URL, wait_until="domcontentloaded", timeout=45000)
                except Exception as exc:
                    logger.warning("[手动打开] 初始页面打开失败: %s", exc)

                print(f"已打开账号目录：{resolved}\n关闭所有浏览器窗口后自动保存并退出。", flush=True)
                # 等待用户手动关闭浏览器窗口
                while True:
                    try:
                        pages = list(context.pages)
                        if not pages or all(p.is_closed() for p in pages):
                            break
                    except Exception:
                        break
                    time.sleep(0.5)
            finally:
                try:
                    context.close()
                except Exception:
                    pass
    return resolved


def classify_page_state(
    *,
    url: str,
    title: str,
    body_text: str,
    has_cloudflare_frame: bool = False,
    has_password_input: bool = False,
    has_password_link: bool = False,
    has_email_input: bool = False,
    has_code_input: bool = False,
    has_login_button: bool = False,
    has_login_modal: bool = False,
    has_verify_email_modal: bool = False,
    has_edit_email_modal: bool = False,
) -> str:
    """纯函数：根据当前 URL、文案与可见控件归类页面状态（确定性可单测）。"""
    parsed = urlparse(str(url or ""))
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").lower()
    combined = f"{title}\n{body_text}".lower()

    # 1. Cloudflare / 人机安全验证页识别（状态优先级最高，但上层只做观察/等待/按需点击确认，绝不立即终止）
    if has_cloudflare_frame or any(h in combined for h in _CLOUDFLARE_HINTS):
        return "cloudflare"

    # 2. 账号停用/封禁
    if any(h in combined for h in _ACCOUNT_UNAVAILABLE_HINTS):
        return "account_unavailable"

    # 2.5 白屏/SPA 渲染中：严禁在 DOM 尚未渲染出任何内容或控件时做终态判定
    if not body_text.strip() and not (
        has_password_input
        or has_code_input
        or has_email_input
        or has_login_button
        or has_login_modal
        or has_verify_email_modal
        or has_edit_email_modal
    ):
        return "auth_redirecting"

    # 2.8 第三方快捷登录跳转（2026-12-31 生产实证：Google/Apple/Microsoft SSO 账号提交邮箱后直接跳离 auth.openai.com）
    if host in ("accounts.google.com", "appleid.apple.com", "login.microsoftonline.com", "login.live.com"):
        return "auth_third_party_sso"

    # 3. 认证域 auth.openai.com
    if host.endswith("auth.openai.com"):
        # 防误建空号：如果用户输错了原邮箱，OpenAI“登录或注册”会跳去创建新号页，必须第一时间拦截
        if "/create-account" in path or any(h in combined for h in _CREATE_ACCOUNT_HINTS):
            return "auth_create_account"

        is_2fa_path = any(seg in path for seg in ("/mfa", "/totp", "/authenticator", "/two-factor"))
        # 跳转至 /mfa-challenge 时旧密码 DOM 可能残留 1~2 秒；URL 已是 2FA 路径时优先按 2FA 归类，
        # 避免把已跳走的 MFA 页误当密码页（仅靠冷却兜底不够源头化）。
        if "/log-in/password" in path or (has_password_input and not is_2fa_path):
            return "auth_password"
        is_email_path = "/email-verification" in path
        has_email_hints = any(h in combined for h in _AUTH_EMAIL_CODE_HINTS)
        has_2fa_hints = any(h in combined for h in _AUTH_2FA_HINTS)

        # 只要不是 /email-verification 且明确出现身份验证器/2FA 文案，优先归类为 auth_2fa（避免被通用标题“请先验证是你本人”误杀）
        if is_2fa_path or (has_2fa_hints and not is_email_path and not has_email_hints):
            return "auth_2fa"

        if (is_email_path and (has_code_input or has_email_hints)) or (has_email_hints and has_code_input):
            return "auth_email_code_with_password_link" if has_password_link else "auth_email_code_locked"

        if has_email_input:
            return "auth_email_entry"

        if has_code_input:
            return "auth_2fa"

        return "auth_unknown"

    # 4. ChatGPT 主域
    if host.endswith("chatgpt.com"):
        if path.startswith("/auth") or path.startswith("/api/auth"):
            return "auth_redirecting"
        if has_verify_email_modal:
            return "verify_email_modal"
        if has_edit_email_modal:
            return "edit_email_modal"
        if has_login_modal or has_login_button:
            return "chatgpt_logged_out"
        if not body_text.strip():
            return "auth_redirecting"
        if "/settings/account" in path:
            return "chatgpt_settings_account"
        return "chatgpt_logged_in"

    return "unknown"


def _detect_desktop_chrome_ua() -> Optional[str]:
    """探测本机已安装 Chrome 主版本号，用于无头模式保持一致桌面 UA。"""
    major = ""
    if os.name == "nt":
        candidates = [
            os.path.join(os.environ.get("PROGRAMFILES", ""), "Google", "Chrome", "Application"),
            os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Google", "Chrome", "Application"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application"),
        ]
        for app_dir in candidates:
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


def _build_launch_options(profile_dir: str, proxy: str, *, headless: bool) -> dict[str, Any]:
    args = [
        "--disable-restore-session-state",
        "--no-default-browser-check",
        "--mute-audio",
        "--lang=zh-CN",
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
            # 不能用 `--user-agent` 命令行开关：Chromium 检测到该开关会清空高熵 Client Hints
            # （2026-12-31 实测 fullVersionList=[]、platformVersion=''），反而触发 Cloudflare 风控；
            # 改用 Playwright 原生 `user_agent` 参数可保留完整 Client Hints 且不暴露 HeadlessChrome。
            kwargs_user_agent = desktop_ua
        else:
            kwargs_user_agent = None
    else:
        kwargs_user_agent = None

    kwargs: dict[str, Any] = {
        "user_data_dir": profile_dir,
        "channel": "chrome",
        "headless": False,
        "no_viewport": True,
        "args": args,
    }
    if kwargs_user_agent:
        kwargs["user_agent"] = kwargs_user_agent
    clean_proxy = str(proxy or "").strip()
    if clean_proxy:
        kwargs["proxy"] = {"server": clean_proxy, "bypass": "127.0.0.1,localhost,::1"}
    return kwargs


def _human_pause(min_ms: int = 250, max_ms: int = 650) -> None:
    ms = random.randint(min_ms, max_ms) if max_ms > min_ms else max(0, min_ms)
    if ms > 0:
        time.sleep(ms / 1000.0)


def _save_debug_screenshot(page: Any, screenshot_dir: str, tag: str, *, max_files: int) -> str:
    if not screenshot_dir or max_files <= 0:
        return ""
    try:
        out_dir = Path(screenshot_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_tag = re.sub(r"[^a-zA-Z0-9_-]+", "_", tag)[:40] or "state"
        path = out_dir / f"{ts}_{safe_tag}.png"
        page.screenshot(path=str(path), full_page=False)
        _prune_old_screenshots(out_dir, max_files=max_files)
        return str(path)
    except Exception:
        return ""


def _capture_evidence(
    page: Any,
    on_evidence: Optional[EvidenceCallback],
    stage: str,
    label: str,
) -> None:
    """捕获关键业务节点的现场 PNG 留证（只增不扰动主流程，异常静默记录不阻断换绑）。"""
    if on_evidence is None or page is None:
        return
    try:
        if hasattr(page, "is_closed") and page.is_closed():
            return
        img_bytes = page.screenshot(full_page=False)
        if img_bytes:
            on_evidence(stage, label, img_bytes)
    except Exception as exc:
        logger.info("[留证] 节点截图跳过(%s): %s", stage, type(exc).__name__)


def _prune_old_screenshots(out_dir: Path, *, max_files: int) -> None:
    try:
        files = sorted(out_dir.glob("*.png"), key=lambda p: p.stat().st_mtime, reverse=True)
        for stale in files[max_files:]:
            stale.unlink(missing_ok=True)
    except Exception:
        pass


def _first_visible(page: Any, selectors: tuple[str, ...], *, timeout_ms: int = 300) -> Any:
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.is_visible(timeout=timeout_ms):
                return loc
        except Exception:
            continue
    return None


def _has_visible(page: Any, selectors: tuple[str, ...], *, timeout_ms: int = 250) -> bool:
    return _first_visible(page, selectors, timeout_ms=timeout_ms) is not None


def _safe_body_text(page: Any) -> str:
    try:
        text = page.locator("body").inner_text(timeout=2000)
        return str(text or "")
    except Exception:
        return ""


def _safe_title(page: Any) -> str:
    # 注意：`page.title()` 底层走无超时的 channel.send，渲染进程卡顿时会永久挂住状态机循环；
    # 改读 `<title>` 元素的 text_content（不能用 inner_text，head 元素不可见时 inner_text 恒为空）并显式限定 1s 超时。
    try:
        return str(page.locator("title").first.text_content(timeout=1000) or "").strip()
    except Exception:
        return ""


def _has_cloudflare_frame(page: Any) -> bool:
    # 只把可见的挑战 frame 视为整页 CF；普通登录表单里嵌入的隐藏/不可见 Turnstile iframe 不能盖过可用表单。
    try:
        main_frame = getattr(page, "main_frame", None)
        for frame in page.frames:
            f_url = str(getattr(frame, "url", "") or "").lower()
            if "challenges.cloudflare.com" not in f_url and "/cdn-cgi/challenge-platform" not in f_url:
                continue
            if main_frame is not None and frame == main_frame:
                return True
            try:
                el = frame.frame_element()
                if el.is_visible():
                    return True
            except Exception:
                continue
    except Exception:
        pass
    return False


def _inspect_dialog_text(page: Any) -> str:
    try:
        dlg = page.locator('[role="dialog"]').last
        if dlg.is_visible(timeout=250):
            return str(dlg.inner_text(timeout=1000) or "")
    except Exception:
        pass
    return ""


def _inspect_page_state(page: Any) -> tuple[str, str]:
    """读取当前页面 DOM 摘要并返回 `(state, body_text)`。

    读取前后核对 `page.url`：若读取期间发生跨文档跳转（旧 URL + 新正文拼接成撕裂状态），立即重读，
    避免把 `chatgpt.com` 首页正文配上 `/mfa-challenge` URL 误判为 `auth_2fa`。
    """
    url = str(getattr(page, "url", "") or "")
    title = ""
    body_text = ""
    dialog_text = ""
    for attempt in range(3):
        url_before = str(getattr(page, "url", "") or "")
        title = _safe_title(page)
        body_text = _safe_body_text(page)
        dialog_text = _inspect_dialog_text(page).lower()
        url_after = str(getattr(page, "url", "") or "")
        if url_before == url_after or attempt == 2:
            url = url_after
            break

    has_verify_modal = bool(dialog_text) and any(h in dialog_text for h in _VERIFY_EMAIL_MODAL_HINTS)
    has_edit_modal = (
        bool(dialog_text)
        and not has_verify_modal
        and any(h in dialog_text for h in _EDIT_EMAIL_MODAL_HINTS)
    )
    has_login_modal = bool(dialog_text) and any(h in dialog_text for h in _LOGIN_MODAL_HINTS)

    state = classify_page_state(
        url=url,
        title=title,
        body_text=body_text,
        has_cloudflare_frame=_has_cloudflare_frame(page),
        has_password_input=_has_visible(page, ('input[type="password"]',)),
        has_password_link=_has_visible(
            page,
            (
                'a:has-text("使用密码继续")',
                'button:has-text("使用密码继续")',
                'a:has-text("Continue with password")',
                'button:has-text("Continue with password")',
                'a[href*="/log-in/password"]',
            ),
        ),
        has_email_input=_has_visible(
            page,
            (
                'input[type="email"]',
                'input[name="email"]',
                'input[name="username"]',
                'input[autocomplete="username"]',
                'input[placeholder*="电子邮箱"]',
                'input[placeholder*="电子邮件"]',
                'input[placeholder*="Email"]',
            ),
        ),
        has_code_input=_has_visible(
            page,
            (
                'input[name="code"]',
                'input[autocomplete="one-time-code"]',
                'input[inputmode="numeric"]',
                'input[placeholder*="验证码"]',
                'input[placeholder*="Code"]',
            ),
        ),
        has_login_button=_has_visible(page, _LOGIN_BUTTON_SELECTORS),
        has_login_modal=has_login_modal,
        has_verify_email_modal=has_verify_modal,
        has_edit_email_modal=has_edit_modal,
    )
    return state, body_text


def _fill_and_submit(loc: Any, value: str, submit_loc: Any) -> None:
    # click 显式 `no_wait_after=True` + 有界超时：慢节点下提交表单后导航可能耗时 20~40s，
    # 若让 click 同步死等导航（默认 30s）超时抛异常，会把“其实已经提交成功、正在跳转”误判成浏览器崩溃终止任务。
    loc.click(timeout=10000)
    _human_pause(120, 260)
    loc.fill(value, timeout=10000)
    _human_pause(200, 420)
    if submit_loc is not None:
        submit_loc.click(timeout=8000, no_wait_after=True)
    else:
        loc.press("Enter", timeout=8000)


_OAUTH_BUTTON_HINTS = ("google", "apple", "microsoft", "电话", "phone", "扫码", "qr", "一次性", "one-time")


def _find_primary_submit(container: Any) -> Any:
    """精确匹配表单主提交按钮，严禁误点“使用 Google/Apple 账户继续”等第三方按钮。"""
    # 1. 优先精确文本匹配（完全等于“继续 / Continue / 验证 / Verify”）
    exact_selectors = (
        'button:text-is("继续")',
        'button:text-is("Continue")',
        'button:text-is("验证")',
        'button:text-is("Verify")',
    )
    exact_hit = _first_visible(container, exact_selectors, timeout_ms=350)
    if exact_hit is not None:
        return exact_hit

    # 2. 次选 type="submit"，但显式排除第三方 OAuth 与备用按钮
    try:
        submits = container.locator('button[type="submit"]')
        count = submits.count()
        for idx in range(count):
            btn = submits.nth(idx)
            if not btn.is_visible(timeout=200):
                continue
            txt = str(btn.inner_text(timeout=500) or "").strip().lower()
            if any(h in txt for h in _OAUTH_BUTTON_HINTS):
                continue
            return btn
    except Exception:
        pass
    return None


_DANGEROUS_BUTTON_HINTS = ("删除", "delete", "remove", "注销", "关闭账户", "取消套餐")


def _click_edit_email_button(page: Any, *, wait_sec: float = 8.0) -> bool:
    """在 /settings/account 页面严格精确等待并点击“更改电子邮箱”按钮（严禁模糊兜底误触删除账户）。"""
    exact_selectors = (
        'button[aria-label*="更改电子邮箱"]',
        'button[aria-label*="Change email"]',
        'button[aria-label*="Edit email"]',
        'button:text-is("更改电子邮箱")',
        'button:text-is("Change email")',
    )
    deadline = time.monotonic() + max(1.0, float(wait_sec))
    while time.monotonic() < deadline:
        btn = _first_visible(page, exact_selectors, timeout_ms=400)
        if btn is not None:
            try:
                if btn.is_disabled():
                    return False
                aria = str(btn.get_attribute("aria-label") or "").lower()
                txt = str(btn.inner_text(timeout=300) or "").lower()
                combined = f"{aria} {txt}"
                if any(bad in combined for bad in _DANGEROUS_BUTTON_HINTS):
                    return False
                btn.click()
                return True
            except Exception:
                return False
        _human_pause(300, 500)
    return False


_LOGGED_IN_STATES = ("chatgpt_logged_in", "chatgpt_settings_account", "verify_email_modal", "edit_email_modal")

# 人机验证页允许点击的明确确认按钮文案（白名单精确匹配，绝不点第三方登录、取消或风控页无关链接）
_CONFIRM_BUTTON_TEXTS = frozenset(
    {
        "确认",
        "确定",
        "继续",
        "验证",
        "下一步",
        "confirm",
        "continue",
        "verify",
        "verify you are human",
        "confirm you are human",
        "i am human",
        "next",
        "proceed",
    }
)


def _normalize_button_text(raw: str) -> str:
    return re.sub(r"\s+", " ", str(raw or "")).strip().lower()


def _is_safe_confirm_text(text: str) -> bool:
    norm = _normalize_button_text(text)
    if not norm or len(norm) > 32:
        return False
    if any(bad in norm for bad in _DANGEROUS_BUTTON_HINTS) or any(bad in norm for bad in _OAUTH_BUTTON_HINTS):
        return False
    return norm in _CONFIRM_BUTTON_TEXTS or norm.startswith("verify you are human")


def decide_human_verification_action(
    *,
    cf_elapsed_sec: float,
    since_last_click_sec: float,
    clicks_done: int,
    confirm_button_texts: tuple[str, ...] | list[str] = (),
    has_turnstile_checkbox: bool = False,
    turnstile_token_len: int = 0,
    is_verifying_spinner: bool = False,
) -> str:
    """纯函数：决定人机验证当前观察拍应采取 `wait`、`click_confirm` 还是 `click_turnstile`。

    核心不变量（2026-12-31 ChatGPT 真实 CF 人机验证现场实证）：
    1. 点击后出现“正在验证您是否是真人”转圈（`is_verifying_spinner=True`）或 token 已生成时，只等不点；
    2. 非交互式自动校验前 `HUMAN_VERIFY_FIRST_CLICK_DELAY_SEC` 秒纯观察自动放行，不主动干预；
    3. 出现明确确认按钮或“请验证您是真人”勾选框（实测纯等 40 秒不会自动通过）才点击；
    4. 单段连续验证最多点击 `HUMAN_VERIFY_MAX_CLICKS_PER_EPISODE` 次，之后持续观察等待，不自行终止任务。
    """
    # 实测 2026-12-31：点击“请验证您是真人”勾选框后，主页面会出现“正在验证您是否是真人。这可能需要几秒钟时间。”
    # 此时 Turnstile 正在后台核验（可持续 20-30 秒），任何重复点击都会打断或干扰核验，必须严格纯等待跳转。
    if is_verifying_spinner:
        return "wait"
    if int(turnstile_token_len or 0) > 0:
        return "wait"
    if int(clicks_done) >= HUMAN_VERIFY_MAX_CLICKS_PER_EPISODE:
        return "wait"
    if float(cf_elapsed_sec) < HUMAN_VERIFY_FIRST_CLICK_DELAY_SEC:
        return "wait"
    if int(clicks_done) > 0 and float(since_last_click_sec) < HUMAN_VERIFY_CLICK_INTERVAL_SEC:
        return "wait"
    if any(_is_safe_confirm_text(t) for t in (confirm_button_texts or ())):
        return "click_confirm"
    if has_turnstile_checkbox:
        return "click_turnstile"
    return "wait"


def _turnstile_token_len(page: Any) -> int:
    try:
        loc = page.locator('[name="cf-turnstile-response"]').first
        if loc.count() <= 0:
            return 0
        val = loc.input_value(timeout=600)
        return len(str(val or ""))
    except Exception:
        return 0


def _inspect_human_verification_controls(page: Any) -> dict[str, Any]:
    """只读采集当前 CF 页上的安全确认控件（不修改页面状态）。

    注意：只查主页面白名单确认按钮与 challenges.cloudflare.com 域下的勾选框/Turnstile 框体，
    绝不把普通表单按钮或危险按钮当作人机验证按钮点击。
    """
    button_pairs: list[tuple[str, Any]] = []
    checkboxes: list[Any] = []
    widget_click_points: list[tuple[float, float]] = []
    body_lower = _safe_body_text(page).lower()
    is_verifying_spinner = any(
        hint in body_lower
        for hint in (
            "正在验证您是否是真人",
            "正在验证是否为真人",
            "正在验证你是真人",
            "verifying you are human",
            "verifying that you are human",
            "verifying your humanity",
        )
    )
    token_len = _turnstile_token_len(page)
    has_token_input = False
    try:
        has_token_input = page.locator('[name="cf-turnstile-response"]').count() > 0
    except Exception:
        has_token_input = False

    containers: list[Any] = [page]
    challenge_frames: list[Any] = []
    try:
        for f in page.frames:
            fu = str(getattr(f, "url", "") or "").lower()
            if "challenges.cloudflare.com" in fu or "/cdn-cgi/challenge-platform" in fu:
                if f != page.main_frame:
                    challenge_frames.append(f)
                    containers.append(f)
    except Exception:
        pass

    for container in containers:
        try:
            btns = container.locator('button, input[type="submit"]')
            n = min(btns.count(), 30)
            for i in range(n):
                b = btns.nth(i)
                try:
                    if not b.is_visible(timeout=150) or not b.is_enabled(timeout=150):
                        continue
                    is_submit_input = (b.get_attribute("type") or "").lower() == "submit"
                    raw_txt = b.get_attribute("value") or "" if is_submit_input else (b.inner_text(timeout=200) or "")
                    if _is_safe_confirm_text(raw_txt):
                        btn_text = _normalize_button_text(raw_txt)
                        button_pairs.append((btn_text, b))
                except Exception:
                    continue
        except Exception:
            continue

    # 按文本去重（避免同页多个同文案按钮导致重复尝试不可见副本；执行时按顺序取第一个可点的）
    dedup_buttons: list[tuple[str, Any]] = []
    seen_texts: set[str] = set()
    for txt, loc in button_pairs:
        if txt not in seen_texts:
            seen_texts.add(txt)
            dedup_buttons.append((txt, loc))

    for f in challenge_frames:
        try:
            cb = f.locator('input[type="checkbox"]')
            for i in range(min(cb.count(), 4)):
                item = cb.nth(i)
                try:
                    if item.is_visible(timeout=120):
                        checkboxes.append(item)
                except Exception:
                    continue
        except Exception:
            pass
        # 少数 Turnstile 勾选框在 closed shadow DOM 中 CSS 查不到。仅在 iframe 明确显示“请验证您是真人”提示
        # 且当前不在“正在验证您是否是真人”转圈阶段时，才允许组件左侧勾选区坐标兜底（去掉该限制会在点击后的
        # 转圈核验阶段反复误点同一位置，2026-12-31 真实 CF 现场已证实转圈期可长达 20-30 秒）。
        if not checkboxes and not is_verifying_spinner and (token_len == 0 and has_token_input):
            try:
                fu = str(getattr(f, "url", "") or "").lower()
                f_text = (f.locator("body").inner_text(timeout=300) or "").lower()
                has_prompt = any(
                    k in f_text
                    for k in ("请验证", "确认您是真人", "verify you are human", "confirm you are human")
                )
                bb = f.frame_element().bounding_box()
                if has_prompt and bb and 150 <= bb["width"] <= 700 and 40 <= bb["height"] <= 200 and ("turnstile" in fu or "challenges.cloudflare.com" in fu or has_token_input):
                    cx = bb["x"] + min(30.0, bb["width"] * 0.12)
                    cy = bb["y"] + bb["height"] / 2.0
                    widget_click_points.append((float(cx), float(cy)))
            except Exception:
                continue

    return {
        "buttons": dedup_buttons,
        "button_texts": tuple(t for t, _ in dedup_buttons),
        "checkboxes": checkboxes,
        "widget_click_points": widget_click_points,
        "has_turnstile": bool(checkboxes) or bool(widget_click_points),
        "token_len": token_len,
        "is_verifying_spinner": is_verifying_spinner,
    }


def _execute_human_verification_action(page: Any, controls: dict[str, Any], action: str) -> str:
    """执行一次已决策的人机验证点击动作；返回非空中文描述表示已发出点击，空串表示未点到。"""
    if action == "click_confirm":
        for txt, loc in controls.get("buttons") or []:
            try:
                if not loc.is_visible(timeout=200):
                    continue
                loc.click(timeout=4000, no_wait_after=True)
                return f"已点击确认按钮（{txt}）"
            except Exception as exc:
                logger.info("[人机验证] 点击确认按钮暂态失败(%s)，转入下一轮观察", type(exc).__name__)
        return ""

    if action == "click_turnstile":
        for cb in controls.get("checkboxes") or []:
            try:
                if not cb.is_visible(timeout=200):
                    continue
                cb.click(timeout=3000)
                return "已点击人机验证勾选框"
            except Exception as exc:
                logger.info("[人机验证] 点击勾选框暂态失败(%s)，尝试组件区域", type(exc).__name__)
        for pt in controls.get("widget_click_points") or []:
            try:
                page.mouse.click(pt[0], pt[1])
                return "已点击 Turnstile 人机验证区域"
            except Exception as exc:
                logger.info("[人机验证] 点击 Turnstile 区域暂态失败(%s)", type(exc).__name__)
    return ""


def _tick_human_verification(page: Any, tracker: dict[str, float]) -> str:
    """人机验证单次观察拍（供 `_run_auth_round` 与非登录等待循环共用，保证单一真源）。

    返回非空字符串表示需要向前台播报的进度消息；空串表示本轮只观察、无需重复播报。
    """
    now = time.monotonic()
    if "since" not in tracker:
        tracker["since"] = now
        tracker["last_click"] = 0.0
        tracker["clicks"] = 0.0
        tracker["last_report"] = 0.0

    controls = _inspect_human_verification_controls(page)
    since_last = (now - tracker["last_click"]) if tracker["last_click"] > 0 else 1e9
    action = decide_human_verification_action(
        cf_elapsed_sec=now - tracker["since"],
        since_last_click_sec=since_last,
        clicks_done=int(tracker["clicks"]),
        confirm_button_texts=tuple(controls["button_texts"]),
        has_turnstile_checkbox=bool(controls["has_turnstile"]),
        turnstile_token_len=int(controls["token_len"]),
        is_verifying_spinner=bool(controls.get("is_verifying_spinner")),
    )

    if action != "wait":
        # 无论点击是否命中都先消耗冷却与次数预算：防止对失效 iframe 每秒狂点造成二次风控
        tracker["last_click"] = now
        tracker["clicks"] = float(tracker.get("clicks", 0.0)) + 1.0
        clicked_msg = _execute_human_verification_action(page, controls, action)
        if clicked_msg:
            tracker["last_report"] = now
            logger.info("[人机验证] %s", clicked_msg)
            return f"人机安全验证要求确认，{clicked_msg}，正在继续观察页面跳转…"

    if now - tracker.get("last_report", 0.0) >= 10.0:
        tracker["last_report"] = now
        waited = max(0, int(now - tracker["since"]))
        if controls.get("is_verifying_spinner") or int(controls.get("token_len") or 0) > 0:
            return f"人机验证正在核验中，持续观察等待页面自动跳转（已观察 {waited} 秒）…"
        return f"遇到人机安全验证，正在持续观察页面等待自动放行（已观察 {waited} 秒，如有勾选框或确认按钮将自动点击）…"
    return ""


def _wait_for_human_verification(
    page: Any,
    *,
    stage_label: str,
    deadline: float,
    on_progress: ProgressCallback,
    is_cancelled: CancelCheckCallback,
    screenshot_dir: str,
    max_screenshots: int,
    started_at: float,
    reauth_triggered: bool,
    cloudflare_timeout_sec: float = DEFAULT_CLOUDFLARE_TIMEOUT_SEC,
    run_stats: Optional[dict[str, Any]] = None,
) -> Optional[RebindResult]:
    """非登录循环（进入设置页/发码等待期）遇到 Cloudflare 时的统一观察等待入口。

    页面离开 CF 返回 None；用户取消或超过单段人机验证上限/总任务时限仍停留在 CF 时返回终态 RebindResult。
    """
    if run_stats is not None:
        run_stats["cloudflare_hit"] = True
    _save_debug_screenshot(page, screenshot_dir, f"{stage_label}_human_verify", max_files=max_screenshots)
    tracker: dict[str, float] = {}
    cf_deadline = min(deadline, time.monotonic() + max(15.0, float(cloudflare_timeout_sec)))
    on_progress(stage_label, "遇到 Cloudflare 人机安全验证，正在持续观察等待自动通过（如要求确认将自动点击）…")
    while time.monotonic() < cf_deadline:
        if is_cancelled():
            return RebindResult(
                success=False,
                stage=stage_label,
                message="任务已取消（卡密未消耗）。",
                error_code=ERR_CANCELLED,
                cloudflare_hit=True,
                reauth_triggered=reauth_triggered,
                duration_sec=time.monotonic() - started_at,
            )
        try:
            state, _ = _inspect_page_state(page)
        except Exception:
            _human_pause(1000, 1500)
            continue
        if state != "cloudflare":
            return None
        msg = _tick_human_verification(page, tracker)
        if msg:
            on_progress(stage_label, msg)
        _human_pause(1200, 1800)

    # 边界复核：止损时限刚到时页面可能恰好已放行，再确认一次不误杀
    state, _ = _inspect_page_state(page)
    if state != "cloudflare":
        return None
    shot = _save_debug_screenshot(page, screenshot_dir, f"{stage_label}_human_verify_timeout", max_files=max_screenshots)
    return RebindResult(
        success=False,
        stage=stage_label,
        message="人机安全验证超过观察上限仍未放行（卡密未消耗、不计失败次数），请稍后重试或更换代理出口。",
        error_code=ERR_CLOUDFLARE_BLOCKED,
        cloudflare_hit=True,
        reauth_triggered=reauth_triggered,
        screenshot_path=shot,
        duration_sec=time.monotonic() - started_at,
    )


def _fetch_session_info(context: Any) -> tuple[int, str, str]:
    """读取 `/api/auth/session`，返回 `(http_status, email_lower, account_id)`。"""
    try:
        resp = context.request.get(
            "https://chatgpt.com/api/auth/session",
            timeout=10000,
            fail_on_status_code=False,
        )
        status = int(resp.status)
        if status != 200:
            return status, "", ""
        data = resp.json()
        email = str(((data or {}).get("user") or {}).get("email") or "").strip().lower()
        acc_id = str(((data or {}).get("account") or {}).get("id") or "").strip()
        return status, email, acc_id
    except Exception as exc:
        logger.info("[会话核对] 读取 /api/auth/session 暂态失败(%s)", type(exc).__name__)
        return 0, "", ""


def _fetch_session_email(context: Any) -> tuple[int, str]:
    """通过浏览器上下文携带 Cookie 的 HTTP 通道读取 `/api/auth/session`，返回 `(http_status, email_lower)`。

    不用 `page.evaluate(fetch)`：不依赖渲染进程主线程，且自带 10s 超时，避免导航中 JS 执行环境销毁导致卡死。
    """
    status, email, _acc_id = _fetch_session_info(context)
    return status, email


def _is_2fa_submitting(page: Any) -> bool:
    """判断 2FA 提交按钮或输入框是否仍处于提交转圈/禁用态，避免在途校验期误读旧报错。"""
    try:
        submit_btn = _find_primary_submit(page)
        if submit_btn is not None and submit_btn.is_disabled():
            return True
    except Exception:
        pass
    try:
        code_input = _first_visible(
            page,
            ('input[name="code"]', 'input[autocomplete="one-time-code"]', 'input[inputmode="numeric"]'),
            timeout_ms=150,
        )
        if code_input is not None and code_input.is_disabled():
            return True
    except Exception:
        pass
    return False


def _run_auth_round(
    page: Any,
    payload: RebindPayload,
    *,
    totp_state: dict[str, str],
    deadline: float,
    round_label: str,
    totp_timeout_sec: float,
    on_progress: ProgressCallback,
    wait_totp: Optional[WaitTotpCallback],
    is_cancelled: CancelCheckCallback,
    screenshot_dir: str,
    max_screenshots: int,
    started_at: float,
    reauth_triggered: bool,
    run_stats: Optional[dict[str, Any]] = None,
    cloudflare_timeout_sec: float = DEFAULT_CLOUDFLARE_TIMEOUT_SEC,
    require_auth_visit: bool = False,
) -> Optional[RebindResult]:
    """完成一轮 auth.openai.com 身份认证（用于首次登录及换绑 401 重鉴权）。

    成功回到 chatgpt.com 已登录态时返回 None；遇到明确账号级硬错误返回终态 RebindResult。
    - `require_auth_visit=True`（401 二次重验）：必须先观察到页面离开设置页进入 `auth_*` / `cloudflare`，
      之后再回到已登录态才算重验完成，彻底杜绝“弹窗还没来得及跳走就提前宣布重验完成”。
    - Cloudflare 人机验证按 `cloudflare_timeout_sec` 单段止损，避免死锁风控页拖垮并发槽位。
    """
    stats = run_stats if run_stats is not None else {}
    stats.setdefault("cloudflare_hit", False)
    effective_deadline = max(float(deadline), float(stats.get("deadline") or 0.0))
    stats["deadline"] = effective_deadline
    cf_tracker: dict[str, float] = {}
    in_cf_episode = False
    cf_episode_started_at: Optional[float] = None
    saw_auth_or_cf = False
    reauth_leave_wait_since: Optional[float] = None

    # 用“上次动作时间戳 + 冷却”替代一次性布尔开关：CF/慢跳转把页面退回原表单时可自动恢复输入，又不会高频重发
    last_login_btn_click_at = 0.0
    last_home_email_at = 0.0
    last_auth_email_at = 0.0
    last_pwd_link_click_at = 0.0
    pwd_link_clicks = 0
    last_password_submit_at = 0.0
    last_totp_submit_at = 0.0
    totp_submitted = 0
    totp_interactive_retries = 0
    last_totp_code = ""
    stagnant_since: Optional[float] = None
    email_locked_since: Optional[float] = None
    last_email_lock_hb_at = 0.0
    last_logged_state = ""

    while time.monotonic() < effective_deadline:
        if is_cancelled():
            return RebindResult(
                success=False,
                stage=round_label,
                message="任务已取消",
                error_code=ERR_CANCELLED,
                cloudflare_hit=bool(stats.get("cloudflare_hit")),
                reauth_triggered=reauth_triggered,
                duration_sec=time.monotonic() - started_at,
            )

        try:
            if page.is_closed():
                return RebindResult(
                    success=False,
                    stage=round_label,
                    message="浏览器页面已被关闭（卡密未消耗）。",
                    error_code=ERR_BROWSER_ERROR,
                    cloudflare_hit=bool(stats.get("cloudflare_hit")),
                    reauth_triggered=reauth_triggered,
                    duration_sec=time.monotonic() - started_at,
                )
            state, body_text = _inspect_page_state(page)
        except Exception as exc:
            logger.warning("[%s] 读取页面状态暂态异常(%s)，继续观察", round_label, type(exc).__name__)
            _human_pause(1000, 1500)
            continue

        now = time.monotonic()
        low_body = body_text.lower()
        if state.startswith("auth_") or state == "cloudflare":
            saw_auth_or_cf = True
            reauth_leave_wait_since = None

        if state != last_logged_state:
            logger.info("[%s] 当前页面状态=%s url=%s", round_label, state, getattr(page, "url", ""))
            if in_cf_episode and state != "cloudflare":
                on_progress(round_label, "安全验证页面已跳转，继续自动登录…")
            last_logged_state = state
            if state == "auth_redirecting" and (last_home_email_at > 0 or last_auth_email_at > 0 or last_password_submit_at > 0):
                on_progress(round_label, "正在跳转 OpenAI 安全认证页（视节点速度可能需要 10~60 秒，请耐心等待）…")
            is_stagnant_state = state in ("auth_unknown", "unknown")
            stagnant_since = now if is_stagnant_state else None

        if state != "auth_email_code_locked":
            email_locked_since = None

        if state == "cloudflare":
            # 遇到人机验证：清掉普通停滞计时，持续观察/按需点击确认，但受单段止损上限约束防止拖垮并发槽位
            stats["cloudflare_hit"] = True
            stagnant_since = None
            email_locked_since = None
            if not in_cf_episode:
                in_cf_episode = True
                cf_episode_started_at = now
                _save_debug_screenshot(page, screenshot_dir, f"{round_label}_human_verify_enter", max_files=max_screenshots)
                logger.info("[%s] 遇到人机安全验证，进入持续观察模式（单段上限 %.0fs）", round_label, cloudflare_timeout_sec)
            if cf_episode_started_at is not None and (now - cf_episode_started_at) >= max(15.0, float(cloudflare_timeout_sec)):
                try:
                    recheck_cf, _ = _inspect_page_state(page)
                except Exception:
                    recheck_cf = "cloudflare"
                if recheck_cf != "cloudflare":
                    continue
                shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_cf_timeout", max_files=max_screenshots)
                return RebindResult(
                    success=False,
                    stage=round_label,
                    message="人机安全验证超过观察上限仍未放行（卡密未消耗、不计失败次数），请稍后重试或更换代理出口。",
                    error_code=ERR_CLOUDFLARE_BLOCKED,
                    cloudflare_hit=True,
                    reauth_triggered=reauth_triggered,
                    screenshot_path=shot,
                    duration_sec=time.monotonic() - started_at,
                )
            cf_msg = _tick_human_verification(page, cf_tracker)
            if cf_msg:
                on_progress(round_label, cf_msg)
            _human_pause(1400, 2000)
            continue

        # 已离开 CF 页面
        in_cf_episode = False
        cf_episode_started_at = None
        cf_tracker.clear()

        # 普通未预期状态停滞检测：若页面仍有可见 Cloudflare 组件则不算死停滞，继续交给人机验证策略观察
        if stagnant_since is not None and (now - stagnant_since) > AUTH_STAGNANT_TIMEOUT_SEC:
            if _has_cloudflare_frame(page):
                stagnant_since = now
            else:
                shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_stagnant_{state}", max_files=max_screenshots)
                return RebindResult(
                    success=False,
                    stage=round_label,
                    message=f"页面长时间停留在未预期状态（{state}），已保存现场截图停止等待（卡密未消耗）。",
                    error_code=ERR_TASK_TIMEOUT,
                    cloudflare_hit=bool(stats.get("cloudflare_hit")),
                    reauth_triggered=reauth_triggered,
                    screenshot_path=shot,
                    duration_sec=time.monotonic() - started_at,
                )

        if state == "chatgpt_logged_out":
            # 统一在状态机内处理首页点击“登录”与弹窗提交邮箱；全部按冷却重试并容忍跳转中的 detach/超时异常
            email_input = _first_visible(
                page,
                (
                    '[role="dialog"] input[type="email"]',
                    '[role="dialog"] input[name="email"]',
                    '[role="dialog"] input[placeholder*="电子邮箱"]',
                    '[role="dialog"] input[placeholder*="电子邮件"]',
                    '[role="dialog"] input[placeholder*="Email"]',
                    'input[type="email"]',
                ),
                timeout_ms=350,
            )
            if email_input is not None:
                if now - last_home_email_at >= AUTH_EMAIL_RETRY_COOLDOWN_SEC:
                    on_progress(round_label, "正在提交原账号邮箱…")
                    last_home_email_at = now
                    try:
                        dlg = page.locator('[role="dialog"]').last
                        submit_btn = _find_primary_submit(dlg) if dlg.is_visible(timeout=200) else _find_primary_submit(page)
                        _fill_and_submit(email_input, payload.old_email, submit_btn)
                    except Exception as exc:
                        logger.info("[%s] 首页邮箱提交暂态异常(%s)，冷却后重试并继续观察", round_label, type(exc).__name__)
                    _human_pause(1200, 1800)
                    continue
                _human_pause(800, 1200)
                continue
            if now - last_login_btn_click_at >= AUTH_EMAIL_RETRY_COOLDOWN_SEC:
                login_btn = _first_visible(page, _LOGIN_BUTTON_SELECTORS, timeout_ms=600)
                if login_btn is not None:
                    last_login_btn_click_at = now
                    try:
                        login_btn.click(timeout=8000, no_wait_after=True)
                    except Exception as exc:
                        logger.info("[%s] 点击首页登录按钮暂态异常(%s)，继续观察", round_label, type(exc).__name__)
                    _human_pause(700, 1100)
                    continue
            _human_pause(600, 900)
            continue

        if state in _LOGGED_IN_STATES:
            if require_auth_visit and not saw_auth_or_cf:
                # 401 二次重验：官方跳转存在 3~5 秒延迟，尚未离开设置页前绝不能误判重验已完成
                if state == "verify_email_modal":
                    return None
                if reauth_leave_wait_since is None:
                    reauth_leave_wait_since = now
                    on_progress(round_label, "已收到官方二次验证要求，正在等待页面跳转到身份验证页…")
                if (now - reauth_leave_wait_since) < REAUTH_LEAVE_WAIT_SEC:
                    _human_pause(600, 900)
                    continue
                logger.info("[%s] 等待 %.1fs 后页面仍未离开 %s，交回上层复核弹窗状态", round_label, REAUTH_LEAVE_WAIT_SEC, state)
                return None

            # 防过渡态误判：确认短暂停顿后仍稳定停留在已登录 ChatGPT 主域
            _human_pause(900, 1200)
            try:
                recheck_state, _ = _inspect_page_state(page)
            except Exception:
                recheck_state = ""
            if recheck_state in _LOGGED_IN_STATES:
                return None
            continue

        if state == "auth_third_party_sso":
            shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_third_party_sso", max_files=max_screenshots)
            return RebindResult(
                success=False,
                stage=round_label,
                message="检测到该账号属于 Google / Apple / Microsoft 第三方快捷登录账号，OpenAI 官方暂不支持自助更换邮箱（卡密未消耗）。",
                error_code=ERR_EMAIL_EDIT_UNAVAILABLE,
                cloudflare_hit=bool(stats.get("cloudflare_hit")),
                reauth_triggered=reauth_triggered,
                screenshot_path=shot,
                duration_sec=time.monotonic() - started_at,
            )

        if state == "auth_create_account":
            shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_not_registered", max_files=max_screenshots)
            return RebindResult(
                success=False,
                stage=round_label,
                message="原账号邮箱未在 OpenAI 注册（官方跳转到了创建新账号页），请核对原账号邮箱是否填错，已自动拦截防误建空号（卡密未消耗）。",
                error_code=ERR_ACCOUNT_NOT_FOUND,
                cloudflare_hit=bool(stats.get("cloudflare_hit")),
                reauth_triggered=reauth_triggered,
                screenshot_path=shot,
                duration_sec=time.monotonic() - started_at,
            )

        if state == "account_unavailable":
            shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_unavailable", max_files=max_screenshots)
            return RebindResult(
                success=False,
                stage=round_label,
                message="原账号状态异常（已停用、封禁或不存在），无法换绑（卡密未消耗）。",
                error_code=ERR_ACCOUNT_UNAVAILABLE,
                cloudflare_hit=bool(stats.get("cloudflare_hit")),
                reauth_triggered=reauth_triggered,
                screenshot_path=shot,
                duration_sec=time.monotonic() - started_at,
            )

        if state == "auth_email_entry":
            if now - last_auth_email_at >= AUTH_EMAIL_RETRY_COOLDOWN_SEC:
                email_input = _first_visible(
                    page,
                    (
                        'input[type="email"]',
                        'input[name="email"]',
                        'input[name="username"]',
                        'input[autocomplete="username"]',
                    ),
                    timeout_ms=800,
                )
                if email_input is not None:
                    on_progress(round_label, "正在认证页提交原账号邮箱…")
                    last_auth_email_at = now
                    try:
                        _fill_and_submit(email_input, payload.old_email, _find_primary_submit(page))
                    except Exception as exc:
                        logger.info("[%s] 认证页邮箱提交暂态异常(%s)，继续观察后续跳转", round_label, type(exc).__name__)
                    _human_pause(900, 1400)
                    continue
            _human_pause(600, 900)
            continue

        if state == "auth_email_code_with_password_link":
            # CF 拦截放行后常会把 OAuth 流程重置回邮箱验证码页；这里只要“使用密码继续”入口在就允许冷却重试，
            # 绝不能因“之前输过一次密码”就直接判 OLD_EMAIL_LOCKED（旧逻辑在 CF 回跳后 100% 误判锁死）。
            if pwd_link_clicks >= MAX_PASSWORD_LINK_CLICKS:
                shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_email_loop_lock", max_files=max_screenshots)
                return RebindResult(
                    success=False,
                    stage=round_label,
                    message=f"连续 {MAX_PASSWORD_LINK_CLICKS} 次切换“使用密码继续”后页面仍回到原邮箱验证码页，当前账号或节点触发原邮风控锁死（卡密未消耗）。",
                    error_code=ERR_OLD_EMAIL_LOCKED,
                    cloudflare_hit=bool(stats.get("cloudflare_hit")),
                    reauth_triggered=reauth_triggered,
                    old_email_locked=True,
                    screenshot_path=shot,
                    duration_sec=time.monotonic() - started_at,
                )
            if now - last_pwd_link_click_at >= 12.0:
                pwd_link = _first_visible(
                    page,
                    (
                        'a:has-text("使用密码继续")',
                        'button:has-text("使用密码继续")',
                        'a:has-text("Continue with password")',
                        'button:has-text("Continue with password")',
                        'a[href*="/log-in/password"]',
                    ),
                    timeout_ms=800,
                )
                if pwd_link is not None:
                    on_progress(round_label, "官方默认弹出旧邮箱验证，正在自动切换“使用密码继续”…")
                    last_pwd_link_click_at = now
                    pwd_link_clicks += 1
                    try:
                        pwd_link.click(timeout=8000, no_wait_after=True)
                    except Exception as exc:
                        logger.info("[%s] 点击“使用密码继续”暂态异常(%s)，继续观察", round_label, type(exc).__name__)
                    _human_pause(900, 1400)
                    continue
            _human_pause(500, 800)
            continue

        if state == "auth_email_code_locked":
            # 持续观察确认（默认 20s），而不是 1.5s 就判死：避开慢渲染白屏、CF 刚放行后的路由过渡与入口延迟挂载
            if email_locked_since is None:
                email_locked_since = now
                last_email_lock_hb_at = now
                on_progress(round_label, "暂未看到“使用密码继续”入口，正在继续观察页面加载与安全验证变化…")
            if (now - email_locked_since) >= AUTH_EMAIL_LOCKED_CONFIRM_SEC:
                _human_pause(1100, 1500)
                try:
                    recheck_state, _ = _inspect_page_state(page)
                except Exception:
                    recheck_state = ""
                if recheck_state != "auth_email_code_locked":
                    continue
                shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_old_email_locked", max_files=max_screenshots)
                return RebindResult(
                    success=False,
                    stage=round_label,
                    message=f"持续观察 {int(now - email_locked_since)} 秒后官方仍强制要求输入原邮箱验证码且无密码/2FA 替代入口，当前账号或代理触发原邮风控（卡密未消耗）。",
                    error_code=ERR_OLD_EMAIL_LOCKED,
                    cloudflare_hit=bool(stats.get("cloudflare_hit")),
                    reauth_triggered=reauth_triggered,
                    old_email_locked=True,
                    screenshot_path=shot,
                    duration_sec=time.monotonic() - started_at,
                )
            if now - last_email_lock_hb_at >= 15.0:
                last_email_lock_hb_at = now
                on_progress(
                    round_label,
                    f"仍在观察原邮箱验证页是否放行密码入口（已观察 {int(now - email_locked_since)} 秒，未确认锁死前不终止）…",
                )
            _human_pause(1500, 2000)
            continue

        if state == "auth_password":
            if last_password_submit_at > 0 and any(h in low_body for h in _WRONG_PASSWORD_HINTS):
                shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_wrong_pwd", max_files=max_screenshots)
                return RebindResult(
                    success=False,
                    stage=round_label,
                    message="原账号密码不正确，请核对后重试（卡密未消耗）。",
                    error_code=ERR_WRONG_PASSWORD,
                    cloudflare_hit=bool(stats.get("cloudflare_hit")),
                    reauth_triggered=reauth_triggered,
                    screenshot_path=shot,
                    duration_sec=time.monotonic() - started_at,
                )
            if now - last_password_submit_at >= AUTH_PASSWORD_RETRY_COOLDOWN_SEC:
                pwd_input = _first_visible(page, ('input[type="password"]',), timeout_ms=1000)
                if pwd_input is not None:
                    on_progress(round_label, "正在自动填入原账号密码…")
                    last_password_submit_at = now
                    try:
                        _fill_and_submit(pwd_input, payload.password, _find_primary_submit(page))
                    except Exception as exc:
                        # 慢跳转/元素卸载导致的点击超时或 detach 不等于失败，继续观察页面真实状态
                        logger.info("[%s] 密码提交暂态异常(%s)，继续观察页面后续状态", round_label, type(exc).__name__)
                    _human_pause(1200, 1800)
                    continue
            _human_pause(600, 900)
            continue

        if state == "auth_2fa":
            has_2fa_err = any(h in low_body for h in _WRONG_2FA_HINTS)
            elapsed_since_totp = (now - last_totp_submit_at) if last_totp_submit_at > 0 else 1e9
            in_err_grace = totp_submitted >= 1 and (
                elapsed_since_totp < AUTH_2FA_ERR_GRACE_SEC or _is_2fa_submitting(page)
            )
            stale_totp_stuck = (
                totp_submitted >= 1
                and not has_2fa_err
                and elapsed_since_totp >= AUTH_2FA_RETRY_COOLDOWN_SEC
            )
            if totp_submitted >= 1 and (in_err_grace or (not has_2fa_err and not stale_totp_stuck)):
                # 刚提交完处于校验缓冲期或按钮仍在转圈：耐心等官方完成 MFA 校验，绝不把上次残留红字当新失败
                _human_pause(700, 1000)
                continue

            current_secret = str(totp_state.get("secret") or "").strip()
            need_prompt_user = False
            prompt_reason = ""

            if totp_submitted >= 1 and has_2fa_err:
                need_prompt_user = True
                prompt_reason = (
                    f"刚才计算的 2FA 验证码未通过校验（剩余 {MAX_2FA_INTERACTIVE_RETRIES - totp_interactive_retries} 次机会），"
                    "请核对并重新输入完整的 16~32 位 2FA 固定密钥（不支持 6 位临时动态码）。"
                )
            elif stale_totp_stuck and totp_submitted >= 2:
                # 自动 TOTP 连续提交 2 次后仍卡在 2FA 页，及时转用户核对密钥，防止无意义空耗超时
                need_prompt_user = True
                prompt_reason = "自动提交的 2FA 验证码多次后页面仍未跳转，请核对并重新输入正确的 16~32 位 2FA 固定密钥。"
            elif not current_secret:
                need_prompt_user = True
                prompt_reason = "该账号已开启 2FA 双重验证，请在下方补充完整的 16~32 位 2FA 固定密钥（不支持 6 位临时动态码）。"

            if need_prompt_user:
                if wait_totp is None or totp_interactive_retries >= MAX_2FA_INTERACTIVE_RETRIES:
                    shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_wrong_2fa", max_files=max_screenshots)
                    msg = (
                        "该账号已开启 2FA 双重验证，请补充填写完整的 2FA 固定密钥后重试（卡密未消耗）。"
                        if not current_secret
                        else "2FA 固定密钥连续校验未通过，请核对密钥后重试（卡密未消耗）。"
                    )
                    return RebindResult(
                        success=False,
                        stage=round_label,
                        message=msg,
                        error_code=ERR_WRONG_2FA,
                        cloudflare_hit=bool(stats.get("cloudflare_hit")),
                        reauth_triggered=reauth_triggered,
                        screenshot_path=shot,
                        duration_sec=time.monotonic() - started_at,
                    )

                totp_interactive_retries += 1
                totp_dl = time.time() + max(30.0, float(totp_timeout_sec))
                wait_started = time.monotonic()
                supplied = wait_totp(prompt_reason, totp_dl)
                wait_elapsed = max(0.0, time.monotonic() - wait_started)
                if is_cancelled():
                    return RebindResult(
                        success=False,
                        stage=round_label,
                        message="任务已取消（卡密未消耗）。",
                        error_code=ERR_CANCELLED,
                        cloudflare_hit=bool(stats.get("cloudflare_hit")),
                        reauth_triggered=reauth_triggered,
                        duration_sec=time.monotonic() - started_at,
                    )
                if not supplied:
                    shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_2fa_timeout", max_files=max_screenshots)
                    return RebindResult(
                        success=False,
                        stage=round_label,
                        message="等待补充/重填 2FA 固定密钥超时，浏览器已自动关闭释放（卡密未消耗）。",
                        error_code=ERR_WRONG_2FA,
                        cloudflare_hit=bool(stats.get("cloudflare_hit")),
                        reauth_triggered=reauth_triggered,
                        screenshot_path=shot,
                        duration_sec=time.monotonic() - started_at,
                    )
                totp_state["secret"] = supplied.strip()
                current_secret = totp_state["secret"]
                # 同步顺延外层总任务截止时间，避免用户寻找并补充 2FA 密钥挤占后续换绑步骤时间
                effective_deadline = max(effective_deadline + wait_elapsed, time.monotonic() + 120.0)
                stats["deadline"] = effective_deadline

            on_progress(round_label, "正在自动计算并提交 2FA 身份验证器验证码…")
            try:
                code = get_totp_code(current_secret, min_remaining_sec=6.0)
            except ValueError as exc:
                totp_state["secret"] = ""
                if wait_totp is not None and totp_interactive_retries < MAX_2FA_INTERACTIVE_RETRIES:
                    continue
                return RebindResult(
                    success=False,
                    stage=round_label,
                    message=f"2FA 密钥格式无效：{exc}（卡密未消耗）。",
                    error_code=ERR_WRONG_2FA,
                    cloudflare_hit=bool(stats.get("cloudflare_hit")),
                    reauth_triggered=reauth_triggered,
                    duration_sec=time.monotonic() - started_at,
                )
            # 若与上次提交的是同一个 30s 窗口内的相同码且页面未跳转，等进入下一个 TOTP 窗口再交，防同码连刷
            if (
                not need_prompt_user
                and code == last_totp_code
                and last_totp_submit_at > 0
                and (time.monotonic() - last_totp_submit_at) < 32.0
            ):
                _human_pause(2000, 2600)
                continue

            code_input = _first_visible(
                page,
                (
                    'input[name="code"]',
                    'input[autocomplete="one-time-code"]',
                    'input[inputmode="numeric"]',
                    'input[placeholder*="验证码"]',
                    'input[placeholder*="Code"]',
                ),
                timeout_ms=1000,
            )
            if code_input is not None:
                try:
                    if not code_input.is_disabled():
                        _fill_and_submit(code_input, code, _find_primary_submit(page))
                        totp_submitted += 1
                        last_totp_submit_at = time.monotonic()
                        last_totp_code = code
                        _human_pause(1600, 2200)
                        continue
                except Exception:
                    # 提交瞬间页面已开始跳转导致元素卸载属于正常现象，进入下一轮状态检查
                    last_totp_submit_at = time.monotonic()
                    _human_pause(700, 1000)
                    continue
            _human_pause(700, 1000)
            continue

        _human_pause(600, 1000)

    # deadline 边界复核：慢跳转常在最后几秒刚落进 chatgpt.com（历史截图证实超时瞬间其实已登录成功）
    try:
        final_state, _ = _inspect_page_state(page)
    except Exception:
        final_state = ""
    if final_state in _LOGGED_IN_STATES:
        return None

    shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_timeout", max_files=max_screenshots)
    if final_state == "cloudflare":
        return RebindResult(
            success=False,
            stage=round_label,
            message="人机安全验证持续等待至任务总时限仍未自动放行（卡密未消耗），已保存现场截图；可稍后重试或更换更干净的代理出口。",
            error_code=ERR_CLOUDFLARE_BLOCKED,
            cloudflare_hit=True,
            reauth_triggered=reauth_triggered,
            screenshot_path=shot,
            duration_sec=time.monotonic() - started_at,
        )
    return RebindResult(
        success=False,
        stage=round_label,
        message="登录验证步骤等待至任务总时限（卡密未消耗），已保存现场截图。",
        error_code=ERR_TASK_TIMEOUT,
        cloudflare_hit=bool(stats.get("cloudflare_hit")),
        reauth_triggered=reauth_triggered,
        screenshot_path=shot,
        duration_sec=time.monotonic() - started_at,
    )


def _inspect_logged_in_account(page: Any) -> dict[str, Any]:
    """在已登录 chatgpt.com 会话内顺手做一次只读体检（含官方换绑资格接口 `/change_email/eligibility`，零额外跳转）。"""
    try:
        info = page.evaluate(
            """async () => {
                const sResp = await fetch('/api/auth/session', { credentials: 'include' });
                if (!sResp.ok) return { ok: false };
                const s = await sResp.json();
                const currentAccId = (s && s.account && s.account.id) || '';
                const out = {
                    ok: true,
                    account_id: currentAccId,
                    auth_provider: (s && s.authProvider) || '',
                    plan_type: (s && s.account && s.account.planType) || '',
                    structure: (s && s.account && s.account.structure) || '',
                    mfa: Boolean(s && s.user && s.user.mfa),
                    is_deactivated: false,
                    has_personal: ((s && s.account && s.account.structure) || '') === 'personal',
                    sub_expires: '',
                    eligible: null,
                    eligibility_type: '',
                };
                if (s && s.accessToken) {
                    const authHeaders = { Authorization: 'Bearer ' + s.accessToken };
                    try {
                        const eResp = await fetch('/backend-api/accounts/change_email/eligibility', {
                            headers: authHeaders
                        });
                        if (eResp.ok) {
                            const ej = await eResp.json();
                            if (typeof ej.eligible === 'boolean') out.eligible = ej.eligible;
                            if (ej.eligibility_type) out.eligibility_type = String(ej.eligibility_type);
                        }
                    } catch (_) {}
                    try {
                        const cResp = await fetch('/backend-api/accounts/check/v4-2023-04-27', {
                            headers: authHeaders
                        });
                        if (cResp.ok) {
                            const cj = await cResp.json();
                            const accounts = Object.values((cj && cj.accounts) || {});
                            for (const item of accounts) {
                                const acc = item && item.account;
                                const ent = item && item.entitlement;
                                if (!acc) continue;
                                if (acc.structure === 'personal') out.has_personal = true;
                                // 仅检查个人主账号或当前工作区是否停用，严禁把历史上已过期的旧 Team 工作区误杀成主号停用
                                const isPrimary = acc.structure === 'personal' || (currentAccId && acc.account_id === currentAccId);
                                if (isPrimary && acc.is_deactivated) out.is_deactivated = true;
                                if (ent && ent.expires_at && !out.sub_expires) out.sub_expires = String(ent.expires_at);
                            }
                        }
                    } catch (_) {}
                }
                return out;
            }"""
        )
        return info if isinstance(info, dict) else {"ok": False}
    except Exception:
        return {"ok": False}


def _submit_new_email_in_modal(page: Any, new_email: str) -> tuple[bool, str, bool]:
    """在 /settings/account 打开换绑弹窗并提交新邮箱。

    返回 `(modal_opened_and_submitted, error_msg, reauth_401_seen)`。
    """
    state, _ = _inspect_page_state(page)
    if state != "edit_email_modal":
        if not _click_edit_email_button(page):
            return False, "当前账号未找到可用的“更改电子邮箱”按钮（可能为 Team/Business/未设独立密码账号）", False
        _human_pause(500, 900)

    dlg = page.locator('[role="dialog"]').last
    try:
        dlg.wait_for(state="visible", timeout=5000)
    except Exception:
        return False, "未能打开“编辑电子邮箱”弹窗，请重试", False

    email_input = _first_visible(
        dlg,
        (
            'input[type="email"]',
            'input[type="text"]',
            'input',
        ),
        timeout_ms=1000,
    )
    send_btn = _first_visible(
        dlg,
        (
            'button:has-text("发送验证电子邮件")',
            'button:has-text("Send verification email")',
            'button[type="submit"]',
        ),
        timeout_ms=1000,
    )
    if email_input is None or send_btn is None:
        return False, "换绑弹窗控件结构变化，未找到新邮箱输入框或发送按钮", False

    begin_status: dict[str, Any] = {"status": 0, "body": ""}

    def _on_response(resp: Any) -> None:
        try:
            if "/accounts/change_email/begin" in str(resp.url):
                begin_status["status"] = int(resp.status)
                try:
                    begin_status["body"] = str(resp.text()[:300])
                except Exception:
                    pass
        except Exception:
            pass

    page.on("response", _on_response)
    try:
        _fill_and_submit(email_input, new_email, send_btn)
        _human_pause(1600, 2400)
    finally:
        try:
            page.remove_listener("response", _on_response)
        except Exception:
            pass

    status_code = int(begin_status["status"])
    if status_code == 401:
        return True, "", True
    if status_code == 429 or status_code >= 500:
        return False, f"RATE_LIMIT:OpenAI 发送验证码触发临时频控（HTTP {status_code}）", False
    if status_code >= 400 and status_code != 401:
        return False, f"官方拒绝该目标邮箱（HTTP {status_code}），请确认该邮箱从未注册或注销过 OpenAI", False

    # 检查弹窗内是否出现同步报错提示（先判瞬态频控，再判新邮箱不可用）
    dlg_kind = classify_new_email_dialog_error(_inspect_dialog_text(page))
    if dlg_kind == "rate_limit":
        return False, "RATE_LIMIT:OpenAI 提示请求过多，请稍后重试", False
    if dlg_kind == "rejected":
        return False, "官方提示该新邮箱不可用（可能已注册、曾注销或受限），请更换全新邮箱重试", False

    return True, "", False


def _confirm_expected_session(
    context: Any,
    expected_email: str,
    *,
    retries: int = 4,
    interval_sec: float = 1.5,
) -> tuple[bool, str]:
    """核对浏览器上下文中的会话邮箱是否确为目标账号，返回 `(是否匹配, 实际邮箱小写)`。

    `/api/auth/session` 未登录时也返回 HTTP 200（body 无 user），因此必须读到非空 `user.email` 才算有会话。
    """
    target = str(expected_email or "").strip().lower()
    for attempt in range(max(1, retries)):
        _status, actual = _fetch_session_email(context)
        if actual:
            return actual == target, actual
        if attempt < retries - 1:
            time.sleep(max(0.2, float(interval_sec)))
    return False, ""


def _with_profile_dir(res: RebindResult, profile_dir: str) -> RebindResult:
    """冻结 dataclass 安全补齐 `profile_dir`（`RebindResult` 为 frozen，严禁直接属性赋值）。"""
    return res if res.profile_dir else replace(res, profile_dir=profile_dir)


def _ensure_logged_in(
    context: Any,
    page: Any,
    payload: RebindPayload,
    *,
    deadline: float,
    totp_state: dict[str, str],
    totp_timeout_sec: float,
    on_progress: ProgressCallback,
    wait_totp: Optional[WaitTotpCallback],
    is_cancelled: CancelCheckCallback,
    screenshot_dir: str,
    max_screenshots: int,
    started_at: float,
    run_stats: dict[str, Any],
    round_label: str = "login",
    cloudflare_timeout_sec: float = DEFAULT_CLOUDFLARE_TIMEOUT_SEC,
) -> Optional[RebindResult]:
    """唯一的“浏览器会话登录编排”入口：把已启动的 `page` 登录到目标账号并核验会话邮箱，返回 None 表示成功。

    职责边界（高内聚、单一真源）：
    - 负责：打开首页 -> 调 `_run_auth_round` 页面状态机 -> `/api/auth/session` 核对目标邮箱；
      若目录残留其他账号 Cookie 则清本地 Cookie 重登一次；仍不匹配则安全停止（不返回成功）。
    - 不负责：浏览器进程/目录锁的生命周期（由外层 `execute_login` / `execute_rebind` 管理）、
      登录之后的设置页/改邮箱步骤（由 `execute_rebind` 自己负责）、卡密扣减与数据库记账（由 `service.py` 负责）。
    """
    progress: ProgressCallback = on_progress
    for attempt in (1, 2):
        progress(round_label, "正在打开 ChatGPT 登录页面…")
        try:
            page.goto(CHATGPT_HOME_URL, wait_until="domcontentloaded", timeout=45000)
        except Exception as exc:
            logger.info("[登录] 首页导航暂态异常(%s)，交由状态机持续观察", type(exc).__name__)
        _human_pause(800, 1200)

        auth_err = _run_auth_round(
            page,
            payload,
            totp_state=totp_state,
            deadline=float(run_stats.get("deadline", deadline)),
            round_label=round_label,
            totp_timeout_sec=totp_timeout_sec,
            on_progress=on_progress,
            wait_totp=wait_totp,
            is_cancelled=is_cancelled,
            screenshot_dir=screenshot_dir,
            max_screenshots=max_screenshots,
            started_at=started_at,
            reauth_triggered=False,
            run_stats=run_stats,
            cloudflare_timeout_sec=cloudflare_timeout_sec,
        )
        if auth_err is not None:
            return auth_err

        matched, actual_email = _confirm_expected_session(context, payload.old_email)
        if matched:
            progress(round_label, "原账号已正常登录并通过会话邮箱校验")
            return None

        if attempt == 1 and actual_email and actual_email != payload.old_email.strip().lower():
            # 目录里残留了别的账号 Cookie：只清本地会话后重登目标账号一次，严禁张冠李戴
            progress(round_label, "检测到浏览器目录留存其他账号会话，正在清理本地 Cookie 后重新登录目标账号…")
            try:
                context.clear_cookies()
            except Exception:
                pass
            continue

        break

    shot = _save_debug_screenshot(page, screenshot_dir, "login_session_unconfirmed", max_files=max_screenshots)
    return RebindResult(
        success=False,
        stage=round_label,
        message="页面看似进入 ChatGPT，但会话接口未确认目标原账号登录态，已安全停止（卡密未消耗），请重试。",
        error_code=ERR_TASK_TIMEOUT,
        cloudflare_hit=bool(run_stats.get("cloudflare_hit")),
        screenshot_path=shot,
        duration_sec=round(time.monotonic() - started_at, 2),
    )


def execute_login(
    payload: RebindPayload,
    *,
    proxy: str = "",
    headless: bool = True,
    profile_base_dir: str = DEFAULT_PROFILE_BASE_DIR,
    screenshot_dir: str = "",
    max_screenshots: int = 50,
    totp_timeout_sec: float = 180.0,
    cloudflare_timeout_sec: float = DEFAULT_CLOUDFLARE_TIMEOUT_SEC,
    task_timeout_sec: float = 420.0,
    on_progress: Optional[ProgressCallback] = None,
    wait_totp: Optional[WaitTotpCallback] = None,
    is_cancelled: Optional[CancelCheckCallback] = None,
) -> RebindResult:
    """仅执行登录这一段（邮箱 + 密码 + 2FA + 人机验证观察放行），不访问设置页、不改动账号任何资料。

    只负责“启动/关闭浏览器与目录锁生命周期”，登录编排统一委托给唯一入口 `_ensure_logged_in`；
    与 `execute_rebind` 走的是完全相同的登录代码路径。
    """
    progress: ProgressCallback = on_progress or (lambda _s, _m: None)
    cancelled: CancelCheckCallback = is_cancelled or (lambda: False)
    started_at = time.monotonic()
    deadline = started_at + max(60.0, float(task_timeout_sec))
    totp_state: dict[str, str] = {"secret": str(payload.totp_secret or "").strip()}
    run_stats: dict[str, Any] = {"cloudflare_hit": False, "deadline": deadline}
    last_shot = ""

    profile_dir = get_account_profile_dir(payload.old_email, profile_base_dir)
    if cancelled():
        return RebindResult(
            success=False,
            stage="launching",
            message="任务已取消。",
            error_code=ERR_CANCELLED,
            profile_dir=profile_dir,
            duration_sec=round(time.monotonic() - started_at, 2),
        )
    os.makedirs(profile_dir, exist_ok=True)

    try:
        progress("launching", "正在启动分账号独立浏览器环境（仅登录模式）…")
        launch_kwargs = _build_launch_options(profile_dir, proxy, headless=headless)
        with _user_data_dir_lock(profile_dir, timeout=USER_DATA_LOCK_TIMEOUT_SEC):
            with sync_playwright() as pw:
                context = pw.chromium.launch_persistent_context(**launch_kwargs)
                page: Any = None
                try:
                    context.set_default_timeout(30000)
                    context.set_default_navigation_timeout(45000)
                    page = context.pages[0] if context.pages else context.new_page()

                    login_err = _ensure_logged_in(
                        context,
                        page,
                        payload,
                        deadline=deadline,
                        totp_state=totp_state,
                        totp_timeout_sec=totp_timeout_sec,
                        on_progress=progress,
                        wait_totp=wait_totp,
                        is_cancelled=cancelled,
                        screenshot_dir=screenshot_dir,
                        max_screenshots=max_screenshots,
                        started_at=started_at,
                        run_stats=run_stats,
                        cloudflare_timeout_sec=cloudflare_timeout_sec,
                    )
                    if login_err is not None:
                        return _with_profile_dir(login_err, profile_dir)

                    return RebindResult(
                        success=True,
                        stage="logged_in",
                        message="已正常登录原账号并通过会话邮箱校验（仅登录模式，未执行换绑）",
                        cloudflare_hit=bool(run_stats.get("cloudflare_hit")),
                        duration_sec=round(time.monotonic() - started_at, 2),
                        profile_dir=profile_dir,
                    )
                except Exception:
                    if page is not None:
                        last_shot = _save_debug_screenshot(page, screenshot_dir, "login_browser_error", max_files=max_screenshots)
                    raise
                finally:
                    try:
                        context.close()
                    except Exception:
                        pass
    except UserDataDirLockTimeoutError:
        return RebindResult(
            success=False,
            stage="launching",
            message="该账号浏览器目录正被其他浏览器窗口/进程占用，请关闭占用窗口后重试。",
            error_code=ERR_BROWSER_ERROR,
            profile_dir=profile_dir,
            duration_sec=round(time.monotonic() - started_at, 2),
        )
    except Exception as exc:
        logger.exception("[异常] 仅登录执行器发生未预期错误: %s", type(exc).__name__)
        return RebindResult(
            success=False,
            stage="browser_error",
            message=f"浏览器自动化运行异常（{type(exc).__name__}），请检查本机 Chrome 与代理状态后重试。",
            error_code=ERR_BROWSER_ERROR,
            cloudflare_hit=bool(run_stats.get("cloudflare_hit")),
            profile_dir=profile_dir,
            screenshot_path=last_shot,
            duration_sec=round(time.monotonic() - started_at, 2),
        )


def _verify_rebind_via_new_email_login(
    context: Any,
    page: Any,
    payload: RebindPayload,
    *,
    expected_account_id: str,
    totp_state: dict[str, str],
    totp_timeout_sec: float,
    cloudflare_timeout_sec: float,
    on_progress: ProgressCallback,
    on_evidence: Optional[EvidenceCallback],
    wait_totp: Optional[WaitTotpCallback],
    is_cancelled: CancelCheckCallback,
    screenshot_dir: str,
    max_screenshots: int,
    started_at: float,
    run_stats: dict[str, Any],
    evidence_label: str = "兜底核验已生效",
) -> str:
    """仅在验证码提交结果因网络波动不明（或上次提交后重跑发现原邮箱已不存在）时触发的按需兜底核验。

    返回确定性三态之一（Fail-Closed，绝不误判）：
    - `"confirmed"`：用新邮箱 + 原密码 + 原 2FA 实测登录成功，且会话邮箱（及同账号 ID）完全匹配 -> 100% 确认已换绑生效！
    - `"not_changed"`：新邮箱被官方判定尚未注册（`ERR_ACCOUNT_NOT_FOUND`）-> 100% 确认尚未换绑！
    - `"uncertain"`：兜底核验自身遇到风控/网络超时/取消 -> 仍无法确认，严禁误扣卡密，交客户先用新邮箱核对或找售后。
    """
    if not payload.new_email:
        return "uncertain"
    on_progress("verifying_email_code", "正在进行最终状态核验，请保持在此页面…")
    try:
        context.clear_cookies()
    except Exception:
        pass

    check_deadline = time.monotonic() + 95.0
    check_stats: dict[str, Any] = {
        "cloudflare_hit": bool(run_stats.get("cloudflare_hit")),
        "deadline": check_deadline,
    }
    new_payload = replace(payload, old_email=payload.new_email)
    login_err = _ensure_logged_in(
        context,
        page,
        new_payload,
        deadline=check_deadline,
        totp_state=totp_state,
        totp_timeout_sec=min(60.0, float(totp_timeout_sec)),
        on_progress=on_progress,
        wait_totp=wait_totp,
        is_cancelled=is_cancelled,
        screenshot_dir=screenshot_dir,
        max_screenshots=max_screenshots,
        started_at=started_at,
        run_stats=check_stats,
        round_label="verify_fallback",
        cloudflare_timeout_sec=min(60.0, float(cloudflare_timeout_sec)),
    )
    if check_stats.get("cloudflare_hit"):
        run_stats["cloudflare_hit"] = True

    if login_err is None:
        _st, actual_email, actual_acc_id = _fetch_session_info(context)
        email_ok = actual_email == payload.new_email.strip().lower()
        acc_ok = (not expected_account_id) or (not actual_acc_id) or (actual_acc_id == expected_account_id)
        if email_ok and acc_ok:
            try:
                page.goto(CHATGPT_ACCOUNT_URL, wait_until="domcontentloaded", timeout=20000)
                _human_pause(1000, 1400)
            except Exception:
                pass
            _capture_evidence(page, on_evidence, "rebind_fallback_confirmed", evidence_label)
            return "confirmed"
        logger.warning(
            "[兜底核验] 新邮箱登录后账号校验未完全一致: email=%s expected_acc=%s actual_acc=%s",
            actual_email or "-",
            expected_account_id or "-",
            actual_acc_id or "-",
        )
        return "uncertain"

    if login_err.error_code == ERR_ACCOUNT_NOT_FOUND:
        return "not_changed"
    return "uncertain"


def execute_rebind(
    payload: RebindPayload,
    *,
    proxy: str = "",
    headless: bool = True,
    profile_base_dir: str = DEFAULT_PROFILE_BASE_DIR,
    screenshot_dir: str = "",
    max_screenshots: int = 50,
    totp_timeout_sec: float = 180.0,
    email_code_timeout_sec: float = 300.0,
    cloudflare_timeout_sec: float = DEFAULT_CLOUDFLARE_TIMEOUT_SEC,
    task_timeout_sec: float = 420.0,
    prior_verify_uncertain: bool = False,
    on_progress: Optional[ProgressCallback] = None,
    on_evidence: Optional[EvidenceCallback] = None,
    wait_totp: Optional[WaitTotpCallback] = None,
    wait_email_code: Optional[WaitEmailCodeCallback] = None,
    on_code_feedback: Optional[CodeFeedbackCallback] = None,
    is_cancelled: Optional[CancelCheckCallback] = None,
) -> RebindResult:
    """执行一次完整的 ChatGPT 自动登录与免原邮换绑流程（默认无头静默 + 留存分账号持久化目录）。"""
    progress: ProgressCallback = on_progress or (lambda _s, _m: None)
    cancelled: CancelCheckCallback = is_cancelled or (lambda: False)
    feedback: CodeFeedbackCallback = on_code_feedback or (lambda _m: None)

    started_at = time.monotonic()
    deadline = started_at + max(60.0, float(task_timeout_sec))
    reauth_triggered = False
    totp_state: dict[str, str] = {"secret": str(payload.totp_secret or "").strip()}
    run_stats: dict[str, Any] = {"cloudflare_hit": False, "deadline": deadline}

    profile_dir = get_account_profile_dir(payload.old_email, profile_base_dir)

    def _with_profile(res: RebindResult) -> RebindResult:
        # 统一补齐 profile_dir、cloudflare_hit 与 reauth_triggered，杜绝任何出口漏传风控统计
        return replace(
            res,
            profile_dir=res.profile_dir or profile_dir,
            cloudflare_hit=bool(res.cloudflare_hit or run_stats.get("cloudflare_hit")),
            reauth_triggered=bool(res.reauth_triggered or reauth_triggered),
        )

    if cancelled():
        return _with_profile(
            RebindResult(
                success=False,
                stage="launching",
                message="任务已取消（卡密未消耗）。",
                error_code=ERR_CANCELLED,
                duration_sec=time.monotonic() - started_at,
            )
        )

    os.makedirs(profile_dir, exist_ok=True)
    logger.info(
        "[开始] 自动换绑 key=%s old=%s -> new=%s has_2fa=%s dir=%s headless=%s proxy=%s",
        payload.access_key or "-",
        payload.old_email,
        payload.new_email,
        bool(payload.totp_secret),
        profile_dir,
        headless,
        "set" if proxy else "direct",
    )

    try:
        progress("launching", "正在启动分账号独立浏览器环境…")
        launch_kwargs = _build_launch_options(profile_dir, proxy, headless=headless)

        with _user_data_dir_lock(profile_dir, timeout=USER_DATA_LOCK_TIMEOUT_SEC):
            with sync_playwright() as pw:
                context = pw.chromium.launch_persistent_context(**launch_kwargs)
                try:
                    context.set_default_timeout(30000)
                    context.set_default_navigation_timeout(45000)
                    page = context.pages[0] if context.pages else context.new_page()

                    # ---------------- 第 1~2 阶段：登录原账号并核验会话邮箱（与 execute_login 共用唯一编排入口） ----------------
                    login_err = _ensure_logged_in(
                        context,
                        page,
                        payload,
                        deadline=deadline,
                        totp_state=totp_state,
                        totp_timeout_sec=totp_timeout_sec,
                        on_progress=progress,
                        wait_totp=wait_totp,
                        is_cancelled=cancelled,
                        screenshot_dir=screenshot_dir,
                        max_screenshots=max_screenshots,
                        started_at=started_at,
                        run_stats=run_stats,
                        cloudflare_timeout_sec=cloudflare_timeout_sec,
                    )
                    deadline = float(run_stats.get("deadline", deadline))
                    if login_err is not None:
                        # 跨重试防卡死保护：若该卡密上次已提交过 6 位验证码（但因断网/崩溃未能确认），
                        # 本次重跑发现原邮箱已“未注册”，立刻按需核验新邮箱是否其实早已换绑生效！
                        if login_err.error_code == ERR_ACCOUNT_NOT_FOUND and prior_verify_uncertain:
                            logger.info(
                                "[跨重试自愈] 上次提交过验证码且本次原邮箱未注册，改用新邮箱兜底核验 key=%s new=%s",
                                payload.access_key or "-",
                                payload.new_email,
                            )
                            fb_state = _verify_rebind_via_new_email_login(
                                context,
                                page,
                                payload,
                                expected_account_id="",
                                totp_state=totp_state,
                                totp_timeout_sec=totp_timeout_sec,
                                cloudflare_timeout_sec=cloudflare_timeout_sec,
                                on_progress=progress,
                                on_evidence=on_evidence,
                                wait_totp=wait_totp,
                                is_cancelled=cancelled,
                                screenshot_dir=screenshot_dir,
                                max_screenshots=max_screenshots,
                                started_at=started_at,
                                run_stats=run_stats,
                                evidence_label="重查确认已换绑",
                            )
                            if fb_state == "confirmed":
                                return _with_profile(
                                    RebindResult(
                                        success=True,
                                        stage="completed",
                                        message=(
                                            f"核验确认换绑早已生效！账号登录邮箱已更换为 {payload.new_email}，"
                                            "原密码与 2FA 密钥不变，请直接使用新邮箱登录。"
                                        ),
                                        reauth_triggered=reauth_triggered,
                                        duration_sec=time.monotonic() - started_at,
                                    )
                                )
                            if fb_state == "uncertain":
                                _capture_evidence(page, on_evidence, "verify_uncertain", "换绑状态待核实")
                                return _with_profile(
                                    RebindResult(
                                        success=False,
                                        stage="verify_fallback",
                                        message=(
                                            "上次提交验证码后可能已换绑成功，但本次复核遇网络波动无法确认（卡密暂未消耗）。"
                                            "请先用新邮箱尝试登录核对，如有疑问请联系售后协助。"
                                        ),
                                        error_code=ERR_VERIFY_UNCERTAIN,
                                        reauth_triggered=reauth_triggered,
                                        duration_sec=time.monotonic() - started_at,
                                    )
                                )
                        _err_labels = {
                            ERR_ACCOUNT_NOT_FOUND: "原邮箱未注册",
                            ERR_WRONG_PASSWORD: "原密码错误",
                            ERR_WRONG_2FA: "2FA 校验受阻",
                            ERR_ACCOUNT_UNAVAILABLE: "账号停用或受限",
                            ERR_EMAIL_EDIT_UNAVAILABLE: "第三方快捷登录不支持",
                            ERR_OLD_EMAIL_LOCKED: "官方强锁原邮箱",
                            ERR_CLOUDFLARE_BLOCKED: "人机验证超时",
                        }
                        if login_err.error_code in _err_labels:
                            _capture_evidence(page, on_evidence, f"login_{login_err.error_code.lower()}", _err_labels[login_err.error_code])
                        return _with_profile(login_err)

                    # ---------------- 第 2.5 阶段：登录后只读体检（优先使用官方 change_email/eligibility 资格接口） ----------------
                    health = _inspect_logged_in_account(page)
                    original_account_id = str(health.get("account_id") or "").strip() if health.get("ok") else ""
                    if health.get("ok"):
                        logger.info(
                            "[体检] plan=%s structure=%s auth=%s mfa=%s eligible=%s elig_type=%s sub_expires=%s",
                            health.get("plan_type") or "-",
                            health.get("structure") or "-",
                            health.get("auth_provider") or "-",
                            health.get("mfa"),
                            health.get("eligible"),
                            health.get("eligibility_type") or "-",
                            health.get("sub_expires") or "-",
                        )
                        if health.get("is_deactivated"):
                            _capture_evidence(page, on_evidence, "account_deactivated", "账号已停用")
                            return _with_profile(
                                RebindResult(
                                    success=False,
                                    stage="open_settings",
                                    message="检测到原账号已处于停用状态，无法换绑邮箱（卡密未消耗）。",
                                    error_code=ERR_ACCOUNT_UNAVAILABLE,
                                    duration_sec=time.monotonic() - started_at,
                                )
                            )
                        if health.get("eligible") is False:
                            _capture_evidence(page, on_evidence, "ineligible", "账号不支持改邮箱")
                            return _with_profile(
                                RebindResult(
                                    success=False,
                                    stage="open_settings",
                                    message="官方接口检测当前账号暂不支持自助更换邮箱（可能为团队/企业工作区或第三方快捷登录账号）（卡密未消耗）。",
                                    error_code=ERR_EMAIL_EDIT_UNAVAILABLE,
                                    duration_sec=time.monotonic() - started_at,
                                )
                            )
                        structure = str(health.get("structure") or "").lower()
                        if health.get("eligible") is None and structure and structure != "personal" and not health.get("has_personal"):
                            _capture_evidence(page, on_evidence, "ineligible_workspace", "工作区不支持改邮箱")
                            return _with_profile(
                                RebindResult(
                                    success=False,
                                    stage="open_settings",
                                    message="检测到当前账号属于团队/企业工作区，官方不支持自助换绑邮箱（卡密未消耗）。",
                                    error_code=ERR_EMAIL_EDIT_UNAVAILABLE,
                                    duration_sec=time.monotonic() - started_at,
                                )
                            )

                    # ---------------- 第 3 阶段：进入账户设置并发起换绑邮箱 ----------------
                    progress("open_settings", "原账号已登录成功，正在进入账户设置发起换绑…")
                    if cancelled():
                        return _with_profile(
                            RebindResult(
                                success=False,
                                stage="open_settings",
                                message="任务已取消（卡密未消耗）。",
                                error_code=ERR_CANCELLED,
                                duration_sec=time.monotonic() - started_at,
                            )
                        )
                    try:
                        page.goto(CHATGPT_ACCOUNT_URL, wait_until="domcontentloaded", timeout=45000)
                    except Exception as exc:
                        logger.info("[换绑] 进入账户设置导航暂态异常(%s)，继续观察页面实际状态", type(exc).__name__)
                    _human_pause(1400, 2000)

                    state, _ = _inspect_page_state(page)
                    if state == "cloudflare":
                        cf_err = _wait_for_human_verification(
                            page,
                            stage_label="open_settings",
                            deadline=deadline,
                            on_progress=progress,
                            is_cancelled=cancelled,
                            screenshot_dir=screenshot_dir,
                            max_screenshots=max_screenshots,
                            started_at=started_at,
                            reauth_triggered=reauth_triggered,
                            cloudflare_timeout_sec=cloudflare_timeout_sec,
                            run_stats=run_stats,
                        )
                        if cf_err is not None:
                            return _with_profile(cf_err)
                        progress("open_settings", "安全验证已通过，继续进入账户设置…")

                    # 留证节点 1：确认已成功登入原账号并看到账户设置页（含原邮箱与套餐信息）
                    _capture_evidence(page, on_evidence, "account_settings", "已进原账号设置页")
                    progress("send_email_code", f"正在向目标新邮箱 {payload.new_email} 发起验证邮件…")
                    ok, err_msg, hit_401 = _submit_new_email_in_modal(page, payload.new_email)
                    if not ok:
                        # 若打开弹窗期间插入了人机验证导致没点到按钮，先等 CF 放行再重试一次，不误报换绑被拒
                        state_now, _ = _inspect_page_state(page)
                        if state_now == "cloudflare":
                            cf_err = _wait_for_human_verification(
                                page,
                                stage_label="send_email_code",
                                deadline=deadline,
                                on_progress=progress,
                                is_cancelled=cancelled,
                                screenshot_dir=screenshot_dir,
                                max_screenshots=max_screenshots,
                                started_at=started_at,
                                reauth_triggered=reauth_triggered,
                                cloudflare_timeout_sec=cloudflare_timeout_sec,
                                run_stats=run_stats,
                            )
                            if cf_err is not None:
                                return _with_profile(cf_err)
                            ok, err_msg, hit_401 = _submit_new_email_in_modal(page, payload.new_email)
                    def _sleep_cancelable(sec: float) -> bool:
                        until = min(deadline, time.monotonic() + max(0.2, float(sec)))
                        while time.monotonic() < until:
                            if cancelled():
                                return False
                            time.sleep(min(0.5, max(0.05, until - time.monotonic())))
                        return not cancelled()

                    rate_limit_retries_used = 0
                    while not ok and err_msg.startswith("RATE_LIMIT:"):
                        if rate_limit_retries_used < SEND_EMAIL_RATE_LIMIT_RETRIES and (deadline - time.monotonic()) > 8.0:
                            rate_limit_retries_used += 1
                            logger.info(
                                "[换绑] 官方触发发码频控（%s），冷却 %.0fs 后自动重试 (%d/%d)",
                                err_msg.split(":", 1)[-1],
                                SEND_EMAIL_RATE_LIMIT_COOLDOWN_SEC,
                                rate_limit_retries_used,
                                SEND_EMAIL_RATE_LIMIT_RETRIES,
                            )
                            if not _sleep_cancelable(SEND_EMAIL_RATE_LIMIT_COOLDOWN_SEC):
                                return _with_profile(
                                    RebindResult(
                                        success=False,
                                        stage="send_email_code",
                                        message="任务已取消",
                                        error_code=ERR_CANCELLED,
                                        duration_sec=time.monotonic() - started_at,
                                    )
                                )
                            ok, err_msg, hit_401 = _submit_new_email_in_modal(page, payload.new_email)
                            continue
                        shot = _save_debug_screenshot(page, screenshot_dir, "send_email_rate_limited", max_files=max_screenshots)
                        return _with_profile(
                            RebindResult(
                                success=False,
                                stage="send_email_code",
                                message="OpenAI 提示请求过多（发送验证码触发临时频控），卡密未消耗且不计尝试次数，请等待 1~2 分钟后重试。",
                                error_code=ERR_UPSTREAM_RATE_LIMITED,
                                screenshot_path=shot,
                                duration_sec=time.monotonic() - started_at,
                            )
                        )
                    if not ok:
                        shot = _save_debug_screenshot(page, screenshot_dir, "begin_rejected", max_files=max_screenshots)
                        err_code = ERR_EMAIL_EDIT_UNAVAILABLE if "按钮" in err_msg else ERR_NEW_EMAIL_REJECTED
                        _capture_evidence(
                            page,
                            on_evidence,
                            "begin_rejected",
                            "账号不支持改邮箱" if err_code == ERR_EMAIL_EDIT_UNAVAILABLE else "目标新邮箱被拒",
                        )
                        return _with_profile(
                            RebindResult(
                                success=False,
                                stage="send_email_code",
                                message=f"{err_msg}（卡密未消耗）。",
                                error_code=err_code,
                                screenshot_path=shot,
                                duration_sec=time.monotonic() - started_at,
                            )
                        )

                    # 等待跳转结果：可能直接弹出验证新邮箱窗口，也可能因 401 跳去 auth.openai.com 重验本人
                    verify_modal_ready = False
                    settle_until = min(deadline, time.monotonic() + 20.0)
                    while time.monotonic() < settle_until:
                        if cancelled():
                            return _with_profile(
                                RebindResult(
                                    success=False,
                                    stage="send_email_code",
                                    message="任务已取消",
                                    error_code=ERR_CANCELLED,
                                    reauth_triggered=reauth_triggered,
                                    duration_sec=time.monotonic() - started_at,
                                )
                            )
                        state, _ = _inspect_page_state(page)
                        if state == "verify_email_modal":
                            verify_modal_ready = True
                            break
                        if state == "cloudflare":
                            cf_err = _wait_for_human_verification(
                                page,
                                stage_label="reauth",
                                deadline=deadline,
                                on_progress=progress,
                                is_cancelled=cancelled,
                                screenshot_dir=screenshot_dir,
                                max_screenshots=max_screenshots,
                                started_at=started_at,
                                reauth_triggered=True,
                                cloudflare_timeout_sec=cloudflare_timeout_sec,
                                run_stats=run_stats,
                            )
                            if cf_err is not None:
                                return _with_profile(cf_err)
                            # CF 等待不消耗弹窗本身的 20s 落定窗口，放行后给足完整观察时间
                            settle_until = min(deadline, time.monotonic() + 20.0)
                            progress("send_email_code", "安全验证已通过，继续确认验证邮件发送结果…")
                            continue
                        if state.startswith("auth_") or hit_401:
                            reauth_triggered = True
                            progress("reauth", "官方要求再次验证本人身份，正在自动通过密码 + 2FA 重验…")
                            reauth_err = _run_auth_round(
                                page,
                                payload,
                                totp_state=totp_state,
                                deadline=deadline,
                                round_label="reauth",
                                totp_timeout_sec=totp_timeout_sec,
                                on_progress=progress,
                                wait_totp=wait_totp,
                                is_cancelled=cancelled,
                                screenshot_dir=screenshot_dir,
                                max_screenshots=max_screenshots,
                                started_at=started_at,
                                reauth_triggered=True,
                                run_stats=run_stats,
                                cloudflare_timeout_sec=cloudflare_timeout_sec,
                                require_auth_visit=True,
                            )
                            deadline = float(run_stats.get("deadline", deadline))
                            if reauth_err is not None:
                                _reauth_labels = {
                                    ERR_WRONG_PASSWORD: "重验原密码错误",
                                    ERR_WRONG_2FA: "重验 2FA 受阻",
                                    ERR_OLD_EMAIL_LOCKED: "重验强锁原邮箱",
                                    ERR_CLOUDFLARE_BLOCKED: "重验人机验证超时",
                                }
                                if reauth_err.error_code in _reauth_labels:
                                    _capture_evidence(
                                        page,
                                        on_evidence,
                                        f"reauth_{reauth_err.error_code.lower()}",
                                        _reauth_labels[reauth_err.error_code],
                                    )
                                return _with_profile(reauth_err)
                            # 重验完成后刷新等待窗口（避免重验本身耗尽 20s 窗口），并直接检查是否已自动发码或报错
                            settle_until = min(deadline, time.monotonic() + 15.0)
                            hit_401 = False
                            _human_pause(1800, 2600)
                            state_after, _ = _inspect_page_state(page)
                            if state_after == "verify_email_modal":
                                verify_modal_ready = True
                                break
                            dlg_after_kind = classify_new_email_dialog_error(_inspect_dialog_text(page))
                            if dlg_after_kind == "rejected":
                                shot = _save_debug_screenshot(page, screenshot_dir, "new_email_rejected_after_reauth", max_files=max_screenshots)
                                _capture_evidence(page, on_evidence, "new_email_rejected", "目标新邮箱被拒")
                                return _with_profile(
                                    RebindResult(
                                        success=False,
                                        stage="send_email_code",
                                        message="官方提示该目标新邮箱不可用（可能已注册、曾注销或受限），请换全新邮箱重试（卡密未消耗）。",
                                        error_code=ERR_NEW_EMAIL_REJECTED,
                                        reauth_triggered=reauth_triggered,
                                        screenshot_path=shot,
                                        duration_sec=time.monotonic() - started_at,
                                    )
                                )
                            if dlg_after_kind == "rate_limit":
                                if rate_limit_retries_used < SEND_EMAIL_RATE_LIMIT_RETRIES and (deadline - time.monotonic()) > 8.0:
                                    rate_limit_retries_used += 1
                                    logger.info(
                                        "[重验后] 官方触发发码频控（请求过多），冷却 %.0fs 后自动重试 (%d/%d)",
                                        SEND_EMAIL_RATE_LIMIT_COOLDOWN_SEC,
                                        rate_limit_retries_used,
                                        SEND_EMAIL_RATE_LIMIT_RETRIES,
                                    )
                                    if not _sleep_cancelable(SEND_EMAIL_RATE_LIMIT_COOLDOWN_SEC):
                                        return _with_profile(
                                            RebindResult(
                                                success=False,
                                                stage="send_email_code",
                                                message="任务已取消",
                                                error_code=ERR_CANCELLED,
                                                reauth_triggered=reauth_triggered,
                                                duration_sec=time.monotonic() - started_at,
                                            )
                                        )
                                else:
                                    shot = _save_debug_screenshot(page, screenshot_dir, "send_email_rate_limited_after_reauth", max_files=max_screenshots)
                                    return _with_profile(
                                        RebindResult(
                                            success=False,
                                            stage="send_email_code",
                                            message="OpenAI 提示请求过多（发送验证码触发临时频控），卡密未消耗且不计尝试次数，请等待 1~2 分钟后重试。",
                                            error_code=ERR_UPSTREAM_RATE_LIMITED,
                                            reauth_triggered=reauth_triggered,
                                            screenshot_path=shot,
                                            duration_sec=time.monotonic() - started_at,
                                        )
                                    )
                            # 若尚未自动弹出，趁新鲜登录态再点一次发起换绑
                            if "/settings/account" not in str(page.url).lower():
                                try:
                                    page.goto(CHATGPT_ACCOUNT_URL, wait_until="domcontentloaded", timeout=45000)
                                except Exception as exc:
                                    logger.info("[重验后] 返回账户设置导航暂态异常(%s)，继续观察", type(exc).__name__)
                                _human_pause(1000, 1500)
                            state_retry, _ = _inspect_page_state(page)
                            if state_retry == "cloudflare":
                                cf_err = _wait_for_human_verification(
                                    page,
                                    stage_label="send_email_code",
                                    deadline=deadline,
                                    on_progress=progress,
                                    is_cancelled=cancelled,
                                    screenshot_dir=screenshot_dir,
                                    max_screenshots=max_screenshots,
                                    started_at=started_at,
                                    reauth_triggered=reauth_triggered,
                                    cloudflare_timeout_sec=cloudflare_timeout_sec,
                                    run_stats=run_stats,
                                )
                                if cf_err is not None:
                                    return _with_profile(cf_err)
                            ok2, err_msg2, hit_401_again = _submit_new_email_in_modal(page, payload.new_email)
                            if not ok2:
                                if err_msg2.startswith("RATE_LIMIT:") and rate_limit_retries_used < SEND_EMAIL_RATE_LIMIT_RETRIES and (deadline - time.monotonic()) > 8.0:
                                    rate_limit_retries_used += 1
                                    logger.info(
                                        "[重验后] 二次发码遇频控，冷却 %.0fs 后自动重试 (%d/%d)",
                                        SEND_EMAIL_RATE_LIMIT_COOLDOWN_SEC,
                                        rate_limit_retries_used,
                                        SEND_EMAIL_RATE_LIMIT_RETRIES,
                                    )
                                    if not _sleep_cancelable(SEND_EMAIL_RATE_LIMIT_COOLDOWN_SEC):
                                        return _with_profile(
                                            RebindResult(
                                                success=False,
                                                stage="send_email_code",
                                                message="任务已取消",
                                                error_code=ERR_CANCELLED,
                                                reauth_triggered=reauth_triggered,
                                                duration_sec=time.monotonic() - started_at,
                                            )
                                        )
                                    ok2, err_msg2, hit_401_again = _submit_new_email_in_modal(page, payload.new_email)
                                if not ok2:
                                    is_rl = err_msg2.startswith("RATE_LIMIT:")
                                    shot = _save_debug_screenshot(
                                        page,
                                        screenshot_dir,
                                        "send_email_rate_limited_retry" if is_rl else "begin_retry_failed",
                                        max_files=max_screenshots,
                                    )
                                    err_code2 = (
                                        ERR_UPSTREAM_RATE_LIMITED
                                        if is_rl
                                        else (ERR_EMAIL_EDIT_UNAVAILABLE if "按钮" in err_msg2 else ERR_NEW_EMAIL_REJECTED)
                                    )
                                    msg2 = (
                                        "OpenAI 提示请求过多（发送验证码触发临时频控），卡密未消耗且不计尝试次数，请等待 1~2 分钟后重试。"
                                        if is_rl
                                        else f"{err_msg2}（卡密未消耗）。"
                                    )
                                    return _with_profile(
                                        RebindResult(
                                            success=False,
                                            stage="send_email_code",
                                            message=msg2,
                                            error_code=err_code2,
                                            reauth_triggered=reauth_triggered,
                                            screenshot_path=shot,
                                            duration_sec=time.monotonic() - started_at,
                                        )
                                    )
                            hit_401 = hit_401_again
                            settle_until = min(deadline, time.monotonic() + 15.0)
                            _human_pause(1000, 1500)
                            continue

                        dlg_kind = classify_new_email_dialog_error(_inspect_dialog_text(page))
                        if dlg_kind == "rejected":
                            shot = _save_debug_screenshot(page, screenshot_dir, "new_email_rejected", max_files=max_screenshots)
                            _capture_evidence(page, on_evidence, "new_email_rejected", "目标新邮箱被拒")
                            return _with_profile(
                                RebindResult(
                                    success=False,
                                    stage="send_email_code",
                                    message="官方提示该目标新邮箱不可用（可能已注册、曾注销或受限），请换全新邮箱重试（卡密未消耗）。",
                                    error_code=ERR_NEW_EMAIL_REJECTED,
                                    reauth_triggered=reauth_triggered,
                                    screenshot_path=shot,
                                    duration_sec=time.monotonic() - started_at,
                                )
                            )
                        if dlg_kind == "rate_limit":
                            if rate_limit_retries_used < SEND_EMAIL_RATE_LIMIT_RETRIES and (deadline - time.monotonic()) > 8.0:
                                rate_limit_retries_used += 1
                                logger.info(
                                    "[换绑] 弹窗提示请求过多，冷却 %.0fs 后自动重发 (%d/%d)",
                                    SEND_EMAIL_RATE_LIMIT_COOLDOWN_SEC,
                                    rate_limit_retries_used,
                                    SEND_EMAIL_RATE_LIMIT_RETRIES,
                                )
                                if not _sleep_cancelable(SEND_EMAIL_RATE_LIMIT_COOLDOWN_SEC):
                                    return _with_profile(
                                        RebindResult(
                                            success=False,
                                            stage="send_email_code",
                                            message="任务已取消",
                                            error_code=ERR_CANCELLED,
                                            reauth_triggered=reauth_triggered,
                                            duration_sec=time.monotonic() - started_at,
                                        )
                                    )
                                ok_rl, _err_rl, hit_401_rl = _submit_new_email_in_modal(page, payload.new_email)
                                if ok_rl:
                                    hit_401 = hit_401_rl
                                    settle_until = min(deadline, time.monotonic() + 18.0)
                                    continue
                            shot = _save_debug_screenshot(page, screenshot_dir, "send_email_rate_limited", max_files=max_screenshots)
                            return _with_profile(
                                RebindResult(
                                    success=False,
                                    stage="send_email_code",
                                    message="OpenAI 提示请求过多（发送验证码触发临时频控），卡密未消耗且不计尝试次数，请等待 1~2 分钟后重试。",
                                    error_code=ERR_UPSTREAM_RATE_LIMITED,
                                    reauth_triggered=reauth_triggered,
                                    screenshot_path=shot,
                                    duration_sec=time.monotonic() - started_at,
                                )
                            )
                        _human_pause(500, 800)

                    if not verify_modal_ready:
                        shot = _save_debug_screenshot(page, screenshot_dir, "verify_modal_missing", max_files=max_screenshots)
                        return _with_profile(
                            RebindResult(
                                success=False,
                                stage="send_email_code",
                                message="已提交目标邮箱，但未检测到“输入新邮箱 6 位验证码”弹窗，请稍后重试（卡密未消耗）。",
                                error_code=ERR_BROWSER_ERROR,
                                reauth_triggered=reauth_triggered,
                                screenshot_path=shot,
                                duration_sec=time.monotonic() - started_at,
                            )
                        )

                    # ---------------- 第 4 阶段：等待用户回填新邮箱 6 位码并确认换绑 ----------------
                    # 留证节点 2：官方已确认发出验证码并弹出“验证新邮箱”弹窗（清晰展示目标新邮箱）
                    _capture_evidence(page, on_evidence, "email_code_sent", "已向新邮箱发码")
                    if wait_email_code is None:
                        return _with_profile(
                            RebindResult(
                                success=False,
                                stage="waiting_email_code",
                                message="新邮箱验证码已发出，但未接入回填通道，流程中止（卡密未消耗）。",
                                error_code=ERR_EMAIL_CODE_TIMEOUT,
                                reauth_triggered=reauth_triggered,
                                duration_sec=time.monotonic() - started_at,
                            )
                        )

                    code_deadline_wall = time.time() + max(30.0, float(email_code_timeout_sec))
                    for attempt in range(1, MAX_EMAIL_CODE_RETRIES + 1):
                        progress(
                            "waiting_email_code",
                            f"验证码已发送至 {payload.new_email}，请查收邮件并填入 6 位数字验证码。",
                        )
                        email_code = wait_email_code(payload.new_email, code_deadline_wall)
                        if cancelled():
                            return _with_profile(
                                RebindResult(
                                    success=False,
                                    stage="waiting_email_code",
                                    message="任务已取消（卡密未消耗）。",
                                    error_code=ERR_CANCELLED,
                                    reauth_triggered=reauth_triggered,
                                    duration_sec=time.monotonic() - started_at,
                                )
                            )
                        if not email_code:
                            shot = _save_debug_screenshot(page, screenshot_dir, "email_code_timeout", max_files=max_screenshots)
                            _capture_evidence(page, on_evidence, "email_code_timeout", "等新邮箱码超时")
                            return _with_profile(
                                RebindResult(
                                    success=False,
                                    stage="waiting_email_code",
                                    message="等待新邮箱 6 位验证码超时，浏览器已自动关闭释放（卡密未消耗，可随时重新开始）。",
                                    error_code=ERR_EMAIL_CODE_TIMEOUT,
                                    reauth_triggered=reauth_triggered,
                                    screenshot_path=shot,
                                    duration_sec=time.monotonic() - started_at,
                                )
                            )

                        progress("verifying_email_code", "正在提交新邮箱验证码并确认换绑…")
                        verify_resp: dict[str, Any] = {"status": 0, "body": "", "signout_ok": False}

                        def _on_verify_resp(resp: Any) -> None:
                            try:
                                u = str(resp.url)
                                if "/accounts/change_email/verify" in u:
                                    verify_resp["status"] = int(resp.status)
                                    try:
                                        verify_resp["body"] = str(resp.text()[:300])
                                    except Exception:
                                        pass
                                elif "/api/auth/signout" in u and 200 <= int(resp.status) < 300:
                                    verify_resp["signout_ok"] = True
                            except Exception:
                                pass

                        page.on("response", _on_verify_resp)
                        try:
                            dlg = page.locator('[role="dialog"]').last
                            code_input = _first_visible(
                                dlg,
                                ('input[type="text"]', 'input[inputmode="numeric"]', 'input'),
                                timeout_ms=1500,
                            )
                            verify_btn = _first_visible(
                                dlg,
                                (
                                    'button:has-text("验证")',
                                    'button:has-text("Verify")',
                                    'button[type="submit"]',
                                ),
                                timeout_ms=1500,
                            )
                            if code_input is None or verify_btn is None:
                                shot = _save_debug_screenshot(page, screenshot_dir, "verify_input_missing", max_files=max_screenshots)
                                return _with_profile(
                                    RebindResult(
                                        success=False,
                                        stage="verifying_email_code",
                                        message="验证码输入弹窗已失效，请重新发起换绑（卡密未消耗）。",
                                        error_code=ERR_EMAIL_CODE_FAILED,
                                        reauth_triggered=reauth_triggered,
                                        screenshot_path=shot,
                                        duration_sec=time.monotonic() - started_at,
                                    )
                                )

                            _fill_and_submit(code_input, email_code.strip(), verify_btn)
                            # 等待官方 change_email/verify 接口返回（实测返回 200 {"success":true} 后约 3 秒触发全端 signout）
                            wait_until = time.monotonic() + 14.0
                            while time.monotonic() < wait_until:
                                if verify_resp["status"] != 0:
                                    break
                                _cur_st, cur_body = _inspect_page_state(page)
                                if verify_resp["signout_ok"] or "电子邮箱已验证" in cur_body or "email verified" in cur_body.lower():
                                    break
                                _human_pause(350, 500)

                            v_status = int(verify_resp["status"])
                            _cur_state, cur_body = _inspect_page_state(page)
                            verified_ok = evaluate_email_verify_result(
                                v_status,
                                str(verify_resp["body"] or ""),
                                signout_seen=bool(verify_resp["signout_ok"]),
                                body_text=cur_body,
                            )
                            # 留证节点 3（最核心硬凭证）：在退出跳走前立刻截下「电子邮箱已验证」绿色确认同框图！
                            if verified_ok:
                                _capture_evidence(page, on_evidence, "rebind_verified", "换绑已确认生效")
                            # 确认成功但官方 signout 尚在途时，最多补等 4 秒让官方自然完成全设备退出再关浏览器
                            if verified_ok and not verify_resp["signout_ok"]:
                                signout_until = time.monotonic() + 4.0
                                while time.monotonic() < signout_until and not verify_resp["signout_ok"]:
                                    time.sleep(0.25)
                        finally:
                            try:
                                page.remove_listener("response", _on_verify_resp)
                            except Exception:
                                pass

                        logger.info(
                            "[核验] change_email/verify key=%s new=%s status=%d signout=%s ok=%s body=%s",
                            payload.access_key or "-",
                            payload.new_email,
                            v_status,
                            bool(verify_resp["signout_ok"]),
                            verified_ok,
                            str(verify_resp["body"] or "")[:160],
                        )
                        if verified_ok:
                            logger.info(
                                "[成功] 换绑完成 key=%s old=%s -> new=%s reauth=%s dir=%s duration=%.1fs",
                                payload.access_key or "-",
                                payload.old_email,
                                payload.new_email,
                                reauth_triggered,
                                profile_dir,
                                time.monotonic() - started_at,
                            )
                            return _with_profile(
                                RebindResult(
                                    success=True,
                                    stage="completed",
                                    message=(
                                        f"换绑成功！账号登录邮箱已更换为 {payload.new_email}，"
                                        "全部旧设备已自动退出登录。原密码与 2FA 密钥不变，请使用新邮箱重新登录。"
                                    ),
                                    reauth_triggered=reauth_triggered,
                                    duration_sec=time.monotonic() - started_at,
                                )
                            )

                        # 明确验证码不对（4xx 或弹窗红字报错）：确认未生效，直接允许同会话重填，绝不走多余重登
                        dlg_text = _inspect_dialog_text(page).lower()
                        is_definite_code_error = (
                            v_status in (400, 401, 422)
                            or any(h in dlg_text for h in _EMAIL_CODE_ERROR_HINTS)
                        )
                        if attempt < MAX_EMAIL_CODE_RETRIES and is_definite_code_error:
                            feedback(f"验证码未通过（第 {attempt}/{MAX_EMAIL_CODE_RETRIES} 次），请核对新邮箱最新 6 位数字后重填；如新邮箱填错或收不到，点下方按钮换新邮箱重发（不扣次）。")
                            continue

                        # 极少数极端兜底：未收到明确 2xx 也未收到明确 4xx/错码（如最后一步网络抖动/5xx/丢包）
                        if not is_definite_code_error and (v_status == 0 or v_status >= 500):
                            # 第一层低成本核对（0.5s）：查旧会话是否仍在线——若仍在原邮箱名下则 100% 确定未改
                            _sess_st, sess_email, _sess_acc = _fetch_session_info(context)
                            if sess_email and sess_email == payload.old_email.strip().lower():
                                logger.info(
                                    "[核验兜底] 虽未捕获 verify 返回，但原邮箱会话仍有效，确认未改密 key=%s",
                                    payload.access_key or "-",
                                )
                                if attempt < MAX_EMAIL_CODE_RETRIES:
                                    feedback("刚才网络出现波动，验证码未能提交成功，请重新提交一次 6 位验证码。")
                                    continue
                            else:
                                # 第二层终极兜底（仅占 <1% 极端场景）：旧会话已失效或网络中断，直接用新邮箱实测登录确认！
                                logger.info(
                                    "[核验兜底] 验证码提交后未获明确回执且旧会话已掉线，启动新邮箱登录兜底核验 key=%s new=%s",
                                    payload.access_key or "-",
                                    payload.new_email,
                                )
                                fb_state = _verify_rebind_via_new_email_login(
                                    context,
                                    page,
                                    payload,
                                    expected_account_id=original_account_id,
                                    totp_state=totp_state,
                                    totp_timeout_sec=totp_timeout_sec,
                                    cloudflare_timeout_sec=cloudflare_timeout_sec,
                                    on_progress=progress,
                                    on_evidence=on_evidence,
                                    wait_totp=wait_totp,
                                    is_cancelled=cancelled,
                                    screenshot_dir=screenshot_dir,
                                    max_screenshots=max_screenshots,
                                    started_at=started_at,
                                    run_stats=run_stats,
                                    evidence_label="兜底核验已生效",
                                )
                                if fb_state == "confirmed":
                                    logger.info(
                                        "[成功/兜底核验] 网络波动后通过新邮箱登录确证换绑已生效 key=%s old=%s -> new=%s",
                                        payload.access_key or "-",
                                        payload.old_email,
                                        payload.new_email,
                                    )
                                    return _with_profile(
                                        RebindResult(
                                            success=True,
                                            stage="completed",
                                            message=(
                                                f"换绑成功！账号登录邮箱已更换为 {payload.new_email}，"
                                                "全部旧设备已自动退出登录。原密码与 2FA 密钥不变，请使用新邮箱重新登录。"
                                            ),
                                            reauth_triggered=reauth_triggered,
                                            duration_sec=time.monotonic() - started_at,
                                        )
                                    )
                                if fb_state == "uncertain":
                                    shot = _save_debug_screenshot(page, screenshot_dir, "verify_uncertain", max_files=max_screenshots)
                                    _capture_evidence(page, on_evidence, "verify_uncertain", "网络波动待核实")
                                    return _with_profile(
                                        RebindResult(
                                            success=False,
                                            stage="verifying_email_code",
                                            message=(
                                                "验证码已提交，但最后确认时遇到网络波动，您的邮箱可能已换绑成功（本次暂未消耗卡密）。"
                                                "请先用新邮箱尝试登录核对，如有疑问请联系售后协助。"
                                            ),
                                            error_code=ERR_VERIFY_UNCERTAIN,
                                            reauth_triggered=reauth_triggered,
                                            screenshot_path=shot,
                                            duration_sec=time.monotonic() - started_at,
                                        )
                                    )
                                # fb_state == "not_changed"：明确证实新邮箱尚未生效 -> 走下方失败返回（不扣卡密）

                        shot = _save_debug_screenshot(page, screenshot_dir, "verify_failed", max_files=max_screenshots)
                        _capture_evidence(page, on_evidence, "verify_failed", "新邮箱码校验失败")
                        return _with_profile(
                            RebindResult(
                                success=False,
                                stage="verifying_email_code",
                                message="新邮箱验证码校验失败，请重新发起换绑（卡密未消耗）。",
                                error_code=ERR_EMAIL_CODE_FAILED,
                                reauth_triggered=reauth_triggered,
                                screenshot_path=shot,
                                duration_sec=time.monotonic() - started_at,
                            )
                        )

                    return _with_profile(
                        RebindResult(
                            success=False,
                            stage="verifying_email_code",
                            message="验证码连续校验失败次数过多，请重新发起换绑（卡密未消耗）。",
                            error_code=ERR_EMAIL_CODE_FAILED,
                            reauth_triggered=reauth_triggered,
                            duration_sec=time.monotonic() - started_at,
                        )
                    )
                finally:
                    try:
                        context.close()
                    except Exception:
                        pass
    except UserDataDirLockTimeoutError:
        return _with_profile(
            RebindResult(
                success=False,
                stage="launching",
                message="该账号浏览器目录正被其他浏览器窗口/进程占用，请关闭占用窗口后重试（卡密未消耗）。",
                error_code=ERR_BROWSER_ERROR,
                reauth_triggered=reauth_triggered,
                duration_sec=time.monotonic() - started_at,
            )
        )
    except Exception as exc:
        logger.exception("[异常] 换绑执行器发生未预期错误: %s", type(exc).__name__)
        return _with_profile(
            RebindResult(
                success=False,
                stage="browser_error",
                message=f"浏览器自动化运行异常（{type(exc).__name__}），请检查本机 Chrome 与代理状态后重试（卡密未消耗）。",
                error_code=ERR_BROWSER_ERROR,
                reauth_triggered=reauth_triggered,
                duration_sec=time.monotonic() - started_at,
            )
        )
