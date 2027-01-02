# -*- coding: utf-8 -*-
"""自家真实接码成交账本与防滥用守卫（SQLite WAL）。

核心职责（汲取头部竞品云码 / AKMOZ / X岛 / 积木AI 的实战验证机制）：
1. 记录每一笔真实取号、收码耗时、取消原因（跳 WhatsApp / 关联达上限 / 发了未收到）与真实成本；
2. 实时统计每条「上游 + 业务 + 国家」近 24 小时 / 近 7 天自家真实到码率与中位到码秒数（P50），
   防止盲信上游小样本或虚标成功率；
3. 后端强制执行 120 秒换号冷静期、单卡最大换号次数、以及 5SIM 等敏感账号的取消率熔断保护。
"""
from __future__ import annotations

from contextlib import closing
import sqlite3
import statistics
import threading
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RouteTelemetry:
    """单条 (上游, 业务, 国家) 自家实测表现快照。"""

    attempts: int
    successes: int
    cancels: int
    success_rate: float | None  # 0~100；无完结样本时为 None
    p50_latency_sec: float | None
    recent_consecutive_failures: int


class DeliverabilityLedger:
    """轻量 SQLite 实测账本（支持多线程安全读写，不持有网络长锁）。"""

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_schema(self) -> None:
        with self._lock, closing(self._connect()) as conn:
            with conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS sms_attempts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        provider TEXT NOT NULL,
                        canonical_app TEXT NOT NULL,
                        country_code TEXT NOT NULL,
                        operator_or_tier TEXT NOT NULL DEFAULT '',
                        order_id TEXT NOT NULL,
                        card_code TEXT NOT NULL DEFAULT '',
                        billing_model TEXT NOT NULL DEFAULT 'pay_on_sms',
                        cost_cny REAL NOT NULL DEFAULT 0.0,
                        status TEXT NOT NULL DEFAULT 'waiting', -- waiting | received | cancelled | expired | failed
                        swap_reason TEXT NOT NULL DEFAULT '',   -- whatsapp_fallback | account_limit | no_sms | user_cancel
                        created_at INTEGER NOT NULL,
                        finished_at INTEGER NOT NULL DEFAULT 0,
                        latency_sec REAL
                    );
                    CREATE INDEX IF NOT EXISTS idx_attempts_lookup
                        ON sms_attempts(provider, canonical_app, country_code, created_at DESC);
                    CREATE INDEX IF NOT EXISTS idx_attempts_card
                        ON sms_attempts(card_code, created_at DESC);
                    CREATE INDEX IF NOT EXISTS idx_attempts_provider_time
                        ON sms_attempts(provider, created_at DESC);
                    """
                )

    def record_issued(
        self,
        *,
        provider: str,
        canonical_app: str,
        country_code: str,
        order_id: str,
        cost_cny: float,
        billing_model: str = "pay_on_sms",
        operator_or_tier: str = "",
        card_code: str = "",
    ) -> None:
        now = int(time.time())
        with self._lock, closing(self._connect()) as conn:
            with conn:
                conn.execute(
                    """
                    INSERT INTO sms_attempts(
                        provider, canonical_app, country_code, operator_or_tier,
                        order_id, card_code, billing_model, cost_cny, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'waiting', ?)
                    """,
                    (
                        provider, canonical_app, country_code.upper(), operator_or_tier,
                        str(order_id), card_code, billing_model, float(cost_cny), now,
                    ),
                )

    def record_outcome(
        self,
        *,
        provider: str,
        order_id: str,
        status: str,
        swap_reason: str = "",
    ) -> None:
        now = int(time.time())
        with self._lock, closing(self._connect()) as conn:
            with conn:
                row = conn.execute(
                    "SELECT id, created_at FROM sms_attempts WHERE provider = ? AND order_id = ? ORDER BY id DESC LIMIT 1",
                    (provider, str(order_id)),
                ).fetchone()
                if row is None:
                    return
                latency = max(0.0, float(now - int(row["created_at"]))) if status == "received" else None
                conn.execute(
                    """
                    UPDATE sms_attempts
                    SET status = ?, swap_reason = ?, finished_at = ?, latency_sec = COALESCE(?, latency_sec)
                    WHERE id = ?
                    """,
                    (status, swap_reason, now, latency, int(row["id"])),
                )

    def get_route_telemetry(
        self,
        provider: str,
        canonical_app: str,
        country_code: str,
        *,
        window_sec: int = 86400,
    ) -> RouteTelemetry:
        cutoff = int(time.time()) - max(300, int(window_sec))
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT status, latency_sec
                FROM sms_attempts
                WHERE provider = ? AND canonical_app = ? AND country_code = ?
                  AND created_at >= ? AND status IN ('received', 'cancelled', 'expired', 'failed')
                ORDER BY id DESC
                LIMIT 200
                """,
                (provider, canonical_app, country_code.upper(), cutoff),
            ).fetchall()

        if not rows:
            return RouteTelemetry(0, 0, 0, None, None, 0)

        attempts = len(rows)
        successes = sum(1 for r in rows if r["status"] == "received")
        cancels = sum(1 for r in rows if r["status"] == "cancelled")
        latencies = [float(r["latency_sec"]) for r in rows if r["status"] == "received" and r["latency_sec"] is not None]
        p50 = statistics.median(latencies) if latencies else None

        consec_fail = 0
        for r in rows:
            if r["status"] == "received":
                break
            consec_fail += 1

        return RouteTelemetry(
            attempts=attempts,
            successes=successes,
            cancels=cancels,
            success_rate=round(successes * 100.0 / attempts, 2),
            p50_latency_sec=round(p50, 1) if p50 is not None else None,
            recent_consecutive_failures=consec_fail,
        )

    def check_swap_allowed(
        self,
        *,
        card_code: str,
        order_created_at: int,
        min_wait_sec: int,
        max_swaps: int,
    ) -> tuple[bool, str, int]:
        """后端强校验换号条件（绝不依赖前端灰按钮）：返回 (是否允许, 拒绝原因, 剩余冷却秒数)。"""
        now = int(time.time())
        elapsed = now - int(order_created_at)
        if elapsed < min_wait_sec:
            rem = min_wait_sec - elapsed
            return False, f"号码分配未满 {min_wait_sec} 秒，请再等待 {rem} 秒后换号", rem

        if card_code:
            with self._lock, closing(self._connect()) as conn:
                row = conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM sms_attempts
                    WHERE card_code = ? AND status IN ('cancelled', 'expired')
                    """,
                    (card_code,),
                ).fetchone()
                used_swaps = int(row["cnt"]) if row else 0
            if used_swaps >= max_swaps:
                return False, f"当前卡密免费换号次数已达上限（{max_swaps} 次），请联系客服排查网络环境", 0

        return True, "", 0

    def get_provider_cancel_ratio(self, provider: str, *, window_sec: int = 3600) -> tuple[int, float]:
        """监控 5SIM 等反高频取消上游近 1 小时的 (完结单数, 取消占比%)，预防触发 1 小时封号。"""
        cutoff = int(time.time()) - max(300, int(window_sec))
        with self._lock, closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT status FROM sms_attempts
                WHERE provider = ? AND created_at >= ?
                  AND status IN ('received', 'cancelled', 'expired')
                """,
                (provider, cutoff),
            ).fetchall()
        if not rows:
            return 0, 0.0
        cancels = sum(1 for r in rows if r["status"] in ("cancelled", "expired"))
        return len(rows), round(cancels * 100.0 / len(rows), 2)
