"""tools/hero_sms 全链路离线单元测试（还原 Hero-SMS OpenAPI 3.2.0 真实响应契约）。"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from tools.hero_sms.client import HeroSmsClient, HeroSmsError, split_phone_number
from tools.hero_sms.config import PlanConfig, load_config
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
        "google_poland": PlanConfig(
            plan_id="google_poland",
            name="Google 一次性验证码（波兰）",
            service="go",
            country_id=15,
            country_name="波兰 Poland",
            dial_code="+48",
            operator="",
            max_price=0.30,
            fixed_price=False,
            default_max_swaps=2,
        ),
        "google_canada": PlanConfig(
            plan_id="google_canada",
            name="Google 一次性验证码（加拿大）",
            service="go",
            country_id=36,
            country_name="加拿大 Canada",
            dial_code="+1",
            operator="",
            max_price=0.05,
            fixed_price=False,
            default_max_swaps=3,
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
                    "custom_pt": {
                        "name": "葡萄牙定制",
                        "service": "go",
                        "country_id": 117,
                        "country_name": "葡萄牙",
                        "dial_code": "351",
                        "max_price": 0.22,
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
    assert "google_poland" in cfg.plans
    assert cfg.plans["custom_pt"].dial_code == "+351"
    assert cfg.plans["custom_pt"].max_price == pytest.approx(0.22)


def test_load_config_rejects_non_positive_max_price(tmp_path: Path) -> None:
    cfg_file = tmp_path / "bad.json"
    cfg_file.write_text(
        json.dumps(
            {
                "plans": {
                    "unsafe": {
                        "country_id": 15,
                        "max_price": 0,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="max_price"):
        load_config(cfg_file)


# ---------------------------------------------------------------------------
# 2. client.py 测试（真实 Hero-SMS 线协议契约）
# ---------------------------------------------------------------------------

def test_split_phone_number_prevents_double_country_code() -> None:
    assert split_phone_number("48799389809", 48) == ("48799389809", "+48", "799389809")
    # 防止加拿大 +1 14169531740 区号重复
    assert split_phone_number("+1 416-953-1740", "+1") == ("14169531740", "+1", "4169531740")
    assert split_phone_number("351912345678", 351) == ("351912345678", "+351", "912345678")
    assert split_phone_number("799389809", None) == ("799389809", "", "799389809")


def test_client_balance_countries_and_rest_v1() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/stubs/handler_api.php":
            action = req.url.params.get("action")
            if action == "getBalance":
                assert req.url.params.get("api_key") == "test-key"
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
            assert req.url.params.get("services[]") == "go"
            return httpx.Response(200, json={"top": [{"country": 15, "successRate": 88.7}]})
        if req.url.path == "/api/v1/activations/offers/sms":
            assert req.headers.get("Authorization") == "ApiKey test-key"
            assert req.url.params.get("countries") == "15,117"
            return httpx.Response(200, json={"go": {"15": {"map": {"0.2581": 420}}}})
        return httpx.Response(404, text="BAD_ACTION")

    with _make_mock_client(handler) as client:
        assert client.get_balance() == pytest.approx(1.982)
        countries = client.get_countries()
        assert [(c.country_id, c.eng) for c in countries] == [(15, "Poland"), (117, "Portugal")]
        stats = client.get_deliverability("go")
        assert stats["top"][0]["country"] == 15
        offers = client.get_offers("go", countries=[15, 117])
        assert offers["go"]["15"]["map"]["0.2581"] == 420


def test_client_request_number_status_and_cancel_variants() -> None:
    responses: list[httpx.Response] = [
        # 1. getNumberV2 成功
        httpx.Response(
            200,
            json={
                "activationId": "635468024",
                "serviceCode": "go",
                "phoneNumber": "48799389809",
                "activationCost": 0.2581,
                "currency": 840,
                "countryCode": 15,
                "countryPhoneCode": 48,
                "canGetAnotherSms": True,
                "activationTime": "2026-12-26T00:00:00+00:00",
                "activationEndTime": "2026-12-26T00:20:00+00:00",
                "activationOperator": "play",
                "status": 4,
            },
        ),
        # 2. getStatusV2 等待（JSON null data）
        httpx.Response(200, json={"verificationType": "sms", "data": None}),
        # 3. getStatusV2 已收码（OpenAPI 3.2.0 真实格式）
        httpx.Response(
            200,
            json={
                "verificationType": "sms",
                "data": {
                    "id": 999,
                    "phoneFrom": "Google",
                    "code": "839201",
                    "text": "G-839201 is your Google verification code.",
                },
            },
        ),
        # 4. getStatusV2 纯文本 STATUS_CANCEL
        httpx.Response(200, text="STATUS_CANCEL"),
        # 5. setStatus=8 409 EARLY_CANCEL_DENIED
        httpx.Response(
            409,
            json={"title": "EARLY_CANCEL_DENIED", "details": "Wait 2 min", "info": {"minActivationTime": 120}},
        ),
        # 6. setStatus=8 409 NEW_OTP_RECEIVED（压哨来码必须抢救）
        httpx.Response(
            409,
            json={
                "title": "NEW_OTP_RECEIVED",
                "details": "OTP already arrived",
                "info": {
                    "data": [{"code": "551122", "text": "G-551122 is your Google verification code."}]
                },
            },
        ),
        # 7. setStatus=8 200 ACCESS_CANCEL
        httpx.Response(200, text="ACCESS_CANCEL"),
        # 8. getNumberV2 429 RATE_LIMIT（瞬态错误标记）
        httpx.Response(429, json={"title": "RATE_LIMIT", "details": "Slow down"}),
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
        assert act.cost_usd == pytest.approx(0.2581)
        assert seen_params[0]["maxPrice"] == "0.3"
        assert seen_params[0]["fixedPrice"] == "true"

        assert client.get_status("635468024").state == "waiting"
        got = client.get_status("635468024")
        assert got.state == "received"
        assert got.code == "839201"
        assert "G-839201" in got.text
        assert client.get_status("635468024").state == "cancelled"

        early = client.cancel_activation("635468024")
        assert early.state == "early_denied"
        assert early.wait_seconds == 120

        rescued = client.cancel_activation("635468024")
        assert rescued.state == "otp_received"
        assert rescued.code == "551122"

        cancelled = client.cancel_activation("635468024")
        assert cancelled.state == "cancelled"

        with pytest.raises(HeroSmsError) as exc_info:
            client.request_number("go", 15, max_price=0.30)
        assert exc_info.value.code == "RATE_LIMIT"
        assert exc_info.value.transient is True


# ---------------------------------------------------------------------------
# 3. store.py 测试
# ---------------------------------------------------------------------------

def test_store_lifecycle_and_void_guard(tmp_path: Path) -> None:
    store = SmsStore(tmp_path / "hero_sms.db")
    codes = store.create_codes("google_poland", count=3, prefix="HS", max_swaps=2, note="batch1", now=1000)
    assert len(codes) == 3
    assert len(set(codes)) == 3
    assert all(c.startswith("HS-") for c in codes)

    c0, c1, c2 = codes
    # 未使用的卡密可直接作废
    voided = store.void_code(c2, now=1005)
    assert voided.status == "voided"

    # 绑定活跃号码后默认拒绝作废（Fail-Closed）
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
    assert rec.status == "active"
    assert act.phone_local == "799389809"

    with pytest.raises(ValueError):
        store.void_code(c0)

    # 收码完成后永久保存且统计实际成本
    done_rec, done_act = store.mark_received(c0, "act-1", sms_code="123456", sms_text="G-123456", now=1050)
    assert done_rec.status == "completed"
    assert done_rec.sms_code == "123456"
    assert done_act.status == "received"

    summary = store.get_summary()
    assert summary["unused"] == 1
    assert summary["completed"] == 1
    assert summary["voided"] == 1
    assert summary["received_activations"] == 1
    assert summary["received_cost_usd"] == pytest.approx(0.25)


# ---------------------------------------------------------------------------
# 4. service.py 业务编排与不变量测试
# ---------------------------------------------------------------------------

def test_service_idempotent_acquire_swap_and_late_otp_rescue(tmp_path: Path) -> None:
    clock = [1_700_000_000]
    buy_counter = [0]
    cancel_mode = ["cancel"]  # cancel | otp_received | transient

    def handler(req: httpx.Request) -> httpx.Response:
        action = req.url.params.get("action")
        if action == "getNumberV2":
            buy_counter[0] += 1
            idx = buy_counter[0]
            return httpx.Response(
                200,
                json={
                    "activationId": f"act-{idx}",
                    "serviceCode": "go",
                    "phoneNumber": f"4879900000{idx}",
                    "activationCost": 0.25,
                    "currency": 840,
                    "countryCode": 15,
                    "countryPhoneCode": 48,
                    "canGetAnotherSms": True,
                    "activationOperator": "play",
                },
            )
        if action == "setStatus":
            status = req.url.params.get("status")
            if status == "8":
                if cancel_mode[0] == "cancel":
                    return httpx.Response(200, text="ACCESS_CANCEL")
                if cancel_mode[0] == "otp_received":
                    return httpx.Response(
                        409,
                        json={
                            "title": "NEW_OTP_RECEIVED",
                            "info": {"data": {"code": "778899", "text": "G-778899"}},
                        },
                    )
                if cancel_mode[0] == "transient":
                    return httpx.Response(503, text="SERVER_ERROR")
            if status == "6":
                return httpx.Response(200, text="ACCESS_ACTIVATION")
        if action == "getStatusV2":
            return httpx.Response(200, text="STATUS_WAIT_CODE")
        return httpx.Response(404, text="BAD_ACTION")

    store = SmsStore(tmp_path / "svc.db")
    code = store.create_codes("google_poland", count=1, max_swaps=2, now=clock[0])[0]

    with _make_mock_client(handler) as client:
        svc = HeroSmsService(client=client, store=store, plans=_sample_plans(), now_fn=lambda: clock[0])

        # 首次取号
        v1 = svc.acquire(code)
        assert v1.status == "waiting"
        assert v1.phone_local == "799000001"
        assert v1.cooldown_left_sec == CANCEL_COOLDOWN_SEC
        assert buy_counter[0] == 1

        # 幂等复查：重复点击 acquire 不买第二个号
        v1_again = svc.acquire(code)
        assert v1_again.phone_local == "799000001"
        assert buy_counter[0] == 1

        # 冷却期内禁止换号（120 秒保护）
        clock[0] += 60
        with pytest.raises(ServiceError) as early_err:
            svc.swap(code)
        assert early_err.value.code == "CANCEL_COOLDOWN"
        assert early_err.value.http_status == 409
        assert early_err.value.detail["cooldown_left_sec"] == 60
        assert buy_counter[0] == 1

        # 满 120 秒但上游返回 503 瞬态故障：严禁重置卡密或重复买号
        clock[0] += 65
        cancel_mode[0] = "transient"
        with pytest.raises(ServiceError) as transient_err:
            svc.swap(code)
        assert transient_err.value.http_status == 503
        assert store.get_code(code).status == "active"  # type: ignore[union-attr]
        assert buy_counter[0] == 1

        # 正常取消退款后分配第 2 个号
        cancel_mode[0] = "cancel"
        v2 = svc.swap(code)
        assert v2.status == "waiting"
        assert v2.phone_local == "799000002"
        assert v2.swap_count == 1
        assert buy_counter[0] == 2

        # 满 120 秒再点换号时上游压哨来码：必须抢救交付，绝不买第 3 个号！
        clock[0] += 130
        cancel_mode[0] = "otp_received"
        rescued = svc.swap(code)
        assert rescued.status == "received"
        assert rescued.sms_code == "778899"
        assert buy_counter[0] == 2

        # 完成后刷新/重复 acquire 永久回显短信，不再触碰上游
        done_view = svc.acquire(code)
        assert done_view.status == "received"
        assert done_view.sms_code == "778899"
        assert buy_counter[0] == 2


def test_service_single_flight_prevents_concurrent_double_buy(tmp_path: Path) -> None:
    buy_counter = [0]
    buy_lock = threading.Lock()

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.params.get("action") == "getNumberV2":
            time.sleep(0.05)
            with buy_lock:
                buy_counter[0] += 1
                idx = buy_counter[0]
            return httpx.Response(
                200,
                json={
                    "activationId": f"race-{idx}",
                    "serviceCode": "go",
                    "phoneNumber": f"1416953174{idx}",
                    "activationCost": 0.03,
                    "currency": 840,
                    "countryCode": 36,
                    "countryPhoneCode": 1,
                },
            )
        return httpx.Response(404, text="BAD_ACTION")

    store = SmsStore(tmp_path / "race.db")
    code = store.create_codes("google_canada", count=1)[0]

    with _make_mock_client(handler) as client:
        svc = HeroSmsService(client=client, store=store, plans=_sample_plans())
        results: list[str] = []
        barrier = threading.Barrier(2)

        def worker() -> None:
            barrier.wait()
            view = svc.acquire(code)
            results.append(view.phone_local)

        threads = [threading.Thread(target=worker), threading.Thread(target=worker)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert buy_counter[0] == 1
        assert results == ["4169531741", "4169531741"]


def test_service_release_and_swap_limit(tmp_path: Path) -> None:
    clock = [1_700_000_000]
    buy_counter = [0]

    def handler(req: httpx.Request) -> httpx.Response:
        action = req.url.params.get("action")
        if action == "getNumberV2":
            buy_counter[0] += 1
            return httpx.Response(
                200,
                json={
                    "activationId": f"rel-{buy_counter[0]}",
                    "serviceCode": "go",
                    "phoneNumber": f"4870000000{buy_counter[0]}",
                    "activationCost": 0.20,
                    "currency": 840,
                    "countryCode": 15,
                    "countryPhoneCode": 48,
                },
            )
        if action == "setStatus" and req.url.params.get("status") == "8":
            return httpx.Response(200, text="ACCESS_CANCEL")
        return httpx.Response(200, text="STATUS_WAIT_CODE")

    store = SmsStore(tmp_path / "rel.db")
    code = store.create_codes("google_poland", count=1, max_swaps=1, now=clock[0])[0]

    with _make_mock_client(handler) as client:
        svc = HeroSmsService(client=client, store=store, plans=_sample_plans(), now_fn=lambda: clock[0])

        svc.acquire(code)
        clock[0] += 125
        # 取消并保留卡密（不消耗换号次数）
        rel = svc.release(code)
        assert rel.status == "unused"
        assert rel.swap_count == 0

        # 重新取号后再换号 1 次达到上限
        svc.acquire(code)
        clock[0] += 125
        swapped = svc.swap(code)
        assert swapped.swap_count == 1

        clock[0] += 125
        with pytest.raises(ServiceError) as limit_err:
            svc.swap(code)
        assert limit_err.value.code == "SWAP_LIMIT_REACHED"


# ---------------------------------------------------------------------------
# 5. web_server.py FastAPI 端到端契约与前台脱敏测试
# ---------------------------------------------------------------------------

def test_web_server_endpoints_and_no_internal_cost_leak(tmp_path: Path) -> None:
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
                    "currency": 840,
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
                json={
                    "verificationType": "sms",
                    "data": {"code": "654321", "text": "G-654321 is your Google verification code."},
                },
            )
        if action == "setStatus":
            return httpx.Response(200, text="ACCESS_ACTIVATION")
        return httpx.Response(404, text="BAD_ACTION")

    store = SmsStore(tmp_path / "web.db")
    code = store.create_codes("google_poland", count=1, now=clock[0])[0]

    with _make_mock_client(handler) as client:
        svc = HeroSmsService(client=client, store=store, plans=_sample_plans(), now_fn=lambda: clock[0])
        app = create_app(service=svc)

        with TestClient(app) as tc:
            home = tc.get("/")
            assert home.status_code == 200
            assert "复制纯号码" in home.text

            health = tc.get("/api/health")
            assert health.status_code == 200
            assert health.json()["ok"] is True

            # 不存在的卡密返回 404
            bad = tc.post("/api/sms/acquire", json={"code": "HS-NOPE-0000-0000"})
            assert bad.status_code == 404
            assert bad.json()["error"] == "INVALID_CODE"

            # 正常买号：严禁向前台暴露内部成本与上游 activationId
            acq = tc.post("/api/sms/acquire", json={"code": code})
            assert acq.status_code == 200
            body = acq.json()
            assert body["ok"] is True
            data = body["data"]
            assert data["status"] == "waiting"
            assert data["dial_code"] == "+48"
            assert data["phone_local"] == "799389809"
            assert "cost_usd" not in data
            assert "activation_id" not in data
            assert "secret-upstream-id-999" not in acq.text

            # 第 1 次轮询等待中
            p1 = tc.post("/api/sms/poll", json={"code": code})
            assert p1.status_code == 200
            assert p1.json()["data"]["status"] == "waiting"

            # 第 2 次轮询收到验证码
            p2 = tc.post("/api/sms/poll", json={"code": code})
            assert p2.status_code == 200
            assert p2.json()["data"]["status"] == "received"
            assert p2.json()["data"]["sms_code"] == "654321"


def test_service_expired_acquire_rescues_late_sms(tmp_path: Path) -> None:
    clock = [1_700_000_000]
    buy_counter = [0]

    def handler(req: httpx.Request) -> httpx.Response:
        action = req.url.params.get("action")
        if action == "getNumberV2":
            buy_counter[0] += 1
            return httpx.Response(
                200,
                json={
                    "activationId": "exp-1",
                    "serviceCode": "go",
                    "phoneNumber": "48711111111",
                    "activationCost": 0.25,
                    "currency": 840,
                    "countryCode": 15,
                    "countryPhoneCode": 48,
                },
            )
        if action == "setStatus" and req.url.params.get("status") == "8":
            return httpx.Response(409, json={"title": "ACTIVATION_NOT_ACTIVE"})
        if action == "getStatusV2":
            return httpx.Response(
                200,
                json={"verificationType": "sms", "data": {"code": "909090", "text": "G-909090"}},
            )
        if action == "setStatus" and req.url.params.get("status") == "6":
            return httpx.Response(200, text="ACCESS_ACTIVATION")
        return httpx.Response(404, text="BAD_ACTION")

    store = SmsStore(tmp_path / "exp.db")
    code = store.create_codes("google_poland", count=1, now=clock[0])[0]

    with _make_mock_client(handler) as client:
        svc = HeroSmsService(client=client, store=store, plans=_sample_plans(), now_fn=lambda: clock[0])
        svc.acquire(code)
        # 跳过 20 分钟后再次点击 acquire：应先复核终态并抢救出压哨验证码，不重复买号
        clock[0] += 1300
        rescued = svc.acquire(code)
        assert rescued.status == "received"
        assert rescued.sms_code == "909090"
        assert buy_counter[0] == 1


def test_web_rate_limit_and_cli_roundtrip(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from tools.hero_sms import cli
    from tools.hero_sms.web_server import _SlidingWindowLimiter

    # 1. 验证滑动窗口限流器（满额拒绝，过窗放行）
    limiter = _SlidingWindowLimiter(limit=2, window_sec=60.0)
    assert limiter.allow("1.2.3.4", now=100.0) is True
    assert limiter.allow("1.2.3.4", now=110.0) is True
    assert limiter.allow("1.2.3.4", now=120.0) is False
    assert limiter.allow("1.2.3.4", now=161.0) is True

    # 2. 验证 CLI 发卡 -> 查询 -> 作废 完整链路
    cfg_file = tmp_path / "cli_cfg.json"
    db_file = tmp_path / "cli.db"
    cfg_file.write_text(json.dumps({"db_path": str(db_file)}), encoding="utf-8")

    assert cli.main(["--config", str(cfg_file), "gen", "--plan", "google_poland", "--count", "2", "--note", "smoke"]) == 0
    gen_out = capsys.readouterr().out.strip().splitlines()
    generated_codes = [line.strip() for line in gen_out if line.startswith("HS-")]
    assert len(generated_codes) == 2

    assert cli.main(["--config", str(cfg_file), "list"]) == 0
    list_out = capsys.readouterr().out
    assert "unused=2" in list_out
    assert generated_codes[0] in list_out

    assert cli.main(["--config", str(cfg_file), "void", generated_codes[0]]) == 0
    void_out = capsys.readouterr().out
    assert "status=voided" in void_out

