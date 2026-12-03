# -*- coding: utf-8 -*-
"""分区 6：云主机、VPS、域名、SSL、代理 IP、指纹浏览器、接码与 eSIM 适配器。"""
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
    parse_html_soup,
    parse_price_and_currency,
    stable_id,
    utc_now_iso,
)
from supply.http_client import HttpResponse, SupplyHttpClient
from supply.protocols.diagnostic import CredentialOrProbeAdapter
from supply.protocols.html_catalog import PricingPageAdapter
from supply.registry import AdapterRegistry
from supply.schema import FetchStatus, SourceFetchResult, SourceMeta, SupplyOffer

_SECTION = 6
_SECTION_NAME = "云主机、VPS、域名、SSL、代理 IP、指纹浏览器、接码与 eSIM"


class VultrAdapter(BaseSourceAdapter):
    """Vultr：通过官方公开 API `GET /v2/plans` 拉取全量云服务器规格与月付/小时价。"""

    meta = SourceMeta(
        source_id="vultr",
        display_name="Vultr (vultr.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://www.vultr.com",
        monetization_mode="cps_affiliate",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="官方公开 /v2/plans 无需密钥即可读取全部 VPS 套餐配置与价格。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://api.vultr.com/v2/plans", use_proxy=True)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="json_api")
        try:
            plans = json.loads(resp.text).get("plans") or []
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"Vultr /v2/plans 解析失败: {exc}",
            )

        offers: list[SupplyOffer] = []
        for p in plans:
            if not isinstance(p, dict) or not p.get("id"):
                continue
            pid = str(p["id"])
            cost = p.get("monthly_cost")
            try:
                price_val = float(cost) if cost is not None else None
            except (TypeError, ValueError):
                price_val = None
            vcpu = p.get("vcpu_count")
            ram = p.get("ram")
            disk = p.get("disk")
            bw = p.get("bandwidth")
            ptype = clean_text(p.get("type") or "vps")
            locs = [str(loc).upper() for loc in (p.get("locations") or []) if loc]
            detail_md = format_kv_markdown(
                "Vultr 实例规格详情",
                [
                    ("套餐代号", pid),
                    ("实例类型", ptype),
                    ("CPU 架构 / 核心", f"{vcpu} vCPU ({p.get('cpu_vendor') or '-'} {p.get('vcpu_type') or ''})".strip()),
                    ("内存容量", f"{ram} MB"),
                    ("磁盘空间", f"{disk} GB {p.get('disk_type') or ''}".strip()),
                    ("月流量配额", f"{bw} GB/月"),
                    ("按月费用 / 小时费用", f"${price_val:g}/mo / ${p.get('hourly_cost')}/hr" if price_val is not None else ""),
                    ("支持按需部署", p.get("deploy_ondemand") if "deploy_ondemand" in p else None),
                    ("支持抢占式部署", p.get("deploy_preemptible") if "deploy_preemptible" in p else None),
                    ("可用机房地区", locs),
                ],
            )
            offers.append(
                self.make_offer(
                    external_id=pid,
                    title=f"Vultr {pid} ({vcpu} vCPU / {ram}MB RAM / {disk}GB {p.get('disk_type', '')})",
                    fetched_at=now,
                    summary=f"类型: {ptype} | 流量: {bw}GB/月 | 月费 ${price_val if price_val is not None else '-'}",
                    raw_category=ptype,
                    category="vps_cloud",
                    price=price_val,
                    price_text=f"${price_val:g}/mo" if price_val is not None else "",
                    currency="USD" if price_val is not None else "",
                    billing_cycle="monthly",
                    in_stock=bool(locs),
                    delivery_mode="cps_redirect",
                    url="https://www.vultr.com/pricing/",
                    detail_markdown=detail_md,
                    specs={
                        "vcpu_count": vcpu,
                        "ram_mb": ram,
                        "disk_gb": disk,
                        "bandwidth_gb": bw,
                        "hourly_cost": p.get("hourly_cost"),
                        "locations_count": len(p.get("locations") or []),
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
            data_quality_notes=f"通过 Vultr 官方 /v2/plans API 获取 {len(offers)} 个 VPS 规格",
            fetched_at=now,
        )


class PorkbunAdapter(BaseSourceAdapter):
    """Porkbun：通过官方公开 API `/api/json/v3/pricing/get` 拉取 900+ 域名后缀实时注册/续费价。"""

    meta = SourceMeta(
        source_id="porkbun",
        display_name="Porkbun 域名 (porkbun.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://porkbun.com",
        monetization_mode="cps_affiliate",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="免认证公开 JSON 接口返回全部 TLD 的首年注册、续费、转入与优惠价格。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://api.porkbun.com/api/json/v3/pricing/get", use_proxy=True)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="json_api")
        try:
            pricing = json.loads(resp.text).get("pricing") or {}
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"Porkbun pricing JSON 解析失败: {exc}",
            )

        offers: list[SupplyOffer] = []
        for tld, info in pricing.items():
            if not isinstance(info, dict):
                continue
            reg = info.get("registration")
            ren = info.get("renewal")
            trf = info.get("transfer")
            try:
                reg_val = float(reg) if reg is not None else None
            except (TypeError, ValueError):
                reg_val = None
            # Porkbun 接口对未开放注册的后缀（如 .dot/.web）返回 registration="0"，并非免费域名
            if reg_val is None or reg_val <= 0:
                continue
            detail_md = format_kv_markdown(
                "Porkbun 后缀官方定价",
                [
                    ("域名后缀", f".{tld}"),
                    ("首年注册价", f"${reg} USD" if reg else ""),
                    ("续费价格", f"${ren} USD" if ren else ""),
                    ("转入价格", f"${trf} USD" if trf else ""),
                    ("特殊限制类型", info.get("specialType")),
                ],
            )
            offers.append(
                self.make_offer(
                    external_id=str(tld),
                    title=f".{tld} 域名注册/续费 (Porkbun)",
                    fetched_at=now,
                    summary=f"注册 ${reg or '-'} | 续费 ${ren or '-'} | 转入 ${trf or '-'}",
                    raw_category="域名后缀定价",
                    category="domain_ssl",
                    price=reg_val,
                    price_text=f"${reg_val:g}/yr" if reg_val is not None else "",
                    currency="USD" if reg_val is not None else "",
                    billing_cycle="yearly",
                    in_stock=True,
                    url=f"https://porkbun.com/tld/{tld}",
                    detail_markdown=detail_md,
                    specs={"registration": reg, "renewal": ren, "transfer": trf},
                )
            )
        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=True,
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"通过 Porkbun 公开 JSON API 拉取 {len(offers)} 个域名后缀价格",
            fetched_at=now,
        )


class FiveSimAdapter(BaseSourceAdapter):
    """5sim 接码平台：抓取公开 `/v1/guest/prices`（实测 cost 单位为 USD 美元）并聚合在库最优运营商报价。"""

    meta = SourceMeta(
        source_id="fivesim",
        display_name="5sim 接码 (5sim.net)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://5sim.net",
        monetization_mode="resale_api",
        compliance_zone="isolated_grey",
        requires_proxy=True,
        notes="支持全自动买号与收码 API；/v1/guest/prices 返回的 cost 实测单位为 USD（美元）。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://5sim.net/v1/guest/prices", use_proxy=True, timeout=25.0)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="json_api")
        try:
            data = json.loads(resp.text)
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"5sim guest/prices JSON 解析失败: {exc}",
            )

        best_by_pair: dict[tuple[str, str], dict[str, Any]] = {}
        for country, services in (data.items() if isinstance(data, dict) else []):
            if not isinstance(services, dict):
                continue
            for service, operators in services.items():
                if not isinstance(operators, dict):
                    continue
                for op_name, stats in operators.items():
                    if not isinstance(stats, dict):
                        continue
                    cnt = int(stats.get("count") or 0)
                    if cnt <= 0:
                        continue
                    cost = stats.get("cost")
                    if cost is None:
                        continue
                    cost_f = float(cost)
                    key = (str(service), str(country))
                    cur = best_by_pair.get(key)
                    if cur is None:
                        best_by_pair[key] = {
                            "min_cost": cost_f,
                            "max_cost": cost_f,
                            "best_op": str(op_name),
                            "total_stock": cnt,
                            "ops": [(cost_f, cnt, str(op_name))],
                        }
                    else:
                        cur["total_stock"] += cnt
                        if cost_f < cur["min_cost"]:
                            cur["min_cost"] = cost_f
                            cur["best_op"] = str(op_name)
                        cur["max_cost"] = max(cur["max_cost"], cost_f)
                        cur["ops"].append((cost_f, cnt, str(op_name)))

        priority_services = {"openai", "google", "telegram", "discord", "twitter", "whatsapp", "apple", "microsoft", "claude", "amazon"}
        sorted_items = sorted(
            best_by_pair.items(),
            key=lambda kv: (0 if kv[0][0].lower() in priority_services else 1, -kv[1]["total_stock"], kv[0][0], kv[0][1]),
        )
        # 截断保留优先高频业务与高库存通道上限 2500 条，防止单平台十万级国家组合淹没其余数据源
        kept = sorted_items[:2500]
        offers: list[SupplyOffer] = []
        for (service, country), agg in kept:
            op_lines = ["#### 各在库运营商实时报价（按低价排序）"]
            for op_cost, op_cnt, op_n in sorted(agg["ops"])[:8]:
                op_lines.append(f"- `{op_n}`：**${op_cost:g} USD**（库存 {op_cnt}）")
            offers.append(
                self.make_offer(
                    external_id=f"{service}:{country}",
                    title=f"5sim [{service}] @ {country}",
                    fetched_at=now,
                    summary=f"最优运营商 {agg['best_op']} | 起价 ${agg['min_cost']:g} USD | 总库存 {agg['total_stock']}",
                    raw_category="接码SMS",
                    category="sms_verify",
                    price=agg["min_cost"],
                    price_max=agg["max_cost"] if agg["max_cost"] > agg["min_cost"] else None,
                    price_text=f"${agg['min_cost']:g}",
                    currency="USD",
                    in_stock=True,
                    stock_count=agg["total_stock"],
                    delivery_mode="auto_api",
                    url="https://5sim.net/free",
                    detail_markdown="\n".join(op_lines),
                    tags=[service, country],
                    specs={"service": service, "country": country, "best_operator": agg["best_op"]},
                )
            )
        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=True,
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"从 5sim 全量接口聚合出 {len(best_by_pair)} 条有货通道（币种已核准为 USD），入库前 {len(offers)} 条",
            fetched_at=now,
        )


class GrizzlySmsAdapter(BaseSourceAdapter):
    """GrizzlySMS 接码平台：通过公开 `handler_api.php?action=getPrices` 拉取有货通道（实测价格单位为 USD 美元）。"""

    meta = SourceMeta(
        source_id="grizzlysms",
        display_name="GrizzlySMS (grizzlysms.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://grizzlysms.com",
        monetization_mode="resale_api",
        compliance_zone="isolated_grey",
        requires_proxy=True,
        notes="SMS-Activate 停运后主力替代；公开 getPrices 价格经对照官网实测单位为 USD（美元）。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get(
            "https://api.grizzlysms.com/stubs/handler_api.php",
            params={"action": "getPrices"},
            use_proxy=True,
            timeout=25.0,
        )
        if not resp.ok:
            return self.result_from_http_failure(resp, method="json_api")
        try:
            data = json.loads(resp.text)
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"GrizzlySMS getPrices 解析失败: {exc}",
            )

        rows: list[tuple[str, str, int, float]] = []
        for country_id, svc_map in (data.items() if isinstance(data, dict) else []):
            if not isinstance(svc_map, dict):
                continue
            for svc, info in svc_map.items():
                if not isinstance(info, dict):
                    continue
                cnt = int(info.get("count") or 0)
                cost = info.get("cost")
                if cnt <= 0 or cost is None:
                    continue
                rows.append((str(country_id), str(svc), cnt, float(cost)))

        priority_svcs = {"go", "oi", "tg", "ds", "wa", "tw", "mm", "ig", "wx", "dr"}
        rows.sort(key=lambda r: (0 if r[1] in priority_svcs else 1, -r[2], r[1], r[0]))
        kept = rows[:2000]
        offers = []
        for cid, svc, cnt, cost in kept:
            detail_md = format_kv_markdown(
                "GrizzlySMS 接码通道参数",
                [
                    ("服务代号", svc),
                    ("国家编号", cid),
                    ("当前可用库存", cnt),
                    ("单次成功接码价", f"${cost:g} USD"),
                    ("计费规则", "收到短信后扣费，未收到码不扣费（支持 API 自动化）"),
                    ("API 对接指令", f"`handler_api.php?action=getNumber&service={svc}&country={cid}`"),
                ],
            )
            offers.append(
                self.make_offer(
                    external_id=f"{svc}:{cid}",
                    title=f"GrizzlySMS [{svc}] country={cid}",
                    fetched_at=now,
                    summary=f"单价 ${cost:g} USD | 可用库存 {cnt}",
                    raw_category="接码SMS",
                    category="sms_verify",
                    price=cost,
                    price_text=f"${cost:g}",
                    currency="USD",
                    in_stock=True,
                    stock_count=cnt,
                    delivery_mode="auto_api",
                    url="https://grizzlysms.com/prices",
                    detail_markdown=detail_md,
                    tags=[svc, f"country:{cid}"],
                    specs={"service": svc, "country_id": cid},
                )
            )
        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=True,
            method="json_api",
            used_proxy=resp.used_proxy,
            http_status=resp.status_code,
            data_quality_notes=f"GrizzlySMS getPrices 共 {len(rows)} 条有货通道（币种已核准为 USD），保留高可用前 {len(offers)} 条",
            fetched_at=now,
        )


class AiraloAdapter(BaseSourceAdapter):
    """Airalo 全球 eSIM：调用官方公开 REST API `/api/v2/countries?type=popular` 与国家详情拉取 eSIM 套餐。"""

    meta = SourceMeta(
        source_id="airalo",
        display_name="Airalo eSIM (airalo.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://www.airalo.com",
        monetization_mode="cps_affiliate",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="全球主流旅游 eSIM（10% CPS）；官方 /api/v2/countries 免鉴权直接返回各地套餐价与流量。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        list_resp = client.get("https://www.airalo.com/api/v2/countries?type=popular", use_proxy=True)
        if not list_resp.ok:
            return self.result_from_http_failure(list_resp, method="json_api")
        try:
            countries = json.loads(list_resp.text)
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=list_resp.used_proxy,
                http_status=list_resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"Airalo countries JSON 解析失败: {exc}",
            )

        slugs = [str(c.get("slug")) for c in (countries if isinstance(countries, list) else []) if isinstance(c, dict) and c.get("slug")]
        # 取前 15 个热门目的地国家，防止单源发起数百次 HTTP 请求过重
        target_slugs = slugs[:15]
        offers: list[SupplyOffer] = []

        def _fetch_country(slug: str) -> list[SupplyOffer]:
            out: list[SupplyOffer] = []
            c = SupplyHttpClient(timeout=12.0, max_retries=1) if isinstance(client, SupplyHttpClient) else None
            active_c = c if c is not None else client
            try:
                r = active_c.get(f"https://www.airalo.com/api/v2/countries/{slug}", use_proxy=True)
                if not r.ok:
                    return out
                data = json.loads(r.text)
                country_title = clean_text(data.get("title") or slug)
                for pkg in data.get("packages") or []:
                    if not isinstance(pkg, dict) or not pkg.get("id"):
                        continue
                    pv = pkg.get("price")
                    try:
                        price_val = float(pv) if pv is not None else None
                    except (TypeError, ValueError):
                        price_val = None
                    if price_val is None or price_val <= 0:
                        continue
                    op_obj = pkg.get("operator") if isinstance(pkg.get("operator"), dict) else {}
                    op_title = clean_text(op_obj.get("title") or "")
                    op_img = op_obj.get("image") if isinstance(op_obj.get("image"), dict) else {}
                    cover = str(op_img.get("url") or "")
                    networks = [
                        f"{n.get('network')} ({n.get('service_type') or ''})".strip()
                        for n in (op_obj.get("networks") or [])
                        if isinstance(n, dict) and n.get("network")
                    ]
                    op_info = [clean_text(x) for x in (op_obj.get("info") or []) if clean_text(x)]
                    air_sections: list[str] = []
                    air_kv = format_kv_markdown(
                        "eSIM 套餐与使用限制",
                        [
                            ("覆盖国家/地区", country_title),
                            ("运营商", op_title),
                            ("流量额度", pkg.get("data")),
                            ("有效期", pkg.get("validity") or (f"{pkg.get('day')} 天" if pkg.get("day") else "")),
                            ("语音 / 短信支持", f"通话: {pkg.get('voice') or '无'} / 短信: {pkg.get('text') or '无'}"),
                            ("支持网络", networks),
                            ("激活策略", op_obj.get("activation_policy")),
                            ("购买后最晚激活天数", f"{op_obj.get('activate_until_days')} 天" if op_obj.get("activate_until_days") else ""),
                            ("需开启数据漫游", op_obj.get("data_roaming") if "data_roaming" in op_obj else None),
                            ("需实名认证 (KYC)", bool(int(op_obj.get("is_kyc_verify") or 0)) if "is_kyc_verify" in op_obj else None),
                            ("支持线上充值续费", op_obj.get("rechargeability") if "rechargeability" in op_obj else None),
                            ("APN 设置", op_obj.get("apn_single") or op_obj.get("apn_type")),
                            ("简明提示", pkg.get("short_info")),
                            ("公平使用政策", pkg.get("fair_usage_policy")),
                            ("其他备注", op_obj.get("other_info") or pkg.get("note")),
                        ],
                    )
                    if air_kv:
                        air_sections.append(air_kv)
                    if op_info:
                        air_sections.append("#### 运营商官方说明\n" + "\n".join(f"- {ln}" for ln in op_info))
                    out.append(
                        self.make_offer(
                            external_id=str(pkg["id"]),
                            title=f"Airalo {country_title} eSIM - {clean_text(pkg.get('title'))}",
                            fetched_at=now,
                            summary=f"运营商 {op_title or '-'} | 流量 {pkg.get('data', '-')} | 有效期 {pkg.get('day', '-')} 天",
                            raw_category=f"{country_title} eSIM",
                            category="esim_travel",
                            price=price_val,
                            price_text=f"${price_val:g}",
                            currency="USD",
                            billing_cycle=f"{pkg.get('day')}d" if pkg.get("day") else "",
                            in_stock=not bool((pkg.get("purchase_blocked") or {}).get("value")),
                            delivery_mode="cps_redirect",
                            url=f"https://www.airalo.com/{slug}-esim",
                            cover=cover,
                            detail_markdown="\n\n".join(air_sections),
                            tags=[country_title, op_title] if op_title else [country_title],
                            specs={"data": pkg.get("data"), "days": pkg.get("day"), "operator": op_title},
                        )
                    )
            except Exception:
                pass
            finally:
                if c is not None:
                    c.close()
            return out

        if isinstance(client, SupplyHttpClient):
            with ThreadPoolExecutor(max_workers=6) as pool:
                for chunk in pool.map(_fetch_country, target_slugs):
                    offers.extend(chunk)
        else:
            for s in target_slugs:
                offers.extend(_fetch_country(s))

        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=False,
            method="json_api",
            used_proxy=list_resp.used_proxy,
            http_status=list_resp.status_code,
            data_quality_notes=f"通过 Airalo /api/v2/countries 抓取 {len(target_slugs)} 个热门国家/地区共 {len(offers)} 个 eSIM 套餐",
            fetched_at=now,
        )


def _parse_gogetssl(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 GoGetSSL /dv-ssl/ 等分类表中的证书名称、验证类型与美元年费。"""
    soup = parse_html_soup(resp.text)
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for tr in soup.select("tr"):
        txt = clean_text(tr.get_text(" "))
        if "$" not in txt or len(txt) < 12 or len(txt) > 260:
            continue
        m_price = re.search(r"\$\s*([0-9]+(?:\.[0-9]+)?)", txt)
        if not m_price:
            continue
        pv = float(m_price.group(1))
        if pv <= 0:
            continue
        tds = tr.find_all(["td", "th"])
        raw_name = clean_text(tds[0].get_text(" ") if tds else txt.split("$")[0], max_len=100)
        # 去掉按钮杂词
        title = clean_text(re.sub(r"\b(?:Popular|Item|Details|Order)\b", "", raw_name, flags=re.I), max_len=90)
        if not title or len(title) < 4:
            continue
        ext_id = stable_id("gogetssl", title)
        if ext_id in seen:
            continue
        seen.add(ext_id)
        a = tr.find("a", href=True)
        cell_texts = [clean_text(c.get_text(" ")) for c in tds if clean_text(c.get_text(" "))]
        ssl_detail = format_kv_markdown(
            "SSL 证书明细参数",
            [
                ("证书名称", title),
                ("证书分类路径", resp.final_url or resp.url),
                ("页面表格原始列", " | ".join(cell_texts)),
                ("年费价格", f"${pv:g}/yr"),
            ],
        )
        offers.append(
            adapter.make_offer(
                external_id=ext_id,
                title=title,
                fetched_at=now,
                summary=clean_text(txt, max_len=240),
                raw_category="SSL 证书",
                category="domain_ssl",
                price=pv,
                price_text=f"${pv:g}/yr",
                currency="USD",
                billing_cycle="yearly",
                in_stock=True,
                delivery_mode="auto_api",
                url=urljoin("https://www.gogetssl.com", str(a.get("href") or "/ssl-certificates/")) if a else "https://www.gogetssl.com/ssl-certificates/",
                detail_markdown=ssl_detail,
            )
        )
    return offers


def _parse_bwh(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析搬瓦工 cart.php 表格里的 VPS 配置与多周期美元价格。"""
    soup = parse_html_soup(resp.text)
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for td_price in soup.select("td.pricing"):
        tr = td_price.find_parent("tr")
        if not tr:
            continue
        price_txt = clean_text(td_price.get_text(" "))
        row_txt = clean_text(tr.get_text(" "))
        # 提取首个价格与最高年付价格（如 $49.99 USD Monthly ... $499.99 USD Annually）
        matches = re.findall(r"\$\s*([0-9]+(?:\.[0-9]+)?)\s*USD\s*(Monthly|Quarterly|Semi-Annually|Annually)?", price_txt, re.I)
        if not matches:
            continue
        pv = float(matches[0][0])
        cycle = (matches[0][1] or "monthly").lower()
        info_td = tr.find("td")
        raw_info_lines = [clean_text(ln) for ln in (info_td.get_text("\n") if info_td else row_txt).splitlines() if clean_text(ln)]
        raw_price_lines = [clean_text(ln) for ln in td_price.get_text("\n").splitlines() if clean_text(ln)]
        info_txt = " ".join(raw_info_lines)
        # 取首句或硬件规格前缀作标题
        title_part = info_txt.split("SSD:")[0].strip() if "SSD:" in info_txt else info_txt[:70]
        title = clean_text(title_part or f"BandwagonHost VPS ${pv:g}", max_len=95)
        if len(title) < 4:
            title = f"BandwagonHost KVM VPS (${pv:g}/{cycle})"
        ext_id = stable_id("bwh", title, pv, cycle)
        if ext_id in seen:
            continue
        seen.add(ext_id)
        bwh_sections: list[str] = []
        if raw_info_lines:
            bwh_sections.append("#### 完整硬件配置与套餐特性\n" + "\n".join(f"- {ln}" for ln in raw_info_lines))
        if raw_price_lines:
            bwh_sections.append("#### 可选计费周期报价\n" + "\n".join(f"- {ln}" for ln in raw_price_lines))
        offers.append(
            adapter.make_offer(
                external_id=ext_id,
                title=title,
                fetched_at=now,
                summary=f"{info_txt[:150]} | {price_txt[:80]}",
                raw_category="海外 VPS",
                category="vps_cloud",
                price=pv,
                price_text=f"${pv:g} ({cycle})",
                currency="USD",
                billing_cycle=cycle,
                in_stock=True,
                delivery_mode="cps_redirect",
                url="https://bwh81.net/cart.php",
                detail_markdown="\n\n".join(bwh_sections),
            )
        )
    return offers


def _parse_webshare_or_decodo(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """从 Webshare / Decodo 官网定价页提取真实的代理 IP 单价与流量单价阶梯。"""
    txt = clean_text(parse_html_soup(resp.text).get_text(" "))
    offers: list[SupplyOffer] = []
    sid = adapter.meta.source_id
    if sid == "webshare":
        patterns = [
            ("Webshare Datacenter Proxies (per IP)", r"Datacenter[^$]{0,40}\$\s*([0-9]+(?:\.[0-9]+)?)\s*/\s*IP", "per_ip"),
            ("Webshare ISP Proxies (per IP)", r"ISP[^$]{0,40}\$\s*([0-9]+(?:\.[0-9]+)?)\s*/\s*IP", "per_ip"),
            ("Webshare Rotating Residential (per GB)", r"Residential[^$]{0,40}\$\s*([0-9]+(?:\.[0-9]+)?)\s*/\s*GB", "per_gb"),
        ]
        for label, pat, unit in patterns:
            m = re.search(pat, txt, re.I)
            if m:
                pv = float(m.group(1))
                offers.append(
                    adapter.make_offer(
                        external_id=stable_id("ws", label),
                        title=label,
                        fetched_at=now,
                        summary=f"官方公开起价 ${pv:g} ({unit})",
                        raw_category="海外代理IP",
                        category="proxy_ip",
                        price=pv,
                        price_text=f"${pv:g}",
                        currency="USD",
                        in_stock=True,
                        delivery_mode="cps_redirect",
                        url="https://www.webshare.io/pricing",
                    )
                )
    elif sid == "decodo":
        for m in re.finditer(r"(\$\s*([0-9]+(?:\.[0-9]+)?)\s*/\s*GB\s*(?:\([^)]+\))?)", txt, re.I):
            pv = float(m.group(2))
            label = clean_text(m.group(1))
            ext_id = stable_id("decodo", label)
            if any(o.external_id == ext_id for o in offers):
                continue
            offers.append(
                adapter.make_offer(
                    external_id=ext_id,
                    title=f"Decodo Residential Proxy ({label})",
                    fetched_at=now,
                    summary=f"Decodo (原 Smartproxy) 住宅代理流量单价 {label}",
                    raw_category="海外住宅代理IP",
                    category="proxy_ip",
                    price=pv,
                    price_text=f"${pv:g}/GB",
                    currency="USD",
                    in_stock=True,
                    delivery_mode="cps_redirect",
                    url="https://decodo.com/pricing",
                )
            )
            if len(offers) >= 8:
                break
    return offers


def _parse_adspower(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """仅抽取 AdsPower 真实月付套餐价（排除按环境数单价）。"""
    soup = parse_html_soup(resp.text)
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for card in soup.select("[class*='plan'], [class*='price'], section, div"):
        txt = clean_text(card.get_text(" "))
        if len(txt) < 15 or len(txt) > 500:
            continue
        m = re.search(r"(Professional|Business|专业版|商业版|团队版)[^$]{0,60}\$\s*([0-9]+(?:\.[0-9]+)?)", txt, re.I)
        if not m:
            continue
        plan = m.group(1)
        pv = float(m.group(2))
        if pv < 3:  # 过滤 $0.90 单环境附加包单价
            continue
        if plan in seen:
            continue
        seen.add(plan)
        offers.append(
            adapter.make_offer(
                external_id=stable_id("adspower", plan),
                title=f"AdsPower - {plan}",
                fetched_at=now,
                summary=clean_text(txt, max_len=200),
                raw_category="指纹浏览器",
                category="software",
                price=pv,
                price_text=f"${pv:g}/mo",
                currency="USD",
                billing_cycle="monthly",
                in_stock=True,
                delivery_mode="cps_redirect",
                url="https://www.adspower.net/pricing",
                detail_markdown=html_to_markdown(str(card), base_url="https://www.adspower.net/pricing"),
            )
        )
    return offers


class OnlineSimAdapter(BaseSourceAdapter):
    """OnlineSim（onlinesim.io）：通过公开 `getTariffs.php` 接口拉取多国接码服务单价与库存。"""

    meta = SourceMeta(
        source_id="onlinesim",
        display_name="OnlineSim (onlinesim.io)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://onlinesim.io",
        monetization_mode="resale_api",
        compliance_zone="isolated_grey",
        requires_proxy=True,
        requires_auth=False,
        auth_fields=["api_key"],
        notes="老牌全球多国接码与长租号码平台，/api/getTariffs.php 公开返回服务价格与可用数量（自动下单需配 api_key）。",
    )

    _TOP_COUNTRIES = [
        (1, "US"),
        (44, "UK"),
        (31, "NL"),
        (49, "DE"),
    ]

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        offers: list[SupplyOffer] = []
        seen: set[str] = set()
        last_resp: HttpResponse | None = None

        for cid, cname in self._TOP_COUNTRIES:
            resp = client.get(
                "https://onlinesim.io/api/getTariffs.php",
                params={"lang": "en", "country": cid},
                use_proxy=True,
                timeout=15.0,
            )
            last_resp = resp
            if not resp.ok:
                if cid == self._TOP_COUNTRIES[0][0]:
                    return self.result_from_http_failure(resp, method="json_api")
                continue
            try:
                payload = json.loads(resp.text)
            except Exception:
                continue
            svcs = payload.get("services")
            if not isinstance(svcs, dict):
                continue
            for key, item in svcs.items():
                if not isinstance(item, dict):
                    continue
                svc_name = clean_text(item.get("service") or item.get("slug") or key)
                if not svc_name:
                    continue
                try:
                    pv = float(str(item.get("price") or "0").strip())
                except (TypeError, ValueError):
                    pv = 0.0
                if pv <= 0:
                    continue
                slug = str(item.get("slug") or item.get("id") or key).strip()
                ext_id = f"{cname}:{slug}"
                if ext_id in seen:
                    continue
                seen.add(ext_id)
                try:
                    cnt = int(item.get("count")) if item.get("count") is not None else None
                except (TypeError, ValueError):
                    cnt = None
                offers.append(
                    self.make_offer(
                        external_id=ext_id,
                        title=f"OnlineSim {cname} - {svc_name}",
                        fetched_at=now,
                        summary=f"国家 {cname} | 价格 ${pv:g} USD | 可用库存 {cnt if cnt is not None else '-'}",
                        raw_category="全球接码平台",
                        category="sms_verify",
                        price=pv,
                        price_text=f"${pv:g}",
                        currency="USD",
                        in_stock=(cnt > 0) if cnt is not None else True,
                        stock_count=cnt,
                        delivery_mode="api_call",
                        url="https://onlinesim.io",
                        tags=["onlinesim", cname, slug],
                        specs={"country_id": cid, "country": cname, "slug": slug, "service": svc_name},
                    )
                )

        if not offers and last_resp is not None and not last_resp.ok:
            return self.result_from_http_failure(last_resp, method="json_api")
        return self.make_result(
            status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
            offers=offers,
            is_complete_snapshot=False,
            method="json_api",
            used_proxy=last_resp.used_proxy if last_resp else True,
            http_status=last_resp.status_code if last_resp else None,
            data_quality_notes=f"通过 OnlineSim /api/getTariffs.php 拉取美/英/荷/德共 {len(offers)} 条接码项目实时报价",
            fetched_at=now,
        )


def _parse_herosms(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 HeroSMS 首页 `div.service-card` 公开起价与库存数量。"""
    soup = parse_html_soup(resp.text)
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for card in soup.select("div.service-card"):
        title_el = card.select_one(".service-card__title")
        title = clean_text(title_el.get_text(" ") if title_el else "", max_len=100)
        if not title or title.lower() in seen:
            continue
        txt = clean_text(card.get_text(" "))
        pv, pm, cur, pt = parse_price_and_currency(txt, default_currency="USD")
        if pv is None or pv <= 0:
            continue
        seen.add(title.lower())
        m_cnt = re.search(r"(\d+)\s*(?:个|pcs)", txt)
        cnt = int(m_cnt.group(1)) if m_cnt else None
        offers.append(
            adapter.make_offer(
                external_id=stable_id("herosms", title),
                title=f"HeroSMS - {title}",
                fetched_at=now,
                summary=clean_text(txt, max_len=220),
                raw_category="海外接码平台",
                category="sms_verify",
                price=pv,
                price_max=pm,
                price_text=pt or f"${pv:g}",
                currency=cur or "USD",
                in_stock=(cnt > 0) if cnt is not None else True,
                stock_count=cnt,
                delivery_mode="api_call",
                url="https://hero-sms.com",
            )
        )
    return offers


def _parse_smspva(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 SMSPVA 首页 `a.item-c__box` 各国家接码最低美元起价。"""
    soup = parse_html_soup(resp.text)
    base_url = resp.final_url or "https://smspva.com"
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for box in soup.select("a.item-c__box"):
        h5 = box.select_one("h5")
        country = clean_text(h5.get_text(" ") if h5 else "", max_len=80)
        if not country or country.lower() in seen:
            continue
        p_el = box.select_one(".item-c__price")
        pv, pm, cur, pt = parse_price_and_currency(
            clean_text(p_el.get_text(" ") if p_el else box.get_text(" ")),
            default_currency="USD",
        )
        if pv is None or pv <= 0:
            continue
        seen.add(country.lower())
        href = str(box.get("href") or "").strip()
        offers.append(
            adapter.make_offer(
                external_id=stable_id("smspva", country),
                title=f"SMSPVA {country}",
                fetched_at=now,
                summary=f"SMSPVA {country} 接码起价 ${pv:g} USD",
                raw_category="全球实卡接码",
                category="sms_verify",
                price=pv,
                price_max=pm,
                price_text=pt or f"${pv:g}",
                currency=cur or "USD",
                in_stock=True,
                delivery_mode="api_call",
                url=urljoin(base_url, href) if href else base_url,
            )
        )
    return offers


def _parse_textverified(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """解析 TextVerified 首页 `article.plan` 美国物理 SIM 接码/租号方案价。"""
    soup = parse_html_soup(resp.text)
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for plan in soup.select("article.plan"):
        h3 = plan.select_one("h3")
        title = clean_text(h3.get_text(" ").lstrip("✓ ") if h3 else "", max_len=80)
        if not title or title.lower() in seen:
            continue
        p_el = plan.select_one(".price")
        pv, pm, cur, pt = parse_price_and_currency(
            clean_text(p_el.get_text(" ") if p_el else plan.get_text(" ")),
            default_currency="USD",
        )
        if pv is None or pv <= 0:
            continue
        seen.add(title.lower())
        offers.append(
            adapter.make_offer(
                external_id=stable_id("textverified", title),
                title=f"TextVerified - {title}",
                fetched_at=now,
                summary=clean_text(plan.get_text(" "), max_len=240),
                raw_category="美国物理SIM接码",
                category="sms_verify",
                price=pv,
                price_max=pm,
                price_text=pt or f"${pv:g}",
                currency=cur or "USD",
                in_stock=True,
                delivery_mode="api_call",
                url="https://www.textverified.com",
            )
        )
    return offers


class LinodeAdapter(BaseSourceAdapter):
    """Akamai / Linode：通过官方公开 `/v4/linode/types` JSON API 拉取全量云主机月/小时定价。"""

    meta = SourceMeta(
        source_id="linode",
        display_name="Akamai Linode (linode.com)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://www.linode.com/pricing/",
        monetization_mode="cps_affiliate",
        compliance_zone="compliant",
        requires_proxy=True,
        notes="老牌海外 VPS 云主机，/v4/linode/types 免登返回全量实例规格与美元月/小时报价。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        now = utc_now_iso()
        resp = client.get("https://api.linode.com/v4/linode/types", use_proxy=True, timeout=15.0)
        if not resp.ok:
            return self.result_from_http_failure(resp, method="json_api")
        try:
            items = json.loads(resp.text).get("data") or []
        except Exception as exc:
            return self.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                used_proxy=resp.used_proxy,
                http_status=resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"Linode /v4/linode/types 解析失败: {exc}",
            )

        offers: list[SupplyOffer] = []
        for it in items:
            if not isinstance(it, dict) or not it.get("id"):
                continue
            eid = str(it["id"]).strip()
            label = clean_text(it.get("label") or eid)
            p_obj = it.get("price") if isinstance(it.get("price"), dict) else {}
            try:
                monthly = float(p_obj.get("monthly") or 0)
            except (TypeError, ValueError):
                monthly = 0.0
            if monthly <= 0:
                continue
            hourly = p_obj.get("hourly")
            gpus = int(it.get("gpus") or 0)
            mem_gb = round(float(it.get("memory") or 0) / 1024.0, 1)
            disk_gb = round(float(it.get("disk") or 0) / 1024.0, 1)
            vcpus = it.get("vcpus")
            cls = clean_text(it.get("class") or "standard")
            offers.append(
                self.make_offer(
                    external_id=eid,
                    title=f"Linode {label} ({cls})",
                    fetched_at=now,
                    summary=f"${monthly:g}/mo | {vcpus or '-'} vCPU | {mem_gb:g}GB RAM | {disk_gb:g}GB SSD",
                    raw_category="海外云主机VPS",
                    category="gpu_compute" if gpus > 0 else "vps_cloud",
                    price=monthly,
                    price_text=f"${monthly:g}/mo",
                    currency="USD",
                    billing_cycle="monthly",
                    in_stock=True,
                    delivery_mode="cps_redirect",
                    url="https://www.linode.com/pricing/",
                    specs={
                        "hourly_usd": hourly,
                        "memory_mb": it.get("memory"),
                        "disk_mb": it.get("disk"),
                        "transfer_gb": it.get("transfer"),
                        "vcpus": vcpus,
                        "gpus": gpus,
                        "class": cls,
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
            data_quality_notes=f"通过 Linode /v4/linode/types 获取 {len(offers)} 款官方云主机实例",
            fetched_at=now,
        )


def register_section6(registry: AdapterRegistry) -> None:
    """注册分区 6 全部适配器（44 个来源）。"""
    registry.register(VultrAdapter())
    registry.register(PorkbunAdapter())
    registry.register(FiveSimAdapter())
    registry.register(GrizzlySmsAdapter())
    registry.register(AiraloAdapter())

    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="gogetssl",
                display_name="GoGetSSL (gogetssl.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://www.gogetssl.com/ssl-certificates/",
                monetization_mode="resale_api",
                compliance_zone="compliant",
                requires_proxy=True,
                notes="完整 RESTful API + WHMCS 插件支持自动下单签发证书；抓 /dv-ssl/ /ov-ssl/ /ev-ssl/ /wildcard-ssl/ 价格表。",
            ),
            target_urls=[
                "https://www.gogetssl.com/dv-ssl/",
                "https://www.gogetssl.com/ov-ssl/",
                "https://www.gogetssl.com/ev-ssl/",
                "https://www.gogetssl.com/wildcard-ssl/",
            ],
            category="domain_ssl",
            default_currency="USD",
            custom_parser=_parse_gogetssl,
        )
    )
    registry.register(
        PricingPageAdapter(
            SourceMeta(
                source_id="bandwagonhost",
                display_name="搬瓦工 BandwagonHost (bwh81.net)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://bwh81.net/cart.php",
                monetization_mode="cps_affiliate",
                compliance_zone="compliant",
                requires_proxy=True,
                notes="22% 循环佣金，$0.01 起提，个人免网站免 KYC 直开。",
            ),
            target_urls=["https://bwh81.net/cart.php"],
            category="vps_cloud",
            default_currency="USD",
            custom_parser=_parse_bwh,
        )
    )
    registry.register(
        CredentialOrProbeAdapter(
            SourceMeta(
                source_id="west_cn",
                display_name="西部数码 (west.cn)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://www.west.cn/services/domain/",
                monetization_mode="resale_api",
                compliance_zone="compliant",
                requires_auth=True,
                auth_fields=["username", "api_password"],
                notes="域名注册表由前端脚本渲染（启用良性 SPA 提取公开首年价）；完整代理价需调 V2/V3 API。",
            ),
            requirements_to_unblock="在西部数码注册实名并开通 API 接口，配置 username 与 api_password 后拉取真实各后缀代理价。",
            default_blocker_status=FetchStatus.NO_PUBLIC_CATALOG,
            allow_spa_render=True,
            use_generic_pricing_fallback=True,
            default_category="domain_ssl",
            default_currency="CNY",
        )
    )

    pricing_sites = [
        # 国内云 & 金融收款（非稀缺品，归入 commodity_excluded）
        ("rainyun", "雨云 (rainyun.com)", "https://www.rainyun.com", False, "CNY", "vps_cloud", "cps_affiliate", "core_high_value", "", "api.v2.rainyun.com 支持 API 查购实例（需先查询产品列表参数）。", True, None),
        ("aliyun", "阿里云 (aliyun.com)", "https://www.aliyun.com/product/ecs", False, "CNY", "vps_cloud", "cps_affiliate", "commodity_excluded", "常规大厂原价云首页无结构化折扣 SKU，需云大使后台活动页选品", "云大使最高 35%~45% 现金。", True, None),
        ("tencent_cloud", "腾讯云 (cloud.tencent.com)", "https://cloud.tencent.com/product/cvm", False, "CNY", "vps_cloud", "cps_affiliate", "commodity_excluded", "常规大厂云产品首页无结构化折扣价", "20%~35% CPS。", True, None),
        ("qiniu", "七牛云 (qiniu.com)", "https://www.qiniu.com/prices", False, "CNY", "vps_cloud", "cps_affiliate", "commodity_excluded", "云存储官方按量计费大路服务，非低价稀缺货源", "25%~35% 免税月结。", True, None),
        ("wise", "Wise (wise.com)", "https://wise.com", True, "USD", "cps_promo", "cps_affiliate", "commodity_excluded", "跨境汇款金融工具推广（非虚拟商品报价源）", "个人 $10 / 企业 $50，365 天 Cookie。", False, None),
        ("payoneer", "Payoneer (payoneer.com)", "https://www.payoneer.com", True, "USD", "cps_promo", "cps_affiliate", "commodity_excluded", "跨境收款工具推广（非虚拟商品报价源）", "$25+ CPA。", False, None),
        # 海外 VPS / 域名 / CDN
        ("cloudcone", "CloudCone (cloudcone.com)", "https://cloudcone.com/vps/", True, "USD", "vps_cloud", "cps_affiliate", "core_high_value", "", "低价海外 KVM VPS。", False, None),
        ("hostinger", "Hostinger (hostinger.com)", "https://www.hostinger.com/pricing", True, "USD", "vps_cloud", "cps_affiliate", "core_high_value", "", "高转化虚拟主机与 VPS。", False, None),
        ("bunny_net", "Bunny.net (bunny.net)", "https://bunny.net/pricing/", True, "USD", "vps_cloud", "cps_affiliate", "core_high_value", "", "CDN 与对象存储按量付费。", False, None),
        ("shopify", "Shopify (shopify.com)", "https://www.shopify.com/pricing", True, "USD", "vps_cloud", "cps_affiliate", "core_high_value", "", "独立站建站平台高 CPA。", True, None),
        ("racknerd", "RackNerd (racknerd.com)", "https://www.racknerd.com/BlackFriday/", True, "USD", "vps_cloud", "cps_affiliate", "core_high_value", "", "15% 循环佣金免审核直开（实测受 Cloudflare 拦截）。", False, None),
        ("dmit", "DMIT (dmit.io)", "https://www.dmit.io/pages/pricing", True, "USD", "vps_cloud", "cps_affiliate", "core_high_value", "", "高端 CN2 GIA VPS（实测受 Cloudflare 拦截）。", False, None),
        ("contabo", "Contabo (contabo.com)", "https://contabo.com/en/vps/", True, "EUR", "vps_cloud", "cps_affiliate", "core_high_value", "", "高性价比大盘鸡（实测受 Cloudflare 拦截）。", False, None),
        ("namecheap", "Namecheap (namecheap.com)", "https://www.namecheap.com/domains/registration/", True, "USD", "domain_ssl", "cps_affiliate", "core_high_value", "", "实测受 Cloudflare 拦截。", False, None),
        ("namesilo", "NameSilo (namesilo.com)", "https://www.namesilo.com/pricing", True, "USD", "domain_ssl", "cps_affiliate", "core_high_value", "", "实测受 Cloudflare 拦截。", False, None),
        # 海外代理 IP
        ("proxy_seller", "Proxy-Seller (proxy-seller.com)", "https://proxy-seller.com/pricing/", True, "USD", "proxy_ip", "resale_api", "core_high_value", "", "有算价与自动下单购买代理 IP 的 API。", False, None),
        ("decodo", "Decodo 原Smartproxy (decodo.com)", "https://decodo.com/pricing", True, "USD", "proxy_ip", "cps_affiliate", "core_high_value", "", "最高 50% 代理分润。", False, _parse_webshare_or_decodo),
        ("webshare", "Webshare (webshare.io)", "https://www.webshare.io/pricing", True, "USD", "proxy_ip", "cps_affiliate", "core_high_value", "", "首月 50% + 10% 循环周结（提现需 ID KYC）。", False, _parse_webshare_or_decodo),
        ("brightdata", "Bright Data (brightdata.com)", "https://brightdata.com/pricing", True, "USD", "proxy_ip", "cps_affiliate", "core_high_value", "", "企业级数据采集代理。", True, None),
        ("oxylabs", "Oxylabs (oxylabs.io)", "https://oxylabs.io/pricing", True, "USD", "proxy_ip", "cps_affiliate", "core_high_value", "", "企业级住宅代理。", True, None),
        ("iproyal", "IPRoyal (iproyal.com)", "https://iproyal.com/pricing/", True, "USD", "proxy_ip", "cps_affiliate", "core_high_value", "", "实测易遇 Cloudflare 403。", False, None),
        ("lunaproxy", "LunaProxy (lunaproxy.com)", "https://www.lunaproxy.com/pricing/", True, "USD", "proxy_ip", "cps_affiliate", "core_high_value", "", "海外住宅代理。", False, None),
        # 指纹浏览器 / 云手机 / 远控
        ("adspower", "AdsPower (adspower.net)", "https://www.adspower.net/pricing", False, "USD", "software", "cps_affiliate", "core_high_value", "", "最高 30% 循环分成。", False, None),
        ("bitbrowser", "比特浏览器 (bitbrowser.cn)", "https://www.bitbrowser.cn/price", False, "CNY", "software", "cps_affiliate", "core_high_value", "", "永久分成（价格由前端动态渲染）。", True, None),
        ("ziniao", "紫鸟浏览器 (ziniao.com)", "https://www.ziniao.com", False, "CNY", "software", "cps_affiliate", "core_high_value", "", "跨境电商浏览器，首单 ¥30。", True, None),
        ("morelogin", "MoreLogin (morelogin.com)", "https://www.morelogin.com/pricing/", True, "USD", "software", "cps_affiliate", "core_high_value", "", "跨境指纹浏览器。", True, None),
        ("dolphin_anty", "Dolphin{anty} (dolphin-anty.com)", "https://dolphin-anty.com/en/pricing/", True, "USD", "software", "cps_affiliate", "core_high_value", "", "海外指纹浏览器。", False, None),
        ("ldcloud", "雷电云手机 (ldcloud.net)", "https://www.ldcloud.net", False, "CNY", "software", "cps_affiliate", "core_high_value", "", "云手机套餐。", True, None),
        ("hongshouzhi", "红手指 (gc.com.cn)", "https://www.gc.com.cn", False, "CNY", "software", "cps_affiliate", "core_high_value", "", "云手机套餐。", True, None),
        ("todesk", "ToDesk (todesk.com)", "https://www.todesk.com/price.html", False, "CNY", "software", "cps_affiliate", "core_high_value", "", "远程控制专业版。", True, None),
        ("sunlogin", "向日葵 (sunlogin.oray.com)", "https://sunlogin.oray.com/price", False, "CNY", "software", "cps_affiliate", "core_high_value", "", "远程控制软件。", True, None),
        # 旅游 eSIM & 行情
        ("holafly", "Holafly eSIM (esim.holafly.com)", "https://esim.holafly.com", True, "USD", "esim_travel", "cps_affiliate", "core_high_value", "", "不限流量旅游 eSIM。", True, None),
        ("saily", "Saily eSIM (saily.com)", "https://saily.com", True, "USD", "esim_travel", "cps_affiliate", "core_high_value", "", "实测受 Cloudflare 拦截。", False, None),
        ("tradingview", "TradingView (tradingview.com)", "https://www.tradingview.com/pricing/", True, "USD", "software", "cps_affiliate", "core_high_value", "", "$10~$400 CPA。", False, None),
    ]
    for sid, name, url, px, cur, cat, mode, tier, ex_reason, note, spa, parser in pricing_sites:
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
                    default_enabled=(tier == "core_high_value"),
                    value_tier=tier,
                    exclusion_reason=ex_reason,
                    requires_proxy=px,
                    notes=note,
                ),
                target_urls=[url],
                category=cat,
                default_currency=cur,
                allow_spa_render=spa,
                custom_parser=parser,
            )
        )

    for sid, name, url, af, req, pub_parser, spa in [
        ("herosms", "HeroSMS (hero-sms.com)", "https://hero-sms.com", ["api_key"],
         "注册 HeroSMS 账户领取 API Key 并调用标准 action=getPrices/getNumber 接口（已先抓首页公开起价）。", _parse_herosms, True),
        ("sms_man", "SMS-Man (sms-man.com)", "https://sms-man.com", ["token"],
         "在 SMS-Man 注册获取 token 后调用 /control/get-prices。", None, False),
        ("smspva", "SMSPVA (smspva.com)", "https://smspva.com", ["apikey"],
         "在 SMSPVA 注册并获取 apikey 调用 priemnik.php 读价与取号（已先抓首页 60+ 国家起价）。", _parse_smspva, False),
    ]:
        registry.register(
            CredentialOrProbeAdapter(
                SourceMeta(
                    source_id=sid,
                    display_name=name,
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=url,
                    monetization_mode="resale_api",
                    compliance_zone="isolated_grey",
                    requires_proxy=True,
                    requires_auth=True,
                    auth_fields=af,
                    notes="接码平台，须选 Non-VoIP 通道并与主资产隔离。",
                ),
                requirements_to_unblock=req,
                public_parser=pub_parser,
                allow_spa_render=spa,
                use_generic_pricing_fallback=True,
                default_category="sms_verify",
                default_currency="USD",
            )
        )

    # 美国物理 SIM 非 VoIP 及欧洲/全球低价接码平台（已接公开报价/API 解析）
    registry.register(OnlineSimAdapter())
    registry.register(LinodeAdapter())
    for sid, name, url, cur, cat, mode, notes in [
        ("digitalocean", "DigitalOcean (digitalocean.com)", "https://www.digitalocean.com/pricing/droplets", "USD", "vps_cloud", "cps_affiliate", "全球开发者主流 VPS 云（$200/$25 CPS 与官方定价参考）。"),
        ("hetzner", "Hetzner Cloud (hetzner.com)", "https://www.hetzner.com/cloud", "EUR", "vps_cloud", "cps_affiliate", "欧洲极高性价比 VPS 与独立服务器官方价格目录。"),
        ("mobimatter", "MobiMatter eSIM (mobimatter.com)", "https://mobimatter.com", "USD", "esim_travel", "resale_manual", "全球超低价 eSIM 卡聚合成交市场（含香港/美日欧大流量卡）。"),
        ("esimdb", "eSIMDB (esimdb.com)", "https://esimdb.com", "USD", "esim_travel", "radar_reference", "全球上千家 eSIM 套餐实时比价聚合雷达。"),
    ]:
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
                    requires_proxy=True,
                    notes=notes,
                ),
                target_urls=[url],
                category=cat,
                default_currency=cur,
                allow_spa_render=True,
            )
        )
    for sid, name, url, af, cur, pub_parser, spa, notes in [
        ("textverified", "TextVerified (textverified.com)", "https://www.textverified.com", ["api_key"], "USD", _parse_textverified, False,
         "美国纯物理 SIM 非 VoIP 接码王（DaisySMS 停运后过 OpenAI/Claude 严风控首选）。"),
        ("juicysms", "JuicySMS (juicysms.com)", "https://juicysms.com", ["api_key"], "EUR", None, True,
         "欧美低价临时实卡接码 API，收不到码不扣费（公开页从 €0.50 起）。"),
    ]:
        registry.register(
            CredentialOrProbeAdapter(
                SourceMeta(
                    source_id=sid,
                    display_name=name,
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=url,
                    monetization_mode="resale_api",
                    compliance_zone="isolated_grey",
                    requires_proxy=True,
                    requires_auth=True,
                    auth_fields=af,
                    notes=notes,
                ),
                requirements_to_unblock=f"在 {url} 注册充值并配置 {', '.join(af)} 可调全自动 API；已先抽取公开定价供比对。",
                public_parser=pub_parser,
                allow_spa_render=spa,
                use_generic_pricing_fallback=True,
                default_category="sms_verify",
                default_currency=cur,
            )
        )
