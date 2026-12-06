# -*- coding: utf-8 -*-
"""ACG-Faka 通用免登 JSON 接口驱动（适用于 zhanghao66 等同系站点）。"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional

from supply.base import BaseSourceAdapter, clean_text, html_to_markdown, infer_digital_category, utc_now_iso
from supply.http_client import SupplyHttpClient
from supply.schema import FetchStatus, SourceFetchResult, SourceMeta, SupplyOffer


def infer_acg_category(title: str, raw_cat: str) -> str:
    """将 ACG-Faka 原始类目/标题映射到标准分类（复用 SSOT infer_digital_category）。"""
    return infer_digital_category(f"{raw_cat} {title}", default="digital_goods")


def _parse_float(raw: Any) -> Optional[float]:
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _resolve_acg_stock(item: dict[str, Any], detail: Optional[dict[str, Any]]) -> tuple[Optional[bool], Optional[int], str]:
    """
    结合详情与列表字段精准判定库存（防止 "即将售罄" 被误伤及 "可预定" 被误判为无货）。
    详情字段（stock_raw / reservation_enabled / stock_state / stock）优先于易过期的列表汇总字段。
    """
    src = detail or item
    stock_text = clean_text(src.get("stock") if src.get("stock") not in (None, "") else item.get("stock"))
    stock_raw = src.get("stock_raw")
    stock_count: Optional[int] = None
    if isinstance(stock_raw, int) and not isinstance(stock_raw, bool):
        stock_count = stock_raw
    elif stock_text.isdigit():
        stock_count = int(stock_text)

    stock_state = src.get("stock_state")
    if stock_state is None:
        stock_state = item.get("stock_state")
    state_int: Optional[int] = None
    if stock_state is not None:
        try:
            state_int = int(stock_state)
        except (TypeError, ValueError):
            state_int = None

    reservation_enabled = bool(src.get("reservation_enabled") or item.get("reservation_enabled"))

    # 注意顺序：先判定“即将售罄/现货/真实正库存”，避免“售罄”子串误命中“即将售罄”
    has_spot = (
        (stock_count is not None and stock_count > 0)
        or (state_int is not None and state_int > 0)
        or ("即将售罄" in stock_text)
        or any(w in stock_text for w in ("充足", "非常多", "现货", "有货"))
    )
    if has_spot:
        label = stock_text or (f"余 {stock_count}" if stock_count is not None else "有货")
        if reservation_enabled:
            label = f"{label} · 可预定"
        return (True, stock_count, label)

    if reservation_enabled:
        label = f"{stock_text} (可预定)" if stock_text else "可预定"
        return (True, stock_count if stock_count is not None else 0, label)

    if stock_count == 0 or stock_text in ("已售罄", "售罄", "缺货", "无货") or state_int == 0:
        return (False, 0 if stock_count is None else stock_count, stock_text or "已售罄")

    return (None, stock_count, stock_text or "未知")


def _extract_detail_sections(ddata: dict[str, Any], base_url: str) -> tuple[str, list[tuple[str, float]]]:
    """提取详情页的多规格价格表、预约公告与富文本说明，保持上游原文不捏造。"""
    sections: list[str] = []
    sku_rows: list[tuple[str, float]] = []

    cfg = ddata.get("config")
    if isinstance(cfg, dict) and isinstance(cfg.get("category"), dict):
        lines = ["#### 可选规格与实时报价"]
        for spec_name, raw_p in cfg["category"].items():
            sname = clean_text(spec_name)
            pv = _parse_float(raw_p)
            if sname and pv is not None:
                sku_rows.append((sname, pv))
                lines.append(f"- `{sname}`：**¥{pv:g}**")
        if len(lines) > 1:
            sections.append("\n".join(lines))

    if ddata.get("reservation_enabled"):
        r_notice = clean_text(ddata.get("reservation_notice") or "当前支持无现货预定，下单后按预约顺序发货")
        sections.append(f"#### 预定说明\n{r_notice}")

    desc_md = html_to_markdown(str(ddata.get("description") or ""), base_url=base_url)
    if desc_md:
        sections.append(desc_md)

    for extra_key, extra_title in (("leave_message", "下单留言要求"), ("delivery_message", "发货提示")):
        val = clean_text(ddata.get(extra_key))
        if val:
            sections.append(f"#### {extra_title}\n{val}")

    return ("\n\n".join(sections), sku_rows)


class AcgFakaAdapter(BaseSourceAdapter):
    """通用 ACG-Faka `/user/api/index/data` + `/user/api/index/commodity` + `commodityDetail` 采集适配器。"""

    default_origin_platform = "acg_faka"

    def __init__(
        self,
        meta: SourceMeta,
        *,
        base_url: str,
        category_mapper: Optional[Callable[[str, str], str]] = None,
        max_detail_fetches: int = 120,
    ) -> None:
        self.meta = meta
        self.base_url = base_url.rstrip("/")
        self._category_mapper = category_mapper or infer_acg_category
        self.max_detail_fetches = max_detail_fetches

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        cat_url = f"{self.base_url}/user/api/index/data"
        cat_resp = client.get(cat_url, use_proxy=self.meta.requires_proxy, auto_proxy_fallback=True)
        if not cat_resp.ok:
            return self.result_from_http_failure(cat_resp, method="json_api")

        try:
            cat_json = json.loads(cat_resp.text)
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=cat_resp.used_proxy,
                http_status=cat_resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"ACG-Faka 分类接口非 JSON: {exc}",
            )

        categories = cat_json.get("data")
        if not isinstance(categories, list):
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=cat_resp.used_proxy,
                http_status=cat_resp.status_code,
                blocker_type="empty_categories",
                blocker_detail=f"分类接口返回异常 code={cat_json.get('code')}",
            )

        by_id: dict[str, dict[str, Any]] = {}
        failed_cats = 0
        failed_cat_reasons: list[str] = []
        for cat in categories:
            if not isinstance(cat, dict) or cat.get("id") is None:
                continue
            cid = cat["id"]
            cname = clean_text(cat.get("name"))
            comm_url = f"{self.base_url}/user/api/index/commodity"
            comm_resp = client.get(
                comm_url,
                params={"category_id": cid},
                use_proxy=cat_resp.used_proxy,
            )
            if not comm_resp.ok:
                failed_cats += 1
                reason = f"HTTP {comm_resp.status_code}" if comm_resp.status_code else (comm_resp.error_type or "err")
                failed_cat_reasons.append(f"{cname or cid}({reason})")
                continue
            try:
                comm_json = json.loads(comm_resp.text)
            except Exception:
                failed_cats += 1
                failed_cat_reasons.append(f"{cname or cid}(invalid_json)")
                continue
            items = comm_json.get("data")
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict) or item.get("id") is None:
                    continue
                item_id = str(item["id"])
                existing = by_id.get(item_id)
                if existing is None:
                    entry = dict(item)
                    entry["_matched_cats"] = [cname] if cname else []
                    by_id[item_id] = entry
                else:
                    if cname and cname not in existing["_matched_cats"]:
                        existing["_matched_cats"].append(cname)
                    if not existing.get("category") and isinstance(item.get("category"), dict):
                        existing["category"] = item["category"]

        # 并发拉取 commodityDetail：这里才是官网真实售价、多规格价格、stock_raw 与可预定状态的权威真源
        detail_map: dict[str, dict[str, Any]] = {}
        target_ids = [
            item_id
            for item_id, item in by_id.items()
            if clean_text(item.get("name"))
            and "测试商品" not in clean_text(item.get("name"))
            and "测试预定" not in clean_text(item.get("name"))
        ]
        detail_url = f"{self.base_url}/user/api/index/commodityDetail"

        def _fetch_detail(item_id: str) -> tuple[str, Optional[dict[str, Any]]]:
            c = SupplyHttpClient(timeout=10.0, max_retries=1) if isinstance(client, SupplyHttpClient) else None
            active_c = c if c is not None else client
            try:
                dr = active_c.get(
                    detail_url,
                    params={"commodityId": item_id},
                    use_proxy=cat_resp.used_proxy,
                )
                if not dr.ok:
                    return (item_id, None)
                djson = json.loads(dr.text)
                ddata = djson.get("data") if isinstance(djson, dict) else None
                return (item_id, ddata if isinstance(ddata, dict) else None)
            except Exception:
                return (item_id, None)
            finally:
                if c is not None:
                    c.close()

        skip_detail = bool(self.max_detail_fetches > 0 and len(target_ids) > self.max_detail_fetches)
        if target_ids and not skip_detail:
            if isinstance(client, SupplyHttpClient):
                with ThreadPoolExecutor(max_workers=6) as pool:
                    for tid, ddata in pool.map(_fetch_detail, target_ids):
                        if ddata is not None:
                            detail_map[tid] = ddata
            else:
                for tid in target_ids:
                    _, ddata = _fetch_detail(tid)
                    if ddata is not None:
                        detail_map[tid] = ddata

        offers: list[SupplyOffer] = []
        for item_id, item in by_id.items():
            title = clean_text(item.get("name"))
            if not title or "测试商品" in title or "测试预定" in title:
                continue
            detail = detail_map.get(item_id)
            if item.get("status") == 0 or (detail and detail.get("status") == 0):
                continue

            cat_obj = item.get("category") if isinstance(item.get("category"), dict) else {}
            raw_cat = clean_text(cat_obj.get("name")) or (item["_matched_cats"][0] if item["_matched_cats"] else "")

            # 详情页 price 与列表页 price：详情页为官网下单真实标价真源
            detail_price = _parse_float(detail.get("price")) if detail else None
            list_price = _parse_float(item.get("price"))
            base_price = detail_price if detail_price is not None else list_price

            detail_md, sku_rows = _extract_detail_sections(detail, self.base_url) if detail else ("", [])
            price_val = base_price
            price_max: Optional[float] = None
            if sku_rows:
                # 部分卡网卖家会在规格下拉框写入 9999 元以上的纯文字说明占位项，计算区间上限时剔除该防误拍占位价（原文仍保留在详情表中）
                real_sku_prices = [p for _, p in sku_rows if p >= 0 and not (p >= 9999 and (base_price or 0) < 9999)]
                if base_price is not None:
                    hi = max(real_sku_prices) if real_sku_prices else None
                    if hi is not None and hi > base_price:
                        price_max = hi
                elif real_sku_prices:
                    price_val = min(real_sku_prices)
                    hi = max(real_sku_prices)
                    price_max = hi if hi > price_val else None

            in_stock, stock_count, stock_label = _resolve_acg_stock(item, detail)

            delivery_way = detail.get("delivery_way") if detail and detail.get("delivery_way") is not None else item.get("delivery_way")
            delivery_mode = "auto_card" if delivery_way == 0 else ("manual" if delivery_way == 1 else "")

            tags = list(item.get("tags_list") or []) if isinstance(item.get("tags_list"), list) else []
            for mc in item.get("_matched_cats", []):
                if mc and mc not in tags:
                    tags.append(mc)

            share_url = clean_text(detail.get("share_url") or "") if detail else ""
            offer_url = share_url if share_url.startswith(("http://", "https://")) else f"{self.base_url}/#/?commodityId={item_id}"

            price_text = ""
            if price_val is not None:
                price_text = f"¥{price_val:g} ~ ¥{price_max:g}" if price_max else f"¥{price_val:g}"

            offers.append(
                self.make_offer(
                    external_id=item_id,
                    title=title,
                    fetched_at=now,
                    summary=f"分类: {raw_cat} | 库存: {stock_label} | 已售: {item.get('order_sold', '-')}",
                    raw_category=raw_cat,
                    category=self._category_mapper(title, raw_cat),
                    price=price_val,
                    price_max=price_max,
                    price_text=price_text,
                    currency="CNY" if price_val is not None else "",
                    in_stock=in_stock,
                    stock_count=stock_count,
                    delivery_mode=delivery_mode,
                    url=offer_url,
                    cover=str((detail or item).get("cover") or ""),
                    detail_markdown=detail_md,
                    tags=tags,
                    specs={
                        "category_id": item.get("category_id"),
                        "order_sold": item.get("order_sold"),
                        "stock_label": stock_label,
                        "reservation_enabled": bool((detail or item).get("reservation_enabled")),
                        "allow_distribution": bool(item.get("allow_distribution")),
                    },
                )
            )

        status = FetchStatus.OK if failed_cats == 0 else FetchStatus.PARTIAL
        partial_detail = (
            f"{failed_cats}/{len(categories)} 个分类请求失败: " + ", ".join(failed_cat_reasons[:5])
            if failed_cats > 0
            else ""
        )
        return self.make_result(
            status=status,
            offers=offers,
            is_complete_snapshot=(failed_cats == 0),
            method="json_api",
            used_proxy=cat_resp.used_proxy,
            http_status=cat_resp.status_code,
            blocker_type="partial_category_fetch" if failed_cats > 0 else "",
            blocker_detail=partial_detail,
            data_quality_notes=(
                f"成功抓取 {len(categories)} 个分类、去重后 {len(offers)} 条商品（"
                + ("已按目录列表字段快速采数，跳过详情页并发请求" if skip_detail else "已用 commodityDetail 校验真实标价与预定状态")
                + "）"
                + (f"（{failed_cats} 个分类请求失败）" if failed_cats else "（完整快照）")
            ),
            fetched_at=now,
        )
