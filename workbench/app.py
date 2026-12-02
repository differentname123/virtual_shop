# -*- coding: utf-8 -*-
"""本地内部运营工作台 FastAPI 应用：上游比价选品、SHOP_LISTINGS 巡检、价格库存告警与点击统计。"""
from __future__ import annotations

import json
import re
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates

from catalog.sync import CATEGORY_LABELS, evaluate_shop_listings, normalize_upstream_keys
from supply.schema import SupplyOffer
from supply.store import SupplyStore, SupplyStoreError
from telemetry.store import TelemetryStore, TelemetryStoreProtocol

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9_-]+")

_EVENT_LABELS: dict[str, str] = {
    "price_up": "上游涨价",
    "price_down": "上游降价",
    "stock_out": "上游缺货",
    "stock_back": "恢复有货",
    "deactivated": "上游下架",
}

_ALERT_LABELS: dict[str, str] = {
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
    return {
        "site_title": str(getattr(settings_obj, "SITE_TITLE", "Virtual Shop") or "Virtual Shop"),
        "publish_mode": publish_mode,
        "shop_listings": listings,
        "cps_sources": cps_merged,
        "enabled_sources": enabled_sources,
    }


def create_workbench_app(
    *,
    supply_store: Optional[Any] = None,
    telemetry_store: Optional[TelemetryStoreProtocol] = None,
    refresh_fn: Optional[Callable[[], dict[str, Any]]] = None,
    settings_module: Any = None,
) -> FastAPI:
    """创建本地内部选品与监控工作台（严禁对外网开放）。"""
    owned_supply: Optional[SupplyStore] = None
    owned_telemetry: Optional[TelemetryStore] = None
    active_supply = supply_store
    if active_supply is None:
        owned_supply = SupplyStore()
        active_supply = owned_supply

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

    @app.get("/", response_class=HTMLResponse)
    async def offers_page(
        request: Request,
        q: str = "",
        source_id: str = "",
        category: str = "",
        in_stock: str = "",
        sort: str = "price_asc",
        page: int = 1,
    ) -> HTMLResponse:
        ctx = _ctx_base("offers")
        only_stock = in_stock.strip().lower() in ("1", "true", "on", "yes")
        error_msg = ""
        res = {"items": [], "total": 0, "page": 1, "page_size": 30, "total_pages": 1}
        source_options: list[str] = list(ctx["cfg"]["enabled_sources"])
        try:
            res = active_supply.query_offers(
                q=q.strip() or None,
                source_id=source_id.strip() or None,
                category=category.strip() or None,
                in_stock_only=only_stock,
                sort=sort,
                page=page,
                page_size=30,
            )
            statuses = active_supply.list_source_statuses()
            for rec in statuses:
                if rec.source_id not in source_options:
                    source_options.append(rec.source_id)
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
            "page_title": "上游选品比价",
            "q": q.strip(),
            "source_id": source_id.strip(),
            "category": category.strip(),
            "in_stock_only": only_stock,
            "sort": sort,
            "rows": rows,
            "result": res,
            "source_options": source_options,
            "error_msg": error_msg,
        })
        return templates.TemplateResponse(request=request, name="offers.html", context=ctx)

    @app.get("/listings", response_class=HTMLResponse)
    async def listings_page(request: Request) -> HTMLResponse:
        ctx = _ctx_base("listings")
        listings = ctx["cfg"]["shop_listings"]
        keys: list[tuple[str, str]] = []
        for entry in listings:
            keys.extend(normalize_upstream_keys(entry.get("upstream")))

        error_msg = ""
        upstream_map: dict[tuple[str, str], SupplyOffer] = {}
        try:
            if keys:
                upstream_map = active_supply.get_offers_by_keys(keys)
        except Exception as exc:
            error_msg = str(exc)

        evaluated = evaluate_shop_listings(listings, upstream_map)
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
