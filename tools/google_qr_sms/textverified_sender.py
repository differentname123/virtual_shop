"""模块 3：独立的美区发短信客户端 (`tools/google_qr_sms/textverified_sender.py`)。

最小单一职责（零依赖登录/网页/短链解析浏览器）：
1. 查询账户余额、已购买的租用号码清单以及哪些当前可用；
2. 接收上游传来的 `(目标号码, 短信正文)`：
   - 已有活跃卡时不做死白名单拦死，只做纯数字协议清洗后直接发给平台试；
   - 按顺序逐张尝试当前可用的 `googlesend` 1 天卡，支持排除已被 Google 拉黑的卡；
3. **确定性自动买卡原则（Fail-Closed）**：
   - 只有同时满足「目标号已确证属美区可发范围」且「确凿无可用卡（0 张未排除活跃卡，或全部已有卡均因明确的卡失效/限额报错失败）」且「余额充足」时，才花 `$2.00` 自动租新卡；
   - 遇到任何不确定情况（平台 5xx 抖动、语义不明的报错、目标号非已知美区格式、或平台拒收目标号）一律**打印具体疑问并暂停（`uncertain_auto_rent` / `target_rejected`）**，绝不贸然买卡。

直接运行本文件（改底部常量即可）：
- `MODE = "status"`：零花费查看余额、已买号码与当前可用号码；
- `MODE = "send"`：填入 `TARGET_NUMBER`、`SMS_BODY` 与 `AUTO_RENT` 直接发送。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any, Callable, Optional, Sequence
import uuid

import httpx

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.logging_utils import is_file_logging_disabled
from core.paths import DEFAULT_LOG_DIR
from tools.google_qr_sms.parser import SmsTargetClassification, classify_sms_target

TEXTVERIFIED_BASE_URL = "https://www.textverified.com"
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "config.local.json"
DEFAULT_SMS_AUDIT_LOG_PATH = DEFAULT_LOG_DIR / "textverified_sms.jsonl"
DEFAULT_SERVICE_NAME = "googlesend"
DEFAULT_DURATION = "oneDay"
DEFAULT_ONE_DAY_RENTAL_PRICE = 2.0
# 令牌到期前 60 秒提前刷新，避免请求中途 401
_TOKEN_REFRESH_MARGIN_SEC = 60.0
# 新购 1 天卡等待分配号码的最长秒数
_SALE_POLL_TIMEOUT_SEC = 30.0
# 仅对幂等请求（鉴权与 GET）做 2 次代理 TLS 抖动重试；绝不盲目重试非幂等发信 POST
_TRANSIENT_RETRY_DELAYS_SEC = (0.5, 1.2)
# 租用列表翻页硬上限（防止异常分页链接死循环）
_MAX_RENTAL_LIST_PAGES = 10
# 单份 JSONL 审计日志体积上限（超限自动原子滚动到 .1，确保磁盘占用有界）
_JSONL_MAX_BYTES = 5 * 1024 * 1024
_JSONL_LOCK = threading.Lock()
_TZ_CN = timezone(timedelta(hours=8))


def append_jsonl_record(
    path: Path | str,
    record: dict[str, Any],
    *,
    max_bytes: int = _JSONL_MAX_BYTES,
    respect_disable_env: bool = True,
) -> bool:
    """线程安全、有界滚动地追加 1 行结构化 JSONL 审计记录（SSOT 公共入口）。"""
    if respect_disable_env and is_file_logging_disabled():
        return False
    target = Path(path)
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with _JSONL_LOCK:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if max_bytes > 0 and target.is_file() and target.stat().st_size >= max_bytes:
                backup = target.with_name(f"{target.name}.1")
                try:
                    os.replace(str(target), str(backup))
                except OSError:
                    pass
            with target.open("a", encoding="utf-8") as fh:
                fh.write(line)
            return True
        except OSError:
            return False

_DIGITS_RE = re.compile(r"\D+")

# 平台明确拒收“目标号码”的错误特征（换卡或买新卡也绝无可能成功，必须立即止损）
_TARGET_REJECT_RE = re.compile(
    r"(?:invalid|unsupported|disallowed|blocked)\s+(?:send\s*to|sendto|recipient|destination|phone|number|short\s*code|country)"
    r"|(?:send\s*to|sendto|recipient|destination|country|international|short\s*code).*(?:invalid|unsupported|not\s+supported|not\s+allowed|cannot\s+send\s+to)"
    r"|international\s+(?:sms|number|messaging|destination)",
    re.IGNORECASE,
)

# 确凿指向“当前这张卡本身不可用/已达限额/已失效”的错误特征（只有命中这些或 HTTP 429/404/410 才构成确定性换卡/买卡依据）
_CARD_UNAVAILABLE_RE = re.compile(
    r"\b(?:expired|inactive|ended|canceled|cancelled|terminated|exhausted|quota|daily\s+limit|rate\s+limit|limit\s+reached|limit\s+exceeded|too\s+many)\b"
    r"|not\s+active|no\s+longer\s+active"
    r"|(?:reservation|rental|line)\s+.*(?:expired|inactive|invalid|not\s+found|disabled|suspended|blocked|ended|cannot\s+send)",
    re.IGNORECASE,
)


class TextVerifiedError(RuntimeError):
    """显式 Fail-Closed 异常。

    常见 `code` 分类（便于上游精准分流与人工介入）：
    - `insufficient_balance`：账户没钱了，无法租新卡；
    - `target_rejected`：平台明确拒收目标号码（非卡片问题，已止损不买卡）；
    - `uncertain_auto_rent`：是否应花 `$2.00` 买新卡存在不确定性（如平台 5xx/模糊报错/非已知美区号），已暂停等待人工介入；
    - `all_cards_failed`：现有卡全部确凿不可用，且未开启 `auto_rent`；
    - `no_active_rental`：当前无可用活跃卡，且未开启 `auto_rent`；
    - `auth_failed` / `network_error` / `not_configured`：全局凭据或代理故障；
    - `invalid_target` / `invalid_body`：上游入参为空或无数字。
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 0,
        attempts: tuple["CardAttempt", ...] = (),
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = int(status_code)
        self.attempts = tuple(attempts)


@dataclass(frozen=True)
class TextVerifiedConfig:
    api_key: str = ""
    api_username: str = ""
    base_url: str = TEXTVERIFIED_BASE_URL
    proxy: Optional[str] = None
    service_name: str = DEFAULT_SERVICE_NAME
    duration: str = DEFAULT_DURATION

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key.strip() and self.api_username.strip())


@dataclass(frozen=True)
class AccountInfo:
    username: str
    balance: float


@dataclass(frozen=True)
class ActiveRental:
    """一条已购买的租用号码记录（`is_usable=True` 表示当前可直接用来发 Google 短信）。"""

    reservation_id: str
    number: str
    service_name: str
    state: str
    created_at: str = ""
    ends_at: str = ""
    is_usable: bool = True


@dataclass(frozen=True)
class CardAttempt:
    """单张卡的发信尝试记录（清晰标明是成功、确凿卡失效还是原因不明）。"""

    reservation_id: str
    number: str
    ok: bool
    rented_new: bool = False
    error_code: str = ""
    detail: str = ""


@dataclass(frozen=True)
class SmsDispatchResult:
    reservation_id: str
    sender_number: str
    send_to: str
    recipient_raw: str
    body: str
    target_kind: str
    rented_new: bool
    rent_reason: str = ""
    target_warning: str = ""
    attempts: tuple[CardAttempt, ...] = ()


def load_textverified_config(
    *,
    api_key: Optional[str] = None,
    api_username: Optional[str] = None,
    proxy: Optional[str] = None,
    config_path: Path = DEFAULT_CONFIG_PATH,
) -> TextVerifiedConfig:
    """凭据读取优先级：显式入参 > 环境变量 > 本地被 git 忽略的 config.local.json。"""
    file_data: dict[str, Any] = {}
    cfg_file = Path(config_path)
    if cfg_file.is_file():
        try:
            loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                file_data = (
                    loaded.get("textverified", loaded)
                    if isinstance(loaded.get("textverified"), dict)
                    else loaded
                )
        except (OSError, json.JSONDecodeError):
            file_data = {}

    resolved_key = str(
        api_key or os.getenv("TEXTVERIFIED_API_KEY", "") or file_data.get("api_key", "")
    ).strip()
    resolved_user = str(
        api_username or os.getenv("TEXTVERIFIED_API_USERNAME", "") or file_data.get("api_username", "")
    ).strip()
    resolved_base = str(
        os.getenv("TEXTVERIFIED_BASE_URL", "") or file_data.get("base_url", "") or TEXTVERIFIED_BASE_URL
    ).strip().rstrip("/")
    resolved_proxy = proxy
    if resolved_proxy is None:
        raw_proxy = str(file_data.get("proxy", "") or "").strip()
        resolved_proxy = raw_proxy or None

    return TextVerifiedConfig(
        api_key=resolved_key,
        api_username=resolved_user,
        base_url=resolved_base or TEXTVERIFIED_BASE_URL,
        proxy=resolved_proxy,
    )


def _parse_iso_epoch(raw: str) -> float:
    text = str(raw or "").strip()
    if not text:
        return 0.0
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return 0.0


def _extract_error_detail(response: httpx.Response) -> str:
    try:
        data = response.json()
        if isinstance(data, dict):
            for key in ("errorDescription", "message", "detail", "title", "error"):
                val = data.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    except Exception:
        pass
    text = (response.text or "").strip()
    return text[:240] if text else f"HTTP {response.status_code}"


def _is_insufficient_balance_text(text: str) -> bool:
    low = str(text or "").lower()
    return (
        "insufficient balance" in low
        or "insufficient credit" in low
        or "insufficient fund" in low
        or "not enough balance" in low
        or "not enough credit" in low
    )


def _prepare_send_to(recipient: str) -> tuple[str, SmsTargetClassification, str]:
    """清洗协议所需的纯数字目标号，不做死白名单拦截。

    返回 `(send_to_digits, classification, warning_note)`：
    - 已知美区短码/美区 10 位长号（含 `+1` 去前导 `1`）：直接按标准美区格式发；
    - 其他含数字的号码（如未知新短码或外区长号）：提取纯数字透传给已有卡实测，同时附上提醒供自动买卡边界判断。
    """
    raw = str(recipient or "").strip()
    target = classify_sms_target(raw)
    if target.send_to:
        return target.send_to, target, ""

    digits = _DIGITS_RE.sub("", raw)
    if not digits:
        raise TextVerifiedError("invalid_target", f"目标收信号码无效（缺少有效数字）：{raw!r}")

    warning = f"目标号码 {raw} 不在已知美区短码/美号清单中（判定={target.kind}），已按纯数字 {digits} 透传给平台实测。"
    return digits, target, warning


def _classify_send_http_error(status_code: int, detail: str) -> str:
    """将单卡发信 HTTP 报错严格分类为：target_rejected | card_unavailable | uncertain_send_error。"""
    if _TARGET_REJECT_RE.search(detail):
        return "target_rejected"
    if status_code in (404, 410, 429):
        return "card_unavailable"
    if status_code in (400, 403, 409, 422) and _CARD_UNAVAILABLE_RE.search(detail):
        return "card_unavailable"
    return "uncertain_send_error"


def _normalize_exclude_tokens(exclude_reservation_ids: Optional[Sequence[str]]) -> set[str]:
    tokens: set[str] = set()
    for item in exclude_reservation_ids or ():
        s = str(item or "").strip()
        if not s:
            continue
        tokens.add(s)
        digits = _DIGITS_RE.sub("", s)
        if digits:
            tokens.add(digits)
            if len(digits) == 11 and digits.startswith("1"):
                tokens.add(digits[1:])
    return tokens


def _card_is_excluded(card: ActiveRental, exclude_tokens: set[str]) -> bool:
    if not exclude_tokens:
        return False
    if card.reservation_id in exclude_tokens:
        return True
    num_digits = _DIGITS_RE.sub("", card.number)
    if num_digits and num_digits in exclude_tokens:
        return True
    if len(num_digits) == 11 and num_digits.startswith("1") and num_digits[1:] in exclude_tokens:
        return True
    return False


class TextVerifiedSender:
    """线程安全、职责纯粹的 TextVerified API v2 发信与号码管理客户端。"""

    def __init__(
        self,
        config: Optional[TextVerifiedConfig] = None,
        *,
        timeout: float = 20.0,
        transport: Optional[httpx.BaseTransport] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        audit_log_path: Optional[Path | str] = None,
    ) -> None:
        self.config = config or load_textverified_config()
        self.timeout = max(5.0, float(timeout))
        self._transport = transport
        self._sleep = sleep_fn
        self._explicit_audit_log_path = Path(audit_log_path) if audit_log_path is not None else None
        self._lock = threading.Lock()
        self._bearer_token = ""
        self._bearer_expires_at = 0.0

    @property
    def is_configured(self) -> bool:
        return self.config.is_configured

    def _require_configured(self) -> None:
        if not self.config.is_configured:
            raise TextVerifiedError(
                "not_configured",
                "TextVerified API 尚未配置：请在 tools/google_qr_sms/config.local.json 或环境变量中填入凭据。",
            )

    def _new_client(self) -> httpx.Client:
        kwargs: dict[str, Any] = {"timeout": self.timeout, "follow_redirects": True}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        elif self.config.proxy:
            kwargs["proxy"] = self.config.proxy
        return httpx.Client(**kwargs)

    def _resolve_url(self, href: str) -> str:
        clean = str(href or "").strip()
        if clean.startswith(("http://", "https://")):
            return clean
        return f"{self.config.base_url}/{clean.lstrip('/')}"

    def _ensure_bearer(self, client: httpx.Client, *, force: bool = False) -> str:
        self._require_configured()
        now = time.time()
        with self._lock:
            if not force and self._bearer_token and (self._bearer_expires_at - _TOKEN_REFRESH_MARGIN_SEC) > now:
                return self._bearer_token

            url = self._resolve_url("/api/pub/v2/auth")
            resp: Optional[httpx.Response] = None
            last_exc: Optional[Exception] = None
            for retry_idx in range(len(_TRANSIENT_RETRY_DELAYS_SEC) + 1):
                try:
                    resp = client.post(
                        url,
                        headers={
                            "X-API-KEY": self.config.api_key,
                            "X-API-USERNAME": self.config.api_username,
                        },
                    )
                    last_exc = None
                    break
                except httpx.HTTPError as exc:
                    last_exc = exc
                    if retry_idx < len(_TRANSIENT_RETRY_DELAYS_SEC):
                        self._sleep(_TRANSIENT_RETRY_DELAYS_SEC[retry_idx])
            if last_exc is not None or resp is None:
                raise TextVerifiedError("network_error", f"连接 TextVerified 鉴权接口失败：{last_exc}") from last_exc

            if resp.status_code >= 400:
                raise TextVerifiedError(
                    "auth_failed",
                    f"TextVerified API 鉴权失败（HTTP {resp.status_code}）：{_extract_error_detail(resp)}",
                    status_code=resp.status_code,
                )

            data = resp.json()
            token = str(data.get("token") or "").strip()
            if not token:
                raise TextVerifiedError("auth_failed", "TextVerified 鉴权响应缺少 token 字段。")
            expires_at = _parse_iso_epoch(str(data.get("expiresAt") or "")) or (now + 600.0)
            self._bearer_token = token
            self._bearer_expires_at = expires_at
            return token

    def _request_json(
        self,
        client: httpx.Client,
        method: str,
        href: str,
        *,
        json_body: Optional[dict[str, Any]] = None,
        extra_headers: Optional[dict[str, str]] = None,
    ) -> tuple[httpx.Response, Any]:
        url = self._resolve_url(href)
        is_idempotent = str(method or "").upper() in ("GET", "HEAD", "OPTIONS")
        max_retries = len(_TRANSIENT_RETRY_DELAYS_SEC) if is_idempotent else 0
        for attempt in range(2):
            token = self._ensure_bearer(client, force=(attempt == 1))
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            if extra_headers:
                headers.update(extra_headers)
            resp: Optional[httpx.Response] = None
            last_exc: Optional[Exception] = None
            for retry_idx in range(max_retries + 1):
                try:
                    resp = client.request(method, url, headers=headers, json=json_body)
                    last_exc = None
                    break
                except httpx.HTTPError as exc:
                    last_exc = exc
                    if retry_idx < max_retries:
                        self._sleep(_TRANSIENT_RETRY_DELAYS_SEC[retry_idx])
            if last_exc is not None or resp is None:
                raise TextVerifiedError("network_error", f"调用 TextVerified 接口网络异常：{last_exc}") from last_exc

            if resp.status_code == 401 and attempt == 0:
                continue
            if resp.status_code >= 400:
                detail = _extract_error_detail(resp)
                if _is_insufficient_balance_text(detail):
                    raise TextVerifiedError(
                        "insufficient_balance",
                        f"TextVerified 账户余额不足，请先充值（服务端提示：{detail}）。",
                        status_code=resp.status_code,
                    )
                code = "rate_limited" if resp.status_code == 429 else "api_error"
                raise TextVerifiedError(
                    code,
                    f"HTTP {resp.status_code}: {detail}",
                    status_code=resp.status_code,
                )
            if not resp.content:
                return resp, None
            try:
                return resp, resp.json()
            except ValueError:
                return resp, resp.text
        raise TextVerifiedError("auth_failed", "TextVerified Bearer Token 刷新失败。")

    def get_account_info(self) -> AccountInfo:
        """查询当前账号与余额。"""
        with self._new_client() as client:
            _, data = self._request_json(client, "GET", "/api/pub/v2/account/me")
        if not isinstance(data, dict):
            raise TextVerifiedError("api_error", "账户接口返回格式异常。")
        return AccountInfo(
            username=str(data.get("username") or self.config.api_username),
            balance=float(data.get("currentBalance") or 0.0),
        )

    def list_rentals(self) -> list[ActiveRental]:
        """列出账号下已购买的全部非续费租用号码，并标出哪些当前可用于发 Google 短信 (`is_usable`)。"""
        want_service = self.config.service_name.lower()
        rentals: list[ActiveRental] = []
        seen_ids: set[str] = set()
        next_href: Optional[str] = "/api/pub/v2/reservations/rental/nonrenewable"

        with self._new_client() as client:
            for _ in range(_MAX_RENTAL_LIST_PAGES):
                if not next_href:
                    break
                _, data = self._request_json(client, "GET", next_href)
                rows = data.get("data", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    rid = str(row.get("id") or "").strip()
                    if not rid or rid in seen_ids:
                        continue
                    seen_ids.add(rid)
                    svc = str(row.get("serviceName") or "").strip()
                    state = str(row.get("state") or "").strip()
                    usable = (svc.lower() == want_service) and (state.lower() == "nonrenewableactive")
                    rentals.append(
                        ActiveRental(
                            reservation_id=rid,
                            number=str(row.get("number") or "").strip(),
                            service_name=svc,
                            state=state,
                            created_at=str(row.get("createdAt") or ""),
                            ends_at=str(row.get("endsAt") or row.get("expiresAt") or ""),
                            is_usable=usable,
                        )
                    )
                next_href = None
                if isinstance(data, dict) and data.get("hasNext"):
                    links = data.get("links") if isinstance(data.get("links"), dict) else {}
                    nxt = links.get("next") if isinstance(links, dict) else None
                    if isinstance(nxt, dict) and nxt.get("href"):
                        next_href = str(nxt["href"])
        return rentals

    def list_active_googlesend_rentals(self) -> list[ActiveRental]:
        """只返回当前处于活跃状态、可直接发送 Google 短信的 `googlesend` 号码。"""
        return [r for r in self.list_rentals() if r.is_usable]

    def create_googlesend_1day_rental(self, *, idempotency_key: Optional[str] = None) -> ActiveRental:
        """按固定安全规格新租 1 张 1 天不可续费 `googlesend` 美卡（$2.00，禁用自动续费/候补/付费区号）。"""
        payload = {
            "allowBackOrderReservations": False,
            "duration": self.config.duration,
            "isRenewable": False,
            "numberType": "mobile",
            "serviceName": self.config.service_name,
            "capability": "sms",
        }
        resolved_idem = str(idempotency_key or "").strip() or uuid.uuid4().hex
        extra_headers = {"Idempotency-Key": resolved_idem}

        with self._new_client() as client:
            try:
                resp, data = self._request_json(
                    client,
                    "POST",
                    "/api/pub/v2/reservations/rental",
                    json_body=payload,
                    extra_headers=extra_headers,
                )
            except TextVerifiedError as exc:
                low_msg = str(exc.message or "").lower()
                if "out of stock" in low_msg or "unavailable" in low_msg:
                    raise TextVerifiedError(
                        "out_of_stock",
                        f"TextVerified 上游当前「Google (Send)」1 天美卡暂无可用现货（未扣款，{exc.message}）；请稍等几分钟等库存恢复后重试。",
                        status_code=exc.status_code,
                    ) from exc
                raise
            sale_href = ""
            if isinstance(data, dict):
                sale_href = str(data.get("href") or "")
            if not sale_href:
                sale_href = str(resp.headers.get("location") or resp.headers.get("Location") or "")
            if not sale_href:
                raise TextVerifiedError("sale_failed", "创建租用请求未返回订单跟踪地址（href/Location）。")

            deadline = time.monotonic() + _SALE_POLL_TIMEOUT_SEC
            sale_data: dict[str, Any] = {}
            while time.monotonic() < deadline:
                _, polled = self._request_json(client, "GET", sale_href)
                sale_data = polled if isinstance(polled, dict) else {}
                state = str(sale_data.get("state") or "").lower()
                if state == "succeeded":
                    break
                if state == "failed":
                    raise TextVerifiedError("sale_failed", "购买 1 天 Google (Send) 号码失败，请检查余额或实时库存。")
                self._sleep(1.0)
            else:
                raise TextVerifiedError("sale_timeout", "等待 TextVerified 分配租用号码超时。")

            reservations = sale_data.get("reservations") or []
            if not isinstance(reservations, list) or not reservations:
                raise TextVerifiedError("sale_failed", "租用订单已完成但未返回有效号码 ID。")
            first = reservations[0] if isinstance(reservations[0], dict) else {}
            rid = str(first.get("id") or "").strip()
            if not rid:
                raise TextVerifiedError("sale_failed", "租用订单返回的号码记录缺少 id。")

            number = str(first.get("number") or "").strip()
            state_str = str(first.get("state") or "nonrenewableActive")
            ends_at = str(first.get("endsAt") or first.get("expiresAt") or "")
            if not number:
                _, detail = self._request_json(client, "GET", f"/api/pub/v2/reservations/rental/nonrenewable/{rid}")
                if isinstance(detail, dict):
                    number = str(detail.get("number") or "").strip()
                    state_str = str(detail.get("state") or state_str)
                    ends_at = str(detail.get("endsAt") or detail.get("expiresAt") or ends_at)

            return ActiveRental(
                reservation_id=rid,
                number=number,
                service_name=self.config.service_name,
                state=state_str,
                created_at=str(sale_data.get("createdAt") or ""),
                ends_at=ends_at,
                is_usable=True,
            )

    def _send_via_reservation(self, reservation_id: str, send_to: str, body: str) -> None:
        payload = {
            "reservationId": reservation_id,
            "sendTo": send_to,
            "content": body,
        }
        with self._new_client() as client:
            self._request_json(client, "POST", "/api/pub/v2/sms/send", json_body=payload)

    def _record_sms_audit(
        self,
        *,
        started_at: str,
        duration_sec: float,
        recipient: str,
        auto_rent: bool,
        exclude_reservation_ids: Optional[Sequence[str]],
        result: Optional[SmsDispatchResult],
        error: Optional[TextVerifiedError],
    ) -> None:
        target_path = self._explicit_audit_log_path or DEFAULT_SMS_AUDIT_LOG_PATH
        respect_env = self._explicit_audit_log_path is None
        attempts_src = result.attempts if result is not None else (error.attempts if error is not None else ())
        record = {
            "ts": started_at,
            "duration_sec": round(max(0.0, duration_sec), 2),
            "ok": result is not None and error is None,
            "recipient_raw": str(recipient or "").strip(),
            "send_to": result.send_to if result is not None else "",
            "target_kind": result.target_kind if result is not None else classify_sms_target(recipient).kind,
            "sender_number": result.sender_number if result is not None else "",
            "reservation_id": result.reservation_id if result is not None else "",
            "rented_new": bool(result.rented_new) if result is not None else any(a.rented_new for a in attempts_src),
            "rent_reason": result.rent_reason if result is not None else "",
            "auto_rent": bool(auto_rent),
            "exclude_cards": [str(x) for x in (exclude_reservation_ids or ()) if str(x or "").strip()],
            "error_code": error.code if error is not None else "",
            "error_message": error.message if error is not None else "",
            "http_status": error.status_code if error is not None else 200,
            "attempts": [
                {
                    "reservation_id": a.reservation_id,
                    "number": a.number,
                    "ok": a.ok,
                    "rented_new": a.rented_new,
                    "error_code": a.error_code,
                    "detail": a.detail,
                }
                for a in attempts_src
            ],
        }
        append_jsonl_record(target_path, record, respect_disable_env=respect_env)

    def send_sms(
        self,
        recipient: str,
        body: str,
        *,
        reservation_id: Optional[str] = None,
        exclude_reservation_ids: Optional[Sequence[str]] = None,
        auto_rent: bool = False,
        force_rent_new: bool = False,
        idempotency_key: Optional[str] = None,
    ) -> SmsDispatchResult:
        """拿着 `(目标号码, 短信正文)` 发送验证短信（严格遵守确定性买卡原则，并自动落盘发信/租卡流水）。"""
        started_at = datetime.now(tz=_TZ_CN).isoformat(timespec="seconds")
        t0 = time.monotonic()
        res: Optional[SmsDispatchResult] = None
        err: Optional[TextVerifiedError] = None
        try:
            res = self._send_sms_core(
                recipient,
                body,
                reservation_id=reservation_id,
                exclude_reservation_ids=exclude_reservation_ids,
                auto_rent=auto_rent,
                force_rent_new=force_rent_new,
                idempotency_key=idempotency_key,
            )
            return res
        except TextVerifiedError as exc:
            err = exc
            raise
        finally:
            self._record_sms_audit(
                started_at=started_at,
                duration_sec=time.monotonic() - t0,
                recipient=recipient,
                auto_rent=bool(auto_rent or force_rent_new),
                exclude_reservation_ids=exclude_reservation_ids,
                result=res,
                error=err,
            )

    def _send_sms_core(
        self,
        recipient: str,
        body: str,
        *,
        reservation_id: Optional[str] = None,
        exclude_reservation_ids: Optional[Sequence[str]] = None,
        auto_rent: bool = False,
        force_rent_new: bool = False,
        idempotency_key: Optional[str] = None,
    ) -> SmsDispatchResult:
        send_to, target, target_warning = _prepare_send_to(recipient)
        clean_body = str(body or "").strip()
        if not clean_body:
            raise TextVerifiedError("invalid_body", "短信正文不能为空。")

        self._require_configured()

        # 显式指定单卡（支持 reservation_id 或纯数字手机号如 "6825515688"）：只走该卡，绝不换卡也不买卡
        explicit_id = str(reservation_id or "").strip()
        if explicit_id:
            target_res_id = explicit_id
            target_num = ""
            is_phone_query = (not any(ch.isalpha() for ch in explicit_id)) and len(_DIGITS_RE.sub("", explicit_id)) >= 7
            if is_phone_query:
                pin_tokens = _normalize_exclude_tokens([explicit_id])
                matched = next(
                    (c for c in self.list_active_googlesend_rentals() if _card_is_excluded(c, pin_tokens)),
                    None,
                )
                if matched is None:
                    raise TextVerifiedError(
                        "no_active_rental",
                        f"未找到指定的活跃号码 {explicit_id}（已锁定单卡，不换卡也不买新卡）。",
                    )
                target_res_id = matched.reservation_id
                target_num = matched.number
            try:
                self._send_via_reservation(target_res_id, send_to, clean_body)
            except TextVerifiedError as exc:
                if exc.code in ("api_error", "rate_limited"):
                    mapped = _classify_send_http_error(exc.status_code, exc.message)
                    raise TextVerifiedError(
                        mapped,
                        f"指定卡片 {target_num or target_res_id} 发送失败（{mapped}）：{exc.message}",
                        status_code=exc.status_code,
                        attempts=(CardAttempt(target_res_id, target_num, False, error_code=mapped, detail=exc.message),),
                    ) from exc
                raise
            return SmsDispatchResult(
                reservation_id=target_res_id,
                sender_number=target_num,
                send_to=send_to,
                recipient_raw=recipient,
                body=clean_body,
                target_kind=target.kind,
                rented_new=False,
                target_warning=target_warning,
                attempts=(CardAttempt(reservation_id=target_res_id, number=target_num, ok=True),),
            )

        # 逐张尝试当前未排除的活跃卡；若调用方显式要求 force_rent_new=True，则跳过已有卡直接进入新租卡安全闸门
        attempts: list[CardAttempt] = []
        candidate_cards: list[ActiveRental] = []
        excluded_count = 0
        if not force_rent_new:
            exclude_tokens = _normalize_exclude_tokens(exclude_reservation_ids)
            all_active = self.list_active_googlesend_rentals()
            candidate_cards = [c for c in all_active if not _card_is_excluded(c, exclude_tokens)]
            excluded_count = len(all_active) - len(candidate_cards)

            for card in candidate_cards:
                try:
                    self._send_via_reservation(card.reservation_id, send_to, clean_body)
                    attempts.append(CardAttempt(reservation_id=card.reservation_id, number=card.number, ok=True))
                    return SmsDispatchResult(
                        reservation_id=card.reservation_id,
                        sender_number=card.number,
                        send_to=send_to,
                        recipient_raw=recipient,
                        body=clean_body,
                        target_kind=target.kind,
                        rented_new=False,
                        target_warning=target_warning,
                        attempts=tuple(attempts),
                    )
                except TextVerifiedError as exc:
                    # 全局故障立即止损，不继续尝试也不买卡
                    if exc.code in ("auth_failed", "insufficient_balance", "network_error", "not_configured"):
                        attempts.append(
                            CardAttempt(card.reservation_id, card.number, False, error_code=exc.code, detail=exc.message)
                        )
                        raise TextVerifiedError(
                            exc.code,
                            exc.message,
                            status_code=exc.status_code,
                            attempts=tuple(attempts),
                        ) from exc

                    err_kind = _classify_send_http_error(exc.status_code, exc.message)
                    attempts.append(
                        CardAttempt(card.reservation_id, card.number, False, error_code=err_kind, detail=exc.message)
                    )
                    # 目标号码本身被平台拒收 -> 换再多卡/买新卡都没用，立即止损
                    if err_kind == "target_rejected":
                        raise TextVerifiedError(
                            "target_rejected",
                            f"平台明确拒收目标号码 {recipient}（并非卡片问题，已停止换卡和买卡）：{exc.message}",
                            status_code=exc.status_code,
                            attempts=tuple(attempts),
                        ) from exc

        # 走到这里：所有候选活跃卡都发不出（或调用方显式指定直接买新卡）
        if not auto_rent and not force_rent_new:
            if not candidate_cards:
                extra = f"（另有 {excluded_count} 张活跃卡被主动排除）" if excluded_count > 0 else ""
                raise TextVerifiedError(
                    "no_active_rental",
                    f"当前没有可用的 Google (Send) 活跃卡{extra}。未开启自动租卡，请人工购卡或开启 auto_rent=True。",
                )
            summary = "；".join(
                f"{a.number or a.reservation_id}[{a.error_code}]: {a.detail}" for a in attempts
            )
            has_uncertain = any(a.error_code != "card_unavailable" for a in attempts)
            raise TextVerifiedError(
                "uncertain_send_error" if has_uncertain else "all_cards_failed",
                f"当前 {len(candidate_cards)} 张活跃卡均发送失败（未开启自动买卡）：{summary}",
                attempts=tuple(attempts),
            )

        # ==================== 确定性自动买卡三道闸门 ====================
        # 闸门 1：目标号码必须确证属美区可发范围，否则绝不花 $2.00 赌未知号码
        if not target.textverified_compatible:
            raise TextVerifiedError(
                "uncertain_auto_rent",
                f"【暂停自动买卡·需人工确认】目标号码 {recipient} 不在已确证的美区可发格式中（{target.hint}），"
                "不确定花 $2.00 买新美卡能否发出，已暂停购买，请人工核查代理节点或目标号码。",
                attempts=tuple(attempts),
            )

        # 闸门 2：若尝试过已有卡，必须每一张都确凿属于 card_unavailable（卡限额/卡失效）；
        # 只要有任何一张是 5xx 或原因不明报错，一律暂停询问人工，绝不盲目买卡！
        uncertain_attempts = [a for a in attempts if a.error_code != "card_unavailable"]
        if uncertain_attempts:
            detail_str = "；".join(
                f"{a.number or a.reservation_id}: {a.detail}" for a in uncertain_attempts
            )
            raise TextVerifiedError(
                "uncertain_auto_rent",
                "【暂停自动买卡·原因不明确】已有活跃卡报错无法确证是卡片本身失效（可能是平台临时故障或参数异常），"
                f"为防止误花 $2.00 买卡已暂停，请人工核查后决定：{detail_str}",
                attempts=tuple(attempts),
            )

        # 闸门 3：查余额，明确区分“没钱了”
        acct = self.get_account_info()
        if acct.balance < DEFAULT_ONE_DAY_RENTAL_PRICE:
            raise TextVerifiedError(
                "insufficient_balance",
                f"账户余额不足（当前 ${acct.balance:.2f}，租用 1 天卡需要 ${DEFAULT_ONE_DAY_RENTAL_PRICE:.2f}），请先充值。",
                attempts=tuple(attempts),
            )

        if force_rent_new:
            rent_reason = "调用方显式指定直接新租卡（force_rent_new=True）"
        elif not candidate_cards:
            rent_reason = (
                f"已有 {excluded_count} 张活跃卡均被人工排除，当前无可用活跃卡"
                if excluded_count > 0
                else "当前账号无可用活跃卡（0 张）"
            )
        else:
            rent_reason = f"已有 {len(candidate_cards)} 张活跃卡均确证不可用/已限额"

        new_card = self.create_googlesend_1day_rental(idempotency_key=idempotency_key)
        try:
            self._send_via_reservation(new_card.reservation_id, send_to, clean_body)
        except TextVerifiedError as exc:
            err_kind = (
                exc.code
                if exc.code in ("auth_failed", "insufficient_balance", "network_error", "not_configured")
                else _classify_send_http_error(exc.status_code, exc.message)
            )
            attempts.append(
                CardAttempt(
                    reservation_id=new_card.reservation_id,
                    number=new_card.number,
                    ok=False,
                    rented_new=True,
                    error_code=err_kind,
                    detail=exc.message,
                )
            )
            raise TextVerifiedError(
                err_kind,
                f"已按确切理由（{rent_reason}）新租号码 {new_card.number or new_card.reservation_id}，但发送失败（{err_kind}）：{exc.message}",
                status_code=exc.status_code,
                attempts=tuple(attempts),
            ) from exc

        attempts.append(
            CardAttempt(
                reservation_id=new_card.reservation_id,
                number=new_card.number,
                ok=True,
                rented_new=True,
            )
        )
        return SmsDispatchResult(
            reservation_id=new_card.reservation_id,
            sender_number=new_card.number,
            send_to=send_to,
            recipient_raw=recipient,
            body=clean_body,
            target_kind=target.kind,
            rented_new=True,
            rent_reason=rent_reason,
            target_warning=target_warning,
            attempts=tuple(attempts),
        )


def send_google_sms(
    recipient: str,
    body: str,
    *,
    reservation_id: Optional[str] = None,
    auto_rent: bool = True,
    force_rent_new: bool = False,
    exclude_reservation_ids: Optional[Sequence[str]] = None,
    proxy: Optional[str] = None,
) -> SmsDispatchResult:
    """一行直接调用入口：传入 `(目标号码, 短信正文)`，支持锁定单卡或自动逐卡尝试发送。"""
    cfg = load_textverified_config(proxy=proxy)
    return TextVerifiedSender(cfg).send_sms(
        recipient,
        body,
        reservation_id=reservation_id,
        auto_rent=auto_rent,
        force_rent_new=force_rent_new,
        exclude_reservation_ids=exclude_reservation_ids,
    )


# ==================== 直接改下面参数后运行 ====================
MODE = "status"         # "status"=零花费查余额与已买/可用号码；"send"=按下方号码与正文发短信
TARGET_NUMBER = ""      # 例如 "244444" 或 "+16505550199"
SMS_BODY = ""           # 例如 "原样发送此消息。(XXXXXXXXXXXX)"
AUTO_RENT = True        # True=仅在确凿无可用卡或全部已有卡确证失效时自动花 $2.00 租新卡；有疑问会自动暂停
FORCE_RENT_NEW = False  # True=跳过所有已有活跃卡，直接新租 1 张 $2.00 新卡发信（用完记得改回 False）
EXCLUDE_CARDS: list[str] = []  # 若某张卡短信发得出但被 Google 悄悄拉黑，把卡号或 ID 放这里即可自动跳过
# ===============================================================


def _main() -> int:
    cfg = load_textverified_config()
    if not cfg.is_configured:
        print("[未配置] 请检查 tools/google_qr_sms/config.local.json。")
        return 1

    sender = TextVerifiedSender(cfg)
    if MODE == "status":
        try:
            info = sender.get_account_info()
            all_rentals = sender.list_rentals()
        except TextVerifiedError as exc:
            print(f"[查询失败:{exc.code}] {exc.message}")
            return 1

        usable = [r for r in all_rentals if r.is_usable]
        print(f"账号邮箱: {info.username} | 当前余额: ${info.balance:.2f} | 代理: {cfg.proxy or '直连'}")
        print(f"已买租用记录: 共 {len(all_rentals)} 条 | 当前可用 Google (Send) 卡: {len(usable)} 张")
        for idx, r in enumerate(all_rentals, 1):
            flag = "✅可用" if r.is_usable else "已失效/非发信"
            end_part = f" | 到期={r.ends_at}" if r.ends_at else ""
            print(
                f"  {idx}. [{flag}] 号码={r.number or '-'} | 服务={r.service_name} "
                f"| 状态={r.state} | id={r.reservation_id}{end_part}"
            )
        return 0

    if MODE == "send":
        try:
            res = sender.send_sms(
                TARGET_NUMBER,
                SMS_BODY,
                auto_rent=AUTO_RENT,
                force_rent_new=FORCE_RENT_NEW,
                exclude_reservation_ids=EXCLUDE_CARDS,
            )
        except TextVerifiedError as exc:
            print(f"[发信未完成:{exc.code}] {exc.message}")
            if exc.attempts:
                for idx, a in enumerate(exc.attempts, 1):
                    tag = "新租" if a.rented_new else "已有"
                    print(f"  尝试 {idx} ({tag} {a.number or a.reservation_id}): 失败[{a.error_code}] - {a.detail}")
            return 1

        if res.target_warning:
            print(f"[提示] {res.target_warning}")
        rent_part = f" | 租卡依据={res.rent_reason}" if res.rent_reason else ""
        print(
            f"[发信成功] 使用号码={res.sender_number or res.reservation_id} "
            f"| 目标={res.send_to} | 是否新租卡={res.rented_new}{rent_part} | 累计尝试={len(res.attempts)} 张卡"
        )
        for idx, a in enumerate(res.attempts, 1):
            tag = "新租" if a.rented_new else "已有"
            status_str = "成功" if a.ok else f"跳过[{a.error_code}]({a.detail})"
            print(f"  尝试 {idx} ({tag} {a.number or a.reservation_id}): {status_str}")
        return 0

    print(f"[配置错误] 不支持的 MODE={MODE!r}（可选 'status' 或 'send'）。")
    return 1


if __name__ == "__main__":
    raise SystemExit(_main())
