# -*- coding: utf-8 -*-
"""双平台（16688 / 链动小铺）统一货架运维底座 `channels` 对外门面与工厂函数（SSOT）。"""
from __future__ import annotations

from typing import Any

from channels.base import (
    ChannelClient,
    CurlChromeTransport,
    MAX_BATCH_CARDS,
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
from channels.schema import (
    ChannelApiError,
    ChannelAuthError,
    ChannelCardBatchResult,
    ChannelCardItem,
    ChannelCardStockPage,
    ChannelCategory,
    ChannelChallengeError,
    ChannelError,
    ChannelGoods,
    ChannelGoodsSpec,
    ChannelHealthResult,
    ChannelNotFoundError,
    ChannelStatusResult,
    ChannelTransportError,
    ChannelValidationError,
    SUPPORTED_CHANNEL_PLATFORMS,
    normalize_channel_platform,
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
    "ChannelError",
    "ChannelGoods",
    "ChannelGoodsSpec",
    "ChannelHealthResult",
    "ChannelNotFoundError",
    "ChannelStatusResult",
    "ChannelTransportError",
    "ChannelValidationError",
    "CurlChromeTransport",
    "FAKA_16688_OPENAPI_DEFAULT_GATEWAY",
    "Faka16688MerchantChannel",
    "LdxpMerchantChannel",
    "MAX_BATCH_CARDS",
    "SUPPORTED_CHANNEL_PLATFORMS",
    "create_channel_client",
    "create_chrome_transport",
    "generate_redeem_codes",
    "normalize_channel_platform",
    "sanitize_card_lines",
    "sign_16688_openapi_params",
]
