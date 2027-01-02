# -*- coding: utf-8 -*-
"""双平台（16688 / 链动小铺）统一货架运维底座 `channels` 对外门面与工厂函数（SSOT）。"""
from __future__ import annotations

from typing import Any

from channels.base import (
    ChannelClient,
    MAX_BATCH_CARDS,
    PooledChromeTransport,
    create_chrome_transport,
    generate_redeem_codes,
    sanitize_card_lines,
)
from channels.faka_16688_merchant import (
    FAKA_16688_OPENAPI_DEFAULT_GATEWAY,
    Faka16688MerchantChannel,
    sign_16688_openapi_params,
)
from channels.ldxp_merchant import LdxpMerchantChannel
from channels.registry import (
    CHANNEL_PLATFORM_SPECS,
    create_channel_client_for_account,
    detect_channel_platform_from_url,
    extract_account_credentials_headless,
    list_supported_channel_platforms,
    resolve_account_profile_dir,
    run_account_interactive_login,
    sanitize_account_id,
)
from channels.schema import (
    ChannelApiError,
    ChannelAuthError,
    ChannelCardBatchResult,
    ChannelCardItem,
    ChannelCardStockPage,
    ChannelCategory,
    ChannelChallengeError,
    ChannelComplaintItem,
    ChannelDockResult,
    ChannelError,
    ChannelGoods,
    ChannelGoodsSpec,
    ChannelHealthResult,
    ChannelNotFoundError,
    ChannelOrderItem,
    ChannelStatusResult,
    ChannelSupplyItem,
    ChannelTransportError,
    ChannelValidationError,
    ChannelWalletOverview,
    PROXY_PRICING_MODES,
    ProxyPricingResolution,
    SUPPORTED_CHANNEL_PLATFORMS,
    normalize_channel_platform,
    normalize_proxy_pricing_mode,
    resolve_proxy_pricing,
)


def create_channel_client(platform: str, **kwargs: Any) -> ChannelClient:
    """根据平台标识构造对应的统一货架运维客户端实例。"""
    plat = normalize_channel_platform(platform)
    if plat == "faka_16688":
        return Faka16688MerchantChannel(**kwargs)
    return LdxpMerchantChannel(**kwargs)


__all__ = [
    "ChannelApiError",
    "ChannelAuthError",
    "ChannelCardBatchResult",
    "ChannelCardItem",
    "ChannelCardStockPage",
    "ChannelCategory",
    "ChannelChallengeError",
    "ChannelClient",
    "ChannelComplaintItem",
    "ChannelDockResult",
    "ChannelError",
    "ChannelGoods",
    "ChannelGoodsSpec",
    "ChannelHealthResult",
    "ChannelNotFoundError",
    "ChannelOrderItem",
    "ChannelStatusResult",
    "ChannelSupplyItem",
    "ChannelTransportError",
    "ChannelValidationError",
    "ChannelWalletOverview",
    "FAKA_16688_OPENAPI_DEFAULT_GATEWAY",
    "Faka16688MerchantChannel",
    "LdxpMerchantChannel",
    "MAX_BATCH_CARDS",
    "PROXY_PRICING_MODES",
    "PooledChromeTransport",
    "ProxyPricingResolution",
    "SUPPORTED_CHANNEL_PLATFORMS",
    "CHANNEL_PLATFORM_SPECS",
    "create_channel_client",
    "create_channel_client_for_account",
    "create_chrome_transport",
    "detect_channel_platform_from_url",
    "extract_account_credentials_headless",
    "generate_redeem_codes",
    "list_supported_channel_platforms",
    "normalize_channel_platform",
    "normalize_proxy_pricing_mode",
    "resolve_account_profile_dir",
    "resolve_proxy_pricing",
    "run_account_interactive_login",
    "sanitize_account_id",
    "sanitize_card_lines",
    "sign_16688_openapi_params",
]
