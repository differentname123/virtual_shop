# -*- coding: utf-8 -*-
"""Layer 1 调度执行引擎、逐源异常监测感知、结构化复盘日志与横向对比文档生成器。"""
from __future__ import annotations

import json
import logging
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from core.human_http import SESSION_POOL, diff_http_metrics, format_http_metrics_compact
from core.logging_utils import configure_named_logger, format_exc_summary, is_file_logging_disabled
from core.paths import DEFAULT_LOG_DIR
from core.runtime_io import append_bounded_jsonl, atomic_write_text
from supply.base import BaseSourceAdapter, utc_now_iso
from supply.http_client import SupplyHttpClient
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
_SYNC_LOG_MAX_BYTES = 5 * 1024 * 1024
_SYNC_LOG_BACKUPS = 3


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


def _detect_source_anomalies(
    res: SourceFetchResult,
    prev_rec: Optional[SourceStatusRecord],
) -> list[str]:
    """按客观事实比对本轮结果与上一轮基线，生成逐源异常感知告警。"""
    anomalies: list[str] = []
    fetched = len(res.offers)
    is_healthy_partial = (
        res.status == FetchStatus.PARTIAL
        and fetched > 0
        and not (res.blocker_type or "").strip()
    )
    if res.status != FetchStatus.OK and not is_healthy_partial:
        http_part = f"HTTP={res.http_status}" if res.http_status else "无HTTP状态"
        detail = res.blocker_detail or res.data_quality_notes or res.blocker_type or "未返回成功状态"
        anomalies.append(f"状态异常={res.status.value} ({http_part}): {detail[:120]}")
    if prev_rec is not None:
        if prev_rec.fetched_count >= 5 and fetched == 0 and res.status == FetchStatus.OK:
            anomalies.append(f"突发归零：上次抓到 {prev_rec.fetched_count} 条，本轮抓到 0 条")
        elif prev_rec.fetched_count >= 10 and fetched < prev_rec.fetched_count * 0.5:
            anomalies.append(f"数量骤降：{prev_rec.fetched_count} -> {fetched} 条（跌幅超 50%）")
    return anomalies


def _write_retrospective_logs(
    summary: RunSummary,
    records: list[SourceStatusRecord],
    *,
    http_stats: Optional[dict[str, Any]] = None,
) -> None:
    """把每轮各源拉取实况与异常预警写入滚动日志（含原站 URL 与处理参考，受无盘测试开关约束）。"""
    if summary.dry_run or is_file_logging_disabled():
        return

    sync_logger = configure_named_logger(
        "virtual_shop.supply.sync",
        log_path=DEFAULT_LOG_DIR / "supply_sync.log",
        max_bytes=_SYNC_LOG_MAX_BYTES,
        backup_count=_SYNC_LOG_BACKUPS,
        stream_level=logging.WARNING,
    )
    sync_logger.propagate = False
    http_part = (
        f" | {format_http_metrics_compact(http_stats, duration_ms=summary.duration_ms)}"
        if http_stats
        else ""
    )
    sync_logger.info(
        "[RUN %s] 开始复盘 | 目标源=%d | 总抓=%d | 入库=%d | 耗时=%dms | 状态=%s%s",
        summary.run_id,
        summary.total_selected,
        summary.total_fetched_offers,
        summary.total_upserted_offers,
        summary.duration_ms,
        summary.counts_by_status,
        http_part,
    )
    for r in records:
        delta_str = f"{r.delta_count:+d}" if r.delta_count is not None else "首次"
        base = (
            f"  {r.source_id:<16} | {r.status.value:<17} | 抓={r.fetched_count:<5} (较上轮 {delta_str:>6}) | "
            f"在库={r.active_db_count:<5} | HTTP={str(r.http_status or '-'):<4} | {r.duration_ms:>5}ms | "
            f"{r.method or '-'} | 网址={r.homepage}"
        )
        fail_suffix = f" | 连续失败={r.consecutive_failures}" if r.consecutive_failures > 0 else ""
        if r.anomalies:
            unblock_hint = f" | 排查参考: {r.requirements_to_unblock}" if r.requirements_to_unblock else ""
            sync_logger.warning("%s%s | 原因: %s%s", base, fail_suffix, " ; ".join(r.anomalies), unblock_hint)
        elif fail_suffix:
            unblock_hint = f" | 排查参考: {r.requirements_to_unblock}" if r.requirements_to_unblock else ""
            sync_logger.warning("%s%s%s", base, fail_suffix, unblock_hint)
        elif r.status == FetchStatus.PARTIAL and r.fetched_count > 0 and r.data_quality_notes:
            sync_logger.info("%s | 提示: %s", base, r.data_quality_notes[:120])
        else:
            sync_logger.info(base)

    jsonl_payload = {
        "run_id": summary.run_id,
        "started_at": summary.started_at,
        "finished_at": summary.finished_at,
        "duration_ms": summary.duration_ms,
        "total_selected": summary.total_selected,
        "counts_by_status": summary.counts_by_status,
        "total_fetched_offers": summary.total_fetched_offers,
        "total_upserted_offers": summary.total_upserted_offers,
        "anomalies": summary.anomalies,
        "sources": summary.source_snapshots,
    }
    append_bounded_jsonl(
        DEFAULT_LOG_DIR / "supply_runs.jsonl",
        [json.dumps(jsonl_payload, ensure_ascii=False)],
        max_bytes=_SYNC_LOG_MAX_BYTES,
        backup_count=2,
    )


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
    stale_ttl_hours: float = 48.0,
    progress_cb: Optional[Any] = None,
) -> tuple[RunSummary, list[SourceStatusRecord]]:
    """按筛选条件执行适配器抓取并写入 MongoDB；完整保留原站抓取结果并记录逐源监控异常与复盘日志。"""
    now_dt = datetime.now(timezone.utc).replace(microsecond=0)
    started_iso = now_dt.isoformat()
    t0 = time.perf_counter()
    http_before = SESSION_POOL.metrics_snapshot()
    run_id = uuid.uuid4().hex[:12]

    adapters = registry.select(
        sources=sources,
        sections=sections,
        exclude=exclude,
        include_disabled=include_disabled,
        compliance_zone=compliance_zone,
        value_tier=value_tier if sources is None else "all",
    )

    prev_status_map: dict[str, SourceStatusRecord] = {}
    if not dry_run and store is not None:
        store.ping()
        store.ensure_indexes()
        if hasattr(store, "list_source_statuses"):
            try:
                prev_status_map = {r.source_id: r for r in store.list_source_statuses()}
            except Exception:
                prev_status_map = {}

    results_by_id: dict[str, SourceFetchResult] = {}
    cfgs_by_id = {a.meta.source_id: registry.source_config(a) for a in adapters}

    done_count = 0
    max_workers = max(1, min(int(workers), max(1, len(adapters))))
    if adapters:
        if max_workers == 1 or len(adapters) <= 1:
            for adapter in adapters:
                sid = adapter.meta.source_id
                res = _execute_single_adapter(adapter, cfgs_by_id[sid], timeout=timeout)
                results_by_id[sid] = res
                done_count += 1
                if progress_cb:
                    progress_cb(done_count, len(adapters), res)
        else:
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                future_map = {
                    pool.submit(_execute_single_adapter, adapter, cfgs_by_id[adapter.meta.source_id], timeout=timeout): adapter
                    for adapter in adapters
                }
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
    run_anomalies: list[dict[str, Any]] = []
    source_snapshots: list[dict[str, Any]] = []

    for adapter in adapters:
        sid = adapter.meta.source_id
        res = results_by_id[sid]
        meta = adapter.meta
        enabled_effective = bool(cfgs_by_id[sid].get("enabled", meta.default_enabled))
        prev_rec = prev_status_map.get(sid)

        upserted = 0
        deactivated = 0
        stale_deactivated = 0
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
            # 对非全量快照源（采样/Top-N）：仅在本轮 OK 且有产出时，按 TTL 自动下线长期未再出现的高龄僵尸条
            if (
                res.status == FetchStatus.OK
                and res.offers
                and not res.is_complete_snapshot
                and stale_ttl_hours > 0
                and hasattr(store, "deactivate_stale_offers")
            ):
                cutoff_iso = (datetime.now(timezone.utc) - timedelta(hours=float(stale_ttl_hours))).replace(microsecond=0).isoformat()
                stale_deactivated = store.deactivate_stale_offers(sid, cutoff_iso)
                deactivated += stale_deactivated
            active_db = store.count_active_offers(sid)

        prev_fetched = prev_rec.fetched_count if prev_rec is not None else None
        prev_active = prev_rec.active_db_count if prev_rec is not None else None
        delta_count = (len(res.offers) - prev_fetched) if prev_fetched is not None else None

        anomalies = _detect_source_anomalies(res, prev_rec)
        prev_fail_cnt = prev_rec.consecutive_failures if prev_rec is not None else 0
        prev_ok_at = prev_rec.last_success_at if prev_rec is not None else ""
        prev_err_at = prev_rec.last_error_at if prev_rec is not None else ""
        if res.status == FetchStatus.OK or (res.status == FetchStatus.PARTIAL and bool(res.offers)):
            consec_failures = 0
            last_success_at = res.fetched_at or started_iso
            last_error_at = prev_err_at
        else:
            consec_failures = prev_fail_cnt + 1
            last_success_at = prev_ok_at
            last_error_at = res.fetched_at or started_iso

        if anomalies:
            run_anomalies.append({
                "source_id": sid,
                "display_name": meta.display_name,
                "homepage": meta.homepage,
                "status": res.status.value,
                "http_status": res.http_status,
                "fetched_count": len(res.offers),
                "prev_fetched_count": prev_fetched,
                "blocker_type": res.blocker_type,
                "blocker_detail": res.blocker_detail,
                "requirements_to_unblock": res.requirements_to_unblock,
                "messages": anomalies,
            })

        source_snapshots.append({
            "source_id": sid,
            "display_name": meta.display_name,
            "homepage": meta.homepage,
            "status": res.status.value,
            "http_status": res.http_status,
            "fetched_count": len(res.offers),
            "prev_fetched_count": prev_fetched,
            "delta_count": delta_count,
            "active_db_count": active_db,
            "duration_ms": res.duration_ms,
            "method": res.method,
            "used_proxy": res.used_proxy,
            "blocker_type": res.blocker_type,
            "blocker_detail": res.blocker_detail,
            "requirements_to_unblock": res.requirements_to_unblock,
            "consecutive_failures": consec_failures,
        })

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
            filtered_out_count=res.filtered_out_count,
            upserted_count=upserted,
            deactivated_count=deactivated,
            active_db_count=active_db,
            prev_fetched_count=prev_fetched,
            prev_active_count=prev_active,
            delta_count=delta_count,
            anomalies=anomalies,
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
            consecutive_failures=consec_failures,
            last_success_at=last_success_at,
            last_error_at=last_error_at,
            stale_deactivated_count=stale_deactivated,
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
        anomalies=run_anomalies,
        source_snapshots=source_snapshots,
    )
    if not dry_run and store is not None:
        store.save_run_summary(summary)

    http_stats = diff_http_metrics(http_before, SESSION_POOL.metrics_snapshot())
    _write_retrospective_logs(summary, records, http_stats=http_stats)
    return (summary, records)


def generate_markdown_report(
    store: SupplyStore,
    registry: AdapterRegistry,
    output_path: Path | str,
    *,
    enabled_sources: Optional[Iterable[str]] = None,
) -> Path:
    """基于 MongoDB 中持久化的数据源状态与近期拉取复盘记录生成可横向比较的源文档。"""
    store.ping()
    statuses = store.list_source_statuses()
    status_map = {s.source_id: s for s in statuses}
    offer_stats = store.get_offer_stats()
    recent_runs = store.list_recent_runs(limit=10)

    enabled_list = [str(s).strip() for s in (enabled_sources or []) if str(s).strip()]
    enabled_set = set(enabled_list)
    all_adapters = registry.all_adapters()
    adapter_map = {a.meta.source_id: a for a in all_adapters}

    # 主力对比顺序：优先 settings.ENABLED_SOURCES，再补充其他已运行过的源
    primary_ids: list[str] = []
    for sid in enabled_list:
        if sid in adapter_map and sid not in primary_ids:
            primary_ids.append(sid)
    for rec in statuses:
        if rec.source_id not in primary_ids:
            primary_ids.append(rec.source_id)

    cfg_obj = getattr(store, "config", None)
    db_name = getattr(cfg_obj, "db", "virtual_shop")
    offers_col = getattr(cfg_obj, "offers_collection", "supply_offers")
    sources_col = getattr(cfg_obj, "sources_collection", "supply_sources")
    runs_col = getattr(cfg_obj, "runs_collection", "supply_runs")

    lines: list[str] = [
        "# 上游数据源横向对比与监测档案 (`SOURCE_INGESTION_REPORT.md`)",
        "",
        f"> **自动更新时间（UTC）**：`{utc_now_iso()}`  ",
        f"> **数据库**：`{db_name}`（商品集合 `{offers_col}` / 状态集合 `{sources_col}` / 运行审计 `{runs_col}`）  ",
        "> **复盘日志**：`logs/supply_sync.log`（可读摘要，自动滚动） · `logs/supply_runs.jsonl`（逐轮逐源结构化明细）",
        "",
        "---",
        "",
        "## 一、总体快照与最近拉取复盘",
        "",
        f"- **已入库活跃商品总数（`supply_offers`, `active=True`）**：**{offer_stats['total_active']}** 条（累计含下线 {offer_stats['total_all']} 条）",
        f"- **已纳入运行监控源数**：**{len(primary_ids)}** 个（已配置 `ENABLED_SOURCES`：**{len(enabled_list)}** 个 | 全库已注册适配器 **{len(all_adapters)}** 个）",
    ]
    if offer_stats.get("by_category"):
        cat_txt = " / ".join(f"`{r['category']}`: {r['count']}" for r in offer_stats["by_category"])
        lines.append(f"- **在库原始类目分布**：{cat_txt}")
    lines.append("")

    if recent_runs:
        lines.append("### 最近运行批次对比（`supply_runs`）")
        lines.append("")
        lines.append("| Run ID | 开始时间 (UTC) | 源数 | 抓取总数 | 写入数 | 耗时 | 状态统计 | 异常告警源 |")
        lines.append("| :--- | :--- | ---: | ---: | ---: | ---: | :--- | :--- |")
        for run in recent_runs[:8]:
            st_txt = ", ".join(f"{k}:{v}" for k, v in sorted(run.counts_by_status.items()))
            anom_txt = ", ".join(a.get("source_id", "") for a in run.anomalies) or "无"
            lines.append(
                f"| `{run.run_id}` | `{run.started_at[:19]}` | {run.total_selected} | {run.total_fetched_offers} | "
                f"{run.total_upserted_offers} | {run.duration_ms}ms | `{st_txt}` | {anom_txt} |"
            )
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("## 二、数据源横向对比总表（便于自己横向比较）")
    lines.append("")
    lines.append("| `source_id` | 平台名 | 分区 / 定位 | 采数协议 | 代理 | 最新状态 | 本轮(较上轮) | 在库活跃 | 耗时 | 价格与币种范围 | 异常/备注 |")
    lines.append("| :--- | :--- | :--- | :--- | :---: | :--- | ---: | ---: | ---: | :--- | :--- |")

    anomaly_records: list[SourceStatusRecord] = []
    for sid in primary_ids:
        adapter = adapter_map.get(sid)
        rec = status_map.get(sid)
        if rec is None and adapter is not None:
            m = adapter.meta
            lines.append(
                f"| `{m.source_id}` | [{m.display_name}]({m.homepage}) | 分区{m.section} · `{m.monetization_mode}` | - | "
                f"{'是' if m.requires_proxy else '否'} | `not_run` | - | 0 | - | - | 尚未拉取 |"
            )
            continue
        if rec is None:
            continue
        is_cooldown_skip = (
            rec.status == FetchStatus.OK
            and rec.is_complete_snapshot
            and rec.active_db_count > 0
            and not rec.anomalies
        )
        if rec.anomalies or (rec.fetched_count == 0 and not is_cooldown_skip):
            anomaly_records.append(rec)
        delta_txt = f" ({rec.delta_count:+d})" if rec.delta_count is not None else ""
        note_cell = ("; ".join(rec.anomalies) if rec.anomalies else rec.price_range_summary or rec.data_quality_notes or "-")
        note_cell = note_cell.replace("|", "\\|").replace("\n", " ")
        if len(note_cell) > 85:
            note_cell = note_cell[:82] + "..."
        price_cell = (rec.price_range_summary or "-").replace("|", "\\|")
        if len(price_cell) > 48:
            price_cell = price_cell[:45] + "..."
        mark = "★ " if sid in enabled_set else ""
        lines.append(
            f"| {mark}`{rec.source_id}` | [{rec.display_name}]({rec.homepage}) | 分区{rec.section} · `{rec.monetization_mode}` | "
            f"`{rec.method or '-'}` | {'是' if rec.used_proxy else '否'} | `{rec.status.value}` | "
            f"{rec.fetched_count}{delta_txt} | {rec.active_db_count} | {rec.duration_ms}ms | {price_cell} | {note_cell} |"
        )
    lines.append("")

    if anomaly_records:
        lines.append("---")
        lines.append("")
        lines.append("## 三、未成功拉取 / 异常拦截源头排查清单")
        lines.append("")
        lines.append("| `source_id` | 平台与原站链接 | 原始网址 | 最新状态 | 失败 / 拦截原因 | 手动排查与解锁参考 |")
        lines.append("| :--- | :--- | :--- | :--- | :--- | :--- |")
        for rec in anomaly_records:
            reason_raw = " ; ".join(rec.anomalies) if rec.anomalies else (rec.blocker_detail or rec.blocker_type or "未抓取到商品")
            reason_cell = reason_raw.replace("|", "\\|").replace("\n", " ")
            if len(reason_cell) > 120:
                reason_cell = reason_cell[:117] + "..."
            req_cell = (rec.requirements_to_unblock or "人工打开原站核实商品页面与接口状态").replace("|", "\\|").replace("\n", " ")
            if len(req_cell) > 120:
                req_cell = req_cell[:117] + "..."
            lines.append(
                f"| `{rec.source_id}` | [{rec.display_name}]({rec.homepage}) | `{rec.homepage}` | "
                f"`{rec.status.value}` | {reason_cell} | {req_cell} |"
            )
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("## 四、各已接入源详细档案（字段覆盖率与真实样本对照）")
    lines.append("")

    for sid in primary_ids:
        rec = status_map.get(sid)
        if rec is None:
            continue
        adapter = adapter_map.get(sid)
        lines.append(f"### `{rec.source_id}` — {rec.display_name}")
        lines.append("")
        lines.append(
            f"- **官网**：{rec.homepage} | **定位**：`{rec.monetization_mode}` / `{rec.compliance_zone}` | "
            f"**需代理**：`{rec.requires_proxy}` | **需密钥**：`{rec.requires_auth}`"
        )
        lines.append(
            f"- **最近拉取**：`{rec.fetched_at}` | **状态**：`{rec.status.value}` (HTTP `{rec.http_status or '-'}`) | "
            f"**方式**：`{rec.method or '-'}` | **耗时**：`{rec.duration_ms} ms` | **全量快照**：`{rec.is_complete_snapshot}`"
        )
        if rec.consecutive_failures > 0 or rec.last_success_at or rec.last_error_at:
            lines.append(
                f"- **通道健康**：连续失败 `{rec.consecutive_failures}` 次 | 上次成功 `{rec.last_success_at or '-'}` | 最近失败 `{rec.last_error_at or '-'}`"
            )
        delta_desc = f"（较上轮 {rec.delta_count:+d}）" if rec.delta_count is not None else "（基线首轮）"
        stale_desc = f"（本轮过期下线 {rec.stale_deactivated_count} 条）" if rec.stale_deactivated_count > 0 else ""
        lines.append(f"- **数量**：本轮抓到 **{rec.fetched_count}** 条{delta_desc}，库内活跃 **{rec.active_db_count}** 条{stale_desc}")
        if rec.fetched_count > 0:
            cov_str = ", ".join(f"`{k}` {v}%" for k, v in rec.fields_coverage.items())
            lines.append(f"- **价格与币种**：{rec.price_range_summary or '-'}")
            lines.append(f"- **类目**：{', '.join(f'`{c}`' for c in rec.categories_found) or '-'}")
            lines.append(f"- **字段真实覆盖率**：{cov_str}")
            if rec.data_quality_notes:
                lines.append(f"- **采集实况**：{rec.data_quality_notes}")
            if rec.sample_offers:
                lines.append("- **真实样本对照（前 3 条）**：")
                for smp in rec.sample_offers[:3]:
                    p_disp = f"{smp.get('currency', '')} {smp.get('price')}" if smp.get("price") is not None else "未标价"
                    lines.append(
                        f"  - `{smp.get('external_id')}` | {smp.get('title')} | `{p_disp}` | 质保=`{smp.get('warranty') or '-'}` | {smp.get('url') or '-'}"
                    )
        else:
            lines.append(f"- **未产出原因**：`{rec.blocker_type or '-'}` — {rec.blocker_detail or '-'}")
            if rec.requirements_to_unblock:
                lines.append(f"- **处理建议**：{rec.requirements_to_unblock}")
        if adapter and adapter.meta.notes:
            lines.append(f"- **源头背景说明**：{adapter.meta.notes}")
        lines.append("")

    dormant = [a for a in all_adapters if a.meta.source_id not in set(primary_ids)]
    lines.append("---")
    lines.append("")
    lines.append(f"## 五、未启用的其余备选/历史探测适配器索引（共 {len(dormant)} 个）")
    lines.append("")
    lines.append("| 分区 | `source_id` | 平台名 | 分级 | 说明 |")
    lines.append("| :---: | :--- | :--- | :--- | :--- |")
    for a in dormant:
        m = a.meta
        note = (m.exclusion_reason or m.notes or "-").replace("|", "\\|").replace("\n", " ")
        if len(note) > 80:
            note = note[:77] + "..."
        lines.append(f"| {m.section} | `{m.source_id}` | {m.display_name} | `{m.value_tier}` | {note} |")
    lines.append("")

    target = Path(output_path)
    atomic_write_text(target, "\n".join(lines))
    return target
