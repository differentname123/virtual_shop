# -*- coding: utf-8 -*-
"""手动打开指定账号留存 Chrome 目录的调试脚本（直接运行，无需命令行参数）。

用法：
1. 在下方 `PROFILE_TARGET` 填入以下任意一种：
   - 完整路径：r"W:\\temp\\chatgpt_accounts\\2434954452_qq_com"
   - 目录名：  "2434954452_qq_com"
   - 账号邮箱："2434954452@qq.com"
   - 留空 "" ：自动列出所有已生成的账号目录，在控制台输入序号即可打开
2. 右键直接运行本文件，会打开可见 Chrome 窗口供手动检查/调整；关闭全部窗口后自动保存退出。
"""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Optional

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.chatgpt_rebind.browser_flow import (
    CHATGPT_ACCOUNT_URL,
    get_account_profile_dir,
    open_saved_profile,
)
from tools.chatgpt_rebind.config import load_config

# ==================== 直接改下面参数后点击运行 ====================
PROFILE_TARGET = ""                        # 留空 "" 自动列表选择；或直接填邮箱 / 目录名 / 完整路径
START_URL = CHATGPT_ACCOUNT_URL            # 打开后默认进入的页面
PROXY_OVERRIDE: Optional[str] = None       # None=跟随 config 默认代理；""=直连；或填 "http://127.0.0.1:7890"
# ===============================================================


def _resolve_target_dir(raw_target: str, base_dir: str) -> str:
    text = str(raw_target or "").strip()
    root = Path(base_dir)

    if not text:
        dirs = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True) if root.is_dir() else []
        if not dirs:
            raise SystemExit(f"目录 {root} 下暂无已留存的账号目录，请先运行一次换绑或登录流程。")
        print(f"已找到 {len(dirs)} 个账号目录（按最近使用倒序）：")
        for idx, d in enumerate(dirs):
            print(f"  [{idx}] {d}")
        raw_idx = input(f"请输入要打开的序号（0~{len(dirs) - 1}，直接回车打开 0）：").strip()
        chosen = 0 if raw_idx == "" else int(raw_idx)
        if not (0 <= chosen < len(dirs)):
            raise SystemExit("序号超出范围。")
        return str(dirs[chosen])

    p = Path(text)
    if p.is_dir():
        return str(p.resolve())
    if "@" in text and "/" not in text and "\\" not in text:
        return get_account_profile_dir(text, base_dir)
    under_base = root / text
    if under_base.is_dir():
        return str(under_base.resolve())
    return str(p.resolve())


def main() -> None:
    cfg = load_config()
    base_dir = cfg.resolve_profile_base_dir()
    proxy = cfg.resolve_proxy() if PROXY_OVERRIDE is None else str(PROXY_OVERRIDE).strip()
    target_dir = _resolve_target_dir(PROFILE_TARGET, base_dir)
    print(f"代理设置: {proxy or '直连'}")
    open_saved_profile(target_dir, proxy=proxy, start_url=START_URL)


if __name__ == "__main__":
    main()
