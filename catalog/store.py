# -*- coding: utf-8 -*-
"""MongoDB 极简条目仓储（同步 pymongo，支持分页/检索/真实币种分组排序，异常显式 Fail-Closed）。"""
from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from typing import Any, Optional, Protocol
from urllib.parse import urlsplit, urlunsplit

from pymongo import MongoClient, ReplaceOne
from pymongo.errors import PyMongoError

from catalog.schema import Item, item_from_doc, item_to_doc
from core.config_loader import get_config

DEFAULT_MONGO_URI = "mongodb://127.0.0.1:27017"
DEFAULT_MONGO_DB = "virtual_shop"
DEFAULT_MONGO_COLLECTION = "products"

ALLOWED_SORT_MODES: tuple[str, ...] = ("default", "recommended", "price_asc", "price_desc")
_BULK_BATCH_SIZE = 500
_MAX_PAGE_SIZE = 60


class StoreError(RuntimeError):
    """底层数据存储连接、鉴权或查询异常。"""


@dataclass(frozen=True)
class MongoConfig:
    """MongoDB 连接配置。"""

    uri: str
    db: str
    collection: str


@dataclass(frozen=True)
class CatalogPage:
    """分页查询结果。"""

    items: list[Item]
    total: int
    page: int
    page_size: int
    total_pages: int


class ItemStoreProtocol(Protocol):
    """仓储抽象接口，便于网关测试与实现解耦。"""

    def ping(self) -> None: ...
    def list_items(self, category: Optional[str] = None) -> list[Item]: ...
    def list_categories(self) -> list[str]: ...
    def list_category_counts(self) -> list[tuple[str, int]]: ...
    def query_items(
        self,
        *,
        category: Optional[str] = None,
        q: Optional[str] = None,
        sort: str = "default",
        page: int = 1,
        page_size: int = 24,
    ) -> CatalogPage: ...
    def get_by_slug(self, slug: str) -> Optional[Item]: ...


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


def resolve_mongo_config() -> MongoConfig:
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
    collection = (
        os.environ.get("VIRTUAL_SHOP_MONGO_COLLECTION")
        or str(cfg_block.get("collection") or "")
        or DEFAULT_MONGO_COLLECTION
    ).strip()

    return MongoConfig(uri=uri, db=db, collection=collection)


def build_search_query(category: Optional[str] = None, q: Optional[str] = None) -> dict[str, Any]:
    """构建带分类过滤与多词正则检索的 MongoDB 查询条件。"""
    query: dict[str, Any] = {"enabled": True}
    if category and category.strip():
        query["category"] = category.strip()

    cleaned_q = (q or "").strip()[:100]
    if cleaned_q:
        tokens = [tok for tok in cleaned_q.split() if tok][:5]
        token_clauses = []
        for tok in tokens:
            pattern = re.escape(tok)
            regex_cond = {"$regex": pattern, "$options": "i"}
            token_clauses.append({
                "$or": [
                    {"title": regex_cond},
                    {"summary": regex_cond},
                    {"category": regex_cond},
                    {"tags": regex_cond},
                    {"source_label": regex_cond},
                ]
            })
        if len(token_clauses) == 1:
            query.update(token_clauses[0])
        elif token_clauses:
            query["$and"] = token_clauses
    return query


class ItemStore:
    """基于 pymongo 的单集合扁平仓储。"""

    def __init__(self, config: Optional[MongoConfig] = None) -> None:
        self.config = config or resolve_mongo_config()
        self._client = MongoClient(
            self.config.uri,
            serverSelectionTimeoutMS=3000,
            connectTimeoutMS=3000,
            socketTimeoutMS=10000,
        )
        self._db = self._client[self.config.db]
        self._collection = self._db[self.config.collection]

    def ping(self) -> None:
        """检查目标数据库可达性与鉴权状态，失败抛出 StoreError。"""
        try:
            self._db.command("ping")
        except PyMongoError as exc:
            raise StoreError(f"MongoDB ping failed ({mask_mongo_uri(self.config.uri)}): {exc}") from exc

    def ensure_indexes(self) -> None:
        """创建 slug 唯一索引及前后台查询复合索引；失败抛出 StoreError。"""
        try:
            self._collection.create_index("slug", unique=True)
            self._collection.create_index([("enabled", 1), ("rank_score", -1), ("slug", 1)])
            self._collection.create_index([("enabled", 1), ("category", 1), ("rank_score", -1), ("slug", 1)])
            self._collection.create_index([("enabled", 1), ("currency", 1), ("price_value", 1), ("slug", 1)])
            self._collection.create_index([("enabled", 1), ("category", 1), ("currency", 1), ("price_value", 1), ("slug", 1)])
            self._collection.create_index([("source_id", 1), ("enabled", 1)])
        except PyMongoError as exc:
            raise StoreError(f"MongoDB ensure_indexes failed: {exc}") from exc

    def list_items(self, category: Optional[str] = None) -> list[Item]:
        """查询已上架列表（保留向后兼容接口），按轮循权重排序。"""
        query: dict[str, Any] = {"enabled": True}
        if category and category.strip():
            query["category"] = category.strip()

        try:
            cursor = self._collection.find(query, {"content": 0}).sort([("rank_score", -1), ("slug", 1)])
            return [item_from_doc(doc) for doc in cursor]
        except PyMongoError as exc:
            raise StoreError(f"MongoDB list_items failed: {exc}") from exc

    def list_categories(self) -> list[str]:
        """获取已上架条目的去重分类列表（按商品数客观降序）。"""
        return [cat for cat, _ in self.list_category_counts()]

    def list_sitemap_entries(self, *, limit: int = 5000) -> list[tuple[str, str]]:
        """轻量读取用于 /sitemap.xml 的 (slug, updated_at) 列表。"""
        cap = min(max(1, int(limit)), 10000)
        try:
            cursor = (
                self._collection.find({"enabled": True}, {"_id": 0, "slug": 1, "updated_at": 1})
                .sort([("rank_score", -1), ("slug", 1)])
                .limit(cap)
            )
            return [
                (str(d["slug"]), str(d.get("updated_at") or ""))
                for d in cursor
                if d.get("slug")
            ]
        except PyMongoError as exc:
            raise StoreError(f"MongoDB list_sitemap_entries failed: {exc}") from exc

    def list_category_counts(self) -> list[tuple[str, int]]:
        """聚合统计各已上架分类的商品数量（按实际在架数量降序，同数按名称排序）。"""
        try:
            rows = self._collection.aggregate([
                {"$match": {"enabled": True, "category": {"$nin": ["", None]}}},
                {"$group": {"_id": "$category", "count": {"$sum": 1}}},
            ])
            counts: list[tuple[str, int]] = []
            for row in rows:
                name = str(row.get("_id") or "").strip()
                count = int(row.get("count") or 0)
                if name and count > 0:
                    counts.append((name, count))
            counts.sort(key=lambda pair: (-pair[1], pair[0]))
            return counts
        except PyMongoError as exc:
            raise StoreError(f"MongoDB list_category_counts failed: {exc}") from exc

    def query_items(
        self,
        *,
        category: Optional[str] = None,
        q: Optional[str] = None,
        sort: str = "default",
        page: int = 1,
        page_size: int = 24,
    ) -> CatalogPage:
        """按分类、关键词与真实原币种分组价格分页查询已上架商品（无 content 正文）。"""
        safe_page_size = min(max(1, int(page_size)), _MAX_PAGE_SIZE)
        safe_page = max(1, int(page))
        safe_sort = sort if sort in ALLOWED_SORT_MODES else "default"
        if safe_sort == "recommended":
            safe_sort = "default"
        query = build_search_query(category=category, q=q)

        try:
            total = int(self._collection.count_documents(query))
            total_pages = max(1, math.ceil(total / safe_page_size)) if total > 0 else 1
            if total > 0:
                safe_page = min(safe_page, total_pages)
            else:
                safe_page = 1
            skip = (safe_page - 1) * safe_page_size

            if total == 0:
                docs: list[dict[str, Any]] = []
            elif safe_sort in ("price_asc", "price_desc"):
                price_dir = 1 if safe_sort == "price_asc" else -1
                # 不捏造跨币种汇率，按真实币种分组后按数值排序；缺失价格统一沉底
                pipeline = [
                    {"$match": query},
                    {
                        "$addFields": {
                            "_price_missing": {
                                "$cond": [
                                    {"$in": [{"$type": "$price_value"}, ["double", "int", "long", "decimal"]]},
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
                    {"$sort": {"_price_missing": 1, "_cur_rank": 1, "currency": 1, "price_value": price_dir, "slug": 1}},
                    {"$skip": skip},
                    {"$limit": safe_page_size},
                    {"$project": {"content": 0, "_price_missing": 0, "_cur_rank": 0}},
                ]
                docs = list(self._collection.aggregate(pipeline))
            else:
                docs = list(
                    self._collection.find(query, {"content": 0})
                    .sort([("rank_score", -1), ("slug", 1)])
                    .skip(skip)
                    .limit(safe_page_size)
                )

            return CatalogPage(
                items=[item_from_doc(doc) for doc in docs],
                total=total,
                page=safe_page,
                page_size=safe_page_size,
                total_pages=total_pages,
            )
        except PyMongoError as exc:
            raise StoreError(f"MongoDB query_items failed: {exc}") from exc

    def get_by_slug(self, slug: str) -> Optional[Item]:
        """按 slug 查询完整已上架文档（含 content）。"""
        cleaned_slug = (slug or "").strip()
        if not cleaned_slug:
            return None
        try:
            doc = self._collection.find_one({"slug": cleaned_slug, "enabled": True})
            if doc is None:
                return None
            return item_from_doc(doc)
        except PyMongoError as exc:
            raise StoreError(f"MongoDB get_by_slug failed: {exc}") from exc

    def get_any_by_slug(self, slug: str) -> Optional[Item]:
        """按 slug 查询前台库中的文档（含已下架草稿，用于工作台编辑）。"""
        cleaned_slug = (slug or "").strip()
        if not cleaned_slug:
            return None
        try:
            doc = self._collection.find_one({"slug": cleaned_slug})
            if doc is None:
                return None
            return item_from_doc(doc)
        except PyMongoError as exc:
            raise StoreError(f"MongoDB get_any_by_slug failed: {exc}") from exc

    def list_all_items(
        self,
        *,
        only_managed: bool = False,
        limit: int = 500,
    ) -> list[Item]:
        """列出前台商品库条目（默认按手工自建优先、权重与更新时间降序）。"""
        safe_limit = max(1, min(2000, int(limit)))
        query: dict[str, Any] = (
            {"source_id": {"$in": ["manual_db", "self"]}} if only_managed else {}
        )
        try:
            docs = list(
                self._collection.find(query)
                .sort([("rank_score", -1), ("updated_at", -1), ("slug", 1)])
                .limit(safe_limit)
            )
            return [item_from_doc(doc) for doc in docs]
        except PyMongoError as exc:
            raise StoreError(f"MongoDB list_all_items failed: {exc}") from exc

    def count_source_buckets(self) -> dict[str, int]:
        """统计前台商品库中手工独立库、规则托管库与其他预览展示条目的在售数量。"""
        try:
            manual_total = int(self._collection.count_documents({"source_id": "manual_db"}))
            manual_enabled = int(self._collection.count_documents({"source_id": "manual_db", "enabled": True}))
            self_enabled = int(self._collection.count_documents({"source_id": "self", "enabled": True}))
            raw_enabled = int(
                self._collection.count_documents(
                    {"source_id": {"$nin": ["manual_db", "self"]}, "enabled": True}
                )
            )
            return {
                "manual_total": manual_total,
                "manual_enabled": manual_enabled,
                "self_enabled": self_enabled,
                "raw_enabled": raw_enabled,
            }
        except PyMongoError as exc:
            raise StoreError(f"MongoDB count_source_buckets failed: {exc}") from exc

    def save_item(self, item: Item) -> None:
        """幂等保存单条手工或精选商品到前台商品库（以 slug 为唯一键）。"""
        try:
            self.ensure_indexes()
            self._collection.replace_one({"slug": item.slug}, item_to_doc(item), upsert=True)
        except PyMongoError as exc:
            raise StoreError(f"MongoDB save_item failed: {exc}") from exc

    def set_item_enabled(self, slug: str, enabled: bool) -> bool:
        """切换单个前台商品的上下架状态。"""
        cleaned_slug = (slug or "").strip()
        if not cleaned_slug:
            return False
        try:
            res = self._collection.update_one(
                {"slug": cleaned_slug},
                {"$set": {"enabled": bool(enabled)}},
            )
            return res.matched_count > 0
        except PyMongoError as exc:
            raise StoreError(f"MongoDB set_item_enabled failed: {exc}") from exc

    def delete_item(self, slug: str) -> bool:
        """从前台商品库永久删除指定商品。"""
        cleaned_slug = (slug or "").strip()
        if not cleaned_slug:
            return False
        try:
            res = self._collection.delete_one({"slug": cleaned_slug})
            return res.deleted_count > 0
        except PyMongoError as exc:
            raise StoreError(f"MongoDB delete_item failed: {exc}") from exc

    def deactivate_non_manual_items(self) -> int:
        """下线非手工/非规则托管的旧预览商品，使前台仅展示自建与精选条目。"""
        try:
            res = self._collection.update_many(
                {"source_id": {"$nin": ["manual_db", "self"]}, "enabled": True},
                {"$set": {"enabled": False}},
            )
            return int(res.modified_count)
        except PyMongoError as exc:
            raise StoreError(f"MongoDB deactivate_non_manual_items failed: {exc}") from exc

    def upsert_items(self, items: list[Item]) -> int:
        """按 slug 幂等写入文档，返回写入数量。"""
        upserted, _ = self.bulk_upsert_items(items, deactivate_missing=False)
        return upserted

    def bulk_upsert_items(
        self,
        items: list[Item],
        *,
        deactivate_missing: bool = False,
        protect_source_ids: tuple[str, ...] = ("manual_db",),
    ) -> tuple[int, int]:
        """按 slug 批量幂等写入；保护 manual_db 手工独立维护商品不被上游同步覆盖或下线。"""
        if not items:
            return (0, 0)
        try:
            protected_slugs: set[str] = set()
            if protect_source_ids:
                protected_slugs = {
                    str(doc["slug"])
                    for doc in self._collection.find(
                        {"source_id": {"$in": list(protect_source_ids)}},
                        {"_id": 0, "slug": 1},
                    )
                    if doc.get("slug")
                }

            deduped: dict[str, Item] = {
                item.slug: item for item in items if item.slug not in protected_slugs
            }
            if deduped:
                ops = [
                    ReplaceOne({"slug": item.slug}, item_to_doc(item), upsert=True)
                    for item in deduped.values()
                ]
                for idx in range(0, len(ops), _BULK_BATCH_SIZE):
                    self._collection.bulk_write(ops[idx : idx + _BULK_BATCH_SIZE], ordered=False)

            deactivated = 0
            if deactivate_missing:
                kept_slugs = list(set(deduped.keys()) | protected_slugs)
                deact_filter: dict[str, Any] = {"slug": {"$nin": kept_slugs}, "enabled": True}
                if protect_source_ids:
                    deact_filter["source_id"] = {"$nin": list(protect_source_ids)}
                res = self._collection.update_many(
                    deact_filter,
                    {"$set": {"enabled": False}},
                )
                deactivated = int(res.modified_count)
            return (len(deduped), deactivated)
        except PyMongoError as exc:
            raise StoreError(f"MongoDB bulk_upsert_items failed: {exc}") from exc

    def clear_collection(self) -> int:
        """清空当前集合中的全部文档（仅用于显式 --reset 重置测试数据）。"""
        try:
            res = self._collection.delete_many({})
            return int(res.deleted_count)
        except PyMongoError as exc:
            raise StoreError(f"MongoDB clear_collection failed: {exc}") from exc

    def close(self) -> None:
        """显式关闭 MongoClient 连接池。"""
        self._client.close()
