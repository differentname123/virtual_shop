# -*- coding: utf-8 -*-
"""单入口启动脚本：直接运行即可同时启动公开商店前台、内部选品工作台与后台定时自动刷新。"""
from __future__ import annotations

import os
import sys
import threading
import time
from typing import Optional

import uvicorn

import settings as app_settings
from catalog.seed import main as seed_main
from catalog.sync import main as sync_main, sync_supply_to_catalog
from supply.adapters import build_default_registry
from supply.runner import run_ingestion
from supply.store import SupplyStore
from workbench.app import create_workbench_app


def run_once_refresh(
    *,
    sources: list[str],
    workers: int = 4,
    timeout: float = 25.0,
) -> dict[str, object]:
    """执行单次后台闭环更新：拉取启用货源 -> 写入 supply_offers -> 同步上架前台 products。"""
    registry = build_default_registry()
    store = SupplyStore()
    try:
        summary, _ = run_ingestion(
            registry,
            store,
            sources=sources,
            workers=max(1, int(workers)),
            timeout=float(timeout),
        )
    finally:
        store.close()
    cat_res = sync_supply_to_catalog()
    return {
        "sources": summary.total_selected,
        "upserted": summary.total_upserted_offers,
        "status": summary.counts_by_status,
        "catalog_items": cat_res.get("canonical_items", 0),
    }


def _start_background_sync_thread() -> Optional[threading.Thread]:
    """按 settings.py 启动后台定时拉取与同步上架守护线程。"""
    if not getattr(app_settings, "AUTO_SYNC_ENABLED", False):
        return None
    sources = [str(s).strip() for s in getattr(app_settings, "ENABLED_SOURCES", []) if str(s).strip()]
    if not sources:
        return None

    # 最低 60 秒间隔，防止误配置成 0 或负数时死循环高频请求上游触发风控封禁
    interval_sec = max(60, int(getattr(app_settings, "AUTO_SYNC_INTERVAL_MINUTES", 120)) * 60)
    on_startup = bool(getattr(app_settings, "AUTO_SYNC_ON_STARTUP", False))
    workers = int(getattr(app_settings, "AUTO_SYNC_WORKERS", 4))
    timeout = float(getattr(app_settings, "AUTO_SYNC_TIMEOUT_SECONDS", 25.0))

    def _worker() -> None:
        if not on_startup:
            time.sleep(interval_sec)
        while True:
            try:
                res = run_once_refresh(sources=sources, workers=workers, timeout=timeout)
                print(
                    f"[auto_sync] 完成 {res['sources']} 个源刷新 -> 入库 {res['upserted']} 条 | "
                    f"前台在架 {res['catalog_items']} 条 | 状态 {res['status']}"
                )
            except Exception as exc:
                print(f"[auto_sync] 本轮更新异常（不影响前台访问，下周期重试）: {exc}", file=sys.stderr)
            time.sleep(interval_sec)

    thread = threading.Thread(target=_worker, name="virtual-shop-auto-sync", daemon=True)
    thread.start()
    return thread


def _start_workbench_thread() -> Optional[threading.Thread]:
    """在本地守护线程启动内部选品与监控工作台（严禁暴露给公网，仅绑定 WORKBENCH_HOST）。"""
    if not getattr(app_settings, "WORKBENCH_ENABLED", True):
        return None

    wb_host = str(os.environ.get("VIRTUAL_SHOP_WORKBENCH_HOST", getattr(app_settings, "WORKBENCH_HOST", "127.0.0.1"))).strip() or "127.0.0.1"
    wb_port = int(os.environ.get("VIRTUAL_SHOP_WORKBENCH_PORT", str(getattr(app_settings, "WORKBENCH_PORT", 8889))))

    def _refresh_now() -> dict[str, object]:
        sources = [str(s).strip() for s in getattr(app_settings, "ENABLED_SOURCES", []) if str(s).strip()]
        workers = int(getattr(app_settings, "AUTO_SYNC_WORKERS", 4))
        timeout = float(getattr(app_settings, "AUTO_SYNC_TIMEOUT_SECONDS", 25.0))
        return run_once_refresh(sources=sources, workers=workers, timeout=timeout)

    wb_app = create_workbench_app(refresh_fn=_refresh_now)
    config = uvicorn.Config(wb_app, host=wb_host, port=wb_port, log_level="warning")
    server = uvicorn.Server(config)
    # Uvicorn 在非主线程运行必须置空信号处理器，否则会触发 ValueError: signal only works in main thread
    server.install_signal_handlers = lambda: None  # type: ignore[method-assign]

    thread = threading.Thread(target=server.run, name="virtual-shop-workbench", daemon=True)
    thread.start()
    return thread


def main() -> int:
    if "--seed" in sys.argv[1:]:
        code = seed_main()
        if code != 0:
            return code
    if "--sync" in sys.argv[1:]:
        code = sync_main([])
        if code != 0:
            return code

    _start_background_sync_thread()
    _start_workbench_thread()

    host = os.environ.get("VIRTUAL_SHOP_HOST", getattr(app_settings, "HOST", "0.0.0.0"))
    port = int(os.environ.get("VIRTUAL_SHOP_PORT", str(getattr(app_settings, "PORT", 8888))))
    wb_host = str(getattr(app_settings, "WORKBENCH_HOST", "127.0.0.1"))
    wb_port = int(getattr(app_settings, "WORKBENCH_PORT", 8889))
    sync_tip = (
        f"后台自动刷新已开启（{len(getattr(app_settings, 'ENABLED_SOURCES', []))} 源 / "
        f"每 {getattr(app_settings, 'AUTO_SYNC_INTERVAL_MINUTES', 120)} 分钟）"
        if getattr(app_settings, "AUTO_SYNC_ENABLED", False)
        else "后台自动刷新已关闭"
    )
    print(f"[virtual_shop] 公开展示前台：http://127.0.0.1:{port} | {sync_tip}")
    if getattr(app_settings, "WORKBENCH_ENABLED", True):
        print(f"[virtual_shop] 内部选品工作台（仅限本机）：http://{wb_host}:{wb_port}")
    uvicorn.run("gateway.app:app", host=host, port=port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
