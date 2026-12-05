# -*- coding: utf-8 -*-
"""可拔插网页工具独立 FastAPI Web 服务（默认 8890 端口，与主商店 gateway 完全隔离）。"""
from __future__ import annotations

import json
import os
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import urlencode
from xml.sax.saxutils import escape as xml_escape

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape

from core.config_loader import get_config
from core.search_utils import MAX_SEARCH_QUERY_LEN
from tools.web_tools.registry import ToolRegistry, resolve_group_label
from tools.web_tools.schema import ToolPlugin, is_safe_href

_BASE_DIR = Path(__file__).resolve().parent
_TEMPLATES_DIR = _BASE_DIR / "templates"
_STATIC_DIR = _BASE_DIR / "static"
_LANG_CHOICES = frozenset({"zh", "en"})
_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9.-]+(?::\d{1,5})?$")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_INLINE_CODE_RE = re.compile(r"`([^`]+)`")


def format_inline_code(text: str) -> Markup:
    """将反引号 `code` 片段安全渲染为行内 <code>（先整体转义，回调替换防反斜杠转义误差）。"""
    escaped = str(escape(text or ""))
    rendered = _INLINE_CODE_RE.sub(lambda m: f"<code>{m.group(1)}</code>", escaped)
    return Markup(rendered)


def resolve_lang(request: Request, explicit_lang: str = "", *, path_lang: str = "") -> str:
    """按路径语种(/en) -> ?lang= -> Cookie wt_lang 解析页面语种；不因 Accept-Language 偷改规范 URL 语种。"""
    if path_lang in _LANG_CHOICES:
        return path_lang
    cand = (explicit_lang or "").strip().lower()
    if cand in _LANG_CHOICES:
        return cand
    cookie_lang = (request.cookies.get("wt_lang") or "").strip().lower()
    if cookie_lang in _LANG_CHOICES:
        return cookie_lang
    return "zh"


def _resolve_base_url(request: Request, registry: ToolRegistry) -> str:
    """解析公开规范域名：显式配置 > 反向代理头 > request.base_url。"""
    configured = registry.resolve_public_base_url()
    if configured:
        return configured
    fwd_host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
    if fwd_host and _SAFE_HOST_RE.match(fwd_host):
        fwd_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        proto = fwd_proto if fwd_proto in ("http", "https") else request.url.scheme
        return f"{proto}://{fwd_host}"
    return str(request.base_url).rstrip("/")


def _resolve_site_verifications() -> dict[str, str]:
    """读取可选搜索引擎站长验证码（环境变量优先于 config.local.json）。"""
    wt_cfg = get_config("web_tools", {})
    cfg_ver = wt_cfg.get("site_verification", {}) if isinstance(wt_cfg, dict) else {}
    if not isinstance(cfg_ver, dict):
        cfg_ver = {}
    return {
        "google": (os.environ.get("VIRTUAL_SHOP_GOOGLE_VERIFY") or str(cfg_ver.get("google") or "")).strip(),
        "baidu": (os.environ.get("VIRTUAL_SHOP_BAIDU_VERIFY") or str(cfg_ver.get("baidu") or "")).strip(),
        "bing": (os.environ.get("VIRTUAL_SHOP_BING_VERIFY") or str(cfg_ver.get("bing") or "")).strip(),
    }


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
    base = "/en" if lang == "en" else "/"
    return f"{base}?{urlencode(params)}" if params else base


def _clean_zh_path(raw_path: str) -> str:
    path = raw_path or "/"
    if path == "/en" or path == "/en/":
        return "/"
    if path.startswith("/en/"):
        return path[3:]
    return path


def _build_lang_switch_urls(request: Request) -> tuple[str, str]:
    """保留当前查询参数（检索词、分组、分享参数等）生成中英切换链接。"""
    base_params = [(k, v) for k, v in request.query_params.multi_items() if k != "lang"]
    path = request.url.path or "/"
    if path == "/en" or path == "/en/" or path.startswith("/en/"):
        zh_path = _clean_zh_path(path)
        en_path = path
        zh_q = urlencode(base_params)
        en_q = urlencode(base_params)
        return (
            f"{zh_path}?{zh_q}" if zh_q else zh_path,
            f"{en_path}?{en_q}" if en_q else en_path,
        )
    zh_q = urlencode(base_params + [("lang", "zh")])
    en_q = urlencode(base_params + [("lang", "en")])
    return f"{path}?{zh_q}", f"{path}?{en_q}"


def _build_json_ld(plugin: ToolPlugin, base_url: str, lang: str) -> str:
    m = plugin.manifest
    title = (m.title_en if lang == "en" and m.title_en else m.title)
    group_lbl = resolve_group_label(plugin, lang=lang)
    desc = (
        (m.seo.description_en if lang == "en" and m.seo.description_en else m.seo.description)
        or (m.summary_en if lang == "en" and m.summary_en else m.summary)
    )
    features = m.tags_en if lang == "en" and m.tags_en else m.tags
    page_url = f"{base_url}{'/en' if lang == 'en' else ''}/t/{m.slug}"
    home_url = f"{base_url}{'/en' if lang == 'en' else '/'}"
    app_schema: dict[str, object] = {
        "@context": "https://schema.org",
        "@type": "SoftwareApplication",
        "name": title,
        "description": desc,
        "applicationCategory": "UtilitiesApplication",
        "operatingSystem": "Web",
        "browserRequirements": "Requires JavaScript. Runs locally in browser.",
        "isAccessibleForFree": True,
        "inLanguage": "en" if lang == "en" else "zh-CN",
        "url": page_url,
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
    }
    if features:
        app_schema["featureList"] = features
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
    prefix = "/en" if lang == "en" else ""
    for idx, p in enumerate(plugins, 1):
        m = p.manifest
        items.append(
            {
                "@type": "ListItem",
                "position": idx,
                "name": m.title_en if lang == "en" and m.title_en else m.title,
                "url": f"{base_url}{prefix}/t/{m.slug}",
            }
        )
    return json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "CollectionPage",
            "name": site_title,
            "url": f"{base_url}{'/en' if lang == 'en' else '/'}",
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
    templates.env.filters["inline_code"] = format_inline_code

    def _base_ctx(request: Request, lang: str) -> dict[str, object]:
        lang_url_zh, lang_url_en = _build_lang_switch_urls(request)
        nav_groups = active_registry.list_grouped_plugins(lang=lang)
        total_enabled_nav = sum(len(items) for _, items in nav_groups)
        base_url = _resolve_base_url(request, active_registry)
        path = request.url.path or "/"
        zh_clean = _clean_zh_path(path)
        en_clean = "/en" if zh_clean == "/" else f"/en{zh_clean}"
        hreflang_zh = f"{base_url}{zh_clean}"
        hreflang_en = f"{base_url}{en_clean}"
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
            "robots_meta": "index, follow",
            "site_verifications": _resolve_site_verifications(),
            "nav_groups": nav_groups,
            "total_enabled_nav": total_enabled_nav,
            "active_slug": "",
        }

    def _render_error(request: Request, status_code: int, lang: str, title: str, message: str) -> HTMLResponse:
        ctx = _base_ctx(request, lang)
        ctx.update(
            {
                "page_title": title,
                "robots_meta": "noindex, nofollow",
                "status_code": status_code,
                "error_title": title,
                "error_message": message,
            }
        )
        return templates.TemplateResponse(request=request, name="error.html", context=ctx, status_code=status_code)

    async def _render_index(
        request: Request,
        *,
        category: str = "",
        group: str = "",
        q: str = "",
        lang: str = "",
        path_lang: str = "",
    ) -> HTMLResponse:
        active_lang = resolve_lang(request, lang, path_lang=path_lang)
        selected_cat = category.strip()
        selected_group = group.strip()
        search_q = q.strip()[:MAX_SEARCH_QUERY_LEN]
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

        base_url = _resolve_base_url(request, active_registry)
        all_enabled = active_registry.list_plugins(include_disabled=False)
        ctx = _base_ctx(request, active_lang)
        ctx.update(
            {
                "page_title": (
                    "Free Online Developer & Utility Tools"
                    if active_lang == "en"
                    else "免费在线效率工具箱 · 时间戳 / JSON / 2FA / 压图"
                ),
                "robots_meta": "noindex, follow" if is_filtered else "index, follow",
                "meta_description": (
                    "Free, fast client-side tools: Unix timestamp & timezone converter, 2FA TOTP authenticator, QR & WiFi generator, Crontab parser, Regex tester, JSON formatter, Text diff, and exact KB image compressor."
                    if active_lang == "en"
                    else "免登录纯本地运行的免费在线工具箱：Unix 时间戳与全球时区转换、Crontab 解析、正则测试、JSON 格式化、文本对比、二维码与 WiFi 生成、图片精准压缩到指定 KB。"
                ),
                "meta_keywords": (
                    "online tools, unix timestamp converter, qr code generator, crontab parser, regex tester, json formatter, compress image to kb"
                    if active_lang == "en"
                    else "在线工具箱, 时间戳转换, Crontab解析, 正则测试, JSON格式化, 二维码生成, 图片压缩到指定KB"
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

    @app.get("/", response_class=HTMLResponse)
    async def tools_index(
        request: Request,
        category: str = "",
        group: str = "",
        q: str = "",
        lang: str = "",
    ) -> HTMLResponse:
        return await _render_index(request, category=category, group=group, q=q, lang=lang)

    @app.get("/en", response_class=HTMLResponse)
    async def tools_index_en(
        request: Request,
        category: str = "",
        group: str = "",
        q: str = "",
    ) -> HTMLResponse:
        return await _render_index(request, category=category, group=group, q=q, path_lang="en")

    async def _render_tool(request: Request, slug: str, *, lang: str = "", path_lang: str = "") -> HTMLResponse:
        active_lang = resolve_lang(request, lang, path_lang=path_lang)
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
        base_url = _resolve_base_url(request, active_registry)
        tool_title = m.title_en if active_lang == "en" and m.title_en else m.title
        seo_title = (
            (m.seo.title_en if active_lang == "en" and m.seo.title_en else m.seo.title)
            or tool_title
        )
        seo_desc = (
            (m.seo.description_en if active_lang == "en" and m.seo.description_en else m.seo.description)
            or (m.summary_en if active_lang == "en" and m.summary_en else m.summary)
        )
        if active_lang == "en":
            kw_list = m.seo.keywords_en or [k for k in m.seo.keywords if not _CJK_RE.search(k)]
        else:
            kw_list = m.seo.keywords
        bridge = active_registry.resolve_bridge(plugin)
        related = active_registry.list_related_plugins(plugin, limit=4)

        ctx = _base_ctx(request, active_lang)
        ctx.update(
            {
                "page_title": seo_title,
                "meta_description": seo_desc,
                "meta_keywords": ", ".join(kw_list),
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
                "guide_blocks": m.seo.guides,
                "json_ld": Markup(_build_json_ld(plugin, base_url, active_lang)),
                "related_plugins": related,
            }
        )
        return templates.TemplateResponse(request=request, name="tool.html", context=ctx)

    @app.get("/t/{slug}", response_class=HTMLResponse)
    async def tool_page(request: Request, slug: str, lang: str = "") -> HTMLResponse:
        return await _render_tool(request, slug, lang=lang)

    @app.get("/en/t/{slug}", response_class=HTMLResponse)
    async def tool_page_en(request: Request, slug: str) -> HTMLResponse:
        return await _render_tool(request, slug, path_lang="en")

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
        base_url = _resolve_base_url(request, active_registry)
        enabled_plugins = active_registry.list_plugins(include_disabled=False)
        hub_lastmod = max((p.lastmod_date() for p in enabled_plugins), default="")
        entries: list[tuple[str, str, str, str, str]] = [
            (f"{base_url}/", f"{base_url}/", f"{base_url}/en", "1.0", hub_lastmod),
            (f"{base_url}/en", f"{base_url}/", f"{base_url}/en", "1.0", hub_lastmod),
        ]
        for plugin in enabled_plugins:
            zh_u = f"{base_url}/t/{plugin.slug}"
            en_u = f"{base_url}/en/t/{plugin.slug}"
            lmod = plugin.lastmod_date()
            entries.append((zh_u, zh_u, en_u, "0.8", lmod))
            entries.append((en_u, zh_u, en_u, "0.8", lmod))

        url_blocks = []
        for loc, zh_alt, en_alt, prio, lmod in entries:
            lmod_xml = f"    <lastmod>{xml_escape(lmod)}</lastmod>\n" if lmod else ""
            url_blocks.append(
                "  <url>\n"
                f"    <loc>{xml_escape(loc)}</loc>\n"
                f"{lmod_xml}"
                f'    <xhtml:link rel="alternate" hreflang="zh-CN" href="{xml_escape(zh_alt)}" />\n'
                f'    <xhtml:link rel="alternate" hreflang="en" href="{xml_escape(en_alt)}" />\n'
                f'    <xhtml:link rel="alternate" hreflang="x-default" href="{xml_escape(en_alt)}" />\n'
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
        base_url = _resolve_base_url(request, active_registry)
        lines = [
            f"# {site_title_en} / {site_title_zh}",
            "",
            "Free, zero-login, client-side online utility tools.",
            "",
            "## Tools (English / 中文)",
            "",
        ]
        for plugin in active_registry.list_plugins(include_disabled=False):
            m = plugin.manifest
            title_en = m.title_en or m.title
            desc_en = m.summary_en or m.summary
            lines.append(f"- [{title_en}]({base_url}/en/t/{m.slug}) | [{m.title}]({base_url}/t/{m.slug}): {desc_en}")
        return Response(content="\n".join(lines) + "\n", media_type="text/plain; charset=utf-8")

    @app.get("/robots.txt")
    async def robots_txt(request: Request) -> Response:
        base_url = _resolve_base_url(request, active_registry)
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
    host = os.environ.get("VIRTUAL_SHOP_TOOLS_HOST", "127.0.0.1")
    port = int(os.environ.get("VIRTUAL_SHOP_TOOLS_PORT", "8890"))
    display_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    print(f"[web_tools] 网页工具箱（点击访问）：http://{display_host}:{port}")
    uvicorn.run(app, host=host, port=port)
