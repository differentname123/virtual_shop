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
from workbench.app import create_workbench_app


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

    def list_recent_runs(self, *, limit: int = 20) -> list[Any]:
        return []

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


def test_workbench_pages_and_refresh_lock() -> None:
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
    assert "上架到前台" in r_offers.text
    assert "复制上架代码" not in r_offers.text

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


class _FakeItemStore:
    def __init__(self, initial_items: Optional[list[Any]] = None) -> None:
        self._items: dict[str, Any] = {it.slug: it for it in (initial_items or [])}

    def count_source_buckets(self) -> dict[str, int]:
        vals = list(self._items.values())
        return {
            "manual_total": sum(1 for x in vals if x.source_id == "manual_db"),
            "manual_enabled": sum(1 for x in vals if x.source_id == "manual_db" and x.enabled),
            "self_enabled": sum(1 for x in vals if x.source_id == "self" and x.enabled),
            "raw_enabled": sum(1 for x in vals if x.source_id not in ("manual_db", "self") and x.enabled),
        }

    def list_all_items(self, *, only_managed: bool = False, limit: int = 500) -> list[Any]:
        vals = list(self._items.values())
        if only_managed:
            vals = [x for x in vals if x.source_id in ("manual_db", "self")]
        return sorted(vals, key=lambda x: (-x.rank_score, x.slug))[:limit]

    def get_any_by_slug(self, slug: str) -> Optional[Any]:
        return self._items.get(slug)

    def save_item(self, item: Any) -> None:
        self._items[item.slug] = item

    def set_item_enabled(self, slug: str, enabled: bool) -> bool:
        if slug not in self._items:
            return False
        self._items[slug] = self._items[slug].model_copy(update={"enabled": enabled})
        return True

    def delete_item(self, slug: str) -> bool:
        return self._items.pop(slug, None) is not None

    def deactivate_non_manual_items(self) -> int:
        changed = 0
        for k, v in list(self._items.items()):
            if v.source_id not in ("manual_db", "self") and v.enabled:
                self._items[k] = v.model_copy(update={"enabled": False})
                changed += 1
        return changed


def test_workbench_clean_selection_and_storefront_crud() -> None:
    from catalog.schema import Item

    now = "2026-12-02T00:00:00+00:00"
    offers = [
        SupplyOffer(
            source_id="cccrad",
            external_id="1",
            title="🔥ChatGPT Plus 官方直充月卡",
            summary="30天官充",
            category="ai_subscription",
            price=109.0,
            currency="CNY",
            in_stock=True,
            delivery_mode="auto_card",
            url="https://cccrad.example/1",
            fetched_at=now,
        ),
        SupplyOffer(
            source_id="ai_iq6",
            external_id="1",
            title="ChatGPT Plus 官方直充月卡",
            summary="自动充值",
            category="ai_subscription",
            price=110.0,
            currency="CNY",
            in_stock=True,
            delivery_mode="auto_card",
            url="https://iq6.example/1",
            fetched_at=now,
        ),
        SupplyOffer(
            source_id="happyapi",
            external_id="m1",
            title="gpt-4o-mini-token",
            category="ai_api",
            price=0.01,
            currency="USD",
            in_stock=True,
            fetched_at=now,
        ),
    ]
    fake_settings = types.SimpleNamespace(
        SITE_TITLE="DemoShop",
        PUBLISH_MODE="monetized_only",
        HOST="0.0.0.0",
        PORT=8888,
        ENABLED_SOURCES=["cccrad", "ai_iq6", "happyapi"],
        SHOP_LISTINGS=[],
        CPS_SOURCES={},
        AFFILIATE_QUERY_PARAMS={},
    )
    supply_store = _FakeSupplyStore(offers=offers, events=[], statuses=[])
    item_store = _FakeItemStore(initial_items=[
        Item(
            slug="old-raw-preview",
            title="待清理原始展示",
            category="AI 订阅",
            price="¥99",
            source_id="cccrad",
            url="https://cccrad.example/1",
            enabled=True,
        )
    ])

    app = create_workbench_app(
        supply_store=supply_store,
        item_store=item_store,
        telemetry_store=_FakeTelemetryStore(),
        settings_module=fake_settings,
    )
    client = TestClient(app)

    # 1. 工作台首页原样直出拉取到的全部原始报价，不做擅自折叠或过滤
    r_all = client.get("/")
    assert r_all.status_code == 200
    assert "gpt-4o-mini-token" in r_all.text
    assert "ChatGPT Plus 官方直充月卡" in r_all.text
    assert "上架到前台" in r_all.text

    # 2. Fail-Closed 校验：公开上架但缺少 URL 或脚本注入地址必须被拒绝
    bad_empty = client.post("/api/storefront/save", json={
        "slug": "gpt-plus-manual",
        "title": "我的GPT会员",
        "sell_price": 139,
        "enabled": True,
        "url": "",
    })
    assert bad_empty.status_code == 400 and bad_empty.json()["ok"] is False

    bad_xss = client.post("/api/storefront/save", json={
        "slug": "gpt-plus-manual",
        "title": "我的GPT会员",
        "sell_price": 139,
        "enabled": True,
        "url": "javascript:alert(1)",
    })
    assert bad_xss.status_code == 400 and bad_xss.json()["ok"] is False

    # 3. 合法写入独立前台库（写入 manual_db，且返回公开浏览路径）
    ok_save = client.post("/api/storefront/save", json={
        "slug": "gpt-plus-manual",
        "title": "ChatGPT Plus 官方直充（独立维护）",
        "category": "AI 订阅",
        "route_type": "markup",
        "sell_price": 139.0,
        "currency": "CNY",
        "url": "https://ldxp.example/item/gpt",
        "cover": "https://img.example/gpt.png",
        "summary": "独立店铺商品，永不被抓取覆写",
        "tags": "官方直充, 30天质保",
        "enabled": True,
    })
    assert ok_save.status_code == 200 and ok_save.json()["ok"] is True
    assert ok_save.json()["public_url"] == "http://127.0.0.1:8888/p/gpt-plus-manual"
    saved = item_store.get_any_by_slug("gpt-plus-manual")
    assert saved is not None and saved.source_id == "manual_db" and saved.rank_score == 2000.0

    # 4. 前台库页面查看、读单品详情、上下架切换、下线旧预览商品与删除
    r_sf = client.get("/storefront")
    assert r_sf.status_code == 200
    assert "ChatGPT Plus 官方直充（独立维护）" in r_sf.text
    assert "下线其余爬虫展示" in r_sf.text

    r_get = client.get("/api/storefront/item?slug=gpt-plus-manual")
    assert r_get.status_code == 200 and r_get.json()["item"]["cover"] == "https://img.example/gpt.png"

    r_deact = client.post("/api/storefront/deactivate-raw")
    assert r_deact.status_code == 200 and r_deact.json()["deactivated"] == 1
    assert item_store.get_any_by_slug("old-raw-preview").enabled is False  # type: ignore[union-attr]

    r_tog = client.post("/api/storefront/toggle", json={"slug": "gpt-plus-manual", "enabled": False})
    assert r_tog.status_code == 200 and item_store.get_any_by_slug("gpt-plus-manual").enabled is False  # type: ignore[union-attr]

    r_del = client.post("/api/storefront/delete", json={"slug": "gpt-plus-manual"})
    assert r_del.status_code == 200 and item_store.get_any_by_slug("gpt-plus-manual") is None
