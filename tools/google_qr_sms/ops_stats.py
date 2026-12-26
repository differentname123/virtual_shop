# -*- coding: utf-8 -*-
"""Google 账号验证本地运营统计与待处理队列概览脚本 (`tools/google_qr_sms/ops_stats.py`)。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any, Dict, List, Optional, Sequence

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core.paths import DEFAULT_LOG_DIR
from tools.google_login.ops_stats import collect_ops_stats, format_ops_report
from tools.google_qr_sms.key_store import (
    DEFAULT_CHECKIN_DB_PATH,
    format_entry_mode_label,
    normalize_review_status,
)

DEFAULT_CHECKIN_AUDIT_LOG_PATH = DEFAULT_LOG_DIR / "google_checkin_audit.log"
DEFAULT_CHECKIN_SCREENSHOT_DIR = DEFAULT_LOG_DIR / "google_checkin_screenshots"


def collect_checkin_ops_stats(
    db_path: Path = DEFAULT_CHECKIN_DB_PATH,
    *,
    audit_log_path: Path = DEFAULT_CHECKIN_AUDIT_LOG_PATH,
    screenshot_dir: Path = DEFAULT_CHECKIN_SCREENSHOT_DIR,
    days: int = 7,
    recent_limit: int = 10,
) -> Dict[str, Any]:
    """复用底层运营统计，并补充待处理队列分布（含客户联系 QQ）。"""
    report = collect_ops_stats(
        db_path=db_path,
        audit_log_path=audit_log_path,
        screenshot_dir=screenshot_dir,
        days=days,
        recent_limit=recent_limit,
    )
    review_counts = {"pending": 0, "processing": 0, "approved": 0, "rejected": 0, "custom": 0}
    oldest_pending: List[Dict[str, str]] = []
    target_db = Path(db_path)
    if target_db.is_file():
        conn = sqlite3.connect(f"{target_db.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            ak_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(access_keys)").fetchall()
            }
            qq_select = "contact_qq" if "contact_qq" in ak_cols else "'' AS contact_qq"
            mode_select = "entry_mode" if "entry_mode" in ak_cols else "'' AS entry_mode"
            issue_select = "issue_desc" if "issue_desc" in ak_cols else "'' AS issue_desc"
            rows = conn.execute(
                f"""
                SELECT access_key, bound_email, {qq_select}, {mode_select}, {issue_select}, review_status, review_message, registered_at, updated_at
                FROM access_keys
                WHERE status = 'succeeded'
                ORDER BY CASE WHEN registered_at = '' THEN updated_at ELSE registered_at END ASC
                """
            ).fetchall()
            for r in rows:
                canon = normalize_review_status(str(r["review_status"] or ""))
                review_counts[canon] = review_counts.get(canon, 0) + 1
                if canon in ("pending", "processing") and len(oldest_pending) < 10:
                    oldest_pending.append(
                        {
                            "access_key": str(r["access_key"] or ""),
                            "email": str(r["bound_email"] or ""),
                            "contact_qq": str(r["contact_qq"] or ""),
                            "entry_mode": str(r["entry_mode"] or ""),
                            "issue_desc": str(r["issue_desc"] or ""),
                            "review_status": canon,
                            "registered_at": str(r["registered_at"] or r["updated_at"] or ""),
                        }
                    )
        finally:
            conn.close()
    report["review_queue"] = {
        "counts": review_counts,
        "oldest_pending": oldest_pending,
    }
    return report


def format_checkin_ops_report(report: Dict[str, Any]) -> str:
    base = format_ops_report(report).replace(
        "Google 账号验证运营统计总览",
        "Google 账号验证与待处理队列统计总览",
        1,
    )
    rq = report.get("review_queue") or {}
    cnts = rq.get("counts") or {}
    lines = [
        base,
        "",
        "【8. 待处理验证队列分布（已受理入队）】",
        (
            f"  等待处理={cnts.get('pending', 0)} | 处理中={cnts.get('processing', 0)} "
            f"| 已通过={cnts.get('approved', 0)} | 未通过={cnts.get('rejected', 0)}"
        ),
    ]
    pending_items = rq.get("oldest_pending") or []
    if pending_items:
        lines.append(f"  最早待办(最多显示 {len(pending_items)} 条):")
        for item in pending_items:
            qq_part = f" | QQ={item['contact_qq']}" if item.get("contact_qq") else ""
            issue_part = f" | 问题={item['issue_desc']}" if item.get("issue_desc") else ""
            mode_label = format_entry_mode_label(item.get("entry_mode") or "")
            lines.append(
                f"    [{item['registered_at']}] key={item['access_key']} | {item['email']}{qq_part}{issue_part} | 方式={mode_label} | 状态={item['review_status']}"
            )
    else:
        lines.append("  当前无等待处理的验证账号。")
    lines.append("=" * 68)
    return "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Google 账号验证本地运营数据统计工具")
    parser.add_argument("--days", type=int, default=7, help="查看最近几天的每日趋势（默认 7 天）")
    parser.add_argument("--recent", type=int, default=10, help="最近失败明细条数（默认 10 条）")
    parser.add_argument("--db", type=Path, default=DEFAULT_CHECKIN_DB_PATH, help="指定审计数据库路径")
    parser.add_argument("--json", action="store_true", help="输出原始 JSON 结果")
    args = parser.parse_args(list(argv) if argv is not None else None)

    report = collect_checkin_ops_stats(db_path=args.db, days=args.days, recent_limit=args.recent)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_checkin_ops_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
