# -*- coding: utf-8 -*-
"""Layer 2 catalog/sync 离线回归测试：通用契约 1:1 映射、原币种保留、无特殊处理、等权轮循与架构边界。"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from catalog.sync import (
    build_catalog_items,
    format_authentic_original_price,
    format_authentic_price,
    is_offer_eligible,
)
from supply.schema import SupplyOffer


def _make_offer(**overrides) -> SupplyOffer:
    base = {
        "source_id": "openprice",
        "external_id": "item-1",
        "title": "ChatGPT Plus 月卡",
        "fetched_at": "2026-12-02T01:00:00+00:00",
        "summary": "月卡官方代充",
        "category": "ai_subscription",
        "price": 29.0,
        "currency": "CNY",
        "price_text": "¥29",
        "billing_cycle": "monthly",
        "in_stock": True,
        "delivery_mode": "auto_api",
        "monetization_mode": "radar_reference",
        "compliance_zone": "isolated_grey",
        "url": "https://example.com/offer/1",
        "warranty": "未标注",
        "tags": ["status:in", "ChatGPT"],
        "specs": {"sku": "gpt-plus", "duration": "30d"},
        "active": True,
    }
    base.update(overrides)
    return SupplyOffer(**base)


def test_authentic_currency_and_unit_formatting() -> None:
    assert format_authentic_price(_make_offer(price=29.0, currency="CNY", billing_cycle="monthly", price_text="¥29")) == "¥29/月"
    assert format_authentic_price(_make_offer(price=19.99, currency="USD", billing_cycle="monthly", price_text="$19.99")) == "$19.99/月"
    assert format_authentic_price(_make_offer(price=0.0081, currency="USD", billing_cycle="", price_text="$0.0081")) == "$0.0081"
    assert format_authentic_price(_make_offer(price=2.0, currency="USD", billing_cycle="", price_text="$2/GB")) == "$2/GB"
    assert format_authentic_price(_make_offer(price=2.0, currency="CNY", billing_cycle="", price_text="¥2/百万tokens")) == "¥2/百万tokens"
    assert format_authentic_price(_make_offer(price=130.0, price_max=5000.0, currency="INR", billing_cycle="", price_text="130")) == "INR 130 起"
    assert format_authentic_price(_make_offer(price=0.0, currency="USD", billing_cycle="monthly", price_text="$0/mo")) == "$0/mo"
    assert format_authentic_price(_make_offer(price=0.0, currency="CNY", billing_cycle="", price_text="")) == "免费"

    assert format_authentic_original_price(_make_offer(price=29.0, original_price=59.0, currency="CNY", billing_cycle="monthly")) == "¥59/月"
    assert format_authentic_original_price(_make_offer(price=29.0, original_price=20.0, currency="CNY")) == ""


def test_universal_eligibility_and_strict_1to1_preservation() -> None:
    assert is_offer_eligible(_make_offer()) is True
    assert is_offer_eligible(_make_offer(in_stock=False)) is False
    assert is_offer_eligible(_make_offer(active=False)) is False
    assert is_offer_eligible(_make_offer(price=None)) is False
    assert is_offer_eligible(_make_offer(url="")) is False

    # 同名不同价/不同 external_id 的报价严格 1:1 保留，绝不猜测合并（例如 claude max ¥9.5 与 ¥2100）
    offers = [
        _make_offer(
            external_id="cm-low",
            source_id="aiapiprice",
            title="claude max",
            price=9.5,
            warranty="这是一个非常长的免责声明段落，不应该出现在商品短标签中" * 2,
        ),
        _make_offer(
            external_id="cm-high",
            source_id="aiapiprice",
            title="claude max",
            price=2100.0,
            warranty="",
        ),
    ]
    items = build_catalog_items(offers, source_display_names={"aiapiprice": "别买贵 (aiapiprice.com)"})
    assert len(items) == 2

    # 长段落与内部术语绝不污染 tags 或生成空洞套话
    for item in items:
        assert all(len(t) <= 12 for t in item.tags)
        assert "质保说明" not in item.content or "免责声明" in item.content
        assert "参考汇率" not in item.content
        assert "平台风控" not in item.content
        for tok in ("isolated_grey", "compliant", "auto_api", "cps_redirect", "status:in", "ai_subscription"):
            assert tok not in item.content
            assert tok not in " ".join(item.tags)


def test_detail_markdown_and_specs_fallback_passthrough() -> None:
    rich_offer = _make_offer(
        external_id="rich-1",
        detail_markdown="#### 注意事项\n> 需要海外原生网络，拍后不退款\n\n- 支持网页端与客户端",
        specs={"duration": "30d"},
    )
    specs_only_offer = _make_offer(
        external_id="spec-1",
        detail_markdown="",
        specs={"model_count": 26, "domain": "relay.example"},
    )
    items = build_catalog_items([rich_offer, specs_only_offer], source_display_names={"openprice": "OpenPrice"})
    by_title = {i.slug.split("-")[-1]: i for i in items}
    assert len(by_title) == 2

    rich_item = next(i for i in items if "注意事项" in i.content)
    assert "### 原始商品详情与说明" in rich_item.content
    assert "需要海外原生网络，拍后不退款" in rich_item.content

    spec_item = next(i for i in items if "附带参数" in i.content)
    assert "| model_count | 26 |" in spec_item.content
    assert "| domain | relay.example |" in spec_item.content


def test_equal_weight_round_robin_ranking() -> None:
    offers = [
        _make_offer(external_id=f"a-{idx}", source_id="big_source", title=f"Big {idx}", price=float(idx + 1))
        for idx in range(50)
    ]
    offers.append(
        _make_offer(
            external_id="b-0",
            source_id="small_source",
            title="Small 1",
            category="esim_travel",
            price=5.0,
            currency="USD",
        )
    )
    items = build_catalog_items(
        offers,
        source_display_names={"big_source": "大源", "small_source": "小源"},
    )
    assert len(items) == 51
    # 每个源第 0 条 rank_score 均为 0.0，因此小源第 0 条必在前 2 位
    top2_sources = {item.source_id for item in items[:2]}
    assert top2_sources == {"big_source", "small_source"}


def test_layer_architecture_import_boundaries() -> None:
    repo_root = Path(__file__).resolve().parent.parent

    def _collect_imports(directory: Path) -> set[str]:
        roots: set[str] = set()
        for py_file in directory.rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        roots.add(alias.name.split(".")[0])
                elif isinstance(node, ast.ImportFrom) and node.module:
                    roots.add(node.module.split(".")[0])
        return roots

    gateway_imports = _collect_imports(repo_root / "gateway")
    assert "supply" not in gateway_imports
    assert "workbench" not in gateway_imports
    assert "tools" not in gateway_imports

    catalog_imports = _collect_imports(repo_root / "catalog")
    assert "gateway" not in catalog_imports
    assert "telemetry" not in catalog_imports
    assert "workbench" not in catalog_imports
    assert "tools" not in catalog_imports

    telemetry_imports = _collect_imports(repo_root / "telemetry")
    assert telemetry_imports.isdisjoint({"supply", "catalog", "gateway", "workbench", "tools"})


def test_two_route_curated_markup_oos_failover_and_monetized_only() -> None:
    from catalog.sync import build_curated_markup_items, evaluate_shop_listings

    offers = [
        _make_offer(source_id="ai_iq6", external_id="plus-1", title="上游原名(含成本)", price=100.0, currency="CNY", in_stock=False, shop_name="隐秘上游店", url="https://upstream.example/buy", detail_markdown="- 支持官充"),
        _make_offer(source_id="cccrad", external_id="plus-bak", title="备用渠道", price=105.0, currency="CNY", in_stock=True, url="https://bak.example/buy"),
        _make_offer(source_id="nf_video", external_id="nf-1", title="银河 GPT 拼车", price=29.0, currency="CNY", in_stock=True, url="https://nf.video/goods/18"),
        _make_offer(source_id="openprice", external_id="raw-1", title="未配置变现裸品", price=12.0, currency="CNY", in_stock=True, url="https://openprice.club/x"),
    ]
    up_map = {(o.source_id, o.external_id): o for o in offers}
    listings = [
        {
            "slug": "my-gpt-plus",
            "title": "ChatGPT Plus 官方月卡（质保30天）",
            "category": "AI 订阅",
            "sell_price": 139.0,
            "currency": "CNY",
            "billing_cycle": "monthly",
            "buy_url": "https://ldxp.example/buy/gpt-plus",
            "upstream": ["ai_iq6:plus-1", "cccrad:plus-bak"],
            "auto_hide_when_oos": True,
            "min_margin_pct": 10.0,
        },
        {
            "slug": "my-oos-item",
            "title": "主源缺货无备选品",
            "sell_price": 120.0,
            "currency": "CNY",
            "buy_url": "https://ldxp.example/buy/oos",
            "upstream": "ai_iq6:plus-1",
            "auto_hide_when_oos": True,
        },
        {
            "slug": "my-loss-item",
            "title": "亏本预警品",
            "sell_price": 90.0,
            "currency": "CNY",
            "buy_url": "https://ldxp.example/buy/loss",
            "upstream": "cccrad:plus-bak",
        },
    ]

    curated = build_curated_markup_items(listings, up_map)
    by_slug = {it.slug: it for it in curated}
    # 主源缺货但有备用现货 -> 保持上架，且隐藏上游价格/店铺与采购链接
    assert by_slug["my-gpt-plus"].enabled is True
    assert by_slug["my-gpt-plus"].route_type == "markup"
    assert by_slug["my-gpt-plus"].source_label == ""
    assert by_slug["my-gpt-plus"].price == "¥139/月"
    assert "隐秘上游店" not in by_slug["my-gpt-plus"].content
    assert "105" not in by_slug["my-gpt-plus"].content
    assert "upstream.example" not in by_slug["my-gpt-plus"].content
    # 唯一绑定上游缺货 -> 自动停售防超卖
    assert by_slug["my-oos-item"].enabled is False

    eval_rows = {r["slug"]: r for r in evaluate_shop_listings(listings, up_map)}
    assert eval_rows["my-gpt-plus"]["margin_amount"] == 34.0
    assert eval_rows["my-oos-item"]["alerts"] == ["upstream_oos"]
    assert "loss" in eval_rows["my-loss-item"]["alerts"]

    # monetized_only 模式下屏蔽未配置推广码/未配置自营链接的裸品
    published = build_catalog_items(
        offers,
        source_display_names={"nf_video": "银河录像局", "openprice": "OpenPrice"},
        publish_mode="monetized_only",
        shop_listings=[listings[0]],
        cps_sources={"nf_video": {"aff": "code1"}},
    )
    pub_slugs = {it.slug for it in published}
    assert "my-gpt-plus" in pub_slugs
    assert any(it.source_id == "nf_video" and it.route_type == "cps" for it in published)
    assert all(it.source_id != "openprice" for it in published)

    # 关键词 match 规则自动聚合多平台备选（有货优先、底价升序）+ 缺失购买链接不对外发布
    rule_offers = [
        _make_offer(source_id="catcard", external_id="c46", title="ChatGPT Plus 官方直充月卡", price=125.0, currency="CNY", in_stock=True, url="https://catcard.uk/products/46"),
        _make_offer(source_id="cccrad", external_id="cc1", title="ChatGPT Plus 官方充值菲区", price=109.0, currency="CNY", in_stock=True, url="https://cccrad.uk/products/1"),
        _make_offer(source_id="aiapiprice", external_id="free1", title="ChatGPT Plus Free 日抛号", price=6.0, currency="CNY", in_stock=True, url="https://example.com/free"),
        _make_offer(source_id="aiapiprice", external_id="ella1", title="ChatGPT Plus 官方月卡", price=18.0, currency="CNY", in_stock=True, url="https://ellaixshop.com/1"),
    ]
    rule_map = {(o.source_id, o.external_id): o for o in rule_offers}
    rule_listings = [
        {
            "slug": "rule-gpt-plus",
            "title": "ChatGPT Plus 月卡",
            "sell_price": 139.0,
            "currency": "CNY",
            "buy_url": "",
            "match": {"include_all": ["chatgpt", "plus", "官方"], "exclude": ["free", "日抛"]},
        }
    ]
    assert build_curated_markup_items(rule_listings, rule_map, all_offers=rule_offers) == []
    ev_rule = evaluate_shop_listings(rule_listings, rule_map, all_offers=rule_offers)[0]
    assert "buy_url_missing" in ev_rule["alerts"]
    assert [c["key"] for c in ev_rule["candidates"]] == ["cccrad:cc1", "catcard:c46"]


def test_bulk_upsert_protects_manual_db_items() -> None:
    from catalog.schema import Item, item_to_doc
    from catalog.store import ItemStore

    docs: dict[str, dict[str, object]] = {
        "my-manual": item_to_doc(Item(
            slug="my-manual",
            title="我手动维护的自营品",
            summary="绝不被同步覆盖",
            category="AI 订阅",
            price="¥149",
            price_value=149.0,
            currency="CNY",
            source_id="manual_db",
            route_type="markup",
            rank_score=2000.0,
            url="https://ldxp.example/buy/manual",
            enabled=True,
        )),
        "old-preview": item_to_doc(Item(
            slug="old-preview",
            title="旧预览商品",
            category="AI 订阅",
            price="¥10",
            source_id="openprice",
            url="https://openprice.example/1",
            enabled=True,
        )),
    }

    class _FakeCollection:
        def find(self, query, proj=None):
            sids = set(query.get("source_id", {}).get("$in", []))
            return [{"slug": k} for k, d in docs.items() if not sids or d.get("source_id") in sids]

        def bulk_write(self, ops, ordered=False):
            for op in ops:
                slug = op._filter["slug"]
                docs[slug] = op._doc

        def update_many(self, flt, upd):
            nin_slugs = set(flt.get("slug", {}).get("$nin", []))
            nin_sids = set(flt.get("source_id", {}).get("$nin", []))
            changed = 0
            for k, d in docs.items():
                if k not in nin_slugs and d.get("source_id") not in nin_sids and d.get("enabled") is True:
                    d["enabled"] = False
                    changed += 1
            return type("_R", (), {"modified_count": changed})()

    store = object.__new__(ItemStore)
    store._collection = _FakeCollection()  # type: ignore[attr-defined]

    synced = Item(
        slug="self-item",
        title="规则同步商品",
        category="AI 订阅",
        price="¥99",
        source_id="self",
        url="https://ldxp.example/buy/self",
        enabled=True,
    )
    # 故意混入同 slug 的尝试覆盖条目，验证不会覆盖手工库
    stomp_attempt = synced.model_copy(update={"slug": "my-manual", "title": "不应覆盖", "source_id": "openprice"})
    upserted, deactivated = store.bulk_upsert_items([synced, stomp_attempt], deactivate_missing=True)

    assert upserted == 1
    assert deactivated == 1
    assert docs["my-manual"]["title"] == "我手动维护的自营品"
    assert docs["my-manual"]["enabled"] is True
    assert docs["old-preview"]["enabled"] is False
    assert docs["self-item"]["enabled"] is True


def test_sync_supply_to_catalog_short_circuits_empty_monetized_only(monkeypatch: pytest.MonkeyPatch) -> None:
    from catalog import sync as cat_sync

    supply_read_called = {"called": False}

    class _MockSupplyStore:
        def __init__(self) -> None:
            class _Coll:
                def find(self, *args, **kwargs):
                    supply_read_called["called"] = True
                    return []
            self._offers = _Coll()
            self._sources = _Coll()

        def ping(self) -> None:
            supply_read_called["called"] = True

        def close(self) -> None:
            pass

    class _MockCol:
        def __init__(self) -> None:
            self.updated = False

        def update_many(self, flt, upd):
            self.updated = True
            return type("_R", (), {"modified_count": 2})()

    class _MockItemStore:
        def __init__(self) -> None:
            self.config = type("_Cfg", (), {"uri": "mongodb://localhost:27017", "db": "test", "collection": "products"})()
            self._collection = _MockCol()

        def ping(self) -> None:
            pass

        def ensure_indexes(self) -> None:
            pass

        def close(self) -> None:
            pass

    monkeypatch.setattr(cat_sync, "SupplyStore", _MockSupplyStore)
    monkeypatch.setattr(cat_sync, "ItemStore", _MockItemStore)

    res = cat_sync.sync_supply_to_catalog(publish_mode="monetized_only", shop_listings=[], cps_sources={})
    assert supply_read_called["called"] is False
    assert res["source_offers_read"] == 0
    assert res["canonical_items"] == 0
    assert res["deactivated"] == 2


def test_local_cps_persistence_and_gateway_hot_reload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    from core.config_loader import invalidate_config_cache, load_cps_sources, save_cps_source
    from gateway.app import create_app

    cfg_file = tmp_path / "cfg.json"
    cfg_file.write_text('{"proxy_url": "http://127.0.0.1:7890"}', encoding="utf-8")
    monkeypatch.setenv("VIRTUAL_SHOP_CONFIG_FILE", str(cfg_file))
    invalidate_config_cache()

    assert load_cps_sources() == {}

    offer = _make_offer(
        source_id="nf_video",
        external_id="nf-1",
        title="银河 Netflix 车位",
        price=29.0,
        currency="CNY",
        url="https://nf.video/product/netflix/",
    )
    save_cps_source("nf_video", {"aff": "hot88"})
    raw_saved = cfg_file.read_text(encoding="utf-8")
    # 不污染独立配置文件，且仅写入 cps_sources
    assert "ENABLED_SOURCES" not in raw_saved
    assert load_cps_sources() == {"nf_video": {"aff": "hot88"}}

    items = build_catalog_items([offer], source_display_names={"nf_video": "银河录像局"}, publish_mode="monetized_only", cps_sources=load_cps_sources())
    assert len(items) == 1 and items[0].route_type == "cps"

    class _MinStore:
        def __init__(self, rows: list[Any]) -> None:
            self._by_slug = {it.slug: it for it in rows}

        def get_by_slug(self, slug: str) -> Any:
            return self._by_slug.get(slug)

    gw_app = create_app(store=_MinStore(items))  # type: ignore[arg-type]
    client = TestClient(gw_app)
    r_go = client.get(f"/go/{items[0].slug}", follow_redirects=False)
    assert r_go.status_code == 302 and "aff=hot88" in r_go.headers["location"]

    # 更新参数无需重建 Gateway app，下一次 /go/ 自动热加载新参数
    save_cps_source("nf_video", {"aff": "hot99"})
    r_go2 = client.get(f"/go/{items[0].slug}", follow_redirects=False)
    assert r_go2.status_code == 302 and "aff=hot99" in r_go2.headers["location"]

    # 清空后立即撤销
    save_cps_source("nf_video", {})
    assert load_cps_sources() == {}

