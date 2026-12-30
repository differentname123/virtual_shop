# -*- coding: utf-8 -*-
"""ChatGPT 自动登录与邮箱换绑浏览器执行器（单一职责）。

本模块只负责：接收一次换绑任务的纯输入载荷与回调函数，按原账号邮箱生成独立持久化 Chrome 目录
（默认 `W:\\temp\\chatgpt_accounts\\<账号目录>`，与 `google_login` 一致，方便出错后手动打开调试），
用 Patchright 完成「自动登录原账号 -> 发起换绑发码 -> 等待并填入新邮箱 6 位码 -> 确认完成」。

严格边界：
- 不知道卡密、SQLite 数据库或 Web 框架的任何细节；
- 严禁绕过、点击或破解任何 Cloudflare / CAPTCHA / 人机验证，一旦触发立即 Fail-Closed 返回；
- 严禁在日志中打印密码或 2FA 密钥明文；
- 通过 `_user_data_dir_lock` 对同一账号目录加独占锁，退出时确定性关闭 Chrome 并释放锁。
"""

from __future__ import annotations

from datetime import datetime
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
from tools._browser_lock import USER_DATA_LOCK_TIMEOUT_SEC, _user_data_dir_lock
from tools.google_login.totp import resolve_totp_code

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
    ERR_WRONG_2FA,
    ERR_WRONG_PASSWORD,
    CancelCheckCallback,
    CodeFeedbackCallback,
    ProgressCallback,
    RebindPayload,
    RebindResult,
    WaitEmailCodeCallback,
    WaitTotpCallback,
    mask_email,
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
    "验证码不正确",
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
_NEW_EMAIL_ERROR_HINTS = (
    "already in use",
    "already associated",
    "already registered",
    "cannot use this email",
    "invalid email",
    "too many",
    "rate limit",
    "已被使用",
    "已关联",
    "已注册",
    "无法使用此电子邮箱",
    "电子邮箱无效",
    "次数过多",
    "请求过多",
    "请稍后再试",
    "请稍后重试",
)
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

    # 1. Cloudflare / 人机验证最高优先级（严格 Fail-Closed）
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

    # 3. 认证域 auth.openai.com
    if host.endswith("auth.openai.com"):
        # 防误建空号：如果用户输错了原邮箱，OpenAI“登录或注册”会跳去创建新号页，必须第一时间拦截
        if "/create-account" in path or any(h in combined for h in _CREATE_ACCOUNT_HINTS):
            return "auth_create_account"

        if has_password_input or "/log-in/password" in path:
            return "auth_password"

        is_2fa_path = any(seg in path for seg in ("/mfa", "/totp", "/authenticator", "/two-factor"))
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
            args.append(f"--user-agent={desktop_ua}")

    kwargs: dict[str, Any] = {
        "user_data_dir": profile_dir,
        "channel": "chrome",
        "headless": False,
        "no_viewport": True,
        "args": args,
    }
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
    try:
        return str(page.title() or "")
    except Exception:
        return ""


def _has_cloudflare_frame(page: Any) -> bool:
    try:
        for frame in page.frames:
            f_url = str(getattr(frame, "url", "") or "").lower()
            if "challenges.cloudflare.com" in f_url or "/cdn-cgi/challenge-platform" in f_url:
                return True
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
    """读取当前页面 DOM 摘要并返回 `(state, body_text)`。"""
    url = str(getattr(page, "url", "") or "")
    title = _safe_title(page)
    body_text = _safe_body_text(page)
    dialog_text = _inspect_dialog_text(page).lower()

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
                'input[type="text"]',
            ),
        ),
        has_login_button=_has_visible(
            page,
            (
                '[data-testid="login-button"]',
                'button:has-text("登录")',
                'button:has-text("Log in")',
            ),
        ),
        has_login_modal=has_login_modal,
        has_verify_email_modal=has_verify_modal,
        has_edit_email_modal=has_edit_modal,
    )
    return state, body_text


def _fill_and_submit(loc: Any, value: str, submit_loc: Any) -> None:
    loc.click()
    _human_pause(120, 260)
    loc.fill("")
    loc.fill(value)
    _human_pause(200, 420)
    if submit_loc is not None:
        submit_loc.click()
    else:
        loc.press("Enter")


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
) -> Optional[RebindResult]:
    """完成一轮 auth.openai.com 身份认证（用于首次登录及换绑 401 重鉴权）。

    成功回到 chatgpt.com 已登录态时返回 None；遇到任何硬拦截或错误返回终态 RebindResult。
    """
    password_submitted = False
    totp_submitted = 0
    totp_interactive_retries = 0
    last_totp_code = ""
    login_btn_clicked = False
    email_submitted_on_home = False
    email_submitted_in_auth = False
    stagnant_since: Optional[float] = None
    last_logged_state = ""

    while time.monotonic() < deadline:
        if is_cancelled():
            return RebindResult(
                success=False,
                stage=round_label,
                message="任务已取消",
                error_code=ERR_CANCELLED,
                reauth_triggered=reauth_triggered,
                duration_sec=time.monotonic() - started_at,
            )

        state, body_text = _inspect_page_state(page)
        low_body = body_text.lower()
        if state != last_logged_state:
            logger.info("[%s] 当前页面状态=%s url=%s", round_label, state, getattr(page, "url", ""))
            last_logged_state = state
            if state == "auth_redirecting" and (email_submitted_on_home or email_submitted_in_auth or password_submitted):
                on_progress(round_label, "正在跳转 OpenAI 安全认证页（视节点速度可能需要 10~60 秒，请耐心等待）…")
            is_stagnant_state = state in ("auth_unknown", "unknown") or (
                state == "chatgpt_logged_out" and email_submitted_on_home
            )
            stagnant_since = time.monotonic() if is_stagnant_state else None
        elif stagnant_since is not None and (time.monotonic() - stagnant_since) > 35.0:
            shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_stagnant_{state}", max_files=max_screenshots)
            return RebindResult(
                success=False,
                stage=round_label,
                message=f"页面长时间停留在未预期状态（{state}），已保存现场截图停止等待（卡密未消耗）。",
                error_code=ERR_TASK_TIMEOUT,
                reauth_triggered=reauth_triggered,
                screenshot_path=shot,
                duration_sec=time.monotonic() - started_at,
            )

        if state == "chatgpt_logged_out":
            # 统一在状态机内处理首页点击“登录”与弹窗提交邮箱，彻底消除慢网速加载竞态
            email_input = _first_visible(
                page,
                (
                    '[role="dialog"] input[type="email"]',
                    '[role="dialog"] input[name="email"]',
                    '[role="dialog"] input[placeholder*="电子邮箱"]',
                    '[role="dialog"] input[placeholder*="电子邮件"]',
                    '[role="dialog"] input[placeholder*="Email"]',
                ),
                timeout_ms=350,
            )
            if email_input is not None and not email_submitted_on_home:
                on_progress(round_label, "正在提交原账号邮箱…")
                dlg = page.locator('[role="dialog"]').last
                submit_btn = _find_primary_submit(dlg) if dlg.is_visible(timeout=200) else _find_primary_submit(page)
                _fill_and_submit(email_input, payload.old_email, submit_btn)
                email_submitted_on_home = True
                stagnant_since = time.monotonic()
                _human_pause(1200, 1800)
                continue
            if not login_btn_clicked:
                login_btn = _first_visible(
                    page,
                    (
                        '[data-testid="login-button"]',
                        'button:text-is("登录")',
                        'button:text-is("Log in")',
                        'button:has-text("登录")',
                        'button:has-text("Log in")',
                    ),
                    timeout_ms=600,
                )
                if login_btn is not None:
                    login_btn.click()
                    login_btn_clicked = True
                    _human_pause(700, 1100)
                    continue
            _human_pause(600, 900)
            continue

        if state in ("chatgpt_logged_in", "chatgpt_settings_account", "verify_email_modal", "edit_email_modal"):
            # 防过渡态误判：确认短暂停顿后仍稳定停留在已登录 ChatGPT 主域
            _human_pause(900, 1200)
            recheck_state, _ = _inspect_page_state(page)
            if recheck_state in ("chatgpt_logged_in", "chatgpt_settings_account", "verify_email_modal", "edit_email_modal"):
                return None
            continue

        if state == "cloudflare":
            shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_cloudflare", max_files=max_screenshots)
            return RebindResult(
                success=False,
                stage=round_label,
                message="认证页触发 Cloudflare 人机安全验证，已主动停止（卡密未消耗），请更换干净代理节点或稍后重试。",
                error_code=ERR_CLOUDFLARE_BLOCKED,
                cloudflare_hit=True,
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
                reauth_triggered=reauth_triggered,
                screenshot_path=shot,
                duration_sec=time.monotonic() - started_at,
            )

        if state == "auth_email_entry":
            if not email_submitted_in_auth:
                on_progress(round_label, "正在认证页提交原账号邮箱…")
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
                    _fill_and_submit(email_input, payload.old_email, _find_primary_submit(page))
                    email_submitted_in_auth = True
                    _human_pause(900, 1400)
                    continue
            _human_pause(600, 900)
            continue

        if state == "auth_email_code_with_password_link":
            if password_submitted:
                shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_old_email_after_pwd", max_files=max_screenshots)
                return RebindResult(
                    success=False,
                    stage=round_label,
                    message="输完密码后官方仍强弹原邮箱验证码，当前账号或节点被原邮风控锁死（卡密未消耗）。",
                    error_code=ERR_OLD_EMAIL_LOCKED,
                    reauth_triggered=reauth_triggered,
                    old_email_locked=True,
                    screenshot_path=shot,
                    duration_sec=time.monotonic() - started_at,
                )
            on_progress(round_label, "官方默认弹出旧邮箱验证，正在自动切换“使用密码继续”…")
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
                pwd_link.click()
                _human_pause(900, 1400)
                continue
            _human_pause(500, 800)
            continue

        if state == "auth_email_code_locked":
            # 二次确认：避开“使用密码继续”延迟渲染瞬间，确保真的无密码绕行口才判锁死
            _human_pause(1100, 1500)
            recheck_state, _ = _inspect_page_state(page)
            if recheck_state != "auth_email_code_locked":
                continue
            shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_old_email_locked", max_files=max_screenshots)
            return RebindResult(
                success=False,
                stage=round_label,
                message="官方强制要求输入原邮箱验证码且无密码/2FA 替代入口，当前账号或代理触发原邮风控（卡密未消耗）。",
                error_code=ERR_OLD_EMAIL_LOCKED,
                reauth_triggered=reauth_triggered,
                old_email_locked=True,
                screenshot_path=shot,
                duration_sec=time.monotonic() - started_at,
            )

        if state == "auth_password":
            if password_submitted and any(h in low_body for h in _WRONG_PASSWORD_HINTS):
                shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_wrong_pwd", max_files=max_screenshots)
                return RebindResult(
                    success=False,
                    stage=round_label,
                    message="原账号密码不正确，请核对后重试（卡密未消耗）。",
                    error_code=ERR_WRONG_PASSWORD,
                    reauth_triggered=reauth_triggered,
                    screenshot_path=shot,
                    duration_sec=time.monotonic() - started_at,
                )
            if not password_submitted:
                on_progress(round_label, "正在自动填入原账号密码…")
                pwd_input = _first_visible(page, ('input[type="password"]',), timeout_ms=1000)
                if pwd_input is not None:
                    _fill_and_submit(pwd_input, payload.password, _find_primary_submit(page))
                    password_submitted = True
                    _human_pause(1200, 1800)
                    continue
            _human_pause(600, 900)
            continue

        if state == "auth_2fa":
            has_2fa_err = any(h in low_body for h in _WRONG_2FA_HINTS)
            if totp_submitted >= 1 and not has_2fa_err:
                # 首次提交已发出且未报错，静候官方完成 MFA 校验并跳转回 chatgpt.com，严禁重复点击已提交中的输入框
                _human_pause(700, 1000)
                continue

            current_secret = str(totp_state.get("secret") or "").strip()
            need_prompt_user = False
            prompt_reason = ""

            if totp_submitted >= 1 and has_2fa_err:
                need_prompt_user = True
                prompt_reason = (
                    f"刚才提交的 2FA 验证码未通过校验（剩余 {MAX_2FA_INTERACTIVE_RETRIES - totp_interactive_retries} 次机会），"
                    "请核对后重新输入 32 位 2FA 密钥或最新 6 位动态验证码。"
                )
            elif not current_secret:
                need_prompt_user = True
                prompt_reason = "该账号已开启 2FA 双重验证，请在下方补充输入 32 位 2FA 密钥或当前 6 位动态验证码。"

            if need_prompt_user:
                if wait_totp is None or totp_interactive_retries >= MAX_2FA_INTERACTIVE_RETRIES:
                    shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_wrong_2fa", max_files=max_screenshots)
                    msg = (
                        "该账号已开启 2FA 双重验证，请补充填写 2FA 密钥后重试（卡密未消耗）。"
                        if not current_secret
                        else "2FA 动态验证码连续未通过校验，请核对 2FA 密钥后重试（卡密未消耗）。"
                    )
                    return RebindResult(
                        success=False,
                        stage=round_label,
                        message=msg,
                        error_code=ERR_WRONG_2FA,
                        reauth_triggered=reauth_triggered,
                        screenshot_path=shot,
                        duration_sec=time.monotonic() - started_at,
                    )

                totp_interactive_retries += 1
                totp_dl = time.time() + max(30.0, float(totp_timeout_sec))
                supplied = wait_totp(prompt_reason, totp_dl)
                if is_cancelled():
                    return RebindResult(
                        success=False,
                        stage=round_label,
                        message="任务已取消（卡密未消耗）。",
                        error_code=ERR_CANCELLED,
                        reauth_triggered=reauth_triggered,
                        duration_sec=time.monotonic() - started_at,
                    )
                if not supplied:
                    shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_2fa_timeout", max_files=max_screenshots)
                    return RebindResult(
                        success=False,
                        stage=round_label,
                        message="等待补充/重填 2FA 超时，浏览器已自动关闭释放（卡密未消耗）。",
                        error_code=ERR_WRONG_2FA,
                        reauth_triggered=reauth_triggered,
                        screenshot_path=shot,
                        duration_sec=time.monotonic() - started_at,
                    )
                totp_state["secret"] = supplied.strip()
                current_secret = totp_state["secret"]
                # 延长总任务截止时间，避免用户思考输入 2FA 挤占后续步骤时间
                deadline = max(deadline, time.monotonic() + 120.0)

            on_progress(round_label, "正在自动计算并提交 2FA 身份验证器验证码…")
            try:
                code, is_direct = resolve_totp_code(current_secret, min_remaining_sec=6.0)
            except ValueError as exc:
                totp_state["secret"] = ""
                if wait_totp is not None and totp_interactive_retries < MAX_2FA_INTERACTIVE_RETRIES:
                    continue
                return RebindResult(
                    success=False,
                    stage=round_label,
                    message=f"2FA 密钥格式无效：{exc}（卡密未消耗）。",
                    error_code=ERR_WRONG_2FA,
                    reauth_triggered=reauth_triggered,
                    duration_sec=time.monotonic() - started_at,
                )
            # 若用户直接传的 6 位码与刚失败的码完全一致，强制重新让用户提供新码
            if is_direct and has_2fa_err and code == last_totp_code:
                totp_state["secret"] = ""
                continue

            code_input = _first_visible(
                page,
                (
                    'input[name="code"]',
                    'input[autocomplete="one-time-code"]',
                    'input[inputmode="numeric"]',
                    'input[type="text"]',
                ),
                timeout_ms=1000,
            )
            if code_input is not None:
                try:
                    if not code_input.is_disabled():
                        _fill_and_submit(code_input, code, _find_primary_submit(page))
                        totp_submitted += 1
                        last_totp_code = code
                        # 直接 6 位动态码一次用完即失效，若后续需要重验则重新向用户索取
                        if is_direct:
                            totp_state["secret"] = ""
                        _human_pause(1600, 2200)
                        continue
                except Exception:
                    # 提交瞬间页面已开始跳转导致元素卸载属于正常现象，进入下一轮状态检查
                    _human_pause(700, 1000)
                    continue
            _human_pause(700, 1000)
            continue

        _human_pause(600, 1000)

    shot = _save_debug_screenshot(page, screenshot_dir, f"{round_label}_timeout", max_files=max_screenshots)
    return RebindResult(
        success=False,
        stage=round_label,
        message="登录验证步骤等待超时，请检查代理连通性后重试（卡密未消耗）。",
        error_code=ERR_TASK_TIMEOUT,
        reauth_triggered=reauth_triggered,
        screenshot_path=shot,
        duration_sec=time.monotonic() - started_at,
    )


def _inspect_logged_in_account(page: Any) -> dict[str, Any]:
    """在已登录 chatgpt.com 会话内顺手做一次 0.3 秒只读体检（零额外跳转、不触碰 auth.openai.com）。"""
    try:
        info = page.evaluate(
            """async () => {
                const sResp = await fetch('/api/auth/session', { credentials: 'include' });
                if (!sResp.ok) return { ok: false };
                const s = await sResp.json();
                const out = {
                    ok: true,
                    auth_provider: (s && s.authProvider) || '',
                    plan_type: (s && s.account && s.account.planType) || '',
                    structure: (s && s.account && s.account.structure) || '',
                    mfa: Boolean(s && s.user && s.user.mfa),
                    is_deactivated: false,
                    has_personal: ((s && s.account && s.account.structure) || '') === 'personal',
                    sub_expires: '',
                };
                if (s && s.accessToken) {
                    const cResp = await fetch('/backend-api/accounts/check/v4-2023-04-27', {
                        headers: { Authorization: 'Bearer ' + s.accessToken }
                    });
                    if (cResp.ok) {
                        const cj = await cResp.json();
                        const accounts = Object.values((cj && cj.accounts) || {});
                        for (const item of accounts) {
                            const acc = item && item.account;
                            const ent = item && item.entitlement;
                            if (!acc) continue;
                            if (acc.structure === 'personal') out.has_personal = true;
                            if (acc.is_deactivated) out.is_deactivated = true;
                            if (ent && ent.expires_at && !out.sub_expires) out.sub_expires = String(ent.expires_at);
                        }
                    }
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
    if status_code >= 400 and status_code != 401:
        return False, f"官方拒绝该目标邮箱（HTTP {status_code}），请确认该邮箱从未注册或注销过 OpenAI", False

    # 检查弹窗内是否出现同步报错提示
    dlg_text = _inspect_dialog_text(page).lower()
    if any(h in dlg_text for h in _NEW_EMAIL_ERROR_HINTS):
        return False, "官方提示该新邮箱不可用（可能已注册、已注销或触发频率限制），请更换全新邮箱重试", False

    return True, "", False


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
    task_timeout_sec: float = 420.0,
    on_progress: Optional[ProgressCallback] = None,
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

    profile_dir = get_account_profile_dir(payload.old_email, profile_base_dir)
    os.makedirs(profile_dir, exist_ok=True)
    logger.info(
        "[开始] 自动换绑 old=%s -> new=%s dir=%s headless=%s proxy=%s",
        mask_email(payload.old_email),
        mask_email(payload.new_email),
        profile_dir,
        headless,
        "set" if proxy else "direct",
    )

    def _with_profile(res: RebindResult) -> RebindResult:
        if res.profile_dir:
            return res
        return RebindResult(
            success=res.success,
            stage=res.stage,
            message=res.message,
            error_code=res.error_code,
            cloudflare_hit=res.cloudflare_hit,
            reauth_triggered=res.reauth_triggered,
            old_email_locked=res.old_email_locked,
            profile_dir=profile_dir,
            screenshot_path=res.screenshot_path,
            duration_sec=res.duration_sec,
            extra=res.extra,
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

                    # ---------------- 第 1~2 阶段：打开首页并由统一状态机完成全自动登录（含慢网等待/密码/2FA） ----------------
                    progress("login", "正在打开 ChatGPT 登录页面…")
                    page.goto(CHATGPT_HOME_URL, wait_until="domcontentloaded")
                    _human_pause(800, 1200)

                    auth_err = _run_auth_round(
                        page,
                        payload,
                        totp_state=totp_state,
                        deadline=deadline,
                        round_label="login",
                        totp_timeout_sec=totp_timeout_sec,
                        on_progress=progress,
                        wait_totp=wait_totp,
                        is_cancelled=cancelled,
                        screenshot_dir=screenshot_dir,
                        max_screenshots=max_screenshots,
                        started_at=started_at,
                        reauth_triggered=False,
                    )
                    if auth_err is not None:
                        return _with_profile(auth_err)

                    # ---------------- 第 2.5 阶段：登录后 0.3 秒只读体检（早发现不支持类型，零额外风控） ----------------
                    health = _inspect_logged_in_account(page)
                    if health.get("ok"):
                        logger.info(
                            "[体检] plan=%s structure=%s auth=%s mfa=%s sub_expires=%s",
                            health.get("plan_type") or "-",
                            health.get("structure") or "-",
                            health.get("auth_provider") or "-",
                            health.get("mfa"),
                            health.get("sub_expires") or "-",
                        )
                        if health.get("is_deactivated"):
                            return _with_profile(
                                RebindResult(
                                    success=False,
                                    stage="open_settings",
                                    message="检测到原账号已处于停用状态，无法换绑邮箱（卡密未消耗）。",
                                    error_code=ERR_ACCOUNT_UNAVAILABLE,
                                    duration_sec=time.monotonic() - started_at,
                                )
                            )
                        structure = str(health.get("structure") or "").lower()
                        if structure and structure != "personal" and not health.get("has_personal"):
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
                    page.goto(CHATGPT_ACCOUNT_URL, wait_until="domcontentloaded")
                    _human_pause(1400, 2000)

                    state, _ = _inspect_page_state(page)
                    if state == "cloudflare":
                        shot = _save_debug_screenshot(page, screenshot_dir, "settings_cloudflare", max_files=max_screenshots)
                        return _with_profile(
                            RebindResult(
                                success=False,
                                stage="open_settings",
                                message="进入账户设置时触发 Cloudflare 人机验证，请更换代理后重试（卡密未消耗）。",
                                error_code=ERR_CLOUDFLARE_BLOCKED,
                                cloudflare_hit=True,
                                screenshot_path=shot,
                                duration_sec=time.monotonic() - started_at,
                            )
                        )

                    progress("send_email_code", f"正在向目标新邮箱 {payload.new_email} 发起验证邮件…")
                    ok, err_msg, hit_401 = _submit_new_email_in_modal(page, payload.new_email)
                    if not ok:
                        shot = _save_debug_screenshot(page, screenshot_dir, "begin_rejected", max_files=max_screenshots)
                        err_code = ERR_EMAIL_EDIT_UNAVAILABLE if "按钮" in err_msg else ERR_NEW_EMAIL_REJECTED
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
                            shot = _save_debug_screenshot(page, screenshot_dir, "reauth_cloudflare", max_files=max_screenshots)
                            return _with_profile(
                                RebindResult(
                                    success=False,
                                    stage="reauth",
                                    message="换绑二次确认时触发 Cloudflare 人机验证，请更换代理后重试（卡密未消耗）。",
                                    error_code=ERR_CLOUDFLARE_BLOCKED,
                                    cloudflare_hit=True,
                                    reauth_triggered=True,
                                    screenshot_path=shot,
                                    duration_sec=time.monotonic() - started_at,
                                )
                            )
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
                            )
                            if reauth_err is not None:
                                return _with_profile(reauth_err)
                            # 重验完成后刷新等待窗口（避免重验本身耗尽 20s 窗口），并直接检查是否已自动发码或报错
                            settle_until = min(deadline, time.monotonic() + 15.0)
                            hit_401 = False
                            _human_pause(1800, 2600)
                            state_after, _ = _inspect_page_state(page)
                            if state_after == "verify_email_modal":
                                verify_modal_ready = True
                                break
                            dlg_after = _inspect_dialog_text(page).lower()
                            if any(h in dlg_after for h in _NEW_EMAIL_ERROR_HINTS):
                                shot = _save_debug_screenshot(page, screenshot_dir, "new_email_rejected_after_reauth", max_files=max_screenshots)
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
                            # 若尚未自动弹出，趁新鲜登录态再点一次发起换绑
                            if "/settings/account" not in str(page.url).lower():
                                page.goto(CHATGPT_ACCOUNT_URL, wait_until="domcontentloaded")
                                _human_pause(1000, 1500)
                            ok2, err_msg2, _ = _submit_new_email_in_modal(page, payload.new_email)
                            if not ok2:
                                shot = _save_debug_screenshot(page, screenshot_dir, "begin_retry_failed", max_files=max_screenshots)
                                return _with_profile(
                                    RebindResult(
                                        success=False,
                                        stage="send_email_code",
                                        message=f"{err_msg2}（卡密未消耗）。",
                                        error_code=ERR_NEW_EMAIL_REJECTED,
                                        reauth_triggered=reauth_triggered,
                                        screenshot_path=shot,
                                        duration_sec=time.monotonic() - started_at,
                                    )
                                )
                            settle_until = min(deadline, time.monotonic() + 15.0)
                            _human_pause(1000, 1500)
                            continue

                        dlg_text = _inspect_dialog_text(page).lower()
                        if any(h in dlg_text for h in _NEW_EMAIL_ERROR_HINTS):
                            shot = _save_debug_screenshot(page, screenshot_dir, "new_email_rejected", max_files=max_screenshots)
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
                        verify_resp: dict[str, Any] = {"status": 0, "body": ""}

                        def _on_verify_resp(resp: Any) -> None:
                            try:
                                if "/accounts/change_email/verify" in str(resp.url):
                                    verify_resp["status"] = int(resp.status)
                                    try:
                                        verify_resp["body"] = str(resp.text()[:300])
                                    except Exception:
                                        pass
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
                            # 等待验证接口返回或自动退出跳回首页
                            wait_until = time.monotonic() + 12.0
                            while time.monotonic() < wait_until:
                                if verify_resp["status"] != 0:
                                    break
                                cur_state, cur_body = _inspect_page_state(page)
                                if cur_state == "chatgpt_logged_out" or "电子邮箱已验证" in cur_body or "email verified" in cur_body.lower():
                                    break
                                _human_pause(350, 500)
                        finally:
                            try:
                                page.remove_listener("response", _on_verify_resp)
                            except Exception:
                                pass

                        v_status = int(verify_resp["status"])
                        cur_state, cur_body = _inspect_page_state(page)
                        low_body = cur_body.lower()
                        verified_ok = (
                            (200 <= v_status < 300)
                            or cur_state == "chatgpt_logged_out"
                            or "电子邮箱已验证" in cur_body
                            or "email verified" in low_body
                        )
                        if verified_ok:
                            logger.info(
                                "[成功] 换绑完成 new=%s reauth=%s dir=%s duration=%.1fs",
                                mask_email(payload.new_email),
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

                        # 验证码不对：允许在同会话内重填
                        dlg_text = _inspect_dialog_text(page).lower()
                        if attempt < MAX_EMAIL_CODE_RETRIES and (
                            v_status in (400, 401, 422) or any(h in dlg_text for h in _EMAIL_CODE_ERROR_HINTS)
                        ):
                            feedback(f"验证码未通过（第 {attempt}/{MAX_EMAIL_CODE_RETRIES} 次），请核对新邮箱最新 6 位数字后重新提交。")
                            continue

                        shot = _save_debug_screenshot(page, screenshot_dir, "verify_failed", max_files=max_screenshots)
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
