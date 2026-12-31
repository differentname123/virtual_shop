# -*- coding: utf-8 -*-
"""独立无状态白标核验网页壳 (`tools/antigravity_shell/app.py`) —— 积木 4。

架构红线（完全遵循 fulfillment/ARCHITECTURE.md）：
- 严禁导入 fulfillment/、catalog/、gateway/ 或 channels/，与前 3 块积木零代码依赖；
- 0 数据库、0 用户登录，纯无状态透传上游 5 个 JSON 核销接口（site / card / submit / cancel / swap）；
- 支持通过 URL 参数 `?card=AG-XXXX` 从提货页无缝带入卡密自动查卡；
- 内置有界滑动窗口 IP 限频与错误脱敏（绝不向外暴露上游核销站域名）。

独立启动：
    python -m tools.antigravity_shell.app
"""
from __future__ import annotations

from collections import deque
from contextlib import asynccontextmanager
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Mapping, Optional

import anyio
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
import httpx
import uvicorn

DEFAULT_UPSTREAM_BASE = "https://antigravity.88888888ai.com"
DEFAULT_BRAND_NAME = "反重力自助核验中心"
DEFAULT_SUPPORT_HINT = "如多次验证失败，请保留卡密与截图联系客服处理。"
_STATIC_INDEX_PATH = Path(__file__).resolve().parent / "static" / "index.html"
_URL_HOST_RE = re.compile(r"https?://[^\s/\"'<>]+", re.IGNORECASE)


class _BoundedRateLimiter:
    """有界内存滑动窗口 IP 限频器（独立自治，防无限内存增长）。"""

    def __init__(self, *, max_requests: int = 40, window_seconds: int = 60, max_tracked_ips: int = 5000) -> None:
        self.max_requests = max(5, int(max_requests))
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
                    del self._buckets[next(iter(self._buckets))]
            bucket = self._buckets.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                retry_after = max(1, int(self.window_seconds - (ts - bucket[0])) + 1)
                return False, retry_after
            bucket.append(ts)
            return True, 0


def _client_ip(request: Request) -> str:
    xff = str(request.headers.get("x-forwarded-for") or "").strip()
    if xff:
        return xff.split(",", 1)[0].strip()
    if request.client and request.client.host:
        return str(request.client.host)
    return "unknown"


def _mask_upstream_text(text: str, upstream_base: str) -> str:
    """脱敏报错或站点文案中的上游域名，绝不向上游引流或暴露底层站点。"""
    cleaned = str(text or "").strip()
    if not cleaned:
        return ""
    host = upstream_base.replace("https://", "").replace("http://", "").split("/", 1)[0].strip()
    if host:
        cleaned = re.sub(re.escape(host), "核验通道", cleaned, flags=re.IGNORECASE)
    cleaned = _URL_HOST_RE.sub(
        lambda m: m.group(0) if "g.co/verify" in m.group(0).lower() else "核验通道",
        cleaned,
    )
    return cleaned


def _sanitize_site_payload(raw: Mapping[str, Any], *, brand_name: str, upstream_base: str) -> dict[str, Any]:
    out = dict(raw)
    out["site_name"] = brand_name
    if "notice" in out:
        out["notice"] = _mask_upstream_text(str(out.get("notice") or ""), upstream_base)
    return out


def create_shell_app(
    *,
    upstream_base: Optional[str] = None,
    brand_name: Optional[str] = None,
    support_hint: Optional[str] = None,
    proxy_url: Optional[str] = None,
    timeout_seconds: float = 20.0,
    rate_limit_per_min: int = 40,
    http_client: Optional[httpx.Client] = None,
) -> FastAPI:
    """创建独立无状态白标核验 FastAPI 应用。"""
    resolved_upstream = (
        str(upstream_base or os.environ.get("ANTIGRAVITY_SHELL_UPSTREAM") or DEFAULT_UPSTREAM_BASE)
        .strip()
        .rstrip("/")
    )
    resolved_brand = str(brand_name or os.environ.get("ANTIGRAVITY_SHELL_BRAND") or DEFAULT_BRAND_NAME).strip()
    resolved_support = str(
        support_hint if support_hint is not None else os.environ.get("ANTIGRAVITY_SHELL_SUPPORT", DEFAULT_SUPPORT_HINT)
    ).strip()
    resolved_proxy = str(proxy_url if proxy_url is not None else os.environ.get("ANTIGRAVITY_SHELL_PROXY", "")).strip() or None
    resolved_timeout = max(5.0, min(float(timeout_seconds), 45.0))

    limiter = _BoundedRateLimiter(max_requests=rate_limit_per_min, window_seconds=60)
    owned_client: Optional[httpx.Client] = None

    def _get_client() -> httpx.Client:
        nonlocal owned_client
        if http_client is not None:
            return http_client
        if owned_client is None:
            kwargs: dict[str, Any] = {
                "timeout": resolved_timeout,
                "follow_redirects": True,
                "headers": {
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                    "Origin": resolved_upstream,
                    "Referer": f"{resolved_upstream}/",
                    "Connection": "close",
                },
            }
            if resolved_proxy:
                kwargs["proxy"] = resolved_proxy
            owned_client = httpx.Client(**kwargs)
        return owned_client

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        try:
            yield
        finally:
            if owned_client is not None:
                owned_client.close()

    app = FastAPI(title=resolved_brand, docs_url=None, redoc_url=None, lifespan=_lifespan)

    def _check_limit(request: Request) -> Optional[JSONResponse]:
        allowed, retry_after = limiter.allow(_client_ip(request))
        if not allowed:
            return JSONResponse(
                {"ok": False, "error": f"操作过于频繁，请 {retry_after} 秒后再试"},
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )
        return None

    def _forward(method: str, path: str, json_body: Optional[dict[str, Any]] = None) -> JSONResponse:
        client = _get_client()
        url = f"{resolved_upstream}{path}"
        try:
            if method == "GET":
                resp = client.get(url)
            else:
                resp = client.post(url, json=json_body or {})
        except httpx.TimeoutException:
            return JSONResponse({"ok": False, "error": "核验通道响应超时，请稍后重试"}, status_code=504)
        except Exception:
            return JSONResponse({"ok": False, "error": "核验通道暂时不可用，请稍后重试"}, status_code=502)

        try:
            data = resp.json()
            if not isinstance(data, dict):
                data = {"ok": False, "error": "核验通道返回格式异常"}
        except Exception:
            return JSONResponse({"ok": False, "error": "核验通道返回异常，请稍后重试"}, status_code=502)

        if path == "/api/site":
            data = _sanitize_site_payload(data, brand_name=resolved_brand, upstream_base=resolved_upstream)
        elif "error" in data and isinstance(data["error"], str):
            data["error"] = _mask_upstream_text(data["error"], resolved_upstream)

        status_code = resp.status_code if 200 <= resp.status_code < 500 else 502
        return JSONResponse(data, status_code=status_code)

    @app.get("/healthz")
    async def healthz() -> JSONResponse:
        return JSONResponse({"ok": True, "service": "antigravity_shell", "brand": resolved_brand})

    @app.get("/", response_class=HTMLResponse)
    async def index_page() -> HTMLResponse:
        html = _STATIC_INDEX_PATH.read_text(encoding="utf-8")
        html = html.replace("__BRAND_NAME__", resolved_brand).replace("__SUPPORT_HINT__", resolved_support)
        resp = HTMLResponse(html)
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        return resp

    @app.get("/api/site")
    async def api_site(request: Request) -> JSONResponse:
        limited = _check_limit(request)
        if limited is not None:
            return limited
        return await anyio.to_thread.run_sync(_forward, "GET", "/api/site")

    @app.post("/api/card")
    async def api_card(request: Request) -> JSONResponse:
        limited = _check_limit(request)
        if limited is not None:
            return limited
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "请求格式错误"}, status_code=400)
        card = str((body or {}).get("card") or "").strip() if isinstance(body, dict) else ""
        if not card:
            return JSONResponse({"ok": False, "error": "请输入卡密"}, status_code=400)
        return await anyio.to_thread.run_sync(_forward, "POST", "/api/card", {"card": card})

    @app.post("/api/submit")
    async def api_submit(request: Request) -> JSONResponse:
        limited = _check_limit(request)
        if limited is not None:
            return limited
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "请求格式错误"}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"ok": False, "error": "请求参数无效"}, status_code=400)

        card = str(body.get("card") or "").strip()
        method = str(body.get("method") or "link").strip().lower()
        if not card:
            return JSONResponse({"ok": False, "error": "请先查询有效卡密"}, status_code=400)
        if method == "account":
            email = str(body.get("email") or "").strip()
            password = str(body.get("password") or "")
            twofa = str(body.get("twofa") or "").strip()
            recovery = str(body.get("recovery") or "").strip()
            if not email or not password or not twofa:
                return JSONResponse({"ok": False, "error": "账号模式请填写完整邮箱、密码与 2FA 密钥"}, status_code=400)
            payload: dict[str, Any] = {
                "card": card,
                "method": "account",
                "email": email,
                "password": password,
                "twofa": twofa,
                "recovery": recovery,
            }
        else:
            link = str(body.get("link") or "").strip()
            if not link:
                return JSONResponse({"ok": False, "error": "请填写 g.co/verify/... 验证链接"}, status_code=400)
            payload = {"card": card, "method": "link", "link": link}
        return await anyio.to_thread.run_sync(_forward, "POST", "/api/submit", payload)

    @app.post("/api/cancel")
    async def api_cancel(request: Request) -> JSONResponse:
        limited = _check_limit(request)
        if limited is not None:
            return limited
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "请求格式错误"}, status_code=400)
        card = str((body or {}).get("card") or "").strip() if isinstance(body, dict) else ""
        task_id = (body or {}).get("task") if isinstance(body, dict) else None
        if not card or task_id is None:
            return JSONResponse({"ok": False, "error": "缺少卡密或任务编号"}, status_code=400)
        try:
            task_int = int(task_id)
        except (TypeError, ValueError):
            return JSONResponse({"ok": False, "error": "任务编号格式错误"}, status_code=400)
        return await anyio.to_thread.run_sync(_forward, "POST", "/api/cancel", {"card": card, "task": task_int})

    @app.post("/api/swap")
    async def api_swap(request: Request) -> JSONResponse:
        limited = _check_limit(request)
        if limited is not None:
            return limited
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "error": "请求格式错误"}, status_code=400)
        card = str((body or {}).get("card") or "").strip() if isinstance(body, dict) else ""
        if not card:
            return JSONResponse({"ok": False, "error": "缺少卡密"}, status_code=400)
        return await anyio.to_thread.run_sync(_forward, "POST", "/api/swap", {"card": card})

    return app


app = create_shell_app()


def main() -> int:
    host = str(os.environ.get("ANTIGRAVITY_SHELL_HOST") or "127.0.0.1").strip() or "127.0.0.1"
    port = int(os.environ.get("ANTIGRAVITY_SHELL_PORT") or "8895")
    display_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    print(f"[antigravity_shell] 独立白标核验壳已启动：http://{display_host}:{port}", flush=True)
    uvicorn.run(app, host=host, port=port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
