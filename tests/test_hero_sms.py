"""tools/hero_sms 全链路离线单元测试（还原 Hero-SMS OpenAPI 3.2.0 真实响应契约）。"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from tools.hero_sms import cli
from tools.hero_sms.client import CountryInfo, HeroSmsClient, HeroSmsError, split_phone_number
from tools.hero_sms.config import PlanConfig, RouteConfig, load_config
from tools.hero_sms.service import CANCEL_COOLDOWN_SEC, HeroSmsService, ServiceError
from tools.hero_sms.store import SmsStore
from tools.hero_sms.web_server import create_app


def _make_mock_client(handler: Callable[[httpx.Request], httpx.Response], *, api_key: str = "test-key") -> HeroSmsClient:
    return HeroSmsClient(
        api_key=api_key,
        base_url="https://hero-sms.com",
        transport=httpx.MockTransport(handler),
    )


def _sample_plans() -> dict[str, PlanConfig]:
    return {
        "google": PlanConfig(
            plan_id="google",
            name="Google 一次性短信验证码",
            service="go",
            default_max_swaps=3,
            routes=(
                RouteConfig(country_id=15, country_name="波兰 Poland", dial_code="+48", max_price=0.30),
                RouteConfig(country_id=117, country_name="葡萄牙 Portugal", dial_code="+351", max_price=0.20),
                RouteConfig(country_id=39, country_name="阿根廷 Argentina", dial_code="+54", max_price=0.18),
            ),
        ),
    }


# ---------------------------------------------------------------------------
# 1. config.py 测试
# ---------------------------------------------------------------------------

def test_load_config_merges_local_and_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_file = tmp_path / "config.local.json"
    cfg_file.write_text(
        json.dumps(
            {
                "api_key": "file-key",
                "port": 8099,
                "plans": {
                    "telegram": {
                        "name": "Telegram 验证码",
                        "service": "tg",
                        "routes": [{"country_id": 117, "country_name": "葡萄牙", "dial_code": "351", "max_price": 0.22}],
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("HERO_SMS_API_KEY", "env-key")

    cfg = load_config(cfg_file)
    assert cfg.api_key == "env-key"
    assert cfg.port == 8099
    assert len(cfg.plans["google"].routes) == 3
    assert cfg.plans["telegram"].routes[0].dial_code == "+351"


def test_load_config_rejects_empty_routes_or_non_positive_max_price(tmp_path: Path) -> None:
    empty_file = tmp_path / "empty_routes.json"
    empty_file.write_text(json.dumps({"plans": {"google": {"service": "go", "routes": []}}}), encoding="utf-8")
    with pytest.raises(ValueError, match="routes"):
        load_config(empty_file)

    bad_price_file = tmp_path / "bad_price.json"
    bad_price_file.write_text(
        json.dumps({"plans": {"google": {"service": "go", "routes": [{"country_id": 15, "max_price": 0}]}}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="max_price"):
        load_config(bad_price_file)


# ---------------------------------------------------------------------------
# 2. client.py 测试（真实 Hero-SMS 线协议契约）
# ---------------------------------------------------------------------------

def test_split_phone_number_prevents_double_country_code() -> None:
    assert split_phone_number("48799389809", 48) == ("48799389809", "+48", "799389809")
    assert split_phone_number("+1 416-953-1740", "+1") == ("14169531740", "+1", "4169531740")
    assert split_phone_number("351912345678", 351) == ("351912345678", "+351", "912345678")
    assert split_phone_number("799389809", None) == ("799389809", "", "799389809")


def test_client_balance_countries_and_rest_v1() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/stubs/handler_api.php":
            action = req.url.params.get("action")
            if action == "getBalance":
                return httpx.Response(200, text="ACCESS_BALANCE:1.982")
            if action == "getCountries":
                assert "api_key" not in req.url.params
                return httpx.Response(
                    200,
                    json={
                        "15": {"id": 15, "eng": "Poland", "chn": "波兰", "rus": "Польша", "visible": 1, "retry": 1, "rent": 1},
                        "117": {"id": 117, "eng": "Portugal", "chn": "葡萄牙", "rus": "Португалия", "visible": 1, "retry": 1, "rent": 0},
                    },
                )
        if req.url.path == "/api/v1/stats/deliverability":
            assert req.headers.get("Authorization") == "ApiKey test-key"
            return httpx.Response(
                200,
                json={"data": {"go": [{"country": 15, "successRate": 88.7, "operators": [{"code": "play", "successRate": 91.2}]}]}},
            )
        if req.url.path == "/api/v1/activations/offers/sms":
            assert req.headers.get("Authorization") == "ApiKey test-key"
            return httpx.Response(
                200,
                json={"go": {"15": {"prices": {"min": 0.2581}, "counts": {"total": 420}}}},
            )
        return httpx.Response(404, text="BAD_ACTION")

    with _make_mock_client(handler) as client:
        assert client.get_balance() == pytest.approx(1.982)
        assert [(c.country_id, c.eng) for c in client.get_countries()] == [(15, "Poland"), (117, "Portugal")]
        assert client.get_deliverability("go")["data"]["go"][0]["country"] == 15
        assert client.get_offers("go", countries=[15, 117])["go"]["15"]["counts"]["total"] == 420


def test_client_request_number_status_and_simple_cancel() -> None:
    responses: list[httpx.Response] = [
        httpx.Response(
            200,
            json={
                "activationId": "635468024",
                "serviceCode": "go",
                "phoneNumber": "48799389809",
                "activationCost": 0.2581,
                "countryCode": 15,
                "countryPhoneCode": 48,
                "activationOperator": "play",
            },
        ),
        httpx.Response(200, json={"verificationType": "sms", "data": None}),
        httpx.Response(
            200,
            json={"verificationType": "sms", "data": {"code": "839201", "text": "G-839201 is your Google code."}},
        ),
        httpx.Response(200, text="STATUS_CANCEL"),
        httpx.Response(409, json={"title": "EARLY_CANCEL_DENIED"}),
        httpx.Response(200, text="ACCESS_CANCEL"),
        httpx.Response(429, json={"title": "RATE_LIMIT"}),
    ]
    seen_params: list[dict[str, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_params.append(dict(req.url.params))
        return responses.pop(0)

    with _make_mock_client(handler) as client:
        act = client.request_number("go", 15, max_price=0.30, fixed_price=True)
        assert act.activation_id == "635468024"
        assert act.dial_code == "+48"
        assert act.phone_local == "799389809"
        assert seen_params[0]["maxPrice"] == "0.3"
        assert seen_params[0]["fixedPrice"] == "true"

        assert client.get_status("635468024").state == "waiting"
        got = client.get_status("635468024")
        assert got.state == "received" and got.code == "839201"
        assert client.get_status("635468024").state == "cancelled"

        # 409 统一返回 False，由上层查 get_status 裁决；200 ACCESS_CANCEL 返回 True
        assert client.cancel_activation("635468024") is False
        assert client.cancel_activation("635468024") is True

        with pytest.raises(HeroSmsError) as exc_info:
            client.request_number("go", 15, max_price=0.30)
        assert exc_info.value.transient is True


# ---------------------------------------------------------------------------
# 3. store.py 测试
# ---------------------------------------------------------------------------

def test_store_lifecycle_and_void_guard(tmp_path: Path) -> None:
    store = SmsStore(tmp_path / "hero_sms.db")
    codes = store.create_codes("google", count=3, prefix="HS", max_swaps=2, note="batch1", now=1000)
    assert len(set(codes)) == 3 and all(c.startswith("HS-") for c in codes)

    c0, _, c2 = codes
    assert store.void_code(c2, now=1005).status == "voided"

    rec, act = store.record_new_activation(
        c0,
        activation_id="act-1",
        service="go",
        country_id=15,
        operator="play",
        phone_full="48799389809",
        dial_code="+48",
        phone_local="799389809",
        cost_usd=0.25,
        expires_at=2200,
        now=1010,
    )
    assert rec.status == "active" and act.phone_local == "799389809"
    with pytest.raises(ValueError):
        store.void_code(c0)

    done_rec, _ = store.mark_received(c0, "act-1", sms_code="123456", sms_text="G-123456", now=1050)
    assert done_rec.status == "completed"
    summary = store.get_summary()
    assert summary["completed"] == 1 and summary["received_cost_usd"] == pytest.approx(0.25)


# ---------------------------------------------------------------------------
# 4. service.py 核心极简逻辑测试
# ---------------------------------------------------------------------------

def test_service_auto_fallback_and_swap_rotation(tmp_path: Path) -> None:
    clock = [1_700_000_000]
    requested_countries: list[int] = []
    poland_available = [False]
    act_seq = [0]

    def handler(req: httpx.Request) -> httpx.Response:
        action = req.url.params.get("action")
        if action == "getNumberV2":
            cid = int(req.url.params["country"])
            requested_countries.append(cid)
            if cid == 15 and not poland_available[0]:
                return httpx.Response(200, text="NO_NUMBERS")
            act_seq[0] += 1
            cc_map = {15: (48, "48799000001"), 117: (351, "351912345678"), 39: (54, "5491122334455")}
            cc, phone = cc_map[cid]
            return httpx.Response(
                200,
                json={
                    "activationId": f"route-{act_seq[0]}",
                    "serviceCode": "go",
                    "phoneNumber": phone,
                    "activationCost": 0.18,
                    "countryCode": cid,
                    "countryPhoneCode": cc,
                },
            )
        if action == "setStatus" and req.url.params.get("status") == "8":
            return httpx.Response(200, text="ACCESS_CANCEL")
        return httpx.Response(200, text="STATUS_WAIT_CODE")

    store = SmsStore(tmp_path / "route.db")
    code = store.create_codes("google", count=1, max_swaps=3, now=clock[0])[0]

    with _make_mock_client(handler) as client:
        svc = HeroSmsService(client=client, store=store, plans=_sample_plans(), now_fn=lambda: clock[0])

        # 首选波兰缺号 -> 自动顺延葡萄牙
        v1 = svc.acquire(code)
        assert requested_countries == [15, 117]
        assert v1.country_name == "葡萄牙 Portugal"
        assert v1.cooldown_left_sec == CANCEL_COOLDOWN_SEC  # 125 秒安全缓冲

        # 满 125 秒换号 -> 自动切阿根廷
        clock[0] += CANCEL_COOLDOWN_SEC
        v2 = svc.swap(code)
        assert requested_countries == [15, 117, 39]
        assert v2.country_name == "阿根廷 Argentina" and v2.swap_count == 1

        # 再满 125 秒且波兰有货 -> 自动回绕波兰
        poland_available[0] = True
        clock[0] += CANCEL_COOLDOWN_SEC
        v3 = svc.swap(code)
        assert requested_countries == [15, 117, 39, 15]
        assert v3.country_name == "波兰 Poland" and v3.swap_count == 2


def test_service_stops_immediately_on_fatal_account_error(tmp_path: Path) -> None:
    attempts: list[int] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.params.get("action") == "getNumberV2":
            attempts.append(int(req.url.params["country"]))
            return httpx.Response(402, json={"title": "NO_BALANCE"})
        return httpx.Response(404, text="BAD_ACTION")

    store = SmsStore(tmp_path / "fatal.db")
    code = store.create_codes("google", count=1)[0]

    with _make_mock_client(handler) as client:
        svc = HeroSmsService(client=client, store=store, plans=_sample_plans())
        with pytest.raises(ServiceError) as err:
            svc.acquire(code)
        assert err.value.code == "SERVICE_UNAVAILABLE"
        assert attempts == [15]


def test_service_simple_cancel_rescues_late_otp_via_get_status(tmp_path: Path) -> None:
    """验证极简设计：不解析 409 子结构，取消返回 409 后统一查一次 get_status 即可抢救压哨来码。"""
    clock = [1_700_000_000]
    buy_counter = [0]
    status_seq = ["waiting", "received"]  # 第1次查还在等 -> 发取消返回409 -> 再查一次发现刚来码

    def handler(req: httpx.Request) -> httpx.Response:
        action = req.url.params.get("action")
        if action == "getNumberV2":
            buy_counter[0] += 1
            return httpx.Response(
                200,
                json={
                    "activationId": f"act-{buy_counter[0]}",
                    "serviceCode": "go",
                    "phoneNumber": "48799000001",
                    "activationCost": 0.25,
                    "countryCode": 15,
                    "countryPhoneCode": 48,
                },
            )
        if action == "getStatusV2":
            st = status_seq.pop(0) if status_seq else "received"
            if st == "received":
                return httpx.Response(200, json={"verificationType": "sms", "data": {"code": "778899", "text": "G-778899"}})
            return httpx.Response(200, text="STATUS_WAIT_CODE")
        if action == "setStatus":
            if req.url.params.get("status") == "8":
                return httpx.Response(409, json={"title": "NEW_OTP_RECEIVED"})
            return httpx.Response(200, text="ACCESS_ACTIVATION")
        return httpx.Response(404, text="BAD_ACTION")

    store = SmsStore(tmp_path / "rescue.db")
    code = store.create_codes("google", count=1, max_swaps=2, now=clock[0])[0]

    with _make_mock_client(handler) as client:
        svc = HeroSmsService(client=client, store=store, plans=_sample_plans(), now_fn=lambda: clock[0])

        svc.acquire(code)
        # 120 秒仍未满 125 秒缓冲，继续拦截
        clock[0] += 120
        with pytest.raises(ServiceError) as early:
            svc.swap(code)
        assert early.value.code == "CANCEL_COOLDOWN"
        assert early.value.detail["cooldown_left_sec"] == 5

        # 满 125 秒点换号：409 后自动查 get_status 抢救出 778899，且绝不买第 2 个号
        clock[0] += 5
        rescued = svc.swap(code)
        assert rescued.status == "received"
        assert rescued.sms_code == "778899"
        assert buy_counter[0] == 1


def test_service_transient_error_keeps_active_and_expired_reacquires(tmp_path: Path) -> None:
    clock = [1_700_000_000]
    buy_counter = [0]
    mode = ["transient_cancel"]  # transient_cancel | upstream_expired

    def handler(req: httpx.Request) -> httpx.Response:
        action = req.url.params.get("action")
        if action == "getNumberV2":
            buy_counter[0] += 1
            return httpx.Response(
                200,
                json={
                    "activationId": f"act-{buy_counter[0]}",
                    "serviceCode": "go",
                    "phoneNumber": f"4879900000{buy_counter[0]}",
                    "activationCost": 0.25,
                    "countryCode": 15,
                    "countryPhoneCode": 48,
                },
            )
        if action == "getStatusV2":
            if mode[0] == "upstream_expired":
                return httpx.Response(200, text="STATUS_CANCEL")
            return httpx.Response(200, text="STATUS_WAIT_CODE")
        if action == "setStatus" and req.url.params.get("status") == "8":
            return httpx.Response(503, text="SERVER_ERROR")
        return httpx.Response(404, text="BAD_ACTION")

    store = SmsStore(tmp_path / "transient.db")
    code = store.create_codes("google", count=1, max_swaps=2, now=clock[0])[0]

    with _make_mock_client(handler) as client:
        svc = HeroSmsService(client=client, store=store, plans=_sample_plans(), now_fn=lambda: clock[0])
        svc.acquire(code)
        clock[0] += CANCEL_COOLDOWN_SEC

        # 503 瞬态故障：绝不改写卡密状态，绝不买重号
        with pytest.raises(ServiceError) as err:
            svc.swap(code)
        assert err.value.http_status == 503
        assert store.get_code(code).status == "active"  # type: ignore[union-attr]
        assert buy_counter[0] == 1

        # 20 分钟后上游已自动取消 -> 买家再次点击 acquire 自动同步并分配新号
        mode[0] = "upstream_expired"
        clock[0] += 1300
        fresh = svc.acquire(code)
        assert fresh.status == "waiting"
        assert fresh.phone_local == "799000002"
        assert buy_counter[0] == 2


def test_service_concurrent_acquire_only_buys_once(tmp_path: Path) -> None:
    buy_counter = [0]

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.params.get("action") == "getNumberV2":
            time.sleep(0.05)
            buy_counter[0] += 1
            return httpx.Response(
                200,
                json={
                    "activationId": f"race-{buy_counter[0]}",
                    "serviceCode": "go",
                    "phoneNumber": f"4879938980{buy_counter[0]}",
                    "activationCost": 0.25,
                    "countryCode": 15,
                    "countryPhoneCode": 48,
                },
            )
        return httpx.Response(200, text="STATUS_WAIT_CODE")

    store = SmsStore(tmp_path / "race.db")
    code = store.create_codes("google", count=1)[0]

    with _make_mock_client(handler) as client:
        svc = HeroSmsService(client=client, store=store, plans=_sample_plans())
        results: list[str] = []
        barrier = threading.Barrier(2)

        def worker() -> None:
            barrier.wait()
            results.append(svc.acquire(code).phone_local)

        t1, t2 = threading.Thread(target=worker), threading.Thread(target=worker)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        assert buy_counter[0] == 1
        assert results == ["799389801", "799389801"]


# ---------------------------------------------------------------------------
# 5. web_server.py & cli.py 测试
# ---------------------------------------------------------------------------

def test_web_server_three_endpoints_and_no_cost_leak(tmp_path: Path) -> None:
    clock = [1_700_000_000]
    poll_count = [0]

    def handler(req: httpx.Request) -> httpx.Response:
        action = req.url.params.get("action")
        if action == "getNumberV2":
            return httpx.Response(
                200,
                json={
                    "activationId": "secret-upstream-id-999",
                    "serviceCode": "go",
                    "phoneNumber": "48799389809",
                    "activationCost": 0.2581,
                    "countryCode": 15,
                    "countryPhoneCode": 48,
                },
            )
        if action == "getStatusV2":
            poll_count[0] += 1
            if poll_count[0] == 1:
                return httpx.Response(200, text="STATUS_WAIT_CODE")
            return httpx.Response(
                200,
                json={"verificationType": "sms", "data": {"code": "654321", "text": "G-654321"}},
            )
        return httpx.Response(200, text="ACCESS_ACTIVATION")

    store = SmsStore(tmp_path / "web.db")
    code = store.create_codes("google", count=1, now=clock[0])[0]

    with _make_mock_client(handler) as client:
        svc = HeroSmsService(client=client, store=store, plans=_sample_plans(), now_fn=lambda: clock[0])
        with TestClient(create_app(service=svc)) as tc:
            assert tc.get("/").status_code == 200
            assert tc.get("/api/health").json()["ok"] is True
            assert tc.post("/api/sms/acquire", json={"code": "HS-NOPE-0000-0000"}).status_code == 404

            acq = tc.post("/api/sms/acquire", json={"code": code})
            assert acq.status_code == 200
            data = acq.json()["data"]
            assert data["country_name"] == "波兰 Poland"
            assert data["dial_code"] == "+48"
            assert data["phone_local"] == "799389809"
            assert "cost_usd" not in data
            assert "secret-upstream-id-999" not in acq.text

            assert tc.post("/api/sms/poll", json={"code": code}).json()["data"]["status"] == "waiting"
            done = tc.post("/api/sms/poll", json={"code": code}).json()["data"]
            assert done["status"] == "received" and done["sms_code"] == "654321"


def test_cli_roundtrip_and_rank_formatter(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    table = cli.format_rank_table(
        service="go",
        deliverability_payload={
            "data": {
                "go": [
                    {"country": 15, "successRate": 88.7, "operators": [{"code": "play", "successRate": 91.2}]},
                    {"country": 117, "successRate": 73.8, "operators": []},
                ]
            }
        },
        offers_payload={
            "go": {
                "15": {"prices": {"min": 0.2581}, "counts": {"total": 10446}},
                "117": {"prices": {"min": 0.1749}, "counts": {"total": 20788}},
            }
        },
        countries=[
            CountryInfo(15, "Poland", "波兰", "Польша", True, True, True),
            CountryInfo(117, "Portugal", "葡萄牙", "Португалия", True, True, False),
        ],
    )
    assert "波兰 Poland" in table and "$0.2581" in table and "play(91.2%)" in table

    cfg_file = tmp_path / "cli_cfg.json"
    db_file = tmp_path / "cli.db"
    cfg_file.write_text(json.dumps({"db_path": str(db_file)}), encoding="utf-8")

    assert cli.main(["--config", str(cfg_file), "gen", "--count", "2", "--note", "smoke"]) == 0
    codes = [line.strip() for line in capsys.readouterr().out.splitlines() if line.startswith("HS-")]
    assert len(codes) == 2

    assert cli.main(["--config", str(cfg_file), "list"]) == 0
    assert "unused=2" in capsys.readouterr().out

    assert cli.main(["--config", str(cfg_file), "void", codes[0]]) == 0
    assert "status=voided" in capsys.readouterr().out
