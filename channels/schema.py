# -*- coding: utf-8 -*-
"""双平台（16688 / 链动小铺）统一货架操作数据契约与故障域异常体系（SSOT）。"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Optional

SUPPORTED_CHANNEL_PLATFORMS = ("faka_16688", "ldxp")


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
