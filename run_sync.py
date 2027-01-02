# -*- coding: utf-8 -*-
"""
脚本 1 · 上游数据源定时拉取、货源广场（16688 / 链动小铺）与并行清洗打标分组守护进程（python run_sync.py）。

职责边界清晰、多轨并行互补：
1. 常规数据源定时拉取任务（`.supply_sync.lock`）：按 settings.ENABLED_SOURCES 定时抓取所有启用数据源，写入 MongoDB 并生成监控日志与对比档案；
2. 货源广场独立定时拉取轨（`.supply_dock_<platform>.lock`，按平台各自独立线程与故障域）：按 settings.AUTO_DOCK_SYNC_PLATFORMS 完整两阶段拉取 16688 / 链动小铺，动态读取最新登录态与配置，不阻塞上方 76 源采集；
3. 定时清洗打标任务（`.supply_canon.lock`，独立并行）：启动即清洗库内已有历史数据，每次拉取结束后自动提前唤醒，并按间隔定时补标新标题，输出精简汇总日志 (`logs/supply_classify.log` 与 `logs/supply_classify_runs.jsonl`)。

常用参数：
- 默认（无参数）：多轨定时循环并行持续运行（常规源拉取 + 16688/链动货源广场拉取 + 可选并行清洗打标分组）；
- `--once`：并行执行一轮常规源拉取 + 一轮启用货源广场拉取（+ 可选清洗打标）后退出；
- `--dock-only`：仅执行一轮 16688 / 链动小铺货源广场全量拉取后退出；
- `--skip-dock`：跳过货源广场拉取轨（仅跑常规源拉取与可选清洗）；
- `--classify-only`：仅执行一轮现有数据的清洗打标分组后退出（可配合 `--retag` 全量重刷）；
- `--skip-classify`：仅执行拉取，不启动清洗打标任务。
"""
from __future__ import annotations

from datetime import datetime, timedelta
import json
import logging
import random
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional, Sequence

import settings as app_settings
from catalog.sync import sync_supply_to_catalog
from core.human_http import (
    SESSION_POOL,
    audit_http_run_health,
    diff_http_metrics,
    format_http_metrics_compact,
)
from core.logging_utils import (
    configure_console_encoding,
    configure_named_logger,
    format_exc_summary,
    is_file_logging_disabled,
)
from core.paths import DEFAULT_LOG_DIR
from core.runtime_io import CrossProcessFileLock, SyncLockBusyError, append_bounded_jsonl
from supply.adapters import build_default_registry
from supply.canonicalizer import run_canonicalize_pass
from supply.dock_common import SUPPORTED_DOCK_PLATFORMS, get_dock_sync_lock_path
from supply.faka_16688 import _load_faka_16688_source_config, sync_faka_16688_square
from supply.ldxp_square import _load_ldxp_source_config, sync_ldxp_square
from supply.runner import generate_markdown_report, run_ingestion
from supply.store import SupplyStore

_DEFAULT_REPORT_PATH = Path(__file__).resolve().parent / "supply" / "SOURCE_INGESTION_REPORT.md"
_SYNC_LOCK_PATH = DEFAULT_LOG_DIR / ".supply_sync.lock"
_CLASSIFY_LOCK_PATH = DEFAULT_LOG_DIR / ".supply_canon.lock"
_DOCK_LOCK_PATHS: dict[str, Path] = {
    plat: get_dock_sync_lock_path(plat) for plat in SUPPORTED_DOCK_PLATFORMS
}
_DOCK_PLATFORM_HOSTS: dict[str, tuple[str, ...]] = {
    "faka_16688": ("16688.com.cn", "16688.store"),
    "ldxp": ("wzyp.cn", "ldxp.cn"),
}
_REPORT_LOCK = threading.Lock()
_SYNC_LOG_MAX_BYTES = 5 * 1024 * 1024
_SYNC_LOG_BACKUPS = 3


def _normalize_quiet_hours(raw: Any) -> Optional[tuple[int, int]]:
    """解析深夜静默窗口 `(start_hour, end_hour)`（本地 24 小时制）；无效或 None 返回 None。"""
    if not raw or not isinstance(raw, (tuple, list)) or len(raw) != 2:
        return None
    try:
        sh = int(raw[0]) % 24
        eh = int(raw[1]) % 24
    except (TypeError, ValueError):
        return None
    if sh == eh:
        return None
    return (sh, eh)


def _is_in_quiet_hours(hour: int, start_hour: int, end_hour: int) -> bool:
    if start_hour < end_hour:
        return start_hour <= hour < end_hour
    return hour >= start_hour or hour < end_hour


def compute_next_dock_wait_seconds(
    base_interval_seconds: float,
    *,
    jitter_ratio: float = 0.10,
    quiet_hours: Optional[tuple[int, int]] = None,
    now_dt: Optional[datetime] = None,
    rng: Optional[random.Random] = None,
) -> tuple[float, str]:
    """
    计算货源广场下一轮定时同步的拟人等待秒数：
    1. 在基础周期上叠加 ±jitter_ratio 随机抖动，消除固定整点机械脉冲；
    2. 若落入深夜静默窗口（如 02:00~07:00），自动顺延至静默结束时刻（附带 0~3 分钟微抖动），
       既保证清醒时段每 ~3 小时及时掌握动态，又避免凌晨无人看盘时机械全库扫店。
    """
    base = max(60.0, float(base_interval_seconds))
    jr = max(0.0, min(0.45, float(jitter_ratio or 0.0)))
    r = rng if rng is not None else random
    factor = 1.0 + (r.uniform(-jr, jr) if jr > 0 else 0.0)
    wait_sec = max(60.0, base * factor)

    now = now_dt if now_dt is not None else datetime.now()
    target = now + timedelta(seconds=wait_sec)
    qh = _normalize_quiet_hours(quiet_hours)
    skipped_quiet = False

    if qh is not None:
        sh, eh = qh
        if _is_in_quiet_hours(target.hour, sh, eh):
            wake = target.replace(hour=eh, minute=0, second=0, microsecond=0)
            if wake <= target:
                wake += timedelta(days=1)
            wake += timedelta(seconds=r.uniform(15.0, 180.0))
            wait_sec = max(60.0, (wake - now).total_seconds())
            target = wake
            skipped_quiet = True

    hrs = wait_sec / 3600.0
    time_desc = f"{hrs:.1f} 小时" if hrs >= 1.0 else f"{int(round(wait_sec / 60.0))} 分钟"
    if skipped_quiet and qh is not None:
        note = f"下次预计 {target.strftime('%H:%M')}（约 {time_desc}后，已跳过 {qh[0]:02d}:00-{qh[1]:02d}:00 深夜静默）"
    else:
        note = f"下次预计 {target.strftime('%H:%M')}（约 {time_desc}后）"
    return wait_sec, note


def _get_dock_lock_path(platform: str) -> Path:
    plat = str(platform or "").strip().lower()
    if plat in _DOCK_LOCK_PATHS:
        return _DOCK_LOCK_PATHS[plat]
    return get_dock_sync_lock_path(plat)


def _get_enabled_dock_platforms(*, skip_dock: bool = False) -> list[str]:
    if skip_dock or not bool(getattr(app_settings, "AUTO_DOCK_SYNC_ENABLED", True)):
        return []
    raw = getattr(app_settings, "AUTO_DOCK_SYNC_PLATFORMS", []) or []
    out: list[str] = []
    for item in raw:
        plat = str(item or "").strip().lower()
        if plat in SUPPORTED_DOCK_PLATFORMS and plat not in out:
            out.append(plat)
    return out


def _get_monitored_source_ids() -> list[str]:
    sources = [str(s).strip() for s in getattr(app_settings, "ENABLED_SOURCES", []) if str(s).strip()]
    for plat in _get_enabled_dock_platforms(skip_dock=False):
        if plat not in sources:
            sources.append(plat)
    return sources


def _parse_bool_cfg(val: Any, default: bool) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        low = val.strip().lower()
        if not low:
            return default
        return low not in ("0", "false", "no", "off")
    return bool(val)


def _parse_float_cfg(val: Any, default: float) -> float:
    if val is None or (isinstance(val, str) and not val.strip()):
        return default
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _update_markdown_report_safe(store: SupplyStore) -> None:
    registry = build_default_registry()
    monitored = _get_monitored_source_ids()
    with _REPORT_LOCK:
        generate_markdown_report(
            store,
            registry,
            _DEFAULT_REPORT_PATH,
            enabled_sources=monitored,
        )


def _write_dock_retrospective_logs(res: dict[str, Any]) -> None:
    if res.get("dry_run") or res.get("skipped") or is_file_logging_disabled():
        return

    sync_logger = configure_named_logger(
        "virtual_shop.supply.sync",
        log_path=DEFAULT_LOG_DIR / "supply_sync.log",
        max_bytes=_SYNC_LOG_MAX_BYTES,
        backup_count=_SYNC_LOG_BACKUPS,
        stream_level=logging.WARNING,
    )
    sync_logger.propagate = False
    plat = str(res.get("platform") or "")
    status = str(res.get("status") or "error")
    http_stats = res.get("http_stats") if isinstance(res.get("http_stats"), dict) else {}
    http_part = (
        f" | {format_http_metrics_compact(http_stats, duration_ms=int(res.get('duration_ms') or 0))}"
        if http_stats
        else ""
    )
    msg = (
        f"[DOCK {plat} | {res.get('trigger', 'scheduled')}] status={status} | "
        f"商家={res.get('merchants_processed', 0)}/{res.get('merchants_total', 0)}"
        f"(跳过近期={res.get('merchants_recent_skipped', 0)}, 失败={res.get('merchants_failed', 0)}) | "
        f"店铺={res.get('shops_processed', 0)}/{res.get('shops_total', 0)} | "
        f"提码={res.get('llm_keys_found', 0)}(验真={res.get('llm_keys_verified', 0)}, 新增={res.get('llm_merchants_added', 0)}) | "
        f"入库={res.get('offers_upserted', 0)} | 耗时={res.get('duration_ms', 0)}ms{http_part}"
    )
    if not res.get("ok") or status not in ("ok", "partial"):
        err_part = str(res.get("error") or "") or ("; ".join(res.get("recent_errors") or [])[:160])
        sync_logger.warning("%s | 原因: %s", msg, err_part or status)
    elif res.get("http_reuse_degraded"):
        sync_logger.warning("%s | 警告: 长连接复用率退化（详见 logs/http_safety.log）", msg)
    elif res.get("recent_errors"):
        sync_logger.warning("%s | 局部警告: %s", msg, str(res["recent_errors"][-1])[:160])
    else:
        sync_logger.info(msg)

    payload = {
        "platform": plat,
        "trigger": res.get("trigger", "scheduled"),
        "ok": bool(res.get("ok", False)),
        "status": status,
        "started_at": res.get("started_at", ""),
        "finished_at": res.get("finished_at", ""),
        "duration_ms": int(res.get("duration_ms") or 0),
        "merchants_square_total": int(res.get("merchants_square_total") or 0),
        "merchants_total": int(res.get("merchants_total") or 0),
        "merchants_processed": int(res.get("merchants_processed") or 0),
        "merchants_recent_skipped": int(res.get("merchants_recent_skipped") or 0),
        "merchants_failed": int(res.get("merchants_failed") or 0),
        "shops_processed": int(res.get("shops_processed") or 0),
        "shops_total": int(res.get("shops_total") or 0),
        "llm_keys_found": int(res.get("llm_keys_found") or 0),
        "llm_keys_verified": int(res.get("llm_keys_verified") or 0),
        "llm_merchants_added": int(res.get("llm_merchants_added") or 0),
        "offers_upserted": int(res.get("offers_upserted") or 0),
        "stale_deactivated": int(res.get("stale_deactivated") or 0),
        "stopped": bool(res.get("stopped", False)),
        "error": str(res.get("error") or ""),
        "http_stats": http_stats,
    }
    append_bounded_jsonl(
        DEFAULT_LOG_DIR / "supply_dock_runs.jsonl",
        [json.dumps(payload, ensure_ascii=False)],
        max_bytes=_SYNC_LOG_MAX_BYTES,
        backup_count=2,
    )


def run_once_sync(*, update_report: bool = True) -> dict[str, Any]:
    """执行单轮上游采集、监控记账、日志复盘与文档更新（跨进程独占锁防并发互踩）。"""
    lock = CrossProcessFileLock(_SYNC_LOCK_PATH, blocking=False)
    try:
        with lock:
            sources = [str(s).strip() for s in getattr(app_settings, "ENABLED_SOURCES", []) if str(s).strip()]
            workers = max(1, int(getattr(app_settings, "AUTO_SYNC_WORKERS", 4)))
            timeout = float(getattr(app_settings, "AUTO_SYNC_TIMEOUT_SECONDS", 25.0))

            registry = build_default_registry()
            store = SupplyStore()
            try:
                summary, _ = run_ingestion(
                    registry,
                    store,
                    sources=sources,
                    workers=workers,
                    timeout=timeout,
                )
                if update_report:
                    _update_markdown_report_safe(store)
            finally:
                store.close()

            # 若用户在 settings.py 配了显式 SHOP_LISTINGS/CPS_SOURCES，则受控更新它们（同时保留前台手工独立库 manual_db）
            cat_res = sync_supply_to_catalog()
            return {
                "run_id": summary.run_id,
                "sources": summary.total_selected,
                "fetched": summary.total_fetched_offers,
                "upserted": summary.total_upserted_offers,
                "status": summary.counts_by_status,
                "anomalies": [a.get("source_id") for a in summary.anomalies],
                "failed_count": len(summary.anomalies),
                "catalog_items": cat_res.get("canonical_items", 0),
                "skipped": False,
            }
    except SyncLockBusyError:
        return {
            "run_id": "",
            "sources": 0,
            "fetched": 0,
            "upserted": 0,
            "status": {},
            "anomalies": [],
            "catalog_items": 0,
            "skipped": True,
            "reason": "sync_already_running",
        }


def run_once_classify(
    *,
    trigger: str = "manual",
    max_batches: int = 0,
    retag: bool = False,
    stop_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    """执行单轮数据清洗打标与同品分组（使用独立进程锁，不与上游采集互斥阻塞）。"""
    lock = CrossProcessFileLock(_CLASSIFY_LOCK_PATH, blocking=False)
    try:
        with lock:
            batch_size = max(1, int(getattr(app_settings, "AUTO_CLASSIFY_BATCH_SIZE", 30)))
            workers = max(1, int(getattr(app_settings, "AUTO_CLASSIFY_WORKERS", 2)))
            model_group = str(getattr(app_settings, "AUTO_CLASSIFY_MODEL_GROUP", "low") or "low").strip().lower()
            if model_group not in ("low", "medium", "high"):
                model_group = "low"
            timeout = max(30, int(getattr(app_settings, "AUTO_CLASSIFY_TIMEOUT_SECONDS", 180)))

            store = SupplyStore()
            try:
                res = run_canonicalize_pass(
                    store,
                    trigger=trigger,
                    batch_size=batch_size,
                    workers=workers,
                    max_batches=max_batches,
                    retag=retag,
                    preset_model_group=model_group,
                    timeout=timeout,
                    stop_event=stop_event,
                )
            finally:
                store.close()
            return {**res, "skipped": False}
    except SyncLockBusyError:
        return {
            "run_id": "",
            "status": "skipped_busy",
            "offers_updated": 0,
            "skipped": True,
            "reason": "classify_already_running",
        }


def run_once_dock_sync(
    platform: str,
    *,
    trigger: str = "scheduled",
    update_report: bool = True,
    skip_recent_minutes: Optional[float] = None,
    request_interval_seconds: Optional[float] = None,
    include_shop_discovery: Optional[bool] = None,
    auto_apply_agent: Optional[bool] = None,
    max_discovery_pages: int = 0,
    max_merchants: int = 0,
    dry_run: bool = False,
    stop_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    """执行单平台（faka_16688 / ldxp）两阶段全量同步；独立跨进程锁与故障域，不阻塞其他采集轨。"""
    plat = str(platform or "").strip().lower()
    if plat not in SUPPORTED_DOCK_PLATFORMS:
        raise ValueError(f"不支持的货源广场平台: {platform!r}")

    lock = CrossProcessFileLock(_get_dock_lock_path(plat), blocking=False)
    try:
        with lock:
            cfg = _load_faka_16688_source_config() if plat == "faka_16688" else _load_ldxp_source_config()

            eff_skip = (
                float(skip_recent_minutes)
                if skip_recent_minutes is not None
                else _parse_float_cfg(
                    cfg.get("skip_recent_minutes"),
                    float(getattr(app_settings, "AUTO_DOCK_SYNC_SKIP_RECENT_MINUTES", 30.0)),
                )
            )
            eff_interval = (
                float(request_interval_seconds)
                if request_interval_seconds is not None
                else _parse_float_cfg(
                    cfg.get("request_interval_seconds"),
                    float(getattr(app_settings, "AUTO_DOCK_SYNC_REQUEST_INTERVAL_SECONDS", 0.8)),
                )
            )
            eff_shop_disc = (
                bool(include_shop_discovery)
                if include_shop_discovery is not None
                else _parse_bool_cfg(
                    cfg.get("include_shop_discovery"),
                    bool(getattr(app_settings, "AUTO_DOCK_SYNC_INCLUDE_SHOP_DISCOVERY", True)),
                )
            )
            eff_apply_agent = (
                bool(auto_apply_agent)
                if auto_apply_agent is not None
                else _parse_bool_cfg(
                    cfg.get("auto_apply_agent"),
                    bool(getattr(app_settings, "AUTO_DOCK_SYNC_AUTO_APPLY_AGENT", False)),
                )
            )

            track: dict[str, Any] = {
                "auth_printed": False,
                "merchants_banner": False,
                "shops_banner": False,
                "llm_banner": False,
                "goods_banner": False,
                "last_goods_done": -1,
            }
            prefix = f"[run_dock:{plat}]"

            def _on_progress(st: dict[str, Any]) -> None:
                phase = st.get("phase")
                if phase == "auth" and st.get("current_merchant") and not track["auth_printed"]:
                    track["auth_printed"] = True
                    print(f"{prefix} 凭证准备: {st['current_merchant']}", flush=True)
                elif phase == "merchants" and not track["merchants_banner"]:
                    track["merchants_banner"] = True
                    print(f"{prefix} 阶段 1A: 正在扫描货源广场商家名录...", flush=True)
                elif phase == "shops" and not track["shops_banner"]:
                    track["shops_banner"] = True
                    print(
                        f"{prefix} 阶段 1B: 店铺档案补齐 待拉={st.get('shops_total', 0)} 家"
                        f"（跳过近期 {st.get('shops_recent_skipped', 0)} 家）",
                        flush=True,
                    )
                elif phase == "llm_extract" and not track["llm_banner"]:
                    track["llm_banner"] = True
                    pend = int(st.get("llm_pending_total") or 0)
                    if pend > 0:
                        print(f"{prefix} 阶段 1C: 低档模型提码 待提取={pend} 家", flush=True)
                elif phase == "goods":
                    tot = int(st.get("merchants_total") or 0)
                    done = int(st.get("merchants_processed") or 0) + int(st.get("merchants_failed") or 0)
                    if not track["goods_banner"]:
                        track["goods_banner"] = True
                        print(
                            f"{prefix} 阶段 2: 商品拉取 待拉={tot} 家（跳过近期 {st.get('merchants_recent_skipped', 0)} 家）",
                            flush=True,
                        )
                    if tot > 0 and done > track["last_goods_done"] and (done % 100 == 0 or done == tot):
                        track["last_goods_done"] = done
                        print(
                            f"{prefix} 进度 {done}/{tot} | 入库={st.get('offers_upserted', 0)} | 失败={st.get('merchants_failed', 0)}",
                            flush=True,
                        )

            store = None if dry_run else SupplyStore()
            plat_hosts = _DOCK_PLATFORM_HOSTS.get(plat)
            http_before = SESSION_POOL.metrics_snapshot(hosts=plat_hosts)
            t0 = time.monotonic()
            raw_res: dict[str, Any] = {}
            cat_res: dict[str, Any] = {}
            try:
                if store is not None:
                    store.ping()
                if plat == "faka_16688":
                    kw_16688: dict[str, Any] = {
                        "skip_recent_minutes": eff_skip,
                        "max_merchants": max_merchants,
                        "request_interval_seconds": eff_interval,
                        "include_shop_discovery": eff_shop_disc,
                        "dry_run": dry_run,
                        "stop_event": stop_event,
                        "progress_cb": _on_progress,
                        "auto_headless_auth": True,
                        "auto_apply_agent": eff_apply_agent,
                    }
                    if int(max_discovery_pages or 0) > 0:
                        kw_16688["max_discovery_pages"] = int(max_discovery_pages)
                    raw_res = sync_faka_16688_square(store, cfg, **kw_16688)
                else:
                    raw_res = sync_ldxp_square(
                        store,
                        cfg,
                        skip_recent_minutes=eff_skip,
                        max_merchant_pages=int(max_discovery_pages or 0),
                        max_merchants=max_merchants,
                        request_interval_seconds=eff_interval,
                        include_shop_discovery=eff_shop_disc,
                        dry_run=dry_run,
                        stop_event=stop_event,
                        progress_cb=_on_progress,
                        auto_headless_auth=True,
                    )

                if update_report and not dry_run and store is not None:
                    try:
                        _update_markdown_report_safe(store)
                    except Exception as exc:
                        print(f"{prefix} 更新对比档案警告: {format_exc_summary(exc)}", file=sys.stderr, flush=True)
            except Exception as exc:
                raw_res = {
                    "ok": False,
                    "status": "error",
                    "error": format_exc_summary(exc),
                    "duration_ms": int((time.monotonic() - t0) * 1000),
                }
            finally:
                if store is not None:
                    store.close()

            if not dry_run and int(raw_res.get("offers_upserted") or 0) > 0 and not raw_res.get("stopped"):
                try:
                    cat_res = sync_supply_to_catalog()
                except Exception as exc:
                    print(f"{prefix} 同步前台目录警告: {format_exc_summary(exc)}", file=sys.stderr, flush=True)

            http_stats = diff_http_metrics(http_before, SESSION_POOL.metrics_snapshot(hosts=plat_hosts))
            reuse_degraded = audit_http_run_health(
                f"dock:{plat}",
                (plat_hosts[0] if plat_hosts else plat),
                http_stats,
            )
            norm_res: dict[str, Any] = {
                "platform": plat,
                "trigger": trigger,
                "ok": bool(raw_res.get("ok", False)),
                "status": str(raw_res.get("status") or "error"),
                "skipped": False,
                "dry_run": bool(dry_run),
                "started_at": str(raw_res.get("started_at") or ""),
                "finished_at": str(raw_res.get("finished_at") or ""),
                "duration_ms": int(raw_res.get("duration_ms") or int((time.monotonic() - t0) * 1000)),
                "merchants_square_total": int(raw_res.get("merchants_square_total") or 0),
                "merchants_total": int(raw_res.get("merchants_total") or 0),
                "merchants_processed": int(raw_res.get("merchants_processed") or 0),
                "merchants_recent_skipped": int(raw_res.get("merchants_recent_skipped") or 0),
                "merchants_failed": int(raw_res.get("merchants_failed") or 0),
                "shops_processed": int(raw_res.get("shops_processed") or 0),
                "shops_total": int(raw_res.get("shops_total") or 0),
                "llm_keys_found": int(raw_res.get("llm_keys_found") or 0),
                "llm_keys_verified": int(raw_res.get("llm_keys_verified") or 0),
                "llm_merchants_added": int(raw_res.get("llm_merchants_added") or 0),
                "offers_upserted": int(raw_res.get("offers_upserted") or 0),
                "stale_deactivated": int(raw_res.get("stale_deactivated") or 0),
                "stopped": bool(raw_res.get("stopped", False)),
                "error": str(raw_res.get("error") or ""),
                "recent_errors": list(raw_res.get("recent_errors") or []),
                "catalog_items": int(cat_res.get("canonical_items", 0)) if isinstance(cat_res, dict) else 0,
                "http_stats": http_stats,
                "http_reuse_degraded": reuse_degraded,
            }
            if dry_run and "preview_offers_count" in raw_res:
                norm_res["preview_offers_count"] = int(raw_res.get("preview_offers_count") or 0)
            _write_dock_retrospective_logs(norm_res)
            return norm_res
    except SyncLockBusyError:
        return {
            "platform": plat,
            "trigger": trigger,
            "ok": True,
            "status": "skipped_busy",
            "skipped": True,
            "dry_run": bool(dry_run),
            "reason": "dock_sync_already_running",
            "offers_upserted": 0,
        }


def _print_dock_summary(res: dict[str, Any]) -> None:
    plat = str(res.get("platform") or "")
    if res.get("skipped"):
        print(f"[run_dock:{plat}] 检测到另一同步进程正在拉取该平台，本轮已跳过。", flush=True)
        return
    status = str(res.get("status") or "error")
    err_txt = f" | 原因={res['error']}" if res.get("error") else ""
    http_stats = res.get("http_stats") if isinstance(res.get("http_stats"), dict) else {}
    http_txt = (
        f" | {format_http_metrics_compact(http_stats, duration_ms=int(res.get('duration_ms') or 0))}"
        if http_stats
        else ""
    )
    print(
        f"[run_dock:{plat}] 完成 status={status} | 发现商家={res.get('merchants_square_total', 0)} | "
        f"店铺={res.get('shops_processed', 0)}/{res.get('shops_total', 0)} | "
        f"提码={res.get('llm_keys_found', 0)}(新增={res.get('llm_merchants_added', 0)}) | "
        f"商品拉取={res.get('merchants_processed', 0)}/{res.get('merchants_total', 0)}"
        f"(跳过近期={res.get('merchants_recent_skipped', 0)}, 失败={res.get('merchants_failed', 0)}) | "
        f"入库={res.get('offers_upserted', 0)} | 耗时={res.get('duration_ms', 0)}ms{http_txt}{err_txt}",
        flush=True,
    )


def _run_dock_platforms_parallel(
    platforms: Sequence[str],
    *,
    trigger: str,
    update_report: bool,
    stop_event: threading.Event,
) -> list[dict[str, Any]]:
    plats = [str(p).strip().lower() for p in platforms if str(p).strip()]
    if not plats:
        return []
    results: dict[str, dict[str, Any]] = {}
    threads: list[threading.Thread] = []

    def _worker(p: str) -> None:
        try:
            results[p] = run_once_dock_sync(
                p,
                trigger=trigger,
                update_report=update_report,
                stop_event=stop_event,
            )
        except Exception as exc:
            results[p] = {
                "platform": p,
                "trigger": trigger,
                "ok": False,
                "status": "error",
                "skipped": False,
                "error": format_exc_summary(exc),
            }

    for p in plats:
        t = threading.Thread(target=_worker, args=(p,), name=f"supply-dock-{p}-once", daemon=True)
        threads.append(t)
        t.start()

    try:
        for t in threads:
            while t.is_alive():
                t.join(timeout=0.5)
    except KeyboardInterrupt:
        print("\n[run_sync] 收到停止信号，正在安全中止货源广场同步...", flush=True)
        stop_event.set()
        for t in threads:
            t.join(timeout=10.0)

    ordered: list[dict[str, Any]] = []
    for p in plats:
        r = results.get(p)
        if r is not None:
            _print_dock_summary(r)
            ordered.append(r)
    return ordered


def _print_sync_summary(res: dict[str, Any]) -> None:
    if res.get("skipped"):
        print("[run_sync] 检测到另一采集进程正在运行，本轮拉取已跳过。")
        return
    failed_cnt = int(res.get("failed_count", len(res.get("anomalies") or [])))
    anom_txt = (
        f" | 未成功/异常源={failed_cnt}个（详见 logs/supply_sync.log）"
        if failed_cnt > 0
        else " | 全部正常"
    )
    status_map = res.get("status") or {}
    active_ok = int(status_map.get("ok", 0)) + int(status_map.get("partial", 0))
    print(
        f"[run_sync] 采集 {res['run_id']} 完成 | 有货出数={active_ok}/{res['sources']} | "
        f"抓取={res['fetched']} | 入库={res['upserted']} | 状态={status_map}{anom_txt}"
    )


def _print_classify_summary(res: dict[str, Any]) -> None:
    if res.get("skipped"):
        print("[run_classify] 检测到另一清洗任务正在运行，本轮已跳过。", flush=True)
        return


def main() -> int:
    configure_console_encoding()
    args = set(sys.argv[1:])
    once = "--once" in args
    dock_only = "--dock-only" in args
    skip_dock = "--skip-dock" in args
    classify_only = "--classify-only" in args
    skip_classify = "--skip-classify" in args
    retag = "--retag" in args

    if classify_only:
        print("[run_sync] 仅执行一轮存量数据清洗打标与分组...")
        try:
            cres = run_once_classify(trigger="cli_once", retag=retag)
            _print_classify_summary(cres)
            return 0 if cres.get("status") != "error" else 1
        except Exception as exc:
            print(f"[run_classify] 执行异常: {exc}", file=sys.stderr)
            return 1

    if dock_only:
        dock_plats = _get_enabled_dock_platforms(skip_dock=False) or list(SUPPORTED_DOCK_PLATFORMS)
        print(f"[run_sync] 仅执行一轮货源广场同步 | 平台={dock_plats}", flush=True)
        stop_event = threading.Event()
        dock_results = _run_dock_platforms_parallel(
            dock_plats,
            trigger="cli_dock_only",
            update_report=True,
            stop_event=stop_event,
        )
        all_ok = all(r.get("ok") or r.get("skipped") for r in dock_results)
        return 0 if all_ok else 1

    interval_min = int(getattr(app_settings, "AUTO_SYNC_INTERVAL_MINUTES", 120))
    interval_sec = max(60, interval_min * 60)
    dock_plats = _get_enabled_dock_platforms(skip_dock=skip_dock)
    dock_interval_min = int(getattr(app_settings, "AUTO_DOCK_SYNC_INTERVAL_MINUTES", 180))
    dock_interval_sec = max(60, dock_interval_min * 60)
    dock_jitter_ratio = float(getattr(app_settings, "AUTO_DOCK_SYNC_INTERVAL_JITTER_RATIO", 0.10) or 0.0)
    dock_quiet_hours = _normalize_quiet_hours(getattr(app_settings, "AUTO_DOCK_SYNC_QUIET_HOURS", None))
    classify_enabled = bool(getattr(app_settings, "AUTO_CLASSIFY_ENABLED", True)) and not skip_classify
    classify_min = int(getattr(app_settings, "AUTO_CLASSIFY_INTERVAL_MINUTES", 15))
    classify_sec = max(60, classify_min * 60)

    if once:
        print(
            f"[run_sync] 单次模式启动 | 常规启用源={len(getattr(app_settings, 'ENABLED_SOURCES', []))} | "
            f"货源广场={dock_plats or '关闭'} | 同步清洗打标={'开启' if classify_enabled else '关闭'}",
            flush=True,
        )
        stop_event = threading.Event()
        sync_holder: dict[str, Any] = {}
        dock_holder: dict[str, dict[str, Any]] = {}
        threads_once: list[threading.Thread] = []

        def _sync_worker() -> None:
            try:
                sync_holder["res"] = run_once_sync(update_report=False)
            except Exception as exc:
                sync_holder["error"] = exc

        def _dock_worker(plat_name: str) -> None:
            try:
                dock_holder[plat_name] = run_once_dock_sync(
                    plat_name,
                    trigger="once",
                    update_report=False,
                    stop_event=stop_event,
                )
            except Exception as exc:
                dock_holder[plat_name] = {
                    "platform": plat_name,
                    "trigger": "once",
                    "ok": False,
                    "status": "error",
                    "skipped": False,
                    "error": format_exc_summary(exc),
                }

        t_sync = threading.Thread(target=_sync_worker, name="supply-fetch-once", daemon=True)
        threads_once.append(t_sync)
        for p in dock_plats:
            t_d = threading.Thread(target=_dock_worker, args=(p,), name=f"supply-dock-{p}-once", daemon=True)
            threads_once.append(t_d)

        for t in threads_once:
            t.start()

        try:
            while any(t.is_alive() for t in threads_once):
                for t in threads_once:
                    if t.is_alive():
                        t.join(timeout=0.5)
        except KeyboardInterrupt:
            print("\n[run_sync] 收到停止信号，正在安全中止本轮拉取...", flush=True)
            stop_event.set()
            for t in threads_once:
                t.join(timeout=10.0)
            return 1

        if "error" in sync_holder:
            print(f"[run_sync] 单次执行异常: {sync_holder['error']}", file=sys.stderr)
            return 1

        res = sync_holder.get("res")
        if res is not None:
            _print_sync_summary(res)
        for p in dock_plats:
            if p in dock_holder:
                _print_dock_summary(dock_holder[p])

        if (res is not None and not res.get("skipped")) or any(
            not r.get("skipped") for r in dock_holder.values()
        ):
            st_rep = SupplyStore()
            try:
                _update_markdown_report_safe(st_rep)
            except Exception as exc:
                print(f"[run_sync] 更新对比档案警告: {format_exc_summary(exc)}", file=sys.stderr)
            finally:
                st_rep.close()

        if classify_enabled:
            cres = run_once_classify(trigger="once", retag=retag)
            _print_classify_summary(cres)
        return 0

    qh_txt = f", 静默 {dock_quiet_hours[0]:02d}:00-{dock_quiet_hours[1]:02d}:00" if dock_quiet_hours else ""
    jit_txt = f"±{int(round(dock_jitter_ratio * 100))}%" if dock_jitter_ratio > 0 else "固定"
    print(
        f"[run_sync] 多轨定时守护已启动 | 常规拉取=每 {interval_min} 分钟 (源={len(getattr(app_settings, 'ENABLED_SOURCES', []))}) | "
        f"货源广场={'每 ' + str(dock_interval_min) + ' 分钟(' + jit_txt + qh_txt + ') ' + str(dock_plats) if dock_plats else '关闭'} | "
        f"并行清洗打标={'每 ' + str(classify_min) + ' 分钟 + 拉后自动唤醒' if classify_enabled else '关闭'}",
        flush=True,
    )
    stop_event = threading.Event()
    wake_classify_event = threading.Event()

    def _fetch_loop() -> None:
        while not stop_event.is_set():
            try:
                res = run_once_sync(update_report=True)
                _print_sync_summary(res)
                if classify_enabled and not res.get("skipped"):
                    wake_classify_event.set()
            except Exception as exc:
                print(f"[run_sync] 本轮拉取异常: {exc}", file=sys.stderr)
            stop_event.wait(interval_sec)

    def _dock_loop(plat_name: str) -> None:
        while not stop_event.is_set():
            try:
                dres = run_once_dock_sync(
                    plat_name,
                    trigger="scheduled",
                    update_report=True,
                    stop_event=stop_event,
                )
                _print_dock_summary(dres)
                if classify_enabled and not dres.get("skipped") and int(dres.get("offers_upserted") or 0) > 0:
                    wake_classify_event.set()
            except Exception as exc:
                print(f"[run_dock:{plat_name}] 本轮拉取异常: {exc}", file=sys.stderr)
            if stop_event.is_set():
                break
            wait_sec, next_note = compute_next_dock_wait_seconds(
                dock_interval_sec,
                jitter_ratio=dock_jitter_ratio,
                quiet_hours=dock_quiet_hours,
            )
            print(f"[run_dock:{plat_name}] {next_note}", flush=True)
            stop_event.wait(wait_sec)

    def _classify_loop() -> None:
        trigger_name = "startup"
        while not stop_event.is_set():
            wake_classify_event.clear()
            try:
                cres = run_once_classify(trigger=trigger_name, stop_event=stop_event)
                _print_classify_summary(cres)
            except Exception as exc:
                print(f"[run_classify] 本轮清洗异常: {exc}", file=sys.stderr)
            if stop_event.is_set():
                break
            woke = wake_classify_event.wait(timeout=classify_sec)
            trigger_name = "post_sync" if woke else "scheduled"

    threads: list[threading.Thread] = []
    t_fetch = threading.Thread(target=_fetch_loop, name="supply-fetch-loop", daemon=True)
    threads.append(t_fetch)
    for p in dock_plats:
        t_dock = threading.Thread(target=_dock_loop, args=(p,), name=f"supply-dock-{p}-loop", daemon=True)
        threads.append(t_dock)
    if classify_enabled:
        t_classify = threading.Thread(target=_classify_loop, name="supply-classify-loop", daemon=True)
        threads.append(t_classify)

    for t in threads:
        t.start()

    try:
        while any(t.is_alive() for t in threads):
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n[run_sync] 收到停止信号，正在安全结束当前批次并释放连接...")
        stop_event.set()
        wake_classify_event.set()
        for t in threads:
            t.join(timeout=10.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
