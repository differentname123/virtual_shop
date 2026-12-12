# -*- coding: utf-8 -*-
"""
Antigravity Tools 半自动隔离 Chrome OAuth 导入器 (`tools/antigravity_oauth_importer.py`)。

极简单一稳定流程：
1. 调用 8045 `GET /api/accounts` 跳过已入库账号（以实际入库数据为唯一真源）；
2. 仅通过只读接口 `GET /auth/url`（或剪贴板）拿到 Google OAuth 链接，绝不触发软件拉起主浏览器；
3. 使用系统原生 `chrome.exe --user-data-dir=<账号目录> --profile-directory=Default --new-window`
   直接打开已登录的隔离 Chrome 窗口；
4. 你在弹窗里手动点一下「继续 / 允许」，脚本轮询到新账号入库后自动关闭该隔离窗口并切下一个。
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple
from urllib.parse import urlparse

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import requests

from tools._browser_lock import USER_DATA_LOCK_TIMEOUT_SEC, _user_data_dir_lock

# ==============================================================================
# 顶部纯代码配置区（所有调整直接改这里，改完保存直接运行 `python tools/antigravity_oauth_importer.py`）
# ==============================================================================
API_ORIGIN: str = "http://127.0.0.1:8045"
ADMIN_TOKEN: str = "sk-7a5c7ec7086b49ca9bd1f002621d0bec"
CHROME_PATH: str = ""           # 留空自动查找本机正版 Chrome
PROXY_SERVER: str = ""          # 留空走系统代理；如需指定可填 "http://127.0.0.1:7890"
WAIT_TIMEOUT: float = 180.0     # 单个账号最长等待确认秒数

ACCOUNT_DIRS: List[str] = [
        # ---------- Ultra 20x (30 TB) 档位（共 33 个，按剩余有效期从长到短） ----------
        r"W:\temp\google_accounts\cambellcliona_gmail_com",              # [00] 20x(30TB) | 到期2027-12-07(剩360天·Play已取消续费)·家庭组管理员 | 密码+2FA密钥
        r"W:\temp\google_accounts\vandelgosia_gmail_com",                # [01] 20x(30TB) | 续费2027-02-01(剩51天·Play自动续费) | 密码+2FA密钥
        r"W:\temp\google_accounts\vasudevanchekina_gmail_com",           # [02] 20x(30TB) | 续费2027-02-01(剩51天·Play自动续费) | 密码+2FA密钥
        r"W:\temp\google_accounts\rodrigomatt862_gmail_com",             # [03] 20x(30TB) | 续费2027-01-13(剩32天·Play自动续费) | 密码+仅6位一次性码
        r"W:\temp\google_accounts\pesnellkristek_gmail_com",             # [04] 20x(30TB) | 到期2027-01-12(剩31天·GoogleOne已取消续费) | 密码(无2FA)
        r"W:\temp\google_accounts\wgkhwv_gmail_com",                     # [05] 20x(30TB) | 到期2027-01-12(剩31天·Apple已取消续费) | 密码+2FA密钥
        r"W:\temp\google_accounts\v911kzs_gmail_com",                    # [06] 20x(30TB) | 到期2027-01-12(剩31天·GoogleOne已取消续费) | 密码+2FA密钥
        r"W:\temp\google_accounts\ptu37qb_gmail_com",                    # [07] 20x(30TB) | 到期2027-01-12(剩31天·GoogleOne已取消续费) | 密码+2FA密钥
        r"W:\temp\google_accounts\2hwhuw6k_gmail_com",                   # [08] 20x(30TB) | 到期2027-01-12(剩31天·Apple已取消续费) | 密码+2FA密钥
        r"W:\temp\google_accounts\roebyzuxsltz0052_gmail_com",           # [09] 20x(30TB) | 家庭组共享(由Blaeon共享·2026-12-05起·YT续期2027-01-12/剩31天) | 密码+2FA密钥
        r"W:\temp\google_accounts\esmeraldasolorzanotehi_gmail_com",     # [10] 20x(30TB) | 到期2027-01-11(剩30天·Apple已取消续费) | 密码+2FA密钥
        r"W:\temp\google_accounts\exhjbfukj_gmail_com",                  # [11] 20x(30TB) | 到期2027-01-11(剩30天·Apple已取消续费)·家庭组管理员 | 密码+2FA密钥
        r"W:\temp\google_accounts\linnchesner_gmail_com",                # [12] 20x(30TB) | 到期2027-01-11(剩30天·Apple已取消续费) | 密码+2FA密钥
        r"W:\temp\google_accounts\bingfaulkenburyelit_gmail_com",        # [13] 20x(30TB) | 月付(YT续期2027-01-11/剩30天·2026-12-12起)·家庭组管理员 | 密码+2FA密钥
        r"W:\temp\google_accounts\arayamaribelulum_gmail_com",           # [14] 20x(30TB) | Apple内购(YT续期2027-01-11/剩30天·2026-12-11起) | 密码+2FA密钥
        r"W:\temp\google_accounts\samira59721_gmail_com",                # [15] 20x(30TB) | 续费2027-01-10(剩29天·Play自动续费·$199.99 / month)·家庭组管理员 | 密码+2FA密钥
        r"W:\temp\google_accounts\lorisainatogeku_gmail_com",            # [16] 20x(30TB) | 家庭组共享(由chor共享·2026-12-11起·YT续期2027-01-10/剩29天) | 密码+2FA密钥
        r"W:\temp\google_accounts\gintytenneyogi_gmail_com",             # [17] 20x(30TB) | Apple内购(YT续期2027-01-10/剩29天·2026-12-10起) | 密码+2FA密钥
        r"W:\temp\google_accounts\fainzahidalos_gmail_com",              # [18] 20x(30TB) | 续费2027-01-09(剩28天·Play自动续费·$199.99 / month) | 密码+2FA密钥
        r"W:\temp\google_accounts\ullmangoecke_gmail_com",               # [19] 20x(30TB) | 到期2027-01-07(剩26天·GoogleOne已取消续费)·家庭组管理员 | 密码+2FA密钥
        r"W:\temp\google_accounts\wsgvb2246_gmail_com",                  # [20] 20x(30TB) | 续费2027-01-06(剩25天·Play自动续费·$199.99 / month)·家庭组管理员 | 密码+2FA密钥
        r"W:\temp\google_accounts\vanderwegesommons549_gmail_com",       # [21] 20x(30TB) | Apple内购(YT续期2027-01-04/剩23天·2026-11-04起)·家庭组管理员 | 密码(无2FA)
        r"W:\temp\google_accounts\asyarasmusonnud_gmail_com",            # [22] 20x(30TB) | 家庭组共享(由Florian共享·2026-12-12起·无付款方到期日) | 密码+2FA密钥
        r"W:\temp\google_accounts\larisawittler_gmail_com",              # [23] 20x(30TB) | 家庭组共享(由Kelly共享·2026-12-12起·无付款方到期日) | 密码+2FA密钥
        r"W:\temp\google_accounts\fpeduwn_gmail_com",                    # [24] 20x(30TB) | 月付(2026-12-12起·$200 / month) | 密码+2FA密钥
        r"W:\temp\google_accounts\renatatroge_gmail_com",                # [25] 20x(30TB) | 家庭组共享(由Tie共享·2026-12-11起·无付款方到期日) | 密码+2FA密钥
        r"W:\temp\google_accounts\ab5170819_gmail_com",                  # [26] 20x(30TB) | 家庭组共享(由abdul共享·2026-12-10起·无付款方到期日) | 密码(无2FA)
        r"W:\temp\google_accounts\sylviepaugschadu_gmail_com",           # [27] 20x(30TB) | 家庭组共享(由wei共享·2026-12-10起·无付款方到期日) | 密码+2FA密钥
        r"W:\temp\google_accounts\frederickandersonvhbsconx_gmail_com",  # [28] 20x(30TB) | 家庭组共享(由金城共享·2026-12-10起·无付款方到期日) | 密码+仅6位一次性码
        r"W:\temp\google_accounts\vizcarrondocathluy_gmail_com",         # [29] 20x(30TB) | 家庭组共享(由家庭组其他成员共享·2026-12-10起·无付款方到期日) | 密码+2FA密钥
        r"W:\temp\google_accounts\kathyrawal_gmail_com",                 # [30] 20x(30TB) | 家庭组共享(由家庭组其他成员共享·2026-12-09起·无付款方到期日) | 密码+2FA密钥
        r"W:\temp\google_accounts\camiepacken_gmail_com",                # [31] 20x(30TB) | 家庭组共享(由Honorata共享·2026-12-09起·无付款方到期日) | 密码+2FA密钥
        r"W:\temp\google_accounts\loldd392_gmail_com",                   # [32] 20x(30TB) | 家庭组共享(由Matthias共享·2026-12-08起·无付款方到期日) | 密码(无2FA)
        # ---------- Ultra 5x (20 TB) 档位（共 11 个，按剩余有效期从长到短） ----------
        r"W:\temp\google_accounts\zhuy90627_gmail_com",                  # [33] 5x(20TB) | 到期2027-01-12(剩31天·Play已取消续费) | 密码(无2FA)
        r"W:\temp\google_accounts\bssc15rugby_gmail_com",                # [34] 5x(20TB) | 到期2027-01-11(剩30天·GoogleOne已取消续费) | 密码+2FA密钥
        r"W:\temp\google_accounts\justindujw_gmail_com",                 # [35] 5x(20TB) | 续费2027-01-11(剩30天·Play自动续费·$99.99 / month)·家庭组管理员 | 密码(无2FA)
        r"W:\temp\google_accounts\weiyinghan0319_gmail_com",             # [36] 5x(20TB) | 到期2027-01-11(剩30天·Play已取消续费) | 密码(无2FA)
        r"W:\temp\google_accounts\perrotolgabum_gmail_com",              # [37] 5x(20TB) | 到期2027-01-10(剩29天·GoogleOne已取消续费)·家庭组管理员 | 密码(无2FA)
        r"W:\temp\google_accounts\woodellaqua_gmail_com",                # [38] 5x(20TB) | 家庭组共享(由Yamilex共享·2026-12-11起·YT续期2027-01-10/剩29天) | 密码+2FA密钥
        r"W:\temp\google_accounts\pannaharmeningnike_gmail_com",         # [39] 5x(20TB) | 家庭组共享(由Tannen共享·2026-12-11起·YT续期2027-01-10/剩29天) | 密码(无2FA)
        r"W:\temp\google_accounts\diesiwilmyb3687_gmail_com",            # [40] 5x(20TB) | Apple内购(YT续期2027-01-10/剩29天·2026-12-10起) | 密码(无2FA)
        r"W:\temp\google_accounts\mcnemeestremera_gmail_com",            # [41] 5x(20TB) | 续费2027-01-05(剩24天·Play自动续费·$99.99 / month)·家庭组管理员 | 密码(无2FA)
        r"W:\temp\google_accounts\tereseanita686_gmail_com",             # [42] 5x(20TB) | 续费2026-12-16(剩4天·Play自动续费·$99.99 / month)·家庭组管理员 | 密码(无2FA)
        r"W:\temp\google_accounts\fernandoquinteros518_gmail_com",       # [43] 5x(20TB) | ⚠️扣款失败逾期(原2026-12-10·已逾期2天·待补缴$99.99 / month) | 密码(无2FA)
]

_EMAIL_EXACT_RE = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}$", re.IGNORECASE)


# ---------------------------------------------------------------------------
# 异常定义
# ---------------------------------------------------------------------------
class AntigravityAPIError(RuntimeError):
    """调用 Antigravity Tools 接口失败。"""

    def __init__(self, message: str, status_code: Optional[int] = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class AntigravityAuthError(AntigravityAPIError):
    """管理 API 鉴权失败（401 / 403，Fail-Closed）。"""


class OAuthUrlUnavailableError(AntigravityAPIError):
    """8045 未提供只读 OAuth 链接生成接口，需要改用剪贴板复制。"""


# ---------------------------------------------------------------------------
# 目录去重与邮箱推断
# ---------------------------------------------------------------------------
def normalize_dir_key(dir_path: str) -> str:
    """生成规范化绝对路径键。"""
    return os.path.normcase(os.path.abspath(str(dir_path).strip()))


def dedupe_account_dirs(dirs: Sequence[str]) -> List[str]:
    """去除空白项并按规范化路径去重（保留原顺序）。"""
    deduped: List[str] = []
    seen: Set[str] = set()
    for raw in dirs:
        item = str(raw or "").strip()
        if not item:
            continue
        key = normalize_dir_key(item)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def infer_expected_email(dir_path: str) -> Optional[str]:
    """根据目录末级名称推断预期邮箱（无法确切还原时返回 None）。"""
    name = Path(str(dir_path).strip()).name.strip()
    if not name:
        return None
    if "@" in name and _EMAIL_EXACT_RE.match(name):
        return name.lower()

    lowered = name.lower()
    for suffix, domain in (("_gmail_com", "gmail.com"), ("_googlemail_com", "googlemail.com")):
        if lowered.endswith(suffix):
            local = name[: -len(suffix)].strip()
            if local and "@" not in local:
                candidate = f"{local}@{domain}".lower()
                if _EMAIL_EXACT_RE.match(candidate):
                    return candidate
    return None


# ---------------------------------------------------------------------------
# OAuth URL 校验与剪贴板读取
# ---------------------------------------------------------------------------
def is_valid_google_oauth_url(url: str) -> bool:
    """严格校验是否为 HTTPS 的 Google OAuth2 授权链接（自动拦截 HTML SPA 回退页）。"""
    raw = str(url or "").strip()
    if not raw:
        return False
    try:
        parsed = urlparse(raw)
    except Exception:
        return False
    return (
        parsed.scheme == "https"
        and (parsed.hostname or "").lower() == "accounts.google.com"
        and parsed.path.startswith("/o/oauth2/")
    )


def read_clipboard_text() -> str:
    """读取系统剪贴板中的纯文本内容（Windows 走 Win32 Unicode API）。"""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        cf_unicodetext = 13
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.GetClipboardData.argtypes = [wintypes.UINT]
        user32.GetClipboardData.restype = wintypes.HANDLE
        user32.CloseClipboard.argtypes = []
        user32.CloseClipboard.restype = wintypes.BOOL
        kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalUnlock.restype = wintypes.BOOL

        if not user32.OpenClipboard(None):
            return ""
        try:
            handle = user32.GetClipboardData(cf_unicodetext)
            if not handle:
                return ""
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return ""
            try:
                return ctypes.wstring_at(ptr) or ""
            finally:
                kernel32.GlobalUnlock(handle)
        except Exception:
            return ""
        finally:
            user32.CloseClipboard()

    try:
        import tkinter as tk

        root = tk.Tk()
        root.withdraw()
        try:
            return str(root.clipboard_get() or "")
        finally:
            root.destroy()
    except Exception:
        return ""


def wait_for_clipboard_oauth_url(
    previous_url: Optional[str],
    timeout: float,
    poll_interval: float = 0.5,
    reader: Callable[[], str] = read_clipboard_text,
) -> str:
    """轮询剪贴板直到捕获到新的有效 Google OAuth 链接。"""
    initial_clip = (reader() or "").strip()
    blocked_values = {v for v in ((previous_url or "").strip(), initial_clip) if v}
    deadline = time.monotonic() + max(0.1, float(timeout))
    interval = max(0.1, float(poll_interval))

    while True:
        current = (reader() or "").strip()
        if current and current not in blocked_values and is_valid_google_oauth_url(current):
            return current
        now = time.monotonic()
        if now >= deadline:
            raise TimeoutError(
                f"等待剪贴板出现新的 Google OAuth 授权链接超时（{timeout:.0f}s）。"
            )
        time.sleep(min(interval, max(0.05, deadline - now)))


# ---------------------------------------------------------------------------
# Antigravity Tools 只读客户端（绝不触发拉起宿主机主浏览器）
# ---------------------------------------------------------------------------
def normalize_api_origin(raw_origin: str) -> str:
    """将 `http://127.0.0.1:8045` 或 `http://127.0.0.1:8045/api` 规范为纯净根地址。"""
    origin = str(raw_origin or API_ORIGIN).strip().rstrip("/")
    if origin.endswith("/api"):
        origin = origin[:-4].rstrip("/")
    return origin or "http://127.0.0.1:8045"


def _extract_oauth_url_from_payload(payload: Any) -> Optional[str]:
    if isinstance(payload, str):
        cand = payload.strip()
        return cand if is_valid_google_oauth_url(cand) else None
    if not isinstance(payload, dict):
        return None
    for key in ("url", "auth_url", "oauth_url", "authorize_url"):
        val = payload.get(key)
        if isinstance(val, str) and is_valid_google_oauth_url(val.strip()):
            return val.strip()
    nested = payload.get("data")
    if isinstance(nested, (dict, str)):
        return _extract_oauth_url_from_payload(nested)
    return None


class AntigravityClient:
    """Antigravity Tools 8045 只读客户端：查账号 + 只读取授权链接，绝不触发主浏览器弹窗。"""

    def __init__(
        self,
        api_origin: str = API_ORIGIN,
        admin_token: str = ADMIN_TOKEN,
        timeout: float = 10.0,
        session: Optional[requests.Session] = None,
    ) -> None:
        self.origin = normalize_api_origin(api_origin)
        self.api_base = f"{self.origin}/api"
        self.admin_token = str(admin_token or "").strip()
        self.timeout = float(timeout)
        self.session = session if session is not None else requests.Session()
        # 避免 Windows 系统代理劫持 127.0.0.1 回环请求
        self.session.trust_env = False

    def _build_headers(self) -> Dict[str, str]:
        headers: Dict[str, str] = {"Accept": "application/json"}
        if self.admin_token:
            headers["Authorization"] = f"Bearer {self.admin_token}"
            headers["x-admin-token"] = self.admin_token
        return headers

    def _get(self, url: str) -> requests.Response:
        try:
            resp = self.session.request(
                method="GET",
                url=url,
                headers=self._build_headers(),
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise AntigravityAPIError(
                f"无法连接 {url}，请确认 Antigravity Tools 已启动且脚本顶部 API_ORIGIN 正确。（详情: {exc}）"
            ) from exc

        if resp.status_code in (401, 403):
            raise AntigravityAuthError(
                f"8045 管理 API 鉴权失败 (HTTP {resp.status_code})，请检查脚本顶部的 ADMIN_TOKEN。",
                status_code=resp.status_code,
            )
        return resp

    def get_account_emails(self) -> Set[str]:
        """调用 `GET {origin}/api/accounts` 返回已入库的规范化小写邮箱集合。"""
        url = f"{self.api_base}/accounts"
        resp = self._get(url)
        if resp.status_code != 200:
            raise AntigravityAPIError(
                f"GET {url} 失败 (HTTP {resp.status_code})：{resp.text[:200]}",
                status_code=resp.status_code,
            )
        try:
            payload = resp.json()
        except ValueError as exc:
            raise AntigravityAPIError(f"解析 GET /api/accounts JSON 失败：{exc}") from exc

        raw_list: Optional[List[Any]] = None
        if isinstance(payload, list):
            raw_list = payload
        elif isinstance(payload, dict):
            for key in ("data", "accounts", "items"):
                candidate = payload.get(key)
                if isinstance(candidate, list):
                    raw_list = candidate
                    break
        if raw_list is None:
            raise AntigravityAPIError(
                f"GET /api/accounts 返回结构无法识别：{type(payload).__name__}"
            )

        emails: Set[str] = set()
        for entry in raw_list:
            if not isinstance(entry, dict):
                continue
            email = str(entry.get("email") or "").strip().lower()
            if email:
                emails.add(email)
        return emails

    def get_oauth_url(self) -> str:
        """
        仅尝试只读接口 `GET /auth/url` 与 `GET /api/auth/url` 获取授权链接；
        绝不调用任何会主动打开系统默认浏览器的接口。
        """
        for url in (f"{self.origin}/auth/url", f"{self.api_base}/auth/url"):
            resp = self._get(url)
            if resp.status_code != 200:
                continue
            extracted: Optional[str] = None
            try:
                extracted = _extract_oauth_url_from_payload(resp.json())
            except ValueError:
                extracted = _extract_oauth_url_from_payload(resp.text)
            if extracted:
                return extracted

        raise OAuthUrlUnavailableError(
            "当前版本 8045 未提供只读取链接口（GET /auth/url 与 GET /api/auth/url 均未返回有效 Google 授权链接）。"
        )


# ---------------------------------------------------------------------------
# 隔离的原生 Chrome 查找、拉起与优雅关闭
# ---------------------------------------------------------------------------
def find_chrome_executable(explicit_path: str = "") -> str:
    """定位系统正版 Chrome 可执行文件；顶部 CHROME_PATH 无效时直接报错（Fail-Closed）。"""
    candidate = str(explicit_path or "").strip()
    if candidate:
        if os.path.isfile(candidate):
            return os.path.abspath(candidate)
        raise FileNotFoundError(f"脚本顶部 CHROME_PATH 指定的 Chrome 不存在：{candidate}")

    candidates: List[str] = []
    if os.name == "nt":
        for env_key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(env_key, "").strip()
            if base:
                candidates.append(
                    os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")
                )
        for name in ("chrome", "chrome.exe"):
            found = shutil.which(name)
            if found:
                candidates.append(found)
    else:
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
            found = shutil.which(name)
            if found:
                candidates.append(found)

    for path in candidates:
        if path and os.path.isfile(path):
            return os.path.abspath(path)

    raise FileNotFoundError(
        "未找到本机 Google Chrome 可执行文件，请在脚本顶部填写 CHROME_PATH。"
    )


def build_chrome_command(
    chrome_exe: str,
    user_data_dir: str,
    url: str,
    proxy_server: str = "",
) -> List[str]:
    """构建严格隔离的原生 Chrome 新窗口启动命令（指定目录 + Default 配置，不碰宿主机主浏览器）。"""
    cmd = [
        chrome_exe,
        f"--user-data-dir={os.path.abspath(user_data_dir)}",
        "--profile-directory=Default",
        "--new-window",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-restore-session-state",
    ]
    if proxy_server and str(proxy_server).strip():
        cmd.append(f"--proxy-server={str(proxy_server).strip()}")
        cmd.append("--proxy-bypass-list=localhost;127.0.0.1")
    cmd.append(url)
    return cmd


def launch_native_chrome(cmd: Sequence[str]) -> subprocess.Popen:
    """以原生子进程方式启动指定账号目录的隔离 Chrome 窗口。"""
    return subprocess.Popen(list(cmd))


def close_browser_process(proc: Optional[subprocess.Popen], grace_timeout: float = 5.0) -> None:
    """优雅关闭当前隔离 Chrome 窗口，超时后再强制结束，避免损坏 Profile。"""
    if proc is None or proc.poll() is not None:
        return

    if os.name == "nt":
        pid_str = str(proc.pid)
        try:
            subprocess.run(
                ["taskkill", "/PID", pid_str],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=5,
            )
        except Exception:
            pass
        try:
            proc.wait(timeout=max(0.5, float(grace_timeout)))
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            subprocess.run(
                ["taskkill", "/PID", pid_str, "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=5,
            )
            proc.wait(timeout=3.0)
        except Exception:
            pass
        return

    try:
        proc.terminate()
        proc.wait(timeout=max(0.5, float(grace_timeout)))
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            proc.wait(timeout=3.0)
        except Exception:
            pass
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 单一稳定调度主流程
# ---------------------------------------------------------------------------
def _wait_for_import(
    *,
    prefix: str,
    expected: Optional[str],
    before_emails: Set[str],
    client: AntigravityClient,
    proc: Optional[subprocess.Popen],
    timeout: float,
    poll_interval: float = 1.5,
) -> Tuple[str, List[str]]:
    start_ts = time.monotonic()
    deadline = start_ts + max(1.0, float(timeout))
    interval = max(0.3, float(poll_interval))

    def _classify(added: List[str]) -> Tuple[str, List[str]]:
        if expected is not None and expected not in added:
            print(f"{prefix} [警告] 已入库新账号 {added}，但与目录预期邮箱 {expected} 不一致！")
            return "imported_mismatch", added
        print(f"{prefix} [完成] 成功导入账号：{', '.join(added)}")
        return "imported", added

    while True:
        time.sleep(min(interval, max(0.1, deadline - time.monotonic())))
        added = sorted(client.get_account_emails() - before_emails)
        if added:
            result = _classify(added)
            time.sleep(1.0)
            return result

        elapsed = time.monotonic() - start_ts
        if proc is not None and proc.poll() is not None and elapsed >= 3.0:
            time.sleep(2.0)
            added = sorted(client.get_account_emails() - before_emails)
            if added:
                return _classify(added)
            print(f"{prefix} [取消] 浏览器窗口已关闭，但未检测到新账号入库。")
            return "cancelled", []

        if time.monotonic() >= deadline:
            print(f"{prefix} [超时] 等待授权入库超时（{timeout:.0f}s）。")
            return "timeout", []


def run_import_batch(
    account_dirs: Sequence[str],
    *,
    client: AntigravityClient,
    chrome_exe: str,
    proxy_server: str = PROXY_SERVER,
    wait_timeout: float = WAIT_TIMEOUT,
    poll_interval: float = 1.5,
    next_delay: float = 2.0,
    lock_timeout: float = USER_DATA_LOCK_TIMEOUT_SEC,
    launcher: Callable[[Sequence[str]], subprocess.Popen] = launch_native_chrome,
    closer: Callable[[Optional[subprocess.Popen]], None] = close_browser_process,
    clipboard_reader: Callable[[], str] = read_clipboard_text,
) -> Dict[str, int]:
    """按目录列表逐个拉起隔离 Chrome 完成 OAuth 导入。"""
    clean_dirs = dedupe_account_dirs(account_dirs)
    if not clean_dirs:
        raise ValueError("脚本顶部 ACCOUNT_DIRS 为空，请填入至少一个浏览器账号目录。")

    existing_emails = client.get_account_emails()
    plan_items: List[Tuple[str, Optional[str], str]] = []
    for raw_dir in clean_dirs:
        expected = infer_expected_email(raw_dir)
        if not os.path.isdir(raw_dir):
            plan_items.append((raw_dir, expected, "missing_dir"))
        elif expected and expected in existing_emails:
            plan_items.append((raw_dir, expected, "already_imported"))
        else:
            plan_items.append((raw_dir, expected, "pending"))

    pending_total = sum(1 for _, _, t in plan_items if t == "pending")
    skipped_total = sum(1 for _, _, t in plan_items if t == "already_imported")
    missing_total = sum(1 for _, _, t in plan_items if t == "missing_dir")
    print(
        f"[启动检查] 8045 连接正常，当前库内已有 {len(existing_emails)} 个账号 | "
        f"共 {len(plan_items)} 个目录（待导入 {pending_total} / 已在库跳过 {skipped_total} / 缺失 {missing_total}）"
    )

    use_clipboard = False
    last_oauth_url: Optional[str] = None
    summary: Dict[str, int] = {}
    pending_done = 0

    for idx, (raw_dir, expected, tag) in enumerate(plan_items, 1):
        prefix = f"[{idx}/{len(plan_items)}]"
        if tag == "missing_dir":
            print(f"{prefix} [缺失] 目录不存在，跳过：{raw_dir}")
            summary["missing_dir"] = summary.get("missing_dir", 0) + 1
            continue
        if tag == "already_imported":
            print(f"{prefix} [跳过] {expected} 已在库中")
            summary["already_imported"] = summary.get("already_imported", 0) + 1
            continue

        with _user_data_dir_lock(raw_dir, timeout=lock_timeout):
            before_emails = client.get_account_emails()
            if expected and expected in before_emails:
                print(f"{prefix} [跳过] {expected} 已在库中")
                summary["already_imported"] = summary.get("already_imported", 0) + 1
                continue

            try:
                if not use_clipboard:
                    try:
                        oauth_url = client.get_oauth_url()
                    except OAuthUrlUnavailableError:
                        print(
                            f"{prefix} [提示] 当前版本 8045 未提供只读取链接口，改为监听剪贴板："
                            "请在 Antigravity Tools 弹窗里点「复制授权链接」，脚本会自动用对应目录开新 Chrome 窗口。"
                        )
                        use_clipboard = True
                        oauth_url = wait_for_clipboard_oauth_url(
                            previous_url=last_oauth_url,
                            timeout=wait_timeout,
                            reader=clipboard_reader,
                        )
                else:
                    print(
                        f"{prefix} 请在 Antigravity Tools 点「复制授权链接」（{expected or raw_dir}）..."
                    )
                    oauth_url = wait_for_clipboard_oauth_url(
                        previous_url=last_oauth_url,
                        timeout=wait_timeout,
                        reader=clipboard_reader,
                    )
                last_oauth_url = oauth_url
            except Exception as exc:
                print(f"{prefix} [失败] 获取 OAuth 授权链接失败：{exc}")
                summary["error"] = summary.get("error", 0) + 1
                pending_done += 1
                continue

            cmd = build_chrome_command(
                chrome_exe=chrome_exe,
                user_data_dir=raw_dir,
                url=oauth_url,
                proxy_server=proxy_server,
            )
            print(f"{prefix} 正在打开隔离 Chrome 新窗口 | 预期: {expected or '未知'} | 目录: {raw_dir}")
            print(f"{prefix} 请在该窗口中手动点击「继续 / 允许」完成授权...")

            proc: Optional[subprocess.Popen] = None
            status = "error"
            try:
                proc = launcher(cmd)
                status, _added = _wait_for_import(
                    prefix=prefix,
                    expected=expected,
                    before_emails=before_emails,
                    client=client,
                    proc=proc,
                    timeout=wait_timeout,
                    poll_interval=poll_interval,
                )
            finally:
                closer(proc)

            summary[status] = summary.get(status, 0) + 1
            pending_done += 1
            if pending_done < pending_total and next_delay > 0:
                time.sleep(float(next_delay))

    print("\n================ 本次导入汇总 ================")
    for key in (
        "imported",
        "already_imported",
        "imported_mismatch",
        "missing_dir",
        "cancelled",
        "timeout",
        "error",
    ):
        if summary.get(key, 0) > 0:
            print(f"  - {key}: {summary[key]}")
    print("  - 提示: 全部完成后，建议在 Antigravity Tools 导出一份 JSON 备份。")
    print("=============================================")
    return summary


def main() -> int:
    try:
        chrome_exe = find_chrome_executable(CHROME_PATH)
        client = AntigravityClient(api_origin=API_ORIGIN, admin_token=ADMIN_TOKEN)
        run_import_batch(
            account_dirs=ACCOUNT_DIRS,
            client=client,
            chrome_exe=chrome_exe,
            proxy_server=PROXY_SERVER,
            wait_timeout=WAIT_TIMEOUT,
        )
        return 0
    except KeyboardInterrupt:
        print("\n[中断] 收到 Ctrl+C，已安全停止。下次运行将自动跳过已入库账号。")
        return 130
    except Exception as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
