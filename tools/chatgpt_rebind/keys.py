# -*- coding: utf-8 -*-
"""本地测试卡密生成与统计查看脚本（直接运行，无需命令行参数）。

改完下方 GENERATE_COUNT 后直接运行即可批量生成新卡密并查看近期脱敏成功率汇总。
"""

from __future__ import annotations

from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.chatgpt_rebind.config import load_config
from tools.chatgpt_rebind.store import RebindStore

# 直接改这里的数字后运行即可（0 表示只看已有卡密与统计，不新生成）
GENERATE_COUNT = 5
KEY_NOTE = "本地测试批次"


def main() -> None:
    cfg = load_config()
    store = RebindStore(cfg.db_path)

    if GENERATE_COUNT > 0:
        new_keys = store.create_keys(
            GENERATE_COUNT,
            prefix=cfg.key_prefix,
            max_attempts=cfg.default_max_attempts,
            note=KEY_NOTE,
        )
        print(f"本次新生成 {len(new_keys)} 张卡密：")
        for k in new_keys:
            print(f"  {k}")
        print()

    stats = store.summarize_runs(limit=100)
    print(
        f"近期实证汇总（最近 {stats['total_runs']} 次）："
        f"成功 {stats['succeeded']} / 失败 {stats['failed']} | "
        f"Cloudflare 拦截 {stats['cloudflare_hits']} | "
        f"旧邮锁死 {stats['old_email_locked_hits']}"
    )
    print("\n最近 15 张卡密状态：")
    for rec in store.list_keys(limit=15):
        print(
            f"  {rec.code}  status={rec.status:<9}  attempts={rec.attempt_count}/{rec.max_attempts}"
            + (f"  new={rec.completed_new_email}" if rec.completed_new_email else "")
        )


if __name__ == "__main__":
    main()
