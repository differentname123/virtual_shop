"""面向买家的轻量 FastAPI HTTP 入口。

单一职责：暴露 3 个极简业务接口（领号/查码/换号）、托管单页界面、
在服务启停生命周期中管理每小时自动排名刷新与 HTTP 连接释放。
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .client import HeroSmsClient
from .config import AppConfig, load_config
from .ranker import HourlyRouteRanker
from .service import HeroSmsService, ServiceError
from .store import SmsStore

STATIC_INDEX = Path(__file__).resolve().parent / "static" / "index.html"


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
    owned_ranker: HourlyRouteRanker | None = None

    if service is None:
        owned_client = HeroSmsClient(
            api_key=cfg.api_key,
            base_url=cfg.base_url,
            proxy=cfg.proxy,
            timeout_sec=cfg.timeout_sec,
        )
        owned_ranker = HourlyRouteRanker(
            client=owned_client,
            plans=cfg.plans,
            refresh_interval_sec=cfg.rank_refresh_sec,
        )
        svc = HeroSmsService(
            client=owned_client,
            store=SmsStore(cfg.db_path),
            plans=cfg.plans,
            route_provider=owned_ranker.get_routes,
            country_name_lookup=owned_ranker.get_country_name,
        )
    else:
        svc = service

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if owned_ranker is not None:
            owned_ranker.start()
        try:
            yield
        finally:
            if owned_ranker is not None:
                owned_ranker.stop()
            if owned_client is not None:
                owned_client.close()

    app = FastAPI(title=cfg.site_title, docs_url=None, redoc_url=None, lifespan=lifespan)

    @app.exception_handler(ServiceError)
    async def _handle_service_error(_: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.http_status,
            content={"ok": False, "error": exc.code, "message": exc.message, "detail": exc.detail},
        )

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(
            STATIC_INDEX,
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        payload: dict[str, Any] = {"ok": True, "service": "hero-sms", "site_title": cfg.site_title}
        if owned_ranker is not None:
            payload["ranker"] = owned_ranker.get_status()
        return payload

    @app.post("/api/sms/acquire")
    async def acquire(payload: CodeRequest, request: Request) -> dict[str, Any]:
        view = svc.acquire(payload.code, client_ip=_extract_client_ip(request))
        return {"ok": True, "data": view.to_dict()}

    @app.post("/api/sms/poll")
    async def poll(payload: CodeRequest) -> dict[str, Any]:
        view = svc.poll(payload.code)
        return {"ok": True, "data": view.to_dict()}

    @app.post("/api/sms/swap")
    async def swap(payload: CodeRequest, request: Request) -> dict[str, Any]:
        view = svc.swap(payload.code, client_ip=_extract_client_ip(request))
        return {"ok": True, "data": view.to_dict()}

    return app


def configure_logging() -> None:
    """精简运行日志：屏蔽轮询刷屏与底层 HTTP 明文 URL，只保留核心业务事件与告警。"""
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", datefmt="%H:%M:%S"))

    pkg_logger = logging.getLogger("hero_sms")
    pkg_logger.handlers.clear()
    pkg_logger.addHandler(handler)
    pkg_logger.setLevel(logging.INFO)
    pkg_logger.propagate = False

    # 关闭 httpx/httpcore 与 uvicorn 普通访问日志（既消除 /poll 刷屏，也避免 URL 里的 api_key 出现在日志中）
    for noisy in ("httpx", "httpcore", "uvicorn", "uvicorn.access", "uvicorn.error"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def run_server(
    *,
    config_path: str | None = None,
    host: str | None = None,
    port: int | None = None,
) -> None:
    configure_logging()
    cfg = load_config(config_path)
    app = create_app(config=cfg)
    uvicorn.run(
        app,
        host=host or cfg.host,
        port=int(port or cfg.port),
        log_level="warning",
        access_log=False,
    )


if __name__ == "__main__":
    run_server()
