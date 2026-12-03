# -*- coding: utf-8 -*-
"""Layer 1 自动化 API 履约与闭环分类（极简纯 Python 驱动：询价 / 查余额 / 安全 dry_run 执行）。"""
from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional
from urllib.parse import urlencode, urlsplit

from supply.base import clean_text, parse_html_soup
from supply.http_client import SupplyHttpClient
from supply.registry import AdapterRegistry

# 第一批精选高信息差国外 AI + 海外高毛利 + 全自动基建源头（经实测稳态，同步自 settings.ENABLED_SOURCES）
BATCH1_SOURCE_IDS: tuple[str, ...] = (
    "openprice",
    "aiapiprice",
    "cccrad",
    "ai_iq6",
    "qifeng_ai",
    "catcard",
    "zhanghao66",
    "driffle",
    "plati_market",
    "stacksocial",
    "nf_video",
    "goingbus",
    "gamsgo",
    "fivesim",
    "grizzlysms",
    "zhanghaoya",
    "openrouter",
    "happyapi",
)

WORKFLOW_LABELS: dict[str, str] = {
    "api_auto": "API全自动（查价/余额/下单或调用）",
    "manual_relist": "手动建品赚差价（监控底价后在己方平台上架）",
    "cps_redirect": "免履约CPS直跳（无库存售后纯返佣）",
}


def classify_workflow(
    *,
    source_id: str,
    monetization_mode: str = "",
    delivery_mode: str = "",
) -> str:
    """统一判定数据源或单条报价的商业闭环路径（唯一权威规则）。"""
    sid = (source_id or "").strip().lower()
    if sid in AUTO_PROVIDER_FACTORIES:
        return "api_auto"
    mode = (monetization_mode or "").strip().lower()
    dm = (delivery_mode or "").strip().lower()
    if mode == "cps_affiliate" or dm == "cps_redirect":
        return "cps_redirect"
    return "manual_relist"


AUTOMATION_FILTER_LABELS: dict[str, str] = {
    "auto_all": "全部可自动化/可对接（含发卡对接+API+CPS+买断）",
    "faka_dock": "发卡一键货源对接（链动小铺 / 16688 / 云猫 / 异次元 / 独角）",
    "api_auto": "全自动采购 API（接码 / 代理 / SSL / 批发账号）",
    "cps_redirect": "一次配码 CPS 直跳（配置推广码免人工下单）",
    "buyout_plr": "一次买断自动发卡（PLR/MRR 素材包）",
    "manual_only": "需人工去上游下单 / 独立小店",
    "radar_ref": "纯价格参照雷达（只比价不直接成交）",
}

# 发卡生态“一键货源对接 / 共享店铺”识别规则（SSOT：Python 分类与 MongoDB 查询共用）
FAKA_DOCK_HOST_PLATFORMS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("wzyp.cn", "ldxp.cn"), "链动小铺"),
    (("16688.store", "16688.com.cn"), "16688卡网"),
    (("catfk.com",), "云猫寄售"),
    (("1pvf.com",), "轻舟寄售"),
)
FAKA_DOCK_HOST_REGEX: str = r"^https?://(?:[^/]+\.)?(?:wzyp\.cn|ldxp\.cn|16688\.store|16688\.com\.cn|catfk\.com|1pvf\.com)(?:[:/]|$)"
FAKA_DOCK_SOURCE_PLATFORMS: dict[str, str] = {
    "kelie_faka": "ACG-Faka",
    "qifeng_ai": "Dujiao-Next",
}
FAKA_DOCK_SOURCE_IDS: frozenset[str] = frozenset(FAKA_DOCK_SOURCE_PLATFORMS.keys())

API_AUTO_SOURCE_IDS: frozenset[str] = frozenset({
    "fivesim",
    "grizzlysms",
    "onlinesim",
    "smspva",
    "gogetssl",
    "proxy_seller",
    "firstmail",
    "darkstore",
    "textverified",
    "juicysms",
    "zhanghaoya",
    "herosms",
    "sms_man",
    "turgame",
    "porkbun",
})

CPS_SOURCE_IDS: frozenset[str] = frozenset({
    "nf_video",
    "goingbus",
    "bandwagonhost",
    "stacksocial",
    "dealmirror",
    "codecanyon",
    "themeforest",
    "decodo",
    "webshare",
    "eneba",
    "plati_market",
    "wmcentre",
    "ggsel",
    "mobimatter",
    "driffle",
    "k4g",
    "g2g",
    "accsmarket",
    "appsumo",
    "gamsgo",
    "racknerd",
    "dmit",
    "contabo",
    "iproyal",
    "saily",
    "gamivo",
    "kinguin",
    "g2a",
    "namecheap",
    "namesilo",
    "partnershare",
    "offgamers",
    "whop",
})

BUYOUT_PLR_SOURCE_IDS: frozenset[str] = frozenset({
    "resellready",
    "systemdigitalstudio",
    "idplr",
    "plr_me",
})

RADAR_ONLY_SOURCE_IDS: frozenset[str] = frozenset({
    "apppricelens",
    "geopriced",
    "esimdb",
    "esims_io",
    "gpuprice",
    "aiguangchang",
})

AGGREGATOR_DOCK_SOURCE_IDS: frozenset[str] = frozenset({
    "openprice",
    "cardnav",
    "aiapiprice",
    "quanqusou",
})

AGGREGATOR_SELF_HOSTS: frozenset[str] = frozenset({
    "openprice.club",
    "cardnav.xyz",
    "aiapiprice.com",
    "quanqusou.com",
    "aiguangchang.cn",
})


def _host_matches_suffix(host: str, suffix: str) -> bool:
    return host == suffix or host.endswith(f".{suffix}")


def classify_offer_automation(
    *,
    source_id: str,
    url: str = "",
    delivery_mode: str = "",
    monetization_mode: str = "",
) -> tuple[str, str]:
    """判定单条上游报价属于哪类可自动化/可对接模式 -> (code, concise_badge_label)。"""
    sid = (source_id or "").strip().lower()
    host = (urlsplit((url or "").strip()).hostname or "").lower().removeprefix("www.")
    if host:
        for suffixes, label in FAKA_DOCK_HOST_PLATFORMS:
            if any(_host_matches_suffix(host, sfx) for sfx in suffixes):
                return ("faka_dock", f"发卡一键对接 · {label}")

    if sid in FAKA_DOCK_SOURCE_PLATFORMS:
        return ("faka_dock", f"发卡一键对接 · {FAKA_DOCK_SOURCE_PLATFORMS[sid]}")

    if sid in API_AUTO_SOURCE_IDS:
        return ("api_auto", "全自动采购API")

    mode = (monetization_mode or "").strip().lower()
    dm = (delivery_mode or "").strip().lower()
    if sid in CPS_SOURCE_IDS or mode == "cps_affiliate" or dm == "cps_redirect":
        suffix = " · 兼API" if sid == "mobimatter" else ""
        return ("cps_redirect", f"一次配码CPS{suffix}")

    if sid in BUYOUT_PLR_SOURCE_IDS or mode == "buyout_plr":
        return ("buyout_plr", "买断自动发卡")

    if sid in RADAR_ONLY_SOURCE_IDS or (sid in AGGREGATOR_DOCK_SOURCE_IDS and host in AGGREGATOR_SELF_HOSTS):
        return ("radar_ref", "纯比价参照")

    return ("manual_only", "需人工下单")


@dataclass(frozen=True)
class ApiQuoteResult:
    """统一的 API 实时询价与可用性探测返回模型。"""

    source_id: str
    ok: bool
    summary: str
    items: list[dict[str, Any]] = field(default_factory=list)
    error: str = ""


@dataclass(frozen=True)
class ApiBalanceResult:
    """统一的 API 凭证校验与账户余额查询返回模型。"""

    source_id: str
    configured: bool
    ok: bool
    balance_text: str = ""
    raw: dict[str, Any] = field(default_factory=dict)
    requirement: str = ""
    error: str = ""


@dataclass(frozen=True)
class ApiExecutionResult:
    """统一的 API 自动化采购 / 提取 / 调用返回模型（默认 dry_run=True 防误扣费）。"""

    source_id: str
    dry_run: bool
    ok: bool
    action: str
    summary: str
    payload: dict[str, Any] = field(default_factory=dict)
    error: str = ""


class AutoApiProvider(ABC):
    """所有可编程全自动 API 源头的统一向上服务契约（询价 -> 查余额 -> 自动执行）。"""

    source_id: str
    display_name: str
    auth_fields: tuple[str, ...]
    requires_proxy: bool = True

    def has_credentials(self, config: dict[str, Any]) -> bool:
        return all(bool(str(config.get(k) or "").strip()) for k in self.auth_fields)

    def missing_credential_hint(self) -> str:
        fields = ", ".join(self.auth_fields)
        return f"请在 settings.py -> API_SOURCES['{self.source_id}'] 中填写 {fields}"

    @abstractmethod
    def probe_quote(self, client: SupplyHttpClient, *, query: str = "") -> ApiQuoteResult:
        """无需鉴权探测公开报价与通道库存状态。"""

    @abstractmethod
    def check_balance(self, client: SupplyHttpClient, config: dict[str, Any]) -> ApiBalanceResult:
        """校验配置密钥并查询上游实时余额。"""

    @abstractmethod
    def execute(
        self,
        client: SupplyHttpClient,
        config: dict[str, Any],
        *,
        target: str,
        quantity: int = 1,
        extra: Optional[dict[str, Any]] = None,
        dry_run: bool = True,
    ) -> ApiExecutionResult:
        """执行真实采购/提卡/推理；dry_run=True 时仅构造并校验参数不扣费。"""


class FiveSimAutoProvider(AutoApiProvider):
    """5sim 全自动接码 API 驱动：查价 -> 查余额 -> 购号 `/user/buy/activation` -> 取码 `/user/check`。"""

    source_id = "fivesim"
    display_name = "5sim 接码 API"
    auth_fields = ("api_key",)
    requires_proxy = True

    def probe_quote(self, client: SupplyHttpClient, *, query: str = "") -> ApiQuoteResult:
        svc = (query or "openai").strip().lower()
        resp = client.get("https://5sim.net/v1/guest/prices", use_proxy=True, timeout=20.0)
        if not resp.ok:
            return ApiQuoteResult(self.source_id, False, f"请求失败 HTTP {resp.status_code}", error=resp.error or str(resp.status_code))
        try:
            data = json.loads(resp.text)
        except Exception as exc:
            return ApiQuoteResult(self.source_id, False, "JSON 解析失败", error=str(exc))

        matches: list[dict[str, Any]] = []
        for country, svc_map in (data.items() if isinstance(data, dict) else []):
            if not isinstance(svc_map, dict):
                continue
            ops = svc_map.get(svc)
            if not isinstance(ops, dict):
                continue
            for op, st in ops.items():
                if not isinstance(st, dict):
                    continue
                cnt = int(st.get("count") or 0)
                cost = st.get("cost")
                if cnt > 0 and cost is not None:
                    matches.append({"country": country, "service": svc, "operator": op, "cost_usd": float(cost), "stock": cnt})
        matches.sort(key=lambda x: (x["cost_usd"], -x["stock"]))
        top = matches[:5]
        summary = (
            f"业务 [{svc}] 共 {len(matches)} 条有货通道，最低 ${top[0]['cost_usd']:g} USD @ {top[0]['country']} ({top[0]['operator']})"
            if top
            else f"业务 [{svc}] 暂无在库通道"
        )
        return ApiQuoteResult(self.source_id, bool(top), summary, items=top)

    def check_balance(self, client: SupplyHttpClient, config: dict[str, Any]) -> ApiBalanceResult:
        if not self.has_credentials(config):
            return ApiBalanceResult(self.source_id, False, False, requirement=self.missing_credential_hint())
        key = str(config["api_key"]).strip()
        resp = client.get(
            "https://5sim.net/v1/user/profile",
            use_proxy=True,
            headers={"Authorization": f"Bearer {key}", "Accept": "application/json"},
        )
        if not resp.ok:
            return ApiBalanceResult(self.source_id, True, False, error=resp.error or f"HTTP {resp.status_code}")
        try:
            data = json.loads(resp.text)
            bal = data.get("balance")
            return ApiBalanceResult(self.source_id, True, True, balance_text=f"${bal} USD", raw=data)
        except Exception as exc:
            return ApiBalanceResult(self.source_id, True, False, error=str(exc))

    def execute(
        self,
        client: SupplyHttpClient,
        config: dict[str, Any],
        *,
        target: str,
        quantity: int = 1,
        extra: Optional[dict[str, Any]] = None,
        dry_run: bool = True,
    ) -> ApiExecutionResult:
        # target 格式: "openai:georgia" 或 "openai"（默认取最优国家）
        parts = [p.strip().lower() for p in (target or "openai:georgia").split(":") if p.strip()]
        service = parts[0] if parts else "openai"
        country = parts[1] if len(parts) > 1 else "any"
        operator = str((extra or {}).get("operator") or "any")
        endpoint = f"https://5sim.net/v1/user/buy/activation/{country}/{operator}/{service}"

        if dry_run:
            quote = self.probe_quote(client, query=service)
            return ApiExecutionResult(
                source_id=self.source_id,
                dry_run=True,
                ok=quote.ok,
                action="buy_activation_preview",
                summary=f"[DRY-RUN] 拟请求 {endpoint} | {quote.summary}",
                payload={"endpoint": endpoint, "has_credentials": self.has_credentials(config), "quote": quote.items[:3]},
                error=quote.error,
            )

        if not self.has_credentials(config):
            return ApiExecutionResult(self.source_id, False, False, "buy_activation", "缺少凭证", error=self.missing_credential_hint())
        key = str(config["api_key"]).strip()
        resp = client.get(endpoint, use_proxy=True, headers={"Authorization": f"Bearer {key}", "Accept": "application/json"})
        if not resp.ok:
            return ApiExecutionResult(self.source_id, False, False, "buy_activation", f"HTTP {resp.status_code}", error=resp.error or resp.text[:200])
        try:
            order = json.loads(resp.text)
        except Exception as exc:
            return ApiExecutionResult(self.source_id, False, False, "buy_activation", "返回非 JSON", error=str(exc))
        return ApiExecutionResult(
            source_id=self.source_id,
            dry_run=False,
            ok=bool(order.get("id")),
            action="buy_activation",
            summary=f"已购号 ID={order.get('id')} 手机号={order.get('phone')} 价格={order.get('price')}",
            payload=order,
        )


class GrizzlySmsAutoProvider(AutoApiProvider):
    """GrizzlySMS 全自动接码 API 驱动：getPrices -> getBalance -> getNumber -> getStatus。"""

    source_id = "grizzlysms"
    display_name = "GrizzlySMS 接码 API"
    auth_fields = ("api_key",)
    requires_proxy = True

    def probe_quote(self, client: SupplyHttpClient, *, query: str = "") -> ApiQuoteResult:
        svc = (query or "oi").strip().lower()
        resp = client.get("https://api.grizzlysms.com/stubs/handler_api.php", params={"action": "getPrices"}, use_proxy=True, timeout=20.0)
        if not resp.ok:
            return ApiQuoteResult(self.source_id, False, f"HTTP {resp.status_code}", error=resp.error or str(resp.status_code))
        try:
            data = json.loads(resp.text)
        except Exception as exc:
            return ApiQuoteResult(self.source_id, False, "JSON 解析失败", error=str(exc))
        rows: list[dict[str, Any]] = []
        for cid, svc_map in (data.items() if isinstance(data, dict) else []):
            info = svc_map.get(svc) if isinstance(svc_map, dict) else None
            if isinstance(info, dict) and int(info.get("count") or 0) > 0 and info.get("cost") is not None:
                rows.append({"country_id": str(cid), "service": svc, "cost_usd": float(info["cost"]), "stock": int(info["count"])})
        rows.sort(key=lambda x: (x["cost_usd"], -x["stock"]))
        top = rows[:5]
        summary = (
            f"代号 [{svc}] 共 {len(rows)} 个国家有货，最低 ${top[0]['cost_usd']:g} USD @ country={top[0]['country_id']} (库存 {top[0]['stock']})"
            if top
            else f"代号 [{svc}] 暂无有货通道"
        )
        return ApiQuoteResult(self.source_id, bool(top), summary, items=top)

    def check_balance(self, client: SupplyHttpClient, config: dict[str, Any]) -> ApiBalanceResult:
        if not self.has_credentials(config):
            return ApiBalanceResult(self.source_id, False, False, requirement=self.missing_credential_hint())
        resp = client.get(
            "https://api.grizzlysms.com/stubs/handler_api.php",
            params={"api_key": str(config["api_key"]).strip(), "action": "getBalance"},
            use_proxy=True,
        )
        if not resp.ok:
            return ApiBalanceResult(self.source_id, True, False, error=resp.error or f"HTTP {resp.status_code}")
        text = resp.text.strip()
        if text.startswith("ACCESS_BALANCE:"):
            bal = text.split(":", 1)[1].strip()
            return ApiBalanceResult(self.source_id, True, True, balance_text=f"${bal} USD", raw={"raw": text})
        return ApiBalanceResult(self.source_id, True, False, error=text[:120])

    def execute(
        self,
        client: SupplyHttpClient,
        config: dict[str, Any],
        *,
        target: str,
        quantity: int = 1,
        extra: Optional[dict[str, Any]] = None,
        dry_run: bool = True,
    ) -> ApiExecutionResult:
        # target 格式: "oi:16" (service:country_id)
        parts = [p.strip() for p in (target or "oi:16").split(":") if p.strip()]
        svc = parts[0] if parts else "oi"
        cid = parts[1] if len(parts) > 1 else "16"
        if dry_run:
            quote = self.probe_quote(client, query=svc)
            return ApiExecutionResult(
                source_id=self.source_id,
                dry_run=True,
                ok=quote.ok,
                action="getNumber_preview",
                summary=f"[DRY-RUN] 拟调用 getNumber(service={svc}, country={cid}) | {quote.summary}",
                payload={"service": svc, "country": cid, "has_credentials": self.has_credentials(config), "quote": quote.items[:3]},
                error=quote.error,
            )
        if not self.has_credentials(config):
            return ApiExecutionResult(self.source_id, False, False, "getNumber", "缺少凭证", error=self.missing_credential_hint())
        resp = client.get(
            "https://api.grizzlysms.com/stubs/handler_api.php",
            params={"api_key": str(config["api_key"]).strip(), "action": "getNumber", "service": svc, "country": cid},
            use_proxy=True,
        )
        txt = resp.text.strip()
        ok = resp.ok and txt.startswith("ACCESS_NUMBER:")
        return ApiExecutionResult(
            source_id=self.source_id,
            dry_run=False,
            ok=ok,
            action="getNumber",
            summary=txt[:120],
            payload={"raw": txt},
            error="" if ok else (resp.error or txt[:120]),
        )


class ZhangHaoYaAutoProvider(AutoApiProvider):
    """账号鸭全自动邮箱/账号提取 API：/store/ga/balance -> /store/ga/account。"""

    source_id = "zhanghaoya"
    display_name = "账号鸭自动提卡 API"
    auth_fields = ("extract_key",)
    requires_proxy = False

    def probe_quote(self, client: SupplyHttpClient, *, query: str = "") -> ApiQuoteResult:
        kw = (query or "outlook").strip().lower()
        resp = client.get("https://www.zhanghaoya.com/", auto_proxy_fallback=True, timeout=15.0)
        if not resp.ok:
            return ApiQuoteResult(self.source_id, False, f"HTTP {resp.status_code}", error=resp.error or str(resp.status_code))
        soup = parse_html_soup(resp.text)
        matches: list[dict[str, Any]] = []
        for a in soup.select("a.goods-link"):
            title = clean_text((a.select_one(".goods-title") or a).get_text(" "))
            if kw and kw not in title.lower():
                continue
            price_txt = clean_text((a.select_one(".goods-price") or a).get_text(" "))
            cnt_txt = clean_text((a.select_one(".goods-count") or a).get_text(" "))
            href = str(a.get("href") or "")
            m_id = re.search(r"/goods/(\d+)\.html", href)
            if not m_id:
                continue
            matches.append({"goods_id": m_id.group(1), "title": title[:60], "price": price_txt, "stock": cnt_txt})
        top = matches[:5]
        summary = f"关键词 [{kw}] 匹配 {len(matches)} 款商品，如 #{top[0]['goods_id']} {top[0]['price']}" if top else f"未匹配到 [{kw}]"
        return ApiQuoteResult(self.source_id, bool(top), summary, items=top)

    def check_balance(self, client: SupplyHttpClient, config: dict[str, Any]) -> ApiBalanceResult:
        if not self.has_credentials(config):
            return ApiBalanceResult(self.source_id, False, False, requirement=self.missing_credential_hint())
        key = str(config["extract_key"]).strip()
        resp = client.get("https://www.zhanghaoya.com/store/ga/balance", params={"key": key}, auto_proxy_fallback=True)
        if not resp.ok:
            return ApiBalanceResult(self.source_id, True, False, error=resp.error or f"HTTP {resp.status_code}")
        try:
            data = json.loads(resp.text)
            return ApiBalanceResult(self.source_id, True, bool(data.get("code") in (0, 200) or "balance" in str(data)), balance_text=str(data), raw=data)
        except Exception:
            return ApiBalanceResult(self.source_id, True, True, balance_text=resp.text.strip()[:120])

    def execute(
        self,
        client: SupplyHttpClient,
        config: dict[str, Any],
        *,
        target: str,
        quantity: int = 1,
        extra: Optional[dict[str, Any]] = None,
        dry_run: bool = True,
    ) -> ApiExecutionResult:
        # target 为货号或 goods_id，例如 "1142"
        goods_type = (target or "1142").strip()
        qty = max(1, int(quantity))
        if dry_run:
            return ApiExecutionResult(
                source_id=self.source_id,
                dry_run=True,
                ok=True,
                action="extract_account_preview",
                summary=f"[DRY-RUN] 拟请求 GET https://www.zhanghaoya.com/store/ga/account?type={goods_type}&quantity={qty}",
                payload={"type": goods_type, "quantity": qty, "has_credentials": self.has_credentials(config)},
            )
        if not self.has_credentials(config):
            return ApiExecutionResult(self.source_id, False, False, "extract_account", "缺少提卡密钥", error=self.missing_credential_hint())
        resp = client.get(
            "https://www.zhanghaoya.com/store/ga/account",
            params={"type": goods_type, "quantity": qty, "key": str(config["extract_key"]).strip()},
            auto_proxy_fallback=True,
        )
        if not resp.ok:
            return ApiExecutionResult(self.source_id, False, False, "extract_account", f"HTTP {resp.status_code}", error=resp.error or resp.text[:200])
        return ApiExecutionResult(
            source_id=self.source_id,
            dry_run=False,
            ok=True,
            action="extract_account",
            summary=f"提取成功 (len={len(resp.text)})",
            payload={"raw": resp.text[:2000]},
        )


class OpenAiCompatAutoProvider(AutoApiProvider):
    """OpenAI 兼容大模型 API 统一自动调用驱动（共用逻辑：OpenRouter / HappyAPI / 硅基流动）。"""

    def __init__(
        self,
        *,
        source_id: str,
        display_name: str,
        quote_url: str,
        chat_url: str,
        balance_url: str = "",
        requires_proxy: bool = True,
    ) -> None:
        self.source_id = source_id
        self.display_name = display_name
        self.auth_fields = ("api_key",)
        self.requires_proxy = requires_proxy
        self._quote_url = quote_url
        self._chat_url = chat_url
        self._balance_url = balance_url

    def probe_quote(self, client: SupplyHttpClient, *, query: str = "") -> ApiQuoteResult:
        kw = (query or "").strip().lower()
        resp = client.get(self._quote_url, use_proxy=self.requires_proxy, auto_proxy_fallback=True, timeout=15.0)
        if not resp.ok:
            return ApiQuoteResult(self.source_id, False, f"HTTP {resp.status_code}", error=resp.error or str(resp.status_code))
        try:
            data = json.loads(resp.text).get("data") or []
        except Exception as exc:
            return ApiQuoteResult(self.source_id, False, "JSON 解析失败", error=str(exc))

        items: list[dict[str, Any]] = []
        for row in data:
            if not isinstance(row, dict):
                continue
            mid = str(row.get("id") or row.get("model_name") or "").strip()
            if not mid:
                continue
            if kw and kw not in mid.lower():
                continue
            items.append({"model": mid, "ratio": row.get("model_ratio"), "pricing": row.get("pricing")})
            if len(items) >= 5:
                break
        summary = f"接口在线，匹配 {len(items)}/{len(data)} 个模型" + (f"（示例 {items[0]['model']}）" if items else "")
        return ApiQuoteResult(self.source_id, bool(data), summary, items=items)

    def check_balance(self, client: SupplyHttpClient, config: dict[str, Any]) -> ApiBalanceResult:
        if not self.has_credentials(config):
            return ApiBalanceResult(self.source_id, False, False, requirement=self.missing_credential_hint())
        key = str(config["api_key"]).strip()
        target_url = self._balance_url or f"{self._chat_url.rsplit('/chat/', 1)[0]}/models"
        resp = client.get(
            target_url,
            use_proxy=self.requires_proxy,
            auto_proxy_fallback=True,
            headers={"Authorization": f"Bearer {key}"},
        )
        if not resp.ok:
            return ApiBalanceResult(self.source_id, True, False, error=resp.error or f"HTTP {resp.status_code}")
        return ApiBalanceResult(self.source_id, True, True, balance_text=f"Key 验证通过 (HTTP {resp.status_code})", raw={"status": resp.status_code})

    def execute(
        self,
        client: SupplyHttpClient,
        config: dict[str, Any],
        *,
        target: str,
        quantity: int = 1,
        extra: Optional[dict[str, Any]] = None,
        dry_run: bool = True,
    ) -> ApiExecutionResult:
        model = (target or "gpt-4o-mini").strip()
        prompt = str((extra or {}).get("prompt") or "Reply with OK.")
        if dry_run:
            quote = self.probe_quote(client, query=model.split("/")[-1])
            return ApiExecutionResult(
                source_id=self.source_id,
                dry_run=True,
                ok=quote.ok,
                action="chat_completions_preview",
                summary=f"[DRY-RUN] 拟调用 POST {self._chat_url} (model={model}) | {quote.summary}",
                payload={"chat_url": self._chat_url, "model": model, "has_credentials": self.has_credentials(config)},
                error=quote.error,
            )
        if not self.has_credentials(config):
            return ApiExecutionResult(self.source_id, False, False, "chat_completions", "缺少 API Key", error=self.missing_credential_hint())
        key = str(config["api_key"]).strip()
        resp = client.post(
            self._chat_url,
            use_proxy=self.requires_proxy,
            auto_proxy_fallback=True,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json_body={"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": 32},
        )
        if not resp.ok:
            return ApiExecutionResult(self.source_id, False, False, "chat_completions", f"HTTP {resp.status_code}", error=resp.error or resp.text[:240])
        try:
            body = json.loads(resp.text)
            reply = (((body.get("choices") or [{}])[0]).get("message") or {}).get("content", "")
            return ApiExecutionResult(self.source_id, False, True, "chat_completions", clean_text(reply, max_len=160), payload=body)
        except Exception as exc:
            return ApiExecutionResult(self.source_id, False, False, "chat_completions", "JSON 解析失败", error=str(exc))


class OnlineSimAutoProvider(AutoApiProvider):
    """OnlineSim 全自动接码 API 驱动：getTariffs -> getBalance -> getNum。"""

    source_id = "onlinesim"
    display_name = "OnlineSim 接码 API"
    auth_fields = ("api_key",)
    requires_proxy = True

    def probe_quote(self, client: SupplyHttpClient, *, query: str = "") -> ApiQuoteResult:
        kw = (query or "google").strip().lower()
        resp = client.get(
            "https://onlinesim.io/api/getTariffs.php",
            params={"lang": "en", "country": "1"},
            use_proxy=True,
            timeout=20.0,
        )
        if not resp.ok:
            return ApiQuoteResult(self.source_id, False, f"HTTP {resp.status_code}", error=resp.error or str(resp.status_code))
        try:
            data = json.loads(resp.text)
        except Exception as exc:
            return ApiQuoteResult(self.source_id, False, "JSON 解析失败", error=str(exc))

        services = data.get("services") or {}
        if not isinstance(services, dict):
            return ApiQuoteResult(self.source_id, False, "返回缺少 services 字段", error="invalid_schema")

        matches: list[dict[str, Any]] = []
        for row in services.values():
            if not isinstance(row, dict):
                continue
            slug = str(row.get("slug") or "").strip().lower()
            name = str(row.get("service") or slug).strip()
            cnt = int(row.get("count") or 0)
            try:
                price_f = float(row.get("price"))
            except (TypeError, ValueError):
                continue
            if cnt <= 0 or price_f <= 0:
                continue
            if kw and kw not in slug and kw not in name.lower():
                continue
            matches.append({"slug": slug, "service": name, "cost_usd": price_f, "stock": cnt})
        matches.sort(key=lambda x: (x["cost_usd"], -x["stock"]))
        top = matches[:5]
        summary = (
            f"业务 [{kw}] 匹配 {len(matches)} 条有货通道，最低 ${top[0]['cost_usd']:g} USD ({top[0]['service']} · 库存 {top[0]['stock']})"
            if top
            else f"业务 [{kw}] 暂无在库通道"
        )
        return ApiQuoteResult(self.source_id, bool(top), summary, items=top)

    def check_balance(self, client: SupplyHttpClient, config: dict[str, Any]) -> ApiBalanceResult:
        if not self.has_credentials(config):
            return ApiBalanceResult(self.source_id, False, False, requirement=self.missing_credential_hint())
        key = str(config["api_key"]).strip()
        resp = client.get(
            "https://onlinesim.io/api/getBalance.php",
            params={"apikey": key},
            use_proxy=True,
        )
        if not resp.ok:
            return ApiBalanceResult(self.source_id, True, False, error=resp.error or f"HTTP {resp.status_code}")
        try:
            data = json.loads(resp.text)
        except Exception as exc:
            return ApiBalanceResult(self.source_id, True, False, error=str(exc))
        ok = str(data.get("response")) == "1" or data.get("balance") is not None
        bal = data.get("balance")
        return ApiBalanceResult(
            self.source_id,
            True,
            ok,
            balance_text=f"${bal} USD" if bal is not None else "",
            raw=data if isinstance(data, dict) else {},
            error="" if ok else str(data.get("response") or "balance_failed"),
        )

    def execute(
        self,
        client: SupplyHttpClient,
        config: dict[str, Any],
        *,
        target: str,
        quantity: int = 1,
        extra: Optional[dict[str, Any]] = None,
        dry_run: bool = True,
    ) -> ApiExecutionResult:
        parts = [p.strip().lower() for p in (target or "google:1").split(":") if p.strip()]
        service = parts[0] if parts else "google"
        country = parts[1] if len(parts) > 1 else "1"
        if dry_run:
            quote = self.probe_quote(client, query=service)
            return ApiExecutionResult(
                source_id=self.source_id,
                dry_run=True,
                ok=quote.ok,
                action="getNum_preview",
                summary=f"[DRY-RUN] 拟调用 GET https://onlinesim.io/api/getNum.php?service={service}&country={country}&number=1 | {quote.summary}",
                payload={"service": service, "country": country, "has_credentials": self.has_credentials(config), "quote": quote.items[:3]},
                error=quote.error,
            )
        if not self.has_credentials(config):
            return ApiExecutionResult(self.source_id, False, False, "getNum", "缺少 API Key", error=self.missing_credential_hint())
        resp = client.get(
            "https://onlinesim.io/api/getNum.php",
            params={"apikey": str(config["api_key"]).strip(), "service": service, "country": country, "number": "1"},
            use_proxy=True,
        )
        if not resp.ok:
            return ApiExecutionResult(self.source_id, False, False, "getNum", f"HTTP {resp.status_code}", error=resp.error or resp.text[:200])
        try:
            body = json.loads(resp.text)
        except Exception as exc:
            return ApiExecutionResult(self.source_id, False, False, "getNum", "返回非 JSON", error=str(exc))
        ok = str(body.get("response")) == "1" and bool(body.get("tzid"))
        return ApiExecutionResult(
            source_id=self.source_id,
            dry_run=False,
            ok=ok,
            action="getNum",
            summary=f"已下单 tzid={body.get('tzid')} number={body.get('number')}" if ok else str(body)[:160],
            payload=body if isinstance(body, dict) else {},
            error="" if ok else str(body.get("response") or "order_failed"),
        )


class SmsPvaAutoProvider(AutoApiProvider):
    """SMSPVA 全自动接码 API 驱动：priemnik.php (get_balance / get_number / get_sms)。"""

    source_id = "smspva"
    display_name = "SMSPVA 接码 API"
    auth_fields = ("apikey",)
    requires_proxy = True

    def probe_quote(self, client: SupplyHttpClient, *, query: str = "") -> ApiQuoteResult:
        kw = (query or "openai").strip().lower()
        resp = client.get("https://smspva.com/country/united-kingdom", use_proxy=True, timeout=20.0)
        if not resp.ok:
            return ApiQuoteResult(self.source_id, False, f"HTTP {resp.status_code}", error=resp.error or str(resp.status_code))
        prices = re.findall(r"\$\s*([0-9]+(?:\.[0-9]{1,3})?)", resp.text or "")
        sample_items = [{"country": "UK", "sample_price_usd": float(p)} for p in prices[:3]]
        summary = (
            f"SMSPVA 公开页可达 (HTTP 200)，抽样费率起价 ${prices[0]} USD；查询实时余量与购号需在上方配置 apikey（查询关键词：{kw}）"
            if prices
            else f"SMSPVA 公开页可达 (HTTP 200)；实时余额与接码通道查询需配置 apikey（关键词：{kw}）"
        )
        return ApiQuoteResult(self.source_id, True, summary, items=sample_items)

    def check_balance(self, client: SupplyHttpClient, config: dict[str, Any]) -> ApiBalanceResult:
        if not self.has_credentials(config):
            return ApiBalanceResult(self.source_id, False, False, requirement=self.missing_credential_hint())
        resp = client.get(
            "https://smspva.com/priemnik.php",
            params={"metod": "get_balance", "apikey": str(config["apikey"]).strip()},
            use_proxy=True,
        )
        if not resp.ok:
            return ApiBalanceResult(self.source_id, True, False, error=resp.error or f"HTTP {resp.status_code}")
        try:
            data = json.loads(resp.text)
        except Exception as exc:
            return ApiBalanceResult(self.source_id, True, False, error=str(exc))
        ok = str(data.get("response")) == "1"
        bal = data.get("balance")
        return ApiBalanceResult(
            self.source_id,
            True,
            ok,
            balance_text=f"${bal} USD" if bal is not None else "",
            raw=data if isinstance(data, dict) else {},
            error="" if ok else str(data.get("error") or data.get("response") or "balance_failed"),
        )

    def execute(
        self,
        client: SupplyHttpClient,
        config: dict[str, Any],
        *,
        target: str,
        quantity: int = 1,
        extra: Optional[dict[str, Any]] = None,
        dry_run: bool = True,
    ) -> ApiExecutionResult:
        parts = [p.strip() for p in (target or "opt29:US").split(":") if p.strip()]
        service = parts[0] if parts else "opt29"
        country = (parts[1] if len(parts) > 1 else "US").upper()
        if dry_run:
            quote = self.probe_quote(client, query=service)
            return ApiExecutionResult(
                source_id=self.source_id,
                dry_run=True,
                ok=quote.ok,
                action="get_number_preview",
                summary=f"[DRY-RUN] 拟调用 GET https://smspva.com/priemnik.php?metod=get_number&country={country}&service={service} | {quote.summary}",
                payload={"service": service, "country": country, "has_credentials": self.has_credentials(config)},
                error=quote.error,
            )
        if not self.has_credentials(config):
            return ApiExecutionResult(self.source_id, False, False, "get_number", "缺少 apikey", error=self.missing_credential_hint())
        resp = client.get(
            "https://smspva.com/priemnik.php",
            params={"metod": "get_number", "country": country, "service": service, "apikey": str(config["apikey"]).strip()},
            use_proxy=True,
        )
        if not resp.ok:
            return ApiExecutionResult(self.source_id, False, False, "get_number", f"HTTP {resp.status_code}", error=resp.error or resp.text[:200])
        try:
            body = json.loads(resp.text)
        except Exception as exc:
            return ApiExecutionResult(self.source_id, False, False, "get_number", "返回非 JSON", error=str(exc))
        ok = str(body.get("response")) == "1" and bool(body.get("id"))
        return ApiExecutionResult(
            source_id=self.source_id,
            dry_run=False,
            ok=ok,
            action="get_number",
            summary=f"已购号 id={body.get('id')} number={body.get('number')}" if ok else str(body)[:160],
            payload=body if isinstance(body, dict) else {},
            error="" if ok else str(body.get("error") or body.get("response") or "order_failed"),
        )


class GoGetSslAutoProvider(AutoApiProvider):
    """GoGetSSL 证书批发 RESTful API 驱动：/api/auth -> /api/account/details -> /api/orders/add_ssl_order。"""

    source_id = "gogetssl"
    display_name = "GoGetSSL 证书批发 API"
    auth_fields = ("user", "pass")
    requires_proxy = True

    def probe_quote(self, client: SupplyHttpClient, *, query: str = "") -> ApiQuoteResult:
        resp = client.get("https://www.gogetssl.com/dv-ssl/", use_proxy=True, timeout=20.0)
        if not resp.ok:
            return ApiQuoteResult(self.source_id, False, f"HTTP {resp.status_code}", error=resp.error or str(resp.status_code))
        prices = sorted({float(p) for p in re.findall(r"\$\s*([0-9]+(?:\.[0-9]{1,2})?)", resp.text or "") if float(p) > 0})
        items = [{"category": "dv-ssl", "price_usd": p} for p in prices[:5]]
        summary = (
            f"DV SSL 公开目录可达 (HTTP 200)，抽样价格 {', '.join(f'${p:g}' for p in prices[:4])}"
            if prices
            else "GoGetSSL 证书接口页可达 (HTTP 200)"
        )
        return ApiQuoteResult(self.source_id, True, summary, items=items)

    def _authenticate(self, client: SupplyHttpClient, config: dict[str, Any]) -> tuple[str, str]:
        resp = client.post(
            "https://my.gogetssl.com/api/auth",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            data=urlencode({"user": str(config["user"]).strip(), "pass": str(config["pass"]).strip()}),
            use_proxy=True,
        )
        if not resp.ok:
            return ("", resp.error or f"HTTP {resp.status_code}")
        try:
            body = json.loads(resp.text)
        except Exception as exc:
            return ("", str(exc))
        key = str(body.get("key") or "").strip()
        if not key:
            return ("", str(body.get("description") or body.get("message") or "auth_failed"))
        return (key, "")

    def check_balance(self, client: SupplyHttpClient, config: dict[str, Any]) -> ApiBalanceResult:
        if not self.has_credentials(config):
            return ApiBalanceResult(self.source_id, False, False, requirement=self.missing_credential_hint())
        auth_key, err = self._authenticate(client, config)
        if not auth_key:
            return ApiBalanceResult(self.source_id, True, False, error=err)
        resp = client.post(
            "https://my.gogetssl.com/api/account/details",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            data=urlencode({"auth_key": auth_key}),
            use_proxy=True,
        )
        if not resp.ok:
            return ApiBalanceResult(self.source_id, True, False, error=resp.error or f"HTTP {resp.status_code}")
        try:
            data = json.loads(resp.text)
        except Exception as exc:
            return ApiBalanceResult(self.source_id, True, False, error=str(exc))
        bal = data.get("balance")
        cur = str(data.get("currency") or "USD").upper()
        bal_txt = f"{bal} {cur}" if bal is not None else "Auth 成功（已获取 auth_key）"
        return ApiBalanceResult(self.source_id, True, True, balance_text=bal_txt, raw=data if isinstance(data, dict) else {})

    def execute(
        self,
        client: SupplyHttpClient,
        config: dict[str, Any],
        *,
        target: str,
        quantity: int = 1,
        extra: Optional[dict[str, Any]] = None,
        dry_run: bool = True,
    ) -> ApiExecutionResult:
        product_id = (target or "45").strip()
        if dry_run:
            quote = self.probe_quote(client)
            return ApiExecutionResult(
                source_id=self.source_id,
                dry_run=True,
                ok=quote.ok,
                action="add_ssl_order_preview",
                summary=f"[DRY-RUN] 拟调用 POST https://my.gogetssl.com/api/orders/add_ssl_order (product_id={product_id}，实单需传 csr/dcv_method/approver_email) | {quote.summary}",
                payload={
                    "product_id": product_id,
                    "required_fields": ["csr", "dcv_method", "approver_email", "period"],
                    "has_credentials": self.has_credentials(config),
                },
                error=quote.error,
            )
        if not self.has_credentials(config):
            return ApiExecutionResult(self.source_id, False, False, "add_ssl_order", "缺少 API 账号密码", error=self.missing_credential_hint())
        ext = extra or {}
        if not all(str(ext.get(f) or "").strip() for f in ("csr", "dcv_method", "approver_email")):
            return ApiExecutionResult(
                self.source_id,
                False,
                False,
                "add_ssl_order",
                "缺少签名参数",
                error="SSL 真实签发必须提供 csr / dcv_method / approver_email，已安全拦截防误扣费",
            )
        auth_key, err = self._authenticate(client, config)
        if not auth_key:
            return ApiExecutionResult(self.source_id, False, False, "add_ssl_order", "认证失败", error=err)
        form = {
            "auth_key": auth_key,
            "product_id": product_id,
            "period": str(ext.get("period") or "12"),
            "csr": str(ext["csr"]).strip(),
            "dcv_method": str(ext["dcv_method"]).strip(),
            "approver_email": str(ext["approver_email"]).strip(),
        }
        resp = client.post(
            "https://my.gogetssl.com/api/orders/add_ssl_order",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            data=urlencode(form),
            use_proxy=True,
        )
        if not resp.ok:
            return ApiExecutionResult(self.source_id, False, False, "add_ssl_order", f"HTTP {resp.status_code}", error=resp.error or resp.text[:200])
        try:
            body = json.loads(resp.text)
        except Exception as exc:
            return ApiExecutionResult(self.source_id, False, False, "add_ssl_order", "返回非 JSON", error=str(exc))
        ok = bool(body.get("order_id") or body.get("success"))
        return ApiExecutionResult(
            source_id=self.source_id,
            dry_run=False,
            ok=ok,
            action="add_ssl_order",
            summary=f"SSL 订单号={body.get('order_id')}" if ok else str(body)[:160],
            payload=body if isinstance(body, dict) else {},
            error="" if ok else str(body.get("description") or body.get("message") or "order_failed"),
        )


class ProxySellerAutoProvider(AutoApiProvider):
    """Proxy-Seller 代理 IP 自动采购 API 驱动：balance/get -> order/calc -> order/make。"""

    source_id = "proxy_seller"
    display_name = "Proxy-Seller 代理 IP API"
    auth_fields = ("api_key",)
    requires_proxy = True

    def probe_quote(self, client: SupplyHttpClient, *, query: str = "") -> ApiQuoteResult:
        resp = client.get("https://proxy-seller.com/ipv4/", use_proxy=True, timeout=20.0)
        if not resp.ok:
            return ApiQuoteResult(self.source_id, False, f"HTTP {resp.status_code}", error=resp.error or str(resp.status_code))
        prices = sorted({float(p) for p in re.findall(r"\$\s*([0-9]+(?:\.[0-9]{1,2})?)", resp.text or "") if 0 < float(p) < 500})
        items = [{"type": "ipv4", "price_usd": p} for p in prices[:4]]
        summary = (
            f"Proxy-Seller IPv4 公开页可达 (HTTP 200)，抽样起价 ${prices[0]:g} USD；详细算价调用 POST /order/calc"
            if prices
            else "Proxy-Seller API 站点可达 (HTTP 200)"
        )
        return ApiQuoteResult(self.source_id, True, summary, items=items)

    def check_balance(self, client: SupplyHttpClient, config: dict[str, Any]) -> ApiBalanceResult:
        if not self.has_credentials(config):
            return ApiBalanceResult(self.source_id, False, False, requirement=self.missing_credential_hint())
        key = str(config["api_key"]).strip()
        resp = client.get(f"https://proxy-seller.com/personal/api/v1/{key}/balance/get", use_proxy=True)
        if not resp.ok:
            return ApiBalanceResult(self.source_id, True, False, error=resp.error or f"HTTP {resp.status_code}")
        try:
            data = json.loads(resp.text)
        except Exception as exc:
            return ApiBalanceResult(self.source_id, True, False, error=str(exc))
        ok = data.get("status") == "success"
        summ = (data.get("data") or {}).get("summ") if isinstance(data.get("data"), dict) else None
        errs = data.get("errors") or []
        return ApiBalanceResult(
            self.source_id,
            True,
            ok,
            balance_text=f"${summ} USD" if summ is not None else "",
            raw=data if isinstance(data, dict) else {},
            error="" if ok else str(errs[:1] or data.get("status") or "balance_failed"),
        )

    def execute(
        self,
        client: SupplyHttpClient,
        config: dict[str, Any],
        *,
        target: str,
        quantity: int = 1,
        extra: Optional[dict[str, Any]] = None,
        dry_run: bool = True,
    ) -> ApiExecutionResult:
        proxy_type = (target or "ipv4").strip()
        qty = max(1, int(quantity))
        if dry_run:
            quote = self.probe_quote(client, query=proxy_type)
            return ApiExecutionResult(
                source_id=self.source_id,
                dry_run=True,
                ok=quote.ok,
                action="order_make_preview",
                summary=f"[DRY-RUN] 拟调用 POST https://proxy-seller.com/personal/api/v1/<api_key>/order/make (type={proxy_type}, qty={qty}，实单需传 countryId/periodId) | {quote.summary}",
                payload={
                    "proxy_type": proxy_type,
                    "quantity": qty,
                    "required_fields": ["countryId", "periodId"],
                    "has_credentials": self.has_credentials(config),
                },
                error=quote.error,
            )
        if not self.has_credentials(config):
            return ApiExecutionResult(self.source_id, False, False, "order_make", "缺少 API Key", error=self.missing_credential_hint())
        ext = extra or {}
        if not ext.get("countryId") or not ext.get("periodId"):
            return ApiExecutionResult(
                self.source_id,
                False,
                False,
                "order_make",
                "缺少下单国家或时长编号",
                error="真实下单必须提供 countryId 与 periodId，已安全拦截防误扣费",
            )
        key = str(config["api_key"]).strip()
        resp = client.post(
            f"https://proxy-seller.com/personal/api/v1/{key}/order/make",
            use_proxy=True,
            headers={"Content-Type": "application/json"},
            json_body={"countryId": ext["countryId"], "periodId": ext["periodId"], "quantity": qty, "paymentId": ext.get("paymentId", 1)},
        )
        if not resp.ok:
            return ApiExecutionResult(self.source_id, False, False, "order_make", f"HTTP {resp.status_code}", error=resp.error or resp.text[:200])
        try:
            body = json.loads(resp.text)
        except Exception as exc:
            return ApiExecutionResult(self.source_id, False, False, "order_make", "返回非 JSON", error=str(exc))
        ok = body.get("status") == "success"
        return ApiExecutionResult(
            source_id=self.source_id,
            dry_run=False,
            ok=ok,
            action="order_make",
            summary=f"代理下单成功: {(body.get('data') or {})}" if ok else str(body)[:160],
            payload=body if isinstance(body, dict) else {},
            error="" if ok else str(body.get("errors") or body.get("status") or "order_failed"),
        )


ACTIVE_AUTO_API_IDS: tuple[str, ...] = (
    "fivesim",
    "grizzlysms",
    "onlinesim",
    "smspva",
    "gogetssl",
    "proxy_seller",
)

# 10 个“一次配置全站推广码、零人工下单”CPS 直跳渠道操作手册（按冷启动最快出单排序）
CPS_CHANNEL_GUIDES: list[dict[str, Any]] = [
    {
        "source_id": "nf_video",
        "display_name": "银河录像局 (nf.video)",
        "category_hint": "AI 合租 / 海外流媒体拼车",
        "compliance_zone": "isolated_grey",
        "commission": "5% ~ 20%",
        "payout": "支付宝 / 微信提现",
        "threshold": "0 门槛，手机号/微信注册秒出码",
        "default_param": "aff",
        "sample_value_hint": "例如 12345",
        "signup_url": "https://nf.video",
        "setup_tip": "登录后进入「推广返佣/分销中心」复制链接里的 aff= 或 code= 参数填入即可。",
        "recommended": True,
    },
    {
        "source_id": "goingbus",
        "display_name": "环球巴士 (goingbus.com)",
        "category_hint": "海外流媒体 / ChatGPT / Midjourney 合租",
        "compliance_zone": "isolated_grey",
        "commission": "5% ~ 20%",
        "payout": "支付宝 / 微信提现",
        "threshold": "0 门槛，个人注册秒开",
        "default_param": "aff",
        "sample_value_hint": "例如 gb888",
        "signup_url": "https://cn.goingbus.com",
        "setup_tip": "在官网底部或个人中心打开「推广大使」查看专属 URL 查询参数并填入。",
        "recommended": True,
    },
    {
        "source_id": "bandwagonhost",
        "display_name": "搬瓦工 BandwagonHost",
        "category_hint": "高稳定性海外 CN2 VPS 服务器",
        "compliance_zone": "compliant",
        "commission": "22% 循环续费分润",
        "payout": "PayPal（$0.01 起提）",
        "threshold": "0 门槛，免网站免审核直开",
        "default_param": "aff",
        "sample_value_hint": "例如 71234",
        "signup_url": "https://bwh81.net/affiliates.php",
        "setup_tip": "注册登录客户区点 Affiliates 一键激活，链接中 aff= 后的数字即为推广码。",
        "recommended": True,
    },
    {
        "source_id": "stacksocial",
        "display_name": "StackSocial (stacksocial.com)",
        "category_hint": "正版软件 / VPN / 终身买断包",
        "compliance_zone": "compliant",
        "commission": "10% ~ 20%",
        "payout": "PayPal / 银行卡（走 Impact）",
        "threshold": "需个人社媒/导航站进 Impact 审核",
        "default_param": "aid",
        "sample_value_hint": "Impact / Partner 追踪参数",
        "signup_url": "https://www.stacksocial.com/affiliates",
        "setup_tip": "通过 Impact 申请 StackSocial 项目，取得全站链接附加查询参数并填入。",
        "recommended": False,
    },
    {
        "source_id": "dealmirror",
        "display_name": "DealMirror (dealmirror.com)",
        "category_hint": "海外 AI & SaaS 终身买断特惠",
        "compliance_zone": "compliant",
        "commission": "20% ~ 35%",
        "payout": "PayPal / Stripe",
        "threshold": "官网直接注册 Affiliates 账号",
        "default_param": "ref",
        "sample_value_hint": "例如 yourname",
        "signup_url": "https://dealmirror.com/affiliate-area/",
        "setup_tip": "在官网 Affiliate Area 生成 ref= 参数（也可按需换为实际生成参数名）。",
        "recommended": False,
    },
    {
        "source_id": "codecanyon",
        "display_name": "CodeCanyon (Envato)",
        "category_hint": "商业 PHP/JS 源码与 SaaS 脚本",
        "compliance_zone": "compliant",
        "commission": "30% 首单高客单佣金",
        "payout": "PayPal / Payoneer（走 Impact）",
        "threshold": "通过 Impact 申请 Envato Market 联盟",
        "default_param": "irgwc",
        "sample_value_hint": "Envato Impact 追踪值",
        "signup_url": "https://www.envato.com/affiliates/",
        "setup_tip": "Envato Market 统一在 Impact 发链；如用自建跳转中间页也可在此配对应参数。",
        "recommended": False,
    },
    {
        "source_id": "themeforest",
        "display_name": "ThemeForest (Envato)",
        "category_hint": "WordPress 主题与商业建站模板",
        "compliance_zone": "compliant",
        "commission": "30% 首单高客单佣金",
        "payout": "PayPal / Payoneer（走 Impact）",
        "threshold": "与 CodeCanyon 同属 Envato 账号",
        "default_param": "irgwc",
        "sample_value_hint": "Envato Impact 追踪值",
        "signup_url": "https://www.envato.com/affiliates/",
        "setup_tip": "共用 Envato Affiliates 资格，与 CodeCanyon 一次申请同步使用。",
        "recommended": False,
    },
    {
        "source_id": "decodo",
        "display_name": "Decodo (原 Smartproxy)",
        "category_hint": "高质量住宅/静态代理 IP",
        "compliance_zone": "compliant",
        "commission": "最高 50% 循环分润",
        "payout": "PayPal / Wire（走 Impact/PartnerStack）",
        "threshold": "官网 Affiliates 页直接申请",
        "default_param": "ref",
        "sample_value_hint": "你的推广 ID",
        "signup_url": "https://decodo.com/affiliate-program",
        "setup_tip": "获批后把专属推广参数键名与值填入此处，所有报价详情外跳自动归因。",
        "recommended": False,
    },
    {
        "source_id": "eneba",
        "display_name": "Eneba (eneba.com)",
        "category_hint": "全球礼品卡与游戏/订阅 Key",
        "compliance_zone": "compliant",
        "commission": "最高 5% ~ 10%",
        "payout": "PayPal / Wise / 银行转账",
        "threshold": "个人站长可直接在官网注册 Affiliate",
        "default_param": "af_id",
        "sample_value_hint": "例如 myshop",
        "signup_url": "https://www.eneba.com/affiliate",
        "setup_tip": "登录 Eneba Affiliate 后台获取 ?af_id= 参数，即可全站所有礼品卡外跳自动返佣。",
        "recommended": False,
    },
    {
        "source_id": "plati_market",
        "display_name": "Plati.market (Digiseller)",
        "category_hint": "俄区超低价软件 Key / AI 订阅",
        "compliance_zone": "isolated_grey",
        "commission": "卖家自设 5% ~ 50% 分成",
        "payout": "WebMoney / USDT / 卡钱包",
        "threshold": "个人注册 Digiseller Partner 秒得 ai 参数",
        "default_param": "ai",
        "sample_value_hint": "例如 1122334",
        "signup_url": "https://plati.market/asp/affiliate.asp",
        "setup_tip": "注册 Digiseller 推广号获得数字 Partner ID，填入 ai=<ID> 后自动拼入全站 /itm/ 链接。",
        "recommended": False,
    },
    {
        "source_id": "wmcentre",
        "display_name": "WMCentre (Digiseller)",
        "category_hint": "东欧/俄区软件 Key、AI 与数字商品",
        "compliance_zone": "isolated_grey",
        "commission": "卖家自设 5% ~ 50% 分成",
        "payout": "WebMoney / USDT / 卡钱包",
        "threshold": "与 Plati 共用 Digiseller Partner ID",
        "default_param": "ai",
        "sample_value_hint": "例如 1122334",
        "signup_url": "https://wmcentre.net/en/",
        "setup_tip": "隶属同一 Digiseller 体系，填入与 Plati 相同的 ai 参数即可自动分润。",
        "recommended": False,
    },
    {
        "source_id": "ggsel",
        "display_name": "GGsel (Digiseller)",
        "category_hint": "俄区/全球游戏与 AI 自动发卡大市",
        "compliance_zone": "isolated_grey",
        "commission": "10% ~ 12%+ 推广分润",
        "payout": "USDT / 卡钱包",
        "threshold": "个人站长免审开 GGsel / Digiseller 推广号",
        "default_param": "ai",
        "sample_value_hint": "例如 1122334",
        "signup_url": "https://ggsel.net/en/",
        "setup_tip": "支持 Digiseller 全站 ?ai= 或 ?partner-id= 追踪参数，也可调 Digiseller 分销 API。",
        "recommended": False,
    },
    {
        "source_id": "mobimatter",
        "display_name": "MobiMatter eSIM",
        "category_hint": "全球超低价旅游 eSIM（兼 Partner API）",
        "compliance_zone": "compliant",
        "commission": "约 10% CPS（另有 Reseller API）",
        "payout": "PayPal / 银行结算",
        "threshold": "官网注册 Affiliate（或充值 $250 开 API）",
        "default_param": "ref",
        "sample_value_hint": "你的 Affiliate 推荐码",
        "signup_url": "https://mobimatter.com/affiliates",
        "setup_tip": "轻量推荐先走官网 Affiliate 参数；单量起量后可申官方 REST Partner API。",
        "recommended": False,
    },
    {
        "source_id": "driffle",
        "display_name": "Driffle (driffle.com)",
        "category_hint": "全球礼品卡 / 游戏与订阅激活码",
        "compliance_zone": "compliant",
        "commission": "1% ~ 5%",
        "payout": "CJ Affiliate / MyLead 结算",
        "threshold": "通过 CJ / MyLead 申请推广",
        "default_param": "ref",
        "sample_value_hint": "联盟追踪参数",
        "signup_url": "https://driffle.com",
        "setup_tip": "经由 CJ / MyLead 获批后填入全站跳转参数即可。",
        "recommended": False,
    },
    {
        "source_id": "k4g",
        "display_name": "K4G (k4g.com)",
        "category_hint": "低价正版软件 Key 与游戏激活码",
        "compliance_zone": "compliant",
        "commission": "1.5% ~ 6% 分级佣金",
        "payout": "PayPal / Wise（站内 Affiliate）",
        "threshold": "官网直接开通 Affiliate Partner",
        "default_param": "r",
        "sample_value_hint": "你的 K4G 推广码",
        "signup_url": "https://k4g.com/affiliates",
        "setup_tip": "登录 K4G 联盟后台取得推广参数（r= 或官方当前参数名）填入即可。",
        "recommended": False,
    },
    {
        "source_id": "g2g",
        "display_name": "G2G (g2g.com)",
        "category_hint": "全球大型 AI 账号 / 订阅 / 礼品卡集市",
        "compliance_zone": "isolated_grey",
        "commission": "约 20% 平台手续费分成",
        "payout": "平台可提现余额（需 eKYC）",
        "threshold": "个人完成 eKYC 后后台一键生成 reflink",
        "default_param": "reflink",
        "sample_value_hint": "你的 G2G reflink 参数",
        "signup_url": "https://www.g2g.com/affiliate",
        "setup_tip": "完成 eKYC 后进 Affiliate Dashboard 取回你的推广参数键名与值填入。",
        "recommended": False,
    },
    {
        "source_id": "accsmarket",
        "display_name": "AccsMarket (accsmarket.com)",
        "category_hint": "海外社媒 / 邮箱 / AI 批量账号市场",
        "compliance_zone": "isolated_grey",
        "commission": "官网推荐返佣计划",
        "payout": "平台账户 / Crypto",
        "threshold": "注册账户即领专属 Referral 参数",
        "default_param": "partner",
        "sample_value_hint": "你的 partner ID",
        "signup_url": "https://accsmarket.com",
        "setup_tip": "个人中心获取推广链接中的推荐参数填入，即支持全站跳转归因。",
        "recommended": False,
    },
    {
        "source_id": "webshare",
        "display_name": "Webshare Proxy",
        "category_hint": "低价稳定海外静态/共享代理 IP",
        "compliance_zone": "compliant",
        "commission": "首月 50% + 10% 循环周结",
        "payout": "PayPal / 银行卡（提现需 ID KYC）",
        "threshold": "官网注册即可开通",
        "default_param": "referral_code",
        "sample_value_hint": "你的 referral_code",
        "signup_url": "https://www.webshare.io/affiliate",
        "setup_tip": "个人中心 Referral 页复制推广链接里的参数键值对填入即可。",
        "recommended": False,
    },
]

# 6 个个人可编程全自动 API 源配置向导
API_CHANNEL_GUIDES: list[dict[str, Any]] = [
    {
        "source_id": "fivesim",
        "display_name": "5sim 接码 API",
        "category_hint": "全球短信接码（2,500+ 国家业务）",
        "compliance_zone": "isolated_grey",
        "auth_fields": ["api_key"],
        "field_labels": {"api_key": "Protocol Bearer API Key"},
        "default_query": "openai",
        "default_target": "openai:georgia",
        "signup_url": "https://5sim.net",
        "setup_tip": "登录 5sim -> Settings / Profile 生成 API protocol key。",
    },
    {
        "source_id": "grizzlysms",
        "display_name": "GrizzlySMS 接码 API",
        "category_hint": "全球高性价比接码（2,000+ 通道）",
        "compliance_zone": "isolated_grey",
        "auth_fields": ["api_key"],
        "field_labels": {"api_key": "API Key"},
        "default_query": "oi",
        "default_target": "oi:16",
        "signup_url": "https://grizzlysms.com",
        "setup_tip": "个人中心右上角点 Profile / API 复制 api_key。",
    },
    {
        "source_id": "onlinesim",
        "display_name": "OnlineSim 接码 API",
        "category_hint": "老牌接码与长租号码（120+ 业务）",
        "compliance_zone": "isolated_grey",
        "auth_fields": ["api_key"],
        "field_labels": {"api_key": "OnlineSim API Key"},
        "default_query": "google",
        "default_target": "google:1",
        "signup_url": "https://onlinesim.io",
        "setup_tip": "注册后在 Profile 复制 API key（调用 getBalance.php / getNum.php）。",
    },
    {
        "source_id": "smspva",
        "display_name": "SMSPVA 接码 API",
        "category_hint": "多国实卡/虚拟接码（69+ 通道）",
        "compliance_zone": "isolated_grey",
        "auth_fields": ["apikey"],
        "field_labels": {"apikey": "SMSPVA APIKey"},
        "default_query": "openai",
        "default_target": "opt29:US",
        "signup_url": "https://smspva.com",
        "setup_tip": "登录后在 Profile -> API Key 复制（支持 priemnik.php 查余与购号）。",
    },
    {
        "source_id": "gogetssl",
        "display_name": "GoGetSSL 证书批发 API",
        "category_hint": "全自动 SSL 证书批量签发（56 款）",
        "compliance_zone": "compliant",
        "auth_fields": ["user", "pass"],
        "field_labels": {"user": "登录邮箱 (user)", "pass": "API 专用密码 (pass)"},
        "default_query": "dv",
        "default_target": "45",
        "signup_url": "https://www.gogetssl.com",
        "setup_tip": "客户区 Reseller Modules -> API settings 生成独立 API 密码填入。",
    },
    {
        "source_id": "proxy_seller",
        "display_name": "Proxy-Seller 代理 IP API",
        "category_hint": "IPv4 / IPv6 / ISP / 移动代理自动下单",
        "compliance_zone": "compliant",
        "auth_fields": ["api_key"],
        "field_labels": {"api_key": "Personal API Key"},
        "default_query": "ipv4",
        "default_target": "ipv4",
        "signup_url": "https://proxy-seller.com",
        "setup_tip": "个人控制台 API 设置生成密钥，即支持余额查询、算价与自动开单。",
    },
]


AUTO_PROVIDER_FACTORIES: dict[str, Any] = {
    "fivesim": FiveSimAutoProvider,
    "grizzlysms": GrizzlySmsAutoProvider,
    "onlinesim": OnlineSimAutoProvider,
    "smspva": SmsPvaAutoProvider,
    "gogetssl": GoGetSslAutoProvider,
    "proxy_seller": ProxySellerAutoProvider,
    "zhanghaoya": ZhangHaoYaAutoProvider,
    "openrouter": lambda: OpenAiCompatAutoProvider(
        source_id="openrouter",
        display_name="OpenRouter 模型路由 API",
        quote_url="https://openrouter.ai/api/v1/models",
        chat_url="https://openrouter.ai/api/v1/chat/completions",
        balance_url="https://openrouter.ai/api/v1/key",
        requires_proxy=True,
    ),
    "happyapi": lambda: OpenAiCompatAutoProvider(
        source_id="happyapi",
        display_name="HappyAPI 中转推理 API",
        quote_url="https://happyapi.org/api/pricing",
        chat_url="https://happyapi.org/v1/chat/completions",
        requires_proxy=False,
    ),
}


def get_auto_provider(source_id: str) -> Optional[AutoApiProvider]:
    factory = AUTO_PROVIDER_FACTORIES.get((source_id or "").strip().lower())
    return factory() if factory else None


def check_all_auto_providers(
    registry: AdapterRegistry,
    client: SupplyHttpClient,
    *,
    queries: Optional[dict[str, str]] = None,
    source_ids: Optional[tuple[str, ...]] = None,
) -> list[dict[str, Any]]:
    """逐一检查启用中的全自动 API 通道实时询价与凭证就绪状态。"""
    q_map = queries or {
        "fivesim": "openai",
        "grizzlysms": "oi",
        "onlinesim": "google",
        "smspva": "openai",
        "gogetssl": "dv",
        "proxy_seller": "ipv4",
    }
    target_ids = source_ids or ACTIVE_AUTO_API_IDS
    rows: list[dict[str, Any]] = []
    for sid in target_ids:
        provider = get_auto_provider(sid)
        adapter = registry.get(sid)
        assert provider is not None
        cfg = registry.source_config(adapter) if adapter is not None else {}
        quote = provider.probe_quote(client, query=q_map.get(sid, ""))
        bal = provider.check_balance(client, cfg)
        rows.append(
            {
                "source_id": sid,
                "display_name": provider.display_name,
                "quote_ok": quote.ok,
                "quote_summary": quote.summary,
                "quote_sample": quote.items[:2],
                "configured": bal.configured,
                "auth_ok": bal.ok,
                "balance_text": bal.balance_text,
                "requirement": bal.requirement,
                "error": quote.error or bal.error,
            }
        )
    return rows


# ==============================================================================
# 统一向下“信息交付契约”：不管后端是 API 实时采买、预囤卡密池还是人工备选导流，对外完全同口
# ==============================================================================


@dataclass(frozen=True)
class DeliveryRequest:
    """统一的下单交付请求（屏蔽上游差异）。"""

    slug: str
    order_id: str = ""
    quantity: int = 1
    buyer_input: str = ""


@dataclass(frozen=True)
class DeliveryResult:
    """统一的交付输出契约：不论是 API 实时买到的还是卡密池里取出的，下游收到格式完全一致。"""

    ok: bool
    mode: str
    delivered_items: list[str] = field(default_factory=list)
    remaining_stock: Optional[int] = None
    low_stock_alert: bool = False
    source_used: str = ""
    dry_run: bool = True
    error: str = ""


class DeliveryProvider(ABC):
    """所有履约方式（API实时 / 平台卡密库 / 人工兜底）的统一抽象接口。"""

    @abstractmethod
    def available_stock(self) -> Optional[int]:
        """返回当前可交付余量（无固定库存上限的实时接口返回 None）。"""

    @abstractmethod
    def deliver(self, req: DeliveryRequest, *, dry_run: bool = True) -> DeliveryResult:
        """向买家交付对应商品信息；dry_run=True 时只检活预览不扣费不消库存。"""


class ApiRealtimeDeliveryProvider(DeliveryProvider):
    """全自动 API 实时履约：收到请求 -> 实时调用上游 API 下单并把结果包装为 DeliveryResult。"""

    def __init__(
        self,
        *,
        provider: AutoApiProvider,
        target: str,
        config: dict[str, Any],
        client: Optional[Any] = None,
    ) -> None:
        self._provider = provider
        self._target = target
        self._config = dict(config or {})
        self._client = client

    def available_stock(self) -> Optional[int]:
        return None

    def deliver(self, req: DeliveryRequest, *, dry_run: bool = True) -> DeliveryResult:
        owned_client = self._client is None
        active_client = self._client or SupplyHttpClient(timeout=20.0)
        try:
            res = self._provider.execute(
                active_client,
                self._config,
                target=self._target,
                quantity=max(1, int(req.quantity)),
                extra={"prompt": req.buyer_input} if req.buyer_input else None,
                dry_run=dry_run,
            )
            payload_val = res.payload.get("raw") or res.summary
            return DeliveryResult(
                ok=res.ok,
                mode="api_realtime",
                delivered_items=[str(payload_val)] if res.ok and payload_val else [],
                remaining_stock=None,
                source_used=self._provider.source_id,
                dry_run=res.dry_run,
                error=res.error,
            )
        finally:
            if owned_client:
                active_client.close()


class CardPoolDeliveryProvider(DeliveryProvider):
    """预囤卡密库履约（对应链动小铺卡密库 / 本地卡密池）：幂等弹出未用卡密并触发低库存预警。"""

    def __init__(
        self,
        *,
        slug: str,
        cards: Optional[list[str]] = None,
        low_stock_threshold: int = 5,
    ) -> None:
        self._slug = slug
        self._pool: list[str] = [str(c).strip() for c in (cards or []) if str(c).strip()]
        self._consumed_by_order: dict[str, list[str]] = {}
        self._low_threshold = max(0, int(low_stock_threshold))

    def available_stock(self) -> Optional[int]:
        return len(self._pool)

    def deliver(self, req: DeliveryRequest, *, dry_run: bool = True) -> DeliveryResult:
        qty = max(1, int(req.quantity))
        if req.order_id and req.order_id in self._consumed_by_order:
            prev = list(self._consumed_by_order[req.order_id])
            rem = len(self._pool)
            return DeliveryResult(
                ok=True,
                mode="card_pool",
                delivered_items=prev,
                remaining_stock=rem,
                low_stock_alert=rem <= self._low_threshold,
                source_used=f"card_pool:{self._slug}",
                dry_run=dry_run,
            )

        rem_now = len(self._pool)
        if rem_now < qty:
            return DeliveryResult(
                ok=False,
                mode="card_pool",
                remaining_stock=rem_now,
                low_stock_alert=True,
                source_used=f"card_pool:{self._slug}",
                dry_run=dry_run,
                error=f"卡密库存不足（需要 {qty} 条，剩余 {rem_now} 条）",
            )

        if dry_run:
            return DeliveryResult(
                ok=True,
                mode="card_pool",
                delivered_items=[f"[DRY-RUN] 拟从卡密池弹出 {qty} 条（当前余量 {rem_now}）"],
                remaining_stock=rem_now,
                low_stock_alert=rem_now <= self._low_threshold,
                source_used=f"card_pool:{self._slug}",
                dry_run=True,
            )

        popped = self._pool[:qty]
        del self._pool[:qty]
        if req.order_id:
            self._consumed_by_order[req.order_id] = list(popped)
        rem_after = len(self._pool)
        return DeliveryResult(
            ok=True,
            mode="card_pool",
            delivered_items=popped,
            remaining_stock=rem_after,
            low_stock_alert=rem_after <= self._low_threshold,
            source_used=f"card_pool:{self._slug}",
            dry_run=False,
        )


class ManualGuideDeliveryProvider(DeliveryProvider):
    """人工备选兜底履约：返回当前最低价有货上游列表供操作人快速下单。"""

    def __init__(self, *, candidates: list[dict[str, Any]]) -> None:
        self._candidates = [c for c in candidates if c.get("available", True)]

    def available_stock(self) -> Optional[int]:
        return len(self._candidates)

    def deliver(self, req: DeliveryRequest, *, dry_run: bool = True) -> DeliveryResult:
        if not self._candidates:
            return DeliveryResult(
                ok=False,
                mode="manual_guide",
                remaining_stock=0,
                low_stock_alert=True,
                dry_run=dry_run,
                error="当前无有货上游通道可人工采购",
            )
        lines = [
            f"#{idx} [{c.get('key')}] {c.get('currency', '')} {c.get('price')} -> {c.get('url', '')}"
            for idx, c in enumerate(self._candidates[:3], 1)
        ]
        return DeliveryResult(
            ok=True,
            mode="manual_guide",
            delivered_items=lines,
            remaining_stock=len(self._candidates),
            source_used=str(self._candidates[0].get("key") or ""),
            dry_run=dry_run,
        )
