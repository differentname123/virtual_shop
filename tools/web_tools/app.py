# -*- coding: utf-8 -*-
"""可拔插网页工具独立 FastAPI Web 服务（默认 8890 端口，与主商店 gateway 完全隔离）。"""
from __future__ import annotations

import json
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import urlencode
from xml.sax.saxutils import escape as xml_escape

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from tools.web_tools.registry import ToolRegistry, resolve_group_label
from tools.web_tools.schema import ToolPlugin

_BASE_DIR = Path(__file__).resolve().parent
_TEMPLATES_DIR = _BASE_DIR / "templates"
_STATIC_DIR = _BASE_DIR / "static"
_LANG_CHOICES = frozenset({"zh", "en"})
_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def resolve_lang(request: Request, explicit_lang: str = "") -> str:
    """按 ?lang= -> Cookie wt_lang -> Accept-Language 解析当前页面语种（zh / en）。"""
    cand = (explicit_lang or "").strip().lower()
    if cand in _LANG_CHOICES:
        return cand
    cookie_lang = (request.cookies.get("wt_lang") or "").strip().lower()
    if cookie_lang in _LANG_CHOICES:
        return cookie_lang
    accept = (request.headers.get("accept-language") or "").lower()
    if accept and not accept.startswith("zh") and ("en" in accept):
        return "en"
    return "zh"


def build_tools_index_url(
    category: str = "",
    q: str = "",
    lang: str = "zh",
    group: str = "",
) -> str:
    params: list[tuple[str, str]] = []
    if group and group.strip():
        params.append(("group", group.strip()))
    if category and category.strip():
        params.append(("category", category.strip()))
    if q and q.strip():
        params.append(("q", q.strip()))
    if lang and lang in _LANG_CHOICES and lang != "zh":
        params.append(("lang", lang))
    return f"/?{urlencode(params)}" if params else "/"


def _build_lang_switch_urls(request: Request) -> tuple[str, str]:
    """保留当前查询参数（检索词、分组、分享参数等）仅切换 lang=zh / lang=en。"""
    base_params = [(k, v) for k, v in request.query_params.multi_items() if k != "lang"]
    zh_q = urlencode(base_params + [("lang", "zh")])
    en_q = urlencode(base_params + [("lang", "en")])
    path = request.url.path or "/"
    return f"{path}?{zh_q}", f"{path}?{en_q}"


def _build_json_ld(plugin: ToolPlugin, base_url: str, lang: str) -> str:
    m = plugin.manifest
    title = (m.title_en if lang == "en" and m.title_en else m.title)
    group_lbl = resolve_group_label(plugin, lang=lang)
    desc = (
        (m.seo.description_en if lang == "en" and m.seo.description_en else m.seo.description)
        or (m.summary_en if lang == "en" and m.summary_en else m.summary)
    )
    page_url = f"{base_url}/t/{m.slug}" + ("?lang=en" if lang == "en" else "")
    home_url = f"{base_url}/" + ("?lang=en" if lang == "en" else "")
    app_schema: dict[str, object] = {
        "@context": "https://schema.org",
        "@type": "SoftwareApplication",
        "name": title,
        "description": desc,
        "applicationCategory": "UtilitiesApplication",
        "operatingSystem": "Web",
        "inLanguage": "en" if lang == "en" else "zh-CN",
        "url": page_url,
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
    }
    breadcrumb_schema: dict[str, object] = {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Tools" if lang == "en" else "首页", "item": home_url},
            {"@type": "ListItem", "position": 2, "name": group_lbl, "item": f"{base_url}{build_tools_index_url('', '', lang, group_lbl)}"},
            {"@type": "ListItem", "position": 3, "name": title, "item": page_url},
        ],
    }
    graph: list[dict[str, object]] = [app_schema, breadcrumb_schema]
    if m.seo.faq:
        faq_entities = []
        for item in m.seo.faq:
            q_text = item.q_en if lang == "en" and item.q_en else item.q
            a_text = item.a_en if lang == "en" and item.a_en else item.a
            faq_entities.append(
                {
                    "@type": "Question",
                    "name": q_text,
                    "acceptedAnswer": {"@type": "Answer", "text": a_text},
                }
            )
        graph.append(
            {
                "@context": "https://schema.org",
                "@type": "FAQPage",
                "mainEntity": faq_entities,
            }
        )
    return json.dumps(graph, ensure_ascii=False)


def _build_hub_json_ld(plugins: list[ToolPlugin], base_url: str, lang: str, site_title: str) -> str:
    items = []
    suffix = "?lang=en" if lang == "en" else ""
    for idx, p in enumerate(plugins, 1):
        m = p.manifest
        items.append(
            {
                "@type": "ListItem",
                "position": idx,
                "name": m.title_en if lang == "en" and m.title_en else m.title,
                "url": f"{base_url}/t/{m.slug}{suffix}",
            }
        )
    return json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "CollectionPage",
            "name": site_title,
            "url": f"{base_url}/{suffix}",
            "inLanguage": "en" if lang == "en" else "zh-CN",
            "mainEntity": {"@type": "ItemList", "itemListElement": items},
        },
        ensure_ascii=False,
    )


def create_app(
    *,
    plugins_dir: Optional[Path | str] = None,
    zone: Optional[str] = None,
    only: Optional[Iterable[str]] = None,
    exclude: Optional[Iterable[str]] = None,
    registry: Optional[ToolRegistry] = None,
) -> FastAPI:
    """创建可拔插工具箱 FastAPI 实例；支持独立指定 plugins_dir 与合规隔离域。"""
    active_registry = registry or ToolRegistry(
        plugins_dir=plugins_dir,
        zone=zone,
        only=only,
        exclude=exclude,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        active_registry.refresh(force=True)
        yield

    site_title_zh = os.environ.get("VIRTUAL_SHOP_TOOLS_TITLE", "实用在线工具箱").strip() or "实用在线工具箱"
    site_title_en = os.environ.get("VIRTUAL_SHOP_TOOLS_TITLE_EN", "Utility Web Tools").strip() or "Utility Web Tools"

    app = FastAPI(title=site_title_zh, lifespan=lifespan)
    if _STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))
    templates.env.globals["build_tools_index_url"] = build_tools_index_url
    templates.env.globals["resolve_group_label"] = resolve_group_label

    def _base_ctx(request: Request, lang: str) -> dict[str, object]:
        lang_url_zh, lang_url_en = _build_lang_switch_urls(request)
        nav_groups = active_registry.list_grouped_plugins(lang=lang)
        total_enabled_nav = sum(len(items) for _, items in nav_groups)
        base_url = str(request.base_url).rstrip("/")
        path = request.url.path or "/"
        hreflang_zh = f"{base_url}{path}"
        hreflang_en = f"{base_url}{path}?lang=en"
        return {
            "lang": lang,
            "site_title": site_title_en if lang == "en" else site_title_zh,
            "site_title_zh": site_title_zh,
            "site_title_en": site_title_en,
            "active_zone": active_registry.zone,
            "store_url": active_registry.resolve_store_base_url(),
            "current_path": path,
            "canonical_url": hreflang_en if lang == "en" else hreflang_zh,
            "hreflang_zh": hreflang_zh,
            "hreflang_en": hreflang_en,
            "lang_url_zh": lang_url_zh,
            "lang_url_en": lang_url_en,
            "nav_groups": nav_groups,
            "total_enabled_nav": total_enabled_nav,
            "active_slug": "",
        }

    def _render_error(request: Request, status_code: int, lang: str, title: str, message: str) -> HTMLResponse:
        ctx = _base_ctx(request, lang)
        ctx.update(
            {
                "page_title": title,
                "status_code": status_code,
                "error_title": title,
                "error_message": message,
            }
        )
        return templates.TemplateResponse(request=request, name="error.html", context=ctx, status_code=status_code)

    @app.get("/", response_class=HTMLResponse)
    async def tools_index(
        request: Request,
        category: str = "",
        group: str = "",
        q: str = "",
        lang: str = "",
    ) -> HTMLResponse:
        active_lang = resolve_lang(request, lang)
        selected_cat = category.strip()
        selected_group = group.strip()
        search_q = q.strip()[:100]
        plugins = active_registry.list_plugins(
            include_disabled=False,
            category=selected_cat or None,
            group=selected_group or None,
            q=search_q or None,
            lang=active_lang,
        )
        grouped_plugins = active_registry.list_grouped_plugins(
            lang=active_lang,
            category=selected_cat or None,
            group=selected_group or None,
            q=search_q or None,
        )
        all_grouped = active_registry.list_grouped_plugins(lang=active_lang)
        group_counts = [(grp_name, len(grp_items)) for grp_name, grp_items in all_grouped]
        category_counts = active_registry.list_category_counts(lang=active_lang)
        total_enabled = sum(cnt for _, cnt in group_counts)
        is_filtered = bool(selected_cat or selected_group or search_q)

        base_url = str(request.base_url).rstrip("/")
        all_enabled = active_registry.list_plugins(include_disabled=False)
        ctx = _base_ctx(request, active_lang)
        ctx.update(
            {
                "page_title": "Free Online Utilities" if active_lang == "en" else "常用免费在线工具大全",
                "meta_description": (
                    "Free online developer and everyday tools: Unix timestamp timezone converter, 2FA authenticator, QR & WiFi code generator, Crontab parser, Regex tester, JSON formatter, Text diff, and KB image compressor."
                    if active_lang == "en"
                    else "精选高频免费在线实用工具：时间戳时区转换、2FA 验证码生成、二维码与 WiFi 生成、Crontab 解析、正则表达式测试、JSON 格式化、文本差异对比与图片精准压缩。"
                ),
                "meta_keywords": (
                    "online tools, unix timestamp converter, 2fa generator, qr code generator, crontab guru, regex tester, json formatter, compress image to kb"
                    if active_lang == "en"
                    else "在线工具箱, 时间戳转换, 时区转换, 2FA验证码, 在线二维码生成, Crontab解析, 正则测试, JSON格式化, 图片压缩到指定KB"
                ),
                "hub_json_ld": Markup(_build_hub_json_ld(all_enabled, base_url, active_lang, str(ctx["site_title"]))),
                "plugins": plugins,
                "grouped_plugins": grouped_plugins,
                "group_counts": group_counts,
                "category_counts": category_counts,
                "total_enabled": total_enabled,
                "selected_category": selected_cat,
                "selected_group": selected_group,
                "search_query": search_q,
                "is_filtered": is_filtered,
            }
        )
        return templates.TemplateResponse(request=request, name="index.html", context=ctx)

    @app.get("/t/{slug}", response_class=HTMLResponse)
    async def tool_page(request: Request, slug: str, lang: str = "") -> HTMLResponse:
        active_lang = resolve_lang(request, lang)
        plugin = active_registry.get_plugin(slug, include_disabled=False)
        if plugin is None:
            return _render_error(
                request,
                404,
                active_lang,
                "Tool Not Found" if active_lang == "en" else "工具不可用或已卸载",
                (
                    "This tool does not exist, has been disabled, or is not exposed here."
                    if active_lang == "en"
                    else "未找到该工具，可能已被管理员停用或下线。"
                ),
            )

        m = plugin.manifest
        base_url = str(request.base_url).rstrip("/")
        tool_title = m.title_en if active_lang == "en" and m.title_en else m.title
        seo_title = (
            (m.seo.title_en if active_lang == "en" and m.seo.title_en else m.seo.title)
            or tool_title
        )
        seo_desc = (
            (m.seo.description_en if active_lang == "en" and m.seo.description_en else m.seo.description)
            or (m.summary_en if active_lang == "en" and m.summary_en else m.summary)
        )
        bridge = active_registry.resolve_bridge(plugin)
        related = active_registry.list_related_plugins(plugin, limit=4)

        ctx = _base_ctx(request, active_lang)
        ctx.update(
            {
                "page_title": seo_title,
                "meta_description": seo_desc,
                "meta_keywords": ", ".join(m.seo.keywords),
                "plugin": plugin,
                "manifest": m,
                "active_slug": plugin.slug,
                "tool_layout": m.layout,
                "tool_icon": m.icon or "🧰",
                "tool_group": resolve_group_label(plugin, lang=active_lang),
                "tool_title": tool_title,
                "tool_summary": m.summary_en if active_lang == "en" and m.summary_en else m.summary,
                "tool_category": m.category_en if active_lang == "en" and m.category_en else m.category,
                "tool_tags": (m.tags_en if active_lang == "en" and m.tags_en else m.tags),
                "privacy_note": m.privacy_note_en if active_lang == "en" and m.privacy_note_en else m.privacy_note,
                "tool_view_html": Markup(plugin.read_view_html()),
                "bridge": bridge,
                "faq_items": m.seo.faq,
                "json_ld": Markup(_build_json_ld(plugin, base_url, active_lang)),
                "related_plugins": related,
            }
        )
        return templates.TemplateResponse(request=request, name="tool.html", context=ctx)

    @app.get("/t/{slug}/assets/{asset_path:path}")
    async def plugin_asset(slug: str, asset_path: str) -> Response:
        """安全分发启用工具插件私有 assets/ 资源；已停用或越界路径均拒绝。"""
        plugin = active_registry.get_plugin(slug, include_disabled=False)
        if plugin is None or plugin.assets_dir is None:
            return JSONResponse({"detail": "Not Found"}, status_code=404)

        parts = [p for p in asset_path.split("/") if p]
        if not parts or any(not _SAFE_SEGMENT_RE.match(seg) or seg in (".", "..") for seg in parts):
            return JSONResponse({"detail": "Not Found"}, status_code=404)

        base_assets = plugin.assets_dir.resolve()
        candidate = (base_assets / Path(*parts)).resolve()
        if not candidate.is_relative_to(base_assets) or not candidate.is_file():
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        return FileResponse(str(candidate))

    @app.get("/api/tools")
    async def api_tools_list(include_disabled: bool = False) -> JSONResponse:
        plugins = active_registry.list_plugins(include_disabled=include_disabled)
        items = []
        for p in plugins:
            m = p.manifest
            items.append(
                {
                    "slug": m.slug,
                    "title": m.title,
                    "title_en": m.title_en,
                    "summary": m.summary,
                    "summary_en": m.summary_en,
                    "category": m.category,
                    "category_en": m.category_en,
                    "compliance_zone": m.compliance_zone,
                    "enabled": active_registry.is_enabled(p),
                    "url": f"/t/{m.slug}",
                }
            )
        return JSONResponse(
            {
                "zone": active_registry.zone,
                "count": len(items),
                "tools": items,
                "load_errors": active_registry.load_errors,
            }
        )

    @app.get("/sitemap.xml")
    async def sitemap_xml(request: Request) -> Response:
        base_url = str(request.base_url).rstrip("/")
        entries: list[tuple[str, str, str, str]] = [
            (f"{base_url}/", f"{base_url}/", f"{base_url}/?lang=en", "1.0"),
            (f"{base_url}/?lang=en", f"{base_url}/", f"{base_url}/?lang=en", "1.0"),
        ]
        for plugin in active_registry.list_plugins(include_disabled=False):
            zh_u = f"{base_url}/t/{plugin.slug}"
            en_u = f"{base_url}/t/{plugin.slug}?lang=en"
            entries.append((zh_u, zh_u, en_u, "0.8"))
            entries.append((en_u, zh_u, en_u, "0.8"))

        url_blocks = []
        for loc, zh_alt, en_alt, prio in entries:
            url_blocks.append(
                "  <url>\n"
                f"    <loc>{xml_escape(loc)}</loc>\n"
                f'    <xhtml:link rel="alternate" hreflang="zh-CN" href="{xml_escape(zh_alt)}" />\n'
                f'    <xhtml:link rel="alternate" hreflang="en" href="{xml_escape(en_alt)}" />\n'
                f"    <changefreq>weekly</changefreq>\n"
                f"    <priority>{prio}</priority>\n"
                "  </url>"
            )
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
            'xmlns:xhtml="http://www.w3.org/1999/xhtml">\n'
            + "\n".join(url_blocks)
            + "\n</urlset>\n"
        )
        return Response(content=xml, media_type="application/xml")

    @app.get("/llms.txt")
    async def llms_txt(request: Request) -> Response:
        """供搜索引擎与 AI 收录目录自动抓取的工具清单索引。"""
        base_url = str(request.base_url).rstrip("/")
        lines = [f"# {site_title_en} / {site_title_zh}", "", "## Tools", ""]
        for plugin in active_registry.list_plugins(include_disabled=False):
            m = plugin.manifest
            title = m.title_en or m.title
            desc = m.summary_en or m.summary
            lines.append(f"- [{title} ({m.title})]({base_url}/t/{m.slug}): {desc}")
        return Response(content="\n".join(lines) + "\n", media_type="text/plain; charset=utf-8")

    @app.get("/robots.txt")
    async def robots_txt(request: Request) -> Response:
        base_url = str(request.base_url).rstrip("/")
        body = f"User-agent: *\nAllow: /\nSitemap: {base_url}/sitemap.xml\n"
        return Response(content=body, media_type="text/plain")

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        plugins = active_registry.list_plugins(include_disabled=False)
        return JSONResponse(
            {
                "status": "ok",
                "zone": active_registry.zone,
                "enabled_tools": len(plugins),
                "load_errors": len(active_registry.load_errors),
            }
        )

    return app


app = create_app()


if __name__ == "__main__":
    host = os.environ.get("VIRTUAL_SHOP_TOOLS_HOST", "0.0.0.0")
    port = int(os.environ.get("VIRTUAL_SHOP_TOOLS_PORT", "8890"))
    uvicorn.run(app, host=host, port=port)
