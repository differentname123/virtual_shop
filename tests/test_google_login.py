# -*- coding: utf-8 -*-
"""精简 `google_login` 模块离线单元测试（零网络、零真实浏览器、零数据库）。"""
from contextlib import contextmanager
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from tools.google_login.key_store import KeyRejectedError, KeyStore
import tools.google_login.key_store as _key_store_mod
from tools.google_login.login import (
    GOOGLE_LOGIN_URL,
    GOOGLE_VERIFY_URL,
    GoogleLoginResult,
    LoginInteractionController,
    _build_chrome_launch_options,
    _classify_page,
    _detect_blocker,
    _detect_sms_code_input,
    _select_china_country,
    get_account_profile_dir,
    login_google_account,
    normalize_phone_number,
    open_saved_profile_browser,
)
import tools.google_login.login as _login_mod
from tools.google_login.totp import get_totp_code, normalize_totp_secret
from tools.google_login.web_server import LoginTaskManager, TunnelSupervisor, _resolve_client_ip, create_app, get_lan_ipv4_addresses

_ORIG_LOGGER_STATES = []


def setUpModule():
    """单元测试期间静默生产日志文件句柄，避免测试噪音写入线上 tools.google_login.log / google_login_audit.log。"""
    import logging

    _ORIG_LOGGER_STATES.clear()
    for lg in (_login_mod.logger, _key_store_mod.audit_logger):
        _ORIG_LOGGER_STATES.append((lg, list(lg.handlers), lg.propagate))
        lg.handlers = [logging.NullHandler()]
        lg.propagate = False


def tearDownModule():
    for lg, handlers, propagate in _ORIG_LOGGER_STATES:
        lg.handlers = handlers
        lg.propagate = propagate
    _ORIG_LOGGER_STATES.clear()


class _FakeLocator:
    def __init__(self, page: "_FakePage", selector: str, index: int = 0) -> None:
        self._page = page
        self._selector = selector
        self._index = index

    @property
    def first(self) -> "_FakeLocator":
        return _FakeLocator(self._page, self._selector, 0)

    def nth(self, idx: int) -> "_FakeLocator":
        return _FakeLocator(self._page, self._selector, idx)

    def filter(self, has_text=None) -> "_FakeLocator":
        return _FakeLocator(self._page, f"{self._selector}::filter({getattr(has_text, 'pattern', has_text)})", 0)

    def count(self) -> int:
        return self._page._count_for(self._selector)

    def is_visible(self, timeout: int = 0) -> bool:
        return self._page._is_visible(self._selector, self._index)

    def wait_for(self, state: str = "visible", timeout: int = 0) -> None:
        if not self._page._is_visible(self._selector, self._index):
            raise TimeoutError(f"Element {self._selector} not visible")

    def scroll_into_view_if_needed(self, timeout: int = 0) -> None:
        return None

    def bounding_box(self):
        return None

    def input_value(self, timeout: int = 0) -> str:
        return self._page._input_values.get(self._selector, "")

    def get_attribute(self, name: str):
        attrs = self._page._attributes.get(self._selector, [])
        if self._index < len(attrs):
            return attrs[self._index].get(name)
        return None

    def inner_text(self, timeout: int = 0) -> str:
        if self._selector == "body":
            return self._page.inner_text("body", timeout=timeout)
        return self._page._texts.get(self._selector, "")

    def click(self, timeout: int = 0) -> None:
        self._page._on_click(self._selector)

    def press(self, key: str, timeout: int = 0) -> None:
        if key == "Backspace" and self._selector in self._page._input_values:
            self._page._input_values[self._selector] = ""
        elif key == "Enter":
            self._page._on_click(self._selector)

    def press_sequentially(self, chunk: str, delay: int = 0, timeout: int = 0) -> None:
        self._page._input_values[self._selector] = self._page._input_values.get(self._selector, "") + chunk
        self._page.typed.append((self._selector, chunk))


class _FakeContext:
    def __init__(self) -> None:
        self.cookie_list = []

    def cookies(self, urls=None):
        return list(self.cookie_list)


class _FakeMouse:
    def __init__(self, page: "_FakePage") -> None:
        self._page = page
        self.pos = (0.0, 0.0)

    def move(self, x: float, y: float, steps: int = 1) -> None:
        self.pos = (float(x), float(y))

    def down(self) -> None:
        return None

    def up(self) -> None:
        self._page.mouse_clicks.append(self.pos)
        if self._page._step_handler:
            self._page._step_handler(self._page, "mouse_click", self.pos)


class _FakePage:
    def __init__(self, context: _FakeContext, step_handler=None) -> None:
        self.context = context
        self.url = "about:blank"
        self.body_text = ""
        self.visible_selectors = set()
        self.visible_buttons = {}
        self._input_values = {}
        self._attributes = {}
        self._texts = {}
        self.typed = []
        self._step_handler = step_handler
        self.screenshots = []
        self.mouse = _FakeMouse(self)
        self.mouse_clicks = []
        self.viewport = {"w": 1000, "h": 700}

    def is_closed(self) -> bool:
        return False

    def wait_for_timeout(self, ms: int) -> None:
        return None

    def evaluate(self, _expr: str):
        return dict(self.viewport)

    def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 60000) -> None:
        if self._step_handler:
            self._step_handler(self, "goto", url)
        else:
            self.url = url

    def locator(self, selector: str) -> _FakeLocator:
        return _FakeLocator(self, selector)

    def get_by_role(self, role: str, name=None) -> _FakeLocator:
        return _FakeLocator(self, f"role:{role}:{getattr(name, 'pattern', name)}")

    def inner_text(self, selector: str, timeout: int = 0) -> str:
        return self.body_text if selector == "body" else ""

    def screenshot(self, path: str = None, full_page: bool = False, **kwargs):
        if path:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_bytes(b"\x89PNG\r\n\x1a\n")
            self.screenshots.append(path)
            return b"\x89PNG\r\n\x1a\n"
        return b"\xff\xd8\xff\xe0FAKEJPEG"

    def _count_for(self, selector: str) -> int:
        if selector == "body":
            return 1
        if selector in self._attributes:
            return len(self._attributes[selector])
        low_sel = selector.lower()
        for pat in self.visible_buttons:
            if pat.lower() in low_sel:
                return 1
        return 1 if selector in self.visible_selectors else 0

    def _is_visible(self, selector: str, index: int) -> bool:
        if selector in self.visible_selectors:
            return True
        if selector in self._attributes and index < len(self._attributes[selector]):
            return True
        low_sel = selector.lower()
        return any(pat.lower() in low_sel for pat in self.visible_buttons)

    def _on_click(self, selector: str) -> None:
        if self._step_handler:
            self._step_handler(self, "click", selector)


class TestTotp(unittest.TestCase):
    def test_rfc6238_vectors_and_spaced_secret(self):
        secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
        self.assertEqual(get_totp_code(secret, now_ts=59), "287082")
        self.assertEqual(get_totp_code(secret, now_ts=1111111109), "081804")
        self.assertEqual(get_totp_code(secret, now_ts=1234567890), "005924")

        user_secret = "37gs lnaz p53x rtyx wxit nvct xehi hodz"
        self.assertEqual(normalize_totp_secret(user_secret), "37GSLNAZP53XRTYXWXITNVCTXEHIHODZ")
        code = get_totp_code(user_secret, now_ts=1796041324)
        self.assertEqual(len(code), 6)
        self.assertTrue(code.isdigit())

    def test_fresh_window_waits_when_near_expiry(self):
        times = [28.0, 30.5]
        slept = []
        code = get_totp_code(
            "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ",
            min_remaining_sec=6.0,
            sleep_fn=slept.append,
            time_fn=lambda: times.pop(0) if len(times) > 1 else times[0],
        )
        self.assertEqual(len(slept), 1)
        self.assertAlmostEqual(slept[0], 2.35, places=2)
        self.assertEqual(code, get_totp_code("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", now_ts=30.5))

    def test_invalid_secret_raises(self):
        with self.assertRaises(ValueError):
            normalize_totp_secret("")
        with self.assertRaises(ValueError):
            normalize_totp_secret("bad!secret")

    def test_direct_6_digit_code_used_directly_without_wait(self):
        from tools.google_login.totp import extract_direct_totp_code, resolve_totp_code

        self.assertEqual(extract_direct_totp_code("089123"), "089123")
        self.assertEqual(extract_direct_totp_code(" 123 456 "), "123456")
        self.assertEqual(extract_direct_totp_code("123-456"), "123456")
        self.assertEqual(extract_direct_totp_code("37gs lnaz p53x rtyx wxit nvct xehi hodz"), "")

        slept = []
        code, is_direct = resolve_totp_code(
            " 089 123 ",
            min_remaining_sec=30.0,
            sleep_fn=slept.append,
        )
        self.assertEqual(code, "089123")
        self.assertTrue(is_direct)
        self.assertEqual(slept, [])

        gen_code, gen_direct = resolve_totp_code("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", now_ts=59)
        self.assertEqual(gen_code, "287082")
        self.assertFalse(gen_direct)


class TestGoogleLogin(unittest.TestCase):
    def _auth_cookies(self):
        return [
            {"name": "SID", "value": "sid"},
            {"name": "SAPISID", "value": "sapisid"},
            {"name": "__Secure-1PSID", "value": "1psid"},
        ]

    def _fake_chrome_cm(self, ctx, page, record_headless=None):
        @contextmanager
        def _cm(_profile_dir, _proxy, *, headless=True, **_kwargs):
            if record_headless is not None:
                record_headless.append(headless)
            yield ctx, page
        return _cm

    def test_launch_options_use_silent_headless_new_without_headless_ua_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("tools.google_login.login._detect_desktop_chrome_ua", return_value="Mozilla/5.0 Chrome/158.0.0.0"):
                opts = _build_chrome_launch_options(tmp, "", headless=True)
            self.assertEqual(opts["channel"], "chrome")
            self.assertIn("--headless=new", opts["args"])
            self.assertIn("--window-size=1280,820", opts["args"])
            self.assertIn("--disable-renderer-backgrounding", opts["args"])
            self.assertIn("--user-agent=Mozilla/5.0 Chrome/158.0.0.0", opts["args"])

            visible_opts = _build_chrome_launch_options(tmp, "", headless=False)
            self.assertNotIn("--headless=new", visible_opts["args"])

    def test_profile_dir_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            p1 = get_account_profile_dir("LousteauWeitzel@gmail.com", tmp)
            p2 = get_account_profile_dir("Other.User@gmail.com", tmp)
            self.assertNotEqual(p1, p2)
            self.assertEqual(Path(p1).name, "lousteauweitzel_gmail_com")
            self.assertEqual(Path(p1).parent.resolve(), Path(tmp).resolve())

    def test_detect_blocker_and_totp_tel_not_misclassified(self):
        ctx = _FakeContext()
        page = _FakePage(ctx)

        page.url = "https://accounts.google.com/v3/signin/challenge/recaptcha"
        self.assertEqual(_detect_blocker(page)[0], "captcha")

        page.url = "https://accounts.google.com/v3/signin/challenge/pwd"
        page.body_text = "密码错误，请重试"
        self.assertEqual(_detect_blocker(page)[0], "wrong_password")

        page.url = "https://accounts.google.com/v3/signin/rejected"
        page.body_text = "此浏览器或应用可能不安全"
        self.assertEqual(_detect_blocker(page)[0], "browser_rejected")
        self.assertNotIn("浏览器", _detect_blocker(page)[1])

        page.url = "https://accounts.google.com/v3/signin/challenge/totp"
        page.body_text = "请输入 Authenticator 应用中的 6 位数验证码"
        page.visible_selectors = {"input#totpPin", 'input[type="tel"]'}
        self.assertIsNone(_detect_blocker(page))

    def test_already_logged_in_returns_success_without_typing(self):
        ctx = _FakeContext()
        ctx.cookie_list = self._auth_cookies()

        def handler(p: _FakePage, event: str, target: str):
            if event == "goto":
                p.url = GOOGLE_VERIFY_URL
                p.body_text = "LousteauWeitzel@gmail.com"

        page = _FakePage(ctx, step_handler=handler)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", return_value=None):
            res = login_google_account(
                "LousteauWeitzel@gmail.com",
                "ersn5o0kedm",
                "37gs lnaz p53x rtyx wxit nvct xehi hodz",
                profile_base_dir=tmp,
            )

        self.assertTrue(res.success)
        self.assertIn("已处于登录状态", res.message)
        self.assertEqual(res.screenshot_path, "")
        self.assertEqual(page.typed, [])

    def test_happy_path_intro_email_password_totp_interstitial(self):
        ctx = _FakeContext()
        # 存在旧鉴权 Cookie 时先探活 GOOGLE_VERIFY_URL，若已失效退回 /intro 再点 ServiceLogin
        ctx.cookie_list = self._auth_cookies()

        def handler(p: _FakePage, event: str, target: str):
            if event == "goto" and target == GOOGLE_VERIFY_URL:
                ctx.cookie_list = []
                p.url = "https://myaccount.google.com/intro/personal-info"
                p.visible_selectors = {'a[href*="accounts.google.com/ServiceLogin"]'}
            elif event == "click" and "ServiceLogin" in target:
                p.url = "https://accounts.google.com/v3/signin/identifier"
                p.visible_selectors = {"input#identifierId", "#identifierNext button"}
            elif event == "click" and "#identifierNext" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/pwd"
                p.visible_selectors = {'input[name="Passwd"]', "#passwordNext button"}
            elif event == "click" and "#passwordNext" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/totp"
                p.visible_selectors = {"input#totpPin", "#totpNext button"}
            elif event == "click" and "#totpNext" in target:
                ctx.cookie_list = self._auth_cookies()
                p.url = "https://accounts.google.com/signin/v2/passkeyenrollment"
                p.visible_selectors = set()
                p.visible_buttons = {"以后再说": True}
                p.body_text = "创建通行密钥"
            elif event == "click" and "以后再说" in target:
                p.url = GOOGLE_VERIFY_URL
                p.visible_buttons = {}
                p.body_text = "LousteauWeitzel@gmail.com"

        page = _FakePage(ctx, step_handler=handler)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", return_value=None):
            res = login_google_account(
                "LousteauWeitzel@gmail.com",
                "ersn5o0kedm",
                "37gs lnaz p53x rtyx wxit nvct xehi hodz",
                profile_base_dir=tmp,
            )

        self.assertTrue(res.success)
        self.assertEqual(res.screenshot_path, "")
        self.assertEqual(page._input_values.get("input#identifierId"), "LousteauWeitzel@gmail.com")
        self.assertEqual(page._input_values.get('input[name="Passwd"]'), "ersn5o0kedm")
        self.assertEqual(len(page._input_values.get("input#totpPin", "")), 6)

    def test_fresh_profile_without_cookies_navigates_directly_to_login_url(self):
        ctx = _FakeContext()
        visited_urls = []

        def handler(p: _FakePage, event: str, target: str):
            if event == "goto":
                visited_urls.append(target)
                p.url = "https://accounts.google.com/v3/signin/identifier"
                p.visible_selectors = {"input#identifierId", "#identifierNext button"}
            elif event == "click" and "#identifierNext" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/pwd"
                p.visible_selectors = {'input[name="Passwd"]', "#passwordNext button"}
            elif event == "click" and "#passwordNext" in target:
                ctx.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "LousteauWeitzel@gmail.com"

        page = _FakePage(ctx, step_handler=handler)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", return_value=None):
            res = login_google_account(
                "LousteauWeitzel@gmail.com",
                "ersn5o0kedm",
                profile_base_dir=tmp,
            )

        self.assertTrue(res.success)
        self.assertEqual(visited_urls, [GOOGLE_LOGIN_URL])

    def test_detect_blocker_no_captcha_bounce_when_password_visible(self):
        ctx = _FakeContext()
        page = _FakePage(ctx)
        page.url = "https://accounts.google.com/v3/signin/challenge/pwd"
        page.visible_selectors = {'input[name="Passwd"]', 'iframe[src*="recaptcha"]'}
        page.body_text = "请输入您的密码"
        self.assertIsNone(_detect_blocker(page))

    def test_other_2fa_switches_via_try_another_way(self):
        ctx = _FakeContext()

        def handler(p: _FakePage, event: str, target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/dp"
                p.visible_selectors = {"input#identifierId", "#identifierNext button"}
            elif event == "click" and "#identifierNext" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/pwd"
                p.visible_selectors = {'input[name="Passwd"]', "#passwordNext button"}
            elif event == "click" and "#passwordNext" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/dp"
                p.visible_selectors = set()
                p.visible_buttons = {"尝试其他方式": True}
            elif event == "click" and "尝试其他方式" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/selection"
                p.visible_buttons = {}
                p.visible_selectors = {'[data-challengetype="6"]'}
            elif event == "click" and "challengetype" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/totp"
                p.visible_selectors = {"input#totpPin", "#totpNext button"}
            elif event == "click" and "#totpNext" in target:
                ctx.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "LousteauWeitzel@gmail.com"

        page = _FakePage(ctx, step_handler=handler)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", return_value=None):
            res = login_google_account(
                "LousteauWeitzel@gmail.com",
                "ersn5o0kedm",
                "37gs lnaz p53x rtyx wxit nvct xehi hodz",
                profile_base_dir=tmp,
            )

        self.assertTrue(res.success)

    def test_direct_6_digit_totp_code_succeeds_and_rejects_cleanly_without_base32(self):
        # 1. 含 0/1/8/9 等非 Base32 字符的 6 位数字验证码应直接填入并登录成功
        ctx_ok = _FakeContext()

        def ok_handler(p: _FakePage, event: str, target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/totp"
                p.visible_selectors = {"input#totpPin", "#totpNext button"}
            elif event == "click" and "#totpNext" in target:
                ctx_ok.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "direct@gmail.com"

        page_ok = _FakePage(ctx_ok, step_handler=ok_handler)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx_ok, page_ok)
        ), patch("tools.google_login.login._human_pause", return_value=None):
            res_ok = login_google_account(
                "direct@gmail.com",
                "pw",
                "089 123",
                profile_base_dir=tmp,
            )

        self.assertTrue(res_ok.success)
        self.assertEqual(page_ok._input_values.get("input#totpPin"), "089123")

        # 2. 若提供的 6 位静态数字已过期或错误，应直接失败提示重新获取，不得用同一旧码重复撞第 2 次
        ctx_bad = _FakeContext()
        submit_calls = {"cnt": 0}

        def bad_handler(p: _FakePage, event: str, target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/totp"
                p.visible_selectors = {"input#totpPin", "#totpNext button"}
            elif event == "click" and "#totpNext" in target:
                submit_calls["cnt"] += 1
                p.body_text = "验证码有误。请重试。"

        page_bad = _FakePage(ctx_bad, step_handler=bad_handler)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx_bad, page_bad)
        ), patch("tools.google_login.login._human_pause", return_value=None), patch(
            "tools.google_login.login.SCREENSHOT_DIR", Path(tmp) / "shots"
        ):
            res_bad = login_google_account(
                "direct@gmail.com",
                "pw",
                "999000",
                profile_base_dir=tmp,
            )

        self.assertFalse(res_bad.success)
        self.assertEqual(submit_calls["cnt"], 1)
        self.assertEqual(res_bad.error_tag, "invalid_totp")
        self.assertIn("过期", res_bad.message)

    def test_blocker_returns_chinese_reason_and_png_screenshot(self):
        for url, body, expected_kw in (
            ("https://accounts.google.com/v3/signin/challenge/recaptcha", "证明您不是自动程序", "人机验证"),
            ("https://accounts.google.com/v3/signin/challenge/pwd", "密码错误", "密码错误"),
        ):
            ctx = _FakeContext()

            def make_h(u, b):
                def _h(p: _FakePage, event: str, target: str):
                    if event == "goto":
                        p.url = u
                        p.body_text = b
                return _h

            page = _FakePage(ctx, step_handler=make_h(url, body))
            with tempfile.TemporaryDirectory() as tmp, patch(
                "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
            ), patch("tools.google_login.login._human_pause", return_value=None), patch(
                "tools.google_login.login.SCREENSHOT_DIR", Path(tmp) / "shots"
            ):
                res = login_google_account("LousteauWeitzel@gmail.com", "ersn5o0kedm", profile_base_dir=tmp)

                self.assertFalse(res.success)
                self.assertIn(expected_kw, res.message)
                self.assertTrue(res.screenshot_path.endswith(".png"))
                self.assertTrue(Path(res.screenshot_path).is_file())

    def test_keep_open_on_captcha_waits_for_user_close(self):
        ctx = _FakeContext()

        def handler(p: _FakePage, event: str, target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/recaptcha"
                p.body_text = "证明您不是自动程序"

        page = _FakePage(ctx, step_handler=handler)
        for became_logged_in, expected_success in ((False, False), (True, True)):
            with tempfile.TemporaryDirectory() as tmp, patch(
                "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
            ), patch("tools.google_login.login._human_pause", return_value=None), patch(
                "tools.google_login.login.SCREENSHOT_DIR", Path(tmp) / "shots"
            ), patch(
                "tools.google_login.login._wait_until_browser_closed", return_value=became_logged_in
            ) as mock_wait:
                res = login_google_account(
                    "LousteauWeitzel@gmail.com",
                    "ersn5o0kedm",
                    profile_base_dir=tmp,
                    keep_open_on_captcha=True,
                )

                mock_wait.assert_called_once()
                self.assertEqual(res.success, expected_success)
                if not expected_success:
                    self.assertIn("人机验证", res.message)
                    self.assertTrue(Path(res.screenshot_path).is_file())


class TestInteractiveController(unittest.TestCase):
    def _auth_cookies(self):
        return [
            {"name": "SID", "value": "sid"},
            {"name": "SAPISID", "value": "sapisid"},
            {"name": "__Secure-1PSID", "value": "1psid"},
        ]

    def _fake_chrome_cm(self, ctx, page, record_headless=None):
        @contextmanager
        def _cm(_profile_dir, _proxy, *, headless=True, **_kwargs):
            if record_headless is not None:
                record_headless.append(headless)
            yield ctx, page
        return _cm

    def test_interactive_captcha_relays_click_then_finishes_password_and_totp(self):
        ctx = _FakeContext()

        def handler(p: _FakePage, event: str, target):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/identifier"
                p.visible_selectors = {"input#identifierId", "#identifierNext button"}
            elif event == "click" and "#identifierNext" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/recaptcha"
                p.visible_selectors = {'iframe[src*="recaptcha"]'}
                p.body_text = "证明您不是自动程序"
            elif event == "mouse_click":
                p.url = "https://accounts.google.com/v3/signin/challenge/pwd"
                p.visible_selectors = {'input[name="Passwd"]', "#passwordNext button"}
                p.body_text = "输入密码"
            elif event == "click" and "#passwordNext" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/totp"
                p.visible_selectors = {"input#totpPin", "#totpNext button"}
            elif event == "click" and "#totpNext" in target:
                ctx.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "LousteauWeitzel@gmail.com"

        page = _FakePage(ctx, step_handler=handler)
        ctrl = LoginInteractionController("LousteauWeitzel@gmail.com")
        observed = {"clicked": False, "saw_frame": False}

        def user_sim():
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                snap = ctrl.snapshot()
                if snap["state"] == "need_captcha" and ctrl.get_live_frame():
                    observed["saw_frame"] = True
                    observed["remaining_sec"] = snap.get("remaining_sec")
                    observed["clicked"] = ctrl.push_click(0.5, 0.5)
                    return
                time.sleep(0.02)

        seen_headless = []
        t = threading.Thread(target=user_sim, daemon=True)
        t.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page, seen_headless)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.01)):
            res = login_google_account(
                "LousteauWeitzel@gmail.com",
                "ersn5o0kedm",
                "37gs lnaz p53x rtyx wxit nvct xehi hodz",
                profile_base_dir=tmp,
                controller=ctrl,
            )
        t.join(timeout=2.0)

        self.assertEqual(seen_headless, [True])
        self.assertTrue(observed["saw_frame"])
        self.assertIsInstance(observed.get("remaining_sec"), int)
        self.assertGreater(observed["remaining_sec"], 0)
        self.assertTrue(observed["clicked"])
        self.assertEqual(page.mouse_clicks, [(500.0, 350.0)])
        self.assertTrue(res.success)
        self.assertEqual(ctrl.snapshot()["state"], "success")
        self.assertIn("自行登录", ctrl.snapshot()["message"])
        self.assertEqual(ctrl.get_live_frame(), b"")

    def test_normalize_phone_number_defaults_to_china_86(self):
        self.assertEqual(normalize_phone_number("13800138000"), ("+8613800138000", True))
        self.assertEqual(normalize_phone_number("138-0013-8000"), ("+8613800138000", True))
        self.assertEqual(normalize_phone_number("8613800138000"), ("+8613800138000", True))
        self.assertEqual(normalize_phone_number("+86 13800138000"), ("+8613800138000", True))
        self.assertEqual(normalize_phone_number("008613800138000"), ("+8613800138000", True))
        self.assertEqual(normalize_phone_number("+1 415 555 0100"), ("+14155550100", False))

    def test_select_china_country_switches_native_select(self):
        ctx = _FakeContext()
        selected = []

        class _SelectLoc(_FakeLocator):
            @property
            def first(self):
                return self

            def evaluate(self, _expr):
                return "CN"

            def select_option(self, value=None):
                selected.append(value)

        class _SelectPage(_FakePage):
            def locator(self, selector: str):
                if selector == "select#countryList":
                    return _SelectLoc(self, selector)
                return super().locator(selector)

        page = _SelectPage(ctx)
        page.visible_selectors = {"select#countryList"}
        with patch("tools.google_login.login._human_pause", return_value=None):
            _select_china_country(page)

        self.assertEqual(selected, ["CN"])

    def test_interactive_phone_then_sms_code_whitelist_without_frames(self):
        ctx = _FakeContext()

        def handler(p: _FakePage, event: str, target):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/identifier"
                p.visible_selectors = {"input#identifierId", "#identifierNext button"}
            elif event == "click" and "#identifierNext" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/pwd"
                p.visible_selectors = {'input[name="Passwd"]', "#passwordNext button"}
            elif event == "click" and "#passwordNext" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/iap"
                p.visible_selectors = {"input#phoneNumberId", "#idvanyphonecollectNext button"}
            elif event == "click" and "#idvanyphonecollectNext" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/iap/verify"
                p.visible_selectors = {"input#idvPin", "#idvPreregisteredPhoneNext button"}
            elif event == "click" and "#idvPreregisteredPhoneNext" in target:
                ctx.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "LousteauWeitzel@gmail.com"

        page = _FakePage(ctx, step_handler=handler)
        ctrl = LoginInteractionController("LousteauWeitzel@gmail.com")
        states_seen = []

        def user_sim():
            sent_phone = False
            sent_sms = False
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline and not (sent_phone and sent_sms):
                st = ctrl.snapshot()["state"]
                states_seen.append(st)
                self.assertEqual(ctrl.get_live_frame(), b"")
                if st == "need_phone" and not sent_phone:
                    # 模拟仅输入 11 位中国大陆手机号（不写 +86）
                    sent_phone = ctrl.push_input("need_phone", "phone", "13800138000")
                elif st == "need_sms_code" and not sent_sms:
                    sent_sms = ctrl.push_input("need_sms_code", "sms_code", "654321")
                time.sleep(0.02)

        t = threading.Thread(target=user_sim, daemon=True)
        t.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.01)):
            res = login_google_account(
                "LousteauWeitzel@gmail.com",
                "ersn5o0kedm",
                profile_base_dir=tmp,
                controller=ctrl,
            )
        t.join(timeout=2.0)

        self.assertTrue(res.success)
        self.assertIn("need_phone", states_seen)
        self.assertIn("need_sms_code", states_seen)
        self.assertEqual(page._input_values.get("input#phoneNumberId"), "+8613800138000")
        self.assertEqual(page._input_values.get("input#idvPin"), "654321")

    def test_interactive_phone_used_too_many_times_prompts_switch_phone_and_succeeds(self):
        ctx = _FakeContext()

        def handler(p: _FakePage, event: str, target):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/iap"
                p.visible_selectors = {"input#phoneNumberId", "#idvanyphonecollectNext button"}
            elif event == "click" and "#idvanyphonecollectNext" in target:
                entered = p._input_values.get("input#phoneNumberId", "")
                if "15310625037" in entered:
                    # 模拟左侧 [role="alert"] 有通用标题，同时 .Ekjuhf 显示真实红字提示
                    p.visible_selectors = {"input#phoneNumberId", "#idvanyphonecollectNext button", '[role="alert"]', ".Ekjuhf"}
                    p._texts['[role="alert"]'] = "验证身份 您的活动情况与平常略有不同。"
                    p._texts[".Ekjuhf"] = "此号码用于验证的次数过多。请换个电话号码"
                else:
                    p.visible_selectors = {"input#idvPin", "#idvPreregisteredPhoneNext button"}
                    p._texts.clear()
            elif event == "click" and "#idvPreregisteredPhoneNext" in target:
                ctx.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "LousteauWeitzel@gmail.com"

        page = _FakePage(ctx, step_handler=handler)
        ctrl = LoginInteractionController("LousteauWeitzel@gmail.com")
        seen_prompts = []

        def user_sim():
            sent_first = False
            sent_second = False
            sent_sms = False
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and not sent_sms:
                snap = ctrl.snapshot()
                st = snap["state"]
                if st == "need_phone":
                    msg = snap["message"]
                    if not seen_prompts or seen_prompts[-1] != msg:
                        seen_prompts.append(msg)
                    if not sent_first:
                        sent_first = ctrl.push_input("need_phone", "phone", "15310625037")
                    elif not sent_second and "次数过多" in msg:
                        sent_second = ctrl.push_input("need_phone", "phone", "13900139000")
                elif st == "need_sms_code" and not sent_sms:
                    sent_sms = ctrl.push_input("need_sms_code", "sms_code", "888666")
                time.sleep(0.02)

        t = threading.Thread(target=user_sim, daemon=True)
        t.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.01)):
            res = login_google_account(
                "LousteauWeitzel@gmail.com",
                "ersn5o0kedm",
                profile_base_dir=tmp,
                controller=ctrl,
            )
            t.join(timeout=2.0)

        self.assertTrue(res.success)
        self.assertTrue(any("次数过多" in m and "换一个" in m for m in seen_prompts))
        self.assertEqual(page._input_values.get("input#phoneNumberId"), "+8613900139000")

    def test_english_variants_material_sms_box_and_non_resetting_phone_deadline(self):
        ctx = _FakeContext()
        # 1. 英文弯引号与现代 Material G- 短信输入框识别，同时确保 TOTP 页不被误判为短信页
        p_probe = _FakePage(ctx)
        p_probe.url = "https://accounts.google.com/v3/signin/identifier"
        p_probe.body_text = "Couldn’t find your Google Account"
        self.assertEqual(_detect_blocker(p_probe)[0], "account_not_found")

        p_probe.url = "https://accounts.google.com/v3/signin/challenge/iap"
        p_probe.body_text = "系统刚刚通过短信将一个 6 位数的验证码发送到了 133 4882 3174。 G-"
        p_probe.visible_selectors = {'input[type="tel"]'}
        self.assertIsNotNone(_detect_sms_code_input(p_probe))

        p_probe.url = "https://accounts.google.com/v3/signin/challenge/totp"
        p_probe.visible_selectors = {"input#totpPin", 'input[type="tel"]'}
        self.assertIsNone(_detect_sms_code_input(p_probe))

        # 2. 验证换号不会重置倒计时上限，且支持 G- 前缀清理后填入真实短信框
        seen_deadlines = []

        def handler(p: _FakePage, event: str, target):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/iap"
                p.visible_selectors = {"input#phoneNumberId", "#idvanyphonecollectNext button"}
            elif event == "click" and "#idvanyphonecollectNext" in target:
                entered = p._input_values.get("input#phoneNumberId", "")
                if "15310625037" in entered:
                    p.visible_selectors = {"input#phoneNumberId", "#idvanyphonecollectNext button", ".Ekjuhf"}
                    p._texts[".Ekjuhf"] = "This phone number can’t be used for verification"
                else:
                    p.url = "https://accounts.google.com/v3/signin/challenge/iap/verify"
                    p.body_text = "Enter verification code G-"
                    p.visible_selectors = {'input[type="tel"]', "#idvanyphoneverifyNext button"}
                    p._texts.clear()
            elif event == "click" and "#idvanyphoneverifyNext" in target:
                ctx.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "LousteauWeitzel@gmail.com"

        page = _FakePage(ctx, step_handler=handler)
        ctrl = LoginInteractionController("LousteauWeitzel@gmail.com")

        def user_sim():
            sent_first = False
            sent_second = False
            sent_sms = False
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and not sent_sms:
                snap = ctrl.snapshot()
                st = snap["state"]
                if st == "need_phone":
                    seen_deadlines.append(ctrl.action_deadline_mono)
                    if not sent_first:
                        sent_first = ctrl.push_input("need_phone", "phone", "15310625037")
                        self.assertTrue(sent_first)
                        # 提交后立刻转入 running，禁止二次并发注入
                        self.assertEqual(ctrl.snapshot()["state"], "running")
                        self.assertFalse(ctrl.push_input("need_phone", "phone", "15310625037"))
                    elif not sent_second and len({round(d, 2) for d in seen_deadlines}) == 1 and "can’t be used" in snap["message"]:
                        sent_second = ctrl.push_input("need_phone", "phone", "13900139000")
                elif st == "need_sms_code" and not sent_sms:
                    sent_sms = ctrl.push_input("need_sms_code", "sms_code", "G-888666")
                time.sleep(0.02)

        t = threading.Thread(target=user_sim, daemon=True)
        t.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.01)):
            res = login_google_account(
                "LousteauWeitzel@gmail.com",
                "ersn5o0kedm",
                profile_base_dir=tmp,
                interaction_timeout_sec=120.0,
                controller=ctrl,
            )
            t.join(timeout=2.0)

        self.assertTrue(res.success)
        # 换号重输期间总截止时间戳完全一致，不会被恶意延长
        self.assertEqual(len({round(d, 3) for d in seen_deadlines if d is not None}), 1)
        self.assertEqual(page._input_values.get('input[type="tel"]'), "888666")

    def test_interactive_phone_rejection_returns_screenshot_and_reason(self):
        ctx = _FakeContext()

        def handler(p: _FakePage, event: str, target):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/iap"
                p.visible_selectors = {"input#phoneNumberId", "#idvanyphonecollectNext button"}
            elif event == "click" and "#idvanyphonecollectNext" in target:
                # 模拟不可恢复错误（非“换号可重试”提示）时立即失败截图
                p.visible_selectors = {".Ekjuhf"}
                p._texts[".Ekjuhf"] = "当前操作暂不可用"

        page = _FakePage(ctx, step_handler=handler)
        ctrl = LoginInteractionController("LousteauWeitzel@gmail.com")

        def user_sim():
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if ctrl.snapshot()["state"] == "need_phone":
                    ctrl.push_input("need_phone", "phone", "13800138000")
                    return
                time.sleep(0.02)

        t = threading.Thread(target=user_sim, daemon=True)
        t.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.01)), patch(
            "tools.google_login.login.SCREENSHOT_DIR", Path(tmp) / "shots"
        ):
            res = login_google_account(
                "LousteauWeitzel@gmail.com",
                "ersn5o0kedm",
                profile_base_dir=tmp,
                controller=ctrl,
            )
            t.join(timeout=2.0)

            self.assertFalse(res.success)
            self.assertIn("手机号提交失败", res.message)
            self.assertIn("当前操作暂不可用", res.message)
            self.assertTrue(Path(res.screenshot_path).is_file())

    def test_timed_out_controller_blocks_late_transitions_and_inputs(self):
        ctrl = LoginInteractionController("a@gmail.com")
        ctrl.set_state("need_captcha", "请操作")
        ctrl.update_frame(b"\xff\xd8\xff\xe0FRAME")
        self.assertTrue(ctrl.mark_timed_out("本次核验会话已超过 5 分钟总时限，已自动停止"))
        self.assertFalse(ctrl.mark_timed_out("重复调用"))
        self.assertTrue(ctrl.is_timed_out())
        self.assertTrue(ctrl.is_cancelled())

        ctrl.set_state("success", "不应覆盖超时态")
        ctrl.update_frame(b"\xff\xd8\xff\xe0LATE")
        self.assertEqual(ctrl.snapshot()["state"], "failed")
        self.assertTrue(ctrl.snapshot()["timed_out"])
        self.assertEqual(ctrl.get_live_frame(), b"")
        self.assertFalse(ctrl.push_click(0.5, 0.5))
        self.assertFalse(ctrl.push_input("need_phone", "phone", "13800138000"))

    def test_interact_captcha_uses_cdp_screencast_and_cached_viewport(self):
        import base64

        cdp_calls = []
        eval_calls = []

        class _FakeCdp:
            def __init__(self):
                self._cb = None

            def on(self, event, cb):
                if event == "Page.screencastFrame":
                    self._cb = cb

            def send(self, method, params=None):
                cdp_calls.append((method, dict(params or {})))
                if method == "Page.startScreencast" and self._cb is not None:
                    self._cb(
                        {
                            "sessionId": 101,
                            "data": base64.b64encode(b"\xff\xd8\xff\xe0FIRST").decode("ascii"),
                            "metadata": {"deviceWidth": 860, "deviceHeight": 560},
                        }
                    )

            def detach(self):
                cdp_calls.append(("detach", {}))

        fake_cdp = _FakeCdp()
        ctx = _FakeContext()
        ctx.new_cdp_session = lambda _page: fake_cdp

        def handler(p: _FakePage, event: str, _target):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/recaptcha"
                p.visible_selectors = {'iframe[src*="recaptcha"]'}
            elif event == "mouse_click":
                if len(p.mouse_clicks) == 1 and fake_cdp._cb is not None:
                    fake_cdp._cb(
                        {
                            "sessionId": 102,
                            "data": base64.b64encode(b"\xff\xd8\xff\xe0SECOND").decode("ascii"),
                            "metadata": {"deviceWidth": 860, "deviceHeight": 560},
                        }
                    )
                elif len(p.mouse_clicks) >= 2:
                    p.url = "https://accounts.google.com/v3/signin/challenge/pwd"
                    p.visible_selectors = {'input[name="Passwd"]', "#passwordNext button"}
            elif event == "click":
                ctx.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "LousteauWeitzel@gmail.com"

        page = _FakePage(ctx, step_handler=handler)
        orig_eval = page.evaluate
        page.evaluate = lambda expr: (eval_calls.append(expr), orig_eval(expr))[1]

        ctrl = LoginInteractionController("LousteauWeitzel@gmail.com")
        seen_frames = []

        def user_sim():
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                snap = ctrl.snapshot()
                if snap["state"] == "need_captcha" and snap["frame_seq"] == 1 and len(seen_frames) == 0:
                    seen_frames.append(ctrl.get_live_frame())
                    ctrl.push_click(0.5, 0.5)
                elif snap["state"] == "need_captcha" and snap["frame_seq"] == 2 and len(seen_frames) == 1:
                    seen_frames.append(ctrl.get_live_frame())
                    ctrl.push_click(0.25, 0.25)
                    return
                time.sleep(0.01)

        t = threading.Thread(target=user_sim, daemon=True)
        t.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            res = login_google_account(
                "LousteauWeitzel@gmail.com",
                "ersn5o0kedm",
                profile_base_dir=tmp,
                controller=ctrl,
            )
        t.join(timeout=2.0)

        self.assertTrue(res.success)
        self.assertEqual(seen_frames, [b"\xff\xd8\xff\xe0FIRST", b"\xff\xd8\xff\xe0SECOND"])
        # 仅在进入 need_captcha 时读取一次视口，点击期间直接复用 metadata 更新的 860x560，无逐次 evaluate IPC
        self.assertEqual(len(eval_calls), 1)
        self.assertEqual(page.mouse_clicks, [(430.0, 280.0), (215.0, 140.0)])
        methods = [m for m, _ in cdp_calls]
        self.assertIn("Page.startScreencast", methods)
        self.assertIn("Page.screencastFrameAck", methods)
        self.assertIn("Page.stopScreencast", methods)
        self.assertIn("detach", methods)
        start_params = dict(cdp_calls)["Page.startScreencast"]
        self.assertEqual(start_params["format"], "jpeg")

    def test_total_task_timeout_stops_across_stages_without_resetting(self):
        ctx = _FakeContext()

        def handler(p: _FakePage, event: str, target):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/recaptcha"
                p.visible_selectors = {'iframe[src*="recaptcha"]'}
            elif event == "mouse_click":
                p.url = "https://accounts.google.com/v3/signin/challenge/iap"
                p.visible_selectors = {"input#phoneNumberId", "#idvanyphonecollectNext button"}

        page = _FakePage(ctx, step_handler=handler)
        ctrl = LoginInteractionController("LousteauWeitzel@gmail.com")

        def user_sim():
            deadline = time.monotonic() + 3.0
            clicked = False
            while time.monotonic() < deadline:
                snap = ctrl.snapshot()
                if snap["state"] == "need_captcha" and not clicked:
                    clicked = ctrl.push_click(0.5, 0.5)
                elif snap["state"] == "failed":
                    return
                time.sleep(0.01)

        t = threading.Thread(target=user_sim, daemon=True)
        t.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.01)), patch(
            "tools.google_login.login.SCREENSHOT_DIR", Path(tmp) / "shots"
        ):
            res = login_google_account(
                "LousteauWeitzel@gmail.com",
                "ersn5o0kedm",
                profile_base_dir=tmp,
                interaction_timeout_sec=300.0,
                max_task_duration_sec=0.35,
                controller=ctrl,
                _hard_kill_grace_sec=0.1,
            )
        t.join(timeout=2.0)

        self.assertFalse(res.success)
        self.assertEqual(res.error_tag, "task_timeout")
        self.assertIn("总时限", res.message)
        self.assertEqual(ctrl.snapshot()["state"], "failed")
        self.assertTrue(ctrl.snapshot()["timed_out"])

    def test_watchdog_force_terminates_blocked_browser_on_timeout(self):
        ctx = _FakeContext()
        release_stuck = threading.Event()
        killed_dirs = []

        @contextmanager
        def stuck_chrome_cm(profile_dir, _proxy, *, headless=True, lock_timeout_sec=300.0):
            page = _FakePage(ctx)
            orig_goto = page.goto

            def blocking_goto(*args, **kwargs):
                release_stuck.wait(timeout=3.0)
                return orig_goto(*args, **kwargs)

            page.goto = blocking_goto
            yield ctx, page

        def fake_kill(profile_dir: str) -> int:
            killed_dirs.append(profile_dir)
            release_stuck.set()
            return 1

        ctrl = LoginInteractionController("LousteauWeitzel@gmail.com")
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=stuck_chrome_cm
        ), patch("tools.google_login.login._force_terminate_profile_browsers", side_effect=fake_kill), patch(
            "tools.google_login.login.SCREENSHOT_DIR", Path(tmp) / "shots"
        ):
            t0 = time.monotonic()
            res = login_google_account(
                "LousteauWeitzel@gmail.com",
                "ersn5o0kedm",
                profile_base_dir=tmp,
                max_task_duration_sec=0.15,
                _hard_kill_grace_sec=0.1,
                controller=ctrl,
            )
            elapsed = time.monotonic() - t0

        self.assertFalse(res.success)
        self.assertEqual(res.error_tag, "task_timeout")
        self.assertLess(elapsed, 1.5)
        self.assertEqual(len(killed_dirs), 1)
        self.assertTrue(ctrl.is_timed_out())
        self.assertEqual(ctrl.snapshot()["state"], "failed")


class TestKeyStore(unittest.TestCase):
    def test_single_account_binding_max_attempts_and_audit_trail(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "audit.db"
            store = KeyStore(db_path)
            keys = store.create_keys(count=0, max_attempts=2, custom_keys=["GV-TEST-001"])
            self.assertEqual(keys, ["GV-TEST-001"])
            self.assertEqual(store.count_usable_keys(), 1)

            # 第 1 次认领绑定到 alice@gmail.com
            attempt1 = store.acquire_for_task("GV-TEST-001", "Alice@gmail.com", "t-1", client_ip="127.0.0.1")
            self.assertEqual(attempt1, 1)

            # 进行中时不可并发复用
            with self.assertRaises(KeyRejectedError) as cm_busy:
                store.acquire_for_task("GV-TEST-001", "alice@gmail.com", "t-busy")
            self.assertEqual(cm_busy.exception.status_code, 409)

            store.append_event("t-1", "need_phone", "请补充手机号")
            status1 = store.finish_task(
                "GV-TEST-001",
                "t-1",
                success=False,
                message="网络超时",
                screenshot_path=str(Path(tmp) / "t1.png"),
            )
            self.assertEqual(status1, "retryable")

            # 尝试换绑到 bob@gmail.com -> 拒绝
            with self.assertRaises(KeyRejectedError) as cm_mismatch:
                store.acquire_for_task("GV-TEST-001", "bob@gmail.com", "t-2")
            self.assertEqual(cm_mismatch.exception.status_code, 403)

            # 同账号第 2 次重试失败 -> 耗尽
            attempt2 = store.acquire_for_task("GV-TEST-001", "alice@gmail.com", "t-2", client_ip="127.0.0.2")
            self.assertEqual(attempt2, 2)
            status2 = store.finish_task("GV-TEST-001", "t-2", success=False, message="超时关闭")
            self.assertEqual(status2, "exhausted")
            self.assertEqual(store.count_usable_keys(), 0)

            with self.assertRaises(KeyRejectedError):
                store.acquire_for_task("GV-TEST-001", "alice@gmail.com", "t-3")

            # 人工补次后恢复可用，并在成功后彻底作废
            granted = store.grant_attempts("GV-TEST-001", add_attempts=1, note="售后补 1 次")
            self.assertIsNotNone(granted)
            attempt3 = store.acquire_for_task("GV-TEST-001", "alice@gmail.com", "t-3")
            self.assertEqual(attempt3, 3)
            status3 = store.finish_task("GV-TEST-001", "t-3", success=True, message="核验通过")
            self.assertEqual(status3, "succeeded")

            with self.assertRaises(KeyRejectedError):
                store.acquire_for_task("GV-TEST-001", "alice@gmail.com", "t-4")

            detail = store.inspect_key("GV-TEST-001")
            self.assertIsNotNone(detail)
            logs = store.list_recent_logs(limit=10)
            self.assertEqual(len(logs), 3)

            self.assertEqual(_key_store_mod.DEFAULT_MAX_ATTEMPTS, 5)
            default_keys = store.create_keys(count=1)
            self.assertEqual(len(default_keys), 1)
            default_info = store.inspect_key(default_keys[0])
            self.assertIsNotNone(default_info)
            self.assertEqual(default_info["max_attempts"], 5)

    def test_disabled_account_exhausts_immediately_and_crash_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = KeyStore(Path(tmp) / "audit.db")
            store.create_keys(count=0, max_attempts=3, custom_keys=["GV-BAN-1", "GV-CRASH-1", "GV-REV-1"])

            # 账号被封停直接耗尽，不留重试次数
            store.acquire_for_task("GV-BAN-1", "ban@gmail.com", "t-ban")
            final_ban = store.finish_task(
                "GV-BAN-1",
                "t-ban",
                success=False,
                message="账号已被谷歌停用",
                error_tag="account_disabled",
            )
            self.assertEqual(final_ban, "exhausted")

            # 模拟进程崩盘残留 in_progress，重启自愈回退为可重试且不扣该次异常中断计数
            store.acquire_for_task("GV-CRASH-1", "crash@gmail.com", "t-crash")
            recovered = store.recover_stale_tasks()
            self.assertEqual(recovered, 1)
            attempt_after = store.acquire_for_task("GV-CRASH-1", "crash@gmail.com", "t-crash-2")
            self.assertEqual(attempt_after, 1)
            store.finish_task("GV-CRASH-1", "t-crash-2", success=True, message="ok")

            # 吊销密钥拒绝提交
            self.assertTrue(store.revoke_key("GV-REV-1", reason="测试吊销"))
            with self.assertRaises(KeyRejectedError):
                store.acquire_for_task("GV-REV-1", "x@gmail.com", "t-rev")

    def test_credential_persistence_legacy_migration_and_ops_stats_isolation(self):
        import json as _json
        import sqlite3
        from tools.google_login.ops_stats import collect_ops_stats, format_ops_report

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "legacy_audit.db"
            conn = sqlite3.connect(str(db_path))
            conn.execute(
                """
                CREATE TABLE access_keys (
                    access_key TEXT PRIMARY KEY,
                    bound_email TEXT NOT NULL DEFAULT '',
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    used_attempts INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'unused',
                    active_task_id TEXT NOT NULL DEFAULT '',
                    last_error TEXT NOT NULL DEFAULT '',
                    last_screenshot_path TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE verify_logs (
                    task_id TEXT PRIMARY KEY,
                    access_key TEXT NOT NULL,
                    email TEXT NOT NULL,
                    client_ip TEXT NOT NULL DEFAULT '',
                    attempt_no INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'queued',
                    result_message TEXT NOT NULL DEFAULT '',
                    screenshot_path TEXT NOT NULL DEFAULT '',
                    profile_dir TEXT NOT NULL DEFAULT '',
                    events_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                INSERT INTO access_keys VALUES (
                    'GV-OLD-01', 'old@gmail.com', 3, 1, 'retryable', '', '旧记录', '', '',
                    '2026-12-01T10:00:00+08:00', '2026-12-01T10:01:00+08:00'
                )
                """
            )
            conn.execute(
                """
                INSERT INTO verify_logs VALUES (
                    't-legacy-1', 'GV-OLD-01', 'old@gmail.com', '1.1.1.1', 1, 'failed', '旧记录',
                    '', '', '[]', '2026-12-01T10:00:00+08:00', '2026-12-01T10:01:00+08:00'
                )
                """
            )
            conn.commit()
            conn.close()

            # 1. 打开旧库自动无损迁移并保留历史记录
            store = KeyStore(db_path)
            legacy_rows = store.inspect_email("old@gmail.com")
            self.assertEqual(len(legacy_rows), 1)
            self.assertEqual(legacy_rows[0]["password"], "")
            self.assertEqual(legacy_rows[0]["totp_secret"], "")
            self.assertEqual(legacy_rows[0]["phones"], [])

            # 2. 新写入完整凭据与多次提交手机号
            store.create_keys(count=0, max_attempts=3, custom_keys=["GV-MIG-01"])
            store.acquire_for_task(
                "GV-MIG-01",
                "Mig@gmail.com",
                "t-mig-new",
                client_ip="8.8.8.8",
                password="MigPassword!123",
                totp_secret="JBSWY3DPEHPK3PXP",
            )
            store.record_submitted_phone("t-mig-new", "13800138001")
            store.record_submitted_phone("t-mig-new", "13900139002")
            store.finish_task("GV-MIG-01", "t-mig-new", success=False, message="验证失败测试")

            by_key = store.inspect_key("GV-MIG-01")
            self.assertIsNotNone(by_key)
            self.assertEqual(by_key["logs"][0]["password"], "MigPassword!123")
            self.assertEqual(by_key["logs"][0]["totp_secret"], "JBSWY3DPEHPK3PXP")
            self.assertEqual(by_key["logs"][0]["phones"], ["13800138001", "13900139002"])

            by_email = store.inspect_email("mig@gmail.com")
            self.assertEqual(len(by_email), 1)
            self.assertEqual(by_email[0]["access_key"], "GV-MIG-01")
            self.assertEqual(by_email[0]["password"], "MigPassword!123")
            self.assertEqual(by_email[0]["totp_secret"], "JBSWY3DPEHPK3PXP")
            self.assertEqual(by_email[0]["phones"], ["13800138001", "13900139002"])

            recent = store.list_recent_logs(limit=5)
            mig_recent = [r for r in recent if r["task_id"] == "t-mig-new"]
            self.assertEqual(len(mig_recent), 1)
            self.assertEqual(mig_recent[0]["password"], "MigPassword!123")

            # 3. 统计汇总与文本报表绝不泄露任何密码、2FA 密钥或手机号
            report = collect_ops_stats(
                db_path=db_path,
                audit_log_path=Path(tmp) / "missing_audit.log",
                screenshot_dir=Path(tmp) / "shots",
            )
            report_text = format_ops_report(report)
            report_json = _json.dumps(report, ensure_ascii=False)
            for secret in ("MigPassword!123", "JBSWY3DPEHPK3PXP", "13800138001", "13900139002"):
                self.assertNotIn(secret, report_text)
                self.assertNotIn(secret, report_json)

    def test_reset_key_unbinds_retryable_and_refuses_succeeded_or_in_progress(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = KeyStore(Path(tmp) / "audit.db")
            store.create_keys(count=0, max_attempts=5, custom_keys=["GV-RST-01", "GV-RST-BUSY", "GV-RST-OK", "GV-RST-REV"])

            # 1. retryable 1/5 -> reset_key 恢复为 unused 且保留原留痕日志，可重新绑定新邮箱
            store.acquire_for_task("GV-RST-01", "old@gmail.com", "t-old-1", client_ip="1.1.1.1")
            self.assertEqual(store.finish_task("GV-RST-01", "t-old-1", success=False, message="误判失败"), "retryable")
            reset_info = store.reset_key("GV-RST-01", reason="OSID误判重置")
            self.assertIsNotNone(reset_info)
            self.assertEqual(reset_info["status"], "unused")
            self.assertEqual(reset_info["bound_email"], "")
            self.assertEqual(reset_info["used_attempts"], 0)
            self.assertEqual(reset_info["last_error"], "")
            self.assertIn("OSID误判重置", reset_info["note"])
            self.assertEqual(len(reset_info["logs"]), 1)
            self.assertEqual(store.acquire_for_task("GV-RST-01", "new@gmail.com", "t-new-1"), 1)

            # 2. in_progress / succeeded / revoked 均严格拒绝重置（Fail-Closed）
            store.acquire_for_task("GV-RST-BUSY", "busy@gmail.com", "t-busy")
            busy_after = store.reset_key("GV-RST-BUSY", reason="不应重置")
            self.assertEqual(busy_after["status"], "in_progress")
            self.assertEqual(busy_after["bound_email"], "busy@gmail.com")

            store.acquire_for_task("GV-RST-OK", "ok@gmail.com", "t-ok")
            store.finish_task("GV-RST-OK", "t-ok", success=True, message="ok")
            ok_after = store.reset_key("GV-RST-OK", reason="不应重置")
            self.assertEqual(ok_after["status"], "succeeded")
            self.assertEqual(ok_after["bound_email"], "ok@gmail.com")

            store.revoke_key("GV-RST-REV", reason="作废")
            rev_after = store.reset_key("GV-RST-REV", reason="不应重置")
            self.assertEqual(rev_after["status"], "revoked")


class TestWebServer(unittest.TestCase):
    def test_index_key_validation_and_whitelist_endpoints(self):
        events = {"gate": threading.Event(), "shot_path": ""}

        with tempfile.TemporaryDirectory() as tmp:
            shot_file = Path(tmp) / "fail.png"
            shot_file.write_bytes(b"\x89PNG\r\n\x1a\n")
            events["shot_path"] = str(shot_file)

            store = KeyStore(Path(tmp) / "audit.db")
            store.create_keys(count=0, max_attempts=2, custom_keys=["GV-WEB-OK"])

            def fake_runner(
                *, email, password, totp_secret, profile_base_dir, proxy, controller, headless=False, interaction_timeout_sec=300.0
            ):
                self.assertTrue(headless)
                controller.set_state("running", "正在核验...")
                events["gate"].wait(timeout=3.0)
                controller.set_state("need_captcha", "请点击人机验证")
                controller.update_frame(b"\xff\xd8\xff\xe0TEST")
                nx, ny = controller.click_queue.get(timeout=3.0)
                controller.set_state("need_phone", "请输入手机号")
                kind_p, phone = controller.input_queue.get(timeout=3.0)
                controller.set_state("need_sms_code", "请输入短信验证码")
                kind_s, code = controller.input_queue.get(timeout=3.0)
                if code == "000000":
                    controller.set_state("failed", "短信验证码校验失败", screenshot_path=events["shot_path"])
                    return GoogleLoginResult(
                        success=False,
                        profile_dir=str(profile_base_dir),
                        message="短信验证码校验失败",
                        screenshot_path=events["shot_path"],
                    )
                msg = f"成功:{nx},{ny},{kind_p},{phone},{kind_s},{code}"
                controller.set_state("success", msg)
                return GoogleLoginResult(
                    success=True,
                    profile_dir=str(profile_base_dir),
                    message=msg,
                )

            manager = LoginTaskManager(key_store=store, profile_base_dir=tmp, task_runner=fake_runner)
            client = TestClient(create_app(manager))

            # 1. 首页只体现用户必要信息（密钥输入、不退款声明、5 分钟时限、成功提示），绝不泄露内部节点/技术/风控细节
            home = client.get("/")
            self.assertEqual(home.status_code, 200)
            self.assertIn("访问密钥", home.text)
            self.assertIn("恕不退款", home.text)
            self.assertIn("Google 账号验证", home.text)
            self.assertIn("https://t.me/+mrixspZCP4c4YzVl", home.text)
            self.assertIn("2290583208", home.text)
            self.assertIn("售后 QQ", home.text)
            self.assertNotIn("2434954452", home.text)
            self.assertNotIn("1047558954", home.text)
            self.assertNotIn("2912883162", home.text)
            self.assertIn("const CHANNELS =", home.text)
            self.assertIn('id="tg-join-btn"', home.text)
            self.assertNotIn('id="success-tg-link"', home.text)
            self.assertIn('id="copy-tg-btn"', home.text)
            self.assertIn('id="copy-qq-btn"', home.text)
            self.assertIn("推荐 Telegram", home.text)
            self.assertIn('id="key-acquire-link"', home.text)
            self.assertIn("开始验证", home.text)
            self.assertIn("留在本页勿关闭", home.text)
            self.assertIn("自行登录", home.text)
            self.assertIn('id="failed-tip"', home.text)
            self.assertIn("可尝试重新提交 1 次", home.text)
            self.assertNotIn('id="password" type="password"', home.text)
            self.assertNotIn('id="access-key" type="password"', home.text)
            for forbidden in (
                "如需排查或售后协助",
                "会话留存目录",
                "高信誉",
                "独立隔离",
                "节点在线",
                "风险降级",
                "过扫码",
                "交互画布",
                "Base32",
                "实时推送",
                "兼容轮询",
                "明文显示",
            ):
                self.assertNotIn(forbidden, home.text)

            # 2. 错误密钥拒绝提交
            bad_key = client.post(
                "/api/tasks",
                json={"access_key": "WRONG-999", "email": "a@gmail.com", "password": "pw"},
            )
            self.assertEqual(bad_key.status_code, 403)
            self.assertIn("访问密钥不存在", bad_key.json()["detail"])

            # 3. 正确密钥创建任务且默认 running 状态下禁止读取画面/提交点击或手机号，也不返回账号/目录路径
            ok_task = client.post(
                "/api/tasks",
                json={"access_key": "GV-WEB-OK", "email": "a@gmail.com", "password": "secret-pw", "totp_secret": "SECRET2FA"},
            )
            self.assertEqual(ok_task.status_code, 200)
            tid = ok_task.json()["task_id"]

            status_resp = client.get(f"/api/tasks/{tid}")
            self.assertEqual(status_resp.status_code, 200)
            self.assertNotIn("secret-pw", status_resp.text)
            self.assertNotIn("SECRET2FA", status_resp.text)
            self.assertNotIn("profile_dir", status_resp.json())
            self.assertNotIn("email", status_resp.json())
            self.assertEqual(client.get(f"/api/tasks/{tid}/frame").status_code, 404)
            self.assertEqual(client.post(f"/api/tasks/{tid}/click", json={"nx": 0.5, "ny": 0.5}).status_code, 409)
            self.assertEqual(client.post(f"/api/tasks/{tid}/phone", json={"phone": "123456"}).status_code, 409)
            self.assertEqual(client.post(f"/api/tasks/{tid}/sms_code", json={"code": "111111"}).status_code, 409)

            # 4. 放行到白名单 1 (need_captcha)：允许拉帧与点击，完成后切到 need_phone 并立刻关闭 /frame
            events["gate"].set()
            for _ in range(40):
                snap_cap = client.get(f"/api/tasks/{tid}").json()
                if snap_cap["state"] == "need_captcha" and snap_cap["has_live_frame"]:
                    break
                time.sleep(0.02)
            self.assertEqual(snap_cap["frame_seq"], 1)
            frame_resp = client.get(f"/api/tasks/{tid}/frame")
            self.assertEqual(frame_resp.status_code, 200)
            self.assertEqual(frame_resp.headers.get("etag"), '"1"')
            # 静止帧复用 ETag 返回 304 零图像字节传输
            self.assertEqual(
                client.get(f"/api/tasks/{tid}/frame", headers={"If-None-Match": '"1"'}).status_code,
                304,
            )
            # 相同字节重复刷帧不递增 frame_seq，新画面才递增
            ctrl = manager.get_controller(tid)
            ctrl.update_frame(b"\xff\xd8\xff\xe0TEST")
            self.assertEqual(client.get(f"/api/tasks/{tid}").json()["frame_seq"], 1)
            ctrl.update_frame(b"\xff\xd8\xff\xe0CHANGED")
            self.assertEqual(client.get(f"/api/tasks/{tid}").json()["frame_seq"], 2)
            self.assertEqual(client.post(f"/api/tasks/{tid}/click", json={"nx": 0.4, "ny": 0.6}).status_code, 200)

            for _ in range(40):
                if client.get(f"/api/tasks/{tid}").json()["state"] == "need_phone":
                    break
                time.sleep(0.02)
            self.assertEqual(client.get(f"/api/tasks/{tid}/frame").status_code, 404)
            self.assertEqual(client.post(f"/api/tasks/{tid}/phone", json={"phone": "+8613800138000"}).status_code, 200)

            # 5. 白名单 3 (need_sms_code)：不开放 /frame，提交错误码进入 failed 并可拉取失败 PNG 截图
            for _ in range(40):
                if client.get(f"/api/tasks/{tid}").json()["state"] == "need_sms_code":
                    break
                time.sleep(0.02)
            self.assertEqual(client.get(f"/api/tasks/{tid}/frame").status_code, 404)
            self.assertEqual(client.post(f"/api/tasks/{tid}/sms_code", json={"code": "000000"}).status_code, 200)

            for _ in range(40):
                if client.get(f"/api/tasks/{tid}").json()["state"] == "failed":
                    break
                time.sleep(0.02)
            shot_resp = client.get(f"/api/tasks/{tid}/screenshot")
            self.assertEqual(shot_resp.status_code, 200)
            self.assertEqual(shot_resp.headers["content-type"], "image/png")

            # 等待后台结算完成后再查审计落盘与跨账号拦截
            manager._executor.shutdown(wait=True)
            info = store.inspect_key("GV-WEB-OK")
            self.assertEqual(info["status"], "retryable")

            # 6. 本地台账库完整留存密钥/账号/密码/2FA/手机号供售后复盘（外部 API/WS 已验证绝不泄露）
            self.assertEqual(len(info["logs"]), 1)
            self.assertEqual(info["logs"][0]["password"], "secret-pw")
            self.assertEqual(info["logs"][0]["totp_secret"], "SECRET2FA")
            self.assertEqual(info["logs"][0]["phones"], ["+8613800138000"])
            email_logs = store.inspect_email("A@gmail.com")
            self.assertEqual(len(email_logs), 1)
            self.assertEqual(email_logs[0]["access_key"], "GV-WEB-OK")
            self.assertEqual(email_logs[0]["password"], "secret-pw")
            self.assertEqual(email_logs[0]["totp_secret"], "SECRET2FA")
            self.assertEqual(email_logs[0]["phones"], ["+8613800138000"])

            # 7. 同密钥第 2 次绑定新账号被拒；绑定原账号仍可再次重试
            mismatch = client.post(
                "/api/tasks",
                json={"access_key": "GV-WEB-OK", "email": "other@gmail.com", "password": "pw"},
            )
            self.assertEqual(mismatch.status_code, 403)

    def test_queue_limit_duplicate_email_rate_limit_and_heartbeat_refund(self):
        gate = threading.Event()
        with tempfile.TemporaryDirectory() as tmp:
            store = KeyStore(Path(tmp) / "audit.db")
            store.create_keys(count=0, max_attempts=3, custom_keys=["K-1", "K-2", "K-3", "K-HB"])

            def blocking_runner(
                *, email, password, totp_secret, profile_base_dir, proxy, controller, headless=False, interaction_timeout_sec=300.0
            ):
                self.assertTrue(headless)
                controller.set_state("running", "处理中")
                if not controller.is_cancelled():
                    gate.wait(timeout=3.0)
                if controller.is_cancelled():
                    return GoogleLoginResult(
                        success=False,
                        profile_dir=str(profile_base_dir),
                        message="取消",
                    )
                return GoogleLoginResult(
                    success=True,
                    profile_dir=str(profile_base_dir),
                    message="完成",
                )

            manager = LoginTaskManager(
                key_store=store,
                profile_base_dir=tmp,
                max_concurrent=1,
                max_queued=1,
                heartbeat_timeout_sec=0.08,
                task_runner=blocking_runner,
            )
            client = TestClient(create_app(manager))

            try:
                # 占用 1 并发
                r1 = client.post("/api/tasks", json={"access_key": "K-1", "email": "u1@gmail.com", "password": "p"})
                self.assertEqual(r1.status_code, 200)
                t1 = r1.json()["task_id"]

                # 同邮箱换错密钥/密码不可重复并发提交 -> 409
                dup = client.post("/api/tasks", json={"access_key": "K-2", "email": "U1@gmail.com", "password": "p"})
                self.assertEqual(dup.status_code, 409)
                wrong_pw_dup = client.post("/api/tasks", json={"access_key": "K-1", "email": "U1@gmail.com", "password": "wrong"})
                self.assertEqual(wrong_pw_dup.status_code, 409)

                # 页面刷新/新开标签用同一凭证(密钥+邮箱+密码)重提 -> 直接接管回正在进行的原任务，不重复扣次
                reattach = client.post("/api/tasks", json={"access_key": "K-1", "email": "U1@gmail.com", "password": "p"})
                self.assertEqual(reattach.status_code, 200)
                self.assertEqual(reattach.json()["task_id"], t1)

                # 占用 1 排队位（心跳超时后该排队任务开跑前取消并退还次数）
                r2 = client.post("/api/tasks", json={"access_key": "K-2", "email": "u2@gmail.com", "password": "p"})
                self.assertEqual(r2.status_code, 200)
                t2 = r2.json()["task_id"]
                snap2 = client.get(f"/api/tasks/{t2}").json()
                self.assertEqual(snap2["state"], "queued")
                self.assertIn("开始验证", snap2["message"])
                self.assertNotIn("节点", snap2["message"])

                # 超出 max_concurrent + max_queued -> 429
                r3 = client.post("/api/tasks", json={"access_key": "K-3", "email": "u3@gmail.com", "password": "p"})
                self.assertEqual(r3.status_code, 429)

                # 等待排队中的 t2 心跳超时后，即使 t1 仍在阻塞运行，t2 也会立刻被踢出排队释放槽位给 K-3
                time.sleep(0.15)
                r3_after_prune = client.post(
                    "/api/tasks",
                    json={"access_key": "K-3", "email": "u3@gmail.com", "password": "p"},
                )
                self.assertEqual(r3_after_prune.status_code, 200)

                gate.set()
                for _ in range(50):
                    info_k2 = store.inspect_key("K-2")
                    if info_k2 and info_k2["status"] != "in_progress":
                        break
                    time.sleep(0.02)
                self.assertEqual(client.get(f"/api/tasks/{t2}").json()["state"], "failed")

                # K-2 因排队未开跑即掉线已退回次数，仍可再次以 unused 认领
                attempt_refunded = store.acquire_for_task("K-2", "u2@gmail.com", "t-after-refund")
                self.assertEqual(attempt_refunded, 1)
                store.finish_task("K-2", "t-after-refund", success=True, message="ok")

                # 测试连续输错密钥触发 IP 防爆破 429
                for i in range(12):
                    resp = client.post(
                        "/api/tasks",
                        json={"access_key": f"NOPE-{i}", "email": "x@gmail.com", "password": "p"},
                    )
                    if i >= 10:
                        self.assertEqual(resp.status_code, 429)
                    else:
                        self.assertEqual(resp.status_code, 403)
            finally:
                gate.set()
                manager._executor.shutdown(wait=True)

    def test_get_lan_ipv4_addresses_filters_loopback_and_clash_tun(self):
        fake_addrinfo = [
            (None, None, None, None, ("127.0.0.1", 0)),
            (None, None, None, None, ("198.18.0.1", 0)),
            (None, None, None, None, ("172.24.32.1", 0)),
            (None, None, None, None, ("192.168.0.102", 0)),
        ]
        with patch("tools.google_login.web_server.socket.socket", side_effect=OSError("offline")), patch(
            "tools.google_login.web_server.socket.getaddrinfo", return_value=fake_addrinfo
        ):
            ips = get_lan_ipv4_addresses()

        self.assertEqual(ips, ["192.168.0.102", "172.24.32.1"])
        self.assertNotIn("127.0.0.1", ips)
        self.assertNotIn("198.18.0.1", ips)

    def test_websocket_push_click_ack_backpressure_and_whitelist(self):
        import json
        import struct

        gate_captcha = threading.Event()
        gate_finish = threading.Event()
        observed = {"clicks": []}

        with tempfile.TemporaryDirectory() as tmp:
            shot_file = Path(tmp) / "fail.png"
            shot_file.write_bytes(b"\x89PNG\r\n\x1a\n")

            store = KeyStore(Path(tmp) / "audit.db")
            store.create_keys(count=0, max_attempts=2, custom_keys=["GV-WS-OK"])

            def ws_runner(
                *,
                email,
                password,
                totp_secret,
                profile_base_dir,
                proxy,
                controller,
                headless=False,
                interaction_timeout_sec=300.0,
                max_task_duration_sec=300.0,
            ):
                controller.set_state("running", "正在初始化...")
                gate_captcha.wait(timeout=3.0)
                controller.set_state("need_captcha", "请点击人机验证")
                controller.update_frame(b"\xff\xd8\xff\xe0FRAME_1", fmt="jpeg")
                observed["clicks"].append(controller.click_queue.get(timeout=3.0))
                # 连续刷入多帧，验证在未 ACK 前不会无界堆积，ACK 后合并推最新帧
                controller.update_frame(b"\xff\xd8\xff\xe0FRAME_2", fmt="jpeg")
                controller.update_frame(b"\xff\xd8\xff\xe0FRAME_3", fmt="jpeg")
                gate_finish.wait(timeout=3.0)
                controller.set_state("success", "WS核验通过")
                return GoogleLoginResult(True, "WS核验通过", str(profile_base_dir))

            manager = LoginTaskManager(
                key_store=store,
                profile_base_dir=tmp,
                max_task_duration_sec=30.0,
                task_runner=ws_runner,
            )
            client = TestClient(create_app(manager))

            try:
                # 1. 不存在的任务 WS 应返回 4404 并关闭
                with self.assertRaises(Exception):
                    with client.websocket_connect("/ws/tasks/nonexistent") as bad_ws:
                        bad_ws.receive_text()

                # 2. 创建任务并连接 WebSocket
                resp = client.post(
                    "/api/tasks",
                    json={"access_key": "GV-WS-OK", "email": "wsuser@gmail.com", "password": "ws-secret-password"},
                )
                self.assertEqual(resp.status_code, 200)
                tid = resp.json()["task_id"]

                with client.websocket_connect(f"/ws/tasks/{tid}") as ws:
                    # 初始 state 推送不得泄露密码/邮箱/目录
                    init_msg = json.loads(ws.receive_text())
                    self.assertEqual(init_msg["type"], "state")
                    self.assertNotIn("ws-secret-password", json.dumps(init_msg))
                    self.assertNotIn("wsuser@gmail.com", json.dumps(init_msg))
                    self.assertNotIn("profile_dir", init_msg)

                    # ping/pong 延迟测速
                    ws.send_text(json.dumps({"type": "ping", "ts": 123456}))
                    pong_msg = json.loads(ws.receive_text())
                    self.assertEqual(pong_msg, {"type": "pong", "ts": 123456})

                    # 放行进入 need_captcha，接收第 1 个二进制帧
                    gate_captcha.set()
                    got_frame_1 = None
                    for _ in range(10):
                        raw = ws.receive()
                        if raw.get("type") == "websocket.send" or "bytes" in raw or "text" in raw:
                            if raw.get("bytes"):
                                got_frame_1 = raw["bytes"]
                                break
                    self.assertIsNotNone(got_frame_1)
                    seq1, fmt1 = struct.unpack(">IB", got_frame_1[:5])
                    self.assertEqual(seq1, 1)
                    self.assertEqual(fmt1, 0)
                    self.assertEqual(got_frame_1[5:], b"\xff\xd8\xff\xe0FRAME_1")

                    # 验证 /frame 接口不被 GZip 压缩
                    http_frame = client.get(f"/api/tasks/{tid}/frame", headers={"Accept-Encoding": "gzip"})
                    self.assertEqual(http_frame.status_code, 200)
                    self.assertNotEqual(http_frame.headers.get("content-encoding"), "gzip")

                    # 通过 WebSocket 发送 ACK + 点击，触发第 2/3 帧合并后只推最新帧 FRAME_3
                    ws.send_text(json.dumps({"type": "ack", "seq": seq1}))
                    ws.send_text(json.dumps({"type": "click", "nx": 0.42, "ny": 0.73}))

                    got_latest = None
                    for _ in range(10):
                        raw = ws.receive()
                        if raw.get("bytes"):
                            got_latest = raw["bytes"]
                            break
                    self.assertIsNotNone(got_latest)
                    seq_last, _fmt_last = struct.unpack(">IB", got_latest[:5])
                    self.assertEqual(seq_last, 3)
                    self.assertEqual(got_latest[5:], b"\xff\xd8\xff\xe0FRAME_3")
                    ws.send_text(json.dumps({"type": "ack", "seq": seq_last}))

                    gate_finish.set()
                    final_state = None
                    for _ in range(10):
                        raw = ws.receive()
                        if raw.get("text"):
                            msg = json.loads(raw["text"])
                            if msg.get("state") == "success":
                                final_state = msg
                                break
                    self.assertIsNotNone(final_state)
                    self.assertEqual(final_state["message"], "WS核验通过")

                self.assertEqual(len(observed["clicks"]), 1)
                self.assertAlmostEqual(observed["clicks"][0][0], 0.42, places=2)
                self.assertAlmostEqual(observed["clicks"][0][1], 0.73, places=2)
            finally:
                gate_captcha.set()
                gate_finish.set()
                manager._executor.shutdown(wait=True)

    def test_web_server_enforces_max_task_duration_on_stuck_runner(self):
        release_runner = threading.Event()
        with tempfile.TemporaryDirectory() as tmp:
            store = KeyStore(Path(tmp) / "audit.db")
            store.create_keys(count=0, max_attempts=2, custom_keys=["GV-TO-01"])

            def slow_runner(**_kwargs):
                release_runner.wait(timeout=3.0)
                return GoogleLoginResult(True, "太晚了不应该算成功", str(tmp))

            manager = LoginTaskManager(
                key_store=store,
                profile_base_dir=tmp,
                max_task_duration_sec=0.2,
                task_runner=slow_runner,
            )
            client = TestClient(create_app(manager))
            try:
                resp = client.post(
                    "/api/tasks",
                    json={"access_key": "GV-TO-01", "email": "to@gmail.com", "password": "pw"},
                )
                self.assertEqual(resp.status_code, 200)
                tid = resp.json()["task_id"]

                snap = {}
                for _ in range(40):
                    snap = client.get(f"/api/tasks/{tid}").json()
                    if snap.get("state") == "failed":
                        break
                    time.sleep(0.03)
                self.assertEqual(snap.get("state"), "failed")
                self.assertTrue(snap.get("timed_out"))
                self.assertIn("总时限", snap.get("message", ""))

                release_runner.set()
                manager._executor.shutdown(wait=True)

                info = store.inspect_key("GV-TO-01")
                self.assertEqual(info["status"], "retryable")
                self.assertEqual(info["logs"][0]["status"], "failed")
            finally:
                release_runner.set()
                manager._executor.shutdown(wait=True)

    def test_resolve_client_ip_trusts_forwarding_only_from_loopback_proxy(self):
        class _DummyClient:
            def __init__(self, host: str) -> None:
                self.host = host

        class _DummyReq:
            def __init__(self, host: str, headers: dict) -> None:
                self.client = _DummyClient(host)
                self.headers = headers

        # 1. 非本机回环直连不可伪造 X-Real-IP / X-Forwarded-For
        self.assertEqual(
            _resolve_client_ip(_DummyReq("203.0.113.5", {"x-real-ip": "1.2.3.4", "x-forwarded-for": "5.6.7.8"})),
            "203.0.113.5",
        )
        # 2. 本机 frpc/Nginx 回环转发优先采信 X-Real-IP
        self.assertEqual(
            _resolve_client_ip(_DummyReq("127.0.0.1", {"x-real-ip": "114.114.114.114", "x-forwarded-for": "9.9.9.9, 8.8.8.8"})),
            "114.114.114.114",
        )
        # 3. 仅有 X-Forwarded-For 时取最右侧非回环项（防止客户端左端伪造）
        self.assertEqual(
            _resolve_client_ip(_DummyReq("::1", {"x-forwarded-for": "6.6.6.6, 223.5.5.5, 127.0.0.1"})),
            "223.5.5.5",
        )
        # 4. 非法头格式安全回退至 peer IP
        self.assertEqual(
            _resolve_client_ip(_DummyReq("127.0.0.1", {"x-real-ip": "not-an-ip"})),
            "127.0.0.1",
        )

    def test_tunnel_supervisor_lifecycle_and_unconfigured_noop(self):
        import io

        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "frpc.exe"
            cfg = Path(tmp) / "frpc.toml"
            sup_empty = TunnelSupervisor(exe_path=exe, config_path=cfg)
            self.assertFalse(sup_empty.is_configured())
            self.assertFalse(sup_empty.start())

            exe.write_text("dummy", encoding="utf-8")
            cfg.write_text("serverAddr = '127.0.0.1'", encoding="utf-8")

            spawned = []

            class _FakeProc:
                def __init__(self) -> None:
                    self.stdout = io.StringIO("2026-12-01 [I] [proxy] start proxy success\n")
                    self.terminated = False
                    self._rc = None

                def poll(self):
                    return self._rc

                def wait(self, timeout=None):
                    if self.terminated:
                        self._rc = 0
                        return 0
                    time.sleep(0.05)
                    self._rc = 0
                    return 0

                def terminate(self):
                    self.terminated = True
                    self._rc = 0

                def kill(self):
                    self.terminated = True
                    self._rc = -9

            def fake_popen(cmd, **_kwargs):
                p = _FakeProc()
                spawned.append((cmd, p))
                return p

            sup = TunnelSupervisor(
                exe_path=exe,
                config_path=cfg,
                public_url="https://ai.easyeverything.cn",
                restart_delay_sec=0.2,
                popen_fn=fake_popen,
            )
            self.assertTrue(sup.start())
            for _ in range(40):
                if len(spawned) >= 1 and sup._connected:
                    break
                time.sleep(0.02)
            self.assertGreaterEqual(len(spawned), 1)
            self.assertEqual(spawned[0][0], [str(exe), "-c", str(cfg)])
            sup.stop()
            self.assertIsNone(sup._proc)

    def test_security_hardening_frontend_zoom_and_hd_frame_defaults(self):
        from contextlib import ExitStack
        import json

        from tools.google_login.login import (
            CAPTCHA_FRAME_JPEG_QUALITY,
            CAPTCHA_SCREENCAST_MAX_HEIGHT,
            CAPTCHA_SCREENCAST_MAX_WIDTH,
            CAPTCHA_SCREENCAST_QUALITY,
        )
        from tools.google_login.web_server import WS_MAX_CONNS_PER_IP, WS_MAX_MSG_BYTES

        # 1. 验证人机交互画质恢复为清晰档
        self.assertEqual(CAPTCHA_FRAME_JPEG_QUALITY, 82)
        self.assertEqual(CAPTCHA_SCREENCAST_QUALITY, 82)
        self.assertEqual(CAPTCHA_SCREENCAST_MAX_WIDTH, 1280)
        self.assertEqual(CAPTCHA_SCREENCAST_MAX_HEIGHT, 820)

        gate = threading.Event()
        with tempfile.TemporaryDirectory() as tmp:
            store = KeyStore(Path(tmp) / "audit.db")
            store.create_keys(count=0, max_attempts=2, custom_keys=["GV-SEC-01"])

            def hold_runner(
                *, email, password, totp_secret, profile_base_dir, proxy, controller, headless=False, interaction_timeout_sec=300.0
            ):
                controller.set_state("running", "正在验证")
                gate.wait(timeout=4.0)
                controller.set_state("success", "验证完成")
                return GoogleLoginResult(True, "验证完成", str(profile_base_dir))

            manager = LoginTaskManager(key_store=store, profile_base_dir=tmp, task_runner=hold_runner)
            client = TestClient(create_app(manager))
            try:
                # 2. 关闭 Swagger / ReDoc / OpenAPI 文档暴露
                self.assertEqual(client.get("/docs").status_code, 404)
                self.assertEqual(client.get("/redoc").status_code, 404)
                self.assertEqual(client.get("/openapi.json").status_code, 404)

                # 3. 首页允许页面缩放且包含验证码放大控制与禁止用词检查
                home = client.get("/")
                self.assertEqual(home.status_code, 200)
                self.assertIn("user-scalable=yes", home.text)
                self.assertIn('data-zoom="1.6"', home.text)
                self.assertIn('data-zoom="2.2"', home.text)
                self.assertIn("双指放大/缩小网页", home.text)
                for forbidden in (
                    "隔离",
                    "节点",
                    "画布",
                    "解除当前环境",
                    "系统时间",
                    "核验通道",
                ):
                    self.assertNotIn(forbidden, home.text)

                # 4. 单 IP WebSocket 并发限制（超过上限返回 4429 关闭）与超长消息安全丢弃
                created = client.post(
                    "/api/tasks",
                    json={"access_key": "GV-SEC-01", "email": "sec@gmail.com", "password": "pw"},
                )
                self.assertEqual(created.status_code, 200)
                tid = created.json()["task_id"]

                with ExitStack() as stack:
                    conns = []
                    for _ in range(WS_MAX_CONNS_PER_IP):
                        ws_conn = stack.enter_context(client.websocket_connect(f"/ws/tasks/{tid}"))
                        _ = ws_conn.receive_text()
                        conns.append(ws_conn)

                    # 发送超长消息后仍正常响应 ping（不被异常断开）
                    conns[0].send_text("x" * (WS_MAX_MSG_BYTES + 128))
                    conns[0].send_text(json.dumps({"type": "ping", "ts": 7788}))
                    self.assertEqual(json.loads(conns[0].receive_text()), {"type": "pong", "ts": 7788})

                    # 超过 WS_MAX_CONNS_PER_IP 的连接应被拒绝（4429）
                    with self.assertRaises(Exception) as ctx:
                        with client.websocket_connect(f"/ws/tasks/{tid}") as extra_ws:
                            extra_ws.receive_text()
                    self.assertEqual(getattr(ctx.exception, "code", None), 4429)
            finally:
                gate.set()
                manager._executor.shutdown(wait=True)

    def test_ops_stats_collects_ledger_funnel_failures_and_filters_testclient(self):
        from datetime import datetime
        from tools.google_login.key_store import TZ_CN
        from tools.google_login.ops_stats import collect_ops_stats, format_ops_report

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            db_path = tmp_dir / "missing_audit.db"
            audit_log = tmp_dir / "audit.log"
            shot_dir = tmp_dir / "shots"
            shot_dir.mkdir(parents=True, exist_ok=True)

            # 1. 数据库尚不存在时应安全返回零值报表且不自动创建空库
            empty_report = collect_ops_stats(
                db_path=db_path,
                audit_log_path=audit_log,
                screenshot_dir=shot_dir,
            )
            self.assertFalse(empty_report["db_exists"])
            self.assertFalse(db_path.exists())
            self.assertIn("尚未检测到审计数据库", format_ops_report(empty_report))

            # 2. 构造真实台账数据（成功、人机后成功、密码错失败带截图、主动取消）与审计拒码日志
            store = KeyStore(db_path)
            store.create_keys(count=0, max_attempts=3, custom_keys=["GV-STAT-1", "GV-STAT-2", "GV-STAT-3"])

            store.acquire_for_task("GV-STAT-1", "ok1@gmail.com", "t-ok-1", client_ip="114.114.114.114")
            store.append_event("t-ok-1", "need_captcha", "请点击验证")
            store.finish_task("GV-STAT-1", "t-ok-1", success=True, message="验证通过")

            shot_file = shot_dir / "fail_pw.png"
            shot_file.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)
            store.acquire_for_task("GV-STAT-2", "bad@gmail.com", "t-fail-1", client_ip="223.5.5.5")
            store.append_event("t-fail-1", "need_phone", "请输入手机号")
            store.finish_task(
                "GV-STAT-2",
                "t-fail-1",
                success=False,
                message="账号密码错误，请核对后重试",
                screenshot_path=str(shot_file),
            )

            store.acquire_for_task("GV-STAT-3", "can@gmail.com", "t-cancel-1", client_ip="223.5.5.5")
            store.finish_task(
                "GV-STAT-3",
                "t-cancel-1",
                success=False,
                message="排队期间已取消，未消耗本次次数",
                error_tag="cancelled",
                refund_attempt=True,
            )

            today_str = datetime.now(tz=TZ_CN).date().isoformat()
            audit_log.write_text(
                "\n".join(
                    [
                        f"{today_str} 10:00:01,000 | WARNING | [Audit/拒绝] 无效密钥尝试 | ip=testclient | email=unit@gmail.com",
                        f"{today_str} 10:00:02,000 | WARNING | [Audit/拒绝] 无效密钥尝试 | ip=1.2.3.4 | email=bad@gmail.com",
                        f"{today_str} 10:00:03,000 | WARNING | [Audit/拒绝] 跨账号使用密钥 | key=GV-STAT-1 | 已绑=a | 尝试=b | ip=1.2.3.4",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )

            report = collect_ops_stats(
                db_path=db_path,
                audit_log_path=audit_log,
                screenshot_dir=shot_dir,
                days=7,
                recent_limit=5,
            )
            self.assertTrue(report["db_exists"])
            self.assertEqual(report["keys"]["total"], 3)
            self.assertEqual(report["keys"]["usable"], 2)  # GV-STAT-2 (retryable) + GV-STAT-3 (unused after refund)
            self.assertEqual(report["tasks"]["all"]["total"], 3)
            self.assertEqual(report["tasks"]["all"]["success"], 1)
            self.assertEqual(report["tasks"]["all"]["failed"], 1)
            self.assertEqual(report["tasks"]["all"]["cancelled"], 1)
            self.assertEqual(report["tasks"]["all"]["success_rate_pct"], 50.0)
            self.assertEqual(report["funnel"]["reached_captcha"], 1)
            self.assertEqual(report["funnel"]["captcha_success"], 1)
            self.assertEqual(report["funnel"]["reached_phone"], 1)
            self.assertEqual(report["funnel"]["phone_success"], 0)
            self.assertEqual(report["security"]["today_invalid_key_hits"], 1)  # 已排除 ip=testclient
            self.assertEqual(report["security"]["today_cross_account_hits"], 1)
            self.assertEqual(report["storage"]["screenshot_count"], 1)

            text = format_ops_report(report)
            self.assertIn("Google 账号验证运营统计总览", text)
            self.assertIn("账号密码错误", text)
            self.assertIn("1.2.3.4(1次)", text)


class TestProductionRegressions(unittest.TestCase):
    def _auth_cookies(self):
        return [
            {"name": "SID", "value": "sid"},
            {"name": "SAPISID", "value": "sapisid"},
            {"name": "__Secure-1PSID", "value": "1psid"},
        ]

    def _fake_chrome_cm(self, ctx, page):
        @contextmanager
        def _cm(_profile_dir, _proxy, *, headless=True, **_kwargs):
            yield ctx, page
        return _cm

    def test_passkey_speedbump_clicks_dismiss_not_continue_zh_and_en(self):
        for dismiss_label, continue_label, body in (
            ("以后再说", "继续", "更快登录 创建通行密钥"),
            ("Not now", "Continue", "Sign in faster with passkeys"),
        ):
            ctx = _FakeContext()
            clicked_targets = []

            def make_handler(d_lbl, c_lbl, b_txt):
                def handler(p: _FakePage, event: str, target: str):
                    if event == "goto":
                        p.url = "https://accounts.google.com/v3/signin/identifier"
                        p.visible_selectors = {"input#identifierId", "#identifierNext button"}
                    elif event == "click" and "#identifierNext" in target:
                        p.url = "https://accounts.google.com/v3/signin/challenge/pwd"
                        p.visible_selectors = {'input[name="Passwd"]', "#passwordNext button"}
                    elif event == "click" and "#passwordNext" in target:
                        ctx.cookie_list = self._auth_cookies()
                        p.url = "https://accounts.google.com/v3/signin/speedbump/passkeyenrollment?flowName=GlifWebSignIn"
                        p.visible_selectors = set()
                        p.visible_buttons = {d_lbl: True, c_lbl: True}
                        p.body_text = b_txt
                    elif event == "click":
                        clicked_targets.append(target)
                        if d_lbl.lower() in target.lower():
                            p.url = GOOGLE_VERIFY_URL
                            p.visible_buttons = {}
                            p.body_text = "youmeiyou09@gmail.com"
                return handler

            page = _FakePage(ctx, step_handler=make_handler(dismiss_label, continue_label, body))
            with tempfile.TemporaryDirectory() as tmp, patch(
                "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
            ), patch("tools.google_login.login._human_pause", return_value=None):
                res = login_google_account("youmeiyou09@gmail.com", "pw", profile_base_dir=tmp)

            self.assertTrue(res.success)
            self.assertTrue(any(dismiss_label.lower() in t.lower() for t in clicked_targets))
            self.assertFalse(any(continue_label.lower() in t.lower() for t in clicked_targets))

    def test_gds_recoveryoptions_and_homeaddress_after_sms_dismissed_without_reentering_email(self):
        for gds_url, dismiss_btn, extra_selectors in (
            (
                "https://gds.google.com/web/recoveryoptions?cardIndex=0",
                "取消",
                {'input[type="email"]', 'input[type="tel"]'},
            ),
            (
                "https://gds.google.com/web/homeaddress?cardIndex=0",
                "跳过",
                {'input[type="text"]'},
            ),
            (
                "https://gds.google.com/web/recoveryoptions?hl=en",
                "Cancel",
                {'input[type="email"]'},
            ),
        ):
            ctx = _FakeContext()

            def make_handler(u, btn_lbl, extras):
                def handler(p: _FakePage, event: str, target: str):
                    if event == "goto":
                        p.url = "https://accounts.google.com/v3/signin/challenge/iap/verify"
                        p.visible_selectors = {"input#idvPin", "#idvPreregisteredPhoneNext button"}
                    elif event == "click" and "#idvPreregisteredPhoneNext" in target:
                        p.url = u
                        p.visible_selectors = set(extras)
                        p.visible_buttons = {btn_lbl: True, "保存": True}
                        p.body_text = "确保您始终都能登录"
                    elif event == "click" and btn_lbl.lower() in target.lower():
                        ctx.cookie_list = self._auth_cookies()
                        p.url = GOOGLE_VERIFY_URL
                        p.visible_selectors = set()
                        p.visible_buttons = {}
                        p.body_text = "hershkowitzaben@gmail.com"
                return handler

            page = _FakePage(ctx, step_handler=make_handler(gds_url, dismiss_btn, extra_selectors))
            ctrl = LoginInteractionController("hershkowitzaben@gmail.com")

            def user_sim():
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    if ctrl.snapshot()["state"] == "need_sms_code":
                        ctrl.push_input("need_sms_code", "sms_code", "123456")
                        return
                    time.sleep(0.01)

            t = threading.Thread(target=user_sim, daemon=True)
            t.start()
            with tempfile.TemporaryDirectory() as tmp, patch(
                "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
            ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
                res = login_google_account(
                    "hershkowitzaben@gmail.com",
                    "pw",
                    profile_base_dir=tmp,
                    controller=ctrl,
                )
            t.join(timeout=2.0)

            self.assertTrue(res.success)
            self.assertNotIn('input[type="email"]', page._input_values)

    def test_intro_after_sms_clicks_signin_instead_of_email_timeout(self):
        ctx = _FakeContext()

        def handler(p: _FakePage, event: str, target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/iap/verify"
                p.visible_selectors = {"input#idvPin", "#idvPreregisteredPhoneNext button"}
            elif event == "click" and "#idvPreregisteredPhoneNext" in target:
                p.url = "https://myaccount.google.com/intro/personal-info"
                p.visible_selectors = {'a[href*="accounts.google.com/ServiceLogin"]'}
                p.body_text = "登录"
            elif event == "click" and "ServiceLogin" in target:
                p.url = "https://accounts.google.com/v3/signin/identifier"
                p.visible_selectors = {"input#identifierId", "#identifierNext button"}
            elif event == "click" and "#identifierNext" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/pwd"
                p.visible_selectors = {'input[name="Passwd"]', "#passwordNext button"}
            elif event == "click" and "#passwordNext" in target:
                ctx.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "one7ec@gmail.com"

        page = _FakePage(ctx, step_handler=handler)
        ctrl = LoginInteractionController("one7ec@gmail.com")

        def user_sim():
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if ctrl.snapshot()["state"] == "need_sms_code":
                    ctrl.push_input("need_sms_code", "sms_code", "654321")
                    return
                time.sleep(0.01)

        t = threading.Thread(target=user_sim, daemon=True)
        t.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            res = login_google_account("one7ec@gmail.com", "pw", profile_base_dir=tmp, controller=ctrl)
        t.join(timeout=2.0)

        self.assertTrue(res.success)

    def test_account_recovery_phone_confirm_ignores_static_title_and_surfaces_tail(self):
        for title_text, body_hint in (
            ("账号恢复 为了保护您的账号安全，Google 希望确认是您本人在尝试登录", "手机号码：••• •••• ••70。"),
            ("Account recovery To help keep your account safe", "Confirm the phone number ••• •••• ••70"),
        ):
            ctx = _FakeContext()

            def make_handler(t_txt, b_txt):
                def handler(p: _FakePage, event: str, target: str):
                    if event == "goto":
                        p.url = "https://accounts.google.com/v3/signin/challenge/iap"
                        p.visible_selectors = {"input#phoneNumberId", "#idvanyphonecollectNext button", '[role="alert"]'}
                        p._texts['[role="alert"]'] = t_txt
                        p.body_text = f"{t_txt} {b_txt}"
                    elif event == "click" and "#idvanyphonecollectNext" in target:
                        p.url = "https://accounts.google.com/v3/signin/challenge/iap/verify"
                        p.visible_selectors = {"input#idvPin", "#idvPreregisteredPhoneNext button"}
                        p._texts.clear()
                        p.body_text = "验证码已发送"
                    elif event == "click" and "#idvPreregisteredPhoneNext" in target:
                        ctx.cookie_list = self._auth_cookies()
                        p.url = GOOGLE_VERIFY_URL
                        p.visible_selectors = set()
                        p.body_text = "y51145080@gmail.com"
                return handler

            page = _FakePage(ctx, step_handler=make_handler(title_text, body_hint))
            ctrl = LoginInteractionController("y51145080@gmail.com")
            seen_phone_msg = []

            def user_sim():
                sent_p = False
                sent_s = False
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and not sent_s:
                    snap = ctrl.snapshot()
                    if snap["state"] == "need_phone" and not sent_p:
                        seen_phone_msg.append(snap["message"])
                        sent_p = ctrl.push_input("need_phone", "phone", "13176734670")
                    elif snap["state"] == "need_sms_code" and not sent_s:
                        sent_s = ctrl.push_input("need_sms_code", "sms_code", "112233")
                    time.sleep(0.01)

            t = threading.Thread(target=user_sim, daemon=True)
            t.start()
            with tempfile.TemporaryDirectory() as tmp, patch(
                "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
            ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
                res = login_google_account("y51145080@gmail.com", "pw", profile_base_dir=tmp, controller=ctrl)
            t.join(timeout=2.0)

            self.assertTrue(res.success)
            self.assertTrue(seen_phone_msg and "70" in seen_phone_msg[0])

    def test_preregistered_phone_sms_choice_button_auto_clicks_text_zh_and_en(self):
        for btn_label, body_txt in (
            ("短信", "Google 会将验证码发送到 ••• •••• ••70。"),
            ("Text", "Google will send a verification code to ••• •••• ••70"),
        ):
            ctx = _FakeContext()

            def make_handler(lbl, b_txt):
                def handler(p: _FakePage, event: str, target: str):
                    if event == "goto":
                        p.url = "https://accounts.google.com/v3/signin/challenge/iap"
                        p.visible_selectors = set()
                        p.visible_buttons = {lbl: True, "致电": True}
                        p.body_text = b_txt
                    elif event == "click" and lbl.lower() in target.lower():
                        p.url = "https://accounts.google.com/v3/signin/challenge/iap/verify"
                        p.visible_buttons = {}
                        p.visible_selectors = {"input#idvPin", "#idvPreregisteredPhoneNext button"}
                        p.body_text = b_txt
                    elif event == "click" and "#idvPreregisteredPhoneNext" in target:
                        ctx.cookie_list = self._auth_cookies()
                        p.url = GOOGLE_VERIFY_URL
                        p.visible_selectors = set()
                        p.body_text = "y51145080@gmail.com"
                return handler

            page = _FakePage(ctx, step_handler=make_handler(btn_label, body_txt))
            ctrl = LoginInteractionController("y51145080@gmail.com")
            sms_msgs = []

            def user_sim():
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    snap = ctrl.snapshot()
                    if snap["state"] == "need_sms_code":
                        sms_msgs.append(snap["message"])
                        ctrl.push_input("need_sms_code", "sms_code", "667788")
                        return
                    time.sleep(0.01)

            t = threading.Thread(target=user_sim, daemon=True)
            t.start()
            with tempfile.TemporaryDirectory() as tmp, patch(
                "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
            ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
                res = login_google_account("y51145080@gmail.com", "pw", profile_base_dir=tmp, controller=ctrl)
            t.join(timeout=2.0)

            self.assertTrue(res.success)
            self.assertTrue(sms_msgs and "70" in sms_msgs[0])

    def test_totp_pin_never_misclassified_as_sms_input_even_with_transient_url(self):
        ctx = _FakeContext()
        page = _FakePage(ctx)
        page.url = "https://accounts.google.com/v3/signin/challenge/pwd"
        page.body_text = "从 Google 身份验证器应用获取验证码 输入验证码"
        page.visible_selectors = {'input[type="tel"]'}
        page._attributes['input[type="tel"]'] = [{"id": "totpPin", "name": "totpPin", "type": "tel"}]

        self.assertIsNone(_detect_sms_code_input(page))
        self.assertIsNone(_detect_blocker(page))
        self.assertEqual(_classify_page(page)[0], "other_challenge")

    def test_qr_verify_fails_fast_for_after_sales_zh_and_en(self):
        for body_txt in (
            "使用您的手机扫描二维码 g.co/verify/DUy75Ftf",
            "Scan the QR code with your phone g.co/verify/AbCd123",
        ):
            ctx = _FakeContext()

            def make_handler(b_txt):
                def handler(p: _FakePage, event: str, _target: str):
                    if event == "goto":
                        p.url = "https://accounts.google.com/v3/signin/challenge/iap"
                        p.body_text = b_txt
                return handler

            page = _FakePage(ctx, step_handler=make_handler(body_txt))
            ctrl = LoginInteractionController("yangqiaini98@gmail.com")
            with tempfile.TemporaryDirectory() as tmp, patch(
                "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
            ), patch("tools.google_login.login._human_pause", return_value=None), patch(
                "tools.google_login.login.SCREENSHOT_DIR", Path(tmp) / "shots"
            ):
                res = login_google_account("yangqiaini98@gmail.com", "pw", profile_base_dir=tmp, controller=ctrl)
                self.assertFalse(res.success)
                self.assertEqual(res.error_tag, "qr_verify")
                self.assertIn("扫码", res.message)
                self.assertTrue(Path(res.screenshot_path).is_file())

    def test_device_security_code_guides_user_and_allows_retry(self):
        ctx = _FakeContext()

        def handler(p: _FakePage, event: str, target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/ootp"
                p.visible_selectors = {'input[type="tel"]', "#idvanyphoneverifyNext button"}
                p.body_text = "打开您的 Xiaomi 15 Pro\n打开设置应用\n点按安全性与登录\n输入安全码"
            elif event == "click" and "#idvanyphoneverifyNext" in target:
                entered = p._input_values.get('input[type="tel"]', "")
                if entered == "220383":
                    p.visible_selectors = {'input[type="tel"]', "#idvanyphoneverifyNext button", ".Ekjuhf"}
                    p._texts[".Ekjuhf"] = "位数不正确，请重试。"
                else:
                    ctx.cookie_list = self._auth_cookies()
                    p.url = GOOGLE_VERIFY_URL
                    p.visible_selectors = set()
                    p._texts.clear()
                    p.body_text = "linsichengzzz1@gmail.com"

        page = _FakePage(ctx, step_handler=handler)
        ctrl = LoginInteractionController("linsichengzzz1@gmail.com")
        prompts = []

        def user_sim():
            sent_bad = False
            sent_good = False
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline and not sent_good:
                snap = ctrl.snapshot()
                if snap["state"] == "need_sms_code":
                    msg = snap["message"]
                    if not prompts or prompts[-1] != msg:
                        prompts.append(msg)
                    if not sent_bad:
                        sent_bad = ctrl.push_input("need_sms_code", "sms_code", "220383")
                    elif not sent_good and "位数不正确" in msg:
                        sent_good = ctrl.push_input("need_sms_code", "sms_code", "1234 5678 90")
                time.sleep(0.01)

        t = threading.Thread(target=user_sim, daemon=True)
        t.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            res = login_google_account("linsichengzzz1@gmail.com", "pw", profile_base_dir=tmp, controller=ctrl)
        t.join(timeout=2.0)

        self.assertTrue(res.success)
        self.assertTrue(prompts and "安全码" in prompts[0] and "Xiaomi 15 Pro" in prompts[0])
        self.assertNotIn("短信已发送", prompts[0])
        self.assertEqual(page._input_values.get('input[type="tel"]'), "1234567890")

    def test_timeout_delivers_screenshot_over_websocket(self):
        import json

        ctx = _FakeContext()

        def handler(p: _FakePage, event: str, _target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/iap"
                p.visible_selectors = {"input#phoneNumberId", "#idvanyphonecollectNext button"}

        page = _FakePage(ctx, step_handler=handler)

        with tempfile.TemporaryDirectory() as tmp:
            store = KeyStore(Path(tmp) / "audit.db")
            store.create_keys(count=0, max_attempts=2, custom_keys=["GV-TO-WS"])

            def real_timeout_runner(**kwargs):
                with patch("tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)), patch(
                    "tools.google_login.login.SCREENSHOT_DIR", Path(tmp) / "shots"
                ):
                    return login_google_account(**kwargs, _hard_kill_grace_sec=0.5)

            manager = LoginTaskManager(
                key_store=store,
                profile_base_dir=tmp,
                max_task_duration_sec=0.25,
                task_runner=real_timeout_runner,
            )
            client = TestClient(create_app(manager))
            try:
                resp = client.post(
                    "/api/tasks",
                    json={"access_key": "GV-TO-WS", "email": "ws_to@gmail.com", "password": "pw"},
                )
                self.assertEqual(resp.status_code, 200)
                tid = resp.json()["task_id"]

                final_state = None
                with client.websocket_connect(f"/ws/tasks/{tid}") as ws:
                    for _ in range(25):
                        raw = ws.receive()
                        if raw.get("type") == "websocket.close":
                            break
                        if raw.get("text"):
                            msg = json.loads(raw["text"])
                            if msg.get("state") == "failed":
                                final_state = msg
                                break

                self.assertIsNotNone(final_state)
                self.assertTrue(final_state.get("timed_out"))
                self.assertTrue(final_state.get("has_screenshot"))
                shot_resp = client.get(f"/api/tasks/{tid}/screenshot")
                self.assertEqual(shot_resp.status_code, 200)
                self.assertEqual(shot_resp.headers["content-type"], "image/png")
            finally:
                manager._executor.shutdown(wait=True)

    def test_tiered_heartbeat_extends_only_for_external_input_states(self):
        ctrl = LoginInteractionController("hb@gmail.com", heartbeat_timeout_sec=45.0)
        self.assertEqual(ctrl.heartbeat_timeout_sec, 45.0)
        self.assertEqual(ctrl.external_heartbeat_timeout_sec, 120.0)
        with ctrl._lock:
            ctrl.last_poll_mono = time.monotonic() - 60.0
        # 排队阶段超过 45s 应判定超时回收
        self.assertTrue(ctrl.is_heartbeat_stale())

        ctrl.state = "need_sms_code"
        # 等待手机短信/安全码阶段 60s < 120s 不应误杀
        self.assertFalse(ctrl.is_heartbeat_stale())
        with ctrl._lock:
            ctrl.last_poll_mono = time.monotonic() - 125.0
        self.assertTrue(ctrl.is_heartbeat_stale())

    def test_account_disabled_waits_for_body_render_before_screenshot(self):
        ctx = _FakeContext()
        renders = {"polls": 0}

        class _DelayedDisabledPage(_FakePage):
            def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 60000) -> None:
                self.url = "https://accounts.google.com/v3/signin/disabled/explanation"

            def inner_text(self, selector: str, timeout: int = 0) -> str:
                if selector == "body":
                    renders["polls"] += 1
                    if renders["polls"] >= 3:
                        self.body_text = "您的账号已被停用"
                return self.body_text

        page = _DelayedDisabledPage(ctx)
        page.url = "https://accounts.google.com/v3/signin/disabled/explanation"
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", return_value=None), patch(
            "tools.google_login.login.SCREENSHOT_DIR", Path(tmp) / "shots"
        ):
            res = login_google_account("lowgeorge802@gmail.com", "pw", profile_base_dir=tmp)

            self.assertFalse(res.success)
            self.assertEqual(res.error_tag, "account_disabled")
            self.assertEqual(page.body_text, "您的账号已被停用")
            self.assertTrue(Path(res.screenshot_path).is_file())


class TestProxyManager(unittest.TestCase):
    def test_load_and_select_profile_proxies_filters_info_and_dedups(self):
        import yaml
        from tools.google_login.proxy_manager import load_profile_proxies, select_profile_proxies

        sample = {
            "proxies": [
                {"name": "剩余流量：202.79 GB", "type": "trojan", "server": "1.1.1.1", "port": 443},
                {"name": "套餐到期：长期有效", "type": "trojan", "server": "1.1.1.1", "port": 443},
                {"name": "🇭🇰【亚洲】香港03丨专线【3x】", "type": "trojan", "server": "hk3.example", "port": 55035},
                {"name": "🇭🇰【亚洲】香港04丨专线【3x】", "type": "trojan", "server": "hk4.example", "port": 55035},
                {"name": "🇹🇼【亚洲】台湾03丨专线【3x】", "type": "trojan", "server": "tw3.example", "port": 54212},
            ]
        }
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sub.yml"
            p.write_text(yaml.safe_dump(sample, allow_unicode=True), encoding="utf-8")

            loaded = load_profile_proxies(p)
            self.assertEqual(len(loaded), 3)
            self.assertFalse(any("剩余流量" in x["name"] or "套餐到期" in x["name"] for x in loaded))

            # 主用关键词 + 备用重复命中自动去重，保持首选顺序
            picked = select_profile_proxies(loaded, "香港04", ["香港04", "香港03", "不存在节点"])
            self.assertEqual(
                [x["name"] for x in picked],
                ["🇭🇰【亚洲】香港04丨专线【3x】", "🇭🇰【亚洲】香港03丨专线【3x】"],
            )

            # 无任何匹配时 Fail-Closed 抛出 ValueError
            with self.assertRaises(ValueError):
                select_profile_proxies(loaded, "不存在节点", [])

    def test_build_runtime_clash_config_isolates_loopback_dns_and_fallback(self):
        from tools.google_login.proxy_manager import build_runtime_clash_config

        multi_cfg = build_runtime_clash_config(
            [
                {"name": "HK04", "type": "trojan", "server": "s1", "port": 443},
                {"name": "HK03", "type": "trojan", "server": "s2", "port": 443},
            ],
            listen_port=17890,
            interface_name="以太网",
        )
        self.assertEqual(multi_cfg["mixed-port"], 17890)
        self.assertEqual(multi_cfg["bind-address"], "127.0.0.1")
        self.assertIs(multi_cfg["allow-lan"], False)
        self.assertEqual(multi_cfg["interface-name"], "以太网")
        self.assertNotIn("external-controller", multi_cfg)
        self.assertTrue(multi_cfg["dns"]["enable"])
        self.assertNotIn("enhanced-mode", multi_cfg["dns"])
        self.assertEqual(multi_cfg["proxy-groups"][0]["type"], "fallback")
        self.assertEqual(multi_cfg["proxy-groups"][0]["interval"], 30)
        self.assertIs(multi_cfg["proxy-groups"][0]["lazy"], False)
        self.assertEqual(multi_cfg["proxy-groups"][0]["proxies"], ["HK04", "HK03"])

        single_cfg = build_runtime_clash_config(
            [{"name": "HK04", "type": "trojan", "server": "s1", "port": 443}],
            listen_port=17890,
        )
        self.assertEqual(single_cfg["proxy-groups"][0]["type"], "select")
        self.assertNotIn("interface-name", single_cfg)

    def test_virtual_nic_filter_and_supervisor_lifecycle(self):
        import socket
        import sys
        import types
        import yaml
        from tools.google_login.proxy_manager import (
            DedicatedProxySupervisor,
            _is_virtual_nic,
            detect_physical_interface,
        )

        self.assertTrue(_is_virtual_nic("Clash", "Clash Tunnel"))
        self.assertTrue(_is_virtual_nic("vEthernet (WSL)", "Hyper-V Virtual Ethernet Adapter"))
        self.assertTrue(_is_virtual_nic("Loopback Pseudo-Interface 1", ""))
        self.assertFalse(_is_virtual_nic("以太网", "Intel(R) Ethernet Controller"))
        if sys.platform == "win32":
            self.assertNotIn("\ufffd", detect_physical_interface())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            clash_exe = tmp_dir / "clash-win64.exe"
            clash_exe.write_text("dummy", encoding="utf-8")
            mmdb = tmp_dir / "Country.mmdb"
            mmdb.write_bytes(b"MMDB")
            profile = tmp_dir / "profile.yml"
            profile.write_text(
                yaml.safe_dump(
                    {
                        "proxies": [
                            {"name": "🇭🇰 香港04", "type": "trojan", "server": "a.com", "port": 443},
                            {"name": "🇭🇰 香港03", "type": "trojan", "server": "b.com", "port": 443},
                        ]
                    },
                    allow_unicode=True,
                ),
                encoding="utf-8",
            )
            work_dir = tmp_dir / "proxy_work"

            run_calls = []
            spawned = []

            def fake_run(cmd, **_kwargs):
                run_calls.append(cmd)
                return types.SimpleNamespace(returncode=0, stdout="ok", stderr="")

            class _FakeProc:
                def __init__(self):
                    self.rc = None

                def poll(self):
                    return self.rc

                def wait(self, timeout=None):
                    if self.rc is None:
                        time.sleep(0.05)
                        self.rc = 0
                    return self.rc

                def terminate(self):
                    self.rc = 0

                def kill(self):
                    self.rc = -9

            def fake_popen(cmd, **_kwargs):
                p = _FakeProc()
                spawned.append(cmd)
                return p

            # 占用一个本地端口触发就绪检测通过（无需真启动 clash）
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.bind(("127.0.0.1", 0))
            srv.listen(1)
            port = srv.getsockname()[1]
            try:
                sup = DedicatedProxySupervisor(
                    clash_exe=clash_exe,
                    profile_path=profile,
                    primary_node="香港04",
                    fallback_nodes=["香港03"],
                    listen_port=port,
                    interface_name="auto",
                    work_dir=work_dir,
                    mmdb_source=mmdb,
                    restart_delay_sec=0.2,
                    popen_fn=fake_popen,
                    run_fn=fake_run,
                    interface_detector=lambda: "以太网",
                )
                self.assertTrue(sup.start(wait_ready_sec=2.0))
                self.assertEqual(sup.proxy_url, f"http://127.0.0.1:{port}")
                self.assertEqual(sup.selected_node_names, ["🇭🇰 香港04", "🇭🇰 香港03"])
                self.assertEqual(sup.resolved_interface, "以太网")
                self.assertTrue((work_dir / "Country.mmdb").is_file())
                self.assertTrue((work_dir / "runtime_config.yaml").is_file())
                self.assertEqual(len(run_calls), 1)
                self.assertIn("-t", run_calls[0])
                self.assertGreaterEqual(len(spawned), 1)
                sup.stop()
                self.assertIsNone(sup._proc)
            finally:
                srv.close()

    def test_proxy_health_check_caching_cooldown_and_recovery(self):
        from tools.google_login.proxy_manager import make_cached_proxy_checker

        outcomes = [
            (True, 180, ""),
            (False, -1, "WinError 10054"),
            (True, 220, ""),
        ]
        probe_calls = {"cnt": 0}

        def fake_probe(_proxy_url, *, timeout_sec=3.0):
            idx = min(probe_calls["cnt"], len(outcomes) - 1)
            probe_calls["cnt"] += 1
            return outcomes[idx]

        with patch("tools.google_login.proxy_manager.probe_proxy_connectivity", side_effect=fake_probe):
            checker = make_cached_proxy_checker(
                "http://127.0.0.1:17890",
                timeout_sec=1.0,
                healthy_ttl_sec=0.06,
                unhealthy_ttl_sec=0.08,
            )
            # 1. 首次健康探测 + 短缓存命中（不重复触发探测）
            self.assertEqual(checker(), (True, ""))
            self.assertEqual(checker(), (True, ""))
            self.assertEqual(probe_calls["cnt"], 1)

            # 2. 健康缓存过期后探测到断网 -> 冷却期内直接拒绝且不高频撞击代理
            time.sleep(0.08)
            ok2, err2 = checker()
            self.assertFalse(ok2)
            self.assertIn("10054", err2)
            self.assertEqual(checker()[0], False)
            self.assertEqual(probe_calls["cnt"], 2)

            # 3. 冷却期过后自动复查并恢复可用
            time.sleep(0.10)
            self.assertEqual(checker(), (True, ""))
            self.assertEqual(probe_calls["cnt"], 3)

    def test_probe_proxy_connectivity_retries_transient_timeout_and_fast_fails_refused(self):
        import urllib.error
        from tools.google_login.proxy_manager import probe_proxy_connectivity

        class _DummyResp:
            def __init__(self, status=204):
                self.status = status
                self.closed = False

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                self.closed = True
                return False

        # 1. 首次握手超时、第二次恢复 -> 自动补测成功且正确释放响应句柄
        resp_ok = _DummyResp(204)
        open_calls = {"cnt": 0}

        class _OpenerTransient:
            def open(self, _url, timeout=0.0):
                open_calls["cnt"] += 1
                if open_calls["cnt"] == 1:
                    raise urllib.error.URLError(TimeoutError("_ssl.c:993: The handshake operation timed out"))
                return resp_ok

        with patch("urllib.request.build_opener", return_value=_OpenerTransient()):
            ok, ms, err = probe_proxy_connectivity(
                "http://127.0.0.1:7891",
                timeout_sec=1.0,
                max_attempts=2,
                retry_delay_sec=0.0,
            )
        self.assertTrue(ok)
        self.assertGreaterEqual(ms, 0)
        self.assertEqual(err, "")
        self.assertEqual(open_calls["cnt"], 2)
        self.assertTrue(resp_ok.closed)

        # 2. 本地代理端口未监听 (ConnectionRefusedError / 10061) -> 立即快速失败不重复等待
        refused_calls = {"cnt": 0}

        class _OpenerRefused:
            def open(self, _url, timeout=0.0):
                refused_calls["cnt"] += 1
                raise urllib.error.URLError(ConnectionRefusedError(10061, "refused"))

        with patch("urllib.request.build_opener", return_value=_OpenerRefused()):
            ok_r, ms_r, err_r = probe_proxy_connectivity(
                "http://127.0.0.1:7891",
                timeout_sec=1.0,
                max_attempts=2,
                retry_delay_sec=0.0,
            )
        self.assertFalse(ok_r)
        self.assertEqual(ms_r, -1)
        self.assertIn("10061", err_r)
        self.assertEqual(refused_calls["cnt"], 1)

        # 3. 连续超时 -> 耗尽次数后 Fail-Closed 返回失败
        timeout_calls = {"cnt": 0}

        class _OpenerTimeout:
            def open(self, _url, timeout=0.0):
                timeout_calls["cnt"] += 1
                raise TimeoutError("The read operation timed out")

        with patch("urllib.request.build_opener", return_value=_OpenerTimeout()):
            ok_t, ms_t, err_t = probe_proxy_connectivity(
                "http://127.0.0.1:7891",
                timeout_sec=1.0,
                max_attempts=2,
                retry_delay_sec=0.0,
            )
        self.assertFalse(ok_t)
        self.assertEqual(ms_t, -1)
        self.assertIn("timed out", err_t)
        self.assertEqual(timeout_calls["cnt"], 2)

    def test_submit_blocked_with_support_contact_when_proxy_unavailable(self):
        health_state = {"ok": False, "err": "ERR_CONNECTION_RESET"}

        with tempfile.TemporaryDirectory() as tmp:
            store = KeyStore(Path(tmp) / "audit.db")
            store.create_keys(count=0, max_attempts=3, custom_keys=["GV-HEALTH-1"])

            def dummy_runner(
                *, email, password, totp_secret, profile_base_dir, proxy, controller, headless=False, interaction_timeout_sec=300.0
            ):
                controller.set_state("success", "ok")
                return GoogleLoginResult(True, "ok", str(profile_base_dir))

            manager = LoginTaskManager(
                key_store=store,
                profile_base_dir=tmp,
                proxy="http://127.0.0.1:17890",
                task_runner=dummy_runner,
                proxy_health_checker=lambda: (health_state["ok"], health_state["err"]),
            )
            client = TestClient(create_app(manager))
            try:
                # 1. 通道不可用时提交直接返回 503 并提示联系客服，且完全不消耗密钥次数/不绑号
                resp_down = client.post(
                    "/api/tasks",
                    json={"access_key": "GV-HEALTH-1", "email": "user@gmail.com", "password": "pw"},
                )
                self.assertEqual(resp_down.status_code, 503)
                detail = resp_down.json()["detail"]
                self.assertIn("重试", detail)
                self.assertIn("联系客服", detail)
                self.assertIn("2290583208", detail)
                self.assertNotIn("2434954452", detail)
                self.assertNotIn("2912883162", detail)
                self.assertIn("不扣次数", detail)

                info_after_reject = store.inspect_key("GV-HEALTH-1")
                self.assertEqual(info_after_reject["status"], "unused")
                self.assertEqual(info_after_reject["used_attempts"], 0)
                self.assertEqual(info_after_reject["bound_email"], "")

                # 2. 通道恢复后同一密钥正常受理并执行
                health_state["ok"] = True
                health_state["err"] = ""
                resp_up = client.post(
                    "/api/tasks",
                    json={"access_key": "GV-HEALTH-1", "email": "user@gmail.com", "password": "pw"},
                )
                self.assertEqual(resp_up.status_code, 200)
                self.assertIn("task_id", resp_up.json())
            finally:
                manager._executor.shutdown(wait=True)

    def test_windows_system_proxy_conflict_detection(self):
        from tools.google_login.proxy_manager import get_windows_system_proxy_conflict

        # 1. 系统代理开启且同端口 7891 -> 发出省流告警
        msg = get_windows_system_proxy_conflict(
            "http://127.0.0.1:7891",
            read_registry_fn=lambda: (1, "127.0.0.1:7891"),
        )
        self.assertIn("7891", msg)
        self.assertIn("系统代理", msg)

        # 2. 系统代理已关闭或指向其他端口 (7890) -> 独占安全，无告警
        self.assertEqual(
            get_windows_system_proxy_conflict(
                "http://127.0.0.1:7891",
                read_registry_fn=lambda: (0, "127.0.0.1:7891"),
            ),
            "",
        )
        self.assertEqual(
            get_windows_system_proxy_conflict(
                "http://127.0.0.1:7891",
                read_registry_fn=lambda: (1, "127.0.0.1:7890"),
            ),
            "",
        )

    def test_browser_lock_reentrancy_and_stale_singleton_cleanup(self):
        from tools._browser_lock import _user_data_dir_lock

        with tempfile.TemporaryDirectory() as tmp:
            profile_dir = Path(tmp) / "acct"
            profile_dir.mkdir(parents=True, exist_ok=True)
            stale = profile_dir / "SingletonLock"
            stale.write_text("stale", encoding="utf-8")

            with _user_data_dir_lock(str(profile_dir), timeout=5) as lk1:
                self.assertEqual(lk1.depth, 1)
                self.assertFalse(stale.exists())
                with _user_data_dir_lock(str(profile_dir), timeout=5) as lk2:
                    self.assertIs(lk1, lk2)
                    self.assertEqual(lk2.depth, 2)
                self.assertEqual(lk1.depth, 1)
            self.assertEqual(lk1.depth, 0)

    def test_open_saved_profile_browser_selection_and_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dir_a = Path(get_account_profile_dir("alice@gmail.com", str(root)))
            dir_b = Path(get_account_profile_dir("bob@gmail.com", str(root)))
            dir_a.mkdir(parents=True, exist_ok=True)
            dir_b.mkdir(parents=True, exist_ok=True)
            dirs = [str(dir_a), str(dir_b)]

            opened_calls = []

            @contextmanager
            def _fake_open_safe_chrome(profile_dir: str, proxy, *, headless: bool = True, lock_timeout_sec: float = 300):
                opened_calls.append((profile_dir, proxy, headless, lock_timeout_sec))
                ctx = _FakeContext()
                ctx.cookie_list = [
                    {"name": "SID", "value": "sid-ok"},
                    {"name": "HSID", "value": "hsid-ok"},
                ]
                pg = _FakePage(ctx)
                # 第一次 wait_for_event("close") 后模拟用户关窗清空 context.pages
                pg.wait_for_event = lambda *_a, **_kw: ctx.pages.clear()
                ctx.pages = [pg]
                yield ctx, pg

            with patch.object(_login_mod, "_open_safe_chrome", side_effect=_fake_open_safe_chrome):
                # 1. 按列表 + 序号选择打开第 2 个目录（headless=False，走指定代理）
                res_idx = open_saved_profile_browser(
                    dirs,
                    index=1,
                    proxy="http://127.0.0.1:7891",
                )
                self.assertTrue(res_idx.success)
                self.assertEqual(Path(res_idx.profile_dir).resolve(), dir_b.resolve())
                self.assertEqual(opened_calls[-1][1], "http://127.0.0.1:7891")
                self.assertFalse(opened_calls[-1][2])

                # 2. 传列表且 index=None 时走交互输入选择
                res_interactive = open_saved_profile_browser(
                    dirs,
                    input_fn=lambda _prompt: "0",
                )
                self.assertTrue(res_interactive.success)
                self.assertEqual(Path(res_interactive.profile_dir).resolve(), dir_a.resolve())
                self.assertIsNone(opened_calls[-1][1])

                # 3. 交互输入 q 取消打开（不触发启动浏览器）
                call_cnt_before_cancel = len(opened_calls)
                res_cancel = open_saved_profile_browser(
                    dirs,
                    input_fn=lambda _prompt: "q",
                )
                self.assertFalse(res_cancel.success)
                self.assertEqual(res_cancel.error_tag, "cancelled")
                self.assertEqual(len(opened_calls), call_cnt_before_cancel)

                # 4. 传邮箱字符串可自动映射至对应目录并保持代理参数
                res_email = open_saved_profile_browser(
                    "alice@gmail.com",
                    profile_base_dir=str(root),
                    proxy="",
                )
                self.assertTrue(res_email.success)
                self.assertEqual(Path(res_email.profile_dir).resolve(), dir_a.resolve())
                self.assertEqual(opened_calls[-1][1], "")

                # 5. 不存在的目录或越界序号 Fail-Closed：绝不自动新建空目录，也绝不启动浏览器
                missing_dir = root / "not_existing_profile"
                call_cnt_before_fail = len(opened_calls)
                res_missing = open_saved_profile_browser(str(missing_dir))
                self.assertFalse(res_missing.success)
                self.assertEqual(res_missing.error_tag, "profile_not_found")
                self.assertFalse(missing_dir.exists())

                res_oob = open_saved_profile_browser(dirs, index=99)
                self.assertFalse(res_oob.success)
                self.assertEqual(res_oob.error_tag, "invalid_selection")
                self.assertEqual(len(opened_calls), call_cnt_before_fail)


class TestStabilityAndInteractionFixes(unittest.TestCase):
    def _auth_cookies(self):
        return [
            {"name": "SID", "value": "sid"},
            {"name": "SAPISID", "value": "sapisid"},
            {"name": "__Secure-1PSID", "value": "1psid"},
        ]

    def _fake_chrome_cm(self, ctx, page):
        @contextmanager
        def _cm(_profile_dir, _proxy, *, headless=True, **_kwargs):
            yield ctx, page
        return _cm

    def test_gmail_dot_normalization_logged_in_and_rejects_other_account(self):
        ctx = _FakeContext()
        ctx.cookie_list = self._auth_cookies()
        page = _FakePage(ctx)
        page.url = GOOGLE_VERIFY_URL
        page.body_text = "Personal info Email m67447656@gmail.com"

        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", return_value=None):
            res_dot = login_google_account("m6744.7656@gmail.com", "pw", profile_base_dir=tmp)
            self.assertTrue(res_dot.success)
            self.assertEqual(_login_mod._canonical_email("User.Name+tag@googlemail.com"), "username@gmail.com")
            self.assertFalse(_login_mod._is_logged_in(page, ctx, "other6744.7656@gmail.com"))

    def test_selfie_interstitial_dismissed_zh_and_en_after_sms(self):
        for target_url, dismiss_label, continue_label, body in (
            (
                "https://accounts.google.com/v3/signin/speedbump/selfie",
                "以后再说",
                "继续",
                "添加人脸视频以用于登录账号 给自己拍摄一个面部短视频",
            ),
            (
                "https://accounts.google.com/signin/v2/challenge/onboarding",
                "Not now",
                "Continue",
                "Add a selfie, just in case Take a short video of your face",
            ),
            (
                "https://accounts.google.com/v3/signin/challenge/onboarding",
                "Not now",
                "Continue",
                "Take a selfie, add a way to sign in Take a short video of your face",
            ),
        ):
            ctx = _FakeContext()
            clicked_targets = []

            def make_handler(u, d_lbl, c_lbl, b_txt):
                def handler(p: _FakePage, event: str, target: str):
                    if event == "goto":
                        p.url = "https://accounts.google.com/v3/signin/challenge/iap/verify"
                        p.visible_selectors = {"input#idvPin", "#idvPreregisteredPhoneNext button"}
                    elif event == "click" and "#idvPreregisteredPhoneNext" in target:
                        ctx.cookie_list = self._auth_cookies()
                        p.url = u
                        p.visible_selectors = set()
                        p.visible_buttons = {d_lbl: True, c_lbl: True}
                        p.body_text = b_txt
                    elif event == "click":
                        clicked_targets.append(target)
                        if d_lbl.lower() in target.lower():
                            p.url = GOOGLE_VERIFY_URL
                            p.visible_buttons = {}
                            p.body_text = "coan1120@gmail.com"
                return handler

            page = _FakePage(ctx, step_handler=make_handler(target_url, dismiss_label, continue_label, body))
            ctrl = LoginInteractionController("coan1120@gmail.com")

            def user_sim():
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    if ctrl.snapshot()["state"] == "need_sms_code":
                        ctrl.push_input("need_sms_code", "sms_code", "654321")
                        return
                    time.sleep(0.01)

            t = threading.Thread(target=user_sim, daemon=True)
            t.start()
            with tempfile.TemporaryDirectory() as tmp, patch(
                "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
            ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
                res = login_google_account("coan1120@gmail.com", "pw", profile_base_dir=tmp, controller=ctrl)
            t.join(timeout=2.0)

            self.assertTrue(res.success)
            self.assertTrue(any(dismiss_label.lower() in t.lower() for t in clicked_targets))
            self.assertFalse(any(continue_label.lower() in t.lower() for t in clicked_targets))

    def test_second_need_captcha_over_same_websocket_delivers_monotonic_frames(self):
        import json
        import struct

        gate_cap1 = threading.Event()
        gate_cap2 = threading.Event()
        gate_done = threading.Event()

        with tempfile.TemporaryDirectory() as tmp:
            store = KeyStore(Path(tmp) / "audit.db")
            store.create_keys(count=0, max_attempts=2, custom_keys=["GV-CAP2-WS"])

            def ws_runner(
                *, email, password, totp_secret, profile_base_dir, proxy, controller, headless=False, interaction_timeout_sec=300.0, max_task_duration_sec=300.0
            ):
                gate_cap1.wait(timeout=3.0)
                controller.set_state("need_captcha", "第1次人机验证")
                controller.update_frame(b"\xff\xd8\xff\xe0CAP1_A", fmt="jpeg")
                controller.update_frame(b"\xff\xd8\xff\xe0CAP1_B", fmt="jpeg")
                _ = controller.click_queue.get(timeout=3.0)
                controller.set_state("need_phone", "请输入手机号")
                controller.set_state("need_sms_code", "请输入短信")
                gate_cap2.wait(timeout=3.0)
                controller.set_state("need_captcha", "第2次人机验证")
                controller.update_frame(b"\xff\xd8\xff\xe0CAP2_FIRST", fmt="jpeg")
                gate_done.wait(timeout=3.0)
                controller.set_state("success", "通过")
                return GoogleLoginResult(True, "通过", str(profile_base_dir))

            manager = LoginTaskManager(key_store=store, profile_base_dir=tmp, task_runner=ws_runner)
            client = TestClient(create_app(manager))
            try:
                resp = client.post(
                    "/api/tasks",
                    json={"access_key": "GV-CAP2-WS", "email": "cap2@gmail.com", "password": "pw"},
                )
                self.assertEqual(resp.status_code, 200)
                tid = resp.json()["task_id"]

                with client.websocket_connect(f"/ws/tasks/{tid}") as ws:
                    gate_cap1.set()
                    got_cap1 = None
                    saw_sms = False
                    for _ in range(20):
                        raw = ws.receive()
                        if raw.get("bytes") and got_cap1 is None:
                            seq1, _ = struct.unpack(">IB", raw["bytes"][:5])
                            got_cap1 = raw["bytes"][5:]
                            ws.send_text(json.dumps({"type": "ack", "seq": seq1}))
                            ws.send_text(json.dumps({"type": "click", "nx": 0.5, "ny": 0.5}))
                        elif raw.get("text"):
                            msg = json.loads(raw["text"])
                            if msg.get("state") == "need_sms_code":
                                saw_sms = True
                                break
                    self.assertIsNotNone(got_cap1)
                    self.assertTrue(saw_sms)

                    gate_cap2.set()
                    got_cap2 = None
                    for _ in range(15):
                        raw = ws.receive()
                        if raw.get("bytes"):
                            seq2, _ = struct.unpack(">IB", raw["bytes"][:5])
                            got_cap2 = (seq2, raw["bytes"][5:])
                            break
                    self.assertIsNotNone(got_cap2)
                    self.assertGreater(got_cap2[0], seq1)
                    self.assertEqual(got_cap2[1], b"\xff\xd8\xff\xe0CAP2_FIRST")
                    gate_done.set()
            finally:
                gate_cap1.set()
                gate_cap2.set()
                gate_done.set()
                manager._executor.shutdown(wait=True)

    def test_account_chooser_waits_slow_navigation_without_email_timeout_and_matches_dot_gmail(self):
        ctx = _FakeContext()
        state = {"chooser_clicks": 0, "classify_after_click": 0}

        class _SlowChooserPage(_FakePage):
            def inner_text(self, selector: str, timeout: int = 0) -> str:
                if state["chooser_clicks"] == 1 and selector == "body":
                    state["classify_after_click"] += 1
                    if state["classify_after_click"] >= 4:
                        ctx.cookie_list = self_outer._auth_cookies()
                        self.url = GOOGLE_VERIFY_URL
                        self._attributes.clear()
                        self.body_text = "cqvlcoqzevf@gmail.com"
                return self.body_text

        self_outer = self

        def handler(p: _FakePage, event: str, target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/accountchooser"
                p._attributes["[data-identifier]"] = [{"data-identifier": "cqvl.coqzevf@gmail.com"}]
            elif event == "click" and "[data-identifier]" in target:
                state["chooser_clicks"] += 1
                p.body_text = ""

        page = _SlowChooserPage(ctx, step_handler=handler)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", return_value=None):
            res = login_google_account("cqvlcoqzevf@gmail.com", "pw", profile_base_dir=tmp)

        self.assertTrue(res.success)
        self.assertEqual(state["chooser_clicks"], 1)

    def test_totp_selection_click_timeout_recovers_gracefully_without_exception(self):
        ctx = _FakeContext()

        def handler(p: _FakePage, event: str, target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/selection"
                p.visible_selectors = {'[data-challengetype="6"]'}
            elif event == "click" and "challengetype" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/totp"
                p.visible_selectors = {"input#totpPin", "#totpNext button"}
                raise TimeoutError("Locator.click: Timeout 10000ms exceeded")
            elif event == "click" and "#totpNext" in target:
                ctx.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "jakeckadabra@gmail.com"

        page = _FakePage(ctx, step_handler=handler)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", return_value=None):
            res = login_google_account("jakeckadabra@gmail.com", "pw", "123456", profile_base_dir=tmp)

        self.assertTrue(res.success)

    def test_phone_unrecognized_country_retries_and_changed_password_classifies_wrong_password(self):
        ctx = _FakeContext()

        def phone_handler(p: _FakePage, event: str, target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/iap"
                p.visible_selectors = {"input#phoneNumberId", "#idvanyphonecollectNext button"}
            elif event == "click" and "#idvanyphonecollectNext" in target:
                val = p._input_values.get("input#phoneNumberId", "")
                if val == "+85196315249":
                    p.visible_selectors = {"input#phoneNumberId", "#idvanyphonecollectNext button", ".Ekjuhf"}
                    p._texts[".Ekjuhf"] = "抱歉，Google 未能识别出与此电话号码关联的国家/地区。请从列表中选择相应的国家/地区。"
                else:
                    p.url = "https://accounts.google.com/v3/signin/challenge/iap/verify"
                    p.visible_selectors = {"input#idvPin", "#idvanyphoneverifyNext button"}
                    p._texts.clear()
            elif event == "click" and "#idvanyphoneverifyNext" in target:
                ctx.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "jake@gmail.com"

        page = _FakePage(ctx, step_handler=phone_handler)
        ctrl = LoginInteractionController("jake@gmail.com")
        states = []

        def user_sim():
            step = 0
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                snap = ctrl.snapshot()
                st = snap["state"]
                if st == "need_phone" and step == 0:
                    states.append(snap["message"])
                    if ctrl.push_input("need_phone", "phone", "+85196315249"):
                        step = 1
                elif st == "need_phone" and step == 1:
                    states.append(snap["message"])
                    if ctrl.push_input("need_phone", "phone", "+85296315249"):
                        step = 2
                elif st == "need_sms_code" and step == 2:
                    if ctrl.push_input("need_sms_code", "sms_code", "654321"):
                        return
                time.sleep(0.01)

        t = threading.Thread(target=user_sim, daemon=True)
        t.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            res = login_google_account("jake@gmail.com", "pw", profile_base_dir=tmp, controller=ctrl)
        t.join(timeout=2.0)

        self.assertTrue(res.success)
        self.assertEqual(len(states), 2)
        self.assertIn("国家/地区", states[1])

        # Changed password -> wrong_password keeping original hint
        ctx_pw = _FakeContext()

        def pw_handler(p: _FakePage, event: str, target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/pwd"
                p.visible_selectors = {'input[name="Passwd"]', "#passwordNext button"}
            elif event == "click" and "#passwordNext" in target:
                p.visible_selectors = {'input[name="Passwd"]', "#passwordNext button", ".Ekjuhf"}
                p._texts[".Ekjuhf"] = "您的密码在 9 个月前发生了更改"
                p.body_text = "您的密码在 9 个月前发生了更改"

        page_pw = _FakePage(ctx_pw, step_handler=pw_handler)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx_pw, page_pw)
        ), patch("tools.google_login.login._human_pause", return_value=None), patch(
            "tools.google_login.login.SCREENSHOT_DIR", Path(tmp) / "shots"
        ):
            res_pw = login_google_account("oldpw@gmail.com", "old", profile_base_dir=tmp)
        self.assertFalse(res_pw.success)
        self.assertEqual(res_pw.error_tag, "wrong_password")
        self.assertIn("9 个月前", res_pw.message)

    def test_interactive_need_totp_empty_and_expired_fallback_with_stale_error_guard(self):
        # 1. Empty 2FA on totp_selection -> click authenticator tile -> prompt need_totp -> succeed
        ctx1 = _FakeContext()

        def h1(p: _FakePage, event: str, target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/selection"
                p.visible_selectors = {'[data-challengetype="6"]'}
            elif event == "click" and "challengetype" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/totp"
                p.visible_selectors = {"input#totpPin", "#totpNext button"}
            elif event == "click" and "#totpNext" in target:
                ctx1.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "salvatorsugar@gmail.com"

        p1 = _FakePage(ctx1, step_handler=h1)
        ctrl1 = LoginInteractionController("salvatorsugar@gmail.com")

        def sim1():
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if ctrl1.snapshot()["state"] == "need_totp":
                    ctrl1.push_input("need_totp", "totp_code", "112233")
                    return
                time.sleep(0.01)

        t1 = threading.Thread(target=sim1, daemon=True)
        t1.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx1, p1)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            r1 = login_google_account("salvatorsugar@gmail.com", "pw", "", profile_base_dir=tmp, controller=ctrl1)
        t1.join(timeout=2.0)
        self.assertTrue(r1.success)
        self.assertEqual(p1._input_values.get("input#totpPin"), "112233")

        # 2. Pre-filled expired 6-digit code -> stale error lingers briefly on valid retry, must still succeed!
        ctx2 = _FakeContext()
        submits = []
        delayed_checks = {"count": 0}

        class _DelayedNavPage(_FakePage):
            def inner_text(self, selector: str, timeout: int = 0) -> str:
                if submits and submits[-1] == "654321" and selector == "body":
                    delayed_checks["count"] += 1
                    if delayed_checks["count"] >= 3:
                        ctx2.cookie_list = self._auth_cookies_ref
                        self.url = GOOGLE_VERIFY_URL
                        self.visible_selectors = set()
                        self._texts.clear()
                        self.body_text = "h01026783505@gmail.com"
                return self.body_text

        p2 = _DelayedNavPage(ctx2)
        p2._auth_cookies_ref = self._auth_cookies()

        def h2(p: _FakePage, event: str, target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/totp"
                p.visible_selectors = {"input#totpPin", "#totpNext button"}
            elif event == "click" and "#totpNext" in target:
                code = p._input_values.get("input#totpPin", "")
                submits.append(code)
                if code == "000111":
                    p.visible_selectors = {"input#totpPin", "#totpNext button", ".Ekjuhf"}
                    p._texts[".Ekjuhf"] = "验证码有误。请重试。"
                    p.body_text = "验证码有误。请重试。"

        p2._step_handler = h2
        ctrl2 = LoginInteractionController("h01026783505@gmail.com")

        def sim2():
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if ctrl2.snapshot()["state"] == "need_totp":
                    ctrl2.push_input("need_totp", "totp_code", "654321")
                    return
                time.sleep(0.01)

        t2 = threading.Thread(target=sim2, daemon=True)
        t2.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx2, p2)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.01)):
            r2 = login_google_account("h01026783505@gmail.com", "pw", "000111", profile_base_dir=tmp, controller=ctrl2)
        t2.join(timeout=3.0)
        self.assertTrue(r2.success)
        self.assertEqual(submits, ["000111", "654321"])

    def test_interactive_device_prompt_wait_and_alt_method_switch(self):
        # 1. Prompt with device name + number -> user taps phone -> login succeeds
        ctx1 = _FakeContext()
        tapped_event = threading.Event()

        class _TapPhonePage(_FakePage):
            def inner_text(self, selector: str, timeout: int = 0) -> str:
                if selector == "body" and tapped_event.is_set():
                    ctx1.cookie_list = self._auth_cookies_ref
                    self.url = GOOGLE_VERIFY_URL
                    self.body_text = "mubai271828@gmail.com"
                return self.body_text

        p1 = _TapPhonePage(ctx1)
        p1._auth_cookies_ref = self._auth_cookies()
        p1._step_handler = lambda p, ev, _t: (
            setattr(p, "url", "https://accounts.google.com/v3/signin/challenge/dp"),
            setattr(p, "body_text", "15\n查看您的 Nubia 红魔10 Air\n在通知中点按是，然后点按 15"),
        ) if ev == "goto" else None
        ctrl1 = LoginInteractionController("mubai271828@gmail.com")
        seen_msgs = []

        def on_state(_kind):
            snap = ctrl1.snapshot()
            if snap["state"] == "need_device_prompt":
                seen_msgs.append(snap["message"])
                tapped_event.set()

        ctrl1.add_listener(on_state)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx1, p1)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.01)):
            r1 = login_google_account("mubai271828@gmail.com", "pw", profile_base_dir=tmp, controller=ctrl1)
        self.assertTrue(r1.success)
        self.assertTrue(any("【15】" in m and "Nubia 红魔10 Air" in m for m in seen_msgs))

        # 2. Model number without prompt number must not extract model digits as prompt number
        dev, num = _login_mod._extract_device_prompt_info("查看您的 V2454A\nGoogle 已向您的 V2454A 发送通知。点按通知中的是")
        self.assertEqual(dev, "V2454A")
        self.assertEqual(num, "")

        # 3. User clicks "收不到通知，换其他方式" -> clicks "试试其他方式" -> switches to totp and succeeds
        ctx2 = _FakeContext()

        def h2(p: _FakePage, event: str, target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/dp"
                p.body_text = "查看您的 V2454A\n点按通知中的是"
                p.visible_buttons = {"试试其他方式": True}
            elif event == "click" and "尝试其他方式" in target or ("试试其他方式" in target):
                p.url = "https://accounts.google.com/v3/signin/challenge/totp"
                p.visible_buttons = {}
                p.visible_selectors = {"input#totpPin", "#totpNext button"}
                p.body_text = "输入验证码"
            elif event == "click" and "#totpNext" in target:
                ctx2.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "zyyg825@gmail.com"

        p2 = _FakePage(ctx2, step_handler=h2)
        ctrl2 = LoginInteractionController("zyyg825@gmail.com")

        def sim2():
            switched = False
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                snap = ctrl2.snapshot()
                if snap["state"] == "need_device_prompt" and not switched:
                    switched = ctrl2.push_input("need_device_prompt", "device_prompt_action", "try_another_way")
                elif snap["state"] == "need_totp":
                    ctrl2.push_input("need_totp", "totp_code", "778899")
                    return
                time.sleep(0.01)

        t2 = threading.Thread(target=sim2, daemon=True)
        t2.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx2, p2)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            r2 = login_google_account("zyyg825@gmail.com", "pw", profile_base_dir=tmp, controller=ctrl2)
        t2.join(timeout=2.0)
        self.assertTrue(r2.success)

    def test_web_endpoints_heartbeat_keystore_recovery_and_frontend_contract(self):
        from tools.google_login.ops_stats import _ACTIVE_STATES

        self.assertIn("need_totp", _ACTIVE_STATES)
        self.assertIn("need_device_prompt", _ACTIVE_STATES)

        ctrl = LoginInteractionController("ext@gmail.com", heartbeat_timeout_sec=45.0)
        with ctrl._lock:
            ctrl.last_poll_mono = time.monotonic() - 60.0
        ctrl.state = "need_totp"
        self.assertFalse(ctrl.is_heartbeat_stale())
        ctrl.state = "need_device_prompt"
        self.assertFalse(ctrl.is_heartbeat_stale())

        gate = threading.Event()
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "audit.db"
            store = KeyStore(db_path)
            store.create_keys(count=0, max_attempts=3, custom_keys=["GV-RECOV-1", "GV-API-NEW"])
            store.acquire_for_task("GV-RECOV-1", "stale@gmail.com", "tid-stale")
            store.append_event("tid-stale", "need_device_prompt", "等待手机确认")
            self.assertEqual(store.recover_stale_tasks(), 1)
            kinfo = store.inspect_key("GV-RECOV-1")
            self.assertEqual(kinfo["status"], "unused")
            self.assertEqual(kinfo["logs"][0]["status"], "failed")

            def interactive_runner(
                *, email, password, totp_secret, profile_base_dir, proxy, controller, headless=False, interaction_timeout_sec=300.0, max_task_duration_sec=300.0
            ):
                controller.set_state("need_totp", "请输入两步验证码")
                kind1, val1 = controller.input_queue.get(timeout=3.0)
                self.assertEqual((kind1, val1), ("totp_code", "246810"))
                controller.set_state("need_device_prompt", "请点按数字【88】")
                kind2, val2 = controller.input_queue.get(timeout=3.0)
                self.assertEqual((kind2, val2), ("device_prompt_action", "try_another_way"))
                gate.wait(timeout=3.0)
                controller.set_state("success", "ok")
                return GoogleLoginResult(True, "ok", str(profile_base_dir))

            manager = LoginTaskManager(key_store=store, profile_base_dir=tmp, task_runner=interactive_runner)
            client = TestClient(create_app(manager))
            try:
                home = client.get("/")
                self.assertEqual(home.status_code, 200)
                self.assertIn("view-device-prompt", home.text)
                self.assertIn("/totp_code", home.text)
                self.assertIn("/alt_method", home.text)

                created = client.post(
                    "/api/tasks",
                    json={"access_key": "GV-API-NEW", "email": "newapi@gmail.com", "password": "pw"},
                )
                self.assertEqual(created.status_code, 200)
                tid = created.json()["task_id"]

                for _ in range(40):
                    if client.get(f"/api/tasks/{tid}").json()["state"] == "need_totp":
                        break
                    time.sleep(0.02)
                self.assertEqual(client.post(f"/api/tasks/{tid}/totp_code", json={"code": ""}).status_code, 400)
                self.assertEqual(client.post(f"/api/tasks/{tid}/alt_method").status_code, 409)
                self.assertEqual(client.post(f"/api/tasks/{tid}/totp_code", json={"code": "246810"}).status_code, 200)

                for _ in range(40):
                    if client.get(f"/api/tasks/{tid}").json()["state"] == "need_device_prompt":
                        break
                    time.sleep(0.02)
                self.assertEqual(client.post(f"/api/tasks/{tid}/totp_code", json={"code": "111222"}).status_code, 409)
                self.assertEqual(client.post(f"/api/tasks/{tid}/alt_method").status_code, 200)
                gate.set()
            finally:
                gate.set()
                manager._executor.shutdown(wait=True)

    def test_frontend_totp_hides_6digit_hint_while_backend_and_shop_promo_work(self):
        import re as _re
        from urllib.parse import unquote
        from tools.google_login.web_server import SHOP_BASE_URL, build_shop_redirect_url

        # 1. URL redirect builder sanity & open-redirect prevention
        url_kw, p1 = build_shop_redirect_url(pos="success_search", keyword="可乐")
        self.assertEqual(p1, "success_search")
        self.assertTrue(url_kw.startswith(f"{SHOP_BASE_URL}/?keyword="))
        self.assertIn("可乐", unquote(url_kw))
        self.assertTrue(url_kw.endswith("&from=verify_success_search"))

        url_default, p2 = build_shop_redirect_url(pos="footer")
        self.assertEqual(p2, "footer")
        self.assertEqual(url_default, f"{SHOP_BASE_URL}/?from=verify_footer")

        url_evil, p_evil = build_shop_redirect_url(pos="../../etc", keyword="纸巾\nX-Injected: 1")
        self.assertEqual(p_evil, "unknown")
        self.assertTrue(url_evil.startswith(f"{SHOP_BASE_URL}/?keyword="))
        self.assertTrue(url_evil.endswith("&from=verify_unknown"))

        # 2. Routes + HTML verification (static high-converting cards, zero remote deal API coupling)
        with tempfile.TemporaryDirectory() as tmp:
            store = KeyStore(Path(tmp) / "audit.db")
            manager = LoginTaskManager(key_store=store, profile_base_dir=tmp)
            client = TestClient(create_app(manager))
            try:
                home = client.get("/")
                self.assertEqual(home.status_code, 200)
                form_block = _re.search(r'<form id="verify-form"[\s\S]*?</form>', home.text).group(0)
                self.assertIn("2FA 密钥", form_block)
                self.assertNotIn("6位", form_block)
                self.assertNotIn("6 位", form_block)

                # Static shop promo blocks & price anchor copy exist cleanly
                self.assertIn("1.63", home.text)
                self.assertIn("success-shop-card", home.text)
                self.assertIn("shop-search-form", home.text)
                self.assertIn("shop-deals-grid", home.text)
                self.assertIn("form-shop-strip", home.text)
                self.assertIn("running-shop-strip", home.text)
                self.assertIn("/go/shop?pos=footer", home.text)
                self.assertNotIn("/api/shop/deals", home.text)

                redir = client.get("/go/shop?pos=success_deal&keyword=%E5%8F%AF%E4%B9%90", follow_redirects=False)
                self.assertEqual(redir.status_code, 302)
                self.assertIn(SHOP_BASE_URL, redir.headers["location"])
                self.assertIn("from=verify_success_deal", redir.headers["location"])
            finally:
                manager._executor.shutdown(wait=True)

    def test_challenge_selection_with_qr_and_sms_auto_clicks_sms_and_exposes_context_screenshot(self):
        # 1. Web 交互模式下，选择登录方式页同时出现短信/来电/扫码/确认手机等选项时：
        #    不得误判 qr_verify，应开放受控实时点击选择画面（need_captcha），用户点击短信选项后
        #    自动带入选择页尾号与参考截图进入 need_sms_code 并可成功提交通关
        zh_selection = (
            "验证身份 选择您想要使用的登录方式：\n"
            "通过 ••• ••• ••58 接收验证码 辅助电话号码 需要按标准费率支付费用\n"
            "使用 ••• ••• ••58 接听来电\n"
            "使用您 iPhone 的相机扫描二维码\n"
            "确认您的辅助电话号码\n"
            "试试其他方式"
        )
        en_selection = (
            "Verify it's you Choose how you want to sign in:\n"
            "Get a verification code at ••• ••• ••58\n"
            "Call your phone ••• ••• ••58\n"
            "Use your phone's camera to scan a QR code"
        )
        for label, body_txt, sms_body in (
            ("接收验证码", zh_selection, "请输入我们发送到您的辅助电话号码的验证码"),
            ("Get a verification code", en_selection, "Enter the code sent to ••• ••• ••58"),
        ):
            ctx = _FakeContext()

            def make_handler(lbl, sel_body, code_body):
                def handler(p: _FakePage, event: str, target):
                    if event == "goto":
                        p.url = "https://accounts.google.com/v3/signin/challenge/selection"
                        p.visible_buttons = {lbl: True, "接听来电": True, "试试其他方式": True}
                        p.body_text = sel_body
                    elif event in ("mouse_click", "click") and (event == "mouse_click" or lbl.lower() in str(target).lower()):
                        p.url = "https://accounts.google.com/v3/signin/challenge/ipp"
                        p.visible_buttons = {}
                        p.visible_selectors = {"input#idvPin", "#idvPreregisteredPhoneNext button"}
                        p.body_text = code_body
                    elif event == "click" and "#idvPreregisteredPhoneNext" in str(target):
                        ctx.cookie_list = self._auth_cookies()
                        p.url = GOOGLE_VERIFY_URL
                        p.visible_selectors = set()
                        p.body_text = "hartzshealy96@gmail.com"
                return handler

            page = _FakePage(ctx, step_handler=make_handler(label, body_txt, sms_body))
            with tempfile.TemporaryDirectory() as tmp:
                store = KeyStore(Path(tmp) / "audit.db")
                store.create_keys(count=0, max_attempts=2, custom_keys=["GV-SMS-SEL"])

                def runner(**kwargs):
                    with patch(
                        "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
                    ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
                        return login_google_account(
                            "hartzshealy96@gmail.com",
                            "pw",
                            profile_base_dir=tmp,
                            controller=kwargs.get("controller"),
                        )

                manager = LoginTaskManager(key_store=store, profile_base_dir=tmp, task_runner=runner)
                client = TestClient(create_app(manager))
                try:
                    home = client.get("/")
                    self.assertIn('id="sms-shot"', home.text)

                    created = client.post(
                        "/api/tasks",
                        json={"access_key": "GV-SMS-SEL", "email": "hartzshealy96@gmail.com", "password": "pw"},
                    )
                    self.assertEqual(created.status_code, 200)
                    tid = created.json()["task_id"]

                    sel_snap = None
                    for _ in range(100):
                        sel_snap = client.get(f"/api/tasks/{tid}").json()
                        if sel_snap["state"] == "need_captcha" and sel_snap["has_live_frame"]:
                            break
                        time.sleep(0.01)
                    self.assertEqual(sel_snap["state"], "need_captcha")
                    self.assertIn("验证方式", sel_snap["message"])
                    self.assertEqual(client.post(f"/api/tasks/{tid}/click", json={"nx": 0.45, "ny": 0.35}).status_code, 200)

                    snap = None
                    for _ in range(100):
                        snap = client.get(f"/api/tasks/{tid}").json()
                        if snap["state"] == "need_sms_code":
                            break
                        time.sleep(0.01)

                    self.assertIsNotNone(snap)
                    self.assertEqual(snap["state"], "need_sms_code")
                    self.assertIn("58", snap["message"])
                    self.assertIn("截图", snap["message"])
                    self.assertTrue(snap["has_screenshot"])
                    # /frame 在 need_sms_code 仍严格关闭，仅开放 /screenshot 参考截图
                    self.assertEqual(client.get(f"/api/tasks/{tid}/frame").status_code, 404)

                    shot_resp = client.get(f"/api/tasks/{tid}/screenshot")
                    self.assertEqual(shot_resp.status_code, 200)
                    self.assertIn(shot_resp.headers["content-type"], ("image/png", "image/jpeg"))
                    self.assertGreater(len(shot_resp.content), 5)

                    # 提交短信验证码完成验证，终态 success 后参考截图自动清理不可再拉取
                    sub = client.post(f"/api/tasks/{tid}/sms_code", json={"code": "359120"})
                    self.assertEqual(sub.status_code, 200)

                    end_snap = None
                    for _ in range(100):
                        end_snap = client.get(f"/api/tasks/{tid}").json()
                        if end_snap["state"] == "success":
                            break
                        time.sleep(0.01)
                    self.assertEqual(end_snap["state"], "success")
                    self.assertFalse(end_snap["has_screenshot"])
                    self.assertEqual(client.get(f"/api/tasks/{tid}/screenshot").status_code, 404)
                    self.assertEqual(page._input_values.get("input#idvPin"), "359120")
                    self.assertEqual(manager.get_controller(tid).get_context_screenshot_bytes(), b"")
                finally:
                    manager._executor.shutdown(wait=True)

        # 2. 若选择页没有任何受支持入口（无 TOTP、无短信/邮箱/备用码等任何可用非扫码选项）且只有扫码选项，仍保持 qr_verify 快速失败
        ctx_qr = _FakeContext()
        page_qr = _FakePage(ctx_qr)
        page_qr.url = "https://accounts.google.com/v3/signin/challenge/selection"
        page_qr.body_text = "选择您想要使用的登录方式： 使用您 iPhone 的相机扫描二维码 试试其他方式"
        page_qr.visible_buttons = {"试试其他方式": True}
        self.assertEqual(_classify_page(page_qr)[0], "qr_verify")

    def test_web_security_code_gcosc_ignores_spa_heading_alerts_and_auto_switches_to_totp(self):
        secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"

        # 1. 带 2FA 密钥（含真实线上遇到的 [aria-live="assertive"] 误报标题“欢迎”及“获取验证码以进行登录...”）：
        #    邮箱 -> 密码 -> g.co/sc -> 自动点击“试试其他方式” -> 选择页“从 Google 身份验证器应用获取验证码” -> 自动填 TOTP -> 成功
        ctx1 = _FakeContext()

        def h1(p: _FakePage, event: str, target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/identifier"
                p.visible_selectors = {"input#identifierId", "#identifierNext button"}
                p.body_text = "登录 Google 账号"
            elif event == "click" and "#identifierNext" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/pwd"
                p.visible_selectors = {'input[name="Passwd"]', "#passwordNext button", '[aria-live="assertive"]'}
                p._texts['[aria-live="assertive"]'] = "欢迎"
                p.body_text = "欢迎 输入您的密码"
            elif event == "click" and "#passwordNext" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/ootp"
                p.visible_selectors = {'input[type="text"]', '[aria-live="assertive"]'}
                p.visible_buttons = {"试试其他方式": True, "下一步": True}
                p._texts['[aria-live="assertive"]'] = "获取验证码以进行登录 这一额外步骤可帮助 Google 确定是您本人在登录"
                p.body_text = "获取验证码以进行登录 要获取您的验证码，请在新的浏览器窗口中前往 g.co/sc 输入验证码"
            elif event == "click" and "试试其他方式" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/selection"
                p.visible_selectors = {'[data-challengetype="6"]'}
                p.visible_buttons = {"试试其他方式": True}
                p._texts.clear()
                p.body_text = (
                    "两步验证 选择您想要使用的登录方式：\n"
                    "获取一次性安全码\n"
                    "点按手机或平板电脑上的是 暂时无法访问设备\n"
                    "从 Google 身份验证器应用获取验证码\n"
                    "请输入您的其中一个 8 位数备用验证码"
                )
            elif event == "click" and "challengetype" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/totp"
                p.visible_selectors = {"input#totpPin", "#totpNext button"}
                p.visible_buttons = {}
                p.body_text = "从 Google 身份验证器应用获取验证码 输入验证码"
            elif event == "click" and "#totpNext" in target:
                ctx1.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "gorsuchastrologo@gmail.com"

        p1 = _FakePage(ctx1, step_handler=h1)
        ctrl1 = LoginInteractionController("gorsuchastrologo@gmail.com")
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx1, p1)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            res1 = login_google_account("gorsuchastrologo@gmail.com", "pw", secret, profile_base_dir=tmp, controller=ctrl1)
        self.assertTrue(res1.success)
        self.assertEqual(p1._input_values.get("input#totpPin"), get_totp_code(secret))

        # 2. 未填 2FA 密钥（artonoederataartell 场景）：g.co/sc -> 自动点“试试其他方式” -> 选择 2FA -> 弹出 need_totp 让用户输入 -> 成功
        ctx2 = _FakeContext()

        def h2(p: _FakePage, event: str, target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/ootp"
                p.visible_selectors = {'input[type="text"]'}
                p.visible_buttons = {"试试其他方式": True}
                p.body_text = "获取验证码以进行登录 要获取您的验证码，请在新的浏览器窗口中前往 g.co/sc"
            elif event == "click" and "试试其他方式" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/selection"
                p.visible_selectors = set()
                p.visible_buttons = {"身份验证器": True}
                p.body_text = "两步验证 选择您想要使用的登录方式： 从 Google 身份验证器应用获取验证码"
            elif event == "click" and "身份验证器" in target:
                p.url = "https://accounts.google.com/v3/signin/challenge/totp"
                p.visible_selectors = {"input#totpPin", "#totpNext button"}
                p.visible_buttons = {}
                p.body_text = "输入验证码"
            elif event == "click" and "#totpNext" in target:
                ctx2.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "artonoederataartell@gmail.com"

        p2 = _FakePage(ctx2, step_handler=h2)
        ctrl2 = LoginInteractionController("artonoederataartell@gmail.com")

        def sim2():
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if ctrl2.snapshot()["state"] == "need_totp":
                    ctrl2.push_input("need_totp", "totp_code", "654321")
                    return
                time.sleep(0.01)

        t2 = threading.Thread(target=sim2, daemon=True)
        t2.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx2, p2)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)), patch(
            "tools.google_login.login.SCREENSHOT_DIR", Path(tmp) / "shots"
        ):
            res2 = login_google_account("artonoederataartell@gmail.com", "pw", "", profile_base_dir=tmp, controller=ctrl2)
        t2.join(timeout=2.0)
        self.assertTrue(res2.success)
        self.assertEqual(p2._input_values.get("input#totpPin"), "654321")

        # 3. 兜底：若 g.co/sc 页面没有“试试其他方式”可切，不直接判死，展示 g.co/sc 截图并通过 need_sms_code 收集一次性验证码
        ctx3 = _FakeContext()

        def h3(p: _FakePage, event: str, target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/ootp"
                p.visible_selectors = {'input[type="text"]', "#idvanyphoneverifyNext button"}
                p.body_text = "获取验证码以进行登录 要获取您的验证码，请在新的浏览器窗口中前往 g.co/sc"
            elif event == "click" and "#idvanyphoneverifyNext" in target:
                ctx3.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "gorsuchastrologo@gmail.com"

        p3 = _FakePage(ctx3, step_handler=h3)
        ctrl3 = LoginInteractionController("gorsuchastrologo@gmail.com")
        seen_sc_prompt = []

        def sim3():
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                snap = ctrl3.snapshot()
                if snap["state"] == "need_sms_code":
                    seen_sc_prompt.append((snap["message"], snap["has_screenshot"]))
                    ctrl3.push_input("need_sms_code", "sms_code", "481516")
                    return
                time.sleep(0.01)

        t3 = threading.Thread(target=sim3, daemon=True)
        t3.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx3, p3)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            res3 = login_google_account("gorsuchastrologo@gmail.com", "pw", "", profile_base_dir=tmp, controller=ctrl3)
        t3.join(timeout=2.0)
        self.assertTrue(res3.success)
        self.assertTrue(seen_sc_prompt and "g.co/sc" in seen_sc_prompt[0][0] and seen_sc_prompt[0][1])
        self.assertEqual(p3._input_values.get('input[type="text"]'), "481516")

        # 4. 若 [data-challengetype="6"] 被标记 aria-disabled="true"，绝不能误点禁用的 TOTP 入口
        ctx_dis = _FakeContext()
        page_dis = _FakePage(ctx_dis)
        page_dis.url = "https://accounts.google.com/v3/signin/challenge/selection"
        page_dis._attributes['[data-challengetype="6"]'] = [{"aria-disabled": "true"}]
        page_dis._texts['[data-challengetype="6"]'] = "从 Google 身份验证器应用获取验证码 不可用"
        page_dis.body_text = "选择您想要使用的登录方式： 暂时无法访问设备 不可用"
        self.assertEqual(_classify_page(page_dis)[0], "other_challenge")

    def test_chenghao_email_code_selection_not_mislabeled_as_sms(self):
        # chenghao5114 线上场景：选择页出现“通过 217•••••••@qq.com 接收验证码” + 扫码 + 确认辅助邮箱：
        # 1. 不得把邮箱选项误归类为短信入口；
        # 2. 开放实时点击选方式；用户点选邮箱验证码后进入 /challenge/iae，明确提示“邮箱验证码”并带当前页截图
        ctx_probe = _FakeContext()
        probe = _FakePage(ctx_probe)
        probe.url = "https://accounts.google.com/v3/signin/challenge/selection"
        probe.visible_buttons = {
            "通过 217•••••••@qq.com 接收验证码": True,
            "接收验证码": True,
            "使用您的 iPhone 的相机扫描二维码": True,
            "确认您的辅助邮箱": True,
            "试试其他方式": True,
        }
        probe._texts['role:link:.*'] = "通过 217•••••••@qq.com 接收验证码"
        probe.body_text = (
            "验证身份 选择您想要使用的登录方式：\n"
            "通过 217•••••••@qq.com 接收验证码\n"
            "使用您的 iPhone 的相机扫描二维码\n"
            "确认您的辅助邮箱\n"
            "试试其他方式"
        )
        self.assertEqual(_classify_page(probe)[0], "challenge_selection")

        ctx = _FakeContext()

        def handler(p: _FakePage, event: str, target):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/selection"
                p.visible_buttons = {"接收验证码": True, "确认您的辅助邮箱": True, "试试其他方式": True}
                p.body_text = probe.body_text
            elif event == "mouse_click":
                p.url = "https://accounts.google.com/v3/signin/challenge/iae"
                p.visible_buttons = {"试试其他方式": True, "下一步": True}
                p.visible_selectors = {"input#idvPin"}
                p.body_text = "验证码刚刚已通过电子邮件发送到了 217•••••••@qq.com\n输入验证码"
            elif event == "click" and "下一步" in str(target):
                ctx.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_buttons = {}
                p.visible_selectors = set()
                p.body_text = "chenghao5114@gmail.com"

        page = _FakePage(ctx, step_handler=handler)
        ctrl = LoginInteractionController("chenghao5114@gmail.com")
        seen_sms_prompts = []

        def user_sim():
            clicked = False
            sent_code = False
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                snap = ctrl.snapshot()
                if snap["state"] == "need_captcha" and not clicked:
                    clicked = ctrl.push_click(0.55, 0.35)
                elif snap["state"] == "need_sms_code" and not sent_code:
                    seen_sms_prompts.append((snap["message"], snap["has_screenshot"]))
                    sent_code = ctrl.push_input("need_sms_code", "sms_code", "849201")
                    return
                time.sleep(0.01)

        t = threading.Thread(target=user_sim, daemon=True)
        t.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            res = login_google_account("chenghao5114@gmail.com", "pw", profile_base_dir=tmp, controller=ctrl)
        t.join(timeout=2.0)

        self.assertTrue(res.success)
        self.assertTrue(seen_sms_prompts)
        self.assertIn("邮箱验证码", seen_sms_prompts[0][0])
        self.assertIn("217", seen_sms_prompts[0][0])
        self.assertNotIn("短信", seen_sms_prompts[0][0])
        self.assertTrue(seen_sms_prompts[0][1])
        self.assertEqual(page._input_values.get("input#idvPin"), "849201")

    def test_statican_selection_disabled_sms_and_backup_code_succeeds(self):
        # statican710 线上场景：选择页中“短信”灰色不可用，但“点按是”和“8 位数备用验证码”可用：
        # 不得提前判 unsupported_challenge，应开放实时点击选方式；用户选 8 位备用码后在 need_sms_code 输入完成验证
        ctx = _FakeContext()

        def handler(p: _FakePage, event: str, target):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/selection"
                p.visible_buttons = {"备用验证码": True, "试试其他方式": True}
                p.body_text = (
                    "两步验证 选择您想要使用的登录方式：\n"
                    '点按手机或平板电脑上的"是"\n'
                    "通过 ••• •••• ••37 接收验证码 Google 无法找到符合要求的备选电话号码\n"
                    "请输入您的其中一个 8 位数备用验证码\n"
                    "试试其他方式"
                )
            elif event == "mouse_click":
                p.url = "https://accounts.google.com/v3/signin/challenge/bc"
                p.visible_buttons = {"下一步": True, "试试其他方式": True}
                p.visible_selectors = {"input#backupCodePin"}
                p.body_text = "输入您的其中一个 8 位数备用验证码"
            elif event == "click" and "下一步" in str(target):
                ctx.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_buttons = {}
                p.visible_selectors = set()
                p.body_text = "statican710@gmail.com"

        page = _FakePage(ctx, step_handler=handler)
        ctrl = LoginInteractionController("statican710@gmail.com")
        seen_prompts = []

        def user_sim():
            clicked = False
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                snap = ctrl.snapshot()
                if snap["state"] == "need_captcha" and not clicked:
                    clicked = ctrl.push_click(0.55, 0.58)
                elif snap["state"] == "need_sms_code":
                    seen_prompts.append(snap["message"])
                    ctrl.push_input("need_sms_code", "sms_code", "1234-5678")
                    return
                time.sleep(0.01)

        t = threading.Thread(target=user_sim, daemon=True)
        t.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            res = login_google_account("statican710@gmail.com", "pw", profile_base_dir=tmp, controller=ctrl)
        t.join(timeout=2.0)

        self.assertTrue(res.success)
        self.assertTrue(seen_prompts and "8 位备用验证码" in seen_prompts[0])
        self.assertEqual(page._input_values.get("input#backupCodePin"), "12345678")

    def test_recovery_email_kpe_not_hijacked_as_login_email_and_preserves_hyphens(self):
        # /challenge/kpe 含 <input type="email"> 时，绝不能误判为登录首页 email_input 而自动重填主 Gmail；
        # 应准确归类为 recovery_email_input，通过 need_sms_code 收集完整辅助邮箱且保留连字符与前缀
        ctx = _FakeContext()

        def handler(p: _FakePage, event: str, target):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/kpe"
                p.visible_selectors = {'input[type="email"]', "input#knowledge-preregistered-email-response"}
                p._attributes['input[type="email"]'] = [
                    {"id": "knowledge-preregistered-email-response", "type": "email"}
                ]
                p.visible_buttons = {"下一步": True, "试试其他方式": True}
                p.body_text = "确认您的辅助邮箱 输入您在账号安全设置中添加的辅助邮箱地址 217•••••••@qq.com"
            elif event == "click" and "下一步" in str(target):
                ctx.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.visible_buttons = {}
                p.body_text = "user_kpe@gmail.com"

        page = _FakePage(ctx, step_handler=handler)
        handler(page, "goto", "")
        self.assertEqual(_classify_page(page)[0], "recovery_email_input")

        ctrl = LoginInteractionController("user_kpe@gmail.com")
        seen_msgs = []

        def user_sim():
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                snap = ctrl.snapshot()
                if snap["state"] == "need_sms_code":
                    seen_msgs.append(snap["message"])
                    ctrl.push_input("need_sms_code", "sms_code", "g-my-helper@qq.com")
                    return
                time.sleep(0.01)

        t = threading.Thread(target=user_sim, daemon=True)
        t.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            res = login_google_account("user_kpe@gmail.com", "pw", profile_base_dir=tmp, controller=ctrl)
        t.join(timeout=2.0)

        self.assertTrue(res.success)
        self.assertTrue(seen_msgs and "辅助邮箱" in seen_msgs[0])
        self.assertEqual(page._input_values.get("input#knowledge-preregistered-email-response"), "g-my-helper@qq.com")

    def test_sms_code_alt_method_switches_back_to_selection_and_handles_missing_alt_gracefully(self):
        # 1. need_sms_code 阶段用户点击“换其他验证方式” -> 触发 /alt_method -> 点击页面“试试其他方式”回到选择页 -> 选备用码通关
        ctx1 = _FakeContext()

        def h1(p: _FakePage, event: str, target):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/iae"
                p.visible_selectors = {"input#idvPin"}
                p.visible_buttons = {"试试其他方式": True, "下一步": True}
                p.body_text = "验证码刚刚已通过电子邮件发送到了 217•••••••@qq.com"
            elif event == "click" and "试试其他方式" in str(target):
                p.url = "https://accounts.google.com/v3/signin/challenge/selection"
                p.visible_selectors = set()
                p.visible_buttons = {"备用验证码": True, "试试其他方式": True}
                p.body_text = "选择您想要使用的登录方式： 请输入您的其中一个 8 位数备用验证码"
            elif event == "mouse_click":
                p.url = "https://accounts.google.com/v3/signin/challenge/bc"
                p.visible_selectors = {"input#backupCodePin"}
                p.visible_buttons = {"下一步": True}
                p.body_text = "请输入您的其中一个 8 位数备用验证码"
            elif event == "click" and "下一步" in str(target):
                ctx1.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.visible_buttons = {}
                p.body_text = "altflow@gmail.com"

        page1 = _FakePage(ctx1, step_handler=h1)
        with tempfile.TemporaryDirectory() as tmp:
            store = KeyStore(Path(tmp) / "audit.db")
            store.create_keys(count=0, max_attempts=2, custom_keys=["GV-ALT-SMS"])

            def runner(**kwargs):
                with patch(
                    "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx1, page1)
                ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
                    return login_google_account(
                        "altflow@gmail.com", "pw", profile_base_dir=tmp, controller=kwargs.get("controller")
                    )

            manager = LoginTaskManager(key_store=store, profile_base_dir=tmp, task_runner=runner)
            client = TestClient(create_app(manager))
            try:
                tid = client.post(
                    "/api/tasks",
                    json={"access_key": "GV-ALT-SMS", "email": "altflow@gmail.com", "password": "pw"},
                ).json()["task_id"]

                for _ in range(80):
                    if client.get(f"/api/tasks/{tid}").json()["state"] == "need_sms_code":
                        break
                    time.sleep(0.01)
                self.assertEqual(client.post(f"/api/tasks/{tid}/alt_method").status_code, 200)

                for _ in range(80):
                    s2 = client.get(f"/api/tasks/{tid}").json()
                    if s2["state"] == "need_captcha" and s2["has_live_frame"]:
                        break
                    time.sleep(0.01)
                self.assertEqual(client.post(f"/api/tasks/{tid}/click", json={"nx": 0.5, "ny": 0.45}).status_code, 200)

                for _ in range(80):
                    s3 = client.get(f"/api/tasks/{tid}").json()
                    if s3["state"] == "need_sms_code" and "备用验证码" in s3["message"]:
                        break
                    time.sleep(0.01)
                self.assertEqual(client.post(f"/api/tasks/{tid}/sms_code", json={"code": "87654321"}).status_code, 200)

                end_s = None
                for _ in range(80):
                    end_s = client.get(f"/api/tasks/{tid}").json()
                    if end_s["state"] == "success":
                        break
                    time.sleep(0.01)
                self.assertEqual(end_s["state"], "success")
            finally:
                manager._executor.shutdown(wait=True)

        # 2. 若当前页没有“试试其他方式”按钮，点击 alt_method 不得报错杀死任务，应提示回当前输码页继续
        ctx2 = _FakeContext()

        def h2(p: _FakePage, event: str, target):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/iae"
                p.visible_selectors = {"input#idvPin"}
                p.visible_buttons = {"下一步": True}
                p.body_text = "验证码刚刚已通过电子邮件发送到了 217•••••••@qq.com"
            elif event == "click" and "下一步" in str(target):
                ctx2.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "noalt@gmail.com"

        page2 = _FakePage(ctx2, step_handler=h2)
        ctrl2 = LoginInteractionController("noalt@gmail.com")
        seen_notices = []

        def sim2():
            sent_alt = False
            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline:
                snap = ctrl2.snapshot()
                if snap["state"] == "need_sms_code":
                    if not sent_alt:
                        sent_alt = ctrl2.push_input("need_sms_code", "sms_action", "try_another_way")
                    elif "未提供其他验证方式" in snap["message"]:
                        seen_notices.append(snap["message"])
                        ctrl2.push_input("need_sms_code", "sms_code", "556677")
                        return
                time.sleep(0.01)

        t2 = threading.Thread(target=sim2, daemon=True)
        t2.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx2, page2)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            r2 = login_google_account("noalt@gmail.com", "pw", profile_base_dir=tmp, controller=ctrl2)
        t2.join(timeout=2.0)
        self.assertTrue(r2.success)
        self.assertTrue(seen_notices)

    def test_other_challenge_controlled_live_click_rate_limit_and_url_boundaries(self):
        # 1. URL 安全边界：仅允许 accounts.google.com 非密码 /challenge/ 页面开放实时点击
        self.assertTrue(_login_mod._is_safe_live_challenge_url("https://accounts.google.com/v3/signin/challenge/selection"))
        self.assertTrue(_login_mod._is_safe_live_challenge_url("https://accounts.google.com/v3/signin/challenge/custom"))
        self.assertFalse(_login_mod._is_safe_live_challenge_url("https://accounts.google.com/v3/signin/challenge/pwd"))
        self.assertFalse(_login_mod._is_safe_live_challenge_url("https://accounts.google.com/v3/signin/identifier"))
        self.assertFalse(_login_mod._is_safe_live_challenge_url("https://myaccount.google.com/personal-info"))
        self.assertFalse(_login_mod._is_safe_live_challenge_url("https://evil.example.com/challenge/foo"))

        # 2. 明确频控锁定页面不得空等或瞎点，应快速收敛为 rate_limited 失败
        ctx_rl = _FakeContext()

        def h_rl(p: _FakePage, event: str, _t):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/az"
                p.body_text = "由于您尝试的失败次数过多，此验证方式暂不可用，请等待几小时后再试"

        page_rl = _FakePage(ctx_rl, step_handler=h_rl)
        ctrl_rl = LoginInteractionController("rl@gmail.com")
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx_rl, page_rl)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.06)), patch(
            "tools.google_login.login.SCREENSHOT_DIR", Path(tmp) / "shots"
        ):
            res_rl = login_google_account("rl@gmail.com", "pw", profile_base_dir=tmp, controller=ctrl_rl)
        self.assertFalse(res_rl.success)
        self.assertEqual(res_rl.error_tag, "rate_limited")

        # 3. 未知可交互 /challenge/custom 页面在 Web 交互模式下受控开放实时点击后可完成验证
        ctx_unk = _FakeContext()

        def h_unk(p: _FakePage, event: str, _t):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/custom"
                p.body_text = "请点击继续以确认是您本人"
            elif event == "mouse_click":
                ctx_unk.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.body_text = "custom_ok@gmail.com"

        page_unk = _FakePage(ctx_unk, step_handler=h_unk)
        ctrl_unk = LoginInteractionController("custom_ok@gmail.com")
        seen_manual_msg = []

        def sim_unk():
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                snap = ctrl_unk.snapshot()
                if snap["state"] == "need_captcha":
                    seen_manual_msg.append(snap["message"])
                    ctrl_unk.push_click(0.5, 0.5)
                    return
                time.sleep(0.01)

        t_unk = threading.Thread(target=sim_unk, daemon=True)
        t_unk.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx_unk, page_unk)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.05)):
            res_unk = login_google_account("custom_ok@gmail.com", "pw", profile_base_dir=tmp, controller=ctrl_unk)
        t_unk.join(timeout=2.0)
        self.assertTrue(res_unk.success)
        self.assertTrue(seen_manual_msg and "手动操作" in seen_manual_msg[0])

    def test_totp_spa_transition_stale_locator_recovery_and_exception_screenshot(self):
        secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"

        # 1. 自动提交 2FA 后处于 SPA 跳转过渡期（旧 input#totpPin 暂存且出现瞬态提示，随即切到手机验证页）：
        #    不得误判成 need_totp，应无缝进入 need_phone 并最终登录成功
        ctx1 = _FakeContext()
        pause_calls = {"after_totp": 0}

        class _SpaTransitionPage(_FakePage):
            def __init__(self, context: _FakeContext, step_handler=None) -> None:
                super().__init__(context, step_handler=step_handler)
                self.totp_submitted = False
                self.transitioned_to_phone = False

        p1 = _SpaTransitionPage(ctx1)

        def h1(p: _SpaTransitionPage, event: str, target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/totp"
                p.visible_selectors = {"input#totpPin", "#totpNext button"}
                p.body_text = "输入验证码"
            elif event == "click" and "#totpNext" in target:
                p.totp_submitted = True
                # 过渡瞬间：旧框仍在且出现疑似错误提示，但页面即将完成向 phone_input 的切换
                p.visible_selectors = {"input#totpPin", "#totpNext button", ".Ekjuhf"}
                p._texts[".Ekjuhf"] = "验证码出错，请重试"
                p.body_text = "验证码出错，请重试"
            elif event == "click" and "#idvanyphonecollectNext" in target:
                ctx1.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p._texts.clear()
                p.body_text = "spa_ok@gmail.com"

        p1._step_handler = h1
        ctrl1 = LoginInteractionController("spa_ok@gmail.com")
        seen_states = []
        ctrl1.add_listener(lambda _k: seen_states.append(ctrl1.snapshot()["state"]))

        def fake_pause1(*args, **_k):
            if (
                p1.totp_submitted
                and not p1.transitioned_to_phone
                and len(args) >= 2
                and args[0] == 350
                and args[1] == 450
            ):
                p1.transitioned_to_phone = True
                p1.url = "https://accounts.google.com/v3/signin/challenge/iap"
                p1.visible_selectors = {"input#phoneNumberId", "#idvanyphonecollectNext button"}
                p1._texts.clear()
                p1.body_text = "请输入电话号码，以便通过短信接收验证码"
            time.sleep(0.05)

        def sim1():
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if ctrl1.snapshot()["state"] == "need_phone":
                    ctrl1.push_input("need_phone", "phone", "13800138000")
                    return
                time.sleep(0.01)

        t1 = threading.Thread(target=sim1, daemon=True)
        t1.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx1, p1)
        ), patch("tools.google_login.login._human_pause", side_effect=fake_pause1):
            r1 = login_google_account("spa_ok@gmail.com", "pw", secret, profile_base_dir=tmp, controller=ctrl1)
        t1.join(timeout=2.0)
        self.assertTrue(r1.success)
        self.assertNotIn("need_totp", seen_states)
        self.assertIn("need_phone", seen_states)

        # 2. 进入 need_totp 等待用户输入期间，后台页面自动跳转离开 TOTP 页 -> 自动中止等待并继续完成登录
        ctx2 = _FakeContext()

        def h2(p: _FakePage, event: str, _target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/totp"
                p.visible_selectors = {"input#totpPin", "#totpNext button"}
                p.body_text = "输入验证码"

        p2 = _FakePage(ctx2, step_handler=h2)
        ctrl2 = LoginInteractionController("auto_abort@gmail.com")

        def sim2():
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if ctrl2.snapshot()["state"] == "need_totp":
                    time.sleep(0.02)
                    ctx2.cookie_list = self._auth_cookies()
                    p2.url = GOOGLE_VERIFY_URL
                    p2.visible_selectors = set()
                    p2.body_text = "auto_abort@gmail.com"
                    return
                time.sleep(0.01)

        t2 = threading.Thread(target=sim2, daemon=True)
        t2.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx2, p2)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            r2 = login_google_account("auto_abort@gmail.com", "pw", "", profile_base_dir=tmp, controller=ctrl2)
        t2.join(timeout=2.0)
        self.assertTrue(r2.success)

        # 3a. 用户提交 2FA 验证码的一瞬间页面已跳走（input#totpPin 已消失）-> 不得抛 TimeoutError 报临时异常
        ctx3a = _FakeContext()
        p3a = _FakePage(ctx3a, step_handler=h2)
        ctrl3a = LoginInteractionController("stale_totp@gmail.com")

        def sim3a():
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if ctrl3a.snapshot()["state"] == "need_totp":
                    ctx3a.cookie_list = self._auth_cookies()
                    p3a.url = GOOGLE_VERIFY_URL
                    p3a.visible_selectors = set()
                    p3a.body_text = "stale_totp@gmail.com"
                    ctrl3a.push_input("need_totp", "totp_code", "654321")
                    return
                time.sleep(0.01)

        t3a = threading.Thread(target=sim3a, daemon=True)
        t3a.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx3a, p3a)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            r3a = login_google_account("stale_totp@gmail.com", "pw", "", profile_base_dir=tmp, controller=ctrl3a)
        t3a.join(timeout=2.0)
        self.assertTrue(r3a.success)

        # 3b. 用户提交手机号的一瞬间页面已跳走（input#phoneNumberId 已消失）-> 不得抛 TimeoutError
        ctx3b = _FakeContext()

        def h3b(p: _FakePage, event: str, _target: str):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/iap"
                p.visible_selectors = {"input#phoneNumberId", "#idvanyphonecollectNext button"}
                p.body_text = "请输入电话号码"

        p3b = _FakePage(ctx3b, step_handler=h3b)
        ctrl3b = LoginInteractionController("stale_phone@gmail.com")

        def sim3b():
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if ctrl3b.snapshot()["state"] == "need_phone":
                    ctx3b.cookie_list = self._auth_cookies()
                    p3b.url = GOOGLE_VERIFY_URL
                    p3b.visible_selectors = set()
                    p3b.body_text = "stale_phone@gmail.com"
                    ctrl3b.push_input("need_phone", "phone", "13800138000")
                    return
                time.sleep(0.01)

        t3b = threading.Thread(target=sim3b, daemon=True)
        t3b.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx3b, p3b)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            r3b = login_google_account("stale_phone@gmail.com", "pw", "", profile_base_dir=tmp, controller=ctrl3b)
        t3b.join(timeout=2.0)
        self.assertTrue(r3b.success)

        # 4. 未预期异常发生时，必须在浏览器关闭前抢先保存现场截图
        ctx4 = _FakeContext()

        class _ClosingFakePage(_FakePage):
            def __init__(self, context: _FakeContext, step_handler=None) -> None:
                super().__init__(context, step_handler=step_handler)
                self.closed = False

            def is_closed(self) -> bool:
                return self.closed

            def screenshot(self, path: str = None, full_page: bool = False, **kwargs):
                if self.closed:
                    raise RuntimeError("Target page, context or browser has been closed")
                return super().screenshot(path=path, full_page=full_page, **kwargs)

        def h4(_p: _FakePage, event: str, _target: str):
            if event == "goto":
                raise RuntimeError("boom")

        p4 = _ClosingFakePage(ctx4, step_handler=h4)

        @contextmanager
        def closing_chrome_cm(*_a, **_kw):
            try:
                yield ctx4, p4
            finally:
                p4.closed = True

        ctrl4 = LoginInteractionController("boom@gmail.com")
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=closing_chrome_cm
        ), patch("tools.google_login.login.SCREENSHOT_DIR", Path(tmp) / "shots"):
            r4 = login_google_account("boom@gmail.com", "pw", profile_base_dir=tmp, controller=ctrl4)
            self.assertFalse(r4.success)
            self.assertEqual(r4.error_tag, "exception")
            self.assertTrue(r4.screenshot_path)
            self.assertTrue(Path(r4.screenshot_path).is_file())

    def test_osid_only_after_sms_silently_upgrades_to_full_sid_and_falls_back_safely(self):
        # 1. Happy path: 短信提交后停在 myaccount.google.com/personal-info，仅持 OSID+__Secure-OSID（无 .google.com SID）
        #    -> 不应误判短信失败；应静默走 1 次 ServiceLogin -> account_chooser -> password 补齐主域 SID 并成功
        ctx1 = _FakeContext()
        events1 = []
        sync_started = False
        goto_count1 = 0

        def h1(p: _FakePage, event: str, target: str):
            nonlocal sync_started, goto_count1
            if event == "goto":
                goto_count1 += 1
                if goto_count1 == 1:
                    p.url = "https://accounts.google.com/v3/signin/challenge/iap/verify"
                    p.visible_selectors = {"input#idvPin", "#idvPreregisteredPhoneNext button"}
                    p.body_text = "输入验证码"
                elif target == GOOGLE_LOGIN_URL:
                    sync_started = True
                    p.url = "https://accounts.google.com/ServiceLogin?accountchooser"
                    p._attributes = {"[data-identifier]": [{"data-identifier": "osiduser@gmail.com"}]}
                    p.body_text = "Choose an account"
            elif event == "click" and "#idvPreregisteredPhoneNext" in target:
                # Google 只给 myaccount 下发 OSID/__Secure-OSID，把 SID 下发到区域 ccTLD .google.com.ar（.google.com 无 SID）
                ctx1.cookie_list = [
                    {"name": "OSID", "value": "osid_1", "domain": "myaccount.google.com"},
                    {"name": "__Secure-OSID", "value": "osid_2", "domain": "myaccount.google.com"},
                    {"name": "SID", "value": "ar_sid", "domain": ".google.com.ar"},
                    {"name": "__Secure-1PSID", "value": "ar_1psid", "domain": ".google.com.ar"},
                ]
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "Personal info osiduser@gmail.com"
            elif event == "click" and "data-identifier" in target:
                p._attributes = {}
                p.url = "https://accounts.google.com/v3/signin/challenge/pwd"
                p.visible_selectors = {'input[name="Passwd"]', "#passwordNext button"}
                p.body_text = "Enter your password"
            elif event == "click" and "#passwordNext" in target:
                ctx1.cookie_list = self._auth_cookies() + ctx1.cookie_list
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "Personal info osiduser@gmail.com"

        p1 = _FakePage(ctx1, step_handler=h1)
        ctrl1 = LoginInteractionController("osiduser@gmail.com", on_event=lambda s, m: events1.append((s, m)))

        def sim1():
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if ctrl1.snapshot()["state"] == "need_sms_code":
                    ctrl1.push_input("need_sms_code", "sms_code", "123456")
                    return
                time.sleep(0.01)

        t1 = threading.Thread(target=sim1, daemon=True)
        t1.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx1, p1)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            r1 = login_google_account("osiduser@gmail.com", "pw123", profile_base_dir=tmp, controller=ctrl1)
        t1.join(timeout=2.0)

        self.assertTrue(r1.success, msg=f"expected success, got {r1}")
        self.assertTrue(sync_started)
        self.assertTrue(_login_mod._has_auth_cookies(ctx1))
        sync_idx = next(i for i, (_s, m) in enumerate(events1) if "同步登录状态" in m)
        post_sync_msgs = [m for _s, m in events1[sync_idx:]]
        self.assertNotIn("正在校验密码...", post_sync_msgs)
        self.assertNotIn("正在提交账号...", post_sync_msgs)

        # 2a. Fail-safe 兜底：若静默补 Cookie 期间意外弹人机验证，绝不弹窗或降级失败，立即按成功返回
        ctx2a = _FakeContext()
        events2a = []
        goto_count2a = 0

        def h2a(p: _FakePage, event: str, target: str):
            nonlocal goto_count2a
            if event == "goto":
                goto_count2a += 1
                if goto_count2a == 1:
                    p.url = "https://accounts.google.com/v3/signin/challenge/iap/verify"
                    p.visible_selectors = {"input#idvPin", "#idvPreregisteredPhoneNext button"}
                    p.body_text = "输入验证码"
                elif target == GOOGLE_LOGIN_URL:
                    p.url = "https://accounts.google.com/v3/signin/challenge/captcha"
                    p.visible_selectors = {'iframe[src*="recaptcha"]'}
                    p.body_text = "Confirm you're not a robot"
            elif event == "click" and "#idvPreregisteredPhoneNext" in target:
                ctx2a.cookie_list = [
                    {"name": "OSID", "value": "o1", "domain": "myaccount.google.com"},
                    {"name": "__Secure-OSID", "value": "o2", "domain": "myaccount.google.com"},
                ]
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "osidfallback@gmail.com"

        p2a = _FakePage(ctx2a, step_handler=h2a)
        ctrl2a = LoginInteractionController("osidfallback@gmail.com", on_event=lambda s, m: events2a.append((s, m)))

        def sim2a():
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if ctrl2a.snapshot()["state"] == "need_sms_code":
                    ctrl2a.push_input("need_sms_code", "sms_code", "654321")
                    return
                time.sleep(0.01)

        t2a = threading.Thread(target=sim2a, daemon=True)
        t2a.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx2a, p2a)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            r2a = login_google_account("osidfallback@gmail.com", "pw123", profile_base_dir=tmp, controller=ctrl2a)
        t2a.join(timeout=2.0)

        self.assertTrue(r2a.success, msg=f"expected fail-safe success, got {r2a}")
        self.assertFalse(any(s == "need_captcha" for s, _m in events2a))

        # 2b. Fail-safe 兜底：若静默补 Cookie 跑完后仍只有 OSID（仍无 .google.com SID），直接按成功返回且不死循环
        ctx2b = _FakeContext()
        sync2b_count = 0

        def h2b(p: _FakePage, event: str, target: str):
            nonlocal sync2b_count
            if event == "goto" and target == GOOGLE_LOGIN_URL:
                sync2b_count += 1
                ctx2b.cookie_list = [
                    {"name": "OSID", "value": "o1", "domain": "myaccount.google.com"},
                    {"name": "__Secure-OSID", "value": "o2", "domain": "myaccount.google.com"},
                ]
                p.url = GOOGLE_VERIFY_URL
                p.body_text = "osidloop@gmail.com"

        p2b = _FakePage(ctx2b, step_handler=h2b)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx2b, p2b)
        ), patch("tools.google_login.login._human_pause", return_value=None):
            r2b = login_google_account("osidloop@gmail.com", "pw123", profile_base_dir=tmp)
        self.assertTrue(r2b.success)
        self.assertEqual(sync2b_count, 2)  # 初始打开 1 次 + 静默补齐最多 1 次

        # 3. Fail-Closed 严格性：绝不误放未登录 / 自拍引导页 / 错号 / 缺 Cookie / 异域 Cookie
        ctx3 = _FakeContext()
        p3 = _FakePage(ctx3)
        osid_cookies = [
            {"name": "OSID", "value": "o1", "domain": "myaccount.google.com"},
            {"name": "__Secure-OSID", "value": "o2", "domain": "myaccount.google.com"},
        ]

        ctx3.cookie_list = list(osid_cookies)
        p3.url = "https://myaccount.google.com/intro/personal-info"
        p3.body_text = "alice@gmail.com"
        self.assertFalse(_login_mod._is_osid_logged_in(p3, ctx3, "alice@gmail.com"))

        p3.url = "https://myaccount.google.com/verification/selfie/precollection?ef=2"
        p3.body_text = "Take a selfie, add a way to sign in alice@gmail.com"
        self.assertFalse(_login_mod._is_osid_logged_in(p3, ctx3, "alice@gmail.com"))
        self.assertEqual(_classify_page(p3, ctx3, "alice@gmail.com")[0], "interstitial_dismiss")

        p3.url = GOOGLE_VERIFY_URL
        p3.body_text = "bob@gmail.com"
        self.assertFalse(_login_mod._is_osid_logged_in(p3, ctx3, "alice@gmail.com"))

        ctx3.cookie_list = [{"name": "OSID", "value": "o1", "domain": "myaccount.google.com"}]
        p3.body_text = "alice@gmail.com"
        self.assertFalse(_login_mod._is_osid_logged_in(p3, ctx3, "alice@gmail.com"))

        ctx3.cookie_list = [
            {"name": "OSID", "value": "o1", "domain": "evil.com"},
            {"name": "__Secure-OSID", "value": "o2", "domain": "evil.com"},
        ]
        self.assertFalse(_login_mod._is_osid_logged_in(p3, ctx3, "alice@gmail.com"))

    def test_confirm_identifier_reauth_clicks_next_and_handles_wrong_email(self):
        # 1. confirmidentifier 页面显示目标邮箱与“下一步”按钮（无输入框）-> 自动点击“下一步”后进密码页并成功
        ctx1 = _FakeContext()
        clicked_next = False

        def h1(p: _FakePage, event: str, target: str):
            nonlocal clicked_next
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/confirmidentifier?authuser=0&continue=https://myaccount.google.com/personal-info"
                p.visible_selectors = {"#identifierNext button"}
                p.body_text = "验证身份 target@gmail.com 下一步"
            elif event == "click" and "#identifierNext" in target:
                clicked_next = True
                p.url = "https://accounts.google.com/v3/signin/challenge/pwd"
                p.visible_selectors = {'input[name="Passwd"]', "#passwordNext button"}
                p.body_text = "欢迎"
            elif event == "click" and "#passwordNext" in target:
                ctx1.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "target@gmail.com"

        p1 = _FakePage(ctx1, step_handler=h1)
        self.assertEqual(
            _classify_page(_FakePage(ctx1, step_handler=lambda p, e, t: None), ctx1, "target@gmail.com")[0],
            "loading",
        )
        p1.goto(GOOGLE_LOGIN_URL)
        self.assertEqual(_classify_page(p1, ctx1, "target@gmail.com")[0], "confirm_identifier")

        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx1, p1)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            r1 = login_google_account("target@gmail.com", "pw123", profile_base_dir=tmp)
        self.assertTrue(r1.success, msg=f"expected success, got {r1}")
        self.assertTrue(clicked_next)

        # 2. confirmidentifier 显示的是错误邮箱 -> 不点击确认，改为跳转标准登录页重输目标账号
        ctx2 = _FakeContext()
        clicked_wrong_confirm = False
        relogin_navs = 0

        def h2(p: _FakePage, event: str, target: str):
            nonlocal clicked_wrong_confirm, relogin_navs
            if event == "goto" and relogin_navs == 0:
                relogin_navs += 1
                p.url = "https://accounts.google.com/v3/signin/confirmidentifier?authuser=0"
                p.visible_selectors = {"#identifierNext button"}
                p.body_text = "验证身份 other@gmail.com 下一步"
            elif event == "goto" and target == GOOGLE_LOGIN_URL:
                relogin_navs += 1
                p.url = "https://accounts.google.com/v3/signin/identifier"
                p.visible_selectors = {"input#identifierId", "#identifierNext button"}
                p.body_text = "登录"
            elif event == "click" and "#identifierNext" in target:
                if "confirmidentifier" in p.url:
                    clicked_wrong_confirm = True
                p.url = "https://accounts.google.com/v3/signin/challenge/pwd"
                p.visible_selectors = {'input[name="Passwd"]', "#passwordNext button"}
                p.body_text = "欢迎"
            elif event == "click" and "#passwordNext" in target:
                ctx2.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.body_text = "target@gmail.com"

        p2 = _FakePage(ctx2, step_handler=h2)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx2, p2)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            r2 = login_google_account("target@gmail.com", "pw123", profile_base_dir=tmp)
        self.assertTrue(r2.success, msg=f"expected success, got {r2}")
        self.assertFalse(clicked_wrong_confirm)
        self.assertGreaterEqual(relogin_navs, 2)

    def test_myaccount_selfie_precollection_dismissed_and_loading_ticks_do_not_exhaust_action_steps(self):
        # 1. myaccount.google.com/verification/selfie/precollection 带 OSID 且页面含当前邮箱 -> 优先识别为 interstitial_dismiss，点 Not now 后成功
        ctx1 = _FakeContext()
        dismissed_clicked = []

        def h1(p: _FakePage, event: str, target: str):
            if event == "goto":
                ctx1.cookie_list = [
                    {"name": "OSID", "value": "o1", "domain": "myaccount.google.com"},
                    {"name": "__Secure-OSID", "value": "o2", "domain": "myaccount.google.com"},
                ]
                p.url = "https://myaccount.google.com/verification/selfie/precollection?ef=2&immf=false&hl=en"
                p.visible_buttons = {"Not now": True, "Continue": True}
                p.body_text = "Take a selfie, add a way to sign in selfie@gmail.com"
            elif event == "click":
                dismissed_clicked.append(target)
                if "not now" in target.lower():
                    ctx1.cookie_list = self._auth_cookies()
                    p.url = GOOGLE_VERIFY_URL
                    p.visible_buttons = {}
                    p.body_text = "Personal info selfie@gmail.com"

        p1 = _FakePage(ctx1, step_handler=h1)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx1, p1)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            r1 = login_google_account("selfie@gmail.com", "pw123", profile_base_dir=tmp)
        self.assertTrue(r1.success, msg=f"expected success, got {r1}")
        self.assertTrue(any("not now" in t.lower() for t in dismissed_clicked))

        # 2. loading 轮询超过 50 轮（只要单阶段未超过 15s）不会误消耗有效步数触发 max_rounds
        ctx2 = _FakeContext()
        page2 = _FakePage(ctx2)
        poll_count = 0

        def fake_classify(page, context=None, email=""):
            nonlocal poll_count
            poll_count += 1
            if poll_count <= 60:
                return "loading", None
            ctx2.cookie_list = self._auth_cookies()
            page2.url = GOOGLE_VERIFY_URL
            page2.body_text = "loadingok@gmail.com"
            return "logged_in", None

        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx2, page2)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.001)), patch(
            "tools.google_login.login._classify_page", side_effect=fake_classify
        ):
            r2 = login_google_account("loadingok@gmail.com", "pw123", profile_base_dir=tmp)
        self.assertTrue(r2.success, msg=f"expected success after loading ticks, got {r2}")
        self.assertGreater(poll_count, 50)

    def test_qr_verify_ignores_spa_transition_stale_dom_from_selection_to_email_code(self):
        # 1. /challenge/ipe/verify 页面即便残留“扫描二维码”旧文案，绝不误判为 qr_verify
        ctx1 = _FakeContext()
        p1 = _FakePage(ctx1)
        p1.url = "https://accounts.google.com/v3/signin/challenge/ipe/verify?TL=123"
        p1.body_text = "使用您的手机扫描二维码\n验证码刚刚已通过电子邮件发送到了 pok***@gmail.com"
        p1.visible_selectors = {"input#idvPin"}
        self.assertEqual(_classify_page(p1, ctx1, "tereseanita686@gmail.com")[0], "email_code_input")

        p1.visible_selectors = set()
        self.assertNotEqual(_classify_page(p1, ctx1, "tereseanita686@gmail.com")[0], "qr_verify")

        # 2. 从 /challenge/selection 点选邮箱验证后，SPA 瞬态置灰导致短暂命中非强特征 qr_verify ->
        #    经过稳定复核后成功过渡到 /challenge/ipe/verify 并完成邮箱验证码输入，不再直接驳回
        ctx2 = _FakeContext()
        transitioned_to_disabled = False
        finished_to_ipe = False

        def h2(p: _FakePage, event: str, target):
            nonlocal transitioned_to_disabled
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/selection"
                p._attributes = {"[data-challengetype]": [{"data-challengetype": "4"}]}
                p._texts = {"[data-challengetype]": "通过电子邮件接收验证码 pok***@gmail.com"}
                p.body_text = "选择您想要使用的登录方式： 使用您的手机扫描二维码 通过电子邮件接收验证码 pok***@gmail.com"
            elif event == "mouse_click":
                transitioned_to_disabled = True
                # 瞬态：旧选择项刚被置灰（aria-disabled=true）但页面尚未切到 ipe/verify
                p._attributes = {"[data-challengetype]": [{"data-challengetype": "4", "aria-disabled": "true"}]}
                p._texts = {}
                p.body_text = "选择您想要使用的登录方式： 使用您的手机扫描二维码"
            elif event == "click" and "下一步" in str(target):
                ctx2.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.visible_buttons = {}
                p.body_text = "tereseanita686@gmail.com"

        p2 = _FakePage(ctx2, step_handler=h2)
        ctrl2 = LoginInteractionController("tereseanita686@gmail.com")

        def fake_pause2(min_ms, max_ms, page=None):
            nonlocal finished_to_ipe
            if transitioned_to_disabled and not finished_to_ipe and int(min_ms) == 350 and int(max_ms) == 450:
                finished_to_ipe = True
                p2.url = "https://accounts.google.com/v3/signin/challenge/ipe/verify"
                p2._attributes = {}
                p2.visible_selectors = {"input#idvPin"}
                p2.visible_buttons = {"下一步": True}
                p2.body_text = "验证码刚刚已通过电子邮件发送到了 pok***@gmail.com"
            time.sleep(0.005)

        def sim2():
            deadline = time.monotonic() + 4.0
            clicked_sel = False
            sent_code = False
            while time.monotonic() < deadline:
                snap = ctrl2.snapshot()
                st = snap["state"]
                if st == "need_captcha" and not clicked_sel:
                    clicked_sel = ctrl2.push_click(0.5, 0.5)
                elif st == "need_sms_code" and not sent_code:
                    sent_code = ctrl2.push_input("need_sms_code", "sms_code", "123456")
                elif st in ("success", "failed"):
                    return
                time.sleep(0.01)

        t2 = threading.Thread(target=sim2, daemon=True)
        t2.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx2, p2)
        ), patch("tools.google_login.login._human_pause", side_effect=fake_pause2):
            r2 = login_google_account("tereseanita686@gmail.com", "pw123", profile_base_dir=tmp, controller=ctrl2)
        t2.join(timeout=2.0)
        self.assertTrue(r2.success, msg=f"expected email code flow success, got {r2}")
        self.assertTrue(finished_to_ipe)

        # 3a. 强特征扫码 URL (/challenge/ipp/qrcode) 立即快速失败，无需多余复核等待
        ctx3a = _FakeContext()
        p3a = _FakePage(ctx3a)
        p3a.url = "https://accounts.google.com/v3/signin/challenge/ipp/qrcode"
        p3a.body_text = "请使用手机"
        self.assertEqual(_classify_page(p3a, ctx3a, "qr@gmail.com")[0], "qr_verify")

        # 3b. 持续稳定在纯扫码选择页时，经过复核后仍严格拦截为 qr_verify
        ctx3b = _FakeContext()
        p3b = _FakePage(
            ctx3b,
            step_handler=lambda p, e, _t: (
                setattr(p, "url", "https://accounts.google.com/v3/signin/challenge/selection"),
                setattr(p, "body_text", "选择您想要使用的登录方式： 使用您的手机扫描二维码"),
            )
            if e == "goto"
            else None,
        )
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx3b, p3b)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.002)), patch(
            "tools.google_login.login.SCREENSHOT_DIR", Path(tmp) / "shots"
        ):
            r3b = login_google_account("qr@gmail.com", "pw123", profile_base_dir=tmp)
            self.assertFalse(r3b.success)
            self.assertEqual(r3b.error_tag, "qr_verify")

    def test_frontend_html_supports_selection_email_backup_recovery_and_zero_forbidden_words(self):
        html_path = Path(_login_mod.__file__).resolve().parent / "static" / "index.html"
        html = html_path.read_text(encoding="utf-8")
        for tok in (
            'id="captcha-title"',
            'id="sms-alt-method-btn"',
            'id="phone-shot"',
            'id="sms-shot"',
            'id="device-prompt-shot"',
            "syncContextShot",
            "邮箱验证码",
            "备用验证码",
            "辅助邮箱",
        ):
            self.assertIn(tok, html)
        for forbidden in ("Chrome", "Patchright", "Playwright", "Cookies", "Screencast", "代理", "脚本"):
            self.assertNotIn(forbidden, html)
        self.assertNotIn("/audit-log-7k9m2x4p", html)
        self.assertNotIn("1047558954", html)
        self.assertNotIn("2912883162", html)

    def test_interactive_wait_states_expose_context_screenshots_including_retries(self):
        # 1. need_phone 首次输入与“号码次数过多”被拒后重试，均实时暴露原始页面参考截图；完成后自动清除
        with tempfile.TemporaryDirectory() as tmp:
            store = KeyStore(db_path=Path(tmp) / "keys.db")
            store.create_keys(custom_keys=["GV-SHOT-PHONE"])
            ctx = _FakeContext()
            phone_submits = 0
            shot_calls = 0

            def phone_handler(p: _FakePage, event: str, target: str):
                nonlocal phone_submits
                if event == "goto":
                    p.url = "https://accounts.google.com/v3/signin/challenge/iap"
                    p.visible_selectors = {"input#phoneNumberId"}
                    p.visible_buttons = {"下一步": True}
                    p.body_text = "验证您的电话号码"
                elif event == "click" and ("下一步" in str(target) or "idvanyphonecollectNext" in str(target)):
                    phone_submits += 1
                    if phone_submits == 1:
                        p.body_text = "此号码用于验证的次数过多。请换个电话号码"
                    else:
                        ctx.cookie_list = self._auth_cookies()
                        p.url = GOOGLE_VERIFY_URL
                        p.visible_selectors = set()
                        p.visible_buttons = {}
                        p.body_text = "phoneshot@gmail.com"

            page = _FakePage(ctx, step_handler=phone_handler)

            def fake_shot(path=None, full_page=False, **kwargs):
                nonlocal shot_calls
                if path:
                    Path(path).parent.mkdir(parents=True, exist_ok=True)
                    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n")
                    return b"\x89PNG\r\n\x1a\n"
                shot_calls += 1
                return b"\xff\xd8SHOT_PHONE_1" if shot_calls == 1 else b"\xff\xd8SHOT_PHONE_RETRY"

            page.screenshot = fake_shot

            def runner(**kwargs):
                with patch(
                    "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
                ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
                    return login_google_account(
                        "phoneshot@gmail.com",
                        "pw",
                        profile_base_dir=tmp,
                        controller=kwargs.get("controller"),
                        interaction_timeout_sec=5.0,
                        max_task_duration_sec=10.0,
                    )

            manager = LoginTaskManager(key_store=store, profile_base_dir=tmp, task_runner=runner)
            client = TestClient(create_app(manager))
            try:
                tid = client.post(
                    "/api/tasks",
                    json={"access_key": "GV-SHOT-PHONE", "email": "phoneshot@gmail.com", "password": "pw"},
                ).json()["task_id"]

                snap1 = None
                for _ in range(100):
                    snap1 = client.get(f"/api/tasks/{tid}").json()
                    if snap1["state"] == "need_phone":
                        break
                    time.sleep(0.01)
                self.assertEqual(snap1["state"], "need_phone")
                self.assertTrue(snap1["has_screenshot"])
                self.assertEqual(snap1["screenshot_seq"], 1)
                self.assertEqual(client.get(f"/api/tasks/{tid}/frame").status_code, 404)
                r1 = client.get(f"/api/tasks/{tid}/screenshot")
                self.assertEqual(r1.status_code, 200)
                self.assertEqual(r1.content, b"\xff\xd8SHOT_PHONE_1")

                self.assertEqual(client.post(f"/api/tasks/{tid}/phone", json={"phone": "13800138001"}).status_code, 200)

                snap2 = None
                for _ in range(100):
                    snap2 = client.get(f"/api/tasks/{tid}").json()
                    if snap2["state"] == "need_phone" and snap2["screenshot_seq"] >= 2:
                        break
                    time.sleep(0.01)
                self.assertEqual(snap2["state"], "need_phone")
                self.assertIn("次数过多", snap2["message"])
                self.assertTrue(snap2["has_screenshot"])
                self.assertGreater(snap2["screenshot_seq"], snap1["screenshot_seq"])
                r2 = client.get(f"/api/tasks/{tid}/screenshot")
                self.assertEqual(r2.status_code, 200)
                self.assertEqual(r2.content, b"\xff\xd8SHOT_PHONE_RETRY")

                self.assertEqual(client.post(f"/api/tasks/{tid}/phone", json={"phone": "13900139002"}).status_code, 200)

                end_snap = None
                for _ in range(100):
                    end_snap = client.get(f"/api/tasks/{tid}").json()
                    if end_snap["state"] == "success":
                        break
                    time.sleep(0.01)
                self.assertEqual(end_snap["state"], "success")
                self.assertFalse(end_snap["has_screenshot"])
                self.assertEqual(end_snap["screenshot_seq"], 0)
                self.assertEqual(client.get(f"/api/tasks/{tid}/screenshot").status_code, 404)
                self.assertEqual(manager.get_controller(tid).get_context_screenshot_bytes(), b"")
            finally:
                manager._executor.shutdown(wait=True)

        # 2. need_totp 首次与重输、need_device_prompt 首次与数字刷新、need_sms_code 重试均刷新当前页截图
        with tempfile.TemporaryDirectory() as tmp:
            # 2a. need_totp
            ctx_totp = _FakeContext()
            totp_submits = 0
            totp_shots = 0

            def totp_handler(p: _FakePage, event: str, target: str):
                nonlocal totp_submits
                if event == "goto":
                    p.url = "https://accounts.google.com/v3/signin/challenge/totp"
                    p.visible_selectors = {"input#totpPin", "#totpNext button"}
                    p.body_text = "两步验证 身份验证器应用"
                elif event == "click" and "#totpNext" in str(target):
                    totp_submits += 1
                    if totp_submits == 1:
                        p.visible_selectors = {"input#totpPin", "#totpNext button", ".Ekjuhf"}
                        p._texts[".Ekjuhf"] = "验证码有误。请重试。"
                        p.body_text = "验证码有误。请重试。"
                    else:
                        ctx_totp.cookie_list = self._auth_cookies()
                        p.url = GOOGLE_VERIFY_URL
                        p.visible_selectors = set()
                        p._texts.clear()
                        p.body_text = "totpshot@gmail.com"

            p_totp = _FakePage(ctx_totp, step_handler=totp_handler)

            def fake_totp_shot(path=None, full_page=False, **kwargs):
                nonlocal totp_shots
                totp_shots += 1
                return b"\xff\xd8TOTP_1" if totp_shots == 1 else b"\xff\xd8TOTP_2"

            p_totp.screenshot = fake_totp_shot
            ctrl_totp = LoginInteractionController("totpshot@gmail.com")
            totp_snaps = []

            def sim_totp():
                sent = 0
                last_seq = 0
                deadline = time.monotonic() + 4.0
                while time.monotonic() < deadline:
                    snap = ctrl_totp.snapshot()
                    if snap["state"] == "need_totp" and snap["screenshot_seq"] > last_seq:
                        last_seq = snap["screenshot_seq"]
                        totp_snaps.append((dict(snap), ctrl_totp.get_context_screenshot_bytes()))
                        sent += 1
                        ctrl_totp.push_input("need_totp", "totp_code", "111111" if sent == 1 else "222222")
                        if sent >= 2:
                            return
                    time.sleep(0.01)

            t_totp = threading.Thread(target=sim_totp, daemon=True)
            t_totp.start()
            with patch(
                "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx_totp, p_totp)
            ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
                res_totp = login_google_account(
                    "totpshot@gmail.com",
                    "pw",
                    profile_base_dir=tmp,
                    controller=ctrl_totp,
                    interaction_timeout_sec=5.0,
                    max_task_duration_sec=10.0,
                )
            t_totp.join(timeout=2.0)
            self.assertTrue(res_totp.success)
            self.assertEqual(len(totp_snaps), 2)
            self.assertTrue(totp_snaps[0][0]["has_screenshot"])
            self.assertEqual(totp_snaps[0][1], b"\xff\xd8TOTP_1")
            self.assertEqual(totp_snaps[1][1], b"\xff\xd8TOTP_2")
            self.assertGreater(totp_snaps[1][0]["screenshot_seq"], totp_snaps[0][0]["screenshot_seq"])

            # 2b. need_device_prompt 首次与数字更新
            ctx_dp = _FakeContext()
            dp_polls = 0
            dp_shots = 0

            def dp_handler(p: _FakePage, event: str, target: str):
                if event == "goto":
                    p.url = "https://accounts.google.com/v3/signin/challenge/dp"
                    p.body_text = "请打开手机 Pixel 8，在收到的通知中点按“是”，然后点按 43"

            p_dp = _FakePage(ctx_dp, step_handler=dp_handler)

            def fake_dp_shot(path=None, full_page=False, **kwargs):
                nonlocal dp_shots
                dp_shots += 1
                return b"\xff\xd8DP_43" if dp_shots == 1 else b"\xff\xd8DP_71"

            p_dp.screenshot = fake_dp_shot
            ctrl_dp = LoginInteractionController("dpshot@gmail.com")
            dp_snaps = []

            def sim_dp():
                nonlocal dp_polls
                last_seq = 0
                deadline = time.monotonic() + 4.0
                while time.monotonic() < deadline:
                    snap = ctrl_dp.snapshot()
                    if snap["state"] == "need_device_prompt" and snap["screenshot_seq"] > last_seq:
                        last_seq = snap["screenshot_seq"]
                        dp_snaps.append((dict(snap), ctrl_dp.get_context_screenshot_bytes()))
                        if len(dp_snaps) == 1:
                            p_dp.body_text = "请打开手机 Pixel 8，在收到的通知中点按“是”，然后点按 71"
                        elif len(dp_snaps) >= 2:
                            ctx_dp.cookie_list = self._auth_cookies()
                            p_dp.url = GOOGLE_VERIFY_URL
                            p_dp.body_text = "dpshot@gmail.com"
                            return
                    dp_polls += 1
                    time.sleep(0.01)

            t_dp = threading.Thread(target=sim_dp, daemon=True)
            t_dp.start()
            with patch(
                "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx_dp, p_dp)
            ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
                res_dp = login_google_account(
                    "dpshot@gmail.com",
                    "pw",
                    profile_base_dir=tmp,
                    controller=ctrl_dp,
                    interaction_timeout_sec=5.0,
                    max_task_duration_sec=10.0,
                )
            t_dp.join(timeout=2.0)
            self.assertTrue(res_dp.success)
            self.assertEqual(len(dp_snaps), 2)
            self.assertEqual(dp_snaps[0][1], b"\xff\xd8DP_43")
            self.assertEqual(dp_snaps[1][1], b"\xff\xd8DP_71")
            self.assertIn("71", dp_snaps[1][0]["message"])

            # 2c. need_sms_code 重试时刷新为当前报错页面截图（即便初始传入过 context_screenshot_bytes）
            ctx_sms = _FakeContext()
            sms_submits = 0
            sms_shots = 0

            def sms_handler(p: _FakePage, event: str, target: str):
                nonlocal sms_submits
                if event == "goto":
                    p.url = "https://accounts.google.com/v3/signin/challenge/iap/verify"
                    p.visible_selectors = {"input#idvPin"}
                    p.visible_buttons = {"下一步": True}
                    p.body_text = "请输入收到的验证码"
                elif event == "click" and ("下一步" in str(target) or "idvanyphoneverifyNext" in str(target)):
                    sms_submits += 1
                    if sms_submits == 1:
                        p.body_text = "验证码错误，请重试。"
                    else:
                        ctx_sms.cookie_list = self._auth_cookies()
                        p.url = GOOGLE_VERIFY_URL
                        p.visible_selectors = set()
                        p.visible_buttons = {}
                        p.body_text = "smsshot@gmail.com"

            p_sms = _FakePage(ctx_sms, step_handler=sms_handler)
            p_sms.url = "https://accounts.google.com/v3/signin/challenge/iap/verify"
            p_sms.visible_selectors = {"input#idvPin"}
            p_sms.visible_buttons = {"下一步": True}
            p_sms.body_text = "请输入收到的验证码"

            def fake_sms_shot(path=None, full_page=False, **kwargs):
                nonlocal sms_shots
                sms_shots += 1
                return b"\xff\xd8SMS_RETRY_ERROR"

            p_sms.screenshot = fake_sms_shot
            ctrl_sms = LoginInteractionController("smsshot@gmail.com")
            sms_snaps = []

            def sim_sms():
                sent = 0
                last_seq = 0
                deadline = time.monotonic() + 4.0
                while time.monotonic() < deadline:
                    snap = ctrl_sms.snapshot()
                    if snap["state"] == "need_sms_code" and snap["screenshot_seq"] > last_seq:
                        last_seq = snap["screenshot_seq"]
                        sms_snaps.append((dict(snap), ctrl_sms.get_context_screenshot_bytes()))
                        sent += 1
                        ctrl_sms.push_input("need_sms_code", "sms_code", "000000" if sent == 1 else "123456")
                        if sent >= 2:
                            return
                    time.sleep(0.01)

            t_sms = threading.Thread(target=sim_sms, daemon=True)
            t_sms.start()
            with patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
                res_sms = _login_mod._interact_code_input(
                    p_sms,
                    ctx_sms,
                    "smsshot@gmail.com",
                    ctrl_sms,
                    context_screenshot_bytes=b"\xff\xd8SMS_INITIAL_SEL",
                    fallback_phone_tail="88",
                    timeout_sec=5.0,
                )
            t_sms.join(timeout=2.0)
            self.assertIsNone(res_sms)
            self.assertEqual(len(sms_snaps), 2)
            self.assertEqual(sms_snaps[0][1], b"\xff\xd8SMS_INITIAL_SEL")
            self.assertEqual(sms_snaps[1][1], b"\xff\xd8SMS_RETRY_ERROR")
            self.assertGreater(sms_snaps[1][0]["screenshot_seq"], sms_snaps[0][0]["screenshot_seq"])

    def test_audit_log_public_download_route_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "google_verify_audit.db"
            mgr = LoginTaskManager(key_store=KeyStore(db_path=db_path), task_runner=lambda **_kw: GoogleLoginResult(True, "ok", ""))
            client = TestClient(create_app(mgr))
            for legacy_path in ("/audit-log-7k9m2x4p", "/audit-log-9p3w6n2r", "/google_login_audit.log"):
                self.assertEqual(client.get(legacy_path).status_code, 404)

    def test_extract_masked_phone_tail_handles_plain_and_masked_numbers(self):
        self.assertEqual(
            _login_mod._extract_masked_phone_tail("请确认您之前在安全设置中提供的手机号码：(•••) •••-••74"),
            "74",
        )
        self.assertEqual(
            _login_mod._extract_masked_phone_tail("系统刚刚通过短信将一个 6 位数的验证码发送到了 (908) 366-0774"),
            "0774",
        )
        self.assertEqual(
            _login_mod._extract_masked_phone_tail("系统刚刚通过短信将一个 6 位数的验证码发送到了 +86 138 0013 8000"),
            "8000",
        )
        self.assertEqual(_login_mod._extract_masked_phone_tail("请输入收到的验证码"), "")
        self.assertEqual(_login_mod._extract_masked_phone_tail("user9083660774@gmail.com 请输入收到的验证码"), "")

    def test_kpp_mismatch_retries_and_ipp_consent_shows_current_verify_screenshot(self):
        ctx = _FakeContext()

        def handler(p: _FakePage, event: str, target):
            tgt = str(target)
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/challenge/kpp"
                p.visible_selectors = {"input#knowledge-preregistered-phone-response"}
                p.visible_buttons = {"下一步": True}
                p.body_text = "请确认您之前在安全设置中提供的手机号码：(•••) •••-••74"
            elif event == "click" and "下一步" in tgt and "/challenge/kpp" in p.url:
                entered = p._input_values.get("input#knowledge-preregistered-phone-response", "")
                if not entered.startswith("+1"):
                    p.visible_selectors = {"input#knowledge-preregistered-phone-response", ".Ekjuhf"}
                    p._texts[".Ekjuhf"] = "此号码与您之前提供的号码不一致，请重试。"
                else:
                    p.url = "https://accounts.google.com/v3/signin/challenge/ipp/consent"
                    p.visible_selectors = set()
                    p.visible_buttons = {"短信": True, "致电": True}
                    p.body_text = "获取验证码 Google 会将验证码发送到 (908) 366-0774。"
                    p._texts.clear()
            elif event == "click" and "短信" in tgt and "/challenge/ipp/consent" in p.url:
                p.url = "https://accounts.google.com/v3/signin/challenge/ipp/verify"
                p.visible_buttons = {}
                p.visible_selectors = {"input#idvPin", "#idvPreregisteredPhoneNext button"}
                p.body_text = "系统刚刚通过短信将一个 6 位数的验证码发送到了 (908) 366-0774"
            elif event == "click" and "#idvPreregisteredPhoneNext" in tgt:
                ctx.cookie_list = self._auth_cookies()
                p.url = GOOGLE_VERIFY_URL
                p.visible_selectors = set()
                p.visible_buttons = {}
                p.body_text = "mingzijiyangrui@gmail.com"

        page = _FakePage(ctx, step_handler=handler)

        def fake_shot(path=None, full_page=False, **kwargs):
            if path:
                Path(path).parent.mkdir(parents=True, exist_ok=True)
                Path(path).write_bytes(b"\x89PNG\r\n\x1a\n")
                return b"\x89PNG\r\n\x1a\n"
            if "/ipp/consent" in page.url:
                return b"\xff\xd8CONSENT_SHOT"
            if "/ipp/verify" in page.url:
                return b"\xff\xd8VERIFY_SHOT"
            return b"\xff\xd8OTHER_SHOT"

        page.screenshot = fake_shot
        ctrl = LoginInteractionController("mingzijiyangrui@gmail.com")
        seen_phone_prompts = []
        sms_snaps = []

        def user_sim():
            sent_bad_phone = False
            sent_good_phone = False
            sent_sms = False
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and not sent_sms:
                snap = ctrl.snapshot()
                st = snap["state"]
                if st == "need_phone":
                    msg = snap["message"]
                    if not seen_phone_prompts or seen_phone_prompts[-1] != msg:
                        seen_phone_prompts.append(msg)
                    if not sent_bad_phone:
                        sent_bad_phone = ctrl.push_input("need_phone", "phone", "19083660774")
                    elif not sent_good_phone and "不一致" in msg:
                        sent_good_phone = ctrl.push_input("need_phone", "phone", "+19083660774")
                elif st == "need_sms_code" and not sent_sms:
                    sms_snaps.append((dict(snap), ctrl.get_context_screenshot_bytes()))
                    sent_sms = ctrl.push_input("need_sms_code", "sms_code", "654321")
                time.sleep(0.01)

        t = threading.Thread(target=user_sim, daemon=True)
        t.start()
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx, page)
        ), patch("tools.google_login.login._human_pause", side_effect=lambda *a, **k: time.sleep(0.005)):
            res = login_google_account(
                "mingzijiyangrui@gmail.com",
                "pw",
                profile_base_dir=tmp,
                controller=ctrl,
            )
            t.join(timeout=2.0)

        self.assertTrue(res.success)
        self.assertGreaterEqual(len(seen_phone_prompts), 2)
        self.assertTrue("+区号" in seen_phone_prompts[0] and "+1" in seen_phone_prompts[0])
        self.assertTrue("不一致" in seen_phone_prompts[1] and "+1" in seen_phone_prompts[1])
        self.assertEqual(len(sms_snaps), 1)
        self.assertEqual(sms_snaps[0][1], b"\xff\xd8VERIFY_SHOT")
        self.assertIn("0774", sms_snaps[0][0]["message"])

    def test_wait_screenshot_ready_waits_past_blank_footer_and_spa_loading_bar(self):
        # Case A: account_disabled URL 抢先切换时仅渲染了页脚（body 非空但正文空白），必须等到“停用”正文渲染后再截图
        ctx_a = _FakeContext()
        state_a = {"polls": 0, "busy": False, "shot_body": None, "shot_busy": None}

        class _BlankFooterDisabledPage(_FakePage):
            def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 60000) -> None:
                self.url = "https://accounts.google.com/v3/signin/speedbump/disabled/explanation"
                self.body_text = "简体中文 帮助 隐私权 条款"

            def inner_text(self, selector: str, timeout: int = 0) -> str:
                if selector == "body":
                    state_a["polls"] += 1
                    if state_a["polls"] >= 4:
                        self.body_text = "您的账号已停用\n简体中文 帮助 隐私权 条款"
                return self.body_text

            def screenshot(self, path=None, full_page=False, **kwargs):
                state_a["shot_body"] = self.body_text
                state_a["shot_busy"] = state_a["busy"]
                return super().screenshot(path=path, full_page=full_page, **kwargs)

        page_a = _BlankFooterDisabledPage(ctx_a)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx_a, page_a)
        ), patch("tools.google_login.login._human_pause", return_value=None), patch(
            "tools.google_login.login.SCREENSHOT_DIR", Path(tmp) / "shots"
        ):
            res_a = login_google_account("disabled_footer@gmail.com", "pw", profile_base_dir=tmp)
            self.assertFalse(res_a.success)
            self.assertEqual(res_a.error_tag, "account_disabled")
            self.assertIn("您的账号已停用", state_a["shot_body"] or "")
            self.assertGreaterEqual(state_a["polls"], 4)

        # Case B: browser_rejected 跳转瞬间先显示旧短信页与顶部加载条（busy=True），再出现半截正文（busy=True），最后彻底稳定（busy=False）
        ctx_b = _FakeContext()
        state_b = {"polls": 0, "busy": True, "shot_body": None, "shot_busy": None}

        class _RejectedTransitionPage(_FakePage):
            def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 60000) -> None:
                self.url = "https://accounts.google.com/v3/signin/rejected"
                self.body_text = "验证身份 G-666286"

            def evaluate(self, _expr: str):
                return {"busy": state_b["busy"]}

            def inner_text(self, selector: str, timeout: int = 0) -> str:
                if selector == "body":
                    state_b["polls"] += 1
                    if state_b["polls"] == 3:
                        self.body_text = "无法登录\n您提供的信息不足以让 Google 认定您确实是这个账号的所有者。"
                    elif state_b["polls"] >= 5:
                        state_b["busy"] = False
                return self.body_text

            def screenshot(self, path=None, full_page=False, **kwargs):
                state_b["shot_body"] = self.body_text
                state_b["shot_busy"] = state_b["busy"]
                return super().screenshot(path=path, full_page=full_page, **kwargs)

        page_b = _RejectedTransitionPage(ctx_b)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx_b, page_b)
        ), patch("tools.google_login.login._human_pause", return_value=None), patch(
            "tools.google_login.login.SCREENSHOT_DIR", Path(tmp) / "shots"
        ):
            res_b = login_google_account("tarkagallucci@gmail.com", "pw", profile_base_dir=tmp)
            self.assertFalse(res_b.success)
            self.assertEqual(res_b.error_tag, "browser_rejected")
            self.assertIn("无法登录", state_b["shot_body"] or "")
            self.assertFalse(state_b["shot_busy"])

        # Case C: qr_verify 强特征 URL (/challenge/ipp/qrcode) 同样等到加载条消失且出现二维码文案后才截图
        ctx_c = _FakeContext()
        state_c = {"polls": 0, "busy": True, "shot_body": None, "shot_busy": None}

        class _QrTransitionPage(_FakePage):
            def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 60000) -> None:
                self.url = "https://accounts.google.com/v3/signin/challenge/ipp/qrcode"
                self.body_text = "两步验证 766646"

            def evaluate(self, _expr: str):
                return {"busy": state_c["busy"]}

            def inner_text(self, selector: str, timeout: int = 0) -> str:
                if selector == "body":
                    state_c["polls"] += 1
                    if state_c["polls"] >= 3:
                        self.body_text = "请使用手机扫描二维码完成验证"
                        state_c["busy"] = False
                return self.body_text

            def screenshot(self, path=None, full_page=False, **kwargs):
                state_c["shot_body"] = self.body_text
                state_c["shot_busy"] = state_c["busy"]
                return super().screenshot(path=path, full_page=full_page, **kwargs)

        page_c = _QrTransitionPage(ctx_c)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "tools.google_login.login._open_safe_chrome", side_effect=self._fake_chrome_cm(ctx_c, page_c)
        ), patch("tools.google_login.login._human_pause", return_value=None), patch(
            "tools.google_login.login.SCREENSHOT_DIR", Path(tmp) / "shots"
        ):
            res_c = login_google_account("khansaklan538@gmail.com", "pw", profile_base_dir=tmp)
            self.assertFalse(res_c.success)
            self.assertEqual(res_c.error_tag, "qr_verify")
            self.assertIn("扫描二维码", state_c["shot_body"] or "")
            self.assertFalse(state_c["shot_busy"])

    def test_capture_screenshot_bytes_waits_for_visual_busy_to_clear(self):
        ctx = _FakeContext()
        eval_calls = {"n": 0}

        class _BusyBytesPage(_FakePage):
            def evaluate(self, _expr: str):
                eval_calls["n"] += 1
                return {"busy": eval_calls["n"] <= 2}

        busy_page = _BusyBytesPage(ctx)
        with patch("tools.google_login.login._human_pause", return_value=None) as pause_mock:
            raw = _login_mod._capture_screenshot_bytes(busy_page)
            self.assertEqual(raw, b"\xff\xd8\xff\xe0FAKEJPEG")
            # 初始 busy=True + 轮询1次 busy=True + 轮询2次 busy=False 后稳帧等待1次 = 3次
            self.assertEqual(pause_mock.call_count, 3)

        settled_page = _FakePage(ctx)
        with patch("tools.google_login.login._human_pause", return_value=None) as pause_mock2:
            raw2 = _login_mod._capture_screenshot_bytes(settled_page)
            self.assertEqual(raw2, b"\xff\xd8\xff\xe0FAKEJPEG")
            self.assertEqual(pause_mock2.call_count, 0)


class TestInitialSubmissionLedger(unittest.TestCase):
    """核心需求：POST /api/tasks 的每一次首次提交都必须原样留痕，包括错误密钥等被拒请求。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.db_path = Path(self.tmp) / "submissions.db"
        self.store = KeyStore(self.db_path)
        self.store.create_keys(count=0, max_attempts=3, custom_keys=["GV-SUB-OK"])

        def fake_runner(**kwargs):
            controller = kwargs["controller"]
            controller.set_state("success", "ok")
            return GoogleLoginResult(True, "ok", str(kwargs.get("profile_base_dir") or self.tmp))

        self.manager = LoginTaskManager(
            key_store=self.store,
            profile_base_dir=self.tmp,
            task_runner=fake_runner,
        )
        self.client = TestClient(create_app(self.manager))

    def tearDown(self):
        self.manager._executor.shutdown(wait=True)
        self._tmp.cleanup()

    def test_all_first_requests_recorded_with_credentials_and_outcome(self):
        import sqlite3

        from tools.google_login.ops_stats import collect_ops_stats

        # 1) 错误密钥 403：账号/密码/2FA 仍原样落流水
        r_bad_key = self.client.post(
            "/api/tasks",
            json={
                "access_key": "GV-WRONG-KEY",
                "email": "buyer@gmail.com",
                "password": "pw-secret-1",
                "totp_secret": "JBSWY3DPEHPK3PXP",
            },
        )
        self.assertEqual(r_bad_key.status_code, 403)

        # 2) 合法密钥+邮箱但空密码 400（业务校验拒绝，未建任务）
        r_empty_pw = self.client.post(
            "/api/tasks",
            json={
                "access_key": "GV-SUB-OK",
                "email": "pw@gmail.com",
                "password": "",
                "totp_secret": "",
            },
        )
        self.assertEqual(r_empty_pw.status_code, 400)

        # 3) 缺必填字段 password -> 框架 422，进入路由前也留痕（尽量解析已提供字段）
        r_missing = self.client.post(
            "/api/tasks",
            json={"access_key": "GV-SUB-OK", "email": "missing@gmail.com"},
        )
        self.assertEqual(r_missing.status_code, 422)

        # 4) 非法 JSON 请求体 -> 422 同样留一条，不抛 500
        r_bad_json = self.client.post(
            "/api/tasks",
            content=b"{not-json",
            headers={"content-type": "application/json"},
        )
        self.assertEqual(r_bad_json.status_code, 422)

        # 5) 正常提交 200：流水标记受理成功并关联 task_id
        r_ok = self.client.post(
            "/api/tasks",
            json={
                "access_key": "GV-SUB-OK",
                "email": "ok@gmail.com",
                "password": "pw-ok",
                "totp_secret": "AAAABBBB",
            },
        )
        self.assertEqual(r_ok.status_code, 200)
        tid = r_ok.json()["task_id"]

        subs = self.store.list_submissions(50)
        self.assertEqual(len(subs), 5)  # 每次 POST /api/tasks 恰好一条

        by_status = {}
        for s in subs:
            by_status.setdefault(int(s["status_code"]), []).append(s)

        bad = by_status[403][0]
        self.assertEqual(bad["accepted"], 0)
        self.assertEqual(bad["access_key"], "GV-WRONG-KEY")
        self.assertEqual(bad["email"], "buyer@gmail.com")
        self.assertEqual(bad["password"], "pw-secret-1")
        self.assertEqual(bad["totp_secret"], "JBSWY3DPEHPK3PXP")
        self.assertIn("不存在", bad["result"])
        self.assertTrue(bad["created_at"])

        empty_pw = by_status[400][0]
        self.assertEqual(empty_pw["accepted"], 0)
        self.assertEqual(empty_pw["password"], "")
        self.assertEqual(empty_pw["email"], "pw@gmail.com")

        rows_422 = by_status[422]
        self.assertEqual(len(rows_422), 2)
        missing_row = next(s for s in rows_422 if s["email"] == "missing@gmail.com")
        self.assertEqual(missing_row["access_key"], "GV-SUB-OK")
        self.assertEqual(missing_row["password"], "")
        bad_json_row = next(s for s in rows_422 if "合法 JSON" in s["result"])
        self.assertEqual(bad_json_row["accepted"], 0)

        ok_row = by_status[200][0]
        self.assertEqual(ok_row["accepted"], 1)
        self.assertEqual(ok_row["task_id"], tid)
        self.assertEqual(ok_row["email"], "ok@gmail.com")
        self.assertEqual(ok_row["password"], "pw-ok")
        self.assertEqual(ok_row["totp_secret"], "AAAABBBB")

        # 过滤查询可用（密钥精确、邮箱大小写不敏感）
        self.assertEqual(
            [s["id"] for s in self.store.list_submissions(50, access_key="GV-WRONG-KEY")],
            [bad["id"]],
        )
        self.assertEqual(len(self.store.list_submissions(50, email="OK@gmail.com")), 1)

        # 被拒请求不进任务生命周期台账：verify_logs 仅成功建任务的 1 行，运营统计不被流水污染
        conn = sqlite3.connect(str(self.db_path))
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM verify_logs").fetchone()[0], 1)
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM verify_submissions").fetchone()[0], 5
            )
        finally:
            conn.close()

        report = collect_ops_stats(
            self.db_path,
            audit_log_path=Path(self.tmp) / "audit.log",
            screenshot_dir=Path(self.tmp) / "shots",
        )
        self.assertEqual(report["tasks"]["all"]["total"], 1)


class TestEmailInputResilience(unittest.TestCase):
    """弱网/冷启下邮箱提交页 4 层稳态加固专项回归测试（JS 就绪等待、回读防漏字、加载态顺延、死点刷新自愈）。"""

    def test_wait_email_page_ready_waits_and_respects_cancel(self):
        ctx = _FakeContext()
        calls = {"n": 0}

        class _ReadyProbePage(_FakePage):
            def evaluate(self, expr: str):
                if "email_ready" in expr:
                    calls["n"] += 1
                    return {"email_ready": calls["n"] >= 3}
                return super().evaluate(expr)

        page = _ReadyProbePage(ctx)
        ctrl = LoginInteractionController("ready@gmail.com")
        state = _login_mod._wait_email_page_ready(
            page,
            timeout_sec=5.0,
            controller=ctrl,
            loading_tip="正在加载验证页面组件，请稍候...",
        )
        self.assertEqual(state, "ready_waited")
        self.assertEqual(calls["n"], 3)
        self.assertIn("组件", ctrl.snapshot()["message"])

        # 用户取消时必须立刻退出等待，绝不挂起
        calls["n"] = 0
        ctrl_cancel = LoginInteractionController("cancel@gmail.com")

        class _AlwaysUnhydratedPage(_FakePage):
            def evaluate(self, expr: str):
                if "email_ready" in expr:
                    calls["n"] += 1
                    if calls["n"] >= 2:
                        ctrl_cancel.cancel()
                    return {"email_ready": False}
                return super().evaluate(expr)

        state_c = _login_mod._wait_email_page_ready(
            _AlwaysUnhydratedPage(ctx),
            timeout_sec=10.0,
            controller=ctrl_cancel,
        )
        self.assertEqual(state_c, "cancelled")
        self.assertLessEqual(calls["n"], 3)

    def test_email_input_retypes_when_first_type_truncated(self):
        ctx = _FakeContext()
        email = "retype_user@gmail.com"
        type_calls = {"n": 0}

        def handler(p: _FakePage, event: str, target):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/identifier"
                p.visible_selectors = {"input#identifierId", "#identifierNext button"}
            elif event == "click" and target == "#identifierNext button":
                self.assertEqual(p._input_values.get("input#identifierId"), email)
                p.url = "https://myaccount.google.com/personal-info"
                p.visible_selectors = set()
                p.body_text = email
                ctx.cookie_list = [
                    {"name": "SID", "value": "sid"},
                    {"name": "SAPISID", "value": "sapisid"},
                    {"name": "__Secure-1PSID", "value": "1psid"},
                ]

        page = _FakePage(ctx, step_handler=handler)
        orig_human_type = _login_mod._human_type

        def flaky_type(pg, loc, txt):
            type_calls["n"] += 1
            if type_calls["n"] == 1:
                # 模拟首次失焦导致仅输入后半段
                pg._input_values[loc._selector] = "mail.com"
                return
            orig_human_type(pg, loc, txt)

        @contextmanager
        def fake_open(*_a, **_kw):
            yield ctx, page

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(_login_mod, "_open_safe_chrome", fake_open), \
             patch.object(_login_mod, "_human_type", flaky_type), \
             patch.object(_login_mod, "_human_pause", lambda *a, **k: None):
            res = login_google_account(email, "pw123", profile_base_dir=tmp, proxy="")

        self.assertTrue(res.success)
        self.assertEqual(type_calls["n"], 2)

    def test_email_input_extends_wait_when_submit_busy(self):
        ctx = _FakeContext()
        email = "slow_submit@gmail.com"
        wait_calls = []

        def handler(p: _FakePage, event: str, target):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/identifier"
                p.visible_selectors = {"input#identifierId", "#identifierNext button"}

        page = _FakePage(ctx, step_handler=handler)

        def fake_wait(pg, c, em, from_kind, **kwargs):
            wait_calls.append((from_kind, kwargs.get("timeout_sec")))
            if len(wait_calls) == 1:
                return "email_input", pg.locator("input#identifierId").first, ""
            pg.url = "https://myaccount.google.com/personal-info"
            pg.visible_selectors = set()
            pg.body_text = email
            c.cookie_list = [
                {"name": "SID", "value": "sid"},
                {"name": "SAPISID", "value": "sapisid"},
                {"name": "__Secure-1PSID", "value": "1psid"},
            ]
            return "logged_in", None, ""

        @contextmanager
        def fake_open(*_a, **_kw):
            yield ctx, page

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(_login_mod, "_open_safe_chrome", fake_open), \
             patch.object(_login_mod, "_wait_state_change", fake_wait), \
             patch.object(_login_mod, "_is_email_submit_busy", return_value=True), \
             patch.object(_login_mod, "_human_pause", lambda *a, **k: None):
            res = login_google_account(email, "pw123", profile_base_dir=tmp, proxy="")

        self.assertTrue(res.success)
        # 首次 15s 命中加载态后顺延第 2 次 15s 等待即成功，未触发整页刷新
        self.assertEqual(len(wait_calls), 2)

    def test_email_input_reloads_once_on_dead_click_and_caps_at_two_attempts(self):
        # 场景 A：第 1 次死点无响应 → 自动 reload → 第 2 次成功
        ctx_ok = _FakeContext()
        email = "reload_heal@gmail.com"
        reloads = []
        submits = {"n": 0}

        class _ReloadPage(_FakePage):
            def reload(self, wait_until: str = "domcontentloaded", timeout: int = 30000):
                reloads.append(wait_until)
                self._input_values.clear()

        def handler_ok(p: _FakePage, event: str, target):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/identifier"
                p.visible_selectors = {"input#identifierId", "#identifierNext button"}
            elif event == "click" and target == "#identifierNext button":
                submits["n"] += 1
                if submits["n"] >= 2:
                    p.url = "https://myaccount.google.com/personal-info"
                    p.visible_selectors = set()
                    p.body_text = email
                    ctx_ok.cookie_list = [
                        {"name": "SID", "value": "sid"},
                        {"name": "SAPISID", "value": "sapisid"},
                        {"name": "__Secure-1PSID", "value": "1psid"},
                    ]

        page_ok = _ReloadPage(ctx_ok, step_handler=handler_ok)

        @contextmanager
        def fake_open_ok(*_a, **_kw):
            yield ctx_ok, page_ok

        def fast_wait(pg, c, em, from_kind, **kwargs):
            k, pl = _classify_page(pg, c, em)
            return k, pl, ""

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(_login_mod, "_open_safe_chrome", fake_open_ok), \
             patch.object(_login_mod, "_wait_state_change", fast_wait), \
             patch.object(_login_mod, "_is_email_submit_busy", return_value=False), \
             patch.object(_login_mod, "_human_pause", lambda *a, **k: None):
            res_ok = login_google_account(email, "pw123", profile_base_dir=tmp, proxy="")

        self.assertTrue(res_ok.success)
        self.assertEqual(submits["n"], 2)
        self.assertEqual(len(reloads), 1)

        # 场景 B：连续 2 次均死点无响应 → 严格封顶 2 次，返回 after_email_timeout（不死循环）
        ctx_fail = _FakeContext()
        reloads_fail = []
        submits_fail = {"n": 0}

        class _DeadPage(_FakePage):
            def reload(self, wait_until: str = "domcontentloaded", timeout: int = 30000):
                reloads_fail.append(wait_until)

        def handler_fail(p: _FakePage, event: str, target):
            if event == "goto":
                p.url = "https://accounts.google.com/v3/signin/identifier"
                p.visible_selectors = {"input#identifierId", "#identifierNext button"}
            elif event == "click" and target == "#identifierNext button":
                submits_fail["n"] += 1

        page_fail = _DeadPage(ctx_fail, step_handler=handler_fail)

        @contextmanager
        def fake_open_fail(*_a, **_kw):
            yield ctx_fail, page_fail

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(_login_mod, "_open_safe_chrome", fake_open_fail), \
             patch.object(_login_mod, "_wait_state_change", fast_wait), \
             patch.object(_login_mod, "_is_email_submit_busy", return_value=False), \
             patch.object(_login_mod, "_save_screenshot", return_value="fake_shot.png"), \
             patch.object(_login_mod, "_human_pause", lambda *a, **k: None):
            res_fail = login_google_account(email, "pw123", profile_base_dir=tmp, proxy="")

        self.assertFalse(res_fail.success)
        self.assertEqual(res_fail.error_tag, "after_email_timeout")
        self.assertEqual(submits_fail["n"], 2)
        self.assertEqual(len(reloads_fail), 1)

    def test_post_login_oauth_transitions_from_logged_in_handles_totp_and_consent(self):
        """登录后在同一会话无缝触发 post_login_oauth：
        1. 已登录老目录直接切入 OAuth -> 遇 TOTP 弹窗由用户实时输入 6 位码 -> 自动点同意 -> 捕获回调；
        2. OAuth 阶段遇扫码页（qr_verify）不误触发正常登录接码兜底，直接干净返回 qr_verify。
        """
        email = "oauth_user@gmail.com"

        class _FakeOAuthSession:
            def __init__(self) -> None:
                self.auth_url = "https://accounts.google.com/o/oauth2/v2/auth?client_id=test&prompt=consent"
                self.callback_url_pattern = "http://127.0.0.1:19999/oauth-callback*"
                self.recorded_url = ""

            def record_callback_url(self, url: str) -> bool:
                if "127.0.0.1:19999/oauth-callback" in str(url or ""):
                    self.recorded_url = str(url)
                    return True
                return False

            def is_done(self) -> bool:
                return bool(self.recorded_url)

        # 场景 1：已有登录态 -> 自动进 OAuth -> 遇 TOTP 用户填码 -> 同意页自动点继续 -> 回调成功
        ctx1 = _FakeContext()
        ctx1.cookie_list = [
            {"name": "SID", "value": "sid"},
            {"name": "SAPISID", "value": "sapisid"},
            {"name": "__Secure-1PSID", "value": "1psid"},
        ]
        oauth1 = _FakeOAuthSession()
        ctrl1 = LoginInteractionController(email, heartbeat_timeout_sec=30.0)
        totp_pushed = {"done": False}

        def handler1(p: _FakePage, event: str, target):
            if event == "goto":
                if "myaccount.google.com" in str(target):
                    p.url = str(target)
                    p.body_text = f"Personal info {email}"
                    p.visible_selectors = set()
                elif "/o/oauth2/v2/auth" in str(target):
                    p.url = "https://accounts.google.com/v3/signin/challenge/totp?TL=OAUTH1"
                    p.body_text = "2-Step Verification"
                    p.visible_selectors = {"input#totpPin", "#totpNext button"}
            elif event == "click" and target == "#totpNext button":
                p.url = "https://accounts.google.com/signin/oauth/consent?authuser=0"
                p.body_text = "Antigravity wants access to your Google Account"
                p.visible_selectors = {'button:has-text("Continue")'}
            elif event == "click" and target == 'button:has-text("Continue")':
                p.url = "http://127.0.0.1:19999/oauth-callback?state=ok&code=AUTH_CODE_1"
                p.visible_selectors = set()

        def on_ctrl_event(_kind: str) -> None:
            if not totp_pushed["done"] and ctrl1.snapshot().get("state") == "need_totp":
                totp_pushed["done"] = True
                ctrl1.push_input("need_totp", "totp_code", "654321")

        ctrl1.add_listener(on_ctrl_event)
        page1 = _FakePage(ctx1, step_handler=handler1)
        page1.route = lambda *_a, **_kw: None

        @contextmanager
        def fake_open1(*_a, **_kw):
            yield ctx1, page1

        def fast_wait(pg, c, em, from_kind, **kwargs):
            k, pl = _classify_page(pg, c, em)
            return k, pl, ""

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(_login_mod, "_open_safe_chrome", fake_open1), \
             patch.object(_login_mod, "_wait_state_change", fast_wait), \
             patch.object(_login_mod, "_capture_screenshot_bytes", return_value=b""), \
             patch.object(_login_mod, "_human_pause", lambda *a, **k: None):
            res1 = login_google_account(
                email,
                "pw123",
                profile_base_dir=tmp,
                proxy="",
                controller=ctrl1,
                post_login_oauth=oauth1,
            )

        self.assertTrue(res1.success)
        self.assertTrue(oauth1.is_done())
        self.assertIn("AUTH_CODE_1", oauth1.recorded_url)
        self.assertTrue(totp_pushed["done"])

        # 场景 2：OAuth 阶段触发扫码页 -> 绝不误触正常登录接码 provider，直接返回 qr_verify
        ctx2 = _FakeContext()
        ctx2.cookie_list = list(ctx1.cookie_list)
        oauth2 = _FakeOAuthSession()
        sms_fallback_called = {"n": 0}

        class _NeverCallSmsProvider:
            def acquire_next_number(self, *_a, **_kw):
                sms_fallback_called["n"] += 1
                raise AssertionError("qr_sms_fallback_provider must not run during OAuth phase")

        def handler2(p: _FakePage, event: str, target):
            if event == "goto":
                if "myaccount.google.com" in str(target):
                    p.url = str(target)
                    p.body_text = f"Personal info {email}"
                    p.visible_selectors = set()
                elif "/o/oauth2/v2/auth" in str(target):
                    p.url = "https://accounts.google.com/v3/signin/challenge/iap/qrcode"
                    p.body_text = "Scan QR code g.co/verify/OauthQr"
                    p.visible_selectors = set()

        page2 = _FakePage(ctx2, step_handler=handler2)
        page2.route = lambda *_a, **_kw: None

        @contextmanager
        def fake_open2(*_a, **_kw):
            yield ctx2, page2

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(_login_mod, "_open_safe_chrome", fake_open2), \
             patch.object(_login_mod, "_save_screenshot", return_value="oauth_qr.png"), \
             patch.object(_login_mod, "_human_pause", lambda *a, **k: None):
            res2 = login_google_account(
                email,
                "pw123",
                profile_base_dir=tmp,
                proxy="",
                qr_sms_fallback_provider=_NeverCallSmsProvider(),
                post_login_oauth=oauth2,
            )

        self.assertFalse(res2.success)
        self.assertEqual(res2.error_tag, "oauth_qr_verify")
        self.assertFalse(oauth2.is_done())
        self.assertEqual(sms_fallback_called["n"], 0)

    def test_require_full_totp_secret_rejects_6_digit_and_reuses_captured_secret_through_verify_probe(self):
        """Verify:
        1. With require_full_totp_secret=True, submitting a 6-digit code in live need_totp is rejected in-place
           without hitting Google; submitting a valid Base32 secret succeeds, triggers on_totp_secret_captured,
           and is reused automatically in Phase 2 OAuth & Phase 3 verify-probe without re-prompting.
        2. Phase 3 verify-probe reaches face_ready, emits milestone evidence, and completes cleanly.
        """
        email = "strict2fa@gmail.com"
        valid_secret = "JBSWY3DPEHPK3PXP"
        captured_secrets: list[str] = []
        captured_evidence: list[tuple[str, str, str]] = []
        probe_outcomes: list[tuple[str, str, str]] = []

        class _FakeProbeOAuthSession:
            def __init__(self) -> None:
                self.auth_url = "https://accounts.google.com/o/oauth2/v2/auth?prompt=consent"
                self.callback_url_pattern = "http://127.0.0.1:19991/oauth-callback*"
                self.recorded_url = ""

            def record_callback_url(self, url: str) -> bool:
                if "127.0.0.1:19991/oauth-callback" in str(url or ""):
                    self.recorded_url = str(url)
                    return True
                return False

            def is_done(self) -> bool:
                return bool(self.recorded_url)

            def resolve_next_probe_url(self) -> str:
                return "https://accounts.google.com/v3/signin/continue?probe=1"

            def inspect_verify_probe_page(self, pg):
                if "/uplevelingstep/selection" in str(pg.url or ""):
                    return "face_ready", "Take a selfie | Scan QR"
                return "continue", ""

            def record_verify_probe_outcome(self, st: str, detail: str, shot: str) -> None:
                probe_outcomes.append((st, detail, shot))

        ctx = _FakeContext()
        ctrl = LoginInteractionController(email, heartbeat_timeout_sec=30.0)
        oauth_sess = _FakeProbeOAuthSession()
        totp_clicks = {"n": 0}
        prompt_pushes = {"step": 0}

        def handler(p: _FakePage, event: str, target):
            if event == "goto":
                if "ServiceLogin" in str(target):
                    p.url = "https://accounts.google.com/v3/signin/challenge/totp?TL=LOGIN"
                    p.body_text = "2-Step Verification"
                    p.visible_selectors = {"input#totpPin", "#totpNext button"}
                elif "/o/oauth2/v2/auth" in str(target):
                    p.url = "http://127.0.0.1:19991/oauth-callback?state=ok&code=C_STRICT"
                    p.visible_selectors = set()
                elif "continue?probe=1" in str(target):
                    p.url = "https://accounts.google.com/v3/signin/challenge/totp?TL=PROBE"
                    p.body_text = "2-Step Verification"
                    p.visible_selectors = {"input#totpPin", "#totpNext button"}
            elif event == "click" and target == "#totpNext button":
                totp_clicks["n"] += 1
                if "TL=LOGIN" in p.url:
                    ctx.cookie_list = [
                        {"name": "SID", "value": "sid"},
                        {"name": "SAPISID", "value": "sapisid"},
                        {"name": "__Secure-1PSID", "value": "1psid"},
                    ]
                    p.url = "https://myaccount.google.com/personal-info"
                    p.body_text = f"Personal info {email}"
                    p.visible_selectors = set()
                elif "TL=PROBE" in p.url:
                    p.url = "https://accounts.google.com/uplevelingstep/selection"
                    p.body_text = "Take a selfie\nScan QR code"
                    p.visible_selectors = set()

        def on_ctrl_event(_kind: str) -> None:
            snap = ctrl.snapshot()
            if snap.get("state") == "need_totp":
                if prompt_pushes["step"] == 0:
                    prompt_pushes["step"] = 1
                    ctrl.push_input("need_totp", "totp_code", "123456")
                elif prompt_pushes["step"] == 1 and "不能填 6 位" in str(snap.get("message") or ""):
                    prompt_pushes["step"] = 2
                    ctrl.push_input("need_totp", "totp_code", valid_secret)

        ctrl.add_listener(on_ctrl_event)
        page = _FakePage(ctx, step_handler=handler)
        page.route = lambda *_a, **_kw: None

        @contextmanager
        def fake_open(*_a, **_kw):
            yield ctx, page

        def fast_wait(pg, c, em, from_kind, **kwargs):
            k, pl = _classify_page(pg, c, em)
            return k, pl, ""

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(_login_mod, "_open_safe_chrome", fake_open), \
             patch.object(_login_mod, "_wait_state_change", fast_wait), \
             patch.object(_login_mod, "_capture_screenshot_bytes", return_value=b""), \
             patch.object(_login_mod, "_save_screenshot", side_effect=lambda _p, _e, tag, **_k: f"{tag}.png"), \
             patch.object(_login_mod, "_human_pause", lambda *a, **k: None):
            res = login_google_account(
                email,
                "pw123",
                "",
                profile_base_dir=tmp,
                proxy="",
                controller=ctrl,
                require_full_totp_secret=True,
                on_totp_secret_captured=lambda sec: captured_secrets.append(sec),
                on_evidence_screenshot=lambda st, lb, sp: captured_evidence.append((st, lb, sp)),
                post_login_oauth=oauth_sess,
            )

        self.assertTrue(res.success)
        self.assertEqual(prompt_pushes["step"], 2)
        # Click #1 = login TOTP (after rejecting 123456 without clicking), Click #2 = auto-reused secret in Phase 3 probe!
        self.assertEqual(totp_clicks["n"], 2)
        self.assertEqual(captured_secrets, [valid_secret])
        self.assertEqual(len(probe_outcomes), 1)
        self.assertEqual(probe_outcomes[0][0], "face_ready")
        self.assertTrue(any(st == "ag_face_ready" for st, _lb, _sp in captured_evidence))

    def test_frontend_wait_auto_sms_captures_proof_before_oauth_and_bg_detach_skips_oauth(self):
        """Regression test for Severe Bug #1 + frontend-wait unified auto-SMS (both QR & free phone_input):
        1. Customer stays online on free phone_input -> auto-SMS succeeds -> captures myaccount email proof BEFORE
           navigating to OAuth -> seamlessly completes OAuth!
        2. Customer disconnects / legacy bg handoff on QR -> auto-SMS succeeds -> captures email proof and
           NEVER enters OAuth!
        """
        # Case A: Frontend-wait on free phone_input -> proof BEFORE OAuth -> OAuth completes
        email_a = "frontwait@gmail.com"
        events_a: list[str] = []
        ev_shots_a: list[tuple[str, str, str]] = []
        sms_reports_a: list[dict] = []
        ctx_a = _FakeContext()
        ctrl_a = LoginInteractionController(email_a, heartbeat_timeout_sec=30.0)

        class _FakeOAuthA:
            auth_url = "https://accounts.google.com/o/oauth2/v2/auth?prompt=consent"
            callback_url_pattern = "http://127.0.0.1:19992/oauth-callback*"
            done = False

            def record_callback_url(self, url: str) -> bool:
                if "127.0.0.1:19992/oauth-callback" in str(url or ""):
                    self.done = True
                    return True
                return False

            def is_done(self) -> bool:
                return self.done

        oauth_a = _FakeOAuthA()

        def handler_a(p: _FakePage, event: str, target):
            if event == "goto":
                if "ServiceLogin" in str(target):
                    p.url = "https://accounts.google.com/v3/signin/challenge/iap"
                    p.body_text = "Enter a phone number to get a text message"
                    p.visible_selectors = {"input#phoneNumberId"}
                elif "/o/oauth2/v2/auth" in str(target):
                    events_a.append("oauth_goto")
                    p.url = "http://127.0.0.1:19992/oauth-callback?state=ok&code=C_FRONT"
                    p.visible_selectors = set()

        page_a = _FakePage(ctx_a, step_handler=handler_a)
        page_a.route = lambda *_a, **_kw: None

        @contextmanager
        def fake_open_a(*_a, **_kw):
            yield ctx_a, page_a

        def fake_auto_sms_a(pg, ctx, em, provider, **kw):
            self.assertTrue(kw.get("from_phone_input"))
            ctx.cookie_list = [
                {"name": "SID", "value": "sid"},
                {"name": "SAPISID", "value": "sapisid"},
                {"name": "__Secure-1PSID", "value": "1psid"},
            ]
            pg.url = "https://myaccount.google.com/personal-info"
            pg.body_text = f"Personal info {em}"
            pg.visible_selectors = set()
            return "progressed", {"attempts_used": 1, "max_attempts": 5, "redeem_code_mask": "HS-1", "phone_tail": "尾号1111", "detail": "ok"}

        def fake_proof_a(pg, em, **_kw):
            events_a.append(f"proof_on:{pg.url}")
            return "proof_a.png", True

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(_login_mod, "_open_safe_chrome", fake_open_a), \
             patch.object(_login_mod, "_try_qr_to_sms_fallback", fake_auto_sms_a), \
             patch.object(_login_mod, "_capture_email_proof_screenshot", fake_proof_a), \
             patch.object(_login_mod, "_save_screenshot", side_effect=lambda _p, _e, tag, **_k: f"{tag}.png"), \
             patch.object(_login_mod, "_human_pause", lambda *a, **k: None):
            res_a = login_google_account(
                email_a,
                "pw",
                profile_base_dir=tmp,
                proxy="",
                controller=ctrl_a,
                qr_sms_fallback_provider=object(),
                wait_frontend_during_qr_sms=True,
                on_evidence_screenshot=lambda st, lb, sp: ev_shots_a.append((st, lb, sp)),
                on_qr_sms_complete=lambda out: sms_reports_a.append(out),
                post_login_oauth=oauth_a,
            )

        self.assertTrue(res_a.success)
        self.assertTrue(oauth_a.is_done())
        self.assertEqual(events_a, ["proof_on:https://myaccount.google.com/personal-info", "oauth_goto"])
        self.assertEqual(len(sms_reports_a), 1)
        self.assertTrue(sms_reports_a[0]["ok"])
        self.assertTrue(any(st == "login_phone_verify" for st, _lb, _sp in ev_shots_a))
        self.assertTrue(any(st == "login_sms_verified" for st, _lb, _sp in ev_shots_a))

        # Case B: Detached to background (Severe Bug #1 fix) -> MUST NOT enter OAuth after auto-SMS succeeds!
        email_b = "bgdetach@gmail.com"
        oauth_b_entered = {"n": 0}
        ctx_b = _FakeContext()

        class _NeverEnterOAuth:
            auth_url = "https://accounts.google.com/o/oauth2/v2/auth?prompt=consent"
            callback_url_pattern = "http://127.0.0.1:19993/oauth-callback*"

            def record_callback_url(self, _u: str) -> bool:
                return False

            def is_done(self) -> bool:
                return False

        def handler_b(p: _FakePage, event: str, target):
            if event == "goto":
                if "ServiceLogin" in str(target):
                    p.url = "https://accounts.google.com/v3/signin/challenge/iap/qrcode"
                    p.body_text = "Scan QR g.co/verify/BgCase"
                    p.visible_selectors = set()
                elif "/o/oauth2/v2/auth" in str(target):
                    oauth_b_entered["n"] += 1

        page_b = _FakePage(ctx_b, step_handler=handler_b)
        page_b.route = lambda *_a, **_kw: None

        @contextmanager
        def fake_open_b(*_a, **_kw):
            yield ctx_b, page_b

        def fake_auto_sms_b(pg, ctx, em, provider, **kw):
            ctx.cookie_list = [
                {"name": "SID", "value": "sid"},
                {"name": "SAPISID", "value": "sapisid"},
                {"name": "__Secure-1PSID", "value": "1psid"},
            ]
            pg.url = "https://myaccount.google.com/personal-info"
            pg.body_text = f"Personal info {em}"
            pg.visible_selectors = set()
            return "progressed", {"attempts_used": 1, "max_attempts": 5, "redeem_code_mask": "HS-2", "phone_tail": "尾号2222", "detail": "ok"}

        sms_reports_b: list[dict] = []
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(_login_mod, "_open_safe_chrome", fake_open_b), \
             patch.object(_login_mod, "_try_qr_to_sms_fallback", fake_auto_sms_b), \
             patch.object(_login_mod, "_capture_email_proof_screenshot", return_value=("proof_b.png", True)), \
             patch.object(_login_mod, "_save_screenshot", side_effect=lambda _p, _e, tag, **_k: f"{tag}.png"), \
             patch.object(_login_mod, "_human_pause", lambda *a, **k: None):
            res_b = login_google_account(
                email_b,
                "pw",
                profile_base_dir=tmp,
                proxy="",
                qr_sms_fallback_provider=object(),
                wait_frontend_during_qr_sms=False,
                on_qr_sms_complete=lambda out: sms_reports_b.append(out),
                post_login_oauth=_NeverEnterOAuth(),
            )

        self.assertTrue(res_b.success)
        self.assertEqual(oauth_b_entered["n"], 0)
        self.assertEqual(len(sms_reports_b), 1)
        self.assertTrue(sms_reports_b[0]["ok"])

    def test_verify_probe_forbids_phone_input_survives_cancel_and_settles_totp_to_success_url(self):
        """Regression tests for P0 #2 & P0 #3:
        1. In Phase 3 verify-probe, hitting phone_input NEVER opens need_phone; it stops cleanly as probe_blocked
           with res.success=True so Login+RT are preserved.
        2. In Phase 3 verify-probe, client cancel() preserves res.success=True (probe_blocked) instead of failing!
        3. In Phase 3 verify-probe, live TOTP jumping straight to auth_success_gemini (unrecognized by _classify_page)
           exits immediately via done_check, saves the customer's Base32 2FA secret, and records already_verified!
        """
        valid_secret = "JBSWY3DPEHPK3PXP"

        # Case 1: verify-probe hits phone_input -> NEVER asks user for phone, stops cleanly with success=True
        email1 = "probephone@gmail.com"
        probe_res1: list[tuple[str, str, str]] = []
        ctx1 = _FakeContext()
        ctx1.cookie_list = [{"name": "SID", "value": "s"}, {"name": "SAPISID", "value": "p"}, {"name": "__Secure-1PSID", "value": "1"}]
        ctrl1 = LoginInteractionController(email1, heartbeat_timeout_sec=30.0)
        saw_need_phone = {"v": False}
        ctrl1.add_listener(lambda _k: saw_need_phone.__setitem__("v", saw_need_phone["v"] or ctrl1.snapshot().get("state") == "need_phone"))

        class _OAuthProbe1:
            auth_url = "https://accounts.google.com/o/oauth2/v2/auth?prompt=consent"
            callback_url_pattern = "http://127.0.0.1:19994/oauth-callback*"
            done = False

            def record_callback_url(self, u: str) -> bool:
                if "127.0.0.1:19994/oauth-callback" in str(u or ""):
                    self.done = True
                    return True
                return False

            def is_done(self) -> bool:
                return self.done

            def resolve_next_probe_url(self, **_kw) -> str:
                return "https://accounts.google.com/v3/signin/continue?probe_phone=1"

            def inspect_verify_probe_page(self, _pg):
                return "continue", ""

            def record_verify_probe_outcome(self, st: str, dtl: str, shot: str) -> None:
                probe_res1.append((st, dtl, shot))

        def handler1(p: _FakePage, event: str, target):
            if event == "goto":
                if "myaccount" in str(target):
                    p.url = str(target)
                    p.body_text = f"Personal info {email1}"
                elif "/o/oauth2" in str(target):
                    p.url = "http://127.0.0.1:19994/oauth-callback?code=c1"
                elif "probe_phone=1" in str(target):
                    p.url = "https://accounts.google.com/v3/signin/challenge/iap"
                    p.body_text = "Enter a phone number"
                    p.visible_selectors = {"input#phoneNumberId"}

        p1 = _FakePage(ctx1, step_handler=handler1)
        p1.route = lambda *_a, **_kw: None

        @contextmanager
        def open1(*_a, **_kw):
            yield ctx1, p1

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(_login_mod, "_open_safe_chrome", open1), \
             patch.object(_login_mod, "_save_screenshot", return_value="probe_phone.png"), \
             patch.object(_login_mod, "_human_pause", lambda *a, **k: None):
            r1 = login_google_account(
                email1, "pw", profile_base_dir=tmp, proxy="", controller=ctrl1, post_login_oauth=_OAuthProbe1()
            )
        self.assertTrue(r1.success)
        self.assertFalse(saw_need_phone["v"])
        self.assertEqual(probe_res1[0][0], "probe_blocked")

        # Case 2: verify-probe TOTP jumps straight to auth_success_gemini -> done_check settles immediately & saves 2FA!
        email2 = "probetotp@gmail.com"
        probe_res2: list[tuple[str, str, str]] = []
        saved_sec2: list[str] = []
        ctx2 = _FakeContext()
        ctx2.cookie_list = list(ctx1.cookie_list)
        ctrl2 = LoginInteractionController(email2, heartbeat_timeout_sec=30.0)
        pushed2 = {"v": False}

        def on_ev2(_k):
            if not pushed2["v"] and ctrl2.snapshot().get("state") == "need_totp":
                pushed2["v"] = True
                ctrl2.push_input("need_totp", "totp_code", valid_secret)

        ctrl2.add_listener(on_ev2)

        class _OAuthProbe2:
            auth_url = "https://accounts.google.com/o/oauth2/v2/auth?prompt=consent"
            callback_url_pattern = "http://127.0.0.1:19995/oauth-callback*"
            done = False

            def record_callback_url(self, u: str) -> bool:
                if "127.0.0.1:19995/oauth-callback" in str(u or ""):
                    self.done = True
                    return True
                return False

            def is_done(self) -> bool:
                return self.done

            def resolve_next_probe_url(self, **_kw) -> str:
                return "https://accounts.google.com/v3/signin/continue?probe_totp=1"

            def inspect_verify_probe_page(self, pg):
                if "auth_success_gemini" in str(pg.url or ""):
                    return "already_verified", "direct success"
                return "continue", ""

            def record_verify_probe_outcome(self, st: str, dtl: str, shot: str) -> None:
                probe_res2.append((st, dtl, shot))

        def handler2(p: _FakePage, event: str, target):
            if event == "goto":
                if "myaccount" in str(target):
                    p.url = str(target)
                    p.body_text = f"Personal info {email2}"
                elif "/o/oauth2" in str(target):
                    p.url = "http://127.0.0.1:19995/oauth-callback?code=c2"
                elif "probe_totp=1" in str(target):
                    p.url = "https://accounts.google.com/v3/signin/challenge/totp"
                    p.body_text = "2-Step Verification"
                    p.visible_selectors = {"input#totpPin", "#totpNext button"}
            elif event == "click" and target == "#totpNext button":
                # auth_success_gemini is NOT recognized by _classify_page (returns "loading"),
                # so ONLY done_check can settle _interact_totp_input immediately & save the 2FA secret!
                p.url = "https://developers.google.com/gemini-code-assist/auth_success_gemini"
                p.body_text = "Identity verification successful"
                p.visible_selectors = set()

        p2 = _FakePage(ctx2, step_handler=handler2)
        p2.route = lambda *_a, **_kw: None

        @contextmanager
        def open2(*_a, **_kw):
            yield ctx2, p2

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(_login_mod, "_open_safe_chrome", open2), \
             patch.object(_login_mod, "_capture_screenshot_bytes", return_value=b""), \
             patch.object(_login_mod, "_save_screenshot", return_value="probe_ok.png"), \
             patch.object(_login_mod, "_human_pause", lambda *a, **k: None):
            r2 = login_google_account(
                email2,
                "pw",
                profile_base_dir=tmp,
                proxy="",
                controller=ctrl2,
                require_full_totp_secret=True,
                on_totp_secret_captured=lambda s: saved_sec2.append(s),
                post_login_oauth=_OAuthProbe2(),
            )
        self.assertTrue(r2.success)
        self.assertEqual(saved_sec2, [valid_secret])
        self.assertEqual(probe_res2[0][0], "already_verified")

        # Case 3: client cancels during verify-probe -> STILL returns success=True (probe_blocked) preserving Login+RT!
        email3 = "probecancel@gmail.com"
        probe_res3: list[tuple[str, str, str]] = []
        ctx3 = _FakeContext()
        ctx3.cookie_list = list(ctx1.cookie_list)
        ctrl3 = LoginInteractionController(email3, heartbeat_timeout_sec=30.0)

        class _OAuthProbe3(_OAuthProbe1):
            callback_url_pattern = "http://127.0.0.1:19996/oauth-callback*"

            def record_callback_url(self, u: str) -> bool:
                if "127.0.0.1:19996/oauth-callback" in str(u or ""):
                    self.done = True
                    return True
                return False

            def record_verify_probe_outcome(self, st: str, dtl: str, shot: str) -> None:
                probe_res3.append((st, dtl, shot))

        def handler3(p: _FakePage, event: str, target):
            if event == "goto":
                if "myaccount" in str(target):
                    p.url = str(target)
                    p.body_text = f"Personal info {email3}"
                elif "/o/oauth2" in str(target):
                    p.url = "http://127.0.0.1:19996/oauth-callback?code=c3"
                elif "probe_phone=1" in str(target):
                    p.url = "https://accounts.google.com/v3/signin/continue?loading=1"
                    p.body_text = "Loading..."
                    ctrl3.cancel()

        p3 = _FakePage(ctx3, step_handler=handler3)
        p3.route = lambda *_a, **_kw: None

        @contextmanager
        def open3(*_a, **_kw):
            yield ctx3, p3

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(_login_mod, "_open_safe_chrome", open3), \
             patch.object(_login_mod, "_save_screenshot", return_value="probe_cancel.png"), \
             patch.object(_login_mod, "_human_pause", lambda *a, **k: None):
            r3 = login_google_account(
                email3, "pw", profile_base_dir=tmp, proxy="", controller=ctrl3, post_login_oauth=_OAuthProbe3()
            )
        self.assertTrue(r3.success)
        self.assertEqual(probe_res3[0][0], "probe_blocked")

    def test_oauth_cancel_after_auto_sms_does_not_retrigger_bg_handoff_and_probe_device_prompt_uses_done_check(self):
        """Regression tests for round-2 review catches:
        1. After login auto-SMS succeeds & enters OAuth phase, cancelling in OAuth MUST return cancelled cleanly
           and MUST NOT call on_qr_handoff or hang in background!
        2. In Phase 3 verify-probe, device_prompt jumping straight to auth_success_gemini exits immediately via done_check!
        """
        # Case 1: Auto-SMS succeeds -> enters OAuth -> client cancels -> clean cancelled, ZERO on_qr_handoff!
        email1 = "sms_then_oauth_cancel@gmail.com"
        handoff_calls = {"n": 0}
        ctx1 = _FakeContext()
        ctrl1 = LoginInteractionController(email1, heartbeat_timeout_sec=30.0)

        class _OAuthCancel:
            auth_url = "https://accounts.google.com/o/oauth2/v2/auth?prompt=consent"
            callback_url_pattern = "http://127.0.0.1:19997/oauth-callback*"

            def record_callback_url(self, _u: str) -> bool:
                return False

            def is_done(self) -> bool:
                return False

        def handler1(p: _FakePage, event: str, target):
            if event == "goto":
                if "ServiceLogin" in str(target):
                    p.url = "https://accounts.google.com/v3/signin/challenge/iap"
                    p.body_text = "Enter a phone number"
                    p.visible_selectors = {"input#phoneNumberId"}
                elif "/o/oauth2" in str(target):
                    p.url = "https://accounts.google.com/signin/oauth/consent"
                    p.body_text = "Antigravity wants access"
                    p.visible_selectors = {'button:has-text("Continue")'}
                    ctrl1.cancel()

        p1 = _FakePage(ctx1, step_handler=handler1)
        p1.route = lambda *_a, **_kw: None

        @contextmanager
        def open1(*_a, **_kw):
            yield ctx1, p1

        def fake_sms1(pg, ctx, em, _prov, **_kw):
            ctx.cookie_list = [{"name": "SID", "value": "s"}, {"name": "SAPISID", "value": "p"}, {"name": "__Secure-1PSID", "value": "1"}]
            pg.url = "https://myaccount.google.com/personal-info"
            pg.body_text = f"Personal info {em}"
            pg.visible_selectors = set()
            return "progressed", {"attempts_used": 1, "max_attempts": 5, "redeem_code_mask": "HS-1", "phone_tail": "尾号1111", "detail": "ok"}

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(_login_mod, "_open_safe_chrome", open1), \
             patch.object(_login_mod, "_try_qr_to_sms_fallback", fake_sms1), \
             patch.object(_login_mod, "_capture_email_proof_screenshot", return_value=("p1.png", True)), \
             patch.object(_login_mod, "_save_screenshot", return_value="cancel.png"), \
             patch.object(_login_mod, "_human_pause", lambda *a, **k: None):
            r1 = login_google_account(
                email1,
                "pw",
                profile_base_dir=tmp,
                proxy="",
                controller=ctrl1,
                qr_sms_fallback_provider=object(),
                wait_frontend_during_qr_sms=True,
                on_qr_handoff=lambda *_a: handoff_calls.__setitem__("n", handoff_calls["n"] + 1),
                on_qr_sms_complete=lambda _out: None,
                post_login_oauth=_OAuthCancel(),
            )
        self.assertFalse(r1.success)
        self.assertEqual(r1.error_tag, "cancelled")
        self.assertEqual(handoff_calls["n"], 0)

        # Case 2: Phase 3 verify-probe device_prompt jumps to auth_success_gemini -> exits immediately via done_check!
        email2 = "probedp@gmail.com"
        probe_res2: list[tuple[str, str, str]] = []
        ctx2 = _FakeContext()
        ctx2.cookie_list = [{"name": "SID", "value": "s"}, {"name": "SAPISID", "value": "p"}, {"name": "__Secure-1PSID", "value": "1"}]
        ctrl2 = LoginInteractionController(email2, heartbeat_timeout_sec=30.0)

        class _OAuthDp:
            auth_url = "https://accounts.google.com/o/oauth2/v2/auth?prompt=consent"
            callback_url_pattern = "http://127.0.0.1:19998/oauth-callback*"
            done = False

            def record_callback_url(self, u: str) -> bool:
                if "127.0.0.1:19998/oauth-callback" in str(u or ""):
                    self.done = True
                    return True
                return False

            def is_done(self) -> bool:
                return self.done

            def resolve_next_probe_url(self, **_kw) -> str:
                return "https://accounts.google.com/v3/signin/continue?dp=1"

            def inspect_verify_probe_page(self, pg):
                if "auth_success_gemini" in str(pg.url or ""):
                    return "already_verified", "dp direct success"
                return "continue", ""

            def record_verify_probe_outcome(self, st: str, dtl: str, shot: str) -> None:
                probe_res2.append((st, dtl, shot))

        def handler2(p: _FakePage, event: str, target):
            if event == "goto":
                if "myaccount" in str(target):
                    p.url = str(target)
                    p.body_text = f"Personal info {email2}"
                elif "/o/oauth2" in str(target):
                    p.url = "http://127.0.0.1:19998/oauth-callback?code=c2"
                elif "dp=1" in str(target):
                    p.url = "https://accounts.google.com/v3/signin/challenge/dp"
                    p.body_text = "Check your Pixel phone and tap Yes on the prompt"

        p2 = _FakePage(ctx2, step_handler=handler2)
        p2.route = lambda *_a, **_kw: None

        def on_dp_event(_k):
            if ctrl2.snapshot().get("state") == "need_device_prompt":
                p2.url = "https://developers.google.com/gemini-code-assist/auth_success_gemini"
                p2.body_text = "Identity verification successful"

        ctrl2.add_listener(on_dp_event)

        @contextmanager
        def open2(*_a, **_kw):
            yield ctx2, p2

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(_login_mod, "_open_safe_chrome", open2), \
             patch.object(_login_mod, "_capture_screenshot_bytes", return_value=b""), \
             patch.object(_login_mod, "_save_screenshot", return_value="dp_ok.png"), \
             patch.object(_login_mod, "_human_pause", lambda *a, **k: None):
            r2 = login_google_account(
                email2, "pw", profile_base_dir=tmp, proxy="", controller=ctrl2, post_login_oauth=_OAuthDp()
            )
        self.assertTrue(r2.success)
        self.assertEqual(probe_res2[0][0], "already_verified")

    def test_normal_and_reused_login_emit_evidence_screenshot_only_when_callback_given(self):
        # Case 1: Reused logged-in directory + API-only OAuth (no probe URL) -> emits login_reused screenshot & returns it
        email1 = "yao_reused@gmail.com"
        ctx1 = _FakeContext()
        ctx1.cookie_list = [{"name": "SID", "value": "s"}, {"name": "SAPISID", "value": "p"}, {"name": "__Secure-1PSID", "value": "1"}]
        ev1: list[tuple[str, str, str]] = []

        class _OAuthApiOnly:
            auth_url = "https://accounts.google.com/o/oauth2/v2/auth?prompt=consent"
            callback_url_pattern = "http://127.0.0.1:19997/oauth-callback*"
            done = False

            def record_callback_url(self, u: str) -> bool:
                if "127.0.0.1:19997/oauth-callback" in str(u or ""):
                    self.done = True
                    return True
                return False

            def is_done(self) -> bool:
                return self.done

            def resolve_next_probe_url(self, **_kw) -> str:
                return ""

        def handler1(p: _FakePage, event: str, target):
            if event == "goto":
                if "myaccount" in str(target):
                    p.url = str(target)
                    p.body_text = f"Personal info {email1}"
                elif "/o/oauth2" in str(target):
                    p.url = "http://127.0.0.1:19997/oauth-callback?code=c_api"

        p1 = _FakePage(ctx1, step_handler=handler1)
        p1.route = lambda *_a, **_kw: None

        @contextmanager
        def open1(*_a, **_kw):
            yield ctx1, p1

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(_login_mod, "_open_safe_chrome", open1), \
             patch.object(_login_mod, "_save_screenshot", side_effect=lambda _pg, _em, tag, **_k: f"{tag}.png"), \
             patch.object(_login_mod, "_human_pause", lambda *a, **k: None):
            r1 = login_google_account(
                email1,
                "pw",
                profile_base_dir=tmp,
                proxy="",
                post_login_oauth=_OAuthApiOnly(),
                on_evidence_screenshot=lambda st, lb, sp: ev1.append((st, lb, sp)),
            )
            # Without on_evidence_screenshot callback -> zero login screenshot overhead
            save_calls = []
            with patch.object(_login_mod, "_save_screenshot", side_effect=lambda *a, **k: save_calls.append(a) or "x.png"):
                r1_no_cb = login_google_account(
                    email1,
                    "pw",
                    profile_base_dir=tmp,
                    proxy="",
                    post_login_oauth=_OAuthApiOnly(),
                )

        self.assertTrue(r1.success)
        self.assertEqual(ev1, [("login_reused", "复用已有登录态(未接码)", "login_reused.png")])
        self.assertEqual(r1.screenshot_path, "login_reused.png")
        self.assertTrue(r1_no_cb.success)
        self.assertEqual(save_calls, [])

        # Case 2: Fresh normal login (not reused) -> emits login_self_ok
        email2 = "fresh_self@gmail.com"
        ctx2 = _FakeContext()
        ev2: list[tuple[str, str, str]] = []

        def handler2(p: _FakePage, event: str, target):
            if event == "goto":
                if "ServiceLogin" in str(target):
                    ctx2.cookie_list = [{"name": "SID", "value": "s"}, {"name": "SAPISID", "value": "p"}, {"name": "__Secure-1PSID", "value": "1"}]
                    p.url = GOOGLE_VERIFY_URL
                    p.body_text = f"Personal info {email2}"

        p2 = _FakePage(ctx2, step_handler=handler2)

        @contextmanager
        def open2(*_a, **_kw):
            yield ctx2, p2

        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(_login_mod, "_open_safe_chrome", open2), \
             patch.object(_login_mod, "_save_screenshot", side_effect=lambda _pg, _em, tag, **_k: f"{tag}.png"), \
             patch.object(_login_mod, "_human_pause", lambda *a, **k: None):
            r2 = login_google_account(
                email2,
                "pw",
                profile_base_dir=tmp,
                proxy="",
                on_evidence_screenshot=lambda st, lb, sp: ev2.append((st, lb, sp)),
            )

        self.assertTrue(r2.success)
        self.assertEqual(ev2, [("login_self_ok", "客户自行登录成功(未接码)", "login_self_ok.png")])
        self.assertEqual(r2.screenshot_path, "login_self_ok.png")


if __name__ == "__main__":
    unittest.main()
