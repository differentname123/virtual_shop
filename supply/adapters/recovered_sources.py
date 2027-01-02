# -*- coding: utf-8 -*-
"""高价值免盾零出数数据源专用恢复适配器（严格只采 HTTP 200 公开页与免密公开 JSON，严禁任何破盾行为）。"""
from __future__ import annotations

import html as html_lib
import json
import re
import time
from typing import Any
from urllib.parse import urljoin

from supply.base import (
    BaseSourceAdapter,
    clean_text,
    infer_digital_category,
    parse_html_soup,
    parse_price_and_currency,
    stable_id,
    utc_now_iso,
)
from supply.http_client import HttpResponse, SupplyHttpClient
from supply.protocols.html_catalog import extract_next_rsc_payloads
from supply.schema import FetchStatus, SourceFetchResult, SourceMeta, SupplyOffer

# ---------------------------------------------------------------------------
# 1. GeoPriced (sec1): /cheapest/<slug> Next.js RSC 全球跨区最低价对照
# ---------------------------------------------------------------------------
_GEOPRICED_DEFAULT_SLUGS: tuple[str, ...] = (
    "chatgpt-plus", "claude-pro", "gemini-advanced", "perplexity-pro",
    "adobe-cc", "canva-pro", "netflix", "spotify", "youtube-premium",
    "disney-plus", "apple-music", "duolingo-super", "google-one",
    "icloud-plus", "microsoft-365", "1password", "nordvpn", "notion",
    "ps-plus", "xbox-game-pass", "nintendo-switch-online", "grammarly",
    "hulu", "max", "evernote", "todoist-pro",
)


class GeoPricedAdapter(BaseSourceAdapter):
    """GeoPriced（geopriced.com）：抓取全部 /cheapest/<slug> 跨国订阅低价区对比样本。"""

    meta = SourceMeta(
        source_id="geopriced",
        display_name="GeoPriced (geopriced.com)",
        section=1,
        section_name="AI 比价雷达、一手卡网与批号",
        homepage="https://geopriced.com",
        monetization_mode="radar_reference",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="全球订阅制服务（AI/流媒体/SaaS）跨国定价套利对比雷达（抓 /cheapest/<slug>）。",
    )

    @staticmethod
    def parse_service_page(
        html_text: str,
        slug: str,
        adapter: BaseSourceAdapter,
        now: str,
        *,
        max_countries_per_service: int = 8,
    ) -> list[SupplyOffer]:
        """解析单个 /cheapest/<slug> 页面内的国家低价对比记录。"""
        # 对转义 JSON 做统一反转义匹配，避免因 RSC 树层级深浅变动导致漏抓
        unescaped = (html_text or "").replace('\\"', '"')
        title_m = re.search(r"<title[^>]*>(.*?)</title>", html_text or "", re.I | re.S)
        raw_title = clean_text(title_m.group(1)) if title_m else slug
        service_name = re.split(r"\s*[—–|-]\s*Cheapest|\s*[—–|-]\s*geopriced", raw_title, maxsplit=1, flags=re.I)[0]
        service_name = re.sub(r"^(?:Cheapest\s+)?(?:Countries\s+for\s+)?", "", service_name, flags=re.I)
        service_name = re.sub(r"\s+in\s+20\d{2}$", "", service_name, flags=re.I).strip() or slug.replace("-", " ").title()

        rows: list[dict[str, Any]] = []
        seen_cc: set[str] = set()
        pat = re.compile(
            r'"countryCode"\s*:\s*"([A-Z]{2})"\s*,\s*"countryName"\s*:\s*"([^"]+)"'
            r'.{0,220}?"localPrice"\s*:\s*([0-9.]+)\s*,\s*"localCurrency"\s*:\s*"([A-Z]{3})"'
            r'.{0,120}?"priceUsd"\s*:\s*([0-9.]+)',
            re.S,
        )
        for m in pat.finditer(unescaped):
            cc, cname, local_p, local_cur, usd_p = m.groups()
            if cc in seen_cc:
                continue
            try:
                usd_val = float(usd_p)
                local_val = float(local_p)
            except ValueError:
                continue
            if usd_val <= 0:
                continue
            seen_cc.add(cc)
            sav_m = re.search(r'"savingsPercentVsUs"\s*:\s*(-?\d+(?:\.\d+)?)', unescaped[m.end() : m.end() + 140])
            sav_pct = float(sav_m.group(1)) if sav_m else None
            rows.append({
                "cc": cc,
                "cname": clean_text(cname),
                "local_val": local_val,
                "local_cur": local_cur,
                "usd_val": usd_val,
                "sav_pct": sav_pct,
            })

        # 备选：从官方 RSC 对象提取（兼容无 countryCode 仅含 cheapestPriceUsd 的页面）
        if not rows:
            for root in extract_next_rsc_payloads(html_text or ""):
                if isinstance(root, dict) and root.get("cheapestPriceUsd"):
                    try:
                        pv = float(root["cheapestPriceUsd"])
                    except (TypeError, ValueError):
                        pv = 0.0
                    if pv > 0:
                        rows.append({
                            "cc": str(root.get("cheapestCountryCode") or "LOW"),
                            "cname": clean_text(root.get("cheapestCountry") or "Lowest"),
                            "local_val": pv,
                            "local_cur": "USD",
                            "usd_val": pv,
                            "sav_pct": None,
                        })

        rows.sort(key=lambda x: x["usd_val"])
        # 每个订阅仅保留前 8 个最低价区对照（防止单站点 100 国全量刷屏稀释比价视图）
        rows = rows[:max_countries_per_service]
        offers: list[SupplyOffer] = []
        cat = infer_digital_category(service_name, default="ai_subscription")
        page_url = f"https://geopriced.com/cheapest/{slug}"
        for r in rows:
            sav_txt = f" | 比美区省 {r['sav_pct']:g}%" if r["sav_pct"] is not None else ""
            offers.append(
                adapter.make_offer(
                    external_id=f"{slug}:{r['cc']}",
                    title=f"{service_name} ({r['cname']} {r['cc']} 低价区)",
                    fetched_at=now,
                    summary=f"约 ${r['usd_val']:.2f} USD（原币 {r['local_val']:g} {r['local_cur']}）{sav_txt}",
                    raw_category="全球跨区订阅底价",
                    category=cat,
                    price=round(r["usd_val"], 2),
                    price_text=f"${r['usd_val']:.2f}",
                    currency="USD",
                    in_stock=True,
                    delivery_mode="manual",
                    url=page_url,
                    specs={
                        "service_slug": slug,
                        "country_code": r["cc"],
                        "country_name": r["cname"],
                        "local_price": r["local_val"],
                        "local_currency": r["local_cur"],
                        "savings_pct_vs_us": r["sav_pct"],
                    },
                )
            )
        return offers

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        home = client.get("https://geopriced.com", use_proxy=True)
        if not home.ok:
            return self.result_from_http_failure(home, method="html_parse")

        discovered = sorted(set(re.findall(r"/cheapest/([a-z0-9-]+)", home.text or "")))
        slugs = discovered or list(_GEOPRICED_DEFAULT_SLUGS)
        # 单轮最多抓取 30 个订阅页，防止页面膨胀导致抓取超时
        slugs = slugs[:30]

        offers: list[SupplyOffer] = []
        failed = 0
        for slug in slugs:
            resp = client.get(f"https://geopriced.com/cheapest/{slug}", use_proxy=True)
            if not resp.ok:
                failed += 1
                continue
            offers.extend(self.parse_service_page(resp.text or "", slug, self, now))

        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="html_parse",
                used_proxy=True,
                http_status=home.status_code,
                blocker_type="selector_miss",
                blocker_detail="未从 /cheapest/<slug> 提取到跨区订阅报价",
            )
        return self.make_result(
            status=FetchStatus.PARTIAL if failed >= max(3, len(slugs) // 2) else FetchStatus.OK,
            method="html_parse",
            offers=offers,
            used_proxy=True,
            http_status=200,
        )


# ---------------------------------------------------------------------------
# 2. eSIMDB (sec6): Nuxt 3 __NUXT_DATA__ 全球 eSIM 比价雷达（单层安全解引用）
# ---------------------------------------------------------------------------
_ESIMDB_DESTINATIONS: tuple[str, ...] = (
    "japan", "south-korea", "united-states", "united-kingdom", "thailand",
    "singapore", "taiwan", "hong-kong", "vietnam", "malaysia",
    "indonesia", "australia", "canada", "france", "germany",
    "italy", "spain", "turkey", "china", "europe", "asia", "global",
)


class EsimDbAdapter(BaseSourceAdapter):
    """eSIMDB（esimdb.com）：解析 22 个热门国家/地区 __NUXT_DATA__ 310+ 供应商实时低价套餐。"""

    meta = SourceMeta(
        source_id="esimdb",
        display_name="eSIMDB (esimdb.com)",
        section=6,
        section_name="云主机、域名/SSL、代理 IP 与接码平台",
        homepage="https://esimdb.com",
        monetization_mode="radar_reference",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="全球 310+ 家 eSIM 供应商实时比价聚合雷达（解析 __NUXT_DATA__）。",
    )

    @staticmethod
    def parse_nuxt_plans(
        html_text: str,
        dest: str,
        adapter: BaseSourceAdapter,
        now: str,
        *,
        max_per_dest: int = 25,
    ) -> list[SupplyOffer]:
        """从 eSIMDB 目的地页面解析套餐与供应商映射（严禁对原始数值做二次索引）。"""
        m = re.search(r'<script[^>]+id="__NUXT_DATA__"[^>]*>(.*?)</script>', html_text or "", re.S)
        if not m:
            return []
        try:
            nx = json.loads(m.group(1))
        except Exception:
            return []
        if not isinstance(nx, list) or not nx:
            return []

        def hop1(val: Any) -> Any:
            if isinstance(val, int) and not isinstance(val, bool) and 0 <= val < len(nx):
                return nx[val]
            return val

        # 1. 构建 24 位 provider ObjectId -> (name, slug)
        prov_map: dict[str, tuple[str, str]] = {}
        for node in nx:
            if isinstance(node, dict) and "_id" in node and "name" in node and "slug" in node:
                pid = hop1(node.get("_id"))
                if isinstance(pid, str) and len(pid) == 24:
                    pname = clean_text(hop1(node.get("name")))
                    pslug = str(hop1(node.get("slug")) or "")
                    if pname:
                        prov_map[pid] = (pname, pslug)

        # 2. 提取套餐节点（capacity + period + prices + _id）
        parsed: list[dict[str, Any]] = []
        seen_id: set[str] = set()
        for node in nx:
            if not (isinstance(node, dict) and "capacity" in node and "period" in node and "prices" in node and "_id" in node):
                continue
            eid = str(hop1(node.get("_id")) or "")
            if not eid or eid in seen_id:
                continue
            raw_prices = hop1(node.get("prices"))
            if not isinstance(raw_prices, dict):
                continue
            usd_val = hop1(raw_prices.get("USD"))
            cur = "USD"
            if usd_val is None and raw_prices.get("EUR") is not None:
                usd_val = hop1(raw_prices.get("EUR"))
                cur = "EUR"
            try:
                price_f = float(usd_val)
            except (TypeError, ValueError):
                continue
            if price_f <= 0 or price_f > 2000:
                continue

            cap_mb_raw = hop1(node.get("capacity"))
            period_raw = hop1(node.get("period"))
            try:
                cap_mb = int(cap_mb_raw) if cap_mb_raw is not None else 0
            except (TypeError, ValueError):
                cap_mb = 0
            try:
                days = int(period_raw) if period_raw is not None else 0
            except (TypeError, ValueError):
                days = 0

            pname_raw = clean_text(hop1(node.get("name")))
            prov_id = str(hop1(node.get("provider")) or "")
            prov_name, prov_slug = prov_map.get(prov_id, ("", ""))

            seen_id.add(eid)
            parsed.append({
                "eid": eid,
                "name": pname_raw,
                "cap_mb": cap_mb,
                "days": days,
                "price": price_f,
                "currency": cur,
                "prov_name": prov_name,
                "prov_slug": prov_slug,
            })

        # 按价格升序每目的地保留前 25 条最低价套餐（防止 22 个目的地 * 数百套餐把库撑爆）
        parsed.sort(key=lambda x: x["price"])
        offers: list[SupplyOffer] = []
        dest_label = dest.replace("-", " ").title()
        url = f"https://esimdb.com/{dest}"
        for p in parsed[:max_per_dest]:
            cap_str = "Unlimited" if p["cap_mb"] <= 0 else (
                f"{p['cap_mb'] / 1024:.0f}GB" if p["cap_mb"] >= 1024 and p["cap_mb"] % 1024 == 0
                else (f"{p['cap_mb'] / 1024:.1f}GB" if p["cap_mb"] >= 1024 else f"{p['cap_mb']}MB")
            )
            days_str = f"{p['days']}Days" if p["days"] > 0 else ""
            core_name = p["name"] or f"{dest_label} {cap_str} {days_str}".strip()
            shop = p["prov_name"] or p["prov_slug"] or "eSIM Provider"
            offers.append(
                adapter.make_offer(
                    external_id=f"{dest}:{p['eid']}",
                    title=f"[{dest}] {shop} - {core_name}",
                    fetched_at=now,
                    summary=f"{dest_label} | {cap_str} / {days_str or '灵活'} | {shop}",
                    raw_category="全球 eSIM 比价",
                    category="esim_travel",
                    price=round(p["price"], 2),
                    price_text=f"${p['price']:g}" if p["currency"] == "USD" else f"{p['price']:g} {p['currency']}",
                    currency=p["currency"],
                    shop_name=shop,
                    in_stock=True,
                    delivery_mode="auto_api",
                    url=url,
                    specs={
                        "destination": dest,
                        "capacity_mb": -1 if p["cap_mb"] <= 0 else p["cap_mb"],
                        "duration_days": p["days"] or None,
                        "provider_slug": p["prov_slug"],
                    },
                )
            )
        return offers

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        offers: list[SupplyOffer] = []
        failed = 0
        for dest in _ESIMDB_DESTINATIONS:
            resp = client.get(f"https://esimdb.com/{dest}", use_proxy=True)
            if not resp.ok:
                failed += 1
                continue
            offers.extend(self.parse_nuxt_plans(resp.text or "", dest, self, now))

        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="html_parse",
                used_proxy=True,
                blocker_type="selector_miss",
                blocker_detail="未从 eSIMDB __NUXT_DATA__ 提取到有效套餐",
            )
        return self.make_result(
            status=FetchStatus.PARTIAL if failed > 0 else FetchStatus.OK,
            method="html_parse",
            offers=offers,
            used_proxy=True,
            http_status=200,
        )


# ---------------------------------------------------------------------------
# 3. MobiMatter (sec6): 热门国家/地区 SSR 旅游 eSIM 套餐
# ---------------------------------------------------------------------------
_MOBIMATTER_PATHS: tuple[tuple[str, str], ...] = (
    ("japan", "/esim-japan"),
    ("united-states", "/esim-united-states"),
    ("south-korea", "/esim-south-korea"),
    ("thailand", "/esim-thailand"),
    ("singapore", "/esim-singapore"),
    ("hong-kong", "/esim-hong-kong"),
    ("taiwan", "/esim-taiwan"),
    ("united-kingdom", "/esim-united-kingdom"),
    ("europe", "/esim-europe"),
    ("china", "/esim-china"),
    ("united-arab-emirates", "/esim-united-arab-emirates"),
    ("global", "/"),
)


class MobiMatterAdapter(BaseSourceAdapter):
    """MobiMatter（mobimatter.com）：抓 12 个热门国家/大洲 SSR eSIM 套餐卡片。"""

    meta = SourceMeta(
        source_id="mobimatter",
        display_name="MobiMatter eSIM (mobimatter.com)",
        section=6,
        section_name="云主机、域名/SSL、代理 IP 与接码平台",
        homepage="https://mobimatter.com",
        monetization_mode="resale_manual",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="全球超低价 eSIM 卡聚合成交市场（从各地 SSR 套餐页直接解析真实价格与流量天数）。",
    )

    @staticmethod
    def parse_ssr_cards(
        html_text: str,
        dest: str,
        adapter: BaseSourceAdapter,
        now: str,
        *,
        max_per_dest: int = 20,
    ) -> list[SupplyOffer]:
        """按链接切块解析 MobiMatter SSR 卡片（避免整页 html.parser 截断）。"""
        offers: list[SupplyOffer] = []
        seen: set[str] = set()
        # 先定位每个套餐标题链接，跳过 CTA 锚点后仅在其后 1400 字符窗口内找价格（避免吞掉下一个卡片的链接）
        anchor_pat = re.compile(
            r'<a[^>]+href="(/(?:zh/|en/)?travel-esim/([^"?#]+))[^"]*"[^>]*>([^<]{4,100})</a>',
            re.S | re.I,
        )
        price_pat = re.compile(r"(\$|€)\s*(\d+(?:\.\d{1,2})?)")
        text = html_text or ""
        for m in anchor_pat.finditer(text):
            rel_url, slug, raw_title = m.groups()
            title = clean_text(html_lib.unescape(raw_title))
            if not title or "查看套餐" in title or slug in seen:
                continue
            pm = price_pat.search(text, m.end(), min(len(text), m.end() + 1400))
            if not pm:
                continue
            sym, p_str = pm.groups()
            try:
                price_f = float(p_str)
            except ValueError:
                continue
            if price_f <= 0:
                continue
            seen.add(slug)
            cur = "EUR" if sym == "€" else "USD"
            offers.append(
                adapter.make_offer(
                    external_id=slug,
                    title=f"MobiMatter [{dest}] {title}",
                    fetched_at=now,
                    summary=f"{dest} | ${price_f:g} {cur}",
                    raw_category="全球 eSIM 套餐",
                    category="esim_travel",
                    price=price_f,
                    price_text=f"${price_f:g}" if cur == "USD" else f"€{price_f:g}",
                    currency=cur,
                    in_stock=True,
                    delivery_mode="manual",
                    url=urljoin("https://mobimatter.com", rel_url),
                    specs={"destination": dest},
                )
            )
            if len(offers) >= max_per_dest:
                break
        return offers

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        offers: list[SupplyOffer] = []
        seen_eids: set[str] = set()
        failed = 0
        for dest, path in _MOBIMATTER_PATHS:
            resp = client.get(urljoin("https://mobimatter.com", path), use_proxy=True)
            if not resp.ok:
                failed += 1
                continue
            for off in self.parse_ssr_cards(resp.text or "", dest, self, now):
                if off.external_id not in seen_eids:
                    seen_eids.add(off.external_id)
                    offers.append(off)
        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="html_parse",
                used_proxy=True,
                blocker_type="selector_miss",
                blocker_detail="未从 MobiMatter 页面解析到静态 eSIM 卡片",
            )
        return self.make_result(
            status=FetchStatus.PARTIAL if failed > 0 else FetchStatus.OK,
            method="html_parse",
            offers=offers,
            used_proxy=True,
            http_status=200,
        )


# ---------------------------------------------------------------------------
# 4. FunPay (sec7): 俄区最大 C2C 市场（AI/软件/流媒体/礼品卡类目二级页静态抓取）
# ---------------------------------------------------------------------------
_FUNPAY_CATEGORY_KEYWORDS = re.compile(
    r"^(?:ChatGPT|Claude|Cursor\s*AI|Gemini|Grok|Midjourney|Perplexity|GitHub\s*Copilot|"
    r"Canva|CapCut|Duolingo|Discord|Netflix|Spotify|YouTube|Google\s*Play|PlayStation|"
    r"Xbox|Apple|Telegram|Adobe|Windows|Office|Steam)$",
    re.I,
)


class FunPayAdapter(BaseSourceAdapter):
    """FunPay（funpay.com）：从 /en/ 发现高价值 AI/软件/订阅/礼品卡类目，抓取各 lot 页静态低价挂单。"""

    meta = SourceMeta(
        source_id="funpay",
        display_name="FunPay (funpay.com)",
        section=7,
        section_name="海外游戏 Key、礼品卡、跨区比价雷达与工具市场",
        homepage="https://funpay.com/en/",
        monetization_mode="resale_manual",
        compliance_zone="isolated_grey",
        requires_proxy=True,
        notes="俄罗斯最大 C2C 虚拟品集市（直连抓 AI/软件/流媒体/礼品卡类目页 tc-price 实时报价）。",
    )

    @staticmethod
    def discover_lot_urls(home_html: str, *, max_lots: int = 24) -> list[tuple[str, str]]:
        """从 FunPay 英文首页筛选高价值类目页 (category_label, lot_url)。"""
        results: list[tuple[str, str]] = []
        seen_urls: set[str] = set()
        blocks = re.findall(r'<div class="promo-game-item">.*?</div>\s*</div>', home_html or "", re.S)
        for b in blocks:
            tm = re.search(r'<div class="game-title"[^>]*>.*?<a[^>]*>([^<]+)</a>', b, re.S)
            gname = clean_text(html_lib.unescape(tm.group(1))) if tm else ""
            if not gname or not _FUNPAY_CATEGORY_KEYWORDS.match(gname):
                continue
            sub_lots = re.findall(r'href="(https://funpay\.com/en/lots/\d+/)"[^>]*>([^<]+)</a>', b)
            picked = 0
            for lot_url, sub_label in sub_lots:
                if lot_url in seen_urls:
                    continue
                if re.search(r"account|sub|nitro|key|gift|top\s*up|plus", sub_label, re.I) or picked == 0:
                    seen_urls.add(lot_url)
                    results.append((f"{gname} - {clean_text(sub_label)}", lot_url))
                    picked += 1
                    if picked >= 2:
                        break
            if len(results) >= max_lots:
                break
        return results[:max_lots]

    @staticmethod
    def parse_lot_page(
        lot_html: str,
        cat_label: str,
        adapter: BaseSourceAdapter,
        now: str,
        *,
        max_per_lot: int = 12,
    ) -> list[SupplyOffer]:
        """切块解析 FunPay /en/lots/<id>/ 页内的 <a class="tc-item"> 挂单。"""
        blocks = re.findall(r'<a[^>]*class="tc-item[^"]*"[^>]*>.*?</a>', lot_html or "", re.S)

        parsed: list[dict[str, Any]] = []
        for blk in blocks:
            href_m = re.search(r'href="(https://funpay\.com/en/lots/offer\?id=(\d+))"', blk)
            desc_m = re.search(r'<div class="tc-desc-text"[^>]*>(.*?)</div>', blk, re.S)
            price_m = re.search(r'<div class="tc-price"[^>]*data-s="([0-9.]+)"[^>]*>(.*?)</div>', blk, re.S)
            if not (href_m and desc_m and price_m):
                continue
            offer_url, oid = href_m.groups()
            desc = clean_text(html_lib.unescape(re.sub(r"<[^>]+>", " ", desc_m.group(1))))
            unit_m = re.search(r'<span class="unit">([^<]+)</span>', price_m.group(2))
            unit = clean_text(unit_m.group(1)) if unit_m else "$"
            cur = "EUR" if "€" in unit else ("RUB" if "₽" in unit else "USD")
            # 优先使用页面实际展示价格数字（data-s 为排序基准）
            vis_num_m = re.search(r"([0-9]+(?:[.,][0-9]+)?)", re.sub(r"<[^>]+>", " ", price_m.group(2)))
            try:
                pv = float((vis_num_m.group(1) if vis_num_m else price_m.group(1)).replace(",", "."))
            except ValueError:
                continue
            if not desc or pv <= 0:
                continue
            user_m = re.search(r'<div class="media-user-name"[^>]*>(.*?)</div>', blk, re.S)
            seller = clean_text(html_lib.unescape(re.sub(r"<[^>]+>", " ", user_m.group(1)))) if user_m else "FunPay Seller"
            parsed.append({
                "oid": oid,
                "url": offer_url,
                "title": desc,
                "price": pv,
                "cur": cur,
                "unit": unit,
                "seller": seller,
            })

        # 按价格升序每类目保留前 12 条最优价，避免高价置顶广告淹没真实低价
        parsed.sort(key=lambda x: x["price"])
        offers: list[SupplyOffer] = []
        for it in parsed[:max_per_lot]:
            cat = infer_digital_category(f"{cat_label} {it['title']}", default="digital_goods")
            offers.append(
                adapter.make_offer(
                    external_id=it["oid"],
                    title=f"[{cat_label.split(' - ')[0]}] {it['title']}",
                    fetched_at=now,
                    summary=f"FunPay {cat_label} | 卖家 {it['seller']}",
                    raw_category=cat_label,
                    category=cat,
                    price=it["price"],
                    price_text=f"{it['price']:g} {it['unit']}",
                    currency=it["cur"],
                    shop_name=it["seller"],
                    in_stock=True,
                    delivery_mode="manual",
                    url=it["url"],
                )
            )
        return offers

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        home = client.get("https://funpay.com/en/", use_proxy=True)
        if not home.ok:
            return self.result_from_http_failure(home, method="html_parse")

        lots = self.discover_lot_urls(home.text or "", max_lots=22)
        if not lots:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="html_parse",
                used_proxy=True,
                http_status=home.status_code,
                blocker_type="selector_miss",
                blocker_detail="未从 FunPay 首页找到匹配的高价值类目页",
            )

        offers: list[SupplyOffer] = []
        seen_oids: set[str] = set()
        failed = 0
        for idx, (label, lot_url) in enumerate(lots):
            if idx > 0:
                # 温和错峰（共享代理节点访问 FunPay >2 req/s 易触发 429，保持 ~0.8s 节奏可稳定拉全 22 个类目）
                time.sleep(0.55)
            r = client.get(lot_url, use_proxy=True)
            if not r.ok:
                failed += 1
                if r.challenge and r.challenge.blocked:
                    break
                continue
            for off in self.parse_lot_page(r.text or "", label, self, now):
                if off.external_id not in seen_oids:
                    seen_oids.add(off.external_id)
                    offers.append(off)

        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="html_parse",
                used_proxy=True,
                http_status=200,
                blocker_type="selector_miss",
                blocker_detail="FunPay 类目页未提取到 tc-item 报价",
            )
        return self.make_result(
            status=FetchStatus.PARTIAL if failed > 0 else FetchStatus.OK,
            method="html_parse",
            offers=offers,
            used_proxy=True,
            http_status=200,
        )


# ---------------------------------------------------------------------------
# 5. G2G (sec7): 公开 sls.g2g.com/offer/search 免密 JSON 接口
# ---------------------------------------------------------------------------
_G2G_SEO_TERMS: tuple[str, ...] = (
    "openai-accounts", "chatgpt-plus-account-gift-cards", "claude-accounts",
    "gemini-accounts", "cursor-ai-accounts", "grok-accounts", "perplexity-ai-accounts",
    "midjourney-accounts", "adobe-creative-cloud-accounts", "canva-accounts",
    "capcut-accounts", "duolingo-accounts", "discord-nitro-gift-cards",
    "spotify-premium-accounts", "netflix-gift-card-gift-cards",
    "microsoft-windows-11-gift-cards", "microsoft-office-professional-plus-gift-cards",
    "apple-gift-cards", "apple-itunes-gift-cards", "steam-wallet-gift-cards",
    "playstation-network-gift-cards", "xbox-gift-cards", "telegram-accounts",
    "google-accounts", "youtube-premium-accounts", "windsurf-accounts",
)


class G2GAdapter(BaseSourceAdapter):
    """G2G（g2g.com）：直连免密公开接口 sls.g2g.com/offer/search 拉取高价值 C2C 商品。"""

    meta = SourceMeta(
        source_id="g2g",
        display_name="G2G (g2g.com)",
        section=7,
        section_name="海外游戏 Key、礼品卡、跨区比价雷达与工具市场",
        homepage="https://www.g2g.com",
        monetization_mode="resale_manual",
        compliance_zone="isolated_grey",
        requires_proxy=True,
        notes="全球最大英文账号/订阅/礼品卡托管市场（直连免密 sls.g2g.com/offer/search JSON 接口）。",
    )

    @staticmethod
    def parse_search_payload(
        payload_text: str,
        seo_term: str,
        adapter: BaseSourceAdapter,
        now: str,
    ) -> list[SupplyOffer]:
        try:
            data = json.loads(payload_text or "{}")
        except Exception:
            return []
        results = (data.get("payload") or {}).get("results") or []
        if not isinstance(results, list):
            return []
        offers: list[SupplyOffer] = []
        cat_label = seo_term.replace("-", " ").title()
        for item in results:
            if not isinstance(item, dict):
                continue
            oid = str(item.get("offer_id") or "").strip()
            title = clean_text(item.get("title") or "")
            raw_p = item.get("converted_unit_price") or item.get("display_price") or item.get("unit_price_in_usd")
            try:
                pv = float(raw_p)
            except (TypeError, ValueError):
                continue
            if not oid or not title or pv <= 0:
                continue
            cur = str(item.get("display_currency") or "USD").upper()
            seller = clean_text(item.get("username") or "G2G Seller")
            qty = item.get("available_qty")
            cat = infer_digital_category(f"{seo_term} {title}", default="game_giftcard")
            offer_group = str(item.get("offer_group") or "").strip("/")
            url = f"https://www.g2g.com/categories/{seo_term}/offer/{oid}" if not offer_group else f"https://www.g2g.com/offer/{oid}?service_id={item.get('service_id','')}&brand_id={item.get('brand_id','')}"
            offers.append(
                adapter.make_offer(
                    external_id=oid,
                    title=title,
                    fetched_at=now,
                    summary=f"G2G {cat_label} | 卖家 {seller}",
                    raw_category=cat_label,
                    category=cat,
                    price=round(pv, 4),
                    price_text=f"${pv:g} {cur}",
                    currency=cur,
                    shop_name=seller,
                    stock_count=int(qty) if isinstance(qty, (int, float)) else None,
                    in_stock=(int(qty) > 0 if isinstance(qty, (int, float)) else True),
                    delivery_mode="auto_api" if str(item.get("delivery_mode") or "").lower() == "instant" else "manual",
                    url=url,
                )
            )
        return offers

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        offers: list[SupplyOffer] = []
        seen_oids: set[str] = set()
        failed = 0
        for term in _G2G_SEO_TERMS:
            resp = client.get(
                "https://sls.g2g.com/offer/search",
                params={
                    "seo_term": term,
                    "country": "US",
                    "currency": "USD",
                    "page": "1",
                    "page_size": "24",
                },
                use_proxy=True,
            )
            if not resp.ok:
                failed += 1
                continue
            for off in self.parse_search_payload(resp.text or "", term, self, now):
                if off.external_id not in seen_oids:
                    seen_oids.add(off.external_id)
                    offers.append(off)
        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=True,
                blocker_type="api_empty",
                blocker_detail="sls.g2g.com/offer/search 未返回有效商品",
            )
        return self.make_result(
            status=FetchStatus.PARTIAL if failed >= len(_G2G_SEO_TERMS) // 2 else FetchStatus.OK,
            method="json_api",
            offers=offers,
            used_proxy=True,
            http_status=200,
        )


# ---------------------------------------------------------------------------
# 6. Turgame (sec7): 土耳其跨区礼品卡（类目发现 + 详情页 WooCommerce 售价）
# ---------------------------------------------------------------------------
_TURGAME_CAT_URLS: tuple[str, ...] = (
    "https://www.turgame.com/app-store-card-apple-gift-card/",
    "https://www.turgame.com/playstation-gift-cards/",
    "https://www.turgame.com/google-play-gift-cards/",
    "https://www.turgame.com/steam-gift-cards/",
    "https://www.turgame.com/xbox-live-gift-cards/",
    "https://www.turgame.com/razer-gold-pin/",
)


class TurgameAdapter(BaseSourceAdapter):
    """Turgame（turgame.com）：抓取土耳其区 Apple/PSN/Steam/Google/Xbox 礼品卡详情页真实报价。"""

    meta = SourceMeta(
        source_id="turgame",
        display_name="Turgame (turgame.com)",
        section=7,
        section_name="海外游戏 Key、礼品卡、跨区比价雷达与工具市场",
        homepage="https://www.turgame.com",
        monetization_mode="resale_manual",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="土耳其区跨区礼品卡核心源，钻取商品详情页解析 WooCommerce 实时售价。",
    )

    @staticmethod
    def parse_product_page(
        html_text: str,
        url: str,
        adapter: BaseSourceAdapter,
        now: str,
    ) -> SupplyOffer | None:
        m = re.search(
            r'<h1[^>]*class="[^"]*product_title[^"]*"[^>]*>(.*?)</h1>.{0,700}?<bdi[^>]*>(.*?)</bdi>',
            html_text or "",
            re.S | re.I,
        )
        if not m:
            return None
        title = clean_text(html_lib.unescape(re.sub(r"<[^>]+>", " ", m.group(1))))
        raw_price_txt = clean_text(html_lib.unescape(re.sub(r"<[^>]+>", " ", m.group(2))))
        if not title or not raw_price_txt:
            return None
        pv, _, cur, _ = parse_price_and_currency(raw_price_txt, default_currency="USD")
        if pv is None:
            tl_m = re.search(
                r"(?:₺|TRY|TL)\s*([0-9][0-9.,]*)|([0-9][0-9.,]*)\s*(?:₺|(?:TRY|TL)\b)",
                raw_price_txt,
                re.I,
            )
            if tl_m:
                tok = (tl_m.group(1) or tl_m.group(2) or "").strip()
                if "." in tok and "," in tok:
                    norm = tok.replace(".", "").replace(",", ".") if tok.rfind(",") > tok.rfind(".") else tok.replace(",", "")
                elif "," in tok and len(tok.rsplit(",", 1)[1]) in (1, 2):
                    norm = tok.replace(",", ".")
                else:
                    norm = tok.replace(",", "")
                try:
                    pv = float(norm)
                    cur = "TRY"
                except ValueError:
                    pv = None
        if pv is None or pv <= 0:
            return None
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        return adapter.make_offer(
            external_id=slug,
            title=title,
            fetched_at=now,
            summary=f"Turgame 土区礼品卡 | {raw_price_txt}",
            raw_category="土耳其礼品卡",
            category="game_giftcard",
            price=pv,
            price_text=raw_price_txt,
            currency=cur,
            in_stock=True,
            delivery_mode="auto_api",
            url=url,
        )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        item_urls: list[str] = []
        seen_urls: set[str] = set()
        failed = 0
        last_blocked: HttpResponse | None = None
        for cat_u in _TURGAME_CAT_URLS:
            rc = client.get(cat_u, use_proxy=True)
            if not rc.ok:
                failed += 1
                if rc.challenge.blocked or rc.status_code in (403, 429):
                    last_blocked = rc
                continue
            # 只提取带面额/地区/Key后缀的真实单品页，避开分类目录页和区间组合页（JS 变体无静态标价）
            links = re.findall(r'href="(https://www\.turgame\.com/[a-z0-9-]+-(?:tl|usd|eur|key|turkey)[a-z0-9-]*/)"', rc.text or "", re.I)
            picked_cat = 0
            for u in links:
                if (
                    u not in seen_urls
                    and not u.endswith(("-gift-cards/", "-gift-card/", "-codes/", "-pin/", "-card/"))
                    and not re.search(r"(?:/|-)\d+-\d+-(?:tl|usd|eur)-", u, re.I)
                ):
                    seen_urls.add(u)
                    item_urls.append(u)
                    picked_cat += 1
                    # 每个品类至多抽 5 个代表单品，使 24 条总配额均匀覆盖 Apple/PSN/Google/Steam/Xbox/Razer
                    if picked_cat >= 5 or len(item_urls) >= 24:
                        break
            if len(item_urls) >= 24:
                break

        # 上限 24 个代表性商品详情页，避免单轮请求过多触发频率限制
        targets = item_urls[:24]
        offers: list[SupplyOffer] = []
        for u in targets:
            rp = client.get(u, use_proxy=True)
            if not rp.ok:
                failed += 1
                if rp.challenge.blocked or rp.status_code in (403, 429):
                    last_blocked = rp
                continue
            off = self.parse_product_page(rp.text or "", u, self, now)
            if off:
                offers.append(off)

        if not offers:
            if last_blocked is not None:
                return self.result_from_http_failure(last_blocked, method="html_parse")
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="html_parse",
                used_proxy=True,
                blocker_type="selector_miss",
                blocker_detail="Turgame 详情页未解析到有效价格",
            )
        return self.make_result(
            status=FetchStatus.PARTIAL if failed >= max(3, len(targets) // 2) else FetchStatus.OK,
            method="html_parse",
            offers=offers,
            used_proxy=True,
            http_status=200,
        )


# ---------------------------------------------------------------------------
# 7. SEAGM (sec7): 全球游戏点卡/Apple/Steam 礼品卡详情页 JSON-LD AggregateOffer
# ---------------------------------------------------------------------------
class SeagmAdapter(BaseSourceAdapter):
    """SEAGM（seagm.com）：抓礼品卡目录页并钻取详情页 JSON-LD Product 最低报价区间。"""

    meta = SourceMeta(
        source_id="seagm",
        display_name="SEAGM (seagm.com)",
        section=7,
        section_name="海外游戏 Key、礼品卡、跨区比价雷达与工具市场",
        homepage="https://www.seagm.com/card?code=gift-card",
        monetization_mode="resale_manual",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="东南亚及全球点卡礼品卡大盘（钻取详情页 AggregateOffer JSON-LD 最低起价）。",
    )

    @staticmethod
    def parse_detail_jsonld(
        html_text: str,
        url: str,
        adapter: BaseSourceAdapter,
        now: str,
    ) -> SupplyOffer | None:
        for ld_raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', html_text or "", re.S | re.I):
            if '"Product"' not in ld_raw and '"AggregateOffer"' not in ld_raw:
                continue
            try:
                data = json.loads(ld_raw)
            except Exception:
                continue
            if isinstance(data, list):
                data = next((x for x in data if isinstance(x, dict) and x.get("@type") == "Product"), {})
            if not isinstance(data, dict) or data.get("@type") != "Product":
                continue
            title = clean_text(data.get("name") or "")
            offers_obj = data.get("offers") or {}
            if isinstance(offers_obj, list):
                offers_obj = offers_obj[0] if offers_obj else {}
            low_p = offers_obj.get("lowPrice") or offers_obj.get("price")
            high_p = offers_obj.get("highPrice")
            cur = str(offers_obj.get("priceCurrency") or "USD").upper()
            try:
                pv = float(low_p)
            except (TypeError, ValueError):
                continue
            if not title or pv <= 0:
                continue
            high_f = None
            try:
                high_f = float(high_p) if high_p is not None else None
            except (TypeError, ValueError):
                pass
            slug = url.rstrip("/").rsplit("/", 1)[-1]
            return adapter.make_offer(
                external_id=slug,
                title=title,
                fetched_at=now,
                summary=f"SEAGM 礼品卡区间 {pv:g}~{high_f:g} {cur}" if high_f else f"SEAGM {pv:g} {cur}",
                raw_category="全球点卡/礼品卡",
                category="game_giftcard",
                price=pv,
                price_max=high_f,
                price_text=f"{pv:g} {cur}",
                currency=cur,
                in_stock=True,
                delivery_mode="auto_api",
                url=url,
            )
        return None

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        idx = client.get("https://www.seagm.com/card?code=gift-card", use_proxy=True)
        if not idx.ok:
            return self.result_from_http_failure(idx, method="html_parse")

        hrefs = sorted(set(re.findall(r'href="(/(?:zh-cn|en-us|en)/[a-z0-9-]{6,70})"', idx.text or "", re.I)))
        # 优先选取主流 Apple/Steam/PSN/Google/Xbox/Netflix/Nintendo/Roblox/Razer 礼品卡详情页，最多 24 个防超时
        priority = [
            u for u in hrefs
            if any(k in u.lower() for k in ("apple", "itunes", "steam", "playstation", "psn", "google-play", "xbox", "netflix", "nintendo", "roblox", "razer"))
            and "card?" not in u
        ]
        targets = (priority or hrefs)[:24]

        offers: list[SupplyOffer] = []
        for rel in targets:
            full_u = urljoin("https://www.seagm.com", rel)
            rp = client.get(full_u, use_proxy=True)
            if not rp.ok:
                continue
            off = self.parse_detail_jsonld(rp.text or "", full_u, self, now)
            if off:
                offers.append(off)

        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="html_parse",
                used_proxy=True,
                http_status=idx.status_code,
                blocker_type="selector_miss",
                blocker_detail="SEAGM 详情页未提取到 JSON-LD AggregateOffer",
            )
        return self.make_result(
            status=FetchStatus.OK,
            method="html_parse",
            offers=offers,
            used_proxy=True,
            http_status=200,
        )


# ---------------------------------------------------------------------------
# 8. Eneba (sec7): /store/gift-cards 详情页 Product JSON-LD
# ---------------------------------------------------------------------------
class EnebaAdapter(BaseSourceAdapter):
    """Eneba（eneba.com）：抓 /store/gift-cards 商品页 JSON-LD Product 最低卖家报价。"""

    meta = SourceMeta(
        source_id="eneba",
        display_name="Eneba (eneba.com)",
        section=7,
        section_name="海外游戏 Key、礼品卡、跨区比价雷达与工具市场",
        homepage="https://www.eneba.com",
        monetization_mode="cps_affiliate",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="海外主流礼品卡/游戏 Key 集市（从 /store/gift-cards 详情页读取 JSON-LD AggregateOffer）。",
    )

    @staticmethod
    def parse_product_jsonld(
        html_text: str,
        url: str,
        adapter: BaseSourceAdapter,
        now: str,
    ) -> SupplyOffer | None:
        for ld_raw in re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', html_text or "", re.S | re.I):
            if '"Product"' not in ld_raw:
                continue
            try:
                data = json.loads(ld_raw)
            except Exception:
                continue
            if not isinstance(data, dict) or data.get("@type") != "Product":
                continue
            title = clean_text(data.get("name") or "")
            offers_obj = data.get("offers") or {}
            if isinstance(offers_obj, list):
                offers_obj = offers_obj[0] if offers_obj else {}
            low_p = offers_obj.get("lowPrice") or offers_obj.get("price")
            cur = str(offers_obj.get("priceCurrency") or "EUR").upper()
            try:
                pv = float(low_p)
            except (TypeError, ValueError):
                continue
            if not title or pv <= 0:
                continue
            cnt = offers_obj.get("offerCount")
            slug = url.rstrip("/").rsplit("/", 1)[-1]
            return adapter.make_offer(
                external_id=slug,
                title=title,
                fetched_at=now,
                summary=f"Eneba 最低挂单 {pv:g} {cur}" + (f"（共 {cnt} 个卖家）" if cnt else ""),
                raw_category="海外礼品卡与 Key",
                category="game_giftcard",
                price=pv,
                price_text=f"{pv:g} {cur}",
                currency=cur,
                in_stock=True,
                delivery_mode="auto_api",
                url=url,
            )
        return None

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        idx = client.get("https://www.eneba.com/store/gift-cards", use_proxy=True)
        if not idx.ok:
            return self.result_from_http_failure(idx, method="html_parse")

        hrefs = sorted(set(re.findall(r'href="(/[a-z0-9-]+(?:gift-card|nitro|subscription|top-up|psn|xbox|steam)[a-z0-9-]*)"', idx.text or "", re.I)))
        # 过滤导航链接，最多抓取前 22 个详情页防被限流
        targets = [u for u in hrefs if len(u) > 15 and "/store/" not in u][:22]

        offers: list[SupplyOffer] = []
        for rel in targets:
            full_u = urljoin("https://www.eneba.com", rel)
            rp = client.get(full_u, use_proxy=True)
            if not rp.ok:
                continue
            off = self.parse_product_jsonld(rp.text or "", full_u, self, now)
            if off:
                offers.append(off)

        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="html_parse",
                used_proxy=True,
                http_status=idx.status_code,
                blocker_type="selector_miss",
                blocker_detail="Eneba 详情页未提取到 JSON-LD Product 报价",
            )
        return self.make_result(
            status=FetchStatus.OK,
            method="html_parse",
            offers=offers,
            used_proxy=True,
            http_status=200,
        )
