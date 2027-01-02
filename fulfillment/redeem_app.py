# -*- coding: utf-8 -*-
"""纯净买家提货页 `/get` 与受口令保护的一站式手机管理端 `/manage`（薄 HTTP 壳，全部业务委托 RedeemService & FulfillmentOpsService）。"""
from __future__ import annotations

from collections import deque
from contextlib import asynccontextmanager
import hashlib
import hmac
import ipaddress
import os
from pathlib import Path
import threading
import time
from typing import Any, Mapping, Optional
from urllib.parse import urlsplit, urlunsplit

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.templating import Jinja2Templates
import anyio
import uvicorn

from catalog.store import ItemStore, ItemStoreProtocol, StoreError
from core.config_loader import load_fulfillment_config
from core.media_store import MAX_IMAGE_BYTES, resolve_safe_media_file, validate_and_save_image
from fulfillment.ops import FulfillmentOpsService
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
    - 维护最大追踪 IP 上限，避免内存无限膨胀（AGENTS.md 5.3）。
    """

    def __init__(self, *, max_requests: int = 20, window_seconds: int = 60, max_tracked_ips: int = 5000) -> None:
        self.max_requests = max(2, int(max_requests))
        self.window_seconds = max(5, int(window_seconds))
        self.max_tracked_ips = max(100, int(max_tracked_ips))
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, ip: str, *, now: Optional[float] = None) -> tuple[bool, int]:
        key = str(ip or "unknown").strip() or "unknown"
        ts = time.monotonic() if now is None else float(now)
        cutoff = ts - self.window_seconds

        with self._lock:
            if len(self._buckets) >= self.max_tracked_ips and key not in self._buckets:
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


def _adapt_local_action_url_for_request(action_url: str, request: Request) -> str:
    """
    同 WiFi 局域网体验适配：
    当商品的 action_url_template 配置为本机回环测试地址（如 http://127.0.0.1:8895/?card=...），
    且买家通过局域网 IP（如 http://192.168.0.102:8888/get）访问时，自动将跳转主机替换为当前局域网 IP，
    让手机点击「前往在线使用 ↗」能正常打开同一台电脑上的白标核验页；公网域名地址完全保持原样。
    """
    raw = str(action_url or "").strip()
    if not raw:
        return ""
    parsed = urlsplit(raw)
    target_host = (parsed.hostname or "").strip().lower()
    if target_host not in ("127.0.0.1", "localhost"):
        return raw
    req_host = (request.url.hostname or "").strip()
    if not req_host or req_host.lower() in ("127.0.0.1", "localhost", "::1", "testserver"):
        return raw
    try:
        ip_obj = ipaddress.ip_address(req_host)
        if not ip_obj.is_private:
            return raw
    except ValueError:
        return raw
    netloc = f"{req_host}:{parsed.port}" if parsed.port else req_host
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


def mount_redeem_routes(
    app: FastAPI,
    redeem_service: RedeemService,
    *,
    rate_limit_per_min: Optional[int] = None,
    support_contact: Optional[str] = None,
    manage_password: Optional[str] = None,
    autopilot: Optional[Any] = None,
) -> SlidingWindowRateLimiter:
    """挂载纯净买家提货页 `/get` 与一站式手机/电脑管理端 `/manage`（全部业务单一真源委托给 ops）。"""
    cfg = load_fulfillment_config()
    resolved_limit = (
        int(rate_limit_per_min)
        if rate_limit_per_min is not None
        else int(cfg.get("rate_limit_per_min") or 20)
    )
    limiter = SlidingWindowRateLimiter(max_requests=resolved_limit, window_seconds=60)
    login_limiter = SlidingWindowRateLimiter(max_requests=10, window_seconds=60)
    templates = Jinja2Templates(directory=str(_GATEWAY_TEMPLATES_DIR))
    ops = FulfillmentOpsService(
        redeem_service.store,
        redeem_service.item_store,
        redeem_service=redeem_service,
        procurement=redeem_service.procurement,
        notifier=redeem_service.notifier,
        autopilot=autopilot,
    )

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

    def _is_explicit_local_no_auth(request: Request) -> bool:
        """
        仅当显式开启本地开发免密环境变量（VIRTUAL_SHOP_MANAGE_LOCAL_NO_AUTH=1）、
        且请求严格来自本机回环（127.0.0.1 / ::1）且无代理转发头（X-Forwarded-For）时才跳过口令。
        默认关闭（Fail-Closed），公网与局域网始终强制校验管理口令。
        """
        if str(os.environ.get("VIRTUAL_SHOP_MANAGE_LOCAL_NO_AUTH") or "").strip().lower() not in ("1", "true", "yes"):
            return False
        if str(request.headers.get("x-forwarded-for") or "").strip():
            return False
        host = str(request.client.host) if (request.client and request.client.host) else ""
        return host in ("127.0.0.1", "::1")

    def _auth_guard(request: Request) -> Optional[JSONResponse]:
        """管理接口统一 Fail-Closed 鉴权守卫：未设密码 503，未登录 401，通过返回 None。"""
        if _is_explicit_local_no_auth(request):
            return None
        pwd = _get_manage_password()
        if not pwd:
            return JSONResponse({"ok": False, "error": "服务端未配置管理密码 manage_password"}, status_code=503)
        header_pwd = str(request.headers.get("x-manage-password") or "").strip()
        if header_pwd and hmac.compare_digest(header_pwd, pwd):
            return None
        cookie_val = str(request.cookies.get(_MANAGE_COOKIE_NAME) or "").strip()
        if cookie_val and hmac.compare_digest(cookie_val, _cookie_token_for(pwd)):
            return None
        return JSONResponse({"ok": False, "error": "未登录或口令已失效"}, status_code=401)

    # ---------------- 买家纯净提货页与接口 ----------------

    @app.get("/get", response_class=HTMLResponse)
    async def redeem_page(request: Request, k: str = "") -> HTMLResponse:
        initial_key = normalize_key_code(k) if k else ""
        resp = templates.TemplateResponse(
            request=request,
            name="redeem.html",
            context={"initial_key": initial_key, "support_contact": _get_support_contact()},
        )
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        return resp

    @app.get("/api/redeem/preview")
    async def redeem_preview_api(request: Request, k: str = "") -> JSONResponse:
        allowed, retry_after = limiter.allow(_extract_client_ip(request))
        if not allowed:
            return JSONResponse(
                {"ok": False, "code": "RATE_LIMITED", "message": f"查询过于频繁，请 {retry_after} 秒后再试。"},
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )
        try:
            res = await anyio.to_thread.run_sync(redeem_service.preview_key, k)
        except StoreError:
            return JSONResponse(
                {"ok": False, "code": "SERVICE_UNAVAILABLE", "message": "提货服务暂时繁忙，请稍后重试。"},
                status_code=503,
            )
        if isinstance(res, dict) and res.get("action_url"):
            res = dict(res)
            res["action_url"] = _adapt_local_action_url_for_request(str(res["action_url"]), request)
        return JSONResponse(res, status_code=200)

    @app.post("/api/redeem")
    async def redeem_submit_api(request: Request) -> JSONResponse:
        ip = _extract_client_ip(request)
        allowed, retry_after = limiter.allow(ip)
        if not allowed:
            return JSONResponse(
                {"ok": False, "code": "RATE_LIMITED", "message": f"操作过于频繁，请 {retry_after} 秒后再试。"},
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
            res = await anyio.to_thread.run_sync(
                lambda: redeem_service.redeem_key(raw_key, client_ip=ip, buyer_input=buyer_input)
            )
        except StoreError:
            return JSONResponse(
                {"ok": False, "code": "SERVICE_UNAVAILABLE", "message": "提货服务暂时繁忙，请稍后重试。"},
                status_code=503,
            )
        if isinstance(res, dict) and res.get("action_url"):
            res = dict(res)
            res["action_url"] = _adapt_local_action_url_for_request(str(res["action_url"]), request)
        return JSONResponse(res, status_code=200)

    # ---------------- 一站式手机/电脑管理端 `/manage`（严格口令保护） ----------------

    @app.get("/manage", response_class=HTMLResponse)
    async def manage_page(request: Request) -> HTMLResponse:
        local_bypass = _is_explicit_local_no_auth(request)
        pwd = _get_manage_password()
        configured = bool(pwd) or local_bypass
        authed = local_bypass or (configured and (_auth_guard(request) is None))
        resp = templates.TemplateResponse(
            request=request,
            name="manage.html",
            context={"configured": configured, "authenticated": authed, "local_no_auth": local_bypass},
            status_code=200 if configured else 503,
        )
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        return resp

    @app.post("/api/manage/login")
    async def manage_login_api(request: Request) -> JSONResponse:
        allowed, retry_after = login_limiter.allow(_extract_client_ip(request))
        if not allowed:
            return JSONResponse({"ok": False, "error": f"尝试过于频繁，请 {retry_after} 秒后再试"}, status_code=429)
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

    @app.get("/api/manage/summary")
    async def manage_summary_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        return JSONResponse({"ok": True, **ops.get_dashboard_summary()})

    @app.get("/api/manage/network/public-ip")
    async def manage_public_ip_api(request: Request, refresh: int = 0) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        res = await anyio.to_thread.run_sync(lambda: ops.get_outbound_public_ip(force_refresh=bool(refresh)))
        return JSONResponse(res, status_code=200)

    # ---- 密钥与发货 ----
    @app.get("/api/manage/keys")
    async def manage_list_keys_api(request: Request, status: str = "", product_id: str = "", q: str = "", limit: int = 80) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        rows = ops.list_keys_enriched(status=status, product_id=product_id, q=q, limit=limit)
        return JSONResponse({"ok": True, "keys": rows})

    @app.post("/api/manage/keys/deliver")
    async def manage_deliver_key_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            ok, msg, key_info = ops.deliver_key(
                str((body or {}).get("key_code") or ""),
                str((body or {}).get("delivery_payload") or ""),
                note=str((body or {}).get("note") or ""),
            )
            return JSONResponse({"ok": ok, "message": msg, "key": key_info}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/keys/deliver-ldxp")
    async def manage_deliver_ldxp_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            ok, msg, key_info = await anyio.to_thread.run_sync(
                lambda: ops.deliver_key_from_ldxp(
                    str((body or {}).get("key_code") or ""),
                    str((body or {}).get("trade_no") or ""),
                )
            )
            return JSONResponse({"ok": ok, "message": msg, "key": key_info}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/keys/void")
    async def manage_void_key_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            ok, msg, status = ops.void_key(
                str((body or {}).get("key_code") or ""),
                reason=str((body or {}).get("reason") or "手机端作废"),
            )
            return JSONResponse({"ok": ok, "message": msg, "status": status}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/keys/reconcile")
    async def manage_reconcile_key_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = await anyio.to_thread.run_sync(
                lambda: ops.reconcile_locked_key(
                    str((body or {}).get("key_code") or ""),
                    auto_unlock=bool((body or {}).get("auto_unlock", False)),
                )
            )
            return JSONResponse(res, status_code=200)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/keys/reset-lock")
    async def manage_reset_lock_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            ok, msg, status = await anyio.to_thread.run_sync(
                lambda: ops.reset_stuck_lock(
                    str((body or {}).get("key_code") or ""),
                    note=str((body or {}).get("note") or ""),
                    force_manual_confirmed=bool((body or {}).get("force_manual_confirmed", False)),
                )
            )
            return JSONResponse({"ok": ok, "message": msg, "error": "" if ok else msg, "status": status}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/autopilot/run")
    async def manage_autopilot_run_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            try:
                body = await request.json()
            except Exception:
                body = {}
            scope = str((body or {}).get("scope") or "all").strip()
            res = await anyio.to_thread.run_sync(lambda: ops.run_autopilot_once(scope=scope))
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/keys/update")
    async def manage_update_key_compat_api(request: Request) -> JSONResponse:
        """兼容旧调用入口，内部按显式意图严格防呆分流（绝不允许把 DELIVERED 降级回 UNUSED/VOIDED）。"""
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "请求格式错误"}, status_code=400)
        code = str((body or {}).get("key_code") or "").strip()
        target_status = str((body or {}).get("status") or KeyStatus.DELIVERED.value).strip().upper()
        payload = str((body or {}).get("delivery_payload") or "")
        note = str((body or {}).get("note") or "").strip()

        if target_status == KeyStatus.DELIVERED.value:
            ok, msg, key_info = ops.deliver_key(code, payload, note=note)
            return JSONResponse({"ok": ok, "message": msg, "error": "" if ok else msg, "key": key_info}, status_code=200 if ok else 400)
        if target_status == KeyStatus.VOIDED.value:
            ok, msg, st = ops.void_key(code, reason=note)
            return JSONResponse({"ok": ok, "message": msg, "error": "" if ok else msg, "key": {"key_code": normalize_key_code(code), "status": st}}, status_code=200 if ok else 400)
        if target_status == KeyStatus.UNUSED.value:
            ok, msg, st = ops.reset_stuck_lock(code, note=note)
            return JSONResponse({"ok": ok, "message": msg, "error": "" if ok else msg, "key": {"key_code": normalize_key_code(code), "status": st}}, status_code=200 if ok else 400)
        return JSONResponse({"ok": False, "error": f"不允许手工直接将状态设为 {target_status}"}, status_code=400)

    @app.post("/api/manage/keys/generate")
    async def manage_generate_keys_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = ops.generate_keys(
                product_id=str((body or {}).get("product_id") or "").strip(),
                count=int((body or {}).get("count") or 1),
                channel=str((body or {}).get("channel") or "").strip(),
                batch_id=str((body or {}).get("batch_id") or "").strip(),
            )
            return JSONResponse({"ok": True, **res})
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    # ---- 商品与货源管理 ----
    @app.get("/api/manage/products")
    async def manage_products_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        return JSONResponse({"ok": True, "products": ops.list_products_with_stats()})

    @app.post("/api/manage/products/save")
    async def manage_save_product_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            if not isinstance(body, Mapping):
                return JSONResponse({"ok": False, "error": "参数格式错误"}, status_code=400)
            ok, msg, info = ops.save_product(body)
            return JSONResponse({"ok": ok, "message": msg, "error": "" if ok else msg, "product": info}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/products/toggle")
    async def manage_toggle_product_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            ok, msg = ops.toggle_product(str((body or {}).get("slug") or ""), bool((body or {}).get("enabled", False)))
            return JSONResponse({"ok": ok, "message": msg, "error": "" if ok else msg}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/products/delete")
    async def manage_delete_product_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            ok, msg = ops.delete_product(str((body or {}).get("slug") or ""))
            return JSONResponse({"ok": ok, "message": msg, "error": "" if ok else msg}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/sources/save")
    async def manage_save_source_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            ok, msg, binding = ops.save_source_binding(body or {})
            return JSONResponse({"ok": ok, "message": msg, "error": "" if ok else msg, "binding": binding}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @app.post("/api/manage/sources/toggle")
    async def manage_toggle_source_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            ok, msg, binding = ops.toggle_source_binding(
                str((body or {}).get("binding_id") or ""),
                bool((body or {}).get("enabled", True)),
            )
            return JSONResponse({"ok": ok, "message": msg, "binding": binding}, status_code=200 if ok else 404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/sources/delete")
    async def manage_delete_source_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            ok, msg = ops.delete_source_binding(str((body or {}).get("binding_id") or ""))
            return JSONResponse({"ok": ok, "message": msg}, status_code=200 if ok else 404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/sources/test-quote")
    async def manage_test_quote_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            ok, msg, quote = await anyio.to_thread.run_sync(
                ops.test_binding_quote, str((body or {}).get("binding_id") or "")
            )
            return JSONResponse({"ok": ok, "message": msg, "quote": quote}, status_code=200 if ok else 404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/sources/reorder")
    async def manage_reorder_sources_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            ok, msg = ops.reorder_source_bindings(
                str((body or {}).get("product_id") or ""),
                list((body or {}).get("binding_ids") or []),
            )
            return JSONResponse({"ok": ok, "message": msg}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @app.post("/api/manage/products/test-quotes")
    async def manage_product_test_quotes_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = await anyio.to_thread.run_sync(
                ops.test_product_quotes, str((body or {}).get("product_id") or "")
            )
            return JSONResponse(res, status_code=200)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/products/dry-run")
    async def manage_product_dry_run_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = await anyio.to_thread.run_sync(
                ops.dry_run_product, str((body or {}).get("product_id") or "")
            )
            return JSONResponse(res, status_code=200)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/media/upload")
    async def manage_upload_media_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            cl_header = str(request.headers.get("content-length") or "").strip()
            if cl_header.isdigit() and int(cl_header) > MAX_IMAGE_BYTES + 1024:
                return JSONResponse({"ok": False, "error": "单张图片不能超过 5 MB"}, status_code=413)
            raw_bytes = await request.body()
            url, mime, size = await anyio.to_thread.run_sync(validate_and_save_image, raw_bytes)
            return JSONResponse({"ok": True, "url": url, "content_type": mime, "size": size}, status_code=200)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"图片上传失败：{exc}"}, status_code=500)

    @app.get("/api/manage/orders")
    async def manage_list_orders_api(
        request: Request,
        product_id: str = "",
        request_id: str = "",
        status: str = "",
        limit: int = 60,
    ) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        rows = ops.list_orders_enriched(product_id=product_id, request_id=request_id, status=status, limit=limit)
        return JSONResponse({"ok": True, "orders": rows})

    # ---- 上游供货商账户管理（配置密钥 & 测余额保活 & 浏览目录） ----
    @app.get("/api/manage/upstreams")
    async def manage_upstreams_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        return JSONResponse({"ok": True, "upstreams": ops.list_upstreams_masked()})

    @app.post("/api/manage/upstreams/save")
    async def manage_save_upstream_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            if not isinstance(body, Mapping):
                return JSONResponse({"ok": False, "error": "参数格式错误"}, status_code=400)
            ok, msg = ops.save_upstream(str(body.get("upstream_id") or ""), body, delete=False)
            return JSONResponse({"ok": ok, "message": msg, "error": "" if ok else msg}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @app.post("/api/manage/upstreams/delete")
    async def manage_delete_upstream_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            ok, msg = ops.save_upstream(str((body or {}).get("upstream_id") or ""), {}, delete=True)
            return JSONResponse({"ok": ok, "message": msg, "error": "" if ok else msg}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @app.post("/api/manage/upstreams/test-balance")
    async def manage_test_upstream_balance_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            ok, msg, bal = await anyio.to_thread.run_sync(
                ops.test_upstream_balance, str((body or {}).get("upstream_id") or "")
            )
            return JSONResponse({"ok": ok, "message": msg, "balance": bal}, status_code=200)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/upstreams/catalog")
    async def manage_upstream_catalog_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = await anyio.to_thread.run_sync(
                lambda: ops.fetch_upstream_catalog(
                    str((body or {}).get("upstream_id") or ""),
                    keyword=str((body or {}).get("keyword") or ""),
                    limit=int((body or {}).get("limit") or 100),
                )
            )
            return JSONResponse(res, status_code=200)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/upstreams/inspect-sku")
    async def manage_upstream_inspect_sku_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = await anyio.to_thread.run_sync(
                lambda: ops.inspect_upstream_sku(
                    str((body or {}).get("upstream_id") or ""),
                    str((body or {}).get("remote_sku_id") or ""),
                )
            )
            return JSONResponse(res, status_code=200)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    # ---- 下游收款多平台 × 多账号管理（16688 / 链动小铺，与上游供货对称隔离） ----
    @app.get("/api/manage/channels")
    async def manage_channels_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        accounts = ops.list_downstream_accounts()
        return JSONResponse({
            "ok": True,
            "platforms": ops.list_downstream_platforms(),
            "accounts": accounts,
            "channels": accounts,
        })

    @app.post("/api/manage/channels/save")
    async def manage_channel_save_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            if not isinstance(body, Mapping):
                return JSONResponse({"ok": False, "error": "参数格式错误"}, status_code=400)
            ok, msg, info = ops.save_downstream_account(str(body.get("account_id") or ""), body, delete=False)
            return JSONResponse({"ok": ok, "message": msg, "error": "" if ok else msg, "account": info}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @app.post("/api/manage/channels/delete")
    async def manage_channel_delete_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            ok, msg, _ = ops.save_downstream_account(str((body or {}).get("account_id") or ""), {}, delete=True)
            return JSONResponse({"ok": ok, "message": msg, "error": "" if ok else msg}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @app.post("/api/manage/channels/inspect")
    async def manage_channel_inspect_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            target_id = str((body or {}).get("account_id") or (body or {}).get("platform") or "")
            force_refresh = bool((body or {}).get("force_refresh", False))
            res = await anyio.to_thread.run_sync(
                lambda: ops.inspect_downstream_account(target_id, force_refresh=force_refresh)
            )
            return JSONResponse(res, status_code=200)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/channels/login")
    async def manage_channel_login_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = ops.start_downstream_account_login(str((body or {}).get("account_id") or ""))
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.get("/api/manage/channels/login-status")
    async def manage_channel_login_status_api(request: Request, account_id: str = "") -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        return JSONResponse(ops.get_downstream_account_login_status(account_id))

    @app.post("/api/manage/channels/login-cancel")
    async def manage_channel_login_cancel_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = ops.cancel_downstream_account_login(str((body or {}).get("account_id") or ""))
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/channels/refresh-auth")
    async def manage_channel_refresh_auth_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = await anyio.to_thread.run_sync(
                ops.refresh_downstream_account_auth, str((body or {}).get("account_id") or "")
            )
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/channels/goods-status")
    async def manage_channel_goods_status_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = await anyio.to_thread.run_sync(
                lambda: ops.set_downstream_goods_status(
                    str((body or {}).get("account_id") or ""),
                    str((body or {}).get("goods_id") or ""),
                    bool((body or {}).get("on_shelf", False)),
                )
            )
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/channels/push-keys")
    async def manage_channel_push_keys_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = await anyio.to_thread.run_sync(
                lambda: ops.push_keys_to_downstream_goods(
                    product_id=str((body or {}).get("product_id") or ""),
                    account_id=str((body or {}).get("account_id") or ""),
                    goods_id=str((body or {}).get("goods_id") or ""),
                    count=int((body or {}).get("count") or 5),
                    channel=str((body or {}).get("channel") or ""),
                    batch_id=str((body or {}).get("batch_id") or ""),
                )
            )
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/channels/verify-link")
    async def manage_channel_verify_link_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = await anyio.to_thread.run_sync(
                lambda: ops.verify_downstream_link(
                    url=str((body or {}).get("url") or ""),
                    product_id=str((body or {}).get("product_id") or ""),
                )
            )
            return JSONResponse(res, status_code=200)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/channels/bind-url")
    async def manage_channel_bind_url_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            ok, msg = ops.bind_product_downstream_url(
                str((body or {}).get("slug") or ""),
                str((body or {}).get("url") or ""),
            )
            return JSONResponse({"ok": ok, "message": msg, "error": "" if ok else msg}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @app.post("/api/manage/channels/orders")
    async def manage_channel_orders_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = await anyio.to_thread.run_sync(
                lambda: ops.fetch_downstream_orders(
                    str((body or {}).get("account_id") or ""),
                    tab=str((body or {}).get("tab") or "orders"),
                    page=int((body or {}).get("page") or 1),
                    page_size=int((body or {}).get("page_size") or 20),
                    keywords=str((body or {}).get("keywords") or ""),
                    pending_only=bool((body or {}).get("pending_only", False)),
                )
            )
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/channels/categories")
    async def manage_channel_categories_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = await anyio.to_thread.run_sync(
                ops.list_downstream_categories, str((body or {}).get("account_id") or "")
            )
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/channels/supply-search")
    async def manage_channel_supply_search_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = await anyio.to_thread.run_sync(
                lambda: ops.search_downstream_supply(
                    str((body or {}).get("account_id") or ""),
                    keywords=str((body or {}).get("keywords") or ""),
                    dock_code=str((body or {}).get("dock_code") or ""),
                    page=int((body or {}).get("page") or 1),
                    page_size=int((body or {}).get("page_size") or 20),
                    sort=str((body or {}).get("sort") or "composite"),
                )
            )
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/channels/supply-dock")
    async def manage_channel_supply_dock_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            raw_cost = (body or {}).get("cost_price")
            raw_min = (body or {}).get("min_retail_price")
            res = await anyio.to_thread.run_sync(
                lambda: ops.dock_downstream_supply_goods(
                    account_id=str((body or {}).get("account_id") or ""),
                    source_goods_id=str((body or {}).get("source_goods_id") or ""),
                    supplier_id=str((body or {}).get("supplier_id") or ""),
                    markup_rate=float((body or {}).get("markup_rate") if (body or {}).get("markup_rate") is not None else 10.0),
                    category_id=str((body or {}).get("category_id") or ""),
                    name=str((body or {}).get("name") or ""),
                    description=str((body or {}).get("description") or ""),
                    cost_price=float(raw_cost) if raw_cost not in (None, "") else None,
                    min_retail_price=float(raw_min) if raw_min not in (None, "") else None,
                )
            )
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    # ---- 自营直采与自动计量补货（16688 / 链动直接买货 + 自动提卡验数入库） ----
    @app.get("/api/manage/direct-buy/overview")
    async def manage_direct_buy_overview_api(request: Request, limit: int = 60) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        return JSONResponse(ops.direct_buy.get_overview(limit=limit))

    @app.post("/api/manage/direct-buy/quote")
    async def manage_direct_buy_quote_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = await anyio.to_thread.run_sync(
                lambda: ops.direct_buy.quote_direct_buy(
                    platform=str((body or {}).get("platform") or ""),
                    source_goods_id=str((body or {}).get("source_goods_id") or ""),
                    quantity=int((body or {}).get("quantity") or 1),
                    pay_channel=str((body or {}).get("pay_channel") or "alipay"),
                    max_unit_cost=float((body or {}).get("max_unit_cost") or 0.0),
                    budget_cap=float((body or {}).get("budget_cap") or 0.0),
                )
            )
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/direct-buy/create")
    async def manage_direct_buy_create_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = await anyio.to_thread.run_sync(
                lambda: ops.direct_buy.create_direct_buy_job(
                    platform=str((body or {}).get("platform") or ""),
                    source_goods_id=str((body or {}).get("source_goods_id") or ""),
                    quantity=int((body or {}).get("quantity") or 1),
                    max_unit_cost=float((body or {}).get("max_unit_cost") or 0.0),
                    budget_cap=float((body or {}).get("budget_cap") or 0.0),
                    contact_email=str((body or {}).get("contact_email") or ""),
                    pay_channel=str((body or {}).get("pay_channel") or "alipay"),
                    dest_type=str((body or {}).get("dest_type") or "LOCAL_STOCK"),
                    dest_product_id=str((body or {}).get("dest_product_id") or ""),
                    dest_account_id=str((body or {}).get("dest_account_id") or ""),
                    dest_goods_id=str((body or {}).get("dest_goods_id") or ""),
                    dest_label=str((body or {}).get("dest_label") or ""),
                    ttl_minutes=int((body or {}).get("ttl_minutes") or 20),
                )
            )
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/direct-buy/poll")
    async def manage_direct_buy_poll_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            try:
                body = await request.json()
            except Exception:
                body = {}
            job_id = str((body or {}).get("job_id") or "").strip()
            force_poll = bool((body or {}).get("force", False))
            if job_id:
                res = await anyio.to_thread.run_sync(lambda: ops.direct_buy.poll_job(job_id, force=force_poll))
                return JSONResponse(res, status_code=200 if res.get("ok") else 404)
            res = await anyio.to_thread.run_sync(ops.direct_buy.poll_all_pending_jobs)
            return JSONResponse({"ok": True, **res}, status_code=200)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/direct-buy/bind-trade")
    async def manage_direct_buy_bind_trade_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = await anyio.to_thread.run_sync(
                lambda: ops.direct_buy.bind_trade_no_and_poll(
                    str((body or {}).get("job_id") or ""),
                    str((body or {}).get("trade_no") or ""),
                )
            )
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/direct-buy/retry-sync")
    async def manage_direct_buy_retry_sync_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = await anyio.to_thread.run_sync(
                ops.direct_buy.retry_destination_sync, str((body or {}).get("job_id") or "")
            )
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/direct-buy/cancel")
    async def manage_direct_buy_cancel_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            res = ops.direct_buy.cancel_job(str((body or {}).get("job_id") or ""))
            return JSONResponse(res, status_code=200 if res.get("ok") else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/direct-buy/rules/save")
    async def manage_direct_buy_rule_save_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            if not isinstance(body, Mapping):
                return JSONResponse({"ok": False, "error": "参数格式错误"}, status_code=400)
            ok, msg, rule = ops.direct_buy.save_refill_rule(body)
            return JSONResponse({"ok": ok, "message": msg, "error": "" if ok else msg, "rule": rule}, status_code=200 if ok else 400)
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/direct-buy/rules/delete")
    async def manage_direct_buy_rule_delete_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            ok, msg = ops.direct_buy.delete_refill_rule(str((body or {}).get("rule_id") or ""))
            return JSONResponse({"ok": ok, "message": msg, "error": "" if ok else msg}, status_code=200 if ok else 404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/manage/direct-buy/rules/run")
    async def manage_direct_buy_rules_run_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            res = await anyio.to_thread.run_sync(ops.direct_buy.evaluate_refill_rules)
            return JSONResponse(res, status_code=200)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    # ---- 自有库存查/导/删 ----
    @app.get("/api/manage/stock")
    async def manage_list_stock_api(request: Request, product_id: str = "", status: str = "AVAILABLE") -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        return JSONResponse({"ok": True, "items": ops.list_local_stock(product_id=product_id, status=status)})

    @app.post("/api/manage/stock/import")
    async def manage_import_stock_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            ok, msg, info = ops.import_local_stock(
                product_id=str((body or {}).get("product_id") or "").strip(),
                lines_text=str((body or {}).get("lines_text") or ""),
                batch_id=str((body or {}).get("batch_id") or "").strip(),
                auto_bind_priority1=bool((body or {}).get("auto_bind_priority1", True)),
                low_stock_threshold=int((body or {}).get("low_stock_threshold") or 3),
            )
            return JSONResponse({"ok": ok, "message": msg, "error": "" if ok else msg, **info}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @app.post("/api/manage/stock/delete")
    async def manage_delete_stock_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            ok, msg = ops.delete_local_stock_item(str((body or {}).get("item_id") or ""))
            return JSONResponse({"ok": ok, "message": msg, "error": "" if ok else msg}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    # ---- 告警与配置 ----
    @app.get("/api/manage/alerts")
    async def manage_alerts_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        return JSONResponse({"ok": True, "alerts": ops.list_alerts(limit=50)})

    @app.post("/api/manage/alerts/ack")
    async def manage_ack_alert_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        body = await request.json()
        ok = ops.ack_alert(str((body or {}).get("alert_id") or ""))
        return JSONResponse({"ok": ok}, status_code=200 if ok else 404)

    @app.post("/api/manage/settings/save")
    async def manage_save_settings_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
            if not isinstance(body, Mapping):
                return JSONResponse({"ok": False, "error": "参数格式错误"}, status_code=400)
            ok, msg = ops.save_settings(body)
            return JSONResponse({"ok": ok, "message": msg})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @app.post("/api/manage/test-wechat")
    async def manage_test_wechat_api(request: Request) -> JSONResponse:
        denied = _auth_guard(request)
        if denied is not None:
            return denied
        try:
            body = await request.json()
        except Exception:
            body = {}
        ok, msg = ops.test_wechat(spt_override=str((body or {}).get("wxpusher_spt") or "").strip())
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
    """创建独立纯净提货与手机管理站点应用（可单独绑定独立域名）。"""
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

    @app.get("/media/{filename}")
    async def serve_redeem_media(filename: str):
        found = resolve_safe_media_file(filename)
        if found is None:
            return PlainTextResponse("Not Found", status_code=404)
        file_path, mime = found
        return FileResponse(
            path=str(file_path),
            media_type=mime,
            headers={
                "Cache-Control": "public, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
            },
        )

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
    print(f"[redeem] 独立纯净提货服务：http://{display_host}:{port}/get | 手机管理页：http://{display_host}:{port}/manage")
    uvicorn.run(create_redeem_app(), host=host, port=port)
