# -*- coding: utf-8 -*-
"""
Google Antigravity 账号验证状态检查、RT 长期凭证与手机短链提取模块 (`tools/antigravity_verify_link.py`)。

单一真源（SSOT）：
- 统一管理 Antigravity OAuth 授权链接、回环回调会话（`AntigravityOAuthSession`）、`refresh_token`（RT）刷新与纯接口 Cloud Code 状态查询；
- 传入已保存的 `refresh_token` 时优先走 **零浏览器纯接口通道**（`check_antigravity_status_by_rt` / `get_antigravity_verify_link(..., refresh_token=...)`）：
  无需验证 / 封禁 / 仅查状态时 0 浏览器启动直接返回；仅当确需扫码提取短链时才打开已登录 Chrome 直达验证页（彻底跳过浏览器 OAuth 重复授权与 2FA 拦截）。

对外精简 11 字段返回字典 `dict`：
    {
        "ok": bool,                 # True=拿到短链，或确认账号正常无需验证/已通过；False=被拦截或出错
        "status": str,              # qr_ready | face_verify_available | no_verification_needed | already_verified |
                                    # validation_required | phone_limit_exceeded | desktop_iap_error |
                                    # rt_invalid | not_logged_in | oauth_2fa_required | oauth_reauth_required |
                                    # forbidden | qr_failed | error
        "logged_in": bool | None,   # 真实 Google 网页登录态：True=在线未掉线 / False=未登录或已掉线 / None=未检测（如纯 RT 接口通道）
        "email": str,               # 账号邮箱
        "short_url": str,           # 手机验证短链（如 https://g.co/verify/xxxxxxxx）
        "qr_url": str,              # 二维码解码直达链接
        "validation_url": str,      # Antigravity 验证入口链接
        "qr_image": str,            # 二维码 PNG 路径
        "screenshot": str,          # 任何异常/卡住/未登录/2FA 或成功留证时的现场截图 PNG 路径
        "refresh_token": str,       # Antigravity OAuth 长期凭证（RT）；仅内部调用方安全落盘，严禁明文打印到控制台/日志
        "message": str,             # 简明中文结论与故障说明
    }
"""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import http.server
import io
import json
import os
from pathlib import Path
import re
import secrets
import sys
import threading
import time
from typing import Any, Callable, Dict, Optional, Tuple
import urllib.error
import urllib.parse
import urllib.request

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core.config_loader import get_proxy_url, load_config_dict
from core.paths import DEFAULT_LOG_DIR, PROJECT_ROOT
from tools._browser_lock import UserDataDirLockTimeoutError, _user_data_dir_lock
from tools.google_login.totp import extract_direct_totp_code, get_totp_code

__all__ = [
    "AntigravityOAuthSession",
    "DEFAULT_QR_DIR",
    "DEFAULT_SCREENSHOT_DIR",
    "build_antigravity_oauth_url",
    "check_antigravity_status_by_rt",
    "check_cloudcode_status_by_access_token",
    "exchange_antigravity_oauth_code",
    "get_antigravity_verify_link",
    "get_antigravity_verify_link_from_context",
    "inspect_antigravity_verify_page",
    "mask_refresh_token",
    "refresh_antigravity_access_token",
]

# ==============================================================================
# 固定协议常量（OAuth 凭据从环境变量或已 .gitignore 的 config.local.json 读取，绝不硬编码入库）
# ==============================================================================
_OAUTH_SCOPES = (
    "openid",
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/cclog",
    "https://www.googleapis.com/auth/experimentsandconfigs",
    "https://www.googleapis.com/auth/aicode",
)
_OAUTH_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
_OAUTH_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"
_MYACCOUNT_PROBE_URL = "https://myaccount.google.com/personal-info"

_LOAD_CODE_ASSIST_URLS = (
    "https://daily-cloudcode-pa.googleapis.com/v1internal:loadCodeAssist",
    "https://cloudcode-pa.googleapis.com/v1internal:loadCodeAssist",
)
_QUOTA_SUMMARY_URLS = (
    "https://daily-cloudcode-pa.googleapis.com/v1internal:retrieveUserQuotaSummary",
    "https://cloudcode-pa.googleapis.com/v1internal:retrieveUserQuotaSummary",
)
# Cloud Code 要求携带 antigravity/<ver> 标识；缺失时上游会返回普通无许可 403 而非 VALIDATION_REQUIRED
_ANTIGRAVITY_UA = "antigravity/4.3.0 windows/amd64"

DEFAULT_QR_DIR = PROJECT_ROOT / "runtime" / "antigravity_verify_qr"
DEFAULT_SCREENSHOT_DIR = DEFAULT_LOG_DIR / "antigravity_verify_screenshots"

_OAUTH_APPROVE_SELECTORS = (
    'button:has-text("Sign in")',
    'button:has-text("Continue")',
    'button:has-text("Allow")',
    'button:has-text("登录")',
    'button:has-text("继续")',
    'button:has-text("允许")',
    'button:has-text("登入")',
    'button:has-text("繼續")',
    'button:has-text("允許")',
    'button:has-text("ログイン")',
    'button:has-text("続行")',
    'button:has-text("許可")',
    "#submit_approve_access button",
    "#submit_approve_access",
)

_QR_OPTION_TEXTS = (
    "Scan QR code",
    "Scan a QR code",
    "扫描二维码",
    "掃描 QR 圖碼",
    "掃描二維碼",
    "QR コードをスキャン",
    "Pindai kode QR",
)

# 2026-12-28 实证（中/繁/英/日/韩/印尼及欧洲主流 Google 语言）：
# `/uplevelingstep/selection` 出现人脸/自拍短视频验证选项即代表账号尚在「一验双选项」阶段，
# 若此处直接点扫码发短信，过完一验后 Google 往往立刻再弹二验导致白白多花 1 条短信（$1.00）。
_FACE_OPTION_MARKERS = (
    # 简体中文（实证截图：使用您的手机自拍 / 请使用手机从多个不同角度给自己拍摄一个面部短视频）
    "使用您的手机自拍",
    "用手机自拍",
    "手机自拍",
    "面部短视频",
    "拍摄一段面部",
    "视频自拍",
    "人脸验证",
    "人脸识别",
    # 繁体中文
    "使用您的手機自拍",
    "使用手機自拍",
    "手機自拍",
    "臉部短片",
    "視訊自拍",
    "人臉驗證",
    # 英文（实证截图：Take a selfie with your phone / Use your phone to record a short video of your face）
    "take a selfie",
    "selfie with your phone",
    "video selfie",
    "short video of your face",
    "video of your face",
    "record a short video",
    # 印尼/马来（实证截图：Ambil selfie dengan ponsel Anda / merekam video singkat wajah Anda）
    "ambil selfie",
    "video singkat wajah",
    "swafoto",
    # 日/韩/欧/俄
    "セルフィー",
    "自撮り",
    "顔の短い動画",
    "顔の動画",
    "셀카",
    "얼굴 동영상",
    "selfie",
    "селфи",
    "vídeo corto de tu cara",
    "video corto de tu cara",
    "vídeo curto do seu rosto",
    "courte vidéo de votre visage",
    "kurzes video deines gesichts",
)

_SELECTION_FOOTER_NOISE = frozenset(
    {
        "help",
        "privacy",
        "terms",
        "帮助",
        "隐私权",
        "条款",
        "說明",
        "隱私權",
        "條款",
        "ヘルプ",
        "プライバシー",
        "利用規約",
        "bantuan",
        "privasi",
        "persyaratan",
    }
)

_SELECTION_OPTIONS_JS = """() => {
    const out = [];
    const seen = new Set();
    const candidates = document.querySelectorAll(
        '[data-challengetype], [data-sendmethod], [data-challengeentry], ' +
        'form ul li, main ul li, [role="main"] ul li, [role="list"] [role="listitem"]'
    );
    for (const el of candidates) {
        if (el.closest('footer, [role="contentinfo"], nav, [role="menu"], [role="listbox"]')) continue;
        if (el.parentElement && el.parentElement.closest('[data-challengetype], [data-sendmethod], [data-challengeentry]')) continue;
        const rect = el.getBoundingClientRect();
        if (!rect || rect.width < 120 || rect.height < 36) continue;
        const style = window.getComputedStyle(el);
        if (style.visibility === 'hidden' || style.display === 'none') continue;
        const interactive = el.matches('a, button, [role="button"], [role="link"], [tabindex], [data-challengetype], [data-sendmethod], [data-challengeentry]')
            || !!el.querySelector('a, button, [role="button"], [role="link"], [tabindex], svg, img');
        if (!interactive) continue;
        const txt = (el.innerText || '').replace(/\\s+/g, ' ').trim();
        if (!txt || txt.length < 2) continue;
        const key = txt.slice(0, 120);
        if (seen.has(key)) continue;
        seen.add(key);
        out.push(key);
    }
    return out;
}"""


def _extract_selection_options_from_page(page: Any) -> list[str]:
    """从 `/uplevelingstep/selection` 页面的 DOM 列表提取可见验证方式选项（排除页脚与下拉菜单）。"""
    try:
        raw = page.evaluate(_SELECTION_OPTIONS_JS)
    except Exception:
        return []
    if not isinstance(raw, list):
        return []
    return [str(x).strip() for x in raw if str(x or "").strip()]


def _classify_selection_page(
    body_text: str,
    dom_options: Any = (),
) -> Dict[str, Any]:
    """纯函数判定 `/uplevelingstep/selection` 是否包含人脸/自拍验证选项或多项可选验证方式。

    双重不变量设计（兼顾语言覆盖与结构稳健）：
    1. 关键词命中：命中中/繁/英/日/韩/印尼/欧俄常见人脸自拍文案 -> `has_face_option=True` (`reason="face_keyword"`)；
    2. 结构不变量（Fail-Closed）：即便账号界面为冷门语种，只要选择页可见验证选项 >= 2 项 -> `has_face_option=True` (`reason="multi_option_selection"`)；
    3. 仅剩单一扫码选项 -> `has_face_option=False` (`reason="qr_only"`)。
    """
    raw_opts: list[str] = []
    if isinstance(dom_options, (list, tuple)):
        for item in dom_options:
            cleaned = re.sub(r"\s+", " ", str(item or "")).strip()
            if not cleaned:
                continue
            low_item = cleaned.lower()
            if low_item in _SELECTION_FOOTER_NOISE:
                continue
            # 过滤纯邮箱芯片（不含其他选项文案）
            if "@" in cleaned and " " not in cleaned:
                continue
            if cleaned not in raw_opts:
                raw_opts.append(cleaned[:120])

    # 去除被嵌套容器重复采集的严格子串项，保留更完整的选项描述
    options: list[str] = []
    for idx, opt in enumerate(raw_opts):
        if any(
            idx != other_idx and opt in other and len(other) > len(opt)
            for other_idx, other in enumerate(raw_opts)
        ):
            continue
        options.append(opt)

    body_clean = re.sub(r"\s+", " ", str(body_text or "")).strip()
    search_low = (body_clean + "\n" + "\n".join(options)).lower()

    matched_marker = ""
    for marker in _FACE_OPTION_MARKERS:
        if marker.lower() in search_low:
            matched_marker = marker
            break

    has_qr_option = any(t.lower() in search_low for t in _QR_OPTION_TEXTS)

    if matched_marker:
        return {
            "has_face_option": True,
            "has_qr_option": has_qr_option,
            "option_count": len(options),
            "options": options,
            "reason": "face_keyword",
            "matched_marker": matched_marker,
        }

    if len(options) >= 2:
        return {
            "has_face_option": True,
            "has_qr_option": has_qr_option,
            "option_count": len(options),
            "options": options,
            "reason": "multi_option_selection",
            "matched_marker": "",
        }

    if has_qr_option or len(options) == 1:
        return {
            "has_face_option": False,
            "has_qr_option": has_qr_option,
            "option_count": len(options),
            "options": options,
            "reason": "qr_only",
            "matched_marker": "",
        }

    return {
        "has_face_option": False,
        "has_qr_option": False,
        "option_count": 0,
        "options": [],
        "reason": "empty",
        "matched_marker": "",
    }


# ==============================================================================
# 精简 11 字段返回契约与内部异常
# ==============================================================================
def mask_refresh_token(rt: str) -> str:
    """脱敏长期凭证（RT）用于日志/控制台展示，严禁在明文日志中打印完整 RT。"""
    clean = str(rt or "").strip()
    if not clean:
        return ""
    if len(clean) <= 12:
        return f"{clean[:3]}****"
    return f"{clean[:8]}...{clean[-4:]}"


def _new_result(email: str = "") -> Dict[str, Any]:
    return {
        "ok": False,
        "status": "error",       # qr_ready | face_verify_available | no_verification_needed | already_verified | validation_required | rt_invalid | not_logged_in | oauth_2fa_required | oauth_reauth_required | forbidden | qr_failed | error
        "logged_in": None,       # True=已登录未掉线 / False=未登录或已掉线 / None=未检测
        "email": email,
        "short_url": "",         # 手机验证短链 https://g.co/verify/xxxxxxxx
        "qr_url": "",            # 二维码解码直达链接
        "validation_url": "",    # Antigravity 验证入口链接
        "qr_image": "",          # 二维码 PNG 路径
        "screenshot": "",        # 异常/拦截/成功时的现场截图 PNG 路径
        "refresh_token": "",     # Antigravity OAuth 长期凭证（RT）
        "message": "",
    }


class _StageError(RuntimeError):
    def __init__(
        self,
        *,
        status: str,
        message: str,
        logged_in: Optional[bool] = None,
        screenshot: str = "",
    ) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.logged_in = logged_in
        self.screenshot = screenshot


# ==============================================================================
# 基础辅助、登录态核验与截图工具
# ==============================================================================
def _resolve_proxy(explicit_proxy: Optional[str]) -> Optional[str]:
    if explicit_proxy is not None:
        raw = str(explicit_proxy).strip()
        if not raw or raw.lower() in ("none", "direct", "off"):
            return None
        return raw
    cfg_proxy = get_proxy_url()
    if cfg_proxy:
        return str(cfg_proxy).strip()
    for env_key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return val
    return None


def _detect_profile_email(profile_dir: Path) -> str:
    candidates = [profile_dir / "Default" / "Preferences"]
    if profile_dir.is_dir():
        for child in sorted(profile_dir.iterdir()):
            if child.is_dir() and child.name.startswith("Profile "):
                candidates.append(child / "Preferences")
    for prefs_file in candidates:
        if not prefs_file.is_file():
            continue
        try:
            data = json.loads(prefs_file.read_text(encoding="utf-8"))
            for acc in data.get("account_info") or []:
                email = str(acc.get("email") or "").strip()
                if email:
                    return email
        except Exception:
            continue
    return ""


def _build_chrome_ua(profile_dir: Optional[Path]) -> str:
    """构造标准桌面 Chrome UA，避免 HeadlessChrome 被 Google 重定向到 /not-supported。"""
    major = "159"
    if profile_dir is not None:
        lv = profile_dir / "Last Version"
        if lv.is_file():
            try:
                m = re.match(
                    r"^(\d+)\.", lv.read_text(encoding="utf-8", errors="ignore").strip()
                )
                if m:
                    major = m.group(1)
            except Exception:
                pass
    return (
        f"Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        f"AppleWebKit/537.36 (KHTML, like Gecko) "
        f"Chrome/{major}.0.0.0 Safari/537.36"
    )


def _build_opener(proxy: Optional[str]) -> urllib.request.OpenerDirector:
    if proxy:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
    return urllib.request.build_opener()


def _safe_stem(raw: str, default: str = "account") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(raw or "").lower()).strip("_-")
    return cleaned[:80] or default


def _save_screenshot(
    page: Any,
    *,
    label: str,
    tag: str,
    enabled: bool,
    screenshot_dir: Path,
    timeout_ms: int = 5000,
) -> str:
    if not enabled or page is None:
        return ""
    try:
        if page.is_closed():
            return ""
        screenshot_dir.mkdir(parents=True, exist_ok=True)
        out_file = screenshot_dir / f"{_safe_stem(label)}_{_safe_stem(tag, 'err')}_{int(time.time() * 1000)}.png"
        try:
            page.screenshot(path=str(out_file), full_page=True, timeout=timeout_ms)
        except Exception:
            page.screenshot(path=str(out_file), full_page=False, timeout=timeout_ms)
        return str(out_file.resolve())
    except Exception:
        return ""


def _decode_qr_png(png_bytes: bytes) -> str:
    """将 Google 返回的 1-bit 二维码 PNG 补齐白底与静区后解码出真实跳转 URL。"""
    try:
        import cv2
        import numpy as np
        from PIL import Image

        im = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
        bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
        rgb = np.array(Image.alpha_composite(bg, im).convert("RGB"))
        bordered = cv2.copyMakeBorder(
            rgb, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=(255, 255, 255)
        )
        scaled = cv2.resize(bordered, None, fx=2, fy=2, interpolation=cv2.INTER_NEAREST)
        val, _, _ = cv2.QRCodeDetector().detectAndDecode(scaled)
        return (val or "").strip()
    except Exception:
        return ""


def _is_verified_success_url(url: str) -> bool:
    """严格判断着陆页为 developers.google.com/.../auth_success_gemini，避免误命中 continue= 查询参数。"""
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        return False
    return (
        (parsed.hostname or "").lower() == "developers.google.com"
        and "auth_success_gemini" in (parsed.path or "").lower()
    )


def _url_path(url: str) -> str:
    """提取 URL 路径部分（小写），避免 continue= 等查询参数污染页面路由判定。"""
    try:
        return (urllib.parse.urlparse(str(url or "")).path or "").lower()
    except Exception:
        return ""


def _classify_auth_gate_url(url: str) -> Optional[Tuple[str, str]]:
    """
    识别 Google 登录/二次验证拦截页类型，返回 `(gate_kind, human_hint)`；非拦截页返回 None。
    gate_kind:
      - "identifier": 输入邮箱页（通常意味着未登录或已退出）
      - "totp":       Google Authenticator 2FA 验证码
      - "dp":         手机 Google 弹窗二次确认
      - "pwd":        要求重新输入密码确认身份
      - "2fa_other":  备用码/安全密钥/短信/邮箱等其他 2FA 方式
      - "captcha":    人机校验
      - "rejected":   登录被拒绝
    """
    path = _url_path(url)
    if "/deniedsigninrejected" in path:
        return "rejected", "Google 拒绝当前登录会话"
    if "/v3/signin/identifier" in path or "/signin/v2/identifier" in path:
        return "identifier", "要求输入账号登录"
    if "recaptcha" in path:
        return "captcha", "触发人机校验"
    if "/challenge/totp" in path:
        return "totp", "Google Authenticator 2FA 验证码"
    if "/challenge/dp" in path:
        return "dp", "手机 Google 弹窗确认"
    if "/challenge/pwd" in path:
        return "pwd", "重新输入密码确认身份"
    if "/challenge/iap/error" in path:
        return "iap_error", "验证报错页（设备或电话号码受限）"
    if any(
        m in path
        for m in (
            "/challenge/bc",
            "/challenge/sk",
            "/challenge/ipp",
            "/challenge/iap",
            "/challenge/kpe",
            "/challenge/selection",
        )
    ):
        return "2fa_other", "2FA 二次验证"
    if "/v3/signin/challenge/" in path or "/signin/v2/challenge/" in path:
        return "reauth_other", "身份二次确认"
    return None


def _probe_google_logged_in(context: Any, timeout_sec: float = 12.0) -> Optional[bool]:
    """
    通过真实访问 myaccount.google.com/personal-info 确证账号当前是否处于已登录状态：
    - 停留在 myaccount.google.com 且无登录重定向 -> True（在线未掉线）
    - 重定向至 accounts.google.com 登录/拒绝页 -> False（未登录或已掉线）
    - 网络异常无法判定 -> None
    """
    probe_page = None
    try:
        probe_page = context.new_page()
        probe_page.goto(
            _MYACCOUNT_PROBE_URL,
            wait_until="domcontentloaded",
            timeout=int(max(6.0, timeout_sec) * 1000),
        )
        probe_page.wait_for_timeout(1200)
        final_url = str(probe_page.url or "")
        parsed = urllib.parse.urlparse(final_url)
        host = (parsed.hostname or "").lower()
        path = (parsed.path or "").lower()
        if host == "myaccount.google.com" and "/intro" not in path:
            return True
        if host == "accounts.google.com" or "/intro" in path:
            return False
        return None
    except Exception:
        return None
    finally:
        if probe_page is not None:
            try:
                probe_page.close()
            except Exception:
                pass


# ==============================================================================
# 阶段 1：OAuth 2.0 回环授权（区分未登录掉线 vs 已登录触发 2FA/重验）
# ==============================================================================
class _LoopbackOAuthServer:
    def __init__(self) -> None:
        self.result: Dict[str, Optional[str]] = {}
        self.event = threading.Event()
        self._server: Optional[http.server.HTTPServer] = None
        self.port: int = 0
        self.redirect_uri: str = ""

    def record_query(self, query: str) -> None:
        qs = urllib.parse.parse_qs(query)
        self.result["code"] = qs.get("code", [None])[0]
        self.result["error"] = qs.get("error", [None])[0]
        self.result["state"] = qs.get("state", [None])[0]
        self.event.set()

    def __enter__(self) -> "_LoopbackOAuthServer":
        outer = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            timeout = 2.0

            def do_GET(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path == "/oauth-callback":
                    outer.record_query(parsed.query)
                    body = b"<html><body>OK</body></html>"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()

            def log_message(self, *args: Any) -> None:
                pass

        class _ThreadedLoopbackServer(http.server.ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = True

        # 使用多线程 + 单连接 2s 超时：防止 Chrome 直连 127.0.0.1 时的空闲预连接套接字卡死单线程 HTTPServer.shutdown()
        self._server = _ThreadedLoopbackServer(("127.0.0.1", 0), _Handler)
        self.port = self._server.server_address[1]
        self.redirect_uri = f"http://127.0.0.1:{self.port}/oauth-callback"
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
        return self

    def __exit__(self, *args: Any) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None


def _load_oauth_client_credentials() -> Tuple[str, str]:
    """从环境变量或本地未入库的 config.local.json 读取 Antigravity OAuth 凭据。"""
    cid = os.environ.get("ANTIGRAVITY_OAUTH_CLIENT_ID", "").strip()
    csec = os.environ.get("ANTIGRAVITY_OAUTH_CLIENT_SECRET", "").strip()
    if cid and csec:
        return cid, csec

    cfg = load_config_dict()
    block = cfg.get("antigravity_oauth") if isinstance(cfg, dict) else None
    if isinstance(block, dict):
        cid = cid or str(block.get("client_id") or "").strip()
        csec = csec or str(block.get("client_secret") or "").strip()

    if cid and csec:
        return cid, csec

    raise _StageError(
        status="error",
        message="未配置 Antigravity OAuth 凭据，请在 config.local.json 的 antigravity_oauth 或环境变量 ANTIGRAVITY_OAUTH_CLIENT_ID / ANTIGRAVITY_OAUTH_CLIENT_SECRET 中填写。",
    )


def build_antigravity_oauth_url(
    redirect_uri: str,
    state: str,
    *,
    email: str = "",
    force_consent: bool = False,
) -> str:
    """构造 Antigravity OAuth 2.0 授权地址；`force_consent=True` 强制 Google 下发新鲜 `refresh_token`（RT）。"""
    client_id, _ = _load_oauth_client_credentials()
    params: Dict[str, str] = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(_OAUTH_SCOPES),
        "access_type": "offline",
        "include_granted_scopes": "true",
        "state": state,
    }
    if force_consent:
        params["prompt"] = "consent"
    if str(email or "").strip():
        params["login_hint"] = str(email).strip()
    return f"{_OAUTH_AUTH_URL}?{urllib.parse.urlencode(params)}"


class AntigravityOAuthSession:
    """可复用的 Antigravity OAuth 本地回环会话（单一真源，同时服务登录登记页交互授权与离线探测）。"""

    def __init__(self, *, email: str = "", force_consent: bool = True) -> None:
        self.email = str(email or "").strip()
        self.force_consent = bool(force_consent)
        self.state: str = ""
        self.auth_url: str = ""
        self.redirect_uri: str = ""
        self.callback_url_pattern: str = ""
        self._cb: Optional[_LoopbackOAuthServer] = None
        self._completed: bool = False

    def __enter__(self) -> "AntigravityOAuthSession":
        # 先验证凭据存在，再绑定本地端口，避免缺失凭据时留下悬空监听
        _load_oauth_client_credentials()
        cb = _LoopbackOAuthServer()
        cb.__enter__()
        try:
            self.state = secrets.token_urlsafe(16)
            self.redirect_uri = cb.redirect_uri
            self.callback_url_pattern = f"http://127.0.0.1:{cb.port}/oauth-callback*"
            self.auth_url = build_antigravity_oauth_url(
                cb.redirect_uri,
                self.state,
                email=self.email,
                force_consent=self.force_consent,
            )
            self._cb = cb
            self._completed = False
        except Exception:
            cb.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *args: Any) -> None:
        if self._cb is not None:
            if self._cb.event.is_set():
                self._completed = True
            self._cb.__exit__(*args)
            self._cb = None

    def record_callback_url(self, url: str) -> bool:
        """拦截浏览器跳往本地回环回调的 URL，匹配成功即记录授权码并返回 True。"""
        if self._cb is None:
            return False
        try:
            parsed = urllib.parse.urlparse(str(url or ""))
        except Exception:
            return False
        if parsed.path != "/oauth-callback":
            return False
        if (parsed.hostname or "").lower() not in ("127.0.0.1", "localhost"):
            return False
        self._cb.record_query(parsed.query)
        if self._cb.event.is_set():
            self._completed = True
        return True

    def is_done(self) -> bool:
        if self._completed:
            return True
        if self._cb is not None and self._cb.event.is_set():
            self._completed = True
            return True
        return False

    @property
    def callback_error(self) -> str:
        if self._cb is None or not self._cb.event.is_set():
            return ""
        err = str(self._cb.result.get("error") or "").strip()
        if err:
            return err
        if self._cb.result.get("state") != self.state:
            return "state_mismatch"
        if not str(self._cb.result.get("code") or "").strip():
            return "missing_code"
        return ""

    @property
    def code(self) -> str:
        if self._cb is None or not self._cb.event.is_set() or self.callback_error:
            return ""
        return str(self._cb.result.get("code") or "").strip()

    def exchange_tokens(
        self,
        proxy: Optional[str] = None,
        *,
        max_retries: int = 3,
        deadline_mono: Optional[float] = None,
    ) -> Dict[str, Any]:
        """用本次捕获的授权码向 Google 换取 Token 包（含 `access_token` 与 `refresh_token`），支持瞬态网络自动重试。"""
        if not self.is_done():
            raise _StageError(status="error", logged_in=True, message="尚未收到 Google OAuth 授权回调。")
        err = self.callback_error
        if err:
            raise _StageError(status="error", logged_in=True, message=f"OAuth 授权回调异常：{err}")
        if int(max_retries) == 3 and deadline_mono is None:
            return _exchange_code(self.code, self.redirect_uri, _resolve_proxy(proxy))
        return _exchange_code(
            self.code,
            self.redirect_uri,
            _resolve_proxy(proxy),
            max_retries=max_retries,
            deadline_mono=deadline_mono,
        )


def _has_reusable_totp_secret(raw_secret: str) -> bool:
    """判定入参是否为可重复算码的 Base32 2FA 密钥（明确排除空白与一次性 6 位数字码）。"""
    clean = str(raw_secret or "").strip()
    if not clean or extract_direct_totp_code(clean):
        return False
    return True


_TRY_ANOTHER_WAY_TEXTS = (
    "更多验证方法",
    "试试其他方式",
    "尝试其他方式",
    "更多驗證方法",
    "試試其他方式",
    "嘗試其他方式",
    "Try another way",
    "More ways to verify",
)


def _try_click_try_another_way(page: Any, from_path: str = "") -> bool:
    """在 /challenge/dp 等非 TOTP 二次验证页点击「更多验证方法 / Try another way」以切到选择页。"""
    # 等待按钮 JS 挂载完成再点击，海外代理下跳转选择页常需 3~8s
    page.wait_for_timeout(500)
    for txt in _TRY_ANOTHER_WAY_TEXTS:
        try:
            for sel in (
                f'button:has-text("{txt}")',
                f'a:has-text("{txt}")',
                f'[role="button"]:has-text("{txt}")',
            ):
                loc = page.locator(sel)
                if loc.count() > 0 and loc.first.is_visible():
                    loc.first.click(timeout=3000)
                    reclicked = False
                    start_t = time.monotonic()
                    deadline = start_t + 10.0
                    while time.monotonic() < deadline:
                        cur_p = _url_path(str(page.url or ""))
                        if (from_path and from_path not in cur_p) or "/challenge/selection" in cur_p or "/challenge/totp" in cur_p:
                            return True
                        if not reclicked and (time.monotonic() - start_t) >= 3.5:
                            reclicked = True
                            try:
                                if loc.count() > 0 and loc.first.is_visible():
                                    loc.first.click(timeout=2000)
                            except Exception:
                                pass
                        page.wait_for_timeout(250)
                    return False
        except Exception:
            continue
    return False


def _try_click_totp_on_selection_page(page: Any) -> bool:
    """在 /challenge/selection 选择页寻找 Google 固定标识 data-challengetype="6"（身份验证器）并点击。"""
    try:
        # Google SPA 切到 /challenge/selection 时 URL 会先变、选项卡片淡入动画随后 1~4s 才可见，
        # 必须轮询等待 [data-challengetype="6"] 真正可见后再点击。
        appear_deadline = time.monotonic() + 6.0
        target_cand = None
        while time.monotonic() < appear_deadline:
            tiles = page.locator('[data-challengetype="6"]')
            cnt = min(int(tiles.count()), 4)
            for idx in range(cnt):
                cand = tiles.nth(idx) if hasattr(tiles, "nth") else tiles.first
                if cand.is_visible():
                    target_cand = cand
                    break
            if target_cand is not None:
                break
            page.wait_for_timeout(250)
        if target_cand is None:
            return False
        target_cand.click(timeout=3000)
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            if "/challenge/selection" not in _url_path(str(page.url or "")):
                return True
            page.wait_for_timeout(250)
        return True
    except Exception:
        return False


def _try_submit_totp_on_page(page: Any, totp_secret: str) -> Tuple[bool, str]:
    """在 Google `/challenge/totp` 页自动用 Base32 密钥算码并提交；返回 `(submitted, reason)`。"""
    if not _has_reusable_totp_secret(totp_secret):
        return False, "no_reusable_secret"
    try:
        code = get_totp_code(totp_secret)
    except ValueError as exc:
        return False, f"invalid_secret:{exc}"

    input_loc = None
    wait_end = time.monotonic() + 3.0
    while time.monotonic() < wait_end:
        for sel in ("input#totpPin", 'input[name="totpPin"]'):
            try:
                loc = page.locator(sel)
                if loc.count() > 0 and loc.first.is_visible():
                    input_loc = loc.first
                    break
            except Exception:
                continue
        if input_loc is not None:
            break
        page.wait_for_timeout(200)

    if input_loc is None:
        return False, "totp_input_not_found"

    try:
        input_loc.fill(code)
    except Exception:
        try:
            input_loc.click(timeout=2000)
            input_loc.type(code)
        except Exception as exc:
            return False, f"fill_failed:{type(exc).__name__}"

    page.wait_for_timeout(200)
    submitted = False
    for btn_sel in ("#totpNext button", "#totpNext", 'button:has-text("下一步")', 'button:has-text("Next")'):
        try:
            btn = page.locator(btn_sel)
            if btn.count() > 0 and btn.first.is_visible():
                btn.first.click(timeout=3000)
                submitted = True
                break
        except Exception:
            continue
    if not submitted:
        try:
            input_loc.press("Enter")
            submitted = True
        except Exception as exc:
            return False, f"submit_failed:{type(exc).__name__}"

    # 等待页面离开 /challenge/totp（海外代理下 Google 校验提交常耗时 6~10s，给足 12s 防止误判未通过）
    leave_deadline = time.monotonic() + 12.0
    while time.monotonic() < leave_deadline:
        if "/challenge/totp" not in _url_path(str(page.url or "")):
            return True, "left_totp"
        page.wait_for_timeout(300)
    return True, "stayed_on_totp"


def _obtain_oauth_code(
    context: Any,
    *,
    email: str,
    label: str,
    timeout_sec: float,
    interactive_wait: bool,
    save_error_screenshot: bool,
    screenshot_dir: Path,
    totp_secret: str = "",
    force_consent: bool = False,
    on_event: Optional[Callable[[str], None]] = None,
    start_mono: Optional[float] = None,
) -> Tuple[str, str]:
    with AntigravityOAuthSession(email=email, force_consent=force_consent) as sess:
        page = context.new_page()

        def _intercept(route: Any) -> None:
            if sess.record_callback_url(route.request.url):
                route.fulfill(
                    status=200,
                    content_type="text/html; charset=utf-8",
                    body="<html><body>OK</body></html>",
                )
                return
            route.continue_()

        page.route(sess.callback_url_pattern, _intercept)

        try:
            try:
                page.goto(
                    sess.auth_url,
                    wait_until="domcontentloaded",
                    timeout=int(max(10.0, timeout_sec) * 1000),
                )
            except Exception as exc:
                shot = _save_screenshot(
                    page, label=label, tag="oauth_goto_err", enabled=save_error_screenshot, screenshot_dir=screenshot_dir
                )
                raise _StageError(
                    status="error",
                    message=f"打开 Google OAuth 授权页失败（请检查代理或网络）：{type(exc).__name__}",
                    screenshot=shot,
                ) from exc

            sess.record_callback_url(str(page.url or ""))

            deadline = time.time() + timeout_sec
            last_step = ""
            last_click_ts = 0.0
            totp_attempts = 0
            selection_totp_clicked = False
            try_another_way_clicked = False
            ev_mono = start_mono if start_mono is not None else time.monotonic()

            while not sess.is_done() and time.time() < deadline:
                cur_url = str(page.url or "")
                if sess.record_callback_url(cur_url) and sess.is_done():
                    break
                low_url = cur_url.lower()

                if "myaccount.google.com/not-supported" in low_url:
                    shot = _save_screenshot(
                        page, label=label, tag="not_supported", enabled=save_error_screenshot, screenshot_dir=screenshot_dir
                    )
                    raise _StageError(
                        status="error",
                        message="浏览器 UA 被 Google 拒绝（/not-supported），建议切换 headless=False 重试。",
                        screenshot=shot,
                    )

                gate = _classify_auth_gate_url(cur_url)
                if gate is not None:
                    gate_kind, gate_hint = gate
                    # 若调用方提供了可重复算码的 2FA Base32 密钥，遇到 TOTP 页（或手机弹窗/选择页）自动切入并填码
                    cur_gate_path = _url_path(cur_url)
                    if (
                        gate_kind in ("dp", "2fa_other", "reauth_other")
                        and "/challenge/selection" not in cur_gate_path
                        and _has_reusable_totp_secret(totp_secret)
                        and not try_another_way_clicked
                    ):
                        try_another_way_clicked = True
                        if _try_click_try_another_way(page, from_path=cur_gate_path):
                            _emit_event(on_event, ev_mono, f"[桌面] OAuth 遇到 {gate_hint} 但已持有 2FA 密钥，已点击「更多验证方法」切换验证器...")
                            continue
                    if (
                        gate_kind == "2fa_other"
                        and "/challenge/selection" in cur_gate_path
                        and _has_reusable_totp_secret(totp_secret)
                        and not selection_totp_clicked
                    ):
                        selection_totp_clicked = True
                        if _try_click_totp_on_selection_page(page):
                            _emit_event(on_event, ev_mono, "[桌面] OAuth 选择页检测到身份验证器入口，已自动点击进入 2FA 填码...")
                            continue
                    if (
                        gate_kind == "totp"
                        and _has_reusable_totp_secret(totp_secret)
                        and totp_attempts < 2
                    ):
                        totp_attempts += 1
                        _emit_event(on_event, ev_mono, f"[桌面] OAuth 阶段触发 2FA，正在使用 2FA 密钥自动填码（第 {totp_attempts}/2 次）...")
                        submitted, sub_reason = _try_submit_totp_on_page(page, totp_secret)
                        if submitted and sub_reason == "left_totp":
                            _emit_event(on_event, ev_mono, "[桌面] OAuth 阶段 2FA 自动填码已通过，继续授权...")
                            continue
                        if submitted and totp_attempts < 2:
                            page.wait_for_timeout(1000)
                            continue
                    if interactive_wait:
                        page.wait_for_timeout(500)
                        continue
                    page.wait_for_timeout(600)
                    shot = _save_screenshot(
                        page,
                        label=label,
                        tag=f"oauth_{gate_kind}",
                        enabled=save_error_screenshot,
                        screenshot_dir=screenshot_dir,
                    )
                    # 实测核验 myaccount.google.com 真实登录态，绝不把「已在线但需 2FA」误报成「掉线/未登录」
                    is_logged_in = _probe_google_logged_in(context)
                    if is_logged_in is False:
                        raise _StageError(
                            status="not_logged_in",
                            logged_in=False,
                            message="账号未登录或登录态已掉线（myaccount 已跳转登录页，详见截图）。",
                            screenshot=shot,
                        )
                    if gate_kind in ("totp", "dp", "2fa_other"):
                        raise _StageError(
                            status="oauth_2fa_required",
                            logged_in=is_logged_in,
                            message=f"账号在线（未掉线），但申请 Antigravity 授权时 Google 要求 {gate_hint}，暂无法自动检查反重力状态（详见截图）。",
                            screenshot=shot,
                        )
                    raise _StageError(
                        status="oauth_reauth_required",
                        logged_in=is_logged_in,
                        message=f"账号在线（未掉线），但申请 Antigravity 授权时 Google 要求{gate_hint}，暂无法自动检查反重力状态（详见截图）。",
                        screenshot=shot,
                    )

                now = time.time()
                parsed_cur = urllib.parse.urlparse(cur_url)
                step_key = f"{parsed_cur.netloc}{parsed_cur.path}"

                if ("oauthchooseaccount" in low_url or "accountchooser" in low_url) and (
                    step_key != last_step or now - last_click_ts > 2.5
                ):
                    try:
                        clicked = False
                        if email:
                            loc = page.locator(f'[data-identifier="{email}"]')
                            if loc.count() > 0 and loc.first.is_visible():
                                loc.first.click()
                                clicked = True
                        if not clicked:
                            loc = page.locator("[data-identifier]")
                            if loc.count() > 0 and loc.first.is_visible():
                                loc.first.click()
                                clicked = True
                        if clicked:
                            last_step, last_click_ts = step_key, now
                            page.wait_for_timeout(500)
                            continue
                    except Exception:
                        pass

                if (
                    "accounts.google.com/signin/oauth" in low_url
                    or "accounts.google.com/o/oauth2" in low_url
                ) and (step_key != last_step or now - last_click_ts > 2.0):
                    try:
                        for sel in _OAUTH_APPROVE_SELECTORS:
                            loc = page.locator(sel)
                            if loc.count() > 0 and loc.first.is_visible():
                                loc.first.click()
                                last_step, last_click_ts = step_key, now
                                break
                    except Exception:
                        pass

                page.wait_for_timeout(250)

            if not sess.is_done():
                shot = _save_screenshot(
                    page, label=label, tag="oauth_timeout", enabled=save_error_screenshot, screenshot_dir=screenshot_dir
                )
                is_logged_in = _probe_google_logged_in(context)
                raise _StageError(
                    status="not_logged_in" if is_logged_in is False else "error",
                    logged_in=is_logged_in,
                    message=(
                        "账号未登录或登录态已掉线（详见截图）。"
                        if is_logged_in is False
                        else f"等待 OAuth 授权回调超时（{timeout_sec:.0f}s，详见截图）。"
                    ),
                    screenshot=shot,
                )

            cb_err = sess.callback_error
            if cb_err or not sess.code:
                shot = _save_screenshot(
                    page, label=label, tag="oauth_err", enabled=save_error_screenshot, screenshot_dir=screenshot_dir
                )
                raise _StageError(
                    status="error",
                    message=f"OAuth 授权回调异常：{cb_err or '缺少 code / state 不匹配'}",
                    screenshot=shot,
                )
            return sess.code, sess.redirect_uri
        finally:
            try:
                page.close()
            except Exception:
                pass


# ==============================================================================
# 阶段 2 & 3：Token 换取 + Cloud Code 验证状态探测
# ==============================================================================
def _exchange_code(
    code: str,
    redirect_uri: str,
    proxy: Optional[str],
    *,
    max_retries: int = 3,
    deadline_mono: Optional[float] = None,
) -> Dict[str, Any]:
    client_id, client_secret = _load_oauth_client_credentials()
    opener = _build_opener(proxy)
    payload = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        _OAUTH_TOKEN_URL,
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    # 仅在瞬态代理/网络故障（URLError/TimeoutError/OSError 或 HTTP 5xx）时退避重试，
    # 确定性 4xx 业务报错立即中止，并严格受可选 deadline_mono 约束不超长阻塞。
    total_attempts = max(1, int(max_retries or 1))
    last_exc: Optional[BaseException] = None
    for attempt in range(total_attempts):
        req_timeout = 20.0
        if deadline_mono is not None:
            rem = float(deadline_mono) - time.monotonic()
            if rem <= 1.0:
                last_exc = TimeoutError("OAuth 换码前已接近会话总时限")
                break
            req_timeout = min(20.0, rem)
        try:
            with opener.open(req, timeout=req_timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if 500 <= int(getattr(exc, "code", 0) or 0) < 600 and attempt + 1 < total_attempts:
                if deadline_mono is None or (float(deadline_mono) - time.monotonic()) > 3.0:
                    time.sleep(2.0)
                    continue
            break
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            if attempt + 1 < total_attempts:
                if deadline_mono is None or (float(deadline_mono) - time.monotonic()) > 3.0:
                    time.sleep(2.0)
                    continue
            break
        except Exception as exc:
            last_exc = exc
            break
    raise _StageError(
        status="error",
        logged_in=True,
        message=f"OAuth 换取 access_token 失败（请检查代理/网络）：{type(last_exc).__name__}",
    ) from last_exc


exchange_antigravity_oauth_code = _exchange_code


def refresh_antigravity_access_token(
    refresh_token: str,
    proxy: Optional[str] = None,
) -> Tuple[str, str]:
    """用长期凭证（RT）静默换取新的短期 `access_token`（纯 HTTP，零浏览器）。

    返回 `(access_token, effective_refresh_token)`（若 Google 轮换了下发新 RT 则优先返回新 RT）。
    区分确定性失效（`status="rt_invalid"`，如 `invalid_grant` / HTTP 400/401）与瞬态网络故障（`status="error"`）。
    """
    clean_rt = str(refresh_token or "").strip()
    if not clean_rt:
        raise _StageError(status="rt_invalid", message="未提供有效的 Antigravity 长期凭证（RT）。")

    client_id, client_secret = _load_oauth_client_credentials()
    opener = _build_opener(_resolve_proxy(proxy))
    payload = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": clean_rt,
            "grant_type": "refresh_token",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        _OAUTH_TOKEN_URL,
        data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    last_exc: Optional[BaseException] = None
    for attempt in range(2):
        try:
            with opener.open(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                access_token = str(data.get("access_token") or "").strip()
                if not access_token:
                    raise _StageError(status="error", message="RT 刷新成功但未返回有效 access_token。")
                rotated_rt = str(data.get("refresh_token") or "").strip() or clean_rt
                return access_token, rotated_rt
        except urllib.error.HTTPError as exc:
            raw_body = ""
            try:
                raw_body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            low = raw_body.lower()
            if exc.code in (400, 401) or "invalid_grant" in low:
                raise _StageError(
                    status="rt_invalid",
                    message="Antigravity 长期凭证（RT）已失效或被撤销，需重新授权。",
                ) from exc
            last_exc = exc
            break
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            if attempt == 0:
                time.sleep(2.0)
                continue
            break
        except _StageError:
            raise
        except Exception as exc:
            last_exc = exc
            break

    raise _StageError(
        status="error",
        message=f"RT 刷新 access_token 失败（请检查代理/网络）：{type(last_exc).__name__}",
    ) from last_exc


def _apply_cloudcode_terminal_result(
    result: Dict[str, Any],
    *,
    api_state: str,
    validation_url: str,
    detail: str,
    fetch_qr_link: bool,
    via_rt: bool = False,
) -> bool:
    """根据 Cloud Code 初检结果填充终态字段；返回 True 表示已终结可直接返回，False 表示需进入阶段 4 抓短链。"""
    result["validation_url"] = validation_url
    prefix = "通过 RT 校验" if via_rt else "账号已登录"
    if api_state == "ok":
        result["ok"] = True
        result["status"] = "no_verification_needed"
        result["message"] = f"{prefix}，Antigravity 状态正常，无需验证。"
        return True
    if api_state == "forbidden":
        result["ok"] = False
        result["status"] = "forbidden"
        result["message"] = f"{prefix}，但无权访问 Antigravity（非验证拦截）：{detail}"
        return True
    if api_state != "validation_required" or not validation_url:
        result["ok"] = False
        result["status"] = "error"
        result["message"] = f"{prefix}，但查询 Antigravity 验证状态失败：{detail}"
        return True
    if not fetch_qr_link:
        result["ok"] = True
        result["status"] = "validation_required"
        result["message"] = f"{prefix}且需要验证，已获取验证入口链接。"
        return True
    return False


def check_antigravity_status_by_rt(
    refresh_token: str,
    *,
    proxy: Optional[str] = None,
    email: str = "",
) -> Dict[str, Any]:
    """零浏览器纯接口检查 Antigravity 验证状态：直接使用 RT 刷新令牌并查询 Cloud Code。"""
    result = _new_result(email=str(email or "").strip())
    resolved_proxy = _resolve_proxy(proxy)
    try:
        access_token, effective_rt = refresh_antigravity_access_token(refresh_token, resolved_proxy)
        result["refresh_token"] = effective_rt
        if not result["email"]:
            result["email"] = _fetch_email(access_token, resolved_proxy)
        api_state, validation_url, detail = _check_cloudcode_status(access_token, resolved_proxy)
        _apply_cloudcode_terminal_result(
            result,
            api_state=api_state,
            validation_url=validation_url,
            detail=detail,
            fetch_qr_link=False,
            via_rt=True,
        )
    except _StageError as exc:
        result["status"] = exc.status
        result["message"] = exc.message
    except Exception as exc:
        result["status"] = "error"
        result["message"] = f"RT 状态检查异常：{type(exc).__name__}: {exc}"
    return result


def _fetch_email(access_token: str, proxy: Optional[str]) -> str:
    opener = _build_opener(proxy)
    req = urllib.request.Request(
        _OAUTH_USERINFO_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        method="GET",
    )
    try:
        with opener.open(req, timeout=15) as resp:
            return str(json.loads(resp.read().decode("utf-8")).get("email") or "").strip()
    except Exception:
        return ""


def _parse_cloudcode_error(raw_body: str) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "is_validation_required": False,
        "validation_url": "",
        "message": "",
    }
    try:
        data = json.loads(raw_body)
    except Exception:
        data = None

    if isinstance(data, dict):
        err = data.get("error") or {}
        out["message"] = str(err.get("message") or "").strip()
        for detail in err.get("details") or []:
            if not isinstance(detail, dict):
                continue
            meta = detail.get("metadata") or {}
            if detail.get("reason") == "VALIDATION_REQUIRED" or meta.get("validation_url"):
                out["is_validation_required"] = True
                if meta.get("validation_url") and not out["validation_url"]:
                    out["validation_url"] = str(meta["validation_url"]).strip()
            for link in detail.get("links") or []:
                if not isinstance(link, dict):
                    continue
                url = str(link.get("url") or "").strip()
                if url and not out["validation_url"] and "accounts.google.com/v3/signin/continue" in url:
                    out["validation_url"] = url

    low = raw_body.lower()
    if "validation_required" in low or "verify your account" in low:
        out["is_validation_required"] = True
        if not out["validation_url"]:
            m = re.search(r'https://accounts\.google\.com/[^\s"\'\\]+', raw_body)
            if m:
                out["validation_url"] = m.group(0)
    return out


def check_cloudcode_status_by_access_token(
    access_token: str,
    proxy: Optional[str] = None,
) -> Tuple[str, str, str]:
    """公共入口：凭已有短期 `access_token` 纯接口秒查 Cloud Code 状态（不发短信、零浏览器）。"""
    return _check_cloudcode_status(str(access_token or "").strip(), _resolve_proxy(proxy))


def inspect_antigravity_verify_page(page: Any) -> Tuple[str, str]:
    """
    单一真源：判定已打开的反重力验证入口页当前是否已直达目标终态（零点击、不发短信）。

    返回 `(status, detail)`：
    - `"already_verified"`：验证页直接跳转成功；
    - `"disabled"`：账号/服务停用或封禁；
    - `"face_ready"`：已到达含人脸自拍/多选项的一验选择页；
    - `"qr_ready"`：已到达纯扫码选择页或二维码/短链页；
    - `"continue"`：尚在加载或处于 Google 二次验证/密码门禁页（交由登录交互引擎继续配合完成）。
    """
    cur_url = str(getattr(page, "url", "") or "")
    cur_path = _url_path(cur_url)
    if _is_verified_success_url(cur_url):
        return "already_verified", "验证入口页直接跳转通过"

    try:
        body_text = str(page.inner_text("body") or "")
    except Exception:
        body_text = ""

    if _is_account_disabled_page(cur_url, body_text):
        return "disabled", "验证页显示账号或服务已被官方停用/封禁"

    if "/uplevelingstep/selection" in cur_path or "/signin/continue" in cur_path:
        sel_info = _classify_selection_page(body_text, _extract_selection_options_from_page(page))
        if sel_info["has_face_option"]:
            opts = " / ".join(str(x)[:30] for x in (sel_info["options"] or [])[:3])
            detail = f"已到达扫脸/一验选择页（{opts}）" if opts else "已到达扫脸/一验选择页"
            return "face_ready", detail
        if "/uplevelingstep/selection" in cur_path:
            if sel_info["reason"] == "qr_only":
                # 防止人脸自拍选项渲染略慢被抢先判为纯扫码，短暂复核 0.5s 再定性
                try:
                    wait_fn = getattr(page, "wait_for_timeout", None)
                    if callable(wait_fn):
                        wait_fn(500)
                    body_re = str(page.inner_text("body") or "")
                except Exception:
                    body_re = body_text
                sel_re = _classify_selection_page(body_re, _extract_selection_options_from_page(page))
                if sel_re["has_face_option"]:
                    opts = " / ".join(str(x)[:30] for x in (sel_re["options"] or [])[:3])
                    detail = f"已到达扫脸/一验选择页（{opts}）" if opts else "已到达扫脸/一验选择页"
                    return "face_ready", detail
                return "qr_ready", "验证选择页仅含扫码选项"
            return "continue", ""

    if "/qrcode" in cur_path:
        return "qr_ready", "已直达反重力扫码二维码页"

    if any(seg in cur_path for seg in ("/signin/continue", "/uplevelingstep/")) and re.search(
        r"(?:https?://)?g\.co/verify/[A-Za-z0-9_-]+",
        body_text,
    ):
        return "qr_ready", "已直达反重力扫码短链页"

    return "continue", ""


def _check_cloudcode_status(access_token: str, proxy: Optional[str]) -> Tuple[str, str, str]:
    """返回 `(api_state, validation_url, detail_msg)`；api_state 为 ok / validation_required / forbidden / error。"""
    opener = _build_opener(proxy)
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json",
        "User-Agent": _ANTIGRAVITY_UA,
    }
    project_id = ""

    for url in _LOAD_CODE_ASSIST_URLS:
        req = urllib.request.Request(
            url,
            data=json.dumps({"metadata": {"ideType": "ANTIGRAVITY"}}).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with opener.open(req, timeout=20) as resp:
                lca = json.loads(resp.read().decode("utf-8"))
                project_id = str(lca.get("cloudaicompanionProject") or "")
                for tier in lca.get("ineligibleTiers") or []:
                    if (
                        isinstance(tier, dict)
                        and tier.get("reasonCode") == "VALIDATION_REQUIRED"
                        and tier.get("validationUrl")
                    ):
                        return "validation_required", str(tier["validationUrl"]).strip(), ""
                break
        except urllib.error.HTTPError as exc:
            parsed = _parse_cloudcode_error(exc.read().decode("utf-8", errors="replace"))
            if exc.code == 403 and parsed["is_validation_required"]:
                return "validation_required", parsed["validation_url"], ""
            if exc.code < 500:
                break
        except Exception:
            continue

    body = json.dumps({"project": project_id} if project_id else {}).encode("utf-8")
    last_err = ""
    for url in _QUOTA_SUMMARY_URLS:
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with opener.open(req, timeout=20) as resp:
                _ = resp.read()
                return "ok", "", ""
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            parsed = _parse_cloudcode_error(raw)
            if exc.code == 403 and parsed["is_validation_required"]:
                return "validation_required", parsed["validation_url"], ""
            if exc.code == 403:
                return "forbidden", "", parsed["message"] or f"HTTP 403 ({url})"
            last_err = f"HTTP {exc.code}"
            if exc.code < 500:
                break
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"

    return "error", "", last_err or "Cloud Code 接口请求失败"


# ==============================================================================
# 阶段 4：打开验证页 -> 提取手机短链 & 二维码解码直达链（失败必截图）
# ==============================================================================
_TZ_CN = timezone(timedelta(hours=8))


def _now_iso_cn() -> str:
    return datetime.now(tz=_TZ_CN).isoformat(timespec="seconds")


def _emit_event(on_event: Optional[Callable[[str], None]], start_mono: float, msg: str) -> None:
    if on_event is None:
        return
    try:
        elapsed = round(max(0.0, time.monotonic() - start_mono), 1)
        on_event(f"[+{elapsed:5.1f}s] {msg}")
    except Exception:
        pass


def _record_desktop_trace(
    trace_out: Optional[Dict[str, Any]],
    start_mono: float,
    url: str,
    on_event: Optional[Callable[[str], None]] = None,
) -> None:
    """记录桌面端去重后的 URL 路径跳转时间轴（不含敏感查询 token，便于后续多变量因果复盘）。"""
    path = _url_path(url)
    if not path or path == "blank":
        return
    t_sec = round(max(0.0, time.monotonic() - start_mono), 2)
    if trace_out is not None:
        items = trace_out.setdefault("desktop_url_trace", [])
        changed = not items or items[-1].get("path") != path
        if changed:
            items.append({"ts": _now_iso_cn(), "t_sec": t_sec, "path": path})
            _emit_event(on_event, start_mono, f"[桌面] 页面跳转 -> {path}")
        if "/uplevelingstep/spinner" in path and "desktop_spinner_t_sec" not in trace_out:
            trace_out["desktop_spinner_t_sec"] = t_sec
    elif on_event is not None:
        _emit_event(on_event, start_mono, f"[桌面] 当前路径 -> {path}")


_PHONE_LIMIT_ERROR_MARKERS = (
    "请尝试换部设备或换个电话号码",
    "换个电话号码进行验证",
    "用于验证的次数过多",
    "此电话号码的验证次数过多",
    "請嘗試換部裝置或換個電話號碼",
    "用於驗證的次數過多",
    "try using another device or phone number",
    "used too many times for verification",
    "phone number has been used too many times",
)


def _classify_desktop_iap_error(url: str, body_text: str = "") -> Optional[Tuple[str, str]]:
    """识别发短信后桌面端是否跳转至 Google IAP 验证拒绝/报错页。

    返回 `(error_kind, body_snippet)` 或 `None`：
    - `phone_limit_exceeded`: 明确命中「设备或电话号码用于验证的次数过多」（中/繁/英双语实证文案）；
    - `desktop_iap_error`: 落到 `/challenge/iap/error` 但文案属于其他未分类错误（Fail-Closed，立即暴露现场文案而非盲等）。
    """
    path = _url_path(url)
    snippet = re.sub(r"\s+", " ", str(body_text or "")).strip()[:240]
    low = snippet.lower()
    is_phone_limit = any(marker in low for marker in _PHONE_LIMIT_ERROR_MARKERS)

    if "/challenge/iap/error" in path:
        return ("phone_limit_exceeded" if is_phone_limit else "desktop_iap_error"), snippet
    if is_phone_limit and "/qrcode" not in path:
        return "phone_limit_exceeded", snippet
    return None


_SUCCESS_AVATAR_SELECTORS = (
    'a[aria-label*="Google Account"]',
    'a[aria-label*="Google 账号"]',
    'a[aria-label*="Google 账户"]',
    'a[aria-label*="Google 帳戶"]',
    'button[aria-label*="Google Account"]',
    'button[aria-label*="Google 账号"]',
    'button[aria-label*="Google 账户"]',
    'button[aria-label*="Google 帳戶"]',
    '[aria-label*="Google Account"]',
    '[aria-label*="Google 账号"]',
    '[aria-label*="Google 账户"]',
    'devsite-user a[href*="SignOutOptions"]',
    "devsite-user a",
    "devsite-user button",
    'devsite-user [role="button"]',
    "a.gb_C",
    "a.gb_B",
    "a.gb_A",
)


def _is_account_popup_email_visible(page: Any, expected_email: str = "") -> bool:
    """检查点开右上角头像后，账号浮窗（Google OneBar iframe 或页面弹窗）是否已真实渲染出目标邮箱。"""
    target = str(expected_email or "").strip().lower()
    frames = getattr(page, "frames", None) or ()
    main_frame = getattr(page, "main_frame", None)
    for fr in frames:
        try:
            fr_url = str(getattr(fr, "url", "") or "").lower()
            if fr is main_frame:
                if target:
                    txt = str(fr.inner_text("body") or "").lower()
                    if target in txt:
                        return True
                continue
            # 确认浮窗 iframe 实际可见（非 display:none 隐藏占位）
            frame_el_fn = getattr(fr, "frame_element", None)
            if callable(frame_el_fn):
                box = frame_el_fn().bounding_box()
                if not box or box.get("width", 0) < 100 or box.get("height", 0) < 100:
                    continue
            if "ogs.google.com" in fr_url or "account" in fr_url or target:
                txt = str(fr.inner_text("body") or "").lower()
                if target:
                    if target in txt:
                        return True
                elif "@" in txt and "." in txt:
                    return True
        except Exception:
            continue
    return False


def _try_open_success_account_popup_and_capture(
    page: Any,
    *,
    label: str,
    screenshot_dir: Path,
    start_mono: float,
    expected_email: str = "",
    on_event: Optional[Callable[[str], None]] = None,
    avatar_wait_sec: float = 25.0,
    popup_wait_sec: float = 15.0,
) -> Tuple[str, bool]:
    """在身份验证成功页等待右上角头像异步渲染完成 -> 点开账号浮窗 -> 确认邮箱已显示后再截图。

    2026-12-28 真机实测：`developers.google.com` 的右上角 `devsite-user` 头像在 `domcontentloaded` 后约 9~10s 才渲染，
    点开后 `ogs.google.com/u/0/widget/account` 浮窗再需 5~6s 才显示邮箱；因此将两阶段等待上限分别设为 25s / 15s。
    返回 `(screenshot_path, email_visible)`（纯只读尽力而为，绝不阻断验证主流程）。
    """
    clicked_avatar = False
    email_visible = False
    target_email = str(expected_email or "").strip() or (label if "@" in str(label or "") else "")
    try:
        wait_deadline = time.monotonic() + max(0.0, float(avatar_wait_sec))
        while True:
            for sel in _SUCCESS_AVATAR_SELECTORS:
                loc = page.locator(sel)
                if loc.count() > 0 and loc.first.is_visible():
                    loc.first.click(timeout=4000)
                    clicked_avatar = True
                    break
            if clicked_avatar or time.monotonic() >= wait_deadline:
                break
            page.wait_for_timeout(400)
        if clicked_avatar:
            frames = getattr(page, "frames", None) or ()
            if frames:
                popup_deadline = time.monotonic() + max(0.0, float(popup_wait_sec))
                while True:
                    if _is_account_popup_email_visible(page, target_email):
                        email_visible = True
                        break
                    if time.monotonic() >= popup_deadline:
                        break
                    page.wait_for_timeout(400)
                # 邮箱出现后再给头像圆图与过渡动画 1.2s 落定，保证截图清晰完整
                page.wait_for_timeout(1200)
            else:
                # 兼容无 .frames 的轻量单测 Mock 页面
                page.wait_for_timeout(1200)
                if target_email:
                    try:
                        email_visible = target_email.lower() in str(page.inner_text("body") or "").lower()
                    except Exception:
                        email_visible = False
    except Exception:
        clicked_avatar = False
        email_visible = False

    shot = _save_screenshot(
        page,
        label=label,
        tag="auth_success",
        enabled=True,
        screenshot_dir=screenshot_dir,
    )
    if clicked_avatar and email_visible and shot:
        _emit_event(on_event, start_mono, f"[桌面] 已展开右上角账号浮窗并确认露出邮箱，已保存铁证截图: {shot}")
    elif clicked_avatar and shot:
        _emit_event(on_event, start_mono, f"[桌面] 已点开右上角头像并保存成功页截图（未能确认浮窗内邮箱文案）: {shot}")
    elif shot:
        _emit_event(
            on_event,
            start_mono,
            f"[桌面] 已保存成功页截图（超时未等到右上角头像渲染）: {shot}",
        )
    return shot, email_visible


def _wait_for_manual_page_close(
    page: Any,
    *,
    start_mono: float,
    on_event: Optional[Callable[[str], None]] = None,
) -> None:
    """保留可见「身份验证成功」窗口，等待操作者亲自检查/截图后手动关闭页面或 Chrome 窗口。"""
    _emit_event(
        on_event,
        start_mono,
        "[桌面] ⏸ 「身份验证成功」窗口已保留（不会自动关闭），请确认右上角账号/截图后直接关闭浏览器窗口即可结束...",
    )
    while True:
        try:
            if page.is_closed():
                break
            page.wait_for_timeout(500)
        except Exception:
            # 用户直接点击 Chrome 窗口右上角关闭整个浏览器时会触发 TargetClosedError
            break
    _emit_event(on_event, start_mono, "[桌面] 检测到浏览器窗口已关闭，正在收尾释放会话...")


def _is_account_disabled_page(url: str, body_text: str = "") -> bool:
    """识别桌面验证页在过完短信后是否直接跳到了 Google 账号停用/封禁页（便于立即截证并结束等待）。"""
    path = _url_path(url)
    if any(seg in path for seg in ("/disabled", "/signin/rejected", "/appeal")):
        return True
    low = str(body_text or "").lower()
    return any(
        marker in low
        for marker in (
            "访问权限已被锁定",
            "此账号已于",
            "account has been disabled",
            "your google account is disabled",
            "violation of terms of service",
        )
    )


def _extract_qr_link_on_page(
    context: Any,
    *,
    validation_url: str,
    label: str,
    expected_email: str = "",
    save_qr_image: bool,
    qr_dir: Path,
    save_error_screenshot: bool,
    screenshot_dir: Path,
    wait_for_verify_sec: int,
    timeout_sec: float,
    on_qr_ready: Optional[Callable[[Dict[str, Any]], Any]] = None,
    trace_out: Optional[Dict[str, Any]] = None,
    trace_start_mono: Optional[float] = None,
    on_event: Optional[Callable[[str], None]] = None,
    finish_hold_sec: float = 0.0,
    capture_success_screenshot: bool = False,
    hold_on_success_until_closed: bool = False,
    on_before_success_hold: Optional[Callable[[], bool]] = None,
    stop_on_face_option: bool = False,
    totp_secret: str = "",
) -> Dict[str, Any]:
    start_mono = trace_start_mono if trace_start_mono is not None else time.monotonic()
    out: Dict[str, Any] = {
        "short_url": "",
        "qr_url": "",
        "qr_image": "",
        "verified": False,
        "disabled": False,
        "desktop_error_kind": "",
        "desktop_error_text": "",
        "desktop_waited": False,
        "desktop_final_url": "",
        "screenshot": "",
        "success_screenshot_has_email": False,
        "error_status": "",
        "message": "",
    }
    page = context.new_page()
    try:
        try:
            page.goto(
                validation_url,
                wait_until="domcontentloaded",
                timeout=int(max(10.0, timeout_sec) * 1000),
            )
        except Exception as exc:
            out["error_status"] = "qr_failed"
            out["screenshot"] = _save_screenshot(
                page, label=label, tag="verify_goto_err", enabled=save_error_screenshot, screenshot_dir=screenshot_dir
            )
            out["message"] = f"已拿到验证入口链接，但打开验证页失败（详见截图）：{type(exc).__name__}"
            return out

        deadline = time.time() + timeout_sec
        clicked_qr_option = False
        selection_seen_at: Optional[float] = None
        selection_qr_only_checks = 0
        selection_face_logged = False
        short_only_seen_at: Optional[float] = None
        verify_totp_attempts = 0
        verify_selection_totp_clicked = False
        verify_try_another_way_clicked = False

        while time.time() < deadline:
            cur_url = str(page.url or "")
            cur_path = _url_path(cur_url)
            _record_desktop_trace(trace_out, start_mono, cur_url, on_event=on_event)

            if _is_verified_success_url(cur_url):
                out["verified"] = True
                if trace_out is not None:
                    trace_out["desktop_verified"] = True
                    trace_out["desktop_verified_t_sec"] = round(max(0.0, time.monotonic() - start_mono), 2)
                _emit_event(on_event, start_mono, "[桌面] 验证页直接落地 auth_success_gemini")
                out["message"] = "账号已登录，打开验证页后直接通过验证。"
                if capture_success_screenshot or hold_on_success_until_closed:
                    page.wait_for_timeout(1200)
                    should_proceed = True
                    if on_before_success_hold is not None:
                        try:
                            should_proceed = bool(on_before_success_hold())
                        except Exception:
                            should_proceed = True
                    if should_proceed:
                        shot, has_email = _try_open_success_account_popup_and_capture(
                            page,
                            label=label,
                            expected_email=expected_email,
                            screenshot_dir=screenshot_dir,
                            start_mono=start_mono,
                            on_event=on_event,
                        )
                        if shot:
                            out["screenshot"] = shot
                        out["success_screenshot_has_email"] = bool(has_email)
                        if trace_out is not None:
                            trace_out["success_screenshot_has_email"] = bool(has_email)
                        if hold_on_success_until_closed:
                            _wait_for_manual_page_close(page, start_mono=start_mono, on_event=on_event)
                return out

            # 注意：/challenge/iap/qrcode 是正常二维码页，不视为登录阻断；
            # 所有路由判断严格基于 cur_path，防止 ?continue=.../uplevelingstep/selection 等查询参数误触发。
            if "/qrcode" not in cur_path:
                gate = _classify_auth_gate_url(cur_url)
                if gate is not None:
                    gate_kind, gate_hint = gate
                    if (
                        gate_kind in ("dp", "2fa_other", "reauth_other")
                        and "/challenge/selection" not in cur_path
                        and _has_reusable_totp_secret(totp_secret)
                        and not verify_try_another_way_clicked
                    ):
                        verify_try_another_way_clicked = True
                        if _try_click_try_another_way(page, from_path=cur_path):
                            _emit_event(on_event, start_mono, f"[桌面] 验证页遇到 {gate_hint} 但已持有 2FA 密钥，已点击「更多验证方法」切换验证器...")
                            continue
                    if (
                        gate_kind == "2fa_other"
                        and "/challenge/selection" in cur_path
                        and _has_reusable_totp_secret(totp_secret)
                        and not verify_selection_totp_clicked
                    ):
                        verify_selection_totp_clicked = True
                        if _try_click_totp_on_selection_page(page):
                            _emit_event(on_event, start_mono, "[桌面] 验证入口选择页检测到身份验证器，已自动点击进入 2FA 填码...")
                            continue
                    if (
                        gate_kind == "totp"
                        and _has_reusable_totp_secret(totp_secret)
                        and verify_totp_attempts < 2
                    ):
                        verify_totp_attempts += 1
                        _emit_event(on_event, start_mono, f"[桌面] 验证页触发 2FA，正在使用 2FA 密钥自动填码（第 {verify_totp_attempts}/2 次）...")
                        submitted, sub_reason = _try_submit_totp_on_page(page, totp_secret)
                        if submitted and sub_reason == "left_totp":
                            _emit_event(on_event, start_mono, "[桌面] 验证页 2FA 自动填码已通过，继续加载验证页...")
                            continue
                        if submitted and verify_totp_attempts < 2:
                            page.wait_for_timeout(1000)
                            continue
                    page.wait_for_timeout(600)
                    out["screenshot"] = _save_screenshot(
                        page,
                        label=label,
                        tag=f"verify_{gate_kind}",
                        enabled=save_error_screenshot,
                        screenshot_dir=screenshot_dir,
                    )
                    out["error_status"] = "oauth_2fa_required" if gate_kind in ("totp", "dp", "2fa_other") else "qr_failed"
                    out["message"] = f"已拿到验证入口链接，但进入验证页后 Google 要求{gate_hint}（详见截图）。"
                    return out

            # Google 经常在 path 仍为 /signin/continue 时就已把二维码和 g.co/verify/... 渲染到 DOM 中
            # （延迟 3~4 秒才 replaceState 为 /qrcode），因此只要页面已出现短链或二维码就直接提取。
            body_text = ""
            if any(seg in cur_path for seg in ("/qrcode", "/signin/continue", "/uplevelingstep/")):
                try:
                    qr_src = page.evaluate(
                        """() => {
                            for (const el of document.querySelectorAll('img')) {
                                const r = el.getBoundingClientRect();
                                const s = el.getAttribute('src') || '';
                                if (r.width >= 100 && s.startsWith('data:image/')) return s;
                            }
                            return null;
                        }"""
                    )
                    body_text = page.inner_text("body")
                except Exception:
                    qr_src = None
                    body_text = ""

                m_short = re.search(
                    r"(?:https?://)?(g\.co/verify/[A-Za-z0-9_-]+)", body_text
                )
                if m_short:
                    out["short_url"] = "https://" + m_short.group(1)
                    if short_only_seen_at is None:
                        short_only_seen_at = time.time()

                if qr_src and "base64," in qr_src:
                    raw_png = base64.b64decode(qr_src.split("base64,", 1)[1])
                    out["qr_url"] = _decode_qr_png(raw_png)
                    if save_qr_image:
                        qr_dir.mkdir(parents=True, exist_ok=True)
                        qr_file = qr_dir / f"{_safe_stem(label)}_qr.png"
                        qr_file.write_bytes(raw_png)
                        out["qr_image"] = str(qr_file.resolve())
                    if out["short_url"] or out["qr_url"]:
                        break

                # 若已拿到 g.co/verify 短链但页面 2 秒内未出现 data:image 二维码（如未来改用 SVG/Canvas），直接返回短链
                if out["short_url"] and short_only_seen_at is not None and (time.time() - short_only_seen_at >= 2.0):
                    break

            if "/uplevelingstep/selection" in cur_path and not clicked_qr_option:
                if selection_seen_at is None:
                    selection_seen_at = time.time()
                try:
                    sel_body_text = body_text or page.inner_text("body")
                except Exception:
                    sel_body_text = body_text or ""
                dom_opts = _extract_selection_options_from_page(page)
                sel_info = _classify_selection_page(sel_body_text, dom_opts)
                if trace_out is not None:
                    trace_out["selection_seen"] = True
                    if sel_info["options"]:
                        trace_out["selection_options"] = list(sel_info["options"])
                    if sel_info["has_face_option"]:
                        trace_out["has_face_option"] = True
                        trace_out["face_option_reason"] = str(sel_info["reason"] or "")
                        if sel_info["matched_marker"]:
                            trace_out["face_option_marker"] = str(sel_info["matched_marker"])
                    else:
                        trace_out.setdefault("has_face_option", False)

                if sel_info["has_face_option"]:
                    if stop_on_face_option:
                        shot = _save_screenshot(
                            page,
                            label=label,
                            tag="face_verify_option",
                            enabled=save_error_screenshot,
                            screenshot_dir=screenshot_dir,
                        )
                        out["error_status"] = "face_verify_available"
                        out["screenshot"] = shot
                        opt_summary = " | ".join(sel_info["options"][:4])
                        opt_part = f"；页面选项：{opt_summary}" if opt_summary else ""
                        if sel_info["reason"] == "face_keyword":
                            out["message"] = (
                                f"检测到人脸/自拍验证选项（命中「{sel_info['matched_marker']}」{opt_part}），"
                                "属于一验双选项页面，已自动暂停并保存现场截图（未点击扫码、未发送短信）；"
                                "建议先让用户自行完成人脸一验后再跑二验扫码。"
                            )
                        else:
                            out["message"] = (
                                f"检测到验证选择页存在 {sel_info['option_count']} 个可选项（{opt_summary}），"
                                "疑似包含人脸/其他一验选项，已按保守策略自动暂停并保存现场截图（未点击扫码、未发送短信）。"
                            )
                        _emit_event(
                            on_event,
                            start_mono,
                            f"[桌面] ⏸ 识别到人脸/一验多选项页（reason={sel_info['reason']}），已自动暂停（未发短信），现场截图: {shot}",
                        )
                        if finish_hold_sec > 0:
                            _emit_event(on_event, start_mono, f"[桌面] 窗口停留 {finish_hold_sec:.0f}s 供肉眼查看后关闭...")
                            page.wait_for_timeout(int(finish_hold_sec * 1000))
                        return out
                    if not selection_face_logged:
                        selection_face_logged = True
                        _emit_event(
                            on_event,
                            start_mono,
                            f"[桌面] 检测到人脸/多选项一验页（reason={sel_info['reason']}），因 stop_on_face_option=False 继续点击扫码...",
                        )

                # 开启 stop_on_face_option 时，首次看到疑似单选项扫码先多等 1 轮确认（约 0.5s），
                # 防止人脸自拍选项渲染略慢被抢先点进扫码页。
                if stop_on_face_option and sel_info["reason"] == "qr_only" and selection_qr_only_checks < 1:
                    selection_qr_only_checks += 1
                    page.wait_for_timeout(500)
                    continue

                try:
                    for opt_text in _QR_OPTION_TEXTS:
                        loc = page.get_by_text(opt_text, exact=False)
                        if loc.count() > 0 and loc.first.is_visible():
                            loc.first.click()
                            clicked_qr_option = True
                            page.wait_for_timeout(800)
                            break
                except Exception:
                    pass
                if clicked_qr_option:
                    continue
                # 慢代理下选择页按钮渲染可能超过 4 秒，放宽至 8 秒再判定确实无扫码选项
                if time.time() - selection_seen_at >= 8.0:
                    out["error_status"] = "qr_failed"
                    out["screenshot"] = _save_screenshot(
                        page, label=label, tag="no_qr_option", enabled=save_error_screenshot, screenshot_dir=screenshot_dir
                    )
                    out["message"] = "已拿到验证入口链接，但验证选择页没有「扫描二维码」选项（详见截图）。"
                    return out
            elif "/uplevelingstep/selection" not in cur_path:
                selection_seen_at = None
                selection_qr_only_checks = 0

            page.wait_for_timeout(400)

        if not out["short_url"] and not out["qr_url"]:
            out["error_status"] = "qr_failed"
            out["screenshot"] = _save_screenshot(
                page, label=label, tag="qr_timeout", enabled=save_error_screenshot, screenshot_dir=screenshot_dir
            )
            out["message"] = "已拿到验证入口链接，但提取手机短链/二维码超时（详见截图）。"
            return out

        if trace_out is not None:
            trace_out["qr_ready_t_sec"] = round(max(0.0, time.monotonic() - start_mono), 2)
        _emit_event(
            on_event,
            start_mono,
            f"[桌面] 已捕获二维码/短链: {out['short_url'] or out['qr_url'][:60]}",
        )

        should_wait_desktop = wait_for_verify_sec > 0
        if on_qr_ready is not None:
            # 桌面二维码原网页必须保持打开并持续 pump 事件循环，否则手机发完短信后桌面端无法承接
            # 跳转至 continue=.../auth_success_gemini，导致账号仍停留在 validation_required。
            # 子线程执行 on_qr_ready（可安全运行异步 Playwright 解析短链+发短信），主线程保活桌面页。
            cb_result: Dict[str, Any] = {"val": None, "err": None}

            def _run_cb() -> None:
                try:
                    cb_result["val"] = on_qr_ready(dict(out))
                except BaseException as exc:  # noqa: BLE001
                    cb_result["err"] = exc

            worker = threading.Thread(target=_run_cb, name="antigravity-on-qr-ready", daemon=True)
            worker.start()
            while worker.is_alive():
                cur_w_url = str(page.url or "")
                _record_desktop_trace(trace_out, start_mono, cur_w_url, on_event=on_event)
                if _is_verified_success_url(cur_w_url):
                    out["verified"] = True
                    if trace_out is not None and "desktop_verified_t_sec" not in trace_out:
                        trace_out["desktop_verified"] = True
                        trace_out["desktop_verified_t_sec"] = round(max(0.0, time.monotonic() - start_mono), 2)
                page.wait_for_timeout(500)
            worker.join()
            if cb_result["err"] is not None:
                raise cb_result["err"]
            if cb_result["val"] is False:
                should_wait_desktop = False

        out["desktop_waited"] = bool(should_wait_desktop)
        if should_wait_desktop and not out["verified"]:
            wait_deadline = time.time() + max(1, int(wait_for_verify_sec))
            while time.time() < wait_deadline:
                cur_url = str(page.url or "")
                out["desktop_final_url"] = cur_url
                _record_desktop_trace(trace_out, start_mono, cur_url, on_event=on_event)
                if _is_verified_success_url(cur_url):
                    page.wait_for_timeout(1500)
                    out["verified"] = True
                    out["desktop_final_url"] = str(page.url or cur_url)
                    if trace_out is not None:
                        trace_out["desktop_verified"] = True
                        trace_out["desktop_verified_t_sec"] = round(max(0.0, time.monotonic() - start_mono), 2)
                    _emit_event(on_event, start_mono, "[桌面] 已自动跳转至 auth_success_gemini！")
                    break
                cur_path = _url_path(cur_url)
                if "/qrcode" not in cur_path and "/uplevelingstep/spinner" not in cur_path:
                    try:
                        body_txt = page.inner_text("body")
                    except Exception:
                        body_txt = ""
                    if _is_account_disabled_page(cur_url, body_txt):
                        out["disabled"] = True
                        if trace_out is not None:
                            trace_out["desktop_disabled"] = True
                        out["screenshot"] = _save_screenshot(
                            page,
                            label=label,
                            tag="post_sms_disabled",
                            enabled=save_error_screenshot,
                            screenshot_dir=screenshot_dir,
                        )
                        _emit_event(on_event, start_mono, f"[桌面] 检测到账号停用/封禁页，已截证: {out['screenshot']}")
                        out["message"] = "手机短信验证已触发，但桌面端跳转显示该账号/服务已被官方停用或封禁（详见截图）。"
                        break

                    # 若刚切到 /challenge/iap/error 且正文尚未渲染完成，短暂等待一次再判定中英文文案
                    iap_err = _classify_desktop_iap_error(cur_url, body_txt)
                    if iap_err is not None and iap_err[0] == "desktop_iap_error" and "/challenge/iap/error" in cur_path:
                        page.wait_for_timeout(800)
                        try:
                            body_txt = page.inner_text("body")
                        except Exception:
                            pass
                        iap_err = _classify_desktop_iap_error(cur_url, body_txt) or iap_err

                    if iap_err is not None:
                        err_kind, err_snippet = iap_err
                        out["desktop_error_kind"] = err_kind
                        out["desktop_error_text"] = err_snippet
                        if trace_out is not None:
                            trace_out["desktop_error_kind"] = err_kind
                            trace_out["desktop_error_text"] = err_snippet
                            trace_out["desktop_error_t_sec"] = round(max(0.0, time.monotonic() - start_mono), 2)
                        shot_tag = "post_sms_phone_limit" if err_kind == "phone_limit_exceeded" else "post_sms_iap_error"
                        out["screenshot"] = _save_screenshot(
                            page,
                            label=label,
                            tag=shot_tag,
                            enabled=save_error_screenshot,
                            screenshot_dir=screenshot_dir,
                        )
                        if err_kind == "phone_limit_exceeded":
                            _emit_event(
                                on_event,
                                start_mono,
                                f"[桌面] Google 拒收：设备或电话号码用于验证的次数过多（/challenge/iap/error），已截证: {out['screenshot']}",
                            )
                            out["message"] = (
                                "手机短信已发出，但桌面端跳转报错「请尝试换部设备或换个电话号码进行验证」（"
                                "当前发信号码或设备验证次数过多，详见截图）。"
                            )
                        else:
                            _emit_event(
                                on_event,
                                start_mono,
                                f"[桌面] 检测到桌面验证错误页（/challenge/iap/error），已截证: {out['screenshot']} | 摘要={err_snippet[:80]}",
                            )
                            out["message"] = (
                                f"手机短信已发出，但桌面端跳转至验证报错页（详见截图）：{err_snippet[:120] or cur_path}"
                            )
                        break
                page.wait_for_timeout(600)

            if not out["verified"] and not out["disabled"] and not out["desktop_error_kind"] and on_qr_ready is not None:
                out["desktop_final_url"] = str(page.url or "")
                out["screenshot"] = _save_screenshot(
                    page,
                    label=label,
                    tag="post_sms_desktop",
                    enabled=save_error_screenshot,
                    screenshot_dir=screenshot_dir,
                )
                _emit_event(on_event, start_mono, f"[桌面] 保活超时未跳成功页，已保存现场截图: {out['screenshot']}")
        elif out["verified"]:
            page.wait_for_timeout(1500)
            out["desktop_final_url"] = str(page.url or "")

        if out["verified"] and (capture_success_screenshot or hold_on_success_until_closed):
            # 先执行 Cloud Code 复核（顺带给 developers.google.com 顶部导航栏与头像自然渲染时间）：
            # 只有确认彻底放行（api_state == ok）才展开右上角截图（并在可见模式下保留窗口）；
            # 若仍为 validation_required（刚过一验立刻弹二验），立刻结束本轮，避免产出假完成截图或卡住后续二验！
            should_proceed = True
            if on_before_success_hold is not None:
                try:
                    should_proceed = bool(on_before_success_hold())
                except Exception:
                    should_proceed = True
            if should_proceed:
                shot, has_email = _try_open_success_account_popup_and_capture(
                    page,
                    label=label,
                    expected_email=expected_email,
                    screenshot_dir=screenshot_dir,
                    start_mono=start_mono,
                    on_event=on_event,
                )
                if shot:
                    out["screenshot"] = shot
                out["success_screenshot_has_email"] = bool(has_email)
                if trace_out is not None:
                    trace_out["success_screenshot_has_email"] = bool(has_email)
                if hold_on_success_until_closed:
                    _wait_for_manual_page_close(page, start_mono=start_mono, on_event=on_event)
        elif finish_hold_sec > 0:
            _emit_event(on_event, start_mono, f"[桌面] 窗口停留 {finish_hold_sec:.0f}s 供肉眼查看后关闭...")
            page.wait_for_timeout(int(finish_hold_sec * 1000))

        if trace_out is not None:
            trace_out.setdefault("desktop_verified", bool(out["verified"]))
            trace_out.setdefault("desktop_disabled", bool(out["disabled"]))
            trace_out.setdefault("desktop_error_kind", str(out["desktop_error_kind"] or ""))
            trace_out.setdefault("desktop_error_text", str(out["desktop_error_text"] or ""))
        return out
    except Exception as exc:
        out["error_status"] = "qr_failed"
        out["screenshot"] = _save_screenshot(
            page, label=label, tag="verify_exc", enabled=save_error_screenshot, screenshot_dir=screenshot_dir
        )
        out["message"] = f"处理验证页异常（详见截图）：{type(exc).__name__}: {exc}"
        return out
    finally:
        try:
            page.close()
        except Exception:
            pass


# ==============================================================================
# 核心公共管线
# ==============================================================================
def _run_pipeline_with_context(
    context: Any,
    *,
    result: Dict[str, Any],
    label: str,
    proxy: Optional[str],
    headless: bool,
    fetch_qr_link: bool,
    save_qr_image: bool,
    qr_dir: Path,
    save_error_screenshot: bool,
    screenshot_dir: Path,
    wait_for_verify_sec: int,
    timeout_sec: float,
    on_qr_ready: Optional[Callable[[Dict[str, Any]], Any]] = None,
    trace_out: Optional[Dict[str, Any]] = None,
    on_event: Optional[Callable[[str], None]] = None,
    finish_hold_sec: float = 0.0,
    capture_success_screenshot: bool = False,
    hold_on_success_until_closed: bool = False,
    stop_on_face_option: bool = False,
    totp_secret: str = "",
    refresh_token: str = "",
    force_consent: bool = False,
    pre_access_token: str = "",
    pre_validation_url: str = "",
) -> Dict[str, Any]:
    start_mono = time.monotonic()
    access_token = str(pre_access_token or "").strip()
    validation_url = str(pre_validation_url or "").strip()
    active_rt = str(refresh_token or result.get("refresh_token") or "").strip()

    if access_token and validation_url:
        # 已在外层通过 RT 纯接口拿到了 access_token 与 validation_url，彻底跳过浏览器 OAuth 阶段
        result["validation_url"] = validation_url
        if active_rt:
            result["refresh_token"] = active_rt
        _emit_event(
            on_event,
            start_mono,
            f"[桌面] 已凭 RT 跳过 OAuth 授权 ({result['email'] or label})，直接进入验证页...",
        )
    else:
        used_rt = False
        if active_rt:
            _emit_event(
                on_event,
                start_mono,
                f"[RT] 正在用已保存 RT 检查账号 ({result['email'] or label})...",
            )
            try:
                access_token, effective_rt = refresh_antigravity_access_token(active_rt, proxy)
                active_rt = effective_rt
                result["refresh_token"] = effective_rt
                if not result["email"]:
                    result["email"] = _fetch_email(access_token, proxy)
                used_rt = True
            except _StageError as exc:
                if exc.status != "rt_invalid":
                    raise
                _emit_event(
                    on_event,
                    start_mono,
                    "[RT] 已保存 RT 已失效，自动回退浏览器重新授权获取新 RT...",
                )
                active_rt = ""
                force_consent = True

        if not used_rt:
            _emit_event(
                on_event,
                start_mono,
                f"[桌面] 开始检查账号 ({result['email'] or label})，正在执行 OAuth 授权...",
            )
            # 1. OAuth 获取授权码（通过即确证已登录）
            code, redirect_uri = _obtain_oauth_code(
                context=context,
                email=result["email"],
                label=label,
                timeout_sec=timeout_sec,
                interactive_wait=not headless,
                save_error_screenshot=save_error_screenshot,
                screenshot_dir=screenshot_dir,
                totp_secret=totp_secret,
                force_consent=force_consent,
                on_event=on_event,
                start_mono=start_mono,
            )
            result["logged_in"] = True

            # 2. 换取 access_token（并保留可能下发的长期凭证 RT）
            tok = _exchange_code(code, redirect_uri, proxy)
            access_token = str(tok.get("access_token") or "")
            new_rt = str(tok.get("refresh_token") or "").strip()
            if new_rt:
                active_rt = new_rt
                result["refresh_token"] = new_rt
            if not access_token:
                raise _StageError(
                    status="error",
                    logged_in=True,
                    message="OAuth 未返回有效的 access_token。",
                )
            if not result["email"]:
                result["email"] = _fetch_email(access_token, proxy)
            _emit_event(
                on_event,
                start_mono,
                f"[桌面] OAuth 完成 ({result['email'] or label})，正在查询 Cloud Code 状态...",
            )

        # 3. 检查 Cloud Code 验证状态
        api_state, validation_url, detail = _check_cloudcode_status(access_token, proxy)
        _emit_event(on_event, start_mono, f"[桌面] Cloud Code 初检结果: api_state={api_state}")

        if _apply_cloudcode_terminal_result(
            result,
            api_state=api_state,
            validation_url=validation_url,
            detail=detail,
            fetch_qr_link=fetch_qr_link,
            via_rt=used_rt,
        ):
            return result

    # 4. 打开验证页提取手机短链与二维码链接（传入 on_qr_ready 时全程保活桌面二维码页直到完成跳转）
    post_check_cache: Dict[str, Any] = {}
    token_box: Dict[str, str] = {"access_token": access_token, "rt": active_rt}

    def _query_cloudcode_with_refresh() -> Tuple[str, str, str]:
        st, vurl, dtl = _check_cloudcode_status(token_box["access_token"], proxy)
        if st == "error" and "401" in str(dtl or "") and token_box["rt"]:
            try:
                new_at, new_rt = refresh_antigravity_access_token(token_box["rt"], proxy)
                token_box["access_token"] = new_at
                token_box["rt"] = new_rt
                result["refresh_token"] = new_rt
                st, vurl, dtl = _check_cloudcode_status(new_at, proxy)
            except _StageError:
                pass
        return st, vurl, dtl

    def _run_cloudcode_post_check(desktop_verified: bool) -> Tuple[str, str, str]:
        if "result" in post_check_cache:
            return post_check_cache["result"]
        post_checks = trace_out.setdefault("post_checks", []) if trace_out is not None else None
        post_state, post_val_url, post_detail = _query_cloudcode_with_refresh()
        _emit_event(on_event, start_mono, f"[复核] Cloud Code 第 1 次复核: api_state={post_state}")
        if post_checks is not None:
            post_checks.append(
                {
                    "attempt": 1,
                    "ts": _now_iso_cn(),
                    "t_sec": round(max(0.0, time.monotonic() - start_mono), 2),
                    "api_state": post_state,
                    "detail": post_detail,
                }
            )
        if post_state == "validation_required" and desktop_verified:
            # Google auth_success_gemini 落态到 Cloud Code 偶有几秒传播延迟，等待 4s 后复测一次确认真值
            time.sleep(4.0)
            post_state, post_val_url, post_detail = _query_cloudcode_with_refresh()
            _emit_event(on_event, start_mono, f"[复核] Cloud Code 第 2 次复核: api_state={post_state}")
            if post_checks is not None:
                post_checks.append(
                    {
                        "attempt": 2,
                        "ts": _now_iso_cn(),
                        "t_sec": round(max(0.0, time.monotonic() - start_mono), 2),
                        "api_state": post_state,
                        "detail": post_detail,
                    }
                )
        post_check_cache["result"] = (post_state, post_val_url, post_detail)
        return post_state, post_val_url, post_detail

    effective_hold_until_closed = bool(hold_on_success_until_closed and not headless)
    effective_capture_success = bool(capture_success_screenshot)
    need_success_gate = bool(effective_capture_success or effective_hold_until_closed)

    def _before_success_hold() -> bool:
        if on_qr_ready is not None:
            ps, _pv, _pd = _run_cloudcode_post_check(True)
            if ps == "ok":
                _emit_event(on_event, start_mono, "[复核] ✅ Antigravity 接口已确认彻底放行通过！")
                return True
            if ps == "validation_required":
                _emit_event(
                    on_event,
                    start_mono,
                    "[复核] ⚠️ 桌面虽跳「身份验证成功」，但 Cloud Code 仍返回 validation_required（刚过一验紧接着触发二验），跳过假完成截图并进入下一轮！",
                )
                return False
            _emit_event(on_event, start_mono, f"[复核] ⚠️ Cloud Code 复核状态={ps}，结束本轮保留等待。")
            return False
        return True

    _emit_event(on_event, start_mono, "[桌面] 正在打开验证页提取二维码/短链...")
    qr_info = _extract_qr_link_on_page(
        context=context,
        validation_url=validation_url,
        label=result["email"] or label,
        expected_email=result["email"],
        save_qr_image=save_qr_image,
        qr_dir=qr_dir,
        save_error_screenshot=save_error_screenshot,
        screenshot_dir=screenshot_dir,
        wait_for_verify_sec=wait_for_verify_sec,
        timeout_sec=timeout_sec,
        on_qr_ready=on_qr_ready,
        trace_out=trace_out,
        trace_start_mono=start_mono,
        on_event=on_event,
        finish_hold_sec=finish_hold_sec if not headless else 0.0,
        capture_success_screenshot=effective_capture_success,
        hold_on_success_until_closed=effective_hold_until_closed,
        on_before_success_hold=_before_success_hold if need_success_gate else None,
        stop_on_face_option=stop_on_face_option,
        totp_secret=totp_secret,
    )
    result["short_url"] = qr_info["short_url"]
    result["qr_url"] = qr_info["qr_url"]
    result["qr_image"] = qr_info["qr_image"]
    result["screenshot"] = qr_info["screenshot"]

    if qr_info["verified"] and not qr_info["short_url"] and not qr_info["qr_url"]:
        result["ok"] = True
        result["status"] = "already_verified"
        result["message"] = qr_info["message"] or "账号已登录，反重力验证已通过。"
        return result

    if qr_info.get("disabled"):
        result["ok"] = False
        result["status"] = "forbidden"
        result["message"] = qr_info["message"] or "过验后页面显示账号或服务已被官方停用/封禁（详见截图）。"
        return result

    if qr_info.get("desktop_error_kind"):
        err_kind = str(qr_info["desktop_error_kind"])
        result["ok"] = False
        result["status"] = err_kind
        result["message"] = qr_info["message"] or (
            "桌面验证页返回「请尝试换部设备或换个电话号码进行验证」（当前发信号码/设备验证次数过多，详见截图）。"
            if err_kind == "phone_limit_exceeded"
            else "桌面验证页跳转至报错页（/challenge/iap/error，详见截图）。"
        )
        return result

    if result["short_url"] or result["qr_url"]:
        # 若调用方在桌面页保活期间执行了发短信/等待，做一次 0 成本 Cloud Code 接口实锤复核，避免“假通过”
        if on_qr_ready is not None and qr_info.get("desktop_waited"):
            post_state, post_val_url, post_detail = _run_cloudcode_post_check(bool(qr_info["verified"]))
            if post_val_url:
                result["validation_url"] = post_val_url
            if post_state == "ok":
                result["ok"] = True
                result["status"] = "already_verified"
                result["message"] = "桌面二维码页已跳转完成，且 Antigravity 接口复核通过（账号现已正常可用）。"
                return result
            if post_state == "forbidden":
                result["ok"] = False
                result["status"] = "forbidden"
                result["message"] = f"验证流程已执行，但 Antigravity 复核返回无权访问/服务受限：{post_detail}"
                return result
            if qr_info["verified"]:
                result["ok"] = False
                result["status"] = "validation_required"
                saw_selection = bool(
                    trace_out
                    and any(
                        "/uplevelingstep/selection" in str(it.get("path") or "")
                        for it in (trace_out.get("desktop_url_trace") or [])
                    )
                )
                result["message"] = (
                    "桌面页已跳至验证成功页，但 Antigravity 复核仍提示需要验证（本轮经过 /uplevelingstep/selection 一验选择页，属刚过一验后紧接着触发二验）。"
                    if saw_selection
                    else "桌面页已跳至验证成功页，但 Antigravity 复核仍提示需要验证（可能刚过一验又触发二验，或存在同步延迟）。"
                )
                return result
            result["ok"] = False
            result["status"] = "qr_ready"
            result["message"] = (
                "桌面二维码页在保活时间内尚未跳转完成，且 Antigravity 复核仍需验证（详见现场截图）。"
            )
            return result

        result["ok"] = True
        result["status"] = "already_verified" if qr_info["verified"] else "qr_ready"
        result["message"] = (
            "账号已登录，反重力扫码验证已通过。"
            if qr_info["verified"]
            else "账号已登录，需要反重力验证，已成功获取手机短链。"
        )
        return result

    result["ok"] = False
    result["status"] = qr_info["error_status"] or "qr_failed"
    result["message"] = qr_info["message"] or "账号已登录且需验证，但未能提取到手机短链。"
    return result


# ==============================================================================
# 对外主入口函数
# ==============================================================================
def get_antigravity_verify_link(
    profile_dir: str | Path = "",
    *,
    refresh_token: str = "",
    force_consent: bool = False,
    proxy: Optional[str] = None,
    headless: bool = True,
    fetch_qr_link: bool = True,
    save_qr_image: bool = True,
    save_error_screenshot: bool = True,
    screenshot_dir: Optional[str | Path] = None,
    qr_dir: Optional[str | Path] = None,
    wait_for_verify_sec: int = 0,
    timeout_sec: float = 30.0,
    lock_timeout_sec: float = 15.0,
    on_qr_ready: Optional[Callable[[Dict[str, Any]], Any]] = None,
    trace_out: Optional[Dict[str, Any]] = None,
    on_event: Optional[Callable[[str], None]] = None,
    finish_hold_sec: float = 0.0,
    capture_success_screenshot: bool = False,
    hold_on_success_until_closed: bool = False,
    stop_on_face_option: bool = False,
    totp_secret: str = "",
) -> Dict[str, Any]:
    """
    检查 Antigravity 验证状态并在需要时提取手机短链，返回精简 11 字段字典。

    优先通道（RT-first）：
    - 传入 `refresh_token` 时先走纯 HTTP 刷新令牌 + Cloud Code 状态查询（零浏览器）：
      若无需验证 / 无权 / 仅查状态则立即返回；仅当确需扫码抓短链（`fetch_qr_link=True`）时才打开
      `profile_dir` 直达验证页，彻底跳过浏览器 OAuth 授权。
    - 若传入的 `refresh_token` 已失效（`rt_invalid`），当提供了有效 `profile_dir` 时自动回退浏览器重新授权获取新 RT。
    """
    raw_dir = str(profile_dir or "").strip()
    pdir = Path(raw_dir) if raw_dir else None
    clean_rt = str(refresh_token or "").strip()
    result = _new_result()
    resolved_proxy = _resolve_proxy(proxy)
    resolved_shot_dir = Path(screenshot_dir) if screenshot_dir else DEFAULT_SCREENSHOT_DIR
    resolved_qr_dir = Path(qr_dir) if qr_dir else DEFAULT_QR_DIR

    if pdir is not None and pdir.is_dir():
        result["email"] = _detect_profile_email(pdir)

    pre_access_token = ""
    pre_validation_url = ""
    effective_force_consent = bool(force_consent)
    rt_start_mono = time.monotonic()

    # RT 优先纯接口探测：0 浏览器即可完成 no_verification_needed / forbidden / validation_required(仅查状态)
    if clean_rt:
        _emit_event(
            on_event,
            rt_start_mono,
            f"[RT] 正在用已保存 RT 纯接口查询 Antigravity 状态 ({result['email'] or (pdir.name if pdir else 'RT')})...",
        )
        try:
            pre_access_token, effective_rt = refresh_antigravity_access_token(clean_rt, resolved_proxy)
            result["refresh_token"] = effective_rt
            if not result["email"]:
                result["email"] = _fetch_email(pre_access_token, resolved_proxy)
            api_state, pre_validation_url, detail = _check_cloudcode_status(pre_access_token, resolved_proxy)
            _emit_event(on_event, rt_start_mono, f"[RT] Cloud Code 纯接口结果: api_state={api_state}")
            if _apply_cloudcode_terminal_result(
                result,
                api_state=api_state,
                validation_url=pre_validation_url,
                detail=detail,
                fetch_qr_link=fetch_qr_link,
                via_rt=True,
            ):
                return result
        except _StageError as exc:
            if exc.status == "rt_invalid":
                if pdir is None or not pdir.is_dir():
                    result["status"] = "rt_invalid"
                    result["message"] = exc.message
                    return result
                _emit_event(
                    on_event,
                    rt_start_mono,
                    "[RT] 已保存 RT 已失效，将回退浏览器登录目录重新授权获取新 RT...",
                )
                pre_access_token = ""
                pre_validation_url = ""
                clean_rt = ""
                effective_force_consent = True
            else:
                result["status"] = exc.status
                result["message"] = exc.message
                return result
        except Exception as exc:
            result["status"] = "error"
            result["message"] = f"RT 状态检查异常：{type(exc).__name__}: {exc}"
            return result

    if pdir is None or not pdir.is_dir():
        result["status"] = "error"
        result["message"] = (
            f"Chrome 登录目录不存在：{pdir}"
            if pdir is not None
            else "需要打开验证页提取短链，但未提供有效的 Chrome 登录目录。"
        )
        return result

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        result["status"] = "error"
        result["message"] = f"当前环境未安装 playwright：{exc}"
        return result

    launch_kwargs: Dict[str, Any] = {
        "user_data_dir": str(pdir),
        "channel": "chrome",
        "headless": headless,
    }
    if resolved_proxy:
        # 强制本地回环直连绕过代理：防止直出型代理端口（如香港 7892）把 127.0.0.1 OAuth 回调转发至远端触发 HTTP 502
        launch_kwargs["proxy"] = {"server": resolved_proxy, "bypass": "127.0.0.1,localhost,::1"}
    if headless:
        launch_kwargs["user_agent"] = _build_chrome_ua(pdir)

    try:
        with _user_data_dir_lock(str(pdir), timeout=lock_timeout_sec):
            with sync_playwright() as p:
                try:
                    ctx = p.chromium.launch_persistent_context(**launch_kwargs)
                except Exception as exc:
                    raise _StageError(
                        status="error",
                        message=f"启动 Chrome 失败（可能目录正被其他窗口占用）：{type(exc).__name__}",
                    ) from exc

                try:
                    _run_pipeline_with_context(
                        ctx,
                        result=result,
                        label=result["email"] or pdir.name,
                        proxy=resolved_proxy,
                        headless=headless,
                        fetch_qr_link=fetch_qr_link,
                        save_qr_image=save_qr_image,
                        qr_dir=resolved_qr_dir,
                        save_error_screenshot=save_error_screenshot,
                        screenshot_dir=resolved_shot_dir,
                        wait_for_verify_sec=wait_for_verify_sec,
                        timeout_sec=timeout_sec,
                        on_qr_ready=on_qr_ready,
                        trace_out=trace_out,
                        on_event=on_event,
                        finish_hold_sec=finish_hold_sec,
                        capture_success_screenshot=capture_success_screenshot,
                        hold_on_success_until_closed=hold_on_success_until_closed,
                        stop_on_face_option=stop_on_face_option,
                        totp_secret=totp_secret,
                        refresh_token=result["refresh_token"] or clean_rt,
                        force_consent=effective_force_consent,
                        pre_access_token=pre_access_token,
                        pre_validation_url=pre_validation_url,
                    )
                finally:
                    try:
                        ctx.close()
                    except Exception:
                        pass
    except UserDataDirLockTimeoutError:
        result["status"] = "error"
        result["message"] = "该 Chrome 登录目录正被其他任务占用，等待锁超时。"
    except _StageError as exc:
        result["status"] = exc.status
        result["message"] = exc.message
        if exc.logged_in is not None:
            result["logged_in"] = exc.logged_in
        if exc.screenshot:
            result["screenshot"] = exc.screenshot
    except Exception as exc:
        result["status"] = "error"
        result["message"] = f"执行异常：{type(exc).__name__}: {exc}"

    return result


def get_antigravity_verify_link_from_context(
    context: Any,
    *,
    email: str = "",
    label: str = "context_account",
    refresh_token: str = "",
    force_consent: bool = False,
    proxy: Optional[str] = None,
    headless: bool = True,
    fetch_qr_link: bool = True,
    save_qr_image: bool = True,
    save_error_screenshot: bool = True,
    screenshot_dir: Optional[str | Path] = None,
    qr_dir: Optional[str | Path] = None,
    wait_for_verify_sec: int = 0,
    timeout_sec: float = 30.0,
    on_qr_ready: Optional[Callable[[Dict[str, Any]], Any]] = None,
    trace_out: Optional[Dict[str, Any]] = None,
    on_event: Optional[Callable[[str], None]] = None,
    finish_hold_sec: float = 0.0,
    capture_success_screenshot: bool = False,
    hold_on_success_until_closed: bool = False,
    stop_on_face_option: bool = False,
    totp_secret: str = "",
) -> Dict[str, Any]:
    """复用外部已打开的 Playwright 同步 BrowserContext（不关闭外部 context），返回同样的 11 字段字典。"""
    result = _new_result(email=str(email or "").strip())
    resolved_proxy = _resolve_proxy(proxy)
    resolved_shot_dir = Path(screenshot_dir) if screenshot_dir else DEFAULT_SCREENSHOT_DIR
    resolved_qr_dir = Path(qr_dir) if qr_dir else DEFAULT_QR_DIR

    try:
        _run_pipeline_with_context(
            context,
            result=result,
            label=result["email"] or label,
            proxy=resolved_proxy,
            headless=headless,
            fetch_qr_link=fetch_qr_link,
            save_qr_image=save_qr_image,
            qr_dir=resolved_qr_dir,
            save_error_screenshot=save_error_screenshot,
            screenshot_dir=resolved_shot_dir,
            wait_for_verify_sec=wait_for_verify_sec,
            timeout_sec=timeout_sec,
            on_qr_ready=on_qr_ready,
            trace_out=trace_out,
            on_event=on_event,
            finish_hold_sec=finish_hold_sec,
            capture_success_screenshot=capture_success_screenshot,
            hold_on_success_until_closed=hold_on_success_until_closed,
            stop_on_face_option=stop_on_face_option,
            totp_secret=totp_secret,
            refresh_token=str(refresh_token or "").strip(),
            force_consent=bool(force_consent),
        )
    except _StageError as exc:
        result["status"] = exc.status
        result["message"] = exc.message
        if exc.logged_in is not None:
            result["logged_in"] = exc.logged_in
        if exc.screenshot:
            result["screenshot"] = exc.screenshot
    except Exception as exc:
        result["status"] = "error"
        result["message"] = f"执行异常：{type(exc).__name__}: {exc}"

    return result


if __name__ == "__main__":
    TEST_PROFILE_DIR = r"W:\temp\google_checkin_accounts\simmondszaleski_gmail_com"
    res = get_antigravity_verify_link(TEST_PROFILE_DIR)
    safe_view = {**res, "refresh_token": mask_refresh_token(res.get("refresh_token", ""))}
    print(json.dumps(safe_view, ensure_ascii=False, indent=2))
