# -*- coding: utf-8 -*-
"""Shopify 公开 `/products.json` 标准协议驱动（适用于海外 PLR/MRR 与数字商品独立站）。"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from supply.base import BaseSourceAdapter, clean_text, html_to_markdown, parse_html_soup, utc_now_iso
from supply.http_client import SupplyHttpClient
from supply.schema import FetchStatus, SourceFetchResult, SourceMeta, SupplyOffer

_MAX_SHOPIFY_PAGES = 10  # 防止极端超大店无限翻页（单页 250 条，上限 2500 条）


def _strip_html(html: str, max_len: int = 240) -> str:
    if not html:
        return ""
    soup = parse_html_soup(html)
    return clean_text(soup.get_text(" "), max_len=max_len)


class ShopifyProductsAdapter(BaseSourceAdapter):
    """通过 Shopify 标准 `/products.json` 分页拉取全部公开商品与变体价格。"""

    def __init__(
        self,
        meta: SourceMeta,
        *,
        base_url: str,
        default_currency: str = "USD",
        default_category: str = "plr_assets",
    ) -> None:
        self.meta = meta
        self.base_url = base_url.rstrip("/")
        self.default_currency = default_currency
        self.default_category = default_category

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        offers: list[SupplyOffer] = []
        last_status: Optional[int] = None
        used_proxy = self.meta.requires_proxy
        partial = False
        partial_reason = ""
        detected_currency = self.default_currency

        # 通过 /cart.js 探测店铺实际结算币种，避免将本地化货币数值误标为 USD
        cart_resp = client.get(
            f"{self.base_url}/cart.js",
            use_proxy=self.meta.requires_proxy,
            auto_proxy_fallback=True,
            headers={"Cookie": "cart_currency=USD; localization=US"},
        )
        if cart_resp.ok:
            try:
                cart_data = json.loads(cart_resp.text)
                if cart_data.get("currency"):
                    detected_currency = str(cart_data["currency"]).upper()
            except Exception:
                pass

        for page in range(1, _MAX_SHOPIFY_PAGES + 1):
            url = f"{self.base_url}/products.json"
            resp = client.get(
                url,
                params={"limit": 250, "page": page},
                use_proxy=self.meta.requires_proxy,
                auto_proxy_fallback=True,
                headers={"Cookie": "cart_currency=USD; localization=US"},
            )
            used_proxy = resp.used_proxy
            last_status = resp.status_code or last_status
            if not resp.ok:
                if page == 1:
                    return self.result_from_http_failure(resp, method="json_api")
                partial = True
                err_desc = f"HTTP {resp.status_code}" if resp.status_code else (resp.error_type or "err")
                partial_reason = f"第 {page} 页 /products.json 请求失败 ({err_desc})"
                break

            try:
                data = json.loads(resp.text)
            except Exception as exc:
                if page == 1:
                    return self.make_result(
                        status=FetchStatus.ERROR,
                        method="json_api",
                        used_proxy=resp.used_proxy,
                        http_status=resp.status_code,
                        blocker_type="invalid_json",
                        blocker_detail=f"Shopify products.json 解析失败: {exc}",
                    )
                partial = True
                partial_reason = f"第 {page} 页 /products.json 解析失败: {exc}"
                break

            products = data.get("products")
            if not isinstance(products, list):
                break
            if not products:
                break

            for prod in products:
                if not isinstance(prod, dict) or not prod.get("id"):
                    continue
                title = clean_text(prod.get("title"))
                handle = str(prod.get("handle") or "").strip()
                if not title:
                    continue

                variants = prod.get("variants") if isinstance(prod.get("variants"), list) else []
                prices: list[float] = []
                compare_prices: list[float] = []
                any_avail: Optional[bool] = None
                for v in variants:
                    if not isinstance(v, dict):
                        continue
                    try:
                        if v.get("price") is not None and str(v["price"]).strip() != "":
                            prices.append(float(v["price"]))
                    except (TypeError, ValueError):
                        pass
                    try:
                        if v.get("compare_at_price") is not None and str(v["compare_at_price"]).strip() != "":
                            compare_prices.append(float(v["compare_at_price"]))
                    except (TypeError, ValueError):
                        pass
                    if "available" in v:
                        avail = bool(v["available"])
                        any_avail = avail if any_avail is None else (any_avail or avail)

                price_min = min(prices) if prices else None
                price_max = max(prices) if prices and max(prices) > min(prices) else None
                orig_price = min(compare_prices) if compare_prices else None

                images = prod.get("images") if isinstance(prod.get("images"), list) else []
                cover = str(images[0].get("src") or "") if images and isinstance(images[0], dict) else ""

                raw_tags = prod.get("tags") or []
                if isinstance(raw_tags, str):
                    tags = [t.strip() for t in re.split(r"[,，]", raw_tags) if t.strip()]
                elif isinstance(raw_tags, list):
                    tags = [str(t).strip() for t in raw_tags if str(t).strip()]
                else:
                    tags = []

                body_html = str(prod.get("body_html") or "")
                detail_sections: list[str] = []
                body_md = html_to_markdown(body_html, base_url=self.base_url)
                if body_md:
                    detail_sections.append(body_md)
                if len(variants) > 1:
                    var_lines = ["#### 可选规格与价格"]
                    for v in variants[:20]:
                        if not isinstance(v, dict):
                            continue
                        v_title = clean_text(v.get("title") or "")
                        v_price = clean_text(v.get("price") or "")
                        if v_title and v_price:
                            avail_str = ""
                            if "available" in v:
                                avail_str = "（有货）" if v.get("available") else "（售罄）"
                            var_lines.append(f"- {v_title}：{detected_currency} {v_price}{avail_str}")
                    if len(var_lines) > 1:
                        detail_sections.append("\n".join(var_lines))
                if len(images) > 1:
                    extra_imgs = [
                        f"![{title}]({im.get('src')})"
                        for im in images[1:4]
                        if isinstance(im, dict) and str(im.get("src") or "").startswith(("http://", "https://"))
                    ]
                    if extra_imgs:
                        detail_sections.append("\n".join(extra_imgs))

                product_url = f"{self.base_url}/products/{handle}" if handle else self.base_url
                offers.append(
                    self.make_offer(
                        external_id=str(prod["id"]),
                        title=title,
                        fetched_at=now,
                        summary=_strip_html(body_html),
                        raw_category=clean_text(prod.get("product_type")),
                        category=self.default_category,
                        price=price_min,
                        price_max=price_max,
                        price_text=(
                            f"{detected_currency} {price_min:g}"
                            + (f" - {price_max:g}" if price_max else "")
                            if price_min is not None
                            else ""
                        ),
                        currency=detected_currency if price_min is not None else "",
                        original_price=orig_price,
                        in_stock=any_avail,
                        delivery_mode="digital_download",
                        url=product_url,
                        cover=cover,
                        shop_name=clean_text(prod.get("vendor")),
                        detail_markdown="\n\n".join(detail_sections),
                        tags=tags[:12],
                        specs={
                            "variant_count": len(variants),
                            "handle": handle,
                        },
                        source_updated_at=str(prod.get("updated_at") or ""),
                    )
                )

            if len(products) < 250:
                break

        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=used_proxy,
                http_status=last_status,
                blocker_type="empty_catalog",
                blocker_detail="/products.json 返回 0 条商品",
            )

        return self.make_result(
            status=FetchStatus.PARTIAL if partial else FetchStatus.OK,
            offers=offers,
            is_complete_snapshot=not partial,
            method="json_api",
            used_proxy=used_proxy,
            http_status=last_status,
            blocker_type="partial_page_fetch" if partial else "",
            blocker_detail=partial_reason if partial else "",
            data_quality_notes=f"通过 Shopify /products.json 获取 {len(offers)} 件商品",
            fetched_at=now,
        )
