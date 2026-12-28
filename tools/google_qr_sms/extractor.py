"""Minimal headless-browser extractor for Google ``g.co/verify/...`` short links.

Combines three complementary capture channels in one isolated mobile browser context:
1. ``MTflnb`` ``batchexecute`` RPC response interception (authoritative server payload).
2. CDP + Playwright route interception for ``sms:`` / ``smsto:`` / ``intent:`` navigations.
3. DOM anchor inspection for ``a[href^="sms:"]`` / ``smsto:`` / ``intent:``.

All browser/Playwright resources are deterministically released in ``finally``.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import re
import shutil
import time
from typing import Any, Awaitable, Callable
from urllib.parse import unquote, urlsplit

from .parser import (
    GOOGLE_NAV_HOSTS,
    GOOGLE_RESOURCE_SUFFIXES,
    SmsInstruction,
    SmsUriReading,
    is_google_error_page,
    is_google_verified_page,
    normalize_input,
    parse_mtflnb_response,
    parse_sms_uri,
)

# Chromium flag avoids /dev/shm crashes in constrained environments.
CHROMIUM_LAUNCH_ARGS = ["--disable-dev-shm-usage"]

# Button text patterns mirror Google's mobile devicephoneverification consent flow.
# Explicit negative filter prevents accidentally clicking "Resend" / "Cancel" or narrative text.
SMS_ACTION_RE = re.compile(
    r"发送短信|发送信息|发送验证码|傳送簡訊|發送簡訊|发送|送出|"
    r"send\s+sms|send\s+an\s+sms|send\s+text|send\s+a\s+text|"
    r"send\s+message|send\s+a\s+message|send\s+code|\bsend\b",
    re.IGNORECASE,
)
CONTINUE_ACTION_RE = re.compile(
    r"验证|驗證|继续|繼續|下一步|确认|同意|\bverify\b|\bcontinue\b|\bnext\b|\bagree\b",
    re.IGNORECASE,
)
REJECT_ACTION_RE = re.compile(
    r"重发|重新发送|重新获取|取消|返回|跳过|更改|resend|retry|again|cancel|back|skip|"
    r"[。，、；：！？,.;:!?]|我们|您的|你的|将会",
    re.IGNORECASE,
)
# Real Google action button labels are short; longer strings are explanatory paragraphs.
MAX_BUTTON_TEXT_LEN = 32

DEVICE_PROFILE_MAP = {
    "iphone": "iPhone 14",
    "android": "Pixel 7",
}


class SmsExtractionError(RuntimeError):
    """Explicit Fail-Closed error with machine-readable error ``code``."""

    def __init__(self, code: str, message: str, *, partial_recipient: str | None = None, final_url: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.partial_recipient = partial_recipient
        self.final_url = final_url


@dataclass(frozen=True)
class ExtractResult:
    """Structured extraction output."""

    recipient: str
    body: str
    source: str
    input_url: str
    final_url: str
    raw_uri: str | None = None
    keep_alive_state: str | None = None  # "verified" | "expired" | "timeout" | "interrupted" | None


def resolve_proxy_url(explicit_proxy: str | None = None) -> str | None:
    """Resolve proxy URL from explicit arg or standard environment variables."""
    candidates = [explicit_proxy] if explicit_proxy else [
        os.getenv("PROXY_URL", ""),
        os.getenv("HTTPS_PROXY", ""),
        os.getenv("https_proxy", ""),
        os.getenv("HTTP_PROXY", ""),
        os.getenv("http_proxy", ""),
    ]
    for raw in candidates:
        if not raw:
            continue
        cleaned = raw.strip()
        if cleaned.lower().startswith(("http://", "https://", "socks5://", "socks5h://")):
            return cleaned
    return None


def build_playwright_proxy(proxy_url: str | None) -> dict[str, str] | None:
    """Convert a proxy URL (including optional user:pass@ credentials) into Playwright's proxy dict."""
    if not proxy_url:
        return None
    parts = urlsplit(proxy_url)
    if not parts.scheme or not parts.hostname:
        raise ValueError("代理地址格式无效，请使用如 http://127.0.0.1:7890 或 socks5://127.0.0.1:1080。")
    host_port = f"{parts.hostname}:{parts.port}" if parts.port else parts.hostname
    cfg: dict[str, str] = {"server": f"{parts.scheme}://{host_port}"}
    if parts.username is not None:
        cfg["username"] = unquote(parts.username)
    if parts.password is not None:
        cfg["password"] = unquote(parts.password)
    return cfg


def resolve_chromium_executable(explicit_path: str | None = None) -> str | None:
    """Auto-detect system Chrome/Edge/Brave to avoid requiring an extra browser download."""
    if explicit_path:
        return explicit_path
    env_path = os.getenv("CHROME_PATH", "").strip()
    if env_path:
        return env_path

    candidates: list[Path] = [
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        Path("/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
        Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
    ]
    for env_key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        base = os.getenv(env_key)
        if not base:
            continue
        root = Path(base)
        candidates.extend(
            [
                root / "Google" / "Chrome" / "Application" / "chrome.exe",
                root / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                root / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
            ]
        )
    for path in candidates:
        if path.is_file():
            return str(path)

    for binary in (
        "google-chrome",
        "google-chrome-stable",
        "microsoft-edge",
        "microsoft-edge-stable",
        "brave-browser",
        "chromium",
        "chromium-browser",
    ):
        found = shutil.which(binary)
        if found:
            return found
    return None


async def _launch_browser(
    playwright: Any,
    *,
    headless: bool,
    proxy_cfg: dict[str, str] | None,
    browser_path: str | None,
    debug_log: Callable[[str], None],
) -> Any:
    launch_kwargs: dict[str, Any] = {
        "headless": headless,
        "args": CHROMIUM_LAUNCH_ARGS,
    }
    if proxy_cfg:
        launch_kwargs["proxy"] = proxy_cfg
        debug_log(f"使用代理服务器: {proxy_cfg['server']}")

    explicit = browser_path or os.getenv("CHROME_PATH", "").strip() or None
    if explicit:
        if not Path(explicit).is_file():
            raise SmsExtractionError("browser_launch_failed", f"指定的浏览器路径不存在：{explicit}")
        try:
            debug_log(f"启动指定浏览器: {explicit}")
            return await playwright.chromium.launch(executable_path=explicit, **launch_kwargs)
        except Exception as exc:
            raise SmsExtractionError("browser_launch_failed", f"指定浏览器启动失败：{exc}") from exc

    detected = resolve_chromium_executable()
    if detected:
        try:
            debug_log(f"启动系统浏览器: {detected}")
            return await playwright.chromium.launch(executable_path=detected, **launch_kwargs)
        except Exception as exc:
            debug_log(f"系统浏览器启动失败，尝试 Playwright 内置 Chromium: {exc}")

    try:
        debug_log("启动 Playwright 内置 Chromium")
        return await playwright.chromium.launch(**launch_kwargs)
    except Exception as exc:
        raise SmsExtractionError(
            "browser_launch_failed",
            "未找到可用的 Chromium 内核浏览器。请安装 Chrome/Edge，或运行 `python -m playwright install chromium`。",
        ) from exc


async def _find_clickable_action(page: Any, *, prefer_sms: bool) -> tuple[Any | None, str]:
    """Select the single highest-confidence visible action control on the page."""
    pattern = SMS_ACTION_RE if prefer_sms else CONTINUE_ACTION_RE
    locator = page.locator('button:visible, [role="button"]:visible, a:visible, input[type="submit"]:visible')
    try:
        count = min(await locator.count(), 30)
    except Exception:
        return None, ""

    for idx in range(count):
        el = locator.nth(idx)
        try:
            if not await el.is_visible() or not await el.is_enabled():
                continue
            href = (await el.get_attribute("href") or "").strip().lower()
            if href.startswith(("sms:", "smsto:", "intent:")):
                continue
            text = re.sub(
                r"\s+",
                " ",
                (
                    await el.inner_text()
                    or await el.get_attribute("value")
                    or await el.get_attribute("aria-label")
                    or ""
                ),
            ).strip()
            if not text or len(text) > MAX_BUTTON_TEXT_LEN:
                continue
            if REJECT_ACTION_RE.search(text):
                continue
            if pattern.search(text):
                return el, text
        except Exception:
            continue
    return None, ""


async def _wait_keep_alive(
    page: Any,
    *,
    seconds: int,
    debug_log: Callable[[str], None],
) -> str:
    """Keep the verification page open while Google polls for the sent SMS."""
    deadline = time.monotonic() + seconds
    debug_log(f"进入保活轮询模式（最长 {seconds} 秒），等待 Google 手机端确认跳转...")
    last_url = ""
    try:
        while time.monotonic() < deadline:
            cur_url = page.url or ""
            if cur_url and cur_url != last_url:
                last_url = cur_url
                debug_log(f"手机页当前 URL: {cur_url[:140]}")
            if page.is_closed() or is_google_error_page(cur_url):
                return "expired"
            body_text = ""
            with contextlib.suppress(Exception):
                body_text = await page.locator("body").inner_text(timeout=1200)
            if is_google_verified_page(cur_url, body_text):
                debug_log("手机页已确认过验（verified），等待 2s 让最终确认请求落态...")
                # Brief grace period so Google's final acknowledgement request completes.
                await asyncio.sleep(2.0)
                return "verified"
            await asyncio.sleep(1.5)
        return "timeout"
    except asyncio.CancelledError:
        return "interrupted"


async def extract_sms(
    raw_input: str,
    *,
    proxy: str | None = None,
    device: str = "iphone",
    timeout: float = 60.0,
    headless: bool = True,
    browser_path: str | None = None,
    keep_alive_seconds: int = 0,
    finish_hold_seconds: float = 0.0,
    on_extracted: Callable[[ExtractResult], None] | None = None,
    debug: bool = False,
    _route_interceptor: Callable[[Any], Awaitable[bool]] | None = None,
) -> ExtractResult:
    """Extract ``(recipient, body)`` from a Google verification short link or SMS URI.

    Args:
        raw_input: ``g.co/verify/...``, ``accounts.google.com/devicephoneverification/...``,
            or direct ``sms:``/``smsto:``/``intent:`` URI.
        proxy: Optional proxy URL (e.g. ``http://127.0.0.1:7890`` or ``socks5://...``).
            If omitted, falls back to ``PROXY_URL`` / ``HTTPS_PROXY`` / ``HTTP_PROXY``.
        device: Mobile emulation profile: ``"iphone"`` (default) or ``"android"``.
        timeout: Maximum seconds for navigation and SMS extraction (default 35s).
        headless: Run headless Chrome (default ``True``).
        browser_path: Optional explicit path to Chrome/Edge/Chromium binary.
        keep_alive_seconds: If > 0, keep the verification page open for up to this many
            seconds after extraction so Google can observe the incoming SMS.
        on_extracted: Optional callback fired immediately once SMS instruction is captured
            (useful when ``keep_alive_seconds > 0`` so callers can print/send SMS right away).
        debug: Emit diagnostic trace lines to stderr.
        _route_interceptor: Internal test-only hook for offline Playwright regression tests.
    """
    def debug_log(msg: str) -> None:
        if debug:
            ts = datetime.now(tz=timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
            print(f"{ts} [google_qr_sms] {msg}", flush=True)

    try:
        kind, normalized = normalize_input(raw_input)
    except ValueError as exc:
        raise SmsExtractionError("invalid_input", str(exc)) from exc

    # Fast path: direct sms:/smsto:/intent: URI needs no browser at all.
    if kind == "sms_uri":
        reading = parse_sms_uri(normalized, source="direct_uri")
        if reading.instruction:
            res = ExtractResult(
                recipient=reading.instruction.recipient,
                body=reading.instruction.body,
                source=reading.instruction.source,
                input_url=normalized,
                final_url=normalized,
                raw_uri=reading.instruction.raw_uri,
            )
            if on_extracted:
                on_extracted(res)
            return res
        code = "partial_sms" if reading.partial_recipient else "invalid_input"
        raise SmsExtractionError(
            code,
            reading.issue or "无法解析短信链接。",
            partial_recipient=reading.partial_recipient,
            final_url=normalized,
        )

    device_key = device.strip().lower()
    if device_key not in DEVICE_PROFILE_MAP:
        raise SmsExtractionError("invalid_input", f"不支持的设备配置：{device}（可选：iphone / android）。")

    try:
        proxy_cfg = build_playwright_proxy(resolve_proxy_url(proxy))
    except ValueError as exc:
        raise SmsExtractionError("invalid_input", str(exc)) from exc

    try:
        from playwright.async_api import Error as PlaywrightError, async_playwright
    except ImportError as exc:
        raise SmsExtractionError(
            "missing_dependency",
            "未安装 playwright，请先执行 `pip install playwright`。",
        ) from exc

    captured: SmsInstruction | None = None
    partial_reading = SmsUriReading()
    pending_tasks: set[asyncio.Task[None]] = set()
    final_url = normalized

    def record_uri(value: str, *, source: str = "sms_uri") -> None:
        nonlocal captured, partial_reading
        if captured is not None:
            return
        if not value or not value.lower().startswith(("sms:", "smsto:", "intent:")):
            return
        reading = parse_sms_uri(value, source=source)
        if reading.instruction is not None:
            captured = reading.instruction
            debug_log(f"通过 {source} 捕获短信指令: recipient={captured.recipient}")
        elif reading.partial_recipient and not partial_reading.partial_recipient:
            partial_reading = reading
        elif reading.issue and not partial_reading.issue:
            partial_reading = reading

    def record_mtflnb(response_text: str) -> None:
        nonlocal captured
        if captured is not None:
            return
        inst = parse_mtflnb_response(response_text)
        if inst is not None:
            captured = inst
            debug_log(f"通过 MTflnb RPC 捕获短信指令: recipient={captured.recipient}")

    async def inspect_response(response: Any) -> None:
        try:
            url = response.url or ""
            if "batchexecute" not in url and "/devicephoneverification/" not in url:
                return
            if debug and "batchexecute" in url:
                debug_log(f"观测到 batchexecute 响应: status={response.status} url={url[:120]}")
            if "batchexecute" not in url:
                return
            text = await response.text()
            record_mtflnb(text)
        except Exception:
            return

    playwright = await async_playwright().start()
    browser = None
    context = None
    try:
        browser = await _launch_browser(
            playwright,
            headless=headless,
            proxy_cfg=proxy_cfg,
            browser_path=browser_path,
            debug_log=debug_log,
        )
        device_cfg = dict(playwright.devices.get(DEVICE_PROFILE_MAP[device_key], {}))
        device_cfg.pop("default_browser_type", None)
        context = await browser.new_context(**device_cfg, accept_downloads=False)
        page = await context.new_page()

        cdp = await context.new_cdp_session(page)
        await cdp.send("Network.enable")
        await cdp.send("Page.enable")
        cdp.on("Network.requestWillBeSent", lambda ev: record_uri(ev.get("request", {}).get("url", ""), source="sms_uri"))
        cdp.on("Page.frameRequestedNavigation", lambda ev: record_uri(ev.get("url", ""), source="sms_uri"))
        cdp.on("Page.windowOpen", lambda ev: record_uri(ev.get("url", ""), source="sms_uri"))

        async def route_guard(route: Any) -> None:
            target = urlsplit(route.request.url)
            scheme = target.scheme.lower()
            host = (target.hostname or "").lower().rstrip(".")
            if scheme in ("sms", "smsto", "intent"):
                record_uri(route.request.url, source="sms_uri")
                await route.abort()
                return

            # g.co/verify redirects through accounts.link.google before accounts.google.com.
            is_account_redirect = (
                host == "accounts.link.google"
                and target.port in (None, 443)
                and route.request.is_navigation_request()
                and route.request.frame == page.main_frame
            )
            allowed = scheme == "https" and (
                is_account_redirect
                or host in GOOGLE_NAV_HOSTS
                or any(host.endswith(suffix) for suffix in GOOGLE_RESOURCE_SUFFIXES)
            )
            if not allowed:
                await route.abort()
                return

            if _route_interceptor is not None and await _route_interceptor(route):
                return
            await route.continue_()

        def on_response(resp: Any) -> None:
            task = asyncio.create_task(inspect_response(resp))
            pending_tasks.add(task)
            task.add_done_callback(pending_tasks.discard)

        await context.route("**/*", route_guard)
        page.on("request", lambda req: record_uri(req.url, source="sms_uri"))
        page.on("response", on_response)
        page.on("framenavigated", lambda frame: record_uri(frame.url, source="sms_uri"))
        page.on("popup", lambda popup: record_uri(popup.url, source="sms_uri"))

        overall_deadline = time.monotonic() + max(5.0, timeout)
        load_error = ""
        response = None
        debug_log(f"正在打开验证链接: {normalized}")
        try:
            nav_timeout_ms = int(min(20.0, max(5.0, overall_deadline - time.monotonic())) * 1000)
            response = await page.goto(normalized, wait_until="domcontentloaded", timeout=nav_timeout_ms)
            with contextlib.suppress(PlaywrightError):
                await page.wait_for_load_state("networkidle", timeout=5000)
        except PlaywrightError as exc:
            load_error = f"打开验证页失败或超时：{exc}"
            debug_log(load_error)

        final_url = page.url or normalized
        debug_log(f"当前页面 URL: {final_url}")

        if is_google_error_page(final_url):
            raise SmsExtractionError(
                "expired",
                "Google 返回了验证错误/过期页，请回到原页面刷新二维码或短链接后重试。",
                final_url=final_url,
            )
        if response is not None and response.status >= 400 and captured is None:
            raise SmsExtractionError(
                "http_error",
                f"验证页返回 HTTP {response.status}，请检查链接或代理网络。",
                final_url=final_url,
            )
        if load_error and captured is None and final_url.startswith(("about:blank", "chrome-error:")):
            raise SmsExtractionError("network_error", load_error, final_url=final_url)

        sms_selector = 'a[href^="sms:" i], a[href^="smsto:" i], a[href^="intent:" i]'
        sms_links = page.locator(sms_selector)

        async def scan_dom_sms_links() -> None:
            with contextlib.suppress(Exception):
                hrefs = await sms_links.evaluate_all("els => els.map(el => el.href)")
                for href in hrefs:
                    record_uri(href, source="dom")

        # Allow at most one intermediate continue click per (url, label) to handle multi-hop flows
        # without ever double-clicking the same button on one page.
        clicked_continue_keys: set[tuple[str, str]] = set()
        max_continue_clicks = 3
        clicked_sms = False

        while time.monotonic() < overall_deadline and not page.is_closed():
            final_url = page.url or final_url
            if final_url.startswith("chrome-error:"):
                raise SmsExtractionError(
                    "network_error",
                    "验证页跳转失败，请检查代理连通性或确认链接有效。",
                    final_url=final_url,
                )
            if is_google_error_page(final_url):
                raise SmsExtractionError(
                    "expired",
                    "Google 验证会话已过期或报错，请刷新原二维码后重试。",
                    final_url=final_url,
                )

            await scan_dom_sms_links()
            if captured is not None and (clicked_sms or captured.source == "mtflnb"):
                break

            try:
                visible_sms_anchor = sms_links.and_(page.locator(":visible")).first
                if not clicked_sms and await visible_sms_anchor.is_visible():
                    debug_log("点击页面可见 sms: 锚点")
                    await visible_sms_anchor.click(timeout=3000)
                    clicked_sms = True
                    await scan_dom_sms_links()
                elif not clicked_sms and captured is None:
                    sms_btn, sms_label = await _find_clickable_action(page, prefer_sms=True)
                    if sms_btn is not None:
                        debug_log(f"点击短信触发按钮: 「{sms_label}」")
                        await sms_btn.click(timeout=5000)
                        clicked_sms = True
                    elif len(clicked_continue_keys) < max_continue_clicks:
                        cont_btn, cont_label = await _find_clickable_action(page, prefer_sms=False)
                        cont_key = (final_url, cont_label)
                        if cont_btn is not None and cont_key not in clicked_continue_keys:
                            debug_log(f"点击中间继续按钮: 「{cont_label}」")
                            await cont_btn.click(timeout=8000)
                            clicked_continue_keys.add(cont_key)
            except PlaywrightError as exc:
                debug_log(f"页面元素在点击期间更新（属常见动态跳转）: {exc}")

            if captured is not None and (clicked_sms or captured.source == "mtflnb"):
                break
            await asyncio.sleep(0.25)

        if pending_tasks:
            await asyncio.gather(*list(pending_tasks), return_exceptions=True)
        await scan_dom_sms_links()
        final_url = page.url or final_url

        if is_google_error_page(final_url):
            raise SmsExtractionError(
                "expired",
                "Google 验证会话已过期或报错，请刷新原二维码后重试。",
                final_url=final_url,
            )

        if captured is not None:
            result = ExtractResult(
                recipient=captured.recipient,
                body=captured.body,
                source=captured.source,
                input_url=normalized,
                final_url=final_url,
                raw_uri=captured.raw_uri,
            )
            if on_extracted:
                on_extracted(result)
            if keep_alive_seconds > 0:
                state = await _wait_keep_alive(page, seconds=keep_alive_seconds, debug_log=debug_log)
                result = ExtractResult(
                    recipient=result.recipient,
                    body=result.body,
                    source=result.source,
                    input_url=result.input_url,
                    final_url=page.url or result.final_url,
                    raw_uri=result.raw_uri,
                    keep_alive_state=state,
                )
            return result

        if debug:
            snippet = ""
            with contextlib.suppress(Exception):
                snippet = re.sub(r"\s+", " ", (await page.locator("body").inner_text(timeout=1500)))[:200]
            debug_log(f"未能提取短信指令，页面正文摘要: {snippet!r}")

        if partial_reading.partial_recipient:
            raise SmsExtractionError(
                "partial_sms",
                partial_reading.issue or "仅检测到收信号码，缺少短信正文。",
                partial_recipient=partial_reading.partial_recipient,
                final_url=final_url,
            )
        if load_error:
            raise SmsExtractionError("network_error", load_error, final_url=final_url)
        if clicked_sms or clicked_continue_keys:
            raise SmsExtractionError(
                "not_found",
                "已点击验证页按钮，但超时仍未捕获到短信收信号码与正文（可加 --debug 或 --headed 查看页面状态）。",
                final_url=final_url,
            )
        raise SmsExtractionError(
            "not_found",
            "已打开验证页，但未找到可点击的短信发送按钮或短信链接（可加 --debug 或 --headed 查看页面状态）。",
            final_url=final_url,
        )
    finally:
        if not headless and finish_hold_seconds > 0 and browser is not None:
            debug_log(f"手机窗口停留 {finish_hold_seconds:.0f}s 供肉眼查看后关闭...")
            with contextlib.suppress(Exception):
                await asyncio.sleep(finish_hold_seconds)
        for task in list(pending_tasks):
            task.cancel()
        if pending_tasks:
            await asyncio.gather(*list(pending_tasks), return_exceptions=True)
        with contextlib.suppress(Exception):
            if context is not None:
                await context.close()
        with contextlib.suppress(Exception):
            if browser is not None:
                await browser.close()
        with contextlib.suppress(Exception):
            await playwright.stop()


def extract_sms_sync(raw_input: str, **kwargs: Any) -> ExtractResult:
    """Synchronous convenience wrapper around :func:`extract_sms`."""
    return asyncio.run(extract_sms(raw_input, **kwargs))
