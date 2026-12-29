# -*- coding: utf-8 -*-
"""
反重力已登录账号后台定时自动过验模块 (`tools/google_qr_sms/auto_worker.py`)。

单一职责（高内聚、低耦合）：
- 按固定间隔（默认 60s）串行扫描 `CheckinKeyStore` 中「待处理 + 已登录有目录 + 已有 RT 或反重力单 + 未被预检终结」的订单；
- 直接复用 `run.run_once` 执行过验（不复制浏览器与发短信逻辑）；
- 支持「香港低成本优先（最多 3 次）→ 美区自租发信兜底（最多 2 次）」两阶段自动级联，也兼容单通道模式；
- 每次尝试均向 `logs/auto_verify_audit.jsonl` 追加 1 条无敏感信息的全字段结构化留痕，方便复盘统计；
- 严守 4 条硬规则：
  1. 检测到人脸/自拍双选项（`face_verify_available`）立即跳过、不发短信、写备注待人工；
  2. 每个账号的自动尝试次数持久化落库（服务重启不重置，香港 3 次 + 美区 2 次）；
  3. 美区兜底每账号全生命周期累计最多自动购买 1 次新手机号（持久化落库硬上限）；
  4. 只有实锤执行并完成过验（`already_verified`）才改前台状态为 `approved`；
     若接口返回 `no_verification_needed`（未触发任何验证且无截图），按保守策略暂停写备注待人工核实，
     其余一切异常情况同样只写后台备注（`admin_note`），不改前台状态。
"""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import threading
import time
from typing import Any, Callable, Mapping, Optional, Tuple

from core.logging_utils import is_file_logging_disabled
from core.paths import DEFAULT_LOG_DIR
from tools.google_login.key_store import TZ_CN
from tools.google_qr_sms.aipax_qr_verify import AIPAX_GLOBAL_BLOCKER_CODES
from tools.google_qr_sms.key_store import (
    AUTO_VERIFY_SKIP_PRECHECK_STATUSES,
    DEFAULT_PROXY_URL,
    CheckinKeyStore,
    checkin_audit_logger,
)
from tools.google_qr_sms.profile_sms import validate_profile_dir
from tools.google_qr_sms.run import DEFAULT_QR_EXECUTOR, run_once

DEFAULT_AUTO_VERIFY_INTERVAL_SEC = 60.0
DEFAULT_AUTO_VERIFY_MAX_ATTEMPTS = 2
DEFAULT_AUTO_VERIFY_HK_MAX_ATTEMPTS = 3
DEFAULT_AUTO_VERIFY_US_MAX_ATTEMPTS = 2
DEFAULT_AUTO_VERIFY_MAX_NEW_CARDS = 1
DEFAULT_AUTO_VERIFY_INITIAL_DELAY_SEC = 5.0
DEFAULT_AUTO_VERIFY_AUDIT_PATH = DEFAULT_LOG_DIR / "auto_verify_audit.jsonl"

_AUDIT_LOG_LOCK = threading.Lock()
_SKIP_PRECHECK_SET = frozenset(AUTO_VERIFY_SKIP_PRECHECK_STATUSES)

# 仅实锤执行并完成过验（already_verified）才允许自动修改客户前台状态为 approved（Fail-Closed）；
# 2026-12-29 实盘纠偏（elesukeyumu879）：付费客户反馈未过验但接口返回 no_verification_needed 时，
# 本端实际未执行任何验证也无凭证截图，绝不可盲目自动标为「验证已通过」，必须暂停写备注交人工核实客户真实报错。
_VERIFIED_OK_STATUSES = frozenset({"already_verified"})

# 账号/会话本身的确定性不可自愈状态：命中后首轮即停手写备注交人工（切香港/美区也救不了，避免白跑）
_NON_RETRYABLE_STATUSES = frozenset(
    {
        "forbidden",
        "not_logged_in",
        "rt_invalid",
        "oauth_2fa_required",
        "oauth_reauth_required",
    }
)
_US_NON_RETRYABLE_ERROR_CODES = frozenset(
    {
        "insufficient_balance",
        "suspected_ip_or_env_limit",
        "uncertain_auto_rent",
        "target_rejected",
        "missing_credentials",
        "auth_failed",
    }
)
_NON_RETRYABLE_ERROR_CODES = _US_NON_RETRYABLE_ERROR_CODES | AIPAX_GLOBAL_BLOCKER_CODES
_US_GLOBAL_STOP_CYCLE_ERROR_CODES = frozenset(
    {
        "insufficient_balance",
        "out_of_stock",
        "missing_credentials",
        "auth_failed",
    }
)
# 单通道模式下的全局阻断错误码：命中后提前结束本轮扫描，避免把其余排单白白耗掉尝试次数
_GLOBAL_STOP_CYCLE_ERROR_CODES = _US_GLOBAL_STOP_CYCLE_ERROR_CODES | AIPAX_GLOBAL_BLOCKER_CODES


def is_antigravity_issue(issue_desc: str) -> bool:
    """判定客户提交的问题类型文本是否提及反重力（用于历史无 RT 订单兼容兜底）。"""
    low = str(issue_desc or "").strip().lower()
    return ("反重力" in low) or ("antigravity" in low)


def _is_hk_channel_blocker(err_code: str) -> bool:
    code = str(err_code or "").strip().lower()
    return (code in AIPAX_GLOBAL_BLOCKER_CODES) or code.startswith("hk_ip_check_")


def _short_reason(record: Mapping[str, Any]) -> str:
    msg = str(record.get("error_message") or "").strip().replace("\n", " ")
    status = str(record.get("final_status") or "").strip()
    code = str(record.get("error_code") or "").strip()
    if msg:
        return msg[:140]
    if code and status and code != status:
        return f"{status}/{code}"
    return status or code or "未通过"


def _shot_hint(record: Mapping[str, Any]) -> str:
    shot = str(record.get("screenshot") or "").strip()
    if not shot:
        return ""
    return f"（截图：{Path(shot).name}）"


def _append_auto_audit_record(
    path: Optional[Path],
    record: Mapping[str, Any],
    *,
    is_default_path: bool = True,
) -> None:
    """追加 1 条结构化自动过验留痕记录（单测禁盘模式跳过默认 logs 写盘，显式传入路径始终写入）。"""
    if path is None:
        return
    if is_default_path and is_file_logging_disabled():
        return
    line = json.dumps(dict(record), ensure_ascii=False) + "\n"
    with _AUDIT_LOG_LOCK:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass


def classify_auto_outcome(
    ok: bool,
    record: Mapping[str, Any],
    *,
    next_attempt: int,
    max_attempts: int,
    ts_label: str = "",
    stage_label: str = "",
    stage_attempt: int = 0,
    stage_max: int = 0,
    has_fallback: bool = False,
    is_fallback_stage: bool = False,
) -> Tuple[str, bool, str]:
    """根据 `run_once` 返回结果生成 `(auto_status, mark_approved, admin_note_line)`。"""
    ts = ts_label or datetime.now(tz=TZ_CN).strftime("%m-%d %H:%M")
    stage_prefix = f"·{stage_label}" if stage_label else ""
    tag_head = f"[自动{stage_prefix} {ts}]"
    status = str(record.get("final_status") or "").strip()
    err_code = str(record.get("error_code") or "").strip()
    shot_part = _shot_hint(record)

    # 1. 实锤执行并完成过验：唯一允许改前台状态为 approved 的分支
    if ok and status in _VERIFIED_OK_STATUSES:
        exec_name = str(record.get("executor") or "").strip().lower()
        if exec_name == "aipax":
            job_id = str(record.get("aipax_job_id") or "").strip() or "-"
            billed_cnt = int(record.get("aipax_billed_count") or (1 if record.get("aipax_billed") else 0))
            rem_q = record.get("aipax_remaining_quota")
            rem_part = f"，卡余 {rem_q}" if rem_q is not None else ""
            card_tag = f"渠道 aipax，任务 {job_id}，扣次 {billed_cnt}{rem_part}"
        else:
            sender = str(record.get("sender_number") or "").strip() or "-"
            rented_cnt = int(record.get("new_cards_rented") or 0)
            card_tag = f"发信号码 {sender}，新租卡 {rented_cnt} 张"
        has_email_shot = bool(record.get("success_screenshot_has_email")) and bool(str(record.get("screenshot") or "").strip())
        img_tag = "，已附带邮箱成功截图" if has_email_shot else ""
        return (
            "done",
            True,
            f"{tag_head} 已自动验证通过并复核确认（{card_tag}{img_tag}），已更新前台状态为「验证已通过」。",
        )

    # 1b. 接口返回「无需验证」：本端未触发任何验证也无截图，保守暂停交人工向客户索要报错截图核实，绝不盲目标通过
    if status == "no_verification_needed":
        return (
            "paused",
            False,
            f"{tag_head} 检测反重力接口当前未触发验证（无需验证），未执行过验且无截图，按保守策略未自动标通过；请核实客户实际报错截图（如是否选错场景/本地节点/登录态缓存问题）。",
        )

    # 2. 检测到人脸/自拍双选项：直接跳过、不发短信、不再重试，留备注给你先扫脸过一验
    if status == "face_verify_available" or err_code == "face_verify_available":
        opts = record.get("selection_options") or []
        opt_part = f"；选项：{' / '.join(str(x)[:30] for x in opts[:3])}" if opts else ""
        return (
            "skipped_face",
            False,
            f"{tag_head} 检测到人脸自拍双选项，已跳过（未发短信）{opt_part}{shot_part}；请先完成人脸一验后再处理。",
        )

    # 3. 账号/登录态本身不可自愈（封禁/掉线/2FA/RT 失效）：无论单通道还是双阶段均立即停手，切美区也无效
    if status in _NON_RETRYABLE_STATUSES:
        return (
            "paused",
            False,
            f"{tag_head} 已暂停待人工：{_short_reason(record)}{shot_part}",
        )

    reason = _short_reason(record)

    # 4. 双阶段主通道（香港低成本）未通过：香港通道全局阻断或 3 次用尽时，自动切入美区兜底通道
    if has_fallback and not is_fallback_stage:
        cur_s = max(1, int(stage_attempt or next_attempt))
        max_s = max(1, int(stage_max or max_attempts))
        if _is_hk_channel_blocker(err_code):
            return (
                "retry_wait",
                False,
                f"{tag_head} 香港低成本通道暂不可用（{reason}）{shot_part}，已跳过剩余香港重试，下轮自动切换美区节点租号发信兜底。",
            )
        if cur_s >= max_s:
            return (
                "retry_wait",
                False,
                f"{tag_head} 第 {cur_s}/{max_s} 次仍未通过（{reason}）{shot_part}，下轮自动切换美区节点租号发信兜底。",
            )
        return (
            "retry_wait",
            False,
            f"{tag_head} 第 {cur_s}/{max_s} 次未通过（{reason}）{shot_part}，下轮继续重试。",
        )

    # 5. 单通道或美区兜底阶段的确定性错误：立即停手待人工
    if err_code in _NON_RETRYABLE_ERROR_CODES or err_code.startswith("hk_ip_check_"):
        return (
            "paused",
            False,
            f"{tag_head} 已暂停待人工：{reason}{shot_part}",
        )

    # 6. 单通道或美区兜底阶段的瞬态重试与最终上限收尾
    cur_label = f"{stage_attempt}/{stage_max}" if (stage_attempt > 0 and stage_max > 0) else f"{next_attempt}/{max_attempts}"
    if next_attempt >= max_attempts:
        return (
            "paused",
            False,
            f"{tag_head} 第 {cur_label} 次自动尝试未通过（{reason}）{shot_part}，已达自动上限请人工处理。",
        )
    return (
        "retry_wait",
        False,
        f"{tag_head} 第 {cur_label} 次自动尝试未通过（{reason}）{shot_part}，下轮自动重试。",
    )


class AutoVerifyWorker:
    """随 `web_server.py` 启动的单线程串行定时处理器（支持香港优先 → 美区兜底两阶段自动级联）。"""

    def __init__(
        self,
        store: CheckinKeyStore,
        *,
        executor: str = DEFAULT_QR_EXECUTOR,
        proxy: Optional[str] = DEFAULT_PROXY_URL,
        fallback_executor: str = "",
        fallback_proxy: Optional[str] = None,
        primary_max_attempts: Optional[int] = None,
        fallback_max_attempts: int = 0,
        interval_sec: float = DEFAULT_AUTO_VERIFY_INTERVAL_SEC,
        initial_delay_sec: float = DEFAULT_AUTO_VERIFY_INITIAL_DELAY_SEC,
        max_attempts_per_order: int = DEFAULT_AUTO_VERIFY_MAX_ATTEMPTS,
        max_new_cards_per_order: int = DEFAULT_AUTO_VERIFY_MAX_NEW_CARDS,
        show_browser: bool = False,
        audit_log_path: Optional[Path | str] = None,
        run_once_fn: Callable[..., Tuple[bool, dict[str, Any]]] = run_once,
    ) -> None:
        self.store = store
        self.executor = str(executor or DEFAULT_QR_EXECUTOR).strip().lower()
        self.proxy = proxy
        self.fallback_executor = str(fallback_executor or "").strip().lower()
        self.fallback_proxy = fallback_proxy if fallback_proxy is not None else DEFAULT_PROXY_URL
        self.has_fallback = bool(self.fallback_executor and int(fallback_max_attempts or 0) > 0)
        if self.has_fallback:
            self.primary_max_attempts = max(
                1,
                int(primary_max_attempts if primary_max_attempts is not None else DEFAULT_AUTO_VERIFY_HK_MAX_ATTEMPTS),
            )
            self.fallback_max_attempts = max(1, int(fallback_max_attempts))
            self.max_attempts_per_order = self.primary_max_attempts + self.fallback_max_attempts
        else:
            self.primary_max_attempts = max(1, int(max_attempts_per_order))
            self.fallback_max_attempts = 0
            self.max_attempts_per_order = self.primary_max_attempts
        self.interval_sec = max(5.0, float(interval_sec))
        self.initial_delay_sec = max(0.0, float(initial_delay_sec))
        self.max_new_cards_per_order = max(0, int(max_new_cards_per_order))
        self.show_browser = bool(show_browser)
        self._audit_log_is_default = audit_log_path is None
        self.audit_log_path: Optional[Path] = (
            DEFAULT_AUTO_VERIFY_AUDIT_PATH
            if audit_log_path is None
            else (Path(audit_log_path) if str(audit_log_path).strip() else None)
        )
        self._run_once_fn = run_once_fn
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._cycle_lock = threading.Lock()

    def _resolve_stage(self, prev_attempts: int) -> Tuple[str, str, Optional[str], int, int, bool, str]:
        """根据已累计尝试次数确定本次执行阶段，返回 `(stage_name, executor, proxy, stage_attempt, stage_max, is_fallback, cn_label)`。"""
        if self.has_fallback:
            if prev_attempts < self.primary_max_attempts:
                return (
                    f"hk_{self.executor}",
                    self.executor,
                    self.proxy,
                    prev_attempts + 1,
                    self.primary_max_attempts,
                    False,
                    "香港低成本",
                )
            return (
                f"us_{self.fallback_executor}",
                self.fallback_executor,
                self.fallback_proxy,
                (prev_attempts - self.primary_max_attempts) + 1,
                self.fallback_max_attempts,
                True,
                "美区兜底",
            )
        return (
            self.executor,
            self.executor,
            self.proxy,
            prev_attempts + 1,
            self.max_attempts_per_order,
            False,
            "",
        )

    def _emit_audit(self, payload: Mapping[str, Any]) -> None:
        _append_auto_audit_record(
            self.audit_log_path,
            {"ts": datetime.now(tz=TZ_CN).strftime("%Y-%m-%d %H:%M:%S"), **dict(payload)},
            is_default_path=self._audit_log_is_default,
        )

    def process_one_cycle(self) -> int:
        """执行一轮串行扫描，返回本轮实际处理（含跳过写备注）的订单数。"""
        if not self._cycle_lock.acquire(blocking=False):
            return 0
        processed = 0
        try:
            candidates = self.store.list_auto_verify_candidates(
                max_attempts=self.max_attempts_per_order,
                limit=30,
                antigravity_only=True,
            )
            for order in candidates:
                if self._stop_event.is_set():
                    break
                antigravity_rt = str(order.get("antigravity_rt") or "").strip()
                ag_precheck_status = str(order.get("ag_precheck_status") or "").strip().lower()
                issue_desc = str(order.get("issue_desc") or "")
                if ag_precheck_status in _SKIP_PRECHECK_SET:
                    continue
                if not antigravity_rt and not is_antigravity_issue(issue_desc):
                    continue

                access_key = str(order.get("access_key") or "").strip()
                email = str(order.get("bound_email") or "").strip()
                profile_dir = str(order.get("profile_dir") or "").strip()
                totp_secret = str(order.get("totp_secret") or "").strip()
                prev_attempts = int(order.get("auto_attempts") or 0)
                prev_new_cards = int(order.get("auto_new_cards") or 0)
                next_attempt = prev_attempts + 1
                remaining_cards = max(0, self.max_new_cards_per_order - prev_new_cards)

                (
                    stage_name,
                    stage_executor,
                    stage_proxy,
                    stage_attempt,
                    stage_max,
                    is_fallback_stage,
                    stage_cn_label,
                ) = self._resolve_stage(prev_attempts)

                valid_dir, bad_reason = validate_profile_dir(profile_dir)
                if valid_dir is None:
                    ts = datetime.now(tz=TZ_CN).strftime("%m-%d %H:%M")
                    self.store.record_auto_verify_outcome(
                        access_key,
                        auto_status="paused",
                        note_line=f"[自动 {ts}] 本地登录目录不可用，已暂停待人工：{bad_reason}",
                        new_cards_rented=0,
                        mark_approved=False,
                    )
                    self._emit_audit(
                        {
                            "access_key": access_key,
                            "email": email,
                            "issue_desc": issue_desc,
                            "ag_precheck_status": ag_precheck_status,
                            "has_rt": bool(antigravity_rt),
                            "stage": stage_name,
                            "executor": stage_executor,
                            "proxy": str(stage_proxy or ""),
                            "stage_attempt": stage_attempt,
                            "stage_max": stage_max,
                            "total_attempt_after": next_attempt,
                            "ok": False,
                            "final_status": "invalid_profile",
                            "error_code": "invalid_profile",
                            "error_message": bad_reason,
                            "auto_status_after": "paused",
                            "mark_approved": False,
                            "fallback_triggered": False,
                            "duration_sec": 0.0,
                        }
                    )
                    processed += 1
                    continue

                checkin_audit_logger.info(
                    f"[AutoVerify/开始] key={access_key} | email={email} | stage={stage_name} "
                    f"| executor={stage_executor} | proxy={stage_proxy or 'direct'} "
                    f"| has_rt={bool(antigravity_rt)} | precheck={ag_precheck_status or '-'} "
                    f"| stage_attempt={stage_attempt}/{stage_max} (total {next_attempt}/{self.max_attempts_per_order}) "
                    f"| remaining_us_cards={remaining_cards}"
                )

                run_t0 = time.monotonic()
                run_kwargs: dict[str, Any] = {
                    "profile_dir": str(valid_dir),
                    "totp_secret": totp_secret,
                    "refresh_token": antigravity_rt,
                    "on_refresh_token": lambda new_rt, k=access_key: self.store.save_antigravity_rt(k, new_rt),
                    "executor": stage_executor,
                    "proxy": stage_proxy,
                    "send_sms": True,
                    "stop_on_face_option": True,
                    "force_rent_new": False,
                    "auto_continue_second_verify": False,
                    "show_browser": self.show_browser,
                    "capture_success_screenshot": True,
                    "keep_success_window_open": False,
                    "finish_hold_seconds": 0,
                    "debug": False,
                }
                if self.has_fallback and not is_fallback_stage:
                    # 香港主通道每轮只执行 1 次确定性尝试，所有重试次数与落盘均由 AutoVerifyWorker 统一掌管可追溯
                    run_kwargs["auto_rent"] = False
                    run_kwargs["max_new_cards_per_run"] = 1
                    run_kwargs["retry_on_phone_limit"] = False
                    run_kwargs["max_aipax_retries"] = 0
                    run_kwargs["aipax_require_hk_ip"] = True
                else:
                    run_kwargs["auto_rent"] = remaining_cards > 0
                    run_kwargs["max_new_cards_per_run"] = remaining_cards
                    run_kwargs["retry_on_phone_limit"] = True

                try:
                    ok, rec = self._run_once_fn(**run_kwargs)
                except Exception as exc:
                    elapsed = round(max(0.0, time.monotonic() - run_t0), 2)
                    ts = datetime.now(tz=TZ_CN).strftime("%m-%d %H:%M")
                    checkin_audit_logger.warning(
                        f"[AutoVerify/异常] key={access_key} | email={email} | stage={stage_name} | {type(exc).__name__}: {exc}"
                    )
                    self.store.record_auto_verify_outcome(
                        access_key,
                        auto_status="paused",
                        note_line=f"[自动 {ts}] 自动处理出现未预期异常（{type(exc).__name__}: {str(exc)[:100]}），已暂停待人工。",
                        new_cards_rented=0,
                        mark_approved=False,
                    )
                    self._emit_audit(
                        {
                            "access_key": access_key,
                            "email": email,
                            "issue_desc": issue_desc,
                            "ag_precheck_status": ag_precheck_status,
                            "has_rt": bool(antigravity_rt),
                            "stage": stage_name,
                            "executor": stage_executor,
                            "proxy": str(stage_proxy or ""),
                            "stage_attempt": stage_attempt,
                            "stage_max": stage_max,
                            "total_attempt_after": next_attempt,
                            "ok": False,
                            "final_status": "exception",
                            "error_code": type(exc).__name__,
                            "error_message": str(exc)[:200],
                            "auto_status_after": "paused",
                            "mark_approved": False,
                            "fallback_triggered": False,
                            "duration_sec": elapsed,
                        }
                    )
                    processed += 1
                    continue

                elapsed = round(max(0.0, time.monotonic() - run_t0), 2)
                us_rented_now = max(0, int(rec.get("new_cards_rented") or 0))
                aipax_billed_now = max(
                    0,
                    int(rec.get("aipax_billed_count") or (1 if rec.get("aipax_billed") else 0)),
                )
                # 双阶段模式下 auto_new_cards 专管美区新租卡预算，绝不让香港扣次挤占美区兜底的 1 张新卡配额；
                # 单通道模式保持原语义兼容旧单测。
                rented_for_store = us_rented_now if self.has_fallback else max(us_rented_now, aipax_billed_now)

                err_code = str(rec.get("error_code") or "").strip()
                status_val = str(rec.get("final_status") or "").strip()
                hk_fast_fallback = bool(
                    self.has_fallback
                    and not is_fallback_stage
                    and not (bool(ok) and status_val in _VERIFIED_OK_STATUSES)
                    and status_val not in ("no_verification_needed", "face_verify_available")
                    and status_val not in _NON_RETRYABLE_STATUSES
                    and _is_hk_channel_blocker(err_code)
                )
                attempts_delta = (
                    max(1, self.primary_max_attempts - prev_attempts)
                    if hk_fast_fallback
                    else 1
                )
                total_attempt_after = prev_attempts + attempts_delta

                auto_status, mark_approved, note_line = classify_auto_outcome(
                    bool(ok),
                    rec,
                    next_attempt=total_attempt_after,
                    max_attempts=self.max_attempts_per_order,
                    stage_label=stage_cn_label,
                    stage_attempt=stage_attempt,
                    stage_max=stage_max,
                    has_fallback=self.has_fallback,
                    is_fallback_stage=is_fallback_stage,
                )
                fallback_triggered = bool(
                    self.has_fallback
                    and not is_fallback_stage
                    and auto_status == "retry_wait"
                    and total_attempt_after >= self.primary_max_attempts
                )

                # 读取本轮现场/结果截图：
                # 1. internal_bytes 始终存入仅后台可见的内部截图字段，方便人工复盘人脸/报错/封号/成功现场；
                # 2. proof_bytes（客户可见凭证图）严守 Fail-Closed：仅在确认通过且截图真实露出客户邮箱时附带。
                internal_bytes: Optional[bytes] = None
                shot_path_str = str(rec.get("screenshot") or "").strip()
                if shot_path_str:
                    shot_p = Path(shot_path_str)
                    if shot_p.is_file():
                        try:
                            internal_bytes = shot_p.read_bytes()
                        except OSError:
                            internal_bytes = None
                proof_bytes: Optional[bytes] = (
                    internal_bytes
                    if (mark_approved and rec.get("success_screenshot_has_email") and internal_bytes)
                    else None
                )
                self.store.record_auto_verify_outcome(
                    access_key,
                    auto_status=auto_status,
                    note_line=note_line,
                    new_cards_rented=rented_for_store,
                    attempts_delta=attempts_delta,
                    mark_approved=mark_approved,
                    review_image_bytes=proof_bytes,
                    internal_image_bytes=internal_bytes,
                )
                self._emit_audit(
                    {
                        "access_key": access_key,
                        "email": email,
                        "issue_desc": issue_desc,
                        "ag_precheck_status": ag_precheck_status,
                        "has_rt": bool(antigravity_rt),
                        "stage": stage_name,
                        "executor": stage_executor,
                        "proxy": str(stage_proxy or ""),
                        "stage_attempt": stage_attempt,
                        "stage_max": stage_max,
                        "total_attempt_after": total_attempt_after,
                        "ok": bool(ok),
                        "final_status": status_val,
                        "error_code": err_code,
                        "error_message": str(rec.get("error_message") or "")[:200],
                        "aipax_job_id": str(rec.get("aipax_job_id") or ""),
                        "aipax_billed": bool(aipax_billed_now > 0),
                        "aipax_billed_count": aipax_billed_now,
                        "aipax_remaining_quota": rec.get("aipax_remaining_quota"),
                        "us_new_cards_rented": us_rented_now,
                        "us_sender_number": str(rec.get("sender_number") or ""),
                        "has_email_proof_shot": bool(proof_bytes is not None),
                        "screenshot": Path(shot_path_str).name if shot_path_str else "",
                        "auto_status_after": auto_status,
                        "mark_approved": bool(mark_approved),
                        "fallback_triggered": fallback_triggered,
                        "duration_sec": elapsed,
                    }
                )
                processed += 1

                # 单通道模式维持原有全局熔断；双阶段模式下仅在美区兜底命中全局余额/鉴权阻断时中止本轮，
                # 香港主通道阻断已自动切换美区兜底，绝不连坐中断整轮扫描。
                if self.has_fallback:
                    should_stop_cycle = is_fallback_stage and (err_code in _US_GLOBAL_STOP_CYCLE_ERROR_CODES)
                else:
                    should_stop_cycle = (err_code in _GLOBAL_STOP_CYCLE_ERROR_CODES) or err_code.startswith("hk_ip_check_")
                if should_stop_cycle:
                    checkin_audit_logger.warning(
                        f"[AutoVerify/提前结束本轮] 命中全局阻断 {err_code}（stage={stage_name}），本轮其余排单留待下轮或人工处理"
                    )
                    break
        finally:
            self._cycle_lock.release()
        return processed

    def _run_loop(self) -> None:
        if self.initial_delay_sec > 0 and self._stop_event.wait(self.initial_delay_sec):
            return
        while not self._stop_event.is_set():
            try:
                self.process_one_cycle()
            except Exception as exc:
                checkin_audit_logger.warning(
                    f"[AutoVerify/轮询异常] {type(exc).__name__}: {exc}"
                )
            if self._stop_event.wait(self.interval_sec):
                break

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="gverify-auto-worker",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
