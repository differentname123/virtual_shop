# -*- coding: utf-8 -*-
"""Layer 2 标准选品同步管线：仅基于 SupplyOffer 通用数据契约 1:1 映射至 gateway products。"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Mapping, Optional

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


def build_catalog_items(
    offers: list[SupplyOffer],
    source_display_names: Optional[Mapping[str, str]] = None,
) -> list[Item]:
    """将 SupplyOffer 列表按通用契约 1:1 转为标准 Item 列表，并做无偏见多源轮循排序。"""
    raw_names = source_display_names or {}
    clean_names = {sid: clean_source_label(name, sid) for sid, name in raw_names.items()}

    eligible = [offer for offer in offers if is_offer_eligible(offer)]
    if not eligible:
        return []

    by_source: dict[str, list[Item]] = defaultdict(list)
    now_iso = datetime.now(timezone.utc).isoformat()

    for offer in eligible:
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
    final_items: list[Item] = []
    for source_items in by_source.values():
        source_items.sort(key=lambda item: item.slug)
        for pos, item in enumerate(source_items):
            final_items.append(item.model_copy(update={"rank_score": float(-pos)}))

    final_items.sort(key=lambda item: (-item.rank_score, item.slug))
    return final_items


def sync_supply_to_catalog(
    *,
    keep_existing: bool = False,
    dry_run: bool = False,
    limit: Optional[int] = None,
) -> dict[str, Any]:
    """从 supply_offers 读取活跃供给，按通用契约同步发布到 products 集合。"""
    supply_store = SupplyStore()
    item_store = ItemStore()
    try:
        supply_store.ping()
        item_store.ping()

        raw_offers = list(supply_store._offers.find({"active": True}, {"_id": 0}))
        offers = [SupplyOffer.model_validate(doc) for doc in raw_offers]

        source_docs = list(
            supply_store._sources.find({}, {"_id": 0, "source_id": 1, "display_name": 1})
        )
        source_names = {
            str(d["source_id"]): str(d.get("display_name") or d["source_id"])
            for d in source_docs
            if d.get("source_id")
        }

        items = build_catalog_items(offers, source_display_names=source_names)
        if limit is not None and limit > 0:
            items = items[:limit]

        category_dist: dict[str, int] = defaultdict(int)
        for item in items:
            category_dist[item.category] += 1

        upserted = 0
        deactivated = 0
        if not dry_run and items:
            item_store.ensure_indexes()
            upserted, deactivated = item_store.bulk_upsert_items(
                items,
                deactivate_missing=not keep_existing,
            )

        return {
            "mongo_uri": mask_mongo_uri(item_store.config.uri),
            "db": item_store.config.db,
            "collection": item_store.config.collection,
            "source_offers_read": len(offers),
            "canonical_items": len(items),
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
