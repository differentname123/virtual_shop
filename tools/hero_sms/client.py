"""Hero-SMS 官方 HTTP API 边界客户端。

单一职责：封装 Hero-SMS 外部协议（SMS-Activate 兼容接口 + REST API v1），
把原始响应统一转成干净的 Python 数据结构，不碰任何卡密、数据库或业务规则。
"""

from __future__ import annotations

import json
import logging
import re
import threading
from dataclasses import dataclass
from typing import Any, Sequence

import httpx

logger = logging.getLogger("hero_sms.client")

DEFAULT_PRIMARY_BASE_URL = "https://hero-sms.com"
# 2026-12-23 与 2026-12-31 两次实证：hero-sms.com 遭注册商 clientHold 暂停解析时，
# 官方 Telegram (@herosms_tg / @herosms_ru) 均明确切往同套 Cloudflare/后台的官方备用域名 hero-sms.io。
OFFICIAL_HERO_SMS_BASE_URLS: tuple[str, ...] = (
    "https://hero-sms.com",
    "https://hero-sms.io",
)

_NON_DIGIT_RE = re.compile(r"\D+")
_TRANSIENT_CODES = frozenset({"RATE_LIMIT", "SERVER_ERROR", "ERROR_SQL", "NETWORK_ERROR", "TIMEOUT", "HTTP_5XX"})


def resolve_hero_sms_base_urls(
    base_url: str,
    fallback_base_urls: Sequence[str] | None = None,
) -> tuple[str, ...]:
    """生成去重后的候选域名顺序：未显式指定备用域名时，仅对官方主/备域名自动启用互备（Fail-Closed）。"""
    primary = str(base_url or DEFAULT_PRIMARY_BASE_URL).strip().rstrip("/") or DEFAULT_PRIMARY_BASE_URL
    out: list[str] = [primary]

    if fallback_base_urls is None:
        if primary in OFFICIAL_HERO_SMS_BASE_URLS:
            extras: Sequence[str] = [u for u in OFFICIAL_HERO_SMS_BASE_URLS if u != primary]
        else:
            extras = ()
    else:
        extras = fallback_base_urls

    for raw in extras:
        clean = str(raw or "").strip().rstrip("/")
        if clean and clean not in out:
            out.append(clean)
    return tuple(out)


class HeroSmsError(Exception):
    """Hero-SMS 上游协议异常。"""

    def __init__(self, code: str, message: str, *, status_code: int = 0, transient: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.transient = transient


@dataclass(frozen=True)
class Activation:
    """申请号码成功后返回的核心信息。"""

    activation_id: str
    service: str
    country_id: int
    operator: str
    phone_full: str
    dial_code: str
    phone_local: str
    cost_usd: float


@dataclass(frozen=True)
class StatusResult:
    """查码结果：state 仅为 waiting / received / cancelled 三选一。"""

    state: str
    code: str = ""
    text: str = ""


@dataclass(frozen=True)
class CountryInfo:
    """Hero-SMS 国家元数据。"""

    country_id: int
    eng: str
    chn: str
    rus: str
    visible: bool
    retry: bool
    rent: bool


def split_phone_number(
    phone_number: str,
    country_phone_code: int | str | None = None,
) -> tuple[str, str, str]:
    """将完整国际号码拆分为 (纯数字全号, 带+号区号, 不含区号的本地号码)。"""
    full = _NON_DIGIT_RE.sub("", str(phone_number or ""))
    cc = _NON_DIGIT_RE.sub("", str(country_phone_code or ""))
    if cc and full.startswith(cc) and len(full) > len(cc):
        return full, f"+{cc}", full[len(cc) :]
    if cc:
        return full, f"+{cc}", full
    return full, "", full


def _parse_json(text: str) -> Any:
    s = text.strip()
    if not s or s[0] not in "{[":
        return None
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return None


def _parse_error(resp: httpx.Response) -> HeroSmsError:
    status = resp.status_code
    body = resp.text.strip()
    payload = _parse_json(body)

    code = ""
    message = body or f"HTTP {status}"
    if isinstance(payload, dict):
        code = str(payload.get("title") or payload.get("error") or payload.get("code") or "").strip()
        details = str(payload.get("details") or payload.get("message") or "").strip()
        message = f"{code}: {details}" if (code and details) else (details or code or message)
    elif body:
        code = body.partition(":")[0].strip()

    if not code:
        code = "RATE_LIMIT" if status == 429 else ("HTTP_5XX" if status >= 500 else f"HTTP_{status}")

    transient = status == 429 or status >= 500 or code in _TRANSIENT_CODES
    return HeroSmsError(code, message, status_code=status, transient=transient)


class HeroSmsClient:
    """Hero-SMS 官方协议同步客户端。"""

    def __init__(
        self,
        api_key: str = "",
        base_url: str = DEFAULT_PRIMARY_BASE_URL,
        *,
        fallback_base_urls: Sequence[str] | None = None,
        proxy: str = "",
        timeout_sec: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_key = api_key.strip()
        self._base_urls: tuple[str, ...] = resolve_hero_sms_base_urls(base_url, fallback_base_urls)
        self._url_lock = threading.Lock()
        self._active_idx = 0
        self.base_url = self._base_urls[0]
        kwargs: dict[str, Any] = {
            "timeout": timeout_sec,
            "headers": {"Accept": "application/json, text/plain;q=0.9"},
        }
        if proxy:
            kwargs["proxy"] = proxy
        if transport is not None:
            kwargs["transport"] = transport
        self._client = httpx.Client(**kwargs)

    @property
    def base_urls(self) -> tuple[str, ...]:
        return self._base_urls

    @property
    def active_base_url(self) -> str:
        with self._url_lock:
            return self._base_urls[self._active_idx]

    def __enter__(self) -> HeroSmsClient:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def _require_key(self) -> str:
        if not self.api_key:
            raise HeroSmsError("NO_KEY", "未配置 Hero-SMS API Key")
        return self.api_key

    def _get(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        idempotent: bool = True,
    ) -> httpx.Response:
        """发送 GET 请求并在域名不可达时自动切换官方备用域名（有状态买号严禁在已发包超时后重试，防重复扣费）。"""
        with self._url_lock:
            start_idx = self._active_idx
        total = len(self._base_urls)
        order = [(start_idx + offset) % total for offset in range(total)]

        last_err: HeroSmsError | None = None
        last_resp: httpx.Response | None = None

        for pos, idx in enumerate(order):
            url = self._base_urls[idx]
            has_next = pos + 1 < total
            try:
                resp = self._client.get(f"{url}{path}", params=params, headers=headers)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                # 建连/DNS 阶段即失败，请求尚未送达远端，无论读写均绝对无重复扣费风险，可安全切备用域名
                err_code = "TIMEOUT" if isinstance(exc, httpx.ConnectTimeout) else "NETWORK_ERROR"
                last_err = HeroSmsError(err_code, f"网络异常: {exc}", transient=True)
                if has_next:
                    next_url = self._base_urls[order[pos + 1]]
                    logger.warning("[Hero-SMS] 域名建连失败，自动切换官方备用域名: %s -> %s (%s)", url, next_url, exc)
                    continue
                raise last_err from exc
            except httpx.TimeoutException as exc:
                last_err = HeroSmsError("TIMEOUT", f"请求超时: {exc}", transient=True)
                if idempotent and has_next:
                    next_url = self._base_urls[order[pos + 1]]
                    logger.warning("[Hero-SMS] 只读请求超时，尝试切换官方备用域名: %s -> %s", url, next_url)
                    continue
                raise last_err from exc
            except httpx.HTTPError as exc:
                last_err = HeroSmsError("NETWORK_ERROR", f"网络异常: {exc}", transient=True)
                if idempotent and has_next:
                    next_url = self._base_urls[order[pos + 1]]
                    logger.warning("[Hero-SMS] 只读请求网络异常，尝试切换官方备用域名: %s -> %s (%s)", url, next_url, exc)
                    continue
                raise last_err from exc

            if idempotent and resp.status_code >= 500 and has_next:
                last_resp = resp
                next_url = self._base_urls[order[pos + 1]]
                logger.warning(
                    "[Hero-SMS] 域名返回 HTTP %s，尝试切换官方备用域名: %s -> %s",
                    resp.status_code,
                    url,
                    next_url,
                )
                continue

            if idx != start_idx:
                with self._url_lock:
                    self._active_idx = idx
                    self.base_url = url
                logger.info("[Hero-SMS] 已自动切换并锁定可用官方域名: %s", url)
            return resp

        if last_resp is not None:
            return last_resp
        assert last_err is not None
        raise last_err

    def _stub(
        self,
        action: str,
        params: dict[str, Any] | None = None,
        *,
        auth: bool = True,
        idempotent: bool = True,
    ) -> httpx.Response:
        query: dict[str, Any] = {"action": action}
        if auth:
            query["api_key"] = self._require_key()
        if params:
            for k, v in params.items():
                if v is not None and v != "":
                    query[k] = v
        return self._get("/stubs/handler_api.php", params=query, idempotent=idempotent)

    def _rest(self, path: str, params: dict[str, Any] | None = None) -> Any:
        resp = self._get(path, params=params, headers={"Authorization": f"ApiKey {self._require_key()}"})
        if resp.status_code >= 400:
            raise _parse_error(resp)
        payload = _parse_json(resp.text)
        if payload is None:
            raise HeroSmsError("INVALID_RESPONSE", f"REST 返回非 JSON: {resp.text[:160]}", status_code=resp.status_code)
        return payload

    def get_balance(self) -> float:
        """查询账户美元余额。"""
        resp = self._stub("getBalance")
        if resp.status_code < 400 and resp.text.strip().startswith("ACCESS_BALANCE:"):
            return float(resp.text.strip().split(":", 1)[1].strip())
        raise _parse_error(resp)

    def get_countries(self) -> list[CountryInfo]:
        """获取官方国家列表（公开接口，无需 API Key）。"""
        resp = self._stub("getCountries", auth=False)
        if resp.status_code >= 400:
            raise _parse_error(resp)
        payload = _parse_json(resp.text)
        items = list(payload.values()) if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
        countries = [
            CountryInfo(
                country_id=int(item["id"]),
                eng=str(item.get("eng") or "").strip(),
                chn=str(item.get("chn") or "").strip(),
                rus=str(item.get("rus") or "").strip(),
                visible=bool(item.get("visible", 1)),
                retry=bool(item.get("retry", 0)),
                rent=bool(item.get("rent", 0)),
            )
            for item in items
            if isinstance(item, dict) and "id" in item
        ]
        countries.sort(key=lambda c: c.country_id)
        return countries

    def get_deliverability(
        self,
        service: str = "go",
        *,
        interval: int = 12,
        success_count: str = "medium",
        size: int = 25,
        with_operators: bool = True,
    ) -> Any:
        """查询 REST API v1 实时送达率排行（interval 仅支持 12 或 24，size 范围 1~25）。"""
        return self._rest(
            "/api/v1/stats/deliverability",
            params={
                "services[]": service,
                "interval": int(interval),
                "successCount": success_count,
                "size": max(1, min(25, int(size))),
                "withOperators": "true" if with_operators else "false",
            },
        )

    def get_offers(self, service: str = "go", *, countries: list[int] | None = None) -> Any:
        """查询 REST API v1 实时报价与库存。"""
        params: dict[str, Any] = {"services": service}
        if countries:
            params["countries"] = ",".join(str(c) for c in countries)
        return self._rest("/api/v1/activations/offers/sms", params=params)

    def request_number(
        self,
        service: str,
        country_id: int,
        *,
        operator: str = "",
        max_price: float | None = None,
        fixed_price: bool = False,
    ) -> Activation:
        """申请新手机号（使用返回 JSON 的 getNumberV2）。"""
        params: dict[str, Any] = {"service": service, "country": int(country_id)}
        if operator:
            params["operator"] = operator
        if max_price is not None:
            params["maxPrice"] = f"{float(max_price):.4f}".rstrip("0").rstrip(".")
        if fixed_price:
            params["fixedPrice"] = "true"

        # 付费买号动作仅允许建连/DNS失败时切备用域名，已发包读超时严禁重试（防双扣）
        resp = self._stub("getNumberV2", params=params, idempotent=False)
        if resp.status_code >= 400:
            raise _parse_error(resp)

        text = resp.text.strip()
        if text == "NO_NUMBERS":
            raise HeroSmsError("NO_NUMBERS", "当前线路暂时缺号", status_code=resp.status_code)

        payload = _parse_json(text)
        if not isinstance(payload, dict) or "activationId" not in payload:
            raise _parse_error(resp)

        phone_full, dial_code, phone_local = split_phone_number(
            str(payload.get("phoneNumber") or ""),
            payload.get("countryPhoneCode"),
        )
        return Activation(
            activation_id=str(payload["activationId"]),
            service=str(payload.get("serviceCode") or service),
            country_id=int(payload.get("countryCode") or country_id),
            operator=str(payload.get("activationOperator") or operator),
            phone_full=phone_full,
            dial_code=dial_code,
            phone_local=phone_local,
            cost_usd=float(payload.get("activationCost") or 0.0),
        )

    def get_status(self, activation_id: str) -> StatusResult:
        """权威查码接口：所有终态判断统一以 getStatusV2 为准。"""
        resp = self._stub("getStatusV2", params={"id": str(activation_id)})
        if resp.status_code >= 400:
            raise _parse_error(resp)

        text = resp.text.strip()
        if text == "STATUS_CANCEL":
            return StatusResult(state="cancelled")
        if text in {"STATUS_WAIT_CODE", "STATUS_WAIT_RESEND"} or text.startswith("STATUS_WAIT_RETRY"):
            return StatusResult(state="waiting")
        if text.startswith("STATUS_OK:"):
            code = text.split(":", 1)[1].strip()
            return StatusResult(state="received", code=code, text=code)

        payload = _parse_json(text)
        if isinstance(payload, dict):
            data = payload.get("data")
            if isinstance(data, list) and data:
                data = data[-1]
            if isinstance(data, dict):
                code = str(data.get("code") or "").strip()
                sms_text = str(data.get("text") or "").strip()
                if code or sms_text:
                    return StatusResult(state="received", code=code, text=sms_text)
            return StatusResult(state="waiting")

        raise _parse_error(resp)

    def cancel_activation(self, activation_id: str) -> bool:
        """请求取消并退款（status=8）。

        极简契约：
        - 返回 True：上游已明确返回 ACCESS_CANCEL（确认退款）；
        - 返回 False：上游返回 409 业务拒绝（未满冷却/刚来码/已关闭），交由上层统一查一次 get_status 裁决；
        - 抛 HeroSmsError：网络/限流/5xx 等异常，上层原样保持现状。
        """
        resp = self._stub("setStatus", params={"id": str(activation_id), "status": 8})
        if resp.status_code < 400 and resp.text.strip() == "ACCESS_CANCEL":
            return True
        if resp.status_code == 409:
            return False
        raise _parse_error(resp)

    def complete_activation(self, activation_id: str) -> bool:
        """确认激活完成（status=6）。"""
        resp = self._stub("setStatus", params={"id": str(activation_id), "status": 6})
        if resp.status_code < 400 and resp.text.strip() == "ACCESS_ACTIVATION":
            return True
        if resp.status_code >= 400:
            raise _parse_error(resp)
        return False
