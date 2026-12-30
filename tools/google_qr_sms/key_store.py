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
import base64
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import re
import secrets
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core.logging_utils import setup_logger
from core.paths import DEFAULT_LOG_DIR
from tools.antigravity_verify_link import check_antigravity_status_by_rt, mask_refresh_token
from tools.google_login.key_store import (
    DEFAULT_MAX_ATTEMPTS,
    TZ_CN,
    KeyRejectedError,
    KeyStore,
    _format_log_detail,
    _now_iso,
)
from tools.google_login.login import get_account_profile_dir, open_saved_profile_browser
from tools.google_login.totp import extract_direct_totp_code, normalize_totp_secret

checkin_audit_logger = setup_logger(app_name="google_checkin_audit")

DEFAULT_CHECKIN_DB_PATH = DEFAULT_LOG_DIR / "google_checkin_audit.db"
DEFAULT_CHECKIN_EVIDENCE_DIR = DEFAULT_LOG_DIR / "google_checkin_evidence"
DEFAULT_CHECKIN_KEY_PREFIX = "GM"
DEFAULT_CHECKIN_PROFILE_BASE_DIR = r"W:\temp\google_checkin_accounts"
DEFAULT_PROXY_URL = "http://127.0.0.1:7891"
# 香港专用副端口（自由猫单客户端双端口方案：7891 归界面选定美国节点，7892 固定走香港自动故障转移组）
DEFAULT_HK_PROXY_URL = "http://127.0.0.1:7892"
# 前台预检已确定终态且无需后台再开浏览器复跑的状态（SSOT，供 SQL 筛选与 AutoVerifyWorker 共用）
AUTO_VERIFY_SKIP_PRECHECK_STATUSES = (
    "face_ready",
    "no_verification_needed",
    "forbidden",
    "disabled",
    "already_verified",
    "oauth_blocked",
    "oauth_no_rt",
)
SUPPORT_QQ = "2290583208"
# 排队展示基数：真实未处理排单数叠加基数，稳定用户等待预期并为后台处理留出缓冲时间
QUEUE_DISPLAY_BASE = 23
# 单张审核凭证截图大小上限（10 MB，防止异常大文件撑爆本机磁盘或内存）
MAX_REVIEW_IMAGE_BYTES = 10 * 1024 * 1024
# 单笔订单最多保留的关键节点留痕截图数量（去掉该上限的可验证风险：单笔高频重试导致证据目录与 JSON 字段无界膨胀）
MAX_EVIDENCE_GALLERY_ITEMS = 8

# 第一性原理：客户已通过账密/2FA/人机校验、真正抵达 Google 强制扫码或网页不可继续的验证拦截页时，
# 业务实质是“已交齐信息进入后台代过验证队列”，而非“验证失败”。
HANDOFF_ERROR_TAGS = frozenset({"qr_verify", "phone_verify", "verified_disabled", "unsupported_challenge", "phone_input_missing"})
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def validate_full_totp_secret_or_empty(raw_totp: str, *, support_qq: str = SUPPORT_QQ) -> str:
    """
    单一真源：严格校验提交的 2FA 密钥（留空允许，填写则必须是完整的 Base32 密钥，绝不接受 6 位一次性验证码）。
    """
    text = str(raw_totp or "").strip()
    if not text:
        return ""
    if extract_direct_totp_code(text):
        raise KeyRejectedError(
            400,
            f"不能填写 6 位动态验证码！有 2FA 必须填写完整的 2FA 密钥（16~32 位字母数字），没有完整密钥请加售后 QQ：{support_qq}",
        )
    try:
        padded = normalize_totp_secret(text)
        decoded = base64.b32decode(padded, casefold=True)
        if len(decoded) < 8:
            raise ValueError("密钥长度不足")
    except ValueError as exc:
        raise KeyRejectedError(
            400,
            f"2FA 密钥格式有误！必须填写完整的 Base32 2FA 密钥（16~32 位字母数字，不能填 6 位验证码），没有请加售后 QQ：{support_qq}",
        ) from exc
    return re.sub(r"[\s\-]+", "", text).upper()


def sanitize_contact_qq(raw: str) -> str:
    """清洗客户填写的联系 QQ（去首尾空白与控制字符，限长 32）。"""
    cleaned = _CTRL_CHARS_RE.sub("", str(raw or "")).strip()
    return cleaned[:32]


def sanitize_issue_desc(raw: str) -> str:
    """清洗客户选择或手填的当前验证问题描述（去控制字符、合并空白、限长 120）。"""
    cleaned = _CTRL_CHARS_RE.sub(" ", str(raw or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:120]


def sanitize_admin_note(raw: str) -> str:
    """清洗仅后台可见的内部操作备注（保留换行便于分条记录，去除其他控制字符，限长 1000）。"""
    text = str(raw or "").replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"[\x00-\x09\x0b-\x1f\x7f]", "", text).strip()
    return cleaned[:1000]


# 客户在查询页可自助补充的常见 Google 验证资料类型（单一真源）
SUPPLEMENT_TYPE_LABELS: Dict[str, str] = {
    "totp_secret": "2FA 验证器密钥",
    "backup_code": "8 位备用验证码",
    "recovery_email": "辅助邮箱",
    "recovery_phone": "辅助手机号",
    "other": "其他补充验证信息",
}


def sanitize_supplement_value(raw: str) -> str:
    """清洗客户在进度页补充的验证资料（去控制字符、合并多余空白，限长 300）。"""
    text = str(raw or "").replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    cleaned = _CTRL_CHARS_RE.sub(" ", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:300]


def detect_image_format(data: bytes) -> Tuple[str, str]:
    """按真实文件头魔数校验图片格式，仅允许 PNG / JPEG / WebP（防伪造后缀或 SVG/HTML 注入）。"""
    if not data:
        return "", ""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg", "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return "", ""


def format_queue_message(display_count: int) -> str:
    """统一的处理中提示话术（提交成功页与查询进度页共用同一模板，让用户安心等待且明确 12 小时预期）。"""
    cnt = max(QUEUE_DISPLAY_BASE, int(display_count))
    return (
        f"您的账号已受理，正在按顺序处理中（当前前方约 {cnt} 单），12 小时内必出结果，请放心等待。"
        "请妥善保存密钥，随时回本页查询即可。"
    )


_KEY_STATUS_BADGES: Dict[str, str] = {
    "retryable": "未入队·可重试",
    "in_progress": "提交中",
    "revoked": "已作废",
    "exhausted": "提交失败·次数用尽",
    "unused": "未使用",
}


def format_entry_mode_label(entry_mode: str, *, key_status: str = "succeeded") -> str:
    """面向后台运维的客观入队方式标签，清晰区分「已登录存目录」「登录即扫码」与「未入队（提交失败/作废）」。"""
    kst = str(key_status or "").strip().lower()
    mode = str(entry_mode or "").strip().lower()
    if kst and kst != "succeeded" and not mode:
        if kst == "in_progress":
            return "正在提交登录中"
        if kst == "revoked":
            return "已作废"
        return "未入队(未登录)"
    if mode in ("", "logged_in"):
        return "已登录(有目录)"
    if mode == "qr_verify":
        return "登录即扫码(需账密)"
    if mode == "phone_verify":
        return "登录需手机验证(需账密)"
    if mode == "verified_disabled":
        return "接码已过·账号被封"
    return f"卡验证页({mode})"


AG_PRECHECK_DETAIL_LABELS: Dict[str, str] = {
    "no_verification_needed": "无需验证",
    "qr_ready": "已达扫码页",
    "face_ready": "已达扫脸页",
    "already_verified": "验证已通过",
    "forbidden": "账号受限",
    "disabled": "账号停用",
    "probe_blocked": "验证页受阻",
    "precheck_error": "预检接口波动",
}


def format_ag_precheck_label(ag_status: str, *, has_rt: bool = False) -> str:
    """维度二展示标签：严格按真实 RT 持有情况与预检状态拼接，绝不谎标「已存RT」，绝不覆盖维度一（谷歌登录态）。"""
    clean = str(ag_status or "").strip().lower()
    if clean == "oauth_blocked":
        return "无RT(授权受阻)"
    if clean == "oauth_no_rt":
        return "无RT(未下发)"
    if clean in AG_PRECHECK_DETAIL_LABELS:
        prefix = "已存RT" if has_rt else "无RT"
        return f"{prefix} · {AG_PRECHECK_DETAIL_LABELS[clean]}"
    if has_rt:
        return "已存RT"
    return ""


def _parse_evidence_gallery(raw_json: str) -> List[Dict[str, str]]:
    text = str(raw_json or "").strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except Exception:
        return []
    if not isinstance(parsed, list):
        return []
    out: List[Dict[str, str]] = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        item_id = str(item.get("id") or "").strip()
        filename = str(item.get("filename") or "").strip()
        if not item_id or not filename:
            continue
        out.append(
            {
                "id": item_id,
                "stage": str(item.get("stage") or "").strip(),
                "label": str(item.get("label") or "").strip() or "关键节点",
                "filename": filename,
                "created_at": str(item.get("created_at") or "").strip(),
            }
        )
    return out


# 唯一权威订单处理状态枚举（前台展示、本机管理台、CLI 与未来全自动化脚本共用同一契约）
REVIEW_STATUS_PROCESSING = "processing"
REVIEW_STATUS_NEED_CONTACT = "need_contact"
REVIEW_STATUS_APPROVED = "approved"
REVIEW_STATUS_VERIFIED_DISABLED = "verified_disabled"
REVIEW_STATUS_REJECTED = "rejected"
VALID_REVIEW_STATUSES: Tuple[str, ...] = (
    REVIEW_STATUS_PROCESSING,
    REVIEW_STATUS_NEED_CONTACT,
    REVIEW_STATUS_APPROVED,
    REVIEW_STATUS_VERIFIED_DISABLED,
    REVIEW_STATUS_REJECTED,
)

# 兼容历史库中的 pending / 空值及常见中英文别称，统一收敛为 4 个正交状态
_PROCESSING_ALIASES = frozenset(
    {
        "",
        "pending",
        "queued",
        "waiting",
        "processing",
        "working",
        "in_review",
        "等待排队",
        "排队中",
        "排队处理中",
        "等待人工",
        "待处理",
        "待审核",
        "处理中",
        "人工处理中",
        "审核中",
        "办理中",
    }
)
_NEED_CONTACT_ALIASES = frozenset(
    {
        "need_contact",
        "contact",
        "contact_support",
        "need_help",
        "需联系客服",
        "联系客服",
        "需要联系客服",
        "待联系",
        "需配合",
    }
)
_APPROVED_ALIASES = frozenset(
    {"approved", "passed", "pass", "done", "completed", "success", "ok", "通过", "已通过", "已完成", "成功"}
)
_VERIFIED_DISABLED_ALIASES = frozenset(
    {
        "verified_disabled",
        "passed_disabled",
        "verified_banned",
        "account_disabled",
        "disabled",
        "banned",
        "已过验账号被封",
        "已通过账号被封",
        "验证已通过账号被封",
        "验证通过账号被封",
        "过验后账号被封",
        "账号已停用",
        "账号被封",
        "服务被封",
    }
)
_REJECTED_ALIASES = frozenset(
    {
        "rejected",
        "failed",
        "fail",
        "denied",
        "refused",
        "unable",
        "不通过",
        "未通过",
        "无法办理",
        "失败",
        "已驳回",
        "驳回",
    }
)


def normalize_review_status(raw: str) -> str:
    """将数据库、手工输入或自动化传入的处理状态归一为 5 个标准枚举；未知文本走保守处理（永不误判为通过）。"""
    clean = str(raw or "").strip().lower()
    if clean in _PROCESSING_ALIASES:
        return REVIEW_STATUS_PROCESSING
    if clean in _NEED_CONTACT_ALIASES:
        return REVIEW_STATUS_NEED_CONTACT
    if clean in _APPROVED_ALIASES:
        return REVIEW_STATUS_APPROVED
    if clean in _VERIFIED_DISABLED_ALIASES:
        return REVIEW_STATUS_VERIFIED_DISABLED
    if clean in _REJECTED_ALIASES:
        return REVIEW_STATUS_REJECTED
    return "custom"


def format_review_badge(review_status: str, raw_fallback: str = "") -> str:
    """面向客户查询页的简洁状态徽章文案（单一真源）。"""
    canon = normalize_review_status(review_status)
    if canon == REVIEW_STATUS_PROCESSING:
        return "处理中"
    if canon == REVIEW_STATUS_NEED_CONTACT:
        return "需联系客服"
    if canon == REVIEW_STATUS_APPROVED:
        return "验证已通过"
    if canon == REVIEW_STATUS_VERIFIED_DISABLED:
        return "验证已通过 · 账号被封"
    if canon == REVIEW_STATUS_REJECTED:
        return "无法办理"
    return str(raw_fallback or review_status or "").strip()[:24] or "处理中"


def format_default_review_message(
    review_status: str,
    *,
    queue_count: int = QUEUE_DISPLAY_BASE,
    raw_fallback: str = "",
) -> str:
    """面向客户的各状态默认精简话术（单一真源；未来自动化脚本留空 review_message 即自动复用）。"""
    canon = normalize_review_status(review_status)
    if canon == REVIEW_STATUS_PROCESSING:
        return format_queue_message(queue_count)
    if canon == REVIEW_STATUS_NEED_CONTACT:
        return (
            f"本单需您配合处理：我们已发送 QQ 好友申请，请尽快同意；"
            f"如未收到，请直接添加售后 QQ {SUPPORT_QQ} 联系处理。"
        )
    if canon == REVIEW_STATUS_APPROVED:
        return "您的账号验证已处理通过，可直接使用；如有疑问请联系下方售后。"
    if canon == REVIEW_STATUS_VERIFIED_DISABLED:
        return (
            "验证已为您完成通过，服务已履约完成。"
            "过验后页面显示该账号本身已被官方封禁/停用（见下方截图），属账号自身问题，按拍前商品规则不予退款。"
        )
    if canon == REVIEW_STATUS_REJECTED:
        return (
            f"该账号因不符合办理条件（如页面要求固定手机尾号等）无法完成验证，"
            f"请查看说明或联系下方售后 QQ（{SUPPORT_QQ}）按规则处理。"
        )
    label = str(raw_fallback or review_status or "").strip()
    return f"当前状态：{label}。如有疑问请联系下方售后。" if label else format_queue_message(queue_count)


class CheckinKeyStore(KeyStore):
    """验证密钥台账：核验凭据通过后自动入队，支持绑定/更新客户联系 QQ、按 QQ 反查及按键+账号查进度。"""

    def __init__(
        self,
        db_path: Union[str, Path] = DEFAULT_CHECKIN_DB_PATH,
        *,
        audit_log: Optional[logging.Logger] = None,
        evidence_dir: Optional[Union[str, Path]] = None,
        profile_base_dir: str = DEFAULT_CHECKIN_PROFILE_BASE_DIR,
    ) -> None:
        self.evidence_dir = Path(evidence_dir) if evidence_dir is not None else DEFAULT_CHECKIN_EVIDENCE_DIR
        self.profile_base_dir = str(profile_base_dir or DEFAULT_CHECKIN_PROFILE_BASE_DIR)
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
                    ("review_image", "TEXT NOT NULL DEFAULT ''"),
                    ("internal_image", "TEXT NOT NULL DEFAULT ''"),
                    ("admin_note", "TEXT NOT NULL DEFAULT ''"),
                    ("registered_at", "TEXT NOT NULL DEFAULT ''"),
                    ("reviewed_at", "TEXT NOT NULL DEFAULT ''"),
                    ("contact_qq", "TEXT NOT NULL DEFAULT ''"),
                    ("entry_mode", "TEXT NOT NULL DEFAULT ''"),
                    ("issue_desc", "TEXT NOT NULL DEFAULT ''"),
                    ("supplement_info", "TEXT NOT NULL DEFAULT ''"),
                    ("auto_attempts", "INTEGER NOT NULL DEFAULT 0"),
                    ("auto_new_cards", "INTEGER NOT NULL DEFAULT 0"),
                    ("auto_status", "TEXT NOT NULL DEFAULT ''"),
                    ("antigravity_rt", "TEXT NOT NULL DEFAULT ''"),
                    ("antigravity_rt_updated_at", "TEXT NOT NULL DEFAULT ''"),
                    ("ag_precheck_status", "TEXT NOT NULL DEFAULT ''"),
                    ("evidence_gallery", "TEXT NOT NULL DEFAULT ''"),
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
        clean_totp = validate_full_totp_secret_or_empty(totp_secret)
        try:
            attempt_no = super().acquire_for_task(
                access_key,
                email,
                task_id,
                client_ip=client_ip,
                password=password,
                totp_secret=clean_totp,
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
                        "该账号已提交验证并正在处理中，无需重复提交，请切换到上方「查询进度」查看当前状态",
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
                            SET review_status = CASE WHEN review_status = '' THEN 'processing' ELSE review_status END,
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
                f"[Audit/验证入队] key={clean_key} | task={task_id} | entry_mode={entry_mode} | review_status=processing"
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

    def submit_supplement_info(
        self,
        access_key: str,
        email: str,
        *,
        supplement_type: str,
        supplement_value: str,
        client_ip: str = "",
    ) -> Dict[str, Any]:
        """客户在查询进度页自助补充 Google 验证资料（如 2FA 密钥、8 位备用码、辅助邮箱/手机号等）。

        安全与闭环策略：
        - 严格校验密钥 + 绑定邮箱一致，仅允许 `need_contact` / `processing` 订单提交；
        - 若选择 `totp_secret` 却误填 6 位一次性动态码，直接给出白话拦截提示，防止无效提交；
        - 原子落盘 `supplement_info` 并追加进 `admin_note`，原为 `need_contact` 时自动切回 `processing` 重新排队；
        - 若提交了合法的 Base32 2FA 密钥，同步回写最新一条 `verify_logs.totp_secret`，后台一键复制与自动填码立即可用。
        """
        clean_key = str(access_key or "").strip()
        clean_email = str(email or "").strip().lower()
        clean_type = str(supplement_type or "other").strip().lower()
        if clean_type not in SUPPLEMENT_TYPE_LABELS:
            clean_type = "other"
        clean_val = sanitize_supplement_value(supplement_value)

        if not clean_key:
            raise KeyRejectedError(400, "请输入访问密钥")
        if not clean_email or "@" not in clean_email:
            raise KeyRejectedError(400, "请输入有效的 Google 账号邮箱")
        if len(clean_val) < 3:
            raise KeyRejectedError(400, "请填写完整的验证信息后再提交")

        sync_totp_secret = ""
        if clean_type == "totp_secret":
            sync_totp_secret = validate_full_totp_secret_or_empty(clean_val)

        label = SUPPLEMENT_TYPE_LABELS[clean_type]
        now_dt = datetime.now(tz=TZ_CN)
        now = now_dt.isoformat(timespec="seconds")
        ts_short = now_dt.strftime("%m-%d %H:%M")
        supp_line = f"[{ts_short}] {label}：{clean_val}"
        note_line = f"[客户补料 {ts_short}] {label}：{clean_val}"

        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    row = conn.execute(
                        """
                        SELECT status, bound_email, review_status, supplement_info, admin_note
                        FROM access_keys
                        WHERE access_key = ?
                        """,
                        (clean_key,),
                    ).fetchone()
                    if row is None:
                        conn.execute("ROLLBACK")
                        raise KeyRejectedError(403, "访问密钥不存在或输入错误")
                    st = str(row["status"] or "")
                    if st == "revoked":
                        conn.execute("ROLLBACK")
                        raise KeyRejectedError(403, "该授权密钥已失效或停用")
                    bound = str(row["bound_email"] or "").strip().lower()
                    if not bound or st != "succeeded":
                        conn.execute("ROLLBACK")
                        raise KeyRejectedError(400, "该密钥尚未完成提交入队，请先切换到「提交验证」")
                    if bound != clean_email:
                        conn.execute("ROLLBACK")
                        self._audit_logger.warning(
                            f"[Audit/补料拒绝] 密钥与账号不匹配 | key={clean_key} | ip={client_ip or '-'}"
                        )
                        raise KeyRejectedError(403, "该密钥与所填账号不匹配，请核对后重试")

                    cur_review = normalize_review_status(str(row["review_status"] or ""))
                    if cur_review not in (REVIEW_STATUS_NEED_CONTACT, REVIEW_STATUS_PROCESSING):
                        conn.execute("ROLLBACK")
                        raise KeyRejectedError(400, "当前订单已出结果，无需再补充验证资料")

                    old_supp = str(row["supplement_info"] or "").strip()
                    next_supp = f"{old_supp}\n{supp_line}" if old_supp else supp_line
                    if len(next_supp) > 1000:
                        next_supp = next_supp[-1000:].lstrip()

                    old_note = str(row["admin_note"] or "").strip()
                    next_note = f"{old_note}\n{note_line}" if old_note else note_line
                    if len(next_note) > 1000:
                        next_note = next_note[-1000:].lstrip()
                    next_note = sanitize_admin_note(next_note)

                    if cur_review == REVIEW_STATUS_NEED_CONTACT:
                        conn.execute(
                            """
                            UPDATE access_keys
                            SET supplement_info = ?, admin_note = ?,
                                review_status = ?, review_message = '',
                                updated_at = ?
                            WHERE access_key = ?
                            """,
                            (next_supp, next_note, REVIEW_STATUS_PROCESSING, now, clean_key),
                        )
                    else:
                        conn.execute(
                            """
                            UPDATE access_keys
                            SET supplement_info = ?, admin_note = ?, updated_at = ?
                            WHERE access_key = ?
                            """,
                            (next_supp, next_note, now, clean_key),
                        )

                    if sync_totp_secret:
                        latest_log = conn.execute(
                            "SELECT task_id FROM verify_logs WHERE access_key = ? ORDER BY created_at DESC LIMIT 1",
                            (clean_key,),
                        ).fetchone()
                        if latest_log is not None:
                            conn.execute(
                                "UPDATE verify_logs SET totp_secret = ? WHERE task_id = ?",
                                (sync_totp_secret, latest_log["task_id"]),
                            )

                    conn.execute("COMMIT")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise

        # 安全审计：绝不在明文日志中打印客户提交的 2FA 密钥或备用码内容
        self._audit_logger.info(
            f"[Audit/客户补料] key={clean_key} | email={clean_email} | type={clean_type} "
            f"| synced_totp={bool(sync_totp_secret)} | ip={client_ip or '-'}"
        )
        return {
            "ok": True,
            "stage": REVIEW_STATUS_PROCESSING,
            "has_supplement_info": True,
            "message": f"已收到您补充的「{label}」！订单已重新进入处理队列，我们将尽快继续为您办理，请放心等待。",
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

    def _resolve_evidence_file(self, filename: str) -> Optional[Path]:
        """严格防路径穿越解析本机凭证截图路径；不存在或文件名不合法时返回 None。"""
        clean = str(filename or "").strip()
        if not clean or "/" in clean or "\\" in clean or ".." in clean or Path(clean).name != clean:
            return None
        path = self.evidence_dir / clean
        return path if path.is_file() else None

    def save_antigravity_rt(self, access_key: str, refresh_token: str) -> bool:
        """原子绑定/更新该密钥对应的 Antigravity 长期凭证（RT）；日志严格脱敏绝不落盘明文 RT。"""
        clean_key = str(access_key or "").strip()
        clean_rt = str(refresh_token or "").strip()
        if not clean_key or not clean_rt:
            return False
        now = _now_iso()
        changed = False
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    cur = conn.execute(
                        """
                        UPDATE access_keys
                        SET antigravity_rt = ?, antigravity_rt_updated_at = ?, updated_at = ?
                        WHERE access_key = ?
                        """,
                        (clean_rt, now, now, clean_key),
                    )
                    conn.execute("COMMIT")
                    changed = cur.rowcount > 0
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
        if changed:
            self._audit_logger.info(
                f"[Audit/保存RT] key={clean_key} | rt={mask_refresh_token(clean_rt)}"
            )
        return changed

    def get_antigravity_rt(self, access_key: str) -> str:
        """读取指定密钥已绑定的 Antigravity 长期凭证（RT）；不存在返回空串。"""
        clean_key = str(access_key or "").strip()
        if not clean_key:
            return ""
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT antigravity_rt FROM access_keys WHERE access_key = ?",
                    (clean_key,),
                ).fetchone()
        return str(row["antigravity_rt"] or "").strip() if row is not None else ""

    def save_ag_precheck_status(
        self,
        access_key: str,
        ag_status: str,
        *,
        note_line: str = "",
    ) -> bool:
        """独立记录反重力预检与凭证状态（维度二），可选追加后台内部备注，绝不覆盖谷歌登录态。"""
        clean_key = str(access_key or "").strip()
        clean_st = str(ag_status or "").strip().lower()[:40]
        clean_line = sanitize_admin_note(note_line)
        if not clean_key or (not clean_st and not clean_line):
            return False
        now = _now_iso()
        changed = False
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    row = conn.execute(
                        "SELECT ag_precheck_status, admin_note FROM access_keys WHERE access_key = ?",
                        (clean_key,),
                    ).fetchone()
                    if row is None:
                        conn.execute("ROLLBACK")
                        return False
                    next_st = clean_st or str(row["ag_precheck_status"] or "").strip()
                    existing_note = str(row["admin_note"] or "").strip()
                    if clean_line:
                        combined = f"{existing_note}\n{clean_line}" if existing_note else clean_line
                        if len(combined) > 1000:
                            combined = combined[-1000:].lstrip()
                        next_note = sanitize_admin_note(combined)
                    else:
                        next_note = existing_note
                    cur = conn.execute(
                        """
                        UPDATE access_keys
                        SET ag_precheck_status = ?, admin_note = ?, updated_at = ?
                        WHERE access_key = ?
                        """,
                        (next_st, next_note, now, clean_key),
                    )
                    conn.execute("COMMIT")
                    changed = cur.rowcount > 0
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
        if changed and clean_st:
            self._audit_logger.info(
                f"[Audit/反重力预检] key={clean_key} | ag_precheck_status={clean_st}"
            )
        return changed

    def update_totp_secret(self, access_key: str, totp_secret: str) -> bool:
        """持久化实时交互期间捕获的完整 Base32 2FA 密钥（仅同步最新任务日志，绝不篡改只追加原始提交流水）。"""
        clean_key = str(access_key or "").strip()
        if not clean_key:
            return False
        clean_sec = validate_full_totp_secret_or_empty(totp_secret)
        if not clean_sec:
            return False
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    latest_log = conn.execute(
                        "SELECT task_id FROM verify_logs WHERE access_key = ? ORDER BY created_at DESC LIMIT 1",
                        (clean_key,),
                    ).fetchone()
                    if latest_log is not None:
                        conn.execute(
                            "UPDATE verify_logs SET totp_secret = ? WHERE task_id = ?",
                            (clean_sec, latest_log["task_id"]),
                        )
                    conn.execute("COMMIT")
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
        self._audit_logger.info(f"[Audit/补录2FA密钥] key={clean_key} | updated=True")
        return True

    def record_login_sms_result(
        self,
        access_key: str,
        *,
        note_line: str = "",
        upgrade_entry_mode: str = "",
        mark_approved: bool = False,
        target_review_status: str = REVIEW_STATUS_APPROVED,
        review_image_bytes: Optional[bytes] = None,
    ) -> bool:
        """记录登录阶段自动接码结果：只写备注、按需升级登录态，绝不污染后台定时过验的 auto_status / auto_attempts。"""
        clean_key = str(access_key or "").strip()
        if not clean_key:
            return False
        clean_line = sanitize_admin_note(note_line)
        clean_entry = str(upgrade_entry_mode or "").strip()
        now = _now_iso()
        resolved_review_status = (
            REVIEW_STATUS_VERIFIED_DISABLED
            if normalize_review_status(target_review_status) == REVIEW_STATUS_VERIFIED_DISABLED
            else REVIEW_STATUS_APPROVED
        )

        validated_img: Optional[Tuple[bytes, str]] = None
        if mark_approved and review_image_bytes and len(review_image_bytes) <= MAX_REVIEW_IMAGE_BYTES:
            ext, _mime = detect_image_format(review_image_bytes)
            if ext:
                validated_img = (review_image_bytes, ext)

        written_path: Optional[Path] = None
        try:
            with self._lock:
                with self._connect() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        row = conn.execute(
                            "SELECT review_status, review_image, admin_note, entry_mode FROM access_keys WHERE access_key = ?",
                            (clean_key,),
                        ).fetchone()
                        if row is None:
                            conn.execute("ROLLBACK")
                            return False

                        cur_review = normalize_review_status(str(row["review_status"] or ""))
                        still_processing = cur_review == REVIEW_STATUS_PROCESSING
                        existing_note = str(row["admin_note"] or "").strip()
                        if clean_line:
                            combined = f"{existing_note}\n{clean_line}" if existing_note else clean_line
                            if len(combined) > 1000:
                                combined = combined[-1000:].lstrip()
                            next_note = sanitize_admin_note(combined)
                        else:
                            next_note = existing_note

                        next_entry = clean_entry or str(row["entry_mode"] or "").strip()
                        if mark_approved and still_processing:
                            next_image = str(row["review_image"] or "").strip()
                            if not next_image and validated_img is not None:
                                img_bytes, ext = validated_img
                                safe_prefix = re.sub(r"[^A-Za-z0-9_-]+", "_", clean_key)[:48] or "order"
                                new_filename = f"{safe_prefix}_{int(time.time() * 1000)}_{secrets.token_hex(4)}.{ext}"
                                self.evidence_dir.mkdir(parents=True, exist_ok=True)
                                rv_path = self.evidence_dir / new_filename
                                tmp_path = self.evidence_dir / f".{new_filename}.tmp"
                                tmp_path.write_bytes(img_bytes)
                                os.replace(str(tmp_path), str(rv_path))
                                written_path = rv_path
                                next_image = new_filename
                            conn.execute(
                                """
                                UPDATE access_keys
                                SET review_status = ?, review_image = ?, admin_note = ?, entry_mode = ?,
                                    reviewed_at = ?, updated_at = ?
                                WHERE access_key = ?
                                """,
                                (resolved_review_status, next_image, next_note, next_entry, now, now, clean_key),
                            )
                        else:
                            conn.execute(
                                """
                                UPDATE access_keys
                                SET admin_note = ?, entry_mode = ?, updated_at = ?
                                WHERE access_key = ?
                                """,
                                (next_note, next_entry, now, clean_key),
                            )
                        conn.execute("COMMIT")
                    except Exception:
                        if conn.in_transaction:
                            conn.execute("ROLLBACK")
                        raise
        except Exception:
            if written_path is not None:
                try:
                    written_path.unlink(missing_ok=True)
                except OSError:
                    pass
            raise
        return True

    def record_manual_live_verify_outcome(
        self,
        access_key: str,
        *,
        note_line: str = "",
        proof_image_bytes: Optional[bytes] = None,
        auto_approve: bool = False,
        unlock_for_auto_qr: bool = False,
    ) -> bool:
        """记录本机后台手动实时过验（如人脸自拍）结果：追加备注、按需附带客户图/标通过，或解锁交回后台自动过二验。"""
        clean_key = str(access_key or "").strip()
        if not clean_key:
            return False
        clean_line = sanitize_admin_note(note_line)
        now = _now_iso()

        validated_img: Optional[Tuple[bytes, str]] = None
        if auto_approve and proof_image_bytes and len(proof_image_bytes) <= MAX_REVIEW_IMAGE_BYTES:
            ext, _mime = detect_image_format(proof_image_bytes)
            if ext:
                validated_img = (proof_image_bytes, ext)

        written_path: Optional[Path] = None
        try:
            with self._lock:
                with self._connect() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        row = conn.execute(
                            """
                            SELECT review_status, review_image, admin_note, ag_precheck_status, auto_status
                            FROM access_keys WHERE access_key = ?
                            """,
                            (clean_key,),
                        ).fetchone()
                        if row is None:
                            conn.execute("ROLLBACK")
                            return False

                        cur_review = normalize_review_status(str(row["review_status"] or ""))
                        can_promote = cur_review in (REVIEW_STATUS_PROCESSING, REVIEW_STATUS_NEED_CONTACT)
                        existing_note = str(row["admin_note"] or "").strip()
                        if clean_line:
                            combined = f"{existing_note}\n{clean_line}" if existing_note else clean_line
                            if len(combined) > 1000:
                                combined = combined[-1000:].lstrip()
                            next_note = sanitize_admin_note(combined)
                        else:
                            next_note = existing_note

                        next_review = str(row["review_status"] or "")
                        next_image = str(row["review_image"] or "").strip()
                        next_reviewed_at: Optional[str] = None
                        next_precheck = str(row["ag_precheck_status"] or "").strip()
                        next_auto_st = str(row["auto_status"] or "").strip()

                        if auto_approve and can_promote:
                            next_review = REVIEW_STATUS_APPROVED
                            next_reviewed_at = now
                            next_auto_st = "done"
                            if not next_image and validated_img is not None:
                                img_bytes, ext = validated_img
                                safe_prefix = re.sub(r"[^A-Za-z0-9_-]+", "_", clean_key)[:48] or "order"
                                new_filename = f"{safe_prefix}_{int(time.time() * 1000)}_{secrets.token_hex(4)}.{ext}"
                                self.evidence_dir.mkdir(parents=True, exist_ok=True)
                                rv_path = self.evidence_dir / new_filename
                                tmp_path = self.evidence_dir / f".{new_filename}.tmp"
                                tmp_path.write_bytes(img_bytes)
                                os.replace(str(tmp_path), str(rv_path))
                                written_path = rv_path
                                next_image = new_filename
                        elif unlock_for_auto_qr:
                            next_precheck = "qr_ready"
                            if next_auto_st == "skipped_face":
                                next_auto_st = ""

                        if next_reviewed_at is not None:
                            conn.execute(
                                """
                                UPDATE access_keys
                                SET review_status = ?, review_image = ?, admin_note = ?,
                                    ag_precheck_status = ?, auto_status = ?,
                                    reviewed_at = ?, updated_at = ?
                                WHERE access_key = ?
                                """,
                                (next_review, next_image, next_note, next_precheck, next_auto_st, next_reviewed_at, now, clean_key),
                            )
                        else:
                            conn.execute(
                                """
                                UPDATE access_keys
                                SET admin_note = ?, ag_precheck_status = ?, auto_status = ?, updated_at = ?
                                WHERE access_key = ?
                                """,
                                (next_note, next_precheck, next_auto_st, now, clean_key),
                            )
                        conn.execute("COMMIT")
                    except Exception:
                        if conn.in_transaction:
                            conn.execute("ROLLBACK")
                        raise
        except Exception:
            if written_path is not None:
                try:
                    written_path.unlink(missing_ok=True)
                except OSError:
                    pass
            raise
        return True

    def append_evidence_screenshot(
        self,
        access_key: str,
        *,
        stage: str,
        label: str,
        image_bytes: bytes,
    ) -> Optional[Dict[str, str]]:
        """追加一张仅本机后台可见的关键节点留痕截图到订单证据相册（有界最多保留 8 张，绝不互相覆盖）。"""
        clean_key = str(access_key or "").strip()
        if not clean_key or not image_bytes or len(image_bytes) > MAX_REVIEW_IMAGE_BYTES:
            return None
        ext, _mime = detect_image_format(image_bytes)
        if not ext:
            return None
        clean_stage = re.sub(r"[^A-Za-z0-9_-]+", "_", str(stage or "").strip())[:32] or "milestone"
        clean_label = sanitize_issue_desc(label)[:40] or clean_stage
        now = _now_iso()
        item_id = f"{clean_stage}_{secrets.token_hex(4)}"
        safe_prefix = re.sub(r"[^A-Za-z0-9_-]+", "_", clean_key)[:36] or "order"
        filename = f"ev_{safe_prefix}_{int(time.time() * 1000)}_{secrets.token_hex(4)}.{ext}"

        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        dst_path = self.evidence_dir / filename
        tmp_path = self.evidence_dir / f".{filename}.tmp"
        evicted_files: List[str] = []
        new_item = {
            "id": item_id,
            "stage": clean_stage,
            "label": clean_label,
            "filename": filename,
            "created_at": now,
        }
        try:
            tmp_path.write_bytes(image_bytes)
            os.replace(str(tmp_path), str(dst_path))
            with self._lock:
                with self._connect() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        row = conn.execute(
                            "SELECT evidence_gallery FROM access_keys WHERE access_key = ?",
                            (clean_key,),
                        ).fetchone()
                        if row is None:
                            conn.execute("ROLLBACK")
                            dst_path.unlink(missing_ok=True)
                            return None
                        gallery = _parse_evidence_gallery(str(row["evidence_gallery"] or ""))
                        gallery.append(new_item)
                        while len(gallery) > MAX_EVIDENCE_GALLERY_ITEMS:
                            dropped = gallery.pop(0)
                            if dropped.get("filename"):
                                evicted_files.append(str(dropped["filename"]))
                        conn.execute(
                            "UPDATE access_keys SET evidence_gallery = ?, updated_at = ? WHERE access_key = ?",
                            (json.dumps(gallery, ensure_ascii=False), now, clean_key),
                        )
                        conn.execute("COMMIT")
                    except Exception:
                        if conn.in_transaction:
                            conn.execute("ROLLBACK")
                        raise
        except Exception:
            for p in (tmp_path, dst_path):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
            raise

        for old_f in evicted_files:
            old_path = self._resolve_evidence_file(old_f)
            if old_path is not None:
                try:
                    old_path.unlink(missing_ok=True)
                except OSError:
                    pass

        self._audit_logger.info(
            f"[Audit/节点留证] key={clean_key} | stage={clean_stage} | label={clean_label}"
        )
        return {
            "id": item_id,
            "stage": clean_stage,
            "label": clean_label,
            "created_at": now,
        }

    def get_admin_evidence_item_bytes(
        self,
        access_key: str,
        item_id: str,
    ) -> Optional[Tuple[bytes, str]]:
        """供本机 127.0.0.1 后台按节点 ID 读取关键节点留痕截图（严禁路径穿越，绝不暴露给公网接口）。"""
        clean_key = str(access_key or "").strip()
        clean_id = str(item_id or "").strip()
        if not clean_key or not clean_id:
            return None
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT evidence_gallery FROM access_keys WHERE access_key = ?",
                    (clean_key,),
                ).fetchone()
        if row is None:
            return None
        gallery = _parse_evidence_gallery(str(row["evidence_gallery"] or ""))
        target = next((it for it in gallery if it["id"] == clean_id), None)
        if target is None:
            return None
        img_path = self._resolve_evidence_file(target["filename"])
        if img_path is None:
            return None
        data = img_path.read_bytes()
        _ext, mime = detect_image_format(data)
        return (data, mime) if mime else None

    def reset_key(self, access_key: str, *, reason: str = "manual_reset") -> Optional[Dict[str, Any]]:
        clean_key = str(access_key or "").strip()
        old_info = self.inspect_key(clean_key)
        old_img = str((old_info or {}).get("review_image") or "")
        old_internal_img = str((old_info or {}).get("internal_image") or "")
        old_gallery_files = [
            it["filename"]
            for it in _parse_evidence_gallery(str((old_info or {}).get("evidence_gallery") or ""))
            if it.get("filename")
        ]
        res = super().reset_key(access_key, reason=reason)
        if res is None:
            return None
        if str(res.get("status") or "") == "unused":
            now = _now_iso()
            with self._lock:
                with self._connect() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        conn.execute(
                            """
                            UPDATE access_keys
                            SET review_status = '', review_message = '', review_image = '', internal_image = '', admin_note = '',
                                registered_at = '', reviewed_at = '', contact_qq = '', entry_mode = '',
                                issue_desc = '', supplement_info = '', auto_attempts = 0, auto_new_cards = 0, auto_status = '',
                                antigravity_rt = '', antigravity_rt_updated_at = '',
                                ag_precheck_status = '', evidence_gallery = '',
                                updated_at = ?
                            WHERE access_key = ?
                            """,
                            (now, clean_key),
                        )
                        conn.execute("COMMIT")
                    except Exception:
                        conn.execute("ROLLBACK")
                        raise
            for old_f in (old_img, old_internal_img, *old_gallery_files):
                old_path = self._resolve_evidence_file(old_f)
                if old_path is not None:
                    try:
                        old_path.unlink(missing_ok=True)
                    except OSError:
                        pass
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
        has_supplement_info = bool(str(row["supplement_info"] or "").strip())
        issue_desc = str(row["issue_desc"] or "").strip()
        has_review_image = self._resolve_evidence_file(str(row["review_image"] or "")) is not None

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
            "has_supplement_info": has_supplement_info,
            "has_review_image": has_review_image,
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
        terminal_verdicts = (
            REVIEW_STATUS_NEED_CONTACT,
            REVIEW_STATUS_APPROVED,
            REVIEW_STATUS_VERIFIED_DISABLED,
            REVIEW_STATUS_REJECTED,
        )
        if status == "retryable":
            if raw_review and normalize_review_status(raw_review) in terminal_verdicts:
                pass
            else:
                return {
                    **base_resp,
                    "stage": "not_registered",
                    "badge": "暂未入队",
                    "title": "暂未入队",
                    "message": custom_msg
                    or f"上次未能完成提交（还剩 {remaining_attempts} 次机会），请切换到「提交验证」核对信息后重新提交。",
                }
        if status == "exhausted":
            if raw_review and normalize_review_status(raw_review) in terminal_verdicts:
                pass
            else:
                return {
                    **base_resp,
                    "stage": "login_exhausted",
                    "badge": "次数已用尽",
                    "title": "次数已用尽",
                    "message": custom_msg or f"该密钥可用次数已用尽，请联系下方售后 QQ（{SUPPORT_QQ}）处理。",
                }

        canon_review = normalize_review_status(raw_review)
        if canon_review == REVIEW_STATUS_PROCESSING:
            queue_count = QUEUE_DISPLAY_BASE + self.count_pending_queue()
            badge = format_review_badge(canon_review)
            return {
                **base_resp,
                "stage": REVIEW_STATUS_PROCESSING,
                "badge": badge,
                "title": badge,
                "queue_count": queue_count,
                "message": custom_msg or format_default_review_message(canon_review, queue_count=queue_count),
            }
        if canon_review in terminal_verdicts:
            badge = format_review_badge(canon_review)
            return {
                **base_resp,
                "stage": canon_review,
                "badge": badge,
                "title": badge,
                "message": custom_msg or format_default_review_message(canon_review),
            }
        badge = format_review_badge("custom", raw_fallback=raw_review)
        return {
            **base_resp,
            "stage": REVIEW_STATUS_PROCESSING,
            "badge": badge,
            "title": badge,
            "message": custom_msg or format_default_review_message("custom", raw_fallback=raw_review),
        }

    def set_review_status(
        self,
        access_key: str,
        review_status: str,
        review_message: str = "",
    ) -> Optional[Dict[str, Any]]:
        """更新后台验证处理进度（processing / need_contact / approved / verified_disabled / rejected 及其中文别名）。"""
        clean_key = str(access_key or "").strip()
        canon = normalize_review_status(review_status)
        if canon == "custom":
            raise ValueError(
                f"不支持的处理状态: {review_status!r}（可选: {'/'.join(VALID_REVIEW_STATUSES)} 或对应中文）"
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
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
        self._audit_logger.info(
            f"[Audit/进度更新] key={clean_key} | review_status={canon} | msg={clean_msg or '-'}"
        )
        return self.inspect_key(clean_key)

    def save_review_update(
        self,
        access_key: str,
        *,
        email: str = "",
        review_status: Optional[str] = None,
        review_message: Optional[str] = None,
        admin_note: Optional[str] = None,
        image_bytes: Optional[bytes] = None,
        image_path: Optional[Union[str, Path]] = None,
        clear_image: bool = False,
    ) -> Dict[str, Any]:
        """订单处理状态、话术、内部备注与凭证截图的单一真源写入入口（供本机管理台、CLI 与未来全自动化脚本统一调用）。

        - ``review_status`` 归一为 5 个标准值：``processing`` / ``need_contact`` / ``approved`` / ``verified_disabled`` / ``rejected``。
        - ``review_message`` 为 ``None`` 时保持原话术；传空串 ``""`` 时清空自定义话术并自动展示该状态的规范默认话术。
        - ``admin_note`` 为仅后台可见的内部备注（绝不暴露给客户查询页）；为 ``None`` 时保持原备注。
        - ``image_bytes``（如 Playwright ``page.screenshot()``）与 ``image_path`` 二选一，均按真实文件头魔数校验并原子落盘。
        """
        clean_key = str(access_key or "").strip()
        clean_email = str(email or "").strip().lower()
        if not clean_key:
            raise KeyRejectedError(400, "请输入访问密钥")
        if image_bytes is not None and image_path is not None:
            raise KeyRejectedError(400, "image_bytes 与 image_path 只能二选一")

        if image_path is not None and not clear_image:
            src_path = Path(image_path)
            if not src_path.is_file():
                raise KeyRejectedError(400, f"截图文件不存在：{src_path}")
            if src_path.stat().st_size > MAX_REVIEW_IMAGE_BYTES:
                raise KeyRejectedError(400, "图片体积超过 10 MB 上限，请压缩后再上传")
            image_bytes = src_path.read_bytes()

        canon_status: Optional[str] = None
        if review_status is not None and str(review_status).strip() != "":
            canon_status = normalize_review_status(str(review_status))
            if canon_status == "custom":
                raise KeyRejectedError(
                    400,
                    f"不支持的处理状态: {review_status!r}（可选: {'/'.join(VALID_REVIEW_STATUSES)}）",
                )

        new_filename: Optional[str] = None
        written_path: Optional[Path] = None
        if image_bytes is not None:
            if len(image_bytes) == 0:
                raise KeyRejectedError(400, "上传的图片为空")
            if len(image_bytes) > MAX_REVIEW_IMAGE_BYTES:
                raise KeyRejectedError(400, "图片体积超过 10 MB 上限，请压缩后再上传")
            ext, _mime = detect_image_format(image_bytes)
            if not ext:
                raise KeyRejectedError(400, "仅支持 PNG / JPG / WebP 格式图片")
            safe_prefix = re.sub(r"[^A-Za-z0-9_-]+", "_", clean_key)[:48] or "order"
            new_filename = f"{safe_prefix}_{int(time.time() * 1000)}_{secrets.token_hex(4)}.{ext}"

        now = _now_iso()
        old_filename = ""
        try:
            with self._lock:
                with self._connect() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        row = conn.execute(
                            "SELECT * FROM access_keys WHERE access_key = ?",
                            (clean_key,),
                        ).fetchone()
                        if row is None:
                            raise KeyRejectedError(404, f"未找到密钥：{clean_key}")

                        bound = str(row["bound_email"] or "").strip().lower()
                        if not bound:
                            raise KeyRejectedError(
                                400,
                                "该密钥尚未绑定任何客户账号，请核对密钥后再保存处理结果或截图",
                            )
                        if clean_email and bound != clean_email:
                            raise KeyRejectedError(
                                400,
                                f"填写的账号（{clean_email}）与该密钥已绑定账号（{bound}）不一致，请核对后再保存",
                            )

                        old_filename = str(row["review_image"] or "").strip()
                        if new_filename is not None and image_bytes is not None:
                            self.evidence_dir.mkdir(parents=True, exist_ok=True)
                            written_path = self.evidence_dir / new_filename
                            tmp_path = self.evidence_dir / f".{new_filename}.tmp"
                            tmp_path.write_bytes(image_bytes)
                            os.replace(str(tmp_path), str(written_path))

                        next_status = canon_status if canon_status is not None else str(row["review_status"] or "")
                        next_msg = (
                            str(review_message).strip()[:1000]
                            if review_message is not None
                            else str(row["review_message"] or "")
                        )
                        next_admin_note = (
                            sanitize_admin_note(admin_note)
                            if admin_note is not None
                            else str(row["admin_note"] or "")
                        )
                        if clear_image:
                            next_image = ""
                        elif new_filename is not None:
                            next_image = new_filename
                        else:
                            next_image = old_filename

                        conn.execute(
                            """
                            UPDATE access_keys
                            SET review_status = ?, review_message = ?, review_image = ?, admin_note = ?,
                                reviewed_at = ?, updated_at = ?
                            WHERE access_key = ?
                            """,
                            (next_status, next_msg, next_image, next_admin_note, now, now, clean_key),
                        )
                        conn.execute("COMMIT")
                    except Exception:
                        if conn.in_transaction:
                            conn.execute("ROLLBACK")
                        raise
        except Exception:
            if written_path is not None:
                try:
                    written_path.unlink(missing_ok=True)
                except OSError:
                    pass
            raise

        # 事务提交成功后清理被替换或被清除的旧截图文件
        if old_filename and (clear_image or (new_filename is not None and new_filename != old_filename)):
            old_path = self._resolve_evidence_file(old_filename)
            if old_path is not None:
                try:
                    old_path.unlink(missing_ok=True)
                except OSError:
                    pass

        self._audit_logger.info(
            f"[Audit/后台更新] key={clean_key} | status={next_status or '-'} "
            f"| has_msg={bool(next_msg)} | has_admin_note={bool(next_admin_note)} | image={next_image or '-'}"
        )
        info = self.inspect_key(clean_key) or {}
        eff_status = normalize_review_status(str(info.get("review_status") or ""))
        eff_badge = format_review_badge(eff_status, raw_fallback=str(info.get("review_status") or ""))
        eff_msg = str(info.get("review_message") or "").strip() or format_default_review_message(
            eff_status,
            queue_count=QUEUE_DISPLAY_BASE + self.count_pending_queue(),
            raw_fallback=str(info.get("review_status") or ""),
        )
        info["review_status_canon"] = eff_status
        info["badge"] = eff_badge
        info["effective_message"] = eff_msg
        info["has_review_image"] = self._resolve_evidence_file(str(info.get("review_image") or "")) is not None
        return info

    def get_review_image_bytes(
        self,
        access_key: str,
        email: str,
        *,
        client_ip: str = "",
    ) -> Optional[Tuple[bytes, str]]:
        """面向公网客户查图：严格校验密钥 + 绑定邮箱一致后返回 `(image_bytes, mime)`。"""
        clean_key = str(access_key or "").strip()
        clean_email = str(email or "").strip().lower()
        if not clean_key:
            raise KeyRejectedError(400, "请输入访问密钥")
        if not clean_email or "@" not in clean_email:
            raise KeyRejectedError(400, "请输入有效的 Google 账号邮箱")

        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT status, bound_email, review_image FROM access_keys WHERE access_key = ?",
                    (clean_key,),
                ).fetchone()

        if row is None:
            self._audit_logger.warning(
                f"[Audit/查图拒绝] 无效密钥尝试 | ip={client_ip or '-'} | email={clean_email}"
            )
            raise KeyRejectedError(403, "访问密钥不存在或输入错误")
        if str(row["status"] or "") == "revoked":
            raise KeyRejectedError(403, "该授权密钥已失效或停用")
        bound = str(row["bound_email"] or "").strip().lower()
        if not bound or bound != clean_email:
            self._audit_logger.warning(
                f"[Audit/查图拒绝] 密钥与账号不匹配 | key={clean_key} | ip={client_ip or '-'}"
            )
            raise KeyRejectedError(403, "该密钥与所填账号不匹配，请核对后重试")

        img_path = self._resolve_evidence_file(str(row["review_image"] or ""))
        if img_path is None:
            return None
        data = img_path.read_bytes()
        _ext, mime = detect_image_format(data)
        return (data, mime) if mime else None

    def get_admin_order_image_bytes(self, access_key: str) -> Optional[Tuple[bytes, str]]:
        """供本机 127.0.0.1 后台预览指定密钥当前已上传的客户凭证截图。"""
        return self._read_order_image_column(access_key, "review_image")

    def get_admin_internal_image_bytes(self, access_key: str) -> Optional[Tuple[bytes, str]]:
        """供本机 127.0.0.1 后台预览内部留痕截图（兼容旧 internal_image 字段，无旧图时回退取相册最新一张）。"""
        legacy = self._read_order_image_column(access_key, "internal_image")
        if legacy is not None:
            return legacy
        clean_key = str(access_key or "").strip()
        if not clean_key:
            return None
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT evidence_gallery FROM access_keys WHERE access_key = ?",
                    (clean_key,),
                ).fetchone()
        if row is None:
            return None
        gallery = _parse_evidence_gallery(str(row["evidence_gallery"] or ""))
        for item in reversed(gallery):
            img_path = self._resolve_evidence_file(item["filename"])
            if img_path is not None:
                data = img_path.read_bytes()
                _ext, mime = detect_image_format(data)
                if mime:
                    return data, mime
        return None

    def _read_order_image_column(self, access_key: str, col_name: str) -> Optional[Tuple[bytes, str]]:
        if col_name not in ("review_image", "internal_image"):
            return None
        clean_key = str(access_key or "").strip()
        if not clean_key:
            return None
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    f"SELECT {col_name} FROM access_keys WHERE access_key = ?",
                    (clean_key,),
                ).fetchone()
        if row is None:
            return None
        img_path = self._resolve_evidence_file(str(row[col_name] or ""))
        if img_path is None:
            return None
        data = img_path.read_bytes()
        _ext, mime = detect_image_format(data)
        return (data, mime) if mime else None

    def list_admin_orders(self, limit: int = 60, *, status: str = "") -> List[Dict[str, Any]]:
        """列出本机后台/自动化订单：严格按时间倒序（最新在前），支持可选按规范状态过滤。"""
        filter_canon = ""
        if str(status or "").strip():
            filter_canon = normalize_review_status(status)
            if filter_canon == "custom":
                raise KeyRejectedError(
                    400,
                    f"不支持的状态筛选: {status!r}（可选: {'/'.join(VALID_REVIEW_STATUSES)}）",
                )

        max_rows = max(1, int(limit))
        select_cols = (
            "access_key, bound_email, status, review_status, review_message, "
            "review_image, internal_image, admin_note, contact_qq, entry_mode, issue_desc, "
            "supplement_info, note, last_error, "
            "auto_attempts, auto_new_cards, auto_status, "
            "antigravity_rt, antigravity_rt_updated_at, "
            "ag_precheck_status, evidence_gallery, "
            "registered_at, updated_at, used_attempts, max_attempts, "
            "last_screenshot_path"
        )
        with self._lock:
            with self._connect() as conn:
                if filter_canon == REVIEW_STATUS_PROCESSING:
                    # “仅未处理”涵盖处理中与需联系客服待配合订单，避免等客户回复 QQ 的未完结单从待办视图消失
                    rows = conn.execute(
                        f"""
                        SELECT {select_cols}
                        FROM access_keys
                        WHERE bound_email != ''
                          AND status = 'succeeded'
                          AND review_status IN ('', 'pending', 'processing', 'need_contact')
                        ORDER BY CASE WHEN registered_at != '' THEN registered_at ELSE updated_at END DESC, updated_at DESC
                        LIMIT ?
                        """,
                        (max_rows,),
                    ).fetchall()
                elif filter_canon:
                    rows = conn.execute(
                        f"""
                        SELECT {select_cols}
                        FROM access_keys
                        WHERE bound_email != ''
                        ORDER BY CASE WHEN registered_at != '' THEN registered_at ELSE updated_at END DESC, updated_at DESC
                        """
                    ).fetchall()
                else:
                    rows = conn.execute(
                        f"""
                        SELECT {select_cols}
                        FROM access_keys
                        WHERE bound_email != ''
                        ORDER BY CASE WHEN registered_at != '' THEN registered_at ELSE updated_at END DESC, updated_at DESC
                        LIMIT ?
                        """,
                        (max_rows,),
                    ).fetchall()

                out: List[Dict[str, Any]] = []
                for r in rows:
                    d = dict(r)
                    raw_rev = str(d.get("review_status") or "").strip()
                    key_st = str(d.get("status") or "").strip().lower()
                    if key_st == "succeeded":
                        canon = normalize_review_status(raw_rev)
                    elif raw_rev and normalize_review_status(raw_rev) in (
                        REVIEW_STATUS_NEED_CONTACT,
                        REVIEW_STATUS_APPROVED,
                        REVIEW_STATUS_VERIFIED_DISABLED,
                        REVIEW_STATUS_REJECTED,
                    ):
                        canon = normalize_review_status(raw_rev)
                    else:
                        canon = key_st
                    if filter_canon and not (
                        canon == filter_canon
                        or (filter_canon == REVIEW_STATUS_PROCESSING and canon == REVIEW_STATUS_NEED_CONTACT)
                    ):
                        continue
                    d["review_status_canon"] = canon
                    d["badge"] = (
                        format_review_badge(canon, raw_fallback=raw_rev)
                        if canon in VALID_REVIEW_STATUSES
                        else _KEY_STATUS_BADGES.get(canon, canon)
                    )
                    d["entry_mode_label"] = format_entry_mode_label(
                        str(d.get("entry_mode") or ""),
                        key_status=key_st,
                    )
                    d["has_review_image"] = self._resolve_evidence_file(str(d.get("review_image") or "")) is not None
                    d["has_internal_image"] = self._resolve_evidence_file(str(d.get("internal_image") or "")) is not None
                    rt_val = str(d.get("antigravity_rt") or "").strip()
                    d["has_antigravity_rt"] = bool(rt_val)
                    d["antigravity_rt"] = rt_val
                    ag_pre = str(d.get("ag_precheck_status") or "").strip().lower()
                    d["ag_precheck_status"] = ag_pre
                    d["ag_precheck_label"] = format_ag_precheck_label(ag_pre, has_rt=bool(rt_val))
                    gallery_items = [
                        {
                            "id": it["id"],
                            "stage": it["stage"],
                            "label": it["label"],
                            "created_at": it["created_at"],
                        }
                        for it in _parse_evidence_gallery(str(d.get("evidence_gallery") or ""))
                        if self._resolve_evidence_file(it["filename"]) is not None
                    ]
                    d["evidence_gallery"] = gallery_items
                    d["evidence_count"] = len(gallery_items)
                    d.pop("review_image", None)
                    d.pop("internal_image", None)
                    out.append(d)
                    if len(out) >= max_rows:
                        break

                if out:
                    keys = [str(item["access_key"]) for item in out]
                    placeholders = ",".join("?" for _ in keys)
                    log_meta: Dict[str, Dict[str, str]] = {}
                    for lr in conn.execute(
                        f"""
                        SELECT access_key, password, totp_secret, profile_dir, screenshot_path
                        FROM verify_logs
                        WHERE access_key IN ({placeholders})
                        ORDER BY created_at DESC
                        """,
                        keys,
                    ).fetchall():
                        k = str(lr["access_key"] or "")
                        slot = log_meta.setdefault(
                            k,
                            {"password": "", "totp_secret": "", "profile_dir": "", "screenshot_path": ""},
                        )
                        if not slot["password"] and str(lr["password"] or "").strip():
                            slot["password"] = str(lr["password"]).strip()
                        if not slot["totp_secret"] and str(lr["totp_secret"] or "").strip():
                            slot["totp_secret"] = str(lr["totp_secret"]).strip()
                        if not slot["profile_dir"] and str(lr["profile_dir"] or "").strip():
                            slot["profile_dir"] = str(lr["profile_dir"]).strip()
                        if not slot["screenshot_path"] and str(lr["screenshot_path"] or "").strip():
                            slot["screenshot_path"] = str(lr["screenshot_path"]).strip()

                    missing_cred_keys = [
                        k
                        for k in keys
                        if not log_meta.get(k, {}).get("password") or not log_meta.get(k, {}).get("totp_secret")
                    ]
                    if missing_cred_keys:
                        sub_ph = ",".join("?" for _ in missing_cred_keys)
                        for sr in conn.execute(
                            f"""
                            SELECT access_key, password, totp_secret
                            FROM verify_submissions
                            WHERE access_key IN ({sub_ph})
                            ORDER BY id DESC
                            """,
                            missing_cred_keys,
                        ).fetchall():
                            k = str(sr["access_key"] or "")
                            slot = log_meta.setdefault(
                                k,
                                {"password": "", "totp_secret": "", "profile_dir": "", "screenshot_path": ""},
                            )
                            if not slot["password"] and str(sr["password"] or "").strip():
                                slot["password"] = str(sr["password"]).strip()
                            if not slot["totp_secret"] and str(sr["totp_secret"] or "").strip():
                                slot["totp_secret"] = str(sr["totp_secret"]).strip()

                    for item in out:
                        k = str(item["access_key"])
                        slot = log_meta.get(k) or {}
                        email_val = str(item.get("bound_email") or "").strip()
                        # 无论账号是否成功登录，统一返回该账号对应的本机持久化目录路径，方便直接复制给脚本或核查
                        prof_dir = str(slot.get("profile_dir") or "").strip()
                        if not prof_dir and email_val:
                            prof_dir = get_account_profile_dir(email_val, profile_base_dir=self.profile_base_dir)
                        item["password"] = str(slot.get("password") or "")
                        item["totp_secret"] = str(slot.get("totp_secret") or "")
                        item["profile_dir"] = prof_dir
                        item["profile_dir_exists"] = bool(prof_dir and Path(prof_dir).is_dir())
                        shot_val = str(slot.get("screenshot_path") or item.get("last_screenshot_path") or "").strip()
                        item["last_screenshot_path"] = shot_val if (shot_val and Path(shot_val).is_file()) else ""
        return out

    def count_pending_queue(self, *, ensure_email_included: str = "") -> int:
        """统计当前已入队但尚未出结果的真实处理中单数；可选把当前刚入队的账号计入。"""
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
            if canon in (REVIEW_STATUS_PROCESSING, REVIEW_STATUS_NEED_CONTACT):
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
                    WHERE status = 'succeeded' AND review_status IN ('', 'pending', 'processing', 'need_contact')
                    ORDER BY CASE WHEN registered_at = '' THEN updated_at ELSE registered_at END ASC
                    LIMIT ?
                    """,
                    (max(1, int(limit)),),
                ).fetchall()
                return [dict(r) for r in rows]

    def list_auto_verify_candidates(
        self,
        *,
        max_attempts: int = 2,
        limit: int = 20,
        antigravity_only: bool = False,
    ) -> List[Dict[str, Any]]:
        """列出可供后台定时任务自动处理的待办单（FIFO 先入先出）。

        仅返回：已入队且仍为 processing、已登录有会话（entry_mode 为空或 logged_in）、
        未达到自动尝试上限、且未被标记为 done/skipped_face/paused 的订单；
        设置 ``antigravity_only=True`` 时不再迷信客户勾选的问题类型：凡已拿到长期凭证（RT）
        或历史反重力订单，且前台预检未处于已确认终态（扫脸/无需验证/封禁/受阻）的订单均纳入自动队列。
        """
        cap = max(1, int(max_attempts))
        max_rows = max(1, int(limit))
        skip_pre_sql = ", ".join(f"'{s}'" for s in AUTO_VERIFY_SKIP_PRECHECK_STATUSES)
        ag_clause = (
            " AND ("
            "COALESCE(antigravity_rt, '') != '' "
            "OR issue_desc LIKE '%反重力%' "
            "OR LOWER(issue_desc) LIKE '%antigravity%'"
            ")"
            f" AND LOWER(COALESCE(ag_precheck_status, '')) NOT IN ({skip_pre_sql})"
            if antigravity_only
            else ""
        )
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    f"""
                    SELECT access_key, bound_email, entry_mode, issue_desc, admin_note,
                           ag_precheck_status, auto_attempts, auto_new_cards, auto_status,
                           antigravity_rt, antigravity_rt_updated_at,
                           registered_at, updated_at
                    FROM access_keys
                    WHERE bound_email != ''
                      AND status = 'succeeded'
                      AND review_status IN ('', 'pending', 'processing')
                      AND entry_mode IN ('', 'logged_in')
                      AND auto_attempts < ?
                      AND auto_status NOT IN ('done', 'skipped_face', 'paused')
                      {ag_clause}
                    ORDER BY CASE WHEN registered_at = '' THEN updated_at ELSE registered_at END ASC
                    LIMIT ?
                    """,
                    (cap, max_rows),
                ).fetchall()
                out = [dict(r) for r in rows]
                if out:
                    keys = [str(item["access_key"]) for item in out]
                    ph = ",".join("?" for _ in keys)
                    dir_map: Dict[str, str] = {}
                    totp_map: Dict[str, str] = {}
                    for lr in conn.execute(
                        f"""
                        SELECT access_key, profile_dir, totp_secret
                        FROM verify_logs
                        WHERE access_key IN ({ph})
                        ORDER BY created_at DESC
                        """,
                        keys,
                    ).fetchall():
                        k = str(lr["access_key"] or "")
                        if not k:
                            continue
                        if k not in dir_map and str(lr["profile_dir"] or "").strip():
                            dir_map[k] = str(lr["profile_dir"]).strip()
                        if k not in totp_map and str(lr["totp_secret"] or "").strip():
                            totp_map[k] = str(lr["totp_secret"]).strip()
                    missing_totp = [k for k in keys if k not in totp_map]
                    if missing_totp:
                        sub_ph = ",".join("?" for _ in missing_totp)
                        for sr in conn.execute(
                            f"""
                            SELECT access_key, totp_secret
                            FROM verify_submissions
                            WHERE access_key IN ({sub_ph}) AND totp_secret != ''
                            ORDER BY id DESC
                            """,
                            missing_totp,
                        ).fetchall():
                            k = str(sr["access_key"] or "")
                            if k and k not in totp_map and str(sr["totp_secret"] or "").strip():
                                totp_map[k] = str(sr["totp_secret"]).strip()
                    for item in out:
                        k = str(item["access_key"])
                        email_val = str(item.get("bound_email") or "").strip()
                        prof = dir_map.get(k) or (
                            get_account_profile_dir(email_val, profile_base_dir=self.profile_base_dir)
                            if email_val
                            else ""
                        )
                        item["profile_dir"] = prof
                        item["totp_secret"] = totp_map.get(k, "")
                return out

    def record_auto_verify_outcome(
        self,
        access_key: str,
        *,
        auto_status: str,
        note_line: str = "",
        new_cards_rented: int = 0,
        attempts_delta: int = 1,
        mark_approved: bool = False,
        target_review_status: str = REVIEW_STATUS_APPROVED,
        review_image_bytes: Optional[bytes] = None,
        internal_image_bytes: Optional[bytes] = None,
    ) -> Optional[Dict[str, Any]]:
        """原子回写单次自动验证结果：累计尝试/付费次数、追加后台内部备注、更新仅后台可见的内部留痕截图，且仅在明确通过且仍为 processing 时更新前台状态（approved 或 verified_disabled，可选附带客户可见留证截图）。"""
        clean_key = str(access_key or "").strip()
        if not clean_key:
            return None
        clean_auto_status = str(auto_status or "").strip()[:32]
        clean_line = sanitize_admin_note(note_line)
        added_cards = max(0, int(new_cards_rented or 0))
        added_attempts = max(1, int(attempts_delta or 1))
        now = _now_iso()
        resolved_review_status = (
            REVIEW_STATUS_VERIFIED_DISABLED
            if normalize_review_status(target_review_status) == REVIEW_STATUS_VERIFIED_DISABLED
            else REVIEW_STATUS_APPROVED
        )

        validated_img: Optional[Tuple[bytes, str]] = None
        if mark_approved and review_image_bytes and len(review_image_bytes) <= MAX_REVIEW_IMAGE_BYTES:
            ext, _mime = detect_image_format(review_image_bytes)
            if ext:
                validated_img = (review_image_bytes, ext)

        validated_internal: Optional[Tuple[bytes, str]] = None
        if internal_image_bytes and len(internal_image_bytes) <= MAX_REVIEW_IMAGE_BYTES:
            ext_in, _mime_in = detect_image_format(internal_image_bytes)
            if ext_in:
                validated_internal = (internal_image_bytes, ext_in)

        written_paths: List[Path] = []
        old_internal_to_delete = ""
        attached_image = False
        attached_internal = False
        try:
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

                        cur_review = normalize_review_status(str(row["review_status"] or ""))
                        still_processing = cur_review == REVIEW_STATUS_PROCESSING

                        existing_note = str(row["admin_note"] or "").strip()
                        if clean_line:
                            combined = f"{existing_note}\n{clean_line}" if existing_note else clean_line
                            # 备注有界（1000 字），超长时保留最新尾部记录避免丢失最新诊断信息
                            if len(combined) > 1000:
                                combined = combined[-1000:].lstrip()
                            next_note = sanitize_admin_note(combined)
                        else:
                            next_note = existing_note

                        next_attempts = int(row["auto_attempts"] or 0) + added_attempts
                        next_cards = int(row["auto_new_cards"] or 0) + added_cards

                        # 仅本机后台可见的内部诊断/留痕截图：每次有新截图即覆盖更新为最新现场，旧图在提交后清理保持磁盘有界
                        old_internal_name = str(row["internal_image"] or "").strip()
                        next_internal_image = old_internal_name
                        if validated_internal is not None:
                            in_bytes, in_ext = validated_internal
                            safe_prefix = re.sub(r"[^A-Za-z0-9_-]+", "_", clean_key)[:40] or "order"
                            new_internal_name = f"internal_{safe_prefix}_{int(time.time() * 1000)}_{secrets.token_hex(4)}.{in_ext}"
                            self.evidence_dir.mkdir(parents=True, exist_ok=True)
                            in_path = self.evidence_dir / new_internal_name
                            in_tmp = self.evidence_dir / f".{new_internal_name}.tmp"
                            in_tmp.write_bytes(in_bytes)
                            os.replace(str(in_tmp), str(in_path))
                            written_paths.append(in_path)
                            next_internal_image = new_internal_name
                            old_internal_to_delete = old_internal_name
                            attached_internal = True

                        if mark_approved and still_processing:
                            next_image = str(row["review_image"] or "").strip()
                            # 仅在尚无人工上传截图时附带自动成功截图，绝不覆盖人工凭证
                            if not next_image and validated_img is not None:
                                img_bytes, ext = validated_img
                                safe_prefix = re.sub(r"[^A-Za-z0-9_-]+", "_", clean_key)[:48] or "order"
                                new_filename = f"{safe_prefix}_{int(time.time() * 1000)}_{secrets.token_hex(4)}.{ext}"
                                self.evidence_dir.mkdir(parents=True, exist_ok=True)
                                rv_path = self.evidence_dir / new_filename
                                tmp_path = self.evidence_dir / f".{new_filename}.tmp"
                                tmp_path.write_bytes(img_bytes)
                                os.replace(str(tmp_path), str(rv_path))
                                written_paths.append(rv_path)
                                next_image = new_filename
                                attached_image = True

                            conn.execute(
                                """
                                UPDATE access_keys
                                SET review_status = ?, review_image = ?, internal_image = ?, admin_note = ?,
                                    auto_attempts = ?, auto_new_cards = ?, auto_status = ?,
                                    reviewed_at = ?, updated_at = ?
                                WHERE access_key = ?
                                """,
                                (
                                    resolved_review_status,
                                    next_image,
                                    next_internal_image,
                                    next_note,
                                    next_attempts,
                                    next_cards,
                                    clean_auto_status or "done",
                                    now,
                                    now,
                                    clean_key,
                                ),
                            )
                        else:
                            conn.execute(
                                """
                                UPDATE access_keys
                                SET internal_image = ?, admin_note = ?,
                                    auto_attempts = ?, auto_new_cards = ?, auto_status = ?,
                                    updated_at = ?
                                WHERE access_key = ?
                                """,
                                (
                                    next_internal_image,
                                    next_note,
                                    next_attempts,
                                    next_cards,
                                    clean_auto_status,
                                    now,
                                    clean_key,
                                ),
                            )
                        conn.execute("COMMIT")
                    except Exception:
                        if conn.in_transaction:
                            conn.execute("ROLLBACK")
                        raise
        except Exception:
            for wp in written_paths:
                try:
                    wp.unlink(missing_ok=True)
                except OSError:
                    pass
            raise

        if old_internal_to_delete:
            old_in_path = self._resolve_evidence_file(old_internal_to_delete)
            if old_in_path is not None:
                try:
                    old_in_path.unlink(missing_ok=True)
                except OSError:
                    pass

        self._audit_logger.info(
            f"[Audit/自动过验] key={clean_key} | auto_status={clean_auto_status or '-'} "
            f"| approved={bool(mark_approved and still_processing)} "
            f"| review_status={resolved_review_status if (mark_approved and still_processing) else '-'} "
            f"| attached_img={attached_image} | attached_internal={attached_internal} "
            f"| attempts={next_attempts} | new_cards={next_cards}"
        )
        return self.inspect_key(clean_key)

    def revoke_key(
        self,
        access_key: str,
        reason: str = "manual_revoke",
        *,
        admin_note: str = "",
    ) -> bool:
        """作废指定密钥，并可选将订单号/退款说明等备注原子写入 `access_keys.admin_note`（保留已有备注不覆盖）。"""
        clean_key = str(access_key or "").strip()
        if not clean_key:
            return False
        clean_reason = str(reason or "manual_revoke").strip()[:120] or "manual_revoke"
        clean_note = sanitize_admin_note(admin_note)
        now = _now_iso()
        changed = False
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    row = conn.execute(
                        "SELECT admin_note FROM access_keys WHERE access_key = ?",
                        (clean_key,),
                    ).fetchone()
                    if row is None:
                        conn.execute("ROLLBACK")
                        return False
                    existing_note = str(row["admin_note"] or "").strip()
                    if clean_note:
                        if existing_note and clean_note not in existing_note:
                            combined = f"{existing_note}\n{clean_note}"
                            if len(combined) > 1000:
                                combined = combined[-1000:].lstrip()
                            next_note = sanitize_admin_note(combined)
                        else:
                            next_note = existing_note or clean_note
                    else:
                        next_note = existing_note

                    cur = conn.execute(
                        """
                        UPDATE access_keys
                        SET status = 'revoked', active_task_id = '', last_error = ?,
                            admin_note = ?, updated_at = ?
                        WHERE access_key = ?
                        """,
                        (clean_reason, next_note, now, clean_key),
                    )
                    conn.execute("COMMIT")
                    changed = cur.rowcount > 0
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
        if changed:
            self._audit_logger.warning(
                f"[Audit/作废] key={clean_key} | reason={clean_reason} | has_note={bool(clean_note)}"
            )
        return changed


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
    parser.add_argument("--approve", type=str, default="", help="将指定密钥标记为验证已通过（approved）")
    parser.add_argument(
        "--verified-disabled",
        type=str,
        default="",
        help="将指定密钥标记为已过验但账号本身被封（verified_disabled）",
    )
    parser.add_argument("--reject", type=str, default="", help="将指定密钥标记为无法办理（rejected）")
    parser.add_argument(
        "--set-progress",
        nargs=2,
        metavar=("KEY", "STATUS"),
        help="更新处理状态（processing / need_contact / approved / verified_disabled / rejected）",
    )
    parser.add_argument("--msg", type=str, default="", help="附加给客户展示的自定义说明（留空则用该状态默认话术）")
    parser.add_argument("--admin-note", type=str, default=None, help="可选：仅后台可见的内部处理备注")
    parser.add_argument("--image", type=str, default="", help="可选：附带上传本机凭证截图文件路径")
    parser.add_argument("--key", type=str, default="", help="按访问密钥查询详细留痕")
    parser.add_argument("--check-rt", type=str, default="", help="凭指定密钥已绑定的 RT 零浏览器纯接口查询反重力状态")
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
        info = store.save_review_update(
            cli_args.approve,
            review_status=REVIEW_STATUS_APPROVED,
            review_message=cli_args.msg,
            admin_note=cli_args.admin_note,
            image_path=cli_args.image or None,
        )
        print(json.dumps(info, ensure_ascii=False, indent=2))
    elif cli_args.verified_disabled:
        info = store.save_review_update(
            cli_args.verified_disabled,
            review_status=REVIEW_STATUS_VERIFIED_DISABLED,
            review_message=cli_args.msg,
            admin_note=cli_args.admin_note,
            image_path=cli_args.image or None,
        )
        print(json.dumps(info, ensure_ascii=False, indent=2))
    elif cli_args.reject:
        info = store.save_review_update(
            cli_args.reject,
            review_status=REVIEW_STATUS_REJECTED,
            review_message=cli_args.msg,
            admin_note=cli_args.admin_note,
            image_path=cli_args.image or None,
        )
        print(json.dumps(info, ensure_ascii=False, indent=2))
    elif cli_args.set_progress:
        k_arg, s_arg = cli_args.set_progress
        info = store.save_review_update(
            k_arg,
            review_status=s_arg,
            review_message=cli_args.msg,
            admin_note=cli_args.admin_note,
            image_path=cli_args.image or None,
        )
        print(json.dumps(info, ensure_ascii=False, indent=2))
    elif cli_args.open:
        open_saved_profile_browser(
            cli_args.open,
            profile_base_dir=DEFAULT_CHECKIN_PROFILE_BASE_DIR,
            proxy=DEFAULT_PROXY_URL,
        )
    elif cli_args.check_rt:
        rt_val = store.get_antigravity_rt(cli_args.check_rt)
        if not rt_val:
            print(f"未找到密钥 {cli_args.check_rt} 已绑定的 Antigravity RT")
            raise SystemExit(1)
        info = store.inspect_key(cli_args.check_rt) or {}
        rt_res = check_antigravity_status_by_rt(
            rt_val,
            proxy=DEFAULT_PROXY_URL,
            email=str(info.get("bound_email") or ""),
        )
        rotated = str(rt_res.get("refresh_token") or "").strip()
        if rotated and rotated != rt_val:
            store.save_antigravity_rt(cli_args.check_rt, rotated)
        safe_rt_res = {**rt_res, "refresh_token": mask_refresh_token(rotated or rt_val)}
        print(json.dumps(safe_rt_res, ensure_ascii=False, indent=2))
    elif cli_args.key:
        info = store.inspect_key(cli_args.key)
        if info:
            safe_info = dict(info)
            if safe_info.get("antigravity_rt"):
                safe_info["antigravity_rt"] = mask_refresh_token(str(safe_info["antigravity_rt"]))
            print(json.dumps(safe_info, ensure_ascii=False, indent=2))
        else:
            print(f"未找到密钥: {cli_args.key}")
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
