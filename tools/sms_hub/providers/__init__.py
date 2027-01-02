# -*- coding: utf-8 -*-
"""全部 8 家上游接码适配器注册入口。"""
from __future__ import annotations

from ..config import HubConfig
from .base import BaseSmsProvider
from .fivesim import FiveSimProvider
from .grizzlysms import GrizzlySmsProvider
from .hero_sms import HeroSmsProvider
from .msg688 import Msg688Provider
from .nonvoip import NonVoipProvider
from .redline import RedlineProvider
from .smspool import SmsPoolProvider
from .textverified import TextVerifiedProvider

PROVIDER_CLASSES: dict[str, type[BaseSmsProvider]] = {
    "hero_sms": HeroSmsProvider,
    "5sim": FiveSimProvider,
    "smspool": SmsPoolProvider,
    "textverified": TextVerifiedProvider,
    "nonvoip": NonVoipProvider,
    "grizzlysms": GrizzlySmsProvider,
    "redline": RedlineProvider,
    "msg688": Msg688Provider,
}


def build_all_providers(hub_cfg: HubConfig) -> dict[str, BaseSmsProvider]:
    """根据配置实例化全部 8 家上游适配器（单一权威入口）。"""
    out: dict[str, BaseSmsProvider] = {}
    for pid, cls in PROVIDER_CLASSES.items():
        acfg = hub_cfg.get_provider(pid)
        out[pid] = cls(hub_cfg, acfg)
    return out


__all__ = [
    "BaseSmsProvider",
    "PROVIDER_CLASSES",
    "build_all_providers",
    "HeroSmsProvider",
    "FiveSimProvider",
    "SmsPoolProvider",
    "TextVerifiedProvider",
    "NonVoipProvider",
    "GrizzlySmsProvider",
    "RedlineProvider",
    "Msg688Provider",
]
