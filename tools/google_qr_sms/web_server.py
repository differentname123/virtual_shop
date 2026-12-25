"""Minimal standalone Web service for the two-step US Google login & short-link SMS flow.

Physical isolation (alongside ``google_login`` :8088 and ``google_checkin`` :8089):
- Independent port: ``127.0.0.1:8090``
- Independent SQLite ledger & key prefix: ``logs/google_qr_sms_audit.db`` (``GQ-``)
- Independent browser profile dir: ``W:\\temp\\google_qr_sms_accounts``
- Independent tunnel config: ``tools/google_qr_sms/tunnel/frpc.toml``

High cohesion / low coupling:
- Step 1 (English US Google login): reuses ``tools.google_login.web_server.create_app`` and
  ``LoginTaskManager`` verbatim, injecting only a 6-line English login URL runner.
- Step 2 (Short-link parse + TextVerified SMS send): thin routes delegating exclusively to
  ``extractor.extract_sms``, ``parser.classify_sms_target``, and ``textverified_sender.TextVerifiedSender``.
"""

from __future__ import annotations

import asyncio
import atexit
import os
from pathlib import Path
import sys
import threading
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

if __name__ == "__main__":
    os.environ.setdefault("GOOGLE_LOGIN_LOG_NAME", "google_qr_sms")
    os.environ.setdefault("GOOGLE_LOGIN_SCREENSHOT_DIR_NAME", "google_qr_sms_screenshots")

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel
import uvicorn

from tools.google_login.key_store import KeyRejectedError
from tools.google_login.login import (
    DEFAULT_MAX_TASK_DURATION_SEC,
    login_google_account,
)
from tools.google_login.proxy_manager import (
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
from tools.google_qr_sms.extractor import ExtractResult, SmsExtractionError, extract_sms
from tools.google_qr_sms.key_store import (
    DEFAULT_QR_SMS_PROFILE_BASE_DIR,
    DEFAULT_US_PROXY_URL,
    QrSmsKeyStore,
    qr_sms_audit_logger,
)
from tools.google_qr_sms.parser import classify_sms_target
from tools.google_qr_sms.profile_sms import (
    ProfileSmsResult,
    fetch_and_parse_from_profile_async,
)
from tools.google_qr_sms.textverified_sender import (
    SmsDispatchResult,
    TextVerifiedError,
    TextVerifiedSender,
    load_textverified_config,
)

# ==============================================================================
# 常用独立服务配置（直接修改此处即可）
# ==============================================================================
# 实证铁律：登录入口必须带 hl=en-US + 美区代理，确保后续二维码下发美区号码而非比利时 +32
EN_GOOGLE_LOGIN_URL = (
    "https://accounts.google.com/ServiceLogin"
    "?hl=en-US&continue=https%3A%2F%2Fmyaccount.google.com%2Fpersonal-info"
)

PROFILE_BASE_DIR = DEFAULT_QR_SMS_PROFILE_BASE_DIR
PROXY: Optional[str] = DEFAULT_US_PROXY_URL  # 固定美区代理端口（如 http://127.0.0.1:7891）
HOST = "127.0.0.1"
PORT = 8090

MAX_CONCURRENT_BROWSERS = 4
MAX_QUEUED_TASKS = 10
BACKGROUND_HEADLESS = True
MAX_TASK_DURATION_SEC = DEFAULT_MAX_TASK_DURATION_SEC
INTERACTION_TIMEOUT_SEC = 300.0
HEARTBEAT_TIMEOUT_SEC = 45.0

# Fail-Closed：默认优先复用 TextVerified 已有活跃 1 天卡，不自动扣 $2.00 买新卡；
# 明天充完值确认全流程跑通、想无人值守自动买卡时，再将此项改为 True
AUTO_RENT_NEW_CARD = False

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
PUBLIC_URL = ""  # 配好独立域名后填如 "https://sms.easyeverything.cn"

STATIC_INDEX_PATH = Path(__file__).resolve().parent / "static" / "index.html"


class ParseSmsRequest(BaseModel):
    access_key: str
    short_url: str


class ParseFromProfileRequest(BaseModel):
    access_key: str


class SendSmsRequestModel(BaseModel):
    access_key: str
    short_url: str = ""
    recipient: str = ""
    body: str = ""
    reservation_id: str = ""
    auto_rent: Optional[bool] = None


def english_login_runner(**kwargs: Any) -> Any:
    """Thin adapter that delegates login cleanly to ``google_login`` with English ``hl=en-US`` URL."""
    kwargs.setdefault("login_url", EN_GOOGLE_LOGIN_URL)
    return login_google_account(**kwargs)


def create_qr_sms_task_manager(
    *,
    key_store: Optional[QrSmsKeyStore] = None,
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
    """Build an isolated Step-1 login manager reusing ``LoginTaskManager`` with English login URL."""
    store = key_store or QrSmsKeyStore()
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
        task_runner=task_runner or english_login_runner,
        proxy_health_checker=proxy_health_checker,
    )


def create_qr_sms_app(
    task_manager: Optional[LoginTaskManager] = None,
    *,
    sms_sender: Optional[TextVerifiedSender] = None,
    extractor_fn: Optional[Callable[..., Awaitable[ExtractResult]]] = None,
    profile_fetcher_fn: Optional[Callable[..., Awaitable[ProfileSmsResult]]] = None,
    proxy: Optional[str] = PROXY,
    auto_rent_default: bool = AUTO_RENT_NEW_CARD,
) -> FastAPI:
    holder: Dict[str, Optional[LoginTaskManager]] = {"mgr": task_manager}
    mgr_lock = threading.Lock()
    active_extractor = extractor_fn or extract_sms
    active_profile_fetcher = profile_fetcher_fn or fetch_and_parse_from_profile_async
    active_sender = sms_sender or TextVerifiedSender(load_textverified_config(proxy=proxy))

    def _get_or_create_manager() -> LoginTaskManager:
        if holder["mgr"] is None:
            with mgr_lock:
                if holder["mgr"] is None:
                    holder["mgr"] = create_qr_sms_task_manager(proxy=proxy)
        return holder["mgr"]

    def _get_qr_store() -> QrSmsKeyStore:
        store = _get_or_create_manager().key_store
        if not isinstance(store, QrSmsKeyStore):
            raise HTTPException(status_code=500, detail="当前台账不支持短链发信记录")
        return store

    fastapi_app = create_app(
        task_manager=task_manager,
        task_manager_factory=_get_or_create_manager,
        index_html_path=STATIC_INDEX_PATH,
        app_title="Google 美区登录与短链发信",
        shop_from_prefix="qrsms",
        audit_log=qr_sms_audit_logger,
    )

    @fastapi_app.get("/api/sms/status")
    def sms_status() -> Dict[str, Any]:
        return {
            "sender_configured": active_sender.is_configured,
            "auto_rent_default": bool(auto_rent_default),
            "login_url_locale": "en-US",
        }

    @fastapi_app.post("/api/sms/parse")
    async def parse_short_link(req: ParseSmsRequest, request: Request) -> Dict[str, Any]:
        manager = _get_or_create_manager()
        store = _get_qr_store()
        client_ip = _resolve_client_ip(request)
        manager._check_bad_key_rate(client_ip)

        try:
            key_info = store.check_key_for_sms(req.access_key, require_quota=False, client_ip=client_ip)
        except KeyRejectedError as exc:
            if exc.status_code == 403 and "不存在" in exc.detail:
                manager._record_bad_key_hit(client_ip)
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)
        manager._clear_bad_key_hits(client_ip)

        clean_url = str(req.short_url or "").strip()
        if not clean_url:
            raise HTTPException(status_code=400, detail="请输入 Google 验证短链接（如 g.co/verify/...）")

        try:
            extracted = await active_extractor(clean_url, proxy=proxy)
        except SmsExtractionError as exc:
            store.record_sms_dispatch(
                key_info["access_key"],
                action="parse",
                status="failed",
                short_url=clean_url,
                message=exc.message,
                client_ip=client_ip,
                consume_quota=False,
            )
            status_code = 400 if exc.code in ("invalid_input", "expired") else 502
            raise HTTPException(status_code=status_code, detail=exc.message)

        target = classify_sms_target(extracted.recipient)
        remaining = store.record_sms_dispatch(
            key_info["access_key"],
            action="parse",
            status="ok" if target.textverified_compatible else "rejected",
            short_url=extracted.input_url,
            recipient=extracted.recipient,
            target_kind=target.kind,
            sms_body=extracted.body,
            message=target.hint,
            client_ip=client_ip,
            consume_quota=False,
        )
        return {
            "recipient": extracted.recipient,
            "body": extracted.body,
            "source": extracted.source,
            "final_url": extracted.final_url,
            "target_kind": target.kind,
            "textverified_compatible": target.textverified_compatible,
            "textverified_send_to": target.send_to,
            "target_hint": target.hint,
            "sender_configured": active_sender.is_configured,
            "remaining_sms_sends": remaining,
        }

    @fastapi_app.post("/api/sms/parse_from_profile")
    async def parse_from_logged_in_profile(req: ParseFromProfileRequest, request: Request) -> Dict[str, Any]:
        manager = _get_or_create_manager()
        store = _get_qr_store()
        client_ip = _resolve_client_ip(request)
        manager._check_bad_key_rate(client_ip)

        try:
            key_info = store.check_key_for_sms(req.access_key, require_quota=False, client_ip=client_ip)
        except KeyRejectedError as exc:
            if exc.status_code == 403 and "不存在" in exc.detail:
                manager._record_bad_key_hit(client_ip)
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)
        manager._clear_bad_key_hits(client_ip)

        prof = store.get_latest_profile_dir(key_info["access_key"])
        raw_profile_dir = str(prof.get("profile_dir") or "").strip()
        if not raw_profile_dir:
            raise HTTPException(
                status_code=400,
                detail="该密钥尚未完成第一步登录，暂无已保存的账号目录；请先完成第一步英文登录，或直接粘贴短链接解析。",
            )

        # Fail-Closed boundary: web endpoint only ever touches subdirectories under this service's profile_base_dir.
        base_root = Path(manager.profile_base_dir).resolve()
        profile_path = Path(raw_profile_dir).resolve()
        if profile_path == base_root or not profile_path.is_relative_to(base_root):
            raise HTTPException(status_code=403, detail="账号目录不在当前服务受控目录内，已拒绝访问。")

        res = await active_profile_fetcher(profile_path, proxy=proxy)
        if not res.ok:
            store.record_sms_dispatch(
                key_info["access_key"],
                action="profile_parse",
                status="failed",
                short_url=res.short_url,
                message=res.message,
                client_ip=client_ip,
                consume_quota=False,
            )
            http_status = (
                400
                if res.status in ("invalid_profile", "not_logged_in", "oauth_2fa_required", "oauth_reauth_required", "forbidden")
                else 502
            )
            raise HTTPException(status_code=http_status, detail=res.message)

        log_status = "ok" if (res.status != "sms_ready" or res.textverified_compatible) else "rejected"
        remaining = store.record_sms_dispatch(
            key_info["access_key"],
            action="profile_parse",
            status=log_status,
            short_url=res.short_url,
            recipient=res.recipient,
            target_kind=res.target_kind,
            sms_body=res.body,
            message=res.target_hint or res.message,
            client_ip=client_ip,
            consume_quota=False,
        )
        return {
            "profile_status": res.status,
            "email": res.email or prof.get("email", ""),
            "short_url": res.short_url,
            "recipient": res.recipient,
            "body": res.body,
            "source": res.source,
            "final_url": res.final_url,
            "target_kind": res.target_kind,
            "textverified_compatible": res.textverified_compatible,
            "textverified_send_to": res.send_to,
            "target_hint": res.target_hint,
            "sender_configured": active_sender.is_configured,
            "remaining_sms_sends": remaining,
            "message": res.message,
        }

    @fastapi_app.post("/api/sms/send")
    async def send_verification_sms(req: SendSmsRequestModel, request: Request) -> Dict[str, Any]:
        manager = _get_or_create_manager()
        store = _get_qr_store()
        client_ip = _resolve_client_ip(request)
        manager._check_bad_key_rate(client_ip)

        try:
            key_info = store.check_key_for_sms(req.access_key, require_quota=True, client_ip=client_ip)
        except KeyRejectedError as exc:
            if exc.status_code == 403 and "不存在" in exc.detail:
                manager._record_bad_key_hit(client_ip)
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)
        manager._clear_bad_key_hits(client_ip)

        recipient = str(req.recipient or "").strip()
        body = str(req.body or "").strip()
        short_url = str(req.short_url or "").strip()
        source = "pre_parsed"

        # Support BOTH one-shot short_url (parses once) and pre-parsed (recipient, body) so users
        # who previewed first do not re-open the short link and invalidate the previous code.
        if not (recipient and body):
            if not short_url:
                raise HTTPException(status_code=400, detail="请提供验证短链接，或先解析得到目标号码与正文")
            try:
                extracted = await active_extractor(short_url, proxy=proxy)
            except SmsExtractionError as exc:
                store.record_sms_dispatch(
                    key_info["access_key"],
                    action="send",
                    status="failed",
                    short_url=short_url,
                    message=exc.message,
                    client_ip=client_ip,
                    consume_quota=False,
                )
                status_code = 400 if exc.code in ("invalid_input", "expired") else 502
                raise HTTPException(status_code=status_code, detail=exc.message)
            recipient = extracted.recipient
            body = extracted.body
            short_url = extracted.input_url
            source = extracted.source

        target = classify_sms_target(recipient)
        if not target.textverified_compatible:
            store.record_sms_dispatch(
                key_info["access_key"],
                action="send",
                status="rejected",
                short_url=short_url,
                recipient=recipient,
                target_kind=target.kind,
                sms_body=body,
                message=target.hint,
                client_ip=client_ip,
                consume_quota=False,
            )
            raise HTTPException(status_code=400, detail=target.hint)

        use_auto_rent = auto_rent_default if req.auto_rent is None else bool(req.auto_rent)
        try:
            dispatch: SmsDispatchResult = await asyncio.to_thread(
                active_sender.send_sms,
                recipient,
                body,
                reservation_id=req.reservation_id.strip() or None,
                auto_rent=use_auto_rent,
            )
        except TextVerifiedError as exc:
            store.record_sms_dispatch(
                key_info["access_key"],
                action="send",
                status="failed",
                short_url=short_url,
                recipient=recipient,
                target_kind=target.kind,
                sms_body=body,
                message=exc.message,
                client_ip=client_ip,
                consume_quota=False,
            )
            http_status = 503 if exc.code in ("not_configured", "network_error", "rate_limited") else 400
            raise HTTPException(status_code=http_status, detail=exc.message)

        remaining = store.record_sms_dispatch(
            key_info["access_key"],
            action="send",
            status="ok",
            short_url=short_url,
            recipient=dispatch.recipient_raw,
            target_kind=dispatch.target_kind,
            sms_body=dispatch.body,
            reservation_id=dispatch.reservation_id,
            message="短信已提交 TextVerified 发送",
            client_ip=client_ip,
            consume_quota=True,
        )
        return {
            "ok": True,
            "source": source,
            "recipient": dispatch.recipient_raw,
            "send_to": dispatch.send_to,
            "body": dispatch.body,
            "reservation_id": dispatch.reservation_id,
            "sender_number": dispatch.sender_number,
            "rented_new": dispatch.rented_new,
            "remaining_sms_sends": remaining,
            "message": "验证短信已提交发送，请保持原二维码页面打开等待自动通过",
        }

    return fastapi_app


app = create_qr_sms_app()


if __name__ == "__main__":
    store = QrSmsKeyStore()
    usable_cnt = store.count_usable_keys()
    print(f"[google_qr_sms] 当前可用密钥数 (GQ-): {usable_cnt}")
    if usable_cnt == 0:
        print("[提示] 暂无可用密钥，请运行: python tools/google_qr_sms/key_store.py --generate 10")

    tv_cfg = load_textverified_config(proxy=PROXY)
    print(
        f"[google_qr_sms] TextVerified 发信状态: "
        f"{'已配置 (' + tv_cfg.api_username + ')' if tv_cfg.is_configured else '未配置（可先用登录和短链解析；配置 config.local.json 后即可发短信）'}"
    )
    print(f"[google_qr_sms] 登录入口: {EN_GOOGLE_LOGIN_URL}")

    if PROXY is not None:
        print(f"[Proxy] 使用代理: {PROXY or '直连'}")
        conflict_tip = get_windows_system_proxy_conflict(PROXY)
        if conflict_tip:
            print(f"[Proxy/提示] {conflict_tip}")
        ok, ms, err = probe_proxy_connectivity(PROXY, timeout_sec=6.0)
        print(
            f"[Proxy] 代理自检通过 (Google {ms}ms)"
            if ok
            else f"[Proxy/警告] 代理暂未连通 ({err})"
        )

    mgr = create_qr_sms_task_manager(
        key_store=store,
        proxy=PROXY,
        proxy_health_checker=make_cached_proxy_checker(PROXY),
    )
    run_app = create_qr_sms_app(mgr, sms_sender=TextVerifiedSender(tv_cfg), proxy=PROXY)

    tunnel = TunnelSupervisor(
        exe_path=FRPC_EXE_PATH,
        config_path=FRPC_CONFIG_PATH,
        public_url=PUBLIC_URL,
    )
    if AUTO_START_TUNNEL and tunnel.start():
        print(f"[Tunnel] 已拉起独立 frpc 穿透 -> {PUBLIC_URL or '已连接'}")
        atexit.register(tunnel.stop)

    display_host = "127.0.0.1" if HOST in ("0.0.0.0", "::", "") else HOST
    print(f"[google_qr_sms] 本机页面: http://{display_host}:{PORT}")
    for lan_ip in get_lan_ipv4_addresses():
        print(f"[google_qr_sms] 局域网地址: http://{lan_ip}:{PORT}")

    try:
        uvicorn.run(run_app, host=HOST, port=PORT, workers=1)
    finally:
        tunnel.stop()
