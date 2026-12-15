# -*- coding: utf-8 -*-
"""Layer 4 (BLUEPRINT.md): 按天聚合的浏览与外跳转化统计仓储（严格只依赖 core 与 pymongo）。"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Optional, Protocol

from pymongo import MongoClient
from pymongo.errors import PyMongoError

from core.config_loader import get_config

logger = logging.getLogger(__name__)

DEFAULT_MONGO_URI = "mongodb://127.0.0.1:27017"
DEFAULT_MONGO_DB = "virtual_shop"
TELEMETRY_COLLECTION = "telemetry_daily"
_TTL_SECONDS = 90 * 86400  # 统计数据自动保留 90 天，防止无限增长


class TelemetryStoreProtocol(Protocol):
    """Layer 4 统计仓储抽象接口，便于网关测试替身注入。"""

    def record_event(
        self,
        *,
        slug: str,
        event_type: str,
        route_type: str = "",
        source_id: str = "",
        title: str = "",
        target_host: str = "",
    ) -> None: ...

    def get_summary(self, *, days: int = 7) -> dict[str, Any]: ...


class TelemetryStore:
    """基于 MongoDB telemetry_daily 集合的轻量按日计数器。"""

    def __init__(self, uri: Optional[str] = None, db: Optional[str] = None) -> None:
        cfg_block = get_config("mongodb", {})
        if not isinstance(cfg_block, dict):
            cfg_block = {}
        resolved_uri = (
            uri
            or os.environ.get("VIRTUAL_SHOP_MONGO_URI")
            or str(cfg_block.get("uri") or "")
            or DEFAULT_MONGO_URI
        ).strip()
        ff_block = get_config("fulfillment", {})
        if not isinstance(ff_block, dict):
            ff_block = {}
        resolved_db = (
            db
            or os.environ.get("VIRTUAL_SHOP_STORE_DB")
            or os.environ.get("VIRTUAL_SHOP_MONGO_DB")
            or str(ff_block.get("store_db") or "")
            or str(cfg_block.get("db") or "")
            or DEFAULT_MONGO_DB
        ).strip()
        self._client = MongoClient(
            resolved_uri,
            serverSelectionTimeoutMS=2500,
            connectTimeoutMS=2500,
            socketTimeoutMS=8000,
        )
        self._db = self._client[resolved_db]
        self._coll = self._db[TELEMETRY_COLLECTION]
        self._indexes_ensured = False

    def ensure_indexes(self) -> None:
        if self._indexes_ensured:
            return
        self._coll.create_index([("date", 1), ("slug", 1), ("event_type", 1)], unique=True)
        self._coll.create_index("updated_at", expireAfterSeconds=_TTL_SECONDS)
        self._indexes_ensured = True

    def record_event(
        self,
        *,
        slug: str,
        event_type: str,
        route_type: str = "",
        source_id: str = "",
        title: str = "",
        target_host: str = "",
    ) -> None:
        """原子累加单日浏览或外跳计数；任何数据库异常仅记录警告，绝不阻断前台浏览或跳转。"""
        cleaned_slug = (slug or "").strip()
        ev = (event_type or "").strip()
        if not cleaned_slug or not ev:
            return
        now = datetime.now(timezone.utc)
        today = now.strftime("%Y-%m-%d")
        try:
            self.ensure_indexes()
            self._coll.update_one(
                {"date": today, "slug": cleaned_slug, "event_type": ev},
                {
                    "$inc": {"count": 1},
                    "$set": {
                        "route_type": (route_type or "").strip(),
                        "source_id": (source_id or "").strip(),
                        "title": (title or "").strip()[:120],
                        "target_host": (target_host or "").strip()[:120],
                        "updated_at": now,
                    },
                    "$setOnInsert": {"date": today, "slug": cleaned_slug, "event_type": ev},
                },
                upsert=True,
            )
        except PyMongoError as exc:
            logger.warning("telemetry record_event failed (%s/%s): %s", cleaned_slug, ev, exc)

    def get_summary(self, *, days: int = 7) -> dict[str, Any]:
        """汇总近 N 天详情浏览与外跳点击统计（按变现路径分布与 Top 榜单）。"""
        safe_days = min(max(1, int(days)), 90)
        since_date = (datetime.now(timezone.utc) - timedelta(days=safe_days - 1)).strftime("%Y-%m-%d")
        try:
            docs = list(self._coll.find({"date": {"$gte": since_date}}, {"_id": 0}))
        except PyMongoError as exc:
            logger.warning("telemetry get_summary failed: %s", exc)
            return {
                "days": safe_days,
                "total_views": 0,
                "total_clicks": 0,
                "by_route": {},
                "top_clicked": [],
                "top_viewed": [],
                "error": str(exc),
            }

        total_views = 0
        total_clicks = 0
        by_route: dict[str, int] = {}
        clicked_agg: dict[str, dict[str, Any]] = {}
        viewed_agg: dict[str, dict[str, Any]] = {}

        for d in docs:
            ev = str(d.get("event_type") or "")
            cnt = int(d.get("count") or 0)
            slug = str(d.get("slug") or "")
            rt = str(d.get("route_type") or "direct") or "direct"
            if ev == "view":
                total_views += cnt
                cur = viewed_agg.setdefault(slug, {"slug": slug, "title": d.get("title") or slug, "source_id": d.get("source_id") or "", "count": 0})
                cur["count"] += cnt
            elif ev == "outbound_click":
                total_clicks += cnt
                by_route[rt] = by_route.get(rt, 0) + cnt
                cur = clicked_agg.setdefault(
                    slug,
                    {
                        "slug": slug,
                        "title": d.get("title") or slug,
                        "route_type": rt,
                        "source_id": d.get("source_id") or "",
                        "target_host": d.get("target_host") or "",
                        "count": 0,
                    },
                )
                cur["count"] += cnt

        top_clicked = sorted(clicked_agg.values(), key=lambda x: (-x["count"], x["slug"]))[:20]
        top_viewed = sorted(viewed_agg.values(), key=lambda x: (-x["count"], x["slug"]))[:20]
        return {
            "days": safe_days,
            "total_views": total_views,
            "total_clicks": total_clicks,
            "by_route": dict(sorted(by_route.items(), key=lambda kv: (-kv[1], kv[0]))),
            "top_clicked": top_clicked,
            "top_viewed": top_viewed,
        }

    def close(self) -> None:
        self._client.close()
