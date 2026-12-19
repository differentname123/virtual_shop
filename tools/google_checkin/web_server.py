# -*- coding: utf-8 -*-
"""
Google 账号登录登记、人工进度查询与定时自动验证 Web 服务 (`google_checkin/web_server.py`)。

物理隔离设计：
- 独立端口 (`127.0.0.1:8089`)、独立域名 (`https://gemini.easyeverything.cn`)、独立 frpc 隧道
- 独立 SQLite 台账 (`logs/google_checkin_audit.db`)、独立密钥前缀 (`GM-`)、独立账号浏览器目录 (`W:\\temp\\google_checkin_accounts`)
- 独立审计日志 (`logs/google_checkin_audit.log`)、独立运行日志 (`logs/google_checkin.log`) 与独立失败截图目录 (`logs/google_checkin_screenshots/`)
- 内置定时自动验证调度器：默认每小时只读扫描待处理账号并串行调用 `tools.verify_account.verify_account`；
  无论成功或失败均不修改数据库字段，仅将执行明细与最新状态独立记录到 `logs/google_checkin_auto_verify*.{log,jsonl,json}`
- 代码层直接复用 `tools.google_login` 的登录、代理与 WebSocket 交互引擎，零重复造轮子
"""
import argparse
import atexit
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
import json
import logging
import os
from pathlib import Path
import sqlite3
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
import uuid

if __name__ == "__main__":
    os.environ.setdefault("GOOGLE_LOGIN_LOG_NAME", "google_checkin")
    os.environ.setdefault("GOOGLE_LOGIN_SCREENSHOT_DIR_NAME", "google_checkin_screenshots")

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel
import uvicorn

from core.config_loader import get_proxy_url
from core.logging_utils import configure_named_logger, format_exc_summary
from core.paths import DEFAULT_LOG_DIR
from core.runtime_io import (
    CrossProcessFileLock,
    append_bounded_jsonl,
    atomic_write_json,
    should_write_runtime_artifact,
)
from tools.google_checkin.key_store import (
    DEFAULT_CHECKIN_DB_PATH,
    DEFAULT_CHECKIN_PROFILE_BASE_DIR,
    DEFAULT_PROXY_URL,
    QUEUE_DISPLAY_BASE,
    SUPPORT_QQ,
    CheckinKeyStore,
    checkin_audit_logger,
    format_queue_message,
    normalize_review_status,
)
from tools.google_login.key_store import KeyRejectedError, TZ_CN
from tools.google_login.login import (
    DEFAULT_MAX_TASK_DURATION_SEC,
    LoginInteractionController,
    get_account_profile_dir,
)
from tools.google_login.proxy_manager import (
    DEFAULT_CLASH_EXE,
    DEFAULT_PROXY_PORT,
    DEFAULT_PROXY_PROFILE,
    DedicatedProxySupervisor,
    get_windows_system_proxy_conflict,
    make_cached_proxy_checker,
    probe_proxy_connectivity,
)
from tools.google_login.web_server import (
    LoginTaskManager,
    TunnelSupervisor,
    _resolve_client_ip,
    create_app,
    get_lan_ipv4_addresses,
)
from tools.verify_account import (
    RUNS_ROOT as DEFAULT_VERIFY_RUNS_ROOT,
    VerifyResult,
    verify_account,
)

# ==============================================================================
# 常用服务配置（与 tools/google_login/web_server.py 物理隔离）
# ==============================================================================
PROFILE_BASE_DIR = DEFAULT_CHECKIN_PROFILE_BASE_DIR
PROXY: Optional[str] = DEFAULT_PROXY_URL  # 与主站、手动打开及定时自动验证统一走 7891（香港）代理端口
HOST = "127.0.0.1"
PORT = 8089

MAX_CONCURRENT_BROWSERS = 4
MAX_QUEUED_TASKS = 10
BACKGROUND_HEADLESS = True
MAX_TASK_DURATION_SEC = DEFAULT_MAX_TASK_DURATION_SEC
INTERACTION_TIMEOUT_SEC = 300.0
HEARTBEAT_TIMEOUT_SEC = 45.0
SUPPORT_CONTACT = f"售后 QQ：{SUPPORT_QQ}"

AUTO_START_TUNNEL = True
TUNNEL_DIR = Path(__file__).resolve().parent / "tunnel"
_LOCAL_FRPC_EXE = TUNNEL_DIR / ("frpc.exe" if sys.platform == "win32" else "frpc")
_SHARED_FRPC_EXE = (
    _PROJECT_ROOT
    / "tools"
    / "google_login"
    / "tunnel"
    / ("frpc.exe" if sys.platform == "win32" else "frpc")
)
FRPC_EXE_PATH = _LOCAL_FRPC_EXE if _LOCAL_FRPC_EXE.is_file() else _SHARED_FRPC_EXE
FRPC_CONFIG_PATH = TUNNEL_DIR / "frpc.toml"
PUBLIC_CHECKIN_URL = "https://gemini.easyeverything.cn"
AUDIT_LOG_PATH = DEFAULT_LOG_DIR / "google_checkin_audit.log"
AUDIT_LOG_DOWNLOAD_PATH = "/audit-log-9p3w6n2r"

# 独立代理配置（仅当 PROXY = None 时启用）
DEDICATED_PROXY_ENABLED = False
DEDICATED_PROXY_PORT = DEFAULT_PROXY_PORT
DEDICATED_PROXY_CLASH_EXE = DEFAULT_CLASH_EXE
DEDICATED_PROXY_PROFILE = DEFAULT_PROXY_PROFILE
DEDICATED_PROXY_NODE = "香港04"
DEDICATED_PROXY_FALLBACK_NODES = [
    "香港03",
    "香港05",
    "香港06",
    "香港家宽01",
    "香港家宽02",
]
DEDICATED_PROXY_INTERFACE = "auto"

STATIC_INDEX_PATH = Path(__file__).resolve().parent / "static" / "index.html"
SUCCESS_CHECKIN_MESSAGE = format_queue_message(QUEUE_DISPLAY_BASE)

# ==============================================================================
# 定时自动验证配置（只读扫描待处理台账并调用 verify_account，绝不修改数据库字段）
# ==============================================================================
AUTO_VERIFY_ENABLED = True
AUTO_VERIFY_INTERVAL_SEC = 3600.0          # 每小时扫描一次待处理账号
AUTO_VERIFY_STARTUP_DELAY_SEC = 15.0       # 服务启动后短暂延迟再执行首轮扫描，避免与端口/隧道初始化抢占资源
# 单轮扫描上限：防止历史极端积压时单轮串行跑真机超过多个小时无法响应停机或积压观测
AUTO_VERIFY_SCAN_LIMIT = 100
# 手机过闸策略：第 1 下点闸门页蓝色「继续」，第 2 下在「是，继续 / 不允许」二选一页点肯定项；
# 两个参数必须配合设置（仅开 click_confirm_choice 而不把 MAX_CLICKS 调到 >=2 会在第 2 页触发 stopped_budget）
AUTO_VERIFY_CLICK_CONFIRM_CHOICE = True
AUTO_VERIFY_MAX_CLICKS = 2
# Fail-Closed：暂不回写 DB 时，确定性停靠态（pending_confirm/pending_choice/pending_other/blocked）同配置下默认不每小时重跑，
# 去掉该保护的可验证风险：每小时对同一账号重复生成 Google 验证短链并在真机重复点击，易触发 Google 风控或空耗资源
AUTO_VERIFY_RETRY_NON_PASSED = False
# 单账号非设备级失败（failed）连续自动重试上限（0=不限）；去掉该上限的可验证风险：损坏目录或永久异常账号每小时反复拉起 Chrome 崩溃
AUTO_VERIFY_MAX_FAILED_RETRIES = 3
AUTO_VERIFY_UDID: Optional[str] = None
AUTO_VERIFY_RUNS_ROOT = DEFAULT_VERIFY_RUNS_ROOT
AUTO_VERIFY_LOG_PATH = DEFAULT_LOG_DIR / "google_checkin_auto_verify.log"
AUTO_VERIFY_RECORDS_PATH = DEFAULT_LOG_DIR / "google_checkin_auto_verify.jsonl"
AUTO_VERIFY_STATE_PATH = DEFAULT_LOG_DIR / "google_checkin_auto_verify_state.json"
AUTO_VERIFY_LOCK_PATH = DEFAULT_LOG_DIR / ".google_checkin_auto_verify.lock"
AUTO_VERIFY_RECORDS_MAX_BYTES = 10 * 1024 * 1024
AUTO_VERIFY_RECORDS_BACKUPS = 3
# 状态快照保留的最大历史账号条目数（淘汰时永不淘汰当前仍在待处理队列中的账号），避免 state.json 无限膨胀
AUTO_VERIFY_MAX_STATE_ACCOUNTS = 500
_DEVICE_FAULT_GATE_CODES = frozenset({"failed_device", "failed_locked"})
_NON_TRANSIENT_PENDING_CODES = frozenset({"pending_confirm", "pending_choice", "pending_other"})


def _now_cn_iso() -> str:
    return datetime.now(tz=TZ_CN).isoformat(timespec="seconds")


def _get_auto_verify_logger(log_path: Path = AUTO_VERIFY_LOG_PATH) -> logging.Logger:
    return configure_named_logger(
        "google_checkin_auto_verify",
        log_path=log_path,
        max_bytes=10 * 1024 * 1024,
        backup_count=5,
        level=logging.INFO,
    )


def _resolve_account_profile_dir(
    bound_email: str,
    log_profile_dir: str,
    profile_base_dir: str,
) -> str:
    """优先使用登记成功留痕的真实目录；若目录已迁移或留空则按 SSOT 规则推导。"""
    recorded = str(log_profile_dir or "").strip()
    if recorded and Path(recorded).is_dir():
        return recorded
    clean_email = str(bound_email or "").strip()
    if clean_email and "@" in clean_email:
        try:
            computed = get_account_profile_dir(clean_email, profile_base_dir)
            if Path(computed).is_dir() or not recorded:
                return computed
        except ValueError:
            pass
    return recorded


def scan_pending_accounts_readonly(
    db_path: Path = DEFAULT_CHECKIN_DB_PATH,
    *,
    profile_base_dir: str = PROFILE_BASE_DIR,
    limit: int = AUTO_VERIFY_SCAN_LIMIT,
) -> List[Dict[str, str]]:
    """以 SQLite 物理只读模式 (?mode=ro) 扫描已登录成功且待处理的账号队列（按登记先后排序）。

    仅纳入 `normalize_review_status(review_status) == "pending"` 的记录（兼容空串/pending/待处理/排队中等别名）；
    刻意排除 `processing`（避免与人工正在办理中的账号冲突）、`approved`/`rejected` 及未知 `custom`（Fail-Closed）。
    """
    target_db = Path(db_path)
    if not target_db.is_file():
        return []

    max_items = max(1, int(limit))
    conn = sqlite3.connect(f"{target_db.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT
                ak.access_key,
                ak.bound_email,
                ak.review_status,
                ak.registered_at,
                ak.updated_at,
                (
                    SELECT vl.profile_dir
                    FROM verify_logs vl
                    WHERE vl.access_key = ak.access_key
                      AND vl.status = 'success'
                      AND vl.profile_dir != ''
                    ORDER BY
                      CASE WHEN vl.finished_at != '' THEN vl.finished_at ELSE vl.created_at END DESC,
                      vl.rowid DESC
                    LIMIT 1
                ) AS log_profile_dir
            FROM access_keys ak
            WHERE ak.status = 'succeeded'
            ORDER BY CASE WHEN ak.registered_at = '' THEN ak.updated_at ELSE ak.registered_at END ASC
            """
        ).fetchall()
    finally:
        conn.close()

    pending: List[Dict[str, str]] = []
    for row in rows:
        raw_review = str(row["review_status"] or "")
        if normalize_review_status(raw_review) != "pending":
            continue
        email = str(row["bound_email"] or "").strip().lower()
        profile_dir = _resolve_account_profile_dir(
            email,
            str(row["log_profile_dir"] or ""),
            profile_base_dir,
        )
        pending.append(
            {
                "access_key": str(row["access_key"] or "").strip(),
                "email": email,
                "db_review_status": raw_review.strip(),
                "registered_at": str(row["registered_at"] or row["updated_at"] or "").strip(),
                "profile_dir": profile_dir,
            }
        )
        if len(pending) >= max_items:
            break
    return pending


def _normalize_verify_payload(raw_result: Any, profile_dir: str) -> Dict[str, Any]:
    if isinstance(raw_result, VerifyResult):
        data = raw_result.as_dict()
    elif hasattr(raw_result, "as_dict") and callable(raw_result.as_dict):
        data = dict(raw_result.as_dict())
    elif isinstance(raw_result, dict):
        data = dict(raw_result)
    else:
        data = {
            "passed": False,
            "code": "failed",
            "reason": f"verify_account 返回非预期类型: {type(raw_result).__name__}",
            "address": profile_dir,
        }

    before = data.get("before") if isinstance(data.get("before"), dict) else {}
    after = data.get("after") if isinstance(data.get("after"), dict) else {}
    gate = data.get("gate") if isinstance(data.get("gate"), dict) else {}
    raw_evidence = data.get("evidence") if isinstance(data.get("evidence"), list) else []
    evidence = [
        {"label": str(item.get("label") or ""), "path": str(item.get("path") or "")}
        for item in raw_evidence
        if isinstance(item, dict) and str(item.get("path") or "").strip()
    ]
    code = str(data.get("code") or ("passed" if data.get("passed") else "failed"))
    passed = bool(data.get("passed")) and code == "passed"
    gate_code = str(gate.get("code") or "")
    try:
        elapsed = round(float(data.get("elapsed") or 0.0), 2)
    except (TypeError, ValueError):
        elapsed = 0.0
    return {
        "passed": passed,
        "code": code,
        "reason": str(data.get("reason") or ""),
        "hint": str(data.get("hint") or ""),
        "link": str(data.get("link") or ""),
        "before_status": str(before.get("status") or ""),
        "gate_code": gate_code,
        "gate_reason": str(gate.get("reason") or ""),
        "after_status": str(after.get("status") or ""),
        "device_fault": (not passed) and (gate_code in _DEVICE_FAULT_GATE_CODES),
        "run_dir": str(data.get("run_dir") or ""),
        "elapsed": elapsed,
        "finished_at": str(data.get("finished_at") or ""),
        "evidence": evidence,
    }


class PendingVerifyScheduler:
    """内置定时自动验证调度器：周期只读扫描待处理账号并串行调用 verify_account，仅写独立本地记录，绝不改库。"""

    def __init__(
        self,
        *,
        db_path: Path = DEFAULT_CHECKIN_DB_PATH,
        profile_base_dir: str = PROFILE_BASE_DIR,
        proxy: Optional[str] = PROXY,
        interval_sec: float = AUTO_VERIFY_INTERVAL_SEC,
        startup_delay_sec: float = AUTO_VERIFY_STARTUP_DELAY_SEC,
        scan_limit: int = AUTO_VERIFY_SCAN_LIMIT,
        click_confirm_choice: bool = AUTO_VERIFY_CLICK_CONFIRM_CHOICE,
        max_clicks: int = AUTO_VERIFY_MAX_CLICKS,
        retry_non_passed: bool = AUTO_VERIFY_RETRY_NON_PASSED,
        max_failed_retries: int = AUTO_VERIFY_MAX_FAILED_RETRIES,
        udid: Optional[str] = AUTO_VERIFY_UDID,
        runs_root: Path = AUTO_VERIFY_RUNS_ROOT,
        records_path: Path = AUTO_VERIFY_RECORDS_PATH,
        state_path: Path = AUTO_VERIFY_STATE_PATH,
        lock_path: Path = AUTO_VERIFY_LOCK_PATH,
        verify_fn: Optional[Callable[..., Any]] = None,
        active_email_checker: Optional[Callable[[str], bool]] = None,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.profile_base_dir = str(profile_base_dir)
        self.proxy = proxy
        self.interval_sec = max(0.05, float(interval_sec))
        self.startup_delay_sec = max(0.0, float(startup_delay_sec))
        self.scan_limit = max(1, int(scan_limit))
        self.click_confirm_choice = bool(click_confirm_choice)
        self.max_clicks = max(0, int(max_clicks))
        self.retry_non_passed = bool(retry_non_passed)
        self.max_failed_retries = max(0, int(max_failed_retries))
        self.udid = udid
        self.runs_root = Path(runs_root)
        self.records_path = Path(records_path)
        self.state_path = Path(state_path)
        self.lock_path = Path(lock_path)
        self._verify_fn = verify_fn or verify_account
        self._active_email_checker = active_email_checker
        self._logger = logger or _get_auto_verify_logger()

        self._thread_lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _can_write_artifact(self, target: Path) -> bool:
        return should_write_runtime_artifact(target, DEFAULT_LOG_DIR)

    def _empty_state(self) -> Dict[str, Any]:
        return {
            "schema_version": 1,
            "db_modified": False,
            "updated_at": "",
            "interval_sec": self.interval_sec,
            "proxy": self.proxy if self.proxy is not None else "",
            "click_confirm_choice": self.click_confirm_choice,
            "max_clicks": self.max_clicks,
            "running": False,
            "next_run_at": "",
            "last_round": None,
            "accounts": {},
        }

    def _load_state(self) -> Dict[str, Any]:
        state = self._empty_state()
        if not self.state_path.is_file():
            return state
        try:
            loaded = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            self._logger.warning(
                f"[AutoVerify] 状态文件读取失败，将使用空状态重建 ({self.state_path}): {format_exc_summary(exc)}"
            )
            return state
        if not isinstance(loaded, dict):
            return state
        accounts = loaded.get("accounts")
        if isinstance(accounts, dict):
            state["accounts"] = {
                str(k): dict(v) for k, v in accounts.items() if isinstance(v, dict)
            }
        if isinstance(loaded.get("last_round"), dict):
            state["last_round"] = dict(loaded["last_round"])
        state["updated_at"] = str(loaded.get("updated_at") or "")
        state["next_run_at"] = str(loaded.get("next_run_at") or "")
        return state

    def _save_state(self, state: Dict[str, Any]) -> None:
        if not self._can_write_artifact(self.state_path):
            return
        try:
            atomic_write_json(self.state_path, state)
        except OSError as exc:
            self._logger.warning(
                f"[AutoVerify] 写入状态快照失败 ({self.state_path}): {format_exc_summary(exc)}"
            )

    def _append_record(self, payload: Dict[str, Any]) -> None:
        if not self._can_write_artifact(self.records_path):
            return
        try:
            line = json.dumps(payload, ensure_ascii=False, default=str)
            append_bounded_jsonl(
                self.records_path,
                [line],
                max_bytes=AUTO_VERIFY_RECORDS_MAX_BYTES,
                backup_count=AUTO_VERIFY_RECORDS_BACKUPS,
            )
        except OSError as exc:
            self._logger.warning(
                f"[AutoVerify] 追加明细记录失败 ({self.records_path}): {format_exc_summary(exc)}"
            )

    def _trim_state_accounts(
        self,
        accounts: Dict[str, Dict[str, Any]],
        keep_keys: Set[str],
    ) -> None:
        if len(accounts) <= AUTO_VERIFY_MAX_STATE_ACCOUNTS:
            return
        removable = [
            (str(entry.get("last_checked_at") or ""), key)
            for key, entry in accounts.items()
            if key not in keep_keys
        ]
        removable.sort()
        excess = len(accounts) - AUTO_VERIFY_MAX_STATE_ACCOUNTS
        for _, key in removable[:excess]:
            accounts.pop(key, None)

    def _decide_skip(
        self,
        prev_entry: Optional[Dict[str, Any]],
        *,
        email: str,
        registered_at: str,
        force: bool,
    ) -> str:
        """返回空串表示需要执行；非空串表示跳过分类。"""
        if force or not isinstance(prev_entry, dict):
            return ""
        # 仅在同一密钥、同一账号、同一登记批次下沿用历史记录；重置重登后自动重新验证
        if (
            str(prev_entry.get("email") or "").strip().lower() != email
            or str(prev_entry.get("registered_at") or "").strip() != registered_at
        ):
            return ""

        # 因暂不修改 DB 字段，已记录通过的账号在下轮直接跳过，避免每小时重复拉起浏览器
        if bool(prev_entry.get("passed")):
            return "already_passed"

        prev_code = str(prev_entry.get("code") or "")
        if prev_code == "failed":
            if (
                self.max_failed_retries > 0
                and int(prev_entry.get("consecutive_failures") or 0) >= self.max_failed_retries
            ):
                return "retry_exhausted"
            return ""

        if self.retry_non_passed:
            return ""

        if prev_code == "blocked":
            return "already_recorded"

        if prev_code in _NON_TRANSIENT_PENDING_CODES:
            same_policy = (
                bool(prev_entry.get("click_confirm_choice")) == self.click_confirm_choice
                and int(prev_entry.get("clicks", 1)) == self.max_clicks
            )
            if same_policy:
                return "already_recorded"
        return ""

    def run_once(
        self,
        *,
        trigger: str = "manual",
        force: bool = False,
        next_interval_sec: Optional[float] = None,
    ) -> Dict[str, Any]:
        """执行一轮串行扫描与自动验证；严格只读数据库、不改任何 DB 字段，结果写入本地记录。"""
        if not self._run_lock.acquire(blocking=False):
            self._logger.warning(f"[AutoVerify] 上一轮仍在执行中，跳过本次触发 (trigger={trigger})")
            return {
                "record_type": "round_summary",
                "trigger": trigger,
                "db_modified": False,
                "skipped": True,
                "skip_reason": "already_running",
            }

        file_lock: Optional[CrossProcessFileLock] = None
        try:
            if self._can_write_artifact(self.lock_path):
                candidate_lock = CrossProcessFileLock(self.lock_path, blocking=False)
                if not candidate_lock.acquire(blocking=False):
                    self._logger.warning(
                        f"[AutoVerify] 另一进程正在持有自动验证锁 ({self.lock_path})，跳过本轮避免真机冲突"
                    )
                    return {
                        "record_type": "round_summary",
                        "trigger": trigger,
                        "db_modified": False,
                        "skipped": True,
                        "skip_reason": "lock_busy",
                    }
                file_lock = candidate_lock

            started_mono = time.monotonic()
            started_at = _now_cn_iso()
            round_id = f"{datetime.now(tz=TZ_CN).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
            state = self._load_state()
            state["running"] = True
            state["interval_sec"] = self.interval_sec
            state["proxy"] = self.proxy if self.proxy is not None else ""
            state["click_confirm_choice"] = self.click_confirm_choice
            state["max_clicks"] = self.max_clicks
            state["updated_at"] = started_at
            self._save_state(state)

            try:
                summary: Dict[str, Any] = {
                    "record_type": "round_summary",
                    "round_id": round_id,
                    "trigger": trigger,
                    "started_at": started_at,
                    "finished_at": "",
                    "duration_sec": 0.0,
                    "db_path": str(self.db_path),
                    "db_modified": False,
                    "skipped": False,
                    "skip_reason": "",
                    "pending_scanned": 0,
                    "processed": 0,
                    "passed": 0,
                    "pending_manual": 0,
                    "blocked": 0,
                    "failed": 0,
                    "skipped_already_passed": 0,
                    "skipped_already_recorded": 0,
                    "skipped_retry_exhausted": 0,
                    "skipped_active_login": 0,
                    "aborted_reason": "",
                }

                pending_rows: List[Dict[str, str]] = []
                try:
                    pending_rows = scan_pending_accounts_readonly(
                        self.db_path,
                        profile_base_dir=self.profile_base_dir,
                        limit=self.scan_limit,
                    )
                except Exception as exc:
                    err_text = format_exc_summary(exc)
                    summary["aborted_reason"] = f"db_read_error: {err_text}"
                    self._logger.warning(f"[AutoVerify] 只读扫描待处理台账失败: {err_text}")

                summary["pending_scanned"] = len(pending_rows)
                keep_keys = {row["access_key"] for row in pending_rows if row.get("access_key")}
                self._logger.info(
                    f"[AutoVerify] 开始第 {round_id} 轮扫描 (trigger={trigger}, 待处理={len(pending_rows)}, force={force}, DB只读不改写)"
                )

                accounts = state.setdefault("accounts", {})
                for idx, item in enumerate(pending_rows, start=1):
                    if self._stop_event.is_set():
                        summary["aborted_reason"] = "service_stopping"
                        self._logger.info("[AutoVerify] 收到停机信号，提前结束本轮剩余扫描")
                        break

                    access_key = item["access_key"]
                    email = item["email"]
                    registered_at = item["registered_at"]
                    profile_dir = item["profile_dir"]

                    if self._active_email_checker is not None:
                        try:
                            if self._active_email_checker(email):
                                summary["skipped_active_login"] += 1
                                self._logger.info(
                                    f"[AutoVerify] [{idx}/{len(pending_rows)}] 跳过登录进行中账号 | key={access_key} | email={email}"
                                )
                                continue
                        except Exception:
                            pass

                    prev_entry = accounts.get(access_key)
                    skip_kind = self._decide_skip(
                        prev_entry,
                        email=email,
                        registered_at=registered_at,
                        force=force,
                    )
                    if skip_kind == "already_passed":
                        summary["skipped_already_passed"] += 1
                        continue
                    if skip_kind == "already_recorded":
                        summary["skipped_already_recorded"] += 1
                        continue
                    if skip_kind == "retry_exhausted":
                        summary["skipped_retry_exhausted"] += 1
                        continue

                    self._logger.info(
                        f"[AutoVerify] [{idx}/{len(pending_rows)}] 开始验证 | key={access_key} | email={email} | dir={profile_dir or '-'}"
                    )
                    call_started = time.monotonic()
                    try:
                        raw_res = self._verify_fn(
                            profile_dir,
                            click_confirm_choice=self.click_confirm_choice,
                            clicks=self.max_clicks,
                            udid=self.udid,
                            runs_root=self.runs_root,
                            proxy=self.proxy,
                        )
                        norm = _normalize_verify_payload(raw_res, profile_dir)
                    except Exception as exc:
                        err_summary = format_exc_summary(exc)
                        self._logger.warning(
                            f"[AutoVerify] 调用 verify_account 异常 | key={access_key} | email={email} | err={err_summary}"
                        )
                        norm = _normalize_verify_payload(
                            {
                                "passed": False,
                                "code": "failed",
                                "reason": f"调用 verify_account 异常：{err_summary}",
                                "address": profile_dir,
                                "elapsed": time.monotonic() - call_started,
                                "finished_at": datetime.now(tz=TZ_CN).strftime("%Y-%m-%d %H:%M:%S"),
                            },
                            profile_dir,
                        )

                    recorded_at = _now_cn_iso()
                    summary["processed"] += 1
                    code = norm["code"]
                    if norm["passed"]:
                        summary["passed"] += 1
                    elif code in _NON_TRANSIENT_PENDING_CODES:
                        summary["pending_manual"] += 1
                    elif code == "blocked":
                        summary["blocked"] += 1
                    else:
                        summary["failed"] += 1

                    same_registration = (
                        isinstance(prev_entry, dict)
                        and str(prev_entry.get("email") or "").strip().lower() == email
                        and str(prev_entry.get("registered_at") or "").strip() == registered_at
                    )
                    prev_attempts = int(prev_entry.get("attempts") or 0) if same_registration else 0
                    prev_consec_fail = int(prev_entry.get("consecutive_failures") or 0) if same_registration else 0
                    first_checked_at = (
                        str(prev_entry.get("first_checked_at") or recorded_at)
                        if same_registration
                        else recorded_at
                    )
                    last_passed_at = (
                        recorded_at
                        if norm["passed"]
                        else (str(prev_entry.get("last_passed_at") or "") if same_registration else "")
                    )

                    if norm["passed"] or code != "failed":
                        consec_failures = 0
                    elif norm["device_fault"]:
                        # 设备故障/锁屏属于外部硬件瞬态，不计入单账号连续失败配额，解锁后下轮可正常重试
                        consec_failures = prev_consec_fail
                    else:
                        consec_failures = prev_consec_fail + 1

                    # 账号验证核心快照（JSONL 明细与 state.json 共用单一字段真源）
                    base_record: Dict[str, Any] = {
                        "access_key": access_key,
                        "email": email,
                        "registered_at": registered_at,
                        "db_review_status": item["db_review_status"],
                        "profile_dir": profile_dir,
                        "proxy": self.proxy if self.proxy is not None else "",
                        "click_confirm_choice": self.click_confirm_choice,
                        "clicks": self.max_clicks,
                        "passed": norm["passed"],
                        "code": code,
                        "reason": norm["reason"],
                        "hint": norm["hint"],
                        "link": norm["link"],
                        "before_status": norm["before_status"],
                        "gate_code": norm["gate_code"],
                        "after_status": norm["after_status"],
                        "device_fault": norm["device_fault"],
                        "run_dir": norm["run_dir"],
                        "elapsed": norm["elapsed"],
                        "finished_at": norm["finished_at"],
                        "evidence": norm["evidence"],
                    }
                    self._append_record(
                        {
                            "record_type": "account_verify",
                            "round_id": round_id,
                            "trigger": trigger,
                            "recorded_at": recorded_at,
                            **base_record,
                        }
                    )
                    accounts[access_key] = {
                        **base_record,
                        "attempts": prev_attempts + 1,
                        "consecutive_failures": consec_failures,
                        "first_checked_at": first_checked_at,
                        "last_checked_at": recorded_at,
                        "last_passed_at": last_passed_at,
                        "last_round_id": round_id,
                    }
                    state["updated_at"] = recorded_at
                    self._save_state(state)

                    log_msg = (
                        f"[AutoVerify] [{idx}/{len(pending_rows)}] 完成 | key={access_key} | email={email} "
                        f"| passed={norm['passed']} | code={code} | 耗时={norm['elapsed']}s "
                        f"| 结论={norm['reason']} | 证据={norm['run_dir'] or '-'}"
                    )
                    if norm["passed"]:
                        self._logger.info(log_msg)
                    else:
                        self._logger.warning(log_msg)

                    if norm["device_fault"]:
                        remaining = len(pending_rows) - idx
                        fault_detail = f"{norm['gate_code']}: {norm['gate_reason'] or norm['reason']}"
                        summary["aborted_reason"] = fault_detail
                        self._logger.warning(
                            f"[AutoVerify] 检测到手机设备/锁屏异常 ({fault_detail})，中止本轮剩余 {remaining} 个账号，待下轮重试"
                        )
                        break

                finished_at = _now_cn_iso()
                summary["finished_at"] = finished_at
                summary["duration_sec"] = round(time.monotonic() - started_mono, 2)

                self._trim_state_accounts(accounts, keep_keys)
                state["running"] = False
                state["updated_at"] = finished_at
                state["last_round"] = dict(summary)
                if next_interval_sec is not None:
                    if not self._stop_event.is_set():
                        next_dt = datetime.now(tz=TZ_CN) + timedelta(seconds=max(0.0, float(next_interval_sec)))
                        state["next_run_at"] = next_dt.isoformat(timespec="seconds")
                    else:
                        state["next_run_at"] = ""
                self._save_state(state)
                self._append_record(summary)

                self._logger.info(
                    f"[AutoVerify] 第 {round_id} 轮结束 | 待处理={summary['pending_scanned']} | 执行={summary['processed']} "
                    f"| 通过={summary['passed']} | 待确认={summary['pending_manual']} | 阻断={summary['blocked']} "
                    f"| 失败={summary['failed']} | 跳过(已过={summary['skipped_already_passed']}, "
                    f"已记={summary['skipped_already_recorded']}, 达上限={summary['skipped_retry_exhausted']}, "
                    f"登录中={summary['skipped_active_login']}) | 耗时={summary['duration_sec']}s"
                    + (f" | 中止原因={summary['aborted_reason']}" if summary["aborted_reason"] else "")
                )
                return summary
            finally:
                if state.get("running"):
                    state["running"] = False
                    state["updated_at"] = _now_cn_iso()
                    self._save_state(state)
        finally:
            if file_lock is not None:
                file_lock.release()
            self._run_lock.release()

    def _run_loop(self) -> None:
        self._logger.info(
            f"[AutoVerify] 后台定时任务已启动 | 间隔={self.interval_sec:.0f}s | 首次延迟={self.startup_delay_sec:.0f}s "
            f"| proxy={self.proxy or '默认/直连'} | click_confirm_choice={self.click_confirm_choice} "
            f"| max_clicks={self.max_clicks} | DB只读不改写"
        )
        if self.startup_delay_sec > 0 and self._stop_event.wait(timeout=self.startup_delay_sec):
            self._logger.info("[AutoVerify] 后台定时任务在首次扫描前已收到停机信号，退出")
            return
        while not self._stop_event.is_set():
            try:
                self.run_once(trigger="scheduled", next_interval_sec=self.interval_sec)
            except Exception as exc:
                self._logger.warning(f"[AutoVerify] 定时扫描循环发生未捕获异常: {format_exc_summary(exc)}")
            if self._stop_event.wait(timeout=self.interval_sec):
                break
        self._logger.info("[AutoVerify] 后台定时任务已停止")

    def start(self) -> bool:
        with self._thread_lock:
            if self._thread is not None and self._thread.is_alive():
                return True
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="gcheckin-auto-verify",
                daemon=True,
            )
            self._thread.start()
        return True

    def stop(self, timeout_sec: float = 5.0) -> None:
        self._stop_event.set()
        with self._thread_lock:
            thread = self._thread
            self._thread = None
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=max(0.1, float(timeout_sec)))

    def is_running(self) -> bool:
        with self._thread_lock:
            return self._thread is not None and self._thread.is_alive()


def _make_active_email_checker(manager: Optional[LoginTaskManager]) -> Optional[Callable[[str], bool]]:
    if manager is None:
        return None

    def _is_active(email: str) -> bool:
        clean = str(email or "").strip().lower()
        if not clean:
            return False
        with manager._lock:
            return clean in manager._active_emails

    return _is_active


def create_auto_verify_scheduler(
    *,
    db_path: Path = DEFAULT_CHECKIN_DB_PATH,
    profile_base_dir: str = PROFILE_BASE_DIR,
    proxy: Optional[str] = PROXY,
    interval_sec: float = AUTO_VERIFY_INTERVAL_SEC,
    startup_delay_sec: float = AUTO_VERIFY_STARTUP_DELAY_SEC,
    scan_limit: int = AUTO_VERIFY_SCAN_LIMIT,
    click_confirm_choice: bool = AUTO_VERIFY_CLICK_CONFIRM_CHOICE,
    max_clicks: int = AUTO_VERIFY_MAX_CLICKS,
    retry_non_passed: bool = AUTO_VERIFY_RETRY_NON_PASSED,
    max_failed_retries: int = AUTO_VERIFY_MAX_FAILED_RETRIES,
    udid: Optional[str] = AUTO_VERIFY_UDID,
    runs_root: Path = AUTO_VERIFY_RUNS_ROOT,
    records_path: Path = AUTO_VERIFY_RECORDS_PATH,
    state_path: Path = AUTO_VERIFY_STATE_PATH,
    lock_path: Path = AUTO_VERIFY_LOCK_PATH,
    verify_fn: Optional[Callable[..., Any]] = None,
    active_email_checker: Optional[Callable[[str], bool]] = None,
    logger: Optional[logging.Logger] = None,
) -> PendingVerifyScheduler:
    return PendingVerifyScheduler(
        db_path=db_path,
        profile_base_dir=profile_base_dir,
        proxy=proxy,
        interval_sec=interval_sec,
        startup_delay_sec=startup_delay_sec,
        scan_limit=scan_limit,
        click_confirm_choice=click_confirm_choice,
        max_clicks=max_clicks,
        retry_non_passed=retry_non_passed,
        max_failed_retries=max_failed_retries,
        udid=udid,
        runs_root=runs_root,
        records_path=records_path,
        state_path=state_path,
        lock_path=lock_path,
        verify_fn=verify_fn,
        active_email_checker=active_email_checker,
        logger=logger,
    )


def format_auto_verify_status(state_path: Path = AUTO_VERIFY_STATE_PATH, *, limit: int = 30) -> str:
    """格式化打印本地自动验证记录快照（只读）。"""
    target = Path(state_path)
    if not target.is_file():
        return f"暂无自动验证记录（状态文件尚未生成：{target}）"
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return f"读取自动验证状态文件失败 ({target}): {exc}"

    last_round = data.get("last_round") if isinstance(data.get("last_round"), dict) else {}
    accounts = data.get("accounts") if isinstance(data.get("accounts"), dict) else {}
    lines = [
        "=== Google 账号登记 · 定时自动验证记录概览（DB 零修改模式） ===",
        f"状态文件: {target}",
        f"运行中: {'是' if data.get('running') else '否'} | 扫描间隔: {data.get('interval_sec', '-')}s | 下次计划: {data.get('next_run_at') or '-'}",
        f"最近更新: {data.get('updated_at') or '-'} | proxy={data.get('proxy') or '-'} | click_confirm_choice={data.get('click_confirm_choice')} | max_clicks={data.get('max_clicks')}",
    ]
    if last_round:
        lines.append(
            f"最近一轮 [{last_round.get('round_id') or '-'}] ({last_round.get('trigger') or '-'}): "
            f"扫描={last_round.get('pending_scanned', 0)} | 执行={last_round.get('processed', 0)} "
            f"| 通过={last_round.get('passed', 0)} | 待确认={last_round.get('pending_manual', 0)} "
            f"| 阻断={last_round.get('blocked', 0)} | 失败={last_round.get('failed', 0)} "
            f"| 耗时={last_round.get('duration_sec', 0)}s"
        )
        if last_round.get("aborted_reason"):
            lines.append(f"  本轮中止原因: {last_round['aborted_reason']}")

    entries = sorted(
        (v for v in accounts.values() if isinstance(v, dict)),
        key=lambda item: str(item.get("last_checked_at") or ""),
        reverse=True,
    )
    lines.append(f"已记录账号总数: {len(entries)}（展示最近 {min(len(entries), max(1, int(limit)))} 条）")
    for item in entries[: max(1, int(limit))]:
        verdict = "通过" if item.get("passed") else str(item.get("code") or "failed")
        lines.append(
            f"  [{item.get('last_checked_at') or '-'}] key={item.get('access_key') or '-'} "
            f"| email={item.get('email') or '-'} | 结果={verdict} | 次数={item.get('attempts', 0)} "
            f"| 说明={item.get('reason') or '-'} | 证据={item.get('run_dir') or '-'}"
        )
    return "\n".join(lines)


class ProgressQueryRequest(BaseModel):
    access_key: str
    email: str


class CheckinInteractionController(LoginInteractionController):
    """拦截登录成功瞬间的文案，替换为统一排队提示（含实时人数），其余流程 100% 沿用底座。"""

    def __init__(
        self,
        *args: Any,
        message_provider: Optional[Callable[[str], str]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._message_provider = message_provider

    def set_state(
        self,
        state: str,
        message: str,
        *,
        profile_dir: Optional[str] = None,
        screenshot_path: Optional[str] = None,
        context_screenshot_bytes: Optional[bytes] = None,
        clear_frame: bool = True,
    ) -> None:
        final_msg = message
        if state == "success":
            if callable(self._message_provider):
                try:
                    final_msg = self._message_provider(self.email)
                except Exception:
                    final_msg = SUCCESS_CHECKIN_MESSAGE
            else:
                final_msg = SUCCESS_CHECKIN_MESSAGE
        super().set_state(
            state,
            final_msg,
            profile_dir=profile_dir,
            screenshot_path=screenshot_path,
            context_screenshot_bytes=context_screenshot_bytes,
            clear_frame=clear_frame,
        )


def create_checkin_task_manager(
    *,
    key_store: Optional[CheckinKeyStore] = None,
    profile_base_dir: str = PROFILE_BASE_DIR,
    proxy: Optional[str] = PROXY,
    max_concurrent: int = MAX_CONCURRENT_BROWSERS,
    max_queued: int = MAX_QUEUED_TASKS,
    headless: bool = BACKGROUND_HEADLESS,
    interaction_timeout_sec: float = INTERACTION_TIMEOUT_SEC,
    max_task_duration_sec: float = MAX_TASK_DURATION_SEC,
    heartbeat_timeout_sec: float = HEARTBEAT_TIMEOUT_SEC,
    task_runner: Optional[Callable[..., Any]] = None,
    proxy_health_checker: Optional[Callable[[], Tuple[bool, str]]] = None,
) -> LoginTaskManager:
    """构建默认绑定 CheckinKeyStore 与独立账号目录的任务管理器。"""
    store = key_store or CheckinKeyStore()
    return LoginTaskManager(
        key_store=store,
        profile_base_dir=profile_base_dir,
        proxy=proxy,
        max_concurrent=max_concurrent,
        max_queued=max_queued,
        headless=headless,
        interaction_timeout_sec=interaction_timeout_sec,
        max_task_duration_sec=max_task_duration_sec,
        heartbeat_timeout_sec=heartbeat_timeout_sec,
        task_runner=task_runner,
        proxy_health_checker=proxy_health_checker,
        support_contact=SUPPORT_CONTACT,
        controller_factory=lambda *args, **kwargs: CheckinInteractionController(
            *args,
            message_provider=lambda email: store.build_queue_message(ensure_email_included=email),
            **kwargs,
        ),
    )


def create_checkin_app(
    task_manager: Optional[LoginTaskManager] = None,
    *,
    audit_log_path: Optional[Path] = None,
    audit_log_download_path: Optional[str] = None,
    auto_verify_scheduler: Optional[PendingVerifyScheduler] = None,
) -> FastAPI:
    holder: Dict[str, Optional[LoginTaskManager]] = {"mgr": task_manager}
    mgr_lock = threading.Lock()

    def _get_or_create_manager() -> LoginTaskManager:
        if holder["mgr"] is None:
            with mgr_lock:
                if holder["mgr"] is None:
                    holder["mgr"] = create_checkin_task_manager()
        return holder["mgr"]

    fastapi_app = create_app(
        task_manager=task_manager,
        audit_log_path=audit_log_path if audit_log_path is not None else AUDIT_LOG_PATH,
        audit_log_download_path=(
            AUDIT_LOG_DOWNLOAD_PATH
            if audit_log_download_path is None
            else audit_log_download_path
        ),
        task_manager_factory=_get_or_create_manager,
        index_html_path=STATIC_INDEX_PATH,
        app_title="Google 账号登记",
        shop_from_prefix="checkin",
        audit_log=checkin_audit_logger,
    )

    if auto_verify_scheduler is not None:
        base_lifespan = fastapi_app.router.lifespan_context

        @asynccontextmanager
        async def _checkin_lifespan(app_instance: FastAPI):
            async with base_lifespan(app_instance):
                auto_verify_scheduler.start()
                try:
                    yield
                finally:
                    auto_verify_scheduler.stop()

        fastapi_app.router.lifespan_context = _checkin_lifespan

    @fastapi_app.post("/api/progress")
    def query_progress(req: ProgressQueryRequest, request: Request) -> Dict[str, Any]:
        manager = _get_or_create_manager()
        client_ip = _resolve_client_ip(request)
        manager._check_bad_key_rate(client_ip)

        clean_key = str(req.access_key or "").strip()
        clean_email = str(req.email or "").strip()
        if not clean_key:
            raise HTTPException(status_code=400, detail="请输入访问密钥")
        if not clean_email or "@" not in clean_email:
            raise HTTPException(status_code=400, detail="请输入有效的 Google 账号邮箱")

        store = manager.key_store
        if not isinstance(store, CheckinKeyStore):
            raise HTTPException(status_code=500, detail="当前台账不支持进度查询")

        try:
            res = store.query_progress(clean_key, clean_email, client_ip=client_ip)
        except KeyRejectedError as exc:
            if exc.status_code == 403 and "不存在" in exc.detail:
                manager._record_bad_key_hit(client_ip)
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)

        manager._clear_bad_key_hits(client_ip)
        return res

    return fastapi_app


app = create_checkin_app()

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Google 账号登录登记 Web 服务（内置每小时只读扫描待处理账号的自动验证定时任务）"
    )
    parser.add_argument(
        "--verify-once",
        action="store_true",
        help="立即执行一轮待处理账号自动验证（只读 DB、不改数据库字段，仅写本地记录）后退出",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="配合 --verify-once 使用：忽略历史本地记录跳过规则，强制重跑当前待处理账号",
    )
    parser.add_argument(
        "--verify-status",
        action="store_true",
        help="查看本地自动验证状态快照与最近账号处理记录后退出",
    )
    parser.add_argument(
        "--no-auto-verify",
        action="store_true",
        help="启动 Web 服务时临时关闭后台定时自动验证任务",
    )
    cli_args = parser.parse_args()

    if cli_args.verify_status:
        print(format_auto_verify_status(AUTO_VERIFY_STATE_PATH))
        raise SystemExit(0)

    if cli_args.verify_once:
        once_scheduler = create_auto_verify_scheduler()
        round_res = once_scheduler.run_once(trigger="cli_once", force=cli_args.force)
        print(json.dumps(round_res, ensure_ascii=False, indent=2))
        failed_db = str(round_res.get("aborted_reason") or "").startswith("db_read_error")
        raise SystemExit(1 if failed_db else 0)

    usable_cnt = CheckinKeyStore().count_usable_keys()
    print(f"当前可用登记密钥数: {usable_cnt}")
    print(f"浏览器运行模式: {'后台零窗口静默（不抢占主机焦点）' if BACKGROUND_HEADLESS else '可见窗口模式'}")
    if usable_cnt == 0:
        print("[提示] 当前暂无可用登记密钥，请运行 python tools/google_checkin/key_store.py --generate 20 生成密钥")
    print(f"本机访问地址: http://127.0.0.1:{PORT}")
    for lan_ip in get_lan_ipv4_addresses():
        print(f"手机/局域网访问地址: http://{lan_ip}:{PORT}")

    proxy_supervisor: Optional[DedicatedProxySupervisor] = None
    task_manager: Optional[LoginTaskManager] = None
    scheduler_proxy: Optional[str] = PROXY
    if PROXY is None and DEDICATED_PROXY_ENABLED:
        proxy_supervisor = DedicatedProxySupervisor(
            clash_exe=DEDICATED_PROXY_CLASH_EXE,
            profile_path=DEDICATED_PROXY_PROFILE,
            primary_node=DEDICATED_PROXY_NODE,
            fallback_nodes=DEDICATED_PROXY_FALLBACK_NODES,
            listen_port=DEDICATED_PROXY_PORT,
            interface_name=DEDICATED_PROXY_INTERFACE,
        )
        try:
            proxy_supervisor.start(wait_ready_sec=10.0)
        except Exception as exc:
            print(f"[Proxy/严重错误] 独立登记代理启动失败: {exc}")
            raise SystemExit(1)
        atexit.register(proxy_supervisor.stop)
        scheduler_proxy = proxy_supervisor.proxy_url
        task_manager = create_checkin_task_manager(
            proxy=proxy_supervisor.proxy_url,
            proxy_health_checker=proxy_supervisor.check_available,
        )
    elif PROXY is not None:
        print(f"[Proxy] 使用手动指定代理: {PROXY or '直连'}")
        conflict_tip = get_windows_system_proxy_conflict(PROXY)
        if conflict_tip:
            print(f"[Proxy/省流警告] {conflict_tip}")
        ok, ms, probe_err = probe_proxy_connectivity(PROXY, timeout_sec=6.0)
        if ok:
            print(f"[Proxy] 指定代理连通性自检通过 (Google 响应 {ms}ms)")
        else:
            print(f"[Proxy/警告] 指定代理暂未连通 ({probe_err})，客户提交时将提示联系售后")
        scheduler_proxy = PROXY
        task_manager = create_checkin_task_manager(
            proxy=PROXY,
            proxy_health_checker=make_cached_proxy_checker(PROXY),
        )
    else:
        fallback_proxy = get_proxy_url()
        scheduler_proxy = fallback_proxy if fallback_proxy is not None else ""
        task_manager = create_checkin_task_manager(
            proxy=None,
            proxy_health_checker=make_cached_proxy_checker(fallback_proxy),
        )

    auto_verify_scheduler: Optional[PendingVerifyScheduler] = None
    if AUTO_VERIFY_ENABLED and not cli_args.no_auto_verify:
        auto_verify_scheduler = create_auto_verify_scheduler(
            db_path=task_manager.key_store.db_path,
            profile_base_dir=task_manager.profile_base_dir,
            proxy=scheduler_proxy,
            active_email_checker=_make_active_email_checker(task_manager),
        )
        atexit.register(auto_verify_scheduler.stop)
        print(
            f"[AutoVerify] 已启用定时自动验证: 每 {AUTO_VERIFY_INTERVAL_SEC:.0f}s 扫描待处理队列 "
            f"(首次延迟 {AUTO_VERIFY_STARTUP_DELAY_SEC:.0f}s, proxy={scheduler_proxy or '直连'}, "
            f"click_confirm_choice={AUTO_VERIFY_CLICK_CONFIRM_CHOICE}, "
            f"max_clicks={AUTO_VERIFY_MAX_CLICKS}, 严格不修改数据库字段)"
        )
        print(f"[AutoVerify] 状态快照: {AUTO_VERIFY_STATE_PATH}")
        print(f"[AutoVerify] 明细记录: {AUTO_VERIFY_RECORDS_PATH}")
        print(f"[AutoVerify] 运行日志: {AUTO_VERIFY_LOG_PATH}")
        print(f"[AutoVerify] 验证证据: {AUTO_VERIFY_RUNS_ROOT}")
    else:
        print("[AutoVerify] 定时自动验证任务当前未启用")

    run_app = create_checkin_app(
        task_manager,
        auto_verify_scheduler=auto_verify_scheduler,
    )

    tunnel = TunnelSupervisor(
        exe_path=FRPC_EXE_PATH,
        config_path=FRPC_CONFIG_PATH,
        public_url=PUBLIC_CHECKIN_URL,
    )
    if AUTO_START_TUNNEL and tunnel.start():
        print(f"已随服务自动拉起内网穿透 -> 公网地址: {PUBLIC_CHECKIN_URL}")
        atexit.register(tunnel.stop)
    elif AUTO_START_TUNNEL:
        print(f"[提示] 未检测到内网穿透文件 ({FRPC_EXE_PATH} / {FRPC_CONFIG_PATH})，当前仅本机/局域网可访问")

    display_host = "127.0.0.1" if HOST in ("0.0.0.0", "::", "") else HOST
    print(f"[google_checkin] 本机页面（点击访问）: http://{display_host}:{PORT}")
    if AUDIT_LOG_DOWNLOAD_PATH:
        dl_route = AUDIT_LOG_DOWNLOAD_PATH if AUDIT_LOG_DOWNLOAD_PATH.startswith("/") else f"/{AUDIT_LOG_DOWNLOAD_PATH}"
        print(f"[google_checkin] 审计日志下载直链（仅内部使用）: http://{display_host}:{PORT}{dl_route}")
        if PUBLIC_CHECKIN_URL:
            print(f"[google_checkin] 公网审计日志下载直链: {PUBLIC_CHECKIN_URL.rstrip('/')}{dl_route}")
    try:
        uvicorn.run(run_app, host=HOST, port=PORT, workers=1)
    finally:
        if auto_verify_scheduler is not None:
            auto_verify_scheduler.stop()
        tunnel.stop()
        if proxy_supervisor is not None:
            proxy_supervisor.stop()
