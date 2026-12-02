# -*- coding: utf-8 -*-
"""本地内部运营工作台 FastAPI 应用：清洗聚合选品、前台独立商品库 CRUD、巡检告警与点击统计。"""
from __future__ import annotations

import json
import re
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates

from catalog.curator import OfferGroupCard, build_operator_selection_view, cluster_offers_with_ai
from catalog.schema import Item
from catalog.store import ItemStore, StoreError
from catalog.sync import (
    CATEGORY_LABELS,
    evaluate_shop_listings,
    format_curated_price,
    is_valid_buy_url,
    normalize_upstream_keys,
)
from supply.schema import SupplyOffer
from supply.store import SupplyStore, SupplyStoreError
from telemetry.store import TelemetryStore, TelemetryStoreProtocol

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9_-]+")
_ALLOWED_ROUTE_TYPES = ("markup", "cps", "direct")

_EVENT_LABELS: dict[str, str] = {
    "price_up": "上游涨价",
    "price_down": "上游降价",
    "stock_out": "上游缺货",
    "stock_back": "恢复有货",
    "deactivated": "上游下架",
}

_ALERT_LABELS: dict[str, str] = {
    "buy_url_missing": "待填链动小铺购买链接（未对外发布）",
    "loss": "售价低于或等于成本（亏本）",
    "margin_low": "毛利率低于预警线",
    "upstream_oos": "绑定上游全部缺货/已下线",
    "upstream_missing": "未匹配到上游报价记录",
    "currency_mismatch": "售价与上游成本币种不一致",
    "disabled": "已手工禁用",
}


def build_listing_snippet(offer: SupplyOffer, *, markup_ratio: float = 1.3) -> str:
    """为指定上游报价生成可直接粘贴进 settings.py -> SHOP_LISTINGS 的 Python 字典片段。"""
    raw_slug = f"{offer.source_id}-{offer.external_id}".lower()
    slug = _SLUG_CLEAN_RE.sub("-", raw_slug).strip("-")[:48] or f"{offer.source_id}-item"
    cat_label = CATEGORY_LABELS.get(offer.category, "AI 订阅")
    currency = (offer.currency or "CNY").strip().upper() or "CNY"
    if offer.price is not None and offer.price > 0:
        sell_price = round(float(offer.price) * markup_ratio, 2)
        cost_note = f"# 上游参考底价: {offer.price:g} {currency} ({offer.source_id})"
    else:
        sell_price = 0.0
        cost_note = f"# 上游参考底价未知 ({offer.source_id})"

    snippet_dict = {
        "slug": slug,
        "title": offer.title,
        "category": cat_label,
        "sell_price": sell_price,
        "currency": currency,
        "billing_cycle": offer.billing_cycle or "",
        "buy_url": "https://你的链动小铺购买链接/待替换",
        "upstream": f"{offer.source_id}:{offer.external_id}",
        "summary": offer.summary[:120],
        "tags": [t for t in offer.tags[:2] if t and ":" not in t],
        "auto_hide_when_oos": True,
        "min_margin_pct": 10.0,
        "enabled": True,
    }
    body = json.dumps(snippet_dict, ensure_ascii=False, indent=4)
    body = body.replace(": true", ": True").replace(": false", ": False").replace(": null", ": None")
    return f"{cost_note}\n{body},"


def _resolve_settings_obj(settings_module: Any) -> Any:
    if settings_module is not None:
        return settings_module
    try:
        import settings as app_settings  # type: ignore[import-not-found]
        return app_settings
    except Exception:
        return object()


def _safe_settings_snapshot(settings_obj: Any) -> dict[str, Any]:
    raw_listings = getattr(settings_obj, "SHOP_LISTINGS", [])
    listings = [x for x in raw_listings if isinstance(x, Mapping)] if isinstance(raw_listings, (list, tuple)) else []

    cps_merged: dict[str, dict[str, str]] = {}
    for attr in ("AFFILIATE_QUERY_PARAMS", "CPS_SOURCES"):
        val = getattr(settings_obj, attr, None)
        if isinstance(val, Mapping):
            for k, p in val.items():
                if isinstance(p, Mapping):
                    clean_p = {str(pk): str(pv) for pk, pv in p.items() if str(pk).strip() and str(pv).strip()}
                    if clean_p:
                        cps_merged[str(k)] = clean_p

    enabled_sources = [str(s) for s in getattr(settings_obj, "ENABLED_SOURCES", []) if str(s).strip()]
    publish_mode = str(getattr(settings_obj, "PUBLISH_MODE", "preview_all") or "preview_all").strip()
    raw_host = str(getattr(settings_obj, "HOST", "127.0.0.1") or "127.0.0.1").strip()
    raw_port = int(getattr(settings_obj, "PORT", 8888) or 8888)
    public_host = "127.0.0.1" if raw_host in ("0.0.0.0", "::", "") else raw_host
    return {
        "site_title": str(getattr(settings_obj, "SITE_TITLE", "Virtual Shop") or "Virtual Shop"),
        "publish_mode": publish_mode,
        "storefront_base_url": f"http://{public_host}:{raw_port}",
        "shop_listings": listings,
        "cps_sources": cps_merged,
        "enabled_sources": enabled_sources,
    }


def _build_group_prefill(group: OfferGroupCard) -> dict[str, Any]:
    """生成选品卡片一键上架到前台独立商品库的预填载荷（绝不在正文中漏出进货底价）。"""
    best = group.best_offer.offer
    route_type = "cps" if group.route_code == "cps" else "markup"
    clean_tags = [t for t in (group.delivery_label, group.category_label) if t][:2]
    summary_text = (best.summary or group.display_title)[:160]
    detail_parts = [f"### 商品简介\n\n{group.display_title}"]
    if group.warranty_clean and "未明确" not in group.warranty_clean:
        detail_parts.append(f"- 质保说明：{group.warranty_clean}")
    detail_parts.append(f"- 交付方式：{group.delivery_label}")
    if best.detail_markdown.strip():
        detail_parts.append(best.detail_markdown.strip())
    cost_note = (
        f"全网最低进货价: {group.currency} {group.min_price:g}"
        f"（{group.source_count} 家在售 / 共 {group.offer_count} 条；最低源 {best.source_id}:{best.external_id}）"
    )
    return {
        "slug": group.suggested_slug,
        "title": group.display_title,
        "category": group.category_label,
        "route_type": route_type,
        "sell_price": group.suggested_sell_price,
        "currency": group.currency,
        "original_price": "",
        "url": best.url if route_type == "cps" else "",
        "cover": best.cover if best.cover.lower().startswith(("http://", "https://", "/static/")) else "",
        "summary": summary_text,
        "tags": ", ".join(clean_tags),
        "content": "\n\n".join(detail_parts),
        "enabled": route_type == "cps" and bool(best.url),
        "cost_note": cost_note,
    }


def _build_item_from_payload(payload: Mapping[str, Any], *, existing: Optional[Item] = None) -> tuple[Optional[Item], str]:
    """严格校验工作台提交的前台商品字段（Fail-Closed：缺购买链接时禁止直接公开上线）。"""
    raw_slug = str(payload.get("slug") or "").strip().lower()
    slug = _SLUG_CLEAN_RE.sub("-", raw_slug).strip("-")[:64]
    if not slug:
        return (None, "请输入有效的商品路径标识（仅支持小写字母、数字和短横线）")

    title = " ".join(str(payload.get("title") or "").split())[:140]
    if not title:
        return (None, "请输入商品标题")

    category = " ".join(str(payload.get("category") or "").split())[:40] or "AI 订阅"
    route_type = str(payload.get("route_type") or "markup").strip().lower()
    if route_type not in _ALLOWED_ROUTE_TYPES:
        route_type = "markup"

    currency = str(payload.get("currency") or "CNY").strip().upper() or "CNY"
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
            return (None, "购买/跳转链接必须是有效的 http:// 或 https:// 真实地址（不能包含待替换占位符）")

    raw_enabled = payload.get("enabled")
    enabled = raw_enabled if isinstance(raw_enabled, bool) else str(raw_enabled or "").strip().lower() in ("1", "true", "on", "yes")
    if enabled and not url:
        return (None, "开启「立即公开上架」前必须先填写真实购买/推广跳转链接；如想先暂存草稿，请取消勾选立即上架")

    cover = str(payload.get("cover") or "").strip()
    if cover and not (cover.lower().startswith(("http://", "https://", "/static/")) and (cover.startswith("/static/") or urlsplit(cover).netloc)):
        return (None, "封面图 URL 仅支持 http://、https:// 或 /static/ 路径")

    summary = " ".join(str(payload.get("summary") or "").split())[:160] or title
    raw_tags = payload.get("tags")
    if isinstance(raw_tags, (list, tuple)):
        tags = [str(t).strip() for t in raw_tags if str(t).strip()][:3]
    else:
        tags = [t.strip() for t in re.split(r"[,，|]+", str(raw_tags or "")) if t.strip()][:3]

    original_price = str(payload.get("original_price") or "").strip()[:32]
    content = str(payload.get("content") or "").strip()
    if not content:
        content = f"### 商品说明\n\n{summary}"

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
        rank_score=prev_rank,
        updated_at=datetime.now(timezone.utc).isoformat(),
        content=content,
        url=url,
        enabled=enabled,
    )
    return (item, "")


def create_workbench_app(
    *,
    supply_store: Optional[Any] = None,
    item_store: Optional[Any] = None,
    telemetry_store: Optional[TelemetryStoreProtocol] = None,
    refresh_fn: Optional[Callable[[], dict[str, Any]]] = None,
    settings_module: Any = None,
) -> FastAPI:
    """创建本地内部选品与监控工作台（严禁对外网开放）。"""
    owned_supply: Optional[SupplyStore] = None
    owned_items: Optional[ItemStore] = None
    owned_telemetry: Optional[TelemetryStore] = None
    active_supply = supply_store
    if active_supply is None:
        owned_supply = SupplyStore()
        active_supply = owned_supply

    active_items: Optional[Any] = item_store
    if active_items is None and supply_store is None:
        owned_items = ItemStore()
        active_items = owned_items

    active_telemetry: Optional[TelemetryStoreProtocol] = telemetry_store
    if active_telemetry is None and supply_store is None:
        owned_telemetry = TelemetryStore()
        active_telemetry = owned_telemetry

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            if owned_supply is not None:
                owned_supply.close()
            if owned_items is not None:
                owned_items.close()
            if owned_telemetry is not None:
                owned_telemetry.close()

    app = FastAPI(title="Virtual Shop 内部工作台", lifespan=lifespan)
    templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))
    templates.env.globals["category_labels"] = CATEGORY_LABELS
    templates.env.globals["event_labels"] = _EVENT_LABELS
    templates.env.globals["alert_labels"] = _ALERT_LABELS

    refresh_lock = threading.Lock()
    refresh_state: dict[str, Any] = {
        "running": False,
        "started_at": "",
        "finished_at": "",
        "last_result": None,
        "last_error": "",
    }

    def _ctx_base(active_tab: str) -> dict[str, Any]:
        cfg = _safe_settings_snapshot(_resolve_settings_obj(settings_module))
        return {
            "active_tab": active_tab,
            "site_title": cfg["site_title"],
            "publish_mode": cfg["publish_mode"],
            "refresh_state": dict(refresh_state),
            "cfg": cfg,
        }

    def _load_active_offers_pool(*, only_enabled_sources: bool, enabled_sources: list[str], source_id: str = "") -> list[SupplyOffer]:
        if hasattr(active_supply, "list_active_offers_light"):
            pool = active_supply.list_active_offers_light(limit=20000)
        else:
            pool = active_supply.query_offers(page_size=200)["items"]
        if source_id:
            return [o for o in pool if o.source_id == source_id]
        if only_enabled_sources and enabled_sources:
            enabled_set = set(enabled_sources)
            return [o for o in pool if o.source_id in enabled_set]
        return pool

    def _collect_listed_lookup(listings: list[Mapping[str, Any]]) -> dict[str, list[str]]:
        lookup: dict[str, list[str]] = {}
        for entry in listings:
            s = str(entry.get("slug") or "").strip()
            if s:
                lookup.setdefault(s, []).append(s)
                for src, eid in normalize_upstream_keys(entry.get("upstream")):
                    lookup.setdefault(f"{src}:{eid}", []).append(s)
        if active_items is not None:
            try:
                for it in active_items.list_all_items(only_managed=True, limit=500):
                    if it.enabled:
                        lookup.setdefault(it.slug, []).append(it.slug)
            except Exception:
                pass
        return lookup

    @app.get("/", response_class=HTMLResponse)
    async def offers_page(
        request: Request,
        q: str = "",
        source_id: str = "",
        category: str = "",
        route: str = "",
        currency: str = "",
        in_stock: str = "",
        scope: str = "enabled",
        view: str = "clean",
        sort: str = "",
        page: int = 1,
    ) -> HTMLResponse:
        ctx = _ctx_base("offers")
        view_mode = "raw" if view.strip().lower() == "raw" else "clean"
        scope_mode = "all" if scope.strip().lower() == "all" else "enabled"
        only_stock = in_stock.strip().lower() in ("1", "true", "on", "yes")
        error_msg = ""
        source_options: list[str] = list(ctx["cfg"]["enabled_sources"])

        try:
            statuses = active_supply.list_source_statuses()
            for rec in statuses:
                if rec.source_id not in source_options:
                    source_options.append(rec.source_id)
        except Exception as exc:
            error_msg = str(exc)

        if view_mode == "raw":
            raw_sort = sort.strip() or "price_asc"
            res = {"items": [], "total": 0, "page": 1, "page_size": 30, "total_pages": 1}
            try:
                res = active_supply.query_offers(
                    q=q.strip() or None,
                    source_id=source_id.strip() or None,
                    category=category.strip() or None,
                    in_stock_only=only_stock,
                    sort=raw_sort,
                    page=page,
                    page_size=30,
                )
            except (SupplyStoreError, Exception) as exc:
                error_msg = str(exc)

            rows = [
                {
                    "offer": offer,
                    "cat_label": CATEGORY_LABELS.get(offer.category, offer.category),
                    "snippet": build_listing_snippet(offer),
                }
                for offer in res["items"]
            ]
            ctx.update({
                "page_title": "原始全量供货报价",
                "view_mode": "raw",
                "scope_mode": scope_mode,
                "q": q.strip(),
                "source_id": source_id.strip(),
                "category": category.strip(),
                "route": route.strip(),
                "currency": currency.strip().upper(),
                "in_stock_only": only_stock,
                "sort": raw_sort,
                "rows": rows,
                "result": res,
                "selection": None,
                "group_cards": [],
                "source_options": source_options,
                "error_msg": error_msg,
            })
            return templates.TemplateResponse(request=request, name="offers.html", context=ctx)

        # 默认「清洗聚合选品视图」：折叠 API 碎片/接码矩阵/缺货诱饵，合并多源同款，直接给出可上架决策卡
        clean_sort = sort.strip() or "popular"
        selection: dict[str, Any] = {
            "groups": [],
            "total_raw": 0,
            "total_clean": 0,
            "total_groups": 0,
            "filtered_breakdown": {},
            "category_counts": [],
            "route_counts": {},
            "currency_options": [],
            "page": 1,
            "page_size": 24,
            "total_pages": 1,
        }
        try:
            pool = _load_active_offers_pool(
                only_enabled_sources=(scope_mode == "enabled"),
                enabled_sources=ctx["cfg"]["enabled_sources"],
                source_id=source_id.strip(),
            )
            listed_lookup = _collect_listed_lookup(ctx["cfg"]["shop_listings"])
            selection = build_operator_selection_view(
                pool,
                category=category.strip(),
                route_filter=route.strip(),
                currency=currency.strip(),
                q=q.strip(),
                include_noise=False,
                cps_sources=ctx["cfg"]["cps_sources"],
                listed_titles_or_slugs=listed_lookup,
                sort=clean_sort,
                page=page,
                page_size=24,
            )
        except (SupplyStoreError, Exception) as exc:
            error_msg = str(exc)

        group_cards = [
            {
                "group": g,
                "prefill": _build_group_prefill(g),
                "best_snippet": build_listing_snippet(g.best_offer.offer),
                "candidate_snippets": [build_listing_snippet(c.offer) for c in g.candidates],
            }
            for g in selection["groups"]
        ]
        ctx.update({
            "page_title": "清洗聚合选品台",
            "view_mode": "clean",
            "scope_mode": scope_mode,
            "q": q.strip(),
            "source_id": source_id.strip(),
            "category": category.strip(),
            "route": route.strip(),
            "currency": currency.strip().upper(),
            "in_stock_only": only_stock,
            "sort": clean_sort,
            "rows": [],
            "result": {"total": selection["total_groups"], "page": selection["page"], "total_pages": selection["total_pages"]},
            "selection": selection,
            "group_cards": group_cards,
            "source_options": source_options,
            "error_msg": error_msg,
        })
        return templates.TemplateResponse(request=request, name="offers.html", context=ctx)

    @app.get("/storefront", response_class=HTMLResponse)
    async def storefront_page(request: Request, show: str = "managed") -> HTMLResponse:
        ctx = _ctx_base("storefront")
        show_mode = "all" if show.strip().lower() == "all" else "managed"
        items: list[Item] = []
        buckets = {"manual_total": 0, "manual_enabled": 0, "self_enabled": 0, "raw_enabled": 0}
        error_msg = ""
        if active_items is None:
            error_msg = "当前模式未连接前台商品数据库（products）"
        else:
            try:
                buckets = active_items.count_source_buckets()
                items = active_items.list_all_items(only_managed=(show_mode != "all"), limit=300)
            except (StoreError, Exception) as exc:
                error_msg = str(exc)

        ctx.update({
            "page_title": "前台独立商品库",
            "show_mode": show_mode,
            "items": items,
            "buckets": buckets,
            "error_msg": error_msg,
        })
        return templates.TemplateResponse(request=request, name="storefront.html", context=ctx)

    @app.get("/listings", response_class=HTMLResponse)
    async def listings_page(request: Request) -> HTMLResponse:
        ctx = _ctx_base("listings")
        listings = ctx["cfg"]["shop_listings"]
        keys: list[tuple[str, str]] = []
        for entry in listings:
            keys.extend(normalize_upstream_keys(entry.get("upstream")))

        error_msg = ""
        upstream_map: dict[tuple[str, str], SupplyOffer] = {}
        all_offers: Optional[list[SupplyOffer]] = None
        has_match_rules = any(isinstance(entry.get("match"), Mapping) for entry in listings if isinstance(entry, Mapping))
        try:
            if keys:
                upstream_map = active_supply.get_offers_by_keys(keys)
            if has_match_rules:
                if hasattr(active_supply, "list_active_offers_light"):
                    all_offers = active_supply.list_active_offers_light()
                else:
                    all_offers = active_supply.query_offers(page_size=60)["items"]
        except Exception as exc:
            error_msg = str(exc)

        evaluated = evaluate_shop_listings(listings, upstream_map, all_offers=all_offers)
        alert_count = sum(1 for r in evaluated if r["alerts"])
        ctx.update({
            "page_title": "自营商品与佣金巡检",
            "evaluated": evaluated,
            "alert_count": alert_count,
            "cps_sources": ctx["cfg"]["cps_sources"],
            "error_msg": error_msg,
        })
        return templates.TemplateResponse(request=request, name="listings.html", context=ctx)

    @app.get("/alerts", response_class=HTMLResponse)
    async def alerts_page(
        request: Request,
        event_type: str = "",
        source_id: str = "",
    ) -> HTMLResponse:
        ctx = _ctx_base("alerts")
        bound_keys: set[tuple[str, str]] = set()
        for entry in ctx["cfg"]["shop_listings"]:
            bound_keys.update(normalize_upstream_keys(entry.get("upstream")))

        events: list[dict[str, Any]] = []
        error_msg = ""
        try:
            events = active_supply.list_recent_events(
                limit=100,
                event_type=event_type.strip() or None,
                source_id=source_id.strip() or None,
            )
        except Exception as exc:
            error_msg = str(exc)

        for ev in events:
            pair = (str(ev.get("source_id") or ""), str(ev.get("external_id") or ""))
            ev["is_bound"] = pair in bound_keys
            ca = ev.get("created_at")
            ev["time_text"] = ca.strftime("%Y-%m-%d %H:%M") if hasattr(ca, "strftime") else str(ca or "")[:16]

        ctx.update({
            "page_title": "价格与库存异动告警",
            "events": events,
            "event_type": event_type.strip(),
            "source_id": source_id.strip(),
            "error_msg": error_msg,
        })
        return templates.TemplateResponse(request=request, name="alerts.html", context=ctx)

    @app.get("/stats", response_class=HTMLResponse)
    async def stats_page(request: Request, days: int = 7) -> HTMLResponse:
        ctx = _ctx_base("stats")
        enabled_set = set(ctx["cfg"]["enabled_sources"])
        source_statuses = []
        supply_stats: dict[str, Any] = {}
        error_msg = ""
        try:
            all_statuses = active_supply.list_source_statuses()
            source_statuses = (
                [s for s in all_statuses if s.source_id in enabled_set]
                if enabled_set
                else all_statuses
            )
            supply_stats = active_supply.get_offer_stats()
        except Exception as exc:
            error_msg = str(exc)

        telemetry_summary: dict[str, Any] = {
            "days": days,
            "total_views": 0,
            "total_clicks": 0,
            "by_route": {},
            "top_clicked": [],
            "top_viewed": [],
        }
        if active_telemetry is not None:
            telemetry_summary = active_telemetry.get_summary(days=days)

        ctx.update({
            "page_title": "源头健康与转化统计",
            "days": days,
            "source_statuses": source_statuses,
            "supply_stats": supply_stats,
            "telemetry": telemetry_summary,
            "error_msg": error_msg,
        })
        return templates.TemplateResponse(request=request, name="stats.html", context=ctx)

    @app.get("/api/storefront/item")
    async def get_storefront_item(slug: str = "") -> JSONResponse:
        if active_items is None:
            return JSONResponse({"ok": False, "error": "未连接前台数据库"}, status_code=503)
        try:
            item = active_items.get_any_by_slug(slug.strip())
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
        if item is None:
            return JSONResponse({"ok": False, "error": "未找到对应商品"}, status_code=404)
        return JSONResponse({
            "ok": True,
            "item": {
                "slug": item.slug,
                "title": item.title,
                "category": item.category,
                "route_type": item.route_type or "markup",
                "sell_price": item.price_value if item.price_value is not None else 0.0,
                "currency": item.currency or "CNY",
                "original_price": item.original_price,
                "url": item.url,
                "cover": item.cover,
                "summary": item.summary,
                "tags": ", ".join(item.tags),
                "content": item.content,
                "enabled": item.enabled,
                "source_id": item.source_id,
            },
        })

    @app.post("/api/storefront/save")
    async def save_storefront_item(request: Request) -> JSONResponse:
        if active_items is None:
            return JSONResponse({"ok": False, "error": "未连接前台数据库"}, status_code=503)
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "请求体必须是合法 JSON"}, status_code=400)
        if not isinstance(payload, Mapping):
            return JSONResponse({"ok": False, "error": "请求参数格式错误"}, status_code=400)

        slug_hint = _SLUG_CLEAN_RE.sub("-", str(payload.get("slug") or "").strip().lower()).strip("-")[:64]
        existing = None
        if slug_hint:
            try:
                existing = active_items.get_any_by_slug(slug_hint)
            except Exception:
                existing = None

        item, err = _build_item_from_payload(payload, existing=existing)
        if item is None:
            return JSONResponse({"ok": False, "error": err}, status_code=400)

        try:
            active_items.save_item(item)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"写入数据库失败: {exc}"}, status_code=500)

        cfg = _safe_settings_snapshot(_resolve_settings_obj(settings_module))
        return JSONResponse({
            "ok": True,
            "slug": item.slug,
            "enabled": item.enabled,
            "public_url": f"{cfg['storefront_base_url']}/p/{item.slug}",
            "message": f"已写入独立前台商品库（{item.slug}）",
        })

    @app.post("/api/storefront/toggle")
    async def toggle_storefront_item(request: Request) -> JSONResponse:
        if active_items is None:
            return JSONResponse({"ok": False, "error": "未连接前台数据库"}, status_code=503)
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "请求体必须是 JSON"}, status_code=400)
        slug = str((payload or {}).get("slug") or "").strip()
        enabled = bool((payload or {}).get("enabled", False))
        try:
            ok = active_items.set_item_enabled(slug, enabled)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
        if not ok:
            return JSONResponse({"ok": False, "error": "未找到该商品"}, status_code=404)
        return JSONResponse({"ok": True, "slug": slug, "enabled": enabled})

    @app.post("/api/storefront/delete")
    async def delete_storefront_item(request: Request) -> JSONResponse:
        if active_items is None:
            return JSONResponse({"ok": False, "error": "未连接前台数据库"}, status_code=503)
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "请求体必须是 JSON"}, status_code=400)
        slug = str((payload or {}).get("slug") or "").strip()
        try:
            ok = active_items.delete_item(slug)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
        if not ok:
            return JSONResponse({"ok": False, "error": "未找到该商品"}, status_code=404)
        return JSONResponse({"ok": True, "slug": slug})

    @app.post("/api/storefront/deactivate-raw")
    async def deactivate_raw_preview_items() -> JSONResponse:
        if active_items is None:
            return JSONResponse({"ok": False, "error": "未连接前台数据库"}, status_code=503)
        try:
            count = active_items.deactivate_non_manual_items()
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)
        return JSONResponse({"ok": True, "deactivated": count, "message": f"已下线 {count} 条旧预览商品，前台仅展示你的自建与精选商品"})

    @app.post("/api/ai-cluster")
    async def run_ai_cluster(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        q = str((payload or {}).get("q") or "").strip().lower()
        cat = str((payload or {}).get("category") or "").strip()
        cfg = _safe_settings_snapshot(_resolve_settings_obj(settings_module))
        try:
            pool = _load_active_offers_pool(
                only_enabled_sources=True,
                enabled_sources=cfg["enabled_sources"],
            )
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"读取货源失败: {exc}"}, status_code=500)

        filtered = []
        for o in pool:
            if cat and o.category != cat and CATEGORY_LABELS.get(o.category, "") != cat:
                continue
            if q and not all(tok in f"{o.title} {o.summary} {o.source_id}".lower() for tok in q.split()):
                continue
            filtered.append(o)

        proposals, trace = cluster_offers_with_ai(filtered, max_candidates=60)
        if not proposals:
            err = (trace or {}).get("error") or "未调用成功，请检查是否已配置可用大模型 API 密钥"
            return JSONResponse({"ok": False, "error": str(err)}, status_code=400)
        return JSONResponse({
            "ok": True,
            "proposals": [
                {
                    "suggested_slug": p.suggested_slug,
                    "title": p.title,
                    "category": CATEGORY_LABELS.get(p.category, p.category),
                    "currency": p.currency,
                    "min_cost": p.min_cost,
                    "matched_keys": p.matched_keys,
                    "buyer_notes": p.buyer_notes,
                }
                for p in proposals
            ],
        })

    @app.post("/api/refresh")
    async def trigger_refresh() -> JSONResponse:
        if refresh_fn is None:
            return JSONResponse({"started": False, "status": "unavailable", "message": "未绑定刷新执行器"}, status_code=501)

        with refresh_lock:
            if refresh_state["running"]:
                return JSONResponse({"started": False, "status": "running", "message": "后台正在刷新中，请稍候查看结果"})
            refresh_state["running"] = True
            refresh_state["started_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            refresh_state["last_error"] = ""

        def _bg() -> None:
            try:
                res = refresh_fn()
                with refresh_lock:
                    refresh_state["last_result"] = res
            except Exception as exc:
                with refresh_lock:
                    refresh_state["last_error"] = str(exc)
            finally:
                with refresh_lock:
                    refresh_state["running"] = False
                    refresh_state["finished_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        threading.Thread(target=_bg, name="workbench-manual-refresh", daemon=True).start()
        return JSONResponse({"started": True, "status": "running", "message": "已启动后台拉取与同步"})

    @app.get("/api/refresh-status")
    async def get_refresh_status() -> JSONResponse:
        with refresh_lock:
            return JSONResponse(dict(refresh_state))

    return app
