# -*- coding: utf-8 -*-
"""
反重力已登录账号后台定时自动过验模块 (`tools/google_qr_sms/auto_worker.py`)。

单一职责（高内聚、低耦合）：
- 按固定间隔（默认 60s）串行扫描 `CheckinKeyStore` 中「待处理 + 已登录有目录 + 反重力问题」订单；
- 直接复用 `run.run_once` 执行过验（不复制浏览器与发短信逻辑）；
- 严守 4 条硬规则：
  1. 检测到人脸/自拍双选项（`face_verify_available`）立即跳过、不发短信、写备注待人工；
  2. 每个账号最多自动尝试 2 次（持久化落库，服务重启不重置）；
  3. 每个账号全生命周期累计最多自动购买 1 次新手机号（持久化落库硬上限）；
  4. 只有实锤执行并完成过验（`already_verified`）才改前台状态为 `approved`；
     若接口返回 `no_verification_needed`（未触发任何验证且无截图），按保守策略暂停写备注待人工与客户核实，
     其余一切异常情况同样只写后台备注（`admin_note`），不改前台状态。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import threading
from typing import Any, Callable, Mapping, Optional, Tuple

from tools.google_login.key_store import TZ_CN
from tools.google_qr_sms.aipax_qr_verify import AIPAX_GLOBAL_BLOCKER_CODES
from tools.google_qr_sms.key_store import (
    DEFAULT_PROXY_URL,
    CheckinKeyStore,
    checkin_audit_logger,
)
from tools.google_qr_sms.profile_sms import validate_profile_dir
from tools.google_qr_sms.run import DEFAULT_QR_EXECUTOR, run_once

DEFAULT_AUTO_VERIFY_INTERVAL_SEC = 60.0
DEFAULT_AUTO_VERIFY_MAX_ATTEMPTS = 2
DEFAULT_AUTO_VERIFY_MAX_NEW_CARDS = 1
DEFAULT_AUTO_VERIFY_INITIAL_DELAY_SEC = 5.0

# 仅实锤执行并完成过验（already_verified）才允许自动修改客户前台状态为 approved（Fail-Closed）；
# 2026-12-29 实盘纠偏（elesukeyumu879）：付费客户反馈未过验但接口返回 no_verification_needed 时，
# 本端实际未执行任何验证也无凭证截图，绝不可盲目自动标为「验证已通过」，必须暂停写备注交人工核实客户真实报错。
_VERIFIED_OK_STATUSES = frozenset({"already_verified"})

# 确定性不可靠重试自愈的状态：命中后首轮即停手写备注交人工，避免无意义反复拉起 Chrome
_NON_RETRYABLE_STATUSES = frozenset(
    {
        "forbidden",
        "not_logged_in",
        "rt_invalid",
        "oauth_2fa_required",
        "oauth_reauth_required",
    }
)
_NON_RETRYABLE_ERROR_CODES = frozenset(
    {
        "insufficient_balance",
        "suspected_ip_or_env_limit",
        "uncertain_auto_rent",
        "target_rejected",
        "missing_credentials",
        "auth_failed",
    }
) | AIPAX_GLOBAL_BLOCKER_CODES
# 全局账户/鉴权/上游缺货/卡密余额耗尽/非香港 IP 类阻断：命中后提前结束本轮扫描，避免把其余排单白白耗掉尝试次数
_GLOBAL_STOP_CYCLE_ERROR_CODES = frozenset(
    {
        "insufficient_balance",
        "out_of_stock",
        "missing_credentials",
        "auth_failed",
    }
) | AIPAX_GLOBAL_BLOCKER_CODES


def is_antigravity_issue(issue_desc: str) -> bool:
    """严格判定客户提交的问题类型是否属于反重力场景（Fail-Closed：未明确提及反重力则不自动跑）。"""
    low = str(issue_desc or "").strip().lower()
    return ("反重力" in low) or ("antigravity" in low)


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


def classify_auto_outcome(
    ok: bool,
    record: Mapping[str, Any],
    *,
    next_attempt: int,
    max_attempts: int,
    ts_label: str = "",
) -> Tuple[str, bool, str]:
    """根据 `run_once` 返回结果生成 `(auto_status, mark_approved, admin_note_line)`。"""
    ts = ts_label or datetime.now(tz=TZ_CN).strftime("%m-%d %H:%M")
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
            f"[自动 {ts}] 已自动验证通过并复核确认（{card_tag}{img_tag}），已更新前台状态为「验证已通过」。",
        )

    # 1b. 接口返回「无需验证」：本端未触发任何验证也无截图，保守暂停交人工向客户索要报错截图核实，绝不盲目标通过
    if status == "no_verification_needed":
        return (
            "paused",
            False,
            f"[自动 {ts}] 检测反重力接口当前未触发验证（无需验证），未执行过验且无截图，按保守策略未自动标通过；请核实客户实际报错截图（如是否选错场景/本地节点/登录态缓存问题）。",
        )

    # 2. 检测到人脸/自拍双选项：直接跳过、不发短信、不再重试，留备注给你通知客户自过人脸
    if status == "face_verify_available" or err_code == "face_verify_available":
        opts = record.get("selection_options") or []
        opt_part = f"；选项：{' / '.join(str(x)[:30] for x in opts[:3])}" if opts else ""
        return (
            "skipped_face",
            False,
            f"[自动 {ts}] 检测到人脸自拍双选项，已跳过（未发短信）{opt_part}{shot_part}；请先联系客户自行完成人脸一验后再处理。",
        )

    # 3. 确定性不可自愈问题（账号封禁/掉线/2FA/余额不足/代理异常/aipax全局阻断等）：写备注直接停手待人工
    if status in _NON_RETRYABLE_STATUSES or err_code in _NON_RETRYABLE_ERROR_CODES or err_code.startswith("hk_ip_check_"):
        return (
            "paused",
            False,
            f"[自动 {ts}] 已暂停待人工：{_short_reason(record)}{shot_part}",
        )

    # 4. 其余瞬态失败：最多尝试 max_attempts 次，满次后停手交人工
    reason = _short_reason(record)
    if next_attempt >= max_attempts:
        return (
            "paused",
            False,
            f"[自动 {ts}] 第 {next_attempt}/{max_attempts} 次自动尝试未通过（{reason}）{shot_part}，已达自动上限请人工处理。",
        )
    return (
        "retry_wait",
        False,
        f"[自动 {ts}] 第 {next_attempt}/{max_attempts} 次自动尝试未通过（{reason}）{shot_part}，下轮自动重试。",
    )


class AutoVerifyWorker:
    """随 `web_server.py` 启动的单线程串行定时处理器。"""

    def __init__(
        self,
        store: CheckinKeyStore,
        *,
        executor: str = DEFAULT_QR_EXECUTOR,
        proxy: Optional[str] = DEFAULT_PROXY_URL,
        interval_sec: float = DEFAULT_AUTO_VERIFY_INTERVAL_SEC,
        initial_delay_sec: float = DEFAULT_AUTO_VERIFY_INITIAL_DELAY_SEC,
        max_attempts_per_order: int = DEFAULT_AUTO_VERIFY_MAX_ATTEMPTS,
        max_new_cards_per_order: int = DEFAULT_AUTO_VERIFY_MAX_NEW_CARDS,
        show_browser: bool = False,
        run_once_fn: Callable[..., Tuple[bool, dict[str, Any]]] = run_once,
    ) -> None:
        self.store = store
        self.executor = str(executor or DEFAULT_QR_EXECUTOR).strip().lower()
        self.proxy = proxy
        self.interval_sec = max(5.0, float(interval_sec))
        self.initial_delay_sec = max(0.0, float(initial_delay_sec))
        self.max_attempts_per_order = max(1, int(max_attempts_per_order))
        self.max_new_cards_per_order = max(0, int(max_new_cards_per_order))
        self.show_browser = bool(show_browser)
        self._run_once_fn = run_once_fn
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._cycle_lock = threading.Lock()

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
                if not is_antigravity_issue(str(order.get("issue_desc") or "")):
                    continue

                access_key = str(order.get("access_key") or "").strip()
                email = str(order.get("bound_email") or "").strip()
                profile_dir = str(order.get("profile_dir") or "").strip()
                totp_secret = str(order.get("totp_secret") or "").strip()
                antigravity_rt = str(order.get("antigravity_rt") or "").strip()
                prev_attempts = int(order.get("auto_attempts") or 0)
                prev_new_cards = int(order.get("auto_new_cards") or 0)
                next_attempt = prev_attempts + 1
                remaining_cards = max(0, self.max_new_cards_per_order - prev_new_cards)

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
                    processed += 1
                    continue

                checkin_audit_logger.info(
                    f"[AutoVerify/开始] key={access_key} | email={email} | executor={self.executor} "
                    f"| has_rt={bool(antigravity_rt)} | attempt={next_attempt}/{self.max_attempts_per_order} "
                    f"| remaining_paid_units={remaining_cards}"
                )
                try:
                    ok, rec = self._run_once_fn(
                        profile_dir=str(valid_dir),
                        totp_secret=totp_secret,
                        refresh_token=antigravity_rt,
                        on_refresh_token=lambda new_rt, k=access_key: self.store.save_antigravity_rt(k, new_rt),
                        executor=self.executor,
                        proxy=self.proxy,
                        send_sms=True,
                        stop_on_face_option=True,
                        auto_rent=(remaining_cards > 0),
                        force_rent_new=False,
                        max_new_cards_per_run=remaining_cards,
                        retry_on_phone_limit=True,
                        auto_continue_second_verify=False,
                        show_browser=self.show_browser,
                        capture_success_screenshot=True,
                        keep_success_window_open=False,
                        finish_hold_seconds=0,
                        debug=False,
                    )
                except Exception as exc:
                    ts = datetime.now(tz=TZ_CN).strftime("%m-%d %H:%M")
                    checkin_audit_logger.warning(
                        f"[AutoVerify/异常] key={access_key} | email={email} | {type(exc).__name__}: {exc}"
                    )
                    self.store.record_auto_verify_outcome(
                        access_key,
                        auto_status="paused",
                        note_line=f"[自动 {ts}] 自动处理出现未预期异常（{type(exc).__name__}: {str(exc)[:100]}），已暂停待人工。",
                        new_cards_rented=0,
                        mark_approved=False,
                    )
                    processed += 1
                    continue

                rented_now = max(
                    0,
                    int(rec.get("new_cards_rented") or 0),
                    int(rec.get("aipax_billed_count") or (1 if rec.get("aipax_billed") else 0)),
                )
                auto_status, mark_approved, note_line = classify_auto_outcome(
                    bool(ok),
                    rec,
                    next_attempt=next_attempt,
                    max_attempts=self.max_attempts_per_order,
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
                    new_cards_rented=rented_now,
                    mark_approved=mark_approved,
                    review_image_bytes=proof_bytes,
                    internal_image_bytes=internal_bytes,
                )
                processed += 1

                err_code = str(rec.get("error_code") or "").strip()
                if err_code in _GLOBAL_STOP_CYCLE_ERROR_CODES or err_code.startswith("hk_ip_check_"):
                    checkin_audit_logger.warning(
                        f"[AutoVerify/提前结束本轮] 命中全局阻断 {err_code}，本轮其余排单留待下轮或人工处理"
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
