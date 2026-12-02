# -*- coding: utf-8 -*-
"""分区 5：AI 工具/SaaS、AI 中转 API、算力云与海外流媒体合租适配器。"""
from __future__ import annotations

import json
import re
from typing import Any

from bs4 import BeautifulSoup

from supply.base import (
    BaseSourceAdapter,
    clean_text,
    format_kv_markdown,
    html_to_markdown,
    parse_price_and_currency,
    stable_id,
    utc_now_iso,
)
from supply.http_client import HttpResponse, SupplyHttpClient
from supply.protocols.diagnostic import CredentialOrProbeAdapter
from supply.protocols.html_catalog import PricingPageAdapter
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

        soup = BeautifulSoup(resp.text, "lxml")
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
    """环球巴士（cn.goingbus.com）：直调公开商品 JSON 接口 `/api/product/platforms/best/seller` 与 `/card`。"""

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
            rows = json.loads(resp.text).get("data") or []
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"goingbus JSON 解析失败: {exc}",
            )

        offers: list[SupplyOffer] = []
        for row in rows:
            if not isinstance(row, dict) or not row.get("name"):
                continue
            pid = str(row.get("id") or stable_id(row["name"]))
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
                    specs={
                        "order_count": row.get("order_count"),
                        "seat_display": row.get("seat_display"),
                        "group_display": row.get("group_display"),
                    },
                )
            )
        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=False,
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"通过环球巴士 /api/product/platforms/best/seller 获取 {len(offers)} 条实时热销合租价格",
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
                nf_sections: list[str] = []
                if og_desc:
                    nf_sections.append(og_desc)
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
                    url=f"https://nf.video/",
                    cover=str(item.get("img") or item.get("logo") or ""),
                    warranty="",
                    detail_markdown="\n\n".join(nf_sections),
                    tags=tags[:8],
                    specs={"months": months, "sold": item.get("sold"), "raw_price_cents": cents},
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
    soup = BeautifulSoup(resp.text, "lxml")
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
    soup = BeautifulSoup(resp.text, "lxml")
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
        ("ai302", "302.AI (302.ai)", "https://302.ai/pricing/", "https://api.302.ai/v1/models", True,
         "302.AI 走 PartnerShare 支持现金提现；调用 /v1/models 需配置 api_key。"),
        ("aihubmix", "AIHubMix (aihubmix.com)", "https://aihubmix.com/models", "https://aihubmix.com/v1/models", True,
         "普通邀请仅抵扣站内额度；配置 api_key 可拉取全量 /v1/models（公开 /api/pricing 已 404）。"),
        ("dmxapi", "DMXAPI (dmxapi.cn)", "https://www.dmxapi.cn", "https://www.dmxapi.cn/v1/models", False,
         "实测 /api/pricing 返回 403 pricing is disabled；需配置 api_key 调用 /v1/models 或登录后台查看。"),
        ("api2d", "API2D (api2d.com)", "https://api2d.com", "https://openai.api2d.net/v1/models", False,
         "前端为 SPA 壳；需注册获取 ForwardKey（api_key）调用 /v1/models 或登录查看费率。"),
        ("closeai", "CloseAI (closeai-asia.com)", "https://www.closeai-asia.com", "https://api.closeai-asia.com/v1/models", False,
         "企业级 AI 中转；完整价目与模型列表需配置 api_key 或登录控制台查看。"),
    ]
    for sid, name, probe_u, mod_ep, px, req in relay_specs:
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
            )
        )

    cn_ai_platforms = [
        ("runninghub", "RunningHub AI (runninghub.ai)", "https://www.runninghub.ai", False, "api_tool", None,
         "ComfyUI 工作流按次运行，返佣主要为站内 RH 算力币；API 需开发者密钥。"),
        ("liblib", "LiblibAI 哩布 (liblib.art)", "https://www.liblib.art", False, "api_tool", None,
         "国内头部 AI 绘画/工作流平台；模型/SDK 调用须申请 API Key。"),
        ("tensorart", "Tensor.Art (tensor.art)", "https://tensor.art", True, "api_tool", None,
         "海外模型与在线生图算力平台（受 Cloudflare 拦截）。"),
        ("aliyun_bailian", "阿里云百炼 (bailian.console.aliyun.com)", "https://www.aliyun.com/product/bailian", False, "cps_promo", None,
         "国内最稳合规 CPS（云大使最高 35%~45% 现金提现）；官网控制台动态渲染定价。"),
        ("baidu_cloud", "百度智能云千帆 (cloud.baidu.com)", "https://cloud.baidu.com/product/wenxinworkshop", False, "cps_promo", None,
         "百度智能云 CPS 推广返佣 25%~35%；模型计量报价。"),
        ("volcengine", "火山引擎方舟 (volcengine.com)", "https://www.volcengine.com/product/ark", False, "cps_promo", None,
         "豆包大模型与即梦底座；可走 cakegrowth.cn 或官方 BD CPS。"),
        ("coze", "扣子 Coze (coze.cn)", "https://www.coze.cn", False, "api_tool", None,
         "支持封装智能体/插件收费；官网无公开商品采购目录。"),
        ("dify", "Dify (dify.ai)", "https://dify.ai/pricing", True, "ai_api", _parse_dify_pricing,
         "开源 LLMOps 平台云版本公开 SaaS 套餐价。"),
    ]
    for sid, name, url, px, cat, parser, notes in cn_ai_platforms:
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
                custom_parser=parser,
            )
        )

    overseas_ai_saas = [
        ("framer", "Framer (framer.com)", "https://www.framer.com/pricing/", "最高 50% CPS", None),
        ("webflow", "Webflow (webflow.com)", "https://webflow.com/pricing", "最高 50% CPS", None),
        ("lovable", "Lovable (lovable.dev)", "https://lovable.dev/pricing", "$100/单 CPA", None),
        ("elevenlabs", "ElevenLabs (elevenlabs.io)", "https://elevenlabs.io/pricing", "22% 循环 CPS", None),
        ("heygen", "HeyGen (heygen.com)", "https://www.heygen.com/pricing", "需 5K+ 原创视频号审", _parse_heygen_pricing),
        ("synthesia", "Synthesia (synthesia.io)", "https://www.synthesia.io/pricing", "海外数字人视频", None),
        ("opus", "OpusClip (opus.pro)", "https://www.opus.pro/pricing", "短视频切片 AI", None),
        ("runwayml", "Runway (runwayml.com)", "https://runwayml.com/pricing", "AI 视频生成", None),
        ("invideo", "InVideo AI (invideo.io)", "https://invideo.io/pricing", "最高 50% CPS", None),
        ("n8n", "n8n (n8n.io)", "https://n8n.io/pricing/", "30% 循环 CPS", None),
        ("apify", "Apify (apify.com)", "https://apify.com/pricing", "20%~30% 终身 CPS", None),
        ("descript", "Descript (descript.com)", "https://www.descript.com/pricing", "音视频剪辑 AI", None),
        ("vercel", "Vercel (vercel.com)", "https://vercel.com/pricing", "前端部署云", None),
        ("suno", "Suno AI (suno.com)", "https://suno.com/pricing", "AI 音乐订阅", None),
        ("monica", "Monica AI (monica.im)", "https://monica.im/pricing", "境外访问 AI 助手", None),
        ("gamma", "Gamma (gamma.app)", "https://gamma.app/pricing", "AI PPT 生成", None),
        ("sider", "Sider AI (sider.ai)", "https://sider.ai/pricing", "浏览器侧边栏 AI", None),
    ]
    for sid, name, url, note, parser in overseas_ai_saas:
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
                custom_parser=parser,
            )
        )

    # 全球 AI API/GPU 算力聚合基准站与海外头部拼车合租平台（2026-12-02 并发探活 HTTP 200 验证，先建档备查）
    extra_ai_and_carpool = [
        ("openrouter", "OpenRouter (openrouter.ai)", "https://openrouter.ai/api/v1/models", "tool_backend", "compliant",
         "全球最大 LLM 路由聚合，/api/v1/models 免登直出 908KB 纯 JSON 300+ 模型公开定价基准。"),
        ("deepinfra", "DeepInfra (deepinfra.com)", "https://deepinfra.com/pricing", "tool_backend", "compliant",
         "全球最低价开源大模型（DeepSeek/Llama/Qwen）推理 API 之一（实测 HTTP 200 639KB）。"),
        ("together_ai", "Together AI (together.ai)", "https://www.together.ai/pricing", "tool_backend", "compliant",
         "海外主流开源模型推理与微调低价 API（实测 HTTP 200 653KB）。"),
        ("shadeform", "Shadeform (shadeform.ai)", "https://www.shadeform.ai", "tool_backend", "compliant",
         "全球多云 GPU 算力实时比价与一键调度聚合平台（实测 HTTP 200 766KB）。"),
        ("salad", "SaladCloud (salad.com)", "https://salad.com/pricing", "tool_backend", "compliant",
         "全球分布式消费级 GPU 算力云，低至 $0.015/小时（实测 HTTP 200 40KB）。"),
        ("gamsgo", "GamsGo (gamsgo.com)", "https://www.gamsgo.com", "cps_affiliate", "isolated_grey",
         "全球头部 AI + 流媒体合租平台（中文直出，GPT/Midjourney/Netflix/YouTube/Spotify 最高省 85%，带联盟返佣，实测 HTTP 200 597KB）。"),
        ("spliiit", "Spliiit (spliiit.com)", "https://www.spliiit.com/en", "cps_affiliate", "isolated_grey",
         "欧洲大型订阅合租拼车平台（覆盖影音/软件/AI 家庭车位，实测 HTTP 200 139KB）。"),
    ]
    for sid, name, url, mode, zone, notes in extra_ai_and_carpool:
        registry.register(
            CredentialOrProbeAdapter(
                SourceMeta(
                    source_id=sid,
                    display_name=name,
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=url,
                    monetization_mode=mode,
                    compliance_zone=zone,
                    default_enabled=False,
                    requires_proxy=True,
                    requires_auth=False,
                    notes=notes,
                ),
                requirements_to_unblock="已通过并发探活建档备查；后续按需补齐 JSON/价格页解析器并启用即可。",
                default_blocker_status=FetchStatus.NO_PUBLIC_CATALOG,
            )
        )
