"""面向买家的轻量 FastAPI HTTP 入口。

单一职责：暴露 3 个极简业务接口（领号/查码/换号）、托管单页界面、
在服务启停生命周期中管理每小时自动排名刷新与 HTTP 连接释放。
"""

from __future__ import annotations

from collections import deque
from contextlib import asynccontextmanager
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .client import HeroSmsClient
from .config import AppConfig, load_config
from .ranker import HourlyRouteRanker
from .service import HeroSmsService, ServiceError
from .store import SmsStore

logger = logging.getLogger("hero_sms.web")

STATIC_INDEX = Path(__file__).resolve().parent / "static" / "index.html"
# 仅对无效/已废/过期卡密累计防猜码计数；正常等待冷却或上游瞬态异常绝不误计
_BAD_CODE_ERRORS = frozenset({"INVALID_CODE", "CODE_VOIDED", "CODE_EXPIRED"})


class IpGuard:
    """极简、确定性、内存有界的单 IP 防刷与防猜码守卫。

    只保留两条经实盘验证有效、且对正常买家零误伤的规则：
    1. 按接口分桶限频（领号/换号 20 次/分，查码轮询 60 次/分）：去掉会被脚本死循环占满服务锁与上游配额；
    2. 5 分钟内连续试探无效卡密达 10 次即锁定该 IP 5 分钟：去掉会被猜码扫描持续消耗数据库与日志。
    """

    def __init__(
        self,
        *,
        write_limit: int = 20,
        poll_limit: int = 60,
        rate_window_sec: float = 60.0,
        bad_code_limit: int = 10,
        bad_code_window_sec: float = 300.0,
        lockout_sec: float = 300.0,
        max_tracked_ips: int = 2000,
        log_suppress_sec: float = 30.0,
        now_fn: Callable[[], float] | None = None,
    ) -> None:
        self._write_limit = max(1, int(write_limit))
        self._poll_limit = max(1, int(poll_limit))
        self._rate_window = max(1.0, float(rate_window_sec))
        self._bad_limit = max(1, int(bad_code_limit))
        self._bad_window = max(1.0, float(bad_code_window_sec))
        self._lockout_sec = max(1.0, float(lockout_sec))
        # 限制内存中最多跟踪的 IP 桶数量；去掉在分布式扫描下会导致内存无限增长
        self._max_tracked = max(16, int(max_tracked_ips))
        self._log_suppress = max(1.0, float(log_suppress_sec))
        self._now = now_fn or time.monotonic
        self._lock = threading.Lock()
        self._buckets: dict[tuple[str, str], deque[float]] = {}
        self._bad_codes: dict[str, deque[float]] = {}
        self._locked_until: dict[str, float] = {}
        self._last_log_at: dict[str, float] = {}

    @staticmethod
    def _prune_deque(dq: deque[float], cutoff: float) -> None:
        while dq and dq[0] <= cutoff:
            dq.popleft()

    def _evict_if_full(self, store: dict[Any, deque[float]], cutoff: float, key: Any) -> None:
        if key in store or len(store) < self._max_tracked:
            return
        stale = [k for k, dq in store.items() if not dq or dq[-1] <= cutoff]
        for k in stale:
            store.pop(k, None)
        while len(store) >= self._max_tracked:
            store.pop(next(iter(store)), None)

    def _log_once(self, ip: str, now: float, msg: str, *args: Any) -> None:
        last = self._last_log_at.get(ip, -1e9)
        if now - last < self._log_suppress:
            return
        if len(self._last_log_at) >= self._max_tracked and ip not in self._last_log_at:
            self._last_log_at.pop(next(iter(self._last_log_at)), None)
        self._last_log_at[ip] = now
        logger.warning(msg, *args)

    def check(self, ip: str, *, bucket: str) -> None:
        """校验该 IP 是否被锁定或超频；未放行直接抛 429 ServiceError。"""
        now = self._now()
        with self._lock:
            locked_until = self._locked_until.get(ip, 0.0)
            if locked_until > now:
                retry_after = max(1, int(locked_until - now))
                self._log_once(ip, now, "[防刷] 已锁定 IP=%s 继续访问（剩余 %ds）", ip, retry_after)
                raise ServiceError(
                    "IP_LOCKED",
                    f"无效卡密尝试次数过多，请 {retry_after} 秒后再试",
                    http_status=429,
                    detail={"retry_after_sec": retry_after},
                )
            if locked_until:
                self._locked_until.pop(ip, None)

            limit = self._write_limit if bucket == "write" else self._poll_limit
            cutoff = now - self._rate_window
            key = (bucket, ip)
            self._evict_if_full(self._buckets, cutoff, key)
            dq = self._buckets.setdefault(key, deque())
            self._prune_deque(dq, cutoff)
            if len(dq) >= limit:
                retry_after = max(1, int((dq[0] + self._rate_window) - now))
                self._log_once(ip, now, "[限流] IP=%s 触发 %s 限频（%d/%ds）", ip, bucket, limit, int(self._rate_window))
                raise ServiceError(
                    "RATE_LIMITED",
                    "请求过于频繁，请稍等几秒后再试",
                    http_status=429,
                    detail={"retry_after_sec": retry_after},
                )
            dq.append(now)

    def record_bad_code(self, ip: str, *, error_code: str) -> None:
        """记录无效卡密错误，达到阈值后对该 IP 施加短期锁定。"""
        if error_code not in _BAD_CODE_ERRORS:
            return
        now = self._now()
        cutoff = now - self._bad_window
        with self._lock:
            self._evict_if_full(self._bad_codes, cutoff, ip)
            dq = self._bad_codes.setdefault(ip, deque())
            self._prune_deque(dq, cutoff)
            dq.append(now)
            if len(dq) >= self._bad_limit:
                if len(self._locked_until) >= self._max_tracked and ip not in self._locked_until:
                    expired = [k for k, ts in self._locked_until.items() if ts <= now]
                    for k in expired:
                        self._locked_until.pop(k, None)
                    while len(self._locked_until) >= self._max_tracked:
                        self._locked_until.pop(next(iter(self._locked_until)), None)
                self._locked_until[ip] = now + self._lockout_sec
                dq.clear()
                logger.warning(
                    "[防刷] IP=%s 在 %ds 内连续无效卡密达 %d 次，锁定 %ds",
                    ip,
                    int(self._bad_window),
                    self._bad_limit,
                    int(self._lockout_sec),
                )


class CodeRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=64, description="买家卡密")


def _extract_client_ip(request: Request) -> str:
    # 若上游 Nginx 已启用 real_ip 并清除未验真的 CF-Connecting-IP，则自动回落到 Nginx 校验后的 X-Forwarded-For / X-Real-IP
    cf_ip = request.headers.get("cf-connecting-ip", "").strip()
    if cf_ip:
        return cf_ip[:64]
    forwarded = request.headers.get("x-forwarded-for", "").strip()
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    real_ip = request.headers.get("x-real-ip", "").strip()
    if real_ip:
        return real_ip[:64]
    if request.client and request.client.host:
        return str(request.client.host)[:64]
    return "unknown"


def create_app(
    *,
    service: HeroSmsService | None = None,
    config: AppConfig | None = None,
    ip_guard: IpGuard | None = None,
) -> FastAPI:
    """构造 FastAPI 应用；测试场景可直接注入自定义 service 与 ip_guard。"""
    cfg = config or load_config()
    guard = ip_guard or IpGuard()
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

    app = FastAPI(title=cfg.site_title, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.exception_handler(ServiceError)
    async def _handle_service_error(_: Request, exc: ServiceError) -> JSONResponse:
        headers: dict[str, str] = {"Cache-Control": "no-store"}
        if exc.http_status == 429 and isinstance(exc.detail.get("retry_after_sec"), int):
            headers["Retry-After"] = str(max(1, exc.detail["retry_after_sec"]))
        return JSONResponse(
            status_code=exc.http_status,
            content={"ok": False, "error": exc.code, "message": exc.message, "detail": exc.detail},
            headers=headers,
        )

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(
            STATIC_INDEX,
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/health")
    def health() -> JSONResponse:
        payload: dict[str, Any] = {"ok": True, "service": "hero-sms", "site_title": cfg.site_title}
        if owned_ranker is not None:
            payload["ranker"] = owned_ranker.get_status()
        return JSONResponse(content=payload, headers={"Cache-Control": "no-store"})

    def _run_guarded(request: Request, *, bucket: str, fn: Callable[[str], Any]) -> dict[str, Any]:
        client_ip = _extract_client_ip(request)
        guard.check(client_ip, bucket=bucket)
        try:
            view = fn(client_ip)
        except ServiceError as exc:
            guard.record_bad_code(client_ip, error_code=exc.code)
            raise
        data = view.to_dict()
        # 仅在真实卡密校验通过后返回售后 QQ，避免未验证访客或爬虫抓取骚扰
        if cfg.support_qq:
            data["support_qq"] = cfg.support_qq
        return {"ok": True, "data": data}

    # 3 个业务路由使用同步 def（交由 Starlette 线程池执行），避免同步 httpx 请求与线程锁阻塞主事件循环
    @app.post("/api/sms/acquire")
    def acquire(payload: CodeRequest, request: Request) -> dict[str, Any]:
        return _run_guarded(request, bucket="write", fn=lambda ip: svc.acquire(payload.code, client_ip=ip))

    @app.post("/api/sms/poll")
    def poll(payload: CodeRequest, request: Request) -> dict[str, Any]:
        return _run_guarded(request, bucket="poll", fn=lambda ip: svc.poll(payload.code, client_ip=ip))

    @app.post("/api/sms/swap")
    def swap(payload: CodeRequest, request: Request) -> dict[str, Any]:
        return _run_guarded(request, bucket="write", fn=lambda ip: svc.swap(payload.code, client_ip=ip))

    return app


def configure_logging(*, log_file: str | Path | None = None) -> None:
    """精简可追溯日志：带完整日期时间，同时写控制台与有界滚动日志文件（单测禁盘模式自动跳过写盘）。"""
    fmt = logging.Formatter("%(asctime)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(fmt)

    pkg_logger = logging.getLogger("hero_sms")
    for old in list(pkg_logger.handlers):
        try:
            old.close()
        except Exception:
            pass
    pkg_logger.handlers.clear()
    pkg_logger.addHandler(stream_handler)

    # VIRTUAL_SHOP_LOG_DIR='-' 为全仓无盘单测开关；正式运行持久化到有界滚动日志（单文件 10MB × 10 份 = 100MB 上限，防丢不撑盘）
    if os.environ.get("VIRTUAL_SHOP_LOG_DIR", "").strip() != "-":
        target = Path(log_file) if log_file is not None else (Path(load_config().db_path).parent / "hero_sms.log")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                str(target),
                maxBytes=10 * 1024 * 1024,
                backupCount=10,
                encoding="utf-8",
            )
            file_handler.setFormatter(fmt)
            pkg_logger.addHandler(file_handler)
        except OSError:
            pass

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
    cfg = load_config(config_path)
    configure_logging(log_file=Path(cfg.db_path).parent / "hero_sms.log")
    app = create_app(config=cfg)
    # 传入 app 实例强制单进程（workers=1），保证 HeroSmsService._lock 进程内串行锁严防单卡并发重买
    uvicorn.run(
        app,
        host=host or cfg.host,
        port=int(port or cfg.port),
        log_level="warning",
        access_log=False,
    )


if __name__ == "__main__":
    run_server()
