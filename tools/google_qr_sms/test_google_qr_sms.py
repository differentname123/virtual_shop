"""Self-contained unit, contract & offline end-to-end tests for ``tools.google_qr_sms``."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
from pathlib import Path
import sqlite3
import time

# 隔离单元测试日志，严禁将模拟测试单写入线上 logs/ 生产留痕账本
os.environ.setdefault("VIRTUAL_SHOP_LOG_DIR", "-")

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
    CardAttempt,
    SmsDispatchResult,
    TextVerifiedConfig,
    TextVerifiedError,
    TextVerifiedSender,
    append_jsonl_record,
    load_textverified_config,
)
from tools.google_qr_sms.run import (
    _preflight_card_retry,
    load_google_rejected_cards,
    record_google_rejected_card,
    run_once,
)
from tools.google_qr_sms.web_server import (
    STATIC_ADMIN_PATH,
    STATIC_INDEX_PATH,
    _IpRateLimiter,
    create_checkin_app,
    create_checkin_task_manager,
    create_local_admin_app,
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


def test_structured_jsonl_audit_logs_for_sms_sender_and_run_once(tmp_path: Path):
    """Verifies causal telemetry JSONL persistence for both TextVerifiedSender and run.run_once (success + failure + rotation)."""
    # 1) TextVerifiedSender writes structured SMS audit JSONL (never leaks api_key)
    sms_log = tmp_path / "textverified_sms.jsonl"

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/pub/v2/auth":
            return httpx.Response(200, json={"token": "tok-log", "expiresAt": "2099-01-01T00:00:00Z"})
        if req.url.path == "/api/pub/v2/reservations/rental/nonrenewable":
            return httpx.Response(
                200,
                json={"data": [{"id": "ren-707", "serviceName": "googlesend", "state": "nonrenewableActive", "number": "7073541663"}]},
            )
        if req.url.path == "/api/pub/v2/sms/send":
            body = json.loads(req.content.decode("utf-8"))
            if body["sendTo"] == "96831":
                return httpx.Response(200, json={"ok": True})
            return httpx.Response(400, json={"errorDescription": "Invalid sendTo destination"})
        raise AssertionError(f"Unexpected {req.url.path}")

    sender = TextVerifiedSender(
        TextVerifiedConfig(api_key="SUPER_SECRET_API_KEY", api_username="u@example.com"),
        transport=httpx.MockTransport(handler),
        audit_log_path=sms_log,
    )
    sender.send_sms("96831", "原样发送此消息。(abc)", auto_rent=False)
    with pytest.raises(TextVerifiedError):
        sender.send_sms("+32460252344", "原样发送此消息。(xyz)", auto_rent=False)

    raw_sms_text = sms_log.read_text(encoding="utf-8")
    assert "SUPER_SECRET_API_KEY" not in raw_sms_text
    sms_rows = [json.loads(line) for line in raw_sms_text.splitlines() if line.strip()]
    assert len(sms_rows) == 2
    assert sms_rows[0]["ok"] is True and sms_rows[0]["send_to"] == "96831" and sms_rows[0]["sender_number"] == "7073541663"
    assert sms_rows[1]["ok"] is False and sms_rows[1]["error_code"] == "target_rejected"

    # 2) run.run_once Mode 1 (profile_dir) + Mode 2 (short_url failure) persist full multi-variable causal records
    run_log = tmp_path / "google_qr_sms_runs.jsonl"

    def fake_probe(pdir, **kw):
        trace = kw.get("trace_out")
        if trace is not None:
            trace["desktop_url_trace"] = [
                {"ts": "2026-12-28T10:48:35+08:00", "t_sec": 3.0, "path": "/v3/signin/challenge/iap/qrcode"},
                {"ts": "2026-12-28T10:49:16+08:00", "t_sec": 44.0, "path": "/uplevelingstep/spinner"},
                {"ts": "2026-12-28T10:49:27+08:00", "t_sec": 55.0, "path": "/gemini-code-assist/auth/auth_success_gemini"},
            ]
            trace["desktop_verified"] = True
            trace["desktop_disabled"] = False
            trace["desktop_spinner_t_sec"] = 44.0
            trace["desktop_verified_t_sec"] = 55.0
            trace["post_checks"] = [{"attempt": 1, "ts": "2026-12-28T10:49:29+08:00", "t_sec": 57.0, "api_state": "ok", "detail": ""}]
        cb = kw.get("on_qr_ready")
        assert cb is not None
        assert cb({"short_url": "https://g.co/verify/LogTest1"}) is True
        return {
            "ok": True,
            "status": "already_verified",
            "logged_in": True,
            "email": "test_causal@gmail.com",
            "short_url": "https://g.co/verify/LogTest1",
            "qr_url": "",
            "validation_url": "",
            "qr_image": "",
            "screenshot": "",
            "message": "ok",
        }

    def fake_extract(url, **kw):
        res = ExtractResult(
            recipient="244444",
            body="原样发送此消息。(TEST123)",
            source="sms_uri",
            input_url=url,
            final_url="https://accounts.google.com/devicephoneverification/success",
            keep_alive_state="verified",
        )
        if kw.get("on_extracted"):
            kw["on_extracted"](res)
        return res

    def fake_send(recipient, body, **_kw):
        return SmsDispatchResult(
            reservation_id="ren-707",
            sender_number="7073541663",
            send_to="244444",
            recipient_raw=recipient,
            body=body,
            target_kind="us_shortcode",
            rented_new=False,
            attempts=(CardAttempt("ren-707", "7073541663", True),),
        )

    ok1, rec1 = run_once(
        profile_dir=str(tmp_path / "prof"),
        executor="textverified",
        proxy="http://127.0.0.1:7891",
        send_sms=True,
        auto_rent=False,
        run_log_path=run_log,
        _probe_fn=fake_probe,
        _extract_fn=fake_extract,
        _send_fn=fake_send,
    )
    assert ok1 is True and rec1["final_ok"] is True

    # Mode 2 failure case (SMS send error) still persists causal record cleanly
    def fake_send_fail(*_a, **_kw):
        raise TextVerifiedError("insufficient_balance", "余额不足", attempts=(CardAttempt("ren-707", "7073541663", False, error_code="card_unavailable", detail="limit"),))

    ok2, rec2 = run_once(
        short_url="https://g.co/verify/FailCase2",
        executor="textverified",
        proxy="http://127.0.0.1:7891",
        send_sms=True,
        run_log_path=run_log,
        _extract_fn=fake_extract,
        _send_fn=fake_send_fail,
    )
    assert ok2 is False and rec2["final_status"] == "sms_error"

    run_rows = [json.loads(line) for line in run_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(run_rows) == 2
    r_ok, r_fail = run_rows
    assert r_ok["mode"] == "profile_dir"
    assert r_ok["email"] == "test_causal@gmail.com"
    assert r_ok["desktop_kept_alive"] is True
    assert r_ok["send_to"] == "244444" and r_ok["sender_number"] == "7073541663"
    assert r_ok["mobile_keep_alive_state"] == "verified"
    assert r_ok["desktop_verified"] is True
    assert len(r_ok["desktop_url_trace"]) == 3
    assert r_ok["post_checks"][0]["api_state"] == "ok"
    assert "desktop_spinner" in r_ok["timings_sec"] and "sms_sent" in r_ok["timings_sec"]
    assert r_fail["mode"] == "short_url" and r_fail["error_code"] == "insufficient_balance" and len(r_fail["card_attempts"]) == 1

    # 3) Bounded rotation test on append_jsonl_record
    rot_log = tmp_path / "rot.jsonl"
    assert append_jsonl_record(rot_log, {"i": 1, "pad": "x" * 120}, max_bytes=100, respect_disable_env=False) is True
    assert append_jsonl_record(rot_log, {"i": 2}, max_bytes=100, respect_disable_env=False) is True
    assert rot_log.with_name("rot.jsonl.1").is_file()
    assert json.loads(rot_log.read_text(encoding="utf-8").strip())["i"] == 2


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
    assert "有 2FA 必填完整密钥" in html
    assert "正常谷歌登录弹验证" in html
    assert "反重力弹扫码验证" in html
    assert 'id="issue-custom"' in html
    assert 'id="progress-meta"' in html
    assert 'id="progress-expect-box"' in html
    assert "处理说明（无需反复刷新）" in html
    assert "verified_disabled" in html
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
        "排队处理中",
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
        assert f"当前前方约 {QUEUE_DISPLAY_BASE + 1} 单" in snap1["message"]
        assert "12 小时内必出结果" in snap1["message"]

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
        assert p1["stage"] == "processing"
        assert p1["badge"] == "处理中"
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
        assert f"当前前方约 {QUEUE_DISPLAY_BASE + 2} 单" in snap2["message"]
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
        assert f"当前前方约 {QUEUE_DISPLAY_BASE + 1} 单" in snap_qr["message"]

        info_qr = store.inspect_key(k_qr)
        assert info_qr["status"] == "succeeded"
        assert info_qr["review_status"] == "processing"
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
        assert p_before["stage"] == "processing"
        assert p_before["badge"] == "处理中"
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


def _sample_png_bytes() -> bytes:
    """Minimal valid 1x1 PNG bytes."""
    return base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
    )


def _sample_jpeg_bytes() -> bytes:
    """Minimal valid JPEG header/EOI payload recognized by detect_image_format."""
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


def test_local_admin_isolation_evidence_upload_and_customer_image_delivery(tmp_path: Path):
    """Local admin port is physically isolated from public app, rejects proxy headers, and manages proof images safely."""
    evidence_dir = tmp_path / "evidence"
    profiles_dir = tmp_path / "profiles"
    store = CheckinKeyStore(
        db_path=tmp_path / "evidence.db",
        evidence_dir=evidence_dir,
        profile_base_dir=str(profiles_dir),
        audit_log=_null_logger("t_evidence"),
    )
    k1, k2, k_unused = store.create_keys(count=3, max_attempts=3)

    u1_prof = profiles_dir / "user1_gmail_com"
    u1_prof.mkdir(parents=True, exist_ok=True)
    store.acquire_for_task(k1, "user1@gmail.com", "t1", password="p1", totp_secret="JBSWY3DPEHPK3PXP", contact_qq="10001")
    store.finish_task(k1, "t1", success=True, message="ok", profile_dir=str(u1_prof))
    store.acquire_for_task(k2, "user2@gmail.com", "t2", password="p2", contact_qq="10002")
    store.finish_task(k2, "t2", success=True, message="ok", error_tag="qr_verify")

    mgr = create_checkin_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="",
        heartbeat_timeout_sec=0.0,
    )
    public_app = create_checkin_app(mgr, rate_limit_enabled=False)
    admin_app = create_local_admin_app(store, allow_testclient=False)

    def _with_peer(inner_app, peer_host: str):
        async def _asgi(scope, receive, send):
            if scope.get("type") == "http":
                scope = dict(scope, client=(peer_host, 51234))
            await inner_app(scope, receive, send)

        return _asgi

    # 1) Static HTML guardrails for both public progress image rendering and local admin page
    public_html = STATIC_INDEX_PATH.read_text(encoding="utf-8")
    assert 'id="progress-evidence-wrap"' in public_html
    assert 'id="progress-evidence-img"' in public_html
    assert "/api/progress/image" in public_html
    assert "URL.createObjectURL" in public_html
    assert "revokeObjectURL" in public_html

    assert STATIC_ADMIN_PATH.is_file()
    admin_html = STATIC_ADMIN_PATH.read_text(encoding="utf-8")
    assert "/api/admin/orders" in admin_html
    assert "/api/admin/orders/update" in admin_html
    assert "Ctrl+V" in admin_html
    assert "clear_image" in admin_html
    assert "127.0.0.1" in admin_html
    assert "verified_disabled" in admin_html
    assert "排队处理中" not in admin_html
    assert "暂未通过" not in admin_html
    assert "申诉" not in admin_html
    assert 'id="filter-processing"' in admin_html
    assert 'id="order-detail-card"' in admin_html
    assert 'id="copy-bundle-btn"' in admin_html
    assert 'listFilter = "processing"' in admin_html

    # Legacy DB status 'pending' normalizes seamlessly into unified 'processing'
    assert normalize_review_status("") == "processing"
    assert normalize_review_status("pending") == "processing"
    assert normalize_review_status("已过验账号被封") == "verified_disabled"
    assert normalize_review_status("账号已停用") == "verified_disabled"

    # 2) Public app (:8089) exposes ZERO admin routes
    with TestClient(public_app) as pub_client:
        assert pub_client.get("/api/admin/orders").status_code == 404
        assert pub_client.get(f"/api/admin/orders/{k1}/image").status_code == 404
        assert (
            pub_client.post(
                "/api/admin/orders/update",
                json={"access_key": k1, "review_status": "rejected"},
            ).status_code
            == 404
        )

    # 3) Local admin app (:8090) rejects non-loopback peers AND any reverse-proxy forwarding headers
    with TestClient(_with_peer(admin_app, "203.0.113.5")) as remote_admin:
        assert remote_admin.get("/").status_code == 403
        assert remote_admin.get("/api/admin/orders").status_code == 403
        assert (
            remote_admin.post(
                "/api/admin/orders/update",
                json={"access_key": k1, "review_status": "rejected"},
            ).status_code
            == 403
        )

    with TestClient(_with_peer(admin_app, "127.0.0.1")) as local_admin:
        for hdr in (
            {"X-Forwarded-For": "203.0.113.5"},
            {"X-Real-IP": "203.0.113.5"},
            {"Forwarded": "for=203.0.113.5"},
        ):
            assert local_admin.get("/", headers=hdr).status_code == 403
            assert local_admin.get("/api/admin/orders", headers=hdr).status_code == 403

        # Clean direct loopback succeeds (no-store + includes full local creds & profile_dir for ALL orders)
        assert local_admin.get("/").status_code == 200
        orders_resp = local_admin.get("/api/admin/orders")
        assert orders_resp.status_code == 200
        assert "no-store" in orders_resp.headers.get("cache-control", "")
        orders = orders_resp.json()["orders"]
        assert {o["access_key"] for o in orders} == {k1, k2}
        assert all("review_image" not in o for o in orders)
        by_key = {o["access_key"]: o for o in orders}
        assert by_key[k1]["password"] == "p1"
        assert by_key[k1]["totp_secret"] == "JBSWY3DPEHPK3PXP"
        assert by_key[k1]["profile_dir"] == str(u1_prof)
        assert by_key[k1]["profile_dir_exists"] is True
        # Even qr_verify order without logged-in profile_dir still derives its exact local profile_dir path
        assert by_key[k2]["password"] == "p2"
        assert by_key[k2]["profile_dir"].endswith("user2_gmail_com")
        assert by_key[k2]["profile_dir_exists"] is False

        # Fail-closed validation: unused key, email mismatch, invalid image bytes, bad base64, invalid status
        assert (
            local_admin.post(
                "/api/admin/orders/update",
                json={"access_key": k_unused, "review_status": "rejected", "review_message": "x"},
            ).status_code
            == 400
        )
        assert (
            local_admin.post(
                "/api/admin/orders/update",
                json={"access_key": k1, "email": "wrong@gmail.com", "review_status": "rejected"},
            ).status_code
            == 400
        )
        fake_b64 = base64.b64encode(b"<script>alert(1)</script>").decode("ascii")
        assert (
            local_admin.post(
                "/api/admin/orders/update",
                json={
                    "access_key": k1,
                    "email": "user1@gmail.com",
                    "review_status": "rejected",
                    "image_base64": f"data:image/png;base64,{fake_b64}",
                },
            ).status_code
            == 400
        )
        assert (
            local_admin.post(
                "/api/admin/orders/update",
                json={"access_key": k1, "image_base64": "!!!not-base64!!!"},
            ).status_code
            == 400
        )
        assert (
            local_admin.post(
                "/api/admin/orders/update",
                json={"access_key": k1, "review_status": "totally_unknown"},
            ).status_code
            == 400
        )
        assert not evidence_dir.exists() or list(evidence_dir.iterdir()) == []

        # 4) Valid PNG upload with verified_disabled + EMPTY message -> automatic canonical fulfillment/no-refund copy!
        png_bytes = _sample_png_bytes()
        png_b64 = base64.b64encode(png_bytes).decode("ascii")
        r_save = local_admin.post(
            "/api/admin/orders/update",
            json={
                "access_key": k1,
                "email": "User1@Gmail.com",
                "review_status": "verified_disabled",
                "review_message": "",
                "image_base64": f"data:image/png;base64,{png_b64}",
            },
        )
        assert r_save.status_code == 200
        saved = r_save.json()
        assert saved["ok"] is True
        assert saved["order"]["review_status"] == "verified_disabled"
        assert saved["order"]["badge"] == "验证已通过 · 账号被封"
        assert "验证已为您完成通过" in saved["order"]["effective_message"]
        assert "属账号自身问题" in saved["order"]["effective_message"]
        assert "不予退款" in saved["order"]["effective_message"]
        assert "申诉" not in saved["order"]["effective_message"]
        assert saved["order"]["has_review_image"] is True

        # Automation-friendly status filtering on GET /api/admin/orders
        r_proc = local_admin.get("/api/admin/orders?status=processing")
        assert r_proc.status_code == 200
        assert [o["access_key"] for o in r_proc.json()["orders"]] == [k2]
        r_dis = local_admin.get("/api/admin/orders?status=verified_disabled")
        assert r_dis.status_code == 200
        assert [o["access_key"] for o in r_dis.json()["orders"]] == [k1]
        assert local_admin.get("/api/admin/orders?status=bogus").status_code == 400

        # Admin list strictly sorts newest-first by time regardless of review_status
        conn = sqlite3.connect(str(tmp_path / "evidence.db"))
        try:
            conn.execute("UPDATE access_keys SET registered_at = '2026-12-28T01:00:00+08:00' WHERE access_key = ?", (k2,))
            conn.execute("UPDATE access_keys SET registered_at = '2026-12-28T02:00:00+08:00' WHERE access_key = ?", (k1,))
            conn.commit()
        finally:
            conn.close()
        all_sorted = local_admin.get("/api/admin/orders").json()["orders"]
        assert [o["access_key"] for o in all_sorted] == [k1, k2]

        files_after_png = list(evidence_dir.iterdir())
        assert len(files_after_png) == 1 and files_after_png[0].suffix == ".png"

        # Admin preview returns exact PNG bytes
        r_admin_img = local_admin.get(f"/api/admin/orders/{k1}/image")
        assert r_admin_img.status_code == 200
        assert r_admin_img.headers["content-type"] == "image/png"
        assert r_admin_img.content == png_bytes

        # 5) Public progress query & strict ownership-checked image delivery
        with TestClient(public_app) as pub_client:
            p1 = pub_client.post("/api/progress", json={"access_key": k1, "email": "user1@gmail.com"})
            assert p1.status_code == 200
            p1_data = p1.json()
            assert p1_data["stage"] == "verified_disabled"
            assert p1_data["badge"] == "验证已通过 · 账号被封"
            assert "验证已为您完成通过" in p1_data["message"]
            assert "不予退款" in p1_data["message"]
            assert p1_data["has_review_image"] is True
            assert files_after_png[0].name not in json.dumps(p1_data, ensure_ascii=False)

            r_img = pub_client.post("/api/progress/image", json={"access_key": k1, "email": "user1@gmail.com"})
            assert r_img.status_code == 200
            assert r_img.headers["content-type"] == "image/png"
            assert "no-store" in r_img.headers.get("cache-control", "")
            assert r_img.headers.get("x-content-type-options") == "nosniff"
            assert r_img.content == png_bytes

            # Cross-customer / wrong-email / unknown-key access MUST be denied 403
            assert (
                pub_client.post("/api/progress/image", json={"access_key": k1, "email": "user2@gmail.com"}).status_code
                == 403
            )
            assert (
                pub_client.post(
                    "/api/progress/image",
                    json={"access_key": "GM-NOPE-0000-0000", "email": "user1@gmail.com"},
                ).status_code
                == 403
            )

            # Order without screenshot reports processing + has_review_image=False and image endpoint returns 404
            p2 = pub_client.post("/api/progress", json={"access_key": k2, "email": "user2@gmail.com"}).json()
            assert p2["stage"] == "processing"
            assert p2["badge"] == "处理中"
            assert p2["has_review_image"] is False
            assert (
                pub_client.post("/api/progress/image", json={"access_key": k2, "email": "user2@gmail.com"}).status_code
                == 404
            )

        # 6) Replacing image writes new JPEG and removes old PNG file
        jpg_bytes = _sample_jpeg_bytes()
        jpg_b64 = base64.b64encode(jpg_bytes).decode("ascii")
        r_replace = local_admin.post(
            "/api/admin/orders/update",
            json={
                "access_key": k1,
                "email": "user1@gmail.com",
                "review_status": "rejected",
                "review_message": "已替换为最新截图",
                "image_base64": jpg_b64,
            },
        )
        assert r_replace.status_code == 200
        files_after_jpg = list(evidence_dir.iterdir())
        assert len(files_after_jpg) == 1 and files_after_jpg[0].suffix == ".jpg"
        assert not files_after_png[0].exists()

        with TestClient(public_app) as pub_client:
            r_img2 = pub_client.post("/api/progress/image", json={"access_key": k1, "email": "user1@gmail.com"})
            assert r_img2.status_code == 200
            assert r_img2.headers["content-type"] == "image/jpeg"
            assert r_img2.content == jpg_bytes

        # 7) Clearing image deletes disk file & flips has_review_image back to False
        r_clear = local_admin.post(
            "/api/admin/orders/update",
            json={
                "access_key": k1,
                "email": "user1@gmail.com",
                "review_status": "approved",
                "review_message": "已改为通过并移除附图",
                "clear_image": True,
            },
        )
        assert r_clear.status_code == 200
        assert r_clear.json()["order"]["has_review_image"] is False
        assert list(evidence_dir.iterdir()) == []

        with TestClient(public_app) as pub_client:
            p1_cleared = pub_client.post("/api/progress", json={"access_key": k1, "email": "user1@gmail.com"}).json()
            assert p1_cleared["stage"] == "approved"
            assert p1_cleared["has_review_image"] is False
            assert (
                pub_client.post("/api/progress/image", json={"access_key": k1, "email": "user1@gmail.com"}).status_code
                == 404
            )

        # 8) In-process automation image_path upload + retryable verdict + reset_key cleanup
        k_retry = store.create_keys(count=1, max_attempts=3)[0]
        store.acquire_for_task(k_retry, "retry@gmail.com", "t_retry", password="p")
        store.finish_task(k_retry, "t_retry", success=False, message="未找到该 Google 账号，请核对邮箱")

        # Unqueued retryable order in admin list shows plain-Chinese badge, accurate non-logged-in label & last_error
        retry_admin_row = next(o for o in store.list_admin_orders(limit=20) if o["access_key"] == k_retry)
        assert retry_admin_row["badge"] == "未入队·可重试"
        assert retry_admin_row["entry_mode_label"] == "未入队(未登录)"
        assert "未找到该 Google 账号" in retry_admin_row["last_error"]

        shot_file = tmp_path / "auto_capture.png"
        shot_file.write_bytes(png_bytes)
        with pytest.raises(KeyRejectedError):
            store.save_review_update(k_retry, image_bytes=png_bytes, image_path=shot_file)
        with pytest.raises(KeyRejectedError):
            store.save_review_update(k_retry, image_path=tmp_path / "missing.png")

        auto_res = store.save_review_update(
            k_retry,
            email="retry@gmail.com",
            review_status="verified_disabled",
            review_message="",
            image_path=shot_file,
        )
        assert auto_res["review_status_canon"] == "verified_disabled"
        assert auto_res["has_review_image"] is True
        assert len(list(evidence_dir.iterdir())) == 1
        with TestClient(public_app) as pub_client:
            p_retry = pub_client.post("/api/progress", json={"access_key": k_retry, "email": "retry@gmail.com"}).json()
            assert p_retry["stage"] == "verified_disabled"
            assert p_retry["badge"] == "验证已通过 · 账号被封"
            assert p_retry["has_review_image"] is True
            assert "验证已为您完成通过" in p_retry["message"]

        reset_res = store.reset_key(k_retry)
        assert reset_res["status"] == "unused"
        assert list(evidence_dir.iterdir()) == []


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


# ---------------------------------------------------------------------------
# 10. Desktop phone_limit_exceeded safe card-switch, 24h blocklist & circuit breaker
# ---------------------------------------------------------------------------

def _make_fake_extract(recipient: str = "244444", body: str = "原样发送此消息。(RETRY123)"):
    def _fn(url: str, **kw):
        res = ExtractResult(
            recipient=recipient,
            body=body,
            source="sms_uri",
            input_url=url,
            final_url="https://accounts.google.com/devicephoneverification/success",
            keep_alive_state="verified",
        )
        if kw.get("on_extracted"):
            kw["on_extracted"](res)
        return res

    return _fn


def test_run_once_phone_limit_auto_switches_existing_card_and_persists_24h_blocklist(tmp_path: Path):
    """Round 1 existing card gets phone_limit_exceeded -> saved to 24h blocklist -> Round 2 skips it & succeeds on card 2 -> next run preloads blocklist."""
    run_log = tmp_path / "runs.jsonl"
    rej_file = tmp_path / "rejected_cards.json"
    send_calls: list[dict] = []
    probe_round = [0]

    def fake_probe(pdir, **kw):
        probe_round[0] += 1
        r = probe_round[0]
        trace = kw.get("trace_out")
        cb = kw.get("on_qr_ready")
        assert cb is not None
        assert cb({"short_url": f"https://g.co/verify/Round{r}"}) is True
        if r == 1:
            if trace is not None:
                trace["desktop_error_kind"] = "phone_limit_exceeded"
                trace["desktop_error_text"] = "请尝试换部设备或换个电话号码进行验证"
                trace["desktop_error_t_sec"] = 18.5
            return {
                "ok": False,
                "status": "phone_limit_exceeded",
                "logged_in": True,
                "email": "carlos@gmail.com",
                "short_url": "https://g.co/verify/Round1",
                "qr_url": "",
                "validation_url": "",
                "qr_image": "",
                "screenshot": str(tmp_path / "limit1.png"),
                "message": "号码验证次数过多",
            }
        if trace is not None:
            trace["desktop_verified"] = True
            trace["desktop_error_kind"] = ""
            trace["desktop_error_text"] = ""
            trace["post_checks"] = [{"attempt": 1, "api_state": "ok", "detail": ""}]
        return {
            "ok": True,
            "status": "already_verified",
            "logged_in": True,
            "email": "carlos@gmail.com",
            "short_url": f"https://g.co/verify/Round{r}",
            "qr_url": "",
            "validation_url": "",
            "qr_image": "",
            "screenshot": "",
            "message": "ok",
        }

    def fake_send(recipient, body, **kw):
        excluded = list(kw.get("exclude_reservation_ids") or [])
        send_calls.append({"excluded": excluded, "auto_rent": kw.get("auto_rent")})
        if "7073541663" not in excluded and "ren-old-1" not in excluded:
            return SmsDispatchResult(
                reservation_id="ren-old-1",
                sender_number="7073541663",
                send_to="244444",
                recipient_raw=recipient,
                body=body,
                target_kind="us_shortcode",
                rented_new=False,
                attempts=(CardAttempt("ren-old-1", "7073541663", True),),
            )
        return SmsDispatchResult(
            reservation_id="ren-old-2",
            sender_number="4155550222",
            send_to="244444",
            recipient_raw=recipient,
            body=body,
            target_kind="us_shortcode",
            rented_new=False,
            attempts=(CardAttempt("ren-old-2", "4155550222", True),),
        )

    ok, rec = run_once(
        profile_dir=str(tmp_path / "carlos_prof"),
        executor="textverified",
        proxy="http://127.0.0.1:7891",
        send_sms=True,
        auto_rent=True,
        show_browser=False,
        run_log_path=run_log,
        rejected_cards_path=rej_file,
        _probe_fn=fake_probe,
        _extract_fn=_make_fake_extract(),
        _send_fn=fake_send,
    )
    assert ok is True
    assert rec["final_status"] == "already_verified"
    assert rec["retry_count"] == 1
    assert rec["new_cards_rented"] == 0
    assert rec["sender_number"] == "4155550222"
    assert rec["desktop_error_kind"] == ""  # reset on winning round
    assert len(rec["attempts_history"]) == 2
    assert rec["attempts_history"][0]["desktop_status"] == "phone_limit_exceeded"
    assert rec["attempts_history"][0]["sender_number"] == "7073541663"
    assert rec["attempts_history"][1]["desktop_status"] == "already_verified"
    assert rec["attempts_history"][1]["sender_number"] == "4155550222"
    assert "7073541663" in send_calls[1]["excluded"]
    assert "ren-old-1" in send_calls[1]["excluded"]

    # 24h blocklist persisted and auto-loaded on the very next run
    stored = load_google_rejected_cards(rej_file)
    assert len(stored) == 1 and stored[0]["number"] == "7073541663" and stored[0]["reservation_id"] == "ren-old-1"

    # Next run skips 7073541663 immediately on Round 1
    send_calls.clear()
    ok_next, rec_next = run_once(
        profile_dir=str(tmp_path / "next_prof"),
        executor="textverified",
        proxy="http://127.0.0.1:7891",
        send_sms=True,
        show_browser=False,
        run_log_path=run_log,
        rejected_cards_path=rej_file,
        _probe_fn=fake_probe,  # probe_round is now 3 -> already_verified on first shot
        _extract_fn=_make_fake_extract(),
        _send_fn=fake_send,
    )
    assert ok_next is True
    assert rec_next["retry_count"] == 0
    assert "7073541663" in send_calls[0]["excluded"]
    assert rec_next["sender_number"] == "4155550222"

    # Expired TTL entries (>24h) are pruned automatically
    future_epoch = time.time() + 25 * 3600
    assert load_google_rejected_cards(rej_file, now_epoch=future_epoch) == []
    assert record_google_rejected_card(
        reservation_id="ren-fresh",
        number="4155550333",
        path=rej_file,
        now_epoch=future_epoch,
    ) is True
    after_prune = load_google_rejected_cards(rej_file, now_epoch=future_epoch + 10)
    assert [x["reservation_id"] for x in after_prune] == ["ren-fresh"]


def test_run_once_phone_limit_auto_rents_one_new_card_and_succeeds(tmp_path: Path):
    """When existing card hits phone_limit_exceeded and preflight confirms balance + 0 other cards, auto-rents 1 new card and passes."""
    run_log = tmp_path / "runs.jsonl"
    rej_file = tmp_path / "rejected.json"
    probe_calls = [0]
    preflight_calls: list[dict] = []

    def fake_probe(pdir, **kw):
        probe_calls[0] += 1
        cb = kw["on_qr_ready"]
        assert cb({"short_url": f"https://g.co/verify/Rent{probe_calls[0]}"}) is True
        if probe_calls[0] == 1:
            return {
                "ok": False,
                "status": "phone_limit_exceeded",
                "logged_in": True,
                "email": "ana@gmail.com",
                "short_url": "https://g.co/verify/Rent1",
                "qr_url": "",
                "validation_url": "",
                "qr_image": "",
                "screenshot": "",
                "message": "次数过多",
            }
        return {
            "ok": True,
            "status": "already_verified",
            "logged_in": True,
            "email": "ana@gmail.com",
            "short_url": "https://g.co/verify/Rent2",
            "qr_url": "",
            "validation_url": "",
            "qr_image": "",
            "screenshot": "",
            "message": "ok",
        }

    def fake_send(recipient, body, **kw):
        excluded = list(kw.get("exclude_reservation_ids") or [])
        if "ren-old" not in excluded:
            return SmsDispatchResult(
                reservation_id="ren-old",
                sender_number="7073541663",
                send_to="244444",
                recipient_raw=recipient,
                body=body,
                target_kind="us_shortcode",
                rented_new=False,
                attempts=(CardAttempt("ren-old", "7073541663", True),),
            )
        assert kw.get("auto_rent") is True
        return SmsDispatchResult(
            reservation_id="ren-new-1",
            sender_number="4155550999",
            send_to="244444",
            recipient_raw=recipient,
            body=body,
            target_kind="us_shortcode",
            rented_new=True,
            rent_reason="已有活跃卡均已排除",
            attempts=(CardAttempt("ren-new-1", "4155550999", True, rented_new=True),),
        )

    def fake_preflight(excl, **kw):
        preflight_calls.append({"excl": list(excl), **kw})
        return True, "", "余额充足，确定新租 1 张卡重试"

    ok, rec = run_once(
        profile_dir=str(tmp_path / "ana_prof"),
        executor="textverified",
        send_sms=True,
        auto_rent=True,
        show_browser=False,
        run_log_path=run_log,
        rejected_cards_path=rej_file,
        _probe_fn=fake_probe,
        _extract_fn=_make_fake_extract(),
        _send_fn=fake_send,
        _preflight_fn=fake_preflight,
    )
    assert ok is True
    assert probe_calls[0] == 2
    assert len(preflight_calls) == 1
    assert rec["new_cards_rented"] == 1
    assert rec["rented_new"] is True
    assert rec["sender_number"] == "4155550999"


def test_run_once_new_card_phone_limit_trips_circuit_breaker_without_blacklisting_new_card(tmp_path: Path):
    """Hard safety circuit breaker: if a brand-new rented card ALSO gets phone_limit_exceeded, MUST stop immediately (max 1 new card) and NOT blacklist the new card."""
    run_log = tmp_path / "runs.jsonl"
    rej_file = tmp_path / "rejected.json"
    probe_calls = [0]

    def fake_probe(pdir, **kw):
        probe_calls[0] += 1
        cb = kw["on_qr_ready"]
        assert cb({"short_url": f"https://g.co/verify/Trip{probe_calls[0]}"}) is True
        return {
            "ok": False,
            "status": "phone_limit_exceeded",
            "logged_in": True,
            "email": "iprisk@gmail.com",
            "short_url": f"https://g.co/verify/Trip{probe_calls[0]}",
            "qr_url": "",
            "validation_url": "",
            "qr_image": "",
            "screenshot": "",
            "message": "次数过多",
        }

    def fake_send(recipient, body, **kw):
        excluded = list(kw.get("exclude_reservation_ids") or [])
        if "ren-old" not in excluded:
            return SmsDispatchResult(
                reservation_id="ren-old",
                sender_number="7073541663",
                send_to="244444",
                recipient_raw=recipient,
                body=body,
                target_kind="us_shortcode",
                rented_new=False,
                attempts=(CardAttempt("ren-old", "7073541663", True),),
            )
        return SmsDispatchResult(
            reservation_id="ren-brand-new",
            sender_number="4155550888",
            send_to="244444",
            recipient_raw=recipient,
            body=body,
            target_kind="us_shortcode",
            rented_new=True,
            attempts=(CardAttempt("ren-brand-new", "4155550888", True, rented_new=True),),
        )

    ok, rec = run_once(
        profile_dir=str(tmp_path / "iprisk_prof"),
        executor="textverified",
        send_sms=True,
        auto_rent=True,
        show_browser=False,
        run_log_path=run_log,
        rejected_cards_path=rej_file,
        _probe_fn=fake_probe,
        _extract_fn=_make_fake_extract(),
        _send_fn=fake_send,
    )
    assert ok is False
    assert probe_calls[0] == 2  # NEVER enters Round 3!
    assert rec["new_cards_rented"] == 1
    assert rec["error_code"] == "suspected_ip_or_env_limit"
    assert "安全熔断" in rec["error_message"]

    # Old card IS blacklisted; brand-new card is NOT blacklisted (may be proxy IP issue, not dead card)
    stored = load_google_rejected_cards(rej_file)
    assert [x["reservation_id"] for x in stored] == ["ren-old"]


def test_run_once_preflight_stops_on_insufficient_balance_and_unknown_iap_error_fails_closed(tmp_path: Path):
    """(A) Preflight stops before launching Round 2 when balance < $2.00; (B) Unknown desktop_iap_error never retries or blacklists."""
    run_log = tmp_path / "runs.jsonl"
    rej_file = tmp_path / "rejected_a.json"
    probe_calls = [0]

    def fake_probe_limit(pdir, **kw):
        probe_calls[0] += 1
        assert kw["on_qr_ready"]({"short_url": "https://g.co/verify/LowBal"}) is True
        return {
            "ok": False,
            "status": "phone_limit_exceeded",
            "logged_in": True,
            "email": "bal@gmail.com",
            "short_url": "https://g.co/verify/LowBal",
            "qr_url": "",
            "validation_url": "",
            "qr_image": "",
            "screenshot": "",
            "message": "次数过多",
        }

    def fake_send_old(recipient, body, **kw):
        return SmsDispatchResult(
            reservation_id="ren-old",
            sender_number="7073541663",
            send_to="244444",
            recipient_raw=recipient,
            body=body,
            target_kind="us_shortcode",
            rented_new=False,
            attempts=(CardAttempt("ren-old", "7073541663", True),),
        )

    ok_a, rec_a = run_once(
        profile_dir=str(tmp_path / "bal_prof"),
        executor="textverified",
        send_sms=True,
        auto_rent=True,
        show_browser=False,
        run_log_path=run_log,
        rejected_cards_path=rej_file,
        _probe_fn=fake_probe_limit,
        _extract_fn=_make_fake_extract(),
        _send_fn=fake_send_old,
        _preflight_fn=lambda *a, **kw: (False, "insufficient_balance", "余额不足 ($0.50 < $2.00)"),
    )
    assert ok_a is False
    assert probe_calls[0] == 1  # saved wasted 2nd browser round!
    assert rec_a["error_code"] == "insufficient_balance"
    assert len(load_google_rejected_cards(rej_file)) == 1

    # (B) Unknown desktop_iap_error: Fail-Closed -> no retry, no card blacklisting
    rej_file_b = tmp_path / "rejected_b.json"
    probe_calls_b = [0]

    def fake_probe_unknown(pdir, **kw):
        probe_calls_b[0] += 1
        assert kw["on_qr_ready"]({"short_url": "https://g.co/verify/UnkErr"}) is True
        return {
            "ok": False,
            "status": "desktop_iap_error",
            "logged_in": True,
            "email": "unk@gmail.com",
            "short_url": "https://g.co/verify/UnkErr",
            "qr_url": "",
            "validation_url": "",
            "qr_image": "",
            "screenshot": "",
            "message": "其他未知报错",
        }

    ok_b, rec_b = run_once(
        profile_dir=str(tmp_path / "unk_prof"),
        executor="textverified",
        send_sms=True,
        auto_rent=True,
        show_browser=False,
        run_log_path=run_log,
        rejected_cards_path=rej_file_b,
        _probe_fn=fake_probe_unknown,
        _extract_fn=_make_fake_extract(),
        _send_fn=fake_send_old,
    )
    assert ok_b is False
    assert probe_calls_b[0] == 1
    assert rec_b["final_status"] == "desktop_iap_error"
    assert load_google_rejected_cards(rej_file_b) == []


def test_preflight_card_retry_all_safety_gates():
    """Directly exercises real _preflight_card_retry against mocked TextVerified HTTP API across all 5 gate outcomes."""
    state = {
        "cards": [
            {"id": "ren-1", "serviceName": "googlesend", "state": "nonrenewableActive", "number": "7073541663"},
            {"id": "ren-2", "serviceName": "googlesend", "state": "nonrenewableActive", "number": "4155550222"},
        ],
        "balance": 0.5,
        "me_calls": 0,
    }

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/pub/v2/auth":
            return httpx.Response(200, json={"token": "tok-pf", "expiresAt": "2099-01-01T00:00:00Z"})
        if req.url.path == "/api/pub/v2/reservations/rental/nonrenewable":
            return httpx.Response(200, json={"data": list(state["cards"]), "hasNext": False})
        if req.url.path == "/api/pub/v2/account/me":
            state["me_calls"] += 1
            return httpx.Response(200, json={"username": "u@example.com", "currentBalance": state["balance"]})
        raise AssertionError(f"Unexpected {req.url.path}")

    sender = TextVerifiedSender(
        TextVerifiedConfig(api_key="k", api_username="u@example.com"),
        transport=httpx.MockTransport(handler),
    )

    # 1) Another unexcluded active card exists -> zero-cost switch, does not even check balance
    can1, code1, msg1 = _preflight_card_retry(
        ["7073541663"], auto_rent=False, new_cards_rented=0, max_new_cards_per_run=1, proxy=None, _sender=sender
    )
    assert can1 is True and code1 == "" and "4155550222" in msg1 and state["me_calls"] == 0

    # 2) All active cards excluded + auto_rent=False -> stop cleanly
    can2, code2, _ = _preflight_card_retry(
        ["7073541663", "ren-2"], auto_rent=False, new_cards_rented=0, max_new_cards_per_run=1, proxy=None, _sender=sender
    )
    assert can2 is False and code2 == "no_active_rental"

    # 3) All active cards excluded + new_cards_rented already hit cap -> stop cleanly
    can3, code3, _ = _preflight_card_retry(
        ["7073541663", "ren-2"], auto_rent=True, new_cards_rented=1, max_new_cards_per_run=1, proxy=None, _sender=sender
    )
    assert can3 is False and code3 == "new_card_limit_reached"

    # 4) All active cards excluded + auto_rent=True + balance $0.50 -> insufficient_balance
    can4, code4, msg4 = _preflight_card_retry(
        ["7073541663", "ren-2"], auto_rent=True, new_cards_rented=0, max_new_cards_per_run=1, proxy=None, _sender=sender
    )
    assert can4 is False and code4 == "insufficient_balance" and "$0.50" in msg4

    # 5) All active cards excluded + auto_rent=True + balance $5.00 -> deterministic approval to rent 1 new card
    state["balance"] = 5.0
    can5, code5, msg5 = _preflight_card_retry(
        ["7073541663", "ren-2"], auto_rent=True, new_cards_rented=0, max_new_cards_per_run=1, proxy=None, _sender=sender
    )
    assert can5 is True and code5 == "" and "$5.00" in msg5


def test_admin_internal_note_persistence_and_public_isolation(tmp_path: Path):
    """Internal admin_note can be saved independently, appears in admin list, resets cleanly, and NEVER leaks to customer /api/progress."""
    db_path = tmp_path / "note_test.db"
    ev_dir = tmp_path / "ev"
    store = CheckinKeyStore(db_path=db_path, audit_log=_null_logger("note_test"), evidence_dir=ev_dir)
    key = store.create_keys(count=1, note="测试")[0]
    store.acquire_for_task(key, "noteuser@gmail.com", "task-note-1", contact_qq="123456789")
    store.finish_task(key, "task-note-1", success=True, message="queued", error_tag="qr_verify")

    mgr = create_checkin_task_manager(key_store=store, task_runner=lambda **_kw: GoogleLoginResult(True, "ok"))
    pub_client = TestClient(create_checkin_app(mgr, rate_limit_enabled=False))
    adm_client = TestClient(create_local_admin_app(store, allow_testclient=True))

    # 1) Save admin_note ONLY (without changing review_status or review_message)
    r1 = adm_client.post(
        "/api/admin/orders/update",
        json={
            "access_key": key,
            "email": "noteuser@gmail.com",
            "admin_note": "已联系 QQ 等客户回复\n下一步：拿到新 2FA 后重跑",
        },
    )
    assert r1.status_code == 200
    assert r1.json()["order"]["review_status"] == "processing"
    assert "下一步" in r1.json()["order"]["admin_note"]

    # 2) Admin pending list includes admin_note
    listed = adm_client.get("/api/admin/orders?status=processing").json()["orders"]
    assert len(listed) == 1
    assert listed[0]["access_key"] == key
    assert "已联系 QQ" in listed[0]["admin_note"]

    # 3) Public customer /api/progress MUST NOT contain admin_note anywhere
    pub = pub_client.post("/api/progress", json={"access_key": key, "email": "noteuser@gmail.com"})
    assert pub.status_code == 200
    pub_json = pub.json()
    assert "admin_note" not in pub_json
    assert "已联系 QQ" not in json.dumps(pub_json, ensure_ascii=False)

    # 4) Updating review_status without passing admin_note preserves existing admin_note
    r2 = adm_client.post(
        "/api/admin/orders/update",
        json={"access_key": key, "review_status": "approved"},
    )
    assert r2.status_code == 200
    assert r2.json()["order"]["review_status"] == "approved"
    assert "已联系 QQ" in r2.json()["order"]["admin_note"]

    # 5) Explicitly passing empty string clears admin_note
    r3 = adm_client.post(
        "/api/admin/orders/update",
        json={"access_key": key, "admin_note": ""},
    )
    assert r3.status_code == 200
    assert r3.json()["order"]["admin_note"] == ""

    # 6) run_once propagates hold_on_success_until_closed ONLY when show_browser=True and keep_success_window_open=True
    seen_probe_kw: list[dict] = []

    def fake_probe(pdir, **kw):
        seen_probe_kw.append(dict(kw))
        return {
            "ok": True,
            "status": "no_verification_needed",
            "logged_in": True,
            "email": "hold@gmail.com",
            "short_url": "",
            "qr_url": "",
            "validation_url": "",
            "qr_image": "",
            "screenshot": "",
            "message": "ok",
        }

    run_once(
        profile_dir=str(tmp_path / "p1"),
        show_browser=True,
        keep_success_window_open=True,
        run_log_path=tmp_path / "runs.jsonl",
        rejected_cards_path=tmp_path / "rej.json",
        _probe_fn=fake_probe,
    )
    run_once(
        profile_dir=str(tmp_path / "p2"),
        show_browser=False,
        keep_success_window_open=True,
        run_log_path=tmp_path / "runs.jsonl",
        rejected_cards_path=tmp_path / "rej.json",
        _probe_fn=fake_probe,
    )
    assert seen_probe_kw[0].get("hold_on_success_until_closed") is True
    assert "hold_on_success_until_closed" not in seen_probe_kw[1]


def test_run_once_auto_continues_second_verification_on_same_card_and_caps_at_one(tmp_path: Path):
    """Reproduces xiaohuolong123456: Round 1 passes 1st verify (desktop_verified=True, post-check=validation_required)
    -> does NOT blacklist the card -> auto-continues Round 2 with the SAME card to pass 2nd verify; bounded at max 1 follow-up."""
    run_log = tmp_path / "followup_runs.jsonl"
    rej_file = tmp_path / "followup_rej.json"
    probe_calls = [0]
    seen_excludes: list[list[str]] = []

    def fake_probe(pdir, **kw):
        probe_calls[0] += 1
        r = probe_calls[0]
        trace = kw.get("trace_out")
        assert kw["on_qr_ready"]({"short_url": f"https://g.co/verify/V{r}"}) is True
        if trace is not None:
            trace["desktop_verified"] = True
        if r == 1:
            return {
                "ok": False,
                "status": "validation_required",
                "logged_in": True,
                "email": "xiaohuolong@gmail.com",
                "short_url": "https://g.co/verify/V1",
                "qr_url": "",
                "validation_url": "https://accounts.google.com/v3/signin/continue?plt=V2",
                "qr_image": "",
                "screenshot": "",
                "message": "刚过一验触发二验",
            }
        return {
            "ok": True,
            "status": "already_verified",
            "logged_in": True,
            "email": "xiaohuolong@gmail.com",
            "short_url": "https://g.co/verify/V2",
            "qr_url": "",
            "validation_url": "",
            "qr_image": "",
            "screenshot": "",
            "message": "ok",
        }

    def fake_send(recipient, body, **kw):
        seen_excludes.append(list(kw.get("exclude_reservation_ids") or []))
        return SmsDispatchResult(
            reservation_id="ren-910",
            sender_number="9102941330",
            send_to="96831",
            recipient_raw=recipient,
            body=body,
            target_kind="us_shortcode",
            rented_new=False,
            attempts=(CardAttempt("ren-910", "9102941330", True),),
        )

    ok, rec = run_once(
        profile_dir=str(tmp_path / "xhl_prof"),
        executor="textverified",
        send_sms=True,
        show_browser=False,
        run_log_path=run_log,
        rejected_cards_path=rej_file,
        _probe_fn=fake_probe,
        _extract_fn=_make_fake_extract(recipient="96831"),
        _send_fn=fake_send,
    )
    assert ok is True
    assert probe_calls[0] == 2
    assert rec["followup_verify_count"] == 1
    assert len(rec["attempts_history"]) == 2
    assert seen_excludes == [[], []]  # card 9102941330 was NOT blacklisted between 1st & 2nd verify
    assert load_google_rejected_cards(rej_file) == []

    # Hard cap check: if Round 2 ALSO returns validation_required, MUST stop after 1 follow-up (never infinite loop)
    stuck_calls = [0]

    def stuck_probe(pdir, **kw):
        stuck_calls[0] += 1
        trace = kw.get("trace_out")
        assert kw["on_qr_ready"]({"short_url": f"https://g.co/verify/Stuck{stuck_calls[0]}"}) is True
        if trace is not None:
            trace["desktop_verified"] = True
        return {
            "ok": False,
            "status": "validation_required",
            "logged_in": True,
            "email": "stuck@gmail.com",
            "short_url": f"https://g.co/verify/Stuck{stuck_calls[0]}",
            "qr_url": "",
            "validation_url": "",
            "qr_image": "",
            "screenshot": "",
            "message": "still validation_required",
        }

    ok_stuck, rec_stuck = run_once(
        profile_dir=str(tmp_path / "stuck_prof"),
        executor="textverified",
        send_sms=True,
        show_browser=False,
        max_followup_verifies=1,
        run_log_path=run_log,
        rejected_cards_path=rej_file,
        _probe_fn=stuck_probe,
        _extract_fn=_make_fake_extract(recipient="96831"),
        _send_fn=fake_send,
    )
    assert ok_stuck is False
    assert stuck_calls[0] == 2
    assert rec_stuck["followup_verify_count"] == 1


def test_run_once_stops_on_face_option_by_default_without_sending_sms(tmp_path: Path) -> None:
    """run.py defaults STOP_ON_FACE_OPTION=True: when probe returns face_verify_available,
    run_once MUST pause cleanly without extracting or sending SMS, and record face metadata in JSONL."""
    from tools.google_qr_sms.run import STOP_ON_FACE_OPTION, run_once

    assert STOP_ON_FACE_OPTION is True

    run_log = tmp_path / "face_runs.jsonl"
    rej_file = tmp_path / "rejected.json"
    probe_kwargs_seen: list[dict[str, Any]] = []
    extract_calls = [0]
    send_calls = [0]

    def fake_probe_face(pdir, **kw):
        probe_kwargs_seen.append(dict(kw))
        trace = kw.get("trace_out")
        if trace is not None:
            trace["selection_seen"] = True
            trace["has_face_option"] = True
            trace["selection_options"] = ["扫描二维码", "使用您的手机自拍"]
            trace["face_option_reason"] = "face_keyword"
        return {
            "ok": False,
            "status": "face_verify_available",
            "logged_in": True,
            "email": "faceuser@gmail.com",
            "short_url": "",
            "qr_url": "",
            "validation_url": "https://accounts.google.com/v3/signin/continue?plt=FACE1",
            "qr_image": "",
            "screenshot": str(tmp_path / "faceuser_face_verify_option.png"),
            "message": "检测到人脸/自拍验证选项，已自动暂停。",
        }

    def forbidden_extract(*_a, **_kw):
        extract_calls[0] += 1
        raise AssertionError("extract should never be called when paused on face option")

    def forbidden_send(*_a, **_kw):
        send_calls[0] += 1
        raise AssertionError("send_sms should never be called when paused on face option")

    # 1. Standard desktop keep-alive path honors STOP_ON_FACE_OPTION=True
    ok, rec = run_once(
        profile_dir=str(tmp_path / "face_prof"),
        send_sms=True,
        show_browser=False,
        run_log_path=run_log,
        rejected_cards_path=rej_file,
        _probe_fn=fake_probe_face,
        _extract_fn=forbidden_extract,
        _send_fn=forbidden_send,
    )
    assert ok is False
    assert probe_kwargs_seen[-1]["stop_on_face_option"] is True
    assert extract_calls[0] == 0
    assert send_calls[0] == 0
    assert rec["final_status"] == "face_verify_available"
    assert rec["error_code"] == "face_verify_available"
    assert rec["stop_on_face_option"] is True
    assert rec["has_face_option"] is True
    assert rec["selection_options"] == ["扫描二维码", "使用您的手机自拍"]
    assert rec["face_option_reason"] == "face_keyword"
    assert rec["sms_sent"] is False
    assert rec["screenshot"].endswith("faceuser_face_verify_option.png")

    # Verify JSONL persistence
    logged = [json.loads(line) for line in run_log.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(logged) == 1
    assert logged[0]["final_status"] == "face_verify_available" and logged[0]["has_face_option"] is True

    # 3. Explicit stop_on_face_option=False passes False through to probe
    def fake_probe_pass(pdir, **kw):
        probe_kwargs_seen.append(dict(kw))
        return {
            "ok": True,
            "status": "no_verification_needed",
            "logged_in": True,
            "email": "force@gmail.com",
            "short_url": "",
            "qr_url": "",
            "validation_url": "",
            "qr_image": "",
            "screenshot": "",
            "message": "ok",
        }

    ok3, rec3 = run_once(
        profile_dir=str(tmp_path / "force_prof"),
        send_sms=True,
        stop_on_face_option=False,
        show_browser=False,
        run_log_path=run_log,
        rejected_cards_path=rej_file,
        _probe_fn=fake_probe_pass,
        _extract_fn=forbidden_extract,
        _send_fn=forbidden_send,
    )
    assert ok3 is True
    assert probe_kwargs_seen[-1]["stop_on_face_option"] is False
    assert rec3["stop_on_face_option"] is False


def test_profile_sms_passes_stop_on_face_option_and_surfaces_status(tmp_path: Path) -> None:
    prof = tmp_path / "face_profile"
    (prof / "Default").mkdir(parents=True)
    seen_kw: dict[str, Any] = {}

    def fake_probe(pdir, **kw):
        seen_kw.update(kw)
        return {
            "ok": False,
            "status": "face_verify_available",
            "logged_in": True,
            "email": "face@gmail.com",
            "short_url": "",
            "qr_url": "",
            "qr_image": "",
            "screenshot": str(tmp_path / "shot.png"),
            "message": "检测到人脸自拍选项",
        }

    res = fetch_and_parse_from_profile(
        prof,
        stop_on_face_option=True,
        probe_fn=fake_probe,
        extract_fn=lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not parse")),
    )
    assert seen_kw.get("stop_on_face_option") is True
    assert res.ok is False
    assert res.status == "face_verify_available"
    assert res.email == "face@gmail.com"
    assert res.screenshot.endswith("shot.png")


def _seed_order_for_auto_worker(
    store: CheckinKeyStore,
    tmp_path: Path,
    *,
    email: str,
    issue_desc: str,
    entry_mode: str = "logged_in",
    create_profile: bool = True,
    admin_note: str = "",
) -> tuple[str, Path]:
    key = store.create_keys(count=1, note="auto-test")[0]
    prof = tmp_path / "profiles" / email.replace("@", "_").replace(".", "_")
    if create_profile:
        (prof / "Default").mkdir(parents=True, exist_ok=True)
    task_id = f"task-{key}"
    store.acquire_for_task(key, email, task_id, issue_desc=issue_desc)
    err_tag = "" if entry_mode in ("", "logged_in") else entry_mode
    store.finish_task(
        key,
        task_id,
        success=True,
        message="queued",
        profile_dir=str(prof),
        error_tag=err_tag,
    )
    if admin_note:
        store.save_review_update(key, admin_note=admin_note)
    return key, prof


def test_auto_worker_eligibility_only_logged_in_antigravity_orders(tmp_path: Path) -> None:
    """Only processing + logged_in + Antigravity issue_desc orders are picked up, in FIFO order."""
    from tools.google_qr_sms.auto_worker import AutoVerifyWorker

    db_path = tmp_path / "auto_elig.db"
    store = CheckinKeyStore(db_path=db_path, profile_base_dir=str(tmp_path / "profiles"))

    k_ag1, _ = _seed_order_for_auto_worker(store, tmp_path, email="ag1@gmail.com", issue_desc="反重力弹扫码验证")
    k_login, _ = _seed_order_for_auto_worker(store, tmp_path, email="login1@gmail.com", issue_desc="正常谷歌登录弹验证")
    k_qr, _ = _seed_order_for_auto_worker(
        store, tmp_path, email="ag_qr@gmail.com", issue_desc="反重力弹扫码验证", entry_mode="qr_verify"
    )
    k_empty, _ = _seed_order_for_auto_worker(store, tmp_path, email="empty@gmail.com", issue_desc="")
    k_ag2, _ = _seed_order_for_auto_worker(
        store, tmp_path, email="ag2@gmail.com", issue_desc="其他：反重力出现扫码或者视频验证"
    )

    seen_dirs: list[str] = []

    def fake_run(**kw: Any) -> tuple[bool, dict[str, Any]]:
        seen_dirs.append(Path(kw["profile_dir"]).name)
        return True, {
            "final_status": "already_verified",
            "sender_number": "7071112222",
            "new_cards_rented": 0,
        }

    worker = AutoVerifyWorker(store, run_once_fn=fake_run)
    processed = worker.process_one_cycle()
    assert processed == 2
    assert seen_dirs == ["ag1_gmail_com", "ag2_gmail_com"]

    assert store.inspect_key(k_ag1)["review_status"] == "approved"
    assert store.inspect_key(k_ag2)["review_status"] == "approved"
    # Non-eligible orders remain completely untouched
    for skipped_key in (k_login, k_qr, k_empty):
        info = store.inspect_key(skipped_key)
        assert info["review_status"] == "processing"
        assert info["auto_attempts"] == 0
        assert info["admin_note"] == ""


def test_auto_worker_face_option_skips_preserves_manual_note_and_never_retries(tmp_path: Path) -> None:
    """When run_once returns face_verify_available, worker skips without changing review_status,
    appends note preserving operator's manual note, and never retries on subsequent cycles."""
    from tools.google_qr_sms.auto_worker import AutoVerifyWorker

    store = CheckinKeyStore(db_path=tmp_path / "auto_face.db", profile_base_dir=str(tmp_path / "profiles"))
    k_face, _ = _seed_order_for_auto_worker(
        store,
        tmp_path,
        email="face1@gmail.com",
        issue_desc="反重力弹扫码验证",
        admin_note="人工备注：老客户优先",
    )

    calls: list[dict[str, Any]] = []

    def fake_run_face(**kw: Any) -> tuple[bool, dict[str, Any]]:
        calls.append(dict(kw))
        return False, {
            "final_status": "face_verify_available",
            "error_code": "face_verify_available",
            "selection_options": ["扫描二维码", "使用您的手机自拍"],
            "screenshot": str(tmp_path / "face1_face_verify_option.png"),
            "new_cards_rented": 0,
        }

    worker = AutoVerifyWorker(store, run_once_fn=fake_run_face)
    assert worker.process_one_cycle() == 1
    assert len(calls) == 1
    assert calls[0]["stop_on_face_option"] is True
    assert calls[0]["show_browser"] is False
    assert calls[0]["keep_success_window_open"] is False

    info = store.inspect_key(k_face)
    assert info["review_status"] == "processing"  # NEVER changed on non-success
    assert info["auto_status"] == "skipped_face"
    assert info["auto_attempts"] == 1
    assert info["auto_new_cards"] == 0
    assert "人工备注：老客户优先" in info["admin_note"]
    assert "检测到人脸自拍双选项" in info["admin_note"]
    assert "face1_face_verify_option.png" in info["admin_note"]

    # Subsequent cycle MUST NOT touch this skipped_face order again
    assert worker.process_one_cycle() == 0
    assert len(calls) == 1


def test_auto_worker_max_2_attempts_and_hard_cap_1_new_card_across_restarts(tmp_path: Path) -> None:
    """Each account gets at most 2 automatic attempts and at most 1 newly rented card total,
    persisted in SQLite across web_server restarts."""
    from tools.google_qr_sms.auto_worker import AutoVerifyWorker

    db_path = tmp_path / "auto_caps.db"
    store1 = CheckinKeyStore(db_path=db_path, profile_base_dir=str(tmp_path / "profiles"))
    k1, _ = _seed_order_for_auto_worker(store1, tmp_path, email="retry1@gmail.com", issue_desc="反重力弹扫码验证")

    call_log: list[dict[str, Any]] = []

    def fake_run_transient(**kw: Any) -> tuple[bool, dict[str, Any]]:
        call_log.append(dict(kw))
        if len(call_log) == 1:
            # Attempt 1 rented 1 new card and then failed with transient timeout
            return False, {
                "final_status": "qr_failed",
                "error_message": "提取短链超时",
                "new_cards_rented": 1,
            }
        # Attempt 2 fails transiently too (must have auto_rent=False, max_new_cards_per_run=0!)
        return False, {
            "final_status": "qr_failed",
            "error_message": "再次超时",
            "new_cards_rented": 0,
        }

    worker1 = AutoVerifyWorker(store1, max_attempts_per_order=2, max_new_cards_per_order=1, run_once_fn=fake_run_transient)
    assert worker1.process_one_cycle() == 1
    assert call_log[0]["auto_rent"] is True
    assert call_log[0]["max_new_cards_per_run"] == 1

    mid = store1.inspect_key(k1)
    assert mid["review_status"] == "processing"
    assert mid["auto_attempts"] == 1
    assert mid["auto_new_cards"] == 1
    assert mid["auto_status"] == "retry_wait"
    assert "第 1/2 次" in mid["admin_note"]

    # Simulate full web_server restart with fresh CheckinKeyStore + AutoVerifyWorker on the same DB
    store2 = CheckinKeyStore(db_path=db_path, profile_base_dir=str(tmp_path / "profiles"))
    worker2 = AutoVerifyWorker(store2, max_attempts_per_order=2, max_new_cards_per_order=1, run_once_fn=fake_run_transient)
    assert worker2.process_one_cycle() == 1
    assert call_log[1]["auto_rent"] is False
    assert call_log[1]["max_new_cards_per_run"] == 0

    end = store2.inspect_key(k1)
    assert end["review_status"] == "processing"
    assert end["auto_attempts"] == 2
    assert end["auto_new_cards"] == 1
    assert end["auto_status"] == "paused"
    assert "第 2/2 次" in end["admin_note"]
    assert "已达自动上限" in end["admin_note"]

    # Cycle 3 must skip permanently (reached max 2 attempts)
    assert worker2.process_one_cycle() == 0
    assert len(call_log) == 2


def test_auto_worker_only_approves_verified_success_protects_manual_verdict_and_short_circuits_on_balance(
    tmp_path: Path,
) -> None:
    """Verify:
    1. forbidden (banned) keeps review_status=processing and pauses with note.
    2. Manual status change during run is NOT overwritten by auto_worker approval.
    3. Global insufficient_balance short-circuits the rest of the cycle.
    """
    from tools.google_qr_sms.auto_worker import AutoVerifyWorker

    store = CheckinKeyStore(db_path=tmp_path / "auto_rules.db", profile_base_dir=str(tmp_path / "profiles"))
    k_ban, _ = _seed_order_for_auto_worker(store, tmp_path, email="banned@gmail.com", issue_desc="反重力弹扫码验证")
    k_manual, _ = _seed_order_for_auto_worker(store, tmp_path, email="manual@gmail.com", issue_desc="反重力弹扫码验证")
    k_bal1, _ = _seed_order_for_auto_worker(store, tmp_path, email="bal1@gmail.com", issue_desc="反重力弹扫码验证")
    k_bal2, _ = _seed_order_for_auto_worker(store, tmp_path, email="bal2@gmail.com", issue_desc="反重力弹扫码验证")

    ran: list[str] = []

    def fake_run(**kw: Any) -> tuple[bool, dict[str, Any]]:
        name = Path(kw["profile_dir"]).name
        ran.append(name)
        if name == "banned_gmail_com":
            return False, {
                "final_status": "forbidden",
                "error_message": "账号或服务已被官方封禁",
                "screenshot": str(tmp_path / "banned_shot.png"),
                "new_cards_rented": 0,
            }
        if name == "manual_gmail_com":
            # Simulate operator manually marking verified_disabled while auto_worker is mid-flight
            store.save_review_update(k_manual, review_status="verified_disabled")
            return True, {"final_status": "already_verified", "sender_number": "707999", "new_cards_rented": 0}
        if name == "bal1_gmail_com":
            return False, {
                "final_status": "sms_error",
                "error_code": "insufficient_balance",
                "error_message": "账户余额不足 $2.00",
                "new_cards_rented": 0,
            }
        raise AssertionError(f"bal2 should not be touched after insufficient_balance! got {name}")

    worker = AutoVerifyWorker(store, run_once_fn=fake_run)
    processed = worker.process_one_cycle()
    assert processed == 3
    assert ran == ["banned_gmail_com", "manual_gmail_com", "bal1_gmail_com"]

    ban_info = store.inspect_key(k_ban)
    assert ban_info["review_status"] == "processing"
    assert ban_info["auto_status"] == "paused"
    assert "封禁" in ban_info["admin_note"]

    manual_info = store.inspect_key(k_manual)
    assert manual_info["review_status"] == "verified_disabled"  # operator verdict preserved!

    bal1_info = store.inspect_key(k_bal1)
    assert bal1_info["review_status"] == "processing"
    assert bal1_info["auto_status"] == "paused"
    assert "余额不足" in bal1_info["admin_note"]

    bal2_info = store.inspect_key(k_bal2)
    assert bal2_info["auto_attempts"] == 0  # spared by cycle short-circuit!


def test_rejected_cards_6h_cooldown_applies_to_legacy_entries_and_tries_all_3_before_renting(
    tmp_path: Path,
) -> None:
    """Verify:
    1. Default cooldown is 6h (21600s) and MAX_PHONE_LIMIT_RETRIES >= 5.
    2. Both legacy 24h entries (>6h old -> expired) and legacy 1h entries (2h old -> still excluded)
       immediately follow the 6h cooldown policy based on rejected_at.
    3. When 3 cooled-down cards all fail phone_limit_exceeded, run_once tries all 3 and rents card #4 on round 4 within 1 run.
    """
    from datetime import datetime, timedelta, timezone
    from tools.google_qr_sms.run import (
        GOOGLE_REJECTED_CARD_TTL_SEC,
        MAX_PHONE_LIMIT_RETRIES,
        run_once,
    )

    assert GOOGLE_REJECTED_CARD_TTL_SEC == 6 * 3600
    assert MAX_PHONE_LIMIT_RETRIES >= 5

    rej_file = tmp_path / "legacy_rejected.json"
    tz_cn = timezone(timedelta(hours=8))
    now_dt = datetime(2026, 12, 28, 22, 10, 0, tzinfo=tz_cn)
    now_ep = now_dt.timestamp()
    # Card old: rejected 7h ago, legacy 24h expiry still in future -> MUST be expired under 6h cooldown
    old_dt = now_dt - timedelta(hours=7)
    # Card recent: rejected 2h ago, legacy 1h expiry already passed -> MUST still be excluded under 6h cooldown
    recent_dt = now_dt - timedelta(hours=2)
    rej_file.write_text(
        json.dumps(
            {
                "cards": [
                    {
                        "reservation_id": "ren-old",
                        "number": "7073541663",
                        "reason": "phone_limit_exceeded",
                        "rejected_at": old_dt.isoformat(timespec="seconds"),
                        "expires_at_epoch": old_dt.timestamp() + 24 * 3600,
                    },
                    {
                        "reservation_id": "ren-recent",
                        "number": "9102941330",
                        "reason": "phone_limit_exceeded",
                        "rejected_at": recent_dt.isoformat(timespec="seconds"),
                        "expires_at_epoch": recent_dt.timestamp() + 3600,
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    active_excluded = load_google_rejected_cards(rej_file, now_epoch=now_ep)
    assert [c["number"] for c in active_excluded] == ["9102941330"]

    # Now simulate 3 cooled-down active cards all failing phone_limit_exceeded -> round 4 rents card #4 & succeeds!
    run_log = tmp_path / "three_retry.jsonl"
    rej_run_file = tmp_path / "rej_run.json"
    cards_pool = [("ren-3", "9102941330"), ("ren-2", "8452629500"), ("ren-1", "7073541663")]
    used_cards: list[str] = []

    def fake_send(recipient, body, **kw):
        excl = set(kw.get("exclude_reservation_ids") or [])
        for rid, num in cards_pool:
            if rid not in excl and num not in excl:
                used_cards.append(num)
                return SmsDispatchResult(
                    reservation_id=rid,
                    sender_number=num,
                    send_to="244444",
                    recipient_raw=recipient,
                    body=body,
                    target_kind="us_shortcode",
                    rented_new=False,
                    attempts=(CardAttempt(rid, num, True),),
                )
        # All 3 existing cards excluded -> rent card #4
        assert kw.get("auto_rent") is True
        used_cards.append("5550004444")
        return SmsDispatchResult(
            reservation_id="ren-4",
            sender_number="5550004444",
            send_to="244444",
            recipient_raw=recipient,
            body=body,
            target_kind="us_shortcode",
            rented_new=True,
            rent_reason="已有 3 张活跃卡均在冷却期",
            attempts=(CardAttempt("ren-4", "5550004444", True, rented_new=True),),
        )

    round_no = [0]

    def fake_probe(pdir, **kw):
        round_no[0] += 1
        assert kw["on_qr_ready"]({"short_url": f"https://g.co/verify/R{round_no[0]}"}) is True
        if round_no[0] <= 3:
            return {
                "ok": False,
                "status": "phone_limit_exceeded",
                "logged_in": True,
                "email": "test3@gmail.com",
                "short_url": f"https://g.co/verify/R{round_no[0]}",
                "qr_url": "",
                "validation_url": "",
                "qr_image": "",
                "screenshot": "",
                "message": "次数过多",
            }
        return {
            "ok": True,
            "status": "already_verified",
            "logged_in": True,
            "email": "test3@gmail.com",
            "short_url": "https://g.co/verify/R4",
            "qr_url": "",
            "validation_url": "",
            "qr_image": "",
            "screenshot": "",
            "message": "ok",
        }

    ok, rec = run_once(
        profile_dir=str(tmp_path / "p3"),
        executor="textverified",
        send_sms=True,
        show_browser=False,
        run_log_path=run_log,
        rejected_cards_path=rej_run_file,
        _probe_fn=fake_probe,
        _extract_fn=_make_fake_extract(),
        _send_fn=fake_send,
        _preflight_fn=lambda *a, **k: (True, "", "ok"),
    )
    assert ok is True
    assert used_cards == ["9102941330", "8452629500", "7073541663", "5550004444"]
    assert rec["retry_count"] == 3
    assert rec["new_cards_rented"] == 1
    assert rec["sender_number"] == "5550004444"
    # All 3 old cards are back in the 1h cooldown file; card #4 is NOT
    cool_nums = {c["number"] for c in load_google_rejected_cards(rej_run_file)}
    assert cool_nums == {"9102941330", "8452629500", "7073541663"}


def test_timestamped_uvicorn_log_config_and_run_once_timeout_and_logs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify:
    1. web_server._build_timestamped_uvicorn_log_config produces valid timestamped default/access formatters.
    2. run_once defaults to PROBE_TIMEOUT_SEC (60s) and stamps every console line with YYYY-MM-DD HH:MM:SS [AutoRun].
    """
    import logging
    import re
    import uvicorn.logging as uv_logging
    from tools.google_qr_sms.run import PROBE_TIMEOUT_SEC, run_once
    from tools.google_qr_sms.web_server import _build_timestamped_uvicorn_log_config

    cfg = _build_timestamped_uvicorn_log_config()
    def_fmt = cfg["formatters"]["default"]
    acc_fmt = cfg["formatters"]["access"]
    assert "%(asctime)s" in def_fmt["fmt"]
    assert "%(asctime)s" in acc_fmt["fmt"]
    assert def_fmt["datefmt"] == "%Y-%m-%d %H:%M:%S"
    assert acc_fmt["datefmt"] == "%Y-%m-%d %H:%M:%S"
    assert cfg["handlers"]["default"]["stream"] == "ext://sys.stdout"

    # Real instantiation check against uvicorn's actual DefaultFormatter / AccessFormatter
    f_def = uv_logging.DefaultFormatter(
        fmt=def_fmt["fmt"], datefmt=def_fmt["datefmt"], use_colors=def_fmt["use_colors"]
    )
    f_acc = uv_logging.AccessFormatter(
        fmt=acc_fmt["fmt"], datefmt=acc_fmt["datefmt"], use_colors=acc_fmt["use_colors"]
    )
    rec_def = logging.LogRecord("uvicorn.error", logging.INFO, "", 0, "Application startup complete.", (), None)
    rec_acc = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        "",
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:50000", "POST", "/api/progress", "1.1", 200),
        None,
    )
    ts_re = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} ")
    assert ts_re.match(f_def.format(rec_def))
    formatted_acc = f_acc.format(rec_acc)
    assert ts_re.match(formatted_acc) and "[ACCESS]" in formatted_acc and 'POST /api/progress HTTP/1.1' in formatted_acc

    # run_once: passes timeout_sec=60.0 and stamps every console line with timestamp + [AutoRun]
    assert PROBE_TIMEOUT_SEC == 60.0
    seen_timeouts: list[float] = []

    def fake_probe(pdir, **kw):
        seen_timeouts.append(float(kw.get("timeout_sec") or 0.0))
        return {
            "ok": True,
            "status": "no_verification_needed",
            "logged_in": True,
            "email": "ts@gmail.com",
            "short_url": "",
            "qr_url": "",
            "validation_url": "",
            "qr_image": "",
            "screenshot": "",
            "message": "ok",
        }

    capsys.readouterr()
    ok, _rec = run_once(
        profile_dir=str(tmp_path / "p_ts"),
        send_sms=True,
        show_browser=False,
        run_log_path=tmp_path / "ts.jsonl",
        rejected_cards_path=tmp_path / "rej.json",
        _probe_fn=fake_probe,
    )
    assert ok is True
    assert seen_timeouts == [60.0]
    out_lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    assert len(out_lines) >= 3
    line_re = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \[AutoRun\] ")
    for ln in out_lines:
        assert line_re.match(ln), f"Missing timestamp prefix: {ln!r}"


def test_need_contact_status_end_to_end_admin_and_customer_progress(tmp_path: Path) -> None:
    """Verify need_contact status:
    1. Normalizes English/Chinese aliases and provides concise default QQ contact copy.
    2. Customer /api/progress shows stage=need_contact, badge=需联系客服, without misleading queue_count.
    3. Admin '仅未处理' (status=processing) keeps need_contact visible, while auto_verify_candidates excludes it.
    4. Both admin.html and index.html wire up need_contact and the 1-click QQ template.
    """
    from tools.google_qr_sms.key_store import (
        REVIEW_STATUS_NEED_CONTACT,
        SUPPORT_QQ,
        normalize_review_status,
    )
    from tools.google_qr_sms.web_server import (
        STATIC_ADMIN_PATH,
        STATIC_INDEX_PATH,
        create_checkin_app,
        create_checkin_task_manager,
        create_local_admin_app,
    )

    assert normalize_review_status("need_contact") == REVIEW_STATUS_NEED_CONTACT
    assert normalize_review_status("需联系客服") == REVIEW_STATUS_NEED_CONTACT

    store = CheckinKeyStore(
        db_path=tmp_path / "contact.db",
        evidence_dir=tmp_path / "ev",
        audit_log=_null_logger("t_contact"),
    )
    k1 = store.create_keys(count=1, max_attempts=3)[0]

    def fake_login(**kw):
        return GoogleLoginResult(True, "ok", kw["profile_base_dir"])

    mgr = create_checkin_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="",
        task_runner=fake_login,
        heartbeat_timeout_sec=0.0,
    )
    pub_app = create_checkin_app(mgr, rate_limit_enabled=False)
    adm_app = create_local_admin_app(store, allow_testclient=True)

    with TestClient(pub_app) as pub_client, TestClient(adm_app) as adm_client:
        r_task = pub_client.post(
            "/api/tasks",
            json={
                "access_key": k1,
                "email": "needqq@gmail.com",
                "password": "pw",
                "issue_desc": "反重力弹扫码验证",
            },
        )
        assert r_task.status_code == 200
        _wait_task_done(pub_client, r_task.json()["task_id"], store=store, access_key=k1)

        # Update to need_contact with EMPTY review_message -> SSOT default concise QQ contact message
        r_upd = adm_client.post(
            "/api/admin/orders/update",
            json={
                "access_key": k1,
                "email": "needqq@gmail.com",
                "review_status": "need_contact",
                "review_message": "",
            },
        )
        assert r_upd.status_code == 200
        upd = r_upd.json()["order"]
        assert upd["review_status"] == "need_contact"
        assert upd["badge"] == "需联系客服"
        assert "好友申请" in upd["effective_message"] and SUPPORT_QQ in upd["effective_message"]

        # Customer progress sees need_contact (no queue_count)
        r_prog = pub_client.post("/api/progress", json={"access_key": k1, "email": "needqq@gmail.com"})
        assert r_prog.status_code == 200
        p = r_prog.json()
        assert p["stage"] == "need_contact"
        assert p["badge"] == "需联系客服"
        assert "queue_count" not in p
        assert "好友申请" in p["message"] and SUPPORT_QQ in p["message"]

        # Admin "仅未处理" (status=processing) STILL shows need_contact, AND status=need_contact filters specifically to it
        r_unfin = adm_client.get("/api/admin/orders?status=processing")
        assert [o["access_key"] for o in r_unfin.json()["orders"]] == [k1]
        r_only = adm_client.get("/api/admin/orders?status=need_contact")
        assert [o["access_key"] for o in r_only.json()["orders"]] == [k1]

        # AutoVerifyWorker MUST NOT pick up orders manually set to need_contact
        assert store.list_auto_verify_candidates(antigravity_only=True) == []

    admin_html = STATIC_ADMIN_PATH.read_text(encoding="utf-8")
    index_html = STATIC_INDEX_PATH.read_text(encoding="utf-8")
    assert 'value="need_contact"' in admin_html
    assert "模板：需联系客服·加QQ" in admin_html
    assert SUPPORT_QQ in admin_html
    assert 'stage === "need_contact"' in index_html


def test_auto_worker_attaches_email_verified_screenshot_and_skips_unverified_shot(tmp_path: Path) -> None:
    """Fail-Closed proof attachment:
    1. When run_once succeeds with success_screenshot_has_email=True and a valid PNG, AutoVerifyWorker attaches it to review_image.
    2. When success_screenshot_has_email=False, AutoVerifyWorker marks approved WITHOUT attaching the unverified screenshot.
    """
    from tools.google_qr_sms.auto_worker import AutoVerifyWorker

    valid_png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
        b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    shot_ok = tmp_path / "ok_with_email.png"
    shot_no_email = tmp_path / "no_email.png"
    shot_ok.write_bytes(valid_png)
    shot_no_email.write_bytes(valid_png)

    store = CheckinKeyStore(
        db_path=tmp_path / "auto_img.db",
        evidence_dir=tmp_path / "ev",
        profile_base_dir=str(tmp_path / "profiles"),
    )
    k_ok, _ = _seed_order_for_auto_worker(store, tmp_path, email="okshot@gmail.com", issue_desc="反重力弹扫码验证")
    k_no, _ = _seed_order_for_auto_worker(store, tmp_path, email="noemail@gmail.com", issue_desc="反重力弹扫码验证")

    seen_kw: list[dict[str, Any]] = []

    def fake_run(**kw: Any) -> tuple[bool, dict[str, Any]]:
        seen_kw.append(dict(kw))
        name = Path(kw["profile_dir"]).name
        if name == "okshot_gmail_com":
            return True, {
                "final_status": "already_verified",
                "sender_number": "5803173710",
                "new_cards_rented": 0,
                "screenshot": str(shot_ok),
                "success_screenshot_has_email": True,
            }
        return True, {
            "final_status": "already_verified",
            "sender_number": "5803173710",
            "new_cards_rented": 0,
            "screenshot": str(shot_no_email),
            "success_screenshot_has_email": False,
        }

    worker = AutoVerifyWorker(store, run_once_fn=fake_run)
    assert worker.process_one_cycle() == 2
    assert all(kw.get("capture_success_screenshot") is True for kw in seen_kw)

    # k_ok: approved + attached review_image + customer query sees image
    info_ok = store.inspect_key(k_ok)
    assert info_ok["review_status"] == "approved"
    assert info_ok["review_image"]
    assert "已附带邮箱成功截图" in info_ok["admin_note"]
    prog_ok = store.query_progress(k_ok, "okshot@gmail.com")
    assert prog_ok["stage"] == "approved"
    assert prog_ok["has_review_image"] is True
    img_pair = store.get_review_image_bytes(k_ok, "okshot@gmail.com")
    assert img_pair is not None and img_pair[0] == valid_png and img_pair[1] == "image/png"

    # k_no: approved, but Fail-Closed did NOT attach screenshot lacking email
    info_no = store.inspect_key(k_no)
    assert info_no["review_status"] == "approved"
    assert info_no["review_image"] == ""
    assert "已附带邮箱成功截图" not in info_no["admin_note"]
    prog_no = store.query_progress(k_no, "noemail@gmail.com")
    assert prog_no["has_review_image"] is False


def test_auto_worker_propagates_totp_secret_from_db_without_logging_secret(tmp_path: Path) -> None:
    """Verify CheckinKeyStore -> AutoVerifyWorker -> run_once -> probe_fn forwards totp_secret
    and NEVER leaks raw totp_secret into google_qr_sms_runs.jsonl."""
    from tools.google_qr_sms.auto_worker import AutoVerifyWorker
    from tools.google_qr_sms.run import run_once

    secret_val = "JBSWY3DPEHPK3PXP"
    store = CheckinKeyStore(
        db_path=tmp_path / "totp_prop.db",
        evidence_dir=tmp_path / "ev",
        profile_base_dir=str(tmp_path / "profiles"),
    )
    k1 = store.create_keys(count=1, max_attempts=3)[0]
    pdir = tmp_path / "profiles" / "totpuser_gmail_com"
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "Default").mkdir(exist_ok=True)
    store.acquire_for_task(
        k1,
        "totpuser@gmail.com",
        "t-totp-1",
        password="pw",
        totp_secret=secret_val,
        issue_desc="反重力弹扫码验证",
    )
    store.finish_task(
        k1,
        "t-totp-1",
        success=True,
        message="queued",
        profile_dir=str(pdir),
    )

    cands = store.list_auto_verify_candidates(antigravity_only=True)
    assert len(cands) == 1
    assert cands[0]["totp_secret"] == secret_val

    seen_probe_totp: list[str] = []
    run_log = tmp_path / "totp_runs.jsonl"

    def fake_probe(prof: str, **kw: Any) -> dict[str, Any]:
        seen_probe_totp.append(str(kw.get("totp_secret") or ""))
        return {
            "ok": True,
            "status": "no_verification_needed",
            "logged_in": True,
            "email": "totpuser@gmail.com",
            "short_url": "",
            "qr_url": "",
            "validation_url": "",
            "qr_image": "",
            "screenshot": "",
            "message": "ok",
        }

    worker = AutoVerifyWorker(
        store,
        run_once_fn=lambda **kw: run_once(
            run_log_path=run_log,
            rejected_cards_path=tmp_path / "rej.json",
            _probe_fn=fake_probe,
            **kw,
        ),
    )
    assert worker.process_one_cycle() == 1
    assert seen_probe_totp == [secret_val]
    # 2026-12-29 Fail-Closed 纠偏：no_verification_needed 未执行过验且无截图，必须暂停写备注而非盲目标为 approved
    info_nvn = store.inspect_key(k1)
    assert info_nvn["review_status"] == "processing"
    assert info_nvn["auto_status"] == "paused"
    assert "未触发验证" in info_nvn["admin_note"]
    # 暂停后下轮不得重复拉起
    assert worker.process_one_cycle() == 0
    # Security hygiene: raw 2FA secret MUST NOT be written into JSONL run logs
    assert secret_val not in run_log.read_text(encoding="utf-8")


def test_local_admin_standalone_revoke_page_and_api_flow(tmp_path: Path) -> None:
    """Verify standalone /revoke page, inspect/revoke APIs, localhost isolation, and immediate public blocking."""
    from tools.google_qr_sms.web_server import (
        create_checkin_app,
        create_checkin_task_manager,
        create_local_admin_app,
    )

    store = CheckinKeyStore(
        db_path=tmp_path / "revoke_ui.db",
        evidence_dir=tmp_path / "ev",
        audit_log=_null_logger("t_revoke_ui"),
    )
    k1 = store.create_keys(count=1, max_attempts=5, note="正常批次1")[0]
    mgr = create_checkin_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="",
        heartbeat_timeout_sec=0.0,
    )
    pub_app = create_checkin_app(mgr, rate_limit_enabled=False)
    adm_app = create_local_admin_app(store, allow_testclient=True)

    with TestClient(pub_app) as pub_client, TestClient(adm_app) as adm_client:
        # 1) admin page links to /revoke; /revoke renders standalone page with link back to /
        r_admin = adm_client.get("/")
        assert r_admin.status_code == 200 and 'href="/revoke"' in r_admin.text
        r_rev_page = adm_client.get("/revoke")
        assert r_rev_page.status_code == 200 and "卡密作废管理" in r_rev_page.text and 'href="/"' in r_rev_page.text

        # 2) Proxy-forwarded requests are strictly blocked (403) on /revoke and revoke APIs
        assert adm_client.get("/revoke", headers={"X-Forwarded-For": "1.2.3.4"}).status_code == 403
        assert (
            adm_client.post(
                "/api/admin/keys/revoke",
                json={"access_key": k1},
                headers={"X-Real-IP": "1.2.3.4"},
            ).status_code
            == 403
        )

        # 3) Inspect nonexistent key -> 404; inspect existing key -> 200 unused
        assert adm_client.get("/api/admin/keys/inspect?access_key=GM-NOPE-0000-0000").status_code == 404
        r_ins = adm_client.get(f"/api/admin/keys/inspect?access_key={k1}")
        assert r_ins.status_code == 200
        assert r_ins.json()["key"]["status"] == "unused"
        assert r_ins.json()["key"]["note"] == "正常批次1"

        # 4) Revoke unknown key -> 404 (Fail-Closed); revoke k1 with order-id admin_note -> persisted in DB;
        #    repeat with empty note preserves existing note, repeat with extra note appends cleanly
        assert adm_client.post("/api/admin/keys/revoke", json={"access_key": "GM-NOPE-0000-0000"}).status_code == 404
        r_rev1 = adm_client.post(
            "/api/admin/keys/revoke",
            json={"access_key": k1, "reason": "售后退款作废", "admin_note": "订单号 2026122800999，买家全额退款"},
        )
        assert r_rev1.status_code == 200
        d1 = r_rev1.json()
        assert d1["ok"] is True and d1["already_revoked"] is False
        assert d1["key"]["status"] == "revoked"
        assert d1["key"]["last_error"] == "售后退款作废"
        assert d1["key"]["admin_note"] == "订单号 2026122800999，买家全额退款"
        assert store.inspect_key(k1)["admin_note"] == "订单号 2026122800999，买家全额退款"

        r_rev2 = adm_client.post("/api/admin/keys/revoke", json={"access_key": k1})
        assert r_rev2.status_code == 200 and r_rev2.json()["already_revoked"] is True
        assert r_rev2.json()["key"]["admin_note"] == "订单号 2026122800999，买家全额退款"

        r_rev3 = adm_client.post("/api/admin/keys/revoke", json={"access_key": k1, "admin_note": "补充：已核对财务"})
        assert r_rev3.status_code == 200 and r_rev3.json()["already_revoked"] is True
        assert "订单号 2026122800999" in r_rev3.json()["key"]["admin_note"]
        assert "补充：已核对财务" in r_rev3.json()["key"]["admin_note"]
        assert adm_client.get(f"/api/admin/keys/inspect?access_key={k1}").json()["key"]["admin_note"] == r_rev3.json()["key"]["admin_note"]

        # 5) Public submit & progress immediately reject the revoked key with 403
        r_pub_task = pub_client.post(
            "/api/tasks",
            json={"access_key": k1, "email": "refund@gmail.com", "password": "pw"},
        )
        assert r_pub_task.status_code == 403
        assert "失效" in r_pub_task.json()["detail"] or "停用" in r_pub_task.json()["detail"]

        r_pub_prog = pub_client.post(
            "/api/progress",
            json={"access_key": k1, "email": "refund@gmail.com"},
        )
        assert r_pub_prog.status_code == 403


def test_customer_supplement_info_flow_privacy_and_totp_sync(tmp_path: Path) -> None:
    """Verify end-to-end customer supplement submission on need_contact orders:
    1. Rejects wrong email (403), 6-digit one-time code under totp_secret (400), and completed orders (400).
    2. Accepts valid Base32 totp_secret -> saves supplement_info, appends admin_note, syncs verify_logs.totp_secret,
       and flips need_contact back to processing.
    3. Public /api/progress exposes has_supplement_info=True and NEVER leaks raw secret/backup code.
    4. Local admin /api/admin/orders exposes both supplement_info and synced totp_secret.
    """
    from tools.google_qr_sms.web_server import (
        STATIC_ADMIN_PATH,
        STATIC_INDEX_PATH,
        create_checkin_app,
        create_checkin_task_manager,
        create_local_admin_app,
    )

    store = CheckinKeyStore(
        db_path=tmp_path / "supp.db",
        evidence_dir=tmp_path / "ev",
        audit_log=_null_logger("t_supp"),
    )
    k1 = store.create_keys(count=1, max_attempts=3)[0]

    def fake_login(**kw):
        return GoogleLoginResult(False, "触发扫码", kw["profile_base_dir"], error_tag="qr_verify")

    mgr = create_checkin_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="",
        task_runner=fake_login,
        heartbeat_timeout_sec=0.0,
    )
    pub_app = create_checkin_app(mgr, rate_limit_enabled=False)
    adm_app = create_local_admin_app(store, allow_testclient=True)

    with TestClient(pub_app) as pub_client, TestClient(adm_app) as adm_client:
        r_task = pub_client.post(
            "/api/tasks",
            json={"access_key": k1, "email": "need2fa@gmail.com", "password": "pw"},
        )
        assert r_task.status_code == 200
        _wait_task_done(pub_client, r_task.json()["task_id"], store=store, access_key=k1)

        # Operator marks need_contact
        assert (
            adm_client.post(
                "/api/admin/orders/update",
                json={"access_key": k1, "review_status": "need_contact", "review_message": "请补充 2FA"},
            ).status_code
            == 200
        )

        # Wrong email -> 403 without leaking bound email
        r_bad_email = pub_client.post(
            "/api/supplement",
            json={
                "access_key": k1,
                "email": "intruder@gmail.com",
                "supplement_type": "totp_secret",
                "supplement_value": "JBSWY3DPEHPK3PXP",
            },
        )
        assert r_bad_email.status_code == 403
        assert "need2fa@gmail.com" not in r_bad_email.json()["detail"]

        # One-time 6-digit code under totp_secret -> 400 with beginner-friendly hint
        r_6digit = pub_client.post(
            "/api/supplement",
            json={
                "access_key": k1,
                "email": "need2fa@gmail.com",
                "supplement_type": "totp_secret",
                "supplement_value": "123 456",
            },
        )
        assert r_6digit.status_code == 400
        assert "不能填写 6 位" in r_6digit.json()["detail"]

        # Valid Base32 totp_secret -> 200, flips need_contact -> processing, syncs verify_logs.totp_secret
        r_ok1 = pub_client.post(
            "/api/supplement",
            json={
                "access_key": k1,
                "email": "need2fa@gmail.com",
                "supplement_type": "totp_secret",
                "supplement_value": "JBSW Y3DP EHPK 3PXP",
            },
        )
        assert r_ok1.status_code == 200
        assert r_ok1.json()["ok"] is True
        assert r_ok1.json()["stage"] == "processing"

        # Can also append a backup code while in processing
        r_ok2 = pub_client.post(
            "/api/supplement",
            json={
                "access_key": k1,
                "email": "need2fa@gmail.com",
                "supplement_type": "backup_code",
                "supplement_value": "88991122 33445566",
            },
        )
        assert r_ok2.status_code == 200

        # Public progress: stage back to processing, has_supplement_info=True, ZERO raw secret leakage!
        p_after = pub_client.post("/api/progress", json={"access_key": k1, "email": "need2fa@gmail.com"}).json()
        assert p_after["stage"] == "processing"
        assert p_after["has_supplement_info"] is True
        p_dump = json.dumps(p_after, ensure_ascii=False)
        assert "JBSW" not in p_dump and "88991122" not in p_dump

        # Local admin sees supplement_info, synced totp_secret, and admin_note
        adm_orders = adm_client.get("/api/admin/orders?status=processing").json()["orders"]
        assert len(adm_orders) == 1
        o = adm_orders[0]
        assert o["totp_secret"] == "JBSWY3DPEHPK3PXP"
        assert "2FA 验证器密钥：JBSW Y3DP EHPK 3PXP" in o["supplement_info"]
        assert "8 位备用验证码：88991122 33445566" in o["supplement_info"]
        assert "客户补料" in o["admin_note"]

        # Once approved, further supplements are rejected 400
        adm_client.post("/api/admin/orders/update", json={"access_key": k1, "review_status": "approved"})
        assert (
            pub_client.post(
                "/api/supplement",
                json={
                    "access_key": k1,
                    "email": "need2fa@gmail.com",
                    "supplement_type": "other",
                    "supplement_value": "extra info",
                },
            ).status_code
            == 400
        )

    idx_html = STATIC_INDEX_PATH.read_text(encoding="utf-8")
    adm_html = STATIC_ADMIN_PATH.read_text(encoding="utf-8")
    assert "progress-supplement-box" in idx_html and "/api/supplement" in idx_html
    assert "2FA 验证器密钥（推荐）" in idx_html and "8 位备用验证码" in idx_html
    assert "模板：需补验证资料（自助提交）" in adm_html and "已补资料" in adm_html


def test_force_rent_new_skips_active_cards_while_keeping_safety_gates(tmp_path: Path) -> None:
    """Verify force_rent_new=True:
    1. Skips existing active rentals and directly rents 1 new $2.00 card (with explicit rent_reason).
    2. Still enforces Gate 1 (non-US target rejected before renting) and Gate 3 (insufficient balance).
    3. Propagates cleanly from run_once(short_url=..., force_rent_new=True).
    """
    from tools.google_qr_sms.run import run_once
    from tools.google_qr_sms.textverified_sender import (
        AccountInfo,
        ActiveRental,
        TextVerifiedConfig,
        TextVerifiedError,
        TextVerifiedSender,
    )

    cfg = TextVerifiedConfig(api_key="k", api_username="u@example.com")
    sender = TextVerifiedSender(cfg, audit_log_path=tmp_path / "sms.jsonl")

    listed_called = [0]
    rented_called = [0]
    sent_via: list[str] = []
    sender.list_active_googlesend_rentals = lambda: listed_called.__setitem__(0, listed_called[0] + 1) or [  # type: ignore[method-assign]
        ActiveRental(reservation_id="ren-existing", number="5803173710", service_name="googlesend", state="nonrenewableActive")
    ]
    sender.get_account_info = lambda: AccountInfo(username="u@example.com", balance=10.0)  # type: ignore[method-assign]
    sender.create_googlesend_1day_rental = lambda **_kw: (  # type: ignore[method-assign]
        rented_called.__setitem__(0, rented_called[0] + 1)
        or ActiveRental(reservation_id="ren-brand-new", number="6505559999", service_name="googlesend", state="nonrenewableActive")
    )
    sender._send_via_reservation = lambda rid, to, body: sent_via.append(f"{rid}->{to}")  # type: ignore[method-assign]

    # 1) US shortcode + force_rent_new=True -> skips existing card completely, rents brand-new card!
    res = sender.send_sms("96831", "Send this message without editing. (ABC123)", force_rent_new=True)
    assert res.rented_new is True
    assert res.sender_number == "6505559999"
    assert "force_rent_new=True" in res.rent_reason
    assert listed_called[0] == 0
    assert rented_called[0] == 1
    assert sent_via == ["ren-brand-new->96831"]

    # 2) Non-US target (+32 Belgium) + force_rent_new=True -> STILL blocked by Gate 1 before renting!
    with pytest.raises(TextVerifiedError) as exc_non_us:
        sender.send_sms("+32460252223", "Send this. (XYZ)", force_rent_new=True)
    assert exc_non_us.value.code == "uncertain_auto_rent"
    assert rented_called[0] == 1  # did NOT rent!

    # 3) run_once(short_url=..., force_rent_new=True) forwards force_rent_new=True to send_fn
    seen_send_kw: list[dict[str, Any]] = []

    def fake_send(recipient, body, **kw):
        seen_send_kw.append(dict(kw))
        return SmsDispatchResult(
            reservation_id="ren-new2",
            sender_number="6505558888",
            send_to="96831",
            recipient_raw=recipient,
            body=body,
            target_kind="us_shortcode",
            rented_new=True,
            rent_reason="force_rent_new=True",
            attempts=(CardAttempt("ren-new2", "6505558888", True, rented_new=True),),
        )

    ok, rec = run_once(
        short_url="g.co/verify/ForceNew1",
        executor="textverified",
        send_sms=True,
        force_rent_new=True,
        show_browser=False,
        run_log_path=tmp_path / "force.jsonl",
        rejected_cards_path=tmp_path / "rej.json",
        _extract_fn=_make_fake_extract(recipient="96831"),
        _send_fn=fake_send,
    )
    assert ok is True
    assert rec["force_rent_new"] is True
    assert rec["rented_new"] is True
    assert seen_send_kw and seen_send_kw[0].get("force_rent_new") is True

    # 4) TextVerified upstream "Out of stock or unavailable." maps cleanly to explicit out_of_stock error
    sender2 = TextVerifiedSender(cfg, audit_log_path=tmp_path / "sms_oos.jsonl")
    sender2._request_json = lambda *a, **k: (_ for _ in ()).throw(  # type: ignore[method-assign]
        TextVerifiedError("api_error", "HTTP 400: Out of stock or unavailable.", status_code=400)
    )
    with pytest.raises(TextVerifiedError) as exc_oos:
        sender2.create_googlesend_1day_rental()
    assert exc_oos.value.code == "out_of_stock"
    assert "暂无可用现货" in exc_oos.value.message


# ---------------------------------------------------------------------------
# Online SMS client, local HS key pool & normal-login QR->SMS fallback switch
# ---------------------------------------------------------------------------


def test_local_sms_code_pool_atomic_pop_return_and_audit(tmp_path: Path):
    from tools.google_qr_sms.online_sms_client import LocalSmsCodePool, OnlineSmsError

    codes_file = tmp_path / "online_sms_codes.txt"
    audit_file = tmp_path / "online_sms_codes_used.jsonl"
    codes_file.write_text(
        "# 线上短信卡密池\n\n  hs-aaaa-1111-bbbb  \nHS-CCCC-2222-DDDD\n",
        encoding="utf-8",
    )

    pool = LocalSmsCodePool(codes_file, audit_log_path=audit_file)
    assert pool.count_remaining() == 2

    first = pool.pop_code()
    assert first == "HS-AAAA-1111-BBBB"
    assert pool.count_remaining() == 1

    # Return unconsumed code cleanly back to top (and verify duplicate return is ignored)
    pool.return_code(first)
    pool.return_code(first)
    assert pool.count_remaining() == 2
    assert pool.pop_code() == "HS-AAAA-1111-BBBB"
    assert pool.pop_code() == "HS-CCCC-2222-DDDD"
    assert pool.count_remaining() == 0

    with pytest.raises(OnlineSmsError) as empty_exc:
        pool.pop_code()
    assert empty_exc.value.code == "EMPTY_POOL"

    pool.append_audit({"action": "acquired", "code": "HS-AAAA-1111-BBBB"})
    logged = [json.loads(ln) for ln in audit_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(logged) == 1
    assert logged[0]["action"] == "acquired"


def test_online_sms_client_and_provider_against_real_hero_sms_app(tmp_path: Path):
    """End-to-end contract test wiring OnlineSmsPhoneProvider directly into real tools.hero_sms FastAPI app."""
    from tools.hero_sms.client import Activation, HeroSmsError, StatusResult
    from tools.hero_sms.config import DEFAULT_PLANS
    from tools.hero_sms.service import HeroSmsService
    from tools.hero_sms.store import SmsStore
    from tools.hero_sms.web_server import IpGuard, create_app as create_hero_sms_app
    from tools.google_qr_sms.online_sms_client import (
        LocalSmsCodePool,
        OnlineSmsError,
        OnlineSmsPhoneProvider,
        OnlineSmsServiceClient,
    )

    class StubHeroUpstream:
        def __init__(self) -> None:
            self.buy_calls = 0
            self.poll_calls: dict[str, int] = {}
            self.fail_buy_with: Optional[HeroSmsError] = None

        def request_number(self, service, country_id, **kwargs):
            if self.fail_buy_with is not None:
                raise self.fail_buy_with
            self.buy_calls += 1
            return Activation(
                activation_id=f"act-{self.buy_calls}",
                service=service,
                country_id=country_id,
                operator="",
                phone_full=f"4851000000{self.buy_calls}",
                dial_code="+48",
                phone_local=f"51000000{self.buy_calls}",
                cost_usd=0.12,
            )

        def get_status(self, activation_id: str) -> StatusResult:
            cnt = self.poll_calls.get(activation_id, 0) + 1
            self.poll_calls[activation_id] = cnt
            if cnt >= 2:
                return StatusResult(state="received", code="847291", text="G-847291 is your Google verification code.")
            return StatusResult(state="waiting")

        def complete_activation(self, activation_id: str) -> bool:
            return True

        def cancel_activation(self, activation_id: str) -> bool:
            return True

    hero_store = SmsStore(str(tmp_path / "hero_test.db"))
    valid_codes = hero_store.create_codes(count=3, plan_id="google", max_swaps=5, note="contract_test")
    # Mark one code as already completed to verify provider skips stale completed codes
    hero_store.record_new_activation(
        valid_codes[0],
        activation_id="act-old",
        service="go",
        country_id=15,
        operator="",
        phone_full="48500000000",
        dial_code="+48",
        phone_local="500000000",
        cost_usd=0.10,
        expires_at=9999999999,
        now=1000,
    )
    hero_store.mark_received(valid_codes[0], "act-old", sms_code="111111", sms_text="G-111111", now=1010)

    upstream = StubHeroUpstream()
    hero_svc = HeroSmsService(client=upstream, store=hero_store, plans=DEFAULT_PLANS)  # type: ignore[arg-type]
    hero_app = create_hero_sms_app(service=hero_svc, ip_guard=IpGuard(write_limit=100, poll_limit=200))

    # Bridge sync OnlineSmsServiceClient directly to real hero_sms FastAPI app via TestClient transport
    hero_tc = TestClient(hero_app)

    def _dispatch(request: httpx.Request) -> httpx.Response:
        rel = str(request.url.raw_path.decode("ascii"))
        r = hero_tc.request(
            request.method,
            rel,
            content=request.content,
            headers={"Content-Type": "application/json"},
        )
        return httpx.Response(r.status_code, content=r.content, headers=dict(r.headers))

    codes_file = tmp_path / "pool.txt"
    audit_file = tmp_path / "audit.jsonl"
    codes_file.write_text(
        "\n".join(["HS-DEAD-0000-0000", valid_codes[0], valid_codes[1], valid_codes[2]]) + "\n",
        encoding="utf-8",
    )

    pool = LocalSmsCodePool(codes_file, audit_log_path=audit_file)
    client = OnlineSmsServiceClient(base_url="https://sms.test", transport=httpx.MockTransport(_dispatch))
    provider = OnlineSmsPhoneProvider(pool=pool, client=client, poll_interval_sec=1.0)

    assert client.health()["ok"] is True

    # 1. Each acquire_next_number consumes exactly 1 key (unified retry counter owned by caller):
    #    - HS-DEAD raises INVALID_CODE (retryable_with_new_key=True)
    with pytest.raises(OnlineSmsError) as dead_exc:
        provider.acquire_next_number(context_label="alice@gmail.com")
    assert dead_exc.value.code == "INVALID_CODE"
    assert dead_exc.value.retryable_with_new_key is True
    assert dead_exc.value.channel_blocked is False
    assert pool.count_remaining() == 3

    #    - valid_codes[0] (already completed) raises CODE_ALREADY_COMPLETED (retryable_with_new_key=True)
    with pytest.raises(OnlineSmsError) as done_exc:
        provider.acquire_next_number(context_label="alice@gmail.com")
    assert done_exc.value.code == "CODE_ALREADY_COMPLETED"
    assert done_exc.value.retryable_with_new_key is True
    assert pool.count_remaining() == 2

    #    - valid_codes[1] succeeds cleanly!
    num = provider.acquire_next_number(context_label="alice@gmail.com")
    assert num.redeem_code == valid_codes[1]
    assert num.dial_code == "+48"
    assert num.e164 == "+48510000001"
    assert num.status == "waiting"
    assert pool.count_remaining() == 1

    # 2. Poll waits through "waiting" and returns extracted SMS code once "received"
    received_code = client.wait_for_code(
        num.redeem_code,
        timeout_sec=10.0,
        poll_interval_sec=1.0,
        sleep_fn=lambda _: None,
    )
    assert received_code is not None
    assert received_code.sms_code == "847291"

    # 3. Upstream NO_NUMBERS returns the unconsumed last key back to the pool immediately
    upstream.fail_buy_with = HeroSmsError("NO_NUMBERS", "缺号")
    with pytest.raises(OnlineSmsError) as no_num_exc:
        provider.acquire_next_number(context_label="bob@gmail.com")
    assert no_num_exc.value.code == "NO_NUMBERS"
    assert no_num_exc.value.code_unconsumed is True
    assert no_num_exc.value.channel_blocked is True
    assert pool.count_remaining() == 1  # valid_codes[2] safely returned to pool!
    client.close()


def test_qr_handoff_independent_budget_and_auto_approve_with_email_proof(tmp_path: Path):
    """Verify:
    1. Hitting QR immediately finishes Phase 1 (user gets green queued screen & 5-min login timer stops).
    2. Phase 2 continues running PAST Phase 1's max_task_duration_sec without being timed out!
    3. Confirmed success WITH email visible in PNG -> auto-approves, saves PNG evidence, writes admin_note.
    4. Confirmed login WITHOUT email visible in PNG (or failure) -> Fail-Closed keeps processing & writes admin_note.
    """
    import threading

    from tools.google_login.web_server import CreateTaskRequest
    from tools.google_qr_sms.web_server import (
        ONLINE_SMS_WAIT_TIMEOUT_SEC,
        create_checkin_task_manager,
    )

    assert ONLINE_SMS_WAIT_TIMEOUT_SEC == 60.0

    # Minimal valid 1x1 PNG bytes
    valid_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    proof_png_path = tmp_path / "proof_with_email.png"
    proof_png_path.write_bytes(valid_png)
    fail_png_path = tmp_path / "fail_shot.png"
    fail_png_path.write_bytes(valid_png)

    store = CheckinKeyStore(
        db_path=tmp_path / "handoff_test.db",
        audit_log=_null_logger("handoff_test"),
        evidence_dir=tmp_path / "evidence",
    )
    keys = store.create_keys(count=3, max_attempts=5)

    class DummyProvider:
        def count_remaining_codes(self) -> int:
            return 10

    scenario_box = {"mode": "approve_with_email"}
    bg_done_events: dict[str, threading.Event] = {}

    def fake_login_with_handoff(
        email: str,
        password: str,
        totp_secret: str = "",
        *,
        profile_base_dir: str = "",
        proxy: Optional[str] = None,
        headless: bool = True,
        interaction_timeout_sec: float = 30.0,
        max_task_duration_sec: float = 0.25,
        controller: Any = None,
        qr_sms_fallback_provider: Any = None,
        qr_sms_max_attempts: int = 5,
        qr_sms_wait_timeout_sec: float = 60.0,
        on_qr_handoff: Any = None,
        on_qr_sms_complete: Any = None,
    ) -> GoogleLoginResult:
        assert qr_sms_fallback_provider is not None
        assert qr_sms_wait_timeout_sec == 60.0
        assert callable(on_qr_handoff) and callable(on_qr_sms_complete)

        # Phase 1 hits QR immediately -> hand off to background!
        on_qr_handoff(str(tmp_path / "prof"), str(fail_png_path))

        # Sleep LONGER than max_task_duration_sec (0.25s) to prove Phase 1 timer was cancelled!
        time.sleep(0.45)

        mode = scenario_box["mode"]
        if mode == "approve_with_email":
            on_qr_sms_complete(
                {
                    "ok": True,
                    "status": "verified",
                    "attempts_used": 2,
                    "max_attempts": 5,
                    "redeem_code_mask": "HS-TEST****0002",
                    "phone_tail": "尾号0222",
                    "detail": "第 2/5 次短信验证通过",
                    "screenshot_path": str(proof_png_path),
                    "screenshot_has_email": True,
                }
            )
            bg_done_events[email].set()
            return GoogleLoginResult(True, "ok", str(tmp_path / "prof"), str(proof_png_path))
        if mode == "login_no_email_shot":
            on_qr_sms_complete(
                {
                    "ok": True,
                    "status": "verified",
                    "attempts_used": 1,
                    "max_attempts": 5,
                    "redeem_code_mask": "HS-TEST****0003",
                    "phone_tail": "尾号0333",
                    "detail": "第 1/5 次短信验证通过",
                    "screenshot_path": str(proof_png_path),
                    "screenshot_has_email": False,
                }
            )
            bg_done_events[email].set()
            return GoogleLoginResult(True, "ok", str(tmp_path / "prof"), str(proof_png_path))
        on_qr_sms_complete(
            {
                "ok": False,
                "status": "failed",
                "attempts_used": 5,
                "max_attempts": 5,
                "redeem_code_mask": "-",
                "phone_tail": "-",
                "detail": "自动手机短信验证未通过（共尝试 5/5 次）",
                "screenshot_path": str(fail_png_path),
                "screenshot_has_email": False,
            }
        )
        bg_done_events[email].set()
        return GoogleLoginResult(False, "qr", str(tmp_path / "prof"), str(fail_png_path), error_tag="qr_verify")

    mgr = create_checkin_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="",
        max_task_duration_sec=0.25,  # Short Phase 1 budget to prove Phase 2 is independent!
        task_runner=fake_login_with_handoff,
        antigravity_oauth_enabled=False,
        login_sms_fallback_enabled=True,
        login_sms_auto_update_status=True,
        login_sms_provider=DummyProvider(),
    )

    # Case 1: Confirmed success WITH visible email screenshot -> auto-approved + PNG attached + admin_note!
    scenario_box["mode"] = "approve_with_email"
    bg_done_events["ok_email@gmail.com"] = threading.Event()
    tid1 = mgr.create_task(
        CreateTaskRequest(
            access_key=keys[0],
            email="ok_email@gmail.com",
            password="pw",
            issue_desc="正常谷歌登录弹验证",
        ),
        client_ip="127.0.0.1",
    )
    # Frontend turns green immediately on Phase 1 handoff (well before 0.45s Phase 2 finishes!)
    deadline = time.monotonic() + 2.0
    snap1 = {}
    while time.monotonic() < deadline:
        snap1 = mgr.get_task_snapshot(tid1)
        if snap1.get("state") == "success":
            break
        time.sleep(0.02)
    assert snap1.get("state") == "success"
    assert snap1.get("timed_out") is False
    assert bg_done_events["ok_email@gmail.com"].wait(timeout=3.0)
    time.sleep(0.05)

    info1 = store.inspect_key(keys[0])
    assert info1 is not None
    assert info1["review_status"] == "approved"
    assert "自动更新前台状态为「验证已通过」" in info1["admin_note"]
    assert "HS-TEST****0002" in info1["admin_note"]
    img_pair = store.get_review_image_bytes(keys[0], "ok_email@gmail.com")
    assert img_pair is not None and img_pair[0] == valid_png

    # Case 2: Logged in but screenshot did NOT visually confirm email -> Fail-Closed stays processing + admin_note!
    scenario_box["mode"] = "login_no_email_shot"
    bg_done_events["no_email@gmail.com"] = threading.Event()
    mgr.create_task(
        CreateTaskRequest(
            access_key=keys[1],
            email="no_email@gmail.com",
            password="pw",
            issue_desc="正常谷歌登录弹验证",
        ),
        client_ip="127.0.0.1",
    )
    assert bg_done_events["no_email@gmail.com"].wait(timeout=3.0)
    time.sleep(0.05)

    info2 = store.inspect_key(keys[1])
    assert info2 is not None
    assert info2["review_status"] == "processing"
    assert "未能确认截图内露出客户邮箱" in info2["admin_note"]
    assert store.get_review_image_bytes(keys[1], "no_email@gmail.com") is None

    # Case 3: Failed 5/5 attempts -> stays processing + admin_note records details & screenshot name!
    scenario_box["mode"] = "failed_5"
    bg_done_events["fail5@gmail.com"] = threading.Event()
    mgr.create_task(
        CreateTaskRequest(
            access_key=keys[2],
            email="fail5@gmail.com",
            password="pw",
            issue_desc="正常谷歌登录弹验证",
        ),
        client_ip="127.0.0.1",
    )
    assert bg_done_events["fail5@gmail.com"].wait(timeout=3.0)
    time.sleep(0.05)

    info3 = store.inspect_key(keys[2])
    assert info3 is not None
    assert info3["review_status"] == "processing"
    assert "5/5" in info3["admin_note"]
    assert "fail_shot.png" in info3["admin_note"]


def test_normal_login_sms_fallback_switch_default_off_and_issue_gating(tmp_path: Path):
    import threading

    from tools.google_login.web_server import CreateTaskRequest
    from tools.google_qr_sms.web_server import (
        ANTIGRAVITY_OAUTH_ON_LOGIN_ENABLED,
        AUTO_LOGIN_SMS_AUTO_UPDATE_STATUS,
        AUTO_LOGIN_SMS_FALLBACK_ENABLED,
        create_checkin_task_manager,
    )

    # 1. Production rollout switches: automatic QR->SMS ON, Antigravity OAuth on login ON;
    #    AUTO_LOGIN_SMS_AUTO_UPDATE_STATUS=True only auto-closes verified_disabled (with email proof), never normal login!
    assert AUTO_LOGIN_SMS_FALLBACK_ENABLED is True
    assert AUTO_LOGIN_SMS_AUTO_UPDATE_STATUS is True
    assert ANTIGRAVITY_OAUTH_ON_LOGIN_ENABLED is True

    store = CheckinKeyStore(db_path=tmp_path / "checkin_switch.db", audit_log=_null_logger("switch_test"))
    keys = store.create_keys(count=4, max_attempts=5)

    captured_calls: list[dict[str, Any]] = []

    def fake_login_runner(
        email: str,
        password: str,
        totp_secret: str = "",
        *,
        profile_base_dir: str = "",
        proxy: Optional[str] = None,
        headless: bool = True,
        interaction_timeout_sec: float = 30.0,
        max_task_duration_sec: float = 300.0,
        controller: Any = None,
        qr_sms_fallback_provider: Any = None,
        qr_sms_max_attempts: int = 5,
        qr_sms_wait_timeout_sec: float = 75.0,
    ) -> GoogleLoginResult:
        captured_calls.append(
            {
                "email": email,
                "provider": qr_sms_fallback_provider,
                "max_attempts": qr_sms_max_attempts,
                "wait_timeout": qr_sms_wait_timeout_sec,
            }
        )
        return GoogleLoginResult(True, "ok", str(tmp_path / "prof"))

    class DummyProvider:
        def __init__(self, remaining: int = 5) -> None:
            self.remaining = remaining

        def count_remaining_codes(self) -> int:
            return self.remaining

    def _run_and_wait(mgr, req: CreateTaskRequest) -> None:
        tid = mgr.create_task(req, client_ip="127.0.0.1")
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            snap = mgr.get_task_snapshot(tid)
            if snap and snap.get("state") in ("success", "failed"):
                return
            time.sleep(0.02)
        raise AssertionError("Task did not settle in time")

    # 3. Switch explicitly OFF: even "正常谷歌登录弹验证" receives provider=None
    dummy = DummyProvider(remaining=10)
    mgr_off = create_checkin_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="",
        task_runner=fake_login_runner,
        login_sms_fallback_enabled=False,
        login_sms_provider=dummy,
    )
    _run_and_wait(
        mgr_off,
        CreateTaskRequest(
            access_key=keys[0],
            email="u0@gmail.com",
            password="pw",
            issue_desc="正常谷歌登录弹验证",
        ),
    )
    assert captured_calls[-1]["provider"] is None

    # 4. Switch ON + "正常谷歌登录弹验证" -> injects provider!
    mgr_on = create_checkin_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="",
        task_runner=fake_login_runner,
        login_sms_fallback_enabled=True,
        login_sms_provider=dummy,
        login_sms_max_attempts=5,
    )
    _run_and_wait(
        mgr_on,
        CreateTaskRequest(
            access_key=keys[1],
            email="u1@gmail.com",
            password="pw",
            issue_desc="正常谷歌登录弹验证",
        ),
    )
    assert captured_calls[-1]["provider"] is dummy
    assert captured_calls[-1]["max_attempts"] == 5

    # 5. Switch ON + "反重力弹扫码验证" -> ALSO injects provider (unified auto-SMS for all orders regardless of issue_desc!)
    _run_and_wait(
        mgr_on,
        CreateTaskRequest(
            access_key=keys[2],
            email="u2@gmail.com",
            password="pw",
            issue_desc="反重力弹扫码验证",
        ),
    )
    assert captured_calls[-1]["provider"] is dummy

    # 6. Switch ON + empty pool (0 codes left) -> gracefully skips injection (provider=None)
    dummy.remaining = 0
    _run_and_wait(
        mgr_on,
        CreateTaskRequest(
            access_key=keys[3],
            email="u3@gmail.com",
            password="pw",
            issue_desc="正常谷歌登录弹验证",
        ),
    )
    assert captured_calls[-1]["provider"] is None


def test_qr_to_sms_fallback_empirical_iap_dom_return_retry_and_out_of_quota_stop(monkeypatch):
    """Regression test reproducing exact 2026-12-29 live Google IAP DOM facts:
    1. Real SMS input is `input#idvAnyPhonePin` (`name="pin"`) with external `G-` prefix (not `idvPin`).
    2. Attempt #1 rejected on `/challenge/iap` leaves stale `[role="alert"]`; Attempt #2 succeeds into `/verify`.
    3. On 60s SMS timeout on `/verify`, NEVER clicks `Try another way` (which locks session into `/error`);
       instead returns via `page.goto(saved_phone_input_url)` so Attempt #3 succeeds with `G-847291` -> `847291`.
    4. When `#assistiveActionOutOfQuota` / disabled `Next` / `/challenge/iap/error` appears (ZH or EN),
       immediately stops burning keys on Attempt #1 instead of looping 5 times.
    """
    from dataclasses import dataclass
    import tools.google_login.login as login_mod

    monkeypatch.setattr(login_mod, "_human_pause", lambda *a, **k: None)
    monkeypatch.setattr(login_mod, "_save_screenshot", lambda *a, **k: "mock_shot.png")

    @dataclass
    class _MockSmsNum:
        redeem_code: str
        phone_full: str
        dial_code: str
        country_name: str

        @property
        def e164(self) -> str:
            return f"+{self.phone_full}"

    class _FakeLoc:
        def __init__(self, page: "_IapMockPage", key: str, text: str = "", attrs: Optional[dict[str, str]] = None) -> None:
            self._page = page
            self._key = key
            self._text = text
            self._attrs = dict(attrs or {})

        @property
        def first(self) -> "_FakeLoc":
            return self

        def count(self) -> int:
            return 1 if self._page._is_key_visible(self._key) else 0

        def is_visible(self, timeout: int = 200) -> bool:
            return self.count() > 0

        def wait_for(self, state: str = "visible", timeout: int = 10000) -> None:
            return None

        def scroll_into_view_if_needed(self, timeout: int = 4000) -> None:
            return None

        def bounding_box(self) -> None:
            return None

        def inner_text(self, timeout: int = 300) -> str:
            return self._page._text_for(self._key, self._text)

        def input_value(self, timeout: int = 1500) -> str:
            return self._page.input_values.get(self._key, "")

        def get_attribute(self, name: str) -> Optional[str]:
            return self._page._attr_for(self._key, name, self._attrs)

        def locator(self, sub: str) -> "_FakeGroup":
            return _FakeGroup([])

        def click(self, timeout: int = 10000) -> None:
            self._page._on_click(self._key)

        def press(self, key: str, timeout: int = 3000) -> None:
            if key == "Backspace":
                self._page.input_values[self._key] = ""
            elif key == "Enter":
                self._page._on_click("submit_enter")

        def press_sequentially(self, chunk: str, delay: int = 50, timeout: int = 30000) -> None:
            self._page.input_values[self._key] = self._page.input_values.get(self._key, "") + chunk

    class _FakeGroup:
        def __init__(self, items: list[_FakeLoc]) -> None:
            self._items = items

        @property
        def first(self) -> _FakeLoc:
            return self._items[0] if self._items else _FakeLoc(_NullPage(), "__missing__")  # type: ignore[arg-type]

        def count(self) -> int:
            return len(self._items)

        def nth(self, idx: int) -> _FakeLoc:
            return self._items[idx]

        def filter(self, has_text: Any = None) -> "_FakeGroup":
            if has_text is None:
                return self
            matched = [it for it in self._items if has_text.search(it.inner_text())]
            return _FakeGroup(matched)

    class _NullPage:
        input_values: dict[str, str] = {}

        def _is_key_visible(self, key: str) -> bool:
            return False

        def _text_for(self, key: str, default: str) -> str:
            return default

        def _attr_for(self, key: str, name: str, attrs: dict[str, str]) -> Optional[str]:
            return None

        def _on_click(self, key: str) -> None:
            return None

    class _IapMockPage:
        def __init__(self, *, mode: str) -> None:
            self.mode = mode  # "retry_then_pass" | "out_of_quota_en"
            self.phone_url = "https://accounts.google.com/v3/signin/challenge/iap?TL=LIVE_TOKEN&cid=6"
            self.verify_url = "https://accounts.google.com/v3/signin/challenge/iap/verify?TL=LIVE_TOKEN&cid=6"
            self.url = "https://accounts.google.com/v3/signin/challenge/iap/qrcode?TL=LIVE_TOKEN&cid=6"
            self.stage = "qr"
            self.body_text = "Verify it's you\nScan the QR code\ng.co/verify/Mock123\nTry another way"
            self.alert_text = ""
            self.next_disabled = False
            self.out_of_quota_visible = False
            self.input_values: dict[str, str] = {}
            self.phone_submits = 0
            self.goto_history: list[str] = []
            self.clicked_try_another_on_verify = False
            self.ctx_cookies: list[dict[str, str]] = []

        def is_closed(self) -> bool:
            return False

        def cookies(self, urls: Any = None) -> list[dict[str, str]]:
            return list(self.ctx_cookies)

        def goto(self, target_url: str, wait_until: str = "domcontentloaded", timeout: int = 30000) -> None:
            self.goto_history.append(target_url)
            if target_url == self.phone_url:
                self.stage = "phone"
                self.url = self.phone_url
                self.input_values["input#phoneNumberId"] = ""
                self.body_text = "Verify it's you\nEnter a phone number to get a text message\nNext\nTry another way"

        def _is_key_visible(self, key: str) -> bool:
            if key == "body":
                return True
            if key == "input#phoneNumberId":
                return self.stage == "phone"
            if key in ("input#idvAnyPhonePin", 'input[name="pin"]'):
                return self.stage == "verify"
            if key == "#assistiveActionOutOfQuota":
                return self.out_of_quota_visible
            if key == '[role="alert"]':
                return bool(self.alert_text)
            if key == "btn_try_another":
                return self.stage in ("qr", "phone", "verify")
            if key == "btn_next":
                return self.stage in ("phone", "verify")
            return False

        def _text_for(self, key: str, default: str) -> str:
            if key == "body":
                return self.body_text
            if key == '[role="alert"]':
                return self.alert_text
            return default

        def _attr_for(self, key: str, name: str, attrs: dict[str, str]) -> Optional[str]:
            if key == "btn_next" and name == "aria-disabled":
                return "true" if self.next_disabled else None
            if key in ("input#idvAnyPhonePin", 'input[name="pin"]'):
                return {"id": "idvAnyPhonePin", "name": "pin", "type": "tel"}.get(name)
            return attrs.get(name)

        def locator(self, sel: str) -> _FakeGroup:
            if sel == "body":
                return _FakeGroup([_FakeLoc(self, "body")])
            if sel in ("input#phoneNumberId", "input#idvAnyPhonePin", 'input[name="pin"]', "#assistiveActionOutOfQuota", '[role="alert"]'):
                return _FakeGroup([_FakeLoc(self, sel)]) if self._is_key_visible(sel) else _FakeGroup([])
            if sel == "button, [role='button'], a":
                items: list[_FakeLoc] = []
                if self._is_key_visible("btn_next"):
                    items.append(_FakeLoc(self, "btn_next", "Next"))
                if self._is_key_visible("btn_try_another"):
                    items.append(_FakeLoc(self, "btn_try_another", "Try another way"))
                return _FakeGroup(items)
            return _FakeGroup([])

        def get_by_role(self, role: str, name: Any = None) -> _FakeGroup:
            return self.locator("button, [role='button'], a").filter(has_text=name)

        def _on_click(self, key: str) -> None:
            if key == "btn_try_another":
                if self.stage == "qr":
                    self.stage = "phone"
                    self.url = self.phone_url
                    self.body_text = "Verify it's you\nEnter a phone number to get a text message\nNext\nTry another way"
                elif self.stage == "verify":
                    self.clicked_try_another_on_verify = True
                    self.stage = "error"
                    self.url = "https://accounts.google.com/v3/signin/challenge/iap/error?TL=LIVE_TOKEN&cid=7"
                    self.out_of_quota_visible = True
            elif key in ("btn_next", "submit_enter"):
                if self.stage == "phone":
                    self.phone_submits += 1
                    if self.mode == "out_of_quota_en":
                        self.out_of_quota_visible = True
                        self.next_disabled = True
                        self.alert_text = "Too many failed attempts Unavailable because of too many failed attempts. Try again in a few hours."
                        self.body_text = (
                            "Verify it's you\nToo many failed attempts\n"
                            "Unavailable because of too many failed attempts. Try again in a few hours.\nTry another way"
                        )
                        return
                    if self.phone_submits == 1:
                        # Attempt #1 rejected -> stale alert stays on /challenge/iap
                        self.alert_text = "This phone number cannot be used for verification."
                        self.body_text = "Verify it's you\nThis phone number cannot be used for verification.\nNext"
                        return
                    # Attempts #2 and #3 accepted -> enter /challenge/iap/verify with input#idvAnyPhonePin
                    self.stage = "verify"
                    self.url = self.verify_url
                    self.alert_text = ""
                    self.input_values["input#idvAnyPhonePin"] = ""
                    self.body_text = "Verify it's you\nG-\nEnter the code\nNext\nTry another way"
                elif self.stage == "verify":
                    code_entered = self.input_values.get("input#idvAnyPhonePin", "")
                    if code_entered == "847291":
                        self.stage = "logged_in"
                        self.url = login_mod.GOOGLE_VERIFY_URL
                        self.body_text = "Personal info\nlousteauweitzel@gmail.com"
                        self.ctx_cookies = [
                            {"name": "SID", "value": "sid"},
                            {"name": "SAPISID", "value": "sapisid"},
                            {"name": "__Secure-1PSID", "value": "1psid"},
                        ]

    class _StubProvider:
        def __init__(self, sms_responses: dict[str, Optional[str]]) -> None:
            self.sms_responses = sms_responses
            self.acquired: list[str] = []
            self.outcomes: list[tuple[str, str]] = []
            self._nums = [
                _MockSmsNum("HS-LIVE-0001-AAAA", "48700000001", "+48", "波兰 Poland"),
                _MockSmsNum("HS-LIVE-0002-BBBB", "30690000002", "+30", "希腊 Greece"),
                _MockSmsNum("HS-LIVE-0003-CCCC", "48700000003", "+48", "波兰 Poland"),
                _MockSmsNum("HS-LIVE-0004-DDDD", "48700000004", "+48", "波兰 Poland"),
                _MockSmsNum("HS-LIVE-0005-EEEE", "48700000005", "+48", "波兰 Poland"),
            ]

        def acquire_next_number(self, *, context_label: str = "") -> _MockSmsNum:
            idx = len(self.acquired)
            num = self._nums[idx]
            self.acquired.append(num.redeem_code)
            return num

        def wait_for_sms_code(self, number: _MockSmsNum, **kwargs: Any) -> Optional[str]:
            return self.sms_responses.get(number.redeem_code)

        def record_attempt_outcome(self, number: _MockSmsNum, *, outcome: str, detail: str = "", context_label: str = "") -> None:
            self.outcomes.append((number.redeem_code, outcome))

    # Scenario 1: Attempt #1 phone rejected -> Attempt #2 enters real idvAnyPhonePin & 60s times out ->
    # returns via goto(phone_url) (NEVER clicks Try another way on /verify) -> Attempt #3 gets G-847291 & succeeds!
    page1 = _IapMockPage(mode="retry_then_pass")
    prov1 = _StubProvider({"HS-LIVE-0002-BBBB": None, "HS-LIVE-0003-CCCC": "G-847291"})
    status1, meta1 = login_mod._try_qr_to_sms_fallback(
        page1,
        page1,
        "lousteauweitzel@gmail.com",
        prov1,
        max_attempts=5,
        sms_wait_timeout_sec=60.0,
    )
    assert status1 == "progressed"
    assert meta1["attempts_used"] == 3
    assert len(prov1.acquired) == 3
    assert page1.goto_history == [page1.phone_url]
    assert page1.clicked_try_another_on_verify is False
    assert page1.input_values.get("input#idvAnyPhonePin") == "847291"
    assert prov1.outcomes == [
        ("HS-LIVE-0001-AAAA", "phone_rejected"),
        ("HS-LIVE-0002-BBBB", "sms_timeout"),
        ("HS-LIVE-0003-CCCC", "verified_ok"),
    ]

    # Scenario 2: Out-of-quota (English `#assistiveActionOutOfQuota` + disabled `Next`) stops IMMEDIATELY on #1!
    page2 = _IapMockPage(mode="out_of_quota_en")
    prov2 = _StubProvider({})
    status2, meta2 = login_mod._try_qr_to_sms_fallback(
        page2,
        page2,
        "lousteauweitzel@gmail.com",
        prov2,
        max_attempts=5,
        sms_wait_timeout_sec=60.0,
    )
    assert status2 == "failed"
    assert len(prov2.acquired) == 1  # Strictly stopped after 1st key; NEVER burned keys 2..5!
    assert prov2.outcomes == [("HS-LIVE-0001-AAAA", "out_of_quota")]
    assert "止损" in meta2["detail"]

    # Scenario 3: /challenge/ipp/qrcode (locked to bound phone ••• ••• •09, e.g. ttyrqy300187444)
    # exits IMMEDIATELY with 0 HS keys consumed!
    page_ipp = _IapMockPage(mode="retry_then_pass")
    page_ipp.url = "https://accounts.google.com/v3/signin/challenge/ipp/qrcode?TL=LIVE&cid=7"
    page_ipp.body_text = "请扫描二维码，以验证您的电话号码\n在号码为 ••• ••• •09 的手机上扫描二维码\n试试其他方式"
    prov_ipp = _StubProvider({})
    status_ipp, meta_ipp = login_mod._try_qr_to_sms_fallback(
        page_ipp,
        page_ipp,
        "ttyrqy300187444@gmail.com",
        prov_ipp,
        max_attempts=5,
        sms_wait_timeout_sec=60.0,
    )
    assert status_ipp == "no_phone_input"
    assert len(prov_ipp.acquired) == 0
    assert "/challenge/ipp" in meta_ipp["detail"]
    assert "09" in meta_ipp["detail"]

    # Scenario 4: Post-SMS landing on account_disabled/locked -> verified_disabled auto-updates status & attaches PNG!
    assert login_mod._classify_page(
        type(
            "_LockedPage",
            (),
            {
                "url": "https://accounts.google.com/v3/signin/disabled",
                "locator": lambda self, sel: _FakeGroup([_FakeLoc(_NullPage(), "body", "您的账号已被锁定 locked_user@gmail.com")]) if sel == "body" else _FakeGroup([]),
            },
        )()
    )[0] == "account_disabled"


def test_qr_handoff_post_sms_verified_disabled_auto_attaches_screenshot(tmp_path: Path):
    """Verify post-SMS landing on Google account disabled/locked page counts as verified_disabled:
    - WITH visible email & PNG screenshot -> auto-sets review_status='verified_disabled' + attaches PNG + writes admin_note.
    - WITHOUT visible email -> Fail-Closed keeps 'processing' + writes admin_note for manual check.
    """
    import threading
    from tools.google_login.web_server import CreateTaskRequest
    from tools.google_qr_sms.web_server import create_checkin_task_manager

    valid_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    disabled_shot = tmp_path / "disabled_with_email.png"
    disabled_shot.write_bytes(valid_png)

    store = CheckinKeyStore(
        db_path=tmp_path / "disabled_handoff.db",
        audit_log=_null_logger("disabled_handoff"),
        evidence_dir=tmp_path / "evidence",
    )
    keys = store.create_keys(count=2, max_attempts=5)

    class DummyProvider:
        def count_remaining_codes(self) -> int:
            return 10

    mode_box = {"has_email": True}
    done_evts: dict[str, threading.Event] = {}

    def fake_runner(
        email: str,
        password: str,
        totp_secret: str = "",
        *,
        profile_base_dir: str = "",
        proxy: Optional[str] = None,
        headless: bool = True,
        interaction_timeout_sec: float = 30.0,
        max_task_duration_sec: float = 30.0,
        controller: Any = None,
        qr_sms_fallback_provider: Any = None,
        qr_sms_max_attempts: int = 5,
        qr_sms_wait_timeout_sec: float = 60.0,
        on_qr_handoff: Any = None,
        on_qr_sms_complete: Any = None,
    ) -> GoogleLoginResult:
        on_qr_handoff(str(tmp_path / "prof"), str(disabled_shot))
        on_qr_sms_complete(
            {
                "ok": True,
                "status": "verified_disabled",
                "attempts_used": 1,
                "max_attempts": 5,
                "redeem_code_mask": "HS-TEST****8888",
                "phone_tail": "尾号8888",
                "detail": "短信验证已通过，登录后 Google 提示账号已停用/锁定",
                "screenshot_path": str(disabled_shot),
                "screenshot_has_email": mode_box["has_email"],
            }
        )
        done_evts[email].set()
        return GoogleLoginResult(False, "账号已停用", str(tmp_path / "prof"), str(disabled_shot), error_tag="account_disabled")

    mgr = create_checkin_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="",
        task_runner=fake_runner,
        login_sms_fallback_enabled=True,
        login_sms_auto_update_status=True,
        login_sms_provider=DummyProvider(),
    )

    # Case 1: verified_disabled WITH email in screenshot -> auto-sets verified_disabled + attaches PNG!
    mode_box["has_email"] = True
    done_evts["locked1@gmail.com"] = threading.Event()
    mgr.create_task(
        CreateTaskRequest(
            access_key=keys[0],
            email="locked1@gmail.com",
            password="pw",
            issue_desc="正常谷歌登录弹验证",
        ),
        client_ip="127.0.0.1",
    )
    assert done_evts["locked1@gmail.com"].wait(timeout=3.0)
    time.sleep(0.05)
    info1 = store.inspect_key(keys[0])
    assert info1 is not None
    assert info1["review_status"] == "verified_disabled"
    assert "验证已通过 · 账号被封" in info1["admin_note"]
    img1 = store.get_review_image_bytes(keys[0], "locked1@gmail.com")
    assert img1 is not None and img1[0] == valid_png
    prog1 = store.query_progress(keys[0], "locked1@gmail.com")
    assert prog1["stage"] == "verified_disabled"
    assert prog1["has_review_image"] is True

    # Case 2: verified_disabled WITHOUT email visible -> Fail-Closed stays processing + admin_note!
    mode_box["has_email"] = False
    done_evts["locked2@gmail.com"] = threading.Event()
    mgr.create_task(
        CreateTaskRequest(
            access_key=keys[1],
            email="locked2@gmail.com",
            password="pw",
            issue_desc="正常谷歌登录弹验证",
        ),
        client_ip="127.0.0.1",
    )
    assert done_evts["locked2@gmail.com"].wait(timeout=3.0)
    time.sleep(0.05)
    info2 = store.inspect_key(keys[1])
    assert info2 is not None
    assert info2["review_status"] == "processing"
    assert "未能确认截图内露出客户邮箱" in info2["admin_note"]
    assert store.get_review_image_bytes(keys[1], "locked2@gmail.com") is None

    # Case 3: Production default (AUTO_LOGIN_SMS_AUTO_UPDATE_STATUS=True + ANTIGRAVITY_OAUTH_ON_LOGIN_ENABLED=True):
    # - normal logged-in ("verified") STILL keeps review_status='processing' (never prematurely approves before Antigravity!)
    # - "verified_disabled" WITH email proof screenshot AUTOMATICALLY sets review_status='verified_disabled' and attaches review_image!
    keys_obs = store.create_keys(count=2, max_attempts=5)
    obs_status_box = {"status": "verified"}

    def fake_obs_runner(
        email: str,
        password: str,
        totp_secret: str = "",
        *,
        profile_base_dir: str = "",
        proxy: Optional[str] = None,
        headless: bool = True,
        interaction_timeout_sec: float = 30.0,
        max_task_duration_sec: float = 30.0,
        controller: Any = None,
        qr_sms_fallback_provider: Any = None,
        qr_sms_max_attempts: int = 5,
        qr_sms_wait_timeout_sec: float = 60.0,
        on_qr_handoff: Any = None,
        on_qr_sms_complete: Any = None,
    ) -> GoogleLoginResult:
        on_qr_handoff(str(tmp_path / "prof"), str(disabled_shot))
        on_qr_sms_complete(
            {
                "ok": True,
                "status": obs_status_box["status"],
                "attempts_used": 2,
                "max_attempts": 5,
                "redeem_code_mask": "HS-OBS0****9999",
                "phone_tail": "尾号9999",
                "detail": "ok",
                "screenshot_path": str(disabled_shot),
                "screenshot_has_email": True,
            }
        )
        done_evts[email].set()
        return GoogleLoginResult(True, "ok", str(tmp_path / "prof"), str(disabled_shot))

    mgr_obs = create_checkin_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="",
        task_runner=fake_obs_runner,
        login_sms_fallback_enabled=True,
        login_sms_provider=DummyProvider(),  # Uses production default AUTO_LOGIN_SMS_AUTO_UPDATE_STATUS=True!
    )

    for idx_obs, (st_name, em_obs, expect_review) in enumerate(
        (
            ("verified", "obs_ok@gmail.com", "processing"),
            ("verified_disabled", "obs_dis@gmail.com", "verified_disabled"),
        )
    ):
        obs_status_box["status"] = st_name
        done_evts[em_obs] = threading.Event()
        mgr_obs.create_task(
            CreateTaskRequest(
                access_key=keys_obs[idx_obs],
                email=em_obs,
                password="pw",
                issue_desc="正常谷歌登录弹验证",
            ),
            client_ip="127.0.0.1",
        )
        assert done_evts[em_obs].wait(timeout=3.0)
        time.sleep(0.05)
        info_o = store.inspect_key(keys_obs[idx_obs])
        assert info_o is not None
        assert info_o["review_status"] == expect_review
        # 登录接码绝不污染后台定时过验状态（auto_status 保持空）
        assert info_o["auto_status"] == ""
        assert info_o["entry_mode"] == ("verified_disabled" if st_name == "verified_disabled" else "logged_in")
        assert "disabled_with_email.png" in info_o["admin_note"]
        if st_name == "verified_disabled":
            rev_pair = store.get_review_image_bytes(keys_obs[idx_obs], em_obs)
            assert rev_pair is not None and rev_pair[0] == valid_png
        else:
            assert store.get_review_image_bytes(keys_obs[idx_obs], em_obs) is None
        # 关键节点截图已落证据相册且兼容后台读取
        int_pair = store.get_admin_internal_image_bytes(keys_obs[idx_obs])
        assert int_pair is not None and int_pair[0] == valid_png


def test_run_once_default_aipax_executor_monitors_desktop_and_retries_free_failure(tmp_path: Path) -> None:
    """Verify run_once with executor='aipax' never invokes TextVerified/extractor,
    automatically retries a free (unbilled) failure with a fresh QR code, monitors desktop redirect,
    captures email-verified screenshot, and persists full structured audit record."""
    from tools.google_qr_sms.aipax_qr_verify import AipaxVerifyResult
    from tools.google_qr_sms.run import run_once

    run_log = tmp_path / "aipax_default.jsonl"
    shot_ok = tmp_path / "aipax_ok_shot.png"
    shot_ok.write_bytes(b"\x89PNG\r\n\x1a\n" + b"ok_aipax")

    probe_round = [0]
    aipax_calls: list[dict[str, Any]] = []

    def fake_probe(pdir: str, **kw: Any) -> dict[str, Any]:
        probe_round[0] += 1
        r = probe_round[0]
        trace = kw.get("trace_out")
        cb_ok = kw["on_qr_ready"]({"short_url": f"https://g.co/verify/AipaxR{r}"})
        if r == 1:
            assert cb_ok is False
            return {
                "ok": False,
                "status": "qr_ready",
                "logged_in": True,
                "email": "aipax_user@gmail.com",
                "short_url": "https://g.co/verify/AipaxR1",
                "qr_url": "",
                "validation_url": "",
                "qr_image": "",
                "screenshot": "",
                "message": "round1",
            }
        assert cb_ok is True
        if trace is not None:
            trace["desktop_verified"] = True
            trace["success_screenshot_has_email"] = True
        return {
            "ok": True,
            "status": "already_verified",
            "logged_in": True,
            "email": "aipax_user@gmail.com",
            "short_url": "https://g.co/verify/AipaxR2",
            "qr_url": "",
            "validation_url": "",
            "qr_image": "",
            "screenshot": str(shot_ok),
            "message": "验证通过",
        }

    def fake_aipax(short_url: str, **kw: Any) -> AipaxVerifyResult:
        aipax_calls.append({"short_url": short_url, **kw})
        if len(aipax_calls) == 1:
            return AipaxVerifyResult(
                run_id="r_fail_1",
                ok=False,
                billed=False,
                card_preview="QR-R23M-****-HE8D",
                raw_short_input=short_url,
                verify_link=short_url,
                job_id="job_f1",
                final_state="VERIFY_FAILED",
                error_code="verify_failed",
                message="通道超时未扣次",
                code_after={"available": 4, "used": 1},
            )
        return AipaxVerifyResult(
            run_id="r_ok_2",
            ok=True,
            billed=True,
            card_preview="QR-R23M-****-HE8D",
            raw_short_input=short_url,
            verify_link=short_url,
            job_id="job_ok2",
            final_state="VERIFIED",
            message="验证成功",
            code_after={"available": 3, "used": 2},
        )

    def forbidden(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("TextVerified / mobile extractor must NOT be called when executor='aipax'")

    ok, rec = run_once(
        profile_dir=str(tmp_path / "aipax_prof"),
        executor="aipax",
        show_browser=False,
        run_log_path=run_log,
        _probe_fn=fake_probe,
        _extract_fn=forbidden,
        _send_fn=forbidden,
        _aipax_fn=fake_aipax,
    )
    assert ok is True
    assert probe_round[0] == 2
    assert len(aipax_calls) == 2
    assert rec["executor"] == "aipax"
    assert rec["final_status"] == "already_verified"
    assert rec["aipax_job_id"] == "job_ok2"
    assert rec["aipax_billed"] is True
    assert rec["aipax_billed_count"] == 1
    assert rec["aipax_remaining_quota"] == 3
    assert rec["success_screenshot_has_email"] is True
    assert rec["screenshot"] == str(shot_ok)
    assert len(rec["attempts_history"]) == 2
    rows = [json.loads(ln) for ln in run_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(rows) == 1 and rows[0]["executor"] == "aipax" and rows[0]["aipax_job_id"] == "job_ok2"


def test_run_once_aipax_stops_on_face_global_blocker_and_paid_cap(tmp_path: Path) -> None:
    """Verify aipax executor respects: (1) face_verify_available stops with 0 cost;
    (2) global blocker (card_unusable/non_hk_ip) stops without retry;
    (3) paid cap (max_new_cards_per_run=1 on desktop error, and =0 blocks immediately)."""
    from tools.google_qr_sms.aipax_qr_verify import AipaxVerifyResult
    from tools.google_qr_sms.run import run_once

    # 1) Global blocker card_unusable -> 1 round, no retry
    calls_1 = [0]

    def probe_qr(pdir: str, **kw: Any) -> dict[str, Any]:
        calls_1[0] += 1
        kw["on_qr_ready"]({"short_url": "https://g.co/verify/Blk12345"})
        return {"ok": False, "status": "qr_ready", "email": "blk@gmail.com", "screenshot": "", "message": ""}

    ok1, rec1 = run_once(
        profile_dir=str(tmp_path / "p_blk"),
        executor="aipax",
        show_browser=False,
        run_log_path=tmp_path / "blk.jsonl",
        _probe_fn=probe_qr,
        _aipax_fn=lambda u, **_k: AipaxVerifyResult(
            run_id="r1", ok=False, billed=False, card_preview="QR-R23M-****-HE8D",
            raw_short_input=u, verify_link=u, error_code="card_unusable", message="卡密已用完",
        ),
    )
    assert ok1 is False and calls_1[0] == 1 and rec1["error_code"] == "card_unusable"

    # 2) Paid cap=1: aipax bills 1 unit, desktop still reports phone_limit_exceeded -> stops after 1 billed pass
    calls_2 = [0]
    err_shot = tmp_path / "desktop_phone_limit.png"
    err_shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"err")

    def probe_limit(pdir: str, **kw: Any) -> dict[str, Any]:
        calls_2[0] += 1
        assert kw["on_qr_ready"]({"short_url": "https://g.co/verify/Lim12345"}) is True
        return {
            "ok": False, "status": "phone_limit_exceeded", "email": "lim@gmail.com",
            "screenshot": str(err_shot), "message": "次数过多",
        }

    ok2, rec2 = run_once(
        profile_dir=str(tmp_path / "p_lim"),
        executor="aipax",
        show_browser=False,
        max_new_cards_per_run=1,
        run_log_path=tmp_path / "lim.jsonl",
        _probe_fn=probe_limit,
        _aipax_fn=lambda u, **_k: AipaxVerifyResult(
            run_id="r2", ok=True, billed=True, card_preview="QR-R23M-****-HE8D",
            raw_short_input=u, verify_link=u, job_id="job_lim", final_state="VERIFIED",
        ),
    )
    assert ok2 is False and calls_2[0] == 1 and rec2["aipax_billed_count"] == 1
    assert rec2["error_code"] == "phone_limit_exceeded" and rec2["screenshot"] == str(err_shot)

    # 3) max_new_cards_per_run=0 -> blocks BEFORE calling _aipax_fn
    aipax_hit = [0]
    ok3, rec3 = run_once(
        profile_dir=str(tmp_path / "p_zero"),
        executor="aipax",
        show_browser=False,
        max_new_cards_per_run=0,
        run_log_path=tmp_path / "zero.jsonl",
        _probe_fn=probe_qr,
        _aipax_fn=lambda *_a, **_k: aipax_hit.__setitem__(0, aipax_hit[0] + 1),
    )
    assert ok3 is False and aipax_hit[0] == 0 and rec3["error_code"] == "paid_budget_exhausted"


def test_auto_worker_default_aipax_and_internal_screenshot_admin_only_isolation(tmp_path: Path) -> None:
    """Verify:
    1. AutoVerifyWorker defaults to executor='aipax', records aipax_billed_count into auto_new_cards,
       and stops cycle immediately on card_unusable.
    2. Internal screenshots (face option / failure / unverified screenshot) are saved to internal_image,
       visible ONLY via local admin API /api/admin/orders/{key}/internal-image, NEVER exposed to
       customer /api/progress or /api/progress/image.
    3. Updating internal_image deletes old file; reset_key cleans up internal_image; admin.html wires UI.
    """
    from fastapi.testclient import TestClient
    from tools.google_qr_sms.auto_worker import AutoVerifyWorker
    from tools.google_qr_sms.web_server import create_checkin_app, create_checkin_task_manager, create_local_admin_app

    png_face = b"\x89PNG\r\n\x1a\n" + b"face_option_internal"
    png_ok = b"\x89PNG\r\n\x1a\n" + b"verified_with_email"
    face_shot = tmp_path / "face_shot.png"
    ok_shot = tmp_path / "ok_shot.png"
    face_shot.write_bytes(png_face)
    ok_shot.write_bytes(png_ok)

    ev_dir = tmp_path / "evidence"
    store = CheckinKeyStore(
        db_path=tmp_path / "internal_shot.db",
        evidence_dir=ev_dir,
        profile_base_dir=str(tmp_path / "profiles"),
    )
    k_face, _ = _seed_order_for_auto_worker(store, tmp_path, email="face_int@gmail.com", issue_desc="反重力弹扫码验证")
    k_ok, _ = _seed_order_for_auto_worker(store, tmp_path, email="ok_int@gmail.com", issue_desc="反重力弹扫码验证")
    k_blk, _ = _seed_order_for_auto_worker(store, tmp_path, email="blk_int@gmail.com", issue_desc="反重力弹扫码验证")
    k_after, _ = _seed_order_for_auto_worker(store, tmp_path, email="after_int@gmail.com", issue_desc="反重力弹扫码验证")

    seen_executors: list[str] = []

    def fake_run(**kw: Any) -> tuple[bool, dict[str, Any]]:
        seen_executors.append(str(kw.get("executor") or ""))
        name = Path(kw["profile_dir"]).name
        if name == "face_int_gmail_com":
            return False, {
                "executor": "aipax",
                "final_status": "face_verify_available",
                "error_code": "face_verify_available",
                "selection_options": ["扫描二维码", "使用您的手机自拍"],
                "screenshot": str(face_shot),
                "aipax_billed_count": 0,
            }
        if name == "ok_int_gmail_com":
            return True, {
                "executor": "aipax",
                "final_status": "already_verified",
                "aipax_job_id": "JOB_OK_99",
                "aipax_billed": True,
                "aipax_billed_count": 1,
                "aipax_remaining_quota": 3,
                "screenshot": str(ok_shot),
                "success_screenshot_has_email": True,
            }
        return False, {
            "executor": "aipax",
            "final_status": "aipax_card_unusable",
            "error_code": "card_unusable",
            "error_message": "卡密余额已用完",
            "aipax_billed_count": 0,
        }

    worker = AutoVerifyWorker(store, executor="aipax", run_once_fn=fake_run)
    assert worker.executor == "aipax"
    processed = worker.process_one_cycle()
    # k_after MUST be skipped because k_blk hit global blocker card_unusable
    assert processed == 3
    assert seen_executors == ["aipax", "aipax", "aipax"]
    assert store.inspect_key(k_after)["auto_attempts"] == 0

    # k_ok: approved + aipax note + auto_new_cards=1 + BOTH review_image and internal_image
    info_ok = store.inspect_key(k_ok)
    assert info_ok["review_status"] == "approved"
    assert info_ok["auto_new_cards"] == 1
    assert "渠道 aipax" in info_ok["admin_note"] and "JOB_OK_99" in info_ok["admin_note"]
    assert info_ok["review_image"] and info_ok["internal_image"]

    # k_face: still processing, NO customer review_image, YES internal_image
    info_face = store.inspect_key(k_face)
    assert info_face["review_status"] == "processing"
    assert info_face["review_image"] == ""
    assert info_face["internal_image"] != ""

    # Verify HTTP API isolation: local admin sees internal-image; public customer endpoints NEVER leak it!
    admin_client = TestClient(create_local_admin_app(store, allow_testclient=True))
    pub_mgr = create_checkin_task_manager(key_store=store, profile_base_dir=str(tmp_path / "profiles"), proxy="")
    pub_client = TestClient(create_checkin_app(pub_mgr, rate_limit_enabled=False))

    admin_orders = admin_client.get("/api/admin/orders?limit=20").json()["orders"]
    by_key = {o["access_key"]: o for o in admin_orders}
    assert by_key[k_face]["has_internal_image"] is True
    assert by_key[k_face]["has_review_image"] is False
    assert "internal_image" not in by_key[k_face]  # never exposes raw filename

    r_int = admin_client.get(f"/api/admin/orders/{k_face}/internal-image")
    assert r_int.status_code == 200 and r_int.content == png_face
    assert admin_client.get(f"/api/admin/orders/{k_face}/image").status_code == 404

    r_pub_prog = pub_client.post("/api/progress", json={"access_key": k_face, "email": "face_int@gmail.com"})
    assert r_pub_prog.status_code == 200
    prog_data = r_pub_prog.json()
    assert prog_data["has_review_image"] is False
    assert "internal_image" not in prog_data and "has_internal_image" not in prog_data
    r_pub_img = pub_client.post("/api/progress/image", json={"access_key": k_face, "email": "face_int@gmail.com"})
    assert r_pub_img.status_code == 404

    # Updating internal_image replaces & deletes old file; reset_key cleans up internal_image on resettable (non-succeeded) key
    old_internal_file = ev_dir / info_face["internal_image"]
    assert old_internal_file.is_file()
    store.record_auto_verify_outcome(k_face, auto_status="paused", note_line="update2", internal_image_bytes=png_ok)
    assert not old_internal_file.exists()
    new_internal_file = ev_dir / store.inspect_key(k_face)["internal_image"]
    assert new_internal_file.is_file()

    k_reset = store.create_keys(count=1, max_attempts=3)[0]
    store.acquire_for_task(k_reset, "reset_int@gmail.com", "t-reset-1", password="pw", issue_desc="反重力弹扫码验证")
    store.finish_task(k_reset, "t-reset-1", success=False, message="fail")
    store.record_auto_verify_outcome(k_reset, auto_status="paused", note_line="shot", internal_image_bytes=png_face)
    reset_internal_file = ev_dir / store.inspect_key(k_reset)["internal_image"]
    assert reset_internal_file.is_file()
    store.reset_key(k_reset)
    assert store.inspect_key(k_reset)["internal_image"] == ""
    assert not reset_internal_file.exists()

    # admin.html contains internal-image preview and 1-click promote button
    admin_html = admin_client.get("/").text
    assert "/internal-image" in admin_html
    assert "内部留痕截图" in admin_html
    assert "promote-internal-shot-btn" in admin_html


def test_registration_oauth_binds_rt_to_key_and_propagates_to_worker_without_leaking(tmp_path: Path) -> None:
    """End-to-end verification of the RT-first registration & verification pipeline:
    1. Successful login on checkin web_server triggers post_login_oauth -> exchanges RT -> binds to access_key.
    2. Denied/incomplete OAuth fails closed as retryable (never prematurely marks queued).
    3. Public /api/progress & audit logs NEVER leak raw RT; local admin exposes has_antigravity_rt & antigravity_rt.
    4. AutoVerifyWorker passes bound RT into run_once -> probe_fn, backfills rotated RT via on_refresh_token,
       and google_qr_sms_runs.jsonl NEVER contains raw RT.
    5. reset_key clears bound RT on retryable keys.
    """
    import logging
    from fastapi.testclient import TestClient
    from tools.google_login.login import GoogleLoginResult
    from tools.google_login.web_server import CreateTaskRequest
    from tools.google_qr_sms.auto_worker import AutoVerifyWorker
    from tools.google_qr_sms.run import run_once
    from tools.google_qr_sms.web_server import (
        create_checkin_app,
        create_checkin_task_manager,
        create_local_admin_app,
    )

    audit_records: list[str] = []

    class _MemHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            audit_records.append(self.format(record))

    mem_log = logging.getLogger(f"rt_test_audit_{tmp_path.name}")
    mem_log.handlers.clear()
    mem_log.addHandler(_MemHandler())
    mem_log.setLevel(logging.INFO)
    mem_log.propagate = False

    store = CheckinKeyStore(
        db_path=tmp_path / "rt_e2e.db",
        audit_log=mem_log,
        evidence_dir=tmp_path / "ev",
        profile_base_dir=str(tmp_path / "profiles"),
    )
    k_ok, k_deny, k_qr = store.create_keys(count=3, max_attempts=5)
    raw_rt_1 = "1//04SUPER_SECRET_RT_VALUE_99887766"
    raw_rt_2 = "1//04ROTATED_SECRET_RT_VALUE_11223344"

    class _MockOAuthSession:
        def __init__(self, *, email: str = "", force_consent: bool = True, deny: bool = False) -> None:
            self.email = email
            self.force_consent = force_consent
            self.auth_url = "https://accounts.google.com/o/oauth2/v2/auth?prompt=consent"
            self.callback_url_pattern = "http://127.0.0.1:18888/oauth-callback*"
            self._done = False
            self._err = ""
            self._deny = deny

        def __enter__(self) -> "_MockOAuthSession":
            return self

        def __exit__(self, *_a: Any) -> None:
            return None

        def record_callback_url(self, _url: str) -> bool:
            self._done = True
            if self._deny:
                self._err = "access_denied"
            return True

        def is_done(self) -> bool:
            return self._done

        @property
        def callback_error(self) -> str:
            return self._err

        def exchange_tokens(self, proxy: Optional[str] = None) -> dict[str, Any]:
            return {"access_token": "at-reg", "refresh_token": raw_rt_1}

    def fake_login_with_oauth(
        email: str,
        password: str,
        totp_secret: str = "",
        *,
        profile_base_dir: str = "",
        proxy: Optional[str] = None,
        headless: bool = True,
        interaction_timeout_sec: float = 300.0,
        max_task_duration_sec: float = 300.0,
        controller: Any = None,
        post_login_oauth: Any = None,
    ) -> GoogleLoginResult:
        pdir = Path(profile_base_dir) / email.replace("@", "_").replace(".", "_")
        (pdir / "Default").mkdir(parents=True, exist_ok=True)
        if email.startswith("qr_only"):
            return GoogleLoginResult(False, "触发扫码", str(pdir), error_tag="qr_verify")
        assert post_login_oauth is not None
        post_login_oauth.record_callback_url("http://127.0.0.1:18888/oauth-callback?code=c1")
        return GoogleLoginResult(True, "登录并授权成功", str(pdir))

    def _run_sync_task(mgr: Any, req: CreateTaskRequest) -> dict[str, Any]:
        tid = mgr.create_task(req, client_ip="1.2.3.4")
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            snap = mgr.get_task_snapshot(tid)
            if snap["state"] in ("success", "failed"):
                return snap
            time.sleep(0.02)
        raise AssertionError("task timed out")

    # 1) Normal registration -> succeeds and binds RT to access_key
    mgr_ok = create_checkin_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="",
        task_runner=fake_login_with_oauth,
        antigravity_oauth_enabled=True,
        oauth_session_factory=lambda **kw: _MockOAuthSession(**kw, deny=False),
        login_sms_fallback_enabled=False,
    )
    snap_ok = _run_sync_task(
        mgr_ok,
        CreateTaskRequest(
            access_key=k_ok,
            email="ag_rt@gmail.com",
            password="pw1",
            issue_desc="反重力弹扫码验证",
        ),
    )
    assert snap_ok["state"] == "success"
    assert store.get_antigravity_rt(k_ok) == raw_rt_1

    # 2) User denies OAuth consent -> fails closed (retryable), no RT stored, reset_key clears cleanly
    mgr_deny = create_checkin_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="",
        task_runner=fake_login_with_oauth,
        antigravity_oauth_enabled=True,
        oauth_session_factory=lambda **kw: _MockOAuthSession(**kw, deny=True),
        login_sms_fallback_enabled=False,
    )
    snap_deny = _run_sync_task(
        mgr_deny,
        CreateTaskRequest(
            access_key=k_deny,
            email="deny_rt@gmail.com",
            password="pw2",
            issue_desc="反重力弹扫码验证",
        ),
    )
    assert snap_deny["state"] == "failed"
    assert snap_deny.get("error_tag") == "oauth_denied"
    assert store.get_antigravity_rt(k_deny) == ""
    assert store.inspect_key(k_deny)["status"] == "retryable"
    # Verify save + reset_key clears RT on non-succeeded key
    store.save_antigravity_rt(k_deny, "1//04TEMP_RT_TO_CLEAR")
    assert store.get_antigravity_rt(k_deny) == "1//04TEMP_RT_TO_CLEAR"
    store.reset_key(k_deny)
    assert store.get_antigravity_rt(k_deny) == ""

    # 3) Initial login blocked by qr_verify -> still hands off cleanly without failing on OAuth
    snap_qr = _run_sync_task(
        mgr_ok,
        CreateTaskRequest(
            access_key=k_qr,
            email="qr_only@gmail.com",
            password="pw3",
            issue_desc="正常谷歌登录弹验证",
        ),
    )
    assert snap_qr["state"] == "success"
    assert store.get_antigravity_rt(k_qr) == ""

    # 4) Privacy & audit isolation: raw RT NEVER appears in audit log or customer /api/progress
    assert all(raw_rt_1 not in line for line in audit_records)
    assert any("保存RT" in line and "1//04SUP" in line for line in audit_records)

    pub_client = TestClient(create_checkin_app(mgr_ok, rate_limit_enabled=False))
    admin_client = TestClient(create_local_admin_app(store, allow_testclient=True))
    prog = pub_client.post("/api/progress", json={"access_key": k_ok, "email": "ag_rt@gmail.com"}).json()
    assert raw_rt_1 not in json.dumps(prog, ensure_ascii=False)
    assert "antigravity_rt" not in prog and "has_antigravity_rt" not in prog

    orders = admin_client.get("/api/admin/orders?limit=20").json()["orders"]
    ok_order = next(o for o in orders if o["access_key"] == k_ok)
    assert ok_order["has_antigravity_rt"] is True
    assert ok_order["antigravity_rt"] == raw_rt_1
    assert ok_order["ag_precheck_label"] == "已存RT"
    assert "agPrecheckTagHtml" in admin_client.get("/").text

    # 5) AutoVerifyWorker + run_once: propagates RT -> probe_fn, saves rotated RT, NEVER logs raw RT to JSONL
    run_log = tmp_path / "rt_worker_runs.jsonl"
    seen_probe_rts: list[str] = []

    def fake_probe_rt(pdir: str, **kw: Any) -> dict[str, Any]:
        seen_probe_rts.append(str(kw.get("refresh_token") or ""))
        return {
            "ok": True,
            "status": "already_verified",
            "logged_in": True,
            "email": "ag_rt@gmail.com",
            "short_url": "",
            "qr_url": "",
            "validation_url": "",
            "qr_image": "",
            "screenshot": "",
            "refresh_token": raw_rt_2,
            "message": "done",
        }

    def wrapped_run_once(**kw: Any) -> tuple[bool, dict[str, Any]]:
        return run_once(**kw, run_log_path=run_log, _probe_fn=fake_probe_rt)

    worker = AutoVerifyWorker(store, executor="textverified", run_once_fn=wrapped_run_once)
    assert worker.process_one_cycle() == 1
    assert seen_probe_rts == [raw_rt_1]
    assert store.get_antigravity_rt(k_ok) == raw_rt_2
    assert store.inspect_key(k_ok)["review_status"] == "approved"

    jsonl_text = run_log.read_text(encoding="utf-8")
    assert raw_rt_1 not in jsonl_text
    assert raw_rt_2 not in jsonl_text
    rec_logged = json.loads(jsonl_text.strip())
    assert rec_logged["used_refresh_token"] is True
    assert rec_logged["refresh_token_preview"].startswith("1//04ROT")


def test_strict_2fa_10min_budget_2d_status_and_evidence_gallery_e2e(tmp_path: Path):
    """End-to-end verification of the unified intake upgrade:
    1. Default task & interaction timeouts are 600s (10 minutes).
    2. Submitting 6-digit TOTP or malformed Base32 is hard-rejected (HTTP 400) with ZERO attempts consumed;
       empty or valid Base32 secret is accepted.
    3. Orthogonal 2D state: oauth_qr_verify preserves entry_mode='logged_in' while recording ag_precheck_status='oauth_blocked';
       verify-probe reaching face_ready / qr_ready / no_verification_needed records orthogonal labels accurately.
    4. Bounded multi-milestone evidence gallery (max 8 items): preserves multiple milestone PNGs without overwriting,
       serves strictly via localhost admin endpoint, never leaks to public /api/progress, and cleans up on reset_key.
    """
    from fastapi.testclient import TestClient
    from tools.google_login.key_store import KeyRejectedError
    from tools.google_login.web_server import CreateTaskRequest
    from tools.google_qr_sms.key_store import MAX_EVIDENCE_GALLERY_ITEMS
    from tools.google_qr_sms.web_server import (
        INTERACTION_TIMEOUT_SEC,
        MAX_TASK_DURATION_SEC,
        create_checkin_app,
        create_checkin_task_manager,
        create_local_admin_app,
    )

    assert MAX_TASK_DURATION_SEC == 600.0
    assert INTERACTION_TIMEOUT_SEC == 180.0

    valid_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    store = CheckinKeyStore(
        db_path=tmp_path / "upgrade_e2e.db",
        audit_log=_null_logger("upgrade_e2e"),
        evidence_dir=tmp_path / "ev",
        profile_base_dir=str(tmp_path / "profiles"),
    )
    k_oauth_qr, k_face, k_noverify = store.create_keys(count=3, max_attempts=5)

    # 1) Strict 2FA validation rejects 6-digit code & malformed secret WITHOUT consuming attempts
    with pytest.raises(KeyRejectedError) as e_6d:
        store.acquire_for_task(k_oauth_qr, "u@gmail.com", "t_bad1", password="pw", totp_secret="123456")
    assert e_6d.value.status_code == 400
    assert "不能填写 6 位" in e_6d.value.detail
    assert store.inspect_key(k_oauth_qr)["used_attempts"] == 0

    with pytest.raises(KeyRejectedError) as e_bad:
        store.acquire_for_task(k_oauth_qr, "u@gmail.com", "t_bad2", password="pw", totp_secret="SHORT")
    assert e_bad.value.status_code == 400
    assert store.inspect_key(k_oauth_qr)["used_attempts"] == 0

    # 2) Mock OAuth + Cloud Code precheck + verify-probe + milestone evidence
    shot_qr = tmp_path / "s_oauth_qr.png"
    shot_qr.write_bytes(valid_png)
    shot_face = tmp_path / "s_face.png"
    shot_face.write_bytes(valid_png)
    shot_login_qr = tmp_path / "s_login_qr.png"
    shot_login_qr.write_bytes(valid_png)

    class _FakeOAuthSess:
        def __init__(self, *, email: str = "", force_consent: bool = True) -> None:
            self.auth_url = "https://accounts.google.com/o/oauth2/v2/auth?prompt=consent"
            self.callback_url_pattern = "http://127.0.0.1:19999/oauth-callback*"
            self._done = False

        def __enter__(self) -> "_FakeOAuthSess":
            return self

        def __exit__(self, *_a: Any) -> None:
            return None

        def record_callback_url(self, _u: str) -> bool:
            self._done = True
            return True

        def is_done(self) -> bool:
            return self._done

        @property
        def callback_error(self) -> str:
            return ""

        def exchange_tokens(self, proxy: Optional[str] = None, *, max_retries: int = 3) -> dict[str, Any]:
            return {"access_token": "at_pre", "refresh_token": "1//04E2E_RT_TOKEN"}

    def fake_runner(
        email: str,
        password: str,
        totp_secret: str = "",
        *,
        profile_base_dir: str = "",
        proxy: Optional[str] = None,
        headless: bool = True,
        interaction_timeout_sec: float = 600.0,
        max_task_duration_sec: float = 600.0,
        controller: Any = None,
        require_full_totp_secret: bool = False,
        on_totp_secret_captured: Any = None,
        on_evidence_screenshot: Any = None,
        post_login_oauth: Any = None,
    ) -> GoogleLoginResult:
        assert require_full_totp_secret is True
        pdir = Path(profile_base_dir) / email.replace("@", "_").replace(".", "_")
        (pdir / "Default").mkdir(parents=True, exist_ok=True)
        if email.startswith("oauthqr"):
            on_evidence_screenshot("oauth_qr_blocked", "反重力授权弹扫码", str(shot_qr))
            return GoogleLoginResult(False, "账号已登录，但授权确认触发扫码验证", str(pdir), str(shot_qr), error_tag="oauth_qr_verify")
        if email.startswith("facecase"):
            on_evidence_screenshot("login_qr_verify", "登录弹扫码", str(shot_login_qr))
            on_totp_secret_captured("JBSWY3DPEHPK3PXP")
            post_login_oauth.record_callback_url("http://127.0.0.1:19999/oauth-callback?code=c_face")
            probe_url = post_login_oauth.resolve_next_probe_url()
            assert probe_url == "https://accounts.google.com/v3/signin/continue?v=1"
            on_evidence_screenshot("ag_face_ready", "反重力已达扫脸页", str(shot_face))
            post_login_oauth.record_verify_probe_outcome("face_ready", "Take a selfie | Scan QR", str(shot_face))
            return GoogleLoginResult(True, "ok", str(pdir), str(shot_face))
        post_login_oauth.record_callback_url("http://127.0.0.1:19999/oauth-callback?code=c_ok")
        assert post_login_oauth.resolve_next_probe_url() == ""
        return GoogleLoginResult(True, "ok", str(pdir))

    def fake_cc_checker(at: str, _proxy: Optional[str]) -> tuple[str, str, str]:
        if cc_mode["v"] == "validation_required":
            return "validation_required", "https://accounts.google.com/v3/signin/continue?v=1", ""
        return "ok", "", ""

    cc_mode = {"v": "validation_required"}
    mgr = create_checkin_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="",
        task_runner=fake_runner,
        antigravity_oauth_enabled=True,
        oauth_session_factory=_FakeOAuthSess,
        cloudcode_checker=fake_cc_checker,
        login_sms_fallback_enabled=False,
    )

    def _wait(req: CreateTaskRequest) -> dict[str, Any]:
        tid = mgr.create_task(req, client_ip="127.0.0.1")
        dl = time.monotonic() + 5.0
        while time.monotonic() < dl:
            snap = mgr.get_task_snapshot(tid)
            if snap["state"] in ("success", "failed"):
                info = store.inspect_key(req.access_key) or {}
                if info.get("status") != "in_progress":
                    return snap
            time.sleep(0.02)
        raise AssertionError("timeout")

    # 2a) OAuth QR blocked -> preserves entry_mode='logged_in' + ag_precheck_status='oauth_blocked' + evidence!
    snap_oqr = _wait(CreateTaskRequest(access_key=k_oauth_qr, email="oauthqr@gmail.com", password="pw"))
    assert snap_oqr["state"] == "success"
    info_oqr = store.inspect_key(k_oauth_qr)
    assert info_oqr["entry_mode"] == "logged_in"
    assert info_oqr["ag_precheck_status"] == "oauth_blocked"
    assert store.get_antigravity_rt(k_oauth_qr) == ""

    # 2b) Face-ready probe -> preserves 2 milestone PNGs + live captured 2FA secret + RT + ag_precheck_status='face_ready'
    cc_mode["v"] = "validation_required"
    snap_face = _wait(CreateTaskRequest(access_key=k_face, email="facecase@gmail.com", password="pw"))
    assert snap_face["state"] == "success"
    assert store.get_antigravity_rt(k_face) == "1//04E2E_RT_TOKEN"

    # 2c) No verification needed -> ag_precheck_status='no_verification_needed'
    cc_mode["v"] = "ok"
    snap_nv = _wait(CreateTaskRequest(access_key=k_noverify, email="noverify@gmail.com", password="pw"))
    assert snap_nv["state"] == "success"

    # 3) Verify localhost admin API & gallery serving + public isolation
    pub_client = TestClient(create_checkin_app(mgr, rate_limit_enabled=False))
    admin_client = TestClient(create_local_admin_app(store, allow_testclient=True))

    orders = admin_client.get("/api/admin/orders?limit=20").json()["orders"]
    by_k = {o["access_key"]: o for o in orders}
    assert by_k[k_oauth_qr]["entry_mode_label"] == "已登录(有目录)"
    assert by_k[k_oauth_qr]["ag_precheck_label"] == "无RT(授权受阻)"
    assert by_k[k_oauth_qr]["evidence_count"] == 1

    assert by_k[k_face]["entry_mode_label"] == "已登录(有目录)"
    assert by_k[k_face]["ag_precheck_label"] == "已存RT · 已达扫脸页"
    assert by_k[k_face]["totp_secret"] == "JBSWY3DPEHPK3PXP"
    assert by_k[k_face]["evidence_count"] == 2
    labels_face = [it["label"] for it in by_k[k_face]["evidence_gallery"]]
    assert labels_face == ["登录弹扫码", "反重力已达扫脸页"]

    first_id = by_k[k_face]["evidence_gallery"][0]["id"]
    ev_resp = admin_client.get(f"/api/admin/orders/{k_face}/evidence/{first_id}")
    assert ev_resp.status_code == 200 and ev_resp.content == valid_png

    assert by_k[k_noverify]["ag_precheck_label"] == "已存RT · 无需验证"

    # Public /api/progress MUST NOT leak evidence_gallery or ag_precheck_status
    prog_face = pub_client.post("/api/progress", json={"access_key": k_face, "email": "facecase@gmail.com"}).json()
    assert "evidence_gallery" not in prog_face
    assert "ag_precheck_status" not in prog_face

    # 4) Gallery bounding (max 8 items) + disk cleanup on overflow & reset_key
    for i in range(MAX_EVIDENCE_GALLERY_ITEMS + 3):
        store.append_evidence_screenshot(k_noverify, stage=f"s{i}", label=f"阶段{i}", image_bytes=valid_png)
    orders_after = {o["access_key"]: o for o in admin_client.get("/api/admin/orders?limit=20").json()["orders"]}
    assert orders_after[k_noverify]["evidence_count"] == MAX_EVIDENCE_GALLERY_ITEMS
    assert orders_after[k_noverify]["evidence_gallery"][-1]["label"] == f"阶段{MAX_EVIDENCE_GALLERY_ITEMS + 2}"
    # Verify reset_key removes all gallery files & clears ag_precheck_status (use a fresh retryable key)
    k_reset = store.create_keys(count=1, max_attempts=3)[0]
    store.acquire_for_task(k_reset, "reset@gmail.com", "tr1", password="pw")
    store.finish_task(k_reset, "tr1", success=False, message="fail")
    ev_added = store.append_evidence_screenshot(k_reset, stage="test", label="测试图", image_bytes=valid_png)
    assert ev_added is not None
    store.save_ag_precheck_status(k_reset, "oauth_blocked")
    store.reset_key(k_reset)
    info_r = store.inspect_key(k_reset)
    assert info_r["ag_precheck_status"] == ""
    assert info_r["evidence_gallery"] == ""
    assert store.get_admin_evidence_item_bytes(k_reset, ev_added["id"]) is None


def test_p0_fixes_sms_auto_worker_isolation_no_fake_rt_label_and_bg_entry_upgrade(tmp_path: Path):
    """Verify all P0 review fixes:
    1. Login auto-SMS NEVER touches auto_status / auto_attempts -> AutoVerifyWorker still picks up Antigravity order!
    2. Background-detached auto-SMS succeeding upgrades entry_mode from qr_verify/phone_verify -> logged_in!
    3. format_ag_precheck_label NEVER claims '已存RT' when has_rt=False; missing RT marks oauth_no_rt ('无RT(未下发)').
    4. Non-breaking spaces (WeChat/QQ copy-paste) in Base32 2FA secret pass normalize_totp_secret & validation cleanly.
    5. oauth_challenge_blocked keeps entry_mode='logged_in' + ag_precheck_status='oauth_blocked'.
    """
    from tools.google_login.web_server import CreateTaskRequest
    from tools.google_qr_sms.key_store import (
        format_ag_precheck_label,
        format_entry_mode_label,
        validate_full_totp_secret_or_empty,
    )
    from tools.google_qr_sms.web_server import create_checkin_task_manager

    # Non-breaking space + tabs in Base32 secret pass cleanly
    assert validate_full_totp_secret_or_empty("JBSW\u00a0Y3DP\tEHPK-3PXP") == "JBSWY3DPEHPK3PXP"

    # Never lie '已存RT' when has_rt=False
    assert format_ag_precheck_label("qr_ready", has_rt=False) == "无RT · 已达扫码页"
    assert format_ag_precheck_label("qr_ready", has_rt=True) == "已存RT · 已达扫码页"
    assert format_ag_precheck_label("oauth_no_rt", has_rt=False) == "无RT(未下发)"
    assert format_entry_mode_label("verified_disabled") == "接码已过·账号被封"

    store = CheckinKeyStore(
        db_path=tmp_path / "p0_fixes.db",
        audit_log=_null_logger("p0_fixes"),
        evidence_dir=tmp_path / "ev",
        profile_base_dir=str(tmp_path / "profiles"),
    )
    k_ag_sms, k_bg_up, k_no_rt, k_och = store.create_keys(count=4, max_attempts=5)

    valid_png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    proof_p = tmp_path / "proof.png"
    proof_p.write_bytes(valid_png)

    class _NoRtOAuth:
        def __init__(self, *, email: str = "", force_consent: bool = True) -> None:
            self.auth_url = "https://accounts.google.com/o/oauth2/v2/auth?prompt=consent"
            self.callback_url_pattern = "http://127.0.0.1:19998/oauth-callback*"
            self._done = False
            self._email = email

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return None

        def record_callback_url(self, _u: str) -> bool:
            self._done = True
            return True

        def is_done(self) -> bool:
            return self._done

        @property
        def callback_error(self) -> str:
            return ""

        def exchange_tokens(self, proxy=None, *, max_retries=3, deadline_mono=None):
            if self._email.startswith("nort"):
                return {"access_token": "at_only", "refresh_token": ""}
            return {"access_token": "at_ok", "refresh_token": "1//04VALID_RT"}

    class _DummySms:
        def count_remaining_codes(self) -> int:
            return 10

    def fake_runner(
        email: str,
        password: str,
        totp_secret: str = "",
        *,
        profile_base_dir: str = "",
        proxy=None,
        headless: bool = True,
        interaction_timeout_sec: float = 180.0,
        max_task_duration_sec: float = 600.0,
        controller=None,
        qr_sms_fallback_provider=None,
        on_qr_handoff=None,
        on_qr_sms_complete=None,
        post_login_oauth=None,
    ) -> GoogleLoginResult:
        pdir = Path(profile_base_dir) / email.replace("@", "_").replace(".", "_")
        (pdir / "Default").mkdir(parents=True, exist_ok=True)
        if email.startswith("agsms"):
            # Antigravity order hits login auto-SMS -> succeeds -> continues to OAuth RT!
            on_qr_sms_complete(
                {
                    "ok": True,
                    "status": "verified",
                    "attempts_used": 1,
                    "max_attempts": 5,
                    "redeem_code_mask": "HS-1",
                    "phone_tail": "尾号1111",
                    "detail": "ok",
                    "screenshot_path": str(proof_p),
                    "screenshot_has_email": True,
                }
            )
            post_login_oauth.record_callback_url("http://127.0.0.1:19998/oauth-callback?code=c1")
            post_login_oauth.resolve_next_probe_url()
            return GoogleLoginResult(True, "ok", str(pdir))
        if email.startswith("bgup"):
            # Detached to background with phone_verify -> succeeds -> entry_mode MUST upgrade to logged_in!
            on_qr_handoff(str(pdir), str(proof_p), "phone_verify")
            on_qr_sms_complete(
                {
                    "ok": True,
                    "status": "verified",
                    "attempts_used": 1,
                    "max_attempts": 5,
                    "redeem_code_mask": "HS-2",
                    "phone_tail": "尾号2222",
                    "detail": "ok",
                    "screenshot_path": str(proof_p),
                    "screenshot_has_email": True,
                }
            )
            return GoogleLoginResult(True, "ok", str(pdir))
        if email.startswith("nort"):
            post_login_oauth.record_callback_url("http://127.0.0.1:19998/oauth-callback?code=c2")
            return GoogleLoginResult(True, "ok", str(pdir))
        return GoogleLoginResult(False, "授权受阻", str(pdir), str(proof_p), error_tag="oauth_challenge_blocked")

    mgr = create_checkin_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="",
        task_runner=fake_runner,
        antigravity_oauth_enabled=True,
        oauth_session_factory=_NoRtOAuth,
        cloudcode_checker=lambda _at, _px: ("validation_required", "https://accounts.google.com/v3/signin/continue", ""),
        login_sms_fallback_enabled=True,
        login_sms_auto_update_status=False,
        login_sms_provider=_DummySms(),
    )

    def _wait_settled(req: CreateTaskRequest) -> None:
        tid = mgr.create_task(req, client_ip="127.0.0.1")
        dl = time.monotonic() + 5.0
        while time.monotonic() < dl:
            snap = mgr.get_task_snapshot(tid)
            if snap["state"] in ("success", "failed"):
                info = store.inspect_key(req.access_key) or {}
                if info.get("status") != "in_progress":
                    return
            time.sleep(0.02)
        raise AssertionError("timeout")

    # 1) Antigravity order that went through login auto-SMS MUST remain eligible for AutoVerifyWorker!
    _wait_settled(CreateTaskRequest(access_key=k_ag_sms, email="agsms@gmail.com", password="pw", issue_desc="反重力弹扫码验证"))
    info_ag = store.inspect_key(k_ag_sms)
    assert info_ag["auto_status"] == ""
    assert info_ag["auto_attempts"] == 0
    assert info_ag["entry_mode"] == "logged_in"
    cands = store.list_auto_verify_candidates(antigravity_only=True)
    assert any(c["access_key"] == k_ag_sms for c in cands)

    # 2) Detached background SMS succeeding upgrades entry_mode -> logged_in!
    _wait_settled(CreateTaskRequest(access_key=k_bg_up, email="bgup@gmail.com", password="pw", issue_desc="反重力弹扫码验证"))
    time.sleep(0.05)
    info_bg = store.inspect_key(k_bg_up)
    assert info_bg["entry_mode"] == "logged_in"
    assert info_bg["auto_status"] == ""

    # 3) OAuth with no refresh_token records oauth_no_rt (never fakes '已存RT')
    _wait_settled(CreateTaskRequest(access_key=k_no_rt, email="nort@gmail.com", password="pw", issue_desc="反重力弹扫码验证"))
    info_nort = store.inspect_key(k_no_rt)
    assert info_nort["ag_precheck_status"] == "oauth_no_rt"
    assert store.get_antigravity_rt(k_no_rt) == ""

    # 4) oauth_challenge_blocked preserves entry_mode='logged_in' + ag_precheck_status='oauth_blocked'
    _wait_settled(CreateTaskRequest(access_key=k_och, email="och@gmail.com", password="pw", issue_desc="反重力弹扫码验证"))
    info_och = store.inspect_key(k_och)
    assert info_och["entry_mode"] == "logged_in"
    assert info_och["ag_precheck_status"] == "oauth_blocked"


def test_auto_worker_hk3_then_us2_cascade_rt_eligibility_and_structured_audit(tmp_path: Path) -> None:
    """Verify full cascading HK(3)->US(2) AutoVerifyWorker + RT-based eligibility + structured JSONL audit:
    1. Order with RT & issue_desc='正常谷歌登录弹验证' + ag_precheck_status='qr_ready' IS picked up (not gated by issue_desc).
    2. Orders with ag_precheck_status in ('face_ready', 'no_verification_needed', 'forbidden', 'disabled') are skipped.
    3. Cascading order gets 3 HK aipax attempts on 7892 -> then automatically falls back to US textverified on 7891
       (with full US new-card budget=1 intact even if HK billed), succeeds on US attempt 2/2 -> approved + email shot.
    4. HK global channel blocker (card_unusable / non_hk_ip) fast-jumps straight to US fallback without stalling queue.
    5. Face verify / forbidden on HK stops immediately without falling back to US.
    6. auto_verify_audit.jsonl captures every attempt with zero secrets.
    """
    from tools.google_qr_sms.auto_worker import AutoVerifyWorker

    db_path = tmp_path / "cascade.db"
    audit_path = tmp_path / "auto_verify_audit.jsonl"
    store = CheckinKeyStore(db_path=db_path, evidence_dir=tmp_path / "ev", profile_base_dir=str(tmp_path / "profiles"))

    # 1) Mis-selected issue_desc='正常谷歌登录弹验证' but HAS RT & precheck=qr_ready -> MUST be eligible!
    k_main, _ = _seed_order_for_auto_worker(store, tmp_path, email="hk2us@gmail.com", issue_desc="正常谷歌登录弹验证")
    store.save_antigravity_rt(k_main, "1//04SECRET_RT_CASCADE_1")
    store.save_ag_precheck_status(k_main, "qr_ready")

    # 2) Precheck terminal orders MUST be skipped with 0 browser runs
    k_skip_face, _ = _seed_order_for_auto_worker(store, tmp_path, email="skipface@gmail.com", issue_desc="反重力弹扫码验证")
    store.save_antigravity_rt(k_skip_face, "1//04SECRET_RT_FACE")
    store.save_ag_precheck_status(k_skip_face, "face_ready")

    k_skip_ok, _ = _seed_order_for_auto_worker(store, tmp_path, email="skipok@gmail.com", issue_desc="正常谷歌登录弹验证")
    store.save_antigravity_rt(k_skip_ok, "1//04SECRET_RT_OK")
    store.save_ag_precheck_status(k_skip_ok, "no_verification_needed")

    # 3) Order that hits HK global blocker (card_unusable) -> fast-jumps to US fallback immediately next cycle
    k_fast, _ = _seed_order_for_auto_worker(store, tmp_path, email="fastfb@gmail.com", issue_desc="反重力弹扫码验证")
    store.save_antigravity_rt(k_fast, "1//04SECRET_RT_FAST")
    store.save_ag_precheck_status(k_fast, "qr_ready")

    # 4) Order that hits face_verify_available during HK attempt 1 -> skipped_face, NEVER falls back to US
    k_hk_face, _ = _seed_order_for_auto_worker(store, tmp_path, email="hkface@gmail.com", issue_desc="反重力弹扫码验证")
    store.save_antigravity_rt(k_hk_face, "1//04SECRET_RT_HKF")

    ok_shot = tmp_path / "us_ok.png"
    ok_shot.write_bytes(b"\x89PNG\r\n\x1a\n" + b"us_ok_email_shot")

    calls: list[tuple[str, str, str, dict[str, Any]]] = []

    def fake_run(**kw: Any) -> tuple[bool, dict[str, Any]]:
        name = Path(kw["profile_dir"]).name
        ex = str(kw["executor"])
        px = str(kw["proxy"])
        calls.append((name, ex, px, dict(kw)))
        if name == "hkface_gmail_com":
            return False, {"executor": ex, "final_status": "face_verify_available", "error_code": "face_verify_available"}
        if name == "fastfb_gmail_com":
            if ex == "aipax":
                return False, {"executor": "aipax", "final_status": "aipax_card_unusable", "error_code": "card_unusable", "error_message": "余额用尽"}
            return True, {
                "executor": "textverified",
                "final_status": "already_verified",
                "sender_number": "7075551111",
                "new_cards_rented": 0,
                "screenshot": str(ok_shot),
                "success_screenshot_has_email": True,
            }
        # hk2us_gmail_com: fails 3 HK attempts (even with aipax_billed=True on attempt 1), fails US #1 (rents 1 card), passes US #2!
        if ex == "aipax":
            hk_n = sum(1 for c in calls if c[0] == "hk2us_gmail_com" and c[1] == "aipax")
            return False, {
                "executor": "aipax",
                "final_status": "phone_limit_exceeded" if hk_n == 1 else "aipax_verify_failed",
                "error_code": "phone_limit_exceeded" if hk_n == 1 else "verify_failed",
                "aipax_billed": hk_n == 1,
                "aipax_billed_count": 1 if hk_n == 1 else 0,
                "aipax_remaining_quota": 2,
            }
        us_n = sum(1 for c in calls if c[0] == "hk2us_gmail_com" and c[1] == "textverified")
        if us_n == 1:
            return False, {
                "executor": "textverified",
                "final_status": "qr_failed",
                "error_message": "临时超时",
                "new_cards_rented": 1,
            }
        return True, {
            "executor": "textverified",
            "final_status": "already_verified",
            "sender_number": "7075552222",
            "new_cards_rented": 0,
            "screenshot": str(ok_shot),
            "success_screenshot_has_email": True,
        }

    worker = AutoVerifyWorker(
        store,
        executor="aipax",
        proxy="http://127.0.0.1:7892",
        fallback_executor="textverified",
        fallback_proxy="http://127.0.0.1:7891",
        primary_max_attempts=3,
        fallback_max_attempts=2,
        max_new_cards_per_order=1,
        audit_log_path=audit_path,
        run_once_fn=fake_run,
    )
    assert worker.max_attempts_per_order == 5

    # Cycle 1: hk2us(HK 1/3), fastfb(HK 1/3 -> fast-jumps to attempt=3!), hkface(HK 1/3 -> skipped_face); skipface & skipok untouched!
    assert worker.process_one_cycle() == 3
    assert store.inspect_key(k_skip_face)["auto_attempts"] == 0
    assert store.inspect_key(k_skip_ok)["auto_attempts"] == 0
    assert store.inspect_key(k_hk_face)["auto_status"] == "skipped_face"
    assert store.inspect_key(k_fast)["auto_attempts"] == 3
    assert store.inspect_key(k_fast)["auto_status"] == "retry_wait"
    assert store.inspect_key(k_main)["auto_attempts"] == 1
    assert store.inspect_key(k_main)["auto_new_cards"] == 0  # HK billing did NOT eat US new-card budget!

    # Cycle 2: hk2us(HK 2/3), fastfb(US 1/2 -> APPROVED on 7891!)
    assert worker.process_one_cycle() == 2
    assert store.inspect_key(k_fast)["review_status"] == "approved"
    assert store.inspect_key(k_fast)["auto_status"] == "done"

    # Cycle 3: hk2us(HK 3/3 -> transitions to US fallback!)
    assert worker.process_one_cycle() == 1
    assert store.inspect_key(k_main)["auto_attempts"] == 3
    assert store.inspect_key(k_main)["auto_status"] == "retry_wait"
    assert "自动切换美区" in store.inspect_key(k_main)["admin_note"]

    # Cycle 4: hk2us(US 1/2 on 7891 with auto_rent=True, max_new_cards_per_run=1 -> rents 1 card, fails transiently)
    assert worker.process_one_cycle() == 1
    us1_call = [c for c in calls if c[0] == "hk2us_gmail_com" and c[1] == "textverified"][0]
    assert us1_call[2] == "http://127.0.0.1:7891"
    assert us1_call[3]["auto_rent"] is True and us1_call[3]["max_new_cards_per_run"] == 1
    assert store.inspect_key(k_main)["auto_attempts"] == 4
    assert store.inspect_key(k_main)["auto_new_cards"] == 1

    # Cycle 5: hk2us(US 2/2 on 7891 with auto_rent=False, max_new_cards_per_run=0 -> APPROVED!)
    assert worker.process_one_cycle() == 1
    us2_call = [c for c in calls if c[0] == "hk2us_gmail_com" and c[1] == "textverified"][1]
    assert us2_call[2] == "http://127.0.0.1:7891"
    assert us2_call[3]["auto_rent"] is False and us2_call[3]["max_new_cards_per_run"] == 0
    assert store.inspect_key(k_main)["review_status"] == "approved"
    assert store.inspect_key(k_main)["auto_status"] == "done"

    # Cycle 6: queue empty
    assert worker.process_one_cycle() == 0

    # Verify HK calls ALWAYS used 7892 & 1 deterministic attempt per cycle
    hk_calls = [c for c in calls if c[1] == "aipax"]
    assert all(c[2] == "http://127.0.0.1:7892" for c in hk_calls)
    assert all(c[3]["max_aipax_retries"] == 0 and c[3]["retry_on_phone_limit"] is False for c in hk_calls)

    # Verify structured audit ledger recorded all 8 executions with ZERO RT leakage
    audit_text = audit_path.read_text(encoding="utf-8")
    assert "SECRET_RT_" not in audit_text
    audit_rows = [json.loads(ln) for ln in audit_text.splitlines() if ln.strip()]
    assert len(audit_rows) == 8
    assert sum(1 for r in audit_rows if r["fallback_triggered"]) == 2
    assert sum(1 for r in audit_rows if r["mark_approved"]) == 2


def test_checkin_intake_audit_traceability(tmp_path: Path) -> None:
    """Verify frontend customer interaction audit ledger (checkin_intake_audit.jsonl) & no-action reminders:
    1. Records interaction counts (need_totp / need_captcha), login_mode, oauth_done (even after OAuth __exit__),
       rt_saved, precheck status, evidence_stages, and anomalies.
    2. Reused login + API-only forbidden precheck retains login_reused evidence and writes explicit 未过验提醒 in admin_note;
       qr_ready (which auto-verify will process) does NOT emit redundant 未过验提醒.
    3. NEVER leaks password, TOTP secret, or raw RT into JSONL.
    """
    import base64
    import threading
    from tools.antigravity_verify_link import AntigravityOAuthSession
    from tools.google_login.login import GoogleLoginResult
    from tools.google_login.web_server import CreateTaskRequest
    from tools.google_qr_sms.web_server import create_checkin_task_manager

    # Direct contract test on real AntigravityOAuthSession: is_done() MUST stay True after __exit__ clears _cb
    class _FakeCb:
        def __init__(self) -> None:
            self.event = threading.Event()
            self.event.set()
            self.exited = False

        def __exit__(self, *_: Any) -> None:
            self.exited = True

    real_sess = AntigravityOAuthSession(email="sess@gmail.com")
    fake_cb = _FakeCb()
    real_sess._cb = fake_cb
    assert real_sess.is_done() is True
    real_sess.__exit__(None, None, None)
    assert fake_cb.exited is True
    assert real_sess._cb is None
    assert real_sess.is_done() is True

    store = CheckinKeyStore(
        db_path=tmp_path / "trace.db",
        evidence_dir=tmp_path / "ev",
        profile_base_dir=str(tmp_path / "profiles"),
    )
    k_ok, k_forbid, k_fail = store.create_keys(count=3, max_attempts=3)
    intake_log = tmp_path / "checkin_intake_audit.jsonl"

    # Real 1x1 PNG bytes for evidence gallery testing
    png_bytes = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
    )
    reused_png = tmp_path / "reused_myaccount.png"
    reused_png.write_bytes(png_bytes)

    class _MockOAuth:
        """Simulates real AntigravityOAuthSession.__exit__ clearing its internal callback handle."""

        def __init__(self, *, email: str = "", force_consent: bool = True) -> None:
            self.auth_url = "https://accounts.google.com/o/oauth2/v2/auth?x=1"
            self.callback_error = ""
            self._cb_done = False
            self._closed = False

        def __enter__(self) -> "_MockOAuth":
            return self

        def __exit__(self, *_: Any) -> None:
            self._closed = True

        def is_done(self) -> bool:
            return (not self._closed) and self._cb_done

        def record_callback_url(self, _u: str) -> bool:
            self._cb_done = True
            return True

        def exchange_tokens(self, **_kw: Any) -> dict[str, Any]:
            return {"access_token": "at_1", "refresh_token": "1//04SUPER_SECRET_TRACE_RT"}

    def fake_runner(
        *,
        on_totp_secret_captured: Any = None,
        on_evidence_screenshot: Any = None,
        post_login_oauth: Any = None,
        **kw: Any,
    ) -> GoogleLoginResult:
        ctrl = kw["controller"]
        email = kw["email"]
        pdir = str(Path(kw["profile_base_dir"]) / email.replace("@", "_"))
        Path(pdir).mkdir(parents=True, exist_ok=True)
        if email == "oktrace@gmail.com":
            ctrl.set_state("need_totp", "请输入完整 2FA")
            ctrl.set_state("need_captcha", "请点击人机")
            assert callable(on_totp_secret_captured)
            on_totp_secret_captured("JBSWY3DPEHPK3PXP")
            assert post_login_oauth is not None
            post_login_oauth.record_callback_url("http://127.0.0.1/oauth-callback?code=c1")
            post_login_oauth.resolve_next_probe_url()
            post_login_oauth.record_verify_probe_outcome("qr_ready", "直达扫码页", "")
            return GoogleLoginResult(True, "ok", pdir)
        if email == "forbidreused@gmail.com":
            assert callable(on_evidence_screenshot)
            on_evidence_screenshot("login_reused", "复用已有登录态(未接码)", str(reused_png))
            assert post_login_oauth is not None
            post_login_oauth.record_callback_url("http://127.0.0.1/oauth-callback?code=c2")
            assert post_login_oauth.resolve_next_probe_url() == ""
            return GoogleLoginResult(True, "ok", pdir, str(reused_png))
        return GoogleLoginResult(False, "密码错误", pdir, error_tag="wrong_password")

    def fake_cloudcode(at: str, _px: Any) -> tuple[str, str, str]:
        if at == "at_1" and store.inspect_key(k_forbid)["status"] == "in_progress":
            return ("forbidden", "", "You do not have a valid license of this product.")
        return ("validation_required", "https://accounts.google.com/v3/signin/continue", "")

    mgr = create_checkin_task_manager(
        key_store=store,
        profile_base_dir=str(tmp_path / "profiles"),
        proxy="",
        task_runner=fake_runner,
        antigravity_oauth_enabled=True,
        oauth_session_factory=_MockOAuth,
        cloudcode_checker=fake_cloudcode,
        login_sms_fallback_enabled=False,
        intake_audit_path=intake_log,
    )

    def _run_wait(req: CreateTaskRequest) -> None:
        tid = mgr.create_task(req, client_ip="127.0.0.1")
        dl = time.monotonic() + 5.0
        while time.monotonic() < dl:
            snap = mgr.get_task_snapshot(tid)
            if snap["state"] in ("success", "failed"):
                if (store.inspect_key(req.access_key) or {}).get("status") != "in_progress":
                    return
            time.sleep(0.02)
        raise AssertionError("timeout")

    _run_wait(CreateTaskRequest(access_key=k_ok, email="oktrace@gmail.com", password="SUPER_SECRET_PASSWORD_99", issue_desc="反重力弹扫码验证"))
    _run_wait(CreateTaskRequest(access_key=k_forbid, email="forbidreused@gmail.com", password="SUPER_SECRET_PASSWORD_77", issue_desc="正常谷歌登录弹验证"))
    _run_wait(CreateTaskRequest(access_key=k_fail, email="failtrace@gmail.com", password="BAD_PASSWORD_88", issue_desc="正常谷歌登录弹验证"))

    raw_intake = intake_log.read_text(encoding="utf-8")
    assert "SUPER_SECRET_PASSWORD_99" not in raw_intake
    assert "SUPER_SECRET_PASSWORD_77" not in raw_intake
    assert "BAD_PASSWORD_88" not in raw_intake
    assert "JBSWY3DPEHPK3PXP" not in raw_intake
    assert "SUPER_SECRET_TRACE_RT" not in raw_intake

    rows = [json.loads(ln) for ln in raw_intake.splitlines() if ln.strip()]
    assert len(rows) == 3
    by_email = {r["email"]: r for r in rows}

    # Case 1: qr_ready -> oauth_done stays True even after _MockOAuth.__exit__; NO redundant 未过验提醒
    assert by_email["oktrace@gmail.com"]["final_result"] == "queued_logged_in"
    assert by_email["oktrace@gmail.com"]["oauth_done"] is True
    assert by_email["oktrace@gmail.com"]["rt_saved"] is True
    assert by_email["oktrace@gmail.com"]["login_mode"] == "self_login"
    assert by_email["oktrace@gmail.com"]["totp_captured_live"] is True
    assert by_email["oktrace@gmail.com"]["ag_precheck_status"] == "qr_ready"
    assert by_email["oktrace@gmail.com"]["interactions"]["need_totp"] == 1
    assert by_email["oktrace@gmail.com"]["interactions"]["need_captcha"] == 1
    assert "未过验提醒" not in (store.inspect_key(k_ok)["admin_note"] or "")

    # Case 2: reused login + forbidden API-only precheck -> login_reused screenshot + explicit 未过验提醒
    assert by_email["forbidreused@gmail.com"]["final_result"] == "queued_logged_in"
    assert by_email["forbidreused@gmail.com"]["oauth_done"] is True
    assert by_email["forbidreused@gmail.com"]["rt_saved"] is True
    assert by_email["forbidreused@gmail.com"]["login_mode"] == "reused"
    assert by_email["forbidreused@gmail.com"]["ag_precheck_status"] == "forbidden"
    assert by_email["forbidreused@gmail.com"]["evidence_stages"] == ["login_reused"]
    assert by_email["forbidreused@gmail.com"]["screenshot"] == "reused_myaccount.png"
    forbid_info = store.inspect_key(k_forbid)
    assert "未过验提醒" in forbid_info["admin_note"]
    assert "直接复用已有登录态" in forbid_info["admin_note"]
    assert "尚未替客户执行任何过验操作" in forbid_info["admin_note"]
    forbid_orders = [o for o in store.list_admin_orders(limit=20) if o["access_key"] == k_forbid]
    assert len(forbid_orders) == 1 and forbid_orders[0]["evidence_count"] == 1
    assert forbid_orders[0]["evidence_gallery"][0]["label"] == "复用已有登录态(未接码)"

    # Case 3: failed login
    assert by_email["failtrace@gmail.com"]["final_result"] == "failed"
    assert by_email["failtrace@gmail.com"]["error_tag"] == "wrong_password"


def test_run_cascade_manual_hk3_then_us2_and_short_url_fallback() -> None:
    """Verify run.py manual `run_cascade` (auto mode):
    1. PROFILE_DIR mode: runs HK 7892 (aipax) up to 3x -> falls back to US 7891 (textverified) up to 2x with cumulative 1-card cap.
    2. HK global blocker (e.g. card_unusable) fast-jumps immediately to US without wasting remaining HK rounds.
    3. Face option stops immediately on HK without touching US.
    4. SHORT_URL mode: tries HK 1x -> if unbilled fail, falls back to US 1x.
    """
    from tools.google_qr_sms.run import DEFAULT_QR_EXECUTOR, QR_EXECUTOR, run_cascade

    assert QR_EXECUTOR == "auto"
    assert DEFAULT_QR_EXECUTOR == "textverified"

    # 1) PROFILE_DIR: 3 HK transient fails -> US #1 rents 1 card & fails -> US #2 auto_rent=False succeeds
    calls: list[tuple[str, str, bool, int]] = []

    def fake_once_1(**kw: Any) -> tuple[bool, dict[str, Any]]:
        calls.append((kw["executor"], kw["proxy"], bool(kw["auto_rent"]), int(kw["max_new_cards_per_run"])))
        if kw["executor"] == "aipax":
            return False, {"final_status": "error", "error_code": "verify_failed", "refresh_token": "1//RT_CACHED"}
        if len([c for c in calls if c[0] == "textverified"]) == 1:
            return False, {"final_status": "desktop_iap_error", "error_code": "desktop_iap_error", "new_cards_rented": 1}
        return True, {"final_status": "already_verified", "new_cards_rented": 0}

    ok1, rec1 = run_cascade(
        profile_dir=r"W:\temp\p1",
        hk_proxy="http://127.0.0.1:7892",
        us_proxy="http://127.0.0.1:7891",
        hk_max_attempts=3,
        us_max_attempts=2,
        auto_rent=True,
        max_new_cards_per_run=1,
        _run_once_fn=fake_once_1,
    )
    assert ok1 is True and rec1["final_status"] == "already_verified"
    assert calls == [
        ("aipax", "http://127.0.0.1:7892", False, 1),
        ("aipax", "http://127.0.0.1:7892", False, 1),
        ("aipax", "http://127.0.0.1:7892", False, 1),
        ("textverified", "http://127.0.0.1:7891", True, 1),
        ("textverified", "http://127.0.0.1:7891", False, 0),
    ]

    # 2) HK card_unusable -> fast-jumps to US on round 1!
    calls2: list[str] = []

    def fake_once_2(**kw: Any) -> tuple[bool, dict[str, Any]]:
        calls2.append(kw["executor"])
        if kw["executor"] == "aipax":
            return False, {"final_status": "error", "error_code": "card_unusable"}
        return True, {"final_status": "already_verified", "new_cards_rented": 0}

    ok2, _ = run_cascade(profile_dir=r"W:\temp\p2", _run_once_fn=fake_once_2)
    assert ok2 is True and calls2 == ["aipax", "textverified"]

    # 3) Face option on HK -> stops immediately without touching US!
    calls3: list[str] = []

    def fake_once_3(**kw: Any) -> tuple[bool, dict[str, Any]]:
        calls3.append(kw["executor"])
        return False, {"final_status": "face_verify_available", "error_code": "face_verify_available"}

    ok3, rec3 = run_cascade(profile_dir=r"W:\temp\p3", _run_once_fn=fake_once_3)
    assert ok3 is False and rec3["final_status"] == "face_verify_available" and calls3 == ["aipax"]

    # 4) SHORT_URL mode: HK 1x unbilled fail -> US 1x succeeds
    calls4: list[tuple[str, str]] = []

    def fake_once_4(**kw: Any) -> tuple[bool, dict[str, Any]]:
        calls4.append((kw["executor"], kw["proxy"]))
        if kw["executor"] == "aipax":
            return False, {"final_status": "error", "error_code": "verify_failed", "aipax_billed": False}
        return True, {"final_status": "sms_sent", "new_cards_rented": 0}

    ok4, _ = run_cascade(
        short_url="g.co/verify/TestShort1",
        hk_proxy="http://127.0.0.1:7892",
        us_proxy="http://127.0.0.1:7891",
        _run_once_fn=fake_once_4,
    )
    assert ok4 is True and calls4 == [("aipax", "http://127.0.0.1:7892"), ("textverified", "http://127.0.0.1:7891")]


def test_admin_live_verify_single_slot_passthrough_and_db_outcomes(tmp_path: Path) -> None:
    """Verify localhost-only admin live-verify module:
    1. Single-slot concurrency (409 on 2nd active session), unrestricted click/type/stop action queue, 10-min cap.
    2. record_manual_live_verify_outcome:
       - auto_approve=True attaches customer proof PNG and marks approved/done.
       - unlock_for_auto_qr=True clears skipped_face & promotes ag_precheck_status to qr_ready so AutoVerifyWorker picks it up!
    3. Localhost-only middleware rejects forwarded requests with 403.
    """
    import threading
    from tools.google_qr_sms.admin_live_verify import AdminLiveVerifyManager, MAX_LIVE_VERIFY_DURATION_SEC
    from tools.google_qr_sms.web_server import create_local_admin_app

    assert MAX_LIVE_VERIFY_DURATION_SEC == 600.0

    prof_base = tmp_path / "profiles"
    store = CheckinKeyStore(
        db_path=tmp_path / "live_adm.db",
        evidence_dir=tmp_path / "ev",
        profile_base_dir=str(prof_base),
    )
    k1, k2 = store.create_keys(count=2, max_attempts=5)
    for k, em in ((k1, "faceok@gmail.com"), (k2, "face2qr@gmail.com")):
        pdir = prof_base / em.replace("@", "_").replace(".", "_")
        (pdir / "Default").mkdir(parents=True, exist_ok=True)
        store.acquire_for_task(k, em, f"t-{k}")
        store.finish_task(k, f"t-{k}", success=True, message="queued", profile_dir=str(pdir))
        store.save_antigravity_rt(k, f"1//RT_{k}")
        store.save_ag_precheck_status(k, "face_ready")
        store.record_auto_verify_outcome(k, auto_status="skipped_face", note_line="跳过人脸")

    # Initially both are skipped_face / face_ready -> NOT in auto verify queue
    assert store.list_auto_verify_candidates(max_attempts=5, limit=20) == []

    # Simulated live worker: waits for click + type + stop actions
    seen_actions: list[dict[str, Any]] = []
    worker_started = threading.Event()

    def fake_worker(mgr: AdminLiveVerifyManager, ctx: dict[str, Any]) -> None:
        mgr._update_state(status="streaming", short_url="https://g.co/verify/FaceLive1", message="画面就绪")
        worker_started.set()
        while not mgr._stop_event.is_set():
            try:
                act = mgr._action_q.get(timeout=0.05)
                seen_actions.append(act)
                if act.get("type") == "stop":
                    break
            except Exception:
                pass
        mgr._update_state(active=False, status="done", outcome="closed", message="已关闭")

    live_mgr = AdminLiveVerifyManager(store=store, proxy="", worker_fn=fake_worker)
    adm = TestClient(create_local_admin_app(store, allow_testclient=True, live_verify_manager=live_mgr))

    # Proxy header -> 403
    r_forbid = adm.post(f"/api/admin/orders/{k1}/live-verify/start", headers={"X-Forwarded-For": "1.2.3.4"})
    assert r_forbid.status_code == 403

    # Start k1 -> 200; concurrent start k2 -> 409 single-slot lock
    r_start = adm.post(f"/api/admin/orders/{k1}/live-verify/start")
    assert r_start.status_code == 200 and r_start.json()["live"]["active"] is True
    assert worker_started.wait(timeout=2.0)
    assert adm.post(f"/api/admin/orders/{k2}/live-verify/start").status_code == 409

    st_resp = adm.get("/api/admin/live-verify/state").json()["live"]
    assert st_resp["short_url"] == "https://g.co/verify/FaceLive1"
    assert 580 <= st_resp["remaining_sec"] <= 600

    # Push click + type + stop
    assert adm.post("/api/admin/live-verify/action", json={"type": "click", "x": 320, "y": 240}).status_code == 200
    assert adm.post("/api/admin/live-verify/action", json={"type": "type", "text": "hello"}).status_code == 200
    assert adm.post("/api/admin/live-verify/action", json={"type": "stop"}).status_code == 200
    live_mgr.shutdown(wait_sec=2.0)
    assert any(a["type"] == "click" and a["x"] == 320 and a["y"] == 240 for a in seen_actions)
    assert any(a["type"] == "type" and a["text"] == "hello" for a in seen_actions)

    # DB Outcome 1: verified_ok -> auto-approves + attaches customer proof PNG
    png_bytes = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
    )
    assert store.record_manual_live_verify_outcome(
        k1,
        note_line="[手动过验] 通过并含邮箱图",
        proof_image_bytes=png_bytes,
        auto_approve=True,
    ) is True
    info1 = store.inspect_key(k1)
    assert info1["review_status"] == "approved" and info1["auto_status"] == "done"
    assert store.get_review_image_bytes(k1, "faceok@gmail.com") is not None

    # DB Outcome 2: step1_passed_need_qr -> clears skipped_face & promotes to qr_ready -> AutoVerifyWorker picks it up!
    assert store.record_manual_live_verify_outcome(
        k2,
        note_line="[手动过验] 一验通过交后台过二验",
        unlock_for_auto_qr=True,
    ) is True
    info2 = store.inspect_key(k2)
    assert info2["ag_precheck_status"] == "qr_ready" and info2["auto_status"] == ""
    cands = store.list_auto_verify_candidates(max_attempts=5, limit=20)
    assert [c["access_key"] for c in cands] == [k2]


















