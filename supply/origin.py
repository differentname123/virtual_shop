# -*- coding: utf-8 -*-
"""Layer 1 真实底层平台与落地域名单一真源（SSOT）归一化模块。"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Optional
from urllib.parse import urlsplit

# 有序映射兼作工作台下拉筛选展示顺序
ORIGIN_PLATFORM_LABELS: dict[str, str] = {
    "ldxp": "链动小铺",
    "faka_16688": "16688卡网",
    "catfk": "云猫寄售",
    "qingzhou": "轻舟寄售",
    "acg_faka": "异次元发卡 (ACG-Faka)",
    "dujiao": "独角数卡 (Dujiao-Next)",
    "digiseller": "Digiseller 分销",
    "kmdian": "卡密小店",
    "direct": "原站直营",
    "independent": "独立自建站",
    "unknown": "聚合内链 / 底层未暴露",
}

ALLOWED_ORIGIN_PLATFORMS: frozenset[str] = frozenset(ORIGIN_PLATFORM_LABELS.keys())

# 发卡生态支持一键货源对接 / 共享店铺的底层平台（严格 Fail-Closed：仅收口已确认支持对接协议的平台）
FAKA_DOCK_ORIGIN_PLATFORMS: frozenset[str] = frozenset({
    "ldxp",
    "faka_16688",
    "catfk",
    "qingzhou",
    "acg_faka",
    "dujiao",
})

FAKA_DOCK_PLATFORM_HINTS: dict[str, str] = {
    "ldxp": "wzyp.cn / ldxp.cn",
    "faka_16688": "16688.store / 16688.com.cn",
    "catfk": "catfk.com",
    "qingzhou": "1pvf.com",
    "acg_faka": "ACG-Faka 共享店铺/API",
    "dujiao": "Dujiao-Next 上游分发API",
}

# 全仓库已注册 20 个聚合站 / 比价雷达来源 ID（仅当 source_id 命中此集合时才判定是否聚合内链并读取 specs 平台线索）
AGGREGATOR_SOURCE_IDS: frozenset[str] = frozenset({
    "openprice",
    "aiprice_club",
    "nine_aipay",
    "cardnav",
    "aiapiprice",
    "quanqusou",
    "aiguangchang",
    "pricememo",
    "kawanghub",
    "biwu_ai",
    "priceai_cc",
    "openprice_cc",
    "aihaotan",
    "mengzeshop",
    "kaquanjishi",
    "kaquanwang",
    "aibijia",
    "tokenprice",
    "gpuprice",
    "esims_io",
    "esimdb",
    "geopriced",
    "apppricelens",
    "eshop_prices",
    "allkeyshop",
    "isthereanydeal",
    "cheapshark",
})

AGGREGATOR_SELF_HOSTS: frozenset[str] = frozenset({
    "openprice.club",
    "aiprice.club",
    "9aipay.com",
    "cardnav.xyz",
    "aiapiprice.com",
    "quanqusou.com",
    "aiguangchang.cn",
    "ai.pricememo.cn",
    "kawanghub.com",
    "biwu.ai",
    "priceai.cc",
    "openprice.cc",
    "aihaotan.com",
    "compare.mengzeshop.com",
    "kaquanjishi.com",
    "kaquanwang.cn",
    "aibijia.org",
    "tokenprice.cc",
    "gpuprice.cn",
    "esims.io",
    "esimdb.com",
    "geopriced.com",
    "apppricelens.com",
    "eshop-prices.com",
    "allkeyshop.com",
    "isthereanydeal.com",
    "cheapshark.com",
})

# 精确域名后缀映射（绝不用子串匹配，防止把 jzai1688.com / catcard.uk 误判为 16688 / 云猫）
ORIGIN_HOST_PLATFORM_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("wzyp.cn", "ldxp.cn"), "ldxp"),
    (("16688.store", "16688.com.cn"), "faka_16688"),
    (("catfk.com",), "catfk"),
    (("1pvf.com",), "qingzhou"),
    (("kmdian.com",), "kmdian"),
    ((
        "123456787kelie.top", "zhanghao66.com", "onlyai.pro", "dalooai.com", "aisou.pro", "tehuio.com", "google7676.top",
        "tcc99.top", "web3chirou.com", "ai1hc.com", "ycloudshop.com", "ellaixshop.com", "dlswang.top", "yh-mo.xyz",
    ), "acg_faka"),
    ((
        "shop.qifeng-ai.com", "cccrad.uk", "ai.iq6.cn", "aixuvo.top", "xxxyan.cc",
        "gpt.vipagii.com", "zh.lalakunaozi.fun", "payforgpt.com", "hh681ai.vip", "llid.me",
        "goodyhop.com", "maihao.ai", "cdstools.shop", "card.dali2897.com", "xinghaopu.com", "linshou.me",
    ), "dujiao"),
    (("plati.market", "plati.ru", "ggsel.net", "ggsel.com", "wmcentre.net", "wmcentre.su", "digiseller.market"), "digiseller"),
)

ORIGIN_SOURCE_PLATFORM_MAP: dict[str, str] = {
    "kelie_faka": "acg_faka",
    "zhanghao66": "acg_faka",
    "onlyai": "acg_faka",
    "dalooai": "acg_faka",
    "aisou_pro": "acg_faka",
    "tehuio": "acg_faka",
    "yitai_ai": "acg_faka",
    "tcc99": "acg_faka",
    "web3chirou": "acg_faka",
    "ai1hc": "acg_faka",
    "ycloudshop": "acg_faka",
    "ellaixshop": "acg_faka",
    "dlswang": "acg_faka",
    "yh_mo": "acg_faka",
    "qifeng_ai": "dujiao",
    "cccrad": "dujiao",
    "ai_iq6": "dujiao",
    "aixuvo": "dujiao",
    "xxxyan": "dujiao",
    "vipagii": "dujiao",
    "lalakunaozi": "dujiao",
    "payforgpt": "dujiao",
    "hh681ai": "dujiao",
    "llid_me": "dujiao",
    "goodyhop": "dujiao",
    "maihao_ai": "dujiao",
    "cdstools": "dujiao",
    "dali2897": "dujiao",
    "xinghaopu": "dujiao",
    "linshou": "dujiao",
    "plati_market": "digiseller",
    "ggsel": "digiseller",
    "wmcentre": "digiseller",
    "ldxp": "ldxp",
    "faka_16688": "faka_16688",
    "catfk": "catfk",
}

_AGGREGATOR_SPECS_PLATFORM_ALIASES: dict[str, str] = {
    "链动小铺": "ldxp",
    "ldxp": "ldxp",
    "16688": "faka_16688",
    "鲸软16688": "faka_16688",
    "16688卡网": "faka_16688",
    "云猫寄售": "catfk",
    "云猫": "catfk",
    "catfk": "catfk",
    "轻舟寄售": "qingzhou",
    "卡密小店": "kmdian",
    "独角兽": "dujiao",
    "独角数卡": "dujiao",
    "dujiao": "dujiao",
    "dujiao-next": "dujiao",
    "异次元": "acg_faka",
    "acg-faka": "acg_faka",
    "acgfaka": "acg_faka",
}


def normalize_host(url: str) -> str:
    """提取小写主机名，仅剥离前导 www.，完整保留业务子域名（如 pay.ldxp.cn）。"""
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        host = (urlsplit(raw).hostname or "").strip().lower()
    except Exception:
        return ""
    return host.removeprefix("www.")


def _host_matches_suffix(host: str, suffix: str) -> bool:
    return host == suffix or host.endswith(f".{suffix}")


def _match_host_platform(host: str) -> str:
    if not host:
        return ""
    for suffixes, platform in ORIGIN_HOST_PLATFORM_RULES:
        if any(_host_matches_suffix(host, sfx) for sfx in suffixes):
            return platform
    return ""


def _match_aggregator_specs_platform(specs: Optional[Mapping[str, Any]]) -> str:
    """仅从聚合站显式标注的系统线索解析底层平台，忽略商品品牌字段（如 quanqusou.data_platform）。"""
    if not isinstance(specs, Mapping):
        return ""

    sys_key = str(specs.get("system_key") or "").strip().lower()
    sys_name = str(specs.get("system_name") or "").strip()
    if sys_key == "aiaimallss" or sys_name in ("独角兽", "独角数卡"):
        return "dujiao"

    raw_plat = str(specs.get("platform") or "").strip()
    if raw_plat:
        prefix = raw_plat.split("/", 1)[0].strip().lower()
        if prefix in _AGGREGATOR_SPECS_PLATFORM_ALIASES:
            return _AGGREGATOR_SPECS_PLATFORM_ALIASES[prefix]
    return ""


def resolve_offer_origin(
    *,
    source_id: str,
    url: str = "",
    specs: Optional[Mapping[str, Any]] = None,
    default_origin_platform: str = "",
) -> tuple[str, str]:
    """统一推导报价的真实底层平台枚举与落地主域名 -> (origin_platform, origin_domain)。"""
    sid = (source_id or "").strip().lower()
    host = normalize_host(url)
    default_plat = (default_origin_platform or "").strip().lower()

    if sid in AGGREGATOR_SOURCE_IDS:
        is_self = (not host) or any(_host_matches_suffix(host, h) for h in AGGREGATOR_SELF_HOSTS)
        if is_self:
            # 聚合站隐藏真实跳转外链时，origin_domain 严格留空，绝不拿聚合域顶替卖家域
            spec_plat = _match_aggregator_specs_platform(specs)
            return (spec_plat or "unknown", "")

        host_plat = _match_host_platform(host)
        if host_plat:
            return (host_plat, host)
        spec_plat = _match_aggregator_specs_platform(specs)
        if spec_plat:
            return (spec_plat, host)
        return ("independent", host)

    if default_plat in ALLOWED_ORIGIN_PLATFORMS:
        return (default_plat, host)
    if sid in ORIGIN_SOURCE_PLATFORM_MAP:
        return (ORIGIN_SOURCE_PLATFORM_MAP[sid], host)
    host_plat = _match_host_platform(host)
    if host_plat:
        return (host_plat, host)
    return ("direct", host)
