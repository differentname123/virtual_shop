# -*- coding: utf-8 -*-
"""一键启动可拔插在线工具箱：`python -m tools.web_tools` 默认进入 Web 服务，或透传 CLI 子命令。"""
from __future__ import annotations

import sys

from tools.web_tools.cli import main

if __name__ == "__main__":
    argv = sys.argv[1:] if len(sys.argv) > 1 else ["serve"]
    raise SystemExit(main(argv))
