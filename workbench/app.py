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
from fastapi.responses import HTMLResponse, JSONResponse, Response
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
from core.runtime_io import CrossProcessFileLock
from core.search_utils import build_mongo_token_clauses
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
from supply.dock_common import (
    GOODS_TYPE_LABELS as DOCK_GOODS_TYPE_LABELS,
    export_dock_csv_text,
    export_dock_shops_csv_text,
    get_dock_sync_lock_path,
)
from supply.faka_16688 import (
    FAKA_16688_DEFAULT_BASE_URL,
    FAKA_16688_GOODS_TYPE_LABELS,
    has_faka_16688_profile,
    interactive_login_faka_16688,
    normalize_faka_16688_token,
    parse_agent_keys as parse_16688_agent_keys,
    resolve_faka_16688_profile_dir,
    sync_faka_16688_square,
)
from supply.http_client import SupplyHttpClient
from supply.ldxp_square import (
    LDXP_DEFAULT_BASE_URL,
    LDXP_GOODS_TYPE_LABELS,
    clamp_skip_minutes,
    has_ldxp_profile,
    interactive_login_ldxp,
    normalize_ldxp_token,
    parse_agent_keys,
    resolve_ldxp_profile_dir,
    sync_ldxp_square,
)
from supply.origin import (
    FAKA_DOCK_ORIGIN_PLATFORMS,
    FAKA_DOCK_PLATFORM_HINTS,
    ORIGIN_PLATFORM_LABELS,
)
from supply.schema import SupplyOffer
from supply.store import OFFER_SEARCH_FIELDS, SupplyStore, SupplyStoreError
from fulfillment.store import FulfillmentStoreProtocol, MongoFulfillmentStore
from fulfillment.workbench_routes import mount_fulfillment_workbench_routes
from telemetry.store import TelemetryStore, TelemetryStoreProtocol

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9_-]+")
_PARAM_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")
_SAFE_REQ_HOST_RE = re.compile(r"^[A-Za-z0-9._:-]{1,253}$")
_SAFE_HOST_HEADER_RE = re.compile(r"^[A-Za-z0-9._:\[\]-]{1,260}$")
_ALLOWED_ROUTE_TYPES = ("markup", "cps", "direct")
_CPS_GUIDES_BY_ID = {g["source_id"]: g for g in CPS_CHANNEL_GUIDES}
_API_GUIDES_BY_ID = {g["source_id"]: g for g in API_CHANNEL_GUIDES}
# 单次 CSV 导出上限 50,000 行，避免全库导出一次拼串占满本机内存
_LDXP_CSV_EXPORT_MAX_ROWS = 50000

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
) -> dict[str, Any]:
    """支持按自动化/可货源对接类型、真实底层平台与标准分组键精确筛选（MongoDB 直查 + 内存替身回退）。"""
    auto_filter = _build_automation_mongo_filter(automation)
    if auto_filter is None:
        extra_kw: dict[str, Any] = {}
        if group_l1:
            extra_kw["group_l1"] = group_l1
        if group_l2:
            extra_kw["group_l2"] = group_l2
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
    if in_stock_only:
        clauses.append({"in_stock": True})
    if q:
        clauses.extend(build_mongo_token_clauses(q, OFFER_SEARCH_FIELDS))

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
    dock_sync_enabled = bool(getattr(settings_module, "AUTO_DOCK_SYNC_ENABLED", False))
    raw_dock_plats = getattr(settings_module, "AUTO_DOCK_SYNC_PLATFORMS", []) if dock_sync_enabled else []
    dock_sync_platforms = (
        [str(s).strip().lower() for s in raw_dock_plats if str(s).strip()]
        if isinstance(raw_dock_plats, (list, tuple, set))
        else []
    )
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
        "dock_sync_platforms": dock_sync_platforms,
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
    fulfill_mode = str(payload.get("fulfill_mode") or (existing.fulfill_mode if existing else "auto")).strip().lower()
    if fulfill_mode not in ("auto", "manual"):
        fulfill_mode = "auto"
    raw_req_inputs = payload.get("required_inputs")
    if isinstance(raw_req_inputs, (list, tuple)):
        required_inputs = [str(x).strip() for x in raw_req_inputs if str(x).strip()][:8]
    elif raw_req_inputs is not None:
        required_inputs = [x.strip() for x in re.split(r"[,，|]+", str(raw_req_inputs)) if x.strip()][:8]
    else:
        required_inputs = list(existing.required_inputs) if existing else []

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
        fulfill_mode=fulfill_mode,
        required_inputs=required_inputs,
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
    fulfillment_store: Optional[FulfillmentStoreProtocol] = None,
    session_keeper: Optional[Any] = None,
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
    owned_ff: Optional[MongoFulfillmentStore] = None
    owned_telemetry: Optional[TelemetryStore] = None
    active_supply = supply_store
    if active_supply is None:
        owned_supply = SupplyStore()
        active_supply = owned_supply

    active_items: Optional[Any] = item_store
    if active_items is None and supply_store is None:
        owned_items = ItemStore()
        active_items = owned_items

    active_ff: Optional[FulfillmentStoreProtocol] = fulfillment_store
    if active_ff is None and supply_store is None:
        owned_ff = MongoFulfillmentStore()
        active_ff = owned_ff

    active_telemetry: Optional[TelemetryStoreProtocol] = telemetry_store
    if active_telemetry is None and supply_store is None:
        owned_telemetry = TelemetryStore()
        active_telemetry = owned_telemetry

    active_sync_catalog = sync_catalog_fn if sync_catalog_fn is not None else (sync_supply_to_catalog if supply_store is None else None)
    active_http_factory = http_client_factory or (lambda: SupplyHttpClient(timeout=20.0))

    keeper_holder: dict[str, Any] = {"keeper": None}

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            if keeper_holder["keeper"] is not None:
                keeper_holder["keeper"].stop_background()
            if owned_supply is not None:
                owned_supply.close()
            if owned_items is not None:
                owned_items.close()
            if owned_ff is not None:
                owned_ff.close()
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
    def _make_dock_state(plat: str) -> dict[str, Any]:
        return {
            "platform": plat,
            "running": False,
            "task_kind": "pull",
            "phase": "idle",
            "mode": "",
            "started_at": "",
            "finished_at": "",
            "merchant_pages_done": 0,
            "merchant_pages_total": 0,
            "merchants_square_total": 0,
            "merchants_empty_skipped": 0,
            "merchants_recent_skipped": 0,
            "skip_recent_minutes": 30,
            "merchants_total": 0,
            "merchants_processed": 0,
            "merchants_skipped": 0,
            "merchants_failed": 0,
            "offers_upserted": 0,
            "shops_total_discovered": 0,
            "shops_without_agent_key": 0,
            "wide_offers_unmatched": 0,
            "shops_recent_skipped": 0,
            "shops_total": 0,
            "shops_processed": 0,
            "shops_active": 0,
            "shops_closed": 0,
            "shops_not_found": 0,
            "shops_waf_blocked": 0,
            "shops_failed": 0,
            "llm_pending_total": 0,
            "llm_skipped_cached": 0,
            "llm_batches_total": 0,
            "llm_batches_done": 0,
            "llm_batches_failed": 0,
            "llm_keys_found": 0,
            "llm_keys_verified": 0,
            "llm_merchants_added": 0,
            "llm_model_used": "",
            "current_merchant": "",
            "stopped": False,
            "status": "idle",
            "error": "",
            "recent_errors": [],
            "last_result": None,
        }

    def _make_dock_login_state() -> dict[str, Any]:
        return {
            "running": False,
            "phase": "idle",
            "token_captured": False,
            "masked_token": "",
            "verified": False,
            "total_merchants": 0,
            "merchant_no": "",
            "message": "",
            "error": "",
            "finished_at": "",
        }

    dock_locks: dict[str, threading.Lock] = {
        "ldxp": threading.Lock(),
        "faka_16688": threading.Lock(),
    }
    dock_stop_events: dict[str, threading.Event] = {
        "ldxp": threading.Event(),
        "faka_16688": threading.Event(),
    }
    dock_states: dict[str, dict[str, Any]] = {
        "ldxp": _make_dock_state("ldxp"),
        "faka_16688": _make_dock_state("faka_16688"),
    }
    dock_login_locks: dict[str, threading.Lock] = {
        "ldxp": threading.Lock(),
        "faka_16688": threading.Lock(),
    }
    dock_login_states: dict[str, dict[str, Any]] = {
        "ldxp": _make_dock_login_state(),
        "faka_16688": _make_dock_login_state(),
    }

    def _norm_dock_platform(raw: Any, *, allow_all: bool = False) -> str:
        text = str(raw or "").strip().lower()
        if text == "faka_16688":
            return "faka_16688"
        if allow_all and text == "all":
            return "all"
        return "ldxp"

    def _read_dock_cfg(platform: str = "ldxp") -> dict[str, Any]:
        plat = _norm_dock_platform(platform, allow_all=False)
        cfg_dict = load_config_dict()
        supply_cfg = cfg_dict.get("supply") if isinstance(cfg_dict.get("supply"), Mapping) else {}
        sources_cfg = supply_cfg.get("sources") if isinstance(supply_cfg.get("sources"), Mapping) else {}
        raw = dict(sources_cfg.get(plat) or {}) if isinstance(sources_cfg.get(plat), Mapping) else {}
        if plat == "faka_16688":
            tok = normalize_faka_16688_token(raw.get("token"))
            extra_keys = parse_16688_agent_keys(raw.get("extra_agent_keys"))
            pdir = resolve_faka_16688_profile_dir(raw.get("profile_dir"))
            prof_ok = has_faka_16688_profile(pdir)
            base_url = str(raw.get("base_url") or FAKA_16688_DEFAULT_BASE_URL).strip() or FAKA_16688_DEFAULT_BASE_URL
        else:
            tok = normalize_ldxp_token(raw.get("token"))
            extra_keys = parse_agent_keys(raw.get("extra_agent_keys"))
            pdir = resolve_ldxp_profile_dir(raw.get("profile_dir"))
            prof_ok = has_ldxp_profile(pdir)
            base_url = str(raw.get("base_url") or LDXP_DEFAULT_BASE_URL).strip() or LDXP_DEFAULT_BASE_URL
        ck = str(raw.get("cookie") or "").strip()
        try:
            interval = float(raw.get("request_interval_seconds") or 0.4)
        except (TypeError, ValueError):
            interval = 0.4
        skip_mins = clamp_skip_minutes(raw.get("skip_recent_minutes"), default=30.0)
        return {
            "platform": plat,
            "base_url": base_url,
            "raw": raw,
            "configured": bool(tok or ck),
            "masked_token": mask_secret(tok),
            "masked_cookie": mask_secret(ck),
            "extra_agent_keys": ", ".join(extra_keys),
            "profile_dir": str(pdir),
            "profile_exists": prof_ok,
            "interval": interval,
            "skip_recent_minutes": skip_mins,
        }

    def _parse_optional_float(raw: str) -> Optional[float]:
        txt = (raw or "").strip()
        if not txt:
            return None
        try:
            return float(txt)
        except (TypeError, ValueError):
            return None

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
        in_stock: str = "",
        sort: str = "price_asc",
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
        error_msg = ""
        res = {"items": [], "total": 0, "page": 1, "page_size": 30, "total_pages": 1}
        source_options: list[str] = list(ctx["cfg"]["enabled_sources"])

        try:
            res = _query_offers_filtered(
                active_supply,
                q=q.strip(),
                source_id=source_id.strip(),
                category=category.strip(),
                origin_platform=norm_origin,
                in_stock_only=only_stock,
                automation=norm_auto,
                sort=sort.strip() or "price_asc",
                page=page,
                page_size=30,
                group_l1=norm_g1,
                group_l2=norm_g2,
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
            "in_stock_only": only_stock,
            "sort": sort.strip() or "price_asc",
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
        level: str = "l2",
        in_stock: str = "",
        sort: str = "min_cny_asc",
        page: int = 1,
    ) -> HTMLResponse:
        ctx = _ctx_base("groups", request)
        norm_level = "l1" if level.strip().lower() == "l1" else "l2"
        only_stock = in_stock.strip().lower() in ("1", "true", "on", "yes")
        norm_sort = sort.strip().lower()
        if norm_sort not in ("count_desc", "sources_desc", "min_cny_asc", "min_usd_asc"):
            norm_sort = "min_cny_asc"

        error_msg = ""
        canon_stats: dict[str, Any] = {
            "total_active": 0,
            "active_tagged": 0,
            "pending_count": 0,
            "coverage_pct": 0.0,
            "groups_l1_count": 0,
            "groups_l2_count": 0,
        }
        res: dict[str, Any] = {"items": [], "total": 0, "page": 1, "page_size": 24, "total_pages": 1, "level": norm_level}
        try:
            if hasattr(active_supply, "get_canonical_stats"):
                canon_stats = active_supply.get_canonical_stats()
            if hasattr(active_supply, "query_offer_groups"):
                res = active_supply.query_offer_groups(
                    q=q.strip() or None,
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
                top_enriched.append({
                    **raw_o,
                    "origin_label": ORIGIN_PLATFORM_LABELS.get(raw_o.get("origin_platform") or "", raw_o.get("origin_platform") or "-"),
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
            "level": norm_level,
            "in_stock_only": only_stock,
            "sort": norm_sort,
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
        dock_set = set(ctx["cfg"].get("dock_sync_platforms") or [])
        monitored_set = enabled_set | dock_set
        all_source_statuses = []
        recent_runs = []
        recent_classify_runs = []
        canon_stats: dict[str, Any] = {}
        supply_stats: dict[str, Any] = {}
        error_msg = ""
        try:
            all_statuses = active_supply.list_source_statuses()
            all_source_statuses = (
                [s for s in all_statuses if s.source_id in monitored_set]
                if monitored_set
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
            is_cooldown_skip = (
                rec.status.value == "ok"
                and bool(getattr(rec, "is_complete_snapshot", False))
                and int(getattr(rec, "active_db_count", 0) or 0) > 0
                and not rec.anomalies
            )
            return bool(rec.anomalies) or (rec.fetched_count == 0 and not is_cooldown_skip) or rec.status.value in (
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
                "fulfill_mode": item.fulfill_mode,
                "required_inputs": ", ".join(item.required_inputs),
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

    def _query_dock_summary(plat: str) -> dict[str, Any]:
        if hasattr(active_supply, "get_dock_square_summary"):
            return active_supply.get_dock_square_summary(platform=plat)
        if plat in ("ldxp", "all") and hasattr(active_supply, "get_ldxp_square_summary"):
            return active_supply.get_ldxp_square_summary()
        return {}

    def _query_dock_shops_summary(plat: str) -> dict[str, Any]:
        if hasattr(active_supply, "get_dock_shops_summary"):
            return active_supply.get_dock_shops_summary(platform=plat)
        if plat in ("ldxp", "all") and hasattr(active_supply, "get_ldxp_shops_summary"):
            return active_supply.get_ldxp_shops_summary()
        return {}

    def _query_dock_merchants_data(plat: str, **kw: Any) -> dict[str, Any]:
        if hasattr(active_supply, "query_dock_merchants"):
            return active_supply.query_dock_merchants(platform=plat, **kw)
        if plat in ("ldxp", "all") and hasattr(active_supply, "query_ldxp_merchants"):
            return active_supply.query_ldxp_merchants(**kw)
        return {"items": [], "total": 0, "page": 1, "page_size": 30, "total_pages": 1}

    def _query_dock_shops_data(plat: str, **kw: Any) -> dict[str, Any]:
        if hasattr(active_supply, "query_dock_shops"):
            return active_supply.query_dock_shops(platform=plat, **kw)
        if plat in ("ldxp", "all") and hasattr(active_supply, "query_ldxp_shops"):
            return active_supply.query_ldxp_shops(**kw)
        return {"items": [], "total": 0, "page": 1, "page_size": 30, "total_pages": 1}

    def _query_dock_offers_data(plat: str, **kw: Any) -> dict[str, Any]:
        if hasattr(active_supply, "query_dock_offers"):
            return active_supply.query_dock_offers(platform=plat, **kw)
        if plat in ("ldxp", "all") and hasattr(active_supply, "query_ldxp_offers"):
            return active_supply.query_ldxp_offers(**kw)
        return active_supply.query_offers(
            q=kw.get("q"),
            source_id=(None if plat == "all" else plat),
            category=kw.get("category"),
            in_stock_only=bool(kw.get("in_stock_only")),
            sort=str(kw.get("sort") or "latest"),
            page=int(kw.get("page") or 1),
            page_size=min(60, int(kw.get("page_size") or 30)),
        )

    @app.get("/ldxp-square", response_class=HTMLResponse)
    @app.get("/dock-square", response_class=HTMLResponse)
    async def ldxp_square_page(
        request: Request,
        platform: str = "ldxp",
        view: str = "merchants",
        q: str = "",
        source: str = "",
        only_with_goods: str = "",
        only_synced: str = "",
        agent_key: str = "",
        goods_type: str = "",
        category: str = "",
        in_stock: str = "",
        unconnected: str = "",
        max_cost: str = "",
        min_margin_pct: str = "",
        filter_mode: str = "",
        shop_status: str = "",
        sort: str = "",
        page: int = 1,
    ) -> HTMLResponse:
        ctx = _ctx_base("ldxp_square", request)
        norm_platform = _norm_dock_platform(platform, allow_all=True)
        op_platform = "ldxp" if norm_platform == "all" else norm_platform

        raw_view = view.strip().lower()
        norm_view = raw_view if raw_view in ("goods", "shops") else "merchants"
        norm_source = source.strip() if source.strip() in (
            "square", "square_search", "my_supply", "manual_agent_key", "discovered_shop"
        ) else ""
        flag_with_goods = only_with_goods.strip().lower() in ("1", "true", "on", "yes")
        flag_only_synced = only_synced.strip().lower() in ("1", "true", "on", "yes")
        flag_in_stock = in_stock.strip().lower() in ("1", "true", "on", "yes")
        flag_unconnected = unconnected.strip().lower() in ("1", "true", "on", "yes")
        norm_gt = goods_type.strip().lower()
        if norm_gt not in DOCK_GOODS_TYPE_LABELS:
            norm_gt = ""
        norm_filter_mode = filter_mode.strip() if filter_mode.strip() in (
            "missing_agent_key", "has_agent_key", "non_square", "in_square"
        ) else ""
        norm_shop_status = shop_status.strip().lower() if shop_status.strip().lower() in (
            "active", "closed", "pending", "not_found", "waf_blocked"
        ) else ""
        cost_cap = _parse_optional_float(max_cost)
        margin_floor = _parse_optional_float(min_margin_pct)
        default_sort = "cost_asc" if norm_view == "goods" else ("wide_offers_desc" if norm_view == "shops" else "min_cost_asc")
        norm_sort = sort.strip() or default_sort

        dock_cfg = _read_dock_cfg(op_platform)
        summary: dict[str, Any] = {
            "merchants_total": 0,
            "merchants_in_square": 0,
            "merchants_manual": 0,
            "merchants_discovered": 0,
            "merchants_with_goods": 0,
            "merchants_synced": 0,
            "merchants_failed": 0,
            "offers_total": 0,
            "offers_in_stock": 0,
            "offers_connected": 0,
            "offers_unconnected": 0,
            "by_goods_type": {},
            "last_merchant_sync_at": "",
            "last_goods_sync_at": "",
        }
        shops_summary: dict[str, Any] = {
            "shops_total": 0,
            "shops_in_square": 0,
            "shops_non_square": 0,
            "shops_with_agent_key": 0,
            "shops_without_agent_key": 0,
            "shops_synced": 0,
            "shops_active": 0,
            "shops_closed": 0,
            "shops_not_found": 0,
            "shops_failed": 0,
            "shops_with_description": 0,
            "last_shop_sync_at": "",
        }
        result: dict[str, Any] = {"items": [], "total": 0, "page": 1, "page_size": 30, "total_pages": 1}
        error_msg = ""

        try:
            got_sum = _query_dock_summary(norm_platform)
            if got_sum:
                summary.update(got_sum)
            got_sh_sum = _query_dock_shops_summary(norm_platform)
            if got_sh_sum:
                shops_summary.update(got_sh_sum)

            if norm_view == "merchants":
                result = _query_dock_merchants_data(
                    norm_platform,
                    q=q.strip() or None,
                    source=norm_source or None,
                    only_with_goods=flag_with_goods,
                    only_synced=flag_only_synced,
                    sort=norm_sort,
                    page=page,
                    page_size=30,
                )
            elif norm_view == "shops":
                result = _query_dock_shops_data(
                    norm_platform,
                    q=q.strip() or None,
                    filter_mode=norm_filter_mode,
                    shop_status=norm_shop_status,
                    sort=norm_sort,
                    page=page,
                    page_size=30,
                )
            else:
                result = _query_dock_offers_data(
                    norm_platform,
                    q=q.strip() or None,
                    agent_key=agent_key.strip() or None,
                    goods_type=norm_gt or None,
                    category=category.strip() or None,
                    in_stock_only=flag_in_stock,
                    unconnected_only=flag_unconnected,
                    max_cost=cost_cap,
                    min_margin_pct=margin_floor,
                    sort=norm_sort,
                    page=page,
                    page_size=30,
                )
        except Exception as exc:
            error_msg = str(exc)

        merchant_rows = result.get("items") or [] if norm_view == "merchants" else []
        shop_rows = result.get("items") or [] if norm_view == "shops" else []
        goods_rows: list[dict[str, Any]] = []
        if norm_view == "goods":
            for off in result.get("items") or []:
                sp = off.specs or {}
                goods_rows.append({
                    "offer": off,
                    "specs": sp,
                    "cat_label": CATEGORY_LABELS.get(off.category, off.category),
                    "prefill": _build_offer_prefill(off),
                })

        export_qs = urlencode({
            "platform": norm_platform,
            "view": norm_view,
            "q": q.strip(),
            "source": norm_source,
            "only_with_goods": "1" if flag_with_goods else "",
            "only_synced": "1" if flag_only_synced else "",
            "agent_key": agent_key.strip(),
            "goods_type": norm_gt,
            "category": category.strip(),
            "in_stock": "1" if flag_in_stock else "",
            "unconnected": "1" if flag_unconnected else "",
            "max_cost": max_cost.strip(),
            "min_margin_pct": min_margin_pct.strip(),
            "filter_mode": norm_filter_mode,
            "shop_status": norm_shop_status,
            "sort": norm_sort,
        })

        with dock_locks[op_platform]:
            sync_snapshot = dict(dock_states[op_platform])
        with dock_login_locks[op_platform]:
            login_snapshot = dict(dock_login_states[op_platform])

        platform_title_map = {
            "ldxp": "链动小铺货源广场（wzyp.cn）",
            "faka_16688": "16688 卡网货源广场（16688.com.cn）",
            "all": "全平台货源广场汇总（链动小铺 + 16688 卡网）",
        }
        panel_url = (
            f"{FAKA_16688_DEFAULT_BASE_URL}/merchant/source"
            if op_platform == "faka_16688"
            else f"{LDXP_DEFAULT_BASE_URL}/merchant/my_parent/source_square"
        )
        goods_type_labels = (
            FAKA_16688_GOODS_TYPE_LABELS
            if norm_platform == "faka_16688"
            else (DOCK_GOODS_TYPE_LABELS if norm_platform == "all" else LDXP_GOODS_TYPE_LABELS)
        )

        ctx.update({
            "page_title": "货源广场选品台",
            "platform": norm_platform,
            "op_platform": op_platform,
            "platform_title": platform_title_map.get(norm_platform, "货源广场选品台"),
            "platform_labels": ORIGIN_PLATFORM_LABELS,
            "panel_url": panel_url,
            "view": norm_view,
            "q": q.strip(),
            "source": norm_source,
            "only_with_goods": flag_with_goods,
            "only_synced": flag_only_synced,
            "agent_key": agent_key.strip(),
            "goods_type": norm_gt,
            "category": category.strip(),
            "in_stock_only": flag_in_stock,
            "unconnected_only": flag_unconnected,
            "max_cost": max_cost.strip(),
            "min_margin_pct": min_margin_pct.strip(),
            "filter_mode": norm_filter_mode,
            "shop_status": norm_shop_status,
            "sort": norm_sort,
            "result": result,
            "merchant_rows": merchant_rows,
            "shop_rows": shop_rows,
            "goods_rows": goods_rows,
            "summary": summary,
            "shops_summary": shops_summary,
            "ldxp_cfg": dock_cfg,
            "ldxp_state": sync_snapshot,
            "ldxp_login_state": login_snapshot,
            "goods_type_labels": goods_type_labels,
            "ldxp_base_url": dock_cfg["base_url"],
            "export_url": f"/api/ldxp-square/export.csv?{export_qs}",
            "error_msg": error_msg,
        })
        return templates.TemplateResponse(request=request, name="ldxp_square.html", context=ctx)

    @app.post("/api/ldxp-square/config")
    @app.post("/api/dock-square/config")
    async def save_ldxp_square_config(request: Request, platform: str = "ldxp") -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "请求体必须是合法 JSON"}, status_code=400)
        if not isinstance(payload, Mapping):
            return JSONResponse({"ok": False, "error": "请求参数格式错误"}, status_code=400)

        plat = _norm_dock_platform(payload.get("platform") or platform, allow_all=False)
        plat_label = "16688 卡网" if plat == "faka_16688" else "链动小铺"
        clear = bool(payload.get("clear", False))
        if clear:
            clr_fields = (
                {"token": "", "cookie": "", "device_key": "", "visitor_key": ""}
                if plat == "faka_16688"
                else {"token": "", "cookie": ""}
            )
            save_supply_source_credentials(plat, clr_fields, clear=True)
            snap = _read_dock_cfg(plat)
            return JSONResponse({
                "ok": True,
                "platform": plat,
                "configured": snap["configured"],
                "masked_token": snap["masked_token"],
                "masked_cookie": snap["masked_cookie"],
                "extra_agent_keys": snap["extra_agent_keys"],
                "message": f"已清除{plat_label}凭证",
            })

        updates: dict[str, Any] = {}
        if "token" in payload:
            norm_tok = (
                normalize_faka_16688_token(payload.get("token"))
                if plat == "faka_16688"
                else normalize_ldxp_token(payload.get("token"))
            )
            if norm_tok:
                updates["token"] = norm_tok
        if "cookie" in payload:
            ck = str(payload.get("cookie") or "").strip()
            if ck:
                updates["cookie"] = ck
        if "request_interval_seconds" in payload and str(payload.get("request_interval_seconds") or "").strip():
            try:
                iv = max(0.15, min(10.0, float(payload.get("request_interval_seconds"))))
                updates["request_interval_seconds"] = str(round(iv, 2))
            except (TypeError, ValueError):
                return JSONResponse({"ok": False, "error": "请求间隔必须是合法数字"}, status_code=400)
        if "skip_recent_minutes" in payload and str(payload.get("skip_recent_minutes") or "").strip():
            try:
                sm = max(0.0, min(1440.0, float(payload.get("skip_recent_minutes"))))
                updates["skip_recent_minutes"] = str(round(sm, 2))
            except (TypeError, ValueError):
                return JSONResponse({"ok": False, "error": "增量跳过分钟数必须是合法数字"}, status_code=400)

        extra_present = "extra_agent_keys" in payload
        extra_parsed = (
            parse_16688_agent_keys(payload.get("extra_agent_keys"))
            if plat == "faka_16688"
            else parse_agent_keys(payload.get("extra_agent_keys"))
        ) if extra_present else []
        if extra_present:
            if extra_parsed:
                updates["extra_agent_keys"] = ", ".join(extra_parsed)
            else:
                save_supply_source_credentials(plat, {"extra_agent_keys": ""}, clear=True)

        if not updates and not extra_present:
            return JSONResponse({"ok": False, "error": "请至少填写要保存的配置项"}, status_code=400)

        if updates:
            save_supply_source_credentials(plat, updates)

        snap = _read_dock_cfg(plat)
        return JSONResponse({
            "ok": True,
            "platform": plat,
            "configured": snap["configured"],
            "masked_token": snap["masked_token"],
            "masked_cookie": snap["masked_cookie"],
            "extra_agent_keys": snap["extra_agent_keys"],
            "interval": snap["interval"],
            "skip_recent_minutes": snap["skip_recent_minutes"],
            "message": f"已安全保存{plat_label}配置至 config.local.json（凭证脱敏展示）",
        })

    @app.post("/api/ldxp-square/browser-login")
    @app.post("/api/dock-square/browser-login")
    async def start_ldxp_browser_login(request: Request, platform: str = "ldxp") -> JSONResponse:
        body_plat = ""
        try:
            body = await request.json()
            if isinstance(body, Mapping):
                body_plat = str(body.get("platform") or "")
        except Exception:
            pass
        plat = _norm_dock_platform(body_plat or platform, allow_all=False)
        plat_label = "16688 卡网" if plat == "faka_16688" else "链动小铺"

        cfg_snap = _read_dock_cfg(plat)
        raw_cfg = cfg_snap["raw"]
        pdir = (
            resolve_faka_16688_profile_dir(cfg_snap["profile_dir"])
            if plat == "faka_16688"
            else resolve_ldxp_profile_dir(cfg_snap["profile_dir"])
        )
        login_lock = dock_login_locks[plat]
        login_state = dock_login_states[plat]

        with login_lock:
            if login_state["running"]:
                return JSONResponse(
                    {"ok": False, "started": False, "platform": plat, "message": f"{plat_label}浏览器登录窗口已在运行，请在弹出的窗口完成登录并关闭"},
                )
            login_state.update({
                "running": True,
                "phase": "launching",
                "token_captured": False,
                "masked_token": cfg_snap["masked_token"],
                "verified": False,
                "total_merchants": 0,
                "merchant_no": "",
                "message": f"正在打开{plat_label}专属登录浏览器...",
                "error": "",
                "finished_at": "",
            })

        def _on_login_status(st: dict[str, Any]) -> None:
            with login_lock:
                for k in ("phase", "token_captured", "masked_token", "message"):
                    if k in st:
                        login_state[k] = st[k]

        def _bg_login() -> None:
            try:
                if plat == "faka_16688":
                    res = interactive_login_faka_16688(
                        pdir,
                        base_url=str(raw_cfg.get("base_url") or FAKA_16688_DEFAULT_BASE_URL),
                        save_to_config=True,
                        verify=True,
                        use_proxy=bool(raw_cfg.get("use_proxy", False)),
                        status_cb=_on_login_status,
                    )
                else:
                    res = interactive_login_ldxp(
                        pdir,
                        base_url=str(raw_cfg.get("base_url") or LDXP_DEFAULT_BASE_URL),
                        save_to_config=True,
                        verify=True,
                        use_proxy=bool(raw_cfg.get("use_proxy", False)),
                        status_cb=_on_login_status,
                    )
                with login_lock:
                    login_state["phase"] = "done" if res.get("ok") else str(res.get("status") or "error")
                    login_state["token_captured"] = bool(res.get("token_captured", False))
                    if res.get("masked_token"):
                        login_state["masked_token"] = str(res["masked_token"])
                    login_state["verified"] = bool(res.get("verified", False))
                    login_state["total_merchants"] = int(res.get("total_merchants") or 0)
                    login_state["merchant_no"] = str(res.get("merchant_no") or "")
                    login_state["error"] = str(res.get("error") or "")
                    if res.get("ok"):
                        if plat == "faka_16688":
                            login_state["message"] = (
                                f"登录成功并保存会话 ({login_state['masked_token']})，"
                                f"商户号 {login_state['merchant_no'] or '-'}"
                            )
                        else:
                            login_state["message"] = (
                                f"登录成功并保存会话 ({login_state['masked_token']})，"
                                f"广场共 {login_state['total_merchants']} 家商家"
                            )
                    else:
                        login_state["message"] = str(res.get("error") or "登录未完成")
            except Exception as exc:
                with login_lock:
                    login_state["phase"] = "error"
                    login_state["error"] = str(exc)
                    login_state["message"] = str(exc)
            finally:
                with login_lock:
                    login_state["running"] = False
                    login_state["finished_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        threading.Thread(target=_bg_login, name=f"workbench-{plat}-browser-login", daemon=True).start()
        return JSONResponse({
            "ok": True,
            "started": True,
            "platform": plat,
            "profile_dir": str(pdir),
            "message": f"正在弹出浏览器，请在里面登录{plat_label}后直接关闭窗口",
        })

    @app.get("/api/ldxp-square/login-status")
    @app.get("/api/dock-square/login-status")
    async def get_ldxp_login_status(platform: str = "ldxp") -> JSONResponse:
        plat = _norm_dock_platform(platform, allow_all=False)
        cfg_snap = _read_dock_cfg(plat)
        with dock_login_locks[plat]:
            snap = dict(dock_login_states[plat])
        return JSONResponse({
            "ok": True,
            "platform": plat,
            **snap,
            "profile_dir": cfg_snap["profile_dir"],
            "profile_exists": cfg_snap["profile_exists"],
            "configured": cfg_snap["configured"],
            "masked_cookie": cfg_snap["masked_cookie"],
            "masked_token": snap.get("masked_token") or cfg_snap["masked_token"],
        })

    @app.post("/api/ldxp-square/sync")
    @app.post("/api/dock-square/sync")
    async def trigger_ldxp_square_sync(request: Request, platform: str = "ldxp") -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        if not isinstance(payload, Mapping):
            payload = {}

        plat = _norm_dock_platform(payload.get("platform") or platform, allow_all=False)
        plat_label = "16688 卡网" if plat == "faka_16688" else "链动小铺"
        cfg_snap = _read_dock_cfg(plat)
        if not cfg_snap["configured"] and not cfg_snap["profile_exists"]:
            return JSONResponse(
                {
                    "ok": False,
                    "started": False,
                    "platform": plat,
                    "status": "auth_required",
                    "error": f"尚未登录{plat_label}，请先点击「1. 打开浏览器登录」完成一次登录",
                },
                status_code=400,
            )

        agent_keys = (
            parse_16688_agent_keys(payload.get("agent_key") or payload.get("agent_keys"))
            if plat == "faka_16688"
            else parse_agent_keys(payload.get("agent_key") or payload.get("agent_keys"))
        )

        def _int_opt(name: str) -> int:
            try:
                return max(0, int(payload.get(name) or 0))
            except (TypeError, ValueError):
                return 0

        max_m_pages = _int_opt("max_merchant_pages")
        max_merchants = _int_opt("max_merchants")
        max_g_pages = _int_opt("max_goods_pages_per_merchant")
        interval_val = _parse_optional_float(str(payload.get("interval") or ""))
        skip_mins_val = _parse_optional_float(str(payload.get("skip_recent_minutes") or ""))

        lock = dock_locks[plat]
        stop_ev = dock_stop_events[plat]
        state = dock_states[plat]
        dock_file_lock: Optional[CrossProcessFileLock] = None

        with lock:
            if state["running"]:
                return JSONResponse(
                    {"ok": False, "started": False, "platform": plat, "status": "running", "message": f"{plat_label}后台任务正在进行中"},
                )
            if supply_store is None and not agent_keys:
                candidate_lock = CrossProcessFileLock(get_dock_sync_lock_path(plat), blocking=False)
                if not candidate_lock.acquire():
                    return JSONResponse(
                        {
                            "ok": False,
                            "started": False,
                            "platform": plat,
                            "status": "running",
                            "message": f"{plat_label}正在另一同步进程（如 run_sync.py）中拉取，请稍候查看结果",
                        },
                    )
                dock_file_lock = candidate_lock
            stop_ev.clear()
            state.update({
                "platform": plat,
                "running": True,
                "task_kind": "pull",
                "phase": "starting",
                "mode": "single_merchant" if agent_keys else "pull",
                "started_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
                "finished_at": "",
                "merchant_pages_done": 0,
                "merchant_pages_total": 0,
                "merchants_square_total": 0,
                "merchants_empty_skipped": 0,
                "merchants_recent_skipped": 0,
                "skip_recent_minutes": 0 if agent_keys else (skip_mins_val if skip_mins_val is not None else cfg_snap["skip_recent_minutes"]),
                "merchants_total": 0,
                "merchants_processed": 0,
                "merchants_skipped": 0,
                "merchants_failed": 0,
                "offers_upserted": 0,
                "shops_total_discovered": 0,
                "shops_without_agent_key": 0,
                "shops_recent_skipped": 0,
                "shops_total": 0,
                "shops_processed": 0,
                "shops_active": 0,
                "shops_closed": 0,
                "shops_not_found": 0,
                "shops_waf_blocked": 0,
                "shops_failed": 0,
                "llm_pending_total": 0,
                "llm_skipped_cached": 0,
                "llm_batches_total": 0,
                "llm_batches_done": 0,
                "llm_batches_failed": 0,
                "llm_keys_found": 0,
                "llm_keys_verified": 0,
                "llm_merchants_added": 0,
                "llm_model_used": "",
                "agents_applied": 0,
                "agents_already": 0,
                "agents_failed": 0,
                "current_merchant": "",
                "stopped": False,
                "status": "running",
                "error": "",
                "recent_errors": [],
            })

        def _on_progress(st: dict[str, Any]) -> None:
            with lock:
                for key in (
                    "task_kind",
                    "phase",
                    "mode",
                    "merchant_pages_done",
                    "merchant_pages_total",
                    "merchants_square_total",
                    "merchants_empty_skipped",
                    "merchants_recent_skipped",
                    "skip_recent_minutes",
                    "merchants_total",
                    "merchants_processed",
                    "merchants_skipped",
                    "merchants_failed",
                    "offers_upserted",
                    "shops_total_discovered",
                    "shops_without_agent_key",
                    "shops_recent_skipped",
                    "shops_total",
                    "shops_processed",
                    "shops_active",
                    "shops_closed",
                    "shops_not_found",
                    "shops_waf_blocked",
                    "shops_failed",
                    "llm_pending_total",
                    "llm_skipped_cached",
                    "llm_batches_total",
                    "llm_batches_done",
                    "llm_batches_failed",
                    "llm_keys_found",
                    "llm_keys_verified",
                    "llm_merchants_added",
                    "llm_model_used",
                    "agents_applied",
                    "agents_already",
                    "agents_failed",
                    "current_merchant",
                    "stopped",
                    "error",
                    "recent_errors",
                ):
                    if key in st:
                        state[key] = st[key]

        def _bg() -> None:
            http_cli = active_http_factory()
            try:
                if plat == "faka_16688":
                    res = sync_faka_16688_square(
                        active_supply,
                        cfg_snap["raw"],
                        agent_keys=agent_keys or None,
                        skip_recent_minutes=skip_mins_val,
                        max_discovery_pages=max_m_pages or 50,
                        max_merchants=max_merchants,
                        max_goods_pages_per_merchant=max_g_pages,
                        request_interval_seconds=interval_val,
                        stop_event=stop_ev,
                        progress_cb=_on_progress,
                        http_client=http_cli,
                        profile_dir=cfg_snap["profile_dir"],
                        auto_headless_auth=True,
                        auto_apply_agent=bool(payload.get("auto_apply_agent", False)),
                    )
                else:
                    res = sync_ldxp_square(
                        active_supply,
                        cfg_snap["raw"],
                        agent_keys=agent_keys or None,
                        skip_recent_minutes=skip_mins_val,
                        max_merchant_pages=max_m_pages,
                        max_merchants=max_merchants,
                        max_goods_pages_per_merchant=max_g_pages,
                        request_interval_seconds=interval_val,
                        stop_event=stop_ev,
                        progress_cb=_on_progress,
                        http_client=http_cli,
                        profile_dir=cfg_snap["profile_dir"],
                        auto_headless_auth=True,
                    )
                with lock:
                    state["last_result"] = res
                    state["status"] = str(res.get("status") or "ok")
                    state["error"] = str(res.get("error") or "")
                    state["stopped"] = bool(res.get("stopped", False))
                    state["phase"] = "done"
                    state["current_merchant"] = ""
            except Exception as exc:
                with lock:
                    state["status"] = "error"
                    state["error"] = str(exc)
                    state["phase"] = "done"
            finally:
                if hasattr(http_cli, "close"):
                    http_cli.close()
                if dock_file_lock is not None:
                    dock_file_lock.release()
                with lock:
                    state["running"] = False
                    state["finished_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        try:
            threading.Thread(target=_bg, name=f"workbench-{plat}-sync", daemon=True).start()
        except Exception:
            if dock_file_lock is not None:
                dock_file_lock.release()
            with lock:
                state["running"] = False
            raise
        return JSONResponse({
            "ok": True,
            "started": True,
            "platform": plat,
            "status": "running",
            "message": f"已启动{plat_label}两阶段对接码收集与增量商品拉取任务",
        })

    @app.post("/api/ldxp-square/stop")
    @app.post("/api/dock-square/stop")
    async def stop_ldxp_square_sync(request: Request, platform: str = "ldxp") -> JSONResponse:
        body_plat = ""
        try:
            body = await request.json()
            if isinstance(body, Mapping):
                body_plat = str(body.get("platform") or "")
        except Exception:
            pass
        plat = _norm_dock_platform(body_plat or platform, allow_all=False)
        dock_stop_events[plat].set()
        with dock_locks[plat]:
            dock_states[plat]["stopped"] = True
            snap = dict(dock_states[plat])
        return JSONResponse({"ok": True, "platform": plat, "message": "已发送停止信号，当前页完成后将安全中止并保留已落盘数据", "state": snap})

    @app.get("/api/ldxp-square/status")
    @app.get("/api/dock-square/status")
    async def get_ldxp_square_status(platform: str = "ldxp") -> JSONResponse:
        plat = _norm_dock_platform(platform, allow_all=False)
        with dock_locks[plat]:
            return JSONResponse({"ok": True, "platform": plat, **dict(dock_states[plat])})

    @app.get("/api/ldxp-square/merchant-goods")
    @app.get("/api/dock-square/merchant-goods")
    async def get_ldxp_merchant_goods(agent_key: str = "", platform: str = "ldxp", limit: int = 100) -> JSONResponse:
        key = agent_key.strip()
        if not key:
            return JSONResponse({"ok": False, "error": "缺少 agent_key"}, status_code=400)
        norm_plat = _norm_dock_platform(platform, allow_all=True)
        safe_limit = min(max(1, int(limit)), 200)
        try:
            res = _query_dock_offers_data(
                norm_plat,
                agent_key=key,
                sort="cost_asc",
                page=1,
                page_size=safe_limit,
                max_page_size=200,
            )
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

        serialized: list[dict[str, Any]] = []
        for off in res.get("items") or []:
            sp = off.specs or {}
            serialized.append({
                "platform": off.origin_platform or off.source_id,
                "external_id": off.external_id,
                "title": off.title,
                "category_label": CATEGORY_LABELS.get(off.category, off.category),
                "raw_category": off.raw_category,
                "goods_type_label": sp.get("goods_type_label") or sp.get("goods_type") or "",
                "cost_price": off.price,
                "retail_price": off.original_price,
                "profit_gap": sp.get("profit_gap"),
                "margin_pct": sp.get("margin_pct"),
                "in_stock": off.in_stock,
                "stock_count": off.stock_count,
                "connected": bool(sp.get("connected")),
                "url": off.url,
                "dock_page_url": sp.get("dock_page_url") or "",
                "merchant_shop_url": sp.get("merchant_shop_url") or "",
                "detail_markdown": off.detail_markdown or "",
                "prefill": _build_offer_prefill(off),
            })
        return JSONResponse({
            "ok": True,
            "platform": norm_plat,
            "agent_key": key,
            "total": int(res.get("total") or len(serialized)),
            "items": serialized,
        })

    @app.get("/api/ldxp-square/export.csv")
    @app.get("/api/dock-square/export.csv")
    async def export_ldxp_square_csv(
        platform: str = "ldxp",
        view: str = "goods",
        q: str = "",
        source: str = "",
        only_with_goods: str = "",
        only_synced: str = "",
        agent_key: str = "",
        goods_type: str = "",
        category: str = "",
        in_stock: str = "",
        unconnected: str = "",
        max_cost: str = "",
        min_margin_pct: str = "",
        filter_mode: str = "",
        shop_status: str = "",
        sort: str = "",
    ) -> Response:
        norm_platform = _norm_dock_platform(platform, allow_all=True)
        raw_view = view.strip().lower()
        norm_view = raw_view if raw_view in ("merchants", "shops") else "goods"
        norm_source = source.strip() if source.strip() in (
            "square", "square_search", "my_supply", "manual_agent_key", "discovered_shop"
        ) else ""
        flag_with_goods = only_with_goods.strip().lower() in ("1", "true", "on", "yes")
        flag_only_synced = only_synced.strip().lower() in ("1", "true", "on", "yes")
        flag_in_stock = in_stock.strip().lower() in ("1", "true", "on", "yes")
        flag_unconnected = unconnected.strip().lower() in ("1", "true", "on", "yes")
        norm_gt = goods_type.strip().lower()
        if norm_gt not in DOCK_GOODS_TYPE_LABELS:
            norm_gt = ""
        norm_filter_mode = filter_mode.strip() if filter_mode.strip() in (
            "missing_agent_key", "has_agent_key", "non_square", "in_square"
        ) else ""
        norm_shop_status = shop_status.strip().lower() if shop_status.strip().lower() in (
            "active", "closed", "pending", "not_found", "waf_blocked"
        ) else ""
        cost_cap = _parse_optional_float(max_cost)
        margin_floor = _parse_optional_float(min_margin_pct)
        default_sort = "min_cost_asc" if norm_view == "merchants" else ("wide_offers_desc" if norm_view == "shops" else "cost_asc")
        norm_sort = sort.strip() or default_sort

        items: list[Any] = []
        if norm_view == "merchants":
            res = _query_dock_merchants_data(
                norm_platform,
                q=q.strip() or None,
                source=norm_source or None,
                only_with_goods=flag_with_goods,
                only_synced=flag_only_synced,
                sort=norm_sort,
                page=1,
                page_size=_LDXP_CSV_EXPORT_MAX_ROWS,
                max_page_size=_LDXP_CSV_EXPORT_MAX_ROWS,
            )
            items = list(res.get("items") or [])
        elif norm_view == "shops":
            res = _query_dock_shops_data(
                norm_platform,
                q=q.strip() or None,
                filter_mode=norm_filter_mode,
                shop_status=norm_shop_status,
                sort=norm_sort,
                page=1,
                page_size=_LDXP_CSV_EXPORT_MAX_ROWS,
                max_page_size=_LDXP_CSV_EXPORT_MAX_ROWS,
            )
            items = list(res.get("items") or [])
            csv_txt = export_dock_shops_csv_text(items)
            return Response(
                content=csv_txt.encode("utf-8"),
                media_type="text/csv; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="{norm_platform}_shops.csv"'},
            )
        elif norm_view == "goods":
            res = _query_dock_offers_data(
                norm_platform,
                q=q.strip() or None,
                agent_key=agent_key.strip() or None,
                goods_type=norm_gt or None,
                category=category.strip() or None,
                in_stock_only=flag_in_stock,
                unconnected_only=flag_unconnected,
                max_cost=cost_cap,
                min_margin_pct=margin_floor,
                sort=norm_sort,
                page=1,
                page_size=_LDXP_CSV_EXPORT_MAX_ROWS,
                max_page_size=_LDXP_CSV_EXPORT_MAX_ROWS,
            )
            items = list(res.get("items") or [])

        csv_txt = export_dock_csv_text(items, view=norm_view)
        return Response(
            content=csv_txt.encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{norm_platform}_square_{norm_view}.csv"'},
        )

    keeper_holder["keeper"] = mount_fulfillment_workbench_routes(
        app,
        templates=templates,
        ctx_base_fn=_ctx_base,
        item_store=active_items,
        fulfillment_store=active_ff,
        session_keeper=session_keeper,
    )

    return app
