# -*- coding: utf-8 -*-
"""上游采购适配器统一抽象接口（所有平台向上暴露完全一致的方法与返回契约）。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Optional

from fulfillment.schema import BalanceResult, PurchaseResult, QuoteResult


def parse_float(value: Any) -> Optional[float]:
    """安全解析浮点数，失败返回 None（绝不静默伪造 0.0）。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    for prefix in ("¥", "￥", "$", "€", "£", "CNY", "USD", "RMB"):
        if text.upper().startswith(prefix):
            text = text[len(prefix) :].strip()
    try:
        return float(text)
    except ValueError:
        return None


def parse_int(value: Any) -> Optional[int]:
    """安全解析整数，失败返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


def format_cards_display_text(payload: Any) -> str:
    """将各上游形态各异的卡密/交付字段收敛为可读的纯文本。"""
    if payload is None:
        return ""
    if isinstance(payload, str):
        return payload.strip()
    if isinstance(payload, list):
        lines: list[str] = []
        for item in payload:
            part = format_cards_display_text(item)
            if part:
                lines.append(part)
        return "\n".join(lines).strip()
    if isinstance(payload, dict):
        # 优先识别常见卡密内容字段
        for key in ("secret", "card", "content", "code", "key", "card_secret", "card_info", "text", "delivery"):
            val = payload.get(key)
            if val not in (None, "", [], {}):
                card_no = str(payload.get("card_no") or payload.get("account") or "").strip()
                secret_str = format_cards_display_text(val)
                if card_no and card_no not in secret_str:
                    return f"卡号/账号: {card_no} | 卡密/密码: {secret_str}"
                return secret_str
        # 次选展开扁平键值对
        pairs = [
            f"{k}: {v}"
            for k, v in payload.items()
            if v not in (None, "", [], {}) and not str(k).startswith("_")
        ]
        return " | ".join(pairs).strip()
    return str(payload).strip()


class UpstreamAdapter(ABC):
    """
    单个货源平台的极简适配器基类。
    职责边界：
    - 只负责与自己对应的单一平台对话（询价、下单、查单、余额探测），并将响应统一翻译为标准契约；
    - 完全不知道“密钥、其他平台、优先级、前台展示”的存在。
    """

    adapter_type: str = ""
    display_name: str = ""
    supports_auto_buy: bool = False
    supports_catalog: bool = False
    requires_upstream_config: bool = True
    sku_hint: str = ""
    notes: str = ""
    config_fields: tuple[dict[str, Any], ...] = ()

    def __init__(
        self,
        upstream_id: str = "",
        config: Optional[dict[str, Any]] = None,
        *,
        store: Any = None,
    ) -> None:
        self.upstream_id = str(upstream_id or "").strip()
        self.config: dict[str, Any] = dict(config or {})
        self.store = store

    @abstractmethod
    def quote(self, remote_sku_id: str) -> QuoteResult:
        """实时查询单个上游 SKU 的可用性、库存、单价与币种。"""

    @abstractmethod
    def buy(
        self,
        remote_sku_id: str,
        request_id: str,
        buyer_input: Optional[dict[str, str]] = None,
        *,
        dry_run: bool = False,
    ) -> PurchaseResult:
        """
        采购 1 件商品，并严格按三态返回结果：
        - SUCCESS: 已确凿出货，display_text 可交付；
        - NOT_CHARGED: 确凿未扣款，允许引擎切换下一货源；
        - AMBIGUOUS: 结果不明/超时，严禁切换下一货源（防双花）。
        """

    @abstractmethod
    def query_order(
        self,
        *,
        upstream_order_id: str = "",
        request_id: str = "",
    ) -> PurchaseResult:
        """按上游订单号或我方幂等 request_id 反查已发起订单状态，用于超时补查。"""

    @abstractmethod
    def check_balance(self) -> BalanceResult:
        """检测该上游配置连通性及账户余额（或自有库存余量）。"""

    def list_catalog(self, *, keyword: str = "", limit: int = 100) -> dict[str, Any]:
        """只读拉取该供货商在售商品目录（价格/库存/货号）；不支持目录拉取的平台返回 supported=False。"""
        del keyword, limit
        return {
            "ok": False,
            "supported": False,
            "source_mode": "",
            "items": [],
            "total": 0,
            "message": "该供货商协议暂不支持自动拉取商品目录，请直接填写商品货号",
        }

    def inspect_sku(self, remote_sku_id: str) -> dict[str, Any]:
        """只读查询单个远程 SKU 的精准价格、实时库存与标准绑定货号。"""
        q = self.quote(remote_sku_id)
        return {
            "ok": bool(q.available or q.unit_price is not None),
            "available": q.available,
            "title": q.title,
            "unit_price": q.unit_price,
            "currency": q.currency,
            "stock": q.stock,
            "binding_sku": str(remote_sku_id or "").strip(),
            "error_code": q.error_code,
            "error_msg": q.error_msg,
        }

    @classmethod
    def metadata(cls) -> dict[str, Any]:
        """返回供工作台动态渲染表单与能力标识的元数据。"""
        return {
            "adapter_type": cls.adapter_type,
            "display_name": cls.display_name,
            "supports_auto_buy": cls.supports_auto_buy,
            "supports_catalog": cls.supports_catalog,
            "requires_upstream_config": cls.requires_upstream_config,
            "sku_hint": cls.sku_hint,
            "notes": cls.notes,
            "config_fields": [dict(f) for f in cls.config_fields],
        }
