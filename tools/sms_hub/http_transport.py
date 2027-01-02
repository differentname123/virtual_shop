# -*- coding: utf-8 -*-
"""统一长连接安全 HTTP 传输层（严格遵守 AGENTS.md 第八章全部铁律）。

职责：
1. 复用 core/human_http.py 的进程级按域名串行节流 + 跨进程 403/429 风控冷却熔断（HostTrafficGuard）；
2. 按 (provider_id, proxy) 维护持久 HTTP/2 / Keep-Alive 连接池，绝不每次请求新建握手；
   进程退出时通过 atexit 确定性释放所有句柄；
3. 内置有界只读 TTL 缓存 + Singleflight 并发合并（只缓存成功只读响应，绝不缓存失败与风控）；
4. 显式区分 idempotent=True（只读安全查询）与 idempotent=False（付费买号：已发包后严禁重试防双扣）。
"""
from __future__ import annotations

import atexit
import json
import logging
import threading
import time
from typing import Any, Callable, Mapping, Sequence, TypeVar

import httpx

from core.http_contract import CHROME_USER_AGENT
from core.human_http import (
    TRAFFIC_GUARD,
    HostCooldownError,
    extract_host,
)

from .models import ProviderError

logger = logging.getLogger("sms_hub.http")
T = TypeVar("T")


class BoundedReadCache:
    """有界 TTL 缓存 + Singleflight 并发合并（绝不缓存异常或空失败结果）。"""

    def __init__(self, max_entries: int = 512) -> None:
        self._max_entries = max(32, int(max_entries))
        self._lock = threading.Lock()
        self._data: dict[str, tuple[float, Any]] = {}
        self._inflight: dict[str, threading.Event] = {}

    def get_or_load(self, key: str, ttl_sec: float, loader: Callable[[], T]) -> T:
        if ttl_sec <= 0:
            return loader()

        while True:
            now = time.monotonic()
            with self._lock:
                hit = self._data.get(key)
                if hit is not None and hit[0] > now:
                    return hit[1]
                waiter = self._inflight.get(key)
                if waiter is None:
                    ev = threading.Event()
                    self._inflight[key] = ev
                    is_leader = True
                else:
                    ev = waiter
                    is_leader = False

            if not is_leader:
                ev.wait(timeout=30.0)
                continue

            try:
                value = loader()
            finally:
                with self._lock:
                    self._inflight.pop(key, None)
                    ev.set()

            with self._lock:
                if len(self._data) >= self._max_entries:
                    # 优先淘汰已过期条目，不足时淘汰最早到期条目
                    now2 = time.monotonic()
                    expired = [k for k, (exp, _) in self._data.items() if exp <= now2]
                    for k in expired:
                        self._data.pop(k, None)
                    if len(self._data) >= self._max_entries:
                        oldest = min(self._data.items(), key=lambda kv: kv[1][0])[0]
                        self._data.pop(oldest, None)
                self._data[key] = (time.monotonic() + ttl_sec, value)
            return value

    def invalidate_prefix(self, prefix: str) -> None:
        with self._lock:
            for k in [k for k in self._data if k.startswith(prefix)]:
                self._data.pop(k, None)


class PooledHttpTransport:
    """按上游隔离的长连接会话池（Keep-Alive / HTTP/2 + 跨进程风控冷却 + 域名互备）。"""

    def __init__(
        self,
        provider_id: str,
        base_urls: Sequence[str],
        *,
        proxy: str = "",
        timeout_sec: float = 15.0,
        min_interval_sec: float = 0.25,
        max_jitter_sec: float = 0.20,
    ) -> None:
        clean_urls = tuple(dict.fromkeys(str(u).strip().rstrip("/") for u in base_urls if str(u).strip()))
        if not clean_urls:
            raise ValueError(f"[{provider_id}] base_urls 不能为空")
        self.provider_id = provider_id
        self._base_urls = clean_urls
        self._proxy = str(proxy or "").strip()
        self._timeout_sec = float(timeout_sec)
        self._min_interval_sec = max(0.0, float(min_interval_sec))
        self._max_jitter_sec = max(0.0, float(max_jitter_sec))
        self._url_lock = threading.Lock()
        self._active_idx = 0
        self._guard = TRAFFIC_GUARD
        self.cache = BoundedReadCache(max_entries=256)

        client_kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(self._timeout_sec, connect=min(8.0, self._timeout_sec)),
            "trust_env": False,
            "headers": {
                "User-Agent": CHROME_USER_AGENT,
                "Accept": "application/json, text/plain;q=0.9, */*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
            },
            "follow_redirects": True,
            "limits": httpx.Limits(max_connections=8, max_keepalive_connections=4, keepalive_expiry=60.0),
        }
        if self._proxy:
            client_kwargs["proxy"] = self._proxy
        self._client = httpx.Client(**client_kwargs)
        self._closed = False
        atexit.register(self.close)

    @property
    def active_base_url(self) -> str:
        with self._url_lock:
            return self._base_urls[self._active_idx]

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                self._client.close()
            except Exception:
                pass

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        json_body: Any = None,
        form_data: Mapping[str, Any] | None = None,
        raw_content: bytes | None = None,
        idempotent: bool = True,
        timeout_sec: float | None = None,
    ) -> httpx.Response:
        """发送 HTTP 请求：强制走按域名节流与冷却熔断，禁止顶着 403/429 硬冲。"""
        with self._url_lock:
            start_idx = self._active_idx
        total = len(self._base_urls)
        order = [(start_idx + offset) % total for offset in range(total)]

        last_err: ProviderError | None = None
        last_resp: httpx.Response | None = None

        for pos, idx in enumerate(order):
            base = self._base_urls[idx]
            full_url = path if path.startswith(("http://", "https://")) else f"{base}{path}"
            host = extract_host(full_url)
            has_next = pos + 1 < total and not path.startswith(("http://", "https://"))

            # 先查共享冷却窗口（Fail-Fast 严禁顶风控硬冲）
            try:
                self._guard.wait_turn(
                    full_url,
                    proxy_url=self._proxy,
                    min_interval=self._min_interval_sec,
                    max_jitter=self._max_jitter_sec,
                )
            except HostCooldownError as exc:
                raise ProviderError(
                    self.provider_id,
                    "LOCAL_COOLDOWN",
                    str(exc),
                    status_code=429,
                    transient=True,
                    local_cooldown=True,
                ) from exc

            req_kwargs: dict[str, Any] = {}
            if params:
                req_kwargs["params"] = params
            if headers:
                req_kwargs["headers"] = dict(headers)
            if json_body is not None:
                req_kwargs["json"] = json_body
            elif form_data is not None:
                req_kwargs["data"] = dict(form_data)
            elif raw_content is not None:
                req_kwargs["content"] = raw_content
            if timeout_sec is not None:
                req_kwargs["timeout"] = float(timeout_sec)

            try:
                resp = self._client.request(method.upper(), full_url, **req_kwargs)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                # 建连阶段失败未送达服务端，无论读写都绝无双扣风险
                last_err = ProviderError(
                    self.provider_id,
                    "CONNECT_ERROR",
                    f"连接失败({host}): {exc}",
                    transient=True,
                )
                if has_next:
                    logger.warning("[%s] 建连失败，切备用域名: %s -> %s", self.provider_id, base, self._base_urls[order[pos + 1]])
                    continue
                raise last_err from exc
            except httpx.TimeoutException as exc:
                last_err = ProviderError(self.provider_id, "TIMEOUT", f"请求超时({host}): {exc}", transient=True)
                if idempotent and has_next:
                    continue
                raise last_err from exc
            except httpx.HTTPError as exc:
                last_err = ProviderError(self.provider_id, "NETWORK_ERROR", f"网络异常({host}): {exc}", transient=True)
                if idempotent and has_next:
                    continue
                raise last_err from exc

            # 统一委托 core/human_http.py 观测 429 / Cloudflare cf-mitigated 头 / WAF 403 / 521 挑战与 2xx 恢复
            challenge = self._guard.observe_response(
                full_url,
                resp.status_code,
                dict(resp.headers),
                resp.text,
                proxy_url=self._proxy,
            )
            if resp.status_code == 429 or challenge.blocker_type == "rate_limited":
                raise ProviderError(self.provider_id, "RATE_LIMIT", f"触发上游 429 限流({host})", status_code=resp.status_code, transient=True)
            if challenge.blocked and resp.status_code in (403, 503, 521):
                raise ProviderError(self.provider_id, "WAF_BLOCKED", f"触发 WAF/Cloudflare 保护({host}): {challenge.detail}", status_code=resp.status_code, transient=True)

            if idempotent and resp.status_code >= 500 and not challenge.blocked and has_next:
                last_resp = resp
                continue

            if resp.status_code < 400 and not challenge.blocked:
                if idx != start_idx:
                    with self._url_lock:
                        self._active_idx = idx
            return resp

        if last_resp is not None:
            return last_resp
        assert last_err is not None
        raise last_err

    def get_json(
        self,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        cache_key: str = "",
        cache_ttl_sec: float = 0.0,
    ) -> Any:
        """发送只读 GET 并解析 JSON（可选有界缓存 + Singleflight）。"""
        def _load() -> Any:
            resp = self.request("GET", path, params=params, headers=headers, idempotent=True)
            if resp.status_code >= 400:
                raise ProviderError(
                    self.provider_id,
                    f"HTTP_{resp.status_code}",
                    (resp.text or f"HTTP {resp.status_code}")[:260],
                    status_code=resp.status_code,
                    transient=resp.status_code >= 500,
                )
            try:
                return resp.json()
            except (ValueError, json.JSONDecodeError) as exc:
                raise ProviderError(
                    self.provider_id,
                    "INVALID_JSON",
                    f"响应非 JSON: {(resp.text or '')[:160]}",
                    status_code=resp.status_code,
                ) from exc

        if cache_key and cache_ttl_sec > 0:
            return self.cache.get_or_load(cache_key, cache_ttl_sec, _load)
        return _load()
