# -*- coding: utf-8 -*-
"""Layer 1 (supply) 统一数据契约：数据源元信息、标准归一化商品报价、抓取结果与运行状态。"""
from __future__ import annotations

import re
from collections.abc import Mapping
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from supply.origin import ALLOWED_ORIGIN_PLATFORMS, FAKA_DOCK_ORIGIN_PLATFORMS, resolve_offer_origin

_SOURCE_ID_RE = re.compile(r"^[a-z0-9_]+$")

ALLOWED_CATEGORIES = frozenset({
    "ai_subscription",
    "ai_api",
    "software",
    "digital_goods",
    "account_goods",
    "streaming_shared",
    "vps_cloud",
    "domain_ssl",
    "proxy_ip",
    "sms_verify",
    "esim_travel",
    "gpu_compute",
    "plr_assets",
    "game_giftcard",
    "cps_promo",
    "knowledge_course",
    "api_tool",
    "other",
})

ALLOWED_MONETIZATION_MODES = frozenset({
    "cps_affiliate",
    "resale_api",
    "resale_manual",
    "radar_reference",
    "buyout_plr",
    "tool_backend",
    "mixed",
})

ALLOWED_COMPLIANCE_ZONES = frozenset({
    "compliant",
    "isolated_grey",
})

ALLOWED_VALUE_TIERS = frozenset({
    "core_high_value",
    "commodity_excluded",
})


class FetchStatus(str, Enum):
    """单个数据源采集/探测结果状态（显式 Fail-Closed 语义）。"""

    OK = "ok"
    PARTIAL = "partial"
    AUTH_REQUIRED = "auth_required"
    CHALLENGE_BLOCKED = "challenge_blocked"
    NO_PUBLIC_CATALOG = "no_public_catalog"
    UNREACHABLE = "unreachable"
    DISABLED = "disabled"
    ERROR = "error"


class SourceMeta(BaseModel):
    """上游数据源静态元信息（每个适配器唯一注册）。"""

    model_config = ConfigDict(extra="ignore")

    source_id: str
    display_name: str
    section: int = Field(ge=1, le=7)
    section_name: str
    homepage: str
    monetization_mode: str = "mixed"
    compliance_zone: str = "compliant"
    default_enabled: bool = True
    value_tier: str = "core_high_value"
    exclusion_reason: str = ""
    requires_proxy: bool = False
    requires_auth: bool = False
    auth_fields: list[str] = Field(default_factory=list)
    notes: str = ""

    @field_validator("value_tier", mode="before")
    @classmethod
    def _validate_value_tier(cls, value: Any) -> str:
        text = "core_high_value" if value is None or not str(value).strip() else str(value).strip()
        if text not in ALLOWED_VALUE_TIERS:
            raise ValueError(f"不支持的 value_tier: {text}")
        return text

    @field_validator("source_id", mode="before")
    @classmethod
    def _validate_source_id(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        if not text or not _SOURCE_ID_RE.match(text):
            raise ValueError("source_id 仅允许小写字母、数字和下划线，且不能为空")
        return text

    @field_validator("monetization_mode", mode="before")
    @classmethod
    def _validate_monetization_mode(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        if text not in ALLOWED_MONETIZATION_MODES:
            raise ValueError(f"不支持的 monetization_mode: {text}")
        return text

    @field_validator("compliance_zone", mode="before")
    @classmethod
    def _validate_compliance_zone(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        if text not in ALLOWED_COMPLIANCE_ZONES:
            raise ValueError(f"不支持的 compliance_zone: {text}")
        return text

    @field_validator("homepage", mode="before")
    @classmethod
    def _validate_homepage(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        if not text.startswith(("http://", "https://")):
            raise ValueError("homepage 必须以 http:// 或 https:// 开头")
        return text


class SupplyOffer(BaseModel):
    """跨数据源归一化上游报价模型（严禁捏造缺失字段，缺失保持 None 或空串）。"""

    model_config = ConfigDict(extra="ignore")

    source_id: str
    external_id: str
    title: str
    fetched_at: str

    summary: str = ""
    raw_category: str = ""
    category: str = "other"

    price: Optional[float] = None
    price_max: Optional[float] = None
    price_text: str = ""
    currency: str = ""
    original_price: Optional[float] = None
    billing_cycle: str = ""

    in_stock: Optional[bool] = None
    stock_count: Optional[int] = None
    delivery_mode: str = ""
    monetization_mode: str = ""
    compliance_zone: str = "compliant"

    url: str = ""
    cover: str = ""
    shop_name: str = ""
    warranty: str = ""
    detail_markdown: str = ""
    tags: list[str] = Field(default_factory=list)
    specs: dict[str, Any] = Field(default_factory=dict)
    source_updated_at: str = ""
    origin_platform: str = ""
    origin_domain: str = ""
    canon_key: str = ""
    canon_stage: int = 0
    canon_clean_desc: str = ""
    group_l1: str = ""
    group_l2: str = ""
    group_label: str = ""
    canon_source: str = ""
    canon_updated_at: str = ""
    active: bool = True

    @field_validator("source_id", mode="before")
    @classmethod
    def _validate_source_id(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        if not text or not _SOURCE_ID_RE.match(text):
            raise ValueError("source_id 仅允许小写字母、数字和下划线")
        return text

    @field_validator("external_id", "title", "fetched_at", mode="before")
    @classmethod
    def _require_non_empty(cls, value: Any, info: Any) -> str:
        text = "" if value is None else str(value).strip()
        if not text:
            raise ValueError(f"{info.field_name} 不能为空")
        return text

    @field_validator(
        "summary",
        "raw_category",
        "price_text",
        "currency",
        "billing_cycle",
        "delivery_mode",
        "monetization_mode",
        "cover",
        "shop_name",
        "warranty",
        "source_updated_at",
        "origin_platform",
        "origin_domain",
        "canon_key",
        "canon_clean_desc",
        "group_l1",
        "group_l2",
        "group_label",
        "canon_source",
        "canon_updated_at",
        mode="before",
    )
    @classmethod
    def _strip_optional(cls, value: Any) -> str:
        return "" if value is None else str(value).strip()

    @field_validator("detail_markdown", mode="before")
    @classmethod
    def _clean_detail_markdown(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        if len(text) > 16000:
            return text[:15999].rstrip() + "…"
        return text

    @field_validator("category", mode="before")
    @classmethod
    def _validate_category(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        if not text:
            return "other"
        if text not in ALLOWED_CATEGORIES:
            raise ValueError(f"不支持的 category: {text}")
        return text

    @field_validator("compliance_zone", mode="before")
    @classmethod
    def _validate_compliance(cls, value: Any) -> str:
        text = "compliant" if value is None or not str(value).strip() else str(value).strip()
        if text not in ALLOWED_COMPLIANCE_ZONES:
            raise ValueError(f"不支持的 compliance_zone: {text}")
        return text

    @field_validator("url", mode="before")
    @classmethod
    def _validate_url(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        if text and not text.startswith(("http://", "https://")):
            raise ValueError("url 必须以 http:// 或 https:// 开头")
        return text

    @field_validator("tags", mode="before")
    @classmethod
    def _clean_tags(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, (list, tuple)):
            raise ValueError("tags 必须是列表")
        seen: set[str] = set()
        out: list[str] = []
        for item in value:
            s = str(item).strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        return out

    @field_validator("origin_platform", mode="before")
    @classmethod
    def _validate_origin_platform(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip().lower()
        if text and text not in ALLOWED_ORIGIN_PLATFORMS:
            raise ValueError(f"不支持的 origin_platform: {text}")
        return text

    @model_validator(mode="after")
    def _ensure_origin_fields(self) -> SupplyOffer:
        if not self.origin_platform:
            plat, dom = resolve_offer_origin(
                source_id=self.source_id,
                url=self.url,
                specs=self.specs,
            )
            self.origin_platform = plat
            if not self.origin_domain:
                self.origin_domain = dom
        return self


class SourceFetchResult(BaseModel):
    """适配器单次执行返回结果。"""

    model_config = ConfigDict(extra="ignore")

    meta: SourceMeta
    status: FetchStatus
    offers: list[SupplyOffer] = Field(default_factory=list)
    filtered_out_count: int = 0
    is_complete_snapshot: bool = False
    method: str = ""
    used_proxy: bool = False
    http_status: Optional[int] = None
    duration_ms: int = 0
    blocker_type: str = ""
    blocker_detail: str = ""
    requirements_to_unblock: str = ""
    data_quality_notes: str = ""
    fetched_at: str = ""


class SourceStatusRecord(BaseModel):
    """写入 MongoDB `supply_sources` 的单源状态与数据质量摘要（不含全量 offers 数组）。"""

    model_config = ConfigDict(extra="ignore")

    source_id: str
    display_name: str
    section: int
    section_name: str
    homepage: str
    monetization_mode: str
    compliance_zone: str
    default_enabled: bool
    enabled_effective: bool
    value_tier: str = "core_high_value"
    exclusion_reason: str = ""
    requires_proxy: bool
    requires_auth: bool
    auth_fields: list[str] = Field(default_factory=list)
    notes: str = ""

    status: FetchStatus
    method: str = ""
    used_proxy: bool = False
    http_status: Optional[int] = None
    duration_ms: int = 0
    is_complete_snapshot: bool = False

    fetched_count: int = 0
    filtered_out_count: int = 0
    upserted_count: int = 0
    deactivated_count: int = 0
    active_db_count: int = 0
    prev_fetched_count: Optional[int] = None
    prev_active_count: Optional[int] = None
    delta_count: Optional[int] = None
    anomalies: list[str] = Field(default_factory=list)

    sample_titles: list[str] = Field(default_factory=list)
    sample_offers: list[dict[str, Any]] = Field(default_factory=list)
    price_range_summary: str = ""
    currencies: list[str] = Field(default_factory=list)
    categories_found: list[str] = Field(default_factory=list)
    fields_coverage: dict[str, float] = Field(default_factory=dict)

    blocker_type: str = ""
    blocker_detail: str = ""
    requirements_to_unblock: str = ""
    data_quality_notes: str = ""
    fetched_at: str = ""

    consecutive_failures: int = 0
    last_success_at: str = ""
    last_error_at: str = ""
    stale_deactivated_count: int = 0


class RunSummary(BaseModel):
    """单次批量采集任务审计记录（写入 `supply_runs`）。"""

    model_config = ConfigDict(extra="ignore")

    run_id: str
    started_at: str
    finished_at: str
    duration_ms: int
    dry_run: bool = False
    total_selected: int = 0
    counts_by_status: dict[str, int] = Field(default_factory=dict)
    total_fetched_offers: int = 0
    total_upserted_offers: int = 0
    source_ids: list[str] = Field(default_factory=list)
    anomalies: list[dict[str, Any]] = Field(default_factory=list)
    source_snapshots: list[dict[str, Any]] = Field(default_factory=list)


class DockMerchant(BaseModel):
    """多平台发卡货源广场供货商档案与商品同步摘要（写入 `supply_dock_merchants`）。"""

    model_config = ConfigDict(extra="ignore")

    platform: str = "ldxp"
    agent_key: str
    merchant_no: str = ""
    merchant_id: Optional[int] = None
    nickname: str = ""
    intro: str = ""
    shop_url: str = ""
    dock_page_url: str = ""
    avatar: str = ""
    tags: list[str] = Field(default_factory=list)
    goods_count: int = 0
    is_top: bool = False
    status: int = 1
    square_refresh_time: int = 0
    square_create_time: int = 0
    deposit_money: Optional[float] = None
    sales_count: int = 0
    agent_count: int = 0
    new_agent_audit: Optional[int] = None
    source: str = "square"
    in_square: bool = True
    square_fetched_at: str = ""

    # 以下由单商家商品拉取回写，目录同步更新时禁止覆盖
    goods_synced_at: str = ""
    fetched_goods_count: int = 0
    in_stock_goods_count: int = 0
    connected_goods_count: int = 0
    min_cost_price: Optional[float] = None
    max_cost_price: Optional[float] = None
    min_retail_price: Optional[float] = None
    goods_types: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    contact_qq: str = ""
    contact_wechat: str = ""
    last_goods_error: str = ""

    @field_validator("platform", mode="before")
    @classmethod
    def _validate_merchant_platform(cls, value: Any) -> str:
        text = "ldxp" if value is None or not str(value).strip() else str(value).strip().lower()
        if text not in FAKA_DOCK_ORIGIN_PLATFORMS:
            raise ValueError(f"不支持的货源对接平台 platform: {text}")
        return text

    @field_validator("agent_key", mode="before")
    @classmethod
    def _require_agent_key(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        if not text:
            raise ValueError("agent_key 不能为空")
        return text

    @field_validator(
        "merchant_no",
        "nickname",
        "intro",
        "square_fetched_at",
        "goods_synced_at",
        "contact_qq",
        "contact_wechat",
        "last_goods_error",
        mode="before",
    )
    @classmethod
    def _strip_merchant_text(cls, value: Any) -> str:
        return "" if value is None else str(value).strip()

    @field_validator("shop_url", "dock_page_url", "avatar", mode="before")
    @classmethod
    def _clean_merchant_url(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        if text and not text.startswith(("http://", "https://")):
            return ""
        return text

    @field_validator("source", mode="before")
    @classmethod
    def _clean_merchant_source(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        return text if text in ("square", "square_search", "my_supply", "manual_agent_key", "discovered_shop") else "square"

    @field_validator(
        "goods_count",
        "fetched_goods_count",
        "in_stock_goods_count",
        "connected_goods_count",
        "square_refresh_time",
        "square_create_time",
        "sales_count",
        "agent_count",
        mode="before",
    )
    @classmethod
    def _clean_non_negative_int(cls, value: Any) -> int:
        try:
            num = int(value or 0)
        except (TypeError, ValueError):
            num = 0
        return max(0, num)

    @field_validator("tags", "goods_types", "categories", mode="before")
    @classmethod
    def _clean_merchant_str_list(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, (list, tuple)):
            return []
        seen: set[str] = set()
        out: list[str] = []
        for item in value:
            s = str(item or "").strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        return out


LdxpMerchant = DockMerchant

ALLOWED_DOCK_SHOP_STATUSES = frozenset({"pending", "active", "not_found", "closed", "waf_blocked"})
ALLOWED_LDXP_SHOP_STATUSES = ALLOWED_DOCK_SHOP_STATUSES


class DockShop(BaseModel):
    """多平台发卡全网商家店铺公开档案（写入 `supply_dock_shops`，同平台内一行一个独立店铺）。"""

    model_config = ConfigDict(extra="ignore")

    platform: str = "ldxp"
    shop_slug_key: str
    shop_slug: str = ""
    shop_alias: str = ""
    merchant_no: str = ""
    shop_url: str = ""

    # 官方公开接口返回的档案原文（不做任何正则拆码）
    nickname: str = ""
    description: str = ""
    avatar: str = ""
    contact_qq: str = ""
    contact_wechat: str = ""
    contact_mobile: str = ""
    link_website: str = ""
    link_buttons: list[dict[str, str]] = Field(default_factory=list)
    login_province: str = ""
    goods_count: int = 0
    card_count: int = 0
    resource_count: int = 0
    equity_count: int = 0
    article_count: int = 0
    sell_count: int = 0
    sales_count_text: str = ""
    joined_months: Optional[int] = None
    deposit_money: Optional[float] = None
    auth_status: Optional[int] = None
    shop_status: str = "pending"

    # 站内货源广场与宽泛比价库线索关联
    in_square: bool = False
    agent_key: str = ""
    agent_key_source: str = ""  # "" | "square" | "llm" | "manual" | "verified_alias"
    agent_key_verified: Optional[bool] = None
    alias_probed: bool = False
    sample_goods_no: str = ""
    discovered_sources: list[str] = Field(default_factory=list)
    wide_shop_names: list[str] = Field(default_factory=list)
    wide_offer_count: int = 0

    # 增量同步与大模型提码缓存元数据
    seed_updated_at: str = ""
    info_synced_at: str = ""
    last_info_error: str = ""
    llm_source_hash: str = ""
    llm_extracted_at: str = ""

    @field_validator("platform", mode="before")
    @classmethod
    def _validate_shop_platform(cls, value: Any) -> str:
        text = "ldxp" if value is None or not str(value).strip() else str(value).strip().lower()
        if text not in FAKA_DOCK_ORIGIN_PLATFORMS:
            raise ValueError(f"不支持的店铺平台 platform: {text}")
        return text

    @field_validator("shop_slug_key", mode="before")
    @classmethod
    def _require_shop_slug_key(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip().lower()
        if not text:
            raise ValueError("shop_slug_key 不能为空")
        return text

    @field_validator(
        "shop_slug",
        "shop_alias",
        "merchant_no",
        "nickname",
        "contact_qq",
        "contact_wechat",
        "contact_mobile",
        "login_province",
        "sales_count_text",
        "agent_key",
        "agent_key_source",
        "sample_goods_no",
        "seed_updated_at",
        "info_synced_at",
        "last_info_error",
        "llm_source_hash",
        "llm_extracted_at",
        mode="before",
    )
    @classmethod
    def _strip_shop_text(cls, value: Any) -> str:
        return "" if value is None else str(value).strip()

    @field_validator("description", mode="before")
    @classmethod
    def _clean_shop_description(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        if len(text) > 16000:
            return text[:15999].rstrip() + "…"
        return text

    @field_validator("shop_url", "avatar", "link_website", mode="before")
    @classmethod
    def _clean_shop_url(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        if text and not text.startswith(("http://", "https://")):
            return ""
        return text

    @field_validator("shop_status", mode="before")
    @classmethod
    def _validate_shop_status(cls, value: Any) -> str:
        text = "pending" if value is None or not str(value).strip() else str(value).strip().lower()
        if text not in ALLOWED_DOCK_SHOP_STATUSES:
            raise ValueError(f"不支持的 shop_status: {text}")
        return text

    @field_validator(
        "goods_count",
        "card_count",
        "resource_count",
        "equity_count",
        "article_count",
        "sell_count",
        "wide_offer_count",
        mode="before",
    )
    @classmethod
    def _clean_shop_non_negative_int(cls, value: Any) -> int:
        try:
            num = int(value or 0)
        except (TypeError, ValueError):
            num = 0
        return max(0, num)

    @field_validator("link_buttons", mode="before")
    @classmethod
    def _clean_link_buttons(cls, value: Any) -> list[dict[str, str]]:
        if not isinstance(value, (list, tuple)):
            return []
        seen: set[tuple[str, str]] = set()
        out: list[dict[str, str]] = []
        for item in value:
            if not isinstance(item, Mapping):
                continue
            name = "" if item.get("name") is None else str(item.get("name")).strip()
            raw_link = "" if item.get("link") is None else str(item.get("link")).strip()
            link = raw_link if raw_link.startswith(("http://", "https://")) else ""
            if not name and not link:
                continue
            key = (name, link)
            if key in seen:
                continue
            seen.add(key)
            out.append({"name": name, "link": link})
        return out

    @field_validator("discovered_sources", "wide_shop_names", mode="before")
    @classmethod
    def _clean_shop_str_list(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, (list, tuple)):
            return []
        seen: set[str] = set()
        out: list[str] = []
        for item in value:
            s = str(item or "").strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        return out

    @model_validator(mode="after")
    def _fill_shop_slug_default(self) -> DockShop:
        if not self.shop_slug:
            self.shop_slug = self.shop_slug_key
        return self


LdxpShop = DockShop
