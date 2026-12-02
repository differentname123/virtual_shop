# -*- coding: utf-8 -*-
"""内部选品工作台离线单元测试：选品检索、代码片段生成、毛利告警、异动看板与手动刷新锁。"""
from __future__ import annotations

import threading
import time
import types
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi.testclient import TestClient

from supply.schema import FetchStatus, SourceStatusRecord, SupplyOffer
from workbench.app import build_listing_snippet, create_workbench_app


class _FakeSupplyStore:
    def __init__(self, offers: list[SupplyOffer], events: list[dict[str, Any]], statuses: list[SourceStatusRecord]) -> None:
        self._offers_list = offers
        self._events_list = events
        self._statuses = statuses

    def query_offers(self, **kwargs: Any) -> dict[str, Any]:
        q = (kwargs.get("q") or "").strip().lower()
        items = [o for o in self._offers_list if (not q or q in o.title.lower())]
        return {"items": items, "total": len(items), "page": 1, "page_size": 30, "total_pages": 1}

    def list_source_statuses(self) -> list[SourceStatusRecord]:
        return list(self._statuses)

    def get_offers_by_keys(self, keys: list[tuple[str, str]]) -> dict[tuple[str, str], SupplyOffer]:
        wanted = set(keys)
        return {(o.source_id, o.external_id): o for o in self._offers_list if (o.source_id, o.external_id) in wanted}

    def list_recent_events(self, *, limit: int = 100, event_type: Optional[str] = None, source_id: Optional[str] = None) -> list[dict[str, Any]]:
        out = list(self._events_list)
        if event_type:
            out = [e for e in out if e.get("event_type") == event_type]
        if source_id:
            out = [e for e in out if e.get("source_id") == source_id]
        return out[:limit]

    def get_offer_stats(self) -> dict[str, Any]:
        return {"total_active": len(self._offers_list), "by_source": [], "by_category": []}


class _FakeTelemetryStore:
    def record_event(self, **kwargs: str) -> None:
        pass

    def get_summary(self, *, days: int = 7) -> dict[str, Any]:
        return {
            "days": days,
            "total_views": 42,
            "total_clicks": 11,
            "by_route": {"markup": 7, "cps": 4},
            "top_clicked": [{"slug": "gpt-plus-30d", "title": "GPT Plus 月卡", "route_type": "markup", "target_host": "ldxp.example", "count": 7}],
            "top_viewed": [],
        }


def test_workbench_pages_snippet_and_refresh_lock() -> None:
    now = "2026-12-02T00:00:00+00:00"
    offer = SupplyOffer(
        source_id="ai_iq6",
        external_id="gpt-plus",
        title="ChatGPT Plus 菲区官充",
        summary="30天官充",
        category="ai_subscription",
        price=110.0,
        currency="CNY",
        billing_cycle="monthly",
        in_stock=True,
        delivery_mode="auto_card",
        url="https://ai.iq6.cn/products/gpt-plus",
        fetched_at=now,
    )
    snippet = build_listing_snippet(offer, markup_ratio=1.3)
    assert "ai_iq6:gpt-plus" in snippet
    assert "143.0" in snippet
    assert "True" in snippet

    fake_settings = types.SimpleNamespace(
        SITE_TITLE="DemoShop",
        PUBLISH_MODE="monetized_only",
        ENABLED_SOURCES=["ai_iq6", "nf_video"],
        SHOP_LISTINGS=[{
            "slug": "gpt-plus-30d",
            "title": "GPT Plus 月卡",
            "sell_price": 139.0,
            "currency": "CNY",
            "buy_url": "https://ldxp.example/buy/gpt",
            "upstream": "ai_iq6:gpt-plus",
        }],
        CPS_SOURCES={"nf_video": {"aff": "myaff"}},
        AFFILIATE_QUERY_PARAMS={},
    )
    store = _FakeSupplyStore(
        offers=[offer],
        events=[{
            "event_type": "price_up",
            "source_id": "ai_iq6",
            "external_id": "gpt-plus",
            "title": "ChatGPT Plus 菲区官充",
            "currency": "CNY",
            "old_price": 100.0,
            "new_price": 110.0,
            "delta_pct": 10.0,
            "created_at": datetime.now(timezone.utc),
        }],
        statuses=[SourceStatusRecord(
            source_id="ai_iq6",
            display_name="IQ6 AI",
            section=1,
            section_name="S1",
            homepage="https://ai.iq6.cn",
            monetization_mode="resale_manual",
            compliance_zone="isolated_grey",
            default_enabled=True,
            enabled_effective=True,
            requires_proxy=False,
            requires_auth=False,
            status=FetchStatus.OK,
            fetched_at=now,
            active_db_count=10,
            duration_ms=420,
        )],
    )

    gate = threading.Event()
    def _refresh() -> dict[str, Any]:
        gate.wait(timeout=2.0)
        return {"upserted": 10}

    app = create_workbench_app(
        supply_store=store,
        telemetry_store=_FakeTelemetryStore(),
        refresh_fn=_refresh,
        settings_module=fake_settings,
    )
    client = TestClient(app)

    r_offers = client.get("/?q=ChatGPT")
    assert r_offers.status_code == 200
    assert "ChatGPT Plus 菲区官充" in r_offers.text
    assert "复制上架代码" in r_offers.text

    r_list = client.get("/listings")
    assert r_list.status_code == 200
    assert "monetized_only" in r_list.text
    assert "29.0" in r_list.text  # 139 - 110 毛利
    assert "展开 1 对 N 实时供货平台路由" in r_list.text
    assert "ai_iq6:gpt-plus" in r_list.text
    assert "nf_video" in r_list.text

    r_alerts = client.get("/alerts")
    assert r_alerts.status_code == 200
    assert "上游涨价" in r_alerts.text
    assert "影响已绑定自营品" in r_alerts.text

    r_stats = client.get("/stats")
    assert r_stats.status_code == 200
    assert "42" in r_stats.text
    assert "11" in r_stats.text
    assert "IQ6 AI" in r_stats.text

    # 并发刷新互斥测试
    r1 = client.post("/api/refresh")
    assert r1.status_code == 200 and r1.json()["started"] is True
    r2 = client.post("/api/refresh")
    assert r2.status_code == 200 and r2.json()["started"] is False
    gate.set()
    time.sleep(0.05)
    st = client.get("/api/refresh-status").json()
    assert st["running"] is False and st["last_result"] == {"upserted": 10}
