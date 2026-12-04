# -*- coding: utf-8 -*-
"""
脚本 1 · 上游数据源定时拉取与并行清洗打标分组守护进程（python run_sync.py）。

职责边界清晰、双任务并行互补：
1. 定时拉取任务（`.supply_sync.lock`）：按 settings.ENABLED_SOURCES 定时抓取所有启用数据源，写入 MongoDB 并生成监控日志与对比档案；
2. 定时清洗打标任务（`.supply_canon.lock`，独立并行）：启动即清洗库内已有历史数据，每次拉取结束后自动提前唤醒，并按间隔定时补标新标题，输出精简汇总日志 (`logs/supply_classify.log` 与 `logs/supply_classify_runs.jsonl`)。

常用参数：
- 默认（无参数）：双定时循环并行持续运行（拉取 + 并行清洗打标分组）；
- `--once`：执行一轮拉取 + 一轮清洗打标后退出；
- `--classify-only`：仅执行一轮现有数据的清洗打标分组后退出（可配合 `--retag` 全量重刷）；
- `--skip-classify`：仅执行拉取，不启动清洗打标任务。
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

import settings as app_settings
from catalog.sync import sync_supply_to_catalog
from core.logging_utils import configure_console_encoding
from core.paths import DEFAULT_LOG_DIR
from core.runtime_io import CrossProcessFileLock, SyncLockBusyError
from supply.adapters import build_default_registry
from supply.canonicalizer import run_canonicalize_pass
from supply.runner import generate_markdown_report, run_ingestion
from supply.store import SupplyStore

_DEFAULT_REPORT_PATH = Path(__file__).resolve().parent / "supply" / "SOURCE_INGESTION_REPORT.md"
_SYNC_LOCK_PATH = DEFAULT_LOG_DIR / ".supply_sync.lock"
_CLASSIFY_LOCK_PATH = DEFAULT_LOG_DIR / ".supply_canon.lock"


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
                    generate_markdown_report(
                        store,
                        registry,
                        _DEFAULT_REPORT_PATH,
                        enabled_sources=sources,
                    )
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
        print("[run_classify] 检测到另一清洗任务正在运行，本轮已跳过。")
        return
    st = res.get("status", "unknown")
    cov = res.get("coverage_pct", 0.0)
    extra = ""
    if st in ("skipped_no_key", "auth_error", "error") and res.get("error_summary"):
        extra = f" | 提示={res['error_summary']}"
    elif res.get("pending_after", 0) > 0:
        extra = f" | 待处理剩余={res['pending_after']}条"
    print(
        f"[run_classify] 清洗 {res.get('run_id', '-')} ({st}, 模型组={res.get('model_group', 'low')}) | "
        f"更新={res.get('offers_updated', 0)}条 [规则={res.get('structured_applied', 0)}, "
        f"缓存={res.get('cache_applied', 0)}, AI={res.get('llm_offers_applied', 0)}] | "
        f"覆盖={res.get('active_offers_tagged', 0)}/{res.get('active_offers_total', 0)} ({cov}%) | "
        f"分组 L1={res.get('groups_l1_count', 0)} / L2={res.get('groups_l2_count', 0)}{extra}"
    )


def main() -> int:
    configure_console_encoding()
    args = set(sys.argv[1:])
    once = "--once" in args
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

    interval_min = int(getattr(app_settings, "AUTO_SYNC_INTERVAL_MINUTES", 120))
    interval_sec = max(60, interval_min * 60)
    classify_enabled = bool(getattr(app_settings, "AUTO_CLASSIFY_ENABLED", True)) and not skip_classify
    classify_min = int(getattr(app_settings, "AUTO_CLASSIFY_INTERVAL_MINUTES", 15))
    classify_sec = max(60, classify_min * 60)

    if once:
        print(
            f"[run_sync] 单次模式启动 | 启用源={len(getattr(app_settings, 'ENABLED_SOURCES', []))} | "
            f"同步清洗打标={'开启' if classify_enabled else '关闭'}"
        )
        try:
            res = run_once_sync(update_report=True)
            _print_sync_summary(res)
            if classify_enabled:
                cres = run_once_classify(trigger="once", retag=retag)
                _print_classify_summary(cres)
            return 0
        except Exception as exc:
            print(f"[run_sync] 单次执行异常: {exc}", file=sys.stderr)
            return 1

    print(
        f"[run_sync] 双定时守护已启动 | 拉取=每 {interval_min} 分钟 (源={len(getattr(app_settings, 'ENABLED_SOURCES', []))}) | "
        f"并行清洗打标={'每 ' + str(classify_min) + ' 分钟 + 拉后自动唤醒' if classify_enabled else '关闭'}"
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
            t.join(timeout=5.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
