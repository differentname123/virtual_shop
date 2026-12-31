# -*- coding: utf-8 -*-
"""
线上接码服务客户端与本地 HS 卡密池 (`tools/google_qr_sms/online_sms_client.py`)。

单一职责（低耦合、零浏览器依赖）：
1. `LocalSmsCodePool`：线程安全地从本地文本文件原子弹出未使用的 `HS-` 卡密，并向有界 JSONL 留痕文件记录每次消耗与结果；
2. `OnlineSmsServiceClient`：对接线上接码服务（默认 `https://sms.easyeverything.top`）的标准 HTTP JSON 接口（`/api/health`、`/api/sms/acquire`、`/api/sms/poll`）；
3. `OnlineSmsPhoneProvider`：将卡密池与线上接码客户端封装为极简 3 动作提供方（`acquire_next_number` / `wait_for_sms_code` / `record_attempt_outcome`），供登录模块按需注入使用（零反向依赖）。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any, Callable, Mapping, Optional

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import httpx

from core.paths import DEFAULT_LOG_DIR
from tools.google_login.key_store import TZ_CN

logger = logging.getLogger("google_qr_sms.online_sms")

DEFAULT_ONLINE_SMS_BASE_URL = "https://sms.easyeverything.top"
DEFAULT_ONLINE_SMS_CODES_PATH = DEFAULT_LOG_DIR / "online_sms_codes.txt"
DEFAULT_ONLINE_SMS_AUDIT_LOG = DEFAULT_LOG_DIR / "online_sms_codes_used.jsonl"
DEFAULT_SMS_POLL_INTERVAL_SEC = 3.0
DEFAULT_SMS_WAIT_TIMEOUT_SEC = 60.0

_NON_DIGIT_RE = re.compile(r"\D+")
_DEAD_KEY_ERROR_CODES = frozenset({"INVALID_CODE", "CODE_VOIDED", "CODE_EXPIRED", "CODE_ALREADY_COMPLETED"})
# 明确发生在买号之前的全局通道拒绝：卡密未被上游消耗，可安全退回池头并立刻停止本轮重试
_PRE_BUY_CHANNEL_ERRORS = frozenset(
    {
        "NO_NUMBERS",
        "PRICE_ABOVE_LIMIT",
        "SERVICE_UNAVAILABLE",
        "UPSTREAM_TEMPORARY_ERROR",
        "RATE_LIMITED",
        "IP_LOCKED",
        "PLAN_NOT_CONFIGURED",
    }
)


def mask_redeem_code(code: str) -> str:
    s = str(code or "").strip()
    if len(s) <= 8:
        return (s[:3] + "****") if s else "-"
    return f"{s[:7]}****{s[-4:]}"


def mask_phone_number(phone: str) -> str:
    digits = _NON_DIGIT_RE.sub("", str(phone or ""))
    if len(digits) <= 4:
        return digits or "-"
    return f"+{digits[:2]}****{digits[-4:]}"


class OnlineSmsError(Exception):
    """线上接码服务调用异常（区分死卡密、上游通道阻断与网络瞬态故障）。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int = 0,
        retryable_with_new_key: bool = False,
        channel_blocked: bool = False,
        code_unconsumed: bool = False,
        transient: bool = False,
        detail: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.code = str(code or "ONLINE_SMS_ERROR").strip()
        self.message = str(message or self.code).strip()
        self.http_status = int(http_status or 0)
        self.retryable_with_new_key = bool(retryable_with_new_key)
        self.channel_blocked = bool(channel_blocked)
        self.code_unconsumed = bool(code_unconsumed)
        self.transient = bool(transient)
        self.detail = dict(detail or {})


@dataclass(frozen=True)
class OnlineSmsNumber:
    """线上接码服务返回的单次取号/查码快照。"""

    redeem_code: str
    phone_full: str
    dial_code: str
    phone_local: str
    country_name: str
    status: str  # unused | waiting | received
    sms_code: str = ""
    sms_text: str = ""
    plan_id: str = ""
    expires_in_sec: int = 0
    code_expires_in_sec: int = 0
    message: str = ""
    raw: dict[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.raw is None:
            object.__setattr__(self, "raw", {})

    @property
    def e164(self) -> str:
        digits = _NON_DIGIT_RE.sub("", str(self.phone_full or ""))
        return f"+{digits}" if digits else ""


def _parse_session_view(redeem_code: str, payload: Mapping[str, Any]) -> OnlineSmsNumber:
    data = payload.get("data") if isinstance(payload.get("data"), Mapping) else payload
    if not isinstance(data, Mapping):
        raise OnlineSmsError("INVALID_RESPONSE", "线上接码接口返回数据格式异常")

    phone_full = _NON_DIGIT_RE.sub("", str(data.get("phone_full") or ""))
    dial_raw = str(data.get("dial_code") or "").strip()
    dial_digits = _NON_DIGIT_RE.sub("", dial_raw)
    dial_code = f"+{dial_digits}" if dial_digits else ""
    phone_local = _NON_DIGIT_RE.sub("", str(data.get("phone_local") or ""))
    if not phone_local and phone_full:
        if dial_digits and phone_full.startswith(dial_digits) and len(phone_full) > len(dial_digits):
            phone_local = phone_full[len(dial_digits) :]
        else:
            phone_local = phone_full

    return OnlineSmsNumber(
        redeem_code=str(data.get("code") or redeem_code).strip().upper(),
        phone_full=phone_full,
        dial_code=dial_code,
        phone_local=phone_local,
        country_name=str(data.get("country_name") or "").strip(),
        status=str(data.get("status") or "").strip().lower(),
        sms_code=str(data.get("sms_code") or "").strip(),
        sms_text=str(data.get("sms_text") or "").strip(),
        plan_id=str(data.get("plan_id") or "").strip(),
        expires_in_sec=int(data.get("expires_in_sec") or 0),
        code_expires_in_sec=int(data.get("code_expires_in_sec") or 0),
        message=str(data.get("message") or "").strip(),
        raw=dict(data),
    )


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp_path.write_text(content, encoding="utf-8")
    last_exc: Optional[Exception] = None
    for attempt in range(4):
        try:
            os.replace(str(tmp_path), str(path))
            return
        except PermissionError as exc:
            last_exc = exc
            time.sleep(0.05 * (attempt + 1))
    try:
        tmp_path.unlink(missing_ok=True)
    except OSError:
        pass
    if last_exc is not None:
        raise last_exc


class LocalSmsCodePool:
    """线程安全的本地卡密文件池（每行一个卡密，原子弹出不重复发放，支持退回未消耗卡密与 JSONL 留痕）。"""

    def __init__(
        self,
        codes_path: str | Path = DEFAULT_ONLINE_SMS_CODES_PATH,
        *,
        audit_log_path: str | Path | None = DEFAULT_ONLINE_SMS_AUDIT_LOG,
    ) -> None:
        self.codes_path = Path(codes_path)
        self.audit_log_path = Path(audit_log_path) if audit_log_path is not None else None
        self._lock = threading.Lock()

    def _read_lines_locked(self) -> list[str]:
        if not self.codes_path.is_file():
            return []
        return self.codes_path.read_text(encoding="utf-8", errors="replace").splitlines()

    @staticmethod
    def _is_code_line(raw_line: str) -> bool:
        s = raw_line.strip()
        return bool(s) and not s.startswith("#")

    def count_remaining(self) -> int:
        with self._lock:
            return sum(1 for ln in self._read_lines_locked() if self._is_code_line(ln))

    def pop_code(self) -> str:
        """原子弹出文件顶部第一条有效卡密；池为空或文件不存在时抛 `OnlineSmsError('EMPTY_POOL')`。"""
        with self._lock:
            if not self.codes_path.is_file():
                raise OnlineSmsError(
                    "EMPTY_POOL",
                    f"本地短信卡密文件不存在：{self.codes_path}",
                    channel_blocked=True,
                )
            lines = self._read_lines_locked()
            chosen = ""
            kept: list[str] = []
            for ln in lines:
                if not chosen and self._is_code_line(ln):
                    chosen = ln.strip().upper()
                    continue
                kept.append(ln)
            if not chosen:
                raise OnlineSmsError(
                    "EMPTY_POOL",
                    f"本地短信卡密池已用尽：{self.codes_path}",
                    channel_blocked=True,
                )
            new_text = ("\n".join(kept).rstrip("\n") + "\n") if any(ln.strip() for ln in kept) else ""
            _atomic_write_text(self.codes_path, new_text)
            return chosen

    def return_code(self, code: str) -> None:
        """仅当上游明确未消耗该卡密时，将其放回文件顶部复用（防重）。"""
        clean = str(code or "").strip().upper()
        if not clean:
            return
        with self._lock:
            lines = self._read_lines_locked()
            existing = {ln.strip().upper() for ln in lines if self._is_code_line(ln)}
            if clean in existing:
                return
            merged = [clean, *lines]
            new_text = "\n".join(merged).rstrip("\n") + "\n"
            _atomic_write_text(self.codes_path, new_text)

    def append_audit(self, record: Mapping[str, Any]) -> None:
        """追加单条卡密消耗追溯记录（单测禁盘模式自动跳过默认 logs 写盘）。"""
        if self.audit_log_path is None:
            return
        if (
            os.environ.get("VIRTUAL_SHOP_LOG_DIR", "").strip() == "-"
            and self.audit_log_path == DEFAULT_ONLINE_SMS_AUDIT_LOG
        ):
            return
        payload = {"ts": datetime.now(tz=TZ_CN).strftime("%Y-%m-%d %H:%M:%S"), **dict(record)}
        line = json.dumps(payload, ensure_ascii=False) + "\n"
        with self._lock:
            try:
                self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
                with self.audit_log_path.open("a", encoding="utf-8") as fh:
                    fh.write(line)
            except OSError as exc:
                logger.warning("[OnlineSMS] 写入卡密消耗审计日志失败: %s", exc)


class OnlineSmsServiceClient:
    """线上 `sms.easyeverything.top` 极简 HTTP JSON 客户端。"""

    def __init__(
        self,
        base_url: str = DEFAULT_ONLINE_SMS_BASE_URL,
        *,
        timeout_sec: float = 20.0,
        proxy: str = "",
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self.base_url = str(base_url or DEFAULT_ONLINE_SMS_BASE_URL).strip().rstrip("/")
        kwargs: dict[str, Any] = {
            "timeout": float(timeout_sec),
            "headers": {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "virtual-shop-online-sms-client/1.0",
            },
        }
        if str(proxy or "").strip():
            kwargs["proxy"] = str(proxy).strip()
        if transport is not None:
            kwargs["transport"] = transport
        self._client = httpx.Client(**kwargs)

    def __enter__(self) -> OnlineSmsServiceClient:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def _raise_for_response(self, resp: httpx.Response) -> None:
        try:
            payload = resp.json()
        except Exception:
            payload = None

        if isinstance(payload, Mapping) and payload.get("ok") is False:
            err_code = str(payload.get("error") or f"HTTP_{resp.status_code}").strip()
            msg = str(payload.get("message") or err_code).strip()
            detail = payload.get("detail") if isinstance(payload.get("detail"), dict) else {}
            is_dead = err_code in _DEAD_KEY_ERROR_CODES
            is_pre_buy = err_code in _PRE_BUY_CHANNEL_ERRORS
            is_transient = err_code == "UPSTREAM_TEMPORARY_ERROR" or resp.status_code >= 500
            raise OnlineSmsError(
                err_code,
                msg,
                http_status=resp.status_code,
                retryable_with_new_key=is_dead,
                channel_blocked=is_pre_buy,
                code_unconsumed=is_pre_buy,
                transient=is_transient,
                detail=detail,
            )

        if resp.status_code >= 400:
            is_transient = resp.status_code >= 500 or resp.status_code == 429
            raise OnlineSmsError(
                f"HTTP_{resp.status_code}",
                f"线上接码服务返回 HTTP {resp.status_code}: {resp.text[:160]}",
                http_status=resp.status_code,
                channel_blocked=(resp.status_code == 429),
                code_unconsumed=(resp.status_code == 429),
                transient=is_transient,
            )

    def _post_json(self, path: str, body: Mapping[str, Any]) -> Mapping[str, Any]:
        url = f"{self.base_url}{path}"
        try:
            resp = self._client.post(url, json=dict(body))
        except httpx.TimeoutException as exc:
            raise OnlineSmsError("TIMEOUT", f"请求线上接码服务超时: {exc}", transient=True) from exc
        except httpx.HTTPError as exc:
            raise OnlineSmsError("NETWORK_ERROR", f"连接线上接码服务失败: {exc}", transient=True) from exc

        self._raise_for_response(resp)
        try:
            payload = resp.json()
        except Exception as exc:
            raise OnlineSmsError(
                "INVALID_JSON",
                f"线上接码服务返回非 JSON 响应: {resp.text[:160]}",
                http_status=resp.status_code,
                transient=True,
            ) from exc
        if not isinstance(payload, Mapping) or payload.get("ok") is not True:
            raise OnlineSmsError(
                "UNEXPECTED_RESPONSE",
                f"线上接码服务返回异常载荷: {str(payload)[:160]}",
                http_status=resp.status_code,
            )
        return payload

    def health(self) -> dict[str, Any]:
        url = f"{self.base_url}/api/health"
        try:
            resp = self._client.get(url)
        except httpx.HTTPError as exc:
            raise OnlineSmsError("NETWORK_ERROR", f"健康检查连接失败: {exc}", transient=True) from exc
        self._raise_for_response(resp)
        data = resp.json()
        if not isinstance(data, dict):
            raise OnlineSmsError("INVALID_JSON", "健康检查返回非 JSON 对象", http_status=resp.status_code)
        return data

    def acquire(self, redeem_code: str) -> OnlineSmsNumber:
        clean = str(redeem_code or "").strip().upper()
        if not clean:
            raise OnlineSmsError("EMPTY_CODE", "卡密不能为空", retryable_with_new_key=True)
        payload = self._post_json("/api/sms/acquire", {"code": clean})
        return _parse_session_view(clean, payload)

    def poll(self, redeem_code: str) -> OnlineSmsNumber:
        clean = str(redeem_code or "").strip().upper()
        if not clean:
            raise OnlineSmsError("EMPTY_CODE", "卡密不能为空")
        payload = self._post_json("/api/sms/poll", {"code": clean})
        return _parse_session_view(clean, payload)

    def wait_for_code(
        self,
        redeem_code: str,
        *,
        timeout_sec: float = DEFAULT_SMS_WAIT_TIMEOUT_SEC,
        poll_interval_sec: float = DEFAULT_SMS_POLL_INTERVAL_SEC,
        deadline_mono: Optional[float] = None,
        should_stop: Optional[Callable[[], bool]] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ) -> Optional[OnlineSmsNumber]:
        """持续轮询线上 `/api/sms/poll` 直到收到短信验证码、号码关闭、外部取消或超时。"""
        interval = max(1.0, float(poll_interval_sec))
        end_mono = monotonic_fn() + max(1.0, float(timeout_sec))
        if deadline_mono is not None:
            end_mono = min(end_mono, float(deadline_mono))

        first_poll = True
        while True:
            if should_stop is not None and should_stop():
                return None
            now = monotonic_fn()
            if now >= end_mono:
                return None
            if not first_poll:
                sleep_sec = min(interval, max(0.0, end_mono - now))
                if sleep_sec > 0:
                    sleep_fn(sleep_sec)
                if should_stop is not None and should_stop():
                    return None
                if monotonic_fn() >= end_mono:
                    return None
            first_poll = False

            try:
                view = self.poll(redeem_code)
            except OnlineSmsError as exc:
                if exc.transient or exc.code == "RATE_LIMITED":
                    logger.warning("[OnlineSMS] 轮询查码遇到瞬态异常，继续重试: %s (%s)", exc.code, exc.message)
                    continue
                raise

            if view.status == "received" and view.sms_code:
                return view
            if view.status == "unused":
                # 上游已释放/超时关闭当前号码，无需继续空等
                return None


class OnlineSmsPhoneProvider:
    """面向登录模块的极简接码提供方（每次调用只消耗 1 张新卡密，不设隐藏二次重试，由外层统一控制总尝试次数）。"""

    def __init__(
        self,
        *,
        pool: Optional[LocalSmsCodePool] = None,
        client: Optional[OnlineSmsServiceClient] = None,
        codes_path: str | Path = DEFAULT_ONLINE_SMS_CODES_PATH,
        audit_log_path: str | Path | None = DEFAULT_ONLINE_SMS_AUDIT_LOG,
        base_url: str = DEFAULT_ONLINE_SMS_BASE_URL,
        poll_interval_sec: float = DEFAULT_SMS_POLL_INTERVAL_SEC,
    ) -> None:
        self.pool = pool or LocalSmsCodePool(codes_path, audit_log_path=audit_log_path)
        self._owns_client = client is None
        self.client = client or OnlineSmsServiceClient(base_url=base_url)
        self.poll_interval_sec = max(1.0, float(poll_interval_sec))

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def count_remaining_codes(self) -> int:
        return self.pool.count_remaining()

    def acquire_next_number(self, *, context_label: str = "") -> OnlineSmsNumber:
        """从本地池弹出 1 张新卡密并向线上服务领号 1 次；通道未消费拒单自动退回卡密，其余失败直接交外层计入总次数。"""
        code = self.pool.pop_code()
        try:
            num = self.client.acquire(code)
        except OnlineSmsError as exc:
            if exc.code_unconsumed:
                self.pool.return_code(code)
                self.pool.append_audit(
                    {
                        "action": "acquire_returned",
                        "code": code,
                        "context": context_label,
                        "error_code": exc.code,
                        "detail": exc.message,
                    }
                )
                raise
            self.pool.append_audit(
                {
                    "action": "acquire_failed",
                    "code": code,
                    "context": context_label,
                    "error_code": exc.code,
                    "detail": exc.message,
                }
            )
            raise

        if num.status == "received" or not num.phone_full:
            reason = "CODE_ALREADY_COMPLETED" if num.status == "received" else "MISSING_PHONE"
            self.pool.append_audit(
                {
                    "action": "acquire_skipped",
                    "code": code,
                    "context": context_label,
                    "error_code": reason,
                    "phone_full": num.phone_full,
                    "detail": f"status={num.status}",
                }
            )
            raise OnlineSmsError(
                reason,
                "该卡密已使用完成或未返回有效号码",
                retryable_with_new_key=True,
            )

        self.pool.append_audit(
            {
                "action": "acquired",
                "code": num.redeem_code,
                "context": context_label,
                "country_name": num.country_name,
                "dial_code": num.dial_code,
                "phone_full": num.phone_full,
                "phone_local": num.phone_local,
            }
        )
        logger.info(
            "[OnlineSMS] 领号成功 | code=%s | country=%s | dial=%s | phone=%s | context=%s",
            mask_redeem_code(num.redeem_code),
            num.country_name or "-",
            num.dial_code or "-",
            mask_phone_number(num.phone_full),
            context_label or "-",
        )
        return num

    def wait_for_sms_code(
        self,
        number: OnlineSmsNumber,
        *,
        timeout_sec: float = DEFAULT_SMS_WAIT_TIMEOUT_SEC,
        deadline_mono: Optional[float] = None,
        should_stop: Optional[Callable[[], bool]] = None,
        context_label: str = "",
    ) -> Optional[str]:
        """轮询等待指定号码收到短信验证码，收到返回验证码字符串，超时/取消返回 None。"""
        received = self.client.wait_for_code(
            number.redeem_code,
            timeout_sec=timeout_sec,
            poll_interval_sec=self.poll_interval_sec,
            deadline_mono=deadline_mono,
            should_stop=should_stop,
        )
        if received is not None and received.sms_code:
            self.pool.append_audit(
                {
                    "action": "sms_received",
                    "code": number.redeem_code,
                    "context": context_label,
                    "phone_full": number.phone_full,
                    "sms_code": received.sms_code,
                    "sms_text": received.sms_text[:120],
                }
            )
            logger.info(
                "[OnlineSMS] 收到短信验证码 | code=%s | phone=%s | context=%s",
                mask_redeem_code(number.redeem_code),
                mask_phone_number(number.phone_full),
                context_label or "-",
            )
            return received.sms_code
        return None

    def record_attempt_outcome(
        self,
        number: OnlineSmsNumber,
        *,
        outcome: str,
        detail: str = "",
        context_label: str = "",
    ) -> None:
        """记录该张卡密在 Google 验证流程中的最终结果，便于后续核对成本与排障。"""
        self.pool.append_audit(
            {
                "action": "attempt_outcome",
                "outcome": str(outcome or "").strip(),
                "code": number.redeem_code,
                "context": context_label,
                "country_name": number.country_name,
                "dial_code": number.dial_code,
                "phone_full": number.phone_full,
                "detail": str(detail or "")[:240],
            }
        )


def _cli() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="线上接码服务健康检查、卡密池状态与单次实测工具")
    parser.add_argument("--base-url", default=DEFAULT_ONLINE_SMS_BASE_URL, help="线上接码服务地址")
    parser.add_argument("--codes-file", default=str(DEFAULT_ONLINE_SMS_CODES_PATH), help="本地卡密文件路径")
    parser.add_argument("--health", action="store_true", help="检查线上服务健康状态")
    parser.add_argument("--pool-status", action="store_true", help="查看本地卡密池余量")
    parser.add_argument("--test-acquire", action="store_true", help="消耗 1 张卡密实测领号并查码 1 次")
    args = parser.parse_args()

    pool = LocalSmsCodePool(args.codes_file)
    if args.pool_status or (not args.health and not args.test_acquire):
        print(f"本地卡密池: {pool.codes_path} | 剩余可用={pool.count_remaining()} 张")

    if args.health or args.test_acquire:
        with OnlineSmsServiceClient(base_url=args.base_url) as client:
            if args.health:
                print("线上健康检查:", json.dumps(client.health(), ensure_ascii=False))
            if args.test_acquire:
                provider = OnlineSmsPhoneProvider(pool=pool, client=client)
                num = provider.acquire_next_number(context_label="cli_smoke_test")
                polled = client.poll(num.redeem_code)
                provider.record_attempt_outcome(
                    num,
                    outcome="cli_smoke_test_ok",
                    detail=f"polled_status={polled.status}",
                    context_label="cli_smoke_test",
                )
                print(
                    f"实测领号成功: code={mask_redeem_code(num.redeem_code)} "
                    f"| country={num.country_name} | dial={num.dial_code} "
                    f"| phone={mask_phone_number(num.phone_full)} | polled_status={polled.status} "
                    f"| 池剩余={pool.count_remaining()}"
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
