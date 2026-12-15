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
