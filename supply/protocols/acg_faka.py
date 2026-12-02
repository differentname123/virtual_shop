# -*- coding: utf-8 -*-
"""ACG-Faka 通用免登 JSON 接口驱动（适用于 zhanghao66 / onlyai / dalooai 等同系站点）。"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional

from supply.base import BaseSourceAdapter, clean_text, html_to_markdown, utc_now_iso
from supply.http_client import SupplyHttpClient
from supply.schema import FetchStatus, SourceFetchResult, SourceMeta, SupplyOffer


def infer_acg_category(title: str, raw_cat: str) -> str:
    """将 ACG-Faka 原始类目/标题映射到标准分类。"""
    text = f"{raw_cat} {title}".lower()
    if any(k in text for k in ("gpt", "claude", "gemini", "grok", "cursor", "poe", "midjourney", "perplexity")) or re.search(
        r"(?<![a-z])ai(?![a-z])", text
    ):
        if re.search(r"(?<![a-z])(api|key)(?![a-z])", text) or "额度" in text:
            return "ai_api"
        return "ai_subscription"
    if any(k in text for k in ("netflix", "奈飞", "spotify", "youtube", "disney", "hbo", "capcut", "剪映")):
        return "streaming_shared"
    if any(k in text for k in ("google", "apple", "gmail", "twitter", "facebook", "telegram", "discord", "账号", "邮箱")):
        return "account_goods"
    return "digital_goods"


class AcgFakaAdapter(BaseSourceAdapter):
    """通用 ACG-Faka `/user/api/index/data` + `/user/api/index/commodity` 采集适配器。"""

    def __init__(
        self,
        meta: SourceMeta,
        *,
        base_url: str,
        category_mapper: Optional[Callable[[str, str], str]] = None,
    ) -> None:
        self.meta = meta
        self.base_url = base_url.rstrip("/")
        self._category_mapper = category_mapper or infer_acg_category

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        cat_url = f"{self.base_url}/user/api/index/data"
        cat_resp = client.get(cat_url, use_proxy=self.meta.requires_proxy, auto_proxy_fallback=True)
        if not cat_resp.ok:
            return self.result_from_http_failure(cat_resp, method="json_api")

        try:
            cat_payload = cat_resp.text
            import json
            cat_json = json.loads(cat_payload)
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

        # 按 commodity_id 去重（如“今日推荐”类目会与具体品类重合）
        by_id: dict[str, dict[str, Any]] = {}
        failed_cats = 0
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
                continue
            try:
                comm_json = json.loads(comm_resp.text)
            except Exception:
                failed_cats += 1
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
                    # 用非“今日推荐/热销”的真实分类名覆盖临时展示分类
                    if not existing.get("category") and isinstance(item.get("category"), dict):
                        existing["category"] = item["category"]

        # 并发拉取各商品详情接口 /user/api/index/commodityDetail?commodityId=<id> 保留完整富文本说明、卡密格式与注意条款
        detail_map: dict[str, str] = {}
        target_ids = [
            item_id
            for item_id, item in by_id.items()
            if clean_text(item.get("name"))
            and "测试商品" not in clean_text(item.get("name"))
            and "测试预定" not in clean_text(item.get("name"))
        ]
        detail_url = f"{self.base_url}/user/api/index/commodityDetail"

        def _fetch_detail(item_id: str) -> tuple[str, str]:
            c = SupplyHttpClient(timeout=10.0, max_retries=1) if isinstance(client, SupplyHttpClient) else None
            active_c = c if c is not None else client
            try:
                dr = active_c.get(
                    detail_url,
                    params={"commodityId": item_id},
                    use_proxy=cat_resp.used_proxy,
                )
                if not dr.ok:
                    return (item_id, "")
                djson = json.loads(dr.text)
                ddata = djson.get("data") if isinstance(djson, dict) else None
                if not isinstance(ddata, dict):
                    return (item_id, "")
                sections: list[str] = []
                desc_md = html_to_markdown(str(ddata.get("description") or ""), base_url=self.base_url)
                if desc_md:
                    sections.append(desc_md)
                for extra_key, extra_title in (("leave_message", "下单留言要求"), ("delivery_message", "发货提示")):
                    val = clean_text(ddata.get(extra_key))
                    if val:
                        sections.append(f"#### {extra_title}\n{val}")
                return (item_id, "\n\n".join(sections))
            except Exception:
                return (item_id, "")
            finally:
                if c is not None:
                    c.close()

        if target_ids:
            if isinstance(client, SupplyHttpClient):
                with ThreadPoolExecutor(max_workers=6) as pool:
                    for tid, d_md in pool.map(_fetch_detail, target_ids):
                        if d_md:
                            detail_map[tid] = d_md
            else:
                for tid in target_ids:
                    _, d_md = _fetch_detail(tid)
                    if d_md:
                        detail_map[tid] = d_md

        offers: list[SupplyOffer] = []
        for item_id, item in by_id.items():
            title = clean_text(item.get("name"))
            if not title or "测试商品" in title or "测试预定" in title:
                continue
            cat_obj = item.get("category") if isinstance(item.get("category"), dict) else {}
            raw_cat = clean_text(cat_obj.get("name")) or (item["_matched_cats"][0] if item["_matched_cats"] else "")
            price_val = None
            raw_price = item.get("price")
            if raw_price is not None:
                try:
                    price_val = float(raw_price)
                except (TypeError, ValueError):
                    price_val = None

            stock_state = item.get("stock_state")
            stock_text = clean_text(item.get("stock"))
            in_stock: Optional[bool] = None
            stock_count: Optional[int] = None
            if stock_state is not None:
                try:
                    in_stock = int(stock_state) > 0
                except (TypeError, ValueError):
                    pass
            if stock_text.isdigit():
                stock_count = int(stock_text)
                in_stock = stock_count > 0
            elif any(w in stock_text for w in ("缺货", "售罄", "无货")):
                in_stock = False
            elif any(w in stock_text for w in ("充足", "非常多", "现货", "有货")):
                in_stock = True

            delivery_way = item.get("delivery_way")
            delivery_mode = "auto_card" if delivery_way == 0 else ("manual" if delivery_way == 1 else "")

            tags = list(item.get("tags_list") or []) if isinstance(item.get("tags_list"), list) else []
            for mc in item.get("_matched_cats", []):
                if mc and mc not in tags:
                    tags.append(mc)

            offers.append(
                self.make_offer(
                    external_id=item_id,
                    title=title,
                    fetched_at=now,
                    summary=f"分类: {raw_cat} | 库存: {stock_text or '未知'} | 已售: {item.get('order_sold', '-')}",
                    raw_category=raw_cat,
                    category=self._category_mapper(title, raw_cat),
                    price=price_val,
                    price_text=f"¥{price_val:g}" if price_val is not None else "",
                    currency="CNY" if price_val is not None else "",
                    in_stock=in_stock,
                    stock_count=stock_count,
                    delivery_mode=delivery_mode,
                    url=f"{self.base_url}/#/?commodityId={item_id}",
                    cover=str(item.get("cover") or ""),
                    detail_markdown=detail_map.get(item_id, ""),
                    tags=tags,
                    specs={
                        "category_id": item.get("category_id"),
                        "order_sold": item.get("order_sold"),
                        "stock_label": stock_text,
                        "allow_distribution": bool(item.get("allow_distribution")),
                    },
                )
            )

        status = FetchStatus.OK if failed_cats == 0 else FetchStatus.PARTIAL
        return self.make_result(
            status=status,
            offers=offers,
            is_complete_snapshot=(failed_cats == 0),
            method="json_api",
            used_proxy=cat_resp.used_proxy,
            http_status=cat_resp.status_code,
            data_quality_notes=(
                f"成功抓取 {len(categories)} 个分类、去重后 {len(offers)} 条商品"
                + (f"（{failed_cats} 个分类请求失败）" if failed_cats else "（完整快照）")
            ),
            fetched_at=now,
        )
