# -*- coding: utf-8 -*-
"""零过滤 · 单主线 · 两级自愈 AI 语义清洗、去重缓存、并发调度与工作台全链路离线测试。"""
from __future__ import annotations

import logging
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Mapping

from fastapi.testclient import TestClient

from core.ai.llm_gateway import render_prompt_template
from core.search_utils import matches_search_tokens
from supply.canonicalizer import (
    _extract_short_title_snippet,
    _flatten_alias_map,
    _select_relevant_existing_products,
    build_group_l1_key,
    build_group_l2_key,
    build_stage1_fields,
    build_stage2_fields,
    classify_stage1_batch,
    classify_stage2_batch,
    compute_canon_key,
    consolidate_line_products,
    consolidate_product_lines,
    run_canonicalize_pass,
)
from supply.schema import SupplyOffer
from workbench.app import create_workbench_app


class _InMemoryCanonicalSupplyStore:
    """严格还原 MongoDB 零过滤单轴两级自愈仓储行为的离线内存 SupplyStore。"""

    def __init__(self, offers: list[SupplyOffer]) -> None:
        self._docs: dict[tuple[str, str], dict[str, Any]] = {
            (o.source_id, o.external_id): o.model_dump(mode="python") for o in offers
        }
        self._cache: dict[str, dict[str, Any]] = {}
        self._classify_runs: list[dict[str, Any]] = []

    def ping(self) -> None:
        pass

    def ensure_indexes(self) -> None:
        pass

    def count_all_active_offers(self) -> int:
        return sum(1 for d in self._docs.values() if d.get("active", True))

    def list_offers_for_canonicalize(self, *, only_untagged: bool = True) -> list[dict[str, Any]]:
        out = []
        for d in self._docs.values():
            if not d.get("active", True):
                continue
            if only_untagged and int(d.get("canon_stage") or 0) >= 2:
                continue
            out.append(dict(d))
        return out

    def bulk_set_offer_canon_keys(self, rows: list[tuple[str, str, str]]) -> int:
        cnt = 0
        for sid, eid, ck in rows:
            doc = self._docs.get((sid, eid))
            if doc is not None and doc.get("canon_key") != ck:
                doc["canon_key"] = ck
                cnt += 1
        return cnt

    def get_canonical_cache_map(self, keys: list[str]) -> dict[str, dict[str, Any]]:
        return {k: dict(self._cache[k]) for k in keys if k in self._cache}

    def upsert_canonical_cache_batch(self, entries: list[dict[str, Any]]) -> int:
        for e in entries:
            self._cache[e["canon_key"]] = dict(e)
        return len(entries)

    def apply_canonical_cache_to_offers(
        self,
        cache_by_key: Mapping[str, Mapping[str, Any]],
        *,
        only_untagged: bool = False,
    ) -> int:
        touched = 0
        for doc in self._docs.values():
            if not doc.get("active", True):
                continue
            if only_untagged and int(doc.get("canon_stage") or 0) >= 2:
                continue
            ck = doc.get("canon_key") or ""
            if ck in cache_by_key:
                doc.update({
                    k: v
                    for k, v in cache_by_key[ck].items()
                    if k not in ("sample_title", "prompt_sha1")
                })
                touched += 1
        return touched

    def get_informative_category_sources(self) -> set[str]:
        cats_by_src: dict[str, set[str]] = {}
        for d in self._docs.values():
            if not d.get("active", True):
                continue
            sid = str(d.get("source_id") or "").strip()
            rc = str(d.get("raw_category") or "").strip()
            if sid and rc:
                cats_by_src.setdefault(sid, set()).add(rc)
        return {sid for sid, cs in cats_by_src.items() if len(cs) > 1}

    def get_stage1_taxonomy(self, *, line_limit: int = 200, min_line_count: int = 2) -> dict[str, Any]:
        line_cnt: Counter[str] = Counter()
        for entry in self._cache.values():
            pl = str(entry.get("group_l1") or "").strip()
            if pl and pl != "misc":
                line_cnt[pl] += 1
        top_lines = dict(line_cnt.most_common(line_limit))
        mature = [k for k, n in top_lines.items() if n >= min_line_count]
        return {
            "product_lines": mature,
            "product_line_counts": top_lines,
        }

    def get_product_lines_summary(self, *, limit: int = 2000, samples_per_line: int = 4) -> dict[str, dict[str, Any]]:
        grouped: dict[str, dict[str, Any]] = {}
        for entry in self._cache.values():
            pl = str(entry.get("group_l1") or "").strip()
            if not pl:
                continue
            ent = grouped.setdefault(pl, {"count": 0, "samples": []})
            ent["count"] += 1
            txt = str(entry.get("canon_clean_desc") or entry.get("sample_title") or "").strip()[:120]
            if txt and len(ent["samples"]) < samples_per_line and txt not in ent["samples"]:
                ent["samples"].append(txt)
        ordered = sorted(grouped.items(), key=lambda kv: (-kv[1]["count"], kv[0]))[:limit]
        return dict(ordered)

    def merge_product_lines(self, alias_map: Mapping[str, str]) -> int:
        touched = 0
        for old_line, new_line in alias_map.items():
            for entry in self._cache.values():
                if entry.get("group_l1") == old_line:
                    entry["group_l1"] = new_line
                    lbl = str(entry.get("group_label") or "").strip()
                    if lbl:
                        entry["group_l2"] = build_group_l2_key(new_line, lbl)
            for doc in self._docs.values():
                if doc.get("group_l1") == old_line:
                    doc["group_l1"] = new_line
                    lbl = str(doc.get("group_label") or "").strip()
                    if lbl:
                        doc["group_l2"] = build_group_l2_key(new_line, lbl)
                    touched += 1
        return touched

    def get_stage2_bucket_products(self, group_l1: str, *, limit: int = 1000) -> list[str]:
        prods: list[str] = []
        for entry in self._cache.values():
            if entry.get("group_l1") == group_l1 and int(entry.get("canon_stage") or 0) == 2:
                lbl = str(entry.get("group_label") or "").strip()
                if lbl and lbl not in prods:
                    prods.append(lbl)
        return prods[:limit]

    def get_line_product_counts(self, group_l1: str, *, limit: int = 2000) -> dict[str, int]:
        cnt: Counter[str] = Counter()
        for entry in self._cache.values():
            if entry.get("group_l1") == group_l1 and int(entry.get("canon_stage") or 0) == 2:
                lbl = str(entry.get("group_label") or "").strip()
                if lbl:
                    cnt[lbl] += 1
        return dict(cnt.most_common(limit))

    def merge_product_names(self, group_l1: str, name_map: Mapping[str, str]) -> int:
        touched = 0
        for old_name, new_name in name_map.items():
            new_g2 = build_group_l2_key(group_l1, new_name)
            for entry in self._cache.values():
                if entry.get("group_l1") == group_l1 and entry.get("group_label") == old_name:
                    entry["group_label"] = new_name
                    entry["group_l2"] = new_g2
            for doc in self._docs.values():
                if doc.get("group_l1") == group_l1 and doc.get("group_label") == old_name:
                    doc["group_label"] = new_name
                    doc["group_l2"] = new_g2
                    touched += 1
        return touched

    def save_classify_run_summary(self, summary: Mapping[str, Any]) -> None:
        self._classify_runs.insert(0, dict(summary))

    def list_recent_classify_runs(self, *, limit: int = 20) -> list[dict[str, Any]]:
        return self._classify_runs[:limit]

    def get_canonical_stats(self) -> dict[str, Any]:
        active = [d for d in self._docs.values() if d.get("active", True)]
        tagged = [d for d in active if int(d.get("canon_stage") or 0) == 2]
        s1_only = [d for d in active if int(d.get("canon_stage") or 0) == 1]
        l1 = {d["group_l1"] for d in active if d.get("group_l1")}
        l2 = {d["group_l2"] for d in active if d.get("group_l2")}
        return {
            "total_active": len(active),
            "active_tagged": len(tagged),
            "stage1_only": len(s1_only),
            "pending_count": max(0, len(active) - len(tagged)),
            "coverage_pct": round(len(tagged) * 100.0 / len(active), 1) if active else 100.0,
            "groups_l1_count": len(l1),
            "groups_l2_count": len(l2),
        }

    def query_offers(self, **kwargs: Any) -> dict[str, Any]:
        g2 = (kwargs.get("group_l2") or "").strip()
        g1 = (kwargs.get("group_l1") or "").strip()
        q = (kwargs.get("q") or "").strip()
        items = []
        for d in self._docs.values():
            if not d.get("active", True):
                continue
            if g2 and d.get("group_l2") != g2:
                continue
            if g1 and d.get("group_l1") != g1:
                continue
            if q and not matches_search_tokens(
                (
                    d.get("title"),
                    d.get("summary"),
                    d.get("raw_category"),
                    d.get("external_id"),
                    d.get("shop_name"),
                    d.get("origin_domain"),
                    d.get("group_label"),
                    d.get("group_l1"),
                    d.get("group_l2"),
                    d.get("source_id"),
                    d.get("warranty"),
                ),
                q,
            ):
                continue
            items.append(SupplyOffer.model_validate(d))
        return {"items": items, "total": len(items), "page": 1, "page_size": 30, "total_pages": 1}

    def query_offer_groups(self, **kwargs: Any) -> dict[str, Any]:
        level = "l1" if kwargs.get("level") == "l1" else "l2"
        gfield = "group_l1" if level == "l1" else "group_l2"
        q = (kwargs.get("q") or "").strip()
        buckets: dict[str, list[dict[str, Any]]] = {}
        for d in self._docs.values():
            if not d.get("active", True):
                continue
            if q and not matches_search_tokens(
                (
                    d.get("group_label"),
                    d.get("title"),
                    d.get("group_l1"),
                    d.get("group_l2"),
                    d.get("summary"),
                    d.get("raw_category"),
                    d.get("shop_name"),
                    d.get("source_id"),
                ),
                q,
            ):
                continue
            gk = d.get(gfield) or ""
            if not gk:
                continue
            buckets.setdefault(gk, []).append(d)
        groups = []
        for gk, arr in sorted(buckets.items(), key=lambda x: -len(x[1])):
            arr_sorted = sorted(arr, key=lambda x: (x.get("price") or 9e9, x["source_id"]))
            first = arr_sorted[0]
            cny_prices = [x["price"] for x in arr_sorted if x.get("currency") == "CNY" and x.get("price")]
            usd_prices = [x["price"] for x in arr_sorted if x.get("currency") == "USD" and x.get("price")]
            lbl = gk if level == "l1" else (first.get("group_label") or gk)
            groups.append({
                "group_key": gk,
                "group_field": gfield,
                "group_l1": first.get("group_l1", ""),
                "group_label": lbl,
                "offer_count": len(arr_sorted),
                "in_stock_count": sum(1 for x in arr_sorted if x.get("in_stock") is True),
                "source_count": len({x["source_id"] for x in arr_sorted}),
                "sources": sorted({x["source_id"] for x in arr_sorted}),
                "faka_dock_count": 0,
                "min_cny": min(cny_prices) if cny_prices else None,
                "min_usd": min(usd_prices) if usd_prices else None,
                "top_offers": arr_sorted[:5],
            })
        return {"items": groups, "total": len(groups), "page": 1, "page_size": 24, "total_pages": 1, "level": level}

    def query_group_offers(
        self,
        *,
        group_field: str = "group_l2",
        group_key: str,
        in_stock_only: bool = False,
        limit: int = 100,
    ) -> dict[str, Any]:
        rows = [
            dict(d)
            for d in self._docs.values()
            if d.get("active", True) and d.get(group_field) == group_key and (not in_stock_only or d.get("in_stock") is True)
        ]
        rows.sort(key=lambda x: (x.get("price") or 9e9, x["source_id"]))
        return {
            "items": [SupplyOffer.model_validate(r) for r in rows[:limit]],
            "total": len(rows),
            "group_field": group_field,
            "group_key": group_key,
        }

    def clear_all_supply_data(self) -> dict[str, int]:
        n = len(self._docs)
        self._docs.clear()
        self._cache.clear()
        self._classify_runs.clear()
        return {"supply_offers": n}

    def list_source_statuses(self) -> list[Any]:
        return []

    def list_recent_runs(self, *, limit: int = 20) -> list[Any]:
        return []

    def get_offer_stats(self) -> dict[str, Any]:
        return {"total_active": len(self._docs), "by_source": [], "by_category": []}


def test_prompts_rendering_and_pure_title_canon_key() -> None:
    """验证全部 4 个纯抽象提示词渲染，以及 canon_key 100% 仅依赖纯净 title。"""
    s1_txt, s1_meta = render_prompt_template(
        "offer_stage1_tag.md",
        {
            "EXISTING_LINES_JSON": '["chatgpt","grok"]',
            "ITEMS_JSON": '[{"id":"0","title":"GPT Plus 月卡"}]',
        },
    )
    assert s1_meta["prompt_file"] == "offer_stage1_tag.md"
    assert "{{" not in s1_txt and '"GPT Plus 月卡"' in s1_txt

    s2a_txt, s2a_meta = render_prompt_template(
        "offer_stage2_consolidate_lines.md",
        {"LINES_SUMMARY_JSON": '{"xai":["Grok Plus 月卡"]}'},
    )
    assert s2a_meta["prompt_file"] == "offer_stage2_consolidate_lines.md"
    assert "{{" not in s2a_txt and "Grok Plus 月卡" in s2a_txt

    s2b_txt, s2b_meta = render_prompt_template(
        "offer_stage2_group.md",
        {
            "PRODUCT_LINE": "chatgpt",
            "EXISTING_PRODUCTS_JSON": '["ChatGPT Plus｜官方代充｜1个月"]',
            "ITEMS_JSON": '[{"id":"0","title":"GPT Plus 官方直充 30天","clean_desc":"ChatGPT Plus 官方代充1个月"}]',
        },
    )
    assert s2b_meta["prompt_file"] == "offer_stage2_group.md"
    assert "{{" not in s2b_txt and "chatgpt" in s2b_txt

    s3_txt, s3_meta = render_prompt_template(
        "offer_stage3_consolidate_products.md",
        {"PRODUCT_LINE": "chatgpt", "NAMES_JSON": '{"ChatGPT Plus｜代充｜1个月":3}'},
    )
    assert s3_meta["prompt_file"] == "offer_stage3_consolidate_products.md"
    assert "{{" not in s3_txt

    o_a = SupplyOffer(
        source_id="cardnav",
        external_id="a1",
        title="  ChatGPT   Plus 官方直充【1个月】 ",
        category="ai_subscription",
        price=120.0,
        currency="CNY",
        summary="渠道A 促销",
        in_stock=True,
        fetched_at="2026-12-05T00:00:00+00:00",
    )
    o_b = SupplyOffer(
        source_id="goingbus",
        external_id="b1",
        title="chatgpt plus 官方直充【1个月】",
        category="account_goods",
        price=15.9,
        currency="USD",
        summary="渠道B 质保一年",
        in_stock=False,
        fetched_at="2026-12-05T00:00:00+00:00",
    )
    assert compute_canon_key(o_a) == compute_canon_key(o_b)


def test_helpers_builders_zero_filter_and_candidate_recall() -> None:
    """验证极简字段构造（零额外标签/大类）、传递别名链展平、混合召回与短标题摘录。"""
    s1 = build_stage1_fields(
        {
            "product_line": "Muse AI",
            "clean_desc": "Muse AI 10亿 Token 成品账号",
            "tags": ["10亿Token"],
        },
        canon_key="ck-muse-1",
        updated_at="2026-12-05T00:00:00+00:00",
    )
    assert set(s1.keys()) == {"canon_key", "canon_stage", "canon_clean_desc", "group_l1", "group_l2", "group_label", "canon_source", "canon_updated_at"}
    assert s1["canon_stage"] == 1
    assert s1["group_l1"] == build_group_l1_key("muse_ai") == "muse_ai"
    assert s1["canon_clean_desc"] == "Muse AI 10亿 Token 成品账号"

    # Stage 2B 零过滤：即便空 product_name 也安全兜底为 clean_desc，且绝不再附带废弃旧字段
    s2_ok = build_stage2_fields(s1, {"product_name": "Muse AI｜成品号｜10亿 Token", "extra_tags": ["⚠️首登质保"]})
    assert set(s2_ok.keys()) == {"canon_key", "canon_stage", "canon_clean_desc", "group_l1", "group_l2", "group_label", "canon_source", "canon_updated_at"}
    assert s2_ok["canon_stage"] == 2
    assert s2_ok["group_label"] == "Muse AI｜成品号｜10亿 Token"
    assert s2_ok["group_l2"] == build_group_l2_key("muse_ai", "Muse AI｜成品号｜10亿 Token")

    s2_fb = build_stage2_fields(s1, {"product_name": ""})
    assert s2_fb["group_label"] == "Muse AI 10亿 Token 成品账号"

    # 传递链 + 环路安全展平
    flat = _flatten_alias_map(
        {"a": "b", "b": "c", "c": "c", "x": "y", "y": "x", "unknown_k": "c"},
        valid_keys={"a", "b", "c", "x", "y"},
        slug_normalize=True,
    )
    assert flat["a"] == "c" and flat["b"] == "c"
    assert flat.get("y") == "x" and "x" not in flat and "unknown_k" not in flat

    # 混合召回：同时保留高频核心 Top 25 骨架 + 召回长尾末尾匹配的偏门规格
    pool = [f"高频核心品_{i:02d}" for i in range(30)] + [f"无关长尾品_{i}" for i in range(85)] + ["ChatGPT Plus｜半价资格代充｜1个月"]
    recalled = _select_relevant_existing_products(
        pool,
        [{"title": "GPT PLUS 单月半价号代充", "clean_desc": "ChatGPT Plus 半价资格代充 1个月"}],
        max_candidates=80,
        core_top=25,
    )
    assert len(recalled) == 80
    for core_i in range(25):
        assert f"高频核心品_{core_i:02d}" in recalled
    assert "ChatGPT Plus｜半价资格代充｜1个月" in recalled

    # 短标题不变量（<16 字非冗余摘要才附带，>=16 字不附带）
    assert _extract_short_title_snippet("环球巴士 - 爆米花", "AI 大模型会员合租 1个月") == "AI 大模型会员合租 1个月"
    assert _extract_short_title_snippet("100刀余额", "100刀余额") == ""
    assert _extract_short_title_snippet("ChatGPT Plus 官方直充 1个月稳定版", "附带长篇宣传介绍") == ""


def test_four_step_self_healing_pipeline_and_workbench() -> None:
    """端到端验证：
    1) 全新空库以空 existing_lines 启动，Wave 1 只让 >=2 条成熟产品线进入 Wave 2（防单条歪词污染）；
    2) Stage 2A 在全部 Stage 1 结束后全局俯瞰，将别名线（如 xai -> grok）同步归并进缓存/在库报价/候选池；
    3) Stage 2B 拆掉 category/delivery 死墙，同产品线内跨类合并（Muse credits + account 合并为同一商品），
       零过滤保留短信接码/虚拟卡，且严格不混半价与正价；
    4) Stage 3 二级自愈合并纯措辞重名，更新 group_l2；
    5) 缓存命中 0 AI、缺失密钥 fatal 中止、Workbench 全链路 HTTP 200。
    """
    now = "2026-12-05T00:00:00+00:00"
    offers = [
        # Wave 1 & Wave 2 混合进入：Muse 跨 credits/account 同产品线，Grok 偶发裂成 xai，还有 1 条短信接码与 1 条半价 Plus
        SupplyOffer(source_id="aiapiprice", external_id="m1", title="Muse AI 10亿 Token 成品号", category="ai_subscription", price=8.0, currency="CNY", in_stock=True, fetched_at=now),
        SupplyOffer(source_id="cardnav", external_id="m2", title="Muse成品号 额度 10亿 token", category="ai_subscription", price=7.5, currency="CNY", in_stock=True, fetched_at=now),
        SupplyOffer(source_id="goingbus", external_id="g1", title="GroK Plus 8刀 月卡", category="ai_subscription", price=55.0, currency="CNY", in_stock=True, fetched_at=now),
        SupplyOffer(source_id="openprice", external_id="g2", title="xAI GroK Plus 8$ 官方订阅", category="ai_subscription", price=52.0, currency="CNY", in_stock=True, fetched_at=now),
        SupplyOffer(source_id="aiapiprice", external_id="s1", title="OpenAI Codex 手机接码 美国实卡", category="sms_verify", price=2.0, currency="CNY", in_stock=True, fetched_at=now),
        SupplyOffer(source_id="qifeng_ai", external_id="p1", title="ChatGPT Plus 官方代充 1个月", category="ai_subscription", price=130.0, currency="CNY", in_stock=True, fetched_at=now),
        SupplyOffer(source_id="zhanghaoya", external_id="p2", title="ChatGPT Plus 半价号代充 1个月", category="ai_subscription", price=68.0, currency="CNY", in_stock=True, fetched_at=now),
        SupplyOffer(source_id="ggsel", external_id="p3", title="GPT Plus 直充月卡（30天官方订阅）", category="ai_subscription", price=115.0, currency="CNY", in_stock=True, fetched_at=now),
    ]
    store = _InMemoryCanonicalSupplyStore(offers)

    s1_contexts: list[dict[str, Any]] = []
    s2a_calls: list[dict[str, list[str]]] = []
    s2b_calls: list[tuple[str, list[str]]] = []
    s3_calls: list[tuple[str, dict[str, int]]] = []

    def _stub_s1(batch: list[dict[str, Any]], ctx: dict[str, Any]):
        s1_contexts.append(dict(ctx))
        rows = []
        for it in batch:
            t = it["title"]
            assert set(it.keys()) == {"id", "title"}
            if "Muse" in t:
                rows.append({"id": it["id"], "product_line": "muse_ai", "clean_desc": "Muse AI 10亿 Token 成品号"})
            elif "xAI" in t:
                # 故意制造 1 个单条别名裂口 xai，测试词表门槛防污染 + Stage 2A 自愈合并进 grok
                rows.append({"id": it["id"], "product_line": "xai", "clean_desc": "Grok Plus 8美元官方月卡订阅"})
            elif "Gro" in t:
                rows.append({"id": it["id"], "product_line": "grok", "clean_desc": "Grok Plus 8美元官方月卡订阅"})
            elif "接码" in t:
                rows.append({"id": it["id"], "product_line": "sms_verification", "clean_desc": "OpenAI Codex 美国实卡一次性短信接码"})
            else:
                rows.append({"id": it["id"], "product_line": "chatgpt", "clean_desc": t})
        return rows, {"ok": True, "model_used": "group-medium-stub"}

    def _stub_s2a(lines_summary: dict[str, list[str]]):
        s2a_calls.append(dict(lines_summary))
        merges = {"xai": "grok"} if "xai" in lines_summary and "grok" in lines_summary else {}
        return merges, {"ok": True, "model_used": "group-medium-stub"}

    def _stub_s2b(batch: list[dict[str, Any]], ctx: dict[str, Any]):
        s2b_calls.append((ctx["product_line"], list(ctx["existing_products"])))
        rows = []
        for it in batch:
            assert set(it.keys()) == {"id", "title", "clean_desc"}
            t = it["title"]
            if "Muse" in t:
                rows.append({"id": it["id"], "product_name": "Muse AI｜成品号｜10亿 Token"})
            elif "Gro" in t:
                rows.append({"id": it["id"], "product_name": "Grok Plus｜代充｜1个月"})
            elif "接码" in t:
                rows.append({"id": it["id"], "product_name": "OpenAI/Codex接码｜代接｜单次｜美国实卡"})
            elif "半价" in t:
                rows.append({"id": it["id"], "product_name": "ChatGPT Plus｜代充｜1个月｜半价资格"})
            elif "30天" in t:
                # 故意制造纯措辞等价重名，交由 Stage 3 终审合并
                rows.append({"id": it["id"], "product_name": "ChatGPT Plus｜官方直充｜30天"})
            else:
                rows.append({"id": it["id"], "product_name": "ChatGPT Plus｜官方代充｜1个月"})
        return rows, {"ok": True, "model_used": "group-medium-stub"}

    def _stub_s3(product_line: str, name_counts: dict[str, int]):
        s3_calls.append((product_line, dict(name_counts)))
        if product_line == "chatgpt" and "ChatGPT Plus｜官方直充｜30天" in name_counts and "ChatGPT Plus｜官方代充｜1个月" in name_counts:
            return {"ChatGPT Plus｜官方直充｜30天": "ChatGPT Plus｜官方代充｜1个月"}, {"ok": True, "model_used": "group-medium-stub"}
        return {}, {"ok": True, "model_used": "group-medium-stub"}

    res = run_canonicalize_pass(
        store,
        trigger="test_4step",
        batch_size=3,
        workers=2,
        preset_model_group="medium",
        stage1_caller=_stub_s1,
        line_consolidator_caller=_stub_s2a,
        stage2_caller=_stub_s2b,
        product_consolidator_caller=_stub_s3,
    )
    assert res["status"] == "ok"
    assert res["model_group"] == "medium"
    assert res["coverage_pct"] == 100.0
    assert s1_contexts[0]["product_lines"] == []  # 全新空库不写死任何预设产品线！
    assert len(s2a_calls) == 1
    assert res["lines_merged_count"] == 1
    assert res["products_merged_count"] == 1
    # 验证 Stage 1 成熟词门槛：任何仅出现 1 次的产品线不会进入 Wave 2 的 reference 词表
    for ctx in s1_contexts[1:]:
        assert "xai" not in ctx["product_lines"]

    # 验证零过滤 + 跨死墙合并 + 两级自愈结果
    assert store._docs[("aiapiprice", "m1")]["group_l2"] == store._docs[("cardnav", "m2")]["group_l2"]  # Muse 跨 credits/account 合并
    assert store._docs[("goingbus", "g1")]["group_l1"] == "grok"
    assert store._docs[("openprice", "g2")]["group_l1"] == "grok"  # xai 自愈合并进 grok
    assert store._docs[("goingbus", "g1")]["group_l2"] == store._docs[("openprice", "g2")]["group_l2"]
    assert store._docs[("aiapiprice", "s1")]["group_l1"] == "sms_verification"  # 短信接码未被过滤，完整建品
    assert store._docs[("qifeng_ai", "p1")]["group_l2"] == store._docs[("ggsel", "p3")]["group_l2"]  # Stage 3 自愈合并 30天 -> 1个月
    assert store._docs[("zhanghaoya", "p2")]["group_l2"] != store._docs[("qifeng_ai", "p1")]["group_l2"]  # 半价与正价严格隔离
    assert res["groups_l1_count"] == 4  # muse_ai, grok, sms_verification, chatgpt
    assert res["groups_l2_count"] == 5  # Muse10亿, GrokPlus, Codex接码, Plus正价(含p1/p3), Plus半价

    # Pass 2: 重复标题 100% 命中持久化缓存，0 次 LLM 调用
    dup = SupplyOffer(source_id="plati_market", external_id="pm1", title="xAI GroK Plus 8$ 官方订阅", category="ai_subscription", price=49.0, currency="CNY", in_stock=True, fetched_at=now)
    store._docs[("plati_market", "pm1")] = dup.model_dump(mode="python")
    prev_s1 = len(s1_contexts)
    res_cache = run_canonicalize_pass(
        store,
        trigger="test_cache",
        stage1_caller=_stub_s1,
        line_consolidator_caller=_stub_s2a,
        stage2_caller=_stub_s2b,
        product_consolidator_caller=_stub_s3,
    )
    assert len(s1_contexts) == prev_s1 and res_cache["cache_applied"] == 1 and res_cache["status"] == "ok"

    # Workbench 全链路测试
    app = create_workbench_app(supply_store=store, classify_fn=lambda: {"status": "ok", "offers_updated": 0})
    client = TestClient(app)
    r_l2 = client.get("/groups?level=l2")
    assert r_l2.status_code == 200
    assert "ChatGPT Plus｜官方代充｜1个月" in r_l2.text
    assert "OpenAI/Codex接码｜代接｜单次｜美国实卡" in r_l2.text
    assert client.get("/groups?level=l1").status_code == 200
    assert client.get("/").status_code == 200
    assert client.get("/stats").status_code == 200
    g2_grok = store._docs[("openprice", "g2")]["group_l2"]
    r_api = client.get(f"/api/group-offers?group_field=group_l2&group_key={g2_grok}")
    assert r_api.status_code == 200 and r_api.json()["total"] == 3
    assert client.post("/api/classify").json()["started"] is True

    # Fatal 缺失密钥立即中止
    store._docs[("cardnav", "need-key")] = SupplyOffer(source_id="cardnav", external_id="need-key", title="Claude Max 月卡", category="ai_subscription", price=500.0, currency="CNY", in_stock=True, fetched_at=now).model_dump(mode="python")
    res_fatal = run_canonicalize_pass(
        store,
        trigger="test_fatal",
        batch_size=1,
        workers=1,
        stage1_caller=lambda b, c: (None, {"ok": False, "error": "ValueError: 未配置 API 密钥"}),
    )
    assert res_fatal["status"] == "skipped_no_key"


def test_default_uses_model_group_medium_and_emits_live_logs(monkeypatch: Any) -> None:
    """验证默认仅传 preset_model_group='medium'（绝不指定具体模型）与实时日志输出。"""
    import settings as app_settings
    import supply.canonicalizer as canon_mod

    assert app_settings.AUTO_CLASSIFY_MODEL_GROUP == "medium"
    captured: list[dict[str, Any]] = []

    def _fake_call_llm_json(**kwargs: Any):
        captured.append(kwargs)
        tl = kwargs.get("task_label")
        if tl == "supply_stage1_tag":
            return (
                [{"id": "0", "product_line": "chatgpt", "clean_desc": "ChatGPT Plus 1个月"}],
                {"ok": True, "model_used": "group-medium-auto"},
            )
        if tl == "supply_stage2b_group":
            return (
                [{"id": "0", "product_name": "ChatGPT Plus｜官方代充｜1个月"}],
                {"ok": True, "model_used": "group-medium-auto"},
            )
        return ({}, {"ok": True, "model_used": "group-medium-auto"})

    monkeypatch.setattr(canon_mod, "call_llm_json", _fake_call_llm_json)
    s1_map, s1_meta = classify_stage1_batch(
        [{"canon_key": "k-med-1", "title": "ChatGPT Plus 月卡直充"}],
    )
    assert s1_meta["ok"] is True and "k-med-1" in s1_map
    assert captured[0]["model"] is None and captured[0]["preset_model_group"] == "medium"

    s2_map, s2_meta = classify_stage2_batch(
        "chatgpt",
        [{"canon_key": "k-med-1", "title": "ChatGPT Plus 月卡直充", "stage1_fields": s1_map["k-med-1"]}],
    )
    assert s2_meta["ok"] is True and "k-med-1" in s2_map
    assert captured[1]["model"] is None and captured[1]["preset_model_group"] == "medium"

    alias_map, m2a = consolidate_product_lines({"xai": ["Grok"], "grok": ["Grok"]})
    assert m2a["ok"] is True and captured[2]["preset_model_group"] == "medium"

    prod_map, m3 = consolidate_line_products("chatgpt", {"名称A": 1, "名称B": 2})
    assert m3["ok"] is True and captured[3]["preset_model_group"] == "medium"

    monkeypatch.setenv("VIRTUAL_SHOP_LOG_DIR", "-")
    now = "2026-12-05T00:00:00+00:00"
    store = _InMemoryCanonicalSupplyStore([
        SupplyOffer(source_id="cardnav", external_id=f"live-{idx}", title=f"ChatGPT Plus 测试套餐 #{idx}", category="ai_subscription", price=100.0 + idx, currency="CNY", in_stock=True, fetched_at=now)
        for idx in range(3)
    ])
    records: list[str] = []

    class _ListHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(self.format(record))

    cl_logger = logging.getLogger("virtual_shop.supply.classify")
    h = _ListHandler()
    cl_logger.addHandler(h)
    try:
        res = run_canonicalize_pass(store, trigger="live_log_test", batch_size=1, workers=1, preset_model_group="medium")
    finally:
        cl_logger.removeHandler(h)

    assert res["status"] == "ok" and res["stage1_batches_ok"] == 3 and res["stage2_batches_ok"] == 3
    joined = "\n".join(records)
    assert "启动 |" in joined and "阶段1进度 |" in joined and "S1批=3/3" in joined and "完成 |" in joined


def test_supply_store_upsert_groups_and_merges() -> None:
    """验证 SupplyStore 预填充缓存、零过滤分组管线与两级自愈写库操作。"""
    from supply.store import SupplyStore

    now = "2026-12-05T00:00:00+00:00"
    free_offer = SupplyOffer(
        source_id="cardnav",
        external_id="cn-upsert-1",
        title="ChatGPT Plus 官方直充月卡",
        category="ai_subscription",
        price=120.0,
        currency="CNY",
        in_stock=True,
        fetched_at=now,
    )
    ck_free = compute_canon_key(free_offer)
    s1 = build_stage1_fields(
        {"category": "subscription", "product_line": "chatgpt", "delivery_form": "recharge", "clean_desc": "ChatGPT Plus 1个月"},
        canon_key=ck_free,
        updated_at=now,
    )
    cached_fields = build_stage2_fields(
        s1,
        {"product_name": "ChatGPT Plus｜官方代充｜1个月", "extra_tags": ["官方直充"]},
        updated_at=now,
    )

    written_docs: list[dict[str, Any]] = []
    recorded_pipelines: list[list[dict[str, Any]]] = []
    bulk_cache_ops: list[Any] = []
    bulk_offer_ops: list[Any] = []
    existing_rows: list[dict[str, Any]] = []

    class _FakeCursor:
        def __init__(self, rows: list[dict[str, Any]]) -> None:
            self._rows = rows

        def __iter__(self):
            return iter(self._rows)

    class _FakeOffersColl:
        def find(self, *args: Any, **kwargs: Any):
            return _FakeCursor(list(existing_rows))

        def distinct(self, field: str, filt: dict[str, Any]):
            return ["Grok Plus｜代充｜1个月"]

        def bulk_write(self, ops: list[Any], ordered: bool = False):
            bulk_offer_ops.extend(ops)
            for op in ops:
                if hasattr(op, "_doc"):
                    written_docs.append(dict(op._doc))
            return type("_BulkRes", (), {"matched_count": len(ops), "modified_count": len(ops)})()

        def update_many(self, *args: Any, **kwargs: Any):
            return type("_BulkRes", (), {"modified_count": 0})()

        def aggregate(self, pipeline: list[dict[str, Any]], **kwargs: Any):
            recorded_pipelines.append(pipeline)
            return [{"meta": [], "items": []}]

    class _FakeCacheColl:
        def find(self, query: dict[str, Any], projection: dict[str, Any]):
            if "canon_key" in query:
                wanted = set(query.get("canon_key", {}).get("$in", []))
                return _FakeCursor([dict(cached_fields)] if ck_free in wanted else [])
            if query.get("group_l1") == "xai":
                return _FakeCursor([{"canon_key": "k-xai", "group_label": "Grok Plus｜代充｜1个月"}])
            return _FakeCursor([])

        def bulk_write(self, ops: list[Any], ordered: bool = False):
            bulk_cache_ops.extend(ops)
            return type("_BulkRes", (), {"matched_count": len(ops), "modified_count": len(ops)})()

    store = SupplyStore.__new__(SupplyStore)
    store._offers = _FakeOffersColl()
    store._events = type("_FakeEvents", (), {"insert_many": lambda self, *a, **k: None})()
    store._canon_cache = _FakeCacheColl()

    # 1) 全新商品：通过 $setOnInsert 原子带入缓存清洗字段，不把清洗字段混入 $set
    upserted, deactivated = store.upsert_offers("cardnav", [free_offer])
    assert (upserted, deactivated) == (1, 0)
    ins_doc = written_docs[0]
    assert "$setOnInsert" in ins_doc
    assert ins_doc["$setOnInsert"]["canon_stage"] == 2
    assert ins_doc["$setOnInsert"]["group_l1"] == "chatgpt"
    assert ins_doc["$setOnInsert"]["group_label"] == "ChatGPT Plus｜官方代充｜1个月"
    assert "canon_stage" not in ins_doc["$set"] and "group_l2" not in ins_doc["$set"]

    # 2) 已存在且标题未变（canon_key 一致）：绝不覆写任何清洗分组字段（消除与后台清洗竞态）
    written_docs.clear()
    existing_rows.append({
        "external_id": "cn-upsert-1",
        "title": free_offer.title,
        "canon_key": ck_free,
        "price": 120.0,
        "currency": "CNY",
        "in_stock": True,
        "active": True,
        "url": "",
    })
    store.upsert_offers("cardnav", [free_offer.model_copy(update={"price": 115.0})])
    upd_same = written_docs[0]
    assert "$setOnInsert" not in upd_same
    assert upd_same["$set"]["price"] == 115.0
    assert not any(k in upd_same["$set"] for k in ("canon_key", "canon_stage", "group_l1", "group_l2", "group_label"))

    # 3) 已存在但标题改变：重置清洗进度与新 canon_key
    written_docs.clear()
    changed_offer = free_offer.model_copy(update={"title": "ChatGPT Pro 独享成品号"})
    store.upsert_offers("cardnav", [changed_offer])
    upd_chg = written_docs[0]
    assert upd_chg["$set"]["canon_key"] == compute_canon_key(changed_offer)
    assert upd_chg["$set"]["canon_stage"] == 0

    grp_res = store.query_offer_groups(q="chatgpt", level="l2", sort="min_cny_asc")
    assert grp_res == {"items": [], "total": 0, "page": 1, "page_size": 24, "total_pages": 1, "level": "l2"}
    pipe = recorded_pipelines[0]
    assert "canon_listing_type" not in pipe[0]["$match"]
    assert "canon_category" not in pipe[0]["$match"]
    assert "_min_cny_stk" in pipe[2]["$group"]
    assert "$ifNull" in str(pipe[3]["$addFields"]["min_cny"])

    class _CountingOffersColl(_FakeOffersColl):
        def count_documents(self, filt: dict[str, Any]):
            return 1

        def aggregate(self, pipeline: list[dict[str, Any]], **kwargs: Any):
            recorded_pipelines.append(pipeline)
            return [free_offer.model_dump(mode="python")]

    store._offers = _CountingOffersColl()
    go_res = store.query_group_offers(group_field="group_l2", group_key=cached_fields["group_l2"], limit=50)
    assert go_res["total"] == 1 and "canon_listing_type" not in recorded_pipelines[-1][0]["$match"]

    # 验证 merge_product_lines 与 merge_product_names 同时更新 cache 与 offers
    merged_l = store.merge_product_lines({"xai": "grok"})
    assert merged_l >= 1 and len(bulk_cache_ops) >= 1 and len(bulk_offer_ops) >= 2
    merged_p = store.merge_product_names("chatgpt", {"旧名": "新名"})
    assert merged_p >= 1


def test_run_sync_classify_only_and_lock(tmp_path: Path, monkeypatch: Any) -> None:
    """验证 run_sync.run_once_classify 独立锁并发跳过与 --classify-only CLI 调度。"""
    import run_sync
    from core.runtime_io import CrossProcessFileLock

    monkeypatch.setenv("VIRTUAL_SHOP_LOG_DIR", "-")
    monkeypatch.setattr(run_sync, "_CLASSIFY_LOCK_PATH", tmp_path / ".supply_canon.lock")

    fake_store = _InMemoryCanonicalSupplyStore([
        SupplyOffer(
            source_id="cardnav",
            external_id="cn-cli-1",
            title="ChatGPT Plus 官方直充月卡",
            category="ai_subscription",
            price=118.0,
            currency="CNY",
            in_stock=True,
            fetched_at="2026-12-05T00:00:00+00:00",
        )
    ])
    fake_store.close = lambda: None  # type: ignore[attr-defined]
    monkeypatch.setattr(run_sync, "SupplyStore", lambda: fake_store)
    monkeypatch.setattr(
        run_sync,
        "run_canonicalize_pass",
        lambda store, **kwargs: {
            "status": "ok",
            "active_offers_tagged": 1,
            "active_offers_total": 1,
            "coverage_pct": 100.0,
            "groups_l2_count": 1,
            "cache_applied": 0,
            "llm_offers_applied": 1,
        },
    )
    monkeypatch.setattr(sys, "argv", ["run_sync.py", "--classify-only"])
    assert run_sync.main() == 0

    held = CrossProcessFileLock(tmp_path / ".supply_canon.lock", blocking=False)
    with held:
        skipped_res = run_sync.run_once_classify(trigger="lock_test")
    assert skipped_res["skipped"] is True and skipped_res["status"] == "skipped_busy"


def test_stage1_sliding_window_honors_high_workers_and_never_stalls_on_straggler() -> None:
    """验证 Stage 1 放行高并发（>6 路）且滑动窗口绝不因单个慢批阻塞其他快批落库与续发。"""
    import threading

    now = "2026-12-05T00:00:00+00:00"
    offers = [
        SupplyOffer(
            source_id="cardnav",
            external_id=f"sw-{idx:02d}",
            title=f"ChatGPT Plus 并发测试套餐 #{idx:02d}",
            category="ai_subscription",
            price=100.0 + idx,
            currency="CNY",
            in_stock=True,
            fetched_at=now,
        )
        for idx in range(15)
    ]
    store = _InMemoryCanonicalSupplyStore(offers)

    lock = threading.Lock()
    call_seq = 0
    active_cnt = 0
    peak_active = 0
    fast_done_cnt = 0
    window_ready = threading.Event()
    release_straggler = threading.Event()
    all_fast_finished = threading.Event()

    def _s1_caller(batch: list[dict[str, Any]], ctx: dict[str, Any]):
        nonlocal call_seq, active_cnt, peak_active, fast_done_cnt
        with lock:
            call_seq += 1
            my_seq = call_seq
            active_cnt += 1
            if active_cnt > peak_active:
                peak_active = active_cnt
            if active_cnt >= 8:
                window_ready.set()
        try:
            title = batch[0]["title"]
            if my_seq >= 2:
                window_ready.wait(timeout=2.0)
            # 第 1 个并发任务模拟慢节点阻塞，必须等其余 13 个快批全部完成才释放
            if my_seq == 2:
                assert release_straggler.wait(timeout=5.0), "快批未能绕过慢批继续推进导致超时"
            res = [{
                "id": batch[0]["id"],
                "product_line": "chatgpt",
                "clean_desc": title,
            }]
            with lock:
                if my_seq >= 3:
                    fast_done_cnt += 1
                    if fast_done_cnt >= 13:
                        all_fast_finished.set()
                        release_straggler.set()
            return res, {"ok": True, "model_used": "stub-fast"}
        finally:
            with lock:
                active_cnt -= 1

    def _s2_caller(batch: list[dict[str, Any]], ctx: dict[str, Any]):
        return (
            [{"id": it["id"], "product_name": "ChatGPT Plus｜并发测试"} for it in batch],
            {"ok": True, "model_used": "stub-fast"},
        )

    res = run_canonicalize_pass(
        store,
        trigger="test_sliding_window",
        batch_size=1,
        workers=12,
        preset_model_group="medium",
        stage1_caller=_s1_caller,
        stage2_caller=_s2_caller,
    )
    assert res["status"] == "ok" and res["stage1_batches_ok"] == 15
    assert all_fast_finished.is_set()
    assert peak_active > 6  # 验证不再被 6 路硬上限卡死


def test_resume_with_mature_lines_skips_warmup_and_emits_stage_progress_logs() -> None:
    """验证续跑已有成熟产品线时跳过单批热身立即全并发，且全阶段控制台日志里程碑齐全。"""
    import threading
    import time

    now = "2026-12-05T00:00:00+00:00"
    offers = [
        SupplyOffer(
            source_id="cardnav",
            external_id=f"resume-{idx:02d}",
            title=f"{'ChatGPT' if idx < 5 else 'Claude'} 测试商品 #{idx:02d}",
            category="ai_subscription",
            price=80.0 + idx,
            currency="CNY",
            in_stock=True,
            fetched_at=now,
        )
        for idx in range(8)
    ]
    store = _InMemoryCanonicalSupplyStore(offers)
    # 预置 2 条同产品线历史缓存，模拟断点续跑场景（已具备成熟产品线）
    store._cache["seed-chatgpt-1"] = {
        "canon_key": "seed-chatgpt-1",
        "group_l1": "chatgpt",
        "canon_clean_desc": "ChatGPT Plus 官方代充月卡",
        "canon_stage": 1,
        "sample_title": "历史 ChatGPT Plus 月卡",
    }
    store._cache["seed-chatgpt-2"] = {
        "canon_key": "seed-chatgpt-2",
        "group_l1": "chatgpt",
        "canon_clean_desc": "ChatGPT Pro 独享成品号月卡",
        "canon_stage": 1,
        "sample_title": "历史 ChatGPT Pro 独享号",
    }

    lock = threading.Lock()
    active_cnt = 0
    peak_active = 0
    window_ready = threading.Event()

    def _s1_caller(batch: list[dict[str, Any]], ctx: dict[str, Any]):
        nonlocal active_cnt, peak_active
        with lock:
            active_cnt += 1
            if active_cnt > peak_active:
                peak_active = active_cnt
            if active_cnt >= 4:
                window_ready.set()
        try:
            # 所有批次（含第 1 批）共同等待并发窗口就绪，若误走单批热身则第 1 批无法并发汇合
            window_ready.wait(timeout=1.0)
            title = batch[0]["title"]
            if title.endswith("#07"):
                time.sleep(0.55)
            line = "chatgpt" if "ChatGPT" in title else "claude"
            return (
                [{
                    "id": batch[0]["id"],
                    "product_line": line,
                    "clean_desc": title,
                }],
                {"ok": True, "model_used": "stub-resume"},
            )
        finally:
            with lock:
                active_cnt -= 1

    def _s2_caller(batch: list[dict[str, Any]], ctx: dict[str, Any]):
        line = ctx.get("product_line") or "misc"
        rows = []
        for it in batch:
            idx_num = int(str(it.get("title") or "0").rsplit("#", 1)[-1])
            pname = "ChatGPT Plus｜月卡" if (line == "chatgpt" and idx_num % 2 == 0) else (
                "ChatGPT Pro｜月卡" if line == "chatgpt" else "Claude Pro｜月卡"
            )
            rows.append({"id": it["id"], "product_name": pname})
        return rows, {"ok": True, "model_used": "stub-resume"}

    class _ListHandler(logging.Handler):
        def __init__(self) -> None:
            super().__init__(level=logging.INFO)
            self.messages: list[str] = []

        def emit(self, record: logging.LogRecord) -> None:
            self.messages.append(record.getMessage())

    classify_logger = logging.getLogger("virtual_shop.supply.classify")
    mem_handler = _ListHandler()
    classify_logger.addHandler(mem_handler)
    try:
        res = run_canonicalize_pass(
            store,
            trigger="test_resume_logs",
            batch_size=1,
            workers=6,
            preset_model_group="medium",
            stage1_caller=_s1_caller,
            stage2_caller=_s2_caller,
            line_consolidator_caller=lambda summary: ({}, {"ok": True, "model_used": "stub-resume"}),
            product_consolidator_caller=lambda line, cnts: ({}, {"ok": True, "model_used": "stub-resume"}),
        )
    finally:
        classify_logger.removeHandler(mem_handler)

    assert res["status"] == "ok" and res["stage1_batches_ok"] == 8
    assert peak_active >= 4  # 证明续跑未阻塞在第 1 批，直接多路齐发

    joined = "\n".join(mem_handler.messages)
    assert "阶段1热身" not in joined
    for marker in (
        "启动 |",
        "阶段1并发启动 |",
        "阶段1进度 |",
        "速度=",
        "阶段2A启动 |",
        "阶段2A完成 |",
        "阶段2B启动 |",
        "阶段2B进度 |",
        "阶段3启动 |",
        "阶段3完成 |",
        "完成 |",
    ):
        assert marker in joined, f"缺少日志里程碑: {marker}\n实际日志:\n{joined}"


def test_entropy_hints_short_snippet_chunking_and_smart_incremental_skip() -> None:
    """全面验证新机制：
    1) 全库单类目源（信息熵=0）不传 category_hints，全库多类目源即使增量只含 1 条未标仍附带 category_hints；
    2) 仅 <16 字短标题附带 short_title_snippet，长标题与冗余摘要不附带；
    3) Stage 2A (>180 线) 与 Stage 3 (>150 名) 分片全覆盖尾部扫尾不漏长尾；
    4) 增量更新命中已有产品线与已有标准商品名时，智能跳过 Stage 2A 与 Stage 3；仅当真正诞生新标准商品名时只终审该产品线。
    """
    now = "2026-12-05T00:00:00+00:00"
    offers = [
        # single_src 全库只有唯一 raw_category="Digital Goods" -> 信息熵=0 -> 不附带 category_hints
        SupplyOffer(source_id="single_src", external_id="s1", title="Plus 20$ 月卡代充全网通用", raw_category="Digital Goods", summary="超长介绍不需要拼进短摘要", price=120.0, currency="CNY", in_stock=True, fetched_at=now),
        # multi_src 全库存在 2 个 raw_category（其中第 1 条已标 canon_stage=2）-> 增量只扫第 2 条仍必须识别为多类目源并传入 category_hints
        SupplyOffer(source_id="multi_src", external_id="m_old", title="Claude Pro 已标商品占位条目", raw_category="Claude", canon_stage=2, group_l1="claude", group_l2="claude::done", group_label="Claude Pro｜代充｜1个月", price=140.0, currency="CNY", in_stock=True, fetched_at=now),
        SupplyOffer(source_id="multi_src", external_id="m_new", title="环球巴士 - 爆米花", raw_category="ChatGPT", summary="OpenAI GPT Plus 合租拼车 1个月", price=35.0, currency="CNY", in_stock=True, fetched_at=now),
    ]
    store = _InMemoryCanonicalSupplyStore(offers)
    # 预置成熟 chatgpt / claude 缓存，避免增量同步触发无关热身或误当新产品线
    for idx in range(2):
        ck_c = f"seed-cg-{idx}"
        store._cache[ck_c] = {"canon_key": ck_c, "group_l1": "chatgpt", "canon_stage": 2, "group_label": "ChatGPT Plus｜代充｜1个月"}
        ck_l = f"seed-cl-{idx}"
        store._cache[ck_l] = {"canon_key": ck_l, "group_l1": "claude", "canon_stage": 2, "group_label": "Claude Pro｜代充｜1个月"}

    observed_payloads: dict[str, dict[str, Any]] = {}
    s2a_count = 0
    s3_count = 0

    def _s1(batch: list[dict[str, Any]], ctx: dict[str, Any]):
        rows = []
        for it in batch:
            observed_payloads[it["title"]] = dict(it)
            rows.append({"id": it["id"], "product_line": "chatgpt", "clean_desc": "ChatGPT Plus 月卡"})
        return rows, {"ok": True, "model_used": "stub"}

    def _s2a(summary: dict[str, list[str]]):
        nonlocal s2a_count
        s2a_count += 1
        return {}, {"ok": True, "model_used": "stub"}

    def _s2b(batch: list[dict[str, Any]], ctx: dict[str, Any]):
        # 两件全部映射到已存在的 "ChatGPT Plus｜代充｜1个月"
        return (
            [{"id": it["id"], "product_name": "ChatGPT Plus｜代充｜1个月"} for it in batch],
            {"ok": True, "model_used": "stub"},
        )

    def _s3(pl: str, cnts: dict[str, int]):
        nonlocal s3_count
        s3_count += 1
        return {}, {"ok": True, "model_used": "stub"}

    res = run_canonicalize_pass(
        store,
        trigger="test_incremental_smart",
        batch_size=10,
        workers=1,
        stage1_caller=_s1,
        line_consolidator_caller=_s2a,
        stage2_caller=_s2b,
        product_consolidator_caller=_s3,
    )
    assert res["status"] == "ok"
    assert "category_hints" not in observed_payloads["Plus 20$ 月卡代充全网通用"]
    assert "short_title_snippet" not in observed_payloads["Plus 20$ 月卡代充全网通用"]
    assert observed_payloads["环球巴士 - 爆米花"]["category_hints"] == ["ChatGPT"]
    assert observed_payloads["环球巴士 - 爆米花"]["short_title_snippet"] == "OpenAI GPT Plus 合租拼车 1个月"
    # 全部归入已有产品线与已有商品名 -> Stage 2A 与 Stage 3 均智能跳过
    assert s2a_count == 0
    assert s3_count == 0

    # 再投入 1 条确实创造新商品名的新品 -> 仅触发 Stage 3（不触发 Stage 2A），且只终审 chatgpt 一条线
    store._docs[("multi_src", "m_new2")] = SupplyOffer(
        source_id="multi_src",
        external_id="m_new2",
        title="ChatGPT Pro 200刀独享号 1个月",
        raw_category="ChatGPT",
        price=1400.0,
        currency="CNY",
        in_stock=True,
        fetched_at=now,
    ).model_dump(mode="python")
    s3_lines_audited: list[str] = []

    def _s2b_new(batch: list[dict[str, Any]], ctx: dict[str, Any]):
        return (
            [{"id": it["id"], "product_name": "ChatGPT Pro｜成品号｜1个月"} for it in batch],
            {"ok": True, "model_used": "stub"},
        )

    def _s3_track(pl: str, cnts: dict[str, int]):
        s3_lines_audited.append(pl)
        return {}, {"ok": True, "model_used": "stub"}

    res2 = run_canonicalize_pass(
        store,
        trigger="test_incremental_new_product",
        batch_size=10,
        workers=1,
        stage1_caller=_s1,
        line_consolidator_caller=_s2a,
        stage2_caller=_s2b_new,
        product_consolidator_caller=_s3_track,
    )
    assert res2["status"] == "ok"
    assert s2a_count == 0
    assert s3_lines_audited == ["chatgpt"]

    # 验证 Stage 2A (>180 线) 与 Stage 3 (>150 名) 分片全覆盖尾部扫尾
    big_lines = {f"line_{i:03d}": [f"sample {i}"] for i in range(250)}
    big_lines["openai_codex_tail"] = ["Codex CLI 订阅"]
    big_lines["line_000"] = ["ChatGPT 主线"]
    s2a_chunk_sizes: list[int] = []

    def _chunked_2a(payload: dict[str, list[str]]):
        s2a_chunk_sizes.append(len(payload))
        out: dict[str, str] = {}
        if "line_001" in payload:
            out["line_001"] = "line_000"  # 骨干归并
        if "openai_codex_tail" in payload:
            out["openai_codex_tail"] = "line_000"  # 尾部第 >250 号成功映射回骨干
        return out, {"ok": True, "model_used": "stub-2a"}

    m2a, meta2a = consolidate_product_lines(big_lines, llm_caller=_chunked_2a)
    assert meta2a["ok"] is True
    assert len(s2a_chunk_sizes) >= 2 and max(s2a_chunk_sizes) <= 180
    assert m2a["line_001"] == "line_000"
    assert m2a["openai_codex_tail"] == "line_000"

    big_names = {f"标准品_{i:03d}": 300 - i for i in range(220)}
    big_names["ChatGPT Plus｜30天代充"] = 1
    s3_chunk_sizes: list[int] = []

    def _chunked_3(pl: str, cnts: dict[str, int]):
        s3_chunk_sizes.append(len(cnts))
        out: dict[str, str] = {}
        if "标准品_001" in cnts:
            out["标准品_001"] = "标准品_000"
        if "ChatGPT Plus｜30天代充" in cnts:
            out["ChatGPT Plus｜30天代充"] = "标准品_000"
        return out, {"ok": True, "model_used": "stub-3"}

    m3, meta3 = consolidate_line_products("chatgpt", big_names, llm_caller=_chunked_3)
    assert meta3["ok"] is True
    assert len(s3_chunk_sizes) >= 2 and max(s3_chunk_sizes) <= 150
    assert m3["标准品_001"] == "标准品_000"
    assert m3["ChatGPT Plus｜30天代充"] == "标准品_000"


def test_iterative_consolidation_parallel_s2b_and_stage_gates(monkeypatch: Any, caplog: Any) -> None:
    """全面验证：
    1) 不动点多轮迭代：大小方向自动纠偏、跨骨干变动保留、偶数轮字母相邻尾部相遇、达上限预警、单批失败原子中止；
    2) Stage 2B 同一大产品线首批预热后全并发推进；
    3) 统一阶段验收门禁（S1 >20% 阻断 S2A/S2B/S3；S2A 失败阻断 S2B/S3；S2B >20% 阻断 S3；S3 失败结转下轮自动补审）；
    4) 批量 id 去重校验防重复编号绕过。
    """
    import threading
    import time
    import supply.canonicalizer as canon_mod

    # A. 多轮迭代：自动纠偏方向（chatgpt=2000 vs codex=50）、保留骨干跨批合并、分片均 <= 180、第2轮字母分组遇合尾部对
    lines_210 = {f"z_line_{i:03d}": {"count": 200 - (i % 100), "samples": [f"desc {i}"]} for i in range(206)}
    lines_210["chatgpt"] = {"count": 2000, "samples": ["ChatGPT Plus"]}
    lines_210["codex"] = {"count": 50, "samples": ["Codex CLI"]}
    lines_210["icloud_plus"] = {"count": 11, "samples": ["iCloud+"]}
    lines_210["icloud"] = {"count": 1, "samples": ["iCloud"]}
    seen_payload_sizes: list[int] = []
    call_idx = 0

    def _iter_2a(payload: dict[str, Any]):
        nonlocal call_idx
        call_idx += 1
        seen_payload_sizes.append(len(payload))
        out: dict[str, str] = {}
        # 第1轮第1片故意只返骨干内 1 条无关小合并；第2片返 codex->chatgpt（双方均骨干）+ icloud_plus->icloud（方向写反！）
        if call_idx == 1 and "z_line_000" in payload and "z_line_001" in payload:
            out["z_line_001"] = "z_line_000"
        elif call_idx == 2:
            if "codex" in payload and "chatgpt" in payload:
                out["codex"] = "chatgpt"
            if "icloud_plus" in payload and "icloud" in payload:
                out["icloud_plus"] = "icloud"  # 大写指向小，应被自动翻转为 icloud -> icloud_plus！
        return out, {"ok": True, "model_used": "stub-iter"}

    res_map, res_meta = consolidate_product_lines(lines_210, llm_caller=_iter_2a)
    assert res_meta["ok"] is True
    assert max(seen_payload_sizes) <= 180
    assert res_meta["rounds"] >= 2
    assert res_meta["converged"] is True
    assert res_map["codex"] == "chatgpt"  # 骨干级合并再不被尾片规矩扔掉！
    assert res_map["icloud"] == "icloud_plus"  # 方向按数量纠偏为小并大！
    assert "icloud_plus" not in res_map

    # A2. 超过最大轮次(3)仍未收敛 -> 记录 CONVERGENCE_WARN
    unstable_names = {f"商品_{i:02d}": 100 - i for i in range(60)}
    round_counter = 0

    def _never_converge(pl: str, cnts: dict[str, int]):
        nonlocal round_counter
        round_counter += 1
        keys = sorted(cnts.keys())
        # 每次故意合并前 6 个成第 0 个（> max(2, 2%)=2，永不触发收敛停机）
        return {k: keys[0] for k in keys[1:7]}, {"ok": True, "model_used": "stub"}

    with caplog.at_level(logging.WARNING, logger="virtual_shop.supply.canonicalizer"):
        m_unconv, meta_unconv = consolidate_line_products("chatgpt", unstable_names, llm_caller=_never_converge)
    assert meta_unconv["ok"] is True and meta_unconv["rounds"] == 3 and meta_unconv["converged"] is False
    assert "CONVERGENCE_WARN" in caplog.text

    # A3. 分片中任一片失败 -> 整体 fail-closed ok=False
    chunk_num = 0

    def _fail_chunk2(pl: str, cnts: dict[str, int]):
        nonlocal chunk_num
        chunk_num += 1
        if chunk_num == 2:
            return None, {"ok": False, "error": "timeout"}
        return {}, {"ok": True, "model_used": "stub"}

    big_180 = {f"item_{i:03d}": 200 - i for i in range(180)}
    m_fail, meta_fail = consolidate_line_products("chatgpt", big_180, llm_caller=_fail_chunk2)
    assert m_fail == {} and meta_fail["ok"] is False

    # B. 单一大产品线 Stage 2B 首批预热后全并发（不再单路串行卡死）
    now = "2026-12-05T00:00:00+00:00"
    big_single_offers = [
        SupplyOffer(source_id="cardnav", external_id=f"p2b-{i:02d}", title=f"ChatGPT Plus 并行商品 #{i:02d}", category="ai_subscription", price=100.0 + i, currency="CNY", in_stock=True, fetched_at=now)
        for i in range(12)
    ]
    store_par = _InMemoryCanonicalSupplyStore(big_single_offers)
    s2_lock = threading.Lock()
    s2_active = 0
    s2_peak = 0
    s2_wave_ready = threading.Event()
    s2_seen_batches = 0

    def _par_s2(batch: list[dict[str, Any]], ctx: dict[str, Any]):
        nonlocal s2_active, s2_peak, s2_seen_batches
        with s2_lock:
            s2_seen_batches += 1
            seq = s2_seen_batches
            s2_active += 1
            if s2_active > s2_peak:
                s2_peak = s2_active
            if s2_active >= 4:
                s2_wave_ready.set()
        try:
            # 首批 (seq==1) 立即完成以产生核心商品名；第2..12批共同等待并发汇聚
            if seq >= 2:
                s2_wave_ready.wait(timeout=1.5)
            return (
                [{"id": it["id"], "product_name": "ChatGPT Plus｜并行产品名"} for it in batch],
                {"ok": True, "model_used": "stub"},
            )
        finally:
            with s2_lock:
                s2_active -= 1

    res_par = run_canonicalize_pass(
        store_par,
        trigger="test_parallel_s2b",
        batch_size=1,
        workers=6,
        stage1_caller=lambda b, c: ([{"id": it["id"], "product_line": "chatgpt", "clean_desc": it["title"]} for it in b], {"ok": True, "model_used": "stub"}),
        line_consolidator_caller=lambda s: ({}, {"ok": True, "model_used": "stub"}),
        stage2_caller=_par_s2,
        product_consolidator_caller=lambda pl, cnt: ({}, {"ok": True, "model_used": "stub"}),
    )
    assert res_par["status"] == "ok" and res_par["stage2_batches_ok"] == 12
    assert s2_peak >= 4

    # C. 统一阶段验收门禁：
    # C1) S1 失败率 > 20% 阻断 S2A/S2B/S3
    gate_offers = [
        SupplyOffer(source_id="cardnav", external_id=f"g-{i}", title=f"ChatGPT Gate Test #{i}", category="ai_subscription", price=10.0, currency="CNY", in_stock=True, fetched_at=now)
        for i in range(4)
    ]
    store_g1 = _InMemoryCanonicalSupplyStore(gate_offers)
    for k in range(2):
        store_g1._cache[f"s-{k}"] = {"canon_key": f"s-{k}", "group_l1": "chatgpt", "canon_stage": 2, "group_label": "ChatGPT Plus｜代充｜1个月"}
    s1_call_n = 0
    s2b_called = False

    def _s1_half_fail(b, c):
        nonlocal s1_call_n
        s1_call_n += 1
        if s1_call_n <= 2:  # 2/4 = 50% 失败 > 20%
            return None, {"ok": False, "error": "rate limit"}
        return [{"id": it["id"], "product_line": "chatgpt", "clean_desc": it["title"]} for it in b], {"ok": True, "model_used": "stub"}

    def _s2b_should_not_run(b, c):
        nonlocal s2b_called
        s2b_called = True
        return [], {"ok": True}

    res_g1 = run_canonicalize_pass(store_g1, trigger="test_gate_s1", batch_size=1, workers=1, stage1_caller=_s1_half_fail, stage2_caller=_s2b_should_not_run)
    assert res_g1["status"] == "partial" and s2b_called is False and res_g1["stage2_batches_total"] == 0

    # C2) Stage 2A 失败 -> 诚实阻断 S2B/S3，且 status != "ok"
    store_g2a = _InMemoryCanonicalSupplyStore(gate_offers[:2])
    res_g2a = run_canonicalize_pass(
        store_g2a,
        trigger="test_gate_s2a",
        batch_size=2,
        workers=1,
        stage1_caller=lambda b, c: ([{"id": it["id"], "product_line": "chatgpt" if it["id"] == "0" else "claude", "clean_desc": it["title"]} for it in b], {"ok": True, "model_used": "stub"}),
        line_consolidator_caller=lambda s: (None, {"ok": False, "error": "S2A network fail"}),
        stage2_caller=_s2b_should_not_run,
    )
    assert res_g2a["status"] == "partial" and res_g2a["stage2a_failed"] == 1 and s2b_called is False

    # C3) Stage 3 失败 -> 诚实标 partial 并结转到下一轮自动补审
    store_s3 = _InMemoryCanonicalSupplyStore([
        SupplyOffer(source_id="cardnav", external_id="s3-a", title="ChatGPT Plus Alpha", category="ai_subscription", price=10.0, currency="CNY", in_stock=True, fetched_at=now),
        SupplyOffer(source_id="cardnav", external_id="s3-b", title="ChatGPT Plus Beta", category="ai_subscription", price=10.0, currency="CNY", in_stock=True, fetched_at=now),
    ])
    res_s3_fail = run_canonicalize_pass(
        store_s3,
        trigger="test_s3_fail",
        batch_size=5,
        workers=1,
        stage1_caller=lambda b, c: ([{"id": it["id"], "product_line": "chatgpt", "clean_desc": it["title"]} for it in b], {"ok": True, "model_used": "stub"}),
        line_consolidator_caller=lambda s: ({}, {"ok": True, "model_used": "stub"}),
        stage2_caller=lambda b, c: ([{"id": it["id"], "product_name": f"ChatGPT Plus｜{it['title']}"} for it in b], {"ok": True, "model_used": "stub"}),
        product_consolidator_caller=lambda pl, cnt: (None, {"ok": False, "error": "S3 timeout"}),
    )
    assert res_s3_fail["status"] == "partial"
    assert res_s3_fail["stage3_batches_failed"] == 1
    assert res_s3_fail["stage3_failed_lines"] == ["chatgpt"]

    # 下一轮无任何新入库标题 -> 自动接续重审 chatgpt 并恢复 status="ok"
    retried_s3_lines: list[str] = []

    def _s3_recover(pl: str, cnt: dict[str, int]):
        retried_s3_lines.append(pl)
        return {"ChatGPT Plus｜ChatGPT Plus Beta": "ChatGPT Plus｜ChatGPT Plus Alpha"}, {"ok": True, "model_used": "stub"}

    res_s3_ok = run_canonicalize_pass(
        store_s3,
        trigger="test_s3_carryover",
        batch_size=5,
        workers=1,
        product_consolidator_caller=_s3_recover,
    )
    assert retried_s3_lines == ["chatgpt"]
    assert res_s3_ok["status"] == "ok" and res_s3_ok["stage3_failed_lines"] == [] and res_s3_ok["products_merged_count"] == 1

    # D. 批量重复 id 校验拦截（返回 5 个 id="0" 不能绕过 80% 覆盖门槛）
    dup_captured_err: list[str] = []

    def _fake_dup_llm(**kwargs: Any):
        validator = kwargs["validator"]
        err = validator([{"id": "0", "product_line": "chatgpt", "clean_desc": "x"} for _ in range(5)])
        dup_captured_err.append(str(err or ""))
        return None, {"ok": False, "error": str(err or "")}

    monkeypatch.setattr(canon_mod, "call_llm_json", _fake_dup_llm)
    s1_dup_map, s1_dup_meta = classify_stage1_batch(
        [{"canon_key": f"k{i}", "title": f"ChatGPT Plus Item {i}"} for i in range(5)]
    )
    assert not s1_dup_meta["ok"] and "1/5" in dup_captured_err[0]
