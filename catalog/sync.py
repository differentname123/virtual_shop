# -*- coding: utf-8 -*-
"""Layer 2 标准选品同步管线：仅基于 SupplyOffer 通用数据契约 1:1 映射至 gateway products。"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Mapping, Optional
from urllib.parse import urlsplit

from catalog.schema import Item
from catalog.store import ItemStore, mask_mongo_uri
from supply.schema import SupplyOffer
from supply.store import SupplyStore

CATEGORY_LABELS: dict[str, str] = {
    "ai_subscription": "AI 订阅",
    "ai_api": "AI 接口",
    "software": "正版软件",
    "streaming_shared": "流媒体会员",
    "game_giftcard": "游戏与礼品卡",
    "vps_cloud": "云服务器",
    "gpu_compute": "GPU 算力",
    "esim_travel": "全球 eSIM",
    "domain_ssl": "域名与证书",
    "proxy_ip": "代理网络",
    "plr_assets": "数字素材",
    "account_goods": "账号服务",
    "digital_goods": "数字权益",
    "sms_verify": "接码服务",
    "cps_promo": "云优惠活动",
    "knowledge_course": "知识专栏",
    "api_tool": "开发工具",
    "other": "其他虚拟品",
}

DELIVERY_LABELS: dict[str, str] = {
    "auto_api": "自动发货",
    "auto_card": "自动发卡",
    "cps_redirect": "官方直购",
    "api_relay": "接口直充",
    "api_call": "按量计费",
    "manual": "人工交付",
    "digital_download": "付款即下",
}

CYCLE_LABELS: dict[str, str] = {
    "monthly": "/月",
    "yearly": "/年",
    "hourly": "/小时",
    "quarterly": "/季",
    "semi-annually": "/半年",
    "30d": "/30天",
    "15d": "/15天",
    "10d": "/10天",
    "7d": "/7天",
    "5d": "/5天",
    "3d": "/3天",
    "24m": "/2年",
    "12m": "/年",
    "6m": "/半年",
    "3m": "/3个月",
    "1m": "/月",
}

_CURRENCY_PREFIXES: dict[str, str] = {
    "CNY": "¥",
    "RMB": "¥",
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
}

_UNKNOWN_WARRANTY_VALUES = frozenset({"", "未标注", "无", "none", "n/a", "null", "unknown"})
_WS_RE = re.compile(r"\s+")
_CURRENCY_SPACE_RE = re.compile(r"([¥$€£])\s+(?=\d)")
_DOMAIN_SUFFIX_RE = re.compile(r"\s*\([A-Za-z0-9.-]+\.[A-Za-z]{2,}\)\s*$")


def _format_exact_num(value: float) -> str:
    """保留上游原始有效精度，去掉无意义的尾部零。"""
    if value == 0:
        return "0"
    return f"{value:.6f}".rstrip("0").rstrip(".")


def _format_currency_amount(amount: float, currency: str) -> str:
    code = (currency or "").strip().upper()
    prefix = _CURRENCY_PREFIXES.get(code)
    num_str = _format_exact_num(amount)
    if prefix is not None:
        return f"{prefix}{num_str}"
    if code:
        return f"{code} {num_str}"
    return num_str


def format_authentic_price(offer: SupplyOffer) -> str:
    """按上游原币种、原单位与周期格式化展示价，绝不捏造跨币种汇率。"""
    raw_pt = _WS_RE.sub(" ", (offer.price_text or "").strip()).replace("￥", "¥")
    raw_pt = _CURRENCY_SPACE_RE.sub(r"\1", raw_pt)

    has_range = offer.price_max is not None and offer.price is not None and offer.price_max > offer.price
    # 原站 price_text 自带单位后缀（如 ¥2/百万tokens、$2/GB、$0.5/hr）且非区间价时原样保留
    if raw_pt and "/" in raw_pt and not has_range:
        return raw_pt

    if offer.price is None:
        return raw_pt or "见详情"

    cycle_suffix = CYCLE_LABELS.get((offer.billing_cycle or "").strip().lower(), "")
    if offer.price == 0:
        return f"免费{cycle_suffix}" if cycle_suffix else "免费"

    base = _format_currency_amount(offer.price, offer.currency)
    range_suffix = " 起" if has_range else ""
    return f"{base}{cycle_suffix}{range_suffix}"


def format_authentic_original_price(offer: SupplyOffer) -> str:
    """仅当上游提供明确原价且严格高于现价时，按原币种格式化划线原价。"""
    if offer.original_price is None or offer.price is None or offer.original_price <= offer.price:
        return ""
    cycle_suffix = CYCLE_LABELS.get((offer.billing_cycle or "").strip().lower(), "")
    return f"{_format_currency_amount(offer.original_price, offer.currency)}{cycle_suffix}"


def clean_source_label(display_name: str, source_id: str) -> str:
    """去掉 `(domain.com)` 后缀，提取简明渠道名称。"""
    cleaned = _DOMAIN_SUFFIX_RE.sub("", (display_name or "").strip()).strip()
    return cleaned or source_id


def is_offer_eligible(offer: SupplyOffer) -> bool:
    """仅基于 SupplyOffer 通用契约不变量判断准入边界。"""
    # 非活跃或缺少合法外链的记录不展示，防止死链
    if not offer.active:
        return False
    if not offer.title.strip():
        return False
    if not offer.url or not offer.url.startswith(("http://", "https://")):
        return False
    # 缺失有效数值标价不展示，避免价格栏为空
    if offer.price is None or offer.price < 0:
        return False
    # 明确标注缺货的 SKU 不上架，避免用户点开后无法购买
    if offer.in_stock is False:
        return False
    return True


def make_catalog_slug(source_id: str, external_id: str) -> str:
    """按 (source_id, external_id) 生成严格 1:1、幂等稳定的 slug。"""
    digest = hashlib.sha1(f"{source_id}:{external_id}".encode("utf-8")).hexdigest()[:10]
    safe_src = re.sub(r"[^a-z0-9_]+", "-", source_id.lower()).strip("-")
    return f"s-{safe_src}-{digest}"


def _escape_md_cell(value: Any) -> str:
    return _WS_RE.sub(" ", str(value or "").replace("|", "\\|").strip())


def _build_detail_markdown(
    offer: SupplyOffer,
    *,
    category_label: str,
    display_price: str,
    original_price: str,
    source_label: str,
) -> str:
    """只基于 SupplyOffer 通用字段生成客观事实 Markdown 表格，缺失字段直接省略。"""
    rows: list[tuple[str, str]] = [("分类", category_label)]
    if offer.raw_category and offer.raw_category.strip() != category_label:
        rows.append(("原站分类", offer.raw_category.strip()))

    rows.append(("标价", display_price))
    if offer.price_max is not None and offer.price is not None and offer.price_max > offer.price:
        low_str = _format_currency_amount(offer.price, offer.currency)
        high_str = _format_currency_amount(offer.price_max, offer.currency)
        rows.append(("价格区间", f"{low_str} ~ {high_str}"))
    if original_price:
        rows.append(("原价", original_price))
    if offer.currency:
        rows.append(("币种", offer.currency.strip().upper()))

    cycle_key = (offer.billing_cycle or "").strip().lower()
    cycle_label = CYCLE_LABELS.get(cycle_key, "")
    if cycle_label:
        rows.append(("计费周期", cycle_label.lstrip("/")))
    elif offer.billing_cycle.strip():
        rows.append(("计费周期", offer.billing_cycle.strip()))

    delivery_key = (offer.delivery_mode or "").strip().lower()
    delivery_label = DELIVERY_LABELS.get(delivery_key)
    if delivery_label:
        rows.append(("交付方式", delivery_label))
    elif offer.delivery_mode.strip():
        rows.append(("交付方式", offer.delivery_mode.strip()))

    if offer.in_stock is True:
        stock_desc = f"有货（约 {offer.stock_count} 件）" if offer.stock_count is not None else "有货"
        rows.append(("库存状态", stock_desc))
    elif offer.stock_count is not None:
        rows.append(("库存数量", str(offer.stock_count)))

    warranty = (offer.warranty or "").strip()
    if warranty.lower() not in _UNKNOWN_WARRANTY_VALUES:
        rows.append(("质保说明", warranty))

    if offer.shop_name.strip():
        rows.append(("商家", offer.shop_name.strip()))
    rows.append(("来源渠道", source_label))
    if offer.fetched_at.strip():
        rows.append(("采集时间", offer.fetched_at.strip()[:10]))

    lines = ["### 基本信息", "| 项目 | 说明 |", "| --- | --- |"]
    for key, val in rows:
        lines.append(f"| {_escape_md_cell(key)} | {_escape_md_cell(val)} |")
    sections = ["\n".join(lines)]

    rich_detail = (offer.detail_markdown or "").strip()
    if rich_detail:
        sections.append(f"### 原始商品详情与说明\n\n{rich_detail}")
    elif offer.specs:
        spec_rows: list[tuple[str, str]] = []
        for sk, sv in offer.specs.items():
            if sv is None or sv == "" or sv == []:
                continue
            val_str = ", ".join(str(x) for x in sv) if isinstance(sv, (list, tuple)) else str(sv)
            if val_str.strip():
                spec_rows.append((str(sk), val_str.strip()))
        if spec_rows:
            spec_lines = ["### 附带参数", "| 参数 | 值 |", "| --- | --- |"]
            for sk, sv in spec_rows:
                spec_lines.append(f"| {_escape_md_cell(sk)} | {_escape_md_cell(sv)} |")
            sections.append("\n".join(spec_lines))

    return "\n\n".join(sections)


def normalize_upstream_keys(raw: Any) -> list[tuple[str, str]]:
    """将 'source_id:external_id' 字符串或列表解析为规范化的上游键元组列表。"""
    entries: list[str] = []
    if isinstance(raw, str):
        entries = [raw]
    elif isinstance(raw, (list, tuple)):
        entries = [str(x) for x in raw if x is not None]
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in entries:
        text = item.strip()
        if ":" not in text:
            continue
        sid, eid = text.split(":", 1)
        pair = (sid.strip(), eid.strip())
        if pair[0] and pair[1] and pair not in seen:
            seen.add(pair)
            out.append(pair)
    return out


def matches_cps_source(
    offer: SupplyOffer,
    cps_sources: Optional[Mapping[str, Mapping[str, str]]],
) -> bool:
    """判断一条供给报价是否命中已配置的非空 CPS 返佣联盟参数。"""
    if not cps_sources:
        return False
    cleaned: dict[str, Mapping[str, str]] = {}
    for k, v in cps_sources.items():
        if not isinstance(v, Mapping):
            continue
        if any(str(pk).strip() and str(pv).strip() for pk, pv in v.items()):
            cleaned[str(k).strip().lower().removeprefix("www.")] = v
    if not cleaned:
        return False

    sid = (offer.source_id or "").strip().lower()
    if sid and sid in cleaned:
        return True
    host = (urlsplit(offer.url or "").hostname or "").lower().removeprefix("www.")
    if host:
        if host in cleaned:
            return True
        for key in cleaned:
            if "." in key and host.endswith(f".{key}"):
                return True
    return False


def _format_curated_price(sell_price: float, currency: str, billing_cycle: str) -> str:
    cur = (currency or "CNY").strip().upper()
    cycle_suffix = CYCLE_LABELS.get((billing_cycle or "").strip().lower(), "")
    if sell_price == 0:
        return f"免费{cycle_suffix}" if cycle_suffix else "免费"
    return f"{_format_currency_amount(sell_price, cur)}{cycle_suffix}"


_CURRENCY_RANK: dict[str, int] = {"CNY": 0, "RMB": 0, "USD": 1, "EUR": 2, "GBP": 3}
_PLACEHOLDER_URL_MARKERS: tuple[str, ...] = ("待替换", "你的链动小铺")


def _is_valid_buy_url(buy_url: str) -> bool:
    u = (buy_url or "").strip()
    return u.startswith(("http://", "https://")) and not any(m in u for m in _PLACEHOLDER_URL_MARKERS)


format_curated_price = _format_curated_price
is_valid_buy_url = _is_valid_buy_url


def _offer_matches_rule(offer: SupplyOffer, rule: Mapping[str, Any], default_currency: str) -> bool:
    if not offer.active:
        return False
    # 默认过滤纯雷达聚合页（不直接下单）与已知美元误标站点，避免误导采购
    if "ellaixshop.com" in (offer.url or "").lower():
        return False
    excluded_sources = {str(x).strip().lower() for x in (rule.get("exclude_sources") or ("openprice",)) if str(x).strip()}
    if offer.source_id.lower() in excluded_sources:
        return False
    if not bool(rule.get("allow_api_tokens", False)) and (offer.category == "ai_api" or offer.delivery_mode == "api_relay"):
        return False
    if not bool(rule.get("allow_cps", False)) and offer.delivery_mode == "cps_redirect":
        return False

    raw_curs = rule.get("currencies")
    if raw_curs:
        allowed_curs = {str(c).strip().upper() for c in raw_curs if str(c).strip()}
    elif rule.get("currency"):
        allowed_curs = {str(rule["currency"]).strip().upper()}
    else:
        allowed_curs = {default_currency.upper()} if default_currency else set()
    if allowed_curs and (offer.currency or "").strip().upper() not in allowed_curs:
        return False

    min_price = float(rule.get("min_price", 0.01) or 0.01)
    if offer.price is None or offer.price < min_price:
        return False
    max_price = rule.get("max_price")
    if max_price is not None and offer.price > float(max_price):
        return False

    hay = f"{offer.title} {offer.raw_category}".lower()
    for term in rule.get("include_all") or ():
        group = [alt.strip().lower() for alt in str(term).split("|") if alt.strip()]
        if group and not any(alt in hay for alt in group):
            return False

    any_terms = [str(t).strip().lower() for t in (rule.get("include_any") or ()) if str(t).strip()]
    if any_terms and not any(t in hay for t in any_terms):
        return False

    for bad in rule.get("exclude") or ():
        b = str(bad).strip().lower()
        if b and b in hay:
            return False
    return True


def match_offers_for_listing(
    listing: Mapping[str, Any],
    upstream_map: Mapping[tuple[str, str], SupplyOffer],
    *,
    all_offers: Optional[list[SupplyOffer]] = None,
) -> tuple[list[SupplyOffer], list[SupplyOffer]]:
    """
    为单条抽象标准商品解析「1 对 N」全部可用上游供应商（支持显式绑定 upstream + 关键词规则 match）。
    返回 (available_sorted, all_sorted)，按有货优先、同币种优先、进货价从低到高排序。
    """
    target_cur = str(listing.get("currency") or "CNY").strip().upper() or "CNY"
    explicit_keys = normalize_upstream_keys(listing.get("upstream"))
    explicit_rank = {k: idx for idx, k in enumerate(explicit_keys)}

    deduped: dict[tuple[str, str], SupplyOffer] = {}
    for k in explicit_keys:
        if k in upstream_map:
            deduped[k] = upstream_map[k]

    rule = listing.get("match")
    if isinstance(rule, Mapping):
        pool = all_offers if all_offers is not None else list(upstream_map.values())
        for o in pool:
            key = (o.source_id, o.external_id)
            if key not in deduped and _offer_matches_rule(o, rule, target_cur):
                deduped[key] = o

    def _sort_key(o: SupplyOffer) -> tuple[Any, ...]:
        is_avail = o.active and o.in_stock is not False
        cur = (o.currency or "").strip().upper()
        cur_prio = 0 if cur == target_cur else (1 + _CURRENCY_RANK.get(cur, 9))
        p_val = float(o.price) if o.price is not None else 9e9
        key = (o.source_id, o.external_id)
        exp_pos = explicit_rank.get(key, 9999)
        return (0 if is_avail else 1, cur_prio, p_val, exp_pos, o.source_id, o.external_id)

    all_sorted = sorted(deduped.values(), key=_sort_key)
    avail_sorted = [o for o in all_sorted if o.active and o.in_stock is not False]
    return (avail_sorted, all_sorted)


def evaluate_shop_listings(
    shop_listings: list[Mapping[str, Any]],
    upstream_map: Mapping[tuple[str, str], SupplyOffer],
    *,
    all_offers: Optional[list[SupplyOffer]] = None,
) -> list[dict[str, Any]]:
    """纯函数：计算每条标准商品的「1对N」备选供货排行、最低进货成本、毛利与缺货告警（SSOT）。"""
    rows: list[dict[str, Any]] = []
    for raw in shop_listings:
        if not isinstance(raw, Mapping):
            continue
        slug = str(raw.get("slug") or "").strip()
        title = str(raw.get("title") or "").strip()
        buy_url = str(raw.get("buy_url") or "").strip()
        has_valid_buy_url = _is_valid_buy_url(buy_url)
        currency = str(raw.get("currency") or "CNY").strip().upper() or "CNY"
        configured_enabled = bool(raw.get("enabled", True))
        auto_hide_oos = bool(raw.get("auto_hide_when_oos", True))
        min_margin_pct = float(raw.get("min_margin_pct", 10.0) or 0.0)

        try:
            sell_price = float(raw["sell_price"]) if raw.get("sell_price") not in (None, "") else None
        except (TypeError, ValueError):
            sell_price = None

        keys = normalize_upstream_keys(raw.get("upstream"))
        avail_sorted, all_sorted = match_offers_for_listing(raw, upstream_map, all_offers=all_offers)
        chosen = avail_sorted[0] if avail_sorted else (all_sorted[0] if all_sorted else None)
        any_available = bool(avail_sorted)

        alerts: list[str] = []
        if not configured_enabled:
            alerts.append("disabled")
        if not has_valid_buy_url:
            alerts.append("buy_url_missing")
        if (keys or isinstance(raw.get("match"), Mapping)) and not all_sorted:
            alerts.append("upstream_missing")
        elif all_sorted and not any_available:
            alerts.append("upstream_oos")

        up_price = chosen.price if chosen else None
        up_cur = (chosen.currency or "").strip().upper() if chosen else ""
        margin_amount: Optional[float] = None
        margin_pct: Optional[float] = None
        if sell_price is not None and up_price is not None:
            if up_cur and currency != up_cur:
                alerts.append("currency_mismatch")
            else:
                margin_amount = round(sell_price - up_price, 4)
                if sell_price > 0:
                    margin_pct = round(margin_amount * 100.0 / sell_price, 2)
                if margin_amount <= 0:
                    alerts.append("loss")
                elif margin_pct is not None and margin_pct < min_margin_pct:
                    alerts.append("margin_low")

        effective_enabled = (
            configured_enabled
            and bool(slug)
            and bool(title)
            and has_valid_buy_url
            and sell_price is not None
            and sell_price >= 0
            and not (auto_hide_oos and bool(all_sorted) and not any_available)
        )

        # 供内部工作台 1 秒选单下单：展示有货优先、底价从低到高的前 10 家可用供货渠道
        candidate_rows = [
            {
                "key": f"{o.source_id}:{o.external_id}",
                "source_id": o.source_id,
                "title": o.title,
                "price": o.price,
                "currency": o.currency,
                "available": bool(o.active and o.in_stock is not False),
                "stock_count": o.stock_count,
                "delivery_mode": o.delivery_mode,
                "is_auto_api": o.delivery_mode in ("auto_api", "api_call"),
                "warranty": o.warranty,
                "url": o.url,
            }
            for o in all_sorted[:10]
        ]

        rows.append({
            "slug": slug,
            "title": title,
            "category": str(raw.get("category") or "AI 订阅").strip(),
            "sell_price": sell_price,
            "currency": currency,
            "buy_url": buy_url if has_valid_buy_url else "",
            "configured_enabled": configured_enabled,
            "auto_hide_when_oos": auto_hide_oos,
            "min_margin_pct": min_margin_pct,
            "upstream_keys": [f"{s}:{e}" for s, e in keys],
            "primary_upstream": f"{chosen.source_id}:{chosen.external_id}" if chosen else (f"{keys[0][0]}:{keys[0][1]}" if keys else ""),
            "upstream_found": bool(all_sorted),
            "upstream_title": chosen.title if chosen else "",
            "upstream_price": up_price,
            "upstream_currency": up_cur,
            "upstream_in_stock": (chosen.active and chosen.in_stock is not False) if chosen else None,
            "upstream_url": chosen.url if chosen else "",
            "available_count": len(avail_sorted),
            "total_candidates": len(all_sorted),
            "candidates": candidate_rows,
            "margin_amount": margin_amount,
            "margin_pct": margin_pct,
            "effective_enabled": effective_enabled,
            "alerts": alerts,
        })
    return rows


def build_curated_markup_items(
    shop_listings: list[Mapping[str, Any]],
    upstream_map: Mapping[tuple[str, str], SupplyOffer],
    *,
    all_offers: Optional[list[SupplyOffer]] = None,
) -> list[Item]:
    """根据用户配置的 SHOP_LISTINGS 生成己方加价上架条目，隐藏上游成本并在上游全部缺货时自动停售。"""
    items: list[Item] = []
    now_iso = datetime.now(timezone.utc).isoformat()

    for idx, raw in enumerate(shop_listings):
        if not isinstance(raw, Mapping):
            continue
        slug = str(raw.get("slug") or "").strip()
        title = _WS_RE.sub(" ", str(raw.get("title") or "").strip())
        buy_url = str(raw.get("buy_url") or "").strip()
        if not slug or not title or not _is_valid_buy_url(buy_url):
            continue
        try:
            sell_price = float(raw["sell_price"])
        except (TypeError, ValueError, KeyError):
            continue
        if sell_price < 0:
            continue

        currency = str(raw.get("currency") or "CNY").strip().upper() or "CNY"
        billing_cycle = str(raw.get("billing_cycle") or "").strip().lower()
        category = str(raw.get("category") or "AI 订阅").strip() or "AI 订阅"
        configured_enabled = bool(raw.get("enabled", True))
        auto_hide_oos = bool(raw.get("auto_hide_when_oos", True))

        avail_sorted, all_sorted = match_offers_for_listing(raw, upstream_map, all_offers=all_offers)
        chosen = avail_sorted[0] if avail_sorted else (all_sorted[0] if all_sorted else None)
        any_available = bool(avail_sorted)
        effective_enabled = configured_enabled and not (auto_hide_oos and bool(all_sorted) and not any_available)

        display_price = _format_curated_price(sell_price, currency, billing_cycle)
        summary = _WS_RE.sub(" ", str(raw.get("summary") or (chosen.summary if chosen else "")).strip())[:160]
        raw_tags = raw.get("tags")
        tags = [str(t).strip() for t in raw_tags if str(t).strip()][:3] if isinstance(raw_tags, (list, tuple)) else []

        # 严禁向买家侧泄露上游进货价、上游渠道名或原采购链接，仅保留商品说明与可用须知
        custom_md = str(raw.get("content") or "").strip()
        if custom_md:
            content_md = custom_md
        elif chosen and chosen.detail_markdown.strip():
            content_md = f"### 商品说明与使用须知\n\n{chosen.detail_markdown.strip()}"
        else:
            content_md = f"### 商品说明\n\n{summary}" if summary else ""

        items.append(
            Item(
                slug=slug,
                title=title,
                summary=summary,
                cover=str(raw.get("cover") or "").strip(),
                category=category,
                tags=tags,
                price=display_price,
                price_value=sell_price,
                currency=currency,
                original_price=str(raw.get("original_price") or "").strip(),
                source_id="self",
                source_label="",
                route_type="markup",
                rank_score=1000.0 - float(idx),
                updated_at=(chosen.fetched_at if chosen and chosen.fetched_at else now_iso),
                content=content_md,
                url=buy_url,
                enabled=effective_enabled,
            )
        )
    return items


def build_catalog_items(
    offers: list[SupplyOffer],
    source_display_names: Optional[Mapping[str, str]] = None,
    *,
    publish_mode: str = "preview_all",
    shop_listings: Optional[list[Mapping[str, Any]]] = None,
    cps_sources: Optional[Mapping[str, Mapping[str, str]]] = None,
    extra_upstream_map: Optional[Mapping[tuple[str, str], SupplyOffer]] = None,
) -> list[Item]:
    """将自营加价商品与上游报价按双闭环规则转为标准 Item 列表。"""
    raw_names = source_display_names or {}
    clean_names = {sid: clean_source_label(name, sid) for sid, name in raw_names.items()}
    mode = (publish_mode or "preview_all").strip().lower()

    upstream_map: dict[tuple[str, str], SupplyOffer] = dict(extra_upstream_map or {})
    for o in offers:
        upstream_map[(o.source_id, o.external_id)] = o

    curated_items = build_curated_markup_items(list(shop_listings or []), upstream_map, all_offers=offers)

    eligible = [offer for offer in offers if is_offer_eligible(offer)]
    by_source: dict[str, list[Item]] = defaultdict(list)
    now_iso = datetime.now(timezone.utc).isoformat()

    for offer in eligible:
        is_cps = matches_cps_source(offer, cps_sources)
        if mode == "monetized_only" and not is_cps:
            continue

        title = _WS_RE.sub(" ", offer.title.strip())
        summary = _WS_RE.sub(" ", (offer.summary or "").strip())[:160]
        category_label = CATEGORY_LABELS.get(offer.category, "其他虚拟品")
        source_label = clean_names.get(offer.source_id, offer.source_id)
        display_price = format_authentic_price(offer)
        orig_price = format_authentic_original_price(offer)
        cover = offer.cover if offer.cover.lower().startswith(("http://", "https://", "/static/")) else ""

        # 前台短标签严格来自封闭通用字段（交付模式枚举、现货状态、渠道名），绝不塞入自由段落
        tags: list[str] = []
        delivery_tag = DELIVERY_LABELS.get((offer.delivery_mode or "").strip().lower())
        if delivery_tag:
            tags.append(delivery_tag)
        if offer.in_stock is True:
            tags.append("有货")
        if source_label and source_label not in tags:
            tags.append(source_label)

        item = Item(
            slug=make_catalog_slug(offer.source_id, offer.external_id),
            title=title,
            summary=summary,
            cover=cover,
            category=category_label,
            tags=tags[:3],
            price=display_price,
            price_value=offer.price,
            currency=offer.currency,
            original_price=orig_price,
            source_id=offer.source_id,
            source_label=source_label,
            route_type="cps" if is_cps else "",
            rank_score=0.0,
            updated_at=offer.fetched_at or now_iso,
            content=_build_detail_markdown(
                offer,
                category_label=category_label,
                display_price=display_price,
                original_price=orig_price,
                source_label=source_label,
            ),
            url=offer.url,
            enabled=True,
        )
        by_source[offer.source_id].append(item)

    # 无偏见等权轮循：每个来源内部按 slug 确定性排序并赋 rank_score = -pos，各来源完全平权交替展现
    raw_items: list[Item] = []
    for source_items in by_source.values():
        source_items.sort(key=lambda item: item.slug)
        for pos, item in enumerate(source_items):
            raw_items.append(item.model_copy(update={"rank_score": float(-pos)}))

    final_items = curated_items + raw_items
    final_items.sort(key=lambda item: (-item.rank_score, item.slug))
    return final_items


def _load_publish_settings() -> tuple[str, list[Mapping[str, Any]], dict[str, Mapping[str, str]]]:
    """从根目录 settings.py 读取发布模式、加价清单与 CPS 参数（测试隔离模式下退化为空）。"""
    if os.environ.get("VIRTUAL_SHOP_CONFIG_FILE"):
        return ("preview_all", [], {})
    try:
        import settings as app_settings  # type: ignore[import-not-found]
    except Exception:
        return ("preview_all", [], {})

    mode = str(getattr(app_settings, "PUBLISH_MODE", "preview_all") or "preview_all").strip().lower()
    raw_listings = getattr(app_settings, "SHOP_LISTINGS", [])
    listings = [x for x in raw_listings if isinstance(x, Mapping)] if isinstance(raw_listings, (list, tuple)) else []

    cps_merged: dict[str, Mapping[str, str]] = {}
    for attr in ("AFFILIATE_QUERY_PARAMS", "CPS_SOURCES"):
        val = getattr(app_settings, attr, None)
        if isinstance(val, Mapping):
            for k, p in val.items():
                if isinstance(p, Mapping):
                    cps_merged[str(k)] = p
    return (mode, listings, cps_merged)


def sync_supply_to_catalog(
    *,
    keep_existing: bool = False,
    dry_run: bool = False,
    limit: Optional[int] = None,
    publish_mode: Optional[str] = None,
    shop_listings: Optional[list[Mapping[str, Any]]] = None,
    cps_sources: Optional[Mapping[str, Mapping[str, str]]] = None,
) -> dict[str, Any]:
    """从 supply_offers 读取活跃供给，按双闭环规则发布到 products 集合。"""
    cfg_mode, cfg_listings, cfg_cps = _load_publish_settings()
    active_mode = (publish_mode if publish_mode is not None else cfg_mode) or "preview_all"
    active_listings = list(shop_listings) if shop_listings is not None else cfg_listings
    active_cps = cps_sources if cps_sources is not None else cfg_cps

    supply_store = SupplyStore()
    item_store = ItemStore()
    try:
        item_store.ping()

        # monetized_only 且未配置任何自营规则或 CPS 联盟参数时，跳过全量读取 supply_offers（避免无意义大库扫描）
        if active_mode == "monetized_only" and not active_listings and not active_cps:
            deactivated = 0
            if not dry_run:
                item_store.ensure_indexes()
                if not keep_existing:
                    res = item_store._collection.update_many(
                        {"enabled": True, "source_id": {"$ne": "manual_db"}},
                        {"$set": {"enabled": False}},
                    )
                    deactivated = int(res.modified_count)
            return {
                "mongo_uri": mask_mongo_uri(item_store.config.uri),
                "db": item_store.config.db,
                "collection": item_store.config.collection,
                "publish_mode": active_mode,
                "source_offers_read": 0,
                "canonical_items": 0,
                "upserted": 0,
                "deactivated": deactivated,
                "dry_run": dry_run,
                "categories": {},
            }

        supply_store.ping()

        raw_offers = list(supply_store._offers.find({"active": True}, {"_id": 0}))
        offers = [SupplyOffer.model_validate(doc) for doc in raw_offers]

        bound_keys: list[tuple[str, str]] = []
        for entry in active_listings:
            bound_keys.extend(normalize_upstream_keys(entry.get("upstream")))
        extra_upstream = supply_store.get_offers_by_keys(bound_keys) if bound_keys else {}

        source_docs = list(
            supply_store._sources.find({}, {"_id": 0, "source_id": 1, "display_name": 1})
        )
        source_names = {
            str(d["source_id"]): str(d.get("display_name") or d["source_id"])
            for d in source_docs
            if d.get("source_id")
        }

        items = build_catalog_items(
            offers,
            source_display_names=source_names,
            publish_mode=active_mode,
            shop_listings=active_listings,
            cps_sources=active_cps,
            extra_upstream_map=extra_upstream,
        )
        if limit is not None and limit > 0:
            items = items[:limit]

        category_dist: dict[str, int] = defaultdict(int)
        for item in items:
            if item.enabled:
                category_dist[item.category] += 1

        upserted = 0
        deactivated = 0
        if not dry_run:
            item_store.ensure_indexes()
            if items:
                upserted, deactivated = item_store.bulk_upsert_items(
                    items,
                    deactivate_missing=not keep_existing,
                )
            elif active_mode == "monetized_only" and not keep_existing:
                # 正式仅变现模式下若尚未配置任何上架品或 CPS 参数，必须显式下线旧未变现展示条目（但保留手工独立维护商品）
                res = item_store._collection.update_many(
                    {"enabled": True, "source_id": {"$ne": "manual_db"}},
                    {"$set": {"enabled": False}},
                )
                deactivated = int(res.modified_count)

        return {
            "mongo_uri": mask_mongo_uri(item_store.config.uri),
            "db": item_store.config.db,
            "collection": item_store.config.collection,
            "publish_mode": active_mode,
            "source_offers_read": len(offers),
            "canonical_items": sum(1 for i in items if i.enabled),
            "upserted": upserted,
            "deactivated": deactivated,
            "dry_run": dry_run,
            "categories": dict(sorted(category_dist.items(), key=lambda kv: -kv[1])),
        }
    finally:
        supply_store.close()
        item_store.close()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="将 supply_offers 按通用契约 1:1 同步到前台商品库 products。")
    parser.add_argument("--keep-existing", action="store_true", help="保留不在本次同步列表中的现有已上架商品")
    parser.add_argument("--dry-run", action="store_true", help="仅试跑统计，不写库")
    parser.add_argument("--limit", type=int, default=0, help="仅写入前 N 条商品（0 表示全量）")
    args = parser.parse_args(argv)

    summary = sync_supply_to_catalog(
        keep_existing=args.keep_existing,
        dry_run=args.dry_run,
        limit=args.limit if args.limit > 0 else None,
    )
    print(
        f"[catalog.sync] 读取活跃供给 {summary['source_offers_read']} 条 -> "
        f"合格入库 {summary['canonical_items']} 条 | "
        f"写入 {summary['upserted']} 条 | 下线旧条目 {summary['deactivated']} 条 "
        f"({summary['db']}.{summary['collection']})"
    )
    for cat, cnt in summary["categories"].items():
        print(f"  - {cat}: {cnt}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
