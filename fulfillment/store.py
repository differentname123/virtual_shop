# -*- coding: utf-8 -*-
"""履约系统仓储层（MongoDB 原子操作 + 线程安全内存仓储，用于线上与离线测试）。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import threading
from typing import Any, Optional, Protocol

from pymongo import ASCENDING, DESCENDING, MongoClient, ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from catalog.store import MongoConfig, StoreError, mask_mongo_uri, resolve_mongo_config
from fulfillment.schema import (
    AutoRefillRule,
    DirectBuyDestType,
    DirectBuyJob,
    DirectBuyStatus,
    FulfillmentAlert,
    FulfillmentOrder,
    KeyStatus,
    LocalStockItem,
    OrderAttemptStatus,
    ProductSourceBinding,
    RedeemKey,
    StockItemStatus,
    new_id,
    utc_now,
)


def _strip_mongo_id(doc: dict[str, Any]) -> dict[str, Any]:
    cleaned = dict(doc)
    cleaned.pop("_id", None)
    return cleaned


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class FulfillmentStoreProtocol(Protocol):
    """履约仓储抽象接口：所有状态变迁均保持原子性。"""

    def ping(self) -> None: ...
    def close(self) -> None: ...

    # ---- redeem_keys ----
    def insert_keys(self, keys: list[RedeemKey]) -> int: ...
    def get_key(self, key_code: str) -> Optional[RedeemKey]: ...
    def list_keys(
        self,
        *,
        product_id: Optional[str] = None,
        status: Optional[str] = None,
        batch_id: Optional[str] = None,
        q: Optional[str] = None,
        limit: int = 100,
    ) -> list[RedeemKey]: ...
    def lock_key_for_redeem(
        self,
        key_code: str,
        *,
        redeem_ip: str = "",
        buyer_input: Optional[dict[str, str]] = None,
    ) -> Optional[RedeemKey]: ...
    def mark_key_delivered(
        self,
        key_code: str,
        *,
        delivery_payload: str,
        fulfillment_order_id: str = "",
        note: str = "",
    ) -> Optional[RedeemKey]: ...
    def mark_key_pending_manual(
        self,
        key_code: str,
        *,
        buyer_input: Optional[dict[str, str]] = None,
        note: str = "",
    ) -> Optional[RedeemKey]: ...
    def unlock_key_to_unused(
        self,
        key_code: str,
        *,
        expected_status: str = KeyStatus.LOCKED.value,
        note: str = "",
    ) -> Optional[RedeemKey]: ...
    def void_key_atomic(self, key_code: str, *, note: str = "") -> Optional[RedeemKey]: ...
    def admin_update_key(
        self,
        key_code: str,
        *,
        status: Optional[str] = None,
        delivery_payload: Optional[str] = None,
        note: Optional[str] = None,
    ) -> Optional[RedeemKey]: ...
    def list_stuck_locked_keys(self, timeout_seconds: int = 60) -> list[RedeemKey]: ...
    def count_keys_summary(self) -> dict[str, int]: ...

    # ---- product_sources ----
    def upsert_source_binding(self, binding: ProductSourceBinding) -> ProductSourceBinding: ...
    def delete_source_binding(self, binding_id: str) -> bool: ...
    def get_source_binding(self, binding_id: str) -> Optional[ProductSourceBinding]: ...
    def list_source_bindings(
        self,
        product_id: Optional[str] = None,
        *,
        enabled_only: bool = False,
    ) -> list[ProductSourceBinding]: ...

    # ---- fulfillment_orders ----
    def create_order_attempt(self, order: FulfillmentOrder) -> FulfillmentOrder: ...
    def update_order_attempt(self, order_id: str, **fields: Any) -> Optional[FulfillmentOrder]: ...
    def list_orders(
        self,
        *,
        request_id: Optional[str] = None,
        product_id: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 100,
    ) -> list[FulfillmentOrder]: ...
    def get_latest_success_order(self, request_id: str) -> Optional[FulfillmentOrder]: ...

    # ---- local_stock_items ----
    def add_local_stock(
        self,
        product_id: str,
        lines: list[str],
        *,
        batch_id: str = "",
        note: str = "",
    ) -> int: ...
    def count_local_stock(self, product_id: str) -> int: ...
    def count_local_stock_all(self) -> dict[str, dict[str, int]]: ...
    def claim_local_stock_atomic(self, product_id: str, request_id: str) -> Optional[LocalStockItem]: ...
    def get_local_stock_by_request(self, request_id: str) -> Optional[LocalStockItem]: ...
    def list_local_stock(
        self,
        product_id: Optional[str] = None,
        *,
        status: Optional[str] = None,
        limit: int = 100,
    ) -> list[LocalStockItem]: ...
    def delete_local_stock_item(self, item_id: str) -> bool: ...

    # ---- fulfillment_alerts ----
    def create_alert(self, alert: FulfillmentAlert) -> FulfillmentAlert: ...
    def list_alerts(self, *, unacked_only: bool = False, limit: int = 50) -> list[FulfillmentAlert]: ...
    def ack_alert(self, alert_id: str) -> bool: ...

    # ---- direct_buy_jobs & auto_refill_rules ----
    def create_direct_buy_job(self, job: DirectBuyJob) -> DirectBuyJob: ...
    def get_direct_buy_job(self, job_id: str) -> Optional[DirectBuyJob]: ...
    def update_direct_buy_job(self, job_id: str, **fields: Any) -> Optional[DirectBuyJob]: ...
    def list_direct_buy_jobs(
        self,
        *,
        status: Optional[str] = None,
        platform: Optional[str] = None,
        rule_id: Optional[str] = None,
        limit: int = 100,
    ) -> list[DirectBuyJob]: ...
    def upsert_auto_refill_rule(self, rule: AutoRefillRule) -> AutoRefillRule: ...
    def get_auto_refill_rule(self, rule_id: str) -> Optional[AutoRefillRule]: ...
    def list_auto_refill_rules(self, *, enabled_only: bool = False) -> list[AutoRefillRule]: ...
    def delete_auto_refill_rule(self, rule_id: str) -> bool: ...


class MongoFulfillmentStore:
    """基于 MongoDB 的生产级履约仓储，所有并发敏感状态流转均依赖单文档原子条件更新。"""

    def __init__(self, config: Optional[MongoConfig] = None) -> None:
        self.config = config or resolve_mongo_config()
        self._client: Optional[MongoClient] = None
        self._indexes_ready = False
        self._lock = threading.Lock()

    def _get_db(self):
        if self._client is None:
            with self._lock:
                if self._client is None:
                    try:
                        self._client = MongoClient(
                            self.config.uri,
                            serverSelectionTimeoutMS=5000,
                            connectTimeoutMS=5000,
                            socketTimeoutMS=10000,
                            tz_aware=True,
                        )
                    except PyMongoError as exc:
                        raise StoreError(
                            f"无法初始化履约 MongoDB ({mask_mongo_uri(self.config.uri)}): {exc}"
                        ) from exc
        db = self._client[self.config.db]
        if not self._indexes_ready:
            with self._lock:
                if not self._indexes_ready:
                    try:
                        self._ensure_indexes(db)
                        self._indexes_ready = True
                    except PyMongoError as exc:
                        raise StoreError(f"创建履约集合索引失败: {exc}") from exc
        return db

    @staticmethod
    def _ensure_indexes(db) -> None:
        db["redeem_keys"].create_index([("key_code", ASCENDING)], unique=True)
        db["redeem_keys"].create_index([("product_id", ASCENDING), ("status", ASCENDING)])
        db["redeem_keys"].create_index([("status", ASCENDING), ("locked_at", ASCENDING)])
        db["redeem_keys"].create_index([("batch_id", ASCENDING)])

        db["product_sources"].create_index([("binding_id", ASCENDING)], unique=True)
        db["product_sources"].create_index(
            [("product_id", ASCENDING), ("enabled", ASCENDING), ("priority", ASCENDING)]
        )

        db["fulfillment_orders"].create_index([("order_id", ASCENDING)], unique=True)
        db["fulfillment_orders"].create_index([("request_id", ASCENDING), ("created_at", DESCENDING)])
        db["fulfillment_orders"].create_index([("product_id", ASCENDING), ("created_at", DESCENDING)])
        db["fulfillment_orders"].create_index([("status", ASCENDING), ("created_at", DESCENDING)])

        db["local_stock_items"].create_index([("item_id", ASCENDING)], unique=True)
        db["local_stock_items"].create_index(
            [("product_id", ASCENDING), ("status", ASCENDING), ("created_at", ASCENDING)]
        )
        # 同一 request_id 在库级别最多占用一条自有库存，彻底杜绝并发重复发卡
        db["local_stock_items"].create_index(
            [("used_by_request_id", ASCENDING)],
            unique=True,
            partialFilterExpression={"used_by_request_id": {"$gt": ""}},
        )

        db["fulfillment_alerts"].create_index([("alert_id", ASCENDING)], unique=True)
        db["fulfillment_alerts"].create_index([("acknowledged", ASCENDING), ("created_at", DESCENDING)])

        db["direct_buy_jobs"].create_index([("job_id", ASCENDING)], unique=True)
        db["direct_buy_jobs"].create_index([("status", ASCENDING), ("created_at", DESCENDING)])
        db["direct_buy_jobs"].create_index([("rule_id", ASCENDING), ("status", ASCENDING)])
        db["direct_buy_jobs"].create_index([("trade_no", ASCENDING)])

        db["auto_refill_rules"].create_index([("rule_id", ASCENDING)], unique=True)
        db["auto_refill_rules"].create_index([("enabled", ASCENDING), ("created_at", DESCENDING)])

    def ping(self) -> None:
        try:
            db = self._get_db()
            db.client.admin.command("ping")
        except PyMongoError as exc:
            raise StoreError(f"MongoDB 履约库不可达: {exc}") from exc

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None
            self._indexes_ready = False

    # ---------------- redeem_keys ----------------
    def insert_keys(self, keys: list[RedeemKey]) -> int:
        if not keys:
            return 0
        docs = [k.model_dump(mode="python") for k in keys]
        for doc in docs:
            doc["status"] = KeyStatus(doc["status"]).value
        try:
            res = self._get_db()["redeem_keys"].insert_many(docs, ordered=True)
            return len(res.inserted_ids)
        except PyMongoError as exc:
            raise StoreError(f"写入提货密钥失败: {exc}") from exc

    def get_key(self, key_code: str) -> Optional[RedeemKey]:
        code = str(key_code or "").strip()
        if not code:
            return None
        try:
            doc = self._get_db()["redeem_keys"].find_one({"key_code": code})
        except PyMongoError as exc:
            raise StoreError(f"查询密钥失败: {exc}") from exc
        return RedeemKey.model_validate(_strip_mongo_id(doc)) if doc else None

    def list_keys(
        self,
        *,
        product_id: Optional[str] = None,
        status: Optional[str] = None,
        batch_id: Optional[str] = None,
        q: Optional[str] = None,
        limit: int = 100,
    ) -> list[RedeemKey]:
        query: dict[str, Any] = {}
        if product_id:
            query["product_id"] = str(product_id).strip()
        if status:
            st_parts = [s.strip().upper() for s in str(status).split(",") if s.strip()]
            if len(st_parts) == 1:
                query["status"] = st_parts[0]
            elif len(st_parts) > 1:
                query["status"] = {"$in": st_parts}
        if batch_id:
            query["batch_id"] = str(batch_id).strip()
        if q and q.strip():
            kw = q.strip()
            query["$or"] = [
                {"key_code": {"$regex": kw, "$options": "i"}},
                {"product_id": {"$regex": kw, "$options": "i"}},
                {"batch_id": {"$regex": kw, "$options": "i"}},
                {"channel": {"$regex": kw, "$options": "i"}},
                {"note": {"$regex": kw, "$options": "i"}},
            ]
        cap = max(1, min(int(limit or 100), 500))
        try:
            cursor = (
                self._get_db()["redeem_keys"]
                .find(query)
                .sort([("created_at", DESCENDING)])
                .limit(cap)
            )
            return [RedeemKey.model_validate(_strip_mongo_id(d)) for d in cursor]
        except PyMongoError as exc:
            raise StoreError(f"查询密钥列表失败: {exc}") from exc

    def lock_key_for_redeem(
        self,
        key_code: str,
        *,
        redeem_ip: str = "",
        buyer_input: Optional[dict[str, str]] = None,
    ) -> Optional[RedeemKey]:
        code = str(key_code or "").strip()
        if not code:
            return None
        now = utc_now()
        update_set: dict[str, Any] = {
            "status": KeyStatus.LOCKED.value,
            "locked_at": now,
            "redeem_ip": str(redeem_ip or "").strip(),
        }
        if buyer_input is not None:
            update_set["buyer_input"] = {str(k): str(v) for k, v in buyer_input.items()}
        try:
            doc = self._get_db()["redeem_keys"].find_one_and_update(
                {"key_code": code, "status": KeyStatus.UNUSED.value},
                {"$set": update_set},
                return_document=ReturnDocument.AFTER,
            )
        except PyMongoError as exc:
            raise StoreError(f"原子锁定密钥失败: {exc}") from exc
        return RedeemKey.model_validate(_strip_mongo_id(doc)) if doc else None

    def mark_key_delivered(
        self,
        key_code: str,
        *,
        delivery_payload: str,
        fulfillment_order_id: str = "",
        note: str = "",
    ) -> Optional[RedeemKey]:
        code = str(key_code or "").strip()
        if not code:
            return None
        update_set: dict[str, Any] = {
            "status": KeyStatus.DELIVERED.value,
            "delivery_payload": str(delivery_payload or ""),
            "redeemed_at": utc_now(),
            "locked_at": None,
        }
        if fulfillment_order_id:
            update_set["fulfillment_order_id"] = str(fulfillment_order_id).strip()
        if note:
            update_set["note"] = str(note).strip()
        try:
            doc = self._get_db()["redeem_keys"].find_one_and_update(
                {
                    "key_code": code,
                    "status": {"$in": [KeyStatus.LOCKED.value, KeyStatus.PENDING_MANUAL.value]},
                },
                {"$set": update_set},
                return_document=ReturnDocument.AFTER,
            )
        except PyMongoError as exc:
            raise StoreError(f"更新密钥为已交付失败: {exc}") from exc
        return RedeemKey.model_validate(_strip_mongo_id(doc)) if doc else None

    def mark_key_pending_manual(
        self,
        key_code: str,
        *,
        buyer_input: Optional[dict[str, str]] = None,
        note: str = "",
    ) -> Optional[RedeemKey]:
        code = str(key_code or "").strip()
        if not code:
            return None
        update_set: dict[str, Any] = {
            "status": KeyStatus.PENDING_MANUAL.value,
            "locked_at": None,
        }
        if buyer_input is not None:
            update_set["buyer_input"] = {str(k): str(v) for k, v in buyer_input.items()}
        if note:
            update_set["note"] = str(note).strip()
        try:
            doc = self._get_db()["redeem_keys"].find_one_and_update(
                {"key_code": code, "status": KeyStatus.LOCKED.value},
                {"$set": update_set},
                return_document=ReturnDocument.AFTER,
            )
        except PyMongoError as exc:
            raise StoreError(f"更新密钥为人工处理中失败: {exc}") from exc
        return RedeemKey.model_validate(_strip_mongo_id(doc)) if doc else None

    def unlock_key_to_unused(
        self,
        key_code: str,
        *,
        expected_status: str = KeyStatus.LOCKED.value,
        note: str = "",
    ) -> Optional[RedeemKey]:
        code = str(key_code or "").strip()
        if not code:
            return None
        update_set: dict[str, Any] = {
            "status": KeyStatus.UNUSED.value,
            "locked_at": None,
        }
        if note:
            update_set["note"] = str(note).strip()
        try:
            doc = self._get_db()["redeem_keys"].find_one_and_update(
                {"key_code": code, "status": str(expected_status).strip().upper()},
                {"$set": update_set},
                return_document=ReturnDocument.AFTER,
            )
        except PyMongoError as exc:
            raise StoreError(f"解锁密钥失败: {exc}") from exc
        return RedeemKey.model_validate(_strip_mongo_id(doc)) if doc else None

    def void_key_atomic(
        self,
        key_code: str,
        *,
        note: str = "",
        allow_pending_manual: bool = False,
    ) -> Optional[RedeemKey]:
        code = str(key_code or "").strip()
        if not code:
            return None
        update_set: dict[str, Any] = {
            "status": KeyStatus.VOIDED.value,
            "locked_at": None,
        }
        if note:
            update_set["note"] = str(note).strip()
        allowed_statuses = [KeyStatus.UNUSED.value]
        if allow_pending_manual:
            allowed_statuses.append(KeyStatus.PENDING_MANUAL.value)
        status_filter: Any = {"$in": allowed_statuses} if len(allowed_statuses) > 1 else KeyStatus.UNUSED.value
        try:
            doc = self._get_db()["redeem_keys"].find_one_and_update(
                {"key_code": code, "status": status_filter},
                {"$set": update_set},
                return_document=ReturnDocument.AFTER,
            )
        except PyMongoError as exc:
            raise StoreError(f"作废密钥失败: {exc}") from exc
        return RedeemKey.model_validate(_strip_mongo_id(doc)) if doc else None

    def admin_update_key(
        self,
        key_code: str,
        *,
        status: Optional[str] = None,
        delivery_payload: Optional[str] = None,
        note: Optional[str] = None,
    ) -> Optional[RedeemKey]:
        """管理员统一维护单条 redeem_keys 记录（与自动采购共享同一张真源表）。"""
        code = str(key_code or "").strip()
        if not code:
            return None
        update_set: dict[str, Any] = {}
        if status is not None:
            norm_status = KeyStatus(str(status).strip().upper())
            update_set["status"] = norm_status.value
            if norm_status == KeyStatus.DELIVERED:
                update_set["redeemed_at"] = utc_now()
                update_set["locked_at"] = None
            elif norm_status != KeyStatus.LOCKED:
                update_set["locked_at"] = None
        if delivery_payload is not None:
            update_set["delivery_payload"] = str(delivery_payload)
        if note is not None:
            update_set["note"] = str(note).strip()
        if not update_set:
            return self.get_key(code)
        try:
            doc = self._get_db()["redeem_keys"].find_one_and_update(
                {"key_code": code},
                {"$set": update_set},
                return_document=ReturnDocument.AFTER,
            )
        except PyMongoError as exc:
            raise StoreError(f"更新密钥记录失败: {exc}") from exc
        return RedeemKey.model_validate(_strip_mongo_id(doc)) if doc else None

    def list_stuck_locked_keys(self, timeout_seconds: int = 60) -> list[RedeemKey]:
        cutoff = utc_now() - timedelta(seconds=max(1, int(timeout_seconds)))
        try:
            cursor = (
                self._get_db()["redeem_keys"]
                .find({"status": KeyStatus.LOCKED.value, "locked_at": {"$lte": cutoff}})
                .sort([("locked_at", ASCENDING)])
            )
            return [RedeemKey.model_validate(_strip_mongo_id(d)) for d in cursor]
        except PyMongoError as exc:
            raise StoreError(f"查询超时锁死密钥失败: {exc}") from exc

    def count_keys_summary(self) -> dict[str, int]:
        summary = {s.value: 0 for s in KeyStatus}
        try:
            pipeline = [{"$group": {"_id": "$status", "count": {"$sum": 1}}}]
            for row in self._get_db()["redeem_keys"].aggregate(pipeline):
                key = str(row.get("_id") or "")
                if key in summary:
                    summary[key] = int(row.get("count") or 0)
        except PyMongoError as exc:
            raise StoreError(f"统计密钥汇总失败: {exc}") from exc
        summary["TOTAL"] = sum(summary.values())
        return summary

    # ---------------- product_sources ----------------
    def upsert_source_binding(self, binding: ProductSourceBinding) -> ProductSourceBinding:
        now = utc_now()
        doc = binding.model_dump(mode="python")
        doc["updated_at"] = now
        if not doc.get("binding_id"):
            doc["binding_id"] = new_id("bnd")
        try:
            self._get_db()["product_sources"].replace_one(
                {"binding_id": doc["binding_id"]},
                doc,
                upsert=True,
            )
        except PyMongoError as exc:
            raise StoreError(f"保存货源绑定失败: {exc}") from exc
        return ProductSourceBinding.model_validate(doc)

    def delete_source_binding(self, binding_id: str) -> bool:
        bid = str(binding_id or "").strip()
        if not bid:
            return False
        try:
            res = self._get_db()["product_sources"].delete_one({"binding_id": bid})
            return res.deleted_count > 0
        except PyMongoError as exc:
            raise StoreError(f"删除货源绑定失败: {exc}") from exc

    def get_source_binding(self, binding_id: str) -> Optional[ProductSourceBinding]:
        bid = str(binding_id or "").strip()
        if not bid:
            return None
        try:
            doc = self._get_db()["product_sources"].find_one({"binding_id": bid})
        except PyMongoError as exc:
            raise StoreError(f"读取货源绑定失败: {exc}") from exc
        return ProductSourceBinding.model_validate(_strip_mongo_id(doc)) if doc else None

    def list_source_bindings(
        self,
        product_id: Optional[str] = None,
        *,
        enabled_only: bool = False,
    ) -> list[ProductSourceBinding]:
        query: dict[str, Any] = {}
        if product_id:
            query["product_id"] = str(product_id).strip()
        if enabled_only:
            query["enabled"] = True
        try:
            cursor = (
                self._get_db()["product_sources"]
                .find(query)
                .sort([("product_id", ASCENDING), ("priority", ASCENDING), ("binding_id", ASCENDING)])
            )
            return [ProductSourceBinding.model_validate(_strip_mongo_id(d)) for d in cursor]
        except PyMongoError as exc:
            raise StoreError(f"查询货源绑定列表失败: {exc}") from exc

    # ---------------- fulfillment_orders ----------------
    def create_order_attempt(self, order: FulfillmentOrder) -> FulfillmentOrder:
        doc = order.model_dump(mode="python")
        doc["status"] = OrderAttemptStatus(doc["status"]).value
        try:
            self._get_db()["fulfillment_orders"].insert_one(doc)
        except PyMongoError as exc:
            raise StoreError(f"写入采购日志失败: {exc}") from exc
        return FulfillmentOrder.model_validate(_strip_mongo_id(doc))

    def update_order_attempt(self, order_id: str, **fields: Any) -> Optional[FulfillmentOrder]:
        oid = str(order_id or "").strip()
        if not oid:
            return None
        update_set = dict(fields)
        if "status" in update_set and isinstance(update_set["status"], OrderAttemptStatus):
            update_set["status"] = update_set["status"].value
        update_set["updated_at"] = utc_now()
        try:
            doc = self._get_db()["fulfillment_orders"].find_one_and_update(
                {"order_id": oid},
                {"$set": update_set},
                return_document=ReturnDocument.AFTER,
            )
        except PyMongoError as exc:
            raise StoreError(f"更新采购日志失败: {exc}") from exc
        return FulfillmentOrder.model_validate(_strip_mongo_id(doc)) if doc else None

    def list_orders(
        self,
        *,
        request_id: Optional[str] = None,
        product_id: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 100,
    ) -> list[FulfillmentOrder]:
        query: dict[str, Any] = {}
        if request_id:
            query["request_id"] = str(request_id).strip()
        if product_id:
            query["product_id"] = str(product_id).strip()
        if status:
            st_parts = [s.strip().upper() for s in str(status).split(",") if s.strip()]
            if len(st_parts) == 1:
                query["status"] = st_parts[0]
            elif len(st_parts) > 1:
                query["status"] = {"$in": st_parts}
        cap = max(1, min(int(limit or 100), 500))
        try:
            cursor = (
                self._get_db()["fulfillment_orders"]
                .find(query)
                .sort([("created_at", DESCENDING)])
                .limit(cap)
            )
            return [FulfillmentOrder.model_validate(_strip_mongo_id(d)) for d in cursor]
        except PyMongoError as exc:
            raise StoreError(f"查询采购日志失败: {exc}") from exc

    def get_latest_success_order(self, request_id: str) -> Optional[FulfillmentOrder]:
        rid = str(request_id or "").strip()
        if not rid:
            return None
        try:
            doc = (
                self._get_db()["fulfillment_orders"]
                .find_one(
                    {"request_id": rid, "status": OrderAttemptStatus.SUCCESS.value},
                    sort=[("created_at", DESCENDING)],
                )
            )
        except PyMongoError as exc:
            raise StoreError(f"查询成功采购单失败: {exc}") from exc
        return FulfillmentOrder.model_validate(_strip_mongo_id(doc)) if doc else None

    # ---------------- local_stock_items ----------------
    def add_local_stock(
        self,
        product_id: str,
        lines: list[str],
        *,
        batch_id: str = "",
        note: str = "",
    ) -> int:
        pid = str(product_id or "").strip()
        if not pid:
            raise ValueError("product_id 不能为空")
        base_now = utc_now()
        docs: list[dict[str, Any]] = []
        seq = 0
        for raw in lines:
            content = str(raw or "").strip()
            if not content:
                continue
            item = LocalStockItem(
                product_id=pid,
                content=content,
                status=StockItemStatus.AVAILABLE,
                batch_id=str(batch_id or "").strip(),
                note=str(note or "").strip(),
                created_at=base_now + timedelta(microseconds=seq),
            )
            seq += 1
            doc = item.model_dump(mode="python")
            doc["status"] = StockItemStatus.AVAILABLE.value
            docs.append(doc)
        if not docs:
            return 0
        try:
            res = self._get_db()["local_stock_items"].insert_many(docs, ordered=True)
            return len(res.inserted_ids)
        except PyMongoError as exc:
            raise StoreError(f"导入自有库存失败: {exc}") from exc

    def count_local_stock(self, product_id: str) -> int:
        pid = str(product_id or "").strip()
        if not pid:
            return 0
        try:
            return int(
                self._get_db()["local_stock_items"].count_documents(
                    {"product_id": pid, "status": StockItemStatus.AVAILABLE.value}
                )
            )
        except PyMongoError as exc:
            raise StoreError(f"统计自有库存失败: {exc}") from exc

    def count_local_stock_all(self) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        try:
            pipeline = [
                {
                    "$group": {
                        "_id": {"product_id": "$product_id", "status": "$status"},
                        "count": {"$sum": 1},
                    }
                }
            ]
            for row in self._get_db()["local_stock_items"].aggregate(pipeline):
                pid = str(row["_id"].get("product_id") or "")
                st = str(row["_id"].get("status") or "")
                bucket = out.setdefault(pid, {"available": 0, "used": 0})
                if st == StockItemStatus.AVAILABLE.value:
                    bucket["available"] = int(row.get("count") or 0)
                elif st == StockItemStatus.USED.value:
                    bucket["used"] = int(row.get("count") or 0)
        except PyMongoError as exc:
            raise StoreError(f"汇总自有库存失败: {exc}") from exc
        return out

    def claim_local_stock_atomic(self, product_id: str, request_id: str) -> Optional[LocalStockItem]:
        pid = str(product_id or "").strip()
        rid = str(request_id or "").strip()
        if not pid or not rid:
            return None
        coll = self._get_db()["local_stock_items"]
        try:
            # 幂等优先：同一 request_id 已扣减过则直接原样回显
            existing = coll.find_one({"used_by_request_id": rid})
            if existing:
                return LocalStockItem.model_validate(_strip_mongo_id(existing))
            doc = coll.find_one_and_update(
                {"product_id": pid, "status": StockItemStatus.AVAILABLE.value},
                {
                    "$set": {
                        "status": StockItemStatus.USED.value,
                        "used_by_request_id": rid,
                        "used_at": utc_now(),
                    }
                },
                sort=[("created_at", ASCENDING), ("item_id", ASCENDING)],
                return_document=ReturnDocument.AFTER,
            )
            return LocalStockItem.model_validate(_strip_mongo_id(doc)) if doc else None
        except DuplicateKeyError:
            existing = coll.find_one({"used_by_request_id": rid})
            return LocalStockItem.model_validate(_strip_mongo_id(existing)) if existing else None
        except PyMongoError as exc:
            raise StoreError(f"原子扣减自有库存失败: {exc}") from exc

    def get_local_stock_by_request(self, request_id: str) -> Optional[LocalStockItem]:
        rid = str(request_id or "").strip()
        if not rid:
            return None
        try:
            doc = self._get_db()["local_stock_items"].find_one({"used_by_request_id": rid})
        except PyMongoError as exc:
            raise StoreError(f"查询自有库存记录失败: {exc}") from exc
        return LocalStockItem.model_validate(_strip_mongo_id(doc)) if doc else None

    def list_local_stock(
        self,
        product_id: Optional[str] = None,
        *,
        status: Optional[str] = None,
        limit: int = 100,
    ) -> list[LocalStockItem]:
        query: dict[str, Any] = {}
        if product_id:
            query["product_id"] = str(product_id).strip()
        if status:
            st_parts = [s.strip().upper() for s in str(status).split(",") if s.strip()]
            if len(st_parts) == 1:
                query["status"] = st_parts[0]
            elif len(st_parts) > 1:
                query["status"] = {"$in": st_parts}
        cap = max(1, min(int(limit or 100), 500))
        try:
            cursor = (
                self._get_db()["local_stock_items"]
                .find(query)
                .sort([("created_at", DESCENDING)])
                .limit(cap)
            )
            return [LocalStockItem.model_validate(_strip_mongo_id(d)) for d in cursor]
        except PyMongoError as exc:
            raise StoreError(f"查询自有库存列表失败: {exc}") from exc

    def delete_local_stock_item(self, item_id: str) -> bool:
        iid = str(item_id or "").strip()
        if not iid:
            return False
        try:
            res = self._get_db()["local_stock_items"].delete_one(
                {"item_id": iid, "status": StockItemStatus.AVAILABLE.value}
            )
            return res.deleted_count > 0
        except PyMongoError as exc:
            raise StoreError(f"删除自有库存失败: {exc}") from exc

    # ---------------- fulfillment_alerts ----------------
    def create_alert(self, alert: FulfillmentAlert) -> FulfillmentAlert:
        doc = alert.model_dump(mode="python")
        doc["level"] = alert.level.value
        try:
            self._get_db()["fulfillment_alerts"].insert_one(doc)
        except PyMongoError as exc:
            raise StoreError(f"写入告警失败: {exc}") from exc
        return FulfillmentAlert.model_validate(_strip_mongo_id(doc))

    def list_alerts(self, *, unacked_only: bool = False, limit: int = 50) -> list[FulfillmentAlert]:
        query: dict[str, Any] = {"acknowledged": False} if unacked_only else {}
        cap = max(1, min(int(limit or 50), 200))
        try:
            cursor = (
                self._get_db()["fulfillment_alerts"]
                .find(query)
                .sort([("created_at", DESCENDING)])
                .limit(cap)
            )
            return [FulfillmentAlert.model_validate(_strip_mongo_id(d)) for d in cursor]
        except PyMongoError as exc:
            raise StoreError(f"读取告警列表失败: {exc}") from exc

    def ack_alert(self, alert_id: str) -> bool:
        aid = str(alert_id or "").strip()
        if not aid:
            return False
        try:
            res = self._get_db()["fulfillment_alerts"].update_one(
                {"alert_id": aid},
                {"$set": {"acknowledged": True}},
            )
            return res.matched_count > 0
        except PyMongoError as exc:
            raise StoreError(f"确认告警失败: {exc}") from exc

    # ---------------- direct_buy_jobs & auto_refill_rules ----------------
    def create_direct_buy_job(self, job: DirectBuyJob) -> DirectBuyJob:
        doc = job.model_dump(mode="python")
        doc["status"] = DirectBuyStatus(doc["status"]).value
        doc["dest_type"] = DirectBuyDestType(doc["dest_type"]).value
        try:
            self._get_db()["direct_buy_jobs"].insert_one(doc)
        except PyMongoError as exc:
            raise StoreError(f"写入自营进货单失败: {exc}") from exc
        return DirectBuyJob.model_validate(_strip_mongo_id(doc))

    def get_direct_buy_job(self, job_id: str) -> Optional[DirectBuyJob]:
        jid = str(job_id or "").strip()
        if not jid:
            return None
        try:
            doc = self._get_db()["direct_buy_jobs"].find_one({"job_id": jid})
        except PyMongoError as exc:
            raise StoreError(f"查询自营进货单失败: {exc}") from exc
        return DirectBuyJob.model_validate(_strip_mongo_id(doc)) if doc else None

    def update_direct_buy_job(self, job_id: str, **fields: Any) -> Optional[DirectBuyJob]:
        jid = str(job_id or "").strip()
        if not jid:
            return None
        update_set = dict(fields)
        if "status" in update_set and isinstance(update_set["status"], DirectBuyStatus):
            update_set["status"] = update_set["status"].value
        if "dest_type" in update_set and isinstance(update_set["dest_type"], DirectBuyDestType):
            update_set["dest_type"] = update_set["dest_type"].value
        update_set["updated_at"] = utc_now()
        try:
            doc = self._get_db()["direct_buy_jobs"].find_one_and_update(
                {"job_id": jid},
                {"$set": update_set},
                return_document=ReturnDocument.AFTER,
            )
        except PyMongoError as exc:
            raise StoreError(f"更新自营进货单失败: {exc}") from exc
        return DirectBuyJob.model_validate(_strip_mongo_id(doc)) if doc else None

    def list_direct_buy_jobs(
        self,
        *,
        status: Optional[str] = None,
        platform: Optional[str] = None,
        rule_id: Optional[str] = None,
        limit: int = 100,
    ) -> list[DirectBuyJob]:
        query: dict[str, Any] = {}
        if status:
            st_parts = [s.strip().upper() for s in str(status).split(",") if s.strip()]
            if len(st_parts) == 1:
                query["status"] = st_parts[0]
            elif len(st_parts) > 1:
                query["status"] = {"$in": st_parts}
        if platform:
            query["platform"] = str(platform).strip()
        if rule_id:
            query["rule_id"] = str(rule_id).strip()
        cap = max(1, min(int(limit or 100), 300))
        try:
            cursor = (
                self._get_db()["direct_buy_jobs"]
                .find(query)
                .sort([("created_at", DESCENDING)])
                .limit(cap)
            )
            return [DirectBuyJob.model_validate(_strip_mongo_id(d)) for d in cursor]
        except PyMongoError as exc:
            raise StoreError(f"查询自营进货单列表失败: {exc}") from exc

    def upsert_auto_refill_rule(self, rule: AutoRefillRule) -> AutoRefillRule:
        now = utc_now()
        doc = rule.model_dump(mode="python")
        doc["dest_type"] = DirectBuyDestType(doc["dest_type"]).value
        doc["updated_at"] = now
        if not doc.get("rule_id"):
            doc["rule_id"] = new_id("rfl")
        try:
            self._get_db()["auto_refill_rules"].replace_one(
                {"rule_id": doc["rule_id"]},
                doc,
                upsert=True,
            )
        except PyMongoError as exc:
            raise StoreError(f"保存自动补货规则失败: {exc}") from exc
        return AutoRefillRule.model_validate(doc)

    def get_auto_refill_rule(self, rule_id: str) -> Optional[AutoRefillRule]:
        rid = str(rule_id or "").strip()
        if not rid:
            return None
        try:
            doc = self._get_db()["auto_refill_rules"].find_one({"rule_id": rid})
        except PyMongoError as exc:
            raise StoreError(f"查询自动补货规则失败: {exc}") from exc
        return AutoRefillRule.model_validate(_strip_mongo_id(doc)) if doc else None

    def list_auto_refill_rules(self, *, enabled_only: bool = False) -> list[AutoRefillRule]:
        query: dict[str, Any] = {"enabled": True} if enabled_only else {}
        try:
            cursor = (
                self._get_db()["auto_refill_rules"]
                .find(query)
                .sort([("created_at", DESCENDING)])
            )
            return [AutoRefillRule.model_validate(_strip_mongo_id(d)) for d in cursor]
        except PyMongoError as exc:
            raise StoreError(f"查询自动补货规则列表失败: {exc}") from exc

    def delete_auto_refill_rule(self, rule_id: str) -> bool:
        rid = str(rule_id or "").strip()
        if not rid:
            return False
        try:
            res = self._get_db()["auto_refill_rules"].delete_one({"rule_id": rid})
            return res.deleted_count > 0
        except PyMongoError as exc:
            raise StoreError(f"删除自动补货规则失败: {exc}") from exc


class MemoryFulfillmentStore:
    """线程安全的纯内存履约仓储（与 MongoFulfillmentStore 保持完全一致的原子语义，专供测试与离线验证）。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._keys: dict[str, RedeemKey] = {}
        self._bindings: dict[str, ProductSourceBinding] = {}
        self._orders: dict[str, FulfillmentOrder] = {}
        self._stock: dict[str, LocalStockItem] = {}
        self._alerts: dict[str, FulfillmentAlert] = {}
        self._direct_buys: dict[str, DirectBuyJob] = {}
        self._refill_rules: dict[str, AutoRefillRule] = {}

    def ping(self) -> None:
        return None

    def close(self) -> None:
        return None

    def insert_keys(self, keys: list[RedeemKey]) -> int:
        with self._lock:
            for k in keys:
                if k.key_code in self._keys:
                    raise StoreError(f"重复密钥: {k.key_code}")
            for k in keys:
                self._keys[k.key_code] = k.model_copy(deep=True)
            return len(keys)

    def get_key(self, key_code: str) -> Optional[RedeemKey]:
        with self._lock:
            found = self._keys.get(str(key_code or "").strip())
            return found.model_copy(deep=True) if found else None

    def list_keys(
        self,
        *,
        product_id: Optional[str] = None,
        status: Optional[str] = None,
        batch_id: Optional[str] = None,
        q: Optional[str] = None,
        limit: int = 100,
    ) -> list[RedeemKey]:
        with self._lock:
            rows = list(self._keys.values())
            if product_id:
                rows = [r for r in rows if r.product_id == product_id.strip()]
            if status:
                st_set = {s.strip().upper() for s in str(status).split(",") if s.strip()}
                if st_set:
                    rows = [r for r in rows if r.status.value in st_set]
            if batch_id:
                rows = [r for r in rows if r.batch_id == batch_id.strip()]
            if q and q.strip():
                kw = q.strip().lower()
                rows = [
                    r
                    for r in rows
                    if kw in r.key_code.lower()
                    or kw in r.product_id.lower()
                    or kw in r.batch_id.lower()
                    or kw in r.channel.lower()
                    or kw in r.note.lower()
                ]
            rows.sort(key=lambda r: r.created_at, reverse=True)
            return [r.model_copy(deep=True) for r in rows[: max(1, limit)]]

    def lock_key_for_redeem(
        self,
        key_code: str,
        *,
        redeem_ip: str = "",
        buyer_input: Optional[dict[str, str]] = None,
    ) -> Optional[RedeemKey]:
        with self._lock:
            row = self._keys.get(str(key_code or "").strip())
            if not row or row.status != KeyStatus.UNUSED:
                return None
            row.status = KeyStatus.LOCKED
            row.locked_at = utc_now()
            row.redeem_ip = str(redeem_ip or "").strip()
            if buyer_input is not None:
                row.buyer_input = {str(k): str(v) for k, v in buyer_input.items()}
            return row.model_copy(deep=True)

    def mark_key_delivered(
        self,
        key_code: str,
        *,
        delivery_payload: str,
        fulfillment_order_id: str = "",
        note: str = "",
    ) -> Optional[RedeemKey]:
        with self._lock:
            row = self._keys.get(str(key_code or "").strip())
            if not row or row.status not in (KeyStatus.LOCKED, KeyStatus.PENDING_MANUAL):
                return None
            row.status = KeyStatus.DELIVERED
            row.delivery_payload = str(delivery_payload or "")
            row.redeemed_at = utc_now()
            row.locked_at = None
            if fulfillment_order_id:
                row.fulfillment_order_id = str(fulfillment_order_id).strip()
            if note:
                row.note = str(note).strip()
            return row.model_copy(deep=True)

    def mark_key_pending_manual(
        self,
        key_code: str,
        *,
        buyer_input: Optional[dict[str, str]] = None,
        note: str = "",
    ) -> Optional[RedeemKey]:
        with self._lock:
            row = self._keys.get(str(key_code or "").strip())
            if not row or row.status != KeyStatus.LOCKED:
                return None
            row.status = KeyStatus.PENDING_MANUAL
            row.locked_at = None
            if buyer_input is not None:
                row.buyer_input = {str(k): str(v) for k, v in buyer_input.items()}
            if note:
                row.note = str(note).strip()
            return row.model_copy(deep=True)

    def unlock_key_to_unused(
        self,
        key_code: str,
        *,
        expected_status: str = KeyStatus.LOCKED.value,
        note: str = "",
    ) -> Optional[RedeemKey]:
        with self._lock:
            row = self._keys.get(str(key_code or "").strip())
            if not row or row.status.value != str(expected_status).strip().upper():
                return None
            row.status = KeyStatus.UNUSED
            row.locked_at = None
            if note:
                row.note = str(note).strip()
            return row.model_copy(deep=True)

    def void_key_atomic(
        self,
        key_code: str,
        *,
        note: str = "",
        allow_pending_manual: bool = False,
    ) -> Optional[RedeemKey]:
        with self._lock:
            row = self._keys.get(str(key_code or "").strip())
            allowed = (KeyStatus.UNUSED, KeyStatus.PENDING_MANUAL) if allow_pending_manual else (KeyStatus.UNUSED,)
            if not row or row.status not in allowed:
                return None
            row.status = KeyStatus.VOIDED
            row.locked_at = None
            if note:
                row.note = str(note).strip()
            return row.model_copy(deep=True)

    def admin_update_key(
        self,
        key_code: str,
        *,
        status: Optional[str] = None,
        delivery_payload: Optional[str] = None,
        note: Optional[str] = None,
    ) -> Optional[RedeemKey]:
        with self._lock:
            row = self._keys.get(str(key_code or "").strip())
            if not row:
                return None
            if status is not None:
                norm_status = KeyStatus(str(status).strip().upper())
                row.status = norm_status
                if norm_status == KeyStatus.DELIVERED:
                    row.redeemed_at = utc_now()
                    row.locked_at = None
                elif norm_status != KeyStatus.LOCKED:
                    row.locked_at = None
            if delivery_payload is not None:
                row.delivery_payload = str(delivery_payload)
            if note is not None:
                row.note = str(note).strip()
            return row.model_copy(deep=True)

    def list_stuck_locked_keys(self, timeout_seconds: int = 60) -> list[RedeemKey]:
        cutoff = utc_now() - timedelta(seconds=max(1, int(timeout_seconds)))
        with self._lock:
            rows = [
                r.model_copy(deep=True)
                for r in self._keys.values()
                if r.status == KeyStatus.LOCKED
                and r.locked_at is not None
                and (_ensure_utc(r.locked_at) or cutoff) <= cutoff
            ]
            rows.sort(key=lambda r: r.locked_at or cutoff)
            return rows

    def count_keys_summary(self) -> dict[str, int]:
        summary = {s.value: 0 for s in KeyStatus}
        with self._lock:
            for r in self._keys.values():
                summary[r.status.value] = summary.get(r.status.value, 0) + 1
        summary["TOTAL"] = sum(summary.values())
        return summary

    def upsert_source_binding(self, binding: ProductSourceBinding) -> ProductSourceBinding:
        with self._lock:
            copied = binding.model_copy(deep=True)
            copied.updated_at = utc_now()
            self._bindings[copied.binding_id] = copied
            return copied.model_copy(deep=True)

    def delete_source_binding(self, binding_id: str) -> bool:
        with self._lock:
            return self._bindings.pop(str(binding_id or "").strip(), None) is not None

    def get_source_binding(self, binding_id: str) -> Optional[ProductSourceBinding]:
        with self._lock:
            row = self._bindings.get(str(binding_id or "").strip())
            return row.model_copy(deep=True) if row else None

    def list_source_bindings(
        self,
        product_id: Optional[str] = None,
        *,
        enabled_only: bool = False,
    ) -> list[ProductSourceBinding]:
        with self._lock:
            rows = list(self._bindings.values())
            if product_id:
                rows = [r for r in rows if r.product_id == product_id.strip()]
            if enabled_only:
                rows = [r for r in rows if r.enabled]
            rows.sort(key=lambda r: (r.product_id, r.priority, r.binding_id))
            return [r.model_copy(deep=True) for r in rows]

    def create_order_attempt(self, order: FulfillmentOrder) -> FulfillmentOrder:
        with self._lock:
            copied = order.model_copy(deep=True)
            self._orders[copied.order_id] = copied
            return copied.model_copy(deep=True)

    def update_order_attempt(self, order_id: str, **fields: Any) -> Optional[FulfillmentOrder]:
        with self._lock:
            row = self._orders.get(str(order_id or "").strip())
            if not row:
                return None
            data = row.model_dump(mode="python")
            data.update(fields)
            data["updated_at"] = utc_now()
            updated = FulfillmentOrder.model_validate(data)
            self._orders[updated.order_id] = updated
            return updated.model_copy(deep=True)

    def list_orders(
        self,
        *,
        request_id: Optional[str] = None,
        product_id: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 100,
    ) -> list[FulfillmentOrder]:
        with self._lock:
            rows = list(self._orders.values())
            if request_id:
                rows = [r for r in rows if r.request_id == request_id.strip()]
            if product_id:
                rows = [r for r in rows if r.product_id == product_id.strip()]
            if status:
                st_set = {s.strip().upper() for s in str(status).split(",") if s.strip()}
                if st_set:
                    rows = [r for r in rows if r.status.value in st_set]
            rows.sort(key=lambda r: r.created_at, reverse=True)
            return [r.model_copy(deep=True) for r in rows[: max(1, limit)]]

    def get_latest_success_order(self, request_id: str) -> Optional[FulfillmentOrder]:
        rid = str(request_id or "").strip()
        with self._lock:
            rows = [
                r
                for r in self._orders.values()
                if r.request_id == rid and r.status == OrderAttemptStatus.SUCCESS
            ]
            if not rows:
                return None
            rows.sort(key=lambda r: r.created_at, reverse=True)
            return rows[0].model_copy(deep=True)

    def add_local_stock(
        self,
        product_id: str,
        lines: list[str],
        *,
        batch_id: str = "",
        note: str = "",
    ) -> int:
        pid = str(product_id or "").strip()
        if not pid:
            raise ValueError("product_id 不能为空")
        added = 0
        base_now = utc_now()
        with self._lock:
            for raw in lines:
                content = str(raw or "").strip()
                if not content:
                    continue
                item = LocalStockItem(
                    product_id=pid,
                    content=content,
                    status=StockItemStatus.AVAILABLE,
                    batch_id=str(batch_id or "").strip(),
                    note=str(note or "").strip(),
                    created_at=base_now + timedelta(microseconds=added),
                )
                self._stock[item.item_id] = item
                added += 1
        return added

    def count_local_stock(self, product_id: str) -> int:
        pid = str(product_id or "").strip()
        with self._lock:
            return sum(
                1
                for s in self._stock.values()
                if s.product_id == pid and s.status == StockItemStatus.AVAILABLE
            )

    def count_local_stock_all(self) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        with self._lock:
            for s in self._stock.values():
                bucket = out.setdefault(s.product_id, {"available": 0, "used": 0})
                if s.status == StockItemStatus.AVAILABLE:
                    bucket["available"] += 1
                elif s.status == StockItemStatus.USED:
                    bucket["used"] += 1
        return out

    def claim_local_stock_atomic(self, product_id: str, request_id: str) -> Optional[LocalStockItem]:
        pid = str(product_id or "").strip()
        rid = str(request_id or "").strip()
        if not pid or not rid:
            return None
        with self._lock:
            for s in self._stock.values():
                if s.used_by_request_id == rid:
                    return s.model_copy(deep=True)
            candidates = [
                s
                for s in self._stock.values()
                if s.product_id == pid and s.status == StockItemStatus.AVAILABLE
            ]
            if not candidates:
                return None
            candidates.sort(key=lambda s: (s.created_at, s.item_id))
            picked = candidates[0]
            picked.status = StockItemStatus.USED
            picked.used_by_request_id = rid
            picked.used_at = utc_now()
            return picked.model_copy(deep=True)

    def get_local_stock_by_request(self, request_id: str) -> Optional[LocalStockItem]:
        rid = str(request_id or "").strip()
        with self._lock:
            for s in self._stock.values():
                if s.used_by_request_id == rid:
                    return s.model_copy(deep=True)
        return None

    def list_local_stock(
        self,
        product_id: Optional[str] = None,
        *,
        status: Optional[str] = None,
        limit: int = 100,
    ) -> list[LocalStockItem]:
        with self._lock:
            rows = list(self._stock.values())
            if product_id:
                rows = [r for r in rows if r.product_id == product_id.strip()]
            if status:
                st_set = {s.strip().upper() for s in str(status).split(",") if s.strip()}
                if st_set:
                    rows = [r for r in rows if r.status.value in st_set]
            rows.sort(key=lambda r: r.created_at, reverse=True)
            return [r.model_copy(deep=True) for r in rows[: max(1, limit)]]

    def delete_local_stock_item(self, item_id: str) -> bool:
        with self._lock:
            row = self._stock.get(str(item_id or "").strip())
            if not row or row.status != StockItemStatus.AVAILABLE:
                return False
            del self._stock[row.item_id]
            return True

    def create_alert(self, alert: FulfillmentAlert) -> FulfillmentAlert:
        with self._lock:
            copied = alert.model_copy(deep=True)
            self._alerts[copied.alert_id] = copied
            return copied.model_copy(deep=True)

    def list_alerts(self, *, unacked_only: bool = False, limit: int = 50) -> list[FulfillmentAlert]:
        with self._lock:
            rows = [
                a for a in self._alerts.values() if (not unacked_only or not a.acknowledged)
            ]
            rows.sort(key=lambda a: a.created_at, reverse=True)
            return [a.model_copy(deep=True) for a in rows[: max(1, limit)]]

    def ack_alert(self, alert_id: str) -> bool:
        with self._lock:
            row = self._alerts.get(str(alert_id or "").strip())
            if not row:
                return False
            row.acknowledged = True
            return True

    def create_direct_buy_job(self, job: DirectBuyJob) -> DirectBuyJob:
        with self._lock:
            copied = job.model_copy(deep=True)
            self._direct_buys[copied.job_id] = copied
            return copied.model_copy(deep=True)

    def get_direct_buy_job(self, job_id: str) -> Optional[DirectBuyJob]:
        with self._lock:
            row = self._direct_buys.get(str(job_id or "").strip())
            return row.model_copy(deep=True) if row else None

    def update_direct_buy_job(self, job_id: str, **fields: Any) -> Optional[DirectBuyJob]:
        with self._lock:
            row = self._direct_buys.get(str(job_id or "").strip())
            if not row:
                return None
            data = row.model_dump(mode="python")
            data.update(fields)
            data["updated_at"] = utc_now()
            updated = DirectBuyJob.model_validate(data)
            self._direct_buys[updated.job_id] = updated
            return updated.model_copy(deep=True)

    def list_direct_buy_jobs(
        self,
        *,
        status: Optional[str] = None,
        platform: Optional[str] = None,
        rule_id: Optional[str] = None,
        limit: int = 100,
    ) -> list[DirectBuyJob]:
        with self._lock:
            rows = list(self._direct_buys.values())
            if status:
                st_set = {s.strip().upper() for s in str(status).split(",") if s.strip()}
                if st_set:
                    rows = [r for r in rows if r.status.value in st_set]
            if platform:
                rows = [r for r in rows if r.platform == platform.strip()]
            if rule_id:
                rows = [r for r in rows if r.rule_id == rule_id.strip()]
            rows.sort(key=lambda r: r.created_at, reverse=True)
            return [r.model_copy(deep=True) for r in rows[: max(1, limit)]]

    def upsert_auto_refill_rule(self, rule: AutoRefillRule) -> AutoRefillRule:
        with self._lock:
            copied = rule.model_copy(deep=True)
            copied.updated_at = utc_now()
            self._refill_rules[copied.rule_id] = copied
            return copied.model_copy(deep=True)

    def get_auto_refill_rule(self, rule_id: str) -> Optional[AutoRefillRule]:
        with self._lock:
            row = self._refill_rules.get(str(rule_id or "").strip())
            return row.model_copy(deep=True) if row else None

    def list_auto_refill_rules(self, *, enabled_only: bool = False) -> list[AutoRefillRule]:
        with self._lock:
            rows = [r for r in self._refill_rules.values() if (not enabled_only or r.enabled)]
            rows.sort(key=lambda r: r.created_at, reverse=True)
            return [r.model_copy(deep=True) for r in rows]

    def delete_auto_refill_rule(self, rule_id: str) -> bool:
        with self._lock:
            return self._refill_rules.pop(str(rule_id or "").strip(), None) is not None
