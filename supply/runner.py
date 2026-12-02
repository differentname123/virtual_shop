# -*- coding: utf-8 -*-
"""Layer 1 调度执行引擎与全量数据源实证报告生成器。"""
from __future__ import annotations

import logging
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Optional

from core.logging_utils import format_exc_summary
from supply.base import BaseSourceAdapter, utc_now_iso
from supply.http_client import SupplyHttpClient
from supply.quality_filter import filter_competitive_offers
from supply.registry import AdapterRegistry
from supply.schema import (
    FetchStatus,
    RunSummary,
    SourceFetchResult,
    SourceStatusRecord,
    SupplyOffer,
)
from supply.store import SupplyStore

logger = logging.getLogger("virtual_shop.supply.runner")

_COVERAGE_FIELDS = ("price", "currency", "url", "in_stock", "warranty", "summary", "shop_name", "specs")
# 允许保留官方真实免费档位（price=0.0）的数据源（其余数据源默认要求 price > 0 才有价格竞争力）
_ALLOW_ZERO_PRICE_SOURCES = frozenset({"vultr", "siliconflow", "porkbun"})


def _compute_offer_stats(offers: list[SupplyOffer]) -> tuple[dict[str, float], str, list[str], list[str]]:
    """计算字段覆盖率、价格区间摘要、币种列表与类目列表。"""
    if not offers:
        return ({f: 0.0 for f in _COVERAGE_FIELDS}, "", [], [])

    total = len(offers)
    coverage: dict[str, float] = {}
    for field_name in _COVERAGE_FIELDS:
        filled = 0
        for offer in offers:
            val = getattr(offer, field_name)
            if field_name in ("price", "in_stock"):
                if val is not None:
                    filled += 1
            elif val:
                filled += 1
        coverage[field_name] = round(filled * 100.0 / total, 1)

    currencies = sorted({o.currency for o in offers if o.currency})
    categories = sorted({o.category for o in offers if o.category})

    priced_by_cur: dict[str, list[float]] = {}
    for o in offers:
        if o.price is not None:
            cur = o.currency or "UNKNOWN"
            priced_by_cur.setdefault(cur, []).append(o.price)

    parts: list[str] = []
    for cur in sorted(priced_by_cur.keys()):
        vals = priced_by_cur[cur]
        parts.append(f"{cur}: {min(vals):g} ~ {max(vals):g} ({len(vals)}条)")
    price_range_summary = " | ".join(parts)
    return (coverage, price_range_summary, currencies, categories)


def _compact_sample(offer: SupplyOffer) -> dict[str, Any]:
    return {
        "external_id": offer.external_id,
        "title": offer.title,
        "category": offer.category,
        "price": offer.price,
        "price_max": offer.price_max,
        "currency": offer.currency,
        "in_stock": offer.in_stock,
        "shop_name": offer.shop_name,
        "warranty": offer.warranty,
        "url": offer.url,
    }


def _execute_single_adapter(
    adapter: BaseSourceAdapter,
    cfg: dict[str, Any],
    *,
    timeout: float = 15.0,
) -> SourceFetchResult:
    """在独立故障域与独立 HTTP 会话内运行单个适配器，捕获所有未处理异常。"""
    started = time.perf_counter()
    client = SupplyHttpClient(timeout=timeout)
    try:
        result = adapter.fetch(client, cfg)
        result.duration_ms = int((time.perf_counter() - started) * 1000)
        if not result.fetched_at:
            result.fetched_at = utc_now_iso()
        return result
    except Exception as exc:
        logger.warning("Adapter %s failed: %s", adapter.meta.source_id, format_exc_summary(exc))
        return adapter.make_result(
            status=FetchStatus.ERROR,
            method="error",
            duration_ms=int((time.perf_counter() - started) * 1000),
            blocker_type=type(exc).__name__,
            blocker_detail=format_exc_summary(exc),
            requirements_to_unblock="检查适配器解析逻辑或上游接口变更。",
        )
    finally:
        client.close()


def run_ingestion(
    registry: AdapterRegistry,
    store: Optional[SupplyStore],
    *,
    sources: Optional[list[str]] = None,
    sections: Optional[list[int]] = None,
    exclude: Optional[list[str]] = None,
    include_disabled: bool = False,
    compliance_zone: Optional[str] = None,
    value_tier: Optional[str] = "core_high_value",
    dry_run: bool = False,
    workers: int = 4,
    timeout: float = 15.0,
    progress_cb: Optional[Any] = None,
) -> tuple[RunSummary, list[SourceStatusRecord]]:
    """按筛选条件执行适配器抓取并写入 MongoDB，严格隔离单源故障与选品过滤。"""
    started_iso = utc_now_iso()
    t0 = time.perf_counter()
    run_id = uuid.uuid4().hex[:12]

    adapters = registry.select(
        sources=sources,
        sections=sections,
        exclude=exclude,
        include_disabled=include_disabled,
        compliance_zone=compliance_zone,
        value_tier=value_tier if sources is None else "all",
    )

    if not dry_run and store is not None:
        store.ping()
        store.ensure_indexes()

    results_by_id: dict[str, SourceFetchResult] = {}
    cfgs_by_id = {a.meta.source_id: registry.source_config(a) for a in adapters}

    max_workers = max(1, min(int(workers), max(1, len(adapters))))
    if max_workers == 1 or len(adapters) <= 1:
        for idx, adapter in enumerate(adapters, 1):
            sid = adapter.meta.source_id
            res = _execute_single_adapter(adapter, cfgs_by_id[sid], timeout=timeout)
            results_by_id[sid] = res
            if progress_cb:
                progress_cb(idx, len(adapters), res)
    else:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            future_map = {
                pool.submit(_execute_single_adapter, adapter, cfgs_by_id[adapter.meta.source_id], timeout=timeout): adapter
                for adapter in adapters
            }
            done_count = 0
            for fut in as_completed(future_map):
                done_count += 1
                res = fut.result()
                results_by_id[res.meta.source_id] = res
                if progress_cb:
                    progress_cb(done_count, len(adapters), res)

    records: list[SourceStatusRecord] = []
    status_counter: Counter[str] = Counter()
    total_fetched = 0
    total_upserted = 0

    for adapter in adapters:
        sid = adapter.meta.source_id
        res = results_by_id[sid]
        meta = adapter.meta
        enabled_effective = bool(cfgs_by_id[sid].get("enabled", meta.default_enabled))

        # 统一执行高竞争力与纯净度闸门：剔除无价/引流教程/模板/日常大路货
        raw_fetched_count = len(res.offers)
        filtered_out = res.filtered_out_count
        if res.offers:
            clean_offers, dropped_here = filter_competitive_offers(
                res.offers,
                allow_zero_price=(sid in _ALLOW_ZERO_PRICE_SOURCES),
            )
            filtered_out += dropped_here
            res.offers = clean_offers
            if raw_fetched_count > 0 and not clean_offers and res.status in (FetchStatus.OK, FetchStatus.PARTIAL):
                res.status = FetchStatus.NO_PUBLIC_CATALOG
                res.is_complete_snapshot = False
                res.blocker_type = "filtered_to_empty"
                res.blocker_detail = f"原始抓到 {raw_fetched_count} 条，经去噪/高竞争力过滤后全部淘汰（无有效带价虚拟品）"

        upserted = 0
        deactivated = 0
        active_db = 0

        if not dry_run and store is not None:
            if res.status in (FetchStatus.OK, FetchStatus.PARTIAL) and res.offers:
                # 仅当状态为 OK 且为完整快照时下线失踪条目；PARTIAL 或异常源严禁误伤已有数据
                should_deactivate = bool(res.status == FetchStatus.OK and res.is_complete_snapshot)
                upserted, deactivated = store.upsert_offers(
                    sid,
                    res.offers,
                    deactivate_missing=should_deactivate,
                )
            active_db = store.count_active_offers(sid)

        coverage, price_summary, currencies, cats = _compute_offer_stats(res.offers)
        record = SourceStatusRecord(
            source_id=meta.source_id,
            display_name=meta.display_name,
            section=meta.section,
            section_name=meta.section_name,
            homepage=meta.homepage,
            monetization_mode=meta.monetization_mode,
            compliance_zone=meta.compliance_zone,
            default_enabled=meta.default_enabled,
            enabled_effective=enabled_effective,
            value_tier=meta.value_tier,
            exclusion_reason=meta.exclusion_reason,
            requires_proxy=meta.requires_proxy,
            requires_auth=meta.requires_auth,
            auth_fields=list(meta.auth_fields),
            notes=meta.notes,
            status=res.status,
            method=res.method,
            used_proxy=res.used_proxy,
            http_status=res.http_status,
            duration_ms=res.duration_ms,
            is_complete_snapshot=res.is_complete_snapshot,
            fetched_count=len(res.offers),
            filtered_out_count=filtered_out,
            upserted_count=upserted,
            deactivated_count=deactivated,
            active_db_count=active_db,
            sample_titles=[o.title for o in res.offers[:5]],
            sample_offers=[_compact_sample(o) for o in res.offers[:3]],
            price_range_summary=price_summary,
            currencies=currencies,
            categories_found=cats,
            fields_coverage=coverage,
            blocker_type=res.blocker_type,
            blocker_detail=res.blocker_detail,
            requirements_to_unblock=res.requirements_to_unblock,
            data_quality_notes=res.data_quality_notes,
            fetched_at=res.fetched_at,
        )

        if not dry_run and store is not None:
            store.save_source_status(record)

        records.append(record)
        status_counter[res.status.value] += 1
        total_fetched += len(res.offers)
        total_upserted += upserted

    finished_iso = utc_now_iso()
    summary = RunSummary(
        run_id=run_id,
        started_at=started_iso,
        finished_at=finished_iso,
        duration_ms=int((time.perf_counter() - t0) * 1000),
        dry_run=dry_run,
        total_selected=len(adapters),
        counts_by_status=dict(status_counter),
        total_fetched_offers=total_fetched,
        total_upserted_offers=total_upserted,
        source_ids=[a.meta.source_id for a in adapters],
    )
    if not dry_run and store is not None:
        store.save_run_summary(summary)

    return (summary, records)


def generate_markdown_report(
    store: SupplyStore,
    registry: AdapterRegistry,
    output_path: Path | str,
) -> Path:
    """基于 MongoDB 中持久化的数据源状态与商品聚合统计生成全量实证报告。"""
    store.ping()
    statuses = store.list_source_statuses()
    status_map = {s.source_id: s for s in statuses}
    offer_stats = store.get_offer_stats()

    all_adapters = registry.all_adapters()
    core_adapters = [a for a in all_adapters if a.meta.value_tier == "core_high_value"]
    excluded_adapters = [a for a in all_adapters if a.meta.value_tier == "commodity_excluded"]
    status_counts = Counter(
        (status_map[a.meta.source_id].status.value if a.meta.source_id in status_map else "not_run")
        for a in core_adapters
    )

    lines: list[str] = []
    lines.append("# 上游数据源适配器采集实证与质量分析报告 (`SOURCE_INGESTION_REPORT.md`)")
    lines.append("")
    lines.append(f"> **生成时间（UTC）**：{utc_now_iso()}  ")
    lines.append(
        f"> **数据库**：`{store.config.db}`（商品集合 `{store.config.offers_collection}` / 状态集合 `{store.config.sources_collection}` / 运行记录 `{store.config.runs_collection}`）"
    )
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 一、总览仪表盘")
    lines.append("")
    lines.append(f"- **已注册独立适配器总数**：**{len(all_adapters)}** 个（核心高竞争力虚拟品源 **{len(core_adapters)}** 个 | 已剔除常规日用/大路货源 **{len(excluded_adapters)}** 个）")
    lines.append(f"- **已入库活跃高竞争力商品总数（`supply_offers`, `active=True`）**：**{offer_stats['total_active']}** 条（含历史非活跃总计 {offer_stats['total_all']} 条）")
    lines.append(
        "- **核心源按采集状态分布**："
        + " / ".join(f"`{k}`: **{v}**" for k, v in sorted(status_counts.items()))
    )
    lines.append(
        "- **按合规域分布（活跃商品）**："
        + " / ".join(f"`{d['compliance_zone']}`: **{d['count']}**" for d in offer_stats.get("by_zone", []))
    )
    lines.append("")
    lines.append("### 1.1 按商品归一化类目分布")
    lines.append("")
    lines.append("| 类目 (`category`) | 活跃条目数 |")
    lines.append("| :--- | ---: |")
    for row in offer_stats.get("by_category", []):
        lines.append(f"| `{row['category']}` | {row['count']} |")
    lines.append("")

    lines.append("### 1.2 灵活启停与按源拉取指令速查")
    lines.append("")
    lines.append("```powershell")
    lines.append("# 查看所有已注册适配器及最近一次入库状态")
    lines.append("python -m supply.cli list")
    lines.append("")
    lines.append("# 仅拉取指定数据源（逗号分隔）")
    lines.append("python -m supply.cli fetch --sources openprice,aiapiprice,lizhi,porkbun")
    lines.append("")
    lines.append("# 按大类分组拉取（1~7 对应 UPSTREAM_SOURCES.md 七大类）")
    lines.append("python -m supply.cli fetch --section 1,4 --workers 4")
    lines.append("")
    lines.append("# 永久关闭或开启某个数据源的默认调度（写入 config.local.json）")
    lines.append("python -m supply.cli disable <source_id>")
    lines.append("python -m supply.cli enable <source_id>")
    lines.append("")
    lines.append("# 查看 MongoDB 实时入库统计与重新生成本报告")
    lines.append("python -m supply.cli stats")
    lines.append("python -m supply.cli report")
    lines.append("```")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 二、全量数据源总表（按七大业务分区）")
    lines.append("")
    lines.append("| 分区 | `source_id` | 平台名称 | 状态 | 方式 | 代理 | 活跃入库数 | 变现/合规域 | 瓶颈或数据摘要 |")
    lines.append("| :---: | :--- | :--- | :--- | :--- | :---: | ---: | :--- | :--- |")

    for adapter in core_adapters:
        meta = adapter.meta
        rec = status_map.get(meta.source_id)
        if rec is None:
            lines.append(
                f"| {meta.section} | `{meta.source_id}` | {meta.display_name} | `not_run` | - | "
                f"{'是' if meta.requires_proxy else '否'} | 0 | `{meta.monetization_mode}` / `{meta.compliance_zone}` | 尚未运行 |"
            )
            continue
        summary_cell = (
            rec.price_range_summary
            or rec.data_quality_notes
            or rec.blocker_detail
            or "-"
        ).replace("|", "\\|").replace("\n", " ")
        if len(summary_cell) > 90:
            summary_cell = summary_cell[:87] + "..."
        lines.append(
            f"| {meta.section} | `{meta.source_id}` | {meta.display_name} | `{rec.status.value}` | "
            f"`{rec.method or '-'}` | {'是' if rec.used_proxy else '否'} | {rec.active_db_count} | "
            f"`{meta.monetization_mode}` / `{meta.compliance_zone}` | {summary_cell} |"
        )

    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 三、核心高竞争力数据源逐源实证分析（已获取 vs 未获取卡点）")
    lines.append("")

    current_sec: Optional[int] = None
    for adapter in core_adapters:
        meta = adapter.meta
        if meta.section != current_sec:
            current_sec = meta.section
            lines.append(f"### 分区 {meta.section}：{meta.section_name}")
            lines.append("")

        rec = status_map.get(meta.source_id)
        lines.append(f"#### `{meta.source_id}` — {meta.display_name}")
        lines.append("")
        lines.append(f"- **官网入口**：{meta.homepage}")
        lines.append(
            f"- **默认启用**：`{meta.default_enabled}` | **代理要求**：`{meta.requires_proxy}` | "
            f"**需鉴权**：`{meta.requires_auth}` | **变现模式**：`{meta.monetization_mode}` | **合规域**：`{meta.compliance_zone}`"
        )
        if rec is None:
            lines.append("- **实测结果**：`not_run`（尚未执行）")
            lines.append("")
            continue

        lines.append(
            f"- **实测状态**：`{rec.status.value}` | **采集方式**：`{rec.method or '-'}` | "
            f"**HTTP 状态码**：`{rec.http_status}` | **耗时**：`{rec.duration_ms} ms` | **使用代理**：`{rec.used_proxy}`"
        )
        lines.append(
            f"- **数据规模**：通过筛选入库 **{rec.fetched_count}** 条（过滤掉日用品/无价/引流噪音 {rec.filtered_out_count} 条），"
            f"MongoDB 当前活跃 **{rec.active_db_count}** 条（完整快照=`{rec.is_complete_snapshot}`）"
        )

        if rec.fetched_count > 0:
            cov_str = ", ".join(f"`{k}` {v}%" for k, v in rec.fields_coverage.items())
            lines.append(f"- **覆盖类目**：{', '.join(f'`{c}`' for c in rec.categories_found) or '无'}")
            lines.append(f"- **价格区间与币种**：{rec.price_range_summary or '未标明明确数值价格（仅文本或无公开标价）'}")
            lines.append(f"- **关键字段完整率**：{cov_str}")
            if rec.data_quality_notes:
                lines.append(f"- **数据质量与实操分析**：{rec.data_quality_notes}")
            if rec.sample_offers:
                lines.append("- **入库真实样本（前 3 条）**：")
                for smp in rec.sample_offers[:3]:
                    p_disp = (
                        f"{smp.get('currency', '')} {smp.get('price')}"
                        if smp.get("price") is not None
                        else "未标价"
                    )
                    lines.append(
                        f"  - `{smp.get('external_id')}` | **{smp.get('title')}** | 类目 `{smp.get('category')}` | "
                        f"价格 `{p_disp}` | 质保 `{smp.get('warranty') or '-'}` | {smp.get('url') or '-'}"
                    )
        else:
            lines.append(f"- **未获取卡点类型**：`{rec.blocker_type or 'unknown'}`")
            lines.append(f"- **卡点实测详情**：{rec.blocker_detail or '无公开商品目录'}")
            lines.append(f"- **解锁所需条件 / 信息**：{rec.requirements_to_unblock or '需人工核实官方合作或后台接口'}")
            if rec.auth_fields:
                lines.append(
                    f"- **凭证配置键名**（写入 `config.local.json -> supply.sources.{meta.source_id}`）："
                    + ", ".join(f"`{f}`" for f in rec.auth_fields)
                )
            if rec.data_quality_notes:
                lines.append(f"- **补充说明**：{rec.data_quality_notes}")

        if meta.notes:
            lines.append(f"- **运营与合规备注**：{meta.notes}")
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append(f"## 四、已按选品原则剔除的常规日用品 / 大路货数据源（{len(excluded_adapters)} 个，`commodity_excluded`）")
    lines.append("")
    lines.append("> 按 `BLUEPRINT.md` 第三、八节选品铁律，以下数据源主要供应日常消费品、餐饮外卖券、常规电商大路货、话费油卡或零碎大众服务，默认已关闭采集并从库中清理；如后续特定业务需要，仍可通过 `python -m supply.cli fetch --sources <id>` 单独启用。")
    lines.append("")
    lines.append("| 分区 | `source_id` | 平台名称 | 剔除原因 |")
    lines.append("| :---: | :--- | :--- | :--- |")
    for adapter in excluded_adapters:
        m = adapter.meta
        reason = (m.exclusion_reason or m.notes or "日常消费品/大路货，不符合高信息差选品原则").replace("|", "\\|")
        lines.append(f"| {m.section} | `{m.source_id}` | {m.display_name} | {reason} |")
    lines.append("")

    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return target
