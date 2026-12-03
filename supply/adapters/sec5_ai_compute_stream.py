# -*- coding: utf-8 -*-
"""分区 5：AI 工具/SaaS、AI 中转 API、算力云与海外流媒体合租适配器。"""
from __future__ import annotations

import json
import re
from typing import Any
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
from supply.protocols.html_catalog import PricingPageAdapter, extract_nuxt_data, resolve_nuxt_ref
from supply.registry import AdapterRegistry
from supply.schema import FetchStatus, SourceFetchResult, SourceMeta, SupplyOffer

_SECTION = 5
_SECTION_NAME = "AI 工具、AI 中转、算力云与海外流媒体合租"


class VastAiAdapter(BaseSourceAdapter):
    """Vast.ai GPU 算力市场：拉取公开实时机器报价 JSON (`GET /api/v0/bundles/`)。"""

    meta = SourceMeta(
        source_id="vast_ai",
        display_name="Vast.ai GPU 算力市场 (vast.ai)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://vast.ai",
        monetization_mode="cps_affiliate",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="被推荐人消费 3% 现金返佣；公开 /api/v0/bundles/ 实时返回 GPU 型号、显存、每小时美元价格。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://console.vast.ai/api/v0/bundles/", use_proxy=True)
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
                blocker_detail=f"Vast.ai bundles JSON 解析失败: {exc}",
            )

        raw_offers = payload.get("offers") or []
        by_gpu: dict[str, dict[str, Any]] = {}
        for row in raw_offers:
            if not isinstance(row, dict):
                continue
            gpu_name = clean_text(row.get("gpu_name") or "")
            num_gpus = row.get("num_gpus") or 1
            dph = row.get("dph_total")
            if not gpu_name or dph is None:
                continue
            try:
                price_hr = float(dph)
            except (TypeError, ValueError):
                continue
            key = f"{num_gpus}x {gpu_name}"
            cur = by_gpu.get(key)
            geo = clean_text(row.get("geolocation") or "")
            if cur is None:
                by_gpu[key] = {
                    "min_price": price_hr,
                    "max_price": price_hr,
                    "count": 1,
                    "gpu_ram": row.get("gpu_ram"),
                    "geos": [geo] if geo else [],
                    "cpu_cores": row.get("cpu_cores"),
                    "cpu_ram": row.get("cpu_ram"),
                    "disk_space": row.get("disk_space"),
                    "cuda": row.get("cuda_max_good"),
                    "inet_down": row.get("inet_down"),
                    "inet_up": row.get("inet_up"),
                }
            else:
                cur["count"] += 1
                cur["min_price"] = min(cur["min_price"], price_hr)
                cur["max_price"] = max(cur["max_price"], price_hr)
                if geo and geo not in cur["geos"] and len(cur["geos"]) < 8:
                    cur["geos"].append(geo)

        offers: list[SupplyOffer] = []
        for gpu_key, agg in sorted(by_gpu.items()):
            p_min = round(agg["min_price"], 4)
            p_max = round(agg["max_price"], 4)
            vram_gb = round(float(agg["gpu_ram"]) / 1024, 1) if agg.get("gpu_ram") else None
            cpu_ram_gb = round(float(agg["cpu_ram"]) / 1024, 1) if agg.get("cpu_ram") else None
            detail_md = format_kv_markdown(
                "GPU 算力节点详情",
                [
                    ("GPU 规格", gpu_key),
                    ("单卡/总显存", f"{vram_gb} GB" if vram_gb else ""),
                    ("实时在线机器", f"{agg['count']} 台"),
                    ("价格区间", f"${p_min:g}/hr ~ ${p_max:g}/hr" if p_max > p_min else f"${p_min:g}/hr"),
                    ("代表节点地区", agg.get("geos")),
                    ("代表 CPU 核心 / 内存", f"{agg.get('cpu_cores') or '-'} 核 / {cpu_ram_gb or '-'} GB" if agg.get("cpu_cores") or cpu_ram_gb else ""),
                    ("代表磁盘 / CUDA", f"{round(float(agg['disk_space']), 1)} GB / CUDA {agg.get('cuda') or '-'}" if agg.get("disk_space") else ""),
                    ("代表下行 / 上行带宽", f"{agg.get('inet_down') or '-'} / {agg.get('inet_up') or '-'} Mbps" if agg.get("inet_down") else ""),
                ],
            )
            offers.append(
                self.make_offer(
                    external_id=stable_id("vast", gpu_key),
                    title=f"Vast.ai {gpu_key}",
                    fetched_at=now,
                    summary=(
                        f"在线机器 {agg['count']} 台 | 显存 {vram_gb or '-'} GB | "
                        f"起价 ${p_min:g}/hr（最高 ${p_max:g}/hr）"
                    ),
                    raw_category="GPU 算力租用",
                    category="gpu_compute",
                    price=p_min,
                    price_max=p_max if p_max > p_min else None,
                    price_text=f"${p_min:g}/hr",
                    currency="USD",
                    billing_cycle="hourly",
                    in_stock=True,
                    stock_count=agg["count"],
                    delivery_mode="cps_redirect",
                    url="https://cloud.vast.ai/",
                    detail_markdown=detail_md,
                    specs={
                        "gpu_spec": gpu_key,
                        "gpu_vram_gb": vram_gb,
                        "available_hosts": agg["count"],
                    },
                )
            )

        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=True,
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"从 {len(raw_offers)} 条实时算力节点聚合为 {len(offers)} 种 GPU 规格报价",
            fetched_at=now,
        )


class RunPodAdapter(BaseSourceAdapter):
    """RunPod GPU 云：通过官方 GraphQL `gpuTypes` 拉取有效 GPU 型号与社区/安全云小时价（剔除 unknown 占位）。"""

    meta = SourceMeta(
        source_id="runpod",
        display_name="RunPod GPU 云 (runpod.io)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://www.runpod.io",
        monetization_mode="radar_reference",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="普通推荐仅返平台 Credits（不可提现），但官方 GraphQL 实时公开全量 GPU 小时价适合做算力比价表。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.post(
            "https://api.runpod.io/graphql",
            use_proxy=True,
            headers={"Content-Type": "application/json"},
            json_body={"query": "{ gpuTypes { id displayName memoryInGb communityPrice securePrice } }"},
        )
        if not resp.ok:
            return self.result_from_http_failure(resp, method="json_api")
        try:
            payload = json.loads(resp.text)
            gpu_types = (payload.get("data") or {}).get("gpuTypes") or []
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"RunPod GraphQL 解析失败: {exc}",
            )

        offers: list[SupplyOffer] = []
        for g in gpu_types:
            if not isinstance(g, dict) or not g.get("id"):
                continue
            gid = str(g["id"]).strip()
            name = clean_text(g.get("displayName") or gid)
            mem_gb = g.get("memoryInGb") or 0
            # 过滤官方 GraphQL 自带的 unknown (0GB) 占位条目
            if gid.lower() == "unknown" or name.lower() == "unknown" or mem_gb <= 0:
                continue
            comm_p = g.get("communityPrice")
            sec_p = g.get("securePrice")
            prices = [float(p) for p in (comm_p, sec_p) if p is not None and float(p) > 0]
            if not prices:
                continue
            p_min = min(prices)
            p_max = max(prices) if max(prices) > p_min else None
            detail_md = format_kv_markdown(
                "RunPod GPU 算力规格",
                [
                    ("GPU 型号", f"{name} ({gid})"),
                    ("显存容量", f"{mem_gb} GB"),
                    ("Community Cloud 小时价", f"${comm_p}/hr" if comm_p else ""),
                    ("Secure Cloud 小时价", f"${sec_p}/hr" if sec_p else ""),
                ],
            )
            offers.append(
                self.make_offer(
                    external_id=stable_id("runpod", gid),
                    title=f"RunPod {name} ({mem_gb}GB)",
                    fetched_at=now,
                    summary=f"Community Cloud: ${comm_p}/hr | Secure Cloud: ${sec_p}/hr",
                    raw_category="GPU 算力云",
                    category="gpu_compute",
                    price=p_min,
                    price_max=p_max,
                    price_text=f"${p_min:g}/hr",
                    currency="USD",
                    billing_cycle="hourly",
                    in_stock=True,
                    url="https://www.runpod.io/pricing",
                    detail_markdown=detail_md,
                    specs={
                        "gpu_id": gid,
                        "memory_gb": mem_gb,
                        "community_price": comm_p,
                        "secure_price": sec_p,
                    },
                )
            )
        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=True,
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"通过 RunPod GraphQL 获取 {len(offers)} 款有效 GPU 型号实时小时价",
            fetched_at=now,
        )


class CivitaiAdapter(BaseSourceAdapter):
    """Civitai 开源模型库（免费开源模型为主，已标记 commodity_excluded 默认跳过）。"""

    meta = SourceMeta(
        source_id="civitai",
        display_name="Civitai 模型社区 (civitai.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://civitai.com",
        monetization_mode="tool_backend",
        compliance_zone="compliant",
        default_enabled=False,
        value_tier="commodity_excluded",
        exclusion_reason="公开 REST API 仅返回无价免费开源权重元数据，无直接价差竞争力",
        requires_proxy=True,
        notes="国内直连常 404/阻断，须走境外代理。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get(
            "https://civitai.com/api/v1/models",
            params={"limit": 30, "sort": "Most Downloaded"},
            use_proxy=True,
        )
        if not resp.ok:
            return self.result_from_http_failure(resp, method="json_api")
        return self.make_result(
            status=FetchStatus.NO_PUBLIC_CATALOG,
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            blocker_type="unpriced_open_models",
            blocker_detail="Civitai /api/v1/models 仅包含开源模型元数据，无付费商品定价",
            fetched_at=now,
        )


class SiliconFlowAdapter(BaseSourceAdapter):
    """硅基流动（siliconflow.cn）：抓取官网公开模型定价页 `/pricing`。"""

    meta = SourceMeta(
        source_id="siliconflow",
        display_name="硅基流动 (siliconflow.cn)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://siliconflow.cn/pricing",
        monetization_mode="tool_backend",
        compliance_zone="compliant",
        notes="官网 /pricing 公开大模型每百万 Tokens 人民币定价；普通个人返佣主要抵扣站内额度。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://siliconflow.cn/pricing", auto_proxy_fallback=True)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="html_parse")

        soup = parse_html_soup(resp.text)
        offers: list[SupplyOffer] = []
        seen: set[str] = set()
        for row in soup.select("div.grid"):
            a = row.select_one("a[href*='siliconflow.cn/models']")
            if not a:
                continue
            txt = clean_text(row.get_text(" "))
            if "¥" not in txt and "免费" not in txt and "Free" not in txt:
                continue
            model_url = str(a.get("href") or "https://siliconflow.cn/pricing")
            model_name = clean_text(a.get_text(" ") or txt.split(" ")[0])
            if not model_name or model_name in seen:
                continue
            seen.add(model_name)
            prices = re.findall(r"¥\s*([0-9]+(?:\.[0-9]+)?)", txt)
            p_min = float(prices[0]) if prices else (0.0 if "免费" in txt else None)
            p_max = float(prices[-1]) if len(prices) >= 2 and float(prices[-1]) > (p_min or 0.0) else None
            offers.append(
                self.make_offer(
                    external_id=stable_id("sf", model_name),
                    title=model_name,
                    fetched_at=now,
                    summary=clean_text(txt, max_len=240),
                    raw_category="大模型推理API",
                    category="ai_api",
                    price=p_min,
                    price_max=p_max,
                    price_text=f"¥{p_min:g}/百万tokens" if p_min is not None else "",
                    currency="CNY" if p_min is not None else "",
                    in_stock=True,
                    delivery_mode="api_call",
                    url=model_url,
                    detail_markdown=html_to_markdown(str(row), base_url="https://siliconflow.cn/pricing"),
                )
            )
        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="html_parse",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="selector_miss",
                blocker_detail="未能从 siliconflow.cn/pricing 提取到模型价格行",
            )
        return self.make_result(
            status=FetchStatus.OK,
            offers=offers,
            is_complete_snapshot=True,
            method="html_parse",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"从硅基流动公开定价页解析 {len(offers)} 个模型单价",
            fetched_at=now,
        )


class GoingBusAdapter(BaseSourceAdapter):
    """环球巴士（cn.goingbus.com）：直调 `/best/seller` 与 `/api/product/platforms?category_id=...` 全量目录。"""

    meta = SourceMeta(
        source_id="goingbus",
        display_name="环球巴士 (goingbus.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://cn.goingbus.com",
        monetization_mode="cps_affiliate",
        compliance_zone="isolated_grey",
        notes="海外流媒体与 AI 合租（5%~20% CPS）；须与国内实名资产物理隔离。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://cn.goingbus.com/api/product/platforms/best/seller", auto_proxy_fallback=True)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="json_api")
        try:
            best_rows = json.loads(resp.text).get("data") or []
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"goingbus JSON 解析失败: {exc}",
            )

        rows_by_id: dict[str, dict[str, Any]] = {}

        def _ingest_rows(raw_rows: Any, cat_hint: Optional[int] = None) -> list[int]:
            found_extra_cats: list[int] = []
            if not isinstance(raw_rows, list):
                return found_extra_cats
            for row in raw_rows:
                if not isinstance(row, dict) or not row.get("name"):
                    continue
                pid = str(row.get("id") or stable_id(row["name"]))
                if pid not in rows_by_id:
                    entry = dict(row)
                    if cat_hint is not None and not entry.get("category_id"):
                        entry["category_id"] = cat_hint
                    rows_by_id[pid] = entry
                for ec in row.get("extra_category_ids") or []:
                    try:
                        ec_i = int(ec)
                        if ec_i > 0:
                            found_extra_cats.append(ec_i)
                    except (TypeError, ValueError):
                        pass
            return found_extra_cats

        pending_cats: list[int] = [1, 2, 3, 4, 5]
        for ec_i in _ingest_rows(best_rows):
            if ec_i not in pending_cats:
                pending_cats.append(ec_i)

        scanned_cats: set[int] = set()
        cat_ok_count = 0
        failed_cat_reqs = 0
        # 有界上限：最多扫描 20 个分类防止未知扩展 ID 无限循环
        while pending_cats and len(scanned_cats) < 20:
            cid = pending_cats.pop(0)
            if cid in scanned_cats:
                continue
            scanned_cats.add(cid)
            cr = client.get(
                "https://cn.goingbus.com/api/product/platforms",
                params={"category_id": cid},
                use_proxy=resp.used_proxy,
            )
            if not cr.ok:
                if cr.error or cr.status_code >= 500 or (cr.challenge and cr.challenge.blocked):
                    failed_cat_reqs += 1
                continue
            try:
                c_rows = json.loads(cr.text).get("data") or []
            except Exception:
                failed_cat_reqs += 1
                continue
            cat_ok_count += 1
            for ec_i in _ingest_rows(c_rows, cat_hint=cid):
                if ec_i not in scanned_cats and ec_i not in pending_cats:
                    pending_cats.append(ec_i)

        offers: list[SupplyOffer] = []
        for pid, row in rows_by_id.items():
            name = clean_text(row.get("name"))
            price_raw = row.get("price")
            try:
                pv = float(price_raw) if price_raw is not None else None
            except (TypeError, ValueError):
                pv = None
            if pv is None or pv <= 0:
                continue
            name_low = name.lower()
            cat = (
                "ai_subscription"
                if any(k in name_low for k in ("gpt", "claude", "gemini", "midjourney", "perplexity"))
                or re.search(r"(?<![a-z])ai(?![a-z])", name_low)
                else "streaming_shared"
            )
            raw_tags = [clean_text(t) for t in (row.get("tags") or []) if clean_text(t)] if isinstance(row.get("tags"), list) else []
            aliases = [clean_text(a) for a in (row.get("aliases") or []) if clean_text(a)] if isinstance(row.get("aliases"), list) else []
            help_link = str(row.get("help_link") or "").strip()

            gb_sections: list[str] = []
            desc = clean_text(row.get("description") or "")
            if desc:
                gb_sections.append(desc)
            if clean_text(row.get("pre_sale_tip")):
                gb_sections.append(f"#### 售前须知\n{clean_text(row.get('pre_sale_tip'))}")
            if clean_text(row.get("after_sale_tip")):
                gb_sections.append(f"#### 售后说明\n{clean_text(row.get('after_sale_tip'))}")
            gb_kv = format_kv_markdown(
                "拼车与销售参数",
                [
                    ("支持退款", row.get("allow_refund") if "allow_refund" in row else None),
                    ("座位/成团显示", row.get("seat_display")),
                    ("团购规则", row.get("group_display")),
                    ("累计订单数", row.get("order_count")),
                    ("标签", raw_tags),
                    ("别名", aliases),
                    ("帮助教程", help_link),
                    ("备注", row.get("remark")),
                ],
            )
            if gb_kv:
                gb_sections.append(gb_kv)
            offers.append(
                self.make_offer(
                    external_id=pid,
                    title=f"环球巴士 - {name}",
                    fetched_at=now,
                    summary=clean_text(desc or "环球巴士合租/订阅车位", max_len=240),
                    raw_category="流媒体与AI合租",
                    category=cat,
                    price=pv,
                    price_text=f"¥{pv:g}",
                    currency="CNY",
                    billing_cycle=clean_text(row.get("duration_display") or row.get("price_duration") or ""),
                    in_stock=True,
                    delivery_mode="cps_redirect",
                    url="https://cn.goingbus.com/",
                    detail_markdown="\n\n".join(gb_sections),
                    tags=raw_tags[:8],
                    specs={
                        "category_id": row.get("category_id"),
                        "extra_category_ids": row.get("extra_category_ids"),
                        "price_duration": row.get("price_duration"),
                        "is_hot": bool(row.get("is_hot")),
                        "aliases": aliases,
                        "help_link": help_link,
                        "order_count": row.get("order_count"),
                        "seat_display": row.get("seat_display"),
                        "group_display": row.get("group_display"),
                    },
                    source_updated_at=str(row.get("updated_time") or ""),
                )
            )
        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=(failed_cat_reqs == 0 and cat_ok_count > 0),
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=(
                f"通过环球巴士 /best/seller + {cat_ok_count} 个分类接口获取 {len(offers)} 条实时合租报价"
            ),
            fetched_at=now,
        )


class NfVideoAdapter(BaseSourceAdapter):
    """银河录像局（nf.video）：直调公开商品 JSON `/8081/api/applets/goods/get/homePage`（价格单位：分 -> 除以 100 转人民币元）。"""

    meta = SourceMeta(
        source_id="nf_video",
        display_name="银河录像局 (nf.video)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://nf.video",
        monetization_mode="cps_affiliate",
        compliance_zone="isolated_grey",
        notes="流媒体与 AI 合租（5%~20% CPS）；须与国内实名资产物理隔离。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        seen: dict[str, SupplyOffer] = {}
        last_resp: HttpResponse | None = None

        for ep in (
            "https://nf.video/8081/api/applets/goods/get/homePage",
            "https://nf.video/8081/api/applets/goods/get/categoryGoods",
        ):
            # 显式声明 Accept: application/json，避免 Spring Boot 因默认 XML q值更高而返回 <Result> XML
            resp = client.get(ep, auto_proxy_fallback=True, headers={"Accept": "application/json"})
            if last_resp is None:
                last_resp = resp
            if not resp.ok:
                if ep.endswith("homePage"):
                    return self.result_from_http_failure(resp, method="json_api")
                continue
            try:
                rows = json.loads(resp.text).get("data") or []
            except Exception:
                continue
            for item in rows:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                gid = str(item["id"])
                if gid in seen:
                    continue
                title = clean_text(item.get("title") or item.get("goodsName") or "")
                if not title:
                    continue
                # 跳过实物硬件周边（如路由器、无线充）及价格为 0 的企业询价占位
                if any(k in title for k in ("无线充", "路由器", "企业采购")):
                    continue
                raw_cents = item.get("price")
                try:
                    cents = float(raw_cents) if raw_cents is not None else 0.0
                except (TypeError, ValueError):
                    cents = 0.0
                if cents <= 0:
                    continue
                # 经实测验证：nf.video 接口 price 字段以人民币“分”为单位（如 2900 -> ¥29.00, 9900 -> ¥99.00）
                price_cny = round(cents / 100.0, 2)
                months = item.get("months")
                raw_tags = item.get("tags")
                tags: list[str] = []
                if isinstance(raw_tags, str) and raw_tags.startswith("["):
                    try:
                        tags = [str(t) for t in json.loads(raw_tags)]
                    except Exception:
                        pass
                elif isinstance(raw_tags, list):
                    tags = [str(t) for t in raw_tags]
                title_low = title.lower()
                if re.search(r"(?<![a-z])api(?![a-z])", title_low):
                    cat = "ai_api"
                elif any(k in title_low for k in ("gpt", "claude", "gemini", "midjourney", "cursor", "grok", "poe")) or re.search(
                    r"(?<![a-z])ai(?![a-z])", title_low
                ):
                    cat = "ai_subscription"
                elif "账号" in title:
                    cat = "account_goods"
                else:
                    cat = "streaming_shared"
                pay_desc = clean_text(item.get("payDesc") or "")
                buy_desc = clean_text(item.get("buyDesc") or "")
                og_desc = clean_text(item.get("ogDescription") or "")
                notify_msg = clean_text(item.get("notifyMsg") or "")
                detail_route = clean_text(item.get("detailRoute") or "").strip("/")
                offer_url = f"https://nf.video/product/{detail_route}/" if detail_route else "https://nf.video/"

                nf_sections: list[str] = []
                if og_desc:
                    nf_sections.append(og_desc)
                if notify_msg:
                    nf_sections.append(f"> {notify_msg}")
                raw_mobile_tags = item.get("mobileTags")
                if isinstance(raw_mobile_tags, str) and raw_mobile_tags.startswith("["):
                    try:
                        mtags = json.loads(raw_mobile_tags)
                        pairs = [
                            (str(mt.get("tit2") or ""), str(mt.get("tit1") or ""))
                            for mt in mtags
                            if isinstance(mt, dict) and mt.get("tit2") and mt.get("tit1")
                        ]
                        m_kv = format_kv_markdown("服务规格亮点", pairs)
                        if m_kv:
                            nf_sections.append(m_kv)
                    except Exception:
                        pass
                if pay_desc or buy_desc:
                    tips_lines = ["#### 购买须知与售后说明"]
                    if pay_desc:
                        tips_lines.append(pay_desc)
                    if buy_desc and buy_desc != pay_desc:
                        tips_lines.append(buy_desc)
                    nf_sections.append("\n\n".join(tips_lines))
                detail_html_md = html_to_markdown(str(item.get("detail") or ""), base_url="https://nf.video")
                if detail_html_md:
                    nf_sections.append(f"#### 商品详情与说明\n{detail_html_md}")

                seen[gid] = self.make_offer(
                    external_id=gid,
                    title=f"银河录像局 - {title}",
                    fetched_at=now,
                    summary=f"{'周期 ' + str(months) + '个月 | ' if months and int(months) < 120 else ''}已售 {item.get('sold', '-')} | {pay_desc}".strip(" |"),
                    raw_category="AI与流媒体合租",
                    category=cat,
                    price=price_cny,
                    price_text=f"¥{price_cny:g}",
                    currency="CNY",
                    billing_cycle=f"{months}m" if months and 0 < int(months) < 120 else "",
                    in_stock=True,
                    delivery_mode="cps_redirect",
                    url=offer_url,
                    cover=str(item.get("img") or item.get("logo") or ""),
                    warranty="",
                    detail_markdown="\n\n".join(nf_sections),
                    tags=tags[:8],
                    specs={
                        "months": months,
                        "sold": item.get("sold"),
                        "raw_price_cents": cents,
                        "detail_route": detail_route,
                        "header_tag": clean_text(item.get("headerTag") or ""),
                        "og_title": clean_text(item.get("ogTitle") or ""),
                        "notify_msg": notify_msg,
                        "is_gift": bool(item.get("isGift") or item.get("isGptGift")),
                    },
                )

        offers = list(seen.values())
        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=True,
            method="json_api",
            used_proxy=last_resp.used_proxy if last_resp else False,
            http_status=last_resp.status_code if last_resp else None,
            data_quality_notes=f"通过 nf.video 公开商品 API 获取 {len(offers)} 个虚拟商品 SKU（价格已按分->元折算）",
            fetched_at=now,
        )


def _parse_heygen_pricing(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    soup = parse_html_soup(resp.text)
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for card in soup.select("div[class*='rounded-[32px]'], [class*='pricing-card'], section"):
        txt = clean_text(card.get_text(" "))
        if len(txt) < 15 or len(txt) > 650:
            continue
        m = re.search(r"(Creator|Pro|Team|Enterprise|Business)\s+.*?\$\s*([0-9]+(?:\.[0-9]+)?)\s*/\s*mo", txt, re.I)
        if not m:
            continue
        plan = m.group(1).title()
        pv = float(m.group(2))
        if plan in seen:
            continue
        seen.add(plan)
        offers.append(
            adapter.make_offer(
                external_id=stable_id("heygen", plan),
                title=f"HeyGen - {plan}",
                fetched_at=now,
                summary=clean_text(txt, max_len=240),
                raw_category="AI 视频订阅",
                category="ai_subscription",
                price=pv,
                price_text=f"${pv:g}/mo",
                currency="USD",
                billing_cycle="monthly",
                in_stock=True,
                delivery_mode="cps_redirect",
                url="https://www.heygen.com/pricing",
                detail_markdown=html_to_markdown(str(card), base_url="https://www.heygen.com/pricing"),
            )
        )
    return offers


def _parse_dify_pricing(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    soup = parse_html_soup(resp.text)
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for node in soup.select("div, section, article"):
        txt = clean_text(node.get_text(" "))
        if len(txt) < 10 or len(txt) > 360:
            continue
        m = re.search(r"\$\s*([0-9]+(?:\.[0-9]+)?)\s*(?:per\s+(?:workspace\s*/\s*)?(?:month|year)|/\s*(?:mo|yr))", txt, re.I)
        if not m:
            continue
        heading = node.find(["h2", "h3", "h4"])
        title = clean_text(heading.get_text(" ") if heading else "")
        if not title or len(title) > 35:
            continue
        pv = float(m.group(1))
        if pv <= 0 or title in seen:
            continue
        seen.add(title)
        offers.append(
            adapter.make_offer(
                external_id=stable_id("dify", title),
                title=f"Dify - {title}",
                fetched_at=now,
                summary=clean_text(txt, max_len=220),
                raw_category="AI 应用平台",
                category="ai_api",
                price=pv,
                price_text=f"${pv:g}",
                currency="USD",
                billing_cycle="yearly" if "year" in txt.lower() else "monthly",
                in_stock=True,
                url="https://dify.ai/pricing",
                detail_markdown=html_to_markdown(str(node), base_url="https://dify.ai/pricing"),
            )
        )
    return offers


def _fetch_openai_compat_models(adapter: BaseSourceAdapter, client: SupplyHttpClient, config: dict[str, Any], endpoint: str) -> SourceFetchResult:
    now = utc_now_iso()
    api_key = str(config.get("api_key") or "").strip()
    resp = client.get(
        endpoint,
        use_proxy=adapter.meta.requires_proxy,
        headers={"Authorization": f"Bearer {api_key}"},
    )
    if not resp.ok:
        return adapter.result_from_http_failure(resp, method="json_api")
    try:
        models = json.loads(resp.text).get("data") or []
    except Exception as exc:
        return adapter.make_result(
            status=FetchStatus.ERROR,
            method="json_api",
            http_status=resp.status_code,
            blocker_type="invalid_json",
            blocker_detail=f"/v1/models 解析失败: {exc}",
        )
    offers = [
        adapter.make_offer(
            external_id=str(m.get("id")),
            title=str(m.get("id")),
            fetched_at=now,
            summary=f"Owned by: {m.get('owned_by', '-')}",
            raw_category="AI API 模型",
            category="ai_api",
            in_stock=True,
            delivery_mode="api_call",
            url=adapter.meta.homepage,
        )
        for m in models
        if isinstance(m, dict) and m.get("id")
    ]
    return adapter.make_result(
        status=FetchStatus.OK,
        offers=offers,
        is_complete_snapshot=True,
        method="json_api",
        used_proxy=resp.used_proxy,
        http_status=resp.status_code,
        data_quality_notes=f"通过 /v1/models 拉取 {len(offers)} 个可用模型",
        fetched_at=now,
    )


class OpenRouterAdapter(BaseSourceAdapter):
    """OpenRouter：通过免登 `/api/v1/models` 纯 JSON 接口拉取全球主流 LLM 公开标价基准。"""

    meta = SourceMeta(
        source_id="openrouter",
        display_name="OpenRouter (openrouter.ai)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://openrouter.ai/models",
        monetization_mode="tool_backend",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="全球最大 LLM 路由聚合，/api/v1/models 公开全量模型按百万 Token 美元官方计价基准，兼容 OpenAI API。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://openrouter.ai/api/v1/models", use_proxy=True, timeout=20.0)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="json_api")
        try:
            models = json.loads(resp.text).get("data") or []
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"OpenRouter /api/v1/models 解析失败: {exc}",
            )

        priority_prefixes = ("openai/", "anthropic/", "google/", "deepseek/", "x-ai/", "qwen/", "meta-llama/", "mistralai/")
        priced_rows: list[tuple[int, str, dict[str, Any], float, float]] = []
        for m in models:
            if not isinstance(m, dict) or not m.get("id"):
                continue
            mid = str(m["id"]).strip()
            pricing = m.get("pricing") if isinstance(m.get("pricing"), dict) else {}
            try:
                p_in = float(pricing.get("prompt") or 0) * 1_000_000.0
                p_out = float(pricing.get("completion") or 0) * 1_000_000.0
            except (TypeError, ValueError):
                continue
            # 跳过免费测试与负数占位，保留真实计费模型入库参与跨源费率对标
            if p_in <= 0:
                continue
            prio = 0 if mid.startswith(priority_prefixes) else 1
            priced_rows.append((prio, mid, m, round(p_in, 4), round(p_out, 4)))

        priced_rows.sort(key=lambda r: (r[0], r[1]))
        # 完整保留全部有效计费模型（不做任意截断），确保全量模型价格基线无缺失
        offers: list[SupplyOffer] = []
        for _, mid, m, p_in, p_out in priced_rows:
            name = clean_text(m.get("name") or mid)
            ctx = m.get("context_length")
            detail_sections: list[str] = []
            desc = clean_text(m.get("description") or "")
            if desc:
                detail_sections.append(desc)
            kv = format_kv_markdown(
                "OpenRouter 模型与计价基准",
                [
                    ("模型 ID", f"`{mid}`"),
                    ("输入单价", f"${p_in:g} USD / 1M tokens"),
                    ("输出单价", f"${p_out:g} USD / 1M tokens"),
                    ("上下文窗口", ctx),
                    ("OpenAI 兼容接口", "POST https://openrouter.ai/api/v1/chat/completions"),
                ],
            )
            if kv:
                detail_sections.append(kv)
            offers.append(
                self.make_offer(
                    external_id=mid,
                    title=name,
                    fetched_at=now,
                    summary=f"输入 ${p_in:g} / 输出 ${p_out:g} USD 每百万 tokens | 上下文 {ctx or '-'}",
                    raw_category="全球LLM路由API",
                    category="ai_api",
                    price=p_in,
                    price_max=p_out if p_out > p_in else None,
                    price_text=f"${p_in:g}/1M tokens",
                    currency="USD",
                    in_stock=True,
                    delivery_mode="api_call",
                    url=f"https://openrouter.ai/{mid}",
                    detail_markdown="\n\n".join(detail_sections),
                    tags=["openrouter", mid.split("/")[0]],
                    specs={
                        "model_id": mid,
                        "prompt_usd_per_1m": p_in,
                        "completion_usd_per_1m": p_out,
                        "context_length": ctx,
                    },
                )
            )
        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=True,
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"通过 OpenRouter /api/v1/models 完整拉取全部 {len(offers)} 个付费模型官方单价",
            fetched_at=now,
        )


class HappyApiAdapter(BaseSourceAdapter):
    """Happy API（happyapi.org）：直连 `/api/status` 充值系数与 `/api/pricing` 340+ 模型实时费率。"""

    meta = SourceMeta(
        source_id="happyapi",
        display_name="Happy API (happyapi.org)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://happyapi.org",
        monetization_mode="resale_api",
        compliance_zone="isolated_grey",
        notes="站龄 817 天老牌 AI API 中转站，兼容 OpenAI 接口；须小额充测稳定性后再规模调用。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        st_resp = client.get("https://happyapi.org/api/status", auto_proxy_fallback=True)
        if not st_resp.ok:
            return self.result_from_http_failure(st_resp, method="json_api")
        topup_ratio: float = 0.0
        try:
            st_data = (json.loads(st_resp.text) or {}).get("data") or {}
            topup_ratio = float(st_data.get("price") or 0)
        except (TypeError, ValueError, json.JSONDecodeError):
            topup_ratio = 0.0
        if topup_ratio <= 0:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=st_resp.used_proxy,
                http_status=st_resp.status_code,
                blocker_type="missing_topup_ratio",
                blocker_detail="/api/status 未返回有效的充值系数 price",
            )

        pr_resp = client.get("https://happyapi.org/api/pricing", auto_proxy_fallback=True, timeout=20.0)
        if not pr_resp.ok:
            return self.result_from_http_failure(pr_resp, method="json_api")
        try:
            pr_payload = json.loads(pr_resp.text)
            rows = pr_payload.get("data") or []
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=pr_resp.used_proxy,
                http_status=pr_resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"HappyAPI /api/pricing 解析失败: {exc}",
            )

        offers: list[SupplyOffer] = []
        seen: set[str] = set()
        for m in rows:
            if not isinstance(m, dict) or not m.get("model_name"):
                continue
            mname = clean_text(m["model_name"])
            if not mname or mname in seen:
                continue
            seen.add(mname)
            qtype = int(m.get("quota_type") or 0)
            mratio = float(m.get("model_ratio") or 0)
            cratio = float(m.get("completion_ratio") or 1)
            mprice = float(m.get("model_price") or 0)

            if qtype == 0:
                if mratio <= 0:
                    continue
                # One-API / New-API 标准：model_ratio=1 对应 $2 API 额度/1M 输入 Tokens，再乘以人民币充值系数 topup_ratio
                in_cny = round(mratio * 2.0 * topup_ratio, 4)
                out_cny = round(in_cny * cratio, 4)
                price_text = f"¥{in_cny:g}/百万tokens"
                p_max = out_cny if out_cny > in_cny else None
            else:
                if mprice <= 0:
                    continue
                in_cny = round(mprice * topup_ratio, 4)
                out_cny = in_cny
                price_text = f"¥{in_cny:g}/次"
                p_max = None

            if in_cny <= 0:
                continue
            groups = [str(g) for g in (m.get("enable_groups") or []) if str(g).strip()]
            endpoints = [str(e) for e in (m.get("supported_endpoint_types") or []) if str(e).strip()]
            detail_md = "\n\n".join(
                s
                for s in (
                    format_kv_markdown(
                        "HappyAPI 真实折算成本与参数",
                        [
                            ("模型名称", f"`{mname}`"),
                            ("平台充值系数", f"¥{topup_ratio:g} / $1 API 额度"),
                            ("计费模式", "按百万 Token" if qtype == 0 else "按次固定计费"),
                            ("模型倍率 / 补全倍率", f"{mratio:g} / {cratio:g}"),
                            ("真实输入/单次成本", price_text),
                            ("可用分组", groups),
                            ("支持协议", endpoints),
                            ("API 接口基地址", "https://happyapi.org/v1"),
                        ],
                    ),
                    "> **风控与稳定提示**：超低折中转通常包含逆向或特惠池，正式转售或高频调用前请先小额充值实测响应速度与上下文完整性。",
                )
                if s
            )
            offers.append(
                self.make_offer(
                    external_id=mname,
                    title=f"{mname} (HappyAPI)",
                    fetched_at=now,
                    summary=f"真实折算 {price_text} | 充值系数 ¥{topup_ratio:g}/$1 | 分组 {','.join(groups[:3]) or 'default'}",
                    raw_category="AI API 中转",
                    category="ai_api",
                    price=in_cny,
                    price_max=p_max,
                    price_text=price_text,
                    currency="CNY",
                    in_stock=True,
                    delivery_mode="api_call",
                    url="https://happyapi.org/pricing",
                    detail_markdown=detail_md,
                    tags=groups[:4],
                    specs={
                        "model_name": mname,
                        "quota_type": qtype,
                        "model_ratio": mratio,
                        "completion_ratio": cratio,
                        "topup_ratio": topup_ratio,
                    },
                )
            )

        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=True,
            method="json_api",
            used_proxy=pr_resp.used_proxy,
            http_status=pr_resp.status_code,
            data_quality_notes=f"已结合充值系数 ¥{topup_ratio:g}/$1 拉取 HappyAPI {len(offers)} 个模型真实人民币调用价",
            fetched_at=now,
        )


class DeepInfraAdapter(BaseSourceAdapter):
    """DeepInfra：通过免登 `/models/list` 公开 JSON 接口拉取 400+ 开源大模型与多模态按量美元定价。"""

    meta = SourceMeta(
        source_id="deepinfra",
        display_name="DeepInfra (deepinfra.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://deepinfra.com/models",
        monetization_mode="tool_backend",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="全球低价开源大模型（Qwen/DeepSeek/Llama/FLUX/Whisper）推理 API，/models/list 公开全量单价与规格。",
    )

    @staticmethod
    def _fnum(val: Any) -> Optional[float]:
        if val is None or isinstance(val, bool):
            return None
        try:
            f = float(val)
            return f if f > 0 else None
        except (TypeError, ValueError):
            return None

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://api.deepinfra.com/models/list", use_proxy=True, timeout=25.0)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="json_api")
        try:
            models = json.loads(resp.text)
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"DeepInfra /models/list 解析失败: {exc}",
            )
        if not isinstance(models, list):
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="empty_models",
                blocker_detail="DeepInfra /models/list 未返回模型数组",
            )

        offers: list[SupplyOffer] = []
        seen: set[str] = set()
        for m in models:
            if not isinstance(m, dict):
                continue
            mname = clean_text(m.get("model_name"))
            if not mname or mname in seen:
                continue
            pricing = m.get("pricing")
            if not isinstance(pricing, dict):
                continue
            ptype = str(pricing.get("type") or "").strip().lower()
            mtype = clean_text(m.get("type") or "ai_api")

            p_val: Optional[float] = None
            p_max: Optional[float] = None
            p_text = ""
            unit_desc = ""

            if ptype == "tokens":
                p_in = self._fnum(pricing.get("cents_per_input_token"))
                p_out = self._fnum(pricing.get("cents_per_output_token"))
                if p_in is not None:
                    p_val = round(p_in * 10000.0, 6)
                    out_usd = round(p_out * 10000.0, 6) if p_out is not None else None
                    if out_usd is not None and out_usd > p_val:
                        p_max = out_usd
                    p_text = f"${p_val:g}/1M tokens"
                    unit_desc = f"输入 ${p_val:g} / 输出 ${out_usd or '-'} USD 每百万 tokens"
            elif ptype == "input_tokens":
                p_in = self._fnum(pricing.get("cents_per_input_token"))
                if p_in is not None:
                    p_val = round(p_in * 10000.0, 6)
                    p_text = f"${p_val:g}/1M tokens"
                    unit_desc = f"${p_val:g} USD / 1M input tokens"
            elif ptype == "image_units":
                p_img = self._fnum(pricing.get("cents_per_image_unit"))
                if p_img is not None:
                    p_val = round(p_img / 100.0, 6)
                    p_text = f"${p_val:g}/image"
                    unit_desc = f"${p_val:g} USD / 张"
            elif ptype == "output_length":
                p_sec = self._fnum(pricing.get("cents_per_output_sec"))
                if p_sec is not None:
                    p_val = round(p_sec / 100.0, 6)
                    p_text = f"${p_val:g}/sec"
                    unit_desc = f"${p_val:g} USD / 输出秒"
            elif ptype == "input_character_length":
                p_chr = self._fnum(pricing.get("cents_per_input_chars"))
                if p_chr is not None:
                    p_val = round(p_chr * 10000.0, 6)
                    p_text = f"${p_val:g}/1M chars"
                    unit_desc = f"${p_val:g} USD / 百万字符"
            elif ptype == "input_length":
                p_in_sec = self._fnum(pricing.get("cents_per_input_sec"))
                if p_in_sec is not None:
                    p_val = round(p_in_sec * 0.6, 6)
                    p_text = f"${p_val:g}/min"
                    unit_desc = f"${p_val:g} USD / 输入分钟"
            elif ptype == "time":
                p_sec = self._fnum(pricing.get("cents_per_sec"))
                if p_sec is not None:
                    p_val = round(p_sec / 100.0, 6)
                    p_text = f"${p_val:g}/sec"
                    unit_desc = f"${p_val:g} USD / 秒"

            if p_val is None or p_val <= 0:
                continue

            seen.add(mname)
            raw_tags = [clean_text(t) for t in (m.get("tags") or []) if clean_text(t)] if isinstance(m.get("tags"), list) else []
            desc = clean_text(m.get("description") or "")
            max_toks = m.get("max_tokens") or m.get("context_length")
            quant = clean_text(m.get("quantization") or "")
            kv = format_kv_markdown(
                "DeepInfra 模型与官方定价",
                [
                    ("模型 ID", f"`{mname}`"),
                    ("模型类型", mtype),
                    ("计费方式", ptype),
                    ("单价明细", unit_desc),
                    ("上下文/最大 Token", max_toks),
                    ("量化精度", quant),
                    ("完整定价说明", clean_text(pricing.get("full") or pricing.get("short") or "")),
                    ("OpenAI 兼容端点", "POST https://api.deepinfra.com/v1/openai/chat/completions"),
                ],
            )
            detail_md = "\n\n".join(s for s in (desc, kv) if s)
            offers.append(
                self.make_offer(
                    external_id=mname,
                    title=f"{mname} (DeepInfra)",
                    fetched_at=now,
                    summary=f"{mtype} | {unit_desc}" + (f" | {quant}" if quant else ""),
                    raw_category=mtype,
                    category="ai_api",
                    price=p_val,
                    price_max=p_max,
                    price_text=p_text,
                    currency="USD",
                    in_stock=True,
                    delivery_mode="api_call",
                    url=f"https://deepinfra.com/{mname}",
                    detail_markdown=detail_md,
                    tags=["deepinfra", mtype, *raw_tags[:4]],
                    specs={
                        "model_name": mname,
                        "model_type": mtype,
                        "pricing_type": ptype,
                        "max_tokens": max_toks,
                        "quantization": quant,
                        "raw_pricing": {k: v for k, v in pricing.items() if v is not None},
                    },
                )
            )

        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=True,
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"通过 DeepInfra /models/list 完整拉取 {len(offers)} 个付费模型多模态单价",
            fetched_at=now,
        )


class GamsGoAdapter(BaseSourceAdapter):
    """GamsGo（gamsgo.com）：解析首页 `__NUXT_DATA__` 全量 AI 与流媒体合租车位价格（保留页面实际结算币种）。"""

    meta = SourceMeta(
        source_id="gamsgo",
        display_name="GamsGo (gamsgo.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://www.gamsgo.com",
        monetization_mode="cps_affiliate",
        compliance_zone="isolated_grey",
        requires_proxy=False,
        notes="全球头部 AI 与流媒体合租平台（直连可正常返回 Nuxt SSR，代理节点易触发 Cloudflare 403）。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://www.gamsgo.com/", use_proxy=False, auto_proxy_fallback=True)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="html_parse")
        nuxt = extract_nuxt_data(resp.text)
        if not nuxt:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="html_parse",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="missing_nuxt_data",
                blocker_detail="未找到 __NUXT_DATA__ 序列化载荷",
            )

        seen: dict[str, SupplyOffer] = {}
        for idx, raw_node in enumerate(nuxt):
            if not isinstance(raw_node, dict) or "detailRoute" not in raw_node or "minPrice" not in raw_node:
                continue
            obj = resolve_nuxt_ref(nuxt, idx, max_depth=4)
            if not isinstance(obj, dict):
                continue
            route = str(obj.get("detailRoute") or "").strip().strip("/")
            name = clean_text(obj.get("typeName") or route)
            if not route or not name or route in seen:
                continue
            try:
                pv = float(str(obj.get("minPrice") or "0").replace(",", "").strip())
            except (TypeError, ValueError):
                pv = 0.0
            if pv <= 0:
                continue

            disp_cur = clean_text(obj.get("displayCurrency") or "")
            m_cur = re.match(r"([A-Z]{3})", disp_cur.upper())
            currency = m_cur.group(1) if m_cur else "USD"

            desc_raw = obj.get("description")
            bullets = [clean_text(x) for x in desc_raw if isinstance(x, str) and clean_text(x)] if isinstance(desc_raw, list) else []
            desc_md = "\n".join(f"- {b}" for b in bullets)
            kv = format_kv_markdown(
                "GamsGo 合租方案参数",
                [
                    ("平台项目", name),
                    ("页面结算币种", disp_cur or currency),
                    ("最低起价", f"{currency} {pv:g}"),
                    ("交付与定位", "CPS 官方合租代充跳转"),
                ],
            )
            detail_md = "\n\n".join(s for s in (desc_md, kv) if s)
            cover = str(obj.get("image") or "") if isinstance(obj.get("image"), str) else ""
            seen[route] = self.make_offer(
                external_id=route,
                title=f"GamsGo - {name}",
                fetched_at=now,
                summary=clean_text(" | ".join(bullets[:2]) or f"GamsGo {name} 合租/官方充值", max_len=240),
                raw_category="海外AI与流媒体合租",
                category=infer_digital_category(f"{name} {' '.join(bullets)}", default="streaming_shared"),
                price=pv,
                price_text=f"{currency} {pv:g}",
                currency=currency,
                billing_cycle="monthly",
                in_stock=True,
                delivery_mode="cps_redirect",
                url=f"https://www.gamsgo.com/sid/{route}",
                cover=cover,
                detail_markdown=detail_md,
                tags=[route, "gamsgo"],
                specs={"detail_route": route, "display_currency": disp_cur},
            )

        offers = list(seen.values())
        if not offers:
            return self.make_result(
                status=FetchStatus.NO_PUBLIC_CATALOG,
                method="html_parse",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="empty_nuxt_spu",
                blocker_detail="未能从 __NUXT_DATA__ 解码出带价格的 SPU 套餐",
            )
        return self.make_result(
            status=FetchStatus.OK,
            offers=offers,
            is_complete_snapshot=True,
            method="html_parse",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"从 GamsGo SSR __NUXT_DATA__ 解码 {len(offers)} 个高性价比 AI/流媒体合租方案",
            fetched_at=now,
        )


class ShadeformAdapter(BaseSourceAdapter):
    """Shadeform（shadeform.ai）：通过官方 `/v1/instances/types` 公开 JSON 接口拉取全球多云 GPU 小时价。"""

    meta = SourceMeta(
        source_id="shadeform",
        display_name="Shadeform (shadeform.ai)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://www.shadeform.ai",
        monetization_mode="tool_backend",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="多云 GPU 算力聚合比价，hourly_price 原生以美分/小时计价（需 /100 折算美元）。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://api.shadeform.ai/v1/instances/types", use_proxy=True, timeout=20.0)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="json_api")
        try:
            items = json.loads(resp.text).get("instance_types") or []
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"Shadeform /v1/instances/types 解析失败: {exc}",
            )

        offers: list[SupplyOffer] = []
        seen: set[str] = set()
        for it in items:
            if not isinstance(it, dict):
                continue
            cloud = clean_text(it.get("cloud") or "")
            stype = clean_text(it.get("shade_instance_type") or "")
            if not cloud or not stype:
                continue
            ext_id = f"{cloud}:{stype}"
            if ext_id in seen:
                continue
            try:
                cents = float(it.get("hourly_price") or 0)
            except (TypeError, ValueError):
                cents = 0.0
            if cents <= 0:
                continue
            seen.add(ext_id)
            price_usd = round(cents / 100.0, 4)

            num_gpus = it.get("num_gpus") or 1
            gpu_type = clean_text(it.get("gpu_type") or stype)
            cfg = it.get("configuration") if isinstance(it.get("configuration"), dict) else {}
            vram = cfg.get("vram_per_gpu_in_gb") or ""
            mem_gb = it.get("memory_in_gb") or cfg.get("memory_in_gb")
            vcpus = it.get("vcpus") or cfg.get("vcpus")
            storage_gb = it.get("storage_in_gb") or cfg.get("storage_in_gb")
            avail_list = it.get("availability") if isinstance(it.get("availability"), list) else []
            avail_regions = [str(a.get("display_name") or a.get("region")) for a in avail_list if isinstance(a, dict) and a.get("available")]
            in_stock = bool(avail_regions) if avail_list else None

            vram_part = f" {vram}GB" if vram else ""
            title = f"{num_gpus}x {gpu_type}{vram_part} - {cloud}"
            kv = format_kv_markdown(
                "Shadeform 多云 GPU 算力规格",
                [
                    ("云厂商", cloud),
                    ("实例规格", f"`{stype}` ({it.get('cloud_instance_type') or '-'})"),
                    ("GPU 数量与型号", f"{num_gpus}x {gpu_type}"),
                    ("单卡显存", f"{vram} GB" if vram else ""),
                    ("内存 / vCPU / 存储", f"{mem_gb or '-'} GB / {vcpus or '-'} vCPU / {storage_gb or '-'} GB"),
                    ("互联方式", it.get("interconnect")),
                    ("小时单价", f"${price_usd:g} USD/hr"),
                    ("可用区数量", f"{len(avail_regions)}/{len(avail_list)}"),
                ],
            )
            offers.append(
                self.make_offer(
                    external_id=ext_id,
                    title=title,
                    fetched_at=now,
                    summary=f"${price_usd:g}/hr | {mem_gb or '-'}GB RAM | {vcpus or '-'} vCPU | {cloud}",
                    raw_category="多云GPU算力",
                    category="gpu_compute",
                    price=price_usd,
                    price_text=f"${price_usd:g}/hr",
                    currency="USD",
                    billing_cycle="hourly",
                    in_stock=in_stock,
                    delivery_mode="api_call",
                    url="https://www.shadeform.ai",
                    shop_name=cloud,
                    detail_markdown=kv,
                    tags=["shadeform", cloud, gpu_type],
                    specs={
                        "cloud": cloud,
                        "shade_instance_type": stype,
                        "cloud_instance_type": it.get("cloud_instance_type"),
                        "gpu_type": gpu_type,
                        "num_gpus": num_gpus,
                        "vram_per_gpu_in_gb": vram,
                        "memory_in_gb": mem_gb,
                        "vcpus": vcpus,
                        "storage_in_gb": storage_gb,
                        "interconnect": it.get("interconnect"),
                        "available_regions": avail_regions[:10],
                    },
                )
            )

        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=True,
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"通过 Shadeform /v1/instances/types 拉取 {len(offers)} 款多云 GPU 实例小时价",
            fetched_at=now,
        )


def _parse_together_ai(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 Together AI 定价页 (`table.pricing_table tr[fs-list-element='item']`) 全量模型每百万 Token 单价。"""
    soup = parse_html_soup(resp.text)
    base_url = resp.final_url or "https://www.together.ai"
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for tr in soup.select("table.pricing_table tr[fs-list-element='item'], table tr[fs-list-element='item']"):
        link = tr.select_one("a.pricing_model-link, a[href]")
        name_el = tr.select_one("p.body-l, a.pricing_model-link p, td:first-child")
        title = clean_text((name_el or link).get_text(" ") if (name_el or link) else "", max_len=120)
        if not title or title.lower() in seen:
            continue
        txt = clean_text(tr.get_text(" "))
        prices = [float(x.replace(",", "")) for x in re.findall(r"\$\s*([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)", txt)]
        prices = [p for p in prices if p > 0]
        if not prices:
            continue
        seen.add(title.lower())
        p_val = prices[0]
        p_max = max(prices) if max(prices) > p_val else None
        href = str(link.get("href") or "") if link else ""
        raw_cat = clean_text(tr.get("fs-filter-value") or "LLM API")
        offers.append(
            adapter.make_offer(
                external_id=stable_id("together_ai", title),
                title=f"{title} (Together AI)",
                fetched_at=now,
                summary=clean_text(f"{raw_cat} | {txt}", max_len=240),
                raw_category=raw_cat,
                category="ai_api",
                price=p_val,
                price_max=p_max,
                price_text=f"${p_val:g}/1M tokens",
                currency="USD",
                in_stock=True,
                delivery_mode="api_call",
                url=urljoin(base_url, href) if href else "https://www.together.ai/pricing",
            )
        )
    return offers


def _parse_salad(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 SaladCloud 定价表中的 GPU 小时档位价（兼容未闭合 <tr>/<td> HTML，并剥离末尾 `$/mo` 月估价列）。"""
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for table_html in re.findall(r"<table\b[^>]*>.*?</table>", resp.text or "", re.S | re.I):
        raw_rows = re.split(r"<tr\b[^>]*>", table_html, flags=re.I)[1:]
        if len(raw_rows) < 2:
            continue

        def _split_cells(row_raw: str) -> list[str]:
            # 只切到下一个 </tr>/<tbody>/<table 前，按 <td/<th 切分，避免 html.parser 对省略闭合标签嵌套串行
            row_cut = re.split(r"</tr|</tbody|</table", row_raw, maxsplit=1, flags=re.I)[0]
            cell_chunks = re.split(r"<(?:td|th)\b[^>]*>", row_cut, flags=re.I)[1:]
            cleaned: list[str] = []
            for chunk in cell_chunks:
                cell_cut = re.split(r"</(?:td|th)", chunk, maxsplit=1, flags=re.I)[0]
                cleaned.append(clean_text(re.sub(r"<[^>]+>", " ", cell_cut)))
            return cleaned

        headers = _split_cells(raw_rows[0])
        joined_h = " ".join(headers).lower()
        if "gpu" not in joined_h and "$/hr" not in joined_h:
            continue
        hourly_idxs = [i for i, h in enumerate(headers) if "$/mo" not in h.lower() and "monthly" not in h.lower() and i > 0]
        for row_raw in raw_rows[1:]:
            cells = _split_cells(row_raw)
            if len(cells) < 2:
                continue
            title = cells[0]
            if "gpu" in joined_h and len(cells) >= 3 and "gb" in cells[1].lower():
                title = f"{cells[0]} ({cells[1]})"
            elif "ram" in joined_h and len(cells) >= 3:
                title = f"CPU {cells[0]} RAM / {cells[1]} vCPU"
            if not title or title.lower() in seen:
                continue
            hr_prices: list[float] = []
            for idx in hourly_idxs:
                if idx < len(cells):
                    for m in re.findall(r"\$\s*([0-9]+(?:\.[0-9]+)?)", cells[idx]):
                        v = float(m)
                        if v > 0:
                            hr_prices.append(v)
            if not hr_prices:
                continue
            seen.add(title.lower())
            low_hr = min(hr_prices)
            hi_hr = max(hr_prices)
            offers.append(
                adapter.make_offer(
                    external_id=stable_id("salad", title),
                    title=f"SaladCloud - {title}",
                    fetched_at=now,
                    summary=" | ".join(cells),
                    raw_category="分布式GPU算力",
                    category="gpu_compute",
                    price=low_hr,
                    price_max=hi_hr if hi_hr > low_hr else None,
                    price_text=f"${low_hr:g}/hr",
                    currency="USD",
                    billing_cycle="hourly",
                    in_stock=True,
                    delivery_mode="api_call",
                    url="https://salad.com/pricing",
                    specs=dict(zip(headers, cells)),
                )
            )
    return offers


def _parse_aihubmix_models(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 AIHubMix 公开模型页 (`article.mx-model-row`) 中的输入/输出美元单价。"""
    soup = parse_html_soup(resp.text)
    base_url = resp.final_url or "https://aihubmix.com"
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for card in soup.select("article.mx-model-row"):
        hlink = card.select_one("h2 a, h3 a, a[href]")
        title = clean_text(hlink.get_text(" ") if hlink else "", max_len=120)
        if not title or title.lower() in seen:
            continue
        txt = clean_text(card.get_text(" "))
        prices = [float(x) for x in re.findall(r"\$\s*([0-9]+(?:\.[0-9]+)?)", txt)]
        prices = [p for p in prices if p > 0]
        if not prices:
            continue
        seen.add(title.lower())
        p_in = prices[0]
        p_out = prices[1] if len(prices) >= 2 and prices[1] > p_in else None
        href = str(hlink.get("href") or "") if hlink else ""
        offers.append(
            adapter.make_offer(
                external_id=stable_id("aihubmix", title),
                title=f"{title} (AIHubMix)",
                fetched_at=now,
                summary=clean_text(txt, max_len=240),
                raw_category="AI API 中转",
                category="ai_api",
                price=p_in,
                price_max=p_out,
                price_text=f"${p_in:g}/1M",
                currency="USD",
                in_stock=True,
                delivery_mode="api_call",
                url=urljoin(base_url, href) if href else "https://aihubmix.com/models",
            )
        )
    return offers


def register_section5(registry: AdapterRegistry) -> None:
    """注册分区 5 全部适配器（34 个来源）。"""
    registry.register(VastAiAdapter())
    registry.register(RunPodAdapter())
    registry.register(CivitaiAdapter())
    registry.register(SiliconFlowAdapter())
    registry.register(GoingBusAdapter())
    registry.register(NfVideoAdapter())

    # 奈飞小铺：WordPress 站仅提供攻略文章，不再把博客文章误当商品入库
    registry.register(
        CredentialOrProbeAdapter(
            SourceMeta(
                source_id="naifei",
                display_name="奈飞小铺 (naifei.net)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://naifei.net",
                monetization_mode="cps_affiliate",
                compliance_zone="isolated_grey",
                notes="主域 naifei.net 实测为 WordPress 导购博客站点，真实 SKU 价格托管于独立商城跳转页；暂不混入博客文章。",
            ),
            requirements_to_unblock="在 naifei.net 获取其实际发卡下单落地页 URL 或注册联盟推广后台。",
            default_blocker_status=FetchStatus.NO_PUBLIC_CATALOG,
        )
    )
    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="gpushare",
                display_name="恒源云 (gpushare.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://www.gpushare.com",
                monetization_mode="cps_affiliate",
                compliance_zone="compliant",
                notes="国内 GPU 算力租用（Nuxt SPA）；具体实例小时价须登录后在算力市场控制台查看。",
            ),
            target_urls=["https://www.gpushare.com"],
            category="gpu_compute",
            default_currency="CNY",
            allow_spa_render=True,
        )
    )

    relay_specs = [
        ("ai302", "302.AI (302.ai)", "https://302.ai/pricing/", "https://api.302.ai/v1/models", True, "USD", None,
         "302.AI 走 PartnerShare 支持现金提现；无 Key 时通过良性 SPA 读公开定价，配 Key 调 /v1/models。"),
        ("aihubmix", "AIHubMix (aihubmix.com)", "https://aihubmix.com/models", "https://aihubmix.com/v1/models", True, "USD", _parse_aihubmix_models,
         "公开 /models 页可解析主力模型 $/M 单价；配置 api_key 可拉取全量 /v1/models。"),
        ("dmxapi", "DMXAPI (dmxapi.cn)", "https://www.dmxapi.cn", "https://www.dmxapi.cn/v1/models", False, "CNY", None,
         "实测 /api/pricing 返回 403；需配置 api_key 调用 /v1/models 或通过官网 SPA 读取公开价。"),
        ("api2d", "API2D (api2d.com)", "https://api2d.com", "https://openai.api2d.net/v1/models", False, "CNY", None,
         "前端为 SPA 壳；支持良性 SPA 读取公开价格，或配 ForwardKey 调用 /v1/models。"),
        ("closeai", "CloseAI (closeai-asia.com)", "https://www.closeai-asia.com", "https://api.closeai-asia.com/v1/models", False, "CNY", None,
         "企业级 AI 中转；支持官网 SPA 读取公开报价，或配 api_key 调 /v1/models。"),
    ]
    for sid, name, probe_u, mod_ep, px, cur, pub_parser, req in relay_specs:
        registry.register(
            CredentialOrProbeAdapter(
                SourceMeta(
                    source_id=sid,
                    display_name=name,
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=probe_u,
                    monetization_mode="tool_backend",
                    compliance_zone="compliant",
                    requires_proxy=px,
                    requires_auth=True,
                    auth_fields=["api_key"],
                    notes=req,
                ),
                requirements_to_unblock=req,
                credential_fetcher=lambda adp, cl, cfg, ep=mod_ep: _fetch_openai_compat_models(adp, cl, cfg, ep),
                public_parser=pub_parser,
                allow_spa_render=True,
                use_generic_pricing_fallback=True,
                default_category="ai_api",
                default_currency=cur,
            )
        )

    cn_ai_platforms = [
        ("runninghub", "RunningHub AI (runninghub.ai)", "https://www.runninghub.ai", False, "api_tool", None, True,
         "ComfyUI 工作流按次运行，返佣主要为站内 RH 算力币；API 需开发者密钥。"),
        ("liblib", "LiblibAI 哩布 (liblib.art)", "https://www.liblib.art", False, "api_tool", None, True,
         "国内头部 AI 绘画/工作流平台；模型/SDK 调用须申请 API Key。"),
        ("tensorart", "Tensor.Art (tensor.art)", "https://tensor.art", True, "api_tool", None, False,
         "海外模型与在线生图算力平台（受 Cloudflare 拦截）。"),
        ("aliyun_bailian", "阿里云百炼 (bailian.console.aliyun.com)", "https://www.aliyun.com/product/bailian", False, "cps_promo", None, True,
         "国内最稳合规 CPS（云大使最高 35%~45% 现金提现）；官网控制台动态渲染定价。"),
        ("baidu_cloud", "百度智能云千帆 (cloud.baidu.com)", "https://cloud.baidu.com/product/wenxinworkshop", False, "cps_promo", None, False,
         "百度智能云 CPS 推广返佣 25%~35%；模型计量报价。"),
        ("volcengine", "火山引擎方舟 (volcengine.com)", "https://www.volcengine.com/product/ark", False, "cps_promo", None, True,
         "豆包大模型与即梦底座；可走 cakegrowth.cn 或官方 BD CPS。"),
        ("coze", "扣子 Coze (coze.cn)", "https://www.coze.cn", False, "api_tool", None, True,
         "支持封装智能体/插件收费；启用良性 SPA 读取官方公开计费方案。"),
        ("dify", "Dify (dify.ai)", "https://dify.ai/pricing", True, "ai_api", _parse_dify_pricing, True,
         "开源 LLMOps 平台云版本公开 SaaS 套餐价。"),
    ]
    for sid, name, url, px, cat, parser, spa, notes in cn_ai_platforms:
        registry.register(
            PricingPageAdapter(
                SourceMeta(
                    source_id=sid,
                    display_name=name,
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=url,
                    monetization_mode="cps_affiliate" if cat == "cps_promo" else "tool_backend",
                    compliance_zone="compliant",
                    requires_proxy=px,
                    notes=notes,
                ),
                target_urls=[url],
                category=cat,
                default_currency="USD" if px else "CNY",
                allow_spa_render=spa,
                custom_parser=parser,
            )
        )

    overseas_ai_saas = [
        ("framer", "Framer (framer.com)", "https://www.framer.com/pricing/", "最高 50% CPS", None, True),
        ("webflow", "Webflow (webflow.com)", "https://webflow.com/pricing", "最高 50% CPS", None, False),
        ("lovable", "Lovable (lovable.dev)", "https://lovable.dev/pricing", "$100/单 CPA", None, False),
        ("elevenlabs", "ElevenLabs (elevenlabs.io)", "https://elevenlabs.io/pricing", "22% 循环 CPS", None, False),
        ("heygen", "HeyGen (heygen.com)", "https://www.heygen.com/pricing", "需 5K+ 原创视频号审", _parse_heygen_pricing, False),
        ("synthesia", "Synthesia (synthesia.io)", "https://www.synthesia.io/pricing", "海外数字人视频", None, True),
        ("opus", "OpusClip (opus.pro)", "https://www.opus.pro/pricing", "短视频切片 AI", None, False),
        ("runwayml", "Runway (runwayml.com)", "https://runwayml.com/pricing", "AI 视频生成", None, False),
        ("invideo", "InVideo AI (invideo.io)", "https://invideo.io/pricing", "最高 50% CPS", None, False),
        ("n8n", "n8n (n8n.io)", "https://n8n.io/pricing/", "30% 循环 CPS", None, True),
        ("apify", "Apify (apify.com)", "https://apify.com/pricing", "20%~30% 终身 CPS", None, False),
        ("descript", "Descript (descript.com)", "https://www.descript.com/pricing", "音视频剪辑 AI", None, True),
        ("vercel", "Vercel (vercel.com)", "https://vercel.com/pricing", "前端部署云", None, True),
        ("suno", "Suno AI (suno.com)", "https://suno.com/pricing", "AI 音乐订阅", None, False),
        ("monica", "Monica AI (monica.im)", "https://monica.im/pricing", "境外访问 AI 助手", None, True),
        ("gamma", "Gamma (gamma.app)", "https://gamma.app/pricing", "AI PPT 生成", None, False),
        ("sider", "Sider AI (sider.ai)", "https://sider.ai/pricing", "浏览器侧边栏 AI", None, True),
    ]
    for sid, name, url, note, parser, spa in overseas_ai_saas:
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
                    notes=f"海外高佣 AI SaaS 官网定价（{note}）。",
                ),
                target_urls=[url],
                category="ai_subscription",
                default_currency="USD",
                allow_spa_render=spa,
                custom_parser=parser,
            )
        )

    registry.register(OpenRouterAdapter())
    registry.register(HappyApiAdapter())
    registry.register(GamsGoAdapter())
    registry.register(DeepInfraAdapter())
    registry.register(ShadeformAdapter())

    # 全球算力与开源模型 API / 订阅合租扩展源
    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="together_ai",
                display_name="Together AI (together.ai)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://www.together.ai/pricing",
                monetization_mode="tool_backend",
                compliance_zone="compliant",
                requires_proxy=True,
                notes="海外主流开源模型推理与微调低价 API，直采 160+ 模型每百万 Token 单价。",
            ),
            target_urls=["https://www.together.ai/pricing"],
            category="ai_api",
            default_currency="USD",
            custom_parser=_parse_together_ai,
        )
    )
    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="salad",
                display_name="SaladCloud (salad.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://salad.com/pricing",
                monetization_mode="tool_backend",
                compliance_zone="compliant",
                requires_proxy=True,
                notes="全球分布式消费级 GPU 算力云，直采按档位小时单价。",
            ),
            target_urls=["https://salad.com/pricing"],
            category="gpu_compute",
            default_currency="USD",
            custom_parser=_parse_salad,
        )
    )
    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="spliiit",
                display_name="Spliiit (spliiit.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://www.spliiit.com/en",
                monetization_mode="cps_affiliate",
                compliance_zone="isolated_grey",
                requires_proxy=True,
                notes="欧洲大型订阅合租拼车平台（覆盖影音/软件/AI 家庭车位），启用良性 SPA 读取公开价格。",
            ),
            target_urls=["https://www.spliiit.com/en"],
            category="streaming_shared",
            default_currency="EUR",
            allow_spa_render=True,
        )
    )

    # 新增：一手官方极速推理与多模态算力 API 报价源
    for sid, name, url, px, notes in [
        ("groq", "Groq Cloud (groq.com)", "https://groq.com/pricing/", True, "Groq LPU 超高速 LLM 推理官方每百万 Token 定价基准。"),
        ("fireworks_ai", "Fireworks AI (fireworks.ai)", "https://fireworks.ai/pricing", True, "Fireworks AI 高性价比无服务器 LLM 与微调模型官方定价。"),
        ("replicate", "Replicate (replicate.com)", "https://replicate.com/pricing", True, "开源生图/视频/音频模型按算力秒计费平台。"),
        ("fal_ai", "fal.ai (fal.ai)", "https://fal.ai/pricing", True, "Flux / 视频生成多模态实时推理 API 平台。"),
        ("deepseek_api", "DeepSeek 官方开放平台 (api-docs.deepseek.com)", "https://api-docs.deepseek.com/quick_start/pricing", False, "DeepSeek 官方 API 阶梯计价表（全网大模型底价标杆）。"),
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
                    requires_proxy=px,
                    notes=notes,
                ),
                target_urls=[url],
                category="ai_api",
                default_currency="USD",
                allow_spa_render=True,
            )
        )
