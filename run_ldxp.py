# -*- coding: utf-8 -*-
"""
脚本 3 · 链动小铺 (wzyp.cn) 专用登录与手动全量拉取脚本（python run_ldxp.py）。

说明：常规全量定时同步已统一收口至 `run_sync.py`（见 `settings.AUTO_DOCK_SYNC_PLATFORMS`）；
本脚本保留用于交互式登录（`MODE = "login"`）与手动单次全量拉取。

直接修改下方 5 个核心变量即可运行：
- MODE = "login" : 弹出专用浏览器窗口登录一次，关闭窗口即自动保存会话与凭证；
- MODE = "pull"  : 自动完成两阶段拉取——
                   1) 收集全网对接码（广场名录 + 非广场新店公开档案 + 低档大模型批量提码）；
                   2) 遍历全部对接码增量拉取商品及详情（30 分钟内已拉过的自动跳过）。
"""
from __future__ import annotations

from supply.ldxp_square import run_ldxp_task

# 1. 运行模式："login"（登录）或 "pull"（自动收集对接码并增量拉取商品）
MODE = "login"

# 2. 增量冷却分钟数：最近 N 分钟内已成功拉取商品的对接码自动跳过；设为 0 则强制重拉商品
SKIP_RECENT_MINUTES = 30

# 3. 专用持久化浏览器目录（保持默认即可）
PROFILE_DIR = "browser_sessions/ldxp_merchant"

# 4. 每次请求间隔秒数（与 settings.AUTO_DOCK_SYNC_REQUEST_INTERVAL_SECONDS 对齐，叠加随机抖动 ≈ 0.8~1.35s）
REQUEST_INTERVAL_SECONDS = 0.8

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
