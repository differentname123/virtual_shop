"""Self-contained unit, contract & offline end-to-end tests for ``tools.google_qr_sms``."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from fastapi.testclient import TestClient
import httpx
import pytest

from tools.google_login.key_store import KeyRejectedError
from tools.google_login.login import GoogleLoginResult
from tools.google_qr_sms.extractor import (
    ExtractResult,
    SmsExtractionError,
    build_playwright_proxy,
    extract_sms,
)
from tools.google_qr_sms.key_store import QrSmsKeyStore
from tools.google_qr_sms.parser import (
    classify_sms_target,
    is_google_error_page,
    is_google_verified_page,
    is_phone_like,
    normalize_input,
    parse_mtflnb_response,
    parse_sms_uri,
)
from tools.google_qr_sms.profile_sms import (
    ProfileSmsResult,
    fetch_and_parse_from_profile,
    fetch_and_parse_from_profile_async,
    validate_profile_dir,
)
from tools.google_qr_sms.textverified_sender import (
    TextVerifiedConfig,
    TextVerifiedError,
    TextVerifiedSender,
    load_textverified_config,
)
from tools.google_qr_sms.web_server import (
    EN_GOOGLE_LOGIN_URL,
    create_qr_sms_app,
    create_qr_sms_task_manager,
    english_login_runner,
)


def _null_logger(name: str) -> logging.Logger:
    lg = logging.getLogger(name)
    lg.handlers = [logging.NullHandler()]
    lg.propagate = False
    return lg


def _make_xssi_payload(rpc_id: str, inner_obj: object) -> str:
    """Build a realistic Google XSSI length-prefixed batchexecute response."""
    envelope = [["wrb.fr", rpc_id, json.dumps(inner_obj, ensure_ascii=False), None, None, None, "generic"]]
    chunk = json.dumps(envelope, ensure_ascii=False)
    tail = json.dumps([["e", 4, None, None, 128]], ensure_ascii=False)
    return f")]}}'\n\n{len(chunk.encode('utf-8'))}\n{chunk}\n{len(tail.encode('utf-8'))}\n{tail}\n"


# ---------------------------------------------------------------------------
# 1. Input normalization & security allowlist
# ---------------------------------------------------------------------------

def test_normalize_input_valid_cases():
    assert normalize_input("g.co/verify/AbCd1234") == ("google_url", "https://g.co/verify/AbCd1234")
    assert normalize_input("  https://g.co/verify/XyZ_99?hl=zh-CN  ") == (
        "google_url",
        "https://g.co/verify/XyZ_99?hl=zh-CN",
    )
    assert normalize_input("https://accounts.google.com/devicephoneverification/consent?tl=1") == (
        "google_url",
        "https://accounts.google.com/devicephoneverification/consent?tl=1",
    )
    assert normalize_input("sms:+12025550123?body=hello") == ("sms_uri", "sms:+12025550123?body=hello")
    assert normalize_input("SMSTO:244444:verify-code") == ("sms_uri", "SMSTO:244444:verify-code")


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "   ",
        "http://g.co/verify/AbCd1234",
        "https://g.co.evil.com/verify/AbCd1234",
        "https://user@g.co/verify/AbCd1234",
        "https://g.co:8443/verify/AbCd1234",
        "https://g.co/verify/../other",
        "https://accounts.google.com/signin",
        "https://example.com/test",
        "g.co/verify/a\ng.co/verify/b",
    ],
)
def test_normalize_input_rejects_invalid_or_unsafe(bad: str):
    with pytest.raises(ValueError):
        normalize_input(bad)


# ---------------------------------------------------------------------------
# 2. SMS / SMSTO / Android Intent URI parsing & US target classification
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("sep", ["?", "&", ";", "?&"])
def test_parse_sms_uri_separators_and_encoding(sep: str):
    reading = parse_sms_uri(f"sms:%2B12025550123{sep}body=a%26b%2Bc%2520")
    assert reading.instruction is not None
    assert reading.instruction.recipient == "+12025550123"
    assert reading.instruction.body == "a&b+c%20"


def test_parse_sms_uri_authority_smsto_shortcode_and_intent():
    r1 = parse_sms_uri("sms://+12025550123/&body=hello%20%2B%20world")
    assert r1.instruction is not None
    assert (r1.instruction.recipient, r1.instruction.body) == ("+12025550123", "hello + world")

    r2 = parse_sms_uri("SMSTO:244444:G-123456:verify+now")
    assert r2.instruction is not None
    assert (r2.instruction.recipient, r2.instruction.body) == ("244444", "G-123456:verify+now")

    r3 = parse_sms_uri("sms:+1%20(202)-555.0123?sms_body=Verify%20Code")
    assert r3.instruction is not None
    assert (r3.instruction.recipient, r3.instruction.body) == ("+12025550123", "Verify Code")

    r4 = parse_sms_uri("intent://+447700900123#Intent;scheme=sms;S.sms_body=Google%20verify%20XYZ;end")
    assert r4.instruction is not None
    assert (r4.instruction.recipient, r4.instruction.body) == ("+447700900123", "Google verify XYZ")


def test_parse_real_observed_google_live_sms_uri():
    """Regression test using an actual URI observed from live g.co/verify extraction."""
    raw = "sms://40520/&body=%E5%8E%9F%E6%A0%B7%E5%8F%91%E9%80%81%E6%AD%A4%E6%B6%88%E6%81%AF%E3%80%82(tfHiSnUScxt2)"
    reading = parse_sms_uri(raw)
    assert reading.instruction is not None
    assert reading.instruction.recipient == "40520"
    assert reading.instruction.body == "原样发送此消息。(tfHiSnUScxt2)"


def test_parse_sms_uri_partial_and_invalid():
    partial = parse_sms_uri("sms:+12025550123")
    assert partial.instruction is None
    assert partial.partial_recipient == "+12025550123"
    assert "缺少短信正文" in partial.issue

    bad = parse_sms_uri("sms:consent?body=hello")
    assert bad.instruction is None
    assert bad.partial_recipient is None


def test_classify_sms_target_us_vs_non_us():
    c_short = classify_sms_target("244444")
    assert c_short.kind == "us_shortcode"
    assert c_short.textverified_compatible is True
    assert c_short.send_to == "244444"

    c_us_e164 = classify_sms_target("+1 (650) 555-0199")
    assert c_us_e164.kind == "us_long_number"
    assert c_us_e164.textverified_compatible is True
    assert c_us_e164.send_to == "6505550199"

    c_us_bare = classify_sms_target("6505550199")
    assert c_us_bare.kind == "us_long_number"
    assert c_us_bare.textverified_compatible is True
    assert c_us_bare.send_to == "6505550199"

    c_be = classify_sms_target("+32460252344")
    assert c_be.kind == "non_us_long_number"
    assert c_be.textverified_compatible is False
    assert c_be.send_to == ""

    c_kr = classify_sms_target("40520")
    assert c_kr.kind == "other_shortcode"
    assert c_kr.textverified_compatible is False
    assert c_kr.send_to == ""

    c_bad = classify_sms_target("consent")
    assert c_bad.kind == "invalid"
    assert c_bad.textverified_compatible is False


# ---------------------------------------------------------------------------
# 3. MTflnb batchexecute XSSI parsing
# ---------------------------------------------------------------------------

def test_parse_mtflnb_xssi_with_multibyte_chinese_and_english():
    raw = _make_xssi_payload("MTflnb", ["+12025550123", "请勿修改：Google验证代码 ABC-987"])
    inst = parse_mtflnb_response(raw)
    assert inst is not None
    assert inst.recipient == "+12025550123"
    assert inst.body == "请勿修改：Google验证代码 ABC-987"
    assert inst.source == "mtflnb"


def test_parse_mtflnb_line_fallback_and_shortcode():
    raw = ")]}'\n999999\n" + json.dumps([["wrb.fr", "MTflnb", '["244444","Google verify token 12345"]']])
    inst = parse_mtflnb_response(raw)
    assert inst is not None
    assert (inst.recipient, inst.body) == ("244444", "Google verify token 12345")


def test_parse_mtflnb_ignores_other_rpcs_and_flow_tokens():
    other_rpc = _make_xssi_payload("OtherRpc", ["+12025550123", "Real looking body"])
    assert parse_mtflnb_response(other_rpc) is None

    flow_token_only = _make_xssi_payload("MTflnb", ["consent", "generic"])
    assert parse_mtflnb_response(flow_token_only) is None
    assert not is_phone_like("consent")


def test_page_state_classifiers_and_proxy_builder():
    assert is_google_error_page("https://accounts.google.com/devicephoneverification/error?tl=1")
    assert is_google_verified_page("https://accounts.google.com/devicephoneverification/complete")
    assert is_google_verified_page("https://accounts.google.com/devicephoneverification/wait", "Phone number verified.")
    assert not is_google_verified_page(
        "https://accounts.google.com/devicephoneverification/wait",
        "Phone number not verified yet.",
    )

    assert build_playwright_proxy("http://127.0.0.1:7890") == {"server": "http://127.0.0.1:7890"}
    assert build_playwright_proxy("http://alice:p%40ss@127.0.0.1:8080") == {
        "server": "http://127.0.0.1:8080",
        "username": "alice",
        "password": "p@ss",
    }


# ---------------------------------------------------------------------------
# 4. TextVerifiedSender API v2 contract tests (mocked httpx transport)
# ---------------------------------------------------------------------------

def test_textverified_fail_closed_before_network():
    called = []

    def handler(req: httpx.Request) -> httpx.Response:
        called.append(req.url.path)
        return httpx.Response(500)

    sender = TextVerifiedSender(
        TextVerifiedConfig(api_key="k", api_username="u@example.com"),
        transport=httpx.MockTransport(handler),
    )
    # Non-US Belgium number must be rejected BEFORE any HTTP request.
    with pytest.raises(TextVerifiedError) as exc_info:
        sender.send_sms("+32460252344", "原样发送此消息。(abc)")
    assert exc_info.value.code == "incompatible_target"
    assert called == []

    # Unconfigured sender fails closed cleanly.
    empty_sender = TextVerifiedSender(TextVerifiedConfig(), transport=httpx.MockTransport(handler))
    with pytest.raises(TextVerifiedError) as exc_info2:
        empty_sender.send_sms("244444", "Send this message.")
    assert exc_info2.value.code == "not_configured"
    assert called == []


def test_textverified_reuses_active_rental_and_sends_pure_digits():
    sent_payloads = []
    auth_calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal auth_calls
        if req.url.path == "/api/pub/v2/auth":
            auth_calls += 1
            assert req.headers.get("X-API-KEY") == "secret-key"
            assert req.headers.get("X-API-USERNAME") == "demo@example.com"
            return httpx.Response(200, json={"token": "tok-1", "expiresAt": "2099-01-01T00:00:00Z"})
        if req.url.path == "/api/pub/v2/reservations/rental/nonrenewable":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "ren-old",
                            "serviceName": "google",
                            "state": "nonrenewableActive",
                            "number": "2025550100",
                        },
                        {
                            "id": "ren-gs-1",
                            "serviceName": "googlesend",
                            "state": "nonrenewableActive",
                            "number": "2025550199",
                        },
                    ]
                },
            )
        if req.url.path == "/api/pub/v2/sms/send":
            body = json.loads(req.content.decode("utf-8"))
            sent_payloads.append(body)
            return httpx.Response(200, json={"ok": True})
        raise AssertionError(f"Unexpected path: {req.url.path}")

    sender = TextVerifiedSender(
        TextVerifiedConfig(api_key="secret-key", api_username="demo@example.com"),
        transport=httpx.MockTransport(handler),
    )
    res = sender.send_sms("+1 (650) 555-0123", "Send as-is (XYZ)", auto_rent=False)
    assert res.reservation_id == "ren-gs-1"
    assert res.sender_number == "2025550199"
    assert res.send_to == "6505550123"
    assert res.rented_new is False
    assert auth_calls == 1
    assert sent_payloads == [
        {"reservationId": "ren-gs-1", "sendTo": "6505550123", "content": "Send as-is (XYZ)"}
    ]


def test_textverified_auto_rent_opt_in_only_and_1day_contract():
    rental_requests = []
    sale_polls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal sale_polls
        if req.url.path == "/api/pub/v2/auth":
            return httpx.Response(200, json={"token": "tok-2", "expiresAt": "2099-01-01T00:00:00Z"})
        if req.url.path == "/api/pub/v2/reservations/rental/nonrenewable" and req.method == "GET":
            return httpx.Response(200, json={"data": []})
        if req.url.path == "/api/pub/v2/reservations/rental" and req.method == "POST":
            rental_requests.append(json.loads(req.content.decode("utf-8")))
            return httpx.Response(201, json={"href": "/api/pub/v2/sales/sale-99", "method": "GET"})
        if req.url.path == "/api/pub/v2/sales/sale-99":
            sale_polls += 1
            if sale_polls == 1:
                return httpx.Response(200, json={"id": "sale-99", "state": "processing", "reservations": []})
            return httpx.Response(
                200,
                json={"id": "sale-99", "state": "succeeded", "reservations": [{"id": "ren-new-1"}]},
            )
        if req.url.path == "/api/pub/v2/reservations/rental/nonrenewable/ren-new-1":
            return httpx.Response(200, json={"id": "ren-new-1", "number": "4155550188", "state": "nonrenewableActive"})
        if req.url.path == "/api/pub/v2/sms/send":
            return httpx.Response(200, json={"ok": True})
        raise AssertionError(f"Unexpected {req.method} {req.url.path}")

    sender = TextVerifiedSender(
        TextVerifiedConfig(api_key="k", api_username="u@example.com"),
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    )
    # Without auto_rent=True, must NOT buy a new card.
    with pytest.raises(TextVerifiedError) as exc_info:
        sender.send_sms("244444", "Send as-is", auto_rent=False)
    assert exc_info.value.code == "no_active_rental"
    assert rental_requests == []

    # With explicit auto_rent=True, purchases strict 1-day non-renewable googlesend rental.
    res = sender.send_sms("244444", "Send as-is", auto_rent=True)
    assert res.rented_new is True
    assert res.reservation_id == "ren-new-1"
    assert res.sender_number == "4155550188"
    assert res.send_to == "244444"
    assert rental_requests == [
        {
            "allowBackOrderReservations": False,
            "duration": "oneDay",
            "isRenewable": False,
            "numberType": "mobile",
            "serviceName": "googlesend",
            "capability": "sms",
        }
    ]


def test_load_textverified_config_from_local_file(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("TEXTVERIFIED_API_KEY", raising=False)
    monkeypatch.delenv("TEXTVERIFIED_API_USERNAME", raising=False)
    cfg_file = tmp_path / "config.local.json"
    cfg_file.write_text(
        json.dumps({"textverified": {"api_key": "file-key", "api_username": "a@b.com", "proxy": "http://127.0.0.1:7891"}}),
        encoding="utf-8",
    )
    cfg = load_textverified_config(config_path=cfg_file)
    assert cfg.is_configured is True
    assert cfg.api_key == "file-key"
    assert cfg.api_username == "a@b.com"
    assert cfg.proxy == "http://127.0.0.1:7891"


# ---------------------------------------------------------------------------
# 5. Isolated QrSmsKeyStore & FastAPI two-step Web service tests
# ---------------------------------------------------------------------------

def test_english_login_runner_passes_en_us_url_into_login_google_account(tmp_path: Path, monkeypatch):
    """Verify english_login_runner actually navigates to EN_GOOGLE_LOGIN_URL (?hl=en-US)."""
    from contextlib import contextmanager
    import tools.google_login.login as login_mod

    visited_urls = []

    class _DummyContext:
        def cookies(self, urls=None):
            return []

    class _DummyPage:
        url = "about:blank"

        def goto(self, url, **kwargs):
            visited_urls.append(url)
            self.url = url
            raise RuntimeError("stop_after_first_goto")

        def screenshot(self, **kwargs):
            return b""

        def locator(self, _sel):
            raise RuntimeError("unused")

    @contextmanager
    def _fake_chrome(_profile_dir, _proxy, **_kw):
        yield _DummyContext(), _DummyPage()

    monkeypatch.setattr(login_mod, "_open_safe_chrome", _fake_chrome)
    monkeypatch.setattr(login_mod, "_save_screenshot", lambda *a, **k: "")
    res = english_login_runner(
        email="en_test@gmail.com",
        password="pw",
        profile_base_dir=str(tmp_path),
        proxy="http://127.0.0.1:7891",
        headless=True,
    )
    assert res.success is False
    assert "stop_after_first_goto" in res.message
    assert visited_urls == [EN_GOOGLE_LOGIN_URL]
    assert "hl=en-US" in visited_urls[0]


def test_qr_sms_key_store_isolation_and_sms_quota(tmp_path: Path):
    store = QrSmsKeyStore(db_path=tmp_path / "qr_sms.db", audit_log=_null_logger("test_qr_sms_audit"))
    keys = store.create_keys(1, max_sms_sends=2)
    assert len(keys) == 1
    key = keys[0]
    assert key.startswith("GQ-")

    info = store.check_key_for_sms(key, require_quota=True)
    assert info["remaining_sms_sends"] == 2

    # Parse does NOT consume quota.
    rem = store.record_sms_dispatch(key, action="parse", status="ok", recipient="244444", consume_quota=False)
    assert rem == 2

    # Successful sends consume quota atomically.
    assert store.record_sms_dispatch(key, action="send", status="ok", recipient="244444", consume_quota=True) == 1
    assert store.record_sms_dispatch(key, action="send", status="ok", recipient="244444", consume_quota=True) == 0

    with pytest.raises(KeyRejectedError) as exc_info:
        store.check_key_for_sms(key, require_quota=True)
    assert exc_info.value.status_code == 403


def test_web_server_two_step_english_login_and_sms_dispatch(tmp_path: Path):
    store = QrSmsKeyStore(db_path=tmp_path / "web_qr_sms.db", audit_log=_null_logger("test_web_audit"))
    key = store.create_keys(1, max_sms_sends=2)[0]

    login_calls = []

    def fake_login_runner(**kwargs):
        login_calls.append(kwargs)
        ctrl = kwargs["controller"]
        ctrl.set_state("success", "英文登录测试通过")
        return GoogleLoginResult(True, "英文登录测试通过", str(tmp_path / "prof"))

    # Wrap like english_login_runner to verify EN_GOOGLE_LOGIN_URL propagation.
    def en_runner(**kwargs):
        kwargs.setdefault("login_url", EN_GOOGLE_LOGIN_URL)
        return fake_login_runner(**kwargs)

    extract_calls = []

    async def fake_extractor(url: str, proxy=None):
        extract_calls.append((url, proxy))
        if "belgium" in url:
            return ExtractResult(
                recipient="+32460252344",
                body="原样发送此消息。(BE001)",
                source="mtflnb",
                input_url=url,
                final_url=url,
            )
        return ExtractResult(
            recipient="244444",
            body="原样发送此消息。(US001)",
            source="mtflnb",
            input_url=url,
            final_url=url,
        )

    sent_sms = []

    def tv_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/pub/v2/auth":
            return httpx.Response(200, json={"token": "tok", "expiresAt": "2099-01-01T00:00:00Z"})
        if req.url.path == "/api/pub/v2/reservations/rental/nonrenewable":
            return httpx.Response(
                200,
                json={"data": [{"id": "ren-1", "serviceName": "googlesend", "state": "nonrenewableActive", "number": "2025550111"}]},
            )
        if req.url.path == "/api/pub/v2/sms/send":
            sent_sms.append(json.loads(req.content.decode("utf-8")))
            return httpx.Response(200, json={"ok": True})
        raise AssertionError(req.url.path)

    sender = TextVerifiedSender(
        TextVerifiedConfig(api_key="k", api_username="u@example.com"),
        transport=httpx.MockTransport(tv_handler),
    )
    mgr = create_qr_sms_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="http://127.0.0.1:7891",
        task_runner=en_runner,
    )
    app = create_qr_sms_app(mgr, sms_sender=sender, extractor_fn=fake_extractor, proxy="http://127.0.0.1:7891")

    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        status = client.get("/api/sms/status").json()
        assert status["sender_configured"] is True
        assert status["login_url_locale"] == "en-US"

        # Step 1: Login task uses EN_GOOGLE_LOGIN_URL (?hl=en-US)
        r_login = client.post(
            "/api/tasks",
            json={"access_key": key, "email": "demo@gmail.com", "password": "pw", "totp_secret": ""},
        )
        assert r_login.status_code == 200
        tid = r_login.json()["task_id"]
        for _ in range(30):
            snap = client.get(f"/api/tasks/{tid}").json()
            if snap["state"] in ("success", "failed"):
                break
        assert snap["state"] == "success"
        assert login_calls and login_calls[0]["login_url"] == EN_GOOGLE_LOGIN_URL
        assert "hl=en-US" in login_calls[0]["login_url"]

        # Step 2a: Parse non-US link -> succeeds parse, marks incompatible, consumes 0 quota
        r_be = client.post("/api/sms/parse", json={"access_key": key, "short_url": "g.co/verify/belgium1"})
        assert r_be.status_code == 200
        assert r_be.json()["textverified_compatible"] is False
        assert r_be.json()["remaining_sms_sends"] == 2

        # Step 2b: Attempting to send non-US target fails closed (400), zero SMS sent, zero quota lost
        r_be_send = client.post("/api/sms/send", json={"access_key": key, "short_url": "g.co/verify/belgium1"})
        assert r_be_send.status_code == 400
        assert sent_sms == []

        # Step 2c: Parse US link then send pre-parsed (recipient, body) WITHOUT re-calling extractor
        extract_calls.clear()
        r_us_parse = client.post("/api/sms/parse", json={"access_key": key, "short_url": "g.co/verify/uslink1"})
        assert r_us_parse.status_code == 200
        parsed = r_us_parse.json()
        assert parsed["textverified_compatible"] is True
        assert len(extract_calls) == 1

        r_us_send = client.post(
            "/api/sms/send",
            json={
                "access_key": key,
                "short_url": "g.co/verify/uslink1",
                "recipient": parsed["recipient"],
                "body": parsed["body"],
            },
        )
        assert r_us_send.status_code == 200
        assert len(extract_calls) == 1  # Did NOT re-open short link!
        assert r_us_send.json()["remaining_sms_sends"] == 1
        assert len(sent_sms) == 1
        assert sent_sms[0]["sendTo"] == "244444"

        # Step 2d: One-shot parse+send directly via short_url consumes 2nd (final) quota
        r_oneshot = client.post("/api/sms/send", json={"access_key": key, "short_url": "g.co/verify/uslink2"})
        assert r_oneshot.status_code == 200
        assert r_oneshot.json()["remaining_sms_sends"] == 0
        assert len(sent_sms) == 2

        # Quota exhausted -> rejected 403
        r_exhausted = client.post("/api/sms/send", json={"access_key": key, "short_url": "g.co/verify/uslink3"})
        assert r_exhausted.status_code == 403


def test_profile_sms_validate_and_terminal_states(tmp_path: Path):
    # Invalid / empty directories fail closed before launching probe
    p, err = validate_profile_dir("")
    assert p is None and err
    p, err = validate_profile_dir(tmp_path / "does_not_exist")
    assert p is None and "不存在" in err

    empty_dir = tmp_path / "empty_prof"
    empty_dir.mkdir()
    p, err = validate_profile_dir(empty_dir)
    assert p is None and "Default/" in err

    probe_called = []
    res_bad = fetch_and_parse_from_profile(
        empty_dir,
        probe_fn=lambda *a, **k: probe_called.append(1) or {},
    )
    assert res_bad.ok is False
    assert res_bad.status == "invalid_profile"
    assert probe_called == []

    # Valid Chrome profile directory (supports surrounding quotes from Explorer copy)
    valid_prof = tmp_path / "acct_gmail_com"
    (valid_prof / "Default").mkdir(parents=True)
    p, err = validate_profile_dir(f'"{valid_prof}"')
    assert p == valid_prof and err == ""

    extract_called = []

    def _forbid_extract(*_a, **_k):
        extract_called.append(1)
        raise AssertionError("extract should not be called")

    # Already verified / no verification needed -> ok=True, skip extract
    for ok_status in ("no_verification_needed", "already_verified"):
        r = fetch_and_parse_from_profile(
            valid_prof,
            probe_fn=lambda *_a, _st=ok_status, **_k: {
                "ok": True,
                "status": _st,
                "logged_in": True,
                "email": "u@gmail.com",
                "short_url": "",
                "message": f"state={_st}",
            },
            extract_fn=_forbid_extract,
        )
        assert r.ok is True
        assert r.status == ok_status
        assert r.email == "u@gmail.com"
        assert extract_called == []

    # Blocked/failed probe statuses -> ok=False, preserve screenshot, skip extract
    for fail_status in ("not_logged_in", "oauth_2fa_required", "forbidden", "qr_failed"):
        r = fetch_and_parse_from_profile(
            valid_prof,
            probe_fn=lambda *_a, _st=fail_status, **_k: {
                "ok": False,
                "status": _st,
                "logged_in": False if _st == "not_logged_in" else True,
                "email": "u@gmail.com",
                "screenshot": "/tmp/shot.png",
                "message": f"blocked:{_st}",
            },
            extract_fn=_forbid_extract,
        )
        assert r.ok is False
        assert r.status == fail_status
        assert r.screenshot == "/tmp/shot.png"
        assert extract_called == []


def test_profile_sms_sync_and_async_extract_and_parse(tmp_path: Path):
    import threading

    prof = tmp_path / "us_acct_gmail_com"
    (prof / "Default").mkdir(parents=True)

    seen_calls = []

    def fake_probe(pdir, **kwargs):
        seen_calls.append(("probe", str(pdir), kwargs["proxy"], threading.get_ident()))
        return {
            "ok": True,
            "status": "qr_ready",
            "logged_in": True,
            "email": "us_acct@gmail.com",
            "short_url": "https://g.co/verify/US998877",
            "qr_url": "https://g.co/verify/US998877",
            "message": "ok",
        }

    def fake_extract_sync(url, **kwargs):
        seen_calls.append(("extract_sync", url, kwargs["proxy"]))
        return ExtractResult(
            recipient="244444",
            body="Send this message.(TOKEN123)",
            source="mtflnb",
            input_url=url,
            final_url="https://accounts.google.com/devicephoneverification/consent",
        )

    res = fetch_and_parse_from_profile(
        prof,
        proxy="http://127.0.0.1:7891",
        probe_fn=fake_probe,
        extract_fn=fake_extract_sync,
    )
    assert res.ok is True
    assert res.status == "sms_ready"
    assert res.email == "us_acct@gmail.com"
    assert res.short_url == "https://g.co/verify/US998877"
    assert res.recipient == "244444"
    assert res.body == "Send this message.(TOKEN123)"
    assert res.textverified_compatible is True
    assert res.send_to == "244444"
    assert seen_calls[0][0] == "probe" and seen_calls[0][2] == "http://127.0.0.1:7891"
    assert seen_calls[1] == ("extract_sync", "https://g.co/verify/US998877", "http://127.0.0.1:7891")

    # Extraction error -> parse_failed, preserves short_url
    def fake_extract_fail(_url, **_kw):
        raise SmsExtractionError("expired", "链接已过期", final_url="https://accounts.google.com/error")

    res_fail = fetch_and_parse_from_profile(
        prof,
        proxy="http://127.0.0.1:7891",
        probe_fn=fake_probe,
        extract_fn=fake_extract_fail,
    )
    assert res_fail.ok is False
    assert res_fail.status == "parse_failed"
    assert res_fail.short_url == "https://g.co/verify/US998877"
    assert "链接已过期" in res_fail.message

    # Async path runs sync probe in a worker thread (preventing Playwright Sync-in-Async crash)
    main_tid = threading.get_ident()
    probe_tids = []

    def fake_probe_qr_only(_pdir, **_kw):
        probe_tids.append(threading.get_ident())
        return {
            "ok": True,
            "status": "qr_ready",
            "logged_in": True,
            "email": "us_acct@gmail.com",
            "short_url": "",
            "qr_url": "https://g.co/verify/QRONLY01",
            "message": "ok",
        }

    async def fake_extract_async(url, **_kw):
        return ExtractResult(
            recipient="+1 (650) 555-0199",
            body="Send this message.(ASYNC99)",
            source="sms_uri",
            input_url=url,
            final_url=url,
        )

    res_async = asyncio.run(
        fetch_and_parse_from_profile_async(
            prof,
            proxy="http://127.0.0.1:7891",
            probe_fn=fake_probe_qr_only,
            extract_fn=fake_extract_async,
        )
    )
    assert res_async.ok is True
    assert res_async.status == "sms_ready"
    assert res_async.short_url == "https://g.co/verify/QRONLY01"
    assert res_async.send_to == "6505550199"
    assert probe_tids and probe_tids[0] != main_tid


def test_web_server_parse_from_profile_boundary_and_flow(tmp_path: Path):
    store = QrSmsKeyStore(db_path=tmp_path / "profile_flow.db", audit_log=_null_logger("test_profile_web"))
    key_fresh, key_logged, key_tampered = store.create_keys(3, max_sms_sends=2)

    profiles_root = tmp_path / "profiles"
    acct_dir = profiles_root / "alice_gmail_com"
    (acct_dir / "Default").mkdir(parents=True)

    # Record a succeeded Step-1 login for key_logged pointing inside profiles_root
    store.acquire_for_task(key_logged, "alice@gmail.com", "task-ok-1")
    store.finish_task(key_logged, "task-ok-1", success=True, message="ok", profile_dir=str(acct_dir))
    assert store.get_latest_profile_dir(key_logged)["profile_dir"] == str(acct_dir)

    # Record a tampered outside path for key_tampered (must be blocked Fail-Closed)
    outside_dir = tmp_path / "outside_secret"
    (outside_dir / "Default").mkdir(parents=True)
    store.acquire_for_task(key_tampered, "eve@gmail.com", "task-bad-1")
    store.finish_task(key_tampered, "task-bad-1", success=True, message="ok", profile_dir=str(outside_dir))

    fetcher_calls = []

    async def fake_profile_fetcher(pdir, proxy=None):
        fetcher_calls.append((str(pdir), proxy))
        return ProfileSmsResult(
            ok=True,
            status="sms_ready",
            profile_dir=str(pdir),
            email="alice@gmail.com",
            logged_in=True,
            short_url="https://g.co/verify/PROF001",
            recipient="244444",
            body="Send this message.(PROF001)",
            source="mtflnb",
            final_url="https://accounts.google.com/devicephoneverification/consent",
            target_kind="us_shortcode",
            textverified_compatible=True,
            send_to="244444",
            target_hint="美区 Google 官方短码（244444）",
            message="ok",
        )

    sent_sms = []

    def tv_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/pub/v2/auth":
            return httpx.Response(200, json={"token": "tok", "expiresAt": "2099-01-01T00:00:00Z"})
        if req.url.path == "/api/pub/v2/reservations/rental/nonrenewable":
            return httpx.Response(
                200,
                json={"data": [{"id": "ren-p1", "serviceName": "googlesend", "state": "nonrenewableActive", "number": "2025550111"}]},
            )
        if req.url.path == "/api/pub/v2/sms/send":
            sent_sms.append(json.loads(req.content.decode("utf-8")))
            return httpx.Response(200, json={"ok": True})
        raise AssertionError(req.url.path)

    sender = TextVerifiedSender(
        TextVerifiedConfig(api_key="k", api_username="u@example.com"),
        transport=httpx.MockTransport(tv_handler),
    )
    mgr = create_qr_sms_task_manager(
        key_store=store,
        profile_base_dir=str(profiles_root),
        proxy="http://127.0.0.1:7891",
    )
    app = create_qr_sms_app(
        mgr,
        sms_sender=sender,
        profile_fetcher_fn=fake_profile_fetcher,
        proxy="http://127.0.0.1:7891",
    )

    with TestClient(app) as client:
        # Unknown key -> 403
        assert client.post("/api/sms/parse_from_profile", json={"access_key": "GQ-NOPE"}).status_code == 403

        # Unused key without Step-1 login -> 400
        r_fresh = client.post("/api/sms/parse_from_profile", json={"access_key": key_fresh})
        assert r_fresh.status_code == 400

        # Path outside profile_base_dir -> 403 Fail-Closed, never touches fetcher
        r_tampered = client.post("/api/sms/parse_from_profile", json={"access_key": key_tampered})
        assert r_tampered.status_code == 403
        assert fetcher_calls == []

        # Valid logged-in key -> fetches short link + parses without deducting SMS quota
        r_ok = client.post("/api/sms/parse_from_profile", json={"access_key": key_logged})
        assert r_ok.status_code == 200
        data = r_ok.json()
        assert data["profile_status"] == "sms_ready"
        assert data["short_url"] == "https://g.co/verify/PROF001"
        assert data["recipient"] == "244444"
        assert data["body"] == "Send this message.(PROF001)"
        assert data["textverified_compatible"] is True
        assert data["remaining_sms_sends"] == 2
        assert len(fetcher_calls) == 1

        # Send pre-parsed SMS directly without re-opening short link -> consumes 1 quota
        r_send = client.post(
            "/api/sms/send",
            json={
                "access_key": key_logged,
                "short_url": data["short_url"],
                "recipient": data["recipient"],
                "body": data["body"],
            },
        )
        assert r_send.status_code == 200
        assert r_send.json()["remaining_sms_sends"] == 1
        assert len(sent_sms) == 1 and sent_sms[0]["sendTo"] == "244444"


# ---------------------------------------------------------------------------
# 6. Offline real-Chrome Playwright end-to-end tests
# ---------------------------------------------------------------------------

def test_e2e_mtflnb_rpc_capture_without_sms_link():
    """Simulates g.co/verify -> accounts.link.google -> consent -> click Send SMS -> MTflnb RPC."""
    short_url = "https://g.co/verify/MockRpc01"
    mid_url = "https://accounts.link.google/redirect?id=1"
    consent_url = "https://accounts.google.com/devicephoneverification/consent?tl=mock"
    rpc_url = "https://accounts.google.com/devicephoneverification/_/DevicePhoneVerificationUi/data/batchexecute?rpcids=MTflnb"

    async def route_handler(route):
        url = route.request.url
        if url == short_url:
            await route.fulfill(
                content_type="text/html",
                body=f'<button onclick="location.href=\'{mid_url}\'">Continue</button>',
            )
            return True
        if url == mid_url:
            await route.fulfill(
                content_type="text/html",
                body=f'<script>location.replace("{consent_url}");</script>',
            )
            return True
        if url == consent_url:
            await route.fulfill(
                content_type="text/html",
                body=f"""
                <button id="send">Send SMS</button>
                <script>
                  document.getElementById('send').addEventListener('click', async () => {{
                    await fetch("{rpc_url}", {{ method: "POST", body: "f.req=[]" }});
                  }});
                </script>
                """,
            )
            return True
        if url == rpc_url:
            await route.fulfill(
                content_type="application/json; charset=utf-8",
                body=_make_xssi_payload("MTflnb", ["+12025550199", "Google verification code QWE-789"]),
            )
            return True
        return False

    result = asyncio.run(
        extract_sms(
            "g.co/verify/MockRpc01",
            proxy=None,
            timeout=20.0,
            _route_interceptor=route_handler,
        )
    )
    assert result.recipient == "+12025550199"
    assert result.body == "Google verification code QWE-789"
    assert result.source == "mtflnb"
    assert result.final_url == consent_url


def test_e2e_delayed_sms_uri_and_keep_alive_completion():
    """Simulates Chinese consent page with delayed sms: link and completion transition."""
    short_url = "https://g.co/verify/MockSms02"
    complete_url = "https://accounts.google.com/devicephoneverification/complete"

    async def route_handler(route):
        url = route.request.url
        if url == short_url:
            await route.fulfill(
                content_type="text/html; charset=utf-8",
                body=f"""
                <button id="go">继续</button>
                <script>
                  document.getElementById('go').onclick = () => {{
                    document.getElementById('go').remove();
                    setTimeout(() => {{
                      const a = document.createElement('a');
                      a.href = 'sms://+447700900123/&body=Verify%20%2B%20555';
                      a.textContent = '发送短信';
                      a.onclick = () => {{
                        setTimeout(() => {{ location.href = '{complete_url}'; }}, 300);
                      }};
                      document.body.appendChild(a);
                    }}, 250);
                  }};
                </script>
                """,
            )
            return True
        if url == complete_url:
            await route.fulfill(content_type="text/html; charset=utf-8", body="<p>验证完成</p>")
            return True
        return False

    seen_early = []
    result = asyncio.run(
        extract_sms(
            short_url,
            timeout=20.0,
            keep_alive_seconds=10,
            on_extracted=seen_early.append,
            _route_interceptor=route_handler,
        )
    )
    assert len(seen_early) == 1
    assert result.recipient == "+447700900123"
    assert result.body == "Verify + 555"
    assert result.keep_alive_state == "verified"


def test_e2e_expired_google_error_page_fails_closed():
    short_url = "https://g.co/verify/Expired03"
    error_url = "https://accounts.google.com/devicephoneverification/error?tl=dead"

    async def route_handler(route):
        url = route.request.url
        if url == short_url:
            await route.fulfill(
                content_type="text/html",
                body=f'<script>location.replace("{error_url}");</script>',
            )
            return True
        if url == error_url:
            await route.fulfill(content_type="text/html", body="<p>Something went wrong</p>")
            return True
        return False

    with pytest.raises(SmsExtractionError) as exc_info:
        asyncio.run(extract_sms(short_url, timeout=15.0, _route_interceptor=route_handler))
    assert exc_info.value.code == "expired"
