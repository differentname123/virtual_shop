# -*- coding: utf-8 -*-
"""基于 Playwright WebKit 的 iPhone 环境访问与点击执行器。"""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import asdict, dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.metadata
import json
import math
import os
from pathlib import Path
import socket
import threading
import time
from typing import Any, Mapping, Optional
from urllib.parse import urlparse

from playwright.sync_api import Page, TimeoutError as PlaywrightTimeoutError, sync_playwright

from core.paths import DEFAULT_SESSION_ROOT
from core.runtime_io import atomic_write_json
from tools._browser_lock import _user_data_dir_lock

VALID_ACTIONS = ("tap", "click")
VALID_WAIT_UNTIL = ("load", "domcontentloaded", "networkidle", "commit")
VALID_ENGINES = ("chrome", "webkit")
DEFAULT_IOS_USER_DATA_DIR = DEFAULT_SESSION_ROOT / "ios_chrome"
DEFAULT_REALISTIC_IOS_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_2 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.2 Mobile/15E148 Safari/604.1"
)

_WEBKIT_IOS_HARDEN_SCRIPT = """
(() => {
  const proto = Navigator.prototype;
  const define = (key, getter) => {
    try {
      Object.defineProperty(proto, key, { get: getter, configurable: true });
    } catch (_) {}
  };
  define('platform', () => 'iPhone');
  define('maxTouchPoints', () => 5);
  define('webdriver', () => false);
  define('languages', () => Object.freeze(['zh-CN', 'zh', 'en-US', 'en']));
  define('standalone', () => false);
})();
"""


@dataclass
class IOSClickConfig:
    """iOS WebKit 访问与点击任务配置。"""

    url: str
    selector: Optional[str] = None
    text: Optional[str] = None
    role: Optional[str] = None
    role_name: Optional[str] = None
    coords: Optional[tuple[float, float]] = None
    exact_text: bool = False
    match_index: int = 0
    probe_only: bool = False
    action: str = "tap"
    device: str = "iPhone 15"
    engine: str = "chrome"
    harden_ios_env: bool = True
    user_agent: Optional[str] = None
    locale: str = "zh-CN"
    timezone_id: str = "Asia/Shanghai"
    headless: bool = True
    proxy: Optional[str] = None
    user_data_dir: Optional[str] = None
    wait_until: str = "domcontentloaded"
    timeout_ms: int = 30000
    pre_click_wait_ms: int = 0
    post_click_wait_ms: int = 1500
    expect_navigation: bool = False
    screenshot_path: Optional[str] = None
    before_screenshot_path: Optional[str] = None
    ignore_https_errors: bool = False

    def validate(self) -> None:
        """Fail-closed 校验所有入参。"""
        parsed = urlparse((self.url or "").strip())
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"url 必须是合法的 http/https 地址，当前为: {self.url!r}")
        if self.action not in VALID_ACTIONS:
            raise ValueError(f"action 仅支持 {VALID_ACTIONS}，当前为: {self.action!r}")
        if self.wait_until not in VALID_WAIT_UNTIL:
            raise ValueError(f"wait_until 仅支持 {VALID_WAIT_UNTIL}，当前为: {self.wait_until!r}")
        if self.engine not in VALID_ENGINES:
            raise ValueError(f"engine 仅支持 {VALID_ENGINES}，当前为: {self.engine!r}")
        if self.timeout_ms <= 0:
            raise ValueError(f"timeout_ms 必须大于 0，当前为: {self.timeout_ms}")
        if self.pre_click_wait_ms < 0:
            raise ValueError(f"pre_click_wait_ms 不能为负数，当前为: {self.pre_click_wait_ms}")
        if self.post_click_wait_ms < 0:
            raise ValueError(f"post_click_wait_ms 不能为负数，当前为: {self.post_click_wait_ms}")
        if self.match_index < 0:
            raise ValueError(f"match_index 不能为负数，当前为: {self.match_index}")
        if self.role_name and not self.role:
            raise ValueError("指定 role_name 时必须同时指定 role")

        if self.coords is not None:
            if not isinstance(self.coords, (tuple, list)) or len(self.coords) != 2:
                raise ValueError(f"coords 必须是 (x, y) 二元组，当前为: {self.coords!r}")
            x, y = self.coords
            if (
                isinstance(x, bool)
                or isinstance(y, bool)
                or not isinstance(x, (int, float))
                or not isinstance(y, (int, float))
                or not math.isfinite(x)
                or not math.isfinite(y)
                or x < 0
                or y < 0
            ):
                raise ValueError(f"coords 坐标必须为非负有限数字，当前为: {self.coords!r}")

        active_targets = [
            name
            for name, val in (
                ("selector", self.selector),
                ("text", self.text),
                ("role", self.role),
                ("coords", self.coords),
            )
            if val is not None and (not isinstance(val, str) or val.strip() != "")
        ]
        if self.probe_only:
            if active_targets:
                raise ValueError(f"probe_only=True 时不能同时指定点击目标: {active_targets}")
        elif len(active_targets) != 1:
            raise ValueError(
                f"非 probe_only 模式下必须在 selector/text/role/coords 中恰好指定 1 个点击目标，当前为: {active_targets}"
            )


@dataclass
class IOSClickResult:
    """单次 iOS WebKit 访问与点击结果。"""

    ok: bool
    device: str
    initial_url: str
    final_url: str
    page_title: str
    http_status: Optional[int]
    action: str
    target_summary: str
    clicked: bool
    elapsed_ms: int
    engine: str = "playwright.webkit"
    popup_urls: list[str] = field(default_factory=list)
    env_fingerprint: dict[str, Any] = field(default_factory=dict)
    screenshot_path: Optional[str] = None
    before_screenshot_path: Optional[str] = None
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        """转为可 JSON 序列化的字典。"""
        return asdict(self)


def list_iphone_devices() -> list[str]:
    """返回 Playwright 内置的全部 iPhone 设备预设名称。"""
    with sync_playwright() as p:
        return [name for name in p.devices.keys() if "iPhone" in name]


def default_session_dir_for_engine(engine: str) -> Path:
    """按浏览器引擎返回物理隔离的默认会话目录，避免 WebKit 与 Chrome 配置文件混用。"""
    if engine == "webkit":
        return DEFAULT_SESSION_ROOT / "ios_webkit"
    if engine == "chrome":
        return DEFAULT_SESSION_ROOT / "ios_chrome"
    raise ValueError(f"engine 仅支持 {VALID_ENGINES}，当前为: {engine!r}")


def check_proxy_reachable(proxy_url: Optional[str], timeout: float = 0.8) -> tuple[bool, str]:
    """快速探测代理 TCP 端口是否可达，避免因代理未启动导致页面静默卡死。"""
    raw = str(proxy_url or "").strip()
    if not raw:
        return True, "直连（未启用代理）"
    parsed = urlparse(raw)
    host = parsed.hostname
    port = parsed.port
    if not host or port is None:
        return False, f"代理地址格式无效或缺少端口: {raw!r}"
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, f"代理已连通: {raw}"
    except OSError as exc:
        return False, f"代理端口不可达 ({host}:{port}): {exc}"


def normalize_nav_url(raw: str) -> str:
    """规范化手动输入的导航网址，缺省协议时补全 https:// 并做合法性校验。"""
    text = (raw or "").strip()
    if not text:
        return ""
    if "://" not in text:
        text = f"https://{text}"
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"网址必须是合法的 http/https 地址，当前为: {raw!r}")
    return text


def _open_playwright_context(engine: str):
    """按引擎选择 Playwright（webkit）或 Patchright（chrome）。"""
    if engine == "webkit":
        return sync_playwright()
    if engine == "chrome":
        from patchright.sync_api import sync_playwright as patchright_sync_playwright

        return patchright_sync_playwright()
    raise ValueError(f"engine 仅支持 {VALID_ENGINES}，当前为: {engine!r}")


def _ensure_engine_and_device(p: Any, engine: str, device: str) -> Mapping[str, Any]:
    """校验运行引擎可执行文件与设备预设是否存在。"""
    if engine == "webkit":
        exe_path = p.webkit.executable_path
        if not exe_path or not os.path.exists(exe_path):
            raise RuntimeError(
                f"未找到 Playwright WebKit 可执行文件 ({exe_path})，请先执行: python -m playwright install webkit"
            )
    elif engine != "chrome":
        raise ValueError(f"engine 仅支持 {VALID_ENGINES}，当前为: {engine!r}")

    if device not in p.devices:
        sample = [k for k in p.devices.keys() if "iPhone" in k][:8]
        raise ValueError(f"未知设备预设 {device!r}，可用示例: {sample}")
    return p.devices[device]


def _apply_chrome_ios_cdp(context: Any, page: Any, user_agent: str, locale: str) -> None:
    """为 Patchright Chrome 页面注入与 iPhone 一致的 CDP 平台与触控点特征。"""
    try:
        if page.is_closed():
            return
        base_lang = locale.split("-", 1)[0]
        accept_lang = f"{locale},{base_lang}" if "-" in locale else locale
        cdp = context.new_cdp_session(page)
        cdp.send(
            "Emulation.setUserAgentOverride",
            {
                "userAgent": user_agent,
                "acceptLanguage": accept_lang,
                "platform": "iPhone",
            },
        )
        cdp.send(
            "Emulation.setTouchEmulationEnabled",
            {
                "enabled": True,
                "maxTouchPoints": 5,
            },
        )
    except Exception:
        pass


def _build_context_kwargs_raw(
    device_preset: Mapping[str, Any],
    *,
    locale: str = "zh-CN",
    timezone_id: str = "Asia/Shanghai",
    ignore_https_errors: bool = False,
    user_agent: Optional[str] = None,
    harden_ios_env: bool = True,
) -> dict[str, Any]:
    """基于设备预设构造上下文参数，并剥离 launch_persistent_context 不接受的键。"""
    kwargs = dict(device_preset)
    # Playwright 的 launch_persistent_context 会拒绝 default_browser_type 键
    kwargs.pop("default_browser_type", None)
    kwargs["locale"] = locale
    kwargs["timezone_id"] = timezone_id
    kwargs["ignore_https_errors"] = ignore_https_errors
    if user_agent:
        kwargs["user_agent"] = user_agent
    elif harden_ios_env and "iPhone" in str(kwargs.get("user_agent", "")):
        kwargs["user_agent"] = DEFAULT_REALISTIC_IOS_UA
    return kwargs


def _build_context_kwargs(
    device_preset: Mapping[str, Any],
    config: IOSClickConfig,
) -> dict[str, Any]:
    """基于 IOSClickConfig 构造上下文参数。"""
    return _build_context_kwargs_raw(
        device_preset,
        locale=config.locale,
        timezone_id=config.timezone_id,
        ignore_https_errors=config.ignore_https_errors,
        user_agent=config.user_agent,
        harden_ios_env=config.harden_ios_env,
    )


def _playwright_version_tuple() -> tuple[int, int]:
    """返回已安装 playwright 的 (major, minor) 版本元组。"""
    try:
        raw = importlib.metadata.version("playwright")
        parts = raw.split(".")
        return (int(parts[0]), int(parts[1]))
    except Exception:
        return (0, 0)


def _needs_webkit_storage_state_fallback(
    engine: str,
    proxy: Optional[str],
    user_data_dir: Optional[str],
) -> bool:
    """
    Playwright < 1.59（如 1.58.0 / webkit-2248）在 Windows 上调用
    webkit.launch_persistent_context(..., proxy=...) 会触发上游缺陷
    `URL using bad/illegal format or missing URL` 导致所有网页打不开；
    在边界层自动回退为 webkit.launch(proxy=...) + storage_state.json 持久化。
    """
    if engine != "webkit" or not user_data_dir:
        return False
    if _playwright_version_tuple() >= (1, 59):
        return False
    if proxy and str(proxy).strip():
        return True
    return (Path(user_data_dir).expanduser().resolve() / "storage_state.json").exists()


def _save_storage_state_atomic(context: Any, state_path: Optional[Path]) -> None:
    """安全导出浏览器 Cookie/LocalStorage 并原子落盘。"""
    if state_path is None or context is None:
        return
    try:
        state = context.storage_state()
        atomic_write_json(state_path, state, indent=2)
    except Exception:
        pass


def _launch_browser_and_context(
    p: Any,
    *,
    engine: str,
    context_kwargs: Mapping[str, Any],
    headless: bool,
    proxy: Optional[str],
    user_data_dir: Optional[str],
    harden_ios_env: bool,
    locale: str,
) -> tuple[Any, Any, Any, Optional[Path]]:
    """统一启动 WebKit 或 Chrome iOS 上下文并应用环境一致性加固。"""
    launch_proxy = {"server": proxy} if proxy else None
    browser = None
    storage_state_path: Optional[Path] = None

    if _needs_webkit_storage_state_fallback(engine, proxy, user_data_dir):
        ud_path = Path(str(user_data_dir)).expanduser().resolve()
        ud_path.mkdir(parents=True, exist_ok=True)
        storage_state_path = ud_path / "storage_state.json"
        launch_kwargs: dict[str, Any] = {"headless": headless}
        if launch_proxy is not None:
            launch_kwargs["proxy"] = launch_proxy
        browser = p.webkit.launch(**launch_kwargs)
        ctx_kwargs = dict(context_kwargs)
        if storage_state_path.exists():
            ctx_kwargs["storage_state"] = str(storage_state_path)
        context = browser.new_context(**ctx_kwargs)
        page = context.new_page()
    elif user_data_dir:
        ud_path = Path(user_data_dir).expanduser().resolve()
        ud_path.mkdir(parents=True, exist_ok=True)
        persistent_kwargs = dict(context_kwargs)
        persistent_kwargs["headless"] = headless
        if launch_proxy is not None:
            persistent_kwargs["proxy"] = launch_proxy
        if engine == "chrome":
            persistent_kwargs["channel"] = "chrome"
            if not headless:
                persistent_kwargs["args"] = ["--window-size=520,860"]
            context = p.chromium.launch_persistent_context(str(ud_path), **persistent_kwargs)
        else:
            context = p.webkit.launch_persistent_context(str(ud_path), **persistent_kwargs)
        page = context.pages[0] if context.pages else context.new_page()
    else:
        launch_kwargs = {"headless": headless}
        if launch_proxy is not None:
            launch_kwargs["proxy"] = launch_proxy
        if engine == "chrome":
            launch_kwargs["channel"] = "chrome"
            if not headless:
                launch_kwargs["args"] = ["--window-size=520,860"]
            browser = p.chromium.launch(**launch_kwargs)
        else:
            browser = p.webkit.launch(**launch_kwargs)
        context = browser.new_context(**context_kwargs)
        page = context.new_page()

    if harden_ios_env:
        if engine == "webkit":
            context.add_init_script(_WEBKIT_IOS_HARDEN_SCRIPT)
        elif engine == "chrome":
            effective_ua = str(context_kwargs.get("user_agent") or DEFAULT_REALISTIC_IOS_UA)
            _apply_chrome_ios_cdp(context, page, effective_ua, locale)
            context.on("page", lambda pg: _apply_chrome_ios_cdp(context, pg, effective_ua, locale))

    return browser, context, page, storage_state_path


def _describe_target(config: IOSClickConfig) -> str:
    if config.probe_only:
        return "probe_only"
    if config.selector is not None:
        return f"selector={config.selector!r}[{config.match_index}]"
    if config.text is not None:
        return f"text={config.text!r}(exact={config.exact_text})[{config.match_index}]"
    if config.role is not None:
        return f"role={config.role!r}(name={config.role_name!r})[{config.match_index}]"
    if config.coords is not None:
        return f"coords=({config.coords[0]}, {config.coords[1]})"
    return "unknown"


def _probe_page_environment(page: Page) -> dict[str, Any]:
    """采集当前页面的关键 iOS / 移动端浏览器指纹。"""
    return page.evaluate(
        """() => ({
            userAgent: navigator.userAgent,
            platform: navigator.platform,
            vendor: navigator.vendor,
            maxTouchPoints: navigator.maxTouchPoints,
            hasOntouchstart: 'ontouchstart' in window,
            pointerCoarse: window.matchMedia('(pointer: coarse)').matches,
            hoverNone: window.matchMedia('(hover: none)').matches,
            devicePixelRatio: window.devicePixelRatio,
            innerWidth: window.innerWidth,
            innerHeight: window.innerHeight,
            screenWidth: window.screen.width,
            screenHeight: window.screen.height,
            webdriver: Boolean(navigator.webdriver),
            language: navigator.language,
            timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || ''
        })"""
    )


def _resolve_locator(page: Page, config: IOSClickConfig):
    """按配置解析唯一目标定位器。"""
    if config.selector is not None:
        base = page.locator(config.selector)
    elif config.text is not None:
        base = page.get_by_text(config.text, exact=config.exact_text)
    elif config.role is not None:
        if config.role_name is not None:
            base = page.get_by_role(config.role, name=config.role_name)  # type: ignore[arg-type]
        else:
            base = page.get_by_role(config.role)  # type: ignore[arg-type]
    else:
        raise ValueError("坐标模式不使用 DOM 定位器")
    return base.nth(config.match_index)


def _save_screenshot(page: Page, path_str: Optional[str]) -> Optional[str]:
    if not path_str:
        return None
    out_path = Path(path_str).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(out_path))
    return str(out_path)


def _perform_click(page: Page, config: IOSClickConfig) -> None:
    """执行 tap 或 click 动作。"""
    nav_ctx = (
        page.expect_navigation(timeout=config.timeout_ms)
        if config.expect_navigation
        else nullcontext()
    )
    if config.coords is not None:
        x, y = float(config.coords[0]), float(config.coords[1])
        with nav_ctx:
            if config.action == "tap":
                page.touchscreen.tap(x, y)
            else:
                page.mouse.click(x, y)
        return

    locator = _resolve_locator(page, config)
    locator.wait_for(state="visible", timeout=config.timeout_ms)
    locator.scroll_into_view_if_needed(timeout=config.timeout_ms)
    with nav_ctx:
        if config.action == "tap":
            locator.tap(timeout=config.timeout_ms)
        else:
            locator.click(timeout=config.timeout_ms)


def _collect_popup_urls(popup_pages: list[Page], timeout_ms: int) -> list[str]:
    urls: list[str] = []
    wait_ms = min(3000, timeout_ms)
    for popup in popup_pages:
        try:
            if not popup.is_closed():
                popup.wait_for_load_state("domcontentloaded", timeout=wait_ms)
                urls.append(popup.url)
        except Exception:
            try:
                urls.append(popup.url)
            except Exception:
                pass
    return urls


class IOSWebKitRunner:
    """封装单次 iPhone WebKit 访问与点击生命周期。"""

    def run(self, config: IOSClickConfig) -> IOSClickResult:
        config.validate()
        started = time.perf_counter()
        target_summary = _describe_target(config)
        http_status: Optional[int] = None
        env_fingerprint: dict[str, Any] = {}
        clicked = False
        before_shot: Optional[str] = None
        after_shot: Optional[str] = None
        popup_pages: list[Page] = []
        final_url = config.url
        page_title = ""

        engine_label = "patchright.chrome" if config.engine == "chrome" else "playwright.webkit"

        with _open_playwright_context(config.engine) as p:
            device_preset = _ensure_engine_and_device(p, config.engine, config.device)
            context_kwargs = _build_context_kwargs(device_preset, config)

            lock_ctx = (
                _user_data_dir_lock(config.user_data_dir)
                if config.user_data_dir
                else nullcontext()
            )
            browser = None
            context = None
            page: Optional[Page] = None
            storage_state_path: Optional[Path] = None

            with lock_ctx:
                try:
                    browser, context, page, storage_state_path = _launch_browser_and_context(
                        p,
                        engine=config.engine,
                        context_kwargs=context_kwargs,
                        headless=config.headless,
                        proxy=config.proxy,
                        user_data_dir=config.user_data_dir,
                        harden_ios_env=config.harden_ios_env,
                        locale=config.locale,
                    )

                    page.set_default_timeout(config.timeout_ms)
                    context.on("page", lambda new_p: popup_pages.append(new_p))

                    response = page.goto(
                        config.url,
                        wait_until=config.wait_until,  # type: ignore[arg-type]
                        timeout=config.timeout_ms,
                    )
                    if response is not None:
                        http_status = response.status

                    final_url = page.url
                    page_title = page.title()
                    env_fingerprint = _probe_page_environment(page)
                    before_shot = _save_screenshot(page, config.before_screenshot_path)

                    if config.pre_click_wait_ms > 0:
                        page.wait_for_timeout(config.pre_click_wait_ms)

                    if not config.probe_only:
                        _perform_click(page, config)
                        clicked = True

                    if config.post_click_wait_ms > 0:
                        page.wait_for_timeout(config.post_click_wait_ms)

                    final_url = page.url
                    page_title = page.title()
                    after_shot = _save_screenshot(page, config.screenshot_path)
                    popup_urls = _collect_popup_urls(popup_pages, config.timeout_ms)

                    return IOSClickResult(
                        ok=True,
                        device=config.device,
                        initial_url=config.url,
                        final_url=final_url,
                        page_title=page_title,
                        http_status=http_status,
                        action="probe" if config.probe_only else config.action,
                        target_summary=target_summary,
                        clicked=clicked,
                        elapsed_ms=int((time.perf_counter() - started) * 1000),
                        engine=engine_label,
                        popup_urls=popup_urls,
                        env_fingerprint=env_fingerprint,
                        screenshot_path=after_shot,
                        before_screenshot_path=before_shot,
                    )
                except (PlaywrightTimeoutError, Exception) as exc:
                    if page is not None:
                        try:
                            final_url = page.url or final_url
                        except Exception:
                            pass
                        try:
                            page_title = page.title() or page_title
                        except Exception:
                            pass
                        if not env_fingerprint:
                            try:
                                env_fingerprint = _probe_page_environment(page)
                            except Exception:
                                pass
                    return IOSClickResult(
                        ok=False,
                        device=config.device,
                        initial_url=config.url,
                        final_url=final_url,
                        page_title=page_title,
                        http_status=http_status,
                        action="probe" if config.probe_only else config.action,
                        target_summary=target_summary,
                        clicked=clicked,
                        elapsed_ms=int((time.perf_counter() - started) * 1000),
                        engine=engine_label,
                        popup_urls=_collect_popup_urls(popup_pages, config.timeout_ms),
                        env_fingerprint=env_fingerprint,
                        screenshot_path=after_shot,
                        before_screenshot_path=before_shot,
                        error=f"{type(exc).__name__}: {exc}",
                    )
                finally:
                    if storage_state_path is not None and context is not None:
                        _save_storage_state_atomic(context, storage_state_path)
                    for p_obj in popup_pages:
                        try:
                            if not p_obj.is_closed():
                                p_obj.close()
                        except Exception:
                            pass
                    if page is not None:
                        try:
                            if not page.is_closed():
                                page.close()
                        except Exception:
                            pass
                    if context is not None:
                        try:
                            context.close()
                        except Exception:
                            pass
                    if browser is not None:
                        try:
                            browser.close()
                        except Exception:
                            pass


def run_ios_visit_and_click(config: IOSClickConfig) -> IOSClickResult:
    """执行一次 iOS WebKit 访问与点击任务。"""
    return IOSWebKitRunner().run(config)


def run_self_test(
    device: str = "iPhone 15",
    engine: str = "chrome",
    headless: bool = True,
    screenshot_path: Optional[str] = None,
) -> dict[str, Any]:
    """启动本地测试服务，用真实 iPhone 模拟环境访问并点击，双向核验事件回传。"""
    server_state: dict[str, Any] = {"reports": []}
    event_received = threading.Event()

    html_doc = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>iOS WebKit Self Test</title>
  <style>
    body { font-family: -apple-system, sans-serif; padding: 24px; background: #f5f5f7; }
    #ios-cta-btn {
      display: block; width: 100%; padding: 16px; font-size: 18px;
      background: #007aff; color: #fff; border: 0; border-radius: 12px;
    }
    #status { margin-top: 16px; font-weight: 600; color: #1d1d1f; }
  </style>
</head>
<body>
  <h2>iOS Safari 自动化自检页</h2>
  <button id="ios-cta-btn" type="button">确认点击</button>
  <div id="status">WAITING</div>
  <script>
    const events = [];
    const btn = document.getElementById('ios-cta-btn');
    for (const evtName of ['touchstart', 'touchend', 'click']) {
      btn.addEventListener(evtName, (e) => {
        events.push({ type: e.type, isTrusted: Boolean(e.isTrusted) });
      });
    }
    btn.addEventListener('click', (e) => {
      document.getElementById('status').textContent = 'CLICKED_OK';
      window.location.hash = 'clicked=1';
      const payload = {
        events,
        isTrusted: Boolean(e.isTrusted),
        userAgent: navigator.userAgent,
        platform: navigator.platform,
        maxTouchPoints: navigator.maxTouchPoints,
        pointerCoarse: window.matchMedia('(pointer: coarse)').matches,
        devicePixelRatio: window.devicePixelRatio
      };
      window.__SELF_TEST_RESULT__ = payload;
      fetch('/report', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
    });
  </script>
</body>
</html>"""

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            body = html_doc.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                data = {"raw": raw.decode("utf-8", errors="replace")}
            server_state["reports"].append(data)
            event_received.set()
            resp = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        cfg = IOSClickConfig(
            url=f"http://127.0.0.1:{port}/",
            selector="#ios-cta-btn",
            action="tap",
            device=device,
            engine=engine,
            headless=headless,
            post_click_wait_ms=400,
            screenshot_path=screenshot_path,
        )
        result = run_ios_visit_and_click(cfg)
        event_received.wait(timeout=2.0)
        reports = list(server_state["reports"])
        first_report = reports[0] if reports else None
        event_types = [ev.get("type") for ev in (first_report or {}).get("events", [])]
        verified = bool(
            result.ok
            and result.clicked
            and "#clicked=1" in result.final_url
            and first_report is not None
            and first_report.get("isTrusted") is True
            and "click" in event_types
            and "touchstart" in event_types
            and "iPhone" in result.env_fingerprint.get("userAgent", "")
        )
        return {
            "verified": verified,
            "result": result.to_dict(),
            "server_report": first_report,
        }
    finally:
        server.shutdown()
        server.server_close()


def open_interactive_browser(
    url: Optional[str] = None,
    *,
    device: str = "iPhone 15",
    engine: str = "chrome",
    harden_ios_env: bool = True,
    user_data_dir: Optional[str] = None,
    proxy: Optional[str] = None,
    user_agent: Optional[str] = None,
    locale: str = "zh-CN",
    timezone_id: str = "Asia/Shanghai",
    ignore_https_errors: bool = False,
    headless: bool = False,
    max_idle_seconds: Optional[float] = None,
) -> dict[str, Any]:
    """打开原生可视化浏览器窗口（默认本机 Chrome iPhone 模拟），供手动输入网址、登录与核验。"""
    initial_url = normalize_nav_url(url) if url and url.strip() else ""
    ud_path = Path(user_data_dir or default_session_dir_for_engine(engine)).expanduser().resolve()
    ud_path.mkdir(parents=True, exist_ok=True)
    last_url = initial_url or "about:blank"

    with _open_playwright_context(engine) as p:
        device_preset = _ensure_engine_and_device(p, engine, device)
        context_kwargs = _build_context_kwargs_raw(
            device_preset,
            locale=locale,
            timezone_id=timezone_id,
            ignore_https_errors=ignore_https_errors,
            user_agent=user_agent,
            harden_ios_env=harden_ios_env,
        )

        with _user_data_dir_lock(str(ud_path)):
            browser, context, page, storage_state_path = _launch_browser_and_context(
                p,
                engine=engine,
                context_kwargs=context_kwargs,
                headless=headless,
                proxy=proxy,
                user_data_dir=str(ud_path),
                harden_ios_env=harden_ios_env,
                locale=locale,
            )
            context_closed = False

            def _on_close(_: Any = None) -> None:
                nonlocal context_closed
                context_closed = True

            context.on("close", _on_close)
            try:
                if initial_url:
                    page.goto(initial_url, wait_until="domcontentloaded", timeout=30000)
                    _save_storage_state_atomic(context, storage_state_path)
                last_url = page.url or last_url

                started = time.monotonic()
                last_saved = started
                while not context_closed:
                    now = time.monotonic()
                    if max_idle_seconds is not None and (now - started) >= max_idle_seconds:
                        break
                    open_pages = [pg for pg in context.pages if not pg.is_closed()]
                    if not open_pages:
                        break
                    active_page = open_pages[-1]
                    try:
                        if active_page.url:
                            last_url = active_page.url
                    except Exception:
                        break
                    if storage_state_path is not None and (now - last_saved) >= 1.5:
                        _save_storage_state_atomic(context, storage_state_path)
                        last_saved = now
                    try:
                        active_page.wait_for_timeout(200)
                    except Exception:
                        break
            finally:
                if not context_closed:
                    _save_storage_state_atomic(context, storage_state_path)
                    try:
                        context.close()
                    except Exception:
                        pass
                if browser is not None:
                    try:
                        browser.close()
                    except Exception:
                        pass

    return {
        "ok": True,
        "engine": "patchright.chrome" if engine == "chrome" else "playwright.webkit",
        "user_data_dir": str(ud_path),
        "last_url": last_url,
        "device": device,
    }
