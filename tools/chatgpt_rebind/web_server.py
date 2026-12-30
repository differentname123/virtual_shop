# -*- coding: utf-8 -*-
"""ChatGPT 邮箱自助换绑轻量 FastAPI HTTP 入口（单一职责）。

只负责：
- 暴露 4 个极简接口（提交换绑 / 查进度 / 提交新邮箱验证码 / 取消）；
- 托管极简单页前端 `static/index.html`；
- 在启停生命周期中确定性释放线程池资源。
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
import uvicorn

from core.paths import DEFAULT_LOG_DIR

from .config import RebindConfig, load_config
from .models import RebindServiceError
from .service import ExecutorFn, RebindService
from .store import RebindStore

logger = logging.getLogger("chatgpt_rebind.web")
STATIC_INDEX = Path(__file__).resolve().parent / "static" / "index.html"


class CreateRebindTaskBody(BaseModel):
    access_key: str = Field(..., min_length=1, max_length=64)
    old_email: str = Field(..., min_length=3, max_length=160)
    password: str = Field(..., min_length=1, max_length=256)
    totp_secret: str = Field(default="", max_length=128)
    new_email: str = Field(..., min_length=3, max_length=160)


class SubmitEmailCodeBody(BaseModel):
    code: str = Field(..., min_length=4, max_length=16)


class SubmitTotpBody(BaseModel):
    totp_secret: str = Field(..., min_length=6, max_length=128)


def _client_ip(request: Request) -> str:
    forwarded = str(request.headers.get("x-forwarded-for") or "").strip()
    if forwarded:
        return forwarded.split(",")[0].strip()
    real_ip = str(request.headers.get("x-real-ip") or "").strip()
    if real_ip:
        return real_ip
    return request.client.host if request.client else "unknown"


def configure_logging() -> None:
    """配置极简、有界滚动的控制台与文件日志（严禁打印任何凭据）。"""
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
) -> FastAPI:
    cfg = config or load_config()
    db = store or RebindStore(cfg.db_path)
    service = RebindService(cfg, db, executor_fn=executor_fn)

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

    @app.exception_handler(RebindServiceError)
    async def _handle_service_error(_req: Request, exc: RebindServiceError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.http_status,
            content={"ok": False, "error_code": exc.code, "message": exc.message},
        )

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(str(STATIC_INDEX))

    @app.get("/api/config")
    async def public_config() -> dict[str, Any]:
        return {
            "ok": True,
            "site_title": cfg.site_title,
            "support_qq": cfg.support_qq,
            "email_code_timeout_sec": int(cfg.email_code_timeout_sec),
        }

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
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
            client_ip=_client_ip(request),
        )
        return {"ok": True, "task": view.to_dict()}

    @app.get("/api/tasks/{task_id}")
    async def get_task(task_id: str) -> dict[str, Any]:
        view = service.get_task(task_id)
        return {"ok": True, "task": view.to_dict()}

    @app.post("/api/tasks/{task_id}/totp")
    async def submit_totp(task_id: str, body: SubmitTotpBody) -> dict[str, Any]:
        view = service.submit_totp(task_id, body.totp_secret)
        return {"ok": True, "task": view.to_dict()}

    @app.post("/api/tasks/{task_id}/email-code")
    async def submit_email_code(task_id: str, body: SubmitEmailCodeBody) -> dict[str, Any]:
        view = service.submit_email_code(task_id, body.code)
        return {"ok": True, "task": view.to_dict()}

    @app.post("/api/tasks/{task_id}/cancel")
    async def cancel_task(task_id: str) -> dict[str, Any]:
        view = service.cancel_task(task_id)
        return {"ok": True, "task": view.to_dict()}

    return app


def run_server(config: Optional[RebindConfig] = None) -> None:
    cfg = config or load_config()
    app = create_app(cfg)
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="warning")
