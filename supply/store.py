# -*- coding: utf-8 -*-
"""Layer 1 MongoDB 仓储：管理 supply_offers / supply_sources / supply_runs（绝不触碰 gateway products）。"""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Optional, Sequence
from urllib.parse import urlsplit, urlunsplit

from pymongo import MongoClient, ReplaceOne, UpdateMany, UpdateOne
from pymongo.errors import PyMongoError

from core.config_loader import get_config
from core.search_utils import apply_mongo_search_filter
from supply.canonicalizer import (
    CANON_FIELD_KEYS,
    apply_canonical_fields,
    build_group_l2_key,
    compute_canon_key,
)
from supply.origin import FAKA_DOCK_ORIGIN_PLATFORMS
from supply.schema import DockMerchant, DockShop, LdxpMerchant, LdxpShop, RunSummary, SourceStatusRecord, SupplyOffer

DEFAULT_MONGO_URI = "mongodb://127.0.0.1:27017"
DEFAULT_MONGO_DB = "virtual_shop"
SUPPLY_OFFERS_COLLECTION = "supply_offers"
SUPPLY_SOURCES_COLLECTION = "supply_sources"
SUPPLY_RUNS_COLLECTION = "supply_runs"
SUPPLY_EVENTS_COLLECTION = "supply_events"
SUPPLY_CANONICAL_CACHE_COLLECTION = "supply_canonical_cache"
SUPPLY_CLASSIFY_RUNS_COLLECTION = "supply_classify_runs"
SUPPLY_DOCK_MERCHANTS_COLLECTION = "supply_dock_merchants"
SUPPLY_DOCK_SHOPS_COLLECTION = "supply_dock_shops"
LEGACY_LDXP_MERCHANTS_COLLECTION = "supply_ldxp_merchants"
LEGACY_LDXP_SHOPS_COLLECTION = "supply_ldxp_shops"
SUPPLY_LDXP_MERCHANTS_COLLECTION = SUPPLY_DOCK_MERCHANTS_COLLECTION
SUPPLY_LDXP_SHOPS_COLLECTION = SUPPLY_DOCK_SHOPS_COLLECTION

# 报价池与同品分组检索字段白名单：报价池与链动专页均包含 detail_markdown（已在本地 4 万条规模实测检索耗时约 43~268ms，满足按商品详情检索需求）
OFFER_SEARCH_FIELDS: tuple[str, ...] = (
    "title",
    "summary",
    "detail_markdown",
    "raw_category",
    "external_id",
    "shop_name",
    "origin_domain",
    "group_label",
    "group_l1",
    "group_l2",
    "source_id",
    "warranty",
)
GROUP_SEARCH_FIELDS: tuple[str, ...] = (
    "group_label",
    "title",
    "group_l1",
    "group_l2",
    "summary",
    "raw_category",
    "shop_name",
    "source_id",
)
DOCK_MERCHANT_SEARCH_FIELDS: tuple[str, ...] = (
    "nickname",
    "agent_key",
    "merchant_no",
    "platform",
    "intro",
    "shop_url",
    "categories",
    "tags",
)
DOCK_OFFER_SEARCH_FIELDS: tuple[str, ...] = (
    "title",
    "detail_markdown",
    "raw_category",
    "shop_name",
    "summary",
    "external_id",
    "specs.agent_key",
    "specs.merchant_no",
)
DOCK_SHOP_SEARCH_FIELDS: tuple[str, ...] = (
    "nickname",
    "description",
    "link_buttons.name",
    "shop_slug",
    "shop_alias",
    "merchant_no",
    "platform",
    "shop_url",
    "agent_key",
    "wide_shop_names",
    "contact_qq",
    "contact_wechat",
    "login_province",
)
LDXP_MERCHANT_SEARCH_FIELDS = DOCK_MERCHANT_SEARCH_FIELDS
LDXP_OFFER_SEARCH_FIELDS = DOCK_OFFER_SEARCH_FIELDS
LDXP_SHOP_SEARCH_FIELDS = DOCK_SHOP_SEARCH_FIELDS
_DOCK_MERCHANT_SYNC_STATS_FIELDS = frozenset({
    "goods_synced_at",
    "fetched_goods_count",
    "in_stock_goods_count",
    "connected_goods_count",
    "min_cost_price",
    "max_cost_price",
    "min_retail_price",
    "goods_types",
    "categories",
    "contact_qq",
    "contact_wechat",
    "last_goods_error",
})
_LDXP_MERCHANT_SYNC_STATS_FIELDS = _DOCK_MERCHANT_SYNC_STATS_FIELDS
_DOCK_SHOP_INFO_FIELDS = frozenset({
    "shop_slug",
    "shop_alias",
    "merchant_no",
    "shop_url",
    "nickname",
    "description",
    "avatar",
    "contact_qq",
    "contact_wechat",
    "contact_mobile",
    "link_website",
    "link_buttons",
    "login_province",
    "goods_count",
    "card_count",
    "resource_count",
    "equity_count",
    "article_count",
    "sell_count",
    "sales_count_text",
    "joined_months",
    "deposit_money",
    "auth_status",
    "shop_status",
    "info_synced_at",
    "last_info_error",
    "agent_key",
    "agent_key_source",
    "agent_key_verified",
    "alias_probed",
    "sample_goods_no",
    "llm_source_hash",
    "llm_extracted_at",
})
_LDXP_SHOP_INFO_FIELDS = _DOCK_SHOP_INFO_FIELDS

_BULK_BATCH_SIZE = 500
_OFFER_COMPARE_FIELDS: dict[str, Any] = {
    "_pmiss": {"$cond": [{"$in": [{"$type": "$price"}, ["double", "int", "long", "decimal"]]}, 0, 1]},
    "_stk_rank": {"$cond": [{"$eq": ["$in_stock", True]}, 0, {"$cond": [{"$eq": ["$in_stock", False]}, 2, 1]}]},
    "_cur_rank": {
        "$switch": {
            "branches": [
                {"case": {"$eq": ["$currency", "CNY"]}, "then": 0},
                {"case": {"$eq": ["$currency", "USD"]}, "then": 1},
            ],
            "default": 2,
        }
    },
}
_EVENT_TTL_SECONDS = 30 * 86400  # 异动事件保留 30 天自动清理，防止长期堆积占满存储
_RUN_TTL_SECONDS = 90 * 86400  # 批次运行审计保留 90 天自动清理，防止 supply_runs 无限增长
_MAX_EVENTS_PER_RUN = 100  # 单源单次最多记录 100 条异动，防止上游改 ID 或整批改版时写爆事件表
_MAX_QUERY_PAGE_SIZE = 60


class SupplyStoreError(RuntimeError):
    """supply 仓储连接、鉴权或写入异常（显式 Fail-Closed）。"""


@dataclass(frozen=True)
class SupplyMongoConfig:
    """supply 专用 MongoDB 连接配置。"""

    uri: str
    db: str
    offers_collection: str = SUPPLY_OFFERS_COLLECTION
    sources_collection: str = SUPPLY_SOURCES_COLLECTION
    runs_collection: str = SUPPLY_RUNS_COLLECTION
    events_collection: str = SUPPLY_EVENTS_COLLECTION
    canon_cache_collection: str = SUPPLY_CANONICAL_CACHE_COLLECTION
    classify_runs_collection: str = SUPPLY_CLASSIFY_RUNS_COLLECTION
    dock_merchants_collection: str = SUPPLY_DOCK_MERCHANTS_COLLECTION
    dock_shops_collection: str = SUPPLY_DOCK_SHOPS_COLLECTION
    ldxp_merchants_collection: Optional[str] = None
    ldxp_shops_collection: Optional[str] = None


def compute_offer_events(
    source_id: str,
    old_docs: Mapping[str, Mapping[str, Any]],
    new_offers: list[SupplyOffer],
    deactivated_docs: list[Mapping[str, Any]],
    *,
    max_events: int = _MAX_EVENTS_PER_RUN,
    now: Optional[datetime] = None,
) -> list[dict[str, Any]]:
    """对比单源抓取前后的活跃商品快照，生成有界的价格涨跌/缺货/补货/下线异动事件。"""
    # 首次冷启动入库时不对比空基线，避免一次性产生数千条无意义异动告警
    if not old_docs:
        return []

    ts = now or datetime.now(timezone.utc)
    cap = max(1, int(max_events))
    events: list[dict[str, Any]] = []

    def _append(ev: dict[str, Any]) -> bool:
        if len(events) >= cap:
            return False
        events.append(ev)
        return True

    for offer in new_offers:
        old = old_docs.get(offer.external_id)
        if not old:
            continue

        old_price = old.get("price")
        new_price = offer.price
        old_cur = str(old.get("currency") or "").strip().upper()
        new_cur = str(offer.currency or "").strip().upper()
        if (
            isinstance(old_price, (int, float))
            and not isinstance(old_price, bool)
            and isinstance(new_price, (int, float))
            and not isinstance(new_price, bool)
            and old_price > 0
            and new_price > 0
            and old_cur == new_cur
            and abs(float(new_price) - float(old_price)) > 1e-9
        ):
            ev_type = "price_up" if float(new_price) > float(old_price) else "price_down"
            delta_pct = round((float(new_price) - float(old_price)) * 100.0 / float(old_price), 2)
            if not _append({
                "event_type": ev_type,
                "source_id": source_id,
                "external_id": offer.external_id,
                "title": offer.title,
                "currency": new_cur,
                "old_price": float(old_price),
                "new_price": float(new_price),
                "delta_pct": delta_pct,
                "old_in_stock": old.get("in_stock"),
                "new_in_stock": offer.in_stock,
                "url": offer.url,
                "created_at": ts,
            }):
                return events

        old_stock = old.get("in_stock")
        old_active = bool(old.get("active"))
        if (old_stock is True or (old_stock is None and old_active)) and offer.in_stock is False:
            if not _append({
                "event_type": "stock_out",
                "source_id": source_id,
                "external_id": offer.external_id,
                "title": offer.title,
                "currency": new_cur,
                "old_price": float(old_price) if isinstance(old_price, (int, float)) else None,
                "new_price": float(new_price) if isinstance(new_price, (int, float)) else None,
                "delta_pct": None,
                "old_in_stock": old_stock,
                "new_in_stock": False,
                "url": offer.url,
                "created_at": ts,
            }):
                return events
        elif old_stock is False and offer.in_stock is True:
            if not _append({
                "event_type": "stock_back",
                "source_id": source_id,
                "external_id": offer.external_id,
                "title": offer.title,
                "currency": new_cur,
                "old_price": float(old_price) if isinstance(old_price, (int, float)) else None,
                "new_price": float(new_price) if isinstance(new_price, (int, float)) else None,
                "delta_pct": None,
                "old_in_stock": False,
                "new_in_stock": True,
                "url": offer.url,
                "created_at": ts,
            }):
                return events

    for d in deactivated_docs:
        d_price = d.get("price")
        if not _append({
            "event_type": "deactivated",
            "source_id": source_id,
            "external_id": str(d.get("external_id") or ""),
            "title": str(d.get("title") or ""),
            "currency": str(d.get("currency") or "").strip().upper(),
            "old_price": float(d_price) if isinstance(d_price, (int, float)) else None,
            "new_price": None,
            "delta_pct": None,
            "old_in_stock": d.get("in_stock"),
            "new_in_stock": False,
            "url": str(d.get("url") or ""),
            "created_at": ts,
        }):
            return events

    return events


def mask_mongo_uri(uri: str) -> str:
    """脱敏 MongoDB 连接串中的账号密码，避免日志或报错泄漏凭证。"""
    try:
        parts = urlsplit(uri)
    except Exception:
        return "<invalid-mongo-uri>"
    if not parts.netloc or "@" not in parts.netloc:
        return uri
    _, host_part = parts.netloc.rsplit("@", 1)
    return urlunsplit((parts.scheme, f"***:***@{host_part}", parts.path, parts.query, parts.fragment))


def resolve_supply_mongo_config() -> SupplyMongoConfig:
    """按 环境变量 -> config.local.json['mongodb'] -> 默认值 解析 MongoDB 配置。"""
    cfg_block = get_config("mongodb", {})
    if not isinstance(cfg_block, dict):
        cfg_block = {}

    uri = (
        os.environ.get("VIRTUAL_SHOP_MONGO_URI")
        or str(cfg_block.get("uri") or "")
        or DEFAULT_MONGO_URI
    ).strip()
    db = (
        os.environ.get("VIRTUAL_SHOP_MONGO_DB")
        or str(cfg_block.get("db") or "")
        or DEFAULT_MONGO_DB
    ).strip()
    return SupplyMongoConfig(uri=uri, db=db)


class SupplyStore:
    """基于 pymongo 的 Layer 1 供给数据仓储。"""

    def __init__(self, config: Optional[SupplyMongoConfig] = None) -> None:
        self.config = config or resolve_supply_mongo_config()
        self._client = MongoClient(
            self.config.uri,
            serverSelectionTimeoutMS=4000,
            connectTimeoutMS=4000,
            socketTimeoutMS=15000,
        )
        self._db = self._client[self.config.db]
        self._offers = self._db[self.config.offers_collection]
        self._sources = self._db[self.config.sources_collection]
        self._runs = self._db[self.config.runs_collection]
        self._events = self._db[self.config.events_collection]
        self._canon_cache = self._db[self.config.canon_cache_collection]
        self._classify_runs = self._db[self.config.classify_runs_collection]
        merch_coll = self.config.ldxp_merchants_collection or self.config.dock_merchants_collection
        shop_coll = self.config.ldxp_shops_collection or self.config.dock_shops_collection
        self._dock_merchants = self._db[merch_coll]
        self._dock_shops = self._db[shop_coll]
        self._ldxp_merchants = self._dock_merchants
        self._ldxp_shops = self._dock_shops

    def ping(self) -> None:
        """检查目标数据库可达性与鉴权状态，失败抛出 SupplyStoreError。"""
        try:
            self._db.command("ping")
        except PyMongoError as exc:
            raise SupplyStoreError(
                f"MongoDB ping failed ({mask_mongo_uri(self.config.uri)}): {exc}"
            ) from exc

    def ensure_indexes(self) -> None:
        """幂等创建 supply 三张集合索引。"""
        try:
            self._offers.create_index([("source_id", 1), ("external_id", 1)], unique=True)
            self._offers.create_index([("source_id", 1), ("active", 1)])
            self._offers.create_index([("active", 1), ("fetched_at", -1)])
            self._offers.create_index([("category", 1), ("active", 1)])
            self._offers.create_index([("active", 1), ("source_id", 1), ("category", 1)])
            self._offers.create_index([("origin_platform", 1), ("active", 1)])
            self._offers.create_index([("origin_domain", 1), ("active", 1)])
            self._offers.create_index([("compliance_zone", 1)])
            self._offers.create_index([("canon_key", 1), ("active", 1)])
            self._offers.create_index([("canon_stage", 1), ("active", 1)])
            self._offers.create_index([("group_l1", 1), ("active", 1)])
            self._offers.create_index([("group_l2", 1), ("active", 1)])

            self._sources.create_index("source_id", unique=True)
            self._runs.create_index([("started_at", -1)])
            self._runs.create_index("created_at", expireAfterSeconds=_RUN_TTL_SECONDS)
            self._events.create_index("created_at", expireAfterSeconds=_EVENT_TTL_SECONDS)
            self._events.create_index([("created_at", -1), ("source_id", 1)])
            self._canon_cache.create_index("canon_key", unique=True)
            self._canon_cache.create_index([("group_l1", 1), ("canon_stage", 1)])
            self._classify_runs.create_index([("started_at", -1)])
            self._classify_runs.create_index("created_at", expireAfterSeconds=_RUN_TTL_SECONDS)
            self._dock_merchants.create_index([("platform", 1), ("agent_key", 1)], unique=True)
            self._dock_merchants.create_index([("platform", 1), ("merchant_no", 1)])
            self._dock_merchants.create_index([("platform", 1), ("in_square", 1), ("is_top", -1), ("goods_count", -1)])
            self._dock_merchants.create_index([("platform", 1), ("goods_synced_at", 1)])
            self._offers.create_index([("source_id", 1), ("active", 1), ("specs.agent_key", 1)])
            self._offers.create_index([("source_id", 1), ("active", 1), ("specs.merchant_no", 1)])
            self._offers.create_index([("source_id", 1), ("active", 1), ("specs.goods_type", 1), ("price", 1)])
            self._dock_shops.create_index([("platform", 1), ("shop_slug_key", 1)], unique=True)
            self._dock_shops.create_index([("platform", 1), ("agent_key", 1), ("in_square", 1)])
            self._dock_shops.create_index([("platform", 1), ("shop_status", 1), ("info_synced_at", 1)])
            self._dock_shops.create_index([("platform", 1), ("wide_offer_count", -1), ("sell_count", -1)])
            self._dock_shops.create_index([("platform", 1), ("shop_alias", 1)])
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB ensure_indexes failed: {exc}") from exc

    def upsert_offers(
        self,
        source_id: str,
        offers: list[SupplyOffer],
        *,
        deactivate_missing: bool = False,
    ) -> tuple[int, int]:
        """按 (source_id, external_id) 批量幂等写入报价；仅当全量成功且非空时可下线历史失踪项。"""
        if not offers:
            return (0, 0)
        try:
            deduped: dict[str, SupplyOffer] = {}
            for offer in offers:
                if offer.source_id != source_id:
                    raise ValueError(f"offer.source_id={offer.source_id} 与目标 {source_id} 不一致")
                deduped[offer.external_id] = offer

            unique_offers = list(deduped.values())
            enriched_offers: list[SupplyOffer] = []
            need_cache_indices: list[tuple[int, str]] = []
            for idx, offer in enumerate(unique_offers):
                ck = offer.canon_key or compute_canon_key(offer)
                cur_offer = offer if offer.canon_key == ck else offer.model_copy(update={"canon_key": ck})
                if int(cur_offer.canon_stage or 0) < 2:
                    need_cache_indices.append((idx, ck))
                enriched_offers.append(cur_offer)

            if need_cache_indices:
                cache_map = self.get_canonical_cache_map([ck for _, ck in need_cache_indices])
                if cache_map:
                    for idx, ck in need_cache_indices:
                        cached = cache_map.get(ck)
                        if cached is not None:
                            enriched_offers[idx] = apply_canonical_fields(enriched_offers[idx], cached)

            old_cursor = self._offers.find(
                {"source_id": source_id},
                {"_id": 0, "external_id": 1, "title": 1, "price": 1, "currency": 1, "in_stock": 1, "active": 1, "url": 1, "canon_key": 1},
            )
            old_docs = {str(d["external_id"]): d for d in old_cursor if d.get("external_id")}
            deactivated_docs = (
                [
                    d
                    for eid, d in old_docs.items()
                    if d.get("active") and eid not in deduped
                ]
                if deactivate_missing
                else []
            )

            # 读写隔离：已存在且标题未变的商品只更新采集字段（绝不触碰清洗分组字段），消除与后台清洗的并发覆写竞态；
            # 仅在标题变更时重建 canon_key 与清洗状态，全新商品则在插入时附带初始缓存字段。
            canon_keys_set = set(CANON_FIELD_KEYS)
            ops = []
            for offer in enriched_offers:
                full_doc = offer.model_dump(mode="python")
                scrape_doc = {k: v for k, v in full_doc.items() if k not in canon_keys_set}
                canon_doc = {k: full_doc[k] for k in CANON_FIELD_KEYS if k in full_doc}
                prev = old_docs.get(offer.external_id)
                filt = {"source_id": source_id, "external_id": offer.external_id}
                if prev is not None:
                    if str(prev.get("canon_key") or "") == offer.canon_key:
                        ops.append(UpdateOne(filt, {"$set": scrape_doc}))
                    else:
                        ops.append(UpdateOne(filt, {"$set": {**scrape_doc, **canon_doc}}))
                else:
                    ops.append(UpdateOne(filt, {"$set": scrape_doc, "$setOnInsert": canon_doc}, upsert=True))
            for start in range(0, len(ops), _BULK_BATCH_SIZE):
                chunk = ops[start : start + _BULK_BATCH_SIZE]
                self._offers.bulk_write(chunk, ordered=False)

            deactivated = 0
            if deactivate_missing:
                keep_ids = list(deduped.keys())
                # 仅在全量快照确认有效且非空时，将本次未出现的旧条目标记 active=False
                res = self._offers.update_many(
                    {
                        "source_id": source_id,
                        "active": True,
                        "external_id": {"$nin": keep_ids},
                    },
                    {"$set": {"active": False}},
                )
                deactivated = int(res.modified_count)

            events = compute_offer_events(source_id, old_docs, enriched_offers, deactivated_docs)
            if events:
                self._events.insert_many(events, ordered=False)

            return (len(enriched_offers), deactivated)
        except (PyMongoError, ValueError) as exc:
            raise SupplyStoreError(f"MongoDB upsert_offers({source_id}) failed: {exc}") from exc

    def count_active_offers(self, source_id: str) -> int:
        """统计指定数据源当前 active=True 的条目数。"""
        try:
            return int(self._offers.count_documents({"source_id": source_id, "active": True}))
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB count_active_offers({source_id}) failed: {exc}") from exc

    def deactivate_stale_offers(self, source_id: str, older_than_iso: str) -> int:
        """将超过 TTL 未在最新成功抓取中出现的非全量快照旧条目标记为 active=False。"""
        cutoff = str(older_than_iso or "").strip()
        if not cutoff:
            return 0
        try:
            res = self._offers.update_many(
                {
                    "source_id": source_id,
                    "active": True,
                    "fetched_at": {"$lt": cutoff},
                },
                {"$set": {"active": False}},
            )
            return int(res.modified_count)
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB deactivate_stale_offers({source_id}) failed: {exc}") from exc

    def save_source_status(self, record: SourceStatusRecord) -> None:
        """按 source_id 幂等保存最新采集状态摘要。"""
        try:
            self._sources.replace_one(
                {"source_id": record.source_id},
                record.model_dump(mode="python"),
                upsert=True,
            )
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB save_source_status({record.source_id}) failed: {exc}") from exc

    def list_source_statuses(self) -> list[SourceStatusRecord]:
        """读取全部数据源状态，按 section, source_id 排序。"""
        try:
            cursor = self._sources.find({}, {"_id": 0}).sort([("section", 1), ("source_id", 1)])
            return [SourceStatusRecord.model_validate(doc) for doc in cursor]
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB list_source_statuses failed: {exc}") from exc

    def save_run_summary(self, summary: RunSummary) -> None:
        """追加保存单次采集任务审计摘要（附带 BSON Date created_at 供 90 天 TTL 清理）。"""
        try:
            doc = summary.model_dump(mode="python")
            doc["created_at"] = datetime.now(timezone.utc)
            self._runs.insert_one(doc)
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB save_run_summary failed: {exc}") from exc

    def list_recent_runs(self, *, limit: int = 20) -> list[RunSummary]:
        """按时间倒序读取最近 N 轮拉取批次记录，便于工作台复盘与感知异常波动。"""
        safe_limit = min(max(1, int(limit)), 100)
        try:
            cursor = self._runs.find({}, {"_id": 0}).sort([("started_at", -1)]).limit(safe_limit)
            return [RunSummary.model_validate(doc) for doc in cursor]
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB list_recent_runs failed: {exc}") from exc

    def get_offer_stats(self, source_id: Optional[str] = None) -> dict[str, Any]:
        """聚合统计 supply_offers 数量、类目分布、币种与最新状态汇总。"""
        try:
            match_stage: dict[str, Any] = {"active": True}
            if source_id:
                match_stage["source_id"] = source_id.strip()

            total_active = int(self._offers.count_documents(match_stage))
            total_all = int(
                self._offers.count_documents({"source_id": source_id.strip()} if source_id else {})
            )

            by_source = list(
                self._offers.aggregate([
                    {"$match": match_stage},
                    {
                        "$group": {
                            "_id": "$source_id",
                            "count": {"$sum": 1},
                            "priced": {"$sum": {"$cond": [{"$ne": ["$price", None]}, 1, 0]}},
                            "currencies": {"$addToSet": "$currency"},
                        }
                    },
                    {"$sort": {"count": -1, "_id": 1}},
                ])
            )
            by_category = list(
                self._offers.aggregate([
                    {"$match": match_stage},
                    {"$group": {"_id": "$category", "count": {"$sum": 1}}},
                    {"$sort": {"count": -1, "_id": 1}},
                ])
            )
            by_zone = list(
                self._offers.aggregate([
                    {"$match": match_stage},
                    {"$group": {"_id": "$compliance_zone", "count": {"$sum": 1}}},
                    {"$sort": {"count": -1, "_id": 1}},
                ])
            )
            by_origin_platform = list(
                self._offers.aggregate([
                    {"$match": match_stage},
                    {"$group": {"_id": "$origin_platform", "count": {"$sum": 1}}},
                    {"$sort": {"count": -1, "_id": 1}},
                ])
            )
            return {
                "total_active": total_active,
                "total_all": total_all,
                "by_source": [
                    {
                        "source_id": d["_id"],
                        "count": d["count"],
                        "priced": d["priced"],
                        "currencies": sorted(c for c in d.get("currencies", []) if c),
                    }
                    for d in by_source
                ],
                "by_category": [
                    {"category": d["_id"] or "other", "count": d["count"]} for d in by_category
                ],
                "by_zone": [
                    {"compliance_zone": d["_id"] or "compliant", "count": d["count"]} for d in by_zone
                ],
                "by_origin_platform": [
                    {"origin_platform": d["_id"] or "unknown", "count": d["count"]} for d in by_origin_platform
                ],
            }
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB get_offer_stats failed: {exc}") from exc

    def sample_offers(self, source_id: str, limit: int = 3) -> list[dict[str, Any]]:
        """获取指定数据源的少量活跃样本（用于核验与报告）。"""
        try:
            cursor = self._offers.find(
                {"source_id": source_id, "active": True},
                {"_id": 0},
            ).limit(max(1, int(limit)))
            return list(cursor)
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB sample_offers({source_id}) failed: {exc}") from exc

    def query_offers(
        self,
        *,
        q: Optional[str] = None,
        source_id: Optional[str] = None,
        category: Optional[str] = None,
        origin_platform: Optional[str] = None,
        group_l1: Optional[str] = None,
        group_l2: Optional[str] = None,
        in_stock_only: bool = False,
        sort: str = "price_asc",
        page: int = 1,
        page_size: int = 30,
    ) -> dict[str, Any]:
        """按关键词、来源、分类、真实平台、分组键、库存与真实原币种分组价格分页检索 supply_offers（供内部工作台使用）。"""
        safe_size = min(max(1, int(page_size)), _MAX_QUERY_PAGE_SIZE)
        safe_page = max(1, int(page))
        query: dict[str, Any] = {"active": True}
        if source_id and source_id.strip():
            query["source_id"] = source_id.strip()
        if category and category.strip():
            query["category"] = category.strip()
        if origin_platform and origin_platform.strip():
            query["origin_platform"] = origin_platform.strip()
        if group_l1 and group_l1.strip():
            query["group_l1"] = group_l1.strip()
        if group_l2 and group_l2.strip():
            query["group_l2"] = group_l2.strip()
        if in_stock_only:
            query["in_stock"] = True

        apply_mongo_search_filter(query, q, OFFER_SEARCH_FIELDS)

        try:
            total = int(self._offers.count_documents(query))
            total_pages = max(1, math.ceil(total / safe_size)) if total > 0 else 1
            safe_page = min(safe_page, total_pages) if total > 0 else 1
            skip = (safe_page - 1) * safe_size

            if total == 0:
                docs: list[dict[str, Any]] = []
            elif sort in ("price_asc", "price_desc"):
                pdir = 1 if sort == "price_asc" else -1
                pipeline = [
                    {"$match": query},
                    {
                        "$addFields": {
                            "_pmiss": {
                                "$cond": [
                                    {"$in": [{"$type": "$price"}, ["double", "int", "long", "decimal"]]},
                                    0,
                                    1,
                                ]
                            },
                            "_cur_rank": {
                                "$switch": {
                                    "branches": [
                                        {"case": {"$in": ["$currency", ["CNY", "RMB", ""]]}, "then": 0},
                                        {"case": {"$eq": ["$currency", "USD"]}, "then": 1},
                                        {"case": {"$eq": ["$currency", "EUR"]}, "then": 2},
                                        {"case": {"$eq": ["$currency", "GBP"]}, "then": 3},
                                    ],
                                    "default": 4,
                                }
                            },
                        }
                    },
                    {"$sort": {"_pmiss": 1, "_cur_rank": 1, "currency": 1, "price": pdir, "source_id": 1, "external_id": 1}},
                    {"$skip": skip},
                    {"$limit": safe_size},
                    {"$project": {"_id": 0, "_pmiss": 0, "_cur_rank": 0}},
                ]
                docs = list(self._offers.aggregate(pipeline))
            else:
                docs = list(
                    self._offers.find(query, {"_id": 0})
                    .sort([("fetched_at", -1), ("source_id", 1), ("external_id", 1)])
                    .skip(skip)
                    .limit(safe_size)
                )

            return {
                "items": [SupplyOffer.model_validate(d) for d in docs],
                "total": total,
                "page": safe_page,
                "page_size": safe_size,
                "total_pages": total_pages,
            }
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB query_offers failed: {exc}") from exc

    def list_recent_events(
        self,
        *,
        limit: int = 100,
        event_type: Optional[str] = None,
        source_id: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """读取近期上游价格涨跌、缺货与下线异动记录。"""
        query: dict[str, Any] = {}
        if event_type and event_type.strip():
            query["event_type"] = event_type.strip()
        if source_id and source_id.strip():
            query["source_id"] = source_id.strip()
        try:
            cursor = (
                self._events.find(query, {"_id": 0})
                .sort([("created_at", -1)])
                .limit(min(max(1, int(limit)), 200))
            )
            return list(cursor)
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB list_recent_events failed: {exc}") from exc

    def get_offers_by_keys(self, keys: list[tuple[str, str]]) -> dict[tuple[str, str], SupplyOffer]:
        """按 (source_id, external_id) 批量读取上游报价（用于校验自营商品绑定成本与库存）。"""
        pairs = [(str(s).strip(), str(e).strip()) for s, e in keys if str(s).strip() and str(e).strip()]
        if not pairs:
            return {}
        try:
            or_clauses = [{"source_id": sid, "external_id": eid} for sid, eid in dict.fromkeys(pairs)]
            docs = self._offers.find({"$or": or_clauses}, {"_id": 0})
            out: dict[tuple[str, str], SupplyOffer] = {}
            for d in docs:
                offer = SupplyOffer.model_validate(d)
                out[(offer.source_id, offer.external_id)] = offer
            return out
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB get_offers_by_keys failed: {exc}") from exc

    def list_active_offers_light(self, *, limit: int = 20000) -> list[SupplyOffer]:
        """读取全库活跃报价轻量快照（省略富文本正文），供 1 对 N 标准商品货源路由实时匹配。"""
        cap = min(max(1, int(limit)), 30000)
        try:
            docs = self._offers.find({"active": True}, {"_id": 0, "detail_markdown": 0}).limit(cap)
            return [SupplyOffer.model_validate(d) for d in docs]
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB list_active_offers_light failed: {exc}") from exc

    def count_all_active_offers(self) -> int:
        """统计全库 active=True 的有效报价总数。"""
        try:
            return int(self._offers.count_documents({"active": True}))
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB count_all_active_offers failed: {exc}") from exc

    def list_offers_for_canonicalize(self, *, only_untagged: bool = True) -> list[dict[str, Any]]:
        """轻量读取待两阶段清洗打标的活跃报价行（跳过正文详情与无关上下文噪音）。"""
        query: dict[str, Any] = {"active": True}
        if only_untagged:
            query["$or"] = [
                {"canon_stage": {"$exists": False}},
                {"canon_stage": None},
                {"canon_stage": {"$lt": 2}},
            ]
        proj = {
            "_id": 0,
            "source_id": 1,
            "external_id": 1,
            "title": 1,
            "summary": 1,
            "raw_category": 1,
            "in_stock": 1,
            "canon_key": 1,
            "canon_stage": 1,
            "group_l1": 1,
        }
        try:
            return list(self._offers.find(query, proj))
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB list_offers_for_canonicalize failed: {exc}") from exc

    def get_informative_category_sources(self) -> set[str]:
        """按信息熵不变量返回真正存在多类目的来源（全库活跃 distinct raw_category > 1），零硬编码来源名。"""
        try:
            # 单一固定占位分类（distinct raw_category <= 1，如全站统一标为 "Digital Goods"）在全库统计下信息熵为 0，
            # 无需人工维护黑名单即可自动排除，且不会因增量运行仅剩 1 个未标类目而误杀多类目源。
            docs = self._offers.aggregate([
                {"$match": {"active": True, "raw_category": {"$nin": ["", None]}}},
                {"$group": {"_id": "$source_id", "cats": {"$addToSet": "$raw_category"}}},
                {"$project": {"n": {"$size": "$cats"}}},
                {"$match": {"n": {"$gt": 1}}},
            ])
            return {str(d["_id"]).strip() for d in docs if d.get("_id")}
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB get_informative_category_sources failed: {exc}") from exc

    def bulk_set_offer_canon_keys(self, rows: list[tuple[str, str, str]]) -> int:
        """批量为尚未写入 canon_key 的报价补齐去重指纹，确保后续按 canon_key 索引更新完整命中。"""
        if not rows:
            return 0
        try:
            ops = [
                UpdateOne(
                    {"source_id": sid, "external_id": eid},
                    {"$set": {"canon_key": ck}},
                )
                for sid, eid, ck in rows
                if sid and eid and ck
            ]
            modified = 0
            for start in range(0, len(ops), _BULK_BATCH_SIZE):
                res = self._offers.bulk_write(ops[start : start + _BULK_BATCH_SIZE], ordered=False)
                modified += int(res.modified_count)
            return modified
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB bulk_set_offer_canon_keys failed: {exc}") from exc

    def bulk_apply_offer_canonical_fields(self, updates: list[tuple[str, str, dict[str, Any]]]) -> int:
        """按 (source_id, external_id) 批量写入清洗后的 9 维标签与分组字段。"""
        if not updates:
            return 0
        try:
            ops = []
            for sid, eid, fields in updates:
                patch = {k: fields[k] for k in CANON_FIELD_KEYS if k in fields}
                if sid and eid and patch:
                    ops.append(UpdateOne({"source_id": sid, "external_id": eid}, {"$set": patch}))
            modified = 0
            for start in range(0, len(ops), _BULK_BATCH_SIZE):
                res = self._offers.bulk_write(ops[start : start + _BULK_BATCH_SIZE], ordered=False)
                modified += int(res.modified_count)
            return modified
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB bulk_apply_offer_canonical_fields failed: {exc}") from exc

    def get_canonical_cache_map(self, keys: list[str]) -> dict[str, dict[str, Any]]:
        """批量查询持久化分类缓存表 supply_canonical_cache。"""
        unique_keys = list(dict.fromkeys(str(k).strip() for k in keys if str(k).strip()))
        if not unique_keys:
            return {}
        try:
            out: dict[str, dict[str, Any]] = {}
            for start in range(0, len(unique_keys), 2000):
                chunk = unique_keys[start : start + 2000]
                for doc in self._canon_cache.find({"canon_key": {"$in": chunk}}, {"_id": 0}):
                    ck = str(doc.get("canon_key") or "").strip()
                    if ck:
                        out[ck] = doc
            return out
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB get_canonical_cache_map failed: {exc}") from exc

    def upsert_canonical_cache_batch(self, entries: list[dict[str, Any]]) -> int:
        """批量写入或刷新持久化标题清洗缓存（supply_canonical_cache）。"""
        if not entries:
            return 0
        try:
            ops = [
                ReplaceOne({"canon_key": entry["canon_key"]}, dict(entry), upsert=True)
                for entry in entries
                if entry.get("canon_key")
            ]
            for start in range(0, len(ops), _BULK_BATCH_SIZE):
                self._canon_cache.bulk_write(ops[start : start + _BULK_BATCH_SIZE], ordered=False)
            return len(ops)
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB upsert_canonical_cache_batch failed: {exc}") from exc

    def apply_canonical_cache_to_offers(
        self,
        cache_by_key: Mapping[str, Mapping[str, Any]],
        *,
        only_untagged: bool = False,
    ) -> int:
        """按 canon_key 索引批量回填同一标题全部多店报价的标签与分组键。"""
        if not cache_by_key:
            return 0
        try:
            ops = []
            for ck, fields in cache_by_key.items():
                patch = {k: fields[k] for k in CANON_FIELD_KEYS if k in fields}
                if ck and patch:
                    patch["canon_key"] = ck
                    filt: dict[str, Any] = {"canon_key": ck, "active": True}
                    if only_untagged:
                        filt["$or"] = [
                            {"canon_stage": {"$exists": False}},
                            {"canon_stage": None},
                            {"canon_stage": {"$lt": 2}},
                        ]
                    ops.append(UpdateMany(filt, {"$set": patch}))
            touched = 0
            for start in range(0, len(ops), _BULK_BATCH_SIZE):
                res = self._offers.bulk_write(ops[start : start + _BULK_BATCH_SIZE], ordered=False)
                touched += int(res.matched_count)
            return touched
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB apply_canonical_cache_to_offers failed: {exc}") from exc

    def save_classify_run_summary(self, summary: Mapping[str, Any]) -> None:
        """记录单次清洗打标分组运行摘要（90 天 TTL 自动清理）。"""
        try:
            doc = dict(summary)
            doc["created_at"] = datetime.now(timezone.utc)
            self._classify_runs.insert_one(doc)
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB save_classify_run_summary failed: {exc}") from exc

    def list_recent_classify_runs(self, *, limit: int = 20) -> list[dict[str, Any]]:
        """按时间倒序读取最近 N 次清洗打标分组运行摘要。"""
        safe_limit = min(max(1, int(limit)), 100)
        try:
            return list(
                self._classify_runs.find({}, {"_id": 0, "created_at": 0})
                .sort([("started_at", -1)])
                .limit(safe_limit)
            )
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB list_recent_classify_runs failed: {exc}") from exc

    def get_stage1_taxonomy(self, *, line_limit: int = 200, min_line_count: int = 2) -> dict[str, Any]:
        """从持久化缓存表聚合当前已有的产品线动态词表与频次（供 Stage 1 防污染复用并生长）。"""
        safe_limit = min(max(10, int(line_limit)), 300)
        try:
            line_docs = list(self._canon_cache.aggregate([
                {"$match": {"group_l1": {"$nin": ["", None, "misc"]}}},
                {"$group": {"_id": "$group_l1", "n": {"$sum": 1}}},
                {"$sort": {"n": -1, "_id": 1}},
                {"$limit": safe_limit},
            ]))
            line_counts = {str(d["_id"]).strip(): int(d["n"]) for d in line_docs if d.get("_id")}
            mature_lines = [k for k, n in line_counts.items() if n >= min_line_count]
            return {
                "product_lines": mature_lines,
                "product_line_counts": line_counts,
            }
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB get_stage1_taxonomy failed: {exc}") from exc

    def get_product_lines_summary(
        self,
        *,
        limit: int = 2000,
        samples_per_line: int = 4,
    ) -> dict[str, dict[str, Any]]:
        """聚合全库全部主产品线的商品数与白话样本，供 Stage 2A 不动点迭代归并别名（大线优先锚定）。"""
        safe_limit = min(max(10, int(limit)), 3000)
        safe_samples = max(1, min(int(samples_per_line), 8))
        try:
            docs = self._canon_cache.aggregate([
                {"$match": {"group_l1": {"$nin": ["", None]}}},
                {
                    "$group": {
                        "_id": "$group_l1",
                        "samples": {
                            "$push": {
                                "$cond": [
                                    {"$gt": [{"$strLenCP": {"$ifNull": ["$canon_clean_desc", ""]}}, 0]},
                                    "$canon_clean_desc",
                                    "$sample_title",
                                ]
                            }
                        },
                        "n": {"$sum": 1},
                    }
                },
                {"$sort": {"n": -1, "_id": 1}},
                {"$limit": safe_limit},
            ])
            out: dict[str, dict[str, Any]] = {}
            for d in docs:
                pl = str(d.get("_id") or "").strip()
                if not pl:
                    continue
                uniq: list[str] = []
                for s in d.get("samples") or []:
                    txt = str(s or "").strip()[:120]
                    if txt and txt not in uniq:
                        uniq.append(txt)
                        if len(uniq) >= safe_samples:
                            break
                out[pl] = {"count": int(d.get("n") or len(uniq) or 1), "samples": uniq}
            return out
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB get_product_lines_summary failed: {exc}") from exc

    def merge_product_lines(self, alias_map: Mapping[str, str]) -> int:
        """Stage 2A 落库：将别名产品线批量归并到标准产品线，并同步重算缓存与在库报价的 group_l2。"""
        clean_map = {
            str(k).strip(): str(v).strip()
            for k, v in (alias_map or {}).items()
            if str(k).strip() and str(v).strip() and str(k).strip() != str(v).strip()
        }
        if not clean_map:
            return 0
        try:
            touched = 0
            for old_line, new_line in clean_map.items():
                cache_ops = []
                for doc in self._canon_cache.find({"group_l1": old_line}, {"_id": 0, "canon_key": 1, "group_label": 1}):
                    ck = str(doc.get("canon_key") or "").strip()
                    lbl = str(doc.get("group_label") or "").strip()
                    patch: dict[str, Any] = {"group_l1": new_line}
                    if lbl:
                        patch["group_l2"] = build_group_l2_key(new_line, lbl)
                    if ck:
                        cache_ops.append(UpdateOne({"canon_key": ck}, {"$set": patch}))
                for start in range(0, len(cache_ops), _BULK_BATCH_SIZE):
                    self._canon_cache.bulk_write(cache_ops[start : start + _BULK_BATCH_SIZE], ordered=False)

                distinct_labels = [
                    str(x or "").strip()
                    for x in self._offers.distinct("group_label", {"group_l1": old_line})
                    if str(x or "").strip()
                ]
                offer_ops = [
                    UpdateMany(
                        {"group_l1": old_line, "group_label": lbl},
                        {"$set": {"group_l1": new_line, "group_l2": build_group_l2_key(new_line, lbl)}},
                    )
                    for lbl in distinct_labels
                ]
                offer_ops.append(
                    UpdateMany(
                        {"group_l1": old_line, "group_label": {"$in": ["", None]}},
                        {"$set": {"group_l1": new_line}},
                    )
                )
                for start in range(0, len(offer_ops), _BULK_BATCH_SIZE):
                    res = self._offers.bulk_write(offer_ops[start : start + _BULK_BATCH_SIZE], ordered=False)
                    touched += int(res.modified_count)
            return touched
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB merge_product_lines failed: {exc}") from exc

    def get_stage2_bucket_products(self, group_l1: str, *, limit: int = 1000) -> list[str]:
        """从缓存表读取指定产品线下已建立的唯一标准商品名（供 Stage 2B 混合召回复用）。"""
        clean_g1 = str(group_l1 or "").strip()
        if not clean_g1:
            return []
        safe_limit = min(max(10, int(limit)), 1500)
        try:
            docs = self._canon_cache.aggregate([
                {"$match": {"group_l1": clean_g1, "canon_stage": 2, "group_label": {"$nin": ["", None]}}},
                {"$group": {"_id": "$group_label", "n": {"$sum": 1}}},
                {"$sort": {"n": -1, "_id": 1}},
                {"$limit": safe_limit},
            ])
            return [str(d["_id"]).strip() for d in docs if d.get("_id")]
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB get_stage2_bucket_products failed: {exc}") from exc

    def get_line_product_counts(self, group_l1: str, *, limit: int = 2000) -> dict[str, int]:
        """读取同一产品线下所有已建立标准商品名的频次分布，供 Stage 3 分片全覆盖终审自愈。"""
        clean_g1 = str(group_l1 or "").strip()
        if not clean_g1:
            return {}
        safe_limit = min(max(10, int(limit)), 3000)
        try:
            docs = self._canon_cache.aggregate([
                {"$match": {"group_l1": clean_g1, "canon_stage": 2, "group_label": {"$nin": ["", None]}}},
                {"$group": {"_id": "$group_label", "n": {"$sum": 1}}},
                {"$sort": {"n": -1, "_id": 1}},
                {"$limit": safe_limit},
            ])
            return {str(d["_id"]).strip(): int(d["n"]) for d in docs if d.get("_id")}
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB get_line_product_counts failed: {exc}") from exc

    def merge_product_names(self, group_l1: str, name_map: Mapping[str, str]) -> int:
        """Stage 3 落库：将纯措辞重名标准商品合并到统一名，并同步刷新缓存与在库报价 group_l2。"""
        clean_g1 = str(group_l1 or "").strip()
        clean_map = {
            str(k).strip(): str(v).strip()
            for k, v in (name_map or {}).items()
            if str(k).strip() and str(v).strip() and str(k).strip() != str(v).strip()
        }
        if not clean_g1 or not clean_map:
            return 0
        try:
            cache_ops = []
            offer_ops = []
            for old_name, new_name in clean_map.items():
                new_g2 = build_group_l2_key(clean_g1, new_name)
                if not new_g2:
                    continue
                patch = {"group_label": new_name, "group_l2": new_g2}
                cache_ops.append(UpdateMany({"group_l1": clean_g1, "group_label": old_name}, {"$set": patch}))
                offer_ops.append(UpdateMany({"group_l1": clean_g1, "group_label": old_name}, {"$set": patch}))
            for start in range(0, len(cache_ops), _BULK_BATCH_SIZE):
                self._canon_cache.bulk_write(cache_ops[start : start + _BULK_BATCH_SIZE], ordered=False)
            touched = 0
            for start in range(0, len(offer_ops), _BULK_BATCH_SIZE):
                res = self._offers.bulk_write(offer_ops[start : start + _BULK_BATCH_SIZE], ordered=False)
                touched += int(res.modified_count)
            return touched
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB merge_product_names failed: {exc}") from exc

    def get_canonical_stats(self) -> dict[str, Any]:
        """统计全库活跃商品两阶段清洗覆盖率与 L1/L2 分组数量。"""
        try:
            total_active = int(self._offers.count_documents({"active": True}))
            active_tagged = int(self._offers.count_documents({"active": True, "canon_stage": 2}))
            stage1_only = int(self._offers.count_documents({"active": True, "canon_stage": 1}))
            l1_res = list(
                self._offers.aggregate([
                    {"$match": {"active": True, "group_l1": {"$nin": ["", None]}}},
                    {"$group": {"_id": "$group_l1"}},
                    {"$count": "n"},
                ])
            )
            l2_res = list(
                self._offers.aggregate([
                    {"$match": {"active": True, "group_l2": {"$nin": ["", None]}}},
                    {"$group": {"_id": "$group_l2"}},
                    {"$count": "n"},
                ])
            )
            return {
                "total_active": total_active,
                "active_tagged": active_tagged,
                "stage1_only": stage1_only,
                "pending_count": max(0, total_active - active_tagged),
                "coverage_pct": round(active_tagged * 100.0 / total_active, 1) if total_active > 0 else 100.0,
                "groups_l1_count": int(l1_res[0]["n"]) if l1_res else 0,
                "groups_l2_count": int(l2_res[0]["n"]) if l2_res else 0,
            }
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB get_canonical_stats failed: {exc}") from exc

    def query_offer_groups(
        self,
        *,
        q: Optional[str] = None,
        level: str = "l2",
        in_stock_only: bool = False,
        sort: str = "min_cny_asc",
        page: int = 1,
        page_size: int = 24,
    ) -> dict[str, Any]:
        """按清洗后的 L1/L2 分组键聚合全库同品报价，输出每组跨渠道最低价与前 5 条最优样本。"""
        safe_size = min(max(1, int(page_size)), _MAX_QUERY_PAGE_SIZE)
        safe_page = max(1, int(page))
        group_field = "group_l1" if (level or "").strip().lower() == "l1" else "group_l2"

        match_q: dict[str, Any] = {
            "active": True,
            group_field: {"$nin": [None, ""]},
        }
        if in_stock_only:
            match_q["in_stock"] = True

        apply_mongo_search_filter(match_q, q, GROUP_SEARCH_FIELDS)

        sort_spec: dict[str, int]
        if sort == "min_cny_asc":
            sort_spec = {"_cny_miss": 1, "min_cny": 1, "offer_count": -1, "_id": 1}
        elif sort == "min_usd_asc":
            sort_spec = {"_usd_miss": 1, "min_usd": 1, "offer_count": -1, "_id": 1}
        elif sort == "sources_desc":
            sort_spec = {"source_count": -1, "offer_count": -1, "_id": 1}
        else:
            sort_spec = {"offer_count": -1, "source_count": -1, "_id": 1}

        faka_plats = sorted(FAKA_DOCK_ORIGIN_PLATFORMS)
        try:
            skip = (safe_page - 1) * safe_size
            pipeline = [
                {"$match": match_q},
                {"$addFields": _OFFER_COMPARE_FIELDS},
                {
                    "$group": {
                        "_id": f"${group_field}",
                        "group_l1": {"$first": "$group_l1"},
                        "group_label": {"$first": "$group_label"},
                        "offer_count": {"$sum": 1},
                        "in_stock_count": {"$sum": {"$cond": [{"$eq": ["$in_stock", True]}, 1, 0]}},
                        "sources": {"$addToSet": "$source_id"},
                        "faka_dock_count": {"$sum": {"$cond": [{"$in": ["$origin_platform", faka_plats]}, 1, 0]}},
                        "_min_cny_stk": {"$min": {"$cond": [{"$and": [{"$eq": ["$in_stock", True]}, {"$eq": ["$currency", "CNY"]}, {"$gt": ["$price", 0]}]}, "$price", None]}},
                        "_min_cny_all": {"$min": {"$cond": [{"$and": [{"$eq": ["$currency", "CNY"]}, {"$gt": ["$price", 0]}]}, "$price", None]}},
                        "_min_usd_stk": {"$min": {"$cond": [{"$and": [{"$eq": ["$in_stock", True]}, {"$eq": ["$currency", "USD"]}, {"$gt": ["$price", 0]}]}, "$price", None]}},
                        "_min_usd_all": {"$min": {"$cond": [{"$and": [{"$eq": ["$currency", "USD"]}, {"$gt": ["$price", 0]}]}, "$price", None]}},
                        "top_offers": {
                            "$topN": {
                                "n": 5,
                                "sortBy": {"_pmiss": 1, "_stk_rank": 1, "_cur_rank": 1, "price": 1, "source_id": 1},
                                "output": {
                                    "source_id": "$source_id",
                                    "external_id": "$external_id",
                                    "title": "$title",
                                    "price": "$price",
                                    "currency": "$currency",
                                    "in_stock": "$in_stock",
                                    "shop_name": "$shop_name",
                                    "origin_platform": "$origin_platform",
                                    "origin_domain": "$origin_domain",
                                    "url": "$url",
                                    "warranty": "$warranty",
                                    "summary": "$summary",
                                    "cover": "$cover",
                                    "delivery_mode": "$delivery_mode",
                                    "category": "$category",
                                    "detail_markdown": "$detail_markdown",
                                },
                            }
                        },
                    }
                },
                {
                    "$addFields": {
                        "source_count": {"$size": "$sources"},
                        "min_cny": {"$ifNull": ["$_min_cny_stk", "$_min_cny_all"]},
                        "min_usd": {"$ifNull": ["$_min_usd_stk", "$_min_usd_all"]},
                        "_cny_miss": {"$cond": [{"$eq": [{"$ifNull": ["$_min_cny_stk", "$_min_cny_all"]}, None]}, 1, 0]},
                        "_usd_miss": {"$cond": [{"$eq": [{"$ifNull": ["$_min_usd_stk", "$_min_usd_all"]}, None]}, 1, 0]},
                    }
                },
                {
                    "$facet": {
                        "meta": [{"$count": "total"}],
                        "items": [
                            {"$sort": sort_spec},
                            {"$skip": skip},
                            {"$limit": safe_size},
                            {"$project": {"_cny_miss": 0, "_usd_miss": 0, "_min_cny_stk": 0, "_min_cny_all": 0, "_min_usd_stk": 0, "_min_usd_all": 0}},
                        ],
                    }
                },
            ]
            facet_res = list(self._offers.aggregate(pipeline, allowDiskUse=True))
            meta_list = facet_res[0].get("meta", []) if facet_res else []
            total = int(meta_list[0]["total"]) if meta_list else 0
            total_pages = max(1, math.ceil(total / safe_size)) if total > 0 else 1
            clamped_page = min(safe_page, total_pages) if total > 0 else 1
            raw_items = facet_res[0].get("items", []) if facet_res else []
            if total > 0 and clamped_page != safe_page:
                pipeline[-1]["$facet"]["items"][1]["$skip"] = (clamped_page - 1) * safe_size
                retry_res = list(self._offers.aggregate(pipeline, allowDiskUse=True))
                raw_items = retry_res[0].get("items", []) if retry_res else []
            safe_page = clamped_page

            groups: list[dict[str, Any]] = []
            for g in raw_items:
                g_key = str(g.get("_id") or "")
                lbl = g_key if group_field == "group_l1" else str(g.get("group_label") or g_key)
                groups.append({
                    "group_key": g_key,
                    "group_field": group_field,
                    "group_l1": str(g.get("group_l1") or ""),
                    "group_label": lbl,
                    "offer_count": int(g.get("offer_count") or 0),
                    "in_stock_count": int(g.get("in_stock_count") or 0),
                    "source_count": int(g.get("source_count") or 0),
                    "sources": sorted(str(s) for s in (g.get("sources") or []) if s),
                    "faka_dock_count": int(g.get("faka_dock_count") or 0),
                    "min_cny": g.get("min_cny"),
                    "min_usd": g.get("min_usd"),
                    "top_offers": list(g.get("top_offers") or []),
                })

            return {
                "items": groups,
                "total": total,
                "page": safe_page,
                "page_size": safe_size,
                "total_pages": total_pages,
                "level": "l1" if group_field == "group_l1" else "l2",
            }
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB query_offer_groups failed: {exc}") from exc

    def query_group_offers(
        self,
        *,
        group_field: str = "group_l2",
        group_key: str,
        in_stock_only: bool = False,
        limit: int = 100,
    ) -> dict[str, Any]:
        """查询单个标准分组内的报价列表（按有货优先、实价从低到高排序），供前端点击展开。"""
        field = (group_field or "").strip()
        key = (group_key or "").strip()
        if field not in ("group_l1", "group_l2"):
            raise ValueError(f"不支持的分组字段: {field}")
        if not key:
            raise ValueError("group_key 不能为空")
        safe_limit = min(max(1, int(limit)), 200)
        match_q: dict[str, Any] = {
            "active": True,
            field: key,
        }
        if in_stock_only:
            match_q["in_stock"] = True
        try:
            total = int(self._offers.count_documents(match_q))
            if total == 0:
                return {"items": [], "total": 0, "group_field": field, "group_key": key}
            pipeline = [
                {"$match": match_q},
                {"$addFields": _OFFER_COMPARE_FIELDS},
                {"$sort": {"_pmiss": 1, "_stk_rank": 1, "_cur_rank": 1, "price": 1, "source_id": 1, "external_id": 1}},
                {"$limit": safe_limit},
                {"$project": {"_id": 0, "_pmiss": 0, "_stk_rank": 0, "_cur_rank": 0}},
            ]
            docs = list(self._offers.aggregate(pipeline, allowDiskUse=True))
            return {
                "items": [SupplyOffer.model_validate(d) for d in docs],
                "total": total,
                "group_field": field,
                "group_key": key,
            }
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB query_group_offers failed: {exc}") from exc

    @staticmethod
    def _normalize_dock_platform(platform: str, *, allow_all: bool = False) -> str:
        text = str(platform or "").strip().lower()
        if allow_all and text in ("", "all"):
            return ""
        if not text:
            return "ldxp"
        if text not in FAKA_DOCK_ORIGIN_PLATFORMS:
            raise ValueError(f"不支持的货源对接平台: {platform}")
        return text

    def _merge_merchant_placeholder_if_needed(self, plat: str, m: DockMerchant) -> None:
        """
        若同平台商家曾以临时占位 `agent_key == merchant_no` 或（16688 下）旧大小写对接码（如 `harvey` → `HARVEY`）
        入库，迁移统计并清理旧重复行，避免同一供货商一店多行。
        """
        mno = str(m.merchant_no or "").strip()
        or_clauses: list[dict[str, Any]] = []
        if mno:
            or_clauses.append({"merchant_no": mno})
        if plat == "faka_16688" and m.agent_key:
            or_clauses.append({"agent_key": {"$regex": f"^{re.escape(m.agent_key)}$", "$options": "i"}})
        if not or_clauses:
            return
        match_q: dict[str, Any] = {
            "platform": plat,
            "agent_key": {"$ne": m.agent_key},
            "$or": or_clauses,
        }
        dups = list(self._dock_merchants.find(match_q, {"_id": 0}))
        if not dups:
            return
        for old_doc in dups:
            if old_doc.get("goods_synced_at"):
                stats_copy = {k: old_doc[k] for k in _DOCK_MERCHANT_SYNC_STATS_FIELDS if k in old_doc}
                if stats_copy:
                    self._dock_merchants.update_one(
                        {"platform": plat, "agent_key": m.agent_key, "goods_synced_at": {"$in": ["", None]}},
                        {"$set": stats_copy},
                    )
        self._dock_merchants.delete_many(match_q)

    def upsert_dock_merchants(
        self,
        merchants: list[DockMerchant],
        *,
        platform: str = "ldxp",
        mark_missing_square_inactive: bool = False,
    ) -> tuple[int, int]:
        """幂等写入货源广场商家名录（按 `platform + agent_key` 唯一）；仅更新名录字段，绝不覆盖商品统计摘要。"""
        if not merchants:
            return (0, 0)
        plat = self._normalize_dock_platform(platform, allow_all=False)
        try:
            deduped: dict[str, DockMerchant] = {}
            for m in merchants:
                item = m if m.platform == plat else m.model_copy(update={"platform": plat})
                deduped[item.agent_key] = item
            unique_merchants = list(deduped.values())
            ops = []
            for m in unique_merchants:
                full_doc = m.model_dump(mode="python")
                dir_doc = {k: v for k, v in full_doc.items() if k not in _DOCK_MERCHANT_SYNC_STATS_FIELDS}
                stats_doc = {k: full_doc[k] for k in _DOCK_MERCHANT_SYNC_STATS_FIELDS if k in full_doc}
                ops.append(
                    UpdateOne(
                        {"platform": plat, "agent_key": m.agent_key},
                        {"$set": dir_doc, "$setOnInsert": stats_doc},
                        upsert=True,
                    )
                )
            for start in range(0, len(ops), _BULK_BATCH_SIZE):
                self._dock_merchants.bulk_write(ops[start : start + _BULK_BATCH_SIZE], ordered=False)

            for m in unique_merchants:
                self._merge_merchant_placeholder_if_needed(plat, m)

            deactivated = 0
            if mark_missing_square_inactive:
                keep_keys = list(deduped.keys())
                res = self._dock_merchants.update_many(
                    {
                        "platform": plat,
                        "source": "square",
                        "in_square": True,
                        "agent_key": {"$nin": keep_keys},
                    },
                    {"$set": {"in_square": False}},
                )
                deactivated = int(res.modified_count)
            return (len(unique_merchants), deactivated)
        except (PyMongoError, ValueError) as exc:
            raise SupplyStoreError(f"MongoDB upsert_dock_merchants({plat}) failed: {exc}") from exc

    def ensure_dock_manual_merchants(
        self,
        agent_keys: list[str],
        *,
        platform: str = "ldxp",
        fetched_at: str = "",
        base_url: str = "",
    ) -> int:
        """确保人工补充的对接码商家存在名录记录（若已存在则保持原记录不被降级）。"""
        plat = self._normalize_dock_platform(platform, allow_all=False)
        cleaned = [str(k).strip() for k in agent_keys if str(k or "").strip()]
        if not cleaned:
            return 0
        default_base = "https://www.16688.com.cn" if plat == "faka_16688" else "https://wzyp.cn"
        base = (base_url or default_base).rstrip("/") or default_base
        try:
            ops = []
            for key in dict.fromkeys(cleaned):
                dock_url = (
                    f"{base}/merchant/source"
                    if plat == "faka_16688"
                    else f"{base}/merchant/my_parent/parent_goods?agent_key={key}"
                )
                m = DockMerchant(
                    platform=plat,
                    agent_key=key,
                    nickname=key,
                    dock_page_url=dock_url,
                    source="manual_agent_key",
                    in_square=False,
                    square_fetched_at=fetched_at,
                )
                doc = m.model_dump(mode="python")
                ops.append(
                    UpdateOne(
                        {"platform": plat, "agent_key": key},
                        {"$setOnInsert": doc},
                        upsert=True,
                    )
                )
            for start in range(0, len(ops), _BULK_BATCH_SIZE):
                self._dock_merchants.bulk_write(ops[start : start + _BULK_BATCH_SIZE], ordered=False)
            return len(ops)
        except (PyMongoError, ValueError) as exc:
            raise SupplyStoreError(f"MongoDB ensure_dock_manual_merchants({plat}) failed: {exc}") from exc

    def update_dock_merchant_goods_stats(
        self,
        agent_key: str,
        *,
        platform: str = "ldxp",
        **stats: Any,
    ) -> None:
        """回写单个供货商的商品拉取统计摘要、名片补充字段或最近错误信息。"""
        plat = self._normalize_dock_platform(platform, allow_all=False)
        key = str(agent_key or "").strip()
        if not key:
            raise ValueError("agent_key 不能为空")
        allowed_extra = (
            "nickname",
            "intro",
            "shop_url",
            "dock_page_url",
            "avatar",
            "merchant_no",
            "goods_count",
            "deposit_money",
            "sales_count",
            "agent_count",
            "new_agent_audit",
        )
        set_doc: dict[str, Any] = {}
        for k, v in stats.items():
            if k in _DOCK_MERCHANT_SYNC_STATS_FIELDS or k in allowed_extra:
                set_doc[k] = v
        if not set_doc:
            return
        defaults = DockMerchant(
            platform=plat,
            agent_key=key,
            source="manual_agent_key",
            in_square=False,
        ).model_dump(mode="python")
        insert_doc = {k: v for k, v in defaults.items() if k not in set_doc}
        try:
            update_spec: dict[str, Any] = {"$set": set_doc}
            if insert_doc:
                update_spec["$setOnInsert"] = insert_doc
            self._dock_merchants.update_one({"platform": plat, "agent_key": key}, update_spec, upsert=True)
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB update_dock_merchant_goods_stats({plat}, {key}) failed: {exc}") from exc

    def list_dock_merchants_for_sync(
        self,
        *,
        platform: str = "ldxp",
        include_empty: bool = False,
        skip_synced_within_hours: float = 0.0,
        only_agent_keys: Optional[list[str]] = None,
    ) -> list[DockMerchant]:
        """查询待拉取商品的供货商队列（支持增量断点跳过近期成功同步商家）。"""
        plat = self._normalize_dock_platform(platform, allow_all=False)
        extra_sources = ["square_search", "my_supply", "manual_agent_key", "discovered_shop"]
        clauses: list[dict[str, Any]] = [{"platform": plat}]
        wanted_keys = [str(k).strip() for k in (only_agent_keys or []) if str(k or "").strip()]
        if wanted_keys:
            clauses.append({"agent_key": {"$in": wanted_keys}})
        else:
            clauses.append({"$or": [{"in_square": True}, {"source": {"$in": extra_sources}}]})
            if not include_empty:
                clauses.append({"$or": [{"goods_count": {"$gt": 0}}, {"source": {"$in": extra_sources}}]})

        mongo_q: dict[str, Any] = {"$and": clauses} if len(clauses) > 1 else clauses[0]
        try:
            docs = list(
                self._dock_merchants.find(mongo_q, {"_id": 0})
                .sort([("is_top", -1), ("goods_count", -1), ("agent_key", 1)])
            )
            cutoff_dt: Optional[datetime] = None
            if float(skip_synced_within_hours or 0.0) > 0:
                cutoff_dt = datetime.now(timezone.utc) - timedelta(hours=float(skip_synced_within_hours))

            out: list[DockMerchant] = []
            for doc in docs:
                m = DockMerchant.model_validate(doc)
                if cutoff_dt is not None and m.goods_synced_at and not m.last_goods_error:
                    try:
                        synced_dt = datetime.fromisoformat(m.goods_synced_at.replace("Z", "+00:00"))
                        if synced_dt.tzinfo is None:
                            synced_dt = synced_dt.replace(tzinfo=timezone.utc)
                        if synced_dt >= cutoff_dt:
                            continue
                    except ValueError:
                        pass
                out.append(m)
            return out
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB list_dock_merchants_for_sync({plat}) failed: {exc}") from exc

    def query_dock_merchants(
        self,
        *,
        platform: str = "ldxp",
        q: Optional[str] = None,
        source: Optional[str] = None,
        only_with_goods: bool = False,
        only_synced: bool = False,
        sort: str = "min_cost_asc",
        page: int = 1,
        page_size: int = 30,
        max_page_size: int = 100,
    ) -> dict[str, Any]:
        """分页检索货源广场供货商目录（支持单平台或全平台汇总）。"""
        plat = self._normalize_dock_platform(platform, allow_all=True)
        safe_size = min(max(1, int(page_size)), max(1, int(max_page_size)))
        safe_page = max(1, int(page))
        clauses: list[dict[str, Any]] = []
        if plat:
            clauses.append({"platform": plat})
        src = (source or "").strip()
        if src in ("square", "square_search", "my_supply", "manual_agent_key", "discovered_shop"):
            clauses.append({"source": src})
        if only_with_goods:
            clauses.append({"$or": [{"goods_count": {"$gt": 0}}, {"fetched_goods_count": {"$gt": 0}}]})
        if only_synced:
            clauses.append({"goods_synced_at": {"$ne": ""}})

        mongo_q: dict[str, Any] = {"$and": clauses} if len(clauses) > 1 else (clauses[0] if clauses else {})
        apply_mongo_search_filter(mongo_q, q, DOCK_MERCHANT_SEARCH_FIELDS)

        try:
            total = int(self._dock_merchants.count_documents(mongo_q))
            total_pages = max(1, math.ceil(total / safe_size)) if total > 0 else 1
            safe_page = min(safe_page, total_pages) if total > 0 else 1
            skip = (safe_page - 1) * safe_size

            if total == 0:
                docs: list[dict[str, Any]] = []
            elif sort == "min_cost_asc":
                pipeline = [
                    {"$match": mongo_q},
                    {"$addFields": {"_pmiss": {"$cond": [{"$in": [{"$type": "$min_cost_price"}, ["double", "int", "long", "decimal"]]}, 0, 1]}}},
                    {"$sort": {"_pmiss": 1, "min_cost_price": 1, "goods_count": -1, "agent_key": 1}},
                    {"$skip": skip},
                    {"$limit": safe_size},
                    {"$project": {"_id": 0, "_pmiss": 0}},
                ]
                docs = list(self._dock_merchants.aggregate(pipeline, allowDiskUse=True))
            else:
                sort_map = {
                    "in_stock_desc": [("in_stock_goods_count", -1), ("goods_count", -1), ("agent_key", 1)],
                    "square_default": [("is_top", -1), ("square_refresh_time", -1), ("goods_count", -1), ("agent_key", 1)],
                    "synced_desc": [("goods_synced_at", -1), ("goods_count", -1), ("agent_key", 1)],
                    "goods_desc": [("goods_count", -1), ("fetched_goods_count", -1), ("agent_key", 1)],
                }
                sort_spec = sort_map.get(sort, sort_map["goods_desc"])
                docs = list(self._dock_merchants.find(mongo_q, {"_id": 0}).sort(sort_spec).skip(skip).limit(safe_size))

            return {
                "items": [DockMerchant.model_validate(d) for d in docs],
                "total": total,
                "page": safe_page,
                "page_size": safe_size,
                "total_pages": total_pages,
            }
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB query_dock_merchants({platform}) failed: {exc}") from exc

    def query_dock_offers(
        self,
        *,
        platform: str = "ldxp",
        q: Optional[str] = None,
        agent_key: Optional[str] = None,
        goods_type: Optional[str] = None,
        category: Optional[str] = None,
        in_stock_only: bool = False,
        unconnected_only: bool = False,
        max_cost: Optional[float] = None,
        min_margin_pct: Optional[float] = None,
        sort: str = "cost_asc",
        page: int = 1,
        page_size: int = 30,
        max_page_size: int = 100,
    ) -> dict[str, Any]:
        """分页检索可对接货源广场商品（支持按平台、商家、类型、成本、毛利率与未对接状态筛选）。"""
        plat = self._normalize_dock_platform(platform, allow_all=True)
        safe_size = min(max(1, int(page_size)), max(1, int(max_page_size)))
        safe_page = max(1, int(page))
        src_filter: Any = plat if plat else {"$in": sorted(FAKA_DOCK_ORIGIN_PLATFORMS)}
        clauses: list[dict[str, Any]] = [{"source_id": src_filter, "active": True}]
        if agent_key and agent_key.strip():
            ak = agent_key.strip()
            clauses.append({"$or": [{"specs.agent_key": ak}, {"specs.merchant_no": ak}]})
        if goods_type and goods_type.strip():
            clauses.append({"specs.goods_type": goods_type.strip().lower()})
        if category and category.strip():
            clauses.append({"category": category.strip()})
        if in_stock_only:
            clauses.append({"in_stock": True})
        if unconnected_only:
            clauses.append({"specs.connected": {"$ne": True}})
        if max_cost is not None:
            clauses.append({"price": {"$type": ["double", "int", "long", "decimal"], "$lte": float(max_cost)}})
        if min_margin_pct is not None:
            clauses.append({"specs.margin_pct": {"$type": ["double", "int", "long", "decimal"], "$gte": float(min_margin_pct)}})

        mongo_q: dict[str, Any] = {"$and": clauses} if len(clauses) > 1 else clauses[0]
        apply_mongo_search_filter(mongo_q, q, DOCK_OFFER_SEARCH_FIELDS)

        try:
            total = int(self._offers.count_documents(mongo_q))
            total_pages = max(1, math.ceil(total / safe_size)) if total > 0 else 1
            safe_page = min(safe_page, total_pages) if total > 0 else 1
            skip = (safe_page - 1) * safe_size

            if total == 0:
                docs: list[dict[str, Any]] = []
            elif sort in ("cost_asc", "cost_desc"):
                pdir = 1 if sort == "cost_asc" else -1
                pipeline = [
                    {"$match": mongo_q},
                    {"$addFields": {"_pmiss": {"$cond": [{"$in": [{"$type": "$price"}, ["double", "int", "long", "decimal"]]}, 0, 1]}}},
                    {"$sort": {"_pmiss": 1, "price": pdir, "stock_count": -1, "external_id": 1}},
                    {"$skip": skip},
                    {"$limit": safe_size},
                    {"$project": {"_id": 0, "_pmiss": 0}},
                ]
                docs = list(self._offers.aggregate(pipeline, allowDiskUse=True))
            elif sort in ("margin_desc", "profit_desc"):
                field_name = "$specs.margin_pct" if sort == "margin_desc" else "$specs.profit_gap"
                sort_field = "specs.margin_pct" if sort == "margin_desc" else "specs.profit_gap"
                pipeline = [
                    {"$match": mongo_q},
                    {"$addFields": {"_mmiss": {"$cond": [{"$in": [{"$type": field_name}, ["double", "int", "long", "decimal"]]}, 0, 1]}}},
                    {"$sort": {"_mmiss": 1, sort_field: -1, "price": 1, "external_id": 1}},
                    {"$skip": skip},
                    {"$limit": safe_size},
                    {"$project": {"_id": 0, "_mmiss": 0}},
                ]
                docs = list(self._offers.aggregate(pipeline, allowDiskUse=True))
            else:
                sort_map = {
                    "stock_desc": [("in_stock", -1), ("stock_count", -1), ("price", 1), ("external_id", 1)],
                    "latest": [("fetched_at", -1), ("external_id", 1)],
                }
                sort_spec = sort_map.get(sort, sort_map["latest"])
                docs = list(self._offers.find(mongo_q, {"_id": 0}).sort(sort_spec).skip(skip).limit(safe_size))

            return {
                "items": [SupplyOffer.model_validate(d) for d in docs],
                "total": total,
                "page": safe_page,
                "page_size": safe_size,
                "total_pages": total_pages,
            }
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB query_dock_offers({platform}) failed: {exc}") from exc

    def get_dock_square_summary(self, *, platform: str = "ldxp") -> dict[str, Any]:
        """统计指定平台（或全平台汇总）的供货商池与直拉商品池健康概览。"""
        plat = self._normalize_dock_platform(platform, allow_all=True)
        m_base: dict[str, Any] = {"platform": plat} if plat else {}
        src_filter: Any = plat if plat else {"$in": sorted(FAKA_DOCK_ORIGIN_PLATFORMS)}
        try:
            merchants_total = int(self._dock_merchants.count_documents(m_base))
            merchants_in_square = int(self._dock_merchants.count_documents({**m_base, "in_square": True}))
            merchants_manual = int(self._dock_merchants.count_documents({**m_base, "source": "manual_agent_key"}))
            merchants_discovered = int(self._dock_merchants.count_documents({**m_base, "source": "discovered_shop"}))
            merchants_with_goods = int(
                self._dock_merchants.count_documents({**m_base, "$or": [{"goods_count": {"$gt": 0}}, {"fetched_goods_count": {"$gt": 0}}]})
            )
            merchants_synced = int(self._dock_merchants.count_documents({**m_base, "goods_synced_at": {"$ne": ""}}))
            merchants_failed = int(self._dock_merchants.count_documents({**m_base, "last_goods_error": {"$ne": ""}}))

            latest_sq = list(
                self._dock_merchants.find({**m_base, "square_fetched_at": {"$ne": ""}}, {"_id": 0, "square_fetched_at": 1})
                .sort([("square_fetched_at", -1)])
                .limit(1)
            )
            latest_gs = list(
                self._dock_merchants.find({**m_base, "goods_synced_at": {"$ne": ""}}, {"_id": 0, "goods_synced_at": 1})
                .sort([("goods_synced_at", -1)])
                .limit(1)
            )

            base_offer_q = {"source_id": src_filter, "active": True}
            offers_total = int(self._offers.count_documents(base_offer_q))
            offers_in_stock = int(self._offers.count_documents({**base_offer_q, "in_stock": True}))
            offers_connected = int(self._offers.count_documents({**base_offer_q, "specs.connected": True}))
            by_gt_rows = list(
                self._offers.aggregate([
                    {"$match": base_offer_q},
                    {"$group": {"_id": "$specs.goods_type", "count": {"$sum": 1}}},
                ])
            )
            by_goods_type = {str(r.get("_id") or "other"): int(r.get("count") or 0) for r in by_gt_rows}
            return {
                "merchants_total": merchants_total,
                "merchants_in_square": merchants_in_square,
                "merchants_manual": merchants_manual,
                "merchants_discovered": merchants_discovered,
                "merchants_with_goods": merchants_with_goods,
                "merchants_synced": merchants_synced,
                "merchants_failed": merchants_failed,
                "offers_total": offers_total,
                "offers_in_stock": offers_in_stock,
                "offers_connected": offers_connected,
                "offers_unconnected": max(0, offers_total - offers_connected),
                "by_goods_type": by_goods_type,
                "last_merchant_sync_at": str(latest_sq[0].get("square_fetched_at") or "") if latest_sq else "",
                "last_goods_sync_at": str(latest_gs[0].get("goods_synced_at") or "") if latest_gs else "",
            }
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB get_dock_square_summary({platform}) failed: {exc}") from exc

    def deactivate_stale_dock_merchant_offers(
        self,
        agent_key: str,
        keep_external_ids: Sequence[str],
        *,
        platform: str = "ldxp",
        merchant_no: str = "",
    ) -> int:
        """精准下线单个供货商的历史失效商品，绝不连坐未本次拉取的其他商家。"""
        plat = self._normalize_dock_platform(platform, allow_all=False)
        clean_key = str(agent_key or "").strip()
        clean_mno = str(merchant_no or "").strip()
        if not clean_key and not clean_mno:
            return 0
        keep_ids = [str(x).strip() for x in keep_external_ids if str(x or "").strip()]
        filt: dict[str, Any] = {"source_id": plat, "active": True}
        if clean_mno and clean_key and clean_mno != clean_key:
            filt["$or"] = [{"specs.merchant_no": clean_mno}, {"specs.agent_key": clean_key}]
        elif clean_mno:
            filt["specs.merchant_no"] = clean_mno
        else:
            filt["specs.agent_key"] = clean_key
        if keep_ids:
            filt["external_id"] = {"$nin": keep_ids}
        try:
            res = self._offers.update_many(filt, {"$set": {"active": False}})
            return int(res.modified_count)
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB deactivate_stale_dock_merchant_offers({plat}, {clean_mno or clean_key}) failed: {exc}") from exc

    def iter_dock_offer_shop_rows(self, *, platform: str = "ldxp") -> list[dict[str, Any]]:
        """读取宽泛比价库中指定平台的商品线索行（仅投影汇总店铺网址所需最小字段）。"""
        plat = self._normalize_dock_platform(platform, allow_all=False)
        try:
            return list(
                self._offers.find(
                    {"origin_platform": plat, "source_id": {"$ne": plat}},
                    {
                        "_id": 0,
                        "source_id": 1,
                        "url": 1,
                        "shop_name": 1,
                        "specs.shop_profile": 1,
                        "specs.platform": 1,
                        "specs.shop_url": 1,
                        "specs.shop_code": 1,
                        "specs.shop_slug": 1,
                        "specs.shop_token": 1,
                        "specs.source_id": 1,
                    },
                )
            )
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB iter_dock_offer_shop_rows({plat}) failed: {exc}") from exc

    def iter_dock_merchant_shop_rows(self, *, platform: str = "ldxp") -> list[dict[str, Any]]:
        """读取指定平台的供货商名录行（仅投影对接码与店铺链接关联所需字段）。"""
        plat = self._normalize_dock_platform(platform, allow_all=False)
        try:
            return list(
                self._dock_merchants.find(
                    {"platform": plat},
                    {
                        "_id": 0,
                        "platform": 1,
                        "agent_key": 1,
                        "merchant_no": 1,
                        "nickname": 1,
                        "shop_url": 1,
                        "in_square": 1,
                        "source": 1,
                    },
                )
            )
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB iter_dock_merchant_shop_rows({plat}) failed: {exc}") from exc

    def upsert_dock_shop_seeds(
        self,
        seeds: Sequence[DockShop],
        *,
        platform: str = "ldxp",
    ) -> int:
        """批量 upsert 指定平台全网店铺线索，严禁覆盖已拉回的官方简介、状态或同步时间。"""
        if not seeds:
            return 0
        plat = self._normalize_dock_platform(platform, allow_all=False)
        seed_fields = {
            "platform",
            "shop_slug_key",
            "shop_slug",
            "shop_url",
            "in_square",
            "discovered_sources",
            "wide_shop_names",
            "wide_offer_count",
            "seed_updated_at",
        }
        try:
            deduped: dict[str, DockShop] = {}
            for s in seeds:
                item = s if s.platform == plat else s.model_copy(update={"platform": plat})
                deduped[item.shop_slug_key] = item
            existing_rows = {
                str(d.get("shop_slug_key") or ""): d
                for d in self._dock_shops.find(
                    {"platform": plat, "shop_slug_key": {"$in": list(deduped.keys())}},
                    {"_id": 0, "shop_slug_key": 1, "nickname": 1, "agent_key": 1, "sample_goods_no": 1},
                )
            }
            ops = []
            for seed in deduped.values():
                doc = seed.model_dump(mode="python")
                prev = existing_rows.get(seed.shop_slug_key) or {}
                set_doc = {k: doc[k] for k in seed_fields if k in doc}
                if doc.get("agent_key") and (doc.get("in_square") or not prev.get("agent_key")):
                    set_doc["agent_key"] = doc["agent_key"]
                    set_doc["agent_key_source"] = doc.get("agent_key_source") or "square"
                if doc.get("sample_goods_no") and not prev.get("sample_goods_no"):
                    set_doc["sample_goods_no"] = doc["sample_goods_no"]
                if doc.get("nickname") and not str(prev.get("nickname") or "").strip():
                    set_doc["nickname"] = doc["nickname"]
                insert_doc = {k: v for k, v in doc.items() if k not in set_doc}
                ops.append(
                    UpdateOne(
                        {"platform": plat, "shop_slug_key": seed.shop_slug_key},
                        {"$set": set_doc, "$setOnInsert": insert_doc},
                        upsert=True,
                    )
                )
            for start in range(0, len(ops), _BULK_BATCH_SIZE):
                self._dock_shops.bulk_write(ops[start : start + _BULK_BATCH_SIZE], ordered=False)
            return len(ops)
        except (PyMongoError, ValueError) as exc:
            raise SupplyStoreError(f"MongoDB upsert_dock_shop_seeds({plat}) failed: {exc}") from exc

    def update_dock_shop_info(
        self,
        shop_slug_key: str,
        *,
        platform: str = "ldxp",
        **fields: Any,
    ) -> None:
        """白名单回写公开店铺档案或最近错误信息。"""
        plat = self._normalize_dock_platform(platform, allow_all=False)
        key = str(shop_slug_key or "").strip().lower()
        if not key:
            raise ValueError("shop_slug_key 不能为空")
        set_doc: dict[str, Any] = {}
        for k, v in fields.items():
            if k in _DOCK_SHOP_INFO_FIELDS:
                set_doc[k] = v
        if not set_doc:
            return
        defaults = DockShop(platform=plat, shop_slug_key=key).model_dump(mode="python")
        insert_doc = {k: v for k, v in defaults.items() if k not in set_doc}
        try:
            update_spec: dict[str, Any] = {"$set": set_doc}
            if insert_doc:
                update_spec["$setOnInsert"] = insert_doc
            self._dock_shops.update_one({"platform": plat, "shop_slug_key": key}, update_spec, upsert=True)
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB update_dock_shop_info({plat}, {key}) failed: {exc}") from exc

    def merge_dock_shop_alias_into_canonical(
        self,
        alias_slug_key: str,
        canonical_slug_key: str,
        *,
        platform: str = "faka_16688",
        info_fields: Mapping[str, Any],
    ) -> None:
        """将通过店铺别名种子发现的店铺记录合并到官方主 `shop_no` 记录中并清理别名重复行。"""
        plat = self._normalize_dock_platform(platform, allow_all=False)
        alias_k = str(alias_slug_key or "").strip().lower()
        canon_k = str(canonical_slug_key or "").strip().lower()
        if not alias_k or not canon_k or alias_k == canon_k:
            if canon_k:
                self.update_dock_shop_info(canon_k, platform=plat, **dict(info_fields))
            return
        try:
            alias_doc = self._dock_shops.find_one({"platform": plat, "shop_slug_key": alias_k}, {"_id": 0})
            canon_doc = self._dock_shops.find_one({"platform": plat, "shop_slug_key": canon_k}, {"_id": 0})
            if isinstance(alias_doc, dict):
                base_canon = DockShop.model_validate(canon_doc) if isinstance(canon_doc, dict) else DockShop(platform=plat, shop_slug_key=canon_k)
                a_shop = DockShop.model_validate(alias_doc)
                merged_sources = list(dict.fromkeys([*(base_canon.discovered_sources or []), *(a_shop.discovered_sources or [])]))
                merged_wide_names = list(dict.fromkeys([*(base_canon.wide_shop_names or []), *(a_shop.wide_shop_names or [])]))[:10]
                merged_wide_cnt = int(base_canon.wide_offer_count or 0) + int(a_shop.wide_offer_count or 0)
                merged_in_sq = bool(base_canon.in_square or a_shop.in_square)
                merged_ak = base_canon.agent_key or a_shop.agent_key
                merged_ak_src = base_canon.agent_key_source or a_shop.agent_key_source
                merged_ak_ver = base_canon.agent_key_verified if base_canon.agent_key_verified is not None else a_shop.agent_key_verified
                merged_goods_no = base_canon.sample_goods_no or a_shop.sample_goods_no
                merged_seed_at = max(base_canon.seed_updated_at or "", a_shop.seed_updated_at or "")

                full_doc = base_canon.model_dump(mode="python")
                for k, v in info_fields.items():
                    if k in _DOCK_SHOP_INFO_FIELDS:
                        full_doc[k] = v
                full_doc.update({
                    "platform": plat,
                    "shop_slug_key": canon_k,
                    "discovered_sources": merged_sources,
                    "wide_shop_names": merged_wide_names,
                    "wide_offer_count": merged_wide_cnt,
                    "in_square": merged_in_sq,
                    "agent_key": merged_ak,
                    "agent_key_source": merged_ak_src,
                    "agent_key_verified": merged_ak_ver,
                    "sample_goods_no": merged_goods_no,
                    "seed_updated_at": merged_seed_at,
                })
                validated = DockShop.model_validate(full_doc).model_dump(mode="python")
                self._dock_shops.replace_one({"platform": plat, "shop_slug_key": canon_k}, validated, upsert=True)
                self._dock_shops.delete_one({"platform": plat, "shop_slug_key": alias_k})
            else:
                self.update_dock_shop_info(canon_k, platform=plat, **dict(info_fields))
        except (PyMongoError, ValueError) as exc:
            raise SupplyStoreError(f"MongoDB merge_dock_shop_alias_into_canonical({plat}, {alias_k}->{canon_k}) failed: {exc}") from exc

    def list_dock_shops_for_llm_extract(self, *, platform: str = "ldxp") -> list[DockShop]:
        """查询尚缺对接码且存在店名或公告文本的店铺，供低档大模型批量提码。"""
        plat = self._normalize_dock_platform(platform, allow_all=False)
        mongo_q: dict[str, Any] = {
            "platform": plat,
            "agent_key": "",
            "$or": [
                {"nickname": {"$ne": ""}},
                {"description": {"$ne": ""}},
                {"link_buttons.0": {"$exists": True}},
                {"wide_shop_names.0": {"$exists": True}},
            ],
        }
        try:
            docs = list(self._dock_shops.find(mongo_q, {"_id": 0}))
            shops = [DockShop.model_validate(d) for d in docs]
            shops.sort(key=lambda s: (-int(s.wide_offer_count or 0), s.shop_slug_key))
            return shops
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB list_dock_shops_for_llm_extract({plat}) failed: {exc}") from exc

    def ensure_dock_discovered_merchants(
        self,
        shops: Sequence[DockShop],
        *,
        platform: str = "ldxp",
        fetched_at: str = "",
        base_url: str = "",
    ) -> int:
        """将从全网店铺提取出的对接码安全汇入商家目录（仅 $setOnInsert，绝不覆盖广场/手工商家）。"""
        plat = self._normalize_dock_platform(platform, allow_all=False)
        default_base = "https://www.16688.com.cn" if plat == "faka_16688" else "https://wzyp.cn"
        base = (base_url or default_base).rstrip("/") or default_base
        by_key: dict[str, DockShop] = {}
        for sh in shops:
            ak = str(sh.agent_key or "").strip()
            if not ak:
                continue
            prev = by_key.get(ak)
            if prev is None or int(sh.wide_offer_count or 0) > int(prev.wide_offer_count or 0):
                by_key[ak] = sh
        if not by_key:
            return 0
        try:
            ops = []
            for ak, sh in by_key.items():
                nick = sh.nickname or (sh.wide_shop_names[0] if sh.wide_shop_names else ak)
                dock_url = (
                    f"{base}/merchant/source/merchant?merchant_no={sh.merchant_no}"
                    if (plat == "faka_16688" and sh.merchant_no)
                    else (f"{base}/merchant/source" if plat == "faka_16688" else f"{base}/merchant/my_parent/parent_goods?agent_key={ak}")
                )
                m = DockMerchant(
                    platform=plat,
                    agent_key=ak,
                    merchant_no=sh.merchant_no,
                    nickname=nick,
                    intro=(sh.description or "")[:600],
                    shop_url=sh.shop_url,
                    dock_page_url=dock_url,
                    avatar=sh.avatar,
                    deposit_money=sh.deposit_money,
                    contact_qq=sh.contact_qq,
                    contact_wechat=sh.contact_wechat,
                    source="discovered_shop",
                    in_square=False,
                    square_fetched_at=fetched_at,
                )
                doc = m.model_dump(mode="python")
                ops.append(
                    UpdateOne(
                        {"platform": plat, "agent_key": ak},
                        {"$setOnInsert": doc},
                        upsert=True,
                    )
                )
            for start in range(0, len(ops), _BULK_BATCH_SIZE):
                self._dock_merchants.bulk_write(ops[start : start + _BULK_BATCH_SIZE], ordered=False)
            for ak, sh in by_key.items():
                if sh.merchant_no and ak != sh.merchant_no:
                    self._merge_merchant_placeholder_if_needed(
                        plat,
                        DockMerchant(platform=plat, agent_key=ak, merchant_no=sh.merchant_no),
                    )
            return len(ops)
        except (PyMongoError, ValueError) as exc:
            raise SupplyStoreError(f"MongoDB ensure_dock_discovered_merchants({plat}) failed: {exc}") from exc

    def delete_unverified_dock_discovered_merchant(
        self,
        agent_key: str,
        *,
        platform: str = "faka_16688",
    ) -> int:
        """清理尚未关联真实 merchant_no 且未拉取商品的无效 `discovered_shop` 占位记录（严格保守不误删）。"""
        plat = self._normalize_dock_platform(platform, allow_all=False)
        clean_key = str(agent_key or "").strip()
        if not clean_key:
            return 0
        try:
            res = self._dock_merchants.delete_one({
                "platform": plat,
                "agent_key": clean_key,
                "source": "discovered_shop",
                "merchant_no": "",
                "fetched_goods_count": 0,
            })
            return int(res.deleted_count)
        except PyMongoError as exc:
            raise SupplyStoreError(
                f"MongoDB delete_unverified_dock_discovered_merchant({plat}, {clean_key}) failed: {exc}"
            ) from exc

    def list_dock_shops_for_sync(
        self,
        *,
        platform: str = "ldxp",
        only_without_agent_key: bool = False,
    ) -> list[DockShop]:
        """查询待拉取公开信息的店铺队列（缺对接码的非广场店优先、按宽泛商品数降序）。"""
        plat = self._normalize_dock_platform(platform, allow_all=False)
        mongo_q: dict[str, Any] = {"platform": plat}
        if only_without_agent_key:
            mongo_q["agent_key"] = ""
        try:
            docs = list(self._dock_shops.find(mongo_q, {"_id": 0}))
            shops = [DockShop.model_validate(d) for d in docs]
            shops.sort(key=lambda s: (0 if not s.agent_key else 1, -int(s.wide_offer_count or 0), s.shop_slug_key))
            return shops
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB list_dock_shops_for_sync({plat}) failed: {exc}") from exc

    def query_dock_shops(
        self,
        *,
        platform: str = "ldxp",
        q: Optional[str] = None,
        filter_mode: str = "",
        shop_status: str = "",
        sort: str = "wide_offers_desc",
        page: int = 1,
        page_size: int = 30,
        max_page_size: int = 100,
    ) -> dict[str, Any]:
        """分页检索全网店铺档案（支持按平台、店名/公告/网址/对接码及缺码状态筛选）。"""
        plat = self._normalize_dock_platform(platform, allow_all=True)
        safe_size = min(max(1, int(page_size)), max(1, int(max_page_size)))
        safe_page = max(1, int(page))
        clauses: list[dict[str, Any]] = []
        if plat:
            clauses.append({"platform": plat})
        fm = (filter_mode or "").strip()
        if fm == "missing_agent_key":
            clauses.append({"agent_key": ""})
        elif fm == "has_agent_key":
            clauses.append({"agent_key": {"$ne": ""}})
        elif fm == "non_square":
            clauses.append({"in_square": False})
        elif fm == "in_square":
            clauses.append({"in_square": True})

        st = (shop_status or "").strip().lower()
        if st in ("pending", "active", "not_found", "closed", "waf_blocked"):
            clauses.append({"shop_status": st})

        mongo_q: dict[str, Any] = {"$and": clauses} if len(clauses) > 1 else (clauses[0] if clauses else {})
        apply_mongo_search_filter(mongo_q, q, DOCK_SHOP_SEARCH_FIELDS)

        sort_map = {
            "sell_desc": [("sell_count", -1), ("wide_offer_count", -1), ("shop_slug_key", 1)],
            "deposit_desc": [("deposit_money", -1), ("sell_count", -1), ("shop_slug_key", 1)],
            "goods_desc": [("goods_count", -1), ("wide_offer_count", -1), ("shop_slug_key", 1)],
            "synced_desc": [("info_synced_at", -1), ("wide_offer_count", -1), ("shop_slug_key", 1)],
            "wide_offers_desc": [("wide_offer_count", -1), ("sell_count", -1), ("shop_slug_key", 1)],
        }
        sort_spec = sort_map.get(sort, sort_map["wide_offers_desc"])

        try:
            total = int(self._dock_shops.count_documents(mongo_q))
            total_pages = max(1, math.ceil(total / safe_size)) if total > 0 else 1
            safe_page = min(safe_page, total_pages) if total > 0 else 1
            skip = (safe_page - 1) * safe_size
            docs = (
                list(self._dock_shops.find(mongo_q, {"_id": 0}).sort(sort_spec).skip(skip).limit(safe_size))
                if total > 0
                else []
            )
            return {
                "items": [DockShop.model_validate(d) for d in docs],
                "total": total,
                "page": safe_page,
                "page_size": safe_size,
                "total_pages": total_pages,
            }
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB query_dock_shops({platform}) failed: {exc}") from exc

    def get_dock_shops_summary(self, *, platform: str = "ldxp") -> dict[str, Any]:
        """统计指定平台（或全平台汇总）的全网店铺档案健康概览。"""
        plat = self._normalize_dock_platform(platform, allow_all=True)
        base_q: dict[str, Any] = {"platform": plat} if plat else {}
        try:
            shops_total = int(self._dock_shops.count_documents(base_q))
            shops_in_square = int(self._dock_shops.count_documents({**base_q, "in_square": True}))
            shops_with_agent_key = int(self._dock_shops.count_documents({**base_q, "agent_key": {"$ne": ""}}))
            shops_synced = int(self._dock_shops.count_documents({**base_q, "info_synced_at": {"$ne": ""}}))
            shops_active = int(self._dock_shops.count_documents({**base_q, "shop_status": "active"}))
            shops_not_found = int(self._dock_shops.count_documents({**base_q, "shop_status": "not_found"}))
            shops_closed = int(self._dock_shops.count_documents({**base_q, "shop_status": "closed"}))
            shops_waf_blocked = int(self._dock_shops.count_documents({**base_q, "shop_status": "waf_blocked"}))
            shops_failed = int(
                self._dock_shops.count_documents(
                    {
                        **base_q,
                        "last_info_error": {"$ne": ""},
                        "shop_status": {"$nin": ["not_found", "closed", "waf_blocked"]},
                    }
                )
            )
            shops_with_description = int(self._dock_shops.count_documents({**base_q, "description": {"$ne": ""}}))
            shops_llm_extracted = int(self._dock_shops.count_documents({**base_q, "llm_extracted_at": {"$ne": ""}}))
            shops_agent_key_from_llm = int(
                self._dock_shops.count_documents({**base_q, "agent_key": {"$ne": ""}, "agent_key_source": "llm"})
            )
            latest_row = list(
                self._dock_shops.find({**base_q, "info_synced_at": {"$ne": ""}}, {"_id": 0, "info_synced_at": 1})
                .sort([("info_synced_at", -1)])
                .limit(1)
            )
            return {
                "shops_total": shops_total,
                "shops_in_square": shops_in_square,
                "shops_non_square": max(0, shops_total - shops_in_square),
                "shops_with_agent_key": shops_with_agent_key,
                "shops_without_agent_key": max(0, shops_total - shops_with_agent_key),
                "shops_synced": shops_synced,
                "shops_active": shops_active,
                "shops_not_found": shops_not_found,
                "shops_closed": shops_closed,
                "shops_waf_blocked": shops_waf_blocked,
                "shops_failed": shops_failed,
                "shops_with_description": shops_with_description,
                "shops_llm_extracted": shops_llm_extracted,
                "shops_agent_key_from_llm": shops_agent_key_from_llm,
                "last_shop_sync_at": str(latest_row[0].get("info_synced_at") or "") if latest_row else "",
            }
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB get_dock_shops_summary({platform}) failed: {exc}") from exc

    def migrate_legacy_ldxp_collections(self, *, drop_legacy: bool = False) -> dict[str, Any]:
        """
        将旧版 `supply_ldxp_merchants` / `supply_ldxp_shops` 幂等迁移至统一标准集合
        `supply_dock_merchants` / `supply_dock_shops`（补充 `platform="ldxp"`）；
        仅在 100% 数量与主键校验一致后，才在 `drop_legacy=True` 时删除旧集合。
        """
        self.ensure_indexes()
        existing_names = set(self._db.list_collection_names())
        res: dict[str, Any] = {
            "legacy_merchants_count": 0,
            "legacy_shops_count": 0,
            "migrated_merchants_ops": 0,
            "migrated_shops_ops": 0,
            "new_ldxp_merchants_count": int(self._dock_merchants.count_documents({"platform": "ldxp"})),
            "new_ldxp_shops_count": int(self._dock_shops.count_documents({"platform": "ldxp"})),
            "parity_ok": True,
            "dropped_legacy_merchants": False,
            "dropped_legacy_shops": False,
        }

        if self._dock_merchants.name != LEGACY_LDXP_MERCHANTS_COLLECTION and LEGACY_LDXP_MERCHANTS_COLLECTION in existing_names:
            old_m_coll = self._db[LEGACY_LDXP_MERCHANTS_COLLECTION]
            old_m_docs = list(old_m_coll.find({}, {"_id": 0}))
            res["legacy_merchants_count"] = len(old_m_docs)
            m_ops = []
            expected_ak: set[str] = set()
            for raw in old_m_docs:
                doc = DockMerchant.model_validate({**raw, "platform": "ldxp"}).model_dump(mode="python")
                ak = doc["agent_key"]
                expected_ak.add(ak)
                m_ops.append(
                    UpdateOne(
                        {"platform": "ldxp", "agent_key": ak},
                        {"$setOnInsert": doc},
                        upsert=True,
                    )
                )
            for start in range(0, len(m_ops), _BULK_BATCH_SIZE):
                self._dock_merchants.bulk_write(m_ops[start : start + _BULK_BATCH_SIZE], ordered=False)
            res["migrated_merchants_ops"] = len(m_ops)
            new_ak = {
                str(d.get("agent_key") or "")
                for d in self._dock_merchants.find({"platform": "ldxp"}, {"_id": 0, "agent_key": 1})
            }
            if not expected_ak.issubset(new_ak):
                res["parity_ok"] = False
            elif drop_legacy:
                self._db.drop_collection(LEGACY_LDXP_MERCHANTS_COLLECTION)
                res["dropped_legacy_merchants"] = True

        if self._dock_shops.name != LEGACY_LDXP_SHOPS_COLLECTION and LEGACY_LDXP_SHOPS_COLLECTION in existing_names:
            old_s_coll = self._db[LEGACY_LDXP_SHOPS_COLLECTION]
            old_s_docs = list(old_s_coll.find({}, {"_id": 0}))
            res["legacy_shops_count"] = len(old_s_docs)
            s_ops = []
            expected_sk: set[str] = set()
            for raw in old_s_docs:
                doc = DockShop.model_validate({**raw, "platform": "ldxp"}).model_dump(mode="python")
                sk = doc["shop_slug_key"]
                expected_sk.add(sk)
                s_ops.append(
                    UpdateOne(
                        {"platform": "ldxp", "shop_slug_key": sk},
                        {"$setOnInsert": doc},
                        upsert=True,
                    )
                )
            for start in range(0, len(s_ops), _BULK_BATCH_SIZE):
                self._dock_shops.bulk_write(s_ops[start : start + _BULK_BATCH_SIZE], ordered=False)
            res["migrated_shops_ops"] = len(s_ops)
            new_sk = {
                str(d.get("shop_slug_key") or "")
                for d in self._dock_shops.find({"platform": "ldxp"}, {"_id": 0, "shop_slug_key": 1})
            }
            if not expected_sk.issubset(new_sk):
                res["parity_ok"] = False
            elif drop_legacy:
                self._db.drop_collection(LEGACY_LDXP_SHOPS_COLLECTION)
                res["dropped_legacy_shops"] = True

        res["new_ldxp_merchants_count"] = int(self._dock_merchants.count_documents({"platform": "ldxp"}))
        res["new_ldxp_shops_count"] = int(self._dock_shops.count_documents({"platform": "ldxp"}))
        return res

    # --- 以下保留既有 `*_ldxp_*` 方法名作为向后兼容委派入口 ---

    def upsert_ldxp_merchants(
        self,
        merchants: list[LdxpMerchant],
        *,
        mark_missing_square_inactive: bool = False,
    ) -> tuple[int, int]:
        return self.upsert_dock_merchants(
            merchants,
            platform="ldxp",
            mark_missing_square_inactive=mark_missing_square_inactive,
        )

    def ensure_ldxp_manual_merchants(
        self,
        agent_keys: list[str],
        *,
        fetched_at: str = "",
        base_url: str = "https://wzyp.cn",
    ) -> int:
        return self.ensure_dock_manual_merchants(
            agent_keys,
            platform="ldxp",
            fetched_at=fetched_at,
            base_url=base_url,
        )

    def update_ldxp_merchant_goods_stats(self, agent_key: str, **stats: Any) -> None:
        self.update_dock_merchant_goods_stats(agent_key, platform="ldxp", **stats)

    def list_ldxp_merchants_for_sync(
        self,
        *,
        include_empty: bool = False,
        skip_synced_within_hours: float = 0.0,
        only_agent_keys: Optional[list[str]] = None,
    ) -> list[LdxpMerchant]:
        return self.list_dock_merchants_for_sync(
            platform="ldxp",
            include_empty=include_empty,
            skip_synced_within_hours=skip_synced_within_hours,
            only_agent_keys=only_agent_keys,
        )

    def query_ldxp_merchants(self, **kwargs: Any) -> dict[str, Any]:
        return self.query_dock_merchants(platform="ldxp", **kwargs)

    def query_ldxp_offers(self, **kwargs: Any) -> dict[str, Any]:
        return self.query_dock_offers(platform="ldxp", **kwargs)

    def get_ldxp_square_summary(self) -> dict[str, Any]:
        return self.get_dock_square_summary(platform="ldxp")

    def deactivate_stale_ldxp_merchant_offers(
        self,
        agent_key: str,
        keep_external_ids: Sequence[str],
    ) -> int:
        return self.deactivate_stale_dock_merchant_offers(agent_key, keep_external_ids, platform="ldxp")

    def iter_ldxp_offer_shop_rows(self) -> list[dict[str, Any]]:
        return self.iter_dock_offer_shop_rows(platform="ldxp")

    def iter_ldxp_merchant_shop_rows(self) -> list[dict[str, Any]]:
        return self.iter_dock_merchant_shop_rows(platform="ldxp")

    def upsert_ldxp_shop_seeds(self, seeds: Sequence[LdxpShop]) -> int:
        return self.upsert_dock_shop_seeds(seeds, platform="ldxp")

    def update_ldxp_shop_info(self, shop_slug_key: str, **fields: Any) -> None:
        self.update_dock_shop_info(shop_slug_key, platform="ldxp", **fields)

    def list_ldxp_shops_for_llm_extract(self) -> list[LdxpShop]:
        return self.list_dock_shops_for_llm_extract(platform="ldxp")

    def ensure_ldxp_discovered_merchants(
        self,
        shops: Sequence[LdxpShop],
        *,
        fetched_at: str = "",
        base_url: str = "https://wzyp.cn",
    ) -> int:
        return self.ensure_dock_discovered_merchants(
            shops,
            platform="ldxp",
            fetched_at=fetched_at,
            base_url=base_url,
        )

    def list_ldxp_shops_for_sync(self, *, only_without_agent_key: bool = False) -> list[LdxpShop]:
        return self.list_dock_shops_for_sync(platform="ldxp", only_without_agent_key=only_without_agent_key)

    def query_ldxp_shops(self, **kwargs: Any) -> dict[str, Any]:
        return self.query_dock_shops(platform="ldxp", **kwargs)

    def get_ldxp_shops_summary(self) -> dict[str, Any]:
        return self.get_dock_shops_summary(platform="ldxp")

    def clear_all_supply_data(self) -> dict[str, int]:
        """清空全套供给与清洗集合（绝不触碰前台独立的 products 商品库）。"""
        try:
            targets = {
                "supply_offers": self._offers,
                "supply_sources": self._sources,
                "supply_runs": self._runs,
                "supply_events": self._events,
                "supply_canonical_cache": self._canon_cache,
                "supply_classify_runs": self._classify_runs,
                "supply_dock_merchants": self._dock_merchants,
                "supply_dock_shops": self._dock_shops,
            }
            existing = set(self._db.list_collection_names())
            if LEGACY_LDXP_MERCHANTS_COLLECTION in existing and self._dock_merchants.name != LEGACY_LDXP_MERCHANTS_COLLECTION:
                targets[LEGACY_LDXP_MERCHANTS_COLLECTION] = self._db[LEGACY_LDXP_MERCHANTS_COLLECTION]
            if LEGACY_LDXP_SHOPS_COLLECTION in existing and self._dock_shops.name != LEGACY_LDXP_SHOPS_COLLECTION:
                targets[LEGACY_LDXP_SHOPS_COLLECTION] = self._db[LEGACY_LDXP_SHOPS_COLLECTION]
            deleted: dict[str, int] = {}
            for name, coll in targets.items():
                res = coll.delete_many({})
                deleted[name] = int(res.deleted_count)
            return deleted
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB clear_all_supply_data failed: {exc}") from exc

    def close(self) -> None:
        """显式关闭 MongoClient 连接池。"""
        self._client.close()
