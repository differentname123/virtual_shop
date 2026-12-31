# -*- coding: utf-8 -*-
"""本机卡密生成、统计汇总与完整台账检索脚本（直接运行，无需命令行参数）。

用法：
1. 生成新卡密：把 GENERATE_COUNT 改为大于 0 的数字直接运行；
2. 查单/人工接管：把 QUERY_TARGET 填为卡密、原邮箱、新邮箱或联系 QQ 直接运行，
   会完整列出该单的原账密、2FA 固定密钥（并顺手算出当前最新 6 位动态码）、目标新邮箱、联系 QQ 与留存目录。
"""

from __future__ import annotations

from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.chatgpt_rebind.config import load_config
from tools.chatgpt_rebind.store import KeyRecord, RebindStore
from tools.google_login.totp import get_totp_code

# ==================== 直接改下面参数后点击运行 ====================
GENERATE_COUNT = 0         # >0 时批量生成新卡密；0 表示只查看台账与统计
KEY_NOTE = "本地测试批次"
QUERY_TARGET = ""          # 留空查看最近 15 条；或填卡密/原邮箱/新邮箱/QQ 精准检索
# ===============================================================


def _format_live_totp(secret: str) -> str:
    if not secret:
        return "-"
    try:
        code = get_totp_code(secret, min_remaining_sec=0.0)
        return f"{secret} (当前码: {code})"
    except Exception:
        return secret


def _print_record(rec: KeyRecord) -> None:
    line = (
        f"  {rec.code}  status={rec.status:<9}  attempts={rec.attempt_count}/{rec.max_attempts}"
        f"  qq={rec.contact_qq or '-'}"
    )
    if rec.old_email or rec.new_email:
        line += f"  {rec.old_email or '-'} -> {rec.completed_new_email or rec.new_email or '-'}"
    print(line)
    if rec.old_email or rec.password or rec.totp_secret or rec.last_error_code:
        print(
            f"      密码={rec.password or '-'} | 2FA={_format_live_totp(rec.totp_secret)}"
            f" | 阶段={rec.last_stage or '-'} | 错误={rec.last_error_code or '-'}"
        )
        if rec.profile_dir:
            print(f"      目录={rec.profile_dir}")
        if rec.last_error:
            print(f"      详情={rec.last_error}")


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
        f"Cloudflare 触发 {stats['cloudflare_hits']} | "
        f"旧邮锁死 {stats['old_email_locked_hits']}"
    )

    records = store.find_keys(QUERY_TARGET, limit=15) if QUERY_TARGET.strip() else store.list_keys(limit=15)
    title = f"检索「{QUERY_TARGET.strip()}」结果" if QUERY_TARGET.strip() else "最近 15 张卡密台账"
    print(f"\n{title}（共 {len(records)} 条）：")
    for rec in records:
        _print_record(rec)


if __name__ == "__main__":
    main()
