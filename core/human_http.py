# -*- coding: utf-8 -*-
"""统一拟人化安全 HTTP 传输与流量治理底座（SSOT，遵循 AGENTS.md 第八章全部铁律）。

核心职责：
1. 长连接会话池复用（Keep-Alive / HTTP/2）：按 `(pool_key, host, proxy_url)` 维护有界持久化
   `curl_cffi.Session(impersonate="chrome")` 与 `httpx.Client` 长连接池，彻底消除“一请求一 TLS 握手”；
   进程退出时通过 `atexit` 确定性释放全部连接句柄。
2. 进程级按域名串行节流 + 拟人抖动（HostTrafficGuard）：跨线程、跨模块对同一外部域名强制排队，
   叠加随机人类节奏抖动（杜绝同域并发轰炸与机械等间隔脉冲）。
3. 域名级共享风控冷却熔断（Circuit Breaker）：任一入口触发 429 限流或 403 WAF/ESA 拦截时，
   立即为该域名写入共享冷却窗口，冷却期内本进程所有模块直接 Fail-Fast 拒发，绝不把临时限流打成永久封 IP；
   不同域名故障域完全隔离互不连坐。
4. 有界只读 TTL 缓存 + Singleflight 并发合并（SharedReadCache）：多个调用同时查询同一只读资源时，
   只发出 1 次真实上游请求；绝不缓存失败与风控错误；写操作可按前缀精准失效。
"""
from __future__ import annotations

import atexit
from collections import deque
import copy
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
import random
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, TypeVar
from urllib.parse import urlsplit

import httpx

from core.config_loader import get_source_proxy_url
from core.http_contract import (
    CHROME_USER_AGENT,
    ChallengeInfo,
    HttpResponse,
    build_request_url,
    classify_transport_error,
    decode_html_bytes,
    detect_challenge,
)
from core.logging_utils import configure_named_logger, format_exc_summary, is_file_logging_disabled
from core.paths import DEFAULT_LOG_DIR
from core.runtime_io import atomic_write_json, should_write_runtime_artifact

logger = logging.getLogger("virtual_shop.human_http")

_SAFETY_LOG_MAX_BYTES = 3 * 1024 * 1024
_SAFETY_LOG_BACKUPS = 2
_RECENT_EVENTS_LOCK = threading.Lock()
_RECENT_EVENTS: deque[dict[str, Any]] = deque(maxlen=25)


def _get_http_safety_logger() -> Optional[logging.Logger]:
    """懒初始化精简高价值事件日志器 `logs/http_safety.log`（严格尊重无盘测试开关与自定义日志目录，正常 200 请求零写入）。"""
    if is_file_logging_disabled():
        return None
    raw_dir = os.environ.get("VIRTUAL_SHOP_LOG_DIR", "").strip()
    base_dir = Path(raw_dir).expanduser().resolve() if raw_dir else DEFAULT_LOG_DIR
    target = base_dir / "http_safety.log"
    if not should_write_runtime_artifact(target, base_dir):
        return None
    return configure_named_logger(
        "virtual_shop.http_safety",
        log_path=target,
        max_bytes=_SAFETY_LOG_MAX_BYTES,
        backup_count=_SAFETY_LOG_BACKUPS,
        level=logging.INFO,
        stream_level=logging.ERROR,
    )


def _emit_http_safety_event(
    event: str,
    host: str,
    detail: str,
    *,
    level: int = logging.WARNING,
    pool_key: str = "",
    path: str = "",
) -> None:
    """
    记录一条高价值 HTTP 复用/风控状态切换事件（仅在熔断、跨进程同步、退化、重试、换号清 Cookie、传输失败时触发）：
    - 绝不记录正常 200 OK，避免日志冗余杂乱；
    - 绝不输出任何 Cookie/Token/Query 敏感参数；
    - 同时写入内存环形缓冲供管理台实时查看。
    """
    clean_event = str(event or "INFO").strip().upper()
    clean_host = str(host or "-").strip().lower() or "-"
    clean_detail = str(detail or "").strip().replace("\r", " ").replace("\n", " ")[:220]
    clean_pool = str(pool_key or "").strip()[:48]
    clean_path = str(path or "").strip().split("?", 1)[0][:96]
    rec = {
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "pid": os.getpid(),
        "level": logging.getLevelName(level),
        "event": clean_event,
        "host": clean_host,
        "pool": clean_pool,
        "path": clean_path,
        "detail": clean_detail,
    }
    with _RECENT_EVENTS_LOCK:
        _RECENT_EVENTS.append(rec)

    slogger = _get_http_safety_logger()
    if slogger is not None:
        parts = [f"pid={rec['pid']}", clean_event, f"host={clean_host}"]
        if clean_pool:
            parts.append(f"pool={clean_pool}")
        if clean_path:
            parts.append(f"path={clean_path}")
        if clean_detail:
            parts.append(clean_detail)
        slogger.log(level, " | ".join(parts))


def get_recent_http_events(limit: int = 15) -> list[dict[str, Any]]:
    """返回最近的高价值 HTTP 异常/风控状态事件（最新在前，正常无事时为空列表）。"""
    n = max(1, min(int(limit or 15), 25))
    with _RECENT_EVENTS_LOCK:
        items = list(_RECENT_EVENTS)
    return list(reversed(items[-n:]))


def clear_recent_http_events() -> None:
    """测试清理用。"""
    with _RECENT_EVENTS_LOCK:
        _RECENT_EVENTS.clear()

T = TypeVar("T")

# 域名分级节流档位（最小基础间隔, 随机拟人抖动上限），均以秒计
_HIGH_SENSITIVITY_DOMAINS = ("16688.com.cn", "wzyp.cn", "ldxp.cn")
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}


def extract_host(url_or_host: str) -> str:
    """从完整 URL 或主机名提取小写 host（不含端口）。"""
    raw = str(url_or_host or "").strip()
    if not raw:
        return ""
    if "://" in raw:
        return (urlsplit(raw).hostname or "").strip().lower()
    return raw.split("@", 1)[0].split("/", 1)[0].split(":", 1)[0].strip().lower()


def _extract_proxy_tag(proxy_url: str) -> str:
    """将代理地址规范化为不含账密的安全出口标签（如 127.0.0.1:7892）；直连返回空串。"""
    raw = str(proxy_url or "").strip()
    if not raw:
        return ""
    if "://" in raw:
        parts = urlsplit(raw)
        h = (parts.hostname or "").strip().lower()
        if not h:
            return ""
        return f"{h}:{parts.port}" if parts.port else h
    return raw.split("@")[-1].split("/", 1)[0].strip().lower()


def make_traffic_scope_key(url_or_host: str, proxy_url: str = "") -> str:
    """
    构造按 `(目标域名, 出口通道)` 隔离的流量治理键：
    - 直连：`"wzyp.cn"`
    - 独立代理：`"wzyp.cn@127.0.0.1:7892"`（切换新出口 IP 后立刻脱离旧 IP 的风控冷却窗口）
    """
    host = extract_host(url_or_host)
    if not host:
        return ""
    ptag = _extract_proxy_tag(proxy_url)
    return f"{host}@{ptag}" if ptag else host


def is_local_host(host: str) -> bool:
    h = extract_host(host)
    return not h or h in _LOCAL_HOSTS


def is_high_sensitivity_host(host: str) -> bool:
    """判定目标域名是否属于高敏核心发卡/收款平台（16688 / 链动小铺，采用最高强度拟人与冷却保护）。"""
    h = extract_host(host)
    return bool(h) and any(h == dom or h.endswith("." + dom) for dom in _HIGH_SENSITIVITY_DOMAINS)


def resolve_pacing_for_host(host: str) -> tuple[float, float]:
    """
    按目标域名敏感等级返回 (min_interval_sec, max_jitter_sec)：
    - 本地回环：0s（不拖慢本地测试与本机 PayBox）
    - 高敏卡网/带 ESA WAF 站点（16688 / 链动）：0.65s ~ 1.20s 拟人间隔
    - 常规外部 API 站点（ACG-Faka / 独角数卡 / WxPusher）：0.25s ~ 0.45s
    """
    h = extract_host(host)
    if is_local_host(h):
        return 0.0, 0.0
    if is_high_sensitivity_host(h):
        return 0.65, 0.55
    return 0.25, 0.20


# WAF / CDN / 负载均衡层动态 Cookie 名白名单前缀：即使调用方重新登录更换了业务 Cookie，
# 也应继续保留服务端下发的风控/粘性令牌，避免触发阿里云 ESA 重新挑战。
_WAF_COOKIE_EXACT = frozenset({"acw_tc", "acw_sc__v2", "cdn_sec_tc", "cf_clearance", "__cf_bm"})
_WAF_COOKIE_PREFIXES = ("server_session_", "acw_", "cdn_sec_")


def _is_waf_or_lb_cookie(name: str) -> bool:
    low = str(name or "").strip().lower()
    return low in _WAF_COOKIE_EXACT or any(low.startswith(p) for p in _WAF_COOKIE_PREFIXES)


def _parse_cookie_header(raw_cookie: str) -> dict[str, str]:
    """将 HTTP Cookie 请求头安全拆分为保序的 `{name: value}` 映射。"""
    out: dict[str, str] = {}
    for part in str(raw_cookie or "").split(";"):
        chunk = part.strip()
        if not chunk or "=" not in chunk:
            continue
        k, v = chunk.split("=", 1)
        key = k.strip()
        if key:
            out[key] = v.strip()
    return out


def _format_cookie_header(cookies: Mapping[str, str]) -> str:
    return "; ".join(f"{k}={v}" for k, v in cookies.items() if str(k).strip())


def _extract_set_cookie_updates(raw_resp: Any, resp_headers: Mapping[str, str]) -> list[tuple[str, Optional[str]]]:
    """
    提取响应中全部 `Set-Cookie` 指令（支持同名多行 Header），返回 `[(name, value_or_None_if_deleted), ...]`。
    说明：当服务端返回 `Max-Age=0` 或负值时返回 `(name, None)` 以同步删除失效 Cookie。
    """
    lines: list[str] = []
    raw_hdrs = getattr(raw_resp, "headers", None)
    if raw_hdrs is not None and hasattr(raw_hdrs, "get_list"):
        try:
            lines = [str(x) for x in (raw_hdrs.get_list("set-cookie") or []) if x]
        except Exception:
            lines = []
    if not lines:
        for k, v in (resp_headers or {}).items():
            if str(k).lower() == "set-cookie" and v:
                lines.append(str(v))

    updates: list[tuple[str, Optional[str]]] = []
    for line in lines:
        parts = [p.strip() for p in line.split(";") if p.strip()]
        if not parts or "=" not in parts[0]:
            continue
        name, val = parts[0].split("=", 1)
        name = name.strip()
        val = val.strip()
        if not name:
            continue
        expired = False
        for attr in parts[1:]:
            if "=" in attr:
                ak, av = attr.split("=", 1)
                if ak.strip().lower() == "max-age":
                    try:
                        if int(av.strip()) <= 0:
                            expired = True
                    except ValueError:
                        pass
        updates.append((name, None if expired else val))
    return updates


def build_browser_headers(
    url: str,
    *,
    referer: str = "",
    extra: Optional[Mapping[str, str]] = None,
    is_json_api: bool = True,
    for_curl_cffi: bool = False,
    method: str = "POST",
) -> dict[str, Any]:
    """
    构造与 Chrome TLS 指纹一致的拟真浏览器请求头，严禁暴露脚本特征 UA。
    - `for_curl_cffi=True`（实证关键修复）：不强行覆盖 `User-Agent`，避免 `curl_cffi` 原生
      `sec-ch-ua`/`sec-ch-ua-platform`（Chrome 146/macOS）与硬编码 Chrome/131 Windows UA 自相矛盾；
      同时对 XHR/JSON 接口显式剥离仅属于页面导航的 `Sec-Fetch-User` 与 `Upgrade-Insecure-Requests`；
    - 仅在 JSON/CORS 或非 `GET/HEAD` 请求时附带 `Origin:`，普通浏览器 `GET` 页面导航不发多余 `Origin:` 头。
    """
    parts = urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else ""
    verb = str(method or "POST").strip().upper()
    headers: dict[str, Any] = {
        "Accept": "application/json, text/plain, */*" if is_json_api else "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
    }
    if not for_curl_cffi:
        headers["User-Agent"] = CHROME_USER_AGENT
    if is_json_api:
        headers["Sec-Fetch-Site"] = "same-origin"
        headers["Sec-Fetch-Mode"] = "cors"
        headers["Sec-Fetch-Dest"] = "empty"
        if for_curl_cffi:
            # 实证：curl_cffi impersonate="chrome" 默认附带页面导航头，XHR/fetch POST 必须显式置 None 移除
            headers["Sec-Fetch-User"] = None
            headers["Upgrade-Insecure-Requests"] = None
    if origin:
        if is_json_api or verb not in ("GET", "HEAD"):
            headers["Origin"] = origin
        headers["Referer"] = referer or f"{origin}/"
    if extra:
        lower_map = {k.lower(): k for k in list(headers.keys())}
        for k, v in extra.items():
            if v is None:
                continue
            prev = lower_map.get(str(k).lower())
            if prev and prev != k:
                headers.pop(prev, None)
            headers[str(k)] = str(v)
            lower_map[str(k).lower()] = str(k)
    return headers


class HostCooldownError(RuntimeError):
    """目标域名处于风控保护冷却期（本地 Fail-Fast 拦截，未发出任何网络包）。"""

    def __init__(self, host: str, remaining_seconds: float, reason: str = "") -> None:
        self.host = host
        self.remaining_seconds = max(1, int(round(remaining_seconds)))
        self.reason = reason or "风控限流保护"
        super().__init__(
            f"[{host}] 处于反风控保护冷却期（剩余约 {self.remaining_seconds} 秒，原因：{self.reason}），"
            "已自动阻止重复请求以防 IP 封锁"
        )


@dataclass
class _HostState:
    next_allowed_mono: float = 0.0
    cooldown_until_mono: float = 0.0
    cooldown_reason: str = ""
    strikes: int = 0
    total_requests: int = 0
    blocked_by_cooldown: int = 0
    last_tripped_epoch: float = 0.0
    cooldown_block_logged_until: float = 0.0
    cooldown_window_blocks: int = 0


def _resolve_default_cooldown_file() -> Optional[Path]:
    """解析跨进程共享风控冷却状态文件路径（尊重测试无盘模式与显式环境变量覆写）。"""
    raw = os.environ.get("VIRTUAL_SHOP_HTTP_COOLDOWN_FILE", "").strip()
    if raw:
        if raw.lower() in ("-", "none", "null", "off", "false"):
            return None
        return Path(raw).expanduser().resolve()
    target = DEFAULT_LOG_DIR / "runtime" / "host_cooldowns.json"
    if not should_write_runtime_artifact(target, DEFAULT_LOG_DIR):
        return None
    return target


class HostTrafficGuard:
    """
    按 `(目标域名, 出口代理)` 串行拟人节流与风控熔断冷却表（不同域名、不同出口 IP 故障域完全隔离）。
    支持通过原子 JSON 文件跨进程同步 403/429 冷却与人工清除事件（零跨平台文件锁依赖）。
    """

    def __init__(self, *, cooldown_state_path: Optional[Path | str] = None) -> None:
        self._lock = threading.Lock()
        self._hosts: dict[str, _HostState] = {}
        self._state_path: Optional[Path] = Path(cooldown_state_path) if cooldown_state_path else None
        self._last_disk_sig: tuple[int, int] = (-1, -1)

    def _read_disk_entries(self, path: Path) -> dict[str, dict[str, Any]]:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        if not isinstance(raw, dict):
            return {}
        out: dict[str, dict[str, Any]] = {}
        for k, v in raw.items():
            if isinstance(k, str) and isinstance(v, dict):
                out[k.strip().lower()] = v
        return out

    def _sync_from_disk_locked(self, now_mono: float, now_epoch: float) -> None:
        """O(1) stat 检查跨进程冷却文件变化，双向同步新增冷却与跨进程人工清除。"""
        path = self._state_path
        if path is None:
            return
        try:
            st = path.stat()
            sig = (int(st.st_mtime_ns), int(st.st_size))
        except OSError:
            self._last_disk_sig = (-1, -1)
            return
        if sig == self._last_disk_sig:
            return
        self._last_disk_sig = sig
        entries = self._read_disk_entries(path)
        for scope_key, rec in entries.items():
            if is_local_host(scope_key):
                continue
            try:
                until_ep = float(rec.get("until_epoch") or 0.0)
                cleared_ep = float(rec.get("cleared_at") or 0.0)
                updated_ep = float(rec.get("updated_at") or 0.0)
            except (TypeError, ValueError):
                continue
            if cleared_ep > 0.0 and until_ep <= now_epoch:
                hst = self._hosts.get(scope_key)
                if hst is not None and cleared_ep > hst.last_tripped_epoch:
                    hst.cooldown_until_mono = 0.0
                    hst.cooldown_reason = ""
                    hst.strikes = 0
                continue
            rem = until_ep - now_epoch
            if rem <= 0.5:
                continue
            # 防止异常超大脏值永久锁死（单次冷却上限 30 分钟）
            rem = min(rem, 1800.0)
            target_mono = now_mono + rem
            hst = self._state(scope_key)
            if target_mono > hst.cooldown_until_mono:
                hst.cooldown_until_mono = target_mono
                hst.cooldown_reason = str(rec.get("reason") or "跨进程同步风控冷却").strip()
                hst.last_tripped_epoch = max(hst.last_tripped_epoch, updated_ep or now_epoch)
                try:
                    hst.strikes = max(hst.strikes, int(rec.get("strikes") or 1))
                except (TypeError, ValueError):
                    hst.strikes = max(hst.strikes, 1)
                src_pid = rec.get("pid")
                if src_pid and int(src_pid) != os.getpid():
                    _emit_http_safety_event(
                        "COOLDOWN_SYNC",
                        scope_key,
                        f"接收进程 pid={src_pid} 的风控冷却保护 剩{int(round(rem))}s（第{hst.strikes}次）：{hst.cooldown_reason}",
                        level=logging.WARNING,
                    )

    def _persist_scope_to_disk_locked(
        self,
        scope_key: str,
        *,
        until_epoch: Optional[float],
        reason: str = "",
        strikes: int = 0,
        now_epoch: float,
    ) -> float:
        """按原子读改写更新单个隔离键的跨进程冷却/清除记录，绝不覆盖其他进程的活跃条目。"""
        path = self._state_path
        if path is None:
            return now_epoch
        entries = self._read_disk_entries(path) if path.exists() else {}
        cleaned: dict[str, dict[str, Any]] = {}
        for k, rec in entries.items():
            try:
                ep = float(rec.get("until_epoch") or 0.0)
                cl = float(rec.get("cleared_at") or 0.0)
            except (TypeError, ValueError):
                continue
            if (ep > now_epoch or (cl > 0.0 and (now_epoch - cl) < 1800.0)) and len(cleaned) < 128:
                cleaned[k] = rec

        prev_rec = cleaned.get(scope_key) or {}
        try:
            prev_updated = float(prev_rec.get("updated_at") or 0.0)
        except (TypeError, ValueError):
            prev_updated = 0.0
        stamp = round(max(now_epoch, prev_updated + 0.001), 4)

        if until_epoch is not None and until_epoch > now_epoch:
            try:
                prev_ep = float(prev_rec.get("until_epoch") or 0.0)
            except (TypeError, ValueError):
                prev_ep = 0.0
            cleaned[scope_key] = {
                "until_epoch": round(max(prev_ep, until_epoch), 3),
                "reason": str(reason or "风控限流保护").strip(),
                "strikes": max(1, int(strikes or 1)),
                "pid": os.getpid(),
                "updated_at": stamp,
            }
        else:
            cleaned[scope_key] = {
                "until_epoch": 0.0,
                "cleared_at": stamp,
                "pid": os.getpid(),
                "updated_at": stamp,
            }

        try:
            atomic_write_json(path, cleaned, indent=2)
            st = path.stat()
            self._last_disk_sig = (int(st.st_mtime_ns), int(st.st_size))
        except Exception as exc:
            logger.debug("[human_http] 写入跨进程冷却文件失败（已忽略，不影响内存熔断）: %s", exc)
        return stamp

    def _state(self, scope_key: str) -> _HostState:
        k = str(scope_key or "").strip().lower()
        if len(self._hosts) > 256 and k not in self._hosts:
            stale = [sk for sk, v in self._hosts.items() if v.cooldown_until_mono <= time.monotonic()]
            for sk in stale[:64]:
                self._hosts.pop(sk, None)
        st = self._hosts.get(k)
        if st is None:
            st = _HostState()
            self._hosts[k] = st
        return st

    def check_cooldown(self, url_or_host: str, *, proxy_url: str = "") -> Optional[HostCooldownError]:
        """只读检查目标 `(域名, 出口代理)` 是否处于冷却期（含跨进程同步）；在冷却期返回异常但不发包。"""
        host = extract_host(url_or_host)
        if is_local_host(host):
            return None
        scope = make_traffic_scope_key(host, proxy_url)
        now = time.monotonic()
        now_ep = time.time()
        with self._lock:
            self._sync_from_disk_locked(now, now_ep)
            st = self._hosts.get(scope)
            if st is None or st.cooldown_until_mono <= now:
                return None
            rem = st.cooldown_until_mono - now
            st.blocked_by_cooldown += 1
            st.cooldown_window_blocks += 1
            if st.cooldown_block_logged_until < st.cooldown_until_mono - 0.5:
                st.cooldown_block_logged_until = st.cooldown_until_mono
                _emit_http_safety_event(
                    "COOLDOWN_BLOCK",
                    scope,
                    f"本地冷却拦截（本窗口首次记录，后续同类拦截合并计数）：剩{int(round(rem))}s，原因={st.cooldown_reason}",
                    level=logging.INFO,
                )
            return HostCooldownError(host, rem, st.cooldown_reason)

    def wait_turn(
        self,
        url_or_host: str,
        *,
        proxy_url: str = "",
        min_interval: Optional[float] = None,
        max_jitter: Optional[float] = None,
        respect_cooldown: bool = True,
    ) -> float:
        """
        为当前线程原子预约该 `(域名, 出口代理)` 的下一个拟人发包时间槽：
        - 若处于风控冷却期（含跨进程同步）且 respect_cooldown=True，立即抛出 HostCooldownError（零发包）；
        - 并发到达同一域名的多条线程自动排成带随机抖动的拟人队列，彻底杜绝瞬时脉冲。
        """
        host = extract_host(url_or_host)
        if is_local_host(host):
            return 0.0
        scope = make_traffic_scope_key(host, proxy_url)

        base_iv, base_jit = resolve_pacing_for_host(host)
        iv = base_iv if min_interval is None else max(0.0, float(min_interval))
        jit = base_jit if max_jitter is None else max(0.0, float(max_jitter))

        with self._lock:
            now = time.monotonic()
            now_ep = time.time()
            if respect_cooldown:
                self._sync_from_disk_locked(now, now_ep)
            st = self._state(scope)
            if respect_cooldown and st.cooldown_until_mono > now:
                rem = st.cooldown_until_mono - now
                st.blocked_by_cooldown += 1
                st.cooldown_window_blocks += 1
                if st.cooldown_block_logged_until < st.cooldown_until_mono - 0.5:
                    st.cooldown_block_logged_until = st.cooldown_until_mono
                    _emit_http_safety_event(
                        "COOLDOWN_BLOCK",
                        scope,
                        f"本地冷却拦截（本窗口首次记录，后续同类拦截合并计数）：剩{int(round(rem))}s，原因={st.cooldown_reason}",
                        level=logging.INFO,
                    )
                raise HostCooldownError(host, rem, st.cooldown_reason)

            slot = max(now, st.next_allowed_mono)
            step = iv + (random.uniform(0.0, jit) if jit > 0 else 0.0)
            st.next_allowed_mono = slot + step
            st.total_requests += 1
            wait_sec = max(0.0, slot - now)

        if wait_sec > 0:
            time.sleep(wait_sec)
        return wait_sec

    def record_success(self, url_or_host: str, *, proxy_url: str = "") -> None:
        """正常 2xx 干净响应后清零连续风控计数。"""
        host = extract_host(url_or_host)
        if is_local_host(host):
            return
        scope = make_traffic_scope_key(host, proxy_url)
        with self._lock:
            st = self._hosts.get(scope)
            if st is not None:
                st.strikes = 0

    def trip_cooldown(
        self,
        url_or_host: str,
        *,
        proxy_url: str = "",
        kind: str = "waf_403",
        reason: str = "",
        base_seconds: Optional[float] = None,
    ) -> float:
        """命中 429 限流或 403 WAF/人机验证时立即触发指数退避冷却，并原子同步至跨进程状态文件。"""
        host = extract_host(url_or_host)
        if is_local_host(host):
            return 0.0
        scope = make_traffic_scope_key(host, proxy_url)
        now = time.monotonic()
        now_ep = time.time()
        with self._lock:
            self._sync_from_disk_locked(now, now_ep)
            st = self._state(scope)
            st.strikes += 1
            if base_seconds is not None:
                duration = max(5.0, float(base_seconds))
            elif kind == "rate_429":
                if is_high_sensitivity_host(host):
                    # 高敏核心站（16688 / 链动）严格保护：20s -> 60s -> 180s
                    duration = min(180.0, 20.0 * (3 ** min(st.strikes - 1, 2)))
                else:
                    # 独立常规比价/货源小站按域名隔离且不过度严苛：6s -> 20s -> 60s
                    duration = (6.0, 20.0, 60.0)[min(st.strikes - 1, 2)]
            else:
                if is_high_sensitivity_host(host):
                    # 高敏核心站 403 WAF / ESA / CAPTCHA：5 分钟 -> 10 分钟 -> 15 分钟
                    duration = min(900.0, 300.0 * min(st.strikes, 3))
                else:
                    # 独立常规小站 403/CF 挑战：2 分钟 -> 5 分钟 -> 10 分钟（迅速停手但不过度长锁）
                    duration = (120.0, 300.0, 600.0)[min(st.strikes - 1, 2)]
            st.cooldown_until_mono = max(st.cooldown_until_mono, now + duration)
            st.cooldown_reason = str(reason or kind).strip()
            stamp = self._persist_scope_to_disk_locked(
                scope,
                until_epoch=now_ep + (st.cooldown_until_mono - now),
                reason=st.cooldown_reason,
                strikes=st.strikes,
                now_epoch=now_ep,
            )
            st.last_tripped_epoch = max(st.last_tripped_epoch, stamp)
            st.cooldown_window_blocks = 0
            logger.warning(
                "[human_http] %s 触发 %s 冷却保护 %.0fs（连续第 %d 次，已跨进程同步）：%s",
                scope,
                kind,
                duration,
                st.strikes,
                st.cooldown_reason,
            )
            _emit_http_safety_event(
                "COOLDOWN_TRIP",
                scope,
                f"触发 {kind} 冷却 {int(round(duration))}s（第{st.strikes}次，已跨进程同步）：{st.cooldown_reason}",
                level=logging.WARNING,
            )
            return duration

    def observe_response(
        self,
        url_or_host: str,
        status_code: int,
        headers: Optional[Mapping[str, str]],
        text: str,
        *,
        proxy_url: str = "",
    ) -> ChallengeInfo:
        """
        全仓统一的响应风控观测与自动熔断入口（SSOT）：
        - 识别 429 / Tengine 频控 / 403 WAF / 521 / 503 挑战并自动触发对应 `(host, proxy)` 冷却；
        - 正常 2xx 干净响应自动清零连续打击计数；返回标准 `ChallengeInfo`。
        """
        challenge = detect_challenge(status_code, headers, text)
        host = extract_host(url_or_host)
        if is_local_host(host):
            return challenge
        path = urlsplit(str(url_or_host)).path if "://" in str(url_or_host) else ""
        hdrs_low = {str(k).lower(): str(v).lower() for k, v in (headers or {}).items()}
        is_tengine_rl = status_code == 403 and "ratelimit" in hdrs_low.get("x-tengine-error", "")
        if status_code == 429 or is_tengine_rl:
            self.trip_cooldown(
                host,
                proxy_url=proxy_url,
                kind="rate_429",
                reason=f"HTTP {status_code} 频控 ({path or host})",
            )
        elif challenge.blocked:
            # 覆盖 403/503/521 及 HTTP 200 阿里云 WAF/JS 验证挑战页，确保全进程即时同步冷却
            self.trip_cooldown(
                host,
                proxy_url=proxy_url,
                kind=challenge.blocker_type or "waf_403",
                reason=challenge.detail or f"HTTP {status_code} WAF 拦截",
            )
        elif status_code == 403 and not (text or "").lstrip().startswith("{"):
            self.trip_cooldown(
                host,
                proxy_url=proxy_url,
                kind="waf_403",
                reason=f"HTTP 403 非 JSON 拦截 ({path or host})",
            )
        elif 200 <= status_code < 300 and not challenge.blocked:
            self.record_success(host, proxy_url=proxy_url)
        return challenge

    def clear_cooldown(self, url_or_host: str, *, proxy_url: str = "") -> None:
        host = extract_host(url_or_host)
        scope = make_traffic_scope_key(host, proxy_url)
        now_ep = time.time()
        with self._lock:
            st = self._hosts.get(scope)
            suppressed = 0
            if st is not None:
                suppressed = int(st.cooldown_window_blocks or 0)
                st.cooldown_until_mono = 0.0
                st.cooldown_reason = ""
                st.strikes = 0
                st.cooldown_block_logged_until = 0.0
                st.cooldown_window_blocks = 0
            self._persist_scope_to_disk_locked(scope, until_epoch=None, now_epoch=now_ep)
        if not is_local_host(host):
            _emit_http_safety_event(
                "COOLDOWN_CLEAR",
                scope,
                f"冷却已清除（本窗口共拦截 {suppressed} 次冗余请求）",
                level=logging.INFO,
            )

    def reset_all(self, *, clear_disk: bool = False) -> None:
        """测试隔离重置用。"""
        with self._lock:
            self._hosts.clear()
            self._last_disk_sig = (-1, -1)
            if clear_disk and self._state_path is not None:
                try:
                    if self._state_path.exists():
                        self._state_path.unlink()
                except OSError:
                    pass

    def snapshot(self) -> dict[str, Any]:
        now = time.monotonic()
        now_ep = time.time()
        active_cooldowns: list[dict[str, Any]] = []
        total_reqs = 0
        total_blocked = 0
        with self._lock:
            self._sync_from_disk_locked(now, now_ep)
            for scope, st in self._hosts.items():
                total_reqs += st.total_requests
                total_blocked += st.blocked_by_cooldown
                if st.cooldown_until_mono > now:
                    active_cooldowns.append(
                        {
                            "host": extract_host(scope),
                            "scope": scope,
                            "remaining_seconds": int(round(st.cooldown_until_mono - now)),
                            "reason": st.cooldown_reason,
                            "strikes": st.strikes,
                        }
                    )
        return {
            "tracked_hosts": len(self._hosts),
            "total_requests": total_reqs,
            "blocked_by_cooldown": total_blocked,
            "cross_process_sync": self._state_path is not None,
            "active_cooldowns": active_cooldowns,
        }


class SharedReadCache:
    """
    有界只读 TTL 缓存 + Singleflight 并发合并器：
    - 相同 cache_key 在 TTL 内直接命中内存返回（0 外部网络请求）；
    - 多线程同时穿透同一 cache_key 时，仅放行 1 个线程发真实请求，其余线程复用其结果；
    - 绝不缓存失败响应（由 `should_cache` 显式判定）。
    """

    def __init__(self, *, max_entries: int = 256) -> None:
        self._max_entries = max(32, int(max_entries))
        self._lock = threading.Lock()
        self._entries: dict[str, tuple[float, Any]] = {}
        self._inflight: dict[str, threading.Event] = {}
        self._hits = 0
        self._misses = 0
        self._coalesced = 0

    def get(self, key: str) -> tuple[bool, Any]:
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and entry[0] > now:
                self._hits += 1
                return True, copy.deepcopy(entry[1])
            if entry is not None:
                self._entries.pop(key, None)
        return False, None

    def set(self, key: str, value: Any, ttl_seconds: float) -> None:
        ttl = max(0.0, float(ttl_seconds))
        if ttl <= 0:
            return
        now = time.monotonic()
        with self._lock:
            if len(self._entries) >= self._max_entries and key not in self._entries:
                expired = [k for k, (exp, _) in self._entries.items() if exp <= now]
                for k in expired:
                    self._entries.pop(k, None)
                if len(self._entries) >= self._max_entries:
                    oldest_key = min(self._entries.items(), key=lambda kv: kv[1][0])[0]
                    self._entries.pop(oldest_key, None)
            self._entries[key] = (now + ttl, copy.deepcopy(value))

    def get_or_fetch(
        self,
        key: str,
        *,
        ttl_seconds: float,
        fetch_fn: Callable[[], T],
        should_cache: Optional[Callable[[T], bool]] = None,
        force_refresh: bool = False,
    ) -> T:
        if not force_refresh:
            hit, val = self.get(key)
            if hit:
                return val

        # Singleflight：若已有同 key 请求在途，短暂等待后直接复用其新鲜结果
        wait_ev: Optional[threading.Event] = None
        my_ev: Optional[threading.Event] = None
        with self._lock:
            if not force_refresh:
                entry = self._entries.get(key)
                if entry is not None and entry[0] > time.monotonic():
                    self._hits += 1
                    return copy.deepcopy(entry[1])
            existing_ev = self._inflight.get(key)
            if existing_ev is not None and not force_refresh:
                wait_ev = existing_ev
                self._coalesced += 1
            else:
                my_ev = threading.Event()
                self._inflight[key] = my_ev
                self._misses += 1

        if wait_ev is not None:
            wait_ev.wait(timeout=20.0)
            hit, val = self.get(key)
            if hit:
                return val
            return fetch_fn()

        try:
            result = fetch_fn()
            if ttl_seconds > 0 and (should_cache is None or should_cache(result)):
                self.set(key, result, ttl_seconds)
            return result
        finally:
            with self._lock:
                if self._inflight.get(key) is my_ev:
                    self._inflight.pop(key, None)
            if my_ev is not None:
                my_ev.set()

    def invalidate_prefix(self, prefix: str) -> int:
        p = str(prefix or "")
        with self._lock:
            victims = [k for k in self._entries if k.startswith(p)]
            for k in victims:
                self._entries.pop(k, None)
            return len(victims)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._hits = 0
            self._misses = 0
            self._coalesced = 0

    def snapshot(self) -> dict[str, int]:
        now = time.monotonic()
        with self._lock:
            live = sum(1 for exp, _ in self._entries.values() if exp > now)
            return {
                "live_entries": live,
                "hits": self._hits,
                "misses": self._misses,
                "coalesced": self._coalesced,
            }


@dataclass
class _HostHttpMetrics:
    requests: int = 0
    new_connects: int = 0
    reused_connects: int = 0
    retries: int = 0
    errors: int = 0
    challenges: int = 0
    cooldown_skips: int = 0
    cookie_updates: int = 0
    cookie_switches: int = 0


def _compute_reuse_rate(requests: int, reused: int, new_connects: int) -> Optional[float]:
    measured = reused + new_connects
    if measured <= 0:
        return None
    if requests <= 1 and new_connects <= 1 and reused == 0:
        return 100.0
    return round((reused / measured) * 100.0, 1)


def _extract_curl_num_connects(raw_resp: Any) -> Optional[int]:
    """从 curl_cffi Response.infos 提取真实 libcurl 新建 TCP/TLS 连接次数（0 = 复用旧长连接，>=1 = 新握手）。"""
    infos = getattr(raw_resp, "infos", None)
    if not isinstance(infos, Mapping) or not infos:
        return None
    for k, v in infos.items():
        name = getattr(k, "name", str(k))
        if "NUM_CONNECTS" in str(name).upper():
            try:
                return max(0, int(v))
            except (TypeError, ValueError):
                return None
    return None


@dataclass
class _PooledCurlSession:
    session: Any
    lock: threading.RLock
    last_used_mono: float
    # host -> {cookie_name: cookie_value}：保存服务端通过 Set-Cookie 动态下发的 acw_tc / cdn_sec_tc / server_session_* 等令牌
    host_cookies: dict[str, dict[str, str]] = field(default_factory=dict)
    # host -> 调用方静态 Cookie 摘要，检测用户重新登录换号时及时清理旧业务 Cookie（保留 WAF 令牌）
    caller_cookie_sigs: dict[str, str] = field(default_factory=dict)

    def merge_cookie_header(self, host: str, headers: dict[str, Any]) -> bool:
        """
        单一 Cookie 真源合并（配合 curl_cffi `discard_cookies=True`，彻底消除双份 `Cookie:` 请求头 Bug）：
        - libcurl 内部 CookieJar 全程禁用，所有动态 Set-Cookie 与静态登录 Cookie 均在此合并为严格 0 或 1 条 `Cookie:` 头；
        - 未登录公开调用：自动将本会话已收到的 `acw_tc` / `cdn_sec_tc` / `server_session_*` 拼成唯一 `Cookie:` 头发出；
        - 登录态调用：将服务端动态下发的最新 Cookie 覆盖到调用方静态 Cookie 上；若调用方换号重登，保留 WAF 令牌并刷新业务 Cookie。
        返回 True 表示发生了调用方换号/刷新静态 Cookie 并清除了旧业务 Cookie。
        """
        cookie_key = next((k for k in headers.keys() if str(k).lower() == "cookie"), None)
        raw_caller = str(headers.get(cookie_key) or "").strip() if cookie_key is not None else ""
        if cookie_key is not None and not raw_caller:
            headers.pop(cookie_key, None)
            cookie_key = None

        dyn = self.host_cookies.get(host)
        if not raw_caller:
            if dyn:
                headers["Cookie"] = _format_cookie_header(dyn)
            return False

        switched = False
        sig = hashlib.sha1(raw_caller.encode("utf-8", errors="ignore")).hexdigest()[:16]
        prev_sig = self.caller_cookie_sigs.get(host)
        if prev_sig is not None and prev_sig != sig and dyn:
            # 调用方换了新登录 Cookie：仅保留 WAF/CDN/负载均衡 Cookie，释放旧登录态 Cookie
            self.host_cookies[host] = {k: v for k, v in dyn.items() if _is_waf_or_lb_cookie(k)}
            dyn = self.host_cookies[host]
            switched = True
        self.caller_cookie_sigs[host] = sig

        merged = _parse_cookie_header(raw_caller)
        if dyn:
            merged.update(dyn)
        headers[cookie_key or "Cookie"] = _format_cookie_header(merged)
        return switched

    def record_response_cookies(self, host: str, raw_resp: Any, resp_headers: Mapping[str, str]) -> int:
        updates = _extract_set_cookie_updates(raw_resp, resp_headers)
        if not updates or not host:
            return 0
        if len(self.host_cookies) >= 64 and host not in self.host_cookies:
            first_host = next(iter(self.host_cookies))
            self.host_cookies.pop(first_host, None)
        jar = self.host_cookies.setdefault(host, {})
        for name, val in updates:
            if val is None:
                jar.pop(name, None)
            else:
                if len(jar) >= 64 and name not in jar:
                    jar.pop(next(iter(jar)), None)
                jar[name] = val
        return len(updates)


@dataclass
class _PooledHttpxClient:
    client: httpx.Client
    last_used_mono: float


class HumanSessionPool:
    """
    进程级长连接会话池（Keep-Alive / HTTP/2 复用，按 pool_key 严格隔离账号与 Cookie）：
    - 优先复用 `curl_cffi.Session(impersonate="chrome")`（同时具备真 Chrome TLS 指纹、HTTP/2 单连接复用与动态 WAF Cookie 续存）；
    - 对纯 API / 本地服务提供有界 `httpx.Client` 长连接池；
    - 空闲 40 分钟（2400s）内保留会话与动态风控 Cookie（覆盖 25 分钟温和保活周期，且不发任何无意义假心跳）；
      底层 TCP 遇服务端空闲断连时由 libcurl 在下次真实请求时自动无感重连；进程退出时 `atexit` 确定性关闭释放。
    """

    def __init__(self, *, max_sessions: int = 64, idle_ttl_seconds: float = 2400.0) -> None:
        self._max_sessions = max(4, int(max_sessions))
        self._idle_ttl = max(30.0, float(idle_ttl_seconds))
        self._lock = threading.Lock()
        self._curl_pool: dict[tuple[str, str], _PooledCurlSession] = {}
        self._httpx_pool: dict[tuple[str, str], _PooledHttpxClient] = {}
        self._metrics_by_host: dict[str, _HostHttpMetrics] = {}
        self._sessions_created = 0
        self._sessions_evicted = 0

    def _host_metric_locked(self, host: str) -> _HostHttpMetrics:
        h = extract_host(host) or "_unknown"
        if len(self._metrics_by_host) >= 256 and h not in self._metrics_by_host:
            first_h = next(iter(self._metrics_by_host))
            self._metrics_by_host.pop(first_h, None)
        m = self._metrics_by_host.get(h)
        if m is None:
            m = _HostHttpMetrics()
            self._metrics_by_host[h] = m
        return m

    def _record_host_metric(
        self,
        host: str,
        *,
        requests: int = 0,
        new_connects: int = 0,
        reused_connects: int = 0,
        retries: int = 0,
        errors: int = 0,
        challenges: int = 0,
        cooldown_skips: int = 0,
        cookie_updates: int = 0,
        cookie_switches: int = 0,
    ) -> None:
        with self._lock:
            m = self._host_metric_locked(host)
            m.requests += requests
            m.new_connects += new_connects
            m.reused_connects += reused_connects
            m.retries += retries
            m.errors += errors
            m.challenges += challenges
            m.cooldown_skips += cooldown_skips
            m.cookie_updates += cookie_updates
            m.cookie_switches += cookie_switches

    def _evict_idle_locked(self) -> None:
        now = time.monotonic()
        stale_curl = [k for k, v in self._curl_pool.items() if (now - v.last_used_mono) > self._idle_ttl]
        for k in stale_curl:
            ent = self._curl_pool.pop(k, None)
            if ent is not None:
                self._sessions_evicted += 1
                try:
                    ent.session.close()
                except Exception:
                    pass
        stale_httpx = [k for k, v in self._httpx_pool.items() if (now - v.last_used_mono) > self._idle_ttl]
        for k in stale_httpx:
            ent = self._httpx_pool.pop(k, None)
            if ent is not None:
                self._sessions_evicted += 1
                try:
                    ent.client.close()
                except Exception:
                    pass

    def _get_curl_entry(self, pool_key: str, proxy_url: str) -> Optional[_PooledCurlSession]:
        try:
            from curl_cffi import requests as curl_requests  # type: ignore[import-not-found]
        except Exception:
            return None
        try:
            from curl_cffi.const import CurlInfo  # type: ignore[import-not-found]
            curl_infos: list[Any] = [CurlInfo.NUM_CONNECTS]
        except Exception:
            curl_infos = []

        key = (str(pool_key or "default"), str(proxy_url or ""))
        now = time.monotonic()
        with self._lock:
            self._evict_idle_locked()
            ent = self._curl_pool.get(key)
            if ent is not None:
                ent.last_used_mono = now
                return ent
            if len(self._curl_pool) >= self._max_sessions:
                oldest_k = min(self._curl_pool.items(), key=lambda kv: kv[1].last_used_mono)[0]
                old = self._curl_pool.pop(oldest_k, None)
                if old is not None:
                    self._sessions_evicted += 1
                    try:
                        old.session.close()
                    except Exception:
                        pass
            try:
                sess = curl_requests.Session(impersonate="chrome", curl_infos=curl_infos, trust_env=False)
            except TypeError:
                sess = curl_requests.Session(impersonate="chrome", trust_env=False)
            self._sessions_created += 1
            ent = _PooledCurlSession(session=sess, lock=threading.RLock(), last_used_mono=now)
            self._curl_pool[key] = ent
            return ent

    def get_httpx_client(self, pool_key: str, *, proxy_url: str = "", timeout: float = 15.0) -> httpx.Client:
        """获取或复用持久 Keep-Alive `httpx.Client`（自动携带 Chrome UA 与 HTTP Keep-Alive 池）。"""
        key = (str(pool_key or "default"), str(proxy_url or ""))
        now = time.monotonic()
        with self._lock:
            self._evict_idle_locked()
            ent = self._httpx_pool.get(key)
            if ent is not None and not ent.client.is_closed:
                ent.last_used_mono = now
                return ent.client
            if len(self._httpx_pool) >= self._max_sessions:
                oldest_k = min(self._httpx_pool.items(), key=lambda kv: kv[1].last_used_mono)[0]
                old = self._httpx_pool.pop(oldest_k, None)
                if old is not None:
                    try:
                        old.client.close()
                    except Exception:
                        pass
            kwargs: dict[str, Any] = {
                "timeout": max(3.0, float(timeout or 15.0)),
                "follow_redirects": True,
                # 严禁静默继承宿主环境变量 HTTP_PROXY/NO_PROXY（防误蹭系统代理，且防 Windows NO_PROXY=::1 触发 httpx InvalidURL 崩溃）
                "trust_env": False,
                "headers": {
                    "User-Agent": CHROME_USER_AGENT,
                    "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
                },
                "limits": httpx.Limits(max_keepalive_connections=10, max_connections=20, keepalive_expiry=120.0),
            }
            if proxy_url:
                kwargs["proxy"] = proxy_url
            cli = httpx.Client(**kwargs)
            self._httpx_pool[key] = _PooledHttpxClient(client=cli, last_used_mono=now)
            return cli

    def request_chrome(
        self,
        method: str,
        url: str,
        *,
        pool_key: str = "public",
        headers: Optional[Mapping[str, str]] = None,
        json_body: Any = None,
        data: Any = None,
        params: Optional[Mapping[str, Any]] = None,
        proxy_url: str = "",
        timeout: float = 15.0,
        referer: str = "",
        is_json_api: bool = True,
        min_interval: Optional[float] = None,
        max_jitter: Optional[float] = None,
        respect_cooldown: bool = True,
        retry_on_5xx: bool = True,
        max_retries: Optional[int] = None,
    ) -> HttpResponse:
        """
        统一对外拟人化 Chrome TLS 长连接请求入口（全仓所有外部 HTTP 请求的唯一真源）：
        1. 自动走 `(host, proxy_url)` 隔离的域名串行节流 + 跨进程冷却检查；
        2. 优先复用 `curl_cffi.Session(impersonate="chrome")` HTTP/2 单长连接 + 单一真源 Cookie 合并（`discard_cookies=True`，
           严格保证 0 或 1 条 `Cookie:` 头），缺失依赖时回退至持久 `httpx.Client`；
        3. 统一由 `TRAFFIC_GUARD.observe_response` 识别 429/Tengine/WAF 403/521 并触发共享冷却；
           对 SSL 证书错误与 DNS 解析失败立刻 Fail-Closed 不做无效重试。
        """
        target_url = build_request_url(url, params)
        host = extract_host(target_url)
        req_path = urlsplit(target_url).path or "/"
        try:
            TRAFFIC_GUARD.wait_turn(
                host,
                proxy_url=proxy_url,
                min_interval=min_interval,
                max_jitter=max_jitter,
                respect_cooldown=respect_cooldown,
            )
        except HostCooldownError as exc:
            self._record_host_metric(host, cooldown_skips=1)
            return HttpResponse(
                url=url,
                status_code=429,
                used_proxy=bool(proxy_url),
                challenge=ChallengeInfo(blocked=True, blocker_type="local_cooldown", detail=str(exc)),
                error=None,
            )

        req_timeout = max(3.0, float(timeout or 15.0))
        proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else None
        entry = self._get_curl_entry(pool_key, proxy_url)
        merged_headers = build_browser_headers(
            target_url,
            referer=referer,
            extra=headers,
            is_json_api=is_json_api,
            for_curl_cffi=(entry is not None),
            method=method,
        )
        retries = (1 if retry_on_5xx else 0) if max_retries is None else max(0, int(max_retries))
        max_attempts = retries + 1
        last_exc: Optional[Exception] = None
        last_err_type = ""

        for attempt in range(max_attempts):
            try:
                num_conn: Optional[int] = None
                ck_updates = 0
                ck_switched = False
                if entry is not None:
                    with entry.lock:
                        send_headers = dict(merged_headers)
                        ck_switched = entry.merge_cookie_header(host, send_headers)
                        raw = entry.session.request(
                            method.upper(),
                            target_url,
                            headers=send_headers,
                            json=json_body,
                            data=data,
                            timeout=req_timeout,
                            proxies=proxies,
                            discard_cookies=True,
                        )
                        status_code = int(raw.status_code)
                        final_url = str(getattr(raw, "url", "") or target_url)
                        resp_headers = {str(k): str(v) for k, v in (getattr(raw, "headers", None) or {}).items()}
                        ck_updates = entry.record_response_cookies(host, raw, resp_headers)
                        num_conn = _extract_curl_num_connects(raw)
                    content = bytes(getattr(raw, "content", b"") or b"")
                    text = decode_html_bytes(content, resp_headers) if content else str(getattr(raw, "text", "") or "")
                else:
                    cli = self.get_httpx_client(pool_key, proxy_url=proxy_url, timeout=req_timeout)
                    hx_headers = {k: str(v) for k, v in merged_headers.items() if v is not None}
                    raw_hx = cli.request(
                        method.upper(),
                        target_url,
                        headers=hx_headers,
                        json=json_body,
                        content=data if isinstance(data, (bytes, str)) else None,
                        data=data if isinstance(data, Mapping) else None,
                        timeout=req_timeout,
                    )
                    status_code = int(raw_hx.status_code)
                    final_url = str(raw_hx.url)
                    resp_headers = {str(k): str(v) for k, v in raw_hx.headers.items()}
                    content = bytes(raw_hx.content or b"")
                    text = decode_html_bytes(content, resp_headers) if content else raw_hx.text

                challenge = TRAFFIC_GUARD.observe_response(
                    target_url,
                    status_code,
                    resp_headers,
                    text,
                    proxy_url=proxy_url,
                )

                new_c = 1 if (num_conn is not None and num_conn > 0) else 0
                reused_c = 1 if (num_conn is not None and num_conn == 0) else 0
                self._record_host_metric(
                    host,
                    requests=1,
                    new_connects=new_c,
                    reused_connects=reused_c,
                    challenges=1 if challenge.blocked else 0,
                    cookie_updates=ck_updates,
                    cookie_switches=1 if ck_switched else 0,
                )
                if ck_switched and not is_local_host(host):
                    _emit_http_safety_event(
                        "COOKIE_SWITCH",
                        host,
                        "检测到登录 Cookie 变更：已清理旧业务 Cookie 并保留动态 WAF 令牌",
                        level=logging.INFO,
                        pool_key=pool_key,
                        path=req_path,
                    )

                if status_code >= 500 and status_code != 521 and not challenge.blocked and attempt + 1 < max_attempts:
                    self._record_host_metric(host, retries=1)
                    if not is_local_host(host):
                        _emit_http_safety_event(
                            "HTTP_RETRY",
                            host,
                            f"HTTP {status_code} 瞬态异常，准备第 {attempt + 2}/{max_attempts} 次重试",
                            level=logging.INFO,
                            pool_key=pool_key,
                            path=req_path,
                        )
                    time.sleep(0.5 * (2**attempt) + random.uniform(0.0, 0.35))
                    continue

                return HttpResponse(
                    url=url,
                    final_url=final_url,
                    status_code=status_code,
                    headers=resp_headers,
                    text=text,
                    content=content,
                    used_proxy=bool(proxy_url),
                    challenge=challenge,
                )
            except Exception as exc:
                last_exc = exc
                last_err_type = classify_transport_error(exc)
                # SSL 证书错误与 DNS 解析失败属确定性故障，立即 Fail-Closed 不做无效重试
                if last_err_type in ("ssl_error", "dns_error"):
                    break
                if attempt + 1 < max_attempts:
                    self._record_host_metric(host, retries=1)
                    if not is_local_host(host):
                        _emit_http_safety_event(
                            "HTTP_RETRY",
                            host,
                            f"传输异常 ({last_err_type})，准备第 {attempt + 2}/{max_attempts} 次重试：{format_exc_summary(exc, max_len=100)}",
                            level=logging.INFO,
                            pool_key=pool_key,
                            path=req_path,
                        )
                    time.sleep(0.5 * (2**attempt) + random.uniform(0.0, 0.35))

        self._record_host_metric(host, requests=1, errors=1)
        if not is_local_host(host) and last_exc is not None:
            _emit_http_safety_event(
                "HTTP_ERROR",
                host,
                f"传输失败 ({last_err_type or 'connect_error'})：{format_exc_summary(last_exc, max_len=140)}",
                level=logging.WARNING,
                pool_key=pool_key,
                path=req_path,
            )
        err_msg = f"{type(last_exc).__name__}: {last_exc}" if last_exc else "Unknown HTTP error"
        return HttpResponse(
            url=url,
            used_proxy=bool(proxy_url),
            error=err_msg,
            error_type=last_err_type or "connect_error",
        )

    def close_all(self) -> None:
        """确定性关闭全部长连接会话（进程退出或测试清理调用）。"""
        with self._lock:
            curl_items = list(self._curl_pool.values())
            httpx_items = list(self._httpx_pool.values())
            self._curl_pool.clear()
            self._httpx_pool.clear()
        for ent in curl_items:
            try:
                ent.session.close()
            except Exception:
                pass
        for ent in httpx_items:
            try:
                ent.client.close()
            except Exception:
                pass

    def metrics_snapshot(self, *, hosts: Optional[Iterable[str]] = None) -> dict[str, Any]:
        """返回真实连接复用与传输健康计数（可按域名后缀精确过滤，供单平台批次做差值体检）。"""
        filters = [extract_host(h) for h in (hosts or ()) if extract_host(h)]
        with self._lock:
            matched: list[_HostHttpMetrics] = []
            for h, m in self._metrics_by_host.items():
                if filters and not any(h == f or h.endswith("." + f) for f in filters):
                    continue
                matched.append(m)
            reqs = sum(m.requests for m in matched)
            new_c = sum(m.new_connects for m in matched)
            reused_c = sum(m.reused_connects for m in matched)
            retries = sum(m.retries for m in matched)
            errors = sum(m.errors for m in matched)
            challenges = sum(m.challenges for m in matched)
            cd_skips = sum(m.cooldown_skips for m in matched)
            ck_upd = sum(m.cookie_updates for m in matched)
            ck_sw = sum(m.cookie_switches for m in matched)
            return {
                "requests": reqs,
                "new_connects": new_c,
                "reused_connects": reused_c,
                "reuse_rate_pct": _compute_reuse_rate(reqs, reused_c, new_c),
                "retries": retries,
                "errors": errors,
                "challenges": challenges,
                "cooldown_skips": cd_skips,
                "cookie_updates": ck_upd,
                "cookie_switches": ck_sw,
                "sessions_created": self._sessions_created,
                "sessions_evicted": self._sessions_evicted,
            }

    def reset_metrics(self) -> None:
        """测试隔离重置计数用。"""
        with self._lock:
            self._metrics_by_host.clear()
            self._sessions_created = 0
            self._sessions_evicted = 0

    def snapshot(self) -> dict[str, Any]:
        m = self.metrics_snapshot()
        with self._lock:
            return {
                "chrome_keepalive_sessions": len(self._curl_pool),
                "httpx_keepalive_clients": len(self._httpx_pool),
                "total_requests": m["requests"],
                "new_connects": m["new_connects"],
                "reused_connects": m["reused_connects"],
                "reuse_rate_pct": m["reuse_rate_pct"],
                "retries": m["retries"],
                "errors": m["errors"],
                "challenges": m["challenges"],
                "cooldown_skips": m["cooldown_skips"],
                "cookie_updates": m["cookie_updates"],
                "cookie_switches": m["cookie_switches"],
                "sessions_created": m["sessions_created"],
                "sessions_evicted": m["sessions_evicted"],
            }


class PooledHumanPostTransport:
    """
    面向 `channels` / `supply` 全部 JSON POST 客户端的统一长连接 Chrome TLS 传输适配层（SSOT）：
    - 自动复用 `SESSION_POOL`（HTTP/2 单长连接 + 动态 WAF Cookie 保留）与 `TRAFFIC_GUARD`（跨进程冷却 + 域名串行拟人抖动）；
    - 自动接入 `get_source_proxy_url` 支持单平台独立代理覆写（默认直连，不耦合全局海外代理）。
    """

    is_pooled_human_transport = True

    def __init__(
        self,
        *,
        pool_key: str,
        platform: str = "",
        timeout: float = 15.0,
        proxy_url: Optional[str] = None,
    ) -> None:
        self._pool_key = str(pool_key or "default").strip()
        self._platform = str(platform or "").strip().lower()
        self._timeout = max(5.0, float(timeout or 15.0))
        self._explicit_proxy_url: Optional[str] = proxy_url

    def _resolve_proxy(self, use_proxy: bool) -> str:
        src_cfg = {"proxy_url": self._explicit_proxy_url} if self._explicit_proxy_url is not None else None
        return get_source_proxy_url(self._platform, src_cfg, use_proxy=use_proxy)

    def post(
        self,
        url: str,
        *,
        use_proxy: bool = False,
        headers: Optional[Mapping[str, str]] = None,
        json_body: Any = None,
        timeout: Optional[float] = None,
        min_interval: Optional[float] = None,
        **kwargs: Any,
    ) -> HttpResponse:
        del kwargs
        req_timeout = max(5.0, float(timeout if timeout is not None else self._timeout))
        proxy = self._resolve_proxy(use_proxy)
        eff_min_interval: Optional[float] = None
        if min_interval is not None:
            base_iv, _ = resolve_pacing_for_host(url)
            eff_min_interval = max(base_iv, max(0.0, float(min_interval)))
        return SESSION_POOL.request_chrome(
            "POST",
            url,
            pool_key=self._pool_key,
            headers=headers,
            json_body=json_body,
            proxy_url=proxy,
            timeout=req_timeout,
            min_interval=eff_min_interval,
            is_json_api=True,
        )

    def close(self) -> None:
        # 持久长连接与动态 WAF Cookie 由 SESSION_POOL 统一按空闲 TTL 与 atexit 确定性释放
        return None


# 全局单例（跨进程共享风控冷却、进程级长连接池与只读短缓存）
TRAFFIC_GUARD = HostTrafficGuard(cooldown_state_path=_resolve_default_cooldown_file())
SESSION_POOL = HumanSessionPool()
READ_CACHE = SharedReadCache(max_entries=256)

atexit.register(SESSION_POOL.close_all)


def diff_http_metrics(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    """计算单次同步/任务前后的 HTTP 连接复用与风控差值体检指标。"""
    keys = (
        "requests",
        "new_connects",
        "reused_connects",
        "retries",
        "errors",
        "challenges",
        "cooldown_skips",
        "cookie_updates",
        "cookie_switches",
    )
    out: dict[str, Any] = {}
    for k in keys:
        out[k] = max(0, int(after.get(k) or 0) - int(before.get(k) or 0))
    out["reuse_rate_pct"] = _compute_reuse_rate(out["requests"], out["reused_connects"], out["new_connects"])
    return out


def format_http_metrics_compact(stats: Mapping[str, Any], *, duration_ms: int = 0) -> str:
    """将本轮 HTTP 体检指标压缩为单行高价值摘要（仅在真实有请求或拦截时输出关键字段，零冗余）。"""
    reqs = int(stats.get("requests") or 0)
    cd = int(stats.get("cooldown_skips") or 0)
    if reqs == 0 and cd == 0:
        return "HTTP(无外部请求)"
    new_c = int(stats.get("new_connects") or 0)
    reuse_pct = stats.get("reuse_rate_pct")
    reuse_str = f"{reuse_pct:.1f}%" if isinstance(reuse_pct, (int, float)) else "-"
    parts = [f"请求={reqs}", f"新握手={new_c}", f"复用={reuse_str}"]
    if duration_ms > 0 and reqs > 0:
        qps = reqs / (duration_ms / 1000.0)
        parts.append(f"均速={qps:.2f}/s")
    for key, label in (
        ("challenges", "拦截"),
        ("cooldown_skips", "冷却拦"),
        ("retries", "重试"),
        ("errors", "错"),
        ("cookie_switches", "换Cookie"),
    ):
        val = int(stats.get(key) or 0)
        if val > 0:
            parts.append(f"{label}={val}")
    return "HTTP(" + ", ".join(parts) + ")"


def audit_http_run_health(label: str, host_tag: str, stats: Mapping[str, Any]) -> bool:
    """
    自动体检单轮批量同步的长连接复用健康度：
    - 当本轮请求 >= 20 且真实复用了 curl_cffi 统计、但长连接复用率跌破 80% 时，主动记入 `http_safety.log` 告警并返回 True；
    - 避免底层长连接悄悄退化成“一请求一握手”却无人察觉。
    """
    reqs = int(stats.get("requests") or 0)
    new_c = int(stats.get("new_connects") or 0)
    reused_c = int(stats.get("reused_connects") or 0)
    reuse_pct = stats.get("reuse_rate_pct")
    if reqs >= 20 and (new_c + reused_c) >= 20 and isinstance(reuse_pct, (int, float)) and reuse_pct < 80.0:
        _emit_http_safety_event(
            "REUSE_DEGRADED",
            host_tag,
            f"[{label}] 长连接复用率退化至 {reuse_pct:.1f}%（请求={reqs}, 新握手={new_c}, 复用={reused_c}），请排查服务端是否关闭 Keep-Alive 或会话池频繁驱逐",
            level=logging.WARNING,
        )
        return True
    return False


def get_http_safety_snapshot() -> dict[str, Any]:
    """供管理台「5. 告警与设置」实时观测长连接复用、缓存命中、域名冷却与近期异常事件。"""
    return {
        "sessions": SESSION_POOL.snapshot(),
        "traffic": TRAFFIC_GUARD.snapshot(),
        "cache": READ_CACHE.snapshot(),
        "recent_events": get_recent_http_events(limit=10),
    }
