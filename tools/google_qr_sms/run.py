"""一键串联运行入口 (`tools/google_qr_sms/run.py`) —— 薄串联 + 可插拔执行器 + 桌面监控截证 + 全变量日志留痕。

支持两种输入方式（下方二选一，另一个留空 ""，防止误跑错账号）：
1. 已有登录目录（如 carlosworthington524_gmail_com）：填 PROFILE_DIR，SHORT_URL 留空 ""
   -> 打开桌面二维码原网页并全程保活（遇人脸自拍双选项自动暂停省费）
   -> 拿到短链后交给下游执行器（默认 `aipax` 走 qr.aipax.xyz 固定单卡；也可随时切回 `textverified` 自租美卡发短信）
   -> 全程继续监控桌面跳转、保存现场/成功截图与接口复核；未扣次失败或可重试报错按上限自动换新码重试
2. 手动拿到短链接：PROFILE_DIR 留空 ""，填 SHORT_URL
   -> 跳过目录取链 -> 直接交给选定的下游执行器执行

每次运行（无论成功或失败）均自动追加 1 条全变量结构化记录到 `logs/google_qr_sms_runs.jsonl`，
保留执行器类型、桌面是否保活、短链任务/发信号码、各阶段耗时、桌面跳转轨迹、重试明细与接口复核结果，供后续复盘分析。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import time
from typing import Any, Optional, Sequence

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.logging_utils import is_file_logging_disabled
from core.paths import DEFAULT_LOG_DIR
from tools.google_qr_sms.aipax_qr_verify import (
    execute_aipax_short_link,
    is_aipax_error_retryable,
    is_aipax_global_blocker,
)
from tools.google_qr_sms.extractor import ExtractResult, SmsExtractionError, extract_sms_sync
from tools.google_qr_sms.parser import classify_sms_target
from tools.google_qr_sms.textverified_sender import (
    DEFAULT_ONE_DAY_RENTAL_PRICE,
    TextVerifiedError,
    TextVerifiedSender,
    _card_is_excluded,
    _normalize_exclude_tokens,
    append_jsonl_record,
    load_textverified_config,
    send_google_sms,
)

# ==================== 直接改下面参数后点击运行 ====================
# 【二选一，未使用的那一项请留空 ""】
# PROFILE_DIR = r"W:\temp\google_checkin_accounts\anafernizaimoj_gmail_com"
PROFILE_DIR = ""

SHORT_URL = "g.co/verify/hxnEWJkB"
# SHORT_URL = ""

# 下游短链验证执行器（二选一，随时可切）：
# - "aipax"：调用 qr.aipax.xyz 独立短链执行器（固定单卡，成功才扣次，需香港代理 7891）
# - "textverified"：原美区实卡方案（手机侧解析短码 + TextVerified 自租/复用美卡，需美区代理 7891）
QR_EXECUTOR = "textverified"
AIPAX_CARD_CODE = ""               # 留空自动读取 aipax_qr_verify.py 默认固定卡密（后续直接给该卡密充值即可）
AIPAX_REQUIRE_HK_IP = True         # True=提交前强制确认代理出口为香港 HK，防非香港节点白提交
MAX_AIPAX_RETRIES = 2              # aipax 未扣次失败时，单次运行最多重新拉新二维码重试次数（防无限循环）

PROXY = "http://127.0.0.1:7891"    # 代理端口（aipax 需香港节点；切回 textverified 需美区节点）；直连改为 None
SEND_SMS = True                    # True=拿到短链后立刻执行验证；只想测试取链/解析不发验证改为 False
STOP_ON_FACE_OPTION = True         # True（默认省费）=检测到「人脸自拍 + 扫码」双选项一验页时立刻暂停并保存截图，不花钱，方便先通知客户自己过人脸一验；如确认要直接走扫码强过改 False
AUTO_RENT = True                   # 仅 textverified 模式生效：满足确定性条件时自动花 $2.00 租 1 天卡；有疑问自动暂停
FORCE_RENT_NEW = False              # 仅 textverified 模式生效：跳过所有已有活跃卡，直接新租 1 张新卡（跑完记得按需改回 False）
RETRY_ON_PHONE_LIMIT = True        # True=检测到失败/号码次数过多时按上限自动重拉二维码重试
AUTO_CONTINUE_SECOND_VERIFY = True # True=刚过一验（桌面已跳成功页但接口复核仍需二验）时自动再跑 1 轮过二验
# 安全硬上限：防止代理 IP 或账号风控引发无限重试/连环扣费
MAX_PHONE_LIMIT_RETRIES = 5
MAX_FOLLOWUP_VERIFIES = 1
MAX_NEW_CARDS_PER_RUN = 1          # 付费硬上限：textverified 最多新租 1 张卡；aipax 桌面报错后付费重试也受此上限约束
EXCLUDE_CARDS: list[str] = []      # 仅 textverified 模式生效：手动额外排除的卡号或租用 ID
PROBE_TIMEOUT_SEC = 60.0           # OAuth 授权与桌面验证页加载单阶段超时秒数（晚高峰代理慢时 30s 易在加载转圈中误超时，放宽至 60s）
KEEP_ALIVE_SECONDS = 90            # 发验证后页面保活等待秒数（确认 Google 跳转完成）
SHOW_BROWSER = True                # True=弹出可见 Chrome 窗口（桌面页肉眼全程可见）；稳定跑量后可改 False 静默运行
KEEP_SUCCESS_WINDOW_OPEN = True    # True=桌面跳到「身份验证成功」后尝试展开右上角账号并保留窗口，等你亲自核对/截图后手动关闭（仅 SHOW_BROWSER=True 生效；后续稳定可改 False 自动关）
KEEP_DESKTOP_OPEN = True           # 方式 1 专用实验开关：True=验证期间保持桌面二维码页打开；改 False 可做“关桌面页对照实验”
FINISH_HOLD_SECONDS = 5            # SHOW_BROWSER=True 时，非成功页窗口关闭前多停留几秒方便你看清最终页面（0=不额外停留）
DEBUG = True                       # True=实时打印每一步跳转、点击、RPC 与复核日志
# =================================================================

VALID_QR_EXECUTORS = frozenset({"aipax", "textverified"})
DEFAULT_QR_EXECUTOR = QR_EXECUTOR

DEFAULT_RUN_LOG_PATH = DEFAULT_LOG_DIR / "google_qr_sms_runs.jsonl"
DEFAULT_REJECTED_CARDS_PATH = DEFAULT_LOG_DIR / "google_rejected_cards.json"
# 实证冷却窗口设为 6 小时（21600s）：2026-12-28 实盘实证 1h 内必拒且白耗 4~5 分钟轮询，
# 6h 冷却兼顾不频繁白跑死卡与长间隔后偶发恢复机会（恢复可省 $2.00，未恢复则 1 秒截证重进 6h 冷却并切换/新租）
GOOGLE_REJECTED_CARD_TTL_SEC = 6 * 3600
# 最多保留最近 200 条未过期拒收记录，防止文件无限增长
_MAX_REJECTED_CARD_RECORDS = 200
_REJECTED_CARDS_LOCK = threading.Lock()
_TZ_CN = timezone(timedelta(hours=8))


def _now_iso_cn(epoch: Optional[float] = None) -> str:
    dt = datetime.now(tz=_TZ_CN) if epoch is None else datetime.fromtimestamp(float(epoch), tz=_TZ_CN)
    return dt.isoformat(timespec="seconds")


def _log(msg: str) -> None:
    """统一输出带东八区时间戳的控制台日志，与 web_server / 审计日志对齐。"""
    ts = datetime.now(tz=_TZ_CN).strftime("%Y-%m-%d %H:%M:%S")
    for line in str(msg).splitlines() or [""]:
        if line.strip():
            print(f"{ts} [AutoRun] {line}", flush=True)


def _effective_rejected_expiry(item: dict[str, Any], ttl_sec: Optional[float]) -> float:
    """以 `rejected_at + ttl_sec` 作为单一真源计算冷却截止点（缩短或延长 TTL 均立即对存量记录生效）。"""
    try:
        stored_exp = float(item.get("expires_at_epoch") or 0.0)
    except (TypeError, ValueError):
        stored_exp = 0.0
    if ttl_sec is None:
        return stored_exp

    rej_epoch = 0.0
    if item.get("rejected_at_epoch") is not None:
        try:
            rej_epoch = float(item.get("rejected_at_epoch") or 0.0)
        except (TypeError, ValueError):
            rej_epoch = 0.0
    if rej_epoch <= 0.0:
        rej_iso = str(item.get("rejected_at") or "").strip()
        if rej_iso:
            try:
                rej_epoch = datetime.fromisoformat(rej_iso).timestamp()
            except ValueError:
                rej_epoch = 0.0
    if rej_epoch > 0.0:
        return rej_epoch + max(60.0, float(ttl_sec))
    return stored_exp


def load_google_rejected_cards(
    path: Optional[Path | str] = None,
    *,
    now_epoch: Optional[float] = None,
    ttl_sec: Optional[float] = GOOGLE_REJECTED_CARD_TTL_SEC,
) -> list[dict[str, Any]]:
    """读取仍在冷却期（默认 6h）内的「被 Google 桌面页报次数过多拒收」卡清单。"""
    if path is None and is_file_logging_disabled():
        return []
    target = Path(path) if path is not None else DEFAULT_REJECTED_CARDS_PATH
    now = time.time() if now_epoch is None else float(now_epoch)
    with _REJECTED_CARDS_LOCK:
        if not target.is_file():
            return []
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
    rows = raw.get("cards") if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        return []
    valid: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        exp = _effective_rejected_expiry(item, ttl_sec)
        if exp <= now:
            continue
        rid = str(item.get("reservation_id") or "").strip()
        num = str(item.get("number") or "").strip()
        if not rid and not num:
            continue
        valid.append(item)
    return valid


def record_google_rejected_card(
    *,
    reservation_id: str,
    number: str,
    email: str = "",
    reason: str = "phone_limit_exceeded",
    path: Optional[Path | str] = None,
    ttl_sec: float = GOOGLE_REJECTED_CARD_TTL_SEC,
    now_epoch: Optional[float] = None,
) -> bool:
    """原子记录一张被 Google 桌面页实锤限次拒收的已有卡（自动淘汰过期项，有界存储）。"""
    rid = str(reservation_id or "").strip()
    num = str(number or "").strip()
    if not rid and not num:
        return False
    if path is None and is_file_logging_disabled():
        return False
    target = Path(path) if path is not None else DEFAULT_REJECTED_CARDS_PATH
    now = time.time() if now_epoch is None else float(now_epoch)
    expires_at = now + max(60.0, float(ttl_sec))
    new_entry = {
        "reservation_id": rid,
        "number": num,
        "reason": str(reason or "phone_limit_exceeded"),
        "email": str(email or "").strip(),
        "rejected_at": _now_iso_cn(now),
        "rejected_at_epoch": round(now, 2),
        "expires_at_epoch": round(expires_at, 2),
    }

    with _REJECTED_CARDS_LOCK:
        existing: list[dict[str, Any]] = []
        if target.is_file():
            try:
                loaded = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("cards"), list):
                    existing = [c for c in loaded["cards"] if isinstance(c, dict)]
            except (OSError, ValueError):
                existing = []

        kept: list[dict[str, Any]] = []
        for item in existing:
            exp = _effective_rejected_expiry(item, ttl_sec)
            if exp <= now:
                continue
            item_rid = str(item.get("reservation_id") or "").strip()
            item_num = str(item.get("number") or "").strip()
            if (rid and item_rid == rid) or (num and item_num == num):
                continue
            kept.append(item)
        kept.append(new_entry)
        kept = kept[-_MAX_REJECTED_CARD_RECORDS:]

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = target.with_name(f"{target.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
            tmp_path.write_text(
                json.dumps({"cards": kept}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(str(tmp_path), str(target))
            return True
        except OSError:
            return False


def _merge_exclude_cards(
    explicit_exclude: Sequence[str],
    rejected_entries: Sequence[dict[str, Any]],
) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()

    def _add(val: str) -> None:
        clean = str(val or "").strip()
        if clean and clean not in seen:
            seen.add(clean)
            merged.append(clean)

    for item in explicit_exclude:
        _add(item)
    for entry in rejected_entries:
        _add(str(entry.get("reservation_id") or ""))
        _add(str(entry.get("number") or ""))
    return merged


def _preflight_card_retry(
    exclude_cards: Sequence[str],
    *,
    auto_rent: bool,
    new_cards_rented: int,
    max_new_cards_per_run: int,
    proxy: Optional[str],
    _sender: Optional[TextVerifiedSender] = None,
) -> tuple[bool, str, str]:
    """换卡重试前零花费只读预检：避免在无剩余卡且余额不足/禁买时白开一轮桌面+手机浏览器。

    返回 `(can_retry, error_code, reason)`。
    """
    try:
        sender = _sender or TextVerifiedSender(load_textverified_config(proxy=proxy))
        active_cards = sender.list_active_googlesend_rentals()
        exclude_tokens = _normalize_exclude_tokens(exclude_cards)
        remaining = [c for c in active_cards if not _card_is_excluded(c, exclude_tokens)]
        if remaining:
            nxt = remaining[0]
            return (
                True,
                "",
                f"检测到还有 {len(remaining)} 张未排除活跃卡，将零成本切换至下一张卡重试（{nxt.number or nxt.reservation_id}）。",
            )
        if not auto_rent:
            return (
                False,
                "no_active_rental",
                "当前所有活跃卡均已被排除或被 Google 限次拒收，且未开启自动买卡（AUTO_RENT=False），已停止重试。",
            )
        if new_cards_rented >= max_new_cards_per_run:
            return (
                False,
                "new_card_limit_reached",
                f"本轮已达单次新租卡安全上限（{max_new_cards_per_run} 张），已熔断停止。",
            )
        acct = sender.get_account_info()
        if acct.balance < DEFAULT_ONE_DAY_RENTAL_PRICE:
            return (
                False,
                "insufficient_balance",
                f"当前所有已有活跃卡均已被 Google 限次拒收，且账户余额不足（${acct.balance:.2f} < ${DEFAULT_ONE_DAY_RENTAL_PRICE:.2f}），请先充值后再试。",
            )
        return (
            True,
            "",
            f"已有活跃卡均已确证被 Google 限次拒收，且余额充足（${acct.balance:.2f}），确定需要新租 1 张卡重试。",
        )
    except TextVerifiedError as exc:
        return (
            False,
            exc.code,
            f"换卡预检失败（{exc.code}），为防不确定购卡已暂停：{exc.message}",
        )


def _print_face_option_notice(record: dict[str, Any]) -> None:
    """识别到人脸/自拍一验双选项并自动暂停时打印醒目指引，方便人工通知客户自过人脸或决定是否放行。"""
    opts = record.get("selection_options") or []
    opt_line = " | ".join(str(x) for x in opts[:4]) if opts else "（见现场截图）"
    reason = str(record.get("face_option_reason") or "face_keyword")
    shot = str(record.get("screenshot") or "（无）")
    _log("=" * 64)
    _log("⏸ [识别到人脸验证选项 · 已自动暂停，未发短信（省下 1 次美卡额度）]")
    _log(f"  账号: {record.get('email') or '-'}")
    _log(f"  识别依据: {reason}")
    _log(f"  页面选项: {opt_line}")
    _log(f"  现场截图: {shot}")
    _log(
        "  处理建议: 先联系客户用手机自拍过一验，完成后再重跑本脚本过二验扫码；\n"
        "            如确认要直接烧短信强过一验，把 run.py 顶部 STOP_ON_FACE_OPTION 改为 False 后重跑即可。"
    )
    _log("=" * 64)


def run_once(
    *,
    profile_dir: str = "",
    short_url: str = "",
    totp_secret: str = "",
    executor: str = QR_EXECUTOR,
    aipax_card_code: str = AIPAX_CARD_CODE,
    aipax_require_hk_ip: bool = AIPAX_REQUIRE_HK_IP,
    max_aipax_retries: int = MAX_AIPAX_RETRIES,
    proxy: Optional[str] = PROXY,
    send_sms: bool = SEND_SMS,
    stop_on_face_option: bool = STOP_ON_FACE_OPTION,
    auto_rent: bool = AUTO_RENT,
    force_rent_new: bool = FORCE_RENT_NEW,
    exclude_cards: Sequence[str] = (),
    probe_timeout_sec: float = PROBE_TIMEOUT_SEC,
    keep_alive_seconds: int = KEEP_ALIVE_SECONDS,
    show_browser: bool = SHOW_BROWSER,
    capture_success_screenshot: bool = True,
    keep_success_window_open: bool = KEEP_SUCCESS_WINDOW_OPEN,
    keep_desktop_open: bool = KEEP_DESKTOP_OPEN,
    finish_hold_seconds: float = FINISH_HOLD_SECONDS,
    debug: bool = DEBUG,
    retry_on_phone_limit: bool = RETRY_ON_PHONE_LIMIT,
    max_phone_limit_retries: int = MAX_PHONE_LIMIT_RETRIES,
    auto_continue_second_verify: bool = AUTO_CONTINUE_SECOND_VERIFY,
    max_followup_verifies: int = MAX_FOLLOWUP_VERIFIES,
    max_new_cards_per_run: int = MAX_NEW_CARDS_PER_RUN,
    run_log_path: Optional[Path | str] = None,
    rejected_cards_path: Optional[Path | str] = None,
    _probe_fn: Any = None,
    _extract_fn: Any = None,
    _send_fn: Any = None,
    _preflight_fn: Any = None,
    _aipax_fn: Any = None,
) -> tuple[bool, dict[str, Any]]:
    """执行单次过验流程并保证落盘 1 条完整因果分析记录；返回 `(ok, record)`。"""
    prof = str(profile_dir or "").strip().strip("\"'").strip()
    url = str(short_url or "").strip()
    exec_name = str(executor or "").strip().lower()
    if exec_name not in VALID_QR_EXECUTORS:
        _log(f"[已中止] 不支持的下游执行器 executor={executor!r}（仅支持: aipax / textverified）。")
        return False, {"error_code": "invalid_executor", "error_message": f"不支持的 executor: {executor!r}"}

    # Fail-Closed：两项同时填时不猜测意图，防止误给错账号发验证
    if prof and url:
        _log("[已中止] PROFILE_DIR 和 SHORT_URL 不能同时填写，请将不需要的那一项留空 \"\" 后重试。")
        return False, {"error_code": "ambiguous_input"}
    if not prof and not url:
        _log("[已中止] 请至少填写 PROFILE_DIR（已登录目录）或 SHORT_URL（验证短链）其中一项。")
        return False, {"error_code": "missing_input"}

    mode = "short_url" if url else "profile_dir"
    started_at = _now_iso_cn()
    t0 = time.monotonic()
    run_id = f"{datetime.now(tz=_TZ_CN).strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(3)}"
    timings: dict[str, float] = {}

    if exec_name == "textverified":
        persisted_rejected = load_google_rejected_cards(rejected_cards_path)
        effective_exclude = _merge_exclude_cards(exclude_cards, persisted_rejected)
        if persisted_rejected and send_sms:
            nums = ", ".join(str(x.get("number") or x.get("reservation_id") or "") for x in persisted_rejected[:5])
            suffix = "..." if len(persisted_rejected) > 5 else ""
            _log(f"[自动跳过] 已载入 {len(persisted_rejected)} 张 6h 冷却期内被 Google 限次拒收的卡（{nums}{suffix}）。")
    else:
        persisted_rejected = []
        effective_exclude = []

    record: dict[str, Any] = {
        "run_id": run_id,
        "started_at": started_at,
        "finished_at": "",
        "duration_sec": 0.0,
        "mode": mode,
        "executor": exec_name,
        "profile_dir": prof,
        "email": "",
        "proxy": str(proxy or ""),
        "send_sms_enabled": bool(send_sms),
        "stop_on_face_option": bool(stop_on_face_option),
        "auto_rent_enabled": bool(auto_rent),
        "force_rent_new": bool(force_rent_new),
        "retry_on_phone_limit": bool(retry_on_phone_limit),
        "exclude_cards": list(effective_exclude),
        "desktop_kept_alive": bool(mode == "profile_dir" and send_sms and keep_desktop_open),
        "show_browser": bool(show_browser),
        "keep_alive_seconds": int(keep_alive_seconds),
        "has_face_option": False,
        "selection_options": [],
        "face_option_reason": "",
        "short_url": url,
        "recipient_raw": "",
        "send_to": "",
        "target_kind": "",
        "target_compatible": None,
        "extract_source": "",
        "sms_body": "",
        "sms_sent": False,
        "sender_number": "",
        "reservation_id": "",
        "rented_new": False,
        "rent_reason": "",
        "new_cards_rented": 0,
        "aipax_run_id": "",
        "aipax_job_id": "",
        "aipax_state": "",
        "aipax_billed": False,
        "aipax_billed_count": 0,
        "aipax_card_preview": "",
        "aipax_remaining_quota": None,
        "retry_count": 0,
        "followup_verify_count": 0,
        "google_rejected_cards_added": [],
        "card_attempts": [],
        "attempts_history": [],
        "mobile_keep_alive_state": "",
        "mobile_final_url": "",
        "desktop_verified": None,
        "desktop_disabled": False,
        "desktop_error_kind": "",
        "desktop_error_text": "",
        "desktop_url_trace": [],
        "post_checks": [],
        "timings_sec": timings,
        "final_ok": False,
        "final_status": "",
        "error_code": "",
        "error_message": "",
        "screenshot": "",
        "success_screenshot_has_email": False,
    }

    extract_fn = _extract_fn or extract_sms_sync
    send_fn = _send_fn or send_google_sms
    aipax_fn = _aipax_fn or execute_aipax_short_link
    new_cards_rented = 0
    aipax_billed_count = 0

    def _run_aipax(
        target_short_url: str,
        *,
        round_meta: Optional[dict[str, Any]] = None,
        allow_paid: bool = True,
    ) -> tuple[bool, bool, str, str]:
        """调用独立 `aipax_qr_verify` 短链执行器；返回 `(ok, billed, error_code, error_message)`。"""
        nonlocal aipax_billed_count
        record["short_url"] = target_short_url
        if round_meta is not None:
            round_meta["short_url"] = target_short_url
        if not send_sms:
            return True, False, "", ""
        if not allow_paid:
            msg = f"本单付费额度上限已耗尽（已扣次 {aipax_billed_count}/{max(0, int(max_new_cards_per_run))}），按 Fail-Closed 已拦截提交。"
            _log(f"[执行器:aipax] 拦截: {msg}")
            return False, False, "paid_budget_exhausted", msg

        note_hint = record["email"] or (Path(prof).name if prof else "")
        res = aipax_fn(
            target_short_url,
            card_code=aipax_card_code,
            proxy=proxy,
            require_hk_ip=aipax_require_hk_ip,
            run_note=note_hint,
        )
        timings["aipax_done"] = round(time.monotonic() - t0, 2)
        if res.billed:
            aipax_billed_count += 1
        record["aipax_run_id"] = str(res.run_id or "")
        record["aipax_job_id"] = str(res.job_id or "")
        record["aipax_state"] = str(res.final_state or "")
        record["aipax_billed"] = bool(res.billed)
        record["aipax_billed_count"] = aipax_billed_count
        record["aipax_card_preview"] = str(res.card_preview or "")
        after_q = (res.code_after or {}).get("available") if isinstance(res.code_after, dict) else None
        if after_q is not None:
            record["aipax_remaining_quota"] = after_q
        if res.ok or res.billed:
            record["sms_sent"] = True
        if round_meta is not None:
            round_meta["aipax_run_id"] = record["aipax_run_id"]
            round_meta["aipax_job_id"] = record["aipax_job_id"]
            round_meta["aipax_state"] = record["aipax_state"]
            round_meta["aipax_billed"] = bool(res.billed)
            round_meta["aipax_ok"] = bool(res.ok)
            round_meta["aipax_error_code"] = str(res.error_code or "")
            round_meta["aipax_message"] = str(res.message or "")
            if res.ok or res.billed:
                round_meta["sms_sent"] = True
        _log(
            f"[执行器:aipax] ok={res.ok} | billed={res.billed} | job={res.job_id or '-'} "
            f"| state={res.final_state or '-'} | err={res.error_code or '-'} "
            f"| 剩余额度={record['aipax_remaining_quota'] if record['aipax_remaining_quota'] is not None else '-'} "
            f"| {res.message}"
        )
        return bool(res.ok), bool(res.billed), str(res.error_code or ""), str(res.message or "")

    def _extract_and_send(
        target_short_url: str,
        *,
        round_exclude: Sequence[str],
        round_auto_rent: bool,
        round_force_rent_new: bool = False,
        round_meta: Optional[dict[str, Any]] = None,
    ) -> bool:
        nonlocal new_cards_rented
        record["short_url"] = target_short_url
        if round_meta is not None:
            round_meta["short_url"] = target_short_url
        sms_sent = False

        def _on_extracted(res: ExtractResult) -> None:
            nonlocal sms_sent, new_cards_rented
            timings["sms_extracted"] = round(time.monotonic() - t0, 2)
            target = classify_sms_target(res.recipient)
            record["recipient_raw"] = res.recipient
            record["send_to"] = target.send_to or "".join(ch for ch in res.recipient if ch.isdigit())
            record["target_kind"] = target.kind
            record["target_compatible"] = bool(target.textverified_compatible)
            record["extract_source"] = res.source
            record["sms_body"] = res.body
            if round_meta is not None:
                round_meta["recipient_raw"] = res.recipient
                round_meta["send_to"] = record["send_to"]

            _log(f"收信号码: {res.recipient}")
            _log(f"短信正文: {res.body}")
            _log("号码判定: " + ("✅ " if target.textverified_compatible else "⚠️ ") + target.hint)
            if not send_sms:
                return
            send_kwargs: dict[str, Any] = {
                "auto_rent": round_auto_rent,
                "exclude_reservation_ids": list(round_exclude),
                "proxy": proxy,
            }
            if round_force_rent_new:
                send_kwargs["force_rent_new"] = True
            sent = send_fn(
                res.recipient,
                res.body,
                **send_kwargs,
            )
            sms_sent = True
            timings["sms_sent"] = round(time.monotonic() - t0, 2)
            if sent.rented_new:
                new_cards_rented += 1
                record["new_cards_rented"] = new_cards_rented
            record["sms_sent"] = True
            record["sender_number"] = sent.sender_number
            record["reservation_id"] = sent.reservation_id
            record["send_to"] = sent.send_to
            record["rented_new"] = bool(sent.rented_new)
            record["rent_reason"] = sent.rent_reason
            attempt_rows = [
                {
                    "reservation_id": a.reservation_id,
                    "number": a.number,
                    "ok": a.ok,
                    "rented_new": a.rented_new,
                    "error_code": a.error_code,
                    "detail": a.detail,
                }
                for a in sent.attempts
            ]
            record["card_attempts"] = attempt_rows
            if round_meta is not None:
                round_meta["sms_sent"] = True
                round_meta["sender_number"] = sent.sender_number
                round_meta["reservation_id"] = sent.reservation_id
                round_meta["send_to"] = sent.send_to
                round_meta["rented_new"] = bool(sent.rented_new)
                round_meta["rent_reason"] = sent.rent_reason
                round_meta["card_attempts"] = attempt_rows
            if sent.target_warning:
                _log(f"[提示] {sent.target_warning}")
            rent_part = f" | 租卡依据={sent.rent_reason}" if sent.rent_reason else ""
            _log(
                f"[发信成功] 使用号码={sent.sender_number or sent.reservation_id} "
                f"| 目标={sent.send_to} | 是否新租卡={sent.rented_new}{rent_part}"
            )
            for idx, a in enumerate(sent.attempts, 1):
                tag = "新租" if a.rented_new else "已有"
                st = "成功" if a.ok else f"跳过[{a.error_code}]({a.detail})"
                _log(f"  尝试 {idx} ({tag} {a.number or a.reservation_id}): {st}")

        extract_kwargs: dict[str, Any] = {
            "proxy": proxy,
            "headless": not show_browser,
            "keep_alive_seconds": keep_alive_seconds if send_sms else 0,
            "on_extracted": _on_extracted,
            "debug": debug,
        }
        if show_browser and finish_hold_seconds > 0:
            extract_kwargs["finish_hold_seconds"] = finish_hold_seconds
        res = extract_fn(target_short_url, **extract_kwargs)
        record["mobile_keep_alive_state"] = str(res.keep_alive_state or "")
        record["mobile_final_url"] = str(res.final_url or "")
        if round_meta is not None:
            round_meta["mobile_keep_alive_state"] = record["mobile_keep_alive_state"]
            round_meta["mobile_final_url"] = record["mobile_final_url"]
        if res.keep_alive_state == "verified":
            timings["mobile_verified"] = round(time.monotonic() - t0, 2)
        if res.keep_alive_state:
            _log(f"[手机页保活结果] {res.keep_alive_state} | final_url={res.final_url}")
        return sms_sent

    ok = False
    try:
        # 方式 2：手动拿到短链接（你本机桌面浏览器保持二维码页打开，脚本交给选定的下游执行器执行）
        if url:
            _log(f"[方式 2 · 直接短链 | 执行器={exec_name}] {url}")
            if exec_name == "aipax":
                if not send_sms:
                    ok = True
                    record["final_status"] = "parsed_only"
                    return ok, record
                exec_ok, _billed, err_code, err_msg = _run_aipax(url)
                if exec_ok:
                    ok = True
                    record["final_status"] = "aipax_verified"
                    _log("[提示] aipax 已返回验证成功，请肉眼确认本机原谷歌二维码页面是否已自动跳转放行。")
                else:
                    ok = False
                    record["final_status"] = f"aipax_{err_code or 'failed'}"
                    record["error_code"] = err_code or "aipax_failed"
                    record["error_message"] = err_msg or "aipax 短链验证未通过"
                return ok, record

            try:
                sent_ok = _extract_and_send(
                    url,
                    round_exclude=effective_exclude,
                    round_auto_rent=bool(auto_rent and new_cards_rented < max_new_cards_per_run),
                    round_force_rent_new=bool(force_rent_new and new_cards_rented < max_new_cards_per_run),
                )
                if not send_sms:
                    ok = True
                    record["final_status"] = "parsed_only"
                elif sent_ok and record["mobile_keep_alive_state"] in ("verified", ""):
                    ok = True
                    record["final_status"] = "mobile_verified" if record["mobile_keep_alive_state"] == "verified" else "sms_sent"
                    _log(
                        "[提示] 方式 2 仅能观测手机端回执，请肉眼确认本机桌面二维码页是否成功跳转"
                        "（若桌面报「请尝试换部设备或换个电话号码」，建议改用方式 1 传 PROFILE_DIR 以自动识别并换卡）。"
                    )
                else:
                    ok = False
                    record["final_status"] = f"mobile_{record['mobile_keep_alive_state'] or 'unknown'}"
            except SmsExtractionError as exc:
                record["final_status"] = "extract_error"
                record["error_code"] = exc.code
                record["error_message"] = exc.message
                record["mobile_final_url"] = str(exc.final_url or "")
                _log(f"[解析失败:{exc.code}] {exc.message}")
            except TextVerifiedError as exc:
                record["final_status"] = "sms_error"
                record["error_code"] = exc.code
                record["error_message"] = exc.message
                record["card_attempts"] = [
                    {
                        "reservation_id": a.reservation_id,
                        "number": a.number,
                        "ok": a.ok,
                        "rented_new": a.rented_new,
                        "error_code": a.error_code,
                        "detail": a.detail,
                    }
                    for a in exc.attempts
                ]
                _log(f"[发信未完成:{exc.code}] {exc.message}")
                for idx, a in enumerate(exc.attempts, 1):
                    tag = "新租" if a.rented_new else "已有"
                    _log(f"  尝试 {idx} ({tag} {a.number or a.reservation_id}): 失败[{a.error_code}] - {a.detail}")
            return ok, record

        # 方式 1：已登录目录全链路
        if _probe_fn is None:
            from tools.antigravity_verify_link import get_antigravity_verify_link as _default_probe

            probe_fn = _default_probe
        else:
            probe_fn = _probe_fn

        def _live_event(msg: str) -> None:
            if debug or show_browser:
                _log(msg)

        # 实验对照模式：KEEP_DESKTOP_OPEN=False 时先关掉桌面页再解析发短信，随后单独复核接口
        if not keep_desktop_open:
            desktop_trace: dict[str, Any] = {}
            _log(
                f"[方式 1 · 目录取链（对照模式：关闭桌面页后再发短信 | 窗口={'可见' if show_browser else '静默'}）] {prof}"
            )
            probe1 = probe_fn(
                prof,
                proxy=proxy,
                headless=not show_browser,
                fetch_qr_link=True,
                wait_for_verify_sec=0,
                timeout_sec=probe_timeout_sec,
                stop_on_face_option=stop_on_face_option,
                trace_out=desktop_trace,
                on_event=_live_event,
                **({"totp_secret": str(totp_secret).strip()} if str(totp_secret or "").strip() else {}),
            )
            record["email"] = str(probe1.get("email") or "")
            record["screenshot"] = str(probe1.get("screenshot") or "")
            if desktop_trace:
                record["desktop_url_trace"] = list(desktop_trace.get("desktop_url_trace") or [])
                if desktop_trace.get("has_face_option"):
                    record["has_face_option"] = True
                if desktop_trace.get("selection_options"):
                    record["selection_options"] = list(desktop_trace.get("selection_options") or [])
                if desktop_trace.get("face_option_reason"):
                    record["face_option_reason"] = str(desktop_trace.get("face_option_reason") or "")
            st1 = str(probe1.get("status") or "")
            if st1 == "face_verify_available":
                record["has_face_option"] = True
                record["final_status"] = st1
                record["error_code"] = st1
                record["error_message"] = str(probe1.get("message") or "")
                _print_face_option_notice(record)
                return False, record
            if st1 in ("no_verification_needed", "already_verified"):
                record["final_status"] = st1
                record["error_message"] = str(probe1.get("message") or "")
                ok = True
                _log(f"✅ 无需发短信：{record['error_message']}")
                return ok, record
            extracted_url = str(probe1.get("short_url") or probe1.get("qr_url") or "").strip()
            if st1 != "qr_ready" or not extracted_url:
                record["final_status"] = st1 or "qr_missing"
                record["error_message"] = str(probe1.get("message") or "")
                _log(f"[取链未就绪] status={st1} | {record['error_message']}")
                return False, record
            _log(f"获取短链（桌面窗口已关闭 | 执行器={exec_name}）: {extracted_url}")
            if exec_name == "aipax":
                if not send_sms:
                    record["final_status"] = "parsed_only"
                    return True, record
                exec_ok, _billed, err_code, err_msg = _run_aipax(extracted_url)
                if not exec_ok:
                    record["final_status"] = f"aipax_{err_code or 'failed'}"
                    record["error_code"] = err_code or "aipax_failed"
                    record["error_message"] = err_msg
                    return False, record
                sent_ok = True
            else:
                try:
                    sent_ok = _extract_and_send(
                        extracted_url,
                        round_exclude=effective_exclude,
                        round_auto_rent=bool(auto_rent and new_cards_rented < max_new_cards_per_run),
                        round_force_rent_new=bool(force_rent_new and new_cards_rented < max_new_cards_per_run),
                    )
                except SmsExtractionError as exc:
                    record["final_status"] = "extract_error"
                    record["error_code"] = exc.code
                    record["error_message"] = exc.message
                    record["mobile_final_url"] = str(exc.final_url or "")
                    _log(f"[解析失败:{exc.code}] {exc.message}")
                    return False, record
                except TextVerifiedError as exc:
                    record["final_status"] = "sms_error"
                    record["error_code"] = exc.code
                    record["error_message"] = exc.message
                    record["card_attempts"] = [
                        {
                            "reservation_id": a.reservation_id,
                            "number": a.number,
                            "ok": a.ok,
                            "rented_new": a.rented_new,
                            "error_code": a.error_code,
                            "detail": a.detail,
                        }
                        for a in exc.attempts
                    ]
                    _log(f"[发信未完成:{exc.code}] {exc.message}")
                    return False, record
            if not send_sms:
                record["final_status"] = "parsed_only"
                return True, record
            if not sent_ok:
                record["final_status"] = "sms_not_sent"
                return False, record
            # 发完短信后单独复核 Cloud Code 接口状态
            probe2 = probe_fn(
                prof,
                proxy=proxy,
                headless=True,
                fetch_qr_link=False,
                timeout_sec=probe_timeout_sec,
                on_event=_live_event,
                **({"totp_secret": str(totp_secret).strip()} if str(totp_secret or "").strip() else {}),
            )
            st2 = str(probe2.get("status") or "")
            record["post_checks"].append(
                {
                    "attempt": 1,
                    "ts": _now_iso_cn(),
                    "t_sec": round(max(0.0, time.monotonic() - t0), 2),
                    "api_state": "ok" if st2 == "no_verification_needed" else st2,
                    "detail": str(probe2.get("message") or ""),
                }
            )
            record["final_status"] = "already_verified" if st2 == "no_verification_needed" else st2
            record["error_message"] = str(probe2.get("message") or "")
            ok = st2 in ("no_verification_needed", "already_verified")
            _log(f"[对照复核结果] ok={ok} | status={record['final_status']} | {record['error_message']}")
            return ok, record

        # 标准方式 1：桌面二维码页全程保活 + 下游可插拔执行器 + 截证复核 + 受控自动重试
        _log(
            f"[方式 1 · 目录取链（桌面二维码页全程保活 | 执行器={exec_name} | 窗口={'可见' if show_browser else '静默'}）] {prof}"
        )
        phone_limit_retries = 0
        aipax_free_retries = 0
        followup_verifies = 0
        max_limit_retries = max(0, int(max_phone_limit_retries)) if (send_sms and retry_on_phone_limit) else 0
        max_aipax_free_retries = max(0, int(max_aipax_retries)) if (send_sms and retry_on_phone_limit) else 0
        max_followups = max(0, int(max_followup_verifies)) if (send_sms and auto_continue_second_verify) else 0
        max_rounds = 1 + (max_aipax_free_retries if exec_name == "aipax" else max_limit_retries) + max_followups + (1 if exec_name == "aipax" and max_limit_retries > 0 else 0)
        hard_new_card_cap = max(0, int(max_new_cards_per_run))

        for round_idx in range(1, max_rounds + 1):
            round_t0 = time.monotonic()
            desktop_trace = {}
            cb_failed = [False]
            cb_aipax_fail: list[tuple[bool, str, str]] = []  # [(billed, error_code, error_message)]
            round_meta: dict[str, Any] = {
                "round": round_idx,
                "executor": exec_name,
                "short_url": "",
                "recipient_raw": "",
                "send_to": "",
                "sms_sent": False,
                "sender_number": "",
                "reservation_id": "",
                "rented_new": False,
                "rent_reason": "",
                "card_attempts": [],
                "aipax_run_id": "",
                "aipax_job_id": "",
                "aipax_state": "",
                "aipax_billed": False,
                "aipax_ok": None,
                "aipax_error_code": "",
                "aipax_message": "",
                "mobile_keep_alive_state": "",
                "mobile_final_url": "",
                "desktop_status": "",
                "desktop_error_kind": "",
                "desktop_error_text": "",
                "desktop_url_trace": [],
                "screenshot": "",
                "duration_sec": 0.0,
            }
            if round_idx > 1:
                record["retry_count"] = round_idx - 1
                if exec_name == "aipax":
                    _log(
                        f"[aipax 重拉新码重试 · 第 {round_idx}/{max_rounds} 轮] "
                        f"免费重试={aipax_free_retries}/{max_aipax_free_retries} | 已扣次={aipax_billed_count}/{hard_new_card_cap}"
                    )
                else:
                    _log(
                        f"[自动换卡重试 · 第 {round_idx}/{max_rounds} 轮] "
                        f"排除项={len(effective_exclude)} | 已新租卡={new_cards_rented}/{hard_new_card_cap}"
                    )

            round_auto_rent = bool(auto_rent and new_cards_rented < hard_new_card_cap)
            round_force_rent = bool(force_rent_new and round_idx == 1 and new_cards_rented < hard_new_card_cap)
            round_exclude_snapshot = list(effective_exclude)

            def _on_desktop_qr_ready(qr_info: dict) -> bool:
                timings["qr_ready"] = round(time.monotonic() - t0, 2)
                extracted_url = str(qr_info.get("short_url") or qr_info.get("qr_url") or "").strip()
                _log(f"获取短链: {extracted_url}")
                if not extracted_url:
                    cb_failed[0] = True
                    record["final_status"] = "qr_missing"
                    return False

                if exec_name == "aipax":
                    if not send_sms:
                        return False
                    # 付费预算硬上限：普通轮次严守 hard_new_card_cap；人工显式开启二验续跑（followup_verifies > 0）时允许追加 1 次
                    aipax_paid_allowed = (aipax_billed_count < hard_new_card_cap) or (followup_verifies > 0 and auto_continue_second_verify)
                    exec_ok, billed, err_code, err_msg = _run_aipax(
                        extracted_url,
                        round_meta=round_meta,
                        allow_paid=aipax_paid_allowed,
                    )
                    if exec_ok:
                        _log("[桌面页保活] aipax 已回报验证成功，继续监控桌面二维码页自动跳转、截证与接口复核...")
                        return True
                    cb_aipax_fail.append((billed, err_code, err_msg))
                    return False

                try:
                    sent_ok = _extract_and_send(
                        extracted_url,
                        round_exclude=round_exclude_snapshot,
                        round_auto_rent=round_auto_rent,
                        round_force_rent_new=round_force_rent,
                        round_meta=round_meta,
                    )
                    if sent_ok:
                        _log("[桌面页保活] 手机短信已发，正在保持桌面二维码页等待 Google 自动跳转完成并复核...")
                    return sent_ok
                except SmsExtractionError as exc:
                    record["final_status"] = "extract_error"
                    record["error_code"] = exc.code
                    record["error_message"] = exc.message
                    record["mobile_final_url"] = str(exc.final_url or "")
                    _log(f"[解析失败:{exc.code}] {exc.message}")
                    cb_failed[0] = True
                    return False
                except TextVerifiedError as exc:
                    record["final_status"] = "sms_error"
                    record["error_code"] = exc.code
                    record["error_message"] = exc.message
                    record["card_attempts"] = [
                        {
                            "reservation_id": a.reservation_id,
                            "number": a.number,
                            "ok": a.ok,
                            "rented_new": a.rented_new,
                            "error_code": a.error_code,
                            "detail": a.detail,
                        }
                        for a in exc.attempts
                    ]
                    round_meta["card_attempts"] = list(record["card_attempts"])
                    _log(f"[发信未完成:{exc.code}] {exc.message}")
                    for idx, a in enumerate(exc.attempts, 1):
                        tag = "新租" if a.rented_new else "已有"
                        _log(f"  尝试 {idx} ({tag} {a.number or a.reservation_id}): 失败[{a.error_code}] - {a.detail}")
                    cb_failed[0] = True
                    return False

            probe_kwargs: dict[str, Any] = {
                "proxy": proxy,
                "headless": not show_browser,
                "fetch_qr_link": True,
                "wait_for_verify_sec": max(30, int(keep_alive_seconds)) if send_sms else 0,
                "timeout_sec": probe_timeout_sec,
                "stop_on_face_option": stop_on_face_option,
                "on_qr_ready": _on_desktop_qr_ready,
                "trace_out": desktop_trace,
                "on_event": _live_event,
            }
            if send_sms and capture_success_screenshot:
                probe_kwargs["capture_success_screenshot"] = True
            if str(totp_secret or "").strip():
                probe_kwargs["totp_secret"] = str(totp_secret).strip()
            if show_browser and finish_hold_seconds > 0:
                probe_kwargs["finish_hold_sec"] = finish_hold_seconds
            if show_browser and keep_success_window_open:
                probe_kwargs["hold_on_success_until_closed"] = True
            probe = probe_fn(prof, **probe_kwargs)

            status = str(probe.get("status") or "")
            record["email"] = str(probe.get("email") or record["email"] or "")
            record["screenshot"] = str(probe.get("screenshot") or "")
            record["success_screenshot_has_email"] = bool(desktop_trace.get("success_screenshot_has_email"))
            record["desktop_url_trace"] = list(desktop_trace.get("desktop_url_trace") or [])
            record["desktop_verified"] = desktop_trace.get("desktop_verified")
            record["desktop_disabled"] = bool(desktop_trace.get("desktop_disabled"))
            record["desktop_error_kind"] = str(desktop_trace.get("desktop_error_kind") or "")
            record["desktop_error_text"] = str(desktop_trace.get("desktop_error_text") or "")
            record["post_checks"] = list(desktop_trace.get("post_checks") or [])
            if desktop_trace.get("has_face_option") or status == "face_verify_available":
                record["has_face_option"] = True
            if desktop_trace.get("selection_options"):
                record["selection_options"] = list(desktop_trace.get("selection_options") or [])
            if desktop_trace.get("face_option_reason"):
                record["face_option_reason"] = str(desktop_trace.get("face_option_reason") or "")
            for k_src, k_dst in (
                ("qr_ready_t_sec", "desktop_qr_ready"),
                ("desktop_spinner_t_sec", "desktop_spinner"),
                ("desktop_verified_t_sec", "desktop_verified"),
                ("desktop_error_t_sec", "desktop_error"),
            ):
                if k_src in desktop_trace:
                    timings[k_dst] = desktop_trace[k_src]

            round_meta["desktop_status"] = status
            round_meta["desktop_error_kind"] = record["desktop_error_kind"]
            round_meta["desktop_error_text"] = record["desktop_error_text"]
            round_meta["desktop_url_trace"] = list(record["desktop_url_trace"])
            round_meta["screenshot"] = record["screenshot"]
            round_meta["duration_sec"] = round(max(0.0, time.monotonic() - round_t0), 2)
            record["attempts_history"].append(round_meta)

            if cb_failed[0]:
                ok = False
                return ok, record

            # 若 aipax 执行器自身报错（但桌面尚未确认通过），按是否全局阻断 / 是否未扣次决定立即停手还是重拉新码重试
            if cb_aipax_fail and status not in ("no_verification_needed", "already_verified"):
                billed_flag, aipax_err_code, aipax_err_msg = cb_aipax_fail[0]
                record["final_status"] = f"aipax_{aipax_err_code or 'failed'}"
                record["error_code"] = aipax_err_code or "aipax_failed"
                record["error_message"] = aipax_err_msg or "aipax 短链验证未通过"
                _log(
                    f"[第 {round_idx} 轮 aipax 未通过] billed={billed_flag} | err={record['error_code']} "
                    f"| {record['error_message']}"
                )
                if is_aipax_global_blocker(aipax_err_code):
                    _log(f"[全局阻断停止] {record['error_code']}，停止重试避免无效消耗。")
                    return False, record
                if (
                    retry_on_phone_limit
                    and not billed_flag
                    and is_aipax_error_retryable(aipax_err_code)
                    and aipax_free_retries < max_aipax_free_retries
                ):
                    aipax_free_retries += 1
                    _log(
                        f"[aipax 未扣次可重试 · 第 {aipax_free_retries}/{max_aipax_free_retries} 次] "
                        "本次未扣额度，重新打开桌面页生成新二维码后再试..."
                    )
                    continue
                return False, record

            record["final_status"] = status
            record["error_message"] = str(probe.get("message") or "")
            _log(
                f"[第 {round_idx} 轮桌面复核] ok={probe.get('ok')} | status={status} "
                f"| email={record['email'] or '-'} | {record['error_message']}"
            )
            if record["screenshot"]:
                _log(f"[现场截图] {record['screenshot']}")

            if status == "face_verify_available":
                record["error_code"] = "face_verify_available"
                _print_face_option_notice(record)
                ok = False
                return ok, record

            if status in ("no_verification_needed", "already_verified"):
                ok = True
                _log("✅ 确认通过：该账号当前已无需再验证（可去后台标 approved）。")
                return ok, record
            if not send_sms and status == "qr_ready":
                ok = True
                return ok, record

            # aipax 执行器已发完但桌面复核报「号码/设备次数过多」或「桌面验证错误」：受控重拉新码重试（严守付费上限）
            if exec_name == "aipax" and status in ("phone_limit_exceeded", "desktop_iap_error") and round_meta["sms_sent"]:
                if not retry_on_phone_limit:
                    record["error_code"] = status
                    return False, record
                if not round_meta.get("aipax_billed") and aipax_free_retries < max_aipax_free_retries:
                    aipax_free_retries += 1
                    _log(f"[aipax 桌面未通过且未扣次 · 重试 {aipax_free_retries}/{max_aipax_free_retries}] 重拉新码重试...")
                    continue
                if round_meta.get("aipax_billed") and aipax_billed_count < hard_new_card_cap and phone_limit_retries < max_limit_retries:
                    phone_limit_retries += 1
                    _log(
                        f"[aipax 桌面报错付费重试 · {phone_limit_retries}/{max_limit_retries}] "
                        f"已扣次 {aipax_billed_count}/{hard_new_card_cap}，重拉新码重试..."
                    )
                    continue
                record["error_code"] = status
                _log(
                    f"[安全停止] aipax 已扣次 {aipax_billed_count}/{hard_new_card_cap} 且桌面仍报 {status}，"
                    "已留存桌面报错截图交人工复核，不再继续扣费。"
                )
                return False, record

            # TextVerified 核心闭环：桌面明确报「设备或电话号码用于验证的次数过多」
            if exec_name == "textverified" and status == "phone_limit_exceeded" and round_meta["sms_sent"]:
                used_rid = str(round_meta.get("reservation_id") or "").strip()
                used_num = str(round_meta.get("sender_number") or "").strip()
                used_label = used_num or used_rid or "未知卡"

                # 硬安全熔断：若刚新租的卡首单就报“设备或电话号码次数过多”，高度怀疑是代理 IP/环境或账号风控，
                # 绝不继续花钱买卡，也不把这张刚花 $2 租的新卡永久拉黑！
                if round_meta.get("rented_new"):
                    record["error_code"] = "suspected_ip_or_env_limit"
                    record["error_message"] = (
                        f"【安全熔断】刚新租的卡 {used_label} 首单即被 Google 桌面页报「设备或电话号码验证次数过多」，"
                        "高度怀疑是手机端代理 IP/设备环境或该账号本身风控（或号码刚被前任用过）。"
                        "已强制停止（不再自动买卡，且未将新卡写入冷却清单），请先核查/更换干净美区代理节点后复测！"
                    )
                    _log(record["error_message"])
                    return False, record

                # 已有旧卡确证被 Google 限次拒收 -> 写入 6h 冷却跳过清单，并加入本次排除列表
                record_google_rejected_card(
                    reservation_id=used_rid,
                    number=used_num,
                    email=record["email"],
                    reason="phone_limit_exceeded",
                    path=rejected_cards_path,
                )
                for tok in (used_rid, used_num):
                    if tok and tok not in effective_exclude:
                        effective_exclude.append(tok)
                record["exclude_cards"] = list(effective_exclude)
                record["google_rejected_cards_added"].append(
                    {"reservation_id": used_rid, "number": used_num}
                )
                _log(
                    f"[已标记冷却卡] 已有卡 {used_label} 被 Google 桌面页报次数过多拒收，已加入 6h 冷却跳过清单。"
                )

                if not retry_on_phone_limit:
                    record["error_code"] = "phone_limit_exceeded"
                    return False, record

                if phone_limit_retries >= max_limit_retries:
                    record["error_code"] = "phone_limit_retry_exhausted"
                    record["error_message"] = (
                        f"已连续 {phone_limit_retries + 1} 轮命中 Google 号码/设备次数过多（达单次运行重试上限 {max_phone_limit_retries} 次），已熔断停止。"
                    )
                    _log(f"[安全停止] {record['error_message']}")
                    return False, record
                phone_limit_retries += 1

                # 换卡重拉浏览器前做零花费只读预检（真实 TextVerified 模式或注入了 _preflight_fn 时执行）
                preflight = _preflight_fn
                if preflight is None and _send_fn is None:
                    preflight = _preflight_card_retry
                if preflight is not None:
                    can_retry, pf_code, pf_reason = preflight(
                        effective_exclude,
                        auto_rent=auto_rent,
                        new_cards_rented=new_cards_rented,
                        max_new_cards_per_run=hard_new_card_cap,
                        proxy=proxy,
                    )
                    if not can_retry:
                        record["error_code"] = pf_code or "retry_blocked"
                        record["error_message"] = pf_reason
                        _log(f"[停止自动换卡:{record['error_code']}] {pf_reason}")
                        return False, record
                    _log(f"[换卡预检通过] {pf_reason}")
                continue

            # 连续验证闭环：桌面已明确跳到 auth_success_gemini（说明刚过了一验），但 Cloud Code 复核仍为 validation_required
            # （典型「一验刚过、立刻触发二验」）。绝不拉黑刚立功的卡，直接复用当前可用卡再跑 1 轮完成二验！
            if (
                status == "validation_required"
                and record["desktop_verified"] is True
                and round_meta["sms_sent"]
                and auto_continue_second_verify
                and followup_verifies < max_followups
            ):
                followup_verifies += 1
                record["followup_verify_count"] = followup_verifies
                _log(
                    f"[自动续跑二验 · 第 {followup_verifies}/{max_followups} 次] "
                    "本轮桌面已跳「身份验证成功」，但 Cloud Code 复核仍提示需要验证（刚过一验紧接着触发二验），"
                    "将保留当前可用卡自动进入下一轮完成二验..."
                )
                continue

            # 其他一切非成功状态（账号封禁 forbidden / 未知 desktop_iap_error / 超时 / 未登录等）：Fail-Closed 直接停止
            ok = False
            return ok, record

        return ok, record
    except Exception as exc:
        record["final_status"] = record["final_status"] or "exception"
        record["error_code"] = record["error_code"] or type(exc).__name__
        record["error_message"] = record["error_message"] or str(exc)
        raise
    finally:
        record["final_ok"] = bool(ok)
        record["finished_at"] = _now_iso_cn()
        record["duration_sec"] = round(max(0.0, time.monotonic() - t0), 2)
        target_log = Path(run_log_path) if run_log_path is not None else DEFAULT_RUN_LOG_PATH
        written = append_jsonl_record(
            target_log,
            record,
            respect_disable_env=(run_log_path is None),
        )
        if written:
            _log(f"[运行日志已落盘] {target_log} | run_id={run_id}")


def main() -> None:
    ok, _rec = run_once(
        profile_dir=PROFILE_DIR,
        short_url=SHORT_URL,
        executor=QR_EXECUTOR,
        aipax_card_code=AIPAX_CARD_CODE,
        aipax_require_hk_ip=AIPAX_REQUIRE_HK_IP,
        max_aipax_retries=MAX_AIPAX_RETRIES,
        proxy=PROXY,
        send_sms=SEND_SMS,
        stop_on_face_option=STOP_ON_FACE_OPTION,
        auto_rent=AUTO_RENT,
        force_rent_new=FORCE_RENT_NEW,
        exclude_cards=EXCLUDE_CARDS,
        probe_timeout_sec=PROBE_TIMEOUT_SEC,
        keep_alive_seconds=KEEP_ALIVE_SECONDS,
        show_browser=SHOW_BROWSER,
        keep_success_window_open=KEEP_SUCCESS_WINDOW_OPEN,
        keep_desktop_open=KEEP_DESKTOP_OPEN,
        finish_hold_seconds=FINISH_HOLD_SECONDS,
        debug=DEBUG,
        retry_on_phone_limit=RETRY_ON_PHONE_LIMIT,
        max_phone_limit_retries=MAX_PHONE_LIMIT_RETRIES,
        auto_continue_second_verify=AUTO_CONTINUE_SECOND_VERIFY,
        max_followup_verifies=MAX_FOLLOWUP_VERIFIES,
        max_new_cards_per_run=MAX_NEW_CARDS_PER_RUN,
    )
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
