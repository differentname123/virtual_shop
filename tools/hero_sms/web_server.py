"""面向买家的轻量 FastAPI HTTP 入口。

单一职责：暴露 JSON API、托管单页自助接码界面、做最基本的单 IP 限流与生命周期资源释放。
不包含任何卡密状态机、Hero-SMS 协议解析或 SQLite 读写逻辑。
"""

from __future__ import annotations

import threading
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .client import HeroSmsClient
from .config import AppConfig, load_config
from .service import HeroSmsService, ServiceError
from .store import SmsStore

STATIC_INDEX = Path(__file__).resolve().parent / "static" / "index.html"

# 单 IP 写操作（买号/换号/取消）每分钟上限；去掉会导致恶意脚本撞库或频繁触发上游限流
IP_WRITE_LIMIT_PER_MIN = 30
# 单 IP 轮询/普通接口每分钟上限；去掉会导致异常前端死循环打满本地连接与上游配额
IP_POLL_LIMIT_PER_MIN = 180
# 限流表最大 IP 键数；去掉会导致遭遇随机源 IP 扫描时进程内存无界增长
IP_RATE_LIMIT_MAX_KEYS = 2000


class _SlidingWindowLimiter:
    """进程内有界滑动窗口单 IP 限流器（60 秒窗口）。"""

    def __init__(self, limit: int, window_sec: float = 60.0, max_keys: int = IP_RATE_LIMIT_MAX_KEYS) -> None:
        self.limit = limit
        self.window_sec = window_sec
        self.max_keys = max_keys
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, key: str, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        cutoff = ts - self.window_sec
        with self._lock:
            if len(self._buckets) >= self.max_keys and key not in self._buckets:
                stale = [k for k, q in self._buckets.items() if not q or q[-1] < cutoff]
                for k in stale:
                    self._buckets.pop(k, None)
                if len(self._buckets) >= self.max_keys:
                    # 仍超上限时按最旧键裁剪一半，确保内存严格有界
                    for k in list(self._buckets.keys())[: self.max_keys // 2]:
                        self._buckets.pop(k, None)

            bucket = self._buckets.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.limit:
                return False
            bucket.append(ts)
            return True


class CodeRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=64, description="买家卡密")


def _extract_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").strip()
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    if request.client and request.client.host:
        return str(request.client.host)[:64]
    return "unknown"


def create_app(
    *,
    service: HeroSmsService | None = None,
    config: AppConfig | None = None,
) -> FastAPI:
    """构造 FastAPI 应用；测试场景可直接注入自定义 service。"""
    cfg = config or load_config()
    owned_client: HeroSmsClient | None = None

    if service is None:
        owned_client = HeroSmsClient(
            api_key=cfg.api_key,
            base_url=cfg.base_url,
            proxy=cfg.proxy,
            timeout_sec=cfg.timeout_sec,
        )
        store = SmsStore(cfg.db_path)
        svc = HeroSmsService(client=owned_client, store=store, plans=cfg.plans)
    else:
        svc = service

    write_limiter = _SlidingWindowLimiter(IP_WRITE_LIMIT_PER_MIN)
    poll_limiter = _SlidingWindowLimiter(IP_POLL_LIMIT_PER_MIN)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            yield
        finally:
            if owned_client is not None:
                owned_client.close()

    app = FastAPI(title=cfg.site_title, docs_url=None, redoc_url=None, lifespan=lifespan)

    @app.exception_handler(ServiceError)
    async def _handle_service_error(_: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.http_status,
            content={
                "ok": False,
                "error": exc.code,
                "message": exc.message,
                "detail": exc.detail,
            },
        )

    def _guard_rate(limiter: _SlidingWindowLimiter, request: Request) -> str:
        ip = _extract_client_ip(request)
        if not limiter.allow(ip):
            raise ServiceError(
                "RATE_LIMITED",
                "操作过于频繁，请稍候片刻再试",
                http_status=429,
            )
        return ip

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(
            STATIC_INDEX,
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "service": "hero-sms",
            "site_title": cfg.site_title,
        }

    @app.post("/api/sms/acquire")
    async def acquire(payload: CodeRequest, request: Request) -> dict[str, Any]:
        ip = _guard_rate(write_limiter, request)
        view = svc.acquire(payload.code, client_ip=ip)
        return {"ok": True, "data": view.to_dict()}

    @app.post("/api/sms/poll")
    async def poll(payload: CodeRequest, request: Request) -> dict[str, Any]:
        _guard_rate(poll_limiter, request)
        view = svc.poll(payload.code)
        return {"ok": True, "data": view.to_dict()}

    @app.post("/api/sms/swap")
    async def swap(payload: CodeRequest, request: Request) -> dict[str, Any]:
        ip = _guard_rate(write_limiter, request)
        view = svc.swap(payload.code, client_ip=ip)
        return {"ok": True, "data": view.to_dict()}

    @app.post("/api/sms/release")
    async def release(payload: CodeRequest, request: Request) -> dict[str, Any]:
        _guard_rate(write_limiter, request)
        view = svc.release(payload.code)
        return {"ok": True, "data": view.to_dict()}

    return app


def run_server(
    *,
    config_path: str | None = None,
    host: str | None = None,
    port: int | None = None,
) -> None:
    cfg = load_config(config_path)
    app = create_app(config=cfg)
    uvicorn.run(
        app,
        host=host or cfg.host,
        port=int(port or cfg.port),
        log_level="info",
    )


if __name__ == "__main__":
    run_server()
