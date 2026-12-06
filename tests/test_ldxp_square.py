# -*- coding: utf-8 -*-
"""链动小铺货源广场 (wzyp.cn) 全量商家与商品拉取及工作台专项测试。"""
from __future__ import annotations

import json
import threading
import time
import types
from pathlib import Path
from typing import Any, Optional

import pytest
from fastapi.testclient import TestClient

from core.config_loader import invalidate_config_cache
from supply.adapters import build_default_registry
from supply.http_client import ChallengeInfo, HttpResponse, SupplyHttpClient
from supply.ldxp_square import (
    LdxpApiError,
    LdxpAuthError,
    LdxpChallengeError,
    LdxpSourceSquareAdapter,
    LdxpSquareClient,
    _LdxpCurlTransport,
    _format_ldxp_cookies,
    export_ldxp_csv_text,
    extract_ldxp_credentials_headless,
    has_ldxp_profile,
    normalize_ldxp_token,
    parse_agent_keys,
    parse_merchant_item,
    parse_product_item,
    resolve_ldxp_profile_dir,
    run_ldxp_task,
    summarize_merchant_goods,
    sync_ldxp_square,
)
from supply.schema import FetchStatus, LdxpMerchant, LdxpShop, SupplyOffer
from supply.store import SupplyMongoConfig, SupplyStore, SupplyStoreError, resolve_supply_mongo_config
from workbench.app import create_workbench_app


def _json_http_resp(url: str, payload: dict[str, Any], status_code: int = 200) -> HttpResponse:
    return HttpResponse(
        url=url,
        final_url=url,
        status_code=status_code,
        headers={"Content-Type": "application/json"},
        text=json.dumps(payload, ensure_ascii=False),
    )


class _StubHttpClient:
    """按请求路由与 JSON 请求体精确回放真实 wzyp.cn 响应契约的离线测试桩。"""

    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[tuple[str, dict[str, Any], dict[str, str]]] = []
        self.closed = False

    def post(
        self,
        url: str,
        *,
        headers: Optional[dict[str, str]] = None,
        json_body: Any = None,
        **kwargs: Any,
    ) -> HttpResponse:
        body = dict(json_body or {})
        hdrs = dict(headers or {})
        self.calls.append((url, body, hdrs))
        return self._handler(url, body, hdrs)

    def close(self) -> None:
        self.closed = True


class _FakeLdxpSupplyStore:
    """兼容同步引擎与工作台路由的内存版 SupplyStore 测试替身。"""

    def __init__(self) -> None:
        self.merchants: dict[str, LdxpMerchant] = {}
        self.shops: dict[str, LdxpShop] = {}
        self.offers: dict[tuple[str, str], SupplyOffer] = {}
        self.statuses: list[Any] = []
        self.stale_cutoff: str = ""

    def ensure_indexes(self) -> None:
        pass

    def upsert_ldxp_merchants(
        self,
        merchants: list[LdxpMerchant],
        *,
        mark_missing_square_inactive: bool = False,
    ) -> tuple[int, int]:
        for m in merchants:
            prev = self.merchants.get(m.agent_key)
            if prev is not None:
                # 验证目录更新不覆盖已拉取商品统计
                merged = m.model_copy(
                    update={
                        "goods_synced_at": prev.goods_synced_at,
                        "fetched_goods_count": prev.fetched_goods_count,
                        "in_stock_goods_count": prev.in_stock_goods_count,
                        "connected_goods_count": prev.connected_goods_count,
                        "min_cost_price": prev.min_cost_price,
                        "max_cost_price": prev.max_cost_price,
                        "min_retail_price": prev.min_retail_price,
                        "goods_types": prev.goods_types,
                        "categories": prev.categories,
                        "contact_qq": prev.contact_qq,
                        "contact_wechat": prev.contact_wechat,
                        "last_goods_error": prev.last_goods_error,
                    }
                )
                self.merchants[m.agent_key] = merged
            else:
                self.merchants[m.agent_key] = m
        deactivated = 0
        if mark_missing_square_inactive and merchants:
            keep = {m.agent_key for m in merchants}
            for k, v in list(self.merchants.items()):
                if v.source == "square" and v.in_square and k not in keep:
                    self.merchants[k] = v.model_copy(update={"in_square": False})
                    deactivated += 1
        return (len(merchants), deactivated)

    def ensure_ldxp_manual_merchants(self, agent_keys: list[str], **kwargs: Any) -> int:
        cnt = 0
        for key in agent_keys:
            if key not in self.merchants:
                self.merchants[key] = LdxpMerchant(
                    agent_key=key,
                    nickname=key,
                    source="manual_agent_key",
                    in_square=False,
                    dock_page_url=f"https://wzyp.cn/merchant/my_parent/parent_goods?agent_key={key}",
                )
                cnt += 1
        return cnt

    def update_ldxp_merchant_goods_stats(self, agent_key: str, **stats: Any) -> None:
        base = self.merchants.get(agent_key) or LdxpMerchant(agent_key=agent_key, source="manual_agent_key", in_square=False)
        self.merchants[agent_key] = base.model_copy(update=stats)

    def list_ldxp_merchants_for_sync(
        self,
        *,
        include_empty: bool = False,
        skip_synced_within_hours: float = 0.0,
        only_agent_keys: Optional[list[str]] = None,
    ) -> list[LdxpMerchant]:
        items = list(self.merchants.values())
        if only_agent_keys:
            wanted = set(only_agent_keys)
            items = [m for m in items if m.agent_key in wanted]
        elif not include_empty:
            items = [m for m in items if m.goods_count > 0 or m.source in ("manual_agent_key", "discovered_shop")]
        if skip_synced_within_hours > 0:
            items = [m for m in items if not (m.goods_synced_at and not m.last_goods_error)]
        items.sort(key=lambda m: (not m.is_top, -m.goods_count, m.agent_key))
        return items

    def upsert_offers(self, source_id: str, offers: list[SupplyOffer], *, deactivate_missing: bool = False) -> tuple[int, int]:
        for o in offers:
            self.offers[(source_id, o.external_id)] = o
        return (len(offers), 0)

    def count_active_offers(self, source_id: str) -> int:
        return sum(1 for (sid, _), o in self.offers.items() if sid == source_id and o.active)

    def deactivate_stale_offers(self, source_id: str, older_than_iso: str) -> int:
        self.stale_cutoff = older_than_iso
        return 0

    def deactivate_stale_ldxp_merchant_offers(self, agent_key: str, keep_external_ids: list[str]) -> int:
        keep = {str(x) for x in keep_external_ids}
        changed = 0
        for (sid, eid), off in list(self.offers.items()):
            if sid == "ldxp" and off.active and (off.specs or {}).get("agent_key") == agent_key and eid not in keep:
                self.offers[(sid, eid)] = off.model_copy(update={"active": False})
                changed += 1
        return changed

    def iter_ldxp_merchant_shop_rows(self) -> list[dict[str, Any]]:
        return [
            {
                "agent_key": m.agent_key,
                "nickname": m.nickname,
                "shop_url": m.shop_url,
                "in_square": m.in_square,
                "source": m.source,
            }
            for m in self.merchants.values()
        ]

    def iter_ldxp_offer_shop_rows(self) -> list[dict[str, Any]]:
        return [
            {
                "source_id": o.source_id,
                "url": o.url,
                "shop_name": o.shop_name,
                "specs": dict(o.specs or {}),
            }
            for o in self.offers.values()
            if o.source_id != "ldxp" and o.origin_platform == "ldxp"
        ]

    def upsert_ldxp_shop_seeds(self, seeds: list[LdxpShop]) -> int:
        for s in seeds:
            prev = self.shops.get(s.shop_slug_key)
            if prev is None:
                self.shops[s.shop_slug_key] = s
            else:
                self.shops[s.shop_slug_key] = prev.model_copy(
                    update={
                        "shop_slug": s.shop_slug,
                        "shop_url": s.shop_url,
                        "in_square": s.in_square,
                        "agent_key": s.agent_key or prev.agent_key,
                        "discovered_sources": s.discovered_sources,
                        "wide_shop_names": s.wide_shop_names,
                        "wide_offer_count": s.wide_offer_count,
                        "seed_updated_at": s.seed_updated_at,
                    }
                )
        return len(seeds)

    def update_ldxp_shop_info(self, shop_slug_key: str, **fields: Any) -> None:
        key = shop_slug_key.lower()
        base = self.shops.get(key) or LdxpShop(shop_slug_key=key)
        self.shops[key] = base.model_copy(update=fields)

    def list_ldxp_shops_for_sync(self, *, only_without_agent_key: bool = False) -> list[LdxpShop]:
        items = [s for s in self.shops.values() if (not s.agent_key if only_without_agent_key else True)]
        items.sort(key=lambda s: (0 if not s.agent_key else 1, -int(s.wide_offer_count or 0), s.shop_slug_key))
        return items

    def list_ldxp_shops_for_llm_extract(self) -> list[LdxpShop]:
        items = [s for s in self.shops.values() if not s.agent_key]
        items.sort(key=lambda s: (-int(s.wide_offer_count or 0), s.shop_slug_key))
        return items

    def ensure_ldxp_discovered_merchants(
        self,
        shops: list[LdxpShop],
        *,
        fetched_at: str = "",
        base_url: str = "https://wzyp.cn",
    ) -> int:
        cnt = 0
        for s in shops:
            key = str(s.agent_key or "").strip()
            if not key or key in self.merchants:
                continue
            self.merchants[key] = LdxpMerchant(
                agent_key=key,
                nickname=s.nickname or (s.wide_shop_names[0] if s.wide_shop_names else key),
                intro=s.description,
                shop_url=s.shop_url,
                source="discovered_shop",
                in_square=bool(s.in_square),
                dock_page_url=f"{base_url.rstrip('/')}/merchant/my_parent/parent_goods?agent_key={key}",
                square_fetched_at=fetched_at,
            )
            cnt += 1
        return cnt

    def query_ldxp_shops(self, *, q: Optional[str] = None, filter_mode: str = "", **kwargs: Any) -> dict[str, Any]:
        items = list(self.shops.values())
        if filter_mode == "missing_agent_key":
            items = [s for s in items if not s.agent_key]
        elif filter_mode == "waf_blocked":
            items = [s for s in items if s.shop_status == "waf_blocked"]
        if q:
            low = q.lower()
            items = [
                s
                for s in items
                if low in s.nickname.lower() or low in s.description.lower() or low in s.shop_url.lower() or low in s.agent_key.lower()
            ]
        return {"items": items, "total": len(items), "page": 1, "page_size": 30, "total_pages": 1}

    def get_ldxp_shops_summary(self) -> dict[str, Any]:
        items = list(self.shops.values())
        return {
            "shops_total": len(items),
            "shops_in_square": sum(1 for s in items if s.in_square),
            "shops_non_square": sum(1 for s in items if not s.in_square),
            "shops_with_agent_key": sum(1 for s in items if s.agent_key),
            "shops_without_agent_key": sum(1 for s in items if not s.agent_key),
            "shops_synced": sum(1 for s in items if s.info_synced_at),
            "shops_active": sum(1 for s in items if s.shop_status == "active"),
            "shops_not_found": sum(1 for s in items if s.shop_status == "not_found"),
            "shops_waf_blocked": sum(1 for s in items if s.shop_status == "waf_blocked"),
            "shops_failed": sum(1 for s in items if s.last_info_error and s.shop_status not in ("not_found", "waf_blocked")),
            "shops_with_description": sum(1 for s in items if s.description),
            "shops_llm_extracted": sum(1 for s in items if s.llm_extracted_at),
            "shops_agent_key_from_llm": sum(1 for s in items if s.agent_key_source == "llm"),
            "last_shop_sync_at": "",
        }

    def save_source_status(self, record: Any) -> None:
        self.statuses.append(record)

    def list_source_statuses(self) -> list[Any]:
        return list(self.statuses)

    def query_offers(self, *, q: Optional[str] = None, **kwargs: Any) -> dict[str, Any]:
        items = [o for o in self.offers.values() if o.active and (not kwargs.get("source_id") or o.source_id == kwargs["source_id"])]
        if q:
            low = q.lower()
            items = [
                o
                for o in items
                if low in o.title.lower() or low in o.shop_name.lower() or low in o.detail_markdown.lower()
            ]
        return {"items": items, "total": len(items), "page": 1, "page_size": 30, "total_pages": 1}

    def query_ldxp_merchants(self, *, q: Optional[str] = None, **kwargs: Any) -> dict[str, Any]:
        items = list(self.merchants.values())
        if q:
            low = q.lower()
            items = [m for m in items if low in m.nickname.lower() or low in m.agent_key.lower() or low in m.intro.lower()]
        src = str(kwargs.get("source") or "").strip()
        if src:
            items = [m for m in items if m.source == src]
        return {"items": items, "total": len(items), "page": 1, "page_size": 30, "total_pages": 1}

    def query_ldxp_offers(self, *, q: Optional[str] = None, agent_key: Optional[str] = None, **kwargs: Any) -> dict[str, Any]:
        items = [o for (sid, _), o in self.offers.items() if sid == "ldxp" and o.active]
        if agent_key:
            items = [o for o in items if (o.specs or {}).get("agent_key") == agent_key]
        if q:
            low = q.lower()
            items = [
                o
                for o in items
                if low in o.title.lower() or low in o.shop_name.lower() or low in o.detail_markdown.lower()
            ]
        return {"items": items, "total": len(items), "page": 1, "page_size": 30, "total_pages": 1}

    def get_ldxp_square_summary(self) -> dict[str, Any]:
        offers = [o for (sid, _), o in self.offers.items() if sid == "ldxp" and o.active]
        return {
            "merchants_total": len(self.merchants),
            "merchants_in_square": sum(1 for m in self.merchants.values() if m.in_square),
            "merchants_discovered": sum(1 for m in self.merchants.values() if m.source == "discovered_shop"),
            "merchants_manual": sum(1 for m in self.merchants.values() if m.source == "manual_agent_key"),
            "merchants_with_goods": sum(1 for m in self.merchants.values() if m.goods_count > 0 or m.fetched_goods_count > 0),
            "merchants_synced": sum(1 for m in self.merchants.values() if m.goods_synced_at),
            "merchants_failed": sum(1 for m in self.merchants.values() if m.last_goods_error),
            "offers_total": len(offers),
            "offers_in_stock": sum(1 for o in offers if o.in_stock is True),
            "offers_connected": sum(1 for o in offers if (o.specs or {}).get("connected")),
            "offers_unconnected": sum(1 for o in offers if not (o.specs or {}).get("connected")),
            "by_goods_type": {"card": len(offers)},
            "last_merchant_sync_at": "2026-12-07T02:00:00+00:00",
            "last_goods_sync_at": "2026-12-07T02:05:00+00:00",
        }

    def get_offer_stats(self) -> dict[str, Any]:
        return {"total_active": len(self.offers), "by_source": [], "by_category": []}


def test_token_and_agent_key_normalization() -> None:
    raw_ls_json = '{"value":"eyJhbGciOiJIUzI1NiJ9.payload.sig","expiry":1800000000000}'
    assert normalize_ldxp_token(raw_ls_json) == "eyJhbGciOiJIUzI1NiJ9.payload.sig"
    assert normalize_ldxp_token(' "Merchant-Token: abc.def.ghi" ') == "abc.def.ghi"
    assert normalize_ldxp_token("Bearer tok_123") == "tok_123"
    assert normalize_ldxp_token("") == ""

    keys = parse_agent_keys(
        "mouli，qingwaAA\nhttps://wzyp.cn/merchant/my_parent/parent_goods?agent_key=r4ge4igf; mouli"
    )
    assert keys == ["mouli", "qingwaAA", "r4ge4igf"]


def test_parse_real_ldxp_contracts_and_fail_closed_pricing() -> None:
    now = "2026-12-07T02:30:00+00:00"
    raw_merchant = {
        "tags_list": [{"name": "AI源头"}, "直充"],
        "goods_count": 147,
        "title": "链动小铺自营店铺，正版官方直充",
        "is_top": 1,
        "refresh_time": 0,
        "create_time": 1752253234,
        "status": 1,
        "user": {
            "link": "https://wzyp.cn/shop/ldxp",
            "id": 1,
            "nickname": "链动小铺",
            "avatar": "https://www.ldxp.cn/upload/b4/logo.png",
            "agent_key": "ldxp",
        },
    }
    merchant = parse_merchant_item(raw_merchant, fetched_at=now)
    assert merchant is not None
    assert merchant.agent_key == "ldxp"
    assert merchant.is_top is True
    assert merchant.goods_count == 147
    assert merchant.tags == ["AI源头", "直充"]
    assert merchant.dock_page_url == "https://wzyp.cn/merchant/my_parent/parent_goods?agent_key=ldxp"

    # 无 agent_key 的异常数据严格丢弃
    assert parse_merchant_item({"user": {"nickname": "bad"}}, fetched_at=now) is None

    raw_goods = {
        "id": 1242461,
        "goods_type": "card",
        "category_id": 295330,
        "name": "【满周老号】KIRO free 普号",
        "price": 1.88,
        "description": "<p><strong>稳定独享</strong> 2FA登录</p>",
        "status": 1,
        "verify": 1,
        "agent_price1": 1.2,
        "agent_price2": 1.4,
        "agent_price3": 1.6,
        "agent_price_limit": 1.2,
        "category": {"name": "Kiro"},
        "user": {"nickname": "星棱AI严选", "contact_qq": "10001"},
        "child": None,
        "cost_price": 1.2,
        "stock_count": 380,
    }
    offer = parse_product_item(raw_goods, agent_key="r4ge4igf", merchant=merchant, fetched_at=now)
    assert offer is not None
    assert offer.source_id == "ldxp"
    assert offer.external_id == "1242461"
    assert offer.price == 1.2
    assert offer.original_price == 1.88
    assert offer.in_stock is True
    assert offer.stock_count == 380
    assert offer.origin_platform == "ldxp"
    assert offer.specs["connected"] is False
    assert offer.specs["profit_gap"] == 0.68
    assert offer.specs["margin_pct"] == 36.2
    assert "**稳定独享**" in offer.detail_markdown
    # 无直链 link/goods_key 时必须优先落回商家公开店铺首页，绝不误填成后台对接网址
    assert offer.url == "https://wzyp.cn/shop/ldxp"
    assert offer.specs["dock_page_url"] == "https://wzyp.cn/merchant/my_parent/parent_goods?agent_key=r4ge4igf"

    direct_offer = parse_product_item(dict(raw_goods, id=1242499, link="https://wzyp.cn/item/direct99"), agent_key="r4ge4igf", merchant=merchant, fetched_at=now)
    assert direct_offer is not None and direct_offer.url == "https://wzyp.cn/item/direct99"

    # status=0 (商家已下架) 即使库存>0 也必须 Fail-Closed 判为 in_stock=False
    # 同时验证 agent_price_limit（最低零售限价）在 cost_price 与 agent_price1 均缺失时绝不被误当成进货成本
    raw_off_shelf = dict(raw_goods, id=1242462, status=0, stock_count=50, cost_price=None, agent_price_limit=9.9, agent_price1=None, price=None)
    off_offer = parse_product_item(raw_off_shelf, agent_key="r4ge4igf", fetched_at=now)
    assert off_offer is not None
    assert off_offer.in_stock is False
    assert off_offer.price is None
    assert off_offer.original_price is None

    # 已对接 (child != None) 与 summarize_merchant_goods 聚合校验
    raw_connected = dict(raw_goods, id=1242463, child={"link": "https://wzyp.cn/item/abc", "price": 2.5})
    conn_offer = parse_product_item(raw_connected, agent_key="r4ge4igf", fetched_at=now)
    assert conn_offer is not None and conn_offer.specs["connected"] is True
    stats = summarize_merchant_goods([offer, off_offer, conn_offer], synced_at=now)
    assert stats["fetched_goods_count"] == 3
    assert stats["in_stock_goods_count"] == 2
    assert stats["connected_goods_count"] == 1
    assert stats["min_cost_price"] == 1.2
    assert stats["contact_qq"] == "10001"


def test_sync_pagination_resilience_incremental_and_stop_event() -> None:
    # 1. 先单独验证 GoodsPool/list 与 parentGoodsList 在 page_size=1 时多页翻页与上限截断语义
    def _paged_handler(url: str, body: dict[str, Any], hdrs: dict[str, str]) -> HttpResponse:
        cur = int(body.get("current") or 1)
        if url.endswith("/merchantApi/GoodsPool/list"):
            rows = [{"goods_count": 1, "title": f"店{cur}", "is_top": 0, "user": {"id": cur, "nickname": f"店{cur}", "agent_key": f"ak_{cur}"}}]
            return _json_http_resp(url, {"code": 1, "data": {"total": 3, "list": rows if cur <= 3 else []}})
        if url.endswith("/merchantApi/MyParent/parentGoodsList"):
            rows = [{"id": 500 + cur, "goods_type": "card", "name": f"卡{cur}", "price": 10, "cost_price": 7, "stock_count": 3, "status": 1}]
            return _json_http_resp(url, {"code": 1, "data": {"total": 2, "list": rows if cur <= 2 else []}})
        raise AssertionError(f"Unexpected call: {url}")

    paged_cli = LdxpSquareClient(token="valid_tok", http_client=_StubHttpClient(_paged_handler), request_interval_seconds=0.15)
    merchants_2p, full_2p = paged_cli.fetch_all_merchants(page_size=1, max_pages=2)
    assert len(merchants_2p) == 2 and full_2p is False  # 被 max_pages=2 截断时 is_complete=False
    merchants_3p, full_3p = paged_cli.fetch_all_merchants(page_size=1, max_pages=0)
    assert len(merchants_3p) == 3 and full_3p is True
    goods_2p = paged_cli.fetch_merchant_goods("ak_1", page_size=1)
    assert len(goods_2p) == 2 and {o.external_id for o in goods_2p} == {"501", "502"}

    # 2. 完整验证 sync_ldxp_square 增量断点续拉、单店容错隔离与人工补充对接码
    def _handler(url: str, body: dict[str, Any], hdrs: dict[str, str]) -> HttpResponse:
        assert hdrs.get("Merchant-Token") == "valid_tok"
        if url.endswith("/merchantApi/GoodsPool/list"):
            return _json_http_resp(url, {
                "code": 1,
                "data": {
                    "total": 3,
                    "list": [
                        {"goods_count": 2, "title": "A店", "is_top": 1, "user": {"id": 1, "nickname": "A店", "agent_key": "ak_a", "link": "https://wzyp.cn/shop/a"}},
                        {"goods_count": 1, "title": "B店", "is_top": 0, "user": {"id": 2, "nickname": "B店", "agent_key": "ak_b", "link": "https://wzyp.cn/shop/b"}},
                        {"goods_count": 0, "title": "空店", "is_top": 0, "user": {"id": 3, "nickname": "空店", "agent_key": "ak_empty"}},
                    ],
                },
            })

        if url.endswith("/merchantApi/MyParent/parentGoodsList"):
            ak = body.get("agent_key")
            if ak == "ak_a":
                return _json_http_resp(url, {
                    "code": 1,
                    "data": {
                        "total": 2,
                        "list": [
                            {"id": 101, "goods_type": "card", "name": "商品A1", "price": 10, "cost_price": 7, "stock_count": 5, "status": 1},
                            {"id": 102, "goods_type": "equity", "name": "商品A2", "price": 20, "cost_price": 15, "stock_count": 3, "status": 1},
                        ],
                    },
                })
            if ak == "ak_b":
                # 模拟单个供货商权限异常 code=0，不能阻断其他健康商家与整体任务
                return _json_http_resp(url, {"code": 0, "msg": "该商家已关闭公开对接"})
            if ak == "private_k":
                return _json_http_resp(url, {
                    "code": 1,
                    "data": {
                        "total": 1,
                        "list": [{"id": 201, "goods_type": "card", "name": "私密源头卡", "price": 50, "cost_price": 45, "stock_count": 99, "status": 1}],
                    },
                })
        raise AssertionError(f"Unexpected call: {url} {body}")

    store = _FakeLdxpSupplyStore()
    stub = _StubHttpClient(_handler)
    res1 = sync_ldxp_square(
        store,
        {"token": "valid_tok", "extra_agent_keys": "private_k", "request_interval_seconds": 0.15},
        http_client=stub,
    )
    assert res1["ok"] is True
    assert res1["status"] == FetchStatus.PARTIAL.value  # ak_b 单店失败但 ak_a / private_k 成功
    assert res1["merchants_square_total"] == 3
    assert res1["merchants_empty_skipped"] == 1
    assert res1["merchants_processed"] == 2
    assert res1["merchants_failed"] == 1
    assert res1["offers_upserted"] == 3
    assert store.merchants["ak_empty"].goods_synced_at == ""  # 跳过了 0 商品店
    assert "关闭" in store.merchants["ak_b"].last_goods_error
    assert store.merchants["ak_a"].fetched_goods_count == 2
    assert store.stale_cutoff == ""  # 有商家失败时不触发清理旧品

    # 再次全量 pull：ak_b 恢复且全部商家零失败完成 -> 触发 deactivate_stale_offers 并更新所有商家数据
    stub2 = _StubHttpClient(lambda u, b, h: (
        _json_http_resp(u, {
            "code": 1,
            "data": {
                "total": 3,
                "list": [
                    {"goods_count": 2, "title": "A店", "is_top": 1, "user": {"id": 1, "nickname": "A店", "agent_key": "ak_a", "link": "https://wzyp.cn/shop/a"}},
                    {"goods_count": 1, "title": "B店", "is_top": 0, "user": {"id": 2, "nickname": "B店", "agent_key": "ak_b", "link": "https://wzyp.cn/shop/b"}},
                    {"goods_count": 0, "title": "空店", "is_top": 0, "user": {"id": 3, "nickname": "空店", "agent_key": "ak_empty"}},
                ],
            },
        })
        if u.endswith("GoodsPool/list")
        else (
            _json_http_resp(u, {"code": 1, "data": {"total": 2, "list": [
                {"id": 101, "goods_type": "card", "name": "商品A1", "price": 12, "cost_price": 8, "stock_count": 5, "status": 1},
                {"id": 102, "goods_type": "equity", "name": "商品A2", "price": 20, "cost_price": 15, "stock_count": 3, "status": 1},
            ]}})
            if b.get("agent_key") == "ak_a"
            else (
                _json_http_resp(u, {"code": 1, "data": {"total": 1, "list": [{"id": 201, "goods_type": "card", "name": "私密源头卡", "price": 50, "cost_price": 45, "stock_count": 99, "status": 1}]}})
                if b.get("agent_key") == "private_k"
                else _json_http_resp(u, {"code": 1, "data": {"total": 1, "list": [{"id": 301, "goods_type": "card", "name": "B恢复", "price": 9, "cost_price": 6, "stock_count": 2, "status": 1}]}})
            )
        )
    ))
    res2 = sync_ldxp_square(
        store,
        {"token": "valid_tok", "extra_agent_keys": "private_k", "request_interval_seconds": 0.15, "skip_recent_minutes": 0},
        http_client=stub2,
    )
    assert res2["ok"] is True and res2["status"] == FetchStatus.OK.value
    assert res2["merchants_processed"] == 3 and res2["merchants_failed"] == 0
    assert store.merchants["ak_b"].last_goods_error == ""
    assert store.offers[("ldxp", "101")].price == 8.0
    assert store.count_active_offers("ldxp") == 4
    assert store.stale_cutoff != ""

    # 3. 30分钟增量冷却验证：紧接再跑一次默认 pull，3 家刚同步商家全部跳过且绝不误下线商品
    store.stale_cutoff = ""
    stub3 = _StubHttpClient(lambda u, b, h: (
        _json_http_resp(u, {
            "code": 1,
            "data": {
                "total": 3,
                "list": [
                    {"goods_count": 2, "title": "A店", "is_top": 1, "user": {"id": 1, "nickname": "A店", "agent_key": "ak_a", "link": "https://wzyp.cn/shop/a"}},
                    {"goods_count": 1, "title": "B店", "is_top": 0, "user": {"id": 2, "nickname": "B店", "agent_key": "ak_b", "link": "https://wzyp.cn/shop/b"}},
                    {"goods_count": 0, "title": "空店", "is_top": 0, "user": {"id": 3, "nickname": "空店", "agent_key": "ak_empty"}},
                ],
            },
        })
        if u.endswith("GoodsPool/list")
        else (_ for _ in ()).throw(AssertionError(f"30分钟冷却内不应请求 {b}"))
    ))
    res3 = sync_ldxp_square(
        store,
        {"token": "valid_tok", "extra_agent_keys": "private_k", "request_interval_seconds": 0.15},
        http_client=stub3,
    )
    assert res3["ok"] is True and res3["status"] == FetchStatus.OK.value
    assert res3["merchants_recent_skipped"] == 3 and res3["merchants_processed"] == 0
    assert store.count_active_offers("ldxp") == 4
    assert store.stale_cutoff == ""

    # 将 ak_a 的同步时间改到 60 分钟前，且上游删掉商品 102：仅重拉 ak_a，只下线 102，ak_b/private_k 绝不受影响
    from datetime import datetime, timedelta, timezone as _tz
    old_ts = (datetime.now(_tz.utc) - timedelta(minutes=60)).isoformat()
    store.update_ldxp_merchant_goods_stats("ak_a", goods_synced_at=old_ts)
    stub4 = _StubHttpClient(lambda u, b, h: (
        _json_http_resp(u, {
            "code": 1,
            "data": {
                "total": 3,
                "list": [
                    {"goods_count": 1, "title": "A店", "is_top": 1, "user": {"id": 1, "nickname": "A店", "agent_key": "ak_a", "link": "https://wzyp.cn/shop/a"}},
                    {"goods_count": 1, "title": "B店", "is_top": 0, "user": {"id": 2, "nickname": "B店", "agent_key": "ak_b", "link": "https://wzyp.cn/shop/b"}},
                    {"goods_count": 0, "title": "空店", "is_top": 0, "user": {"id": 3, "nickname": "空店", "agent_key": "ak_empty"}},
                ],
            },
        })
        if u.endswith("GoodsPool/list")
        else (
            _json_http_resp(u, {"code": 1, "data": {"total": 1, "list": [
                {"id": 101, "goods_type": "card", "name": "商品A1", "price": 12, "cost_price": 8, "stock_count": 5, "status": 1},
            ]}})
            if b.get("agent_key") == "ak_a"
            else (_ for _ in ()).throw(AssertionError(f"未过期商家不应重拉: {b}"))
        )
    ))
    res4 = sync_ldxp_square(
        store,
        {"token": "valid_tok", "extra_agent_keys": "private_k", "request_interval_seconds": 0.15},
        http_client=stub4,
    )
    assert res4["ok"] is True
    assert res4["merchants_processed"] == 1 and res4["merchants_recent_skipped"] == 2
    assert store.offers[("ldxp", "102")].active is False
    assert store.offers[("ldxp", "101")].active is True
    assert store.offers[("ldxp", "201")].active is True
    assert store.offers[("ldxp", "301")].active is True

    # 4. 验证 stop_event 可随时安全停止并保留已拉入库存量
    stop_ev = threading.Event()
    stop_ev.set()
    res_stop = sync_ldxp_square(
        store,
        {"token": "valid_tok", "request_interval_seconds": 0.15},
        stop_event=stop_ev,
        http_client=_StubHttpClient(_handler),
    )
    assert res_stop["stopped"] is True and store.count_active_offers("ldxp") == 3


def test_fail_closed_auth_and_challenge_abort() -> None:
    store = _FakeLdxpSupplyStore()

    # 1. 无凭证 Fail-Closed（关闭自动无头以保持纯离线可测）
    res_no_auth = sync_ldxp_square(store, {"token": "", "cookie": ""}, dry_run=True, auto_headless_auth=False)
    assert res_no_auth["ok"] is False and res_no_auth["status"] == FetchStatus.AUTH_REQUIRED.value

    # 2. HTTP 401 立刻中止
    cli_401 = _StubHttpClient(lambda u, b, h: _json_http_resp(u, {"code": 401, "msg": "请重新登录"}, status_code=401))
    res_401 = sync_ldxp_square(
        store,
        {"token": "expired"},
        dry_run=True,
        http_client=cli_401,
        auto_headless_auth=False,
    )
    assert res_401["ok"] is False and res_401["status"] == FetchStatus.AUTH_REQUIRED.value

    # 3. WAF 403 立刻中止并报 CHALLENGE_BLOCKED
    cli_waf = _StubHttpClient(
        lambda u, b, h: HttpResponse(
            url=u,
            final_url=u,
            status_code=403,
            text="<html>Alibaba Cloud WAF</html>",
            challenge=ChallengeInfo(True, "aliyun_waf", "HTTP 403 WAF"),
        )
    )
    res_waf = sync_ldxp_square(store, {"token": "ok"}, dry_run=True, http_client=cli_waf)
    assert res_waf["ok"] is False and res_waf["status"] == FetchStatus.CHALLENGE_BLOCKED.value

    # 4. Registry 适配器未配凭证返回 AUTH_REQUIRED 且保持 default_enabled=False
    reg = build_default_registry()
    adapter = reg.get("ldxp")
    assert isinstance(adapter, LdxpSourceSquareAdapter)
    assert adapter.meta.default_enabled is False
    unauth_res = adapter.fetch(cli_401, {"token": ""})
    assert unauth_res.status == FetchStatus.AUTH_REQUIRED


def test_curl_transport_selection_and_run_ldxp_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import run_ldxp

    # 1. 根目录 run_ldxp.py 仅保留 5 个清晰配置变量
    for attr in ("MODE", "SKIP_RECENT_MINUTES", "PROFILE_DIR", "REQUEST_INTERVAL_SECONDS", "EXTRA_AGENT_KEYS"):
        assert hasattr(run_ldxp, attr)

    # 2. LdxpSquareClient 在未传自定义测试桩时自动切换到 _LdxpCurlTransport；传入自定义测试桩则保持不变
    std_cli = SupplyHttpClient(timeout=5.0)
    try:
        prod_sq = LdxpSquareClient(token="t", http_client=std_cli)
        try:
            assert isinstance(prod_sq._client, _LdxpCurlTransport)
        finally:
            prod_sq.close()
    finally:
        std_cli.close()

    stub = _StubHttpClient(lambda u, b, h: _json_http_resp(u, {"code": 1, "data": {}}))
    stub_sq = LdxpSquareClient(token="t", http_client=stub)
    assert stub_sq._client is stub

    # 3. 隔离空配置与空目录，验证 run_ldxp_task(mode="pull") 严格 Fail-Closed 返回 1，dry_run mode="shops" 返回 0，非法 mode 返回 2
    cfg_file = tmp_path / "empty_cfg.json"
    monkeypatch.setenv("VIRTUAL_SHOP_CONFIG_FILE", str(cfg_file))
    invalidate_config_cache()
    try:
        rc = run_ldxp_task(
            mode="pull",
            profile_dir=str(tmp_path / "missing_profile"),
            auto_headless_auth=False,
            dry_run=True,
        )
        assert rc == 1
        assert run_ldxp_task(mode="shops", dry_run=True) == 2
        assert run_ldxp_task(mode="bad_mode") == 2
    finally:
        invalidate_config_cache()


def test_persistent_profile_and_auto_headless_auth_sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 隔离本地真实 config.local.json，避免受本机 extra_agent_keys 或已存凭证干扰
    monkeypatch.setenv("VIRTUAL_SHOP_CONFIG_FILE", str(tmp_path / "isolated_cfg.json"))
    invalidate_config_cache()
    try:
        # 1. 目录解析与非空检测 + Cookie 域过滤
        pdir = tmp_path / "ldxp_merchant"
        assert has_ldxp_profile(pdir) is False
        pdir.mkdir(parents=True)
        assert has_ldxp_profile(pdir) is False
        (pdir / "Local State").write_text("{}", encoding="utf-8")
        assert has_ldxp_profile(pdir) is True

        monkeypatch.setenv("VIRTUAL_SHOP_LDXP_PROFILE_DIR", str(pdir))
        assert resolve_ldxp_profile_dir() == pdir.resolve()

        missing_res = extract_ldxp_credentials_headless(tmp_path / "missing_dir")
        assert missing_res["ok"] is False and missing_res["status"] == "profile_missing"

        cookie_hdr = _format_ldxp_cookies([
            {"domain": ".wzyp.cn", "name": "PHPSESSID", "value": "abc"},
            {"domain": "www.ldxp.cn", "name": "tag", "value": "1"},
            {"domain": "evil.example", "name": "leak", "value": "no"},
        ])
        assert cookie_hdr == "PHPSESSID=abc; tag=1"

        # 2. 无初始 Token 时通过 headless_extractor 自动无头取票并完成入库
        extractor_calls: list[str] = []

        def _mock_extractor(profile: Path, **kw: Any) -> dict[str, Any]:
            extractor_calls.append(str(profile))
            return {"ok": True, "status": "ok", "token": "fresh_tok", "cookie": "PHPSESSID=abc"}

        def _ok_after_auth(url: str, body: dict[str, Any], hdrs: dict[str, str]) -> HttpResponse:
            assert hdrs.get("Merchant-Token") == "fresh_tok"
            if url.endswith("GoodsPool/list"):
                return _json_http_resp(url, {
                    "code": 1,
                    "data": {"total": 1, "list": [{"goods_count": 1, "title": "新店", "user": {"id": 9, "nickname": "新店", "agent_key": "ak_new"}}]},
                })
            return _json_http_resp(url, {
                "code": 1,
                "data": {"total": 1, "list": [{"id": 901, "goods_type": "card", "name": "AI Pro", "price": 30, "cost_price": 20, "stock_count": 10, "status": 1}]},
            })

        store = _FakeLdxpSupplyStore()
        res_boot = sync_ldxp_square(
            store,
            {"token": "", "cookie": "", "request_interval_seconds": 0.15},
            dry_run=True,
            http_client=_StubHttpClient(_ok_after_auth),
            profile_dir=pdir,
            headless_extractor=_mock_extractor,
        )
        assert res_boot["ok"] is True and res_boot["offers_upserted"] == 1
        assert len(extractor_calls) == 1

        # 3. 已有过期 Token 命中 401 后，自动无头续签一次并重试成功（绝不无限循环）
        refresh_calls: list[int] = []

        def _refresh_extractor(profile: Path, **kw: Any) -> dict[str, Any]:
            refresh_calls.append(1)
            return {"ok": True, "status": "ok", "token": "renewed_tok", "cookie": ""}

        def _expire_then_ok(url: str, body: dict[str, Any], hdrs: dict[str, str]) -> HttpResponse:
            if hdrs.get("Merchant-Token") == "stale_tok":
                return _json_http_resp(url, {"code": 401, "msg": "登录已过期"}, status_code=401)
            if url.endswith("GoodsPool/list"):
                return _json_http_resp(url, {"code": 1, "data": {"total": 1, "list": []}})
            return _json_http_resp(url, {"code": 1, "data": {"total": 0, "list": []}})

        res_retry = sync_ldxp_square(
            store,
            {"token": "stale_tok", "request_interval_seconds": 0.15},
            dry_run=True,
            http_client=_StubHttpClient(_expire_then_ok),
            profile_dir=pdir,
            headless_extractor=_refresh_extractor,
        )
        assert res_retry["ok"] is True and len(refresh_calls) == 1
    finally:
        invalidate_config_cache()


def test_workbench_ldxp_square_routes_security_and_csv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_file = tmp_path / "test_config.local.json"
    monkeypatch.setenv("VIRTUAL_SHOP_CONFIG_FILE", str(cfg_file))
    invalidate_config_cache()

    try:
        store = _FakeLdxpSupplyStore()
        now = "2026-12-07T02:30:00+00:00"
        m = LdxpMerchant(
            agent_key="r4ge4igf",
            nickname="星棱AI严选",
            intro="=CMD('calc') 危险简介公式测试",
            shop_url="https://wzyp.cn/shop/8L086BI5",
            dock_page_url="https://wzyp.cn/merchant/my_parent/parent_goods?agent_key=r4ge4igf",
            goods_count=1,
            fetched_goods_count=1,
            in_stock_goods_count=1,
            min_cost_price=1.2,
            goods_synced_at=now,
        )
        store.upsert_ldxp_merchants([m])
        offer = parse_product_item(
            {
                "id": 1242461,
                "goods_type": "card",
                "name": "+FORMULA KIRO free",
                "description": "<p>独家隐藏详情关键词：Kiro家宽售后30天</p>",
                "price": 1.88,
                "cost_price": 1.2,
                "stock_count": 380,
                "status": 1,
                "category": {"name": "Kiro"},
            },
            agent_key="r4ge4igf",
            merchant=m,
            fetched_at=now,
        )
        assert offer is not None
        store.upsert_offers("ldxp", [offer])

        def _fake_http_factory() -> _StubHttpClient:
            def _dispatch(u: str, b: dict[str, Any], h: dict[str, str]) -> HttpResponse:
                if u.endswith("GoodsPool/list"):
                    return _json_http_resp(
                        u,
                        {
                            "code": 1,
                            "data": {
                                "total": 1334,
                                "list": [
                                    {"goods_count": 147, "title": "链动自营", "is_top": 1, "user": {"id": 1, "nickname": "链动小铺", "agent_key": "ldxp", "link": "https://wzyp.cn/shop/ldxp"}},
                                ],
                            },
                        },
                    )
                if u.endswith("/shopApi/Shop/info"):
                    return _json_http_resp(
                        u,
                        {
                            "code": 1,
                            "data": {"token": b.get("token"), "nickname": "星棱官方", "description": "公告正文测试"},
                        },
                    )
                return _json_http_resp(u, {"code": 1, "data": {"total": 0, "list": []}})

            return _StubHttpClient(_dispatch)

        app = create_workbench_app(
            supply_store=store,
            http_client_factory=_fake_http_factory,
            settings_module=types.SimpleNamespace(SITE_TITLE="DemoShop", PUBLISH_MODE="monetized_only", ENABLED_SOURCES=[]),
        )
        client = TestClient(app)

        # 1. 保存配置：校验 JSON auth-token 提取 + 响应脱敏（绝不泄漏原 Token）
        secret_tok = "SECRET_JWT_TOKEN_9999"
        r_cfg = client.post(
            "/api/ldxp-square/config",
            json={
                "token": json.dumps({"value": secret_tok, "expiry": 1999999999}),
                "extra_agent_keys": "mouli, qingwaAA",
                "skip_recent_minutes": 45,
            },
        )
        assert r_cfg.status_code == 200
        cfg_json = r_cfg.json()
        assert cfg_json["ok"] is True and cfg_json["configured"] is True
        assert cfg_json["masked_token"] == "****9999"
        assert cfg_json["skip_recent_minutes"] == 45.0
        assert secret_tok not in r_cfg.text
        assert cfg_json["extra_agent_keys"] == "mouli, qingwaAA"

        # 清空 extra_agent_keys 时不应误删已存 token
        r_clr_extra = client.post("/api/ldxp-square/config", json={"extra_agent_keys": ""})
        assert r_clr_extra.status_code == 200
        assert r_clr_extra.json()["configured"] is True
        assert r_clr_extra.json()["extra_agent_keys"] == ""

        # 2. 页面渲染：商家视图 & 商品视图（含详情搜索与详情折叠）& 店铺视图 & 上游报价适配 & 原地展开 API
        r_m = client.get("/ldxp-square?view=merchants")
        assert r_m.status_code == 200 and "星棱AI严选" in r_m.text and secret_tok not in r_m.text
        assert "1. 打开浏览器登录" in r_m.text and "2. 全量拉取入库" in r_m.text and "3. 补全店铺档案" not in r_m.text
        assert '<option value="min_cost_asc" selected>' in r_m.text
        assert "form.filters select, form.filters input[type=\"checkbox\"]" in r_m.text
        r_m_miss = client.get("/ldxp-square?view=merchants&q=Kiro家宽售后30天")
        assert r_m_miss.status_code == 200
        assert "按商品选品决策" in r_m_miss.text and "/ldxp-square?view=goods&q=" in r_m_miss.text
        assert "填入 <code>Merchant-Token</code>" not in r_m_miss.text
        r_g = client.get("/ldxp-square?view=goods&category=ai_subscription&q=Kiro家宽售后30天")
        assert r_g.status_code == 200 and "全部标准分类" in r_g.text and "查看商品详情" in r_g.text and "Kiro家宽售后30天" in r_g.text
        assert '<option value="cost_asc" selected>' in r_g.text
        assert "原店铺 ↗" in r_g.text and "https://wzyp.cn/shop/8L086BI5" in r_g.text
        r_home = client.get("/?q=Kiro家宽售后30天")
        assert r_home.status_code == 200 and "链动货源广场专页" in r_home.text and "r4ge4igf" in r_home.text and "Kiro家宽售后30天" in r_home.text
        r_mg = client.get("/api/ldxp-square/merchant-goods?agent_key=r4ge4igf")
        assert r_mg.status_code == 200 and r_mg.json()["total"] == 1 and "Kiro家宽售后30天" in r_mg.json()["items"][0]["detail_markdown"]
        assert r_mg.json()["items"][0]["merchant_shop_url"] == "https://wzyp.cn/shop/8L086BI5"

        # 已移除冗余 /api/ldxp-square/sync-shops 路由；先跑统一两阶段同步，再检查店铺视图（含自定义按钮）与导出
        assert client.post("/api/ldxp-square/sync-shops", json={}).status_code == 404
        store.update_ldxp_shop_info(
            "ldxp",
            nickname="星棱官方",
            description="公告正文测试",
            link_buttons=[{"name": "代理对接码：btn777", "link": "https://wzyp.cn/shop/ldxp"}],
            shop_status="active",
            info_synced_at=now,
        )
        r_sh = client.get("/ldxp-square?view=shops")
        assert r_sh.status_code == 200 and "全网店铺档案" in r_sh.text and "公告正文测试" in r_sh.text and "代理对接码：btn777" in r_sh.text
        r_csv_sh = client.get("/api/ldxp-square/export.csv?view=shops")
        assert r_csv_sh.status_code == 200 and "公告正文测试" in r_csv_sh.content.decode("utf-8-sig")

        # 3. 浏览器会话状态查询（绝不泄漏原 Token）
        monkeypatch.setenv("VIRTUAL_SHOP_LDXP_PROFILE_DIR", str(tmp_path / "empty_ldxp_profile"))
        r_lst = client.get("/api/ldxp-square/login-status")
        assert r_lst.status_code == 200 and r_lst.json()["profile_exists"] is False and secret_tok not in r_lst.text

        # 4. CSV 导出含 UTF-8 BOM 且公式前导符已被中和
        r_csv = client.get("/api/ldxp-square/export.csv?view=goods")
        assert r_csv.status_code == 200
        assert r_csv.content.startswith(b"\xef\xbb\xbf")
        assert "'+FORMULA KIRO free" in r_csv.content.decode("utf-8-sig")

        r_csv_m = client.get("/api/ldxp-square/export.csv?view=merchants")
        assert "'=CMD('calc')" in r_csv_m.content.decode("utf-8-sig")

        # 5. 启动后台同步与状态轮询（限定单页单店快速结束）
        r_sync = client.post("/api/ldxp-square/sync", json={"max_merchant_pages": 1, "max_merchants": 1})
        assert r_sync.status_code == 200 and r_sync.json()["started"] is True
        st: dict[str, Any] = {}
        for _ in range(40):
            st = client.get("/api/ldxp-square/status").json()
            if not st.get("running"):
                break
            time.sleep(0.05)
        assert st.get("running") is False and st.get("status") in ("ok", "partial")
        assert client.post("/api/ldxp-square/stop").json()["ok"] is True

        # 6. 清除凭证
        r_clr = client.post("/api/ldxp-square/config", json={"clear": True})
        assert r_clr.status_code == 200 and r_clr.json()["configured"] is False
    finally:
        invalidate_config_cache()


def test_mongo_ldxp_roundtrip_when_available() -> None:
    invalidate_config_cache()
    base_cfg = resolve_supply_mongo_config()
    tmp_cfg = SupplyMongoConfig(uri=base_cfg.uri, db="virtual_shop_test_ldxp_tmp")
    store = SupplyStore(tmp_cfg)
    try:
        try:
            store.ping()
            store.clear_all_supply_data()
            store.ensure_indexes()
        except SupplyStoreError:
            pytest.skip("本地 MongoDB 未运行或当前测试库无写权限，跳过临时库 CRUD 实测")

        now = "2026-12-07T02:40:00+00:00"
        m = LdxpMerchant(agent_key="k1", merchant_id=1, nickname="商家一号", goods_count=2, square_fetched_at=now)
        store.upsert_ldxp_merchants([m])
        store.update_ldxp_merchant_goods_stats("k1", goods_synced_at=now, fetched_goods_count=1, min_cost_price=5.0)
        # 再次刷名录绝不能覆盖已同步时间
        store.upsert_ldxp_merchants([LdxpMerchant(agent_key="k1", merchant_id=1, nickname="商家一号改名", goods_count=3, square_fetched_at="2026-12-07T03:00:00+00:00")])

        q_m = store.query_ldxp_merchants(q="商家一号改名")
        assert q_m["total"] == 1
        assert q_m["items"][0].goods_synced_at == now
        assert q_m["items"][0].goods_count == 3

        offer = parse_product_item(
            {
                "id": 999,
                "goods_type": "card",
                "name": "测试卡密",
                "description": "<p>独家内测码详情：支持海外家宽独立环境</p>",
                "price": 10.0,
                "cost_price": 5.0,
                "stock_count": 8,
                "status": 1,
            },
            agent_key="k1",
            merchant=q_m["items"][0],
            fetched_at=now,
        )
        offer2 = parse_product_item(
            {"id": 1000, "goods_type": "card", "name": "二号商家卡密", "price": 12.0, "cost_price": 7.0, "stock_count": 3, "status": 1},
            agent_key="k2",
            fetched_at=now,
        )
        assert offer is not None and offer2 is not None
        store.upsert_offers("ldxp", [offer, offer2])
        q_o = store.query_ldxp_offers(agent_key="k1", max_cost=6.0, min_margin_pct=40.0)
        assert q_o["total"] == 1
        # 验证详情搜索（仅出现在 detail_markdown 的词必须被两条查询同时命中）
        assert store.query_ldxp_offers(q="独家内测码详情")["total"] == 1
        assert store.query_offers(q="独家内测码详情")["total"] == 1
        # 验证按单商家下线：k1 移除 999，绝不能误下线 k2 的 1000
        assert store.deactivate_stale_ldxp_merchant_offers("k1", []) == 1
        assert store.count_active_offers("ldxp") == 1
        assert store.query_ldxp_offers(agent_key="k2")["total"] == 1
        summary = store.get_ldxp_square_summary()
        assert summary["merchants_total"] == 1 and summary["offers_total"] == 1
    finally:
        try:
            store._client.drop_database("virtual_shop_test_ldxp_tmp")
        except Exception:
            pass
        store.close()


def test_sync_ldxp_square_unified_two_phase_pipeline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VIRTUAL_SHOP_CONFIG_FILE", str(tmp_path / "isolated_cfg.json"))
    invalidate_config_cache()
    try:
        from supply.schema import SupplyOffer

        store = _FakeLdxpSupplyStore()
        # 预置全网宽表发现的非广场店铺（无对接码，待阶段 1B+1C 自动挖出）
        store.offers[("openprice", "op_1")] = SupplyOffer(
            source_id="openprice",
            external_id="op_1",
            title="外部采集链动商品",
            url="https://wzyp.cn/shop/non_sq_s1",
            shop_name="隐形货源宽表名",
            origin_platform="ldxp",
            fetched_at="2026-12-07T04:00:00+00:00",
        )

        shop_api_calls: list[str] = []
        llm_calls: list[int] = []
        goods_calls: list[str] = []

        def _dispatch(url: str, body: dict[str, Any], hdrs: dict[str, str]) -> HttpResponse:
            if url.endswith("GoodsPool/list"):
                return _json_http_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "total": 1,
                            "list": [
                                {
                                    "goods_count": 1,
                                    "title": "广场店A",
                                    "user": {"id": 10, "nickname": "广场店A", "agent_key": "sq_k1", "link": "https://wzyp.cn/shop/sq_s1"},
                                }
                            ],
                        },
                    },
                )
            if url.endswith("/shopApi/Shop/info"):
                tok = str(body.get("token") or "")
                shop_api_calls.append(tok)
                assert tok == "non_sq_s1"  # 已有广场对接码的 sq_s1 必须跳过，省流
                return _json_http_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "token": "non_sq_s1",
                            "nickname": "隐形货源官方",
                            "description": "代理对接码：hid_key_9 长期稳定",
                            "sell_count": 66,
                        },
                    },
                )
            if url.endswith("parentGoodsList"):
                ak = str(body.get("agent_key") or "")
                goods_calls.append(ak)
                return _json_http_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "total": 1,
                            "list": [
                                {"id": 700 + len(goods_calls), "goods_type": "card", "name": f"{ak}_goods", "price": 10, "cost_price": 6, "stock_count": 5, "status": 1}
                            ],
                        },
                    },
                )
            raise AssertionError(f"Unexpected url: {url}")

        def _fake_llm(prompt: str, **kwargs: Any) -> tuple[dict[str, Any], dict[str, Any]]:
            assert "Input items:\n" in prompt
            rows = json.loads(prompt.split("Input items:\n", 1)[1].strip())
            llm_calls.append(len(rows))
            assert [r["official_name"] for r in rows] == ["隐形货源官方"]
            return {"items": [{"id": rows[0]["id"], "agent_key": "hid_key_9"}]}, {"ok": True, "model_used": "low"}

        stub = _StubHttpClient(_dispatch)
        res1 = sync_ldxp_square(
            store,
            {"token": "tok_ok", "request_interval_seconds": 0.15},
            http_client=stub,
            shop_http_client=stub,
            shop_interval_seconds=0.15,
            llm_caller=_fake_llm,
            skip_recent_minutes=30,
        )
        assert res1["ok"] is True
        assert shop_api_calls == ["non_sq_s1"]
        assert llm_calls == [1]
        assert set(goods_calls) == {"sq_k1", "hid_key_9"}
        assert res1["llm_merchants_added"] == 1 and res1["llm_keys_found"] == 1
        assert store.merchants["hid_key_9"].source == "discovered_shop"
        assert store.count_active_offers("ldxp") == 2

        # 立即跑第二轮（30 分钟内）：店铺已同步跳过、LLM Hash 命中 0 次调用、商家全部被 30 分钟冷却跳过
        goods_calls.clear()
        shop_api_calls.clear()
        res2 = sync_ldxp_square(
            store,
            {"token": "tok_ok", "request_interval_seconds": 0.15},
            http_client=stub,
            shop_http_client=stub,
            shop_interval_seconds=0.15,
            llm_caller=_fake_llm,
            skip_recent_minutes=30,
        )
        assert res2["ok"] is True
        assert shop_api_calls == []
        assert llm_calls == [1]  # 无新增 LLM 调用
        assert goods_calls == []
        assert res2["merchants_recent_skipped"] == 2
    finally:
        invalidate_config_cache()
