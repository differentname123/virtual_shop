# -*- coding: utf-8 -*-
"""
脚本 2 · 全站网页与配套服务一键启动脚本（PyCharm 右键运行 run_web.py 即可）。

职责单一：
- 启动公开商品展示前台、买家纯净提货页 `/get` 与店铺管理台 `/manage`（默认 8888；本机 127.0.0.1 直连可按 settings.MANAGE_LOCAL_NO_AUTH 免密体验）
- 启动内部运营工作台（默认 8889，用于查看拉取监控、原始报价与管理前台商品库）
- 启动独立白标核验壳（默认 8895，零代码耦合，由本脚本顺手一并拉起方便本地一键启停，上线可单独部署）
- 停止本脚本（Ctrl+C 或 PyCharm 点击停止按钮）时统一优雅关闭全部端口，不留后台残留进程；
- 不包含任何后台自动爬虫线程，与定时采集脚本 `run_sync.py` 完全物理独立。
"""
from __future__ import annotations

import ipaddress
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


def _detect_lan_ipv4() -> str:
    """探测本机真实局域网 IPv4（优先 192.168.* / 10.*，避开 Clash 198.18.* 与回环地址）。"""
    candidates: list[str] = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip_str = str(info[4][0])
            try:
                ip_obj = ipaddress.IPv4Address(ip_str)
            except ValueError:
                continue
            if ip_obj.is_loopback or ip_obj.is_link_local or ip_str.startswith("198.18."):
                continue
            if ip_obj.is_private:
                candidates.append(ip_str)
    except Exception:
        pass
    # 优先常规家庭/办公路由器网段 192.168.*，其次 10.*，最后 172.*（常为 WSL/Docker 虚拟网卡）
    for prefix in ("192.168.", "10.", "172."):
        for ip_str in candidates:
            if ip_str.startswith(prefix):
                return ip_str
    return ""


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


def _start_workbench_thread(*, wb_host: str, wb_port: int) -> Optional[tuple[uvicorn.Server, threading.Thread]]:
    """在本地守护线程启动内部查看与管理工作台。"""
    if not getattr(app_settings, "WORKBENCH_ENABLED", True):
        return None

    wb_app = create_workbench_app(refresh_fn=run_once_sync, classify_fn=run_once_classify)
    config = uvicorn.Config(wb_app, host=wb_host, port=wb_port, log_level="warning")
    server = uvicorn.Server(config)
    # 非主线程启动 Uvicorn 必须置空信号处理器，否则会触发 ValueError: signal only works in main thread
    server.install_signal_handlers = lambda: None  # type: ignore[method-assign]

    thread = threading.Thread(target=server.run, name="virtual-shop-workbench", daemon=True)
    thread.start()
    return server, thread


def _start_antigravity_shell_thread(*, shell_host: str, shell_port: int) -> Optional[tuple[uvicorn.Server, threading.Thread]]:
    """在独立守护线程启动无状态白标核验壳（积木 4，与主商城零代码耦合，PyCharm 一键启停）。"""
    if not getattr(app_settings, "ANTIGRAVITY_SHELL_ENABLED", True):
        return None

    from tools.antigravity_shell.app import app as shell_app

    config = uvicorn.Config(shell_app, host=shell_host, port=shell_port, log_level="warning")
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None  # type: ignore[method-assign]

    thread = threading.Thread(target=server.run, name="antigravity-white-label-shell", daemon=True)
    thread.start()
    return server, thread


def main() -> int:
    configure_console_encoding()

    # 若本地 settings.py 显式开启了本机回环免密体验开关（且外部未覆盖环境变量），仅对 127.0.0.1 直连生效
    if (
        "VIRTUAL_SHOP_MANAGE_LOCAL_NO_AUTH" not in os.environ
        and bool(getattr(app_settings, "MANAGE_LOCAL_NO_AUTH", False))
    ):
        os.environ["VIRTUAL_SHOP_MANAGE_LOCAL_NO_AUTH"] = "1"

    host = os.environ.get("VIRTUAL_SHOP_HOST", getattr(app_settings, "HOST", "127.0.0.1"))
    port = int(os.environ.get("VIRTUAL_SHOP_PORT", str(getattr(app_settings, "PORT", 8888))))
    wb_enabled = bool(getattr(app_settings, "WORKBENCH_ENABLED", True))
    wb_host = str(os.environ.get("VIRTUAL_SHOP_WORKBENCH_HOST", getattr(app_settings, "WORKBENCH_HOST", "127.0.0.1"))).strip() or "127.0.0.1"
    wb_port = int(os.environ.get("VIRTUAL_SHOP_WORKBENCH_PORT", str(getattr(app_settings, "WORKBENCH_PORT", 8889))))
    shell_enabled = bool(getattr(app_settings, "ANTIGRAVITY_SHELL_ENABLED", True))
    shell_host = str(os.environ.get("ANTIGRAVITY_SHELL_HOST", getattr(app_settings, "ANTIGRAVITY_SHELL_HOST", "127.0.0.1"))).strip() or "127.0.0.1"
    shell_port = int(os.environ.get("ANTIGRAVITY_SHELL_PORT", str(getattr(app_settings, "ANTIGRAVITY_SHELL_PORT", 8895))))

    if not _is_port_available(host, port):
        print(f"[run_web] 启动失败：公开前台端口 {host}:{port} 已被占用，请先关闭旧的网页进程后再试。", file=sys.stderr)
        return 1
    if wb_enabled and not _is_port_available(wb_host, wb_port):
        print(f"[run_web] 启动失败：本机工作台端口 {wb_host}:{wb_port} 已被占用，请先关闭旧的网页进程后再试。", file=sys.stderr)
        return 1
    if shell_enabled and not _is_port_available(shell_host, shell_port):
        print(f"[run_web] 启动失败：白标核验壳端口 {shell_host}:{shell_port} 已被占用，请先关闭旧的进程后再试。", file=sys.stderr)
        return 1

    bg_servers: list[tuple[uvicorn.Server, threading.Thread]] = []
    try:
        wb_handle = _start_workbench_thread(wb_host=wb_host, wb_port=wb_port)
        if wb_handle is not None:
            bg_servers.append(wb_handle)
        shell_handle = _start_antigravity_shell_thread(shell_host=shell_host, shell_port=shell_port)
        if shell_handle is not None:
            bg_servers.append(shell_handle)

        from gateway.app import app as gateway_app

        display_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
        wb_display_host = "127.0.0.1" if wb_host in ("0.0.0.0", "::", "") else wb_host
        shell_display_host = "127.0.0.1" if shell_host in ("0.0.0.0", "::", "") else shell_host
        lan_ip = _detect_lan_ipv4() if host in ("0.0.0.0", "::", "") else ""
        print(f"[run_web] 公开展示前台（本机）：http://{display_host}:{port} (独立展示 products 数据库)")
        print(f"[run_web] 买家纯净提货页（本机）：http://{display_host}:{port}/get")
        local_no_auth_tip = "（本机免密已开）" if os.environ.get("VIRTUAL_SHOP_MANAGE_LOCAL_NO_AUTH") == "1" else ""
        print(f"[run_web] 店铺管理台（本机）：http://{display_host}:{port}/manage {local_no_auth_tip}")
        if shell_enabled:
            print(f"[run_web] 独立白标核验壳（本机）：http://{shell_display_host}:{shell_port}")
        if lan_ip:
            print(f"[run_web] 📱 同 WiFi 手机访问前台：http://{lan_ip}:{port}")
            print(f"[run_web] 📱 同 WiFi 手机提货页：http://{lan_ip}:{port}/get")
            print(f"[run_web] 📱 同 WiFi 手机管理台：http://{lan_ip}:{port}/manage（手机访问需输管理密码，登一次记 30 天）")
            if shell_enabled and shell_host in ("0.0.0.0", "::", ""):
                print(f"[run_web] 📱 同 WiFi 手机白标核验壳：http://{lan_ip}:{shell_port}")
        if wb_enabled:
            print(f"[run_web] 本机工作台与监控（点击访问）：http://{wb_display_host}:{wb_port}")
            print(f"[run_web] 履约与密钥工作台（点击访问）：http://{wb_display_host}:{wb_port}/fulfillment")
            if lan_ip and wb_host in ("0.0.0.0", "::", ""):
                print(f"[run_web] 📱 同 WiFi 手机工作台：http://{lan_ip}:{wb_port}/fulfillment")
        uvicorn.run(gateway_app, host=host, port=port)
    finally:
        # 停机或启动异常时确定性通知所有伴随子服务退出并等待释放端口
        for srv, _ in bg_servers:
            srv.should_exit = True
        for _, th in bg_servers:
            th.join(timeout=2.0)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
