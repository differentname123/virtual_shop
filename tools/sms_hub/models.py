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

# 常见国家/地区标准区号表（用于统一 5SIM / SMSPool / Grizzly / Hero-SMS 归属地与区号展示）
COMMON_DIAL_CODES: dict[str, str] = {
    "US": "+1", "USA": "+1", "CA": "+1", "CANADA": "+1",
    "GB": "+44", "UK": "+44", "ENGLAND": "+44", "UNITED KINGDOM": "+44",
    "DE": "+49", "GERMANY": "+49", "FR": "+33", "FRANCE": "+33",
    "NL": "+31", "NETHERLANDS": "+31", "PL": "+48", "POLAND": "+48",
    "PT": "+351", "PORTUGAL": "+351", "ES": "+34", "SPAIN": "+34",
    "IT": "+39", "ITALY": "+39", "SE": "+46", "SWEDEN": "+46",
    "DK": "+45", "DENMARK": "+45", "EE": "+372", "ESTONIA": "+372",
    "LV": "+371", "LATVIA": "+371", "LT": "+370", "LITHUANIA": "+370",
    "CZ": "+420", "CZECH": "+420", "GR": "+30", "GREECE": "+30",
    "RO": "+40", "ROMANIA": "+40", "AT": "+43", "AUSTRIA": "+43",
    "FI": "+358", "FINLAND": "+358", "IE": "+353", "IRELAND": "+353",
    "IS": "+354", "ICELAND": "+354", "HR": "+385", "CROATIA": "+385",
    "TR": "+90", "TURKEY": "+90", "IL": "+972", "ISRAEL": "+972",
    "JP": "+81", "JAPAN": "+81", "HK": "+852", "HONG KONG": "+852", "HONGKONG": "+852",
    "SG": "+65", "SINGAPORE": "+65", "MY": "+60", "MALAYSIA": "+60",
    "TH": "+66", "THAILAND": "+66", "VN": "+84", "VIETNAM": "+84",
    "PH": "+63", "PHILIPPINES": "+63", "ID": "+62", "INDONESIA": "+62",
    "IN": "+91", "INDIA": "+91", "LA": "+856", "LAOS": "+856",
    "KZ": "+7", "KAZAKHSTAN": "+7", "UZ": "+998", "UZBEKISTAN": "+998",
    "KG": "+996", "KYRGYZSTAN": "+996", "AZ": "+994", "AZERBAIJAN": "+994",
    "GE": "+995", "GEORGIA": "+995", "BD": "+880", "BANGLADESH": "+880",
    "PK": "+92", "PAKISTAN": "+92", "KH": "+855", "CAMBODIA": "+855",
    "MX": "+52", "MEXICO": "+52", "BR": "+55", "BRAZIL": "+55",
    "AR": "+54", "ARGENTINA": "+54", "CL": "+56", "CHILE": "+56",
    "CO": "+57", "COLOMBIA": "+57", "PE": "+51", "PERU": "+51",
    "VE": "+58", "VENEZUELA": "+58", "UY": "+598", "URUGUAY": "+598",
    "AO": "+244", "ANGOLA": "+244", "CM": "+237", "CAMEROON": "+237",
    "KE": "+254", "KENYA": "+254", "ZA": "+27", "SOUTH AFRICA": "+27",
    "NG": "+234", "NIGERIA": "+234", "MA": "+212", "MOROCCO": "+212",
    "LR": "+231", "LIBERIA": "+231", "SN": "+221", "SENEGAL": "+221",
    "TZ": "+255", "TANZANIA": "+255", "UG": "+256", "UGANDA": "+256",
    "MZ": "+258", "MOZAMBIQUE": "+258", "ZW": "+263", "ZIMBABWE": "+263",
    "AU": "+61", "AUSTRALIA": "+61", "NZ": "+64", "NEW ZEALAND": "+64",
}

# 按长度倒序排列的区号前缀，用于在部分上游未显式返回 countryPhoneCode 时反推区号
_DIAL_PREFIXES_DESC: tuple[str, ...] = tuple(
    sorted({v.lstrip("+") for v in COMMON_DIAL_CODES.values()}, key=len, reverse=True)
)


def lookup_dial_code(country_code: str = "", country_name: str = "") -> str:
    """根据 ISO 码或国家英文名查找标准区号，查不到返回空串（不捏造）。"""
    for raw in (country_code, country_name):
        k = str(raw or "").strip().upper()
        if k in COMMON_DIAL_CODES:
            return COMMON_DIAL_CODES[k]
    return ""


def split_phone(phone: str, dial_code: str = "") -> tuple[str, str, str]:
    """统一将完整国际号码拆分为 (纯数字全号, 带+号区号, 不含区号本地号)。"""
    full = _NON_DIGIT_RE.sub("", str(phone or ""))
    cc = _NON_DIGIT_RE.sub("", str(dial_code or ""))
    if not cc and full:
        for pref in _DIAL_PREFIXES_DESC:
            if full.startswith(pref) and len(full) >= len(pref) + 6:
                cc = pref
                break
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
    max_recommended_swaps_per_card: int = 5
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
