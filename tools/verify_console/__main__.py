# -*- coding: utf-8 -*-
"""``python -m tools.verify_console`` 启动网页（从仓库任意目录调用都能 import）。"""
from __future__ import annotations

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tools.verify_console.app import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
