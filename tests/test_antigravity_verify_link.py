# -*- coding: utf-8 -*-
"""tools/antigravity_verify_link.py 单元测试（10 字段精简契约、登录态/2FA 区分、二维码解码与异常截图）。"""
from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from tools import antigravity_verify_link as mod


EXPECTED_KEYS = {
    "ok",
    "status",
    "logged_in",
    "email",
    "short_url",
    "qr_url",
    "validation_url",
    "qr_image",
    "screenshot",
    "refresh_token",
    "message",
}


def test_profile_not_found_returns_10_field_schema(tmp_path: Path) -> None:
    res = mod.get_antigravity_verify_link(tmp_path / "missing_dir")
    assert set(res.keys()) == EXPECTED_KEYS
    assert res["ok"] is False
    assert res["status"] == "error"
    assert res["logged_in"] is None
    assert res["short_url"] == ""
    assert res["screenshot"] == ""
    assert "不存在" in res["message"]


def test_is_verified_success_url_ignores_continue_query() -> None:
    entry = (
        "https://accounts.google.com/v3/signin/continue?plt=abc"
        "&continue=https://developers.google.com/gemini-code-assist/auth/auth_success_gemini"
    )
    landed = "https://developers.google.com/gemini-code-assist/auth/auth_success_gemini"
    assert mod._is_verified_success_url(entry) is False
    assert mod._is_verified_success_url(landed) is True


def test_classify_auth_gate_distinguishes_identifier_totp_pwd() -> None:
    assert mod._classify_auth_gate_url("https://accounts.google.com/v3/signin/identifier?a=1")[0] == "identifier"
    assert mod._classify_auth_gate_url("https://accounts.google.com/v3/signin/challenge/totp?TL=1")[0] == "totp"
    assert mod._classify_auth_gate_url("https://accounts.google.com/v3/signin/challenge/pwd?TL=1")[0] == "pwd"
    assert mod._classify_auth_gate_url("https://accounts.google.com/v3/signin/challenge/dp?TL=1")[0] == "dp"
    assert mod._classify_auth_gate_url("https://accounts.google.com/signin/oauth/v3/firstparty/nativeapp") is None
    # Query parameters (e.g. continue=...) must NOT trigger false auth-gate matches.
    assert (
        mod._classify_auth_gate_url(
            "https://accounts.google.com/signin/continue?continue=https://accounts.google.com/v3/signin/challenge/totp"
        )
        is None
    )
    assert (
        mod._classify_auth_gate_url(
            "https://accounts.google.com/signin/continue?continue=https://accounts.google.com/uplevelingstep/selection"
        )
        is None
    )


def test_parse_cloudcode_error_extracts_validation_url() -> None:
    payload = {
        "error": {
            "code": 403,
            "message": "Verify your account to continue.",
            "details": [
                {
                    "reason": "VALIDATION_REQUIRED",
                    "metadata": {
                        "validation_url": "https://accounts.google.com/v3/signin/continue?plt=TEST123&authuser"
                    },
                }
            ],
        }
    }
    parsed = mod._parse_cloudcode_error(json.dumps(payload))
    assert parsed["is_validation_required"] is True
    assert parsed["validation_url"] == "https://accounts.google.com/v3/signin/continue?plt=TEST123&authuser"


def test_decode_monochrome_qr_png() -> None:
    qrcode = pytest.importorskip("qrcode")
    target = "https://accounts.google.com/devicephoneverification/begin?flow=browser&plt=SAMPLE"
    buf = io.BytesIO()
    qrcode.make(target).convert("1").save(buf, format="PNG")
    assert mod._decode_qr_png(buf.getvalue()) == target


class _FakeLocator:
    def count(self) -> int:
        return 0

    @property
    def first(self) -> "_FakeLocator":
        return self

    def is_visible(self) -> bool:
        return False


class _FakePage:
    def __init__(self, url: str) -> None:
        self.url = url
        self._closed = False

    def is_closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        self._closed = True

    def route(self, *args: Any, **kwargs: Any) -> None:
        pass

    def goto(self, url: str, **kwargs: Any) -> None:
        pass

    def wait_for_timeout(self, ms: int) -> None:
        pass

    def get_by_text(self, text: str, exact: bool = False) -> _FakeLocator:
        return _FakeLocator()

    def screenshot(self, path: str, **kwargs: Any) -> None:
        Path(path).write_bytes(b"\x89PNG\r\n\x1a\nFAKE_PNG")


class _FakeContext:
    def __init__(self, page: _FakePage) -> None:
        self._page = page

    def new_page(self) -> _FakePage:
        return self._page


def test_oauth_totp_while_logged_in_reports_oauth_2fa_required_with_screenshot(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_page = _FakePage("https://accounts.google.com/v3/signin/challenge/totp?TL=ABC&authuser=0")
    fake_ctx = _FakeContext(fake_page)
    monkeypatch.setattr(mod, "_load_oauth_client_credentials", lambda: ("test-client-id", "test-client-secret"))
    monkeypatch.setattr(mod, "_probe_google_logged_in", lambda ctx: True)

    res = mod.get_antigravity_verify_link_from_context(
        fake_ctx,
        email="demo@gmail.com",
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert set(res.keys()) == EXPECTED_KEYS
    assert res["ok"] is False
    assert res["status"] == "oauth_2fa_required"
    assert res["logged_in"] is True
    assert res["screenshot"] and Path(res["screenshot"]).is_file()
    assert "在线" in res["message"] and "2FA" in res["message"]


def test_oauth_identifier_when_logged_out_reports_not_logged_in_with_screenshot(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_page = _FakePage("https://accounts.google.com/v3/signin/identifier?flowName=GeneralOAuthFlow")
    fake_ctx = _FakeContext(fake_page)
    monkeypatch.setattr(mod, "_load_oauth_client_credentials", lambda: ("test-client-id", "test-client-secret"))
    monkeypatch.setattr(mod, "_probe_google_logged_in", lambda ctx: False)

    res = mod.get_antigravity_verify_link_from_context(
        fake_ctx,
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert set(res.keys()) == EXPECTED_KEYS
    assert res["ok"] is False
    assert res["status"] == "not_logged_in"
    assert res["logged_in"] is False
    assert res["screenshot"] and Path(res["screenshot"]).is_file()


def test_healthy_account_reports_no_verification_needed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_ctx = _FakeContext(_FakePage("about:blank"))
    monkeypatch.setattr(mod, "_obtain_oauth_code", lambda *a, **kw: ("code", "http://127.0.0.1:9/oauth-callback"))
    monkeypatch.setattr(mod, "_exchange_code", lambda *a, **kw: {"access_token": "tok"})
    monkeypatch.setattr(mod, "_check_cloudcode_status", lambda *a, **kw: ("ok", "", ""))

    res = mod.get_antigravity_verify_link_from_context(
        fake_ctx,
        email="ok@gmail.com",
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert set(res.keys()) == EXPECTED_KEYS
    assert res["ok"] is True
    assert res["status"] == "no_verification_needed"
    assert res["logged_in"] is True
    assert res["screenshot"] == ""


def test_fetch_qr_link_false_reports_validation_required(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_ctx = _FakeContext(_FakePage("about:blank"))
    monkeypatch.setattr(mod, "_obtain_oauth_code", lambda *a, **kw: ("code", "http://127.0.0.1:9/oauth-callback"))
    monkeypatch.setattr(mod, "_exchange_code", lambda *a, **kw: {"access_token": "tok"})
    monkeypatch.setattr(
        mod,
        "_check_cloudcode_status",
        lambda *a, **kw: ("validation_required", "https://accounts.google.com/v3/signin/continue?plt=ONLY", ""),
    )

    res = mod.get_antigravity_verify_link_from_context(
        fake_ctx,
        email="only@gmail.com",
        fetch_qr_link=False,
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert set(res.keys()) == EXPECTED_KEYS
    assert res["ok"] is True
    assert res["status"] == "validation_required"
    assert res["logged_in"] is True
    assert res["validation_url"] == "https://accounts.google.com/v3/signin/continue?plt=ONLY"


def test_missing_oauth_credentials_returns_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_ctx = _FakeContext(_FakePage("about:blank"))
    monkeypatch.delenv("ANTIGRAVITY_OAUTH_CLIENT_ID", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_OAUTH_CLIENT_SECRET", raising=False)
    monkeypatch.setattr(mod, "load_config_dict", lambda: {})

    res = mod.get_antigravity_verify_link_from_context(
        fake_ctx,
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert set(res.keys()) == EXPECTED_KEYS
    assert res["ok"] is False
    assert res["status"] == "error"
    assert "OAuth 凭据" in res["message"]


def test_signin_continue_with_uplevelingstep_query_extracts_qr_without_no_qr_option(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Reproduces real live bug: path='/signin/continue' with '?continue=.../uplevelingstep/selection'
    must NOT trigger the /uplevelingstep/selection 4s no_qr_option failure, and should immediately
    capture short_url + QR PNG even before URL replaceState switches to /qrcode."""
    import base64

    qrcode = pytest.importorskip("qrcode")
    buf = io.BytesIO()
    qrcode.make("https://g.co/verify/TestQR99").convert("1").save(buf, format="PNG")
    data_uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    class _SigninContinueQrPage(_FakePage):
        def __init__(self) -> None:
            super().__init__(
                "https://accounts.google.com/signin/continue?TL=ABC"
                "&continue=https://accounts.google.com/uplevelingstep/selection?TL=XYZ"
            )
            self.ticks = 0

        def wait_for_timeout(self, ms: int) -> None:
            self.ticks += 1

        def evaluate(self, script: str) -> Any:
            # Simulate 2 blank loading ticks before the QR DOM renders (still on /signin/continue).
            return data_uri if self.ticks >= 2 else None

        def inner_text(self, selector: str) -> str:
            if self.ticks < 2:
                return ""
            # English QR copy intentionally contains "scan the QR code" (not "Scan QR code").
            return "Use your phone to scan the QR code\nOr visit g.co/verify/TestQR99 on your device."

    fake_ctx = _FakeContext(_SigninContinueQrPage())
    monkeypatch.setattr(mod, "_obtain_oauth_code", lambda *a, **kw: ("code", "http://127.0.0.1:9/oauth-callback"))
    monkeypatch.setattr(mod, "_exchange_code", lambda *a, **kw: {"access_token": "tok"})
    monkeypatch.setattr(
        mod,
        "_check_cloudcode_status",
        lambda *a, **kw: ("validation_required", "https://accounts.google.com/v3/signin/continue?plt=TEST", ""),
    )

    res = mod.get_antigravity_verify_link_from_context(
        fake_ctx,
        email="en_user@gmail.com",
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert res["ok"] is True
    assert res["status"] == "qr_ready"
    assert res["short_url"] == "https://g.co/verify/TestQR99"
    assert res["qr_url"] == "https://g.co/verify/TestQR99"
    assert res["screenshot"] == ""


def test_on_qr_ready_keeps_desktop_page_open_and_verifies_via_cloudcode(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """When on_qr_ready is provided, desktop QR page MUST stay open until callback completes & redirects to auth_success_gemini,
    followed by authoritative Cloud Code post-check."""
    import base64
    import threading

    qrcode = pytest.importorskip("qrcode")
    buf = io.BytesIO()
    qrcode.make("https://g.co/verify/KeepAlive1").convert("1").save(buf, format="PNG")
    data_uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    class _DesktopQrPage(_FakePage):
        def __init__(self) -> None:
            super().__init__("https://accounts.google.com/v3/signin/challenge/iap/qrcode?TL=1")
            self.sms_sent_flag = False
            self.wait_ticks_after_sms = 0

        def evaluate(self, script: str) -> Any:
            return data_uri

        def inner_text(self, selector: str) -> str:
            return "使用您的手机扫描二维码\ng.co/verify/KeepAlive1"

        def wait_for_timeout(self, ms: int) -> None:
            if self.sms_sent_flag:
                self.wait_ticks_after_sms += 1
                if self.wait_ticks_after_sms == 1:
                    self.url = "https://accounts.google.com/uplevelingstep/spinner?TL=1"
                elif self.wait_ticks_after_sms >= 2:
                    self.url = "https://developers.google.com/gemini-code-assist/auth/auth_success_gemini"

    page = _DesktopQrPage()
    fake_ctx = _FakeContext(page)
    main_tid = threading.get_ident()
    cb_observations: list[dict[str, Any]] = []
    cc_calls = [0]

    def fake_cloudcode(*_a: Any, **_kw: Any):
        cc_calls[0] += 1
        if cc_calls[0] == 1:
            return "validation_required", "https://accounts.google.com/v3/signin/continue?plt=KA", ""
        return "ok", "", ""

    monkeypatch.setattr(mod, "_obtain_oauth_code", lambda *a, **kw: ("code", "http://127.0.0.1:9/oauth-callback"))
    monkeypatch.setattr(mod, "_exchange_code", lambda *a, **kw: {"access_token": "tok"})
    monkeypatch.setattr(mod, "_check_cloudcode_status", fake_cloudcode)

    def _cb(qr_info: dict[str, Any]) -> bool:
        cb_observations.append(
            {
                "short_url": qr_info["short_url"],
                "page_open_during_cb": not page.is_closed(),
                "in_worker_thread": threading.get_ident() != main_tid,
            }
        )
        page.sms_sent_flag = True
        return True

    trace: dict[str, Any] = {}
    res = mod.get_antigravity_verify_link_from_context(
        fake_ctx,
        email="ka@gmail.com",
        wait_for_verify_sec=10,
        on_qr_ready=_cb,
        trace_out=trace,
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert set(res.keys()) == EXPECTED_KEYS
    assert len(cb_observations) == 1
    assert cb_observations[0]["short_url"] == "https://g.co/verify/KeepAlive1"
    assert cb_observations[0]["page_open_during_cb"] is True
    assert cb_observations[0]["in_worker_thread"] is True
    assert cc_calls[0] == 2
    assert res["ok"] is True
    assert res["status"] == "already_verified"
    assert page.is_closed() is True
    paths = [item["path"] for item in trace.get("desktop_url_trace", [])]
    assert "/v3/signin/challenge/iap/qrcode" in paths
    assert "/uplevelingstep/spinner" in paths
    assert "/gemini-code-assist/auth/auth_success_gemini" in paths
    assert trace.get("desktop_verified") is True
    assert "desktop_spinner_t_sec" in trace and "desktop_verified_t_sec" in trace
    assert trace.get("post_checks") and trace["post_checks"][0]["api_state"] == "ok"


def test_on_qr_ready_detects_post_sms_disabled_page_and_captures_screenshot(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """If desktop redirects to Google disabled/locked page right after SMS, capture proof screenshot & report forbidden."""
    import base64

    qrcode = pytest.importorskip("qrcode")
    buf = io.BytesIO()
    qrcode.make("https://g.co/verify/Disabled1").convert("1").save(buf, format="PNG")
    data_uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    class _DisabledAfterSmsPage(_FakePage):
        def __init__(self) -> None:
            super().__init__("https://accounts.google.com/v3/signin/challenge/iap/qrcode?TL=2")
            self.sms_sent_flag = False

        def evaluate(self, script: str) -> Any:
            return data_uri

        def inner_text(self, selector: str) -> str:
            if self.sms_sent_flag:
                return "您的 Google 账号访问权限已被锁定\n此账号已于 2026年12月21日停用"
            return "g.co/verify/Disabled1"

        def wait_for_timeout(self, ms: int) -> None:
            if self.sms_sent_flag:
                self.url = "https://accounts.google.com/v3/signin/disabled?TL=2"

    page = _DisabledAfterSmsPage()
    fake_ctx = _FakeContext(page)
    monkeypatch.setattr(mod, "_obtain_oauth_code", lambda *a, **kw: ("code", "http://127.0.0.1:9/oauth-callback"))
    monkeypatch.setattr(mod, "_exchange_code", lambda *a, **kw: {"access_token": "tok"})
    monkeypatch.setattr(
        mod,
        "_check_cloudcode_status",
        lambda *a, **kw: ("validation_required", "https://accounts.google.com/v3/signin/continue?plt=DIS", ""),
    )

    def _cb(_qr_info: dict[str, Any]) -> bool:
        page.sms_sent_flag = True
        return True

    res = mod.get_antigravity_verify_link_from_context(
        fake_ctx,
        email="dis@gmail.com",
        wait_for_verify_sec=10,
        on_qr_ready=_cb,
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert set(res.keys()) == EXPECTED_KEYS
    assert res["ok"] is False
    assert res["status"] == "forbidden"
    assert res["screenshot"] and Path(res["screenshot"]).is_file()
    assert "停用或封禁" in res["message"]


def test_classify_desktop_iap_error_chinese_english_and_unknown() -> None:
    zh_url = "https://accounts.google.com/v3/signin/challenge/iap/error?TL=ABC"
    zh_body = "请尝试换部设备或换个电话号码进行验证\n您在扫描二维码时使用的设备或电话号码用于验证的次数过多"
    assert mod._classify_desktop_iap_error(zh_url, zh_body)[0] == "phone_limit_exceeded"

    en_body = (
        "Try using another device or phone number to verify\n"
        "The device or phone number you used when you scanned the QR code has been used too many times for verification"
    )
    assert mod._classify_desktop_iap_error(zh_url, en_body)[0] == "phone_limit_exceeded"

    other_err = mod._classify_desktop_iap_error(zh_url, "Something went wrong. Please try again later.")
    assert other_err is not None and other_err[0] == "desktop_iap_error"

    assert (
        mod._classify_desktop_iap_error(
            "https://accounts.google.com/v3/signin/challenge/iap/qrcode?TL=ABC",
            "Use your phone to scan the QR code",
        )
        is None
    )


@pytest.mark.parametrize(
    "error_body",
    [
        "请尝试换部设备或换个电话号码进行验证\n您在扫描二维码时使用的设备或电话号码用于验证的次数过多",
        "Try using another device or phone number to verify\nThe device or phone number you used when you scanned the QR code has been used too many times for verification",
    ],
)
def test_on_qr_ready_detects_phone_limit_error_immediately_and_skips_cloudcode_postcheck(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, error_body: str
) -> None:
    """Reproduces live /v3/signin/challenge/iap/error after SMS: breaks immediately (<2 ticks), saves screenshot, skips post-check."""
    import base64

    qrcode = pytest.importorskip("qrcode")
    buf = io.BytesIO()
    qrcode.make("https://g.co/verify/Limit01").convert("1").save(buf, format="PNG")
    data_uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    class _PhoneLimitAfterSmsPage(_FakePage):
        def __init__(self) -> None:
            super().__init__("https://accounts.google.com/v3/signin/challenge/iap/qrcode?TL=LIM1")
            self.sms_sent_flag = False
            self.ticks_after_sms = 0

        def evaluate(self, script: str) -> Any:
            return data_uri

        def inner_text(self, selector: str) -> str:
            if "/iap/error" in self.url:
                return error_body
            return "g.co/verify/Limit01"

        def wait_for_timeout(self, ms: int) -> None:
            if self.sms_sent_flag:
                self.ticks_after_sms += 1
                if self.ticks_after_sms == 1:
                    self.url = "https://accounts.google.com/uplevelingstep/spinner?TL=LIM1"
                elif self.ticks_after_sms >= 2:
                    self.url = "https://accounts.google.com/v3/signin/challenge/iap/error?TL=LIM1"

    page = _PhoneLimitAfterSmsPage()
    fake_ctx = _FakeContext(page)
    cc_calls = [0]

    def fake_cc(*_a: Any, **_kw: Any):
        cc_calls[0] += 1
        return "validation_required", "https://accounts.google.com/v3/signin/continue?plt=LIM", ""

    monkeypatch.setattr(mod, "_obtain_oauth_code", lambda *a, **kw: ("code", "http://127.0.0.1:9/oauth-callback"))
    monkeypatch.setattr(mod, "_exchange_code", lambda *a, **kw: {"access_token": "tok"})
    monkeypatch.setattr(mod, "_check_cloudcode_status", fake_cc)

    def _cb(_qr_info: dict[str, Any]) -> bool:
        page.sms_sent_flag = True
        return True

    trace: dict[str, Any] = {}
    res = mod.get_antigravity_verify_link_from_context(
        fake_ctx,
        email="carlos@gmail.com",
        wait_for_verify_sec=90,
        on_qr_ready=_cb,
        trace_out=trace,
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert set(res.keys()) == EXPECTED_KEYS
    assert res["ok"] is False
    assert res["status"] == "phone_limit_exceeded"
    assert res["screenshot"] and Path(res["screenshot"]).is_file()
    assert "post_sms_phone_limit" in Path(res["screenshot"]).name
    assert trace.get("desktop_error_kind") == "phone_limit_exceeded"
    assert trace.get("desktop_error_text")
    assert "desktop_error_t_sec" in trace
    assert page.ticks_after_sms <= 4  # broke immediately instead of waiting 90s
    assert cc_calls[0] == 1  # no wasted post-check when desktop already rejected phone


def test_on_qr_ready_detects_unknown_desktop_iap_error_fail_closed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Unknown /challenge/iap/error must return desktop_iap_error (never misclassified as phone_limit_exceeded)."""
    import base64

    qrcode = pytest.importorskip("qrcode")
    buf = io.BytesIO()
    qrcode.make("https://g.co/verify/Err02").convert("1").save(buf, format="PNG")
    data_uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    class _UnknownIapErrorPage(_FakePage):
        def __init__(self) -> None:
            super().__init__("https://accounts.google.com/v3/signin/challenge/iap/qrcode?TL=ERR2")
            self.sms_sent_flag = False

        def evaluate(self, script: str) -> Any:
            return data_uri

        def inner_text(self, selector: str) -> str:
            if "/iap/error" in self.url:
                return "Unexpected verification session error"
            return "g.co/verify/Err02"

        def wait_for_timeout(self, ms: int) -> None:
            if self.sms_sent_flag:
                self.url = "https://accounts.google.com/v3/signin/challenge/iap/error?TL=ERR2"

    page = _UnknownIapErrorPage()
    fake_ctx = _FakeContext(page)
    monkeypatch.setattr(mod, "_obtain_oauth_code", lambda *a, **kw: ("code", "http://127.0.0.1:9/oauth-callback"))
    monkeypatch.setattr(mod, "_exchange_code", lambda *a, **kw: {"access_token": "tok"})
    monkeypatch.setattr(
        mod,
        "_check_cloudcode_status",
        lambda *a, **kw: ("validation_required", "https://accounts.google.com/v3/signin/continue?plt=ERR2", ""),
    )

    def _cb(_qr_info: dict[str, Any]) -> bool:
        page.sms_sent_flag = True
        return True

    trace: dict[str, Any] = {}
    res = mod.get_antigravity_verify_link_from_context(
        fake_ctx,
        email="err@gmail.com",
        wait_for_verify_sec=30,
        on_qr_ready=_cb,
        trace_out=trace,
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert set(res.keys()) == EXPECTED_KEYS
    assert res["ok"] is False
    assert res["status"] == "desktop_iap_error"
    assert res["screenshot"] and "post_sms_iap_error" in Path(res["screenshot"]).name
    assert trace.get("desktop_error_kind") == "desktop_iap_error"
    assert "Unexpected verification session error" in trace.get("desktop_error_text", "")


def test_hold_on_success_until_closed_opens_avatar_runs_postcheck_once_and_waits_for_manual_close(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """When headless=False & hold_on_success_until_closed=True: clicks avatar best-effort, captures auth_success screenshot,
    runs Cloud Code post-check BEFORE waiting (only once), and waits cleanly until user closes Chrome window."""
    import base64

    qrcode = pytest.importorskip("qrcode")
    buf = io.BytesIO()
    qrcode.make("https://g.co/verify/HoldOk1").convert("1").save(buf, format="PNG")
    data_uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    events_order: list[str] = []

    class _AvatarLoc:
        def __init__(self, visible: bool) -> None:
            self._visible = visible

        def count(self) -> int:
            return 1 if self._visible else 0

        @property
        def first(self) -> "_AvatarLoc":
            return self

        def is_visible(self) -> bool:
            return self._visible

        def click(self, timeout: int = 2000) -> None:
            events_order.append("avatar_clicked")

    class _ManualCloseSuccessPage(_FakePage):
        def __init__(self) -> None:
            super().__init__("https://accounts.google.com/v3/signin/challenge/iap/qrcode?TL=HOLD1")
            self.sms_sent_flag = False
            self.hold_polls = 0

        def evaluate(self, script: str) -> Any:
            return data_uri

        def inner_text(self, selector: str) -> str:
            return "g.co/verify/HoldOk1"

        def locator(self, selector: str) -> _AvatarLoc:
            return _AvatarLoc(visible=("Google Account" in selector))

        def wait_for_timeout(self, ms: int) -> None:
            if self.sms_sent_flag and "auth_success_gemini" not in self.url:
                self.url = "https://developers.google.com/gemini-code-assist/auth/auth_success_gemini"
                return
            if "auth_success_gemini" in self.url and ms == 500:
                self.hold_polls += 1
                events_order.append(f"hold_poll_{self.hold_polls}")
                if self.hold_polls >= 2:
                    # Simulate user clicking Chrome's X button to close the entire browser window
                    self._closed = True
                    raise RuntimeError("Target page, context or browser has been closed")

    page = _ManualCloseSuccessPage()
    fake_ctx = _FakeContext(page)
    cc_calls = [0]

    def fake_cc(*_a: Any, **_kw: Any):
        cc_calls[0] += 1
        if cc_calls[0] == 1:
            return "validation_required", "https://accounts.google.com/v3/signin/continue?plt=HOLD1", ""
        events_order.append("cloudcode_postcheck")
        return "ok", "", ""

    monkeypatch.setattr(mod, "_obtain_oauth_code", lambda *a, **kw: ("code", "http://127.0.0.1:9/oauth-callback"))
    monkeypatch.setattr(mod, "_exchange_code", lambda *a, **kw: {"access_token": "tok"})
    monkeypatch.setattr(mod, "_check_cloudcode_status", fake_cc)

    def _cb(_qr_info: dict[str, Any]) -> bool:
        page.sms_sent_flag = True
        return True

    trace: dict[str, Any] = {}
    res = mod.get_antigravity_verify_link_from_context(
        fake_ctx,
        email="ana@gmail.com",
        headless=False,
        wait_for_verify_sec=10,
        on_qr_ready=_cb,
        trace_out=trace,
        hold_on_success_until_closed=True,
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert set(res.keys()) == EXPECTED_KEYS
    assert res["ok"] is True
    assert res["status"] == "already_verified"
    assert res["screenshot"] and "auth_success" in Path(res["screenshot"]).name
    assert Path(res["screenshot"]).is_file()
    assert cc_calls[0] == 2  # 1 initial check + 1 post-check (cached, never called twice)
    # Post-check runs BEFORE avatar click & hold so we never hold a misleading window on 1st-of-2 verifications
    assert events_order == ["cloudcode_postcheck", "avatar_clicked", "hold_poll_1", "hold_poll_2"]

    # Case 2: Reproduces xiaohuolong123456 (1st verify passes -> auth_success_gemini, but Cloud Code immediately asks 2nd verify)
    # Must NOT hold the window or take a misleading auth_success screenshot!
    events_order.clear()
    page_v2 = _ManualCloseSuccessPage()
    monkeypatch.setattr(mod.time, "sleep", lambda _s: None)
    cc_v2_calls = [0]

    def fake_cc_still_val(*_a: Any, **_kw: Any):
        cc_v2_calls[0] += 1
        if cc_v2_calls[0] > 1:
            events_order.append(f"post_{cc_v2_calls[0]}")
        return "validation_required", "https://accounts.google.com/v3/signin/continue?plt=V2", ""

    monkeypatch.setattr(mod, "_check_cloudcode_status", fake_cc_still_val)
    trace_v2: dict[str, Any] = {
        "desktop_url_trace": [
            {"ts": "2026-12-28T12:34:37+08:00", "t_sec": 20.0, "path": "/uplevelingstep/selection"},
        ]
    }
    res_v2 = mod.get_antigravity_verify_link_from_context(
        _FakeContext(page_v2),
        email="xiaohuolong@gmail.com",
        headless=False,
        wait_for_verify_sec=10,
        on_qr_ready=lambda _q: setattr(page_v2, "sms_sent_flag", True) or True,
        trace_out=trace_v2,
        hold_on_success_until_closed=True,
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert res_v2["ok"] is False
    assert res_v2["status"] == "validation_required"
    assert "/uplevelingstep/selection" in res_v2["message"]
    assert page_v2.hold_polls == 0
    assert "avatar_clicked" not in events_order
    assert res_v2["screenshot"] == ""

    # Headless mode MUST ignore hold_on_success_until_closed so headless runs never hang
    events_order.clear()
    page2 = _ManualCloseSuccessPage()
    cc_calls[0] = 0
    monkeypatch.setattr(mod, "_check_cloudcode_status", fake_cc)

    def _cb2(_qr_info: dict[str, Any]) -> bool:
        page2.sms_sent_flag = True
        return True

    res2 = mod.get_antigravity_verify_link_from_context(
        _FakeContext(page2),
        email="ana2@gmail.com",
        headless=True,
        wait_for_verify_sec=10,
        on_qr_ready=_cb2,
        hold_on_success_until_closed=True,
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert res2["ok"] is True and res2["status"] == "already_verified"
    assert page2.hold_polls == 0
    assert "avatar_clicked" not in events_order


def test_classify_selection_page_multilingual_and_fail_closed() -> None:
    """Verify real ZH/EN/ID Google dual-option copy, unknown-language >=2 DOM option Fail-Closed, and QR-only non-false-positive."""
    # 1. Real Simplified Chinese dual-option copy
    zh = mod._classify_selection_page(
        "验证您的信息后才能继续\n选择一种方法进行验证\n扫描二维码\n使用您的手机自拍\n请使用手机从多个不同角度给自己拍摄一个面部短视频",
        ["扫描二维码 使用您的手机扫描二维码", "使用您的手机自拍 请使用手机从多个不同角度给自己拍摄一个面部短视频"],
    )
    assert zh["has_face_option"] is True
    assert zh["has_qr_option"] is True
    assert zh["reason"] == "face_keyword"
    assert zh["option_count"] == 2

    # 2. Real English dual-option copy
    en = mod._classify_selection_page(
        "Verify your info to continue\nChoose 1 way to verify\nTake a selfie with your phone\nScan a QR code with your phone",
        [],
    )
    assert en["has_face_option"] is True
    assert en["has_qr_option"] is True
    assert en["reason"] == "face_keyword"

    # 3. Real Indonesian dual-option copy
    id_res = mod._classify_selection_page(
        "Pilih 1 cara untuk memverifikasi\nPindai kode QR\nAmbil selfie dengan ponsel Anda",
        ["Pindai kode QR", "Ambil selfie dengan ponsel Anda"],
    )
    assert id_res["has_face_option"] is True
    assert id_res["has_qr_option"] is True
    assert id_res["reason"] == "face_keyword"

    # 4. Unknown language with 2 distinct DOM options -> Fail-Closed (never silently burn SMS)
    unk = mod._classify_selection_page(
        "เลือกวิธีหนึ่งเพื่อยืนยัน",
        ["ตัวเลือก QR บนโทรศัพท์ของคุณ", "ตัวเลือกการยืนยันทางเลือกอื่น"],
    )
    assert unk["has_face_option"] is True
    assert unk["reason"] == "multi_option_selection"
    assert unk["option_count"] == 2

    # 5. Single-option QR-only page (footer links & email chip must be filtered out -> NO false positive)
    qr_only = mod._classify_selection_page(
        "验证您的信息后才能继续\n扫描二维码\n使用您的手机扫描二维码\n帮助 隐私权 条款",
        ["扫描二维码 使用您的手机扫描二维码", "扫描二维码", "帮助", "隐私权", "条款", "user@gmail.com"],
    )
    assert qr_only["has_face_option"] is False
    assert qr_only["has_qr_option"] is True
    assert qr_only["reason"] == "qr_only"
    assert qr_only["option_count"] == 1

    # 6. Blank loading page -> empty (keeps polling)
    empty = mod._classify_selection_page("", [])
    assert empty["has_face_option"] is False
    assert empty["reason"] == "empty"


def test_stop_on_face_option_pauses_before_clicking_qr_and_preserves_legacy_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """When stop_on_face_option=True:
    - Dual-option /uplevelingstep/selection stops immediately with status='face_verify_available', screenshot saved,
      QR NOT clicked, and on_qr_ready NOT called (0 SMS spent).
    - Single-option QR-only /uplevelingstep/selection settles 1 tick, clicks QR, and proceeds normally.
    - Default stop_on_face_option=False preserves legacy behavior (clicks QR) while still recording has_face_option in trace_out.
    """
    import base64

    qrcode = pytest.importorskip("qrcode")
    buf = io.BytesIO()
    qrcode.make("https://g.co/verify/FaceTest1").convert("1").save(buf, format="PNG")
    data_uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    class _SelectionPage(_FakePage):
        def __init__(self, *, dual_option: bool) -> None:
            super().__init__("https://accounts.google.com/uplevelingstep/selection?TL=SEL1")
            self.dual_option = dual_option
            self.qr_clicked = False
            self.sms_sent = False

        def evaluate(self, script: str) -> Any:
            if "data-challengetype" in script:
                if self.dual_option:
                    return [
                        "扫描二维码 使用您的手机扫描二维码",
                        "使用您的手机自拍 请使用手机拍摄面部短视频",
                    ]
                return ["扫描二维码 使用您的手机扫描二维码"]
            if "/qrcode" in self.url:
                return data_uri
            return None

        def inner_text(self, selector: str) -> str:
            if "/qrcode" in self.url:
                return "使用您的手机扫描二维码\ng.co/verify/FaceTest1"
            if self.dual_option:
                return "选择一种方法进行验证\n扫描二维码\n使用您的手机自拍\n面部短视频"
            return "选择一种方法进行验证\n扫描二维码\n使用您的手机扫描二维码"

        def get_by_text(self, text: str, exact: bool = False) -> Any:
            page_ref = self

            class _OptLoc:
                def count(self) -> int:
                    return 1 if text == "扫描二维码" else 0

                @property
                def first(self) -> "_OptLoc":
                    return self

                def is_visible(self) -> bool:
                    return text == "扫描二维码"

                def click(self) -> None:
                    page_ref.qr_clicked = True
                    page_ref.url = "https://accounts.google.com/v3/signin/challenge/iap/qrcode?TL=QR1"

            return _OptLoc()

        def wait_for_timeout(self, ms: int) -> None:
            if self.sms_sent and "/qrcode" in self.url:
                self.url = "https://developers.google.com/gemini-code-assist/auth/auth_success_gemini"

    monkeypatch.setattr(mod, "_obtain_oauth_code", lambda *a, **kw: ("code", "http://127.0.0.1:9/oauth-callback"))
    monkeypatch.setattr(mod, "_exchange_code", lambda *a, **kw: {"access_token": "tok"})

    # Case A: Dual-option + stop_on_face_option=True -> PAUSE, screenshot, zero QR click, zero callback
    monkeypatch.setattr(
        mod,
        "_check_cloudcode_status",
        lambda *a, **kw: ("validation_required", "https://accounts.google.com/v3/signin/continue?plt=SEL", ""),
    )
    page_dual = _SelectionPage(dual_option=True)
    cb_calls: list[Any] = []
    trace_dual: dict[str, Any] = {}
    res_dual = mod.get_antigravity_verify_link_from_context(
        _FakeContext(page_dual),
        email="dual@gmail.com",
        stop_on_face_option=True,
        on_qr_ready=lambda q: cb_calls.append(q) or True,
        trace_out=trace_dual,
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert set(res_dual.keys()) == EXPECTED_KEYS
    assert res_dual["ok"] is False
    assert res_dual["status"] == "face_verify_available"
    assert res_dual["logged_in"] is True
    assert res_dual["short_url"] == ""
    assert res_dual["screenshot"] and "face_verify_option" in Path(res_dual["screenshot"]).name
    assert Path(res_dual["screenshot"]).is_file()
    assert page_dual.qr_clicked is False
    assert cb_calls == []
    assert trace_dual["selection_seen"] is True
    assert trace_dual["has_face_option"] is True
    assert trace_dual["face_option_reason"] == "face_keyword"
    assert len(trace_dual["selection_options"]) == 2

    # Case B: Single-option QR-only + stop_on_face_option=True -> proceeds cleanly to QR & verifies
    cc_b = [0]

    def fake_cc_b(*_a: Any, **_kw: Any):
        cc_b[0] += 1
        return ("validation_required", "https://accounts.google.com/v3/signin/continue?plt=QRONLY", "") if cc_b[0] == 1 else ("ok", "", "")

    monkeypatch.setattr(mod, "_check_cloudcode_status", fake_cc_b)
    page_single = _SelectionPage(dual_option=False)
    trace_single: dict[str, Any] = {}

    def cb_single(q: dict[str, Any]) -> bool:
        cb_calls.append(q["short_url"])
        page_single.sms_sent = True
        return True

    res_single = mod.get_antigravity_verify_link_from_context(
        _FakeContext(page_single),
        email="single@gmail.com",
        stop_on_face_option=True,
        wait_for_verify_sec=10,
        on_qr_ready=cb_single,
        trace_out=trace_single,
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert res_single["ok"] is True
    assert res_single["status"] == "already_verified"
    assert page_single.qr_clicked is True
    assert cb_calls == ["https://g.co/verify/FaceTest1"]
    assert trace_single["selection_seen"] is True
    assert trace_single["has_face_option"] is False

    # Case C: Dual-option + stop_on_face_option=False (legacy default) -> clicks QR, still logs has_face_option=True
    monkeypatch.setattr(
        mod,
        "_check_cloudcode_status",
        lambda *a, **kw: ("validation_required", "https://accounts.google.com/v3/signin/continue?plt=LEG", ""),
    )
    page_legacy = _SelectionPage(dual_option=True)
    trace_legacy: dict[str, Any] = {}
    res_legacy = mod.get_antigravity_verify_link_from_context(
        _FakeContext(page_legacy),
        email="legacy@gmail.com",
        stop_on_face_option=False,
        trace_out=trace_legacy,
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert res_legacy["ok"] is True
    assert res_legacy["status"] == "qr_ready"
    assert res_legacy["short_url"] == "https://g.co/verify/FaceTest1"
    assert page_legacy.qr_clicked is True
    assert trace_legacy["has_face_option"] is True


def test_exchange_code_retries_once_on_transient_urlerror_and_skips_http_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_exchange_code retries once on transient proxy URLError and fails immediately on HTTPError."""
    import urllib.error

    monkeypatch.setattr(mod, "_load_oauth_client_credentials", lambda: ("cid", "csec"))
    import urllib.error
    sleeps: list[float] = []
    monkeypatch.setattr(mod.time, "sleep", lambda sec: sleeps.append(float(sec)))

    class _FakeResp:
        def __enter__(self) -> "_FakeResp":
            return self

        def __exit__(self, *_a: Any) -> None:
            return None

        def read(self) -> bytes:
            return b'{"access_token": "tok-after-retry"}'

    # Case A: 1 transient URLError -> sleep 2s -> attempt 2 succeeds
    calls_a = [0]

    class _OpenerTransient:
        def open(self, req: Any, timeout: float = 20) -> Any:
            calls_a[0] += 1
            if calls_a[0] == 1:
                raise urllib.error.URLError("proxy eof")
            return _FakeResp()

    monkeypatch.setattr(mod, "_build_opener", lambda _proxy: _OpenerTransient())
    tok = mod._exchange_code("code-1", "http://127.0.0.1:9/oauth-callback", "http://127.0.0.1:7891")
    assert tok == {"access_token": "tok-after-retry"}
    assert calls_a[0] == 2
    assert sleeps == [2.0]

    # Case B: HTTP 400 (business error) -> MUST NOT retry or sleep
    sleeps.clear()
    calls_b = [0]

    class _OpenerHttp400:
        def open(self, req: Any, timeout: float = 20) -> Any:
            calls_b[0] += 1
            raise urllib.error.HTTPError(
                url=mod._OAUTH_TOKEN_URL,
                code=400,
                msg="Bad Request",
                hdrs=None,  # type: ignore[arg-type]
                fp=io.BytesIO(b'{"error":"invalid_grant"}'),
            )

    monkeypatch.setattr(mod, "_build_opener", lambda _proxy: _OpenerHttp400())
    with pytest.raises(mod._StageError) as exc_info:
        mod._exchange_code("code-bad", "http://127.0.0.1:9/oauth-callback", "http://127.0.0.1:7891")
    assert exc_info.value.status == "error"
    assert calls_b[0] == 1
    assert sleeps == []


def test_capture_success_screenshot_in_headless_waits_for_avatar_and_email_popup_iframe(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """In headless=True with capture_success_screenshot=True:
    1. Waits for async top-right avatar to appear, clicks it, then waits for ogs.google.com popup iframe to render email.
    2. Sets trace['success_screenshot_has_email'] = True and saves auth_success PNG without hanging.
    3. Fail-Closed: when avatar never loads, trace['success_screenshot_has_email'] = False.
    """
    import base64

    qrcode = pytest.importorskip("qrcode")
    buf = io.BytesIO()
    qrcode.make("https://g.co/verify/AutoShot1").convert("1").save(buf, format="PNG")
    data_uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")

    class _FakeFrameEl:
        def bounding_box(self) -> dict[str, float]:
            return {"x": 850.0, "y": 60.0, "width": 380.0, "height": 340.0}

    class _FakePopupFrame:
        def __init__(self, page_ref: Any, email_text: str) -> None:
            self.url = "https://ogs.google.com/u/0/widget/account?origin=https%3A%2F%2Fdevelopers.google.com"
            self._page = page_ref
            self._email_text = email_text

        def frame_element(self) -> _FakeFrameEl:
            return _FakeFrameEl()

        def inner_text(self, selector: str) -> str:
            if self._page.popup_polls >= 2:
                return f"Close\n{self._email_text}\nManage your Google Account"
            return ""

    class _MainFrame:
        url = "https://developers.google.com/gemini-code-assist/auth/auth_success_gemini"

        def inner_text(self, selector: str) -> str:
            return "身份验证成功\nGemini Code Assist"

    class _AsyncAvatarPage(_FakePage):
        def __init__(self, *, avatar_ready_poll: int = 2, email_text: str = "poliu3694@gmail.com") -> None:
            super().__init__("https://accounts.google.com/v3/signin/challenge/iap/qrcode?TL=AUTO1")
            self.sms_sent_flag = False
            self.avatar_ready_poll = avatar_ready_poll
            self.avatar_polls = 0
            self.avatar_clicked = False
            self.popup_polls = 0
            self.main_frame = _MainFrame()
            self._popup_frame = _FakePopupFrame(self, email_text)
            self.frames: list[Any] = [self.main_frame]

        def evaluate(self, script: str) -> Any:
            return data_uri

        def inner_text(self, selector: str) -> str:
            if "auth_success_gemini" in self.url:
                return "身份验证成功\nGemini Code Assist"
            return "g.co/verify/AutoShot1"

        def locator(self, selector: str) -> Any:
            page_ref = self

            class _DelayedAvatarLoc:
                def count(self) -> int:
                    return 1 if ("Google Account" in selector and page_ref.avatar_polls >= page_ref.avatar_ready_poll) else 0

                @property
                def first(self) -> "_DelayedAvatarLoc":
                    return self

                def is_visible(self) -> bool:
                    return self.count() > 0

                def click(self, timeout: int = 4000) -> None:
                    page_ref.avatar_clicked = True
                    page_ref.frames = [page_ref.main_frame, page_ref._popup_frame]

            return _DelayedAvatarLoc()

        def wait_for_timeout(self, ms: int) -> None:
            if self.sms_sent_flag and "auth_success_gemini" not in self.url:
                self.url = "https://developers.google.com/gemini-code-assist/auth/auth_success_gemini"
                return
            if "auth_success_gemini" in self.url:
                if not self.avatar_clicked:
                    self.avatar_polls += 1
                else:
                    self.popup_polls += 1

    cc_calls = [0]

    def fake_cc(*_a: Any, **_kw: Any):
        cc_calls[0] += 1
        if cc_calls[0] == 1:
            return "validation_required", "https://accounts.google.com/v3/signin/continue?plt=AS1", ""
        return "ok", "", ""

    monkeypatch.setattr(mod, "_obtain_oauth_code", lambda *a, **kw: ("code", "http://127.0.0.1:9/oauth-callback"))
    monkeypatch.setattr(mod, "_exchange_code", lambda *a, **kw: {"access_token": "tok"})
    monkeypatch.setattr(mod, "_check_cloudcode_status", fake_cc)

    # Case A: Headless + capture_success_screenshot=True -> waits for delayed avatar + delayed iframe email!
    page_ok = _AsyncAvatarPage(avatar_ready_poll=2, email_text="poliu3694@gmail.com")
    trace_ok: dict[str, Any] = {}
    res_ok = mod.get_antigravity_verify_link_from_context(
        _FakeContext(page_ok),
        email="poliu3694@gmail.com",
        headless=True,
        wait_for_verify_sec=10,
        on_qr_ready=lambda _q: setattr(page_ok, "sms_sent_flag", True) or True,
        trace_out=trace_ok,
        capture_success_screenshot=True,
        hold_on_success_until_closed=False,
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert res_ok["ok"] is True
    assert res_ok["status"] == "already_verified"
    assert page_ok.avatar_clicked is True
    assert res_ok["screenshot"] and "auth_success" in Path(res_ok["screenshot"]).name
    assert Path(res_ok["screenshot"]).is_file()
    assert trace_ok.get("success_screenshot_has_email") is True

    # Case B: Fail-Closed when avatar never renders -> still succeeds & saves ref shot, but success_screenshot_has_email=False
    orig_capture = mod._try_open_success_account_popup_and_capture
    monkeypatch.setattr(
        mod,
        "_try_open_success_account_popup_and_capture",
        lambda page, **kw: orig_capture(page, avatar_wait_sec=0.0, popup_wait_sec=0.0, **kw),
    )
    cc_calls[0] = 0
    page_miss = _AsyncAvatarPage(avatar_ready_poll=999, email_text="miss@gmail.com")
    trace_miss: dict[str, Any] = {}
    res_miss = mod.get_antigravity_verify_link_from_context(
        _FakeContext(page_miss),
        email="miss@gmail.com",
        headless=True,
        wait_for_verify_sec=10,
        on_qr_ready=lambda _q: setattr(page_miss, "sms_sent_flag", True) or True,
        trace_out=trace_miss,
        capture_success_screenshot=True,
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert res_miss["ok"] is True
    assert res_miss["status"] == "already_verified"
    assert page_miss.avatar_clicked is False
    assert trace_miss.get("success_screenshot_has_email") is False


def test_oauth_totp_auto_fills_with_base32_secret_and_rejects_one_time_6digit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify OAuth TOTP auto-fill:
    1. Valid Base32 secret clicks [data-challengetype="6"] on /challenge/selection, computes 6-digit TOTP on /challenge/totp,
       submits via #totpNext, and completes OAuth + Cloud Code cleanly.
    2. One-time 6-digit string ("123456") is NEVER treated as a reusable secret -> Fail-Closed oauth_2fa_required.
    3. Rejected code stays on /challenge/totp -> bounded max 2 attempts -> Fail-Closed oauth_2fa_required (no loop).
    """
    monkeypatch.setattr(mod, "_load_oauth_client_credentials", lambda: ("cid", "csec"))
    monkeypatch.setattr(mod, "_exchange_code", lambda *a, **kw: {"access_token": "tok"})
    monkeypatch.setattr(mod, "_check_cloudcode_status", lambda *a, **kw: ("ok", "", ""))
    monkeypatch.setattr(mod, "_probe_google_logged_in", lambda *a, **kw: True)
    monkeypatch.setattr(mod, "get_totp_code", lambda secret, **_kw: "654321")

    class _TotpOAuthPage(_FakePage):
        def __init__(self, *, start_on_selection: bool = True, accept_code: bool = True) -> None:
            super().__init__("about:blank")
            self.start_on_selection = start_on_selection
            self.accept_code = accept_code
            self.filled_codes: list[str] = []
            self.selection_clicked = False
            self.route_handler: Any = None
            self.cb_url = ""

        def route(self, pattern: str, handler: Any) -> None:
            self.route_handler = handler

        def goto(self, url: str, wait_until: str = "domcontentloaded", timeout: int = 30000) -> None:
            import urllib.parse

            parsed = urllib.parse.urlparse(url)
            qs = urllib.parse.parse_qs(parsed.query)
            redir = (qs.get("redirect_uri") or [""])[0]
            state = (qs.get("state") or [""])[0]
            self.cb_url = f"{redir}?code=oauth-ok-code&state={state}"
            self.url = (
                "https://accounts.google.com/v3/signin/challenge/selection?TL=S1"
                if self.start_on_selection
                else "https://accounts.google.com/v3/signin/challenge/totp?TL=T1"
            )

        def locator(self, selector: str) -> Any:
            page_ref = self

            class _Loc:
                def count(self) -> int:
                    if selector == '[data-challengetype="6"]' and "/challenge/selection" in page_ref.url:
                        return 1
                    if "totpPin" in selector and "/challenge/totp" in page_ref.url:
                        return 1
                    if selector == "#totpNext button" and "/challenge/totp" in page_ref.url:
                        return 1
                    return 0

                def nth(self, _idx: int) -> "_Loc":
                    return self

                @property
                def first(self) -> "_Loc":
                    return self

                def is_visible(self) -> bool:
                    return self.count() > 0

                def fill(self, value: str) -> None:
                    page_ref.filled_codes.append(value)

                def click(self, timeout: int = 3000) -> None:
                    if selector == '[data-challengetype="6"]':
                        page_ref.selection_clicked = True
                        page_ref.url = "https://accounts.google.com/v3/signin/challenge/totp?TL=T1"
                    elif selector == "#totpNext button" and page_ref.accept_code:
                        page_ref.url = page_ref.cb_url
                        if page_ref.route_handler is not None:
                            class _Req:
                                url = page_ref.cb_url

                            class _Route:
                                request = _Req()

                                def fulfill(self, **_kw: Any) -> None:
                                    pass

                                def continue_(self) -> None:
                                    pass

                            page_ref.route_handler(_Route())

            return _Loc()

    # Case 1: /challenge/selection -> click TOTP -> auto-fill -> OAuth callback succeeds!
    p1 = _TotpOAuthPage(start_on_selection=True, accept_code=True)
    res1 = mod.get_antigravity_verify_link_from_context(
        _FakeContext(p1),
        email="zy@gmail.com",
        headless=True,
        totp_secret="mlwm et7c wqju rg7o uulx f3uw ncwc g5s5",
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert res1["ok"] is True
    assert res1["status"] == "no_verification_needed"
    assert p1.selection_clicked is True
    assert p1.filled_codes == ["654321"]

    # Case 2: One-time 6-digit string MUST NOT be reused
    p2 = _TotpOAuthPage(start_on_selection=False, accept_code=True)
    res2 = mod.get_antigravity_verify_link_from_context(
        _FakeContext(p2),
        email="zy2@gmail.com",
        headless=True,
        totp_secret="123456",
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert res2["ok"] is False
    assert res2["status"] == "oauth_2fa_required"
    assert p2.filled_codes == []

    # Case 3: Rejected TOTP code stays on /challenge/totp -> bounded 2 attempts -> Fail-Closed
    p3 = _TotpOAuthPage(start_on_selection=False, accept_code=False)
    monkeypatch.setattr(mod.time, "monotonic", lambda: 0.0)
    # Use a fast monotonic clock stub only inside _try_submit_totp_on_page? Better: keep real monotonic and stub wait_for_timeout
    monkeypatch.undo()
    monkeypatch.setattr(mod, "_load_oauth_client_credentials", lambda: ("cid", "csec"))
    monkeypatch.setattr(mod, "_exchange_code", lambda *a, **kw: {"access_token": "tok"})
    monkeypatch.setattr(mod, "_check_cloudcode_status", lambda *a, **kw: ("ok", "", ""))
    monkeypatch.setattr(mod, "_probe_google_logged_in", lambda *a, **kw: True)
    monkeypatch.setattr(mod, "get_totp_code", lambda secret, **_kw: "654321")
    monkeypatch.setattr(
        mod,
        "_try_submit_totp_on_page",
        lambda page, secret: (p3.filled_codes.append("654321") or True, "stayed_on_totp"),
    )
    res3 = mod.get_antigravity_verify_link_from_context(
        _FakeContext(p3),
        email="zy3@gmail.com",
        headless=True,
        totp_secret="mlwm et7c wqju rg7o uulx f3uw ncwc g5s5",
        screenshot_dir=tmp_path / "shots",
        qr_dir=tmp_path / "qr",
    )
    assert res3["ok"] is False
    assert res3["status"] == "oauth_2fa_required"
    assert len(p3.filled_codes) == 2


def test_build_oauth_url_and_mask_refresh_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mod, "_load_oauth_client_credentials", lambda: ("cid-123", "csec-456"))
    u_default = mod.build_antigravity_oauth_url("http://127.0.0.1:9/oauth-callback", "st1", email="a@gmail.com")
    assert "access_type=offline" in u_default
    assert "prompt=consent" not in u_default
    assert "login_hint=a%40gmail.com" in u_default

    u_consent = mod.build_antigravity_oauth_url(
        "http://127.0.0.1:9/oauth-callback", "st2", email="a@gmail.com", force_consent=True
    )
    assert "prompt=consent" in u_consent
    assert mod.mask_refresh_token("") == ""
    assert mod.mask_refresh_token("1//04abcdef1234567890wxyz") == "1//04abc...wxyz"
    assert "1234567890" not in mod.mask_refresh_token("1//04abcdef1234567890wxyz")


def test_refresh_antigravity_access_token_success_rotation_and_invalid_grant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import urllib.error

    monkeypatch.setattr(mod, "_load_oauth_client_credentials", lambda: ("cid", "csec"))
    monkeypatch.setattr(mod.time, "sleep", lambda _s: None)

    class _Resp:
        def __init__(self, body: bytes) -> None:
            self._body = body

        def __enter__(self) -> "_Resp":
            return self

        def __exit__(self, *_a: Any) -> None:
            return None

        def read(self) -> bytes:
            return self._body

    # 1) Success with rotated refresh_token
    class _OpenerOk:
        def open(self, req: Any, timeout: float = 20) -> Any:
            assert b"grant_type=refresh_token" in req.data
            return _Resp(b'{"access_token": "at-new", "refresh_token": "1//04ROTATED_RT"}')

    monkeypatch.setattr(mod, "_build_opener", lambda _p: _OpenerOk())
    at, rt = mod.refresh_antigravity_access_token("1//04OLD_RT", proxy="")
    assert at == "at-new"
    assert rt == "1//04ROTATED_RT"

    # 2) HTTP 400 invalid_grant -> rt_invalid (no retry)
    calls = [0]

    class _OpenerInvalid:
        def open(self, req: Any, timeout: float = 20) -> Any:
            calls[0] += 1
            raise urllib.error.HTTPError(
                url=mod._OAUTH_TOKEN_URL,
                code=400,
                msg="Bad Request",
                hdrs=None,  # type: ignore[arg-type]
                fp=io.BytesIO(b'{"error": "invalid_grant"}'),
            )

    monkeypatch.setattr(mod, "_build_opener", lambda _p: _OpenerInvalid())
    with pytest.raises(mod._StageError) as exc_info:
        mod.refresh_antigravity_access_token("1//04REVOKED_RT", proxy="")
    assert exc_info.value.status == "rt_invalid"
    assert calls[0] == 1


def test_rt_first_fast_path_skips_browser_for_status_and_skips_oauth_for_qr(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """When refresh_token is supplied:
    1. check_antigravity_status_by_rt and get_antigravity_verify_link(..., no_verification_needed)
       NEVER launch Chrome/Playwright.
    2. When validation_required + fetch_qr_link=True, Chrome skips _obtain_oauth_code and opens
       validation_url directly.
    3. When RT is invalid (rt_invalid) and profile_dir exists, falls back to browser OAuth with
       force_consent=True and returns the newly obtained RT.
    """
    monkeypatch.setattr(mod, "_load_oauth_client_credentials", lambda: ("cid", "csec"))
    monkeypatch.setattr(mod, "refresh_antigravity_access_token", lambda rt, _p: ("at-rt", rt))
    monkeypatch.setattr(mod, "_fetch_email", lambda _at, _p: "rtuser@gmail.com")
    monkeypatch.setattr(mod, "_check_cloudcode_status", lambda _at, _p: ("ok", "", ""))

    # 1) Pure RT check without any profile_dir
    res_pure = mod.check_antigravity_status_by_rt("1//04VALID_RT", proxy="")
    assert set(res_pure.keys()) == EXPECTED_KEYS
    assert res_pure["ok"] is True
    assert res_pure["status"] == "no_verification_needed"
    assert res_pure["email"] == "rtuser@gmail.com"
    assert res_pure["refresh_token"] == "1//04VALID_RT"

    # 2) get_antigravity_verify_link with valid RT + ok status -> returns BEFORE launching browser
    prof = tmp_path / "rt_prof"
    prof.mkdir()
    res_fast = mod.get_antigravity_verify_link(prof, refresh_token="1//04VALID_RT", proxy="")
    assert res_fast["ok"] is True
    assert res_fast["status"] == "no_verification_needed"
    assert res_fast["refresh_token"] == "1//04VALID_RT"

    # 3) From-context RT path with validation_required -> NEVER calls _obtain_oauth_code, goes straight to QR page
    oauth_called = [0]

    def _forbid_oauth(*_a: Any, **_kw: Any) -> tuple[str, str]:
        oauth_called[0] += 1
        raise AssertionError("_obtain_oauth_code must be skipped when valid RT is provided")

    monkeypatch.setattr(mod, "_obtain_oauth_code", _forbid_oauth)
    monkeypatch.setattr(
        mod,
        "_check_cloudcode_status",
        lambda _at, _p: ("validation_required", "https://accounts.google.com/v3/signin/continue?plt=RTQR", ""),
    )
    monkeypatch.setattr(
        mod,
        "_extract_qr_link_on_page",
        lambda *a, **kw: {
            "short_url": "https://g.co/verify/RtSkip01",
            "qr_url": "",
            "qr_image": "",
            "verified": False,
            "disabled": False,
            "desktop_error_kind": "",
            "desktop_error_text": "",
            "desktop_waited": False,
            "desktop_final_url": "",
            "screenshot": "",
            "success_screenshot_has_email": False,
            "error_status": "",
            "message": "",
        },
    )
    res_qr = mod.get_antigravity_verify_link_from_context(
        _FakeContext(_FakePage("about:blank")),
        email="rtuser@gmail.com",
        refresh_token="1//04VALID_RT",
        proxy="",
    )
    assert res_qr["ok"] is True
    assert res_qr["status"] == "qr_ready"
    assert res_qr["short_url"] == "https://g.co/verify/RtSkip01"
    assert res_qr["refresh_token"] == "1//04VALID_RT"
    assert oauth_called[0] == 0

    # 4) Invalid RT falls back to browser OAuth with force_consent=True and captures new RT
    seen_force_consent: list[bool] = []

    def _fail_rt(_rt: str, _p: Any) -> tuple[str, str]:
        raise mod._StageError(status="rt_invalid", message="revoked")

    def _fallback_oauth(*_a: Any, **kw: Any) -> tuple[str, str]:
        seen_force_consent.append(bool(kw.get("force_consent")))
        return "fresh-code", "http://127.0.0.1:9/oauth-callback"

    monkeypatch.setattr(mod, "refresh_antigravity_access_token", _fail_rt)
    monkeypatch.setattr(mod, "_obtain_oauth_code", _fallback_oauth)
    monkeypatch.setattr(mod, "_exchange_code", lambda *_a, **_kw: {"access_token": "at2", "refresh_token": "1//04NEW_RT"})
    monkeypatch.setattr(mod, "_check_cloudcode_status", lambda *_a, **_kw: ("ok", "", ""))

    res_fb = mod.get_antigravity_verify_link_from_context(
        _FakeContext(_FakePage("about:blank")),
        email="rtuser@gmail.com",
        refresh_token="1//04STALE_RT",
        proxy="",
    )
    assert res_fb["ok"] is True
    assert res_fb["status"] == "no_verification_needed"
    assert res_fb["refresh_token"] == "1//04NEW_RT"
    assert seen_force_consent == [True]


def test_antigravity_oauth_session_captures_callback_and_exchanges(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mod, "_load_oauth_client_credentials", lambda: ("cid", "csec"))
    monkeypatch.setattr(
        mod,
        "_exchange_code",
        lambda code, redirect_uri, proxy: {"access_token": f"at-{code}", "refresh_token": "1//04SESSION_RT"},
    )
    with mod.AntigravityOAuthSession(email="sess@gmail.com", force_consent=True) as sess:
        assert "prompt=consent" in sess.auth_url
        assert sess.is_done() is False
        assert sess.record_callback_url("https://accounts.google.com/signin") is False
        cb_url = f"{sess.redirect_uri}?state={sess.state}&code=CODE999"
        assert sess.record_callback_url(cb_url) is True
        assert sess.is_done() is True
        assert sess.callback_error == ""
        tok = sess.exchange_tokens(proxy="")
        assert tok["refresh_token"] == "1//04SESSION_RT"
        assert tok["access_token"] == "at-CODE999"


def test_exchange_code_retries_three_attempts_on_5xx_and_inspect_verify_page(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify:
    1. `_exchange_code` retries transient HTTP 503 + URLError up to 3 total attempts and succeeds on #3.
    2. `inspect_antigravity_verify_page` cleanly classifies face_ready (including delayed face render),
       qr_ready, already_verified, disabled, and continue (on 2FA/password auth gate).
    """
    import urllib.error
    sleeps: list[float] = []
    monkeypatch.setattr(mod, "_load_oauth_client_credentials", lambda: ("cid", "csec"))
    monkeypatch.setattr(mod.time, "sleep", lambda sec: sleeps.append(float(sec)))

    class _OkResp:
        def __enter__(self) -> "_OkResp":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def read(self) -> bytes:
            return b'{"access_token": "at3", "refresh_token": "rt3"}'

    calls = [0]

    class _OpenerThirdOk:
        def open(self, req: Any, timeout: float = 20) -> Any:
            calls[0] += 1
            if calls[0] == 1:
                raise urllib.error.HTTPError(
                    url=mod._OAUTH_TOKEN_URL,
                    code=503,
                    msg="Service Unavailable",
                    hdrs=None,  # type: ignore[arg-type]
                    fp=io.BytesIO(b"busy"),
                )
            if calls[0] == 2:
                raise urllib.error.URLError("eof")
            return _OkResp()

    monkeypatch.setattr(mod, "_build_opener", lambda _proxy: _OpenerThirdOk())
    tok = mod._exchange_code("c3", "http://127.0.0.1:9/oauth-callback", "")
    assert tok["refresh_token"] == "rt3"
    assert calls[0] == 3
    assert sleeps == [2.0, 2.0]

    class _FakeProbePage:
        def __init__(self, url: str, body: str, opts: list[str] | None = None, after_wait_body: str = "") -> None:
            self.url = url
            self._body = body
            self._after_wait_body = after_wait_body
            self._opts = list(opts or [])

        def inner_text(self, _sel: str) -> str:
            return self._body

        def wait_for_timeout(self, _ms: int) -> None:
            if self._after_wait_body:
                self._body = self._after_wait_body

    monkeypatch.setattr(mod, "_extract_selection_options_from_page", lambda p: list(getattr(p, "_opts", [])))

    assert mod.inspect_antigravity_verify_page(
        _FakeProbePage("https://developers.google.com/gemini-code-assist/auth_success_gemini", "OK")
    )[0] == "already_verified"
    assert mod.inspect_antigravity_verify_page(
        _FakeProbePage("https://accounts.google.com/v3/signin/challenge/totp", "2-Step Verification")
    )[0] == "continue"
    assert mod.inspect_antigravity_verify_page(
        _FakeProbePage("https://accounts.google.com/v3/signin/challenge/iap/qrcode", "Scan QR g.co/verify/AbC123")
    )[0] == "qr_ready"
    assert mod.inspect_antigravity_verify_page(
        _FakeProbePage(
            "https://accounts.google.com/uplevelingstep/selection",
            "Scan QR code",
            opts=["Scan QR code"],
            after_wait_body="Scan QR code\nTake a selfie",
        )
    )[0] == "face_ready"
    assert mod.inspect_antigravity_verify_page(
        _FakeProbePage(
            "https://accounts.google.com/uplevelingstep/selection",
            "Scan QR code",
            opts=["Scan QR code"],
        )
    )[0] == "qr_ready"
    assert mod.inspect_antigravity_verify_page(
        _FakeProbePage("https://accounts.google.com/v3/signin/disabled", "Your account has been disabled")
    )[0] == "disabled"
    # 2026-12-29 实盘纠偏（xavierdavid35）：Google 在 /signin/continue 过渡路径上提前渲染
    # 「扫描二维码 + 使用您的手机自拍」双选项，必须直接识别为 face_ready 而绝不能漏判/抢跑为 qr_ready。
    assert mod.inspect_antigravity_verify_page(
        _FakeProbePage(
            "https://accounts.google.com/v3/signin/continue?plt=XYZ",
            "验证您的信息后才能继续\n选择一种方法进行验证\n扫描二维码\n使用您的手机自拍",
            opts=["扫描二维码", "使用您的手机自拍"],
        )
    )[0] == "face_ready"


def test_loopback_oauth_server_never_deadlocks_on_idle_chrome_preconnect() -> None:
    """Chrome speculative preconnect sockets to 127.0.0.1 must NEVER deadlock _LoopbackOAuthServer.__exit__."""
    import socket
    import time
    import urllib.request

    idle_sock = None
    t0 = time.monotonic()
    with mod._LoopbackOAuthServer() as srv:
        # Hold an idle preconnect TCP socket sending zero bytes (reproduces real Chrome direct-loopback behavior)
        idle_sock = socket.create_connection(("127.0.0.1", srv.port), timeout=2.0)
        with urllib.request.urlopen(f"{srv.redirect_uri}?code=ok123&state=st1", timeout=3.0) as resp:
            assert resp.status == 200
        assert srv.event.is_set()
        assert srv.result["code"] == "ok123"
    elapsed = time.monotonic() - t0
    if idle_sock is not None:
        idle_sock.close()
    assert elapsed < 3.0


def test_try_click_try_another_way_switches_dp_to_selection() -> None:
    """When OAuth lands on /challenge/dp with a reusable TOTP secret, clicking '更多验证方法' switches cleanly."""

    class _FakeBtn:
        def __init__(self, page: Any, match: bool) -> None:
            self._page = page
            self._match = match

        def count(self) -> int:
            return 1 if self._match else 0

        @property
        def first(self) -> "_FakeBtn":
            return self

        def is_visible(self) -> bool:
            return self._match

        def click(self, timeout: int = 3000) -> None:
            self._page.clicks += 1
            self._page.url = "https://accounts.google.com/v3/signin/challenge/selection?TL=1"

    class _DpPage(_FakePage):
        def __init__(self) -> None:
            super().__init__("https://accounts.google.com/v3/signin/challenge/dp?TL=1")
            self.clicks = 0

        def locator(self, selector: str) -> Any:
            return _FakeBtn(self, "更多验证方法" in selector and "button:" in selector)

    dp_page = _DpPage()
    assert mod._try_click_try_another_way(dp_page, from_path="/challenge/dp") is True
    assert dp_page.clicks == 1
    assert "/challenge/selection" in dp_page.url






