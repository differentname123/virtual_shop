# -*- coding: utf-8 -*-
"""多平台发卡货源对接共享工具层（SSOT：统一店铺提码、CSV 导出、商品汇总与链接按钮归一化）。"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import re
import threading
from typing import Any, Callable, Mapping, Optional, Sequence

from core.ai.llm_gateway import call_llm_json, render_prompt_template
from supply.base import clean_text, utc_now_iso
from supply.origin import ORIGIN_PLATFORM_LABELS
from supply.schema import DockMerchant, DockShop, SupplyOffer

logger = logging.getLogger("virtual_shop.supply.dock_common")

DOCK_LLM_EXTRACT_PROMPT_FILENAME = "dock_extract_agent_key.md"
_LLM_EXTRACT_BATCH_SIZE = 40
# 扩展至 1500 字，覆盖店铺公告末尾常见的分销/对接码段落
_LLM_NOTICE_MAX_CHARS = 1500
_LLM_NULL_PLACEHOLDERS = frozenset({
    "none", "null", "n/a", "na", "nil", "empty", "unknown",
    "无", "没有", "暂无", "未知", "暂缺", "无码",
})
_DOMAIN_SUFFIX_RE = re.compile(r"\.(?:com|cn|net|org|xyz|cc|top|shop|pro|club|io|store)$", re.I)
# 单次 CSV 导出上限，防止超大结果集一次拼串耗尽本机内存
CSV_MAX_ROWS = 50000

GOODS_TYPE_LABELS: dict[str, str] = {
    "card": "卡密",
    "article": "知识",
    "resource": "资源/内容",
    "equity": "权益",
    "manual": "人工发货",
}


def _to_int_safe(value: Any, default: Optional[int] = None) -> Optional[int]:
    if value is None or value == "":
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def normalize_shop_link_buttons(raw: Any) -> list[dict[str, str]]:
    """
    统一规范化店铺自定义链接/导航按钮列表，兼容：
    - 链动小铺 `link_buttons`（`name` / `link`）
    - 16688 卡网 `params.custom_navs`（`title` / `url`）
    """
    if not isinstance(raw, (list, tuple)):
        return []
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        name = clean_text(item.get("name") or item.get("title"))
        raw_link = clean_text(item.get("link") or item.get("url"))
        link = raw_link if raw_link.startswith(("http://", "https://")) else ""
        if not name and not link:
            continue
        key = (name, link)
        if key in seen:
            continue
        seen.add(key)
        out.append({"name": name, "link": link})
    return out


def join_shop_link_button_names(buttons: Sequence[Any]) -> str:
    """将多个自定义按钮展示名称去重拼接为单条可读文本，供大模型提取对接码与导出展示。"""
    seen: set[str] = set()
    names: list[str] = []
    for item in buttons or []:
        if not isinstance(item, Mapping):
            continue
        name = clean_text(item.get("name") or item.get("title"))
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    return " | ".join(names)


def compute_shop_llm_source_hash(shop: DockShop) -> str:
    """计算店铺待提码文本内容（官方名+宽泛名+公告+自定义按钮名）的确定性指纹，未变化则不重复调模型。"""
    payload: list[Any] = [
        clean_text(shop.nickname),
        [clean_text(x) for x in (shop.wide_shop_names or []) if clean_text(x)],
        str(shop.description or "").strip()[:_LLM_NOTICE_MAX_CHARS],
    ]
    btn_names = join_shop_link_button_names(shop.link_buttons)
    if btn_names:
        payload.append(btn_names)
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def sanitize_extracted_agent_key(raw: Any) -> str:
    """清洗并校验大模型提取的对接码，拦截空值占位、空白符、网址域名及明显噪点。"""
    text = str(raw or "").strip().strip("\"'`“”‘’[]()【】")
    text = text.strip("：:").strip()
    if not text or len(text) < 2 or len(text) > 48:
        return ""
    if any(ch.isspace() for ch in text):
        return ""
    low = text.lower()
    if low in _LLM_NULL_PLACEHOLDERS:
        return ""
    if "http" in low or "://" in low or "t.me" in low or "/" in text or "@" in text:
        return ""
    if _DOMAIN_SUFFIX_RE.search(low):
        return ""
    return text


def sanitize_csv_cell(value: Any) -> str:
    """清洗并中和 CSV 公式注入前导符，防止在 Excel 打开时误执行公式。"""
    text = "" if value is None else str(value).replace("\r", " ").replace("\n", " ").strip()
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def summarize_merchant_goods(offers: list[SupplyOffer], *, synced_at: str) -> dict[str, Any]:
    """按单个供货商已拉取商品列表聚合生成 `supply_dock_merchants` 统计摘要。"""
    costs = [float(o.price) for o in offers if isinstance(o.price, (int, float))]
    retails = [float(o.original_price) for o in offers if isinstance(o.original_price, (int, float))]
    in_stock_cnt = sum(1 for o in offers if o.in_stock is True)
    connected_cnt = sum(1 for o in offers if bool((o.specs or {}).get("connected")))

    gtypes: list[str] = []
    cats: list[str] = []
    contact_qq = ""
    contact_wechat = ""
    for o in offers:
        sp = o.specs or {}
        gt = str(sp.get("goods_type") or "").strip()
        if gt and gt not in gtypes:
            gtypes.append(gt)
        cat = str(o.raw_category or "").strip()
        if cat and cat not in cats:
            cats.append(cat)
        if not contact_qq and sp.get("contact_qq"):
            contact_qq = str(sp["contact_qq"]).strip()
        if not contact_wechat and sp.get("contact_wechat"):
            contact_wechat = str(sp["contact_wechat"]).strip()

    return {
        "goods_synced_at": synced_at,
        "fetched_goods_count": len(offers),
        "in_stock_goods_count": in_stock_cnt,
        "connected_goods_count": connected_cnt,
        "min_cost_price": round(min(costs), 4) if costs else None,
        "max_cost_price": round(max(costs), 4) if costs else None,
        "min_retail_price": round(min(retails), 4) if retails else None,
        "goods_types": gtypes,
        "categories": cats[:30],
        "contact_qq": contact_qq,
        "contact_wechat": contact_wechat,
        "last_goods_error": "",
    }


def _list_shops_for_llm(store: Any, platform: str) -> list[DockShop]:
    if hasattr(store, "list_dock_shops_for_llm_extract"):
        return list(store.list_dock_shops_for_llm_extract(platform=platform))
    if platform == "ldxp" and hasattr(store, "list_ldxp_shops_for_llm_extract"):
        return list(store.list_ldxp_shops_for_llm_extract())
    raise AttributeError("store 缺少 list_dock_shops_for_llm_extract 方法")


def _update_shop_info(store: Any, shop_slug_key: str, platform: str, **fields: Any) -> None:
    if hasattr(store, "update_dock_shop_info"):
        store.update_dock_shop_info(shop_slug_key, platform=platform, **fields)
    elif platform == "ldxp" and hasattr(store, "update_ldxp_shop_info"):
        store.update_ldxp_shop_info(shop_slug_key, **fields)


def _ensure_discovered_merchants(
    store: Any,
    shops: Sequence[DockShop],
    *,
    platform: str,
    fetched_at: str,
    base_url: str,
) -> int:
    if hasattr(store, "ensure_dock_discovered_merchants"):
        return int(
            store.ensure_dock_discovered_merchants(
                shops,
                platform=platform,
                fetched_at=fetched_at,
                base_url=base_url,
            )
        )
    if platform == "ldxp" and hasattr(store, "ensure_ldxp_discovered_merchants"):
        return int(
            store.ensure_ldxp_discovered_merchants(
                shops,
                fetched_at=fetched_at,
                base_url=base_url,
            )
        )
    return 0


def extract_dock_shop_agent_keys_with_llm(
    store: Any,
    *,
    platform: str = "ldxp",
    base_url: str = "",
    batch_size: int = _LLM_EXTRACT_BATCH_SIZE,
    preset_model_group: str = "low",
    auto_add_merchants: bool = True,
    stop_event: Optional[threading.Event] = None,
    progress_cb: Optional[Callable[[dict[str, Any]], None]] = None,
    llm_caller: Optional[Callable[..., tuple[Optional[Any], dict[str, Any]]]] = None,
) -> dict[str, Any]:
    """
    批量调用低档大模型（默认 40 家/批）从全网店铺名称、按钮与公告中提取明确公开的对接码；
    结果写回 `supply_dock_shops` 并按需汇入 `supply_dock_merchants`（内容哈希未变自动跳过）。
    """
    plat = str(platform or "ldxp").strip().lower() or "ldxp"
    default_base = "https://www.16688.com.cn" if plat == "faka_16688" else "https://wzyp.cn"
    eff_base = (base_url or default_base).strip().rstrip("/") or default_base
    safe_batch = max(1, min(100, int(batch_size or _LLM_EXTRACT_BATCH_SIZE)))

    candidates = _list_shops_for_llm(store, plat)
    pending: list[tuple[DockShop, str]] = []
    for sh in candidates:
        h = compute_shop_llm_source_hash(sh)
        if sh.llm_source_hash == h:
            continue
        pending.append((sh, h))

    skipped_cached = max(0, len(candidates) - len(pending))
    total_batches = (len(pending) + safe_batch - 1) // safe_batch if pending else 0

    state: dict[str, Any] = {
        "phase": "llm_extract",
        "platform": plat,
        "llm_candidates_total": len(candidates),
        "llm_skipped_cached": skipped_cached,
        "llm_pending_total": len(pending),
        "llm_batches_total": total_batches,
        "llm_batches_done": 0,
        "llm_batches_failed": 0,
        "llm_shops_processed": 0,
        "llm_keys_found": 0,
        "llm_merchants_added": 0,
        "llm_model_used": "",
        "llm_errors": [],
        "stopped": False,
        "extracted_shops": [],
    }

    def _emit(payload: dict[str, Any]) -> None:
        if progress_cb is not None:
            try:
                out = {k: v for k, v in payload.items() if k != "extracted_shops"}
                progress_cb(out)
            except Exception:
                pass

    _emit(state)
    if not pending:
        return {**state, "ok": True}

    caller = llm_caller or call_llm_json

    def _validate_batch(data: Any) -> Optional[str]:
        if not isinstance(data, Mapping) or not isinstance(data.get("items"), list):
            return "期望 JSON 对象包含 items 列表"
        for it in data["items"]:
            if not isinstance(it, Mapping) or "id" not in it:
                return "items 元素必须是包含 id 的对象"
        return None

    all_hit_shops: list[DockShop] = []
    for b_idx in range(total_batches):
        if stop_event is not None and stop_event.is_set():
            state["stopped"] = True
            break

        batch = pending[b_idx * safe_batch : (b_idx + 1) * safe_batch]
        input_items = [
            {
                "id": i + 1,
                "official_name": sh.nickname,
                "wide_names": list(sh.wide_shop_names or []),
                "button_names": join_shop_link_button_names(sh.link_buttons),
                "notice": str(sh.description or "").strip()[:_LLM_NOTICE_MAX_CHARS],
            }
            for i, (sh, _h) in enumerate(batch)
        ]

        try:
            prompt, p_meta = render_prompt_template(
                DOCK_LLM_EXTRACT_PROMPT_FILENAME,
                {"ITEMS_JSON": json.dumps(input_items, ensure_ascii=False)},
            )
        except FileNotFoundError:
            prompt = (
                "Extract explicit supplier docking agent_key from official_name/wide_names/button_names/notice; "
                'return JSON {"items":[{"id":1,"agent_key":""}]}.\n'
                + json.dumps(input_items, ensure_ascii=False)
            )
            p_meta = {"prompt_file": DOCK_LLM_EXTRACT_PROMPT_FILENAME}

        parsed, trace = caller(
            prompt,
            prompt_meta=p_meta,
            preset_model_group=preset_model_group,
            expected_type=dict,
            validator=_validate_batch,
            timeout=120,
            max_attempts=2,
            retry_times=2,
            task_label=f"{plat}_extract_agent_key",
            logger_obj=logger,
        )
        if trace.get("model_used"):
            state["llm_model_used"] = str(trace["model_used"])

        if not trace.get("ok") or not isinstance(parsed, Mapping):
            err_msg = str(trace.get("error") or "低档模型提码调用失败")
            state["llm_batches_failed"] += 1
            state["llm_errors"] = (state["llm_errors"] + [f"batch#{b_idx + 1}: {err_msg}"])[-10:]
            _emit(state)
            low_err = err_msg.lower()
            if any(m in low_err for m in ("未配置 api 密钥", "缺少 cloud_ai", "未安装 openai", "密钥无效")):
                break
            continue

        id_to_key: dict[int, str] = {}
        for row in parsed.get("items") or []:
            if not isinstance(row, Mapping):
                continue
            rid = _to_int_safe(row.get("id"), default=None)
            if rid is None:
                continue
            id_to_key[rid] = sanitize_extracted_agent_key(row.get("agent_key"))

        now_ts = utc_now_iso()
        hit_shops: list[DockShop] = []
        for idx_in_batch, (sh, sh_hash) in enumerate(batch, start=1):
            ak = id_to_key.get(idx_in_batch, "")
            if ak:
                _update_shop_info(
                    store,
                    sh.shop_slug_key,
                    plat,
                    agent_key=ak,
                    agent_key_source="llm",
                    agent_key_verified=None,
                    llm_source_hash=sh_hash,
                    llm_extracted_at=now_ts,
                )
                updated_sh = sh.model_copy(update={"agent_key": ak, "agent_key_source": "llm"})
                hit_shops.append(updated_sh)
                all_hit_shops.append(updated_sh)
                state["llm_keys_found"] += 1
            else:
                _update_shop_info(
                    store,
                    sh.shop_slug_key,
                    plat,
                    llm_source_hash=sh_hash,
                    llm_extracted_at=now_ts,
                )
            state["llm_shops_processed"] += 1

        if hit_shops and auto_add_merchants:
            added = _ensure_discovered_merchants(
                store,
                hit_shops,
                platform=plat,
                fetched_at=now_ts,
                base_url=eff_base,
            )
            state["llm_merchants_added"] += int(added)

        state["llm_batches_done"] += 1
        _emit(state)

    state["extracted_shops"] = all_hit_shops
    return {**state, "ok": state["llm_batches_failed"] == 0 and not state["stopped"]}


def export_dock_csv_text(rows: Sequence[Any], *, view: str = "goods") -> str:
    """将多平台货源广场商家列表或商品列表导出为带 UTF-8 BOM 的 CSV 文本（SSOT）。"""
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    capped = list(rows)[:CSV_MAX_ROWS]

    source_labels = {
        "square": "货源广场",
        "square_search": "货源检索",
        "my_supply": "我的货源商",
        "manual_agent_key": "手工对接码",
        "discovered_shop": "模型提码发现",
    }

    if view == "merchants":
        writer.writerow([
            "平台",
            "商家名称",
            "对接码(agent_key)",
            "平台商户号(merchant_no)",
            "来源",
            "置顶",
            "广场标注商品数",
            "已拉取商品数",
            "有货商品数",
            "已对接商品数",
            "最低拿货价(CNY)",
            "最高拿货价(CNY)",
            "最低零售价(CNY)",
            "商品类型",
            "经营类目",
            "商家简介",
            "店铺链接",
            "后台选品直达",
            "联系QQ",
            "联系微信",
            "最近商品同步时间",
            "最近同步错误",
        ])
        for row in capped:
            m = row if isinstance(row, DockMerchant) else DockMerchant.model_validate(row)
            writer.writerow([
                sanitize_csv_cell(ORIGIN_PLATFORM_LABELS.get(m.platform, m.platform)),
                sanitize_csv_cell(m.nickname),
                sanitize_csv_cell(m.agent_key),
                sanitize_csv_cell(m.merchant_no),
                sanitize_csv_cell(source_labels.get(m.source, m.source)),
                "是" if m.is_top else "否",
                m.goods_count,
                m.fetched_goods_count,
                m.in_stock_goods_count,
                m.connected_goods_count,
                "" if m.min_cost_price is None else f"{m.min_cost_price:g}",
                "" if m.max_cost_price is None else f"{m.max_cost_price:g}",
                "" if m.min_retail_price is None else f"{m.min_retail_price:g}",
                sanitize_csv_cell(" / ".join(GOODS_TYPE_LABELS.get(x, x) for x in m.goods_types)),
                sanitize_csv_cell(" / ".join(m.categories)),
                sanitize_csv_cell(m.intro),
                sanitize_csv_cell(m.shop_url),
                sanitize_csv_cell(m.dock_page_url),
                sanitize_csv_cell(m.contact_qq),
                sanitize_csv_cell(m.contact_wechat),
                sanitize_csv_cell(m.goods_synced_at),
                sanitize_csv_cell(m.last_goods_error),
            ])
        return buf.getvalue()

    writer.writerow([
        "平台",
        "商品ID",
        "商品标题",
        "商品类型",
        "标准分类",
        "商家原分类",
        "供货商家",
        "对接码(agent_key)",
        "代理拿货价(CNY)",
        "供货商零售价(CNY)",
        "预计价差(CNY)",
        "预计毛利率(%)",
        "库存数量",
        "有货状态",
        "是否已对接",
        "商品链接",
        "后台对接页",
        "采集时间",
    ])
    for row in capped:
        o = row if isinstance(row, SupplyOffer) else SupplyOffer.model_validate(row)
        sp = o.specs or {}
        stock_label = "有货" if o.in_stock is True else ("缺货/下架" if o.in_stock is False else "未知")
        plat = o.origin_platform or o.source_id
        writer.writerow([
            sanitize_csv_cell(ORIGIN_PLATFORM_LABELS.get(plat, plat)),
            sanitize_csv_cell(o.external_id),
            sanitize_csv_cell(o.title),
            sanitize_csv_cell(sp.get("goods_type_label") or sp.get("goods_type") or ""),
            sanitize_csv_cell(o.category),
            sanitize_csv_cell(o.raw_category),
            sanitize_csv_cell(o.shop_name),
            sanitize_csv_cell(sp.get("agent_key") or sp.get("merchant_no") or ""),
            "" if o.price is None else f"{o.price:g}",
            "" if o.original_price is None else f"{o.original_price:g}",
            "" if sp.get("profit_gap") is None else f"{float(sp['profit_gap']):g}",
            "" if sp.get("margin_pct") is None else f"{float(sp['margin_pct']):g}",
            "" if o.stock_count is None else o.stock_count,
            stock_label,
            "已对接" if sp.get("connected") else "未对接",
            sanitize_csv_cell(o.url),
            sanitize_csv_cell(sp.get("dock_page_url") or ""),
            sanitize_csv_cell(o.fetched_at),
        ])
    return buf.getvalue()


def export_dock_shops_csv_text(rows: Sequence[Any]) -> str:
    """将全网店铺档案导出为带 UTF-8 BOM 与防公式注入处理的 CSV（SSOT）。"""
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow([
        "平台",
        "店铺名称(官方)",
        "宽泛库店名",
        "店铺网址",
        "店铺Slug",
        "店铺别名",
        "平台商户号",
        "已知对接码(agent_key)",
        "对接码来源",
        "是否在货源广场",
        "店铺状态",
        "按钮名称",
        "官方公告/简介(完整原文)",
        "店内商品数",
        "累计销量",
        "保证金(CNY)",
        "实名状态",
        "联系QQ",
        "联系微信",
        "联系手机",
        "自定义网址",
        "登录地区",
        "发现来源",
        "宽泛库商品数",
        "最近同步时间",
        "最近同步错误",
    ])
    for row in list(rows)[:CSV_MAX_ROWS]:
        s = row if isinstance(row, DockShop) else DockShop.model_validate(row)
        writer.writerow([
            sanitize_csv_cell(ORIGIN_PLATFORM_LABELS.get(s.platform, s.platform)),
            sanitize_csv_cell(s.nickname),
            sanitize_csv_cell(" | ".join(s.wide_shop_names)),
            sanitize_csv_cell(s.shop_url),
            sanitize_csv_cell(s.shop_slug),
            sanitize_csv_cell(s.shop_alias),
            sanitize_csv_cell(s.merchant_no),
            sanitize_csv_cell(s.agent_key),
            sanitize_csv_cell(s.agent_key_source),
            "是" if s.in_square else "否",
            sanitize_csv_cell(s.shop_status),
            sanitize_csv_cell(join_shop_link_button_names(s.link_buttons)),
            sanitize_csv_cell(s.description),
            s.goods_count,
            sanitize_csv_cell(s.sales_count_text or s.sell_count),
            "" if s.deposit_money is None else f"{s.deposit_money:g}",
            "" if s.auth_status is None else s.auth_status,
            sanitize_csv_cell(s.contact_qq),
            sanitize_csv_cell(s.contact_wechat),
            sanitize_csv_cell(s.contact_mobile),
            sanitize_csv_cell(s.link_website),
            sanitize_csv_cell(s.login_province),
            sanitize_csv_cell(" / ".join(s.discovered_sources)),
            s.wide_offer_count,
            sanitize_csv_cell(s.info_synced_at),
            sanitize_csv_cell(s.last_info_error),
        ])
    return buf.getvalue()
