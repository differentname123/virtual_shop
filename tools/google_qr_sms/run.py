"""一键串联运行入口 (`tools/google_qr_sms/run.py`) —— 薄串联 + 全变量结构化日志留痕。

支持两种输入方式（下方二选一，另一个留空 ""，防止误跑错账号）：
1. 已有登录目录（如 emerdunlopuli_gmail_com）：填 PROFILE_DIR，SHORT_URL 留空 ""
   -> 打开桌面二维码原网页并全程保活 -> 子线程解析短链并发短信 -> 等待桌面自动跳转完成 -> 接口实锤复核
2. 手动拿到短链接（如 layshasyed@gmail.com）：PROFILE_DIR 留空 ""，填 SHORT_URL
   -> 跳过目录取链 -> 直接解析出收信号码与正文 -> 在手机验证页保活期间发短信

每次运行（无论成功或失败）均自动追加 1 条全变量结构化记录到 `logs/google_qr_sms_runs.jsonl`，
保留桌面是否保活、目标短码、发信号码、各阶段耗时、桌面跳转轨迹与接口复核结果，供后续多变量复盘分析。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import secrets
import sys
import time
from typing import Any, Optional, Sequence

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.paths import DEFAULT_LOG_DIR
from tools.google_qr_sms.extractor import ExtractResult, SmsExtractionError, extract_sms_sync
from tools.google_qr_sms.parser import classify_sms_target
from tools.google_qr_sms.textverified_sender import (
    TextVerifiedError,
    append_jsonl_record,
    send_google_sms,
)

# ==================== 直接改下面参数后点击运行 ====================
# 【二选一，未使用的那一项请留空 ""】
PROFILE_DIR = r"W:\temp\google_checkin_accounts\xiaohuolong123456_gmail_com"
SHORT_URL = ""
PROXY = "http://127.0.0.1:7891"    # 美区代理；直连改为 None
SEND_SMS = True                    # True=解析完立刻发短信；只想测试解析不发信改为 False
AUTO_RENT = True                   # True=满足确定性条件（0张可用卡或已有卡均确证失效）时自动花 $2.00 租 1 天卡；有疑问会自动暂停
EXCLUDE_CARDS: list[str] = []      # 若某张卡短信发得出但 Google 不认，填卡号或租用 ID 自动跳过
KEEP_ALIVE_SECONDS = 90            # 发短信后页面保活等待秒数（确认 Google 跳转完成）
SHOW_BROWSER = True                # True=弹出可见 Chrome 窗口（桌面页 + 手机页肉眼全程可见）；稳定跑量后可改 False 静默运行
KEEP_DESKTOP_OPEN = True           # 方式 1 专用实验开关：True=发短信期间保持桌面二维码页打开；改 False 可做“关桌面页对照实验”
FINISH_HOLD_SECONDS = 5            # SHOW_BROWSER=True 时，窗口关闭前多停留几秒方便你看清最终页面（0=不额外停留）
DEBUG = True                       # True=实时打印每一步跳转、点击、RPC 与复核日志
# =================================================================

DEFAULT_RUN_LOG_PATH = DEFAULT_LOG_DIR / "google_qr_sms_runs.jsonl"
_TZ_CN = timezone(timedelta(hours=8))


def _now_iso_cn() -> str:
    return datetime.now(tz=_TZ_CN).isoformat(timespec="seconds")


def run_once(
    *,
    profile_dir: str = "",
    short_url: str = "",
    proxy: Optional[str] = PROXY,
    send_sms: bool = SEND_SMS,
    auto_rent: bool = AUTO_RENT,
    exclude_cards: Sequence[str] = (),
    keep_alive_seconds: int = KEEP_ALIVE_SECONDS,
    show_browser: bool = SHOW_BROWSER,
    keep_desktop_open: bool = KEEP_DESKTOP_OPEN,
    finish_hold_seconds: float = FINISH_HOLD_SECONDS,
    debug: bool = DEBUG,
    run_log_path: Optional[Path | str] = None,
    _probe_fn: Any = None,
    _extract_fn: Any = None,
    _send_fn: Any = None,
) -> tuple[bool, dict[str, Any]]:
    """执行单次过验流程并保证落盘 1 条完整因果分析记录；返回 `(ok, record)`。"""
    prof = str(profile_dir or "").strip().strip("\"'").strip()
    url = str(short_url or "").strip()

    # Fail-Closed：两项同时填时不猜测意图，防止误给错账号发短信
    if prof and url:
        print("[已中止] PROFILE_DIR 和 SHORT_URL 不能同时填写，请将不需要的那一项留空 \"\" 后重试。")
        return False, {"error_code": "ambiguous_input"}
    if not prof and not url:
        print("[已中止] 请至少填写 PROFILE_DIR（已登录目录）或 SHORT_URL（验证短链）其中一项。")
        return False, {"error_code": "missing_input"}

    mode = "short_url" if url else "profile_dir"
    started_at = _now_iso_cn()
    t0 = time.monotonic()
    run_id = f"{datetime.now(tz=_TZ_CN).strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(3)}"
    timings: dict[str, float] = {}
    desktop_trace: dict[str, Any] = {}

    record: dict[str, Any] = {
        "run_id": run_id,
        "started_at": started_at,
        "finished_at": "",
        "duration_sec": 0.0,
        "mode": mode,
        "profile_dir": prof,
        "email": "",
        "proxy": str(proxy or ""),
        "send_sms_enabled": bool(send_sms),
        "auto_rent_enabled": bool(auto_rent),
        "exclude_cards": [str(x) for x in exclude_cards if str(x or "").strip()],
        "desktop_kept_alive": bool(mode == "profile_dir" and send_sms and keep_desktop_open),
        "show_browser": bool(show_browser),
        "keep_alive_seconds": int(keep_alive_seconds),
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
        "card_attempts": [],
        "mobile_keep_alive_state": "",
        "mobile_final_url": "",
        "desktop_verified": None,
        "desktop_disabled": False,
        "desktop_url_trace": [],
        "post_checks": [],
        "timings_sec": timings,
        "final_ok": False,
        "final_status": "",
        "error_code": "",
        "error_message": "",
        "screenshot": "",
    }

    extract_fn = _extract_fn or extract_sms_sync
    send_fn = _send_fn or send_google_sms

    def _extract_and_send(target_short_url: str) -> bool:
        record["short_url"] = target_short_url
        sms_sent = False

        def _on_extracted(res: ExtractResult) -> None:
            nonlocal sms_sent
            timings["sms_extracted"] = round(time.monotonic() - t0, 2)
            target = classify_sms_target(res.recipient)
            record["recipient_raw"] = res.recipient
            record["send_to"] = target.send_to or "".join(ch for ch in res.recipient if ch.isdigit())
            record["target_kind"] = target.kind
            record["target_compatible"] = bool(target.textverified_compatible)
            record["extract_source"] = res.source
            record["sms_body"] = res.body

            print("收信号码:", res.recipient, flush=True)
            print("短信正文:", res.body, flush=True)
            print("号码判定:", ("✅ " if target.textverified_compatible else "⚠️ ") + target.hint, flush=True)
            if not send_sms:
                return
            sent = send_fn(
                res.recipient,
                res.body,
                auto_rent=auto_rent,
                exclude_reservation_ids=exclude_cards,
                proxy=proxy,
            )
            sms_sent = True
            timings["sms_sent"] = round(time.monotonic() - t0, 2)
            record["sms_sent"] = True
            record["sender_number"] = sent.sender_number
            record["reservation_id"] = sent.reservation_id
            record["send_to"] = sent.send_to
            record["rented_new"] = bool(sent.rented_new)
            record["rent_reason"] = sent.rent_reason
            record["card_attempts"] = [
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
            if sent.target_warning:
                print(f"[提示] {sent.target_warning}", flush=True)
            rent_part = f" | 租卡依据={sent.rent_reason}" if sent.rent_reason else ""
            print(
                f"[发信成功] 使用号码={sent.sender_number or sent.reservation_id} "
                f"| 目标={sent.send_to} | 是否新租卡={sent.rented_new}{rent_part}",
                flush=True,
            )
            for idx, a in enumerate(sent.attempts, 1):
                tag = "新租" if a.rented_new else "已有"
                st = "成功" if a.ok else f"跳过[{a.error_code}]({a.detail})"
                print(f"  尝试 {idx} ({tag} {a.number or a.reservation_id}): {st}", flush=True)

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
        if res.keep_alive_state == "verified":
            timings["mobile_verified"] = round(time.monotonic() - t0, 2)
        if res.keep_alive_state:
            print(f"[手机页保活结果] {res.keep_alive_state} | final_url={res.final_url}", flush=True)
        return sms_sent

    ok = False
    try:
        # 方式 2：手动拿到短链接（你本机桌面浏览器保持二维码页打开，脚本只负责手机侧解析与发短信）
        if url:
            print(f"[方式 2 · 直接短链] {url}", flush=True)
            try:
                sent_ok = _extract_and_send(url)
                if not send_sms:
                    ok = True
                    record["final_status"] = "parsed_only"
                elif sent_ok and record["mobile_keep_alive_state"] in ("verified", ""):
                    ok = True
                    record["final_status"] = "mobile_verified" if record["mobile_keep_alive_state"] == "verified" else "sms_sent"
                else:
                    ok = False
                    record["final_status"] = f"mobile_{record['mobile_keep_alive_state'] or 'unknown'}"
            except SmsExtractionError as exc:
                record["final_status"] = "extract_error"
                record["error_code"] = exc.code
                record["error_message"] = exc.message
                record["mobile_final_url"] = str(exc.final_url or "")
                print(f"[解析失败:{exc.code}] {exc.message}")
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
                print(f"[发信未完成:{exc.code}] {exc.message}")
                for idx, a in enumerate(exc.attempts, 1):
                    tag = "新租" if a.rented_new else "已有"
                    print(f"  尝试 {idx} ({tag} {a.number or a.reservation_id}): 失败[{a.error_code}] - {a.detail}")
            return ok, record

        # 方式 1：已登录目录全链路
        if _probe_fn is None:
            from tools.antigravity_verify_link import get_antigravity_verify_link as _default_probe

            probe_fn = _default_probe
        else:
            probe_fn = _probe_fn

        def _live_event(msg: str) -> None:
            if debug or show_browser:
                print(msg, flush=True)

        # 实验对照模式：KEEP_DESKTOP_OPEN=False 时先关掉桌面页再解析发短信，随后单独复核接口
        if not keep_desktop_open:
            print(
                f"[方式 1 · 目录取链（对照模式：关闭桌面页后再发短信 | 窗口={'可见' if show_browser else '静默'}）] {prof}",
                flush=True,
            )
            probe1 = probe_fn(
                prof,
                proxy=proxy,
                headless=not show_browser,
                fetch_qr_link=True,
                wait_for_verify_sec=0,
                trace_out=desktop_trace,
                on_event=_live_event,
            )
            record["email"] = str(probe1.get("email") or "")
            record["screenshot"] = str(probe1.get("screenshot") or "")
            if desktop_trace:
                record["desktop_url_trace"] = list(desktop_trace.get("desktop_url_trace") or [])
            st1 = str(probe1.get("status") or "")
            if st1 in ("no_verification_needed", "already_verified"):
                record["final_status"] = st1
                record["error_message"] = str(probe1.get("message") or "")
                ok = True
                print(f"✅ 无需发短信：{record['error_message']}", flush=True)
                return ok, record
            extracted_url = str(probe1.get("short_url") or probe1.get("qr_url") or "").strip()
            if st1 != "qr_ready" or not extracted_url:
                record["final_status"] = st1 or "qr_missing"
                record["error_message"] = str(probe1.get("message") or "")
                print(f"[取链未就绪] status={st1} | {record['error_message']}", flush=True)
                return False, record
            print(f"获取短链（桌面窗口已关闭）: {extracted_url}", flush=True)
            try:
                sent_ok = _extract_and_send(extracted_url)
            except SmsExtractionError as exc:
                record["final_status"] = "extract_error"
                record["error_code"] = exc.code
                record["error_message"] = exc.message
                record["mobile_final_url"] = str(exc.final_url or "")
                print(f"[解析失败:{exc.code}] {exc.message}", flush=True)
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
                print(f"[发信未完成:{exc.code}] {exc.message}", flush=True)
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
                on_event=_live_event,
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
            print(f"[对照复核结果] ok={ok} | status={record['final_status']} | {record['error_message']}", flush=True)
            return ok, record

        print(
            f"[方式 1 · 目录取链（桌面二维码页全程保活 | 窗口={'可见' if show_browser else '静默'}）] {prof}",
            flush=True,
        )
        cb_failed = [False]

        def _on_desktop_qr_ready(qr_info: dict) -> bool:
            timings["qr_ready"] = round(time.monotonic() - t0, 2)
            extracted_url = str(qr_info.get("short_url") or qr_info.get("qr_url") or "").strip()
            print(f"获取短链: {extracted_url}", flush=True)
            if not extracted_url:
                cb_failed[0] = True
                record["final_status"] = "qr_missing"
                return False
            try:
                sent_ok = _extract_and_send(extracted_url)
                if sent_ok:
                    print("[桌面页保活] 手机短信已发，正在保持桌面二维码页等待 Google 自动跳转完成并复核...", flush=True)
                return sent_ok
            except SmsExtractionError as exc:
                record["final_status"] = "extract_error"
                record["error_code"] = exc.code
                record["error_message"] = exc.message
                record["mobile_final_url"] = str(exc.final_url or "")
                print(f"[解析失败:{exc.code}] {exc.message}", flush=True)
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
                print(f"[发信未完成:{exc.code}] {exc.message}", flush=True)
                for idx, a in enumerate(exc.attempts, 1):
                    tag = "新租" if a.rented_new else "已有"
                    print(f"  尝试 {idx} ({tag} {a.number or a.reservation_id}): 失败[{a.error_code}] - {a.detail}", flush=True)
                cb_failed[0] = True
                return False

        probe_kwargs: dict[str, Any] = {
            "proxy": proxy,
            "headless": not show_browser,
            "fetch_qr_link": True,
            "wait_for_verify_sec": max(30, int(keep_alive_seconds)) if send_sms else 0,
            "on_qr_ready": _on_desktop_qr_ready,
            "trace_out": desktop_trace,
            "on_event": _live_event,
        }
        if show_browser and finish_hold_seconds > 0:
            probe_kwargs["finish_hold_sec"] = finish_hold_seconds
        probe = probe_fn(prof, **probe_kwargs)
        record["email"] = str(probe.get("email") or "")
        record["screenshot"] = str(probe.get("screenshot") or "")
        if desktop_trace:
            record["desktop_url_trace"] = list(desktop_trace.get("desktop_url_trace") or [])
            record["desktop_verified"] = desktop_trace.get("desktop_verified")
            record["desktop_disabled"] = bool(desktop_trace.get("desktop_disabled"))
            record["post_checks"] = list(desktop_trace.get("post_checks") or [])
            for k_src, k_dst in (
                ("qr_ready_t_sec", "desktop_qr_ready"),
                ("desktop_spinner_t_sec", "desktop_spinner"),
                ("desktop_verified_t_sec", "desktop_verified"),
            ):
                if k_src in desktop_trace:
                    timings[k_dst] = desktop_trace[k_src]

        if cb_failed[0]:
            ok = False
            return ok, record

        status = str(probe.get("status") or "")
        record["final_status"] = status
        record["error_message"] = str(probe.get("message") or "")
        print(f"[最终实测复核] ok={probe.get('ok')} | status={status} | email={record['email'] or '-'} | {record['error_message']}")
        if record["screenshot"]:
            print(f"[现场截图] {record['screenshot']}")

        if status in ("no_verification_needed", "already_verified"):
            ok = True
            print("✅ 确认通过：该账号当前已无需再验证（可去后台标 approved）。")
        elif not send_sms and status == "qr_ready":
            ok = True
        else:
            ok = False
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
            print(f"[运行日志已落盘] {target_log} | run_id={run_id}", flush=True)


def main() -> None:
    ok, _rec = run_once(
        profile_dir=PROFILE_DIR,
        short_url=SHORT_URL,
        proxy=PROXY,
        send_sms=SEND_SMS,
        auto_rent=AUTO_RENT,
        exclude_cards=EXCLUDE_CARDS,
        keep_alive_seconds=KEEP_ALIVE_SECONDS,
        show_browser=SHOW_BROWSER,
        keep_desktop_open=KEEP_DESKTOP_OPEN,
        finish_hold_seconds=FINISH_HOLD_SECONDS,
        debug=DEBUG,
    )
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
