# -*- coding: utf-8 -*-
"""Layer 1 统一两阶段 AI 语义打标与精细同品分组引擎（SSOT）。

设计原则：
1. 纯净统一输入：全库所有来源走同一条 AI 通道（100% 仅基于纯净 title），绝不维护各源特判或硬编码翻译字典；
2. 阶段 1（通用打标与粗分准入）：动态复用并扩充 category / brand / delivery_form 词表，分离 groupable / standalone / excluded；
3. 阶段 2（粗组内精细认亲）：按 group_l1 分桶，桶内逐批串行并动态传承已有 product_name，严防偷懒乱合并。
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional

from core.ai.llm_gateway import call_llm_json, render_prompt_template
from core.logging_utils import configure_named_logger, format_exc_summary, is_file_logging_disabled
from core.paths import DEFAULT_LOG_DIR, PROMPT_DIR
from core.runtime_io import append_bounded_jsonl, load_prompt_cached
from supply.base import utc_now_iso

logger = logging.getLogger("virtual_shop.supply.canonicalizer")

STAGE1_PROMPT_FILENAME = "offer_stage1_tag.md"
STAGE2_PROMPT_FILENAME = "offer_stage2_group.md"
_CLASSIFY_LOG_MAX_BYTES = 5 * 1024 * 1024
_CLASSIFY_LOG_BACKUPS = 3

_WS_RE = re.compile(r"\s+")
_SLUG_INVALID_RE = re.compile(r"[^a-z0-9]+")

ALLOWED_ELIGIBILITIES: tuple[str, ...] = ("groupable", "standalone", "excluded")

SEED_CATEGORIES: tuple[str, ...] = (
    "subscription",
    "account",
    "giftcard",
    "credits",
    "software",
    "game",
    "service",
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
    """返回当前两阶段提示词模板联合 SHA1 短指纹，用于缓存溯源。"""
    parts: list[str] = []
    for fname in (STAGE1_PROMPT_FILENAME, STAGE2_PROMPT_FILENAME):
        try:
            parts.append(load_prompt_cached(PROMPT_DIR / fname))
        except OSError:
            parts.append("missing")
    return hashlib.sha1("\n---\n".join(parts).encode("utf-8")).hexdigest()[:12]


def build_group_l1_key(category: str, brand: str, delivery_form: str) -> str:
    """构造 Stage 1 通用粗分组键（缺品牌或大类时拒绝成组，Fail-Closed）。"""
    cat = _slugify(category, default="")
    br = _slugify(brand, default="")
    df = _slugify(delivery_form, default="unknown")
    if not cat or cat == "unknown" or not br or br == "unknown":
        return ""
    return f"{cat}::{br}::{df}"


def build_group_l2_key(group_l1: str, product_name: str) -> str:
    """基于 Stage 1 粗组与 Stage 2 标准唯一商品名生成确定性、URL 安全的精确组键。"""
    clean_g1 = str(group_l1 or "").strip()
    clean_name = _WS_RE.sub(" ", str(product_name or "").strip()).lower()
    if not clean_g1 or not clean_name:
        return ""
    digest = hashlib.sha1(clean_name.encode("utf-8")).hexdigest()[:10]
    return f"{clean_g1}::{digest}"


def build_stage1_fields(
    raw_row: Mapping[str, Any],
    *,
    canon_key: str = "",
    updated_at: str = "",
) -> dict[str, Any]:
    """校验并生成 Stage 1 通用标签与粗分组字段。"""
    elig = str(raw_row.get("eligibility") or "standalone").strip().lower()
    if elig not in ALLOWED_ELIGIBILITIES:
        elig = "standalone"

    category = _slugify(raw_row.get("category"), default="unknown", max_len=40)
    brand = _slugify(raw_row.get("brand"), default="", max_len=48)
    delivery_form = _slugify(raw_row.get("delivery_form"), default="unknown", max_len=40)
    tags = _clean_tags(raw_row.get("tags"), limit=6)

    if elig == "excluded":
        category = category or "excluded"
        group_l1 = ""
        canon_stage = 2
    elif elig == "groupable":
        group_l1 = build_group_l1_key(category, brand, delivery_form)
        if not group_l1:
            # Fail-Closed：标准品却缺核心品类或品牌，降级为独立展示绝不乱凑组
            elig = "standalone"
            canon_stage = 2
        else:
            canon_stage = 1
    else:
        group_l1 = ""
        canon_stage = 2

    return {
        "canon_key": canon_key,
        "canon_stage": canon_stage,
        "canon_listing_type": elig,
        "canon_category": category,
        "canon_brand": brand,
        "canon_delivery_form": delivery_form,
        "group_l1": group_l1,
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
    """校验并合成 Stage 2 组内精细同品名与精确分组键（支持 Stage 2 二次否决降级）。"""
    out = dict(stage1_fields)
    groupable = raw_row.get("groupable") is True
    product_name = _WS_RE.sub(" ", str(raw_row.get("product_name") or "").strip())[:140]
    extra_tags = _clean_tags(raw_row.get("extra_tags"), limit=4)

    merged_tags = _clean_tags(list(out.get("canon_tags") or []) + extra_tags, limit=8)
    out["canon_tags"] = merged_tags
    out["canon_stage"] = 2
    out["canon_source"] = "llm"
    out["canon_updated_at"] = updated_at or utc_now_iso()

    g1 = str(out.get("group_l1") or "").strip()
    if groupable and product_name and g1:
        out["canon_listing_type"] = "groupable"
        out["group_label"] = product_name
        out["group_l2"] = build_group_l2_key(g1, product_name)
    else:
        # Stage 2 否决：退回为不可合并独品，保留已有标签与搜索属性
        out["canon_listing_type"] = "standalone"
        out["group_l1"] = ""
        out["group_l2"] = ""
        out["group_label"] = ""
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
    expected_ids: set[str],
    required_keys: tuple[str, ...],
    preset_model_group: str,
    timeout: int,
    task_label: str,
) -> tuple[Optional[list[dict[str, Any]]], dict[str, Any]]:
    rendered, p_meta = render_prompt_template(prompt_filename, variables)

    def _validate(data: Any) -> Optional[str]:
        if not isinstance(data, list) or not data:
            return "必须返回非空 JSON 数组"
        matched = 0
        for row in data:
            if not isinstance(row, dict):
                return "数组元素必须是 JSON 对象"
            rid = str(row.get("id") or "").strip()
            if rid in expected_ids:
                matched += 1
            for rk in required_keys:
                if rk not in row:
                    return f"缺少必选字段 {rk}"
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
        expected_type=list,
        schema_retries=2,
        retry_times=2,
        timeout=timeout,
        task_label=task_label,
        logger_obj=logger,
    )


def classify_stage1_batch(
    batch_items: list[dict[str, Any]],
    *,
    existing_categories: Iterable[str] = (),
    existing_brands: Iterable[str] = (),
    existing_delivery_forms: Iterable[str] = (),
    preset_model_group: str = "low",
    timeout: int = 180,
    llm_caller: Optional[Callable[[list[dict[str, Any]], dict[str, Any]], tuple[Optional[list[dict[str, Any]]], dict[str, Any]]]] = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Stage 1：仅基于纯净 title 与动态词表进行通用初步打标、准入分诊与粗分组。"""
    if not batch_items:
        return ({}, {"ok": True, "matched": 0, "error": "", "fatal": False, "model_used": ""})

    payload: list[dict[str, Any]] = []
    id_to_key: dict[str, str] = {}
    for idx, item in enumerate(batch_items):
        lid = str(idx)
        id_to_key[lid] = item["canon_key"]
        payload.append({"id": lid, "title": str(item.get("title") or "")[:240]})

    cats = list(dict.fromkeys(str(c).strip() for c in existing_categories if str(c).strip()))
    brands = list(dict.fromkeys(str(b).strip() for b in existing_brands if str(b).strip()))[:150]
    forms = list(dict.fromkeys(str(d).strip() for d in existing_delivery_forms if str(d).strip()))

    if llm_caller is not None:
        raw_list, trace = llm_caller(payload, {"categories": cats, "brands": brands, "delivery_forms": forms})
    else:
        raw_list, trace = _call_gateway_batch(
            prompt_filename=STAGE1_PROMPT_FILENAME,
            variables={
                "EXISTING_CATEGORIES_JSON": json.dumps(cats, ensure_ascii=False),
                "EXISTING_BRANDS_JSON": json.dumps(brands, ensure_ascii=False),
                "EXISTING_DELIVERY_FORMS_JSON": json.dumps(forms, ensure_ascii=False),
                "ITEMS_JSON": json.dumps(payload, ensure_ascii=False),
            },
            expected_ids=set(id_to_key.keys()),
            required_keys=("id", "eligibility", "category", "brand", "delivery_form"),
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


def classify_stage2_batch(
    bucket_label: str,
    batch_items: list[dict[str, Any]],
    *,
    existing_products: Iterable[str] = (),
    preset_model_group: str = "low",
    timeout: int = 180,
    llm_caller: Optional[Callable[[list[dict[str, Any]], dict[str, Any]], tuple[Optional[list[dict[str, Any]]], dict[str, Any]]]] = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Stage 2：在同一个 group_l1 粗组内对纯 title 做精细同物对比，并动态传承已有标准商品名。"""
    if not batch_items:
        return ({}, {"ok": True, "matched": 0, "error": "", "fatal": False, "model_used": ""})

    payload: list[dict[str, Any]] = []
    id_to_key: dict[str, str] = {}
    for idx, item in enumerate(batch_items):
        lid = str(idx)
        id_to_key[lid] = item["canon_key"]
        payload.append({"id": lid, "title": str(item.get("title") or "")[:240]})

    prod_list = list(dict.fromkeys(str(p).strip() for p in existing_products if str(p).strip()))[:200]

    if llm_caller is not None:
        raw_list, trace = llm_caller(payload, {"bucket_label": bucket_label, "existing_products": prod_list})
    else:
        raw_list, trace = _call_gateway_batch(
            prompt_filename=STAGE2_PROMPT_FILENAME,
            variables={
                "BUCKET_LABEL": bucket_label,
                "EXISTING_PRODUCTS_JSON": json.dumps(prod_list, ensure_ascii=False),
                "ITEMS_JSON": json.dumps(payload, ensure_ascii=False),
            },
            expected_ids=set(id_to_key.keys()),
            required_keys=("id", "groupable", "product_name"),
            preset_model_group=preset_model_group,
            timeout=timeout,
            task_label="supply_stage2_group",
        )

    err_txt = str((trace or {}).get("error") or "").strip()
    if not (trace or {}).get("ok") or not isinstance(raw_list, list):
        return (
            {},
            {
                "ok": False,
                "matched": 0,
                "error": err_txt or "Stage2 模型未返回有效列表",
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
            "error": "" if rows_by_key else "Stage2 返回未能匹配请求 ID",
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
        f"[CLASSIFY {summary['run_id']}] 完成 | 触发={summary['trigger']} | 模型组={summary.get('model_group', 'low')} | "
        f"状态={summary['status']} | 耗时={summary['duration_ms']}ms | 本轮完成更新={summary['offers_updated']}条 "
        f"(缓存复用={summary['cache_applied']}, S1批={summary['stage1_batches_ok']}/{summary['stage1_batches_total']}, "
        f"S2批={summary['stage2_batches_ok']}/{summary['stage2_batches_total']}) | "
        f"覆盖={summary['active_offers_tagged']}/{summary['active_offers_total']} ({cov}%) | "
        f"分组L1={summary['groups_l1_count']} / L2={summary['groups_l2_count']}"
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


def run_canonicalize_pass(
    store: Any,
    *,
    trigger: str = "manual",
    batch_size: int = 30,
    workers: int = 2,
    max_batches: int = 0,
    retag: bool = False,
    preset_model_group: str = "low",
    timeout: int = 180,
    stage1_caller: Optional[Callable[[list[dict[str, Any]], dict[str, Any]], tuple[Optional[list[dict[str, Any]]], dict[str, Any]]]] = None,
    stage2_caller: Optional[Callable[[list[dict[str, Any]], dict[str, Any]], tuple[Optional[list[dict[str, Any]]], dict[str, Any]]]] = None,
    stop_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    """
    执行一轮全量/增量统一两阶段清洗与精细分组：
    - 阶段 0：按纯净 title 生成 canon_key，命中缓存直填（stage=2 直接完成，stage=1 直送阶段 2）；
    - 阶段 1：携带动态生长的类别/品牌/交付词表，打标与准入分诊（groupable / standalone / excluded）；
    - 阶段 2：按 group_l1 分桶（跨桶并发、桶内逐批串行传入已有标准商品名），完成精细同物合并与二次否决。
    """
    started_iso = utc_now_iso()
    t0 = time.perf_counter()
    run_id = uuid.uuid4().hex[:12]
    prompt_sha1 = get_canonical_prompt_sha1()
    norm_group = (preset_model_group or "low").strip().lower()
    if norm_group not in ("low", "medium", "high"):
        norm_group = "low"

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
    llm_keys_tagged = 0
    llm_offers_applied = 0
    warning_notes: list[str] = []
    fatal_error = ""

    # Stage 2 候选池：{canon_key: {"canon_key", "title", "count", "has_instock", "stage1_fields"}}
    stage2_pool: dict[str, dict[str, Any]] = {}

    # 查询持久化缓存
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
            elif c_stage == 1 and entry.get("canon_listing_type") == "groupable" and entry.get("group_l1"):
                stage1_cache[ck] = entry
                item_meta = pending_by_key.pop(ck, None)
                if item_meta is not None:
                    stage2_pool[ck] = {**item_meta, "stage1_fields": dict(entry)}
        if stage2_cache:
            cache_applied += store.apply_canonical_cache_to_offers(stage2_cache, only_untagged=True)
        if stage1_cache:
            store.apply_canonical_cache_to_offers(stage1_cache, only_untagged=True)

    safe_batch = max(1, min(int(batch_size), 50))
    safe_workers = max(1, min(int(workers), 6))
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

    if retag:
        live_cats = list(SEED_CATEGORIES)
        live_brands: list[str] = []
        live_forms = list(SEED_DELIVERY_FORMS)
    else:
        db_tax = store.get_stage1_taxonomy(brand_limit=150) if hasattr(store, "get_stage1_taxonomy") else {}
        live_cats = list(SEED_CATEGORIES)
        _merge_vocab(live_cats, db_tax.get("categories") or [], cap=60)
        live_brands = []
        _merge_vocab(live_brands, db_tax.get("brands") or [], cap=150)
        live_forms = list(SEED_DELIVERY_FORMS)
        _merge_vocab(live_forms, db_tax.get("delivery_forms") or [], cap=40)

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

    # 第 1 波先单批热身建立初始新词表，再以 safe_workers 并发推进剩余批次
    s1_idx = 0
    s1_done = 0
    s1_last_log = time.perf_counter()
    while s1_idx < stage1_batches_total and not _should_stop():
        wave_width = 1 if s1_idx == 0 else safe_workers
        wave = stage1_batches[s1_idx : s1_idx + wave_width]
        cats_snap = list(live_cats)
        brands_snap = list(live_brands)
        forms_snap = list(live_forms)

        if len(wave) == 1:
            wave_res = [
                (
                    s1_idx,
                    wave[0],
                    classify_stage1_batch(
                        wave[0],
                        existing_categories=cats_snap,
                        existing_brands=brands_snap,
                        existing_delivery_forms=forms_snap,
                        preset_model_group=norm_group,
                        timeout=timeout,
                        llm_caller=stage1_caller,
                    ),
                )
            ]
        else:
            wave_res = []
            with ThreadPoolExecutor(max_workers=len(wave)) as pool:
                fmap = {
                    pool.submit(
                        classify_stage1_batch,
                        b,
                        existing_categories=cats_snap,
                        existing_brands=brands_snap,
                        existing_delivery_forms=forms_snap,
                        preset_model_group=norm_group,
                        timeout=timeout,
                        llm_caller=stage1_caller,
                    ): (s1_idx + off, b)
                    for off, b in enumerate(wave)
                }
                for fut in as_completed(fmap):
                    bi, bitems = fmap[fut]
                    try:
                        wave_res.append((bi, bitems, fut.result()))
                    except Exception as exc:
                        wave_res.append((bi, bitems, ({}, {"ok": False, "error": format_exc_summary(exc), "fatal": False})))

        s1_idx += len(wave)
        cache_docs_s1: dict[str, dict[str, Any]] = {}
        new_cats: list[str] = []
        new_brands: list[str] = []
        new_forms: list[str] = []
        wave_models: set[str] = set()

        for b_idx, b_items, (fields_map, meta) in wave_res:
            s1_done += 1
            m_used = str(meta.get("model_used") or "").strip()
            if m_used:
                used_models.add(m_used)
                wave_models.add(m_used)
            if meta.get("ok") and fields_map:
                stage1_batches_ok += 1
                sample_lookup = {it["canon_key"]: it for it in b_items}
                for ck, fields in fields_map.items():
                    smp = sample_lookup.get(ck) or {}
                    cache_docs_s1[ck] = {
                        **fields,
                        "prompt_sha1": prompt_sha1,
                        "sample_title": smp.get("title", ""),
                    }
                    new_cats.append(fields.get("canon_category", ""))
                    new_brands.append(fields.get("canon_brand", ""))
                    new_forms.append(fields.get("canon_delivery_form", ""))
                    if fields.get("canon_stage") == 1 and fields.get("group_l1") and smp:
                        stage2_pool[ck] = {**smp, "stage1_fields": fields}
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

        _merge_vocab(live_cats, new_cats, cap=60)
        _merge_vocab(live_brands, new_brands, cap=150)
        _merge_vocab(live_forms, new_forms, cap=40)

        if cache_docs_s1:
            store.upsert_canonical_cache_batch(list(cache_docs_s1.values()))
            applied = store.apply_canonical_cache_to_offers(cache_docs_s1, only_untagged=(not retag))
            llm_keys_tagged += len(cache_docs_s1)
            llm_offers_applied += applied

        now_p = time.perf_counter()
        if not _should_stop() and (s1_done == 1 or (now_p - s1_last_log) >= 20.0) and s1_done < stage1_batches_total:
            s1_last_log = now_p
            pct = round(s1_done * 100.0 / stage1_batches_total, 1)
            cl_logger.info(
                "[CLASSIFY %s] 阶段1进度 | 批=%d/%d (%.1f%%) | 已发现品牌词=%d | 累计写入=%d条 | 待入阶段2=%d唯一标题",
                run_id,
                s1_done,
                stage1_batches_total,
                pct,
                len(live_brands),
                llm_offers_applied,
                len(stage2_pool),
            )

    # ---------------- STAGE 2 ----------------
    buckets_by_g1: dict[str, list[dict[str, Any]]] = {}
    for item in stage2_pool.values():
        g1 = str(item["stage1_fields"].get("group_l1") or "").strip()
        if g1:
            buckets_by_g1.setdefault(g1, []).append(item)

    # 高体量粗组优先处理；受 max_batches 总预算约束
    ordered_buckets: list[tuple[str, list[list[dict[str, Any]]]]] = []
    for g1, b_items in sorted(
        buckets_by_g1.items(),
        key=lambda kv: (-sum(int(x.get("count") or 1) for x in kv[1]), -len(kv[1]), kv[0]),
    ):
        if budget_left <= 0:
            break
        sorted_b = sorted(b_items, key=lambda x: (0 if x.get("has_instock") else 1, -int(x.get("count") or 1), x["canon_key"]))
        b_chunks = [sorted_b[i : i + safe_batch] for i in range(0, len(sorted_b), safe_batch)][:budget_left]
        if b_chunks:
            budget_left -= len(b_chunks)
            stage2_batches_total += len(b_chunks)
            ordered_buckets.append((g1, b_chunks))

    def _process_bucket(g1: str, b_chunks: list[list[dict[str, Any]]]) -> None:
        nonlocal stage2_batches_ok, stage2_batches_failed, llm_keys_tagged, llm_offers_applied, fatal_error
        if retag or not hasattr(store, "get_stage2_bucket_products"):
            existing_prods: list[str] = []
        else:
            existing_prods = list(store.get_stage2_bucket_products(g1, limit=150))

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
                        if pname and pname not in existing_prods and len(existing_prods) < 200:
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

    stage2_lock = threading.Lock()
    if ordered_buckets and not _should_stop():
        s2_last_log = time.perf_counter()
        if safe_workers == 1 or len(ordered_buckets) == 1:
            for b_i, (g1, chunks) in enumerate(ordered_buckets, 1):
                if _should_stop():
                    break
                _process_bucket(g1, chunks)
                now_p = time.perf_counter()
                if not _should_stop() and b_i < len(ordered_buckets) and (b_i == 1 or (now_p - s2_last_log) >= 20.0):
                    s2_last_log = now_p
                    cl_logger.info(
                        "[CLASSIFY %s] 阶段2进度 | 桶=%d/%d | S2批=%d/%d | 累计更新=%d条",
                        run_id, b_i, len(ordered_buckets), stage2_batches_ok, stage2_batches_total, llm_offers_applied,
                    )
        else:
            with ThreadPoolExecutor(max_workers=safe_workers) as pool:
                futs = [pool.submit(_process_bucket, g1, chunks) for g1, chunks in ordered_buckets]
                done_buckets = 0
                for fut in as_completed(futs):
                    done_buckets += 1
                    try:
                        fut.result()
                    except Exception as exc:
                        with stage2_lock:
                            if len(warning_notes) < 8:
                                warning_notes.append(f"S2 桶执行异常: {format_exc_summary(exc)}")
                    now_p = time.perf_counter()
                    if not _should_stop() and done_buckets < len(ordered_buckets) and (done_buckets == 1 or (now_p - s2_last_log) >= 20.0):
                        s2_last_log = now_p
                        cl_logger.info(
                            "[CLASSIFY %s] 阶段2进度 | 桶=%d/%d | S2批=%d/%d | 累计更新=%d条",
                            run_id, done_buckets, len(ordered_buckets), stage2_batches_ok, stage2_batches_total, llm_offers_applied,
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
