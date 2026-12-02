# -*- coding: utf-8 -*-
"""Layer 1 统一 HTTP 与只读 SPA 客户端（确定性人机校验识别，严禁任何绕过/破解）。"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import httpx

from core.config_loader import get_proxy_url

logger = logging.getLogger("virtual_shop.supply.http")

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_CF_TITLE_RE = re.compile(r"<title>\s*(?:Just a moment\.\.\.|Attention Required!\s*\|\s*Cloudflare)\s*</title>", re.I)
_CF_BODY_MARKERS = (
    "cf_chl_opt",
    "__cf_chl_tk",
    "/cdn-cgi/challenge-platform/",
    "enable javascript and cookies to continue",
    "cf-turnstile",
)
_DDOS_GUARD_MARKERS = ("ddos-guard", "ddg-captcha", "check.ddos-guard.net")
_ALIYUN_WAF_MARKERS = ("aliyun_waf", "aliyundun", "render_waf", "acw_sc__v2")
_CAPTCHA_MARKERS = (
    "g-recaptcha",
    "h-captcha",
    "hcaptcha.com/1/api.js",
    "captcha-verify",
    "geetest",
    "滑动验证",
    "请完成安全验证",
    "人机验证",
)
_LOGIN_REDIRECT_RE = re.compile(r"/(?:login|signin|sign-in|auth/login|passport)(?:[/?#]|$)", re.I)


@dataclass(frozen=True)
class ChallengeInfo:
    """确定性人机验证 / WAF 拦截诊断信息。"""

    blocked: bool
    blocker_type: str = ""
    detail: str = ""


@dataclass
class HttpResponse:
    """统一 HTTP 响应封装（绝不吞掉底层错误）。"""

    url: str
    final_url: str = ""
    status_code: int = 0
    headers: dict[str, str] = field(default_factory=dict)
    text: str = ""
    content: bytes = b""
    used_proxy: bool = False
    challenge: Optional[ChallengeInfo] = None
    error: Optional[str] = None
    error_type: str = ""

    @property
    def ok(self) -> bool:
        return (
            self.error is None
            and 200 <= self.status_code < 300
            and not (self.challenge and self.challenge.blocked)
        )


def detect_challenge(status_code: int, headers: dict[str, str], text: str) -> ChallengeInfo:
    """检测 Cloudflare / DDoS-Guard / Aliyun WAF / HTTP 521 JS 混淆 / 验证码拦截。"""
    lower_headers = {str(k).lower(): str(v).lower() for k, v in (headers or {}).items()}
    body = text or ""
    lower_body = body.lower()

    if lower_headers.get("cf-mitigated") == "challenge":
        return ChallengeInfo(True, "cloudflare_challenge", "Header cf-mitigated=challenge")

    if _CF_TITLE_RE.search(body) or (
        status_code in (403, 503) and any(m in lower_body for m in _CF_BODY_MARKERS)
    ):
        return ChallengeInfo(True, "cloudflare_challenge", f"HTTP {status_code} Cloudflare challenge page")

    if any(m in lower_body for m in _DDOS_GUARD_MARKERS) and (status_code in (403, 503) or len(body) < 15000):
        return ChallengeInfo(True, "ddos_guard", f"HTTP {status_code} DDoS-Guard protection")

    if any(m in lower_body for m in _ALIYUN_WAF_MARKERS) and len(body) < 25000:
        return ChallengeInfo(True, "aliyun_waf", f"HTTP {status_code} Aliyun WAF verification")

    # 极短 HTTP 521/200 JS 混淆挑战（例如 <script>function a(a)... 或 window.onload=setTimeout）
    if status_code == 521 and ("<script" in lower_body and len(body) < 8000):
        return ChallengeInfo(True, "js_waf_521", "HTTP 521 JavaScript WAF cookie challenge")

    if status_code in (200, 403) and len(body) < 4000:
        if "function a(" in body and "_0x" in body:
            return ChallengeInfo(True, "js_obfuscated_challenge", "Obfuscated JS anti-bot challenge shell")
        if "0x428a2f98" in lower_body and "0x71374491" in lower_body:
            return ChallengeInfo(True, "js_pow_challenge", "SHA-256 Proof-of-Work anti-bot challenge")
        if ("_waf" in lower_body or "acw_tc" in lower_body or "jschl" in lower_body):
            return ChallengeInfo(True, "js_waf_challenge", "Short JS WAF challenge shell")

    if status_code in (403, 429) and any(m in lower_body for m in _CAPTCHA_MARKERS):
        return ChallengeInfo(True, "captcha_gate", f"HTTP {status_code} CAPTCHA gate")

    if status_code == 403 and len(body) < 4000 and ("access denied" in lower_body or "forbidden" in lower_body):
        return ChallengeInfo(True, "waf_403", "HTTP 403 Access Denied / WAF block")

    if status_code == 429:
        return ChallengeInfo(True, "rate_limited", "HTTP 429 Too Many Requests")

    return ChallengeInfo(False)


def decode_html_bytes(content: bytes, headers: dict[str, str]) -> str:
    """按响应头与 HTML meta charset 安全解码（兼容 gb2312/gbk/gb18030 中文老站）。"""
    if not content:
        return ""
    ct = ""
    for k, v in (headers or {}).items():
        if str(k).lower() == "content-type":
            ct = str(v)
            break
    charset_match = re.search(r"charset\s*=\s*['\"]?([A-Za-z0-9_-]+)", ct, re.I)
    if not charset_match:
        head = content[:4096].decode("ascii", errors="ignore")
        charset_match = re.search(r"charset\s*=\s*['\"]?([A-Za-z0-9_-]+)", head, re.I)
    enc = (charset_match.group(1).lower() if charset_match else "utf-8").strip()
    if enc in ("gb2312", "gbk", "x-gbk"):
        enc = "gb18030"
    try:
        return content.decode(enc, errors="replace")
    except LookupError:
        return content.decode("utf-8", errors="replace")


def is_benign_spa_shell(resp: HttpResponse) -> bool:
    """仅当返回合法 HTTP 200、无任何拦截标记、且为典型前端 SPA 空壳时返回 True。"""
    if resp.error or resp.status_code != 200:
        return False
    if resp.challenge and resp.challenge.blocked:
        return False
    body = resp.text or ""
    if len(body) > 35000:
        return False
    lower = body.lower()
    spa_markers = ('id="app"', 'id="root"', 'id="__nuxt"', 'id="__next"', "window.__nuxt__")
    has_spa_root = any(m in lower for m in spa_markers)
    has_module_script = '<script' in lower and ('type="module"' in lower or "src=" in lower)
    return has_spa_root and has_module_script


class SupplyHttpClient:
    """面向多源抓取的统一 HTTP 客户端：独立会话、代理路由、确定性退避与只读 SPA 渲染。"""

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        max_retries: int = 2,
        proxy_url: Optional[str] = None,
    ) -> None:
        self.timeout = float(timeout)
        self.max_retries = max(0, int(max_retries))
        self._proxy_url = proxy_url if proxy_url is not None else get_proxy_url()
        self._direct_client: Optional[httpx.Client] = None
        self._proxy_client: Optional[httpx.Client] = None

    @property
    def proxy_url(self) -> Optional[str]:
        return self._proxy_url

    def _get_client(self, use_proxy: bool) -> httpx.Client:
        headers = {
            "User-Agent": DEFAULT_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
            "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
        }
        if use_proxy and self._proxy_url:
            if self._proxy_client is None:
                self._proxy_client = httpx.Client(
                    headers=headers,
                    proxy=self._proxy_url,
                    timeout=self.timeout,
                    follow_redirects=True,
                    trust_env=False,
                )
            return self._proxy_client
        if self._direct_client is None:
            self._direct_client = httpx.Client(
                headers=headers,
                timeout=self.timeout,
                follow_redirects=True,
                trust_env=False,
            )
        return self._direct_client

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
    ) -> HttpResponse:
        """执行 HTTP 请求，仅对暂态传输/5xx 错误做有界重试，绝不吞掉 SSL/WAF/4xx 异常。"""
        effective_proxy = bool(use_proxy and self._proxy_url)
        resp = self._do_request(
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
            resp = self._do_request(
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

    def get(self, url: str, **kwargs: Any) -> HttpResponse:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> HttpResponse:
        return self.request("POST", url, **kwargs)

    def _do_request(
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
        client = self._get_client(use_proxy)
        req_timeout = float(timeout) if timeout is not None else self.timeout
        last_err: Optional[Exception] = None
        last_err_type = ""

        for attempt in range(self.max_retries + 1):
            try:
                raw = client.request(
                    method,
                    url,
                    headers=headers,
                    params=params,
                    json=json_body,
                    data=data,
                    timeout=req_timeout,
                )
                resp_headers = dict(raw.headers)
                text = decode_html_bytes(raw.content, resp_headers)
                challenge = detect_challenge(raw.status_code, resp_headers, text)

                if raw.status_code >= 500 and raw.status_code != 521 and attempt < self.max_retries:
                    time.sleep(0.5 * (2**attempt))
                    continue

                return HttpResponse(
                    url=url,
                    final_url=str(raw.url),
                    status_code=raw.status_code,
                    headers=resp_headers,
                    text=text,
                    content=raw.content,
                    used_proxy=use_proxy,
                    challenge=challenge,
                )
            except httpx.TimeoutException as exc:
                last_err = exc
                last_err_type = "timeout"
            except httpx.ConnectError as exc:
                last_err = exc
                msg = str(exc).lower()
                if "certificate" in msg or "ssl" in msg:
                    # SSL 证书错误属于明确服务端/域名配置故障，不盲目重试也不关闭校验
                    return HttpResponse(
                        url=url,
                        used_proxy=use_proxy,
                        error=f"{type(exc).__name__}: {exc}",
                        error_type="ssl_error",
                    )
                if "getaddrinfo" in msg or "name or service not known" in msg:
                    last_err_type = "dns_error"
                    break
                last_err_type = "connect_error"
            except httpx.HTTPError as exc:
                last_err = exc
                last_err_type = "http_error"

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
        timeout_ms: int = 15000,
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

        browser = None
        context = None
        try:
            with sync_playwright() as pw:
                launch_kwargs: dict[str, Any] = {"headless": True, "channel": "chrome"}
                if use_proxy and self._proxy_url:
                    launch_kwargs["proxy"] = {"server": self._proxy_url}
                try:
                    browser = pw.chromium.launch(**launch_kwargs)
                except Exception:
                    launch_kwargs.pop("channel", None)
                    browser = pw.chromium.launch(**launch_kwargs)
                context = browser.new_context(
                    user_agent=DEFAULT_USER_AGENT,
                    locale="zh-CN",
                )
                page = context.new_page()
                page.set_default_timeout(timeout_ms)

                # 拦截图片/字体/媒体以加速无头只读渲染（不涉及页面逻辑）
                def _abort_heavy(route: Any) -> None:
                    if route.request.resource_type in ("image", "media", "font"):
                        route.abort()
                    else:
                        route.continue_()

                page.route("**/*", _abort_heavy)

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
                    page.wait_for_load_state("networkidle", timeout=min(8000, timeout_ms))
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
        if self._direct_client is not None:
            self._direct_client.close()
            self._direct_client = None
        if self._proxy_client is not None:
            self._proxy_client.close()
            self._proxy_client = None
