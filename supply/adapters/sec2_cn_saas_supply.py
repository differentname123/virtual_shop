# -*- coding: utf-8 -*-
"""分区 2：国内 SaaS 寄售 / 供销广场 & 企业级数字权益 API 池适配器。"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from supply.base import BaseSourceAdapter, clean_text, parse_price_and_currency, stable_id, utc_now_iso
from supply.http_client import HttpResponse
from supply.protocols.diagnostic import CredentialOrProbeAdapter
from supply.registry import AdapterRegistry
from supply.schema import FetchStatus, SourceMeta, SupplyOffer

_SECTION = 2
_SECTION_NAME = "国内 SaaS 寄售 / 供销广场 & 企业级数字权益 API 池"


def _parse_qianxiquan_categories(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """抽取千禧券官网公开展示的数字权益品类（不含需登录后才可见的拿货折扣价）。"""
    soup = BeautifulSoup(resp.text, "lxml")
    offers: list[SupplyOffer] = []
    seen: set[str] = set()
    for el in soup.select("a, .item, .card, li"):
        txt = clean_text(el.get_text(" "), max_len=120)
        if not txt or len(txt) < 4 or len(txt) > 60:
            continue
        if any(k in txt for k in ("会员", "话费", "油卡", "礼品卡", "餐饮", "影音", "网盘", "星巴克", "肯德基", "美团")):
            if txt in seen:
                continue
            seen.add(txt)
            offers.append(
                adapter.make_offer(
                    external_id=stable_id("qxq", txt),
                    title=f"千禧券供应品类：{txt}",
                    fetched_at=now,
                    summary="官网公开展示品类（实时批发折扣需开通商户并预存 ¥500+）",
                    raw_category="数字权益供应",
                    category="digital_goods",
                    url=urljoin("https://www.qianxiquan.com", str(el.get("href") or "/")),
                )
            )
            if len(offers) >= 20:
                break
    return offers


def register_section2(registry: AdapterRegistry) -> None:
    """注册分区 2 全部适配器（20 个来源）。"""
    specs = [
        dict(
            source_id="wanmahui",
            display_name="万码惠 / 码速达 (wanmahui.com)",
            homepage="https://www.wanmahui.com",
            monetization_mode="resale_api",
            auth_fields=["app_key", "app_secret"],
            req="免费注册个人/商户账号进入「数卡供货中心」，并在开放平台 https://supplier-api.wanmahui.com/ 申请 app_key 与 app_secret。",
            notes="1000+ 商品，支持云卡库自动发货与闲管家/淘宝/抖店对接。",
        ),
        dict(
            source_id="bfsup",
            display_name="半方数卡 (b2b.bfsup.com)",
            homepage="https://b2b.bfsup.com",
            monetization_mode="resale_api",
            auth_fields=["app_key", "app_secret"],
            req="在 https://b2b.bfsup.com 免费注册并完成个人实名（永久免保证金），登录后台查看供应商比价与开放 API 密钥。",
            notes="纯 SPA 后台鉴权；引入平安银行资金监管，采购端永久免费。",
        ),
        dict(
            source_id="yiquanyi",
            display_name="亿权益 (shop.yiquanyi.com)",
            homepage="https://shop.yiquanyi.com",
            monetization_mode="resale_api",
            auth_fields=["api_key", "api_secret"],
            req="注册时邀请码点击「跳过」即可免费登录后台看 3200+ 商品，在 ucenter/account?type=Tab3 获取测试 API 密钥（高权限通常需执照）。",
            notes="官网 https://www.yiquanyi.com；商城端实测未登录 SPA 时存在 504/登录态约束。",
        ),
        dict(
            source_id="lcsup",
            display_name="乐辰数卡 (shop.lcsup.com)",
            homepage="https://shop.lcsup.com",
            monetization_mode="resale_api",
            auth_fields=["api_key", "api_secret"],
            req="在 https://shop.lcsup.com 注册并完成个人实名后登录商城看 6000+ 权益报价，在开发者后台领取免费 API 密钥。",
            notes="支持单张起批、API 直充/提卡与人工单采。",
        ),
        dict(
            source_id="yikequanyi",
            display_name="易客权益 (shop.yikequanyi.com)",
            homepage="https://shop.yikequanyi.com",
            monetization_mode="resale_api",
            auth_fields=["api_key", "api_secret"],
            req="在 https://shop.yikequanyi.com/login 注册并认证账号、预充余额后，进入开发者中心领取商品同步 API 密钥。",
            notes="基于 KSS 系统的 Vue SPA，未登录访客会被重定向到 /login。",
        ),
        dict(
            source_id="feedov",
            display_name="蜜蜂汇云 (feedov.cn)",
            homepage="https://www.feedov.cn",
            monetization_mode="resale_api",
            auth_fields=["api_key", "api_secret"],
            req="注意：实测 www.feedov.cn TLS 证书已过期导致严格 HTTPS 校验失败；须待站方续期证书后，个人 0 代理费实名入驻并从 Apifox 文档获取 API 密钥。",
            notes="旧域名 feedov.com 超时；当前 feedov.cn 证书过期，按安全规则不关闭 verify=True。",
        ),
        dict(
            source_id="qianxiquan",
            display_name="千禧券 (qianxiquan.com)",
            homepage="https://www.qianxiquan.com",
            monetization_mode="resale_api",
            auth_fields=["app_key", "app_secret"],
            req="个人可实名联系 400/微信客服开通商户并预存 ¥500 起解锁实时批发折扣与标准化 API（旧域名 client.qianxiquan.com DNS 已失效）。",
            notes="官网公开展示大类，实际拿货价与 API 须预存开通。",
            public_parser=_parse_qianxiquan_categories,
        ),
        dict(
            source_id="catfk",
            display_name="云猫寄售 (catfk.com)",
            homepage="https://catfk.com",
            monetization_mode="resale_manual",
            auth_fields=["cookie"],
            req="注意：www.catfk.com DNS 解析失败，须访问根域名 https://catfk.com；主定位为 1.8% 费率发卡收银 SaaS，分销/商户库存须注册登录后查看。",
            notes="不建议重仓压款，适合轻量发卡或对照查价。",
        ),
        dict(
            source_id="onepvf",
            display_name="轻舟寄售 (1pvf.com)",
            homepage="https://www.1pvf.com",
            monetization_mode="resale_manual",
            auth_fields=["cookie"],
            req="注册商户登录 https://www.1pvf.com 后台即可查看内嵌「代理/分销商品库」及商户 API 文档。",
            notes="定位为 SaaS 寄售收银 + 内嵌部分分销货源。",
        ),
        dict(
            source_id="kuaifaka",
            display_name="快发卡 (kuaifaka.com)",
            homepage="https://www.kuaifaka.com",
            monetization_mode="resale_manual",
            auth_fields=["cookie"],
            req="登录 https://www.kuaifaka.com 商户后台查看供货/寄售商品及商户 API。",
            notes="主打帮卖家收款发卡的 SaaS 平台。",
        ),
        dict(
            source_id="faka5188",
            display_name="数卡5188 (faka.com.cn)",
            homepage="https://www.faka.com.cn",
            monetization_mode="resale_manual",
            auth_fields=["cookie"],
            req="需登录 https://www.faka.com.cn 商户端查看分销/供货库。",
            notes="前端为 Vite SPA（仅返回极简壳）。",
        ),
        dict(
            source_id="qxwjs",
            display_name="千寻网寄售 (qxwjs.com)",
            homepage="https://www.qxwjs.com",
            monetization_mode="resale_manual",
            auth_fields=["cookie"],
            req="需登录 https://www.qxwjs.com 商户后台查看代理商品库与接口文档。",
            notes="与轻舟同系 SaaS 寄售界面。",
        ),
        dict(
            source_id="ali1688",
            display_name="1688 虚拟类目 (1688.com)",
            homepage="https://www.1688.com",
            monetization_mode="resale_manual",
            auth_fields=["cookie"],
            req="须个人买家账号登录 1688 网页/App 搜索「虚拟一件代发 / 卡密自动发货」并与实力商家旺旺询价；开放平台交易 API 须开发者权限审核。",
            notes="未登录搜索常触发滑块/登录拦截，不可自动化裸爬。",
        ),
        dict(
            source_id="chengquan",
            display_name="橙券 (chengquan.cn)",
            homepage="https://www.chengquan.cn",
            monetization_mode="resale_api",
            auth_fields=["app_id", "app_secret"],
            req="需个体工商户或企业营业执照注册审核通过后，开通 B2B OpenAPI 获取实时批发价与自动下单回调。",
            notes="企业级数字权益 API 池。",
        ),
        dict(
            source_id="ofcard",
            display_name="欧飞数卡 (ofcard.com)",
            homepage="https://ofcard.com",
            monetization_mode="resale_api",
            auth_fields=["userid", "userpws"],
            req="注意：实测 ofcard.com 与 www.ofcard.com 均存在 TLS 证书域名不匹配；同时欧飞面向企业/个体户商户审核开放 API。",
            notes="企业级数字权益 API 池；证书异常需向官方核对最新接口域名。",
        ),
        dict(
            source_id="quancangyun",
            display_name="券仓云 (quancangyun.com)",
            homepage="https://www.quancangyun.com",
            monetization_mode="resale_api",
            auth_fields=["app_id", "app_secret"],
            req="需个体户/企业营业执照注册商户审核通过后获取 B2B OpenAPI 密钥与实时报价。",
            notes="企业级数字权益 API 池。",
        ),
        dict(
            source_id="laohugua",
            display_name="老虎瓜 (laohugua.com)",
            homepage="https://www.laohugua.com",
            monetization_mode="resale_api",
            auth_fields=["app_id", "app_secret"],
            req="需个体户/企业营业执照注册审核通过后开通开放平台 API。",
            notes="企业级数字权益 API 池。",
        ),
        dict(
            source_id="kashangyun",
            display_name="卡商云 (kashangyun.com)",
            homepage="https://www.kashangyun.com",
            monetization_mode="resale_api",
            auth_fields=["app_id", "app_secret"],
            req="需企业/个体户资质注册商户并完成 API 对接审核。",
            notes="企业级数字权益 API 池。",
        ),
        dict(
            source_id="supcn",
            display_name="一卡通 (sup.cn)",
            homepage="https://www.sup.cn",
            monetization_mode="resale_api",
            auth_fields=["app_id", "app_secret"],
            req="需商户注册及个体户/企业资质审核后方能拉取实时商品池与下单。",
            notes="企业级数字权益 API 池。",
        ),
        dict(
            source_id="fulu",
            display_name="福禄开放平台 (fulu.com)",
            homepage="https://www.fulu.com",
            monetization_mode="resale_api",
            auth_fields=["app_key", "app_secret"],
            req="福禄官网对非浏览器 GET 返回 405/WAF，且正式接入须企业资质签约审核获取 OpenAPI AppKey。",
            notes="头部企业级数字权益供应商。",
        ),
    ]

    _CORE_CARDNET_POOLS = frozenset({"catfk", "onepvf", "kuaifaka", "faka5188", "qxwjs"})
    for s in specs:
        is_core = s["source_id"] in _CORE_CARDNET_POOLS
        registry.register(
            CredentialOrProbeAdapter(
                SourceMeta(
                    source_id=s["source_id"],
                    display_name=s["display_name"],
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=s["homepage"],
                    monetization_mode=s["monetization_mode"],
                    compliance_zone="compliant",
                    default_enabled=False,
                    value_tier="core_high_value" if is_core else "commodity_excluded",
                    exclusion_reason="" if is_core else "主营三网话费/餐饮代点/商超礼品卡/泛电商大路货（非稀缺高信息差虚拟品）",
                    requires_auth=True,
                    auth_fields=s["auth_fields"],
                    notes=s["notes"],
                ),
                requirements_to_unblock=s["req"],
                default_blocker_status=FetchStatus.AUTH_REQUIRED,
                public_parser=s.get("public_parser"),
            )
        )
