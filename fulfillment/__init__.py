# -*- coding: utf-8 -*-
"""核心履约流转引擎（密钥状态机 + 多源优先级采购编排 + 统一平台适配器 + 自有库存）。"""
from __future__ import annotations

from fulfillment.adapters import ADAPTER_REGISTRY, create_adapter, list_adapter_metadata
from fulfillment.notify import AlertNotifier
from fulfillment.ops import FulfillmentOpsService
from fulfillment.procurement import ProcurementEngine
from fulfillment.redeem import RedeemService, normalize_key_code
from fulfillment.session_keeper import ChannelSessionKeeper, SessionProbeResult
from fulfillment.schema import (
    AlertLevel,
    BalanceResult,
    FulfillmentAlert,
    FulfillmentOrder,
    FulfillmentResult,
    FulfillmentStatus,
    KeyStatus,
    LocalStockItem,
    OrderAttemptStatus,
    ProductSourceBinding,
    PurchaseOutcome,
    PurchaseResult,
    QuoteResult,
    RedeemKey,
    StockItemStatus,
)
from fulfillment.store import (
    FulfillmentStoreProtocol,
    MemoryFulfillmentStore,
    MongoFulfillmentStore,
)

__all__ = [
    "ADAPTER_REGISTRY",
    "AlertLevel",
    "AlertNotifier",
    "BalanceResult",
    "ChannelSessionKeeper",
    "FulfillmentAlert",
    "FulfillmentOpsService",
    "FulfillmentOrder",
    "FulfillmentResult",
    "FulfillmentStatus",
    "FulfillmentStoreProtocol",
    "KeyStatus",
    "LocalStockItem",
    "MemoryFulfillmentStore",
    "MongoFulfillmentStore",
    "OrderAttemptStatus",
    "ProcurementEngine",
    "ProductSourceBinding",
    "PurchaseOutcome",
    "PurchaseResult",
    "QuoteResult",
    "RedeemKey",
    "RedeemService",
    "SessionProbeResult",
    "StockItemStatus",
    "create_adapter",
    "list_adapter_metadata",
    "normalize_key_code",
]
