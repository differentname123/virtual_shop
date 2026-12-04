# -*- coding: utf-8 -*-
"""两阶段动态词表语义清洗、去重缓存、并发/定时调度与工作台分组比价全链路离线测试。"""
from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any, Mapping, Optional

from fastapi.testclient import TestClient

from core.ai.llm_gateway import render_prompt_template
from supply.canonicalizer import (
    SEED_CATEGORIES,
    SEED_DELIVERY_FORMS,
    build_group_l1_key,
    build_group_l2_key,
    build_stage1_fields,
    build_stage2_fields,
    classify_stage1_batch,
    classify_stage2_batch,
    compute_canon_key,
    run_canonicalize_pass,
)
from supply.schema import SupplyOffer
from workbench.app import create_workbench_app


class _InMemoryCanonicalSupplyStore:
    """严格还原 MongoDB 两阶段缓存、动态词表聚合与分组查询行为的离线内存 SupplyStore。"""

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

    def get_stage1_taxonomy(self, *, brand_limit: int = 150) -> dict[str, list[str]]:
        cats: list[str] = []
        brands: list[str] = []
        forms: list[str] = []
        for entry in self._cache.values():
            c = str(entry.get("canon_category") or "").strip()
            b = str(entry.get("canon_brand") or "").strip()
            f = str(entry.get("canon_delivery_form") or "").strip()
            if c and c not in ("unknown", "excluded") and c not in cats:
                cats.append(c)
            if b and b != "unknown" and b not in brands:
                brands.append(b)
            if f and f != "unknown" and f not in forms:
                forms.append(f)
        return {"categories": cats[:60], "brands": brands[:brand_limit], "delivery_forms": forms[:40]}

    def get_stage2_bucket_products(self, group_l1: str, *, limit: int = 150) -> list[str]:
        prods: list[str] = []
        for entry in self._cache.values():
            if (
                entry.get("group_l1") == group_l1
                and int(entry.get("canon_stage") or 0) == 2
                and entry.get("canon_listing_type") == "groupable"
            ):
                lbl = str(entry.get("group_label") or "").strip()
                if lbl and lbl not in prods:
                    prods.append(lbl)
        return prods[:limit]

    def list_canonical_filter_options(self) -> dict[str, list[str]]:
        cats: list[str] = []
        forms: list[str] = []
        for d in self._docs.values():
            if not d.get("active", True):
                continue
            c = str(d.get("canon_category") or "").strip()
            f = str(d.get("canon_delivery_form") or "").strip()
            if c and c not in cats:
                cats.append(c)
            if f and f not in forms:
                forms.append(f)
        return {"categories": cats, "delivery_forms": forms}

    def save_classify_run_summary(self, summary: Mapping[str, Any]) -> None:
        self._classify_runs.insert(0, dict(summary))

    def list_recent_classify_runs(self, *, limit: int = 20) -> list[dict[str, Any]]:
        return self._classify_runs[:limit]

    def get_canonical_stats(self) -> dict[str, Any]:
        active = [d for d in self._docs.values() if d.get("active", True)]
        tagged = [d for d in active if int(d.get("canon_stage") or 0) == 2]
        s1_only = [d for d in active if int(d.get("canon_stage") or 0) == 1]
        l1 = {d["group_l1"] for d in tagged if d.get("canon_listing_type") == "groupable" and d.get("group_l1")}
        l2 = {d["group_l2"] for d in tagged if d.get("canon_listing_type") == "groupable" and d.get("group_l2")}
        return {
            "total_active": len(active),
            "active_tagged": len(tagged),
            "stage1_only": len(s1_only),
            "pending_count": max(0, len(active) - len(tagged)),
            "coverage_pct": round(len(tagged) * 100.0 / len(active), 1) if active else 100.0,
            "groups_l1_count": len(l1),
            "groups_l2_count": len(l2),
            "by_category": [],
            "by_listing_type": [],
        }

    def query_offers(self, **kwargs: Any) -> dict[str, Any]:
        g2 = (kwargs.get("group_l2") or "").strip()
        g1 = (kwargs.get("group_l1") or "").strip()
        q = (kwargs.get("q") or "").strip().lower()
        items = []
        for d in self._docs.values():
            if not d.get("active", True):
                continue
            if g2 and d.get("group_l2") != g2:
                continue
            if g1 and d.get("group_l1") != g1:
                continue
            if q and q not in (d.get("title") or "").lower() and q not in (d.get("group_label") or "").lower():
                continue
            items.append(SupplyOffer.model_validate(d))
        return {"items": items, "total": len(items), "page": 1, "page_size": 30, "total_pages": 1}

    def query_offer_groups(self, **kwargs: Any) -> dict[str, Any]:
        level = "l1" if kwargs.get("level") == "l1" else "l2"
        gfield = "group_l1" if level == "l1" else "group_l2"
        buckets: dict[str, list[dict[str, Any]]] = {}
        for d in self._docs.values():
            if not d.get("active", True) or d.get("canon_listing_type") != "groupable":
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
            groups.append({
                "group_key": gk,
                "group_field": gfield,
                "group_l1": first.get("group_l1", ""),
                "group_label": first.get("group_label", "") or first.get("group_l1", gk),
                "category": first.get("canon_category", "unknown"),
                "brand": first.get("canon_brand", ""),
                "delivery_form": first.get("canon_delivery_form", "unknown"),
                "tags": list(first.get("canon_tags") or []),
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
            if d.get("active", True)
            and d.get("canon_listing_type") == "groupable"
            and d.get(group_field) == group_key
            and (not in_stock_only or d.get("in_stock") is True)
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


def test_prompts_and_pure_title_canon_key() -> None:
    """验证两阶段纯抽象提示词渲染，以及 canon_key 100% 仅依赖纯净 title。"""
    s1_txt, s1_meta = render_prompt_template(
        "offer_stage1_tag.md",
        {
            "EXISTING_CATEGORIES_JSON": '["subscription","account"]',
            "EXISTING_BRANDS_JSON": '["chatgpt"]',
            "EXISTING_DELIVERY_FORMS_JSON": '["recharge","private_account"]',
            "ITEMS_JSON": '[{"id":"0","title":"GPT Plus 月卡"}]',
        },
    )
    assert s1_meta["prompt_file"] == "offer_stage1_tag.md"
    assert "{{ITEMS_JSON}}" not in s1_txt
    assert '"GPT Plus 月卡"' in s1_txt

    s2_txt, s2_meta = render_prompt_template(
        "offer_stage2_group.md",
        {
            "BUCKET_LABEL": "subscription::chatgpt::recharge",
            "EXISTING_PRODUCTS_JSON": '["ChatGPT Plus 官方代充｜1个月"]',
            "ITEMS_JSON": '[{"id":"0","title":"GPT Plus 官方直充 30天"}]',
        },
    )
    assert s2_meta["prompt_file"] == "offer_stage2_group.md"
    assert "subscription::chatgpt::recharge" in s2_txt
    assert "{{EXISTING_PRODUCTS_JSON}}" not in s2_txt

    # 同一标题在不同源、不同 raw_category、不同价格/摘要下必须得到完全相同的 canon_key
    o_a = SupplyOffer(
        source_id="cardnav",
        external_id="a1",
        title="  ChatGPT   Plus 官方直充【1个月】 ",
        category="ai_subscription",
        price=120.0,
        currency="CNY",
        summary="渠道A 促销",
        in_stock=True,
        fetched_at="2026-12-04T00:00:00+00:00",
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
        fetched_at="2026-12-04T00:00:00+00:00",
    )
    assert compute_canon_key(o_a) == compute_canon_key(o_b)


def test_stage1_and_stage2_field_builders_and_fail_closed() -> None:
    """验证 Stage 1 粗分准入 + Fail-Closed 降级，以及 Stage 2 精确建组与二次否决。"""
    s1_ok = build_stage1_fields(
        {
            "eligibility": "groupable",
            "category": "subscription",
            "brand": "ChatGPT",
            "delivery_form": "recharge",
            "tags": ["月卡", "官方直充", "月卡"],
        },
        canon_key="ck1",
        updated_at="2026-12-04T00:00:00+00:00",
    )
    assert s1_ok["canon_stage"] == 1
    assert s1_ok["canon_listing_type"] == "groupable"
    assert s1_ok["group_l1"] == "subscription::chatgpt::recharge"
    assert s1_ok["canon_tags"] == ["月卡", "官方直充"]

    # Fail-Closed：groupable 但缺 brand -> 直接降级为 standalone 并置 canon_stage=2，绝不凑空白粗组
    s1_missing_brand = build_stage1_fields(
        {"eligibility": "groupable", "category": "subscription", "brand": "", "delivery_form": "recharge"},
        canon_key="ck2",
    )
    assert s1_missing_brand["canon_listing_type"] == "standalone"
    assert s1_missing_brand["canon_stage"] == 2
    assert s1_missing_brand["group_l1"] == ""

    # excluded 直接止步于 Stage 1（canon_stage=2），不进入 Stage 2
    s1_excl = build_stage1_fields(
        {"eligibility": "excluded", "category": "sms_verify", "brand": "5sim", "delivery_form": "service"},
        canon_key="ck3",
    )
    assert s1_excl["canon_listing_type"] == "excluded"
    assert s1_excl["canon_stage"] == 2
    assert s1_excl["group_l1"] == ""

    # Stage 2 确认同品
    s2_ok = build_stage2_fields(
        s1_ok,
        {"groupable": True, "product_name": "ChatGPT Plus 官方代充｜1个月", "extra_tags": ["⚠️需提供账号密码"]},
        updated_at="2026-12-04T00:01:00+00:00",
    )
    assert s2_ok["canon_stage"] == 2
    assert s2_ok["canon_listing_type"] == "groupable"
    assert s2_ok["group_label"] == "ChatGPT Plus 官方代充｜1个月"
    assert s2_ok["group_l2"] == build_group_l2_key("subscription::chatgpt::recharge", "ChatGPT Plus 官方代充｜1个月")
    assert "⚠️需提供账号密码" in s2_ok["canon_tags"]

    # Stage 2 二次否决：例如“补差价/定金/合集”退回 standalone 并清空粗细组键
    s2_veto = build_stage2_fields(
        s1_ok,
        {"groupable": False, "product_name": "补差价专用", "extra_tags": ["⚠️非完整商品"]},
    )
    assert s2_veto["canon_stage"] == 2
    assert s2_veto["canon_listing_type"] == "standalone"
    assert s2_veto["group_l1"] == ""
    assert s2_veto["group_l2"] == ""
    assert "⚠️非完整商品" in s2_veto["canon_tags"]


def test_two_stage_dynamic_vocab_cache_veto_and_workbench() -> None:
    """端到端验证：
    1) Stage 1 波次 1 扩充新词表并自动带入后续波次（含 category/brand/delivery_form）；
    2) Stage 2 同桶串行推进，动态传承 existing_products 且严防偷懒合并（半价资格号独立，补差价否决）；
    3) 持久化缓存复用：Stage 2 已完成项 0 AI；仅 Stage 1 完成项续跑 Stage 2；
    4) 缺失 API 密钥 fatal 中止；
    5) Workbench /groups、/?group_l2=...、/api/group-offers、/stats 全链路可用。
    """
    now = "2026-12-04T00:00:00+00:00"
    offers = [
        SupplyOffer(
            source_id="goingbus",
            external_id="g1",
            title="ChatGPT Plus 官方代充 1个月",
            category="ai_subscription",
            price=135.0,
            currency="CNY",
            in_stock=True,
            fetched_at=now,
        ),
        SupplyOffer(
            source_id="cardnav",
            external_id="c1",
            title="GPT Plus 直充月卡（1个月官方订阅）",
            category="ai_subscription",
            price=110.0,
            currency="CNY",
            in_stock=True,
            fetched_at=now,
        ),
        SupplyOffer(
            source_id="qifeng_ai",
            external_id="q1",
            title="ChatGPT Plus 半价优惠链接代充 1个月（仅限首月半价资格号）",
            category="ai_subscription",
            price=68.0,
            currency="CNY",
            in_stock=True,
            fetched_at=now,
        ),
        SupplyOffer(
            source_id="zhanghaoya",
            external_id="z1",
            title="ChatGPT 补差价专用链接 10元",
            category="other",
            price=10.0,
            currency="CNY",
            in_stock=True,
            fetched_at=now,
        ),
        SupplyOffer(
            source_id="accsmarket",
            external_id="x1",
            title="手机短信接码 API 一次性验证码",
            category="sms_verify",
            price=1.0,
            currency="CNY",
            in_stock=True,
            fetched_at=now,
        ),
    ]
    store = _InMemoryCanonicalSupplyStore(offers)

    # 预先放入一条“仅完成 Stage 1”的缓存副本（使用独立粗组），验证断点续跑只跑 Stage 2 不重跑 Stage 1 且自动加载 DB 词表
    partial_offer = SupplyOffer(
        source_id="openprice",
        external_id="o-partial",
        title="Claude Pro 官网直充 30天",
        category="other",
        price=150.0,
        currency="CNY",
        in_stock=True,
        fetched_at=now,
    )
    store._docs[("openprice", "o-partial")] = partial_offer.model_dump(mode="python")
    partial_ck = compute_canon_key(partial_offer)
    store._cache[partial_ck] = {
        **build_stage1_fields(
            {
                "eligibility": "groupable",
                "category": "db_loaded_cat",
                "brand": "anthropic_claude",
                "delivery_form": "private_account",
                "tags": ["月卡"],
            },
            canon_key=partial_ck,
            updated_at=now,
        ),
        "sample_title": partial_offer.title,
    }

    s1_contexts: list[dict[str, Any]] = []
    s2_contexts: list[dict[str, Any]] = []

    def _stub_stage1(batch: list[dict[str, Any]], ctx: dict[str, Any]):
        s1_contexts.append(dict(ctx))
        rows = []
        for it in batch:
            t = it["title"]
            # 验证绝未泄露价格、源站或 raw_category 给模型
            assert set(it.keys()) == {"id", "title"}
            if "接码" in t:
                rows.append({
                    "id": it["id"],
                    "eligibility": "excluded",
                    "category": "sms_verify",
                    "brand": "generic",
                    "delivery_form": "service",
                    "tags": ["⚠️接码服务"],
                })
            else:
                rows.append({
                    "id": it["id"],
                    "eligibility": "groupable",
                    "category": "ai_member",
                    "brand": "openai_chatgpt",
                    "delivery_form": "recharge",
                    "tags": ["官方代充"],
                })
        return rows, {"ok": True, "model_used": "group-low-s1"}

    def _stub_stage2(batch: list[dict[str, Any]], ctx: dict[str, Any]):
        s2_contexts.append(dict(ctx))
        rows = []
        for it in batch:
            t = it["title"]
            assert set(it.keys()) == {"id", "title"}
            if "Claude" in t:
                rows.append({
                    "id": it["id"],
                    "groupable": True,
                    "product_name": "Claude Pro 独享账号｜1个月",
                    "extra_tags": [],
                })
            elif "补差价" in t:
                rows.append({"id": it["id"], "groupable": False, "product_name": "", "extra_tags": ["⚠️补差价链接"]})
            elif "半价" in t:
                rows.append({
                    "id": it["id"],
                    "groupable": True,
                    "product_name": "ChatGPT Plus 官方代充｜1个月（半价资格专用）",
                    "extra_tags": ["⚠️仅限半价资格号"],
                })
            else:
                rows.append({
                    "id": it["id"],
                    "groupable": True,
                    "product_name": "ChatGPT Plus 官方代充｜1个月",
                    "extra_tags": [],
                })
        return rows, {"ok": True, "model_used": "group-low-s2"}

    res1 = run_canonicalize_pass(
        store,
        trigger="test_two_stage",
        batch_size=2,
        workers=2,
        preset_model_group="low",
        stage1_caller=_stub_stage1,
        stage2_caller=_stub_stage2,
    )
    assert res1["status"] == "ok"
    assert res1["stage1_batches_ok"] == 3  # 5 unmatched unique titles / batch_size=2
    # DB 已有词表预注入第 1 波；第 1 波新发现的 ai_member + openai_chatgpt 自动传入第 2 波
    assert "db_loaded_cat" in s1_contexts[0]["categories"]
    assert "anthropic_claude" in s1_contexts[0]["brands"]
    assert "ai_member" not in s1_contexts[0]["categories"]
    assert "ai_member" in s1_contexts[1]["categories"]
    assert "openai_chatgpt" in s1_contexts[1]["brands"]

    # Stage 2：ChatGPT 粗组（4条分2批串行）+ Claude 粗组（1条断点续跑）= 3 批
    assert res1["stage2_batches_ok"] == 3
    chatgpt_s2_ctx = [c for c in s2_contexts if c["bucket_label"] == "ai_member::openai_chatgpt::recharge"]
    assert len(chatgpt_s2_ctx) == 2
    assert chatgpt_s2_ctx[0]["existing_products"] == []
    assert len(chatgpt_s2_ctx[1]["existing_products"]) >= 1

    # Verify strict grouping & veto outcomes:
    # - 2 normal ChatGPT Plus monthly offers merged into groupable
    # - 1 half-price offer kept separate (distinct group_l2)
    # - 1 deposit offer vetoed to standalone
    # - 1 Claude partial-cache offer resumed directly into Stage 2 groupable
    # - 1 SMS verify excluded
    assert store._docs[("openprice", "o-partial")]["canon_listing_type"] == "groupable"
    assert store._docs[("openprice", "o-partial")]["group_label"] == "Claude Pro 独享账号｜1个月"
    assert store._docs[("qifeng_ai", "q1")]["group_l2"] != store._docs[("cardnav", "c1")]["group_l2"]
    assert store._docs[("zhanghaoya", "z1")]["canon_listing_type"] == "standalone"
    assert store._docs[("zhanghaoya", "z1")]["group_l2"] == ""
    assert store._docs[("accsmarket", "x1")]["canon_listing_type"] == "excluded"
    assert res1["groups_l1_count"] == 2
    assert res1["groups_l2_count"] == 3

    # Pass 2: Re-add duplicate title -> 100% cache hit, ZERO AI calls!
    dup_offer = SupplyOffer(
        source_id="ggsel",
        external_id="gg-dup",
        title="GPT Plus 直充月卡（1个月官方订阅）",
        category="other",
        price=99.0,
        currency="CNY",
        in_stock=True,
        fetched_at=now,
    )
    store._docs[("ggsel", "gg-dup")] = dup_offer.model_dump(mode="python")
    prev_s1_cnt = len(s1_contexts)
    prev_s2_cnt = len(s2_contexts)
    res2 = run_canonicalize_pass(
        store,
        trigger="test_cache",
        batch_size=10,
        workers=1,
        stage1_caller=_stub_stage1,
        stage2_caller=_stub_stage2,
    )
    assert len(s1_contexts) == prev_s1_cnt and len(s2_contexts) == prev_s2_cnt
    assert res2["cache_applied"] == 1 and res2["status"] == "ok"

    # Workbench integration checks (/groups, /, /api/group-offers, /stats, /api/classify)
    app = create_workbench_app(supply_store=store, classify_fn=lambda: {"status": "ok", "offers_updated": 0})
    client = TestClient(app)

    r_grp = client.get("/groups?level=l2")
    assert r_grp.status_code == 200
    assert "ChatGPT Plus 官方代充｜1个月" in r_grp.text
    assert "仅限半价资格号" in r_grp.text
    assert "展开全部" in r_grp.text and "toggleGroupOffers" in r_grp.text

    normal_g2 = store._docs[("cardnav", "c1")]["group_l2"]
    r_api = client.get(f"/api/group-offers?group_field=group_l2&group_key={normal_g2}")
    assert r_api.status_code == 200
    gj = r_api.json()
    assert gj["ok"] is True and gj["total"] == 3
    assert gj["items"][0]["price"] == 99.0
    assert "prefill" in gj["items"][0]

    assert client.get("/api/group-offers?group_field=bad&group_key=x").status_code == 400
    assert client.get("/").status_code == 200
    assert client.get("/stats").status_code == 200
    assert client.post("/api/classify").json()["started"] is True

    # Fatal missing key aborts cleanly
    store._docs[("cardnav", "need-key")] = SupplyOffer(
        source_id="cardnav",
        external_id="need-key",
        title="Claude Max 独享月卡",
        category="ai_subscription",
        price=600.0,
        currency="CNY",
        in_stock=True,
        fetched_at=now,
    ).model_dump(mode="python")

    def _fatal_caller(batch, ctx):
        return None, {"ok": False, "error": "[处理失败] ValueError: 未配置 API 密钥，请检查 local_api_key"}

    res_fatal = run_canonicalize_pass(
        store,
        trigger="test_fatal",
        batch_size=1,
        workers=1,
        stage1_caller=_fatal_caller,
    )
    assert res_fatal["status"] == "skipped_no_key"


def test_default_uses_model_group_low_and_emits_live_logs(monkeypatch: Any) -> None:
    """验证默认仅传 preset_model_group='low'（绝不指定具体模型）以及两阶段实时日志输出。"""
    import settings as app_settings
    import supply.canonicalizer as canon_mod

    assert app_settings.AUTO_CLASSIFY_MODEL_GROUP == "low"
    captured: list[dict[str, Any]] = []

    def _fake_call_llm_json(**kwargs: Any):
        captured.append(kwargs)
        if kwargs.get("task_label") == "supply_stage1_tag":
            return (
                [{
                    "id": "0",
                    "eligibility": "groupable",
                    "category": "subscription",
                    "brand": "chatgpt",
                    "delivery_form": "recharge",
                    "tags": ["月卡"],
                }],
                {"ok": True, "model_used": "group-low-auto"},
            )
        return (
            [{"id": "0", "groupable": True, "product_name": "ChatGPT Plus 官方代充｜1个月", "extra_tags": []}],
            {"ok": True, "model_used": "group-low-auto"},
        )

    monkeypatch.setattr(canon_mod, "call_llm_json", _fake_call_llm_json)
    s1_map, s1_meta = classify_stage1_batch(
        [{"canon_key": "k-low-1", "title": "ChatGPT Plus 月卡直充"}],
        existing_categories=SEED_CATEGORIES,
        existing_delivery_forms=SEED_DELIVERY_FORMS,
    )
    assert s1_meta["ok"] is True and "k-low-1" in s1_map
    assert captured[0]["model"] is None and captured[0]["preset_model_group"] == "low"

    s2_map, s2_meta = classify_stage2_batch(
        "subscription::chatgpt::recharge",
        [{"canon_key": "k-low-1", "title": "ChatGPT Plus 月卡直充", "stage1_fields": s1_map["k-low-1"]}],
    )
    assert s2_meta["ok"] is True and "k-low-1" in s2_map
    assert captured[1]["model"] is None and captured[1]["preset_model_group"] == "low"

    # 验证多波次清洗实时日志
    monkeypatch.setenv("VIRTUAL_SHOP_LOG_DIR", "-")
    now = "2026-12-04T00:00:00+00:00"
    store = _InMemoryCanonicalSupplyStore([
        SupplyOffer(
            source_id="cardnav",
            external_id=f"live-{idx}",
            title=f"ChatGPT Plus 直充测试套餐 #{idx}",
            category="ai_subscription",
            price=100.0 + idx,
            currency="CNY",
            in_stock=True,
            fetched_at=now,
        )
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
        res = run_canonicalize_pass(store, trigger="live_log_test", batch_size=1, workers=1, preset_model_group="low")
    finally:
        cl_logger.removeHandler(h)

    assert res["status"] == "ok" and res["stage1_batches_ok"] == 3 and res["stage2_batches_ok"] == 3
    joined = "\n".join(records)
    assert "启动 |" in joined
    assert "阶段1进度 |" in joined
    assert "S1批=3/3, S2批=3/3" in joined
    assert "完成 |" in joined


def test_supply_store_upsert_preenriches_cache_and_groups_pipeline() -> None:
    """验证 SupplyStore.upsert_offers 自动从纯 title 命中 Stage 2 持久化缓存与分组聚合管线。"""
    from supply.store import SupplyStore

    now = "2026-12-04T00:00:00+00:00"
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
        {"eligibility": "groupable", "category": "subscription", "brand": "chatgpt", "delivery_form": "recharge"},
        canon_key=ck_free,
        updated_at=now,
    )
    cached_fields = build_stage2_fields(
        s1,
        {"groupable": True, "product_name": "ChatGPT Plus 官方代充｜1个月", "extra_tags": ["官方直充"]},
        updated_at=now,
    )

    written_docs: list[dict[str, Any]] = []
    recorded_pipelines: list[list[dict[str, Any]]] = []

    class _FakeCursor:
        def __init__(self, rows: list[dict[str, Any]]) -> None:
            self._rows = rows

        def __iter__(self):
            return iter(self._rows)

    class _FakeOffersColl:
        def find(self, *args: Any, **kwargs: Any):
            return _FakeCursor([])

        def bulk_write(self, ops: list[Any], ordered: bool = False):
            for op in ops:
                written_docs.append(dict(op._doc))
            return type("_BulkRes", (), {"matched_count": len(ops)})()

        def aggregate(self, pipeline: list[dict[str, Any]], **kwargs: Any):
            recorded_pipelines.append(pipeline)
            return [{"meta": [], "items": []}]

    class _FakeCacheColl:
        def find(self, query: dict[str, Any], projection: dict[str, Any]):
            wanted = set(query.get("canon_key", {}).get("$in", []))
            rows = [dict(cached_fields)] if ck_free in wanted else []
            return _FakeCursor(rows)

    store = SupplyStore.__new__(SupplyStore)
    store._offers = _FakeOffersColl()
    store._events = type("_FakeEvents", (), {"insert_many": lambda self, *a, **k: None})()
    store._canon_cache = _FakeCacheColl()

    upserted, deactivated = store.upsert_offers("cardnav", [free_offer])
    assert (upserted, deactivated) == (1, 0)
    assert len(written_docs) == 1
    assert written_docs[0]["canon_key"] == ck_free
    assert written_docs[0]["canon_stage"] == 2
    assert written_docs[0]["group_l1"] == build_group_l1_key("subscription", "chatgpt", "recharge")
    assert written_docs[0]["group_l2"] == cached_fields["group_l2"]

    grp_res = store.query_offer_groups(q="chatgpt", category="subscription", level="l2", sort="min_cny_asc")
    assert grp_res == {"items": [], "total": 0, "page": 1, "page_size": 24, "total_pages": 1, "level": "l2"}
    pipe = recorded_pipelines[0]
    assert pipe[0]["$match"]["canon_listing_type"] == "groupable"
    assert pipe[0]["$match"]["canon_category"] == "subscription"
    assert "$topN" in pipe[2]["$group"]["top_offers"]
    assert "$facet" in pipe[-1]

    class _CountingOffersColl(_FakeOffersColl):
        def count_documents(self, filt: dict[str, Any]):
            return 1

        def aggregate(self, pipeline: list[dict[str, Any]], **kwargs: Any):
            recorded_pipelines.append(pipeline)
            return [free_offer.model_dump(mode="python")]

    store._offers = _CountingOffersColl()
    go_res = store.query_group_offers(group_field="group_l2", group_key=cached_fields["group_l2"], limit=50)
    assert go_res["total"] == 1 and len(go_res["items"]) == 1
    assert recorded_pipelines[-1][0]["$match"]["canon_listing_type"] == "groupable"
    assert recorded_pipelines[-1][0]["$match"]["group_l2"] == cached_fields["group_l2"]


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
            fetched_at="2026-12-04T00:00:00+00:00",
        )
    ])
    fake_store.close = lambda: None  # type: ignore[attr-defined]
    monkeypatch.setattr(run_sync, "SupplyStore", lambda: fake_store)

    def _fake_pass(store: Any, **kwargs: Any) -> dict[str, Any]:
        return {
            "status": "ok",
            "active_offers_tagged": 1,
            "active_offers_total": 1,
            "coverage_pct": 100.0,
            "groups_l2_count": 1,
            "cache_applied": 0,
            "llm_offers_applied": 1,
        }

    monkeypatch.setattr(run_sync, "run_canonicalize_pass", _fake_pass)
    monkeypatch.setattr(sys, "argv", ["run_sync.py", "--classify-only"])
    rc = run_sync.main()
    assert rc == 0

    held = CrossProcessFileLock(tmp_path / ".supply_canon.lock", blocking=False)
    with held:
        skipped_res = run_sync.run_once_classify(trigger="lock_test")
    assert skipped_res["skipped"] is True and skipped_res["status"] == "skipped_busy"
