"""面向买家与站长的轻量 FastAPI HTTP 入口（统一多上游一次性接码版）。

单一职责：
1. 面向买家暴露 3 个极简业务接口（领号 / 查码 / 换号）与统一单页核销界面；
2. 面向站长在私密高熵路径下暴露管理控制台：行情双视图、按商品勾选允许采购来源、观测日志、批量发卡、卡密查改作废；
3. 在服务生命周期中管理后台定时行情雷达与多上游 HTTP 长连接释放。
"""

from __future__ import annotations

from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from tools.sms_hub.config import load_hub_config
from tools.sms_hub.router import MultiUpstreamRouter

from .config import DISPOSABLE_PROVIDER_IDS, PROVIDER_DISPLAY_NAMES, AppConfig, load_config
from .market_radar import MarketRadar
from .multi_service import MultiSmsService
from .service import HeroSmsService, ServiceError
from .store import ActivationRecord, RedeemCodeRecord, SmsStore

logger = logging.getLogger("hero_sms.web")

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_INDEX = STATIC_DIR / "index.html"
STATIC_REVOKE = STATIC_DIR / "revoke.html"
# 仅对无效/已废/过期卡密累计防猜码计数；正常等待冷却或上游瞬态异常绝不误计
_BAD_CODE_ERRORS = frozenset({"INVALID_CODE", "CODE_VOIDED", "CODE_EXPIRED"})
# 禁止使用易被扫描器命中的固定管理路径名；同时强制单段且 >=12 位高熵字符（靠私密路径本身防猜解）
_ADMIN_PATH_RE = re.compile(r"^[A-Za-z0-9_-]{12,64}$")
_RESERVED_ADMIN_PATHS = frozenset({"api", "static", "health", "revoke", "admin", "manage", "login", "docs", "redoc"})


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


class AdminVoidRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=64, description="要作废的卡密")
    reason: str = Field(default="售后退款作废", max_length=120, description="作废原因")
    admin_note: str = Field(default="", max_length=500, description="卡密备注（存入数据库）")
    force: bool = Field(default=False, description="是否强制允许作废 active/completed 状态卡密")


class AdminNoteRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=64, description="要备注的卡密")
    admin_note: str = Field(..., min_length=1, max_length=500, description="备注内容（存入数据库）")


class AdminPlanSettingsRequest(BaseModel):
    plan_id: str = Field(..., min_length=1, max_length=64, description="商品套餐 ID")
    allowed_providers: list[str] = Field(default_factory=list, description="允许采购的上游 ID 列表")
    max_price_cny: float = Field(..., gt=0.0, le=100.0, description="最高采购封顶价（人民币，上限 100 防手抖误输）")


class AdminGenCodesRequest(BaseModel):
    plan_id: str = Field(..., min_length=1, max_length=64, description="商品套餐 ID")
    count: int = Field(default=10, ge=1, le=200, description="单次批量生成张数（限制 1~200 防误操作）")
    max_swaps: int | None = Field(default=None, ge=0, le=20, description="可选覆盖换号上限（留空用套餐默认 5 次）")
    note: str = Field(default="", max_length=120, description="发卡批次备注")


def _sanitize_admin_path(raw: str) -> str:
    slug = str(raw or "").strip().strip("/")
    if not slug or slug.lower() in _RESERVED_ADMIN_PATHS or not _ADMIN_PATH_RE.fullmatch(slug):
        return ""
    return slug


def _fmt_epoch(epoch: int) -> str:
    if not epoch:
        return ""
    return datetime.fromtimestamp(epoch).strftime("%Y-%m-%d %H:%M:%S")


def _summarize_admin_code(
    rec: RedeemCodeRecord,
    acts: list[ActivationRecord],
    *,
    plan_name: str = "",
    country_name_fn: Callable[[int], str] | None = None,
) -> dict[str, Any]:
    act_items: list[dict[str, Any]] = []
    for act in acts:
        cname = act.country_name or (country_name_fn(act.country_id) if country_name_fn is not None else "")
        prov = act.provider or "hero_sms"
        act_items.append(
            {
                "activation_id": act.activation_id,
                "provider": prov,
                "provider_name": PROVIDER_DISPLAY_NAMES.get(prov, prov),
                "status": act.status,
                "country_id": act.country_id,
                "country_code": act.country_code or str(act.country_id),
                "country_name": cname or f"国家 #{act.country_id}",
                "dial_code": act.dial_code,
                "phone_local": act.phone_local,
                "phone_full": act.phone_full,
                "cost_usd": act.cost_usd,
                "cost_cny": round(act.cost_cny, 2),
                "client_ip": act.client_ip,
                "sms_code": act.sms_code,
                "sms_text": act.sms_text,
                "created_at": _fmt_epoch(act.created_at),
                "updated_at": _fmt_epoch(act.updated_at),
            }
        )
    return {
        "code": rec.code,
        "plan_id": rec.plan_id,
        "plan_name": plan_name or rec.plan_id,
        "status": rec.status,
        "swap_count": rec.swap_count,
        "max_swaps": rec.max_swaps,
        "sms_code": rec.sms_code,
        "sms_text": rec.sms_text,
        "note": rec.note,
        "void_reason": rec.void_reason,
        "admin_note": rec.admin_note,
        "created_at": _fmt_epoch(rec.created_at),
        "first_used_at": _fmt_epoch(rec.first_used_at),
        "completed_at": _fmt_epoch(rec.completed_at),
        "updated_at": _fmt_epoch(rec.updated_at),
        "activation_count": len(act_items),
        "activations": act_items,
        "latest_activation": act_items[-1] if act_items else None,
    }


def _extract_client_ip(request: Request) -> str:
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


def _fallback_overview(svc: HeroSmsService | MultiSmsService) -> dict[str, Any]:
    overrides = svc.store.get_plan_overrides()
    plans_list: list[dict[str, Any]] = []
    for pid, plan in svc.plans.items():
        ov = overrides.get(pid)
        plans_list.append(
            {
                "plan_id": pid,
                "plan_name": plan.name,
                "canonical_app": plan.canonical_app,
                "key_prefix": plan.key_prefix,
                "country_filter": plan.country_filter,
                "default_max_swaps": plan.default_max_swaps,
                "allowed_providers": list(ov.allowed_providers if ov else plan.allowed_providers),
                "max_price_cny": ov.max_price_cny if ov else plan.max_price_cny,
                "theoretical_top": [],
                "actionable_top": [],
                "unrated_cheapest": [],
                "sampled_at": 0,
            }
        )
    return {
        "last_refreshed_at": 0,
        "last_refreshed_text": "单源测试模式",
        "refresh_interval_sec": 1800,
        "refreshing": False,
        "last_error": "",
        "all_providers": [{"id": p, "name": PROVIDER_DISPLAY_NAMES.get(p, p)} for p in DISPOSABLE_PROVIDER_IDS],
        "balances": [],
        "plans": plans_list,
    }


def create_app(
    *,
    service: HeroSmsService | MultiSmsService | None = None,
    config: AppConfig | None = None,
    ip_guard: IpGuard | None = None,
    radar: MarketRadar | None = None,
) -> FastAPI:
    """构造 FastAPI 应用；默认挂载多上游引擎与行情雷达，测试场景可直接注入自定义 service。"""
    cfg = config or load_config()
    guard = ip_guard or IpGuard()
    owned_router: MultiUpstreamRouter | None = None
    owned_radar: MarketRadar | None = None

    if service is None:
        hub_cfg = load_hub_config(cfg.hub_config_path)
        owned_router = MultiUpstreamRouter(hub_cfg)
        store = SmsStore(cfg.db_path)
        owned_radar = radar or MarketRadar(
            router=owned_router,
            store=store,
            plans=cfg.plans,
            refresh_interval_sec=cfg.rank_refresh_sec,
            log_jsonl_path=cfg.radar_log_path,
        )
        svc: HeroSmsService | MultiSmsService = MultiSmsService(
            router=owned_router,
            radar=owned_radar,
            store=store,
            plans=cfg.plans,
            usd_to_cny=cfg.usd_to_cny,
        )
        active_radar: MarketRadar | None = owned_radar
    else:
        svc = service
        active_radar = radar or getattr(service, "radar", None)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if owned_radar is not None:
            owned_radar.start()
        try:
            yield
        finally:
            if owned_radar is not None:
                owned_radar.stop()
            if owned_router is not None:
                owned_router.close()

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
        payload: dict[str, Any] = {
            "ok": True,
            "service": "hero-sms",
            "site_title": cfg.site_title,
            "plans_count": len(svc.plans),
        }
        if active_radar is not None:
            snap = active_radar.get_dashboard_snapshot()
            payload["radar"] = {
                "last_refreshed_at": snap["last_refreshed_at"],
                "last_refreshed_text": snap["last_refreshed_text"],
                "refresh_interval_sec": snap["refresh_interval_sec"],
                "funded_providers": [
                    b["provider"] for b in snap["balances"] if b.get("ok") and float(b.get("balance_cny") or 0) > 0
                ],
            }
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

    # 3 个业务路由使用同步 def（交由 Starlette 线程池执行），避免同步网络请求与线程锁阻塞主事件循环
    @app.post("/api/sms/acquire")
    def acquire(payload: CodeRequest, request: Request) -> dict[str, Any]:
        return _run_guarded(request, bucket="write", fn=lambda ip: svc.acquire(payload.code, client_ip=ip))

    @app.post("/api/sms/poll")
    def poll(payload: CodeRequest, request: Request) -> dict[str, Any]:
        return _run_guarded(request, bucket="poll", fn=lambda ip: svc.poll(payload.code, client_ip=ip))

    @app.post("/api/sms/swap")
    def swap(payload: CodeRequest, request: Request) -> dict[str, Any]:
        return _run_guarded(request, bucket="write", fn=lambda ip: svc.swap(payload.code, client_ip=ip))

    # 私密运营管理控制台（Fail-Closed：仅当 admin_path 合法 >=12 位时才注册，未配置则全 404）
    admin_slug = _sanitize_admin_path(cfg.admin_path)
    if admin_slug:
        def _guard_admin_request(request: Request, *, bucket: str = "write") -> str:
            client_ip = _extract_client_ip(request)
            guard.check(client_ip, bucket=bucket)
            return client_ip

        def _code_lock_for(clean_code: str) -> threading.Lock:
            pool = getattr(svc, "_code_locks", None)
            if pool is not None:
                return pool.get(clean_code)
            return svc._lock

        def _build_admin_key_payload(rec: RedeemCodeRecord) -> dict[str, Any]:
            acts = svc.store.list_activations_for_code(rec.code)
            plan = svc.plans.get(rec.plan_id)

            def _cname(cid: int) -> str:
                if plan is not None:
                    preset = plan.find_route(cid)
                    if preset is not None and preset.country_name:
                        return preset.country_name
                return f"国家 #{cid}"

            return _summarize_admin_code(
                rec,
                acts,
                plan_name=plan.name if plan else "",
                country_name_fn=_cname,
            )

        def _build_overview_response() -> dict[str, Any]:
            snap = active_radar.get_dashboard_snapshot() if active_radar is not None else _fallback_overview(svc)
            return {
                "ok": True,
                "overview": snap,
                "summary": svc.store.get_summary(),
                "win_stats_24h": svc.store.get_provider_win_stats(hours=24),
                "win_stats_7d": svc.store.get_provider_win_stats(hours=168),
                "provider_names": PROVIDER_DISPLAY_NAMES,
            }

        @app.get(f"/{admin_slug}")
        async def admin_revoke_page() -> FileResponse:
            if not STATIC_REVOKE.is_file():
                raise ServiceError(
                    "MISSING_STATIC",
                    "管理页面文件缺失，请确认 tools/hero_sms/static/revoke.html 已同步至服务器",
                    http_status=500,
                )
            return FileResponse(
                STATIC_REVOKE,
                media_type="text/html; charset=utf-8",
                headers={
                    "Cache-Control": "no-store",
                    "X-Robots-Tag": "noindex, nofollow",
                    "Referrer-Policy": "no-referrer",
                },
            )

        @app.get(f"/{admin_slug}/api/overview")
        def admin_overview(request: Request) -> JSONResponse:
            _guard_admin_request(request, bucket="poll")
            return JSONResponse(content=_build_overview_response(), headers={"Cache-Control": "no-store"})

        @app.post(f"/{admin_slug}/api/radar/refresh")
        def admin_radar_refresh(request: Request) -> JSONResponse:
            client_ip = _guard_admin_request(request, bucket="write")
            if active_radar is None:
                raise ServiceError("RADAR_DISABLED", "当前运行模式未启用多上游行情雷达", http_status=400)
            active_radar.refresh_once(persist_log=True)
            logger.info("[管理台] 手动刷新 7 上游行情与余额 ip=%s", client_ip)
            return JSONResponse(content=_build_overview_response(), headers={"Cache-Control": "no-store"})

        @app.post(f"/{admin_slug}/api/plan-settings")
        def admin_update_plan_settings(payload: AdminPlanSettingsRequest, request: Request) -> JSONResponse:
            client_ip = _guard_admin_request(request, bucket="write")
            plan_id = payload.plan_id.strip()
            if plan_id not in svc.plans:
                raise ServiceError("PLAN_NOT_FOUND", f"未找到商品套餐：{plan_id}", http_status=404)
            cleaned: list[str] = []
            for p in payload.allowed_providers:
                pid = str(p or "").strip().lower()
                if pid not in DISPOSABLE_PROVIDER_IDS:
                    raise ServiceError("INVALID_PROVIDER", f"不支持的上游来源：{pid}", http_status=400)
                if pid not in cleaned:
                    cleaned.append(pid)

            saved = svc.store.save_plan_override(
                plan_id,
                allowed_providers=cleaned,
                max_price_cny=round(float(payload.max_price_cny), 2),
            )
            if active_radar is not None:
                active_radar.recompute_plan_view(plan_id)
            logger.info(
                "[来源控制] plan=%s ip=%s max_cny=¥%.2f allowed=%s",
                plan_id,
                client_ip,
                saved.max_price_cny,
                ",".join(saved.allowed_providers) or "(全部关闭)",
            )
            return JSONResponse(
                content={
                    "ok": True,
                    "plan_id": saved.plan_id,
                    "allowed_providers": list(saved.allowed_providers),
                    "max_price_cny": saved.max_price_cny,
                    "overview": active_radar.get_dashboard_snapshot() if active_radar is not None else _fallback_overview(svc),
                },
                headers={"Cache-Control": "no-store"},
            )

        @app.get(f"/{admin_slug}/api/logs")
        def admin_market_logs(
            request: Request,
            plan_id: str = "",
            limit: int = 60,
            hours: int = 24,
        ) -> JSONResponse:
            _guard_admin_request(request, bucket="poll")
            clean_plan = str(plan_id or "").strip()
            snaps = svc.store.list_market_snapshots(plan_id=clean_plan, limit=max(1, min(200, int(limit))))
            for row in snaps:
                row["sampled_at_text"] = _fmt_epoch(int(row["sampled_at"]))
                row["theoretical_provider_name"] = PROVIDER_DISPLAY_NAMES.get(
                    row["theoretical_provider"], row["theoretical_provider"]
                )
                row["actionable_provider_name"] = PROVIDER_DISPLAY_NAMES.get(
                    row["actionable_provider"], row["actionable_provider"]
                )
            return JSONResponse(
                content={
                    "ok": True,
                    "hours": max(1, min(720, int(hours))),
                    "snapshots": snaps,
                    "win_stats": svc.store.get_provider_win_stats(hours=max(1, min(720, int(hours)))),
                    "provider_names": PROVIDER_DISPLAY_NAMES,
                    "plan_names": {pid: p.name for pid, p in svc.plans.items()},
                },
                headers={"Cache-Control": "no-store"},
            )

        @app.post(f"/{admin_slug}/api/gen")
        def admin_gen_codes(payload: AdminGenCodesRequest, request: Request) -> JSONResponse:
            client_ip = _guard_admin_request(request, bucket="write")
            plan = svc.plans.get(payload.plan_id.strip())
            if plan is None:
                raise ServiceError("PLAN_NOT_FOUND", f"未找到商品套餐：{payload.plan_id}", http_status=404)
            max_swaps = plan.default_max_swaps if payload.max_swaps is None else int(payload.max_swaps)
            codes = svc.store.create_codes(
                plan.plan_id,
                count=int(payload.count),
                prefix=plan.key_prefix,
                max_swaps=max_swaps,
                note=payload.note.strip(),
            )
            logger.info(
                "[发卡] plan=%s prefix=%s count=%d swaps=%d ip=%s note=%r",
                plan.plan_id,
                plan.key_prefix,
                len(codes),
                max_swaps,
                client_ip,
                payload.note.strip(),
            )
            return JSONResponse(
                content={
                    "ok": True,
                    "plan_id": plan.plan_id,
                    "plan_name": plan.name,
                    "prefix": plan.key_prefix,
                    "max_swaps": max_swaps,
                    "codes": codes,
                },
                headers={"Cache-Control": "no-store"},
            )

        @app.get(f"/{admin_slug}/api/inspect")
        def admin_inspect_code(request: Request, code: str = "") -> JSONResponse:
            _guard_admin_request(request, bucket="poll")
            clean_code = str(code or "").strip().upper()
            if not clean_code:
                raise ServiceError("EMPTY_CODE", "请输入要查询的卡密", http_status=400)
            rec = svc.store.get_code(clean_code)
            if rec is None:
                raise ServiceError("INVALID_CODE", f"未找到卡密：{clean_code}", http_status=404)
            return JSONResponse(
                content={"ok": True, "key": _build_admin_key_payload(rec)},
                headers={"Cache-Control": "no-store"},
            )

        @app.post(f"/{admin_slug}/api/note")
        def admin_save_note(payload: AdminNoteRequest, request: Request) -> JSONResponse:
            client_ip = _guard_admin_request(request, bucket="write")
            clean_code = str(payload.code or "").strip().upper()
            clean_note = str(payload.admin_note or "").strip()[:500]
            if not clean_code:
                raise ServiceError("EMPTY_CODE", "请输入要备注的卡密", http_status=400)
            if not clean_note:
                raise ServiceError("EMPTY_NOTE", "请先填写备注内容", http_status=400)
            with _code_lock_for(clean_code):
                try:
                    updated = svc.store.update_admin_note(clean_code, clean_note, append=True)
                except KeyError as exc:
                    raise ServiceError("INVALID_CODE", f"未找到卡密：{clean_code}", http_status=404) from exc
                except ValueError as exc:
                    raise ServiceError("EMPTY_NOTE", str(exc), http_status=400) from exc
                key_payload = _build_admin_key_payload(updated)
            logger.info("[备注] code=%s ip=%s status=%s note=%r", updated.code, client_ip, updated.status, clean_note)
            return JSONResponse(
                content={"ok": True, "key": key_payload},
                headers={"Cache-Control": "no-store"},
            )

        @app.post(f"/{admin_slug}/api/void")
        def admin_void_code(payload: AdminVoidRequest, request: Request) -> JSONResponse:
            client_ip = _guard_admin_request(request, bucket="write")
            clean_code = str(payload.code or "").strip().upper()
            if not clean_code:
                raise ServiceError("EMPTY_CODE", "请输入要作废的卡密", http_status=400)
            clean_reason = str(payload.reason or "").strip()[:120] or "售后退款作废"
            clean_note = str(payload.admin_note or "").strip()[:500]
            with _code_lock_for(clean_code):
                before = svc.store.get_code(clean_code)
                if before is None:
                    raise ServiceError("INVALID_CODE", f"未找到卡密：{clean_code}", http_status=404)
                already_voided = before.status == "voided"
                try:
                    updated = svc.store.void_code(
                        clean_code,
                        force=bool(payload.force),
                        reason=clean_reason,
                        admin_note=clean_note,
                    )
                except ValueError as exc:
                    raise ServiceError("VOID_GUARD_REJECTED", str(exc), http_status=409) from exc
                key_payload = _build_admin_key_payload(updated)
            logger.info(
                "[作废] code=%s ip=%s prev=%s force=%s reason=%s note=%r",
                updated.code,
                client_ip,
                before.status,
                bool(payload.force),
                updated.void_reason or clean_reason,
                clean_note,
            )
            return JSONResponse(
                content={
                    "ok": True,
                    "already_voided": already_voided,
                    "key": key_payload,
                },
                headers={"Cache-Control": "no-store"},
            )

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

    # 关闭 httpx/httpcore 与 uvicorn 普通访问日志（既消除 /poll 刷屏，也避免 URL 里的密钥出现在日志中）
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
    bind_host = host or cfg.host
    bind_port = int(port or cfg.port)
    logger.info("[启动] 接码服务已启动：http://%s:%d/", bind_host, bind_port)
    slug = _sanitize_admin_path(cfg.admin_path)
    if slug:
        logger.info("[启动] 私密运营管理台：http://%s:%d/%s", bind_host, bind_port, slug)
    uvicorn.run(
        app,
        host=bind_host,
        port=bind_port,
        log_level="warning",
        access_log=False,
    )


if __name__ == "__main__":
    run_server()
