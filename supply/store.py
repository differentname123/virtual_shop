# -*- coding: utf-8 -*-
"""Layer 1 MongoDB 仓储：管理 supply_offers / supply_sources / supply_runs（绝不触碰 gateway products）。"""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Optional
from urllib.parse import urlsplit, urlunsplit

from pymongo import MongoClient, ReplaceOne, UpdateMany, UpdateOne
from pymongo.errors import PyMongoError

from core.config_loader import get_config
from supply.canonicalizer import (
    CANON_FIELD_KEYS,
    apply_canonical_fields,
    build_group_l2_key,
    compute_canon_key,
)
from supply.origin import FAKA_DOCK_ORIGIN_PLATFORMS
from supply.schema import RunSummary, SourceStatusRecord, SupplyOffer

DEFAULT_MONGO_URI = "mongodb://127.0.0.1:27017"
DEFAULT_MONGO_DB = "virtual_shop"
SUPPLY_OFFERS_COLLECTION = "supply_offers"
SUPPLY_SOURCES_COLLECTION = "supply_sources"
SUPPLY_RUNS_COLLECTION = "supply_runs"
SUPPLY_EVENTS_COLLECTION = "supply_events"
SUPPLY_CANONICAL_CACHE_COLLECTION = "supply_canonical_cache"
SUPPLY_CLASSIFY_RUNS_COLLECTION = "supply_classify_runs"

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
            self._offers.create_index([("canon_listing_type", 1), ("active", 1)])
            self._offers.create_index([("group_l1", 1), ("active", 1)])
            self._offers.create_index([("group_l2", 1), ("active", 1)])
            self._offers.create_index([("canon_category", 1), ("canon_brand", 1), ("active", 1)])

            self._sources.create_index("source_id", unique=True)
            self._runs.create_index([("started_at", -1)])
            self._runs.create_index("created_at", expireAfterSeconds=_RUN_TTL_SECONDS)
            self._events.create_index("created_at", expireAfterSeconds=_EVENT_TTL_SECONDS)
            self._events.create_index([("created_at", -1), ("source_id", 1)])
            self._canon_cache.create_index("canon_key", unique=True)
            self._canon_cache.create_index([("group_l1", 1), ("canon_stage", 1)])
            self._classify_runs.create_index([("started_at", -1)])
            self._classify_runs.create_index("created_at", expireAfterSeconds=_RUN_TTL_SECONDS)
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
                {"_id": 0, "external_id": 1, "title": 1, "price": 1, "currency": 1, "in_stock": 1, "active": 1, "url": 1},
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

            ops = [
                ReplaceOne(
                    {"source_id": source_id, "external_id": offer.external_id},
                    offer.model_dump(mode="python"),
                    upsert=True,
                )
                for offer in enriched_offers
            ]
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
        canon_category: Optional[str] = None,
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
        if canon_category and canon_category.strip():
            query["canon_category"] = canon_category.strip()
        if in_stock_only:
            query["in_stock"] = True

        cleaned_q = (q or "").strip()[:100]
        if cleaned_q:
            tokens = [tok for tok in cleaned_q.split() if tok][:5]
            clauses = []
            for tok in tokens:
                rx = {"$regex": re.escape(tok), "$options": "i"}
                clauses.append({
                    "$or": [
                        {"title": rx},
                        {"summary": rx},
                        {"raw_category": rx},
                        {"external_id": rx},
                        {"shop_name": rx},
                        {"origin_domain": rx},
                        {"group_label": rx},
                        {"canon_brand": rx},
                    ]
                })
            if len(clauses) == 1:
                query.update(clauses[0])
            elif clauses:
                query["$and"] = clauses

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
            "in_stock": 1,
            "canon_key": 1,
            "canon_stage": 1,
            "canon_listing_type": 1,
            "group_l1": 1,
        }
        try:
            return list(self._offers.find(query, proj))
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB list_offers_for_canonicalize failed: {exc}") from exc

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
        """从持久化缓存表聚合当前已有的动态词表与频次（供 Stage 1 防污染复用并生长）。"""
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
            cats = [
                str(d["_id"]).strip()
                for d in self._canon_cache.aggregate([
                    {"$match": {"canon_category": {"$nin": ["", None, "unknown"]}}},
                    {"$group": {"_id": "$canon_category", "n": {"$sum": 1}}},
                    {"$sort": {"n": -1, "_id": 1}},
                    {"$limit": 60},
                ])
                if d.get("_id")
            ]
            forms = [
                str(d["_id"]).strip()
                for d in self._canon_cache.aggregate([
                    {"$match": {"canon_delivery_form": {"$nin": ["", None, "unknown"]}}},
                    {"$group": {"_id": "$canon_delivery_form", "n": {"$sum": 1}}},
                    {"$sort": {"n": -1, "_id": 1}},
                    {"$limit": 40},
                ])
                if d.get("_id")
            ]
            return {
                "product_lines": mature_lines,
                "product_line_counts": line_counts,
                "brands": mature_lines,
                "categories": cats,
                "delivery_forms": forms,
            }
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB get_stage1_taxonomy failed: {exc}") from exc

    def get_product_lines_summary(
        self,
        *,
        limit: int = 300,
        samples_per_line: int = 4,
    ) -> dict[str, list[str]]:
        """聚合全库全部主产品线及其白话样本，供 Stage 2A 全局自愈归并别名。"""
        safe_limit = min(max(10, int(limit)), 500)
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
            out: dict[str, list[str]] = {}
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
                out[pl] = uniq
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
                    patch: dict[str, Any] = {"canon_brand": new_line, "group_l1": new_line}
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
                        {"$set": {"canon_brand": new_line, "group_l1": new_line, "group_l2": build_group_l2_key(new_line, lbl)}},
                    )
                    for lbl in distinct_labels
                ]
                offer_ops.append(
                    UpdateMany(
                        {"group_l1": old_line, "group_label": {"$in": ["", None]}},
                        {"$set": {"canon_brand": new_line, "group_l1": new_line}},
                    )
                )
                for start in range(0, len(offer_ops), _BULK_BATCH_SIZE):
                    res = self._offers.bulk_write(offer_ops[start : start + _BULK_BATCH_SIZE], ordered=False)
                    touched += int(res.modified_count)
            return touched
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB merge_product_lines failed: {exc}") from exc

    def get_stage2_bucket_products(self, group_l1: str, *, limit: int = 300) -> list[str]:
        """从缓存表读取指定产品线下已建立的唯一标准商品名（供 Stage 2B 线内复用）。"""
        clean_g1 = str(group_l1 or "").strip()
        if not clean_g1:
            return []
        safe_limit = min(max(10, int(limit)), 500)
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

    def get_line_product_counts(self, group_l1: str, *, limit: int = 200) -> dict[str, int]:
        """读取同一产品线下所有已建立标准商品名的频次分布，供 Stage 3 终审自愈。"""
        clean_g1 = str(group_l1 or "").strip()
        if not clean_g1:
            return {}
        safe_limit = min(max(10, int(limit)), 400)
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

    def list_canonical_filter_options(self) -> dict[str, list[str]]:
        """读取全库当前活跃商品中动态生成的分类与交付形态清单，供工作台下拉框筛选。"""
        try:
            cats = [
                str(d["_id"]).strip()
                for d in self._offers.aggregate([
                    {"$match": {"active": True, "canon_category": {"$nin": ["", None]}}},
                    {"$group": {"_id": "$canon_category", "n": {"$sum": 1}}},
                    {"$sort": {"n": -1, "_id": 1}},
                    {"$limit": 80},
                ])
                if d.get("_id")
            ]
            forms = [
                str(d["_id"]).strip()
                for d in self._offers.aggregate([
                    {"$match": {"active": True, "canon_delivery_form": {"$nin": ["", None]}}},
                    {"$group": {"_id": "$canon_delivery_form", "n": {"$sum": 1}}},
                    {"$sort": {"n": -1, "_id": 1}},
                    {"$limit": 50},
                ])
                if d.get("_id")
            ]
            return {"categories": cats, "delivery_forms": forms}
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB list_canonical_filter_options failed: {exc}") from exc

    def get_canonical_stats(self) -> dict[str, Any]:
        """统计全库活跃商品两阶段清洗覆盖率、类别分布及 L1/L2 分组数量。"""
        try:
            total_active = int(self._offers.count_documents({"active": True}))
            active_tagged = int(self._offers.count_documents({"active": True, "canon_stage": 2}))
            stage1_only = int(self._offers.count_documents({"active": True, "canon_stage": 1}))
            by_cat_docs = list(
                self._offers.aggregate([
                    {"$match": {"active": True, "canon_stage": {"$in": [1, 2]}}},
                    {"$group": {"_id": "$canon_category", "count": {"$sum": 1}}},
                    {"$sort": {"count": -1, "_id": 1}},
                ])
            )
            by_type_docs = list(
                self._offers.aggregate([
                    {"$match": {"active": True, "canon_stage": {"$in": [1, 2]}}},
                    {"$group": {"_id": "$canon_listing_type", "count": {"$sum": 1}}},
                    {"$sort": {"count": -1, "_id": 1}},
                ])
            )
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
                "by_category": [{"category": d["_id"] or "unknown", "count": int(d["count"])} for d in by_cat_docs],
                "by_listing_type": [{"listing_type": d["_id"] or "unknown", "count": int(d["count"])} for d in by_type_docs],
            }
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB get_canonical_stats failed: {exc}") from exc

    def query_offer_groups(
        self,
        *,
        q: Optional[str] = None,
        category: Optional[str] = None,
        delivery_form: Optional[str] = None,
        level: str = "l2",
        in_stock_only: bool = False,
        sort: str = "count_desc",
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
        if category and category.strip():
            match_q["canon_category"] = category.strip()
        if delivery_form and delivery_form.strip():
            match_q["canon_delivery_form"] = delivery_form.strip()
        if in_stock_only:
            match_q["in_stock"] = True

        cleaned_q = (q or "").strip()[:100]
        if cleaned_q:
            clauses = []
            for tok in [t for t in cleaned_q.split() if t][:5]:
                rx = {"$regex": re.escape(tok), "$options": "i"}
                clauses.append({
                    "$or": [
                        {"group_label": rx},
                        {"canon_brand": rx},
                        {"canon_category": rx},
                        {"title": rx},
                        {"canon_tags": rx},
                    ]
                })
            if len(clauses) == 1:
                match_q.update(clauses[0])
            elif clauses:
                match_q["$and"] = clauses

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
                        "category": {"$first": "$canon_category"},
                        "brand": {"$first": "$canon_brand"},
                        "delivery_form": {"$first": "$canon_delivery_form"},
                        "tags": {"$first": "$canon_tags"},
                        "offer_count": {"$sum": 1},
                        "in_stock_count": {"$sum": {"$cond": [{"$eq": ["$in_stock", True]}, 1, 0]}},
                        "sources": {"$addToSet": "$source_id"},
                        "faka_dock_count": {"$sum": {"$cond": [{"$in": ["$origin_platform", faka_plats]}, 1, 0]}},
                        "min_cny": {"$min": {"$cond": [{"$and": [{"$eq": ["$currency", "CNY"]}, {"$gt": ["$price", 0]}]}, "$price", None]}},
                        "min_usd": {"$min": {"$cond": [{"$and": [{"$eq": ["$currency", "USD"]}, {"$gt": ["$price", 0]}]}, "$price", None]}},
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
                                    "canon_tags": "$canon_tags",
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
                        "_cny_miss": {"$cond": [{"$eq": ["$min_cny", None]}, 1, 0]},
                        "_usd_miss": {"$cond": [{"$eq": ["$min_usd", None]}, 1, 0]},
                    }
                },
                {
                    "$facet": {
                        "meta": [{"$count": "total"}],
                        "items": [
                            {"$sort": sort_spec},
                            {"$skip": skip},
                            {"$limit": safe_size},
                            {"$project": {"_cny_miss": 0, "_usd_miss": 0}},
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
                cat_s = str(g.get("category") or "unknown")
                br_s = str(g.get("brand") or "")
                df_s = str(g.get("delivery_form") or "unknown")
                if group_field == "group_l1":
                    lbl = br_s or g_key
                else:
                    lbl = str(g.get("group_label") or g_key)
                groups.append({
                    "group_key": g_key,
                    "group_field": group_field,
                    "group_l1": str(g.get("group_l1") or ""),
                    "group_label": lbl,
                    "category": cat_s,
                    "brand": br_s,
                    "delivery_form": df_s,
                    "tags": list(g.get("tags") or []),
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
            }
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
