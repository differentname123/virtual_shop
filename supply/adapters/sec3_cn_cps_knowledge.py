# -*- coding: utf-8 -*-
"""分区 3：国内 0 门槛 CPS 联盟、网盘拉新 & 知识/课程/查重分销适配器。"""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from supply.base import BaseSourceAdapter, clean_text, parse_price_and_currency, stable_id, utc_now_iso
from supply.http_client import HttpResponse, SupplyHttpClient
from supply.protocols.diagnostic import CredentialOrProbeAdapter
from supply.registry import AdapterRegistry
from supply.schema import FetchStatus, SourceFetchResult, SourceMeta, SupplyOffer

_SECTION = 3
_SECTION_NAME = "国内 CPS 联盟、网盘拉新与知识付费分销"


def _fetch_jutuike_api(adapter: BaseSourceAdapter, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
    """使用用户配置的聚推客 apikey 调用真实官方 `POST https://api.jutuike.com/union/act`。"""
    now = utc_now_iso()
    api_key = str(config.get("api_key") or "").strip()
    offers: list[SupplyOffer] = []
    # 官方 /union/act 按页拉取活动列表（限 5 页内防止超调）
    last_status = None
    for page in range(1, 6):
        resp = client.post(
            "https://api.jutuike.com/union/act",
            json_body={"apikey": api_key, "page": page, "pageSize": 50},
        )
        last_status = resp.status_code or last_status
        if not resp.ok:
            return adapter.result_from_http_failure(resp, method="json_api")
        try:
            payload = json.loads(resp.text)
        except Exception as exc:
            return adapter.make_result(
                status=FetchStatus.ERROR,
                method="json_api",
                http_status=resp.status_code,
                blocker_type="invalid_json",
                blocker_detail=f"聚推客返回非 JSON: {exc}",
            )
        if payload.get("code") not in (1, 200, 0) and not payload.get("data"):
            return adapter.make_result(
                status=FetchStatus.AUTH_REQUIRED,
                method="json_api",
                http_status=resp.status_code,
                blocker_type="api_auth_error",
                blocker_detail=f"聚推客 API 返回错误: {clean_text(payload.get('msg') or payload)}",
                requirements_to_unblock="检查 config.local.json -> supply.sources.jutuike.api_key 是否有效。",
            )
        data = payload.get("data")
        items = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        if not items:
            break
        for act in items:
            if not isinstance(act, dict):
                continue
            title = clean_text(act.get("act_name") or act.get("name") or "")
            act_id = str(act.get("act_id") or act.get("id") or "")
            if not title or not act_id:
                continue
            offers.append(
                adapter.make_offer(
                    external_id=act_id,
                    title=title,
                    fetched_at=now,
                    summary=clean_text(act.get("desc") or f"佣金率: {act.get('commission_rate', '-')}"),
                    raw_category=clean_text(act.get("cate_name") or "生活券CPS"),
                    category="cps_promo",
                    in_stock=True,
                    delivery_mode="cps_redirect",
                    url=str(act.get("h5") or act.get("long_h5") or "https://www.jutuike.com"),
                    cover=str(act.get("img") or ""),
                    specs={
                        "act_id": act_id,
                        "commission_rate": act.get("commission_rate"),
                        "start_date": act.get("start_date"),
                        "end_date": act.get("end_date"),
                    },
                )
            )
        if len(items) < 50:
            break

    return adapter.make_result(
        status=FetchStatus.OK if offers else FetchStatus.NO_PUBLIC_CATALOG,
        offers=offers,
        is_complete_snapshot=bool(offers),
        method="json_api",
        http_status=last_status,
        data_quality_notes=f"通过聚推客 /union/act 获取 {len(offers)} 条实时 CPS 活动",
        fetched_at=now,
    )


def _fetch_haojingke_api(adapter: BaseSourceAdapter, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
    """使用蚂蚁星球(好京客) apikey 调用开放网关拉取精选推广商品。"""
    now = utc_now_iso()
    api_key = str(config.get("api_key") or "").strip()
    resp = client.get(
        "https://api-gw.haojingke.com/index.php/v1/api/jd/goodslist",
        params={"apikey": api_key, "pageindex": 1, "pagesize": 50},
    )
    if not resp.ok:
        return adapter.result_from_http_failure(resp, method="json_api")
    try:
        payload = json.loads(resp.text)
    except Exception as exc:
        return adapter.make_result(
            status=FetchStatus.ERROR,
            method="json_api",
            http_status=resp.status_code,
            blocker_type="invalid_json",
            blocker_detail=f"蚂蚁星球返回非 JSON: {exc}",
        )
    data = payload.get("data")
    items = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
    if not items:
        return adapter.make_result(
            status=FetchStatus.AUTH_REQUIRED,
            method="json_api",
            http_status=resp.status_code,
            blocker_type="api_auth_error",
            blocker_detail=f"蚂蚁星球接口未返回商品列表: {clean_text(payload.get('message') or payload.get('msg') or '')}",
            requirements_to_unblock="确认 config.local.json -> supply.sources.haojingke.api_key 有效且已在后台完成京东/淘宝授权。",
        )
    offers: list[SupplyOffer] = []
    for g in items:
        if not isinstance(g, dict):
            continue
        gid = str(g.get("goods_id") or g.get("skuId") or "")
        title = clean_text(g.get("goods_name") or g.get("skuName") or "")
        if not gid or not title:
            continue
        p_val, _, cur, p_text = parse_price_and_currency(g.get("price_after") or g.get("wlPrice"), default_currency="CNY")
        offers.append(
            adapter.make_offer(
                external_id=gid,
                title=title,
                fetched_at=now,
                summary=f"佣金: {g.get('commissionshare', '-')}% | 券额: {g.get('discount', '-')}",
                raw_category=clean_text(g.get("cname") or "电商CPS"),
                category="cps_promo",
                price=p_val,
                price_text=p_text,
                currency=cur,
                in_stock=True,
                delivery_mode="cps_redirect",
                url=str(g.get("material_url") or "https://www.haojingke.com"),
                cover=str(g.get("picurl") or ""),
                specs={"commission_share": g.get("commissionshare"), "coupon_discount": g.get("discount")},
            )
        )
    return adapter.make_result(
        status=FetchStatus.OK,
        offers=offers,
        is_complete_snapshot=False,
        method="json_api",
        http_status=resp.status_code,
        data_quality_notes=f"通过蚂蚁星球 API 拉取 {len(offers)} 条精选 CPS 商品",
        fetched_at=now,
    )


def _fetch_mbd_showcase(adapter: BaseSourceAdapter, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
    """面包多（mbd.pub）：抓取公开展示接口 `https://x.mbd.pub/api/landing_show` 创作者代表作及详情页价格。"""
    now = utc_now_iso()
    resp = client.get("https://x.mbd.pub/api/landing_show", auto_proxy_fallback=True)
    if not resp.ok:
        return adapter.result_from_http_failure(resp, method="json_api")
    try:
        payload = json.loads(resp.text)
    except Exception as exc:
        return adapter.make_result(
            status=FetchStatus.ERROR,
            method="json_api",
            http_status=resp.status_code,
            blocker_type="invalid_json",
            blocker_detail=f"x.mbd.pub/api/landing_show 解析失败: {exc}",
        )
    creators = payload.get("result") or []
    offers: list[SupplyOffer] = []
    for cr in creators:
        if not isinstance(cr, dict):
            continue
        author = clean_text(cr.get("name") or "")
        tag = clean_text(cr.get("tag1") or "")
        sold = cr.get("sold")
        for prod in cr.get("products") or []:
            if not isinstance(prod, dict):
                continue
            pid = str(prod.get("id") or "")
            ptitle = clean_text(prod.get("name") or "")
            urlkey = str(prod.get("urlkey") or "").strip()
            if not pid or not ptitle:
                continue
            item_url = f"https://mbd.pub/o/bread/{urlkey}" if urlkey else "https://mbd.pub"
            offers.append(
                adapter.make_offer(
                    external_id=pid,
                    title=ptitle,
                    fetched_at=now,
                    summary=f"作者: {author} ({tag}) | 作者总销量: {sold or '-'} | 自定义分销最高 20%~50%",
                    raw_category="创作者数字作品",
                    category="knowledge_course",
                    delivery_mode="cps_redirect",
                    url=item_url,
                    cover=str(prod.get("pic") or ""),
                    shop_name=author,
                    tags=[t for t in (tag, "面包多精选") if t],
                    specs={"author_sold": sold, "author_on_sale": cr.get("on_sale"), "urlkey": urlkey},
                )
            )
    return adapter.make_result(
        status=FetchStatus.PARTIAL if offers else FetchStatus.NO_PUBLIC_CATALOG,
        offers=offers,
        is_complete_snapshot=False,
        method="json_api",
        used_proxy=resp.used_proxy,
        http_status=resp.status_code,
        requirements_to_unblock="面包多无全站公开选品库 API；完整分销品需在创作者主页/分销市场登录或按作品页逐个采集。",
        data_quality_notes=f"通过公开接口 x.mbd.pub/api/landing_show 获取 {len(offers)} 个首页精选创作者数字作品（样本展示）",
        fetched_at=now,
    )


def _parse_htknow_or_paperyy(adapter: BaseSourceAdapter, resp: HttpResponse, now: str) -> list[SupplyOffer]:
    """抽取海豚知道官网资费版本或 PaperYY 免费/付费查重服务说明。"""
    soup = BeautifulSoup(resp.text, "lxml")
    offers: list[SupplyOffer] = []
    if adapter.meta.source_id == "paperyy":
        for card in soup.select(".card, .item, .service-item, .box, li"):
            txt = clean_text(card.get_text(" "), max_len=240)
            if not txt or len(txt) < 10 or len(txt) > 180:
                continue
            if any(k in txt for k in ("查重", "降重", "AIGC", "润色")) and any(k in txt for k in ("免费", "元", "¥", "篇")):
                heading = card.find(["h2", "h3", "h4", "strong", "span"])
                title = clean_text(heading.get_text(" ") if heading else txt[:30], max_len=60)
                pv, _, cur, pt = parse_price_and_currency(txt, default_currency="CNY")
                ext_id = stable_id("paperyy", title)
                if any(o.external_id == ext_id for o in offers):
                    continue
                offers.append(
                    adapter.make_offer(
                        external_id=ext_id,
                        title=f"PaperYY - {title}",
                        fetched_at=now,
                        summary=txt,
                        raw_category="论文查重与AIGC检测",
                        category="api_tool",
                        price=pv,
                        price_text=pt or ("免费" if "免费" in txt else ""),
                        currency=cur or ("CNY" if "免费" in txt else ""),
                        in_stock=True,
                        url="https://www.paperyy.com",
                    )
                )
                if len(offers) >= 8:
                    break
    return offers


class MbdAdapter(BaseSourceAdapter):
    """面包多（mbd.pub）公开精选作品展示适配器。"""

    meta = SourceMeta(
        source_id="mbd",
        display_name="面包多 (mbd.pub)",
        section=_SECTION,
        section_name=_SECTION_NAME,
        homepage="https://mbd.pub",
        monetization_mode="cps_affiliate",
        compliance_zone="compliant",
        default_enabled=False,
        value_tier="commodity_excluded",
        exclusion_reason="大众创作者数字作品展示且公开接口无商品价格，非高性价比稀缺源",
        notes="创作者数字作品自定义 20%~50% CPS 分销。",
    )

    def fetch(self, client: SupplyHttpClient, config: dict[str, Any]) -> SourceFetchResult:
        return _fetch_mbd_showcase(self, client, config)


def register_section3(registry: AdapterRegistry) -> None:
    """注册分区 3 全部适配器（23 个来源）。"""
    # 1. 0门槛个人开放 API CPS 平台（已预留真实认证接口调用）
    registry.register(
        CredentialOrProbeAdapter(
            SourceMeta(
                source_id="jutuike",
                display_name="聚推客联盟 (jutuike.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://www.jutuike.com",
                monetization_mode="cps_affiliate",
                compliance_zone="compliant",
                default_enabled=False,
                value_tier="commodity_excluded",
                exclusion_reason="主营美团/饿了么外卖、日常电商返利优惠券（BLUEPRINT.md 明确排除的红海大路货）",
                requires_auth=True,
                auth_fields=["api_key"],
                notes="0 门槛无需邀请码/执照；个人微信扫码注册领 apikey 即可通过 POST /union/act 拉取美团/饿了么/电影/餐饮 CPS。",
            ),
            requirements_to_unblock="微信扫码免费注册 https://www.jutuike.com 获取 apikey，写入 config.local.json -> supply.sources.jutuike.api_key。",
            credential_fetcher=_fetch_jutuike_api,
        )
    )
    registry.register(
        CredentialOrProbeAdapter(
            SourceMeta(
                source_id="haojingke",
                display_name="蚂蚁星球 / 好京客 (haojingke.com)",
                section=_SECTION,
                section_name=_SECTION_NAME,
                homepage="https://www.haojingke.com",
                monetization_mode="cps_affiliate",
                compliance_zone="compliant",
                default_enabled=False,
                value_tier="commodity_excluded",
                exclusion_reason="主营美团/饿了么外卖、日常电商返利优惠券（BLUEPRINT.md 明确排除的红海大路货）",
                requires_auth=True,
                auth_fields=["api_key"],
                notes="个人手机号免邀请码注册，开放平台免费领 1 个 apikey；需配合淘宝/京东联盟授权。",
            ),
            requirements_to_unblock="手机号注册 https://www.haojingke.com 并在开放平台领取 apikey，写入 config.local.json -> supply.sources.haojingke.api_key。",
            credential_fetcher=_fetch_haojingke_api,
        )
    )

    # 2. 面包多（可拿公开精选作品）
    registry.register(MbdAdapter())

    # 3. 其余国内 CPS / 网盘拉新 / 知识平台
    other_specs = [
        ("yzcps", "云瞻开放平台 (yzcps.cn)", "https://yzcps.cn", "cps_affiliate", ["api_key"],
         "通过官方免求人入口 https://pub.yunzhanxinxi.com/login?inviteId=29 注册获取 apikey。", "覆盖霸王餐/电影/点餐/外卖/拉新。", None),
        ("dataoke", "大淘客 (dataoke.com)", "https://www.dataoke.com", "cps_affiliate", ["app_key", "app_secret"],
         "注册大淘客账号并完成淘宝联盟媒体备案后申请 /kfpt/openapi.html AppKey/AppSecret（其 /qlist/ 接口实测返回 502/需登录态）。", "淘客选品库。", None),
        ("tuiquanke", "推券客 (tuiquanke.com)", "https://www.tuiquanke.com", "cps_affiliate", ["api_key"],
         "注册推券客并绑定淘宝联盟 PID 获取开放 API 密钥。", "淘客 CPS 选品库。", None),
        ("alimama", "淘宝联盟 (pub.alimama.com)", "https://pub.alimama.com", "cps_affiliate", ["app_key", "app_secret"],
         "个人身份证+淘宝号注册阿里妈妈并创建推广位/应用，审核通过后调用官方淘宝客 OpenAPI。", "全站带佣商品；平台代扣个税。", None),
        ("jd_union", "京东联盟 (union.jd.com)", "https://union.jd.com", "cps_affiliate", ["app_key", "app_secret"],
         "个人京东号实名注册京东联盟并创建应用密钥调用 jd.union.open.*。", "京东全站虚拟/实物 CPS。", None),
        ("pdd_jinbao", "多多进宝 (jinbao.pinduoduo.com)", "https://jinbao.pinduoduo.com", "cps_affiliate", ["client_id", "client_secret"],
         "注册多多进宝与拼多多开放平台应用获取 client_id/client_secret。", "拼多多 CPS（注意虚拟卡券风控）。", None),
        ("rentuibang", "任推邦 (rentuibang.app)", "https://rentuibang.app", "cps_affiliate", ["cookie"],
         "需下载 App 使用官方邀请码 100001 或 188188 注册并完成身份证+人脸实名，方可查看任务大厅各网盘/短剧佣金单价。", "满 ¥10 T+1 提现。", None),
        ("qingchuang", "轻创优选 (qingchuangyouxuan.com)", "https://www.qingchuangyouxuan.com", "cps_affiliate", ["cookie"],
         "使用公开首码 88888 / 888111 注册登录后进入任务大厅查看网盘/拉新单价。", "无免登公开任务列表。", None),
        ("lingyang", "羚羊推客 (lingyangtuike.com)", "https://www.lingyangtuike.com", "cps_affiliate", ["cookie"],
         "使用公开码 000002 / 632045 注册登录后在后台查看拉新与短剧分销报价。", "无免登公开 API。", None),
        ("xingzi", "星子助推 (xingziwenhua.com)", "https://www.xingziwenhua.com", "cps_affiliate", ["cookie"],
         "须通过微信小程序填邀请码 8x25k 注册登录后查看任务佣金。", "主打短剧/小说/网盘推客。", None),
        ("fengxiaotui", "蜂小推 (fengxiaotui.com)", "https://www.fengxiaotui.com", "cps_affiliate", ["cookie"],
         "须注册登录（常用码 60823458）后查看任务列表；部分网络环境域名解析或连接不稳定。", "网盘/应用拉新。", None),
        ("ctfile", "诚通网盘 (ctfile.com)", "https://www.ctfile.com", "cps_affiliate", ["cookie"],
         "官网首页仅为极简 SPA 登录壳，须注册个人账号进入后台查看 VIP 分成与下载收益规则。", "文件下载 CPA/CPS。", None),
        ("xiaobot", "小报童 (xiaobot.net)", "https://xiaobot.net", "cps_affiliate", ["cookie"],
         "实测访问 /explore 会跳转至 /subscribed（登录态拦截），无公开无认证目录 API；须登录后浏览分销专栏（最高 60% CPS）。", "专栏质量高但必须登录。", None),
        ("zsxq", "知识星球 (zsxq.com)", "https://www.zsxq.com", "cps_affiliate", ["cookie"],
         "官方「分享有赏」分销列表仅在登录 App/网页后对满 30 天且 ≥50 人的星球开放。", "5%~24%+ 分成。", None),
        ("htknow", "海豚知道 (htknow.com)", "https://www.htknow.com", "cps_affiliate", ["app_id", "app_secret"],
         "官网主要展示 SaaS 版本介绍；真实课程选品中心与分账 API 须注册成为达人/机构合作方后登录查看。", "知识付费分销平台。", None),
        ("xiaoe", "小鹅通 (xiaoe-tech.com)", "https://www.xiaoe-tech.com", "cps_affiliate", ["client_id", "client_secret"],
         "非公开大市场，须逐家联系使用小鹅通的开课商家申请成为推广员或由商家授权 client_id。", "知识店铺 SaaS。", None),
        ("geektime", "极客时间 (time.geekbang.org)", "https://time.geekbang.org/serv/v3/product/list", "cps_affiliate", ["cookie"],
         "实测直连 API 接口返回 HTTP 451（合规/风控校验），需使用浏览器/App 登录后查看课程与分销返现。", "IT 技术课程。", None),
        ("csdn", "CSDN 学院 (edu.csdn.net)", "https://edu.csdn.net", "cps_affiliate", [],
         "实测返回 HTTP 521 混淆 JS 反爬挑战（setTimeout/cookie 校验）；按安全规则不绕过，需官方合作或正常浏览器人工查看。", "技术课程/电子书。", None),
        ("imooc", "慕课网 (coding.imooc.com)", "https://coding.imooc.com", "cps_affiliate", [],
         "实测返回混淆 JS 反爬挑战壳（_0x... 混淆）；按安全规则不绕过，需官方合作或正常浏览器访问。", "实战编程课。", None),
        ("paperyy", "PaperYY 查重 (paperyy.com)", "https://www.paperyy.com", "tool_backend", ["api_key"],
         "官网可解析免费/基础查重入口，完整 OEM 分站独立定价及查重 API 须联系开通独立代理账户。", "严格禁止论文代写。", _parse_htknow_or_paperyy),
    ]

    for sid, name, url, mode, auth_fields, req, notes, pub_parser in other_specs:
        registry.register(
            CredentialOrProbeAdapter(
                SourceMeta(
                    source_id=sid,
                    display_name=name,
                    section=_SECTION,
                    section_name=_SECTION_NAME,
                    homepage=url,
                    monetization_mode=mode,
                    compliance_zone="compliant",
                    default_enabled=False,
                    value_tier="commodity_excluded",
                    exclusion_reason="日常电商联盟/大众网盘拉新/通用知识课程渠道，暂不纳入高竞争力稀缺货源主池",
                    requires_auth=bool(auth_fields),
                    auth_fields=auth_fields,
                    notes=notes,
                ),
                requirements_to_unblock=req,
                default_blocker_status=FetchStatus.AUTH_REQUIRED if auth_fields else FetchStatus.NO_PUBLIC_CATALOG,
                public_parser=pub_parser,
            )
        )
