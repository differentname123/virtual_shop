# -*- coding: utf-8 -*-
"""16688 卡网全网公开店铺汇总、`/shopApi` 档案与库存查询客户端、以及大模型对接码提取（无需登录态）。"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from typing import Any, Callable, Mapping, Optional, Sequence
from urllib.parse import quote, unquote, urlsplit

from supply.base import clean_text, utc_now_iso
from supply.dock_common import (
    _LLM_EXTRACT_BATCH_SIZE,
    export_dock_shops_csv_text as export_faka_16688_shops_csv_text,
    extract_dock_shop_agent_keys_with_llm,
    normalize_shop_link_buttons,
)
from supply.faka_16688 import (
    FAKA_16688_DEFAULT_BASE_URL,
    Faka16688ApiError,
    Faka16688ChallengeError,
    Faka16688TransportError,
    create_faka_16688_http_client,
)
from supply.http_client import SupplyHttpClient
from supply.origin import normalize_host
from supply.schema import DockShop, FetchStatus
from supply.store import SupplyStore

logger = logging.getLogger("virtual_shop.supply.faka_16688_shops")

_WIDE_NAME_CAP_PER_SHOP = 10  # 单店保留最多 10 个宽泛库历史店名变体，防止数组无限膨胀
_DEFAULT_SHOP_INFO_INTERVAL_SECONDS = 0.35
# 公开店铺接口礼貌限速：最低 0.15s，防止高频抓取触发上游 429 频控
_MIN_INTERVAL_SECONDS = 0.15
_MAX_INTERVAL_SECONDS = 10.0
_DEFAULT_SKIP_RECENT_MINUTES = 30.0
_MAX_CONSECUTIVE_TRANSPORT_ERRORS = 5
_RATELIMIT_COOLDOWN_WAITS: tuple[float, ...] = (20.0, 45.0)
_CHALLENGE_ERR_KEYWORDS = ("安全验证", "验证码", "人机", "频繁", "too many", "waf")
_CLOSED_MSG_KEYWORDS = ("已关闭", "关闭交易", "停止交易", "已打烊", "暂停营业", "暂时休息")
_NOT_FOUND_MSG_KEYWORDS = ("不存在", "未找到", "已封禁", "已禁用")
_GOODS_NO_RE = re.compile(r"^[A-Za-z0-9_-]{4,40}$")


def _is_faka_16688_host(host: str) -> bool:
    h = str(host or "").strip().lower().removeprefix("www.")
    return bool(
        h
        and (
            h == "16688.com.cn"
            or h.endswith(".16688.com.cn")
            or h == "16688.store"
            or h.endswith(".16688.store")
        )
    )


def _clamp_interval(value: Any, *, default: float = _DEFAULT_SHOP_INFO_INTERVAL_SECONDS) -> float:
    try:
        num = float(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        num = default
    return max(_MIN_INTERVAL_SECONDS, min(_MAX_INTERVAL_SECONDS, num))


def _to_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    if value is None or value == "":
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _to_non_negative_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return round(num, 4) if num >= 0 else None


def extract_faka_16688_shop_slug(url: str) -> str:
    """从 16688 URL（支持 16688.com.cn / 16688.store）确定性提取 `/shop/<slug>`。"""
    raw = str(url or "").strip()
    if not raw or not raw.startswith(("http://", "https://")):
        return ""
    host = normalize_host(raw)
    if not _is_faka_16688_host(host):
        return ""
    try:
        path = urlsplit(raw).path
    except Exception:
        return ""
    parts = [unquote(p).strip() for p in path.split("/") if p.strip()]
    if len(parts) >= 2 and parts[0].lower() == "shop":
        slug = parts[1].strip()
        if slug and not any(ch.isspace() for ch in slug):
            return slug
    return ""


def extract_faka_16688_goods_no(url: str) -> str:
    """从 16688 商品链接确定性提取 `/goods/<goods_no>`。"""
    raw = str(url or "").strip()
    if not raw or not raw.startswith(("http://", "https://")):
        return ""
    host = normalize_host(raw)
    if not _is_faka_16688_host(host):
        return ""
    try:
        path = urlsplit(raw).path
    except Exception:
        return ""
    parts = [unquote(p).strip() for p in path.split("/") if p.strip()]
    if len(parts) >= 2 and parts[0].lower() == "goods":
        gno = parts[1].strip()
        if _GOODS_NO_RE.match(gno):
            return gno
    return ""


def extract_faka_16688_shop_slug_from_offer(doc: Mapping[str, Any]) -> tuple[str, str]:
    """
    按 8 路确定性规则从宽泛比价库报价中提取 `(shop_slug, 提取路径)`；
    绝不猜测或截断无效字符串。
    """
    if not isinstance(doc, Mapping):
        return ("", "")

    direct = extract_faka_16688_shop_slug(str(doc.get("url") or ""))
    if direct:
        return (direct, "offer_url")

    specs = doc.get("specs")
    if isinstance(specs, Mapping):
        sp_url = extract_faka_16688_shop_slug(str(specs.get("shop_url") or ""))
        if sp_url:
            return (sp_url, "specs_shop_url")

        sc = str(specs.get("shop_code") or "").strip()
        if sc and "/" not in sc and not any(ch.isspace() for ch in sc):
            return (sc, "specs_shop_code")

        for key_name in ("shop_slug", "shop_token", "source_id"):
            val = str(specs.get(key_name) or "").strip()
            if val.lower().startswith("16688-") and len(val) > 6:
                cand = val[6:].strip()
                if cand and "/" not in cand and not any(ch.isspace() for ch in cand):
                    return (cand, f"specs_{key_name}")

        shop_profile = str(specs.get("shop_profile") or "").strip()
        if shop_profile:
            try:
                segs = [unquote(p).strip() for p in urlsplit(shop_profile).path.split("/") if p.strip()]
            except Exception:
                segs = []
            if segs:
                last = segs[-1]
                if last.lower().startswith("16688-") and len(last) > 6:
                    cand = last[6:].strip()
                    if cand and not any(ch.isspace() for ch in cand):
                        return (cand, "specs_shop_profile")

        plat = str(specs.get("platform") or "").strip()
        if "/" in plat:
            left, right = plat.split("/", 1)
            if left.strip().lower() in ("16688", "16688卡网", "鲸软16688"):
                cand = right.strip()
                if cand and "/" not in cand and not any(ch.isspace() for ch in cand):
                    return (cand, "specs_platform")

    return ("", "")


def build_faka_16688_shop_url(shop_no_or_alias: str, base_url: str = FAKA_16688_DEFAULT_BASE_URL) -> str:
    """统一拼装标准 16688 店铺网址 `https://www.16688.com.cn/shop/<shop_no>`。"""
    base = (base_url or FAKA_16688_DEFAULT_BASE_URL).strip().rstrip("/") or FAKA_16688_DEFAULT_BASE_URL
    return f"{base}/shop/{quote(str(shop_no_or_alias or '').strip())}"


def collect_faka_16688_shop_seeds(
    store: SupplyStore,
    *,
    base_url: str = FAKA_16688_DEFAULT_BASE_URL,
    fetched_at: Optional[str] = None,
) -> tuple[list[DockShop], list[tuple[str, str, str]], dict[str, int]]:
    """
    从本地 `supply_dock_merchants(platform='faka_16688')` 与 `supply_offers` 汇总去重 16688 店铺种子，
    并单独收集仅带 `/goods/G...` 链接且尚未关联店铺的 `(shop_name, goods_no, source_id)` 反查队列。
    """
    ts = fetched_at or utc_now_iso()
    merchant_rows = store.iter_dock_merchant_shop_rows(platform="faka_16688")
    offer_rows = store.iter_dock_offer_shop_rows(platform="faka_16688")

    buckets: dict[str, dict[str, Any]] = {}
    known_shop_names: set[str] = set()

    def _ensure_bucket(slug: str) -> dict[str, Any]:
        key = slug.lower()
        ent = buckets.get(key)
        if ent is None:
            ent = {
                "platform": "faka_16688",
                "shop_slug_key": key,
                "shop_slug": slug,
                "shop_url": build_faka_16688_shop_url(slug, base_url),
                "merchant_no": "",
                "nickname": "",
                "in_square": False,
                "agent_key": "",
                "agent_key_source": "",
                "discovered_sources": [],
                "wide_shop_names": [],
                "wide_offer_count": 0,
                "sample_goods_no": "",
                "seed_updated_at": ts,
            }
            buckets[key] = ent
        return ent

    for m in merchant_rows:
        slug = extract_faka_16688_shop_slug(str(m.get("shop_url") or ""))
        if not slug:
            continue
        ent = _ensure_bucket(slug)
        in_sq = bool(m.get("in_square", False))
        m_source = str(m.get("source") or "").strip()
        ent["in_square"] = bool(ent["in_square"] or in_sq)
        mno = clean_text(m.get("merchant_no"))
        if mno and not ent["merchant_no"]:
            ent["merchant_no"] = mno
        ak = str(m.get("agent_key") or "").strip()
        if ak and (not mno or ak != mno) and (in_sq or not ent["agent_key"]):
            ent["agent_key"] = ak
            if m_source in ("square", "square_search", "my_supply"):
                ent["agent_key_source"] = "square"
            elif m_source == "discovered_shop":
                ent["agent_key_source"] = "llm"
            elif m_source == "manual_agent_key":
                ent["agent_key_source"] = "manual"
            else:
                ent["agent_key_source"] = ent["agent_key_source"] or "square"
        nick = clean_text(m.get("nickname"))
        if nick:
            known_shop_names.add(nick)
            if not ent["nickname"]:
                ent["nickname"] = nick
        src_tag = "square" if in_sq else (m_source or "square")
        if src_tag not in ent["discovered_sources"]:
            ent["discovered_sources"].append(src_tag)

    wide_matched = 0
    wide_unmatched = 0
    goods_fallback_by_name: dict[str, tuple[str, str, str]] = {}

    for doc in offer_rows:
        slug, _via = extract_faka_16688_shop_slug_from_offer(doc)
        sname = clean_text(doc.get("shop_name"))
        sid = str(doc.get("source_id") or "").strip()
        gno = extract_faka_16688_goods_no(str(doc.get("url") or ""))
        if not slug:
            wide_unmatched += 1
            if gno:
                dedup_key = sname or gno
                if dedup_key not in known_shop_names and dedup_key not in goods_fallback_by_name:
                    goods_fallback_by_name[dedup_key] = (sname, gno, sid)
            continue
        wide_matched += 1
        ent = _ensure_bucket(slug)
        ent["wide_offer_count"] += 1
        if gno and not ent["sample_goods_no"]:
            ent["sample_goods_no"] = gno
        if sid and sid not in ent["discovered_sources"]:
            ent["discovered_sources"].append(sid)
        if sname:
            known_shop_names.add(sname)
            if sname not in ent["wide_shop_names"] and len(ent["wide_shop_names"]) < _WIDE_NAME_CAP_PER_SHOP:
                ent["wide_shop_names"].append(sname)

    # 再过滤一次已匹配过的店名，减少多余的 /shopApi/goods/detail 反查请求
    goods_fallback_queue = [
        triple
        for key_name, triple in goods_fallback_by_name.items()
        if not (triple[0] and triple[0] in known_shop_names)
    ]

    seeds = [DockShop.model_validate(item) for item in buckets.values()]
    seeds.sort(key=lambda s: (0 if not s.agent_key else 1, -int(s.wide_offer_count or 0), s.shop_slug_key))

    stats = {
        "square_merchants_total": len(merchant_rows),
        "wide_offers_total": len(offer_rows),
        "wide_offers_matched": wide_matched,
        "wide_offers_unmatched": wide_unmatched,
        "shops_total": len(seeds),
        "shops_in_square": sum(1 for s in seeds if s.in_square),
        "shops_without_agent_key": sum(1 for s in seeds if not s.agent_key),
        "goods_fallback_candidates": len(goods_fallback_queue),
    }
    return seeds, goods_fallback_queue, stats


class Faka16688PublicShopClient:
    """16688 公开店铺与商品目录接口 `/shopApi/*` 只读客户端（无需登录凭证）。"""

    def __init__(
        self,
        *,
        base_url: str = FAKA_16688_DEFAULT_BASE_URL,
        http_client: Optional[Any] = None,
        request_interval_seconds: float = _DEFAULT_SHOP_INFO_INTERVAL_SECONDS,
        timeout: float = 15.0,
        use_proxy: bool = False,
        proxy_url: Optional[str] = None,
        ratelimit_waits: Sequence[float] = _RATELIMIT_COOLDOWN_WAITS,
    ) -> None:
        self.base_url = (base_url or FAKA_16688_DEFAULT_BASE_URL).strip().rstrip("/") or FAKA_16688_DEFAULT_BASE_URL
        self.request_interval_seconds = _clamp_interval(request_interval_seconds)
        self.timeout = max(5.0, float(timeout or 15.0))
        self.use_proxy = bool(use_proxy)
        self.proxy_url = proxy_url
        self._ratelimit_waits: tuple[float, ...] = tuple(max(0.0, float(w)) for w in ratelimit_waits)
        self._last_req_ts: float = 0.0

        # 遵循 AGENTS.md §八：真实公开店铺拉取同样收口至 Chrome TLS HTTP/2 长连接池与跨进程冷却，淘汰 urllib 短连接
        if http_client is None or isinstance(http_client, SupplyHttpClient):
            curl_cli = create_faka_16688_http_client(
                timeout=self.timeout,
                pool_key="supply:faka_16688_shops",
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

    def _post_shop_api(
        self,
        path: str,
        payload: Mapping[str, Any],
        *,
        referer: str = "",
        stop_event: Optional[threading.Event] = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}/{path.lstrip('/')}"
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json;charset=UTF-8",
            "Origin": self.base_url,
            "Referer": referer or self.base_url,
        }
        rate_attempt = 0

        while True:
            if stop_event is not None and stop_event.is_set():
                raise Faka16688TransportError("任务已手动停止")
            self._sleep_polite(stop_event)

            post_kwargs: dict[str, Any] = {
                "use_proxy": self.use_proxy,
                "headers": headers,
                "json_body": dict(payload),
                "timeout": self.timeout,
            }
            if getattr(self._client, "is_pooled_human_transport", False):
                post_kwargs["min_interval"] = self.request_interval_seconds
            resp = self._client.post(url, **post_kwargs)

            if resp.error:
                raise Faka16688TransportError(f"{resp.error_type or 'http_error'}: {resp.error}")

            # 本地反风控熔断冷却：必须先于 429 退避分支立即秒停，绝不白等重试
            if resp.challenge and resp.challenge.blocked and resp.challenge.blocker_type == "local_cooldown":
                raise Faka16688ChallengeError(resp.challenge.detail or f"命中本地风控冷却保护 ({path})")

            if resp.status_code == 429:
                if rate_attempt < len(self._ratelimit_waits):
                    delay = self._ratelimit_waits[rate_attempt]
                    rate_attempt += 1
                    self.request_interval_seconds = min(5.0, max(self.request_interval_seconds * 1.25, 1.0))
                    logger.warning("[faka_16688_shops] HTTP 429 频控，冷却 %.1fs 后重试 (%s)", delay, path)
                    if delay > 0:
                        if stop_event is not None:
                            if stop_event.wait(delay):
                                raise Faka16688TransportError("任务已手动停止")
                        else:
                            time.sleep(delay)
                    continue
                raise Faka16688ChallengeError(f"HTTP 429 限流冷却后仍被拒绝 ({path})")

            if resp.challenge and resp.challenge.blocked:
                raise Faka16688ChallengeError(
                    f"命中上游防护 ({resp.challenge.blocker_type}): {resp.challenge.detail}"
                )

            if resp.status_code == 403:
                raise Faka16688ChallengeError(f"HTTP 403 被上游拒绝 ({path})")

            if resp.status_code >= 500:
                raise Faka16688TransportError(f"HTTP {resp.status_code} 上游服务异常")

            try:
                body = json.loads(resp.text or "")
            except Exception as exc:
                raise Faka16688ApiError("invalid_json", f"HTTP {resp.status_code} 响应非合法 JSON: {exc}") from exc

            if not isinstance(body, Mapping):
                raise Faka16688ApiError("invalid_body", "响应体不是 JSON 对象")
            return dict(body)

    def fetch_shop_detail(
        self,
        shop_slug: str,
        *,
        fetched_at: Optional[str] = None,
        stop_event: Optional[threading.Event] = None,
    ) -> tuple[str, dict[str, Any]]:
        """拉取单个 16688 公开店铺档案，返回 `(status_tag, fields_dict)`。"""
        slug = str(shop_slug or "").strip()
        if not slug:
            raise ValueError("shop_slug 不能为空")

        ts = fetched_at or utc_now_iso()
        body = self._post_shop_api(
            "/shopApi/shop/detail",
            {"shop_no": slug},
            referer=build_faka_16688_shop_url(slug, self.base_url),
            stop_event=stop_event,
        )
        code = body.get("code")
        if code == 1 and isinstance(body.get("data"), Mapping):
            data = body["data"]
            official_shop_no = clean_text(data.get("shop_no")) or slug
            raw_alias = clean_text(data.get("shop_alias"))
            shop_alias = raw_alias if raw_alias and raw_alias.lower() != official_shop_no.lower() else ""
            params = data.get("params") if isinstance(data.get("params"), Mapping) else {}
            merch = data.get("merchant") if isinstance(data.get("merchant"), Mapping) else {}

            raw_desc = str(data.get("announcement") or "").replace("\r\n", "\n").strip()
            if len(raw_desc) > 16000:
                raw_desc = raw_desc[:15999].rstrip() + "…"
            raw_avatar = clean_text(data.get("logo"))
            avatar = raw_avatar if raw_avatar.startswith(("http://", "https://")) else ""
            link_buttons = normalize_shop_link_buttons(params.get("custom_navs"))

            return (
                "active",
                {
                    "shop_slug": official_shop_no,
                    "shop_alias": shop_alias,
                    "shop_url": build_faka_16688_shop_url(official_shop_no, self.base_url),
                    "nickname": clean_text(data.get("name")) or official_shop_no,
                    "description": raw_desc,
                    "avatar": avatar,
                    "contact_qq": clean_text(data.get("contact_qq")),
                    "contact_wechat": clean_text(data.get("contact_wechat")),
                    "link_buttons": link_buttons,
                    "login_province": clean_text(merch.get("region")),
                    "auth_status": _to_int(merch.get("auth_type"), default=None),
                    "sales_count_text": clean_text(merch.get("sales_count_text")),
                    "joined_months": _to_int(merch.get("joined_months"), default=None),
                    "deposit_money": _to_non_negative_float(merch.get("deposit_money")),
                    "shop_status": "active",
                    "info_synced_at": ts,
                    "last_info_error": "",
                },
            )

        msg = clean_text(body.get("msg") or body.get("message") or "")
        if any(k in msg.lower() for k in _CHALLENGE_ERR_KEYWORDS):
            raise Faka16688ChallengeError(f"触发风控限制 (code={code}): {msg}")
        if code == 0 and any(k in msg for k in _CLOSED_MSG_KEYWORDS):
            return (
                "closed",
                {
                    "shop_status": "closed",
                    "info_synced_at": ts,
                    "last_info_error": msg or "该商户已关闭交易",
                },
            )
        if code == 0 and any(k in msg for k in _NOT_FOUND_MSG_KEYWORDS):
            return (
                "not_found",
                {
                    "shop_status": "not_found",
                    "info_synced_at": ts,
                    "last_info_error": msg or "店铺不存在",
                },
            )
        raise Faka16688ApiError(code, msg)

    def resolve_goods_shop(
        self,
        goods_no: str,
        *,
        stop_event: Optional[threading.Event] = None,
    ) -> tuple[str, str]:
        """通过 `/shopApi/goods/detail` 反查商品所属店铺 `(shop_no, shop_alias)`。"""
        gno = str(goods_no or "").strip()
        if not gno:
            return ("", "")
        body = self._post_shop_api(
            "/shopApi/goods/detail",
            {"goods_no": gno},
            referer=f"{self.base_url}/goods/{quote(gno)}",
            stop_event=stop_event,
        )
        if body.get("code") == 1 and isinstance(body.get("data"), Mapping):
            data = body["data"]
            sno = clean_text(data.get("shop_no"))
            alias = clean_text(data.get("shop_alias"))
            if alias and alias.lower() == sno.lower():
                alias = ""
            return (sno, alias)
        msg = clean_text(body.get("msg") or body.get("message") or "")
        if any(k in msg.lower() for k in _CHALLENGE_ERR_KEYWORDS):
            raise Faka16688ChallengeError(f"触发风控限制: {msg}")
        return ("", "")

    def fetch_shop_goods_catalog(
        self,
        shop_no: str,
        *,
        stop_event: Optional[threading.Event] = None,
    ) -> dict[str, dict[str, Any]]:
        """
        拉取店铺公开商品与分类映射 `{goods_no: {stock_available_quantity, stock_available_status, category_name, ...}}`，
        用于精确补齐商户后台 `SourceGoods/list` 缺失的实时库存与店铺自定义分类。
        """
        sno = str(shop_no or "").strip()
        if not sno:
            return {}
        referer = build_faka_16688_shop_url(sno, self.base_url)

        cat_map: dict[str, str] = {}
        try:
            cat_body = self._post_shop_api(
                "/shopApi/goodsCategory/list",
                {"shop_no": sno},
                referer=referer,
                stop_event=stop_event,
            )
            if cat_body.get("code") == 1 and isinstance(cat_body.get("data"), list):
                for c in cat_body["data"]:
                    if not isinstance(c, Mapping):
                        continue
                    cno = clean_text(c.get("goods_category_no"))
                    cname = clean_text(c.get("name"))
                    if cno and cname:
                        cat_map[cno] = cname
        except Faka16688ChallengeError:
            raise
        except Exception:
            cat_map = {}

        out: dict[str, dict[str, Any]] = {}
        page = 1
        page_size = 200
        # 硬上限 20 页防止异常接口无限循环
        while page <= 20:
            body = self._post_shop_api(
                "/shopApi/goods/list",
                {"shop_no": sno, "page_no": page, "page_size": page_size},
                referer=referer,
                stop_event=stop_event,
            )
            if body.get("code") != 1:
                msg = clean_text(body.get("msg") or body.get("message") or "")
                if any(k in msg.lower() for k in _CHALLENGE_ERR_KEYWORDS):
                    raise Faka16688ChallengeError(f"触发风控限制: {msg}")
                break
            data = body.get("data") if isinstance(body.get("data"), Mapping) else {}
            raw_list = data.get("list") if isinstance(data.get("list"), list) else []
            if not raw_list:
                break
            added_this_page = 0
            for item in raw_list:
                if not isinstance(item, Mapping):
                    continue
                gno = clean_text(item.get("goods_no"))
                if not gno or gno in out:
                    continue
                added_this_page += 1
                cno = clean_text(item.get("goods_category_no"))
                out[gno] = {
                    "stock_available_quantity": _to_int(item.get("stock_available_quantity"), default=None),
                    "stock_available_status": clean_text(item.get("stock_available_status")),
                    "category_no": cno,
                    "category_name": cat_map.get(cno, ""),
                    "price": _to_non_negative_float(item.get("price")),
                    "sales_count_text": clean_text(item.get("sales_count_text")),
                }
            # 若上游忽略分页直接全量返回或本页不足 page_size，立即停止避免重复请求
            if len(raw_list) < page_size or added_this_page == 0:
                break
            page += 1
        return out


def _clamp_skip_minutes(value: Any, *, default: float = _DEFAULT_SKIP_RECENT_MINUTES) -> float:
    if value is None or (isinstance(value, str) and not value.strip()):
        return max(0.0, min(1440.0, float(default)))
    try:
        num = float(value)
    except (TypeError, ValueError):
        return max(0.0, min(1440.0, float(default)))
    return max(0.0, min(1440.0, round(num, 2)))


def sync_faka_16688_shops(
    store: Optional[SupplyStore],
    config: Optional[Mapping[str, Any]] = None,
    *,
    only_without_agent_key: bool = False,
    only_new_shops: bool = True,
    resolve_goods_fallback: bool = True,
    max_goods_resolutions: int = 300,
    skip_recent_minutes: Optional[float] = None,
    max_shops: int = 0,
    request_interval_seconds: Optional[float] = None,
    dry_run: bool = False,
    stop_event: Optional[threading.Event] = None,
    progress_cb: Optional[Callable[[dict[str, Any]], None]] = None,
    http_client: Optional[Any] = None,
) -> dict[str, Any]:
    """
    全网 16688 店铺档案编排器：
    1. 从 `supply_dock_merchants` + `supply_offers` 汇总去重店铺线索；
    2. 对仅出现 `/goods/G...` 的未归属店铺通过 `/shopApi/goods/detail` 反查出真实 `shop_no`；
    3. 拉取 `/shopApi/shop/detail` 官方公告、自定义导航、保证金与销量文本，并将别名种子自动合并至主 `shop_no`。
    """
    cfg = dict(config or {})
    base_url = str(cfg.get("base_url") or FAKA_16688_DEFAULT_BASE_URL).strip() or FAKA_16688_DEFAULT_BASE_URL
    interval = _clamp_interval(
        request_interval_seconds
        if request_interval_seconds is not None
        else cfg.get("shop_info_interval_seconds"),
    )
    raw_skip = skip_recent_minutes if skip_recent_minutes is not None else cfg.get("skip_recent_minutes")
    effective_skip_minutes = _clamp_skip_minutes(raw_skip, default=_DEFAULT_SKIP_RECENT_MINUTES)

    started_at = utc_now_iso()
    start_mono = time.monotonic()

    state: dict[str, Any] = {
        "task_kind": "shops",
        "platform": "faka_16688",
        "phase": "seeds",
        "mode": "shops",
        "started_at": started_at,
        "skip_recent_minutes": effective_skip_minutes,
        "shops_total_discovered": 0,
        "shops_without_agent_key": 0,
        "wide_offers_unmatched": 0,
        "goods_fallback_candidates": 0,
        "goods_fallback_resolved": 0,
        "shops_recent_skipped": 0,
        "shops_already_synced_skipped": 0,
        "shops_total": 0,
        "shops_processed": 0,
        "shops_active": 0,
        "shops_closed": 0,
        "shops_not_found": 0,
        "shops_waf_blocked": 0,
        "shops_merged_aliases": 0,
        "shops_failed": 0,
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

    _emit(state)

    client = Faka16688PublicShopClient(
        base_url=base_url,
        http_client=http_client,
        request_interval_seconds=interval,
        use_proxy=bool(cfg.get("use_proxy", False)),
        proxy_url=cfg.get("proxy_url") if "proxy_url" in cfg else None,
    )

    fatal_status = ""
    consecutive_transport_errors = 0
    seeds: list[DockShop] = []
    goods_fallback_queue: list[tuple[str, str, str]] = []

    try:
        if store is not None:
            if not dry_run:
                store.ensure_indexes()
            seeds, goods_fallback_queue, seed_stats = collect_faka_16688_shop_seeds(
                store,
                base_url=base_url,
                fetched_at=started_at,
            )
            state["wide_offers_unmatched"] = int(seed_stats.get("wide_offers_unmatched") or 0)
            state["goods_fallback_candidates"] = int(seed_stats.get("goods_fallback_candidates") or 0)

            existing_known = {
                s.shop_slug_key: s
                for s in (store.list_dock_shops_for_sync(platform="faka_16688") if not dry_run else [])
            }
            alias_to_canon = {
                es.shop_alias.lower(): es.shop_slug_key
                for es in existing_known.values()
                if es.shop_alias and es.shop_alias.lower() != es.shop_slug_key
            }

            def _fold_known_aliases(raw_seeds: list[DockShop]) -> list[DockShop]:
                if not alias_to_canon:
                    return raw_seeds
                merged_map: dict[str, DockShop] = {}
                for sh in raw_seeds:
                    canon_key = alias_to_canon.get(sh.shop_slug_key, sh.shop_slug_key)
                    target = merged_map.get(canon_key)
                    if target is None:
                        if canon_key != sh.shop_slug_key:
                            ex = existing_known.get(canon_key)
                            base_slug = ex.shop_slug if ex and ex.shop_slug else canon_key.upper()
                            target = DockShop(
                                platform="faka_16688",
                                shop_slug_key=canon_key,
                                shop_slug=base_slug,
                                shop_alias=(ex.shop_alias if ex else sh.shop_slug),
                                shop_url=build_faka_16688_shop_url(base_slug, base_url),
                                nickname=(ex.nickname if ex and ex.nickname else sh.nickname),
                                in_square=bool((ex.in_square if ex else False) or sh.in_square),
                                agent_key=(ex.agent_key if ex and ex.agent_key else sh.agent_key),
                                agent_key_source=(ex.agent_key_source if ex and ex.agent_key_source else sh.agent_key_source),
                                discovered_sources=list(sh.discovered_sources or []),
                                wide_shop_names=list(sh.wide_shop_names or []),
                                wide_offer_count=int(sh.wide_offer_count or 0),
                                sample_goods_no=sh.sample_goods_no or (ex.sample_goods_no if ex else ""),
                                seed_updated_at=sh.seed_updated_at,
                            )
                        else:
                            target = sh
                        merged_map[canon_key] = target
                    else:
                        merged_map[canon_key] = target.model_copy(
                            update={
                                "in_square": bool(target.in_square or sh.in_square),
                                "agent_key": target.agent_key or sh.agent_key,
                                "agent_key_source": target.agent_key_source or sh.agent_key_source,
                                "nickname": target.nickname or sh.nickname,
                                "discovered_sources": list(dict.fromkeys([*(target.discovered_sources or []), *(sh.discovered_sources or [])])),
                                "wide_shop_names": list(dict.fromkeys([*(target.wide_shop_names or []), *(sh.wide_shop_names or [])]))[:_WIDE_NAME_CAP_PER_SHOP],
                                "wide_offer_count": int(target.wide_offer_count or 0) + int(sh.wide_offer_count or 0),
                                "sample_goods_no": target.sample_goods_no or sh.sample_goods_no,
                            }
                        )
                out_list = list(merged_map.values())
                out_list.sort(key=lambda s: (0 if not s.agent_key else 1, -int(s.wide_offer_count or 0), s.shop_slug_key))
                return out_list

            seeds = _fold_known_aliases(seeds)

            existing_names: set[str] = set()
            existing_goods_nos: set[str] = set()
            for es in existing_known.values():
                if es.nickname:
                    existing_names.add(es.nickname)
                for wn in es.wide_shop_names or []:
                    existing_names.add(wn)
                if es.sample_goods_no:
                    existing_goods_nos.add(es.sample_goods_no)

            if resolve_goods_fallback and goods_fallback_queue:
                seed_by_key = {s.shop_slug_key: s for s in seeds}
                filtered_fallback = [
                    (sn, gno, sid)
                    for sn, gno, sid in goods_fallback_queue
                    if (not sn or sn not in existing_names) and gno not in existing_goods_nos
                ]
                if int(max_goods_resolutions or 0) > 0:
                    filtered_fallback = filtered_fallback[: int(max_goods_resolutions)]

                for sname, gno, sid in filtered_fallback:
                    if stop_event is not None and stop_event.is_set():
                        state["stopped"] = True
                        break
                    try:
                        sno, alias = client.resolve_goods_shop(gno, stop_event=stop_event)
                        consecutive_transport_errors = 0
                        if sno:
                            state["goods_fallback_resolved"] += 1
                            sk = alias_to_canon.get(sno.lower(), sno.lower())
                            ent = seed_by_key.get(sk)
                            if ent is None:
                                ent = DockShop(
                                    platform="faka_16688",
                                    shop_slug_key=sk,
                                    shop_slug=sno,
                                    shop_alias=alias,
                                    shop_url=build_faka_16688_shop_url(sno, base_url),
                                    nickname=sname,
                                    discovered_sources=[sid] if sid else [],
                                    wide_shop_names=[sname] if sname else [],
                                    wide_offer_count=1,
                                    sample_goods_no=gno,
                                    seed_updated_at=started_at,
                                )
                                seed_by_key[sk] = ent
                            else:
                                srcs = list(dict.fromkeys([*(ent.discovered_sources or []), *([sid] if sid else [])]))
                                wnames = list(dict.fromkeys([*(ent.wide_shop_names or []), *([sname] if sname else [])]))[:_WIDE_NAME_CAP_PER_SHOP]
                                seed_by_key[sk] = ent.model_copy(
                                    update={
                                        "shop_alias": ent.shop_alias or alias,
                                        "discovered_sources": srcs,
                                        "wide_shop_names": wnames,
                                        "sample_goods_no": ent.sample_goods_no or gno,
                                    }
                                )
                    except Faka16688ChallengeError as exc:
                        fatal_status = FetchStatus.CHALLENGE_BLOCKED.value
                        state["error"] = str(exc)
                        break
                    except Faka16688TransportError as exc:
                        consecutive_transport_errors += 1
                        if consecutive_transport_errors >= _MAX_CONSECUTIVE_TRANSPORT_ERRORS:
                            fatal_status = FetchStatus.UNREACHABLE.value
                            state["error"] = f"连续 {consecutive_transport_errors} 次反查商品归属失败，已触发熔断: {exc}"
                            break
                    except Faka16688ApiError:
                        consecutive_transport_errors = 0

                seeds = list(seed_by_key.values())
                seeds.sort(key=lambda s: (0 if not s.agent_key else 1, -int(s.wide_offer_count or 0), s.shop_slug_key))

            if seeds and not dry_run:
                store.upsert_dock_shop_seeds(seeds, platform="faka_16688")

        if fatal_status or state["stopped"]:
            state["shops_total_discovered"] = len(seeds)
            result = {
                **state,
                "ok": False,
                "status": fatal_status or FetchStatus.PARTIAL.value,
                "phase": "done",
                "finished_at": utc_now_iso(),
                "duration_ms": int((time.monotonic() - start_mono) * 1000),
            }
            _emit(result)
            return result

        if store is not None and not dry_run:
            eligible = store.list_dock_shops_for_sync(
                platform="faka_16688",
                only_without_agent_key=only_without_agent_key,
            )
        else:
            eligible = [s for s in seeds if (not s.agent_key if only_without_agent_key else True)]

        state["shops_total_discovered"] = len(eligible)
        state["shops_without_agent_key"] = sum(1 for s in eligible if not s.agent_key)

        def _is_terminal_synced(sh: DockShop) -> bool:
            if sh.shop_status not in ("active", "closed", "not_found", "waf_blocked") or not sh.info_synced_at:
                return False
            return sh.shop_status in ("closed", "not_found", "waf_blocked") or not sh.last_info_error

        if only_new_shops:
            queue = [s for s in eligible if not _is_terminal_synced(s)]
        elif effective_skip_minutes > 0.0:
            from supply.ldxp_square import is_iso_within_minutes

            queue = [
                s
                for s in eligible
                if not (_is_terminal_synced(s) and is_iso_within_minutes(s.info_synced_at, effective_skip_minutes))
            ]
        else:
            queue = list(eligible)

        skipped_cnt = max(0, len(eligible) - len(queue))
        state["shops_recent_skipped"] = skipped_cnt
        state["shops_already_synced_skipped"] = skipped_cnt
        if int(max_shops or 0) > 0:
            queue = queue[: int(max_shops)]

        state["phase"] = "shops"
        state["shops_total"] = len(queue)
        state["current_merchant"] = ""
        _emit(state)

        consecutive_transport_errors = 0
        for shop in queue:
            if stop_event is not None and stop_event.is_set():
                state["stopped"] = True
                break

            label = shop.nickname or (shop.wide_shop_names[0] if shop.wide_shop_names else shop.shop_slug)
            state["current_merchant"] = f"{label} ({shop.shop_slug})"
            _emit(state)
            item_ts = utc_now_iso()

            try:
                tag, info_fields = client.fetch_shop_detail(
                    shop.shop_slug,
                    fetched_at=item_ts,
                    stop_event=stop_event,
                )
                consecutive_transport_errors = 0
                if store is not None and not dry_run:
                    if tag == "active":
                        canon_slug = clean_text(info_fields.get("shop_slug"))
                        canon_key = canon_slug.lower() if canon_slug else shop.shop_slug_key
                        if canon_key != shop.shop_slug_key:
                            store.merge_dock_shop_alias_into_canonical(
                                shop.shop_slug_key,
                                canon_key,
                                platform="faka_16688",
                                info_fields=info_fields,
                            )
                            state["shops_merged_aliases"] += 1
                        else:
                            store.update_dock_shop_info(shop.shop_slug_key, platform="faka_16688", **info_fields)
                    else:
                        store.update_dock_shop_info(shop.shop_slug_key, platform="faka_16688", **info_fields)

                state["shops_processed"] += 1
                if tag == "active":
                    state["shops_active"] += 1
                elif tag == "closed":
                    state["shops_closed"] += 1
                elif tag == "not_found":
                    state["shops_not_found"] += 1
            except Faka16688ChallengeError as exc:
                err_txt = f"{shop.shop_slug}: {exc}"
                state["shops_failed"] += 1
                state["recent_errors"] = (state["recent_errors"] + [err_txt])[-10:]
                if store is not None and not dry_run:
                    store.update_dock_shop_info(shop.shop_slug_key, platform="faka_16688", last_info_error=str(exc))
                fatal_status = FetchStatus.CHALLENGE_BLOCKED.value
                state["error"] = str(exc)
                break
            except Faka16688TransportError as exc:
                if stop_event is not None and stop_event.is_set():
                    state["stopped"] = True
                    break
                consecutive_transport_errors += 1
                state["shops_failed"] += 1
                err_txt = f"{shop.shop_slug}: {exc}"
                state["recent_errors"] = (state["recent_errors"] + [err_txt])[-10:]
                if store is not None and not dry_run:
                    store.update_dock_shop_info(shop.shop_slug_key, platform="faka_16688", last_info_error=str(exc))
                if consecutive_transport_errors >= _MAX_CONSECUTIVE_TRANSPORT_ERRORS:
                    fatal_status = FetchStatus.UNREACHABLE.value
                    state["error"] = f"连续 {consecutive_transport_errors} 家 16688 店铺请求失败，已触发熔断停止: {exc}"
                    break
            except Faka16688ApiError as exc:
                consecutive_transport_errors = 0
                state["shops_failed"] += 1
                err_txt = f"{shop.shop_slug}: {exc}"
                state["recent_errors"] = (state["recent_errors"] + [err_txt])[-10:]
                if store is not None and not dry_run:
                    store.update_dock_shop_info(shop.shop_slug_key, platform="faka_16688", last_info_error=str(exc))

            _emit(state)
    finally:
        client.close()

    if fatal_status:
        final_status = fatal_status
        ok = False
    elif state["stopped"] or state["shops_failed"] > 0 or int(max_shops or 0) > 0:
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
    }
    _emit(result)
    return result


def extract_faka_16688_shop_agent_keys_with_llm(
    store: SupplyStore,
    *,
    base_url: str = FAKA_16688_DEFAULT_BASE_URL,
    batch_size: int = _LLM_EXTRACT_BATCH_SIZE,
    preset_model_group: str = "low",
    auto_add_merchants: bool = True,
    stop_event: Optional[threading.Event] = None,
    progress_cb: Optional[Callable[[dict[str, Any]], None]] = None,
    llm_caller: Optional[Callable[..., tuple[Optional[Any], dict[str, Any]]]] = None,
) -> dict[str, Any]:
    """
    批量调用低档大模型从全网 16688 店铺店名、按钮与公告中提取明确公开的对接码；
    委派统一 `extract_dock_shop_agent_keys_with_llm(..., platform="faka_16688")`。
    """
    return extract_dock_shop_agent_keys_with_llm(
        store,
        platform="faka_16688",
        base_url=base_url,
        batch_size=batch_size,
        preset_model_group=preset_model_group,
        auto_add_merchants=auto_add_merchants,
        stop_event=stop_event,
        progress_cb=progress_cb,
        llm_caller=llm_caller,
    )
