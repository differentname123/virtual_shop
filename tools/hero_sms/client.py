"""Hero-SMS 官方 HTTP API 边界客户端。

单一职责：封装 Hero-SMS 外部协议（SMS-Activate 兼容接口 + REST API v1），
将原始响应与错误统一解析为强类型数据结构。
不包含任何卡密、SQLite、套餐策略或 Web 逻辑。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

import httpx

_NON_DIGIT_RE = re.compile(r"\D+")

# 属于上游瞬态故障的错误码（限流/网关抖动），调用方严禁据此判定号码已取消或永久失效
_TRANSIENT_ERROR_CODES = frozenset(
    {
        "RATE_LIMIT",
        "SERVER_ERROR",
        "ERROR_SQL",
        "NETWORK_ERROR",
        "TIMEOUT",
        "HTTP_5XX",
    }
)


class HeroSmsError(Exception):
    """Hero-SMS 上游协议异常。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 0,
        transient: bool = False,
        info: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.transient = transient
        self.info = info or {}


@dataclass(frozen=True)
class Activation:
    """购买号码（getNumberV2）成功后返回的激活单。"""

    activation_id: str
    service: str
    phone_full: str
    dial_code: str
    phone_local: str
    cost_usd: float
    currency: int
    country_id: int
    operator: str
    can_get_another_sms: bool
    activation_time: str
    activation_end_time: str
    raw: dict[str, Any]


@dataclass(frozen=True)
class StatusResult:
    """轮询短信状态（getStatusV2）结果。

    state 枚举：
    - "waiting":   尚未收到短信
    - "received":  已收到验证码短信
    - "cancelled": 已取消或超时关闭
    """

    state: str
    code: str = ""
    text: str = ""
    phone_from: str = ""
    raw: Any = None


@dataclass(frozen=True)
class CancelResult:
    """取消激活单（setStatus&status=8）结果。

    state 枚举：
    - "cancelled":    已确认取消并退款
    - "early_denied": 未满 120 秒冷却期，暂不可取消
    - "otp_received": 取消瞬间已收到短信（必须抢救并交付给买家）
    - "not_active":   激活单已不在活跃状态（需结合 get_status 复核终态）
    """

    state: str
    code: str = ""
    text: str = ""
    wait_seconds: int = 0
    raw: Any = None


@dataclass(frozen=True)
class CountryInfo:
    """Hero-SMS 国家编码元数据。"""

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
    """将完整国际号码拆分为 (纯数字全号, 带+号区号, 不含区号的本地号码)。

    目的：防止用户在目标网站选完国家区号后粘贴完整号码导致区号重复（如 +1 1416...）。
    """
    full = _NON_DIGIT_RE.sub("", str(phone_number or ""))
    cc = _NON_DIGIT_RE.sub("", str(country_phone_code or ""))
    if cc and full.startswith(cc) and len(full) > len(cc):
        return full, f"+{cc}", full[len(cc) :]
    if cc:
        return full, f"+{cc}", full
    return full, "", full


def _extract_otp_from_payload(data: Any) -> tuple[str, str, str]:
    """从 Hero-SMS 的 OTP 结构中提取 (code, text, phone_from)。"""
    if isinstance(data, list):
        for item in reversed(data):
            code, text, sender = _extract_otp_from_payload(item)
            if code or text:
                return code, text, sender
        return "", "", ""
    if isinstance(data, dict):
        code = str(data.get("code") or "").strip()
        text = str(data.get("text") or "").strip()
        sender = str(data.get("phoneFrom") or data.get("phone_from") or "").strip()
        if code or text:
            return code, text, sender
        # 兼容部分 SMS-Activate v2 响应把内容放在 sms 键下
        nested = data.get("sms")
        if isinstance(nested, (dict, list)):
            return _extract_otp_from_payload(nested)
    return "", "", ""


def _parse_json_or_none(text: str) -> Any:
    stripped = text.strip()
    if not stripped or stripped[0] not in "{[":
        return None
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        return None


def _parse_error(response: httpx.Response) -> HeroSmsError:
    status = response.status_code
    body = response.text.strip()
    payload = _parse_json_or_none(body)

    code = ""
    message = body or f"HTTP {status}"
    info: dict[str, Any] = {}

    if isinstance(payload, dict):
        code = str(payload.get("title") or payload.get("error") or payload.get("code") or "").strip()
        details = str(payload.get("details") or payload.get("message") or "").strip()
        if details:
            message = f"{code}: {details}" if code else details
        elif code:
            message = code
        raw_info = payload.get("info")
        if isinstance(raw_info, dict):
            info = raw_info
    elif body:
        # 兼容传统纯文本错误，如 "WRONG_MAX_PRICE:0.025"、"NO_BALANCE"、"BAD_KEY"
        head, _, tail = body.partition(":")
        code = head.strip()
        if tail.strip():
            info["raw_detail"] = tail.strip()

    if not code:
        code = "RATE_LIMIT" if status == 429 else ("HTTP_5XX" if status >= 500 else f"HTTP_{status}")

    transient = status == 429 or status >= 500 or code in _TRANSIENT_ERROR_CODES
    return HeroSmsError(
        code=code,
        message=message,
        status_code=status,
        transient=transient,
        info=info,
    )


class HeroSmsClient:
    """Hero-SMS 官方协议同步客户端。"""

    def __init__(
        self,
        api_key: str = "",
        base_url: str = "https://hero-sms.com",
        *,
        proxy: str = "",
        timeout_sec: float = 20.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_key = api_key.strip()
        self.base_url = base_url.strip().rstrip("/")
        client_kwargs: dict[str, Any] = {
            "timeout": timeout_sec,
            "headers": {"Accept": "application/json, text/plain;q=0.9"},
        }
        if proxy:
            client_kwargs["proxy"] = proxy
        if transport is not None:
            client_kwargs["transport"] = transport
        self._client = httpx.Client(**client_kwargs)

    def __enter__(self) -> HeroSmsClient:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def _require_key(self) -> str:
        if not self.api_key:
            raise HeroSmsError(
                "NO_KEY",
                "未配置 Hero-SMS API Key（请设置 HERO_SMS_API_KEY 或填写 config.local.json）",
            )
        return self.api_key

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        url = f"{self.base_url}{path}"
        try:
            resp = self._client.request(method, url, params=params, headers=headers)
        except httpx.TimeoutException as exc:
            raise HeroSmsError(
                "TIMEOUT",
                f"Hero-SMS 请求超时: {exc}",
                transient=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise HeroSmsError(
                "NETWORK_ERROR",
                f"Hero-SMS 网络异常: {exc}",
                transient=True,
            ) from exc
        return resp

    def _stub_get(
        self,
        action: str,
        params: dict[str, Any] | None = None,
        *,
        auth: bool = True,
    ) -> httpx.Response:
        query: dict[str, Any] = {"action": action}
        if auth:
            query["api_key"] = self._require_key()
        if params:
            for key, value in params.items():
                if value is not None and value != "":
                    query[key] = value
        return self._request("GET", "/stubs/handler_api.php", params=query)

    def _rest_get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        key = self._require_key()
        resp = self._request(
            "GET",
            path,
            params=params,
            headers={"Authorization": f"ApiKey {key}"},
        )
        if resp.status_code >= 400:
            raise _parse_error(resp)
        payload = _parse_json_or_none(resp.text)
        if payload is None:
            raise HeroSmsError(
                "INVALID_RESPONSE",
                f"REST 接口返回非 JSON 内容: {resp.text[:200]}",
                status_code=resp.status_code,
            )
        return payload

    def get_balance(self) -> float:
        """查询账户余额（USD）。"""
        resp = self._stub_get("getBalance", auth=True)
        if resp.status_code >= 400:
            raise _parse_error(resp)
        text = resp.text.strip()
        if text.startswith("ACCESS_BALANCE:"):
            raw_amount = text.split(":", 1)[1].strip()
            return float(raw_amount)
        raise _parse_error(resp)

    def get_countries(self) -> list[CountryInfo]:
        """获取官方国家代码列表（公开端点，无需 API Key）。"""
        resp = self._stub_get("getCountries", auth=False)
        if resp.status_code >= 400:
            raise _parse_error(resp)
        payload = _parse_json_or_none(resp.text)
        items: list[dict[str, Any]]
        if isinstance(payload, dict):
            items = [v for v in payload.values() if isinstance(v, dict)]
        elif isinstance(payload, list):
            items = [v for v in payload if isinstance(v, dict)]
        else:
            raise HeroSmsError(
                "INVALID_RESPONSE",
                f"getCountries 返回格式异常: {resp.text[:200]}",
                status_code=resp.status_code,
            )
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
            if "id" in item
        ]
        countries.sort(key=lambda c: c.country_id)
        return countries

    def get_deliverability(
        self,
        service: str = "go",
        *,
        interval: int = 12,
        success_count: str = "medium",
        with_operators: bool = True,
    ) -> Any:
        """查询 REST API v1 实时送达率统计（Top 国家与运营商成功率）。"""
        return self._rest_get(
            "/api/v1/stats/deliverability",
            params={
                "services[]": service,
                "interval": interval,
                "successCount": success_count,
                "withOperators": "true" if with_operators else "false",
            },
        )

    def get_offers(
        self,
        service: str = "go",
        *,
        countries: list[int] | None = None,
        verification_type: str = "sms",
    ) -> Any:
        """查询 REST API v1 实时价格档位与库存分布。"""
        params: dict[str, Any] = {"services": service}
        if countries:
            params["countries"] = ",".join(str(c) for c in countries)
        return self._rest_get(f"/api/v1/activations/offers/{verification_type}", params=params)

    def get_operator_offers(
        self,
        service: str,
        country_id: int,
        *,
        operators: list[str] | None = None,
        verification_type: str = "sms",
    ) -> Any:
        """查询指定国家下各运营商的实时价格与库存。"""
        params: dict[str, Any] = {}
        if operators:
            params["operators"] = ",".join(operators)
        return self._rest_get(
            f"/api/v1/activations/offers/{verification_type}/services/{service}/countries/{country_id}/operators",
            params=params,
        )

    def request_number(
        self,
        service: str,
        country_id: int,
        *,
        operator: str = "",
        max_price: float | None = None,
        fixed_price: bool = False,
        phone_exception: str = "",
    ) -> Activation:
        """申请一个新接码手机号（使用返回结构化 JSON 的 getNumberV2）。"""
        params: dict[str, Any] = {
            "service": service,
            "country": int(country_id),
        }
        if operator:
            params["operator"] = operator
        if max_price is not None:
            params["maxPrice"] = f"{float(max_price):.4f}".rstrip("0").rstrip(".")
        if fixed_price:
            params["fixedPrice"] = "true"
        if phone_exception:
            params["phoneException"] = phone_exception

        resp = self._stub_get("getNumberV2", params=params, auth=True)
        if resp.status_code >= 400:
            raise _parse_error(resp)

        text = resp.text.strip()
        if text == "NO_NUMBERS":
            raise HeroSmsError("NO_NUMBERS", "当前国家/价格上限暂无可用号码", status_code=resp.status_code)

        payload = _parse_json_or_none(text)
        if not isinstance(payload, dict) or "activationId" not in payload:
            raise _parse_error(resp)

        phone_full, dial_code, phone_local = split_phone_number(
            str(payload.get("phoneNumber") or ""),
            payload.get("countryPhoneCode"),
        )
        return Activation(
            activation_id=str(payload["activationId"]),
            service=str(payload.get("serviceCode") or service),
            phone_full=phone_full,
            dial_code=dial_code,
            phone_local=phone_local,
            cost_usd=float(payload.get("activationCost") or 0.0),
            currency=int(payload.get("currency") or 840),
            country_id=int(payload.get("countryCode") or country_id),
            operator=str(payload.get("activationOperator") or operator),
            can_get_another_sms=bool(payload.get("canGetAnotherSms", False)),
            activation_time=str(payload.get("activationTime") or ""),
            activation_end_time=str(payload.get("activationEndTime") or ""),
            raw=payload,
        )

    def get_status(self, activation_id: str) -> StatusResult:
        """查询激活单短信状态（getStatusV2，同时兼容纯文本 STATUS_* 响应）。"""
        resp = self._stub_get("getStatusV2", params={"id": str(activation_id)}, auth=True)
        if resp.status_code >= 400:
            raise _parse_error(resp)

        text = resp.text.strip()
        if text == "STATUS_CANCEL":
            return StatusResult(state="cancelled", raw=text)
        if text in {"STATUS_WAIT_CODE", "STATUS_WAIT_RESEND"} or text.startswith("STATUS_WAIT_RETRY"):
            return StatusResult(state="waiting", raw=text)
        if text.startswith("STATUS_OK:"):
            code = text.split(":", 1)[1].strip()
            return StatusResult(state="received", code=code, text=code, raw=text)

        payload = _parse_json_or_none(text)
        if isinstance(payload, dict):
            # HeroSMS OpenAPI 3.2.0: {"verificationType": "sms", "data": {"code": ..., "text": ...}}
            data_field = payload.get("data")
            code, sms_text, sender = _extract_otp_from_payload(data_field if data_field is not None else payload)
            if code or sms_text:
                return StatusResult(
                    state="received",
                    code=code,
                    text=sms_text,
                    phone_from=sender,
                    raw=payload,
                )
            return StatusResult(state="waiting", raw=payload)

        raise _parse_error(resp)

    def cancel_activation(self, activation_id: str) -> CancelResult:
        """请求取消激活单并退回余额（setStatus&status=8）。

        关键边界：
        - 200 ACCESS_CANCEL -> 已确认退款
        - 409 EARLY_CANCEL_DENIED -> 未满 120 秒冷却，不可取消
        - 409 OTP_RECEIVED / NEW_OTP_RECEIVED -> 取消前刚好收到验证码，提取并抢救返回
        - 409 ACTIVATION_NOT_ACTIVE / FREE_CANCELLATION_EXPIRED -> 非活跃状态，由上层复核终态
        """
        resp = self._stub_get(
            "setStatus",
            params={"id": str(activation_id), "status": 8},
            auth=True,
        )
        text = resp.text.strip()
        if resp.status_code < 400 and text == "ACCESS_CANCEL":
            return CancelResult(state="cancelled", raw=text)

        err = _parse_error(resp)
        if err.code == "EARLY_CANCEL_DENIED":
            wait_sec = int(err.info.get("minActivationTime") or 120)
            return CancelResult(state="early_denied", wait_seconds=wait_sec, raw=err.info)

        if err.code in {"OTP_RECEIVED", "NEW_OTP_RECEIVED"}:
            code, sms_text, _ = _extract_otp_from_payload(err.info.get("data"))
            return CancelResult(state="otp_received", code=code, text=sms_text, raw=err.info)

        if err.code in {"ACTIVATION_NOT_ACTIVE", "FREE_CANCELLATION_EXPIRED", "NO_ACTIVATION"}:
            return CancelResult(state="not_active", raw=err.info)

        raise err

    def complete_activation(self, activation_id: str) -> bool:
        """确认激活单完成（setStatus&status=6）。"""
        resp = self._stub_get(
            "setStatus",
            params={"id": str(activation_id), "status": 6},
            auth=True,
        )
        if resp.status_code < 400 and resp.text.strip() == "ACCESS_ACTIVATION":
            return True
        if resp.status_code >= 400:
            raise _parse_error(resp)
        return False

    def request_another_sms(self, activation_id: str) -> bool:
        """请求同一号码再发一条短信（setStatus&status=3）。"""
        resp = self._stub_get(
            "setStatus",
            params={"id": str(activation_id), "status": 3},
            auth=True,
        )
        if resp.status_code < 400 and resp.text.strip() == "ACCESS_RETRY_GET":
            return True
        if resp.status_code >= 400:
            raise _parse_error(resp)
        return False
