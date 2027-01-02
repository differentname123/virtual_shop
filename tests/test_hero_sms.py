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
from tools.hero_sms.client import HeroSmsClient, HeroSmsError, split_phone_number
from tools.hero_sms.config import AppConfig, PlanConfig, RouteConfig, load_config
from tools.hero_sms.ranker import HourlyRouteRanker, RankedRouteEntry, build_ranked_entries
from tools.hero_sms.service import CANCEL_COOLDOWN_SEC, HeroSmsService, ServiceError
from tools.hero_sms.store import SmsStore
from tools.hero_sms.web_server import IpGuard, configure_logging, create_app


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
            max_price=0.30,
            auto_rank=True,
            default_max_swaps=3,
            routes=(
                RouteConfig(country_id=15, country_name="波兰 Poland", dial_code="+48", max_price=0.30),
                RouteConfig(country_id=117, country_name="葡萄牙 Portugal", dial_code="+351", max_price=0.30),
                RouteConfig(country_id=39, country_name="阿根廷 Argentina", dial_code="+54", max_price=0.30),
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
                "rank_refresh_sec": 1800,
                "plans": {
                    "telegram": {
                        "name": "Telegram 验证码",
                        "service": "tg",
                        "max_price": 0.25,
                        "auto_rank": True,
                        "routes": [{"country_id": 117, "country_name": "葡萄牙", "dial_code": "351"}],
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
    assert cfg.rank_refresh_sec == 1800
    assert cfg.plans["google"].auto_rank is True
    assert cfg.plans["telegram"].max_price == pytest.approx(0.25)
    assert cfg.plans["telegram"].routes[0].dial_code == "+351"


def test_load_config_rejects_empty_routes_or_non_positive_max_price(tmp_path: Path) -> None:
    empty_file = tmp_path / "empty_routes.json"
    empty_file.write_text(json.dumps({"plans": {"google": {"service": "go", "max_price": 0.3, "routes": []}}}), encoding="utf-8")
    with pytest.raises(ValueError, match="routes"):
        load_config(empty_file)

    bad_price_file = tmp_path / "bad_price.json"
    bad_price_file.write_text(
        json.dumps({"plans": {"google": {"service": "go", "max_price": 0, "routes": [{"country_id": 15, "max_price": 0}]}}}),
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
    assert split_phone_number("37251234567", 372) == ("37251234567", "+372", "51234567")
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
            assert req.url.params.get("interval") == "12"
            assert req.url.params.get("size") == "25"
            return httpx.Response(200, json={"data": {"go": [{"country": 15, "successRate": 88.7}]}})
        if req.url.path == "/api/v1/activations/offers/sms":
            assert req.headers.get("Authorization") == "ApiKey test-key"
            return httpx.Response(200, json={"go": {"15": {"prices": {"min": 0.2581}, "counts": {"total": 420}}}})
        return httpx.Response(404, text="BAD_ACTION")

    with _make_mock_client(handler) as client:
        assert client.get_balance() == pytest.approx(1.982)
        assert [(c.country_id, c.eng) for c in client.get_countries()] == [(15, "Poland"), (117, "Portugal")]
        assert client.get_deliverability("go", interval=12, success_count="medium", size=25)["data"]["go"][0]["country"] == 15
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
        httpx.Response(200, json={"verificationType": "sms", "data": {"code": "839201", "text": "G-839201"}}),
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
        assert act.dial_code == "+48" and act.phone_local == "799389809"
        assert seen_params[0]["maxPrice"] == "0.3" and seen_params[0]["fixedPrice"] == "true"

        assert client.get_status("635468024").state == "waiting"
        got = client.get_status("635468024")
        assert got.state == "received" and got.code == "839201"
        assert client.get_status("635468024").state == "cancelled"
        assert client.cancel_activation("635468024") is False
        assert client.cancel_activation("635468024") is True

        with pytest.raises(HeroSmsError) as exc_info:
            client.request_number("go", 15, max_price=0.30)
        assert exc_info.value.transient is True


# ---------------------------------------------------------------------------
# 3. ranker.py 近 12h「10% 成功率分组 + 组内最低价优先 + 价格上限过滤」测试
# ---------------------------------------------------------------------------

def test_ranker_groups_by_10pct_tier_and_sorts_cheapest_first() -> None:
    fail_mode = [False]

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/stubs/handler_api.php" and req.url.params.get("action") == "getCountries":
            return httpx.Response(
                200,
                json={
                    "34": {"id": 34, "eng": "Estonia", "chn": "爱沙尼亚", "rus": "", "visible": 1, "retry": 1, "rent": 0},
                    "172": {"id": 172, "eng": "Denmark", "chn": "丹麦", "rus": "", "visible": 1, "retry": 1, "rent": 0},
                    "86": {"id": 86, "eng": "Italy", "chn": "意大利", "rus": "", "visible": 1, "retry": 1, "rent": 0},
                    "15": {"id": 15, "eng": "Poland", "chn": "波兰", "rus": "", "visible": 1, "retry": 1, "rent": 0},
                    "117": {"id": 117, "eng": "Portugal", "chn": "葡萄牙", "rus": "", "visible": 1, "retry": 1, "rent": 0},
                    "39": {"id": 39, "eng": "Argentina", "chn": "阿根廷", "rus": "", "visible": 1, "retry": 1, "rent": 0},
                    "36": {"id": 36, "eng": "Canada", "chn": "加拿大", "rus": "", "visible": 1, "retry": 1, "rent": 0},
                },
            )
        if req.url.path == "/api/v1/stats/deliverability":
            if fail_mode[0]:
                return httpx.Response(503, text="SERVER_ERROR")
            assert req.url.params.get("interval") == "12"
            sc = req.url.params.get("successCount")
            if sc == "low":
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "go": [
                                {"country": 34, "successRate": 95.0},   # 90%+ 组，$0.28
                                {"country": 172, "successRate": 91.5},  # 90%+ 组，$0.15（同组更便宜 -> 应排第1！）
                                {"country": 86, "successRate": 96.0},   # 90%+ 组，但 $0.45 > $0.30 上限（应过滤）
                            ]
                        }
                    },
                )
            if sc == "medium":
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "go": [
                                {"country": 15, "successRate": 88.7},   # 80~90% 组，$0.25
                                {"country": 117, "successRate": 82.0},  # 80~90% 组，$0.16（同组更便宜 -> 应排在波兰前面！）
                                {"country": 39, "successRate": 75.0},   # 70~80% 组，$0.12
                                {"country": 36, "successRate": 72.0},   # 70~80% 组，但库存 0（应过滤）
                            ]
                        }
                    },
                )
        if req.url.path == "/api/v1/activations/offers/sms":
            return httpx.Response(
                200,
                json={
                    "go": {
                        "34": {"prices": {"min": 0.28}, "counts": {"total": 50}},
                        "172": {"prices": {"min": 0.15}, "counts": {"total": 80}},
                        "86": {"prices": {"min": 0.45}, "counts": {"total": 300}},
                        "15": {"prices": {"min": 0.25}, "counts": {"total": 4000}},
                        "117": {"prices": {"min": 0.16}, "counts": {"total": 2000}},
                        "39": {"prices": {"min": 0.12}, "counts": {"total": 1500}},
                        "36": {"prices": {"min": 0.03}, "counts": {"total": 0}},
                    }
                },
            )
        return httpx.Response(404, text="BAD_ACTION")

    plans = _sample_plans()
    with _make_mock_client(handler) as client:
        entries = build_ranked_entries(client, plans["google"])
        # 严格校验：
        # 第1位（置顶）：大样本池(>=50)预算内送达率最高 -> 波兰(88.7%, $0.25)
        # 其余严格沿用原规则：
        #   90%+ 组：丹麦($0.15) -> 爱沙尼亚($0.28)（意大利 $0.45 超 $0.30 被滤除）
        #   80~90% 组：葡萄牙($0.16)（波兰已置顶，不重复出现）
        #   70~80% 组：阿根廷($0.12)（加拿大库存 0 被滤除）
        assert [(e.rank, e.tier_label, e.route.country_id, e.min_price) for e in entries] == [
            (1, "80%~90%", 15, 0.25),
            (2, "90%+", 172, 0.15),
            (3, "90%+", 34, 0.28),
            (4, "80%~90%", 117, 0.16),
            (5, "70%~80%", 39, 0.12),
        ]

        # 验证 HourlyRouteRanker 缓存保持与优雅启停
        ranker = HourlyRouteRanker(client=client, plans=plans, refresh_interval_sec=3600)
        assert [r.country_id for r in ranker.get_routes(plans["google"])] == [15, 117, 39]

        assert ranker.refresh_once() is True
        assert [r.country_id for r in ranker.get_routes(plans["google"])] == [15, 172, 34, 117, 39]

        fail_mode[0] = True
        assert ranker.refresh_once() is False
        assert [r.country_id for r in ranker.get_routes(plans["google"])] == [15, 172, 34, 117, 39]

        ranker.start()
        ranker.stop()


def test_ranker_pins_top_large_sample_within_budget_and_falls_back_cleanly() -> None:
    """验证大样本池最高送达率若超价/缺货，顺延取预算内次高大样本国置顶；无大样本国时平滑回退原序。"""
    no_main_stock = [False]

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/stubs/handler_api.php" and req.url.params.get("action") == "getCountries":
            return httpx.Response(
                200,
                json={
                    "187": {"id": 187, "eng": "USA", "chn": "美国", "rus": "", "visible": 1, "retry": 1, "rent": 0},
                    "15": {"id": 15, "eng": "Poland", "chn": "波兰", "rus": "", "visible": 1, "retry": 1, "rent": 0},
                    "41": {"id": 41, "eng": "Cameroon", "chn": "喀麦隆", "rus": "", "visible": 1, "retry": 1, "rent": 0},
                    "178": {"id": 178, "eng": "Sao Tome", "chn": "圣多美", "rus": "", "visible": 1, "retry": 1, "rent": 0},
                },
            )
        if req.url.path == "/api/v1/stats/deliverability":
            if req.url.params.get("successCount") == "low":
                return httpx.Response(200, json={"data": {"go": [{"country": 178, "successRate": 92.0}]}})
            return httpx.Response(
                200,
                json={
                    "data": {
                        "go": [
                            {"country": 187, "successRate": 95.0},  # 超预算 $0.45 -> 跳过
                            {"country": 15, "successRate": 79.1},   # 预算内大样本第一名 -> 置顶
                            {"country": 41, "successRate": 65.0},
                        ]
                    }
                },
            )
        if req.url.path == "/api/v1/activations/offers/sms":
            stock_main = 0 if no_main_stock[0] else 500
            return httpx.Response(
                200,
                json={
                    "go": {
                        "187": {"prices": {"min": 0.45}, "counts": {"total": 1000}},
                        "15": {"prices": {"min": 0.20}, "counts": {"total": stock_main}},
                        "41": {"prices": {"min": 0.065}, "counts": {"total": stock_main}},
                        "178": {"prices": {"min": 0.26}, "counts": {"total": 100}},
                    }
                },
            )
        return httpx.Response(404, text="BAD_ACTION")

    plans = _sample_plans()
    with _make_mock_client(handler) as client:
        entries = build_ranked_entries(client, plans["google"])
        assert [(e.rank, e.bucket, e.route.country_id) for e in entries] == [
            (1, ">=50", 15),
            (2, "<50", 178),
            (3, ">=50", 41),
        ]

        # 大样本池全部无货时平滑回退到 <50 原序
        no_main_stock[0] = True
        fallback_entries = build_ranked_entries(client, plans["google"])
        assert [(e.rank, e.bucket, e.route.country_id) for e in fallback_entries] == [
            (1, "<50", 178),
        ]


def test_ranker_uses_real_in_stock_map_price_over_catalog_min() -> None:
    """还原 2026-12-31 丹麦线上实盘契约：prices.min=$0.1625 但 map 实际最低有货价 $0.3059 > $0.30 时必须过滤，
    严禁空占 #1 大样本置顶位导致真正有货的波兰被挤到安哥拉后面。
    """

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/stubs/handler_api.php" and req.url.params.get("action") == "getCountries":
            return httpx.Response(
                200,
                json={
                    "172": {"id": 172, "eng": "Denmark", "chn": "丹麦", "rus": "", "visible": 1, "retry": 1, "rent": 0},
                    "15": {"id": 15, "eng": "Poland", "chn": "波兰", "rus": "", "visible": 1, "retry": 1, "rent": 0},
                    "76": {"id": 76, "eng": "Angola", "chn": "安哥拉", "rus": "", "visible": 1, "retry": 1, "rent": 0},
                    "34": {"id": 34, "eng": "Estonia", "chn": "爱沙尼亚", "rus": "", "visible": 1, "retry": 1, "rent": 0},
                },
            )
        if req.url.path == "/api/v1/stats/deliverability":
            if req.url.params.get("successCount") == "low":
                return httpx.Response(200, json={"data": {"go": []}})
            return httpx.Response(
                200,
                json={
                    "data": {
                        "go": [
                            {"country": 172, "successRate": 95.8},  # 虚标 prices.min=0.1625，实际 map 最低 0.3059
                            {"country": 15, "successRate": 69.7},   # 真正 <=$0.30 有货的大样本第一名 -> 应置顶
                            {"country": 76, "successRate": 66.7},   # 同 60~70% 档更便宜 $0.13
                            {"country": 34, "successRate": 68.2},   # map 全部 0 库存 -> 应滤除
                        ]
                    }
                },
            )
        if req.url.path == "/api/v1/activations/offers/sms":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "go": {
                            "172": {
                                "prices": {"default": 0.125, "retail": 0.1625, "min": 0.1625},
                                "counts": {"total": 9832, "defaultPrice": 0},
                                "map": {"0.3059": 82, "0.3247": 8679},
                            },
                            "15": {
                                "prices": {"default": 0.155, "retail": 0.2015, "min": 0.2015},
                                "counts": {"total": 598783, "defaultPrice": 10089},
                                "map": {"0.2015": 27211, "0.2672": 316615},
                            },
                            "76": {
                                "prices": {"default": 0.10, "retail": 0.13, "min": 0.13},
                                "counts": {"total": 104851, "defaultPrice": 10089},
                                "map": {"0.1300": 11530, "0.2027": 12030},
                            },
                            "34": {
                                "prices": {"min": 0.195},
                                "counts": {"total": 50},
                                "map": {"0.195": 0, "0.25": 0},
                            },
                        }
                    }
                },
            )
        return httpx.Response(404, text="BAD_ACTION")

    plans = _sample_plans()
    with _make_mock_client(handler) as client:
        entries = build_ranked_entries(client, plans["google"])
        assert [(e.rank, e.route.country_id, e.min_price) for e in entries] == [
            (1, 15, 0.2015),
            (2, 76, 0.13),
        ]


def test_service_uses_tiered_cheapest_first_and_falls_through(tmp_path: Path) -> None:
    """验证买号首号优先大样本池第一名，买不到自动按原 10% 分组低价优先顺序顺延。"""
    clock = [1_700_000_000]
    requested: list[tuple[int, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/stubs/handler_api.php":
            action = req.url.params.get("action")
            if action == "getCountries":
                return httpx.Response(
                    200,
                    json={
                        "172": {"id": 172, "eng": "Denmark", "chn": "丹麦", "rus": "", "visible": 1, "retry": 1, "rent": 0},
                        "34": {"id": 34, "eng": "Estonia", "chn": "爱沙尼亚", "rus": "", "visible": 1, "retry": 1, "rent": 0},
                        "117": {"id": 117, "eng": "Portugal", "chn": "葡萄牙", "rus": "", "visible": 1, "retry": 1, "rent": 0},
                    },
                )
            if action == "getNumberV2":
                cid = int(req.url.params["country"])
                requested.append((cid, req.url.params.get("maxPrice", "")))
                if cid in {117, 172}:
                    # 大样本首号葡萄牙与 90%+ 最便宜丹麦均临时没号 -> 自动顺延到同组次便宜爱沙尼亚
                    return httpx.Response(200, text="NO_NUMBERS")
                return httpx.Response(
                    200,
                    json={
                        "activationId": "dyn-ee-1",
                        "serviceCode": "go",
                        "phoneNumber": "37251234567",
                        "activationCost": 0.27,
                        "countryCode": 34,
                        "countryPhoneCode": 372,
                    },
                )
        if req.url.path == "/api/v1/stats/deliverability":
            if req.url.params.get("successCount") == "low":
                return httpx.Response(
                    200,
                    json={"data": {"go": [{"country": 34, "successRate": 95.0}, {"country": 172, "successRate": 91.0}]}},
                )
            return httpx.Response(200, json={"data": {"go": [{"country": 117, "successRate": 84.0}]}})
        if req.url.path == "/api/v1/activations/offers/sms":
            return httpx.Response(
                200,
                json={
                    "go": {
                        "172": {"prices": {"min": 0.14}, "counts": {"total": 20}},
                        "34": {"prices": {"min": 0.27}, "counts": {"total": 20}},
                        "117": {"prices": {"min": 0.16}, "counts": {"total": 500}},
                    }
                },
            )
        return httpx.Response(200, text="STATUS_WAIT_CODE")

    plans = _sample_plans()
    store = SmsStore(tmp_path / "dyn.db")
    code = store.create_codes("google", count=1, now=clock[0])[0]

    with _make_mock_client(handler) as client:
        ranker = HourlyRouteRanker(client=client, plans=plans)
        assert ranker.refresh_once() is True

        svc = HeroSmsService(
            client=client,
            store=store,
            plans=plans,
            route_provider=ranker.get_routes,
            country_name_lookup=ranker.get_country_name,
            now_fn=lambda: clock[0],
        )
        view = svc.acquire(code)
        assert requested == [(117, "0.3"), (172, "0.3"), (34, "0.3")]
        assert view.country_name == "爱沙尼亚 Estonia"
        assert view.dial_code == "+372"
        assert view.phone_local == "51234567"
        assert view.cooldown_left_sec == CANCEL_COOLDOWN_SEC == 122


# ---------------------------------------------------------------------------
# 4. store.py 测试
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
# 5. service.py 核心极简逻辑测试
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

        v1 = svc.acquire(code)
        assert requested_countries == [15, 117]
        assert v1.country_name == "葡萄牙 Portugal"

        clock[0] += CANCEL_COOLDOWN_SEC
        v2 = svc.swap(code)
        assert requested_countries == [15, 117, 39]
        assert v2.country_name == "阿根廷 Argentina" and v2.swap_count == 1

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
    clock = [1_700_000_000]
    buy_counter = [0]
    status_seq = ["waiting", "received"]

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
        clock[0] += 120
        with pytest.raises(ServiceError) as early:
            svc.swap(code)
        assert early.value.code == "CANCEL_COOLDOWN"
        assert early.value.detail["cooldown_left_sec"] == 2

        clock[0] += 2
        rescued = svc.swap(code)
        assert rescued.status == "received"
        assert rescued.sms_code == "778899"
        assert buy_counter[0] == 1


def test_service_transient_error_keeps_active_and_expired_reacquires(tmp_path: Path) -> None:
    clock = [1_700_000_000]
    buy_counter = [0]
    mode = ["transient_cancel"]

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

        with pytest.raises(ServiceError) as err:
            svc.swap(code)
        assert err.value.http_status == 503
        assert store.get_code(code).status == "active"  # type: ignore[union-attr]
        assert buy_counter[0] == 1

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
# 6. web_server.py & cli.py 测试
# ---------------------------------------------------------------------------

def test_web_server_reassuring_ui_and_no_cost_leak(tmp_path: Path) -> None:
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
            return httpx.Response(200, json={"verificationType": "sms", "data": {"code": "654321", "text": "G-654321"}})
        return httpx.Response(200, text="ACCESS_ACTIVATION")

    store = SmsStore(tmp_path / "web.db")
    code = store.create_codes("google", count=1, now=clock[0])[0]

    with _make_mock_client(handler) as client:
        svc = HeroSmsService(client=client, store=store, plans=_sample_plans(), now_fn=lambda: clock[0])
        with TestClient(create_app(service=svc)) as tc:
            home = tc.get("/")
            assert home.status_code == 200
            assert "等待接收短信验证码，收到后将自动显示" in home.text
            assert "仍提示「无法用于验证」？2 步快速排查" in home.text
            assert "无需收短信、也不会绑定" in home.text
            assert "扫码发短信" not in home.text
            assert "正在向号码资源池申请可用号码" in home.text
            # 未验证卡密前，页面与公开健康接口绝不暴露售后 QQ
            assert "2290583208" not in home.text
            assert "高成功率" not in home.text
            assert "立即刷新查码" not in home.text
            assert "已解锁" not in home.text

            health = tc.get("/api/health")
            assert health.json()["ok"] is True
            assert "support_qq" not in health.json()
            assert "2290583208" not in health.text
            assert health.headers.get("cache-control") == "no-store"
            assert tc.get("/openapi.json").status_code == 404
            bad = tc.post("/api/sms/acquire", json={"code": "HS-NOPE-0000-0000"})
            assert bad.status_code == 404
            assert "2290583208" not in bad.text

            acq = tc.post(
                "/api/sms/acquire",
                json={"code": code},
                headers={
                    "CF-Connecting-IP": "203.0.113.88",
                    "X-Forwarded-For": "172.66.1.10, 10.0.0.1",
                    "X-Real-IP": "172.66.1.10",
                },
            )
            assert acq.status_code == 200
            data = acq.json()["data"]
            assert data["support_qq"] == "2290583208"
            assert data["country_name"] == "波兰 Poland"
            assert data["dial_code"] == "+48"
            assert "cost_usd" not in data
            assert "secret-upstream-id-999" not in acq.text

            # 验证 Cloudflare 透传的真实访客 IP 优先落库（而非边缘节点 IP）
            saved_code = store.get_code(code)
            assert saved_code is not None
            saved_act = store.get_activation(saved_code.active_activation_id)
            assert saved_act is not None and saved_act.client_ip == "203.0.113.88"

            assert tc.post("/api/sms/poll", json={"code": code}).json()["data"]["status"] == "waiting"
            done = tc.post("/api/sms/poll", json={"code": code}).json()["data"]
            assert done["status"] == "received" and done["sms_code"] == "654321"


def test_cli_roundtrip_and_rank_formatter(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    entries = [
        RankedRouteEntry(
            rank=1,
            tier_label="90%+",
            bucket="<50",
            route=RouteConfig(172, "丹麦 Denmark", "+45", 0.30),
            success_rate=91.5,
            min_price=0.15,
            stock=80,
        ),
        RankedRouteEntry(
            rank=2,
            tier_label="80%~90%",
            bucket=">=50",
            route=RouteConfig(117, "葡萄牙 Portugal", "+351", 0.30),
            success_rate=82.0,
            min_price=0.16,
            stock=2000,
        ),
    ]
    table = cli.format_rank_table(entries)
    assert "90%+" in table and "丹麦 Denmark" in table and "$0.1500" in table
    assert "80%~90%" in table and "葡萄牙 Portugal" in table

    cfg_file = tmp_path / "cli_cfg.json"
    db_file = tmp_path / "cli.db"
    cfg_file.write_text(json.dumps({"db_path": str(db_file)}), encoding="utf-8")

    export_file = tmp_path / "batch_codes.txt"
    assert cli.main(["--config", str(cfg_file), "gen", "--count", "2", "--note", "smoke", "--out", str(export_file)]) == 0
    stdout_gen = capsys.readouterr().out
    codes = [line.strip() for line in stdout_gen.splitlines() if line.startswith("GG-")]
    assert len(codes) == 2
    assert export_file.exists()
    assert export_file.read_text(encoding="utf-8").splitlines() == codes

    url_export = tmp_path / "url_codes.txt"
    assert (
        cli.main(
            [
                "--config",
                str(cfg_file),
                "gen",
                "--count",
                "1",
                "--out",
                str(url_export),
                "--with-url",
                "https://sms.easyeverything.top/",
            ]
        )
        == 0
    )
    capsys.readouterr()
    url_lines = url_export.read_text(encoding="utf-8").splitlines()
    assert len(url_lines) == 1 and " | https://sms.easyeverything.top/?code=GG-" in url_lines[0]

    assert cli.main(["--config", str(cfg_file), "list"]) == 0
    assert "unused=3" in capsys.readouterr().out

    assert cli.main(["--config", str(cfg_file), "void", codes[0]]) == 0
    assert "status=voided" in capsys.readouterr().out


def test_web_server_ip_guard_rate_limit_lockout_and_bounded_memory(tmp_path: Path) -> None:
    now = [1000.0]

    def handler(req: httpx.Request) -> httpx.Response:
        action = req.url.params.get("action")
        if action == "getNumberV2":
            return httpx.Response(
                200,
                json={
                    "activationId": "guard-1",
                    "serviceCode": "go",
                    "phoneNumber": "48799111222",
                    "activationCost": 0.20,
                    "countryCode": 15,
                    "countryPhoneCode": 48,
                },
            )
        return httpx.Response(200, text="STATUS_WAIT_CODE")

    store = SmsStore(tmp_path / "guard.db")
    valid_code = store.create_codes("google", count=1, now=int(now[0]))[0]
    guard = IpGuard(
        write_limit=2,
        poll_limit=3,
        rate_window_sec=60.0,
        bad_code_limit=3,
        bad_code_window_sec=300.0,
        lockout_sec=120.0,
        max_tracked_ips=16,
        now_fn=lambda: now[0],
    )

    with _make_mock_client(handler) as client:
        svc = HeroSmsService(client=client, store=store, plans=_sample_plans(), now_fn=lambda: int(now[0]))
        with TestClient(create_app(service=svc, ip_guard=guard)) as tc:
            # 1. 写接口限频：同一 IP 连续 2 次放行，第 3 次返回 429 + Retry-After；且不误伤 poll 桶
            h_buyer = {"X-Real-IP": "198.51.100.10"}
            assert tc.post("/api/sms/acquire", json={"code": valid_code}, headers=h_buyer).status_code == 200
            assert tc.post("/api/sms/acquire", json={"code": valid_code}, headers=h_buyer).status_code == 200
            limited = tc.post("/api/sms/acquire", json={"code": valid_code}, headers=h_buyer)
            assert limited.status_code == 429
            assert limited.json()["error"] == "RATE_LIMITED"
            assert int(limited.headers["retry-after"]) >= 1
            # poll 桶独立，买家仍可正常查码；正常 409 冷却也不应触发无效卡密锁定
            assert tc.post("/api/sms/poll", json={"code": valid_code}, headers=h_buyer).status_code == 200
            now[0] += 61.0
            assert tc.post("/api/sms/swap", json={"code": valid_code}, headers=h_buyer).status_code == 409
            assert tc.post("/api/sms/acquire", json={"code": valid_code}, headers=h_buyer).status_code == 200

            # 2. 防猜码锁定：另一 IP 连续输错 3 次无效卡密后，立即锁定 120s，到期自动解锁
            h_bot = {"X-Real-IP": "198.51.100.99"}
            for i in range(3):
                r = tc.post("/api/sms/poll", json={"code": f"HS-FAKE-0000-000{i}"}, headers=h_bot)
                assert r.status_code == 404
            locked = tc.post("/api/sms/poll", json={"code": valid_code}, headers=h_bot)
            assert locked.status_code == 429
            assert locked.json()["error"] == "IP_LOCKED"
            assert int(locked.headers["retry-after"]) >= 1

            now[0] += 121.0
            assert tc.post("/api/sms/poll", json={"code": valid_code}, headers=h_bot).status_code == 200

            # 3. 内存有界：模拟 60 个分散扫描 IP，内部桶数量严格不超过 max_tracked_ips (16)
            for idx in range(60):
                tc.post("/api/sms/poll", json={"code": "HS-SCAN-0000-0000"}, headers={"X-Real-IP": f"203.0.113.{idx}"})
            assert len(guard._buckets) <= 16
            assert len(guard._bad_codes) <= 16


def test_service_one_hour_expiry_from_first_use_and_legacy_db_migration(tmp_path: Path) -> None:
    clock = [1_700_000_000]
    buy_counter = [0]
    cancel_calls: list[str] = []
    status_mode = ["waiting"]  # waiting | received

    def handler(req: httpx.Request) -> httpx.Response:
        action = req.url.params.get("action")
        if action == "getNumberV2":
            buy_counter[0] += 1
            return httpx.Response(
                200,
                json={
                    "activationId": f"ttl-{buy_counter[0]}",
                    "serviceCode": "go",
                    "phoneNumber": f"4879900000{buy_counter[0]}",
                    "activationCost": 0.20,
                    "countryCode": 15,
                    "countryPhoneCode": 48,
                },
            )
        if action == "getStatusV2":
            if status_mode[0] == "received":
                return httpx.Response(200, json={"verificationType": "sms", "data": {"code": "112233", "text": "G-112233"}})
            return httpx.Response(200, text="STATUS_WAIT_CODE")
        if action == "setStatus":
            if req.url.params.get("status") == "8":
                cancel_calls.append(req.url.params["id"])
                return httpx.Response(200, text="ACCESS_CANCEL")
            return httpx.Response(200, text="ACCESS_ACTIVATION")
        return httpx.Response(404, text="BAD_ACTION")

    store = SmsStore(tmp_path / "ttl.db")
    c_expire, c_rescue = store.create_codes("google", count=2, now=clock[0])

    with _make_mock_client(handler) as client:
        svc = HeroSmsService(client=client, store=store, plans=_sample_plans(), now_fn=lambda: clock[0])

        # 1. 发卡后闲置 24 小时未首次领号：绝不会提前失效！
        clock[0] += 86400
        v1 = svc.acquire(c_expire)
        assert v1.status == "waiting"
        assert v1.code_expires_in_sec == 3600

        # 2. 59 分钟内仍正常可用
        clock[0] += 3540
        v_mid = svc.poll(c_expire)
        assert v_mid.status == "waiting"
        assert v_mid.code_expires_in_sec == 60

        # 3. 满 1 小时仍未收到短信：尽力退掉活跃号、卡密永久标 expired (410)，无法继续领号/换号
        clock[0] += 60
        with pytest.raises(ServiceError) as exp_err:
            svc.poll(c_expire)
        assert exp_err.value.code == "CODE_EXPIRED"
        assert exp_err.value.http_status == 410
        assert "ttl-1" in cancel_calls
        assert store.get_code(c_expire).status == "expired"  # type: ignore[union-attr]

        with pytest.raises(ServiceError) as again_err:
            svc.acquire(c_expire)
        assert again_err.value.code == "CODE_EXPIRED"
        assert buy_counter[0] == 1

        # 4. 压哨 1 小时时刚好已收到短信：抢救交付并永久保留（再过 10 小时仍可查看）
        svc.acquire(c_rescue)
        clock[0] += 3605
        status_mode[0] = "received"
        rescued = svc.poll(c_rescue)
        assert rescued.status == "received"
        assert rescued.sms_code == "112233"

        clock[0] += 36000
        still_visible = svc.acquire(c_rescue)
        assert still_visible.status == "received"
        assert still_visible.sms_code == "112233"

    # 5. 验证老库无 first_used_at 字段时平滑自动迁移并回填
    import sqlite3

    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(legacy_db))
    conn.executescript(
        """
        CREATE TABLE redeem_codes (
            code TEXT PRIMARY KEY, plan_id TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'unused',
            max_swaps INTEGER NOT NULL DEFAULT 5, swap_count INTEGER NOT NULL DEFAULT 0,
            active_activation_id TEXT NOT NULL DEFAULT '', sms_code TEXT NOT NULL DEFAULT '',
            sms_text TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
            created_at INTEGER NOT NULL, completed_at INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL
        );
        CREATE TABLE activations (
            activation_id TEXT PRIMARY KEY, code TEXT NOT NULL, service TEXT NOT NULL,
            country_id INTEGER NOT NULL, operator TEXT NOT NULL DEFAULT '',
            phone_full TEXT NOT NULL, dial_code TEXT NOT NULL DEFAULT '', phone_local TEXT NOT NULL DEFAULT '',
            cost_usd REAL NOT NULL DEFAULT 0.0, status TEXT NOT NULL DEFAULT 'waiting',
            sms_code TEXT NOT NULL DEFAULT '', sms_text TEXT NOT NULL DEFAULT '',
            client_ip TEXT NOT NULL DEFAULT '', created_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
        );
        INSERT INTO redeem_codes VALUES ('HS-OLD1-0000-0001','google','active',5,0,'a1','','','',1000,0,1010);
        INSERT INTO activations VALUES ('a1','HS-OLD1-0000-0001','go',15,'','48123','+48','123',0.2,'waiting','','','',1010,2210,1010);
        """
    )
    conn.commit()
    conn.close()

    migrated = SmsStore(legacy_db)
    rec = migrated.get_code("HS-OLD1-0000-0001")
    assert rec is not None and rec.first_used_at == 1010


def test_lifecycle_logs_capture_all_nodes_and_native_backup(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import logging
    import os

    db_file = tmp_path / "audit.db"
    cfg_file = tmp_path / "audit_cfg.json"
    log_path = tmp_path / "hero_sms.log"
    cfg_file.write_text(json.dumps({"db_path": str(db_file)}), encoding="utf-8")

    # 1. 验证 VIRTUAL_SHOP_LOG_DIR='-' 禁盘模式绝不写文件
    monkeypatch.setenv("VIRTUAL_SHOP_LOG_DIR", "-")
    configure_logging(log_file=log_path)
    assert not log_path.exists()

    # 2. 开启持久化滚动日志，跑一遍完整生命周期并核查所有关键节点字段是否齐全且绝不泄密
    monkeypatch.delenv("VIRTUAL_SHOP_LOG_DIR", raising=False)
    configure_logging(log_file=log_path)

    clock = [1_700_000_000]
    buy_n = [0]
    status_mode = ["waiting"]

    def handler(req: httpx.Request) -> httpx.Response:
        action = req.url.params.get("action")
        if action == "getNumberV2":
            buy_n[0] += 1
            return httpx.Response(
                200,
                json={
                    "activationId": f"act-{buy_n[0]}",
                    "serviceCode": "go",
                    "phoneNumber": f"4879900000{buy_n[0]}",
                    "activationCost": 0.24,
                    "countryCode": 15 if buy_n[0] == 1 else 117,
                    "countryPhoneCode": 48 if buy_n[0] == 1 else 351,
                },
            )
        if action == "getStatusV2":
            if status_mode[0] == "received":
                return httpx.Response(
                    200,
                    json={
                        "verificationType": "sms",
                        "data": {"code": "987654", "text": "G-987654 is your Google verification code."},
                    },
                )
            return httpx.Response(200, text="STATUS_WAIT_CODE")
        if action == "setStatus":
            return httpx.Response(200, text="ACCESS_CANCEL" if req.url.params.get("status") == "8" else "ACCESS_ACTIVATION")
        return httpx.Response(404, text="BAD_ACTION")

    store = SmsStore(db_file)
    code = store.create_codes("google", count=1, note="16688第一批", now=clock[0])[0]
    secret_key = "SUPER-SECRET-HERO-KEY-DO-NOT-LOG"

    try:
        with _make_mock_client(handler, api_key=secret_key) as client:
            svc = HeroSmsService(client=client, store=store, plans=_sample_plans(), now_fn=lambda: clock[0])
            with TestClient(create_app(service=svc)) as tc:
                buyer_hdr = {"X-Real-IP": "198.51.100.21"}
                # 节点 A：无效卡密拒绝
                assert tc.post("/api/sms/acquire", json={"code": "HS-NOPE-0000-0000"}, headers=buyer_hdr).status_code == 404
                # 节点 B：首次领号
                assert tc.post("/api/sms/acquire", json={"code": code}, headers=buyer_hdr).status_code == 200
                # 节点 C：未满 2 分钟换号被拦截
                assert tc.post("/api/sms/swap", json={"code": code}, headers=buyer_hdr).status_code == 409
                # 节点 D：满 2 分钟退号并换新号
                clock[0] += CANCEL_COOLDOWN_SEC
                assert tc.post("/api/sms/swap", json={"code": code}, headers=buyer_hdr).status_code == 200
                # 节点 E：收到验证码成单
                status_mode[0] = "received"
                assert tc.post("/api/sms/poll", json={"code": code}, headers=buyer_hdr).status_code == 200
                # 节点 F：买家再次回显已成单卡密
                assert tc.post("/api/sms/acquire", json={"code": code}, headers=buyer_hdr).status_code == 200
    finally:
        for h in list(logging.getLogger("hero_sms").handlers):
            h.flush()
            h.close()
        logging.getLogger("hero_sms").handlers.clear()

    content = log_path.read_text(encoding="utf-8")
    assert secret_key not in content
    assert len(content) >= 19 and content[4] == "-" and content[7] == "-" and content[10] == " "
    assert "[拒绝]" in content and "HS-NOPE-0000-0000" in content
    assert "[领号]" in content and f"code={code}" in content and "ip=198.51.100.21" in content and "phone=+48799000001" in content
    assert "[换号拦截]" in content and "CANCEL_COOLDOWN" in content
    assert "[退号]" in content and "act=act-1" in content
    assert "[换号 1/5]" in content and "act=act-2" in content and "phone=+48799000002" in content
    assert "[成单]" in content and "sms_code=987654" in content and "G-987654" in content
    assert "[回显成单]" in content

    # 3. 原生 SQLite 在线热备 + 自动清理超过 14 天的旧快照
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    stale = backup_dir / "hero_sms_2020-01-01.db"
    stale.write_bytes(b"old")
    old_mtime = time.time() - 30 * 86400
    os.utime(stale, (old_mtime, old_mtime))

    assert cli.main(["--config", str(cfg_file), "backup", "--dir", str(backup_dir), "--keep-days", "14"]) == 0
    out_bak = capsys.readouterr().out
    assert "已热备数据库" in out_bak and "清理过期快照 1 份" in out_bak
    assert not stale.exists()
    snaps = list(backup_dir.glob("hero_sms_*.db"))
    assert len(snaps) == 1
    assert SmsStore(snaps[0]).get_code(code).sms_code == "987654"  # type: ignore[union-attr]


def test_cloud_revoke_page_fail_closed_auth_and_void_flow(tmp_path: Path) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.params.get("action") == "getNumberV2":
            return httpx.Response(
                200,
                json={
                    "activationId": "rev-act-1",
                    "serviceCode": "go",
                    "phoneNumber": "48799001122",
                    "activationCost": 0.25,
                    "countryCode": 15,
                    "countryPhoneCode": 48,
                },
            )
        return httpx.Response(200, text="STATUS_WAIT_CODE")

    store = SmsStore(tmp_path / "revoke.db")
    c_unused, c_active = store.create_codes("google", count=2, note="1229批次", now=1_700_000_000)

    with _make_mock_client(handler) as client:
        svc = HeroSmsService(client=client, store=store, plans=_sample_plans(), now_fn=lambda: 1_700_000_010)
        svc.acquire(c_active, client_ip="203.0.113.55")

        # 1. Fail-Closed：未配置或使用弱/短路径（如 revoke / 过短）时，管理路由完全不注册（全 404）
        for bad_cfg in (
            AppConfig(plans=_sample_plans()),
            AppConfig(admin_path="revoke", plans=_sample_plans()),
            AppConfig(admin_path="ops-short", plans=_sample_plans()),
        ):
            with TestClient(create_app(service=svc, config=bad_cfg)) as tc:
                assert tc.get("/revoke").status_code == 404
                assert tc.get("/ops-short").status_code == 404

        # 2. 正确配置高熵私密路径（免二次口令，打开即用）
        slug = "ops-void-9x7k3m8a"
        good_cfg = AppConfig(admin_path=slug, plans=_sample_plans())
        now = [1000.0]
        guard = IpGuard(write_limit=30, bad_code_limit=3, lockout_sec=120.0, now_fn=lambda: now[0])

        with TestClient(create_app(service=svc, config=good_cfg, ip_guard=guard)) as tc:
            # 固定 /revoke 依然 404；私密路径直开页面且禁止搜索引擎收录
            assert tc.get("/revoke").status_code == 404
            page = tc.get(f"/{slug}")
            assert page.status_code == 200
            assert "卡密查询与作废管理" in page.text
            assert "仅保存备注（不作废）" in page.text
            assert slug not in page.text
            assert page.headers.get("cache-control") == "no-store"
            assert "noindex" in (page.headers.get("x-robots-tag") or "")
            assert page.headers.get("referrer-policy") == "no-referrer"

            # 直接查询 & 仅保存备注（不改变原状态！）
            h_ok = {"X-Real-IP": "198.51.100.1"}
            insp = tc.get(f"/{slug}/api/inspect", params={"code": c_unused}, headers=h_ok)
            assert insp.status_code == 200 and insp.json()["key"]["status"] == "unused"
            assert insp.json()["key"]["activations"] == []

            note_only = tc.post(
                f"/{slug}/api/note",
                json={"code": c_unused, "admin_note": "客户来问还没用，先标记观察"},
                headers=h_ok,
            )
            assert note_only.status_code == 200
            assert note_only.json()["key"]["status"] == "unused"
            assert note_only.json()["key"]["admin_note"] == "客户来问还没用，先标记观察"

            void_resp = tc.post(
                f"/{slug}/api/void",
                json={"code": c_unused, "reason": "售后退款作废", "admin_note": "订单 10086 已退"},
                headers=h_ok,
            )
            assert void_resp.status_code == 200
            vdata = void_resp.json()
            assert vdata["already_voided"] is False
            assert vdata["key"]["status"] == "voided"
            assert vdata["key"]["void_reason"] == "售后退款作废"
            assert vdata["key"]["admin_note"] == "客户来问还没用，先标记观察\n订单 10086 已退"

            # 买家立刻无法再使用已作废卡密
            assert tc.post("/api/sms/acquire", json={"code": c_unused}, headers={"X-Real-IP": "198.51.100.2"}).status_code == 403

            # 对已作废卡密可追加备注
            append_resp = tc.post(
                f"/{slug}/api/void",
                json={"code": c_unused, "reason": "测试", "admin_note": "补充：已核实未扣费"},
                headers=h_ok,
            )
            assert append_resp.status_code == 200
            assert append_resp.json()["already_voided"] is True
            assert "补充：已核实未扣费" in append_resp.json()["key"]["admin_note"]

            # 接码中（active）卡密可查到完整领号明细数组；默认拒绝作废（409），显式传 force=True 才允许作废
            insp_act = tc.get(f"/{slug}/api/inspect", params={"code": c_active}, headers=h_ok)
            assert insp_act.status_code == 200
            act_key = insp_act.json()["key"]
            assert act_key["activation_count"] == 1
            assert len(act_key["activations"]) == 1
            assert act_key["activations"][0]["phone_full"] == "48799001122"
            assert act_key["activations"][0]["country_name"] == "波兰 Poland"
            assert act_key["activations"][0]["client_ip"] == "203.0.113.55"

            deny = tc.post(f"/{slug}/api/void", json={"code": c_active, "reason": "超时未收码退款"}, headers=h_ok)
            assert deny.status_code == 409

            forced = tc.post(
                f"/{slug}/api/void",
                json={"code": c_active, "reason": "超时未收码退款", "admin_note": "买家关页已退", "force": True},
                headers=h_ok,
            )
            assert forced.status_code == 200
            assert forced.json()["key"]["status"] == "voided"


def test_client_dual_domain_failover_sticky_reverse_and_no_double_buy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """验证官方双域名自动容灾：
    1. 主域名 hero-sms.com 建连/DNS 失败时自动切往 hero-sms.io 并粘性锁定，后续请求直走健康域名；
    2. 付费买号 getNumberV2 仅在建连/DNS 失败（尚未送达服务端）时允许切备用域名；已发包后的 ReadTimeout 严禁重试（防双扣）；
    3. 当 hero-sms.io 后续不可达而 hero-sms.com 恢复时自动切回 hero-sms.com；
    4. 自定义非官方 base_url 默认不向外网 hero-sms.io 回退（Fail-Closed）；
    5. config.py 支持 fallback_base_urls 配置与 HERO_SMS_FALLBACK_BASE_URLS 环境变量，/api/health 暴露 active_base_url。
    """
    calls: list[str] = []
    mode = {"com_down": True, "io_down": False, "read_timeout_buy": False}

    def handler(req: httpx.Request) -> httpx.Response:
        host = req.url.host
        action = req.url.params.get("action", "")
        calls.append(f"{host}:{action}")
        if host == "hero-sms.com" and mode["com_down"]:
            raise httpx.ConnectError("[Errno -2] Name or service not known", request=req)
        if host == "hero-sms.io" and mode["io_down"]:
            raise httpx.ConnectError("[Errno -2] Name or service not known", request=req)
        if action == "getNumberV2":
            if mode["read_timeout_buy"]:
                raise httpx.ReadTimeout("read timed out after send", request=req)
            return httpx.Response(
                200,
                json={
                    "activationId": "9001",
                    "serviceCode": "go",
                    "phoneNumber": "48799000111",
                    "activationCost": 0.21,
                    "countryCode": 15,
                    "countryPhoneCode": 48,
                    "activationOperator": "play",
                },
            )
        if action == "getBalance":
            return httpx.Response(200, text="ACCESS_BALANCE:12.34")
        return httpx.Response(200, text="{}")

    client = HeroSmsClient(
        api_key="k-test",
        base_url="https://hero-sms.com",
        transport=httpx.MockTransport(handler),
    )
    assert client.base_urls == ("https://hero-sms.com", "https://hero-sms.io")
    assert client.active_base_url == "https://hero-sms.com"

    # 1. hero-sms.com 建连失败 -> 付费买号安全切往 hero-sms.io 并粘性锁定
    act = client.request_number("go", 15, max_price=0.30)
    assert act.activation_id == "9001"
    assert client.active_base_url == "https://hero-sms.io"
    assert calls == ["hero-sms.com:getNumberV2", "hero-sms.io:getNumberV2"]

    # 2. 后续请求直接命中已锁定的 hero-sms.io，不再浪费时间探测挂掉的 .com
    calls.clear()
    assert client.get_balance() == pytest.approx(12.34)
    assert calls == ["hero-sms.io:getBalance"]

    # 3. 付费买号遇到已发包 ReadTimeout -> 绝对禁止重试另一个域名（严防双扣）
    calls.clear()
    mode["com_down"] = False
    mode["read_timeout_buy"] = True
    with pytest.raises(HeroSmsError) as exc_info:
        client.request_number("go", 15, max_price=0.30)
    assert exc_info.value.code == "TIMEOUT"
    assert calls == ["hero-sms.io:getNumberV2"]

    # 4. 反向切回：当 .io 故障且 .com 恢复时自动回切 .com
    calls.clear()
    mode["read_timeout_buy"] = False
    mode["io_down"] = True
    assert client.get_balance() == pytest.approx(12.34)
    assert client.active_base_url == "https://hero-sms.com"
    assert calls == ["hero-sms.io:getBalance", "hero-sms.com:getBalance"]
    client.close()

    # 5. 非官方自定义地址默认 Fail-Closed 不私自切外网
    custom_client = HeroSmsClient(api_key="k", base_url="http://127.0.0.1:9999")
    assert custom_client.base_urls == ("http://127.0.0.1:9999",)
    custom_client.close()

    # 6. 配置与环境变量解析
    cfg_file = tmp_path / "cfg.json"
    cfg_file.write_text(json.dumps({"base_url": "https://hero-sms.com", "fallback_base_urls": ["https://hero-sms.io", "https://mirror.example.com/"]}), encoding="utf-8")
    cfg1 = load_config(cfg_file)
    assert cfg1.fallback_base_urls == ("https://hero-sms.io", "https://mirror.example.com")

    monkeypatch.setenv("HERO_SMS_FALLBACK_BASE_URLS", "https://hero-sms.io, https://alt.example.com/")
    cfg2 = load_config(cfg_file)
    assert cfg2.fallback_base_urls == ("https://hero-sms.io", "https://alt.example.com")


