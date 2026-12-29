# -*- coding: utf-8 -*-
"""86ai.one（Pixel 任务 API）独立过验调用模块 (`tools/google_qr_sms/pixel86_verify.py`)。

单一职责（高内聚、低耦合）：
- 根据卡密在 86ai.one 的真实能力（`/cards/input-mode` + `/cards/batch_status`）前置校验，Fail-Closed；
- 支持三种显式输入方式：
  1. `profile_dir`：从本地已登录 Chrome 目录安全导出 Google Cookie JSON -> `POST /tasks/submit-cookies`（卡密类型 102/105）；
  2. `account_line`：`账号|密码|32位2FA密钥` -> `POST /api/v1/tasks`（官方 v1 REST API）；
  3. `short_url`：`https://g.co/verify/...` -> `POST /tasks/submit`（仅短链卡密类型 106 允许）；
- 每 ≥5 秒轮询 `GET /api/v1/tasks/{task_id}`（兼容 `429 Retry-After`），直到终态（3=已完成 / 4=失败 / 5=已取消）；
- 失败时按确定性分类决定是否安全重试：网络/通道类失败且卡密剩余额度 > 0 时自动重试；账号封禁、Cookie 失效、额度不足、跨卡密拦截等确定性失败立即停止。

直接运行：
    修改下方配置区，或命令行传参：
    python tools/google_qr_sms/pixel86_verify.py --card <卡密> --profile-dir <Chrome目录> --email <邮箱>
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import ssl
import sys
import time
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence
import urllib.error
import urllib.parse
import urllib.request

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.logging_utils import is_file_logging_disabled
from core.paths import DEFAULT_LOG_DIR
from tools._browser_lock import UserDataDirLockTimeoutError, _user_data_dir_lock
from tools.google_qr_sms.profile_sms import validate_profile_dir

# ==================== 直接运行默认参数（命令行传参优先覆盖） ====================
CARD_CODE = "L1JPMOQ37XKOGUD94BHUKYST"
# 【三选一，其余留空 ""】
PROFILE_DIR = r"W:\temp\google_checkin_accounts\mingyangliang63_gmail_com"
EMAIL_HINT = "mingyangliang63@gmail.com"   # 配合 PROFILE_DIR 填写，便于 86ai.one 展示与识别账号
ACCOUNT_LINE = ""                          # 格式: 账号|密码|32位2FA密钥
SHORT_URL = ""                             # 格式: https://g.co/verify/xxxxxxxx（仅短链卡密可用）

BASE_URL = "https://86ai.one"
RETRY_ON_FAIL = True                       # True=非确定性失败且卡密额度仍未扣除时自动重试
MAX_ATTEMPTS = 3                           # 单次运行总尝试次数上限（含首次）
POLL_INTERVAL_SEC = 5.5                    # 官方文档要求轮询间隔 >= 5 秒
TASK_TIMEOUT_SEC = 300.0                   # 单轮任务等待终态的最长秒数
RETRY_DELAY_SEC = 6.0                      # 失败后重试前冷却秒数
DRY_RUN = False                            # True=只做卡密校验与 Cookie/格式准备，不实际提交
# ==============================================================================

DEFAULT_PIXEL86_LOG_PATH = DEFAULT_LOG_DIR / "pixel86_verify_runs.jsonl"
_TZ_CN = timezone(timedelta(hours=8))

# 86ai.one 前端硬限制单份 Cookie JSON <= 200KB（留 4KB 余量防编码边界）
MAX_COOKIE_ITEM_BYTES = 200 * 1024
_SAFE_COOKIE_BYTES_LIMIT = 196 * 1024

# Google 关键登录态 Cookie，至少命中其一才视为有效已登录会话（Fail-Closed，避免把空/掉线 Cookie 提交浪费配额）
_GOOGLE_AUTH_COOKIE_NAMES = frozenset(
    {
        "SID",
        "HSID",
        "SSID",
        "APISID",
        "SAPISID",
        "__Secure-1PSID",
        "__Secure-3PSID",
        "__Secure-1PAPISID",
        "__Secure-3PAPISID",
    }
)
# 仅保留与 Google 登录/反重力 OAuth 相关的域，既完整又控制体积远低于 200KB
_GOOGLE_COOKIE_DOMAIN_SUFFIXES = (
    "google.com",
    "googleapis.com",
    "googleusercontent.com",
)
_SAMESITE_MAP = {
    "strict": "strict",
    "lax": "lax",
    "none": "no_restriction",
}
_TWOFA_SECRET_32_RE = re.compile(r"^[A-Za-z0-9]{32}$")
_TWOFA_BACKUP_8_RE = re.compile(r"^[A-Za-z0-9]{8}$")
_SHORT_LINK_RE = re.compile(r"^https?://g\.co/[^\s]+$", re.IGNORECASE)

# 86ai.one 终态码：1=等待中, 2=处理中, 3=已完成, 4=失败, 5=已取消
STATUS_WAITING = 1
STATUS_PROCESSING = 2
STATUS_COMPLETED = 3
STATUS_FAILED = 4
STATUS_CANCELLED = 5
_TERMINAL_STATUSES = frozenset({STATUS_COMPLETED, STATUS_FAILED, STATUS_CANCELLED})

# 命中以下明确不可自愈的业务/账号结果文案时，停止重试避免触发跨卡密 403 ACCOUNT_SUBMISSION_BLOCKED
_NON_RETRYABLE_RESULT_KEYWORDS = (
    "封禁",
    "停用",
    "已禁用",
    "disabled",
    "suspended",
    "banned",
    "tos",
    "密码错误",
    "wrong password",
    "2fa",
    "备用码",
    "不支持",
    "cookie失效",
    "cookie无效",
    "ck失效",
    "ck无效",
    "已失效",
    "登录失效",
    "未登录",
    "需要验证",
    "风控拦截",
    "无需验证",
    "无需过验",
    "already",
)
# 命中以下明确 API 错误码时，立即终止（不重试）
_NON_RETRYABLE_API_CODES = frozenset(
    {
        "CARD_INVALID",
        "CARD_UNAVAILABLE",
        "RECHARGE_CLOSED",
        "ACCOUNT_SUBMISSION_BLOCKED",
        "QUOTA_INSUFFICIENT",
        "INVALID_REQUEST",
        "PAYLOAD_TOO_LARGE",
    }
)


class Pixel86Error(RuntimeError):
    """86ai.one 接口或前置校验异常（带明确错误码，便于调用方精准判断）。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: Optional[int] = None,
        retryable: bool = False,
        retry_after: Optional[float] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.retryable = retryable
        self.retry_after = retry_after


@dataclass(frozen=True)
class CardCapability:
    """卡密前置检查结果（整合 `/cards/input-mode` 与 `/cards/batch_status`）。"""

    card_code: str
    mode: str
    card_type: Optional[int]
    is_short_link: bool
    supports_cookie: bool
    total_quota: int
    used_quota: int
    status: int
    status_desc: str = ""
    type_name: str = ""
    confirm_message: str = ""

    @property
    def remaining_quota(self) -> int:
        return max(0, int(self.total_quota) - int(self.used_quota))


@dataclass(frozen=True)
class AttemptRecord:
    """单轮提交与轮询明细。"""

    attempt_no: int
    task_id: Optional[int]
    status: Optional[int]
    status_name: str
    result: str
    elapsed_sec: float
    error_code: str = ""
    error_message: str = ""
    submitted_at: str = ""
    completed_at: str = ""


@dataclass(frozen=True)
class Pixel86Result:
    """对外统一结构化返回结果。"""

    ok: bool
    submit_mode: str                  # "cookie" | "account" | "short_link"
    card_type: Optional[int]
    email: str = ""
    task_id: Optional[int] = None
    status: Optional[int] = None      # 3=已完成 | 4=失败 | 5=已取消 | None=未入队/超时
    status_name: str = ""
    result: str = ""
    error_code: str = ""
    message: str = ""
    attempts: List[AttemptRecord] = field(default_factory=list)
    remaining_quota_after: Optional[int] = None
    dry_run: bool = False

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _now_iso_cn() -> str:
    return datetime.now(tz=_TZ_CN).isoformat(timespec="seconds")


def _mask_card(card_code: str) -> str:
    s = str(card_code or "").strip()
    if len(s) <= 8:
        return "***"
    return f"{s[:4]}***{s[-4:]}"


def _log(msg: str) -> None:
    ts = datetime.now(tz=_TZ_CN).strftime("%Y-%m-%d %H:%M:%S")
    for line in str(msg).splitlines() or [""]:
        if line.strip():
            print(f"{ts} [86ai.one] {line}", flush=True)


def infer_email_from_profile_dir(profile_dir: str | Path) -> str:
    """从目录名（如 `foo_gmail_com`）尽力反推邮箱，优先使用调用方显式传入的 `email`。"""
    name = Path(profile_dir).name.strip()
    if "@" in name:
        return name
    for suffix, domain in (
        ("_gmail_com", "@gmail.com"),
        ("_googlemail_com", "@googlemail.com"),
        ("_outlook_com", "@outlook.com"),
        ("_hotmail_com", "@hotmail.com"),
    ):
        if name.lower().endswith(suffix) and len(name) > len(suffix):
            return name[: -len(suffix)] + domain
    return ""


def convert_playwright_cookies_to_editor_json(
    cookies: Sequence[Mapping[str, Any]],
    *,
    email: str = "",
    authuser: int = 0,
) -> tuple[str, int, List[str]]:
    """将 Playwright `context.cookies()` 过滤并转换为 86ai.one 兼容的 Cookie-Editor 规范 JSON。

    返回 `(raw_json_str, cookie_count, matched_auth_cookie_names)`。
    """
    converted: List[Dict[str, Any]] = []
    matched_auth: List[str] = []

    for c in cookies:
        if not isinstance(c, Mapping):
            continue
        name = str(c.get("name") or "").strip()
        value = c.get("value")
        domain = str(c.get("domain") or "").strip().lower()
        if not name or not isinstance(value, str) or not domain:
            continue
        clean_domain = domain.lstrip(".")
        if not any(
            clean_domain == suf or clean_domain.endswith("." + suf)
            for suf in _GOOGLE_COOKIE_DOMAIN_SUFFIXES
        ):
            continue

        expires_raw = c.get("expires")
        try:
            expires_val = float(expires_raw) if expires_raw is not None else -1.0
        except (TypeError, ValueError):
            expires_val = -1.0
        is_session = expires_val <= 0.0

        same_site_raw = str(c.get("sameSite") or "").strip().lower()
        item: Dict[str, Any] = {
            "domain": str(c.get("domain") or "").strip(),
            "hostOnly": not str(c.get("domain") or "").startswith("."),
            "httpOnly": bool(c.get("httpOnly")),
            "name": name,
            "path": str(c.get("path") or "/"),
            "sameSite": _SAMESITE_MAP.get(same_site_raw, "unspecified"),
            "secure": bool(c.get("secure")),
            "session": is_session,
            "storeId": "0",
            "value": value,
        }
        if not is_session:
            item["expirationDate"] = expires_val

        converted.append(item)
        if name in _GOOGLE_AUTH_COOKIE_NAMES and name not in matched_auth:
            matched_auth.append(name)

    if not converted:
        raise Pixel86Error("NO_GOOGLE_COOKIES", "Chrome 目录中未读取到任何 Google Cookie。")
    if not matched_auth:
        raise Pixel86Error(
            "NOT_LOGGED_IN_COOKIES",
            f"虽读到 {len(converted)} 条 Google Cookie，但缺少核心登录态 Cookie（SID/PSID/SAPISID），该目录可能未登录或已掉线。",
        )

    payload: Dict[str, Any] = {"cookies": converted, "authuser": int(authuser)}
    if email.strip():
        payload["email"] = email.strip()
    raw_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    size_bytes = len(raw_json.encode("utf-8"))
    if size_bytes > _SAFE_COOKIE_BYTES_LIMIT:
        # 仅当超限时收窄为精确 `.google.com` 域，避免触发 86ai.one 200KB 硬拦截
        slim = [
            it
            for it in converted
            if it["domain"].lower().lstrip(".") == "google.com"
            or it["domain"].lower().lstrip(".").endswith(".google.com")
        ]
        payload["cookies"] = slim
        raw_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        size_bytes = len(raw_json.encode("utf-8"))
        if size_bytes > MAX_COOKIE_ITEM_BYTES:
            raise Pixel86Error(
                "COOKIE_TOO_LARGE",
                f"导出 Cookie JSON 大小 {size_bytes} 字节，超出 86ai.one 200KB 上限。",
            )
        converted = slim

    return raw_json, len(converted), matched_auth


def export_google_cookies_from_profile(
    profile_dir: str | Path,
    *,
    email: str = "",
    lock_timeout_sec: float = 30.0,
) -> Dict[str, Any]:
    """通过 Playwright 静默拉起已有 Chrome 目录并读取解密后的 Google Cookie（不修改页面状态）。"""
    pdir, err = validate_profile_dir(profile_dir)
    if pdir is None:
        raise Pixel86Error("INVALID_PROFILE_DIR", err)

    resolved_email = email.strip() or infer_email_from_profile_dir(pdir)
    from playwright.sync_api import sync_playwright

    try:
        with _user_data_dir_lock(str(pdir), timeout=lock_timeout_sec):
            with sync_playwright() as p:
                ctx = p.chromium.launch_persistent_context(
                    user_data_dir=str(pdir),
                    channel="chrome",
                    headless=True,
                )
                try:
                    raw_cookies = ctx.cookies()
                finally:
                    try:
                        ctx.close()
                    except Exception:
                        pass
    except UserDataDirLockTimeoutError as exc:
        raise Pixel86Error(
            "PROFILE_LOCKED",
            f"Chrome 目录正被其他进程占用（等待锁超时）：{pdir}",
        ) from exc
    except Pixel86Error:
        raise
    except Exception as exc:
        raise Pixel86Error(
            "COOKIE_EXPORT_FAILED",
            f"从 Chrome 目录导出 Cookie 失败：{type(exc).__name__}: {exc}",
        ) from exc

    raw_json, cookie_count, matched_auth = convert_playwright_cookies_to_editor_json(
        raw_cookies,
        email=resolved_email,
        authuser=0,
    )
    return {
        "email": resolved_email,
        "authUser": "u/0",
        "rawJson": raw_json,
        "fileName": f"{pdir.name}.json",
        "cookieCount": cookie_count,
        "authCookies": matched_auth,
        "sizeBytes": len(raw_json.encode("utf-8")),
    }


def validate_account_line_for_card(account_line: str, card: CardCapability) -> str:
    """按 86ai.one 官方文档规范校验并标准化 `账号|密码|2FA` 字符串。"""
    raw = str(account_line or "").strip()
    if not raw:
        raise Pixel86Error("INVALID_ACCOUNT_LINE", "账号信息为空。")
    sep = None
    for cand in ("|", "----", "---", "--", "-"):
        if cand in raw:
            sep = cand
            break
    if not sep:
        raise Pixel86Error("INVALID_ACCOUNT_LINE", "账号行缺少分隔符（推荐用 | 分隔：账号|密码|32位2FA）。")
    parts = [p.strip() for p in raw.split(sep) if p.strip()]
    if len(parts) not in (3, 4):
        raise Pixel86Error(
            "INVALID_ACCOUNT_LINE",
            f"账号行字段数为 {len(parts)}，需为 3 段（账号|密码|2FA）或 4 段（账号|密码|辅助邮箱|2FA）。",
        )
    twofa_clean = re.sub(r"\s+", "", parts[-1])
    if _TWOFA_SECRET_32_RE.match(twofa_clean):
        parts[-1] = twofa_clean
        return "|".join(parts)
    if _TWOFA_BACKUP_8_RE.match(twofa_clean):
        if "不支持备用码" in (card.confirm_message or "") or card.card_type == 105:
            raise Pixel86Error(
                "BACKUP_CODE_NOT_SUPPORTED",
                "当前卡密（类型 105）明确不支持 8 位备用码提交，仅支持 32 位 2FA 密钥或 Cookie(CK) 登录。",
            )
        parts[-1] = twofa_clean
        return "|".join(parts)
    raise Pixel86Error(
        "INVALID_2FA_FORMAT",
        f"2FA 长度无效（去空白后为 {len(twofa_clean)} 位，需为 32 位密钥）。",
    )


def validate_short_url(short_url: str) -> str:
    raw = str(short_url or "").strip()
    if raw.lower().startswith("g.co/"):
        raw = "https://" + raw
    if not _SHORT_LINK_RE.match(raw):
        raise Pixel86Error("INVALID_SHORT_URL", f"短链格式无效，仅支持 https://g.co/...：{short_url}")
    return raw


def is_non_retryable_result(result_text: str) -> bool:
    """判断 86ai.one 任务失败文案是否属于不可自愈的确定性失败。"""
    low = str(result_text or "").strip().lower()
    if not low:
        return False
    return any(kw in low for kw in _NON_RETRYABLE_RESULT_KEYWORDS)


class Pixel86Client:
    """`https://86ai.one` 轻量 REST 客户端（标准库 `urllib`，零额外第三方依赖）。"""

    def __init__(
        self,
        base_url: str = BASE_URL,
        *,
        timeout_sec: float = 30.0,
        opener: Optional[Callable[..., tuple[int, Mapping[str, str], str]]] = None,
    ) -> None:
        self.base_url = str(base_url or BASE_URL).strip().rstrip("/")
        self.timeout_sec = float(timeout_sec)
        self._opener = opener
        self._ssl_ctx = ssl.create_default_context()

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        body: Optional[Mapping[str, Any]] = None,
        headers: Optional[Mapping[str, str]] = None,
    ) -> tuple[int, Dict[str, str], Any]:
        url = f"{self.base_url}{path}"
        req_headers: Dict[str, str] = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "application/json",
        }
        if headers:
            req_headers.update({k: str(v) for k, v in headers.items()})
        data_bytes: Optional[bytes] = None
        if body is not None:
            req_headers["Content-Type"] = "application/json"
            data_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")

        if self._opener is not None:
            status, resp_headers, text = self._opener(method, url, data_bytes, req_headers, self.timeout_sec)
            hdr_dict = {str(k).lower(): str(v) for k, v in resp_headers.items()}
        else:
            req = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_sec, context=self._ssl_ctx) as resp:
                    status = int(resp.status)
                    hdr_dict = {str(k).lower(): str(v) for k, v in resp.headers.items()}
                    text = resp.read().decode("utf-8", "ignore")
            except urllib.error.HTTPError as exc:
                status = int(exc.code)
                hdr_dict = {str(k).lower(): str(v) for k, v in (exc.headers.items() if exc.headers else [])}
                text = exc.read().decode("utf-8", "ignore")
            except Exception as exc:
                raise Pixel86Error(
                    "NETWORK_ERROR",
                    f"请求 86ai.one 失败（{method} {path}）：{type(exc).__name__}: {exc}",
                    retryable=True,
                ) from exc

        try:
            payload = json.loads(text) if text.strip() else {}
        except json.JSONDecodeError:
            payload = {"raw_text": text[:500]}

        if status == 429:
            retry_after_raw = hdr_dict.get("retry-after")
            try:
                retry_after = float(retry_after_raw) if retry_after_raw else 10.0
            except ValueError:
                retry_after = 10.0
            msg = str(payload.get("message") or "触发 86ai.one 限流") if isinstance(payload, dict) else "触发限流"
            raise Pixel86Error(
                "RATE_LIMITED",
                msg,
                http_status=429,
                retryable=True,
                retry_after=max(2.0, retry_after),
            )

        if status >= 400:
            code = str(payload.get("code") or f"HTTP_{status}") if isinstance(payload, dict) else f"HTTP_{status}"
            msg = str(payload.get("message") or payload.get("detail") or text[:240]) if isinstance(payload, dict) else text[:240]
            raise Pixel86Error(
                code,
                msg,
                http_status=status,
                retryable=(status >= 500 and code not in _NON_RETRYABLE_API_CODES),
            )

        return status, hdr_dict, payload

    def inspect_card(self, card_code: str) -> CardCapability:
        """只读探查卡密类型、支持模式、确认提示与剩余额度。"""
        card = str(card_code or "").strip()
        if not card:
            raise Pixel86Error("CARD_INVALID", "卡密为空。")

        _, _, mode_res = self._request_json("POST", "/cards/input-mode", body={"card_code": card})
        mode_data = mode_res.get("data") if isinstance(mode_res, dict) else None
        if not isinstance(mode_data, dict):
            raise Pixel86Error("CARD_INVALID", f"无法识别卡密类型：{mode_res}")

        _, _, batch_res = self._request_json("POST", "/cards/batch_status", body={"codes": [card]})
        items = ((batch_res.get("data") or {}).get("items") or []) if isinstance(batch_res, dict) else []
        if not items or not isinstance(items[0], dict):
            raise Pixel86Error("CARD_INVALID", "卡密不存在或未返回额度信息。")
        info = items[0]

        confirm_msg = ""
        try:
            _, _, conf_res = self._request_json(
                "POST", "/cards/submission-confirmation", body={"card_code": card}
            )
            if isinstance(conf_res, dict) and isinstance(conf_res.get("data"), dict):
                confirm_msg = str(conf_res["data"].get("message") or "").strip()
        except Pixel86Error:
            pass

        type_name = ""
        try:
            _, _, card_tasks = self._request_json(
                "GET", f"/tasks/card/{urllib.parse.quote(card, safe='')}"
            )
            if isinstance(card_tasks, dict) and isinstance(card_tasks.get("data"), dict):
                cobj = card_tasks["data"].get("card_code_obj") or {}
                if isinstance(cobj, dict):
                    type_name = str(cobj.get("type_name") or "").strip()
        except Pixel86Error:
            pass

        return CardCapability(
            card_code=card,
            mode=str(mode_data.get("mode") or ""),
            card_type=mode_data.get("card_type"),
            is_short_link=bool(mode_data.get("is_short_link")),
            supports_cookie=bool(mode_data.get("supports_cookie")),
            total_quota=int(info.get("total_quota") or 0),
            used_quota=int(info.get("used_quota") or 0),
            status=int(info.get("status") or 0),
            status_desc=str(info.get("status_desc") or ""),
            type_name=type_name,
            confirm_message=confirm_msg,
        )

    def list_tasks(self, card_code: str, *, page: int = 1, page_size: int = 20) -> List[Dict[str, Any]]:
        _, _, res = self._request_json(
            "GET",
            f"/api/v1/tasks?page={int(page)}&page_size={int(page_size)}",
            headers={"X-Card-Code": card_code},
        )
        if not isinstance(res, dict) or not res.get("success"):
            raise Pixel86Error(
                str((res or {}).get("code") or "LIST_FAILED"),
                str((res or {}).get("message") or "查询任务列表失败"),
            )
        items = (res.get("data") or {}).get("items") or []
        return [it for it in items if isinstance(it, dict)]

    def get_task(self, card_code: str, task_id: int) -> Dict[str, Any]:
        _, _, res = self._request_json(
            "GET",
            f"/api/v1/tasks/{int(task_id)}",
            headers={"X-Card-Code": card_code},
        )
        if not isinstance(res, dict) or not res.get("success") or not isinstance(res.get("data"), dict):
            raise Pixel86Error(
                str((res or {}).get("code") or "GET_TASK_FAILED"),
                str((res or {}).get("message") or f"查询任务 {task_id} 失败"),
            )
        return res["data"]

    def cancel_task(self, card_code: str, task_id: int) -> Dict[str, Any]:
        _, _, res = self._request_json(
            "POST",
            f"/api/v1/tasks/{int(task_id)}/cancel",
            headers={"X-Card-Code": card_code},
        )
        return res if isinstance(res, dict) else {}

    def submit_account_v1(self, card_code: str, account_line: str) -> Optional[int]:
        """官方 v1 API 提交单账号（`账号|密码|2FA`），单次仅提交 1 条避免整批连坐被拒。"""
        _, _, res = self._request_json(
            "POST",
            "/api/v1/tasks",
            headers={"X-Card-Code": card_code},
            body={"accounts": [account_line]},
        )
        if not isinstance(res, dict) or not res.get("success"):
            raise Pixel86Error(
                str((res or {}).get("code") or "SUBMIT_FAILED"),
                str((res or {}).get("message") or f"提交账号任务失败：{res}"),
            )
        task_ids = (res.get("data") or {}).get("task_ids") or []
        return int(task_ids[0]) if task_ids else None

    def submit_cookie_task(self, card_code: str, cookie_item: Mapping[str, Any]) -> Optional[int]:
        """网页同款 Cookie 提交接口（`POST /tasks/submit-cookies`，仅类型 102/105 支持）。"""
        ts_utc = datetime.now(tz=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        body = {
            "card": card_code,
            "items": [
                {
                    "email": str(cookie_item.get("email") or ""),
                    "authUser": str(cookie_item.get("authUser") or "u/0"),
                    "rawJson": str(cookie_item["rawJson"]),
                    "fileName": str(cookie_item.get("fileName") or "cookies.json"),
                }
            ],
            "timestamp": ts_utc,
        }
        _, _, res = self._request_json("POST", "/tasks/submit-cookies", body=body)
        if isinstance(res, dict) and res.get("success") is False:
            raise Pixel86Error(
                str(res.get("code") or "SUBMIT_COOKIE_FAILED"),
                str(res.get("message") or f"Cookie 任务提交失败：{res}"),
            )
        return _extract_task_id_from_submit_response(res)

    def submit_short_link_task(self, card_code: str, short_url: str) -> Optional[int]:
        """网页同款短链提交接口（`POST /tasks/submit`，仅类型 106 短链卡密允许）。"""
        ts_utc = datetime.now(tz=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        body = {
            "card": card_code,
            "accounts": [short_url],
            "timestamp": ts_utc,
        }
        _, _, res = self._request_json("POST", "/tasks/submit", body=body)
        if isinstance(res, dict) and res.get("success") is False:
            raise Pixel86Error(
                str(res.get("code") or "SUBMIT_SHORT_LINK_FAILED"),
                str(res.get("message") or f"短链任务提交失败：{res}"),
            )
        return _extract_task_id_from_submit_response(res)


def _extract_task_id_from_submit_response(res: Any) -> Optional[int]:
    if not isinstance(res, dict):
        return None
    data = res.get("data")
    for container in (data, res):
        if not isinstance(container, dict):
            continue
        tids = container.get("task_ids")
        if isinstance(tids, list) and tids:
            try:
                return int(tids[0])
            except (TypeError, ValueError):
                pass
        tid = container.get("task_id") or container.get("id")
        if tid is not None:
            try:
                return int(tid)
            except (TypeError, ValueError):
                pass
    return None


def _resolve_new_task_id(
    client: Pixel86Client,
    card_code: str,
    existing_ids: set[int],
) -> Optional[int]:
    """当提交接口未直接返回 `task_id` 或发生提交超时时，按卡密反查新出现的任务 ID，防止无幂等键重复提交。"""
    tasks = client.list_tasks(card_code, page=1, page_size=20)
    new_ids = sorted(
        (int(t["id"]) for t in tasks if t.get("id") is not None and int(t["id"]) not in existing_ids),
        reverse=True,
    )
    return new_ids[0] if new_ids else None


def _append_run_log(result: Pixel86Result, *, card_code: str, log_path: Path = DEFAULT_PIXEL86_LOG_PATH) -> None:
    if is_file_logging_disabled():
        return
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "ts": _now_iso_cn(),
            "card_masked": _mask_card(card_code),
            **result.as_dict(),
        }
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass


def verify_with_86ai(
    card_code: str,
    *,
    profile_dir: str | Path = "",
    email: str = "",
    account_line: str = "",
    short_url: str = "",
    cookie_item: Optional[Mapping[str, Any]] = None,
    base_url: str = BASE_URL,
    retry_on_fail: bool = True,
    max_attempts: int = 3,
    poll_interval_sec: float = POLL_INTERVAL_SEC,
    task_timeout_sec: float = TASK_TIMEOUT_SEC,
    retry_delay_sec: float = RETRY_DELAY_SEC,
    dry_run: bool = False,
    client: Optional[Pixel86Client] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    log_fn: Callable[[str], None] = _log,
) -> Pixel86Result:
    """核心入口：前置校验卡密 -> 提交任务 -> 轮询终态 -> 失败安全重试 -> 落盘日志。"""
    card = str(card_code or "").strip()
    has_cookie = bool(str(profile_dir or "").strip()) or cookie_item is not None
    has_account = bool(str(account_line or "").strip())
    has_short = bool(str(short_url or "").strip())
    selected_count = int(has_cookie) + int(has_account) + int(has_short)
    if selected_count != 1:
        raise ValueError("必须且仅能指定一种输入方式：profile_dir(或 cookie_item)、account_line、short_url 三选一。")

    submit_mode = "cookie" if has_cookie else ("account" if has_account else "short_link")
    eff_max_attempts = max(1, int(max_attempts)) if retry_on_fail else 1
    eff_poll = max(5.0, float(poll_interval_sec))  # 严守 86ai.one 文档“间隔 >= 5 秒”
    api = client or Pixel86Client(base_url=base_url)

    # 1. 前置只读检查卡密类型与剩余额度（Fail-Closed）
    cap = api.inspect_card(card)
    log_fn(
        f"卡密 {_mask_card(card)} | 类型={cap.card_type} ({cap.type_name or cap.mode}) | "
        f"状态={cap.status_desc or cap.status} | 额度={cap.used_quota}/{cap.total_quota}（剩余 {cap.remaining_quota}） | "
        f"支持Cookie={cap.supports_cookie} | 短链卡={cap.is_short_link}"
    )
    if cap.status != 1:
        res = Pixel86Result(
            ok=False,
            submit_mode=submit_mode,
            card_type=cap.card_type,
            email=email,
            error_code="CARD_UNAVAILABLE",
            message=f"卡密不可用（status={cap.status}, {cap.status_desc}）",
            remaining_quota_after=cap.remaining_quota,
            dry_run=dry_run,
        )
        _append_run_log(res, card_code=card)
        return res
    if cap.remaining_quota <= 0:
        res = Pixel86Result(
            ok=False,
            submit_mode=submit_mode,
            card_type=cap.card_type,
            email=email,
            error_code="QUOTA_INSUFFICIENT",
            message=f"卡密剩余额度为 0（已用 {cap.used_quota}/{cap.total_quota}）。",
            remaining_quota_after=0,
            dry_run=dry_run,
        )
        _append_run_log(res, card_code=card)
        return res

    # 2. 按模式准备并严格校验输入载荷
    prepared_cookie: Optional[Dict[str, Any]] = None
    prepared_account = ""
    prepared_short = ""
    resolved_email = str(email or "").strip()

    if submit_mode == "cookie":
        if not cap.supports_cookie:
            raise Pixel86Error(
                "COOKIE_NOT_SUPPORTED",
                f"当前卡密类型 {cap.card_type} 不支持 Cookie 提交（仅类型 102/105 支持）。",
            )
        if cookie_item is not None:
            prepared_cookie = dict(cookie_item)
            resolved_email = resolved_email or str(prepared_cookie.get("email") or "")
        else:
            log_fn(f"正在从本地 Chrome 目录导出 Google Cookie：{profile_dir}")
            prepared_cookie = export_google_cookies_from_profile(profile_dir, email=resolved_email)
            resolved_email = prepared_cookie["email"]
            log_fn(
                f"Cookie 导出成功 | email={resolved_email or '(未识别)'} | "
                f"条数={prepared_cookie['cookieCount']} | 大小={prepared_cookie['sizeBytes']}B | "
                f"关键登录态={','.join(prepared_cookie['authCookies'][:5])}"
            )
    elif submit_mode == "account":
        if cap.is_short_link:
            raise Pixel86Error("MODE_MISMATCH", "当前为短链卡密（类型 106），不能提交账号密码。")
        prepared_account = validate_account_line_for_card(account_line, cap)
        resolved_email = resolved_email or prepared_account.split("|", 1)[0]
    else:
        if not cap.is_short_link:
            raise Pixel86Error(
                "MODE_MISMATCH",
                f"当前卡密（类型 {cap.card_type}）不是短链过验卡密，不能提交 g.co 短链。",
            )
        prepared_short = validate_short_url(short_url)

    if dry_run:
        res = Pixel86Result(
            ok=True,
            submit_mode=submit_mode,
            card_type=cap.card_type,
            email=resolved_email,
            message="dry_run 预检通过（未向 86ai.one 提交任务）",
            remaining_quota_after=cap.remaining_quota,
            dry_run=True,
        )
        log_fn(res.message)
        return res

    # 3. 执行提交 -> 轮询 -> 失败安全重试
    attempts: List[AttemptRecord] = []
    final_task_id: Optional[int] = None
    final_status: Optional[int] = None
    final_status_name = ""
    final_result_text = ""
    final_error_code = ""
    final_message = ""

    for attempt_no in range(1, eff_max_attempts + 1):
        started = time.monotonic()
        existing_ids: set[int] = set()
        try:
            existing_ids = {int(t["id"]) for t in api.list_tasks(card, page=1, page_size=20) if t.get("id") is not None}
        except Pixel86Error:
            pass

        log_fn(f"[第 {attempt_no}/{eff_max_attempts} 轮] 提交 {submit_mode} 任务 -> {resolved_email or prepared_short}")
        task_id: Optional[int] = None
        try:
            if submit_mode == "cookie":
                assert prepared_cookie is not None
                task_id = api.submit_cookie_task(card, prepared_cookie)
            elif submit_mode == "account":
                task_id = api.submit_account_v1(card, prepared_account)
            else:
                task_id = api.submit_short_link_task(card, prepared_short)
        except Pixel86Error as exc:
            # 文档提醒：网络超时无幂等键，先反查列表确认是否其实已建单
            if exc.code == "NETWORK_ERROR":
                try:
                    recovered_id = _resolve_new_task_id(api, card, existing_ids)
                except Pixel86Error:
                    recovered_id = None
                if recovered_id is not None:
                    log_fn(f"提交超时但查到已新建任务 task_id={recovered_id}，直接切入轮询（不重复提交）。")
                    task_id = recovered_id
            if task_id is None:
                elapsed = round(time.monotonic() - started, 2)
                attempts.append(
                    AttemptRecord(
                        attempt_no=attempt_no,
                        task_id=None,
                        status=None,
                        status_name="提交失败",
                        result="",
                        elapsed_sec=elapsed,
                        error_code=exc.code,
                        error_message=exc.message,
                    )
                )
                final_error_code = exc.code
                final_message = exc.message
                log_fn(f"[第 {attempt_no} 轮提交失败] code={exc.code} | {exc.message}")
                if exc.code in _NON_RETRYABLE_API_CODES or not exc.retryable or attempt_no >= eff_max_attempts:
                    break
                wait_s = exc.retry_after if exc.retry_after else retry_delay_sec
                log_fn(f"等待 {wait_s:.1f}s 后重试...")
                sleep_fn(wait_s)
                continue

        if task_id is None:
            try:
                task_id = _resolve_new_task_id(api, card, existing_ids)
            except Pixel86Error as exc:
                final_error_code = exc.code
                final_message = f"任务已提交但反查 task_id 失败：{exc.message}"
                break
        if task_id is None:
            final_error_code = "TASK_ID_MISSING"
            final_message = "提交接口返回成功，但未在卡密任务列表中定位到新建 task_id。"
            break

        final_task_id = task_id
        log_fn(f"任务已创建 task_id={task_id}，开始每 {eff_poll:.1f}s 轮询（超时 {task_timeout_sec:.0f}s）...")

        # 轮询单任务直到终态或超时
        deadline = time.monotonic() + float(task_timeout_sec)
        last_status: Optional[int] = None
        last_status_name = ""
        last_result = ""
        submitted_at = ""
        completed_at = ""
        poll_error_code = ""
        poll_error_msg = ""

        while True:
            try:
                tdata = api.get_task(card, task_id)
                cur_status = int(tdata.get("status") or 0)
                cur_name = str(tdata.get("status_name") or "")
                cur_result = str(tdata.get("result") or "").strip()
                submitted_at = str(tdata.get("submitted_at") or "")
                completed_at = str(tdata.get("completed_at") or "")

                if cur_status != last_status or cur_result != last_result:
                    log_fn(
                        f"  task_id={task_id} | status={cur_status}({cur_name}) | "
                        f"耗时={time.monotonic() - started:.1f}s | result={cur_result or '-'}"
                    )
                last_status = cur_status
                last_status_name = cur_name
                last_result = cur_result

                if cur_status in _TERMINAL_STATUSES:
                    break
            except Pixel86Error as exc:
                if exc.code == "RATE_LIMITED":
                    wait_s = exc.retry_after or 10.0
                    log_fn(f"  查询触发限流，退避 {wait_s:.1f}s...")
                    sleep_fn(wait_s)
                    continue
                poll_error_code = exc.code
                poll_error_msg = exc.message
                log_fn(f"  查询异常（将继续尝试直至超时）：{exc.code}: {exc.message}")

            if time.monotonic() >= deadline:
                poll_error_code = "POLL_TIMEOUT"
                poll_error_msg = f"等待任务 task_id={task_id} 超过 {task_timeout_sec:.0f}s 未达终态（当前 status={last_status}）"
                # 若仍在排队(status=1)，尝试礼貌取消释放名额
                if last_status == STATUS_WAITING:
                    try:
                        api.cancel_task(card, task_id)
                        log_fn(f"  超时且仍在排队，已自动取消 task_id={task_id} 释放额度。")
                    except Pixel86Error:
                        pass
                break

            sleep_fn(eff_poll)

        elapsed = round(time.monotonic() - started, 2)
        attempts.append(
            AttemptRecord(
                attempt_no=attempt_no,
                task_id=task_id,
                status=last_status,
                status_name=last_status_name,
                result=last_result,
                elapsed_sec=elapsed,
                error_code=poll_error_code,
                error_message=poll_error_msg,
                submitted_at=submitted_at,
                completed_at=completed_at,
            )
        )
        final_status = last_status
        final_status_name = last_status_name
        final_result_text = last_result

        if last_status == STATUS_COMPLETED:
            final_error_code = ""
            final_message = f"86ai.one 返回已完成（task_id={task_id}）：{last_result or '已完成'}"
            log_fn(f"✅ {final_message}")
            break

        if poll_error_code == "POLL_TIMEOUT":
            final_error_code = poll_error_code
            final_message = poll_error_msg
            log_fn(f"⏱ {final_message}（任务可能仍在后台处理，不贸然重复提交）")
            break

        # status=4(失败) 或 status=5(已取消)：判断是否安全重试
        final_error_code = "TASK_FAILED" if last_status == STATUS_FAILED else "TASK_CANCELLED"
        final_message = f"task_id={task_id} 未通过（status={last_status} {last_status_name}）：{last_result or '无返回详情'}"
        log_fn(f"❌ {final_message}")

        if attempt_no >= eff_max_attempts:
            break
        if is_non_retryable_result(last_result):
            log_fn(f"命中确定性不可自愈失败原因（{last_result}），立即停止重试，防止触发跨卡密拦截。")
            break

        # 重试前再次确认卡密剩余额度（确认失败确实退回了额度）
        try:
            cap_now = api.inspect_card(card)
            if cap_now.remaining_quota <= 0:
                log_fn(f"复查卡密剩余额度为 0（{cap_now.used_quota}/{cap_now.total_quota}），停止重试。")
                final_error_code = "QUOTA_EXHAUSTED_AFTER_FAIL"
                break
        except Pixel86Error:
            pass

        log_fn(f"非确定性失败且卡密额度仍在，{retry_delay_sec:.1f}s 后自动进行第 {attempt_no + 1}/{eff_max_attempts} 轮重试...")
        sleep_fn(retry_delay_sec)

    # 结束后读一次最终卡密余量
    remaining_after: Optional[int] = None
    try:
        remaining_after = api.inspect_card(card).remaining_quota
    except Pixel86Error:
        pass

    result_obj = Pixel86Result(
        ok=(final_status == STATUS_COMPLETED),
        submit_mode=submit_mode,
        card_type=cap.card_type,
        email=resolved_email,
        task_id=final_task_id,
        status=final_status,
        status_name=final_status_name,
        result=final_result_text,
        error_code=final_error_code,
        message=final_message,
        attempts=attempts,
        remaining_quota_after=remaining_after,
        dry_run=False,
    )
    _append_run_log(result_obj, card_code=card)
    return result_obj


def _build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="调用 86ai.one API 执行过验（支持已登录目录 Cookie / 账密2FA / 短链）")
    p.add_argument("--card", default=CARD_CODE, help="86ai.one 卡密")
    p.add_argument("--profile-dir", default=PROFILE_DIR, help="已登录 Chrome 目录路径（自动导出 Google Cookie 提交）")
    p.add_argument("--email", default=EMAIL_HINT, help="账号邮箱提示（配合 --profile-dir 使用）")
    p.add_argument("--account", default=ACCOUNT_LINE, help="账密+2FA 行（格式: 账号|密码|32位2FA）")
    p.add_argument("--short-url", default=SHORT_URL, help="g.co 验证短链（仅短链卡密可用）")
    p.add_argument("--base-url", default=BASE_URL, help="86ai.one 站点根地址")
    p.add_argument("--max-attempts", type=int, default=MAX_ATTEMPTS, help="失败时最大总尝试次数")
    p.add_argument("--no-retry", action="store_true", help="禁用失败自动重试")
    p.add_argument("--poll-interval", type=float, default=POLL_INTERVAL_SEC, help="轮询间隔秒数（>=5）")
    p.add_argument("--timeout", type=float, default=TASK_TIMEOUT_SEC, help="单轮任务等待超时秒数")
    p.add_argument("--dry-run", action="store_true", default=DRY_RUN, help="仅预检卡密与导出 Cookie，不提交任务")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    # 若命令行显式传了某一种模式，清空默认配置中其它模式，避免三选一冲突
    cli_tokens = set(argv if argv is not None else sys.argv[1:])
    profile_dir = args.profile_dir
    account_line = args.account
    short_url = args.short_url
    if any(t.startswith("--account") for t in cli_tokens):
        profile_dir = ""
        short_url = ""
    elif any(t.startswith("--short-url") for t in cli_tokens):
        profile_dir = ""
        account_line = ""
    elif any(t.startswith("--profile-dir") for t in cli_tokens):
        account_line = ""
        short_url = ""

    try:
        res = verify_with_86ai(
            args.card,
            profile_dir=profile_dir,
            email=args.email,
            account_line=account_line,
            short_url=short_url,
            base_url=args.base_url,
            retry_on_fail=(RETRY_ON_FAIL and not args.no_retry),
            max_attempts=args.max_attempts,
            poll_interval_sec=args.poll_interval,
            task_timeout_sec=args.timeout,
            dry_run=args.dry_run,
        )
    except Exception as exc:
        _log(f"运行异常：{exc}")
        return 2

    print("\n=== 执行结果摘要 ===")
    print(json.dumps(res.as_dict(), ensure_ascii=False, indent=2))
    return 0 if res.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
