# -*- coding: utf-8 -*-
"""Dujiao-Next 公开 `/api/v1/public/products` JSON 协议驱动（适用于 cccrad / ai_iq6 / qifeng_ai 等独立建站源头厂）。"""
from __future__ import annotations

import json
from typing import Any, Callable, Optional
from urllib.parse import urljoin

from supply.base import (
    BaseSourceAdapter,
    clean_text,
    format_kv_markdown,
    html_to_markdown,
    infer_digital_category,
    utc_now_iso,
)
from supply.http_client import SupplyHttpClient
from supply.schema import FetchStatus, SourceFetchResult, SourceMeta, SupplyOffer


def _pick_i18n(val: Any) -> str:
    """按 zh-CN -> zh-TW -> en-US 优先级提取多语言字段。"""
    if isinstance(val, str):
        return val.strip()
    if isinstance(val, dict):
        for lang in ("zh-CN", "zh_CN", "zh", "zh-TW", "en-US", "en"):
            v = val.get(lang)
            if isinstance(v, str) and v.strip():
                return v.strip()
        for v in val.values():
            if isinstance(v, str) and v.strip():
                return v.strip()
    return ""


def _parse_float(raw: Any) -> Optional[float]:
    if raw is None or raw == "":
        return None
    try:
        val = float(str(raw).replace(",", "").strip())
        return val if val >= 0 else None
    except (TypeError, ValueError):
        return None


def _compute_sku_stock(sku: dict[str, Any]) -> tuple[Optional[bool], Optional[int]]:
    if sku.get("is_sold_out") is True:
        return (False, 0)
    auto_avail = sku.get("auto_stock_available")
    man_avail = sku.get("manual_stock_available")
    man_total = sku.get("manual_stock_total")
    counts: list[int] = []
    for raw in (auto_avail, man_avail, man_total):
        if isinstance(raw, int) and raw > 0:
            counts.append(raw)
    if counts:
        total = max(counts)
        return (True, total)
    status = str(sku.get("stock_status") or "").lower()
    if status in ("out_of_stock", "sold_out"):
        return (False, 0)
    if status in ("in_stock", "low_stock", "unlimited"):
        return (True, None)
    return (None, None)


class DujiaoNextAdapter(BaseSourceAdapter):
    """通用 `/api/v1/public/products` + `/api/v1/public/config` 采集适配器。"""

    default_origin_platform = "dujiao"

    def __init__(
        self,
        meta: SourceMeta,
        *,
        base_url: str,
        default_currency: str = "CNY",
        category_mapper: Optional[Callable[[str, str], str]] = None,
    ) -> None:
        self.meta = meta
        self.base_url = base_url.rstrip("/")
        self.default_currency = default_currency
        self._category_mapper = category_mapper or (
            lambda title, raw_cat: infer_digital_category(f"{raw_cat} {title}", default="ai_subscription")
        )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        currency = self.default_currency

        cfg_resp = client.get(
            f"{self.base_url}/api/v1/public/config",
            use_proxy=self.meta.requires_proxy,
            auto_proxy_fallback=True,
        )
        if cfg_resp.ok:
            try:
                cfg_data = (json.loads(cfg_resp.text) or {}).get("data") or {}
                if isinstance(cfg_data, dict) and cfg_data.get("currency"):
                    currency = str(cfg_data["currency"]).strip().upper()
            except Exception:
                pass

        rows: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        last_resp = cfg_resp
        partial = False
        partial_reason = ""
        max_pages = 20

        for page in range(1, max_pages + 1):
            prod_resp = client.get(
                f"{self.base_url}/api/v1/public/products",
                params={"page": page, "page_size": 50},
                use_proxy=self.meta.requires_proxy,
                auto_proxy_fallback=True,
            )
            last_resp = prod_resp
            if not prod_resp.ok:
                if page == 1:
                    return self.result_from_http_failure(prod_resp, method="json_api")
                partial = True
                err_desc = f"HTTP {prod_resp.status_code}" if prod_resp.status_code else (prod_resp.error_type or "err")
                partial_reason = f"第 {page} 页请求失败 ({err_desc})"
                break

            try:
                payload = json.loads(prod_resp.text)
            except Exception as exc:
                if page == 1:
                    return self.make_result(
                        status=FetchStatus.ERROR,
                        method="json_api",
                        used_proxy=prod_resp.used_proxy,
                        http_status=prod_resp.status_code,
                        blocker_type="invalid_json",
                        blocker_detail=f"/api/v1/public/products 解析失败: {exc}",
                    )
                partial = True
                partial_reason = f"第 {page} 页 JSON 解析失败: {exc}"
                break

            page_rows = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(page_rows, list) or not page_rows:
                if page == 1:
                    return self.make_result(
                        status=FetchStatus.NO_PUBLIC_CATALOG,
                        method="json_api",
                        used_proxy=prod_resp.used_proxy,
                        http_status=prod_resp.status_code,
                        blocker_type="empty_products",
                        blocker_detail="/api/v1/public/products 返回空商品列表",
                    )
                break

            added_this_page = 0
            for item in page_rows:
                if not isinstance(item, dict) or item.get("id") is None:
                    continue
                iid = str(item["id"])
                if iid in seen_ids:
                    continue
                seen_ids.add(iid)
                rows.append(item)
                added_this_page += 1

            pagination = payload.get("pagination") if isinstance(payload, dict) else None
            total_page = 1
            if isinstance(pagination, dict) and pagination.get("total_page"):
                try:
                    total_page = max(1, int(pagination["total_page"]))
                except (TypeError, ValueError):
                    total_page = 1
            if page >= total_page or added_this_page == 0:
                break

        offers: list[SupplyOffer] = []
        for item in rows:
            if not isinstance(item, dict) or item.get("id") is None:
                continue
            title = clean_text(_pick_i18n(item.get("title")))
            if not title:
                continue
            slug = str(item.get("slug") or item["id"]).strip()
            cat_obj = item.get("category") if isinstance(item.get("category"), dict) else {}
            raw_cat = clean_text(_pick_i18n(cat_obj.get("name"))) or "AI数字商品"

            fulfillment = str(item.get("fulfillment_type") or "").strip().lower()
            delivery_mode = "auto_card" if fulfillment == "auto" else ("manual" if fulfillment == "manual" else "")

            skus = [s for s in (item.get("skus") or []) if isinstance(s, dict) and s.get("is_active", True)]
            sku_prices: list[float] = []
            sku_lines: list[str] = []
            total_stock: Optional[int] = None
            any_in_stock: Optional[bool] = None

            for sku in skus:
                sp = _parse_float(sku.get("price_amount"))
                if sp is not None and sp > 0:
                    sku_prices.append(sp)
                s_in, s_cnt = _compute_sku_stock(sku)
                if s_in is True:
                    any_in_stock = True
                elif s_in is False and any_in_stock is None:
                    any_in_stock = False
                if s_cnt is not None:
                    total_stock = (total_stock or 0) + s_cnt
                spec_vals = sku.get("spec_values") if isinstance(sku.get("spec_values"), dict) else {}
                spec_txt = clean_text(" / ".join(f"{k}: {v}" for k, v in spec_vals.items() if v)) or str(sku.get("sku_code") or "默认规格")
                if sp is not None:
                    cnt_hint = f"（库存 {s_cnt}）" if s_cnt is not None else ""
                    sku_lines.append(f"- `{spec_txt}`：**{currency} {sp:g}**{cnt_hint}")

            base_price = _parse_float(item.get("price_amount"))
            p_min = min(sku_prices) if sku_prices else base_price
            p_max = max(sku_prices) if sku_prices and p_min is not None and max(sku_prices) > p_min else None
            if p_min is None:
                continue

            if item.get("is_sold_out") is True:
                in_stock: Optional[bool] = False
                total_stock = 0
            elif any_in_stock is not None:
                in_stock = any_in_stock
            else:
                st_str = str(item.get("stock_status") or "").lower()
                in_stock = True if st_str in ("in_stock", "low_stock", "unlimited") else (False if st_str in ("out_of_stock", "sold_out") else None)

            imgs = item.get("images") if isinstance(item.get("images"), list) else []
            cover = urljoin(self.base_url + "/", str(imgs[0])) if imgs and isinstance(imgs[0], str) else ""

            desc_short = clean_text(_pick_i18n(item.get("description")))
            content_html = _pick_i18n(item.get("content"))
            content_md = html_to_markdown(content_html, base_url=self.base_url)

            # Dujiao-Next 公开 JSON 无独立的质保字段，不从正文中用正则乱切截断文案，保持如实留空
            warranty = ""

            sections: list[str] = []
            if desc_short:
                sections.append(desc_short)
            if sku_lines:
                sections.append("#### 可选规格与实时库存\n" + "\n".join(sku_lines[:20]))
            if content_md:
                sections.append(content_md)
            meta_kv = format_kv_markdown(
                "商品履约参数",
                [
                    ("发货方式", "24小时自动发卡" if delivery_mode == "auto_card" else "人工/按单履约"),
                    ("总库存", total_stock),
                    ("最小/最大单次购买", f"{item.get('min_purchase_quantity', 1)} ~ {item.get('max_purchase_quantity', '-')}"),
                ],
            )
            if meta_kv:
                sections.append(meta_kv)

            item_url = f"{self.base_url}/products/{slug}"
            tags = [str(t).strip() for t in (item.get("tags") or []) if str(t).strip()][:5]
            offers.append(
                self.make_offer(
                    external_id=str(item["id"]),
                    title=title,
                    fetched_at=now,
                    summary=f"{raw_cat} | {'自动发卡' if delivery_mode == 'auto_card' else '人工/代充'} | {desc_short}".strip(" |"),
                    raw_category=raw_cat,
                    category=self._category_mapper(title, raw_cat),
                    price=p_min,
                    price_max=p_max,
                    price_text=f"¥{p_min:g}" if currency == "CNY" else f"{currency} {p_min:g}",
                    currency=currency,
                    in_stock=in_stock,
                    stock_count=total_stock,
                    delivery_mode=delivery_mode,
                    url=item_url,
                    cover=cover,
                    warranty=warranty,
                    detail_markdown="\n\n".join(sections),
                    tags=tags,
                    specs={
                        "slug": slug,
                        "fulfillment_type": fulfillment,
                        "sku_count": len(skus),
                        "sold_total": int(item.get("auto_stock_sold") or 0) + int(item.get("manual_stock_sold") or 0),
                    },
                )
            )

        final_status = (
            FetchStatus.PARTIAL
            if (partial and offers)
            else (FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG)
        )
        return self.make_result(
            status=final_status,
            offers=offers,
            is_complete_snapshot=(not partial and bool(offers)),
            method="json_api",
            used_proxy=last_resp.used_proxy,
            http_status=last_resp.status_code,
            blocker_type="partial_page_fetch" if final_status == FetchStatus.PARTIAL else "",
            blocker_detail=partial_reason if final_status == FetchStatus.PARTIAL else "",
            data_quality_notes=f"通过 Dujiao-Next /api/v1/public/products 抓取 {len(offers)} 个商品（币种 {currency}）",
            fetched_at=now,
        )
