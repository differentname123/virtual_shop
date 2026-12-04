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

from pymongo import MongoClient, ReplaceOne
from pymongo.errors import PyMongoError

from core.config_loader import get_config
from supply.schema import RunSummary, SourceStatusRecord, SupplyOffer

DEFAULT_MONGO_URI = "mongodb://127.0.0.1:27017"
DEFAULT_MONGO_DB = "virtual_shop"
SUPPLY_OFFERS_COLLECTION = "supply_offers"
SUPPLY_SOURCES_COLLECTION = "supply_sources"
SUPPLY_RUNS_COLLECTION = "supply_runs"
SUPPLY_EVENTS_COLLECTION = "supply_events"

_BULK_BATCH_SIZE = 500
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

            self._sources.create_index("source_id", unique=True)
            self._runs.create_index([("started_at", -1)])
            self._runs.create_index("created_at", expireAfterSeconds=_RUN_TTL_SECONDS)
            self._events.create_index("created_at", expireAfterSeconds=_EVENT_TTL_SECONDS)
            self._events.create_index([("created_at", -1), ("source_id", 1)])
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
                for offer in unique_offers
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

            events = compute_offer_events(source_id, old_docs, unique_offers, deactivated_docs)
            if events:
                self._events.insert_many(events, ordered=False)

            return (len(unique_offers), deactivated)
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
        in_stock_only: bool = False,
        sort: str = "price_asc",
        page: int = 1,
        page_size: int = 30,
    ) -> dict[str, Any]:
        """按关键词、来源、分类、真实平台、库存与真实原币种分组价格分页检索 supply_offers（供内部工作台使用）。"""
        safe_size = min(max(1, int(page_size)), _MAX_QUERY_PAGE_SIZE)
        safe_page = max(1, int(page))
        query: dict[str, Any] = {"active": True}
        if source_id and source_id.strip():
            query["source_id"] = source_id.strip()
        if category and category.strip():
            query["category"] = category.strip()
        if origin_platform and origin_platform.strip():
            query["origin_platform"] = origin_platform.strip()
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

    def close(self) -> None:
        """显式关闭 MongoClient 连接池。"""
        self._client.close()
