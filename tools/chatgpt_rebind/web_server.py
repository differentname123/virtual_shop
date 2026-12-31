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
import logging
from logging.handlers import RotatingFileHandler
import math
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Deque, Dict, Optional, Tuple

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
import uvicorn

from core.paths import DEFAULT_LOG_DIR

from .config import RebindConfig, load_config
from .models import ERR_INVALID_INPUT, ERR_RATE_LIMITED, RebindServiceError, TaskView
from .service import ExecutorFn, RebindService
from .store import RebindStore

logger = logging.getLogger("chatgpt_rebind.web")
TOOL_DIR = Path(__file__).resolve().parent
STATIC_INDEX = TOOL_DIR / "static" / "index.html"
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
    access_key: str = Field(..., min_length=1, max_length=64)
    old_email: str = Field(..., min_length=3, max_length=160)
    password: str = Field(..., min_length=1, max_length=256)
    # 放宽长度上限至 512，兼容粘贴完整 otpauth:// 导出串后由服务层统一抽取校验
    totp_secret: str = Field(default="", max_length=512)
    new_email: str = Field(..., min_length=3, max_length=160)
    contact_qq: str = Field(default="", max_length=32)


class SubmitEmailCodeBody(BaseModel):
    code: str = Field(..., min_length=1, max_length=16)


class SubmitTotpBody(BaseModel):
    totp_secret: str = Field(..., min_length=1, max_length=512)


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
    """配置极简、有界滚动的控制台与文件日志（严禁打印任何密码或 2FA 密钥明文）。"""
    root_logger = logging.getLogger("chatgpt_rebind")
    if root_logger.handlers:
        return
    root_logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%H:%M:%S")

    console = logging.StreamHandler()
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
        return JSONResponse(
            status_code=exc.http_status,
            content={"ok": False, "error_code": exc.code, "message": exc.message},
        )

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
        # 仅在有效卡密验证通过并进入真实任务后下发售后 QQ，避免未验证页面暴露联系方式被判引流
        resp: dict[str, Any] = {"ok": True, "task": view.to_dict()}
        if cfg.support_qq:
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

    return app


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
    tunnel: Optional[TunnelSupervisor] = None
    if cfg.auto_start_tunnel:
        sup = TunnelSupervisor(public_url=cfg.public_url)
        if sup.start():
            tunnel = sup
    try:
        uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="warning")
    finally:
        if tunnel is not None:
            tunnel.stop()
