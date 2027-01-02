# -*- coding: utf-8 -*-
"""
脚本 4 · 16688 卡网 (16688.com.cn) 专用登录、检活与手动全量拉取脚本（python run_16688.py）。

说明：常规全量定时同步已统一收口至 `run_sync.py`（见 `settings.AUTO_DOCK_SYNC_PLATFORMS`）；
本脚本保留用于交互式登录（`--mode login`）、凭证检活（`--mode check`）、店铺提码与手动单次拉取。

直接修改下方核心变量（或通过 `--mode` 命令行覆盖）即可运行：
- MODE = "pull"  : 自动完成两阶段全量拉取——
                   1) 后台货源发现 + 公开店铺档案补齐 + 低档大模型提码 + resolveDockCode 验真；
                   2) 遍历全部商家增量拉取商品及实时库存（30 分钟内已拉过的自动跳过）；
- MODE = "shops" : 仅运行公开店铺档案收集与低档大模型批量提码（无需登录态）；
- MODE = "login" : 弹出专用浏览器窗口登录一次，关闭窗口即自动保存会话与凭证；
- MODE = "check" : 校验本地保存的 16688 凭证或持久化会话连通性。
"""
from __future__ import annotations

import argparse
from typing import Optional, Sequence

from supply.faka_16688 import run_faka_16688_task

# 1. 运行模式："pull" / "shops" / "login" / "check"
MODE = "pull"

# 2. 增量冷却分钟数：最近 N 分钟内已成功拉取商品的商家自动跳过；设为 0 则强制重拉商品
SKIP_RECENT_MINUTES = 30

# 3. 专用持久化浏览器目录（保持默认即可）
PROFILE_DIR = "browser_sessions/faka_16688_merchant"

# 4. 每次请求间隔秒数（与 settings.AUTO_DOCK_SYNC_REQUEST_INTERVAL_SECONDS 对齐，叠加随机抖动 ≈ 0.8~1.35s）
REQUEST_INTERVAL_SECONDS = 0.8

# 5. 额外补充的私人对接码或商户号列表（如 ["harvey", "99999"]）
EXTRA_AGENT_KEYS: list[str] = []

# 6. 是否自动申请成为供货商代理（默认关闭；开启后仅绑定供货商代理关系以解锁潜在私密货源并回收官方对接码，绝不上架商品至您的店铺）
AUTO_APPLY_AGENT = False


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="16688 卡网货源广场登录、店铺提码与全量拉取")
    parser.add_argument(
        "--mode",
        choices=("pull", "shops", "login", "check"),
        default=MODE,
        help="运行模式: pull / shops / login / check",
    )
    parser.add_argument(
        "--skip-recent-minutes",
        type=float,
        default=SKIP_RECENT_MINUTES,
        help="增量冷却分钟数（0 表示强制重拉）",
    )
    parser.add_argument(
        "--profile-dir",
        default=PROFILE_DIR,
        help="专用持久化浏览器目录路径",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=REQUEST_INTERVAL_SECONDS,
        help="请求间隔秒数（最低 0.15s）",
    )
    parser.add_argument(
        "--auto-apply-agent",
        action="store_true",
        default=AUTO_APPLY_AGENT,
        help="显式启用：自动为未关联的 16688 供货商申请代理（仅关联供货商，绝不上架至个人店铺）",
    )
    args = parser.parse_args(argv)
    return run_faka_16688_task(
        mode=args.mode,
        skip_recent_minutes=args.skip_recent_minutes,
        profile_dir=args.profile_dir,
        request_interval_seconds=args.interval,
        extra_agent_keys=EXTRA_AGENT_KEYS,
        auto_apply_agent=bool(args.auto_apply_agent),
    )


if __name__ == "__main__":
    raise SystemExit(main())
