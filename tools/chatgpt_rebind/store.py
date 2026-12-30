# -*- coding: utf-8 -*-
"""卡密状态与脱敏执行统计 SQLite 持久化层。

单一职责：
1. 管理 `redeem_keys` 卡密原子状态（仅最终换绑成功才核销；异常/失败释放供重试）；
2. 记录 `rebind_runs` 脱敏实证统计（严禁写入任何账号密码或 2FA 密钥明文）。

不包含任何浏览器、网络或 Web 路由逻辑。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import secrets
import sqlite3
import threading
import time
from typing import Any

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


@dataclass(frozen=True)
class KeyRecord:
    """单张换绑卡密持久化记录。"""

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


def normalize_key(raw: str) -> str:
    return str(raw or "").strip().upper()


def _row_to_key(row: sqlite3.Row) -> KeyRecord:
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
    )


class RebindStore:
    """基于 SQLite WAL 的线程安全卡密与脱敏运行记录存储。"""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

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
                    updated_at INTEGER NOT NULL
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

    def list_keys(self, *, limit: int = 50) -> list[KeyRecord]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM redeem_keys ORDER BY created_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
            return [_row_to_key(r) for r in rows]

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

    def acquire_key(self, raw_code: str, task_id: str) -> KeyRecord:
        """原子锁定单张卡密供本次任务使用；无效/已核销/占用中/超上限均 Fail-Closed 抛错。"""
        code = normalize_key(raw_code)
        if not code:
            raise RebindServiceError(ERR_INVALID_KEY, "请输入有效的卡密", http_status=400)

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

                conn.execute(
                    """
                    UPDATE redeem_keys
                    SET status = ?, active_task_id = ?, updated_at = ?
                    WHERE code = ?
                    """,
                    (KEY_STATUS_ACTIVE, task_id, now, code),
                )
                updated = conn.execute("SELECT * FROM redeem_keys WHERE code = ?", (code,)).fetchone()
                conn.execute("COMMIT")
                return _row_to_key(updated)
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def settle_key(
        self,
        raw_code: str,
        task_id: str,
        *,
        success: bool,
        new_email: str = "",
        count_attempt: bool = True,
    ) -> bool:
        """任务结束时原子结算卡密：成功则永久核销，失败则释放回 unused 供重试（仅记失败尝试次数）。"""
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

                if success:
                    conn.execute(
                        """
                        UPDATE redeem_keys
                        SET status = ?, active_task_id = '', completed_new_email = ?,
                            completed_at = ?, updated_at = ?
                        WHERE code = ?
                        """,
                        (KEY_STATUS_COMPLETED, str(new_email or "").strip(), now, now, code),
                    )
                    conn.execute("COMMIT")
                    return True

                next_attempts = rec.attempt_count + (1 if count_attempt else 0)
                conn.execute(
                    """
                    UPDATE redeem_keys
                    SET status = ?, active_task_id = '', attempt_count = ?, updated_at = ?
                    WHERE code = ? AND status = ?
                    """,
                    (KEY_STATUS_UNUSED, next_attempts, now, code, KEY_STATUS_ACTIVE),
                )
                conn.execute("COMMIT")
                return False
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def void_key(self, raw_code: str, *, note: str = "") -> bool:
        """人工/售后作废未核销卡密。"""
        code = normalize_key(raw_code)
        now = int(time.time())
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE redeem_keys
                SET status = ?, active_task_id = '', note = CASE WHEN ? != '' THEN ? ELSE note END, updated_at = ?
                WHERE code = ? AND status != ?
                """,
                (KEY_STATUS_VOIDED, note.strip(), note.strip(), now, code, KEY_STATUS_COMPLETED),
            )
            return cur.rowcount == 1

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
        """写入 1 条纯脱敏运行统计（严禁包含任何完整邮箱、密码或 2FA 密钥）。"""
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
        """汇总近期脱敏实证统计，便于量化通过率与主要卡点。"""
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
