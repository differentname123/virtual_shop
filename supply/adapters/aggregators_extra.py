# -*- coding: utf-8 -*-
"""扩展高覆盖聚合比价雷达适配器（卡网大全、全渠搜、Aibijia、AI价网全库、9aipay、TokenPrice、GPU价网、eSIMs.io）。"""
from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from supply.base import (
    BaseSourceAdapter,
    clean_text,
    html_to_markdown,
    infer_digital_category,
    parse_html_soup,
    parse_price_and_currency,
    stable_id,
    utc_now_iso,
)
from supply.http_client import SupplyHttpClient
from supply.protocols.html_catalog import extract_next_rsc_payloads
from supply.registry import AdapterRegistry
from supply.schema import FetchStatus, SourceFetchResult, SourceMeta, SupplyOffer

_SEC1 = 1
_SEC1_NAME = "AI 比价雷达、卡网聚合与公开 JSON 货源"
_SEC5 = 5
_SEC5_NAME = "AI 工具、AI 中转、算力云与海外流媒体合租"
_SEC6 = 6
_SEC6_NAME = "云主机、VPS、域名、SSL、代理 IP、指纹浏览器、接码与 eSIM"

_DOMAIN_HOST_RE = re.compile(r"^[a-z0-9.-]+\.[a-z]{2,}$", re.I)


def _extract_domain(url: str) -> str:
    if not url:
        return ""
    host = urlparse(url).netloc.lower().strip()
    if host.startswith("www."):
        host = host[4:]
    return host


def _strip_utm(url: str) -> str:
    if not url:
        return ""
    try:
        parsed = urlparse(url)
        kept = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if not k.lower().startswith("utm_")]
        return urlunparse(parsed._replace(query=urlencode(kept)))
    except Exception:
        return url


def _parse_all_markdown_tables(md_text: str) -> list[list[dict[str, str]]]:
    """按连续表格块分别解析多段 Markdown 表格，保留每张表各自的表头列名。"""
    tables: list[list[dict[str, str]]] = []
    block: list[str] = []

    def _flush() -> None:
        if len(block) >= 3:
            headers = [clean_text(c) for c in block[0].strip("|").split("|")]
            parsed: list[dict[str, str]] = []
            for ln in block[2:]:
                if set(ln.replace("|", "").replace("-", "").replace(":", "").strip()) == set():
                    continue
                cols = [clean_text(c) for c in ln.strip("|").split("|")]
                if len(cols) < len(headers):
                    cols.extend([""] * (len(headers) - len(cols)))
                parsed.append(dict(zip(headers, cols[: len(headers)])))
            if parsed:
                tables.append(parsed)
        block.clear()

    for raw_ln in (md_text or "").splitlines():
        s = raw_ln.strip()
        if s.startswith("|") and s.endswith("|"):
            block.append(s)
        else:
            _flush()
    _flush()
    return tables


def _extract_ratio_value(raw: str) -> Optional[float]:
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*x\b", str(raw or ""), re.I)
    if m:
        return float(m.group(1))
    return None


class CardNavAdapter(BaseSourceAdapter):
    """卡网大全 CardNav（cardnav.xyz）：遍历 llms.txt 全品类 SSR 报价表并直取原店链接。"""

    meta = SourceMeta(
        source_id="cardnav",
        display_name="卡网大全 CardNav (cardnav.xyz)",
        section=_SEC1,
        section_name=_SEC1_NAME,
        homepage="https://cardnav.xyz",
        monetization_mode="radar_reference",
        compliance_zone="isolated_grey",
        notes="聚合 1,095+ 家卡网、5.3万+ AI/软件/会员/代理/接码商品，91 个品类 SSR 直出且附直达原店铺外链。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        llms_resp = client.get("https://cardnav.xyz/llms.txt", auto_proxy_fallback=True)
        if not llms_resp.ok:
            return self.result_from_http_failure(llms_resp, method="ssr_html")

        cats: list[str] = []
        seen_cats: set[str] = set()
        for m in re.finditer(r"https?://cardnav\.xyz/market/category/([a-zA-Z0-9_-]+)", llms_resp.text):
            slug = m.group(1).strip()
            if slug and slug not in seen_cats:
                seen_cats.add(slug)
                cats.append(slug)

        if not cats:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="ssr_html",
                used_proxy=llms_resp.used_proxy,
                http_status=llms_resp.status_code,
                blocker_type="empty_category_list",
                blocker_detail="llms.txt 中未提取到 /market/category/ 品类",
            )

        def _fetch_cat(slug: str) -> tuple[bool, list[SupplyOffer]]:
            cat_url = f"https://cardnav.xyz/market/category/{slug}"
            c = SupplyHttpClient(timeout=15.0, max_retries=1) if isinstance(client, SupplyHttpClient) else None
            active_client = c if c is not None else client
            out: list[SupplyOffer] = []
            try:
                r = active_client.get(cat_url, use_proxy=llms_resp.used_proxy)
                if not r.ok:
                    return (False, out)
                tr_chunks = re.findall(r"<tr\b[^>]*>.*?</tr>", r.text, re.S)
                for chunk in tr_chunks:
                    tr = parse_html_soup(chunk).find("tr")
                    if tr is None:
                        continue

                    # 优先匹配 CardNav 真实 semantic class（序号列为 <th scope="row">）
                    prod_td = tr.select_one("td.flat-product-cell")
                    price_td = tr.select_one("td.flat-price-cell")
                    status_td = tr.select_one("td.flat-status-cell")
                    score_td = tr.select_one("td.data-table-product-score-cell")
                    plat_td = tr.select_one("td.flat-platform-cell")
                    merch_td = tr.select_one("td.flat-merchant-cell")
                    refresh_td = tr.select_one("td.flat-refresh-cell")

                    if prod_td is None or price_td is None:
                        cells = tr.find_all(["th", "td"])
                        if len(cells) < 7 or tr.find("td") is None:
                            continue
                        idx_cell = cells[0]
                        prod_td = cells[1]
                        price_td = cells[2]
                        status_td = cells[3]
                        score_td = cells[4]
                        plat_td = cells[5]
                        merch_td = cells[6]
                        refresh_td = cells[7] if len(cells) > 7 else None
                    else:
                        idx_cell = tr.find("th")

                    link_el = prod_td.select_one("a.product-link") or prod_td.find("a", href=True)
                    buy_url = _strip_utm(clean_text(link_el["href"])) if link_el else cat_url
                    if link_el is not None:
                        raw_title = clean_text(link_el.get("data-umami-event-name") or link_el.get_text(" ", strip=True))
                    else:
                        raw_title = clean_text(prod_td.get_text(" ", strip=True))
                    rank_txt = clean_text(idx_cell.get_text(" ", strip=True)) if idx_cell else ""
                    if rank_txt.isdigit() and raw_title.startswith(rank_txt + " "):
                        raw_title = raw_title[len(rank_txt) + 1 :].strip()
                    if not raw_title:
                        continue

                    pv, pmax, ccy, pt = parse_price_and_currency(price_td.get_text(" ", strip=True), default_currency="CNY")
                    if pv is None:
                        continue

                    stk_txt = clean_text(status_td.get_text(" ", strip=True)) if status_td else ""
                    in_stock = True if "有货" in stk_txt else (False if "无货" in stk_txt or "缺货" in stk_txt else None)
                    score = clean_text(score_td.get_text(" ", strip=True)) if score_td else ""
                    platform = clean_text(plat_td.get_text(" ", strip=True)) if plat_td else ""

                    merch_a = merch_td.find("a") if merch_td else None
                    shop_name = clean_text(merch_a.get_text(" ", strip=True)) if merch_a else (clean_text(merch_td.get_text(" ", strip=True)) if merch_td else "")
                    shop_href = urljoin("https://cardnav.xyz", str(merch_a.get("href") or "")) if merch_a else ""
                    refresh_time_el = refresh_td.select_one("time[datetime]") if refresh_td else None
                    updated_at = str(refresh_time_el.get("datetime") or "").strip() if refresh_time_el else ""
                    refresh_txt = clean_text(refresh_td.get_text(" ", strip=True)) if refresh_td else ""
                    shop_domain = _extract_domain(buy_url)
                    if shop_domain == "cardnav.xyz":
                        shop_domain = ""

                    out.append(
                        self.make_offer(
                            external_id=stable_id(buy_url, raw_title, shop_name),
                            title=raw_title,
                            fetched_at=now,
                            summary=f"品类[{slug}] | 商家: {shop_name or '-'} ({platform or '-'}) | 评分: {score or '-'}",
                            raw_category=slug,
                            category=infer_digital_category(f"{slug} {raw_title}", default="digital_goods"),
                            price=pv,
                            price_max=pmax,
                            price_text=pt,
                            currency=ccy,
                            in_stock=in_stock,
                            url=buy_url,
                            shop_name=shop_name,
                            tags=[slug] + ([platform] if platform else []),
                            specs={
                                "category_slug": slug,
                                "platform": platform,
                                "score": score,
                                "shop_profile": shop_href,
                                "shop_domain": shop_domain,
                                "refresh_hint": refresh_txt,
                            },
                            source_updated_at=updated_at,
                        )
                    )
                return (True, out)
            finally:
                if c is not None:
                    c.close()

        seen_offers: dict[str, SupplyOffer] = {}
        ok_cats = 0
        target_cats = cats[:120]
        with ThreadPoolExecutor(max_workers=6) as pool:
            for ok, batch in pool.map(_fetch_cat, target_cats):
                if ok:
                    ok_cats += 1
                for off in batch:
                    seen_offers.setdefault(off.external_id, off)

        offers = list(seen_offers.values())
        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="ssr_html",
                used_proxy=llms_resp.used_proxy,
                http_status=llms_resp.status_code,
                blocker_type="empty_cardnav_offers",
                blocker_detail="CardNav 品类页未解析到有效报价",
            )

        return self.make_result(
            status=FetchStatus.OK if ok_cats == len(target_cats) else FetchStatus.PARTIAL,
            offers=offers,
            is_complete_snapshot=(ok_cats == len(target_cats)),
            method="ssr_html",
            used_proxy=llms_resp.used_proxy,
            http_status=llms_resp.status_code,
            data_quality_notes=f"遍历 {ok_cats}/{len(target_cats)} 个 CardNav 品类页，去重入库 {len(offers)} 条报价",
            fetched_at=now,
        )


_QUANQUSOU_SALES_RE = re.compile(r"^\s*[\d.]+\s*万?\+?\s*人?付款\s*$")


class QuanQuSouAdapter(BaseSourceAdapter):
    """全渠搜（quanqusou.com）：抓取 llms.txt 全部 54 个细类目 SSR 报价表及原店铺外链。"""

    meta = SourceMeta(
        source_id="quanqusou",
        display_name="全渠搜 (quanqusou.com)",
        section=_SEC1,
        section_name=_SEC1_NAME,
        homepage="https://quanqusou.com",
        monetization_mode="radar_reference",
        compliance_zone="isolated_grey",
        notes="按细类目直接输出 16688/链动小铺/独角数卡等在售商品、库存、质保、销量与直达买链（含 Apple ID/接码/AI）。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        llms_resp = client.get("https://quanqusou.com/llms.txt", auto_proxy_fallback=True)
        if not llms_resp.ok:
            return self.result_from_http_failure(llms_resp, method="ssr_html")

        channels: list[str] = []
        seen_ch: set[str] = set()
        for m in re.finditer(r"https?://quanqusou\.com/channels/([a-zA-Z0-9_-]+)", llms_resp.text):
            ch = m.group(1).strip()
            if ch and ch not in seen_ch:
                seen_ch.add(ch)
                channels.append(ch)

        if not channels:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="ssr_html",
                used_proxy=llms_resp.used_proxy,
                http_status=llms_resp.status_code,
                blocker_type="empty_channel_list",
                blocker_detail="llms.txt 中未解析到 /channels/ 类目",
            )

        def _fetch_ch(ch: str) -> tuple[bool, list[SupplyOffer]]:
            ch_url = f"https://quanqusou.com/channels/{ch}"
            c = SupplyHttpClient(timeout=15.0, max_retries=1) if isinstance(client, SupplyHttpClient) else None
            active_client = c if c is not None else client
            out: list[SupplyOffer] = []
            try:
                r = active_client.get(ch_url, use_proxy=llms_resp.used_proxy)
                if not r.ok:
                    return (False, out)
                chunks = re.findall(r'<tr\b[^>]*id="raw_[^"]*"[^>]*>.*?</tr>', r.text, re.S)
                for chunk in chunks:
                    tr = parse_html_soup(chunk).find("tr")
                    if tr is None:
                        continue
                    raw_id = str(tr.get("id") or "").strip()
                    data_plat = clean_text(tr.get("data-platform") or "")
                    data_cat = clean_text(tr.get("data-category") or "")

                    price_el = tr.select_one(".price")
                    if price_el is None:
                        continue
                    pv, pmax, ccy, pt = parse_price_and_currency(price_el.get_text(" ", strip=True), default_currency="CNY")
                    if pv is None:
                        continue

                    sales_nodes = [
                        clean_text(n.get_text(" ", strip=True))
                        for n in tr.select(".source-sales-text")
                    ]
                    sales_parts: list[str] = []
                    detail_parts: list[str] = []
                    for node_txt in sales_nodes:
                        if not node_txt:
                            continue
                        if _QUANQUSOU_SALES_RE.match(node_txt):
                            sales_parts.append(node_txt)
                        else:
                            detail_parts.append(node_txt)
                    orig_title = detail_parts[0] if detail_parts else ""
                    prod_title_el = tr.select_one(".product-title")
                    short_title = clean_text(prod_title_el.get_text(" ", strip=True)) if prod_title_el else ""
                    if short_title and orig_title:
                        sl, ol = short_title.lower(), orig_title.lower()
                        if sl in ol:
                            title = orig_title
                        elif ol in sl:
                            title = short_title
                        else:
                            title = f"{short_title} | {orig_title}"
                    else:
                        title = short_title or orig_title
                    if not title:
                        continue
                    sales_hint = sales_parts[-1] if sales_parts else ""

                    inv_el = tr.select_one(".inventory-column")
                    inv_txt = clean_text(inv_el.get_text(" ", strip=True)) if inv_el else ""
                    in_stock = True if "有货" in inv_txt else (False if "缺货" in inv_txt or "无货" in inv_txt else None)
                    stock_cnt = None
                    m_stk = re.search(r"库存\s*(\d+)", inv_txt)
                    if m_stk:
                        stock_cnt = int(m_stk.group(1))

                    merch_el = tr.select_one(".merchantcell")
                    shop_name = clean_text(merch_el.get_text(" ", strip=True)) if merch_el else ""
                    war_el = tr.select_one(".warrantybadge")
                    warranty = clean_text(war_el.get_text(" ", strip=True)) if war_el else ""
                    upd_el = tr.select_one(".updated")
                    updated_at = clean_text(upd_el.get_text(" ", strip=True)) if upd_el else ""
                    buy_el = tr.select_one("a.open")
                    buy_url = clean_text(buy_el.get("href") or "") if buy_el else ch_url
                    shop_domain = _extract_domain(buy_url)
                    if shop_domain == "quanqusou.com":
                        shop_domain = ""

                    ext_id = raw_id or stable_id(buy_url, title, shop_name)
                    out.append(
                        self.make_offer(
                            external_id=ext_id,
                            title=title,
                            fetched_at=now,
                            summary=f"类目[{data_plat or ch}] | 店铺: {shop_name or '-'} | {sales_hint or '-'} | 质保: {warranty or '-'}",
                            raw_category=f"{data_plat or ch} ({data_cat})" if data_cat else (data_plat or ch),
                            category=infer_digital_category(f"{data_plat} {ch} {title}", default="digital_goods"),
                            price=pv,
                            price_max=pmax,
                            price_text=pt,
                            currency=ccy,
                            in_stock=in_stock,
                            stock_count=stock_cnt,
                            warranty=warranty,
                            url=buy_url,
                            shop_name=shop_name,
                            tags=[ch] + ([data_plat] if data_plat else []),
                            specs={
                                "channel": ch,
                                "data_platform": data_plat,
                                "shop_domain": shop_domain,
                                "sales_hint": sales_hint,
                            },
                            source_updated_at=updated_at,
                        )
                    )
                return (True, out)
            finally:
                if c is not None:
                    c.close()

        seen_offers: dict[str, SupplyOffer] = {}
        ok_ch = 0
        target_ch = channels[:80]
        with ThreadPoolExecutor(max_workers=6) as pool:
            for ok, batch in pool.map(_fetch_ch, target_ch):
                if ok:
                    ok_ch += 1
                for off in batch:
                    seen_offers.setdefault(off.external_id, off)

        offers = list(seen_offers.values())
        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="ssr_html",
                used_proxy=llms_resp.used_proxy,
                http_status=llms_resp.status_code,
                blocker_type="empty_quanqusou_offers",
                blocker_detail="全渠搜频道页未解析到有效报价",
            )

        return self.make_result(
            status=FetchStatus.OK if ok_ch == len(target_ch) else FetchStatus.PARTIAL,
            offers=offers,
            is_complete_snapshot=(ok_ch == len(target_ch)),
            method="ssr_html",
            used_proxy=llms_resp.used_proxy,
            http_status=llms_resp.status_code,
            data_quality_notes=f"遍历 {ok_ch}/{len(target_ch)} 个全渠搜频道，去重入库 {len(offers)} 条报价",
            fetched_at=now,
        )


class AiBiJiaAdapter(BaseSourceAdapter):
    """Aibijia（aibijia.org）：单页直采全站 200+ AI 订阅比价卡片及原站链接。"""

    meta = SourceMeta(
        source_id="aibijia",
        display_name="Aibijia 比价 (aibijia.org)",
        section=_SEC1,
        section_name=_SEC1_NAME,
        homepage="https://aibijia.org",
        monetization_mode="radar_reference",
        compliance_zone="isolated_grey",
        notes="GitHub 开源热门 AI 比价站，单页直出 200+ 条在售卡网报价（含店名/平台/直达链接）。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://aibijia.org/", auto_proxy_fallback=True)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="ssr_html")

        cards = re.findall(r'<a\b[^>]*class="offer"[^>]*>.*?</a>', resp.text, re.S)
        offers: list[SupplyOffer] = []
        seen_ids: set[str] = set()
        for chunk in cards:
            a = parse_html_soup(chunk).find("a")
            if a is None:
                continue
            buy_url = clean_text(a.get("href") or "")
            model_attr = clean_text(a.get("data-outbound-model") or "")
            title_el = a.select_one(".offer-title")
            title = clean_text(title_el.get_text(" ", strip=True)) if title_el else clean_text(a.get("data-outbound-link-label") or "")
            if not title:
                continue
            price_el = a.select_one(".platform-price")
            if price_el is None:
                continue
            pv, pmax, ccy, pt = parse_price_and_currency(price_el.get_text(" ", strip=True), default_currency="CNY")
            if pv is None:
                continue

            shop_el = a.select_one(".offer-store-name-source")
            plat_el = a.select_one(".offer-store-name-platform")
            shop_name = clean_text(shop_el.get_text(" ", strip=True)) if shop_el else ""
            platform = clean_text(plat_el.get_text(" ", strip=True)) if plat_el else ""
            shop_domain = _extract_domain(buy_url)
            if shop_domain == "aibijia.org":
                shop_domain = ""

            ext_id = stable_id(buy_url, title, shop_name)
            if ext_id in seen_ids:
                continue
            seen_ids.add(ext_id)
            offers.append(
                self.make_offer(
                    external_id=ext_id,
                    title=title,
                    fetched_at=now,
                    summary=f"模型[{model_attr or '-'}] | 店铺: {shop_name or '-'} ({platform or '-'})",
                    raw_category=model_attr or "AI订阅比价",
                    category=infer_digital_category(f"{model_attr} {title}", default="ai_subscription"),
                    price=pv,
                    price_max=pmax,
                    price_text=pt,
                    currency=ccy,
                    in_stock=True,
                    url=buy_url or "https://aibijia.org",
                    shop_name=shop_name,
                    tags=[t for t in (model_attr, platform) if t],
                    specs={"model": model_attr, "platform": platform, "shop_domain": shop_domain},
                )
            )

        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="ssr_html",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="empty_aibijia_cards",
                blocker_detail="未从 aibijia.org 解析到 <a class='offer'> 报价卡片",
            )

        return self.make_result(
            status=FetchStatus.OK,
            offers=offers,
            is_complete_snapshot=True,
            method="ssr_html",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"直采 Aibijia 首页 {len(offers)} 条实时卡网报价",
            fetched_at=now,
        )


class TokenPriceAdapter(BaseSourceAdapter):
    """TokenPrice（tokenprice.cc）：拉取 4,000+ API 中转站系列排行榜与 240 个模型最低 token 价 Markdown 数据。"""

    meta = SourceMeta(
        source_id="tokenprice",
        display_name="TokenPrice 中转比价 (tokenprice.cc)",
        section=_SEC5,
        section_name=_SEC5_NAME,
        homepage="https://tokenprice.cc",
        monetization_mode="radar_reference",
        compliance_zone="isolated_grey",
        notes="OpenPrice 姊妹站：收录 4,106+ 家在线 API 中转站实际倍率、可用率、Claude Code/Codex 专项价与 240 个热门模型每百万 token 最低价。",
    )

    _SERIES = ("claude", "gpt", "gemini", "grok", "deepseek", "glm", "kimi", "qwen", "claude-code", "codex", "new")

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        urls = [f"https://tokenprice.cc/md/relay/{s}.md" for s in self._SERIES] + [
            "https://tokenprice.cc/md/llm-gateway/models.md"
        ]

        def _fetch_one(u: str) -> tuple[str, bool, bool, int, str]:
            c = SupplyHttpClient(timeout=15.0, max_retries=1) if isinstance(client, SupplyHttpClient) else None
            active_client = c if c is not None else client
            try:
                r = active_client.get(u, auto_proxy_fallback=True)
                return (u, r.ok, bool(r.used_proxy), int(r.status_code or 0), r.text if r.ok else "")
            finally:
                if c is not None:
                    c.close()

        fetched: list[tuple[str, bool, bool, int, str]] = []
        with ThreadPoolExecutor(max_workers=6) as pool:
            fetched = list(pool.map(_fetch_one, urls))

        ok_pages = [x for x in fetched if x[1]]
        if not ok_pages:
            first = fetched[0]
            return self.make_result(
                status=FetchStatus.UNREACHABLE,
                method="markdown_feed",
                used_proxy=first[2],
                http_status=first[3] or None,
                blocker_type="unreachable",
                blocker_detail="TokenPrice 全部 Markdown 榜单请求失败",
            )

        used_proxy = any(x[2] for x in ok_pages)
        offers_by_id: dict[str, SupplyOffer] = {}

        for u, ok, _, _, text in ok_pages:
            if not ok or not text:
                continue
            tables = _parse_all_markdown_tables(text)
            if u.endswith("/models.md"):
                for tbl in tables:
                    for row in tbl:
                        m_name = row.get("模型") or ""
                        m_id = row.get("模型 ID") or ""
                        if not m_id:
                            continue
                        pv, pmax, ccy, pt = parse_price_and_currency(row.get("最低输入") or "", default_currency="CNY")
                        out_p = row.get("同一报价的输出") or "-"
                        sites_n = row.get("有效报价站点") or "-"
                        ratio_off = row.get("约官方价") or "-"
                        ext_id = f"model:{m_id}"
                        offers_by_id.setdefault(
                            ext_id,
                            self.make_offer(
                                external_id=ext_id,
                                title=f"{m_name or m_id} ({m_id}) 中转最低输入/1M",
                                fetched_at=now,
                                summary=f"有效站点 {sites_n} 家 | 最低输入 {pt or '-'} | 同报输出 {out_p} | 约官方 {ratio_off}",
                                raw_category="API中转模型最低价",
                                category="ai_api",
                                price=pv,
                                price_max=pmax,
                                price_text=pt,
                                currency=ccy,
                                in_stock=True,
                                delivery_mode="api_relay",
                                url=row.get("各站价格") or "https://tokenprice.cc/llm-gateway/models",
                                specs={"model_id": m_id, "sites": sites_n, "output_price": out_p, "vs_official": ratio_off},
                            ),
                        )
                continue

            series = u.rsplit("/", 1)[-1].removesuffix(".md")
            for tbl in tables:
                for row in tbl:
                    site_name = row.get("站点") or ""
                    raw_host = row.get("网址") or ""
                    if not site_name or not raw_host:
                        continue
                    domain = _extract_domain(raw_host if "://" in raw_host else f"https://{raw_host}")
                    if not domain or not _DOMAIN_HOST_RE.match(domain):
                        continue

                    ratio_str = row.get("实际倍率") or row.get("最低倍率") or ""
                    ratio_val = _extract_ratio_value(ratio_str)
                    pv: Optional[float] = ratio_val
                    pt = ratio_str
                    ccy = "CNY" if ratio_val is not None else ""
                    cycle = "topup_ratio" if ratio_val is not None else ""

                    if pv is None:
                        # claude-code / codex 专项榜以人民币/百万token标价
                        for col_k, col_v in row.items():
                            if "输入" in col_k and col_v and col_v != "—":
                                p_parsed, _, c_parsed, pt_parsed = parse_price_and_currency(col_v, default_currency="CNY")
                                if p_parsed is not None:
                                    pv, ccy, pt, cycle = p_parsed, c_parsed, pt_parsed, "per_1m_input"
                                    break
                    if pv is None:
                        continue

                    uptime = row.get("可用性") or ""
                    model_cnt = row.get("模型数") or ""
                    days = row.get("收录天数") or ""
                    detail_url = row.get("详情") or f"https://tokenprice.cc/llm-gateway/{domain.replace('.', '-')}"
                    ext_id = f"relay:{series}:{domain}"
                    offers_by_id.setdefault(
                        ext_id,
                        self.make_offer(
                            external_id=ext_id,
                            title=f"[{series}] {site_name} ({domain})",
                            fetched_at=now,
                            summary=f"系列: {series} | 倍率/单价: {pt or '-'} | 可用性: {uptime or '-'} | 模型数: {model_cnt or '-'}",
                            raw_category=f"API中转-{series}",
                            category="ai_api",
                            price=pv,
                            price_text=pt,
                            currency=ccy,
                            billing_cycle=cycle,
                            in_stock=True,
                            delivery_mode="api_relay",
                            url=f"https://{domain}",
                            shop_name=site_name,
                            tags=["api_relay", series, domain],
                            specs={
                                "domain": domain,
                                "series": series,
                                "ratio": ratio_str,
                                "uptime": uptime,
                                "model_count": model_cnt,
                                "listed_days": days,
                                "tokenprice_detail": detail_url,
                            },
                        ),
                    )

        offers = list(offers_by_id.values())
        return self.make_result(
            status=FetchStatus.OK if len(ok_pages) == len(urls) else FetchStatus.PARTIAL,
            offers=offers,
            is_complete_snapshot=(len(ok_pages) == len(urls)),
            method="markdown_feed",
            used_proxy=used_proxy,
            http_status=ok_pages[0][3],
            data_quality_notes=f"读取 {len(ok_pages)}/{len(urls)} 个 TokenPrice Markdown 榜单，入库 {len(offers)} 条中转/模型报价",
            fetched_at=now,
        )


class GpuPriceAdapter(BaseSourceAdapter):
    """GPU价网（gpuprice.cn）：结合 /prices.json 与全量显卡详情页提取 220+ 国内/海外算力平台实时报价。"""

    meta = SourceMeta(
        source_id="gpuprice",
        display_name="GPU价网 (gpuprice.cn)",
        section=_SEC5,
        section_name=_SEC5_NAME,
        homepage="https://gpuprice.cn",
        monetization_mode="radar_reference",
        compliance_zone="compliant",
        notes="覆盖 222+ 家海内外算力平台（国内35/海外187）、105 种显卡型号、1600+ 条统一人民币单卡小时价（每6小时更新）。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        idx_resp = client.get("https://gpuprice.cn/prices.json", auto_proxy_fallback=True)
        if not idx_resp.ok:
            return self.result_from_http_failure(idx_resp, method="json_and_ssr")

        try:
            idx_data = json.loads(idx_resp.text)
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_and_ssr",
                used_proxy=idx_resp.used_proxy,
                http_status=idx_resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"prices.json 解析失败: {exc}",
            )

        gpus = idx_data.get("gpus") or []
        if not isinstance(gpus, list) or not gpus:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_and_ssr",
                used_proxy=idx_resp.used_proxy,
                http_status=idx_resp.status_code,
                blocker_type="empty_gpu_list",
                blocker_detail="prices.json 中 gpus 列表为空",
            )

        def _fetch_gpu_page(g: dict[str, Any]) -> tuple[bool, list[SupplyOffer]]:
            g_name = clean_text(g.get("name") or "")
            vram = g.get("vramGb")
            g_url = clean_text(g.get("url") or "")
            if not g_name or not g_url:
                return (False, [])
            c = SupplyHttpClient(timeout=15.0, max_retries=1) if isinstance(client, SupplyHttpClient) else None
            active_client = c if c is not None else client
            out: list[SupplyOffer] = []
            try:
                r = active_client.get(g_url, use_proxy=idx_resp.used_proxy)
                if r.ok:
                    blocks = re.findall(r'<details\b[^>]*class="offer"[^>]*>.*?</details>', r.text, re.S)
                    for blk in blocks:
                        soup = parse_html_soup(blk)
                        cell = soup.select_one(".cell-text")
                        cost_el = soup.select_one(".cost")
                        if cost_el is None:
                            summary_el = soup.select_one("summary")
                            if summary_el is not None:
                                for sp in summary_el.find_all("span", recursive=False):
                                    classes = set(sp.get("class") or [])
                                    if classes & {"name", "month-col", "stock-col"}:
                                        continue
                                    if sp.get_text(" ", strip=True):
                                        cost_el = sp
                                        break
                        if cell is None or cost_el is None:
                            continue
                        note_el = cell.select_one(".note")
                        note_txt = clean_text(note_el.get_text(" ", strip=True)) if note_el else ""
                        if note_el is not None:
                            note_el.decompose()
                        provider = clean_text(cell.get_text(" ", strip=True))
                        if not provider:
                            continue
                        pv, pmax, ccy, pt = parse_price_and_currency(cost_el.get_text(" ", strip=True), default_currency="CNY")
                        if pv is None:
                            continue
                        month_el = soup.select_one(".month-col")
                        month_txt = clean_text(month_el.get_text(" ", strip=True)) if month_el else ""
                        stock_el = soup.select_one(".stock-col")
                        stock_txt = clean_text(stock_el.get_text(" ", strip=True)) if stock_el else ""
                        in_stock = False if any(k in stock_txt for k in ("售罄", "无货", "缺货")) else (True if "有货" in stock_txt else None)
                        btn = soup.select_one("a.btn")
                        buy_url = clean_text(btn.get("href") or "") if btn else g_url
                        shop_domain = _extract_domain(buy_url)
                        if shop_domain == "gpuprice.cn":
                            shop_domain = ""

                        out.append(
                            self.make_offer(
                                external_id=stable_id(g_name, provider, buy_url, pv, note_txt),
                                title=f"{provider} - {g_name}" + (f" ({note_txt})" if note_txt else ""),
                                fetched_at=now,
                                summary=f"显卡: {g_name} ({vram or '-'}GB) | 包月参考: {month_txt or '-'} | {note_txt or '按量'}",
                                raw_category="GPU算力租赁",
                                category="gpu_compute",
                                price=pv,
                                price_max=pmax,
                                price_text=pt,
                                currency=ccy,
                                billing_cycle="hourly",
                                in_stock=in_stock,
                                url=buy_url,
                                shop_name=provider,
                                tags=[g_name, "gpu_cloud"] + ([shop_domain] if shop_domain else []),
                                specs={
                                    "gpu_model": g_name,
                                    "vram_gb": vram,
                                    "monthly_ref": month_txt,
                                    "note": note_txt,
                                    "shop_domain": shop_domain,
                                },
                            )
                        )
                    if out:
                        return (True, out)

                # 回退使用 prices.json 的国内/海外最低参考价，避免整卡丢失
                for scope_key, scope_label in (("cn", "国内最低"), ("global", "海外最低")):
                    sc = g.get(scope_key)
                    if isinstance(sc, dict) and sc.get("lowest") is not None:
                        low_p = float(sc["lowest"])
                        low_plat = clean_text(sc.get("lowestPlatform") or "")
                        out.append(
                            self.make_offer(
                                external_id=stable_id("summary", g_name, scope_key, low_plat),
                                title=f"{g_name} ({scope_label}: {low_plat or '多平台'})",
                                fetched_at=now,
                                summary=f"{scope_label} | 平台数: {sc.get('platforms') or '-'} | 中位价: ¥{sc.get('median') or '-'}",
                                raw_category="GPU算力租赁",
                                category="gpu_compute",
                                price=low_p,
                                price_text=f"¥{low_p:g}",
                                currency="CNY",
                                billing_cycle="hourly",
                                in_stock=True,
                                url=g_url,
                                shop_name=low_plat,
                                specs={"gpu_model": g_name, "vram_gb": vram, "scope": scope_key},
                            )
                        )
                return (r.ok, out)
            finally:
                if c is not None:
                    c.close()

        seen_offers: dict[str, SupplyOffer] = {}
        ok_gpus = 0
        target_gpus = gpus[:120]
        with ThreadPoolExecutor(max_workers=6) as pool:
            for ok, batch in pool.map(_fetch_gpu_page, target_gpus):
                if ok:
                    ok_gpus += 1
                for off in batch:
                    seen_offers.setdefault(off.external_id, off)

        offers = list(seen_offers.values())
        return self.make_result(
            status=FetchStatus.OK if ok_gpus == len(target_gpus) else FetchStatus.PARTIAL,
            offers=offers,
            is_complete_snapshot=(ok_gpus == len(target_gpus)),
            method="json_and_ssr",
            used_proxy=idx_resp.used_proxy,
            http_status=idx_resp.status_code,
            data_quality_notes=f"读取 {ok_gpus}/{len(target_gpus)} 个 GPU 型号页，入库 {len(offers)} 条平台小时报价",
            fetched_at=now,
        )


class EsimsIoAdapter(BaseSourceAdapter):
    """eSIMs.io（esims.io）：解析热门目的地/大洲 Next.js SSR `__NEXT_DATA__`，聚合 46+ eSIM 供应商最低报价。"""

    meta = SourceMeta(
        source_id="esims_io",
        display_name="eSIMs.io 全球 eSIM 比价 (esims.io)",
        section=_SEC6,
        section_name=_SEC6_NAME,
        homepage="https://esims.io",
        monetization_mode="radar_reference",
        compliance_zone="compliant",
        notes="聚合 Airalo/Holafly/Nomad/Yesim/Saily/MobiMatter 等 46+ 家主流旅游 eSIM 供应商各目的地最低实价。",
    )

    _TARGETS: tuple[tuple[str, str], ...] = (
        ("countries", "japan"),
        ("countries", "south-korea"),
        ("countries", "united-states"),
        ("countries", "hong-kong"),
        ("countries", "taiwan"),
        ("countries", "singapore"),
        ("countries", "thailand"),
        ("countries", "united-kingdom"),
        ("countries", "france"),
        ("countries", "germany"),
        ("countries", "italy"),
        ("countries", "spain"),
        ("countries", "canada"),
        ("countries", "australia"),
        ("countries", "vietnam"),
        ("countries", "malaysia"),
        ("countries", "indonesia"),
        ("countries", "turkey"),
        ("countries", "united-arab-emirates"),
        ("countries", "switzerland"),
        ("countries", "macau"),
        ("countries", "china"),
        ("countries", "netherlands"),
        ("countries", "new-zealand"),
        ("countries", "philippines"),
        ("regions", "asia"),
        ("regions", "europe"),
        ("regions", "global"),
        ("regions", "north-america"),
        ("regions", "middle-east"),
        ("regions", "oceania"),
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()

        def _fetch_dest(target: tuple[str, str]) -> tuple[bool, bool, int, list[SupplyOffer]]:
            kind, slug = target
            dest_url = f"https://esims.io/en/{kind}/{slug}"
            c = SupplyHttpClient(timeout=15.0, max_retries=1) if isinstance(client, SupplyHttpClient) else None
            active_client = c if c is not None else client
            out: list[SupplyOffer] = []
            try:
                r = active_client.get(dest_url, auto_proxy_fallback=True)
                if not r.ok:
                    return (False, bool(r.used_proxy), int(r.status_code or 0), out)
                m = re.search(r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', r.text, re.S)
                if not m:
                    return (False, bool(r.used_proxy), int(r.status_code or 0), out)
                nd = json.loads(m.group(1))
                prods = (
                    ((nd.get("props") or {}).get("pageProps") or {})
                    .get("initialFilteredProducts")
                    or {}
                ).get("products") or []
                for p in prods:
                    if not isinstance(p, dict):
                        continue
                    ext_id = clean_text(p.get("externalId") or "")
                    disp = clean_text(p.get("displayName") or "")
                    p_info = p.get("providerName") or {}
                    provider = clean_text(p_info.get("displayName") or "")
                    provider_slug = clean_text(p_info.get("slug") or "")
                    price_obj = p.get("price") or {}
                    pv_raw = price_obj.get("value")
                    if not ext_id or not disp or pv_raw is None:
                        continue
                    try:
                        pv = float(pv_raw)
                    except (TypeError, ValueError):
                        continue
                    ccy = clean_text(((price_obj.get("currency") or {}).get("code")) or "USD")
                    dur = p.get("duration")
                    cap_mb = p.get("capacity")
                    cov = [str(x) for x in (p.get("coverages") or [])[:15]]
                    out.append(
                        self.make_offer(
                            external_id=ext_id,
                            title=f"[{slug}] {provider} - {disp}" if provider else f"[{slug}] {disp}",
                            fetched_at=now,
                            summary=f"目的地: {slug} | 供应商: {provider or '-'} | 容量: {cap_mb or '-'}MB | 天数: {dur or '-'}天",
                            raw_category=f"eSIM-{slug}",
                            category="esim_travel",
                            price=pv,
                            price_text=f"{ccy} {pv:g}",
                            currency=ccy,
                            billing_cycle=f"{dur}d" if dur else "",
                            in_stock=True,
                            url=dest_url,
                            shop_name=provider,
                            tags=["esim", slug] + ([provider_slug] if provider_slug else []),
                            specs={
                                "provider_slug": provider_slug,
                                "destination": slug,
                                "destination_kind": kind,
                                "capacity_mb": cap_mb,
                                "duration_days": dur,
                                "coverages": cov,
                            },
                        )
                    )
                return (True, bool(r.used_proxy), int(r.status_code or 0), out)
            except Exception:
                return (False, False, 0, out)
            finally:
                if c is not None:
                    c.close()

        seen_offers: dict[str, SupplyOffer] = {}
        ok_dests = 0
        used_proxy = False
        first_http = 200
        with ThreadPoolExecutor(max_workers=6) as pool:
            for ok, up, st_code, batch in pool.map(_fetch_dest, self._TARGETS):
                if up:
                    used_proxy = True
                if ok:
                    ok_dests += 1
                    first_http = st_code or first_http
                for off in batch:
                    seen_offers.setdefault(off.external_id, off)

        offers = list(seen_offers.values())
        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="next_data_ssr",
                used_proxy=used_proxy,
                http_status=first_http,
                blocker_type="empty_esims_io",
                blocker_detail="未从 eSIMs.io 页面解析到 __NEXT_DATA__ eSIM 报价",
            )

        return self.make_result(
            status=FetchStatus.OK if ok_dests == len(self._TARGETS) else FetchStatus.PARTIAL,
            offers=offers,
            is_complete_snapshot=False,  # 采样抓取 31 个核心国家/大洲首页 Top20 最优套餐
            method="next_data_ssr",
            used_proxy=used_proxy,
            http_status=first_http,
            data_quality_notes=f"抓取 {ok_dests}/{len(self._TARGETS)} 个国家/大洲页，聚合 {len(offers)} 条跨供应商 eSIM 报价",
            fetched_at=now,
        )


class AiPriceClubAdapter(BaseSourceAdapter):
    """AI价网全库（aiprice.club）：单次抓取 /api/shop-products.json 收录 1,800+ 店铺与 73,000+ 全量报价。"""

    meta = SourceMeta(
        source_id="aiprice_club",
        display_name="AI价网全库 (aiprice.club)",
        section=_SEC1,
        section_name=_SEC1_NAME,
        homepage="https://aiprice.club/market",
        monetization_mode="radar_reference",
        compliance_zone="isolated_grey",
        notes="单次公开 JSON (/api/shop-products.json) 每小时同步 1,800+ 在线卡网店铺、73,000+ 全量 AI 订阅/CDK/反重力/接码直达报价。",
    )

    @staticmethod
    def _resolve_currency(raw_unit: Any) -> tuple[str, str]:
        u = clean_text(raw_unit).upper()
        if u in ("$", "US$", "USD"):
            return ("USD", "$")
        if u in ("€", "EUR"):
            return ("EUR", "€")
        if u in ("£", "GBP"):
            return ("GBP", "£")
        return ("CNY", "¥")

    @staticmethod
    def _ms_to_iso(ts_ms: Any) -> str:
        if isinstance(ts_ms, (int, float)) and not isinstance(ts_ms, bool) and ts_ms > 0:
            try:
                return datetime.fromtimestamp(float(ts_ms) / 1000.0, tz=timezone.utc).replace(microsecond=0).isoformat()
            except (OverflowError, OSError, ValueError):
                return ""
        return ""

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://aiprice.club/api/shop-products.json", auto_proxy_fallback=True, timeout=30.0)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="json_api")

        try:
            payload = json.loads(resp.text)
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"/api/shop-products.json 解析失败: {exc}",
            )

        if not isinstance(payload, dict):
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="invalid_payload",
                blocker_detail="/api/shop-products.json 顶层结构非 JSON 对象",
            )

        shops = payload.get("s") if isinstance(payload.get("s"), list) else []
        cats = payload.get("c") if isinstance(payload.get("c"), list) else []
        units = payload.get("u") if isinstance(payload.get("u"), list) else []
        products = payload.get("p") if isinstance(payload.get("p"), list) else []
        if not products:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="empty_aiprice_catalog",
                blocker_detail="/api/shop-products.json 商品列表为空",
            )

        offers: list[SupplyOffer] = []
        seen_ids: set[str] = set()
        for row in products:
            if not isinstance(row, list) or len(row) < 6:
                continue
            title = clean_text(row[2])
            if not title:
                continue

            raw_price = row[3]
            if isinstance(raw_price, bool) or raw_price is None:
                continue
            try:
                pv = float(raw_price)
            except (TypeError, ValueError):
                continue
            if pv <= 0:
                continue

            unit_raw = units[row[4]] if (isinstance(row[4], int) and not isinstance(row[4], bool) and 0 <= row[4] < len(units)) else ""
            ccy, sym = self._resolve_currency(unit_raw)
            pt = f"{sym}{pv:g}"

            shop_name = ""
            shop_url = ""
            platform_label = ""
            shop_slug = ""
            shop_idx = row[0]
            if isinstance(shop_idx, int) and not isinstance(shop_idx, bool) and 0 <= shop_idx < len(shops):
                sh = shops[shop_idx]
                if isinstance(sh, list):
                    shop_name = clean_text(sh[1]) if len(sh) > 1 else ""
                    shop_url = clean_text(sh[2]) if len(sh) > 2 else ""
                    platform_label = clean_text(sh[8]) if len(sh) > 8 else ""
                    shop_slug = clean_text(sh[9]) if len(sh) > 9 else ""

            buy_url = clean_text(row[5])
            if not buy_url.startswith(("http://", "https://")):
                buy_url = shop_url if shop_url.startswith(("http://", "https://")) else ""
            if not buy_url:
                continue

            stk_raw = row[6] if len(row) > 6 else None
            stock_count = int(stk_raw) if isinstance(stk_raw, int) and not isinstance(stk_raw, bool) and stk_raw >= 0 else None
            flag_raw = row[7] if len(row) > 7 else None
            in_stock = True if flag_raw == 1 else (False if flag_raw == 0 else None)
            updated_at = self._ms_to_iso(row[8] if len(row) > 8 else None)
            score_val = round(float(row[9]), 2) if len(row) > 9 and isinstance(row[9], (int, float)) and not isinstance(row[9], bool) else None
            canon_slug = clean_text(row[11]) if len(row) > 11 else ""
            cat_idx = row[1]
            raw_cat = clean_text(cats[cat_idx]) if (isinstance(cat_idx, int) and not isinstance(cat_idx, bool) and 0 <= cat_idx < len(cats)) else ""
            if not raw_cat:
                raw_cat = canon_slug

            category = "ai_api" if canon_slug == "api-gateway" else infer_digital_category(f"{canon_slug} {raw_cat} {title}", default="digital_goods")
            shop_domain = _extract_domain(buy_url)
            if shop_domain == "aiprice.club":
                shop_domain = ""

            ext_id = clean_text(row[10]) if len(row) > 10 and row[10] else stable_id(buy_url, title, shop_name)
            if not ext_id or ext_id in seen_ids:
                continue
            seen_ids.add(ext_id)

            tags = [t for t in (canon_slug, platform_label, shop_slug) if t]
            offers.append(
                self.make_offer(
                    external_id=ext_id,
                    title=title,
                    fetched_at=now,
                    summary=f"分类[{canon_slug or raw_cat or '-'}] | 店铺: {shop_name or '-'} ({platform_label or '-'}) | 报价 {pt}",
                    raw_category=raw_cat or canon_slug,
                    category=category,
                    price=pv,
                    price_text=pt,
                    currency=ccy,
                    in_stock=in_stock,
                    stock_count=stock_count,
                    url=buy_url,
                    shop_name=shop_name,
                    tags=tags,
                    specs={
                        "canonical_slug": canon_slug,
                        "platform": platform_label,
                        "shop_slug": shop_slug,
                        "shop_url": shop_url,
                        "shop_domain": shop_domain,
                        "score": score_val,
                    },
                    source_updated_at=updated_at,
                )
            )

        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="empty_aiprice_offers",
                blocker_detail="/api/shop-products.json 未提取到有效报价",
            )

        return self.make_result(
            status=FetchStatus.OK,
            offers=offers,
            is_complete_snapshot=True,
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"单次 JSON 拉取 {len(shops)} 家店铺，去重入库 {len(offers)} 条实时报价",
            fetched_at=now,
        )


class NineAiPayAdapter(BaseSourceAdapter):
    """AI圈货源广场（9aipay.com）：抓取 /api/storefront 获取 16688/链动小铺/云猫 供货底价与售价。"""

    meta = SourceMeta(
        source_id="nine_aipay",
        display_name="AI圈货源广场 (9aipay.com)",
        section=_SEC1,
        section_name=_SEC1_NAME,
        homepage="https://9aipay.com",
        monetization_mode="radar_reference",
        compliance_zone="isolated_grey",
        notes="公开 /api/storefront JSON 直出 16688/链动小铺/云猫寄售 2,700+ AI 批发供货报价（同时含供货价、售价、商户对接ID与完整质保条款）。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://9aipay.com/api/storefront", auto_proxy_fallback=True, timeout=30.0)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="json_api")

        try:
            payload = json.loads(resp.text)
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"/api/storefront JSON 解析失败: {exc}",
            )

        offers_raw = payload.get("offers") if isinstance(payload, dict) else None
        if not isinstance(offers_raw, list) or not offers_raw:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="empty_9aipay_offers",
                blocker_detail="/api/storefront 中 offers 列表为空",
            )

        offers: list[SupplyOffer] = []
        seen_ids: set[str] = set()
        for item in offers_raw:
            if not isinstance(item, dict):
                continue
            if item.get("deletedAt") or item.get("riskPaused"):
                continue
            status_val = str(item.get("status") or "published").strip().lower()
            if status_val != "published":
                continue

            ext_id = clean_text(item.get("id") or "")
            title = clean_text(item.get("name") or "")
            if not ext_id or not title or ext_id in seen_ids:
                continue

            raw_price = item.get("price")
            if isinstance(raw_price, bool) or raw_price is None:
                continue
            try:
                pv = float(raw_price)
            except (TypeError, ValueError):
                continue
            if pv <= 0:
                continue

            retail_price: Optional[float] = None
            raw_retail = item.get("retailPrice")
            if raw_retail is not None and not isinstance(raw_retail, bool):
                try:
                    rv = float(raw_retail)
                    if rv > 0:
                        retail_price = rv
                except (TypeError, ValueError):
                    pass

            original_price = retail_price if (retail_price is not None and abs(retail_price - pv) > 1e-9) else None

            stock_status = str(item.get("stockStatus") or item.get("stock") or "").strip().lower()
            in_stock = True if stock_status == "in_stock" else (False if stock_status in ("out_of_stock", "sold_out") else None)
            sq = item.get("stockQuantity")
            stock_count = int(sq) if isinstance(sq, int) and not isinstance(sq, bool) and sq >= 0 else None

            raw_cat = clean_text(item.get("category") or "")
            platform = clean_text(item.get("platform") or "")
            shop_name = clean_text(item.get("supplier") or "")
            merchant_id = clean_text(item.get("supplierMerchantId") or "")
            cover_raw = str(item.get("coverUrl") or "").strip()
            cover = urljoin("https://9aipay.com", cover_raw) if cover_raw else ""

            specs_text = str(item.get("specs") or "").strip()
            delivery_text = str(item.get("delivery") or "").strip()
            detail_parts = [p for p in (specs_text, delivery_text) if p]
            detail_md = "\n\n".join(detail_parts)

            source_updated_at = clean_text(item.get("syncedAt") or item.get("updated") or "")
            risk_tags = [clean_text(t) for t in (item.get("riskTags") or []) if clean_text(t)][:5]
            tags = [t for t in [raw_cat, platform, *risk_tags] if t]

            summary = (
                f"分类[{raw_cat or '-'}] | 供货商: {shop_name or '-'} ({platform or '-'}, ID:{merchant_id or '-'}) | 供货价 ¥{pv:g}"
                + (f" / 售价 ¥{retail_price:g}" if retail_price is not None else "")
            )

            seen_ids.add(ext_id)
            offers.append(
                self.make_offer(
                    external_id=ext_id,
                    title=title,
                    fetched_at=now,
                    summary=summary,
                    raw_category=raw_cat or "AI货源",
                    category=infer_digital_category(f"{raw_cat} {title}", default="ai_subscription"),
                    price=pv,
                    price_text=f"¥{pv:g}",
                    currency="CNY",
                    original_price=original_price,
                    in_stock=in_stock,
                    stock_count=stock_count,
                    url=f"https://9aipay.com/offers/{ext_id}",
                    cover=cover,
                    shop_name=shop_name,
                    detail_markdown=detail_md,
                    tags=tags,
                    specs={
                        "platform": platform,
                        "merchant_id": merchant_id,
                        "shop_id": item.get("shopId"),
                        "supplier_id": item.get("supplierId"),
                        "supplier_certified": bool(item.get("supplierCertified")),
                        "retail_price": retail_price,
                        "min_qty": item.get("minimumQuantity"),
                        "stock_label": clean_text(item.get("stockLabel") or ""),
                    },
                    source_updated_at=source_updated_at,
                )
            )

        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="empty_9aipay_valid_offers",
                blocker_detail="/api/storefront 未解析到有效发布报价",
            )

        return self.make_result(
            status=FetchStatus.OK,
            offers=offers,
            is_complete_snapshot=True,
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"通过 /api/storefront 拉取并去重入库 {len(offers)} 条 AI 批发/零售报价",
            fetched_at=now,
        )


def _map_tasks(client: Any, tasks: list[Any], worker: Any, *, max_workers: int = 6) -> list[Any]:
    """统一并发分发器：真实 SupplyHttpClient 下每工作线程复用单个连接池，测试桩下顺序执行。"""
    if not tasks:
        return []
    if isinstance(client, SupplyHttpClient):
        n_workers = min(max(1, max_workers), len(tasks))
        buckets: list[list[tuple[int, Any]]] = [[] for _ in range(n_workers)]
        for idx, task in enumerate(tasks):
            buckets[idx % n_workers].append((idx, task))

        def _run_bucket(bucket: list[tuple[int, Any]]) -> list[tuple[int, Any]]:
            c = SupplyHttpClient(timeout=20.0, max_retries=1)
            out: list[tuple[int, Any]] = []
            try:
                for idx, task in bucket:
                    out.append((idx, worker(c, task)))
            finally:
                c.close()
            return out

        ordered: list[Any] = [None] * len(tasks)
        with ThreadPoolExecutor(max_workers=n_workers) as pool:
            for chunk in pool.map(_run_bucket, buckets):
                for idx, res in chunk:
                    ordered[idx] = res
        return ordered
    return [worker(client, task) for task in tasks]


def _parse_float_pos(raw: Any) -> Optional[float]:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        v = float(str(raw).replace(",", "").strip())
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def _parse_price_radar_rows(
    adapter: BaseSourceAdapter,
    rows: list[Any],
    now: str,
    *,
    seen_ids: set[str],
) -> list[SupplyOffer]:
    """解析 BiWu.Ai 与 PriceAI(priceai.cc) 共用的 Price Radar JSON offer/product 结构。"""
    out: list[SupplyOffer] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        o = row.get("offer") if isinstance(row.get("offer"), dict) else row
        p = row.get("product") if isinstance(row.get("product"), dict) else {}
        ext_id = clean_text(o.get("id") or "")
        title = clean_text(o.get("sourceTitle") or p.get("name") or "")
        pv = _parse_float_pos(o.get("price"))
        if not ext_id or not title or pv is None or ext_id in seen_ids:
            continue

        cur = str(o.get("currency") or "CNY").strip().upper() or "CNY"
        buy_url = _strip_utm(str(o.get("url") or "").strip())
        shop_url = clean_text(o.get("shopUrl") or "")
        shop_name = clean_text(o.get("sourceStoreName") or o.get("sourceName") or "")
        raw_cat = clean_text(p.get("platform") or p.get("name") or "AI订阅")
        status_str = str(o.get("status") or "").strip().lower()
        in_stock: Optional[bool] = (
            True if status_str == "in_stock" else (False if status_str in ("out_of_stock", "sold_out") else None)
        )
        sq = o.get("stockCount")
        stock_count = int(sq) if isinstance(sq, int) and not isinstance(sq, bool) and sq >= 0 else None
        updated_at = clean_text(o.get("sourceUpdatedAt") or o.get("lastSeenAt") or o.get("capturedAt") or "")
        collector_kind = clean_text(o.get("collectorKind") or "")
        tags = [clean_text(t) for t in (o.get("tags") or []) if clean_text(t)][:6]

        seen_ids.add(ext_id)
        out.append(
            adapter.make_offer(
                external_id=ext_id,
                title=title,
                fetched_at=now,
                summary=f"分类[{raw_cat or '-'}] | 商家: {shop_name or '-'} | 库存: {stock_count if stock_count is not None else ('有货' if in_stock else '-')}",
                raw_category=raw_cat or "AI订阅",
                category=infer_digital_category(f"{raw_cat} {title}", default="ai_subscription"),
                price=pv,
                price_text=f"¥{pv:g}" if cur == "CNY" else f"{pv:g} {cur}",
                currency=cur,
                in_stock=in_stock,
                stock_count=stock_count,
                url=buy_url or shop_url or adapter.meta.homepage,
                shop_name=shop_name,
                tags=tags,
                specs={
                    "shop_url": shop_url,
                    "source_id": clean_text(o.get("sourceId") or ""),
                    "collector_kind": collector_kind,
                },
                source_updated_at=updated_at,
            )
        )
    return out


class PriceMemoAdapter(BaseSourceAdapter):
    """AI Price Memory (ai.pricememo.cn)：免登公开 `/api/v1/catalog/groups` 分页拉取 7,000+ 在售聚合报价。"""

    meta = SourceMeta(
        source_id="pricememo",
        display_name="AI Price Memory (ai.pricememo.cn)",
        section=_SEC1,
        section_name=_SEC1_NAME,
        homepage="https://ai.pricememo.cn",
        monetization_mode="radar_reference",
        compliance_zone="isolated_grey",
        notes="开源 AI 订阅比价雷达，覆盖链动/16688/独角/ACG 等卡网在售最低代表报价与店铺直链。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        base_url = "https://ai.pricememo.cn/api/v1/catalog/groups"
        req_params: dict[str, Any] = {"in_stock": "true", "limit": 100, "offset": 0}
        r0 = client.get(base_url, params=req_params, auto_proxy_fallback=True)
        if not r0.ok:
            return self.result_from_http_failure(r0, method="json_api")
        try:
            p0 = json.loads(r0.text)
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=r0.used_proxy,
                http_status=r0.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"ai.pricememo.cn JSON 解析失败: {exc}",
            )

        if isinstance(p0, dict) and not p0.get("items"):
            time.sleep(1.0)
            r_retry = client.get(base_url, params=req_params, use_proxy=r0.used_proxy, auto_proxy_fallback=True)
            if r_retry.ok:
                try:
                    p_retry = json.loads(r_retry.text)
                    if isinstance(p_retry, dict) and p_retry.get("items"):
                        r0, p0 = r_retry, p_retry
                except Exception:
                    pass
        if isinstance(p0, dict) and not p0.get("items"):
            req_params = {"limit": 100, "offset": 0}
            r_fb = client.get(base_url, params=req_params, use_proxy=r0.used_proxy, auto_proxy_fallback=True)
            if r_fb.ok:
                try:
                    p_fb = json.loads(r_fb.text)
                    if isinstance(p_fb, dict) and p_fb.get("items"):
                        r0, p0 = r_fb, p_fb
                except Exception:
                    pass

        total_val = int(p0.get("total") or 0) if isinstance(p0, dict) else 0
        offsets = list(range(100, min(total_val, 8000), 100))

        def _fetch_off(c: Any, off: int) -> Optional[list[Any]]:
            r = c.get(base_url, params={**req_params, "offset": off}, use_proxy=r0.used_proxy)
            if not r.ok:
                return None
            try:
                d = json.loads(r.text)
                its = d.get("items") if isinstance(d, dict) else None
                return its if isinstance(its, list) else None
            except Exception:
                return None

        all_items: list[Any] = list(p0.get("items") or []) if isinstance(p0, dict) else []
        failed_pages = 0
        for res in _map_tasks(client, offsets, _fetch_off, max_workers=6):
            if res is None:
                failed_pages += 1
            else:
                all_items.extend(res)

        offers: list[SupplyOffer] = []
        seen_ids: set[str] = set()
        for item in all_items:
            if not isinstance(item, dict):
                continue
            rep = item.get("representative") if isinstance(item.get("representative"), dict) else {}
            ext_id = clean_text(rep.get("id") or item.get("fingerprint") or "")
            title = clean_text(rep.get("original_name") or item.get("product_name") or "")
            pv = _parse_float_pos(rep.get("price") or item.get("lowest_price"))
            if not ext_id or not title or pv is None or ext_id in seen_ids:
                continue

            orig_p = _parse_float_pos(rep.get("market_price"))
            original_price = orig_p if (orig_p is not None and orig_p > pv) else None
            cur = str(rep.get("currency") or item.get("price_currency") or "CNY").strip().upper() or "CNY"
            raw_url = _strip_utm(str(rep.get("source_url") or "").strip())
            slug = clean_text(item.get("product_slug") or "")
            url = raw_url or (f"https://ai.pricememo.cn/products/{slug}" if slug else "https://ai.pricememo.cn")
            shop_name = clean_text(rep.get("shop_name") or "")
            raw_cat = clean_text(item.get("product_name") or rep.get("original_category") or "AI订阅")
            stk_status = str(rep.get("stock_status") or "").strip().lower()
            in_stock: Optional[bool] = (
                True if stk_status == "in_stock" else (False if stk_status in ("out_of_stock", "sold_out") else None)
            )
            sq = rep.get("stock_count")
            stock_count = int(sq) if isinstance(sq, int) and not isinstance(sq, bool) and sq >= 0 else None
            warranty_raw = clean_text(rep.get("warranty") or "")
            warranty = "" if warranty_raw.lower() in ("unknown", "-") else warranty_raw
            updated_at = clean_text(rep.get("last_seen_at") or rep.get("observed_at") or "")
            plat = clean_text(rep.get("source_platform") or rep.get("source_platform_label") or "")

            seen_ids.add(ext_id)
            offers.append(
                self.make_offer(
                    external_id=ext_id,
                    title=title,
                    fetched_at=now,
                    summary=f"品类[{raw_cat or '-'}] | 商家: {shop_name or '-'} ({plat or '-'}) | 同类报价 {item.get('offer_count', '-')} 条",
                    raw_category=raw_cat or "AI订阅",
                    category=infer_digital_category(f"{raw_cat} {title}", default="ai_subscription"),
                    price=pv,
                    price_text=f"¥{pv:g}" if cur == "CNY" else f"{pv:g} {cur}",
                    currency=cur,
                    original_price=original_price,
                    in_stock=in_stock,
                    stock_count=stock_count,
                    delivery_mode="auto_card" if rep.get("auto_delivery") else "",
                    warranty=warranty,
                    url=url,
                    shop_name=shop_name,
                    tags=[t for t in [raw_cat, plat, clean_text(rep.get("delivery_type") or "")] if t][:6],
                    specs={
                        "platform": plat,
                        "shop_token": clean_text(rep.get("shop_token") or ""),
                        "offer_count": item.get("offer_count"),
                        "delivery_type": clean_text(rep.get("delivery_type") or ""),
                        "is_trusted_price": bool(rep.get("is_trusted_price")),
                    },
                    source_updated_at=updated_at,
                )
            )

        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=r0.used_proxy,
                http_status=r0.status_code,
                blocker_type="empty_pricememo",
                blocker_detail="ai.pricememo.cn 未返回有效正价在售报价",
            )
        return self.make_result(
            status=FetchStatus.OK if failed_pages == 0 else FetchStatus.PARTIAL,
            offers=offers,
            is_complete_snapshot=(failed_pages == 0),
            method="json_api",
            used_proxy=r0.used_proxy,
            http_status=r0.status_code,
            data_quality_notes=f"通过 /api/v1/catalog/groups 拉取 {len(offers)} 条在售代表报价（失败 {failed_pages} 页）",
            fetched_at=now,
        )


class KawangHubAdapter(BaseSourceAdapter):
    """卡网Hub LDXP INDEX (kawanghub.com)：免登分页 JSON 全量拉取 1.5 万+ 链动小铺现货报价。"""

    meta = SourceMeta(
        source_id="kawanghub",
        display_name="卡网Hub (kawanghub.com)",
        section=_SEC1,
        section_name=_SEC1_NAME,
        homepage="https://kawanghub.com",
        monetization_mode="radar_reference",
        compliance_zone="isolated_grey",
        notes="实时监测 660+ 活跃链动小铺的 1.5 万+ 在售商品与 wzyp.cn 直达外链。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        api_url = "https://kawanghub.com/api/items"
        r1 = client.get(api_url, params={"page": 1, "pageSize": 100}, auto_proxy_fallback=True)
        if not r1.ok:
            return self.result_from_http_failure(r1, method="json_api")
        try:
            p1 = json.loads(r1.text)
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=r1.used_proxy,
                http_status=r1.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"kawanghub.com JSON 解析失败: {exc}",
            )

        total = int(p1.get("total") or 0) if isinstance(p1, dict) else 0
        ps = max(1, int(p1.get("pageSize") or 100)) if isinstance(p1, dict) else 100
        total_pages = min(200, max(1, (total + ps - 1) // ps)) if total > 0 else 1

        def _fetch_page(c: Any, pg: int) -> Optional[list[Any]]:
            r = c.get(api_url, params={"page": pg, "pageSize": ps}, use_proxy=r1.used_proxy)
            if not r.ok:
                return None
            try:
                d = json.loads(r.text)
                its = d.get("items") if isinstance(d, dict) else None
                return its if isinstance(its, list) else None
            except Exception:
                return None

        raw_items: list[Any] = list(p1.get("items") or []) if isinstance(p1, dict) else []
        failed_pages = 0
        for res in _map_tasks(client, list(range(2, total_pages + 1)), _fetch_page, max_workers=8):
            if res is None:
                failed_pages += 1
            else:
                raw_items.extend(res)

        offers: list[SupplyOffer] = []
        seen_ids: set[str] = set()
        for it in raw_items:
            if not isinstance(it, dict):
                continue
            title = clean_text(it.get("name") or "")
            pv = _parse_float_pos(it.get("price"))
            if not title or pv is None:
                continue
            item_url = _strip_utm(str(it.get("itemUrl") or "").strip())
            shop_id = clean_text(it.get("shopId") or "")
            ext_id = stable_id("kawanghub", item_url or f"{shop_id}:{title}:{pv}")
            if ext_id in seen_ids:
                continue
            seen_ids.add(ext_id)

            sq = it.get("stockCount")
            stock_count = int(sq) if isinstance(sq, int) and not isinstance(sq, bool) and sq >= 0 else None
            in_stock = (stock_count > 0) if stock_count is not None else True
            raw_cat = clean_text(it.get("category") or it.get("group") or "链动货源")
            shop_name = clean_text(it.get("shopName") or "")
            offers.append(
                self.make_offer(
                    external_id=ext_id,
                    title=title,
                    fetched_at=now,
                    summary=f"分类[{raw_cat}] | 店铺: {shop_name or shop_id or '-'} | ¥{pv:g}",
                    raw_category=raw_cat,
                    category=infer_digital_category(f"{it.get('group') or ''} {raw_cat} {title}", default="ai_subscription"),
                    price=pv,
                    price_text=f"¥{pv:g}",
                    currency="CNY",
                    in_stock=in_stock,
                    stock_count=stock_count,
                    url=item_url or clean_text(it.get("shopUrl") or "https://kawanghub.com"),
                    shop_name=shop_name,
                    tags=[t for t in [raw_cat, clean_text(it.get("group") or "")] if t],
                    specs={
                        "platform": "ldxp",
                        "shop_id": shop_id,
                        "shop_url": clean_text(it.get("shopUrl") or ""),
                        "group": clean_text(it.get("group") or ""),
                    },
                )
            )

        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=r1.used_proxy,
                http_status=r1.status_code,
                blocker_type="empty_kawanghub",
                blocker_detail="kawanghub.com /api/items 未返回有效报价",
            )
        return self.make_result(
            status=FetchStatus.OK if failed_pages == 0 else FetchStatus.PARTIAL,
            offers=offers,
            is_complete_snapshot=(failed_pages == 0),
            method="json_api",
            used_proxy=r1.used_proxy,
            http_status=r1.status_code,
            data_quality_notes=f"分页抓取 kawanghub.com 共 {len(offers)} 条链动现货（失败 {failed_pages} 页）",
            fetched_at=now,
        )


class BiWuAiAdapter(BaseSourceAdapter):
    """BiWu.Ai (biwu.ai)：免登 `/api/offers` 按官方文档上限 (maxLimit=200, maxOffset=5000) + 热门词切片拉取。"""

    meta = SourceMeta(
        source_id="biwu_ai",
        display_name="BiWu.Ai 比物 (biwu.ai)",
        section=_SEC1,
        section_name=_SEC1_NAME,
        homepage="https://biwu.ai",
        monetization_mode="radar_reference",
        compliance_zone="isolated_grey",
        notes="聚合 280+ 卡网 7,000+ 实时在售 AI 报价，/api/offers 支持 limit=200 分页与关键词切片。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        api_url = "https://biwu.ai/api/offers"
        r0 = client.get(api_url, params={"limit": 200, "offset": 0}, auto_proxy_fallback=True)
        if not r0.ok:
            return self.result_from_http_failure(r0, method="json_api")
        try:
            p0 = json.loads(r0.text)
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=r0.used_proxy,
                http_status=r0.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"biwu.ai JSON 解析失败: {exc}",
            )

        total = int(p0.get("total") or 0) if isinstance(p0, dict) else 0
        tasks: list[dict[str, Any]] = [{"limit": 200, "offset": off} for off in range(200, min(total, 5000) + 1, 200)]
        for kw in ("chatgpt", "claude", "gemini", "grok", "cursor", "codex", "antigravity", "gmail", "apple"):
            tasks.append({"q": kw, "limit": 200, "offset": 0})

        def _fetch_slice(c: Any, params: dict[str, Any]) -> Optional[list[Any]]:
            r = c.get(api_url, params=params, use_proxy=r0.used_proxy)
            if not r.ok:
                return None
            try:
                rows = (json.loads(r.text) or {}).get("rows")
                return rows if isinstance(rows, list) else None
            except Exception:
                return None

        all_rows: list[Any] = list(p0.get("rows") or []) if isinstance(p0, dict) else []
        failed = 0
        for res in _map_tasks(client, tasks, _fetch_slice, max_workers=6):
            if res is None:
                failed += 1
            else:
                all_rows.extend(res)

        seen_ids: set[str] = set()
        offers = _parse_price_radar_rows(self, all_rows, now, seen_ids=seen_ids)
        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=r0.used_proxy,
                http_status=r0.status_code,
                blocker_type="empty_biwu_offers",
                blocker_detail="biwu.ai /api/offers 未返回有效报价",
            )
        return self.make_result(
            status=FetchStatus.OK if failed == 0 else FetchStatus.PARTIAL,
            offers=offers,
            is_complete_snapshot=(failed == 0),
            method="json_api",
            used_proxy=r0.used_proxy,
            http_status=r0.status_code,
            data_quality_notes=f"通过 biwu.ai /api/offers 拉取并去重入库 {len(offers)} 条报价（失败切片 {failed} 个）",
            fetched_at=now,
        )


class PriceAiCcAdapter(BaseSourceAdapter):
    """PriceAI (priceai.cc, dimthink/PriceAI)：严格遵循 limit<=30, offset<=300 规范，按热词多维切片采集。"""

    meta = SourceMeta(
        source_id="priceai_cc",
        display_name="PriceAI (priceai.cc)",
        section=_SEC1,
        section_name=_SEC1_NAME,
        homepage="https://priceai.cc/channels",
        monetization_mode="radar_reference",
        compliance_zone="isolated_grey",
        notes="独立开源 AI 比价雷达 (1.7 万+ 库)，严格按 limit=30 / 多关键词低并发温柔切片拉取防 429。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        api_url = "https://priceai.cc/api/offers"
        r0 = client.get(api_url, params={"limit": 30, "offset": 0}, auto_proxy_fallback=True)
        if not r0.ok:
            return self.result_from_http_failure(r0, method="json_api")
        try:
            p0 = json.loads(r0.text)
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=r0.used_proxy,
                http_status=r0.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"priceai.cc JSON 解析失败: {exc}",
            )

        tasks: list[dict[str, Any]] = [{"limit": 30, "offset": off} for off in range(30, 301, 30)]
        for kw in (
            "chatgpt", "claude", "gemini", "grok", "cursor", "codex", "perplexity", "midjourney",
            "antigravity", "youtube", "spotify", "netflix", "gmail", "apple", "telegram", "copilot",
        ):
            tasks.append({"q": kw, "limit": 30, "offset": 0})
            tasks.append({"q": kw, "limit": 30, "offset": 30})

        all_rows: list[Any] = list(p0.get("rows") or []) if isinstance(p0, dict) else []
        rate_limited = False
        failed = 0
        for params in tasks:
            r = client.get(api_url, params=params, use_proxy=r0.used_proxy)
            if r.status_code == 429:
                rate_limited = True
                break
            if not r.ok:
                failed += 1
                continue
            try:
                rows = (json.loads(r.text) or {}).get("rows")
                if isinstance(rows, list):
                    all_rows.extend(rows)
            except Exception:
                failed += 1

        seen_ids: set[str] = set()
        offers = _parse_price_radar_rows(self, all_rows, now, seen_ids=seen_ids)
        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=r0.used_proxy,
                http_status=r0.status_code,
                blocker_type="empty_priceai_cc",
                blocker_detail="priceai.cc /api/offers 未返回有效报价",
            )
        return self.make_result(
            status=FetchStatus.PARTIAL if (rate_limited or failed > 0) else FetchStatus.OK,
            offers=offers,
            is_complete_snapshot=False,
            method="json_api",
            used_proxy=r0.used_proxy,
            http_status=r0.status_code,
            data_quality_notes=f"按 limit=30 关键词切片拉取 priceai.cc 共 {len(offers)} 条去重报价"
            + ("（触发 429 温柔提前收口）" if rate_limited else ""),
            fetched_at=now,
        )


def _clean_openprice_url(url: str) -> str:
    cleaned = _strip_utm(url)
    if not cleaned:
        return ""
    try:
        parsed = urlparse(cleaned)
        kept = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k.lower() != "source"]
        return urlunparse(parsed._replace(query=urlencode(kept)))
    except Exception:
        return cleaned


def _parse_openprice_cc_html_cards(
    adapter: BaseSourceAdapter,
    html: str,
    page_url: str,
    now: str,
    seen_ids: set[str],
) -> list[SupplyOffer]:
    """解析 openprice.cc 各分类/商品页静态 HTML 卡片（utm_content=offer-* / merchant_shop）。"""
    soup = parse_html_soup(html)
    h1 = soup.select_one("h1")
    slug = page_url.rstrip("/").rsplit("/", 1)[-1]
    page_cat = clean_text(h1.get_text(" ") if h1 else "", max_len=60) or slug or "AI订阅"
    links = soup.select('a[href*="utm_content=offer-"]')
    if not links:
        links = soup.select('a[href*="utm_medium=card_offer"]')

    out: list[SupplyOffer] = []
    plat_keywords = ("链动小铺", "16688", "独角数卡", "独角兽", "异次元", "云猫寄售", "云猫", "卡密小店", "轻舟")
    for link in links:
        href = str(link.get("href") or "").strip()
        buy_url = _clean_openprice_url(href)
        m_id = re.search(r"utm_content=offer-([a-zA-Z0-9-]+)", href)
        card = link.parent.parent.parent if (link.parent and link.parent.parent and link.parent.parent.parent) else link.find_parent("div")
        if card is None:
            continue
        title_el = card.select_one("div.break-words")
        title = clean_text(title_el.get_text(" ") if title_el else "", max_len=200)
        if not title:
            continue
        price_el = card.select_one("div.items-baseline") or (link.parent.parent if link.parent and link.parent.parent else card)
        pv, pm, cur, pt = parse_price_and_currency(price_el.get_text(" "), default_currency="CNY")
        if pv is None or pv <= 0:
            continue

        ext_id = m_id.group(1) if m_id else stable_id("openprice_cc", buy_url, title)
        if ext_id in seen_ids:
            continue
        seen_ids.add(ext_id)

        shop_a = card.select_one('a[href*="utm_medium=merchant_shop"]')
        shop_name = clean_text(shop_a.get_text(" ") if shop_a else "")
        shop_url = _clean_openprice_url(str(shop_a.get("href") or "")) if shop_a else ""

        card_txt = clean_text(card.get_text(" "))
        plat_hint = ""
        for sp in card.select("span"):
            st = clean_text(sp.get_text(" "))
            if any(pk in st for pk in plat_keywords):
                plat_hint = st
                break
        m_stk = re.search(r"库存\s*(\d+)", card_txt)
        stock_count = int(m_stk.group(1)) if m_stk else None
        in_stock = False if any(w in card_txt for w in ("无货", "售罄", "缺货")) else True

        out.append(
            adapter.make_offer(
                external_id=ext_id,
                title=title,
                fetched_at=now,
                summary=f"分类[{page_cat}] | 商家: {shop_name or '-'} ({plat_hint or '-'}) | {pt or f'¥{pv:g}'}",
                raw_category=page_cat,
                category=infer_digital_category(f"{page_cat} {title}", default="ai_subscription"),
                price=pv,
                price_max=pm,
                price_text=pt or f"¥{pv:g}",
                currency=cur or "CNY",
                in_stock=in_stock,
                stock_count=stock_count,
                url=buy_url or shop_url or page_url,
                shop_name=shop_name,
                tags=[t for t in [page_cat, plat_hint] if t],
                specs={
                    "platform": plat_hint,
                    "shop_url": shop_url,
                },
            )
        )
    return out


class OpenPriceCcAdapter(BaseSourceAdapter):
    """OpenPrice (openprice.cc, bytedoger/awesome-OpenPrice)：抓取 sitemap `/card-products/*` RSC 与静态 HTML 卡片。"""

    meta = SourceMeta(
        source_id="openprice_cc",
        display_name="OpenPrice (openprice.cc)",
        section=_SEC1,
        section_name=_SEC1_NAME,
        homepage="https://www.openprice.cc/card-products/all",
        monetization_mode="radar_reference",
        compliance_zone="isolated_grey",
        notes="独立于 openprice.club 的 700+ 渠道 AI 比价雷达，联合提取 RSC payload 与静态产品页报价卡片。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        sm_resp = client.get("https://www.openprice.cc/sitemap.xml", auto_proxy_fallback=True)
        urls: list[str] = []
        if sm_resp.ok:
            for loc in re.findall(r"<loc>(.*?)</loc>", sm_resp.text):
                u = loc.strip()
                if "/card-products/" in u and "/card-products/platform/" not in u and u not in urls:
                    urls.append(u)
        if not urls:
            urls = [
                "https://www.openprice.cc/card-products/all",
                "https://www.openprice.cc/card-products/chatgpt-plus-recharge",
                "https://www.openprice.cc/card-products/account-telegram",
                "https://www.openprice.cc/card-products/account-other",
            ]

        def _fetch_page_data(c: Any, page_url: str) -> Optional[tuple[str, str]]:
            r = c.get(page_url, use_proxy=sm_resp.used_proxy if sm_resp.ok else False, auto_proxy_fallback=True)
            if not r.ok:
                return None
            return (page_url, r.text)

        pages_html: list[tuple[str, str]] = []
        failed = 0
        for res in _map_tasks(client, urls[:80], _fetch_page_data, max_workers=6):
            if res is None:
                failed += 1
            else:
                pages_html.append(res)

        raw_rows: list[dict[str, Any]] = []

        def _walk(node: Any) -> None:
            if isinstance(node, dict):
                if "shopUrl" in node and "price" in node and "title" in node and "url" in node:
                    raw_rows.append(node)
                for v in node.values():
                    _walk(v)
            elif isinstance(node, list):
                for x in node:
                    _walk(x)

        offers: list[SupplyOffer] = []
        seen_ids: set[str] = set()
        for _, html_text in pages_html:
            _walk(extract_next_rsc_payloads(html_text))

        for item in raw_rows:
            title = clean_text(item.get("title") or "")
            pv = _parse_float_pos(item.get("price"))
            buy_url = _clean_openprice_url(str(item.get("url") or "").strip())
            ext_id = clean_text(item.get("id") or "") or stable_id("openprice_cc", buy_url, title)
            if not title or pv is None or ext_id in seen_ids:
                continue
            seen_ids.add(ext_id)
            shop_name = clean_text(item.get("shopName") or "")
            raw_cat = clean_text(item.get("category") or item.get("platform") or "AI订阅")
            channel_type = clean_text(item.get("channelType") or "")
            status_str = str(item.get("status") or "").strip().lower()
            in_stock: Optional[bool] = True if status_str == "in_stock" else (False if status_str else None)
            offers.append(
                self.make_offer(
                    external_id=ext_id,
                    title=title,
                    fetched_at=now,
                    summary=f"分类[{raw_cat}] | 商家: {shop_name or '-'} ({channel_type or '-'}) | ¥{pv:g}",
                    raw_category=raw_cat,
                    category=infer_digital_category(f"{raw_cat} {item.get('platform') or ''} {title}", default="ai_subscription"),
                    price=pv,
                    price_text=f"¥{pv:g}",
                    currency="CNY",
                    in_stock=in_stock,
                    url=buy_url or clean_text(item.get("shopUrl") or "https://www.openprice.cc/card-products/all"),
                    shop_name=shop_name,
                    tags=[t for t in [clean_text(item.get("platform") or ""), raw_cat, channel_type] if t],
                    specs={
                        "platform": channel_type,
                        "shop_url": clean_text(item.get("shopUrl") or ""),
                        "shop_id": clean_text(item.get("shopId") or ""),
                    },
                    source_updated_at=clean_text(item.get("updatedAt") or ""),
                )
            )

        for page_url, html_text in pages_html:
            offers.extend(_parse_openprice_cc_html_cards(self, html_text, page_url, now, seen_ids))

        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="ssr_rsc",
                used_proxy=sm_resp.used_proxy if sm_resp.ok else False,
                http_status=sm_resp.status_code,
                blocker_type="empty_openprice_cc",
                blocker_detail="openprice.cc /card-products/* 未提取到有效报价",
            )
        return self.make_result(
            status=FetchStatus.OK if failed == 0 else FetchStatus.PARTIAL,
            offers=offers,
            is_complete_snapshot=(failed == 0),
            method="ssr_rsc",
            used_proxy=sm_resp.used_proxy if sm_resp.ok else False,
            http_status=200,
            data_quality_notes=f"遍历 openprice.cc {len(urls[:80])} 个子页提取去重 {len(offers)} 条报价（失败 {failed} 页）",
            fetched_at=now,
        )


class AiHaotanAdapter(BaseSourceAdapter):
    """AI好摊 (aihaotan.com)：免登公开 JSON `/api/goods` 采集链动好店精选报价与完整富文本描述。"""

    meta = SourceMeta(
        source_id="aihaotan",
        display_name="AI好摊 (aihaotan.com)",
        section=_SEC1,
        section_name=_SEC1_NAME,
        homepage="https://aihaotan.com",
        monetization_mode="radar_reference",
        compliance_zone="isolated_grey",
        notes="链动小铺精选好摊目录，/api/goods 直接返回带富文本 HTML 描述与 wzyp.cn/ldxp.cn 外链的商品。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://aihaotan.com/api/goods", params={"page": 1, "pageSize": 200}, auto_proxy_fallback=True)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="json_api")
        try:
            payload = json.loads(resp.text)
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"aihaotan.com /api/goods 解析失败: {exc}",
            )

        rows = payload if isinstance(payload, list) else (
            payload.get("data", {}).get("list") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else (payload.get("data") if isinstance(payload, dict) else [])
        )
        offers: list[SupplyOffer] = []
        seen_ids: set[str] = set()
        for it in rows if isinstance(rows, list) else []:
            if not isinstance(it, dict):
                continue
            ext_id = clean_text(it.get("guid") or it.get("key") or "")
            title = clean_text(it.get("title") or "")
            pv = _parse_float_pos(it.get("price"))
            if not ext_id or not title or pv is None or ext_id in seen_ids:
                continue
            seen_ids.add(ext_id)
            sq = it.get("stock")
            stock_count = int(sq) if isinstance(sq, int) and not isinstance(sq, bool) and sq >= 0 else None
            in_stock = (stock_count > 0) if stock_count is not None else True
            buy_url = _strip_utm(str(it.get("linkUrl") or it.get("shopUrl") or "").strip())
            shop_name = clean_text(it.get("shopName") or "")
            offers.append(
                self.make_offer(
                    external_id=ext_id,
                    title=title,
                    fetched_at=now,
                    summary=f"AI好摊 | 店铺: {shop_name or '-'} (库存 {stock_count if stock_count is not None else '-'})",
                    raw_category="链动精选",
                    category=infer_digital_category(title, default="ai_subscription"),
                    price=pv,
                    price_text=f"¥{pv:g}",
                    currency="CNY",
                    in_stock=in_stock,
                    stock_count=stock_count,
                    url=buy_url or "https://aihaotan.com",
                    cover=str(it.get("image") or ""),
                    shop_name=shop_name,
                    detail_markdown=html_to_markdown(str(it.get("desc") or ""), base_url="https://aihaotan.com"),
                    specs={
                        "platform": "ldxp",
                        "shop_key": clean_text(it.get("shopKey") or ""),
                        "shop_url": clean_text(it.get("shopUrl") or ""),
                    },
                    source_updated_at=clean_text(it.get("updateTime") or ""),
                )
            )
        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="empty_aihaotan",
                blocker_detail="aihaotan.com /api/goods 未返回有效报价",
            )
        return self.make_result(
            status=FetchStatus.OK,
            offers=offers,
            is_complete_snapshot=True,
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"通过 aihaotan.com /api/goods 拉取 {len(offers)} 条精选链动商品",
            fetched_at=now,
        )


class MengzeShopAdapter(BaseSourceAdapter):
    """梦泽自营全货盘 (compare.mengzeshop.com)：免登 `/api/items` 拉取链动+16688 双店 1,200+ 全量 SKU。"""

    meta = SourceMeta(
        source_id="mengzeshop",
        display_name="梦泽 AI 货盘 (compare.mengzeshop.com)",
        section=_SEC1,
        section_name=_SEC1_NAME,
        homepage="https://compare.mengzeshop.com",
        monetization_mode="radar_reference",
        compliance_zone="isolated_grey",
        notes="梦泽自建全量在售货盘目录（覆盖 wzyp.cn/shop/mengze 与 16688.com.cn/shop/MENGZE，带详细库存与说明）。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        api_url = "https://compare.mengzeshop.com/api/items"
        r1 = client.get(api_url, params={"page": 1, "pageSize": 100}, auto_proxy_fallback=True)
        if not r1.ok:
            return self.result_from_http_failure(r1, method="json_api")
        try:
            p1 = json.loads(r1.text)
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=r1.used_proxy,
                http_status=r1.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"compare.mengzeshop.com JSON 解析失败: {exc}",
            )

        total_pages = min(30, max(1, int(p1.get("totalPages") or 1))) if isinstance(p1, dict) else 1

        def _fetch_pg(c: Any, pg: int) -> Optional[list[Any]]:
            r = c.get(api_url, params={"page": pg, "pageSize": 100}, use_proxy=r1.used_proxy)
            if not r.ok:
                return None
            try:
                its = (json.loads(r.text) or {}).get("items")
                return its if isinstance(its, list) else None
            except Exception:
                return None

        raw_items: list[Any] = list(p1.get("items") or []) if isinstance(p1, dict) else []
        failed = 0
        for res in _map_tasks(client, list(range(2, total_pages + 1)), _fetch_pg, max_workers=6):
            if res is None:
                failed += 1
            else:
                raw_items.extend(res)

        offers: list[SupplyOffer] = []
        seen_ids: set[str] = set()
        for it in raw_items:
            if not isinstance(it, dict) or it.get("onSale") is False:
                continue
            ext_id = clean_text(it.get("uid") or it.get("itemId") or "")
            title = clean_text(it.get("title") or "")
            pv = _parse_float_pos(it.get("price"))
            if not ext_id or not title or pv is None or ext_id in seen_ids:
                continue
            seen_ids.add(ext_id)
            raw_cat = clean_text(it.get("category") or "AI货源")
            shop_name = clean_text(it.get("shopName") or it.get("shopShortName") or "梦泽AI")
            buy_url = _strip_utm(str(it.get("buyerUrl") or it.get("shopUrl") or "").strip())
            stk_str = str(it.get("stockStatus") or "").strip().lower()
            in_stock: Optional[bool] = True if stk_str == "in_stock" else (False if stk_str in ("out_of_stock", "sold_out") else None)
            sq = it.get("stockCount")
            stock_count = int(sq) if isinstance(sq, int) and not isinstance(sq, bool) and sq >= 0 else None
            desc_lines = [clean_text(x) for x in (it.get("descriptionLines") or []) if clean_text(x)]
            detail_md = "\n\n".join(desc_lines)
            sid_hint = str(it.get("shopId") or "").strip().lower()
            plat_hint = "ldxp" if "liandong" in sid_hint else ("16688" if "16688" in sid_hint else "")

            offers.append(
                self.make_offer(
                    external_id=ext_id,
                    title=title,
                    fetched_at=now,
                    summary=f"分类[{raw_cat}] | {shop_name} | {clean_text(it.get('stockText') or '有货')}",
                    raw_category=raw_cat,
                    category=infer_digital_category(f"{raw_cat} {title}", default="ai_subscription"),
                    price=pv,
                    price_text=f"¥{pv:g}",
                    currency="CNY",
                    in_stock=in_stock,
                    stock_count=stock_count,
                    url=buy_url or "https://compare.mengzeshop.com",
                    cover=str(it.get("coverUrl") or ""),
                    shop_name=shop_name,
                    detail_markdown=detail_md,
                    tags=[t for t in [raw_cat, clean_text(it.get("shopShortName") or "")] if t],
                    specs={
                        "platform": plat_hint,
                        "shop_id": sid_hint,
                        "shop_url": clean_text(it.get("shopUrl") or ""),
                        "shop_code": clean_text(it.get("shopCode") or ""),
                        "min_purchase": it.get("minPurchase"),
                    },
                )
            )
        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=r1.used_proxy,
                http_status=r1.status_code,
                blocker_type="empty_mengzeshop",
                blocker_detail="compare.mengzeshop.com /api/items 未返回有效报价",
            )
        return self.make_result(
            status=FetchStatus.OK if failed == 0 else FetchStatus.PARTIAL,
            offers=offers,
            is_complete_snapshot=(failed == 0),
            method="json_api",
            used_proxy=r1.used_proxy,
            http_status=r1.status_code,
            data_quality_notes=f"遍历梦泽货盘 {total_pages} 页拉取去重 {len(offers)} 条报价（失败 {failed} 页）",
            fetched_at=now,
        )


def register_extra_aggregators(registry: AdapterRegistry) -> None:
    """注册扩展聚合比价适配器。"""
    registry.register(CardNavAdapter())
    registry.register(QuanQuSouAdapter())
    registry.register(AiBiJiaAdapter())
    registry.register(AiPriceClubAdapter())
    registry.register(NineAiPayAdapter())
    registry.register(PriceMemoAdapter())
    registry.register(KawangHubAdapter())
    registry.register(BiWuAiAdapter())
    registry.register(PriceAiCcAdapter())
    registry.register(OpenPriceCcAdapter())
    registry.register(AiHaotanAdapter())
    registry.register(MengzeShopAdapter())
    registry.register(TokenPriceAdapter())
    registry.register(GpuPriceAdapter())
    registry.register(EsimsIoAdapter())
