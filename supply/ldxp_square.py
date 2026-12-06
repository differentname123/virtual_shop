# -*- coding: utf-8 -*-
"""链动小铺货源广场 (wzyp.cn / ldxp.cn) 全量商家与代理商品协议客户端、同步引擎、适配器与 CLI（SSOT）。"""
from __future__ import annotations

import csv
import io
import json
import logging
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence
from urllib.parse import parse_qsl, quote, urlsplit

from core.config_loader import get_config, get_proxy_url, mask_secret, save_supply_source_credentials
from core.logging_utils import configure_console_encoding
from supply.base import (
    BaseSourceAdapter,
    clean_text,
    html_to_markdown,
    infer_digital_category,
    utc_now_iso,
)
from supply.http_client import HttpResponse, SupplyHttpClient, detect_challenge
from supply.schema import (
    FetchStatus,
    LdxpMerchant,
    SourceFetchResult,
    SourceMeta,
    SourceStatusRecord,
    SupplyOffer,
)
from supply.store import SupplyStore, SupplyStoreError

logger = logging.getLogger("virtual_shop.supply.ldxp_square")

LDXP_DEFAULT_BASE_URL = "https://wzyp.cn"
LDXP_GOODS_TYPE_LABELS: dict[str, str] = {
    "card": "卡密",
    "article": "知识",
    "resource": "资源",
    "equity": "权益",
}
_GOODS_TYPE_TO_DELIVERY: dict[str, str] = {
    "card": "auto_card",
    "equity": "auto_api",
    "resource": "digital_download",
    "article": "digital_download",
}

_DEFAULT_PAGE_SIZE = 20
# 货源广场当前约 67 页；设 500 页硬上限防止上游分页总数/偏移异常导致死循环
_MAX_MERCHANT_PAGES = 500
# 单商家最多抓取 200 页（4,000 件），防止单个异常商家总页数过大拖死整轮任务
_MAX_PAGES_PER_MERCHANT = 200
_DEFAULT_INTERVAL_SECONDS = 0.4
# 请求间隔强制不低于 0.15s，防止高频并发请求触发上游 429 限流或 WAF 封禁
_MIN_INTERVAL_SECONDS = 0.15
_MAX_INTERVAL_SECONDS = 10.0
_DEFAULT_SKIP_RECENT_MINUTES = 30.0
# 连续 5 次网络层失败立即熔断，避免上游不可达时逐店盲刷浪费时间
_MAX_CONSECUTIVE_TRANSPORT_ERRORS = 5
# 单次 CSV 导出最多输出 50,000 行，防止超大结果集一次拼串耗尽本机内存
_CSV_MAX_ROWS = 50000

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LDXP_PROFILE_DIR = _PROJECT_ROOT / "browser_sessions" / "ldxp_merchant"
_LDXP_BROWSER_LOCK = threading.Lock()
# 限制交互式人工登录窗口最长等待 10 分钟，防止用户忘记关窗导致后台线程永久挂起
_INTERACTIVE_LOGIN_TIMEOUT_SECONDS = 600
# 限制无头读取本地会话凭证的页面加载超时为 25 秒，避免网络异常长时间阻塞拉取流程
_HEADLESS_AUTH_TIMEOUT_MS = 25000

_AUTH_ERR_KEYWORDS = ("登录", "token", "未授权", "失效", "unauthorized", "expire", "过期")
_CHALLENGE_ERR_KEYWORDS = ("安全验证", "验证码", "人机", "频繁", "too many", "waf")


class LdxpSquareError(RuntimeError):
    """链动小铺货源广场拉取异常基类。"""


class LdxpAuthError(LdxpSquareError):
    """Merchant-Token 缺失或已失效，需要重新登录获取。"""


class LdxpChallengeError(LdxpSquareError):
    """命中上游 WAF / 429 限流 / 人机校验（严禁绕过，立即退避或中止）。"""


class LdxpApiError(LdxpSquareError):
    """上游业务接口返回非成功状态码。"""

    def __init__(self, code: Any, msg: str) -> None:
        self.code = code
        self.msg = msg
        super().__init__(f"API code={code}: {msg or 'unknown error'}")


class LdxpTransportError(LdxpSquareError):
    """网络超时、连接中断或 HTTP 5xx 传输错误。"""


def normalize_ldxp_token(raw: Any) -> str:
    """规范化用户粘贴的 Merchant-Token，兼容裸 Token、JSON 包装 `{\"value\":...}` 与请求头前缀。"""
    text = str(raw or "").strip().strip('"').strip("'")
    if not text:
        return ""
    if text.startswith("{") and text.endswith("}"):
        try:
            obj = json.loads(text)
            if isinstance(obj, Mapping):
                val = obj.get("value") or obj.get("token") or obj.get("Merchant-Token")
                if val:
                    return str(val).strip()
        except Exception:
            pass
    for prefix in ("merchant-token:", "authorization:", "bearer "):
        if text.lower().startswith(prefix):
            text = text[len(prefix) :].strip()
            break
    return text.strip().strip('"').strip("'")


def parse_agent_keys(raw: Any) -> list[str]:
    """解析逗号/空格/换行或商家后台链接中的 agent_key 列表并去重保序。"""
    if raw is None:
        return []
    tokens: Sequence[Any]
    if isinstance(raw, (list, tuple)):
        tokens = raw
    else:
        tokens = re.split(r"[\s,，;；]+", str(raw))

    seen: set[str] = set()
    out: list[str] = []
    for item in tokens:
        s = str(item or "").strip()
        if not s:
            continue
        if "agent_key=" in s:
            parts = urlsplit(s)
            qs = dict(parse_qsl(parts.query, keep_blank_values=True))
            extracted = str(qs.get("agent_key") or "").strip()
            if extracted:
                s = extracted
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def build_dock_page_url(agent_key: str, base_url: str = LDXP_DEFAULT_BASE_URL) -> str:
    """构造链动小铺商家后台直达指定供货商商品列表页的 URL。"""
    base = (base_url or LDXP_DEFAULT_BASE_URL).strip().rstrip("/") or LDXP_DEFAULT_BASE_URL
    return f"{base}/merchant/my_parent/parent_goods?agent_key={quote(str(agent_key or '').strip())}"


def resolve_ldxp_profile_dir(raw: Any = None) -> Path:
    """解析链动小铺专用持久化浏览器用户数据目录（默认 browser_sessions/ldxp_merchant）。"""
    candidate = clean_text(raw)
    if not candidate:
        candidate = clean_text(os.environ.get("VIRTUAL_SHOP_LDXP_PROFILE_DIR"))
    if not candidate:
        cfg = _load_ldxp_source_config()
        candidate = clean_text(cfg.get("profile_dir"))
    p = Path(candidate).expanduser() if candidate else DEFAULT_LDXP_PROFILE_DIR
    if not p.is_absolute():
        p = (_PROJECT_ROOT / p).resolve()
    else:
        p = p.resolve()
    return p


def has_ldxp_profile(profile_dir: Optional[Path] = None) -> bool:
    """判断链动小铺持久化浏览器目录是否已存在且非空初始化。"""
    target = resolve_ldxp_profile_dir(str(profile_dir) if profile_dir is not None else None)
    if not target.is_dir():
        return False
    try:
        next(target.iterdir())
        return True
    except (StopIteration, OSError):
        return False


def _format_ldxp_cookies(cookies: Sequence[Mapping[str, Any]]) -> str:
    """仅筛选 wzyp.cn / ldxp.cn 域名 Cookie 并拼装标准请求头字符串。"""
    pairs: list[str] = []
    seen: set[str] = set()
    for c in cookies or ():
        if not isinstance(c, Mapping):
            continue
        domain = str(c.get("domain") or "").strip().lower().lstrip(".")
        if domain and not (
            domain == "wzyp.cn"
            or domain.endswith(".wzyp.cn")
            or domain == "ldxp.cn"
            or domain.endswith(".ldxp.cn")
        ):
            continue
        name = str(c.get("name") or "").strip()
        val = str(c.get("value") or "").strip()
        if name and val and name not in seen:
            seen.add(name)
            pairs.append(f"{name}={val}")
    return "; ".join(pairs)


def _import_sync_playwright() -> Any:
    try:
        from patchright.sync_api import sync_playwright  # type: ignore[import-not-found]
        return sync_playwright
    except Exception:
        try:
            from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]
            return sync_playwright
        except Exception as exc:
            raise LdxpSquareError(
                f"未检测到 patchright/playwright 浏览器自动化依赖: {exc}"
            ) from exc


def _launch_persistent_chromium(pw: Any, profile_dir: Path, *, headless: bool) -> Any:
    """启动基于专用持久化目录的 Chromium/Chrome 上下文（严禁使用 page.route）。"""
    profile_dir.mkdir(parents=True, exist_ok=True)
    kwargs: dict[str, Any] = {
        "headless": headless,
        "channel": "chrome",
        "locale": "zh-CN",
    }
    if headless:
        # 无头提凭证时关闭图片解码以降低内存占用并加快加载
        kwargs["args"] = ["--blink-settings=imagesEnabled=false"]
    else:
        kwargs["viewport"] = None
        kwargs["args"] = ["--start-maximized"]

    try:
        return pw.chromium.launch_persistent_context(str(profile_dir), **kwargs)
    except Exception:
        kwargs.pop("channel", None)
        return pw.chromium.launch_persistent_context(str(profile_dir), **kwargs)


def _read_auth_from_context(context: Any, base_url: str) -> tuple[str, str]:
    """只读读取浏览器上下文内 wzyp.cn/ldxp.cn 的 localStorage['auth-token'] 与 Cookie。"""
    token = ""
    try:
        pages = list(getattr(context, "pages", []) or [])
    except Exception:
        pages = []

    for pg in pages:
        try:
            cur_url = str(pg.url or "")
            host = urlsplit(cur_url).netloc.lower().split(":")[0]
            if not (host == "wzyp.cn" or host.endswith(".wzyp.cn") or host == "ldxp.cn" or host.endswith(".ldxp.cn")):
                continue
            raw_tok = pg.evaluate("() => { try { return window.localStorage.getItem('auth-token') || ''; } catch (e) { return ''; } }")
            norm_tok = normalize_ldxp_token(raw_tok)
            if norm_tok:
                token = norm_tok
                break
        except Exception:
            continue

    cookie_str = ""
    try:
        base_clean = (base_url or LDXP_DEFAULT_BASE_URL).strip().rstrip("/") or LDXP_DEFAULT_BASE_URL
        cookies = context.cookies([base_clean, "https://www.ldxp.cn"])
        cookie_str = _format_ldxp_cookies(cookies)
    except Exception:
        cookie_str = ""
    return token, cookie_str


def _persist_ldxp_auth(token: str, cookie: str, profile_dir: Path) -> None:
    """将自动获取的凭证与持久化目录路径原子写入 config.local.json（全量脱敏不回显明文）。"""
    fields: dict[str, str] = {"profile_dir": str(profile_dir)}
    if token:
        fields["token"] = token
    if cookie:
        fields["cookie"] = cookie
    save_supply_source_credentials("ldxp", fields)


def extract_ldxp_credentials_headless(
    profile_dir: Optional[Path] = None,
    *,
    base_url: str = LDXP_DEFAULT_BASE_URL,
    save_to_config: bool = True,
    verify: bool = True,
    use_proxy: bool = False,
    http_client: Optional[SupplyHttpClient] = None,
) -> dict[str, Any]:
    """
    无头模式打开链动小铺持久化浏览器目录，自动读取/续签 `Merchant-Token` 与 Cookie。
    注意：返回字典含内部使用的 token/cookie 字段，对外响应或日志必须先剔除明文仅保留脱敏掩码。
    """
    target_dir = resolve_ldxp_profile_dir(str(profile_dir) if profile_dir is not None else None)
    base = (base_url or LDXP_DEFAULT_BASE_URL).strip().rstrip("/") or LDXP_DEFAULT_BASE_URL

    if not _LDXP_BROWSER_LOCK.acquire(blocking=False):
        return {
            "ok": False,
            "status": "browser_busy",
            "profile_dir": str(target_dir),
            "error": "当前已有链动小铺浏览器窗口正在打开或读取，请先关闭/等待完成后重试。",
        }

    try:
        if not has_ldxp_profile(target_dir):
            return {
                "ok": False,
                "status": "profile_missing",
                "profile_dir": str(target_dir),
                "error": f"尚未在 {target_dir} 初始化登录会话，请先执行一次浏览器登录。",
            }

        try:
            sync_playwright = _import_sync_playwright()
        except LdxpSquareError as exc:
            return {"ok": False, "status": "browser_unavailable", "profile_dir": str(target_dir), "error": str(exc)}

        token = ""
        cookie_str = ""
        page_html = ""
        context = None
        try:
            with sync_playwright() as pw:
                context = _launch_persistent_chromium(pw, target_dir, headless=True)
                try:
                    page = context.pages[0] if context.pages else context.new_page()
                    page.set_default_timeout(_HEADLESS_AUTH_TIMEOUT_MS)
                    page.goto(f"{base}/merchant/my_parent/source_square", wait_until="domcontentloaded")
                    deadline = time.monotonic() + 4.5
                    while time.monotonic() < deadline:
                        token, cookie_str = _read_auth_from_context(context, base)
                        if token:
                            break
                        time.sleep(0.3)
                    if not token:
                        try:
                            page_html = page.content() or ""
                        except Exception:
                            page_html = ""
                finally:
                    try:
                        context.close()
                    except Exception:
                        pass
                    context = None
        except Exception as exc:
            return {
                "ok": False,
                "status": "error",
                "profile_dir": str(target_dir),
                "error": f"无头浏览器启动或读取失败: {exc}",
            }

        if not token:
            chal = detect_challenge(200, {}, page_html)
            if chal.blocked:
                return {
                    "ok": False,
                    "status": FetchStatus.CHALLENGE_BLOCKED.value,
                    "profile_dir": str(target_dir),
                    "error": f"无头读取命中上游校验 ({chal.blocker_type}): {chal.detail}",
                }
            return {
                "ok": False,
                "status": FetchStatus.AUTH_REQUIRED.value,
                "profile_dir": str(target_dir),
                "error": "浏览器目录内未检测到有效的 auth-token，登录态可能已过期，请重新弹出浏览器登录。",
            }

        if save_to_config:
            _persist_ldxp_auth(token, cookie_str, target_dir)

        verify_info: dict[str, Any] = {}
        if verify:
            cli = LdxpSquareClient(
                token=token,
                cookie=cookie_str,
                base_url=base,
                http_client=http_client,
                use_proxy=use_proxy,
            )
            try:
                verify_info = cli.verify_credentials()
            except LdxpAuthError as exc:
                return {
                    "ok": False,
                    "status": FetchStatus.AUTH_REQUIRED.value,
                    "profile_dir": str(target_dir),
                    "masked_token": mask_secret(token),
                    "error": f"本地会话 Token 已失效，请重新打开浏览器登录: {exc}",
                }
            except LdxpChallengeError as exc:
                return {
                    "ok": False,
                    "status": FetchStatus.CHALLENGE_BLOCKED.value,
                    "profile_dir": str(target_dir),
                    "error": str(exc),
                }
            except LdxpSquareError as exc:
                return {
                    "ok": False,
                    "status": FetchStatus.ERROR.value,
                    "profile_dir": str(target_dir),
                    "masked_token": mask_secret(token),
                    "error": f"凭证连通性验证失败: {exc}",
                }
            finally:
                cli.close()

        return {
            "ok": True,
            "status": FetchStatus.OK.value,
            "token": token,
            "cookie": cookie_str,
            "masked_token": mask_secret(token),
            "masked_cookie": mask_secret(cookie_str),
            "profile_dir": str(target_dir),
            "verified": bool(verify),
            "total_merchants": int(verify_info.get("total_merchants") or 0),
            "sample_merchant": verify_info.get("sample_merchant"),
        }
    finally:
        _LDXP_BROWSER_LOCK.release()


def interactive_login_ldxp(
    profile_dir: Optional[Path] = None,
    *,
    base_url: str = LDXP_DEFAULT_BASE_URL,
    timeout_seconds: int = _INTERACTIVE_LOGIN_TIMEOUT_SECONDS,
    save_to_config: bool = True,
    verify: bool = True,
    use_proxy: bool = False,
    status_cb: Optional[Callable[[dict[str, Any]], None]] = None,
    stop_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    """
    弹出可见浏览器打开链动小铺商户后台供用户手工登录；登录完成并关闭浏览器窗口后自动保存会话与凭证。
    """
    target_dir = resolve_ldxp_profile_dir(str(profile_dir) if profile_dir is not None else None)
    base = (base_url or LDXP_DEFAULT_BASE_URL).strip().rstrip("/") or LDXP_DEFAULT_BASE_URL

    def _emit(info: dict[str, Any]) -> None:
        if status_cb is not None:
            try:
                status_cb(dict(info))
            except Exception:
                pass

    if not _LDXP_BROWSER_LOCK.acquire(blocking=False):
        return {
            "ok": False,
            "status": "browser_busy",
            "profile_dir": str(target_dir),
            "error": "当前已有链动小铺浏览器窗口正在打开，请先关闭后再试。",
        }

    captured_token = ""
    captured_cookie = ""
    try:
        sync_playwright = _import_sync_playwright()
        target_dir.mkdir(parents=True, exist_ok=True)
        closed_event = threading.Event()
        with sync_playwright() as pw:
            context = _launch_persistent_chromium(pw, target_dir, headless=False)
            context.on("close", lambda *_: closed_event.set())
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.goto(f"{base}/merchant/my_parent/source_square", wait_until="domcontentloaded")
                _emit({
                    "phase": "waiting_login",
                    "token_captured": False,
                    "profile_dir": str(target_dir),
                    "message": "浏览器已打开：请完成链动小铺账号登录，确认进入商户后台后直接关闭浏览器窗口即可。",
                })

                deadline = time.monotonic() + max(30, int(timeout_seconds or _INTERACTIVE_LOGIN_TIMEOUT_SECONDS))
                while not closed_event.is_set() and time.monotonic() < deadline:
                    if stop_event is not None and stop_event.is_set():
                        break
                    try:
                        pages_now = list(context.pages)
                    except Exception:
                        break
                    if not pages_now:
                        break
                    tok, ck = _read_auth_from_context(context, base)
                    if tok and (tok != captured_token or ck != captured_cookie):
                        first_hit = not bool(captured_token)
                        captured_token = tok
                        captured_cookie = ck
                        if save_to_config:
                            _persist_ldxp_auth(captured_token, captured_cookie, target_dir)
                        if first_hit:
                            _emit({
                                "phase": "captured",
                                "token_captured": True,
                                "masked_token": mask_secret(captured_token),
                                "profile_dir": str(target_dir),
                                "message": f"已捕获登录凭证 ({mask_secret(captured_token)}) 并写入本地配置，您可以直接关闭浏览器窗口！",
                            })
                    time.sleep(1.0)
            finally:
                try:
                    context.close()
                except Exception:
                    pass
    except Exception as exc:
        return {
            "ok": False,
            "status": "error",
            "profile_dir": str(target_dir),
            "error": f"交互登录浏览器异常: {exc}",
        }
    finally:
        _LDXP_BROWSER_LOCK.release()

    # 若用户在刚登录跳转瞬间立即关闭窗口，额外用无头模式做一次兜底读取确认
    if not captured_token:
        headless_res = extract_ldxp_credentials_headless(
            target_dir,
            base_url=base,
            save_to_config=save_to_config,
            verify=verify,
            use_proxy=use_proxy,
        )
        if headless_res.get("ok"):
            return {
                "ok": True,
                "status": "ok",
                "token_captured": True,
                "masked_token": headless_res.get("masked_token", ""),
                "masked_cookie": headless_res.get("masked_cookie", ""),
                "profile_dir": str(target_dir),
                "verified": bool(headless_res.get("verified", False)),
                "total_merchants": int(headless_res.get("total_merchants") or 0),
                "sample_merchant": headless_res.get("sample_merchant"),
            }
        return {
            "ok": False,
            "status": str(headless_res.get("status") or FetchStatus.AUTH_REQUIRED.value),
            "token_captured": False,
            "profile_dir": str(target_dir),
            "error": str(headless_res.get("error") or "未检测到有效登录凭证，请登录后再关闭浏览器。"),
        }

    verify_info: dict[str, Any] = {}
    verified = False
    if verify:
        cli = LdxpSquareClient(token=captured_token, cookie=captured_cookie, base_url=base, use_proxy=use_proxy)
        try:
            verify_info = cli.verify_credentials()
            verified = True
        except LdxpSquareError as exc:
            return {
                "ok": False,
                "status": FetchStatus.AUTH_REQUIRED.value,
                "token_captured": True,
                "masked_token": mask_secret(captured_token),
                "profile_dir": str(target_dir),
                "error": f"登录凭证校验未通过: {exc}",
            }
        finally:
            cli.close()

    return {
        "ok": True,
        "status": FetchStatus.OK.value,
        "token_captured": True,
        "masked_token": mask_secret(captured_token),
        "masked_cookie": mask_secret(captured_cookie),
        "profile_dir": str(target_dir),
        "verified": verified,
        "total_merchants": int(verify_info.get("total_merchants") or 0),
        "sample_merchant": verify_info.get("sample_merchant"),
    }


def _clamp_interval(value: Any) -> float:
    try:
        num = float(value) if value not in (None, "") else _DEFAULT_INTERVAL_SECONDS
    except (TypeError, ValueError):
        num = _DEFAULT_INTERVAL_SECONDS
    return max(_MIN_INTERVAL_SECONDS, min(_MAX_INTERVAL_SECONDS, num))


def clamp_skip_minutes(value: Any, *, default: float = _DEFAULT_SKIP_RECENT_MINUTES) -> float:
    """规范化增量冷却分钟数（0 表示强制全量，最高 1440 分钟即 24 小时）。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return max(0.0, min(1440.0, float(default)))
    try:
        num = float(value)
    except (TypeError, ValueError):
        return max(0.0, min(1440.0, float(default)))
    return max(0.0, min(1440.0, round(num, 2)))


def is_iso_within_minutes(
    iso_ts: str,
    minutes: float,
    *,
    now: Optional[datetime] = None,
) -> bool:
    """判断 ISO8601 时间戳是否落在最近 `minutes` 分钟冷却窗口内（SSOT，无时间则按未拉取处理）。"""
    win = float(minutes or 0.0)
    raw = str(iso_ts or "").strip()
    if win <= 0.0 or not raw:
        return False
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    return dt >= (ref - timedelta(minutes=win))


def _to_int(value: Any, *, default: Optional[int] = None) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return default
    if isinstance(value, str) and not value.strip():
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _to_positive_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return round(num, 4) if num > 0 else None


def _to_non_negative_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return round(num, 4) if num >= 0 else None


def parse_merchant_item(
    raw: Mapping[str, Any],
    *,
    fetched_at: str,
    base_url: str = LDXP_DEFAULT_BASE_URL,
) -> Optional[LdxpMerchant]:
    """将 `POST /merchantApi/GoodsPool/list` 单条名片解析为 `LdxpMerchant`。"""
    if not isinstance(raw, Mapping):
        return None
    user = raw.get("user") if isinstance(raw.get("user"), Mapping) else {}
    agent_key = clean_text(user.get("agent_key") or raw.get("agent_key"))
    if not agent_key:
        return None

    tags_raw = raw.get("tags_list")
    tags: list[str] = []
    if isinstance(tags_raw, (list, tuple)):
        for t in tags_raw:
            if isinstance(t, Mapping):
                lbl = clean_text(t.get("name") or t.get("title"))
            else:
                lbl = clean_text(t)
            if lbl and lbl not in tags:
                tags.append(lbl)

    nickname = clean_text(user.get("nickname") or raw.get("nickname")) or agent_key
    intro = clean_text(raw.get("title") or raw.get("intro"), max_len=600)
    shop_url = clean_text(user.get("link") or raw.get("link"))
    avatar = clean_text(user.get("avatar"))

    return LdxpMerchant(
        agent_key=agent_key,
        merchant_id=_to_int(user.get("id") or raw.get("user_id")),
        nickname=nickname,
        intro=intro,
        shop_url=shop_url,
        dock_page_url=build_dock_page_url(agent_key, base_url),
        avatar=avatar,
        tags=tags,
        goods_count=_to_int(raw.get("goods_count"), default=0) or 0,
        is_top=bool(_to_int(raw.get("is_top"), default=0) == 1),
        status=_to_int(raw.get("status"), default=1) or 0,
        square_refresh_time=_to_int(raw.get("refresh_time"), default=0) or 0,
        square_create_time=_to_int(raw.get("create_time"), default=0) or 0,
        source="square",
        in_square=True,
        square_fetched_at=fetched_at,
    )


def parse_product_item(
    raw: Mapping[str, Any],
    *,
    agent_key: str,
    merchant: Optional[LdxpMerchant] = None,
    fetched_at: str,
    base_url: str = LDXP_DEFAULT_BASE_URL,
) -> Optional[SupplyOffer]:
    """将 `POST /merchantApi/MyParent/parentGoodsList` 单条商品解析为归一化 `SupplyOffer`。"""
    if not isinstance(raw, Mapping):
        return None
    goods_id = _to_int(raw.get("id"))
    if goods_id is None:
        return None
    title = clean_text(raw.get("name") or raw.get("title"), max_len=200)
    if not title:
        return None

    clean_key = clean_text(agent_key)
    base = (base_url or LDXP_DEFAULT_BASE_URL).strip().rstrip("/") or LDXP_DEFAULT_BASE_URL
    origin_domain = urlsplit(base).netloc.lower() or "wzyp.cn"

    raw_cost = _to_positive_float(raw.get("cost_price"))
    agent_limit = _to_positive_float(raw.get("agent_price_limit"))
    agent_p1 = _to_positive_float(raw.get("agent_price1"))
    agent_p2 = _to_positive_float(raw.get("agent_price2"))
    agent_p3 = _to_positive_float(raw.get("agent_price3"))
    # wzyp.cn 的 cost_price 为官方按当前登录账号对应等级算出的“我的成本价”；
    # agent_price_limit 是商家限制的最低零售控价而非拿货价，缺省成本价时仅回落到普通代理价 agent_price1
    cost_price = raw_cost if raw_cost is not None else agent_p1
    retail_price = _to_non_negative_float(raw.get("price"))

    profit_gap: Optional[float] = None
    margin_pct: Optional[float] = None
    if cost_price is not None and retail_price is not None:
        profit_gap = round(retail_price - cost_price, 4)
        if retail_price > 0:
            margin_pct = round((retail_price - cost_price) * 100.0 / retail_price, 1)

    status_int = _to_int(raw.get("status"), default=1)
    stock_count = _to_int(raw.get("stock_count"), default=None)
    # 供货商已下架 (status != 1) 时严格 Fail-Closed 判定无货，防止推荐无效货源
    if status_int != 1:
        in_stock: Optional[bool] = False
    elif stock_count is not None:
        in_stock = stock_count > 0
    else:
        in_stock = None

    goods_type = clean_text(raw.get("goods_type")).lower() or "card"
    goods_type_label = LDXP_GOODS_TYPE_LABELS.get(goods_type, goods_type)
    delivery_mode = _GOODS_TYPE_TO_DELIVERY.get(goods_type, "auto_card")

    cat_obj = raw.get("category") if isinstance(raw.get("category"), Mapping) else {}
    raw_category = clean_text(cat_obj.get("name") or raw.get("category_name"))

    category = infer_digital_category(f"{title} {raw_category}")
    if goods_type == "article" and category == "digital_goods":
        category = "knowledge_course"

    user_obj = raw.get("user") if isinstance(raw.get("user"), Mapping) else {}
    merchant_nickname = clean_text(user_obj.get("nickname")) or (merchant.nickname if merchant else "") or clean_key
    merchant_shop_url = clean_text(user_obj.get("link")) or (merchant.shop_url if merchant else "")
    contact_qq = clean_text(user_obj.get("contact_qq"))
    contact_wechat = clean_text(user_obj.get("contact_wechat"))

    child_obj = raw.get("child") if isinstance(raw.get("child"), Mapping) else None
    connected = child_obj is not None
    child_link = clean_text(child_obj.get("link")) if child_obj else ""
    child_price = _to_non_negative_float(child_obj.get("price")) if child_obj else None

    goods_key = clean_text(raw.get("goods_key"))
    raw_link = clean_text(raw.get("link"))
    dock_url = build_dock_page_url(clean_key, base)
    if raw_link.startswith(("http://", "https://")):
        item_url = raw_link
    elif goods_key:
        item_url = f"{base}/item/{quote(goods_key)}"
    elif merchant_shop_url.startswith(("http://", "https://")):
        item_url = merchant_shop_url
    else:
        item_url = dock_url

    cover = clean_text(raw.get("image") or raw.get("cover") or raw.get("thumb"))
    if cover and not cover.startswith(("http://", "https://")):
        cover = ""

    detail_markdown = html_to_markdown(str(raw.get("description") or ""), base_url=base, max_len=12000)

    summary_parts = [f"供货商:{merchant_nickname}"]
    if raw_category:
        summary_parts.append(raw_category)
    if cost_price is not None and retail_price is not None:
        summary_parts.append(f"拿货¥{cost_price:g}/零售¥{retail_price:g}")
    if connected:
        summary_parts.append("已对接")
    summary = clean_text(" · ".join(summary_parts), max_len=200)

    tags = [t for t in (goods_type_label, raw_category, "已对接" if connected else "未对接") if t]
    specs: dict[str, Any] = {
        "ldxp_goods_id": goods_id,
        "goods_type": goods_type,
        "goods_type_label": goods_type_label,
        "agent_key": clean_key,
        "merchant_id": merchant.merchant_id if merchant else _to_int(raw.get("user_id")),
        "merchant_shop_url": merchant_shop_url,
        "dock_page_url": dock_url,
        "cost_price": cost_price,
        "retail_price": retail_price,
        "profit_gap": profit_gap,
        "margin_pct": margin_pct,
        "agent_price1": agent_p1,
        "agent_price2": agent_p2,
        "agent_price3": agent_p3,
        "agent_price_limit": agent_limit,
        "status": status_int,
        "verify": _to_int(raw.get("verify")),
        "connected": connected,
        "child_link": child_link,
        "child_price": child_price,
        "contact_qq": contact_qq,
        "contact_wechat": contact_wechat,
    }

    return SupplyOffer(
        source_id="ldxp",
        external_id=str(goods_id),
        title=title,
        summary=summary,
        raw_category=raw_category,
        category=category,
        price=cost_price,
        price_text=f"¥{cost_price:g}" if cost_price is not None else "",
        currency="CNY" if (cost_price is not None or retail_price is not None) else "",
        original_price=retail_price,
        in_stock=in_stock,
        stock_count=stock_count,
        delivery_mode=delivery_mode,
        monetization_mode="resale_api",
        compliance_zone="isolated_grey",
        url=item_url,
        cover=cover,
        shop_name=merchant_nickname,
        detail_markdown=detail_markdown,
        tags=tags,
        specs=specs,
        origin_platform="ldxp",
        origin_domain=origin_domain,
        fetched_at=fetched_at,
    )


def summarize_merchant_goods(offers: list[SupplyOffer], *, synced_at: str) -> dict[str, Any]:
    """按单个供货商已拉取商品列表聚合生成 `supply_ldxp_merchants` 统计摘要。"""
    costs = [float(o.price) for o in offers if isinstance(o.price, (int, float))]
    retails = [float(o.original_price) for o in offers if isinstance(o.original_price, (int, float))]
    in_stock_cnt = sum(1 for o in offers if o.in_stock is True)
    connected_cnt = sum(1 for o in offers if bool((o.specs or {}).get("connected")))

    gtypes: list[str] = []
    cats: list[str] = []
    contact_qq = ""
    contact_wechat = ""
    for o in offers:
        sp = o.specs or {}
        gt = str(sp.get("goods_type") or "").strip()
        if gt and gt not in gtypes:
            gtypes.append(gt)
        cat = str(o.raw_category or "").strip()
        if cat and cat not in cats:
            cats.append(cat)
        if not contact_qq and sp.get("contact_qq"):
            contact_qq = str(sp["contact_qq"]).strip()
        if not contact_wechat and sp.get("contact_wechat"):
            contact_wechat = str(sp["contact_wechat"]).strip()

    return {
        "goods_synced_at": synced_at,
        "fetched_goods_count": len(offers),
        "in_stock_goods_count": in_stock_cnt,
        "connected_goods_count": connected_cnt,
        "min_cost_price": round(min(costs), 4) if costs else None,
        "max_cost_price": round(max(costs), 4) if costs else None,
        "min_retail_price": round(min(retails), 4) if retails else None,
        "goods_types": gtypes,
        "categories": cats[:30],
        "contact_qq": contact_qq,
        "contact_wechat": contact_wechat,
        "last_goods_error": "",
    }


def sanitize_csv_cell(value: Any) -> str:
    """清洗并中和 CSV 公式注入前导符，防止在 Excel 打开时误执行公式。"""
    text = "" if value is None else str(value).replace("\r", " ").replace("\n", " ").strip()
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def export_ldxp_csv_text(rows: Sequence[Any], *, view: str = "goods") -> str:
    """将链动小铺商家列表或商品列表导出为带 UTF-8 BOM 的 CSV 文本（SSOT）。"""
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    capped = list(rows)[:_CSV_MAX_ROWS]

    if view == "merchants":
        writer.writerow([
            "商家名称",
            "对接码(agent_key)",
            "来源",
            "置顶",
            "广场标注商品数",
            "已拉取商品数",
            "有货商品数",
            "已对接商品数",
            "最低拿货价(CNY)",
            "最高拿货价(CNY)",
            "最低零售价(CNY)",
            "商品类型",
            "经营类目",
            "商家简介",
            "店铺链接",
            "后台选品直达",
            "联系QQ",
            "联系微信",
            "最近商品同步时间",
            "最近同步错误",
        ])
        for row in capped:
            m = row if isinstance(row, LdxpMerchant) else LdxpMerchant.model_validate(row)
            writer.writerow([
                sanitize_csv_cell(m.nickname),
                sanitize_csv_cell(m.agent_key),
                {"square": "货源广场", "manual_agent_key": "手工对接码", "discovered_shop": "模型提码发现"}.get(m.source, m.source),
                "是" if m.is_top else "否",
                m.goods_count,
                m.fetched_goods_count,
                m.in_stock_goods_count,
                m.connected_goods_count,
                "" if m.min_cost_price is None else f"{m.min_cost_price:g}",
                "" if m.max_cost_price is None else f"{m.max_cost_price:g}",
                "" if m.min_retail_price is None else f"{m.min_retail_price:g}",
                sanitize_csv_cell(" / ".join(LDXP_GOODS_TYPE_LABELS.get(x, x) for x in m.goods_types)),
                sanitize_csv_cell(" / ".join(m.categories)),
                sanitize_csv_cell(m.intro),
                sanitize_csv_cell(m.shop_url),
                sanitize_csv_cell(m.dock_page_url),
                sanitize_csv_cell(m.contact_qq),
                sanitize_csv_cell(m.contact_wechat),
                sanitize_csv_cell(m.goods_synced_at),
                sanitize_csv_cell(m.last_goods_error),
            ])
        return buf.getvalue()

    writer.writerow([
        "商品ID",
        "商品标题",
        "商品类型",
        "标准分类",
        "商家原分类",
        "供货商家",
        "对接码(agent_key)",
        "代理拿货价(CNY)",
        "供货商零售价(CNY)",
        "预计价差(CNY)",
        "预计毛利率(%)",
        "库存数量",
        "有货状态",
        "是否已对接",
        "商品链接",
        "后台对接页",
        "采集时间",
    ])
    for row in capped:
        o = row if isinstance(row, SupplyOffer) else SupplyOffer.model_validate(row)
        sp = o.specs or {}
        stock_label = "有货" if o.in_stock is True else ("缺货/下架" if o.in_stock is False else "未知")
        writer.writerow([
            sanitize_csv_cell(o.external_id),
            sanitize_csv_cell(o.title),
            sanitize_csv_cell(sp.get("goods_type_label") or sp.get("goods_type") or ""),
            sanitize_csv_cell(o.category),
            sanitize_csv_cell(o.raw_category),
            sanitize_csv_cell(o.shop_name),
            sanitize_csv_cell(sp.get("agent_key") or ""),
            "" if o.price is None else f"{o.price:g}",
            "" if o.original_price is None else f"{o.original_price:g}",
            "" if sp.get("profit_gap") is None else f"{float(sp['profit_gap']):g}",
            "" if sp.get("margin_pct") is None else f"{float(sp['margin_pct']):g}",
            "" if o.stock_count is None else o.stock_count,
            stock_label,
            "已对接" if sp.get("connected") else "未对接",
            sanitize_csv_cell(o.url),
            sanitize_csv_cell(sp.get("dock_page_url") or ""),
            sanitize_csv_cell(o.fetched_at),
        ])
    return buf.getvalue()


class _LdxpCurlTransport:
    """
    面向阿里云 ESA 防护的浏览器 TLS 指纹传输层（curl_cffi chrome）。
    注：wzyp.cn 会对标准库 urllib 的 JA3/TLS 指纹直接返回 403 ESA 页面，因此生产拉取必须走浏览器级 TLS。
    """

    def __init__(self, *, timeout: float = 15.0) -> None:
        from curl_cffi import requests as curl_requests  # type: ignore[import-not-found]

        self._timeout = max(5.0, float(timeout or 15.0))
        self._proxy_url = get_proxy_url()
        self._session = curl_requests.Session(impersonate="chrome")

    def post(
        self,
        url: str,
        *,
        use_proxy: bool = False,
        headers: Optional[dict[str, str]] = None,
        json_body: Any = None,
        timeout: Optional[float] = None,
        **kwargs: Any,
    ) -> HttpResponse:
        req_timeout = max(5.0, float(timeout if timeout is not None else self._timeout))
        proxies = {"http": self._proxy_url, "https": self._proxy_url} if (use_proxy and self._proxy_url) else None
        last_exc: Optional[Exception] = None

        for attempt in range(2):
            try:
                raw = self._session.post(
                    url,
                    headers=dict(headers or {}),
                    json=json_body,
                    timeout=req_timeout,
                    proxies=proxies,
                )
                status_code = int(raw.status_code)
                final_url = str(getattr(raw, "url", "") or url)
                resp_headers = {str(k): str(v) for k, v in (getattr(raw, "headers", None) or {}).items()}
                content = bytes(getattr(raw, "content", b"") or b"")
                text = raw.text if isinstance(getattr(raw, "text", None), str) else content.decode("utf-8", errors="replace")
                challenge = detect_challenge(status_code, resp_headers, text)
                if status_code >= 500 and status_code != 521 and attempt == 0:
                    time.sleep(0.5)
                    continue
                return HttpResponse(
                    url=url,
                    final_url=final_url,
                    status_code=status_code,
                    headers=resp_headers,
                    text=text,
                    content=content,
                    used_proxy=bool(proxies),
                    challenge=challenge,
                )
            except Exception as exc:
                last_exc = exc
                if attempt == 0:
                    time.sleep(0.5)

        err_msg = f"{type(last_exc).__name__}: {last_exc}" if last_exc else "Unknown curl_cffi error"
        err_type = "timeout" if "timeout" in err_msg.lower() else "connect_error"
        return HttpResponse(
            url=url,
            used_proxy=bool(proxies),
            error=err_msg,
            error_type=err_type,
        )

    def close(self) -> None:
        try:
            self._session.close()
        except Exception:
            pass


def create_ldxp_http_client(*, timeout: float = 15.0) -> Optional[_LdxpCurlTransport]:
    """构建支持 Chrome TLS 指纹的链动小铺传输客户端；未安装 curl_cffi 时返回 None。"""
    try:
        return _LdxpCurlTransport(timeout=timeout)
    except Exception:
        return None


class LdxpSquareClient:
    """链动小铺商户后台 `/merchantApi` 只读采集客户端（严格遵守速率限制与 Fail-Closed）。"""

    def __init__(
        self,
        *,
        token: str = "",
        cookie: str = "",
        base_url: str = LDXP_DEFAULT_BASE_URL,
        http_client: Optional[Any] = None,
        request_interval_seconds: float = _DEFAULT_INTERVAL_SECONDS,
        timeout: float = 15.0,
        use_proxy: bool = False,
    ) -> None:
        self.token = normalize_ldxp_token(token)
        self.cookie = str(cookie or "").strip()
        self.base_url = (base_url or LDXP_DEFAULT_BASE_URL).strip().rstrip("/") or LDXP_DEFAULT_BASE_URL
        self.request_interval_seconds = _clamp_interval(request_interval_seconds)
        self.timeout = max(5.0, float(timeout or 15.0))
        self.use_proxy = bool(use_proxy)
        self._last_req_ts: float = 0.0

        # wzyp.cn 前端部署在阿里云 ESA，会拒绝标准库 urllib TLS 指纹 (HTTP 403)；
        # 因此真实调用（未传自定义测试桩时）优先使用 curl_cffi Chrome 传输层。
        if http_client is None or isinstance(http_client, SupplyHttpClient):
            curl_cli = create_ldxp_http_client(timeout=self.timeout)
            if curl_cli is not None:
                self._client = curl_cli
                self._own_client = True
            else:
                self._client = http_client if http_client is not None else SupplyHttpClient(timeout=self.timeout, max_retries=1)
                self._own_client = http_client is None
        else:
            self._client = http_client
            self._own_client = False

    def close(self) -> None:
        if self._own_client and hasattr(self._client, "close"):
            self._client.close()

    def _sleep_polite(self, stop_event: Optional[threading.Event] = None) -> None:
        now = time.monotonic()
        elapsed = now - self._last_req_ts
        wait_sec = self.request_interval_seconds - elapsed
        if wait_sec > 0 and self._last_req_ts > 0:
            if stop_event is not None:
                stop_event.wait(wait_sec)
            else:
                time.sleep(wait_sec)
        self._last_req_ts = time.monotonic()

    def _build_headers(self) -> dict[str, str]:
        headers: dict[str, str] = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json;charset=UTF-8",
            "Origin": self.base_url,
            "Referer": f"{self.base_url}/merchant/my_parent/source_square",
        }
        if self.token:
            headers["Merchant-Token"] = self.token
        if self.cookie:
            headers["Cookie"] = self.cookie
        return headers

    def _post_api(
        self,
        path: str,
        payload: Mapping[str, Any],
        *,
        stop_event: Optional[threading.Event] = None,
    ) -> dict[str, Any]:
        if not self.token and not self.cookie:
            raise LdxpAuthError("未配置链动小铺 Merchant-Token 或 Cookie")

        url = f"{self.base_url}/{path.lstrip('/')}"
        rate_waits = (3.0, 8.0)
        rate_attempt = 0

        while True:
            if stop_event is not None and stop_event.is_set():
                raise LdxpTransportError("任务已手动停止")
            self._sleep_polite(stop_event)

            resp = self._client.post(
                url,
                use_proxy=self.use_proxy,
                headers=self._build_headers(),
                json_body=dict(payload),
                timeout=self.timeout,
            )

            if resp.error:
                raise LdxpTransportError(f"{resp.error_type or 'http_error'}: {resp.error}")

            if resp.status_code == 401:
                raise LdxpAuthError("HTTP 401: Merchant-Token 无效或已过期，请从浏览器重新复制 auth-token")

            if resp.challenge and resp.challenge.blocked:
                if resp.status_code == 429 and rate_attempt < len(rate_waits):
                    delay = rate_waits[rate_attempt]
                    rate_attempt += 1
                    logger.warning("[ldxp_square] HTTP 429 限流，退避 %.1fs 后重试 (%s)", delay, path)
                    if stop_event is not None:
                        if stop_event.wait(delay):
                            raise LdxpTransportError("任务已手动停止")
                    else:
                        time.sleep(delay)
                    continue
                raise LdxpChallengeError(
                    f"命中上游防护 ({resp.challenge.blocker_type}): {resp.challenge.detail}"
                )

            if resp.status_code == 403:
                try:
                    err_obj = json.loads(resp.text or "{}")
                except Exception:
                    err_obj = {}
                msg = clean_text(err_obj.get("msg") if isinstance(err_obj, Mapping) else "")
                if msg and any(k in msg.lower() for k in _AUTH_ERR_KEYWORDS):
                    raise LdxpAuthError(f"HTTP 403 鉴权失败: {msg}")
                raise LdxpChallengeError(f"HTTP 403 被上游拒绝: {msg or 'Forbidden'}")

            if resp.status_code >= 500:
                raise LdxpTransportError(f"HTTP {resp.status_code} 上游服务异常")

            try:
                body = json.loads(resp.text or "")
            except Exception as exc:
                raise LdxpApiError("invalid_json", f"HTTP {resp.status_code} 响应非合法 JSON: {exc}") from exc

            if not isinstance(body, Mapping):
                raise LdxpApiError("invalid_body", "响应体不是 JSON 对象")

            code = body.get("code")
            if code != 1:
                msg = clean_text(body.get("msg") or body.get("message") or "")
                low = msg.lower()
                if code in (401, -1, 4001) or any(k in low for k in _AUTH_ERR_KEYWORDS):
                    raise LdxpAuthError(f"登录态失效 (code={code}): {msg}")
                if any(k in low for k in _CHALLENGE_ERR_KEYWORDS):
                    raise LdxpChallengeError(f"触发风控限制 (code={code}): {msg}")
                raise LdxpApiError(code, msg)

            data = body.get("data")
            return dict(data) if isinstance(data, Mapping) else {}

    def verify_credentials(self) -> dict[str, Any]:
        """用最小只读请求校验凭证有效性并返回广场商家总数与首个样本。"""
        data = self._post_api("/merchantApi/GoodsPool/list", {"current": 1, "pageSize": 5, "tags_id": 0})
        total = _to_int(data.get("total"), default=0) or 0
        raw_list = data.get("list") if isinstance(data.get("list"), list) else []
        now_iso = utc_now_iso()
        sample: Optional[dict[str, Any]] = None
        for row in raw_list:
            m = parse_merchant_item(row, fetched_at=now_iso, base_url=self.base_url)
            if m is not None:
                sample = {
                    "agent_key": m.agent_key,
                    "nickname": m.nickname,
                    "goods_count": m.goods_count,
                }
                break
        return {
            "ok": True,
            "total_merchants": total,
            "page_items": len(raw_list),
            "sample_merchant": sample,
        }

    def fetch_merchants_page(
        self,
        page: int = 1,
        *,
        page_size: int = _DEFAULT_PAGE_SIZE,
        tags_id: int = 0,
        fetched_at: Optional[str] = None,
        stop_event: Optional[threading.Event] = None,
    ) -> tuple[list[LdxpMerchant], int]:
        """拉取单页货源广场供货商名片列表，返回 `(merchants, total_count)`。"""
        ts = fetched_at or utc_now_iso()
        data = self._post_api(
            "/merchantApi/GoodsPool/list",
            {"current": int(page), "pageSize": int(page_size), "tags_id": int(tags_id)},
            stop_event=stop_event,
        )
        total = _to_int(data.get("total"), default=0) or 0
        raw_list = data.get("list") if isinstance(data.get("list"), list) else []
        merchants: list[LdxpMerchant] = []
        for row in raw_list:
            parsed = parse_merchant_item(row, fetched_at=ts, base_url=self.base_url)
            if parsed is not None:
                merchants.append(parsed)
        return merchants, total

    def fetch_all_merchants(
        self,
        *,
        page_size: int = _DEFAULT_PAGE_SIZE,
        max_pages: int = 0,
        fetched_at: Optional[str] = None,
        stop_event: Optional[threading.Event] = None,
        page_cb: Optional[Callable[[int, int, int, list[LdxpMerchant]], None]] = None,
    ) -> tuple[list[LdxpMerchant], bool]:
        """分页拉取货源广场供货商目录，返回 `(deduped_merchants, is_complete)`。"""
        ts = fetched_at or utc_now_iso()
        cap_pages = int(max_pages) if int(max_pages or 0) > 0 else _MAX_MERCHANT_PAGES
        by_key: dict[str, LdxpMerchant] = {}
        total_pages = 1
        page = 1
        completed_cleanly = True

        while page <= cap_pages and page <= _MAX_MERCHANT_PAGES:
            if stop_event is not None and stop_event.is_set():
                completed_cleanly = False
                break

            page_items, total_count = self.fetch_merchants_page(
                page,
                page_size=page_size,
                fetched_at=ts,
                stop_event=stop_event,
            )
            if total_count > 0:
                total_pages = max(1, (total_count + page_size - 1) // page_size)
            for m in page_items:
                by_key[m.agent_key] = m

            if page_cb is not None:
                page_cb(page, total_pages, total_count, page_items)

            if not page_items:
                break
            if total_count > 0 and page >= total_pages:
                break
            if len(page_items) < page_size and total_count == 0:
                break
            if page >= cap_pages:
                completed_cleanly = bool(total_count > 0 and page >= total_pages)
                break
            page += 1

        if int(max_pages or 0) > 0 and page < total_pages:
            completed_cleanly = False
        return list(by_key.values()), completed_cleanly

    def fetch_merchant_goods(
        self,
        agent_key: str,
        *,
        merchant: Optional[LdxpMerchant] = None,
        goods_type: str = "",
        page_size: int = _DEFAULT_PAGE_SIZE,
        max_pages: int = 0,
        fetched_at: Optional[str] = None,
        stop_event: Optional[threading.Event] = None,
    ) -> list[SupplyOffer]:
        """拉取单个供货商在 `parentGoodsList` 下的全部可代理商品（自动翻页去重）。"""
        key = clean_text(agent_key)
        if not key:
            return []
        ts = fetched_at or utc_now_iso()
        cap_pages = int(max_pages) if int(max_pages or 0) > 0 else _MAX_PAGES_PER_MERCHANT
        by_eid: dict[str, SupplyOffer] = {}
        total_pages = 1
        page = 1

        while page <= cap_pages and page <= _MAX_PAGES_PER_MERCHANT:
            if stop_event is not None and stop_event.is_set():
                break
            data = self._post_api(
                "/merchantApi/MyParent/parentGoodsList",
                {
                    "agent_key": key,
                    "current": page,
                    "pageSize": int(page_size),
                    "name": "",
                    "goods_type": str(goods_type or ""),
                    "category_id": 0,
                },
                stop_event=stop_event,
            )
            total_count = _to_int(data.get("total"), default=0) or 0
            raw_list = data.get("list") if isinstance(data.get("list"), list) else []
            if total_count > 0:
                total_pages = max(1, (total_count + page_size - 1) // page_size)
            for row in raw_list:
                offer = parse_product_item(
                    row,
                    agent_key=key,
                    merchant=merchant,
                    fetched_at=ts,
                    base_url=self.base_url,
                )
                if offer is not None:
                    by_eid[offer.external_id] = offer

            if not raw_list:
                break
            if total_count > 0 and page >= total_pages:
                break
            if len(raw_list) < page_size and total_count == 0:
                break
            page += 1

        return list(by_eid.values())

    def search_goods(
        self,
        keywords: str,
        *,
        goods_type: str = "card",
        page: int = 1,
        page_size: int = _DEFAULT_PAGE_SIZE,
        fetched_at: Optional[str] = None,
        stop_event: Optional[threading.Event] = None,
    ) -> tuple[list[SupplyOffer], int]:
        """按非空关键词搜索货源广场公开商品 (`searchGoodsList`)。"""
        kw = clean_text(keywords)
        if not kw:
            return ([], 0)
        ts = fetched_at or utc_now_iso()
        data = self._post_api(
            "/merchantApi/MyParent/searchGoodsList",
            {
                "current": int(page),
                "pageSize": int(page_size),
                "name": "",
                "goods_type": str(goods_type or "card"),
                "keywords": kw,
            },
            stop_event=stop_event,
        )
        total_count = _to_int(data.get("total"), default=0) or 0
        raw_list = data.get("list") if isinstance(data.get("list"), list) else []
        offers: list[SupplyOffer] = []
        for row in raw_list:
            user = row.get("user") if isinstance(row.get("user"), Mapping) else {}
            ak = clean_text(user.get("agent_key") or row.get("agent_key") or f"uid_{row.get('user_id') or 'open'}")
            offer = parse_product_item(row, agent_key=ak, fetched_at=ts, base_url=self.base_url)
            if offer is not None:
                offers.append(offer)
        return offers, total_count


def _load_ldxp_source_config(override: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    supply_cfg = get_config("supply", {})
    sources_map = supply_cfg.get("sources", {}) if isinstance(supply_cfg, Mapping) else {}
    raw = sources_map.get("ldxp", {}) if isinstance(sources_map, Mapping) else {}
    cfg: dict[str, Any] = dict(raw) if isinstance(raw, Mapping) else {}
    if override:
        for k, v in override.items():
            if v is not None:
                cfg[k] = v
    return cfg


def sync_ldxp_square(
    store: Optional[SupplyStore],
    config: Optional[Mapping[str, Any]] = None,
    *,
    agent_keys: Optional[list[str]] = None,
    skip_recent_minutes: Optional[float] = None,
    max_merchant_pages: int = 0,
    max_merchants: int = 0,
    max_goods_pages_per_merchant: int = 0,
    request_interval_seconds: Optional[float] = None,
    include_shop_discovery: bool = True,
    llm_caller: Optional[Any] = None,
    shop_http_client: Optional[Any] = None,
    shop_interval_seconds: Optional[float] = None,
    llm_batch_size: int = 40,
    dry_run: bool = False,
    stop_event: Optional[threading.Event] = None,
    progress_cb: Optional[Callable[[dict[str, Any]], None]] = None,
    http_client: Optional[Any] = None,
    profile_dir: Optional[str | Path] = None,
    auto_headless_auth: bool = True,
    headless_extractor: Optional[Callable[..., dict[str, Any]]] = None,
) -> dict[str, Any]:
    """
    链动小铺统一两阶段全量拉取编排器：
    - 阶段 1（收集全部对接码）：广场名录 + 非广场新店铺公开档案 + 低档大模型批量提码汇入商家库；
    - 阶段 2（增量拉取商品）：统一遍历全部对接码（跳过空店与 30 分钟内已拉对接码），单店精准下线旧品。
    """
    cfg = _load_ldxp_source_config(config)
    token = normalize_ldxp_token(cfg.get("token"))
    cookie = str(cfg.get("cookie") or "").strip()
    base_url = str(cfg.get("base_url") or LDXP_DEFAULT_BASE_URL).strip() or LDXP_DEFAULT_BASE_URL
    interval = _clamp_interval(
        request_interval_seconds if request_interval_seconds is not None else cfg.get("request_interval_seconds")
    )
    extra_keys = parse_agent_keys(cfg.get("extra_agent_keys"))
    explicit_keys = parse_agent_keys(agent_keys)
    effective_profile_dir = resolve_ldxp_profile_dir(
        str(profile_dir) if profile_dir is not None else cfg.get("profile_dir")
    )
    norm_mode = "single_merchant" if explicit_keys else "pull"
    if explicit_keys:
        effective_skip_minutes = clamp_skip_minutes(skip_recent_minutes, default=0.0) if skip_recent_minutes is not None else 0.0
    else:
        raw_skip = skip_recent_minutes if skip_recent_minutes is not None else cfg.get("skip_recent_minutes")
        effective_skip_minutes = clamp_skip_minutes(raw_skip, default=_DEFAULT_SKIP_RECENT_MINUTES)

    started_at = utc_now_iso()
    start_mono = time.monotonic()

    state: dict[str, Any] = {
        "task_kind": "pull",
        "phase": "auth" if (not token and not cookie) else ("merchants" if not explicit_keys else "goods"),
        "mode": norm_mode,
        "started_at": started_at,
        "merchant_pages_done": 0,
        "merchant_pages_total": 0,
        "merchants_square_total": 0,
        "merchants_empty_skipped": 0,
        "merchants_recent_skipped": 0,
        "skip_recent_minutes": effective_skip_minutes,
        "merchants_total": 0,
        "merchants_processed": 0,
        "merchants_skipped": 0,
        "merchants_failed": 0,
        "offers_upserted": 0,
        "shops_total_discovered": 0,
        "shops_without_agent_key": 0,
        "shops_recent_skipped": 0,
        "shops_total": 0,
        "shops_processed": 0,
        "shops_active": 0,
        "shops_not_found": 0,
        "shops_waf_blocked": 0,
        "shops_failed": 0,
        "llm_pending_total": 0,
        "llm_skipped_cached": 0,
        "llm_batches_total": 0,
        "llm_batches_done": 0,
        "llm_batches_failed": 0,
        "llm_keys_found": 0,
        "llm_merchants_added": 0,
        "llm_model_used": "",
        "current_merchant": "",
        "stopped": False,
        "error": "",
        "recent_errors": [],
    }

    def _emit(payload: dict[str, Any]) -> None:
        if progress_cb is not None:
            try:
                progress_cb(dict(payload))
            except Exception:
                pass

    def _can_headless_auth() -> bool:
        return bool(
            auto_headless_auth
            and (headless_extractor is not None or has_ldxp_profile(effective_profile_dir))
        )

    def _try_headless_auth(reason: str) -> tuple[str, str, str, str]:
        if not _can_headless_auth():
            return ("", "", FetchStatus.AUTH_REQUIRED.value, "未配置 Merchant-Token 且本地无持久化登录会话目录")
        state["phase"] = "auth"
        state["current_merchant"] = reason
        _emit(state)
        extractor = headless_extractor or extract_ldxp_credentials_headless
        auth_res = extractor(
            effective_profile_dir,
            base_url=base_url,
            save_to_config=(not dry_run),
            verify=False,
            use_proxy=bool(cfg.get("use_proxy", False)),
        )
        new_tok = normalize_ldxp_token(auth_res.get("token"))
        new_ck = str(auth_res.get("cookie") or "").strip()
        if auth_res.get("ok") and (new_tok or new_ck):
            return (new_tok, new_ck, "", "")
        err_status = str(auth_res.get("status") or FetchStatus.AUTH_REQUIRED.value)
        if err_status not in (
            FetchStatus.AUTH_REQUIRED.value,
            FetchStatus.CHALLENGE_BLOCKED.value,
            FetchStatus.UNREACHABLE.value,
        ):
            err_status = FetchStatus.AUTH_REQUIRED.value
        return ("", "", err_status, str(auth_res.get("error") or "无头读取登录凭证失败"))

    auth_refreshed_once = False
    if not token and not cookie:
        if _can_headless_auth():
            auth_refreshed_once = True
            new_tok, new_ck, err_st, err_msg = _try_headless_auth("正在从持久化浏览器无头读取并校验凭证...")
            if new_tok or new_ck:
                token, cookie = new_tok, new_ck
            else:
                res = {
                    **state,
                    "ok": False,
                    "status": err_st,
                    "finished_at": utc_now_iso(),
                    "error": err_msg,
                    "recent_errors": [err_msg],
                }
                _emit(res)
                return res

    if not token and not cookie:
        msg = "尚未登录链动小铺，请先点击「1. 打开浏览器登录」或将 run_ldxp.py 的 MODE 设为 'login' 运行完成登录。"
        res = {
            **state,
            "ok": False,
            "status": FetchStatus.AUTH_REQUIRED.value,
            "finished_at": utc_now_iso(),
            "error": msg,
            "recent_errors": [msg],
        }
        _emit(res)
        return res

    if store is not None and not dry_run:
        store.ensure_indexes()

    def _make_client(cur_tok: str, cur_ck: str) -> LdxpSquareClient:
        return LdxpSquareClient(
            token=cur_tok,
            cookie=cur_ck,
            base_url=base_url,
            http_client=http_client,
            request_interval_seconds=interval,
            use_proxy=bool(cfg.get("use_proxy", False)),
        )

    client = _make_client(token, cookie)
    state["phase"] = "merchants" if not explicit_keys else "goods"
    state["current_merchant"] = ""
    _emit(state)

    fetched_merchants: list[LdxpMerchant] = []
    square_complete = False
    fatal_status = ""

    try:
        # Phase A: 拉取货源广场全部商家名录（若命中 401/失效且本地存在持久化会话，自动无头续签重试一次）
        if not explicit_keys:
            def _on_merchant_page(page_no: int, total_pg: int, total_cnt: int, page_rows: list[LdxpMerchant]) -> None:
                state["merchant_pages_done"] = page_no
                state["merchant_pages_total"] = total_pg
                sq_tot = total_cnt if total_cnt > 0 else max(state["merchants_square_total"], page_no * len(page_rows))
                state["merchants_square_total"] = sq_tot
                state["merchants_total"] = sq_tot
                _emit(state)

            for _attempt in range(2):
                fatal_status = ""
                state["error"] = ""
                try:
                    fetched_merchants, square_complete = client.fetch_all_merchants(
                        max_pages=max_merchant_pages,
                        fetched_at=started_at,
                        stop_event=stop_event,
                        page_cb=_on_merchant_page,
                    )
                    break
                except LdxpAuthError as exc:
                    if not auth_refreshed_once and _can_headless_auth():
                        auth_refreshed_once = True
                        new_tok, new_ck, err_st, err_msg = _try_headless_auth("凭证失效，正在无头重提本地会话...")
                        if new_tok or new_ck:
                            token, cookie = new_tok, new_ck
                            client.close()
                            client = _make_client(token, cookie)
                            state["phase"] = "merchants"
                            state["current_merchant"] = ""
                            continue
                        fatal_status = err_st
                        state["error"] = err_msg
                        break
                    fatal_status = FetchStatus.AUTH_REQUIRED.value
                    state["error"] = str(exc)
                    break
                except LdxpChallengeError as exc:
                    fatal_status = FetchStatus.CHALLENGE_BLOCKED.value
                    state["error"] = str(exc)
                    break
                except LdxpSquareError as exc:
                    fatal_status = FetchStatus.ERROR.value
                    state["error"] = str(exc)
                    break

            if fetched_merchants and store is not None and not dry_run:
                is_full_snapshot = bool(square_complete and int(max_merchant_pages or 0) == 0)
                store.upsert_ldxp_merchants(fetched_merchants, mark_missing_square_inactive=is_full_snapshot)

            if extra_keys and store is not None and not dry_run:
                store.ensure_ldxp_manual_merchants(extra_keys, fetched_at=started_at, base_url=base_url)

            if fatal_status:
                state["stopped"] = bool(stop_event is not None and stop_event.is_set())
                finished_at = utc_now_iso()
                res = {**state, "ok": False, "status": fatal_status, "finished_at": finished_at}
                _emit(res)
                return res

            if stop_event is not None and stop_event.is_set():
                state["stopped"] = True
                res = {**state, "ok": False, "status": FetchStatus.PARTIAL.value, "finished_at": utc_now_iso()}
                _emit(res)
                return res

            # 阶段 1B + 1C：补齐非广场新店铺公开档案并用低档大模型批量提码汇入商家库
            if (
                include_shop_discovery
                and store is not None
                and not dry_run
                and hasattr(store, "list_ldxp_shops_for_sync")
            ):
                from supply.ldxp_shops import extract_ldxp_shop_agent_keys_with_llm, sync_ldxp_shops

                def _on_shop_subprogress(sh_st: dict[str, Any]) -> None:
                    sh_phase = sh_st.get("phase")
                    if sh_phase == "seeds":
                        return
                    state["phase"] = "shops"
                    for k in (
                        "shops_total_discovered",
                        "shops_without_agent_key",
                        "shops_recent_skipped",
                        "shops_total",
                        "shops_processed",
                        "shops_active",
                        "shops_not_found",
                        "shops_waf_blocked",
                        "shops_failed",
                        "current_merchant",
                    ):
                        if k in sh_st:
                            state[k] = sh_st[k]
                    if sh_phase == "done":
                        state["current_merchant"] = ""
                    _emit(state)

                shop_res = sync_ldxp_shops(
                    store,
                    cfg,
                    only_without_agent_key=True,
                    only_new_shops=True,
                    skip_recent_minutes=effective_skip_minutes,
                    request_interval_seconds=shop_interval_seconds,
                    stop_event=stop_event,
                    progress_cb=_on_shop_subprogress,
                    http_client=shop_http_client,
                )
                if shop_res.get("stopped"):
                    state["stopped"] = True
                    res = {**state, "ok": False, "status": FetchStatus.PARTIAL.value, "finished_at": utc_now_iso()}
                    _emit(res)
                    return res
                if shop_res.get("error"):
                    state["recent_errors"] = (state["recent_errors"] + [f"1B店铺档案: {shop_res['error']}"])[-10:]

                if hasattr(store, "list_ldxp_shops_for_llm_extract"):
                    def _on_llm_subprogress(lm_st: dict[str, Any]) -> None:
                        state["phase"] = "llm_extract"
                        state["current_merchant"] = ""
                        for k in (
                            "llm_pending_total",
                            "llm_skipped_cached",
                            "llm_batches_total",
                            "llm_batches_done",
                            "llm_batches_failed",
                            "llm_keys_found",
                            "llm_merchants_added",
                            "llm_model_used",
                        ):
                            if k in lm_st:
                                state[k] = lm_st[k]
                        _emit(state)

                    llm_res = extract_ldxp_shop_agent_keys_with_llm(
                        store,
                        base_url=base_url,
                        batch_size=llm_batch_size,
                        preset_model_group="low",
                        stop_event=stop_event,
                        progress_cb=_on_llm_subprogress,
                        llm_caller=llm_caller,
                    )
                    if llm_res.get("stopped"):
                        state["stopped"] = True
                        res = {**state, "ok": False, "status": FetchStatus.PARTIAL.value, "finished_at": utc_now_iso()}
                        _emit(res)
                        return res
                    if llm_res.get("llm_errors"):
                        state["recent_errors"] = (state["recent_errors"] + [f"1C模型提码: {llm_res['llm_errors'][-1]}"])[-10:]

        # Phase B (阶段 2): 逐店增量拉取全部对接码（广场有货 + 模型发现 + 私人对接码）的商品并即时落盘更新
        if not explicit_keys:
            sq_total = max(state["merchants_square_total"], len(fetched_merchants))
            empty_cnt = sum(1 for m in fetched_merchants if m.goods_count <= 0)
            state["merchants_square_total"] = sq_total
            state["merchants_empty_skipped"] = empty_cnt

        target_keys = explicit_keys if explicit_keys else None

        if store is not None and not dry_run:
            if explicit_keys:
                store.ensure_ldxp_manual_merchants(explicit_keys, fetched_at=started_at, base_url=base_url)
            eligible_queue = store.list_ldxp_merchants_for_sync(
                include_empty=bool(explicit_keys),
                skip_synced_within_hours=0.0,
                only_agent_keys=target_keys,
            )
        else:
            if explicit_keys:
                by_k = {m.agent_key: m for m in fetched_merchants}
                eligible_queue = [
                    by_k.get(k)
                    or LdxpMerchant(
                        agent_key=k,
                        nickname=k,
                        dock_page_url=build_dock_page_url(k, base_url),
                        source="manual_agent_key",
                        in_square=False,
                    )
                    for k in explicit_keys
                ]
            else:
                eligible_queue = [m for m in fetched_merchants if m.goods_count > 0]
                for k in extra_keys:
                    if not any(x.agent_key == k for x in eligible_queue):
                        eligible_queue.append(
                            LdxpMerchant(
                                agent_key=k,
                                nickname=k,
                                dock_page_url=build_dock_page_url(k, base_url),
                                source="manual_agent_key",
                                in_square=False,
                            )
                        )

        if effective_skip_minutes > 0.0:
            sync_queue = [
                m
                for m in eligible_queue
                if not (
                    m.goods_synced_at
                    and not m.last_goods_error
                    and is_iso_within_minutes(m.goods_synced_at, effective_skip_minutes)
                )
            ]
        else:
            sync_queue = list(eligible_queue)

        recent_skipped_cnt = max(0, len(eligible_queue) - len(sync_queue))
        state["merchants_recent_skipped"] = recent_skipped_cnt
        state["merchants_skipped"] = int(state["merchants_empty_skipped"]) + recent_skipped_cnt

        if int(max_merchants or 0) > 0:
            sync_queue = sync_queue[: int(max_merchants)]

        state["phase"] = "goods"
        state["merchants_total"] = len(sync_queue)
        state["current_merchant"] = ""
        _emit(state)

        consecutive_transport_errors = 0
        collected_offers_preview: list[SupplyOffer] = []
        stale_deactivated = 0
        idx = 0

        while idx < len(sync_queue):
            m = sync_queue[idx]
            if stop_event is not None and stop_event.is_set():
                state["stopped"] = True
                break

            state["current_merchant"] = f"{m.nickname} ({m.agent_key})"
            _emit(state)
            item_ts = utc_now_iso()

            try:
                offers = client.fetch_merchant_goods(
                    m.agent_key,
                    merchant=m,
                    max_pages=max_goods_pages_per_merchant,
                    fetched_at=item_ts,
                    stop_event=stop_event,
                )
                consecutive_transport_errors = 0
                interrupted_mid_merchant = bool(stop_event is not None and stop_event.is_set())
                if store is not None and not dry_run:
                    if offers:
                        store.upsert_offers("ldxp", offers, deactivate_missing=False)
                    # 仅在单店无截断、无中断完整拉完后才清理该商家已下架旧品并更新同步时间，确保被跳过或中断商家零误杀
                    if int(max_goods_pages_per_merchant or 0) == 0 and not interrupted_mid_merchant:
                        stale_deactivated += store.deactivate_stale_ldxp_merchant_offers(
                            m.agent_key,
                            [o.external_id for o in offers],
                        )
                        stats = summarize_merchant_goods(offers, synced_at=item_ts)
                        store.update_ldxp_merchant_goods_stats(m.agent_key, **stats)
                else:
                    collected_offers_preview.extend(offers)
                state["offers_upserted"] += len(offers)
                state["merchants_processed"] += 1
                if interrupted_mid_merchant:
                    state["stopped"] = True
                    break
                idx += 1
            except LdxpAuthError as exc:
                if not auth_refreshed_once and _can_headless_auth():
                    auth_refreshed_once = True
                    new_tok, new_ck, err_st, err_msg = _try_headless_auth("凭证中途过期，正在无头续签后继续...")
                    if new_tok or new_ck:
                        token, cookie = new_tok, new_ck
                        client.close()
                        client = _make_client(token, cookie)
                        state["phase"] = "goods"
                        continue
                    fatal_status = err_st
                    state["error"] = err_msg
                    break
                fatal_status = FetchStatus.AUTH_REQUIRED.value
                state["error"] = str(exc)
                break
            except LdxpChallengeError as exc:
                fatal_status = FetchStatus.CHALLENGE_BLOCKED.value
                state["error"] = str(exc)
                break
            except LdxpTransportError as exc:
                if stop_event is not None and stop_event.is_set():
                    state["stopped"] = True
                    break
                consecutive_transport_errors += 1
                state["merchants_failed"] += 1
                err_txt = f"{m.agent_key}: {exc}"
                state["recent_errors"] = (state["recent_errors"] + [err_txt])[-10:]
                if store is not None and not dry_run:
                    store.update_ldxp_merchant_goods_stats(m.agent_key, last_goods_error=str(exc))
                if consecutive_transport_errors >= _MAX_CONSECUTIVE_TRANSPORT_ERRORS:
                    fatal_status = FetchStatus.UNREACHABLE.value
                    state["error"] = f"连续 {consecutive_transport_errors} 家商家网络请求失败，已触发熔断停止: {exc}"
                    break
                idx += 1
            except LdxpApiError as exc:
                consecutive_transport_errors = 0
                state["merchants_failed"] += 1
                err_txt = f"{m.agent_key}: {exc}"
                state["recent_errors"] = (state["recent_errors"] + [err_txt])[-10:]
                if store is not None and not dry_run:
                    store.update_ldxp_merchant_goods_stats(m.agent_key, last_goods_error=str(exc))
                idx += 1

            _emit(state)

        # 仅当无跳过且完整零失误跑完时才允许全库兜底清理下线店铺旧品；若存在 30 分钟冷却跳过，严禁全库扫描误下线未拉取商家的商品
        is_clean_full = (
            not explicit_keys
            and not fatal_status
            and not state["stopped"]
            and int(max_merchant_pages or 0) == 0
            and int(max_merchants or 0) == 0
            and int(max_goods_pages_per_merchant or 0) == 0
            and state["merchants_failed"] == 0
            and (state["offers_upserted"] > 0 or state["merchants_recent_skipped"] > 0)
        )
        if (
            is_clean_full
            and state["merchants_recent_skipped"] == 0
            and state["offers_upserted"] > 0
            and store is not None
            and not dry_run
        ):
            stale_deactivated += store.deactivate_stale_offers("ldxp", started_at)

        if fatal_status:
            final_status = fatal_status
            ok = False
        elif state["stopped"] or state["merchants_failed"] > 0 or int(max_merchant_pages or 0) > 0 or int(max_merchants or 0) > 0:
            final_status = FetchStatus.PARTIAL.value
            ok = False if state["stopped"] else True
        else:
            final_status = FetchStatus.OK.value
            ok = True

        finished_at = utc_now_iso()
        duration_ms = int((time.monotonic() - start_mono) * 1000)

        if store is not None and not dry_run:
            adapter = LdxpSourceSquareAdapter()
            active_cnt = store.count_active_offers("ldxp")
            rec = SourceStatusRecord(
                source_id="ldxp",
                display_name=adapter.meta.display_name,
                section=adapter.meta.section,
                section_name=adapter.meta.section_name,
                homepage=adapter.meta.homepage,
                monetization_mode=adapter.meta.monetization_mode,
                compliance_zone=adapter.meta.compliance_zone,
                default_enabled=adapter.meta.default_enabled,
                enabled_effective=bool(cfg.get("enabled", False)),
                value_tier=adapter.meta.value_tier,
                exclusion_reason=adapter.meta.exclusion_reason,
                requires_proxy=adapter.meta.requires_proxy,
                requires_auth=True,
                auth_fields=list(adapter.meta.auth_fields),
                notes=adapter.meta.notes,
                status=FetchStatus(final_status),
                method="ldxp_square_sync",
                duration_ms=duration_ms,
                is_complete_snapshot=is_clean_full,
                fetched_count=int(state["offers_upserted"]),
                upserted_count=int(state["offers_upserted"]),
                deactivated_count=stale_deactivated,
                active_db_count=active_cnt,
                blocker_type=final_status if fatal_status else "",
                blocker_detail=str(state["error"] or ""),
                fetched_at=finished_at,
                last_success_at=finished_at if ok else "",
                last_error_at=finished_at if not ok else "",
                stale_deactivated_count=stale_deactivated,
            )
            store.save_source_status(rec)

        result = {
            **state,
            "ok": ok,
            "status": final_status,
            "phase": "done",
            "current_merchant": "",
            "finished_at": finished_at,
            "duration_ms": duration_ms,
            "stale_deactivated": stale_deactivated,
        }
        if dry_run:
            result["preview_offers_count"] = len(collected_offers_preview)
        _emit(result)
        return result
    finally:
        client.close()


class LdxpSourceSquareAdapter(BaseSourceAdapter):
    """链动小铺货源广场适配器：需本机配置有效 Merchant-Token，未配凭证默认 Fail-Closed。"""

    meta = SourceMeta(
        source_id="ldxp",
        display_name="链动小铺货源广场 (wzyp.cn)",
        section=1,
        section_name="1. 聚合比价雷达 / 卡网发卡导航",
        homepage="https://wzyp.cn",
        monetization_mode="resale_api",
        compliance_zone="isolated_grey",
        default_enabled=False,
        requires_auth=True,
        auth_fields=["token", "cookie"],
        notes="需配置本机商户后台 Merchant-Token（localStorage['auth-token']），支持拉取货源广场全部商家名片与商品。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        t0 = time.monotonic()
        token = normalize_ldxp_token(config.get("token"))
        cookie = str(config.get("cookie") or "").strip()
        if not token and not cookie:
            return self.make_result(
                status=FetchStatus.AUTH_REQUIRED,
                method="ldxp_square_api",
                duration_ms=int((time.monotonic() - t0) * 1000),
                blocker_type="auth_required",
                blocker_detail="未配置链动小铺 Merchant-Token 或会话 Cookie（已 Fail-Closed 跳过）。",
                requirements_to_unblock="在工作台「1c. 链动货源广场」粘贴浏览器 localStorage['auth-token'] 并保存，或写入 config.local.json -> supply.sources.ldxp.token。",
            )

        base_url = str(config.get("base_url") or LDXP_DEFAULT_BASE_URL).strip() or LDXP_DEFAULT_BASE_URL
        interval = _clamp_interval(config.get("request_interval_seconds"))
        max_m_pages = _to_int(config.get("max_merchant_pages"), default=2) or 2
        max_m = _to_int(config.get("max_merchants"), default=20) or 20
        max_g_pages = _to_int(config.get("max_goods_pages_per_merchant"), default=5) or 5
        extra_keys = parse_agent_keys(config.get("extra_agent_keys"))

        sq_client = LdxpSquareClient(
            token=token,
            cookie=cookie,
            base_url=base_url,
            http_client=client,
            request_interval_seconds=interval,
            use_proxy=bool(config.get("use_proxy", False)),
        )
        now_iso = utc_now_iso()
        offers: list[SupplyOffer] = []
        notes: list[str] = []
        try:
            merchants, sq_complete = sq_client.fetch_all_merchants(max_pages=max_m_pages, fetched_at=now_iso)
            queue = [m for m in merchants if m.goods_count > 0]
            for k in extra_keys:
                if not any(m.agent_key == k for m in queue):
                    queue.append(LdxpMerchant(agent_key=k, nickname=k, source="manual_agent_key", in_square=False))
            queue = queue[:max_m]
            failed_cnt = 0
            for m in queue:
                try:
                    items = sq_client.fetch_merchant_goods(m.agent_key, merchant=m, max_pages=max_g_pages, fetched_at=now_iso)
                    offers.extend(items)
                except (LdxpAuthError, LdxpChallengeError):
                    raise
                except LdxpSquareError as exc:
                    failed_cnt += 1
                    notes.append(f"{m.agent_key}: {exc}")

            is_full = sq_complete and len(merchants) <= max_m and failed_cnt == 0
            status = FetchStatus.OK if is_full else FetchStatus.PARTIAL
            return self.make_result(
                status=status,
                offers=offers,
                is_complete_snapshot=is_full,
                method="ldxp_square_api",
                http_status=200,
                duration_ms=int((time.monotonic() - t0) * 1000),
                blocker_type="partial_cap_or_error" if not is_full else "",
                blocker_detail="; ".join(notes[:5]) if notes else "",
                data_quality_notes=f"本次抓取 {len(queue)} 家商家、{len(offers)} 条商品（完整全量请使用工作台「1c. 链动货源广场」或 python -m supply.ldxp_square）。",
            )
        except LdxpAuthError as exc:
            return self.make_result(
                status=FetchStatus.AUTH_REQUIRED,
                offers=offers,
                method="ldxp_square_api",
                http_status=401,
                duration_ms=int((time.monotonic() - t0) * 1000),
                blocker_type="auth_required",
                blocker_detail=str(exc),
                requirements_to_unblock="Merchant-Token 已过期或无效，请在浏览器重新登录 wzyp.cn 后刷新 auth-token。",
            )
        except LdxpChallengeError as exc:
            return self.make_result(
                status=FetchStatus.CHALLENGE_BLOCKED,
                offers=offers,
                method="ldxp_square_api",
                http_status=403,
                duration_ms=int((time.monotonic() - t0) * 1000),
                blocker_type="challenge_blocked",
                blocker_detail=str(exc),
            )
        except LdxpTransportError as exc:
            return self.make_result(
                status=FetchStatus.UNREACHABLE,
                offers=offers,
                method="ldxp_square_api",
                duration_ms=int((time.monotonic() - t0) * 1000),
                blocker_type="transport_error",
                blocker_detail=str(exc),
            )


def run_ldxp_task(
    *,
    mode: str = "pull",
    skip_recent_minutes: Optional[float] = None,
    profile_dir: str = "",
    request_interval_seconds: Optional[float] = None,
    extra_agent_keys: Optional[Sequence[str]] = None,
    auto_headless_auth: bool = True,
    dry_run: bool = False,
) -> int:
    """链动小铺极简两模式入口：仅支持 `login`（登录）与 `pull`（阶段 1 收集全网对接码 + 阶段 2 增量拉取商品）。"""
    configure_console_encoding()
    cfg = _load_ldxp_source_config()
    merged_extra = parse_agent_keys([
        *parse_agent_keys(cfg.get("extra_agent_keys")),
        *parse_agent_keys(list(extra_agent_keys) if extra_agent_keys is not None else []),
    ])
    if merged_extra:
        cfg["extra_agent_keys"] = ", ".join(merged_extra)

    pdir = resolve_ldxp_profile_dir(profile_dir or cfg.get("profile_dir"))
    eff_mode = str(mode or "pull").strip().lower()
    if eff_mode not in ("login", "pull"):
        print(
            f"[ldxp_square] 不支持的模式 {eff_mode!r}，仅支持 'login'（登录）或 'pull'（两阶段收集对接码并增量拉取商品）。",
            file=sys.stderr,
        )
        return 2

    if eff_mode == "login":
        print(f"[ldxp_square] 正在启动专用持久化登录浏览器，会话目录: {pdir}")

        def _on_login_status(st: dict[str, Any]) -> None:
            if st.get("message"):
                print(f"[ldxp_login] {st['message']}", flush=True)

        login_res = interactive_login_ldxp(
            pdir,
            base_url=str(cfg.get("base_url") or LDXP_DEFAULT_BASE_URL),
            save_to_config=(not dry_run),
            verify=True,
            use_proxy=bool(cfg.get("use_proxy", False)),
            status_cb=_on_login_status,
        )
        if login_res.get("ok"):
            print(
                f"[ldxp_square] 登录并校验成功 (token={login_res.get('masked_token', '')}) | "
                f"广场商家={login_res.get('total_merchants', 0)} | 会话已保存至 {pdir}"
            )
            return 0
        print(f"[ldxp_square] 登录未完成 ({login_res.get('status')}): {login_res.get('error', '未知原因')}", file=sys.stderr)
        return 1

    store = None if dry_run else SupplyStore()
    track: dict[str, Any] = {
        "auth_printed": False,
        "last_m_page": 0,
        "shops_banner": False,
        "last_shop_done": -1,
        "llm_banner": False,
        "last_llm_batch": -1,
        "goods_banner": False,
        "last_goods_done": -1,
    }
    try:
        if store is not None:
            store.ping()

        def _on_progress(st: dict[str, Any]) -> None:
            phase = st.get("phase")
            if phase == "auth" and st.get("current_merchant") and not track["auth_printed"]:
                track["auth_printed"] = True
                print(f"[0/2 凭证准备] {st['current_merchant']}", flush=True)
            elif phase == "merchants":
                pg = int(st.get("merchant_pages_done") or 0)
                tot_pg = int(st.get("merchant_pages_total") or 0)
                if pg > track["last_m_page"] and (pg == 1 or pg % 20 == 0 or (tot_pg > 0 and pg == tot_pg)):
                    track["last_m_page"] = pg
                    print(
                        f"[1A 广场名录] 第 {pg}/{tot_pg or '?'} 页 | 广场商家={st.get('merchants_square_total', 0)}",
                        flush=True,
                    )
            elif phase == "shops":
                tot = int(st.get("shops_total") or 0)
                done = int(st.get("shops_processed") or 0) + int(st.get("shops_failed") or 0)
                if not track["shops_banner"]:
                    track["shops_banner"] = True
                    print(
                        f"[1B 非广场店铺] 全网 {st.get('shops_total_discovered', 0)} 家"
                        f"（缺码 {st.get('shops_without_agent_key', 0)} 家），已跳过历史同步 {st.get('shops_recent_skipped', 0)} 家，"
                        f"本次拉取新店 {tot} 家...",
                        flush=True,
                    )
                if tot > 0 and done > track["last_shop_done"] and (done % 25 == 0 or done == tot):
                    track["last_shop_done"] = done
                    print(
                        f"[1B 店铺档案 {done}/{tot}] 有效={st.get('shops_active', 0)} "
                        f"不存在={st.get('shops_not_found', 0)} 防火墙跳过={st.get('shops_waf_blocked', 0)} "
                        f"失败={st.get('shops_failed', 0)}",
                        flush=True,
                    )
            elif phase == "llm_extract":
                pend = int(st.get("llm_pending_total") or 0)
                tot_b = int(st.get("llm_batches_total") or 0)
                done_b = int(st.get("llm_batches_done") or 0) + int(st.get("llm_batches_failed") or 0)
                if not track["llm_banner"]:
                    track["llm_banner"] = True
                    if pend == 0:
                        print(
                            f"[1C 低档模型提码] 全部候选已缓存（命中 {st.get('llm_skipped_cached', 0)} 家），跳过调用",
                            flush=True,
                        )
                    else:
                        print(
                            f"[1C 低档模型提码] 待提取 {pend} 家（缓存跳过 {st.get('llm_skipped_cached', 0)} 家），"
                            f"分 {tot_b} 批调用低档模型...",
                            flush=True,
                        )
                if tot_b > 0 and done_b > track["last_llm_batch"] and done_b > 0:
                    track["last_llm_batch"] = done_b
                    print(
                        f"[1C 模型批次 {done_b}/{tot_b}] 提取对接码={st.get('llm_keys_found', 0)} 个，"
                        f"新增商家={st.get('llm_merchants_added', 0)} 家 (model={st.get('llm_model_used') or 'low'})",
                        flush=True,
                    )
            elif phase == "goods":
                tot = int(st.get("merchants_total") or 0)
                done = int(st.get("merchants_processed") or 0) + int(st.get("merchants_failed") or 0)
                if not track["goods_banner"]:
                    track["goods_banner"] = True
                    print(
                        f"[2/2 增量拉取商品] 广场 {st.get('merchants_square_total', 0)} 家（跳过空店 {st.get('merchants_empty_skipped', 0)}、"
                        f"{st.get('skip_recent_minutes', 30):g} 分钟内已拉 {st.get('merchants_recent_skipped', 0)} 家），"
                        f"本次拉取 {tot} 家商家...",
                        flush=True,
                    )
                if tot > 0 and done > track["last_goods_done"] and (done % 25 == 0 or done == tot):
                    track["last_goods_done"] = done
                    print(
                        f"[2/2 商品进度 {done}/{tot}] 累计入库商品={st.get('offers_upserted', 0)} "
                        f"失败={st.get('merchants_failed', 0)}",
                        flush=True,
                    )

        summary = sync_ldxp_square(
            store,
            cfg,
            skip_recent_minutes=skip_recent_minutes,
            request_interval_seconds=request_interval_seconds,
            dry_run=dry_run,
            progress_cb=_on_progress,
            profile_dir=pdir,
            auto_headless_auth=auto_headless_auth,
        )
        print(
            f"[ldxp] 完成 status={summary.get('status')} | 广场商家={summary.get('merchants_square_total')} | "
            f"新店铺档案={summary.get('shops_processed', 0)}/{summary.get('shops_total', 0)} | "
            f"模型新提对接码={summary.get('llm_keys_found', 0)}(新增商家={summary.get('llm_merchants_added', 0)}) | "
            f"商品拉取={summary.get('merchants_processed')}/{summary.get('merchants_total')}(跳过近期={summary.get('merchants_recent_skipped', 0)}, 失败={summary.get('merchants_failed')}) | "
            f"入库商品={summary.get('offers_upserted')}"
        )
        if summary.get("error"):
            print(f"[ldxp] 中断/错误: {summary['error']}", file=sys.stderr)
        elif summary.get("recent_errors"):
            print(f"[ldxp] 局部警告: {summary['recent_errors'][-1]}", file=sys.stderr)
        return 0 if summary.get("ok") else 1
    except (SupplyStoreError, ValueError) as exc:
        print(f"[ldxp_square] 执行失败: {exc}", file=sys.stderr)
        return 1
    finally:
        if store is not None:
            store.close()


if __name__ == "__main__":
    raise SystemExit(run_ldxp_task(mode="pull"))
