# -*- coding: utf-8 -*-
"""
脚本 2 · 网页展示与本机运营工作台启动脚本（python run_web.py）。

职责单一：
- 启动公开普通商品展示前端（http://127.0.0.1:8888，仅读取独立的前台商品库 `products`）
- 启动仅限本机访问的内部工作台（http://127.0.0.1:8889，用于查看各源实时拉取监控/复盘日志、原始报价与管理前台商品库）
- 不包含任何后台自动爬虫线程，与定时任务 `run_sync.py` 完全物理独立，互不干扰。
"""
from __future__ import annotations

import os
import socket
import sys
import threading
from typing import Optional

import uvicorn

import settings as app_settings
from core.logging_utils import configure_console_encoding
from run_sync import run_once_classify, run_once_sync
from workbench.app import create_workbench_app


def _is_port_available(host: str, port: int) -> bool:
    """探测端口是否空闲；先检测活动监听连接，再尝试本地绑定避免双开静默失败。"""
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    try:
        with socket.create_connection((probe_host, port), timeout=0.3):
            return False
    except OSError:
        pass
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def _start_workbench_thread(*, wb_host: str, wb_port: int) -> Optional[threading.Thread]:
    """在本地守护线程启动内部查看与管理工作台（严格仅绑定本机回环）。"""
    if not getattr(app_settings, "WORKBENCH_ENABLED", True):
        return None

    wb_app = create_workbench_app(refresh_fn=run_once_sync, classify_fn=run_once_classify)
    config = uvicorn.Config(wb_app, host=wb_host, port=wb_port, log_level="warning")
    server = uvicorn.Server(config)
    # 非主线程启动 Uvicorn 必须置空信号处理器，否则会触发 ValueError: signal only works in main thread
    server.install_signal_handlers = lambda: None  # type: ignore[method-assign]

    thread = threading.Thread(target=server.run, name="virtual-shop-workbench", daemon=True)
    thread.start()
    return thread


def main() -> int:
    configure_console_encoding()

    host = os.environ.get("VIRTUAL_SHOP_HOST", getattr(app_settings, "HOST", "127.0.0.1"))
    port = int(os.environ.get("VIRTUAL_SHOP_PORT", str(getattr(app_settings, "PORT", 8888))))
    wb_enabled = bool(getattr(app_settings, "WORKBENCH_ENABLED", True))
    wb_host = str(os.environ.get("VIRTUAL_SHOP_WORKBENCH_HOST", getattr(app_settings, "WORKBENCH_HOST", "127.0.0.1"))).strip() or "127.0.0.1"
    wb_port = int(os.environ.get("VIRTUAL_SHOP_WORKBENCH_PORT", str(getattr(app_settings, "WORKBENCH_PORT", 8889))))

    if not _is_port_available(host, port):
        print(f"[run_web] 启动失败：公开前台端口 {host}:{port} 已被占用，请先关闭旧的网页进程后再试。", file=sys.stderr)
        return 1
    if wb_enabled and not _is_port_available(wb_host, wb_port):
        print(f"[run_web] 启动失败：本机工作台端口 {wb_host}:{wb_port} 已被占用，请先关闭旧的网页进程后再试。", file=sys.stderr)
        return 1

    _start_workbench_thread(wb_host=wb_host, wb_port=wb_port)

    from gateway.app import app as gateway_app

    display_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    wb_display_host = "127.0.0.1" if wb_host in ("0.0.0.0", "::", "") else wb_host
    print(f"[run_web] 公开展示前台（点击访问）：http://{display_host}:{port} (独立展示 products 数据库)")
    if wb_enabled:
        print(f"[run_web] 本机工作台与监控（点击访问）：http://{wb_display_host}:{wb_port}")
    uvicorn.run(gateway_app, host=host, port=port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
