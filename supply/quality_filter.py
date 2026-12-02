# -*- coding: utf-8 -*-
"""高竞争力选品与纯净度统一闸门（SSOT）：剔除日常日用消费品、引流教程、占位模板与无价条目。"""
from __future__ import annotations

import re

from supply.schema import SupplyOffer

# 过滤理由：未渲染的前端模板/测试商品/占位补差价并非真实可售商品，入库会直接污染前端展示与低价排序。
_TEMPLATE_OR_TEST_RE = re.compile(
    r"\{\{|\}\}|unknown\s*\(0gb\)|测试商品|测试预定|请勿拍|拍错不退占位|补差价|0\.01\s*元?\s*占位",
    re.I,
)

# 过滤理由：第三方卡网中常见 ¥0.01~¥0.10 的“免费领取教程/方法/资料/引流”商品并非真实交付商品，会拉低最低价口径失真。
_BAIT_TUTORIAL_RE = re.compile(r"教程|课程|方法|引流|资料|免费领取|教学视频|攻略", re.I)

# 过滤理由（BLUEPRINT.md 第三、八节）：聚焦强信息差/高性价比的 AI、软件、云/代理/接码/游戏/PLR 等虚拟品，
# 严禁混入可乐、咖啡、奶茶、快餐外卖、水电话费、普通商超与大众零售电商等日常大路货。
_EVERYDAY_COMMODITY_RE = re.compile(
    r"(?:可乐|雪碧|芬达|奶茶|咖啡|瑞幸|luckin|星巴克|starbucks|库迪|霸王茶姬|喜茶|奈雪|蜜雪冰城|"
    r"肯德基|kfc|麦当劳|mcdonald|汉堡王|burger\s*king|必胜客|pizza\s*hut|华莱士|塔斯汀|"
    r"外卖|美团|饿了么|盒马|山姆|walmart|target|tesco|carrefour|costco|ikea|sephora|"
    r"uber\s*eats|doordash|deliveroo|just\s*eat|grabfood|flipkart|"
    r"话费|三网|电费|水费|燃气费|加油卡|中石化|中石油|瓶盖|矿泉水|农夫山泉|超市|"
    r"淘宝|京东e卡|京东购物|拼多多|唯品会|天猫超市|苏宁|zara|h&m|nike|adidas|grocery|supermarket|"
    r"tire\s*discounters|automotive|pharmacy|department\s*store|"
    r"amazon\.[a-z.]{2,6}|amazon\s+shopping)",
    re.I,
)

# 白名单纠偏：部分名称含“咖啡/可乐”但实为已知软件或 AI 工具的情况极少；同时明确保护数字平台关键词
_DIGITAL_CORE_ALLOW_RE = re.compile(
    r"(?:chatgpt|openai|claude|anthropic|gemini|grok|cursor|perplexity|midjourney|sora|antigravity|"
    r"netflix|spotify|youtube|disney|steam|playstation|xbox|nintendo|roblox|apple|google\s*play|"
    r"esim|proxy|vps|ssl|domain|github|jetbrains|office\s*365|adobe)",
    re.I,
)


def is_everyday_commodity(title: str, raw_category: str = "") -> bool:
    """判定是否为应剔除的日常消费品/食品饮料/常规电商/话费类大路货。"""
    text = f"{title} {raw_category}".strip()
    if not text:
        return False
    if _EVERYDAY_COMMODITY_RE.search(text):
        # 仅当同时明确属于核心数字平台（例如 Apple / Steam）且误命中时放行；对 Amazon 零售卡、餐饮咖啡等一律剔除
        if "amazon" in text.lower():
            return True
        if not _DIGITAL_CORE_ALLOW_RE.search(text):
            return True
    return False


def filter_competitive_offers(
    offers: list[SupplyOffer],
    *,
    allow_zero_price: bool = False,
) -> tuple[list[SupplyOffer], int]:
    """
    统一清洗并筛选“有明确价格 + 真实可售 + 高信息差虚拟品”条目。
    返回 (保留列表, 被剔除条目数)。
    """
    kept: list[SupplyOffer] = []
    dropped = 0
    for offer in offers:
        title = offer.title or ""
        if _TEMPLATE_OR_TEST_RE.search(title):
            dropped += 1
            continue

        # 无数值价格无法进入跨源价格竞争力对比（直接剔除，宁缺毋滥）
        if offer.price is None:
            dropped += 1
            continue

        if offer.price <= 0 and not allow_zero_price:
            dropped += 1
            continue

        # 剔除 ≤0.1 元的教程/引流假低价
        if offer.currency == "CNY" and offer.price <= 0.1 and _BAIT_TUTORIAL_RE.search(title):
            dropped += 1
            continue

        if is_everyday_commodity(title, offer.raw_category):
            dropped += 1
            continue

        kept.append(offer)
    return (kept, dropped)
