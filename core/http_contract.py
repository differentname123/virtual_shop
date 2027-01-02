# -*- coding: utf-8 -*-
"""
对外 HTTP 协议纯数据契约与挑战检测底座（Layer 0，零网络、零外部重依赖、SSOT）。

职责极简且唯一：
1. 定义全仓通用的标准 HTTP 响应契约 `HttpResponse` 与人机/WAF 挑战契约 `ChallengeInfo`；
2. 提供确定性的纯函数工具：WAF/验证码/限流识别 `detect_challenge`、按头解压 `decompress_body`、
   多编码安全解码 `decode_html_bytes`、URL 编码拼接 `build_request_url` 与良性 SPA 壳识别。

分层约束（遵循 README.md §二）：
- 本模块仅依赖 Python 标准库，严禁导入 `supply/`、`channels/`、`fulfillment/` 或数据库驱动；
- `core/human_http.py` 与 `supply/http_client.py` 均单向依赖本模块，彻底消除反向依赖与循环导入。
"""
from __future__ import annotations

import gzip
import re
import urllib.parse
import zlib
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional

# 供非 curl_cffi 场景（如 httpx 兜底、Playwright 良性 SPA 渲染）使用的标准现代桌面 Chrome UA
CHROME_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_USER_AGENT = CHROME_USER_AGENT

_CF_TITLE_RE = re.compile(
    r"<title>\s*(?:Just a moment\.\.\.|Attention Required!\s*\|\s*Cloudflare)\s*</title>",
    re.I,
)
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


@dataclass(frozen=True)
class ChallengeInfo:
    """确定性人机验证 / WAF / 本地冷却拦截诊断契约。"""

    blocked: bool
    blocker_type: str = ""
    detail: str = ""


@dataclass
class HttpResponse:
    """全仓统一 HTTP 响应标准契约（绝不静默吞掉底层传输或拦截错误）。"""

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


def detect_challenge(
    status_code: int,
    headers: Optional[Mapping[str, str]],
    text: str,
) -> ChallengeInfo:
    """检测 Cloudflare / DDoS-Guard / Aliyun WAF / HTTP 521 JS 混淆 / 验证码 / 429 频控拦截。"""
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
        if "_waf" in lower_body or "acw_tc" in lower_body or "jschl" in lower_body:
            return ChallengeInfo(True, "js_waf_challenge", "Short JS WAF challenge shell")

    if status_code in (403, 429) and any(m in lower_body for m in _CAPTCHA_MARKERS):
        return ChallengeInfo(True, "captcha_gate", f"HTTP {status_code} CAPTCHA gate")

    if status_code == 403 and "ratelimit" in lower_headers.get("x-tengine-error", ""):
        return ChallengeInfo(True, "rate_limited", "HTTP 403 x-tengine-error ratelimit")

    if status_code == 403 and len(body) < 4000 and ("access denied" in lower_body or "forbidden" in lower_body):
        return ChallengeInfo(True, "waf_403", "HTTP 403 Access Denied / WAF block")

    if status_code == 429:
        return ChallengeInfo(True, "rate_limited", "HTTP 429 Too Many Requests")

    return ChallengeInfo(False)


def decode_html_bytes(content: bytes, headers: Optional[Mapping[str, str]]) -> str:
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


def decompress_body(raw_bytes: bytes, headers: Optional[Mapping[str, str]]) -> bytes:
    """按响应 Content-Encoding 安全解压 gzip/deflate 内容（兼容服务端未压缩错标）。"""
    if not raw_bytes:
        return b""
    enc = ""
    for k, v in (headers or {}).items():
        if str(k).lower() == "content-encoding":
            enc = str(v).strip().lower()
            break
    if not enc:
        return raw_bytes
    try:
        if "gzip" in enc:
            return gzip.decompress(raw_bytes)
        if "deflate" in enc:
            try:
                return zlib.decompress(raw_bytes)
            except zlib.error:
                return zlib.decompress(raw_bytes, -zlib.MAX_WBITS)
    except Exception:
        return raw_bytes
    return raw_bytes


def build_request_url(url: str, params: Optional[Mapping[str, Any]]) -> str:
    """安全拼接 query 参数并对路径中的非 ASCII 字符做百分号编码。"""
    parts = urllib.parse.urlsplit(url)
    encoded_path = urllib.parse.quote(parts.path, safe="/:@!$&'()*+,;=-._~%")
    query_items = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    if params:
        for key, val in params.items():
            if val is not None:
                query_items.append((str(key), str(val)))
    query_str = urllib.parse.urlencode(query_items, doseq=True)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, encoded_path, query_str, parts.fragment))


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
    has_module_script = "<script" in lower and ('type="module"' in lower or "src=" in lower)
    return has_spa_root and has_module_script


def classify_transport_error(exc: BaseException) -> str:
    """
    将底层传输异常统一映射为标准 `error_type`（供重试策略、直连→代理回退与上游告警一致判定）：
    - 必须先识别 TCP 连接重置/断流（如 curl_cffi 抛出的 `SSLError: curl: (35) Recv failure: Connection was reset`），
      归类为 `connect_error` 以允许 `auto_proxy_fallback` 自动切代理恢复，避免把网络链路重置误判成证书损坏；
    - 真正的证书/协议握手错误（certificate / verify failed / tlsv1_alert / curl 60/51）归类为 `ssl_error` 立即 Fail-Closed。
    """
    msg = f"{type(exc).__name__}: {exc}".lower()
    if any(tok in msg for tok in ("timeout", "timed out", "curl: (28)")):
        return "timeout"
    if any(
        tok in msg
        for tok in (
            "connection was reset",
            "connection reset",
            "recv failure",
            "send failure",
            "broken pipe",
            "unexpected eof",
            "empty reply",
            "connection aborted",
            "failed to connect",
            "curl: (56)",
            "curl: (52)",
            "curl: (7)",
        )
    ):
        return "connect_error"
    if any(tok in msg for tok in ("certificate", "ssl", "tls", "cert verify", "curl: (60)", "curl: (51)")):
        return "ssl_error"
    if any(
        tok in msg
        for tok in (
            "getaddrinfo",
            "name or service not known",
            "nodename nor servname",
            "failed to resolve",
            "could not resolve host",
            "curl: (6)",
        )
    ):
        return "dns_error"
    return "connect_error"
