# -*- coding: utf-8 -*-
"""分区 7：游戏点卡、礼品卡、加速器、海外交易集市 & 工具 API 市集适配器。"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional
from urllib.parse import urljoin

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
from supply.protocols.html_catalog import PricingPageAdapter, extract_next_data
from supply.protocols.shopify import ShopifyProductsAdapter
from supply.registry import AdapterRegistry
from supply.schema import FetchStatus, SourceFetchResult, SourceMeta, SupplyOffer

_SECTION = 7
_SECTION_NAME = "游戏点卡、礼品卡、游戏加速器与海外交易集市"


class BitrefillAdapter(BaseSourceAdapter):
    """Bitrefill：仅查询数字娱乐、游戏、流媒体、Apple/Google 与 eSIM 卡密（剔除普通商超百货卡）。"""

    meta = SourceMeta(
        source_id="bitrefill",
        display_name="Bitrefill (bitrefill.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://www.bitrefill.com",
        monetization_mode="resale_manual",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="全球主流礼品卡与预付卡平台，/api/omni 公开返回结构化商品与面额区间。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        seen: dict[str, SupplyOffer] = {}
        # 仅采样高需求数字娱乐、游戏、Apple/Google 与流媒体礼品卡，不拉取日常零售商超卡
        queries = ["steam", "apple", "google-play", "playstation", "xbox", "nintendo", "netflix", "spotify", "roblox", "discord"]
        last_resp: Optional[HttpResponse] = None

        for q in queries:
            resp = client.get("https://www.bitrefill.com/api/omni", params={"q": q}, use_proxy=True)
            last_resp = resp
            if not resp.ok:
                if q == queries[0]:
                    return self.result_from_http_failure(resp, method="json_api")
                continue
            try:
                data = json.loads(resp.text)
            except Exception:
                continue
            for prod in data.get("products") or []:
                if not isinstance(prod, dict):
                    continue
                pid = str(prod.get("_id") or prod.get("slug") or "")
                name = clean_text(prod.get("name"))
                if not pid or not name or pid in seen:
                    continue
                cur = str(prod.get("currency") or "").upper()
                prange = clean_text(prod.get("_priceRange") or "")
                pv, pm, parsed_cur, pt = parse_price_and_currency(
                    prange,
                    default_currency=cur,
                    allow_bare_number=True,
                )
                cats = [str(c).lower() for c in (prod.get("categories") or [])]
                # 仅保留游戏、流媒体、应用商店、eSIM 等数字娱乐礼品卡，剔除汽车轮胎/线下零售卡
                allowed_bit_cats = {"gaming", "games", "entertainment", "streaming", "esim", "voip", "software", "app-stores"}
                if cats and not any(c in allowed_bit_cats for c in cats):
                    continue
                slug = str(prod.get("slug") or pid)
                seen[pid] = self.make_offer(
                    external_id=pid,
                    title=name,
                    fetched_at=now,
                    summary=f"面额范围: {prange or '-'} | 评分: {prod.get('_ratingValue', '-')} ({prod.get('_reviewCount', 0)})",
                    raw_category=", ".join(str(c) for c in cats[:3]),
                    category="game_giftcard",
                    price=pv,
                    price_max=pm,
                    price_text=pt or prange,
                    currency=parsed_cur or cur,
                    in_stock=prod.get("inStock"),
                    delivery_mode="manual",
                    url=f"https://www.bitrefill.com/buy/{slug}/",
                    tags=[str(c) for c in cats[:5]],
                    specs={"rating": prod.get("_ratingValue"), "review_count": prod.get("_reviewCount")},
                )

        offers = list(seen.values())
        if not offers and last_resp is not None:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=last_resp.used_proxy,
                http_status=last_resp.status_code,
                blocker_type="empty_products",
                blocker_detail="/api/omni 未返回有效数字礼品卡",
            )

        # 并发拉取 /api/product/<slug> 补充使用说明、兑换步骤、条款与 FAQ
        def _pick_lang(val: Any) -> str:
            if isinstance(val, str):
                return val
            if isinstance(val, dict):
                return str(val.get("zh") or val.get("zh-CN") or val.get("en") or next((v for v in val.values() if isinstance(v, str)), ""))
            return ""

        def _fetch_bitrefill_detail(idx: int) -> tuple[int, str]:
            slug = offers[idx].url.rstrip("/").split("/")[-1]
            if not slug:
                return (idx, "")
            c = SupplyHttpClient(timeout=10.0, max_retries=1) if isinstance(client, SupplyHttpClient) else None
            active_c = c if c is not None else client
            try:
                dr = active_c.get(f"https://www.bitrefill.com/api/product/{slug}", use_proxy=True)
                if not dr.ok:
                    return (idx, "")
                d = json.loads(dr.text)
                if not isinstance(d, dict):
                    return (idx, "")
                sections: list[str] = []
                desc_md = html_to_markdown(_pick_lang(d.get("descriptions")), base_url="https://www.bitrefill.com")
                if desc_md:
                    sections.append(desc_md)
                inst_md = html_to_markdown(_pick_lang(d.get("instructions")), base_url="https://www.bitrefill.com")
                if inst_md:
                    sections.append(f"#### 兑换与激活步骤\n{inst_md}")
                pkgs = d.get("packages") or []
                if isinstance(pkgs, list) and pkgs:
                    pkg_lines = []
                    for pk in pkgs[:15]:
                        if isinstance(pk, dict) and pk.get("display"):
                            usd_p = pk.get("usdPrice")
                            usd_hint = f"（约 ${usd_p} USD）" if usd_p else ""
                            pkg_lines.append(f"- 面额 {pk['display']}{usd_hint}")
                    if pkg_lines:
                        sections.append("#### 可选面额\n" + "\n".join(pkg_lines))
                kv = format_kv_markdown(
                    "适用范围与规则",
                    [
                        ("适用国家/地区", d.get("countries")),
                        ("兑换方式", d.get("redemptionMethods")),
                        ("使用方式", d.get("usageMethods")),
                    ],
                )
                if kv:
                    sections.append(kv)
                terms_md = html_to_markdown(_pick_lang(d.get("terms")), base_url="https://www.bitrefill.com", max_len=2000)
                if terms_md:
                    sections.append(f"#### 使用条款与限制\n{terms_md}")
                faq_list = d.get("faq") or []
                if isinstance(faq_list, list) and faq_list:
                    faq_lines = ["#### 常见问题"]
                    for fq in faq_list[:5]:
                        if not isinstance(fq, dict):
                            continue
                        q_txt = clean_text(parse_html_soup(_pick_lang(fq.get("question"))).get_text(" "))
                        a_txt = clean_text(parse_html_soup(_pick_lang(fq.get("answer"))).get_text(" "), max_len=300)
                        if q_txt and a_txt:
                            faq_lines.append(f"- **Q: {q_txt}**\n  {a_txt}")
                    if len(faq_lines) > 1:
                        sections.append("\n".join(faq_lines))
                return (idx, "\n\n".join(sections))
            except Exception:
                return (idx, "")
            finally:
                if c is not None:
                    c.close()

        enriched = 0
        if offers:
            if isinstance(client, SupplyHttpClient):
                with ThreadPoolExecutor(max_workers=8) as pool:
                    for idx, d_md in pool.map(_fetch_bitrefill_detail, range(len(offers))):
                        if d_md:
                            offers[idx] = offers[idx].model_copy(update={"detail_markdown": d_md})
                            enriched += 1
            else:
                for idx in range(len(offers)):
                    _, d_md = _fetch_bitrefill_detail(idx)
                    if d_md:
                        offers[idx] = offers[idx].model_copy(update={"detail_markdown": d_md})
                        enriched += 1

        return self.make_result(
            status=FetchStatus.OK,
            offers=offers,
            is_complete_snapshot=False,
            method="json_api",
            used_proxy=last_resp.used_proxy if last_resp else True,
            http_status=last_resp.status_code if last_resp else 200,
            data_quality_notes=f"通过 Bitrefill /api/omni 抓取 {len(offers)} 条数字礼品卡（其中 {enriched} 条已补齐兑换步骤与使用条款）",
            fetched_at=now,
        )


class PlatiMarketAdapter(BaseSourceAdapter):
    """Plati.market / Digiseller：通过公开 Digiseller 搜索 API (`plati.io/api/search.ashx`) 抓取商品。"""

    meta = SourceMeta(
        source_id="plati_market",
        display_name="Plati.market / Digiseller (plati.io)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://plati.market",
        monetization_mode="cps_affiliate",
        compliance_zone="isolated_grey",
        requires_proxy=True,
        notes="主站网页有 DDoS-Guard 盾，但官方 Digiseller search.ashx JSON 接口稳定可用；注意防黑卡找回（原生支持 Digiseller 全站 ?ai=<partner_id> 一次配置 CPS 返佣）。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        queries = [
            "chatgpt", "claude", "gemini", "cursor", "grok", "perplexity",
            "midjourney", "antigravity", "copilot", "codex",
            "google voice", "gcp",
            "youtube premium", "adobe", "canva", "capcut",
            "steam", "windows", "office", "spotify", "netflix",
        ]
        seen: dict[str, SupplyOffer] = {}
        last_resp: Optional[HttpResponse] = None

        for q in queries:
            resp = client.get(
                "https://plati.io/api/search.ashx",
                params={"query": q, "pagesize": 30, "response": "json"},
                use_proxy=True,
            )
            last_resp = resp
            if not resp.ok:
                if q == queries[0]:
                    return self.result_from_http_failure(resp, method="json_api")
                continue
            try:
                items = json.loads(resp.text).get("items") or []
            except Exception:
                continue
            for it in items:
                if not isinstance(it, dict) or not it.get("id"):
                    continue
                iid = str(it["id"])
                if iid in seen:
                    continue
                title = clean_text(it.get("name_eng") or it.get("name") or "")
                if not title:
                    continue
                p_usd = it.get("price_usd")
                try:
                    pv = float(p_usd) if p_usd is not None else None
                except (TypeError, ValueError):
                    pv = None
                if q in ("chatgpt", "claude", "gemini", "cursor", "grok", "perplexity", "midjourney", "antigravity", "copilot", "codex"):
                    cat = "ai_subscription"
                elif q in ("windows", "office", "adobe", "canva", "capcut"):
                    cat = "software"
                elif q in ("youtube premium", "spotify", "netflix"):
                    cat = "streaming_shared"
                elif q in ("google voice", "gcp"):
                    cat = "account_goods"
                else:
                    cat = "game_giftcard"
                raw_desc = str(it.get("description_eng") or it.get("description") or "")
                desc_md = html_to_markdown(raw_desc, base_url="https://plati.market")
                seller_kv = format_kv_markdown(
                    "卖家信誉与成交数据",
                    [
                        ("卖家", it.get("seller_name")),
                        ("卖家评分", it.get("seller_rating")),
                        ("累计销量", it.get("numsold")),
                        ("好评数 / 差评数", f"{it.get('count_positiveresponses', '-')} / {it.get('count_negativeresponses', '-')}"),
                        ("退单数", it.get("count_returns")),
                        ("联盟返佣比例", f"{it.get('partner_commiss')}%" if it.get("partner_commiss") else ""),
                    ],
                )
                plati_detail = "\n\n".join(s for s in (desc_md, seller_kv) if s)
                seen[iid] = self.make_offer(
                    external_id=iid,
                    title=title,
                    fetched_at=now,
                    summary=f"卖家: {it.get('seller_name', '-')} (评分 {it.get('seller_rating', '-')}) | 已售: {it.get('numsold', '-')}",
                    raw_category=q,
                    category=cat,
                    price=pv,
                    price_text=f"${pv:g}" if pv is not None else "",
                    currency="USD" if pv is not None else "",
                    in_stock=True,
                    delivery_mode="auto_card",
                    url=str(it.get("url") or f"https://plati.market/itm/{iid}"),
                    cover=str(it.get("image") or ""),
                    shop_name=clean_text(it.get("seller_name") or ""),
                    detail_markdown=plati_detail,
                    tags=[q],
                    specs={
                        "numsold": it.get("numsold"),
                        "price_rur": it.get("price_rur"),
                        "positive_reviews": it.get("count_positiveresponses"),
                        "negative_reviews": it.get("count_negativeresponses"),
                        "partner_commiss": it.get("partner_commiss"),
                    },
                )

        offers = list(seen.values())
        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=last_resp.used_proxy if last_resp else True,
                http_status=last_resp.status_code if last_resp else None,
                blocker_type="empty_search",
                blocker_detail="plati.io/api/search.ashx 未返回有效商品",
            )
        return self.make_result(
            status=FetchStatus.OK,
            offers=offers,
            is_complete_snapshot=False,
            method="json_api",
            used_proxy=last_resp.used_proxy if last_resp else True,
            http_status=last_resp.status_code if last_resp else 200,
            data_quality_notes=f"通过 Digiseller search.ashx 检索 {len(queries)} 类核心关键词，入库 {len(offers)} 件商品",
            fetched_at=now,
        )


class DriffleAdapter(BaseSourceAdapter):
    """Driffle：解析 Next.js SSR `__NEXT_DATA__` 内的游戏 Key、订阅与礼品卡热销集合。"""

    meta = SourceMeta(
        source_id="driffle",
        display_name="Driffle (driffle.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://driffle.com",
        monetization_mode="resale_manual",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="Next.js SSR 完整输出热销游戏 Key、订阅卡与礼品卡实时价格及返现率。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://driffle.com", use_proxy=True)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="html_parse")
        nd = extract_next_data(resp.text)
        if not nd:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="html_parse",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="missing_next_data",
                blocker_detail="页面未包含 __NEXT_DATA__",
            )
        pp = (nd.get("props") or {}).get("pageProps") or {}
        mc = pp.get("mainCollection") or {}
        seen: dict[str, SupplyOffer] = {}
        for bucket_name, items in (mc.items() if isinstance(mc, dict) else []):
            if not isinstance(items, list):
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                pid = str(it.get("offerId") or it.get("productId") or it.get("slug") or "")
                title = clean_text(it.get("title"))
                if not pid or not title or pid in seen:
                    continue
                price_val = None
                if it.get("price") is not None:
                    try:
                        price_val = float(it["price"])
                    except (TypeError, ValueError):
                        pass
                mrp_val = None
                if it.get("mrp") is not None:
                    try:
                        mrp_val = float(it["mrp"])
                    except (TypeError, ValueError):
                        pass
                slug = str(it.get("slug") or "")
                seen[pid] = self.make_offer(
                    external_id=pid,
                    title=title,
                    fetched_at=now,
                    summary=f"区域: {it.get('regionName', '-')} | 类型: {it.get('productType', '-')} | 集合: {bucket_name}",
                    raw_category=clean_text(str(it.get("productType") or bucket_name)),
                    category="game_giftcard",
                    price=price_val,
                    price_text=f"${price_val:g}" if price_val is not None else "",
                    currency="USD" if price_val is not None else "",
                    original_price=mrp_val if mrp_val and price_val and mrp_val > price_val else None,
                    in_stock=True,
                    delivery_mode="",
                    url=f"https://driffle.com/{slug}" if slug else "https://driffle.com",
                    cover=str(it.get("image") or ""),
                    tags=[str(it.get("regionName") or ""), str(it.get("productType") or "")],
                    specs={
                        "offer_id": it.get("offerId"),
                        "product_id": it.get("productId"),
                        "slug": slug,
                        "region_name": it.get("regionName"),
                        "product_type": it.get("productType"),
                        "bucket": bucket_name,
                    },
                )
        offers = list(seen.values())

        # 并发补抓 Driffle 商品详情页 __NEXT_DATA__，提取游戏介绍、区域限制、激活说明与配置要求
        def _fetch_driffle_detail(idx: int) -> tuple[int, str, dict[str, Any]]:
            u = offers[idx].url
            if u == "https://driffle.com":
                return (idx, "", {})
            c = SupplyHttpClient(timeout=10.0, max_retries=1) if isinstance(client, SupplyHttpClient) else None
            active_c = c if c is not None else client
            try:
                dr = active_c.get(u, use_proxy=True)
                if not dr.ok:
                    return (idx, "", {})
                sub_nd = extract_next_data(dr.text)
                if not sub_nd:
                    return (idx, "", {})
                p_data = ((sub_nd.get("props") or {}).get("pageProps") or {}).get("product") or {}
                pdata = p_data.get("data") if isinstance(p_data.get("data"), dict) else p_data
                if not isinstance(pdata, dict):
                    return (idx, "", {})
                sections: list[str] = []
                notice = html_to_markdown(str(pdata.get("notice") or ""), base_url="https://driffle.com")
                if notice:
                    sections.append(f"#### 重要购买提醒\n> {notice}")
                reg_lim = html_to_markdown(str(pdata.get("regionalLimitations") or ""), base_url="https://driffle.com")
                if reg_lim:
                    sections.append(f"#### 区域限制\n{reg_lim}")
                works = (pdata.get("worksIn") or {}) if isinstance(pdata.get("worksIn"), dict) else {}
                publishers = [p.get("name") for p in (pdata.get("publishers") or []) if isinstance(p, dict) and p.get("name")]
                developers = [d.get("name") for d in (pdata.get("developers") or []) if isinstance(d, dict) and d.get("name")]
                allowed_cnt = len(works.get("allowedCountries") or []) if works.get("allowedCountries") else None
                kv = format_kv_markdown(
                    "游戏与激活信息",
                    [
                        ("平台", pdata.get("platform")),
                        ("地区版本", (pdata.get("productRegion") or {}).get("name") if isinstance(pdata.get("productRegion"), dict) else pdata.get("productRegion")),
                        ("发行商", publishers),
                        ("开发商", developers),
                        ("支持语言", pdata.get("language")),
                        ("类型标签", pdata.get("genres")),
                        ("发行日期", pdata.get("releaseDate")),
                        ("可激活国家数", allowed_cnt),
                    ],
                )
                if kv:
                    sections.append(kv)
                desc_md = html_to_markdown(str(pdata.get("description") or ""), base_url="https://driffle.com")
                if desc_md:
                    sections.append(f"#### 游戏详情介绍\n{desc_md}")
                sys_req = pdata.get("systemRequirements")
                if isinstance(sys_req, dict) and sys_req:
                    req_lines = ["#### 系统配置要求"]
                    for plat_name, tiers in sys_req.items():
                        if isinstance(tiers, dict):
                            for tier_name, specs_d in tiers.items():
                                if isinstance(specs_d, dict) and specs_d:
                                    parts = [f"{sk}: {sv}" for sk, sv in specs_d.items() if sv]
                                    if parts:
                                        req_lines.append(f"- **{plat_name} ({tier_name})**：" + " | ".join(parts))
                    if len(req_lines) > 1:
                        sections.append("\n".join(req_lines))
                extra_specs = {
                    "platform": pdata.get("platform"),
                    "release_date": pdata.get("releaseDate"),
                    "publishers": publishers,
                    "developers": developers,
                    "allowed_countries_count": allowed_cnt,
                }
                clean_extra = {k: v for k, v in extra_specs.items() if v not in (None, "", [])}
                return (idx, "\n\n".join(sections), clean_extra)
            except Exception:
                return (idx, "", {})
            finally:
                if c is not None:
                    c.close()

        enriched = 0
        if offers:
            if isinstance(client, SupplyHttpClient):
                with ThreadPoolExecutor(max_workers=8) as pool:
                    for idx, d_md, extra_sp in pool.map(_fetch_driffle_detail, range(len(offers))):
                        upd: dict[str, Any] = {}
                        if d_md:
                            upd["detail_markdown"] = d_md
                            enriched += 1
                        if extra_sp:
                            merged_sp = dict(offers[idx].specs)
                            merged_sp.update(extra_sp)
                            upd["specs"] = merged_sp
                        if upd:
                            offers[idx] = offers[idx].model_copy(update=upd)
            else:
                for idx in range(len(offers)):
                    _, d_md, extra_sp = _fetch_driffle_detail(idx)
                    upd = {}
                    if d_md:
                        upd["detail_markdown"] = d_md
                        enriched += 1
                    if extra_sp:
                        merged_sp = dict(offers[idx].specs)
                        merged_sp.update(extra_sp)
                        upd["specs"] = merged_sp
                    if upd:
                        offers[idx] = offers[idx].model_copy(update=upd)

        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=False,
            method="html_parse",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"从 Driffle __NEXT_DATA__ 抽取 {len(offers)} 个游戏/礼品卡报价（其中 {enriched} 个已补齐详情与配置要求）",
            fetched_at=now,
        )


class EldoradoAdapter(BaseSourceAdapter):
    """Eldorado.gg：通过官方公开 `/api/flexibleOffers` 接口拉取 Steam/Valorant/Fortnite/Roblox 等真实报价。"""

    meta = SourceMeta(
        source_id="eldorado",
        display_name="Eldorado.gg (eldorado.gg)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://www.eldorado.gg",
        monetization_mode="resale_manual",
        compliance_zone="isolated_grey",
        requires_proxy=True,
        notes="海外数字游戏账号/点卡交易平台，/api/flexibleOffers 免登直接返回实时报价（美元）。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        queries = [
            (16, "Account", "Fortnite"),
            (17, "Account", "Valorant"),
            (33, "Account", "Roblox"),
            (22, "Account", "League of Legends"),
        ]
        seen: dict[str, SupplyOffer] = {}
        last_resp: Optional[HttpResponse] = None

        for game_id, cat, game_name in queries:
            resp = client.get(
                "https://www.eldorado.gg/api/flexibleOffers",
                params={"gameId": game_id, "category": cat, "pageSize": 25},
                use_proxy=True,
            )
            last_resp = resp
            if not resp.ok:
                if game_id == queries[0][0]:
                    return self.result_from_http_failure(resp, method="json_api")
                continue
            try:
                results = json.loads(resp.text).get("results") or []
            except Exception:
                continue
            for item in results:
                off = item.get("offer") if isinstance(item, dict) else None
                if not isinstance(off, dict) or not off.get("id"):
                    continue
                oid = str(off["id"])
                if oid in seen:
                    continue
                title = clean_text(off.get("offerTitle") or "")
                if not title:
                    continue
                p_usd = (off.get("pricePerUnitInUSD") or {}).get("amount") if isinstance(off.get("pricePerUnitInUSD"), dict) else None
                try:
                    pv = float(p_usd) if p_usd is not None else None
                except (TypeError, ValueError):
                    pv = None
                if pv is None or pv <= 0:
                    continue
                qty = off.get("quantity")
                seo = off.get("gameSeoAlias") or ""
                seller_info = item.get("user") if isinstance(item.get("user"), dict) else {}
                order_info = item.get("userOrderInfo") if isinstance(item.get("userOrderInfo"), dict) else {}
                attrs_list: list[tuple[str, Any]] = [
                    ("卖家用户名", seller_info.get("username")),
                    ("卖家评分 / 评价数", f"{order_info.get('reviewScore', '-')}% ({order_info.get('ratingCount', 0)} 条)" if order_info else ""),
                    ("好评 / 差评", f"{order_info.get('positiveCount', '-')} / {order_info.get('negativeCount', '-')}" if order_info else ""),
                    ("是否带原始邮箱", off.get("hasOriginalEmail") if "hasOriginalEmail" in off else None),
                    ("承诺交付时效", off.get("guaranteedDeliveryTime")),
                    ("折扣比例", f"{off.get('discountPercentage')}%" if off.get("discountPercentage") else ""),
                ]
                for env in (off.get("tradeEnvironmentValues") or []):
                    if isinstance(env, dict) and env.get("name") and env.get("value"):
                        attrs_list.append((str(env["name"]), env["value"]))
                for attr in (off.get("attributes") or []):
                    if isinstance(attr, dict) and attr.get("name"):
                        vals = [str(v.get("name")) for v in (attr.get("values") or []) if isinstance(v, dict) and v.get("name")]
                        if vals:
                            attrs_list.append((str(attr["name"]), vals))
                eld_sections: list[str] = []
                eld_kv = format_kv_markdown("商品属性与卖家信誉", attrs_list)
                if eld_kv:
                    eld_sections.append(eld_kv)
                raw_eld_desc = re.sub(r"\n{3,}", "\n\n", str(off.get("description") or "").replace("\r\n", "\n").strip())
                if raw_eld_desc:
                    eld_sections.append(f"#### 卖家原始商品说明\n{raw_eld_desc}")
                seen[oid] = self.make_offer(
                    external_id=oid,
                    title=f"[{game_name}] {title}",
                    fetched_at=now,
                    summary=f"库存 {qty or '-'} | 交付 {off.get('guaranteedDeliveryTime', '-')} | 折扣 {off.get('discountPercentage', 0)}%",
                    raw_category=f"{game_name} {cat}",
                    category="game_giftcard",
                    price=pv,
                    price_text=f"${pv:g}",
                    currency="USD",
                    in_stock=bool(qty and int(qty) > 0),
                    stock_count=int(qty) if isinstance(qty, int) else None,
                    delivery_mode="manual",
                    url=f"https://www.eldorado.gg/{seo}/{cat.lower()}/{oid}" if seo else "https://www.eldorado.gg",
                    shop_name=clean_text(seller_info.get("username") or ""),
                    detail_markdown="\n\n".join(eld_sections),
                    tags=[game_name, cat],
                )

        offers = list(seen.values())
        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=False,
            method="json_api",
            used_proxy=last_resp.used_proxy if last_resp else True,
            http_status=last_resp.status_code if last_resp else None,
            data_quality_notes=f"通过 Eldorado /api/flexibleOffers 获取 {len(offers)} 条实时游戏/数字交易报价",
            fetched_at=now,
        )


def _parse_z2u_offers(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 Z2U AI 账号/数字交易类目列表页实时美元报价（`div.itemList` / `div.productCardStyle-2`）。"""
    soup = parse_html_soup(resp.text)
    cards = soup.select("div.itemList")
    if not cards:
        cards = soup.select("div.productCardStyle-2")

    page_url = resp.final_url or resp.url or "https://www.z2u.com"
    path_parts = [p for p in page_url.split("?")[0].split("/") if p and p not in ("https:", "http:", "www.z2u.com", "z2u.com")]
    slug = path_parts[0] if path_parts else ""
    raw_cat = f"Z2U AI ({slug})" if slug else "Z2U AI Accounts"

    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for card in cards:
        txt = clean_text(card.get_text(" "))
        price_el = card.select_one(".priceTxt")
        price_src = clean_text(price_el.get_text(" ")) if price_el is not None else txt
        m_price = re.search(r"(?:from\s*)?\$\s*([0-9]+(?:\.[0-9]+)?)", price_src, re.I)
        if not m_price and price_el is not None:
            m_price = re.search(r"([0-9]+(?:\.[0-9]+)?)", price_src)
        if not m_price:
            continue
        pv = float(m_price.group(1))
        if pv <= 0:
            continue

        a = card.find("a", href=True)
        href = (a.get("href") or "").strip() if a else ""
        title_el = card.select_one(".productName .title") or card.select_one("h2, h3, h4, .title, a[title]") or a
        title = clean_text(
            (title_el.get("title") if title_el and title_el.get("title") else (title_el.get_text(" ") if title_el else txt.split("$")[0])),
            max_len=140,
        )
        if not title or len(title) < 4:
            continue

        ext_id = stable_id("z2u", href or title)
        if ext_id in seen:
            continue
        seen.add(ext_id)

        offers_el = card.select_one(".offerItem .numberTxt")
        offers_hint = clean_text(offers_el.get_text(" ")) if offers_el is not None else ""
        sub_el = card.select_one(".subtitle")
        subtitle = clean_text(sub_el.get_text(" ")) if sub_el is not None else ""
        img_el = card.select_one("img.pcProductImg") or card.find("img")
        cover_raw = str((img_el.get("lay-src") or img_el.get("data-src") or img_el.get("src") or "") if img_el else "").strip()
        cover = urljoin("https://www.z2u.com", cover_raw) if cover_raw and not cover_raw.startswith("data:") else ""

        summary_parts = [p for p in (subtitle, offers_hint, f"最低 ${pv:g}") if p]
        offers.append(
            adapter.make_offer(
                external_id=ext_id,
                title=title,
                fetched_at=now,
                summary=" | ".join(summary_parts) if summary_parts else clean_text(txt, max_len=240),
                raw_category=raw_cat,
                category=infer_digital_category(f"{slug} {title}", default="ai_subscription"),
                price=pv,
                price_text=f"${pv:g}",
                currency="USD",
                in_stock=True,
                delivery_mode="manual",
                url=urljoin("https://www.z2u.com", href) if href else page_url,
                cover=cover,
                tags=[t for t in ("z2u", slug) if t],
                specs={"category_slug": slug, "offers_hint": offers_hint, "subtitle": subtitle},
                detail_markdown=html_to_markdown(str(card), base_url="https://www.z2u.com"),
            )
        )
        if len(offers) >= 80:
            break
    return offers


def _parse_cn_api_market(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    soup = parse_html_soup(resp.text)
    base = resp.final_url or adapter.meta.homepage
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for a in soup.select("a[href*='/docs/api/id/'], a[href*='/apiview/'], a[href*='/api/']"):
        href = (a.get("href") or "").strip()
        if href in ("/api/", "/api", "/docs/api/"):
            continue
        p = a.find_parent(["li", "div", "tr"]) or a
        txt = clean_text(p.get_text(" "), max_len=200)
        title = clean_text(a.get_text(" "), max_len=90)
        if not title or len(title) < 2 or title in ("API", "全部API", "更多"):
            continue
        ext_id = stable_id(adapter.meta.source_id, href)
        if ext_id in seen:
            continue
        seen.add(ext_id)
        pv, pm, cur, pt = parse_price_and_currency(txt, default_currency="CNY")
        if pv is None:
            continue
        offers.append(
            adapter.make_offer(
                external_id=ext_id,
                title=title,
                fetched_at=now,
                summary=txt,
                raw_category="API数据接口",
                category="api_tool",
                price=pv,
                price_max=pm,
                price_text=pt,
                currency=cur,
                in_stock=True,
                delivery_mode="api_call",
                url=urljoin(base, href),
            )
        )
        if len(offers) >= 50:
            break
    return offers


def _parse_k4g_next_data(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 K4G (`__NEXT_DATA__`) 热销/促销游戏与软件激活码报价。"""
    nd = extract_next_data(resp.text)
    if not nd:
        return []
    data = nd.get("props", {}).get("pageProps", {}).get("data", {})
    if not isinstance(data, dict):
        return []
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for bucket in ("bestsellers", "homepage_promo", "upcoming"):
        items = data.get(bucket) or []
        if not isinstance(items, list):
            continue
        for it in items:
            if not isinstance(it, dict):
                continue
            eid = str(it.get("id") or it.get("slug") or "").strip()
            title = clean_text(it.get("title") or "")
            if not eid or not title or eid in seen:
                continue
            fo = it.get("featured_offer") if isinstance(it.get("featured_offer"), dict) else {}
            pmap = fo.get("price") if isinstance(fo.get("price"), dict) else {}
            usd_entry = pmap.get("USD") if isinstance(pmap.get("USD"), dict) else {}
            eur_entry = pmap.get("EUR") if isinstance(pmap.get("EUR"), dict) else {}
            cur = "USD" if usd_entry.get("price") else ("EUR" if eur_entry.get("price") else "")
            raw_p = usd_entry.get("price") or eur_entry.get("price")
            try:
                pv = float(raw_p) if raw_p is not None else 0.0
            except (TypeError, ValueError):
                pv = 0.0
            if pv <= 0 or not cur:
                continue
            seen.add(eid)

            ret_map = fo.get("retail_price") if isinstance(fo.get("retail_price"), dict) else {}
            raw_orig = ret_map.get(cur)
            try:
                orig_p = float(raw_orig) if raw_orig is not None and float(raw_orig) > pv else None
            except (TypeError, ValueError):
                orig_p = None

            slug = str(it.get("slug") or "").strip()
            owner = fo.get("owner") if isinstance(fo.get("owner"), dict) else {}
            shop_name = clean_text(owner.get("username") or "")
            cover = ""
            cov_obj = it.get("cover")
            if isinstance(cov_obj, str):
                cover = cov_obj
            elif isinstance(cov_obj, dict):
                cover = str(cov_obj.get("url") or cov_obj.get("resource") or "")

            offers.append(
                adapter.make_offer(
                    external_id=eid,
                    title=title,
                    fetched_at=now,
                    summary=f"近期销量 {it.get('recent_sales', '-')} | 卖家 {shop_name or '-'} | {bucket}",
                    raw_category="游戏与软件激活码",
                    category=infer_digital_category(title, default="game_giftcard"),
                    price=pv,
                    price_text=f"{cur} {pv:g}",
                    currency=cur,
                    original_price=orig_p,
                    in_stock=True,
                    delivery_mode="auto_card",
                    url=f"https://k4g.com/product/{slug}" if slug else "https://k4g.com",
                    cover=cover,
                    shop_name=shop_name,
                    tags=["k4g", bucket],
                )
            )
    return offers


def _parse_instant_gaming(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 Instant Gaming (`article.item`) 折扣游戏与点卡列表。"""
    soup = parse_html_soup(resp.text)
    base_url = resp.final_url or "https://www.instant-gaming.com"
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for card in soup.select("article.item"):
        link = card.select_one("a.cover[href], a[href]")
        href = str(link.get("href") or "").strip() if link else ""
        img = card.select_one("img")
        raw_title = (img.get("alt") if img else "") or (link.get("title") if link else "")
        title = clean_text(raw_title or "", max_len=140)
        if title.lower().startswith("buy "):
            title = title[4:].strip()
        if not title:
            continue
        ext_id = stable_id("instant_gaming", href or title)
        if ext_id in seen:
            continue
        txt = clean_text(card.get_text(" "))
        pv, pm, cur, pt = parse_price_and_currency(txt, default_currency="EUR")
        if pv is None or pv <= 0:
            continue
        seen.add(ext_id)
        cover = str((img.get("data-src") or img.get("src")) if img else "")
        if cover.endswith("lazy.svg") and img and img.get("data-src"):
            cover = str(img.get("data-src"))
        offers.append(
            adapter.make_offer(
                external_id=ext_id,
                title=title,
                fetched_at=now,
                summary=clean_text(txt, max_len=200),
                raw_category="折扣正版游戏Key",
                category="game_giftcard",
                price=pv,
                price_max=pm,
                price_text=pt or f"{cur} {pv:g}",
                currency=cur or "EUR",
                in_stock=True,
                delivery_mode="cps_redirect",
                url=urljoin(base_url, href) if href else base_url,
                cover=urljoin(base_url, cover) if cover else "",
            )
        )
    return offers


def _parse_eshop_prices(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 eShop-Prices (`a.games-list-item`) Switch 跨区最低价列表（保留真实页面币种）。"""
    soup = parse_html_soup(resp.text)
    base_url = resp.final_url or "https://eshop-prices.com"
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for a in soup.select("a.games-list-item"):
        href = str(a.get("href") or "").strip()
        txt = clean_text(a.get_text(" "))
        if not txt:
            continue
        pv, pm, cur, pt = parse_price_and_currency(txt, default_currency="USD")
        if pv is None or pv <= 0:
            continue
        if cur == "CNY" and ("¥" in pt or "￥" in pt) and not any(k in pt.upper() for k in ("CNY", "RMB", "元")):
            cur = "JPY"
        title = clean_text(txt[: txt.find(pt)] if pt and pt in txt else txt, max_len=140)
        if not title:
            continue
        ext_id = stable_id("eshop_prices", href or title)
        if ext_id in seen:
            continue
        seen.add(ext_id)
        offers.append(
            adapter.make_offer(
                external_id=ext_id,
                title=title,
                fetched_at=now,
                summary=f"Switch 跨区比价参考 {pt}",
                raw_category="Switch跨区低价雷达",
                category="game_giftcard",
                price=pv,
                price_max=pm,
                price_text=pt,
                currency=cur or "USD",
                in_stock=True,
                delivery_mode="manual",
                url=urljoin(base_url, href) if href else base_url,
            )
        )
    return offers


def _parse_wmcentre(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 WMCentre (`div.recommend_grup .row`) Digiseller 集市美元商品报价。"""
    soup = parse_html_soup(resp.text)
    base_url = resp.final_url or "https://wmcentre.net/en/"
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for a in soup.select("a.name_game"):
        href = str(a.get("href") or "").strip()
        title = clean_text(a.get_text(" "), max_len=160)
        if not title:
            continue
        row = a.find_parent("div", class_="row") or a.parent
        p_el = row.select_one(".price") if row else None
        raw_p = clean_text(p_el.get_text(" ") if p_el else (row.get_text(" ") if row else ""))
        pv, pm, cur, pt = parse_price_and_currency(raw_p, default_currency="USD")
        if pv is None or pv <= 0:
            continue
        ext_id = stable_id("wmcentre", href or title)
        if ext_id in seen:
            continue
        seen.add(ext_id)
        img = row.select_one("a.photo_game img, img") if row else None
        cover = urljoin(base_url, str(img.get("src") or "")) if img and img.get("src") else ""
        offers.append(
            adapter.make_offer(
                external_id=ext_id,
                title=title,
                fetched_at=now,
                summary=f"WMCentre | {pt or f'${pv:g}'}",
                raw_category="Digiseller数字集市",
                category=infer_digital_category(title, default="game_giftcard"),
                price=pv,
                price_max=pm,
                price_text=pt or f"{cur} {pv:g}",
                currency=cur or "USD",
                in_stock=True,
                delivery_mode="auto_card",
                url=urljoin(base_url, href) if href else base_url,
                cover=cover,
            )
        )
    return offers


def _parse_ggsel(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 GGsel (`/en/`, `div[data-testid='card']`) 俄区/英文数字商品卡片。"""
    soup = parse_html_soup(resp.text)
    base_url = resp.final_url or "https://ggsel.net/en/"
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for card in soup.select("div[data-testid='card']"):
        p_wrap = card.select_one("[class*='priceWrap']")
        p_raw = clean_text(p_wrap.get_text(" ") if p_wrap else "")
        matches = list(re.finditer(r"([0-9]+(?:[.,][0-9]+)?)\s*(\$|₽|€|USD|RUB|EUR)|(\$)\s*([0-9]+(?:[.,][0-9]+)?)", p_raw, re.I))
        parsed_vals: list[tuple[float, str, str]] = []
        for m in matches:
            tok = m.group(0)
            pv_i, _, cur_i, pt_i = parse_price_and_currency(tok, default_currency="USD")
            if pv_i is not None and pv_i > 0:
                parsed_vals.append((pv_i, cur_i or "USD", pt_i or tok))
        if not parsed_vals:
            continue
        parsed_vals.sort(key=lambda x: x[0])
        pv, cur, pt = parsed_vals[0]
        orig_p = parsed_vals[-1][0] if parsed_vals[-1][0] > pv else None

        links = card.select("a[href]")
        href = str(links[0].get("href") or "").strip() if links else ""
        # 卡片内标题通常位于链接文本或去掉价格后的正文
        title = ""
        for a in links:
            t_cand = clean_text(a.get_text(" "), max_len=140)
            if t_cand and len(t_cand) > 6 and not re.fullmatch(r"[\d\W]+", t_cand):
                title = t_cand
                break
        if not title:
            full_t = clean_text(card.get_text(" "))
            if p_raw and p_raw in full_t:
                full_t = clean_text(full_t.split(p_raw, 1)[-1])
            for noise in ("Purchase Subscription", "Buy", "1 000+ sales"):
                full_t = full_t.replace(noise, "").strip()
            title = clean_text(full_t, max_len=140)
        if not title:
            continue
        ext_id = stable_id("ggsel", href or title)
        if ext_id in seen:
            continue
        seen.add(ext_id)
        offers.append(
            adapter.make_offer(
                external_id=ext_id,
                title=title,
                fetched_at=now,
                summary=clean_text(card.get_text(" "), max_len=220),
                raw_category="GGsel海外发卡集市",
                category=infer_digital_category(title, default="game_giftcard"),
                price=pv,
                price_text=pt,
                currency=cur,
                original_price=orig_p,
                in_stock=True,
                delivery_mode="auto_card",
                url=urljoin(base_url, href) if href else base_url,
            )
        )
    return offers


def _parse_allkeyshop(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 AllKeyShop (`a[href*='compare-prices']`) 全网游戏 Key 最低比价。"""
    soup = parse_html_soup(resp.text)
    base_url = resp.final_url or "https://www.allkeyshop.com/blog/"
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for a in soup.select("a[href*='compare-prices']"):
        href = str(a.get("href") or "").strip()
        if not href or href in seen:
            continue
        txt = clean_text(a.get_text(" "))
        pv, pm, cur, pt = parse_price_and_currency(txt, default_currency="EUR")
        if pv is None or pv <= 0:
            continue
        img = a.select_one("img")
        raw_t = str(a.get("title") or (img.get("alt") if img else "") or "")
        title = clean_text(raw_t, max_len=140)
        if title.lower().endswith(" price"):
            title = title[:-6].strip()
        if not title:
            title = clean_text(txt.replace("Compare Prices", ""), max_len=120)
        if not title:
            continue
        seen.add(href)
        cover = str(img.get("src") or img.get("data-src") or "") if img else ""
        offers.append(
            adapter.make_offer(
                external_id=stable_id("allkeyshop", href),
                title=title,
                fetched_at=now,
                summary=clean_text(txt, max_len=200),
                raw_category="全网Key比价雷达",
                category="game_giftcard",
                price=pv,
                price_max=pm,
                price_text=pt or f"{cur} {pv:g}",
                currency=cur or "EUR",
                in_stock=True,
                delivery_mode="manual",
                url=urljoin(base_url, href),
                cover=cover,
            )
        )
        if len(offers) >= 80:
            break
    return offers


class CheapSharkAdapter(BaseSourceAdapter):
    """CheapShark（cheapshark.com）：免登公开 JSON API 聚合全网 30+ 正版游戏商店史低折扣。"""

    meta = SourceMeta(
        source_id="cheapshark",
        display_name="CheapShark (cheapshark.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://www.cheapshark.com/browse",
        monetization_mode="radar_reference",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="免鉴权 /api/1.0/deals 实时聚合 Steam/GOG/GMG/Humble/Fanatical 等 30+ 商店游戏 Key 史低折扣。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        store_map: dict[str, str] = {}
        st_resp = client.get("https://www.cheapshark.com/api/1.0/stores", use_proxy=True, timeout=15.0)
        if st_resp.ok:
            try:
                for st in json.loads(st_resp.text):
                    if isinstance(st, dict) and st.get("storeID"):
                        store_map[str(st["storeID"])] = clean_text(st.get("storeName") or "")
            except Exception:
                pass

        resp = client.get(
            "https://www.cheapshark.com/api/1.0/deals",
            params={"pageSize": 60, "onSale": 1, "sortBy": "Deal Rating"},
            use_proxy=True,
            timeout=15.0,
        )
        if not resp.ok:
            return self.result_from_http_failure(resp, method="json_api")
        try:
            deals = json.loads(resp.text)
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"CheapShark /api/1.0/deals 解析失败: {exc}",
            )

        offers: list[SupplyOffer] = []
        seen: set[str] = set()
        for d in deals if isinstance(deals, list) else []:
            if not isinstance(d, dict):
                continue
            did = str(d.get("dealID") or "").strip()
            title = clean_text(d.get("title") or "")
            if not did or not title or did in seen:
                continue
            try:
                sale_p = float(d.get("salePrice") or 0)
            except (TypeError, ValueError):
                sale_p = 0.0
            if sale_p <= 0:
                continue
            try:
                norm_p = float(d.get("normalPrice") or 0)
            except (TypeError, ValueError):
                norm_p = 0.0
            seen.add(did)
            store_name = store_map.get(str(d.get("storeID") or ""), "")
            sav = round(float(d.get("savings") or 0))
            offers.append(
                self.make_offer(
                    external_id=did,
                    title=title,
                    fetched_at=now,
                    summary=f"{store_name or '正版商店'} 现价 ${sale_p:g}" + (f" (省 {sav}%)" if sav else ""),
                    raw_category="正版游戏折扣聚合",
                    category="game_giftcard",
                    price=sale_p,
                    price_text=f"${sale_p:g}",
                    currency="USD",
                    original_price=norm_p if norm_p > sale_p else None,
                    in_stock=True,
                    delivery_mode="cps_redirect",
                    url=f"https://www.cheapshark.com/redirect?dealID={did}",
                    cover=str(d.get("thumb") or ""),
                    shop_name=store_name,
                    tags=["cheapshark", f"-{sav}%" if sav else "deal"],
                )
            )
        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=False,
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"通过 CheapShark /api/1.0/deals 拉取 {len(offers)} 款全网正版折扣游戏 Key",
            fetched_at=now,
        )


class GogCatalogAdapter(BaseSourceAdapter):
    """GOG.com：免登公开 `/v1/catalog` JSON API 直采 DRM-Free 正版 PC 游戏与折扣。"""

    meta = SourceMeta(
        source_id="gog",
        display_name="GOG.com (gog.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://www.gog.com/en/games",
        monetization_mode="cps_affiliate",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="CD Projekt 旗下 DRM-Free 正版 PC 游戏官方商城，catalog.gog.com/v1/catalog 免登返回美元报价。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get(
            "https://catalog.gog.com/v1/catalog",
            params={"limit": 48, "order": "desc:trending"},
            use_proxy=True,
            timeout=15.0,
        )
        if not resp.ok:
            return self.result_from_http_failure(resp, method="json_api")
        try:
            products = json.loads(resp.text).get("products") or []
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"GOG /v1/catalog 解析失败: {exc}",
            )

        offers: list[SupplyOffer] = []
        seen: set[str] = set()
        for p in products:
            if not isinstance(p, dict) or not p.get("id"):
                continue
            eid = str(p["id"]).strip()
            title = clean_text(p.get("title") or "")
            if not eid or not title or eid in seen:
                continue
            pr = p.get("price") if isinstance(p.get("price"), dict) else {}
            fm = pr.get("finalMoney") if isinstance(pr.get("finalMoney"), dict) else {}
            bm = pr.get("baseMoney") if isinstance(pr.get("baseMoney"), dict) else {}
            try:
                pv = float(fm.get("amount") or 0)
            except (TypeError, ValueError):
                pv = 0.0
            if pv <= 0:
                continue
            try:
                orig_p = float(bm.get("amount") or 0)
            except (TypeError, ValueError):
                orig_p = 0.0
            cur = str(fm.get("currency") or "USD").upper()
            seen.add(eid)
            offers.append(
                self.make_offer(
                    external_id=eid,
                    title=title,
                    fetched_at=now,
                    summary=f"GOG DRM-Free | {pr.get('final') or pv} {pr.get('discount') or ''}".strip(),
                    raw_category="DRM-Free正版游戏",
                    category="game_giftcard",
                    price=pv,
                    price_text=str(pr.get("final") or f"{cur} {pv:g}"),
                    currency=cur,
                    original_price=orig_p if orig_p > pv else None,
                    in_stock=True,
                    delivery_mode="cps_redirect",
                    url=str(p.get("storeLink") or f"https://www.gog.com/en/game/{p.get('slug') or eid}"),
                    cover=str(p.get("coverHorizontal") or ""),
                    tags=["gog", "drm-free"],
                )
            )
        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=False,
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"通过 GOG /v1/catalog 拉取 {len(offers)} 款热门正版游戏报价",
            fetched_at=now,
        )


class SteamSpecialsAdapter(BaseSourceAdapter):
    """Steam Store：通过官方 `/api/featuredcategories` 直采美区特惠与热销基准价格（单位美分/100）。"""

    meta = SourceMeta(
        source_id="steam_specials",
        display_name="Steam 官方特惠基准 (store.steampowered.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://store.steampowered.com/specials/",
        monetization_mode="radar_reference",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="Steam 官方 /api/featuredcategories 美区美元价格基准（final_price 原生单位为美分，需 /100 折算）。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get(
            "https://store.steampowered.com/api/featuredcategories/",
            params={"cc": "us", "l": "en"},
            use_proxy=True,
            timeout=15.0,
        )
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
                blocker_detail=f"Steam featuredcategories 解析失败: {exc}",
            )

        offers: list[SupplyOffer] = []
        seen: set[str] = set()
        for bucket in ("specials", "top_sellers"):
            items = (payload.get(bucket) or {}).get("items") or []
            if not isinstance(items, list):
                continue
            for it in items:
                if not isinstance(it, dict) or not it.get("id"):
                    continue
                eid = str(it["id"]).strip()
                title = clean_text(it.get("name") or "")
                if not eid or not title or eid in seen:
                    continue
                try:
                    final_cents = float(it.get("final_price") or 0)
                except (TypeError, ValueError):
                    final_cents = 0.0
                if final_cents <= 0:
                    continue
                pv = round(final_cents / 100.0, 2)
                try:
                    orig_cents = float(it.get("original_price") or 0)
                except (TypeError, ValueError):
                    orig_cents = 0.0
                orig_p = round(orig_cents / 100.0, 2) if orig_cents > final_cents else None
                cur = str(it.get("currency") or "USD").upper()
                disc = int(it.get("discount_percent") or 0)
                seen.add(eid)
                offers.append(
                    self.make_offer(
                        external_id=eid,
                        title=title,
                        fetched_at=now,
                        summary=f"Steam 美区基准 ${pv:g}" + (f" (-{disc}%)" if disc else ""),
                        raw_category="Steam官方特惠基准",
                        category="game_giftcard",
                        price=pv,
                        price_text=f"${pv:g}",
                        currency=cur,
                        original_price=orig_p,
                        in_stock=True,
                        delivery_mode="manual",
                        url=f"https://store.steampowered.com/app/{eid}/",
                        cover=str(it.get("large_capsule_image") or it.get("small_capsule_image") or ""),
                        tags=["steam", bucket],
                    )
                )
        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=False,
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"通过 Steam 官方 featuredcategories 拉取 {len(offers)} 款美区特惠/热销价格基准",
            fetched_at=now,
        )


def register_section7(registry: AdapterRegistry) -> None:
    """注册分区 7 全部适配器（25 个来源）。"""
    registry.register(BitrefillAdapter())
    registry.register(PlatiMarketAdapter())
    registry.register(DriffleAdapter())
    registry.register(EldoradoAdapter())

    # Z2U：抓取海外 10 大主流 AI 账号品类列表页
    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="z2u",
                display_name="Z2U AI账号集市 (z2u.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://www.z2u.com",
                monetization_mode="resale_manual",
                compliance_zone="isolated_grey",
                requires_proxy=True,
                notes="海外大型 C2C AI 账号与数字商品集市（原生支持支付宝结算），覆盖 ChatGPT/Gemini/Claude/Cursor/Perplexity/Grok/Midjourney/Copilot 等 10 大 AI 账号品类。",
            ),
            target_urls=[
                "https://www.z2u.com/chatgpt/accounts-5-20670",
                "https://www.z2u.com/gemini/accounts-5-28045",
                "https://www.z2u.com/claude-ai/accounts-5-25307",
                "https://www.z2u.com/cursor/accounts-5-27811",
                "https://www.z2u.com/perplexity-ai/accounts-5-25393",
                "https://www.z2u.com/grok/accounts-5-32367",
                "https://www.z2u.com/midjourney/accounts-5-21358",
                "https://www.z2u.com/openai/accounts-5-20718",
                "https://www.z2u.com/github-copilot/accounts-5-21508",
                "https://www.z2u.com/microsoft-copilot/accounts-5-27064",
            ],
            category="ai_subscription",
            default_currency="USD",
            custom_parser=_parse_z2u_offers,
        )
    )

    # 常规工具 API 市集（按高竞争力选品规则默认剔除）
    for sid, name, url, px, cur in [
        ("juhe", "聚合数据 (juhe.cn)", "https://www.juhe.cn/docs", False, "CNY"),
        ("jisuapi", "极速数据 (jisuapi.com)", "https://www.jisuapi.com/api/", False, "CNY"),
        ("tianapi", "天聚数行 TianAPI (tianapi.com)", "https://www.tianapi.com", False, "CNY"),
        ("rapidapi", "RapidAPI Hub (rapidapi.com)", "https://rapidapi.com/hub", True, "USD"),
        ("aliyun_market", "阿里云云市场 (market.aliyun.com)", "https://market.aliyun.com", False, "CNY"),
    ]:
        registry.register(
            PricingPageAdapter(
                SourceMeta(
                    source_id=sid,
                    display_name=name,
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=url,
                    monetization_mode="tool_backend",
                    compliance_zone="compliant",
                    default_enabled=False,
                    value_tier="commodity_excluded",
                    exclusion_reason="零碎常规数据查询接口（星座/天气/快递查询等无价差稀缺性）",
                    requires_proxy=px,
                    notes="仅当需要为工具站采购底层接口时手动启用。",
                ),
                target_urls=[url],
                category="api_tool",
                default_currency=cur,
                custom_parser=_parse_cn_api_market if not px else None,
            )
        )

    from supply.adapters.recovered_sources import (
        EnebaAdapter,
        FunPayAdapter,
        G2GAdapter,
        SeagmAdapter,
        TurgameAdapter,
    )

    registry.register(SeagmAdapter())
    registry.register(TurgameAdapter())
    registry.register(EnebaAdapter())
    registry.register(FunPayAdapter())
    registry.register(G2GAdapter())

    other_pricing = [
        ("codashop", "Codashop (codashop.com)", "https://www.codashop.com", True, "USD", "game_giftcard", "cps_affiliate", True, "官方直充渠道。"),
        ("gmg", "Green Man Gaming (greenmangaming.com)", "https://www.greenmangaming.com", True, "USD", "game_giftcard", "cps_affiliate", True, "正版 PC 游戏 Key，商业联盟提供 Catalog API。"),
        ("g2a", "G2A (g2a.com)", "https://www.g2a.com", True, "EUR", "game_giftcard", "cps_affiliate", False, "个人可做 Affiliate 或手动下单，API 采购需企业 KYB/AML。"),
        ("kinguin", "Kinguin (kinguin.net)", "https://www.kinguin.net", True, "EUR", "game_giftcard", "cps_affiliate", False, "个人可做 Affiliate，API 采购需企业 KYB/AML。"),
        ("offgamers", "OffGamers (offgamers.com)", "https://www.offgamers.com", True, "USD", "game_giftcard", "cps_affiliate", True, "API 采购需企业 KYB/AML。"),
        ("gamivo", "Gamivo (gamivo.com)", "https://www.gamivo.com", True, "EUR", "game_giftcard", "cps_affiliate", False, "实测受 Cloudflare 拦截。"),
        ("fanatical", "Fanatical (fanatical.com)", "https://www.fanatical.com/api/algolia/trending", True, "USD", "game_giftcard", "cps_affiliate", False, "实测受 Cloudflare 403 拦截。"),
        ("humble", "Humble Bundle (humblebundle.com)", "https://www.humblebundle.com/store", True, "USD", "game_giftcard", "cps_affiliate", True, "正版游戏特惠商城，启用良性 SPA 渲染尝试抽取。"),
    ]
    for sid, name, url, px, cur, cat, mode, spa, notes in other_pricing:
        registry.register(
            PricingPageAdapter(
                SourceMeta(
                    source_id=sid,
                    display_name=name,
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=url,
                    monetization_mode=mode,
                    compliance_zone="compliant",
                    requires_proxy=px,
                    notes=notes,
                ),
                target_urls=[url],
                category=cat,
                default_currency=cur,
                allow_spa_render=spa,
            )
        )

    for sid, name, url, af, req, zone in [
        ("qiyou_dms", "奇游 DMS 加速器 (dms.qiyou.cn)", "https://dms.qiyou.cn", ["cookie"],
         "个人手机号注册登录 https://dms.qiyou.cn 即可查看可用套餐、返佣比例（月卡约35%/季20%/年6%）并领取推广口令。", "compliant"),
        ("codeswholesale", "CodesWholesale (codeswholesale.com)", "https://codeswholesale.com", ["client_id", "client_secret"],
         "CWS REST API 强制要求海外/欧盟企业营业执照与税号（VAT），纯个人无法通过审核。", "compliant"),
        ("reloadly", "Reloadly (reloadly.com)", "https://www.reloadly.com", ["client_id", "client_secret"],
         "纯 B2B 平台，明确拒绝个人及 Gmail/Outlook 等免费邮箱，必须企业域名邮箱 + KYB 企业资质审核方可获得生产 API Key。", "compliant"),
        ("ezpin", "EZPin (ezpin.com)", "https://ezpin.com", ["client_id", "secret_key"],
         "强制要求企业商业执照 + 首次预存充值 $100+ 方可开通礼品卡 API。", "compliant"),
    ]:
        registry.register(
            CredentialOrProbeAdapter(
                SourceMeta(
                    source_id=sid,
                    display_name=name,
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=url,
                    monetization_mode="cps_affiliate" if sid == "qiyou_dms" else "resale_api",
                    compliance_zone=zone,
                    default_enabled=False,
                    requires_proxy=(sid != "qiyou_dms"),
                    requires_auth=True,
                    auth_fields=af,
                    notes=req,
                ),
                requirements_to_unblock=req,
            )
        )

    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="ggsel",
                display_name="GGsel (ggsel.net)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://ggsel.net/en/",
                monetization_mode="resale_manual",
                compliance_zone="isolated_grey",
                requires_proxy=True,
                notes="俄区/东欧大型数字商品与 AI 会员自动发卡集市（英文入口 /en/ 可正常返回 200 目录，避开根域 401）。",
            ),
            target_urls=[
                "https://ggsel.net/en/",
                "https://ggsel.net/en/catalog/chatgpt",
                "https://ggsel.net/en/catalog/cursor",
                "https://ggsel.net/en/search/claude",
                "https://ggsel.net/en/search/grok",
                "https://ggsel.net/en/search/perplexity",
                "https://ggsel.net/en/search/midjourney",
                "https://ggsel.net/en/search/youtube",
                "https://ggsel.net/en/search/adobe",
                "https://ggsel.net/en/search/canva",
                "https://ggsel.net/en/search/copilot",
            ],
            category="game_giftcard",
            default_currency="USD",
            custom_parser=_parse_ggsel,
        )
    )

    registry.register(
        ShopifyProductsAdapter(
            SourceMeta(
                source_id="royalcdkeys",
                display_name="RoyalCDKeys (royalcdkeys.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://royalcdkeys.com",
                monetization_mode="resale_manual",
                compliance_zone="compliant",
                requires_proxy=True,
                notes="全球超低价 Windows/Office/软件 Key 源，原生支持 Shopify /products.json 全量拉取。",
            ),
            base_url="https://royalcdkeys.com",
            default_currency="USD",
            default_category="game_giftcard",
        )
    )

    # 全球低价数字大市与 Key 比价雷达（已逐一接入 HTML/__NEXT_DATA__/良性 SPA 解析）
    adapted_s7 = [
        ("k4g", "K4G (k4g.com)", ["https://k4g.com"], "resale_manual", "compliant", "USD", False, _parse_k4g_next_data,
         "全球低价软件 Key、订阅码与游戏激活码集市，从 __NEXT_DATA__ 解析美元/欧元折后价。"),
        ("instant_gaming", "Instant Gaming (instant-gaming.com)", ["https://www.instant-gaming.com"], "cps_affiliate", "compliant", "EUR", False, _parse_instant_gaming,
         "全球高折扣正版游戏与充值卡平台，直采 article.item 欧元折扣价。"),
        ("eshop_prices", "eShop-Prices (eshop-prices.com)", ["https://eshop-prices.com"], "radar_reference", "compliant", "USD", False, _parse_eshop_prices,
         "全球 50+ 国家 Nintendo Switch eShop 跨区低价套利雷达。"),
        ("wmcentre", "WMCentre (wmcentre.net)", [
            "https://wmcentre.net/en/",
            "https://wmcentre.net/en/catalog/access-to-resources/chattpg-86960",
            "https://wmcentre.net/en/catalog/access-to-resources/claude-107596",
            "https://wmcentre.net/en/catalog/access-to-resources/netflix-20207",
            "https://wmcentre.net/en/catalog/office-software-4124",
        ], "resale_manual", "isolated_grey", "USD", False, _parse_wmcentre,
         "东欧 Digiseller 生态老牌数字商品与 AI/流媒体自动发卡集市。"),
        ("allkeyshop", "AllKeyShop (allkeyshop.com)", ["https://www.allkeyshop.com/blog/"], "radar_reference", "compliant", "EUR", False, _parse_allkeyshop,
         "全球数字 Key 全网比价聚合雷达。"),
        ("mtcgame", "MTCGame (mtcgame.com)", ["https://www.mtcgame.com/itunes-gift-cards", "https://www.mtcgame.com/league-of-legends-rp-gift-cards", "https://www.mtcgame.com"], "resale_manual", "compliant", "USD", True, None,
         "土耳其/中东及全球折扣礼品卡直采源，抓热门礼品卡二级定价页并保留良性 SPA 回退。"),
        ("coinsbee", "Coinsbee (coinsbee.com)", ["https://www.coinsbee.com/en/shop", "https://www.coinsbee.com/en/"], "resale_manual", "compliant", "EUR", True, None,
         "全球加密货币直购各国 Apple/Google/流媒体礼品卡平台（良性 SPA 提取）。"),
        ("isthereanydeal", "IsThereAnyDeal (isthereanydeal.com)", ["https://isthereanydeal.com/deals/", "https://isthereanydeal.com"], "radar_reference", "compliant", "USD", True, None,
         "全球正版数字商店历史最低价与全网打折雷达（良性 SPA 提取）。"),
    ]
    for sid, name, urls, mode, zone, cur, spa, parser, notes in adapted_s7:
        registry.register(
            PricingPageAdapter(
                SourceMeta(
                    source_id=sid,
                    display_name=name,
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=urls[0],
                    monetization_mode=mode,
                    compliance_zone=zone,
                    requires_proxy=True,
                    notes=notes,
                ),
                target_urls=urls,
                category="game_giftcard",
                default_currency=cur,
                allow_spa_render=spa,
                custom_parser=parser,
            )
        )

    registry.register(CheapSharkAdapter())
    registry.register(GogCatalogAdapter())
    registry.register(SteamSpecialsAdapter())
