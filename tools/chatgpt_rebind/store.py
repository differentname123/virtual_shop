# -*- coding: utf-8 -*-
"""卡密台账与本机完整留档 SQLite 存储层（单表一行记录，沿用 google_login/google_qr_sms 极简习惯）。

单一职责：
1. 在 `redeem_keys` 单张主表的一行记录里完整留存：卡密状态、原账号邮箱/密码、2FA 固定密钥
   （含中途补填实时更新）、目标新邮箱、客户联系 QQ、留存浏览器目录与最近执行结果，
   方便断联后零沟通成本兜底接管（仅存本机数据库，严禁经公开接口外泄）；
2. 在 `rebind_runs` 记录每次执行明细用于汇总通过率与风控触发率；
3. 每次连接在 `finally` 中确定性关闭，彻底避免 Windows 文件句柄泄漏。
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from typing import Any, Iterator, Optional

from .models import (
    ERR_INVALID_KEY,
    ERR_KEY_BUSY,
    ERR_KEY_COMPLETED,
    ERR_KEY_MAX_ATTEMPTS,
    ERR_KEY_VOIDED,
    KEY_STATUS_ACTIVE,
    KEY_STATUS_COMPLETED,
    KEY_STATUS_UNUSED,
    KEY_STATUS_VOIDED,
    RebindServiceError,
)

# 剔除易混淆字符（0/O、1/I），便于手动核对与粘贴
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_TZ_CN = timezone(timedelta(hours=8))
# 单张卡密最多保留的关键节点证据截图数；去掉会导致同一卡密反复重试时磁盘无限增长
MAX_EVIDENCE_PER_KEY = 8
# 单张证据图最大体积（8MB）；去掉会在异常全屏高分图写入时占满磁盘与内存
MAX_EVIDENCE_IMAGE_BYTES = 8 * 1024 * 1024

# 单一真源：判定“已有客户接入/提交痕迹”的卡密，自动过滤大批量未售出的空白库存卡密
_ENGAGED_WHERE_SQL = (
    "(status != 'unused' OR old_email != '' OR new_email != '' OR totp_secret != '' "
    "OR contact_qq != '' OR last_stage != '' OR last_error_code != '' "
    "OR last_error != '' OR attempt_count > 0)"
)

_KEY_EXTRA_COLUMNS: tuple[tuple[str, str], ...] = (
    ("old_email", "TEXT NOT NULL DEFAULT ''"),
    ("password", "TEXT NOT NULL DEFAULT ''"),
    ("totp_secret", "TEXT NOT NULL DEFAULT ''"),
    ("new_email", "TEXT NOT NULL DEFAULT ''"),
    ("contact_qq", "TEXT NOT NULL DEFAULT ''"),
    ("profile_dir", "TEXT NOT NULL DEFAULT ''"),
    ("client_ip", "TEXT NOT NULL DEFAULT ''"),
    ("last_stage", "TEXT NOT NULL DEFAULT ''"),
    ("last_error_code", "TEXT NOT NULL DEFAULT ''"),
    ("last_error", "TEXT NOT NULL DEFAULT ''"),
    ("last_screenshot_path", "TEXT NOT NULL DEFAULT ''"),
    ("cloudflare_hit", "INTEGER NOT NULL DEFAULT 0"),
    ("reauth_triggered", "INTEGER NOT NULL DEFAULT 0"),
    ("evidence_gallery", "TEXT NOT NULL DEFAULT ''"),
)


def _detect_image_type(data: bytes) -> tuple[str, str]:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg", "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return "", ""


def _parse_evidence_gallery(raw_json: str) -> list[dict[str, str]]:
    text = str(raw_json or "").strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except Exception:
        return []
    if not isinstance(parsed, list):
        return []
    items: list[dict[str, str]] = []
    for it in parsed:
        if not isinstance(it, dict):
            continue
        item_id = str(it.get("id") or "").strip()
        filename = str(it.get("filename") or "").strip()
        if not item_id or not filename:
            continue
        items.append(
            {
                "id": item_id,
                "stage": str(it.get("stage") or "").strip(),
                "label": str(it.get("label") or "").strip() or item_id,
                "filename": filename,
                "created_at": str(it.get("created_at") or "").strip(),
            }
        )
    return items


@dataclass(frozen=True)
class KeyRecord:
    """单张换绑卡密的完整本机台账记录（一卡一行，运维直看即齐）。"""

    code: str
    status: str  # unused | active | completed | voided
    max_attempts: int
    attempt_count: int
    active_task_id: str
    completed_new_email: str
    note: str
    created_at: int
    completed_at: int
    updated_at: int
    old_email: str = ""
    password: str = ""
    totp_secret: str = ""
    new_email: str = ""
    contact_qq: str = ""
    profile_dir: str = ""
    client_ip: str = ""
    last_stage: str = ""
    last_error_code: str = ""
    last_error: str = ""
    last_screenshot_path: str = ""
    cloudflare_hit: bool = False
    reauth_triggered: bool = False
    evidence_gallery: str = ""


def normalize_key(raw: str) -> str:
    return str(raw or "").strip().upper()


def _row_to_key(row: sqlite3.Row) -> KeyRecord:
    keys = set(row.keys())
    return KeyRecord(
        code=str(row["code"]),
        status=str(row["status"]),
        max_attempts=int(row["max_attempts"]),
        attempt_count=int(row["attempt_count"]),
        active_task_id=str(row["active_task_id"]),
        completed_new_email=str(row["completed_new_email"]),
        note=str(row["note"]),
        created_at=int(row["created_at"]),
        completed_at=int(row["completed_at"]),
        updated_at=int(row["updated_at"]),
        old_email=str(row["old_email"]) if "old_email" in keys else "",
        password=str(row["password"]) if "password" in keys else "",
        totp_secret=str(row["totp_secret"]) if "totp_secret" in keys else "",
        new_email=str(row["new_email"]) if "new_email" in keys else "",
        contact_qq=str(row["contact_qq"]) if "contact_qq" in keys else "",
        profile_dir=str(row["profile_dir"]) if "profile_dir" in keys else "",
        client_ip=str(row["client_ip"]) if "client_ip" in keys else "",
        last_stage=str(row["last_stage"]) if "last_stage" in keys else "",
        last_error_code=str(row["last_error_code"]) if "last_error_code" in keys else "",
        last_error=str(row["last_error"]) if "last_error" in keys else "",
        last_screenshot_path=str(row["last_screenshot_path"]) if "last_screenshot_path" in keys else "",
        cloudflare_hit=bool(row["cloudflare_hit"]) if "cloudflare_hit" in keys else False,
        reauth_triggered=bool(row["reauth_triggered"]) if "reauth_triggered" in keys else False,
        evidence_gallery=str(row["evidence_gallery"]) if "evidence_gallery" in keys else "",
    )


class RebindStore:
    """基于 SQLite WAL 的线程安全卡密台账与运行统计存储。"""

    def __init__(self, db_path: str | Path, *, evidence_dir: Optional[str | Path] = None) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # 证据截图按卡密独立持久留存，不与全局 50 张调试截图混用，避免早期订单凭证被新调试图冲掉
        self.evidence_dir = (
            Path(evidence_dir)
            if evidence_dir is not None
            else (self.db_path.parent / "chatgpt_rebind_evidence")
        )
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA busy_timeout=5000;")
            yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS redeem_keys (
                    code TEXT PRIMARY KEY,
                    status TEXT NOT NULL DEFAULT 'unused',
                    max_attempts INTEGER NOT NULL DEFAULT 5,
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    active_task_id TEXT NOT NULL DEFAULT '',
                    completed_new_email TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL,
                    completed_at INTEGER NOT NULL DEFAULT 0,
                    updated_at INTEGER NOT NULL,
                    old_email TEXT NOT NULL DEFAULT '',
                    password TEXT NOT NULL DEFAULT '',
                    totp_secret TEXT NOT NULL DEFAULT '',
                    new_email TEXT NOT NULL DEFAULT '',
                    contact_qq TEXT NOT NULL DEFAULT '',
                    profile_dir TEXT NOT NULL DEFAULT '',
                    client_ip TEXT NOT NULL DEFAULT '',
                    last_stage TEXT NOT NULL DEFAULT '',
                    last_error_code TEXT NOT NULL DEFAULT '',
                    last_error TEXT NOT NULL DEFAULT '',
                    last_screenshot_path TEXT NOT NULL DEFAULT '',
                    cloudflare_hit INTEGER NOT NULL DEFAULT 0,
                    reauth_triggered INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS rebind_runs (
                    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    key_code TEXT NOT NULL,
                    old_email_domain TEXT NOT NULL DEFAULT '',
                    new_email_domain TEXT NOT NULL DEFAULT '',
                    proxy_mode TEXT NOT NULL DEFAULT '',
                    success INTEGER NOT NULL DEFAULT 0,
                    stage TEXT NOT NULL DEFAULT '',
                    error_code TEXT NOT NULL DEFAULT '',
                    cloudflare_hit INTEGER NOT NULL DEFAULT 0,
                    reauth_triggered INTEGER NOT NULL DEFAULT 0,
                    old_email_locked INTEGER NOT NULL DEFAULT 0,
                    duration_sec REAL NOT NULL DEFAULT 0.0,
                    client_ip TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_redeem_keys_status
                    ON redeem_keys(status, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_rebind_runs_created
                    ON rebind_runs(created_at DESC);
                """
            )
            # 无缝兼容旧库：按需补齐单表留档字段
            existing_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(redeem_keys)").fetchall()
            }
            for col_name, col_def in _KEY_EXTRA_COLUMNS:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE redeem_keys ADD COLUMN {col_name} {col_def}")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_redeem_keys_old_email ON redeem_keys(old_email)"
            )

    def create_keys(
        self,
        count: int = 1,
        *,
        prefix: str = "RB",
        max_attempts: int = 5,
        note: str = "",
    ) -> list[str]:
        """批量生成卡密并返回明文列表。"""
        n = max(1, int(count))
        pfx = normalize_key(prefix) or "RB"
        attempts = max(1, int(max_attempts))
        now = int(time.time())
        created: list[str] = []

        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                while len(created) < n:
                    body = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(12))
                    code = f"{pfx}-{body[:4]}-{body[4:8]}-{body[8:]}"
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO redeem_keys (
                            code, status, max_attempts, attempt_count, active_task_id,
                            completed_new_email, note, created_at, completed_at, updated_at
                        ) VALUES (?, ?, ?, 0, '', '', ?, ?, 0, ?)
                        """,
                        (code, KEY_STATUS_UNUSED, attempts, str(note or "").strip(), now, now),
                    )
                    if cur.rowcount == 1:
                        created.append(code)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return created

    def ensure_dev_key(self, *, prefix: str = "RB", max_attempts: int = 5) -> str:
        """若库内暂无任何可用卡密，自动生成 1 张本地联调卡密，便于首次开箱体验。"""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT code FROM redeem_keys WHERE status IN (?, ?) ORDER BY created_at ASC LIMIT 1",
                (KEY_STATUS_UNUSED, KEY_STATUS_ACTIVE),
            ).fetchone()
            if row is not None:
                return str(row["code"])
        return self.create_keys(1, prefix=prefix, max_attempts=max_attempts, note="本地测试自动生成")[0]

    def get_key(self, raw_code: str) -> KeyRecord | None:
        code = normalize_key(raw_code)
        if not code:
            return None
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM redeem_keys WHERE code = ?", (code,)).fetchone()
            return _row_to_key(row) if row is not None else None

    def find_keys(self, query: str, *, limit: int = 20) -> list[KeyRecord]:
        """按卡密、原邮箱、新邮箱或联系 QQ 模糊检索本机留档记录，供运维排查与人工接管。"""
        q = str(query or "").strip()
        if not q:
            return self.list_keys(limit=limit)
        like = f"%{q}%"
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM redeem_keys
                WHERE UPPER(code) LIKE UPPER(?)
                   OR LOWER(old_email) LIKE LOWER(?)
                   OR LOWER(new_email) LIKE LOWER(?)
                   OR contact_qq LIKE ?
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (like, like, like, like, max(1, int(limit))),
            ).fetchall()
            return [_row_to_key(r) for r in rows]

    def list_keys(self, *, limit: int = 50) -> list[KeyRecord]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM redeem_keys ORDER BY updated_at DESC, created_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
            return [_row_to_key(r) for r in rows]

    def list_engaged_keys(
        self,
        *,
        category: str = "unsuccessful",
        limit: int = 200,
    ) -> tuple[list[KeyRecord], dict[str, int]]:
        """供本机状态管理台查询所有已有客户接入痕迹的记录（自动过滤空白库存卡密），按接入时间倒序。"""
        cat = str(category or "unsuccessful").strip().lower()
        lim = max(1, min(500, int(limit)))
        with self._lock, self._connect() as conn:
            counts_row = conn.execute(
                f"""
                SELECT
                    SUM(CASE WHEN {_ENGAGED_WHERE_SQL} AND status != ? THEN 1 ELSE 0 END) AS unsuccessful,
                    SUM(CASE WHEN status = ? THEN 1 ELSE 0 END) AS completed,
                    SUM(CASE WHEN status = ? THEN 1 ELSE 0 END) AS active,
                    SUM(CASE WHEN {_ENGAGED_WHERE_SQL} THEN 1 ELSE 0 END) AS all_engaged,
                    SUM(CASE WHEN NOT {_ENGAGED_WHERE_SQL} THEN 1 ELSE 0 END) AS unused_stock
                FROM redeem_keys
                """,
                (KEY_STATUS_COMPLETED, KEY_STATUS_COMPLETED, KEY_STATUS_ACTIVE),
            ).fetchone()
            counts = {
                "unsuccessful": int(counts_row["unsuccessful"] or 0),
                "completed": int(counts_row["completed"] or 0),
                "active": int(counts_row["active"] or 0),
                "all_engaged": int(counts_row["all_engaged"] or 0),
                "unused_stock": int(counts_row["unused_stock"] or 0),
            }

            if cat == "completed":
                rows = conn.execute(
                    """
                    SELECT * FROM redeem_keys
                    WHERE status = ?
                    ORDER BY completed_at DESC, updated_at DESC
                    LIMIT ?
                    """,
                    (KEY_STATUS_COMPLETED, lim),
                ).fetchall()
            elif cat == "all":
                rows = conn.execute(
                    f"""
                    SELECT * FROM redeem_keys
                    WHERE {_ENGAGED_WHERE_SQL}
                    ORDER BY updated_at DESC, created_at DESC
                    LIMIT ?
                    """,
                    (lim,),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"""
                    SELECT * FROM redeem_keys
                    WHERE {_ENGAGED_WHERE_SQL} AND status != ?
                    ORDER BY updated_at DESC, created_at DESC
                    LIMIT ?
                    """,
                    (KEY_STATUS_COMPLETED, lim),
                ).fetchall()
            return [_row_to_key(r) for r in rows], counts

    def record_precheck_failure(
        self,
        raw_code: str,
        *,
        old_email: str = "",
        password: str = "",
        totp_secret: str = "",
        new_email: str = "",
        contact_qq: str = "",
        error_code: str = "",
        error_message: str = "",
        client_ip: str = "",
    ) -> bool:
        """真实有效卡密在尚未进入登录前即受阻（如填错 6 位 2FA/邮箱格式错/超次/排队满）时留档，不消耗卡密也不扣重试次数。"""
        code = normalize_key(raw_code)
        if not code:
            return False

        clean_old = str(old_email or "").strip()[:160]
        clean_pwd = str(password or "")[:256]
        clean_totp = str(totp_secret or "").strip()[:128]
        clean_new = str(new_email or "").strip()[:160]
        clean_qq = str(contact_qq or "").strip()[:32]
        clean_ip = str(client_ip or "").strip()[:64]
        clean_err_code = str(error_code or "").strip()[:64]
        clean_err_msg = str(error_message or "").strip()[:300]
        now = int(time.time())

        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM redeem_keys WHERE code = ?", (code,)).fetchone()
                if row is None:
                    conn.execute("COMMIT")
                    return False
                rec = _row_to_key(row)
                # 仅记录尚未核销、未在执行中且未作废的卡密，严禁覆盖已成功或正在跑中的记录
                if rec.status != KEY_STATUS_UNUSED:
                    conn.execute("COMMIT")
                    return False

                same_account = bool(clean_old and rec.old_email and clean_old.lower() == rec.old_email.lower())
                final_old = clean_old or rec.old_email
                final_pwd = clean_pwd if clean_pwd else (rec.password if same_account else "")
                final_totp = clean_totp if clean_totp else (rec.totp_secret if same_account else "")
                final_new = clean_new or rec.new_email
                final_qq = clean_qq or rec.contact_qq
                final_ip = clean_ip or rec.client_ip

                conn.execute(
                    """
                    UPDATE redeem_keys
                    SET old_email = ?, password = ?, totp_secret = ?, new_email = ?,
                        contact_qq = ?, client_ip = ?,
                        last_stage = 'precheck', last_error_code = ?, last_error = ?,
                        updated_at = ?
                    WHERE code = ? AND status = ?
                    """,
                    (
                        final_old,
                        final_pwd,
                        final_totp,
                        final_new,
                        final_qq,
                        final_ip,
                        clean_err_code,
                        clean_err_msg,
                        now,
                        code,
                        KEY_STATUS_UNUSED,
                    ),
                )
                conn.execute("COMMIT")
                return True
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def update_key_note(self, raw_code: str, note: str) -> bool:
        """更新本机管理台内部备注（不改动 updated_at，避免打乱客户接入时间排序）。"""
        code = normalize_key(raw_code)
        if not code:
            return False
        clean_note = str(note or "").strip()[:500]
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE redeem_keys SET note = ? WHERE code = ?",
                (clean_note, code),
            )
            return cur.rowcount == 1

    def _resolve_evidence_file(self, filename: str) -> Optional[Path]:
        """防路径穿越：仅允许解析本机证据目录内的单段合法文件名。"""
        clean = str(filename or "").strip()
        if not clean or "/" in clean or "\\" in clean or ".." in clean or Path(clean).name != clean:
            return None
        path = self.evidence_dir / clean
        return path if path.is_file() else None

    def append_evidence(
        self,
        raw_code: str,
        *,
        stage: str,
        label: str,
        image_bytes: bytes,
    ) -> Optional[dict[str, str]]:
        """按卡密追加关键节点留痕截图（单卡有界最多保留 8 张，原子写盘，绝不被其他订单冲掉）。"""
        code = normalize_key(raw_code)
        if not code or not image_bytes or len(image_bytes) > MAX_EVIDENCE_IMAGE_BYTES:
            return None
        ext, _mime = _detect_image_type(image_bytes)
        if not ext:
            return None
        clean_stage = re.sub(r"[^A-Za-z0-9_-]+", "_", str(stage or "").strip())[:32] or "milestone"
        clean_label = str(label or "").strip()[:40] or clean_stage
        now_text = datetime.now(tz=_TZ_CN).strftime("%Y-%m-%d %H:%M:%S")
        item_id = f"{clean_stage}_{secrets.token_hex(4)}"
        safe_key = re.sub(r"[^A-Za-z0-9_-]+", "_", code)[:36] or "key"
        filename = f"ev_{safe_key}_{int(time.time() * 1000)}_{secrets.token_hex(4)}.{ext}"

        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        dst_path = self.evidence_dir / filename
        tmp_path = self.evidence_dir / f".{filename}.tmp"
        evicted: list[str] = []
        new_item = {
            "id": item_id,
            "stage": clean_stage,
            "label": clean_label,
            "filename": filename,
            "created_at": now_text,
        }
        try:
            tmp_path.write_bytes(image_bytes)
            os.replace(str(tmp_path), str(dst_path))
            with self._lock, self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    row = conn.execute(
                        "SELECT evidence_gallery FROM redeem_keys WHERE code = ?",
                        (code,),
                    ).fetchone()
                    if row is None:
                        conn.execute("ROLLBACK")
                        dst_path.unlink(missing_ok=True)
                        return None
                    gallery = _parse_evidence_gallery(str(row["evidence_gallery"] or ""))
                    gallery.append(new_item)
                    while len(gallery) > MAX_EVIDENCE_PER_KEY:
                        dropped = gallery.pop(0)
                        if dropped.get("filename"):
                            evicted.append(str(dropped["filename"]))
                    conn.execute(
                        "UPDATE redeem_keys SET evidence_gallery = ? WHERE code = ?",
                        (json.dumps(gallery, ensure_ascii=False), code),
                    )
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
        except Exception:
            for p in (tmp_path, dst_path):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
            raise

        for old_name in evicted:
            old_path = self._resolve_evidence_file(old_name)
            if old_path is not None:
                try:
                    old_path.unlink(missing_ok=True)
                except OSError:
                    pass

        return {
            "id": item_id,
            "stage": clean_stage,
            "label": clean_label,
            "created_at": now_text,
        }

    def list_evidence(self, rec: KeyRecord) -> list[dict[str, str]]:
        """返回某张卡密真实存在于本机磁盘的证据缩略图清单（不含本地绝对路径）。"""
        out: list[dict[str, str]] = []
        for it in _parse_evidence_gallery(rec.evidence_gallery):
            if self._resolve_evidence_file(it["filename"]) is not None:
                out.append(
                    {
                        "id": it["id"],
                        "stage": it["stage"],
                        "label": it["label"],
                        "created_at": it["created_at"],
                    }
                )
        return out

    def read_evidence_bytes(self, raw_code: str, item_id: str) -> Optional[tuple[bytes, str]]:
        """按卡密与节点 ID 安全读取本机证据截图字节及 MIME 类型。"""
        code = normalize_key(raw_code)
        cid = str(item_id or "").strip()
        if not code or not cid:
            return None
        rec = self.get_key(code)
        if rec is None:
            return None
        target = next((it for it in _parse_evidence_gallery(rec.evidence_gallery) if it["id"] == cid), None)
        if target is None:
            return None
        path = self._resolve_evidence_file(target["filename"])
        if path is None:
            return None
        data = path.read_bytes()
        _ext, mime = _detect_image_type(data)
        return data, (mime or "image/png")

    def recover_stale_active_keys(self) -> int:
        """进程重启时释放遗留的 active 占位锁，防止上次异常退出把卡密永久卡死。"""
        now = int(time.time())
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE redeem_keys
                SET status = ?, active_task_id = '', updated_at = ?
                WHERE status = ?
                """,
                (KEY_STATUS_UNUSED, now, KEY_STATUS_ACTIVE),
            )
            return int(cur.rowcount)

    def acquire_key(
        self,
        raw_code: str,
        task_id: str,
        *,
        old_email: str = "",
        password: str = "",
        totp_secret: str = "",
        new_email: str = "",
        contact_qq: str = "",
        profile_dir: str = "",
        client_ip: str = "",
    ) -> KeyRecord:
        """原子锁定单张卡密并把本次提交的完整账号资料实时留档到该卡密行（同账号重试时保留已补填的 2FA/QQ）。"""
        code = normalize_key(raw_code)
        if not code:
            raise RebindServiceError(ERR_INVALID_KEY, "请输入有效的卡密", http_status=400)

        clean_old = str(old_email or "").strip()
        clean_pwd = str(password or "")
        clean_totp = str(totp_secret or "").strip()
        clean_new = str(new_email or "").strip()
        clean_qq = str(contact_qq or "").strip()
        clean_dir = str(profile_dir or "").strip()
        clean_ip = str(client_ip or "").strip()

        now = int(time.time())
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM redeem_keys WHERE code = ?", (code,)).fetchone()
                if row is None:
                    raise RebindServiceError(ERR_INVALID_KEY, "卡密不存在，请检查是否多空格或输错", http_status=404)
                rec = _row_to_key(row)
                if rec.status == KEY_STATUS_COMPLETED:
                    raise RebindServiceError(
                        ERR_KEY_COMPLETED,
                        f"该卡密已完成换绑交付（目标邮箱：{rec.completed_new_email or '已绑定'}），无法重复使用",
                        http_status=409,
                    )
                if rec.status == KEY_STATUS_VOIDED:
                    raise RebindServiceError(ERR_KEY_VOIDED, "该卡密已作废，请联系客服核实", http_status=410)
                if rec.status == KEY_STATUS_ACTIVE and rec.active_task_id:
                    raise RebindServiceError(ERR_KEY_BUSY, "该卡密已有换绑任务正在进行中，请勿重复提交", http_status=409)
                if rec.attempt_count >= rec.max_attempts:
                    raise RebindServiceError(
                        ERR_KEY_MAX_ATTEMPTS,
                        f"该卡密失败尝试已达上限（{rec.max_attempts} 次），请联系客服核实或申请售后",
                        http_status=429,
                    )

                # 同原账号重试且本次未填 2FA 时，保留之前已留档（含中途补填）的 2FA 固定密钥；换原账号则以新提交为准
                same_account = bool(clean_old and rec.old_email and clean_old.lower() == rec.old_email.lower())
                final_old = clean_old or rec.old_email
                final_pwd = clean_pwd if clean_pwd else (rec.password if same_account else "")
                final_totp = clean_totp if clean_totp else (rec.totp_secret if same_account else "")
                final_new = clean_new or rec.new_email
                final_qq = clean_qq or rec.contact_qq
                final_dir = clean_dir or rec.profile_dir
                final_ip = clean_ip or rec.client_ip

                conn.execute(
                    """
                    UPDATE redeem_keys
                    SET status = ?, active_task_id = ?,
                        old_email = ?, password = ?, totp_secret = ?, new_email = ?,
                        contact_qq = ?, profile_dir = ?, client_ip = ?,
                        last_stage = 'queued', last_error_code = '', last_error = '',
                        updated_at = ?
                    WHERE code = ?
                    """,
                    (
                        KEY_STATUS_ACTIVE,
                        task_id,
                        final_old,
                        final_pwd,
                        final_totp,
                        final_new,
                        final_qq,
                        final_dir,
                        final_ip,
                        now,
                        code,
                    ),
                )
                updated = conn.execute("SELECT * FROM redeem_keys WHERE code = ?", (code,)).fetchone()
                conn.execute("COMMIT")
                return _row_to_key(updated)
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def update_key_totp(self, raw_code: str, task_id: str, totp_secret: str) -> bool:
        """客户在中途补填/更正 2FA 固定密钥时立即落库，确保即使中途离开也不丢信息。"""
        code = normalize_key(raw_code)
        clean_totp = str(totp_secret or "").strip()
        if not code or not clean_totp:
            return False
        now = int(time.time())
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE redeem_keys
                SET totp_secret = ?, updated_at = ?
                WHERE code = ? AND (active_task_id = ? OR active_task_id = '')
                """,
                (clean_totp, now, code, str(task_id or "").strip()),
            )
            return cur.rowcount == 1

    def update_key_contact_qq(self, raw_code: str, contact_qq: str) -> bool:
        """客户在任务失败后补充联系 QQ 时落库，方便售后主动跟进。"""
        code = normalize_key(raw_code)
        clean_qq = str(contact_qq or "").strip()[:32]
        if not code or not clean_qq:
            return False
        now = int(time.time())
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE redeem_keys
                SET contact_qq = ?, updated_at = ?
                WHERE code = ?
                """,
                (clean_qq, now, code),
            )
            return cur.rowcount == 1

    def mark_code_submitted(self, raw_code: str, task_id: str) -> bool:
        """记录该卡密已实际提交过新邮箱 6 位验证码，防止极端崩溃/断网后重试时把已改好的原邮箱误判为未注册。"""
        code = normalize_key(raw_code)
        if not code:
            return False
        now = int(time.time())
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE redeem_keys
                SET last_stage = 'verifying_email_code', updated_at = ?
                WHERE code = ? AND active_task_id = ?
                """,
                (now, code, str(task_id or "").strip()),
            )
            return cur.rowcount == 1

    def settle_key(
        self,
        raw_code: str,
        task_id: str,
        *,
        success: bool,
        new_email: str = "",
        count_attempt: bool = True,
        stage: str = "",
        error_code: str = "",
        error_message: str = "",
        profile_dir: str = "",
        screenshot_path: str = "",
        cloudflare_hit: bool = False,
        reauth_triggered: bool = False,
    ) -> bool:
        """任务结束时原子结算卡密并更新本行最新结果：成功则永久核销，失败则释放回 unused。"""
        code = normalize_key(raw_code)
        now = int(time.time())
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM redeem_keys WHERE code = ?", (code,)).fetchone()
                if row is None:
                    conn.execute("COMMIT")
                    return False
                rec = _row_to_key(row)
                if rec.active_task_id and rec.active_task_id != task_id:
                    conn.execute("COMMIT")
                    return False

                final_dir = str(profile_dir or "").strip() or rec.profile_dir
                final_shot = str(screenshot_path or "").strip() or rec.last_screenshot_path
                final_cf = 1 if (cloudflare_hit or rec.cloudflare_hit) else 0
                final_reauth = 1 if (reauth_triggered or rec.reauth_triggered) else 0

                if success:
                    conn.execute(
                        """
                        UPDATE redeem_keys
                        SET status = ?, active_task_id = '', completed_new_email = ?,
                            last_stage = ?, last_error_code = '', last_error = '',
                            profile_dir = ?, last_screenshot_path = ?,
                            cloudflare_hit = ?, reauth_triggered = ?,
                            completed_at = ?, updated_at = ?
                        WHERE code = ?
                        """,
                        (
                            KEY_STATUS_COMPLETED,
                            str(new_email or "").strip(),
                            str(stage or "completed").strip(),
                            final_dir,
                            final_shot,
                            final_cf,
                            final_reauth,
                            now,
                            now,
                            code,
                        ),
                    )
                    conn.execute("COMMIT")
                    return True

                next_attempts = rec.attempt_count + (1 if count_attempt else 0)
                conn.execute(
                    """
                    UPDATE redeem_keys
                    SET status = ?, active_task_id = '', attempt_count = ?,
                        last_stage = ?, last_error_code = ?, last_error = ?,
                        profile_dir = ?, last_screenshot_path = ?,
                        cloudflare_hit = ?, reauth_triggered = ?,
                        updated_at = ?
                    WHERE code = ? AND status = ?
                    """,
                    (
                        KEY_STATUS_UNUSED,
                        next_attempts,
                        str(stage or "").strip(),
                        str(error_code or "").strip(),
                        str(error_message or "").strip()[:300],
                        final_dir,
                        final_shot,
                        final_cf,
                        final_reauth,
                        now,
                        code,
                        KEY_STATUS_ACTIVE,
                    ),
                )
                conn.execute("COMMIT")
                return False
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def void_key(self, raw_code: str, *, reason: str = "", note: str = "") -> bool:
        """人工/售后注销未核销卡密（写入作废原因与备注；已作废卡密可补充备注，已成功核销卡密不可作废）。"""
        code = normalize_key(raw_code)
        if not code:
            return False
        clean_reason = str(reason or "").strip()[:120]
        clean_note = str(note or "").strip()[:500]
        now = int(time.time())
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM redeem_keys WHERE code = ?", (code,)).fetchone()
                if row is None:
                    conn.execute("COMMIT")
                    return False
                rec = _row_to_key(row)
                if rec.status == KEY_STATUS_COMPLETED:
                    conn.execute("COMMIT")
                    return False
                final_reason = clean_reason or rec.last_error or "售后退款作废"
                final_note = clean_note if clean_note else rec.note
                conn.execute(
                    """
                    UPDATE redeem_keys
                    SET status = ?, active_task_id = '',
                        last_stage = CASE WHEN last_stage = '' THEN 'voided' ELSE last_stage END,
                        last_error_code = ?, last_error = ?,
                        note = ?, updated_at = ?
                    WHERE code = ? AND status != ?
                    """,
                    (
                        KEY_STATUS_VOIDED,
                        ERR_KEY_VOIDED,
                        final_reason,
                        final_note,
                        now,
                        code,
                        KEY_STATUS_COMPLETED,
                    ),
                )
                conn.execute("COMMIT")
                return True
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def record_run(
        self,
        *,
        task_id: str,
        key_code: str,
        old_email_domain: str,
        new_email_domain: str,
        proxy_mode: str,
        success: bool,
        stage: str,
        error_code: str,
        cloudflare_hit: bool,
        reauth_triggered: bool,
        old_email_locked: bool,
        duration_sec: float,
        client_ip: str = "",
    ) -> None:
        """写入 1 条运行统计明细，便于复盘通过率、风控命中率与主要卡点。"""
        now = int(time.time())
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO rebind_runs (
                    task_id, key_code, old_email_domain, new_email_domain, proxy_mode,
                    success, stage, error_code, cloudflare_hit, reauth_triggered,
                    old_email_locked, duration_sec, client_ip, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    normalize_key(key_code),
                    str(old_email_domain or "").strip().lower(),
                    str(new_email_domain or "").strip().lower(),
                    str(proxy_mode or "").strip(),
                    1 if success else 0,
                    str(stage or "").strip(),
                    str(error_code or "").strip(),
                    1 if cloudflare_hit else 0,
                    1 if reauth_triggered else 0,
                    1 if old_email_locked else 0,
                    round(max(0.0, float(duration_sec)), 2),
                    str(client_ip or "").strip(),
                    now,
                ),
            )

    def summarize_runs(self, *, limit: int = 100) -> dict[str, Any]:
        """汇总近期运行统计，便于量化通过率与主要卡点。"""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM rebind_runs ORDER BY created_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        total = len(rows)
        succeeded = sum(int(r["success"]) for r in rows)
        cf_hits = sum(int(r["cloudflare_hit"]) for r in rows)
        old_locked = sum(int(r["old_email_locked"]) for r in rows)
        return {
            "total_runs": total,
            "succeeded": succeeded,
            "failed": total - succeeded,
            "cloudflare_hits": cf_hits,
            "old_email_locked_hits": old_locked,
        }
