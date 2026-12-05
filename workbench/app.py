# -*- coding: utf-8 -*-
"""本地内部运营工作台 FastAPI 应用：上游原始报价查看、前台独立商品库 CRUD、巡检告警与点击统计。"""
from __future__ import annotations

import math
import re
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates

from catalog.schema import Item
from catalog.store import ItemStore, StoreError
from catalog.sync import (
    CATEGORY_LABELS,
    DELIVERY_LABELS,
    evaluate_shop_listings,
    format_curated_price,
    is_valid_buy_url,
    normalize_upstream_keys,
    sync_supply_to_catalog,
)
from core.config_loader import (
    load_config_dict,
    load_cps_sources,
    mask_secret,
    save_cps_source,
    save_supply_source_credentials,
)
from supply.fulfillment import (
    API_AUTO_SOURCE_IDS,
    API_CHANNEL_GUIDES,
    AUTOMATION_FILTER_LABELS,
    ApiRealtimeDeliveryProvider,
    BUYOUT_PLR_SOURCE_IDS,
    CPS_CHANNEL_GUIDES,
    CPS_SOURCE_IDS,
    DeliveryRequest,
    RADAR_ONLY_SOURCE_IDS,
    classify_offer_automation,
    get_auto_provider,
)
from supply.http_client import SupplyHttpClient
from supply.origin import (
    FAKA_DOCK_ORIGIN_PLATFORMS,
    FAKA_DOCK_PLATFORM_HINTS,
    ORIGIN_PLATFORM_LABELS,
)
from supply.schema import SupplyOffer
from supply.store import SupplyStore, SupplyStoreError
from telemetry.store import TelemetryStore, TelemetryStoreProtocol

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9_-]+")
_PARAM_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")
_SAFE_REQ_HOST_RE = re.compile(r"^[A-Za-z0-9._:-]{1,253}$")
_SAFE_HOST_HEADER_RE = re.compile(r"^[A-Za-z0-9._:\[\]-]{1,260}$")
_ALLOWED_ROUTE_TYPES = ("markup", "cps", "direct")
_CPS_GUIDES_BY_ID = {g["source_id"]: g for g in CPS_CHANNEL_GUIDES}
_API_GUIDES_BY_ID = {g["source_id"]: g for g in API_CHANNEL_GUIDES}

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


def _resolve_settings_obj(settings_module: Any) -> Any:
    if settings_module is not None:
        return settings_module
    try:
        import settings as app_settings  # type: ignore[import-not-found]
        return app_settings
    except Exception:
        return object()


def _preview_cps_url(raw_url: str, params: Mapping[str, str]) -> str:
    """在样本 URL 上拼接预览推广参数（零副作用）。"""
    u = (raw_url or "").strip()
    clean = {str(k).strip(): str(v).strip() for k, v in params.items() if str(k).strip() and str(v).strip()}
    if not u or not clean:
        return u
    parts = urlsplit(u)
    merged = dict(parse_qsl(parts.query, keep_blank_values=True))
    merged.update(clean)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(merged), parts.fragment))


def _build_automation_mongo_filter(automation: str) -> Optional[dict[str, Any]]:
    """根据 SSOT origin_platform 与渠道常量构建与 classify_offer_automation 完全一致的 MongoDB 查询条件。"""
    faka_cond: dict[str, Any] = {"origin_platform": {"$in": sorted(FAKA_DOCK_ORIGIN_PLATFORMS)}}
    cps_raw: dict[str, Any] = {
        "$or": [
            {"source_id": {"$in": sorted(CPS_SOURCE_IDS)}},
            {"monetization_mode": "cps_affiliate"},
            {"delivery_mode": "cps_redirect"},
        ]
    }
    buyout_raw: dict[str, Any] = {
        "$or": [
            {"source_id": {"$in": sorted(BUYOUT_PLR_SOURCE_IDS)}},
            {"monetization_mode": "buyout_plr"},
        ]
    }
    auto_all_cond: dict[str, Any] = {
        "$or": [
            faka_cond,
            {"source_id": {"$in": sorted(API_AUTO_SOURCE_IDS | CPS_SOURCE_IDS | BUYOUT_PLR_SOURCE_IDS)}},
            {"monetization_mode": {"$in": ["cps_affiliate", "buyout_plr"]}},
            {"delivery_mode": "cps_redirect"},
        ]
    }
    radar_raw: dict[str, Any] = {
        "$or": [
            {"origin_platform": "unknown"},
            {"source_id": {"$in": sorted(RADAR_ONLY_SOURCE_IDS)}},
        ]
    }

    if automation == "faka_dock":
        return faka_cond
    if automation == "api_auto":
        return {"$and": [{"$nor": [faka_cond]}, {"source_id": {"$in": sorted(API_AUTO_SOURCE_IDS)}}]}
    if automation == "cps_redirect":
        return {"$and": [{"$nor": [faka_cond]}, {"source_id": {"$nin": sorted(API_AUTO_SOURCE_IDS)}}, cps_raw]}
    if automation == "buyout_plr":
        return {
            "$and": [
                {"$nor": [faka_cond]},
                {"source_id": {"$nin": sorted(API_AUTO_SOURCE_IDS | CPS_SOURCE_IDS)}},
                {"monetization_mode": {"$ne": "cps_affiliate"}},
                {"delivery_mode": {"$ne": "cps_redirect"}},
                buyout_raw,
            ]
        }
    if automation == "auto_all":
        return auto_all_cond
    if automation == "radar_ref":
        return {"$and": [{"$nor": [auto_all_cond]}, radar_raw]}
    if automation == "manual_only":
        return {"$nor": [auto_all_cond, radar_raw]}
    return None


def _query_offers_filtered(
    supply_store: Any,
    *,
    q: str,
    source_id: str,
    category: str,
    origin_platform: str,
    in_stock_only: bool,
    automation: str,
    sort: str,
    page: int,
    page_size: int = 30,
    group_l1: str = "",
    group_l2: str = "",
    canon_category: str = "",
) -> dict[str, Any]:
    """支持按自动化/可货源对接类型、真实底层平台与标准分组键精确筛选（MongoDB 直查 + 内存替身回退）。"""
    auto_filter = _build_automation_mongo_filter(automation)
    if auto_filter is None:
        extra_kw: dict[str, Any] = {}
        if group_l1:
            extra_kw["group_l1"] = group_l1
        if group_l2:
            extra_kw["group_l2"] = group_l2
        if canon_category:
            extra_kw["canon_category"] = canon_category
        return supply_store.query_offers(
            q=q or None,
            source_id=source_id or None,
            category=category or None,
            origin_platform=origin_platform or None,
            in_stock_only=in_stock_only,
            sort=sort,
            page=page,
            page_size=page_size,
            **extra_kw,
        )

    coll = getattr(supply_store, "_offers", None)
    if coll is None:
        raw_res = supply_store.query_offers(
            q=q or None,
            source_id=source_id or None,
            category=category or None,
            origin_platform=origin_platform or None,
            in_stock_only=in_stock_only,
            sort=sort,
            page=1,
            page_size=60,
        )
        matched = []
        for off in raw_res.get("items") or []:
            if origin_platform and off.origin_platform != origin_platform:
                continue
            code, _ = classify_offer_automation(
                source_id=off.source_id,
                url=off.url,
                delivery_mode=off.delivery_mode,
                monetization_mode=off.monetization_mode,
                origin_platform=off.origin_platform,
                specs=off.specs,
            )
            if (automation == "auto_all" and code in ("faka_dock", "api_auto", "cps_redirect", "buyout_plr")) or code == automation:
                matched.append(off)
        total = len(matched)
        total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
        safe_page = min(max(1, page), total_pages)
        start = (safe_page - 1) * page_size
        return {"items": matched[start : start + page_size], "total": total, "page": safe_page, "page_size": page_size, "total_pages": total_pages}

    clauses: list[dict[str, Any]] = [{"active": True}, auto_filter]
    if source_id:
        clauses.append({"source_id": source_id})
    if category:
        clauses.append({"category": category})
    if origin_platform:
        clauses.append({"origin_platform": origin_platform})
    if group_l1:
        clauses.append({"group_l1": group_l1})
    if group_l2:
        clauses.append({"group_l2": group_l2})
    if canon_category:
        clauses.append({"canon_category": canon_category})
    if in_stock_only:
        clauses.append({"in_stock": True})
    if q:
        for tok in q[:100].split()[:5]:
            rx = {"$regex": re.escape(tok), "$options": "i"}
            clauses.append({"$or": [{"title": rx}, {"summary": rx}, {"raw_category": rx}, {"external_id": rx}, {"shop_name": rx}, {"origin_domain": rx}]})

    mongo_q: dict[str, Any] = {"$and": clauses} if len(clauses) > 1 else clauses[0]
    total = int(coll.count_documents(mongo_q))
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    safe_page = min(max(1, page), total_pages) if total > 0 else 1
    skip = (safe_page - 1) * page_size

    if total == 0:
        docs: list[dict[str, Any]] = []
    elif sort in ("price_asc", "price_desc"):
        pdir = 1 if sort == "price_asc" else -1
        pipeline = [
            {"$match": mongo_q},
            {
                "$addFields": {
                    "_pmiss": {"$cond": [{"$in": [{"$type": "$price"}, ["double", "int", "long", "decimal"]]}, 0, 1]},
                    "_cur_rank": {
                        "$switch": {
                            "branches": [
                                {"case": {"$in": ["$currency", ["CNY", "RMB", ""]]}, "then": 0},
                                {"case": {"$eq": ["$currency", "USD"]}, "then": 1},
                                {"case": {"$eq": ["$currency", "EUR"]}, "then": 2},
                                {"case": {"$eq": ["$currency", "GBP"]}, "then": 3},
                            ],
                            "default": 4,
                        }
                    },
                }
            },
            {"$sort": {"_pmiss": 1, "_cur_rank": 1, "currency": 1, "price": pdir, "source_id": 1, "external_id": 1}},
            {"$skip": skip},
            {"$limit": page_size},
            {"$project": {"_id": 0, "_pmiss": 0, "_cur_rank": 0}},
        ]
        docs = list(coll.aggregate(pipeline))
    else:
        docs = list(
            coll.find(mongo_q, {"_id": 0})
            .sort([("fetched_at", -1), ("source_id", 1), ("external_id", 1)])
            .skip(skip)
            .limit(page_size)
        )
    return {
        "items": [SupplyOffer.model_validate(d) for d in docs],
        "total": total,
        "page": safe_page,
        "page_size": page_size,
        "total_pages": total_pages,
    }


def _compute_faka_dock_stats(supply_store: Any) -> list[dict[str, Any]]:
    """基于索引化 origin_platform 统计可直接一键对接/共享店铺的发卡底座现货数。"""
    ordered_plats = [p for p in ORIGIN_PLATFORM_LABELS if p in FAKA_DOCK_ORIGIN_PLATFORMS]
    counts: dict[str, int] = {}
    coll = getattr(supply_store, "_offers", None)
    if coll is not None:
        agg = coll.aggregate([
            {"$match": {"active": True, "origin_platform": {"$in": ordered_plats}}},
            {"$group": {"_id": "$origin_platform", "count": {"$sum": 1}}},
        ])
        for row in agg:
            counts[str(row.get("_id") or "")] = int(row.get("count") or 0)
        return [
            {
                "platform": ORIGIN_PLATFORM_LABELS[p],
                "hint": FAKA_DOCK_PLATFORM_HINTS.get(p, p),
                "count": counts.get(p, 0),
                "filter_url": f"/?origin_platform={p}",
            }
            for p in ordered_plats
        ]

    try:
        items = (supply_store.query_offers(page=1, page_size=60) or {}).get("items") or []
        for off in items:
            if off.origin_platform in FAKA_DOCK_ORIGIN_PLATFORMS:
                counts[off.origin_platform] = counts.get(off.origin_platform, 0) + 1
    except Exception:
        pass
    return [
        {
            "platform": ORIGIN_PLATFORM_LABELS[p],
            "hint": FAKA_DOCK_PLATFORM_HINTS.get(p, p),
            "count": counts.get(p, 0),
            "filter_url": f"/?origin_platform={p}",
        }
        for p in ordered_plats
        if counts.get(p, 0) > 0
    ]


def _safe_settings_snapshot(settings_module: Any, request: Optional[Request] = None) -> dict[str, Any]:
    raw_listings = getattr(settings_module, "SHOP_LISTINGS", [])
    listings = [x for x in raw_listings if isinstance(x, Mapping)] if isinstance(raw_listings, (list, tuple)) else []

    cps_merged = load_cps_sources(settings_module)
    enabled_sources = [str(s) for s in getattr(settings_module, "ENABLED_SOURCES", []) if str(s).strip()]
    publish_mode = str(getattr(settings_module, "PUBLISH_MODE", "preview_all") or "preview_all").strip()
    raw_host = str(getattr(settings_module, "HOST", "127.0.0.1") or "127.0.0.1").strip()
    raw_port = int(getattr(settings_module, "PORT", 8888) or 8888)
    if raw_host in ("0.0.0.0", "::", ""):
        public_host = "127.0.0.1"
        if request is not None:
            raw_host_header = (request.headers.get("host") or "").strip()
            req_host = (request.url.hostname or "").strip()
            if (
                (not raw_host_header or _SAFE_HOST_HEADER_RE.match(raw_host_header))
                and req_host
                and req_host.lower() not in ("testserver", "0.0.0.0", "::")
                and _SAFE_REQ_HOST_RE.match(req_host)
            ):
                public_host = f"[{req_host}]" if ":" in req_host and not req_host.startswith("[") else req_host
    else:
        public_host = raw_host
    return {
        "site_title": str(getattr(settings_module, "SITE_TITLE", "Virtual Shop") or "Virtual Shop"),
        "publish_mode": publish_mode,
        "storefront_base_url": f"http://{public_host}:{raw_port}",
        "shop_listings": listings,
        "cps_sources": cps_merged,
        "enabled_sources": enabled_sources,
    }


def _build_offer_prefill(offer: SupplyOffer) -> dict[str, Any]:
    """按原始上游记录生成预填上架表单数据（保持原标题与事实，不捏造售价）。"""
    raw_slug = f"{offer.source_id}-{offer.external_id}".lower()
    slug = _SLUG_CLEAN_RE.sub("-", raw_slug).strip("-")[:48] or f"{offer.source_id}-item"
    cat_label = CATEGORY_LABELS.get(offer.category, "其他虚拟品")
    deliv_label = DELIVERY_LABELS.get((offer.delivery_mode or "").strip().lower(), "")
    route_type = "cps" if (offer.delivery_mode or "").strip().lower() == "cps_redirect" else "markup"
    currency = (offer.currency or "CNY").strip().upper() or "CNY"
    price_desc = f"{currency} {offer.price:g}" if offer.price is not None else (offer.price_text or "未知")
    cost_note = f"上游原始报价: {price_desc} | 来源: {offer.source_id}:{offer.external_id}"
    return {
        "slug": slug,
        "title": offer.title,
        "category": cat_label,
        "route_type": route_type,
        "sell_price": "",
        "currency": currency,
        "original_price": "",
        "url": offer.url if route_type == "cps" else "",
        "cover": offer.cover if offer.cover.lower().startswith(("http://", "https://", "/static/")) else "",
        "summary": (offer.summary or "")[:160],
        "tags": ", ".join(t for t in (deliv_label, cat_label) if t),
        "content": offer.detail_markdown.strip() or (f"### 商品说明\n\n{offer.summary or offer.title}"),
        "enabled": route_type == "cps" and bool(offer.url),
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
    classify_fn: Optional[Callable[[], dict[str, Any]]] = None,
    sync_catalog_fn: Optional[Callable[[], dict[str, Any]]] = None,
    http_client_factory: Optional[Callable[[], Any]] = None,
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

    active_sync_catalog = sync_catalog_fn if sync_catalog_fn is not None else (sync_supply_to_catalog if supply_store is None else None)
    active_http_factory = http_client_factory or (lambda: SupplyHttpClient(timeout=20.0))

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
    classify_lock = threading.Lock()
    classify_state: dict[str, Any] = {
        "running": False,
        "started_at": "",
        "finished_at": "",
        "last_result": None,
        "last_error": "",
    }

    def _start_bg_job(
        fn: Optional[Callable[[], dict[str, Any]]],
        lock: threading.Lock,
        state: dict[str, Any],
        *,
        thread_name: str,
        unavailable_msg: str,
        busy_msg: str,
        started_msg: str,
    ) -> JSONResponse:
        if fn is None:
            return JSONResponse({"started": False, "status": "unavailable", "message": unavailable_msg}, status_code=501)
        with lock:
            if state["running"]:
                return JSONResponse({"started": False, "status": "running", "message": busy_msg})
            state["running"] = True
            state["started_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            state["last_error"] = ""

        def _bg() -> None:
            try:
                res = fn()
                with lock:
                    state["last_result"] = res
            except Exception as exc:
                with lock:
                    state["last_error"] = str(exc)
            finally:
                with lock:
                    state["running"] = False
                    state["finished_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        threading.Thread(target=_bg, name=thread_name, daemon=True).start()
        return JSONResponse({"started": True, "status": "running", "message": started_msg})

    def _ctx_base(active_tab: str, request: Optional[Request] = None) -> dict[str, Any]:
        cfg = _safe_settings_snapshot(_resolve_settings_obj(settings_module), request=request)
        return {
            "active_tab": active_tab,
            "site_title": cfg["site_title"],
            "publish_mode": cfg["publish_mode"],
            "refresh_state": dict(refresh_state),
            "classify_state": dict(classify_state),
            "cfg": cfg,
        }

    @app.get("/", response_class=HTMLResponse)
    async def offers_page(
        request: Request,
        q: str = "",
        source_id: str = "",
        category: str = "",
        origin_platform: str = "",
        automation: str = "",
        group_l1: str = "",
        group_l2: str = "",
        canon_category: str = "",
        in_stock: str = "",
        sort: str = "newest",
        page: int = 1,
    ) -> HTMLResponse:
        ctx = _ctx_base("offers", request)
        only_stock = in_stock.strip().lower() in ("1", "true", "on", "yes")
        norm_origin = origin_platform.strip().lower()
        if norm_origin not in ORIGIN_PLATFORM_LABELS:
            norm_origin = ""
        norm_auto = automation.strip().lower()
        if norm_auto not in AUTOMATION_FILTER_LABELS:
            norm_auto = ""
        norm_g1 = group_l1.strip()
        norm_g2 = group_l2.strip()
        norm_cc = canon_category.strip().lower()
        error_msg = ""
        res = {"items": [], "total": 0, "page": 1, "page_size": 30, "total_pages": 1}
        source_options: list[str] = list(ctx["cfg"]["enabled_sources"])
        filter_opts: dict[str, list[str]] = {"categories": [], "delivery_forms": []}

        try:
            if hasattr(active_supply, "list_canonical_filter_options"):
                filter_opts = active_supply.list_canonical_filter_options()
            res = _query_offers_filtered(
                active_supply,
                q=q.strip(),
                source_id=source_id.strip(),
                category=category.strip(),
                origin_platform=norm_origin,
                in_stock_only=only_stock,
                automation=norm_auto,
                sort=sort.strip() or "newest",
                page=page,
                page_size=30,
                group_l1=norm_g1,
                group_l2=norm_g2,
                canon_category=norm_cc,
            )
            statuses = active_supply.list_source_statuses()
            for rec in statuses:
                if rec.source_id not in source_options:
                    source_options.append(rec.source_id)
        except (SupplyStoreError, Exception) as exc:
            error_msg = str(exc)

        rows = []
        for offer in res["items"]:
            auto_code, auto_label = classify_offer_automation(
                source_id=offer.source_id,
                url=offer.url,
                delivery_mode=offer.delivery_mode,
                monetization_mode=offer.monetization_mode,
                origin_platform=offer.origin_platform,
                specs=offer.specs,
            )
            rows.append({
                "offer": offer,
                "cat_label": CATEGORY_LABELS.get(offer.category, offer.category),
                "origin_label": ORIGIN_PLATFORM_LABELS.get(offer.origin_platform, offer.origin_platform or "-"),
                "auto_code": auto_code,
                "auto_label": auto_label,
                "prefill": _build_offer_prefill(offer),
            })
        ctx.update({
            "page_title": "上游原始报价",
            "q": q.strip(),
            "source_id": source_id.strip(),
            "category": category.strip(),
            "origin_platform": norm_origin,
            "origin_platform_labels": ORIGIN_PLATFORM_LABELS,
            "automation": norm_auto,
            "automation_labels": AUTOMATION_FILTER_LABELS,
            "group_l1": norm_g1,
            "group_l2": norm_g2,
            "canon_category": norm_cc,
            "canon_categories": filter_opts.get("categories") or [],
            "in_stock_only": only_stock,
            "sort": sort.strip() or "newest",
            "rows": rows,
            "result": res,
            "source_options": source_options,
            "error_msg": error_msg,
        })
        return templates.TemplateResponse(request=request, name="offers.html", context=ctx)

    @app.get("/groups", response_class=HTMLResponse)
    async def groups_page(
        request: Request,
        q: str = "",
        category: str = "",
        delivery_form: str = "",
        level: str = "l2",
        in_stock: str = "",
        sort: str = "count_desc",
        page: int = 1,
    ) -> HTMLResponse:
        ctx = _ctx_base("groups", request)
        norm_cat = category.strip().lower()
        norm_form = delivery_form.strip().lower()
        norm_level = "l1" if level.strip().lower() == "l1" else "l2"
        only_stock = in_stock.strip().lower() in ("1", "true", "on", "yes")
        norm_sort = sort.strip().lower()
        if norm_sort not in ("count_desc", "sources_desc", "min_cny_asc", "min_usd_asc"):
            norm_sort = "count_desc"

        error_msg = ""
        canon_stats: dict[str, Any] = {
            "total_active": 0,
            "active_tagged": 0,
            "pending_count": 0,
            "coverage_pct": 0.0,
            "groups_l1_count": 0,
            "groups_l2_count": 0,
            "by_category": [],
        }
        filter_opts: dict[str, list[str]] = {"categories": [], "delivery_forms": []}
        res: dict[str, Any] = {"items": [], "total": 0, "page": 1, "page_size": 24, "total_pages": 1, "level": norm_level}
        try:
            if hasattr(active_supply, "get_canonical_stats"):
                canon_stats = active_supply.get_canonical_stats()
            if hasattr(active_supply, "list_canonical_filter_options"):
                filter_opts = active_supply.list_canonical_filter_options()
            if hasattr(active_supply, "query_offer_groups"):
                res = active_supply.query_offer_groups(
                    q=q.strip() or None,
                    category=norm_cat or None,
                    delivery_form=norm_form or None,
                    level=norm_level,
                    in_stock_only=only_stock,
                    sort=norm_sort,
                    page=page,
                    page_size=24,
                )
        except Exception as exc:
            error_msg = str(exc)

        groups = []
        for g in res.get("items") or []:
            top_enriched = []
            for raw_o in g.get("top_offers") or []:
                prefill_obj = SupplyOffer.model_validate({
                    "source_id": raw_o.get("source_id") or "unknown",
                    "external_id": raw_o.get("external_id") or "unknown",
                    "title": raw_o.get("title") or g.get("group_label") or "商品",
                    "fetched_at": "2026-12-04T00:00:00+00:00",
                    "price": raw_o.get("price"),
                    "currency": raw_o.get("currency") or "CNY",
                    "summary": raw_o.get("summary") or "",
                    "cover": raw_o.get("cover") or "",
                    "url": raw_o.get("url") or "",
                    "delivery_mode": raw_o.get("delivery_mode") or "",
                    "category": raw_o.get("category") or "digital_goods",
                    "detail_markdown": raw_o.get("detail_markdown") or "",
                    "origin_platform": raw_o.get("origin_platform") or "",
                    "origin_domain": raw_o.get("origin_domain") or "",
                })
                raw_tags = list(raw_o.get("canon_tags") or [])
                warn_tags = [str(t) for t in raw_tags if str(t).startswith("⚠️")]
                top_enriched.append({
                    **raw_o,
                    "origin_label": ORIGIN_PLATFORM_LABELS.get(raw_o.get("origin_platform") or "", raw_o.get("origin_platform") or "-"),
                    "warn_tags": warn_tags,
                    "prefill": _build_offer_prefill(prefill_obj),
                })
            filter_param = "group_l1" if norm_level == "l1" else "group_l2"
            groups.append({
                **g,
                "top_offers": top_enriched,
                "offers_url": f"/?{filter_param}={g['group_key']}",
            })

        ctx.update({
            "page_title": "同品分组比价",
            "q": q.strip(),
            "category": norm_cat,
            "delivery_form": norm_form,
            "level": norm_level,
            "in_stock_only": only_stock,
            "sort": norm_sort,
            "canon_categories": filter_opts.get("categories") or [],
            "canon_delivery_forms": filter_opts.get("delivery_forms") or [],
            "canon_stats": canon_stats,
            "groups": groups,
            "result": res,
            "classify_enabled": classify_fn is not None,
            "error_msg": error_msg,
        })
        return templates.TemplateResponse(request=request, name="groups.html", context=ctx)

    @app.get("/storefront", response_class=HTMLResponse)
    async def storefront_page(request: Request, show: str = "managed") -> HTMLResponse:
        ctx = _ctx_base("storefront", request)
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
        ctx = _ctx_base("listings", request)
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
        ctx = _ctx_base("alerts", request)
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
    async def stats_page(request: Request, days: int = 7, status_filter: str = "all") -> HTMLResponse:
        ctx = _ctx_base("stats", request)
        enabled_set = set(ctx["cfg"]["enabled_sources"])
        all_source_statuses = []
        recent_runs = []
        recent_classify_runs = []
        canon_stats: dict[str, Any] = {}
        supply_stats: dict[str, Any] = {}
        error_msg = ""
        try:
            all_statuses = active_supply.list_source_statuses()
            all_source_statuses = (
                [s for s in all_statuses if s.source_id in enabled_set]
                if enabled_set
                else all_statuses
            )
            supply_stats = active_supply.get_offer_stats()
            if hasattr(active_supply, "list_recent_runs"):
                recent_runs = active_supply.list_recent_runs(limit=12)
            if hasattr(active_supply, "get_canonical_stats"):
                canon_stats = active_supply.get_canonical_stats()
            if hasattr(active_supply, "list_recent_classify_runs"):
                recent_classify_runs = active_supply.list_recent_classify_runs(limit=10)
        except Exception as exc:
            error_msg = str(exc)

        def _is_failed(rec: Any) -> bool:
            return bool(rec.anomalies) or rec.fetched_count == 0 or rec.status.value in (
                "error",
                "unreachable",
                "challenge_blocked",
                "auth_required",
                "no_public_catalog",
            )

        norm_filter = status_filter.strip().lower()
        if norm_filter not in ("all", "failed", "ok"):
            norm_filter = "all"
        failed_count = sum(1 for s in all_source_statuses if _is_failed(s))
        ok_count = len(all_source_statuses) - failed_count
        if norm_filter == "failed":
            source_statuses = [s for s in all_source_statuses if _is_failed(s)]
        elif norm_filter == "ok":
            source_statuses = [s for s in all_source_statuses if not _is_failed(s)]
        else:
            source_statuses = sorted(all_source_statuses, key=lambda s: (0 if _is_failed(s) else 1, s.section, s.source_id))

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
            "page_title": "源头健康与复盘监控",
            "days": days,
            "status_filter": norm_filter,
            "total_sources": len(all_source_statuses),
            "failed_count": failed_count,
            "ok_count": ok_count,
            "source_statuses": source_statuses,
            "recent_runs": recent_runs,
            "recent_classify_runs": recent_classify_runs,
            "canon_stats": canon_stats,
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

        cfg = _safe_settings_snapshot(_resolve_settings_obj(settings_module), request=request)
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

    @app.get("/api/group-offers")
    async def get_group_offers(
        group_field: str = "group_l2",
        group_key: str = "",
        in_stock: str = "",
        limit: int = 100,
    ) -> JSONResponse:
        field = group_field.strip()
        key = group_key.strip()
        if field not in ("group_l1", "group_l2") or not key:
            return JSONResponse({"ok": False, "error": "缺少有效的分组键或分组维度"}, status_code=400)
        only_stock = in_stock.strip().lower() in ("1", "true", "on", "yes")
        safe_limit = min(max(1, int(limit)), 200)
        try:
            if hasattr(active_supply, "query_group_offers"):
                res = active_supply.query_group_offers(
                    group_field=field,
                    group_key=key,
                    in_stock_only=only_stock,
                    limit=safe_limit,
                )
            else:
                q_kw = {field: key, "in_stock_only": only_stock, "sort": "price_asc", "page": 1, "page_size": safe_limit}
                res = active_supply.query_offers(**q_kw)
                raw_items = list(res.get("items") or [])
                raw_items.sort(
                    key=lambda o: (
                        0 if o.in_stock is True else (2 if o.in_stock is False else 1),
                        0 if o.price is not None else 1,
                        0 if o.currency == "CNY" else (1 if o.currency == "USD" else 2),
                        o.price if o.price is not None else 0.0,
                        o.source_id,
                    )
                )
                res["items"] = raw_items
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

        serialized: list[dict[str, Any]] = []
        for off in res.get("items") or []:
            auto_code, auto_label = classify_offer_automation(
                source_id=off.source_id,
                url=off.url,
                delivery_mode=off.delivery_mode,
                monetization_mode=off.monetization_mode,
                origin_platform=off.origin_platform,
                specs=off.specs,
            )
            serialized.append({
                "source_id": off.source_id,
                "external_id": off.external_id,
                "title": off.title,
                "shop_name": off.shop_name,
                "origin_platform": off.origin_platform,
                "origin_label": ORIGIN_PLATFORM_LABELS.get(off.origin_platform, off.origin_platform or "-"),
                "origin_domain": off.origin_domain,
                "auto_code": auto_code,
                "auto_label": auto_label,
                "price": off.price,
                "currency": off.currency,
                "in_stock": off.in_stock,
                "stock_count": off.stock_count,
                "warranty": off.warranty,
                "canon_tags": list(off.canon_tags or []),
                "warn_tags": [str(t) for t in (off.canon_tags or []) if str(t).startswith("⚠️")],
                "delivery_mode": off.delivery_mode,
                "url": off.url,
                "summary": off.summary,
                "prefill": _build_offer_prefill(off),
            })
        return JSONResponse({
            "ok": True,
            "group_field": field,
            "group_key": key,
            "total": int(res.get("total") or len(serialized)),
            "items": serialized,
        })

    @app.get("/automation", response_class=HTMLResponse)
    async def automation_page(request: Request) -> HTMLResponse:
        ctx = _ctx_base("automation", request)
        cps_map = ctx["cfg"]["cps_sources"]
        cfg_dict = load_config_dict()
        supply_sources_cfg = ((cfg_dict.get("supply") or {}).get("sources") or {}) if isinstance(cfg_dict.get("supply"), dict) else {}

        offer_counts: dict[str, int] = {}
        error_msg = ""
        try:
            stats = active_supply.get_offer_stats()
            for row in stats.get("by_source") or []:
                sid = str(row.get("source_id") or "").strip()
                if sid:
                    offer_counts[sid] = int(row.get("count") or 0)
        except Exception as exc:
            error_msg = str(exc)

        def _sample_url_for(sid: str) -> str:
            try:
                qres = active_supply.query_offers(source_id=sid, page=1, page_size=1)
                items = qres.get("items") or []
                return str(items[0].url or "") if items else ""
            except Exception:
                return ""

        cps_rows: list[dict[str, Any]] = []
        cps_configured_count = 0
        for g in CPS_CHANNEL_GUIDES:
            sid = g["source_id"]
            params = dict(cps_map.get(sid) or {})
            configured = bool(params)
            if configured:
                cps_configured_count += 1
            if params:
                pk, pv = next(iter(params.items()))
            else:
                pk, pv = g["default_param"], ""
            sample_u = _sample_url_for(sid)
            cps_rows.append({
                **g,
                "active_offers": offer_counts.get(sid, 0),
                "configured": configured,
                "param_key": pk,
                "param_value": pv,
                "sample_url": sample_u,
                "preview_url": _preview_cps_url(sample_u, params) if configured and sample_u else "",
            })

        api_rows: list[dict[str, Any]] = []
        api_configured_count = 0
        for g in API_CHANNEL_GUIDES:
            sid = g["source_id"]
            raw_entry = supply_sources_cfg.get(sid) if isinstance(supply_sources_cfg.get(sid), Mapping) else {}
            masked: dict[str, str] = {}
            for fn in g["auth_fields"]:
                ms = mask_secret(raw_entry.get(fn))
                if ms:
                    masked[fn] = ms
            configured = all(fn in masked for fn in g["auth_fields"])
            if configured:
                api_configured_count += 1
            api_rows.append({
                **g,
                "active_offers": offer_counts.get(sid, 0),
                "configured": configured,
                "masked_fields": masked,
            })

        storefront_enabled_count = 0
        if active_items is not None:
            try:
                b = active_items.count_source_buckets()
                storefront_enabled_count = int(b.get("manual_enabled", 0)) + int(b.get("self_enabled", 0)) + int(b.get("raw_enabled", 0))
            except Exception:
                storefront_enabled_count = 0

        faka_dock_stats = _compute_faka_dock_stats(active_supply)
        faka_dock_total = sum(int(x.get("count") or 0) for x in faka_dock_stats)

        ctx.update({
            "page_title": "自动化对接控制中心",
            "cps_rows": cps_rows,
            "api_rows": api_rows,
            "cps_configured_count": cps_configured_count,
            "api_configured_count": api_configured_count,
            "storefront_enabled_count": storefront_enabled_count,
            "faka_dock_stats": faka_dock_stats,
            "faka_dock_total": faka_dock_total,
            "total_enabled_sources": len(ctx["cfg"]["enabled_sources"]),
            "error_msg": error_msg,
        })
        return templates.TemplateResponse(request=request, name="automation.html", context=ctx)

    @app.post("/api/automation/save-cps")
    async def save_automation_cps(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "请求体必须是合法 JSON"}, status_code=400)
        if not isinstance(payload, Mapping):
            return JSONResponse({"ok": False, "error": "请求参数格式错误"}, status_code=400)

        sid = str(payload.get("source_id") or "").strip()
        if sid not in _CPS_GUIDES_BY_ID:
            return JSONResponse({"ok": False, "error": f"未知或未启用的 CPS 渠道: {sid}"}, status_code=400)

        clear = bool(payload.get("clear", False))
        pk = str(payload.get("param_key") or _CPS_GUIDES_BY_ID[sid]["default_param"]).strip()
        pv = str(payload.get("param_value") or "").strip()
        if not clear and pv and not _PARAM_KEY_RE.match(pk):
            return JSONResponse({"ok": False, "error": "参数键名仅支持字母、数字及 _.-"}, status_code=400)

        params = {} if (clear or not pv) else {pk: pv}
        save_cps_source(sid, params)

        sync_summary: Optional[dict[str, Any]] = None
        if active_sync_catalog is not None:
            try:
                sync_summary = active_sync_catalog()
            except Exception as exc:
                return JSONResponse({"ok": False, "error": f"参数已保存，但同步前台库失败: {exc}"}, status_code=500)

        sample_preview_url = ""
        if params:
            try:
                qres = active_supply.query_offers(source_id=sid, page=1, page_size=1)
                items = qres.get("items") or []
                if items and items[0].url:
                    sample_preview_url = _preview_cps_url(items[0].url, params)
            except Exception:
                sample_preview_url = ""

        msg = (
            f"已清空 {sid} 推广码并刷新下架"
            if not params
            else f"已保存 {sid} ({pk}=***)" + (f" · 前台活跃商品={sync_summary.get('canonical_items', 0)} 件" if sync_summary else "")
        )
        return JSONResponse({
            "ok": True,
            "source_id": sid,
            "configured": bool(params),
            "params": params,
            "sync_summary": sync_summary,
            "sample_preview_url": sample_preview_url,
            "message": msg,
        })

    @app.post("/api/automation/save-api-key")
    async def save_automation_api_key(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "请求体必须是合法 JSON"}, status_code=400)
        if not isinstance(payload, Mapping):
            return JSONResponse({"ok": False, "error": "请求参数格式错误"}, status_code=400)

        sid = str(payload.get("source_id") or "").strip()
        if sid not in _API_GUIDES_BY_ID:
            return JSONResponse({"ok": False, "error": f"未知或未启用的 API 渠道: {sid}"}, status_code=400)

        guide = _API_GUIDES_BY_ID[sid]
        allowed_fields = tuple(guide["auth_fields"])
        raw_fields = payload.get("fields")
        if not isinstance(raw_fields, Mapping):
            return JSONResponse({"ok": False, "error": "缺少 fields 参数"}, status_code=400)

        clear = bool(payload.get("clear", False))
        filtered = {fn: str(raw_fields.get(fn) or "").strip() for fn in allowed_fields}
        if not clear and not any(filtered.values()):
            return JSONResponse({"ok": False, "error": "请至少填写一个非空凭证字段"}, status_code=400)

        save_supply_source_credentials(sid, filtered, clear=clear)
        cfg_dict = load_config_dict()
        sources_cfg = ((cfg_dict.get("supply") or {}).get("sources") or {}) if isinstance(cfg_dict.get("supply"), dict) else {}
        saved_entry = sources_cfg.get(sid) if isinstance(sources_cfg.get(sid), Mapping) else {}
        masked = {fn: mask_secret(saved_entry.get(fn)) for fn in allowed_fields if mask_secret(saved_entry.get(fn))}
        configured = all(fn in masked for fn in allowed_fields)
        return JSONResponse({
            "ok": True,
            "source_id": sid,
            "configured": configured,
            "masked_fields": masked,
            "message": f"已清除 {sid} 本地密钥" if clear else f"已安全保存 {sid} 密钥到 config.local.json",
        })

    @app.post("/api/automation/probe-api")
    async def probe_automation_api(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "请求体必须是合法 JSON"}, status_code=400)
        if not isinstance(payload, Mapping):
            return JSONResponse({"ok": False, "error": "请求参数格式错误"}, status_code=400)

        sid = str(payload.get("source_id") or "").strip()
        guide = _API_GUIDES_BY_ID.get(sid)
        provider = get_auto_provider(sid) if guide else None
        if not guide or provider is None:
            return JSONResponse({"ok": False, "error": f"不支持的 API 渠道: {sid}"}, status_code=400)

        query = str(payload.get("query") or guide["default_query"]).strip()
        cfg_dict = load_config_dict()
        sources_cfg = ((cfg_dict.get("supply") or {}).get("sources") or {}) if isinstance(cfg_dict.get("supply"), dict) else {}
        src_cfg = dict(sources_cfg.get(sid) or {}) if isinstance(sources_cfg.get(sid), Mapping) else {}

        client = active_http_factory()
        try:
            quote = provider.probe_quote(client, query=query)
            bal = provider.check_balance(client, src_cfg)
        finally:
            if hasattr(client, "close"):
                client.close()

        return JSONResponse({
            "ok": quote.ok,
            "source_id": sid,
            "quote_ok": quote.ok,
            "quote_summary": quote.summary,
            "quote_items": quote.items[:3],
            "configured": bal.configured,
            "auth_ok": bal.ok,
            "balance_text": bal.balance_text,
            "requirement": bal.requirement,
            "error": quote.error or bal.error,
        })

    @app.post("/api/automation/dry-run")
    async def dry_run_automation_api(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "请求体必须是合法 JSON"}, status_code=400)
        if not isinstance(payload, Mapping):
            return JSONResponse({"ok": False, "error": "请求参数格式错误"}, status_code=400)

        sid = str(payload.get("source_id") or "").strip()
        guide = _API_GUIDES_BY_ID.get(sid)
        provider = get_auto_provider(sid) if guide else None
        if not guide or provider is None:
            return JSONResponse({"ok": False, "error": f"不支持的 API 渠道: {sid}"}, status_code=400)

        target = str(payload.get("target") or guide["default_target"]).strip()
        cfg_dict = load_config_dict()
        sources_cfg = ((cfg_dict.get("supply") or {}).get("sources") or {}) if isinstance(cfg_dict.get("supply"), dict) else {}
        src_cfg = dict(sources_cfg.get(sid) or {}) if isinstance(sources_cfg.get(sid), Mapping) else {}

        client = active_http_factory()
        try:
            delivery = ApiRealtimeDeliveryProvider(
                provider=provider,
                target=target,
                config=src_cfg,
                client=client,
            )
            # 强制 dry_run=True 防任何页面调用真实扣费
            res = delivery.deliver(DeliveryRequest(slug=sid, order_id="dry-run-preview", quantity=1), dry_run=True)
        finally:
            if hasattr(client, "close"):
                client.close()

        return JSONResponse({
            "ok": res.ok,
            "dry_run": True,
            "mode": res.mode,
            "source_used": res.source_used,
            "delivered_items": res.delivered_items,
            "error": res.error,
        })

    @app.post("/api/refresh")
    async def trigger_refresh() -> JSONResponse:
        return _start_bg_job(
            refresh_fn,
            refresh_lock,
            refresh_state,
            thread_name="workbench-manual-refresh",
            unavailable_msg="未绑定刷新执行器",
            busy_msg="后台正在刷新中，请稍候查看结果",
            started_msg="已启动后台拉取与同步",
        )

    @app.get("/api/refresh-status")
    async def get_refresh_status() -> JSONResponse:
        with refresh_lock:
            return JSONResponse(dict(refresh_state))

    @app.post("/api/classify")
    async def trigger_classify() -> JSONResponse:
        return _start_bg_job(
            classify_fn,
            classify_lock,
            classify_state,
            thread_name="workbench-manual-classify",
            unavailable_msg="未绑定清洗打标执行器",
            busy_msg="后台正在清洗打标中，请稍候查看结果",
            started_msg="已启动存量商品清洗打标与分组",
        )

    @app.get("/api/classify-status")
    async def get_classify_status() -> JSONResponse:
        with classify_lock:
            return JSONResponse(dict(classify_state))

    return app
