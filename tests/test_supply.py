# -*- coding: utf-8 -*-
"""Layer 1 (supply) 离线单元测试：契约校验、WAF识别、协议解析、故障隔离与架构边界检查。"""
from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any, Optional

import pytest
from pydantic import ValidationError

from core.paths import PROJECT_ROOT
from supply.adapters import build_default_registry
from supply.adapters.sec1_radar_cardnets import AiApiPriceAdapter, OpenPriceAdapter, _infer_ai_or_digital_cat
from supply.adapters.sec5_ai_compute_stream import GoingBusAdapter, NfVideoAdapter
from supply.adapters.sec6_cloud_proxy_sms import (
    AiraloAdapter,
    FiveSimAdapter,
    GrizzlySmsAdapter,
    PorkbunAdapter,
    VultrAdapter,
    _parse_bwh,
    _parse_gogetssl,
)
from supply.adapters.sec7_gaming_gift_apis import BitrefillAdapter, EldoradoAdapter
from supply.base import BaseSourceAdapter, html_to_markdown, parse_price_and_currency
from supply.http_client import HttpResponse, decode_html_bytes, detect_challenge, is_benign_spa_shell
from supply.protocols.acg_faka import AcgFakaAdapter, infer_acg_category
from supply.protocols.html_catalog import extract_generic_pricing_cards
from supply.protocols.shopify import ShopifyProductsAdapter
from supply.quality_filter import filter_competitive_offers
from supply.registry import set_source_enabled
from supply.runner import run_ingestion
from supply.schema import FetchStatus, RunSummary, SourceFetchResult, SourceMeta, SourceStatusRecord, SupplyOffer


class _StubHttpClient:
    """按 URL 前缀或精确路径返回预设 HttpResponse 的纯离线客户端。"""

    def __init__(self, routes: dict[str, HttpResponse]) -> None:
        self._routes = routes

    def get(self, url: str, **kwargs: Any) -> HttpResponse:
        params = kwargs.get("params") or {}
        if params:
            qs = "&".join(f"{k}={v}" for k, v in params.items())
            full = f"{url}?{qs}"
            if full in self._routes:
                return self._routes[full]
        if url in self._routes:
            return self._routes[url]
        for key, resp in self._routes.items():
            if url.startswith(key):
                return resp
        return HttpResponse(url=url, status_code=404, text="Not Found")

    def post(self, url: str, **kwargs: Any) -> HttpResponse:
        return self.get(url, **kwargs)

    def close(self) -> None:
        pass


class _FakeSupplyStore:
    """内存 SupplyStore 替身（离线测试故障隔离与上下线语义）。"""

    def __init__(self, initial_offers: Optional[dict[tuple[str, str], dict[str, Any]]] = None) -> None:
        self.offers: dict[tuple[str, str], dict[str, Any]] = dict(initial_offers or {})
        self.sources: dict[str, SourceStatusRecord] = {}
        self.runs: list[RunSummary] = []

    def ping(self) -> None:
        pass

    def ensure_indexes(self) -> None:
        pass

    def upsert_offers(
        self,
        source_id: str,
        offers: list[SupplyOffer],
        *,
        deactivate_missing: bool = False,
    ) -> tuple[int, int]:
        keep: set[str] = set()
        for o in offers:
            keep.add(o.external_id)
            self.offers[(source_id, o.external_id)] = o.model_dump(mode="python")
        deactivated = 0
        if deactivate_missing:
            for (sid, eid), doc in self.offers.items():
                if sid == source_id and doc.get("active") and eid not in keep:
                    doc["active"] = False
                    deactivated += 1
        return (len(keep), deactivated)

    def count_active_offers(self, source_id: str) -> int:
        return sum(1 for (sid, _), doc in self.offers.items() if sid == source_id and doc.get("active"))

    def save_source_status(self, record: SourceStatusRecord) -> None:
        self.sources[record.source_id] = record

    def save_run_summary(self, summary: RunSummary) -> None:
        self.runs.append(summary)


def test_schema_validation_and_price_parser() -> None:
    offer = SupplyOffer(
        source_id="openprice",
        external_id="gpt_plus",
        title="  GPT Plus  ",
        fetched_at="2026-12-02T00:00:00+00:00",
    )
    assert offer.price is None
    assert offer.in_stock is None
    assert offer.currency == ""
    assert offer.title == "GPT Plus"

    with pytest.raises(ValidationError):
        SupplyOffer(source_id="Bad-Id!", external_id="1", title="X", fetched_at="2026-12-02T00:00:00+00:00")

    with pytest.raises(ValidationError):
        SupplyOffer(
            source_id="openprice",
            external_id="1",
            title="X",
            fetched_at="2026-12-02T00:00:00+00:00",
            url="javascript:alert(1)",
        )

    # 裸数字默认不猜币种（防把“生活常用 17”误判成 17 元），且无价格时不把整段原文塞进 price_text
    p, pmax, cur, ptxt = parse_price_and_currency("生活常用 17", default_currency="CNY")
    assert p is None and cur == "" and ptxt == ""

    # 明确人民币/美元区间正常解析，且 price_text 只保留精确价格片段
    p2, pmax2, cur2, ptxt2 = parse_price_and_currency("限免优惠 €5 - €1000 每张", default_currency="EUR")
    assert p2 == 5.0 and pmax2 == 1000.0 and cur2 == "EUR" and ptxt2 == "€5 - €1000"


def test_challenge_detection_and_gb2312_decoding() -> None:
    assert detect_challenge(403, {}, "<title>Just a moment...</title><script>cf_chl_opt</script>").blocker_type == "cloudflare_challenge"
    assert detect_challenge(521, {}, "<html><body><script>fv(38)</script></body></html>").blocker_type == "js_waf_521"
    assert detect_challenge(200, {}, "<script>var N='abc',K=[0x428a2f98,0x71374491];</script>").blocker_type == "js_pow_challenge"
    assert detect_challenge(403, {}, "<html>ddos-guard</html>").blocker_type == "ddos_guard"
    assert detect_challenge(200, {}, "<html><head><title>Normal</title></head><body>" + ("x" * 5000) + "</body></html>").blocked is False

    spa_ok = HttpResponse(url="https://x.test", status_code=200, text='<html><body><div id="app"></div><script type="module" src="/app.js"></script></body></html>')
    assert is_benign_spa_shell(spa_ok) is True

    gb_bytes = "西部数码域名价格".encode("gb18030")
    assert "西部数码" in decode_html_bytes(gb_bytes, {"Content-Type": "text/html; charset=gb2312"})


def test_generic_pricing_rejects_free_trial_and_faq_noise() -> None:
    adapter = VultrAdapter()
    noisy_html = """
    <section class="pricing"><h3>Frequently asked questions</h3><p>Free trial available, $0 setup.</p></section>
    <div class="plan-card"><h3>Starter Plan</h3><p>$19 / month</p><ul><li>100GB 带宽</li><li>支持 API 调用</li></ul></div>
    """
    offers = extract_generic_pricing_cards(adapter, noisy_html, page_url="https://example.com/pricing", category="software")
    assert len(offers) == 1
    assert "Starter Plan" in offers[0].title
    assert offers[0].price == 19.0
    assert "- 100GB 带宽" in offers[0].detail_markdown
    assert "- 支持 API 调用" in offers[0].detail_markdown


def test_html_to_markdown_preserves_rich_details_and_sanitizes() -> None:
    raw = """
    <div>
      <h3>购买前必看</h3>
      <attention>请注意：虚拟商品{{unrendered}}一经发货不支持退款</attention>
      <ul><li>步骤一：打开 <a href="/guide">使用教程</a></li><li>步骤二：填入 Token</li></ul>
      <table><tr><th>套餐</th><th>时长</th></tr><tr><td>Plus</td><td>30天</td></tr></table>
      <img src="/assets/preview.png" alt="预览图" />
      <img src="javascript:alert(1)" alt="坏图" />
      <script>alert('xss')</script>
    </div>
    """
    md = html_to_markdown(raw, base_url="https://shop.example.com")
    assert "#### 购买前必看" in md
    assert "> 请注意：虚拟商品一经发货不支持退款" in md
    assert "{{unrendered}}" not in md
    assert "[使用教程](https://shop.example.com/guide)" in md
    assert "| 套餐 | 时长 |" in md
    assert "![预览图](https://shop.example.com/assets/preview.png)" in md
    assert "javascript:alert" not in md
    assert "xss" not in md

    long_html = "<p>" + ("A" * 500) + "</p>"
    assert len(html_to_markdown(long_html, max_len=120)) <= 120


def test_acg_faka_and_shopify_adapters_offline() -> None:
    acg = AcgFakaAdapter(
        SourceMeta(
            source_id="test_acg",
            display_name="Test ACG",
            section=1,
            section_name="Test",
            homepage="https://acg.example",
            monetization_mode="resale_manual",
            compliance_zone="isolated_grey",
        ),
        base_url="https://acg.example",
    )
    stub = _StubHttpClient({
        "https://acg.example/user/api/index/data": HttpResponse(
            url="https://acg.example/user/api/index/data",
            status_code=200,
            text=json.dumps({"code": 200, "data": [{"id": 56, "name": "今日推荐"}, {"id": 13, "name": "谷歌"}]}),
        ),
        "https://acg.example/user/api/index/commodity?category_id=56": HttpResponse(
            url="https://acg.example/user/api/index/commodity?category_id=56",
            status_code=200,
            text=json.dumps({"code": 200, "data": [{"id": 513, "name": "Gemini Pro 1个月", "price": 40, "stock_state": 4, "stock": "充足", "delivery_way": 0}]}),
        ),
        "https://acg.example/user/api/index/commodity?category_id=13": HttpResponse(
            url="https://acg.example/user/api/index/commodity?category_id=13",
            status_code=200,
            text=json.dumps({"code": 200, "data": [{"id": 513, "name": "Gemini Pro 1个月", "price": 40, "stock_state": 4, "stock": "充足", "delivery_way": 0, "category": {"id": 13, "name": "谷歌"}}]}),
        ),
        "https://acg.example/user/api/index/commodityDetail?commodityId=513": HttpResponse(
            url="https://acg.example/user/api/index/commodityDetail?commodityId=513",
            status_code=200,
            text=json.dumps({
                "code": 200,
                "data": {
                    "id": 513,
                    "description": "<p><strong>卡密格式：</strong>邮箱----密码----2FA</p><p>禁止国内直连</p>",
                    "leave_message": "请填写接收邮箱",
                },
            }),
        ),
    })
    res = acg.fetch(stub, {})  # type: ignore[arg-type]
    assert res.status == FetchStatus.OK
    assert len(res.offers) == 1  # 已按商品 id 去重
    assert res.offers[0].raw_category == "谷歌"
    assert res.offers[0].price == 40.0
    assert res.offers[0].delivery_mode == "auto_card"
    assert "卡密格式：" in res.offers[0].detail_markdown
    assert "禁止国内直连" in res.offers[0].detail_markdown
    assert "请填写接收邮箱" in res.offers[0].detail_markdown

    shop = ShopifyProductsAdapter(
        SourceMeta(
            source_id="test_shop",
            display_name="Test Shop",
            section=4,
            section_name="PLR",
            homepage="https://plr.example",
            monetization_mode="buyout_plr",
            compliance_zone="compliant",
        ),
        base_url="https://plr.example",
    )
    long_body = "<p>Full PLR License Included.</p><ul><li>Commercial Use</li><li>" + ("Feature details. " * 30) + "</li></ul>"
    shop_stub = _StubHttpClient({
        "https://plr.example/cart.js": HttpResponse(url="https://plr.example/cart.js", status_code=200, text='{"currency":"USD"}'),
        "https://plr.example/products.json": HttpResponse(
            url="https://plr.example/products.json",
            status_code=200,
            text=json.dumps({
                "products": [{
                    "id": 99,
                    "title": "PLR Pack",
                    "handle": "plr-pack",
                    "body_html": long_body,
                    "variants": [
                        {"title": "Standard", "price": "19.00", "available": True},
                        {"title": "Agency", "price": "29.00", "available": True},
                    ],
                }]
            }),
        ),
    })
    sres = shop.fetch(shop_stub, {})  # type: ignore[arg-type]
    assert sres.status == FetchStatus.OK
    assert len(sres.offers) == 1
    assert sres.offers[0].price == 19.0
    assert sres.offers[0].price_max == 29.0
    assert sres.offers[0].currency == "USD"
    assert len(sres.offers[0].detail_markdown) > 500
    assert "可选规格与价格" in sres.offers[0].detail_markdown
    assert "Agency" in sres.offers[0].detail_markdown


def test_structured_api_adapters_offline() -> None:
    vultr_res = VultrAdapter().fetch(
        _StubHttpClient({
            "https://api.vultr.com/v2/plans": HttpResponse(
                url="https://api.vultr.com/v2/plans",
                status_code=200,
                text=json.dumps({"plans": [{"id": "vc2-1c-1gb", "vcpu_count": 1, "ram": 1024, "disk": 25, "monthly_cost": 5, "locations": ["nrt"]}]}),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert vultr_res.status == FetchStatus.OK and vultr_res.offers[0].price == 5.0

    pork_res = PorkbunAdapter().fetch(
        _StubHttpClient({
            "https://api.porkbun.com/api/json/v3/pricing/get": HttpResponse(
                url="https://api.porkbun.com/api/json/v3/pricing/get",
                status_code=200,
                text=json.dumps({
                    "status": "SUCCESS",
                    "pricing": {
                        "com": {"registration": "11.08", "renewal": "11.08", "transfer": "11.08"},
                        "web": {"registration": "0", "renewal": "0", "transfer": "0"},  # 未开放域应过滤
                    },
                }),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert pork_res.status == FetchStatus.OK and [o.external_id for o in pork_res.offers] == ["com"]

    fivesim_res = FiveSimAdapter().fetch(
        _StubHttpClient({
            "https://5sim.net/v1/guest/prices": HttpResponse(
                url="https://5sim.net/v1/guest/prices",
                status_code=200,
                text=json.dumps({
                    "usa": {
                        "openai": {
                            "virtual1": {"cost": 5.0, "count": 0},   # 应过滤零库存
                            "virtual2": {"cost": 12.5, "count": 20},
                            "virtual3": {"cost": 10.0, "count": 5},
                        }
                    }
                }),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert fivesim_res.status == FetchStatus.OK
    assert len(fivesim_res.offers) == 1
    assert fivesim_res.offers[0].price == 10.0
    assert fivesim_res.offers[0].currency == "USD"
    assert fivesim_res.offers[0].stock_count == 25

    grizzly_res = GrizzlySmsAdapter().fetch(
        _StubHttpClient({
            "https://api.grizzlysms.com/stubs/handler_api.php": HttpResponse(
                url="https://api.grizzlysms.com/stubs/handler_api.php",
                status_code=200,
                text=json.dumps({"16": {"oi": {"count": 100, "cost": 0.11}}}),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert grizzly_res.status == FetchStatus.OK
    assert grizzly_res.offers[0].currency == "USD" and grizzly_res.offers[0].price == 0.11

    bit_res = BitrefillAdapter().fetch(
        _StubHttpClient({
            "https://www.bitrefill.com/api/omni": HttpResponse(
                url="https://www.bitrefill.com/api/omni",
                status_code=200,
                text=json.dumps({"products": [{"_id": "steam_us", "name": "Steam US", "_priceRange": "5 - 100", "currency": "USD", "slug": "steam-us", "categories": ["gaming"]}]}),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert bit_res.status == FetchStatus.OK
    assert bit_res.offers[0].price == 5.0 and bit_res.offers[0].price_max == 100.0

    aiapi_res = AiApiPriceAdapter().fetch(
        _StubHttpClient({
            "https://aiapiprice.com/api/index.json": HttpResponse(
                url="https://aiapiprice.com/api/index.json",
                status_code=200,
                text=json.dumps({"sku_pages": {"gpt-plus": {"name": "ChatGPT Plus", "data_url": "https://aiapiprice.com/data/gpt-plus.json"}}}),
            ),
            "https://aiapiprice.com/data/gpt-plus.json": HttpResponse(
                url="https://aiapiprice.com/data/gpt-plus.json",
                status_code=200,
                text=json.dumps({"offers": [{"shop": "DemoShop", "raw": "Plus 30天", "price": 55.0, "status": "in", "warranty": "30天", "url": "https://shop.example/1"}]}),
            ),
            "https://aiapiprice.com/api/relays.json": HttpResponse(
                url="https://aiapiprice.com/api/relays.json",
                status_code=200,
                text=json.dumps({"stations": [{"station": "RelayA", "domain": "relaya.example", "topup_ratio": 7.3, "model_count": 50}]}),
            ),
        }),  # type: ignore[arg-type]
        {},
    )
    assert aiapi_res.status == FetchStatus.OK and len(aiapi_res.offers) == 2

    open_res = OpenPriceAdapter().fetch(
        _StubHttpClient({
            "https://openprice.club/md/index.md": HttpResponse(
                url="https://openprice.club/md/index.md",
                status_code=200,
                text="| 商品 | 最低价 | 是否有货 | 最低价店铺 | 有货报价 | 在卖店铺 | 比价页 |\n| --- | --- | --- | --- | --- | --- | --- |\n| GPT Plus | ¥11.80 | 有货 | 小熊 | 10/20 | 5 | — |\n",
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert open_res.status == FetchStatus.OK and open_res.offers[0].price == 11.8


def test_registry_filtering_and_config_toggle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_file = tmp_path / "test_config.json"
    cfg_file.write_text(json.dumps({"local_api_key": "keep-me"}), encoding="utf-8")
    monkeypatch.setenv("VIRTUAL_SHOP_CONFIG_FILE", str(cfg_file))

    reg = build_default_registry()
    all_items = reg.all_adapters()
    assert len(all_items) >= 190
    assert {a.meta.section for a in all_items} == {1, 2, 3, 4, 5, 6, 7}

    set_source_enabled("openprice", False)
    saved = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert saved["local_api_key"] == "keep-me"
    assert saved["supply"]["sources"]["openprice"]["enabled"] is False
    assert reg.is_enabled(reg.get("openprice")) is False  # type: ignore[arg-type]

    grey_only = reg.select(compliance_zone="isolated_grey", include_disabled=True)
    assert all(a.meta.compliance_zone == "isolated_grey" for a in grey_only)


def test_runner_fault_isolation_and_deactivation_safety() -> None:
    from supply.registry import AdapterRegistry

    class _CrashAdapter(BaseSourceAdapter):
        meta = SourceMeta(
            source_id="crash_src",
            display_name="Crash",
            section=1,
            section_name="S1",
            homepage="https://crash.example",
        )

        def fetch(self, client: Any, config: dict[str, Any]) -> SourceFetchResult:
            raise RuntimeError("boom")

    class _OkCompleteAdapter(BaseSourceAdapter):
        meta = SourceMeta(
            source_id="ok_src",
            display_name="OK",
            section=1,
            section_name="S1",
            homepage="https://ok.example",
        )

        def fetch(self, client: Any, config: dict[str, Any]) -> SourceFetchResult:
            return self.make_result(
                status=FetchStatus.OK,
                is_complete_snapshot=True,
                offers=[self.make_offer(external_id="new1", title="New Offer", price=10.0, currency="CNY")],
            )

    reg = AdapterRegistry()
    reg.register(_CrashAdapter())
    reg.register(_OkCompleteAdapter())

    store = _FakeSupplyStore(
        initial_offers={
            ("crash_src", "keep1"): {"source_id": "crash_src", "external_id": "keep1", "active": True},
            ("ok_src", "old_gone"): {"source_id": "ok_src", "external_id": "old_gone", "active": True},
        }
    )

    summary, _ = run_ingestion(reg, store, workers=1)  # type: ignore[arg-type]
    assert summary.counts_by_status == {"error": 1, "ok": 1}
    # 崩溃源绝不误杀历史数据；全量成功源精确下线失踪条目
    assert store.offers[("crash_src", "keep1")]["active"] is True
    assert store.offers[("ok_src", "old_gone")]["active"] is False
    assert store.offers[("ok_src", "new1")]["active"] is True


def test_supply_layer_import_boundaries() -> None:
    """严格架构检查：supply/ 严禁反向或横向导入 catalog / gateway / telemetry / tools。"""
    forbidden_roots = {"catalog", "gateway", "telemetry", "tools"}
    supply_dir = PROJECT_ROOT / "supply"
    for py_file in supply_dir.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden_roots, f"{py_file} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden_roots, f"{py_file} imports {node.module}"


def test_quality_filter_and_unlocked_adapters_offline() -> None:
    now = "2026-12-02T00:00:00+00:00"
    raw = [
        SupplyOffer(source_id="test", external_id="1", title="ChatGPT Plus 30天代充", price=55.0, currency="CNY", fetched_at=now),
        SupplyOffer(source_id="test", external_id="2", title="{{product.Name}}", price=2.0, currency="CNY", fetched_at=now),
        SupplyOffer(source_id="test", external_id="3", title="免费领取腾讯会员教程", price=0.01, currency="CNY", fetched_at=now),
        SupplyOffer(source_id="test", external_id="4", title="可口可乐 330ml 整箱", price=39.9, currency="CNY", fetched_at=now),
        SupplyOffer(source_id="test", external_id="5", title="瑞幸咖啡生椰拿铁券", price=9.9, currency="CNY", fetched_at=now),
        SupplyOffer(source_id="test", external_id="6", title="Amazon.de Germany", price=5.0, currency="EUR", fetched_at=now),
        SupplyOffer(source_id="test", external_id="7", title="无价测试", price=None, fetched_at=now),
        SupplyOffer(source_id="test", external_id="8", title="Steam Gift Card US", price=10.0, currency="USD", fetched_at=now),
    ]
    kept, dropped = filter_competitive_offers(raw)
    assert [o.external_id for o in kept] == ["1", "8"]
    assert dropped == 6

    # 测试解锁后的新适配器（nf_video 分->元折算、goingbus、airalo、eldorado、bwh、gogetssl）
    nf_res = NfVideoAdapter().fetch(
        _StubHttpClient({
            "https://nf.video/8081/api/applets/goods/get/homePage": HttpResponse(
                url="https://nf.video/8081/api/applets/goods/get/homePage",
                status_code=200,
                text=json.dumps({
                    "code": 10000,
                    "data": [{
                        "id": "18",
                        "title": "GPT Plus",
                        "price": "2900",
                        "months": 1,
                        "tags": "[]",
                        "payDesc": "购买前请确保网络正常，拍后不退",
                        "mobileTags": json.dumps([{"tit2": "网络要求", "tit1": "海外原生IP"}]),
                        "detail": "<p>支持 GPT-5 对话与画图</p>",
                    }],
                }),
            ),
            "https://nf.video/8081/api/applets/goods/get/categoryGoods": HttpResponse(
                url="https://nf.video/8081/api/applets/goods/get/categoryGoods",
                status_code=200,
                text=json.dumps({"code": 10000, "data": [{"id": "20", "title": "MagSafe 三合一无线充", "price": "19900"}]}),
            ),
        }),  # type: ignore[arg-type]
        {},
    )
    assert nf_res.status == FetchStatus.OK and len(nf_res.offers) == 1 and nf_res.offers[0].price == 29.0
    assert nf_res.offers[0].warranty == ""  # 购买须知段落不应混入 warranty 字段
    assert "购买前请确保网络正常" in nf_res.offers[0].detail_markdown
    assert "海外原生IP" in nf_res.offers[0].detail_markdown
    assert "支持 GPT-5 对话与画图" in nf_res.offers[0].detail_markdown

    # 词边界校验：避免 gmail/paid/video 等子串误判分类
    assert _infer_ai_or_digital_cat("Video Editor Paid") == "digital_goods"
    assert _infer_ai_or_digital_cat("Apple ID 美区") == "account_goods"
    assert infer_acg_category("Gmail 邮箱", "谷歌") == "account_goods"
    assert infer_acg_category("Canva Pro", "设计类AI") == "ai_subscription"

    gb_res = GoingBusAdapter().fetch(
        _StubHttpClient({
            "https://cn.goingbus.com/api/product/platforms/best/seller": HttpResponse(
                url="https://cn.goingbus.com/api/product/platforms/best/seller",
                status_code=200,
                text=json.dumps({
                    "data": [{
                        "id": 2,
                        "name": "Netflix",
                        "price": 29.99,
                        "pre_sale_tip": "需自备合规网络",
                        "after_sale_tip": "售出无售后",
                    }]
                }),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert gb_res.status == FetchStatus.OK and gb_res.offers[0].price == 29.99
    assert "需自备合规网络" in gb_res.offers[0].detail_markdown
    assert "售出无售后" in gb_res.offers[0].detail_markdown

    air_res = AiraloAdapter().fetch(
        _StubHttpClient({
            "https://www.airalo.com/api/v2/countries": HttpResponse(
                url="https://www.airalo.com/api/v2/countries",
                status_code=200,
                text=json.dumps([{"slug": "japan", "title": "Japan"}]),
            ),
            "https://www.airalo.com/api/v2/countries/japan": HttpResponse(
                url="https://www.airalo.com/api/v2/countries/japan",
                status_code=200,
                text=json.dumps({
                    "title": "Japan",
                    "packages": [{
                        "id": "8600",
                        "title": "1 GB - 7 days",
                        "price": 4,
                        "data": "1 GB",
                        "day": 7,
                        "short_info": "Data only eSIM",
                        "operator": {
                            "title": "Moshi Moshi",
                            "image": {"url": "https://cdn.airalo.com/op.png"},
                            "info": ["5G Softbank/KDDI"],
                            "networks": [{"network": "Softbank", "service_type": "5G"}],
                        },
                    }],
                }),
            ),
        }),  # type: ignore[arg-type]
        {},
    )
    assert air_res.status == FetchStatus.OK and air_res.offers[0].price == 4.0
    assert air_res.offers[0].cover == "https://cdn.airalo.com/op.png"
    assert "Data only eSIM" in air_res.offers[0].detail_markdown
    assert "5G Softbank/KDDI" in air_res.offers[0].detail_markdown

    eld_res = EldoradoAdapter().fetch(
        _StubHttpClient({
            "https://www.eldorado.gg/api/flexibleOffers": HttpResponse(
                url="https://www.eldorado.gg/api/flexibleOffers",
                status_code=200,
                text=json.dumps({
                    "results": [{
                        "offer": {
                            "id": "o1",
                            "offerTitle": "Rare Account",
                            "pricePerUnitInUSD": {"amount": 25.5},
                            "quantity": 1,
                            "description": "Full Access\nEmail changeable 90 days",
                            "guaranteedDeliveryTime": "Instant",
                        },
                        "user": {"username": "ProSeller"},
                    }]
                }),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert eld_res.status == FetchStatus.OK and eld_res.offers[0].price == 25.5
    assert "Email changeable 90 days" in eld_res.offers[0].detail_markdown
    assert "ProSeller" in eld_res.offers[0].detail_markdown

    bwh_offers = _parse_bwh(
        AiraloAdapter(),
        HttpResponse(url="https://bwh81.net/cart.php", status_code=200, text='<table><tr><td>40G KVM VPS SSD: 40GB</td><td class="pricing">$49.99 USD Monthly</td></tr></table>'),
        now,
    )
    assert len(bwh_offers) == 1 and bwh_offers[0].price == 49.99

    ssl_offers = _parse_gogetssl(
        AiraloAdapter(),
        HttpResponse(url="https://www.gogetssl.com/dv-ssl/", status_code=200, text='<table><tr><td>GoGetSSL Domain SSL</td><td>$24.00</td></tr></table>'),
        now,
    )
    assert len(ssl_offers) == 1 and ssl_offers[0].price == 24.0

    reg = build_default_registry()
    assert len(reg.select(value_tier="commodity_excluded", include_disabled=True)) >= 45
    assert all(a.meta.value_tier == "core_high_value" for a in reg.select(value_tier="core_high_value", include_disabled=True))
