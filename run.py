# -*- coding: utf-8 -*-
"""单入口启动脚本：python run.py（可选 --seed 写入示例商品 / --sync 同步最新供货商品到前台）。"""
from __future__ import annotations

import os
import sys

import uvicorn

from catalog.seed import main as seed_main
from catalog.sync import main as sync_main


def main() -> int:
    if "--seed" in sys.argv[1:]:
        code = seed_main()
        if code != 0:
            return code
    if "--sync" in sys.argv[1:]:
        code = sync_main([])
        if code != 0:
            return code

    host = os.environ.get("VIRTUAL_SHOP_HOST", "0.0.0.0")
    port = int(os.environ.get("VIRTUAL_SHOP_PORT", "8888"))
    print(f"[virtual_shop] 网站已启动：http://127.0.0.1:{port}")
    uvicorn.run("gateway.app:app", host=host, port=port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
