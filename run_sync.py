# -*- coding: utf-8 -*-
"""
脚本 1 · 上游数据源定时拉取与健康监测守护进程（python run_sync.py）。

职责单一：
1. 按 settings.ENABLED_SOURCES 定时抓取所有启用数据源，真实写入 MongoDB (`supply_offers` / `supply_sources` / `supply_runs` / `supply_events`)；
2. 逐源对比上一轮基线做异常感知（报错/封禁/归零/数量骤降），写可读复盘日志 (`logs/supply_sync.log` 与 `logs/supply_runs.jsonl`)；
3. 自动更新逐源横向对比档案文档 (`supply/SOURCE_INGESTION_REPORT.md`)；
4. 若配置了 SHOP_LISTINGS / CPS_SOURCES 且开启受控同步，仅同步显式规则项（绝不把未筛选爬虫数据塞进前台 products，绝不覆盖 manual_db）。

支持参数：`--once`（执行完本轮拉取后立即退出，适合手动单次验收或外部 cron 调度）。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import settings as app_settings
from catalog.sync import sync_supply_to_catalog
from core.logging_utils import configure_console_encoding
from core.paths import DEFAULT_LOG_DIR
from core.runtime_io import CrossProcessFileLock, SyncLockBusyError
from supply.adapters import build_default_registry
from supply.runner import generate_markdown_report, run_ingestion
from supply.store import SupplyStore

_DEFAULT_REPORT_PATH = Path(__file__).resolve().parent / "supply" / "SOURCE_INGESTION_REPORT.md"
_SYNC_LOCK_PATH = DEFAULT_LOG_DIR / ".supply_sync.lock"


def run_once_sync(*, update_report: bool = True) -> dict[str, object]:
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


def main() -> int:
    configure_console_encoding()
    args = set(sys.argv[1:])
    once = "--once" in args
    interval_min = int(getattr(app_settings, "AUTO_SYNC_INTERVAL_MINUTES", 120))
    # 最低间隔 60 秒，防止误配成 0 触发高频请求被源站封禁
    interval_sec = max(60, interval_min * 60)

    print(
        f"[run_sync] 上游采集与监控已启动 | 启用源={len(getattr(app_settings, 'ENABLED_SOURCES', []))} | "
        f"模式={'单次' if once else f'每 {interval_min} 分钟定时循环'}"
    )
    while True:
        try:
            res = run_once_sync(update_report=True)
            if res.get("skipped"):
                print("[run_sync] 检测到另一进程正在同步中，本轮已安全跳过（防双写互踩）。")
            else:
                failed_cnt = int(res.get("failed_count", len(res.get("anomalies") or [])))
                anom_txt = (
                    f" | 未成功/异常源={failed_cnt}个（原站网址与原因见 logs/supply_sync.log 及 supply/SOURCE_INGESTION_REPORT.md）"
                    if failed_cnt > 0
                    else " | 全部正常"
                )
                status_map = res.get("status") or {}
                active_ok = int(status_map.get("ok", 0)) + int(status_map.get("partial", 0))
                print(
                    f"[run_sync] 批次 {res['run_id']} 完成 | 有货出数={active_ok}/{res['sources']} | "
                    f"抓取={res['fetched']} | 入库={res['upserted']} | 状态={status_map}{anom_txt}"
                )
        except Exception as exc:
            print(f"[run_sync] 本轮执行异常: {exc}", file=sys.stderr)
            if once:
                return 1
        if once:
            return 0
        time.sleep(interval_sec)


if __name__ == "__main__":
    raise SystemExit(main())
