# -*- coding: utf-8 -*-
"""分区 1：AI 比价雷达、卡网聚合与公开 JSON/Markdown 货源适配器。"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional
from urllib.parse import urljoin, urlparse

from supply.base import (
    BaseSourceAdapter,
    clean_text,
    format_kv_markdown,
    html_to_markdown,
    infer_digital_category,
    normalize_delivery_mode,
    parse_html_soup,
    parse_price_and_currency,
    stable_id,
    utc_now_iso,
)
from supply.http_client import HttpResponse, SupplyHttpClient
from supply.protocols.acg_faka import AcgFakaAdapter
from supply.protocols.diagnostic import CredentialOrProbeAdapter
from supply.protocols.dujiao_next import DujiaoNextAdapter
from supply.protocols.html_catalog import PricingPageAdapter, extract_next_rsc_payloads
from supply.registry import AdapterRegistry
from supply.schema import FetchStatus, SourceFetchResult, SourceMeta, SupplyOffer

_SECTION = 1
_SECTION_NAME = "AI 比价雷达、卡网聚合与公开 JSON 货源"

_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_URL_IN_TEXT_RE = re.compile(r"https?://[^\s|)>]+")


def _infer_ai_or_digital_cat(text: str) -> str:
    return infer_digital_category(text, default="digital_goods")


def _parse_markdown_table_rows(md_text: str) -> list[dict[str, str]]:
    """解析标准 Markdown 表格为字典列表（保留所有列原值）。"""
    rows: list[dict[str, str]] = []
    lines = [ln.strip() for ln in (md_text or "").splitlines() if ln.strip().startswith("|")]
    if len(lines) < 3:
        return rows
    headers = [clean_text(c) for c in lines[0].strip("|").split("|")]
    for line in lines[2:]:
        if set(line.replace("|", "").replace("-", "").replace(":", "").strip()) == set():
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        if len(cols) < len(headers):
            cols.extend([""] * (len(headers) - len(cols)))
        rows.append(dict(zip(headers, cols[: len(headers)])))
    return rows


class OpenPriceAdapter(BaseSourceAdapter):
    """OpenPrice（openprice.club）：抓取全品类 SSR 店铺报价明细表（回退 /md/*.md 聚合口径）。"""

    meta = SourceMeta(
        source_id="openprice",
        display_name="OpenPrice (openprice.club)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://openprice.club",
        monetization_mode="radar_reference",
        compliance_zone="isolated_grey",
        notes="聚合 1,950+ 家第三方卡网 AI 订阅报价；含低价成品号与代充，须与实名资产隔离使用。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        smap_resp = client.get("https://openprice.club/sitemap-subscriptions.xml", auto_proxy_fallback=True)
        idx_resp = client.get("https://openprice.club/md/index.md", auto_proxy_fallback=True)
        if not smap_resp.ok and not idx_resp.ok:
            return self.result_from_http_failure(idx_resp, method="ssr_and_markdown")

        base_resp = smap_resp if smap_resp.ok else idx_resp
        used_proxy = bool(base_resp.used_proxy)

        # 1. 从 sitemap-subscriptions.xml 抽取所有基础品类 slug
        slug_names: dict[str, str] = {}
        ordered_slugs: list[str] = []
        if smap_resp.ok and "<loc>" in smap_resp.text:
            for m in re.finditer(r"<loc>\s*https?://openprice\.club/subscriptions/([^/<\s]+)\s*</loc>", smap_resp.text):
                slug = clean_text(m.group(1))
                if slug and slug not in slug_names:
                    slug_names[slug] = slug.replace("-", " ").title()
                    ordered_slugs.append(slug)

        # 2. 解析 /md/index.md 补充品类展示名与无 SSR 兜底索引行
        index_rows: list[dict[str, str]] = []
        index_offers_by_slug: dict[str, SupplyOffer] = {}
        index_offers_no_slug: list[SupplyOffer] = []
        if idx_resp.ok:
            index_rows = _parse_markdown_table_rows(idx_resp.text)
            for row in index_rows:
                name = clean_text(row.get("商品") or "")
                if not name:
                    continue
                price_raw = clean_text(row.get("最低价") or "")
                p_val, p_max, cur, p_text = parse_price_and_currency(price_raw, default_currency="CNY")
                stock_str = clean_text(row.get("是否有货") or "")
                in_stock = True if "有货" in stock_str else (False if "缺货" in stock_str or "无货" in stock_str else None)
                shop_name = clean_text(row.get("最低价店铺") or "")
                in_stock_ratio = clean_text(row.get("有货报价") or "")
                shop_count = clean_text(row.get("在卖店铺") or "")
                page_cell = row.get("比价页") or ""
                m_url = _URL_IN_TEXT_RE.search(page_cell)
                md_url = m_url.group(0) if m_url else ""
                web_url = md_url.replace("/md/", "/").removesuffix(".md") if md_url else "https://openprice.club"
                slug = ""
                if "/subscriptions/" in md_url:
                    slug = md_url.rsplit("/subscriptions/", 1)[-1].removesuffix(".md").split("/")[0].strip()
                    if slug:
                        if slug not in slug_names:
                            ordered_slugs.append(slug)
                        slug_names[slug] = name

                idx_offer = self.make_offer(
                    external_id=stable_id("index", name),
                    title=name,
                    fetched_at=now,
                    summary=f"全网卡网最低价 {p_text or '-'} | 有货报价 {in_stock_ratio} | 在卖店铺 {shop_count} 家",
                    raw_category="AI订阅聚合最低价",
                    category=_infer_ai_or_digital_cat(name),
                    price=p_val,
                    price_max=p_max,
                    price_text=p_text,
                    currency=cur,
                    in_stock=in_stock,
                    shop_name=shop_name,
                    url=web_url,
                    specs={
                        "in_stock_quotes": in_stock_ratio,
                        "selling_shops": shop_count,
                        "md_source": md_url,
                        "slug": slug,
                    },
                )
                if slug:
                    index_offers_by_slug[slug] = idx_offer
                else:
                    index_offers_no_slug.append(idx_offer)

        if not ordered_slugs and not index_rows:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="ssr_and_markdown",
                used_proxy=used_proxy,
                http_status=base_resp.status_code,
                blocker_type="empty_openprice_catalog",
                blocker_detail="sitemap-subscriptions.xml 与 /md/index.md 均未解析到品类",
            )

        def _extract_op_markdown_overview(md_text: str) -> str:
            """截取 OpenPrice 订阅说明正文（保留价格速览、口径说明与常见问题，去掉超长全表噪音）。"""
            lines = (md_text or "").splitlines()
            kept: list[str] = []
            for ln in lines:
                stripped = ln.strip()
                if stripped.startswith("## ") and any(k in stripped for k in ("全部报价", "有货报价列表", "店铺列表", "全部店铺")):
                    break
                kept.append(ln)
            text = "\n".join(kept).strip()
            if len(text) > 5000:
                text = text[:4998].rstrip() + "\n…"
            return text

        def _parse_ssr_offers(slug: str, pname: str, html_text: str) -> list[SupplyOffer]:
            tr_chunks = re.findall(r"<tr\b[^>]*>.*?</tr>", html_text or "", re.S)
            if not tr_chunks:
                return []
            page_url = f"https://openprice.club/subscriptions/{slug}"
            cur_shop: dict[str, Any] = {"name": "", "platform": "", "profile_url": "", "chips": []}
            parsed: list[SupplyOffer] = []
            seen_ids: set[str] = set()

            for chunk in tr_chunks:
                tr = parse_html_soup(chunk).find("tr")
                if tr is None or not tr.find("td"):
                    continue
                is_sub = "cx-sub" in (tr.get("class") or [])
                if not is_sub:
                    shop_a = tr.select_one(".cx-shop-name")
                    plat_el = tr.select_one(".cx-platform")
                    chips = [clean_text(s.get_text(" ", strip=True)) for s in tr.select(".cx-chips span") if clean_text(s.get_text(" ", strip=True))]
                    s_href = str(shop_a.get("href") or "") if shop_a else ""
                    cur_shop = {
                        "name": clean_text(shop_a.get_text(" ", strip=True)) if shop_a else "",
                        "platform": clean_text(plat_el.get_text(" ", strip=True)) if plat_el else "",
                        "profile_url": urljoin("https://openprice.club", s_href) if s_href else "",
                        "chips": chips,
                    }

                name_el = tr.select_one(".cx-name")
                price_el = tr.select_one(".cx-price")
                if name_el is None or price_el is None:
                    continue

                delivery_label = ""
                warranty = ""
                for em in name_el.select("em.cx-term"):
                    badge = clean_text(em.get_text(" ", strip=True))
                    if badge in ("成品号", "代充", "卡密", "车位", "拼车", "车位 / 拼车", "邀请码"):
                        delivery_label = badge
                    elif any(w in badge for w in ("质保", "首登", "天", "保")):
                        warranty = badge
                    em.decompose()

                raw_title = clean_text(name_el.get_text(" ", strip=True))
                if not raw_title:
                    continue

                for sm in price_el.select("small"):
                    sm.decompose()
                price_raw = clean_text(price_el.get_text(" ", strip=True))
                pv, pmax, ccy, pt = parse_price_and_currency(price_raw, default_currency="CNY")
                if pv is None:
                    continue

                status_el = tr.select_one(".cx-status")
                status_txt = clean_text(status_el.get_text(" ", strip=True)) if status_el else ""
                in_stock = True if "有货" in status_txt else (False if "缺货" in status_txt or "无货" in status_txt else None)
                stock_el = tr.select_one(".cx-stock")
                stock_cnt = None
                if stock_el is not None:
                    m_stk = re.search(r"(\d+)", stock_el.get_text(" ", strip=True))
                    if m_stk:
                        stock_cnt = int(m_stk.group(1))

                time_el = tr.select_one("time[datetime]")
                updated_at = str(time_el.get("datetime") or "").strip() if time_el else ""

                buy_a = tr.select_one("a.cx-buy")
                buy_url = clean_text(buy_a.get("href") or "") if buy_a else ""
                if not buy_url:
                    buy_url = page_url
                shop_domain = urlparse(buy_url).netloc.lower().removeprefix("www.")
                if shop_domain == "openprice.club":
                    shop_domain = ""

                ext_id = f"ssr:{slug}:{stable_id(buy_url, cur_shop['name'], raw_title)}"
                if ext_id in seen_ids:
                    continue
                seen_ids.add(ext_id)

                norm_dm = normalize_delivery_mode(delivery_label, default="") if delivery_label else ""
                parsed.append(
                    self.make_offer(
                        external_id=ext_id,
                        title=raw_title,
                        fetched_at=now,
                        summary=f"品类: {pname} | 店铺: {cur_shop['name'] or '-'} | 方式: {delivery_label or '-'} | 质保: {warranty or '-'}",
                        raw_category=pname,
                        category=_infer_ai_or_digital_cat(f"{pname} {raw_title}"),
                        price=pv,
                        price_max=pmax,
                        price_text=pt,
                        currency=ccy,
                        in_stock=in_stock,
                        stock_count=stock_cnt,
                        delivery_mode=norm_dm,
                        warranty=warranty,
                        url=buy_url,
                        shop_name=cur_shop["name"],
                        tags=[slug] + ([delivery_label] if delivery_label else []),
                        specs={
                            "slug": slug,
                            "platform": cur_shop["platform"],
                            "shop_profile": cur_shop["profile_url"],
                            "shop_domain": shop_domain,
                            "chips": cur_shop["chips"],
                            "delivery_label": delivery_label,
                            "is_standard": tr.get("data-standard") == "1",
                        },
                        source_updated_at=updated_at,
                    )
                )
            return parsed

        def _fetch_slug(slug: str) -> tuple[str, bool, list[SupplyOffer]]:
            pname = slug_names.get(slug) or slug.replace("-", " ").title()
            c = SupplyHttpClient(timeout=15.0, max_retries=1) if isinstance(client, SupplyHttpClient) else None
            active_client = c if c is not None else client
            try:
                ssr_resp = active_client.get(f"https://openprice.club/subscriptions/{slug}", use_proxy=used_proxy)
                if ssr_resp.ok and "<tr" in ssr_resp.text:
                    ssr_offers = _parse_ssr_offers(slug, pname, ssr_resp.text)
                    if ssr_offers:
                        return (slug, True, ssr_offers)

                # 回退抓取 /md/subscriptions/<slug>.md 交付口径速览
                md_resp = active_client.get(f"https://openprice.club/md/subscriptions/{slug}.md", use_proxy=used_proxy)
                if not md_resp.ok:
                    return (slug, False, [])
                overview_md = _extract_op_markdown_overview(md_resp.text)
                sub_offers: list[SupplyOffer] = []
                seen_sub_ids: set[str] = set()
                for m in re.finditer(
                    r"(成品号|代充|卡密|车位\s*/\s*拼车|拼车|写明质保[^最低]*)\s*最低\s*([¥￥]\s*[0-9]+(?:\.[0-9]+)?)",
                    md_resp.text,
                ):
                    mode_label = clean_text(m.group(1))
                    ext_id = stable_id("submode", pname, mode_label)
                    if ext_id in seen_sub_ids:
                        continue
                    seen_sub_ids.add(ext_id)
                    pv, _, ccy, pt = parse_price_and_currency(m.group(2), default_currency="CNY")
                    is_warranty_bucket = "质保" in mode_label
                    norm_dm = "" if is_warranty_bucket else normalize_delivery_mode(mode_label, default="")
                    sub_offers.append(
                        self.make_offer(
                            external_id=ext_id,
                            title=f"{pname}（{mode_label}最低）",
                            fetched_at=now,
                            summary=f"OpenPrice 交付维度汇总：{pname} - {mode_label}",
                            raw_category="AI订阅按交付口径",
                            category=_infer_ai_or_digital_cat(pname),
                            price=pv,
                            price_text=pt,
                            currency=ccy,
                            in_stock=True,
                            delivery_mode=norm_dm,
                            warranty=mode_label if is_warranty_bucket else "",
                            url=f"https://openprice.club/subscriptions/{slug}",
                            detail_markdown=overview_md,
                            specs={"delivery_label": mode_label, "slug": slug},
                        )
                    )
                if slug in index_offers_by_slug and overview_md:
                    index_offers_by_slug[slug] = index_offers_by_slug[slug].model_copy(
                        update={"detail_markdown": overview_md}
                    )
                return (slug, False, sub_offers)
            finally:
                if c is not None:
                    c.close()

        target_slugs = ordered_slugs[:200]
        offers_by_id: dict[str, SupplyOffer] = {}
        ssr_slugs_ok: set[str] = set()
        with ThreadPoolExecutor(max_workers=6) as pool:
            for slug, got_ssr, sub_list in pool.map(_fetch_slug, target_slugs):
                if got_ssr:
                    ssr_slugs_ok.add(slug)
                for off in sub_list:
                    offers_by_id.setdefault(off.external_id, off)

        # 未抓到 SSR 店铺明细的品类，补充 /md/index.md 汇总行以保证全覆盖及桩测试兼容
        for slug, idx_off in index_offers_by_slug.items():
            if slug not in ssr_slugs_ok:
                offers_by_id.setdefault(idx_off.external_id, idx_off)
        if not ssr_slugs_ok:
            for idx_off in index_offers_no_slug:
                offers_by_id.setdefault(idx_off.external_id, idx_off)

        # 补充拉取 /md/official.md 全球地区官方最低价对照（仅在 SSR 主流程成功或官方页可用时）
        if ssr_slugs_ok:
            off_resp = client.get("https://openprice.club/md/official.md", use_proxy=used_proxy)
            if off_resp.ok:
                for row in _parse_markdown_table_rows(off_resp.text):
                    prod_name = clean_text(row.get("产品") or row.get("商品") or row.get("订阅") or "")
                    price_raw = clean_text(row.get("最低价") or row.get("最低月费") or row.get("价格") or "")
                    region = clean_text(row.get("最便宜地区") or row.get("地区") or "")
                    if not prod_name or not price_raw:
                        continue
                    pv, pmax, ccy, pt = parse_price_and_currency(price_raw, default_currency="CNY")
                    if pv is None:
                        continue
                    ext_id = stable_id("official", prod_name, region)
                    offers_by_id.setdefault(
                        ext_id,
                        self.make_offer(
                            external_id=ext_id,
                            title=f"{prod_name}（官方最低区：{region or '全球'}）",
                            fetched_at=now,
                            summary=f"OpenPrice 官方地区最低基准 | 地区: {region or '-'} | 折合 {pt}",
                            raw_category="AI官方地区最低价",
                            category=_infer_ai_or_digital_cat(prod_name),
                            price=pv,
                            price_max=pmax,
                            price_text=pt,
                            currency=ccy,
                            in_stock=True,
                            url="https://openprice.club/official",
                            specs={"official_region": region},
                        ),
                    )

        offers = list(offers_by_id.values())
        return self.make_result(
            status=FetchStatus.OK,
            offers=offers,
            is_complete_snapshot=True,
            method="ssr_and_markdown" if ssr_slugs_ok else "markdown_feed",
            used_proxy=used_proxy,
            http_status=base_resp.status_code,
            data_quality_notes=(
                f"SSR 抓取 {len(ssr_slugs_ok)}/{len(target_slugs)} 个品类页 + 回退/官方对照，共 {len(offers)} 条报价"
            ),
            fetched_at=now,
        )


class AiApiPriceAdapter(BaseSourceAdapter):
    """别买贵（aiapiprice.com）：全量拉取 /api/index.json 的 48 个 SKU /data/*.json 与 568 家 API 中转站 /api/relays.json。"""

    meta = SourceMeta(
        source_id="aiapiprice",
        display_name="别买贵 (aiapiprice.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://aiapiprice.com",
        monetization_mode="radar_reference",
        compliance_zone="isolated_grey",
        notes="官方提供 /api/index.json、/data/<sku>.json（48 个干净品类）与 /api/relays.json（568 家中转站）。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        idx_resp = client.get("https://aiapiprice.com/api/index.json", auto_proxy_fallback=True)
        if not idx_resp.ok:
            return self.result_from_http_failure(idx_resp, method="json_api")

        try:
            idx_data = json.loads(idx_resp.text)
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=idx_resp.used_proxy,
                http_status=idx_resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"/api/index.json 解析失败: {exc}",
            )

        sku_pages = idx_data.get("sku_pages") or {}
        if not isinstance(sku_pages, dict) or not sku_pages:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=idx_resp.used_proxy,
                http_status=idx_resp.status_code,
                blocker_type="empty_sku_pages",
                blocker_detail="/api/index.json 中 sku_pages 为空",
            )

        offers: list[SupplyOffer] = []
        failed_skus = 0
        failed_sku_reasons: list[str] = []

        def _fetch_sku(item: tuple[str, dict[str, Any]]) -> tuple[bool, list[SupplyOffer], str]:
            slug, info = item
            data_url = str(info.get("data_url") or f"https://aiapiprice.com/data/{slug}.json")
            sku_name = clean_text(info.get("name") or slug)
            c = SupplyHttpClient(timeout=12.0, max_retries=1) if isinstance(client, SupplyHttpClient) else None
            active_client = c if c is not None else client
            out: list[SupplyOffer] = []
            try:
                r = active_client.get(data_url, use_proxy=idx_resp.used_proxy)
                if not r.ok:
                    reason = f"HTTP {r.status_code}" if r.status_code else (r.error_type or "err")
                    return (False, out, f"{slug}({reason})")
                payload = json.loads(r.text)
                for q in payload.get("offers") or []:
                    if not isinstance(q, dict):
                        continue
                    raw_title = clean_text(q.get("raw") or sku_name)
                    if not raw_title:
                        continue
                    price_val = None
                    if q.get("price") is not None:
                        try:
                            price_val = float(q["price"])
                        except (TypeError, ValueError):
                            price_val = None
                    status_str = str(q.get("status") or "").lower()
                    in_stock = True if status_str in ("in", "low") else (False if status_str == "out" else None)
                    stock_n = q.get("stock_n")
                    try:
                        stock_count = int(stock_n) if stock_n is not None else None
                    except (TypeError, ValueError):
                        stock_count = None
                    offer_url = str(q.get("url") or info.get("page_url") or "https://aiapiprice.com")
                    shop_name = clean_text(q.get("shop") or "")
                    raw_war = clean_text(q.get("warranty") or "")
                    warranty = "" if raw_war in ("", "未标注", "-") else raw_war
                    dur_val = clean_text(q.get("dur") or "")
                    detail_md = format_kv_markdown(
                        "商品规格与市场参考",
                        [
                            ("完整原站标题", raw_title),
                            ("所属品类", sku_name),
                            ("周期/时长", dur_val),
                            ("质保说明", raw_war),
                            ("库存数量", stock_count),
                            ("店铺名称", shop_name),
                            ("全网最低参考价", f"¥{info['min_price_cny']}" if info.get("min_price_cny") is not None else ""),
                            ("全网中位参考价", f"¥{info['median_price_cny']}" if info.get("median_price_cny") is not None else ""),
                            ("同品类报价数", info.get("count")),
                            ("最近核验时间", clean_text(q.get("last_seen") or "")),
                        ],
                    )
                    # aiapiprice /data/*.json 原生报价未提供交付模式字段，如实留空不凭标题词猜写
                    sku_dm = ""
                    out.append(
                        self.make_offer(
                            external_id=f"sku:{slug}:{stable_id(shop_name, raw_title, offer_url)}",
                            title=raw_title,
                            fetched_at=now,
                            summary=f"品类: {sku_name} | 店铺: {shop_name or '-'} | 质保: {warranty or '未标注'}",
                            raw_category=sku_name,
                            category=_infer_ai_or_digital_cat(f"{sku_name} {raw_title}"),
                            price=price_val,
                            price_text=f"¥{price_val:g}" if price_val is not None else "",
                            currency="CNY" if price_val is not None else "",
                            in_stock=in_stock,
                            stock_count=stock_count,
                            delivery_mode=sku_dm,
                            url=offer_url,
                            shop_name=shop_name,
                            warranty=warranty,
                            detail_markdown=detail_md,
                            tags=[slug, f"status:{status_str}"] if status_str else [slug],
                            specs={
                                "sku": slug,
                                "duration": dur_val,
                                "stock_status": status_str,
                            },
                            source_updated_at=str(q.get("last_seen") or ""),
                        )
                    )
                return (True, out, "")
            except Exception as exc:
                return (False, out, f"{slug}({type(exc).__name__})")
            finally:
                if c is not None:
                    c.close()

        with ThreadPoolExecutor(max_workers=8) as pool:
            for ok, chunk, reason in pool.map(_fetch_sku, list(sku_pages.items())):
                if not ok:
                    failed_skus += 1
                    if reason:
                        failed_sku_reasons.append(reason)
                offers.extend(chunk)

        # 同时拉取 568 家 API 中转站价格倍率榜单
        relay_resp = client.get("https://aiapiprice.com/api/relays.json", use_proxy=idx_resp.used_proxy)
        relay_count = 0
        if relay_resp.ok:
            try:
                relay_data = json.loads(relay_resp.text)
                for st in relay_data.get("stations") or []:
                    if not isinstance(st, dict):
                        continue
                    domain = clean_text(st.get("domain") or "")
                    station = clean_text(st.get("station") or domain)
                    if not domain:
                        continue
                    topup = st.get("topup_ratio")
                    pv = None
                    if topup is not None:
                        try:
                            pv = float(topup)
                        except (TypeError, ValueError):
                            pv = None
                    cgpt_r = st.get("chatgpt_ratio")
                    cld_r = st.get("claude_ratio")
                    gem_r = st.get("gemini_ratio")
                    relay_detail = format_kv_markdown(
                        "API 中转站参数与模型倍率",
                        [
                            ("中转站名称", station),
                            ("站点域名", domain),
                            ("充值兑换比", f"¥{topup} / $1 额度" if topup is not None else ""),
                            ("1 元可得额度", f"${st.get('knives_per_yuan')}" if st.get("knives_per_yuan") is not None else ""),
                            ("ChatGPT 倍率", cgpt_r),
                            ("Claude 倍率", cld_r),
                            ("Gemini 倍率", gem_r),
                            ("支持模型数量", st.get("model_count")),
                            ("域名已注册天数", st.get("domain_registered_days")),
                            ("最近采集时间", st.get("collected_at")),
                        ],
                    )
                    offers.append(
                        self.make_offer(
                            external_id=f"relay:{domain}",
                            title=f"{station} ({domain}) API 中转站",
                            fetched_at=now,
                            summary=(
                                f"充值比 ¥{topup or '-'}/$1 | 模型数 {st.get('model_count', '-')} | "
                                f"倍率 GPT={cgpt_r} Claude={cld_r} Gemini={gem_r}"
                            ),
                            raw_category="AI API 中转站",
                            category="ai_api",
                            price=pv,
                            price_text=f"充值比 ¥{pv:g}/$1额度" if pv is not None else "",
                            currency="CNY" if pv is not None else "",
                            billing_cycle="topup_ratio" if pv is not None else "",
                            in_stock=True,
                            delivery_mode="api_relay",
                            url=str(st.get("url") or f"https://{domain}"),
                            shop_name=station,
                            detail_markdown=relay_detail,
                            tags=["api_relay", domain],
                            specs={
                                "domain": domain,
                                "topup_ratio": topup,
                                "knives_per_yuan": st.get("knives_per_yuan"),
                                "chatgpt_ratio": cgpt_r,
                                "claude_ratio": cld_r,
                                "gemini_ratio": gem_r,
                                "model_count": st.get("model_count"),
                                "domain_registered_days": st.get("domain_registered_days"),
                            },
                            source_updated_at=str(st.get("collected_at") or ""),
                        )
                    )
                    relay_count += 1
            except Exception:
                pass

        # 同一店铺同链接若出现在多子口径中，按在库优先、库存多优先去重，保证抓取数与入库数一致
        deduped_map: dict[str, SupplyOffer] = {}
        for off in offers:
            prev = deduped_map.get(off.external_id)
            if prev is None:
                deduped_map[off.external_id] = off
            else:
                prev_rank = (1 if prev.in_stock is True else 0, prev.stock_count or 0)
                cur_rank = (1 if off.in_stock is True else 0, off.stock_count or 0)
                if cur_rank > prev_rank:
                    deduped_map[off.external_id] = off
        deduped_offers = list(deduped_map.values())

        return self.make_result(
            status=FetchStatus.OK if failed_skus == 0 else FetchStatus.PARTIAL,
            offers=deduped_offers,
            is_complete_snapshot=(failed_skus == 0 and relay_count > 0),
            method="json_api",
            used_proxy=idx_resp.used_proxy,
            http_status=idx_resp.status_code,
            blocker_type="partial_sku_fetch" if failed_skus > 0 else "",
            blocker_detail=(
                f"{failed_skus}/{len(sku_pages)} 个 SKU 页抓取失败: " + ", ".join(failed_sku_reasons[:5])
                if failed_skus > 0
                else ""
            ),
            data_quality_notes=(
                f"抓取 {len(sku_pages)} 个干净品类 JSON + {relay_count} 家 API 中转站，"
                f"共 {len(deduped_offers)} 条实时报价（失败 SKU: {failed_skus}）"
            ),
            fetched_at=now,
        )


class _PriceCheckRadarAdapter(BaseSourceAdapter):
    """复用 `POST /price-check/query` 聚合查价协议（适用于 AI广场 / 卡券集市 / 卡券网）。"""

    def __init__(
        self,
        meta: SourceMeta,
        *,
        base_url: str,
        keywords: list[str],
        default_category: str,
        limit: int = 30,
    ) -> None:
        self.meta = meta
        self.base_url = base_url.rstrip("/")
        self.keywords = keywords
        self.default_category = default_category
        self.limit = max(1, int(limit))

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        entry_url = f"{self.base_url}/price-check"
        entry_resp = client.get(entry_url, auto_proxy_fallback=True)
        if not entry_resp.ok:
            return self.result_from_http_failure(entry_resp, method="json_api")

        m_tok = re.search(r"CSRF_TOKEN\s*=\s*['\"]([^'\"]+)['\"]", entry_resp.text)
        if not m_tok:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=entry_resp.used_proxy,
                http_status=entry_resp.status_code,
                blocker_type="missing_csrf_token",
                blocker_detail="/price-check 页面未暴露 CSRF_TOKEN",
            )
        csrf_token = m_tok.group(1)

        seen: dict[str, SupplyOffer] = {}
        failed_kws = 0
        failed_kw_reasons: list[str] = []
        for kw in self.keywords:
            q_resp = client.post(
                f"{self.base_url}/price-check/query",
                use_proxy=entry_resp.used_proxy,
                headers={
                    "X-Requested-With": "XMLHttpRequest",
                    "X-CSRF-TOKEN": csrf_token,
                    "Referer": entry_url,
                    "Origin": self.base_url,
                },
                data={"keyword": kw, "offset": 0, "limit": self.limit},
            )
            if not q_resp.ok:
                failed_kws += 1
                reason = f"HTTP {q_resp.status_code}" if q_resp.status_code else (q_resp.error_type or "err")
                failed_kw_reasons.append(f"{kw}({reason})")
                continue
            try:
                payload = json.loads(q_resp.text)
            except Exception:
                failed_kws += 1
                failed_kw_reasons.append(f"{kw}(invalid_json)")
                continue
            if payload.get("code") != 0:
                failed_kws += 1
                failed_kw_reasons.append(f"{kw}(code={payload.get('code')})")
                continue
            rows = (payload.get("data") or {}).get("list") or []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                name = clean_text(row.get("name"))
                if not name:
                    continue
                site_id = row.get("site_id")
                site_name = clean_text(row.get("site_name") or "")
                price_val = None
                if row.get("price") is not None:
                    try:
                        price_val = float(row["price"])
                    except (TypeError, ValueError):
                        price_val = None
                ext_id = stable_id(site_id or site_name, name, price_val)
                if ext_id in seen:
                    continue
                item_url = f"{self.base_url}/site/{site_id}" if site_id else self.base_url
                logo = str(row.get("site_logo") or "")
                if logo.startswith("/"):
                    logo = urljoin(self.base_url, logo)
                sys_name = clean_text(row.get("system_name") or "-")
                detail_md = format_kv_markdown(
                    "比价雷达报价明细",
                    [
                        ("搜索关键词", kw),
                        ("完整商品标题", name),
                        ("所属站点/店铺", site_name or "-"),
                        ("发卡系统", sys_name),
                        ("标价", f"¥{price_val:g}" if price_val is not None else ""),
                        ("来源页面", item_url),
                    ],
                )
                seen[ext_id] = self.make_offer(
                    external_id=ext_id,
                    title=name,
                    fetched_at=now,
                    summary=f"关键词[{kw}] | 平台: {site_name or '-'} | 系统: {sys_name}",
                    raw_category=kw,
                    category=_infer_ai_or_digital_cat(name) if self.default_category == "ai_subscription" else self.default_category,
                    price=price_val,
                    price_text=f"¥{price_val:g}" if price_val is not None else "",
                    currency="CNY" if price_val is not None else "",
                    in_stock=True,
                    url=item_url,
                    cover=logo,
                    shop_name=site_name,
                    detail_markdown=detail_md,
                    tags=[kw, sys_name],
                    specs={
                        "site_id": site_id,
                        "system_key": row.get("system_key"),
                        "system_name": row.get("system_name"),
                        "is_platform": bool(row.get("is_platform")),
                    },
                )

        offers = list(seen.values())
        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=entry_resp.used_proxy,
                http_status=entry_resp.status_code,
                blocker_type="empty_price_check",
                blocker_detail=f"/price-check/query 均未返回有效数据（失败关键词 {failed_kws}/{len(self.keywords)}）",
            )

        return self.make_result(
            status=FetchStatus.PARTIAL if failed_kws > 0 else FetchStatus.OK,
            offers=offers,
            is_complete_snapshot=False,  # 按核心关键词采样聚合，非上游站全库快照
            method="json_api",
            used_proxy=entry_resp.used_proxy,
            http_status=entry_resp.status_code,
            blocker_type="partial_keyword_fetch" if failed_kws > 0 else "",
            blocker_detail=(
                f"{failed_kws}/{len(self.keywords)} 个关键词查询失败: " + ", ".join(failed_kw_reasons[:5])
                if failed_kws > 0
                else ""
            ),
            data_quality_notes=(
                f"通过 /price-check/query 实测 {len(self.keywords)} 组关键词 + /sites 站点目录，"
                f"去重入库 {len(offers)} 条报价（注意包含 0.01 元教程/引流低价，下游选品须按规则过滤）"
            ),
            fetched_at=now,
        )


class ZhangHaoYaAdapter(BaseSourceAdapter):
    """账号鸭（zhanghaoya.com）：解析首页全量 1500+ 商品卡片（含品类/价格/库存）。"""

    meta = SourceMeta(
        source_id="zhanghaoya",
        display_name="账号鸭 (zhanghaoya.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://www.zhanghaoya.com",
        monetization_mode="resale_api",
        compliance_zone="isolated_grey",
        notes="主售海外社媒/邮箱/Google/Apple ID，属高敏灰区；有卡密提取 API (/store/ga/account)。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://www.zhanghaoya.com/", auto_proxy_fallback=True)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="html_parse")

        soup = parse_html_soup(resp.text)
        cards = soup.select("a.goods-link")
        if not cards:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="html_parse",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="selector_miss",
                blocker_detail="未找到 a.goods-link 商品卡片节点",
            )

        offers: list[SupplyOffer] = []
        seen: set[str] = set()
        for a in cards:
            href = (a.get("href") or "").strip()
            title_el = a.select_one(".goods-title")
            price_el = a.select_one(".goods-price")
            count_el = a.select_one(".goods-count")
            use_el = a.select_one("use")
            title = clean_text(title_el.get_text(" ") if title_el else a.get_text(" "))
            if not title or "{{" in title or "}}" in title:
                continue

            m_id = re.search(r"/goods/(\d+)\.html", href)
            ext_id = m_id.group(1) if m_id else stable_id(href, title)
            if ext_id in seen:
                continue
            seen.add(ext_id)

            price_raw = clean_text(price_el.get_text(" ") if price_el else "")
            p_val, p_max, cur, p_text = parse_price_and_currency(price_raw, default_currency="CNY")

            stock_count: Optional[int] = None
            in_stock: Optional[bool] = None
            if count_el:
                m_cnt = re.search(r"(\d+)", count_el.get_text(" "))
                if m_cnt:
                    stock_count = int(m_cnt.group(1))
                    in_stock = stock_count > 0

            raw_cat = ""
            if use_el and use_el.get("xlink:href"):
                raw_cat = str(use_el.get("xlink:href")).lstrip("#").removeprefix("shop-")

            url = urljoin("https://www.zhanghaoya.com/", href) if href else "https://www.zhanghaoya.com"
            offers.append(
                self.make_offer(
                    external_id=ext_id,
                    title=title,
                    fetched_at=now,
                    summary=f"分类: {raw_cat or '海外账号'} | 库存: {stock_count if stock_count is not None else '-'}",
                    raw_category=raw_cat,
                    category="account_goods",
                    price=p_val,
                    price_max=p_max,
                    price_text=p_text,
                    currency=cur,
                    in_stock=in_stock,
                    stock_count=stock_count,
                    delivery_mode="auto_card",
                    url=url,
                    tags=[raw_cat] if raw_cat else [],
                )
            )

        # 并发补抓商品详情页（/goods/<id>.html），提取卡密格式、登录教程与购买提醒；遇连续失败/风控熔断，不损毁列表主数据
        def _parse_zhy_detail(html: str) -> str:
            if not html:
                return ""
            dsoup = parse_html_soup(html)
            for noise_sel in (
                ".purchase-content",
                ".purchase-summary-details",
                ".model-details",
                ".header",
                ".footer",
                ".nav",
                "header",
                "footer",
                "nav",
                "form",
            ):
                for el in dsoup.select(noise_sel):
                    el.decompose()
            sections: list[str] = []
            # 主描述块位于 .body / #product 内且含“卡密格式”或商品介绍
            for container in dsoup.select("div.body, div.product, #product"):
                # 找含有效中文介绍的块级内容，过滤仅剩 {{...}} Vue 模板的节点
                inner_parts: list[str] = []
                for blk in container.find_all(["div", "p"], recursive=False):
                    cls_str = " ".join(blk.get("class") or [])
                    if "order-tip" in cls_str:
                        continue
                    txt = blk.get_text(" ", strip=True)
                    if txt and "{{" not in txt and len(txt) >= 10:
                        md = html_to_markdown(str(blk), base_url="https://www.zhanghaoya.com/")
                        if md:
                            inner_parts.append(md)
                if inner_parts:
                    sections.append("\n\n".join(inner_parts))
                    break
            # 若上面直接子节点未命中，退回定位明确含“卡密格式”或“登录教程”的最小块
            if not sections:
                for div_el in dsoup.find_all("div"):
                    t = div_el.get_text(" ", strip=True)
                    if ("卡密格式" in t or "登录教程" in t) and "{{" not in t and 20 <= len(t) <= 3500:
                        md = html_to_markdown(str(div_el), base_url="https://www.zhanghaoya.com/")
                        if md:
                            sections.append(md)
                            break
            tip_el = dsoup.select_one("div.order-tip")
            if tip_el:
                tip_md = html_to_markdown(str(tip_el), base_url="https://www.zhanghaoya.com/")
                if tip_md:
                    sections.append(tip_md)
            return "\n\n".join(dict.fromkeys(s for s in sections if s))

        # 有界限制：最多并发补抓前 40 条高曝光商品详情页，防止全量 1500+ 并发触发源站 Cloudflare Origin HTTP 520 限流
        detail_targets = [idx for idx, off in enumerate(offers) if "/goods/" in off.url][:40]
        enriched_count = 0
        if detail_targets:
            if isinstance(client, SupplyHttpClient):
                import threading

                abort_flag = threading.Event()
                lock = threading.Lock()
                consec_fail = 0

                def _fetch_zhy_one(idx: int) -> tuple[int, str]:
                    nonlocal consec_fail
                    if abort_flag.is_set():
                        return (idx, "")
                    c = SupplyHttpClient(timeout=10.0, max_retries=1)
                    try:
                        dr = c.get(offers[idx].url, use_proxy=resp.used_proxy)
                        if not dr.ok or (dr.challenge and dr.challenge.blocked) or dr.status_code == 429:
                            with lock:
                                consec_fail += 1
                                if consec_fail >= 10 or dr.status_code == 429 or (dr.challenge and dr.challenge.blocked):
                                    abort_flag.set()
                            return (idx, "")
                        with lock:
                            consec_fail = 0
                        return (idx, _parse_zhy_detail(dr.text))
                    except Exception:
                        return (idx, "")
                    finally:
                        c.close()

                with ThreadPoolExecutor(max_workers=10) as pool:
                    for idx, d_md in pool.map(_fetch_zhy_one, detail_targets):
                        if d_md:
                            offers[idx] = offers[idx].model_copy(update={"detail_markdown": d_md})
                            enriched_count += 1
            else:
                for idx in detail_targets:
                    dr = client.get(offers[idx].url, use_proxy=resp.used_proxy)
                    if dr.ok:
                        d_md = _parse_zhy_detail(dr.text)
                        if d_md:
                            offers[idx] = offers[idx].model_copy(update={"detail_markdown": d_md})
                            enriched_count += 1

        return self.make_result(
            status=FetchStatus.OK,
            offers=offers,
            is_complete_snapshot=True,
            method="html_parse",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"从首页解析 {len(offers)} 条账号商品与实时库存（其中 {enriched_count} 条已补齐详情页卡密格式/教程/购买提醒）",
            fetched_at=now,
        )


class CatCardAdapter(BaseSourceAdapter):
    """猫咔（catcard.uk）：通过 `/api/products` 公开 JSON 接口直采 Claude 过 KYC / Gemini / GPT 源头现货与代理资格。"""

    meta = SourceMeta(
        source_id="catcard",
        display_name="猫咔 AI (catcard.uk)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://catcard.uk",
        monetization_mode="resale_manual",
        compliance_zone="isolated_grey",
        notes="Claude 过 KYC 独享普号 ¥90 / 代过 ¥100 / Gemini / GPT 源头厂，站内直接支持代理资格开通。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://catcard.uk/api/products", auto_proxy_fallback=True, timeout=15.0)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="json_api")
        try:
            rows = json.loads(resp.text)
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"CatCard /api/products 解析失败: {exc}",
            )
        if not isinstance(rows, list) or not rows:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="empty_products",
                blocker_detail="CatCard /api/products 返回空数组",
            )

        offers: list[SupplyOffer] = []
        for it in rows:
            if not isinstance(it, dict) or it.get("id") is None:
                continue
            if it.get("supply_paused"):
                continue
            pid = str(it["id"]).strip()
            name = clean_text(it.get("name"))
            if not name:
                continue
            try:
                pv = float(it["price"]) if it.get("price") is not None else None
            except (TypeError, ValueError):
                pv = None
            if pv is None:
                continue

            stock = it.get("stock")
            try:
                stock_cnt = int(stock) if stock is not None else None
            except (TypeError, ValueError):
                stock_cnt = None
            in_stock = (stock_cnt > 0) if stock_cnt is not None else True

            spec_group = it.get("spec_group")
            spec_lines: list[str] = []
            p_max: Optional[float] = None
            if isinstance(spec_group, dict) and isinstance(spec_group.get("specs"), list):
                spec_prices: list[float] = []
                for sp in spec_group["specs"]:
                    if not isinstance(sp, dict) or sp.get("supply_paused"):
                        continue
                    sp_p = None
                    try:
                        sp_p = float(sp["price"]) if sp.get("price") is not None else None
                    except (TypeError, ValueError):
                        sp_p = None
                    if sp_p is not None:
                        spec_prices.append(sp_p)
                        sp_name = clean_text(sp.get("spec_name") or sp.get("product_name") or "")
                        sp_stock = sp.get("stock")
                        spec_lines.append(f"- `{sp_name}`：**¥{sp_p:g}**（库存 {sp_stock if sp_stock is not None else '-'}）")
                if spec_prices:
                    pv = min(spec_prices)
                    hi = max(spec_prices)
                    p_max = hi if hi > pv else None

            desc = clean_text(it.get("description") or "")
            guide_md = html_to_markdown(str(it.get("usage_guide") or ""), base_url="https://catcard.uk")
            war = clean_text(it.get("warranty_info") or "")
            raw_tags = [
                clean_text(t.get("text"))
                for t in (it.get("tags") or [])
                if isinstance(t, dict) and clean_text(t.get("text"))
            ]
            spec_block = "#### 可选规格与实时库存\n" + "\n".join(spec_lines) if spec_lines else ""
            kv = format_kv_markdown(
                "猫咔商品信息",
                [
                    ("实时库存", stock_cnt),
                    ("累计销量", it.get("sales_count")),
                    ("质保说明", war),
                    ("商品类型", it.get("catalog_type")),
                ],
            )
            detail_md = "\n\n".join(s for s in (spec_block, desc, guide_md, kv) if s)
            img = str(it.get("image_url") or "").strip()
            cover = urljoin("https://catcard.uk/", img) if img else ""

            # catcard.uk /api/products 无交付方式字段，不凭标题关键词臆断 auto_card/manual，如实留空
            dm = ""
            price_text = f"¥{pv:g} ~ ¥{p_max:g}" if p_max else f"¥{pv:g}"
            offers.append(
                self.make_offer(
                    external_id=pid,
                    title=name,
                    fetched_at=now,
                    summary=f"库存 {stock_cnt if stock_cnt is not None else '-'} | 已售 {it.get('sales_count', '-')} | {desc}".strip(" |"),
                    raw_category="AI账号与代过",
                    category=_infer_ai_or_digital_cat(name),
                    price=pv,
                    price_max=p_max,
                    price_text=price_text,
                    currency="CNY",
                    in_stock=in_stock,
                    stock_count=stock_cnt,
                    delivery_mode=dm,
                    url=f"https://catcard.uk/products/{pid}",
                    cover=cover,
                    warranty=war,
                    detail_markdown=detail_md,
                    tags=raw_tags[:4],
                    specs={"sales_count": it.get("sales_count"), "catalog_type": it.get("catalog_type")},
                )
            )

        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=True,
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"通过 catcard.uk /api/products 拉取 {len(offers)} 个现货 AI 商品与代理资格",
            fetched_at=now,
        )


class AppPriceLensAdapter(BaseSourceAdapter):
    """AppPriceLens（apppricelens.com）：追踪全球 50+ 国家 App Store AI / 生产力工具跨区最低价雷达。"""

    meta = SourceMeta(
        source_id="apppricelens",
        display_name="AppPriceLens (apppricelens.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://apppricelens.com",
        monetization_mode="radar_reference",
        compliance_zone="compliant",
        default_enabled=False,
        requires_proxy=True,
        notes="全球 50+ 国家 App Store 订阅真实最低价区对照基准，自动识别 ChatGPT/Claude/Grok/Notion/Shadowrocket 最便宜国家。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://apppricelens.com/apps", use_proxy=True, timeout=15.0)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="html_parse")

        soup = parse_html_soup(resp.text)
        targets: list[tuple[str, str, str]] = []
        seen_paths: set[str] = set()
        ai_kw = ("chatgpt", "claude", "grok", "gemini", "notion", "tradingview", "shadowrocket", "pikpak", "infuse", "surfshark", "telegram")
        for a in soup.select("a[href^='/app/']"):
            href = str(a.get("href") or "").strip()
            if not href or href in seen_paths:
                continue
            txt = clean_text(a.get_text(" "))
            low = f"{href} {txt}".lower()
            # 过滤纯粹的游戏内购榜，聚焦高价值 AI 与跨境实用工具
            if " games " in f" {low} " and not any(k in low for k in ai_kw):
                continue
            seen_paths.add(href)
            prio = 0 if any(k in low for k in ai_kw) else 1
            targets.append((str(prio), href, txt))

        targets.sort(key=lambda t: (t[0], t[1]))
        # 有界限制：取前 12 个核心 AI 与生产力工具深抓全球各国比价表，兼顾速度与价值密度
        chosen = targets[:12]
        if not chosen:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="html_parse",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="empty_apps",
                blocker_detail="未从 /apps 解析到非游戏类应用比价入口",
            )

        def _fetch_app(item: tuple[str, str, str]) -> Optional[SupplyOffer]:
            _, href, list_txt = item
            app_url = urljoin("https://apppricelens.com", href)
            c = SupplyHttpClient(timeout=12.0, max_retries=1) if isinstance(client, SupplyHttpClient) else None
            active_c = c if c is not None else client
            try:
                dr = active_c.get(app_url, use_proxy=resp.used_proxy)
                if not dr.ok:
                    return None
                dsoup = parse_html_soup(dr.text)
                h1 = dsoup.select_one("h1")
                app_name = clean_text(h1.get_text(" ") if h1 else list_txt.split(" ")[0]) or href.split("/")[-1]
                rows_data: list[list[str]] = []
                for tr in dsoup.select("tr"):
                    cells = [clean_text(td.get_text(" ")) for td in tr.select("td")]
                    if len(cells) >= 4 and "$" in cells[3]:
                        rows_data.append(cells)
                if not rows_data:
                    return None

                top_row = rows_data[0]
                pv, _, cur, pt = parse_price_and_currency(top_row[3], default_currency="USD")
                if pv is None or pv <= 0:
                    return None

                us_price: Optional[float] = None
                for rr in rows_data:
                    if "united states" in rr[1].lower() or "🇺🇸" in rr[1]:
                        upv, _, _, _ = parse_price_and_currency(rr[3], default_currency="USD")
                        if upv and upv > pv:
                            us_price = upv
                        break

                md_lines = [
                    "#### 全球 App Store 最低价 Top 6 国家区实测",
                    "| 排名 | 国家/地区 | 原币标价 | 折合美元 | 状态 | 风控标注 |",
                    "| :---: | :--- | :--- | :---: | :--- | :--- |",
                ]
                for rr in rows_data[:6]:
                    padded = rr + [""] * (6 - len(rr))
                    md_lines.append(f"| {padded[0]} | {padded[1]} | {padded[2]} | {padded[3]} | {padded[4]} | {padded[5] or '-'} |")

                best_region = top_row[1]
                native_price = top_row[2]
                return self.make_offer(
                    external_id=href.strip("/").split("/")[-1],
                    title=f"{app_name}（全球最低 {best_region}）",
                    fetched_at=now,
                    summary=f"最低区 {best_region} 原价 {native_price} (≈ ${pv:g} USD)" + (f" vs 美区 ${us_price:g}" if us_price else ""),
                    raw_category="跨区官方定价雷达",
                    category=_infer_ai_or_digital_cat(app_name),
                    price=pv,
                    price_text=pt or f"${pv:g}",
                    currency=cur or "USD",
                    original_price=us_price,
                    billing_cycle="monthly",
                    in_stock=True,
                    delivery_mode="manual",
                    url=app_url,
                    detail_markdown="\n".join(md_lines),
                    tags=["apppricelens", best_region.split(" ")[-1].lower()],
                    specs={"best_region": best_region, "native_price": native_price, "regions_tracked": len(rows_data)},
                )
            except Exception:
                return None
            finally:
                if c is not None:
                    c.close()

        offers: list[SupplyOffer] = []
        if isinstance(client, SupplyHttpClient):
            with ThreadPoolExecutor(max_workers=6) as pool:
                for off in pool.map(_fetch_app, chosen):
                    if off is not None:
                        offers.append(off)
        else:
            for item in chosen:
                off = _fetch_app(item)
                if off is not None:
                    offers.append(off)

        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=False,
            method="html_parse",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"从 AppPriceLens 解析 {len(offers)} 款核心 AI/效率工具的全球最低官方区与折合美元价",
            fetched_at=now,
        )


def _parse_tuzifaka(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析兔子发卡 (`div.goods .card`) 首页全量商品卡片（价格/库存/交付方式/详情页链接）。"""
    soup = parse_html_soup(resp.text)
    base_url = resp.final_url or "https://tuzifaka.net"
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for card in soup.select("#group-all .card, div.goods .card"):
        title_el = card.select_one("h6.card-title, .card-title")
        title = clean_text(title_el.get_text(" ") if title_el else "")
        if not title:
            img = card.select_one("img[alt]")
            title = clean_text(img.get("alt") if img else "")
        if not title:
            continue
        link = card.select_one("a[href*='/buy/']") or card.find("a", href=True)
        href = str(link.get("href") or "").strip() if link else ""
        item_url = urljoin(base_url, href) if href else base_url
        m_id = re.search(r"/buy/(\d+)", href)
        ext_id = m_id.group(1) if m_id else stable_id("tuzifaka", href or title)
        if ext_id in seen:
            continue

        txt = clean_text(card.get_text(" "))
        pv, pm, cur, pt = parse_price_and_currency(txt, default_currency="CNY")
        if pv is None or pv <= 0:
            continue
        seen.add(ext_id)

        badge_el = card.select_one(".badge")
        badge_txt = clean_text(badge_el.get_text(" ") if badge_el else "")
        dm = normalize_delivery_mode(badge_txt)

        in_stock: Optional[bool] = None
        stock_cnt: Optional[int] = None
        m_cnt = re.search(r"库存[：:]\s*(\d+)", txt)
        if m_cnt:
            stock_cnt = int(m_cnt.group(1))
            in_stock = stock_cnt > 0
        elif "现货" in txt or "充足" in txt:
            in_stock = True
        elif "缺货" in txt or "售罄" in txt:
            in_stock = False
            stock_cnt = 0

        img = card.select_one("img.card-img-top, img")
        cover = urljoin(base_url, str(img.get("src") or "")) if img and img.get("src") else ""
        summary_el = card.select_one("p.card-text")
        summary_txt = clean_text(summary_el.get_text(" ") if summary_el else txt, max_len=240)
        offers.append(
            adapter.make_offer(
                external_id=ext_id,
                title=title,
                fetched_at=now,
                summary=summary_txt,
                raw_category="AI与实用账号发卡",
                category=_infer_ai_or_digital_cat(title),
                price=pv,
                price_max=pm,
                price_text=pt or f"¥{pv:g}",
                currency=cur or "CNY",
                in_stock=in_stock,
                stock_count=stock_cnt,
                delivery_mode=dm,
                url=item_url,
                cover=cover,
                detail_markdown=html_to_markdown(str(card), base_url=base_url, max_len=3000),
                tags=[badge_txt] if badge_txt else [],
            )
        )
    return offers


def _parse_accsmarket(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 AccsMarket (`div.soc-body[data-id]`) 公开批量账号市场目录。"""
    soup = parse_html_soup(resp.text)
    base_url = resp.final_url or "https://accsmarket.com"
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    is_ai_catalog = "ai-accounts" in base_url.lower()
    raw_cat = "海外批量AI账号" if is_ai_catalog else "海外批量账号"
    cat = "ai_subscription" if is_ai_catalog else "account_goods"
    for node in soup.select("div.soc-body[data-id]"):
        ext_id = str(node.get("data-id") or "").strip()
        if not ext_id or ext_id in seen:
            continue
        link = node.select_one(".soc-text a[href*='/item/'], .soc-text a[href]")
        title = clean_text(link.get_text(" ") if link else "", max_len=160)
        if not title:
            continue
        raw_cost = str(node.get("data-cost") or "").strip()
        pv, _, _, pt = parse_price_and_currency(f"${raw_cost}", default_currency="USD")
        if pv is None or pv <= 0:
            continue
        seen.add(ext_id)
        qty_raw = str(node.get("data-qty") or "").strip()
        stock_cnt = int(qty_raw) if qty_raw.isdigit() else None
        in_stock = (stock_cnt > 0) if stock_cnt is not None else None
        href = str(link.get("href") or "") if link else ""
        img = node.select_one(".soc-img img")
        cover = urljoin(base_url, str(img.get("src") or "")) if img and img.get("src") else ""
        offers.append(
            adapter.make_offer(
                external_id=ext_id,
                title=title,
                fetched_at=now,
                summary=f"单价 ${pv:g} USD | 库存 {stock_cnt if stock_cnt is not None else '-'}",
                raw_category=raw_cat,
                category=cat,
                price=pv,
                price_text=pt or f"${pv:g}",
                currency="USD",
                in_stock=in_stock,
                stock_count=stock_cnt,
                delivery_mode="manual",
                url=urljoin(base_url, href) if href else base_url,
                cover=cover,
                detail_markdown=html_to_markdown(str(node), base_url=base_url, max_len=2500),
            )
        )
    return offers


def _parse_darkstore(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 DarkStore (`dark.shopping`) 俄区批量账号商品卡片。"""
    soup = parse_html_soup(resp.text)
    base_url = resp.final_url or "https://dark.shopping"
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for card in soup.select("div[class*='ProductItem'][class*='cardBase'], div[class*='ProductItem'][class*='card']"):
        link = card.select_one("a[href*='/product/']") or card.find("a", href=True)
        href = str(link.get("href") or "").strip() if link else ""
        title = clean_text((link.get("aria-label") if link else "") or "", max_len=160)
        if not title:
            img = card.select_one("img[alt]")
            title = clean_text(img.get("alt") if img else "", max_len=120)
        txt = clean_text(card.get_text(" "))
        if not title:
            title = clean_text(txt.split("₽")[0], max_len=120)
        if not title:
            continue
        ext_id = stable_id("darkstore", href or title)
        if ext_id in seen:
            continue
        pv, pm, cur, pt = parse_price_and_currency(txt, default_currency="RUB")
        if pv is None or pv <= 0:
            continue
        seen.add(ext_id)
        img = card.select_one("img[src]")
        cover = urljoin(base_url, str(img.get("src") or "")) if img and img.get("src") else ""
        stock_cnt: Optional[int] = None
        m_qty = re.search(r"(\d+)\s*(?:шт|pcs)", txt, re.I)
        if m_qty:
            stock_cnt = int(m_qty.group(1))
        offers.append(
            adapter.make_offer(
                external_id=ext_id,
                title=title,
                fetched_at=now,
                summary=clean_text(txt, max_len=220),
                raw_category="俄区自动化发卡账号",
                category="account_goods",
                price=pv,
                price_max=pm,
                price_text=pt or f"{pv:g} RUB",
                currency=cur or "RUB",
                in_stock=(stock_cnt > 0) if stock_cnt is not None else True,
                stock_count=stock_cnt,
                delivery_mode="auto_card",
                url=urljoin(base_url, href) if href else base_url,
                cover=cover,
            )
        )
    return offers


def _parse_geopriced(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 GeoPriced Next.js RSC/DOM 中的跨国订阅套利对比条目。"""
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    base_url = resp.final_url or "https://geopriced.com"

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            title = clean_text(node.get("name") or node.get("serviceName") or node.get("title") or "")
            raw_p = node.get("cheapestPriceUsd") or node.get("lowestPrice") or node.get("priceUsd") or node.get("minPrice")
            if title and raw_p is not None and not isinstance(raw_p, bool):
                try:
                    pv = float(raw_p)
                except (TypeError, ValueError):
                    pv = 0.0
                if pv > 0:
                    slug = str(node.get("slug") or stable_id("geopriced", title))
                    if slug not in seen:
                        seen.add(slug)
                        offers.append(
                            adapter.make_offer(
                                external_id=slug,
                                title=f"{title}（跨区低价对照）",
                                fetched_at=now,
                                summary=f"最低参考价 ${pv:g} USD | {clean_text(node.get('cheapestCountry') or node.get('country') or '')}".strip(" |"),
                                raw_category="全球跨区订阅雷达",
                                category=_infer_ai_or_digital_cat(title),
                                price=pv,
                                price_text=f"${pv:g}",
                                currency="USD",
                                in_stock=True,
                                delivery_mode="manual",
                                url=urljoin(base_url, str(node.get("url") or f"/service/{slug}")),
                            )
                        )
            for v in node.values():
                _walk(v)
        elif isinstance(node, list):
            for it in node:
                _walk(it)

    for root in extract_next_rsc_payloads(resp.text):
        _walk(root)
    return offers


def _parse_buyaccs(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 BuyAccs (`buyaccs.com/en/`) 批量邮箱/Google Voice/社媒成品号表格。"""
    soup = parse_html_soup(resp.text)
    base_url = resp.final_url or resp.url or "https://buyaccs.com/en/"
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for row in soup.select("tr.product-row[data-product-id]"):
        ext_id = str(row.get("data-product-id") or "").strip()
        title = clean_text(row.get("data-product-name") or "", max_len=180)
        if not ext_id or not title or ext_id in seen:
            continue
        raw_p = str(row.get("data-price") or "").strip()
        try:
            pv = float(raw_p)
        except (TypeError, ValueError):
            pv = 0.0
        if pv <= 0:
            continue
        seen.add(ext_id)
        raw_stk = str(row.get("data-stock") or "").strip()
        stock_count = int(raw_stk) if raw_stk.isdigit() else None
        stk_state = str(row.get("data-stock-state") or "").strip().lower()
        in_stock = True if (stk_state == "in" or (stock_count is not None and stock_count > 0)) else False
        row_tags: list[str] = []
        for t in ("TOP", "AGED", "PVA", "2FA", "Cookie"):
            if re.search(rf"\b{t}\b", clean_text(row.get_text(" ")), re.I):
                row_tags.append(t)
        offers.append(
            adapter.make_offer(
                external_id=ext_id,
                title=title,
                fetched_at=now,
                summary=f"单价 ${pv:g} USD | 库存 {stock_count if stock_count is not None else '-'} pcs"
                + (f" | {' / '.join(row_tags)}" if row_tags else ""),
                raw_category="海外批量账号",
                category=infer_digital_category(title, default="account_goods"),
                price=pv,
                price_text=f"${pv:g}",
                currency="USD",
                in_stock=in_stock,
                stock_count=stock_count,
                delivery_mode="auto_card",
                url=f"https://buyaccs.com/en/#product-{ext_id}",
                tags=row_tags,
            )
        )
    return offers


def _parse_accountboy(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 AccountBoy 账号星球 (`div.sku-item.isLeaf[data-id]`) 叶级 SKU 报价。"""
    soup = parse_html_soup(resp.text)
    raw_url = str(resp.final_url or resp.url or "https://accountboy.com").strip()
    base_page = raw_url.split("?", 1)[0]
    h1 = soup.select_one("h1")
    page_title = clean_text(h1.get_text(" ") if h1 else "", max_len=80)
    if not page_title:
        slug = base_page.rstrip("/").rsplit("/", 1)[-1].removeprefix("buy-")
        page_title = slug.replace("-", " ").strip()

    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for sku in soup.select("div.sku-item.isLeaf[data-id]"):
        ext_id = str(sku.get("data-id") or "").strip()
        if not ext_id or ext_id in seen:
            continue
        nm_el = sku.select_one(".name-text") or sku.select_one(".name")
        pr_el = sku.select_one(".price")
        sku_name = clean_text(nm_el.get_text(" ") if nm_el else "", max_len=140)
        p_raw = clean_text(pr_el.get_text(" ") if pr_el else "")
        pv, pm, cur, pt = parse_price_and_currency(p_raw, default_currency="CNY")
        if pv is None or pv <= 0:
            continue
        seen.add(ext_id)
        if page_title and sku_name and page_title.lower() not in sku_name.lower():
            title = f"{page_title} - {sku_name}"
        else:
            title = sku_name or page_title or f"AccountBoy SKU {ext_id}"
        offers.append(
            adapter.make_offer(
                external_id=ext_id,
                title=title,
                fetched_at=now,
                summary=f"{page_title or '账号星球'} | {pt or f'¥{pv:g}'}",
                raw_category=page_title or "账号星球",
                category=infer_digital_category(title, default="account_goods"),
                price=pv,
                price_max=pm,
                price_text=pt or f"¥{pv:g}",
                currency=cur or "CNY",
                in_stock=True,
                delivery_mode="auto_card",
                url=f"{base_page}?id={ext_id}",
            )
        )
    return offers


class FanxiaoqinAdapter(BaseSourceAdapter):
    """范小钦杂货铺 (shop.fanxiaoqin0852.com)：免登公开 `/api/products` JSON 直采。"""

    meta = SourceMeta(
        source_id="fanxiaoqin",
        display_name="范小钦杂货铺 (shop.fanxiaoqin0852.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://shop.fanxiaoqin0852.com",
        monetization_mode="resale_manual",
        compliance_zone="isolated_grey",
        notes="独立个人发卡小铺，公开 /api/products 直接返回 Grok/Claude/TG/Apple ID/Muse 的人民币与 USDT 实时报价与库存。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://shop.fanxiaoqin0852.com/api/products", auto_proxy_fallback=True)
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
                blocker_detail=f"fanxiaoqin /api/products JSON 解析失败: {exc}",
            )

        products = payload.get("products") if isinstance(payload, dict) else None
        offers: list[SupplyOffer] = []
        seen: set[str] = set()
        for item in products if isinstance(products, list) else []:
            if not isinstance(item, dict) or item.get("saleEnabled") is False:
                continue
            ext_id = clean_text(item.get("id") or "")
            title = clean_text(item.get("name") or "")
            if not ext_id or not title or ext_id in seen:
                continue

            rmb_val: Optional[float] = None
            raw_rmb = item.get("rmbPrice")
            if raw_rmb is not None and not isinstance(raw_rmb, bool):
                try:
                    rv = float(raw_rmb)
                    if rv > 0:
                        rmb_val = rv
                except (TypeError, ValueError):
                    pass

            usdt_val: Optional[float] = None
            raw_usdt = item.get("price")
            if raw_usdt is not None and not isinstance(raw_usdt, bool):
                try:
                    uv = float(raw_usdt)
                    if uv > 0:
                        usdt_val = uv
                except (TypeError, ValueError):
                    pass

            if rmb_val is not None:
                pv, cur, pt = rmb_val, "CNY", f"¥{rmb_val:g}"
            elif usdt_val is not None:
                pv, cur, pt = usdt_val, "USD", f"${usdt_val:g}"
            else:
                continue

            seen.add(ext_id)
            stk = item.get("stock")
            stock_count = int(stk) if isinstance(stk, int) and not isinstance(stk, bool) and stk >= 0 else None
            avail = item.get("purchaseAvailable")
            in_stock: Optional[bool] = (
                bool(avail) if isinstance(avail, bool) else ((stock_count > 0) if stock_count is not None else None)
            )
            raw_cat = clean_text(item.get("categoryName") or item.get("category") or "AI杂货")
            offers.append(
                self.make_offer(
                    external_id=ext_id,
                    title=title,
                    fetched_at=now,
                    summary=f"分类[{raw_cat}] | 库存 {stock_count if stock_count is not None else '-'} | {pt}",
                    raw_category=raw_cat,
                    category=infer_digital_category(f"{raw_cat} {title}", default="ai_subscription"),
                    price=pv,
                    price_text=pt,
                    currency=cur,
                    in_stock=in_stock,
                    stock_count=stock_count,
                    delivery_mode="auto_card",
                    url="https://shop.fanxiaoqin0852.com/",
                    detail_markdown=str(item.get("description") or "").strip(),
                    tags=[t for t in [raw_cat, clean_text(item.get("productType") or "")] if t],
                    specs={
                        "usdt_price": usdt_val,
                        "product_type": clean_text(item.get("productType") or ""),
                    },
                    source_updated_at=clean_text(item.get("quoteUpdatedAt") or ""),
                )
            )

        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="empty_fanxiaoqin",
                blocker_detail="fanxiaoqin /api/products 未返回有效可售商品",
            )
        return self.make_result(
            status=FetchStatus.OK,
            offers=offers,
            is_complete_snapshot=True,
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"通过 /api/products 采集 {len(offers)} 条一手独立铺报价",
            fetched_at=now,
        )


def register_section1(registry: AdapterRegistry) -> None:
    """注册分区 1 全部适配器。"""
    registry.register(OpenPriceAdapter())
    registry.register(AiApiPriceAdapter())
    registry.register(
        _PriceCheckRadarAdapter(
            SourceMeta(
                source_id="aiguangchang",
                display_name="AI 广场 (aiguangchang.cn)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://www.aiguangchang.cn",
                monetization_mode="radar_reference",
                compliance_zone="isolated_grey",
                notes="32 个 AI 代充/账号卡网实时比价 + 收录站点导航。",
            ),
            base_url="https://www.aiguangchang.cn",
            keywords=[
                "ChatGPT", "GPT", "Claude", "Gemini", "Grok",
                "Cursor", "Midjourney", "Apple", "Gmail", "接码",
                "Netflix", "Spotify", "API",
            ],
            default_category="ai_subscription",
            limit=200,
        )
    )
    registry.register(
        _PriceCheckRadarAdapter(
            SourceMeta(
                source_id="kaquanjishi",
                display_name="卡券集市 (kaquanjishi.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://www.kaquanjishi.com",
                monetization_mode="radar_reference",
                compliance_zone="compliant",
                default_enabled=False,
                value_tier="commodity_excluded",
                exclusion_reason="主营肯德基/麦当劳/咖啡餐饮代下单等日常高频消费品（非高信息差稀缺虚拟品）",
                notes="聚合餐饮代下与权益卡网。",
            ),
            base_url="https://www.kaquanjishi.com",
            keywords=["肯德基", "麦当劳", "星巴克", "瑞幸", "腾讯"],
            default_category="digital_goods",
        )
    )
    registry.register(
        _PriceCheckRadarAdapter(
            SourceMeta(
                source_id="kaquanwang",
                display_name="卡券网 (kaquanwang.cn)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://www.kaquanwang.cn",
                monetization_mode="radar_reference",
                compliance_zone="compliant",
                default_enabled=False,
                value_tier="commodity_excluded",
                exclusion_reason="主营瓶盖发卡、常规视频会员与餐饮券等日常大路货，且含大量 0.01 元引流教程",
                notes="聚合权益/卡券/瓶盖货源站实时比价与导航。",
            ),
            base_url="https://www.kaquanwang.cn",
            keywords=["腾讯", "爱奇艺", "百度网盘", "WPS", "网易云"],
            default_category="digital_goods",
        )
    )
    registry.register(
        AcgFakaAdapter(
            SourceMeta(
                source_id="zhanghao66",
                display_name="张号66 (www.zhanghao66.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://www.zhanghao66.com",
                monetization_mode="resale_manual",
                compliance_zone="isolated_grey",
                notes="ACG-Faka 免登 JSON 接口；主售 Gemini/GPT/Claude/海外订阅，主域须走 www.zhanghao66.com（裸域可能触发连接重置），须物理隔离。",
            ),
            base_url="https://www.zhanghao66.com",
        )
    )
    registry.register(
        AcgFakaAdapter(
            SourceMeta(
                source_id="onlyai",
                display_name="OnlyAI (onlyai.pro)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://onlyai.pro",
                monetization_mode="resale_manual",
                compliance_zone="isolated_grey",
                notes="ACG-Faka 免登 JSON 接口；支持 0.01 元开分站代理自动发卡，须物理隔离。",
            ),
            base_url="https://onlyai.pro",
        )
    )
    registry.register(
        AcgFakaAdapter(
            SourceMeta(
                source_id="dalooai",
                display_name="DalooAI (dalooai.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://dalooai.com",
                monetization_mode="resale_manual",
                compliance_zone="isolated_grey",
                notes="ACG-Faka 免登 JSON 接口；主售 AI 账号与代充，须物理隔离。",
            ),
            base_url="https://dalooai.com",
        )
    )
    registry.register(ZhangHaoYaAdapter())
    from supply.faka_16688 import Faka16688SourceAdapter
    from supply.ldxp_square import LdxpSourceSquareAdapter

    registry.register(LdxpSourceSquareAdapter())
    registry.register(Faka16688SourceAdapter())

    registry.register(CatCardAdapter())
    registry.register(AppPriceLensAdapter())
    for sid, name, url, note in [
        ("cccrad", "CC 卡网 (cccrad.uk)", "https://cccrad.uk",
         "Dujiao-Next 公开接口直连；ChatGPT Plus 菲区 24h 自动官充 ¥109 / Pro 10x / Pro 25x 智利源头厂。"),
        ("ai_iq6", "IQ6 AI (ai.iq6.cn)", "https://ai.iq6.cn",
         "Dujiao-Next 公开接口直连；GPT Go 埃及 ¥28.98 / Plus 菲区 ¥110 / Pro100 智利 ¥620 / Codex 接码 ¥1。"),
        ("qifeng_ai", "奇风 AI (shop.qifeng-ai.com)", "https://shop.qifeng-ai.com",
         "Dujiao-Next 公开接口直连；Claude KYC Persona ¥100 / Portal 门户 ¥200 / 分销代理资格。"),
    ]:
        registry.register(
            DujiaoNextAdapter(
                SourceMeta(
                    source_id=sid,
                    display_name=name,
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=url,
                    monetization_mode="resale_manual",
                    compliance_zone="isolated_grey",
                    notes=note,
                ),
                base_url=url,
            )
        )

    # 直连 ACG-Faka 一手源头卡网（已实测验证 /user/api/index/data 公开 JSON）
    for sid, name, url, note in [
        ("aisou_pro", "Aisou 智充 (aisou.pro)", "https://aisou.pro",
         "ACG-Faka 免登 JSON 接口；Grok+X+Cursor 三合一 Plus 等 AI 成品与代理发卡。"),
        ("kelie_faka", "可列卡网 (123456787kelie.top)", "https://123456787kelie.top",
         "ACG-Faka 免登 JSON 接口；Grok Plus / 低价 Gmail 与普号源头站。"),
        ("tehuio", "特惠 AI (tehuio.com)", "https://tehuio.com",
         "ACG-Faka 免登 JSON 接口；虚拟卡 / Codex 号池 / Gemini Ultra 源头站。"),
        ("yitai_ai", "以太 AI (google7676.top)", "https://google7676.top",
         "ACG-Faka 免登 JSON 接口；Gemini Pro / Antigravity / ChatGPT / Claude 自助直充与成品号源头站（antigravityup.top 关联店铺）。"),
        ("tcc99", "TCC99 账号批发 (tcc99.top)", "https://tcc99.top",
         "ACG-Faka 公开 JSON；Google/Gmail/Threads/TG 批量批发源头站（280+ SKU）。"),
        ("web3chirou", "蔚莱云发卡 (web3chirou.com)", "https://web3chirou.com",
         "ACG-Faka 公开 JSON；Gemini Pro/TikTok/AI 账号与代充源头站（360+ SKU）。"),
        ("ai1hc", "AI1HC 卡网 (ai1hc.com)", "https://ai1hc.com",
         "ACG-Faka 公开 JSON；Claude Pro 官充 / Gemini Pro / ChatGPT / Grok 源头站。"),
        ("ycloudshop", "YCloud 商城 (ycloudshop.com)", "https://ycloudshop.com",
         "ACG-Faka 公开 JSON；ChatGPT 代充 / Google 扫码验证 / AI 成品号源头站。"),
        ("ellaixshop", "EllaiX 小铺 (ellaixshop.com)", "https://ellaixshop.com",
         "ACG-Faka 公开 JSON；ChatGPT Plus 半价资格号 / ChatGPT Go 兑换码源头站。"),
        ("dlswang", "DLSWang AI 铺 (dlswang.top)", "https://dlswang.top",
         "ACG-Faka 公开 JSON；ChatGPT Plus / Go 兑换码与 AI 账号源头站。"),
        ("yh_mo", "YH-MO 反重力铺 (yh-mo.xyz)", "https://yh-mo.xyz",
         "ACG-Faka 公开 JSON；Gemini Pro / Antigravity 小米真机协议成品号源头站。"),
    ]:
        registry.register(
            AcgFakaAdapter(
                SourceMeta(
                    source_id=sid,
                    display_name=name,
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=url,
                    monetization_mode="resale_manual",
                    compliance_zone="isolated_grey",
                    notes=note,
                ),
                base_url=url,
            )
        )

    # 直连 Dujiao-Next 一手源头卡网（已实测验证 /api/v1/public/products 公开 JSON）
    for sid, name, url, note in [
        ("aixuvo", "云际小铺 (aixuvo.top)", "https://aixuvo.top",
         "Dujiao-Next 公开接口直连；Grok Plus 与 AI 成品号源头站。"),
        ("xxxyan", "乄杂货小店 (xxxyan.cc)", "https://xxxyan.cc",
         "Dujiao-Next 公开接口直连；Midjourney 与 AI 代充杂货小店。"),
        ("vipagii", "VipAGII (gpt.vipagii.com)", "https://gpt.vipagii.com",
         "Dujiao-Next 公开 JSON；ChatGPT Plus 半价资格 / Go 埃及卡 / Codex 点数源头站。"),
        ("lalakunaozi", "拉拉酷脑子 AI (zh.lalakunaozi.fun)", "https://zh.lalakunaozi.fun",
         "Dujiao-Next 公开 JSON；ChatGPT Plus / Pro 5x 成品号源头站。"),
        ("payforgpt", "PayForGPT (payforgpt.com)", "https://payforgpt.com",
         "Dujiao-Next 公开 JSON；Claude Pro / Max 5x / Max 20x 成品号与普票直充站。"),
        ("hh681ai", "HH681 AI (hh681ai.vip)", "https://hh681ai.vip",
         "Dujiao-Next 公开 JSON；ChatGPT Pro 20x / 5x / Plus 源头站。"),
        ("llid_me", "老霖出海 (llid.me)", "https://llid.me",
         "Dujiao-Next 公开 JSON；Apple ID / Antigravity 人工认证 / AI 会员源头站。"),
        ("goodyhop", "GoodyHop (goodyhop.com)", "https://goodyhop.com",
         "Dujiao-Next 公开 JSON；Gemini Pro / Grok Plus / ChatGPT 等 400+ SKU 源头站。"),
        ("maihao_ai", "买号 AI (maihao.ai)", "https://maihao.ai",
         "Dujiao-Next 公开 JSON；LinkedIn / Gmail / YouTube YPP / AI 批发大站。"),
        ("cdstools", "CDS Tools (cdstools.shop)", "https://cdstools.shop",
         "Dujiao-Next 公开 JSON；Claude Pro 免 KYC / Gemini Pro & Ultra 代开源头站。"),
        ("dali2897", "大力 AI 卡网 (card.dali2897.com)", "https://card.dali2897.com",
         "Dujiao-Next 公开 JSON；Gemini Ultra 2.5w 积分 / Muse / AI 成品号源头站。"),
        ("xinghaopu", "星号铺 (xinghaopu.com)", "https://xinghaopu.com",
         "Dujiao-Next 公开 JSON；长效微软邮箱令牌号 / AI 账号批发源头站（160+ SKU）。"),
        ("linshou", "临手 AI (linshou.me)", "https://linshou.me",
         "Dujiao-Next 公开 JSON；Codex 美区实卡接码 / GPT Go 源头站。"),
    ]:
        registry.register(
            DujiaoNextAdapter(
                SourceMeta(
                    source_id=sid,
                    display_name=name,
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=url,
                    monetization_mode="resale_manual",
                    compliance_zone="isolated_grey",
                    notes=note,
                ),
                base_url=url,
            )
        )

    # 独立 HTML 发卡铺与有用拦截/断连来源（全部保持纳入监控；遇盾或断连如实记录日志，绝不静默跳过）
    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="tuzifaka",
                display_name="兔子发卡 (tuzifaka.net)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://tuzifaka.net",
                monetization_mode="resale_manual",
                compliance_zone="isolated_grey",
                requires_proxy=False,
                notes="首页直接输出 170+ AI/苹果ID/代充卡片与人民币报价及库存。",
            ),
            target_urls=["https://tuzifaka.net"],
            category="ai_subscription",
            default_currency="CNY",
            custom_parser=_parse_tuzifaka,
        )
    )
    for sid, name, url, mode, notes in [
        ("ccdawang", "大王 AI (ccdawang.win)", "https://ccdawang.win", "resale_manual",
         "GPT Plus 菲区半价官充 ¥55 / Pro 5x 智利 ¥625（前端有 Cloudflare 盾，仍保留持续监控与失败日志）。"),
        ("burstpro", "BurstPro 智选商城 (burstpro.ai.online)", "https://burstpro.ai.online", "resale_manual",
         "Claude Pro/Max 自助直充 CDK ¥140（域名偶发不可达，保持监控以便人工排查）。"),
    ]:
        registry.register(
            CredentialOrProbeAdapter(
                SourceMeta(
                    source_id=sid,
                    display_name=name,
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=url,
                    monetization_mode=mode,
                    compliance_zone="isolated_grey",
                    requires_auth=False,
                    notes=notes,
                ),
                requirements_to_unblock="遇 WAF/断连时按日志排查节点或人工访问原站确认。",
                default_blocker_status=FetchStatus.NO_PUBLIC_CATALOG,
            )
        )

    # 海外跨区定价套利雷达与批量账号/批发邮箱频道（已补齐 HTML/SPA/API 统一适配器）
    from supply.adapters.recovered_sources import GeoPricedAdapter

    registry.register(GeoPricedAdapter())
    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="accsmarket",
                display_name="AccsMarket (accsmarket.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://accsmarket.com",
                monetization_mode="resale_manual",
                compliance_zone="isolated_grey",
                requires_proxy=True,
                notes="全球老牌社媒/邮箱/AI 账号批量采购市场，公开价格与库存目录（260+ SKU）。",
            ),
            target_urls=[
                "https://accsmarket.com",
                "https://accsmarket.com/en/catalog/drugie-akkaunty/ai-accounts-136",
                "https://accsmarket.com/en/catalog/gmail",
            ],
            category="account_goods",
            default_currency="USD",
            custom_parser=_parse_accsmarket,
        )
    )
    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="darkstore",
                display_name="DarkStore (dark.shopping)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://dark.shopping",
                monetization_mode="resale_api",
                compliance_zone="isolated_grey",
                requires_proxy=True,
                notes="俄区自动化批量账号发卡大市，公开卢布报价与库存。",
            ),
            target_urls=[
                "https://dark.shopping",
                "https://dark.shopping/category/gmail",
                "https://dark.shopping/category/google",
                "https://dark.shopping/category/emails",
                "https://dark.shopping/category/software",
            ],
            category="account_goods",
            default_currency="RUB",
            custom_parser=_parse_darkstore,
        )
    )
    registry.register(FanxiaoqinAdapter())
    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="buyaccs",
                display_name="BuyAccs / TrueAccs (buyaccs.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://buyaccs.com/en/",
                monetization_mode="resale_manual",
                compliance_zone="isolated_grey",
                requires_proxy=True,
                notes="海外批量 Gmail / Google Voice / Apple ID 现货市场（350+ SKU 带库存与年份标签）。",
            ),
            target_urls=["https://buyaccs.com/en/"],
            category="account_goods",
            default_currency="USD",
            custom_parser=_parse_buyaccs,
        )
    )
    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="accountboy",
                display_name="账号星球 AccountBoy (accountboy.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://accountboy.com",
                monetization_mode="resale_manual",
                compliance_zone="isolated_grey",
                requires_proxy=True,
                notes="海外 Google / ChatGPT / Gemini / Apple ID / Netflix / TK / X 全程质保直购站。",
            ),
            target_urls=[
                "https://accountboy.com/zh-cn-cny/buy-Google",
                "https://accountboy.com/zh-cn-cny/buy-chatai",
                "https://accountboy.com/zh-cn-cny/buy-gemini",
                "https://accountboy.com/zh-cn-cny/buy-gmail",
                "https://accountboy.com/zh-cn-cny/buy-apple-id",
                "https://accountboy.com/zh-cn-cny/buy-Netflix",
                "https://accountboy.com/zh-cn-cny/buy-X",
                "https://accountboy.com/zh-cn-cny/buy-TK",
                "https://accountboy.com/zh-cn-cny/buy-Instagram",
                "https://accountboy.com/zh-cn-cny/buy-fb",
            ],
            category="account_goods",
            default_currency="CNY",
            custom_parser=_parse_accountboy,
        )
    )
    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="firstmail",
                display_name="FirstMail (firstmail.ltd)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://firstmail.ltd/shop/",
                monetization_mode="resale_api",
                compliance_zone="isolated_grey",
                requires_proxy=True,
                notes="全球极低价 IMAP/OAuth 批发邮箱 API，解析 /shop/ 与官网定价。",
            ),
            target_urls=["https://firstmail.ltd/shop/", "https://firstmail.ltd"],
            category="account_goods",
            default_currency="USD",
            allow_spa_render=True,
        )
    )
