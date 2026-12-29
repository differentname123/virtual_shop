"""Compose logged-in Chrome profile probing with short-link SMS parsing.

Single responsibility: given an already logged-in Chrome ``profile_dir`` (produced by
Step-1 login or any existing Google profile), obtain the Antigravity verification short
link via ``tools.antigravity_verify_link.get_antigravity_verify_link`` and parse it into
``(recipient, body)`` + US target compatibility via ``extractor`` & ``parser``.

Deliberately decoupled from both login (Step 1) and paid SMS dispatch (TextVerified):
- Login stays in ``web_server`` / ``google_login``.
- Short-link extraction stays in ``extractor.py``.
- Outbound SMS sending stays in ``textverified_sender.py``.

Direct run:
    Edit ``PROFILE_DIR`` below and run ``python tools/google_qr_sms/profile_sms.py``
    (or pass a directory path as the first argument).
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from pathlib import Path
import sys
from typing import Any, Awaitable, Callable, Dict, Optional

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.google_qr_sms.extractor import (
    ExtractResult,
    SmsExtractionError,
    extract_sms,
    extract_sms_sync,
)
from tools.google_qr_sms.parser import classify_sms_target

DEFAULT_US_PROXY_URL = "http://127.0.0.1:7891"

# Statuses where Google confirms no QR/SMS verification is needed.
_NO_VERIFY_STATUSES = frozenset({"no_verification_needed", "already_verified"})


@dataclass(frozen=True)
class ProfileSmsResult:
    """Structured output for logged-in profile -> short link -> parsed SMS instruction."""

    ok: bool
    status: str
    # sms_ready | face_verify_available | no_verification_needed | already_verified |
    # not_logged_in | oauth_2fa_required | oauth_reauth_required | forbidden |
    # qr_failed | parse_failed | invalid_profile | error
    profile_dir: str
    email: str = ""
    logged_in: Optional[bool] = None
    short_url: str = ""
    qr_url: str = ""
    qr_image: str = ""
    screenshot: str = ""
    recipient: str = ""
    body: str = ""
    source: str = ""
    final_url: str = ""
    target_kind: str = ""
    textverified_compatible: bool = False
    send_to: str = ""
    target_hint: str = ""
    message: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)


def validate_profile_dir(profile_dir: str | Path) -> tuple[Optional[Path], str]:
    """Fail-Closed precheck before launching Chrome on a profile directory."""
    raw = str(profile_dir or "").strip().strip("\"'").strip()
    if not raw:
        return None, "Chrome 登录目录路径为空"
    path = Path(raw).expanduser()
    if not path.exists():
        return None, f"Chrome 登录目录不存在：{path}"
    if not path.is_dir():
        return None, f"指定路径不是文件夹：{path}"
    has_chrome_profile = (path / "Default").is_dir() or any(
        child.is_dir() and child.name.startswith("Profile ")
        for child in path.iterdir()
    )
    if not has_chrome_profile:
        return None, f"目录中缺少 Default/ 或 Profile */，不像已登录的 Chrome 目录：{path}"
    return path, ""


def _default_probe_profile(
    profile_dir: Path,
    *,
    proxy: Optional[str],
    headless: bool,
    save_qr_image: bool,
    save_error_screenshot: bool,
    timeout_sec: float,
    stop_on_face_option: bool = False,
    refresh_token: str = "",
) -> Dict[str, Any]:
    """Delegate directly to the proven ``tools.antigravity_verify_link`` baseline."""
    from tools.antigravity_verify_link import get_antigravity_verify_link

    return get_antigravity_verify_link(
        profile_dir,
        refresh_token=refresh_token,
        proxy=proxy,
        headless=headless,
        fetch_qr_link=True,
        save_qr_image=save_qr_image,
        save_error_screenshot=save_error_screenshot,
        wait_for_verify_sec=0,
        timeout_sec=timeout_sec,
        stop_on_face_option=stop_on_face_option,
    )


def _interpret_probe(
    profile_path: Path,
    probe: Dict[str, Any],
) -> tuple[Optional[ProfileSmsResult], str]:
    """Inspect ``get_antigravity_verify_link`` output.

    Returns ``(terminal_result, verify_link)``:
    - When ``terminal_result`` is not None, caller should return it immediately without parsing.
    - Otherwise ``verify_link`` is the short/QR URL ready for ``extract_sms``.
    """
    if not isinstance(probe, dict):
        return (
            ProfileSmsResult(
                ok=False,
                status="error",
                profile_dir=str(profile_path),
                message="短链探测模块返回格式异常",
            ),
            "",
        )

    probe_status = str(probe.get("status") or "error").strip()
    email = str(probe.get("email") or "").strip()
    logged_in = probe.get("logged_in")
    short_url = str(probe.get("short_url") or "").strip()
    qr_url = str(probe.get("qr_url") or "").strip()
    qr_image = str(probe.get("qr_image") or "").strip()
    screenshot = str(probe.get("screenshot") or "").strip()
    message = str(probe.get("message") or "").strip()

    if probe_status in _NO_VERIFY_STATUSES:
        return (
            ProfileSmsResult(
                ok=True,
                status=probe_status,
                profile_dir=str(profile_path),
                email=email,
                logged_in=logged_in,
                short_url=short_url,
                qr_url=qr_url,
                qr_image=qr_image,
                screenshot=screenshot,
                message=message or "账号状态正常，无需获取验证短链",
            ),
            "",
        )

    verify_link = short_url or qr_url
    if probe_status != "qr_ready" or not verify_link:
        return (
            ProfileSmsResult(
                ok=False,
                status=probe_status if probe_status != "qr_ready" else "qr_failed",
                profile_dir=str(profile_path),
                email=email,
                logged_in=logged_in,
                short_url=short_url,
                qr_url=qr_url,
                qr_image=qr_image,
                screenshot=screenshot,
                message=message or "未能从已登录目录获取到可用的手机验证短链",
            ),
            "",
        )

    return None, verify_link


def _build_sms_ready_result(
    profile_path: Path,
    probe: Dict[str, Any],
    verify_link: str,
    extracted: ExtractResult,
) -> ProfileSmsResult:
    target = classify_sms_target(extracted.recipient)
    short_url = str(probe.get("short_url") or "").strip() or verify_link
    return ProfileSmsResult(
        ok=True,
        status="sms_ready",
        profile_dir=str(profile_path),
        email=str(probe.get("email") or "").strip(),
        logged_in=probe.get("logged_in"),
        short_url=short_url,
        qr_url=str(probe.get("qr_url") or "").strip(),
        qr_image=str(probe.get("qr_image") or "").strip(),
        screenshot=str(probe.get("screenshot") or "").strip(),
        recipient=extracted.recipient,
        body=extracted.body,
        source=extracted.source,
        final_url=extracted.final_url,
        target_kind=target.kind,
        textverified_compatible=target.textverified_compatible,
        send_to=target.send_to,
        target_hint=target.hint,
        message="已从登录目录获取短链并解析出收信号码与短信正文",
    )


def _build_parse_failed_result(
    profile_path: Path,
    probe: Dict[str, Any],
    verify_link: str,
    exc: SmsExtractionError,
) -> ProfileSmsResult:
    short_url = str(probe.get("short_url") or "").strip() or verify_link
    return ProfileSmsResult(
        ok=False,
        status="parse_failed",
        profile_dir=str(profile_path),
        email=str(probe.get("email") or "").strip(),
        logged_in=probe.get("logged_in"),
        short_url=short_url,
        qr_url=str(probe.get("qr_url") or "").strip(),
        qr_image=str(probe.get("qr_image") or "").strip(),
        screenshot=str(probe.get("screenshot") or "").strip(),
        final_url=exc.final_url,
        message=f"已拿到短链 {short_url}，但解析收信号码/正文失败：{exc.message}",
    )


def fetch_and_parse_from_profile(
    profile_dir: str | Path,
    *,
    refresh_token: str = "",
    proxy: Optional[str] = DEFAULT_US_PROXY_URL,
    headless: bool = True,
    device: str = "iphone",
    probe_timeout_sec: float = 30.0,
    extract_timeout_sec: float = 60.0,
    save_qr_image: bool = False,
    save_error_screenshot: bool = True,
    stop_on_face_option: bool = False,
    debug: bool = False,
    probe_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    extract_fn: Optional[Callable[..., ExtractResult]] = None,
) -> ProfileSmsResult:
    """Synchronously fetch the verification short link from ``profile_dir`` and parse SMS fields."""
    profile_path, bad_reason = validate_profile_dir(profile_dir)
    if profile_path is None:
        return ProfileSmsResult(
            ok=False,
            status="invalid_profile",
            profile_dir=str(profile_dir or ""),
            message=bad_reason,
        )

    active_probe = probe_fn or _default_probe_profile
    try:
        probe_kwargs: Dict[str, Any] = {
            "proxy": proxy,
            "headless": headless,
            "save_qr_image": save_qr_image,
            "save_error_screenshot": save_error_screenshot,
            "timeout_sec": probe_timeout_sec,
        }
        if stop_on_face_option:
            probe_kwargs["stop_on_face_option"] = True
        if str(refresh_token or "").strip():
            probe_kwargs["refresh_token"] = str(refresh_token).strip()
        probe = active_probe(profile_path, **probe_kwargs)
    except Exception as exc:
        return ProfileSmsResult(
            ok=False,
            status="error",
            profile_dir=str(profile_path),
            message=f"探测登录目录获取短链异常：{type(exc).__name__}: {exc}",
        )

    terminal, verify_link = _interpret_probe(profile_path, probe)
    if terminal is not None:
        return terminal

    active_extract = extract_fn or extract_sms_sync
    try:
        extracted = active_extract(
            verify_link,
            proxy=proxy,
            device=device,
            timeout=extract_timeout_sec,
            headless=headless,
            debug=debug,
        )
    except SmsExtractionError as exc:
        return _build_parse_failed_result(profile_path, probe, verify_link, exc)

    return _build_sms_ready_result(profile_path, probe, verify_link, extracted)


async def fetch_and_parse_from_profile_async(
    profile_dir: str | Path,
    *,
    refresh_token: str = "",
    proxy: Optional[str] = DEFAULT_US_PROXY_URL,
    headless: bool = True,
    device: str = "iphone",
    probe_timeout_sec: float = 30.0,
    extract_timeout_sec: float = 60.0,
    save_qr_image: bool = False,
    save_error_screenshot: bool = True,
    stop_on_face_option: bool = False,
    debug: bool = False,
    probe_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    extract_fn: Optional[Callable[..., Awaitable[ExtractResult]]] = None,
) -> ProfileSmsResult:
    """Async version safe for FastAPI: runs sync Playwright probe in a worker thread, then awaits ``extract_sms``."""
    profile_path, bad_reason = validate_profile_dir(profile_dir)
    if profile_path is None:
        return ProfileSmsResult(
            ok=False,
            status="invalid_profile",
            profile_dir=str(profile_dir or ""),
            message=bad_reason,
        )

    active_probe = probe_fn or _default_probe_profile
    try:
        probe_kwargs: Dict[str, Any] = {
            "proxy": proxy,
            "headless": headless,
            "save_qr_image": save_qr_image,
            "save_error_screenshot": save_error_screenshot,
            "timeout_sec": probe_timeout_sec,
        }
        if stop_on_face_option:
            probe_kwargs["stop_on_face_option"] = True
        if str(refresh_token or "").strip():
            probe_kwargs["refresh_token"] = str(refresh_token).strip()
        probe = await asyncio.to_thread(
            active_probe,
            profile_path,
            **probe_kwargs,
        )
    except Exception as exc:
        return ProfileSmsResult(
            ok=False,
            status="error",
            profile_dir=str(profile_path),
            message=f"探测登录目录获取短链异常：{type(exc).__name__}: {exc}",
        )

    terminal, verify_link = _interpret_probe(profile_path, probe)
    if terminal is not None:
        return terminal

    active_extract = extract_fn or extract_sms
    try:
        extracted = await active_extract(
            verify_link,
            proxy=proxy,
            device=device,
            timeout=extract_timeout_sec,
            headless=headless,
            debug=debug,
        )
    except SmsExtractionError as exc:
        return _build_parse_failed_result(profile_path, probe, verify_link, exc)

    return _build_sms_ready_result(profile_path, probe, verify_link, extracted)


# ==================== 直接改这里路径即可一键运行测试 ====================
# 填入任意已登录的 Chrome 目录即可（客户经 gemini.easyeverything.cn 登录后保存在 W:\temp\google_checkin_accounts\<邮箱目录>）
PROFILE_DIR = r"W:\temp\google_checkin_accounts\gintytenneyogi_gmail_com"
PROXY: Optional[str] = DEFAULT_US_PROXY_URL  # 默认 http://127.0.0.1:7891
HEADLESS = True
DEBUG = False
# =========================================================================


def _main() -> None:
    target_dir = sys.argv[1] if len(sys.argv) > 1 else PROFILE_DIR
    res = fetch_and_parse_from_profile(
        target_dir,
        proxy=PROXY,
        headless=HEADLESS,
        debug=DEBUG,
    )
    print(f"状态: {res.status} (ok={res.ok})")
    if res.email:
        print(f"账号: {res.email}")
    print(f"说明: {res.message}")
    if res.short_url:
        print(f"验证短链: {res.short_url}")
    if res.recipient:
        print(f"收信号码: {res.recipient}")
    if res.body:
        print(f"短信正文: {res.body}")
    if res.target_hint:
        print("号码判定:", ("✅ " if res.textverified_compatible else "⚠️ ") + res.target_hint)
    if res.send_to:
        print(f"美卡发信格式 (send_to): {res.send_to}")
    if res.screenshot:
        print(f"现场截图: {res.screenshot}")
    if not res.ok:
        raise SystemExit(1)


if __name__ == "__main__":
    _main()
