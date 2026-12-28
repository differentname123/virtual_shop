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
    assert events_order == ["avatar_clicked", "cloudcode_postcheck", "hold_poll_1", "hold_poll_2"]

    # Headless mode MUST ignore hold_on_success_until_closed so headless runs never hang
    events_order.clear()
    page2 = _ManualCloseSuccessPage()
    cc_calls[0] = 0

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
