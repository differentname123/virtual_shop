# -*- coding: utf-8 -*-
"""
扫码验证页实时保活与本机接管桥 (`tools/google_qr_sms/live_qr_hold.py`)。

单一职责（仅用于本机 `127.0.0.1:8090` 实号现场联调）：
- 当正常登录抵达扫码验证页且开启 `QR_LIVE_TAKEOVER_HOLD_ENABLED` 时，
  在持有 Patchright 浏览器对象的原工作线程内挂起等待指令，**绝不关闭当前无头 Chrome 窗口**；
- 通过线程安全队列接收来自本机管理台 (`127.0.0.1:8090`) 的只读检查（URL/正文/按钮/输入框/截图）、
  逐步操作（点击/填写/按键）或触发自动接码联调命令，直至显式发送 `release` 才关闭释放。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import logging
from pathlib import Path
import queue
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional
import uuid

from tools.google_login.key_store import TZ_CN
from tools.google_login.login import (
    _DISMISS_RE,
    _SPEEDBUMP_RE,
    _body_text,
    _capture_email_proof_screenshot,
    _classify_page,
    _human_click,
    _human_pause,
    _human_type,
    _is_email_visually_shown,
    _is_logged_in,
    _is_osid_logged_in,
    _safe_click,
    _save_screenshot,
    _try_qr_to_sms_fallback,
    _visible_button,
    _wait_screenshot_ready,
)

logger = logging.getLogger("google_qr_sms.live_qr_hold")

# 保活最长安全上限（2 小时）；去掉该上限在忘记手动 release 时会永久占住一个浏览器槽位
DEFAULT_HOLD_MAX_SECONDS = 7200.0


@dataclass
class _CommandPacket:
    payload: Dict[str, Any]
    done: threading.Event = field(default_factory=threading.Event)
    result: Dict[str, Any] = field(default_factory=dict)


@dataclass
class _HeldSession:
    session_id: str
    email: str
    access_key: str
    profile_dir: str
    qr_screenshot: str
    created_at: str
    created_mono: float
    cmd_queue: "queue.Queue[_CommandPacket]" = field(default_factory=queue.Queue)
    last_url: str = ""
    released: bool = False


def _inspect_live_page(page: Any, context: Any, email: str, *, save_shot: bool = True) -> Dict[str, Any]:
    url = str(getattr(page, "url", "") or "")
    try:
        title = str(page.title() or "")
    except Exception:
        title = ""
    try:
        kind, _ = _classify_page(page, context, email)
    except Exception as exc:
        kind = f"classify_error:{type(exc).__name__}"

    body = _body_text(page)
    shot = _save_screenshot(page, email, "live_qr_inspect") if save_shot else ""

    buttons: List[Dict[str, Any]] = []
    try:
        loc = page.locator("button, a, [role='button'], [role='link'], [data-challengetype]")
        for i in range(min(loc.count(), 40)):
            el = loc.nth(i)
            try:
                if not el.is_visible(timeout=120):
                    continue
                txt = re.sub(r"\s+", " ", str(el.inner_text(timeout=200) or "")).strip()
                aria = str(el.get_attribute("aria-label") or "").strip()
                if not txt and not aria:
                    continue
                buttons.append(
                    {
                        "index": i,
                        "text": txt[:140],
                        "aria_label": aria[:140],
                        "id": str(el.get_attribute("id") or ""),
                        "role": str(el.get_attribute("role") or ""),
                        "challenge_type": str(el.get_attribute("data-challengetype") or ""),
                        "disabled": (
                            str(el.get_attribute("aria-disabled") or "").lower() == "true"
                            or el.get_attribute("disabled") is not None
                        ),
                    }
                )
            except Exception:
                continue
    except Exception:
        pass

    inputs: List[Dict[str, Any]] = []
    try:
        loc = page.locator("input, select, [role='combobox'], [role='listbox']")
        for i in range(min(loc.count(), 25)):
            el = loc.nth(i)
            try:
                if not el.is_visible(timeout=120):
                    continue
                tag = str(el.evaluate("e => e.tagName.toLowerCase()") or "")
                val = ""
                if tag in ("input", "select"):
                    try:
                        val = str(el.input_value(timeout=150) or "")
                    except Exception:
                        val = ""
                else:
                    val = re.sub(r"\s+", " ", str(el.inner_text(timeout=150) or "")).strip()[:80]
                inputs.append(
                    {
                        "index": i,
                        "tag": tag,
                        "id": str(el.get_attribute("id") or ""),
                        "name": str(el.get_attribute("name") or ""),
                        "type": str(el.get_attribute("type") or ""),
                        "autocomplete": str(el.get_attribute("autocomplete") or ""),
                        "aria_label": str(el.get_attribute("aria-label") or "")[:100],
                        "value": val[:80],
                    }
                )
            except Exception:
                continue
    except Exception:
        pass

    alerts: List[str] = []
    try:
        loc = page.locator("[role='alert'], [aria-live='assertive'], [aria-live='polite']")
        for i in range(min(loc.count(), 12)):
            el = loc.nth(i)
            try:
                if not el.is_visible(timeout=120):
                    continue
                txt = re.sub(r"\s+", " ", str(el.inner_text(timeout=150) or "")).strip()
                if txt and txt not in alerts:
                    alerts.append(txt[:200])
            except Exception:
                continue
    except Exception:
        pass

    return {
        "url": url,
        "title": title,
        "classified_kind": kind,
        "logged_in": bool(_is_logged_in(page, context, email) or _is_osid_logged_in(page, context, email)),
        "body_text": body[:4000],
        "buttons": buttons,
        "inputs": inputs,
        "alerts": alerts,
        "screenshot_path": shot,
    }


class LiveQrSessionRegistry:
    """线程安全的本机实号扫码页保活会话注册表（供 127.0.0.1:8090 管理台接管调试）。"""

    def __init__(self, *, default_hold_timeout_sec: float = DEFAULT_HOLD_MAX_SECONDS) -> None:
        self._lock = threading.Lock()
        self._sessions: Dict[str, _HeldSession] = {}
        self._order: List[str] = []
        self.default_hold_timeout_sec = max(10.0, float(default_hold_timeout_sec))

    def list_sessions(self) -> List[Dict[str, Any]]:
        now = time.monotonic()
        with self._lock:
            out: List[Dict[str, Any]] = []
            for sid in reversed(self._order):
                s = self._sessions.get(sid)
                if s is None or s.released:
                    continue
                out.append(
                    {
                        "session_id": s.session_id,
                        "email": s.email,
                        "access_key": s.access_key,
                        "profile_dir": s.profile_dir,
                        "qr_screenshot": s.qr_screenshot,
                        "created_at": s.created_at,
                        "held_seconds": round(max(0.0, now - s.created_mono), 1),
                        "last_url": s.last_url,
                    }
                )
            return out

    def _resolve_session(self, session_id: str = "") -> Optional[_HeldSession]:
        clean_id = str(session_id or "").strip()
        with self._lock:
            if clean_id:
                s = self._sessions.get(clean_id)
                return s if (s is not None and not s.released) else None
            for sid in reversed(self._order):
                s = self._sessions.get(sid)
                if s is not None and not s.released:
                    return s
            return None

    def dispatch(
        self,
        command: Dict[str, Any],
        *,
        session_id: str = "",
        timeout_sec: float = 120.0,
    ) -> Dict[str, Any]:
        sess = self._resolve_session(session_id)
        if sess is None:
            return {"ok": False, "error": "no_active_session", "message": "当前没有保活中的扫码浏览器会话"}
        pkt = _CommandPacket(payload=dict(command))
        sess.cmd_queue.put(pkt)
        if not pkt.done.wait(timeout=max(1.0, float(timeout_sec))):
            return {"ok": False, "error": "command_timeout", "message": f"等待浏览器执行指令超时 ({timeout_sec:.0f}s)"}
        return pkt.result

    def release_all(self) -> None:
        with self._lock:
            active = [s for s in self._sessions.values() if not s.released]
        for s in active:
            s.cmd_queue.put(_CommandPacket(payload={"action": "release"}))

    def hold_live_page(
        self,
        page: Any,
        context: Any,
        *,
        email: str,
        access_key: str,
        profile_dir: str,
        qr_screenshot: str,
        sms_provider: Any = None,
        on_sms_complete: Optional[Callable[[Dict[str, Any]], None]] = None,
        hold_timeout_sec: Optional[float] = None,
    ) -> Dict[str, Any]:
        """在 Patchright 所属工作线程内保活当前页面，循环响应本机接管指令，直到收到 release 或达保活上限。"""
        sid = uuid.uuid4().hex[:12]
        now_iso = datetime.now(tz=TZ_CN).strftime("%Y-%m-%d %H:%M:%S")
        sess = _HeldSession(
            session_id=sid,
            email=str(email or "").strip(),
            access_key=str(access_key or "").strip(),
            profile_dir=str(profile_dir or ""),
            qr_screenshot=str(qr_screenshot or ""),
            created_at=now_iso,
            created_mono=time.monotonic(),
            last_url=str(getattr(page, "url", "") or ""),
        )
        with self._lock:
            self._sessions[sid] = sess
            self._order.append(sid)

        max_hold = float(hold_timeout_sec) if hold_timeout_sec is not None else self.default_hold_timeout_sec
        deadline = time.monotonic() + max(5.0, max_hold)

        banner = (
            f"[LIVE TAKEOVER READY] session={sid} | email={sess.email} | key={sess.access_key or '-'} "
            f"| 浏览器已停在扫码页并持续保活（不关闭，最长 {max_hold:.0f}s），等待本机 127.0.0.1:8090 接管指令"
        )
        logger.info(banner)
        print(f"{now_iso} {banner}", flush=True)

        final_summary: Dict[str, Any] = {
            "session_id": sid,
            "released_reason": "timeout",
            "last_url": sess.last_url,
        }
        try:
            while time.monotonic() < deadline:
                try:
                    if page.is_closed():
                        final_summary["released_reason"] = "page_closed"
                        break
                except Exception:
                    final_summary["released_reason"] = "page_closed"
                    break

                try:
                    pkt = sess.cmd_queue.get(timeout=0.5)
                except queue.Empty:
                    continue

                cmd = pkt.payload
                action = str(cmd.get("action") or "inspect").strip().lower()
                wait_ms = max(0, min(15000, int(cmd.get("wait_ms") or 1500)))
                try:
                    if action == "release":
                        final_summary["released_reason"] = "manual_release"
                        final_summary["last_url"] = str(getattr(page, "url", "") or "")
                        pkt.result = {"ok": True, "action": "release", "session_id": sid, "released": True}
                        pkt.done.set()
                        break

                    if action == "inspect":
                        save_shot = bool(cmd.get("save_screenshot", True))
                        snap = _inspect_live_page(page, context, sess.email, save_shot=save_shot)
                        sess.last_url = snap["url"]
                        pkt.result = {"ok": True, "action": "inspect", "session_id": sid, "snapshot": snap}

                    elif action == "click_text":
                        target_text = str(cmd.get("text") or "").strip()
                        exact = bool(cmd.get("exact", False))
                        if not target_text:
                            pkt.result = {"ok": False, "error": "empty_text", "message": "缺少 text 参数"}
                        else:
                            pat = re.compile(rf"^\s*{re.escape(target_text)}\s*$", re.IGNORECASE) if exact else re.compile(re.escape(target_text), re.IGNORECASE)
                            clicked = False
                            for maker in (
                                lambda: page.get_by_role("button", name=pat),
                                lambda: page.get_by_role("link", name=pat),
                                lambda: page.locator("button, a, [role='button'], [role='link'], [data-challengetype], li").filter(has_text=pat),
                            ):
                                group = maker()
                                for idx in range(min(group.count(), 8)):
                                    cand = group.nth(idx)
                                    if cand.is_visible(timeout=200):
                                        _human_click(page, cand)
                                        clicked = True
                                        break
                                if clicked:
                                    break
                            if clicked and wait_ms > 0:
                                _human_pause(wait_ms, wait_ms + 250, page=page)
                            snap = _inspect_live_page(page, context, sess.email, save_shot=True)
                            sess.last_url = snap["url"]
                            pkt.result = {
                                "ok": clicked,
                                "action": "click_text",
                                "session_id": sid,
                                "clicked": clicked,
                                "snapshot": snap,
                            }

                    elif action == "click_selector":
                        sel = str(cmd.get("selector") or "").strip()
                        idx = max(0, int(cmd.get("index") or 0))
                        if not sel:
                            pkt.result = {"ok": False, "error": "empty_selector", "message": "缺少 selector 参数"}
                        else:
                            loc = page.locator(sel).nth(idx)
                            _human_click(page, loc)
                            if wait_ms > 0:
                                _human_pause(wait_ms, wait_ms + 250, page=page)
                            snap = _inspect_live_page(page, context, sess.email, save_shot=True)
                            sess.last_url = snap["url"]
                            pkt.result = {"ok": True, "action": "click_selector", "session_id": sid, "snapshot": snap}

                    elif action == "fill":
                        sel = str(cmd.get("selector") or "").strip()
                        val = str(cmd.get("value") or "")
                        press_enter = bool(cmd.get("press_enter", False))
                        if not sel:
                            pkt.result = {"ok": False, "error": "empty_selector", "message": "缺少 selector 参数"}
                        else:
                            loc = page.locator(sel).first
                            _human_type(page, loc, val)
                            if press_enter:
                                _human_pause(200, 350, page=page)
                                loc.press("Enter", timeout=3000)
                            if wait_ms > 0:
                                _human_pause(wait_ms, wait_ms + 250, page=page)
                            snap = _inspect_live_page(page, context, sess.email, save_shot=True)
                            sess.last_url = snap["url"]
                            pkt.result = {"ok": True, "action": "fill", "session_id": sid, "snapshot": snap}

                    elif action == "press":
                        key_name = str(cmd.get("key") or "Enter").strip()
                        page.keyboard.press(key_name)
                        if wait_ms > 0:
                            _human_pause(wait_ms, wait_ms + 250, page=page)
                        snap = _inspect_live_page(page, context, sess.email, save_shot=True)
                        sess.last_url = snap["url"]
                        pkt.result = {"ok": True, "action": "press", "session_id": sid, "snapshot": snap}

                    elif action == "goto":
                        target_url = str(cmd.get("url") or "").strip()
                        if not target_url.startswith(("https://", "http://")):
                            pkt.result = {"ok": False, "error": "invalid_url", "message": "无效的 url"}
                        else:
                            page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
                            if wait_ms > 0:
                                _human_pause(wait_ms, wait_ms + 250, page=page)
                            snap = _inspect_live_page(page, context, sess.email, save_shot=True)
                            sess.last_url = snap["url"]
                            pkt.result = {"ok": True, "action": "goto", "session_id": sid, "snapshot": snap}

                    elif action == "capture_email_proof":
                        shot, has_email = _capture_email_proof_screenshot(page, sess.email)
                        snap = _inspect_live_page(page, context, sess.email, save_shot=False)
                        sess.last_url = snap["url"]
                        pkt.result = {
                            "ok": True,
                            "action": "capture_email_proof",
                            "session_id": sid,
                            "screenshot_path": shot,
                            "screenshot_has_email": has_email,
                            "snapshot": snap,
                        }

                    elif action == "run_qr_sms_fallback":
                        if sms_provider is None:
                            pkt.result = {"ok": False, "error": "no_sms_provider", "message": "未配置线上接码提供方"}
                        else:
                            max_att = max(1, int(cmd.get("max_attempts") or 5))
                            wait_sec = max(10.0, float(cmd.get("wait_timeout_sec") or 60.0))
                            budget = max(120.0, max_att * (wait_sec + 30.0) + 60.0)
                            fb_status, fb_meta = _try_qr_to_sms_fallback(
                                page,
                                context,
                                sess.email,
                                sms_provider,
                                max_attempts=max_att,
                                sms_wait_timeout_sec=wait_sec,
                                task_deadline=time.monotonic() + budget,
                            )
                            proof_shot = ""
                            has_email = False
                            post_status = ""
                            if fb_status == "progressed":
                                # 等待短信过验后的跳转与常见登录后引导页（如“以后再说 / 跳过 / 我了解”），最多等 20s
                                settle_end = time.monotonic() + 20.0
                                while time.monotonic() < settle_end:
                                    _human_pause(800, 1200, page=page)
                                    post_kind, _ = _classify_page(page, context, sess.email)
                                    if _is_logged_in(page, context, sess.email) or _is_osid_logged_in(page, context, sess.email):
                                        proof_shot, has_email = _capture_email_proof_screenshot(page, sess.email)
                                        post_status = "verified"
                                        if callable(on_sms_complete):
                                            on_sms_complete(
                                                {
                                                    "ok": True,
                                                    "status": "verified",
                                                    **fb_meta,
                                                    "screenshot_path": proof_shot,
                                                    "screenshot_has_email": has_email,
                                                }
                                            )
                                        break
                                    if post_kind == "account_disabled":
                                        _wait_screenshot_ready(page, "account_disabled")
                                        _human_pause(350, 550, page=page)
                                        has_email = _is_email_visually_shown(page, sess.email)
                                        proof_shot = _save_screenshot(page, sess.email, "qr_sms_verified_disabled")
                                        post_status = "verified_disabled"
                                        if callable(on_sms_complete):
                                            on_sms_complete(
                                                {
                                                    "ok": True,
                                                    "status": "verified_disabled",
                                                    **fb_meta,
                                                    "screenshot_path": proof_shot,
                                                    "screenshot_has_email": has_email,
                                                }
                                            )
                                        break
                                    if post_kind == "interstitial_dismiss":
                                        btn = _visible_button(page, _DISMISS_RE)
                                        if btn is not None:
                                            _safe_click(page, btn, desc="live_hold_dismiss")
                                            continue
                                    if post_kind == "interstitial_speedbump":
                                        btn = _visible_button(page, _SPEEDBUMP_RE)
                                        if btn is not None:
                                            _safe_click(page, btn, desc="live_hold_speedbump")
                                            continue
                                    if post_kind not in ("loading", "other_challenge"):
                                        break
                            snap = _inspect_live_page(page, context, sess.email, save_shot=True)
                            sess.last_url = snap["url"]
                            pkt.result = {
                                "ok": fb_status == "progressed",
                                "action": "run_qr_sms_fallback",
                                "session_id": sid,
                                "fallback_status": fb_status,
                                "post_status": post_status,
                                "fallback_meta": fb_meta,
                                "proof_screenshot_path": proof_shot,
                                "proof_has_email": has_email,
                                "snapshot": snap,
                            }

                    else:
                        pkt.result = {"ok": False, "error": "unknown_action", "message": f"不支持的操作: {action}"}
                except Exception as exc:
                    logger.exception("[LiveQrHold] 执行指令 %s 失败: %s", action, exc)
                    pkt.result = {
                        "ok": False,
                        "action": action,
                        "session_id": sid,
                        "error": type(exc).__name__,
                        "message": str(exc),
                    }
                finally:
                    pkt.done.set()
        finally:
            with self._lock:
                sess.released = True
                self._sessions.pop(sid, None)
            logger.info(
                "[LIVE TAKEOVER RELEASED] session=%s | email=%s | reason=%s",
                sid,
                sess.email,
                final_summary["released_reason"],
            )

        return final_summary
