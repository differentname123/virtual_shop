# -*- coding: utf-8 -*-
"""MongoDB 极简条目仓储（同步 pymongo，异常显式 Fail-Closed）。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Optional, Protocol
from urllib.parse import urlsplit, urlunsplit

from pymongo import MongoClient
from pymongo.errors import PyMongoError

from catalog.schema import Item, item_from_doc, item_to_doc
from core.config_loader import get_config

DEFAULT_MONGO_URI = "mongodb://127.0.0.1:27017"
DEFAULT_MONGO_DB = "virtual_shop"
DEFAULT_MONGO_COLLECTION = "products"


class StoreError(RuntimeError):
    """底层数据存储连接、鉴权或查询异常。"""


@dataclass(frozen=True)
class MongoConfig:
    """MongoDB 连接配置。"""

    uri: str
    db: str
    collection: str


class ItemStoreProtocol(Protocol):
    """仓储抽象接口，便于网关测试与实现解耦。"""

    def ping(self) -> None: ...
    def list_items(self, category: Optional[str] = None) -> list[Item]: ...
    def list_categories(self) -> list[str]: ...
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


class ItemStore:
    """基于 pymongo 的单集合扁平仓储。"""

    def __init__(self, config: Optional[MongoConfig] = None) -> None:
        self.config = config or resolve_mongo_config()
        self._client = MongoClient(
            self.config.uri,
            serverSelectionTimeoutMS=3000,
            connectTimeoutMS=3000,
            socketTimeoutMS=5000,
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
        """创建 slug 唯一索引；失败抛出 StoreError。"""
        try:
            self._collection.create_index("slug", unique=True)
        except PyMongoError as exc:
            raise StoreError(f"MongoDB ensure_indexes failed: {exc}") from exc

    def list_items(self, category: Optional[str] = None) -> list[Item]:
        """查询已上架列表，投影去掉 content 正文。"""
        query: dict[str, Any] = {"enabled": True}
        if category and category.strip():
            query["category"] = category.strip()

        try:
            cursor = self._collection.find(query, {"content": 0})
            return [item_from_doc(doc) for doc in cursor]
        except PyMongoError as exc:
            raise StoreError(f"MongoDB list_items failed: {exc}") from exc

    def list_categories(self) -> list[str]:
        """获取已上架条目的去重分类列表。"""
        try:
            raw_categories = self._collection.distinct("category", {"enabled": True})
            cleaned = {str(c).strip() for c in raw_categories if c and str(c).strip()}
            return sorted(cleaned)
        except PyMongoError as exc:
            raise StoreError(f"MongoDB list_categories failed: {exc}") from exc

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

    def upsert_items(self, items: list[Item]) -> int:
        """按 slug 幂等写入文档，返回写入数量。"""
        if not items:
            return 0
        try:
            count = 0
            for item in items:
                self._collection.replace_one(
                    {"slug": item.slug},
                    item_to_doc(item),
                    upsert=True,
                )
                count += 1
            return count
        except PyMongoError as exc:
            raise StoreError(f"MongoDB upsert_items failed: {exc}") from exc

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
