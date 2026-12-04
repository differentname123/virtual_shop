# -*- coding: utf-8 -*-
"""Layer 1 商品语义清洗、9 维标准身份证提取、双层分组与结构化标签引擎（SSOT）。"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional

from core.ai.llm_gateway import call_llm_json, render_prompt_template
from core.logging_utils import configure_named_logger, format_exc_summary, is_file_logging_disabled
from core.paths import DEFAULT_LOG_DIR, PROMPT_DIR
from core.runtime_io import append_bounded_jsonl, load_prompt_cached
from supply.base import utc_now_iso

logger = logging.getLogger("virtual_shop.supply.canonicalizer")

_PROMPT_FILENAME = "offer_canonicalize.md"
_CLASSIFY_LOG_MAX_BYTES = 5 * 1024 * 1024
_CLASSIFY_LOG_BACKUPS = 3

_WS_RE = re.compile(r"\s+")
_SLUG_INVALID_RE = re.compile(r"[^a-z0-9]+")
_QUOTA_RE = re.compile(r"^([0-9]+(?:\.[0-9]+)?[kmb]?)_([a-z]{1,12})$")

ALLOWED_LISTING_TYPES: tuple[str, ...] = ("single", "multi_sku", "invalid")
ALLOWED_CANON_CATEGORIES: tuple[str, ...] = (
    "subscription",
    "account",
    "giftcard",
    "credits",
    "software",
    "game",
    "service",
    "infra",
    "unknown",
)
ALLOWED_DELIVERY_FORMS: tuple[str, ...] = (
    "service",
    "topup_quota",
    "mirror",
    "invite_seat",
    "recharge",
    "cdkey",
    "shared_account",
    "private_account",
    "unknown",
)
ALLOWED_DURATIONS: tuple[str, ...] = (
    "1h",
    "1d",
    "7d",
    "10d",
    "14d",
    "1m",
    "2m",
    "3m",
    "6m",
    "12m",
    "lifetime",
    "none",
)
ALLOWED_RESTRICTIONS: tuple[str, ...] = ("none", "promo_only", "limited")

CANON_CATEGORY_LABELS: dict[str, str] = {
    "subscription": "会员订阅",
    "account": "账号与邮箱",
    "giftcard": "礼品卡/虚拟卡",
    "credits": "额度/点数",
    "software": "正版软件",
    "game": "游戏/DLC",
    "service": "辅助服务",
    "infra": "基础设施",
    "unknown": "待确认",
}

CANON_DELIVERY_LABELS: dict[str, str] = {
    "service": "辅助服务",
    "topup_quota": "额度/流量",
    "mirror": "国内镜像",
    "invite_seat": "邀请上车",
    "recharge": "官方代充",
    "cdkey": "激活码/礼品卡",
    "shared_account": "拼车共享",
    "private_account": "独享成品号",
    "unknown": "未标明",
}

CANON_DURATION_LABELS: dict[str, str] = {
    "1h": "按小时",
    "1d": "1天",
    "7d": "7天",
    "10d": "10天",
    "14d": "14天",
    "1m": "1个月",
    "2m": "2个月",
    "3m": "3个月",
    "6m": "6个月",
    "12m": "1年",
    "lifetime": "终身",
    "none": "",
}

CANON_RESTRICTION_LABELS: dict[str, str] = {
    "none": "",
    "promo_only": "限促销/新户",
    "limited": "功能受限",
}

_BRAND_ALIASES: dict[str, str] = {
    "gpt": "chatgpt",
    "openai": "chatgpt",
    "codex": "chatgpt",
    "google_ai": "gemini",
    "google_gemini": "gemini",
    "seedance": "jimeng",
    "x_twitter": "x",
    "twitter": "x",
    "office": "microsoft_office",
    "ms_office": "microsoft_office",
    "apple_id": "apple",
    "apple_giftcard": "apple",
    "itunes": "apple",
    "tg": "telegram",
    "fb": "facebook",
    "ins": "instagram",
    "yt": "youtube",
    "nf": "netflix",
}

_BRAND_DISPLAY_LABELS: dict[str, str] = {
    "chatgpt": "ChatGPT",
    "claude": "Claude",
    "gemini": "Gemini",
    "antigravity": "Antigravity",
    "grok": "Grok",
    "cursor": "Cursor",
    "midjourney": "Midjourney",
    "jimeng": "即梦",
    "netflix": "Netflix",
    "spotify": "Spotify",
    "youtube": "YouTube",
    "disney_plus": "Disney+",
    "canva": "Canva",
    "notion": "Notion",
    "telegram": "Telegram",
    "apple": "Apple",
    "tiktok": "TikTok",
    "instagram": "Instagram",
    "facebook": "Facebook",
    "discord": "Discord",
    "gmail": "Gmail",
    "outlook": "Outlook",
    "icloud": "iCloud",
    "email_other": "其他邮箱",
    "microsoft_office": "Office",
    "windows": "Windows",
    "muse_ai": "Muse AI",
    "api_relay": "API中转",
    "virtual_card": "虚拟卡",
    "proxy_ip": "代理IP",
    "esim": "eSIM",
    "gpu_compute": "GPU算力",
    "domain_reg": "域名注册",
    "ssl_cert": "SSL证书",
    "plr_bundle": "PLR素材",
    "bandwagonhost": "搬瓦工VPS",
    "x": "X",
}

_VARIANT_DISPLAY_LABELS: dict[str, str] = {
    "plus": "Plus",
    "pro": "Pro",
    "pro_10x": "Pro 10x",
    "pro_20x": "Pro 20x",
    "ultra": "Ultra",
    "max": "Max",
    "team": "Team",
    "team_5x": "Team 5x",
    "free": "Free普号",
    "go": "Go",
    "premium": "Premium",
    "business": "Business",
    "shadowrocket": "小火箭",
    "sms_verify": "接码",
    "kyc_verify": "KYC过验",
    "unlock": "解锁",
    "tutorial": "教程",
    "bot_script": "脚本源码",
    "boost": "社媒刷量",
    "agency": "分销代理",
    "residential": "住宅代理",
    "mobile": "移动代理",
    "datacenter": "机房代理",
    "base": "",
}

_GRIZZLY_SMS_SERVICE_MAP: dict[str, str] = {
    "go": "google",
    "ds": "discord",
    "dr": "chatgpt",
    "tg": "telegram",
    "tw": "x",
    "wa": "whatsapp",
    "ig": "instagram",
    "fb": "facebook",
    "mm": "microsoft",
    "lf": "tiktok",
    "wx": "apple",
    "oi": "tinder",
    "hb": "twitch",
    "hx": "aliexpress",
    "rl": "indriver",
}

_COUNTRY_ALIASES: dict[str, str] = {
    "us": "US",
    "usa": "US",
    "united_states": "US",
    "united states": "US",
    "america": "US",
    "uk": "GB",
    "gb": "GB",
    "england": "GB",
    "united_kingdom": "GB",
    "united kingdom": "GB",
    "unt. kingdom": "GB",
    "jp": "JP",
    "japan": "JP",
    "hk": "HK",
    "hong_kong": "HK",
    "hong kong": "HK",
    "tw": "TW",
    "taiwan": "TW",
    "kr": "KR",
    "south_korea": "KR",
    "south korea": "KR",
    "korea": "KR",
    "sg": "SG",
    "singapore": "SG",
    "th": "TH",
    "thailand": "TH",
    "vn": "VN",
    "vietnam": "VN",
    "ph": "PH",
    "philippines": "PH",
    "my": "MY",
    "malaysia": "MY",
    "id": "ID",
    "indonesia": "ID",
    "in": "IN",
    "india": "IN",
    "tr": "TR",
    "turkey": "TR",
    "ru": "RU",
    "russia": "RU",
    "de": "DE",
    "germany": "DE",
    "fr": "FR",
    "france": "FR",
    "es": "ES",
    "spain": "ES",
    "it": "IT",
    "italy": "IT",
    "nl": "NL",
    "netherlands": "NL",
    "ca": "CA",
    "canada": "CA",
    "au": "AU",
    "australia": "AU",
    "br": "BR",
    "brazil": "BR",
    "ar": "AR",
    "argentina": "AR",
    "ng": "NG",
    "nigeria": "NG",
    "eg": "EG",
    "egypt": "EG",
    "eu": "EU",
    "europe": "EU",
    "global": "none",
    "worldwide": "none",
    "all": "none",
    "none": "none",
}

_CONTEXT_SENSITIVE_SOURCES = frozenset({
    "quanqusou",
    "goingbus",
    "nf_video",
    "aiguangchang",
    "plati_market",
    "ggsel",
    "wmcentre",
})

_STRUCTURED_SOURCE_IDS = frozenset({
    "fivesim",
    "grizzlysms",
    "onlinesim",
    "gpuprice",
    "porkbun",
    "gogetssl",
    "esims_io",
    "esimdb",
    "resellready",
    "systemdigitalstudio",
    "idplr",
    "plr_me",
    "bandwagonhost",
    "decodo",
    "proxy_seller",
    "webshare",
})

_FATAL_AI_ERROR_MARKERS = (
    "未配置 api 密钥",
    "缺少 cloud_ai 配置块",
    "未安装 openai 库",
    "密钥无效或过期",
)


def _field(obj: Any, name: str, default: Any = "") -> Any:
    if isinstance(obj, Mapping):
        val = obj.get(name, default)
    else:
        val = getattr(obj, name, default)
    return default if val is None else val


def _slugify(raw: Any, *, default: str = "unknown", max_len: int = 40) -> str:
    text = str(raw or "").strip().lower()
    if not text:
        return default
    slug = _SLUG_INVALID_RE.sub("_", text).strip("_")
    return slug[:max_len].strip("_") or default


def _normalize_country(raw: Any, *, allow_long_fallback: bool = False) -> str:
    text = _WS_RE.sub(" ", str(raw or "").strip()).lower()
    if not text or text in ("none", "null", "n/a", "-", "unknown"):
        return "none"
    if text in _COUNTRY_ALIASES:
        return _COUNTRY_ALIASES[text]
    slug_key = text.replace("-", "_").replace(" ", "_")
    if slug_key in _COUNTRY_ALIASES:
        return _COUNTRY_ALIASES[slug_key]
    if len(text) == 2 and text.isalpha():
        return text.upper()
    if allow_long_fallback:
        fallback = _SLUG_INVALID_RE.sub("", text).upper()[:12]
        return fallback or "none"
    return "none"


def _normalize_duration(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    if val in ALLOWED_DURATIONS:
        return val
    alias = {
        "hourly": "1h",
        "daily": "1d",
        "1day": "1d",
        "weekly": "7d",
        "monthly": "1m",
        "month": "1m",
        "1month": "1m",
        "30d": "1m",
        "quarterly": "3m",
        "90d": "3m",
        "semi-annually": "6m",
        "180d": "6m",
        "yearly": "12m",
        "annual": "12m",
        "year": "12m",
        "1y": "12m",
        "365d": "12m",
        "permanent": "lifetime",
        "": "none",
    }
    return alias.get(val, "none")


def _normalize_quota_or_qty(raw: Any) -> str:
    text = _WS_RE.sub("_", str(raw or "").strip().lower()).replace("-", "_")
    if not text or text in ("none", "null", "n/a", "single", "1", "1_pcs", "0"):
        return "none"
    if text == "unlimited":
        return "unlimited"
    if _QUOTA_RE.match(text):
        return text
    cleaned = _SLUG_INVALID_RE.sub("_", text).strip("_")[:24]
    return cleaned or "none"


def get_canonical_prompt_sha1() -> str:
    """获取当前提示词模板的 SHA1 短指纹，用于缓存版本溯源。"""
    p = PROMPT_DIR / _PROMPT_FILENAME
    try:
        raw = load_prompt_cached(p)
    except OSError:
        return "missing"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def compute_canon_key(offer_or_doc: Any) -> str:
    """为商品生成确定性去重指纹：同标题同上下文的跨店报价共享同一 canon_key。"""
    source_id = str(_field(offer_or_doc, "source_id", "")).strip().lower()
    title_norm = _WS_RE.sub(" ", str(_field(offer_or_doc, "title", "")).strip().lower())
    cycle_norm = str(_field(offer_or_doc, "billing_cycle", "")).strip().lower()
    raw_cat_norm = _WS_RE.sub(" ", str(_field(offer_or_doc, "raw_category", "")).strip().lower())

    use_rc = ""
    use_hint = ""
    if len(title_norm) <= 20 or source_id in _CONTEXT_SENSITIVE_SOURCES:
        use_rc = raw_cat_norm[:40]
        if source_id == "quanqusou" and len(title_norm) <= 24:
            summary_tail = str(_field(offer_or_doc, "summary", "")).split("|")[-1].strip().lower()
            use_hint = _WS_RE.sub(" ", summary_tail)[:40]

    # 对自带结构化 specs 的源，必须把结构化标识纳入 key，避免缓存串台
    specs = _field(offer_or_doc, "specs", {})
    struct_part = ""
    if source_id in _STRUCTURED_SOURCE_IDS and isinstance(specs, Mapping):
        relevant = {
            k: specs[k]
            for k in ("service", "country", "country_id", "gpu_model", "destination", "capacity_mb", "duration_days")
            if k in specs and specs[k] not in (None, "")
        }
        if relevant:
            struct_part = json.dumps(relevant, sort_keys=True, ensure_ascii=False)

    raw = f"{title_norm}|{use_rc}|{cycle_norm}|{use_hint}|{struct_part}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def _format_brand_label(brand: str) -> str:
    if not brand or brand == "unknown":
        return "待确认"
    if brand in _BRAND_DISPLAY_LABELS:
        return _BRAND_DISPLAY_LABELS[brand]
    return " ".join(part.upper() if len(part) <= 3 and part.isalpha() else part.capitalize() for part in brand.split("_"))


def _format_variant_label(variant: str) -> str:
    if not variant or variant == "base":
        return ""
    if variant in _VARIANT_DISPLAY_LABELS:
        return _VARIANT_DISPLAY_LABELS[variant]
    return variant.replace("_", " ").upper() if len(variant) <= 5 else variant.replace("_", " ").title()


def _format_quota_label(quota: str) -> str:
    if not quota or quota == "none":
        return ""
    if quota == "unlimited":
        return "无限流量"
    if "_" in quota:
        val, unit = quota.split("_", 1)
        unit_map = {"usd": "美元", "eur": "欧元", "gbp": "英镑", "try": "里拉", "gb": "GB", "pcs": "个装", "tokens": "Token"}
        if unit == "usd":
            return f"${val}"
        return f"{val}{unit_map.get(unit, unit.upper())}"
    return quota


def build_canonical_fields(
    raw_identity: Mapping[str, Any],
    *,
    canon_key: str = "",
    source_tag: str = "llm",
    updated_at: str = "",
) -> dict[str, Any]:
    """统一清洗校验 9 维商品身份字段并确定性合成 L1/L2 分组键、可读组名与标签（SSOT）。"""
    listing_type = str(raw_identity.get("listing_type") or "single").strip().lower()
    if listing_type not in ALLOWED_LISTING_TYPES:
        listing_type = "single"

    category = str(raw_identity.get("category") or "unknown").strip().lower()
    if category not in ALLOWED_CANON_CATEGORIES:
        category = "unknown"

    raw_brand = _slugify(raw_identity.get("brand"), default="unknown", max_len=40)
    brand = _BRAND_ALIASES.get(raw_brand, raw_brand)

    variant = _slugify(raw_identity.get("variant"), default="base", max_len=40)
    if variant in ("unknown", "none", "standard"):
        variant = "base"

    delivery_form = str(raw_identity.get("delivery_form") or "unknown").strip().lower()
    if delivery_form not in ALLOWED_DELIVERY_FORMS:
        delivery_form = "unknown"

    region = _normalize_country(raw_identity.get("region"), allow_long_fallback=True)
    duration = _normalize_duration(raw_identity.get("duration"))
    quota_or_qty = _normalize_quota_or_qty(raw_identity.get("quota_or_qty"))

    restriction = str(raw_identity.get("restriction") or "none").strip().lower()
    if restriction not in ALLOWED_RESTRICTIONS:
        restriction = "none"

    if listing_type == "invalid":
        category = "unknown"
        brand = "unknown"
        variant = "base"
        delivery_form = "unknown"
    elif listing_type == "multi_sku":
        variant = "base"

    # 仅严格单品（且有效识别了类别或品牌）生成可比价分组键，防止 multi_sku 与无效标题污染分组
    can_group = (listing_type == "single") and not (category == "unknown" and brand == "unknown")
    group_l1 = f"{category}:{brand}:{variant}:{delivery_form}" if can_group else ""
    group_l2 = f"{group_l1}:{region}:{duration}:{quota_or_qty}" if can_group else ""

    # 组装简洁可读分组名称与标签列表
    cat_zh = CANON_CATEGORY_LABELS.get(category, "待确认")
    brand_zh = _format_brand_label(brand)
    variant_zh = _format_variant_label(variant)
    deliv_zh = CANON_DELIVERY_LABELS.get(delivery_form, "未标明")
    dur_zh = CANON_DURATION_LABELS.get(duration, "")
    quota_zh = _format_quota_label(quota_or_qty)
    rest_zh = CANON_RESTRICTION_LABELS.get(restriction, "")

    if listing_type == "invalid":
        group_label = "无效/残缺标题"
        tags = ["无效标题"]
    elif listing_type == "multi_sku":
        parts = [p for p in (brand_zh if brand != "unknown" else "", "多规格合集") if p]
        group_label = " · ".join(parts)
        tags = ["合集多规格", f"分类:{cat_zh}"]
        if brand != "unknown":
            tags.append(f"品牌:{brand_zh}")
    else:
        label_parts = [brand_zh]
        if variant_zh:
            label_parts.append(variant_zh)
        if delivery_form != "unknown":
            label_parts.append(deliv_zh)
        group_label = " · ".join(label_parts)

        tags = [f"分类:{cat_zh}"]
        if brand != "unknown":
            tags.append(f"品牌:{brand_zh}")
        if variant_zh:
            tags.append(f"规格:{variant_zh}")
        if delivery_form != "unknown":
            tags.append(f"交付:{deliv_zh}")
        if region != "none":
            tags.append(f"地区:{region}")
        if dur_zh:
            tags.append(f"周期:{dur_zh}")
        if quota_zh:
            tags.append(f"额度:{quota_zh}")
        if rest_zh:
            tags.append(f"限制:{rest_zh}")

    return {
        "canon_key": canon_key,
        "canon_listing_type": listing_type,
        "canon_category": category,
        "canon_brand": brand,
        "canon_variant": variant,
        "canon_delivery_form": delivery_form,
        "canon_region": region,
        "canon_duration": duration,
        "canon_quota_or_qty": quota_or_qty,
        "canon_restriction": restriction,
        "group_l1": group_l1,
        "group_l2": group_l2,
        "group_label": group_label,
        "canon_tags": tags,
        "canon_source": source_tag,
        "canon_updated_at": updated_at or utc_now_iso(),
    }


def apply_canonical_fields(offer_or_doc: Any, fields: Mapping[str, Any]) -> Any:
    """将标准 9 维身份与分组字段写入 SupplyOffer 或字典文档（返回更新后的副本/原字典）。"""
    clean_keys = (
        "canon_key",
        "canon_listing_type",
        "canon_category",
        "canon_brand",
        "canon_variant",
        "canon_delivery_form",
        "canon_region",
        "canon_duration",
        "canon_quota_or_qty",
        "canon_restriction",
        "group_l1",
        "group_l2",
        "group_label",
        "canon_tags",
        "canon_source",
        "canon_updated_at",
    )
    patch = {k: fields[k] for k in clean_keys if k in fields}
    if isinstance(offer_or_doc, dict):
        offer_or_doc.update(patch)
        return offer_or_doc
    if hasattr(offer_or_doc, "model_copy"):
        return offer_or_doc.model_copy(update=patch)
    raise TypeError(f"Unsupported offer object: {type(offer_or_doc).__name__}")


def _days_to_duration(days_val: Any) -> str:
    try:
        d = int(days_val)
    except (TypeError, ValueError):
        return "none"
    mapping = {1: "1d", 7: "7d", 10: "10d", 14: "14d", 30: "1m", 60: "2m", 90: "3m", 180: "6m", 365: "12m"}
    return mapping.get(d, f"{d}d" if d > 0 else "none")


def _mb_to_quota(cap_mb: Any) -> str:
    try:
        mb = int(cap_mb)
    except (TypeError, ValueError):
        return "none"
    if mb < 0:
        return "unlimited"
    if mb == 0:
        return "none"
    if mb >= 1024 and mb % 1024 == 0:
        return f"{mb // 1024}_gb"
    if mb >= 1000:
        gb = round(mb / 1024.0, 1)
        gb_str = f"{gb:g}"
        return f"{gb_str}_gb"
    return f"{mb}_mb"


def classify_structured_offer(
    offer_or_doc: Any,
    *,
    canon_key: str = "",
    updated_at: str = "",
) -> Optional[dict[str, Any]]:
    """对上游接口自带严格结构化字段的数据源执行零 AI 确定性直通归类；非结构化源返回 None。"""
    source_id = str(_field(offer_or_doc, "source_id", "")).strip().lower()
    if source_id not in _STRUCTURED_SOURCE_IDS:
        return None

    specs = _field(offer_or_doc, "specs", {})
    if not isinstance(specs, Mapping):
        specs = {}
    title = str(_field(offer_or_doc, "title", "")).strip()
    cycle = str(_field(offer_or_doc, "billing_cycle", "")).strip().lower()
    raw_identity: Optional[dict[str, Any]] = None

    if source_id in ("fivesim", "grizzlysms", "onlinesim"):
        raw_svc = str(specs.get("service") or "").strip().lower()
        if not raw_svc:
            return None
        mapped_svc = _GRIZZLY_SMS_SERVICE_MAP.get(raw_svc, raw_svc)
        brand = _slugify(mapped_svc.split("(", 1)[0], default="generic", max_len=36)
        region = _normalize_country(specs.get("country"), allow_long_fallback=True)
        raw_identity = {
            "listing_type": "single",
            "category": "service",
            "brand": brand,
            "variant": "sms_verify",
            "delivery_form": "service",
            "region": region,
            "duration": "none",
            "quota_or_qty": "none",
            "restriction": "none",
        }
    elif source_id == "gpuprice":
        gpu_model = str(specs.get("gpu_model") or "").strip()
        if not gpu_model:
            return None
        raw_identity = {
            "listing_type": "single",
            "category": "infra",
            "brand": "gpu_compute",
            "variant": _slugify(gpu_model, default="gpu", max_len=36),
            "delivery_form": "topup_quota",
            "region": "none",
            "duration": _normalize_duration(cycle or "1h"),
            "quota_or_qty": "none",
            "restriction": "none",
        }
    elif source_id == "porkbun":
        first_tok = title.split(" ", 1)[0].strip().lower()
        if not first_tok.startswith("."):
            return None
        raw_identity = {
            "listing_type": "single",
            "category": "infra",
            "brand": "domain_reg",
            "variant": _slugify(first_tok.lstrip("."), default="tld", max_len=24),
            "delivery_form": "service",
            "region": "none",
            "duration": "12m",
            "quota_or_qty": "none",
            "restriction": "none",
        }
    elif source_id == "gogetssl":
        raw_identity = {
            "listing_type": "single",
            "category": "infra",
            "brand": "ssl_cert",
            "variant": _slugify(title, default="ssl", max_len=40),
            "delivery_form": "cdkey",
            "region": "none",
            "duration": _normalize_duration(cycle or "12m"),
            "quota_or_qty": "none",
            "restriction": "none",
        }
    elif source_id in ("esims_io", "esimdb"):
        dest = str(specs.get("destination") or "").strip()
        if not dest or specs.get("capacity_mb") is None or specs.get("duration_days") is None:
            return None
        dur = _days_to_duration(specs.get("duration_days"))
        if dur not in ALLOWED_DURATIONS:
            dur = "none"
        raw_identity = {
            "listing_type": "single",
            "category": "infra",
            "brand": "esim",
            "variant": "base",
            "delivery_form": "topup_quota",
            "region": _normalize_country(dest, allow_long_fallback=True),
            "duration": dur,
            "quota_or_qty": _mb_to_quota(specs.get("capacity_mb")),
            "restriction": "none",
        }
    elif source_id in ("resellready", "systemdigitalstudio", "idplr", "plr_me"):
        dur = "1m" if cycle == "monthly" else "lifetime"
        raw_identity = {
            "listing_type": "single",
            "category": "software",
            "brand": "plr_bundle",
            "variant": _slugify(specs.get("plan_name"), default="base", max_len=30) if source_id == "plr_me" else "base",
            "delivery_form": "cdkey",
            "region": "none",
            "duration": dur,
            "quota_or_qty": "none",
            "restriction": "none",
        }
    elif source_id == "bandwagonhost":
        raw_identity = {
            "listing_type": "single",
            "category": "infra",
            "brand": "bandwagonhost",
            "variant": _slugify(title, default="vps", max_len=40),
            "delivery_form": "topup_quota",
            "region": "none",
            "duration": _normalize_duration(cycle),
            "quota_or_qty": "none",
            "restriction": "none",
        }
    elif source_id in ("decodo", "proxy_seller", "webshare"):
        low = title.lower()
        variant = "residential" if ("residential" in low or "住宅" in low) else ("mobile" if "mobile" in low else "isp_or_dc")
        raw_identity = {
            "listing_type": "single",
            "category": "infra",
            "brand": "proxy_ip",
            "variant": variant,
            "delivery_form": "topup_quota",
            "region": "none",
            "duration": "none",
            "quota_or_qty": "none",
            "restriction": "none",
        }

    if raw_identity is None:
        return None
    ck = canon_key or compute_canon_key(offer_or_doc)
    return build_canonical_fields(raw_identity, canon_key=ck, source_tag="structured", updated_at=updated_at)


def _is_fatal_ai_config_error(error_text: str) -> bool:
    low = str(error_text or "").lower()
    return any(marker.lower() in low for marker in _FATAL_AI_ERROR_MARKERS)


def _default_llm_caller(batch_payload: list[dict[str, Any]], *, preset_model_group: str, timeout: int) -> tuple[Optional[list[dict[str, Any]]], dict[str, Any]]:
    expected_ids = {str(item["id"]) for item in batch_payload}
    rendered, p_meta = render_prompt_template(
        _PROMPT_FILENAME,
        {"ITEMS_JSON": json.dumps(batch_payload, ensure_ascii=False)},
    )

    def _validate(data: Any) -> Optional[str]:
        if not isinstance(data, list) or not data:
            return "必须返回非空 JSON 数组"
        matched = 0
        for row in data:
            if not isinstance(row, dict):
                return "数组元素必须是 JSON 对象"
            rid = str(row.get("id") or "").strip()
            if rid in expected_ids:
                matched += 1
            for req_key in ("listing_type", "category", "brand", "delivery_form"):
                if req_key not in row:
                    return f"缺少必选字段 {req_key}"
        min_match = max(1, int(len(expected_ids) * 0.8))
        if matched < min_match:
            return f"返回 id 覆盖不足 ({matched}/{len(expected_ids)})"
        return None

    parsed, trace = call_llm_json(
        prompt=rendered,
        prompt_meta=p_meta,
        model=None,
        preset_model_group=preset_model_group,
        validator=_validate,
        expected_type=list,
        schema_retries=2,
        retry_times=2,
        timeout=timeout,
        task_label="supply_offer_canonicalize",
        logger_obj=logger,
    )
    return parsed, trace


def classify_llm_batch(
    batch_items: list[dict[str, Any]],
    *,
    preset_model_group: str = "low",
    timeout: int = 180,
    llm_caller: Optional[Callable[[list[dict[str, Any]]], tuple[Optional[list[dict[str, Any]]], dict[str, Any]]]] = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """调用大模型对一批去重商品样本提取 9 维标准身份证（返回 {canon_key: fields}, meta）。"""
    if not batch_items:
        return ({}, {"ok": True, "matched": 0, "error": "", "fatal": False})

    payload: list[dict[str, Any]] = []
    id_to_key: dict[str, str] = {}
    for idx, item in enumerate(batch_items):
        local_id = str(idx)
        id_to_key[local_id] = item["canon_key"]
        payload.append({
            "id": local_id,
            "src": item.get("source_id", ""),
            "rc": (item.get("raw_category") or "")[:60],
            "title": (item.get("title") or "")[:240],
            "price": item.get("price_disp", ""),
            "cycle": item.get("billing_cycle", ""),
            "summary": (item.get("summary") or "")[:140],
        })

    if llm_caller is not None:
        raw_list, trace = llm_caller(payload)
    else:
        raw_list, trace = _default_llm_caller(payload, preset_model_group=preset_model_group, timeout=timeout)

    err_txt = str((trace or {}).get("error") or "").strip()
    if not (trace or {}).get("ok") or not isinstance(raw_list, list):
        return (
            {},
            {
                "ok": False,
                "matched": 0,
                "error": err_txt or "LLM 未返回有效数组",
                "fatal": _is_fatal_ai_config_error(err_txt),
                "model_used": str((trace or {}).get("model_used") or ""),
            },
        )

    now = utc_now_iso()
    results_by_key: dict[str, dict[str, Any]] = {}
    for row in raw_list:
        if not isinstance(row, Mapping):
            continue
        rid = str(row.get("id") or "").strip()
        ck = id_to_key.get(rid)
        if not ck or ck in results_by_key:
            continue
        results_by_key[ck] = build_canonical_fields(row, canon_key=ck, source_tag="llm", updated_at=now)

    return (
        results_by_key,
        {
            "ok": bool(results_by_key),
            "matched": len(results_by_key),
            "error": "" if results_by_key else "返回条目未能匹配请求 ID",
            "fatal": False,
            "model_used": str((trace or {}).get("model_used") or ""),
        },
    )


def _get_classify_logger() -> logging.Logger:
    log_path = DEFAULT_LOG_DIR / "supply_classify.log"
    cl_logger = configure_named_logger(
        "virtual_shop.supply.classify",
        log_path=log_path,
        max_bytes=_CLASSIFY_LOG_MAX_BYTES,
        backup_count=_CLASSIFY_LOG_BACKUPS,
        stream_level=logging.INFO,
    )
    cl_logger.propagate = False
    return cl_logger


def _write_classify_audit(summary: Mapping[str, Any]) -> None:
    """写精简高信噪比的汇总日志与结构化 JSONL，绝不逐条刷屏（尊重无盘模式）。"""
    cl_logger = _get_classify_logger()
    cov = summary.get("coverage_pct", 0.0)
    header = (
        f"[CLASSIFY {summary['run_id']}] 完成 | 触发={summary['trigger']} | 模型组={summary.get('model_group', 'low')} | 状态={summary['status']} | "
        f"耗时={summary['duration_ms']}ms | 本轮更新={summary['offers_updated']}条 "
        f"(规则直通={summary['structured_applied']}, 缓存={summary['cache_applied']}, AI={summary['llm_offers_applied']}) | "
        f"AI批={summary['llm_batches_ok']}/{summary['llm_batches_total']} | "
        f"覆盖={summary['active_offers_tagged']}/{summary['active_offers_total']} ({cov}%) | "
        f"分组L1={summary['groups_l1_count']} / L2={summary['groups_l2_count']}"
    )
    if summary["status"] in ("ok", "idle"):
        cl_logger.info(header)
    else:
        cl_logger.warning("%s | 说明=%s", header, summary.get("error_summary") or "-")

    if is_file_logging_disabled():
        return

    append_bounded_jsonl(
        DEFAULT_LOG_DIR / "supply_classify_runs.jsonl",
        [json.dumps(dict(summary), ensure_ascii=False)],
        max_bytes=_CLASSIFY_LOG_MAX_BYTES,
        backup_count=2,
    )


def _format_price_disp(doc: Mapping[str, Any]) -> str:
    price = doc.get("price")
    cur = str(doc.get("currency") or "").strip()
    if price is None:
        return str(doc.get("price_text") or "")
    return f"{cur} {price}".strip()


def run_canonicalize_pass(
    store: Any,
    *,
    trigger: str = "manual",
    batch_size: int = 30,
    workers: int = 2,
    max_batches: int = 0,
    retag: bool = False,
    preset_model_group: str = "low",
    timeout: int = 180,
    llm_caller: Optional[Callable[[list[dict[str, Any]]], tuple[Optional[list[dict[str, Any]]], dict[str, Any]]]] = None,
    stop_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    """
    执行一轮全量/增量数据清洗打标与分组：
    1) 结构化直通源零 AI 秒标；
    2) 已缓存唯一键零 AI 批量复用；
    3) 剩余未见过标题按高影响度排序并发走纯大模型 9 维识别（仅按模型组调度，不指定具体模型），逐批原子落盘缓存与回填商品。
    """
    started_iso = utc_now_iso()
    t0 = time.perf_counter()
    run_id = uuid.uuid4().hex[:12]
    prompt_sha1 = get_canonical_prompt_sha1()
    norm_group = (preset_model_group or "low").strip().lower()
    if norm_group not in ("low", "medium", "high"):
        norm_group = "low"

    store.ping()
    store.ensure_indexes()

    # 拉取待清洗打标的活跃报价（仅读取轻量必要字段）
    docs = store.list_offers_for_canonicalize(only_untagged=(not retag))
    total_active = store.count_all_active_offers()

    structured_applied = 0
    cache_applied = 0
    llm_keys_tagged = 0
    llm_offers_applied = 0
    llm_batches_ok = 0
    llm_batches_failed = 0
    llm_batches_total = 0
    warning_notes: list[str] = []
    fatal_error = ""

    # Pass 1a: 原生结构化直通（0 AI）
    structured_updates: list[tuple[str, str, dict[str, Any]]] = []
    non_structured_docs: list[dict[str, Any]] = []
    now = utc_now_iso()
    for d in docs:
        ck = str(d.get("canon_key") or "").strip() or compute_canon_key(d)
        d["_ck"] = ck
        s_fields = classify_structured_offer(d, canon_key=ck, updated_at=now)
        if s_fields is not None:
            structured_updates.append((str(d["source_id"]), str(d["external_id"]), s_fields))
        else:
            non_structured_docs.append(d)

    if structured_updates:
        structured_applied = store.bulk_apply_offer_canonical_fields(structured_updates)

    missing_ck_rows = [
        (str(d["source_id"]), str(d["external_id"]), d["_ck"])
        for d in non_structured_docs
        if str(d.get("canon_key") or "").strip() != d["_ck"]
    ]
    if missing_ck_rows and hasattr(store, "bulk_set_offer_canon_keys"):
        store.bulk_set_offer_canon_keys(missing_ck_rows)

    # 按 canon_key 聚合同标题样本，准备查缓存 & 优先队列
    pending_by_key: dict[str, dict[str, Any]] = {}
    for d in non_structured_docs:
        ck = d["_ck"]
        bucket = pending_by_key.get(ck)
        if bucket is None:
            pending_by_key[ck] = {
                "canon_key": ck,
                "source_id": str(d.get("source_id") or ""),
                "raw_category": str(d.get("raw_category") or ""),
                "title": str(d.get("title") or ""),
                "price_disp": _format_price_disp(d),
                "billing_cycle": str(d.get("billing_cycle") or ""),
                "summary": str(d.get("summary") or ""),
                "count": 1,
                "has_instock": d.get("in_stock") is True,
                "is_game": d.get("category") == "game_giftcard",
            }
        else:
            bucket["count"] += 1
            if d.get("in_stock") is True and not bucket["has_instock"]:
                bucket["has_instock"] = True
            # 若已有样本 summary 较短，用信息更完整的在库样本补充
            cand_sum = str(d.get("summary") or "")
            if len(cand_sum) > len(bucket["summary"]):
                bucket["summary"] = cand_sum

    # Pass 1b: 查询持久化缓存 supply_canonical_cache（0 AI）
    pending_keys = list(pending_by_key.keys())
    if pending_keys and not retag:
        cached_map = store.get_canonical_cache_map(pending_keys)
        if cached_map:
            try:
                cache_applied = store.apply_canonical_cache_to_offers(cached_map, only_untagged=True)
            except TypeError:
                cache_applied = store.apply_canonical_cache_to_offers(cached_map)
            for ck in cached_map:
                pending_by_key.pop(ck, None)

    # Pass 2: 对仍缺分类的唯一键按高价值/高重复度优先走纯大模型
    remaining_items = sorted(
        pending_by_key.values(),
        key=lambda x: (1 if x["is_game"] else 0, 0 if x["has_instock"] else 1, -x["count"], x["canon_key"]),
    )
    safe_batch = max(1, min(int(batch_size), 50))
    batches: list[list[dict[str, Any]]] = [
        remaining_items[i : i + safe_batch]
        for i in range(0, len(remaining_items), safe_batch)
    ]
    if max_batches > 0:
        batches = batches[: int(max_batches)]

    llm_batches_total = len(batches)
    safe_workers = max(1, min(int(workers), 6))
    abort_event = threading.Event()
    used_models: set[str] = set()
    cl_logger = _get_classify_logger()

    if llm_batches_total > 0:
        pre_pending = max(0, sum(b["count"] for b in remaining_items))
        pre_tagged = max(0, total_active - pre_pending) if not retag else (structured_applied + cache_applied)
        pre_cov = round(pre_tagged * 100.0 / total_active, 1) if total_active > 0 else 100.0
        cl_logger.info(
            "[CLASSIFY %s] 启动 | 触发=%s | 模型组=%s | 待AI=%d唯一标题 (%d批, 并发=%d) | 规则直通=%d | 缓存复用=%d | 当前覆盖=%d/%d (%.1f%%)",
            run_id,
            trigger,
            norm_group,
            len(remaining_items),
            llm_batches_total,
            safe_workers,
            structured_applied,
            cache_applied,
            pre_tagged,
            total_active,
            pre_cov,
        )

    def _should_stop() -> bool:
        return abort_event.is_set() or (stop_event is not None and stop_event.is_set())

    waves_done = 0
    batches_done = 0
    last_progress_ts = time.perf_counter()

    # 按波次（每波最多 safe_workers 批）并发提交：一旦首个波次检测到未配 API Key 等致命错误立即中止，绝不打爆日志
    for wave_start in range(0, len(batches), safe_workers):
        if _should_stop():
            break
        wave = batches[wave_start : wave_start + safe_workers]
        if safe_workers == 1 or len(wave) == 1:
            wave_results = [
                (
                    wave_start + idx,
                    wave[idx],
                    classify_llm_batch(
                        wave[idx],
                        preset_model_group=norm_group,
                        timeout=timeout,
                        llm_caller=llm_caller,
                    ),
                )
                for idx in range(len(wave))
            ]
        else:
            wave_results = []
            with ThreadPoolExecutor(max_workers=len(wave)) as pool:
                fut_map = {
                    pool.submit(
                        classify_llm_batch,
                        b,
                        preset_model_group=norm_group,
                        timeout=timeout,
                        llm_caller=llm_caller,
                    ): (wave_start + idx, b)
                    for idx, b in enumerate(wave)
                }
                for fut in as_completed(fut_map):
                    b_idx, b_items = fut_map[fut]
                    try:
                        wave_results.append((b_idx, b_items, fut.result()))
                    except Exception as exc:
                        wave_results.append((
                            b_idx,
                            b_items,
                            ({}, {"ok": False, "matched": 0, "error": format_exc_summary(exc), "fatal": False}),
                        ))

        cache_docs: dict[str, dict[str, Any]] = {}
        wave_models: set[str] = set()
        for b_idx, b_items, (fields_map, meta) in wave_results:
            batches_done += 1
            model_used = str(meta.get("model_used") or "").strip()
            if model_used:
                used_models.add(model_used)
                wave_models.add(model_used)
            if meta.get("ok") and fields_map:
                llm_batches_ok += 1
                sample_lookup = {it["canon_key"]: it for it in b_items}
                for ck, fields in fields_map.items():
                    smp = sample_lookup.get(ck) or {}
                    cache_docs[ck] = {
                        **fields,
                        "prompt_sha1": prompt_sha1,
                        "sample_title": smp.get("title", ""),
                        "sample_source_id": smp.get("source_id", ""),
                    }
            else:
                llm_batches_failed += 1
                err_msg = str(meta.get("error") or "未知错误")
                if meta.get("fatal"):
                    if not fatal_error:
                        fatal_error = err_msg
                        abort_event.set()
                elif len(warning_notes) < 8:
                    warn_text = f"batch#{b_idx + 1} ({len(b_items)}条) 失败: {err_msg[:140]}"
                    warning_notes.append(warn_text)
                    cl_logger.warning("[CLASSIFY %s] [BATCH_WARN] %s", run_id, warn_text)

        wave_applied = 0
        if cache_docs:
            store.upsert_canonical_cache_batch(list(cache_docs.values()))
            try:
                wave_applied = store.apply_canonical_cache_to_offers(cache_docs, only_untagged=(not retag))
            except TypeError:
                wave_applied = store.apply_canonical_cache_to_offers(cache_docs)
            llm_keys_tagged += len(cache_docs)
            llm_offers_applied += wave_applied

        waves_done += 1
        now_perf = time.perf_counter()
        if (
            not _should_stop()
            and batches_done < llm_batches_total
            and (waves_done == 1 or (now_perf - last_progress_ts) >= 20.0)
        ):
            last_progress_ts = now_perf
            elapsed_s = max(0.1, now_perf - t0)
            pct = round(batches_done * 100.0 / llm_batches_total, 1)
            eta_min = round((elapsed_s / max(1, batches_done)) * max(0, llm_batches_total - batches_done) / 60.0, 1)
            total_updated_now = structured_applied + cache_applied + llm_offers_applied
            models_hint = ",".join(sorted(wave_models)[-2:]) or norm_group
            cl_logger.info(
                "[CLASSIFY %s] 进度 | AI批=%d/%d (%.1f%%) | 唯一键=%d/%d | 累计更新=%d条 (+%d) | 失败=%d | 已用=%.0fs | 预计剩余≈%.1fmin | 模型=%s",
                run_id,
                batches_done,
                llm_batches_total,
                pct,
                llm_keys_tagged,
                len(remaining_items),
                total_updated_now,
                wave_applied,
                llm_batches_failed,
                elapsed_s,
                eta_min,
                models_hint,
            )

    stats_after = store.get_canonical_stats()
    active_tagged = int(stats_after.get("active_tagged") or 0)
    total_offers = int(stats_after.get("total_active") or total_active)
    coverage_pct = round(active_tagged * 100.0 / total_offers, 1) if total_offers > 0 else 100.0
    offers_updated = structured_applied + cache_applied + llm_offers_applied

    if fatal_error:
        status = "skipped_no_key" if "密钥" in fatal_error else "auth_error"
    elif llm_batches_failed > 0 and llm_batches_ok == 0 and llm_batches_total > 0:
        status = "error"
    elif llm_batches_failed > 0 or (stop_event is not None and stop_event.is_set() and llm_batches_ok < llm_batches_total):
        status = "partial"
    elif offers_updated == 0 and not remaining_items:
        status = "idle"
    else:
        status = "ok"

    summary: dict[str, Any] = {
        "run_id": run_id,
        "trigger": trigger,
        "started_at": started_iso,
        "finished_at": utc_now_iso(),
        "duration_ms": int((time.perf_counter() - t0) * 1000),
        "status": status,
        "model_group": norm_group,
        "prompt_sha1": prompt_sha1,
        "models_used": sorted(used_models),
        "active_offers_total": total_offers,
        "active_offers_tagged": active_tagged,
        "pending_after": max(0, total_offers - active_tagged),
        "coverage_pct": coverage_pct,
        "pending_keys_initial": len(remaining_items),
        "structured_applied": structured_applied,
        "cache_applied": cache_applied,
        "llm_batches_total": llm_batches_total,
        "llm_batches_ok": llm_batches_ok,
        "llm_batches_failed": llm_batches_failed,
        "llm_keys_tagged": llm_keys_tagged,
        "llm_offers_applied": llm_offers_applied,
        "offers_updated": offers_updated,
        "groups_l1_count": int(stats_after.get("groups_l1_count") or 0),
        "groups_l2_count": int(stats_after.get("groups_l2_count") or 0),
        "by_category": stats_after.get("by_category") or [],
        "error_summary": fatal_error or (warning_notes[0] if warning_notes else ""),
    }

    if hasattr(store, "save_classify_run_summary"):
        store.save_classify_run_summary(summary)

    _write_classify_audit(summary)
    return summary
