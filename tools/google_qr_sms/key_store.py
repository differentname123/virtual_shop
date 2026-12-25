"""Isolated SQLite access-key & SMS dispatch ledger for ``tools/google_qr_sms``.

Single responsibility: manage independent access keys (prefix ``GQ-``), login audit
records (inherited cleanly from ``tools.google_login.key_store.KeyStore``), and Step-2
short-link parse / SMS send logs in its own physically isolated database
(``logs/google_qr_sms_audit.db``).
"""

from __future__ import annotations

import argparse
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
    KeyRejectedError,
    KeyStore,
    _now_iso,
)

qr_sms_audit_logger = setup_logger(app_name="google_qr_sms_audit")

DEFAULT_QR_SMS_DB_PATH = DEFAULT_LOG_DIR / "google_qr_sms_audit.db"
DEFAULT_QR_SMS_KEY_PREFIX = "GQ"
DEFAULT_QR_SMS_PROFILE_BASE_DIR = r"W:\temp\google_qr_sms_accounts"
DEFAULT_US_PROXY_URL = "http://127.0.0.1:7891"
# Default cap on paid SMS sends per key so a single leaked key cannot drain TextVerified balance.
DEFAULT_MAX_SMS_SENDS = 3


class QrSmsKeyStore(KeyStore):
    """Physically isolated key store for English US login + short-link SMS dispatch."""

    def __init__(
        self,
        db_path: Union[str, Path] = DEFAULT_QR_SMS_DB_PATH,
        *,
        audit_log: Optional[logging.Logger] = None,
    ) -> None:
        super().__init__(db_path=db_path, audit_log=audit_log or qr_sms_audit_logger)

    def _init_schema(self) -> None:
        super()._init_schema()
        with self._lock:
            with self._connect() as conn:
                existing_cols = {
                    str(r["name"])
                    for r in conn.execute("PRAGMA table_info(access_keys)").fetchall()
                }
                for col_name, col_def in (
                    ("max_sms_sends", f"INTEGER NOT NULL DEFAULT {DEFAULT_MAX_SMS_SENDS}"),
                    ("used_sms_sends", "INTEGER NOT NULL DEFAULT 0"),
                ):
                    if col_name not in existing_cols:
                        conn.execute(f"ALTER TABLE access_keys ADD COLUMN {col_name} {col_def}")

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS sms_dispatch_logs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        created_at TEXT NOT NULL,
                        access_key TEXT NOT NULL,
                        action TEXT NOT NULL,
                        short_url TEXT NOT NULL DEFAULT '',
                        recipient TEXT NOT NULL DEFAULT '',
                        target_kind TEXT NOT NULL DEFAULT '',
                        sms_body TEXT NOT NULL DEFAULT '',
                        reservation_id TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL,
                        message TEXT NOT NULL DEFAULT '',
                        client_ip TEXT NOT NULL DEFAULT ''
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_sms_dispatch_key ON sms_dispatch_logs(access_key, created_at DESC)"
                )

    def create_keys(
        self,
        count: int = 10,
        *,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        max_sms_sends: int = DEFAULT_MAX_SMS_SENDS,
        note: str = "",
        prefix: str = DEFAULT_QR_SMS_KEY_PREFIX,
        custom_keys: Optional[Sequence[str]] = None,
    ) -> List[str]:
        created = super().create_keys(
            count=count,
            max_attempts=max_attempts,
            note=note,
            prefix=prefix,
            custom_keys=custom_keys,
        )
        sms_limit = max(1, int(max_sms_sends))
        if created and sms_limit != DEFAULT_MAX_SMS_SENDS:
            with self._lock:
                with self._connect() as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        for key in created:
                            conn.execute(
                                "UPDATE access_keys SET max_sms_sends = ? WHERE access_key = ?",
                                (sms_limit, key),
                            )
                        conn.execute("COMMIT")
                    except Exception:
                        conn.execute("ROLLBACK")
                        raise
        return created

    def check_key_for_sms(
        self,
        access_key: str,
        *,
        require_quota: bool = False,
        client_ip: str = "",
    ) -> Dict[str, Any]:
        """Validate access key for Step-2 parse/send without coupling to Step-1 login state."""
        clean_key = str(access_key or "").strip()
        if not clean_key:
            raise KeyRejectedError(400, "请输入访问密钥")

        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT access_key, status, bound_email, max_sms_sends, used_sms_sends FROM access_keys WHERE access_key = ?",
                    (clean_key,),
                ).fetchone()

        if row is None:
            self._audit_logger.warning(f"[Audit/SMS拒绝] 无效密钥尝试 | ip={client_ip or '-'}")
            raise KeyRejectedError(403, "访问密钥不存在或输入错误")

        status = str(row["status"] or "")
        if status == "revoked":
            raise KeyRejectedError(403, "该授权密钥已失效或停用")

        max_sends = int(row["max_sms_sends"] or DEFAULT_MAX_SMS_SENDS)
        used_sends = int(row["used_sms_sends"] or 0)
        remaining = max(0, max_sends - used_sends)
        if require_quota and remaining <= 0:
            raise KeyRejectedError(403, "该密钥的短信发送次数已用尽")

        return {
            "access_key": clean_key,
            "status": status,
            "bound_email": str(row["bound_email"] or ""),
            "max_sms_sends": max_sends,
            "used_sms_sends": used_sends,
            "remaining_sms_sends": remaining,
        }

    def get_latest_profile_dir(self, access_key: str) -> Dict[str, str]:
        """Return the most recent succeeded Step-1 Chrome profile directory for ``access_key``."""
        clean_key = str(access_key or "").strip()
        if not clean_key:
            return {}
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT profile_dir, email, status, created_at
                    FROM verify_logs
                    WHERE access_key = ? AND status = 'success' AND profile_dir != ''
                    ORDER BY created_at DESC
                    LIMIT 1
                    """,
                    (clean_key,),
                ).fetchone()
        if row is None:
            return {}
        return {
            "profile_dir": str(row["profile_dir"] or "").strip(),
            "email": str(row["email"] or "").strip(),
            "login_status": str(row["status"] or "").strip(),
        }

    def record_sms_dispatch(
        self,
        access_key: str,
        *,
        action: str,  # "parse" | "send"
        status: str,  # "ok" | "rejected" | "failed"
        short_url: str = "",
        recipient: str = "",
        target_kind: str = "",
        sms_body: str = "",
        reservation_id: str = "",
        message: str = "",
        client_ip: str = "",
        consume_quota: bool = False,
    ) -> int:
        """Record a Step-2 parse/send event and atomically deduct SMS quota ONLY when ``consume_quota=True``."""
        clean_key = str(access_key or "").strip()
        now = _now_iso()
        remaining = 0
        with self._lock:
            with self._connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    if consume_quota:
                        conn.execute(
                            """
                            UPDATE access_keys
                            SET used_sms_sends = used_sms_sends + 1, updated_at = ?
                            WHERE access_key = ?
                            """,
                            (now, clean_key),
                        )
                    conn.execute(
                        """
                        INSERT INTO sms_dispatch_logs (
                            created_at, access_key, action, short_url, recipient,
                            target_kind, sms_body, reservation_id, status, message, client_ip
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            now,
                            clean_key,
                            str(action),
                            str(short_url or ""),
                            str(recipient or ""),
                            str(target_kind or ""),
                            str(sms_body or ""),
                            str(reservation_id or ""),
                            str(status),
                            str(message or ""),
                            str(client_ip or ""),
                        ),
                    )
                    row = conn.execute(
                        "SELECT max_sms_sends, used_sms_sends FROM access_keys WHERE access_key = ?",
                        (clean_key,),
                    ).fetchone()
                    if row is not None:
                        remaining = max(0, int(row["max_sms_sends"]) - int(row["used_sms_sends"]))
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise

        self._audit_logger.info(
            f"[Audit/SMS-{action}] key={clean_key} | status={status} | recipient={recipient or '-'} "
            f"| kind={target_kind or '-'} | consume={consume_quota} | rem={remaining} | ip={client_ip or '-'}"
        )
        return remaining


def _cli() -> int:
    parser = argparse.ArgumentParser(description="tools/google_qr_sms 独立密钥台账管理")
    parser.add_argument("--generate", type=int, default=0, help="批量生成 N 个新密钥（前缀 GQ-）")
    parser.add_argument("--max-attempts", type=int, default=DEFAULT_MAX_ATTEMPTS, help="单码登录最大尝试次数")
    parser.add_argument("--max-sms-sends", type=int, default=DEFAULT_MAX_SMS_SENDS, help="单码短信发送最大次数")
    parser.add_argument("--note", default="", help="备注")
    parser.add_argument("--list", action="store_true", help="查看所有密钥")
    parser.add_argument("--inspect", default="", help="查看指定密钥详情")
    args = parser.parse_args()

    store = QrSmsKeyStore()
    if args.generate > 0:
        keys = store.create_keys(
            args.generate,
            max_attempts=args.max_attempts,
            max_sms_sends=args.max_sms_sends,
            note=args.note,
        )
        for k in keys:
            print(k)
        return 0
    if args.inspect:
        info = store.inspect_key(args.inspect)
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0
    if args.list:
        print(json.dumps(store.list_keys(limit=50), ensure_ascii=False, indent=2))
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
