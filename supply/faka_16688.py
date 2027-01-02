# -*- coding: utf-8 -*-
"""16688 卡网货源广场 (16688.com.cn / 16688.store) 全量商家与代理商品协议客户端、同步引擎、适配器与 CLI（SSOT）。"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence
from urllib.parse import parse_qsl, quote, urlsplit

from core.config_loader import get_config, mask_secret, save_supply_source_credentials
from core.logging_utils import configure_console_encoding
from core.runtime_io import CrossProcessFileLock, SyncLockBusyError
from supply.base import (
    BaseSourceAdapter,
    clean_text,
    html_to_markdown,
    infer_digital_category,
    utc_now_iso,
)
from supply.dock_common import (
    export_dock_csv_text as export_faka_16688_csv_text,
    get_dock_sync_lock_path,
    persist_dock_source_status,
    summarize_merchant_goods,
)
from supply.http_client import HttpResponse, SupplyHttpClient, detect_challenge
from supply.schema import (
    DockMerchant,
    FetchStatus,
    SourceFetchResult,
    SourceMeta,
    SourceStatusRecord,
    SupplyOffer,
)
from supply.store import SupplyStore, SupplyStoreError

logger = logging.getLogger("virtual_shop.supply.faka_16688")

FAKA_16688_DEFAULT_BASE_URL = "https://www.16688.com.cn"
FAKA_16688_GOODS_TYPE_LABELS: dict[str, str] = {
    "card": "卡密",
    "resource": "内容",
    "manual": "人工发货",
}
_DELIVERY_METHOD_MAP: dict[int, tuple[str, str, str]] = {
    1: ("card", "卡密", "auto_card"),
    2: ("resource", "内容", "digital_download"),
    3: ("manual", "人工发货", "manual"),
}

_DEFAULT_PAGE_SIZE = 20
# 16688 /merchantApi/SourceGoods/list 实测原生支持 page_size=100~200，放大每页条数以大幅减少分页请求次数
_DISCOVERY_PAGE_SIZE = 200
_GOODS_PAGE_SIZE = 100
# 实测不变量：16688 所有货源商品 goods_no 均以 'G' 开头，且 SourceGoods/list 的 keywords 会匹配 goods_no；
# 因此单字 'G' 配合 page_size=200（仅 ~17 页）即可 100% 召回全平台全部可检索货源商品（较 16 路启发式关键词减少 85% 请求）；
# 仅当 'G' 意外返回 0 条（上游搜索规则变更时）才回落至兜底高召回单字列表
_DEFAULT_SEARCH_DISCOVERY_SEEDS: tuple[str, ...] = ("G",)
_FALLBACK_SEARCH_DISCOVERY_SEEDS: tuple[str, ...] = ("0", "1", "a", "号", "卡")
# 单页 200 条 × 50 页 = 10,000 条上限，避免全量商品超过 3,000 条时被翻页截断
_MAX_DISCOVERY_PAGES_PER_SEED = 50
# 单商家最多抓取 200 页（4,000 件），防止异常大店拖死整轮任务
_MAX_PAGES_PER_MERCHANT = 200
_DEFAULT_INTERVAL_SECONDS = 0.4
# 请求间隔强制不低于 0.15s，防止高频并发请求触发上游 429 频控
_MIN_INTERVAL_SECONDS = 0.15
_MAX_INTERVAL_SECONDS = 10.0
_DEFAULT_SKIP_RECENT_MINUTES = 30.0
# 连续 5 次网络层失败立即熔断，避免上游不可达时逐店盲刷浪费时间
_MAX_CONSECUTIVE_TRANSPORT_ERRORS = 5

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FAKA_16688_PROFILE_DIR = _PROJECT_ROOT / "browser_sessions" / "faka_16688_merchant"
_FAKA_16688_BROWSER_LOCK = threading.Lock()
# 限制交互式人工登录窗口最长等待 10 分钟，防止用户忘记关窗导致后台线程永久挂起
_INTERACTIVE_LOGIN_TIMEOUT_SECONDS = 600
# 限制无头读取本地会话凭证的页面加载超时为 25 秒，避免网络异常长时间阻塞
_HEADLESS_AUTH_TIMEOUT_MS = 25000

_ALLOWED_HOSTS = ("16688.com.cn", "16688.store")
_AUTH_ERR_KEYWORDS = ("登录", "token", "未授权", "失效", "unauthorized", "expire", "过期")
_CHALLENGE_ERR_KEYWORDS = ("安全验证", "验证码", "人机", "频繁", "too many", "waf")
_NOT_FOUND_ERR_KEYWORDS = ("未找到", "不存在", "已关闭", "已封禁", "已禁用", "格式不正确", "无效", "未开启", "不支持")
_MERCHANT_NO_RE = re.compile(r"^M\d{4,}$", re.I)
# 16688 官方对接码规则：大写字母、数字与连字符，4～32 位（允许输入大小写，由后端统一转大写验真）
_DOCK_CODE_RE = re.compile(r"^[A-Za-z0-9-]{4,32}$")


class Faka16688Error(RuntimeError):
    """16688 商户端客户端异常基类。"""


class Faka16688AuthError(Faka16688Error):
    """Merchant-Token 缺失或已失效，需要重新登录获取。"""


class Faka16688ChallengeError(Faka16688Error):
    """命中上游 WAF / 429 限流 / 人机校验（严禁绕过，立即退避或中止）。"""


class Faka16688ApiError(Faka16688Error):
    """上游业务接口返回非成功状态码。"""

    def __init__(self, code: Any, msg: str) -> None:
        self.code = code
        self.msg = msg
        super().__init__(f"API code={code}: {msg or 'unknown error'}")


class Faka16688TransportError(Faka16688Error):
    """网络超时、连接中断或 HTTP 5xx 传输错误。"""


def _is_faka_16688_host(host: str) -> bool:
    h = str(host or "").strip().lower().lstrip(".")
    return any(h == d or h.endswith(f".{d}") for d in _ALLOWED_HOSTS)


def _clamp_interval(value: Any) -> float:
    try:
        num = float(value) if value not in (None, "") else _DEFAULT_INTERVAL_SECONDS
    except (TypeError, ValueError):
        num = _DEFAULT_INTERVAL_SECONDS
    return max(_MIN_INTERVAL_SECONDS, min(_MAX_INTERVAL_SECONDS, num))


def _clamp_skip_minutes(value: Any, *, default: float = _DEFAULT_SKIP_RECENT_MINUTES) -> float:
    if value is None or (isinstance(value, str) and not value.strip()):
        return max(0.0, min(1440.0, float(default)))
    try:
        num = float(value)
    except (TypeError, ValueError):
        return max(0.0, min(1440.0, float(default)))
    return max(0.0, min(1440.0, round(num, 2)))


def _to_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    if value is None or value == "":
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _to_positive_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return round(num, 4) if num > 0 else None


def _to_non_negative_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return round(num, 4) if num >= 0 else None


def normalize_faka_16688_token(raw: Any, *, now_ms: Optional[int] = None) -> str:
    """
    规范化 16688 `merchant-token`：
    支持裸 Token、请求头前缀以及 `{"value": ..., "expiry": <ms>}` JSON 包装；
    若携带 `expiry` 且已过期，严格 Fail-Closed 返回空串。
    """
    text = str(raw or "").strip().strip('"').strip("'")
    if not text:
        return ""
    if text.startswith("{") and text.endswith("}"):
        try:
            obj = json.loads(text)
            if isinstance(obj, Mapping):
                expiry_raw = obj.get("expiry")
                if expiry_raw is not None:
                    try:
                        expiry_ms = int(float(expiry_raw))
                    except (TypeError, ValueError):
                        expiry_ms = None
                    if expiry_ms is not None:
                        cur_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
                        if cur_ms > expiry_ms:
                            return ""
                val = (
                    obj.get("value")
                    or obj.get("token")
                    or obj.get("merchant_token")
                    or obj.get("Merchant-Token")
                )
                text = str(val or "").strip()
        except Exception:
            pass
    for prefix in ("merchant-token:", "authorization:", "bearer "):
        if text.lower().startswith(prefix):
            text = text[len(prefix) :].strip()
            break
    return text.strip().strip('"').strip("'")


def parse_agent_keys(raw: Any) -> list[str]:
    """解析逗号/空格/换行或 16688 商家页链接中的对接码/商户号列表并去重保序。"""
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
        if "dock_code=" in s or "merchant_no=" in s:
            parts = urlsplit(s)
            qs = dict(parse_qsl(parts.query, keep_blank_values=True))
            extracted = str(qs.get("dock_code") or qs.get("merchant_no") or "").strip()
            if extracted:
                s = extracted
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def build_faka_16688_dock_page_url(
    merchant_no: str = "",
    base_url: str = FAKA_16688_DEFAULT_BASE_URL,
) -> str:
    """构造 16688 商家后台直达指定供货商商品页的 URL。"""
    base = (base_url or FAKA_16688_DEFAULT_BASE_URL).strip().rstrip("/") or FAKA_16688_DEFAULT_BASE_URL
    mno = str(merchant_no or "").strip()
    if mno:
        return f"{base}/merchant/source/merchant?merchant_no={quote(mno)}"
    return f"{base}/merchant/source"


def _load_faka_16688_source_config() -> dict[str, Any]:
    """从统一配置加载 `supply.sources.faka_16688` 配置字典。"""
    sup = get_config("supply", {})
    if not isinstance(sup, Mapping):
        return {}
    sources = sup.get("sources")
    if not isinstance(sources, Mapping):
        return {}
    entry = sources.get("faka_16688")
    return dict(entry) if isinstance(entry, Mapping) else {}


def resolve_faka_16688_profile_dir(raw: Any = None) -> Path:
    """解析 16688 专用持久化浏览器用户数据目录（默认 browser_sessions/faka_16688_merchant）。"""
    candidate = clean_text(raw)
    if not candidate:
        candidate = clean_text(os.environ.get("VIRTUAL_SHOP_FAKA_16688_PROFILE_DIR"))
    if not candidate:
        cfg = _load_faka_16688_source_config()
        candidate = clean_text(cfg.get("profile_dir"))
    p = Path(candidate).expanduser() if candidate else DEFAULT_FAKA_16688_PROFILE_DIR
    if not p.is_absolute():
        p = (_PROJECT_ROOT / p).resolve()
    else:
        p = p.resolve()
    return p


def has_faka_16688_profile(profile_dir: Optional[Path] = None) -> bool:
    """判断 16688 持久化浏览器目录是否已存在且非空初始化。"""
    target = resolve_faka_16688_profile_dir(str(profile_dir) if profile_dir is not None else None)
    if not target.is_dir():
        return False
    try:
        next(target.iterdir())
        return True
    except (StopIteration, OSError):
        return False


def _format_faka_16688_cookies(cookies: Sequence[Mapping[str, Any]]) -> str:
    """仅筛选 16688.com.cn / 16688.store 域名 Cookie 并拼装请求头字符串。"""
    pairs: list[str] = []
    seen: set[str] = set()
    for c in cookies or ():
        if not isinstance(c, Mapping):
            continue
        domain = str(c.get("domain") or "").strip().lower().lstrip(".")
        if domain and not _is_faka_16688_host(domain):
            continue
        name = str(c.get("name") or "").strip()
        val = str(c.get("value") or "").strip()
        if name and val and name not in seen:
            seen.add(name)
            pairs.append(f"{name}={val}")
    return "; ".join(pairs)


def _persist_faka_16688_auth(auth: Mapping[str, str], profile_dir: Path) -> None:
    """将 16688 登录凭证与持久化目录路径原子写入 config.local.json（不回显明文）。"""
    fields: dict[str, str] = {"profile_dir": str(profile_dir)}
    for key in ("token", "cookie", "device_key", "visitor_key"):
        val = str(auth.get(key) or "").strip()
        if val:
            fields[key] = val
    save_supply_source_credentials("faka_16688", fields)


def _import_sync_playwright() -> Any:
    try:
        from patchright.sync_api import sync_playwright  # type: ignore[import-not-found]

        return sync_playwright
    except Exception:
        try:
            from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]

            return sync_playwright
        except Exception as exc:
            raise Faka16688Error(f"未检测到 patchright/playwright 浏览器自动化依赖: {exc}") from exc


def _launch_persistent_chromium(pw: Any, profile_dir: Path, *, headless: bool) -> Any:
    """启动基于专用持久化目录的 Chromium/Chrome 上下文（严禁使用 page.route）。"""
    profile_dir.mkdir(parents=True, exist_ok=True)
    kwargs: dict[str, Any] = {
        "headless": headless,
        "channel": "chrome",
        "locale": "zh-CN",
    }
    if headless:
        # 无头读取本地会话凭证时关闭图片解码以降低内存占用
        kwargs["args"] = ["--blink-settings=imagesEnabled=false"]
    else:
        kwargs["viewport"] = None
        kwargs["args"] = ["--start-maximized"]

    try:
        return pw.chromium.launch_persistent_context(str(profile_dir), **kwargs)
    except Exception:
        kwargs.pop("channel", None)
        return pw.chromium.launch_persistent_context(str(profile_dir), **kwargs)


def _read_auth_from_context(context: Any, base_url: str) -> dict[str, str]:
    """只读读取浏览器上下文内 16688 的 localStorage/sessionStorage 凭证与 Cookie。"""
    token = ""
    device_key = ""
    visitor_key = ""
    try:
        pages = list(getattr(context, "pages", []) or [])
    except Exception:
        pages = []

    for pg in pages:
        try:
            cur_url = str(pg.url or "")
            host = urlsplit(cur_url).netloc.lower().split(":")[0]
            if not _is_faka_16688_host(host):
                continue
            storage_vals = pg.evaluate(
                """() => {
                    try {
                        return {
                            token: window.localStorage.getItem('merchant-token') || '',
                            deviceKey: window.localStorage.getItem('merchant-device-key') || '',
                            visitorLocal: window.localStorage.getItem('visitor-id') || '',
                            visitorSession: window.sessionStorage.getItem('visitor-id') || ''
                        };
                    } catch (e) {
                        return {token: '', deviceKey: '', visitorLocal: '', visitorSession: ''};
                    }
                }"""
            )
            if isinstance(storage_vals, Mapping):
                norm_tok = normalize_faka_16688_token(storage_vals.get("token"))
                if norm_tok and not token:
                    token = norm_tok
                dk = str(storage_vals.get("deviceKey") or "").strip()
                if dk and not device_key:
                    device_key = dk
                vk = str(storage_vals.get("visitorLocal") or storage_vals.get("visitorSession") or "").strip()
                if vk and not visitor_key:
                    visitor_key = vk
                if token and device_key and visitor_key:
                    break
        except Exception:
            continue

    cookie_str = ""
    try:
        base_clean = (base_url or FAKA_16688_DEFAULT_BASE_URL).strip().rstrip("/") or FAKA_16688_DEFAULT_BASE_URL
        cookies = context.cookies([base_clean, "https://www.16688.com.cn", "https://www.16688.store"])
        cookie_str = _format_faka_16688_cookies(cookies)
        if not visitor_key:
            for c in cookies or ():
                if not isinstance(c, Mapping):
                    continue
                domain = str(c.get("domain") or "").strip().lower().lstrip(".")
                if domain and not _is_faka_16688_host(domain):
                    continue
                if str(c.get("name") or "").strip() == "visitor-id":
                    val = str(c.get("value") or "").strip()
                    if val:
                        visitor_key = val
                        break
    except Exception:
        cookie_str = ""

    return {
        "token": token,
        "cookie": cookie_str,
        "device_key": device_key,
        "visitor_key": visitor_key,
    }


def parse_faka_16688_merchant_detail(
    raw: Mapping[str, Any],
    *,
    agent_key: str = "",
    source: str = "square_search",
    in_square: bool = False,
    goods_count: int = 0,
    fetched_at: str = "",
    base_url: str = FAKA_16688_DEFAULT_BASE_URL,
) -> Optional[DockMerchant]:
    """将 `POST /merchantApi/SourceMerchant/detail` 返回解析为统一 `DockMerchant`。"""
    if not isinstance(raw, Mapping):
        return None
    mno = clean_text(raw.get("merchant_no"))
    ak = clean_text(agent_key) or mno
    if not ak:
        return None
    nickname = clean_text(raw.get("nickname")) or mno or ak
    intro = clean_text(raw.get("announcement"), max_len=600)
    shop_url = clean_text(raw.get("shop_url"))
    avatar = clean_text(raw.get("avatar"))

    return DockMerchant(
        platform="faka_16688",
        agent_key=ak,
        merchant_no=mno,
        nickname=nickname,
        intro=intro,
        shop_url=shop_url,
        dock_page_url=build_faka_16688_dock_page_url(mno, base_url),
        avatar=avatar,
        goods_count=max(0, int(goods_count or 0)),
        status=_to_int(raw.get("status"), default=1) or 0,
        square_create_time=_to_int(raw.get("create_time"), default=0) or 0,
        square_refresh_time=_to_int(raw.get("update_time"), default=0) or 0,
        deposit_money=_to_non_negative_float(raw.get("deposit_money")),
        sales_count=_to_int(raw.get("sales_count"), default=0) or 0,
        agent_count=_to_int(raw.get("agent_count"), default=0) or 0,
        new_agent_audit=_to_int(raw.get("new_agent_audit"), default=None),
        contact_qq=clean_text(raw.get("contact_qq")),
        contact_wechat=clean_text(raw.get("contact_wechat")),
        source=source,
        in_square=bool(in_square),
        square_fetched_at=fetched_at,
    )


def parse_faka_16688_product_item(
    raw: Mapping[str, Any],
    *,
    merchant_no: str,
    agent_key: str = "",
    merchant: Optional[DockMerchant] = None,
    shop_stock_map: Optional[Mapping[str, Mapping[str, Any]]] = None,
    fetched_at: str = "",
    base_url: str = FAKA_16688_DEFAULT_BASE_URL,
) -> Optional[SupplyOffer]:
    """将 `POST /merchantApi/SourceGoods/list` 单条商品解析为归一化 `SupplyOffer`。"""
    if not isinstance(raw, Mapping):
        return None
    goods_no = clean_text(raw.get("goods_no"))
    if not goods_no:
        return None
    title = clean_text(raw.get("name") or raw.get("title"), max_len=200)
    if not title:
        return None

    m_obj = raw.get("merchant") if isinstance(raw.get("merchant"), Mapping) else {}
    mno = clean_text(merchant_no) or clean_text(m_obj.get("merchant_no")) or (merchant.merchant_no if merchant else "")
    ak = clean_text(agent_key) or (merchant.agent_key if merchant else "") or mno
    base = (base_url or FAKA_16688_DEFAULT_BASE_URL).strip().rstrip("/") or FAKA_16688_DEFAULT_BASE_URL
    origin_domain = urlsplit(base).netloc.lower() or "www.16688.com.cn"

    cost_price = _to_positive_float(raw.get("agent_price"))
    retail_price = _to_non_negative_float(raw.get("price"))
    supplier_cost = _to_positive_float(raw.get("cost_price"))
    if cost_price is None:
        cost_price = retail_price

    profit_gap: Optional[float] = None
    margin_pct: Optional[float] = None
    if cost_price is not None and retail_price is not None:
        profit_gap = round(retail_price - cost_price, 4)
        if retail_price > 0:
            margin_pct = round((retail_price - cost_price) * 100.0 / retail_price, 1)

    status_int = _to_int(raw.get("status"), default=1)
    stock_entry = shop_stock_map.get(goods_no) if isinstance(shop_stock_map, Mapping) else None
    stock_count: Optional[int] = None
    in_stock: Optional[bool]
    if status_int != 1:
        # 上游已下架或停售时严格 Fail-Closed 判定无货
        in_stock = False
    elif isinstance(stock_entry, Mapping):
        qty = _to_int(stock_entry.get("stock_available_quantity"), default=None)
        if qty is not None and qty > 0:
            in_stock = True
            stock_count = qty
        elif qty == -1:
            in_stock = True
            stock_count = None
        elif qty == 0:
            in_stock = False
            stock_count = 0
        else:
            in_stock = None
    else:
        # SourceGoods/list 本身不返库存字段，未联查公开店铺目录时严禁猜测有货
        in_stock = None

    dm = _to_int(raw.get("delivery_method"), default=1) or 1
    goods_type, goods_type_label, delivery_mode = _DELIVERY_METHOD_MAP.get(dm, ("card", "卡密", "auto_card"))

    src_cat_obj = raw.get("sourceCategory") if isinstance(raw.get("sourceCategory"), Mapping) else {}
    cat_obj = raw.get("category") if isinstance(raw.get("category"), Mapping) else {}
    source_category = clean_text(src_cat_obj.get("name"))
    shop_cat_name = clean_text(stock_entry.get("category_name")) if isinstance(stock_entry, Mapping) else ""
    raw_category = shop_cat_name or clean_text(cat_obj.get("name")) or source_category
    category = infer_digital_category(f"{title} {raw_category} {source_category}")

    supply_obj = raw.get("supply") if isinstance(raw.get("supply"), Mapping) else {}
    merchant_nickname = clean_text(supply_obj.get("nickname")) or (merchant.nickname if merchant else "") or mno or ak
    merchant_shop_url = merchant.shop_url if merchant else ""
    dock_url = build_faka_16688_dock_page_url(mno, base)
    item_url = f"{base}/goods/{quote(goods_no)}"

    cover = clean_text(raw.get("image") or raw.get("cover"))
    if cover and not cover.startswith(("http://", "https://")):
        cover = ""

    detail_markdown = html_to_markdown(str(raw.get("description") or ""), base_url=base, max_len=12000)

    connected = bool(raw.get("linked", False))
    summary_parts = [f"供货商:{merchant_nickname}"]
    if raw_category:
        summary_parts.append(raw_category)
    if cost_price is not None and retail_price is not None:
        summary_parts.append(f"供货¥{cost_price:g}/零售¥{retail_price:g}")
    if connected:
        summary_parts.append("已铺货")
    summary = clean_text(" · ".join(summary_parts), max_len=200)

    tags = [t for t in (goods_type_label, raw_category, "已对接" if connected else "未对接") if t]
    specs: dict[str, Any] = {
        "goods_no": goods_no,
        "goods_id": _to_int(raw.get("id")),
        "goods_type": goods_type,
        "goods_type_label": goods_type_label,
        "delivery_method": dm,
        "agent_key": ak,
        "merchant_no": mno,
        "merchant_shop_url": merchant_shop_url,
        "dock_page_url": dock_url,
        "cost_price": cost_price,
        "retail_price": retail_price,
        "supplier_cost_price": supplier_cost,
        "profit_gap": profit_gap,
        "margin_pct": margin_pct,
        "status": status_int,
        "audit_status": _to_int(raw.get("audit_status")),
        "connected": connected,
        "sales_count": _to_int(raw.get("sales_count"), default=0) or 0,
        "limit_quantity": _to_int(raw.get("limit_quantity"), default=1) or 1,
        "new_agent_audit": merchant.new_agent_audit if merchant else None,
        "source_category": source_category,
        "contact_qq": merchant.contact_qq if merchant else "",
        "contact_wechat": merchant.contact_wechat if merchant else "",
    }

    return SupplyOffer(
        source_id="faka_16688",
        external_id=goods_no,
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
        origin_platform="faka_16688",
        origin_domain=origin_domain,
        fetched_at=fetched_at or utc_now_iso(),
    )


class _Faka16688CurlTransport:
    """
    16688 统一 Chrome TLS HTTP/2 长连接传输层（委托 core/human_http.py PooledHumanPostTransport SSOT）：
    彻底替代每次请求重连 TCP/TLS 的标准库 urllib，复用 HTTP/2 长连接、动态 Cookie、域名级拟人节流与跨进程冷却。
    """

    is_pooled_human_transport = True

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        pool_key: str = "supply:faka_16688",
        proxy_url: Optional[str] = None,
    ) -> None:
        import curl_cffi  # noqa: F401  # type: ignore[import-not-found]
        from core.human_http import PooledHumanPostTransport

        self._inner = PooledHumanPostTransport(
            pool_key=str(pool_key or "supply:faka_16688").strip(),
            platform="faka_16688",
            timeout=timeout,
            proxy_url=proxy_url,
        )

    def post(
        self,
        url: str,
        *,
        use_proxy: bool = False,
        headers: Optional[dict[str, str]] = None,
        json_body: Any = None,
        timeout: Optional[float] = None,
        min_interval: Optional[float] = None,
        **kwargs: Any,
    ) -> HttpResponse:
        return self._inner.post(
            url,
            use_proxy=use_proxy,
            headers=headers,
            json_body=json_body,
            timeout=timeout,
            min_interval=min_interval,
            **kwargs,
        )

    def close(self) -> None:
        return self._inner.close()


def create_faka_16688_http_client(
    *,
    timeout: float = 15.0,
    pool_key: str = "supply:faka_16688",
    proxy_url: Optional[str] = None,
) -> Optional[_Faka16688CurlTransport]:
    """构建支持 Chrome TLS HTTP/2 长连接复用的 16688 传输客户端；未安装 curl_cffi 时返回 None。"""
    try:
        return _Faka16688CurlTransport(timeout=timeout, pool_key=pool_key, proxy_url=proxy_url)
    except Exception:
        return None


class Faka16688Client:
    """16688 商户后台 `/merchantApi` 只读采集与校验客户端（严格遵守速率限制与 Fail-Closed）。"""

    def __init__(
        self,
        *,
        token: str = "",
        cookie: str = "",
        device_key: str = "",
        visitor_key: str = "",
        base_url: str = FAKA_16688_DEFAULT_BASE_URL,
        http_client: Optional[Any] = None,
        request_interval_seconds: float = _DEFAULT_INTERVAL_SECONDS,
        timeout: float = 15.0,
        use_proxy: bool = False,
        proxy_url: Optional[str] = None,
    ) -> None:
        self.token = normalize_faka_16688_token(token)
        self.cookie = str(cookie or "").strip()
        self.device_key = str(device_key or "").strip()
        self.visitor_key = str(visitor_key or "").strip()
        self.base_url = (base_url or FAKA_16688_DEFAULT_BASE_URL).strip().rstrip("/") or FAKA_16688_DEFAULT_BASE_URL
        self.request_interval_seconds = _clamp_interval(request_interval_seconds)
        self.timeout = max(5.0, float(timeout or 15.0))
        self.use_proxy = bool(use_proxy)
        self.proxy_url = proxy_url
        self._last_req_ts: float = 0.0
        # 遵循 AGENTS.md §八：真实请求优先走 curl_cffi HTTP/2 长连接池与域名冷却保护，避免 urllib 短连接风暴
        if http_client is None or isinstance(http_client, SupplyHttpClient):
            curl_cli = create_faka_16688_http_client(
                timeout=self.timeout,
                pool_key="supply:faka_16688",
                proxy_url=proxy_url,
            )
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
        if getattr(self._client, "is_pooled_human_transport", False):
            return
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
            "Referer": f"{self.base_url}/merchant/dashboard",
        }
        if self.token:
            headers["Merchant-Token"] = self.token
        if self.device_key:
            headers["device-key"] = self.device_key
        if self.visitor_key:
            headers["visitor-key"] = self.visitor_key
            headers["visitor_key"] = self.visitor_key
        if self.cookie:
            headers["Cookie"] = self.cookie
        return headers

    def _post_api(
        self,
        path: str,
        payload: Optional[Mapping[str, Any]] = None,
        *,
        allow_not_found: bool = False,
        stop_event: Optional[threading.Event] = None,
    ) -> dict[str, Any]:
        if not self.token and not self.cookie:
            raise Faka16688AuthError("未配置 16688 Merchant-Token 或会话 Cookie")

        url = f"{self.base_url}/{path.lstrip('/')}"
        rate_waits = (3.0, 8.0)
        rate_attempt = 0

        while True:
            if stop_event is not None and stop_event.is_set():
                raise Faka16688TransportError("任务已手动停止")
            self._sleep_polite(stop_event)

            post_kwargs: dict[str, Any] = {
                "use_proxy": self.use_proxy,
                "headers": self._build_headers(),
                "json_body": dict(payload or {}),
                "timeout": self.timeout,
            }
            if getattr(self._client, "is_pooled_human_transport", False):
                post_kwargs["min_interval"] = self.request_interval_seconds
            resp = self._client.post(url, **post_kwargs)

            if resp.error:
                raise Faka16688TransportError(f"{resp.error_type or 'http_error'}: {resp.error}")

            if resp.status_code == 401:
                raise Faka16688AuthError("HTTP 401: 16688 Merchant-Token 无效或已过期")

            if resp.challenge and resp.challenge.blocked:
                if resp.challenge.blocker_type == "local_cooldown" or (
                    resp.status_code == 429 and getattr(self._client, "is_pooled_human_transport", False)
                ):
                    raise Faka16688ChallengeError(
                        resp.challenge.detail or f"命中风控限流冷却保护 ({path})"
                    )
                if resp.status_code == 429 and rate_attempt < len(rate_waits):
                    delay = rate_waits[rate_attempt]
                    rate_attempt += 1
                    logger.warning("[faka_16688] HTTP 429 限流，退避 %.1fs 后重试 (%s)", delay, path)
                    if stop_event is not None:
                        if stop_event.wait(delay):
                            raise Faka16688TransportError("任务已手动停止")
                    else:
                        time.sleep(delay)
                    continue
                raise Faka16688ChallengeError(
                    f"命中上游防护 ({resp.challenge.blocker_type}): {resp.challenge.detail}"
                )

            if resp.status_code == 429:
                if rate_attempt < len(rate_waits):
                    delay = rate_waits[rate_attempt]
                    rate_attempt += 1
                    logger.warning("[faka_16688] HTTP 429 限流，退避 %.1fs 后重试 (%s)", delay, path)
                    if stop_event is not None:
                        if stop_event.wait(delay):
                            raise Faka16688TransportError("任务已手动停止")
                    else:
                        time.sleep(delay)
                    continue
                raise Faka16688ChallengeError("HTTP 429: 触发上游请求频控限制")

            if resp.status_code == 403:
                try:
                    err_obj = json.loads(resp.text or "{}")
                except Exception:
                    err_obj = {}
                msg = clean_text(err_obj.get("msg") if isinstance(err_obj, Mapping) else "")
                if msg and any(k in msg.lower() for k in _AUTH_ERR_KEYWORDS):
                    raise Faka16688AuthError(f"HTTP 403 鉴权失败: {msg}")
                raise Faka16688ChallengeError(f"HTTP 403 被上游拒绝: {msg or 'Forbidden'}")

            if resp.status_code >= 500:
                raise Faka16688TransportError(f"HTTP {resp.status_code} 上游服务异常")

            if resp.status_code < 200 or resp.status_code >= 300:
                raise Faka16688TransportError(f"HTTP {resp.status_code} 上游响应异常")

            try:
                body = json.loads(resp.text or "")
            except Exception as exc:
                raise Faka16688TransportError(f"HTTP {resp.status_code} 响应非合法 JSON: {exc}") from exc

            if not isinstance(body, Mapping):
                raise Faka16688TransportError("响应体不是 JSON 对象")

            code = body.get("code")
            if code != 1:
                msg = clean_text(body.get("msg") or body.get("message") or "")
                low = msg.lower()
                # 先识别真正鉴权失效与风控，再按业务语义降级为未找到/通用业务异常，严禁把所有 code=0 一刀切判为掉线
                if code == 401 or any(k in low for k in _AUTH_ERR_KEYWORDS):
                    raise Faka16688AuthError(f"登录态失效 (code={code}): {msg}")
                if any(k in low for k in _CHALLENGE_ERR_KEYWORDS):
                    raise Faka16688ChallengeError(f"触发风控限制 (code={code}): {msg}")
                if allow_not_found and code == 0 and any(k in msg for k in _NOT_FOUND_ERR_KEYWORDS):
                    return {"__not_found": True, "__msg": msg}
                raise Faka16688ApiError(code, msg)

            data = body.get("data")
            if isinstance(data, Mapping):
                return dict(data)
            if isinstance(data, list):
                return {"list": data}
            return {}

    def verify_credentials(self) -> dict[str, Any]:
        """校验 16688 商户凭证连通性，仅返回非敏感商户摘要字段。"""
        try:
            self._post_api("/merchantApi/Auth/checkToken", {})
        except Faka16688ApiError as exc:
            raise Faka16688AuthError(f"Token 校验未通过: {exc}") from exc
        info = self._post_api("/merchantApi/Auth/merchantInfo", {})
        return {
            "ok": True,
            "merchant_no": info.get("merchant_no"),
            "auth": info.get("auth"),
            "create_time": info.get("create_time"),
        }

    def resolve_dock_code(
        self,
        dock_code: str,
        *,
        stop_event: Optional[threading.Event] = None,
    ) -> Optional[dict[str, Any]]:
        """解析对接码对应的供货商 `merchant_no` 与官方 `dock_code`；格式不符或未找到返回 `None`。"""
        code = str(dock_code or "").strip()
        if not code or not _DOCK_CODE_RE.match(code):
            return None
        data = self._post_api(
            "/merchantApi/Supply/resolveDockCode",
            {"dock_code": code},
            allow_not_found=True,
            stop_event=stop_event,
        )
        if data.get("__not_found"):
            return None
        mno = clean_text(data.get("merchant_no"))
        if not mno:
            return None
        return {
            "merchant_no": mno,
            "nickname": clean_text(data.get("nickname")),
            "avatar": clean_text(data.get("avatar")),
            "dock_code": clean_text(data.get("dock_code")) or code,
        }

    def fetch_merchant_detail(
        self,
        merchant_no: str,
        *,
        agent_key: str = "",
        source: str = "discovered_shop",
        in_square: bool = False,
        goods_count: int = 0,
        fetched_at: Optional[str] = None,
        stop_event: Optional[threading.Event] = None,
    ) -> Optional[DockMerchant]:
        """拉取单个 16688 供货商详情 (`/merchantApi/SourceMerchant/detail`)。"""
        mno = str(merchant_no or "").strip()
        if not mno:
            return None
        ts = fetched_at or utc_now_iso()
        data = self._post_api(
            "/merchantApi/SourceMerchant/detail",
            {"merchant_no": mno},
            allow_not_found=True,
            stop_event=stop_event,
        )
        if data.get("__not_found"):
            return None
        return parse_faka_16688_merchant_detail(
            data,
            agent_key=agent_key,
            source=source,
            in_square=in_square,
            goods_count=goods_count,
            fetched_at=ts,
            base_url=self.base_url,
        )

    def fetch_my_supply_merchants(
        self,
        *,
        max_pages: int = 30,
        page_size: int = _GOODS_PAGE_SIZE,
        stop_event: Optional[threading.Event] = None,
    ) -> list[dict[str, Any]]:
        """拉取当前商户已关联的货源商列表 (`/merchantApi/SourceMerchant/supplyList`)。"""
        out: list[dict[str, Any]] = []
        page = 1
        cap = max(1, int(max_pages or 30))
        safe_ps = max(1, min(200, int(page_size or _GOODS_PAGE_SIZE)))
        while page <= cap:
            data = self._post_api(
                "/merchantApi/SourceMerchant/supplyList",
                {"page_no": page, "page_size": safe_ps},
                stop_event=stop_event,
            )
            rows = data.get("list") if isinstance(data.get("list"), list) else []
            if not rows:
                break
            out.extend([dict(r) for r in rows if isinstance(r, Mapping)])
            total = _to_int(data.get("total"), default=0) or 0
            if len(rows) < safe_ps or (total > 0 and page * safe_ps >= total):
                break
            page += 1
        return out

    def check_agent(
        self,
        merchant_no: str,
        *,
        stop_event: Optional[threading.Event] = None,
    ) -> dict[str, Any]:
        """查询当前商户与目标供货商的代理关联状态 (`/merchantApi/SourceMerchant/checkAgent`)。"""
        mno = str(merchant_no or "").strip()
        if not mno:
            raise ValueError("merchant_no 不能为空")
        return self._post_api(
            "/merchantApi/SourceMerchant/checkAgent",
            {"merchant_no": mno},
            stop_event=stop_event,
        )

    def apply_agent(
        self,
        merchant_no: str,
        *,
        stop_event: Optional[threading.Event] = None,
    ) -> dict[str, Any]:
        """申请成为目标 16688 供货商的代理 (`/merchantApi/SourceMerchant/applyAgent`，仅绑定代理关系，绝不上架商品)。"""
        mno = str(merchant_no or "").strip()
        if not mno:
            raise ValueError("merchant_no 不能为空")
        try:
            data = self._post_api(
                "/merchantApi/SourceMerchant/applyAgent",
                {"merchant_no": mno},
                stop_event=stop_event,
            )
            return {
                "ok": True,
                "already": False,
                "status": _to_int(data.get("status"), default=1),
                "msg": "",
            }
        except Faka16688ApiError as exc:
            if any(k in exc.msg for k in ("已是", "已申请", "已存在", "重复")):
                return {"ok": True, "already": True, "status": None, "msg": exc.msg}
            raise

    def fetch_leaderboard_cards(self, *, stop_event: Optional[threading.Event] = None) -> list[dict[str, Any]]:
        """探活货源广场榜单卡片 (`/merchantApi/SourceGoods/leaderboardCards`)。"""
        data = self._post_api("/merchantApi/SourceGoods/leaderboardCards", {}, stop_event=stop_event)
        rows = data.get("list") if isinstance(data.get("list"), list) else []
        return [dict(r) for r in rows if isinstance(r, Mapping)]

    def fetch_leaderboard_goods(
        self,
        board_type: str,
        *,
        max_pages: int = 5,
        stop_event: Optional[threading.Event] = None,
    ) -> list[dict[str, Any]]:
        """按榜单类型拉取货源商品 (`/merchantApi/SourceGoods/leaderboard`)。"""
        out: list[dict[str, Any]] = []
        page = 1
        cap = max(1, int(max_pages or 5))
        while page <= cap:
            data = self._post_api(
                "/merchantApi/SourceGoods/leaderboard",
                {"type": board_type, "page_no": page, "page_size": _DEFAULT_PAGE_SIZE},
                allow_not_found=True,
                stop_event=stop_event,
            )
            if data.get("__not_found"):
                break
            rows = data.get("list") if isinstance(data.get("list"), list) else []
            if not rows:
                break
            out.extend([dict(r) for r in rows if isinstance(r, Mapping)])
            total = _to_int(data.get("total"), default=0) or 0
            if len(rows) < _DEFAULT_PAGE_SIZE or (total > 0 and page * _DEFAULT_PAGE_SIZE >= total):
                break
            page += 1
        return out

    def search_source_goods_page(
        self,
        *,
        page: int = 1,
        page_size: int = _DEFAULT_PAGE_SIZE,
        keywords: str = "",
        merchant_no: str = "",
        source_category_id: int = 0,
        sort: str = "composite",
        stop_event: Optional[threading.Event] = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """查询单页货源商品 (`/merchantApi/SourceGoods/list`)，返回 `(raw_items, total)`。"""
        payload: dict[str, Any] = {
            "page_no": int(page),
            "page_size": int(page_size),
            "source_category_id": int(source_category_id or 0),
            "keywords": str(keywords or ""),
            "merchant_no": str(merchant_no or "").strip(),
            "sort": str(sort or "composite"),
        }
        data = self._post_api("/merchantApi/SourceGoods/list", payload, stop_event=stop_event)
        total = _to_int(data.get("total"), default=0) or 0
        raw_list = data.get("list") if isinstance(data.get("list"), list) else []
        return [dict(r) for r in raw_list if isinstance(r, Mapping)], total

    def discover_square_merchants(
        self,
        *,
        seed_keywords: Sequence[str] = _DEFAULT_SEARCH_DISCOVERY_SEEDS,
        max_pages_per_seed: int = _MAX_DISCOVERY_PAGES_PER_SEED,
        existing_key_by_mno: Optional[Mapping[str, str]] = None,
        fetched_at: Optional[str] = None,
        stop_event: Optional[threading.Event] = None,
        page_cb: Optional[Callable[[int, int, int, int], None]] = None,
    ) -> tuple[list[DockMerchant], dict[str, int]]:
        """
        多通道发现 16688 货源商（已关联货源商 + 榜单 + 广场商品宽泛检索），
        并补齐 `SourceMerchant/detail` 官方商家档案。
        """
        ts = fetched_at or utc_now_iso()
        discovered_meta: dict[str, dict[str, Any]] = {}
        stats = {
            "my_supply_merchants": 0,
            "leaderboard_cards": 0,
            "discovery_pages": 0,
            "discovered_merchant_nos": 0,
            "detail_fetched": 0,
            "detail_failed": 0,
        }

        def _extract_supply_row_identity(row: Mapping[str, Any]) -> tuple[str, str]:
            m_sub = row.get("merchant") if isinstance(row.get("merchant"), Mapping) else {}
            s_sub = row.get("supply") if isinstance(row.get("supply"), Mapping) else {}
            mno_val = clean_text(m_sub.get("merchant_no") or row.get("merchant_no"))
            dc_val = clean_text(s_sub.get("dock_code") or row.get("dock_code"))
            if dc_val and not _DOCK_CODE_RE.match(dc_val):
                dc_val = ""
            return (mno_val, dc_val)

        def _record_mno(
            mno: str,
            src: str,
            in_sq: bool,
            approx_goods: int = 0,
            goods_no: str = "",
            dock_code: str = "",
        ) -> None:
            m_clean = clean_text(mno)
            if not m_clean:
                return
            ent = discovered_meta.get(m_clean)
            if ent is None:
                ent = {
                    "source": src,
                    "in_square": in_sq,
                    "goods_hint": approx_goods,
                    "goods_nos": set(),
                    "dock_code": dock_code,
                }
                discovered_meta[m_clean] = ent
            else:
                if src == "my_supply":
                    ent["source"] = "my_supply"
                ent["in_square"] = bool(ent["in_square"] or in_sq)
                ent["goods_hint"] = max(int(ent["goods_hint"]), approx_goods)
                if dock_code and not ent.get("dock_code"):
                    ent["dock_code"] = dock_code
            if goods_no:
                ent["goods_nos"].add(goods_no)
                ent["goods_hint"] = max(int(ent["goods_hint"]), len(ent["goods_nos"]))

        # 1. 已关联的我的货源商（嵌套 merchant.merchant_no + supply.dock_code）
        try:
            my_rows = self.fetch_my_supply_merchants(stop_event=stop_event)
            stats["my_supply_merchants"] = len(my_rows)
            for row in my_rows:
                mno, dc = _extract_supply_row_identity(row)
                if mno:
                    _record_mno(
                        mno,
                        "my_supply",
                        True,
                        approx_goods=_to_int(row.get("goods_count"), default=0) or 0,
                        dock_code=dc,
                    )
        except (Faka16688AuthError, Faka16688ChallengeError):
            raise
        except Faka16688Error as exc:
            logger.debug("[faka_16688] supplyList 跳过: %s", exc)

        # 2. 尝试榜单卡片（热销榜/飙升榜/新品榜等）
        try:
            cards = self.fetch_leaderboard_cards(stop_event=stop_event)
            stats["leaderboard_cards"] = len(cards)
            for card in cards[:4]:
                btype = clean_text(card.get("type"))
                if not btype:
                    continue
                b_rows = self.fetch_leaderboard_goods(btype, max_pages=3, stop_event=stop_event)
                for item in b_rows:
                    m_obj = item.get("merchant") if isinstance(item.get("merchant"), Mapping) else {}
                    mno = clean_text(m_obj.get("merchant_no") or item.get("merchant_no"))
                    _record_mno(mno, "square", True, goods_no=clean_text(item.get("goods_no")))
        except (Faka16688AuthError, Faka16688ChallengeError):
            raise
        except Faka16688Error as exc:
            logger.debug("[faka_16688] leaderboard 跳过: %s", exc)

        # 3. 探测空关键词默认展示列表（source_center_open=0 时通常仅 36 条精选，不完整）
        probe_rows, probe_total = self.search_source_goods_page(
            page=1,
            page_size=_DISCOVERY_PAGE_SIZE,
            keywords="",
            stop_event=stop_event,
        )
        stats["discovery_pages"] += 1
        if probe_rows:
            for item in probe_rows:
                m_obj = item.get("merchant") if isinstance(item.get("merchant"), Mapping) else {}
                _record_mno(clean_text(m_obj.get("merchant_no")), "square", True, goods_no=clean_text(item.get("goods_no")))
            if len(probe_rows) >= _DISCOVERY_PAGE_SIZE and (probe_total == 0 or _DISCOVERY_PAGE_SIZE < probe_total):
                max_empty_pg = min(20, max(1, int(max_pages_per_seed or _MAX_DISCOVERY_PAGES_PER_SEED)))
                pg = 2
                while pg <= max_empty_pg and (probe_total == 0 or (pg - 1) * _DISCOVERY_PAGE_SIZE < probe_total):
                    if stop_event is not None and stop_event.is_set():
                        break
                    rows, _ = self.search_source_goods_page(
                        page=pg,
                        page_size=_DISCOVERY_PAGE_SIZE,
                        keywords="",
                        stop_event=stop_event,
                    )
                    stats["discovery_pages"] += 1
                    if not rows:
                        break
                    for item in rows:
                        m_obj = item.get("merchant") if isinstance(item.get("merchant"), Mapping) else {}
                        _record_mno(clean_text(m_obj.get("merchant_no")), "square", True, goods_no=clean_text(item.get("goods_no")))
                    pg += 1

        # 4. 执行全盘关键词发现（默认用 goods_no 前缀 'G' 不变量一次拉穿全部可检索商品；若返回 0 则自动回落兜底关键词）
        seeds = [str(s) for s in (seed_keywords or ()) if str(s)]
        cap_pages = max(1, int(max_pages_per_seed or _MAX_DISCOVERY_PAGES_PER_SEED))

        def _run_seed_scan(seed_list: Sequence[str]) -> int:
            rows_hit = 0
            est_total_pages = stats["discovery_pages"] + len(seed_list) * cap_pages
            for kw in seed_list:
                if stop_event is not None and stop_event.is_set():
                    break
                for pg in range(1, cap_pages + 1):
                    if stop_event is not None and stop_event.is_set():
                        break
                    rows, tot = self.search_source_goods_page(
                        page=pg,
                        page_size=_DISCOVERY_PAGE_SIZE,
                        keywords=kw,
                        stop_event=stop_event,
                    )
                    stats["discovery_pages"] += 1
                    if not rows:
                        break
                    rows_hit += len(rows)
                    for item in rows:
                        m_obj = item.get("merchant") if isinstance(item.get("merchant"), Mapping) else {}
                        _record_mno(clean_text(m_obj.get("merchant_no")), "square_search", True, goods_no=clean_text(item.get("goods_no")))
                    if page_cb is not None:
                        cur_est = min(est_total_pages, max(stats["discovery_pages"], ((tot + _DISCOVERY_PAGE_SIZE - 1) // _DISCOVERY_PAGE_SIZE) if tot > 0 else est_total_pages))
                        page_cb(stats["discovery_pages"], cur_est, len(discovered_meta), len(rows))
                    if len(rows) < _DISCOVERY_PAGE_SIZE or (tot > 0 and pg * _DISCOVERY_PAGE_SIZE >= tot):
                        break
            return rows_hit

        hit_cnt = _run_seed_scan(seeds)
        if hit_cnt == 0 and seeds == list(_DEFAULT_SEARCH_DISCOVERY_SEEDS) and (stop_event is None or not stop_event.is_set()):
            _run_seed_scan(_FALLBACK_SEARCH_DISCOVERY_SEEDS)

        stats["discovered_merchant_nos"] = len(discovered_meta)

        merchants: list[DockMerchant] = []
        consecutive_transport = 0
        for mno, meta in discovered_meta.items():
            if stop_event is not None and stop_event.is_set():
                break
            known_ak = (existing_key_by_mno or {}).get(mno, "") or str(meta.get("dock_code") or "")
            try:
                m = self.fetch_merchant_detail(
                    mno,
                    agent_key=known_ak or mno,
                    source=str(meta["source"]),
                    in_square=bool(meta["in_square"]),
                    goods_count=int(meta["goods_hint"] or 0),
                    fetched_at=ts,
                    stop_event=stop_event,
                )
                consecutive_transport = 0
                if m is not None:
                    merchants.append(m)
                    stats["detail_fetched"] += 1
            except (Faka16688AuthError, Faka16688ChallengeError):
                raise
            except Faka16688TransportError:
                consecutive_transport += 1
                stats["detail_failed"] += 1
                if consecutive_transport >= _MAX_CONSECUTIVE_TRANSPORT_ERRORS:
                    raise
            except Faka16688ApiError:
                consecutive_transport = 0
                stats["detail_failed"] += 1

        return merchants, stats

    def fetch_merchant_goods(
        self,
        merchant_no: str,
        *,
        agent_key: str = "",
        merchant: Optional[DockMerchant] = None,
        shop_stock_map: Optional[Mapping[str, Mapping[str, Any]]] = None,
        max_pages: int = 0,
        fetched_at: Optional[str] = None,
        stop_event: Optional[threading.Event] = None,
    ) -> list[SupplyOffer]:
        """分页拉取单个 16688 供货商全部货源商品。"""
        mno = str(merchant_no or "").strip()
        if not mno:
            raise ValueError("merchant_no 不能为空")
        ts = fetched_at or utc_now_iso()
        offers: list[SupplyOffer] = []
        seen_nos: set[str] = set()
        page = 1
        cap = int(max_pages) if max_pages and max_pages > 0 else _MAX_PAGES_PER_MERCHANT

        while page <= cap:
            if stop_event is not None and stop_event.is_set():
                break
            raw_list, total = self.search_source_goods_page(
                page=page,
                page_size=_GOODS_PAGE_SIZE,
                merchant_no=mno,
                stop_event=stop_event,
            )
            if not raw_list:
                break
            added_this_page = 0
            for item in raw_list:
                offer = parse_faka_16688_product_item(
                    item,
                    merchant_no=mno,
                    agent_key=agent_key,
                    merchant=merchant,
                    shop_stock_map=shop_stock_map,
                    fetched_at=ts,
                    base_url=self.base_url,
                )
                if offer is not None and offer.external_id not in seen_nos:
                    seen_nos.add(offer.external_id)
                    offers.append(offer)
                    added_this_page += 1
            if len(raw_list) < _GOODS_PAGE_SIZE or added_this_page == 0 or (total > 0 and page * _GOODS_PAGE_SIZE >= total):
                break
            page += 1
        return offers

    def fetch_goods_detail(
        self,
        goods_no: str,
        merchant_no: str = "",
        *,
        stop_event: Optional[threading.Event] = None,
    ) -> dict[str, Any]:
        """拉取单件 16688 货源商品完整详情 (`/merchantApi/SourceGoods/detail`)。"""
        return self._post_api(
            "/merchantApi/SourceGoods/detail",
            {"goods_no": str(goods_no or "").strip(), "merchant_no": str(merchant_no or "").strip()},
            stop_event=stop_event,
        )


def extract_faka_16688_credentials_headless(
    profile_dir: Optional[Path] = None,
    *,
    base_url: str = FAKA_16688_DEFAULT_BASE_URL,
    save_to_config: bool = True,
    verify: bool = True,
    use_proxy: bool = False,
    http_client: Optional[Any] = None,
) -> dict[str, Any]:
    """
    无头模式打开 16688 持久化浏览器目录，读取 `merchant-token`、`device-key`、`visitor-id` 与 Cookie。
    注意：返回字典含内部使用的凭证字段，对外日志与输出仅允许使用脱敏掩码。
    """
    target_dir = resolve_faka_16688_profile_dir(str(profile_dir) if profile_dir is not None else None)
    base = (base_url or FAKA_16688_DEFAULT_BASE_URL).strip().rstrip("/") or FAKA_16688_DEFAULT_BASE_URL

    if not _FAKA_16688_BROWSER_LOCK.acquire(blocking=False):
        return {
            "ok": False,
            "status": "browser_busy",
            "profile_dir": str(target_dir),
            "error": "当前已有 16688 浏览器窗口正在打开或读取，请先关闭/等待完成后重试。",
        }

    try:
        if not has_faka_16688_profile(target_dir):
            return {
                "ok": False,
                "status": "profile_missing",
                "profile_dir": str(target_dir),
                "error": f"尚未在 {target_dir} 初始化 16688 登录会话，请先执行一次浏览器登录。",
            }

        try:
            sync_playwright = _import_sync_playwright()
        except Faka16688Error as exc:
            return {
                "ok": False,
                "status": "browser_unavailable",
                "profile_dir": str(target_dir),
                "error": str(exc),
            }

        captured: dict[str, str] = {"token": "", "cookie": "", "device_key": "", "visitor_key": ""}
        page_html = ""
        try:
            with sync_playwright() as pw:
                context = _launch_persistent_chromium(pw, target_dir, headless=True)
                try:
                    page = context.pages[0] if context.pages else context.new_page()
                    page.set_default_timeout(_HEADLESS_AUTH_TIMEOUT_MS)
                    page.goto(f"{base}/merchant/dashboard", wait_until="domcontentloaded")
                    deadline = time.monotonic() + 4.5
                    while time.monotonic() < deadline:
                        captured = _read_auth_from_context(context, base)
                        if captured.get("token"):
                            break
                        time.sleep(0.3)
                    if not captured.get("token"):
                        try:
                            page_html = page.content() or ""
                        except Exception:
                            page_html = ""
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
                "error": f"无头浏览器启动或读取失败: {exc}",
            }

        token = captured.get("token", "")
        cookie_str = captured.get("cookie", "")
        device_key = captured.get("device_key", "")
        visitor_key = captured.get("visitor_key", "")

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
                "error": "浏览器目录内未检测到有效的 merchant-token，登录态可能已过期，请重新弹出浏览器登录。",
            }

        if save_to_config:
            _persist_faka_16688_auth(captured, target_dir)

        verify_info: dict[str, Any] = {}
        if verify:
            cli = Faka16688Client(
                token=token,
                cookie=cookie_str,
                device_key=device_key,
                visitor_key=visitor_key,
                base_url=base,
                http_client=http_client,
                use_proxy=use_proxy,
            )
            try:
                verify_info = cli.verify_credentials()
            except Faka16688AuthError as exc:
                return {
                    "ok": False,
                    "status": FetchStatus.AUTH_REQUIRED.value,
                    "profile_dir": str(target_dir),
                    "masked_token": mask_secret(token),
                    "error": f"本地会话 Token 已失效，请重新打开浏览器登录: {exc}",
                }
            except Faka16688ChallengeError as exc:
                return {
                    "ok": False,
                    "status": FetchStatus.CHALLENGE_BLOCKED.value,
                    "profile_dir": str(target_dir),
                    "error": str(exc),
                }
            except Faka16688Error as exc:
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
            "device_key": device_key,
            "visitor_key": visitor_key,
            "masked_token": mask_secret(token),
            "masked_cookie": mask_secret(cookie_str),
            "profile_dir": str(target_dir),
            "verified": bool(verify),
            "merchant_no": verify_info.get("merchant_no"),
            "auth": verify_info.get("auth"),
            "create_time": verify_info.get("create_time"),
        }
    finally:
        _FAKA_16688_BROWSER_LOCK.release()


def interactive_login_faka_16688(
    profile_dir: Optional[Path] = None,
    *,
    base_url: str = FAKA_16688_DEFAULT_BASE_URL,
    timeout_seconds: int = _INTERACTIVE_LOGIN_TIMEOUT_SECONDS,
    save_to_config: bool = True,
    verify: bool = True,
    use_proxy: bool = False,
    status_cb: Optional[Callable[[dict[str, Any]], None]] = None,
    stop_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    """
    弹出可见 Chrome 窗口打开 16688 商户后台供用户手工登录；
    登录成功并捕获凭证后立即写入本地配置，关闭窗口后完成校验并返回脱敏摘要。
    """
    target_dir = resolve_faka_16688_profile_dir(str(profile_dir) if profile_dir is not None else None)
    base = (base_url or FAKA_16688_DEFAULT_BASE_URL).strip().rstrip("/") or FAKA_16688_DEFAULT_BASE_URL

    def _emit(info: dict[str, Any]) -> None:
        if status_cb is not None:
            try:
                status_cb(dict(info))
            except Exception:
                pass

    if not _FAKA_16688_BROWSER_LOCK.acquire(blocking=False):
        return {
            "ok": False,
            "status": "browser_busy",
            "profile_dir": str(target_dir),
            "error": "当前已有 16688 浏览器窗口正在打开，请先关闭后再试。",
        }

    captured: dict[str, str] = {"token": "", "cookie": "", "device_key": "", "visitor_key": ""}
    try:
        sync_playwright = _import_sync_playwright()
        target_dir.mkdir(parents=True, exist_ok=True)
        closed_event = threading.Event()
        with sync_playwright() as pw:
            context = _launch_persistent_chromium(pw, target_dir, headless=False)
            context.on("close", lambda *_: closed_event.set())
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.goto(f"{base}/merchant/dashboard", wait_until="domcontentloaded")
                _emit({
                    "phase": "waiting_login",
                    "token_captured": False,
                    "profile_dir": str(target_dir),
                    "message": "浏览器已打开：请完成 16688 账号登录，确认进入商户后台后直接关闭浏览器窗口即可。",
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
                    auth_now = _read_auth_from_context(context, base)
                    if auth_now.get("token") and auth_now != captured:
                        first_hit = not bool(captured.get("token"))
                        captured = auth_now
                        if save_to_config:
                            _persist_faka_16688_auth(captured, target_dir)
                        if first_hit:
                            _emit({
                                "phase": "captured",
                                "token_captured": True,
                                "masked_token": mask_secret(captured["token"]),
                                "profile_dir": str(target_dir),
                                "message": (
                                    f"已捕获 16688 登录凭证 ({mask_secret(captured['token'])}) "
                                    "并写入本地配置，您可以直接关闭浏览器窗口！"
                                ),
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
        _FAKA_16688_BROWSER_LOCK.release()

    if not captured.get("token"):
        headless_res = extract_faka_16688_credentials_headless(
            target_dir,
            base_url=base,
            save_to_config=save_to_config,
            verify=verify,
            use_proxy=use_proxy,
        )
        if headless_res.get("ok"):
            return {
                "ok": True,
                "status": FetchStatus.OK.value,
                "token_captured": True,
                "masked_token": headless_res.get("masked_token", ""),
                "masked_cookie": headless_res.get("masked_cookie", ""),
                "profile_dir": str(target_dir),
                "verified": bool(headless_res.get("verified", False)),
                "merchant_no": headless_res.get("merchant_no"),
                "auth": headless_res.get("auth"),
                "create_time": headless_res.get("create_time"),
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
        cli = Faka16688Client(
            token=captured.get("token", ""),
            cookie=captured.get("cookie", ""),
            device_key=captured.get("device_key", ""),
            visitor_key=captured.get("visitor_key", ""),
            base_url=base,
            use_proxy=use_proxy,
        )
        try:
            verify_info = cli.verify_credentials()
            verified = True
        except Faka16688Error as exc:
            return {
                "ok": False,
                "status": FetchStatus.AUTH_REQUIRED.value,
                "token_captured": True,
                "masked_token": mask_secret(captured.get("token", "")),
                "profile_dir": str(target_dir),
                "error": f"登录凭证校验未通过: {exc}",
            }
        finally:
            cli.close()

    return {
        "ok": True,
        "status": FetchStatus.OK.value,
        "token_captured": True,
        "masked_token": mask_secret(captured.get("token", "")),
        "masked_cookie": mask_secret(captured.get("cookie", "")),
        "profile_dir": str(target_dir),
        "verified": verified,
        "merchant_no": verify_info.get("merchant_no"),
        "auth": verify_info.get("auth"),
        "create_time": verify_info.get("create_time"),
    }


def _build_16688_discovery_state(
    *,
    started_at: str,
    effective_skip_minutes: float,
    explicit_keys: list[str],
) -> dict[str, Any]:
    return {
        "task_kind": "pull",
        "platform": "faka_16688",
        "phase": "auth",
        "mode": "single_merchant" if explicit_keys else "pull",
        "started_at": started_at,
        "finished_at": "",
        "duration_ms": 0,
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
        "stale_deactivated": 0,
        "shops_total_discovered": 0,
        "shops_without_agent_key": 0,
        "shops_recent_skipped": 0,
        "shops_total": 0,
        "shops_processed": 0,
        "shops_active": 0,
        "shops_closed": 0,
        "shops_not_found": 0,
        "shops_waf_blocked": 0,
        "shops_failed": 0,
        "llm_pending_total": 0,
        "llm_skipped_cached": 0,
        "llm_batches_total": 0,
        "llm_batches_done": 0,
        "llm_batches_failed": 0,
        "llm_keys_found": 0,
        "llm_keys_verified": 0,
        "llm_merchants_added": 0,
        "llm_model_used": "",
        "agents_applied": 0,
        "agents_already": 0,
        "agents_failed": 0,
        "current_merchant": "",
        "stopped": False,
        "ok": False,
        "status": "running",
        "error": "",
        "recent_errors": [],
    }


def sync_faka_16688_square(
    store: Optional[SupplyStore],
    config: Optional[Mapping[str, Any]] = None,
    *,
    agent_keys: Optional[Sequence[str]] = None,
    skip_recent_minutes: Optional[float] = None,
    max_discovery_pages: int = _MAX_DISCOVERY_PAGES_PER_SEED,
    max_merchants: int = 0,
    max_goods_pages_per_merchant: int = 0,
    request_interval_seconds: Optional[float] = None,
    include_shop_discovery: bool = True,
    enrich_public_stock: bool = True,
    probe_custom_aliases: bool = True,
    shop_interval_seconds: Optional[float] = None,
    llm_batch_size: int = 40,
    dry_run: bool = False,
    stop_event: Optional[threading.Event] = None,
    progress_cb: Optional[Callable[[dict[str, Any]], None]] = None,
    http_client: Optional[Any] = None,
    shop_http_client: Optional[Any] = None,
    llm_caller: Optional[Callable[..., tuple[Optional[Any], dict[str, Any]]]] = None,
    profile_dir: Optional[Path] = None,
    auto_headless_auth: bool = True,
    auto_apply_agent: bool = False,
) -> dict[str, Any]:
    """
    16688 卡网两阶段全量同步编排器（对标链动小铺 `sync_ldxp_square`）：
    - 阶段 0：校验凭证，若过期且存在持久化浏览器会话则无头自动续签；
    - 阶段 1A：后台发现供货商（已关联 + 榜单 + 宽泛检索 + `SourceMerchant/detail`）；
    - 阶段 1B：全网 16688 店铺公开档案补齐（`/shopApi/shop/detail` + `/goods/G...` 反查）；
    - 阶段 1C：低档大模型批量提码 + `resolveDockCode` 严格验真 + 别名验证；
    - 阶段 2：按供货商增量拉取 `SourceGoods/list` 并联查公开库存目录落盘 `supply_offers`。
    """
    from supply.faka_16688_shops import (
        Faka16688PublicShopClient,
        extract_faka_16688_shop_agent_keys_with_llm,
        extract_faka_16688_shop_slug,
        sync_faka_16688_shops,
    )

    cfg = dict(config or {})
    base_url = str(cfg.get("base_url") or FAKA_16688_DEFAULT_BASE_URL).strip() or FAKA_16688_DEFAULT_BASE_URL
    interval = _clamp_interval(
        request_interval_seconds if request_interval_seconds is not None else cfg.get("request_interval_seconds")
    )
    explicit_keys = parse_agent_keys(list(agent_keys) if agent_keys is not None else [])
    extra_keys = parse_agent_keys(cfg.get("extra_agent_keys"))
    raw_skip = skip_recent_minutes if skip_recent_minutes is not None else cfg.get("skip_recent_minutes")
    effective_skip_minutes = 0.0 if explicit_keys else _clamp_skip_minutes(raw_skip, default=_DEFAULT_SKIP_RECENT_MINUTES)

    started_at = utc_now_iso()
    start_mono = time.monotonic()
    target_profile = resolve_faka_16688_profile_dir(str(profile_dir) if profile_dir is not None else cfg.get("profile_dir"))
    state = _build_16688_discovery_state(
        started_at=started_at,
        effective_skip_minutes=effective_skip_minutes,
        explicit_keys=explicit_keys,
    )

    def _emit(payload: dict[str, Any]) -> None:
        if progress_cb is not None:
            try:
                progress_cb(dict(payload))
            except Exception:
                pass

    def _finish(res: dict[str, Any], *, is_clean_full: bool = False) -> dict[str, Any]:
        out = dict(res)
        if not out.get("finished_at"):
            out["finished_at"] = utc_now_iso()
        if not out.get("duration_ms"):
            out["duration_ms"] = int((time.monotonic() - start_mono) * 1000)
        if store is not None and not dry_run and not explicit_keys:
            try:
                persist_dock_source_status(
                    store,
                    platform="faka_16688",
                    meta=Faka16688SourceAdapter.meta,
                    result=out,
                    method="faka_16688_square_sync",
                    is_complete_snapshot=is_clean_full,
                    enabled_effective=bool(cfg["enabled"]) if "enabled" in cfg else None,
                )
            except Exception as exc:
                logger.warning("[faka_16688] 保存状态摘要失败: %s", exc)
        _emit(out)
        return out

    token = normalize_faka_16688_token(cfg.get("token"))
    cookie = str(cfg.get("cookie") or "").strip()
    device_key = str(cfg.get("device_key") or "").strip()
    visitor_key = str(cfg.get("visitor_key") or "").strip()
    auth_refreshed_once = False

    def _can_headless_auth() -> bool:
        return bool(auto_headless_auth and has_faka_16688_profile(target_profile))

    def _try_headless_auth(reason: str) -> tuple[str, str, str, str, str, str]:
        state["phase"] = "auth"
        state["current_merchant"] = reason
        _emit(state)
        res = extract_faka_16688_credentials_headless(
            target_profile,
            base_url=base_url,
            save_to_config=(not dry_run),
            verify=True,
            use_proxy=bool(cfg.get("use_proxy", False)),
            http_client=http_client,
        )
        if res.get("ok"):
            return (
                str(res.get("token") or ""),
                str(res.get("cookie") or ""),
                str(res.get("device_key") or ""),
                str(res.get("visitor_key") or ""),
                "",
                "",
            )
        return (
            "",
            "",
            "",
            "",
            str(res.get("status") or FetchStatus.AUTH_REQUIRED.value),
            str(res.get("error") or "无头读取 16688 会话失败"),
        )

    if not token and not cookie:
        if _can_headless_auth():
            auth_refreshed_once = True
            token, cookie, device_key, visitor_key, err_st, err_msg = _try_headless_auth(
                "正在从持久化浏览器无头提取 16688 凭证..."
            )
            if not token and not cookie:
                return _finish({
                    **state,
                    "ok": False,
                    "status": err_st,
                    "finished_at": utc_now_iso(),
                    "duration_ms": int((time.monotonic() - start_mono) * 1000),
                    "error": err_msg,
                    "recent_errors": [err_msg],
                })
        else:
            msg = "尚未登录 16688，请先打开浏览器登录并保存凭证后再拉取。"
            return _finish({
                **state,
                "ok": False,
                "status": FetchStatus.AUTH_REQUIRED.value,
                "finished_at": utc_now_iso(),
                "duration_ms": int((time.monotonic() - start_mono) * 1000),
                "error": msg,
                "recent_errors": [msg],
            })

    if store is not None and not dry_run:
        store.ensure_indexes()

    def _make_client(tok: str, ck: str, dk: str, vk: str) -> Faka16688Client:
        return Faka16688Client(
            token=tok,
            cookie=ck,
            device_key=dk,
            visitor_key=vk,
            base_url=base_url,
            http_client=http_client,
            request_interval_seconds=interval,
            use_proxy=bool(cfg.get("use_proxy", False)),
            proxy_url=cfg.get("proxy_url") if "proxy_url" in cfg else None,
        )

    client = _make_client(token, cookie, device_key, visitor_key)
    pub_shop_client = Faka16688PublicShopClient(
        base_url=base_url,
        http_client=shop_http_client,
        request_interval_seconds=shop_interval_seconds or interval,
        use_proxy=bool(cfg.get("use_proxy", False)),
        proxy_url=cfg.get("proxy_url") if "proxy_url" in cfg else None,
    )
    state["phase"] = "merchants" if not explicit_keys else "goods"
    state["current_merchant"] = ""
    _emit(state)

    fetched_merchants: list[DockMerchant] = []
    fatal_status = ""

    def _resolve_and_fetch_merchant(
        raw_key: str,
        *,
        source_tag: str = "manual_agent_key",
    ) -> Optional[DockMerchant]:
        key = str(raw_key or "").strip()
        if not key:
            return None
        if _MERCHANT_NO_RE.match(key):
            return client.fetch_merchant_detail(
                key.upper(),
                agent_key=key.upper(),
                source=source_tag,
                in_square=False,
                fetched_at=started_at,
                stop_event=stop_event,
            )
        resolved = client.resolve_dock_code(key, stop_event=stop_event)
        if not resolved:
            return None
        mno = resolved["merchant_no"]
        official_code = resolved["dock_code"] or key
        detail = client.fetch_merchant_detail(
            mno,
            agent_key=official_code,
            source=source_tag,
            in_square=False,
            fetched_at=started_at,
            stop_event=stop_event,
        )
        if detail is not None:
            return detail
        return DockMerchant(
            platform="faka_16688",
            agent_key=official_code,
            merchant_no=mno,
            nickname=resolved.get("nickname") or official_code,
            avatar=resolved.get("avatar") or "",
            dock_page_url=build_faka_16688_dock_page_url(mno, base_url),
            source=source_tag,
            in_square=False,
            square_fetched_at=started_at,
        )

    try:
        # 阶段 1A: 发现 16688 货源商（若凭证过期且可无头续签，自动重试一次）
        if not explicit_keys:
            existing_key_by_mno: dict[str, str] = {}
            if store is not None and not dry_run:
                for mr in store.iter_dock_merchant_shop_rows(platform="faka_16688"):
                    mno_e = clean_text(mr.get("merchant_no"))
                    ak_e = clean_text(mr.get("agent_key"))
                    if mno_e and ak_e and ak_e != mno_e:
                        existing_key_by_mno[mno_e] = ak_e

            def _on_disc_page(pg_done: int, pg_total: int, m_cnt: int, _row_cnt: int) -> None:
                state["merchant_pages_done"] = pg_done
                state["merchant_pages_total"] = pg_total
                state["merchants_square_total"] = m_cnt
                state["merchants_total"] = m_cnt
                _emit(state)

            for _attempt in range(2):
                fatal_status = ""
                state["error"] = ""
                try:
                    fetched_merchants, _disc_stats = client.discover_square_merchants(
                        max_pages_per_seed=max_discovery_pages,
                        existing_key_by_mno=existing_key_by_mno,
                        fetched_at=started_at,
                        stop_event=stop_event,
                        page_cb=_on_disc_page,
                    )
                    break
                except Faka16688AuthError as exc:
                    if not auth_refreshed_once and _can_headless_auth():
                        auth_refreshed_once = True
                        nt, nck, ndk, nvk, err_st, err_msg = _try_headless_auth("凭证失效，正在无头重提 16688 会话...")
                        if nt or nck:
                            token, cookie, device_key, visitor_key = nt, nck, ndk, nvk
                            client.close()
                            client = _make_client(token, cookie, device_key, visitor_key)
                            state["phase"] = "merchants"
                            state["current_merchant"] = ""
                            continue
                        fatal_status = err_st
                        state["error"] = err_msg
                        break
                    fatal_status = FetchStatus.AUTH_REQUIRED.value
                    state["error"] = str(exc)
                    break
                except Faka16688ChallengeError as exc:
                    fatal_status = FetchStatus.CHALLENGE_BLOCKED.value
                    state["error"] = str(exc)
                    break
                except Faka16688Error as exc:
                    fatal_status = FetchStatus.ERROR.value
                    state["error"] = str(exc)
                    break

            for ek in extra_keys:
                if fatal_status or (stop_event is not None and stop_event.is_set()):
                    break
                try:
                    em = _resolve_and_fetch_merchant(ek, source_tag="manual_agent_key")
                    if em is not None and not any(x.agent_key == em.agent_key for x in fetched_merchants):
                        fetched_merchants.append(em)
                except (Faka16688AuthError, Faka16688ChallengeError) as exc:
                    fatal_status = FetchStatus.AUTH_REQUIRED.value if isinstance(exc, Faka16688AuthError) else FetchStatus.CHALLENGE_BLOCKED.value
                    state["error"] = str(exc)
                    break
                except Faka16688Error as exc:
                    state["recent_errors"] = (state["recent_errors"] + [f"extra({ek}): {exc}"])[-10:]

            if fetched_merchants and store is not None and not dry_run:
                store.upsert_dock_merchants(fetched_merchants, platform="faka_16688", mark_missing_square_inactive=False)
            if extra_keys and store is not None and not dry_run:
                unresolved_extra = [k for k in extra_keys if not any(m.agent_key.lower() == k.lower() for m in fetched_merchants)]
                if unresolved_extra:
                    store.ensure_dock_manual_merchants(unresolved_extra, platform="faka_16688", fetched_at=started_at, base_url=base_url)

            if fatal_status:
                state["stopped"] = bool(stop_event is not None and stop_event.is_set())
                return _finish({
                    **state,
                    "ok": False,
                    "status": fatal_status,
                    "finished_at": utc_now_iso(),
                    "duration_ms": int((time.monotonic() - start_mono) * 1000),
                })

            if stop_event is not None and stop_event.is_set():
                state["stopped"] = True
                return _finish({
                    **state,
                    "ok": False,
                    "status": FetchStatus.PARTIAL.value,
                    "finished_at": utc_now_iso(),
                    "duration_ms": int((time.monotonic() - start_mono) * 1000),
                })

            # 阶段 1B + 1C: 补齐公开店铺档案 + 低档大模型提码 + resolveDockCode 严格验真
            if include_shop_discovery and store is not None and not dry_run:
                def _on_shop_subprogress(sh_st: dict[str, Any]) -> None:
                    if sh_st.get("phase") == "seeds":
                        return
                    state["phase"] = "shops"
                    for k in (
                        "shops_total_discovered",
                        "shops_without_agent_key",
                        "shops_recent_skipped",
                        "shops_total",
                        "shops_processed",
                        "shops_active",
                        "shops_closed",
                        "shops_not_found",
                        "shops_waf_blocked",
                        "shops_failed",
                        "current_merchant",
                    ):
                        if k in sh_st:
                            state[k] = sh_st[k]
                    if sh_st.get("phase") == "done":
                        state["current_merchant"] = ""
                    _emit(state)

                shop_res = sync_faka_16688_shops(
                    store,
                    cfg,
                    only_without_agent_key=False,
                    only_new_shops=True,
                    skip_recent_minutes=effective_skip_minutes,
                    request_interval_seconds=shop_interval_seconds,
                    stop_event=stop_event,
                    progress_cb=_on_shop_subprogress,
                    http_client=shop_http_client,
                )
                if shop_res.get("stopped"):
                    state["stopped"] = True
                    return _finish({
                        **state,
                        "ok": False,
                        "status": FetchStatus.PARTIAL.value,
                        "finished_at": utc_now_iso(),
                        "duration_ms": int((time.monotonic() - start_mono) * 1000),
                    })
                if shop_res.get("error"):
                    state["recent_errors"] = (state["recent_errors"] + [f"1B店铺档案: {shop_res['error']}"])[-10:]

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
                        "llm_model_used",
                    ):
                        if k in lm_st:
                            state[k] = lm_st[k]
                    _emit(state)

                llm_res = extract_faka_16688_shop_agent_keys_with_llm(
                    store,
                    base_url=base_url,
                    batch_size=llm_batch_size,
                    preset_model_group="low",
                    auto_add_merchants=False,
                    stop_event=stop_event,
                    progress_cb=_on_llm_subprogress,
                    llm_caller=llm_caller,
                )
                if llm_res.get("stopped"):
                    state["stopped"] = True
                    return _finish({
                        **state,
                        "ok": False,
                        "status": FetchStatus.PARTIAL.value,
                        "finished_at": utc_now_iso(),
                        "duration_ms": int((time.monotonic() - start_mono) * 1000),
                    })
                if llm_res.get("llm_errors"):
                    state["recent_errors"] = (state["recent_errors"] + [f"1C模型提码: {llm_res['llm_errors'][-1]}"])[-10:]

                # 对待校验的非广场店铺对接码执行 `resolveDockCode` 严格验真，防止无效码/别名错入供货商库；
                # 优先验证高置信度大模型提码，再探测自定义店铺别名
                all_16688_shops = store.list_dock_shops_for_sync(platform="faka_16688", only_without_agent_key=False)
                all_16688_shops.sort(
                    key=lambda s: (0 if (s.agent_key and s.agent_key_verified is None) else 1, -int(s.wide_offer_count or 0), s.shop_slug_key)
                )
                verified_merchants: list[DockMerchant] = []
                for sh in all_16688_shops:
                    if stop_event is not None and stop_event.is_set():
                        state["stopped"] = True
                        break
                    if sh.agent_key and sh.agent_key_verified is None:
                        try:
                            resolved = client.resolve_dock_code(sh.agent_key, stop_event=stop_event)
                        except Faka16688AuthError as exc:
                            fatal_status = FetchStatus.AUTH_REQUIRED.value
                            state["error"] = str(exc)
                            break
                        except Faka16688ChallengeError as exc:
                            fatal_status = FetchStatus.CHALLENGE_BLOCKED.value
                            state["error"] = str(exc)
                            break
                        except Faka16688Error:
                            continue
                        if resolved:
                            mno = resolved["merchant_no"]
                            off_code = resolved["dock_code"] or sh.agent_key
                            store.update_dock_shop_info(
                                sh.shop_slug_key,
                                platform="faka_16688",
                                agent_key=off_code,
                                agent_key_verified=True,
                                merchant_no=mno,
                            )
                            if off_code != sh.agent_key:
                                store.delete_unverified_dock_discovered_merchant(sh.agent_key, platform="faka_16688")
                            state["llm_keys_verified"] += 1
                            try:
                                dm = client.fetch_merchant_detail(
                                    mno,
                                    agent_key=off_code,
                                    source="discovered_shop",
                                    in_square=bool(sh.in_square),
                                    fetched_at=started_at,
                                    stop_event=stop_event,
                                )
                            except Faka16688AuthError as exc:
                                fatal_status = FetchStatus.AUTH_REQUIRED.value
                                state["error"] = str(exc)
                                break
                            except Faka16688ChallengeError as exc:
                                fatal_status = FetchStatus.CHALLENGE_BLOCKED.value
                                state["error"] = str(exc)
                                break
                            except Faka16688Error:
                                dm = None
                            if dm is not None:
                                verified_merchants.append(dm)
                        else:
                            store.update_dock_shop_info(
                                sh.shop_slug_key,
                                platform="faka_16688",
                                agent_key="",
                                agent_key_verified=False,
                            )
                            store.delete_unverified_dock_discovered_merchant(sh.agent_key, platform="faka_16688")
                    elif probe_custom_aliases and sh.shop_status == "active" and sh.shop_alias and not sh.agent_key and not sh.alias_probed:
                        if not _DOCK_CODE_RE.match(sh.shop_alias):
                            store.update_dock_shop_info(sh.shop_slug_key, platform="faka_16688", alias_probed=True)
                            continue
                        try:
                            resolved = client.resolve_dock_code(sh.shop_alias, stop_event=stop_event)
                            store.update_dock_shop_info(sh.shop_slug_key, platform="faka_16688", alias_probed=True)
                            if resolved:
                                mno = resolved["merchant_no"]
                                off_code = resolved["dock_code"] or sh.shop_alias
                                dm = client.fetch_merchant_detail(
                                    mno,
                                    agent_key=off_code,
                                    source="discovered_shop",
                                    in_square=bool(sh.in_square),
                                    fetched_at=started_at,
                                    stop_event=stop_event,
                                )
                                dm_slug = extract_faka_16688_shop_slug(dm.shop_url).lower() if dm else ""
                                if dm is not None and dm_slug in (sh.shop_slug_key, sh.shop_alias.lower()):
                                    store.update_dock_shop_info(
                                        sh.shop_slug_key,
                                        platform="faka_16688",
                                        agent_key=off_code,
                                        agent_key_source="verified_alias",
                                        agent_key_verified=True,
                                        merchant_no=mno,
                                    )
                                    state["llm_keys_verified"] += 1
                                    verified_merchants.append(dm)
                        except Faka16688AuthError as exc:
                            fatal_status = FetchStatus.AUTH_REQUIRED.value
                            state["error"] = str(exc)
                            break
                        except Faka16688ChallengeError as exc:
                            fatal_status = FetchStatus.CHALLENGE_BLOCKED.value
                            state["error"] = str(exc)
                            break
                        except Faka16688Error:
                            continue

                if verified_merchants:
                    store.upsert_dock_merchants(verified_merchants, platform="faka_16688", mark_missing_square_inactive=False)
                    state["llm_merchants_added"] += len(verified_merchants)

                if fatal_status:
                    return _finish({
                        **state,
                        "ok": False,
                        "status": fatal_status,
                        "finished_at": utc_now_iso(),
                        "duration_ms": int((time.monotonic() - start_mono) * 1000),
                    })
                if state["stopped"]:
                    return _finish({
                        **state,
                        "ok": False,
                        "status": FetchStatus.PARTIAL.value,
                        "finished_at": utc_now_iso(),
                        "duration_ms": int((time.monotonic() - start_mono) * 1000),
                    })

        # 阶段 2: 逐供货商增量拉取商品目录 + 公开店铺库存补齐
        if not explicit_keys:
            state["merchants_square_total"] = max(state["merchants_square_total"], len(fetched_merchants))

        target_keys = explicit_keys if explicit_keys else None
        if store is not None and not dry_run:
            if explicit_keys:
                resolved_explicit: list[DockMerchant] = []
                for ek in explicit_keys:
                    try:
                        em = _resolve_and_fetch_merchant(ek, source_tag="manual_agent_key")
                        if em is not None:
                            resolved_explicit.append(em)
                    except Faka16688AuthError as exc:
                        fatal_status = FetchStatus.AUTH_REQUIRED.value
                        state["error"] = str(exc)
                        break
                    except Faka16688ChallengeError as exc:
                        fatal_status = FetchStatus.CHALLENGE_BLOCKED.value
                        state["error"] = str(exc)
                        break
                    except Faka16688Error as exc:
                        state["recent_errors"] = (state["recent_errors"] + [f"manual({ek}): {exc}"])[-10:]
                if fatal_status:
                    return _finish({
                        **state,
                        "ok": False,
                        "status": fatal_status,
                        "finished_at": utc_now_iso(),
                        "duration_ms": int((time.monotonic() - start_mono) * 1000),
                    })
                if resolved_explicit:
                    store.upsert_dock_merchants(resolved_explicit, platform="faka_16688", mark_missing_square_inactive=False)
                    target_keys = [m.agent_key for m in resolved_explicit]
                else:
                    store.ensure_dock_manual_merchants(explicit_keys, platform="faka_16688", fetched_at=started_at, base_url=base_url)

            eligible_queue = store.list_dock_merchants_for_sync(
                platform="faka_16688",
                include_empty=True,
                skip_synced_within_hours=0.0,
                only_agent_keys=target_keys,
            )
        else:
            if explicit_keys:
                eligible_queue = []
                for ek in explicit_keys:
                    em = _resolve_and_fetch_merchant(ek, source_tag="manual_agent_key")
                    if em is not None:
                        eligible_queue.append(em)
            else:
                eligible_queue = list(fetched_merchants)

        if effective_skip_minutes > 0.0:
            from supply.ldxp_square import is_iso_within_minutes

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
        state["merchants_skipped"] = recent_skipped_cnt

        if int(max_merchants or 0) > 0:
            sync_queue = sync_queue[: int(max_merchants)]

        # 可选显式开启：在拉取商品前为未关联商家一键申请代理，并通过 supplyList 回收官方对接码（绝不上架至个人店铺）
        if auto_apply_agent and not dry_run and sync_queue:
            state["phase"] = "apply_agent"
            state["current_merchant"] = ""
            _emit(state)

            def _parse_bound_rows(rows: Sequence[Mapping[str, Any]]) -> tuple[set[str], dict[str, str]]:
                mnos: set[str] = set()
                dc_map: dict[str, str] = {}
                for r in rows:
                    m_sub = r.get("merchant") if isinstance(r.get("merchant"), Mapping) else {}
                    s_sub = r.get("supply") if isinstance(r.get("supply"), Mapping) else {}
                    mno_v = clean_text(m_sub.get("merchant_no") or r.get("merchant_no"))
                    dc_v = clean_text(s_sub.get("dock_code") or r.get("dock_code"))
                    if mno_v:
                        mnos.add(mno_v)
                        if dc_v and _DOCK_CODE_RE.match(dc_v):
                            dc_map[mno_v] = dc_v
                return mnos, dc_map

            already_bound_mnos: set[str] = set()
            bound_dock_by_mno: dict[str, str] = {}
            try:
                already_bound_mnos, bound_dock_by_mno = _parse_bound_rows(
                    client.fetch_my_supply_merchants(max_pages=30, stop_event=stop_event)
                )
            except Faka16688AuthError as exc:
                fatal_status = FetchStatus.AUTH_REQUIRED.value
                state["error"] = str(exc)
            except Faka16688ChallengeError as exc:
                state["recent_errors"] = (state["recent_errors"] + [f"supplyList限流: {exc}"])[-10:]
            except Faka16688Error as exc:
                state["recent_errors"] = (state["recent_errors"] + [f"supplyList跳过: {exc}"])[-10:]

            apply_halted = bool(fatal_status)
            for m in sync_queue:
                if stop_event is not None and stop_event.is_set():
                    state["stopped"] = True
                    break
                if apply_halted:
                    break
                mno = clean_text(m.merchant_no) or (m.agent_key.upper() if _MERCHANT_NO_RE.match(m.agent_key) else "")
                if not mno or mno in already_bound_mnos:
                    if mno in already_bound_mnos:
                        state["agents_already"] += 1
                    continue
                state["current_merchant"] = f"申请代理 {m.nickname or mno}"
                _emit(state)
                try:
                    app_res = client.apply_agent(mno, stop_event=stop_event)
                    already_bound_mnos.add(mno)
                    if app_res.get("already"):
                        state["agents_already"] += 1
                    else:
                        state["agents_applied"] += 1
                except Faka16688AuthError as exc:
                    fatal_status = FetchStatus.AUTH_REQUIRED.value
                    state["error"] = str(exc)
                    apply_halted = True
                    break
                except Faka16688ChallengeError as exc:
                    apply_halted = True
                    state["recent_errors"] = (state["recent_errors"] + [f"申请代理遇限流暂停 ({mno}): {exc}"])[-10:]
                    break
                except Faka16688ApiError as exc:
                    if any(k in exc.msg for k in ("上限", "最多", "限制")):
                        apply_halted = True
                        state["recent_errors"] = (state["recent_errors"] + [f"申请代理触顶停止 ({mno}): {exc.msg}"])[-10:]
                        break
                    state["agents_failed"] += 1
                    state["recent_errors"] = (state["recent_errors"] + [f"applyAgent({mno}): {exc.msg}"])[-10:]

            if fatal_status or state["stopped"]:
                return _finish({
                    **state,
                    "ok": False,
                    "status": fatal_status or FetchStatus.PARTIAL.value,
                    "finished_at": utc_now_iso(),
                    "duration_ms": int((time.monotonic() - start_mono) * 1000),
                })

            if state["agents_applied"] > 0:
                try:
                    _, post_dc_map = _parse_bound_rows(
                        client.fetch_my_supply_merchants(max_pages=30, stop_event=stop_event)
                    )
                    bound_dock_by_mno.update(post_dc_map)
                except Faka16688Error:
                    pass

            if bound_dock_by_mno:
                alias_to_canon_shop: dict[str, str] = {}
                known_shop_keys: set[str] = set()
                if store is not None:
                    for existing_sh in store.list_dock_shops_for_sync(platform="faka_16688"):
                        known_shop_keys.add(existing_sh.shop_slug_key)
                        if existing_sh.shop_alias and existing_sh.shop_alias.lower() != existing_sh.shop_slug_key:
                            alias_to_canon_shop[existing_sh.shop_alias.lower()] = existing_sh.shop_slug_key
                upgraded_merchants: list[DockMerchant] = []
                for qi, qm in enumerate(sync_queue):
                    qm_mno = clean_text(qm.merchant_no) or (qm.agent_key.upper() if _MERCHANT_NO_RE.match(qm.agent_key) else "")
                    real_dc = bound_dock_by_mno.get(qm_mno, "")
                    if real_dc and qm.agent_key != real_dc:
                        new_qm = qm.model_copy(update={"agent_key": real_dc, "merchant_no": qm_mno})
                        sync_queue[qi] = new_qm
                        upgraded_merchants.append(new_qm)
                    if real_dc and store is not None:
                        s_slug = extract_faka_16688_shop_slug(qm.shop_url).lower()
                        target_slug = alias_to_canon_shop.get(s_slug, s_slug)
                        if target_slug and target_slug in known_shop_keys:
                            store.update_dock_shop_info(
                                target_slug,
                                platform="faka_16688",
                                agent_key=real_dc,
                                agent_key_source="supply_list",
                                agent_key_verified=True,
                                merchant_no=qm_mno,
                            )
                if upgraded_merchants and store is not None:
                    store.upsert_dock_merchants(upgraded_merchants, platform="faka_16688", mark_missing_square_inactive=False)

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
                mno = clean_text(m.merchant_no)
                if not mno:
                    if _MERCHANT_NO_RE.match(m.agent_key):
                        mno = m.agent_key.upper()
                    else:
                        resolved = client.resolve_dock_code(m.agent_key, stop_event=stop_event)
                        if resolved:
                            mno = resolved["merchant_no"]
                            if store is not None and not dry_run:
                                store.update_dock_merchant_goods_stats(m.agent_key, platform="faka_16688", merchant_no=mno)
                        else:
                            state["merchants_failed"] += 1
                            err_txt = f"{m.agent_key}: 对接码未匹配到 16688 货源商"
                            state["recent_errors"] = (state["recent_errors"] + [err_txt])[-10:]
                            if store is not None and not dry_run:
                                store.update_dock_merchant_goods_stats(m.agent_key, platform="faka_16688", last_goods_error="对接码未匹配到货源商")
                            idx += 1
                            _emit(state)
                            continue

                stock_map: dict[str, dict[str, Any]] = {}
                shop_slug = extract_faka_16688_shop_slug(m.shop_url)
                if enrich_public_stock and shop_slug:
                    try:
                        stock_map = pub_shop_client.fetch_shop_goods_catalog(shop_slug, stop_event=stop_event)
                    except Faka16688ChallengeError:
                        # 保护出口 IP：公开接口命中 403/429/本地冷却时立即停止整轮继续发包，严禁吞掉风控信号继续扫剩余店铺
                        logger.warning("[faka_16688] 公开库存补齐命中风控保护，立即中止本轮同步防伤 IP (%s)", shop_slug)
                        raise
                    except Faka16688Error:
                        stock_map = {}

                offers = client.fetch_merchant_goods(
                    mno,
                    agent_key=m.agent_key,
                    merchant=m,
                    shop_stock_map=stock_map,
                    max_pages=max_goods_pages_per_merchant,
                    fetched_at=item_ts,
                    stop_event=stop_event,
                )
                consecutive_transport_errors = 0
                interrupted_mid_merchant = bool(stop_event is not None and stop_event.is_set())

                if store is not None and not dry_run:
                    if offers:
                        store.upsert_offers("faka_16688", offers, deactivate_missing=False)
                    if int(max_goods_pages_per_merchant or 0) == 0 and not interrupted_mid_merchant:
                        deact = store.deactivate_stale_dock_merchant_offers(
                            m.agent_key,
                            [o.external_id for o in offers],
                            platform="faka_16688",
                            merchant_no=mno,
                        )
                        stale_deactivated += deact
                        stats = summarize_merchant_goods(offers, synced_at=item_ts)
                        stats["merchant_no"] = mno
                        stats["goods_count"] = len(offers)
                        store.update_dock_merchant_goods_stats(m.agent_key, platform="faka_16688", **stats)
                else:
                    collected_offers_preview.extend(offers)

                state["offers_upserted"] += len(offers)
                state["merchants_processed"] += 1
                if interrupted_mid_merchant:
                    state["stopped"] = True
                    break
                idx += 1
            except Faka16688AuthError as exc:
                if not auth_refreshed_once and _can_headless_auth():
                    auth_refreshed_once = True
                    nt, nck, ndk, nvk, err_st, err_msg = _try_headless_auth("凭证中途过期，正在无头续签后继续...")
                    if nt or nck:
                        token, cookie, device_key, visitor_key = nt, nck, ndk, nvk
                        client.close()
                        client = _make_client(token, cookie, device_key, visitor_key)
                        state["phase"] = "goods"
                        continue
                    fatal_status = err_st
                    state["error"] = err_msg
                    break
                fatal_status = FetchStatus.AUTH_REQUIRED.value
                state["error"] = str(exc)
                break
            except Faka16688ChallengeError as exc:
                fatal_status = FetchStatus.CHALLENGE_BLOCKED.value
                state["error"] = str(exc)
                break
            except Faka16688TransportError as exc:
                if stop_event is not None and stop_event.is_set():
                    state["stopped"] = True
                    break
                consecutive_transport_errors += 1
                state["merchants_failed"] += 1
                err_txt = f"{m.agent_key}: {exc}"
                state["recent_errors"] = (state["recent_errors"] + [err_txt])[-10:]
                if store is not None and not dry_run:
                    store.update_dock_merchant_goods_stats(m.agent_key, platform="faka_16688", last_goods_error=str(exc))
                if consecutive_transport_errors >= _MAX_CONSECUTIVE_TRANSPORT_ERRORS:
                    fatal_status = FetchStatus.UNREACHABLE.value
                    state["error"] = f"连续 {consecutive_transport_errors} 家 16688 商家网络请求失败，已触发熔断停止: {exc}"
                    break
                idx += 1
            except Faka16688ApiError as exc:
                consecutive_transport_errors = 0
                state["merchants_failed"] += 1
                err_txt = f"{m.agent_key}: {exc}"
                state["recent_errors"] = (state["recent_errors"] + [err_txt])[-10:]
                if store is not None and not dry_run:
                    store.update_dock_merchant_goods_stats(m.agent_key, platform="faka_16688", last_goods_error=str(exc))
                idx += 1

            _emit(state)

        is_clean_full = (
            not explicit_keys
            and not fatal_status
            and not state["stopped"]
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
            stale_deactivated += store.deactivate_stale_offers("faka_16688", started_at)

        if fatal_status:
            final_status = fatal_status
            ok = False
        elif state["stopped"] or state["merchants_failed"] > 0 or int(max_merchants or 0) > 0:
            final_status = FetchStatus.PARTIAL.value
            ok = False if state["stopped"] else True
        else:
            final_status = FetchStatus.OK.value
            ok = True

        finished_at = utc_now_iso()
        duration_ms = int((time.monotonic() - start_mono) * 1000)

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
        return _finish(result, is_clean_full=is_clean_full)
    finally:
        client.close()
        pub_shop_client.close()


class Faka16688SourceAdapter(BaseSourceAdapter):
    """16688 卡网货源广场适配器：需本机配置有效 Merchant-Token，未配凭证默认 Fail-Closed。"""

    meta = SourceMeta(
        source_id="faka_16688",
        display_name="16688 卡网货源广场 (16688.com.cn)",
        section=1,
        section_name="1. 聚合比价雷达 / 卡网发卡导航",
        homepage="https://www.16688.com.cn",
        monetization_mode="resale_api",
        compliance_zone="isolated_grey",
        default_enabled=False,
        requires_auth=True,
        auth_fields=["token", "cookie", "device_key", "visitor_key"],
        notes="需配置本机商户后台 Merchant-Token（localStorage['merchant-token']），支持拉取 16688 货源供货商名片与货源商品。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        t0 = time.monotonic()
        token = normalize_faka_16688_token(config.get("token"))
        cookie = str(config.get("cookie") or "").strip()
        device_key = str(config.get("device_key") or "").strip()
        visitor_key = str(config.get("visitor_key") or "").strip()
        if not token and not cookie:
            return self.make_result(
                status=FetchStatus.AUTH_REQUIRED,
                method="faka_16688_square_api",
                duration_ms=int((time.monotonic() - t0) * 1000),
                blocker_type="auth_required",
                blocker_detail="未配置 16688 Merchant-Token 或会话 Cookie（已 Fail-Closed 跳过）。",
                requirements_to_unblock="在工作台「1c. 货源广场」切换至 16688 登录，或运行 python run_16688.py --mode login。",
            )

        base_url = str(config.get("base_url") or FAKA_16688_DEFAULT_BASE_URL).strip() or FAKA_16688_DEFAULT_BASE_URL
        interval = _clamp_interval(config.get("request_interval_seconds"))
        max_disc_pages = _to_int(config.get("max_discovery_pages"), default=2) or 2
        max_m = _to_int(config.get("max_merchants"), default=20) or 20
        max_g_pages = _to_int(config.get("max_goods_pages_per_merchant"), default=5) or 5
        extra_keys = parse_agent_keys(config.get("extra_agent_keys"))

        sq_client = Faka16688Client(
            token=token,
            cookie=cookie,
            device_key=device_key,
            visitor_key=visitor_key,
            base_url=base_url,
            http_client=client,
            request_interval_seconds=interval,
            use_proxy=bool(config.get("use_proxy", False)),
        )
        now_iso = utc_now_iso()
        offers: list[SupplyOffer] = []
        notes: list[str] = []
        try:
            merchants, _disc_stats = sq_client.discover_square_merchants(
                max_pages_per_seed=max_disc_pages,
                fetched_at=now_iso,
            )
            queue = list(merchants)
            for k in extra_keys:
                if _MERCHANT_NO_RE.match(k):
                    if not any(m.merchant_no == k.upper() for m in queue):
                        m_extra = sq_client.fetch_merchant_detail(k.upper(), agent_key=k.upper(), source="manual_agent_key", fetched_at=now_iso)
                        if m_extra:
                            queue.append(m_extra)
                else:
                    res = sq_client.resolve_dock_code(k)
                    if res and not any(m.merchant_no == res["merchant_no"] for m in queue):
                        m_extra = sq_client.fetch_merchant_detail(
                            res["merchant_no"],
                            agent_key=res["dock_code"],
                            source="manual_agent_key",
                            fetched_at=now_iso,
                        )
                        if m_extra:
                            queue.append(m_extra)

            capped_queue = queue[:max_m]
            failed_cnt = 0
            for m in capped_queue:
                mno = m.merchant_no or m.agent_key
                try:
                    items = sq_client.fetch_merchant_goods(
                        mno,
                        agent_key=m.agent_key,
                        merchant=m,
                        max_pages=max_g_pages,
                        fetched_at=now_iso,
                    )
                    offers.extend(items)
                except (Faka16688AuthError, Faka16688ChallengeError):
                    raise
                except Faka16688Error as exc:
                    failed_cnt += 1
                    notes.append(f"{m.agent_key}: {exc}")

            is_full = len(merchants) <= max_m and failed_cnt == 0
            status = FetchStatus.OK if is_full else FetchStatus.PARTIAL
            return self.make_result(
                status=status,
                offers=offers,
                is_complete_snapshot=is_full,
                method="faka_16688_square_api",
                http_status=200,
                duration_ms=int((time.monotonic() - t0) * 1000),
                blocker_type="partial_cap_or_error" if not is_full else "",
                blocker_detail="; ".join(notes[:5]) if notes else "",
                data_quality_notes=f"本次抓取 {len(capped_queue)} 家 16688 商家、{len(offers)} 条商品（完整全量请运行 python run_16688.py 或在工作台 1c 触发）。",
            )
        except Faka16688AuthError as exc:
            return self.make_result(
                status=FetchStatus.AUTH_REQUIRED,
                offers=offers,
                method="faka_16688_square_api",
                http_status=401,
                duration_ms=int((time.monotonic() - t0) * 1000),
                blocker_type="auth_required",
                blocker_detail=str(exc),
                requirements_to_unblock="16688 Merchant-Token 已过期或无效，请在浏览器重新登录 16688.com.cn。",
            )
        except Faka16688ChallengeError as exc:
            return self.make_result(
                status=FetchStatus.CHALLENGE_BLOCKED,
                offers=offers,
                method="faka_16688_square_api",
                http_status=403,
                duration_ms=int((time.monotonic() - t0) * 1000),
                blocker_type="challenge_blocked",
                blocker_detail=str(exc),
            )
        except Faka16688TransportError as exc:
            return self.make_result(
                status=FetchStatus.UNREACHABLE,
                offers=offers,
                method="faka_16688_square_api",
                duration_ms=int((time.monotonic() - t0) * 1000),
                blocker_type="transport_error",
                blocker_detail=str(exc),
            )
        finally:
            sq_client.close()


def run_faka_16688_task(
    *,
    mode: str = "pull",
    skip_recent_minutes: Optional[float] = None,
    profile_dir: str = "",
    base_url: str = "",
    request_interval_seconds: Optional[float] = None,
    extra_agent_keys: Optional[Sequence[str]] = None,
    auto_headless_auth: bool = True,
    auto_apply_agent: bool = False,
    dry_run: bool = False,
) -> int:
    """
    16688 卡网统一 CLI 入口：
    - `login`: 弹出专用浏览器登录并保存凭证；
    - `check`: 校验本地保存的凭证或持久化会话连通性；
    - `shops`: 仅执行公开店铺档案收集与低档大模型批量提码（无需登录态）；
    - `pull`: 两阶段全量拉取（后台发现 + 公开店铺/模型提码 + 验真 + 增量商品同步）。
    """
    configure_console_encoding()
    cfg = _load_faka_16688_source_config()
    merged_extra = parse_agent_keys([
        *parse_agent_keys(cfg.get("extra_agent_keys")),
        *parse_agent_keys(list(extra_agent_keys) if extra_agent_keys is not None else []),
    ])
    if merged_extra:
        cfg["extra_agent_keys"] = ", ".join(merged_extra)

    pdir = resolve_faka_16688_profile_dir(profile_dir or cfg.get("profile_dir"))
    base = str(base_url or cfg.get("base_url") or FAKA_16688_DEFAULT_BASE_URL).strip() or FAKA_16688_DEFAULT_BASE_URL
    use_proxy = bool(cfg.get("use_proxy", False))
    eff_mode = str(mode or "pull").strip().lower()

    if eff_mode not in ("login", "check", "shops", "pull"):
        print(
            f"[faka_16688] 不支持的模式 {eff_mode!r}，仅支持 'login'、'check'、'shops' 或 'pull'。",
            file=sys.stderr,
        )
        return 2

    if eff_mode == "login":
        print(f"[faka_16688] 正在启动专用持久化登录浏览器，会话目录: {pdir}", flush=True)

        def _on_login_status(st: dict[str, Any]) -> None:
            if st.get("message"):
                print(f"[faka_16688_login] {st['message']}", flush=True)

        res = interactive_login_faka_16688(
            pdir,
            base_url=base,
            save_to_config=(not dry_run),
            verify=True,
            use_proxy=use_proxy,
            status_cb=_on_login_status,
        )
        if res.get("ok"):
            print(
                f"[faka_16688] 登录并校验成功 | merchant_no={res.get('merchant_no') or '-'} | "
                f"token={res.get('masked_token', '')} | 会话已保存至 {pdir}",
                flush=True,
            )
            return 0
        print(
            f"[faka_16688] 登录未完成 ({res.get('status')}): {res.get('error', '未知原因')}",
            file=sys.stderr,
        )
        return 1

    if eff_mode == "check":
        token = normalize_faka_16688_token(cfg.get("token"))
        cookie = str(cfg.get("cookie") or "").strip()
        device_key = str(cfg.get("device_key") or "").strip()
        visitor_key = str(cfg.get("visitor_key") or "").strip()
        if token or cookie:
            cli = Faka16688Client(
                token=token,
                cookie=cookie,
                device_key=device_key,
                visitor_key=visitor_key,
                base_url=base,
                use_proxy=use_proxy,
            )
            try:
                info = cli.verify_credentials()
                print(
                    f"[faka_16688] 凭证有效 | merchant_no={info.get('merchant_no') or '-'} | "
                    f"token={mask_secret(token)} | 会话目录={pdir}",
                    flush=True,
                )
                return 0
            except Faka16688AuthError:
                pass
            except Faka16688Error as exc:
                print(f"[faka_16688] 凭证校验失败: {exc}", file=sys.stderr)
                return 1
            finally:
                cli.close()

        headless_res = extract_faka_16688_credentials_headless(
            pdir,
            base_url=base,
            save_to_config=(not dry_run),
            verify=True,
            use_proxy=use_proxy,
        )
        if headless_res.get("ok"):
            print(
                f"[faka_16688] 已从持久化会话恢复并验证成功 | merchant_no={headless_res.get('merchant_no') or '-'} | "
                f"token={headless_res.get('masked_token', '')} | 会话目录={pdir}",
                flush=True,
            )
            return 0
        print(
            f"[faka_16688] 本地凭证不可用 ({headless_res.get('status')}): {headless_res.get('error', '请先运行登录')}",
            file=sys.stderr,
        )
        return 1

    def _run_pull_with_store() -> int:
        store = None if dry_run else SupplyStore()
        try:
            if store is not None:
                store.ping()

            if eff_mode == "shops":
                from supply.faka_16688_shops import (
                    extract_faka_16688_shop_agent_keys_with_llm,
                    sync_faka_16688_shops,
                )

                shop_res = sync_faka_16688_shops(
                    store,
                    cfg,
                    only_without_agent_key=False,
                    only_new_shops=True,
                    skip_recent_minutes=skip_recent_minutes,
                    request_interval_seconds=request_interval_seconds,
                    dry_run=dry_run,
                )
                print(
                    f"[16688 1B 店铺档案] 总发现={shop_res.get('shops_total_discovered')} | "
                    f"商品反查={shop_res.get('goods_fallback_resolved', 0)}/{shop_res.get('goods_fallback_candidates', 0)} | "
                    f"拉取={shop_res.get('shops_processed')}/{shop_res.get('shops_total')} "
                    f"(active={shop_res.get('shops_active')}, closed={shop_res.get('shops_closed', 0)}, "
                    f"not_found={shop_res.get('shops_not_found')}, merged={shop_res.get('shops_merged_aliases', 0)})",
                    flush=True,
                )
                if store is not None and not dry_run:
                    llm_res = extract_faka_16688_shop_agent_keys_with_llm(
                        store,
                        base_url=base,
                        preset_model_group="low",
                        auto_add_merchants=True,
                    )
                    print(
                        f"[16688 1C 模型提码] 待提={llm_res.get('llm_pending_total')} (缓存跳过={llm_res.get('llm_skipped_cached')}) | "
                        f"提取对接码={llm_res.get('llm_keys_found')} | 新增商家={llm_res.get('llm_merchants_added')} "
                        f"(model={llm_res.get('llm_model_used') or 'low'})",
                        flush=True,
                    )
                return 0 if shop_res.get("ok") else 1

            track: dict[str, Any] = {
                "auth_printed": False,
                "last_m_page": 0,
                "shops_banner": False,
                "last_shop_done": -1,
                "llm_banner": False,
                "last_llm_batch": -1,
                "apply_banner": False,
                "goods_banner": False,
                "last_goods_done": -1,
            }

            def _on_progress(st: dict[str, Any]) -> None:
                phase = st.get("phase")
                if phase == "auth" and st.get("current_merchant") and not track["auth_printed"]:
                    track["auth_printed"] = True
                    print(f"[0/2 凭证准备] {st['current_merchant']}", flush=True)
                elif phase == "merchants":
                    pg = int(st.get("merchant_pages_done") or 0)
                    tot_pg = int(st.get("merchant_pages_total") or 0)
                    if pg > track["last_m_page"] and (pg == 1 or pg % 10 == 0 or (tot_pg > 0 and pg == tot_pg)):
                        track["last_m_page"] = pg
                        print(
                            f"[1A 货源发现] 第 {pg}/{tot_pg or '?'} 页 | 已发现商家={st.get('merchants_square_total', 0)}",
                            flush=True,
                        )
                elif phase == "shops":
                    tot = int(st.get("shops_total") or 0)
                    done = int(st.get("shops_processed") or 0) + int(st.get("shops_failed") or 0)
                    if not track["shops_banner"]:
                        track["shops_banner"] = True
                        print(
                            f"[1B 全网店铺] 累计 {st.get('shops_total_discovered', 0)} 家，"
                            f"跳过历史 {st.get('shops_recent_skipped', 0)} 家，本次拉取 {tot} 家...",
                            flush=True,
                        )
                    if tot > 0 and done > track["last_shop_done"] and (done % 25 == 0 or done == tot):
                        track["last_shop_done"] = done
                        print(
                            f"[1B 店铺档案 {done}/{tot}] active={st.get('shops_active', 0)} "
                            f"closed={st.get('shops_closed', 0)} not_found={st.get('shops_not_found', 0)} "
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
                            print(f"[1C 模型提码] 全部命中缓存 ({st.get('llm_skipped_cached', 0)} 家)，跳过", flush=True)
                        else:
                            print(f"[1C 模型提码] 待提取 {pend} 家，分 {tot_b} 批调用低档模型...", flush=True)
                    if tot_b > 0 and done_b > track["last_llm_batch"] and done_b > 0:
                        track["last_llm_batch"] = done_b
                        print(
                            f"[1C 模型批次 {done_b}/{tot_b}] 提取对接码={st.get('llm_keys_found', 0)}",
                            flush=True,
                        )
                elif phase == "apply_agent":
                    if not track["apply_banner"]:
                        track["apply_banner"] = True
                        print("[1D 关联代理] 正在为未关联供货商申请代理并回收官方对接码...", flush=True)
                elif phase == "goods":
                    tot = int(st.get("merchants_total") or 0)
                    done = int(st.get("merchants_processed") or 0) + int(st.get("merchants_failed") or 0)
                    if not track["goods_banner"]:
                        track["goods_banner"] = True
                        if auto_apply_agent:
                            print(
                                f"[1D 关联代理完成] 新申请={st.get('agents_applied', 0)} "
                                f"已关联={st.get('agents_already', 0)} 失败={st.get('agents_failed', 0)}",
                                flush=True,
                            )
                        print(
                            f"[2/2 增量拉取商品] 待拉取 {tot} 家商家（跳过近期 {st.get('merchants_recent_skipped', 0)} 家）...",
                            flush=True,
                        )
                    if tot > 0 and done > track["last_goods_done"] and (done % 10 == 0 or done == tot):
                        track["last_goods_done"] = done
                        print(
                            f"[2/2 商品进度 {done}/{tot}] 累计入库商品={st.get('offers_upserted', 0)} "
                            f"失败={st.get('merchants_failed', 0)}",
                            flush=True,
                        )

            summary = sync_faka_16688_square(
                store,
                cfg,
                skip_recent_minutes=skip_recent_minutes,
                request_interval_seconds=request_interval_seconds,
                dry_run=dry_run,
                progress_cb=_on_progress,
                profile_dir=pdir,
                auto_headless_auth=auto_headless_auth,
                auto_apply_agent=auto_apply_agent,
            )
            print(
                f"[faka_16688] 完成 status={summary.get('status')} | 发现商家={summary.get('merchants_square_total')} | "
                f"新店铺档案={summary.get('shops_processed', 0)}/{summary.get('shops_total', 0)} | "
                f"模型提码={summary.get('llm_keys_found', 0)}(验真={summary.get('llm_keys_verified', 0)}) | "
                f"商品拉取={summary.get('merchants_processed')}/{summary.get('merchants_total')} | "
                f"入库商品={summary.get('offers_upserted')}",
                flush=True,
            )
            if summary.get("error"):
                print(f"[faka_16688] 中断/错误: {summary['error']}", file=sys.stderr)
            elif summary.get("recent_errors"):
                print(f"[faka_16688] 局部警告: {summary['recent_errors'][-1]}", file=sys.stderr)
            return 0 if summary.get("ok") else 1
        except (SupplyStoreError, ValueError) as exc:
            print(f"[faka_16688] 执行失败: {exc}", file=sys.stderr)
            return 1
        finally:
            if store is not None:
                store.close()

    if eff_mode == "pull" and not dry_run:
        lock = CrossProcessFileLock(get_dock_sync_lock_path("faka_16688"), blocking=False)
        try:
            with lock:
                return _run_pull_with_store()
        except SyncLockBusyError:
            print("[faka_16688] 检测到另一同步进程（如 run_sync.py 或工作台）正在拉取 16688，本次已跳过。", flush=True)
            return 0

    return _run_pull_with_store()


if __name__ == "__main__":
    raise SystemExit(run_faka_16688_task(mode="pull"))
