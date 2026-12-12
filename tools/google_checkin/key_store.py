# -*- coding: utf-8 -*-
"""
Google 账号登记与人工审核进度台账 (`google_checkin/key_store.py`)。

设计：
- 物理隔离的单文件 SQLite (`logs/google_checkin_audit.db`) + 独立审计日志 (`logs/google_checkin_audit.log`)
- 完整沿用 KeyStore 的一码一账号、限次、自愈与留痕机制
- 仅在 access_keys 表追加 4 个轻量人工处理字段（review_status / review_message / registered_at / reviewed_at），
  既可直接在数据库工具手工修改状态，也可通过本文件 CLI 一行更新
"""
import argparse
from datetime import datetime
import json
import logging
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Sequence, Union

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core.logging_utils import setup_logger
from core.paths import DEFAULT_LOG_DIR
from tools.google_login.key_store import (
    DEFAULT_MAX_ATTEMPTS,
    TZ_CN,
    KeyRejectedError,
    KeyStore,
    _format_log_detail,
    _now_iso,
)
from tools.google_login.login import open_saved_profile_browser

checkin_audit_logger = setup_logger(app_name="google_checkin_audit")

DEFAULT_CHECKIN_DB_PATH = DEFAULT_LOG_DIR / "google_checkin_audit.db"
DEFAULT_CHECKIN_KEY_PREFIX = "GM"
DEFAULT_CHECKIN_PROFILE_BASE_DIR = r"W:\temp\google_checkin_accounts"
DEFAULT_PROXY_URL = "http://127.0.0.1:7891"
SUPPORT_QQ = "2434954452"
# 排队展示基数：真实未处理排单数叠加基数，稳定用户等待预期并为人工处理留出缓冲时间
QUEUE_DISPLAY_BASE = 23


def format_queue_message(display_count: int) -> str:
    """统一的排队提示话术（登录成功页与查询进度页共用同一模板）。"""
    cnt = max(QUEUE_DISPLAY_BASE, int(display_count))
    return (
        f"您的账号已登记成功，目前排队中（当前共 {cnt} 人排队）。"
        "用户较多，正在按顺序一个一个处理通过，12 小时内一定会有结果，请耐心等待。"
        "请妥善保存好您的密钥，随时凭密钥和账号回到本页查询结果。"
    )

_PENDING_ALIASES = frozenset(
    {"", "pending", "queued", "waiting", "等待排队", "排队中", "等待人工", "待处理", "待审核"}
)
_PROCESSING_ALIASES = frozenset(
    {"processing", "working", "in_review", "处理中", "人工处理中", "审核中", "办理中"}
)
_APPROVED_ALIASES = frozenset(
    {"approved", "passed", "pass", "done", "completed", "success", "ok", "通过", "已通过", "已完成", "成功"}
)
_REJECTED_ALIASES = frozenset(
    {"rejected", "failed", "fail", "denied", "refused", "不通过", "未通过", "失败", "已驳回", "驳回"}
)


def normalize_review_status(raw: str) -> str:
    """将数据库或手工输入的人工进度状态归一为标准枚举；未知文本走保守处理（永不误判为通过）。"""
    clean = str(raw or "").strip().lower()
    if clean in _PENDING_ALIASES:
        return "pending"
    if clean in _PROCESSING_ALIASES:
        return "processing"
    if clean in _APPROVED_ALIASES:
        return "approved"
    if clean in _REJECTED_ALIASES:
        return "rejected"
    return "custom"


class CheckinKeyStore(KeyStore):
    """继承并隔离的登记密钥台账：登录成功后自动进入人工待办队列，支持按键+账号查进度。"""

    def __init__(
        self,
        db_path: Union[str, Path] = DEFAULT_CHECKIN_DB_PATH,
        *,
        audit_log: Optional[logging.Logger] = None,
    ) -> None:
        super().__init__(db_path=db_path, audit_log=audit_log or checkin_audit_logger)

    def _init_schema(self) -> None:
        super()._init_schema()
        with self._lock:
            with self._connect() as conn:
                existing_cols = {
                    str(r["name"])
                    for r in conn.execute("PRAGMA table_info(access_keys)").fetchall()
                }
                for col_name, col_def in (
                    ("review_status", "TEXT NOT NULL DEFAULT ''"),
                    ("review_message", "TEXT NOT NULL DEFAULT ''"),
                    ("registered_at", "TEXT NOT NULL DEFAULT ''"),
                    ("reviewed_at", "TEXT NOT NULL DEFAULT ''"),
                ):
                    if col_name not in existing_cols:
                        conn.execute(
                            f"ALTER TABLE access_keys ADD COLUMN {col_name} {col_def}"
                        )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_access_keys_review ON access_keys(review_status, registered_at)"
                )

    def create_keys(
        self,
        count: int = 10,
        *,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        note: str = "",
        prefix: str = DEFAULT_CHECKIN_KEY_PREFIX,
        custom_keys: Optional[Sequence[str]] = None,
    ) -> List[str]:
        return super().create_keys(
            count=count,
            max_attempts=max_attempts,
            note=note,
            prefix=prefix,
            custom_keys=custom_keys,
        )

    def acquire_for_task(
        self,
        access_key: str,
        email: str,
        task_id: str,
        client_ip: str = "",
        *,
        password: str = "",
        totp_secret: str = "",
    ) -> int:
        try:
            return super().acquire_for_task(
                access_key,
                email,
                task_id,
                client_ip=client_ip,
                password=password,
                totp_secret=totp_secret,
            )
        except KeyRejectedError as exc:
            if exc.status_code == 403 and "已完成核验" in exc.detail:
                clean_key = str(access_key or "").strip()
                clean_email = str(email or "").strip().lower()
                bound = ""
                with self._lock:
                    with self._connect() as conn:
                        row = conn.execute(
                            "SELECT bound_email FROM access_keys WHERE access_key = ?",
                            (clean_key,),
                        ).fetchone()
                        if row is not None:
                            bound = str(row["bound_email"] or "").strip().lower()
                if bound and bound == clean_email:
                    raise KeyRejectedError(
                        403,
                        "该账号已完成登录登记，无需重复提交，请切换到上方「查询进度」查看当前办理状态",
                    ) from exc
                raise KeyRejectedError(
                    403,
                    "该密钥已绑定其他账号并完成登记，不支持更换账号使用",
                ) from exc
            raise

    def finish_task(
        self,
        access_key: str,
        task_id: str,
        *,
        success: bool,
        message: str,
        screenshot_path: str = "",
        profile_dir: str = "",
        error_tag: str = "",
        refund_attempt: bool = False,
    ) -> str:
        new_key_status = super().finish_task(
            access_key,
            task_id,
            success=success,
            message=message,
            screenshot_path=screenshot_path,
            profile_dir=profile_dir,
            error_tag=error_tag,
            refund_attempt=refund_attempt,
        )
        if success and new_key_status == "succeeded":
            clean_key = str(access_key or "").strip()
            now = _now_iso()
            with self._lock:
                with self._connect() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        conn.execute(
                            """
                            UPDATE access_keys
                            SET review_status = CASE WHEN review_status = '' THEN 'pending' ELSE review_status END,
                                registered_at = CASE WHEN registered_at = '' THEN ? ELSE registered_at END,
                                updated_at = ?
                            WHERE access_key = ?
                            """,
                            (now, now, clean_key),
                        )
                        conn.execute("COMMIT")
                    except Exception:
                        conn.execute("ROLLBACK")
                        raise
            self._audit_logger.info(
                f"[Audit/登记入队] key={clean_key} | task={task_id} | review_status=pending"
            )
        return new_key_status

    def reset_key(self, access_key: str, *, reason: str = "manual_reset") -> Optional[Dict[str, Any]]:
        res = super().reset_key(access_key, reason=reason)
        if res is None:
            return None
        if str(res.get("status") or "") == "unused":
            clean_key = str(access_key or "").strip()
            now = _now_iso()
            with self._lock:
                with self._connect() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        conn.execute(
                            """
                            UPDATE access_keys
                            SET review_status = '', review_message = '', registered_at = '', reviewed_at = '', updated_at = ?
                            WHERE access_key = ?
                            """,
                            (now, clean_key),
                        )
                        conn.execute("COMMIT")
                    except Exception:
                        conn.execute("ROLLBACK")
                        raise
            return self.inspect_key(clean_key)
        return res

    def query_progress(
        self,
        access_key: str,
        email: str,
        client_ip: str = "",
    ) -> Dict[str, Any]:
        """凭密钥 + 账号邮箱查询当前登记与人工处理进度（绝不泄露密码/2FA/内部备注等敏感字段）。"""
        clean_key = str(access_key or "").strip()
        clean_email = str(email or "").strip().lower()
        if not clean_key:
            raise KeyRejectedError(400, "请输入访问密钥")
        if not clean_email or "@" not in clean_email:
            raise KeyRejectedError(400, "请输入有效的 Google 账号邮箱")

        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM access_keys WHERE access_key = ?",
                    (clean_key,),
                ).fetchone()

        if row is None:
            self._audit_logger.warning(
                f"[Audit/查进度拒绝] 无效密钥尝试 | ip={client_ip or '-'} | email={clean_email}"
            )
            raise KeyRejectedError(403, "访问密钥不存在或输入错误")

        status = str(row["status"] or "")
        bound = str(row["bound_email"] or "").strip().lower()
        used = int(row["used_attempts"] or 0)
        max_att = int(row["max_attempts"] or 0)
        remaining_attempts = max(0, max_att - used)
        registered_at = str(row["registered_at"] or "")
        updated_at = str(row["updated_at"] or "")
        raw_review = str(row["review_status"] or "").strip()
        custom_msg = str(row["review_message"] or "").strip()

        if status == "revoked":
            raise KeyRejectedError(403, "该授权密钥已失效或停用")
        if bound and bound != clean_email:
            self._audit_logger.warning(
                f"[Audit/查进度拒绝] 密钥与账号不匹配 | key={clean_key} | email={clean_email} | ip={client_ip or '-'}"
            )
            raise KeyRejectedError(403, "该密钥与所填账号不匹配，请核对后重试")

        base_resp: Dict[str, Any] = {
            "email": bound or clean_email,
            "registered_at": registered_at,
            "updated_at": updated_at,
            "remaining_attempts": remaining_attempts,
        }

        if status == "unused":
            return {
                **base_resp,
                "stage": "not_registered",
                "badge": "尚未登记",
                "title": "尚未登记",
                "message": "该密钥尚未使用，请先切换到「账号登记」完成登录后再查进度。",
            }
        if status == "in_progress":
            return {
                **base_resp,
                "stage": "logging_in",
                "badge": "登录登记中",
                "title": "登录登记中",
                "message": "当前账号正在登录验证中，请回到「账号登记」完成后续操作。",
            }
        if status == "retryable":
            return {
                **base_resp,
                "stage": "not_registered",
                "badge": "尚未登记成功",
                "title": "尚未登记成功",
                "message": f"上次登录未成功（还剩 {remaining_attempts} 次机会），请切换到「账号登记」重新提交。",
            }
        if status == "exhausted":
            return {
                **base_resp,
                "stage": "login_exhausted",
                "badge": "登记未完成",
                "title": "登记未完成",
                "message": f"该密钥登录次数已用尽，请联系下方售后 QQ（{SUPPORT_QQ}）处理。",
            }

        # status == "succeeded" -> 已完成登录登记，按人工 review_status 展示
        canon_review = normalize_review_status(raw_review)
        if canon_review in ("pending", "processing"):
            return {
                **base_resp,
                "stage": canon_review,
                "badge": "排队中",
                "title": "排队中",
                "message": custom_msg or self.build_queue_message(),
            }
        if canon_review == "approved":
            return {
                **base_resp,
                "stage": "approved",
                "badge": "已通过",
                "title": "已通过",
                "message": custom_msg
                or "恭喜！您的账号已处理通过，如有疑问请联系下方售后人员。",
            }
        if canon_review == "rejected":
            return {
                **base_resp,
                "stage": "rejected",
                "badge": "未通过",
                "title": "未通过",
                "message": custom_msg
                or f"本次处理未通过，请联系下方售后 QQ（{SUPPORT_QQ}）核实处理。",
            }
        return {
            **base_resp,
            "stage": "processing",
            "badge": raw_review[:24] or "处理中",
            "title": "处理中",
            "message": custom_msg or f"当前状态：{raw_review}。如有疑问请联系下方售后人员。",
        }

    def set_review_status(
        self,
        access_key: str,
        review_status: str,
        review_message: str = "",
    ) -> Optional[Dict[str, Any]]:
        """人工更新审核进度（pending / processing / approved / rejected 及其中文别名）。"""
        clean_key = str(access_key or "").strip()
        canon = normalize_review_status(review_status)
        if canon == "custom":
            raise ValueError(
                f"不支持的审核状态: {review_status!r}（可选: pending/processing/approved/rejected 或对应中文）"
            )
        clean_msg = str(review_message or "").strip()
        now = _now_iso()
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    row = conn.execute(
                        "SELECT * FROM access_keys WHERE access_key = ?",
                        (clean_key,),
                    ).fetchone()
                    if row is None:
                        conn.execute("ROLLBACK")
                        return None
                    conn.execute(
                        """
                        UPDATE access_keys
                        SET review_status = ?, review_message = ?, reviewed_at = ?, updated_at = ?
                        WHERE access_key = ?
                        """,
                        (canon, clean_msg, now, now, clean_key),
                    )
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
        self._audit_logger.info(
            f"[Audit/人工更新] key={clean_key} | review_status={canon} | msg={clean_msg or '-'}"
        )
        return self.inspect_key(clean_key)

    def count_pending_queue(self, *, ensure_email_included: str = "") -> int:
        """统计当前已登记成功但尚未出结果的真实排单数；可选把当前刚成功的账号计入（防成功推送早于入库结算）。"""
        target_email = str(ensure_email_included or "").strip().lower()
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT bound_email, review_status FROM access_keys WHERE status = 'succeeded'"
                ).fetchall()
        pending_emails = set()
        count = 0
        for row in rows:
            canon = normalize_review_status(str(row["review_status"] or ""))
            if canon in ("pending", "processing"):
                count += 1
                em = str(row["bound_email"] or "").strip().lower()
                if em:
                    pending_emails.add(em)
        if target_email and target_email not in pending_emails:
            count += 1
        return count

    def build_queue_message(self, *, ensure_email_included: str = "") -> str:
        """生成带实时排队人数（真实未处理数 + 基数 23）的统一话术。"""
        real_pending = self.count_pending_queue(ensure_email_included=ensure_email_included)
        return format_queue_message(QUEUE_DISPLAY_BASE + real_pending)

    def list_pending(self, limit: int = 100) -> List[Dict[str, Any]]:
        """列出已登录登记成功、等待或正在人工处理的队列（按登记先后排序）。"""
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT * FROM access_keys
                    WHERE status = 'succeeded' AND review_status IN ('', 'pending', 'processing')
                    ORDER BY CASE WHEN registered_at = '' THEN updated_at ELSE registered_at END ASC
                    LIMIT ?
                    """,
                    (max(1, int(limit)),),
                ).fetchall()
                return [dict(r) for r in rows]


if __name__ == "__main__":
    # ==========================================================================
    # 登记密钥与人工审核队列管理工具
    # 常用快捷命令：
    #   python tools/google_checkin/key_store.py --generate 20
    #   python tools/google_checkin/key_store.py --pending
    #   python tools/google_checkin/key_store.py --approve GM-XXXX --msg "已处理完成"
    #   python tools/google_checkin/key_store.py --reject GM-XXXX --msg "账号地区不符合要求"
    #   python tools/google_checkin/key_store.py --open user@gmail.com
    #   python tools/google_checkin/key_store.py --key GM-XXXX
    #   python tools/google_checkin/key_store.py --recent 20
    # ==========================================================================
    ACTION = "status"
    GENERATE_COUNT = 10
    KEY_NOTE = "登记卡密"
    TARGET_KEY = ""
    TARGET_EMAIL = ""
    GRANT_ATTEMPTS = 1

    parser = argparse.ArgumentParser(description="Google 账号登记台账与人工队列管理工具")
    parser.add_argument("--generate", type=int, default=0, help="批量生成 N 个新登记密钥并导出到 logs/")
    parser.add_argument("--note", type=str, default=KEY_NOTE, help="生码备注（配合 --generate 使用）")
    parser.add_argument("--pending", action="store_true", help="查看当前等待/处理中的人工排队队列")
    parser.add_argument("--approve", type=str, default="", help="将指定密钥标记为人工处理通过")
    parser.add_argument("--reject", type=str, default="", help="将指定密钥标记为人工处理未通过")
    parser.add_argument("--set-progress", nargs=2, metavar=("KEY", "STATUS"), help="自定义更新密钥审核状态")
    parser.add_argument("--msg", type=str, default="", help="附加给客户展示的进度说明/原因")
    parser.add_argument("--key", type=str, default="", help="按访问密钥查询详细留痕")
    parser.add_argument("--email", type=str, default="", help="按 Google 账号邮箱反查提交凭据与历史记录")
    parser.add_argument("--open", type=str, default="", help="以可见浏览器打开已登记账号的持久化目录")
    parser.add_argument("--recent", type=int, default=0, help="查看最近 N 条登记明细")
    parser.add_argument("--db", type=Path, default=DEFAULT_CHECKIN_DB_PATH, help="指定台账 SQLite 数据库路径")
    cli_args = parser.parse_args()

    store = CheckinKeyStore(db_path=cli_args.db)
    if cli_args.generate > 0:
        keys = store.create_keys(
            count=cli_args.generate,
            max_attempts=DEFAULT_MAX_ATTEMPTS,
            note=cli_args.note,
        )
        out_txt = DEFAULT_LOG_DIR / f"generated_checkin_keys_{datetime.now(tz=TZ_CN).strftime('%Y%m%d_%H%M%S')}.txt"
        out_txt.write_text("\n".join(keys) + "\n", encoding="utf-8")
        print(f"已生成 {len(keys)} 个登记密钥（每码最多 {DEFAULT_MAX_ATTEMPTS} 次、仅限绑定 1 个账号）:")
        for k in keys:
            print(" ", k)
        print(f"已保存至: {out_txt}")
    elif cli_args.pending:
        rows = store.list_pending()
        print(f"=== 待人工处理队列（{len(rows)} 条） ===")
        for r in rows:
            st_label = normalize_review_status(str(r.get("review_status") or ""))
            print(
                f"  [{r.get('registered_at') or r.get('updated_at')}] key={r['access_key']} "
                f"| email={r['bound_email'] or '-'} | 审核状态={st_label} | 说明={r.get('review_message') or '-'}"
            )
    elif cli_args.approve:
        info = store.set_review_status(cli_args.approve, "approved", cli_args.msg)
        print(json.dumps(info, ensure_ascii=False, indent=2) if info else f"未找到密钥: {cli_args.approve}")
    elif cli_args.reject:
        info = store.set_review_status(cli_args.reject, "rejected", cli_args.msg)
        print(json.dumps(info, ensure_ascii=False, indent=2) if info else f"未找到密钥: {cli_args.reject}")
    elif cli_args.set_progress:
        k_arg, s_arg = cli_args.set_progress
        info = store.set_review_status(k_arg, s_arg, cli_args.msg)
        print(json.dumps(info, ensure_ascii=False, indent=2) if info else f"未找到密钥: {k_arg}")
    elif cli_args.open:
        open_saved_profile_browser(
            cli_args.open,
            profile_base_dir=DEFAULT_CHECKIN_PROFILE_BASE_DIR,
            proxy=DEFAULT_PROXY_URL,
        )
    elif cli_args.key:
        info = store.inspect_key(cli_args.key)
        print(json.dumps(info, ensure_ascii=False, indent=2) if info else f"未找到密钥: {cli_args.key}")
    elif cli_args.email:
        rows = store.inspect_email(cli_args.email)
        print(json.dumps(rows, ensure_ascii=False, indent=2) if rows else f"未找到账号记录: {cli_args.email}")
    elif cli_args.recent > 0:
        logs = store.list_recent_logs(limit=cli_args.recent)
        print(f"=== 最近登记明细（{len(logs)} 条） ===")
        for lg in logs:
            print(_format_log_detail(lg))
    elif ACTION == "generate":
        keys = store.create_keys(count=GENERATE_COUNT, max_attempts=DEFAULT_MAX_ATTEMPTS, note=KEY_NOTE)
        out_txt = DEFAULT_LOG_DIR / f"generated_checkin_keys_{datetime.now(tz=TZ_CN).strftime('%Y%m%d_%H%M%S')}.txt"
        out_txt.write_text("\n".join(keys) + "\n", encoding="utf-8")
        print(f"已生成 {len(keys)} 个登记密钥:")
        for k in keys:
            print(" ", k)
        print(f"已保存至: {out_txt}")
    elif ACTION == "pending":
        rows = store.list_pending()
        print(f"=== 待人工处理队列（{len(rows)} 条） ===")
        for r in rows:
            print(f"  [{r.get('registered_at') or '-'}] {r['access_key']} | {r['bound_email'] or '-'} | {r.get('review_status') or 'pending'}")
    elif ACTION == "inspect":
        info = store.inspect_key(TARGET_KEY)
        print(json.dumps(info, ensure_ascii=False, indent=2) if info else f"未找到密钥: {TARGET_KEY}")
    elif ACTION == "inspect_email":
        rows = store.inspect_email(TARGET_EMAIL)
        print(json.dumps(rows, ensure_ascii=False, indent=2) if rows else f"未找到账号记录: {TARGET_EMAIL}")
    elif ACTION == "grant":
        info = store.grant_attempts(TARGET_KEY, add_attempts=GRANT_ATTEMPTS, note="售后补次")
        print(json.dumps(info, ensure_ascii=False, indent=2) if info else f"未找到密钥: {TARGET_KEY}")
    elif ACTION == "reset":
        info = store.reset_key(TARGET_KEY)
        print(json.dumps(info, ensure_ascii=False, indent=2) if info else f"未找到密钥: {TARGET_KEY}")
    elif ACTION == "revoke":
        print("已作废" if store.revoke_key(TARGET_KEY) else f"未找到密钥: {TARGET_KEY}")
    else:
        keys = store.list_keys(limit=30)
        print(f"=== 登记密钥台账（最近 {len(keys)} 条，可用数 {store.count_usable_keys()}） ===")
        for k in keys:
            print(
                f"  {k['access_key']} | 密钥态={k['status']} | 人工态={k.get('review_status') or '-'} "
                f"| 次数={k['used_attempts']}/{k['max_attempts']} | 账号={k['bound_email'] or '-'}"
            )
