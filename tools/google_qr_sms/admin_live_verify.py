# -*- coding: utf-8 -*-
"""
仅限本机管理台 (`127.0.0.1:8090`) 的手动实时验证画布模块 (`tools/google_qr_sms/admin_live_verify.py`)。

极简职责与高内聚边界：
- 仅服务管理员本人处理需人工介入的订单（如人脸自拍一验）；严禁暴露在公网 `:8089`；
- 全局单槽位（同时只开 1 个会话），严格 10 分钟硬上限，停机或关闭时在 `finally` 中确定性释放浏览器与目录锁；
- 复用 `antigravity_verify_link` 既有 RT 刷新、Cloud Code 探测、OAuth 2FA 自动填码与带邮箱成功截证（零重复造轮子）；
- 全权透传管理员鼠标点击、滚轮与文字/按键操作，后台持续轮询页面与接口状态：
  - 抵达 `auth_success_gemini` 且接口复核可用 -> 自动展开右上角拍含邮箱图，存证据相册并自动附带客户图/标通过；
  - 抵达 `auth_success_gemini` 但接口仍提示需二验扫码 -> 存一验通过图，并自动解锁 `skipped_face` 交回后台香港低成本队列；
  - 抵达账号停用页 / 验证报错页 / 超时关闭 -> 自动截证存入证据相册并写后台备注，全程无需人工手动截图上传。
"""
from __future__ import annotations

import base64
from datetime import datetime
from pathlib import Path
import queue
import re
import secrets
import threading
import time
from typing import Any, Callable, Dict, Optional

from core.paths import DEFAULT_LOG_DIR
from tools.antigravity_verify_link import (
    _OAUTH_APPROVE_SELECTORS,
    AntigravityOAuthSession,
    _classify_auth_gate_url,
    _classify_desktop_iap_error,
    _has_reusable_totp_secret,
    _is_account_disabled_page,
    _is_verified_success_url,
    _try_click_totp_on_selection_page,
    _try_click_try_another_way,
    _try_open_success_account_popup_and_capture,
    _try_submit_totp_on_page,
    _url_path,
    check_cloudcode_status_by_access_token,
    refresh_antigravity_access_token,
)
from tools.google_login.key_store import TZ_CN
from tools.google_login.login import _open_safe_chrome
from tools.google_qr_sms.key_store import (
    DEFAULT_PROXY_URL,
    CheckinKeyStore,
    checkin_audit_logger,
)
from tools.google_qr_sms.profile_sms import validate_profile_dir

MAX_LIVE_VERIFY_DURATION_SEC = 600.0  # 10 分钟硬上限（防止忘记关闭导致长期占用浏览器与目录锁）
LIVE_VIEWPORT_W = 1280
LIVE_VIEWPORT_H = 820
_FRAME_INTERVAL_SEC = 0.45
_DETECT_INTERVAL_SEC = 1.2
_SHORT_URL_RE = re.compile(r"(?:https?://)?g\.co/verify/[A-Za-z0-9_-]{4,64}", re.IGNORECASE)
DEFAULT_LIVE_SHOT_DIR = DEFAULT_LOG_DIR / "antigravity_verify_screenshots"


def _click_first_visible(page: Any, selectors: tuple[str, ...]) -> bool:
    for sel in selectors:
        try:
            loc = page.locator(sel)
            if loc.count() > 0 and loc.first.is_visible():
                loc.first.click(timeout=3000)
                return True
        except Exception:
            continue
    return False


def _sync_page_viewport(page: Any) -> tuple[int, int]:
    """读取页面当前真实像素视口，确保鼠标点击坐标与实时截图 1:1 精准对齐。"""
    try:
        dims = page.evaluate("() => [window.innerWidth || 0, window.innerHeight || 0]")
        if isinstance(dims, (list, tuple)) and len(dims) == 2:
            w, h = int(dims[0] or 0), int(dims[1] or 0)
            if w >= 320 and h >= 240:
                return w, h
    except Exception:
        pass
    return LIVE_VIEWPORT_W, LIVE_VIEWPORT_H


def _extract_short_url(text: str) -> str:
    m = _SHORT_URL_RE.search(str(text or ""))
    if not m:
        return ""
    raw = m.group(0)
    return raw if raw.lower().startswith("http") else f"https://{raw}"


def _cn_ts() -> str:
    return datetime.now(tz=TZ_CN).strftime("%m-%d %H:%M")


class AdminLiveVerifyManager:
    """单槽位本机管理员实时验证会话管理器（线程安全、资源确定性释放）。"""

    def __init__(
        self,
        store: CheckinKeyStore,
        *,
        proxy: Optional[str] = DEFAULT_PROXY_URL,
        max_duration_sec: float = MAX_LIVE_VERIFY_DURATION_SEC,
        screenshot_dir: Optional[Path] = None,
        worker_fn: Optional[Callable[["AdminLiveVerifyManager", Dict[str, Any]], None]] = None,
    ) -> None:
        self.store = store
        self.proxy = str(proxy).strip() if proxy is not None else ""
        self.max_duration_sec = max(30.0, float(max_duration_sec))
        self.screenshot_dir = Path(screenshot_dir) if screenshot_dir is not None else DEFAULT_LIVE_SHOT_DIR
        self._worker_fn = worker_fn
        self._lock = threading.Lock()
        self._action_q: "queue.Queue[Dict[str, Any]]" = queue.Queue(maxsize=64)
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None
        self._state: Dict[str, Any] = self._idle_state()

    def _idle_state(self) -> Dict[str, Any]:
        return {
            "active": False,
            "session_id": "",
            "access_key": "",
            "email": "",
            "status": "idle",
            "outcome": "",
            "message": "",
            "url": "",
            "short_url": "",
            "deadline_mono": 0.0,
            "viewport_w": LIVE_VIEWPORT_W,
            "viewport_h": LIVE_VIEWPORT_H,
            "frame_seq": 0,
            "frame_b64": "",
            "captured_count": 0,
            "auto_approved": False,
            "unlocked_for_auto_qr": False,
        }

    def _update_state(self, **updates: Any) -> None:
        with self._lock:
            self._state.update(updates)

    def get_state(self) -> Dict[str, Any]:
        with self._lock:
            snap = dict(self._state)
        deadline = float(snap.pop("deadline_mono", 0.0) or 0.0)
        rem = max(0, int(round(deadline - time.monotonic()))) if (snap.get("active") and deadline > 0.0) else 0
        snap["remaining_sec"] = rem
        return snap

    def start_session(self, access_key: str) -> Dict[str, Any]:
        clean_key = str(access_key or "").strip()
        if not clean_key:
            raise ValueError("缺少访问密钥")

        orders = self.store.list_admin_orders(limit=300)
        order = next((o for o in orders if str(o.get("access_key") or "").strip() == clean_key), None)
        if order is None:
            raw_key = self.store.inspect_key(clean_key)
            if raw_key is None:
                raise LookupError(f"未找到订单：{clean_key}")
            from tools.google_login.login import get_account_profile_dir

            em_fallback = str(raw_key.get("bound_email") or "").strip()
            order = {
                "access_key": clean_key,
                "bound_email": em_fallback,
                "profile_dir": get_account_profile_dir(em_fallback, profile_base_dir=self.store.profile_base_dir) if em_fallback else "",
                "totp_secret": "",
            }

        email = str(order.get("bound_email") or "").strip()
        profile_dir = str(order.get("profile_dir") or "").strip()
        valid_dir, bad_reason = validate_profile_dir(profile_dir)
        if valid_dir is None:
            raise ValueError(f"本地登录目录不可用：{bad_reason}")

        rt = self.store.get_antigravity_rt(clean_key)
        password = str(order.get("password") or "").strip()
        totp = str(order.get("totp_secret") or "").strip()

        with self._lock:
            if self._state.get("active") and self._worker_thread is not None and self._worker_thread.is_alive():
                cur_em = self._state.get("email") or self._state.get("access_key")
                raise RuntimeError(f"当前已有正在进行的验证画面（{cur_em}），请先关闭后再打开新账号")
            session_id = f"lv_{secrets.token_hex(6)}"
            self._stop_event = threading.Event()
            self._action_q = queue.Queue(maxsize=64)
            deadline_mono = time.monotonic() + self.max_duration_sec
            self._state = {
                **self._idle_state(),
                "active": True,
                "session_id": session_id,
                "access_key": clean_key,
                "email": email,
                "status": "starting",
                "message": "正在检测账号验证入口并启动实时画面...",
                "deadline_mono": deadline_mono,
            }
            ctx = {
                "session_id": session_id,
                "access_key": clean_key,
                "email": email,
                "profile_dir": str(valid_dir),
                "refresh_token": rt,
                "password": password,
                "totp_secret": totp,
                "deadline_mono": deadline_mono,
            }
            target = self._worker_fn or self._run_session_worker
            th = threading.Thread(target=target, args=(self, ctx) if self._worker_fn else (ctx,), name=f"admin-live-{session_id}", daemon=True)
            self._worker_thread = th
            th.start()

        checkin_audit_logger.info(f"[AdminLiveVerify/启动] key={clean_key} | email={email} | session={session_id}")
        return self.get_state()

    def push_action(self, action: Dict[str, Any]) -> Dict[str, Any]:
        act_type = str(action.get("type") or "").strip().lower()
        if act_type == "stop":
            self._stop_event.set()
            try:
                self._action_q.put_nowait({"type": "stop"})
            except queue.Full:
                pass
            return {"ok": True, "accepted": "stop"}

        with self._lock:
            is_active = bool(self._state.get("active"))
            cur_vw = int(self._state.get("viewport_w") or LIVE_VIEWPORT_W)
            cur_vh = int(self._state.get("viewport_h") or LIVE_VIEWPORT_H)
        if not is_active:
            raise RuntimeError("当前没有运行中的验证画面")

        if act_type not in ("click", "wheel", "type", "key", "reload", "back", "capture"):
            raise ValueError(f"不支持的操作类型：{act_type}")

        payload: Dict[str, Any] = {"type": act_type}
        if act_type == "click":
            x = max(0, min(cur_vw - 1, int(float(action.get("x") or 0))))
            y = max(0, min(cur_vh - 1, int(float(action.get("y") or 0))))
            payload["x"], payload["y"] = x, y
        elif act_type == "wheel":
            payload["dy"] = max(-1200, min(1200, int(float(action.get("dy") or 0))))
        elif act_type == "type":
            payload["text"] = str(action.get("text") or "")[:200]
        elif act_type == "key":
            payload["key"] = str(action.get("key") or "Enter")[:32]

        try:
            self._action_q.put_nowait(payload)
        except queue.Full:
            pass
        return {"ok": True, "accepted": act_type}

    def shutdown(self, wait_sec: float = 4.0) -> None:
        self._stop_event.set()
        try:
            self._action_q.put_nowait({"type": "stop"})
        except queue.Full:
            pass
        th = self._worker_thread
        if th is not None and th.is_alive():
            th.join(timeout=max(0.5, float(wait_sec)))

    def _save_evidence_png(self, access_key: str, stage: str, label: str, png_bytes: bytes) -> bool:
        if not png_bytes:
            return False
        res = self.store.append_evidence_screenshot(access_key, stage=stage, label=label, image_bytes=png_bytes)
        if res is not None:
            with self._lock:
                self._state["captured_count"] = int(self._state.get("captured_count") or 0) + 1
            return True
        return False

    def _recheck_cloudcode_by_rt(self, active_rt: str, access_token_hint: str) -> tuple[str, str, str, str]:
        """用 RT 刷新最新 token 并查 Cloud Code 状态；返回 `(api_state, validation_url, detail, effective_rt)`。"""
        eff_rt = str(active_rt or "").strip()
        tok = str(access_token_hint or "").strip()
        if eff_rt:
            try:
                tok, new_rt = refresh_antigravity_access_token(eff_rt, self.proxy or None)
                if new_rt:
                    eff_rt = new_rt
            except Exception as exc:
                return "error", "", f"{type(exc).__name__}: {exc}", eff_rt
        if not tok:
            return "error", "", "缺少有效 access_token", eff_rt
        try:
            st, vurl, dtl = check_cloudcode_status_by_access_token(tok, self.proxy or None)
            return st, vurl, dtl, eff_rt
        except Exception as exc:
            return "error", "", f"{type(exc).__name__}: {exc}", eff_rt

    def _run_session_worker(self, ctx_info: Dict[str, Any]) -> None:
        access_key = ctx_info["access_key"]
        email = ctx_info["email"]
        profile_dir = Path(ctx_info["profile_dir"])
        active_rt = str(ctx_info.get("refresh_token") or "").strip()
        password = str(ctx_info.get("password") or "").strip()
        totp_secret = str(ctx_info.get("totp_secret") or "").strip()
        deadline_mono = float(ctx_info["deadline_mono"])
        label = email or profile_dir.name
        start_mono = time.monotonic()

        active_access_token = ""
        validation_url = ""
        outcome_recorded = False
        error_shot_taken_for_url = ""
        oauth_sess: Optional[AntigravityOAuthSession] = None

        try:
            # 1. 有 RT 时先纯接口 1 秒直查（无需先启动浏览器）
            if active_rt and not self._stop_event.is_set():
                self._update_state(message="正在用已存长期凭证（RT）查询验证入口链接...")
                try:
                    active_access_token, eff_rt = refresh_antigravity_access_token(active_rt, self.proxy or None)
                    if eff_rt and eff_rt != active_rt:
                        active_rt = eff_rt
                        self.store.save_antigravity_rt(access_key, active_rt)
                    api_state, vurl, detail = check_cloudcode_status_by_access_token(active_access_token, self.proxy or None)
                    if api_state == "ok":
                        ts = _cn_ts()
                        self.store.record_manual_live_verify_outcome(
                            access_key,
                            note_line=f"[手动过验 {ts}] 打开前接口实测账号已无需验证（正常可用）。",
                        )
                        self._update_state(
                            active=False,
                            status="done",
                            outcome="already_ok",
                            message="接口实测该账号当前已无需验证（正常可用），未开启浏览器。",
                        )
                        return
                    if api_state == "forbidden":
                        ts = _cn_ts()
                        self.store.record_manual_live_verify_outcome(
                            access_key,
                            note_line=f"[手动过验 {ts}] 打开前接口返回账号受限/无权：{str(detail or '')[:120]}",
                        )
                        self._update_state(
                            active=False,
                            status="done",
                            outcome="forbidden",
                            message=f"接口返回该账号受限/无有效许可：{str(detail or '')[:120]}",
                        )
                        return
                    if api_state == "validation_required" and vurl:
                        validation_url = vurl
                except Exception as exc:
                    checkin_audit_logger.warning(f"[AdminLiveVerify/RT初检回退OAuth] key={access_key} | {exc}")
                    active_access_token = ""

            if self._stop_event.is_set():
                self._update_state(active=False, status="done", outcome="closed", message="已取消启动。")
                return

            # 2. 复用 login.py 的 Patchright 隐身正版 Chrome（单一真源，避免 Google 报「此浏览器或应用可能不安全」）
            self._update_state(message="正在获取目录锁并启动隐身浏览器...")
            with _open_safe_chrome(
                str(profile_dir),
                self.proxy or None,
                headless=True,
                lock_timeout_sec=10.0,
            ) as (_browser_ctx, page):
                if True:
                    try:
                        phase = "verify"
                        if validation_url:
                            self._update_state(message="正在打开谷歌验证页面...")
                            page.goto(validation_url, wait_until="domcontentloaded", timeout=45000)
                            page.wait_for_timeout(600)
                            vw, vh = _sync_page_viewport(page)
                            self._update_state(
                                status="streaming",
                                viewport_w=vw,
                                viewport_h=vh,
                                message="验证画面已就绪：直接点击下方画面操作（如点击手机自拍 -> 手机扫码完成自拍），系统会自动检测结果并留证。",
                            )
                        else:
                            # RT 缺失或已失效时，直接在实时画布里打开授权页：第 1 秒就能看见真实画面，
                            # 系统自动协助续登/填密/填 2FA/点继续，管理员也可随时接手点击，绝不黑屏干等。
                            phase = "oauth"
                            oauth_sess = AntigravityOAuthSession(email=email, force_consent=True)
                            oauth_sess.__enter__()

                            def _intercept_cb(route: Any) -> None:
                                if oauth_sess is not None and oauth_sess.record_callback_url(route.request.url):
                                    route.fulfill(
                                        status=200,
                                        content_type="text/html; charset=utf-8",
                                        body="<html><body>OK</body></html>",
                                    )
                                    return
                                route.continue_()

                            page.route(oauth_sess.callback_url_pattern, _intercept_cb)
                            self._update_state(message="已存 RT 缺失或已失效，正在实时画面中重新授权（请留意下方画面）...")
                            page.goto(oauth_sess.auth_url, wait_until="domcontentloaded", timeout=45000)
                            page.wait_for_timeout(600)
                            vw, vh = _sync_page_viewport(page)
                            self._update_state(
                                status="streaming",
                                viewport_w=vw,
                                viewport_h=vh,
                                message="已存 RT 已失效，正在实时画面中自动重新授权（如遇重登/验证您也可直接点击下方画面操作，完成后自动进入验证页）。",
                            )

                        last_frame_at = 0.0
                        last_detect_at = 0.0
                        last_oauth_assist_at = 0.0
                        oauth_confirm_clicked = False
                        oauth_pwd_submitted = False
                        oauth_try_another_clicked = False
                        oauth_sel_totp_clicked = False
                        oauth_totp_attempts = 0
                        oauth_last_gate_hint = ""
                        force_frame = True

                        while not self._stop_event.is_set() and time.monotonic() < deadline_mono:
                            if page.is_closed():
                                break

                            # 3a. 消费并执行全部待处理管理员操作
                            did_action = False
                            while True:
                                try:
                                    act = self._action_q.get_nowait()
                                except queue.Empty:
                                    break
                                atype = act.get("type")
                                if atype == "stop":
                                    self._stop_event.set()
                                    break
                                did_action = True
                                try:
                                    if atype == "click":
                                        page.mouse.click(int(act["x"]), int(act["y"]))
                                    elif atype == "wheel":
                                        page.mouse.wheel(0, int(act["dy"]))
                                    elif atype == "type":
                                        page.keyboard.type(str(act.get("text") or ""), delay=15)
                                    elif atype == "key":
                                        page.keyboard.press(str(act.get("key") or "Enter"))
                                    elif atype == "reload":
                                        page.reload(wait_until="domcontentloaded", timeout=15000)
                                    elif atype == "back":
                                        page.go_back(wait_until="domcontentloaded", timeout=15000)
                                    elif atype == "capture":
                                        png_b = page.screenshot(type="png", timeout=8000)
                                        if self._save_evidence_png(access_key, "manual_capture", "手动过验截图", png_b):
                                            self._update_state(message="✅ 已手动截取当前画面并存入证据相册。")
                                except Exception as act_exc:
                                    checkin_audit_logger.warning(f"[AdminLiveVerify/操作异常] {atype}: {act_exc}")

                            if self._stop_event.is_set():
                                break
                            if did_action:
                                page.wait_for_timeout(180)
                                force_frame = True

                            now_m = time.monotonic()
                            cur_url = str(page.url or "")

                            # 3b. 定时推送实时画面与短链提取
                            if force_frame or (now_m - last_frame_at) >= _FRAME_INTERVAL_SEC:
                                force_frame = False
                                last_frame_at = now_m
                                try:
                                    jpg_b = page.screenshot(type="jpeg", quality=72, timeout=3000)
                                    b64 = base64.b64encode(jpg_b).decode("ascii")
                                except Exception:
                                    b64 = ""
                                short_u = ""
                                try:
                                    body_txt_quick = page.inner_text("body")
                                    short_u = _extract_short_url(body_txt_quick)
                                except Exception:
                                    body_txt_quick = ""
                                vw, vh = _sync_page_viewport(page)
                                with self._lock:
                                    if b64:
                                        self._state["frame_b64"] = b64
                                        self._state["frame_seq"] = int(self._state.get("frame_seq") or 0) + 1
                                    self._state["viewport_w"] = vw
                                    self._state["viewport_h"] = vh
                                    self._state["url"] = cur_url
                                    self._state["short_url"] = short_u

                            # 3c-OAuth. 若当前仍在画布内补授权，持续自动协助并监听回调完成
                            if phase == "oauth" and oauth_sess is not None:
                                oauth_sess.record_callback_url(cur_url)
                                if oauth_sess.is_done():
                                    self._update_state(message="重新授权已完成，正在换取新 RT 并查询验证入口...")
                                    tok = oauth_sess.exchange_tokens(proxy=self.proxy or None)
                                    active_access_token = str(tok.get("access_token") or "").strip()
                                    new_rt = str(tok.get("refresh_token") or "").strip()
                                    if new_rt:
                                        active_rt = new_rt
                                        self.store.save_antigravity_rt(access_key, active_rt)
                                    api_state, vurl, detail = check_cloudcode_status_by_access_token(
                                        active_access_token, self.proxy or None
                                    )
                                    ts = _cn_ts()
                                    if api_state == "ok":
                                        self.store.record_manual_live_verify_outcome(
                                            access_key,
                                            note_line=f"[手动过验 {ts}] 画布内重授完成后接口实测已无需验证（正常可用）。",
                                        )
                                        outcome_recorded = True
                                        self._update_state(
                                            active=False,
                                            status="done",
                                            outcome="already_ok",
                                            message="✅ 重新授权完成，接口实测该账号当前已无需验证（正常可用）。",
                                        )
                                        return
                                    if api_state == "forbidden":
                                        self.store.record_manual_live_verify_outcome(
                                            access_key,
                                            note_line=f"[手动过验 {ts}] 画布内重授后接口返回账号受限/无权：{str(detail or '')[:120]}",
                                        )
                                        outcome_recorded = True
                                        self._update_state(
                                            active=False,
                                            status="done",
                                            outcome="forbidden",
                                            message=f"接口返回该账号受限/无有效许可：{str(detail or '')[:120]}",
                                        )
                                        return
                                    if api_state == "validation_required" and vurl:
                                        validation_url = vurl
                                        phase = "verify"
                                        self._update_state(message="重新授权成功！正在自动打开谷歌验证页面...")
                                        page.goto(validation_url, wait_until="domcontentloaded", timeout=45000)
                                        page.wait_for_timeout(600)
                                        force_frame = True
                                        self._update_state(
                                            message="验证画面已就绪：直接点击下方画面操作（如点击手机自拍 -> 手机扫码完成自拍），系统会自动检测结果并留证。",
                                        )
                                        continue
                                    raise RuntimeError(f"重新授权后未能获取验证入口链接（{api_state}: {detail}）")

                                # 温和自动推进（节流 1.5s，每步仅自动尝试有限次，避免与管理员手动操作抢焦）
                                if (now_m - last_oauth_assist_at) >= 1.5:
                                    last_oauth_assist_at = now_m
                                    low_u = cur_url.lower()
                                    cur_p = _url_path(cur_url)
                                    if "oauthchooseaccount" in low_u or "accountchooser" in low_u:
                                        clicked_acc = False
                                        if email:
                                            clicked_acc = _click_first_visible(page, (f'[data-identifier="{email}"]',))
                                        if not clicked_acc:
                                            clicked_acc = _click_first_visible(page, ("[data-identifier]",))
                                        if clicked_acc:
                                            force_frame = True
                                    elif "/confirmidentifier" in cur_p and not oauth_confirm_clicked:
                                        if _click_first_visible(
                                            page,
                                            ("#identifierNext button", "#identifierNext", 'button:has-text("下一步")', 'button:has-text("Next")'),
                                        ):
                                            oauth_confirm_clicked = True
                                            force_frame = True
                                    elif "/challenge/pwd" in cur_p and password and not oauth_pwd_submitted:
                                        try:
                                            pw_loc = page.locator('input[type="password"]:visible')
                                            if pw_loc.count() > 0:
                                                pw_loc.first.fill(password)
                                                page.wait_for_timeout(200)
                                                if not _click_first_visible(
                                                    page,
                                                    ("#passwordNext button", "#passwordNext", 'button:has-text("下一步")', 'button:has-text("Next")'),
                                                ):
                                                    pw_loc.first.press("Enter")
                                                oauth_pwd_submitted = True
                                                force_frame = True
                                                self._update_state(message="已自动填入订单密码继续登录，请观察下方实时画面...")
                                        except Exception:
                                            pass
                                    elif (
                                        "accounts.google.com/signin/oauth" in low_u
                                        or "accounts.google.com/o/oauth2" in low_u
                                    ):
                                        if _click_first_visible(page, _OAUTH_APPROVE_SELECTORS):
                                            force_frame = True
                                    else:
                                        gate = _classify_auth_gate_url(cur_url)
                                        if gate is not None:
                                            gate_kind, gate_hint = gate
                                            if (
                                                gate_kind in ("dp", "2fa_other", "reauth_other")
                                                and "/challenge/selection" not in cur_p
                                                and _has_reusable_totp_secret(totp_secret)
                                                and not oauth_try_another_clicked
                                            ):
                                                oauth_try_another_clicked = True
                                                if _try_click_try_another_way(page, from_path=cur_p):
                                                    force_frame = True
                                            elif (
                                                gate_kind == "2fa_other"
                                                and "/challenge/selection" in cur_p
                                                and _has_reusable_totp_secret(totp_secret)
                                                and not oauth_sel_totp_clicked
                                            ):
                                                oauth_sel_totp_clicked = True
                                                if _try_click_totp_on_selection_page(page):
                                                    force_frame = True
                                            elif (
                                                gate_kind == "totp"
                                                and _has_reusable_totp_secret(totp_secret)
                                                and oauth_totp_attempts < 2
                                            ):
                                                oauth_totp_attempts += 1
                                                self._update_state(message=f"正在自动填入订单 2FA 验证码（第 {oauth_totp_attempts}/2 次）...")
                                                _try_submit_totp_on_page(page, totp_secret)
                                                force_frame = True
                                            else:
                                                if gate_hint != oauth_last_gate_hint:
                                                    oauth_last_gate_hint = gate_hint
                                                    self._update_state(
                                                        message=f"重授遇到「{gate_hint}」，请直接查看下方实时画面操作，或点击「手动截证 / 关闭会话」。"
                                                    )

                                page.wait_for_timeout(120)
                                continue

                            # 3c. 定时检测通过 / 停用 / 报错终态
                            if (now_m - last_detect_at) >= _DETECT_INTERVAL_SEC:
                                last_detect_at = now_m
                                if _is_verified_success_url(cur_url):
                                    self._update_state(
                                        status="verifying",
                                        message="检测到页面已跳转「身份验证成功」，正在复核账号状态并自动保存带邮箱截图...",
                                    )
                                    page.wait_for_timeout(1500)
                                    st, _v2, _d2, active_rt = self._recheck_cloudcode_by_rt(active_rt, active_access_token)
                                    if st == "validation_required":
                                        # 兼容 Google 成功页到 Cloud Code 几秒传播延迟，4s 后复核一次确认真值
                                        page.wait_for_timeout(4000)
                                        st, _v2, _d2, active_rt = self._recheck_cloudcode_by_rt(active_rt, active_access_token)

                                    ts = _cn_ts()
                                    if st == "ok":
                                        shot_path, has_email = _try_open_success_account_popup_and_capture(
                                            page,
                                            label=label,
                                            expected_email=email,
                                            screenshot_dir=self.screenshot_dir,
                                            start_mono=start_mono,
                                        )
                                        png_bytes = Path(shot_path).read_bytes() if (shot_path and Path(shot_path).is_file()) else b""
                                        if not png_bytes:
                                            try:
                                                png_bytes = page.screenshot(type="png", timeout=8000)
                                            except Exception:
                                                png_bytes = b""
                                        ev_label = "手动过验通过(含邮箱)" if has_email else "手动过验通过"
                                        self._save_evidence_png(access_key, "manual_verify_ok", ev_label, png_bytes)
                                        note_line = (
                                            f"[手动过验 {ts}] ✅ 已通过实时画面完成过验并经接口复核可用"
                                            + ("（已自动附带含邮箱成功截图并更新为「验证已通过」）。" if has_email else "（已保存成功截图到证据相册，未确认露出邮箱，请核对后手动设图/标通过）。")
                                        )
                                        self.store.record_manual_live_verify_outcome(
                                            access_key,
                                            note_line=note_line,
                                            proof_image_bytes=png_bytes if has_email else None,
                                            auto_approve=bool(has_email and png_bytes),
                                        )
                                        outcome_recorded = True
                                        self._update_state(
                                            active=False,
                                            status="done",
                                            outcome="verified_ok",
                                            auto_approved=bool(has_email and png_bytes),
                                            message=(
                                                "✅ 验证已彻底通过并复核可用！已自动保存含邮箱凭证图并更新为「验证已通过」。"
                                                if has_email
                                                else "✅ 验证已彻底通过并复核可用！已将成功截图存入证据相册（未确认露出邮箱，请核对后手动设为客户图）。"
                                            ),
                                        )
                                        return

                                    if st == "validation_required":
                                        try:
                                            png_bytes = page.screenshot(type="png", timeout=8000)
                                        except Exception:
                                            png_bytes = b""
                                        self._save_evidence_png(access_key, "manual_step1_ok", "人脸一验通过·待二验扫码", png_bytes)
                                        note_line = (
                                            f"[手动过验 {ts}] ✅ 人脸一验已通过，接口复核仍需二验扫码；"
                                            "已自动保存一验截图并解锁交由后台香港低成本通道继续过二验。"
                                        )
                                        self.store.record_manual_live_verify_outcome(
                                            access_key,
                                            note_line=note_line,
                                            unlock_for_auto_qr=True,
                                        )
                                        outcome_recorded = True
                                        self._update_state(
                                            active=False,
                                            status="done",
                                            outcome="step1_passed_need_qr",
                                            unlocked_for_auto_qr=True,
                                            message="✅ 一验已通过！检测到还需二验扫码，已自动保存截图并放回后台香港通道队列（约 60 秒内自动过二验并结单）。",
                                        )
                                        return

                                    # 接口暂未确认（波动等）：保守保存截图到相册，不盲目标通过
                                    try:
                                        png_bytes = page.screenshot(type="png", timeout=8000)
                                    except Exception:
                                        png_bytes = b""
                                    self._save_evidence_png(access_key, "manual_verify_ok", "手动过验成功页(待复核)", png_bytes)
                                    self.store.record_manual_live_verify_outcome(
                                        access_key,
                                        note_line=f"[手动过验 {ts}] 已跳转成功页并保存截图，但接口复核暂返回 {st}，请人工确认状态。",
                                    )
                                    outcome_recorded = True
                                    self._update_state(
                                        active=False,
                                        status="done",
                                        outcome="verified_unconfirmed",
                                        message=f"已跳转成功页并截图存入证据相册，但接口复核暂未确认（{st}），请人工核实状态。",
                                    )
                                    return

                                try:
                                    body_txt = page.inner_text("body")
                                except Exception:
                                    body_txt = ""

                                if _is_account_disabled_page(cur_url, body_txt):
                                    ts = _cn_ts()
                                    try:
                                        png_bytes = page.screenshot(type="png", timeout=8000)
                                    except Exception:
                                        png_bytes = b""
                                    self._save_evidence_png(access_key, "manual_verify_disabled", "手动过验·账号已停用", png_bytes)
                                    self.store.record_manual_live_verify_outcome(
                                        access_key,
                                        note_line=f"[手动过验 {ts}] 实时画面检测到账号已停用/锁定，已自动保存证据截图。",
                                    )
                                    outcome_recorded = True
                                    self._update_state(
                                        active=False,
                                        status="done",
                                        outcome="disabled",
                                        message="检测到账号已停用/锁定，已自动截图存入证据相册并结束会话。",
                                    )
                                    return

                                iap_err = _classify_desktop_iap_error(cur_url, body_txt)
                                if iap_err is not None and cur_url != error_shot_taken_for_url:
                                    page.wait_for_timeout(800)
                                    error_shot_taken_for_url = cur_url
                                    ts = _cn_ts()
                                    try:
                                        png_bytes = page.screenshot(type="png", timeout=8000)
                                    except Exception:
                                        png_bytes = b""
                                    self._save_evidence_png(access_key, "manual_verify_error", "手动过验·验证报错页", png_bytes)
                                    self.store.record_manual_live_verify_outcome(
                                        access_key,
                                        note_line=f"[手动过验 {ts}] 实时画面遇到验证报错页（{iap_err[0]}），已自动保存现场截图。",
                                    )
                                    self._update_state(
                                        message="⚠️ 检测到验证报错页，已自动截图保存到证据相册（可点「后退」重试或直接点「关闭会话」）。",
                                    )

                            page.wait_for_timeout(120)

                        # 4. 超时或手动关闭：如本轮尚未留证，顺手拍 1 张收尾现场图
                        timed_out = (not self._stop_event.is_set()) and time.monotonic() >= deadline_mono
                        if not outcome_recorded and page is not None and not page.is_closed():
                            try:
                                final_png = page.screenshot(type="png", timeout=5000)
                                self._save_evidence_png(
                                    access_key,
                                    "manual_verify_closed",
                                    "手动过验超时现场" if timed_out else "手动过验结束现场",
                                    final_png,
                                )
                            except Exception:
                                pass
                        self._update_state(
                            active=False,
                            status="done",
                            outcome="timeout" if timed_out else "closed",
                            message=(
                                "⏱ 已达 10 分钟最长时限并自动关闭释放浏览器（已保留现场截图）。"
                                if timed_out
                                else "已关闭实时验证会话并释放浏览器。"
                            ),
                        )
                    finally:
                        if oauth_sess is not None:
                            try:
                                oauth_sess.__exit__(None, None, None)
                            except Exception:
                                pass
        except Exception as exc:
            checkin_audit_logger.warning(f"[AdminLiveVerify/异常] key={access_key} | {type(exc).__name__}: {exc}")
            self._update_state(
                active=False,
                status="error",
                outcome="error",
                message=f"实时验证画面异常中止：{exc}",
            )
        finally:
            with self._lock:
                if self._state.get("active"):
                    self._state["active"] = False
                    if self._state.get("status") in ("starting", "streaming", "verifying"):
                        self._state["status"] = "done"
            checkin_audit_logger.info(
                f"[AdminLiveVerify/结束] key={access_key} | outcome={self._state.get('outcome') or '-'}"
            )
