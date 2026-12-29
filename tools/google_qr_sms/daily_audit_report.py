# -*- coding: utf-8 -*-
"""
上线效果与用户交互留痕复盘统计工具 (`tools/google_qr_sms/daily_audit_report.py`)。

单一职责（只读、零副作用）：
- 汇总 `logs/google_checkin_audit.db`、`logs/checkin_intake_audit.jsonl`、`logs/auto_verify_audit.jsonl`
  与 `logs/online_sms_codes_used.jsonl`；
- 按时间窗口（默认最近 24 小时，或 `--since "2026-12-30 00:00"`）输出大白话中文复盘看板：
  1. 前台客户提交与交互漏斗（成功率、超时/离场、2FA 弹框、登录自动接码、RT 获取率、预检分布）；
  2. 后台自动过验双通道效果（香港低成本 1/2/3 次通过率、触发转美区兜底数与原因、美区 1/2 次通过率、新租卡数、扫脸跳过数）；
  3. 明显「不符合期望」的异常明细清单（带账号、时间、原因与截图名），方便次日快速定位问题。

用法：
    python tools/google_qr_sms/daily_audit_report.py
    python tools/google_qr_sms/daily_audit_report.py --since "2026-12-30 00:00"
    python tools/google_qr_sms/daily_audit_report.py --hours 12
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any, Dict, List, Optional

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core.paths import DEFAULT_LOG_DIR
from tools.google_login.key_store import TZ_CN
from tools.google_qr_sms.auto_worker import DEFAULT_AUTO_VERIFY_AUDIT_PATH
from tools.google_qr_sms.key_store import DEFAULT_CHECKIN_DB_PATH
from tools.google_qr_sms.online_sms_client import DEFAULT_ONLINE_SMS_AUDIT_LOG
from tools.google_qr_sms.web_server import DEFAULT_CHECKIN_INTAKE_AUDIT_PATH


def _parse_ts(raw: str) -> Optional[datetime]:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=TZ_CN)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=TZ_CN)
        except ValueError:
            continue
    return None


def _load_jsonl_since(path: Path, since_dt: datetime) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    out: List[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        dt = _parse_ts(str(obj.get("ts") or obj.get("started_at") or ""))
        if dt is None or dt >= since_dt:
            out.append(obj)
    return out


def _pct(num: int, den: int) -> str:
    if den <= 0:
        return "0.0%"
    return f"{(num / den) * 100:.1f}%"


def build_daily_audit_report(
    *,
    since_dt: datetime,
    db_path: Path = DEFAULT_CHECKIN_DB_PATH,
    intake_log_path: Path = DEFAULT_CHECKIN_INTAKE_AUDIT_PATH,
    auto_log_path: Path = DEFAULT_AUTO_VERIFY_AUDIT_PATH,
    sms_log_path: Path = DEFAULT_ONLINE_SMS_AUDIT_LOG,
) -> str:
    intake_rows = _load_jsonl_since(intake_log_path, since_dt)
    auto_rows = _load_jsonl_since(auto_log_path, since_dt)
    sms_rows = _load_jsonl_since(sms_log_path, since_dt)

    db_orders: List[Dict[str, Any]] = []
    if db_path.is_file():
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        try:
            for r in conn.execute(
                """
                SELECT access_key, bound_email, status, review_status, entry_mode, issue_desc,
                       ag_precheck_status, auto_status, auto_attempts, auto_new_cards,
                       length(coalesce(antigravity_rt, '')) AS rt_len,
                       admin_note, registered_at, updated_at
                FROM access_keys
                WHERE coalesce(bound_email, '') != ''
                ORDER BY updated_at DESC
                """
            ).fetchall():
                d = dict(r)
                dt = _parse_ts(str(d.get("updated_at") or d.get("registered_at") or ""))
                if dt is not None and dt >= since_dt:
                    db_orders.append(d)
        finally:
            conn.close()

    lines: List[str] = []
    lines.append("=" * 68)
    lines.append(f"过验证系统上线复盘报告（统计起点：{since_dt.strftime('%Y-%m-%d %H:%M')} 至今）")
    lines.append("=" * 68)

    # 一、前台客户交互留痕
    lines.append(f"\n【一、前台客户提交与交互明细】（共 {len(intake_rows)} 人次）")
    if not intake_rows:
        lines.append("  （该时间段内暂无前台提交留痕记录）")
    else:
        res_cnt = Counter(str(r.get("final_result") or "-") for r in intake_rows)
        pre_cnt = Counter(str(r.get("ag_precheck_status") or "(无)") for r in intake_rows)
        inter_cnt: Counter[str] = Counter()
        logged_in_n = 0
        rt_saved_n = 0
        sms_try_n = 0
        sms_ok_n = 0
        totp_live_n = 0
        durations: List[float] = []
        for r in intake_rows:
            if r.get("entry_mode") == "logged_in":
                logged_in_n += 1
            if r.get("rt_saved"):
                rt_saved_n += 1
            if r.get("totp_captured_live"):
                totp_live_n += 1
            lsms = r.get("login_sms") or {}
            if lsms.get("attempted"):
                sms_try_n += 1
                if lsms.get("ok"):
                    sms_ok_n += 1
            for k, v in (r.get("interactions") or {}).items():
                if int(v or 0) > 0:
                    inter_cnt[k] += 1
            try:
                durations.append(float(r.get("duration_sec") or 0.0))
            except (TypeError, ValueError):
                pass

        res_labels = {
            "queued_logged_in": "已登录入队",
            "queued_handoff": "未登录转后台入队",
            "queued_verified_disabled": "接码过但账号封禁",
            "detached_bg": "接码中途离场转后台",
            "failed": "未通过退回重提",
            "timeout": "会话超时",
            "cancelled": "客户中途关页取消",
            "exception": "运行异常",
        }
        lines.append("  结果分布：" + " | ".join(f"{res_labels.get(k, k)} {v}" for k, v in res_cnt.most_common()))
        avg_sec = (sum(durations) / len(durations)) if durations else 0.0
        lines.append(
            f"  已登录并拿到长期凭证：{rt_saved_n}/{logged_in_n}（{_pct(rt_saved_n, logged_in_n)}）"
            f" | 现场补录完整 2FA：{totp_live_n} 人次 | 平均耗时：{avg_sec:.1f} 秒"
        )
        lines.append(
            f"  登录阶段自动接码：触发 {sms_try_n} 次，成功 {sms_ok_n} 次（{_pct(sms_ok_n, sms_try_n)}）"
        )
        if inter_cnt:
            inter_labels = {
                "need_totp": "弹2FA输入",
                "need_captcha": "弹人机验证",
                "need_device_prompt": "弹手机点是",
                "need_sms_code": "弹验证码输入",
                "need_phone": "弹手机号输入",
                "need_live_challenge": "弹实时点画面",
                "need_recovery_email": "弹辅助邮箱",
            }
            lines.append(
                "  客户弹窗触达人次："
                + " | ".join(f"{inter_labels.get(k, k)} {v}" for k, v in inter_cnt.most_common())
            )
        pre_labels = {
            "qr_ready": "纯扫码页",
            "face_ready": "扫脸双选项页",
            "no_verification_needed": "无需验证",
            "already_verified": "直接通过",
            "forbidden": "账号受限",
            "disabled": "账号停用",
            "probe_blocked": "预检页受阻",
            "precheck_error": "预检接口波动",
            "oauth_blocked": "授权页受阻",
            "oauth_no_rt": "未下发长期凭证",
            "(无)": "未进预检",
        }
        lines.append("  反重力预检分布：" + " | ".join(f"{pre_labels.get(k, k)} {v}" for k, v in pre_cnt.most_common()))

    # 二、后台自动过验双通道效果（香港优先 -> 美区兜底）
    lines.append(f"\n【二、后台自动过验执行明细】（共执行 {len(auto_rows)} 轮次）")
    if not auto_rows:
        lines.append("  （该时间段内暂无后台自动过验记录）")
    else:
        hk_rows = [r for r in auto_rows if str(r.get("stage") or "").startswith("hk_") or r.get("executor") == "aipax"]
        us_rows = [r for r in auto_rows if str(r.get("stage") or "").startswith("us_") or r.get("executor") == "textverified"]

        hk_ok = [r for r in hk_rows if r.get("mark_approved")]
        hk_by_attempt = Counter(int(r.get("stage_attempt") or 0) for r in hk_ok)
        hk_billed = sum(int(r.get("aipax_billed_count") or (1 if r.get("aipax_billed") else 0)) for r in hk_rows)
        hk_fallback = [r for r in hk_rows if r.get("fallback_triggered")]
        hk_face = sum(1 for r in hk_rows if r.get("auto_status_after") == "skipped_face")
        hk_latest_quota = next((r.get("aipax_remaining_quota") for r in reversed(hk_rows) if r.get("aipax_remaining_quota") is not None), None)

        us_ok = [r for r in us_rows if r.get("mark_approved")]
        us_by_attempt = Counter(int(r.get("stage_attempt") or 0) for r in us_ok)
        us_rented = sum(int(r.get("us_new_cards_rented") or 0) for r in us_rows)
        us_paused = sum(1 for r in us_rows if r.get("auto_status_after") == "paused")

        hk_att_desc = " / ".join(f"第{i}次:{hk_by_attempt[i]}" for i in (1, 2, 3) if hk_by_attempt[i]) or "无"
        us_att_desc = " / ".join(f"第{i}次:{us_by_attempt[i]}" for i in (1, 2) if us_by_attempt[i]) or "无"
        quota_part = f"，最新卡余 {hk_latest_quota}" if hk_latest_quota is not None else ""

        lines.append(
            f"  香港低成本通道（7892）：共跑 {len(hk_rows)} 次 | 自动通过 {len(hk_ok)} 单（{hk_att_desc}）"
            f" | 扣次 {hk_billed}{quota_part} | 扫脸跳过 {hk_face} 单 | 触发转美区兜底 {len(hk_fallback)} 单"
        )
        lines.append(
            f"  美区发信兜底（7891）：共跑 {len(us_rows)} 次 | 自动通过 {len(us_ok)} 单（{us_att_desc}）"
            f" | 新租美卡 {us_rented} 张 | 兜底后仍需人工 {us_paused} 单"
        )

    # 三、线上接码消耗与库内订单总盘
    sms_acquired = sum(1 for r in sms_rows if r.get("action") == "acquired")
    sms_received = sum(1 for r in sms_rows if r.get("action") == "sms_received")
    lines.append(f"\n【三、数据库订单总盘与接码消耗】（统计期内更新 {len(db_orders)} 笔订单）")
    if db_orders:
        st_cnt = Counter(f"{r['status']}/{r['review_status'] or '-'}" for r in db_orders)
        lines.append("  订单终态：" + " | ".join(f"{k}: {v}" for k, v in st_cnt.most_common()))
    lines.append(f"  登录线上接码：领号 {sms_acquired} 次，实际收到短信 {sms_received} 次（未收码不计费）")

    # 四、不符合期望的异常清单
    lines.append("\n【四、不符合期望 / 需关注异常清单】")
    issues: List[str] = []
    for r in intake_rows:
        anoms = r.get("anomalies") or []
        if anoms or r.get("final_result") in ("failed", "timeout", "exception"):
            shot_part = f" | 图:{r['screenshot']}" if r.get("screenshot") else ""
            issues.append(
                f"  [前台 {r.get('ts','')}] {r.get('email','-')} | 结果={r.get('final_result')} "
                f"| 标记={','.join(anoms) or r.get('error_tag','-')} | {str(r.get('message') or '')[:60]}{shot_part}"
            )
    for r in auto_rows:
        if r.get("fallback_triggered") or r.get("auto_status_after") == "paused" or r.get("final_status") == "exception":
            shot_part = f" | 图:{r['screenshot']}" if r.get("screenshot") else ""
            tag = "转美区兜底" if r.get("fallback_triggered") else str(r.get("auto_status_after") or "异常")
            issues.append(
                f"  [后台 {r.get('ts','')}] {r.get('email','-')} | 阶段={r.get('stage')}({r.get('stage_attempt')}/{r.get('stage_max')}) "
                f"| 状态={tag} | {r.get('final_status')}/{r.get('error_code') or '-'} "
                f"| {str(r.get('error_message') or '')[:60]}{shot_part}"
            )
    if not issues:
        lines.append("  ✅ 暂无异常或不符合期望的记录！")
    else:
        lines.extend(issues[:40])
        if len(issues) > 40:
            lines.append(f"  ... 共 {len(issues)} 条，仅展示前 40 条")

    lines.append("=" * 68)
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="过验证系统上线效果与交互留痕复盘统计")
    parser.add_argument("--hours", type=float, default=24.0, help="统计最近多少小时（默认 24）")
    parser.add_argument("--since", type=str, default="", help="显式指定统计起始时间（如 2026-12-30 00:00）")
    args = parser.parse_args()

    if str(args.since or "").strip():
        since_dt = _parse_ts(args.since)
        if since_dt is None:
            print(f"无法解析起始时间：{args.since}", file=sys.stderr)
            return 2
    else:
        since_dt = datetime.now(tz=TZ_CN) - timedelta(hours=max(0.1, float(args.hours)))

    print(build_daily_audit_report(since_dt=since_dt))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
