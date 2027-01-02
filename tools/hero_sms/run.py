# -*- coding: utf-8 -*-
"""多上游自助接码平台一键启动脚本（在代码编辑器中直接右键运行即可，无需任何参数）。

直接运行本文件即可一键启动：
1. 买家统一核销页面（默认 http://127.0.0.1:8090/）；
2. 站长私密运营管理台（含 7 家上游余额、双视图行情、按商品勾选采购来源、观测日志、批量发卡、卡密作废）；
3. 后台每 30 分钟自动采集一轮 7 家上游行情并落盘观测日志。
"""

from __future__ import annotations

import sys
from pathlib import Path

# 直接运行脚本时自动把仓库根目录加入模块搜索路径，避免在 IDE 里右键运行报找不到包
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.hero_sms.config import load_config
from tools.hero_sms.web_server import _sanitize_admin_path, run_server


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    cfg = load_config()
    base = f"http://{cfg.host}:{cfg.port}"
    slug = _sanitize_admin_path(cfg.admin_path)
    print("=" * 64, flush=True)
    print(f"买家核销入口：   {base}/", flush=True)
    if slug:
        print(f"站长运营管理台： {base}/{slug}", flush=True)
    print(f"行情观测周期：   每 {cfg.rank_refresh_sec // 60} 分钟自动采集 7 家上游并写日志", flush=True)
    print("提示：按 Ctrl+C 或点击编辑器停止按钮即可安全退出。", flush=True)
    print("=" * 64, flush=True)
    run_server()


if __name__ == "__main__":
    main()
