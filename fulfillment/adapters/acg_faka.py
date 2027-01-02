# -*- coding: utf-8 -*-
"""次元发卡（ACG-Faka）官方对接 API 适配器（MD5 ASCII 升序签名，支持询价/自动下单/按单反查/真余额保活）。

2026-12-30 线上实测契约收敛（所有外部协议怪癖均封装在本适配器边界内，绝不向采购引擎泄漏）：
1. 签名严格等价官网 PHP 逻辑：移 sign -> 顶层 ksort -> 仅移 ""/None（保留 0）-> http_build_query -> 拼 &key= -> urldecode -> 小写 MD5；
2. 公开详情入参为 ?commodityId=<id>，库存优先读 stock_raw；已配密钥时优先调 /shared/commodity/valuation(num=1) 拿账号真实等级价；
3. 目录接口 /shared/commodity/items 按 data[].children[] 解包（兼容扁平数组）；
4. 下单恒定 num=1（根除分站 num>=5 继承母站批发表倒挂多扣钱）、必传 device=0 与 card_id=0、绝不传 reservation_confirm=1；
5. 任意长度 request_id 在边界层确定性映射为 18 位纯数字 request_no（满足官方 <=19 字符限制，buy 与 queryByRequest 严格一致）；
6. 兼容 camelCase tradeNo（trade 返回 / query 入参）与 snake_case trade_no（queryByRequest 返回）；
7. check_balance() 调用官方 /shared/authentication/connect 返回真实余额（不含硬币），兼作连续 7 天防关闭保活心跳；
8. 显式携带 Connection: close 规避连续分块传输偶发读超时。
"""
from __future__ import annotations

import hashlib
from typing import Any, Mapping, Optional
import urllib.parse

import httpx

from core.human_http import CHROME_USER_AGENT, READ_CACHE, TRAFFIC_GUARD
from fulfillment.adapters.base import (
    UpstreamAdapter,
    format_cards_display_text,
    parse_float,
    parse_int,
)
from fulfillment.schema import BalanceResult, PurchaseOutcome, PurchaseResult, QuoteResult

_LOW_BALANCE_HINTS = ("余额不足", "余额不够", "insufficient", "balance")


def _flatten_acg_form_pairs(params: Mapping[str, Any]) -> list[tuple[str, str]]:
    """按 PHP ksort + http_build_query 规则展开参数：移 sign、仅移 ''/None（保留 0）、支持嵌套 sku[k]=v。"""
    pairs: list[tuple[str, str]] = []
    for raw_k in sorted(params.keys(), key=lambda item: str(item).strip()):
        key = str(raw_k).strip()
        if not key or key == "sign":
            continue
        val = params[raw_k]
        if val is None or val == "":
            continue
        if isinstance(val, Mapping):
            for sub_k, sub_v in val.items():
                if sub_v is None:
                    continue
                pairs.append((f"{key}[{sub_k}]", str(sub_v)))
        elif isinstance(val, (list, tuple)):
            for idx, sub_v in enumerate(val):
                if sub_v is None:
                    continue
                pairs.append((f"{key}[{idx}]", str(sub_v)))
        else:
            pairs.append((key, str(val)))
    return pairs


def sign_acg_faka_params(params: Mapping[str, Any], app_key: str) -> str:
    """
    按 ACG-Faka 官方 Shared API PHP 文档等价计算签名：
        unset($data['sign']);
        ksort($data);
        foreach ($data as $k => $v) { if ($v === '') unset($data[$k]); }
        $sign = md5(urldecode(http_build_query($data) . '&key=' . $appKey));
    app_key 绝不随请求体明文发送。
    """
    pairs = _flatten_acg_form_pairs(params)
    encoded_query = urllib.parse.urlencode(pairs)
    raw_source = f"{encoded_query}&key={app_key}" if encoded_query else f"key={app_key}"
    decoded_source = urllib.parse.unquote_plus(raw_source)
    return hashlib.md5(decoded_source.encode("utf-8")).hexdigest()


def normalize_acg_request_no(request_id: str, *, upstream_id: str = "") -> str:
    """
    将上层任意长度的幂等 request_id（如 25 位提货密钥）确定性收敛为 <=19 字符的纯数字 request_no：
    - 若本身已是 1~19 位纯数字，直接原样使用；
    - 否则按 (upstream_id, request_id) 计算 SHA-256 并映射为固定 18 位纯数字（保证 buy 与 queryByRequest 严格一致）。
    """
    cleaned = str(request_id or "").strip()
    if not cleaned:
        return ""
    if cleaned.isdigit() and len(cleaned) <= 19:
        return cleaned
    seed = f"{str(upstream_id or '').strip()}:{cleaned}".encode("utf-8")
    digest_int = int(hashlib.sha256(seed).hexdigest()[:16], 16)
    return f"{digest_int % 10**18:018d}"


def _parse_acg_sku_spec(remote_sku_id: str) -> tuple[Optional[int], str, str]:
    """
    支持三种远程 SKU 定位格式：
    - 'CODE123'                    -> (None, 'CODE123', '')
    - '42:CODE123'                 -> (42, 'CODE123', '')
    - '42:CODE123:月卡规格'          -> (42, 'CODE123', '月卡规格')
    """
    raw = str(remote_sku_id or "").strip()
    if not raw:
        return None, "", ""
    parts = [p.strip() for p in raw.split(":")]
    if len(parts) == 1:
        as_int = parse_int(parts[0])
        return as_int, parts[0], ""
    if len(parts) == 2:
        return parse_int(parts[0]), parts[1], ""
    return parse_int(parts[0]), parts[1], ":".join(parts[2:]).strip()


def _iter_acg_catalog_items(raw_data: Any) -> list[dict[str, Any]]:
    """兼容线上分类树 `data[].children[]` 与扁平商品数组 `data[]`。"""
    if not isinstance(raw_data, list):
        return []
    out: list[dict[str, Any]] = []
    for entry in raw_data:
        if not isinstance(entry, dict):
            continue
        children = entry.get("children")
        if isinstance(children, list):
            for child in children:
                if isinstance(child, dict):
                    out.append(child)
        else:
            out.append(entry)
    return out


class AcgFakaUpstreamAdapter(UpstreamAdapter):
    """次元发卡（ACG-Faka）官方对接接口适配器。"""

    adapter_type = "acg_faka"
    display_name = "ACG-Faka 次元发卡（官方 API 自动采购）"
    supports_auto_buy = True
    supports_catalog = True
    requires_upstream_config = True
    sku_hint = "填对接码（如 31DFD993A23E8DDB），或 '商品ID:对接码'（如 629:31DFD993A23E8DDB）"
    notes = "使用官方 /shared/* 签名协议（恒定单笔 num=1、18位确定性 request_no 防双花、connect 真余额查询与 7 天保活）。"
    config_fields = (
        {"key": "base_url", "label": "站点根地址", "required": True, "secret": False, "placeholder": "https://xiaotiaowaai.com"},
        {"key": "app_id", "label": "对接商户 ID (app_id)", "required": True, "secret": False, "placeholder": "商户后台 app_id"},
        {"key": "app_key", "label": "对接密钥 (app_key)", "required": True, "secret": True, "placeholder": "仅本地签名，绝不发送"},
        {"key": "currency", "label": "币种", "required": False, "secret": False, "placeholder": "默认 CNY"},
        {"key": "proxy_url", "label": "代理地址(可选)", "required": False, "secret": False, "placeholder": "http://127.0.0.1:7890"},
    )

    def __init__(
        self,
        upstream_id: str = "",
        config: Optional[dict[str, Any]] = None,
        *,
        store: Any = None,
        http_client: Optional[httpx.Client] = None,
    ) -> None:
        super().__init__(upstream_id, config, store=store)
        self._injected_client = http_client

    def _base_url(self) -> str:
        return str(self.config.get("base_url") or "").strip().rstrip("/")

    def _currency(self) -> str:
        return str(self.config.get("currency") or "CNY").strip().upper() or "CNY"

    def _timeout(self) -> float:
        parsed = parse_float(self.config.get("timeout_seconds"))
        return max(3.0, min(parsed or 15.0, 60.0))

    def _make_client(self) -> tuple[httpx.Client, bool]:
        if self._injected_client is not None:
            return self._injected_client, False
        proxy = str(self.config.get("proxy_url") or "").strip() or None
        kwargs: dict[str, Any] = {
            "timeout": self._timeout(),
            "follow_redirects": True,
            "trust_env": False,
            "headers": {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                ),
                # 显式关闭长连接，规避好存系分站连续分块响应偶发读超时
                "Connection": "close",
            },
        }
        if proxy:
            kwargs["proxy"] = proxy
        return httpx.Client(**kwargs), True

    def _signed_post(self, path: str, params: dict[str, Any]) -> tuple[int, dict[str, Any], str]:
        base = self._base_url()
        proxy = str(self.config.get("proxy_url") or "").strip()
        if self._injected_client is None:
            TRAFFIC_GUARD.wait_turn(base, proxy_url=proxy)
        app_id = str(self.config.get("app_id") or "").strip()
        app_key = str(self.config.get("app_key") or "").strip()
        form = dict(params)
        form["app_id"] = app_id
        pairs = _flatten_acg_form_pairs(form)
        sign = sign_acg_faka_params(form, app_key)
        encoded_body = urllib.parse.urlencode(pairs + [("sign", sign)])

        client, should_close = self._make_client()
        try:
            resp = client.post(
                f"{base}{path}",
                content=encoded_body.encode("utf-8"),
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
            )
            if self._injected_client is None:
                TRAFFIC_GUARD.observe_response(
                    f"{base}{path}",
                    resp.status_code,
                    dict(resp.headers),
                    resp.text,
                    proxy_url=proxy,
                )
            try:
                data = resp.json()
                if not isinstance(data, dict):
                    data = {"raw": data}
            except Exception:
                data = {}
            return resp.status_code, data, resp.text[:400]
        finally:
            if should_close:
                client.close()

    def _try_signed_valuation(self, shared_code: str, *, race: str = "") -> Optional[float]:
        """当已配置 app_id/app_key 时，尝试用签名报价接口拿当前账号真实等级实价（num=1）。"""
        app_id = str(self.config.get("app_id") or "").strip()
        app_key = str(self.config.get("app_key") or "").strip()
        if not app_id or not app_key or not shared_code:
            return None
        params: dict[str, Any] = {"code": shared_code, "num": 1, "card_id": 0}
        if race:
            params["race"] = race
        try:
            status_code, resp, _ = self._signed_post("/shared/commodity/valuation", params)
        except Exception:
            return None
        if status_code != 200 or parse_int(resp.get("code")) != 200:
            return None
        data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
        return parse_float(data.get("price"))

    def quote(self, remote_sku_id: str) -> QuoteResult:
        base = self._base_url()
        if not base:
            return QuoteResult(available=False, error_code="CONFIG_MISSING", error_msg="未配置 base_url")

        commodity_id, shared_code, race = _parse_acg_sku_spec(remote_sku_id)
        if commodity_id is None and not shared_code:
            return QuoteResult(available=False, error_code="INVALID_SKU", error_msg="remote_sku_id 不能为空")

        # 1. 优先使用公开详情接口（实测参数名为 commodityId，可拿到 stock_raw 与商品对接码 code；生产态短缓存 20s 防连点）
        if commodity_id is not None:
            def _fetch_detail() -> dict[str, Any]:
                proxy = str(self.config.get("proxy_url") or "").strip()
                if self._injected_client is None:
                    TRAFFIC_GUARD.wait_turn(base, proxy_url=proxy)
                client, should_close = self._make_client()
                try:
                    resp = client.get(
                        f"{base}/user/api/index/commodityDetail",
                        params={"commodityId": commodity_id},
                        headers={"Accept": "application/json", "User-Agent": CHROME_USER_AGENT},
                    )
                    if self._injected_client is None:
                        TRAFFIC_GUARD.observe_response(
                            f"{base}/user/api/index/commodityDetail",
                            resp.status_code,
                            dict(resp.headers),
                            resp.text,
                            proxy_url=proxy,
                        )
                    return resp.json() if resp.status_code == 200 else {}
                finally:
                    if should_close:
                        client.close()

            try:
                if self._injected_client is not None:
                    payload = _fetch_detail()
                else:
                    payload = READ_CACHE.get_or_fetch(
                        f"acg:detail:{base}:{commodity_id}",
                        ttl_seconds=20.0,
                        fetch_fn=_fetch_detail,
                        should_cache=lambda p: isinstance(p, dict) and p.get("code") == 200,
                    )
            except Exception as exc:
                return QuoteResult(available=False, error_code="QUOTE_HTTP_ERROR", error_msg=f"询价异常: {exc}")

            data = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else {}
            if payload.get("code") == 200 and data:
                resolved_code = shared_code or str(data.get("code") or "").strip()
                signed_price = self._try_signed_valuation(resolved_code, race=race)
                return self._build_quote_from_item(data, override_price=signed_price)

        # 2. 回退使用签名货源目录接口按 shared_code 精确查找（支持 data[].children[] 与扁平数组）
        app_id = str(self.config.get("app_id") or "").strip()
        app_key = str(self.config.get("app_key") or "").strip()
        if not app_id or not app_key:
            return QuoteResult(
                available=False,
                error_code="QUOTE_UNAVAILABLE",
                error_msg="未查到商品详情，且缺少 app_id/app_key 无法查询对接列表",
            )
        try:
            _, resp, _ = self._signed_post("/shared/commodity/items", {})
        except Exception as exc:
            return QuoteResult(available=False, error_code="QUOTE_HTTP_ERROR", error_msg=f"对接列表询价异常: {exc}")

        if parse_int(resp.get("code")) != 200:
            msg = str(resp.get("msg") or resp.get("message") or "对接目录查询失败").strip()
            return QuoteResult(available=False, error_code="QUOTE_REJECTED", error_msg=msg)

        for item in _iter_acg_catalog_items(resp.get("data")):
            item_code = str(item.get("shared_code") or item.get("code") or "").strip()
            if shared_code and item_code == shared_code:
                signed_price = self._try_signed_valuation(item_code, race=race)
                return self._build_quote_from_item(item, override_price=signed_price)
            if commodity_id is not None and parse_int(item.get("id")) == commodity_id:
                signed_price = self._try_signed_valuation(item_code, race=race)
                return self._build_quote_from_item(item, override_price=signed_price)
        return QuoteResult(
            available=False,
            error_code="SKU_NOT_FOUND",
            error_msg=f"未在 ACG-Faka 中找到对接商品 {remote_sku_id}",
        )

    def _build_quote_from_item(
        self,
        item: dict[str, Any],
        *,
        override_price: Optional[float] = None,
    ) -> QuoteResult:
        if override_price is not None:
            price: Optional[float] = override_price
        else:
            price = parse_float(
                item.get("shared_price")
                if item.get("shared_price") not in (None, "")
                else (
                    item.get("factory_price")
                    if item.get("factory_price") not in (None, "")
                    else (item.get("user_price") if item.get("user_price") not in (None, "") else item.get("price"))
                )
            )

        # 隐藏库存（如 stock="非常多"）必须优先读取 stock_raw 真实数字，Fail-Closed 防 0 库存可预定商品被误买
        stock: Optional[int] = None
        for sk in ("stock_raw", "card_count", "count", "stock"):
            if item.get(sk) not in (None, ""):
                parsed = parse_int(item.get(sk))
                if parsed is not None:
                    stock = parsed
                    break

        stock_state = parse_int(item.get("stock_state"))
        status_val = item.get("status")
        is_on = True if status_val is None else (str(status_val) in ("1", "true", "True"))
        has_spot = (stock is None or stock > 0) and (stock_state is None or stock_state > 0)
        available = is_on and (price is not None) and has_spot
        return QuoteResult(
            available=available,
            unit_price=price,
            currency=self._currency(),
            stock=stock,
            title=str(item.get("name") or "").strip(),
            raw_payload=item,
            error_code="" if available else "OUT_OF_STOCK",
            error_msg="" if available else "商品已下架或无现货库存",
        )

    def buy(
        self,
        remote_sku_id: str,
        request_id: str,
        buyer_input: Optional[dict[str, str]] = None,
        *,
        dry_run: bool = False,
    ) -> PurchaseResult:
        base = self._base_url()
        app_id = str(self.config.get("app_id") or "").strip()
        app_key = str(self.config.get("app_key") or "").strip()
        if not base or not app_id or not app_key:
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                error_code="CONFIG_MISSING",
                error_msg="ACG-Faka 缺少 base_url / app_id / app_key 配置",
            )

        _, shared_code, race = _parse_acg_sku_spec(remote_sku_id)
        if not shared_code:
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                error_code="INVALID_SKU",
                error_msg="remote_sku_id 缺少对接码 shared_code",
            )

        if dry_run:
            q = self.quote(remote_sku_id)
            if not q.available:
                return PurchaseResult(
                    outcome=PurchaseOutcome.NOT_CHARGED,
                    error_code=q.error_code or "UNAVAILABLE",
                    error_msg=f"模拟试跑失败: {q.error_msg}",
                )
            return PurchaseResult(
                outcome=PurchaseOutcome.SUCCESS,
                display_text=f"[模拟试跑] ACG-Faka code={shared_code} 报价 {q.unit_price} {q.currency}（未真实下单）",
                upstream_order_id=f"dryrun_acg_{shared_code}",
                actual_cost=q.unit_price,
                currency=q.currency,
            )

        req_no = normalize_acg_request_no(request_id, upstream_id=self.upstream_id)
        # 恒定单笔 num=1（杜绝分站批发表 num>=5 倒挂涨价），必传 device=0 与 card_id=0，绝不传 reservation_confirm=1
        params: dict[str, Any] = {
            "shared_code": shared_code,
            "num": 1,
            "device": 0,
            "card_id": 0,
            "request_no": req_no,
        }
        if race:
            params["race"] = race
        if buyer_input:
            if buyer_input.get("contact"):
                params["contact"] = buyer_input["contact"]
            for k, v in buyer_input.items():
                if k in ("reservation_confirm", "num", "device", "app_id", "app_key", "sign"):
                    continue
                if k not in params and str(v).strip():
                    params[k] = str(v).strip()

        try:
            status_code, resp, raw_text = self._signed_post("/shared/commodity/trade", params)
        except Exception as exc:
            # 超时/断网时先按同一 18 位 request_no 反查一次，避免盲目判失败或双花
            recovered = self.query_order(request_id=request_id)
            if recovered.outcome == PurchaseOutcome.SUCCESS:
                return recovered
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                error_code="NETWORK_AMBIGUOUS",
                error_msg=f"ACG-Faka 下单超时且补查未确认: {exc}",
            )

        if status_code >= 500:
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                error_code=f"HTTP_{status_code}",
                error_msg=f"ACG-Faka 服务端返回 {status_code}: {raw_text}",
                raw_payload=resp,
            )

        code = parse_int(resp.get("code"))
        if code != 200:
            msg = str(resp.get("msg") or resp.get("message") or raw_text).strip()
            low_bal = any(h in msg.lower() for h in _LOW_BALANCE_HINTS)
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                error_code=f"ACG_{code if code is not None else status_code}",
                error_msg=msg or "ACG-Faka 拒绝下单",
                low_balance=low_bal,
                raw_payload=resp,
            )

        data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
        return self._interpret_trade_data(data)

    def query_order(
        self,
        *,
        upstream_order_id: str = "",
        request_id: str = "",
    ) -> PurchaseResult:
        if str(request_id or "").strip():
            path = "/shared/commodity/queryByRequest"
            req_no = normalize_acg_request_no(request_id, upstream_id=self.upstream_id)
            params: dict[str, Any] = {"request_no": req_no}
        elif str(upstream_order_id or "").strip():
            # 官方文档明确要求 camelCase: tradeNo
            path = "/shared/commodity/query"
            params = {"tradeNo": str(upstream_order_id).strip()}
        else:
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                error_code="MISSING_ORDER_ID",
                error_msg="ACG-Faka 查单需要 request_id 或 upstream_order_id",
            )

        try:
            status_code, resp, raw_text = self._signed_post(path, params)
        except Exception as exc:
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                upstream_order_id=upstream_order_id,
                error_code="QUERY_NETWORK_ERROR",
                error_msg=f"ACG-Faka 查单网络异常: {exc}",
            )

        if status_code >= 500 or not resp:
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                upstream_order_id=upstream_order_id,
                error_code=f"HTTP_{status_code}",
                error_msg=f"ACG-Faka 查单服务端异常: {raw_text}",
                raw_payload=resp,
            )

        code = parse_int(resp.get("code"))
        if code != 200:
            msg = str(resp.get("msg") or resp.get("message") or "").strip()
            # 只有明确提示“订单不存在”才可判 NOT_CHARGED；其他不明错误保守判 AMBIGUOUS
            if any(k in msg for k in ("不存在", "未找到", "not found", "NOT_FOUND")):
                return PurchaseResult(
                    outcome=PurchaseOutcome.NOT_CHARGED,
                    upstream_order_id=upstream_order_id,
                    error_code="ORDER_NOT_FOUND",
                    error_msg=msg,
                    raw_payload=resp,
                )
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                upstream_order_id=upstream_order_id,
                error_code=f"ACG_QUERY_{code}",
                error_msg=msg or "查单结果不明确",
                raw_payload=resp,
            )

        data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
        # queryByRequest 返回 found=false 时不能直接视为安全切源（官方文档提醒：未找到不能证明未扣款），保守判 AMBIGUOUS
        if data.get("found") is False:
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                upstream_order_id=upstream_order_id,
                error_code="REQUEST_NOT_FOUND",
                error_msg="按请求号暂未查到订单（按保守策略不自动切源，请人工核对）",
                raw_payload=data,
            )
        return self._interpret_trade_data(data, fallback_trade_no=upstream_order_id)

    def _interpret_trade_data(
        self,
        data: dict[str, Any],
        *,
        fallback_trade_no: str = "",
    ) -> PurchaseResult:
        # 兼容 trade 返回的驼峰 tradeNo 与 queryByRequest 返回的下划线 trade_no
        trade_no = str(data.get("tradeNo") or data.get("trade_no") or data.get("order_no") or fallback_trade_no).strip()
        cost = parse_float(data.get("amount") or data.get("total_amount") or data.get("price"))

        # 若返回明确携带付款/交付状态，仅在已支付且已发货时放行交付（Fail-Closed）
        order_status = parse_int(data.get("status"))
        delivery_status = parse_int(data.get("delivery_status"))
        if order_status is not None and order_status != 1:
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                upstream_order_id=trade_no,
                actual_cost=cost,
                currency=self._currency(),
                error_code=f"ORDER_STATUS_{order_status}",
                error_msg=f"上游订单状态为 {order_status}（非已支付），需人工核实",
                raw_payload=data,
            )
        if delivery_status is not None and delivery_status != 1:
            return PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                upstream_order_id=trade_no,
                actual_cost=cost,
                currency=self._currency(),
                error_code=f"DELIVERY_STATUS_{delivery_status}",
                error_msg=f"上游发货状态为 {delivery_status}（非已发货），需稍后查单核实",
                raw_payload=data,
            )

        display_text = format_cards_display_text(
            data.get("secret") or data.get("cards") or data.get("card") or data.get("content")
        )
        if display_text:
            return PurchaseResult(
                outcome=PurchaseOutcome.SUCCESS,
                display_text=display_text,
                upstream_order_id=trade_no,
                actual_cost=cost,
                currency=self._currency(),
                raw_payload=data,
            )
        return PurchaseResult(
            outcome=PurchaseOutcome.AMBIGUOUS,
            upstream_order_id=trade_no,
            actual_cost=cost,
            currency=self._currency(),
            error_code="EMPTY_SECRET",
            error_msg="上游已返回订单但尚未出卡，需稍后查单核实",
            raw_payload=data,
        )

    def check_balance(self) -> BalanceResult:
        """调用官方 POST /shared/authentication/connect 获取真实余额，并兼作 7 天防自动关闭保活心跳。"""
        base = self._base_url()
        app_id = str(self.config.get("app_id") or "").strip()
        app_key = str(self.config.get("app_key") or "").strip()
        if not base or not app_id or not app_key:
            return BalanceResult(ok=False, message="缺少 base_url / app_id / app_key")
        try:
            status_code, resp, raw_text = self._signed_post("/shared/authentication/connect", {})
        except Exception as exc:
            return BalanceResult(ok=False, message=f"连通测试异常: {exc}")
        if status_code >= 400 or parse_int(resp.get("code")) != 200:
            msg = str(resp.get("msg") or resp.get("message") or raw_text or f"HTTP {status_code}")
            return BalanceResult(ok=False, message=f"ACG-Faka 鉴权失败: {msg}", raw_payload=resp)
        data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
        balance = parse_float(data.get("balance"))
        shop_name = str(data.get("shopName") or data.get("shop_name") or f"app_id={app_id}").strip()
        bal_part = f"余额 {balance:g} {self._currency()}" if balance is not None else "余额未知"
        return BalanceResult(
            ok=True,
            balance=balance,
            currency=self._currency(),
            account_name=shop_name,
            message=f"ACG-Faka 连通正常（{shop_name}，{bal_part}）",
            raw_payload=data,
        )

    def list_catalog(self, *, keyword: str = "", limit: int = 100) -> dict[str, Any]:
        """只读拉取 ACG-Faka 供货商在售商品清单：已配密钥走签名货源目录，未配密钥自动降级走公开商品列表。"""
        base = self._base_url()
        if not base:
            return {
                "ok": False,
                "supported": True,
                "source_mode": "",
                "items": [],
                "total": 0,
                "message": "请先配置供货商网站域名 (base_url)",
            }

        cap = max(1, min(int(limit or 100), 200))
        kw = str(keyword or "").strip().lower()
        app_id = str(self.config.get("app_id") or "").strip()
        app_key = str(self.config.get("app_key") or "").strip()

        raw_items: list[dict[str, Any]] = []
        source_mode = "public"
        fallback_note = ""

        # 1. 已配置密钥时优先走官方签名货源目录（直接含 shared_code 与对接价）
        if app_id and app_key:
            try:
                status_code, resp, _ = self._signed_post("/shared/commodity/items", {})
                if status_code == 200 and parse_int(resp.get("code")) == 200:
                    raw_items = _iter_acg_catalog_items(resp.get("data"))
                    source_mode = "signed"
                else:
                    err_m = str(resp.get("msg") or resp.get("message") or f"HTTP {status_code}").strip()
                    fallback_note = f"（签名目录暂不可用：{err_m}，已自动回退显示公开售价）"
            except Exception as exc:
                fallback_note = f"（签名目录异常：{exc}，已自动回退显示公开售价）"

        # 2. 未配密钥或签名目录失败时，使用公开只读商品接口（走域名节流 + 60s 只读缓存防重复拉全表）
        if not raw_items:
            def _fetch_pub_cat() -> dict[str, Any]:
                proxy = str(self.config.get("proxy_url") or "").strip()
                if self._injected_client is None:
                    TRAFFIC_GUARD.wait_turn(base, proxy_url=proxy)
                client, should_close = self._make_client()
                try:
                    resp = client.get(
                        f"{base}/user/api/index/commodity",
                        params={"categoryId": 0},
                        headers={"Accept": "application/json", "User-Agent": CHROME_USER_AGENT},
                    )
                    if self._injected_client is None:
                        TRAFFIC_GUARD.observe_response(
                            f"{base}/user/api/index/commodity",
                            resp.status_code,
                            dict(resp.headers),
                            resp.text,
                            proxy_url=proxy,
                        )
                    return resp.json() if resp.status_code == 200 else {}
                finally:
                    if should_close:
                        client.close()

            try:
                if self._injected_client is not None:
                    payload = _fetch_pub_cat()
                else:
                    payload = READ_CACHE.get_or_fetch(
                        f"acg:pubcat:{base}",
                        ttl_seconds=60.0,
                        fetch_fn=_fetch_pub_cat,
                        should_cache=lambda p: isinstance(p, dict) and parse_int(p.get("code")) == 200,
                    )
            except Exception as exc:
                return {
                    "ok": False,
                    "supported": True,
                    "source_mode": "public",
                    "items": [],
                    "total": 0,
                    "message": f"拉取供货商商品目录失败: {exc}",
                }

            if not isinstance(payload, dict) or parse_int(payload.get("code")) != 200:
                msg = str(payload.get("msg") or payload.get("message") or "接口返回异常") if isinstance(payload, dict) else "响应格式无效"
                return {
                    "ok": False,
                    "supported": True,
                    "source_mode": "public",
                    "items": [],
                    "total": 0,
                    "message": f"拉取供货商商品目录失败: {msg}",
                }
            raw_items = _iter_acg_catalog_items(payload.get("data"))
            source_mode = "public"

        normalized: list[dict[str, Any]] = []
        for entry in raw_items:
            cid = parse_int(entry.get("id"))
            name = str(entry.get("name") or "").strip()
            if not name:
                continue
            cat_obj = entry.get("category")
            cat_name = str(cat_obj.get("name") or "").strip() if isinstance(cat_obj, dict) else str(entry.get("category_name") or "").strip()
            shared_code = str(entry.get("shared_code") or entry.get("code") or "").strip()

            price = parse_float(
                entry.get("shared_price")
                if entry.get("shared_price") not in (None, "")
                else (
                    entry.get("factory_price")
                    if entry.get("factory_price") not in (None, "")
                    else (entry.get("user_price") if entry.get("user_price") not in (None, "") else entry.get("price"))
                )
            )
            stock_raw = None
            for sk in ("stock_raw", "card_count", "count"):
                if entry.get(sk) not in (None, ""):
                    parsed = parse_int(entry.get(sk))
                    if parsed is not None:
                        stock_raw = parsed
                        break
            stock_field = entry.get("stock")
            if stock_raw is None and stock_field not in (None, ""):
                stock_raw = parse_int(stock_field)
            stock_label = str(stock_raw) if stock_raw is not None else str(stock_field or "").strip()
            stock_state = parse_int(entry.get("stock_state"))
            status_val = entry.get("status")
            is_on = True if status_val is None else (str(status_val) in ("1", "true", "True"))
            in_stock = is_on and (stock_raw is None or stock_raw > 0) and (stock_state is None or stock_state > 0)
            delivery_way = parse_int(entry.get("delivery_way"))

            if cid is not None and shared_code:
                binding_sku = f"{cid}:{shared_code}"
            elif shared_code:
                binding_sku = shared_code
            elif cid is not None:
                binding_sku = str(cid)
            else:
                binding_sku = ""

            if kw:
                haystack = f"{cid or ''} {name} {cat_name} {shared_code}".lower()
                if not all(tok in haystack for tok in kw.split()):
                    continue

            normalized.append(
                {
                    "id": cid,
                    "name": name,
                    "category": cat_name,
                    "price": price,
                    "currency": self._currency(),
                    "stock_raw": stock_raw,
                    "stock_label": stock_label or ("有货" if in_stock else "缺货"),
                    "in_stock": in_stock,
                    "delivery_way": "auto" if delivery_way in (None, 0) else "manual",
                    "shared_code": shared_code,
                    "binding_sku": binding_sku,
                    "needs_detail": not bool(shared_code),
                    "cover": str(entry.get("cover") or "").strip(),
                }
            )

        total_matched = len(normalized)
        msg = (
            f"已拉取 {total_matched} 款签名对接商品（含实时对接价与货号）"
            if source_mode == "signed"
            else f"已拉取 {total_matched} 款公开在售商品{fallback_note}；点「查精准库存与货号」可获取精确 stock 与对接码"
        )
        return {
            "ok": True,
            "supported": True,
            "source_mode": source_mode,
            "items": normalized[:cap],
            "total": total_matched,
            "message": msg,
        }

    def inspect_sku(self, remote_sku_id: str) -> dict[str, Any]:
        """精确探测单个 ACG-Faka 商品的真实库存(stock_raw)、对接码(code)与当前账号等级价。"""
        q = self.quote(remote_sku_id)
        raw = q.raw_payload if isinstance(q.raw_payload, dict) else {}
        cid = parse_int(raw.get("id"))
        if cid is None:
            cid, _, _ = _parse_acg_sku_spec(remote_sku_id)
        shared_code = str(raw.get("code") or raw.get("shared_code") or "").strip()
        if not shared_code:
            _, parsed_code, _ = _parse_acg_sku_spec(remote_sku_id)
            if parsed_code and not parsed_code.isdigit():
                shared_code = parsed_code

        if cid is not None and shared_code:
            binding_sku = f"{cid}:{shared_code}"
        elif shared_code:
            binding_sku = shared_code
        else:
            binding_sku = str(remote_sku_id or "").strip()

        has_creds = bool(str(self.config.get("app_id") or "").strip() and str(self.config.get("app_key") or "").strip())
        retail_price = parse_float(raw.get("price") or raw.get("user_price"))
        delivery_way = parse_int(raw.get("delivery_way"))
        return {
            "ok": bool(q.available or q.unit_price is not None),
            "available": q.available,
            "title": q.title,
            "unit_price": q.unit_price,
            "retail_price": retail_price,
            "currency": q.currency,
            "stock": q.stock,
            "stock_label": str(q.stock) if q.stock is not None else str(raw.get("stock") or ""),
            "delivery_way": "auto" if delivery_way in (None, 0) else "manual",
            "commodity_id": cid,
            "shared_code": shared_code,
            "binding_sku": binding_sku,
            "priced_with_tier": has_creds,
            "cover": str(raw.get("cover") or "").strip(),
            "error_code": q.error_code,
            "error_msg": q.error_msg,
        }
