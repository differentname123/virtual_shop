# -*- coding: utf-8 -*-
"""统一上游接码抽象基类。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..config import HubConfig, ProviderAccountConfig
from ..http_transport import PooledHttpTransport
from ..models import (
    MarketQuote,
    NotSupportedError,
    ProviderBalance,
    ProviderCapability,
    ProviderError,
    SmsOrder,
    SmsPollResult,
)


class BaseSmsProvider(ABC):
    """所有接码上游适配器必须实现的统一边界契约。"""

    capability: ProviderCapability

    def __init__(self, hub_cfg: HubConfig, account_cfg: ProviderAccountConfig) -> None:
        self.hub_cfg = hub_cfg
        self.account_cfg = account_cfg
        self.transport: PooledHttpTransport | None = None

    @property
    def provider_id(self) -> str:
        return self.capability.provider_id

    @property
    def is_key_configured(self) -> bool:
        return bool(self.account_cfg.api_key)

    def _require_key(self) -> str:
        if not self.account_cfg.api_key:
            raise ProviderError(self.provider_id, "NO_API_KEY", f"尚未配置 {self.capability.display_name} API Key")
        return self.account_cfg.api_key

    def close(self) -> None:
        if self.transport is not None:
            self.transport.close()

    @abstractmethod
    def get_balance(self) -> ProviderBalance:
        """只读：查询上游实时余额与状态。"""

    @abstractmethod
    def fetch_quotes(self, canonical_app: str) -> list[MarketQuote]:
        """只读：拉取指定标准业务在该上游的实时报价、库存与官方成功率（如有）。"""

    @abstractmethod
    def buy_number(
        self,
        canonical_app: str,
        *,
        country_code: str,
        operator_or_tier: str = "",
        max_price_cny: float | None = None,
        extra: dict[str, Any] | None = None,
    ) -> SmsOrder:
        """写入（付费）：向该上游申请一个号码。调用方必须显式发起，严禁静默批量探测。"""

    @abstractmethod
    def poll_code(self, order: SmsOrder) -> SmsPollResult:
        """只读：查询订单当前状态与短信验证码（code 必须为纯文本保留前导零）。"""

    def cancel_order(self, order: SmsOrder) -> bool:
        """取消订单并退回余额；不支持退款的上游（如 msg688）默认 Fail-Closed 抛出 NotSupportedError。"""
        raise NotSupportedError(self.provider_id, f"{self.capability.display_name} 不支持取消退款")

    def finish_order(self, order: SmsOrder) -> bool:
        """标记订单完成（可选，部分上游收到码后自动完成）。"""
        return True

    def request_reuse(self, order: SmsOrder) -> bool:
        """同号再次接收验证码（仅部分上游支持，不支持时 Fail-Closed）。"""
        raise NotSupportedError(self.provider_id, f"{self.capability.display_name} 不支持同号复收")
