# -*- coding: utf-8 -*-
"""HTML 结构化抽取复用工具（JSON-LD / __NEXT_DATA__ / __NUXT__ / 通用定价方案页适配器）。"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from supply.base import (
    BaseSourceAdapter,
    clean_text,
    format_kv_markdown,
    html_to_markdown,
    parse_price_and_currency,
    stable_id,
    utc_now_iso,
)
from supply.http_client import HttpResponse, SupplyHttpClient, is_benign_spa_shell
from supply.schema import FetchStatus, SourceFetchResult, SourceMeta, SupplyOffer

_NEXT_DATA_RE = re.compile(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S | re.I)
_NUXT_DATA_RE = re.compile(r'<script[^>]*id="__NUXT_DATA__"[^>]*>(.*?)</script>', re.S | re.I)
_NEXT_RSC_CHUNK_RE = re.compile(r'self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', re.S)


def extract_next_data(html: str) -> Optional[dict[str, Any]]:
    """安全提取 Next.js SSR 页面内嵌 __NEXT_DATA__ JSON。"""
    m = _NEXT_DATA_RE.search(html or "")
    if not m:
        return None
    try:
        data = json.loads(m.group(1).strip())
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def extract_nuxt_data(html: str) -> Optional[list[Any]]:
    """安全提取 Nuxt 3 SSR 页面内嵌 `__NUXT_DATA__` 扁平引用数组。"""
    m = _NUXT_DATA_RE.search(html or "")
    if not m:
        return None
    try:
        data = json.loads(m.group(1).strip())
        return data if isinstance(data, list) else None
    except Exception:
        return None


def resolve_nuxt_ref(pool: list[Any], idx: Any, *, max_depth: int = 5) -> Any:
    """将 Nuxt 3 `__NUXT_DATA__` 扁平索引结构按有界深度展开为普通 Python 对象。"""
    if max_depth <= 0 or not isinstance(idx, int) or isinstance(idx, bool):
        return idx
    if idx < 0 or idx >= len(pool):
        return idx
    val = pool[idx]
    if isinstance(val, dict):
        return {k: resolve_nuxt_ref(pool, v, max_depth=max_depth - 1) for k, v in val.items()}
    if isinstance(val, list):
        if len(val) == 2 and val[0] in ("ShallowReactive", "Reactive", "ShallowRef", "Ref"):
            return resolve_nuxt_ref(pool, val[1], max_depth=max_depth - 1)
        return [resolve_nuxt_ref(pool, v, max_depth=max_depth - 1) for v in val[:60]]
    return val


def extract_next_rsc_payloads(html: str) -> list[Any]:
    """提取 Next.js App Router (`self.__next_f.push`) 中的全部 JSON 负载块。"""
    chunks: list[str] = []
    for raw in _NEXT_RSC_CHUNK_RE.findall(html or ""):
        try:
            chunks.append(json.loads(f'"{raw}"'))
        except Exception:
            continue
    combined = "".join(chunks)
    parsed: list[Any] = []
    for line in combined.splitlines():
        colon = line.find(":")
        if colon <= 0:
            continue
        body = line[colon + 1 :].lstrip()
        if not body or body[0] not in "[{":
            continue
        try:
            parsed.append(json.loads(body))
        except Exception:
            continue
    return parsed


def extract_json_ld_objects(html: str) -> list[dict[str, Any]]:
    """提取页面内全部合法 JSON-LD 对象（展开 @graph 与数组）。"""
    soup = BeautifulSoup(html or "", "lxml")
    objs: list[dict[str, Any]] = []

    def _collect(node: Any) -> None:
        if isinstance(node, dict):
            if "@graph" in node and isinstance(node["@graph"], list):
                for g in node["@graph"]:
                    _collect(g)
            objs.append(node)
        elif isinstance(node, list):
            for item in node:
                _collect(item)

    for script in soup.find_all("script", attrs={"type": re.compile(r"application/ld\+json", re.I)}):
        raw = script.string or script.get_text() or ""
        if not raw.strip():
            continue
        try:
            parsed = json.loads(raw.strip())
            _collect(parsed)
        except Exception:
            continue
    return objs


def extract_json_ld_products(
    adapter: BaseSourceAdapter,
    html: str,
    *,
    base_url: str,
    category: str = "other",
    default_currency: str = "",
    fetched_at: Optional[str] = None,
) -> list[SupplyOffer]:
    """从 JSON-LD Product / SoftwareApplication / Offer / ItemList 中抽取标准化条目。"""
    now = fetched_at or utc_now_iso()
    objs = extract_json_ld_objects(html)
    offers: list[SupplyOffer] = []
    seen: set[str] = set()

    def _handle_product(obj: dict[str, Any]) -> None:
        otypes = obj.get("@type")
        type_list = otypes if isinstance(otypes, list) else [otypes]
        type_str = " ".join(str(t) for t in type_list if t).lower()
        if not any(k in type_str for k in ("product", "softwareapplication", "service", "offer")):
            return
        name = clean_text(obj.get("name"))
        if not name:
            return
        raw_url = str(obj.get("url") or base_url)
        item_url = urljoin(base_url, raw_url)
        offer_block = obj.get("offers")
        offer_list = offer_block if isinstance(offer_block, list) else ([offer_block] if isinstance(offer_block, dict) else [])

        price_val: Optional[float] = None
        price_max: Optional[float] = None
        currency = default_currency
        in_stock: Optional[bool] = None

        if offer_list:
            o0 = offer_list[0]
            if isinstance(o0, dict):
                currency = str(o0.get("priceCurrency") or currency).upper()
                for key in ("price", "lowPrice"):
                    if o0.get(key) is not None:
                        try:
                            price_val = float(str(o0[key]).replace(",", "").strip())
                            break
                        except ValueError:
                            pass
                if o0.get("highPrice") is not None:
                    try:
                        hp = float(str(o0["highPrice"]).replace(",", "").strip())
                        if price_val is None:
                            price_val = hp
                        elif hp > price_val:
                            price_max = hp
                    except ValueError:
                        pass
                avail = str(o0.get("availability") or "").lower()
                if "instock" in avail:
                    in_stock = True
                elif "outofstock" in avail:
                    in_stock = False

        if not name or name.lower() in ("home", "pricing", "plans", "web hosting", "pricing plans"):
            return
        if price_val is None or price_val <= 0:
            # 跳过仅标注站点/品牌本身而无真实收费规格的 JSON-LD 壳（防止产生 $0 / None 假商品）
            return
        ext_id = str(obj.get("sku") or obj.get("productID") or stable_id(name, item_url))
        if ext_id in seen:
            return
        seen.add(ext_id)
        img = obj.get("image")
        cover = ""
        if isinstance(img, str):
            cover = img
        elif isinstance(img, list) and img:
            cover = str(img[0] if isinstance(img[0], str) else img[0].get("url", ""))
        elif isinstance(img, dict):
            cover = str(img.get("url") or "")

        raw_desc = str(obj.get("description") or "")
        desc_md = html_to_markdown(raw_desc, base_url=base_url) if "<" in raw_desc else clean_text(raw_desc)
        extra_kv = format_kv_markdown(
            "软件与版本属性",
            [
                ("功能特性", obj.get("featureList")),
                ("支持系统", obj.get("operatingSystem")),
                ("版本号", obj.get("softwareVersion")),
            ],
        )
        detail_md = "\n\n".join(s for s in (desc_md, extra_kv) if s)

        offers.append(
            adapter.make_offer(
                external_id=ext_id,
                title=name,
                fetched_at=now,
                summary=clean_text(raw_desc, max_len=240),
                raw_category=clean_text(obj.get("category") or obj.get("applicationCategory")),
                category=category,
                price=price_val,
                price_max=price_max,
                price_text=f"{currency} {price_val:g}".strip() if price_val is not None else "",
                currency=currency if price_val is not None else "",
                in_stock=in_stock,
                url=item_url,
                cover=cover,
                shop_name=clean_text(obj.get("brand", {}).get("name") if isinstance(obj.get("brand"), dict) else obj.get("brand")),
                detail_markdown=detail_md,
            )
        )

    for obj in objs:
        otypes = str(obj.get("@type") or "").lower()
        if "itemlist" in otypes and isinstance(obj.get("itemListElement"), list):
            for elem in obj["itemListElement"]:
                if isinstance(elem, dict):
                    inner = elem.get("item") if isinstance(elem.get("item"), dict) else elem
                    _handle_product(inner)
        else:
            _handle_product(obj)

    return offers


_NOISE_HEADING_MARKERS = (
    "frequently asked",
    "faq",
    "can't decide",
    "cant decide",
    "why should",
    "why choose",
    "word on the street",
    "支付方式",
    "产品和定价",
    "控制电脑",
    "game points",
    "new releases",
    "black friday",
    "abroad for",
    "monthly and",
    "use as you want",
    "powerful features",
    "create & grow",
    "optimize for",
    "add ai credits",
    "pay as you",
    "get started",
    "sign up",
    "price for",
    "starting at",
    "how pricing works",
    "personal training",
    "actor ram",
    "save $",
    "save money",
    "环境价格",
)


def extract_generic_pricing_cards(
    adapter: BaseSourceAdapter,
    html: str,
    *,
    page_url: str,
    category: str,
    default_currency: str = "USD",
    fetched_at: Optional[str] = None,
) -> list[SupplyOffer]:
    """
    通用定价卡片提取器：定位同时包含“套餐标题(h2-h4/strong)”与“明确数值币种价格($/¥/€/£)”的区块，
    严禁把 FAQ、营销标题或“免费试用/Frequently”误判为 ¥0/$0 套餐。
    """
    now = fetched_at or utc_now_iso()
    soup = BeautifulSoup(html or "", "lxml")
    candidates = soup.select(
        "[class*='price'], [class*='pricing'], [class*='plan'], [class*='tier'], "
        "[class*='package'], [class*='card'], section, article"
    )
    offers: list[SupplyOffer] = []
    seen_titles: set[str] = set()
    # 仅匹配明确货币符号+数字（避免把 "Free trial" / "Frequently" 误当成 0 元）
    price_token_re = re.compile(r"(?:US\$|\$|¥|￥|€|£)\s*[0-9]+(?:\.[0-9]+)?", re.I)

    for node in candidates:
        text = clean_text(node.get_text(" "))
        # 过滤过短或整页级容器（防止把整页混成一条记录）
        if len(text) < 12 or len(text) > 900:
            continue
        m_price = price_token_re.search(text)
        if not m_price:
            continue

        heading = node.find(["h2", "h3", "h4", "strong"])
        if not heading:
            continue
        title = clean_text(heading.get_text(" "), max_len=90)
        if not title or len(title) < 2 or len(title) > 45:
            continue
        # 排除明显不是套餐名的纯数字、导航词或 FAQ 营销标题
        if re.fullmatch(r"[\d\W]+", title):
            continue
        lower_t = title.lower()
        if lower_t in ("pricing", "plans", "faq", "features", "compare", "价格", "套餐", "权益"):
            continue
        if any(marker in lower_t for marker in _NOISE_HEADING_MARKERS):
            continue
        if lower_t in seen_titles:
            continue

        p_val, p_max, cur, p_text = parse_price_and_currency(m_price.group(0), default_currency=default_currency)
        if p_val is None or p_val <= 0:
            continue

        billing = ""
        lower_full = text.lower()
        if any(k in lower_full for k in ("/mo", "per month", "monthly", "/月", "每月", "月付")):
            billing = "monthly"
        elif any(k in lower_full for k in ("/yr", "per year", "annually", "yearly", "/年", "每年", "年付")):
            billing = "yearly"
        elif any(k in lower_full for k in ("/hr", "per hour", "hourly", "/时", "按小时")):
            billing = "hourly"
        elif any(k in lower_full for k in ("one-time", "lifetime", "买断", "永久", "终身")):
            billing = "one_time"

        seen_titles.add(lower_t)
        offers.append(
            adapter.make_offer(
                external_id=stable_id(adapter.meta.source_id, title, billing),
                title=f"{adapter.meta.display_name} - {title}",
                fetched_at=now,
                summary=clean_text(text, max_len=280),
                raw_category=adapter.meta.section_name,
                category=category,
                price=p_val,
                price_max=p_max,
                price_text=p_text,
                currency=cur,
                billing_cycle=billing,
                url=page_url,
                detail_markdown=html_to_markdown(str(node), base_url=page_url, max_len=4000),
                specs={"plan_name": title},
            )
        )
        if len(offers) >= 24:
            break

    return offers


class PricingPageAdapter(BaseSourceAdapter):
    """可复用的官网公开定价页 / HTML 目录抓取基类（支持自定义解析钩子与良性 SPA 回退）。"""

    def __init__(
        self,
        meta: SourceMeta,
        *,
        target_urls: list[str],
        category: str,
        default_currency: str = "USD",
        allow_spa_render: bool = False,
        custom_parser: Optional[Callable[[BaseSourceAdapter, HttpResponse, str], list[SupplyOffer]]] = None,
    ) -> None:
        self.meta = meta
        self.target_urls = target_urls
        self.category = category
        self.default_currency = default_currency
        self.allow_spa_render = allow_spa_render
        self.custom_parser = custom_parser

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        all_offers: list[SupplyOffer] = []
        seen_ids: set[str] = set()
        last_resp: Optional[HttpResponse] = None
        used_method = "html_parse"

        for url in self.target_urls:
            resp = client.get(url, use_proxy=self.meta.requires_proxy, auto_proxy_fallback=True)
            last_resp = resp
            if not resp.ok:
                if len(self.target_urls) == 1:
                    return self.result_from_http_failure(resp, method="html_parse")
                continue

            if self.allow_spa_render and is_benign_spa_shell(resp):
                spa_resp, _ = client.render_benign_spa(url, use_proxy=resp.used_proxy)
                if spa_resp.ok:
                    resp = spa_resp
                    last_resp = spa_resp
                    used_method = "browser_render"
                elif spa_resp.challenge and spa_resp.challenge.blocked:
                    return self.result_from_http_failure(spa_resp, method="browser_render")

            parsed: list[SupplyOffer] = []
            if self.custom_parser is not None:
                parsed = self.custom_parser(self, resp, now)
            if not parsed:
                parsed = extract_json_ld_products(
                    self,
                    resp.text,
                    base_url=resp.final_url or url,
                    category=self.category,
                    default_currency=self.default_currency,
                    fetched_at=now,
                )
            if not parsed:
                parsed = extract_generic_pricing_cards(
                    self,
                    resp.text,
                    page_url=resp.final_url or url,
                    category=self.category,
                    default_currency=self.default_currency,
                    fetched_at=now,
                )

            for o in parsed:
                if o.external_id not in seen_ids:
                    seen_ids.add(o.external_id)
                    all_offers.append(o)

        if last_resp is None or (not all_offers and not last_resp.ok):
            if last_resp is not None:
                return self.result_from_http_failure(last_resp, method=used_method)
            return self.make_result(status=FetchStatus.UNREACHABLE, method=used_method)

        if not all_offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method=used_method,
                used_proxy=last_resp.used_proxy,
                http_status=last_resp.status_code,
                blocker_type="no_structured_prices",
                blocker_detail=f"页面 HTTP {last_resp.status_code} 可达，但未在静态 HTML 中识别到结构化商品/定价卡片（可能为登录后台可见、前端动态脚本渲染或定制询价）",
                requirements_to_unblock=self.meta.notes or "需要登录后台查看实时报价，或补充该站点的专用 XHR/API 端点解析规则。",
                fetched_at=now,
            )

        return self.make_result(
            status=FetchStatus.OK,
            offers=all_offers,
            is_complete_snapshot=True,
            method=used_method,
            used_proxy=last_resp.used_proxy,
            http_status=last_resp.status_code,
            data_quality_notes=f"从公开页面解析到 {len(all_offers)} 条定价/商品方案",
            fetched_at=now,
        )
