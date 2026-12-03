# -*- coding: utf-8 -*-
"""分区 4：国内外正版软件、SaaS 联盟市场、创意素材与 PLR/MRR 资产库适配器。"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from supply.base import (
    BaseSourceAdapter,
    clean_text,
    format_kv_markdown,
    html_to_markdown,
    infer_digital_category,
    parse_html_soup,
    parse_price_and_currency,
    stable_id,
    utc_now_iso,
)
from supply.http_client import HttpResponse, SupplyHttpClient
from supply.protocols.diagnostic import CredentialOrProbeAdapter
from supply.protocols.html_catalog import PricingPageAdapter, extract_next_rsc_payloads
from supply.protocols.shopify import ShopifyProductsAdapter
from supply.registry import AdapterRegistry
from supply.schema import FetchStatus, SourceFetchResult, SourceMeta, SupplyOffer

_SECTION = 4
_SECTION_NAME = "国内外正版软件、SaaS 与创意素材 / PLR 买断源头"


class LizhiAdapter(BaseSourceAdapter):
    """数码荔枝（lizhi.shop）：抓取首页及 macOS / Windows / iOS-Android 分类分页正版软件报价。"""

    meta = SourceMeta(
        source_id="lizhi",
        display_name="数码荔枝 (lizhi.shop)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://lizhi.shop",
        monetization_mode="cps_affiliate",
        compliance_zone="compliant",
        notes="国内头部正版软件商城，union.lizhi.shop 联盟支持 5%~20% CPS（严禁自买返利）。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        seen: dict[str, SupplyOffer] = {}
        pages_scanned = 0
        last_resp: HttpResponse | None = None

        def _extract_cards(page_soup: BeautifulSoup) -> int:
            added = 0
            for card in page_soup.select("a.bem-goods-card[href*='/products/'], [class*='bem-goods-card']"):
                if card.name == "a":
                    link_el = card
                else:
                    classes = card.get("class") or []
                    if "bem-goods-card" not in classes:
                        continue
                    link_el = card.select_one("a[href*='/products/']") or card.find("a", href=True)
                href = (link_el.get("href") or "").strip() if link_el else ""
                if "/products/" not in href:
                    continue
                title_el = card.select_one("[class*='__title'], [class*='__name'], h3, h4") or link_el
                title = clean_text(title_el.get_text(" ") if title_el else "")
                if not title or len(title) < 2:
                    continue
                footer = card.select_one("[class*='__footer']") or card
                footer_txt = clean_text(footer.get_text(" "))
                prices = re.findall(r"(?:¥|￥)\s*([0-9]+(?:\.[0-9]+)?)", footer_txt)
                if not prices:
                    continue
                p_val = float(prices[0])
                orig_val = float(prices[1]) if len(prices) >= 2 and float(prices[1]) > p_val else None
                img_el = card.select_one("img")
                cover = str(img_el.get("src") or img_el.get("data-src") or "") if img_el else ""
                ext_id = href.rstrip("/").split("/")[-1].split("?")[0]
                if ext_id in seen:
                    continue
                seen[ext_id] = self.make_offer(
                    external_id=ext_id,
                    title=title,
                    fetched_at=now,
                    summary=footer_txt or "正版软件授权",
                    raw_category="正版软件",
                    category="software",
                    price=p_val,
                    price_text=f"¥{p_val:g}",
                    currency="CNY",
                    original_price=orig_val,
                    in_stock=True,
                    delivery_mode="cps_redirect",
                    url=urljoin("https://lizhi.shop", href),
                    cover=cover,
                )
                added += 1
            return added

        # 首页 + 3 大平台分类前 3 页（共最多 10 次请求，平衡覆盖率与礼貌并发）
        target_urls = ["https://lizhi.shop/"]
        for cat in ("macos", "windows", "ios-android"):
            for page in (1, 2, 3):
                target_urls.append(f"https://lizhi.shop/category/{cat}" + (f"?page={page}" if page > 1 else ""))

        for u in target_urls:
            r = client.get(u, use_proxy=False, auto_proxy_fallback=False)
            if last_resp is None:
                last_resp = r
            if not r.ok:
                if u == "https://lizhi.shop/":
                    return self.result_from_http_failure(r, method="html_parse")
                continue
            pages_scanned += 1
            _extract_cards(parse_html_soup(r.text))

        offers = list(seen.values())
        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="html_parse",
                used_proxy=False,
                http_status=last_resp.status_code if last_resp else None,
                blocker_type="selector_miss",
                blocker_detail="未从 lizhi.shop 解析到带人民币价格的商品卡片",
            )

        def _parse_lizhi_detail(html: str) -> str:
            dsoup = parse_html_soup(html)
            sections: list[str] = []
            seen_blocks: set[str] = set()
            for sc in dsoup.find_all("script", attrs={"type": "application/ld+json"}):
                try:
                    data = json.loads(sc.string or "")
                    items_ld = data if isinstance(data, list) else [data]
                    for obj in items_ld:
                        if isinstance(obj, dict) and obj.get("description"):
                            desc = clean_text(obj["description"])
                            if desc and desc not in seen_blocks:
                                seen_blocks.add(desc)
                                sections.append(desc)
                except Exception:
                    pass
            # 只保留简体中文区块并按正文去重（去掉页面多处重复的“永久/买断转述声明”冗余副本）
            for md_box in dsoup.select(".lizhi-markdown"):
                zh_block = md_box.select_one(".show-in-chinese-simplified-block") or md_box
                md = html_to_markdown(str(zh_block), base_url="https://lizhi.shop", max_len=4000)
                if md and len(md) >= 12 and md not in seen_blocks:
                    seen_blocks.add(md)
                    sections.append(md)
            combined = "\n\n".join(sections)
            return combined[:11998].rstrip() + "\n…" if len(combined) > 12000 else combined

        def _fetch_lizhi_one(idx: int) -> tuple[int, str]:
            c = SupplyHttpClient(timeout=10.0, max_retries=1) if isinstance(client, SupplyHttpClient) else None
            active_c = c if c is not None else client
            try:
                dr = active_c.get(offers[idx].url, use_proxy=False, auto_proxy_fallback=False)
                if not dr.ok:
                    return (idx, "")
                return (idx, _parse_lizhi_detail(dr.text))
            except Exception:
                return (idx, "")
            finally:
                if c is not None:
                    c.close()

        enriched = 0
        if isinstance(client, SupplyHttpClient):
            with ThreadPoolExecutor(max_workers=8) as pool:
                for idx, d_md in pool.map(_fetch_lizhi_one, range(len(offers))):
                    if d_md:
                        offers[idx] = offers[idx].model_copy(update={"detail_markdown": d_md})
                        enriched += 1
        else:
            for idx in range(len(offers)):
                _, d_md = _fetch_lizhi_one(idx)
                if d_md:
                    offers[idx] = offers[idx].model_copy(update={"detail_markdown": d_md})
                    enriched += 1

        return self.make_result(
            status=FetchStatus.OK,
            offers=offers,
            is_complete_snapshot=False,
            method="html_parse",
            used_proxy=False,
            http_status=last_resp.status_code if last_resp else 200,
            data_quality_notes=f"从数码荔枝首页及 {pages_scanned} 个分类分页抓取 {len(offers)} 款软件（其中 {enriched} 款已补齐完整详情与规格表）",
            fetched_at=now,
        )


class MairuanAdapter(BaseSourceAdapter):
    """麦软网（mairuan.com）：抓取首页及核心软件栏目人民币售价与原价对比。"""

    meta = SourceMeta(
        source_id="mairuan",
        display_name="麦软网 (mairuan.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://www.mairuan.com",
        monetization_mode="cps_affiliate",
        compliance_zone="compliant",
        notes="国内老牌正版软件商城；需标准浏览器 UA。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://www.mairuan.com/", auto_proxy_fallback=True)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="html_parse")

        soup = parse_html_soup(resp.text)
        seen: dict[str, SupplyOffer] = {}

        def _scan_page(page_soup: BeautifulSoup, page_url: str) -> None:
            for el in page_soup.select(".mr_shops, .pro_list li, .goods-item, [class*='shop_box']"):
                txt = clean_text(el.get_text(" "))
                if not txt or len(txt) < 8 or len(txt) > 500:
                    continue
                if "￥" not in txt and "¥" not in txt:
                    continue
                href = str(el.get("data-url") or "").strip()
                if not href:
                    a_el = el.find("a", href=True)
                    href = (a_el.get("href") or "").strip() if a_el else ""
                if not href or href.startswith("#") or "javascript:" in href:
                    continue
                item_url = urljoin(page_url, href)
                title_el = el.select_one(".shop_title, h2, h3, h4, .title, .name")
                title = clean_text(title_el.get_text(" ") if title_el else "", max_len=120)
                if not title:
                    img = el.find("img")
                    title = clean_text(img.get("alt") if img else "", max_len=120)
                if not title or len(title) < 2 or "功能对比" in title:
                    continue
                now_el = el.select_one(".now_price")
                orig_el = el.select_one(".orig_price")
                if now_el:
                    p_matches = re.findall(r"([0-9]+(?:\.[0-9]+)?)", now_el.get_text(" "))
                    p_val = float(p_matches[0]) if p_matches else None
                else:
                    prices = re.findall(r"[￥¥]\s*([0-9]+(?:\.[0-9]+)?)", txt)
                    p_val = float(prices[0]) if prices else None
                if p_val is None:
                    continue
                orig_val = None
                if orig_el:
                    o_matches = re.findall(r"([0-9]+(?:\.[0-9]+)?)", orig_el.get_text(" "))
                    if o_matches and float(o_matches[0]) > p_val:
                        orig_val = float(o_matches[0])
                ext_id = stable_id(item_url, title)
                if ext_id in seen:
                    continue
                img = el.find("img")
                cover = str(img.get("src") or img.get("data-original") or "") if img else ""
                seen[ext_id] = self.make_offer(
                    external_id=ext_id,
                    title=title,
                    fetched_at=now,
                    summary=clean_text(txt, max_len=240),
                    raw_category="正版软件",
                    category="software",
                    price=p_val,
                    price_text=f"¥{p_val:g}",
                    currency="CNY",
                    original_price=orig_val,
                    in_stock=True,
                    delivery_mode="cps_redirect",
                    url=item_url,
                    cover=urljoin(page_url, cover) if cover and not cover.startswith("http") else cover,
                )

        _scan_page(soup, "https://www.mairuan.com/")
        cat_urls: list[str] = []
        for a in soup.select("a[href*='/list/'], a[href*='/theme/']"):
            u = urljoin("https://www.mairuan.com/", a.get("href") or "")
            if u not in cat_urls and len(cat_urls) < 6:
                cat_urls.append(u)
        for cu in cat_urls:
            cr = client.get(cu, use_proxy=resp.used_proxy)
            if cr.ok:
                _scan_page(parse_html_soup(cr.text), cu)

        offers = list(seen.values())
        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="html_parse",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="selector_miss",
                blocker_detail="未从 mairuan.com 提取到带价格的商品节点",
            )

        def _parse_mairuan_detail(html: str, page_url: str) -> str:
            dsoup = parse_html_soup(html)
            sections: list[str] = []
            for sel, title_hdr in (
                (".technicalparam", "支持参数与授权说明"),
                (".product_maincontent_right", "商品介绍与安装激活说明"),
            ):
                el = dsoup.select_one(sel)
                if el:
                    md = html_to_markdown(str(el), base_url=page_url, max_len=6000)
                    if md and len(md) >= 15:
                        sections.append(f"#### {title_hdr}\n{md}")
            return "\n\n".join(sections)

        def _fetch_mairuan_one(idx: int) -> tuple[int, str]:
            c = SupplyHttpClient(timeout=10.0, max_retries=1) if isinstance(client, SupplyHttpClient) else None
            active_c = c if c is not None else client
            try:
                dr = active_c.get(offers[idx].url, use_proxy=resp.used_proxy)
                if not dr.ok:
                    return (idx, "")
                return (idx, _parse_mairuan_detail(dr.text, offers[idx].url))
            except Exception:
                return (idx, "")
            finally:
                if c is not None:
                    c.close()

        enriched = 0
        if isinstance(client, SupplyHttpClient):
            with ThreadPoolExecutor(max_workers=8) as pool:
                for idx, d_md in pool.map(_fetch_mairuan_one, range(len(offers))):
                    if d_md:
                        offers[idx] = offers[idx].model_copy(update={"detail_markdown": d_md})
                        enriched += 1
        else:
            for idx in range(len(offers)):
                _, d_md = _fetch_mairuan_one(idx)
                if d_md:
                    offers[idx] = offers[idx].model_copy(update={"detail_markdown": d_md})
                    enriched += 1

        return self.make_result(
            status=FetchStatus.OK,
            offers=offers,
            is_complete_snapshot=False,
            method="html_parse",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"从麦软网首页及 {len(cat_urls)} 个栏目页解析 {len(offers)} 款软件报价（其中 {enriched} 款已补齐完整参数与介绍）",
            fetched_at=now,
        )


class AiviyAdapter(BaseSourceAdapter):
    """艾维商城（aiviy.com）：直连抓取中文人民币定价，精准提取 .title/.desc/.btns 杜绝跨卡片串味。"""

    meta = SourceMeta(
        source_id="aiviy",
        display_name="艾维商城 (aiviy.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://www.aiviy.com",
        monetization_mode="cps_affiliate",
        compliance_zone="compliant",
        notes="需联系官网在线客服申请 pid= 后走 CPS；注意强制直连(不走代理)避免切换成美元报价。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        # 必须直连且携带中文头，避免代理出口触发官网切换为 USD 口径
        resp = client.get(
            "https://www.aiviy.com/",
            use_proxy=False,
            auto_proxy_fallback=False,
            headers={"Accept-Language": "zh-CN,zh;q=0.9", "Cookie": "currency=CNY"},
        )
        if not resp.ok:
            return self.result_from_http_failure(resp, method="html_parse")

        soup = parse_html_soup(resp.text)
        seen: dict[str, SupplyOffer] = {}
        for a in soup.select("a[href*='/item/']"):
            href = (a.get("href") or "").strip()
            if not href:
                continue
            title_el = a.select_one(".title, h2, h3, h4, strong")
            desc_el = a.select_one(".desc")
            btn_el = a.select_one(".btns, a-button")
            title = clean_text(title_el.get_text(" ") if title_el else "")
            if not title:
                continue
            if "免费试用" in title or "提升你的" in title:
                # 部分活动卡片将宣传语放在 .title 内，从 URL slug 还原可读软件名
                slug_name = href.rstrip("/").split("/")[-1].replace("-", " ").title()
                title = f"{slug_name} ({title[:24]})"

            btn_txt = clean_text(btn_el.get_text(" ") if btn_el else "")
            # 仅解析本卡片按钮区的明确价格，严禁回退到父容器导致把邻近商品价格串过来
            p_val, p_max, cur, p_text = parse_price_and_currency(btn_txt)
            if p_val is None:
                continue

            ext_id = href.rstrip("/").split("/")[-1]
            if ext_id in seen:
                continue
            img = a.find("img")
            cover = str(img.get("src") or img.get("data-src") or "") if img else ""
            seen[ext_id] = self.make_offer(
                external_id=ext_id,
                title=title,
                fetched_at=now,
                summary=clean_text(desc_el.get_text(" ") if desc_el else btn_txt, max_len=240),
                raw_category="正版软件",
                category="software",
                price=p_val,
                price_max=p_max,
                price_text=p_text,
                currency=cur,
                in_stock=True,
                delivery_mode="cps_redirect",
                url=urljoin("https://www.aiviy.com/", href),
                cover=urljoin("https://www.aiviy.com/", cover) if cover and not cover.startswith("http") else cover,
            )

        offers = list(seen.values())
        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="html_parse",
                used_proxy=False,
                http_status=resp.status_code,
                blocker_type="no_priced_cards",
                blocker_detail="未从 aiviy.com 提取到带明确价格的 /item/ 商品卡片",
            )

        for idx, off in enumerate(offers):
            dr = client.get(
                off.url,
                use_proxy=False,
                auto_proxy_fallback=False,
                headers={"Accept-Language": "zh-CN,zh;q=0.9", "Cookie": "currency=CNY"},
            )
            if dr.ok:
                dsoup = parse_html_soup(dr.text)
                tc = dsoup.select_one(".detail-panel .tab-content, .tab-content")
                if tc:
                    d_md = html_to_markdown(str(tc), base_url="https://www.aiviy.com/")
                    if d_md and len(d_md) >= 20:
                        offers[idx] = off.model_copy(update={"detail_markdown": d_md})

        return self.make_result(
            status=FetchStatus.OK,
            offers=offers,
            is_complete_snapshot=False,
            method="html_parse",
            used_proxy=False,
            http_status=resp.status_code,
            data_quality_notes=f"从艾维商城首页精准提取 {len(offers)} 款正版软件并补齐详情介绍",
            fetched_at=now,
        )


def _parse_partnershare(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    soup = parse_html_soup(resp.text)
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for a in soup.select("a[href]"):
        href = (a.get("href") or "").strip()
        txt = clean_text(a.get_text(" "))
        if not txt or len(txt) < 8 or len(txt) > 220:
            continue
        if ("%" in txt or "$" in txt or "¥" in txt) and ("/partner" in href or "/program" in href or "/saas" in href):
            pv, pm, cur, pt = parse_price_and_currency(txt)
            if pv is None:
                continue
            ext_id = stable_id("ps", href, txt)
            if ext_id in seen:
                continue
            seen.add(ext_id)
            offers.append(
                adapter.make_offer(
                    external_id=ext_id,
                    title=txt[:90],
                    fetched_at=now,
                    summary=txt,
                    raw_category="SaaS 联盟项目",
                    category="cps_promo",
                    price=pv,
                    price_max=pm,
                    price_text=pt,
                    currency=cur,
                    delivery_mode="cps_redirect",
                    url=urljoin("https://www.partnershare.net", href),
                )
            )
    return offers


def _parse_envato_pricing(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 Envato Elements 公开订阅套餐价格 ($16.50/mo 等)。"""
    soup = parse_html_soup(resp.text)
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for node in soup.select("[class*='plan'], [class*='tier'], section, article, div"):
        txt = clean_text(node.get_text(" "))
        if len(txt) < 12 or len(txt) > 450:
            continue
        m = re.search(r"(\$\s*[0-9]+(?:\.[0-9]+)?)\s*/?\s*(?:month|mo|user)", txt, re.I)
        if not m:
            continue
        heading = node.find(["h2", "h3", "h4"])
        title = clean_text(heading.get_text(" ") if heading else "")
        if not title or len(title) > 45 or "faq" in title.lower():
            continue
        pv, _, cur, pt = parse_price_and_currency(m.group(1), default_currency="USD")
        if pv is None or pv <= 0:
            continue
        ext_id = stable_id("envato", title, pv)
        if ext_id in seen:
            continue
        seen.add(ext_id)
        offers.append(
            adapter.make_offer(
                external_id=ext_id,
                title=f"Envato Elements - {title}",
                fetched_at=now,
                summary=clean_text(txt, max_len=240),
                raw_category="正版创意素材订阅",
                category="software",
                price=pv,
                price_text=f"${pv:g}/mo",
                currency=cur,
                billing_cycle="monthly",
                in_stock=True,
                delivery_mode="cps_redirect",
                url="https://elements.envato.com/pricing",
                detail_markdown=html_to_markdown(str(node), base_url="https://elements.envato.com"),
            )
        )
        if len(offers) >= 6:
            break
    return offers


class StackSocialAdapter(BaseSourceAdapter):
    """StackSocial：解析 Next.js RSC 内嵌特惠软件 / AI 工具终身买断（LTD）折扣商品与官方划线原价。"""

    meta = SourceMeta(
        source_id="stacksocial",
        display_name="StackSocial (stacksocial.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://www.stacksocial.com",
        monetization_mode="cps_affiliate",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="欧美正版软件/VPN/AI 工具 1~2 折终身买断官方合作平台，信息差大且带 CPS 联盟。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        found_sales: dict[str, dict[str, Any]] = {}
        last_resp: HttpResponse | None = None

        def _walk(node: Any) -> None:
            if isinstance(node, dict):
                slug = node.get("slug")
                cents = node.get("priceInCents")
                title = node.get("name") or node.get("title") or node.get("shortTitle")
                if isinstance(slug, str) and slug.strip() and isinstance(cents, int) and cents > 0 and isinstance(title, str) and title.strip():
                    found_sales.setdefault(slug.strip(), node)
                for val in node.values():
                    _walk(val)
            elif isinstance(node, list):
                for val in node:
                    _walk(val)

        for path in ("/", "/collections/software", "/collections/ai-tools"):
            resp = client.get(f"https://www.stacksocial.com{path}", use_proxy=True, timeout=15.0)
            if last_resp is None:
                last_resp = resp
            if not resp.ok:
                if path == "/":
                    return self.result_from_http_failure(resp, method="html_parse")
                continue
            for root in extract_next_rsc_payloads(resp.text):
                _walk(root)

        offers: list[SupplyOffer] = []
        for slug, obj in found_sales.items():
            title = clean_text(obj.get("name") or obj.get("title") or obj.get("shortTitle"))
            if not title:
                continue
            price_usd = round(int(obj["priceInCents"]) / 100.0, 2)
            ret_cents = obj.get("retailPriceInCents")
            orig_usd = round(int(ret_cents) / 100.0, 2) if isinstance(ret_cents, int) and ret_cents > int(obj["priceInCents"]) else None
            disc_pct = obj.get("priceDiscountPercentage")
            if disc_pct is None and orig_usd:
                disc_pct = round((1.0 - price_usd / orig_usd) * 100)

            cover = ""
            img_tag = obj.get("img_tag")
            if isinstance(img_tag, dict) and img_tag.get("src"):
                cover = str(img_tag["src"])
            elif isinstance(obj.get("imageCollection"), dict):
                nodes = obj["imageCollection"].get("nodes") or []
                if nodes and isinstance(nodes[0], dict):
                    cover = str((nodes[0].get("img_tag") or {}).get("src") or nodes[0].get("url") or "")

            disc_hint = f"立省 {disc_pct}%" if disc_pct else "正版特惠"
            orig_hint = f" | 原价 ${orig_usd:g}" if orig_usd else ""
            kv = format_kv_markdown(
                "StackSocial 正版特惠详情",
                [
                    ("商品名称", title),
                    ("现价", f"${price_usd:g} USD"),
                    ("官方原价", f"${orig_usd:g} USD" if orig_usd else ""),
                    ("折扣幅度", disc_hint),
                    ("交付方式", "付款后发放官方兑换码 / 激活指引"),
                    ("合规属性", "100% 官方授权正版合作渠道"),
                ],
            )
            offers.append(
                self.make_offer(
                    external_id=slug,
                    title=title,
                    fetched_at=now,
                    summary=f"{disc_hint}{orig_hint} | 欧美正版激活/终身买断",
                    raw_category="正版特惠与终身买断",
                    category=infer_digital_category(title, default="software"),
                    price=price_usd,
                    price_text=f"${price_usd:g}",
                    currency="USD",
                    original_price=orig_usd,
                    billing_cycle="lifetime" if "lifetime" in title.lower() else "",
                    in_stock=True,
                    delivery_mode="digital_download",
                    url=f"https://www.stacksocial.com/sales/{slug}",
                    cover=cover,
                    detail_markdown=kv,
                    tags=["stacksocial", f"off:{disc_pct}%" if disc_pct else "deal"],
                    specs={"slug": slug, "discount_pct": disc_pct, "retail_usd": orig_usd},
                )
            )

        if not offers and last_resp is not None:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="html_parse",
                used_proxy=last_resp.used_proxy,
                http_status=last_resp.status_code,
                blocker_type="empty_rsc_sales",
                blocker_detail="未从 StackSocial Next.js RSC 提取到带价特惠商品",
            )
        return self.make_result(
            status=FetchStatus.OK,
            offers=offers,
            is_complete_snapshot=False,
            method="html_parse",
            used_proxy=True,
            http_status=last_resp.status_code if last_resp else 200,
            data_quality_notes=f"从 StackSocial 首页及 Software/AI 栏目解析 {len(offers)} 款正版特惠/买断商品",
            fetched_at=now,
        )


def _parse_dealmirror(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 DealMirror (`div.pc-category-product`) 海外 SaaS 终身买断特惠列表。"""
    soup = parse_html_soup(resp.text)
    base_url = resp.final_url or "https://dealmirror.com"
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for card in soup.select("div.pc-category-product"):
        link = card.select_one("a[href*='/product/']") or card.find("a", href=True)
        href = str(link.get("href") or "").strip() if link else ""
        title_el = card.select_one("h4, h3, h2, h6, .pc-product-category-name")
        title = clean_text(title_el.get_text(" ") if title_el else "", max_len=160)
        if not title:
            img = card.select_one("img[alt]")
            title = clean_text(img.get("alt") if img else "", max_len=160)
        if not title:
            continue
        ext_id = stable_id("dealmirror", href or title)
        if ext_id in seen:
            continue

        sale_el = card.select_one(".pc-product-sale-price")
        reg_el = card.select_one(".pc-product-regular-price")
        pv: float | None = None
        orig_p: float | None = None
        cur = "USD"
        pt = ""
        if sale_el:
            pv, _, cur, pt = parse_price_and_currency(clean_text(sale_el.get_text(" ")), default_currency="USD")
        if reg_el:
            rp, _, rcur, rpt = parse_price_and_currency(clean_text(reg_el.get_text(" ")), default_currency="USD")
            if pv is None:
                pv, cur, pt = rp, rcur, rpt
            elif rp is not None and rp > pv:
                orig_p = rp
        if pv is None:
            txt = clean_text(card.get_text(" "))
            nums = [
                float(m.replace(",", ""))
                for m in re.findall(r"\$\s*([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)", txt)
            ]
            nums = [n for n in nums if n > 0]
            if not nums:
                continue
            pv = min(nums)
            orig_p = max(nums) if max(nums) > pv else None
            pt = f"${pv:g}"
        if pv is None or pv <= 0:
            continue

        seen.add(ext_id)
        img = card.select_one("img[src]")
        cover = urljoin(base_url, str(img.get("src") or "")) if img and img.get("src") else ""
        item_url = urljoin(base_url, href) if href else base_url
        offers.append(
            adapter.make_offer(
                external_id=ext_id,
                title=title,
                fetched_at=now,
                summary=f"DealMirror 现价 ${pv:g}" + (f" (原价 ${orig_p:g})" if orig_p else ""),
                raw_category="海外SaaS终身买断特惠",
                category=infer_digital_category(title, default="software"),
                price=pv,
                price_text=pt or f"${pv:g}",
                currency=cur or "USD",
                original_price=orig_p,
                billing_cycle="lifetime" if "lifetime" in title.lower() else "",
                in_stock=True,
                delivery_mode="cps_redirect",
                url=item_url,
                cover=cover,
                tags=["dealmirror", "ltd"],
            )
        )
    return offers


def _parse_idplr(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 IDPLR (`article.mc-card`) 首页 PLR/MRR 带价资产卡片。"""
    soup = parse_html_soup(resp.text)
    base_url = resp.final_url or "https://www.idplr.com"
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for card in soup.select("article.mc-card"):
        link = card.select_one("a.plr-pub-product-url, a[href]")
        href = str(link.get("href") or "").strip() if link else ""
        ext_id = str(link.get("data-product-uuid") or "").strip() if link else ""
        title_el = card.select_one(".mc-title, h3, h4")
        title = clean_text(title_el.get_text(" ") if title_el else (link.get_text(" ") if link else ""), max_len=140)
        if not title:
            continue
        ext_id = ext_id or stable_id("idplr", href or title)
        if ext_id in seen:
            continue
        price_el = card.select_one(".plr-pub-price-amount, .plr-pub-product-card-price")
        pv, pm, cur, pt = parse_price_and_currency(
            clean_text(price_el.get_text(" ") if price_el else card.get_text(" ")),
            default_currency="USD",
        )
        if pv is None or pv <= 0:
            continue
        seen.add(ext_id)
        lic_el = card.select_one(".mc-lic")
        lic_txt = clean_text(lic_el.get_text(" ") if lic_el else "")
        img = card.select_one("img[src]")
        cover = urljoin(base_url, str(img.get("src") or "")) if img and img.get("src") else ""
        offers.append(
            adapter.make_offer(
                external_id=ext_id,
                title=title,
                fetched_at=now,
                summary=f"{lic_txt or 'PLR'} | 单买 ${pv:g} USD",
                raw_category=lic_txt or "PLR/MRR 数字资产",
                category="plr_assets",
                price=pv,
                price_max=pm,
                price_text=pt or f"${pv:g}",
                currency=cur or "USD",
                in_stock=True,
                delivery_mode="digital_download",
                url=urljoin(base_url, href) if href else base_url,
                cover=cover,
                tags=["idplr", lic_txt] if lic_txt else ["idplr"],
            )
        )
    return offers


def _parse_envato_market(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 Envato Market (`themeforest` / `codecanyon`) 热门网站模板、源码与插件报价。"""
    soup = parse_html_soup(resp.text)
    base_url = resp.final_url or adapter.meta.homepage
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for card in soup.select("[data-item-id]"):
        eid = str(card.get("data-item-id") or "").strip()
        if not eid or eid in seen:
            continue
        raw_p = str(card.get("data-price") or "").strip()
        try:
            pv = float(raw_p) if raw_p else 0.0
        except (TypeError, ValueError):
            pv = 0.0
        if pv <= 0:
            continue
        title = ""
        href = ""
        for a in card.select("h3 a[href], a[href*='/item/']"):
            candidate_href = str(a.get("href") or "").strip()
            if candidate_href and not href:
                href = candidate_href
            cand_t = clean_text(a.get_text(" ") or a.get("title") or "", max_len=140)
            if cand_t and len(cand_t) >= 3:
                title = cand_t
                href = candidate_href or href
                break
        if not title and href:
            slug_part = href.rstrip("/").split("/")[-2] if href.rstrip("/").split("/")[-1].isdigit() else href.rstrip("/").split("/")[-1]
            title = clean_text(slug_part.replace("-", " ").title(), max_len=120)
        if not title:
            continue
        seen.add(eid)
        img = card.select_one("img[src]")
        cover = urljoin(base_url, str(img.get("src") or "")) if img and img.get("src") else ""
        item_url = urljoin(base_url, href) if href else base_url
        offers.append(
            adapter.make_offer(
                external_id=eid,
                title=title,
                fetched_at=now,
                summary=f"Envato Market 商业授权 ${pv:g} USD",
                raw_category="主题模板与源码脚本",
                category="software",
                price=pv,
                price_text=f"${pv:g}",
                currency="USD",
                in_stock=True,
                delivery_mode="cps_redirect",
                url=item_url,
                cover=cover,
                tags=[adapter.meta.source_id, "template"],
            )
        )
    return offers


def register_section4(registry: AdapterRegistry) -> None:
    """注册分区 4 全部适配器（37 个来源）。"""
    registry.register(LizhiAdapter())
    registry.register(MairuanAdapter())
    registry.register(AiviyAdapter())

    registry.register(
        CredentialOrProbeAdapter(
            SourceMeta(
                source_id="apsgo",
                display_name="软购商城 (apsgo.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://apsgo.com",
                monetization_mode="cps_affiliate",
                compliance_zone="compliant",
                default_enabled=False,
                notes="原域名 iruan.cn 已失效；apsgo.com 首页返回 SHA-256 工作量证明 (PoW) 反爬拦截。",
            ),
            requirements_to_unblock="apsgo.com 启用了前端 SHA-256 PoW 反爬验证；遵循规则不破解/绕过验证，需在正常浏览器人工浏览或联系申请 ?id= 联盟合作。",
            default_blocker_status=FetchStatus.CHALLENGE_BLOCKED,
        )
    )
    registry.register(
        CredentialOrProbeAdapter(
            SourceMeta(
                source_id="apsdai",
                display_name="软代 (apsdai.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://www.apsdai.com",
                monetization_mode="resale_manual",
                compliance_zone="compliant",
                default_enabled=False,
                requires_auth=True,
                auth_fields=["cookie"],
                notes="需注册软代分销账号登录查看正版软件代销拿货价。",
            ),
            requirements_to_unblock="注册并登录软代 https://www.apsdai.com 分销体系后方可查看代理价与分销目录。",
        )
    )

    # PLR/MRR 资产库
    registry.register(
        ShopifyProductsAdapter(
            SourceMeta(
                source_id="resellready",
                display_name="ResellReady PLR (resellready.co)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://resellready.co",
                monetization_mode="buyout_plr",
                compliance_zone="compliant",
                requires_proxy=True,
                notes="海外 PLR/MRR 数字模板商店，原生支持 Shopify /products.json 全量拉取。",
            ),
            base_url="https://resellready.co",
        )
    )
    registry.register(
        ShopifyProductsAdapter(
            SourceMeta(
                source_id="systemdigitalstudio",
                display_name="System Digital Studio (systemdigitalstudio.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://systemdigitalstudio.com",
                monetization_mode="buyout_plr",
                compliance_zone="compliant",
                requires_proxy=True,
                notes="海外 PLR/MRR 模板商店，原生支持 Shopify /products.json 全量拉取。",
            ),
            base_url="https://systemdigitalstudio.com",
        )
    )
    registry.register(
        CredentialOrProbeAdapter(
            SourceMeta(
                source_id="boundlessplr",
                display_name="BoundlessPLR (boundlessplr.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://boundlessplr.com",
                monetization_mode="buyout_plr",
                compliance_zone="compliant",
                default_enabled=False,
                requires_proxy=True,
                notes="实测通过当前出口返回 RemoteProtocolError (服务器主动断开连接)。",
            ),
            requirements_to_unblock="更换海外节点或在正常浏览器访问 boundlessplr.com 核实站点实时可用性。",
            default_blocker_status=FetchStatus.UNREACHABLE,
        )
    )
    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="idplr",
                display_name="IDPLR (idplr.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://www.idplr.com",
                monetization_mode="buyout_plr",
                compliance_zone="compliant",
                requires_proxy=True,
                notes="12,130+ PLR/MRR 库；公开首页直接解析带价 article.mc-card 资产及 /pricing 会员计划。",
            ),
            target_urls=["https://www.idplr.com", "https://www.idplr.com/pricing"],
            category="plr_assets",
            default_currency="USD",
            allow_spa_render=True,
            custom_parser=_parse_idplr,
        )
    )
    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="plr_me",
                display_name="PLR.me (plr.me)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://www.plr.me",
                monetization_mode="buyout_plr",
                compliance_zone="compliant",
                requires_proxy=True,
                notes="海外教练/内容营销 PLR 资源库，按点数计费（支持良性 SPA 渲染读取定价）。",
            ),
            target_urls=["https://www.plr.me/pricing", "https://www.plr.me/resources"],
            category="plr_assets",
            default_currency="USD",
            allow_spa_render=True,
        )
    )

    # 联盟目录与数字产品市场（启用通用定价与良性 SPA 只读渲染回退）
    registry.register(
        CredentialOrProbeAdapter(
            SourceMeta(
                source_id="partnershare",
                display_name="PartnerShare (partnershare.net)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://www.partnershare.net",
                monetization_mode="cps_affiliate",
                compliance_zone="compliant",
                requires_auth=True,
                auth_fields=["conversion_token"],
                notes="少有支持支付宝结算的国内+出海 SaaS 联盟（含 302.AI/AdsPower/站酷海洛）；完整列表 API 需 conversion_token。",
            ),
            probe_url="https://www.partnershare.net/saas/",
            fallback_urls=["https://www.partnershare.net"],
            requirements_to_unblock="免费注册 https://www.partnershare.net 推广者账号并在后台获取 conversion_token，写入 config.local.json -> supply.sources.partnershare.conversion_token。",
            public_parser=_parse_partnershare,
        )
    )
    for sid, name, url, note in [
        ("affiliate_watch", "Affiliate.Watch (affiliate.watch)", "https://affiliate.watch", "前端 SPA 动态加载联盟目录，启用良性 SPA 只读渲染尝试抓取。"),
        ("anderro", "Anderro (anderro.com)", "https://anderro.com", "首页展示商家入驻与目录入口，启用良性 SPA/通用卡片解析。"),
        ("whop", "Whop Marketplace (whop.com)", "https://whop.com/discover/", "Marketplace 列表由客户端加载，启用良性 SPA 只读渲染提取公开带价商品。"),
        ("digistore24", "Digistore24 (digistore24.com)", "https://www.digistore24.com/en/home", "具体商品与 50%~100% 佣金清单主要位于推广后台，官网支持通用提取尝试。"),
        ("gumroad", "Gumroad Discover (gumroad.com)", "https://gumroad.com/discover", "Discover 列表由前端动态加载，启用良性 SPA 只读渲染提取公开带价商品。"),
    ]:
        registry.register(
            CredentialOrProbeAdapter(
                SourceMeta(
                    source_id=sid,
                    display_name=name,
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=url,
                    monetization_mode="cps_affiliate",
                    compliance_zone="compliant",
                    requires_proxy=True,
                    notes=note,
                ),
                requirements_to_unblock=f"需在 {url} 注册推广者账号进后台浏览 Marketplace，或在正常浏览器访问动态目录。",
                default_blocker_status=FetchStatus.NO_PUBLIC_CATALOG,
                allow_spa_render=True,
                use_generic_pricing_fallback=True,
                default_category="software",
                default_currency="USD",
            )
        )

    # 大型国际联盟网络与 MoR
    gated_networks = [
        ("partnerstack", "PartnerStack (partnerstack.com)", "https://partnerstack.com", ["api_key"],
         "注册 PartnerStack 推广者账号并完成资料审核后，在 Marketplace 查看各 SaaS 佣金并申请合作。", "core_high_value", ""),
        ("impact", "Impact.com (impact.com)", "https://impact.com", ["account_sid", "auth_token"],
         "注册 Impact 媒体账号（需填网站/社媒流量载体），审核通过后可在后台开通 Catalog/Products API。", "core_high_value", ""),
        ("cj", "CJ Affiliate (cj.com)", "https://www.cj.com", ["developer_key"],
         "注册 CJ Publisher 并通过广告主审核后，调用 CJ Product Search / Link Search GraphQL API。", "core_high_value", ""),
        ("awin", "Awin (awin.com)", "https://www.awin.com", ["api_token"],
         "注册 Awin Publisher（新号通常需 $1/$5 验证金可退），通过广告主审核后使用 Publisher API。", "core_high_value", ""),
        ("clickbank", "ClickBank (clickbank.com)", "https://www.clickbank.com", ["api_key"],
         "注册 ClickBank 账号并进入 Affiliate Marketplace 查看高佣数字产品与 HopLink。", "core_high_value", ""),
        ("jvzoo", "JVZoo (jvzoo.com)", "https://www.jvzoo.com", ["api_key"],
         "注册 JVZoo Affiliate 账号并逐款向卖家申请推广审批。", "core_high_value", ""),
        ("warriorplus", "WarriorPlus (warriorplus.com)", "https://warriorplus.com", ["api_key"],
         "注册 WarriorPlus 账号并在 Offers 后台查看佣金与申请推广权限。", "core_high_value", ""),
        ("freemius", "Freemius (freemius.com)", "https://freemius.com", ["api_key"],
         "Freemius 主打独立软件 MoR 收款，非通用选品市场。", "commodity_excluded", "定位为软件收银 MoR 基础设施，无通用选品货源池"),
        ("paddle", "Paddle (paddle.com)", "https://www.paddle.com", ["api_key"],
         "Paddle 为软件收款 MoR 基础设施，不提供统一大众选品采购市场。", "commodity_excluded", "定位为软件收银 MoR 基础设施，无通用选品货源池"),
    ]
    for sid, name, url, af, req, tier, ex_reason in gated_networks:
        registry.register(
            CredentialOrProbeAdapter(
                SourceMeta(
                    source_id=sid,
                    display_name=name,
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=url,
                    monetization_mode="cps_affiliate",
                    compliance_zone="compliant",
                    default_enabled=False,
                    value_tier=tier,
                    exclusion_reason=ex_reason,
                    requires_proxy=True,
                    requires_auth=True,
                    auth_fields=af,
                    notes="海外联盟网络/MoR；提现建议 PayPal->PingPong 或 Payoneer。",
                ),
                requirements_to_unblock=req,
            )
        )

    # 创意素材与软件订阅官网定价页
    creative_pricing = [
        ("envato", "Envato Elements (elements.envato.com)", "https://elements.envato.com/pricing", True, "USD", "software", "core_high_value", "", _parse_envato_pricing, False),
        ("hellorf", "站酷海洛 (hellorf.com)", "https://www.hellorf.com/pricing", False, "CNY", "software", "core_high_value", "", None, True),
        ("gaoding", "稿定设计 (gaoding.com)", "https://www.gaoding.com", False, "CNY", "software", "core_high_value", "", None, False),
        ("creativemarket", "Creative Market (creativemarket.com)", "https://creativemarket.com", True, "USD", "software", "core_high_value", "", None, False),
        ("appsumo", "AppSumo (appsumo.com)", "https://appsumo.com", True, "USD", "software", "core_high_value", "", None, False),
        ("ui8", "UI8 (ui8.net)", "https://ui8.net", True, "USD", "software", "core_high_value", "", None, False),
        ("shutterstock", "Shutterstock (shutterstock.com)", "https://www.shutterstock.com/pricing", True, "USD", "software", "core_high_value", "", None, False),
        ("artlist", "Artlist (artlist.io)", "https://artlist.io/pricing", True, "USD", "software", "core_high_value", "", None, False),
        ("epidemic", "Epidemic Sound (epidemicsound.com)", "https://www.epidemicsound.com/pricing/", True, "USD", "software", "core_high_value", "", None, True),
        ("adobe", "Adobe Creative Cloud (adobe.com)", "https://www.adobe.com/creativecloud/plans.html", True, "USD", "software", "core_high_value", "", None, False),
        ("canva", "Canva (canva.com)", "https://www.canva.com/pricing/", True, "USD", "software", "core_high_value", "", None, False),
        ("setapp", "Setapp (setapp.com)", "https://setapp.com/pricing", True, "USD", "software", "core_high_value", "", None, False),
        ("fiverr", "Fiverr (fiverr.com)", "https://www.fiverr.com", True, "USD", "cps_promo", "commodity_excluded", "零散外包众包服务平台（非标准化高信息差虚拟品，且首页无报价并强风控）", None, False),
    ]
    for sid, name, url, px, cur, cat, tier, ex_reason, parser, spa in creative_pricing:
        registry.register(
            PricingPageAdapter(
                SourceMeta(
                    source_id=sid,
                    display_name=name,
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=url,
                    monetization_mode="cps_affiliate",
                    compliance_zone="compliant",
                    default_enabled=(tier == "core_high_value"),
                    value_tier=tier,
                    exclusion_reason=ex_reason,
                    requires_proxy=px,
                    notes="正版设计/音视频素材或 SaaS 订阅官网；配合内容教程走 CPS 推广。",
                ),
                target_urls=[url],
                category=cat,
                default_currency=cur,
                allow_spa_render=spa,
                custom_parser=parser,
            )
        )

    registry.register(StackSocialAdapter())

    # 海外高折扣正版终身买断（LTD）特惠站
    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="dealmirror",
                display_name="DealMirror (dealmirror.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://dealmirror.com",
                monetization_mode="cps_affiliate",
                compliance_zone="compliant",
                requires_proxy=True,
                notes="海外 SaaS 与 AI 工具终身买断特惠站，高佣 CPS（首页直采 50+ 买断特惠 SKU）。",
            ),
            target_urls=["https://dealmirror.com"],
            category="software",
            default_currency="USD",
            custom_parser=_parse_dealmirror,
        )
    )

    # 新增：网站模板/源码脚本市场与正版 VPN/隐私安全软件订阅
    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="themeforest",
                display_name="ThemeForest (themeforest.net)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://themeforest.net/popular_item/by_category?category=wordpress",
                monetization_mode="cps_affiliate",
                compliance_zone="compliant",
                requires_proxy=True,
                notes="Envato 旗下全球最大 WordPress 主题与网站模板市场（高单价商业源码模板 CPS）。",
            ),
            target_urls=["https://themeforest.net/popular_item/by_category?category=wordpress"],
            category="software",
            default_currency="USD",
            custom_parser=_parse_envato_market,
        )
    )
    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="codecanyon",
                display_name="CodeCanyon (codecanyon.net)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://codecanyon.net/popular_item/by_category?category=php-scripts",
                monetization_mode="cps_affiliate",
                compliance_zone="compliant",
                requires_proxy=True,
                notes="Envato 旗下 PHP/JS 成品脚本、SaaS 源码与插件市场（高毛利可二次打包/CPS）。",
            ),
            target_urls=["https://codecanyon.net/popular_item/by_category?category=php-scripts"],
            category="software",
            default_currency="USD",
            custom_parser=_parse_envato_market,
        )
    )
    for sid, name, url, note in [
        ("proton", "Proton (proton.me)", "https://proton.me/pricing", "Proton VPN / Mail / Drive / Pass 隐私套件官方订阅，高佣 CPS。"),
        ("adguard", "AdGuard (adguard.com)", "https://adguard.com/en/license.html", "AdGuard 广告拦截与 VPN 年度/终身买断授权。"),
        ("bitwarden", "Bitwarden (bitwarden.com)", "https://bitwarden.com/pricing/", "开源密码管理器官方个人与团队付费方案。"),
        ("surfshark", "Surfshark VPN (surfshark.com)", "https://surfshark.com/pricing", "海外高佣 VPN 与隐私安全订阅官方定价。"),
    ]:
        registry.register(
            PricingPageAdapter(
                SourceMeta(
                    source_id=sid,
                    display_name=name,
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=url,
                    monetization_mode="cps_affiliate",
                    compliance_zone="compliant",
                    requires_proxy=True,
                    notes=note,
                ),
                target_urls=[url],
                category="software",
                default_currency="USD",
                allow_spa_render=True,
            )
        )
