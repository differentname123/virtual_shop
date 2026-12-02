# -*- coding: utf-8 -*-
"""极简展示与跳转网关（默认监听 8888 端口）。"""
from __future__ import annotations

import logging
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode

import markdown
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from catalog.store import (
    ALLOWED_SORT_MODES,
    ItemStore,
    ItemStoreProtocol,
    StoreError,
)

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
    """仅放行 http(s) 与 /static/ 图片源，并自动附加懒加载属性。"""
    attrs = match.group(1)
    src_match = _SRC_ATTR_RE.search(attrs)
    if not src_match:
        return ""
    src_val = src_match.group(2).strip()
    if not src_val.lower().startswith(("http://", "https://", "/static/")):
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


def create_app(store: Optional[ItemStoreProtocol] = None) -> FastAPI:
    """创建 FastAPI 网关实例；未传 store 时自动初始化并托管 ItemStore 生命周期。"""
    owned_store: Optional[ItemStore] = None
    active_store: ItemStoreProtocol
    if store is None:
        owned_store = ItemStore()
        active_store = owned_store
    else:
        active_store = store

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            if owned_store is not None:
                owned_store.close()

    site_title = os.environ.get("VIRTUAL_SHOP_SITE_TITLE", "Virtual Shop").strip() or "Virtual Shop"

    app = FastAPI(title=site_title, lifespan=lifespan)
    if _STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))
    templates.env.globals["site_title"] = site_title
    templates.env.globals["render_markdown"] = render_safe_markdown
    templates.env.globals["cover_palette_index"] = _cover_palette_index
    templates.env.globals["build_index_url"] = build_index_url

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
        search_query = q.strip()[:100]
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

        page_title = selected_category or (f"搜索：{search_query}" if search_query else "首页")
        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context={
                "page_title": page_title,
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
        return templates.TemplateResponse(
            request=request,
            name="detail.html",
            context={
                "page_title": item.title,
                "item": item,
            },
        )

    @app.get("/go/{slug}")
    async def outbound_redirect(request: Request, slug: str) -> Response:
        item = active_store.get_by_slug(slug)
        if item is None or not item.url or not item.url.startswith(("http://", "https://")):
            return _render_error(
                request=request,
                status_code=404,
                title="链接不可用",
                message="未找到对应跳转链接，请返回列表查看。",
            )

        logger.info("outbound_click slug=%s category=%s", item.slug, item.category)
        return RedirectResponse(url=item.url, status_code=302)

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        try:
            active_store.ping()
            return JSONResponse({"status": "ok"}, status_code=200)
        except StoreError as exc:
            logger.warning("healthz degraded: %s", exc)
            return JSONResponse({"status": "degraded"}, status_code=503)

    return app


app = create_app()


if __name__ == "__main__":
    host = os.environ.get("VIRTUAL_SHOP_HOST", "0.0.0.0")
    port = int(os.environ.get("VIRTUAL_SHOP_PORT", "8888"))
    uvicorn.run(app, host=host, port=port)
