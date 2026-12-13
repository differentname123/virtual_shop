# -*- coding: utf-8 -*-
"""纯净买家提货页与防暴力枚举限频路由（可挂载到前台网关，也可独立运行在独立提货域名端口）。"""
from __future__ import annotations

from collections import deque
from contextlib import asynccontextmanager
import hashlib
import hmac
import os
from pathlib import Path
import threading
import time
from typing import Any, Optional

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
import uvicorn

from catalog.store import ItemStore, ItemStoreProtocol, StoreError
from core.config_loader import load_fulfillment_config
from fulfillment.procurement import ProcurementEngine
from fulfillment.redeem import RedeemService, normalize_key_code
from fulfillment.schema import KeyStatus
from fulfillment.store import FulfillmentStoreProtocol, MongoFulfillmentStore

_GATEWAY_TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "gateway" / "templates"
_MANAGE_COOKIE_NAME = "vs_manage_auth"


class SlidingWindowRateLimiter:
    """
    轻量级有界内存滑动窗口 IP 限频器：
    - 防暴力撞库与恶意高频刷接口；
    - 维护最大追踪 IP 上限，避免高并发扫描导致内存无限膨胀（AGENTS.md 5.3）。
    """

    def __init__(self, *, max_requests: int = 12, window_seconds: int = 60, max_tracked_ips: int = 5000) -> None:
        self.max_requests = max(2, int(max_requests))
        self.window_seconds = max(5, int(window_seconds))
        self.max_tracked_ips = max(100, int(max_tracked_ips))
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, ip: str, *, now: Optional[float] = None) -> tuple[bool, int]:
        """返回 (是否放行, 需等待秒数)。"""
        key = str(ip or "unknown").strip() or "unknown"
        ts = time.monotonic() if now is None else float(now)
        cutoff = ts - self.window_seconds

        with self._lock:
            if len(self._buckets) >= self.max_tracked_ips and key not in self._buckets:
                # 清理已过期的旧 IP 桶，保证内存有界
                stale = [k for k, q in self._buckets.items() if not q or q[-1] <= cutoff]
                for k in stale:
                    del self._buckets[k]
                if len(self._buckets) >= self.max_tracked_ips:
                    oldest_key = next(iter(self._buckets))
                    del self._buckets[oldest_key]

            bucket = self._buckets.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                retry_after = max(1, int(self.window_seconds - (ts - bucket[0])) + 1)
                return False, retry_after
            bucket.append(ts)
            return True, 0


def _extract_client_ip(request: Request) -> str:
    xff = str(request.headers.get("x-forwarded-for") or "").strip()
    if xff:
        return xff.split(",", 1)[0].strip()
    if request.client and request.client.host:
        return str(request.client.host)
    return "unknown"


def mount_redeem_routes(
    app: FastAPI,
    redeem_service: RedeemService,
    *,
    rate_limit_per_min: Optional[int] = None,
    support_contact: Optional[str] = None,
    manage_password: Optional[str] = None,
) -> SlidingWindowRateLimiter:
    """将纯净提货页 `/get`、`/api/redeem*` 及受密码保护的密钥表维护页 `/manage` 挂载到任意 FastAPI 实例。"""
    cfg = load_fulfillment_config()
    resolved_limit = (
        int(rate_limit_per_min)
        if rate_limit_per_min is not None
        else int(cfg.get("rate_limit_per_min") or 12)
    )
    limiter = SlidingWindowRateLimiter(max_requests=resolved_limit, window_seconds=60)
    login_limiter = SlidingWindowRateLimiter(max_requests=10, window_seconds=60)
    templates = Jinja2Templates(directory=str(_GATEWAY_TEMPLATES_DIR))

    def _get_support_contact() -> str:
        if support_contact is not None:
            return support_contact
        return str(load_fulfillment_config().get("support_contact") or "").strip()

    def _get_manage_password() -> str:
        if manage_password is not None:
            return str(manage_password).strip()
        env_pwd = str(os.environ.get("VIRTUAL_SHOP_MANAGE_PASSWORD") or "").strip()
        if env_pwd:
            return env_pwd
        return str(load_fulfillment_config().get("manage_password") or "").strip()

    def _cookie_token_for(pwd: str) -> str:
        return hmac.new(pwd.encode("utf-8"), b"virtual_shop_manage_session_v1", hashlib.sha256).hexdigest()

    def _is_manage_authed(request: Request) -> tuple[bool, bool]:
        """返回 (已配置密码, 当前请求已鉴权)。未配置密码严格 Fail-Closed 拒绝访问。"""
        pwd = _get_manage_password()
        if not pwd:
            return False, False
        header_pwd = str(request.headers.get("x-manage-password") or "").strip()
        if header_pwd and hmac.compare_digest(header_pwd, pwd):
            return True, True
        cookie_val = str(request.cookies.get(_MANAGE_COOKIE_NAME) or "").strip()
        if cookie_val and hmac.compare_digest(cookie_val, _cookie_token_for(pwd)):
            return True, True
        return True, False

    @app.get("/get", response_class=HTMLResponse)
    async def redeem_page(request: Request, k: str = "") -> HTMLResponse:
        initial_key = normalize_key_code(k) if k else ""
        resp = templates.TemplateResponse(
            request=request,
            name="redeem.html",
            context={
                "initial_key": initial_key,
                "support_contact": _get_support_contact(),
            },
        )
        # 提货页禁止搜索引擎收录，保护买家隐私与平台合规隔离
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        return resp

    @app.get("/api/redeem/preview")
    async def redeem_preview_api(request: Request, k: str = "") -> JSONResponse:
        ip = _extract_client_ip(request)
        allowed, retry_after = limiter.allow(ip)
        if not allowed:
            return JSONResponse(
                {
                    "ok": False,
                    "code": "RATE_LIMITED",
                    "message": f"查询过于频繁，请 {retry_after} 秒后再试。",
                },
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )
        try:
            res = redeem_service.preview_key(k)
        except StoreError:
            return JSONResponse(
                {"ok": False, "code": "SERVICE_UNAVAILABLE", "message": "提货服务暂时繁忙，请稍后重试。"},
                status_code=503,
            )
        return JSONResponse(res, status_code=200)

    @app.post("/api/redeem")
    async def redeem_submit_api(request: Request) -> JSONResponse:
        ip = _extract_client_ip(request)
        allowed, retry_after = limiter.allow(ip)
        if not allowed:
            return JSONResponse(
                {
                    "ok": False,
                    "code": "RATE_LIMITED",
                    "message": f"操作过于频繁，请 {retry_after} 秒后再试。",
                },
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )

        try:
            payload = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "code": "BAD_REQUEST", "message": "请求格式错误"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"ok": False, "code": "BAD_REQUEST", "message": "请求参数无效"}, status_code=400)

        raw_key = str(payload.get("key_code") or payload.get("k") or "").strip()
        buyer_input = payload.get("buyer_input")
        if buyer_input is not None and not isinstance(buyer_input, dict):
            return JSONResponse({"ok": False, "code": "BAD_REQUEST", "message": "附加表单格式无效"}, status_code=400)

        try:
            res = redeem_service.redeem_key(raw_key, client_ip=ip, buyer_input=buyer_input)
        except StoreError:
            return JSONResponse(
                {"ok": False, "code": "SERVICE_UNAVAILABLE", "message": "提货服务暂时繁忙，请稍后重试。"},
                status_code=503,
            )
        return JSONResponse(res, status_code=200)

    # ---------------- 极简受密码保护的 redeem_keys 改表入口（手机/电脑通用） ----------------

    @app.get("/manage", response_class=HTMLResponse)
    async def manage_page(request: Request) -> HTMLResponse:
        configured, authed = _is_manage_authed(request)
        resp = templates.TemplateResponse(
            request=request,
            name="manage.html",
            context={"configured": configured, "authenticated": authed},
            status_code=200 if configured else 503,
        )
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        return resp

    @app.post("/api/manage/login")
    async def manage_login_api(request: Request) -> JSONResponse:
        ip = _extract_client_ip(request)
        allowed, retry_after = login_limiter.allow(ip)
        if not allowed:
            return JSONResponse(
                {"ok": False, "error": f"尝试过于频繁，请 {retry_after} 秒后再试"},
                status_code=429,
            )
        pwd = _get_manage_password()
        if not pwd:
            return JSONResponse({"ok": False, "error": "服务端未配置管理密码 manage_password"}, status_code=503)
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "请求格式错误"}, status_code=400)
        submitted = str((body or {}).get("password") or "").strip()
        if not submitted or not hmac.compare_digest(submitted, pwd):
            return JSONResponse({"ok": False, "error": "管理密码错误"}, status_code=401)
        resp = JSONResponse({"ok": True})
        resp.set_cookie(
            key=_MANAGE_COOKIE_NAME,
            value=_cookie_token_for(pwd),
            httponly=True,
            samesite="lax",
            max_age=86400 * 30,
        )
        return resp

    @app.post("/api/manage/logout")
    async def manage_logout_api() -> JSONResponse:
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(_MANAGE_COOKIE_NAME)
        return resp

    @app.get("/api/manage/keys")
    async def manage_list_keys_api(request: Request, status: str = "", q: str = "", limit: int = 80) -> JSONResponse:
        configured, authed = _is_manage_authed(request)
        if not configured:
            return JSONResponse({"ok": False, "error": "服务端未配置管理密码"}, status_code=503)
        if not authed:
            return JSONResponse({"ok": False, "error": "未登录"}, status_code=401)
        keys = redeem_service.store.list_keys(
            status=status.strip() or None,
            q=q.strip() or None,
            limit=min(max(1, int(limit or 80)), 200),
        )
        title_cache: dict[str, str] = {}
        links_cache: dict[str, list[str]] = {}
        rows: list[dict[str, Any]] = []
        for k in keys:
            pid = k.product_id
            if pid not in title_cache:
                item = redeem_service.item_store.get_by_slug(pid)
                title_cache[pid] = item.title if item else pid
                links_cache[pid] = redeem_service._build_retail_assist_links(pid)
            rows.append(
                {
                    "key_code": k.key_code,
                    "product_id": pid,
                    "product_title": title_cache[pid],
                    "status": k.status.value,
                    "buyer_input": k.buyer_input,
                    "delivery_payload": k.delivery_payload,
                    "note": k.note,
                    "retail_links": links_cache[pid],
                    "created_at": k.created_at.isoformat(),
                    "redeemed_at": k.redeemed_at.isoformat() if k.redeemed_at else "",
                }
            )
        return JSONResponse({"ok": True, "keys": rows})

    @app.post("/api/manage/keys/update")
    async def manage_update_key_api(request: Request) -> JSONResponse:
        configured, authed = _is_manage_authed(request)
        if not configured:
            return JSONResponse({"ok": False, "error": "服务端未配置管理密码"}, status_code=503)
        if not authed:
            return JSONResponse({"ok": False, "error": "未登录"}, status_code=401)
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "请求格式错误"}, status_code=400)
        code = normalize_key_code(str((body or {}).get("key_code") or ""))
        status_raw = str((body or {}).get("status") or "").strip().upper()
        payload = str((body or {}).get("delivery_payload") or "")
        note = str((body or {}).get("note") or "").strip()
        if not code:
            return JSONResponse({"ok": False, "error": "key_code 不能为空"}, status_code=400)
        if status_raw:
            try:
                KeyStatus(status_raw)
            except ValueError:
                return JSONResponse({"ok": False, "error": f"无效状态: {status_raw}"}, status_code=400)
        if status_raw == KeyStatus.DELIVERED.value and not payload.strip():
            return JSONResponse({"ok": False, "error": "设为 DELIVERED 前请先填写要交付给买家的卡密内容"}, status_code=400)
        updated = redeem_service.store.admin_update_key(
            code,
            status=status_raw or None,
            delivery_payload=payload,
            note=note,
        )
        if updated is None:
            return JSONResponse({"ok": False, "error": f"未找到密钥 {code}"}, status_code=404)
        return JSONResponse(
            {
                "ok": True,
                "key": {
                    "key_code": updated.key_code,
                    "status": updated.status.value,
                    "delivery_payload": updated.delivery_payload,
                    "note": updated.note,
                },
            }
        )

    @app.post("/api/manage/test-wechat")
    async def manage_test_wechat_api(request: Request) -> JSONResponse:
        configured, authed = _is_manage_authed(request)
        if not configured:
            return JSONResponse({"ok": False, "error": "服务端未配置管理密码"}, status_code=503)
        if not authed:
            return JSONResponse({"ok": False, "error": "未登录"}, status_code=401)
        ok, msg = redeem_service.notifier.send_test()
        return JSONResponse({"ok": ok, "message": msg}, status_code=200 if ok else 400)

    return limiter


def create_redeem_app(
    *,
    fulfillment_store: Optional[FulfillmentStoreProtocol] = None,
    item_store: Optional[ItemStoreProtocol] = None,
    redeem_service: Optional[RedeemService] = None,
    rate_limit_per_min: Optional[int] = None,
    support_contact: Optional[str] = None,
    manage_password: Optional[str] = None,
) -> FastAPI:
    """
    创建完全独立的纯净提货站点应用（可单独绑定独立域名如 get.xxx.com，不含任何商城导航或外链）。
    """
    owned_ff: Optional[MongoFulfillmentStore] = None
    owned_items: Optional[ItemStore] = None

    active_service = redeem_service
    active_ff = fulfillment_store
    active_items = item_store

    if active_service is None:
        if active_ff is None:
            owned_ff = MongoFulfillmentStore()
            active_ff = owned_ff
        if active_items is None:
            owned_items = ItemStore()
            active_items = owned_items
        engine = ProcurementEngine(active_ff)
        active_service = RedeemService(active_ff, active_items, engine)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            if owned_ff is not None:
                owned_ff.close()
            if owned_items is not None:
                owned_items.close()

    app = FastAPI(title="自助提货中心", lifespan=lifespan)
    mount_redeem_routes(
        app,
        active_service,
        rate_limit_per_min=rate_limit_per_min,
        support_contact=support_contact,
        manage_password=manage_password,
    )

    @app.get("/", response_class=HTMLResponse)
    async def root_redeem(request: Request, k: str = "") -> HTMLResponse:
        # 独立提货域名根路径直接展示提货页，无任何多余跳转或导航
        templates = Jinja2Templates(directory=str(_GATEWAY_TEMPLATES_DIR))
        resp = templates.TemplateResponse(
            request=request,
            name="redeem.html",
            context={
                "initial_key": normalize_key_code(k) if k else "",
                "support_contact": (
                    support_contact
                    if support_contact is not None
                    else str(load_fulfillment_config().get("support_contact") or "").strip()
                ),
            },
        )
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        return resp

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        try:
            active_service.store.ping()
            return JSONResponse({"status": "ok"}, status_code=200)
        except StoreError:
            return JSONResponse({"status": "degraded"}, status_code=503)

    return app


if __name__ == "__main__":
    host = os.environ.get("VIRTUAL_SHOP_REDEEM_HOST", "127.0.0.1")
    port = int(os.environ.get("VIRTUAL_SHOP_REDEEM_PORT", "8891"))
    display_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    print(f"[redeem] 独立纯净提货服务：http://{display_host}:{port}/get")
    uvicorn.run(create_redeem_app(), host=host, port=port)
