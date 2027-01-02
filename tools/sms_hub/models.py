# -*- coding: utf-8 -*-
"""统一多上游接码数据契约（SSOT）。

单一职责：定义跨 8 家接码上游（全球一次性 + 美英实体卡长效）的统一模型、能力声明与异常类型，
确保上层路由引擎、实测账本与业务层彻底隔离外部各家异构协议差异。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal

PoolType = Literal["disposable", "long_term"]
BillingModel = Literal["pay_on_sms", "pay_on_issue"]
SampleConfidence = Literal["high", "medium", "low", "unknown"]
OrderState = Literal["waiting", "received", "cancelled", "expired"]

_NON_DIGIT_RE = re.compile(r"\D+")


def split_phone(phone: str, dial_code: str = "") -> tuple[str, str, str]:
    """统一将完整国际号码拆分为 (纯数字全号, 带+号区号, 不含区号本地号)。"""
    full = _NON_DIGIT_RE.sub("", str(phone or ""))
    cc = _NON_DIGIT_RE.sub("", str(dial_code or ""))
    if cc and full.startswith(cc) and len(full) > len(cc):
        return full, f"+{cc}", full[len(cc):]
    if cc:
        return full, f"+{cc}", full
    return full, "", full


class ProviderError(Exception):
    """统一的上游协议与运行态异常。"""

    def __init__(
        self,
        provider: str,
        code: str,
        message: str,
        *,
        status_code: int = 0,
        transient: bool = False,
        local_cooldown: bool = False,
    ) -> None:
        super().__init__(f"[{provider}] {code}: {message}")
        self.provider = provider
        self.code = code
        self.message = message
        self.status_code = status_code
        self.transient = transient
        self.local_cooldown = local_cooldown


class NotSupportedError(ProviderError):
    """当某家上游不支持指定能力（如 msg688 不支持换号/取消退款）时显式 Fail-Closed 抛出。"""

    def __init__(self, provider: str, message: str) -> None:
        super().__init__(provider, "NOT_SUPPORTED", message, transient=False)


@dataclass(frozen=True)
class ProviderCapability:
    """单家上游的协议能力与风控边界声明（供路由引擎与反滥用守卫使用）。"""

    provider_id: str
    display_name: str
    pool_type: PoolType
    billing_model: BillingModel
    currency: str
    has_live_success_rate: bool
    min_cancel_wait_sec: int
    supports_cancel_refund: bool
    supports_reuse: bool
    supports_long_term: bool
    cancel_ban_sensitive: bool = False
    max_recommended_swaps_per_card: int = 6
    notes: str = ""


@dataclass(frozen=True)
class ProviderBalance:
    """上游账户余额快照。"""

    provider: str
    ok: bool
    balance_raw: float = 0.0
    currency: str = "USD"
    balance_cny: float = 0.0
    low_balance: bool = False
    key_configured: bool = False
    error: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class MarketQuote:
    """单条标准化的实时上游行情（一次查询覆盖价格、库存、真实成本与成功率）。"""

    provider: str
    pool_type: PoolType
    billing_model: BillingModel
    canonical_app: str
    service_key: str
    country_code: str
    country_name: str
    dial_code: str
    operator_or_tier: str
    nominal_price_raw: float
    currency: str
    nominal_price_cny: float
    effective_cost_cny: float
    stock: int
    official_success_rate: float | None = None  # 0~100 百分比；无官方成功率时必须为 None（严禁捏造）
    sample_confidence: SampleConfidence = "unknown"
    duration_label: str = "一次性"
    low_success_flagged: bool = False
    raw_meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SmsOrder:
    """向任意上游成功申请号码后返回的统一订单契约。"""

    provider: str
    order_id: str
    canonical_app: str
    service_key: str
    country_code: str
    country_name: str
    phone_full: str
    dial_code: str
    phone_local: str
    cost_cny: float
    billing_model: BillingModel
    pool_type: PoolType
    created_at: int
    expires_at: int = 0
    operator_or_tier: str = ""
    reusable: bool = False
    sms_url: str = ""
    raw_meta: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SmsPollResult:
    """统一查码返回契约：code 永远保留纯文本字符串，严禁转整数丢失前导零（如 012345）。"""

    state: OrderState
    code: str = ""
    messages: tuple[str, ...] = ()
    raw_status: str = ""


@dataclass(frozen=True)
class ScoredQuote:
    """路由引擎综合自家实测账本 + 官方实时率 + 真实成本后的打分结果。"""

    quote: MarketQuote
    score: float
    blended_success_rate: float | None
    local_attempts_24h: int
    local_success_rate_24h: float | None
    local_p50_latency_sec: float | None
    effective_cost_cny: float
    reason: str
