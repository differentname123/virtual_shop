# -*- coding: utf-8 -*-
"""Layer 1 自动化 API 履约与闭环分类（极简纯 Python 驱动：询价 / 查余额 / 安全 dry_run 执行）。"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional

from supply.base import clean_text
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
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(resp.text, "lxml")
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
            json={"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": 32},
        )
        if not resp.ok:
            return ApiExecutionResult(self.source_id, False, False, "chat_completions", f"HTTP {resp.status_code}", error=resp.error or resp.text[:240])
        try:
            body = json.loads(resp.text)
            reply = (((body.get("choices") or [{}])[0]).get("message") or {}).get("content", "")
            return ApiExecutionResult(self.source_id, False, True, "chat_completions", clean_text(reply, max_len=160), payload=body)
        except Exception as exc:
            return ApiExecutionResult(self.source_id, False, False, "chat_completions", "JSON 解析失败", error=str(exc))


AUTO_PROVIDER_FACTORIES: dict[str, Any] = {
    "fivesim": FiveSimAutoProvider,
    "grizzlysms": GrizzlySmsAutoProvider,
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
) -> list[dict[str, Any]]:
    """逐一检查全部 Batch-1 API 全自动通道的实时询价与凭证就绪状态。"""
    q_map = queries or {"fivesim": "openai", "grizzlysms": "oi", "zhanghaoya": "outlook", "openrouter": "claude", "happyapi": "claude"}
    rows: list[dict[str, Any]] = []
    for sid in ("fivesim", "grizzlysms", "zhanghaoya", "openrouter", "happyapi"):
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
