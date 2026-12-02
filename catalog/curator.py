# -*- coding: utf-8 -*-
"""Layer 2 智能选品、清洗去噪与同品归并建议器（支持纯规则确定性清洗聚合 + AI 语义归并）。"""
from __future__ import annotations

import hashlib
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional

from catalog.sync import CATEGORY_LABELS, DELIVERY_LABELS
from core.ai import call_llm_json, render_prompt_template
from supply.schema import SupplyOffer

_EMOJI_NOISE_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]+")
_PREFIX_NOISE_RE = re.compile(
    r"(?:\[货号[^\]]*\]|【货号[^】]*】|\[AUTO[- ]?ISSUE\]|24/7\s*\|\s*AUTO\s*\||^\s*[|｜\-·]+\s*)",
    re.IGNORECASE,
)
_PIPE_SPACES_RE = re.compile(r"\s*[|｜]\s*")
_MULTI_SPACE_RE = re.compile(r"\s+")
_SLUG_SAFE_RE = re.compile(r"[^a-z0-9]+")

# 默认在运营选品台折叠的低价值/风险/非独立零售词条：
# - 无售后/日抛/未过kyc/人机邮箱: 高售后纠纷或非成品号，不建议新手直接上架加价
# - 单次接码/接马/短信接马/接验证码: 伪装在普通分类里的接码耗材，同样默认折叠
# - 半价资格/分销代理/代理资格/测试专拍/补差价: 门槛券或店铺工具链接，非最终消费品
_NOISE_TITLE_RE = re.compile(
    r"(?:无售后|无质保|日抛|未过\s*kyc|半价资格|分销代理|代理资格|测试专拍|补差价|人机邮箱|单次接[码马]|短信接[码马]|接验证码|注册接[码马]|收码|一次码)",
    re.IGNORECASE,
)
_BARE_FREE_OR_BASIC_RE = re.compile(r"(?:\bclaude\s+free\b|\bgpt\s+free\b|专属普号|普通白号|免费普号|普号(?!.*直充))", re.IGNORECASE)

# 确定性核心词提取，用于同款不同价格档/期数的细粒度防误并（避免把 5x 与 20x、周卡/拼车与月卡/年卡混并）
_TIER_TOKEN_RE = re.compile(
    r"(?:\b(?:100|200|500|5x|10x|20x|25x|pro|plus|ultra|max|team|go|year|yearly|1y|1m|month|monthly|lifetime|family)\b|1年|一年|半年|季卡|周卡|天卡|7天|3天|1天|拼车|共享|车位|年卡|月卡|终身|家庭组)",
    re.IGNORECASE,
)
_DISPLAY_TIER_RE = re.compile(
    r"(?:\b(?:100|200|500|5x|10x|20x|25x|lifetime|family)\b|1年|一年|半年|季卡|周卡|天卡|7天|拼车|共享|车位|年卡|月卡|终身|家庭组)",
    re.IGNORECASE,
)

_FAMILY_RULES: tuple[tuple[str, str, Optional[str], re.Pattern[str]], ...] = (
    ("chatgpt-go", "ChatGPT Go 入门官充", None, re.compile(r"(?:chatgpt|gpt)[\s\-_]*go\b", re.I)),
    ("chatgpt-pro", "ChatGPT Pro 高阶版", None, re.compile(r"(?:chatgpt|gpt)[\s\-_]*pro\b", re.I)),
    ("chatgpt-team", "ChatGPT Team 团队版", None, re.compile(r"(?:chatgpt|gpt)[\s\-_]*team\b", re.I)),
    (
        "chatgpt-plus-official",
        "ChatGPT Plus · 官充/直充",
        None,
        re.compile(r"(?=.*(?:chatgpt|gpt))(?=.*plus)(?=.*(?:官充|直充|正价|代充|cdk|续费|月卡))", re.I),
    ),
    (
        "chatgpt-plus-account",
        "ChatGPT Plus · 成品独享号",
        None,
        re.compile(r"(?=.*(?:chatgpt|gpt))(?=.*plus)(?=.*(?:成品|独享|account|personal|codex))", re.I),
    ),
    ("chatgpt-plus", "ChatGPT Plus · 会员订阅", None, re.compile(r"(?:chatgpt|gpt)[\s\-_]*plus\b|gpt[\s\-]*6.*plus", re.I)),
    ("claude-kyc", "Claude KYC 过认证", None, re.compile(r"claude.*(?:kyc|门户|portal|认证)|(?:kyc|门户).*claude", re.I)),
    ("claude-max", "Claude Max 高阶订阅", None, re.compile(r"claude.*max", re.I)),
    ("claude-pro", "Claude Pro 订阅/成品", None, re.compile(r"claude.*(?:pro|独享|订阅|月卡|年卡|充值|官方|账号)", re.I)),
    ("gemini-ultra", "Gemini Ultra 高阶订阅", None, re.compile(r"gemini[\s\-_]*ultra", re.I)),
    ("gemini-pro", "Gemini Pro 订阅/家庭组", None, re.compile(r"gemini.*(?:pro|family|家庭|订阅|advanced|会员)", re.I)),
    ("grok-plus", "Grok Plus / SuperGrok", None, re.compile(r"grok.*(?:plus|super|会员|月|年|充值)", re.I)),
    ("perplexity-pro", "Perplexity Pro 会员", None, re.compile(r"perplexity", re.I)),
    ("cursor-pro", "Cursor AI 编程订阅", None, re.compile(r"\bcursor\b", re.I)),
    ("midjourney", "Midjourney AI 绘图", None, re.compile(r"midjourney|\bmj\b", re.I)),
    ("antigravity", "Antigravity 验证代过", None, re.compile(r"antigravity|反重力", re.I)),
    ("elevenlabs", "ElevenLabs AI 语音", None, re.compile(r"elevenlabs", re.I)),
    ("capcut-pro", "CapCut / 剪映国际版", "streaming_shared", re.compile(r"capcut|剪映", re.I)),
    ("netflix", "Netflix 奈飞会员", "streaming_shared", re.compile(r"netflix|奈飞", re.I)),
    ("youtube-premium", "YouTube Premium 会员", "streaming_shared", re.compile(r"youtube.*(?:premium|会员|合租|车位)|(?:nf_video|gamsgo|goingbus).*youtube", re.I)),
    ("disney-plus", "Disney+ 迪士尼合租", "streaming_shared", re.compile(r"disney", re.I)),
    ("spotify", "Spotify 音乐会员", "streaming_shared", re.compile(r"spotify", re.I)),
    ("apple-id", "海外 Apple ID / 影视权益", "streaming_shared", re.compile(r"apple\s*id", re.I)),
    ("windows-office", "Windows / Office 正版授权", "software", re.compile(r"windows\s*1[01]|microsoft\s*office", re.I)),
    ("adguard", "AdGuard 终身拦截", "software", re.compile(r"adguard", re.I)),
    ("duolingo", "Duolingo 多邻国会员", "account_goods", re.compile(r"duolingo|多邻国", re.I)),
    ("telegram-acc", "Telegram 成品账号", "account_goods", re.compile(r"telegram|电报|飞机号", re.I)),
    ("discord-acc", "Discord 成品账号", "account_goods", re.compile(r"\bdiscord\b", re.I)),
    ("instagram-acc", "Instagram 成品账号", "account_goods", re.compile(r"\binstagram\b", re.I)),
)


@dataclass(frozen=True)
class CleanedOfferRow:
    """单条上游报价经规则清洗与结构化标注后的内部视图记录。"""

    offer: SupplyOffer
    clean_title: str
    family_key: str
    family_label: str
    category_key: str
    category_label: str
    delivery_label: str
    route_code: str
    route_label: str
    warranty_clean: str
    noise_reason: Optional[str] = None


@dataclass(frozen=True)
class OfferGroupCard:
    """选品决策台的一张「去重标准品聚合卡」（同一产品+币种的多家货源收口为一行）。"""

    group_id: str
    suggested_slug: str
    display_title: str
    family_key: str
    family_label: str
    category_key: str
    category_label: str
    currency: str
    min_price: float
    max_price: float
    suggested_sell_price: float
    delivery_label: str
    route_code: str
    route_label: str
    warranty_clean: str
    source_count: int
    offer_count: int
    best_offer: CleanedOfferRow
    candidates: list[CleanedOfferRow] = field(default_factory=list)
    listed_slugs: list[str] = field(default_factory=list)


def clean_offer_title(title: str) -> str:
    """去除上游货号编号、表情轰炸与竖线拼接杂音，保留核心可读商品名。"""
    raw = str(title or "").strip()
    if not raw:
        return "未命名虚拟商品"
    text = _EMOJI_NOISE_RE.sub("", raw)
    text = _PREFIX_NOISE_RE.sub(" ", text)
    text = _PIPE_SPACES_RE.sub(" · ", text)
    text = re.sub(r"^(?:\s*·\s*)+|(?:\s*·\s*)+$", "", text)
    text = _MULTI_SPACE_RE.sub(" ", text).strip()
    return text or raw


def assess_offer_noise(offer: SupplyOffer) -> Optional[str]:
    """判定该上游报价是否属于默认应折叠/屏蔽的选品噪音，返回 None 表示干净可售。"""
    if not offer.active or offer.in_stock is False:
        return "已下线或无库存"
    if offer.price is None or offer.price <= 0:
        return "缺少有效数值进货价"
    # 已知误标数据源域名（历史实证站点外链失准，防止误入库误跳转）
    if "ellaixshop.com" in (offer.url or "").lower():
        return "已知异常域名（屏蔽）"
    # 接码多国排列组合与按量 API token 报价数量极庞大，会淹没正常成品/会员，默认折叠到全量视角再查
    if offer.category == "ai_api":
        return "按量 API 参数碎片（默认折叠）"
    if offer.category == "sms_verify":
        return "接码国家排列矩阵（默认折叠）"
    raw_title = offer.title or ""
    if _NOISE_TITLE_RE.search(raw_title):
        return "含接码/无售后/日抛/代理门槛词条"
    if _BARE_FREE_OR_BASIC_RE.search(raw_title) and "仅限free" not in raw_title.lower():
        return "免费版/普通白号（默认折叠）"
    return None


def classify_monetization_route(
    offer: SupplyOffer,
    cps_sources: Optional[Mapping[str, Mapping[str, str]]] = None,
) -> tuple[str, str]:
    """根据交付方式与 CPS 配置推荐最适合的商业变现路径。"""
    cps_map = cps_sources or {}
    mode = (offer.delivery_mode or "").strip().lower()
    url_low = (offer.url or "").lower()
    in_cps_cfg = (offer.source_id in cps_map) or any(str(k).lower() in url_low for k in cps_map if k)
    if mode == "cps_redirect" or in_cps_cfg:
        return ("cps", "CPS 免碰货佣金")
    if mode in ("auto_card", "auto_api", "digital_download"):
        return ("markup_auto", "自动发卡 / 链动加价")
    return ("markup_manual", "人工代充 / 差价履约")


def _classify_offer_row(
    offer: SupplyOffer,
    *,
    cps_sources: Optional[Mapping[str, Mapping[str, str]]] = None,
) -> CleanedOfferRow:
    cleaned = clean_offer_title(offer.title)
    cat_key = (offer.category or "other").strip() or "other"
    family_key = ""
    family_label = ""
    for fk, fl, cat_override, pattern in _FAMILY_RULES:
        if pattern.search(cleaned) or pattern.search(offer.title or ""):
            family_key = fk
            family_label = fl
            if cat_override:
                cat_key = cat_override
            break

    cat_label = CATEGORY_LABELS.get(cat_key, "其他虚拟品")
    deliv_mode = (offer.delivery_mode or "").strip().lower()
    deliv_label = DELIVERY_LABELS.get(deliv_mode, "人工交付" if not deliv_mode else deliv_mode)
    route_code, route_label = classify_monetization_route(offer, cps_sources)
    warranty = _MULTI_SPACE_RE.sub(" ", (offer.warranty or "").strip())[:36]
    return CleanedOfferRow(
        offer=offer,
        clean_title=cleaned,
        family_key=family_key,
        family_label=family_label,
        category_key=cat_key,
        category_label=cat_label,
        delivery_label=deliv_label,
        route_code=route_code,
        route_label=route_label,
        warranty_clean=warranty,
        noise_reason=assess_offer_noise(offer),
    )


def _group_identity(row: CleanedOfferRow) -> tuple[str, str, str]:
    """生成同一商品的稳态聚合键，仅折叠明确同款，防止把不同高阶套餐混淆在一起。"""
    currency = (row.offer.currency or "CNY").strip().upper() or "CNY"
    title_low = row.clean_title.lower()
    if row.family_key:
        # 提取阶梯档位（如 Pro 100 vs Pro 500、5x vs 20x）防止不同算力档被强行并组
        tiers = sorted({m.group(0).lower() for m in _TIER_TOKEN_RE.finditer(title_low)})
        tier_sig = "-".join(tiers[:3])
        # 社交号 / 游戏等泛分类需要附带规格关键词，避免所有成品号混成单一条
        if row.family_key.endswith("-acc") or row.family_key in ("windows-office",):
            norm_words = re.sub(r"[^\w\u4e00-\u9fff]+", "", title_low)[:14]
            group_key = f"{row.family_key}:{norm_words}"
        else:
            group_key = f"{row.family_key}:{tier_sig}" if tier_sig else row.family_key
    else:
        norm_title = re.sub(r"[^\w\u4e00-\u9fff]+", "", title_low)[:24]
        group_key = f"raw:{row.category_key}:{norm_title or row.offer.external_id}"

    digest = hashlib.sha1(f"{group_key}|{currency}".encode("utf-8")).hexdigest()[:8]
    slug_base = _SLUG_SAFE_RE.sub("-", (row.family_key or group_key).lower()).strip("-")[:32] or "item"
    return (f"{group_key}|{currency}", f"{slug_base}-{digest}", currency)


def _suggest_sell_price(min_price: float, currency: str) -> float:
    if min_price <= 0:
        return 0.0
    raw = min_price * 1.3
    if currency == "CNY" and raw >= 15:
        return float(math.ceil(raw))
    return round(raw, 2)


def _pick_representative_row(candidates: list[CleanedOfferRow]) -> CleanedOfferRow:
    """优先挑选有中文清洗标题、自动交付且最低价的候选作为卡片主展示。"""
    route_prio = {"markup_auto": 0, "cps": 1, "markup_manual": 2}
    return min(
        candidates,
        key=lambda r: (
            route_prio.get(r.route_code, 9),
            float(r.offer.price or 9e9),
            0 if re.search(r"[\u4e00-\u9fff]", r.clean_title) else 1,
            len(r.clean_title),
        ),
    )


def build_operator_selection_view(
    offers: list[SupplyOffer],
    *,
    category: str = "",
    route_filter: str = "",
    currency: str = "",
    q: str = "",
    include_noise: bool = False,
    cps_sources: Optional[Mapping[str, Mapping[str, str]]] = None,
    listed_titles_or_slugs: Optional[dict[str, list[str]]] = None,
    sort: str = "popular",
    page: int = 1,
    page_size: int = 24,
) -> dict[str, Any]:
    """
    运营工作台选品核心入口：对杂乱原始供给做清洗过滤、规范标题、路线归类与同品合并。
    绝不跨币种捏造汇率，保持进货底价与币种绝对真实。
    """
    cps_map = cps_sources or {}
    filtered_breakdown: dict[str, int] = defaultdict(int)
    clean_rows: list[CleanedOfferRow] = []

    for offer in offers:
        row = _classify_offer_row(offer, cps_sources=cps_map)
        if row.noise_reason:
            filtered_breakdown[row.noise_reason] += 1
            if not include_noise:
                continue
        clean_rows.append(row)

    # 先按同品+币种聚合，再统计大类与路线分布（确保卡片数量真实准确）
    grouped: dict[str, list[CleanedOfferRow]] = defaultdict(list)
    meta_by_gid: dict[str, tuple[str, str]] = {}
    for row in clean_rows:
        gid, slug_hint, cur = _group_identity(row)
        grouped[gid].append(row)
        meta_by_gid[gid] = (slug_hint, cur)

    listed_map = listed_titles_or_slugs or {}
    all_groups: list[OfferGroupCard] = []
    for gid, rows in grouped.items():
        rows.sort(key=lambda r: (float(r.offer.price if r.offer.price is not None else 9e9), r.offer.source_id))
        rep = _pick_representative_row(rows)
        slug_hint, cur = meta_by_gid[gid]
        valid_prices = [float(r.offer.price) for r in rows if r.offer.price is not None and r.offer.price > 0]
        min_p = min(valid_prices) if valid_prices else 0.0
        max_p = max(valid_prices) if valid_prices else 0.0
        distinct_sources = len({r.offer.source_id for r in rows})
        if rep.family_label and distinct_sources > 1:
            tier_badges = sorted(
                {m.group(0) for m in _DISPLAY_TIER_RE.finditer(rep.clean_title)},
                key=lambda x: x.lower(),
            )
            tier_suffix = " · ".join(t for t in tier_badges if t.lower() not in rep.family_label.lower())
            display_title = f"{rep.family_label}（{tier_suffix}）" if tier_suffix else rep.family_label
        else:
            display_title = rep.clean_title

        matched_listed = list(listed_map.get(slug_hint, []))
        for r in rows:
            for s in listed_map.get(r.offer.source_id + ":" + r.offer.external_id, []):
                if s not in matched_listed:
                    matched_listed.append(s)

        all_groups.append(
            OfferGroupCard(
                group_id=gid,
                suggested_slug=slug_hint,
                display_title=display_title,
                family_key=rep.family_key,
                family_label=rep.family_label,
                category_key=rep.category_key,
                category_label=rep.category_label,
                currency=cur,
                min_price=min_p,
                max_price=max_p,
                suggested_sell_price=_suggest_sell_price(min_p, cur),
                delivery_label=rep.delivery_label,
                route_code=rep.route_code,
                route_label=rep.route_label,
                warranty_clean=rep.warranty_clean or "未明确质保（下单前核实）",
                source_count=distinct_sources,
                offer_count=len(rows),
                best_offer=rows[0],
                # 卡片内最多展开展示前 25 个最低价渠道，防止极个别泛标签膨胀页面 DOM
                candidates=rows[:25],
                listed_slugs=matched_listed,
            )
        )

    cat_counter: dict[str, int] = defaultdict(int)
    route_counter: dict[str, int] = defaultdict(int)
    currencies_seen: set[str] = set()
    for g in all_groups:
        cat_counter[g.category_label] += 1
        route_counter[g.route_code] += 1
        currencies_seen.add(g.currency)

    # 依次应用工作台多维筛选
    q_low = q.strip().lower()
    cat_filter = category.strip()
    route_f = route_filter.strip()
    cur_filter = currency.strip().upper()

    matching = []
    for g in all_groups:
        if cat_filter and g.category_label != cat_filter and g.category_key != cat_filter:
            continue
        if route_f and g.route_code != route_f:
            continue
        if cur_filter and g.currency != cur_filter:
            continue
        if q_low:
            hay = " ".join([
                g.display_title,
                g.family_label,
                g.category_label,
                *(c.clean_title for c in g.candidates[:8]),
                *(c.offer.source_id for c in g.candidates[:8]),
            ]).lower()
            if not all(tok in hay for tok in q_low.split()):
                continue
        matching.append(g)

    sort_mode = (sort or "popular").strip().lower()
    if sort_mode == "price_asc":
        matching.sort(key=lambda g: (0 if g.currency == "CNY" else 1, g.currency, g.min_price if g.min_price > 0 else 9e9, -g.source_count))
    elif sort_mode == "price_desc":
        matching.sort(key=lambda g: (0 if g.currency == "CNY" else 1, g.currency, -g.min_price, -g.source_count))
    elif sort_mode == "sources_desc":
        matching.sort(key=lambda g: (-g.source_count, -g.offer_count, 0 if g.currency == "CNY" else 1, g.min_price))
    else:
        # 默认「选品优先」：知名标准化产品家族 + 订阅/软件/流媒体大类优先 + 多源可比价 + 币种(CNY优先) + 自动发卡/CPS 排前面
        cat_prio = {
            "ai_subscription": 0,
            "streaming_shared": 1,
            "software": 2,
            "game_giftcard": 3,
            "digital_goods": 4,
            "account_goods": 5,
        }
        matching.sort(
            key=lambda g: (
                0 if g.family_key else 1,
                cat_prio.get(g.category_key, 8),
                -g.source_count,
                0 if g.route_code in ("markup_auto", "cps") else 1,
                0 if g.currency == "CNY" else 1,
                -g.offer_count,
                g.min_price,
            )
        )

    safe_page_size = max(1, min(60, int(page_size)))
    total_groups = len(matching)
    total_pages = max(1, (total_groups + safe_page_size - 1) // safe_page_size)
    safe_page = max(1, min(int(page), total_pages))
    start = (safe_page - 1) * safe_page_size
    paged_groups = matching[start : start + safe_page_size]

    cur_order = {"CNY": 0, "RMB": 1, "USD": 2, "EUR": 3, "GBP": 4}
    sorted_currencies = sorted(currencies_seen, key=lambda c: (cur_order.get(c, 9), c))

    return {
        "groups": paged_groups,
        "total_raw": len(offers),
        "total_clean": len(clean_rows),
        "total_groups": total_groups,
        "filtered_breakdown": dict(sorted(filtered_breakdown.items(), key=lambda kv: -kv[1])),
        "category_counts": sorted(cat_counter.items(), key=lambda kv: -kv[1]),
        "route_counts": dict(route_counter),
        "currency_options": sorted_currencies,
        "page": safe_page,
        "page_size": safe_page_size,
        "total_pages": total_pages,
    }


@dataclass(frozen=True)
class ClusteredProductProposal:
    """模块 2（清洗与选品归并层）向配置/下游输出的标准同品归纳契约。"""

    suggested_slug: str
    title: str
    category: str
    currency: str
    min_cost: Optional[float]
    matched_keys: list[str] = field(default_factory=list)
    buyer_notes: str = ""
    source: str = "rule"


def filter_clean_offers(offers: list[SupplyOffer]) -> list[SupplyOffer]:
    """统一执行通用清洗：过滤下线、缺货、无数值价格与已知误标数据源。"""
    clean: list[SupplyOffer] = []
    for o in offers:
        if not o.active or o.in_stock is False:
            continue
        if o.price is None or o.price <= 0:
            continue
        if "ellaixshop.com" in (o.url or "").lower():
            continue
        clean.append(o)
    return clean


def _validate_ai_cluster_payload(data: Any) -> tuple[bool, str]:
    if not isinstance(data, dict):
        return (False, "根节点必须是 JSON 对象")
    products = data.get("products")
    if not isinstance(products, list) or not products:
        return (False, "products 必须是非空数组")
    for idx, item in enumerate(products):
        if not isinstance(item, dict):
            return (False, f"products[{idx}] 必须是对象")
        if not str(item.get("suggested_slug") or "").strip():
            return (False, f"products[{idx}] 缺少 suggested_slug")
        if not str(item.get("title") or "").strip():
            return (False, f"products[{idx}] 缺少 title")
        if not isinstance(item.get("matched_keys"), list):
            return (False, f"products[{idx}].matched_keys 必须是数组")
    return (True, "")


def cluster_offers_with_ai(
    offers: list[SupplyOffer],
    *,
    max_candidates: int = 80,
    llm_caller: Optional[Callable[..., tuple[Optional[Any], dict[str, Any]]]] = None,
) -> tuple[list[ClusteredProductProposal], dict[str, Any]]:
    """
    调用 prompts/catalog_cluster.md 让 AI 将多源零散报价按“同款标准品”归纳聚合，并核算真实最低成本。
    遵循事实铁律：仅允许引用输入中真实存在的 source_id:external_id 与真实最小价格，绝不凭空编造。
    """
    clean = filter_clean_offers(offers)
    # 排除海量单价极低的按量 API 模型，聚焦具体可售会员/激活码/工具/接码通道
    candidates = [o for o in clean if o.category != "ai_api"][:max(1, int(max_candidates))]
    if not candidates:
        return ([], {"ok": False, "error": "无可归纳的清洗后活跃商品"})

    by_key: dict[str, SupplyOffer] = {f"{o.source_id}:{o.external_id}": o for o in candidates}
    compact_rows = [
        {
            "key": f"{o.source_id}:{o.external_id}",
            "title": o.title,
            "category": o.category,
            "price": o.price,
            "currency": o.currency,
            "delivery_mode": o.delivery_mode,
            "warranty": o.warranty,
        }
        for o in candidates
    ]

    import json
    prompt, prompt_meta = render_prompt_template(
        "catalog_cluster.md",
        variables={"OFFERS_JSON": json.dumps(compact_rows, ensure_ascii=False, indent=2)},
    )
    caller = llm_caller or call_llm_json
    parsed, trace = caller(
        prompt,
        prompt_meta=prompt_meta,
        model=None,
        preset_model_group="medium",
        validator=_validate_ai_cluster_payload,
        task_label="catalog_cluster",
    )
    if not isinstance(parsed, dict):
        return ([], trace)

    proposals: list[ClusteredProductProposal] = []
    for raw in parsed.get("products") or []:
        if not isinstance(raw, Mapping):
            continue
        valid_keys = [str(k).strip() for k in (raw.get("matched_keys") or []) if str(k).strip() in by_key]
        if not valid_keys:
            continue
        matched_objs = [by_key[k] for k in valid_keys if by_key[k].price is not None]
        if not matched_objs:
            continue
        # 以实际入库数据为准反查真实最低价与对应币种，避免模型幻觉篡改底价
        cheapest = min(matched_objs, key=lambda x: float(x.price or 9e9))
        proposals.append(
            ClusteredProductProposal(
                suggested_slug=str(raw.get("suggested_slug") or "").strip().lower(),
                title=str(raw.get("title") or "").strip(),
                category=str(raw.get("category") or cheapest.category).strip(),
                currency=(cheapest.currency or str(raw.get("currency") or "CNY")).strip().upper(),
                min_cost=cheapest.price,
                matched_keys=valid_keys,
                buyer_notes=str(raw.get("buyer_notes") or "").strip(),
                source="ai",
            )
        )
    return (proposals, trace)
