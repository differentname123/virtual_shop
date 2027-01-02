# -*- coding: utf-8 -*-
"""
Layer 1 统一 HTTP 与只读 SPA 客户端（极简门面，底层全面收口至 `core/http_contract.py` + `core/human_http.py`）。

职责边界：
1. 从 `core/http_contract.py` 重导出 `HttpResponse` / `ChallengeInfo` / `detect_challenge` 等纯协议契约（保持全仓向后兼容）；
2. `SupplyHttpClient` 默认走 `core/human_http.py` 的 `SESSION_POOL.request_chrome(...)`，一次性赋予全部 76 个上游常规源：
   - Chrome TLS HTTP/2 单长连接复用（告别 `urllib` 每次重建 TCP+TLS 握手）；
   - 指纹完全自洽（原生 `User-Agent` / `sec-ch-ua` / `sec-ch-ua-platform` 一致）+ 单一真源无重复 Cookie；
   - 按 `(域名, 出口代理)` 串行拟人排队、随机抖动与跨进程 403/429 冷却熔断；
   - 支持按单源/域名独立代理配置（`settings.SOURCE_PROXY_URLS`）与 `auto_proxy_fallback`；
3. 保留只读良性 SPA 渲染器 `render_benign_spa`（并发上限 Semaphore(2)，严禁绕过任何人机校验）。
"""
from __future__ import annotations

import http.client
import http.cookiejar
import json
import logging
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Mapping, Optional

from core.config_loader import get_proxy_url, lookup_source_proxy_override
from core.http_contract import (
    CHROME_USER_AGENT,
    DEFAULT_USER_AGENT,
    ChallengeInfo,
    HttpResponse,
    build_request_url as _build_request_url,
    decode_html_bytes,
    decompress_body as _decompress_body,
    detect_challenge,
    is_benign_spa_shell,
)
from core.human_http import SESSION_POOL, extract_host

logger = logging.getLogger("virtual_shop.supply.http")

# 限制无头浏览器最大并发实例数，防止多线程批量抓取时同时拉起过多 Chromium 耗尽 Windows 内存
_BROWSER_SEMAPHORE = threading.Semaphore(2)
_LOGIN_REDIRECT_RE = re.compile(r"/(?:login|signin|sign-in|auth/login|passport)(?:[/?#]|$)", re.I)


def _build_ssl_context() -> ssl.SSLContext:
    """构建严格校验的统一 HTTPS TLS 上下文（补充 certifi CA 防止 Windows 偶发缺中间根证书失败）。"""
    ctx = ssl.create_default_context()
    try:
        import certifi

        ctx.load_verify_locations(cafile=certifi.where())
    except Exception:
        pass
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


_SSL_CONTEXT = _build_ssl_context()


def _infer_is_json_api(headers: Optional[Mapping[str, str]], json_body: Any) -> bool:
    if json_body is not None:
        return True
    for k, v in (headers or {}).items():
        if str(k).lower() == "accept" and str(v).strip().lower().startswith("application/json"):
            return True
    return False


class SupplyHttpClient:
    """
    面向全量上游源抓取的统一 HTTP 客户端：
    - 生产默认全面委托 `core/human_http.py` 长连接会话池与跨进程流量治理底座；
    - 保留 `_get_opener` 钩子以 100% 兼容既有离线单测（仅当调用方显式获取并 monkeypatch `_get_opener` 时走 stdlib 回退路径）。
    """

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        max_retries: int = 2,
        proxy_url: Optional[str] = None,
        pool_key: str = "supply:public",
    ) -> None:
        self.timeout = float(timeout)
        self.max_retries = max(0, int(max_retries))
        self._proxy_url = proxy_url if proxy_url is not None else get_proxy_url()
        self._pool_key = str(pool_key or "supply:public").strip()
        self._local = threading.local()
        self._urllib_hook_active = False

    @property
    def proxy_url(self) -> Optional[str]:
        return self._proxy_url

    def _get_opener(self, use_proxy: bool) -> urllib.request.OpenerDirector:
        """保留标准库 opener 工厂供既有离线测试 monkeypatch 使用；真实业务不调用此方法。"""
        self._urllib_hook_active = True
        attr = "proxy" if (use_proxy and self._proxy_url) else "direct"
        cached = getattr(self._local, attr, None)
        if cached is not None:
            return cached

        proxies = {"http": self._proxy_url, "https": self._proxy_url} if (attr == "proxy" and self._proxy_url) else {}
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler(proxies),
            urllib.request.HTTPSHandler(context=_SSL_CONTEXT),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        )
        setattr(self._local, attr, opener)
        return opener

    def _resolve_proxy(self, url: str, *, use_proxy: bool, source_id: str = "") -> str:
        # 优先尊重 settings.SOURCE_PROXY_URLS 中显式配置（含 "direct" 强制直连返回 ""，绝不错误回落全局代理）
        if source_id:
            sp = lookup_source_proxy_override(source_id)
            if sp is not None:
                return sp
        host = extract_host(url)
        if host:
            hp = lookup_source_proxy_override(host)
            if hp is not None:
                return hp
        return (self._proxy_url or "") if (use_proxy and self._proxy_url) else ""

    def request(
        self,
        method: str,
        url: str,
        *,
        use_proxy: bool = False,
        auto_proxy_fallback: bool = False,
        headers: Optional[dict[str, str]] = None,
        params: Optional[dict[str, Any]] = None,
        json_body: Any = None,
        data: Any = None,
        timeout: Optional[float] = None,
        source_id: str = "",
    ) -> HttpResponse:
        """执行 HTTP 请求，仅对暂态传输/5xx 错误做有界重试，绝不吞掉 SSL/DNS/WAF/4xx 异常。"""
        if self._urllib_hook_active:
            effective_proxy = bool(use_proxy and self._proxy_url)
            resp = self._do_request_urllib(
                method,
                url,
                use_proxy=effective_proxy,
                headers=headers,
                params=params,
                json_body=json_body,
                data=data,
                timeout=timeout,
            )
            if (
                auto_proxy_fallback
                and not effective_proxy
                and self._proxy_url
                and resp.error_type in ("timeout", "connect_error")
            ):
                resp = self._do_request_urllib(
                    method,
                    url,
                    use_proxy=True,
                    headers=headers,
                    params=params,
                    json_body=json_body,
                    data=data,
                    timeout=timeout,
                )
            return resp

        req_timeout = float(timeout) if timeout is not None else self.timeout
        resolved_proxy = self._resolve_proxy(url, use_proxy=use_proxy, source_id=source_id)
        is_json = _infer_is_json_api(headers, json_body)
        # 按目标域名拆分 pool_key：既确保同站复用单一 HTTP/2 长连接，又避免 76 源 10 线程并发时互相抢同一会话锁
        host = extract_host(url)
        scoped_pool_key = f"{self._pool_key}:{host}" if host else self._pool_key
        # 允许直连→代理回退时，直连阶段最多重试 1 次（快速切代理，避免对被重置/阻塞的直连链路反复空等超时）
        first_retries = min(1, self.max_retries) if (auto_proxy_fallback and not resolved_proxy and self._proxy_url) else self.max_retries
        resp = SESSION_POOL.request_chrome(
            method.upper(),
            url,
            pool_key=scoped_pool_key,
            headers=headers,
            params=params,
            json_body=json_body,
            data=data,
            proxy_url=resolved_proxy,
            timeout=req_timeout,
            is_json_api=is_json,
            max_retries=first_retries,
        )
        if (
            auto_proxy_fallback
            and not resolved_proxy
            and self._proxy_url
            and resp.error_type in ("timeout", "connect_error")
        ):
            resp = SESSION_POOL.request_chrome(
                method.upper(),
                url,
                pool_key=scoped_pool_key,
                headers=headers,
                params=params,
                json_body=json_body,
                data=data,
                proxy_url=self._proxy_url,
                timeout=req_timeout,
                is_json_api=is_json,
                max_retries=self.max_retries,
            )
        return resp

    def get(self, url: str, **kwargs: Any) -> HttpResponse:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> HttpResponse:
        return self.request("POST", url, **kwargs)

    def _do_request_urllib(
        self,
        method: str,
        url: str,
        *,
        use_proxy: bool,
        headers: Optional[dict[str, str]],
        params: Optional[dict[str, Any]],
        json_body: Any,
        data: Any,
        timeout: Optional[float],
    ) -> HttpResponse:
        opener = self._get_opener(use_proxy)
        req_timeout = float(timeout) if timeout is not None else self.timeout
        target_url = _build_request_url(url, params)

        merged_headers: dict[str, str] = {
            "User-Agent": DEFAULT_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
            "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
            "Accept-Encoding": "gzip, deflate",
        }
        if headers:
            lower_map = {k.lower(): k for k in list(merged_headers.keys())}
            for k, v in headers.items():
                if v is None:
                    continue
                prev_key = lower_map.get(str(k).lower())
                if prev_key and prev_key != k:
                    merged_headers.pop(prev_key, None)
                merged_headers[str(k)] = str(v)
                lower_map[str(k).lower()] = str(k)

        body_bytes: Optional[bytes] = None
        if json_body is not None:
            body_bytes = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            if not any(k.lower() == "content-type" for k in merged_headers):
                merged_headers["Content-Type"] = "application/json; charset=utf-8"
        elif data is not None:
            if isinstance(data, bytes):
                body_bytes = data
            elif isinstance(data, str):
                body_bytes = data.encode("utf-8")
            elif isinstance(data, dict):
                body_bytes = urllib.parse.urlencode(
                    [(str(k), "" if v is None else str(v)) for k, v in data.items()],
                    doseq=True,
                ).encode("utf-8")
                if not any(k.lower() == "content-type" for k in merged_headers):
                    merged_headers["Content-Type"] = "application/x-www-form-urlencoded; charset=utf-8"
            else:
                body_bytes = str(data).encode("utf-8")

        last_err: Optional[Exception] = None
        last_err_type = ""

        for attempt in range(self.max_retries + 1):
            try:
                req = urllib.request.Request(
                    target_url,
                    data=body_bytes,
                    headers=merged_headers,
                    method=method.upper(),
                )
                with opener.open(req, timeout=req_timeout) as raw:
                    status_code = int(raw.status)
                    final_url = str(raw.geturl() or target_url)
                    resp_headers = dict(raw.headers.items())
                    raw_bytes = _decompress_body(raw.read(), resp_headers)

                text = decode_html_bytes(raw_bytes, resp_headers)
                challenge = detect_challenge(status_code, resp_headers, text)
                if status_code >= 500 and status_code != 521 and attempt < self.max_retries:
                    time.sleep(0.5 * (2**attempt))
                    continue
                return HttpResponse(
                    url=url,
                    final_url=final_url,
                    status_code=status_code,
                    headers=resp_headers,
                    text=text,
                    content=raw_bytes,
                    used_proxy=use_proxy,
                    challenge=challenge,
                )
            except urllib.error.HTTPError as exc:
                try:
                    status_code = int(exc.code)
                    final_url = str(exc.geturl() or target_url)
                    resp_headers = dict(exc.headers.items()) if exc.headers else {}
                    raw_bytes = _decompress_body(exc.read() if exc.fp is not None else b"", resp_headers)
                finally:
                    exc.close()
                text = decode_html_bytes(raw_bytes, resp_headers)
                challenge = detect_challenge(status_code, resp_headers, text)
                if status_code >= 500 and status_code != 521 and attempt < self.max_retries:
                    time.sleep(0.5 * (2**attempt))
                    continue
                return HttpResponse(
                    url=url,
                    final_url=final_url,
                    status_code=status_code,
                    headers=resp_headers,
                    text=text,
                    content=raw_bytes,
                    used_proxy=use_proxy,
                    challenge=challenge,
                )
            except (TimeoutError, socket.timeout) as exc:
                last_err = exc
                last_err_type = "timeout"
            except ssl.SSLError as exc:
                return HttpResponse(
                    url=url,
                    used_proxy=use_proxy,
                    error=f"{type(exc).__name__}: {exc}",
                    error_type="ssl_error",
                )
            except urllib.error.URLError as exc:
                reason = exc.reason
                reason_msg = str(reason).lower()
                if isinstance(reason, ssl.SSLError) or "certificate" in reason_msg or "ssl" in reason_msg:
                    return HttpResponse(
                        url=url,
                        used_proxy=use_proxy,
                        error=f"{type(exc).__name__}: {reason}",
                        error_type="ssl_error",
                    )
                if isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in reason_msg:
                    last_err = exc
                    last_err_type = "timeout"
                elif isinstance(reason, socket.gaierror) or any(
                    tok in reason_msg for tok in ("getaddrinfo", "name or service not known", "nodename nor servname", "failed to resolve")
                ):
                    last_err = exc
                    last_err_type = "dns_error"
                    break
                else:
                    last_err = exc
                    last_err_type = "connect_error"
            except (OSError, http.client.HTTPException) as exc:
                last_err = exc
                last_err_type = "timeout" if "timed out" in str(exc).lower() else "http_error"

            if attempt < self.max_retries:
                time.sleep(0.5 * (2**attempt))

        return HttpResponse(
            url=url,
            used_proxy=use_proxy,
            error=f"{type(last_err).__name__}: {last_err}" if last_err else "Unknown HTTP error",
            error_type=last_err_type or "http_error",
        )

    def render_benign_spa(
        self,
        url: str,
        *,
        use_proxy: bool = False,
        wait_selector: Optional[str] = None,
        api_url_patterns: Optional[list[str]] = None,
        timeout_ms: int = 10000,
    ) -> tuple[HttpResponse, list[dict[str, Any]]]:
        """
        仅用于无任何 WAF/验证码的良性 HTTP 200 SPA 页面渲染与公开 JSON 响应捕获。
        若渲染过程中出现人机验证或强制登录跳转，立即中止并返回对应拦截状态。
        """
        captured_json: list[dict[str, Any]] = []
        patterns = [p.lower() for p in (api_url_patterns or []) if p]

        try:
            from patchright.sync_api import sync_playwright
        except Exception as exc:
            return (
                HttpResponse(
                    url=url,
                    used_proxy=use_proxy,
                    error=f"patchright unavailable: {exc}",
                    error_type="browser_unavailable",
                ),
                captured_json,
            )

        with _BROWSER_SEMAPHORE:
            browser = None
            context = None
            page = None
            try:
                with sync_playwright() as pw:
                    # 使用 Chromium 原生启动参数禁用图片解码，避免 page.route Python greenlet 在关闭时抛出 CancelledError 刷屏
                    launch_kwargs: dict[str, Any] = {
                        "headless": True,
                        "channel": "chrome",
                        "args": ["--blink-settings=imagesEnabled=false"],
                    }
                    if use_proxy and self._proxy_url:
                        launch_kwargs["proxy"] = {"server": self._proxy_url}
                    try:
                        browser = pw.chromium.launch(**launch_kwargs)
                    except Exception:
                        launch_kwargs.pop("channel", None)
                        browser = pw.chromium.launch(**launch_kwargs)
                    context = browser.new_context(
                        user_agent=CHROME_USER_AGENT,
                        locale="zh-CN",
                    )
                    page = context.new_page()
                    page.set_default_timeout(timeout_ms)

                    if patterns:
                        def _on_response(res: Any) -> None:
                            try:
                                res_url = str(res.url)
                                if not any(pat in res_url.lower() for pat in patterns):
                                    return
                                ct = (res.headers.get("content-type") or "").lower()
                                if "json" in ct or res.status == 200:
                                    payload = res.json()
                                    captured_json.append({"url": res_url, "status": res.status, "data": payload})
                            except Exception:
                                pass

                        page.on("response", _on_response)

                    nav_resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                    status_code = nav_resp.status if nav_resp else 200
                    try:
                        page.wait_for_load_state("networkidle", timeout=min(3500, timeout_ms))
                    except Exception:
                        try:
                            page.wait_for_timeout(1000)
                        except Exception:
                            pass
                    if wait_selector:
                        try:
                            page.wait_for_selector(wait_selector, timeout=min(5000, timeout_ms))
                        except Exception:
                            pass

                    final_url = page.url
                    html = page.content()
                    challenge = detect_challenge(status_code, {}, html)
                    if challenge.blocked:
                        return (
                            HttpResponse(
                                url=url,
                                final_url=final_url,
                                status_code=status_code,
                                text=html,
                                used_proxy=use_proxy,
                                challenge=challenge,
                            ),
                            captured_json,
                        )

                    if _LOGIN_REDIRECT_RE.search(final_url) and not _LOGIN_REDIRECT_RE.search(url):
                        return (
                            HttpResponse(
                                url=url,
                                final_url=final_url,
                                status_code=401,
                                text=html,
                                used_proxy=use_proxy,
                                error=f"Redirected to login gate: {final_url}",
                                error_type="auth_redirect",
                            ),
                            captured_json,
                        )

                    return (
                        HttpResponse(
                            url=url,
                            final_url=final_url,
                            status_code=status_code,
                            text=html,
                            used_proxy=use_proxy,
                            challenge=ChallengeInfo(False),
                        ),
                        captured_json,
                    )
            except Exception as exc:
                return (
                    HttpResponse(
                        url=url,
                        used_proxy=use_proxy,
                        error=f"browser_render error: {type(exc).__name__}: {exc}",
                        error_type="browser_error",
                    ),
                    captured_json,
                )
            finally:
                if page is not None:
                    try:
                        page.close()
                    except Exception:
                        pass
                if context is not None:
                    try:
                        context.close()
                    except Exception:
                        pass
                if browser is not None:
                    try:
                        browser.close()
                    except Exception:
                        pass

    def close(self) -> None:
        self._local = threading.local()
