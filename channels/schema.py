# -*- coding: utf-8 -*-
"""双平台（16688 / 链动小铺）统一货架操作数据契约与故障域异常体系（SSOT）。"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Optional

SUPPORTED_CHANNEL_PLATFORMS = ("faka_16688", "ldxp")
PROXY_PRICING_MODES = ("markup_rate", "markup_amount", "target_price", "match_retail")


@dataclass(frozen=True)
class ProxyPricingResolution:
    """双平台统一的代理定价解析与 Fail-Closed 校验结果（SSOT）。"""

    platform: str
    pricing_mode: str
    valid: bool
    cost_price: Optional[float] = None
    retail_price: Optional[float] = None
    min_retail_price: Optional[float] = None
    final_price: Optional[float] = None
    # 16688: markup_type 0=比例, 1=固定金额；链动: ldxp_add_type 1=比例, 2=固定加价, 3=跟零售价
    markup_type: int = 0
    markup_rate: float = 0.0
    markup_money: float = 0.0
    ldxp_add_type: int = 1
    initial_markup_rate: float = 0.0
    max_markup_money: Optional[float] = None
    error_msg: str = ""


def infer_proxy_pricing_mode(
    pricing_mode: Optional[str],
    *,
    markup_rate: Optional[float] = None,
    markup_amount: Optional[float] = None,
    target_price: Optional[float] = None,
) -> str:
    """根据显式参数推导唯一代理定价模式（同时传互斥参数时 Fail-Closed 报错）。"""
    if pricing_mode is not None and str(pricing_mode).strip():
        return normalize_proxy_pricing_mode(pricing_mode)
    if target_price is not None and markup_amount is not None:
        raise ChannelValidationError("target_price 与 markup_amount 不能同时指定")
    if target_price is not None:
        return "target_price"
    if markup_amount is not None:
        return "markup_amount"
    return "markup_rate"


def normalize_proxy_pricing_mode(raw: Any) -> str:
    """规范化代理定价模式标识（Fail-Closed）。"""
    key = str(raw or "markup_rate").strip().lower()
    alias_map = {
        "rate": "markup_rate",
        "percent": "markup_rate",
        "pct": "markup_rate",
        "markup_rate": "markup_rate",
        "amount": "markup_amount",
        "fixed_add": "markup_amount",
        "markup_money": "markup_amount",
        "markup_amount": "markup_amount",
        "price": "target_price",
        "fixed_price": "target_price",
        "target_price": "target_price",
        "retail": "match_retail",
        "match_retail": "match_retail",
    }
    if key in alias_map:
        return alias_map[key]
    raise ChannelValidationError(
        f"不支持的代理定价模式 {raw!r}，仅支持 markup_rate / markup_amount / target_price / match_retail"
    )


def resolve_proxy_pricing(
    platform: str,
    *,
    pricing_mode: str = "markup_rate",
    markup_rate: Optional[float] = None,
    markup_amount: Optional[float] = None,
    target_price: Optional[float] = None,
    cost_price: Optional[float] = None,
    retail_price: Optional[float] = None,
    min_retail_price: Optional[float] = None,
) -> ProxyPricingResolution:
    """
    双平台代理定价唯一权威换算与校验函数（SSOT）：
    - 16688（index.727cfdf8.js & index.a8776af6.js 实证）：
      * batchLink 加价比例 0%~25%；
      * Goods/update 代理商品支持 markup_type=0（0~25%）或 markup_type=1（固定加价 <= floor(cost*25%)）。
    - 链动小铺（parent-goods.b6756262.js 实证）：
      * connectGoods 支持 add_type=1（百分比 0~500%）、add_type=2（固定加价金额）、add_type=3（与货源零售价一致）；
      * 自动遵守供货商最低控价 agent_price_limit。
    """
    plat = normalize_channel_platform(platform)
    try:
        mode = normalize_proxy_pricing_mode(pricing_mode)
    except ChannelValidationError as exc:
        return ProxyPricingResolution(platform=plat, pricing_mode=str(pricing_mode or ""), valid=False, error_msg=str(exc))

    def _opt_num(val: Any, label: str) -> tuple[Optional[float], str]:
        if val is None or val == "":
            return None, ""
        try:
            num = float(val)
        except (TypeError, ValueError):
            return None, f"{label}格式非法: {val!r}"
        if not math.isfinite(num):
            return None, f"{label}必须为有限数值"
        return num, ""

    cost, err = _opt_num(cost_price, "成本价")
    if err:
        return ProxyPricingResolution(platform=plat, pricing_mode=mode, valid=False, error_msg=err)
    if cost is not None and cost <= 0:
        cost = None

    retail, err = _opt_num(retail_price, "上游零售价")
    if err:
        return ProxyPricingResolution(platform=plat, pricing_mode=mode, valid=False, error_msg=err)
    if retail is not None and retail <= 0:
        retail = None

    min_lim, err = _opt_num(min_retail_price, "最低控价")
    if err:
        return ProxyPricingResolution(platform=plat, pricing_mode=mode, valid=False, error_msg=err)
    if min_lim is not None and min_lim <= 0:
        min_lim = None

    max_16688_money = (
        math.floor(round(cost * 100.0) * 25 / 100.0) / 100.0
        if (plat == "faka_16688" and cost is not None and cost > 0)
        else None
    )

    if mode == "markup_rate":
        rate_in, err = _opt_num(10.0 if markup_rate is None else markup_rate, "加价比例")
        if err or rate_in is None:
            return ProxyPricingResolution(platform=plat, pricing_mode=mode, valid=False, cost_price=cost, retail_price=retail, min_retail_price=min_lim, error_msg=err or "加价比例不能为空")
        rate = round(rate_in, 2)
        if plat == "faka_16688":
            if rate < 0 or rate > 25:
                return ProxyPricingResolution(
                    platform=plat, pricing_mode=mode, valid=False, cost_price=cost, retail_price=retail,
                    max_markup_money=max_16688_money,
                    error_msg="16688 平台规则限定加价比例必须在 0%～25% 之间",
                )
            final_p = round(cost * (1.0 + rate / 100.0), 2) if cost is not None else None
            return ProxyPricingResolution(
                platform=plat, pricing_mode=mode, valid=True,
                cost_price=cost, retail_price=retail, min_retail_price=min_lim,
                final_price=final_p, markup_type=0, markup_rate=rate, markup_money=0.0,
                ldxp_add_type=1, initial_markup_rate=rate, max_markup_money=max_16688_money,
            )
        # ldxp
        if rate < 0 or rate > 500:
            return ProxyPricingResolution(
                platform=plat, pricing_mode=mode, valid=False, cost_price=cost, retail_price=retail, min_retail_price=min_lim,
                error_msg="链动小铺加价比例必须在 0%～500% 之间",
            )
        calc_p = math.ceil(round(cost * (1.0 + rate / 100.0) * 100.0, 6)) / 100.0 if cost is not None else None
        eff_rate = rate
        if min_lim is not None and (calc_p is None or calc_p < min_lim):
            calc_p = round(min_lim, 2)
            if cost is not None and cost > 0:
                eff_rate = round(((calc_p - cost) / cost) * 100.0, 2)
        return ProxyPricingResolution(
            platform=plat, pricing_mode=mode, valid=True,
            cost_price=cost, retail_price=retail, min_retail_price=min_lim,
            final_price=round(calc_p, 2) if calc_p is not None else None,
            markup_type=0, markup_rate=eff_rate, markup_money=0.0,
            ldxp_add_type=1, initial_markup_rate=eff_rate,
        )

    if mode == "markup_amount":
        amt_in, err = _opt_num(markup_amount, "固定加价金额")
        if err or amt_in is None:
            return ProxyPricingResolution(platform=plat, pricing_mode=mode, valid=False, cost_price=cost, retail_price=retail, min_retail_price=min_lim, error_msg=err or "固定加价金额不能为空")
        add_money = round(amt_in, 2)
        if add_money < 0:
            return ProxyPricingResolution(platform=plat, pricing_mode=mode, valid=False, cost_price=cost, retail_price=retail, error_msg="固定加价金额不能为负数")
        if plat == "faka_16688":
            if add_money == 0:
                return ProxyPricingResolution(
                    platform=plat, pricing_mode=mode, valid=True,
                    cost_price=cost, retail_price=retail, final_price=round(cost, 2) if cost is not None else None,
                    markup_type=0, markup_rate=0.0, markup_money=0.0,
                    ldxp_add_type=2, initial_markup_rate=0.0, max_markup_money=max_16688_money,
                )
            if cost is None:
                return ProxyPricingResolution(platform=plat, pricing_mode=mode, valid=False, error_msg="16688 按固定金额加价时必须先获取商品成本价")
            if max_16688_money is None or add_money > max_16688_money + 1e-9:
                return ProxyPricingResolution(
                    platform=plat, pricing_mode=mode, valid=False, cost_price=cost, retail_price=retail,
                    max_markup_money=max_16688_money,
                    error_msg=f"16688 固定加价 ¥{add_money:.2f} 超过成本价 ¥{cost:.2f} 的 25% 上限（最高 +¥{(max_16688_money or 0.0):.2f}）",
                )
            init_rate = min(25.0, max(0.0, round((add_money / cost) * 100.0, 2)))
            return ProxyPricingResolution(
                platform=plat, pricing_mode=mode, valid=True,
                cost_price=cost, retail_price=retail,
                final_price=round(cost + add_money, 2),
                markup_type=1, markup_rate=init_rate, markup_money=add_money,
                ldxp_add_type=2, initial_markup_rate=init_rate, max_markup_money=max_16688_money,
            )
        # ldxp
        final_p = round(cost + add_money, 2) if cost is not None else None
        eff_add = add_money
        if min_lim is not None and final_p is not None and final_p < min_lim:
            final_p = round(min_lim, 2)
            if cost is not None:
                eff_add = round(max(0.0, final_p - cost), 2)
        return ProxyPricingResolution(
            platform=plat, pricing_mode=mode, valid=True,
            cost_price=cost, retail_price=retail, min_retail_price=min_lim,
            final_price=final_p, markup_type=1, markup_rate=0.0, markup_money=eff_add,
            ldxp_add_type=2, initial_markup_rate=0.0,
        )

    if mode == "target_price":
        tp_in, err = _opt_num(target_price, "目标售价")
        if err or tp_in is None:
            return ProxyPricingResolution(platform=plat, pricing_mode=mode, valid=False, cost_price=cost, retail_price=retail, min_retail_price=min_lim, error_msg=err or "目标售价不能为空")
        tp = round(tp_in, 2)
        if tp < 0.01:
            return ProxyPricingResolution(platform=plat, pricing_mode=mode, valid=False, cost_price=cost, error_msg="目标售价必须 >= ¥0.01")
        if cost is None:
            return ProxyPricingResolution(platform=plat, pricing_mode=mode, valid=False, error_msg="按目标售价代理时必须先获取商品成本价")
        if tp < round(cost, 2) - 1e-9:
            return ProxyPricingResolution(
                platform=plat, pricing_mode=mode, valid=False, cost_price=cost, retail_price=retail,
                max_markup_money=max_16688_money,
                error_msg=f"目标售价 ¥{tp:.2f} 低于上游代理成本价 ¥{cost:.2f}",
            )
        diff = round(max(0.0, tp - cost), 2)
        if plat == "faka_16688":
            if diff <= 0:
                return ProxyPricingResolution(
                    platform=plat, pricing_mode=mode, valid=True,
                    cost_price=cost, retail_price=retail, final_price=round(cost, 2),
                    markup_type=0, markup_rate=0.0, markup_money=0.0,
                    ldxp_add_type=2, initial_markup_rate=0.0, max_markup_money=max_16688_money,
                )
            if max_16688_money is None or diff > max_16688_money + 1e-9:
                max_sell = round(cost + (max_16688_money or 0.0), 2)
                return ProxyPricingResolution(
                    platform=plat, pricing_mode=mode, valid=False, cost_price=cost, retail_price=retail,
                    max_markup_money=max_16688_money,
                    error_msg=f"目标售价 ¥{tp:.2f} 对应加价 +¥{diff:.2f}，超过 16688 成本价 25% 上限（最高可设 ¥{max_sell:.2f}）",
                )
            init_rate = min(25.0, max(0.0, round((diff / cost) * 100.0, 2)))
            return ProxyPricingResolution(
                platform=plat, pricing_mode=mode, valid=True,
                cost_price=cost, retail_price=retail, final_price=round(cost + diff, 2),
                markup_type=1, markup_rate=init_rate, markup_money=diff,
                ldxp_add_type=2, initial_markup_rate=init_rate, max_markup_money=max_16688_money,
            )
        # ldxp
        if min_lim is not None and tp < round(min_lim, 2) - 1e-9:
            return ProxyPricingResolution(
                platform=plat, pricing_mode=mode, valid=False, cost_price=cost, retail_price=retail, min_retail_price=min_lim,
                error_msg=f"目标售价 ¥{tp:.2f} 低于供货商最低控价 ¥{min_lim:.2f}",
            )
        return ProxyPricingResolution(
            platform=plat, pricing_mode=mode, valid=True,
            cost_price=cost, retail_price=retail, min_retail_price=min_lim,
            final_price=round(cost + diff, 2),
            markup_type=1, markup_rate=0.0, markup_money=diff,
            ldxp_add_type=2, initial_markup_rate=0.0,
        )

    # match_retail
    if plat == "faka_16688":
        if cost is None or retail is None:
            return ProxyPricingResolution(platform=plat, pricing_mode=mode, valid=False, cost_price=cost, retail_price=retail, error_msg="16688 跟随上游零售价时缺少成本价或上游零售价")
        if retail < round(cost, 2) - 1e-9:
            return ProxyPricingResolution(
                platform=plat, pricing_mode=mode, valid=False, cost_price=cost, retail_price=retail,
                max_markup_money=max_16688_money,
                error_msg=f"上游零售价 ¥{retail:.2f} 低于代理成本价 ¥{cost:.2f}，无法跟随",
            )
        res = resolve_proxy_pricing(
            plat,
            pricing_mode="target_price",
            target_price=retail,
            cost_price=cost,
            retail_price=retail,
            min_retail_price=min_lim,
        )
        return ProxyPricingResolution(
            platform=res.platform, pricing_mode="match_retail", valid=res.valid,
            cost_price=res.cost_price, retail_price=res.retail_price, min_retail_price=res.min_retail_price,
            final_price=res.final_price, markup_type=res.markup_type, markup_rate=res.markup_rate,
            markup_money=res.markup_money, ldxp_add_type=3, initial_markup_rate=res.initial_markup_rate,
            max_markup_money=res.max_markup_money, error_msg=res.error_msg,
        )

    # ldxp 原生支持 add_type=3（与货源零售价一致）
    eff_retail = round(retail, 2) if retail is not None else None
    if min_lim is not None and eff_retail is not None and eff_retail < min_lim:
        eff_retail = round(min_lim, 2)
    return ProxyPricingResolution(
        platform=plat, pricing_mode="match_retail", valid=True,
        cost_price=cost, retail_price=retail, min_retail_price=min_lim,
        final_price=eff_retail, markup_type=0, markup_rate=0.0, markup_money=0.0,
        ldxp_add_type=3, initial_markup_rate=0.0,
    )


class ChannelError(RuntimeError):
    """渠道货架操作异常基类。"""


class ChannelValidationError(ChannelError):
    """本地参数预检未通过（Fail-Closed，不发起远程请求）。"""


class ChannelAuthError(ChannelError):
    """平台登录态 / Token 缺失或已失效（须告警并重新登录）。"""


class ChannelChallengeError(ChannelError):
    """命中平台瞬态风控 / 429 限流 / WAF / 人机验证（禁止误判为商品不存在）。"""


class ChannelNotFoundError(ChannelError):
    """目标商品、分类或卡密明确不存在或已删除。"""


class ChannelApiError(ChannelError):
    """平台返回的确定性业务拒绝错误。"""

    def __init__(self, code: Any, msg: str, *, path: str = "") -> None:
        self.code = code
        self.msg = str(msg or "unknown api error")
        self.path = str(path or "")
        prefix = f"[{self.path}] " if self.path else ""
        super().__init__(f"{prefix}API code={code}: {self.msg}")


class ChannelTransportError(ChannelError):
    """网络超时、连接中断、HTTP 5xx 或非合法 JSON 响应。"""


def normalize_channel_platform(platform: str) -> str:
    """规范化渠道平台标识（支持 16688/faka_16688、ldxp/wzyp）。"""
    key = str(platform or "").strip().lower()
    if key in ("16688", "faka_16688", "16688.com.cn"):
        return "faka_16688"
    if key in ("ldxp", "wzyp", "ldxp.cn", "wzyp.cn"):
        return "ldxp"
    raise ChannelValidationError(f"不支持的渠道平台标识: {platform!r}")


@dataclass(frozen=True)
class ChannelCategory:
    """统一店内商品分类模型。"""

    platform: str
    category_id: str
    name: str
    status: int = 1
    sort: int = 0
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChannelGoods:
    """统一线上商品快照模型。"""

    platform: str
    goods_id: str
    name: str
    price: float
    cost_price: float = 0.0
    status: int = 0  # 1=在售, 0=下架
    audit_status: Optional[int] = None
    category_id: str = ""
    image: str = ""
    stock_count: Optional[int] = None
    agent_status: int = 0
    agent_price: Optional[float] = None
    is_proxy: bool = False
    item_url: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def on_shelf(self) -> bool:
        return int(self.status) == 1


@dataclass
class ChannelGoodsSpec:
    """
    创建或更新渠道卡密商品的标准规格。
    默认 status=0（下架，Fail-Closed），须显式设 status=1 或调用上架接口才对外开售。
    """

    name: str
    price: float
    description: str = ""
    instruction: str = ""
    category_id: str = ""
    image: str = ""
    auto_cover_text: str = ""
    cost_price: float = 0.0
    status: int = 0
    sort: int = 0
    limit_quantity: int = 1
    warning_stock: int = 5
    delivery_order: int = 0
    fee_payer: int = -1
    agent_status: int = 0
    agent_price: float = 0.0
    agent_price2: float = 0.0
    agent_price3: float = 0.0
    agent_price_limit: float = 0.0
    source_category_id: int = 0
    remark: str = ""

    def validate(self, platform: str) -> None:
        """执行严格 Fail-Closed 本地预检，拒绝非法价格/状态/分销配置。"""
        plat = normalize_channel_platform(platform)
        title = str(self.name or "").strip()
        if not title:
            raise ChannelValidationError("商品标题不能为空")
        if len(title) > 255:
            raise ChannelValidationError("商品标题长度不能超过 255 个字符")

        try:
            price_val = float(self.price)
        except (TypeError, ValueError) as exc:
            raise ChannelValidationError(f"商品售价非法: {self.price!r}") from exc
        if not math.isfinite(price_val) or price_val < 0.02:
            raise ChannelValidationError("商品售价必须 >= 0.02 元")

        try:
            cost_val = float(self.cost_price)
        except (TypeError, ValueError) as exc:
            raise ChannelValidationError(f"成本价非法: {self.cost_price!r}") from exc
        if not math.isfinite(cost_val) or cost_val < 0:
            raise ChannelValidationError("成本价必须 >= 0")

        try:
            limit_val = int(self.limit_quantity)
        except (TypeError, ValueError) as exc:
            raise ChannelValidationError(f"起购数量非法: {self.limit_quantity!r}") from exc
        if limit_val < 1:
            raise ChannelValidationError("起购数量必须 >= 1")

        if self.status not in (0, 1):
            raise ChannelValidationError(f"商品上下架状态必须为 0 或 1，收到: {self.status!r}")

        if self.agent_status not in (0, 1):
            raise ChannelValidationError(f"代理状态必须为 0 或 1，收到: {self.agent_status!r}")

        if self.agent_status == 1:
            try:
                ap = float(self.agent_price)
            except (TypeError, ValueError) as exc:
                raise ChannelValidationError(f"代理价非法: {self.agent_price!r}") from exc
            if not math.isfinite(ap) or ap <= 0:
                raise ChannelValidationError("开启代理分销时代理价必须 > 0")
            if plat == "faka_16688" and int(self.source_category_id or 0) <= 0:
                raise ChannelValidationError("16688 开启代理分销时必须提供有效的平台货源分类 source_category_id (> 0)")

        if plat == "ldxp":
            cat_raw = str(self.category_id or "").strip()
            if not cat_raw:
                raise ChannelValidationError("链动小铺创建/更新商品必须提供有效的正整数分类 category_id")
            try:
                cat_int = int(cat_raw)
            except ValueError as exc:
                raise ChannelValidationError(f"链动小铺分类 ID 必须为正整数，收到: {cat_raw!r}") from exc
            if cat_int <= 0:
                raise ChannelValidationError(f"链动小铺分类 ID 必须 > 0，收到: {cat_int}")


@dataclass(frozen=True)
class ChannelStatusResult:
    """上下架操作及读回确认结果。"""

    platform: str
    goods_id: str
    status: int
    verified: bool = False
    msg: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChannelCardBatchResult:
    """批量补卡密操作结果。"""

    platform: str
    goods_id: str
    requested_count: int
    imported_count: Optional[int] = None
    duplicate_count: Optional[int] = None
    available_stock: Optional[int] = None
    msg: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChannelCardItem:
    """单条线上卡密记录。"""

    platform: str
    goods_id: str
    card_id: str
    content: str
    status_code: Optional[int] = None
    status_label: str = "unknown"
    first: bool = False
    order_no: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChannelCardStockPage:
    """卡密列表与库存统计分页结果。"""

    platform: str
    goods_id: str
    total: int
    unsold_count: Optional[int] = None
    sold_count: Optional[int] = None
    items: list[ChannelCardItem] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChannelHealthResult:
    """平台登录态与账号健康诊断结果（严禁包含敏感明文）。"""

    platform: str
    ok: bool
    merchant_id: str = ""
    auth_valid: bool = False
    detail: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChannelWalletOverview:
    """双平台统一的钱包余额与经营概览快照（只读，缺失字段如实留 None，绝不捏造 0）。"""

    platform: str
    available_money: Optional[float] = None
    freeze_money: Optional[float] = None
    deposit_money: Optional[float] = None
    today_amount: Optional[float] = None
    today_count: Optional[int] = None
    yesterday_amount: Optional[float] = None
    yesterday_count: Optional[int] = None
    pending_orders: int = 0
    pending_complaints: int = 0
    risk_count: int = 0
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChannelOrderItem:
    """双平台统一的平台成交订单记录（只读）。"""

    platform: str
    trade_no: str
    goods_id: str = ""
    goods_name: str = ""
    quantity: int = 1
    total_amount: float = 0.0
    cost_amount: Optional[float] = None
    profit_amount: Optional[float] = None
    refund_amount: float = 0.0
    status_code: Optional[int] = None
    status_label: str = ""
    is_proxy: bool = False
    contact: str = ""
    created_at: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChannelComplaintItem:
    """双平台统一的平台售后投诉记录（严格只读，绝不自动触发退款裁决）。"""

    platform: str
    complaint_no: str
    trade_no: str
    goods_name: str = ""
    reason: str = ""
    status_code: Optional[int] = None
    status_label: str = ""
    is_pending: bool = False
    amount: Optional[float] = None
    contact: str = ""
    created_at: str = ""
    expire_at: str = ""
    unread_count: int = 0
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChannelSupplyItem:
    """双平台货源广场实时可对接商品条目（只读采集快照）。"""

    platform: str
    goods_id: str
    name: str
    wholesale_price: Optional[float] = None
    retail_price: Optional[float] = None
    min_retail_price: Optional[float] = None
    stock_count: Optional[int] = None
    sales_count: Optional[int] = None
    goods_type: str = "card"
    delivery_label: str = "自动发卡"
    supplier_id: str = ""
    supplier_name: str = ""
    category_name: str = ""
    image: str = ""
    item_url: str = ""
    dock_page_url: str = ""
    linked: bool = False
    description: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChannelDockResult:
    """平台内生「一键对接铺货（加价自动代发）」执行及读回核验结果。"""

    platform: str
    ok: bool
    source_goods_id: str
    supplier_id: str = ""
    docked_goods_id: str = ""
    docked_goods_name: str = ""
    docked_price: Optional[float] = None
    docked_item_url: str = ""
    pending_approval: bool = False
    already_linked: bool = False
    msg: str = ""
    raw: dict[str, Any] = field(default_factory=dict)
