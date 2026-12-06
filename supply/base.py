# -*- coding: utf-8 -*-
"""Layer 1 适配器抽象基类与通用文本/价格/稳定标识清洗工具（单一真源）。"""
from __future__ import annotations

import hashlib
import re
import warnings
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup, NavigableString, Tag

try:
    from bs4 import XMLParsedAsHTMLWarning
except ImportError:  # pragma: no cover
    XMLParsedAsHTMLWarning = None  # type: ignore[assignment,misc]

from supply.http_client import HttpResponse, SupplyHttpClient
from supply.origin import resolve_offer_origin
from supply.schema import FetchStatus, SourceFetchResult, SourceMeta, SupplyOffer

_WS_RE = re.compile(r"\s+")
_TEMPLATE_EXPR_RE = re.compile(r"\{\{[^{}]*\}\}")
_BLANK_LINES_RE = re.compile(r"\n{3,}")
_NUM_GROUP_PAT = r"[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?|[0-9]+(?:[.,][0-9]+)?"
_CURRENCY_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(rf"(?:¥|￥|RMB|CNY)\s*({_NUM_GROUP_PAT})", re.I), "CNY"),
    (re.compile(rf"({_NUM_GROUP_PAT})\s*(?:元|块|人民币)", re.I), "CNY"),
    (re.compile(rf"(?:US\$|\$|USD)\s*({_NUM_GROUP_PAT})", re.I), "USD"),
    (re.compile(rf"({_NUM_GROUP_PAT})\s*(?:US\$|\$|USD)(?![A-Za-z])", re.I), "USD"),
    (re.compile(rf"(?:€|EUR)\s*({_NUM_GROUP_PAT})", re.I), "EUR"),
    (re.compile(rf"({_NUM_GROUP_PAT})\s*(?:€|EUR)(?![A-Za-z])", re.I), "EUR"),
    (re.compile(rf"(?:£|GBP)\s*({_NUM_GROUP_PAT})", re.I), "GBP"),
    (re.compile(rf"({_NUM_GROUP_PAT})\s*(?:£|GBP)(?![A-Za-z])", re.I), "GBP"),
    (re.compile(rf"(?:₽|RUB)\s*({_NUM_GROUP_PAT})", re.I), "RUB"),
    (re.compile(rf"({_NUM_GROUP_PAT})\s*(?:₽|RUB|руб)", re.I), "RUB"),
]


def _normalize_numeric_token(raw_num: str) -> str:
    """规范化数字串：安全区分欧洲小数逗号(0,139 / 7,25 / 63,72)与千分位逗号(1,200)。"""
    s = str(raw_num or "").strip().replace(" ", "")
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            return s.replace(".", "").replace(",", ".")
        return s.replace(",", "")
    if "," in s:
        # 例: 0,139 / 7,25 / 12,5 / 120,50 -> 欧洲小数；1,200 / 12,500 -> 千分位
        if re.fullmatch(r"0,[0-9]+", s) or re.fullmatch(r"[0-9]+,[0-9]{1,2}", s):
            return s.replace(",", ".")
        return s.replace(",", "")
    return s


def utc_now_iso() -> str:
    """生成统一 ISO-8601 UTC 时间戳。"""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def clean_text(text: Any, *, max_len: int = 0) -> str:
    """压缩空白并清理不可见控制字符。"""
    if text is None:
        return ""
    cleaned = _WS_RE.sub(" ", str(text).replace("\u200b", "").replace("\xa0", " ")).strip()
    if max_len > 0 and len(cleaned) > max_len:
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def stable_id(*parts: Any) -> str:
    """当上游缺失原生 ID 时，基于关键字段生成确定性 16 位哈希标识。"""
    joined = "|".join("" if p is None else str(p).strip() for p in parts)
    return hashlib.sha1(joined.encode("utf-8")).hexdigest()[:16]


def parse_price_and_currency(
    raw: Any,
    *,
    default_currency: str = "",
    allow_bare_number: bool = False,
) -> tuple[Optional[float], Optional[float], str, str]:
    """
    从原始价格文本或数字解析 (price, price_max, currency, price_text)。
    仅基于明确出现的数字与币种符号解析；缺失时返回 (None, None, "", "")。
    """
    if raw is None:
        return (None, None, "", "")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        return (val, None, default_currency, str(raw))

    text = clean_text(raw)
    if not text:
        return (None, None, "", "")

    if text in ("免费", "Free", "free", "0", "0.0", "0.00"):
        return (0.0, None, default_currency or ("CNY" if text == "免费" else "USD"), text)

    # 先识别区间价格，例如 ¥10 - ¥50 或 $5-$20
    range_match = re.search(
        r"(¥|￥|RMB|CNY|US\$|\$|USD|€|EUR|£|GBP|₽|RUB)\s*([0-9]+(?:\.[0-9]+)?)\s*[-~至到]\s*(?:¥|￥|RMB|CNY|US\$|\$|USD|€|EUR|£|GBP|₽|RUB)?\s*([0-9]+(?:\.[0-9]+)?)",
        text,
        re.I,
    )
    if range_match:
        sym = (range_match.group(1) or "").upper()
        currency = _symbol_to_currency(sym) or default_currency
        p1 = float(range_match.group(2))
        p2 = float(range_match.group(3))
        low, high = (min(p1, p2), max(p1, p2))
        return (low, high if high > low else None, currency, clean_text(range_match.group(0)))

    for pattern, currency in _CURRENCY_PATTERNS:
        m = pattern.search(text)
        if m:
            return (float(_normalize_numeric_token(m.group(1))), None, currency, clean_text(m.group(0)))

    if allow_bare_number and default_currency:
        bare_range = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*[-~至到]\s*([0-9]+(?:\.[0-9]+)?)", text.replace(",", ""))
        if bare_range:
            p1, p2 = float(bare_range.group(1)), float(bare_range.group(2))
            low, high = (min(p1, p2), max(p1, p2))
            return (low, high if high > low else None, default_currency, clean_text(bare_range.group(0)))
        num_match = re.search(r"([0-9]+(?:\.[0-9]+)?)", text.replace(",", ""))
        if num_match:
            return (float(num_match.group(1)), None, default_currency, clean_text(num_match.group(0)))

    # 未识别到任何有效价格时严禁把整段原始文本塞进 price_text
    return (None, None, "", "")


def _symbol_to_currency(sym: str) -> str:
    s = sym.upper()
    if s in ("¥", "￥", "RMB", "CNY"):
        return "CNY"
    if s in ("$", "US$", "USD"):
        return "USD"
    if s in ("€", "EUR"):
        return "EUR"
    if s in ("£", "GBP"):
        return "GBP"
    if s in ("₽", "RUB"):
        return "RUB"
    return ""


CANONICAL_DELIVERY_MODES = frozenset({
    "auto_api",
    "auto_card",
    "cps_redirect",
    "api_relay",
    "api_call",
    "manual",
    "digital_download",
})

_DELIVERY_MODE_ALIASES: dict[str, str] = {
    "auto": "auto_card",
    "auto_delivery": "auto_card",
    "cdk": "auto_card",
    "卡密": "auto_card",
    "自动发卡": "auto_card",
    "成品": "auto_card",
    "成品号": "auto_card",
    "代充": "manual",
    "人工": "manual",
    "拼车": "manual",
    "车位": "manual",
    "车位 / 拼车": "manual",
    "cps": "cps_redirect",
    "affiliate": "cps_redirect",
    "download": "digital_download",
}


def normalize_delivery_mode(raw: Any, *, default: str = "") -> str:
    """将各上游非标交付标识归一化为封闭枚举值（单一真源）。"""
    text = clean_text(raw).lower()
    if not text:
        return default
    if text in CANONICAL_DELIVERY_MODES:
        return text
    if text in _DELIVERY_MODE_ALIASES:
        return _DELIVERY_MODE_ALIASES[text]
    if any(k in text for k in ("卡密", "成品", "cdk", "自动发")):
        return "auto_card"
    if any(k in text for k in ("代充", "拼车", "车位", "人工", "代过")):
        return "manual"
    if "api" in text:
        return "auto_api"
    return default


def infer_digital_category(text: str, *, default: str = "digital_goods") -> str:
    """基于词边界将 AI/流媒体/账号/软件/API 文本统一映射到标准分类（SSOT）。"""
    low = (text or "").lower()
    if any(
        k in low
        for k in (
            "gpt",
            "claude",
            "gemini",
            "grok",
            "cursor",
            "poe",
            "midjourney",
            "sora",
            "antigravity",
            "perplexity",
            "codex",
            "copilot",
            "windsurf",
            "suno",
            "runway",
        )
    ) or re.search(r"(?<![a-z])ai(?![a-z])", low):
        if re.search(r"(?<![a-z])(api|token|tokens|llm)(?![a-z])", low) or any(k in low for k in ("中转", "额度")):
            return "ai_api"
        return "ai_subscription"
    if any(k in low for k in ("netflix", "奈飞", "spotify", "youtube", "disney", "hbo", "capcut", "剪映", "twitch", "tidal")):
        return "streaming_shared"
    if any(k in low for k in ("windows", "office", "adobe", "vpn", "adguard", "jetbrains", "setapp", "notion", "software")):
        return "software"
    if any(k in low for k in ("apple", "gmail", "google", "outlook", "hotmail", "twitter", "facebook", "telegram", "discord", "账号", "邮箱")) or re.search(
        r"(?<![a-z])id(?![a-z])", low
    ):
        return "account_goods"
    if "会员" in low:
        return "streaming_shared"
    return default


def _resolve_abs_url(raw: str, base_url: str) -> str:
    val = (raw or "").strip()
    if not val or val.startswith(("#", "javascript:", "data:", "mailto:", "tel:")):
        return ""
    if val.startswith("//"):
        val = "https:" + val
    elif base_url and not val.startswith(("http://", "https://")):
        val = urljoin(base_url, val)
    return val if val.startswith(("http://", "https://")) else ""


def _pick_html_parser() -> str:
    """优先使用 lxml；运行环境缺少 lxml 扩展时自动退化为标准库 html.parser。"""
    try:
        BeautifulSoup("", "lxml")
        return "lxml"
    except Exception:
        return "html.parser"


_HTML_PARSER: str = _pick_html_parser()


def parse_html_soup(raw_html: Any) -> BeautifulSoup:
    """统一 HTML 解析入口（SSOT：避免各处硬编码 "lxml" 在缺依赖环境直接崩溃）。"""
    with warnings.catch_warnings():
        if XMLParsedAsHTMLWarning is not None:
            warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
        return BeautifulSoup("" if raw_html is None else str(raw_html), _HTML_PARSER)


def html_to_markdown(
    html: str,
    *,
    base_url: str = "",
    max_len: int = 12000,
    max_images: int = 6,
) -> str:
    """将上游富文本 HTML 安全保真地转换为干净的 Markdown（SSOT 复用，保留段落/列表/表格/链接/图片）。"""
    if not html or not str(html).strip():
        return ""

    raw_html = _TEMPLATE_EXPR_RE.sub("", str(html))
    soup = parse_html_soup(raw_html)
    for tag_name in ("script", "style", "noscript", "iframe", "svg", "form", "button", "input", "select", "textarea"):
        for el in soup.find_all(tag_name):
            el.decompose()

    img_counter = 0

    def _render_table(table_tag: Tag) -> str:
        rows_data: list[list[str]] = []
        for tr in table_tag.find_all("tr"):
            cells = tr.find_all(["th", "td"], recursive=False)
            if not cells:
                cells = tr.find_all(["th", "td"])
            if not cells:
                continue
            row = [
                _WS_RE.sub(" ", c.get_text(" ", strip=True).replace("|", "\\|")).strip()
                for c in cells
            ]
            if any(row):
                rows_data.append(row)
        if not rows_data:
            return ""
        col_count = max(len(r) for r in rows_data)
        if col_count == 0 or col_count > 8:
            return "\n".join(" | ".join(c for c in r if c) for r in rows_data)
        padded = [r + [""] * (col_count - len(r)) for r in rows_data]
        header = padded[0]
        body = padded[1:]
        lines = [
            "| " + " | ".join(header) + " |",
            "| " + " | ".join("---" for _ in range(col_count)) + " |",
        ]
        for r in body:
            lines.append("| " + " | ".join(r) + " |")
        return "\n\n" + "\n".join(lines) + "\n\n"

    def _render_node(node: Any, list_depth: int = 0) -> str:
        nonlocal img_counter
        if isinstance(node, NavigableString):
            return _WS_RE.sub(" ", str(node).replace("\u200b", "").replace("\xa0", " "))
        if not isinstance(node, Tag):
            return ""

        name = (node.name or "").lower()
        if name == "br":
            return "\n"
        if name == "hr":
            return "\n\n---\n\n"
        if name == "table":
            return _render_table(node)
        if name == "img":
            if img_counter >= max_images:
                return ""
            src = str(node.get("src") or node.get("data-src") or node.get("data-original") or "").strip()
            abs_src = _resolve_abs_url(src, base_url)
            if not abs_src or abs_src.lower().endswith(".ico"):
                return ""
            img_counter += 1
            alt = clean_text(node.get("alt") or "商品配图", max_len=60).replace("[", "").replace("]", "")
            return f"\n\n![{alt}]({abs_src})\n\n"
        if name == "a":
            href = _resolve_abs_url(str(node.get("href") or ""), base_url)
            inner = "".join(_render_node(ch, list_depth) for ch in node.children).strip()
            if href and inner and not inner.startswith("!["):
                return f"[{inner}]({href})"
            return inner or href
        if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            txt = clean_text("".join(_render_node(ch, list_depth) for ch in node.children))
            return f"\n\n#### {txt}\n\n" if txt else ""
        if name in ("blockquote", "attention", "delivery"):
            inner = "".join(_render_node(ch, list_depth) for ch in node.children).strip()
            lines = [ln.strip() for ln in inner.splitlines() if ln.strip()]
            if not lines:
                return ""
            return "\n\n" + "\n".join(f"> {ln}" for ln in lines) + "\n\n"
        if name in ("ul", "ol"):
            ordered = name == "ol"
            items: list[str] = []
            idx = 1
            indent = "  " * list_depth
            for li in node.find_all("li", recursive=False):
                li_txt = "".join(_render_node(ch, list_depth + 1) for ch in li.children).strip()
                li_txt = _BLANK_LINES_RE.sub("\n", li_txt).strip()
                if not li_txt:
                    continue
                prefix = f"{idx}. " if ordered else "- "
                items.append(f"{indent}{prefix}{li_txt}")
                idx += 1
            return ("\n\n" + "\n".join(items) + "\n\n") if items else ""
        if name == "li":
            txt = "".join(_render_node(ch, list_depth) for ch in node.children).strip()
            return f"\n- {txt}" if txt else ""
        if name in ("strong", "b"):
            inner = "".join(_render_node(ch, list_depth) for ch in node.children).strip()
            if inner and len(inner) <= 120 and "\n" not in inner and "](" not in inner and not inner.startswith("!"):
                return f"**{inner}**"
            return inner
        if name == "code":
            inner = node.get_text("", strip=True)
            return f"`{inner}`" if inner and "\n" not in inner else inner
        if name == "pre":
            code_txt = node.get_text("\n", strip=True)
            return f"\n\n```\n{code_txt}\n```\n\n" if code_txt else ""

        content = "".join(_render_node(ch, list_depth) for ch in node.children)
        if name in ("p", "div", "section", "article", "header", "footer"):
            stripped = content.strip()
            return f"\n\n{stripped}\n\n" if stripped else ""
        return content

    root = soup.body or soup
    rendered = _render_node(root)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in rendered.splitlines()]
    cleaned = _BLANK_LINES_RE.sub("\n\n", "\n".join(lines)).strip()
    if max_len > 0 and len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 2].rstrip() + "\n…"
    return cleaned


def format_kv_markdown(heading: str, pairs: list[tuple[str, Any]]) -> str:
    """将结构化键值对列表格式化为简洁的 Markdown 列表区块（自动跳过空值）。"""
    rows: list[str] = []
    for label, val in pairs:
        if val is None or val == "" or val == []:
            continue
        if isinstance(val, bool):
            val_str = "是" if val else "否"
        elif isinstance(val, (list, tuple)):
            items = [clean_text(v) for v in val if v is not None and str(v).strip()]
            if not items:
                continue
            val_str = "、".join(items[:20]) + ("…" if len(items) > 20 else "")
        else:
            val_str = clean_text(val)
        if val_str:
            rows.append(f"- **{label}**：{val_str}")
    if not rows:
        return ""
    prefix = f"#### {heading}\n" if heading else ""
    return prefix + "\n".join(rows)


class BaseSourceAdapter(ABC):
    """所有上游数据源适配器的统一抽象基类。"""

    meta: SourceMeta
    default_origin_platform: str = ""

    @abstractmethod
    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        """执行单源抓取或受控状态探测，并返回规范化结果。"""

    def make_offer(
        self,
        *,
        external_id: str,
        title: str,
        fetched_at: Optional[str] = None,
        summary: str = "",
        raw_category: str = "",
        category: str = "other",
        price: Optional[float] = None,
        price_max: Optional[float] = None,
        price_text: str = "",
        currency: str = "",
        original_price: Optional[float] = None,
        billing_cycle: str = "",
        in_stock: Optional[bool] = None,
        stock_count: Optional[int] = None,
        delivery_mode: str = "",
        url: str = "",
        cover: str = "",
        shop_name: str = "",
        warranty: str = "",
        detail_markdown: str = "",
        tags: Optional[list[str]] = None,
        specs: Optional[dict[str, Any]] = None,
        source_updated_at: str = "",
        origin_platform: str = "",
        origin_domain: str = "",
    ) -> SupplyOffer:
        """构造自动补齐 source_id / monetization_mode / compliance_zone / origin_platform / fetched_at 的标准条目。"""
        clean_url = (url or "").strip()
        if clean_url and not clean_url.startswith(("http://", "https://")):
            clean_url = ""
        clean_cover = (cover or "").strip()
        if clean_cover and clean_cover.startswith("//"):
            clean_cover = "https:" + clean_cover
        resolved_plat, resolved_dom = resolve_offer_origin(
            source_id=self.meta.source_id,
            url=clean_url,
            specs=specs,
            default_origin_platform=(origin_platform or self.default_origin_platform),
        )
        return SupplyOffer(
            source_id=self.meta.source_id,
            external_id=str(external_id).strip(),
            title=clean_text(title, max_len=240),
            fetched_at=fetched_at or utc_now_iso(),
            summary=clean_text(summary, max_len=400),
            raw_category=clean_text(raw_category, max_len=80),
            category=category,
            price=price,
            price_max=price_max,
            price_text=clean_text(price_text, max_len=80),
            currency=currency,
            original_price=original_price,
            billing_cycle=clean_text(billing_cycle, max_len=40),
            in_stock=in_stock,
            stock_count=stock_count,
            delivery_mode=normalize_delivery_mode(delivery_mode),
            monetization_mode=self.meta.monetization_mode,
            compliance_zone=self.meta.compliance_zone,
            url=clean_url,
            cover=clean_cover,
            shop_name=clean_text(shop_name, max_len=120),
            warranty=clean_text(warranty, max_len=120),
            detail_markdown=str(detail_markdown or "").strip(),
            tags=list(tags or []),
            specs=dict(specs or {}),
            source_updated_at=clean_text(source_updated_at, max_len=60),
            origin_platform=resolved_plat,
            origin_domain=(origin_domain or resolved_dom),
            active=True,
        )

    def make_result(
        self,
        *,
        status: FetchStatus,
        offers: Optional[list[SupplyOffer]] = None,
        is_complete_snapshot: bool = False,
        method: str = "",
        used_proxy: bool = False,
        http_status: Optional[int] = None,
        duration_ms: int = 0,
        blocker_type: str = "",
        blocker_detail: str = "",
        requirements_to_unblock: str = "",
        data_quality_notes: str = "",
        fetched_at: Optional[str] = None,
    ) -> SourceFetchResult:
        return SourceFetchResult(
            meta=self.meta,
            status=status,
            offers=list(offers or []),
            is_complete_snapshot=is_complete_snapshot,
            method=method,
            used_proxy=used_proxy,
            http_status=http_status,
            duration_ms=duration_ms,
            blocker_type=blocker_type,
            blocker_detail=blocker_detail,
            requirements_to_unblock=requirements_to_unblock,
            data_quality_notes=data_quality_notes,
            fetched_at=fetched_at or utc_now_iso(),
        )

    def result_from_http_failure(
        self,
        resp: HttpResponse,
        *,
        requirements_to_unblock: str = "",
        method: str = "probe_only",
    ) -> SourceFetchResult:
        """将 HttpResponse 中的人机拦截 / 网络错误 / 401/403 统一转换为规范失败结果。"""
        if resp.challenge and resp.challenge.blocked:
            return self.make_result(
                status=FetchStatus.CHALLENGE_BLOCKED,
                method=method,
                used_proxy=resp.used_proxy,
                http_status=resp.status_code or None,
                blocker_type=resp.challenge.blocker_type,
                blocker_detail=resp.challenge.detail,
                requirements_to_unblock=requirements_to_unblock
                or "目标站点触发反爬/人机验证或 WAF 拦截；遵循安全规则不绕过验证码，需官方 API 合作、授权账号或人工在正常浏览器查看。",
            )
        if resp.error:
            if resp.error_type == "auth_redirect":
                return self.make_result(
                    status=FetchStatus.AUTH_REQUIRED,
                    method=method,
                    used_proxy=resp.used_proxy,
                    http_status=resp.status_code or 401,
                    blocker_type="auth_redirect",
                    blocker_detail=resp.error,
                    requirements_to_unblock=requirements_to_unblock or "目标页面跳转至登录入口，须人工登录后查看。",
                )
            return self.make_result(
                status=FetchStatus.UNREACHABLE,
                method=method,
                used_proxy=resp.used_proxy,
                http_status=resp.status_code or None,
                blocker_type=resp.error_type or "network_error",
                blocker_detail=resp.error,
                requirements_to_unblock=requirements_to_unblock
                or (
                    "目标域名存在 TLS 证书异常或网络不可达，需人工核查最新官方域名或网络连通性。"
                    if resp.error_type == "ssl_error"
                    else "检查本地代理/网络连通性或核实目标站点最新可用域名。"
                ),
            )
        if resp.status_code in (401, 403):
            return self.make_result(
                status=FetchStatus.AUTH_REQUIRED if resp.status_code == 401 else FetchStatus.CHALLENGE_BLOCKED,
                method=method,
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type=f"http_{resp.status_code}",
                blocker_detail=f"HTTP {resp.status_code} response from {resp.final_url or resp.url}",
                requirements_to_unblock=requirements_to_unblock
                or "需要有效登录 Cookie 或 API 凭证（可在 config.local.json 的 supply.sources.<id> 中配置）。",
            )
        return self.make_result(
            status=FetchStatus.UNREACHABLE,
            method=method,
            used_proxy=resp.used_proxy,
            http_status=resp.status_code or None,
            blocker_type=f"http_{resp.status_code}",
            blocker_detail=f"Unexpected HTTP {resp.status_code} from {resp.final_url or resp.url}",
            requirements_to_unblock=requirements_to_unblock,
        )
