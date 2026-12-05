# -*- coding: utf-8 -*-
"""Layer 1 零过滤 · 单主线 · 极简聚焦 · 全覆盖两级自愈 AI 语义清洗与同品分组引擎（SSOT）。

核心设计（遵循第一性原理）：
1. 零过滤、纯抽象消歧输入：100% 以纯净 `title` 为第一真源；仅对全库多类目源（信息熵 > 0，零硬编码来源名）附带 `category_hints`，仅对 `<16` 字极短无主体标题附带 `short_title_snippet`，绝不传入价格或易变黑名单；
2. Stage 1（极简单任务：破译 + 单轴 `product_line`）：剥离一切多余标签/大类/交付推断负担，只输出 `id`/`clean_desc`/`product_line` 三字段，让同订阅生态下的产品自然收敛到同一产品线；
3. Stage 2A（一级自愈 · 产品线分片全覆盖归并）：超出单批上限时按“高频骨干 + 分片尾部扫尾”覆盖全库全部产品线，绝不因截断漏合并尾部aliases；
4. Stage 2B（买家可替代性精细认亲）：严格按买家真实体验等价合并（剔除卖方付款通道/结算国/注册工艺等噪点，严守五条买家隔离底线），只输出 `id`/`product_name`，大线采用“Top25 高频核心 + 55 文本相似”混合召回（共 80 候选）；
5. Stage 3（二级自愈 · 智能增量终审与分片全覆盖）：增量同步未产生新标准商品名时智能跳过；有新增或重刷时按“高频骨干 + 分片扫尾”全覆盖终审。
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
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

# 标题字数 >=16 时自身已具备明确商品主体；仅对 <16 字极短无主体标题（如 "100刀余额"、"环球巴士 - 爆米花"）附带摘要片段消歧
_SHORT_TITLE_LEN_THRESHOLD = 16

# Stage 2A / Stage 3 不动点迭代全局合并：
# - _CONSOLIDATE_MAX_ROUNDS=3 防止提示词歧义下无限互合并失控，触发上限时明确打日志预警；
# - _CONSOLIDATE_STOP_RATIO=0.02 当单轮新增合并 <= max(2, 2%) 时视为收敛；
# - 每次分片总体积严格 <= SINGLE_CALL_MAX（Anchor + 尾片），奇数轮频次骨干锚定、偶数轮字母相邻分组。
_CONSOLIDATE_MAX_ROUNDS = 3
_CONSOLIDATE_STOP_RATIO = 0.02
_STAGE2A_SINGLE_CALL_MAX = 180
_STAGE2A_ANCHOR_SIZE = 100
_STAGE3_SINGLE_CALL_MAX = 150
_STAGE3_ANCHOR_SIZE = 80

# 阶段出口验收阈值：Stage 1 或 Stage 2B 失败率超过 20% 时阻断不流入后续阶段，防止基于残缺数据做全局归并
_STAGE_GATE_MAX_FAIL_RATIO = 0.20

# 与 SupplyOffer / supply/store.py 共享的唯一权威清洗字段清单（SSOT）
CANON_FIELD_KEYS: tuple[str, ...] = (
    "canon_key",
    "canon_stage",
    "canon_clean_desc",
    "group_l1",
    "group_l2",
    "group_label",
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


def _extract_short_title_snippet(title: Any, summary: Any) -> str:
    """仅当标题短于阈值且摘要能补充新信息时截取短片段，避免长标题引入正文噪音。"""
    clean_t = _WS_RE.sub(" ", str(title or "").strip())
    if not clean_t or len(clean_t) >= _SHORT_TITLE_LEN_THRESHOLD:
        return ""
    clean_s = _WS_RE.sub(" ", str(summary or "").strip())
    if not clean_s:
        return ""
    low_t = clean_t.lower()
    low_s = clean_s.lower()
    if low_s == low_t or low_s in low_t:
        return ""
    return clean_s[:100]


def _format_category_hints(item: Mapping[str, Any], *, limit: int = 3) -> list[str]:
    raw_counts = item.get("raw_cat_counts")
    if isinstance(raw_counts, Mapping) and raw_counts:
        ordered = sorted(
            ((_WS_RE.sub(" ", str(k or "").strip()), int(v or 0)) for k, v in raw_counts.items()),
            key=lambda kv: (-kv[1], kv[0]),
        )
        return [k[:60] for k, v in ordered if k and v > 0][:limit]
    raw_hints = item.get("category_hints")
    if isinstance(raw_hints, (list, tuple)):
        out: list[str] = []
        seen: set[str] = set()
        for h in raw_hints:
            ch = _WS_RE.sub(" ", str(h or "").strip())[:60]
            if ch and ch not in seen:
                seen.add(ch)
                out.append(ch)
                if len(out) >= limit:
                    break
        return out
    return []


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
    max_candidates: int = 80,
    core_top: int = 25,
) -> list[str]:
    """混合召回：保留高频核心骨架（默认 Top 25），其余名额按批次文本相似度召回，避免漏复用主流或偏门长尾。"""
    if len(existing_products) <= max_candidates:
        return list(existing_products)

    k_core = min(max(0, int(core_top)), max_candidates // 2)
    core_head = list(existing_products[:k_core])
    tail_pool = list(existing_products[k_core:])
    rem_slots = max(0, max_candidates - len(core_head))
    if rem_slots == 0 or not tail_pool:
        return core_head[:max_candidates]

    batch_feats: set[str] = set()
    for it in batch_items:
        batch_feats.update(_sim_features(f"{it.get('title', '')} {it.get('clean_desc', '')}"))

    if not batch_feats:
        return core_head + tail_pool[:rem_slots]

    scored: list[tuple[int, int, str]] = []
    for idx, name in enumerate(tail_pool):
        n_feats = _sim_features(name)
        overlap = len(batch_feats & n_feats)
        scored.append((-overlap, idx, name))
    scored.sort()
    return core_head + [name for _, _, name in scored[:rem_slots]]


def build_stage1_fields(
    raw_row: Mapping[str, Any],
    *,
    canon_key: str = "",
    updated_at: str = "",
) -> dict[str, Any]:
    """校验并生成 Stage 1 极简三字段结果，只保留唯一主产品线与白话说明。"""
    product_line = _slugify(raw_row.get("product_line"), default="misc", max_len=48)
    clean_desc = _WS_RE.sub(" ", str(raw_row.get("clean_desc") or "").strip())[:240]

    return {
        "canon_key": canon_key,
        "canon_stage": 1,
        "canon_clean_desc": clean_desc,
        "group_l1": build_group_l1_key(product_line),
        "group_l2": "",
        "group_label": "",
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
    g1 = build_group_l1_key(str(out.get("group_l1") or "misc"))
    raw_pname = _WS_RE.sub(" ", str(raw_row.get("product_name") or "").strip())[:140]
    fallback_pname = _WS_RE.sub(" ", str(out.get("canon_clean_desc") or "").strip())[:140] or g1
    product_name = raw_pname or fallback_pname

    out["canon_stage"] = 2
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
        matched_ids: set[str] = set()
        for row in data:
            if not isinstance(row, dict):
                return "数组元素必须是 JSON 对象"
            rid = str(row.get("id") or "").strip()
            if expected_ids is not None and rid in expected_ids:
                matched_ids.add(rid)
            for rk in required_keys:
                if rk not in row:
                    return f"缺少必选字段 {rk}"
        if expected_ids is not None:
            min_match = max(1, int(len(expected_ids) * 0.8))
            if len(matched_ids) < min_match:
                return f"返回 id 覆盖不足 ({len(matched_ids)}/{len(expected_ids)})"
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
    preset_model_group: str = "medium",
    timeout: int = 180,
    llm_caller: Optional[Callable[[list[dict[str, Any]], dict[str, Any]], tuple[Optional[list[dict[str, Any]]], dict[str, Any]]]] = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Stage 1：聚焦黑话破译、单轴归线与白话摘要（按信息熵/短标题不变量补充可选消歧线索）。"""
    if not batch_items:
        return ({}, {"ok": True, "matched": 0, "error": "", "fatal": False, "model_used": ""})

    payload: list[dict[str, Any]] = []
    id_to_key: dict[str, str] = {}
    for idx, item in enumerate(batch_items):
        lid = str(idx)
        id_to_key[lid] = item["canon_key"]
        row_in: dict[str, Any] = {"id": lid, "title": str(item.get("title") or "")[:240]}
        hints = _format_category_hints(item)
        if hints:
            row_in["category_hints"] = hints
        snippet = str(item.get("short_title_snippet") or "").strip()[:100]
        if snippet:
            row_in["short_title_snippet"] = snippet
        payload.append(row_in)

    lines = list(dict.fromkeys(str(x).strip() for x in existing_lines if str(x).strip()))[:150]

    if llm_caller is not None:
        raw_list, trace = llm_caller(payload, {"product_lines": lines})
    else:
        raw_list, trace = _call_gateway_batch(
            prompt_filename=STAGE1_PROMPT_FILENAME,
            variables={
                "EXISTING_LINES_JSON": json.dumps(lines, ensure_ascii=False),
                "ITEMS_JSON": json.dumps(payload, ensure_ascii=False),
            },
            expected_ids=set(id_to_key.keys()),
            required_keys=("id", "clean_desc", "product_line"),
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


def _orient_alias_pair(src: str, dst: str, counts: Mapping[str, int]) -> tuple[str, str]:
    """统一方向纠偏：双方均在库且左端商品数严格大于右端时自动翻转为“小并大”，绝不让大线/高频名被倒吸。"""
    if src in counts and dst in counts and counts[src] > counts[dst]:
        return dst, src
    return src, dst


def _run_iterative_consolidation(
    items: Mapping[str, Mapping[str, Any]],
    *,
    invoke_fn: Callable[[dict[str, Any]], tuple[Optional[Mapping[Any, Any]], dict[str, Any]]],
    build_chunk_payload: Callable[[list[str], set[str], Mapping[str, Mapping[str, Any]]], dict[str, Any]],
    single_call_max: int,
    anchor_size: int,
    slug_normalize: bool,
    task_name: str,
    max_rounds: int = _CONSOLIDATE_MAX_ROUNDS,
) -> tuple[dict[str, str], dict[str, Any]]:
    """通用不动点迭代概念合并引擎：每轮合并结果喂入下一轮继续压缩，直至变化量收敛或触达最大轮次预警。"""
    active: dict[str, dict[str, Any]] = {
        k: {
            "count": max(1, int(v.get("count") or 1)),
            "samples": list(v.get("samples") or []),
        }
        for k, v in items.items()
        if str(k or "").strip()
    }
    initial_keys = set(active.keys())
    if len(active) < 2:
        return (
            {},
            {
                "ok": True,
                "error": "",
                "fatal": False,
                "model_used": "",
                "rounds": 0,
                "converged": True,
                "total_calls": 0,
            },
        )

    cumulative_raw: dict[str, str] = {}
    models_seen: list[str] = []
    rounds_run = 0
    total_calls = 0
    converged = False
    last_merged_cnt = 0
    last_stop_delta = 2

    for round_idx in range(1, max(1, int(max_rounds)) + 1):
        before_count = len(active)
        if before_count < 2:
            converged = True
            break
        rounds_run = round_idx

        if before_count <= single_call_max:
            ordered_all = sorted(active.keys(), key=lambda k: (-active[k]["count"], k))
            chunks: list[tuple[set[str], list[str]]] = [(set(), ordered_all)]
        elif round_idx % 2 == 1:
            # 奇数轮（第1/3轮）：高频骨干锚点 + 长尾顺序分片，确保每片总条目严格 <= single_call_max
            sorted_keys = sorted(active.keys(), key=lambda k: (-active[k]["count"], k))
            anchors = sorted_keys[:anchor_size]
            anchor_set = set(anchors)
            tail_keys = sorted_keys[anchor_size:]
            tail_step = max(1, single_call_max - len(anchors))
            chunks = [
                (anchor_set, anchors + tail_keys[s : s + tail_step])
                for s in range(0, len(tail_keys), tail_step)
            ]
        else:
            # 偶数轮（第2轮）：按名称字典序切分均衡片，让前缀相近的长尾兄弟项自然相邻并在同片相遇
            alpha_keys = sorted(active.keys(), key=lambda k: (k.lower(), k))
            num_chunks = max(2, math.ceil(before_count / single_call_max))
            step = max(2, math.ceil(before_count / num_chunks))
            chunks = [(set(), alpha_keys[s : s + step]) for s in range(0, len(alpha_keys), step)]

        round_raw: dict[str, str] = {}
        active_counts = {ak: av["count"] for ak, av in active.items()}
        for anchor_set, chunk_keys in chunks:
            chunk_payload = build_chunk_payload(chunk_keys, anchor_set, active)
            raw_chunk, trace = invoke_fn(chunk_payload)
            total_calls += 1
            mt = str((trace or {}).get("model_used") or "").strip()
            if mt and mt not in models_seen:
                models_seen.append(mt)
            err_txt = str((trace or {}).get("error") or "").strip()
            if not (trace or {}).get("ok") or not isinstance(raw_chunk, Mapping):
                return (
                    {},
                    {
                        "ok": False,
                        "error": err_txt or f"{task_name} 第{round_idx}轮分片失败",
                        "fatal": _is_fatal_ai_config_error(err_txt),
                        "model_used": ",".join(models_seen),
                        "rounds": round_idx,
                        "converged": False,
                        "total_calls": total_calls,
                    },
                )
            for rk, rv in raw_chunk.items():
                if slug_normalize:
                    sk = _slugify(rk, default="")
                    sv = _slugify(rv, default="")
                else:
                    sk = _WS_RE.sub(" ", str(rk or "").strip())
                    sv = _WS_RE.sub(" ", str(rv or "").strip())
                if not sk or not sv or sk == sv or sk not in active:
                    continue
                k2, v2 = _orient_alias_pair(sk, sv, active_counts)
                if k2 != v2 and k2 not in round_raw:
                    round_raw[k2] = v2

        round_map = _flatten_alias_map(round_raw, valid_keys=set(active.keys()), slug_normalize=slug_normalize)
        for src, dst in round_map.items():
            cumulative_raw[src] = dst
            src_info = active.pop(src, None)
            if src_info is None:
                continue
            if dst in active:
                active[dst]["count"] += src_info["count"]
                existing_samples = active[dst]["samples"]
                for smp in src_info["samples"]:
                    if smp not in existing_samples and len(existing_samples) < 4:
                        existing_samples.append(smp)
            else:
                active[dst] = src_info

        last_merged_cnt = len(round_map)
        last_stop_delta = max(2, int(before_count * _CONSOLIDATE_STOP_RATIO))
        if last_merged_cnt == 0:
            converged = True
            break
        if before_count <= single_call_max and last_merged_cnt <= last_stop_delta:
            converged = True
            break
        if before_count > single_call_max and round_idx >= 2 and last_merged_cnt <= last_stop_delta:
            converged = True
            break

    if not converged and last_merged_cnt > last_stop_delta:
        warn_msg = (
            f"[CONVERGENCE_WARN] {task_name} 达到最大迭代轮次({max_rounds})仍合并 {last_merged_cnt} 项"
            f"（收敛阈值<={last_stop_delta}），提示词或命名标准可能存在歧义"
        )
        logger.warning(warn_msg)
        _get_classify_logger().warning(warn_msg)

    final_map = _flatten_alias_map(cumulative_raw, valid_keys=initial_keys, slug_normalize=slug_normalize)
    return (
        final_map,
        {
            "ok": True,
            "error": "",
            "fatal": False,
            "model_used": ",".join(models_seen),
            "rounds": rounds_run,
            "converged": converged,
            "total_calls": total_calls,
        },
    )


def consolidate_product_lines(
    lines_summary: Mapping[str, Any],
    *,
    preset_model_group: str = "medium",
    timeout: int = 180,
    llm_caller: Optional[Callable[[dict[str, Any]], tuple[Optional[dict[str, str]], dict[str, Any]]]] = None,
) -> tuple[dict[str, str], dict[str, Any]]:
    """Stage 2A 一级自愈：基于计数锚定与不动点多轮迭代，全局彻底归并别名/共订阅生态线。"""
    clean_items: dict[str, dict[str, Any]] = {}
    for k, v in (lines_summary or {}).items():
        sk = _slugify(k, default="")
        if not sk:
            continue
        if isinstance(v, Mapping):
            cnt = max(1, int(v.get("count") or 1))
            samples = [str(s).strip()[:120] for s in (v.get("samples") or []) if str(s).strip()][:4]
        else:
            samples = [str(s).strip()[:120] for s in (v or []) if str(s).strip()][:4]
            cnt = max(1, len(samples))
        if sk not in clean_items:
            clean_items[sk] = {"count": cnt, "samples": samples}
        else:
            clean_items[sk]["count"] += cnt
            for s in samples:
                if s not in clean_items[sk]["samples"] and len(clean_items[sk]["samples"]) < 4:
                    clean_items[sk]["samples"].append(s)

    def _invoke_2a(chunk_map: dict[str, Any]) -> tuple[Optional[dict[str, str]], dict[str, Any]]:
        if llm_caller is not None:
            return llm_caller(chunk_map)
        return _call_gateway_batch(
            prompt_filename=STAGE2_CONSOLIDATE_LINES_PROMPT_FILENAME,
            variables={"LINES_SUMMARY_JSON": json.dumps(chunk_map, ensure_ascii=False)},
            expected_ids=None,
            required_keys=(),
            expected_type=dict,
            preset_model_group=preset_model_group,
            timeout=timeout,
            task_label="supply_stage2a_consolidate_lines",
        )

    def _build_2a_payload(
        chunk_keys: list[str],
        anchor_set: set[str],
        active_state: Mapping[str, Mapping[str, Any]],
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        for k in chunk_keys:
            info = active_state[k]
            sample_lim = 1 if (anchor_set and k in anchor_set) else 3
            payload[k] = {
                "count": info["count"],
                "samples": list(info["samples"][:sample_lim]),
            }
        return payload

    return _run_iterative_consolidation(
        clean_items,
        invoke_fn=_invoke_2a,
        build_chunk_payload=_build_2a_payload,
        single_call_max=_STAGE2A_SINGLE_CALL_MAX,
        anchor_size=_STAGE2A_ANCHOR_SIZE,
        slug_normalize=True,
        task_name="Stage2A产品线自愈",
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
    selected_prods = _select_relevant_existing_products(all_prods, payload, max_candidates=80, core_top=25)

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
    """Stage 3 二级自愈：同一产品线内不动点迭代全局终审，直至标准商品名不再进一步合并或达到上限。"""
    clean_items = {
        _WS_RE.sub(" ", str(k or "").strip()): {"count": int(v), "samples": []}
        for k, v in (name_counts or {}).items()
        if str(k or "").strip() and int(v or 0) > 0
    }

    def _invoke_s3(counts_arg: dict[str, int]) -> tuple[Optional[dict[str, str]], dict[str, Any]]:
        if llm_caller is not None:
            return llm_caller(product_line, counts_arg)
        return _call_gateway_batch(
            prompt_filename=STAGE3_CONSOLIDATE_PRODUCTS_PROMPT_FILENAME,
            variables={
                "PRODUCT_LINE": product_line,
                "NAMES_JSON": json.dumps(counts_arg, ensure_ascii=False),
            },
            expected_ids=None,
            required_keys=(),
            expected_type=dict,
            preset_model_group=preset_model_group,
            timeout=timeout,
            task_label="supply_stage3_consolidate_products",
        )

    def _build_s3_payload(
        chunk_keys: list[str],
        anchor_set: set[str],
        active_state: Mapping[str, Mapping[str, Any]],
    ) -> dict[str, int]:
        return {k: active_state[k]["count"] for k in chunk_keys}

    return _run_iterative_consolidation(
        clean_items,
        invoke_fn=_invoke_s3,
        build_chunk_payload=_build_s3_payload,
        single_call_max=_STAGE3_SINGLE_CALL_MAX,
        anchor_size=_STAGE3_ANCHOR_SIZE,
        slug_normalize=False,
        task_name=f"Stage3[{product_line}]商品名终审",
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
    执行一轮全量/增量「零过滤 · 单主线 · 极简聚焦 · 两级自愈」统一清洗与分组：
    - 阶段 0：按纯净 title 生成 canon_key，命中缓存直填（stage=2 直接完成，stage=1 直送阶段 2B）；
    - 阶段 1：极简三字段清洗（黑话破译 + 单轴 `product_line`），按信息熵/短标题不变量补充消歧线索；
    - 阶段 2A：仅在全量重刷、新产品线诞生或续跑时执行分片全覆盖产品线别名自愈；
    - 阶段 2B：在各统一产品线内按买家可替代性认亲映射最终标准商品名（Top25 核心 + 相似 55 混合召回）；
    - 阶段 3：仅对确实新增了标准商品名或发生线合并的产品线执行分片全覆盖终审自愈。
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

    if hasattr(store, "get_informative_category_sources"):
        informative_sources = set(store.get_informative_category_sources())
    else:
        cats_by_src: dict[str, set[str]] = {}
        for d in docs:
            sid_d = str(d.get("source_id") or "").strip()
            rc_d = _WS_RE.sub(" ", str(d.get("raw_category") or "").strip())
            if sid_d and rc_d:
                cats_by_src.setdefault(sid_d, set()).add(rc_d)
        informative_sources = {sid_d for sid_d, cs in cats_by_src.items() if len(cs) > 1}

    missing_ck_rows: list[tuple[str, str, str]] = []
    pending_by_key: dict[str, dict[str, Any]] = {}
    for d in docs:
        ck = str(d.get("canon_key") or "").strip() or compute_canon_key(d)
        if str(d.get("canon_key") or "").strip() != ck:
            missing_ck_rows.append((str(d["source_id"]), str(d["external_id"]), ck))
        sid = str(d.get("source_id") or "").strip()
        raw_title = str(d.get("title") or "")
        raw_cat = _WS_RE.sub(" ", str(d.get("raw_category") or "").strip())
        snippet = _extract_short_title_snippet(raw_title, str(d.get("summary") or ""))

        bucket = pending_by_key.get(ck)
        if bucket is None:
            cat_counts: dict[str, int] = {}
            if sid in informative_sources and raw_cat:
                cat_counts[raw_cat] = 1
            pending_by_key[ck] = {
                "canon_key": ck,
                "title": raw_title,
                "count": 1,
                "has_instock": d.get("in_stock") is True,
                "raw_cat_counts": cat_counts,
                "short_title_snippet": snippet,
            }
        else:
            bucket["count"] += 1
            if d.get("in_stock") is True and not bucket["has_instock"]:
                bucket["has_instock"] = True
            if sid in informative_sources and raw_cat:
                bucket["raw_cat_counts"][raw_cat] = bucket["raw_cat_counts"].get(raw_cat, 0) + 1
            if snippet and not bucket["short_title_snippet"]:
                bucket["short_title_snippet"] = snippet

    if missing_ck_rows and hasattr(store, "bulk_set_offer_canon_keys"):
        store.bulk_set_offer_canon_keys(missing_ck_rows)

    cache_applied = 0
    stage1_batches_ok = 0
    stage1_batches_failed = 0
    stage1_batches_total = 0
    stage2a_failed = 0
    stage2a_ran_ok = False
    stage2_batches_ok = 0
    stage2_batches_failed = 0
    stage2_batches_total = 0
    stage3_batches_total = 0
    stage3_batches_ok = 0
    stage3_batches_failed = 0
    stage3_failed_lines: list[str] = []
    lines_merged_count = 0
    products_merged_count = 0
    llm_keys_tagged = 0
    llm_offers_applied = 0
    warning_notes: list[str] = []
    fatal_error = ""

    carryover_stage3_lines: set[str] = set()
    if not retag and hasattr(store, "list_recent_classify_runs"):
        recent_runs = store.list_recent_classify_runs(limit=1)
        if recent_runs and isinstance(recent_runs[0], Mapping):
            for prev_l in (recent_runs[0].get("stage3_failed_lines") or []):
                clean_l = str(prev_l or "").strip()
                if clean_l:
                    carryover_stage3_lines.add(clean_l)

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
            elif c_stage == 1 and entry.get("group_l1"):
                norm_entry = dict(entry)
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
    if not retag:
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
            for lk in (db_tax.get("product_lines") or []):
                clean_lk = _slugify(lk, default="")
                if clean_lk:
                    line_freq[clean_lk] = max(line_freq[clean_lk], 2)

    initial_lines_set = set(line_freq.keys())
    had_stage1_resume = bool(stage2_pool)
    has_new_line = False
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

    def _s1_vocab_snapshot() -> list[str]:
        return [k for k, v in line_freq.most_common(150) if v >= 2 and k != "misc"]

    def _apply_stage1_result(
        b_idx: int,
        b_items: list[dict[str, Any]],
        res_pair: tuple[dict[str, dict[str, Any]], dict[str, Any]],
        *,
        in_flight_count: int = 0,
    ) -> None:
        nonlocal s1_done, s1_last_log, stage1_batches_ok, stage1_batches_failed
        nonlocal llm_keys_tagged, llm_offers_applied, fatal_error, has_new_line
        s1_done += 1
        fields_map, meta = res_pair
        m_used = str(meta.get("model_used") or "").strip()
        if m_used:
            used_models.add(m_used)
        if meta.get("ok") and fields_map:
            stage1_batches_ok += 1
            sample_lookup = {it["canon_key"]: it for it in b_items}
            cache_docs_s1: dict[str, dict[str, Any]] = {}
            for ck, fields in fields_map.items():
                smp = sample_lookup.get(ck) or {}
                cache_docs_s1[ck] = {
                    **fields,
                    "prompt_sha1": prompt_sha1,
                    "sample_title": smp.get("title", ""),
                }
                pline = str(fields.get("group_l1") or "").strip()
                if pline:
                    if pline not in initial_lines_set:
                        has_new_line = True
                    line_freq[pline] += 1
                if smp:
                    stage2_pool[ck] = {**smp, "stage1_fields": fields}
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
            mature_0 = _s1_vocab_snapshot()
            res_0 = classify_stage1_batch(
                stage1_batches[0],
                existing_lines=mature_0,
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
                m_snap = _s1_vocab_snapshot()
                res_b = classify_stage1_batch(
                    b_items,
                    existing_lines=m_snap,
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
                        m_snap = _s1_vocab_snapshot()
                        fut = pool.submit(
                            classify_stage1_batch,
                            b_items,
                            existing_lines=m_snap,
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

    # ---------------- STAGE 1 验收门禁 + STAGE 2A: 全局产品线不动点迭代自愈 ----------------
    stage1_gate_blocked = (
        stage1_batches_total > 0
        and (
            stage1_batches_ok == 0
            or (stage1_batches_failed / stage1_batches_total) > _STAGE_GATE_MAX_FAIL_RATIO
        )
    )
    if stage1_gate_blocked and not fatal_error:
        gate_msg = f"S1 失败率过高({stage1_batches_failed}/{stage1_batches_total} > 20%)，已阻断流入阶段2A/2B/3"
        if len(warning_notes) < 8:
            warning_notes.append(gate_msg)
        cl_logger.warning("[CLASSIFY %s] [STAGE_GATE] %s", run_id, gate_msg)

    affected_lines: set[str] = set()
    stage2a_gate_blocked = False
    should_run_stage2a = (retag or has_new_line or had_stage1_resume) and (stage1_batches_ok > 0 or bool(stage2_pool))
    if should_run_stage2a and not stage1_gate_blocked and not _should_stop():
        if hasattr(store, "get_product_lines_summary"):
            lines_summary = store.get_product_lines_summary(limit=2000, samples_per_line=4)
        else:
            lines_summary = {}
        if not lines_summary and stage2_pool:
            tmp_lines: dict[str, dict[str, Any]] = {}
            for item in stage2_pool.values():
                s1f = item["stage1_fields"]
                pl = str(s1f.get("group_l1") or "").strip()
                desc = str(s1f.get("canon_clean_desc") or item.get("title") or "").strip()
                if not pl:
                    continue
                ent = tmp_lines.setdefault(pl, {"count": 0, "samples": []})
                ent["count"] += 1
                if desc and len(ent["samples"]) < 4 and desc not in ent["samples"]:
                    ent["samples"].append(desc)
            lines_summary = tmp_lines

        if len(lines_summary) >= 2:
            cl_logger.info(
                "[CLASSIFY %s] 阶段2A启动 | 正在对 %d 条产品线执行多轮不动点自愈合并...",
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
                stage2a_failed = 1
                stage2a_gate_blocked = True
                fatal_error = fatal_error or str(meta2a.get("error") or "Stage2A fatal")
                abort_event.set()
            elif not meta2a.get("ok"):
                stage2a_failed = 1
                stage2a_gate_blocked = True
                wt = f"S2A 失败({str(meta2a.get('error') or '')[:120]})，已阻断流入阶段2B/3"
                if len(warning_notes) < 8:
                    warning_notes.append(wt)
                cl_logger.warning("[CLASSIFY %s] [STAGE_GATE] %s", run_id, wt)
            else:
                stage2a_ran_ok = True
                rounds_2a = int(meta2a.get("rounds") or 1)
                conv_2a = "已收敛" if meta2a.get("converged") else "达上限"
                if alias_map:
                    lines_merged_count = len(alias_map)
                    if hasattr(store, "merge_product_lines"):
                        store.merge_product_lines(alias_map)
                    for item in stage2_pool.values():
                        s1f = item["stage1_fields"]
                        old_pl = str(s1f.get("group_l1") or "").strip()
                        if old_pl in alias_map:
                            new_pl = alias_map[old_pl]
                            s1f["group_l1"] = new_pl
                    affected_lines.update(alias_map.values())
                    cl_logger.info(
                        "[CLASSIFY %s] 阶段2A产品线自愈 | 轮次=%d(%s) | 归并别名=%d项 (%s)",
                        run_id,
                        rounds_2a,
                        conv_2a,
                        lines_merged_count,
                        alias_map,
                    )
                else:
                    cl_logger.info(
                        "[CLASSIFY %s] 阶段2A完成 | 轮次=%d(%s) | 审视 %d 条产品线，无需合并别名",
                        run_id,
                        rounds_2a,
                        conv_2a,
                        len(lines_summary),
                    )

    # ---------------- STAGE 2B: 产品线内全并发认亲（Wave0每线第1批先热身，随后全量并发） ----------------
    buckets_by_line: dict[str, list[dict[str, Any]]] = {}
    if not stage1_gate_blocked and not stage2a_gate_blocked:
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

    lines_with_new_products: set[str] = set()
    stage2_lock = threading.Lock()
    s2_start_ts = time.perf_counter()
    s2_last_log = s2_start_ts
    s2_lines_done = 0

    line_existing_prods: dict[str, list[str]] = {}
    line_known_prods: dict[str, set[str]] = {}
    line_total_chunks: dict[str, int] = {}
    line_done_chunks: dict[str, int] = {}
    warmup_jobs: list[tuple[str, int, list[dict[str, Any]]]] = []
    parallel_jobs: list[tuple[str, int, list[dict[str, Any]]]] = []
    max_chunk_depth = 0
    for g1, b_chunks in ordered_lines:
        if retag or not hasattr(store, "get_stage2_bucket_products"):
            ex_prods: list[str] = []
        else:
            ex_prods = list(store.get_stage2_bucket_products(g1, limit=1000))
        line_existing_prods[g1] = ex_prods
        line_known_prods[g1] = set(ex_prods)
        line_total_chunks[g1] = len(b_chunks)
        line_done_chunks[g1] = 0
        warmup_jobs.append((g1, 0, b_chunks[0]))
        if len(b_chunks) > max_chunk_depth:
            max_chunk_depth = len(b_chunks)
    for c_idx in range(1, max_chunk_depth):
        for g1, b_chunks in ordered_lines:
            if c_idx < len(b_chunks):
                parallel_jobs.append((g1, c_idx, b_chunks[c_idx]))

    def _run_stage2_job(g1: str, chunk_idx: int, chunk: list[dict[str, Any]]) -> tuple[str, int, list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, Any]]:
        with stage2_lock:
            prods_snapshot = list(line_existing_prods[g1])
        fields_map, meta = classify_stage2_batch(
            g1,
            chunk,
            existing_products=prods_snapshot,
            preset_model_group=norm_group,
            timeout=timeout,
            llm_caller=stage2_caller,
        )
        return g1, chunk_idx, chunk, fields_map, meta

    def _apply_stage2_result(
        g1: str,
        chunk_idx: int,
        chunk: list[dict[str, Any]],
        fields_map: dict[str, dict[str, Any]],
        meta: dict[str, Any],
    ) -> None:
        nonlocal stage2_batches_ok, stage2_batches_failed, llm_keys_tagged, llm_offers_applied, fatal_error
        nonlocal s2_last_log, s2_lines_done
        m_used = str(meta.get("model_used") or "").strip()
        with stage2_lock:
            if m_used:
                used_models.add(m_used)
            if meta.get("ok") and fields_map:
                stage2_batches_ok += 1
                cache_docs_s2: dict[str, dict[str, Any]] = {}
                sample_lookup = {it["canon_key"]: it for it in chunk}
                ex_list = line_existing_prods[g1]
                kn_set = line_known_prods[g1]
                for ck, fields in fields_map.items():
                    smp = sample_lookup.get(ck) or {}
                    cache_docs_s2[ck] = {
                        **fields,
                        "prompt_sha1": prompt_sha1,
                        "sample_title": smp.get("title", ""),
                    }
                    pname = str(fields.get("group_label") or "").strip()
                    if pname and pname not in kn_set:
                        kn_set.add(pname)
                        lines_with_new_products.add(g1)
                        if len(ex_list) < 1000:
                            ex_list.append(pname)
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

            line_done_chunks[g1] += 1
            if line_done_chunks[g1] == line_total_chunks[g1]:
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

    def _run_s2_wave(jobs: list[tuple[str, int, list[dict[str, Any]]]], wave_workers: int) -> None:
        if not jobs or _should_stop():
            return
        if wave_workers <= 1 or len(jobs) == 1:
            for g1, chunk_idx, chunk in jobs:
                if _should_stop():
                    break
                res_j = _run_stage2_job(g1, chunk_idx, chunk)
                _apply_stage2_result(*res_j)
            return
        with ThreadPoolExecutor(max_workers=wave_workers) as pool:
            in_flight2: dict[Any, tuple[str, int, list[dict[str, Any]]]] = {}
            pos2 = 0

            def _fill_s2_window() -> None:
                nonlocal pos2
                while len(in_flight2) < wave_workers and pos2 < len(jobs) and not _should_stop():
                    g1_j, cidx_j, chk_j = jobs[pos2]
                    pos2 += 1
                    fut = pool.submit(_run_stage2_job, g1_j, cidx_j, chk_j)
                    in_flight2[fut] = (g1_j, cidx_j, chk_j)

            _fill_s2_window()
            while in_flight2:
                done_s2, _ = wait(in_flight2.keys(), timeout=15.0, return_when=FIRST_COMPLETED)
                if not done_s2:
                    if not _should_stop():
                        with stage2_lock:
                            s2_done_now = stage2_batches_ok + stage2_batches_failed
                        pct2 = s2_done_now * 100.0 / stage2_batches_total if stage2_batches_total else 0.0
                        cl_logger.info(
                            "[CLASSIFY %s] 阶段2B等待返回 | 已完成批=%d/%d (%.1f%%) | 进行中=%d路 | 已运行=%.0f秒",
                            run_id,
                            s2_done_now,
                            stage2_batches_total,
                            pct2,
                            len(in_flight2),
                            time.perf_counter() - s2_start_ts,
                        )
                    continue
                for fut in done_s2:
                    g1_j, cidx_j, chk_j = in_flight2.pop(fut)
                    try:
                        res_j = fut.result()
                    except Exception as exc:
                        res_j = (
                            g1_j,
                            cidx_j,
                            chk_j,
                            {},
                            {"ok": False, "error": format_exc_summary(exc), "fatal": False},
                        )
                    _apply_stage2_result(*res_j)
                _fill_s2_window()

    if ordered_lines and not _should_stop():
        cl_logger.info(
            "[CLASSIFY %s] 阶段2B启动 | 待归并产品线=%d条 (共%d批) | 并发=%d路 (首批并行预热 + 全线并行)",
            run_id,
            len(ordered_lines),
            stage2_batches_total,
            safe_workers,
        )
        s2_start_ts = time.perf_counter()
        s2_last_log = s2_start_ts
        _run_s2_wave(warmup_jobs, min(safe_workers, max(1, len(warmup_jobs))))
        _run_s2_wave(parallel_jobs, min(safe_workers, max(1, len(parallel_jobs))))

    # ---------------- STAGE 2B 验收门禁 + STAGE 3: 不动点迭代终审与失败结转 ----------------
    stage2_gate_blocked = (
        stage2_batches_total > 0
        and (
            stage2_batches_ok == 0
            or (stage2_batches_failed / stage2_batches_total) > _STAGE_GATE_MAX_FAIL_RATIO
        )
    )
    if stage2_gate_blocked and not fatal_error:
        gate2_msg = f"S2B 失败率过高({stage2_batches_failed}/{stage2_batches_total} > 20%)，已阻断流入阶段3"
        if len(warning_notes) < 8:
            warning_notes.append(gate2_msg)
        cl_logger.warning("[CLASSIFY %s] [STAGE_GATE] %s", run_id, gate2_msg)

    lines_to_audit = sorted((lines_with_new_products | affected_lines | carryover_stage3_lines) - {""})
    if (
        lines_to_audit
        and not stage1_gate_blocked
        and not stage2a_gate_blocked
        and not stage2_gate_blocked
        and not _should_stop()
        and hasattr(store, "get_line_product_counts")
    ):
        line_count_jobs: list[tuple[str, dict[str, int]]] = []
        for g1 in lines_to_audit:
            counts = store.get_line_product_counts(g1, limit=2000)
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
            stage3_batches_total = len(line_count_jobs)
            cl_logger.info(
                "[CLASSIFY %s] 阶段3启动 | 正在对 %d 条新增/变更/待补审产品线执行多轮不动点终审...",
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
                        stage3_batches_failed += 1
                        stage3_failed_lines.append(g1)
                        fatal_error = fatal_error or str(m3.get("error") or "Stage3 fatal")
                        abort_event.set()
                    elif not m3.get("ok"):
                        stage3_batches_failed += 1
                        stage3_failed_lines.append(g1)
                        wt = f"S3[{g1}] 失败: {str(m3.get('error') or '未知错误')[:120]}"
                        if len(warning_notes) < 8:
                            warning_notes.append(wt)
                        cl_logger.warning("[CLASSIFY %s] [BATCH_WARN] %s", run_id, wt)
                    else:
                        stage3_batches_ok += 1
                        if nmap and hasattr(store, "merge_product_names"):
                            store.merge_product_names(g1, nmap)
                            products_merged_count += len(nmap)
            if products_merged_count > 0:
                cl_logger.info(
                    "[CLASSIFY %s] 阶段3完成 | 终审成功 %d/%d 条产品线 | 合并重名=%d组",
                    run_id,
                    stage3_batches_ok,
                    stage3_batches_total,
                    products_merged_count,
                )
            else:
                cl_logger.info(
                    "[CLASSIFY %s] 阶段3完成 | 终审成功 %d/%d 条产品线 | 无需合并重名",
                    run_id,
                    stage3_batches_ok,
                    stage3_batches_total,
                )

    stats_after = store.get_canonical_stats()
    active_tagged = int(stats_after.get("active_tagged") or 0)
    total_offers = int(stats_after.get("total_active") or total_active)
    coverage_pct = round(active_tagged * 100.0 / total_offers, 1) if total_offers > 0 else 100.0

    total_batches_planned = stage1_batches_total + stage2_batches_total
    total_batches_ok = stage1_batches_ok + stage2_batches_ok
    total_batches_failed = stage1_batches_failed + stage2_batches_failed
    all_stage_failures = total_batches_failed + stage2a_failed + stage3_batches_failed
    all_stage_ok = total_batches_ok + (1 if stage2a_ran_ok else 0) + stage3_batches_ok
    stopped_early = bool(stop_event is not None and stop_event.is_set() and total_batches_ok < total_batches_planned)

    if fatal_error:
        status = "skipped_no_key" if "密钥" in fatal_error else "auth_error"
    elif all_stage_failures > 0 and all_stage_ok == 0:
        status = "error"
    elif all_stage_failures > 0 or stage1_gate_blocked or stage2a_gate_blocked or stage2_gate_blocked or stopped_early:
        status = "partial"
    elif cache_applied == 0 and llm_offers_applied == 0 and total_batches_planned == 0 and stage3_batches_total == 0:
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
        "stage2a_failed": stage2a_failed,
        "stage2_batches_total": stage2_batches_total,
        "stage2_batches_ok": stage2_batches_ok,
        "stage2_batches_failed": stage2_batches_failed,
        "stage3_batches_total": stage3_batches_total,
        "stage3_batches_ok": stage3_batches_ok,
        "stage3_batches_failed": stage3_batches_failed,
        "stage3_failed_lines": sorted(set(stage3_failed_lines)),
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
        "error_summary": fatal_error or (warning_notes[0] if warning_notes else ""),
    }

    if hasattr(store, "save_classify_run_summary"):
        store.save_classify_run_summary(summary)

    _write_classify_audit(summary)
    return summary
