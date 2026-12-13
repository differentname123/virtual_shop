# -*- coding: utf-8 -*-
"""履约与多源采购核心数据模型（单一契约源，严格枚举与 Fail-Closed 语义）。"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator


def utc_now() -> datetime:
    """统一使用带时区的 UTC 时间戳，避免跨主机时钟漂移与时区混淆。"""
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    """生成带前缀的短唯一标识。"""
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


class KeyStatus(str, Enum):
    """提货密钥生命周期状态机（严格 1 密钥 = 1 件）。"""

    UNUSED = "UNUSED"
    LOCKED = "LOCKED"
    DELIVERED = "DELIVERED"
    PENDING_MANUAL = "PENDING_MANUAL"
    VOIDED = "VOIDED"


class PurchaseOutcome(str, Enum):
    """上游单次采购调用的严格三态结果，决定采购引擎是否允许自动切换下一个货源。"""

    SUCCESS = "SUCCESS"          # 已确认出货，立即落库交付，停止切换
    NOT_CHARGED = "NOT_CHARGED"  # 确定未扣款（无货/拒绝/不支持自动买），允许尝试下一优先级货源
    AMBIGUOUS = "AMBIGUOUS"      # 超时/断网/状态不明（可能已扣款），严禁切换下一货源，防双花


class OrderAttemptStatus(str, Enum):
    """单次采购尝试的审计日志状态。"""

    ATTEMPTING = "ATTEMPTING"
    SUCCESS = "SUCCESS"
    SKIPPED_OVERPRICE = "SKIPPED_OVERPRICE"
    SKIPPED_CURRENCY_MISMATCH = "SKIPPED_CURRENCY_MISMATCH"
    SKIPPED_NO_STOCK = "SKIPPED_NO_STOCK"
    SKIPPED_QUOTE_ERROR = "SKIPPED_QUOTE_ERROR"
    FAILED = "FAILED"
    UNKNOWN_TIMEOUT = "UNKNOWN_TIMEOUT"


class FulfillmentStatus(str, Enum):
    """采购引擎向上游调用方（密钥提货或未来直购 API）返回的统一状态。"""

    SUCCESS = "SUCCESS"              # 已成功拿到货（display_text 已先落库）
    PENDING_CHECK = "PENDING_CHECK"  # 上游结果不明，已中止切换并告警，待人工核查
    UNAVAILABLE = "UNAVAILABLE"      # 所有启用货源均未扣款且无法出货，可安全回滚密钥为 UNUSED


class StockItemStatus(str, Enum):
    """自有库存卡密状态。"""

    AVAILABLE = "AVAILABLE"
    USED = "USED"
    DISABLED = "DISABLED"


class AlertLevel(str, Enum):
    """运营异常告警等级。"""

    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


class QuoteResult(BaseModel):
    """各平台适配器向上返回的统一询价契约。"""

    model_config = ConfigDict(extra="ignore")

    available: bool
    unit_price: Optional[float] = None
    currency: str = ""
    stock: Optional[int] = None
    title: str = ""
    raw_payload: dict[str, Any] = Field(default_factory=dict)
    error_code: str = ""
    error_msg: str = ""

    @field_validator("currency", mode="before")
    @classmethod
    def _clean_currency(cls, value: Any) -> str:
        return str(value or "").strip().upper()


class PurchaseResult(BaseModel):
    """各平台适配器向上返回的统一下单/查单契约。"""

    model_config = ConfigDict(extra="ignore")

    outcome: PurchaseOutcome
    display_text: str = ""
    raw_payload: dict[str, Any] = Field(default_factory=dict)
    upstream_order_id: str = ""
    actual_cost: Optional[float] = None
    currency: str = ""
    error_code: str = ""
    error_msg: str = ""
    low_balance: bool = False

    @field_validator("currency", mode="before")
    @classmethod
    def _clean_currency(cls, value: Any) -> str:
        return str(value or "").strip().upper()


class BalanceResult(BaseModel):
    """各平台适配器向上返回的统一连通性/余额探测契约。"""

    model_config = ConfigDict(extra="ignore")

    ok: bool
    balance: Optional[float] = None
    currency: str = ""
    account_name: str = ""
    message: str = ""
    raw_payload: dict[str, Any] = Field(default_factory=dict)

    @field_validator("currency", mode="before")
    @classmethod
    def _clean_currency(cls, value: Any) -> str:
        return str(value or "").strip().upper()


class FulfillmentResult(BaseModel):
    """采购引擎向上返回的统一出货结果（完全不知道密钥或前台细节）。"""

    model_config = ConfigDict(extra="ignore")

    status: FulfillmentStatus
    display_text: str = ""
    upstream_id: str = ""
    adapter_type: str = ""
    upstream_order_id: str = ""
    actual_cost: Optional[float] = None
    currency: str = ""
    order_id: str = ""
    message: str = ""
    attempts: list[dict[str, Any]] = Field(default_factory=list)


class RedeemKey(BaseModel):
    """提货密钥实体（纯随机高熵串，1 对 1 绑定商品 slug）。"""

    model_config = ConfigDict(extra="ignore")

    key_code: str = Field(..., min_length=6, max_length=128)
    product_id: str = Field(..., min_length=1, max_length=128)
    status: KeyStatus = KeyStatus.UNUSED
    channel: str = ""
    batch_id: str = ""
    created_at: datetime = Field(default_factory=utc_now)
    locked_at: Optional[datetime] = None
    redeemed_at: Optional[datetime] = None
    buyer_input: dict[str, str] = Field(default_factory=dict)
    delivery_payload: str = ""
    fulfillment_order_id: str = ""
    redeem_ip: str = ""
    note: str = ""

    @field_validator("key_code", "product_id", "channel", "batch_id", "fulfillment_order_id", "redeem_ip", "note", mode="before")
    @classmethod
    def _strip_text(cls, value: Any) -> str:
        return str(value or "").strip()


class ProductSourceBinding(BaseModel):
    """商品与上游货源的 1 对 N 优先级绑定规则（不含密钥凭证，凭证统一保存在本地配置文件）。"""

    model_config = ConfigDict(extra="ignore")

    binding_id: str = Field(default_factory=lambda: new_id("bnd"))
    product_id: str = Field(..., min_length=1, max_length=128)
    priority: int = Field(default=1, ge=1, le=999)
    adapter_type: str = Field(..., min_length=1, max_length=64)
    upstream_id: str = ""
    remote_sku_id: str = ""
    max_cost: float = Field(default=0.0, ge=0.0)
    cost_currency: str = "CNY"
    low_stock_threshold: int = Field(default=0, ge=0, le=10000)
    enabled: bool = True
    note: str = ""
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @field_validator("binding_id", "product_id", "adapter_type", "upstream_id", "remote_sku_id", "note", mode="before")
    @classmethod
    def _strip_text(cls, value: Any) -> str:
        return str(value or "").strip()

    @field_validator("cost_currency", mode="before")
    @classmethod
    def _clean_cost_currency(cls, value: Any) -> str:
        cleaned = str(value or "").strip().upper()
        return cleaned or "CNY"


class FulfillmentOrder(BaseModel):
    """单次采购尝试与出货事实凭证（先落库后交付，宕机不丢货）。"""

    model_config = ConfigDict(extra="ignore")

    order_id: str = Field(default_factory=lambda: new_id("ord"))
    request_id: str = Field(..., min_length=1, max_length=160)
    product_id: str = Field(..., min_length=1, max_length=128)
    binding_id: str = ""
    priority: int = 1
    adapter_type: str = ""
    upstream_id: str = ""
    remote_sku_id: str = ""
    status: OrderAttemptStatus = OrderAttemptStatus.ATTEMPTING
    quoted_price: Optional[float] = None
    quoted_currency: str = ""
    actual_cost: Optional[float] = None
    currency: str = ""
    upstream_order_id: str = ""
    display_text: str = ""
    raw_payload: dict[str, Any] = Field(default_factory=dict)
    error_code: str = ""
    error_msg: str = ""
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class LocalStockItem(BaseModel):
    """自有库存适配器的私有库存条目（按单原子扣减）。"""

    model_config = ConfigDict(extra="ignore")

    item_id: str = Field(default_factory=lambda: new_id("stk"))
    product_id: str = Field(..., min_length=1, max_length=128)
    content: str = Field(..., min_length=1)
    status: StockItemStatus = StockItemStatus.AVAILABLE
    batch_id: str = ""
    note: str = ""
    used_by_request_id: str = ""
    created_at: datetime = Field(default_factory=utc_now)
    used_at: Optional[datetime] = None


class FulfillmentAlert(BaseModel):
    """履约异常与待人工处理通知事件。"""

    model_config = ConfigDict(extra="ignore")

    alert_id: str = Field(default_factory=lambda: new_id("alt"))
    level: AlertLevel = AlertLevel.WARNING
    category: str = ""
    title: str = ""
    message: str = ""
    product_id: str = ""
    request_id: str = ""
    upstream_id: str = ""
    acknowledged: bool = False
    created_at: datetime = Field(default_factory=utc_now)
    details: dict[str, Any] = Field(default_factory=dict)
