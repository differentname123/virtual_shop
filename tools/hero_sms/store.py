"""卡密、接码明细、服务来源配置与行情观测日志 SQLite 持久化层。

单一职责：管理 SQLite WAL 原子读写，包含 4 张职责清晰的小表：
1. redeem_codes:      卡密状态与绑定商品；
2. activations:       每笔上游取号明细（含来源上游 provider、国家码、国家名、人民币成本）；
3. plan_settings:     管理员在后台实时调整的“每个服务允许采购的上游来源 + 封顶价”；
4. market_snapshots:  定时行情雷达落盘的核心观测日志（全网理论第1名 vs 实际可买第1名）。
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# 剔除易混淆字符（0/O、1/I），便于买家手动输入卡密
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


@dataclass(frozen=True)
class RedeemCodeRecord:
    """单张接码卡密记录。"""

    code: str
    plan_id: str
    status: str  # unused | active | completed | expired | voided
    max_swaps: int
    swap_count: int
    active_activation_id: str
    sms_code: str
    sms_text: str
    note: str
    first_used_at: int
    created_at: int
    completed_at: int
    updated_at: int
    void_reason: str = ""
    admin_note: str = ""


@dataclass(frozen=True)
class ActivationRecord:
    """单次向上游申请的号码记录。"""

    activation_id: str
    code: str
    service: str
    country_id: int
    operator: str
    phone_full: str
    dial_code: str
    phone_local: str
    cost_usd: float
    status: str  # waiting | received | cancelled | expired
    sms_code: str
    sms_text: str
    client_ip: str
    created_at: int
    expires_at: int
    updated_at: int
    provider: str = "hero_sms"
    country_code: str = ""
    country_name: str = ""
    cost_cny: float = 0.0
    raw_meta_json: str = "{}"


@dataclass(frozen=True)
class PlanOverrideRecord:
    """管理页保存的单个服务采购来源覆盖配置。"""

    plan_id: str
    allowed_providers: tuple[str, ...]
    max_price_cny: float
    updated_at: int


def normalize_code(raw: str) -> str:
    return str(raw or "").strip().upper()


def _row_to_code(row: sqlite3.Row) -> RedeemCodeRecord:
    keys = row.keys()
    return RedeemCodeRecord(
        code=row["code"],
        plan_id=row["plan_id"],
        status=row["status"],
        max_swaps=int(row["max_swaps"]),
        swap_count=int(row["swap_count"]),
        active_activation_id=row["active_activation_id"],
        sms_code=row["sms_code"],
        sms_text=row["sms_text"],
        note=row["note"],
        first_used_at=int(row["first_used_at"]),
        created_at=int(row["created_at"]),
        completed_at=int(row["completed_at"]),
        updated_at=int(row["updated_at"]),
        void_reason=str(row["void_reason"]) if "void_reason" in keys else "",
        admin_note=str(row["admin_note"]) if "admin_note" in keys else "",
    )


def _row_to_activation(row: sqlite3.Row) -> ActivationRecord:
    keys = row.keys()
    return ActivationRecord(
        activation_id=row["activation_id"],
        code=row["code"],
        service=row["service"],
        country_id=int(row["country_id"]),
        operator=row["operator"],
        phone_full=row["phone_full"],
        dial_code=row["dial_code"],
        phone_local=row["phone_local"],
        cost_usd=float(row["cost_usd"]),
        status=row["status"],
        sms_code=row["sms_code"],
        sms_text=row["sms_text"],
        client_ip=row["client_ip"],
        created_at=int(row["created_at"]),
        expires_at=int(row["expires_at"]),
        updated_at=int(row["updated_at"]),
        provider=str(row["provider"]) if "provider" in keys else "hero_sms",
        country_code=str(row["country_code"]) if "country_code" in keys else "",
        country_name=str(row["country_name"]) if "country_name" in keys else "",
        cost_cny=float(row["cost_cny"]) if "cost_cny" in keys else 0.0,
        raw_meta_json=str(row["raw_meta_json"]) if "raw_meta_json" in keys else "{}",
    )


class SmsStore:
    """基于 SQLite WAL 的线程安全持久化层。"""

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
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS redeem_codes (
                    code TEXT PRIMARY KEY,
                    plan_id TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'unused',
                    max_swaps INTEGER NOT NULL DEFAULT 5,
                    swap_count INTEGER NOT NULL DEFAULT 0,
                    active_activation_id TEXT NOT NULL DEFAULT '',
                    sms_code TEXT NOT NULL DEFAULT '',
                    sms_text TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    void_reason TEXT NOT NULL DEFAULT '',
                    admin_note TEXT NOT NULL DEFAULT '',
                    first_used_at INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    completed_at INTEGER NOT NULL DEFAULT 0,
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS activations (
                    activation_id TEXT PRIMARY KEY,
                    code TEXT NOT NULL,
                    service TEXT NOT NULL,
                    country_id INTEGER NOT NULL DEFAULT 0,
                    operator TEXT NOT NULL DEFAULT '',
                    phone_full TEXT NOT NULL,
                    dial_code TEXT NOT NULL DEFAULT '',
                    phone_local TEXT NOT NULL DEFAULT '',
                    cost_usd REAL NOT NULL DEFAULT 0.0,
                    status TEXT NOT NULL DEFAULT 'waiting',
                    sms_code TEXT NOT NULL DEFAULT '',
                    sms_text TEXT NOT NULL DEFAULT '',
                    client_ip TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    provider TEXT NOT NULL DEFAULT 'hero_sms',
                    country_code TEXT NOT NULL DEFAULT '',
                    country_name TEXT NOT NULL DEFAULT '',
                    cost_cny REAL NOT NULL DEFAULT 0.0,
                    raw_meta_json TEXT NOT NULL DEFAULT '{}',
                    FOREIGN KEY (code) REFERENCES redeem_codes(code)
                );

                CREATE TABLE IF NOT EXISTS plan_settings (
                    plan_id TEXT PRIMARY KEY,
                    allowed_providers_json TEXT NOT NULL,
                    max_price_cny REAL NOT NULL,
                    updated_at INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS market_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sampled_at INTEGER NOT NULL,
                    plan_id TEXT NOT NULL,
                    canonical_app TEXT NOT NULL,
                    theoretical_provider TEXT NOT NULL DEFAULT '',
                    theoretical_country TEXT NOT NULL DEFAULT '',
                    theoretical_rate REAL,
                    theoretical_price_cny REAL,
                    actionable_provider TEXT NOT NULL DEFAULT '',
                    actionable_country TEXT NOT NULL DEFAULT '',
                    actionable_price_cny REAL,
                    payload_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE INDEX IF NOT EXISTS idx_redeem_codes_status
                    ON redeem_codes(status, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_activations_code
                    ON activations(code, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_market_snapshots_plan_time
                    ON market_snapshots(plan_id, sampled_at DESC);
                CREATE INDEX IF NOT EXISTS idx_market_snapshots_time
                    ON market_snapshots(sampled_at DESC);
                """
            )
            # 自动兼容旧版数据库补列
            code_cols = {row["name"] for row in conn.execute("PRAGMA table_info(redeem_codes)").fetchall()}
            if "first_used_at" not in code_cols:
                conn.execute("ALTER TABLE redeem_codes ADD COLUMN first_used_at INTEGER NOT NULL DEFAULT 0")
                conn.execute(
                    """
                    UPDATE redeem_codes
                    SET first_used_at = COALESCE(
                        (SELECT MIN(created_at) FROM activations WHERE activations.code = redeem_codes.code),
                        0
                    )
                    WHERE first_used_at = 0
                    """
                )
            if "void_reason" not in code_cols:
                conn.execute("ALTER TABLE redeem_codes ADD COLUMN void_reason TEXT NOT NULL DEFAULT ''")
            if "admin_note" not in code_cols:
                conn.execute("ALTER TABLE redeem_codes ADD COLUMN admin_note TEXT NOT NULL DEFAULT ''")

            act_cols = {row["name"] for row in conn.execute("PRAGMA table_info(activations)").fetchall()}
            if "provider" not in act_cols:
                conn.execute("ALTER TABLE activations ADD COLUMN provider TEXT NOT NULL DEFAULT 'hero_sms'")
            if "country_code" not in act_cols:
                conn.execute("ALTER TABLE activations ADD COLUMN country_code TEXT NOT NULL DEFAULT ''")
            if "country_name" not in act_cols:
                conn.execute("ALTER TABLE activations ADD COLUMN country_name TEXT NOT NULL DEFAULT ''")
            if "cost_cny" not in act_cols:
                conn.execute("ALTER TABLE activations ADD COLUMN cost_cny REAL NOT NULL DEFAULT 0.0")
            if "raw_meta_json" not in act_cols:
                conn.execute("ALTER TABLE activations ADD COLUMN raw_meta_json TEXT NOT NULL DEFAULT '{}'")

    @staticmethod
    def _generate_token(prefix: str) -> str:
        # 12 位 32 进制高熵随机串（60 bit），防止枚举撞库
        chunks = ["".join(secrets.choice(_CODE_ALPHABET) for _ in range(4)) for _ in range(3)]
        return f"{prefix}-{'-'.join(chunks)}"

    def create_codes(
        self,
        plan_id: str,
        count: int = 1,
        *,
        prefix: str = "GG",
        max_swaps: int = 5,
        note: str = "",
        now: int | None = None,
    ) -> list[str]:
        if count <= 0:
            raise ValueError("发卡数量必须大于 0")
        ts = int(time.time()) if now is None else int(now)
        clean_prefix = (prefix or "GG").strip().upper()
        created: list[str] = []

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                while len(created) < count:
                    token = self._generate_token(clean_prefix)
                    try:
                        conn.execute(
                            """
                            INSERT INTO redeem_codes (
                                code, plan_id, status, max_swaps, swap_count,
                                active_activation_id, sms_code, sms_text, note,
                                first_used_at, created_at, completed_at, updated_at
                            ) VALUES (?, ?, 'unused', ?, 0, '', '', '', ?, 0, ?, 0, ?)
                            """,
                            (token, plan_id, max(0, int(max_swaps)), note.strip(), ts, ts),
                        )
                        created.append(token)
                    except sqlite3.IntegrityError:
                        continue
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()
        return created

    def get_code(self, raw_code: str) -> RedeemCodeRecord | None:
        code = normalize_code(raw_code)
        if not code:
            return None
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM redeem_codes WHERE code = ?", (code,)).fetchone()
                return _row_to_code(row) if row else None
            finally:
                conn.close()

    def get_activation(self, activation_id: str) -> ActivationRecord | None:
        aid = str(activation_id or "").strip()
        if not aid:
            return None
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM activations WHERE activation_id = ?", (aid,)).fetchone()
                return _row_to_activation(row) if row else None
            finally:
                conn.close()

    def record_new_activation(
        self,
        raw_code: str,
        *,
        activation_id: str,
        service: str,
        country_id: int = 0,
        operator: str = "",
        phone_full: str,
        dial_code: str,
        phone_local: str,
        cost_usd: float = 0.0,
        expires_at: int,
        client_ip: str = "",
        provider: str = "hero_sms",
        country_code: str = "",
        country_name: str = "",
        cost_cny: float = 0.0,
        raw_meta_json: str = "{}",
        now: int | None = None,
    ) -> tuple[RedeemCodeRecord, ActivationRecord]:
        code = normalize_code(raw_code)
        ts = int(time.time()) if now is None else int(now)

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM redeem_codes WHERE code = ?", (code,)).fetchone()
                if row is None:
                    raise KeyError(f"卡密不存在: {code}")
                if row["status"] != "unused":
                    raise ValueError(f"卡密当前状态不可绑定新号码: {row['status']}")

                conn.execute(
                    """
                    INSERT INTO activations (
                        activation_id, code, service, country_id, operator,
                        phone_full, dial_code, phone_local, cost_usd, status,
                        sms_code, sms_text, client_ip, created_at, expires_at, updated_at,
                        provider, country_code, country_name, cost_cny, raw_meta_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'waiting', '', '', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        activation_id,
                        code,
                        service,
                        int(country_id),
                        operator,
                        phone_full,
                        dial_code,
                        phone_local,
                        float(cost_usd),
                        client_ip,
                        ts,
                        int(expires_at),
                        ts,
                        str(provider or "hero_sms"),
                        str(country_code or (str(country_id) if country_id else "")),
                        str(country_name or ""),
                        float(cost_cny),
                        str(raw_meta_json or "{}"),
                    ),
                )
                conn.execute(
                    """
                    UPDATE redeem_codes
                    SET status = 'active',
                        active_activation_id = ?,
                        first_used_at = CASE WHEN first_used_at = 0 THEN ? ELSE first_used_at END,
                        updated_at = ?
                    WHERE code = ?
                    """,
                    (activation_id, ts, ts, code),
                )
                code_row = conn.execute("SELECT * FROM redeem_codes WHERE code = ?", (code,)).fetchone()
                act_row = conn.execute("SELECT * FROM activations WHERE activation_id = ?", (activation_id,)).fetchone()
                conn.execute("COMMIT")
                return _row_to_code(code_row), _row_to_activation(act_row)
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def mark_received(
        self,
        raw_code: str,
        activation_id: str,
        *,
        sms_code: str,
        sms_text: str,
        now: int | None = None,
    ) -> tuple[RedeemCodeRecord, ActivationRecord]:
        code = normalize_code(raw_code)
        ts = int(time.time()) if now is None else int(now)

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """
                    UPDATE activations
                    SET status = 'received', sms_code = ?, sms_text = ?, updated_at = ?
                    WHERE activation_id = ? AND code = ?
                    """,
                    (sms_code, sms_text, ts, activation_id, code),
                )
                conn.execute(
                    """
                    UPDATE redeem_codes
                    SET status = 'completed',
                        active_activation_id = ?,
                        sms_code = ?,
                        sms_text = ?,
                        completed_at = CASE WHEN completed_at = 0 THEN ? ELSE completed_at END,
                        updated_at = ?
                    WHERE code = ?
                    """,
                    (activation_id, sms_code, sms_text, ts, ts, code),
                )
                code_row = conn.execute("SELECT * FROM redeem_codes WHERE code = ?", (code,)).fetchone()
                act_row = conn.execute("SELECT * FROM activations WHERE activation_id = ?", (activation_id,)).fetchone()
                conn.execute("COMMIT")
                return _row_to_code(code_row), _row_to_activation(act_row)
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def mark_released(
        self,
        raw_code: str,
        activation_id: str,
        *,
        activation_status: str = "cancelled",
        increment_swap: bool = False,
        now: int | None = None,
    ) -> RedeemCodeRecord:
        if activation_status not in {"cancelled", "expired"}:
            raise ValueError(f"非法释放状态: {activation_status}")
        code = normalize_code(raw_code)
        ts = int(time.time()) if now is None else int(now)

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """
                    UPDATE activations
                    SET status = ?, updated_at = ?
                    WHERE activation_id = ? AND code = ?
                    """,
                    (activation_status, ts, activation_id, code),
                )
                conn.execute(
                    """
                    UPDATE redeem_codes
                    SET status = 'unused',
                        active_activation_id = '',
                        swap_count = swap_count + ?,
                        updated_at = ?
                    WHERE code = ? AND status = 'active'
                    """,
                    (1 if increment_swap else 0, ts, code),
                )
                row = conn.execute("SELECT * FROM redeem_codes WHERE code = ?", (code,)).fetchone()
                if row is None:
                    raise KeyError(f"卡密不存在: {code}")
                conn.execute("COMMIT")
                return _row_to_code(row)
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def mark_expired(
        self,
        raw_code: str,
        *,
        activation_id: str = "",
        now: int | None = None,
    ) -> RedeemCodeRecord:
        code = normalize_code(raw_code)
        ts = int(time.time()) if now is None else int(now)

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                if activation_id:
                    conn.execute(
                        """
                        UPDATE activations
                        SET status = 'expired', updated_at = ?
                        WHERE activation_id = ? AND code = ? AND status = 'waiting'
                        """,
                        (ts, activation_id, code),
                    )
                conn.execute(
                    """
                    UPDATE redeem_codes
                    SET status = 'expired', active_activation_id = '', updated_at = ?
                    WHERE code = ? AND status IN ('unused', 'active')
                    """,
                    (ts, code),
                )
                row = conn.execute("SELECT * FROM redeem_codes WHERE code = ?", (code,)).fetchone()
                if row is None:
                    raise KeyError(f"卡密不存在: {code}")
                conn.execute("COMMIT")
                return _row_to_code(row)
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def get_latest_activation_for_code(self, raw_code: str) -> ActivationRecord | None:
        code = normalize_code(raw_code)
        if not code:
            return None
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM activations WHERE code = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
                    (code,),
                ).fetchone()
                return _row_to_activation(row) if row else None
            finally:
                conn.close()

    def list_activations_for_code(self, raw_code: str) -> list[ActivationRecord]:
        code = normalize_code(raw_code)
        if not code:
            return []
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM activations WHERE code = ? ORDER BY created_at ASC, rowid ASC",
                    (code,),
                ).fetchall()
                return [_row_to_activation(r) for r in rows]
            finally:
                conn.close()

    def update_admin_note(
        self,
        raw_code: str,
        admin_note: str,
        *,
        append: bool = True,
        now: int | None = None,
    ) -> RedeemCodeRecord:
        code = normalize_code(raw_code)
        clean_note = str(admin_note or "").strip()[:500]
        if not clean_note:
            raise ValueError("备注内容不能为空")
        ts = int(time.time()) if now is None else int(now)

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM redeem_codes WHERE code = ?", (code,)).fetchone()
                if row is None:
                    raise KeyError(f"卡密不存在: {code}")
                prev_note = str(row["admin_note"] or "").strip() if "admin_note" in row.keys() else ""
                next_note = (f"{prev_note}\n{clean_note}" if prev_note else clean_note) if append else clean_note
                conn.execute(
                    "UPDATE redeem_codes SET admin_note = ?, updated_at = ? WHERE code = ?",
                    (next_note, ts, code),
                )
                updated = conn.execute("SELECT * FROM redeem_codes WHERE code = ?", (code,)).fetchone()
                conn.execute("COMMIT")
                return _row_to_code(updated)
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def void_code(
        self,
        raw_code: str,
        *,
        force: bool = False,
        reason: str = "",
        admin_note: str = "",
        now: int | None = None,
    ) -> RedeemCodeRecord:
        code = normalize_code(raw_code)
        ts = int(time.time()) if now is None else int(now)
        clean_reason = str(reason or "").strip()[:120]
        clean_note = str(admin_note or "").strip()[:500]

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM redeem_codes WHERE code = ?", (code,)).fetchone()
                if row is None:
                    raise KeyError(f"卡密不存在: {code}")
                already_voided = row["status"] == "voided"
                if not already_voided and not force and row["status"] in {"active", "completed"}:
                    raise ValueError(f"卡密当前为 {row['status']}，不允许直接作废（如需强制请传 force=True）")

                prev_reason = str(row["void_reason"] or "").strip() if "void_reason" in row.keys() else ""
                prev_note = str(row["admin_note"] or "").strip() if "admin_note" in row.keys() else ""
                next_reason = (prev_reason or clean_reason) if already_voided else (clean_reason or prev_reason)
                if clean_note:
                    next_note = f"{prev_note}\n{clean_note}" if prev_note else clean_note
                else:
                    next_note = prev_note

                conn.execute(
                    """
                    UPDATE redeem_codes
                    SET status = 'voided',
                        active_activation_id = '',
                        void_reason = ?,
                        admin_note = ?,
                        updated_at = ?
                    WHERE code = ?
                    """,
                    (next_reason, next_note, ts, code),
                )
                updated = conn.execute("SELECT * FROM redeem_codes WHERE code = ?", (code,)).fetchone()
                conn.execute("COMMIT")
                return _row_to_code(updated)
            except Exception:
                conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def list_codes(self, *, status: str | None = None, limit: int = 50) -> list[RedeemCodeRecord]:
        with self._lock:
            conn = self._connect()
            try:
                if status:
                    rows = conn.execute(
                        "SELECT * FROM redeem_codes WHERE status = ? ORDER BY updated_at DESC LIMIT ?",
                        (status, int(limit)),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM redeem_codes ORDER BY updated_at DESC LIMIT ?",
                        (int(limit),),
                    ).fetchall()
                return [_row_to_code(r) for r in rows]
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # 管理页控制每个服务的采购来源 & 封顶价（即时持久化，重启不丢失）
    # ------------------------------------------------------------------

    def get_plan_overrides(self) -> dict[str, PlanOverrideRecord]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM plan_settings").fetchall()
                out: dict[str, PlanOverrideRecord] = {}
                for r in rows:
                    try:
                        provs = tuple(str(x) for x in json.loads(r["allowed_providers_json"]))
                    except Exception:
                        provs = ()
                    out[r["plan_id"]] = PlanOverrideRecord(
                        plan_id=r["plan_id"],
                        allowed_providers=provs,
                        max_price_cny=float(r["max_price_cny"]),
                        updated_at=int(r["updated_at"]),
                    )
                return out
            finally:
                conn.close()

    def save_plan_override(
        self,
        plan_id: str,
        *,
        allowed_providers: list[str] | tuple[str, ...],
        max_price_cny: float,
        now: int | None = None,
    ) -> PlanOverrideRecord:
        if max_price_cny <= 0:
            raise ValueError("采购封顶价必须大于 0")
        ts = int(time.time()) if now is None else int(now)
        clean_provs = tuple(dict.fromkeys(str(p).strip().lower() for p in allowed_providers if str(p).strip()))
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO plan_settings (plan_id, allowed_providers_json, max_price_cny, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(plan_id) DO UPDATE SET
                        allowed_providers_json = excluded.allowed_providers_json,
                        max_price_cny = excluded.max_price_cny,
                        updated_at = excluded.updated_at
                    """,
                    (plan_id, json.dumps(list(clean_provs), ensure_ascii=False), float(max_price_cny), ts),
                )
            finally:
                conn.close()
        return PlanOverrideRecord(plan_id=plan_id, allowed_providers=clean_provs, max_price_cny=float(max_price_cny), updated_at=ts)

    # ------------------------------------------------------------------
    # 核心行情观测日志（零充值连续记录，供决策往哪个平台充钱）
    # ------------------------------------------------------------------

    def record_market_snapshot(
        self,
        *,
        sampled_at: int,
        plan_id: str,
        canonical_app: str,
        theoretical_provider: str,
        theoretical_country: str,
        theoretical_rate: float | None,
        theoretical_price_cny: float | None,
        actionable_provider: str,
        actionable_country: str,
        actionable_price_cny: float | None,
        payload: dict[str, Any],
    ) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO market_snapshots (
                        sampled_at, plan_id, canonical_app,
                        theoretical_provider, theoretical_country, theoretical_rate, theoretical_price_cny,
                        actionable_provider, actionable_country, actionable_price_cny,
                        payload_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        int(sampled_at),
                        plan_id,
                        canonical_app,
                        theoretical_provider,
                        theoretical_country,
                        theoretical_rate,
                        theoretical_price_cny,
                        actionable_provider,
                        actionable_country,
                        actionable_price_cny,
                        json.dumps(payload, ensure_ascii=False),
                    ),
                )
                # 有界清理：仅保留最近 30 天快照，防止长期挂机撑大数据库
                cutoff = int(sampled_at) - 30 * 86400
                conn.execute("DELETE FROM market_snapshots WHERE sampled_at < ?", (cutoff,))
            finally:
                conn.close()

    def list_market_snapshots(
        self,
        *,
        plan_id: str = "",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if plan_id:
                    rows = conn.execute(
                        "SELECT * FROM market_snapshots WHERE plan_id = ? ORDER BY sampled_at DESC, id DESC LIMIT ?",
                        (plan_id, max(1, min(200, int(limit)))),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM market_snapshots ORDER BY sampled_at DESC, id DESC LIMIT ?",
                        (max(1, min(200, int(limit))),),
                    ).fetchall()
                out: list[dict[str, Any]] = []
                for r in rows:
                    try:
                        extra = json.loads(r["payload_json"])
                    except Exception:
                        extra = {}
                    out.append(
                        {
                            "id": int(r["id"]),
                            "sampled_at": int(r["sampled_at"]),
                            "plan_id": r["plan_id"],
                            "canonical_app": r["canonical_app"],
                            "theoretical_provider": r["theoretical_provider"],
                            "theoretical_country": r["theoretical_country"],
                            "theoretical_rate": r["theoretical_rate"],
                            "theoretical_price_cny": r["theoretical_price_cny"],
                            "actionable_provider": r["actionable_provider"],
                            "actionable_country": r["actionable_country"],
                            "actionable_price_cny": r["actionable_price_cny"],
                            "payload": extra,
                        }
                    )
                return out
            finally:
                conn.close()

    def get_provider_win_stats(self, *, hours: int = 24) -> dict[str, list[dict[str, Any]]]:
        """汇总近 N 小时内每个商品“全网理论第 1 名”各上游夺冠次数、均胜率、均价（零充值看日志决策充哪家）。"""
        cutoff = int(time.time()) - max(1, int(hours)) * 3600
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT
                        plan_id,
                        theoretical_provider AS provider,
                        COUNT(*) AS wins,
                        ROUND(AVG(theoretical_rate), 1) AS avg_rate,
                        ROUND(AVG(theoretical_price_cny), 2) AS avg_price_cny
                    FROM market_snapshots
                    WHERE sampled_at >= ? AND theoretical_provider != ''
                    GROUP BY plan_id, theoretical_provider
                    ORDER BY plan_id ASC, wins DESC
                    """,
                    (cutoff,),
                ).fetchall()
                grouped: dict[str, list[dict[str, Any]]] = {}
                for r in rows:
                    grouped.setdefault(r["plan_id"], []).append(
                        {
                            "provider": r["provider"],
                            "wins": int(r["wins"]),
                            "avg_rate": r["avg_rate"],
                            "avg_price_cny": r["avg_price_cny"],
                        }
                    )
                return grouped
            finally:
                conn.close()

    def backup_to(self, dest_path: str | Path) -> Path:
        target = Path(dest_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        with self._lock:
            src = self._connect()
            dst = sqlite3.connect(str(tmp))
            try:
                src.backup(dst)
                dst.commit()
            finally:
                dst.close()
                src.close()
        tmp.replace(target)
        return target

    def get_summary(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                counts = {
                    row["status"]: int(row["cnt"])
                    for row in conn.execute("SELECT status, COUNT(*) AS cnt FROM redeem_codes GROUP BY status").fetchall()
                }
                cost_row = conn.execute(
                    """
                    SELECT
                        COUNT(*) AS received_activations,
                        COALESCE(SUM(cost_usd), 0.0) AS received_cost_usd,
                        COALESCE(SUM(cost_cny), 0.0) AS received_cost_cny
                    FROM activations
                    WHERE status = 'received'
                    """
                ).fetchone()
                return {
                    "unused": counts.get("unused", 0),
                    "active": counts.get("active", 0),
                    "completed": counts.get("completed", 0),
                    "expired": counts.get("expired", 0),
                    "voided": counts.get("voided", 0),
                    "received_activations": int(cost_row["received_activations"]),
                    "received_cost_usd": round(float(cost_row["received_cost_usd"]), 4),
                    "received_cost_cny": round(float(cost_row["received_cost_cny"]), 2),
                }
            finally:
                conn.close()
