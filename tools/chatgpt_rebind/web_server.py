# -*- coding: utf-8 -*-
"""ChatGPT 邮箱自助换绑轻量 FastAPI HTTP 入口（单一职责）。

只负责：
- 暴露极简任务接口（提交换绑 / 查进度 / 补填 2FA / 提交新邮箱验证码 / 取消）；
- 轻量单 IP 滑动窗口防恶意刷爆限流 + 保护 `/api/health` 经营统计仅本机可见；
- 托管极简单页前端 `static/index.html`；
- 在启停生命周期中确定性释放线程池资源。
"""

from __future__ import annotations

from collections import deque
from contextlib import asynccontextmanager
import copy
from datetime import datetime, timedelta, timezone
import logging
from logging.handlers import RotatingFileHandler
import math
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Deque, Dict, Optional, Tuple

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field
import uvicorn

from core.paths import DEFAULT_LOG_DIR
from tools.google_login.totp import extract_direct_totp_code, get_totp_code

from .config import RebindConfig, load_config
from .models import (
    ERR_ACCOUNT_NOT_FOUND,
    ERR_ACCOUNT_UNAVAILABLE,
    ERR_CANCELLED,
    ERR_EMAIL_CODE_FAILED,
    ERR_EMAIL_CODE_TIMEOUT,
    ERR_EMAIL_EDIT_UNAVAILABLE,
    ERR_INVALID_INPUT,
    ERR_NEW_EMAIL_REJECTED,
    ERR_OLD_EMAIL_LOCKED,
    ERR_RATE_LIMITED,
    ERR_UPSTREAM_RATE_LIMITED,
    ERR_VERIFY_UNCERTAIN,
    ERR_WRONG_2FA,
    ERR_WRONG_PASSWORD,
    KEY_STATUS_ACTIVE,
    KEY_STATUS_COMPLETED,
    KEY_STATUS_VOIDED,
    RebindServiceError,
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_VERIFYING_2FA,
    STATUS_VERIFYING_EMAIL_CODE,
    STATUS_WAITING_2FA,
    STATUS_WAITING_EMAIL_CODE,
    TaskView,
)
from .service import ExecutorFn, RebindService
from .store import KeyRecord, RebindStore

logger = logging.getLogger("chatgpt_rebind.web")
TOOL_DIR = Path(__file__).resolve().parent
STATIC_INDEX = TOOL_DIR / "static" / "index.html"
STATIC_ADMIN = TOOL_DIR / "static" / "admin.html"
TZ_CN = timezone(timedelta(hours=8))
TUNNEL_DIR = TOOL_DIR / "tunnel"
_FRPC_BIN_NAME = "frpc.exe" if sys.platform == "win32" else "frpc"
_LOCAL_FRPC_EXE = TUNNEL_DIR / _FRPC_BIN_NAME
_SHARED_FRPC_EXE = TOOL_DIR.parent / "google_login" / "tunnel" / _FRPC_BIN_NAME
DEFAULT_FRPC_EXE = _LOCAL_FRPC_EXE if _LOCAL_FRPC_EXE.is_file() else _SHARED_FRPC_EXE
DEFAULT_FRPC_CONFIG = TUNNEL_DIR / "frpc.toml"

# 单 IP 滑动窗口防刷保护（与 google_qr_sms 保持一致；去掉会导致公网单 IP 几秒打满 8 个槽位或暴力遍历接口）
IP_RATE_LIMIT_WINDOW_SEC = 60.0
IP_WRITE_LIMIT_PER_MIN = 30
IP_GENERAL_LIMIT_PER_MIN = 180
IP_RATE_LIMIT_MAX_KEYS = 2000


class CreateRebindTaskBody(BaseModel):
    # 由 service 层先核验卡密再做字段校验，确保真实已购卡密预检填错也能留档并给出售后引导
    access_key: str = Field(default="", max_length=64)
    old_email: str = Field(default="", max_length=160)
    password: str = Field(default="", max_length=256)
    # 放宽长度上限至 512，兼容粘贴完整 otpauth:// 导出串后由服务层统一抽取校验
    totp_secret: str = Field(default="", max_length=512)
    new_email: str = Field(default="", max_length=160)
    contact_qq: str = Field(default="", max_length=32)


class SubmitEmailCodeBody(BaseModel):
    code: str = Field(..., min_length=1, max_length=16)


class SubmitTotpBody(BaseModel):
    totp_secret: str = Field(..., min_length=1, max_length=512)


class SubmitContactQqBody(BaseModel):
    contact_qq: str = Field(..., min_length=1, max_length=32)


class SubmitKeyContactQqBody(BaseModel):
    access_key: str = Field(default="", max_length=64)
    contact_qq: str = Field(default="", max_length=32)


class AdminNoteBody(BaseModel):
    note: str = Field(default="", max_length=500)


class AdminVoidBody(BaseModel):
    reason: str = Field(default="售后退款作废", max_length=120)
    note: str = Field(default="", max_length=500)


class AdminQuickVoidBody(BaseModel):
    access_key: str = Field(default="", max_length=64)
    reason: str = Field(default="售后退款作废", max_length=120)
    note: str = Field(default="", max_length=500)


class _IpRateLimiter:
    """线程安全、内存有界的单 IP 滑动窗口限流器（按写请求与读请求分桶）。"""

    def __init__(
        self,
        *,
        window_sec: float = IP_RATE_LIMIT_WINDOW_SEC,
        write_limit: int = IP_WRITE_LIMIT_PER_MIN,
        general_limit: int = IP_GENERAL_LIMIT_PER_MIN,
        max_keys: int = IP_RATE_LIMIT_MAX_KEYS,
    ) -> None:
        self.window_sec = max(1.0, float(window_sec))
        self.write_limit = max(1, int(write_limit))
        self.general_limit = max(1, int(general_limit))
        self.max_keys = max(64, int(max_keys))
        self._lock = threading.Lock()
        self._hits: Dict[Tuple[str, str], Deque[float]] = {}

    def allow(self, client_ip: str, *, is_write: bool) -> Tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self.window_sec
        bucket = "write" if is_write else "general"
        limit = self.write_limit if is_write else self.general_limit
        key = (bucket, str(client_ip or "unknown"))

        with self._lock:
            q = self._hits.get(key)
            if q is not None:
                while q and q[0] <= cutoff:
                    q.popleft()
                if not q:
                    self._hits.pop(key, None)
                    q = None

            if q is not None and len(q) >= limit:
                retry_after = max(1, int(math.ceil(q[0] + self.window_sec - now)))
                return False, retry_after

            if q is None:
                if len(self._hits) >= self.max_keys:
                    stale = [k for k, dq in self._hits.items() if not dq or dq[-1] <= cutoff]
                    for k in stale:
                        self._hits.pop(k, None)
                    while len(self._hits) >= self.max_keys:
                        oldest = min(self._hits, key=lambda k: self._hits[k][-1] if self._hits[k] else 0.0)
                        self._hits.pop(oldest, None)
                q = deque()
                self._hits[key] = q
            q.append(now)
            return True, 0


def _client_ip(request: Request) -> str:
    forwarded = str(request.headers.get("x-forwarded-for") or "").strip()
    if forwarded:
        return forwarded.split(",")[0].strip()
    real_ip = str(request.headers.get("x-real-ip") or "").strip()
    if real_ip:
        return real_ip
    return request.client.host if request.client else "unknown"


def _is_direct_local_request(request: Request) -> bool:
    """仅当直连本机回环且未经过公网反代透传头时，才视为本机管理员探测。"""
    if request.headers.get("x-forwarded-for") or request.headers.get("x-real-ip"):
        return False
    host = request.client.host if request.client else ""
    return host in ("127.0.0.1", "::1", "localhost", "testclient")


def configure_logging() -> None:
    """配置本机运维日志：统一输出到 stdout（PyCharm 正常白字）并写有界滚动文件，完整记录便于排查。"""
    root_logger = logging.getLogger("chatgpt_rebind")
    if root_logger.handlers:
        return
    root_logger.setLevel(logging.INFO)
    root_logger.propagate = False
    fmt = logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S")

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    root_logger.addHandler(console)

    try:
        DEFAULT_LOG_DIR.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(
            DEFAULT_LOG_DIR / "chatgpt_rebind.log",
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        fh.setFormatter(fmt)
        root_logger.addHandler(fh)
    except OSError:
        pass


def _build_stdout_uvicorn_log_config() -> dict[str, Any]:
    """将 uvicorn 自身日志统一导向 stdout 且附带日期时间，避免 PyCharm 控制台出现误导性红字。"""
    cfg = copy.deepcopy(uvicorn.config.LOGGING_CONFIG)
    for fmt_key in ("default", "access"):
        fmt = cfg.get("formatters", {}).get(fmt_key)
        if isinstance(fmt, dict):
            fmt["fmt"] = "%(asctime)s %(message)s"
            fmt["datefmt"] = "%Y-%m-%d %H:%M:%S"
            fmt["use_colors"] = False
    for h_key in ("default", "access"):
        handler = cfg.get("handlers", {}).get(h_key)
        if isinstance(handler, dict):
            handler["stream"] = "ext://sys.stdout"
    return cfg


# 对外黑盒化错误白名单（Fail-Closed：严禁向前端或抓包方透出浏览器、代理、Cloudflare、页面状态名等内部实现细节）
_DEFAULT_PUBLIC_FAILURE_MSG = "当前通道繁忙或连接超时，本次未完成换绑（卡密未消耗），请稍后重试或联系售后协助。"
_PUBLIC_FAILURE_MESSAGES: Dict[str, str] = {
    ERR_ACCOUNT_NOT_FOUND: "原账号邮箱未在 OpenAI 注册，请核对是否拼写有误（卡密未消耗）。",
    ERR_WRONG_PASSWORD: "原账号密码不正确，请核对后重新提交（卡密未消耗）。",
    ERR_WRONG_2FA: "2FA 原始密钥未能通过验证，请核对 16~32 位固定密钥后重试（卡密未消耗）。",
    ERR_ACCOUNT_UNAVAILABLE: "该账号当前状态受限或已停用，无法完成换绑（卡密未消耗）。",
    ERR_EMAIL_EDIT_UNAVAILABLE: "该账号类型暂不支持自助更换邮箱（如企业/团队工作区或纯第三方快捷登录号，卡密未消耗）。",
    ERR_NEW_EMAIL_REJECTED: "目标新邮箱已被使用或暂不可用，请更换从未注册过 OpenAI 的全新邮箱重试（卡密未消耗）。",
    ERR_UPSTREAM_RATE_LIMITED: "当前发送验证码过于频繁，请等待 1～2 分钟后再试（卡密未消耗）。",
    ERR_OLD_EMAIL_LOCKED: "该账号当前触发官方安全限制，暂无法直接跳过原邮箱验证，请联系售后核实处理（卡密未消耗）。",
    ERR_EMAIL_CODE_TIMEOUT: "等待填写新邮箱验证码超时，本次卡密未消耗，请重新提交。",
    ERR_EMAIL_CODE_FAILED: "新邮箱验证码未通过校验，请核对邮箱后重新提交（卡密未消耗）。",
    ERR_VERIFY_UNCERTAIN: "验证码已提交，但最后确认时遇到网络波动，您的邮箱可能已换绑成功（本次暂未消耗卡密）。请先用新邮箱尝试登录核对，如有疑问请直接联系下方售后 QQ，我们会第一时间为您确认处理。",
}

_PUBLIC_ACTIVE_MESSAGES: Dict[str, str] = {
    STATUS_QUEUED: "已进入处理队列，请保持在此页面…",
    STATUS_RUNNING: "正在为你处理换绑请求，请保持在此页面…",
    STATUS_VERIFYING_2FA: "正在核验 2FA 原始密钥，请保持在此页面…",
    STATUS_VERIFYING_EMAIL_CODE: "正在确认验证码并完成换绑，请稍候…",
    STATUS_WAITING_2FA: "该账号开启了 2FA，请填写 16~32 位原始固定密钥（勿填 6 位临时动态码）。",
    STATUS_WAITING_EMAIL_CODE: "验证码已发往你的新邮箱，请查收并填入 6 位数字验证码。",
    STATUS_CANCELLED: "本次任务已取消（卡密未消耗）。",
}


def _sanitize_public_totp_prompt(raw_err: str) -> str:
    text = str(raw_err or "")
    if any(k in text for k in ("无效", "错误", "未通过", "不通过", "不正确", "失败", "重填")):
        return "刚才提交的 2FA 密钥未能通过验证，请核对后重新填写 16~32 位原始固定密钥（勿填 6 位临时码）。"
    return "该账号开启了 2FA，请补充 16~32 位原始固定密钥（勿填 6 位临时动态码）。"


def _serialize_public_task(view: TaskView) -> dict[str, Any]:
    """对外任务视图黑盒脱敏单一出口：绝不透出内部 stage、error_code 或自动化执行过程文案。"""
    status = view.status
    if status == STATUS_COMPLETED:
        public_msg = f"换绑已完成，新的登录邮箱为 {view.new_email}。"
    elif status == STATUS_FAILED:
        public_msg = _PUBLIC_FAILURE_MESSAGES.get(view.error_code, _DEFAULT_PUBLIC_FAILURE_MSG)
    else:
        public_msg = _PUBLIC_ACTIVE_MESSAGES.get(status, "正在为你处理换绑请求，请保持在此页面…")

    return {
        "task_id": view.task_id,
        "status": status,
        "message": public_msg,
        "old_email_masked": view.old_email_masked,
        "new_email": view.new_email,
        "totp_error": _sanitize_public_totp_prompt(view.totp_error) if status == STATUS_WAITING_2FA else "",
        "totp_expires_at": view.totp_expires_at if status == STATUS_WAITING_2FA else 0.0,
        "code_error": (
            "验证码不正确或已过期，请核对后重新填写。"
            if (status == STATUS_WAITING_EMAIL_CODE and view.code_error)
            else ""
        ),
        "code_expires_at": view.code_expires_at if status == STATUS_WAITING_EMAIL_CODE else 0.0,
        "key_consumed": bool(view.key_consumed),
        "created_at": view.created_at,
        "updated_at": view.updated_at,
    }


def create_app(
    config: Optional[RebindConfig] = None,
    *,
    store: Optional[RebindStore] = None,
    executor_fn: Optional[ExecutorFn] = None,
    write_rate_limit: int = IP_WRITE_LIMIT_PER_MIN,
    general_rate_limit: int = IP_GENERAL_LIMIT_PER_MIN,
) -> FastAPI:
    cfg = config or load_config()
    db = store or RebindStore(cfg.db_path)
    service = RebindService(cfg, db, executor_fn=executor_fn)
    rate_limiter = _IpRateLimiter(
        write_limit=write_rate_limit,
        general_limit=general_rate_limit,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            service.close()

    app = FastAPI(title=cfg.site_title, lifespan=lifespan)
    app.state.config = cfg
    app.state.store = db
    app.state.service = service

    @app.middleware("http")
    async def _rate_limit_middleware(request: Request, call_next):
        if request.url.path.startswith("/api/"):
            is_write = request.method.upper() in ("POST", "PUT", "PATCH", "DELETE")
            ip = _client_ip(request)
            allowed, retry_after = rate_limiter.allow(ip, is_write=is_write)
            if not allowed:
                return JSONResponse(
                    status_code=429,
                    headers={"Retry-After": str(retry_after)},
                    content={
                        "ok": False,
                        "error_code": ERR_RATE_LIMITED,
                        "message": f"请求过于频繁，请 {retry_after} 秒后再试",
                    },
                )
        return await call_next(request)

    @app.exception_handler(RebindServiceError)
    async def _handle_service_error(_req: Request, exc: RebindServiceError) -> JSONResponse:
        body: dict[str, Any] = {"ok": False, "error_code": exc.code, "message": exc.message}
        # 仅当卡密已核验为真实存在时附带售后 QQ 与留 QQ 许可；伪造卡密或未填卡密严格零引流
        if exc.key_verified and cfg.support_qq:
            body["support_qq"] = cfg.support_qq
            body["allow_contact_qq"] = True
        return JSONResponse(status_code=exc.http_status, content=body)

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(_req: Request, _exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "error_code": ERR_INVALID_INPUT,
                "message": "提交参数格式有误或缺少必填项，请核对后重新提交",
            },
        )

    def _task_response(view: TaskView) -> dict[str, Any]:
        # 仅在有效卡密已验证且进入需要协助或交付终态时下发售后 QQ；初始页、伪造卡密及处理中均严格零引流
        resp: dict[str, Any] = {"ok": True, "task": _serialize_public_task(view)}
        if cfg.support_qq and view.status in (STATUS_COMPLETED, STATUS_FAILED, STATUS_CANCELLED, STATUS_WAITING_2FA):
            resp["support_qq"] = cfg.support_qq
        return resp

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(str(STATIC_INDEX))

    @app.get("/api/config")
    async def public_config() -> dict[str, Any]:
        # 未验证卡密前绝不下发售后 QQ，防止首页被识别为站外引流
        return {
            "ok": True,
            "site_title": cfg.site_title,
            "email_code_timeout_sec": int(cfg.email_code_timeout_sec),
        }

    @app.get("/api/health")
    async def health(request: Request) -> dict[str, Any]:
        # 防止公网暴露内部通过率与风控统计：公网只返回最小存活信号，本机直连返回完整统计
        if not _is_direct_local_request(request):
            return {"ok": True}
        return {
            "ok": True,
            "proxy_configured": bool(cfg.resolve_proxy()),
            "headless": cfg.headless,
            "stats": db.summarize_runs(limit=100),
        }

    @app.post("/api/tasks")
    async def create_task(body: CreateRebindTaskBody, request: Request) -> dict[str, Any]:
        view = service.create_task(
            access_key=body.access_key,
            old_email=body.old_email,
            password=body.password,
            totp_secret=body.totp_secret,
            new_email=body.new_email,
            contact_qq=body.contact_qq,
            client_ip=_client_ip(request),
        )
        return _task_response(view)

    @app.get("/api/tasks/{task_id}")
    async def get_task(task_id: str) -> dict[str, Any]:
        view = service.get_task(task_id)
        return _task_response(view)

    @app.post("/api/tasks/{task_id}/totp")
    async def submit_totp(task_id: str, body: SubmitTotpBody) -> dict[str, Any]:
        view = service.submit_totp(task_id, body.totp_secret)
        return _task_response(view)

    @app.post("/api/tasks/{task_id}/email-code")
    async def submit_email_code(task_id: str, body: SubmitEmailCodeBody) -> dict[str, Any]:
        view = service.submit_email_code(task_id, body.code)
        return _task_response(view)

    @app.post("/api/tasks/{task_id}/cancel")
    async def cancel_task(task_id: str) -> dict[str, Any]:
        view = service.cancel_task(task_id)
        return _task_response(view)

    @app.post("/api/tasks/{task_id}/contact-qq")
    async def submit_contact_qq(task_id: str, body: SubmitContactQqBody) -> dict[str, Any]:
        view = service.submit_contact_qq(task_id, body.contact_qq)
        return _task_response(view)

    @app.post("/api/keys/contact-qq")
    async def submit_key_contact_qq(body: SubmitKeyContactQqBody, request: Request) -> dict[str, Any]:
        saved_qq = service.submit_contact_qq_by_key(
            body.access_key,
            body.contact_qq,
            client_ip=_client_ip(request),
        )
        return {"ok": True, "contact_qq": saved_qq}

    return app


def _fmt_cn_ts(ts: int) -> str:
    if not ts or ts <= 0:
        return ""
    return datetime.fromtimestamp(int(ts), tz=TZ_CN).strftime("%Y-%m-%d %H:%M:%S")


def _compute_live_totp(raw_secret: str, now_ts: float) -> tuple[str, int]:
    """仅对有效的 Base32 固定密钥计算实时 6 位动态码（若为 6 位数字或非法字符串则返回空）。"""
    text = str(raw_secret or "").strip()
    if not text or extract_direct_totp_code(text):
        return "", 0
    try:
        code = get_totp_code(text, min_remaining_sec=0.0, now_ts=now_ts)
        rem = max(1, int(30 - (now_ts % 30)))
        return code, rem
    except Exception:
        return "", 0


def _resolve_safe_screenshot(raw_path: str, screenshot_root: Path) -> Optional[Path]:
    """防止路径穿越：仅允许访问本模块截图目录内真实存在的图片文件。"""
    text = str(raw_path or "").strip()
    if not text:
        return None
    try:
        target = Path(text).resolve()
        root = screenshot_root.resolve()
        target.relative_to(root)
    except Exception:
        return None
    if not target.is_file():
        return None
    return target


def _serialize_admin_record(
    rec: KeyRecord,
    live_view: Optional[TaskView],
    *,
    store: RebindStore,
    screenshot_root: Path,
    now_ts: float,
) -> dict[str, Any]:
    is_untouched_stock = (
        rec.status == "unused"
        and not rec.old_email
        and not rec.new_email
        and not rec.totp_secret
        and not rec.contact_qq
        and not rec.last_stage
        and not rec.last_error_code
        and not rec.last_error
        and rec.attempt_count == 0
    )
    if rec.status == KEY_STATUS_COMPLETED:
        display_status, display_tone = "已成功", "ok"
    elif rec.status == KEY_STATUS_VOIDED:
        display_status, display_tone = "已作废", "muted"
    elif live_view is not None:
        if live_view.status == STATUS_WAITING_2FA:
            display_status, display_tone = "等补 2FA", "warn"
        elif live_view.status == STATUS_WAITING_EMAIL_CODE:
            display_status, display_tone = "等新邮箱码", "warn"
        elif live_view.status == STATUS_QUEUED:
            display_status, display_tone = "排队中", "running"
        else:
            display_status, display_tone = "处理中", "running"
    elif rec.status == KEY_STATUS_ACTIVE:
        display_status, display_tone = "处理中", "running"
    elif is_untouched_stock:
        display_status, display_tone = "未使用库存", "muted"
    elif rec.last_stage == "precheck":
        display_status, display_tone = "未接入受阻", "warn"
    elif rec.last_error_code == ERR_VERIFY_UNCERTAIN:
        display_status, display_tone = "待核实", "warn"
    elif rec.last_error_code == ERR_CANCELLED or rec.last_stage == "cancelled":
        display_status, display_tone = "已取消", "muted"
    else:
        display_status, display_tone = "失败", "err"

    totp_code, totp_rem = _compute_live_totp(rec.totp_secret, now_ts)
    shot_file = _resolve_safe_screenshot(rec.last_screenshot_path, screenshot_root)
    evidence_items = store.list_evidence(rec)
    pdir = str(rec.profile_dir or "").strip()
    pdir_exists = bool(pdir and Path(pdir).is_dir())

    return {
        "code": rec.code,
        "status": rec.status,
        "display_status": display_status,
        "display_tone": display_tone,
        "is_live": live_view is not None,
        "live_status": live_view.status if live_view is not None else "",
        "old_email": rec.old_email,
        "password": rec.password,
        "totp_secret": rec.totp_secret,
        "totp_code": totp_code,
        "totp_remaining_sec": totp_rem,
        "new_email": rec.new_email,
        "completed_new_email": rec.completed_new_email,
        "contact_qq": rec.contact_qq,
        "attempt_count": rec.attempt_count,
        "max_attempts": rec.max_attempts,
        "last_stage": rec.last_stage,
        "last_error_code": rec.last_error_code,
        "last_error": rec.last_error,
        "cloudflare_hit": bool(rec.cloudflare_hit),
        "reauth_triggered": bool(rec.reauth_triggered),
        "profile_dir": pdir,
        "profile_dir_exists": pdir_exists,
        "has_screenshot": shot_file is not None,
        "evidence_gallery": evidence_items,
        "evidence_count": len(evidence_items),
        "client_ip": rec.client_ip,
        "note": rec.note,
        "created_at": rec.created_at,
        "updated_at": rec.updated_at,
        "completed_at": rec.completed_at,
        "updated_at_text": _fmt_cn_ts(rec.updated_at),
        "completed_at_text": _fmt_cn_ts(rec.completed_at),
    }


def create_admin_app(
    config: Optional[RebindConfig] = None,
    *,
    store: Optional[RebindStore] = None,
    service: Optional[RebindService] = None,
    allow_testclient: bool = False,
) -> FastAPI:
    """仅本机 127.0.0.1 可访问的极简状态管理台（与公网 8092 物理隔离，拒绝任何反代转发头）。"""
    cfg = config or load_config()
    db = store or RebindStore(cfg.db_path)
    screenshot_root = Path(cfg.screenshot_dir)
    admin_app = FastAPI(title="ChatGPT 邮箱换绑 · 本机状态管理台", docs_url=None, redoc_url=None)
    allowed_peers = {"127.0.0.1", "::1"} | ({"testclient"} if allow_testclient else set())

    @admin_app.middleware("http")
    async def _localhost_only_middleware(request: Request, call_next):
        peer = request.client.host if request.client else ""
        has_proxy_hdr = any(
            request.headers.get(h)
            for h in ("x-forwarded-for", "x-real-ip", "cf-connecting-ip", "forwarded")
        )
        if peer not in allowed_peers or has_proxy_hdr:
            return JSONResponse(status_code=403, content={"ok": False, "message": "仅允许本机直连访问"})
        return await call_next(request)

    @admin_app.get("/")
    async def admin_index() -> FileResponse:
        if not STATIC_ADMIN.is_file():
            raise HTTPException(status_code=500, detail="本机状态管理页文件缺失")
        return FileResponse(str(STATIC_ADMIN), headers={"Cache-Control": "no-store"})

    @admin_app.get("/api/admin/records")
    async def admin_records(category: str = "unsuccessful", limit: int = 200) -> JSONResponse:
        rows, counts = db.list_engaged_keys(category=category, limit=limit)
        live_map = service.get_active_sessions_by_key() if service is not None else {}
        now_ts = time.time()
        items = [
            _serialize_admin_record(
                rec,
                live_map.get(rec.code),
                store=db,
                screenshot_root=screenshot_root,
                now_ts=now_ts,
            )
            for rec in rows
        ]
        return JSONResponse(
            content={"ok": True, "counts": counts, "records": items},
            headers={"Cache-Control": "no-store"},
        )

    @admin_app.get("/api/admin/keys/inspect")
    async def admin_inspect_key(access_key: str = "") -> JSONResponse:
        clean_key = str(access_key or "").strip()
        if not clean_key:
            raise HTTPException(status_code=400, detail="请输入要查询的卡密")
        rec = db.get_key(clean_key)
        if rec is None:
            raise HTTPException(status_code=404, detail=f"未找到卡密：{clean_key}")
        live_map = service.get_active_sessions_by_key() if service is not None else {}
        return JSONResponse(
            content={
                "ok": True,
                "key": _serialize_admin_record(
                    rec,
                    live_map.get(rec.code),
                    store=db,
                    screenshot_root=screenshot_root,
                    now_ts=time.time(),
                ),
            },
            headers={"Cache-Control": "no-store"},
        )

    @admin_app.post("/api/admin/keys/void")
    async def admin_quick_void_key(body: AdminQuickVoidBody) -> JSONResponse:
        clean_key = str(body.access_key or "").strip()
        if not clean_key:
            raise HTTPException(status_code=400, detail="请输入要注销的卡密")
        before = db.get_key(clean_key)
        if before is None:
            raise HTTPException(status_code=404, detail=f"未找到卡密：{clean_key}")
        if before.status == KEY_STATUS_COMPLETED:
            raise HTTPException(status_code=409, detail="该卡密已完成换绑核销，无法作废")
        already_voided = before.status == KEY_STATUS_VOIDED
        reason_text = str(body.reason or "").strip()[:120] or "售后退款作废"
        note_text = str(body.note or "").strip()[:500]
        db.void_key(clean_key, reason=reason_text, note=note_text)
        after = db.get_key(clean_key) or before
        live_map = service.get_active_sessions_by_key() if service is not None else {}
        return JSONResponse(
            content={
                "ok": True,
                "already_voided": already_voided,
                "key": _serialize_admin_record(
                    after,
                    live_map.get(after.code),
                    store=db,
                    screenshot_root=screenshot_root,
                    now_ts=time.time(),
                ),
            },
            headers={"Cache-Control": "no-store"},
        )

    @admin_app.get("/api/admin/records/{code}/evidence/{item_id}")
    async def admin_evidence_item(code: str, item_id: str) -> Response:
        img_pair = db.read_evidence_bytes(code, item_id)
        if img_pair is None:
            raise HTTPException(status_code=404, detail="未找到该节点留痕截图")
        img_bytes, mime = img_pair
        return Response(
            content=img_bytes,
            media_type=mime,
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @admin_app.get("/api/admin/records/{code}/screenshot")
    async def admin_screenshot(code: str) -> FileResponse:
        rec = db.get_key(code)
        if rec is None:
            raise HTTPException(status_code=404, detail="未找到该卡密记录")
        shot = _resolve_safe_screenshot(rec.last_screenshot_path, screenshot_root)
        if shot is None:
            raise HTTPException(status_code=404, detail="暂无排查截图")
        return FileResponse(
            str(shot),
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @admin_app.post("/api/admin/records/{code}/note")
    async def admin_update_note(code: str, body: AdminNoteBody) -> JSONResponse:
        if not db.update_key_note(code, body.note):
            raise HTTPException(status_code=404, detail="未找到该卡密记录")
        rec = db.get_key(code)
        return JSONResponse(
            content={"ok": True, "note": rec.note if rec else ""},
            headers={"Cache-Control": "no-store"},
        )

    @admin_app.post("/api/admin/records/{code}/void")
    async def admin_void_key(code: str, body: AdminVoidBody) -> JSONResponse:
        rec = db.get_key(code)
        if rec is None:
            raise HTTPException(status_code=404, detail="未找到该卡密记录")
        if rec.status == KEY_STATUS_COMPLETED:
            raise HTTPException(status_code=409, detail="该卡密已成功核销，不能作废")
        reason_text = str(body.reason or "").strip()[:120] or "售后退款作废"
        note_text = str(body.note or "").strip()[:500]
        db.void_key(code, reason=reason_text, note=note_text)
        return JSONResponse(
            content={"ok": True, "code": rec.code, "status": KEY_STATUS_VOIDED},
            headers={"Cache-Control": "no-store"},
        )

    return admin_app


def resolve_frpc_exe() -> Path:
    """优先使用本模块 `tunnel/frpc.exe`，不存在时复用同仓 `tools/google_login/tunnel/frpc.exe`。"""
    return _LOCAL_FRPC_EXE if _LOCAL_FRPC_EXE.is_file() else _SHARED_FRPC_EXE


class TunnelSupervisor:
    """随主服务启停的轻量 frpc 内网穿透守护器（存在配置与程序时自动拉起、断线重连并确定性回收）。"""

    def __init__(
        self,
        exe_path: Optional[Path] = None,
        config_path: Path = DEFAULT_FRPC_CONFIG,
        *,
        public_url: str = "",
        restart_delay_sec: float = 3.0,
        popen_fn: Optional[Callable[..., Any]] = None,
    ) -> None:
        self.exe_path = Path(exe_path) if exe_path is not None else resolve_frpc_exe()
        self.config_path = Path(config_path)
        self.public_url = str(public_url or "").strip()
        self.restart_delay_sec = max(0.2, float(restart_delay_sec))
        self._popen = popen_fn or subprocess.Popen
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._proc: Any = None
        self._thread: Optional[threading.Thread] = None

    def is_configured(self) -> bool:
        return self.exe_path.is_file() and self.config_path.is_file()

    def _terminate_proc(self, proc: Any) -> None:
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except Exception:
                    proc.kill()
                    try:
                        proc.wait(timeout=2.0)
                    except Exception:
                        pass
        except Exception:
            pass

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            proc: Any = None
            try:
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
                proc = self._popen(
                    [str(self.exe_path), "-c", str(self.config_path)],
                    cwd=str(self.config_path.parent),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=creationflags,
                )
            except Exception as exc:
                logger.warning("[隧道] 启动 frpc 失败: %s，%.0fs 后重试", exc, self.restart_delay_sec)
                if self._stop_event.wait(timeout=self.restart_delay_sec):
                    break
                continue

            with self._lock:
                if self._stop_event.is_set():
                    self._terminate_proc(proc)
                    break
                self._proc = proc

            stdout = getattr(proc, "stdout", None)
            if stdout is not None:
                try:
                    for raw_line in iter(stdout.readline, ""):
                        if self._stop_event.is_set():
                            break
                        line = str(raw_line or "").strip()
                        if not line:
                            continue
                        low = line.lower()
                        if "start proxy success" in low:
                            print(f"[隧道] 公网穿透已连通，外部可直接访问: {self.public_url or '公网域名'}", flush=True)
                        elif "login to server failed" in low or "error" in low:
                            print(f"[隧道] {line}", flush=True)
                except Exception:
                    pass
                finally:
                    try:
                        stdout.close()
                    except Exception:
                        pass

            try:
                rc = proc.wait(timeout=2.0)
            except Exception:
                self._terminate_proc(proc)
                rc = proc.poll()

            with self._lock:
                if self._proc is proc:
                    self._proc = None

            if self._stop_event.is_set():
                break
            logger.info("[隧道] frpc 已退出 (code=%s)，%.0fs 后自动重连", rc, self.restart_delay_sec)
            if self._stop_event.wait(timeout=self.restart_delay_sec):
                break

    def start(self) -> bool:
        if not self.is_configured():
            return False
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return True
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="chatgpt-rebind-frpc",
                daemon=True,
            )
            self._thread.start()
            return True

    def stop(self) -> None:
        self._stop_event.set()
        with self._lock:
            proc = self._proc
            thread = self._thread
        self._terminate_proc(proc)
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)


def run_server(config: Optional[RebindConfig] = None) -> None:
    cfg = config or load_config()
    app = create_app(cfg)
    admin_app = create_admin_app(cfg, store=app.state.store, service=app.state.service)
    admin_server = uvicorn.Server(
        uvicorn.Config(
            admin_app,
            host=cfg.admin_host,
            port=cfg.admin_port,
            log_level="warning",
            log_config=_build_stdout_uvicorn_log_config(),
        )
    )
    # 子线程运行本机管理台时跳过主线程信号绑定，避免报 signal only works in main thread
    admin_server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
    admin_thread = threading.Thread(target=admin_server.run, name="chatgpt-rebind-admin", daemon=True)
    admin_thread.start()

    tunnel: Optional[TunnelSupervisor] = None
    if cfg.auto_start_tunnel:
        sup = TunnelSupervisor(public_url=cfg.public_url)
        if sup.start():
            tunnel = sup
    try:
        uvicorn.run(
            app,
            host=cfg.host,
            port=cfg.port,
            log_level="warning",
            log_config=_build_stdout_uvicorn_log_config(),
        )
    finally:
        admin_server.should_exit = True
        admin_thread.join(timeout=3.0)
        if tunnel is not None:
            tunnel.stop()
