"""Self-contained unit, contract & offline end-to-end tests for ``tools.google_qr_sms``."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import sqlite3
import time

from fastapi.testclient import TestClient
import httpx
import pytest

from tools.google_login.key_store import KeyRejectedError, KeyStore
from tools.google_login.login import GoogleLoginResult
from tools.google_qr_sms.extractor import (
    ExtractResult,
    SmsExtractionError,
    build_playwright_proxy,
    extract_sms,
)
from tools.google_qr_sms.key_store import (
    DEFAULT_CHECKIN_KEY_PREFIX,
    QUEUE_DISPLAY_BASE,
    SUPPORT_QQ,
    CheckinKeyStore,
    format_queue_message,
    normalize_review_status,
)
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
    STATIC_INDEX_PATH,
    _IpRateLimiter,
    create_checkin_app,
    create_checkin_task_manager,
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
    # Non-numeric / empty target fails BEFORE any HTTP request.
    with pytest.raises(TextVerifiedError) as exc_info:
        sender.send_sms("consent", "原样发送此消息。(abc)")
    assert exc_info.value.code == "invalid_target"
    assert called == []

    # Empty body fails BEFORE any HTTP request.
    with pytest.raises(TextVerifiedError) as exc_body:
        sender.send_sms("244444", "   ")
    assert exc_body.value.code == "invalid_body"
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
        if req.url.path == "/api/pub/v2/account/me":
            return httpx.Response(200, json={"username": "u@example.com", "currentBalance": 2.5})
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


def test_textverified_retries_transient_transport_errors_on_idempotent_calls_only():
    """Auth & GET retry transient TLS/proxy drops; non-idempotent POST /sms/send never blind-retries."""
    counts = {"auth": 0, "me": 0, "send": 0}

    def flaky_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/pub/v2/auth":
            counts["auth"] += 1
            if counts["auth"] == 1:
                raise httpx.ConnectError("simulated proxy TLS EOF")
            return httpx.Response(200, json={"token": "tok-retry", "expiresAt": "2099-01-01T00:00:00Z"})
        if req.url.path == "/api/pub/v2/account/me":
            counts["me"] += 1
            if counts["me"] == 1:
                raise httpx.ReadError("simulated proxy drop")
            return httpx.Response(200, json={"username": "u@example.com", "currentBalance": 2.5})
        if req.url.path == "/api/pub/v2/sms/send":
            counts["send"] += 1
            raise httpx.ReadTimeout("timeout after send")
        raise AssertionError(f"Unexpected {req.url.path}")

    sender = TextVerifiedSender(
        TextVerifiedConfig(api_key="k", api_username="u@example.com"),
        transport=httpx.MockTransport(flaky_handler),
        sleep_fn=lambda _: None,
    )
    info = sender.get_account_info()
    assert info.balance == 2.5
    assert counts["auth"] == 2 and counts["me"] == 2

    # Non-idempotent POST /sms/send must fail closed after 1 attempt (never double-send SMS)
    with pytest.raises(TextVerifiedError) as exc_send:
        sender.send_sms("244444", "Send as-is", reservation_id="ren-1")
    assert exc_send.value.code == "network_error"
    assert counts["send"] == 1


def test_textverified_list_rentals_and_multi_card_failover_with_auto_rent():
    """Tests listing all/usable rentals, sequential card #1 -> #2 failover, auto-rent #3, and insufficient balance."""
    state = {"balance": 2.5, "card2_ok": True, "rent_calls": 0, "send_order": []}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/pub/v2/auth":
            return httpx.Response(200, json={"token": "tok-m", "expiresAt": "2099-01-01T00:00:00Z"})
        if req.url.path == "/api/pub/v2/account/me":
            return httpx.Response(200, json={"username": "u@example.com", "currentBalance": state["balance"]})
        if req.url.path == "/api/pub/v2/reservations/rental/nonrenewable" and req.method == "GET":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "ren-exp", "serviceName": "googlesend", "state": "expired", "number": "2025550000"},
                        {"id": "ren-other", "serviceName": "google", "state": "nonrenewableActive", "number": "2025550001"},
                        {"id": "ren-1", "serviceName": "googlesend", "state": "nonrenewableActive", "number": "2025550101"},
                        {"id": "ren-2", "serviceName": "googlesend", "state": "nonrenewableActive", "number": "2025550102"},
                    ],
                    "hasNext": False,
                },
            )
        if req.url.path == "/api/pub/v2/reservations/rental" and req.method == "POST":
            state["rent_calls"] += 1
            return httpx.Response(201, json={"href": "/api/pub/v2/sales/sale-3"})
        if req.url.path == "/api/pub/v2/sales/sale-3":
            return httpx.Response(
                200,
                json={"id": "sale-3", "state": "succeeded", "reservations": [{"id": "ren-3", "number": "4155550103"}]},
            )
        if req.url.path == "/api/pub/v2/sms/send":
            body = json.loads(req.content.decode("utf-8"))
            rid = body["reservationId"]
            state["send_order"].append(rid)
            if rid == "ren-1":
                return httpx.Response(429, json={"errorDescription": "Card 1 daily limit reached"})
            if rid == "ren-2" and not state["card2_ok"]:
                return httpx.Response(400, json={"errorDescription": "Reservation expired"})
            return httpx.Response(200, json={"ok": True})
        raise AssertionError(f"Unexpected {req.method} {req.url.path}")

    sender = TextVerifiedSender(
        TextVerifiedConfig(api_key="k", api_username="u@example.com"),
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    )

    # 1) list_rentals shows ALL purchased cards and marks only active googlesend as usable
    all_cards = sender.list_rentals()
    assert len(all_cards) == 4
    assert [c.reservation_id for c in all_cards if c.is_usable] == ["ren-1", "ren-2"]

    # 2) Card #1 fails -> automatically falls over to Card #2 -> succeeds without buying new card
    res_failover = sender.send_sms("244444", "Send as-is", auto_rent=True)
    assert res_failover.reservation_id == "ren-2"
    assert res_failover.sender_number == "2025550102"
    assert res_failover.rented_new is False
    assert state["rent_calls"] == 0
    assert [(a.reservation_id, a.ok) for a in res_failover.attempts] == [("ren-1", False), ("ren-2", True)]

    # 3) Card #1 & Card #2 BOTH fail + auto_rent=False -> raises all_cards_failed without buying
    state["card2_ok"] = False
    with pytest.raises(TextVerifiedError) as exc_all:
        sender.send_sms("244444", "Send as-is", auto_rent=False)
    assert exc_all.value.code == "all_cards_failed"
    assert len(exc_all.value.attempts) == 2
    assert state["rent_calls"] == 0

    # 4) Card #1 & Card #2 BOTH fail + auto_rent=True + balance $0.50 -> raises insufficient_balance cleanly
    state["balance"] = 0.5
    with pytest.raises(TextVerifiedError) as exc_poor:
        sender.send_sms("244444", "Send as-is", auto_rent=True)
    assert exc_poor.value.code == "insufficient_balance"
    assert len(exc_poor.value.attempts) == 2
    assert state["rent_calls"] == 0

    # 5) Card #1 & Card #2 BOTH fail deterministically + auto_rent=True + balance $2.50 -> rents Card #3 & succeeds!
    state["balance"] = 2.5
    res_new = sender.send_sms("244444", "Send as-is", auto_rent=True)
    assert res_new.reservation_id == "ren-3"
    assert res_new.sender_number == "4155550103"
    assert res_new.rented_new is True
    assert "确证不可用" in res_new.rent_reason
    assert state["rent_calls"] == 1
    assert [(a.reservation_id, a.ok, a.rented_new) for a in res_new.attempts] == [
        ("ren-1", False, False),
        ("ren-2", False, False),
        ("ren-3", True, True),
    ]


def test_textverified_deterministic_auto_rent_pauses_on_uncertainty_and_excludes_cards():
    """Never spends $2.00 on uncertain 5xx / unknown errors / non-US targets; allows trying unknown numbers on owned cards."""
    cfg = {
        "cards": [
            {"id": "ren-1", "serviceName": "googlesend", "state": "nonrenewableActive", "number": "2025550101"},
            {"id": "ren-2", "serviceName": "googlesend", "state": "nonrenewableActive", "number": "2025550102"},
        ],
        "send_mode": "ok",
        "rent_calls": 0,
        "sent_history": [],
    }

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/pub/v2/auth":
            return httpx.Response(200, json={"token": "tok-d", "expiresAt": "2099-01-01T00:00:00Z"})
        if req.url.path == "/api/pub/v2/account/me":
            return httpx.Response(200, json={"username": "u@example.com", "currentBalance": 10.0})
        if req.url.path == "/api/pub/v2/reservations/rental/nonrenewable" and req.method == "GET":
            return httpx.Response(200, json={"data": list(cfg["cards"]), "hasNext": False})
        if req.url.path == "/api/pub/v2/reservations/rental" and req.method == "POST":
            cfg["rent_calls"] += 1
            return httpx.Response(201, json={"href": "/api/pub/v2/sales/sale-new"})
        if req.url.path == "/api/pub/v2/sales/sale-new":
            return httpx.Response(
                200,
                json={"id": "sale-new", "state": "succeeded", "reservations": [{"id": "ren-new", "number": "4155550199"}]},
            )
        if req.url.path == "/api/pub/v2/sms/send":
            body = json.loads(req.content.decode("utf-8"))
            cfg["sent_history"].append((body["reservationId"], body["sendTo"]))
            mode = cfg["send_mode"]
            if mode == "target_rejected":
                return httpx.Response(400, json={"errorDescription": "Invalid sendTo destination country"})
            if mode == "server_500":
                return httpx.Response(500, json={"errorDescription": "Internal Server Error"})
            if mode == "vague_400":
                return httpx.Response(400, json={"errorDescription": "Bad Request"})
            return httpx.Response(200, json={"ok": True})
        raise AssertionError(f"Unexpected {req.method} {req.url.path}")

    sender = TextVerifiedSender(
        TextVerifiedConfig(api_key="k", api_username="u@example.com"),
        transport=httpx.MockTransport(handler),
        sleep_fn=lambda _: None,
    )

    # A) Unknown new shortcode (334455) is NOT blocked when active cards exist -> succeeds directly with warning
    res_new_short = sender.send_sms("334455", "Send as-is", auto_rent=True)
    assert res_new_short.send_to == "334455"
    assert res_new_short.reservation_id == "ren-1"
    assert "334455" in res_new_short.target_warning
    assert cfg["rent_calls"] == 0

    # B) Platform rejects target number -> stops immediately after card #1, NEVER tries card #2 or buys new card!
    cfg["send_mode"] = "target_rejected"
    cfg["sent_history"].clear()
    with pytest.raises(TextVerifiedError) as exc_target:
        sender.send_sms("+32460252344", "Send as-is", auto_rent=True)
    assert exc_target.value.code == "target_rejected"
    assert cfg["sent_history"] == [("ren-1", "32460252344")]
    assert cfg["rent_calls"] == 0

    # C1) Platform 500 error on all cards -> UNCERTAIN, pauses for human instead of blindly spending $2.00!
    cfg["send_mode"] = "server_500"
    with pytest.raises(TextVerifiedError) as exc_500:
        sender.send_sms("244444", "Send as-is", auto_rent=True)
    assert exc_500.value.code == "uncertain_auto_rent"
    assert "暂停自动买卡" in exc_500.value.message
    assert cfg["rent_calls"] == 0

    # C2) Vague HTTP 400 "Bad Request" (doesn't prove card is dead) -> ALSO pauses for human, 0 cards bought!
    cfg["send_mode"] = "vague_400"
    with pytest.raises(TextVerifiedError) as exc_400:
        sender.send_sms("244444", "Send as-is", auto_rent=True)
    assert exc_400.value.code == "uncertain_auto_rent"
    assert cfg["rent_calls"] == 0

    # D) 0 active cards + non-US Belgium target -> pauses for human instead of spending $2.00 on US card!
    cfg["send_mode"] = "ok"
    saved_cards = list(cfg["cards"])
    cfg["cards"] = []
    with pytest.raises(TextVerifiedError) as exc_non_us_buy:
        sender.send_sms("+32460252344", "Send as-is", auto_rent=True)
    assert exc_non_us_buy.value.code == "uncertain_auto_rent"
    assert "暂停自动买卡" in exc_non_us_buy.value.message
    assert cfg["rent_calls"] == 0

    # E) Exclude a Google-blocked card by phone number -> skips ren-1 and uses ren-2; excluding both deterministically buys ren-new!
    cfg["cards"] = saved_cards
    res_skip1 = sender.send_sms("244444", "Send as-is", exclude_reservation_ids=["2025550101"], auto_rent=True)
    assert res_skip1.reservation_id == "ren-2"
    assert res_skip1.rented_new is False
    assert cfg["rent_calls"] == 0

    res_skip_all = sender.send_sms(
        "244444",
        "Send as-is",
        exclude_reservation_ids=["2025550101", "ren-2"],
        auto_rent=True,
    )
    assert res_skip_all.reservation_id == "ren-new"
    assert res_skip_all.rented_new is True
    assert "被人工排除" in res_skip_all.rent_reason
    assert cfg["rent_calls"] == 1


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
# 5. Profile -> short link -> parsed SMS composition tests
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# 6. Unified Check-in Web Service (gemini.easyeverything.cn), KeyStore & Contact QQ
# ---------------------------------------------------------------------------

def _wait_task_done(
    client: TestClient,
    task_id: str,
    timeout_sec: float = 4.0,
    *,
    store: CheckinKeyStore | None = None,
    access_key: str = "",
):
    deadline = time.monotonic() + timeout_sec
    last = None
    while time.monotonic() < deadline:
        resp = client.get(f"/api/tasks/{task_id}")
        if resp.status_code == 200:
            last = resp.json()
            if last.get("state") in ("success", "failed"):
                if store is None or not access_key:
                    return last
                info = store.inspect_key(access_key)
                if info is not None and info.get("status") != "running":
                    return last
        time.sleep(0.03)
    return last


def test_checkin_key_store_isolation_queue_and_contact_qq(tmp_path: Path):
    login_store = KeyStore(db_path=tmp_path / "login.db", audit_log=_null_logger("t_login"))
    checkin_store = CheckinKeyStore(db_path=tmp_path / "checkin.db", audit_log=_null_logger("t_checkin"))

    gv_key = login_store.create_keys(count=1, note="主站")[0]
    gm1, gm2, gm3 = checkin_store.create_keys(count=3, max_attempts=2, note="验证")
    assert gv_key.startswith("GV-")
    assert gm1.startswith(f"{DEFAULT_CHECKIN_KEY_PREFIX}-")

    # Cross-DB key isolation
    with pytest.raises(KeyRejectedError):
        checkin_store.acquire_for_task(gv_key, "a@gmail.com", "t0")
    with pytest.raises(KeyRejectedError):
        checkin_store.query_progress(gv_key, "a@gmail.com")

    # FIFO pending queue + contact_qq persistence + entry_mode recording
    checkin_store.acquire_for_task(gm1, "first@gmail.com", "t1", password="p1", contact_qq="123456789")
    assert checkin_store.finish_task(gm1, "t1", success=True, message="ok") == "succeeded"
    checkin_store.acquire_for_task(gm2, "second@gmail.com", "t2", password="p2")
    assert checkin_store.finish_task(gm2, "t2", success=True, message="ok", error_tag="qr_verify") == "succeeded"

    pending = checkin_store.list_pending()
    assert [r["access_key"] for r in pending] == [gm1, gm2]
    assert pending[0]["contact_qq"] == "123456789"
    assert pending[0]["entry_mode"] == "logged_in"
    assert pending[1]["contact_qq"] == ""
    assert pending[1]["entry_mode"] == "qr_verify"

    # Duplicate login on same succeeded account guides user to progress tab
    with pytest.raises(KeyRejectedError) as exc_same:
        checkin_store.acquire_for_task(gm1, "first@gmail.com", "t-dup", password="p1")
    assert "查询进度" in exc_same.value.detail

    # set_review_status removes item from pending queue; unknown statuses fail closed
    updated = checkin_store.set_review_status(gm1, "通过", "已处理完成")
    assert updated["review_status"] == "approved"
    assert [r["access_key"] for r in checkin_store.list_pending()] == [gm2]
    assert normalize_review_status("未知自定义状态") == "custom"
    with pytest.raises(ValueError):
        checkin_store.set_review_status(gm2, "unknown_state")

    # reset_key clears review fields, entry_mode and contact_qq
    checkin_store.acquire_for_task(gm3, "third@gmail.com", "t3", password="p3", contact_qq="888888")
    checkin_store.finish_task(gm3, "t3", success=False, message="密码错误")
    assert checkin_store.inspect_key(gm3)["contact_qq"] == "888888"
    reset = checkin_store.reset_key(gm3)
    assert reset["status"] == "unused"
    assert reset["contact_qq"] == ""
    assert reset["entry_mode"] == ""
    assert reset["review_status"] == ""


def test_checkin_web_login_progress_contact_qq_and_html_guard(tmp_path: Path):
    db_path = tmp_path / "web_checkin.db"
    store = CheckinKeyStore(db_path=db_path, audit_log=_null_logger("t_web_checkin"))
    k_qq, k_no_qq, k_unused = store.create_keys(count=3, max_attempts=2, note="保密内部备注")

    def fake_runner(**kwargs):
        ctrl = kwargs["controller"]
        ctrl.set_state("running", "正在验证...")
        return GoogleLoginResult(True, "登录成功", kwargs["profile_base_dir"])

    mgr = create_checkin_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="",
        task_runner=fake_runner,
        heartbeat_timeout_sec=0.0,
    )
    app = create_checkin_app(mgr, rate_limit_enabled=False)

    # Static HTML guardrails: verification positioning, optional QQ + post-submit QQ forms, ZERO internal/checkin jargon
    html = STATIC_INDEX_PATH.read_text(encoding="utf-8")
    assert "Google 账号验证" in html
    assert "提交验证" in html
    assert "开始验证" in html
    assert "查询进度" in html
    assert 'id="success-qq-form"' in html
    assert 'id="progress-qq-form"' in html
    assert SUPPORT_QQ in html
    assert "https://t.me/+mrixspZCP4c4YzVl" in html
    assert "1.6x" in html and "2.2x" in html
    qq_line = next(line for line in html.splitlines() if 'id="contact-qq"' in line)
    assert "required" not in qq_line
    totp_line = next(line for line in html.splitlines() if 'id="totp"' in line)
    assert "required" not in totp_line
    assert "有 2FA 必须填写" in html
    assert "正常谷歌登录弹验证" in html
    assert "反重力弹扫码验证" in html
    assert 'id="issue-custom"' in html
    assert 'id="progress-meta"' in html
    assert 'id="progress-expect-box"' in html
    assert "排队与等待说明" in html
    assert 'LAST_CRED_KEY = "gcheckin_last_cred"' in html
    assert "prefillProgressInputs()" in html
    assert "PROGRESS_COOLDOWN_MS" in html
    assert "progressInFlight" in html
    for forbidden in (
        "美区代理",
        "英文登录",
        "TextVerified",
        "短链解析",
        "保存账号会话",
        "账号登记",
        "登录登记未通过",
        "强制扫码等明确无法通过",
        "登记",
        "恕不退款",
        "退款",
    ):
        assert forbidden not in html

    with TestClient(app) as client:
        assert client.get("/").status_code == 200

        # Unused progress query
        r_unused = client.post("/api/progress", json={"access_key": k_unused, "email": "u@gmail.com"})
        assert r_unused.status_code == 200
        assert r_unused.json()["stage"] == "not_registered"

        # Submit WITH optional contact_qq + issue_desc -> persisted across tables & surfaced safely in progress/ops
        r1 = client.post(
            "/api/tasks",
            json={
                "access_key": k_qq,
                "email": "Buyer@Gmail.com",
                "password": "secret-pw",
                "totp_secret": "JBSWY3DPEHPK3PXP",
                "contact_qq": "  987654321  ",
                "issue_desc": "反重力弹扫码验证",
            },
        )
        assert r1.status_code == 200
        snap1 = _wait_task_done(client, r1.json()["task_id"], store=store, access_key=k_qq)
        assert snap1["state"] == "success"
        assert snap1["entry_mode"] == "logged_in"
        assert f"当前共 {QUEUE_DISPLAY_BASE + 1} 人排队" in snap1["message"]
        assert "12 小时内一定会有结果" in snap1["message"]

        info1 = store.inspect_key(k_qq)
        assert info1["contact_qq"] == "987654321"
        assert info1["entry_mode"] == "logged_in"
        assert info1["issue_desc"] == "反重力弹扫码验证"
        assert info1["logs"][0]["contact_qq"] == "987654321"
        assert info1["logs"][0]["issue_desc"] == "反重力弹扫码验证"
        sub1 = store.list_submissions(5, access_key=k_qq)[0]
        assert sub1["contact_qq"] == "987654321"
        assert sub1["issue_desc"] == "反重力弹扫码验证"

        p1 = client.post("/api/progress", json={"access_key": k_qq, "email": "buyer@gmail.com"}).json()
        assert p1["stage"] == "pending"
        assert p1["has_contact_qq"] is True
        assert p1["issue_desc"] == "反重力弹扫码验证"
        assert p1["queue_count"] == QUEUE_DISPLAY_BASE + 1
        assert p1["message"] == snap1["message"]
        assert "987654321" not in json.dumps(p1, ensure_ascii=False)
        for sensitive in ("password", "totp_secret", "submitted_phones", "profile_dir", "client_ip", "note", "contact_qq"):
            assert sensitive not in p1

        # Submit WITHOUT contact_qq -> also succeeds cleanly, queue count increments by 1
        r2 = client.post(
            "/api/tasks",
            json={"access_key": k_no_qq, "email": "buyer2@gmail.com", "password": "pw2"},
        )
        assert r2.status_code == 200
        snap2 = _wait_task_done(client, r2.json()["task_id"], store=store, access_key=k_no_qq)
        assert snap2["state"] == "success"
        assert f"当前共 {QUEUE_DISPLAY_BASE + 2} 人排队" in snap2["message"]
        assert store.inspect_key(k_no_qq)["contact_qq"] == ""
        p2 = client.post("/api/progress", json={"access_key": k_no_qq, "email": "buyer2@gmail.com"}).json()
        assert p2["has_contact_qq"] is False

        # Wrong email rejected 403 without leaking bound_email
        r_wrong = client.post("/api/progress", json={"access_key": k_qq, "email": "intruder@gmail.com"})
        assert r_wrong.status_code == 403
        assert "buyer@gmail.com" not in r_wrong.json()["detail"]

        # Direct SQLite manual review updates work across Chinese/English aliases
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute("UPDATE access_keys SET review_status = '通过', review_message = '' WHERE access_key = ?", (k_qq,))
            conn.commit()
        finally:
            conn.close()
        p_done = client.post("/api/progress", json={"access_key": k_qq, "email": "buyer@gmail.com"}).json()
        assert p_done["stage"] == "approved"
        assert "已处理通过" in p_done["message"]

        # Bad-key rate limit -> 429 after 10 misses
        for _ in range(10):
            assert client.post("/api/progress", json={"access_key": "GM-NOPE-0000-0000", "email": "x@gmail.com"}).status_code == 403
        assert client.post("/api/progress", json={"access_key": "GM-NOPE-0000-0000", "email": "x@gmail.com"}).status_code == 429


def test_verify_handoff_no_red_flash_and_real_failures_rejected(tmp_path: Path):
    """Handoff error_tags (e.g. qr_verify) enter queue smoothly without red flash; real failures stay failed."""
    db_path = tmp_path / "handoff.db"
    store = CheckinKeyStore(db_path=db_path, audit_log=_null_logger("t_handoff"))
    k_qr, k_pw, k_disabled = store.create_keys(count=3, max_attempts=3)

    scenario_by_email = {
        "qr@gmail.com": ("qr_verify", "Google 强制要求使用手机扫描二维码验证，请提交给售后处理"),
        "badpw@gmail.com": ("wrong_password", "密码错误，请确认后重新提交"),
        "banned@gmail.com": ("account_disabled", "该 Google 账号已被停用或封禁，无法办理"),
    }

    def fake_login_engine(email: str, password: str, controller, profile_base_dir: str, **_kwargs):
        tag, msg = scenario_by_email[email.lower()]
        controller.set_state("running", "正在核验账号凭据...")
        # Mirrors tools/google_login/login.py _fail_with_shot(): sets failed BEFORE returning GoogleLoginResult
        controller.set_state("failed", msg, screenshot_path="/tmp/fake.png")
        return GoogleLoginResult(False, msg, profile_base_dir, "/tmp/fake.png", error_tag=tag)

    mgr = create_checkin_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="",
        task_runner=fake_login_engine,
        heartbeat_timeout_sec=0.0,
    )
    app = create_checkin_app(mgr, rate_limit_enabled=False)

    with TestClient(app) as client:
        # 1) qr_verify -> promoted to accepted queue handoff, ZERO premature failed event
        r_qr = client.post(
            "/api/tasks",
            json={"access_key": k_qr, "email": "qr@gmail.com", "password": "good-pw"},
        )
        assert r_qr.status_code == 200
        snap_qr = _wait_task_done(client, r_qr.json()["task_id"], store=store, access_key=k_qr)
        assert snap_qr["state"] == "success"
        assert snap_qr["entry_mode"] == "qr_verify"
        assert "error_tag" not in snap_qr
        assert f"当前共 {QUEUE_DISPLAY_BASE + 1} 人排队" in snap_qr["message"]

        info_qr = store.inspect_key(k_qr)
        assert info_qr["status"] == "succeeded"
        assert info_qr["review_status"] == "pending"
        assert info_qr["entry_mode"] == "qr_verify"
        events = json.loads(info_qr["logs"][0]["events_json"] or "[]")
        assert all(ev.get("state") != "failed" for ev in events), f"Premature failed event leaked: {events}"

        # 2) wrong_password -> remains failed, NOT queued
        r_pw = client.post(
            "/api/tasks",
            json={"access_key": k_pw, "email": "badpw@gmail.com", "password": "wrong"},
        )
        assert r_pw.status_code == 200
        snap_pw = _wait_task_done(client, r_pw.json()["task_id"], store=store, access_key=k_pw)
        assert snap_pw["state"] == "failed"
        assert snap_pw["error_tag"] == "wrong_password"
        assert "entry_mode" not in snap_pw
        assert store.inspect_key(k_pw)["status"] != "succeeded"

        # 3) account_disabled -> remains failed with explicit error_tag, NOT queued
        r_ban = client.post(
            "/api/tasks",
            json={"access_key": k_disabled, "email": "banned@gmail.com", "password": "pw"},
        )
        assert r_ban.status_code == 200
        snap_ban = _wait_task_done(client, r_ban.json()["task_id"], store=store, access_key=k_disabled)
        assert snap_ban["state"] == "failed"
        assert snap_ban["error_tag"] == "account_disabled"
        assert [r["access_key"] for r in store.list_pending()] == [k_qr]


def test_contact_qq_bind_update_find_and_fail_closed(tmp_path: Path):
    """POST /api/contact_qq validates ownership strictly, updates DB & logs, and never leaks QQ in progress."""
    store = CheckinKeyStore(db_path=tmp_path / "qq.db", audit_log=_null_logger("t_qq"))
    k_main, k_unused = store.create_keys(count=2, max_attempts=3)

    def fake_runner(**kwargs):
        return GoogleLoginResult(False, "触发扫码验证", kwargs["profile_base_dir"], error_tag="qr_verify")

    mgr = create_checkin_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="",
        task_runner=fake_runner,
        heartbeat_timeout_sec=0.0,
    )
    app = create_checkin_app(mgr, rate_limit_enabled=False)

    with TestClient(app) as client:
        # Unbound/unused key cannot be polluted via /api/contact_qq
        r_unbound = client.post(
            "/api/contact_qq",
            json={"access_key": k_unused, "email": "any@gmail.com", "contact_qq": "12345678"},
        )
        assert r_unbound.status_code == 400

        # Submit without QQ -> progress reports has_contact_qq=False
        r_task = client.post(
            "/api/tasks",
            json={"access_key": k_main, "email": "NoQQ@Gmail.com", "password": "pw"},
        )
        assert r_task.status_code == 200
        _wait_task_done(client, r_task.json()["task_id"], store=store, access_key=k_main)

        p_before = client.post("/api/progress", json={"access_key": k_main, "email": "noqq@gmail.com"}).json()
        assert p_before["stage"] == "pending"
        assert p_before["has_contact_qq"] is False

        # Short QQ -> 400; wrong email -> 403 without leaking bound email; unknown key -> 403
        assert (
            client.post(
                "/api/contact_qq",
                json={"access_key": k_main, "email": "noqq@gmail.com", "contact_qq": "123"},
            ).status_code
            == 400
        )
        r_mismatch = client.post(
            "/api/contact_qq",
            json={"access_key": k_main, "email": "other@gmail.com", "contact_qq": "2233445566"},
        )
        assert r_mismatch.status_code == 403
        assert "noqq@gmail.com" not in r_mismatch.json()["detail"]
        assert (
            client.post(
                "/api/contact_qq",
                json={"access_key": "GM-MISSING-0000", "email": "noqq@gmail.com", "contact_qq": "2233445566"},
            ).status_code
            == 403
        )

        # Valid bind -> updates access_keys & latest verify_logs, find_by_qq works, progress hides raw QQ
        r_bind = client.post(
            "/api/contact_qq",
            json={"access_key": k_main, "email": "noqq@gmail.com", "contact_qq": "  2233445566  "},
        )
        assert r_bind.status_code == 200
        assert r_bind.json()["ok"] is True
        assert r_bind.json()["has_contact_qq"] is True

        info = store.inspect_key(k_main)
        assert info["contact_qq"] == "2233445566"
        assert info["logs"][0]["contact_qq"] == "2233445566"

        p_after = client.post("/api/progress", json={"access_key": k_main, "email": "noqq@gmail.com"}).json()
        assert p_after["has_contact_qq"] is True
        assert "2233445566" not in json.dumps(p_after, ensure_ascii=False)

        # Update to a new QQ -> find_by_qq reflects updated value only
        r_upd = client.post(
            "/api/contact_qq",
            json={"access_key": k_main, "email": "noqq@gmail.com", "contact_qq": "9988776655"},
        )
        assert r_upd.status_code == 200
        found_new = store.find_by_qq("9988776655")
        assert len(found_new) == 1 and found_new[0]["access_key"] == k_main
        assert store.find_by_qq("2233445566") == []


def test_ip_rate_limit_middleware_isolates_per_ip_and_buckets(tmp_path: Path, monkeypatch):
    """Per-IP sliding-window middleware throttles abusive IPs cleanly and deduplicates repeated warning logs."""
    store = CheckinKeyStore(db_path=tmp_path / "rl.db", audit_log=_null_logger("t_rl"))
    k1 = store.create_keys(count=1)[0]
    mgr = create_checkin_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="",
        heartbeat_timeout_sec=0.0,
    )
    app = create_checkin_app(
        mgr,
        rate_limit_enabled=True,
        write_limit_per_min=3,
        general_limit_per_min=5,
        log_cooldown_sec=30.0,
    )

    logged_warnings: list[str] = []
    import tools.google_qr_sms.web_server as qr_web

    monkeypatch.setattr(qr_web.checkin_audit_logger, "warning", lambda msg, *a, **k: logged_warnings.append(str(msg)))

    def _with_peer(inner_app, peer_host: str):
        async def _asgi(scope, receive, send):
            if scope.get("type") == "http":
                scope = dict(scope, client=(peer_host, 50000))
            await inner_app(scope, receive, send)

        return _asgi

    # Behind loopback reverse proxy (frpc/Nginx), X-Real-IP isolates per-client buckets
    with TestClient(_with_peer(app, "127.0.0.1")) as client:
        ip_a = {"X-Real-IP": "198.51.100.10"}
        ip_b = {"X-Real-IP": "198.51.100.11"}

        # Write bucket for IP A: 3 allowed, next 5 blocked with 429 + Retry-After, but ONLY 1 warning logged
        for _ in range(3):
            r = client.post("/api/progress", json={"access_key": k1, "email": "a@gmail.com"}, headers=ip_a)
            assert r.status_code == 200
        for _ in range(5):
            r_blocked = client.post("/api/progress", json={"access_key": k1, "email": "a@gmail.com"}, headers=ip_a)
            assert r_blocked.status_code == 429
            assert int(r_blocked.headers.get("Retry-After", "0")) >= 1
            assert "过于频繁" in r_blocked.json()["detail"]

        ip_a_write_logs = [m for m in logged_warnings if "198.51.100.10" in m and "/api/progress" in m]
        assert len(ip_a_write_logs) == 1, f"Expected 1 deduplicated warning, got {ip_a_write_logs}"

        # General bucket for IP A is separate from write bucket: 5 GET / allowed, 6th blocked
        for _ in range(5):
            assert client.get("/", headers=ip_a).status_code == 200
        assert client.get("/", headers=ip_a).status_code == 429

        # Different IP B is completely unaffected (isolated per-IP bucket)
        r_other = client.post("/api/progress", json={"access_key": k1, "email": "a@gmail.com"}, headers=ip_b)
        assert r_other.status_code == 200

    # Direct non-loopback peer cannot spoof X-Real-IP to bypass its own IP rate limit
    with TestClient(_with_peer(app, "203.0.113.5")) as direct_client:
        for i in range(3):
            r = direct_client.post(
                "/api/progress",
                json={"access_key": k1, "email": "a@gmail.com"},
                headers={"X-Real-IP": f"10.0.0.{i + 1}"},
            )
            assert r.status_code == 200
        r_spoof = direct_client.post(
            "/api/progress",
            json={"access_key": k1, "email": "a@gmail.com"},
            headers={"X-Real-IP": "10.0.0.99"},
        )
        assert r_spoof.status_code == 429

    # Direct unit test of _IpRateLimiter log suppression count after cooldown elapses
    fake_now = [1000.0]
    monkeypatch.setattr(qr_web.time, "monotonic", lambda: fake_now[0])
    limiter = _IpRateLimiter(window_sec=60.0, write_limit=2, general_limit=5, log_cooldown_sec=30.0)
    assert limiter.allow("1.2.3.4", is_write=True) == (True, 0, False, 0)
    assert limiter.allow("1.2.3.4", is_write=True) == (True, 0, False, 0)
    # 1st reject -> logs immediately with 0 suppressed
    ok, retry, should_log, suppressed = limiter.allow("1.2.3.4", is_write=True)
    assert (ok, should_log, suppressed) == (False, True, 0) and retry >= 1
    # Next 4 rejects inside 30s -> blocked silently without log spam
    for _ in range(4):
        fake_now[0] += 1.0
        ok, _retry, should_log, suppressed = limiter.allow("1.2.3.4", is_write=True)
        assert (ok, should_log, suppressed) == (False, False, 0)
    # After 30s cooldown -> logs once summarizing 4 suppressed rejections
    fake_now[0] += 30.0
    ok, _retry, should_log, suppressed = limiter.allow("1.2.3.4", is_write=True)
    assert (ok, should_log, suppressed) == (False, True, 4)


# ---------------------------------------------------------------------------
# 7. Offline real-Chrome Playwright end-to-end tests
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
