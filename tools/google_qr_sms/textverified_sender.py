"""Minimal, decoupled TextVerified API v2 outbound SMS client.

Single responsibility: authenticate with TextVerified API v2, reuse or explicitly rent
a 1-day non-renewable ``googlesend`` US physical SIM rental, and send an outbound SMS
via ``POST /api/pub/v2/sms/send``.

No dependency on Google login, SQLite key stores, or web frameworks.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable, Optional

import httpx

from .parser import SmsTargetClassification, classify_sms_target

TEXTVERIFIED_BASE_URL = "https://www.textverified.com"
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "config.local.json"
DEFAULT_SERVICE_NAME = "googlesend"
DEFAULT_DURATION = "oneDay"
# Refresh Bearer token 60 seconds before expiry to avoid mid-request 401 failures.
_TOKEN_REFRESH_MARGIN_SEC = 60.0
# Maximum seconds to wait for a newly purchased rental sale to settle from created/processing -> succeeded.
_SALE_POLL_TIMEOUT_SEC = 30.0


class TextVerifiedError(RuntimeError):
    """Explicit Fail-Closed error raised by TextVerifiedSender."""

    def __init__(self, code: str, message: str, *, status_code: int = 0) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = int(status_code)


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
    reservation_id: str
    number: str
    service_name: str
    state: str
    created_at: str = ""


@dataclass(frozen=True)
class SmsDispatchResult:
    reservation_id: str
    sender_number: str
    send_to: str
    recipient_raw: str
    body: str
    target_kind: str
    rented_new: bool


def load_textverified_config(
    *,
    api_key: Optional[str] = None,
    api_username: Optional[str] = None,
    proxy: Optional[str] = None,
    config_path: Path = DEFAULT_CONFIG_PATH,
) -> TextVerifiedConfig:
    """Load TextVerified credentials cleanly: explicit args > env vars > local gitignored JSON."""
    file_data: dict[str, Any] = {}
    cfg_file = Path(config_path)
    if cfg_file.is_file():
        try:
            loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                file_data = loaded.get("textverified", loaded) if isinstance(loaded.get("textverified"), dict) else loaded
        except (OSError, json.JSONDecodeError):
            file_data = {}

    resolved_key = str(
        api_key
        or os.getenv("TEXTVERIFIED_API_KEY", "")
        or file_data.get("api_key", "")
    ).strip()
    resolved_user = str(
        api_username
        or os.getenv("TEXTVERIFIED_API_USERNAME", "")
        or file_data.get("api_username", "")
    ).strip()
    resolved_base = str(
        os.getenv("TEXTVERIFIED_BASE_URL", "")
        or file_data.get("base_url", "")
        or TEXTVERIFIED_BASE_URL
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


class TextVerifiedSender:
    """Thread-safe minimal client for TextVerified API v2 ``googlesend`` 1-day rentals + SMS send."""

    def __init__(
        self,
        config: Optional[TextVerifiedConfig] = None,
        *,
        timeout: float = 20.0,
        transport: Optional[httpx.BaseTransport] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config or load_textverified_config()
        self.timeout = max(5.0, float(timeout))
        self._transport = transport
        self._sleep = sleep_fn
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
                "TextVerified API 尚未配置：请在 tools/google_qr_sms/config.local.json 或环境变量 "
                "TEXTVERIFIED_API_KEY / TEXTVERIFIED_API_USERNAME 中填入凭据。",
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
            try:
                resp = client.post(
                    url,
                    headers={
                        "X-API-KEY": self.config.api_key,
                        "X-API-USERNAME": self.config.api_username,
                    },
                )
            except httpx.HTTPError as exc:
                raise TextVerifiedError("network_error", f"连接 TextVerified 鉴权接口失败：{exc}") from exc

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
        for attempt in range(2):
            token = self._ensure_bearer(client, force=(attempt == 1))
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            if extra_headers:
                headers.update(extra_headers)
            try:
                resp = client.request(method, url, headers=headers, json=json_body)
            except httpx.HTTPError as exc:
                raise TextVerifiedError("network_error", f"调用 TextVerified 接口网络异常：{exc}") from exc

            if resp.status_code == 401 and attempt == 0:
                continue
            if resp.status_code >= 400:
                code = "rate_limited" if resp.status_code == 429 else "api_error"
                raise TextVerifiedError(
                    code,
                    f"TextVerified 接口报错（HTTP {resp.status_code}）：{_extract_error_detail(resp)}",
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
        """Fetch account username and current credit balance."""
        with self._new_client() as client:
            _, data = self._request_json(client, "GET", "/api/pub/v2/account/me")
        if not isinstance(data, dict):
            raise TextVerifiedError("api_error", "账户接口返回格式异常。")
        return AccountInfo(
            username=str(data.get("username") or self.config.api_username),
            balance=float(data.get("currentBalance") or 0.0),
        )

    def list_active_googlesend_rentals(self) -> list[ActiveRental]:
        """List currently active non-renewable ``googlesend`` rentals for reuse."""
        with self._new_client() as client:
            _, data = self._request_json(client, "GET", "/api/pub/v2/reservations/rental/nonrenewable")
        rows = data.get("data", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        active: list[ActiveRental] = []
        want_service = self.config.service_name.lower()
        for row in rows:
            if not isinstance(row, dict):
                continue
            svc = str(row.get("serviceName") or "").strip().lower()
            state = str(row.get("state") or "").strip()
            if svc != want_service:
                continue
            if state.lower() != "nonrenewableactive":
                continue
            rid = str(row.get("id") or "").strip()
            if not rid:
                continue
            active.append(
                ActiveRental(
                    reservation_id=rid,
                    number=str(row.get("number") or "").strip(),
                    service_name=str(row.get("serviceName") or self.config.service_name),
                    state=state,
                    created_at=str(row.get("createdAt") or ""),
                )
            )
        return active

    def create_googlesend_1day_rental(self, *, idempotency_key: Optional[str] = None) -> ActiveRental:
        """Purchase ONE non-renewable 1-day ``googlesend`` US mobile SMS rental ($2.00).

        Explicitly disables auto-renewal, backorders, and paid custom area codes.
        """
        payload = {
            "allowBackOrderReservations": False,
            "duration": self.config.duration,
            "isRenewable": False,
            "numberType": "mobile",
            "serviceName": self.config.service_name,
            "capability": "sms",
        }
        extra_headers = {"Idempotency-Key": idempotency_key} if idempotency_key else None

        with self._new_client() as client:
            resp, data = self._request_json(
                client,
                "POST",
                "/api/pub/v2/reservations/rental",
                json_body=payload,
                extra_headers=extra_headers,
            )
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
            if not number:
                # Follow rental detail endpoint to retrieve the assigned phone number.
                _, detail = self._request_json(client, "GET", f"/api/pub/v2/reservations/rental/nonrenewable/{rid}")
                if isinstance(detail, dict):
                    number = str(detail.get("number") or "").strip()
                    state_str = str(detail.get("state") or state_str)

            return ActiveRental(
                reservation_id=rid,
                number=number,
                service_name=self.config.service_name,
                state=state_str,
                created_at=str(sale_data.get("createdAt") or ""),
            )

    def send_sms(
        self,
        recipient: str,
        body: str,
        *,
        reservation_id: Optional[str] = None,
        auto_rent: bool = False,
        idempotency_key: Optional[str] = None,
    ) -> SmsDispatchResult:
        """Send an outbound verification SMS via TextVerified API v2.

        Fail-Closed protections:
        1. Validates ``recipient`` against US Google shortcodes / 10-digit US numbers BEFORE
           making any API call or spending money.
        2. Reuses an existing active ``googlesend`` rental when available.
        3. Never purchases a new $2.00 rental unless ``auto_rent=True`` is explicitly passed.
        """
        target: SmsTargetClassification = classify_sms_target(recipient)
        if not target.textverified_compatible:
            raise TextVerifiedError("incompatible_target", target.hint)

        clean_body = str(body or "").strip()
        if not clean_body:
            raise TextVerifiedError("invalid_body", "短信正文不能为空。")

        self._require_configured()

        chosen_id = str(reservation_id or "").strip()
        sender_number = ""
        rented_new = False

        if not chosen_id:
            active = self.list_active_googlesend_rentals()
            if active:
                chosen_id = active[0].reservation_id
                sender_number = active[0].number
            elif auto_rent:
                rental = self.create_googlesend_1day_rental(idempotency_key=idempotency_key)
                chosen_id = rental.reservation_id
                sender_number = rental.number
                rented_new = True
            else:
                raise TextVerifiedError(
                    "no_active_rental",
                    "当前账号没有活跃的 Google (Send) 租用号码。请先在 TextVerified 购买 1 天卡，或显式开启 auto_rent=True 自动租用。",
                )

        send_payload = {
            "reservationId": chosen_id,
            "sendTo": target.send_to,
            "content": clean_body,
        }
        with self._new_client() as client:
            self._request_json(client, "POST", "/api/pub/v2/sms/send", json_body=send_payload)

        return SmsDispatchResult(
            reservation_id=chosen_id,
            sender_number=sender_number,
            send_to=target.send_to,
            recipient_raw=recipient,
            body=clean_body,
            target_kind=target.kind,
            rented_new=rented_new,
        )
