# -*- coding: utf-8 -*-
"""Hero-SMS 自助接码网站直接启动脚本（无需命令行参数）。

直接运行本文件即可一键启动：
1. 买家自助接码网页服务（默认 http://127.0.0.1:8090）；
2. 后台每小时自动刷新一次近 12 小时国家优选排名（10% 成功率分组 + 组内最低价优先）。
"""

from __future__ import annotations

import sys
from pathlib import Path

# 直接运行脚本时自动把仓库根目录加入模块搜索路径，避免在 IDE 里右键运行报找不到包
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.hero_sms.config import load_config
from tools.hero_sms.web_server import configure_logging, run_server


def main() -> None:
    configure_logging()
    cfg = load_config()
    print(
        f"Hero-SMS 接码服务已启动: http://{cfg.host}:{cfg.port} "
        f"（每 {cfg.rank_refresh_sec // 60} 分钟自动更新榜单，Ctrl+C 停止）",
        flush=True,
    )
    run_server()


if __name__ == "__main__":
    main()
