# -*- coding: utf-8 -*-
"""Layer 1 MongoDB 仓储：管理 supply_offers / supply_sources / supply_runs（绝不触碰 gateway products）。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Optional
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

_BULK_BATCH_SIZE = 500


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
            self._offers.create_index([("category", 1), ("active", 1)])
            self._offers.create_index([("compliance_zone", 1)])

            self._sources.create_index("source_id", unique=True)
            self._runs.create_index([("started_at", -1)])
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

            return (len(unique_offers), deactivated)
        except (PyMongoError, ValueError) as exc:
            raise SupplyStoreError(f"MongoDB upsert_offers({source_id}) failed: {exc}") from exc

    def count_active_offers(self, source_id: str) -> int:
        """统计指定数据源当前 active=True 的条目数。"""
        try:
            return int(self._offers.count_documents({"source_id": source_id, "active": True}))
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB count_active_offers({source_id}) failed: {exc}") from exc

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
        """追加保存单次采集任务审计摘要。"""
        try:
            self._runs.insert_one(summary.model_dump(mode="python"))
        except PyMongoError as exc:
            raise SupplyStoreError(f"MongoDB save_run_summary failed: {exc}") from exc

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

    def close(self) -> None:
        """显式关闭 MongoClient 连接池。"""
        self._client.close()
