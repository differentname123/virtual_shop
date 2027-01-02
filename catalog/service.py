# -*- coding: utf-8 -*-
"""商品目录单一真源服务（供工作台与 /manage 统一复用，消除双胞胎校验逻辑）。"""
from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any, Mapping, Optional
from urllib.parse import urlsplit

from catalog.schema import Item
from catalog.sync import format_curated_price, is_valid_buy_url

_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9_-]+")
_ALLOWED_ROUTE_TYPES = ("markup", "cps", "direct")
_ALLOWED_FULFILL_MODES = ("auto", "manual", "direct")


def build_manual_item(
    payload: Mapping[str, Any],
    *,
    existing: Optional[Item] = None,
) -> tuple[Optional[Item], str]:
    """
    严格校验并构造手工维护的商品条目（Fail-Closed）：
    - 开启公开上架（enabled=True）前必须填写有效的 http(s) 购买/推广链接；
    - markup 路线自动清空 source_label，确保前台不泄露上游进货渠道；
    - 保留已有高权重排序值，避免编辑商品时排序掉队。
    """
    raw_slug = str(payload.get("slug") or (existing.slug if existing else "")).strip().lower()
    slug = _SLUG_CLEAN_RE.sub("-", raw_slug).strip("-")[:64]
    if not slug:
        return (None, "请输入有效的商品路径标识（仅支持小写字母、数字和短横线）")

    title = " ".join(str(payload.get("title") or "").split())[:140]
    if not title:
        return (None, "请输入商品标题")

    category = " ".join(str(payload.get("category") or "").split())[:40] or "AI 订阅"
    route_type = str(payload.get("route_type") or (existing.route_type if existing else "markup")).strip().lower()
    if route_type not in _ALLOWED_ROUTE_TYPES:
        route_type = "markup"

    currency = str(payload.get("currency") or (existing.currency if existing else "CNY")).strip().upper() or "CNY"
    try:
        sell_price = float(payload.get("sell_price"))
    except (TypeError, ValueError):
        return (None, "售价必须是合法数字")
    if sell_price < 0:
        return (None, "售价不能为负数")

    url = str(payload.get("url") or "").strip()
    if url:
        parsed = urlsplit(url)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc or not is_valid_buy_url(url):
            return (None, "购买/跳转链接必须是有效的 http:// 或 https:// 真实地址（不能包含占位符）")

    raw_enabled = payload.get("enabled")
    if raw_enabled is None:
        enabled = existing.enabled if existing is not None else False
    elif isinstance(raw_enabled, bool):
        enabled = raw_enabled
    else:
        enabled = str(raw_enabled).strip().lower() in ("1", "true", "on", "yes")

    if enabled and not url:
        return (None, "开启「前台公开上架」前必须先填写有效的购买/跳转链接；若先暂存草稿，请取消勾选上架")

    if "cover" in payload:
        cover = str(payload.get("cover") or "").strip()
    else:
        cover = str(existing.cover if existing else "").strip()
    if cover and not (
        cover.lower().startswith(("http://", "https://", "/static/", "/media/"))
        and (cover.startswith(("/static/", "/media/")) or urlsplit(cover).netloc)
    ):
        return (None, "封面图 URL 仅支持 http://、https://、/static/ 或 /media/ 路径")

    summary = " ".join(str(payload.get("summary") or "").split())[:160] or title

    raw_tags = payload.get("tags")
    if raw_tags is None and existing is not None:
        tags = list(existing.tags)
    elif isinstance(raw_tags, (list, tuple)):
        tags = [str(t).strip() for t in raw_tags if str(t).strip()][:3]
    else:
        tags = [t.strip() for t in re.split(r"[,，|]+", str(raw_tags or "")) if t.strip()][:3]

    original_price = str(
        payload.get("original_price")
        if payload.get("original_price") is not None
        else (existing.original_price if existing else "")
    ).strip()[:32]

    fulfill_mode = str(
        payload.get("fulfill_mode") or (existing.fulfill_mode if existing else "auto")
    ).strip().lower()
    if fulfill_mode not in _ALLOWED_FULFILL_MODES:
        fulfill_mode = "auto"

    raw_req_inputs = payload.get("required_inputs")
    if fulfill_mode == "direct":
        # 平台直发模式不经过 /get 提货中转，清空买家附加表单避免悬空配置
        required_inputs = []
    elif isinstance(raw_req_inputs, (list, tuple)):
        required_inputs = [str(x).strip() for x in raw_req_inputs if str(x).strip()][:8]
    elif raw_req_inputs is not None:
        required_inputs = [x.strip() for x in re.split(r"[,，|]+", str(raw_req_inputs)) if x.strip()][:8]
    else:
        required_inputs = list(existing.required_inputs) if existing else []

    content = str(
        payload.get("content")
        if payload.get("content") is not None
        else (existing.content if existing else "")
    ).strip()
    if not content:
        content = f"### 商品说明\n\n{summary}"

    delivery_note = str(
        payload.get("delivery_note")
        if payload.get("delivery_note") is not None
        else (existing.delivery_note if existing else "")
    ).strip()[:1200]

    action_url_template = str(
        payload.get("action_url_template")
        if payload.get("action_url_template") is not None
        else (existing.action_url_template if existing else "")
    ).strip()
    if action_url_template:
        parsed_action = urlsplit(action_url_template)
        if parsed_action.scheme.lower() not in ("http", "https") or not parsed_action.netloc:
            return (None, "交付后工具跳转链接模板必须以 http:// 或 https:// 开头且包含有效域名")

    # 买家侧如果是加价路线必须隐去源渠道标签，保证与上游脱敏隔离
    source_label = "" if route_type == "markup" else ("推荐官方直达" if route_type == "cps" else "官网直达")
    prev_rank = existing.rank_score if (existing and existing.rank_score > 1500) else 2000.0

    item = Item(
        slug=slug,
        title=title,
        summary=summary,
        cover=cover,
        category=category,
        tags=tags,
        price=format_curated_price(sell_price, currency, ""),
        price_value=round(sell_price, 4),
        currency=currency,
        original_price=original_price,
        source_id="manual_db",
        source_label=source_label,
        route_type=route_type,
        fulfill_mode=fulfill_mode,
        required_inputs=required_inputs,
        delivery_note=delivery_note,
        action_url_template=action_url_template,
        rank_score=prev_rank,
        updated_at=datetime.now(timezone.utc).isoformat(),
        content=content,
        url=url,
        enabled=enabled,
    )
    return (item, "")
