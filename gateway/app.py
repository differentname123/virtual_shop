# -*- coding: utf-8 -*-
"""极简展示与跳转网关（默认监听 8888 端口）。"""
from __future__ import annotations

import html as html_lib
import json
import logging
import os
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Mapping, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import markdown
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from catalog.schema import Item
from catalog.store import (
    ALLOWED_SORT_MODES,
    ItemStore,
    ItemStoreProtocol,
    StoreError,
)
from core.config_loader import load_cps_sources, load_fulfillment_config
from core.media_store import resolve_safe_media_file
from core.search_utils import MAX_SEARCH_QUERY_LEN
from fulfillment.procurement import ProcurementEngine
from fulfillment.redeem import RedeemService
from fulfillment.redeem_app import mount_redeem_routes
from fulfillment.store import MongoFulfillmentStore
from telemetry.store import TelemetryStore, TelemetryStoreProtocol

logger = logging.getLogger(__name__)

_BASE_DIR = Path(__file__).resolve().parent
_TEMPLATES_DIR = _BASE_DIR / "templates"
_STATIC_DIR = _BASE_DIR / "static"
_DEFAULT_PAGE_SIZE = 24

_UNSAFE_HREF_RE = re.compile(
    r"""href\s*=\s*(["'])\s*(?:javascript|data|vbscript):[^"']*\1""",
    re.IGNORECASE,
)
_IMG_TAG_RE = re.compile(r"<img\b([^>]*)/?>", re.IGNORECASE)
_SRC_ATTR_RE = re.compile(r"""\bsrc\s*=\s*(["'])(.*?)\1""", re.IGNORECASE)


def _sanitize_img_tag(match: re.Match[str]) -> str:
    """仅放行 http(s)、/static/ 与 /media/ 图片源，并自动附加懒加载属性。"""
    attrs = match.group(1)
    src_match = _SRC_ATTR_RE.search(attrs)
    if not src_match:
        return ""
    src_val = src_match.group(2).strip()
    if not src_val.lower().startswith(("http://", "https://", "/static/", "/media/")):
        return ""
    cleaned_attrs = attrs.rstrip(" /")
    if "loading=" not in cleaned_attrs.lower():
        cleaned_attrs = f'{cleaned_attrs} loading="lazy"'
    if src_val.lower().startswith(("http://", "https://")) and "referrerpolicy=" not in cleaned_attrs.lower():
        cleaned_attrs = f'{cleaned_attrs} referrerpolicy="no-referrer"'
    return f"<img{cleaned_attrs} />"


def render_safe_markdown(text: str) -> Markup:
    """使用成熟 Markdown 库渲染图文混排正文，并过滤不安全标签与链接协议。"""
    if not text or not text.strip():
        return Markup("")
    escaped = text.replace("<", "&lt;")
    rendered = markdown.markdown(
        escaped,
        extensions=["tables", "fenced_code", "nl2br"],
    )
    rendered = _UNSAFE_HREF_RE.sub('href="#"', rendered)
    rendered = _IMG_TAG_RE.sub(_sanitize_img_tag, rendered)
    return Markup(rendered)


def _cover_palette_index(slug: str) -> int:
    """根据 slug 稳定分配纯色封面配色索引（0~3）。"""
    return sum(ord(ch) for ch in (slug or "a")) % 4


def build_index_url(
    category: str = "",
    q: str = "",
    sort: str = "default",
    page: int = 1,
) -> str:
    """拼接规范化的列表页查询 URL，自动省去空值和默认参数。"""
    params: list[tuple[str, str]] = []
    if category and category.strip():
        params.append(("category", category.strip()))
    if q and q.strip():
        params.append(("q", q.strip()))
    if sort and sort in ALLOWED_SORT_MODES and sort not in ("default", "recommended"):
        params.append(("sort", sort))
    if page and page > 1:
        params.append(("page", str(page)))
    return f"/?{urlencode(params)}" if params else "/"


def build_page_numbers(current: int, total_pages: int) -> list[Optional[int]]:
    """生成带省略号（None）的滑动分页页码列表。"""
    if total_pages <= 1:
        return [1]
    if total_pages <= 7:
        return list(range(1, total_pages + 1))

    pages: list[Optional[int]] = [1]
    left = max(2, current - 2)
    right = min(total_pages - 1, current + 2)
    if left > 2:
        pages.append(None)
    pages.extend(range(left, right + 1))
    if right < total_pages - 1:
        pages.append(None)
    pages.append(total_pages)
    return pages


def _load_gateway_settings() -> tuple[str, dict[str, str], dict[str, dict[str, str]]]:
    """从根目录 settings.py 与本地 config.local.json 读取站点标题与外跳覆写/CPS 返佣配置。"""
    if os.environ.get("VIRTUAL_SHOP_CONFIG_FILE"):
        return ("Virtual Shop", {}, load_cps_sources())
    try:
        import settings as app_settings  # type: ignore[import-not-found]
    except Exception:
        return ("Virtual Shop", {}, load_cps_sources())
    title = str(getattr(app_settings, "SITE_TITLE", "Virtual Shop") or "Virtual Shop").strip() or "Virtual Shop"
    custom = getattr(app_settings, "CUSTOM_OUTBOUND_URLS", {})
    aff_merged = load_cps_sources(app_settings)
    return (
        title,
        dict(custom) if isinstance(custom, Mapping) else {},
        aff_merged,
    )


def resolve_outbound_route(
    *,
    slug: str,
    source_id: str,
    raw_url: str,
    item_route_type: str = "",
    custom_outbound_urls: Optional[Mapping[str, str]] = None,
    affiliate_query_params: Optional[Mapping[str, Mapping[str, str]]] = None,
) -> tuple[str, str]:
    """解析最终外跳地址与归因路径类型 -> (url, route_type)。"""
    url = (raw_url or "").strip()
    if not url.startswith(("http://", "https://")):
        return ("", "")

    if custom_outbound_urls:
        direct = str(custom_outbound_urls.get(slug) or "").strip()
        if direct.startswith(("http://", "https://")):
            return (direct, "markup")
        for pattern, override in custom_outbound_urls.items():
            pat = (pattern or "").strip()
            target = str(override or "").strip()
            if pat and pat in url and target.startswith(("http://", "https://")):
                return (target, "markup")

    if affiliate_query_params:
        params: Optional[Mapping[str, str]] = None
        sid = (source_id or "").strip().lower()
        host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
        lowered_map = {str(k).strip().lower().removeprefix("www."): v for k, v in affiliate_query_params.items() if isinstance(v, Mapping)}
        if sid and sid in lowered_map:
            params = lowered_map[sid]
        elif host and host in lowered_map:
            params = lowered_map[host]
        else:
            for key, cand in lowered_map.items():
                if key and "." in key and (host == key or host.endswith(f".{key}")):
                    params = cand
                    break

        if params:
            clean_extra = {str(k).strip(): str(v).strip() for k, v in params.items() if str(k).strip() and str(v).strip()}
            if clean_extra:
                parts = urlsplit(url)
                merged: dict[str, str] = dict(parse_qsl(parts.query, keep_blank_values=True))
                merged.update(clean_extra)
                return (
                    urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(merged), parts.fragment)),
                    "cps",
                )

    return (url, (item_route_type or "").strip().lower() or "direct")


def resolve_outbound_url(
    *,
    slug: str,
    source_id: str,
    raw_url: str,
    custom_outbound_urls: Optional[Mapping[str, str]] = None,
    affiliate_query_params: Optional[Mapping[str, Mapping[str, str]]] = None,
) -> str:
    """兼容旧签名的外跳地址解析函数。"""
    resolved, _ = resolve_outbound_route(
        slug=slug,
        source_id=source_id,
        raw_url=raw_url,
        custom_outbound_urls=custom_outbound_urls,
        affiliate_query_params=affiliate_query_params,
    )
    return resolved


def build_product_jsonld(item: Item, canonical_url: str) -> str:
    """生成详情页 Schema.org Product JSON-LD 结构化数据（防闭合标签注入）。"""
    payload: dict[str, object] = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": item.title,
        "description": item.summary or item.title,
        "category": item.category or "Digital Goods",
        "url": canonical_url,
    }
    if item.cover:
        payload["image"] = item.cover
    if item.price_value is not None and item.currency:
        payload["offers"] = {
            "@type": "Offer",
            "price": f"{item.price_value:g}",
            "priceCurrency": item.currency,
            "availability": "https://schema.org/InStock",
            "url": canonical_url,
        }
    return json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")


def build_itemlist_jsonld(items: list[Item], base_url: str) -> str:
    """生成首页/分类页 Schema.org ItemList 结构化数据，提升搜索与 AI 引擎收录概率。"""
    elements = [
        {
            "@type": "ListItem",
            "position": idx,
            "name": it.title,
            "url": f"{base_url}/p/{it.slug}",
        }
        for idx, it in enumerate(items[:24], 1)
    ]
    payload = {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "itemListElement": elements,
    }
    return json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")


def create_app(
    store: Optional[ItemStoreProtocol] = None,
    *,
    telemetry: Optional[TelemetryStoreProtocol] = None,
    redeem_service: Optional[RedeemService] = None,
    custom_outbound_urls: Optional[Mapping[str, str]] = None,
    affiliate_query_params: Optional[Mapping[str, Mapping[str, str]]] = None,
) -> FastAPI:
    """创建 FastAPI 网关实例；未传 store 时自动初始化并托管 ItemStore、TelemetryStore 与履约提货服务生命周期。"""
    owned_store: Optional[ItemStore] = None
    owned_telemetry: Optional[TelemetryStore] = None
    owned_ff_store: Optional[MongoFulfillmentStore] = None
    active_store: ItemStoreProtocol
    if store is None:
        owned_store = ItemStore()
        active_store = owned_store
    else:
        active_store = store

    active_telemetry: Optional[TelemetryStoreProtocol]
    if telemetry is not None:
        active_telemetry = telemetry
    elif store is None:
        owned_telemetry = TelemetryStore()
        active_telemetry = owned_telemetry
    else:
        # 单元测试注入内存 store 时不主动连接真实 MongoDB
        active_telemetry = None

    active_redeem: Optional[RedeemService]
    owned_autopilot: Optional[Any] = None
    if redeem_service is not None:
        active_redeem = redeem_service
    elif store is None:
        owned_ff_store = MongoFulfillmentStore()
        active_redeem = RedeemService(
            owned_ff_store,
            active_store,
            ProcurementEngine(owned_ff_store),
        )
        # 仅在真实独立启动（store is None）且未显式禁用时挂载 24/7 自动巡检守护器
        if (
            str(os.environ.get("VIRTUAL_SHOP_AUTOPILOT", "1")).strip().lower() not in ("0", "false", "no")
            and bool(load_fulfillment_config().get("autopilot_enabled", True))
        ):
            from fulfillment.autopilot import ShopAutopilot

            owned_autopilot = ShopAutopilot(active_redeem)
    else:
        active_redeem = None

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if owned_autopilot is not None:
            owned_autopilot.start()
        try:
            yield
        finally:
            if owned_autopilot is not None:
                owned_autopilot.stop()
            if owned_store is not None:
                owned_store.close()
            if owned_telemetry is not None:
                owned_telemetry.close()
            if owned_ff_store is not None:
                owned_ff_store.close()

    default_title, cfg_custom_urls, cfg_affiliate_params = _load_gateway_settings()
    active_custom_urls = custom_outbound_urls if custom_outbound_urls is not None else cfg_custom_urls
    active_affiliate_params = affiliate_query_params if affiliate_query_params is not None else cfg_affiliate_params
    site_title = os.environ.get("VIRTUAL_SHOP_SITE_TITLE", default_title).strip() or default_title

    app = FastAPI(title=site_title, lifespan=lifespan)
    if _STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))
    templates.env.globals["site_title"] = site_title
    templates.env.globals["render_markdown"] = render_safe_markdown
    templates.env.globals["cover_palette_index"] = _cover_palette_index
    templates.env.globals["build_index_url"] = build_index_url
    templates.env.globals["get_support_contact"] = lambda: str(load_fulfillment_config().get("support_contact") or "").strip()

    @app.get("/media/{filename}")
    async def serve_media_file(filename: str) -> Response:
        found = resolve_safe_media_file(filename)
        if found is None:
            return PlainTextResponse("Not Found", status_code=404)
        file_path, mime = found
        return FileResponse(
            path=str(file_path),
            media_type=mime,
            headers={
                "Cache-Control": "public, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
            },
        )

    def _render_error(
        request: Request,
        status_code: int,
        title: str,
        message: str,
        back_url: str = "/",
        back_label: str = "返回列表",
    ) -> HTMLResponse:
        return templates.TemplateResponse(
            request=request,
            name="error.html",
            context={
                "page_title": title,
                "status_code": status_code,
                "error_title": title,
                "error_message": message,
                "back_url": back_url,
                "back_label": back_label,
            },
            status_code=status_code,
        )

    @app.exception_handler(StoreError)
    async def handle_store_error(request: Request, exc: StoreError) -> HTMLResponse:
        logger.error("StoreError on %s: %s", request.url.path, exc)
        return _render_error(
            request=request,
            status_code=503,
            title="服务暂时不可用",
            message="数据服务暂时不可用，请稍后刷新重试。",
        )

    @app.get("/", response_class=HTMLResponse)
    async def index_page(
        request: Request,
        category: str = "",
        q: str = "",
        sort: str = "default",
        page: int = 1,
    ) -> HTMLResponse:
        selected_category = category.strip()
        search_query = q.strip()[:MAX_SEARCH_QUERY_LEN]
        selected_sort = sort if sort in ALLOWED_SORT_MODES else "default"
        if selected_sort == "recommended":
            selected_sort = "default"
        current_page = max(1, page)

        category_counts = active_store.list_category_counts()
        categories = [name for name, _ in category_counts]
        total_all = sum(count for _, count in category_counts)
        page_result = active_store.query_items(
            category=selected_category or None,
            q=search_query or None,
            sort=selected_sort,
            page=current_page,
            page_size=_DEFAULT_PAGE_SIZE,
        )
        page_numbers = build_page_numbers(page_result.page, page_result.total_pages)

        base_url = str(request.base_url).rstrip("/")
        canonical_url = f"{base_url}{build_index_url(selected_category, search_query, selected_sort, page_result.page)}"
        page_title = selected_category or (f"搜索：{search_query}" if search_query else "首页")
        meta_desc = (
            f"{site_title} · {selected_category}精选清单（共 {page_result.total} 款，透明标注规格、价格与可用条件）"
            if selected_category
            else f"{site_title} · 数字订阅、正版工具与虚拟权益严选清单（共 {total_all} 款）"
        )
        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context={
                "page_title": page_title,
                "meta_description": meta_desc,
                "canonical_url": canonical_url,
                "og_type": "website",
                "itemlist_jsonld": build_itemlist_jsonld(page_result.items, base_url),
                "categories": categories,
                "category_counts": category_counts,
                "total_all": total_all,
                "selected_category": selected_category,
                "search_query": search_query,
                "selected_sort": selected_sort,
                "items": page_result.items,
                "page_result": page_result,
                "page_numbers": page_numbers,
            },
        )

    @app.get("/p/{slug}", response_class=HTMLResponse)
    async def detail_page(request: Request, slug: str) -> HTMLResponse:
        item = active_store.get_by_slug(slug)
        if item is None:
            return _render_error(
                request=request,
                status_code=404,
                title="未找到该内容",
                message="该内容可能已下线或链接有误，请返回列表查看。",
            )
        if active_telemetry is not None:
            try:
                active_telemetry.record_event(
                    slug=item.slug,
                    event_type="view",
                    route_type=item.route_type or "direct",
                    source_id=item.source_id,
                    title=item.title,
                )
            except Exception as exc:
                logger.warning("telemetry view hook ignored: %s", exc)

        base_url = str(request.base_url).rstrip("/")
        canonical_url = f"{base_url}/p/{item.slug}"
        jsonld_script = build_product_jsonld(item, canonical_url)
        meta_desc = item.summary or f"{item.title} · {item.price}".strip(" ·")
        return templates.TemplateResponse(
            request=request,
            name="detail.html",
            context={
                "page_title": item.title,
                "meta_description": meta_desc,
                "canonical_url": canonical_url,
                "og_type": "product",
                "item": item,
                "jsonld_script": jsonld_script,
            },
        )

    @app.get("/go/{slug}")
    async def outbound_redirect(request: Request, slug: str) -> Response:
        item = active_store.get_by_slug(slug)
        live_aff_params = active_affiliate_params if affiliate_query_params is not None else load_cps_sources()
        target_url, route_type = (
            resolve_outbound_route(
                slug=item.slug,
                source_id=item.source_id,
                raw_url=item.url,
                item_route_type=item.route_type,
                custom_outbound_urls=active_custom_urls,
                affiliate_query_params=live_aff_params,
            )
            if item is not None
            else ("", "")
        )
        if not target_url or item is None:
            return _render_error(
                request=request,
                status_code=404,
                title="链接不可用",
                message="未找到对应跳转链接，请返回列表查看。",
            )

        if active_telemetry is not None:
            try:
                target_host = (urlsplit(target_url).hostname or "").lower()
                active_telemetry.record_event(
                    slug=item.slug,
                    event_type="outbound_click",
                    route_type=route_type,
                    source_id=item.source_id,
                    title=item.title,
                    target_host=target_host,
                )
            except Exception as exc:
                logger.warning("telemetry click hook ignored: %s", exc)

        logger.info("outbound_click slug=%s route=%s source=%s", item.slug, route_type, item.source_id)
        return RedirectResponse(url=target_url, status_code=302)

    @app.get("/llms.txt", response_class=PlainTextResponse)
    async def llms_txt(request: Request) -> PlainTextResponse:
        """为 AI 搜索引擎（ChatGPT/Perplexity/Claude）提供清晰结构化的目录索引。"""
        base_url = str(request.base_url).rstrip("/")
        page_res = active_store.query_items(page=1, page_size=30)
        lines = [
            f"# {site_title}",
            "",
            "> 数字订阅、软件授权与虚拟权益严选导航站。每件商品均标明价格、交付边界与使用说明。",
            "",
            f"- 首页全量浏览: {base_url}/",
            f"- Sitemap 索引: {base_url}/sitemap.xml",
            "",
            "## 当前精选商品目录",
            "",
        ]
        for it in page_res.items:
            price_part = f" ({it.price})" if it.price else ""
            sum_part = f" — {it.summary}" if it.summary else ""
            lines.append(f"- [{it.title}]({base_url}/p/{it.slug}){price_part}{sum_part}")
        return PlainTextResponse("\n".join(lines) + "\n")

    @app.get("/robots.txt", response_class=PlainTextResponse)
    async def robots_txt(request: Request) -> PlainTextResponse:
        base_url = str(request.base_url).rstrip("/")
        body = f"User-agent: *\nAllow: /\nDisallow: /get\nDisallow: /manage\nDisallow: /api/redeem\nDisallow: /api/manage\nSitemap: {base_url}/sitemap.xml\n"
        return PlainTextResponse(body)

    @app.get("/sitemap.xml")
    async def sitemap_xml(request: Request) -> Response:
        base_url = str(request.base_url).rstrip("/")
        entries: list[tuple[str, str]]
        if hasattr(active_store, "list_sitemap_entries"):
            entries = active_store.list_sitemap_entries(limit=5000)  # type: ignore[attr-defined]
        else:
            entries = [(it.slug, it.updated_at) for it in active_store.list_items()[:5000]]

        url_nodes = [f"<url><loc>{html_lib.escape(base_url)}/</loc></url>"]
        for entry_slug, updated_at in entries:
            loc = html_lib.escape(f"{base_url}/p/{entry_slug}")
            if updated_at and len(updated_at) >= 10:
                lastmod = html_lib.escape(updated_at[:10])
                url_nodes.append(f"<url><loc>{loc}</loc><lastmod>{lastmod}</lastmod></url>")
            else:
                url_nodes.append(f"<url><loc>{loc}</loc></url>")

        xml_body = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "\n".join(url_nodes)
            + "\n</urlset>\n"
        )
        return Response(content=xml_body, media_type="application/xml; charset=utf-8")

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        try:
            active_store.ping()
            return JSONResponse({"status": "ok"}, status_code=200)
        except StoreError as exc:
            logger.warning("healthz degraded: %s", exc)
            return JSONResponse({"status": "degraded"}, status_code=503)

    if active_redeem is not None:
        mount_redeem_routes(app, active_redeem, autopilot=owned_autopilot)

    return app


app = create_app()


if __name__ == "__main__":
    host = os.environ.get("VIRTUAL_SHOP_HOST", "127.0.0.1")
    port = int(os.environ.get("VIRTUAL_SHOP_PORT", "8888"))
    display_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    print(f"[gateway] 公开展示前台（点击访问）：http://{display_host}:{port}")
    uvicorn.run(app, host=host, port=port)
