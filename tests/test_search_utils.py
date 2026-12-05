# -*- coding: utf-8 -*-
"""全项目多词空格分词检索 SSOT 单元测试：覆盖 Mongo 条件构造、前台/供给/规则/API 询价/工具箱/代理节点过滤。"""
from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

from catalog.store import CATALOG_SEARCH_FIELDS, build_search_query
from catalog.sync import _offer_matches_rule
from core.search_utils import (
    MAX_SEARCH_TOKENS,
    apply_mongo_search_filter,
    build_mongo_token_clauses,
    matches_search_tokens,
    split_search_tokens,
)
from supply.fulfillment import (
    FiveSimAutoProvider,
    OpenAiCompatAutoProvider,
    OnlineSimAutoProvider,
    ZhangHaoYaAutoProvider,
)
from supply.schema import SupplyOffer
from tools.google_login.proxy_manager import select_profile_proxies
from tools.web_tools.registry import ToolRegistry


def test_split_search_tokens_whitespace_dedup_and_bounds() -> None:
    assert split_search_tokens("") == []
    assert split_search_tokens("   \t\u3000  ") == []
    assert split_search_tokens("  Gemini\u3000Pro   gemini  2.5\tPRO ") == ["Gemini", "Pro", "2.5"]
    assert split_search_tokens("Gemini\u3000Pro", lowercase=True) == ["gemini", "pro"]

    many = " ".join(f"tok{i}" for i in range(MAX_SEARCH_TOKENS + 5))
    assert len(split_search_tokens(many)) == MAX_SEARCH_TOKENS


def test_build_and_apply_mongo_token_clauses() -> None:
    clauses = build_mongo_token_clauses("c++ 2.5 (pro)", ("title", "summary"))
    assert len(clauses) == 3
    assert clauses[0]["$or"][0]["title"]["$regex"] == re.escape("c++")
    assert clauses[0]["$or"][0]["title"]["$options"] == "i"
    assert clauses[2]["$or"][1]["summary"]["$regex"] == re.escape("(pro)")

    # 单字段不包裹冗余 $or
    single_field = build_mongo_token_clauses("gemini pro", ("title",))
    assert single_field == [
        {"title": {"$regex": "gemini", "$options": "i"}},
        {"title": {"$regex": "pro", "$options": "i"}},
    ]

    # 已有 $or 条件时不得被覆盖，而是安全并入 $and
    q_with_or: dict[str, object] = {"active": True, "$or": [{"source_id": "a"}, {"source_id": "b"}]}
    apply_mongo_search_filter(q_with_or, "gemini", ("title", "summary"))
    assert "$or" in q_with_or and len(q_with_or["$or"]) == 2  # type: ignore[arg-type]
    assert "$and" in q_with_or and len(q_with_or["$and"]) == 1  # type: ignore[arg-type]

    # 同名字段已存在等值条件时也不覆盖
    q_same_field: dict[str, object] = {"title": "fixed"}
    apply_mongo_search_filter(q_same_field, "gemini", ("title",))
    assert q_same_field["title"] == "fixed"
    assert "$and" in q_same_field


def test_matches_search_tokens_non_adjacent_order_and_cross_field() -> None:
    assert matches_search_tokens("任意文本", "") is True
    assert matches_search_tokens("Google Gemini 2.5 Pro 月卡", "gemini pro") is True
    assert matches_search_tokens("Pro 独享 Gemini", "gemini pro") is True
    assert matches_search_tokens("Google Gemini 2.5 Pro 月卡", "pro\u3000gemini") is True
    assert matches_search_tokens(["Google Gemini", ["月卡", "Pro"], None], "gemini pro") is True
    assert matches_search_tokens("Google Gemini Flash", "gemini pro") is False


def test_catalog_build_search_query_uses_ssot() -> None:
    q = build_search_query(category="AI 订阅", q="gemini pro")
    assert q["enabled"] is True
    assert q["category"] == "AI 订阅"
    assert "$and" in q and len(q["$and"]) == 2
    fields_in_first = {next(iter(cond.keys())) for cond in q["$and"][0]["$or"]}
    assert fields_in_first == set(CATALOG_SEARCH_FIELDS)


def test_catalog_sync_offer_matches_rule_space_tokens() -> None:
    offer = SupplyOffer(
        source_id="cccrad",
        external_id="g1",
        title="Google Gemini 2.5 Pro 官方代充月卡",
        raw_category="AI订阅",
        price=99.0,
        currency="CNY",
        active=True,
        in_stock=True,
        fetched_at="2026-12-05T00:00:00+00:00",
    )
    assert _offer_matches_rule(
        offer,
        {"include_all": ["gemini pro", "官方 月卡"], "exclude": ["free 日抛"]},
        "CNY",
    ) is True
    assert _offer_matches_rule(
        offer,
        {"include_all": ["gemini pro"], "exclude": ["gemini 日抛"]},
        "CNY",
    ) is True
    assert _offer_matches_rule(
        offer,
        {"include_all": ["gemini pro"], "exclude": ["google 月卡"]},
        "CNY",
    ) is False


def test_fulfillment_probe_quote_space_tokens() -> None:
    class _StubHttp:
        def __init__(self, text: str) -> None:
            self._text = text

        def get(self, *args, **kwargs):  # type: ignore[no-untyped-def]
            return SimpleNamespace(ok=True, status_code=200, text=self._text, error="")

    # OpenAiCompatAutoProvider: "gemini pro" 命中 "google/gemini-2.5-pro"
    openai_p = OpenAiCompatAutoProvider(
        source_id="openrouter",
        display_name="OpenRouter",
        quote_url="https://example.com/models",
        chat_url="https://example.com/chat/completions",
    )
    models_json = json.dumps({
        "data": [
            {"id": "google/gemini-2.5-flash", "model_ratio": 1},
            {"id": "google/gemini-2.5-pro", "model_ratio": 2},
        ]
    })
    res_oai = openai_p.probe_quote(_StubHttp(models_json), query="gemini pro")  # type: ignore[arg-type]
    assert res_oai.ok is True
    assert [it["model"] for it in res_oai.items] == ["google/gemini-2.5-pro"]

    # ZhangHaoYaAutoProvider: "outlook 2024" 命中 "全新微软 Outlook 邮箱 2024 老号"
    zhy_html = (
        '<a class="goods-link" href="/goods/101.html">'
        '<span class="goods-title">全新微软 Outlook 邮箱 2024 老号</span>'
        '<span class="goods-price">¥3.5</span><span class="goods-count">88</span></a>'
        '<a class="goods-link" href="/goods/102.html">'
        '<span class="goods-title">Gmail 普号</span>'
        '<span class="goods-price">¥5</span><span class="goods-count">12</span></a>'
    )
    zhy_res = ZhangHaoYaAutoProvider().probe_quote(_StubHttp(zhy_html), query="outlook 2024")  # type: ignore[arg-type]
    assert zhy_res.ok is True
    assert [it["goods_id"] for it in zhy_res.items] == ["101"]

    # OnlineSimAutoProvider: "open ai" or "google uk" 跨 slug/name 命中
    osim_json = json.dumps({
        "services": {
            "1": {"slug": "google", "service": "Google / YouTube UK", "count": 50, "price": 0.45},
            "2": {"slug": "telegram", "service": "Telegram US", "count": 90, "price": 0.6},
        }
    })
    osim_res = OnlineSimAutoProvider().probe_quote(_StubHttp(osim_json), query="google uk")  # type: ignore[arg-type]
    assert osim_res.ok is True
    assert [it["slug"] for it in osim_res.items] == ["google"]

    # FiveSimAutoProvider: 单 token 严格键匹配，多 token 支持跨国家/业务/运营商匹配
    five_json = json.dumps({
        "georgia": {
            "openai": {"virtual21": {"count": 10, "cost": 0.25}},
            "tango": {"virtual1": {"count": 10, "cost": 0.1}},
        },
        "russia": {
            "openai": {"mts": {"count": 20, "cost": 0.3}},
        },
    })
    five_p = FiveSimAutoProvider()
    assert five_p.probe_quote(_StubHttp(five_json), query="go").ok is False  # type: ignore[arg-type]
    five_multi = five_p.probe_quote(_StubHttp(five_json), query="openai georgia")  # type: ignore[arg-type]
    assert five_multi.ok is True
    assert len(five_multi.items) == 1
    assert five_multi.items[0]["country"] == "georgia" and five_multi.items[0]["service"] == "openai"


def test_web_tools_backend_and_frontend_multi_token_search(tmp_path: Path) -> None:
    p1 = tmp_path / "gemini-pro-helper"
    p1.mkdir()
    (p1 / "plugin.json").write_text(
        json.dumps({
            "slug": "gemini-pro-helper",
            "title": "Gemini 2.5 Pro 助手",
            "title_en": "Gemini 2.5 Pro Helper",
            "summary": "提示词工具",
            "category": "效率",
            "compliance_zone": "compliant",
        }),
        encoding="utf-8",
    )
    (p1 / "view.html").write_text("<div>ok</div>", encoding="utf-8")

    reg = ToolRegistry(plugins_dir=tmp_path, zone="all")
    assert [p.slug for p in reg.list_plugins(q="gemini pro")] == ["gemini-pro-helper"]
    assert [p.slug for p in reg.list_plugins(q="pro\u3000gemini")] == ["gemini-pro-helper"]
    assert reg.list_plugins(q="gemini claude") == []

    repo_root = Path(__file__).resolve().parents[1]
    common_js = (repo_root / "tools" / "web_tools" / "static" / "common.js").read_text(encoding="utf-8")
    assert "function matchesSearch(" in common_js
    assert "matchesSearch(hay, q)" in common_js
    assert "matchesSearch(hay, rawQ)" in common_js

    ts_view = (repo_root / "tools" / "web_tools" / "plugins" / "discord-timestamp" / "view.html").read_text(encoding="utf-8")
    assert "matchesSearch" in ts_view
    assert "split(/\\s+/)" in ts_view


def test_proxy_manager_space_token_node_filter() -> None:
    proxies = [
        {"name": "🇭🇰 香港-01 家宽", "type": "ss"},
        {"name": "🇭🇰 香港-02 BGP", "type": "ss"},
        {"name": "🇺🇸 美国-01 家宽", "type": "ss"},
    ]
    matched = select_profile_proxies(proxies, primary="香港 家宽")
    assert [p["name"] for p in matched] == ["🇭🇰 香港-01 家宽"]
