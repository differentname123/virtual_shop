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


class DirectBuyStatus(str, Enum):
    """自营直采进货单生命周期状态机（严格幂等，防重复入库与漏卡）。"""

    AWAITING_PAYMENT = "AWAITING_PAYMENT"      # 已在平台建单并拿到支付链接，等待付款
    AWAITING_TRADE_NO = "AWAITING_TRADE_NO"    # 平台需在网页下单（如链动），待回填单号触发自动提卡
    COMPLETED = "COMPLETED"                    # 已确认付款 + 提卡数量核验通过 + 已自动入库
    PARTIAL_AUDIT = "PARTIAL_AUDIT"            # 已拿到卡密但数量不符或目标入库未确认（卡密已落库不丢）
    EXPIRED = "EXPIRED"                        # 超时未付款已停止轮询
    CANCELLED = "CANCELLED"                    # 人工取消或平台已关闭/退款
    FAILED = "FAILED"                          # 建单失败或不可恢复异常


class DirectBuyDestType(str, Enum):
    """自营直采卡密自动入库去向（绝不走代理铺货，确保 100% 自营产权）。"""

    LOCAL_STOCK = "LOCAL_STOCK"        # 放入独立站自有现卡池（local_stock）
    CHANNEL_SHELF = "CHANNEL_SHELF"    # 直接灌入自己的自营 16688 / 链动货架（严禁 is_proxy=True）
    RECORD_ONLY = "RECORD_ONLY"        # 仅保存在进货台账中，随时复制导出


class DirectBuyJob(BaseModel):
    """自营直采自动计量进货单（从询价控价 → 建单 → 派发付款 → 轮询提卡 → 验数入库全链路真源）。"""

    model_config = ConfigDict(extra="ignore")

    job_id: str = Field(default_factory=lambda: new_id("dbuy"))
    platform: str = Field(..., min_length=1, max_length=32)  # faka_16688 | ldxp
    source_goods_id: str = Field(..., min_length=1, max_length=128)
    source_goods_name: str = ""
    source_shop_no: str = ""
    source_item_url: str = ""
    quantity: int = Field(default=1, ge=1, le=200)
    unit_price: Optional[float] = None
    fee: float = 0.0
    total_amount: Optional[float] = None
    currency: str = "CNY"
    max_unit_cost: float = Field(default=0.0, ge=0.0)
    budget_cap: float = Field(default=0.0, ge=0.0)
    contact_email: str = ""
    pay_channel: str = "alipay"
    visitor_key: str = ""
    trade_no: str = ""
    pay_url: str = ""
    alipay_scheme: str = ""
    dest_type: DirectBuyDestType = DirectBuyDestType.LOCAL_STOCK
    dest_product_id: str = ""
    dest_account_id: str = ""
    dest_goods_id: str = ""
    dest_label: str = ""
    rule_id: str = ""
    status: DirectBuyStatus = DirectBuyStatus.AWAITING_PAYMENT
    pay_dispatch_mode: str = "wechat_manual"  # wechat_manual | paybox_webhook | paybox_fallback_wechat
    paybox_status: str = ""
    fetched_cards: list[str] = Field(default_factory=list)
    fetched_instruction: str = ""
    expected_cards: int = Field(default=1, ge=1, le=200)
    imported_count: int = 0
    count_mismatch: bool = False
    destination_synced: bool = False
    error_msg: str = ""
    ttl_minutes: int = Field(default=20, ge=1, le=120)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    paid_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None

    @field_validator(
        "job_id",
        "platform",
        "source_goods_id",
        "source_goods_name",
        "source_shop_no",
        "source_item_url",
        "contact_email",
        "pay_channel",
        "visitor_key",
        "trade_no",
        "pay_url",
        "alipay_scheme",
        "dest_product_id",
        "dest_account_id",
        "dest_goods_id",
        "dest_label",
        "rule_id",
        "pay_dispatch_mode",
        "paybox_status",
        "error_msg",
        mode="before",
    )
    @classmethod
    def _strip_direct_buy_text(cls, value: Any) -> str:
        return str(value or "").strip()


class AutoRefillRule(BaseModel):
    """低库存自动计量补货规则：库存低于阈值时自动按批量、限价与预算上限建单。"""

    model_config = ConfigDict(extra="ignore")

    rule_id: str = Field(default_factory=lambda: new_id("rfl"))
    name: str = ""
    enabled: bool = True
    source_platform: str = Field(..., min_length=1, max_length=32)  # faka_16688 | ldxp
    source_goods_id: str = Field(..., min_length=1, max_length=128)
    source_goods_name: str = ""
    dest_type: DirectBuyDestType = DirectBuyDestType.LOCAL_STOCK
    dest_product_id: str = ""
    dest_account_id: str = ""
    dest_goods_id: str = ""
    dest_label: str = ""
    min_stock: int = Field(default=5, ge=0, le=5000)
    refill_qty: int = Field(default=10, ge=1, le=200)
    max_unit_cost: float = Field(default=0.0, ge=0.0)
    budget_cap: float = Field(default=0.0, ge=0.0)
    contact_email: str = ""
    pay_channel: str = "alipay"
    last_stock_seen: Optional[int] = None
    last_checked_at: Optional[datetime] = None
    last_triggered_at: Optional[datetime] = None
    last_job_id: str = ""
    last_note: str = ""
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    @field_validator(
        "rule_id",
        "name",
        "source_platform",
        "source_goods_id",
        "source_goods_name",
        "dest_product_id",
        "dest_account_id",
        "dest_goods_id",
        "dest_label",
        "contact_email",
        "pay_channel",
        "last_job_id",
        "last_note",
        mode="before",
    )
    @classmethod
    def _strip_refill_text(cls, value: Any) -> str:
        return str(value or "").strip()
