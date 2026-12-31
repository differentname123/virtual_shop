# -*- coding: utf-8 -*-
"""ChatGPT 邮箱自助换绑本地一键启动脚本（无需命令行参数）。

直接运行本文件即可启动本地网页与自动换绑服务（默认 http://127.0.0.1:8092）。
首次启动且数据库暂无可用卡密时，会自动生成 1 张本地测试卡密并打印在控制台。
"""

from __future__ import annotations

from pathlib import Path
import sys

# 直接在 IDE 或双击运行时自动将仓库根目录加入模块搜索路径
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.chatgpt_rebind.config import load_config
from tools.chatgpt_rebind.store import RebindStore
from tools.chatgpt_rebind.web_server import DEFAULT_FRPC_CONFIG, TunnelSupervisor, configure_logging, run_server


def main() -> None:
    configure_logging()
    cfg = load_config()
    store = RebindStore(cfg.db_path)

    dev_key_tip = ""
    if cfg.auto_seed_dev_key:
        dev_key = store.ensure_dev_key(prefix=cfg.key_prefix, max_attempts=cfg.default_max_attempts)
        dev_key_tip = f"\n本地测试卡密: {dev_key}"

    proxy = cfg.resolve_proxy() or "直连（未配置代理）"
    mode = "后台无窗口（headless）" if cfg.headless else "可见 Chrome 窗口（便于本地联调观察）"
    tunnel_ok = cfg.auto_start_tunnel and TunnelSupervisor(public_url=cfg.public_url).is_configured()
    tunnel_tip = (
        f"自动拉起 ({cfg.public_url} -> 127.0.0.1:{cfg.port})"
        if tunnel_ok
        else f"未启用（如需公网访问请配置 {DEFAULT_FRPC_CONFIG.name}）"
    )
    print(
        f"ChatGPT 邮箱自助换绑服务已启动: http://{cfg.host}:{cfg.port}\n"
        f"本机状态管理页（仅本机可访问，未做公网穿透）: http://{cfg.admin_host}:{cfg.admin_port}\n"
        f"公网内网穿透: {tunnel_tip}\n"
        f"当前浏览器模式: {mode}\n"
        f"账号目录根路径: {cfg.resolve_profile_base_dir()}\n"
        f"当前代理设置: {proxy}"
        f"{dev_key_tip}\n"
        "按 Ctrl+C 停止服务。",
        flush=True,
    )
    run_server(cfg)


if __name__ == "__main__":
    main()
