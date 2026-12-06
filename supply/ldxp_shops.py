# -*- coding: utf-8 -*-
"""链动小铺全网商家店铺汇总、公开档案接口客户端与 CSV 导出（SSOT，无需登录态）。"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import re
import threading
import time
from typing import Any, Callable, Mapping, Optional, Sequence
from urllib.parse import quote, unquote, urlsplit

from core.ai.llm_gateway import call_llm_json, render_prompt_template
from supply.base import clean_text, utc_now_iso
from supply.http_client import SupplyHttpClient
from supply.ldxp_square import (
    _CHALLENGE_ERR_KEYWORDS,
    _CSV_MAX_ROWS,
    _DEFAULT_INTERVAL_SECONDS,
    _DEFAULT_SKIP_RECENT_MINUTES,
    _MAX_CONSECUTIVE_TRANSPORT_ERRORS,
    LDXP_DEFAULT_BASE_URL,
    LdxpApiError,
    LdxpChallengeError,
    LdxpTransportError,
    _clamp_interval,
    _to_int,
    _to_non_negative_float,
    clamp_skip_minutes,
    create_ldxp_http_client,
    is_iso_within_minutes,
    sanitize_csv_cell,
)
from supply.origin import normalize_host
from supply.schema import FetchStatus, LdxpShop
from supply.store import SupplyStore

logger = logging.getLogger("virtual_shop.supply.ldxp_shops")

_WIDE_NAME_CAP_PER_SHOP = 10  # 单店保留最多 10 个历史宽泛库店名变体，防止数组无限膨胀
_NOT_FOUND_MSG_KEYWORDS = ("不存在", "已关闭", "已封禁", "已禁用")
# 2026-12-07 实测阿里云 ESA 对匿名公开接口 /shopApi/Shop/info 存在限流，触发时冷却 65s/95s 并自适应降速至 2.5~5.0s；
# 常态 2.0s 间隔兼顾全库首轮拉取耗时与频控安全
_DEFAULT_SHOP_INFO_INTERVAL_SECONDS = 2.0
_RATELIMIT_COOLDOWN_WAITS: tuple[float, ...] = (65.0, 95.0)
# 单店 Slug 含敏感词触发源站宝塔防火墙时跳过继续，连续 3 家不同店均命中则触发熔断
_CONSECUTIVE_WAF_BLOCKED_LIMIT = 3

LDXP_LLM_EXTRACT_PROMPT_FILENAME = "ldxp_extract_agent_key.md"
_LLM_EXTRACT_BATCH_SIZE = 40
_LLM_NOTICE_MAX_CHARS = 800
_LLM_NULL_PLACEHOLDERS = frozenset({"none", "null", "n/a", "na", "nil", "empty", "unknown", "无", "没有", "暂无", "未知", "暂缺", "无码"})
_DOMAIN_SUFFIX_RE = re.compile(r"\.(?:com|cn|net|org|xyz|cc|top|shop|pro|club|io)$", re.I)


def _is_ldxp_host(host: str) -> bool:
    h = str(host or "").strip().lower()
    return bool(
        h
        and (
            h == "wzyp.cn"
            or h.endswith(".wzyp.cn")
            or h == "ldxp.cn"
            or h.endswith(".ldxp.cn")
        )
    )


def normalize_shop_link_buttons(raw: Any) -> list[dict[str, str]]:
    """规范化 `/shopApi/Shop/info` 返回的自定义按钮列表，保留非空 `name` 与合法 `http(s)` `link`。"""
    if not isinstance(raw, (list, tuple)):
        return []
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        name = clean_text(item.get("name"))
        raw_link = clean_text(item.get("link"))
        link = raw_link if raw_link.startswith(("http://", "https://")) else ""
        if not name and not link:
            continue
        key = (name, link)
        if key in seen:
            continue
        seen.add(key)
        out.append({"name": name, "link": link})
    return out


def join_shop_link_button_names(buttons: Sequence[Any]) -> str:
    """将多个自定义按钮的展示名称去重拼接为单条可读文本，供低档模型提取对接码与导出展示。"""
    seen: set[str] = set()
    names: list[str] = []
    for item in buttons or []:
        if not isinstance(item, Mapping):
            continue
        name = clean_text(item.get("name"))
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    return " | ".join(names)


def extract_ldxp_shop_slug(url: str) -> str:
    """从链动小铺 URL（支持 wzyp.cn / pay.ldxp.cn / 含点号与中文 slug）确定性提取 `/shop/<slug>`。"""
    raw = str(url or "").strip()
    if not raw or not raw.startswith(("http://", "https://")):
        return ""
    host = normalize_host(raw)
    if not _is_ldxp_host(host):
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


def extract_ldxp_shop_slug_from_offer(doc: Mapping[str, Any]) -> tuple[str, str]:
    """
    按确定性规则从宽泛抓取报价行中提取 `(shop_slug, 提取路径)`；
    绝不对无店铺线索的纯 `/item/<key>` 条目做脆弱二跳探测。
    """
    if not isinstance(doc, Mapping):
        return ("", "")

    direct = extract_ldxp_shop_slug(str(doc.get("url") or ""))
    if direct:
        return (direct, "offer_url")

    specs = doc.get("specs")
    if isinstance(specs, Mapping):
        shop_profile = str(specs.get("shop_profile") or "").strip()
        if shop_profile:
            try:
                segs = [unquote(p).strip() for p in urlsplit(shop_profile).path.split("/") if p.strip()]
            except Exception:
                segs = []
            if segs:
                last = segs[-1]
                low = last.lower()
                for prefix in ("ldxp-", "wzyp-"):
                    if low.startswith(prefix) and len(last) > len(prefix):
                        cand = last[len(prefix) :].strip()
                        if cand and not any(ch.isspace() for ch in cand):
                            return (cand, "specs_shop_profile")

        plat = str(specs.get("platform") or "").strip()
        if "/" in plat:
            left, right = plat.split("/", 1)
            if left.strip().lower() in ("链动小铺", "ldxp"):
                cand = right.strip()
                if cand and "/" not in cand and not any(ch.isspace() for ch in cand):
                    return (cand, "specs_platform")

    return ("", "")


def build_ldxp_shop_url(slug: str, base_url: str = LDXP_DEFAULT_BASE_URL) -> str:
    """统一拼装标准链动小铺店铺网址 `https://wzyp.cn/shop/<slug>`。"""
    base = (base_url or LDXP_DEFAULT_BASE_URL).strip().rstrip("/") or LDXP_DEFAULT_BASE_URL
    return f"{base}/shop/{str(slug or '').strip()}"


def collect_ldxp_shop_seeds(
    store: SupplyStore,
    *,
    base_url: str = LDXP_DEFAULT_BASE_URL,
    fetched_at: Optional[str] = None,
) -> tuple[list[LdxpShop], dict[str, int]]:
    """
    从本地 `supply_ldxp_merchants`（广场名录）与 `supply_offers`（宽泛比价库）汇总去重链动小铺店铺线索，
    产出「一行一个店铺」的 `LdxpShop` 种子列表与覆盖统计。
    """
    ts = fetched_at or utc_now_iso()
    merchant_rows = store.iter_ldxp_merchant_shop_rows()
    offer_rows = store.iter_ldxp_offer_shop_rows()

    buckets: dict[str, dict[str, Any]] = {}

    def _ensure_bucket(slug: str) -> dict[str, Any]:
        key = slug.lower()
        ent = buckets.get(key)
        if ent is None:
            ent = {
                "shop_slug_key": key,
                "shop_slug": slug,
                "shop_url": build_ldxp_shop_url(slug, base_url),
                "nickname": "",
                "in_square": False,
                "agent_key": "",
                "agent_key_source": "",
                "discovered_sources": [],
                "wide_shop_names": [],
                "wide_offer_count": 0,
                "seed_updated_at": ts,
            }
            buckets[key] = ent
        return ent

    for m in merchant_rows:
        slug = extract_ldxp_shop_slug(str(m.get("shop_url") or ""))
        if not slug:
            continue
        ent = _ensure_bucket(slug)
        in_sq = bool(m.get("in_square", False))
        m_source = str(m.get("source") or "").strip()
        ent["in_square"] = bool(ent["in_square"] or in_sq)
        ak = str(m.get("agent_key") or "").strip()
        if ak and (in_sq or not ent["agent_key"]):
            ent["agent_key"] = ak
            if in_sq:
                ent["agent_key_source"] = "square"
            elif m_source == "discovered_shop":
                ent["agent_key_source"] = "llm"
            elif m_source == "manual_agent_key":
                ent["agent_key_source"] = "manual"
            else:
                ent["agent_key_source"] = ent["agent_key_source"] or "square"
        nick = clean_text(m.get("nickname"))
        if nick and not ent["nickname"]:
            ent["nickname"] = nick
        src_tag = "square" if in_sq else (m_source or "square")
        if src_tag not in ent["discovered_sources"]:
            ent["discovered_sources"].append(src_tag)

    wide_matched = 0
    wide_unmatched = 0
    for doc in offer_rows:
        slug, _via = extract_ldxp_shop_slug_from_offer(doc)
        if not slug:
            wide_unmatched += 1
            continue
        wide_matched += 1
        ent = _ensure_bucket(slug)
        ent["wide_offer_count"] += 1
        sid = str(doc.get("source_id") or "").strip()
        if sid and sid not in ent["discovered_sources"]:
            ent["discovered_sources"].append(sid)
        sname = clean_text(doc.get("shop_name"))
        if sname and sname not in ent["wide_shop_names"] and len(ent["wide_shop_names"]) < _WIDE_NAME_CAP_PER_SHOP:
            ent["wide_shop_names"].append(sname)

    seeds = [LdxpShop.model_validate(item) for item in buckets.values()]
    seeds.sort(key=lambda s: (0 if not s.agent_key else 1, -int(s.wide_offer_count or 0), s.shop_slug_key))

    stats = {
        "square_merchants_total": len(merchant_rows),
        "wide_offers_total": len(offer_rows),
        "wide_offers_matched": wide_matched,
        "wide_offers_unmatched": wide_unmatched,
        "shops_total": len(seeds),
        "shops_in_square": sum(1 for s in seeds if s.in_square),
        "shops_without_agent_key": sum(1 for s in seeds if not s.agent_key),
    }
    return seeds, stats


class LdxpShopInfoClient:
    """链动小铺公开店铺信息接口 `/shopApi/Shop/info` 只读客户端（无需登录凭证）。"""

    def __init__(
        self,
        *,
        base_url: str = LDXP_DEFAULT_BASE_URL,
        http_client: Optional[Any] = None,
        request_interval_seconds: float = _DEFAULT_SHOP_INFO_INTERVAL_SECONDS,
        timeout: float = 15.0,
        use_proxy: bool = False,
        ratelimit_waits: Sequence[float] = _RATELIMIT_COOLDOWN_WAITS,
    ) -> None:
        self.base_url = (base_url or LDXP_DEFAULT_BASE_URL).strip().rstrip("/") or LDXP_DEFAULT_BASE_URL
        self.request_interval_seconds = _clamp_interval(request_interval_seconds)
        self.timeout = max(5.0, float(timeout or 15.0))
        self.use_proxy = bool(use_proxy)
        self._ratelimit_waits: tuple[float, ...] = tuple(max(0.0, float(w)) for w in ratelimit_waits)
        self._last_req_ts: float = 0.0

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

    def fetch_shop_info(
        self,
        shop_slug: str,
        *,
        fetched_at: Optional[str] = None,
        stop_event: Optional[threading.Event] = None,
    ) -> tuple[str, dict[str, Any]]:
        """拉取单个公开店铺档案，返回 `(status_tag, fields_dict)`（保留原始公告正文，不做规则切分）。"""
        slug = str(shop_slug or "").strip()
        if not slug:
            raise ValueError("shop_slug 不能为空")

        url = f"{self.base_url}/shopApi/Shop/info"
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json;charset=UTF-8",
            "Origin": self.base_url,
            "Referer": f"{self.base_url}/shop/{quote(slug)}",
        }
        rate_waits = self._ratelimit_waits
        rate_attempt = 0

        while True:
            if stop_event is not None and stop_event.is_set():
                raise LdxpTransportError("任务已手动停止")
            self._sleep_polite(stop_event)

            resp = self._client.post(
                url,
                use_proxy=self.use_proxy,
                headers=headers,
                json_body={"token": slug},
                timeout=self.timeout,
            )

            if resp.error:
                raise LdxpTransportError(f"{resp.error_type or 'http_error'}: {resp.error}")

            hdrs_lower = {str(k).lower(): str(v).lower() for k, v in (resp.headers or {}).items()}
            is_tengine_ratelimit = (
                resp.status_code == 403
                and "ratelimit" in hdrs_lower.get("x-tengine-error", "")
            )
            if resp.status_code == 429 or is_tengine_ratelimit:
                if rate_attempt < len(rate_waits):
                    delay = rate_waits[rate_attempt]
                    rate_attempt += 1
                    self.request_interval_seconds = min(5.0, max(self.request_interval_seconds * 1.25, 2.5))
                    logger.warning(
                        "[ldxp_shops] 命中频控 (HTTP %s, x-tengine-error=%s)，退避 %.1fs 并降速至 %.2fs (%s)",
                        resp.status_code,
                        hdrs_lower.get("x-tengine-error", ""),
                        delay,
                        self.request_interval_seconds,
                        slug,
                    )
                    if delay > 0:
                        if stop_event is not None:
                            if stop_event.wait(delay):
                                raise LdxpTransportError("任务已手动停止")
                        else:
                            time.sleep(delay)
                    continue
                raise LdxpChallengeError(f"HTTP {resp.status_code} 限流冷却后仍被拒绝 ({slug})")

            if resp.status_code == 403 and not is_tengine_ratelimit and "网站防火墙" in (resp.text or ""):
                return (
                    "waf_blocked",
                    {
                        "shop_status": "waf_blocked",
                        "info_synced_at": fetched_at or utc_now_iso(),
                        "last_info_error": "单店参数触发源站防火墙(HTTP 403)，已跳过",
                    },
                )

            if resp.challenge and resp.challenge.blocked:
                raise LdxpChallengeError(
                    f"命中上游防护 ({resp.challenge.blocker_type}): {resp.challenge.detail}"
                )

            if resp.status_code == 403:
                raise LdxpChallengeError("HTTP 403 被上游 WAF 拒绝，已中止避免触发风控")

            if resp.status_code >= 500:
                raise LdxpTransportError(f"HTTP {resp.status_code} 上游服务异常")

            try:
                body = json.loads(resp.text or "")
            except Exception as exc:
                raise LdxpApiError("invalid_json", f"HTTP {resp.status_code} 响应非合法 JSON: {exc}") from exc

            if not isinstance(body, Mapping):
                raise LdxpApiError("invalid_body", "响应体不是 JSON 对象")

            ts = fetched_at or utc_now_iso()
            code = body.get("code")
            if code == 1 and isinstance(body.get("data"), Mapping):
                data = body["data"]
                official_slug = clean_text(data.get("token")) or slug
                raw_link = clean_text(data.get("link"))
                shop_url = (
                    raw_link
                    if raw_link.startswith(("http://", "https://"))
                    else build_ldxp_shop_url(official_slug, self.base_url)
                )
                raw_desc = str(data.get("description") or "").replace("\r\n", "\n").strip()
                if len(raw_desc) > 16000:
                    raw_desc = raw_desc[:15999].rstrip() + "…"
                raw_avatar = clean_text(data.get("avatar"))
                avatar = raw_avatar if raw_avatar.startswith(("http://", "https://")) else ""
                raw_site = clean_text(data.get("link_website"))
                link_website = raw_site if raw_site.startswith(("http://", "https://")) else ""
                link_buttons = normalize_shop_link_buttons(data.get("link_buttons"))

                return (
                    "active",
                    {
                        "shop_slug": official_slug,
                        "shop_url": shop_url,
                        "nickname": clean_text(data.get("nickname")) or official_slug,
                        "description": raw_desc,
                        "avatar": avatar,
                        "contact_qq": clean_text(data.get("contact_qq")),
                        "contact_wechat": clean_text(data.get("contact_wechat")),
                        "contact_mobile": clean_text(data.get("contact_mobile")),
                        "link_website": link_website,
                        "link_buttons": link_buttons,
                        "login_province": clean_text(data.get("login_province")),
                        "goods_count": _to_int(data.get("goods_count"), default=0) or 0,
                        "card_count": _to_int(data.get("card_count"), default=0) or 0,
                        "resource_count": _to_int(data.get("resource_count"), default=0) or 0,
                        "equity_count": _to_int(data.get("equity_count"), default=0) or 0,
                        "article_count": _to_int(data.get("article_count"), default=0) or 0,
                        "sell_count": _to_int(data.get("sell_count"), default=0) or 0,
                        "deposit_money": _to_non_negative_float(data.get("deposit_money")),
                        "auth_status": _to_int(data.get("auth_status"), default=None),
                        "shop_status": "active",
                        "info_synced_at": ts,
                        "last_info_error": "",
                    },
                )

            msg = clean_text(body.get("msg") or body.get("message") or "")
            if any(k in msg.lower() for k in _CHALLENGE_ERR_KEYWORDS):
                raise LdxpChallengeError(f"触发风控限制 (code={code}): {msg}")
            if code == 0 and any(k in msg for k in _NOT_FOUND_MSG_KEYWORDS):
                return (
                    "not_found",
                    {
                        "shop_status": "not_found",
                        "info_synced_at": ts,
                        "last_info_error": msg or "店铺链接不存在",
                    },
                )
            raise LdxpApiError(code, msg)


def sync_ldxp_shops(
    store: Optional[SupplyStore],
    config: Optional[Mapping[str, Any]] = None,
    *,
    only_without_agent_key: bool = True,
    only_new_shops: bool = True,
    skip_recent_minutes: Optional[float] = None,
    max_shops: int = 0,
    request_interval_seconds: Optional[float] = None,
    dry_run: bool = False,
    stop_event: Optional[threading.Event] = None,
    progress_cb: Optional[Callable[[dict[str, Any]], None]] = None,
    http_client: Optional[Any] = None,
) -> dict[str, Any]:
    """
    全网链动店铺档案编排器：
    1. 从 `supply_ldxp_merchants` + `supply_offers` 汇总去重所有链动店铺网址并写入 `supply_ldxp_shops`；
    2. 默认 `only_new_shops=True` 永久跳过已拉取店铺（仅补新店与上次瞬态失败店），单店宝塔规则跳过并防连坐熔断；
    3. 瞬态故障/真 WAF 严格 Fail-Closed，绝不污染 `shop_status`。
    """
    cfg = dict(config or {})
    base_url = str(cfg.get("base_url") or LDXP_DEFAULT_BASE_URL).strip() or LDXP_DEFAULT_BASE_URL
    interval = _clamp_interval(
        request_interval_seconds
        if request_interval_seconds is not None
        else (cfg.get("shop_info_interval_seconds") or _DEFAULT_SHOP_INFO_INTERVAL_SECONDS)
    )
    raw_skip = skip_recent_minutes if skip_recent_minutes is not None else cfg.get("skip_recent_minutes")
    effective_skip_minutes = clamp_skip_minutes(raw_skip, default=_DEFAULT_SKIP_RECENT_MINUTES)

    started_at = utc_now_iso()
    start_mono = time.monotonic()

    state: dict[str, Any] = {
        "task_kind": "shops",
        "phase": "seeds",
        "mode": "shops",
        "started_at": started_at,
        "skip_recent_minutes": effective_skip_minutes,
        "shops_total_discovered": 0,
        "shops_without_agent_key": 0,
        "wide_offers_unmatched": 0,
        "shops_recent_skipped": 0,
        "shops_already_synced_skipped": 0,
        "shops_total": 0,
        "shops_processed": 0,
        "shops_active": 0,
        "shops_not_found": 0,
        "shops_waf_blocked": 0,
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

    seeds: list[LdxpShop] = []
    if store is not None:
        if not dry_run:
            store.ensure_indexes()
        seeds, seed_stats = collect_ldxp_shop_seeds(store, base_url=base_url, fetched_at=started_at)
        state["shops_total_discovered"] = int(seed_stats.get("shops_total") or 0)
        state["shops_without_agent_key"] = int(seed_stats.get("shops_without_agent_key") or 0)
        state["wide_offers_unmatched"] = int(seed_stats.get("wide_offers_unmatched") or 0)
        if seeds and not dry_run:
            store.upsert_ldxp_shop_seeds(seeds)

    if store is not None and not dry_run:
        eligible = store.list_ldxp_shops_for_sync(only_without_agent_key=only_without_agent_key)
    else:
        eligible = [s for s in seeds if (not s.agent_key if only_without_agent_key else True)]

    def _is_terminal_synced(sh: LdxpShop) -> bool:
        if sh.shop_status not in ("active", "not_found", "waf_blocked") or not sh.info_synced_at:
            return False
        return sh.shop_status in ("not_found", "waf_blocked") or not sh.last_info_error

    if only_new_shops:
        queue = [s for s in eligible if not _is_terminal_synced(s)]
    elif effective_skip_minutes > 0.0:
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

    client = LdxpShopInfoClient(
        base_url=base_url,
        http_client=http_client,
        request_interval_seconds=interval,
        use_proxy=bool(cfg.get("use_proxy", False)),
    )

    fatal_status = ""
    consecutive_transport_errors = 0
    consecutive_waf_blocked = 0
    try:
        for shop in queue:
            if stop_event is not None and stop_event.is_set():
                state["stopped"] = True
                break

            label = shop.nickname or (shop.wide_shop_names[0] if shop.wide_shop_names else shop.shop_slug)
            state["current_merchant"] = f"{label} ({shop.shop_slug})"
            _emit(state)
            item_ts = utc_now_iso()

            try:
                tag, info_fields = client.fetch_shop_info(
                    shop.shop_slug,
                    fetched_at=item_ts,
                    stop_event=stop_event,
                )
                consecutive_transport_errors = 0
                if store is not None and not dry_run:
                    store.update_ldxp_shop_info(shop.shop_slug_key, **info_fields)
                state["shops_processed"] += 1
                if tag == "active":
                    consecutive_waf_blocked = 0
                    state["shops_active"] += 1
                elif tag == "not_found":
                    consecutive_waf_blocked = 0
                    state["shops_not_found"] += 1
                elif tag == "waf_blocked":
                    consecutive_waf_blocked += 1
                    state["shops_waf_blocked"] += 1
                    if consecutive_waf_blocked >= _CONSECUTIVE_WAF_BLOCKED_LIMIT:
                        fatal_status = FetchStatus.CHALLENGE_BLOCKED.value
                        state["error"] = f"连续 {consecutive_waf_blocked} 家不同店铺触发源站防火墙，已触发熔断停止"
                        break
            except LdxpChallengeError as exc:
                err_txt = f"{shop.shop_slug}: {exc}"
                state["shops_failed"] += 1
                state["recent_errors"] = (state["recent_errors"] + [err_txt])[-10:]
                if store is not None and not dry_run:
                    store.update_ldxp_shop_info(shop.shop_slug_key, last_info_error=str(exc))
                fatal_status = FetchStatus.CHALLENGE_BLOCKED.value
                state["error"] = str(exc)
                break
            except LdxpTransportError as exc:
                if stop_event is not None and stop_event.is_set():
                    state["stopped"] = True
                    break
                consecutive_waf_blocked = 0
                consecutive_transport_errors += 1
                state["shops_failed"] += 1
                err_txt = f"{shop.shop_slug}: {exc}"
                state["recent_errors"] = (state["recent_errors"] + [err_txt])[-10:]
                if store is not None and not dry_run:
                    store.update_ldxp_shop_info(shop.shop_slug_key, last_info_error=str(exc))
                if consecutive_transport_errors >= _MAX_CONSECUTIVE_TRANSPORT_ERRORS:
                    fatal_status = FetchStatus.UNREACHABLE.value
                    state["error"] = f"连续 {consecutive_transport_errors} 家店铺请求失败，已触发熔断停止: {exc}"
                    break
            except LdxpApiError as exc:
                consecutive_waf_blocked = 0
                consecutive_transport_errors = 0
                state["shops_failed"] += 1
                err_txt = f"{shop.shop_slug}: {exc}"
                state["recent_errors"] = (state["recent_errors"] + [err_txt])[-10:]
                if store is not None and not dry_run:
                    store.update_ldxp_shop_info(shop.shop_slug_key, last_info_error=str(exc))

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


def compute_shop_llm_source_hash(shop: LdxpShop) -> str:
    """计算店铺待提码文本内容（官方名+宽泛名+公告+自定义按钮名）的确定性指纹，未变化则绝不重复调大模型。"""
    payload: list[Any] = [
        clean_text(shop.nickname),
        [clean_text(x) for x in (shop.wide_shop_names or []) if clean_text(x)],
        str(shop.description or "").strip()[:_LLM_NOTICE_MAX_CHARS],
    ]
    btn_names = join_shop_link_button_names(shop.link_buttons)
    if btn_names:
        payload.append(btn_names)
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _sanitize_extracted_agent_key(raw: Any) -> str:
    """清洗并校验大模型提取的对接码，拦截空值占位、空白符、网址域名及明显噪点。"""
    text = str(raw or "").strip().strip("\"'`“”‘’[]()【】")
    text = text.strip("：:").strip()
    if not text or len(text) < 2 or len(text) > 48:
        return ""
    if any(ch.isspace() for ch in text):
        return ""
    low = text.lower()
    if low in _LLM_NULL_PLACEHOLDERS:
        return ""
    if "http" in low or "://" in low or "t.me" in low or "/" in text or "@" in text:
        return ""
    if _DOMAIN_SUFFIX_RE.search(low):
        return ""
    return text


def extract_ldxp_shop_agent_keys_with_llm(
    store: SupplyStore,
    *,
    base_url: str = LDXP_DEFAULT_BASE_URL,
    batch_size: int = _LLM_EXTRACT_BATCH_SIZE,
    preset_model_group: str = "low",
    stop_event: Optional[threading.Event] = None,
    progress_cb: Optional[Callable[[dict[str, Any]], None]] = None,
    llm_caller: Optional[Callable[..., tuple[Optional[Any], dict[str, Any]]]] = None,
) -> dict[str, Any]:
    """
    批量调用低档大模型（默认 40 家/批）从非广场店铺店名与公告中提取明确公开的对接码；
    结果直接写回 `supply_ldxp_shops` 并安全汇入 `supply_ldxp_merchants`（内容哈希一致时自动跳过）。
    """
    safe_batch = max(1, min(100, int(batch_size or _LLM_EXTRACT_BATCH_SIZE)))
    candidates = store.list_ldxp_shops_for_llm_extract()
    pending: list[tuple[LdxpShop, str]] = []
    for sh in candidates:
        h = compute_shop_llm_source_hash(sh)
        if sh.llm_source_hash == h:
            continue
        pending.append((sh, h))

    skipped_cached = max(0, len(candidates) - len(pending))
    total_batches = (len(pending) + safe_batch - 1) // safe_batch if pending else 0

    state: dict[str, Any] = {
        "phase": "llm_extract",
        "llm_candidates_total": len(candidates),
        "llm_skipped_cached": skipped_cached,
        "llm_pending_total": len(pending),
        "llm_batches_total": total_batches,
        "llm_batches_done": 0,
        "llm_batches_failed": 0,
        "llm_shops_processed": 0,
        "llm_keys_found": 0,
        "llm_merchants_added": 0,
        "llm_model_used": "",
        "llm_errors": [],
        "stopped": False,
    }

    def _emit(payload: dict[str, Any]) -> None:
        if progress_cb is not None:
            try:
                progress_cb(dict(payload))
            except Exception:
                pass

    _emit(state)
    if not pending:
        return {**state, "ok": True}

    caller = llm_caller or call_llm_json

    def _validate_batch(data: Any) -> Optional[str]:
        if not isinstance(data, Mapping) or not isinstance(data.get("items"), list):
            return "期望 JSON 对象包含 items 列表"
        for it in data["items"]:
            if not isinstance(it, Mapping) or "id" not in it:
                return "items 元素必须是包含 id 的对象"
        return None

    for b_idx in range(total_batches):
        if stop_event is not None and stop_event.is_set():
            state["stopped"] = True
            break

        batch = pending[b_idx * safe_batch : (b_idx + 1) * safe_batch]
        input_items = [
            {
                "id": i + 1,
                "official_name": sh.nickname,
                "wide_names": list(sh.wide_shop_names or []),
                "button_names": join_shop_link_button_names(sh.link_buttons),
                "notice": str(sh.description or "").strip()[:_LLM_NOTICE_MAX_CHARS],
            }
            for i, (sh, _h) in enumerate(batch)
        ]

        try:
            prompt, p_meta = render_prompt_template(
                LDXP_LLM_EXTRACT_PROMPT_FILENAME,
                {"ITEMS_JSON": json.dumps(input_items, ensure_ascii=False)},
            )
        except FileNotFoundError:
            prompt = (
                "Extract explicit LDXP agent_key from official_name/wide_names/notice; "
                'return JSON {"items":[{"id":1,"agent_key":""}]}.\n'
                + json.dumps(input_items, ensure_ascii=False)
            )
            p_meta = {"prompt_file": LDXP_LLM_EXTRACT_PROMPT_FILENAME}

        parsed, trace = caller(
            prompt,
            prompt_meta=p_meta,
            preset_model_group=preset_model_group,
            expected_type=dict,
            validator=_validate_batch,
            timeout=120,
            max_attempts=2,
            retry_times=2,
            task_label="ldxp_extract_agent_key",
            logger_obj=logger,
        )
        if trace.get("model_used"):
            state["llm_model_used"] = str(trace["model_used"])

        if not trace.get("ok") or not isinstance(parsed, Mapping):
            err_msg = str(trace.get("error") or "低档模型提码调用失败")
            state["llm_batches_failed"] += 1
            state["llm_errors"] = (state["llm_errors"] + [f"batch#{b_idx + 1}: {err_msg}"])[-10:]
            _emit(state)
            low_err = err_msg.lower()
            if any(m in low_err for m in ("未配置 api 密钥", "缺少 cloud_ai", "未安装 openai", "密钥无效")):
                break
            continue

        id_to_key: dict[int, str] = {}
        for row in parsed.get("items") or []:
            if not isinstance(row, Mapping):
                continue
            rid = _to_int(row.get("id"), default=None)
            if rid is None:
                continue
            id_to_key[rid] = _sanitize_extracted_agent_key(row.get("agent_key"))

        now_ts = utc_now_iso()
        hit_shops: list[LdxpShop] = []
        for idx_in_batch, (sh, sh_hash) in enumerate(batch, start=1):
            ak = id_to_key.get(idx_in_batch, "")
            if ak:
                store.update_ldxp_shop_info(
                    sh.shop_slug_key,
                    agent_key=ak,
                    agent_key_source="llm",
                    llm_source_hash=sh_hash,
                    llm_extracted_at=now_ts,
                )
                hit_shops.append(sh.model_copy(update={"agent_key": ak, "agent_key_source": "llm"}))
                state["llm_keys_found"] += 1
            else:
                store.update_ldxp_shop_info(
                    sh.shop_slug_key,
                    llm_source_hash=sh_hash,
                    llm_extracted_at=now_ts,
                )
            state["llm_shops_processed"] += 1

        if hit_shops:
            added = store.ensure_ldxp_discovered_merchants(hit_shops, fetched_at=now_ts, base_url=base_url)
            state["llm_merchants_added"] += int(added)

        state["llm_batches_done"] += 1
        _emit(state)

    return {**state, "ok": state["llm_batches_failed"] == 0 and not state["stopped"]}


def export_ldxp_shops_csv_text(rows: Sequence[Any]) -> str:
    """将全网链动店铺档案导出为带 UTF-8 BOM 与防公式注入处理的 CSV（方便直接供模型提取对接码）。"""
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow([
        "店铺名称(官方)",
        "宽泛库店名",
        "店铺网址",
        "店铺Slug",
        "已知对接码(agent_key)",
        "对接码来源",
        "是否在货源广场",
        "店铺状态",
        "按钮名称",
        "官方公告/简介(完整原文)",
        "店内商品数",
        "累计销量",
        "保证金(CNY)",
        "实名状态",
        "联系QQ",
        "联系微信",
        "联系手机",
        "自定义网址",
        "登录地区",
        "发现来源",
        "宽泛库商品数",
        "最近同步时间",
        "最近同步错误",
    ])
    for row in list(rows)[:_CSV_MAX_ROWS]:
        s = row if isinstance(row, LdxpShop) else LdxpShop.model_validate(row)
        writer.writerow([
            sanitize_csv_cell(s.nickname),
            sanitize_csv_cell(" | ".join(s.wide_shop_names)),
            sanitize_csv_cell(s.shop_url),
            sanitize_csv_cell(s.shop_slug),
            sanitize_csv_cell(s.agent_key),
            sanitize_csv_cell(s.agent_key_source),
            "是" if s.in_square else "否",
            sanitize_csv_cell(s.shop_status),
            sanitize_csv_cell(join_shop_link_button_names(s.link_buttons)),
            sanitize_csv_cell(s.description),
            s.goods_count,
            s.sell_count,
            "" if s.deposit_money is None else f"{s.deposit_money:g}",
            "" if s.auth_status is None else s.auth_status,
            sanitize_csv_cell(s.contact_qq),
            sanitize_csv_cell(s.contact_wechat),
            sanitize_csv_cell(s.contact_mobile),
            sanitize_csv_cell(s.link_website),
            sanitize_csv_cell(s.login_province),
            sanitize_csv_cell(" / ".join(s.discovered_sources)),
            s.wide_offer_count,
            sanitize_csv_cell(s.info_synced_at),
            sanitize_csv_cell(s.last_info_error),
        ])
    return buf.getvalue()
