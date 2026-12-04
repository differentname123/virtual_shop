# -*- coding: utf-8 -*-
"""9 维商品语义清洗、去重缓存、并发/定时调度与工作台分组比价全链路离线测试。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Optional

from fastapi.testclient import TestClient

from core.ai.llm_gateway import render_prompt_template
from supply.canonicalizer import (
    build_canonical_fields,
    classify_llm_batch,
    classify_structured_offer,
    compute_canon_key,
    run_canonicalize_pass,
)
from supply.schema import SupplyOffer
from workbench.app import create_workbench_app


class _InMemoryCanonicalSupplyStore:
    """严格还原 MongoDB 缓存/更新/聚合行为的离线内存 SupplyStore。"""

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
            if only_untagged and d.get("canon_listing_type"):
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

    def bulk_apply_offer_canonical_fields(self, updates: list[tuple[str, str, dict[str, Any]]]) -> int:
        cnt = 0
        for sid, eid, fields in updates:
            doc = self._docs.get((sid, eid))
            if doc is not None:
                doc.update(fields)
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
            if only_untagged and doc.get("canon_listing_type"):
                continue
            ck = doc.get("canon_key") or ""
            if ck in cache_by_key:
                doc.update({k: v for k, v in cache_by_key[ck].items() if k != "sample_title" and k != "sample_source_id" and k != "prompt_sha1"})
                touched += 1
        return touched

    def save_classify_run_summary(self, summary: Mapping[str, Any]) -> None:
        self._classify_runs.insert(0, dict(summary))

    def list_recent_classify_runs(self, *, limit: int = 20) -> list[dict[str, Any]]:
        return self._classify_runs[:limit]

    def get_canonical_stats(self) -> dict[str, Any]:
        active = [d for d in self._docs.values() if d.get("active", True)]
        tagged = [d for d in active if d.get("canon_listing_type") in ("single", "multi_sku", "invalid")]
        l1 = {d["group_l1"] for d in tagged if d.get("canon_listing_type") == "single" and d.get("group_l1")}
        l2 = {d["group_l2"] for d in tagged if d.get("canon_listing_type") == "single" and d.get("group_l2")}
        return {
            "total_active": len(active),
            "active_tagged": len(tagged),
            "pending_count": len(active) - len(tagged),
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
            if not d.get("active", True) or d.get("canon_listing_type") != "single":
                continue
            gk = d.get(gfield) or ""
            if not gk:
                continue
            buckets.setdefault(gk, []).append(d)
        groups = []
        for gk, arr in sorted(buckets.items(), key=lambda x: -len(x[1])):
            first = arr[0]
            cny_prices = [x["price"] for x in arr if x.get("currency") == "CNY" and x.get("price")]
            usd_prices = [x["price"] for x in arr if x.get("currency") == "USD" and x.get("price")]
            groups.append({
                "group_key": gk,
                "group_field": gfield,
                "group_l1": first.get("group_l1", ""),
                "group_label": first.get("group_label", gk),
                "category": first.get("canon_category", "unknown"),
                "brand": first.get("canon_brand", "unknown"),
                "variant": first.get("canon_variant", "base"),
                "delivery_form": first.get("canon_delivery_form", "unknown"),
                "region": first.get("canon_region", "none"),
                "duration": first.get("canon_duration", "none"),
                "quota_or_qty": first.get("canon_quota_or_qty", "none"),
                "tags": list(first.get("canon_tags") or []),
                "offer_count": len(arr),
                "in_stock_count": sum(1 for x in arr if x.get("in_stock") is True),
                "source_count": len({x["source_id"] for x in arr}),
                "sources": sorted({x["source_id"] for x in arr}),
                "faka_dock_count": 0,
                "min_cny": min(cny_prices) if cny_prices else None,
                "min_usd": min(usd_prices) if usd_prices else None,
                "top_offers": arr[:5],
            })
        return {"items": groups, "total": len(groups), "page": 1, "page_size": 24, "total_pages": 1, "level": level}

    def list_source_statuses(self) -> list[Any]:
        return []

    def list_recent_runs(self, *, limit: int = 20) -> list[Any]:
        return []

    def get_offer_stats(self) -> dict[str, Any]:
        return {"total_active": len(self._docs), "by_source": [], "by_category": []}


def test_prompt_template_and_canonical_fields_builder() -> None:
    rendered, meta = render_prompt_template("offer_canonicalize.md", {"ITEMS_JSON": '[{"id":"0","title":"GPT Plus"}]'})
    assert meta["prompt_file"] == "offer_canonicalize.md"
    assert '[{"id":"0","title":"GPT Plus"}]' in rendered
    assert "{{ITEMS_JSON}}" not in rendered

    # 1. Single normal subscription
    f1 = build_canonical_fields({
        "listing_type": "single",
        "category": "subscription",
        "brand": "GPT",
        "variant": "plus",
        "delivery_form": "recharge",
        "region": "ph",
        "duration": "30d",
        "quota_or_qty": "none",
        "restriction": "promo_only",
    }, canon_key="ck1")
    assert f1["canon_brand"] == "chatgpt"
    assert f1["canon_region"] == "PH"
    assert f1["canon_duration"] == "1m"
    assert f1["group_l1"] == "subscription:chatgpt:plus:recharge"
    assert f1["group_l2"] == "subscription:chatgpt:plus:recharge:PH:1m:none"
    assert f1["group_label"] == "ChatGPT · Plus · 官方代充"
    assert "限制:限促销/新户" in f1["canon_tags"]

    # 2. Multi-SKU & invalid MUST NOT generate group_l1/l2 (Fail-Closed anti-pollution)
    f_multi = build_canonical_fields({
        "listing_type": "multi_sku",
        "category": "subscription",
        "brand": "gemini",
        "variant": "pro",
        "delivery_form": "recharge",
    }, canon_key="ck2")
    assert f_multi["group_l1"] == "" and f_multi["group_l2"] == ""
    assert "合集多规格" in f_multi["canon_tags"]

    f_inv = build_canonical_fields({
        "listing_type": "invalid",
        "category": "subscription",
        "brand": "chatgpt",
        "variant": "plus",
        "delivery_form": "recharge",
    }, canon_key="ck3")
    assert f_inv["group_l1"] == "" and f_inv["group_l2"] == "" and f_inv["canon_brand"] == "unknown"


def test_structured_fast_path_cross_source_merge() -> None:
    now = "2026-12-04T00:00:00+00:00"
    o_5sim = SupplyOffer(
        source_id="fivesim",
        external_id="5s-go",
        title="5sim [google] @ england",
        category="sms_verify",
        price=0.18,
        currency="USD",
        specs={"service": "google", "country": "england"},
        fetched_at=now,
    )
    o_grizzly = SupplyOffer(
        source_id="grizzlysms",
        external_id="gz-go",
        title="GrizzlySMS [go] country=28",
        category="sms_verify",
        price=0.11,
        currency="USD",
        specs={"service": "go", "country_id": "28"},
        fetched_at=now,
    )
    o_gpu = SupplyOffer(
        source_id="gpuprice",
        external_id="gpu-1",
        title="算家云 - RTX 4090 24GB",
        category="gpu_compute",
        billing_cycle="hourly",
        price=1.24,
        currency="CNY",
        specs={"gpu_model": "RTX 4090 24GB"},
        fetched_at=now,
    )
    o_esim1 = SupplyOffer(
        source_id="esims_io",
        external_id="e1",
        title="[japan] BNESIM - Surf 20 GB in Japan for 30 days",
        category="esim_travel",
        price=7.65,
        currency="USD",
        specs={"destination": "japan", "capacity_mb": 20480, "duration_days": 30},
        fetched_at=now,
    )
    o_esim2 = SupplyOffer(
        source_id="esimdb",
        external_id="e2",
        title="[japan] Simbye - Japan 20GB 30Days",
        category="esim_travel",
        price=19.99,
        currency="USD",
        specs={"destination": "japan", "capacity_mb": 20480, "duration_days": 30},
        fetched_at=now,
    )
    o_free = SupplyOffer(
        source_id="cardnav",
        external_id="cn-1",
        title="GPT PLUS【官方直充｜月卡】",
        category="ai_subscription",
        price=127.0,
        currency="CNY",
        fetched_at=now,
    )

    c_5s = classify_structured_offer(o_5sim)
    c_gz = classify_structured_offer(o_grizzly)
    assert c_5s is not None and c_gz is not None
    # L1 merges 5sim + GrizzlySMS Google SMS verification across providers!
    assert c_5s["group_l1"] == c_gz["group_l1"] == "service:google:sms_verify:service"
    assert c_5s["canon_region"] == "GB"

    c_gpu = classify_structured_offer(o_gpu)
    assert c_gpu is not None and c_gpu["group_l2"] == "infra:gpu_compute:rtx_4090_24gb:topup_quota:none:1h:none"

    c_e1 = classify_structured_offer(o_esim1)
    c_e2 = classify_structured_offer(o_esim2)
    assert c_e1 is not None and c_e2 is not None
    # eSIMs.io and eSIMdb exact same plan merge into identical group_l2!
    assert c_e1["group_l2"] == c_e2["group_l2"] == "infra:esim:base:topup_quota:JP:1m:20_gb"

    assert classify_structured_offer(o_free) is None


def test_run_canonicalize_pass_dedup_cache_and_fatal_abort(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("VIRTUAL_SHOP_LOG_DIR", "-")
    now = "2026-12-04T00:00:00+00:00"
    offers = [
        # 2 duplicate long titles across different shops/sources (should only invoke LLM ONCE!)
        SupplyOffer(
            source_id="cardnav",
            external_id="c1",
            title="GPT PLUS【官方直充｜月卡｜质保30天订阅】",
            raw_category="gpt",
            category="ai_subscription",
            price=127.0,
            currency="CNY",
            in_stock=True,
            fetched_at=now,
        ),
        SupplyOffer(
            source_id="openprice",
            external_id="o1",
            title="GPT PLUS【官方直充｜月卡｜质保30天订阅】",
            raw_category="GPT Plus",
            category="ai_subscription",
            price=111.0,
            currency="CNY",
            in_stock=True,
            fetched_at=now,
        ),
        # Another source, different wording, same canonical product!
        SupplyOffer(
            source_id="goingbus",
            external_id="gb1",
            title="环球巴士 - ChatGPT Plus充值",
            raw_category="流媒体与AI合租",
            category="ai_subscription",
            price=218.88,
            currency="CNY",
            in_stock=True,
            fetched_at=now,
        ),
        # Structured source (0 LLM)
        SupplyOffer(
            source_id="fivesim",
            external_id="fs1",
            title="5sim [google] @ england",
            category="sms_verify",
            price=0.18,
            currency="USD",
            in_stock=True,
            specs={"service": "google", "country": "england"},
            fetched_at=now,
        ),
    ]
    store = _InMemoryCanonicalSupplyStore(offers)

    # Same long title across cardnav and openprice shares identical canon_key
    assert compute_canon_key(offers[0]) == compute_canon_key(offers[1])

    llm_calls: list[list[dict[str, Any]]] = []

    def _stub_llm(batch: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        llm_calls.append(batch)
        out = []
        for item in batch:
            t = item["title"]
            out.append({
                "id": item["id"],
                "listing_type": "single",
                "category": "subscription",
                "brand": "chatgpt",
                "variant": "plus",
                "delivery_form": "recharge",
                "region": "none",
                "duration": "1m" if "月卡" in t else "none",
                "quota_or_qty": "none",
                "restriction": "none",
            })
        return (out, {"ok": True, "model_used": "stub-flash"})

    res1 = run_canonicalize_pass(store, trigger="test_init", batch_size=10, workers=1, llm_caller=_stub_llm)
    assert res1["status"] == "ok"
    assert res1["structured_applied"] == 1
    # Only 2 unique LLM keys (not 3!) were sent to LLM in 1 batch
    assert len(llm_calls) == 1 and len(llm_calls[0]) == 2
    assert res1["llm_offers_applied"] == 3
    assert res1["coverage_pct"] == 100.0
    # Both cardnav+openprice share exact group_l2; all 3 ChatGPT Plus recharges share group_l1!
    assert res1["groups_l1_count"] == 2  # (1 ChatGPT Plus recharge L1 + 1 Google SMS L1)
    assert res1["groups_l2_count"] == 3  # (1m + none + 5sim GB)

    # Pass 2: Re-add an untagged copy of the same title -> hits persistent cache with ZERO LLM calls!
    new_copy = SupplyOffer(
        source_id="aiapiprice",
        external_id="a-new",
        title="GPT PLUS【官方直充｜月卡｜质保30天订阅】",
        category="ai_subscription",
        price=105.0,
        currency="CNY",
        in_stock=True,
        fetched_at=now,
    )
    store._docs[("aiapiprice", "a-new")] = new_copy.model_dump(mode="python")
    res2 = run_canonicalize_pass(store, trigger="test_cache", batch_size=10, workers=1, llm_caller=_stub_llm)
    assert len(llm_calls) == 1  # ZERO additional LLM calls!
    assert res2["cache_applied"] == 1
    assert res2["status"] == "ok"

    # Pass 3: Fatal missing API key aborts immediately on wave 1 without spamming
    store._docs[("cardnav", "brand-new")] = SupplyOffer(
        source_id="cardnav",
        external_id="brand-new",
        title="Claude Pro 独享成品号月卡",
        category="ai_subscription",
        price=299.0,
        currency="CNY",
        in_stock=True,
        fetched_at=now,
    ).model_dump(mode="python")
    fatal_calls = {"n": 0}

    def _fatal_llm(batch: list[dict[str, Any]]) -> tuple[None, dict[str, Any]]:
        fatal_calls["n"] += 1
        return (None, {"ok": False, "error": "[处理失败] ValueError: 未配置 API 密钥，请检查 local_api_key"})

    res3 = run_canonicalize_pass(store, trigger="test_no_key", batch_size=1, workers=1, llm_caller=_fatal_llm)
    assert fatal_calls["n"] == 1
    assert res3["status"] == "skipped_no_key"

    # Verify Workbench /groups & /?group_l2=... & /stats work seamlessly
    app = create_workbench_app(supply_store=store, classify_fn=lambda: {"status": "ok", "offers_updated": 0})
    client = TestClient(app)
    r_grp = client.get("/groups?level=l1")
    assert r_grp.status_code == 200
    assert "ChatGPT · Plus · 官方代充" in r_grp.text
    assert "¥105" in r_grp.text

    r_offers_g1 = client.get("/?group_l1=subscription%3Achatgpt%3Aplus%3Arecharge")
    assert r_offers_g1.status_code == 200
    assert "环球巴士 - ChatGPT Plus充值" in r_offers_g1.text
    assert "当前分组过滤" in r_offers_g1.text
    assert 'name="canon_category"' in r_offers_g1.text

    assert "展开全部" in r_grp.text and "toggleGroupOffers" in r_grp.text
    r_grp_items = client.get("/api/group-offers?group_field=group_l1&group_key=subscription%3Achatgpt%3Aplus%3Arecharge")
    assert r_grp_items.status_code == 200
    gj = r_grp_items.json()
    assert gj["ok"] is True and gj["total"] == 4 and len(gj["items"]) == 4
    assert gj["items"][0]["price"] == 105.0
    assert "prefill" in gj["items"][0]

    assert client.get("/api/group-offers?group_field=bad&group_key=x").status_code == 400

    r_cls_api = client.post("/api/classify")
    assert r_cls_api.status_code == 200 and r_cls_api.json()["started"] is True
    r_stats = client.get("/stats")
    assert r_stats.status_code == 200 and "并行清洗打标分组" in r_stats.text


def test_supply_store_upsert_preenriches_cache_and_groups_pipeline() -> None:
    """验证 SupplyStore.upsert_offers 自动预填充结构化标签+持久化缓存，以及 query_offer_groups 聚合管线。"""
    from supply.store import SupplyStore

    now = "2026-12-04T00:00:00+00:00"
    cached_fields = build_canonical_fields(
        {
            "listing_type": "single",
            "category": "subscription",
            "brand": "chatgpt",
            "variant": "plus",
            "delivery_form": "recharge",
            "region": "none",
            "duration": "1m",
            "quota_or_qty": "none",
            "restriction": "none",
        },
        canon_key="fake-ck",
        source_tag="llm",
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
    cached_fields["canon_key"] = ck_free

    struct_offer = SupplyOffer(
        source_id="fivesim",
        external_id="fs-upsert-1",
        title="5sim [openai] @ usa",
        category="sms_verify",
        price=0.25,
        currency="USD",
        in_stock=True,
        specs={"service": "openai", "country": "usa"},
        fetched_at=now,
    )

    class _FakeCacheColl:
        def find(self, query: dict[str, Any], projection: dict[str, Any]):
            wanted = set(query.get("canon_key", {}).get("$in", []))
            rows = [{**cached_fields, "canon_key": ck_free}] if ck_free in wanted else []
            return _FakeCursor(rows)

    store = SupplyStore.__new__(SupplyStore)
    store._offers = _FakeOffersColl()
    store._events = type("_FakeEvents", (), {"insert_many": lambda self, *a, **k: None})()
    store._canon_cache = _FakeCacheColl()

    upserted, deactivated = store.upsert_offers("cardnav", [free_offer])
    assert (upserted, deactivated) == (1, 0)
    assert len(written_docs) == 1
    assert written_docs[0]["canon_key"] == ck_free
    assert written_docs[0]["group_l2"] == "subscription:chatgpt:plus:recharge:none:1m:none"

    written_docs.clear()
    upserted_s, _ = store.upsert_offers("fivesim", [struct_offer])
    assert upserted_s == 1
    assert written_docs[0]["group_l1"] == "service:chatgpt:sms_verify:service"
    assert written_docs[0]["canon_region"] == "US"
    assert written_docs[0]["canon_source"] == "structured"

    grp_res = store.query_offer_groups(q="chatgpt", category="subscription", level="l2", sort="min_cny_asc")
    assert grp_res == {"items": [], "total": 0, "page": 1, "page_size": 24, "total_pages": 1, "level": "l2"}
    assert len(recorded_pipelines) == 1
    pipe = recorded_pipelines[0]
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
    go_res = store.query_group_offers(group_field="group_l2", group_key="subscription:chatgpt:plus:recharge:none:1m:none", limit=50)
    assert go_res["total"] == 1 and len(go_res["items"]) == 1
    assert recorded_pipelines[-1][0]["$match"]["group_l2"] == "subscription:chatgpt:plus:recharge:none:1m:none"


def test_run_sync_classify_only_and_lock(tmp_path: Path, monkeypatch: Any) -> None:
    """验证 run_sync.run_once_classify 独立锁并发跳过与 --classify-only CLI 调度。"""
    import sys
    import run_sync
    from core.runtime_io import CrossProcessFileLock

    monkeypatch.setenv("VIRTUAL_SHOP_LOG_DIR", "-")
    monkeypatch.setattr(run_sync, "_CLASSIFY_LOCK_PATH", tmp_path / ".supply_canon.lock")

    fake_store = _InMemoryCanonicalSupplyStore([
        SupplyOffer(
            source_id="fivesim",
            external_id="fs-cli-1",
            title="5sim [discord] @ france",
            category="sms_verify",
            price=0.12,
            currency="USD",
            in_stock=True,
            specs={"service": "discord", "country": "france"},
            fetched_at="2026-12-04T00:00:00+00:00",
        )
    ])
    fake_store.close = lambda: None  # type: ignore[attr-defined]
    monkeypatch.setattr(run_sync, "SupplyStore", lambda: fake_store)

    # 1) --classify-only executes classify pass and returns exit code 0
    monkeypatch.setattr(sys, "argv", ["run_sync.py", "--classify-only"])
    rc = run_sync.main()
    assert rc == 0
    assert fake_store._docs[("fivesim", "fs-cli-1")]["group_l1"] == "service:discord:sms_verify:service"

    # 2) Held lock returns skipped=True cleanly without blocking
    held = CrossProcessFileLock(tmp_path / ".supply_canon.lock", blocking=False)
    with held:
        skipped_res = run_sync.run_once_classify(trigger="lock_test")
    assert skipped_res["skipped"] is True and skipped_res["status"] == "skipped_busy"


def test_default_uses_model_group_low_without_pinning_model(monkeypatch: Any) -> None:
    """验证默认仅传递模型组 preset_model_group='low'，绝不硬编码指定具体模型名。"""
    import settings as app_settings
    import supply.canonicalizer as canon_mod

    assert app_settings.AUTO_CLASSIFY_MODEL_GROUP == "low"

    captured: list[dict[str, Any]] = []

    def _fake_call_llm_json(**kwargs: Any):
        captured.append(kwargs)
        return (
            [
                {
                    "id": "0",
                    "listing_type": "single",
                    "category": "subscription",
                    "brand": "chatgpt",
                    "variant": "plus",
                    "delivery_form": "recharge",
                    "region": "none",
                    "duration": "1m",
                    "quota_or_qty": "none",
                    "restriction": "none",
                }
            ],
            {"ok": True, "model_used": "group-auto"},
        )

    monkeypatch.setattr(canon_mod, "call_llm_json", _fake_call_llm_json)
    fields_map, meta = classify_llm_batch([
        {
            "canon_key": "k-low-1",
            "source_id": "cardnav",
            "raw_category": "gpt",
            "title": "ChatGPT Plus 月卡直充",
            "price_disp": "CNY 110",
            "billing_cycle": "",
            "summary": "",
        }
    ])
    assert meta["ok"] is True and "k-low-1" in fields_map
    assert len(captured) == 1
    assert captured[0]["model"] is None
    assert captured[0]["preset_model_group"] == "low"


def test_canonicalize_emits_live_start_and_progress_logs(monkeypatch: Any) -> None:
    """验证多波次清洗时会实时输出 启动/进度/完成 日志，而非等全量结束才输出。"""
    import logging

    monkeypatch.setenv("VIRTUAL_SHOP_LOG_DIR", "-")
    now = "2026-12-04T00:00:00+00:00"
    offers = [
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
    ]
    store = _InMemoryCanonicalSupplyStore(offers)

    records: list[str] = []

    class _ListHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(self.format(record))

    cl_logger = logging.getLogger("virtual_shop.supply.classify")
    h = _ListHandler()
    cl_logger.addHandler(h)
    try:
        def _stub_llm(batch: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
            return (
                [
                    {
                        "id": it["id"],
                        "listing_type": "single",
                        "category": "subscription",
                        "brand": "chatgpt",
                        "variant": "plus",
                        "delivery_form": "recharge",
                        "region": "none",
                        "duration": "1m",
                        "quota_or_qty": "none",
                        "restriction": "none",
                    }
                    for it in batch
                ],
                {"ok": True, "model_used": "group-low-stub"},
            )

        res = run_canonicalize_pass(
            store,
            trigger="live_log_test",
            batch_size=1,
            workers=1,
            preset_model_group="low",
            llm_caller=_stub_llm,
        )
    finally:
        cl_logger.removeHandler(h)

    assert res["status"] == "ok" and res["llm_batches_ok"] == 3
    joined = "\n".join(records)
    assert "启动 |" in joined
    assert "进度 | AI批=1/3" in joined
    assert "完成 |" in joined
