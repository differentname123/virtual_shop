# -*- coding: utf-8 -*-
"""Layer 1 零过滤 · 单主线 · 两级自愈 AI 语义清洗与同品分组引擎（SSOT）。

核心设计（遵循第一性原理）：
1. 零过滤、纯标题统一输入：全库所有来源走同一条 AI 通道（100% 仅基于纯净 title），绝不丢弃任何有效商品或维护各源特判；
2. Stage 1（黑话破译 + 单轴主产品线归拢）：只用 `product_line` 一根消费级产品线作为分组轴，拆掉“大类×交付”死墙；成熟词（>=2条确认）才进入动态参考词表以防错词扩散；
3. Stage 2A（一级自愈 · 产品线全局归并）：Stage 1 完成后全局审视所有 `product_line`，自动合并别名/拼音/母子重名并同步刷新缓存与在库报价；
4. Stage 2B（线内精细认亲）：在归并后的单一产品线内按批次串行传入已有标准商品名（超大线自动按相关性召回 Top 60 候选防撑爆），映射唯一标准商品；
5. Stage 3（二级自愈 · 标准目录全局终审）：按产品线全局审视已生成的 `product_name`，仅合并纯措辞/等价单位重名，严禁错并不同规格。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from typing import Any, Callable, Iterable, Mapping, Optional

from core.ai.llm_gateway import call_llm_json, render_prompt_template
from core.logging_utils import configure_named_logger, format_exc_summary, is_file_logging_disabled
from core.paths import DEFAULT_LOG_DIR, PROMPT_DIR
from core.runtime_io import append_bounded_jsonl, load_prompt_cached
from supply.base import utc_now_iso

logger = logging.getLogger("virtual_shop.supply.canonicalizer")

STAGE1_PROMPT_FILENAME = "offer_stage1_tag.md"
STAGE2_CONSOLIDATE_LINES_PROMPT_FILENAME = "offer_stage2_consolidate_lines.md"
STAGE2_PROMPT_FILENAME = "offer_stage2_group.md"
STAGE3_CONSOLIDATE_PRODUCTS_PROMPT_FILENAME = "offer_stage3_consolidate_products.md"

_CLASSIFY_LOG_MAX_BYTES = 5 * 1024 * 1024
_CLASSIFY_LOG_BACKUPS = 3

_WS_RE = re.compile(r"\s+")
_SLUG_INVALID_RE = re.compile(r"[^a-z0-9]+")
_SIM_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]+")

SEED_CATEGORIES: tuple[str, ...] = (
    "subscription",
    "account",
    "email",
    "credits",
    "virtual_card",
    "sms_verify",
    "giftcard",
    "software",
    "service",
    "bundle",
    "tutorial",
)

SEED_DELIVERY_FORMS: tuple[str, ...] = (
    "recharge",
    "private_account",
    "shared_account",
    "invite_seat",
    "cdkey",
    "topup_quota",
    "mirror",
    "service",
    "unknown",
)

# 与 SupplyOffer / supply/store.py 共享的唯一权威清洗字段清单（SSOT）
CANON_FIELD_KEYS: tuple[str, ...] = (
    "canon_key",
    "canon_stage",
    "canon_listing_type",
    "canon_category",
    "canon_brand",
    "canon_delivery_form",
    "canon_clean_desc",
    "group_l1",
    "group_l2",
    "group_label",
    "canon_tags",
    "canon_source",
    "canon_updated_at",
)

_FATAL_AI_ERROR_MARKERS = (
    "未配置 api 密钥",
    "缺少 cloud_ai 配置块",
    "未安装 openai 库",
    "密钥无效或过期",
)


def _field(obj: Any, name: str, default: Any = "") -> Any:
    if isinstance(obj, Mapping):
        val = obj.get(name, default)
    else:
        val = getattr(obj, name, default)
    return default if val is None else val


def _slugify(raw: Any, *, default: str = "", max_len: int = 48) -> str:
    text = str(raw or "").strip().lower()
    if not text:
        return default
    slug = _SLUG_INVALID_RE.sub("_", text).strip("_")
    return slug[:max_len].strip("_") or default


def _clean_tags(raw_tags: Any, *, limit: int = 8) -> list[str]:
    if not isinstance(raw_tags, (list, tuple)):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_tags:
        tag = _WS_RE.sub(" ", str(item or "").strip())
        if not tag or tag in seen:
            continue
        seen.add(tag)
        out.append(tag[:40])
        if len(out) >= limit:
            break
    return out


def normalize_title_for_key(title: Any) -> str:
    """纯净标题归一化：仅折叠空白并转小写，绝不混入店铺、价格或不稳定上下文。"""
    return _WS_RE.sub(" ", str(title or "").strip()).lower()


def compute_canon_key(offer_or_doc: Any) -> str:
    """为商品生成唯一内容去重指纹（100% 仅基于纯净标题，全来源统一规则）。"""
    norm = normalize_title_for_key(_field(offer_or_doc, "title", ""))
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:20]


def get_canonical_prompt_sha1() -> str:
    """返回当前全部阶段提示词模板联合 SHA1 短指纹，用于缓存与运行溯源。"""
    parts: list[str] = []
    for fname in (
        STAGE1_PROMPT_FILENAME,
        STAGE2_CONSOLIDATE_LINES_PROMPT_FILENAME,
        STAGE2_PROMPT_FILENAME,
        STAGE3_CONSOLIDATE_PRODUCTS_PROMPT_FILENAME,
    ):
        try:
            parts.append(load_prompt_cached(PROMPT_DIR / fname))
        except OSError:
            parts.append("missing")
    return hashlib.sha1("\n---\n".join(parts).encode("utf-8")).hexdigest()[:12]


def build_group_l1_key(product_line: str) -> str:
    """构造 Stage 1 单轴主产品线组键（绝不再叠加多维度死墙）。"""
    return _slugify(product_line, default="misc", max_len=48)


def build_group_l2_key(group_l1: str, product_name: str) -> str:
    """基于 Stage 1 产品线组与 Stage 2B/3 标准唯一商品名生成确定性、URL 安全的精确组键。"""
    clean_g1 = str(group_l1 or "").strip()
    clean_name = _WS_RE.sub(" ", str(product_name or "").strip()).lower()
    if not clean_g1 or not clean_name:
        return ""
    digest = hashlib.sha1(clean_name.encode("utf-8")).hexdigest()[:10]
    return f"{clean_g1}::{digest}"


def _flatten_alias_map(
    raw_map: Mapping[Any, Any],
    *,
    valid_keys: Optional[set[str]] = None,
    slug_normalize: bool = False,
) -> dict[str, str]:
    """展平传递别名链（a->b->c 化为 a->c）并安全打断环路，过滤无效或自指向映射。"""
    direct: dict[str, str] = {}
    for rk, rv in (raw_map or {}).items():
        if slug_normalize:
            k = _slugify(rk, default="")
            v = _slugify(rv, default="")
        else:
            k = _WS_RE.sub(" ", str(rk or "").strip())
            v = _WS_RE.sub(" ", str(rv or "").strip())
        if not k or not v or k == v:
            continue
        if valid_keys is not None and k not in valid_keys:
            continue
        direct[k] = v

    resolved: dict[str, str] = {}
    for k in sorted(direct):
        cur = direct[k]
        path = [k]
        seen = {k}
        while cur in direct:
            if cur in seen:
                # 环路安全收口：统一收敛到环内字典序最小节点，彻底避免互换或死循环
                cycle_start = path.index(cur)
                cur = min(path[cycle_start:])
                break
            seen.add(cur)
            path.append(cur)
            cur = direct[cur]
        if cur and cur != k:
            resolved[k] = cur
    return resolved


def _sim_features(text: str) -> set[str]:
    norm = _WS_RE.sub(" ", str(text or "").strip().lower())
    if not norm:
        return set()
    feats: set[str] = set()
    for tok in _SIM_TOKEN_RE.findall(norm):
        feats.add(tok)
        if len(tok) >= 2:
            for i in range(len(tok) - 1):
                feats.add(tok[i : i + 2])
    return feats


def _select_relevant_existing_products(
    existing_products: list[str],
    batch_items: list[dict[str, Any]],
    *,
    max_candidates: int = 60,
) -> list[str]:
    """当某产品线历史商品数膨胀时，按批次文本特征召回最相近候选，避免上下文撑爆。"""
    if len(existing_products) <= max_candidates:
        return list(existing_products)

    batch_feats: set[str] = set()
    for it in batch_items:
        batch_feats.update(_sim_features(f"{it.get('title', '')} {it.get('clean_desc', '')}"))

    if not batch_feats:
        return list(existing_products[:max_candidates])

    scored: list[tuple[int, int, str]] = []
    for idx, name in enumerate(existing_products):
        n_feats = _sim_features(name)
        overlap = len(batch_feats & n_feats)
        scored.append((-overlap, idx, name))
    scored.sort()
    return [name for _, _, name in scored[:max_candidates]]


def build_stage1_fields(
    raw_row: Mapping[str, Any],
    *,
    canon_key: str = "",
    updated_at: str = "",
) -> dict[str, Any]:
    """校验并生成 Stage 1 零过滤单轴主产品线与干净白话描述字段。"""
    product_line = _slugify(raw_row.get("product_line"), default="misc", max_len=48)
    category = _slugify(raw_row.get("category"), default="unknown", max_len=40)
    delivery_form = _slugify(raw_row.get("delivery_form"), default="unknown", max_len=40)
    clean_desc = _WS_RE.sub(" ", str(raw_row.get("clean_desc") or "").strip())[:240]
    tags = _clean_tags(raw_row.get("tags"), limit=6)

    return {
        "canon_key": canon_key,
        "canon_stage": 1,
        "canon_listing_type": "product",
        "canon_category": category,
        "canon_brand": product_line,
        "canon_delivery_form": delivery_form,
        "canon_clean_desc": clean_desc,
        "group_l1": build_group_l1_key(product_line),
        "group_l2": "",
        "group_label": "",
        "canon_tags": tags,
        "canon_source": "llm",
        "canon_updated_at": updated_at or utc_now_iso(),
    }


def build_stage2_fields(
    stage1_fields: Mapping[str, Any],
    raw_row: Mapping[str, Any],
    *,
    updated_at: str = "",
) -> dict[str, Any]:
    """校验并合成 Stage 2B 精确唯一标准商品名（零过滤，保证所有商品均获得归属）。"""
    out = dict(stage1_fields)
    g1 = build_group_l1_key(str(out.get("group_l1") or out.get("canon_brand") or "misc"))
    raw_pname = _WS_RE.sub(" ", str(raw_row.get("product_name") or "").strip())[:140]
    fallback_pname = _WS_RE.sub(" ", str(out.get("canon_clean_desc") or "").strip())[:140] or g1
    product_name = raw_pname or fallback_pname

    extra_tags = _clean_tags(raw_row.get("extra_tags"), limit=4)
    out["canon_tags"] = _clean_tags(list(out.get("canon_tags") or []) + extra_tags, limit=8)
    out["canon_stage"] = 2
    out["canon_listing_type"] = "product"
    out["canon_brand"] = g1
    out["group_l1"] = g1
    out["group_label"] = product_name
    out["group_l2"] = build_group_l2_key(g1, product_name)
    out["canon_source"] = "llm"
    out["canon_updated_at"] = updated_at or utc_now_iso()
    return out


def apply_canonical_fields(offer_or_doc: Any, fields: Mapping[str, Any]) -> Any:
    """将标准清洗与分组字段写入 SupplyOffer 或字典文档。"""
    patch = {k: fields[k] for k in CANON_FIELD_KEYS if k in fields}
    if isinstance(offer_or_doc, dict):
        offer_or_doc.update(patch)
        return offer_or_doc
    if hasattr(offer_or_doc, "model_copy"):
        return offer_or_doc.model_copy(update=patch)
    raise TypeError(f"Unsupported offer object: {type(offer_or_doc).__name__}")


def _is_fatal_ai_config_error(error_text: str) -> bool:
    low = str(error_text or "").lower()
    return any(marker.lower() in low for marker in _FATAL_AI_ERROR_MARKERS)


def _call_gateway_batch(
    *,
    prompt_filename: str,
    variables: dict[str, Any],
    expected_ids: Optional[set[str]],
    required_keys: tuple[str, ...],
    expected_type: type,
    preset_model_group: str,
    timeout: int,
    task_label: str,
) -> tuple[Optional[Any], dict[str, Any]]:
    rendered, p_meta = render_prompt_template(prompt_filename, variables)

    def _validate(data: Any) -> Optional[str]:
        if expected_type is dict:
            if not isinstance(data, dict):
                return "必须返回 JSON 对象"
            return None
        if not isinstance(data, list) or not data:
            return "必须返回非空 JSON 数组"
        matched = 0
        for row in data:
            if not isinstance(row, dict):
                return "数组元素必须是 JSON 对象"
            rid = str(row.get("id") or "").strip()
            if expected_ids is not None and rid in expected_ids:
                matched += 1
            for rk in required_keys:
                if rk not in row:
                    return f"缺少必选字段 {rk}"
        if expected_ids is not None:
            min_match = max(1, int(len(expected_ids) * 0.8))
            if matched < min_match:
                return f"返回 id 覆盖不足 ({matched}/{len(expected_ids)})"
        return None

    return call_llm_json(
        prompt=rendered,
        prompt_meta=p_meta,
        model=None,
        preset_model_group=preset_model_group,
        validator=_validate,
        expected_type=expected_type,
        schema_retries=2,
        retry_times=2,
        timeout=timeout,
        task_label=task_label,
        logger_obj=logger,
    )


def classify_stage1_batch(
    batch_items: list[dict[str, Any]],
    *,
    existing_lines: Iterable[str] = (),
    existing_categories: Iterable[str] = (),
    existing_delivery_forms: Iterable[str] = (),
    preset_model_group: str = "medium",
    timeout: int = 180,
    llm_caller: Optional[Callable[[list[dict[str, Any]], dict[str, Any]], tuple[Optional[list[dict[str, Any]]], dict[str, Any]]]] = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Stage 1：仅基于纯净 title 与成熟产品线参考词表做黑话破译、单轴归线与白话摘要。"""
    if not batch_items:
        return ({}, {"ok": True, "matched": 0, "error": "", "fatal": False, "model_used": ""})

    payload: list[dict[str, Any]] = []
    id_to_key: dict[str, str] = {}
    for idx, item in enumerate(batch_items):
        lid = str(idx)
        id_to_key[lid] = item["canon_key"]
        payload.append({"id": lid, "title": str(item.get("title") or "")[:240]})

    lines = list(dict.fromkeys(str(x).strip() for x in existing_lines if str(x).strip()))[:150]
    cats = list(dict.fromkeys(str(c).strip() for c in existing_categories if str(c).strip()))
    forms = list(dict.fromkeys(str(d).strip() for d in existing_delivery_forms if str(d).strip()))

    if llm_caller is not None:
        raw_list, trace = llm_caller(
            payload,
            {"product_lines": lines, "categories": cats, "delivery_forms": forms},
        )
    else:
        raw_list, trace = _call_gateway_batch(
            prompt_filename=STAGE1_PROMPT_FILENAME,
            variables={
                "EXISTING_LINES_JSON": json.dumps(lines, ensure_ascii=False),
                "EXISTING_CATEGORIES_JSON": json.dumps(cats, ensure_ascii=False),
                "EXISTING_DELIVERY_FORMS_JSON": json.dumps(forms, ensure_ascii=False),
                "ITEMS_JSON": json.dumps(payload, ensure_ascii=False),
            },
            expected_ids=set(id_to_key.keys()),
            required_keys=("id", "category", "product_line", "delivery_form", "clean_desc"),
            expected_type=list,
            preset_model_group=preset_model_group,
            timeout=timeout,
            task_label="supply_stage1_tag",
        )

    err_txt = str((trace or {}).get("error") or "").strip()
    if not (trace or {}).get("ok") or not isinstance(raw_list, list):
        return (
            {},
            {
                "ok": False,
                "matched": 0,
                "error": err_txt or "Stage1 模型未返回有效列表",
                "fatal": _is_fatal_ai_config_error(err_txt),
                "model_used": str((trace or {}).get("model_used") or ""),
            },
        )

    now = utc_now_iso()
    results_by_key: dict[str, dict[str, Any]] = {}
    for row in raw_list:
        if not isinstance(row, Mapping):
            continue
        rid = str(row.get("id") or "").strip()
        ck = id_to_key.get(rid)
        if not ck or ck in results_by_key:
            continue
        results_by_key[ck] = build_stage1_fields(row, canon_key=ck, updated_at=now)

    return (
        results_by_key,
        {
            "ok": bool(results_by_key),
            "matched": len(results_by_key),
            "error": "" if results_by_key else "Stage1 返回未能匹配请求 ID",
            "fatal": False,
            "model_used": str((trace or {}).get("model_used") or ""),
        },
    )


def consolidate_product_lines(
    lines_summary: Mapping[str, list[str]],
    *,
    preset_model_group: str = "medium",
    timeout: int = 180,
    llm_caller: Optional[Callable[[dict[str, list[str]]], tuple[Optional[dict[str, str]], dict[str, Any]]]] = None,
) -> tuple[dict[str, str], dict[str, Any]]:
    """Stage 2A 一级自愈：全局俯瞰所有产品线，合并别名/拼音/母子重名映射表。"""
    clean_summary = {
        _slugify(k, default=""): [str(s).strip()[:120] for s in (v or []) if str(s).strip()][:4]
        for k, v in (lines_summary or {}).items()
        if _slugify(k, default="")
    }
    if len(clean_summary) < 2:
        return ({}, {"ok": True, "error": "", "fatal": False, "model_used": ""})

    if llm_caller is not None:
        raw_map, trace = llm_caller(clean_summary)
    else:
        raw_map, trace = _call_gateway_batch(
            prompt_filename=STAGE2_CONSOLIDATE_LINES_PROMPT_FILENAME,
            variables={"LINES_SUMMARY_JSON": json.dumps(clean_summary, ensure_ascii=False)},
            expected_ids=None,
            required_keys=(),
            expected_type=dict,
            preset_model_group=preset_model_group,
            timeout=timeout,
            task_label="supply_stage2a_consolidate_lines",
        )

    err_txt = str((trace or {}).get("error") or "").strip()
    if not (trace or {}).get("ok") or not isinstance(raw_map, Mapping):
        return (
            {},
            {
                "ok": False,
                "error": err_txt or "Stage2A 产品线归并失败",
                "fatal": _is_fatal_ai_config_error(err_txt),
                "model_used": str((trace or {}).get("model_used") or ""),
            },
        )

    alias_map = _flatten_alias_map(raw_map, valid_keys=set(clean_summary.keys()), slug_normalize=True)
    return (
        alias_map,
        {
            "ok": True,
            "error": "",
            "fatal": False,
            "model_used": str((trace or {}).get("model_used") or ""),
        },
    )


def classify_stage2_batch(
    product_line: str,
    batch_items: list[dict[str, Any]],
    *,
    existing_products: Iterable[str] = (),
    preset_model_group: str = "medium",
    timeout: int = 180,
    llm_caller: Optional[Callable[[list[dict[str, Any]], dict[str, Any]], tuple[Optional[list[dict[str, Any]]], dict[str, Any]]]] = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Stage 2B：在归并后的单一产品线内进行线内精细认亲，映射唯一标准商品名。"""
    if not batch_items:
        return ({}, {"ok": True, "matched": 0, "error": "", "fatal": False, "model_used": ""})

    payload: list[dict[str, Any]] = []
    id_to_key: dict[str, str] = {}
    for idx, item in enumerate(batch_items):
        lid = str(idx)
        id_to_key[lid] = item["canon_key"]
        s1 = item.get("stage1_fields") or {}
        clean_desc = str(item.get("clean_desc") or s1.get("canon_clean_desc") or "")[:240]
        payload.append({"id": lid, "title": str(item.get("title") or "")[:240], "clean_desc": clean_desc})

    all_prods = list(dict.fromkeys(str(p).strip() for p in existing_products if str(p).strip()))
    selected_prods = _select_relevant_existing_products(all_prods, payload, max_candidates=60)

    if llm_caller is not None:
        raw_list, trace = llm_caller(
            payload,
            {"product_line": product_line, "existing_products": selected_prods},
        )
    else:
        raw_list, trace = _call_gateway_batch(
            prompt_filename=STAGE2_PROMPT_FILENAME,
            variables={
                "PRODUCT_LINE": product_line,
                "EXISTING_PRODUCTS_JSON": json.dumps(selected_prods, ensure_ascii=False),
                "ITEMS_JSON": json.dumps(payload, ensure_ascii=False),
            },
            expected_ids=set(id_to_key.keys()),
            required_keys=("id", "product_name"),
            expected_type=list,
            preset_model_group=preset_model_group,
            timeout=timeout,
            task_label="supply_stage2b_group",
        )

    err_txt = str((trace or {}).get("error") or "").strip()
    if not (trace or {}).get("ok") or not isinstance(raw_list, list):
        return (
            {},
            {
                "ok": False,
                "matched": 0,
                "error": err_txt or "Stage2B 模型未返回有效列表",
                "fatal": _is_fatal_ai_config_error(err_txt),
                "model_used": str((trace or {}).get("model_used") or ""),
            },
        )

    now = utc_now_iso()
    rows_by_key: dict[str, dict[str, Any]] = {}
    item_by_key = {it["canon_key"]: it for it in batch_items}
    for row in raw_list:
        if not isinstance(row, Mapping):
            continue
        rid = str(row.get("id") or "").strip()
        ck = id_to_key.get(rid)
        if not ck or ck in rows_by_key:
            continue
        s1_fields = item_by_key[ck]["stage1_fields"]
        rows_by_key[ck] = build_stage2_fields(s1_fields, row, updated_at=now)

    return (
        rows_by_key,
        {
            "ok": bool(rows_by_key),
            "matched": len(rows_by_key),
            "error": "" if rows_by_key else "Stage2B 返回未能匹配请求 ID",
            "fatal": False,
            "model_used": str((trace or {}).get("model_used") or ""),
        },
    )


def consolidate_line_products(
    product_line: str,
    name_counts: Mapping[str, int],
    *,
    preset_model_group: str = "medium",
    timeout: int = 180,
    llm_caller: Optional[Callable[[str, dict[str, int]], tuple[Optional[dict[str, str]], dict[str, Any]]]] = None,
) -> tuple[dict[str, str], dict[str, Any]]:
    """Stage 3 二级自愈：全局审视同一产品线下的所有标准商品名，仅合并纯措辞/等价单位重名。"""
    clean_counts = {
        _WS_RE.sub(" ", str(k or "").strip()): int(v)
        for k, v in (name_counts or {}).items()
        if str(k or "").strip() and int(v or 0) > 0
    }
    if len(clean_counts) < 2:
        return ({}, {"ok": True, "error": "", "fatal": False, "model_used": ""})

    # 超大产品线取频次前 150 个名称做全局终审（控制单次提示词体积与稳定性）
    top_counts = dict(sorted(clean_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:150])

    if llm_caller is not None:
        raw_map, trace = llm_caller(product_line, top_counts)
    else:
        raw_map, trace = _call_gateway_batch(
            prompt_filename=STAGE3_CONSOLIDATE_PRODUCTS_PROMPT_FILENAME,
            variables={
                "PRODUCT_LINE": product_line,
                "NAMES_JSON": json.dumps(top_counts, ensure_ascii=False),
            },
            expected_ids=None,
            required_keys=(),
            expected_type=dict,
            preset_model_group=preset_model_group,
            timeout=timeout,
            task_label="supply_stage3_consolidate_products",
        )

    err_txt = str((trace or {}).get("error") or "").strip()
    if not (trace or {}).get("ok") or not isinstance(raw_map, Mapping):
        return (
            {},
            {
                "ok": False,
                "error": err_txt or "Stage3 商品名自愈归并失败",
                "fatal": _is_fatal_ai_config_error(err_txt),
                "model_used": str((trace or {}).get("model_used") or ""),
            },
        )

    name_map = _flatten_alias_map(raw_map, valid_keys=set(top_counts.keys()), slug_normalize=False)
    return (
        name_map,
        {
            "ok": True,
            "error": "",
            "fatal": False,
            "model_used": str((trace or {}).get("model_used") or ""),
        },
    )


def _get_classify_logger() -> logging.Logger:
    cl_logger = configure_named_logger(
        "virtual_shop.supply.classify",
        log_path=DEFAULT_LOG_DIR / "supply_classify.log",
        max_bytes=_CLASSIFY_LOG_MAX_BYTES,
        backup_count=_CLASSIFY_LOG_BACKUPS,
        stream_level=logging.INFO,
    )
    cl_logger.propagate = False
    return cl_logger


def _write_classify_audit(summary: Mapping[str, Any]) -> None:
    cl_logger = _get_classify_logger()
    cov = summary.get("coverage_pct", 0.0)
    header = (
        f"[CLASSIFY {summary['run_id']}] 完成 | 触发={summary['trigger']} | 模型组={summary.get('model_group', 'medium')} | "
        f"状态={summary['status']} | 耗时={summary['duration_ms']}ms | 本轮更新={summary['offers_updated']}条 "
        f"(缓存={summary['cache_applied']}, S1批={summary['stage1_batches_ok']}/{summary['stage1_batches_total']}, "
        f"S2批={summary['stage2_batches_ok']}/{summary['stage2_batches_total']}, "
        f"自愈线={summary.get('lines_merged_count', 0)} / 自愈品={summary.get('products_merged_count', 0)}) | "
        f"覆盖={summary['active_offers_tagged']}/{summary['active_offers_total']} ({cov}%) | "
        f"产品线={summary['groups_l1_count']} / 标准商品={summary['groups_l2_count']}"
    )
    if summary["status"] in ("ok", "idle"):
        cl_logger.info(header)
    else:
        cl_logger.warning("%s | 说明=%s", header, summary.get("error_summary") or "-")

    if is_file_logging_disabled():
        return

    append_bounded_jsonl(
        DEFAULT_LOG_DIR / "supply_classify_runs.jsonl",
        [json.dumps(dict(summary), ensure_ascii=False)],
        max_bytes=_CLASSIFY_LOG_MAX_BYTES,
        backup_count=2,
    )


def _merge_vocab(target: list[str], additions: Iterable[str], *, cap: int = 300) -> None:
    seen = set(target)
    for item in additions:
        clean = str(item or "").strip()
        if clean and clean != "unknown" and clean not in seen:
            seen.add(clean)
            target.append(clean)
            if len(target) >= cap:
                break


def _format_eta(remaining: int, done: int, elapsed_sec: float) -> str:
    """根据已完成批数与耗时估算剩余时间，样本不足时返回空串。"""
    if done < 2 or elapsed_sec < 1.0 or remaining <= 0:
        return ""
    rate_per_min = done * 60.0 / elapsed_sec
    if rate_per_min <= 0:
        return ""
    eta_min = remaining / rate_per_min
    if eta_min < 1.0:
        return f"预计剩余≈{max(1, int(round(eta_min * 60)))}秒"
    if eta_min < 60.0:
        return f"预计剩余≈{eta_min:.1f}分"
    return f"预计剩余≈{int(eta_min // 60)}小时{int(round(eta_min % 60))}分"


def run_canonicalize_pass(
    store: Any,
    *,
    trigger: str = "manual",
    batch_size: int = 30,
    workers: int = 2,
    max_batches: int = 0,
    retag: bool = False,
    preset_model_group: str = "medium",
    timeout: int = 180,
    stage1_caller: Optional[Callable[[list[dict[str, Any]], dict[str, Any]], tuple[Optional[list[dict[str, Any]]], dict[str, Any]]]] = None,
    stage2_caller: Optional[Callable[[list[dict[str, Any]], dict[str, Any]], tuple[Optional[list[dict[str, Any]]], dict[str, Any]]]] = None,
    line_consolidator_caller: Optional[Callable[[dict[str, list[str]]], tuple[Optional[dict[str, str]], dict[str, Any]]]] = None,
    product_consolidator_caller: Optional[Callable[[str, dict[str, int]], tuple[Optional[dict[str, str]], dict[str, Any]]]] = None,
    stop_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    """
    执行一轮全量/增量「零过滤 · 单主线 · 两级自愈」统一清洗与分组：
    - 阶段 0：按纯净 title 生成 canon_key，命中缓存直填（stage=2 直接完成，stage=1 直送阶段 2B）；
    - 阶段 1：黑话破译 + 单轴 product_line 归拢（成熟词 >=2 次才入公共参考词表防污染）；
    - 阶段 2A：Stage 1 全部结束后执行一次全局产品线自愈归并（合并别名/拼音/母子重名）；
    - 阶段 2B：在各统一产品线内逐批认亲映射最终标准商品名（超大线自动按相关性召回候选）；
    - 阶段 3：按产品线全局自愈合并纯措辞/等价单位重名商品名。
    """
    started_iso = utc_now_iso()
    t0 = time.perf_counter()
    run_id = uuid.uuid4().hex[:12]
    prompt_sha1 = get_canonical_prompt_sha1()
    norm_group = (preset_model_group or "medium").strip().lower()
    if norm_group not in ("low", "medium", "high"):
        norm_group = "medium"

    store.ping()
    store.ensure_indexes()

    docs = store.list_offers_for_canonicalize(only_untagged=(not retag))
    total_active = store.count_all_active_offers()

    missing_ck_rows: list[tuple[str, str, str]] = []
    pending_by_key: dict[str, dict[str, Any]] = {}
    for d in docs:
        ck = str(d.get("canon_key") or "").strip() or compute_canon_key(d)
        if str(d.get("canon_key") or "").strip() != ck:
            missing_ck_rows.append((str(d["source_id"]), str(d["external_id"]), ck))
        bucket = pending_by_key.get(ck)
        if bucket is None:
            pending_by_key[ck] = {
                "canon_key": ck,
                "title": str(d.get("title") or ""),
                "count": 1,
                "has_instock": d.get("in_stock") is True,
            }
        else:
            bucket["count"] += 1
            if d.get("in_stock") is True and not bucket["has_instock"]:
                bucket["has_instock"] = True

    if missing_ck_rows and hasattr(store, "bulk_set_offer_canon_keys"):
        store.bulk_set_offer_canon_keys(missing_ck_rows)

    cache_applied = 0
    stage1_batches_ok = 0
    stage1_batches_failed = 0
    stage1_batches_total = 0
    stage2_batches_ok = 0
    stage2_batches_failed = 0
    stage2_batches_total = 0
    lines_merged_count = 0
    products_merged_count = 0
    llm_keys_tagged = 0
    llm_offers_applied = 0
    warning_notes: list[str] = []
    fatal_error = ""

    # Stage 2B 候选池：{canon_key: {"canon_key", "title", "count", "has_instock", "stage1_fields"}}
    stage2_pool: dict[str, dict[str, Any]] = {}

    pending_keys = list(pending_by_key.keys())
    if pending_keys and not retag:
        cached_map = store.get_canonical_cache_map(pending_keys)
        stage2_cache: dict[str, dict[str, Any]] = {}
        stage1_cache: dict[str, dict[str, Any]] = {}
        for ck, entry in cached_map.items():
            c_stage = int(entry.get("canon_stage") or 0)
            if c_stage >= 2:
                stage2_cache[ck] = entry
                pending_by_key.pop(ck, None)
            elif c_stage == 1 and (entry.get("group_l1") or entry.get("canon_brand")):
                norm_entry = dict(entry)
                if not norm_entry.get("group_l1"):
                    norm_entry["group_l1"] = build_group_l1_key(str(norm_entry.get("canon_brand") or "misc"))
                stage1_cache[ck] = norm_entry
                item_meta = pending_by_key.pop(ck, None)
                if item_meta is not None:
                    stage2_pool[ck] = {**item_meta, "stage1_fields": norm_entry}
        if stage2_cache:
            cache_applied += store.apply_canonical_cache_to_offers(stage2_cache, only_untagged=True)
        if stage1_cache:
            store.apply_canonical_cache_to_offers(stage1_cache, only_untagged=True)

    safe_batch = max(1, min(int(batch_size), 50))
    # 上限 32 并发既放行高并发（如 20 路）消除慢节点拖累，又避免打穿本地网关与 Mongo 连接池
    safe_workers = max(1, min(int(workers), 32))
    abort_event = threading.Event()
    used_models: set[str] = set()
    cl_logger = _get_classify_logger()

    def _should_stop() -> bool:
        return abort_event.is_set() or (stop_event is not None and stop_event.is_set())

    budget_left = int(max_batches) if int(max_batches) > 0 else 10**9

    # ---------------- STAGE 1 ----------------
    stage1_items = sorted(
        pending_by_key.values(),
        key=lambda x: (0 if x["has_instock"] else 1, -x["count"], x["canon_key"]),
    )
    stage1_batches = [
        stage1_items[i : i + safe_batch]
        for i in range(0, len(stage1_items), safe_batch)
    ][:budget_left]
    stage1_batches_total = len(stage1_batches)
    budget_left = max(0, budget_left - stage1_batches_total)

    line_freq: Counter[str] = Counter()
    if retag:
        live_cats = list(SEED_CATEGORIES)
        live_forms = list(SEED_DELIVERY_FORMS)
    else:
        db_tax = (
            store.get_stage1_taxonomy(line_limit=200, min_line_count=1)
            if hasattr(store, "get_stage1_taxonomy")
            else {}
        )
        raw_counts = db_tax.get("product_line_counts")
        if isinstance(raw_counts, Mapping) and raw_counts:
            for lk, lv in raw_counts.items():
                clean_lk = _slugify(lk, default="")
                if clean_lk and int(lv or 0) > 0:
                    line_freq[clean_lk] += int(lv)
        else:
            for lk in (db_tax.get("product_lines") or db_tax.get("brands") or []):
                clean_lk = _slugify(lk, default="")
                if clean_lk:
                    line_freq[clean_lk] = max(line_freq[clean_lk], 2)
        live_cats = list(SEED_CATEGORIES)
        _merge_vocab(live_cats, db_tax.get("categories") or [], cap=60)
        live_forms = list(SEED_DELIVERY_FORMS)
        _merge_vocab(live_forms, db_tax.get("delivery_forms") or [], cap=40)

    initial_mature_lines = [k for k, v in line_freq.most_common(150) if v >= 2 and k != "misc"]
    # 仅在全新空库尚无成熟产品线或显式重刷时单批热身建词表；续跑场景直接开启全量并发避免慢节点拖累其余通道
    need_warmup = (not initial_mature_lines) or retag

    if stage1_batches_total > 0 or stage2_pool:
        cl_logger.info(
            "[CLASSIFY %s] 启动 | 触发=%s | 模型组=%s | 阶段1待标=%d唯一标题 (%d批) | 阶段2续跑=%d唯一标题 | 缓存直达=%d条",
            run_id,
            trigger,
            norm_group,
            len(stage1_items),
            stage1_batches_total,
            len(stage2_pool),
            cache_applied,
        )

    s1_done = 0
    s1_start_ts = time.perf_counter()
    s1_last_log = s1_start_ts

    def _s1_vocab_snapshot() -> tuple[list[str], list[str], list[str]]:
        mature = [k for k, v in line_freq.most_common(150) if v >= 2 and k != "misc"]
        return mature, list(live_cats), list(live_forms)

    def _apply_stage1_result(
        b_idx: int,
        b_items: list[dict[str, Any]],
        res_pair: tuple[dict[str, dict[str, Any]], dict[str, Any]],
        *,
        in_flight_count: int = 0,
    ) -> None:
        nonlocal s1_done, s1_last_log, stage1_batches_ok, stage1_batches_failed
        nonlocal llm_keys_tagged, llm_offers_applied, fatal_error
        s1_done += 1
        fields_map, meta = res_pair
        m_used = str(meta.get("model_used") or "").strip()
        if m_used:
            used_models.add(m_used)
        if meta.get("ok") and fields_map:
            stage1_batches_ok += 1
            sample_lookup = {it["canon_key"]: it for it in b_items}
            cache_docs_s1: dict[str, dict[str, Any]] = {}
            new_cats: list[str] = []
            new_forms: list[str] = []
            for ck, fields in fields_map.items():
                smp = sample_lookup.get(ck) or {}
                cache_docs_s1[ck] = {
                    **fields,
                    "prompt_sha1": prompt_sha1,
                    "sample_title": smp.get("title", ""),
                }
                pline = str(fields.get("group_l1") or "").strip()
                if pline:
                    line_freq[pline] += 1
                new_cats.append(fields.get("canon_category", ""))
                new_forms.append(fields.get("canon_delivery_form", ""))
                if smp:
                    stage2_pool[ck] = {**smp, "stage1_fields": fields}
            _merge_vocab(live_cats, new_cats, cap=60)
            _merge_vocab(live_forms, new_forms, cap=40)
            if cache_docs_s1:
                store.upsert_canonical_cache_batch(list(cache_docs_s1.values()))
                applied = store.apply_canonical_cache_to_offers(cache_docs_s1, only_untagged=(not retag))
                llm_keys_tagged += len(cache_docs_s1)
                llm_offers_applied += applied
        else:
            stage1_batches_failed += 1
            err_msg = str(meta.get("error") or "未知错误")
            if meta.get("fatal"):
                if not fatal_error:
                    fatal_error = err_msg
                    abort_event.set()
            elif len(warning_notes) < 8:
                wt = f"S1-batch#{b_idx + 1} 失败: {err_msg[:140]}"
                warning_notes.append(wt)
                cl_logger.warning("[CLASSIFY %s] [BATCH_WARN] %s", run_id, wt)

        now_p = time.perf_counter()
        if (
            not _should_stop()
            and stage1_batches_total > 0
            and (s1_done == 1 or s1_done == stage1_batches_total or (now_p - s1_last_log) >= 5.0)
        ):
            s1_last_log = now_p
            pct = s1_done * 100.0 / stage1_batches_total
            elapsed_s1 = now_p - s1_start_ts
            mature_cnt = sum(1 for k, v in line_freq.items() if v >= 2 and k != "misc")
            parts = [
                f"[CLASSIFY {run_id}] 阶段1进度",
                f"批={s1_done}/{stage1_batches_total} ({pct:.1f}%)",
            ]
            if elapsed_s1 >= 0.5:
                parts.append(f"速度={s1_done * 60.0 / elapsed_s1:.1f}批/分")
            eta_s1 = _format_eta(stage1_batches_total - s1_done, s1_done, elapsed_s1)
            if eta_s1:
                parts.append(eta_s1)
            if in_flight_count > 0:
                parts.append(f"进行中={in_flight_count}路")
            parts.append(f"产品线(全部/成熟)={len(line_freq)}/{mature_cnt}")
            parts.append(f"累计写入={llm_offers_applied}条")
            if stage1_batches_failed > 0:
                parts.append(f"失败={stage1_batches_failed}批")
            cl_logger.info(" | ".join(parts))

    remaining_s1: list[tuple[int, list[dict[str, Any]]]] = []
    if stage1_batches_total > 0 and not _should_stop():
        if need_warmup:
            if safe_workers > 1 and stage1_batches_total > 1:
                cl_logger.info(
                    "[CLASSIFY %s] 阶段1热身 | 首次建词表先跑第 1/%d 批，完成后立即开启 %d 路并发...",
                    run_id,
                    stage1_batches_total,
                    safe_workers,
                )
            mature_0, cats_0, forms_0 = _s1_vocab_snapshot()
            res_0 = classify_stage1_batch(
                stage1_batches[0],
                existing_lines=mature_0,
                existing_categories=cats_0,
                existing_delivery_forms=forms_0,
                preset_model_group=norm_group,
                timeout=timeout,
                llm_caller=stage1_caller,
            )
            _apply_stage1_result(0, stage1_batches[0], res_0, in_flight_count=0)
            remaining_s1 = list(enumerate(stage1_batches[1:], 1))
        else:
            remaining_s1 = list(enumerate(stage1_batches, 0))

    if remaining_s1 and not _should_stop():
        if safe_workers == 1:
            for b_idx, b_items in remaining_s1:
                if _should_stop():
                    break
                m_snap, c_snap, f_snap = _s1_vocab_snapshot()
                res_b = classify_stage1_batch(
                    b_items,
                    existing_lines=m_snap,
                    existing_categories=c_snap,
                    existing_delivery_forms=f_snap,
                    preset_model_group=norm_group,
                    timeout=timeout,
                    llm_caller=stage1_caller,
                )
                _apply_stage1_result(b_idx, b_items, res_b, in_flight_count=0)
        else:
            init_window = min(safe_workers, len(remaining_s1))
            cl_logger.info(
                "[CLASSIFY %s] 阶段1并发启动 | 并行窗口=%d路 | 待执行=%d批 | 已有成熟产品线=%d个 | 正在向模型派发...",
                run_id,
                init_window,
                len(remaining_s1),
                len(initial_mature_lines),
            )
            with ThreadPoolExecutor(max_workers=safe_workers) as pool:
                in_flight: dict[Any, tuple[int, list[dict[str, Any]]]] = {}
                next_pos = 0

                def _fill_s1_window() -> None:
                    nonlocal next_pos
                    while len(in_flight) < safe_workers and next_pos < len(remaining_s1) and not _should_stop():
                        b_idx, b_items = remaining_s1[next_pos]
                        next_pos += 1
                        m_snap, c_snap, f_snap = _s1_vocab_snapshot()
                        fut = pool.submit(
                            classify_stage1_batch,
                            b_items,
                            existing_lines=m_snap,
                            existing_categories=c_snap,
                            existing_delivery_forms=f_snap,
                            preset_model_group=norm_group,
                            timeout=timeout,
                            llm_caller=stage1_caller,
                        )
                        in_flight[fut] = (b_idx, b_items)

                _fill_s1_window()
                while in_flight:
                    done_futs, _ = wait(in_flight.keys(), timeout=15.0, return_when=FIRST_COMPLETED)
                    if not done_futs:
                        if not _should_stop():
                            pct_w = s1_done * 100.0 / stage1_batches_total if stage1_batches_total else 0.0
                            cl_logger.info(
                                "[CLASSIFY %s] 阶段1等待返回 | 已完成=%d/%d (%.1f%%) | 进行中=%d路并行请求 | 已运行=%.0f秒",
                                run_id,
                                s1_done,
                                stage1_batches_total,
                                pct_w,
                                len(in_flight),
                                time.perf_counter() - s1_start_ts,
                            )
                        continue
                    for fut in done_futs:
                        b_idx, b_items = in_flight.pop(fut)
                        try:
                            res_b = fut.result()
                        except Exception as exc:
                            res_b = ({}, {"ok": False, "error": format_exc_summary(exc), "fatal": False})
                        active_now = min(safe_workers, len(in_flight) + (len(remaining_s1) - next_pos))
                        _apply_stage1_result(b_idx, b_items, res_b, in_flight_count=active_now)
                    _fill_s1_window()

    # ---------------- STAGE 2A: 全局产品线自愈归并 ----------------
    affected_lines: set[str] = set()
    if (stage1_batches_ok > 0 or stage2_pool) and not _should_stop():
        if hasattr(store, "get_product_lines_summary"):
            lines_summary = store.get_product_lines_summary(limit=300, samples_per_line=4)
        else:
            lines_summary = {}
        if not lines_summary and stage2_pool:
            for item in stage2_pool.values():
                s1f = item["stage1_fields"]
                pl = str(s1f.get("group_l1") or "").strip()
                desc = str(s1f.get("canon_clean_desc") or item.get("title") or "").strip()
                if pl and desc:
                    arr = lines_summary.setdefault(pl, [])
                    if len(arr) < 4 and desc not in arr:
                        arr.append(desc)

        if len(lines_summary) >= 2:
            cl_logger.info(
                "[CLASSIFY %s] 阶段2A启动 | 正在全局审视 %d 条产品线别名并自愈合并...",
                run_id,
                len(lines_summary),
            )
            alias_map, meta2a = consolidate_product_lines(
                lines_summary,
                preset_model_group=norm_group,
                timeout=timeout,
                llm_caller=line_consolidator_caller,
            )
            m_used = str(meta2a.get("model_used") or "").strip()
            if m_used:
                used_models.add(m_used)
            if meta2a.get("fatal"):
                fatal_error = fatal_error or str(meta2a.get("error") or "Stage2A fatal")
                abort_event.set()
            elif not meta2a.get("ok"):
                wt = f"S2A 失败: {str(meta2a.get('error') or '')[:140]}"
                if len(warning_notes) < 8:
                    warning_notes.append(wt)
                cl_logger.warning("[CLASSIFY %s] [BATCH_WARN] %s", run_id, wt)
            elif alias_map:
                lines_merged_count = len(alias_map)
                if hasattr(store, "merge_product_lines"):
                    store.merge_product_lines(alias_map)
                for item in stage2_pool.values():
                    s1f = item["stage1_fields"]
                    old_pl = str(s1f.get("group_l1") or "").strip()
                    if old_pl in alias_map:
                        new_pl = alias_map[old_pl]
                        s1f["group_l1"] = new_pl
                        s1f["canon_brand"] = new_pl
                affected_lines.update(alias_map.values())
                cl_logger.info("[CLASSIFY %s] 阶段2A产品线自愈 | 归并别名=%d项 (%s)", run_id, lines_merged_count, alias_map)
            else:
                cl_logger.info("[CLASSIFY %s] 阶段2A完成 | 审视 %d 条产品线，无需合并别名", run_id, len(lines_summary))

    # ---------------- STAGE 2B: 产品线内精细认亲 ----------------
    buckets_by_line: dict[str, list[dict[str, Any]]] = {}
    for item in stage2_pool.values():
        g1 = str(item["stage1_fields"].get("group_l1") or "misc").strip() or "misc"
        buckets_by_line.setdefault(g1, []).append(item)

    ordered_lines: list[tuple[str, list[list[dict[str, Any]]]]] = []
    for g1, b_items in sorted(
        buckets_by_line.items(),
        key=lambda kv: (-sum(int(x.get("count") or 1) for x in kv[1]), -len(kv[1]), kv[0]),
    ):
        if budget_left <= 0:
            break
        sorted_b = sorted(b_items, key=lambda x: (0 if x.get("has_instock") else 1, -int(x.get("count") or 1), x["canon_key"]))
        b_chunks = [sorted_b[i : i + safe_batch] for i in range(0, len(sorted_b), safe_batch)][:budget_left]
        if b_chunks:
            budget_left -= len(b_chunks)
            stage2_batches_total += len(b_chunks)
            ordered_lines.append((g1, b_chunks))

    touched_lines: set[str] = set()
    stage2_lock = threading.Lock()
    s2_start_ts = time.perf_counter()
    s2_last_log = s2_start_ts
    s2_lines_done = 0

    def _process_line(g1: str, b_chunks: list[list[dict[str, Any]]]) -> None:
        nonlocal stage2_batches_ok, stage2_batches_failed, llm_keys_tagged, llm_offers_applied, fatal_error
        nonlocal s2_last_log, s2_lines_done
        if retag or not hasattr(store, "get_stage2_bucket_products"):
            existing_prods: list[str] = []
        else:
            existing_prods = list(store.get_stage2_bucket_products(g1, limit=300))

        for chunk_idx, chunk in enumerate(b_chunks):
            if _should_stop():
                break
            fields_map, meta = classify_stage2_batch(
                g1,
                chunk,
                existing_products=existing_prods,
                preset_model_group=norm_group,
                timeout=timeout,
                llm_caller=stage2_caller,
            )
            m_used = str(meta.get("model_used") or "").strip()
            with stage2_lock:
                if m_used:
                    used_models.add(m_used)
                if meta.get("ok") and fields_map:
                    stage2_batches_ok += 1
                    touched_lines.add(g1)
                    cache_docs_s2: dict[str, dict[str, Any]] = {}
                    sample_lookup = {it["canon_key"]: it for it in chunk}
                    for ck, fields in fields_map.items():
                        smp = sample_lookup.get(ck) or {}
                        cache_docs_s2[ck] = {
                            **fields,
                            "prompt_sha1": prompt_sha1,
                            "sample_title": smp.get("title", ""),
                        }
                        pname = str(fields.get("group_label") or "").strip()
                        if pname and pname not in existing_prods and len(existing_prods) < 400:
                            existing_prods.append(pname)
                    store.upsert_canonical_cache_batch(list(cache_docs_s2.values()))
                    applied = store.apply_canonical_cache_to_offers(cache_docs_s2, only_untagged=False)
                    llm_offers_applied += applied
                    llm_keys_tagged += len(cache_docs_s2)
                else:
                    stage2_batches_failed += 1
                    err_msg = str(meta.get("error") or "未知错误")
                    if meta.get("fatal"):
                        if not fatal_error:
                            fatal_error = err_msg
                            abort_event.set()
                    elif len(warning_notes) < 8:
                        wt = f"S2[{g1}]#{chunk_idx + 1} 失败: {err_msg[:140]}"
                        warning_notes.append(wt)
                        cl_logger.warning("[CLASSIFY %s] [BATCH_WARN] %s", run_id, wt)

                if chunk_idx == len(b_chunks) - 1:
                    s2_lines_done += 1
                s2_done_batches = stage2_batches_ok + stage2_batches_failed
                now_p = time.perf_counter()
                if (
                    not _should_stop()
                    and stage2_batches_total > 0
                    and (
                        s2_done_batches == 1
                        or s2_done_batches == stage2_batches_total
                        or (now_p - s2_last_log) >= 5.0
                    )
                ):
                    s2_last_log = now_p
                    pct2 = s2_done_batches * 100.0 / stage2_batches_total
                    elapsed_s2 = now_p - s2_start_ts
                    parts2 = [
                        f"[CLASSIFY {run_id}] 阶段2B进度",
                        f"S2批={s2_done_batches}/{stage2_batches_total} ({pct2:.1f}%)",
                        f"产品线={s2_lines_done}/{len(ordered_lines)}",
                        f"当前线={g1}",
                    ]
                    if elapsed_s2 >= 0.5:
                        parts2.append(f"速度={s2_done_batches * 60.0 / elapsed_s2:.1f}批/分")
                    eta2 = _format_eta(stage2_batches_total - s2_done_batches, s2_done_batches, elapsed_s2)
                    if eta2:
                        parts2.append(eta2)
                    parts2.append(f"累计更新={llm_offers_applied}条")
                    if stage2_batches_failed > 0:
                        parts2.append(f"失败={stage2_batches_failed}批")
                    cl_logger.info(" | ".join(parts2))

    if ordered_lines and not _should_stop():
        s2_workers = min(safe_workers, len(ordered_lines))
        cl_logger.info(
            "[CLASSIFY %s] 阶段2B启动 | 待归并产品线=%d条 (共%d批) | 并行=%d路",
            run_id,
            len(ordered_lines),
            stage2_batches_total,
            s2_workers,
        )
        s2_start_ts = time.perf_counter()
        s2_last_log = s2_start_ts
        if s2_workers == 1 or len(ordered_lines) == 1:
            for g1, chunks in ordered_lines:
                if _should_stop():
                    break
                _process_line(g1, chunks)
        else:
            with ThreadPoolExecutor(max_workers=s2_workers) as pool:
                pending_s2 = {pool.submit(_process_line, g1, chunks) for g1, chunks in ordered_lines}
                while pending_s2:
                    done_s2, pending_s2 = wait(pending_s2, timeout=15.0, return_when=FIRST_COMPLETED)
                    if not done_s2:
                        if not _should_stop():
                            with stage2_lock:
                                s2_done_now = stage2_batches_ok + stage2_batches_failed
                            pct2 = s2_done_now * 100.0 / stage2_batches_total if stage2_batches_total else 0.0
                            cl_logger.info(
                                "[CLASSIFY %s] 阶段2B等待返回 | 已完成批=%d/%d (%.1f%%) | 剩余产品线=%d条 | 已运行=%.0f秒",
                                run_id,
                                s2_done_now,
                                stage2_batches_total,
                                pct2,
                                len(pending_s2),
                                time.perf_counter() - s2_start_ts,
                            )
                        continue
                    for fut in done_s2:
                        try:
                            fut.result()
                        except Exception as exc:
                            with stage2_lock:
                                if len(warning_notes) < 8:
                                    warning_notes.append(f"S2 线执行异常: {format_exc_summary(exc)}")

    # ---------------- STAGE 3: 线内标准商品名全局自愈 ----------------
    lines_to_audit = sorted((touched_lines | affected_lines) - {""})
    if lines_to_audit and not _should_stop() and hasattr(store, "get_line_product_counts"):
        line_count_jobs: list[tuple[str, dict[str, int]]] = []
        for g1 in lines_to_audit:
            counts = store.get_line_product_counts(g1, limit=200)
            if len(counts) >= 2:
                line_count_jobs.append((g1, counts))

        def _audit_line_products(g1: str, counts: dict[str, int]) -> tuple[str, dict[str, str], dict[str, Any]]:
            nmap, m3 = consolidate_line_products(
                g1,
                counts,
                preset_model_group=norm_group,
                timeout=timeout,
                llm_caller=product_consolidator_caller,
            )
            return g1, nmap, m3

        if line_count_jobs:
            cl_logger.info(
                "[CLASSIFY %s] 阶段3启动 | 正在终审 %d 条产品线标准商品名重名...",
                run_id,
                len(line_count_jobs),
            )
            with ThreadPoolExecutor(max_workers=min(safe_workers, len(line_count_jobs))) as pool:
                futs3 = [pool.submit(_audit_line_products, g1, cnts) for g1, cnts in line_count_jobs]
                for fut in as_completed(futs3):
                    g1, nmap, m3 = fut.result()
                    m_used = str(m3.get("model_used") or "").strip()
                    if m_used:
                        used_models.add(m_used)
                    if m3.get("fatal"):
                        fatal_error = fatal_error or str(m3.get("error") or "Stage3 fatal")
                        abort_event.set()
                    elif nmap and hasattr(store, "merge_product_names"):
                        store.merge_product_names(g1, nmap)
                        products_merged_count += len(nmap)
            if products_merged_count > 0:
                cl_logger.info(
                    "[CLASSIFY %s] 阶段3完成 | 终审 %d 条产品线 | 合并纯措辞重名=%d组",
                    run_id,
                    len(line_count_jobs),
                    products_merged_count,
                )
            else:
                cl_logger.info(
                    "[CLASSIFY %s] 阶段3完成 | 终审 %d 条产品线 | 无需合并重名",
                    run_id,
                    len(line_count_jobs),
                )

    stats_after = store.get_canonical_stats()
    active_tagged = int(stats_after.get("active_tagged") or 0)
    total_offers = int(stats_after.get("total_active") or total_active)
    coverage_pct = round(active_tagged * 100.0 / total_offers, 1) if total_offers > 0 else 100.0

    total_batches_planned = stage1_batches_total + stage2_batches_total
    total_batches_ok = stage1_batches_ok + stage2_batches_ok
    total_batches_failed = stage1_batches_failed + stage2_batches_failed

    if fatal_error:
        status = "skipped_no_key" if "密钥" in fatal_error else "auth_error"
    elif total_batches_failed > 0 and total_batches_ok == 0 and total_batches_planned > 0:
        status = "error"
    elif total_batches_failed > 0 or (stop_event is not None and stop_event.is_set() and total_batches_ok < total_batches_planned):
        status = "partial"
    elif cache_applied == 0 and llm_offers_applied == 0 and total_batches_planned == 0:
        status = "idle"
    else:
        status = "ok"

    summary: dict[str, Any] = {
        "run_id": run_id,
        "trigger": trigger,
        "started_at": started_iso,
        "finished_at": utc_now_iso(),
        "duration_ms": int((time.perf_counter() - t0) * 1000),
        "status": status,
        "model_group": norm_group,
        "prompt_sha1": prompt_sha1,
        "models_used": sorted(used_models),
        "active_offers_total": total_offers,
        "active_offers_tagged": active_tagged,
        "pending_after": max(0, total_offers - active_tagged),
        "coverage_pct": coverage_pct,
        "cache_applied": cache_applied,
        "stage1_batches_total": stage1_batches_total,
        "stage1_batches_ok": stage1_batches_ok,
        "stage1_batches_failed": stage1_batches_failed,
        "stage2_batches_total": stage2_batches_total,
        "stage2_batches_ok": stage2_batches_ok,
        "stage2_batches_failed": stage2_batches_failed,
        "lines_merged_count": lines_merged_count,
        "products_merged_count": products_merged_count,
        "llm_batches_total": total_batches_planned,
        "llm_batches_ok": total_batches_ok,
        "llm_batches_failed": total_batches_failed,
        "llm_keys_tagged": llm_keys_tagged,
        "llm_offers_applied": llm_offers_applied,
        "offers_updated": cache_applied + llm_offers_applied,
        "groups_l1_count": int(stats_after.get("groups_l1_count") or 0),
        "groups_l2_count": int(stats_after.get("groups_l2_count") or 0),
        "by_category": stats_after.get("by_category") or [],
        "error_summary": fatal_error or (warning_notes[0] if warning_notes else ""),
    }

    if hasattr(store, "save_classify_run_summary"):
        store.save_classify_run_summary(summary)

    _write_classify_audit(summary)
    return summary
