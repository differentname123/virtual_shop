# -*- coding: utf-8 -*-
"""
脚本 3 · 链动小铺 (wzyp.cn) 登录、增量商品拉取与全网店铺档案脚本（python run_ldxp.py）。

直接修改下方 5 个核心变量即可运行：
- MODE = "login" : 弹出专用浏览器窗口登录一次，关闭窗口即自动保存会话与凭证；
- MODE = "pull"  : 自动无头取凭证，增量拉取广场 + 私人对接码商品入库（跳过 0 商品空店与近期已拉对接码）；
- MODE = "shops" : 汇总全库链动店铺网址并拉取公开店名与店铺公告/简介原文，写入 supply_ldxp_shops 集合。
"""
from __future__ import annotations

from supply.ldxp_square import run_ldxp_task

# 1. 运行模式："login"（登录）| "pull"（增量拉取商品）| "shops"（汇总店铺并拉取公开档案与公告原文）
MODE = "pull"

# 2. 增量冷却分钟数：最近 N 分钟内已成功拉取的对接码/店铺自动跳过；设为 0 则强制全量重拉
SKIP_RECENT_MINUTES = 30

# 3. 专用持久化浏览器目录（保持默认即可）
PROFILE_DIR = "browser_sessions/ldxp_merchant"

# 4. 每次请求间隔秒数（默认 0.4s，最低 0.15s）
REQUEST_INTERVAL_SECONDS = 0.4

# 5. 额外补充的私人对接码列表（即使商家隐藏了名片也会一并拉取），例如 ["mouli", "qingwaAA"]
EXTRA_AGENT_KEYS: list[str] = []


def main() -> int:
    return run_ldxp_task(
        mode=MODE,
        skip_recent_minutes=SKIP_RECENT_MINUTES,
        profile_dir=PROFILE_DIR,
        request_interval_seconds=REQUEST_INTERVAL_SECONDS,
        extra_agent_keys=EXTRA_AGENT_KEYS,
    )


if __name__ == "__main__":
    raise SystemExit(main())
