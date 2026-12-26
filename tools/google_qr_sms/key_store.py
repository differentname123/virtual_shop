# -*- coding: utf-8 -*-
"""
Google 账号验证与处理进度台账 (`tools/google_qr_sms/key_store.py`)。

单一职责：
- 管理 `GM-` 验证密钥、客户联系 QQ（`contact_qq`）、入队方式（`entry_mode`）与后台处理队列状态（`review_status`）
- 沿用 `logs/google_checkin_audit.db` 与 `W:\\temp\\google_checkin_accounts` 运行期路径，无缝承接全部存量密钥与历史订单
- 复用 `tools.google_login.key_store.KeyStore` 的原子扣次、单码单账号绑定与留痕底座
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import logging
from pathlib import Path
import re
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
SUPPORT_QQ = "2290583208"
# 排队展示基数：真实未处理排单数叠加基数，稳定用户等待预期并为后台处理留出缓冲时间
QUEUE_DISPLAY_BASE = 23

# 第一性原理：客户已通过账密/2FA/人机校验、真正抵达 Google 强制扫码或网页不可继续的验证拦截页时，
# 业务实质是“已交齐信息进入后台代过验证队列”，而非“验证失败”。
HANDOFF_ERROR_TAGS = frozenset({"qr_verify", "unsupported_challenge", "phone_input_missing"})
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def sanitize_contact_qq(raw: str) -> str:
    """清洗客户填写的联系 QQ（去首尾空白与控制字符，限长 32）。"""
    cleaned = _CTRL_CHARS_RE.sub("", str(raw or "")).strip()
    return cleaned[:32]


def sanitize_issue_desc(raw: str) -> str:
    """清洗客户选择或手填的当前验证问题描述（去控制字符、合并空白、限长 120）。"""
    cleaned = _CTRL_CHARS_RE.sub(" ", str(raw or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:120]


def format_queue_message(display_count: int) -> str:
    """统一的排队提示话术（提交成功页与查询进度页共用同一模板）。"""
    cnt = max(QUEUE_DISPLAY_BASE, int(display_count))
    return (
        f"您的验证请求已受理，目前排队处理中（当前共 {cnt} 人排队）。"
        "当前单量较多，正在按顺序逐个处理通过，12 小时内一定会有结果，请耐心等待。"
        "请妥善保存好您的密钥，随时凭密钥和账号回到本页查询进度。"
    )


def format_entry_mode_label(entry_mode: str) -> str:
    """面向后台运维的客观入队方式标签，清晰区分「已登录存目录」与「登录即触发验证页」。"""
    mode = str(entry_mode or "").strip().lower()
    if mode in ("", "logged_in"):
        return "已登录(有目录)"
    if mode == "qr_verify":
        return "登录即扫码(需账密)"
    return f"卡验证页({mode})"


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
    """将数据库或手工输入的处理进度状态归一为标准枚举；未知文本走保守处理（永不误判为通过）。"""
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
    """验证密钥台账：核验凭据通过后自动入队，支持绑定/更新客户联系 QQ、按 QQ 反查及按键+账号查进度。"""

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
                    ("contact_qq", "TEXT NOT NULL DEFAULT ''"),
                    ("entry_mode", "TEXT NOT NULL DEFAULT ''"),
                    ("issue_desc", "TEXT NOT NULL DEFAULT ''"),
                ):
                    if col_name not in existing_cols:
                        conn.execute(
                            f"ALTER TABLE access_keys ADD COLUMN {col_name} {col_def}"
                        )
                for table_name in ("verify_logs", "verify_submissions"):
                    tcols = {
                        str(r["name"])
                        for r in conn.execute(f"PRAGMA table_info({table_name})").fetchall()
                    }
                    for extra_col in ("contact_qq", "issue_desc"):
                        if extra_col not in tcols:
                            conn.execute(
                                f"ALTER TABLE {table_name} ADD COLUMN {extra_col} TEXT NOT NULL DEFAULT ''"
                            )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_access_keys_review ON access_keys(review_status, registered_at)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_access_keys_qq ON access_keys(contact_qq)"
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
        contact_qq: str = "",
        issue_desc: str = "",
    ) -> int:
        clean_qq = sanitize_contact_qq(contact_qq)
        clean_issue = sanitize_issue_desc(issue_desc)
        try:
            attempt_no = super().acquire_for_task(
                access_key,
                email,
                task_id,
                client_ip=client_ip,
                password=password,
                totp_secret=totp_secret,
                contact_qq=clean_qq,
                issue_desc=clean_issue,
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
                        "该账号已提交验证并在排队处理中，无需重复提交，请切换到上方「查询进度」查看当前状态",
                    ) from exc
                raise KeyRejectedError(
                    403,
                    "该密钥已绑定其他账号，不支持更换账号使用",
                ) from exc
            raise

        if clean_qq or clean_issue:
            clean_key = str(access_key or "").strip()
            with self._lock:
                with self._connect() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        if clean_qq:
                            conn.execute(
                                "UPDATE access_keys SET contact_qq = ? WHERE access_key = ?",
                                (clean_qq, clean_key),
                            )
                            conn.execute(
                                "UPDATE verify_logs SET contact_qq = ? WHERE task_id = ?",
                                (clean_qq, task_id),
                            )
                        if clean_issue:
                            conn.execute(
                                "UPDATE access_keys SET issue_desc = ? WHERE access_key = ?",
                                (clean_issue, clean_key),
                            )
                            conn.execute(
                                "UPDATE verify_logs SET issue_desc = ? WHERE task_id = ?",
                                (clean_issue, task_id),
                            )
                        conn.execute("COMMIT")
                    except Exception:
                        conn.execute("ROLLBACK")
                        raise
        return attempt_no

    def record_submission(
        self,
        *,
        access_key: str = "",
        email: str = "",
        password: str = "",
        totp_secret: str = "",
        contact_qq: str = "",
        issue_desc: str = "",
        client_ip: str = "",
        user_agent: str = "",
        accepted: bool = False,
        status_code: int = 0,
        result: str = "",
        task_id: str = "",
    ) -> None:
        """记录首次提交流水（含客户选填联系 QQ 与当前问题描述，供本机售后复盘）。"""
        clean_key = str(access_key or "").strip()
        clean_email = str(email or "").strip()
        clean_password = str(password or "").strip()
        clean_totp = str(totp_secret or "").strip()
        clean_qq = sanitize_contact_qq(contact_qq)
        clean_issue = sanitize_issue_desc(issue_desc)
        try:
            with self._lock:
                with self._connect() as conn:
                    conn.execute(
                        """
                        INSERT INTO verify_submissions (
                            created_at, client_ip, user_agent, access_key, email, password,
                            totp_secret, contact_qq, issue_desc, accepted, status_code, result, task_id
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            _now_iso(),
                            str(client_ip or "")[:64],
                            str(user_agent or "")[:300],
                            clean_key[:128],
                            clean_email[:254],
                            clean_password[:256],
                            clean_totp[:256],
                            clean_qq,
                            clean_issue,
                            1 if accepted else 0,
                            int(status_code or 0),
                            str(result or "")[:1000],
                            str(task_id or "")[:64],
                        ),
                    )
        except Exception as exc:
            self._audit_logger.warning(
                f"[Audit/首次提交留痕异常] ip={client_ip} | key={clean_key} | err={type(exc).__name__}: {exc}"
            )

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
            clean_tag = str(error_tag or "").strip()
            entry_mode = clean_tag if clean_tag in HANDOFF_ERROR_TAGS else "logged_in"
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
                                entry_mode = ?,
                                updated_at = ?
                            WHERE access_key = ?
                            """,
                            (now, entry_mode, now, clean_key),
                        )
                        conn.execute("COMMIT")
                    except Exception:
                        conn.execute("ROLLBACK")
                        raise
            self._audit_logger.info(
                f"[Audit/验证入队] key={clean_key} | task={task_id} | entry_mode={entry_mode} | review_status=pending"
            )
        return new_key_status

    def update_contact_qq(
        self,
        access_key: str,
        email: str,
        contact_qq: str,
        *,
        client_ip: str = "",
    ) -> Dict[str, Any]:
        """绑定或更新该密钥对应的客户联系 QQ（严格校验 key + 绑定邮箱一致，绝不越权改他人记录）。"""
        clean_key = str(access_key or "").strip()
        clean_email = str(email or "").strip().lower()
        clean_qq = sanitize_contact_qq(contact_qq)
        if not clean_key:
            raise KeyRejectedError(400, "请输入访问密钥")
        if not clean_email or "@" not in clean_email:
            raise KeyRejectedError(400, "请输入有效的 Google 账号邮箱")
        if len(clean_qq) < 5:
            raise KeyRejectedError(400, "请输入有效的联系 QQ 号（至少 5 位）")

        now = _now_iso()
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    row = conn.execute(
                        "SELECT access_key, status, bound_email FROM access_keys WHERE access_key = ?",
                        (clean_key,),
                    ).fetchone()
                    if row is None:
                        conn.execute("ROLLBACK")
                        self._audit_logger.warning(
                            f"[Audit/更新QQ拒绝] 无效密钥 | ip={client_ip or '-'} | email={clean_email}"
                        )
                        raise KeyRejectedError(403, "访问密钥不存在或输入错误")

                    status = str(row["status"] or "")
                    bound = str(row["bound_email"] or "").strip().lower()
                    if status == "revoked":
                        conn.execute("ROLLBACK")
                        raise KeyRejectedError(403, "该授权密钥已失效或停用")
                    if not bound:
                        conn.execute("ROLLBACK")
                        raise KeyRejectedError(400, "该密钥尚未提交验证，请先在「提交验证」页提交并填写 QQ")
                    if bound != clean_email:
                        conn.execute("ROLLBACK")
                        self._audit_logger.warning(
                            f"[Audit/更新QQ拒绝] 密钥与账号不匹配 | key={clean_key} | ip={client_ip or '-'}"
                        )
                        raise KeyRejectedError(403, "该密钥与所填账号不匹配，请核对后重试")

                    conn.execute(
                        "UPDATE access_keys SET contact_qq = ?, updated_at = ? WHERE access_key = ?",
                        (clean_qq, now, clean_key),
                    )
                    conn.execute(
                        """
                        UPDATE verify_logs
                        SET contact_qq = ?
                        WHERE task_id = (
                            SELECT task_id FROM verify_logs
                            WHERE access_key = ?
                            ORDER BY created_at DESC
                            LIMIT 1
                        )
                        """,
                        (clean_qq, clean_key),
                    )
                    conn.execute("COMMIT")
                except KeyRejectedError:
                    raise
                except Exception:
                    conn.execute("ROLLBACK")
                    raise

        self._audit_logger.info(
            f"[Audit/更新QQ] key={clean_key} | email={bound or clean_email} | qq={clean_qq} | ip={client_ip or '-'}"
        )
        return {
            "ok": True,
            "has_contact_qq": True,
            "message": "联系 QQ 已保存，出结果或需要您配合时我们会第一时间联系您。",
        }

    def find_by_qq(self, contact_qq: str, limit: int = 30) -> List[Dict[str, Any]]:
        """按客户联系 QQ 反查其关联的密钥、账号与处理状态（供本机售后查询）。"""
        clean_qq = sanitize_contact_qq(contact_qq)
        if not clean_qq:
            return []
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT * FROM access_keys
                    WHERE contact_qq = ?
                    ORDER BY updated_at DESC
                    LIMIT ?
                    """,
                    (clean_qq, max(1, int(limit))),
                ).fetchall()
                return [dict(r) for r in rows]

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
                            SET review_status = '', review_message = '', registered_at = '',
                                reviewed_at = '', contact_qq = '', entry_mode = '', issue_desc = '', updated_at = ?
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
        """凭密钥 + 账号邮箱查询验证办理进度（绝不泄露密码/2FA/具体 QQ 号/内部备注等敏感字段）。"""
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
        has_contact_qq = bool(str(row["contact_qq"] or "").strip())
        issue_desc = str(row["issue_desc"] or "").strip()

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
            "has_contact_qq": has_contact_qq,
            "issue_desc": issue_desc,
        }

        if status == "unused":
            return {
                **base_resp,
                "stage": "not_registered",
                "badge": "尚未提交",
                "title": "尚未提交",
                "message": "该密钥尚未使用，请先切换到「提交验证」完成提交后再查询进度。",
            }
        if status == "in_progress":
            return {
                **base_resp,
                "stage": "logging_in",
                "badge": "验证进行中",
                "title": "验证进行中",
                "message": "当前账号正在提交验证中，请回到「提交验证」完成后续提示操作。",
            }
        if status == "retryable":
            return {
                **base_resp,
                "stage": "not_registered",
                "badge": "暂未入队",
                "title": "暂未入队",
                "message": f"上次未能完成提交（还剩 {remaining_attempts} 次机会），请切换到「提交验证」核对信息后重新提交。",
            }
        if status == "exhausted":
            return {
                **base_resp,
                "stage": "login_exhausted",
                "badge": "次数已用尽",
                "title": "次数已用尽",
                "message": f"该密钥可用次数已用尽，请联系下方售后 QQ（{SUPPORT_QQ}）处理。",
            }

        canon_review = normalize_review_status(raw_review)
        if canon_review in ("pending", "processing"):
            queue_count = QUEUE_DISPLAY_BASE + self.count_pending_queue()
            return {
                **base_resp,
                "stage": canon_review,
                "badge": "排队处理中",
                "title": "排队处理中",
                "queue_count": queue_count,
                "message": custom_msg or format_queue_message(queue_count),
            }
        if canon_review == "approved":
            return {
                **base_resp,
                "stage": "approved",
                "badge": "验证已通过",
                "title": "验证已通过",
                "message": custom_msg
                or "恭喜！您的账号验证已处理通过，可以直接使用；如有疑问请联系下方售后人员。",
            }
        if canon_review == "rejected":
            return {
                **base_resp,
                "stage": "rejected",
                "badge": "暂未通过",
                "title": "暂未通过",
                "message": custom_msg
                or f"本次验证暂未通过，请联系下方售后 QQ（{SUPPORT_QQ}）核实处理。",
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
        """更新后台验证处理进度（pending / processing / approved / rejected 及其中文别名）。"""
        clean_key = str(access_key or "").strip()
        canon = normalize_review_status(review_status)
        if canon == "custom":
            raise ValueError(
                f"不支持的处理状态: {review_status!r}（可选: pending/processing/approved/rejected 或对应中文）"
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
            f"[Audit/进度更新] key={clean_key} | review_status={canon} | msg={clean_msg or '-'}"
        )
        return self.inspect_key(clean_key)

    def count_pending_queue(self, *, ensure_email_included: str = "") -> int:
        """统计当前已入队但尚未出结果的真实排单数；可选把当前刚入队的账号计入。"""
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
        """列出已入队等待或正在处理的队列（按先后排序，含联系 QQ 与入队方式）。"""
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
    # 验证密钥与处理队列管理工具
    # 常用快捷命令：
    #   python tools/google_qr_sms/key_store.py --generate 20
    #   python tools/google_qr_sms/key_store.py --pending
    #   python tools/google_qr_sms/key_store.py --qq 123456789
    #   python tools/google_qr_sms/key_store.py --approve GM-XXXX --msg "已验证通过"
    #   python tools/google_qr_sms/key_store.py --reject GM-XXXX --msg "账号异常未通过"
    #   python tools/google_qr_sms/key_store.py --open user@gmail.com
    #   python tools/google_qr_sms/key_store.py --key GM-XXXX
    #   python tools/google_qr_sms/key_store.py --recent 20
    # ==========================================================================
    parser = argparse.ArgumentParser(description="Google 账号验证台账与处理队列管理工具")
    parser.add_argument("--generate", type=int, default=0, help="批量生成 N 个新验证密钥（前缀 GM-）并导出到 logs/")
    parser.add_argument("--max-attempts", type=int, default=DEFAULT_MAX_ATTEMPTS, help="单码最大尝试次数")
    parser.add_argument("--note", type=str, default="验证卡密", help="生码备注（配合 --generate 使用）")
    parser.add_argument("--pending", action="store_true", help="查看当前待处理队列（含联系 QQ 与入队方式）")
    parser.add_argument("--qq", type=str, default="", help="按客户联系 QQ 反查关联密钥与账号")
    parser.add_argument("--approve", type=str, default="", help="将指定密钥标记为验证通过")
    parser.add_argument("--reject", type=str, default="", help="将指定密钥标记为暂未通过")
    parser.add_argument("--set-progress", nargs=2, metavar=("KEY", "STATUS"), help="自定义更新处理状态")
    parser.add_argument("--msg", type=str, default="", help="附加给客户展示的进度说明/原因")
    parser.add_argument("--key", type=str, default="", help="按访问密钥查询详细留痕")
    parser.add_argument("--email", type=str, default="", help="按 Google 账号邮箱反查提交凭据与历史记录")
    parser.add_argument("--open", type=str, default="", help="以可见浏览器打开已保存账号目录")
    parser.add_argument("--recent", type=int, default=0, help="查看最近 N 条提交明细")
    parser.add_argument("--db", type=Path, default=DEFAULT_CHECKIN_DB_PATH, help="指定台账 SQLite 数据库路径")
    cli_args = parser.parse_args()

    store = CheckinKeyStore(db_path=cli_args.db)
    if cli_args.generate > 0:
        keys = store.create_keys(
            count=cli_args.generate,
            max_attempts=cli_args.max_attempts,
            note=cli_args.note,
        )
        out_txt = DEFAULT_LOG_DIR / f"generated_checkin_keys_{datetime.now(tz=TZ_CN).strftime('%Y%m%d_%H%M%S')}.txt"
        out_txt.write_text("\n".join(keys) + "\n", encoding="utf-8")
        print(f"已生成 {len(keys)} 个验证密钥（每码最多 {cli_args.max_attempts} 次、仅限绑定 1 个账号）:")
        for k in keys:
            print(" ", k)
        print(f"已保存至: {out_txt}")
    elif cli_args.pending:
        rows = store.list_pending()
        print(f"=== 待处理队列（{len(rows)} 条） ===")
        for r in rows:
            st_label = normalize_review_status(str(r.get("review_status") or ""))
            mode_label = format_entry_mode_label(str(r.get("entry_mode") or ""))
            issue_label = str(r.get("issue_desc") or "").strip() or "-"
            print(
                f"  [{r.get('registered_at') or r.get('updated_at')}] key={r['access_key']} "
                f"| email={r['bound_email'] or '-'} | QQ={r.get('contact_qq') or '-'} "
                f"| 问题={issue_label} | 方式={mode_label} | 状态={st_label} | 说明={r.get('review_message') or '-'}"
            )
    elif cli_args.qq:
        rows = store.find_by_qq(cli_args.qq)
        print(f"=== 按 QQ ({cli_args.qq}) 查询结果（{len(rows)} 条） ===")
        for r in rows:
            mode_label = format_entry_mode_label(str(r.get("entry_mode") or ""))
            issue_label = str(r.get("issue_desc") or "").strip() or "-"
            print(
                f"  key={r['access_key']} | email={r['bound_email'] or '-'} | 密钥态={r['status']} "
                f"| 处理态={r.get('review_status') or '-'} | 问题={issue_label} | 方式={mode_label} | 更新={r.get('updated_at') or '-'}"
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
        print(f"=== 最近提交明细（{len(logs)} 条） ===")
        for lg in logs:
            print(f"{_format_log_detail(lg)} | QQ={lg.get('contact_qq') or '-'}")
    else:
        keys = store.list_keys(limit=30)
        print(f"=== 验证密钥台账（最近 {len(keys)} 条，可用数 {store.count_usable_keys()}） ===")
        for k in keys:
            mode_label = format_entry_mode_label(str(k.get("entry_mode") or ""))
            print(
                f"  {k['access_key']} | 密钥态={k['status']} | 处理态={k.get('review_status') or '-'} "
                f"| 方式={mode_label} | 次数={k['used_attempts']}/{k['max_attempts']} "
                f"| 账号={k['bound_email'] or '-'} | QQ={k.get('contact_qq') or '-'}"
            )
