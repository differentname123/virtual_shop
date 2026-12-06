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
from supply.adapters.sec1_radar_cardnets import (
    AiApiPriceAdapter,
    AppPriceLensAdapter,
    CatCardAdapter,
    OpenPriceAdapter,
    _infer_ai_or_digital_cat,
)
from supply.adapters.sec4_software_saas_plr import StackSocialAdapter
from supply.adapters.sec5_ai_compute_stream import (
    GamsGoAdapter,
    GoingBusAdapter,
    HappyApiAdapter,
    NfVideoAdapter,
    OpenRouterAdapter,
)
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
from supply.base import BaseSourceAdapter, html_to_markdown, normalize_delivery_mode, parse_price_and_currency
from supply.fulfillment import BATCH1_SOURCE_IDS, classify_workflow, get_auto_provider
from supply.http_client import HttpResponse, decode_html_bytes, detect_challenge, is_benign_spa_shell
from supply.protocols.acg_faka import AcgFakaAdapter, infer_acg_category
from supply.protocols.dujiao_next import DujiaoNextAdapter
from supply.protocols.html_catalog import extract_generic_pricing_cards
from supply.protocols.shopify import ShopifyProductsAdapter
from supply.registry import set_source_enabled
from supply.runner import generate_markdown_report, run_ingestion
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

    def deactivate_stale_offers(self, source_id: str, older_than_iso: str) -> int:
        deactivated = 0
        for (sid, _), doc in self.offers.items():
            if sid == source_id and doc.get("active") and str(doc.get("fetched_at") or "") < older_than_iso:
                doc["active"] = False
                deactivated += 1
        return deactivated

    def save_source_status(self, record: SourceStatusRecord) -> None:
        self.sources[record.source_id] = record

    def list_source_statuses(self) -> list[SourceStatusRecord]:
        return list(self.sources.values())

    def save_run_summary(self, summary: RunSummary) -> None:
        self.runs.append(summary)

    def list_recent_runs(self, *, limit: int = 20) -> list[RunSummary]:
        return list(reversed(self.runs))[:limit]

    def get_offer_stats(self) -> dict[str, Any]:
        active = [doc for doc in self.offers.values() if doc.get("active")]
        return {
            "total_active": len(active),
            "total_all": len(self.offers),
            "by_source": [],
            "by_category": [],
            "by_zone": [],
        }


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
    """严格架构检查：supply/ 严禁反向或横向导入 catalog / gateway / telemetry / workbench / tools。"""
    forbidden_roots = {"catalog", "gateway", "telemetry", "workbench", "tools"}
    supply_dir = PROJECT_ROOT / "supply"
    for py_file in supply_dir.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden_roots, f"{py_file} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden_roots, f"{py_file} imports {node.module}"


def test_unlocked_adapters_offline() -> None:
    now = "2026-12-02T00:00:00+00:00"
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


def test_batch1_uniform_normalization_new_adapters_and_auto_providers() -> None:
    # 1. 交付方式与工作流统一归一校验
    assert normalize_delivery_mode("成品号") == "auto_card"
    assert normalize_delivery_mode("卡密") == "auto_card"
    assert normalize_delivery_mode("代充") == "manual"
    assert normalize_delivery_mode("auto_api") == "auto_api"
    assert classify_workflow(source_id="fivesim", monetization_mode="resale_api") == "api_auto"
    assert classify_workflow(source_id="cccrad", monetization_mode="resale_manual") == "manual_relist"
    assert classify_workflow(source_id="nf_video", monetization_mode="cps_affiliate") == "cps_redirect"

    reg = build_default_registry()
    for sid in BATCH1_SOURCE_IDS:
        assert reg.get(sid) is not None, f"Batch 1 source missing: {sid}"

    # 2. DujiaoNextAdapter 离线契约与 HTML 详情提取
    dj = DujiaoNextAdapter(
        SourceMeta(
            source_id="cccrad",
            display_name="CC",
            section=1,
            section_name="S1",
            homepage="https://cc.example",
            monetization_mode="resale_manual",
            compliance_zone="isolated_grey",
        ),
        base_url="https://cc.example",
    )
    dj_res = dj.fetch(
        _StubHttpClient({
            "https://cc.example/api/v1/public/config": HttpResponse(
                url="https://cc.example/api/v1/public/config",
                status_code=200,
                text=json.dumps({"data": {"currency": "CNY"}}),
            ),
            "https://cc.example/api/v1/public/products": HttpResponse(
                url="https://cc.example/api/v1/public/products",
                status_code=200,
                text=json.dumps({
                    "data": [{
                        "id": 1,
                        "slug": "gpt-plus",
                        "title": {"zh-CN": "ChatGPT Plus 菲区官充"},
                        "description": {"zh-CN": "24h自助"},
                        "content": {"zh-CN": "<p>只质保30天订阅</p>"},
                        "fulfillment_type": "auto",
                        "category": {"name": {"zh-CN": "AI"}},
                        "skus": [{"sku_code": "M1", "price_amount": "109.0", "auto_stock_available": 5, "is_sold_out": False}],
                    }]
                }),
            ),
        }),  # type: ignore[arg-type]
        {},
    )
    assert dj_res.status == FetchStatus.OK and dj_res.offers[0].price == 109.0
    assert dj_res.offers[0].delivery_mode == "auto_card"
    assert dj_res.offers[0].stock_count == 5
    # Dujiao-Next 无独立质保字段，不从正文中用正则乱切，原文完整保留于 detail_markdown
    assert dj_res.offers[0].warranty == ""
    assert "只质保30天订阅" in dj_res.offers[0].detail_markdown

    # 3. CatCardAdapter + AppPriceLensAdapter
    cat_res = CatCardAdapter().fetch(
        _StubHttpClient({
            "https://catcard.uk/api/products": HttpResponse(
                url="https://catcard.uk/api/products",
                status_code=200,
                text=json.dumps([
                    {"id": 84, "name": "Claude 过KYC普号", "price": 90, "stock": 12, "description": "独享", "usage_guide": "<p>带教程</p>"},
                    {"id": 99, "name": "下架品", "price": 10, "supply_paused": True},
                ]),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert cat_res.status == FetchStatus.OK and len(cat_res.offers) == 1 and cat_res.offers[0].url == "https://catcard.uk/products/84"

    apl_res = AppPriceLensAdapter().fetch(
        _StubHttpClient({
            "https://apppricelens.com/apps": HttpResponse(
                url="https://apppricelens.com/apps",
                status_code=200,
                text='<a href="/app/game-1">Game Free Games </a><a href="/app/chatgpt-1">ChatGPT OpenAI Productivity</a>',
            ),
            "https://apppricelens.com/app/chatgpt-1": HttpResponse(
                url="https://apppricelens.com/app/chatgpt-1",
                status_code=200,
                text='<h1>ChatGPT</h1><table><tr><td>1</td><td>Indonesia</td><td>Rp75,000</td><td>$4.09</td><td>Lowest</td><td>Low</td></tr><tr><td>5</td><td>United States</td><td>$19.99</td><td>$19.99</td><td>US</td><td>Low</td></tr></table>',
            ),
        }),  # type: ignore[arg-type]
        {},
    )
    assert apl_res.status == FetchStatus.OK and len(apl_res.offers) == 1
    assert apl_res.offers[0].price == 4.09 and apl_res.offers[0].original_price == 19.99

    # 4. StackSocialAdapter + OpenRouterAdapter + HappyApiAdapter + GamsGoAdapter
    ss_payload = json.dumps({"slug": "office-2024", "name": "Office 2024 Pro Plus", "priceInCents": 3997, "retailPriceInCents": 24999})
    ss_escaped = json.dumps(f"10:{ss_payload}")[1:-1]
    ss_html = f'<script>self.__next_f.push([1,"{ss_escaped}"])</script>'
    ss_res = StackSocialAdapter().fetch(
        _StubHttpClient({"https://www.stacksocial.com": HttpResponse(url="https://www.stacksocial.com", status_code=200, text=ss_html)}),  # type: ignore[arg-type]
        {},
    )
    assert ss_res.status == FetchStatus.OK and ss_res.offers[0].price == 39.97 and ss_res.offers[0].original_price == 249.99

    or_res = OpenRouterAdapter().fetch(
        _StubHttpClient({
            "https://openrouter.ai/api/v1/models": HttpResponse(
                url="https://openrouter.ai/api/v1/models",
                status_code=200,
                text=json.dumps({"data": [{"id": "openai/gpt-4o-mini", "name": "GPT-4o mini", "pricing": {"prompt": "0.00000015", "completion": "0.0000006"}}]}),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert or_res.status == FetchStatus.OK and or_res.offers[0].price == 0.15 and or_res.offers[0].currency == "USD"

    hp_res = HappyApiAdapter().fetch(
        _StubHttpClient({
            "https://happyapi.org/api/status": HttpResponse(url="https://happyapi.org/api/status", status_code=200, text=json.dumps({"data": {"price": 0.2}})),
            "https://happyapi.org/api/pricing": HttpResponse(
                url="https://happyapi.org/api/pricing",
                status_code=200,
                text=json.dumps({"data": [{"model_name": "gpt-4o", "quota_type": 0, "model_ratio": 1.25, "completion_ratio": 4}]}),
            ),
        }),  # type: ignore[arg-type]
        {},
    )
    assert hp_res.status == FetchStatus.OK and hp_res.offers[0].price == 0.5 and hp_res.offers[0].currency == "CNY"

    nuxt_pool = [{"detailRoute": 1, "minPrice": 2, "displayCurrency": 3, "description": 4}, "chatgpt", "6416", "KRW(원)", ["官方 Plus 合租"]]
    gg_res = GamsGoAdapter().fetch(
        _StubHttpClient({"https://www.gamsgo.com/": HttpResponse(url="https://www.gamsgo.com/", status_code=200, text=f'<script id="__NUXT_DATA__">{json.dumps(nuxt_pool)}</script>')}),  # type: ignore[arg-type]
        {},
    )
    assert gg_res.status == FetchStatus.OK and gg_res.offers[0].price == 6416.0 and gg_res.offers[0].currency == "KRW"

    # 5. API 全自动统一服务接口校验（Fail-Closed 缺密钥 + dry_run 预览 + 真实模拟提货）
    zhy = get_auto_provider("zhanghaoya")
    assert zhy is not None
    stub_zhy = _StubHttpClient({
        "https://www.zhanghaoya.com/store/ga/account": HttpResponse(url="https://www.zhanghaoya.com/store/ga/account", status_code=200, text="user1@outlook.com----tok"),
    })
    assert zhy.execute(stub_zhy, {}, target="1142", dry_run=False).ok is False  # type: ignore[arg-type]
    ok_exec = zhy.execute(stub_zhy, {"extract_key": "k-demo"}, target="1142", dry_run=False)  # type: ignore[arg-type]
    assert ok_exec.ok is True and "user1@outlook.com" in ok_exec.payload["raw"]

    # 6. 代码内总配置 settings.py 与启用清单自洽校验（不依赖 CLI 或外部 JSON）
    import settings as app_settings
    from core.config_loader import load_config_dict

    for sid in app_settings.ENABLED_SOURCES:
        assert reg.get(sid) is not None, f"settings.ENABLED_SOURCES invalid id: {sid}"
    assert app_settings.PORT > 0
    assert isinstance(load_config_dict(), dict)

    # 7. 上游价格涨跌与库存异动计算（冷启动防刷屏 + 涨跌/缺货/下线 + 数量有界上限）
    from supply.store import compute_offer_events

    now_iso = "2026-12-02T00:00:00+00:00"
    new_list = [
        SupplyOffer(source_id="cccrad", external_id="p1", title="Plus 涨价", price=120.0, currency="CNY", in_stock=True, url="https://cc.example/1", fetched_at=now_iso),
        SupplyOffer(source_id="cccrad", external_id="p2", title="Pro 降价", price=90.0, currency="CNY", in_stock=False, url="https://cc.example/2", fetched_at=now_iso),
        SupplyOffer(source_id="cccrad", external_id="p3", title="Go 补货", price=30.0, currency="CNY", in_stock=True, url="https://cc.example/3", fetched_at=now_iso),
    ]
    assert compute_offer_events("cccrad", {}, new_list, []) == []
    old_map = {
        "p1": {"external_id": "p1", "title": "Plus", "price": 100.0, "currency": "CNY", "in_stock": True, "active": True},
        "p2": {"external_id": "p2", "title": "Pro", "price": 100.0, "currency": "CNY", "in_stock": True, "active": True},
        "p3": {"external_id": "p3", "title": "Go", "price": 30.0, "currency": "CNY", "in_stock": False, "active": True},
    }
    deactivated = [{"external_id": "gone1", "title": "停售品", "price": 50.0, "currency": "CNY", "in_stock": True, "url": "https://cc.example/g"}]
    evs = compute_offer_events("cccrad", old_map, new_list, deactivated)
    ev_types = [e["event_type"] for e in evs]
    assert ev_types == ["price_up", "price_down", "stock_out", "stock_back", "deactivated"]
    assert evs[0]["delta_pct"] == 20.0
    assert len(compute_offer_events("cccrad", old_map, new_list, deactivated, max_events=2)) == 2

    # 8. 统一“向下交付信息”契约测试（卡密库 + API实时 + 人工备选共用同一 Deliver 接口）
    from supply.fulfillment import (
        ApiRealtimeDeliveryProvider,
        CardPoolDeliveryProvider,
        DeliveryRequest,
        ManualGuideDeliveryProvider,
    )

    card_dp = CardPoolDeliveryProvider(slug="perplexity-1y", cards=["KEY-AAA", "KEY-BBB"], low_stock_threshold=1)
    assert card_dp.available_stock() == 2
    dry_d = card_dp.deliver(DeliveryRequest(slug="perplexity-1y", order_id="ord-1"), dry_run=True)
    assert dry_d.ok is True and dry_d.dry_run is True and card_dp.available_stock() == 2
    real_d1 = card_dp.deliver(DeliveryRequest(slug="perplexity-1y", order_id="ord-1"), dry_run=False)
    assert real_d1.ok is True and real_d1.delivered_items == ["KEY-AAA"] and real_d1.remaining_stock == 1 and real_d1.low_stock_alert is True
    # 同订单号重试保持严格幂等，不重复消费卡密
    real_d1_dup = card_dp.deliver(DeliveryRequest(slug="perplexity-1y", order_id="ord-1"), dry_run=False)
    assert real_d1_dup.delivered_items == ["KEY-AAA"] and card_dp.available_stock() == 1

    api_dp = ApiRealtimeDeliveryProvider(provider=zhy, target="1142", config={"extract_key": "k-demo"}, client=stub_zhy)
    assert api_dp.available_stock() is None
    api_res = api_dp.deliver(DeliveryRequest(slug="outlook", order_id="ord-2"), dry_run=False)
    assert api_res.ok is True and api_res.mode == "api_realtime" and "user1@outlook.com" in api_res.delivered_items[0]

    manual_dp = ManualGuideDeliveryProvider(candidates=[{"key": "cccrad:1", "currency": "CNY", "price": 109.0, "available": True, "url": "https://cc.example"}])
    m_res = manual_dp.deliver(DeliveryRequest(slug="gpt"), dry_run=False)
    assert m_res.ok is True and m_res.mode == "manual_guide" and "cccrad:1" in m_res.delivered_items[0]


def test_adapter_ground_truth_fixes_acg_catcard_aiapi() -> None:
    # 1. ACG-Faka 详情页校验：修复列表页旧价格(13 vs 26)、"即将售罄"误判无货、"可预定"误判无货以及 9999 说明占位价
    acg = AcgFakaAdapter(
        SourceMeta(
            source_id="zhanghao66",
            display_name="张号66",
            section=1,
            section_name="S1",
            homepage="https://zh.example",
        ),
        base_url="https://zh.example",
    )
    stub = _StubHttpClient({
        "https://zh.example/user/api/index/data": HttpResponse(
            url="https://zh.example/user/api/index/data",
            status_code=200,
            text=json.dumps({"data": [{"id": 13, "name": "谷歌"}]}),
        ),
        "https://zh.example/user/api/index/commodity?category_id=13": HttpResponse(
            url="https://zh.example/user/api/index/commodity?category_id=13",
            status_code=200,
            text=json.dumps({
                "data": [
                    {"id": 16, "name": "Gemini Pro 成品号", "price": 13, "stock": "已售罄", "stock_state": 0, "delivery_way": 0, "reservation_enabled": True},
                    {"id": 488, "name": "Gemini Ultra 成品号", "price": 200, "stock": "即将售罄", "stock_state": 0, "delivery_way": 0},
                    {"id": 152, "name": "GPT GO 官充", "price": 34, "stock": "已售罄", "stock_state": 0, "delivery_way": 0},
                ]
            }),
        ),
        "https://zh.example/user/api/index/commodityDetail?commodityId=16": HttpResponse(
            url="https://zh.example/user/api/index/commodityDetail?commodityId=16",
            status_code=200,
            text=json.dumps({
                "data": {
                    "id": 16,
                    "price": "26.00",
                    "stock": "已售罄",
                    "stock_raw": 0,
                    "stock_state": 0,
                    "reservation_enabled": True,
                    "reservation_notice": "可按预约顺序发出",
                    "share_url": "https://zh.example/item/16",
                    "config": {"category": {"随机成品质保首登": "26.00", "美国成品质保一个月": "58.00"}},
                }
            }),
        ),
        "https://zh.example/user/api/index/commodityDetail?commodityId=488": HttpResponse(
            url="https://zh.example/user/api/index/commodityDetail?commodityId=488",
            status_code=200,
            text=json.dumps({
                "data": {
                    "id": 488,
                    "price": "230.00",
                    "stock": "即将售罄",
                    "stock_raw": 2,
                    "stock_state": 1,
                    "reservation_enabled": False,
                    "config": {"category": {"5x成品": "230.00", "20x成品": "600.00"}},
                }
            }),
        ),
        "https://zh.example/user/api/index/commodityDetail?commodityId=152": HttpResponse(
            url="https://zh.example/user/api/index/commodityDetail?commodityId=152",
            status_code=200,
            text=json.dumps({
                "data": {
                    "id": 152,
                    "price": "30.00",
                    "stock": "已售罄",
                    "stock_raw": 0,
                    "stock_state": 0,
                    "reservation_enabled": False,
                    "config": {"category": {"卡充": "30.00", "iOS充": "36.00", "说明文字勿拍": "9999.00"}},
                }
            }),
        ),
    })
    res = acg.fetch(stub, {})  # type: ignore[arg-type]
    by_id = {o.external_id: o for o in res.offers}

    o16 = by_id["16"]
    assert o16.price == 26.0 and o16.price_max == 58.0
    assert o16.in_stock is True and "可预定" in o16.specs["stock_label"]
    assert o16.url == "https://zh.example/item/16"
    assert "随机成品质保首登" in o16.detail_markdown and "可按预约顺序发出" in o16.detail_markdown

    o488 = by_id["488"]
    assert o488.price == 230.0 and o488.price_max == 600.0
    assert o488.in_stock is True and o488.stock_count == 2 and o488.specs["stock_label"] == "即将售罄"

    o152 = by_id["152"]
    assert o152.price == 30.0 and o152.price_max == 36.0  # 剔除 9999 说明占位价
    assert o152.in_stock is False

    # 2. CatCard spec_group 完整规格区间 & 不猜交付方式
    cat_res = CatCardAdapter().fetch(
        _StubHttpClient({
            "https://catcard.uk/api/products": HttpResponse(
                url="https://catcard.uk/api/products",
                status_code=200,
                text=json.dumps([
                    {
                        "id": 62,
                        "name": "中转站额度",
                        "price": 1,
                        "stock": 266,
                        "warranty_info": "",
                        "catalog_type": "spec_group",
                        "spec_group": {
                            "specs": [
                                {"product_id": 62, "spec_name": "1刀", "price": 1, "stock": 58, "supply_paused": False},
                                {"product_id": 74, "spec_name": "1000刀", "price": 1000, "stock": 55, "supply_paused": False},
                            ]
                        },
                    }
                ]),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    c62 = cat_res.offers[0]
    assert c62.price == 1.0 and c62.price_max == 1000.0 and c62.delivery_mode == ""

    # 3. AiApiPrice 不凭标题关键词臆测交付方式，且 "未标注" 质保归为空
    aiapi_res = AiApiPriceAdapter().fetch(
        _StubHttpClient({
            "https://aiapiprice.com/api/index.json": HttpResponse(
                url="https://aiapiprice.com/api/index.json",
                status_code=200,
                text=json.dumps({"sku_pages": {"antigravity": {"name": "反重力", "data_url": "https://aiapiprice.com/data/antigravity.json"}}}),
            ),
            "https://aiapiprice.com/data/antigravity.json": HttpResponse(
                url="https://aiapiprice.com/data/antigravity.json",
                status_code=200,
                text=json.dumps({"offers": [{"shop": "Demo", "raw": "反重力 24小时自助代过", "price": 5.5, "status": "in", "warranty": "未标注", "url": "https://shop.example/1"}]}),
            ),
            "https://aiapiprice.com/api/relays.json": HttpResponse(url="https://aiapiprice.com/api/relays.json", status_code=200, text=json.dumps({"stations": []})),
        }),  # type: ignore[arg-type]
        {},
    )
    assert aiapi_res.offers[0].delivery_mode == "" and aiapi_res.offers[0].warranty == ""


def test_ingestion_monitoring_anomalies_logs_and_comparison_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from supply.registry import AdapterRegistry
    import core.paths as core_paths
    import supply.runner as runner_mod

    round_state = {"count": 12}

    class _DynamicAdapter(BaseSourceAdapter):
        meta = SourceMeta(
            source_id="dyn_src",
            display_name="动态波动源",
            section=1,
            section_name="S1",
            homepage="https://dyn.example",
        )

        def fetch(self, client: Any, config: dict[str, Any]) -> SourceFetchResult:
            n = round_state["count"]
            # 包含“咖啡/教程”等词也必须原样保留入库，不做擅自黑名单删除
            offers = [
                self.make_offer(external_id=f"item-{i}", title=f"商品 {i} 咖啡教程", price=10.0 + i, currency="CNY")
                for i in range(n)
            ]
            return self.make_result(status=FetchStatus.OK, is_complete_snapshot=True, offers=offers)

    class _BlockedAdapter(BaseSourceAdapter):
        meta = SourceMeta(
            source_id="blk_src",
            display_name="拦截源",
            section=1,
            section_name="S1",
            homepage="https://blk.example",
        )

        def fetch(self, client: Any, config: dict[str, Any]) -> SourceFetchResult:
            return self.make_result(
                status=FetchStatus.CHALLENGE_BLOCKED,
                http_status=403,
                blocker_type="waf_403",
                blocker_detail="Cloudflare challenge",
            )

    reg = AdapterRegistry()
    reg.register(_DynamicAdapter())
    reg.register(_BlockedAdapter())
    store = _FakeSupplyStore()

    monkeypatch.setattr(core_paths, "DEFAULT_LOG_DIR", tmp_path)
    monkeypatch.setattr(runner_mod, "DEFAULT_LOG_DIR", tmp_path)
    monkeypatch.delenv("VIRTUAL_SHOP_LOG_DIR", raising=False)
    monkeypatch.delenv("WEB_LOG_DIR", raising=False)

    # 第 1 轮：dyn_src 抓到 12 条（未丢弃任何含“咖啡教程”条目），blk_src 403 被记入异常
    s1, recs1 = run_ingestion(reg, store, workers=1)  # type: ignore[arg-type]
    r1_map = {r.source_id: r for r in recs1}
    assert r1_map["dyn_src"].fetched_count == 12
    assert r1_map["dyn_src"].anomalies == []
    assert any("403" in a for a in r1_map["blk_src"].anomalies)
    assert len(s1.anomalies) == 1

    # 第 2 轮：dyn_src 突发跌到 3 条（跌幅 > 50%），应触发数量骤降感知告警并记入日志与对比报告
    round_state["count"] = 3
    s2, recs2 = run_ingestion(reg, store, workers=1)  # type: ignore[arg-type]
    r2_map = {r.source_id: r for r in recs2}
    assert r2_map["dyn_src"].prev_fetched_count == 12
    assert r2_map["dyn_src"].delta_count == -9
    assert any("数量骤降" in a for a in r2_map["dyn_src"].anomalies)
    assert len(s2.anomalies) == 2

    log_txt = (tmp_path / "supply_sync.log").read_text(encoding="utf-8")
    assert "dyn_src" in log_txt and "数量骤降" in log_txt and "blk_src" in log_txt and "https://blk.example" in log_txt
    jsonl_lines = (tmp_path / "supply_runs.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(jsonl_lines) == 2

    report_path = tmp_path / "SOURCE_INGESTION_REPORT.md"
    generate_markdown_report(store, reg, report_path, enabled_sources=["dyn_src", "blk_src"])  # type: ignore[arg-type]
    md = report_path.read_text(encoding="utf-8")
    assert "## 二、数据源横向对比总表" in md
    assert "[动态波动源](https://dyn.example)" in md
    assert "数量骤降" in md
    assert "## 三、未成功拉取 / 异常拦截源头排查清单" in md
    assert "[拦截源](https://blk.example)" in md and "`https://blk.example`" in md


def test_html_parser_fallback_and_web_port_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    import supply.base as supply_base
    import run_web

    monkeypatch.setattr(supply_base, "_HTML_PARSER", "html.parser")
    soup = supply_base.parse_html_soup("<div class='item'><b>GPT Plus</b><span>¥26.0</span></div>")
    bold = soup.select_one("b")
    assert bold is not None and bold.get_text() == "GPT Plus"
    md = supply_base.html_to_markdown("<p>Hello <strong>World</strong></p><ul><li>A</li></ul>")
    assert "Hello **World**" in md and "- A" in md

    import socket
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    try:
        busy_port = srv.getsockname()[1]
        assert run_web._is_port_available("127.0.0.1", busy_port) is False
    finally:
        srv.close()
    assert run_web._is_port_available("127.0.0.1", busy_port) is True


def test_failure_tracking_stale_expiry_and_file_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import datetime, timedelta, timezone
    from core.runtime_io import CrossProcessFileLock, SyncLockBusyError, atomic_write_text
    from supply.registry import AdapterRegistry

    # 1. atomic_write_text & CrossProcessFileLock
    txt_file = tmp_path / "atomic_report.md"
    atomic_write_text(txt_file, "# Hello\nWorld\n")
    assert txt_file.read_text(encoding="utf-8") == "# Hello\nWorld\n"

    lock_path = tmp_path / ".sync.lock"
    lock1 = CrossProcessFileLock(lock_path, blocking=False)
    lock2 = CrossProcessFileLock(lock_path, blocking=False)
    with lock1:
        assert lock2.acquire(blocking=False) is False
        with pytest.raises(SyncLockBusyError):
            with lock2:
                pass
    assert lock2.acquire(blocking=False) is True
    lock2.release()

    # 2. Failure streak observability (never auto-skipped), stale expiry & recovery reset
    monkeypatch.setenv("VIRTUAL_SHOP_LOG_DIR", "-")
    calls = {"blk": 0}
    mode = {"recover": False}

    class _FlakyBlockAdapter(BaseSourceAdapter):
        meta = SourceMeta(
            source_id="flaky_blk",
            display_name="Flaky",
            section=1,
            section_name="S1",
            homepage="https://flaky.example",
        )

        def fetch(self, client: Any, config: dict[str, Any]) -> SourceFetchResult:
            calls["blk"] += 1
            if mode["recover"]:
                return self.make_result(
                    status=FetchStatus.OK,
                    is_complete_snapshot=True,
                    offers=[self.make_offer(external_id="x1", title="Recovered", price=9.9, currency="CNY")],
                )
            return self.make_result(
                status=FetchStatus.CHALLENGE_BLOCKED,
                http_status=403,
                blocker_type="cloudflare_challenge",
                blocker_detail="CF 403",
            )

    class _PartialSamplingAdapter(BaseSourceAdapter):
        meta = SourceMeta(
            source_id="sample_src",
            display_name="Sample",
            section=1,
            section_name="S1",
            homepage="https://sample.example",
        )

        def fetch(self, client: Any, config: dict[str, Any]) -> SourceFetchResult:
            return self.make_result(
                status=FetchStatus.OK,
                is_complete_snapshot=False,
                offers=[self.make_offer(external_id="fresh-1", title="Fresh", price=12.0, currency="USD")],
            )

    old_ts = (datetime.now(timezone.utc) - timedelta(hours=72)).replace(microsecond=0).isoformat()
    reg = AdapterRegistry()
    reg.register(_FlakyBlockAdapter())
    reg.register(_PartialSamplingAdapter())
    store = _FakeSupplyStore(
        initial_offers={
            ("sample_src", "zombie-old"): {
                "source_id": "sample_src",
                "external_id": "zombie-old",
                "active": True,
                "fetched_at": old_ts,
            }
        }
    )

    # Round 1: 1st block -> consecutive_failures=1, last_error_at set; sample_src expires 72h zombie
    _, recs1 = run_ingestion(reg, store, workers=1, stale_ttl_hours=48.0)  # type: ignore[arg-type]
    m1 = {r.source_id: r for r in recs1}
    assert calls["blk"] == 1
    assert m1["flaky_blk"].consecutive_failures == 1
    assert m1["flaky_blk"].last_error_at != ""
    assert m1["flaky_blk"].last_success_at == ""
    assert store.offers[("sample_src", "zombie-old")]["active"] is False
    assert m1["sample_src"].stale_deactivated_count == 1

    # Round 2: 2nd block -> consecutive_failures=2 (NOT skipped)
    _, recs2 = run_ingestion(reg, store, workers=1)  # type: ignore[arg-type]
    m2 = {r.source_id: r for r in recs2}
    assert calls["blk"] == 2 and m2["flaky_blk"].consecutive_failures == 2

    # Round 3: 3rd block -> still attempted normally (never skipped)
    _, recs3 = run_ingestion(reg, store, workers=1)  # type: ignore[arg-type]
    m3 = {r.source_id: r for r in recs3}
    assert calls["blk"] == 3
    assert m3["flaky_blk"].status == FetchStatus.CHALLENGE_BLOCKED
    assert m3["flaky_blk"].consecutive_failures == 3

    # Verify report renders pure failure tracking without cooldown
    report_path = tmp_path / "REPORT.md"
    generate_markdown_report(store, reg, report_path, enabled_sources=["flaky_blk", "sample_src"])  # type: ignore[arg-type]
    report_txt = report_path.read_text(encoding="utf-8")
    assert "通道健康" in report_txt and "最近失败" in report_txt and "冷却至" not in report_txt

    # Round 4: recovered -> resets failure count & updates last_success_at
    mode["recover"] = True
    _, recs4 = run_ingestion(reg, store, workers=1)  # type: ignore[arg-type]
    m4 = {r.source_id: r for r in recs4}
    assert calls["blk"] == 4 and m4["flaky_blk"].status == FetchStatus.OK
    assert m4["flaky_blk"].consecutive_failures == 0 and m4["flaky_blk"].last_success_at != ""


def test_layer1_adapter_completeness_and_deepinfra_offline() -> None:
    from supply.adapters.sec5_ai_compute_stream import DeepInfraAdapter

    # 1. DujiaoNext pagination: 2 pages full & page-2 failure partial
    dj = DujiaoNextAdapter(
        SourceMeta(source_id="dj_pg", display_name="DJ", section=1, section_name="S1", homepage="https://dj.example"),
        base_url="https://dj.example",
    )
    dj_full = dj.fetch(
        _StubHttpClient({
            "https://dj.example/api/v1/public/config": HttpResponse(url="https://dj.example/api/v1/public/config", status_code=200, text='{"data":{"currency":"CNY"}}'),
            "https://dj.example/api/v1/public/products?page=1&page_size=50": HttpResponse(
                url="https://dj.example/api/v1/public/products?page=1&page_size=50",
                status_code=200,
                text=json.dumps({"data": [{"id": 1, "title": {"zh-CN": "P1"}, "price_amount": "10"}], "pagination": {"page": 1, "total_page": 2}}),
            ),
            "https://dj.example/api/v1/public/products?page=2&page_size=50": HttpResponse(
                url="https://dj.example/api/v1/public/products?page=2&page_size=50",
                status_code=200,
                text=json.dumps({"data": [{"id": 2, "title": {"zh-CN": "P2"}, "price_amount": "20"}], "pagination": {"page": 2, "total_page": 2}}),
            ),
        }),  # type: ignore[arg-type]
        {},
    )
    assert dj_full.status == FetchStatus.OK and dj_full.is_complete_snapshot is True
    assert [o.external_id for o in dj_full.offers] == ["1", "2"]

    dj_part = dj.fetch(
        _StubHttpClient({
            "https://dj.example/api/v1/public/config": HttpResponse(url="https://dj.example/api/v1/public/config", status_code=200, text='{"data":{"currency":"CNY"}}'),
            "https://dj.example/api/v1/public/products?page=1&page_size=50": HttpResponse(
                url="https://dj.example/api/v1/public/products?page=1&page_size=50",
                status_code=200,
                text=json.dumps({"data": [{"id": 1, "title": {"zh-CN": "P1"}, "price_amount": "10"}], "pagination": {"page": 1, "total_page": 2}}),
            ),
            "https://dj.example/api/v1/public/products?page=2&page_size=50": HttpResponse(url="https://dj.example/api/v1/public/products?page=2&page_size=50", status_code=500, text="err"),
        }),  # type: ignore[arg-type]
        {},
    )
    assert dj_part.status == FetchStatus.PARTIAL and dj_part.is_complete_snapshot is False and len(dj_part.offers) == 1

    # 2. OpenPrice subpage duplicate regex match deduplication (first match wins)
    op_res = OpenPriceAdapter().fetch(
        _StubHttpClient({
            "https://openprice.club/md/index.md": HttpResponse(
                url="https://openprice.club/md/index.md",
                status_code=200,
                text="| 商品 | 最低价 | 是否有货 | 最低价店铺 | 有货报价 | 在卖店铺 | 比价页 |\n| --- | --- | --- | --- | --- | --- | --- |\n| GPT Plus | ¥11.80 | 有货 | 小熊 | 10/20 | 5 | [查看](https://openprice.club/md/subscriptions/gpt-plus.md) |\n",
            ),
            "https://openprice.club/md/subscriptions/gpt-plus.md": HttpResponse(
                url="https://openprice.club/md/subscriptions/gpt-plus.md",
                status_code=200,
                text="## 价格速览\n- 成品号最低 ¥11.80\n## FAQ\n成品号最低 ¥99.00\n",
            ),
        }),  # type: ignore[arg-type]
        {},
    )
    sub_matches = [o for o in op_res.offers if "成品号最低" in o.title]
    assert len(sub_matches) == 1 and sub_matches[0].price == 11.8

    # 3. GoingBus multi-category merge + NfVideo detailRoute URL
    gb_res = GoingBusAdapter().fetch(
        _StubHttpClient({
            "https://cn.goingbus.com/api/product/platforms/best/seller": HttpResponse(
                url="https://cn.goingbus.com/api/product/platforms/best/seller",
                status_code=200,
                text=json.dumps({"data": [{"id": 2, "name": "Netflix", "price": 29.99, "tags": ["4K", "独享"], "updated_time": "2026-12-02"}]}),
            ),
            "https://cn.goingbus.com/api/product/platforms?category_id=1": HttpResponse(
                url="https://cn.goingbus.com/api/product/platforms?category_id=1",
                status_code=200,
                text=json.dumps({"data": [{"id": 2, "name": "Netflix", "price": 29.99}, {"id": 66, "name": "ChatGPT镜像版", "price": 28.88}]}),
            ),
            "https://cn.goingbus.com/api/product/platforms": HttpResponse(
                url="https://cn.goingbus.com/api/product/platforms",
                status_code=200,
                text=json.dumps({"data": []}),
            ),
        }),  # type: ignore[arg-type]
        {},
    )
    assert gb_res.status == FetchStatus.OK and gb_res.is_complete_snapshot is True
    assert {o.external_id for o in gb_res.offers} == {"2", "66"}
    assert gb_res.offers[0].tags == ["4K", "独享"] and gb_res.offers[0].source_updated_at == "2026-12-02"

    nf_res = NfVideoAdapter().fetch(
        _StubHttpClient({
            "https://nf.video/8081/api/applets/goods/get/homePage": HttpResponse(
                url="https://nf.video/8081/api/applets/goods/get/homePage",
                status_code=200,
                text=json.dumps({"data": [{"id": "18", "title": "GPT Plus", "price": "2900", "detailRoute": "gpt-plus", "notifyMsg": "请先登录"}]}),
            ),
            "https://nf.video/8081/api/applets/goods/get/categoryGoods": HttpResponse(
                url="https://nf.video/8081/api/applets/goods/get/categoryGoods",
                status_code=200,
                text=json.dumps({"data": []}),
            ),
        }),  # type: ignore[arg-type]
        {},
    )
    assert nf_res.offers[0].url == "https://nf.video/product/gpt-plus/"
    assert "请先登录" in nf_res.offers[0].detail_markdown

    # 4. DeepInfra multi-modal pricing types
    di_res = DeepInfraAdapter().fetch(
        _StubHttpClient({
            "https://api.deepinfra.com/models/list": HttpResponse(
                url="https://api.deepinfra.com/models/list",
                status_code=200,
                text=json.dumps([
                    {"model_name": "Qwen/Qwen3", "type": "text-generation", "pricing": {"type": "tokens", "cents_per_input_token": 0.0002, "cents_per_output_token": 0.0006, "full": None}},
                    {"model_name": "bfl/FLUX-2", "type": "text-to-image", "pricing": {"type": "image_units", "cents_per_image_unit": 1.5}},
                    {"model_name": "video/V1", "type": "text-to-video", "pricing": {"type": "output_length", "cents_per_output_sec": 2.25}},
                    {"model_name": "tts/C1", "type": "text-to-speech", "pricing": {"type": "input_character_length", "cents_per_input_chars": 0.001}},
                    {"model_name": "asr/W1", "type": "automatic-speech-recognition", "pricing": {"type": "input_length", "cents_per_input_sec": 0.00075}},
                    {"model_name": "clip/T1", "type": "embeddings", "pricing": {"type": "time", "cents_per_sec": 0.05}},
                    {"model_name": "free/None", "type": "other", "pricing": {"type": "tokens", "cents_per_input_token": None}},
                ]),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert di_res.status == FetchStatus.OK and di_res.is_complete_snapshot is True
    by_di = {o.external_id: o for o in di_res.offers}
    assert set(by_di.keys()) == {"Qwen/Qwen3", "bfl/FLUX-2", "video/V1", "tts/C1", "asr/W1", "clip/T1"}
    assert by_di["Qwen/Qwen3"].price == 2.0 and by_di["Qwen/Qwen3"].price_max == 6.0
    assert by_di["bfl/FLUX-2"].price == 0.015 and by_di["bfl/FLUX-2"].price_text == "$0.015/image"
    assert by_di["video/V1"].price == 0.0225
    assert by_di["tts/C1"].price == 10.0
    assert by_di["asr/W1"].price == 0.00045
    assert by_di["clip/T1"].price == 0.0005


def test_partial_blocker_details_stdlib_http_client_and_safe_log_rollover(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import gzip
    import io
    import logging
    import socket
    import ssl
    import urllib.error
    import urllib.request
    from email.message import Message
    from core.logging_utils import WindowsSafeRotatingFileHandler
    from supply.http_client import SupplyHttpClient, _build_request_url
    from supply.runner import _detect_source_anomalies

    # 1. PARTIAL results populate concrete blocker_type & blocker_detail into anomalies
    acg = AcgFakaAdapter(
        SourceMeta(source_id="acg_part", display_name="ACG", section=1, section_name="S1", homepage="https://acg.example"),
        base_url="https://acg.example",
    )
    acg_res = acg.fetch(
        _StubHttpClient({
            "https://acg.example/user/api/index/data": HttpResponse(
                url="https://acg.example/user/api/index/data",
                status_code=200,
                text=json.dumps({"code": 200, "data": [{"id": 1, "name": "GPT"}, {"id": 2, "name": "Claude"}]}),
            ),
            "https://acg.example/user/api/index/commodity?category_id=1": HttpResponse(
                url="https://acg.example/user/api/index/commodity?category_id=1",
                status_code=200,
                text=json.dumps({"code": 200, "data": [{"id": 10, "name": "GPT Plus", "price": 50}]}),
            ),
            "https://acg.example/user/api/index/commodity?category_id=2": HttpResponse(
                url="https://acg.example/user/api/index/commodity?category_id=2",
                status_code=502,
                text="Bad Gateway",
            ),
            "https://acg.example/user/api/index/commodityDetail?commodityId=10": HttpResponse(
                url="https://acg.example/user/api/index/commodityDetail?commodityId=10",
                status_code=200,
                text=json.dumps({"code": 200, "data": {"id": 10, "price": 50}}),
            ),
        }),  # type: ignore[arg-type]
        {},
    )
    assert acg_res.status == FetchStatus.PARTIAL
    assert acg_res.blocker_type == "partial_category_fetch"
    assert "Claude(HTTP 502)" in acg_res.blocker_detail
    acg_anom = _detect_source_anomalies(acg_res, None)
    assert len(acg_anom) == 1 and "Claude(HTTP 502)" in acg_anom[0] and "未返回成功状态" not in acg_anom[0]

    dj = DujiaoNextAdapter(
        SourceMeta(source_id="dj_part", display_name="DJ", section=1, section_name="S1", homepage="https://dj.example"),
        base_url="https://dj.example",
    )
    dj_res = dj.fetch(
        _StubHttpClient({
            "https://dj.example/api/v1/public/config": HttpResponse(url="https://dj.example/api/v1/public/config", status_code=200, text='{"data":{"currency":"CNY"}}'),
            "https://dj.example/api/v1/public/products?page=1&page_size=50": HttpResponse(
                url="https://dj.example/api/v1/public/products?page=1&page_size=50",
                status_code=200,
                text=json.dumps({"data": [{"id": 1, "title": {"zh-CN": "P1"}, "price_amount": "10"}], "pagination": {"page": 1, "total_page": 2}}),
            ),
            "https://dj.example/api/v1/public/products?page=2&page_size=50": HttpResponse(
                url="https://dj.example/api/v1/public/products?page=2&page_size=50",
                status_code=503,
                text="unavailable",
            ),
        }),  # type: ignore[arg-type]
        {},
    )
    assert dj_res.status == FetchStatus.PARTIAL and "第 2 页" in dj_res.blocker_detail and "HTTP 503" in dj_res.blocker_detail

    # 2. SupplyHttpClient (stdlib urllib.request backend): proxy isolation, URL params, SSL/DNS fail-closed, HTTPError+gzip
    c = SupplyHttpClient(timeout=5.0, max_retries=2, proxy_url="http://127.0.0.1:7890")
    op_direct = c._get_opener(False)
    op_proxy = c._get_opener(True)
    assert op_direct is not op_proxy
    assert not any(isinstance(h, urllib.request.ProxyHandler) for h in op_direct.handlers)
    ph_proxy = next(h for h in op_proxy.handlers if isinstance(h, urllib.request.ProxyHandler))
    assert ph_proxy.proxies == {"http": "http://127.0.0.1:7890", "https": "http://127.0.0.1:7890"}
    assert _build_request_url("https://example.com/p?x=1", {"q": "a b", "skip": None}) == "https://example.com/p?x=1&q=a+b"

    ssl_calls = {"n": 0}
    def _raise_ssl(*args: Any, **kwargs: Any) -> Any:
        ssl_calls["n"] += 1
        raise urllib.error.URLError(ssl.SSLError("certificate verify failed"))
    monkeypatch.setattr(op_direct, "open", _raise_ssl)
    ssl_resp = c.get("https://bad-cert.example/", use_proxy=False)
    assert ssl_resp.ok is False and ssl_resp.error_type == "ssl_error" and ssl_calls["n"] == 1

    dns_calls = {"n": 0}
    def _raise_dns(*args: Any, **kwargs: Any) -> Any:
        dns_calls["n"] += 1
        raise urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))
    monkeypatch.setattr(op_direct, "open", _raise_dns)
    dns_resp = c.get("https://no.such.host/", use_proxy=False)
    assert dns_resp.ok is False and dns_resp.error_type == "dns_error" and dns_calls["n"] == 1

    def _raise_cf_403(*args: Any, **kwargs: Any) -> Any:
        hdrs = Message()
        hdrs["cf-mitigated"] = "challenge"
        hdrs["Content-Encoding"] = "gzip"
        body = gzip.compress(b"<html>cf challenge</html>")
        raise urllib.error.HTTPError("https://cf.example/", 403, "Forbidden", hdrs, io.BytesIO(body))
    monkeypatch.setattr(op_direct, "open", _raise_cf_403)
    cf_resp = c.get("https://cf.example/", use_proxy=False)
    assert cf_resp.status_code == 403 and cf_resp.challenge is not None and cf_resp.challenge.blocked is True
    assert "cf challenge" in cf_resp.text
    c.close()

    # 3. WindowsSafeRotatingFileHandler swallows PermissionError on rollover cleanly
    log_file = tmp_path / "safe.log"
    handler = WindowsSafeRotatingFileHandler(log_file, maxBytes=10, backupCount=1, encoding="utf-8")
    try:
        handler.emit(logging.LogRecord("test", logging.INFO, "", 0, "hello world payload", (), None))
        monkeypatch.setattr(logging.handlers.RotatingFileHandler, "doRollover", lambda self: (_ for _ in ()).throw(PermissionError("locked")))
        handler.doRollover()  # must not raise
    finally:
        handler.close()


def test_full_source_expansion_parsers_tables_spa_guard_and_settings() -> None:
    import threading
    import settings as app_settings
    from supply.adapters import build_default_registry
    from supply.http_client import ChallengeInfo, _BROWSER_SEMAPHORE
    from supply.protocols.diagnostic import CredentialOrProbeAdapter
    from supply.protocols.html_catalog import PricingPageAdapter, extract_generic_pricing_cards, extract_pricing_table_rows
    from supply.adapters.sec1_radar_cardnets import _parse_accsmarket, _parse_darkstore, _parse_tuzifaka
    from supply.adapters.sec4_software_saas_plr import _parse_dealmirror
    from supply.adapters.sec5_ai_compute_stream import ShadeformAdapter, _parse_aihubmix_models, _parse_salad, _parse_together_ai
    from supply.adapters.sec6_cloud_proxy_sms import OnlineSimAdapter, _parse_herosms, _parse_smspva, _parse_textverified
    from supply.adapters.sec7_gaming_gift_apis import (
        _parse_allkeyshop,
        _parse_eshop_prices,
        _parse_ggsel,
        _parse_instant_gaming,
        _parse_k4g_next_data,
        _parse_wmcentre,
    )
    from supply.base import parse_price_and_currency

    # 1. European comma decimals vs US thousands separator & browser concurrency guard
    assert parse_price_and_currency("$0,139")[0] == 0.139
    assert parse_price_and_currency("7,25 ₽")[0] == 7.25
    assert parse_price_and_currency("$1,200.00")[0] == 1200.0
    assert parse_price_and_currency("$2,999.50")[0] == 2999.5
    assert isinstance(_BROWSER_SEMAPHORE, threading.Semaphore) and _BROWSER_SEMAPHORE._value == 2

    # 2. settings.ENABLED_SOURCES (76 active) + PAUSED_SOURCES (40 paused) + EXCLUDED_SOURCES (182 filtered) strictly partition all 298 adapters
    reg = build_default_registry()
    all_reg_ids = {a.meta.source_id for a in reg.all_adapters()}
    assert len(reg.all_adapters()) == 298
    assert len(app_settings.ENABLED_SOURCES) == 76
    assert len(set(app_settings.ENABLED_SOURCES)) == 76
    assert len(app_settings.PAUSED_SOURCES) == 40
    assert len(set(app_settings.PAUSED_SOURCES)) == 40
    assert len(app_settings.EXCLUDED_SOURCES) == 182
    assert set(app_settings.ENABLED_SOURCES).isdisjoint(set(app_settings.PAUSED_SOURCES))
    assert set(app_settings.ENABLED_SOURCES).isdisjoint(set(app_settings.EXCLUDED_SOURCES))
    assert set(app_settings.PAUSED_SOURCES).isdisjoint(set(app_settings.EXCLUDED_SOURCES))
    assert (
        set(app_settings.ENABLED_SOURCES)
        | set(app_settings.PAUSED_SOURCES)
        | set(app_settings.EXCLUDED_SOURCES)
    ) == all_reg_ids
    for sid in list(app_settings.ENABLED_SOURCES) + list(app_settings.PAUSED_SOURCES):
        assert reg.get(sid) is not None, f"missing source_id: {sid}"
    for sid, reason in app_settings.EXCLUDED_SOURCES.items():
        assert isinstance(reason, str) and reason.strip(), f"empty exclusion reason for {sid}"
    for kept_id in (
        "openprice", "aiprice_club", "nine_aipay", "cardnav", "aiapiprice",
        "pricememo", "kawanghub", "biwu_ai", "priceai_cc", "openprice_cc", "aihaotan", "mengzeshop",
        "aibijia", "zhanghao66", "catcard", "onlyai", "dalooai", "aisou_pro", "tehuio", "cccrad", "ai_iq6", "aixuvo", "xxxyan",
        "fanxiaoqin", "buyaccs", "accountboy", "tcc99", "web3chirou", "vipagii", "maihao_ai",
        "accsmarket", "plati_market", "z2u", "stacksocial", "goingbus", "appsumo", "g2g",
        "zhanghaoya", "kelie_faka", "qifeng_ai", "yitai_ai", "wmcentre", "ggsel",
    ):
        assert kept_id in app_settings.ENABLED_SOURCES
    for paused_id in (
        "gpuprice", "esims_io", "fivesim", "resellready", "plr_me", "royalcdkeys",
    ):
        assert paused_id in app_settings.PAUSED_SOURCES
    for cut_id in (
        "shadeform", "runpod", "airalo",
        "kaquanjishi", "kaquanwang", "affiliate_watch", "digistore24",
        "gog", "webflow", "lizhi", "reloadly", "ldxp", "faka_16688",
        "tokenprice", "openrouter", "happyapi", "deepinfra", "siliconflow", "aihubmix",
    ):
        assert cut_id in app_settings.EXCLUDED_SOURCES

    # 2b. TLS context strictness, no page.route in render_benign_spa, and PARTIAL anomaly precision
    import inspect
    import ssl
    from supply.http_client import SupplyHttpClient, _build_ssl_context
    from supply.runner import _detect_source_anomalies

    ctx = _build_ssl_context()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True
    assert "page.route(" not in inspect.getsource(SupplyHttpClient.render_benign_spa)

    class _DummyPartial(BaseSourceAdapter):
        meta = SourceMeta(source_id="part_d", display_name="P", section=6, section_name="S6", homepage="https://p.example")
        def fetch(self, client: Any, config: dict[str, Any]) -> SourceFetchResult:
            raise NotImplementedError

    dp = _DummyPartial()
    healthy_partial = dp.make_result(
        status=FetchStatus.PARTIAL,
        offers=[dp.make_offer(external_id="1", title="Item", price=1.0, currency="USD")],
        requirements_to_unblock="API Key",
    )
    assert _detect_source_anomalies(healthy_partial, None) == []
    errored_partial = dp.make_result(
        status=FetchStatus.PARTIAL,
        offers=[dp.make_offer(external_id="1", title="Item", price=1.0, currency="USD")],
        blocker_type="partial_category_fetch",
        blocker_detail="1 category HTTP 502",
    )
    assert len(_detect_source_anomalies(errored_partial, None)) == 1

    # 3. Tailwind innermost card & table extractor + PricingPageAdapter / CredentialOrProbeAdapter SPA fallback + CF abort
    class _SpaDummy(BaseSourceAdapter):
        meta = SourceMeta(source_id="spa_d", display_name="SPA", section=5, section_name="S5", homepage="https://spa.example")
        def fetch(self, client: Any, config: dict[str, Any]) -> SourceFetchResult:
            raise NotImplementedError

    tw_html = (
        '<div class="grid"><div class="p-4 border"><h3>Pro Plan</h3><p>Full access $19/mo</p></div>'
        '<div class="p-4 border"><h3>Team Plan</h3><p>Team workspace $49/mo</p></div></div>'
    )
    tw_offers = extract_generic_pricing_cards(_SpaDummy(), tw_html, page_url="https://spa.example/pricing", category="ai_subscription")
    assert len(tw_offers) == 2 and {o.price for o in tw_offers} == {19.0, 49.0}

    tbl_html = "<table><tr><th>Model</th><th>Input</th><th>Output</th></tr><tr><td>GLM-5</td><td>$0.50</td><td>$1.50</td></tr></table>"
    tbl_offers = extract_pricing_table_rows(_SpaDummy(), tbl_html, page_url="https://spa.example", category="ai_api")
    assert len(tbl_offers) == 1 and tbl_offers[0].price == 0.5 and tbl_offers[0].price_max == 1.5

    class _SpaStubClient:
        def __init__(self, get_resp: HttpResponse, spa_resp: HttpResponse) -> None:
            self.get_resp = get_resp
            self.spa_resp = spa_resp
            self.spa_calls = 0

        def get(self, url: str, **kwargs: Any) -> HttpResponse:
            return self.get_resp

        def render_benign_spa(self, url: str, **kwargs: Any) -> tuple[HttpResponse, list[dict[str, Any]]]:
            self.spa_calls += 1
            return (self.spa_resp, [])

    p_adp = PricingPageAdapter(
        SourceMeta(source_id="p_spa", display_name="PSPA", section=5, section_name="S5", homepage="https://pspa.example"),
        target_urls=["https://pspa.example"],
        category="software",
        allow_spa_render=True,
    )
    # Never launches headless Chrome when HTTP returned 403/CF challenge
    stub_403 = _SpaStubClient(
        HttpResponse(url="https://pspa.example", status_code=403, challenge=ChallengeInfo(True, "cloudflare_challenge", "CF")),
        HttpResponse(url="https://pspa.example", status_code=200, text=tw_html),
    )
    res_403 = p_adp.fetch(stub_403, {})  # type: ignore[arg-type]
    assert res_403.status == FetchStatus.CHALLENGE_BLOCKED and stub_403.spa_calls == 0

    # Clean HTTP 200 without static prices triggers benign SPA render and parses rendered HTML
    stub_200_spa = _SpaStubClient(
        HttpResponse(url="https://pspa.example", status_code=200, text="<div id='root'></div>"),
        HttpResponse(url="https://pspa.example", status_code=200, text=tw_html),
    )
    res_ok_spa = p_adp.fetch(stub_200_spa, {})  # type: ignore[arg-type]
    assert res_ok_spa.status == FetchStatus.OK and res_ok_spa.method == "browser_render" and len(res_ok_spa.offers) == 2

    # Auth redirect during benign SPA aborts Fail-Closed
    c_adp = CredentialOrProbeAdapter(
        SourceMeta(source_id="c_spa", display_name="CSPA", section=4, section_name="S4", homepage="https://cspa.example", requires_auth=True, auth_fields=["api_key"]),
        requirements_to_unblock="API Key",
        allow_spa_render=True,
        use_generic_pricing_fallback=True,
    )
    stub_login_redirect = _SpaStubClient(
        HttpResponse(url="https://cspa.example", status_code=200, text="<div id='app'></div>"),
        HttpResponse(url="https://cspa.example", final_url="https://cspa.example/login", status_code=401, error="Redirected to login gate", error_type="auth_redirect"),
    )
    res_auth_redir = c_adp.fetch(stub_login_redirect, {})  # type: ignore[arg-type]
    assert res_auth_redir.status == FetchStatus.AUTH_REQUIRED and stub_login_redirect.spa_calls == 1

    # 4. Dedicated protocol & DOM parser contracts
    sf_res = ShadeformAdapter().fetch(
        _StubHttpClient({
            "https://api.shadeform.ai/v1/instances/types": HttpResponse(
                url="https://api.shadeform.ai/v1/instances/types",
                status_code=200,
                text=json.dumps({
                    "instance_types": [{
                        "cloud": "imwt",
                        "shade_instance_type": "A6000",
                        "cloud_instance_type": "gpu_1x_a6000",
                        "num_gpus": 1,
                        "gpu_type": "A6000",
                        "memory_in_gb": 48,
                        "vcpus": 8,
                        "hourly_price": 53,
                        "configuration": {"vram_per_gpu_in_gb": 48},
                        "availability": [{"region": "us-1", "display_name": "US 1", "available": True}],
                    }]
                }),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert sf_res.status == FetchStatus.OK and sf_res.offers[0].price == 0.53 and sf_res.offers[0].currency == "USD"

    os_res = OnlineSimAdapter().fetch(
        _StubHttpClient({
            "https://onlinesim.io/api/getTariffs.php": HttpResponse(
                url="https://onlinesim.io/api/getTariffs.php",
                status_code=200,
                text=json.dumps({"services": {"_tg": {"id": 10, "count": 500, "price": "1.25", "service": "Telegram", "slug": "telegram"}}}),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert os_res.status == FetchStatus.OK and os_res.offers[0].price == 1.25 and os_res.offers[0].stock_count == 500

    dummy = _SpaDummy()
    now = "2026-12-03T12:00:00+00:00"
    assert _parse_tuzifaka(dummy, HttpResponse(url="https://tuzifaka.net", status_code=200, text='<div class="goods"><div class="card"><span class="badge">自动发货</span><h6 class="card-title">Claude Pro</h6><div>¥46.64</div><a href="/buy/381">下单</a></div></div>'), now)[0].price == 46.64
    assert _parse_accsmarket(dummy, HttpResponse(url="https://accsmarket.com", status_code=200, text='<div class="soc-body" data-id="99" data-cost="0,139" data-qty="50"><div class="soc-text"><a href="/en/item/gm-99">Gmail Mixed</a></div></div>'), now)[0].price == 0.139
    assert _parse_darkstore(dummy, HttpResponse(url="https://dark.shopping", status_code=200, text='<div class="ProductItem_cardBase ProductItem_card"><a aria-label="Gmail Selfreg" href="/product/gm"></a><div>7,25 ₽ Купить</div></div>'), now)[0].currency == "RUB"
    assert _parse_dealmirror(dummy, HttpResponse(url="https://dealmirror.com", status_code=200, text='<div class="pc-category-product"><a href="https://dealmirror.com/product/x/"><h4>Tool Lifetime</h4><span class="pc-product-regular-price">$180.00</span><span class="pc-product-sale-price">$18.00</span></a></div>'), now)[0].original_price == 180.0
    assert _parse_together_ai(dummy, HttpResponse(url="https://www.together.ai/pricing", status_code=200, text='<table class="pricing_table"><tr fs-filter-value="Chat" fs-list-element="item"><td><a class="pricing_model-link" href="/m/ds"><p class="body-l">DeepSeek V4</p></a></td><td>$0.30</td><td>$0.90</td></tr></table>'), now)[0].price == 0.30
    salad_o = _parse_salad(dummy, HttpResponse(url="https://salad.com/pricing", status_code=200, text='<table><tr><th>GPU</th><th>VRAM</th><th>High</th><th>Lowest</th><th>$/mo (Lowest)</th></tr><tr><td>RTX 5090</td><td>32 GB</td><td>$0.600</td><td>$0.250</td><td>$182.50</td></tr></table>'), now)[0]
    assert salad_o.price == 0.25 and salad_o.price_max == 0.6  # monthly $182.50 excluded from hourly max
    assert _parse_aihubmix_models(dummy, HttpResponse(url="https://aihubmix.com/models", status_code=200, text='<article class="mx-model-row"><h2><a href="/m/glm">GLM 5.4</a></h2><span>$1.1765 /M input $4.1176 /M output</span></article>'), now)[0].price == 1.1765
    assert _parse_herosms(dummy, HttpResponse(url="https://hero-sms.com", status_code=200, text='<div class="service-card"><div class="service-card__title">Gmail</div>100 个 起 $0.006</div>'), now)[0].price == 0.006
    assert _parse_smspva(dummy, HttpResponse(url="https://smspva.com", status_code=200, text='<a class="item-c__box" href="/country/uk"><h5>UK</h5><span class="item-c__price">from <b>$0.07</b></span></a>'), now)[0].price == 0.07
    assert _parse_textverified(dummy, HttpResponse(url="https://www.textverified.com", status_code=200, text='<article class="plan"><h3>✓ Verifications</h3><div class="price">$0.10</div></article>'), now)[0].price == 0.1
    assert _parse_k4g_next_data(dummy, HttpResponse(url="https://k4g.com", status_code=200, text=f'<script id="__NEXT_DATA__">{json.dumps({"props":{"pageProps":{"data":{"bestsellers":[{"id":"K1","title":"Office Key","slug":"office-key","featured_offer":{"price":{"USD":{"price":12.5}},"retail_price":{"USD":30},"owner":{"username":"TopKey"}}}]}}}})}</script>'), now)[0].price == 12.5
    assert _parse_instant_gaming(dummy, HttpResponse(url="https://www.instant-gaming.com", status_code=200, text='<article class="item"><a class="cover" href="/en/1-gta"><img alt="GTA VI"/></a><div>64.99 €</div></article>'), now)[0].currency == "EUR"
    es_o = _parse_eshop_prices(dummy, HttpResponse(url="https://eshop-prices.com", status_code=200, text='<a class="games-list-item" href="/games/1-zelda">Zelda ¥7,980</a>'), now)[0]
    assert es_o.price == 7980.0 and es_o.currency == "JPY"
    assert _parse_wmcentre(dummy, HttpResponse(url="https://wmcentre.net/en/", status_code=200, text='<div class="row"><a class="name_game" href="/en/item/1">Steam Offline</a><div class="price">4,90 $</div></div>'), now)[0].price == 4.9
    gg_o = _parse_ggsel(dummy, HttpResponse(url="https://ggsel.net/en/", status_code=200, text='<div data-testid="card"><div class="x_priceWrap">29 $</div><a href="/en/catalog/product/1">ChatGPT Plus 1 Month</a></div>'), now)[0]
    assert gg_o.price == 29.0 and gg_o.currency == "USD"
    assert _parse_allkeyshop(dummy, HttpResponse(url="https://www.allkeyshop.com/blog/", status_code=200, text='<a href="https://www.allkeyshop.com/blog/buy-gta-6-compare-prices/" title="GTA 6 Price"><span>63.72€ Compare Prices</span></a>'), now)[0].price == 63.72

    # 5. Newly added all-vertical virtual goods adapters (ThemeForest, Linode, CheapShark, GOG, Steam)
    from supply.adapters.sec4_software_saas_plr import _parse_envato_market
    from supply.adapters.sec6_cloud_proxy_sms import LinodeAdapter
    from supply.adapters.sec7_gaming_gift_apis import CheapSharkAdapter, GogCatalogAdapter, SteamSpecialsAdapter

    tf_adp = PricingPageAdapter(
        SourceMeta(source_id="themeforest", display_name="ThemeForest", section=4, section_name="S4", homepage="https://themeforest.net"),
        target_urls=["https://themeforest.net"],
        category="software",
    )
    tf_offers = _parse_envato_market(
        tf_adp,
        HttpResponse(
            url="https://themeforest.net",
            status_code=200,
            text='<div data-item-id="2833226" data-price="69.00"><a href="/item/avada-theme/2833226">Avada Theme</a></div>',
        ),
        now,
    )
    assert len(tf_offers) == 1 and tf_offers[0].price == 69.0 and "avada-theme" in tf_offers[0].url

    ln_res = LinodeAdapter().fetch(
        _StubHttpClient({
            "https://api.linode.com/v4/linode/types": HttpResponse(
                url="https://api.linode.com/v4/linode/types",
                status_code=200,
                text=json.dumps({"data": [{"id": "g6-nanode-1", "label": "Nanode 1GB", "price": {"monthly": 5.0, "hourly": 0.0075}, "memory": 1024, "disk": 25600, "transfer": 1000, "vcpus": 1, "gpus": 0, "class": "nanode"}]}),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert ln_res.status == FetchStatus.OK and ln_res.offers[0].price == 5.0 and ln_res.offers[0].currency == "USD"

    cs_res = CheapSharkAdapter().fetch(
        _StubHttpClient({
            "https://www.cheapshark.com/api/1.0/stores": HttpResponse(url="https://www.cheapshark.com/api/1.0/stores", status_code=200, text=json.dumps([{"storeID": "30", "storeName": "IndieGala"}])),
            "https://www.cheapshark.com/api/1.0/deals": HttpResponse(url="https://www.cheapshark.com/api/1.0/deals", status_code=200, text=json.dumps([{"dealID": "d1", "title": "Game X", "storeID": "30", "salePrice": "3.08", "normalPrice": "69.99", "savings": "95.6", "thumb": ""}])),
        }),  # type: ignore[arg-type]
        {},
    )
    assert cs_res.status == FetchStatus.OK and cs_res.offers[0].price == 3.08 and cs_res.offers[0].shop_name == "IndieGala"

    gog_res = GogCatalogAdapter().fetch(
        _StubHttpClient({
            "https://catalog.gog.com/v1/catalog": HttpResponse(
                url="https://catalog.gog.com/v1/catalog",
                status_code=200,
                text=json.dumps({"products": [{"id": "123", "title": "HOMM 3", "slug": "homm3", "price": {"final": "$4.99", "discount": "-50%", "finalMoney": {"amount": "4.99", "currency": "USD"}, "baseMoney": {"amount": "9.99", "currency": "USD"}}, "storeLink": "https://www.gog.com/en/game/homm3"}]}),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert gog_res.status == FetchStatus.OK and gog_res.offers[0].price == 4.99 and gog_res.offers[0].original_price == 9.99

    st_res = SteamSpecialsAdapter().fetch(
        _StubHttpClient({
            "https://store.steampowered.com/api/featuredcategories/": HttpResponse(
                url="https://store.steampowered.com/api/featuredcategories/",
                status_code=200,
                text=json.dumps({"specials": {"items": [{"id": 2272360, "name": "Dawn of War IV", "final_price": 5399, "original_price": 5999, "currency": "USD", "discount_percent": 10}]}, "top_sellers": {"items": []}}),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert st_res.status == FetchStatus.OK and st_res.offers[0].price == 53.99 and st_res.offers[0].original_price == 59.99


def test_new_and_upgraded_aggregators() -> None:
    from supply.adapters.aggregators_extra import (
        AiBiJiaAdapter,
        CardNavAdapter,
        EsimsIoAdapter,
        GpuPriceAdapter,
        QuanQuSouAdapter,
        TokenPriceAdapter,
    )

    # 1. OpenPrice SSR parent + cx-sub inheritance
    op_html = (
        '<table><tbody>'
        '<tr><th>状态</th><th>渠道</th><th>原始商品名</th><th>价格</th><th>更新时间</th><th>操作</th></tr>'
        '<tr>'
        '<td><span class="cx-status cx-ok">有货</span><small class="cx-stock">库存 5</small></td>'
        '<td><div><a class="cx-shop-name" href="/shops/ldxp-foo">小熊维尼</a><small class="cx-platform">链动小铺</small><span class="cx-chips"><span>收录 40 天</span></span></div></td>'
        '<td class="cx-c-name"><span class="cx-name"><em class="cx-term">成品号</em><em class="cx-term">质保首登</em>Plus 独享</span></td>'
        '<td class="cx-price">¥11.80<small>起</small></td>'
        '<td class="cx-c-time"><time datetime="2026-12-02T01:20:50.313Z">1天前</time></td>'
        '<td class="cx-actions"><a class="cx-buy" href="https://wzyp.cn/item/a1">前往购买</a></td>'
        '</tr>'
        '<tr class="cx-sub" hidden data-in-stock="1" data-standard="1">'
        '<td><span class="cx-status cx-ok">有货</span><small class="cx-stock">库存 17</small></td>'
        '<td></td>'
        '<td class="cx-c-name"><span class="cx-name"><em class="cx-term">代充</em><em class="cx-term">30天质保</em>Plus 菲区直充</span></td>'
        '<td class="cx-price">¥109</td>'
        '<td class="cx-c-time"><time datetime="2026-12-03T02:00:00Z">今天</time></td>'
        '<td class="cx-actions"><a class="cx-buy" href="https://wzyp.cn/item/b2">前往购买</a></td>'
        '</tr>'
        '</tbody></table>'
    )
    op_res = OpenPriceAdapter().fetch(
        _StubHttpClient({
            "https://openprice.club/sitemap-subscriptions.xml": HttpResponse(
                url="https://openprice.club/sitemap-subscriptions.xml",
                status_code=200,
                text="<urlset><url><loc>https://openprice.club/subscriptions/gpt-plus</loc></url></urlset>",
            ),
            "https://openprice.club/md/index.md": HttpResponse(
                url="https://openprice.club/md/index.md",
                status_code=200,
                text="| 商品 | 最低价 | 是否有货 | 最低价店铺 | 有货报价 | 在卖店铺 | 比价页 |\n| --- | --- | --- | --- | --- | --- | --- |\n| GPT Plus | ¥11.80 | 有货 | 小熊维尼 | 10/20 | 5 | https://openprice.club/md/subscriptions/gpt-plus.md |\n",
            ),
            "https://openprice.club/subscriptions/gpt-plus": HttpResponse(
                url="https://openprice.club/subscriptions/gpt-plus",
                status_code=200,
                text=op_html,
            ),
            "https://openprice.club/md/official.md": HttpResponse(
                url="https://openprice.club/md/official.md",
                status_code=404,
                text="",
            ),
        }),  # type: ignore[arg-type]
        {},
    )
    assert op_res.status == FetchStatus.OK and len(op_res.offers) == 2
    assert op_res.offers[0].shop_name == "小熊维尼" and op_res.offers[0].url == "https://wzyp.cn/item/a1"
    assert op_res.offers[1].shop_name == "小熊维尼" and op_res.offers[1].price == 109.0 and op_res.offers[1].stock_count == 17
    assert op_res.offers[1].specs["shop_domain"] == "wzyp.cn"

    # 2. CardNav 8-col table + utm stripping
    cn_res = CardNavAdapter().fetch(
        _StubHttpClient({
            "https://cardnav.xyz/llms.txt": HttpResponse(url="https://cardnav.xyz/llms.txt", status_code=200, text="- [GPT](https://cardnav.xyz/market/category/gpt-plus)"),
            "https://cardnav.xyz/market/category/gpt-plus": HttpResponse(
                url="https://cardnav.xyz/market/category/gpt-plus",
                status_code=200,
                text='<table><tr><td>1</td><td><a href="https://www.16688.com.cn/goods/G1?utm_source=cardnav&foo=bar">1 Codex plus 成品号</a></td><td>¥39.6</td><td>有货</td><td>73.6</td><td>16688</td><td><a href="/market/shop/aiso">爱搜 AISO</a></td><td>8小时前</td></tr></table>',
            ),
        }),  # type: ignore[arg-type]
        {},
    )
    assert cn_res.status == FetchStatus.OK and len(cn_res.offers) == 1
    assert cn_res.offers[0].url == "https://www.16688.com.cn/goods/G1?foo=bar"
    assert cn_res.offers[0].price == 39.6 and cn_res.offers[0].shop_name == "爱搜 AISO"

    # 3. QuanQuSou raw row
    qq_res = QuanQuSouAdapter().fetch(
        _StubHttpClient({
            "https://quanqusou.com/llms.txt": HttpResponse(url="https://quanqusou.com/llms.txt", status_code=200, text="- https://quanqusou.com/channels/chatgpt-plus"),
            "https://quanqusou.com/channels/chatgpt-plus": HttpResponse(
                url="https://quanqusou.com/channels/chatgpt-plus",
                status_code=200,
                text=(
                    '<table>'
                    '<tr id="raw_123" data-platform="ChatGPT" data-category="订阅"><td class="inventory-column"><span class="available">有货 · 库存 23</span></td><td><div class="merchantcell"><span>AIMart</span></div></td><td><span class="product-title"><b>GPT Plus</b></span><small class="source-sales-text">Plus 独享成品</small><small class="source-sales-text">12人付款</small></td><td><span class="price">¥9.71</span></td><td class="warranty-column"><span class="warrantybadge">仅首登质保</span></td><td><span class="updated">2026-12-01</span></td><td><a class="open" href="https://www.16688.store/goods/G36">购买</a></td></tr>'
                    '<tr id="raw_124" data-platform="ChatGPT" data-category="成品账号"><td class="inventory-column"><span class="available">有货</span></td><td><div class="merchantcell"><span>U7Y</span></div></td><td><span class="product-title"><b>ChatGPT Plus 成品号</b></span><small class="source-sales-text">128人付款</small></td><td><span class="price">¥10</span></td><td class="warranty-column"><span class="warrantybadge">首登</span></td><td><span class="updated">2026-12-01</span></td><td><a class="open" href="https://www.16688.store/goods/G48">购买</a></td></tr>'
                    '</table>'
                ),
            ),
        }),  # type: ignore[arg-type]
        {},
    )
    assert qq_res.status == FetchStatus.OK and len(qq_res.offers) == 2
    assert qq_res.offers[0].external_id == "raw_123" and qq_res.offers[0].price == 9.71 and qq_res.offers[0].stock_count == 23
    assert qq_res.offers[0].title == "GPT Plus | Plus 独享成品" and qq_res.offers[0].specs["sales_hint"] == "12人付款"
    assert qq_res.offers[1].title == "ChatGPT Plus 成品号" and qq_res.offers[1].specs["sales_hint"] == "128人付款"

    # 4. AiBiJia offer cards
    ab_res = AiBiJiaAdapter().fetch(
        _StubHttpClient({
            "https://aibijia.org/": HttpResponse(
                url="https://aibijia.org/",
                status_code=200,
                text='<a class="offer" href="https://wzyp.cn/item/c4uobu" data-outbound-model="chatgpt"><span class="offer-title">OpenAI 普号</span><span class="offer-store-name-source">启航AI</span><span class="offer-store-name-platform">LDXP</span><span class="platform-price">¥0.84</span></a>',
            ),
        }),  # type: ignore[arg-type]
        {},
    )
    assert ab_res.status == FetchStatus.OK and ab_res.offers[0].price == 0.84 and ab_res.offers[0].shop_name == "启航AI"

    # 5. TokenPrice multi-table markdown
    tp_stubs: dict[str, HttpResponse] = {
        "https://tokenprice.cc/md/relay/claude.md": HttpResponse(
            url="https://tokenprice.cc/md/relay/claude.md",
            status_code=200,
            text=(
                "| # | 站点 | 网址 | 实际倍率 | 可用性 | 模型数 | 收录天数 | 详情 |\n"
                "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
                "| 1 | BotCF | edge.botcf.com | 0.12x | 100% | 582 | 40 | https://tokenprice.cc/llm-gateway/edge-botcf-com |\n"
            ),
        ),
        "https://tokenprice.cc/md/relay/claude-code.md": HttpResponse(
            url="https://tokenprice.cc/md/relay/claude-code.md",
            status_code=200,
            text=(
                "| # | 站点 | 网址 | Opus 5.5 输入 | Opus 5.5 输出 | 可用性 | 详情 |\n"
                "| --- | --- | --- | --- | --- | --- | --- |\n"
                "| 1 | Oba ai | api.oba.net | ¥0.6 | ¥2.5 | 100% | https://tokenprice.cc/llm-gateway/oba-net |\n"
            ),
        ),
        "https://tokenprice.cc/md/llm-gateway/models.md": HttpResponse(
            url="https://tokenprice.cc/md/llm-gateway/models.md",
            status_code=200,
            text=(
                "| 模型 | 模型 ID | 有效报价站点 | 最低输入 | 同一报价的输出 | 约官方价 | 各站价格 |\n"
                "| --- | --- | --- | --- | --- | --- | --- |\n"
                "| Claude Opus 5.5 | claude-opus-5-5 | 2279 | ¥0.6 | ¥2.5 | 2.2% | https://tokenprice.cc/llm-gateway/models/claude-opus-5-5 |\n"
            ),
        ),
    }
    tp_res = TokenPriceAdapter().fetch(_StubHttpClient(tp_stubs), {})  # type: ignore[arg-type]
    assert tp_res.status == FetchStatus.PARTIAL and len(tp_res.offers) == 3

    # 6. GpuPrice JSON + details HTML
    gp_res = GpuPriceAdapter().fetch(
        _StubHttpClient({
            "https://gpuprice.cn/prices.json": HttpResponse(
                url="https://gpuprice.cn/prices.json",
                status_code=200,
                text=json.dumps({"gpus": [{"name": "RTX 4090 24GB", "vramGb": 24, "url": "https://gpuprice.cn/gpu/rtx-4090"}]}),
            ),
            "https://gpuprice.cn/gpu/rtx-4090": HttpResponse(
                url="https://gpuprice.cn/gpu/rtx-4090",
                status_code=200,
                text='<details class="offer"><summary><span class="cell-text">D算力（亿速云）<span class="note">官网活动价</span></span><span class="cost">¥0.98</span><span class="month-col">¥706</span><span class="stock-col">—</span><a class="btn" href="https://www.ddd.cn/">去租用</a></summary></details>',
            ),
        }),  # type: ignore[arg-type]
        {},
    )
    assert gp_res.status == FetchStatus.OK and gp_res.offers[0].price == 0.98 and gp_res.offers[0].shop_name == "D算力（亿速云）"

    # 7. EsimsIo __NEXT_DATA__
    es_res = EsimsIoAdapter().fetch(
        _StubHttpClient({
            "https://esims.io/en/countries/japan": HttpResponse(
                url="https://esims.io/en/countries/japan",
                status_code=200,
                text='<script id="__NEXT_DATA__" type="application/json">' + json.dumps({
                    "props": {
                        "pageProps": {
                            "initialFilteredProducts": {
                                "products": [{
                                    "externalId": "esim-jp-1",
                                    "displayName": "Japan 1GB 7Days",
                                    "providerName": {"displayName": "Airalo", "slug": "airalo"},
                                    "price": {"value": 4.5, "currency": {"code": "USD"}},
                                    "capacity": 1024,
                                    "duration": 7,
                                    "coverages": ["JP"],
                                }]
                            }
                        }
                    }
                }) + "</script>",
            ),
        }),  # type: ignore[arg-type]
        {},
    )
    assert es_res.status == FetchStatus.PARTIAL and len(es_res.offers) == 1
    assert es_res.offers[0].price == 4.5 and es_res.offers[0].shop_name == "Airalo" and es_res.offers[0].billing_cycle == "7d"


def test_recovered_adapters_parsers() -> None:
    """Offline unit coverage for the 8 recovered adapters without hitting external sites."""
    from supply.adapters.recovered_sources import (
        EnebaAdapter,
        EsimDbAdapter,
        FunPayAdapter,
        G2GAdapter,
        GeoPricedAdapter,
        MobiMatterAdapter,
        SeagmAdapter,
        TurgameAdapter,
    )
    from supply.base import utc_now_iso

    now = utc_now_iso()

    # 1. GeoPriced escaped RSC JSON + title stripping + cheapest sorting
    gp_html = (
        "<title>Countries for ChatGPT Plus in 2026 | geopriced.com</title>"
        r'<script>self.__next_f.push([1,"{\"countryCode\":\"US\",\"countryName\":\"United States\",\"localPrice\":20,\"localCurrency\":\"USD\",\"priceUsd\":20.0,\"savingsPercentVsUs\":0},{\"countryCode\":\"AR\",\"countryName\":\"Argentina\",\"localPrice\":7500,\"localCurrency\":\"ARS\",\"priceUsd\":5.34,\"savingsPercentVsUs\":73.3}"])</script>'
    )
    gp = GeoPricedAdapter()
    gp_offers = gp.parse_service_page(gp_html, "chatgpt-plus", gp, now)
    assert len(gp_offers) == 2
    assert gp_offers[0].title == "ChatGPT Plus (Argentina AR 低价区)"
    assert gp_offers[0].price == 5.34 and gp_offers[0].specs["savings_pct_vs_us"] == 73.3

    # 2. EsimDb __NUXT_DATA__ 1-hop decode (nx[7] holds flag '🇯🇵', duration_days must stay 7)
    nx_payload = [
        None,                                          # 0
        "65abc1234567890abcdef123",                    # 1 provider _id (24 chars)
        "Ubigi",                                       # 2 provider name
        "ubigi",                                       # 3 provider slug
        {"_id": 1, "name": 2, "slug": 3},              # 4 provider node
        "plan_jp_10gb",                                # 5 plan _id
        "Ubigi Japan 10GB",                            # 6 plan name
        "🇯🇵",                                         # 7 trap value if double-dereferenced!
        {"USD": 9, "EUR": 10},                         # 8 prices dict
        14.0,                                          # 9 USD price
        12.5,                                          # 10 EUR price
        10240,                                         # 11 capacity MB
        7,                                             # 12 period days literal int = 7
        {"_id": 5, "name": 6, "capacity": 11, "period": 12, "prices": 8, "provider": 1},  # 13 plan node
    ]
    es_html = f'<script id="__NUXT_DATA__" type="application/json">{json.dumps(nx_payload)}</script>'
    es = EsimDbAdapter()
    es_offers = es.parse_nuxt_plans(es_html, "japan", es, now)
    assert len(es_offers) == 1
    assert es_offers[0].shop_name == "Ubigi"
    assert es_offers[0].price == 14.0 and es_offers[0].currency == "USD"
    assert es_offers[0].specs["duration_days"] == 7

    # 3. MobiMatter SSR cards (both $ and €, skips 查看套餐 anchor)
    mm_html = (
        '<div><a href="/zh/travel-esim/ubigi-jp-10gb">Japan 10GB 30 Days</a><span>$12.99</span>'
        '<a href="/zh/travel-esim/ubigi-jp-10gb">查看套餐</a></div>'
        '<div><a href="/en/travel-esim/esimgo-eu-5gb">Europe 5GB</a><span>€8.50</span></div>'
    )
    mm = MobiMatterAdapter()
    mm_offers = mm.parse_ssr_cards(mm_html, "japan", mm, now)
    assert len(mm_offers) == 2
    assert mm_offers[0].price == 12.99 and mm_offers[0].currency == "USD"
    assert mm_offers[1].price == 8.50 and mm_offers[1].currency == "EUR"

    # 4. FunPay home lot discovery + tc-item parsing sorted by price
    fp_home = (
        '<div class="promo-game-item"><div class="promo-game-info">'
        '<div class="game-title"><a href="https://funpay.com/en/games/1/">ChatGPT</a></div>'
        '<ul><li><a href="https://funpay.com/en/lots/2001/">Accounts</a></li></ul></div></div>'
        '<div class="promo-game-item"><div class="promo-game-info">'
        '<div class="game-title"><a href="https://funpay.com/en/games/2/">RandomIndieGame</a></div>'
        '<ul><li><a href="https://funpay.com/en/lots/2999/">Gold</a></li></ul></div></div>'
    )
    lots = FunPayAdapter.discover_lot_urls(fp_home)
    assert lots == [("ChatGPT - Accounts", "https://funpay.com/en/lots/2001/")]

    fp_lot_html = (
        '<a class="tc-item" href="https://funpay.com/en/lots/offer?id=101">'
        '<div class="tc-desc-text">ChatGPT Plus 1 Month</div><div class="media-user-name">alpha</div>'
        '<div class="tc-price" data-s="9.50">9.50 <span class="unit">$</span></div></a>'
        '<a href="https://funpay.com/en/lots/offer?id=102" class="tc-item hot">'
        '<div class="tc-desc-text">ChatGPT Shared</div><div class="media-user-name">beta</div>'
        '<div class="tc-price" data-s="3.25">3,25 <span class="unit">€</span></div></a>'
    )
    fp = FunPayAdapter()
    fp_offers = fp.parse_lot_page(fp_lot_html, "ChatGPT - Accounts", fp, now)
    assert len(fp_offers) == 2
    assert fp_offers[0].external_id == "102" and fp_offers[0].price == 3.25 and fp_offers[0].currency == "EUR"
    assert fp_offers[1].external_id == "101" and fp_offers[1].shop_name == "alpha"

    # 5. G2G search JSON payload
    g2g_json = json.dumps({
        "payload": {
            "results": [{
                "offer_id": "G2G-999",
                "title": "Claude Pro Shared 1M",
                "converted_unit_price": 7.99,
                "display_currency": "USD",
                "username": "seller1",
                "available_qty": 15,
                "delivery_mode": "instant",
            }]
        }
    })
    g2g = G2GAdapter()
    g2g_offers = g2g.parse_search_payload(g2g_json, "claude-accounts", g2g, now)
    assert len(g2g_offers) == 1
    assert g2g_offers[0].price == 7.99 and g2g_offers[0].stock_count == 15 and g2g_offers[0].delivery_mode == "auto_api"

    # 6 & 7. SEAGM + Eneba JSON-LD AggregateOffer
    seagm_html = '<script type="application/ld+json">' + json.dumps({
        "@type": "Product",
        "name": "Apple Gift Card US",
        "offers": {"@type": "AggregateOffer", "lowPrice": "9.41", "highPrice": "94.1", "priceCurrency": "CNY"},
    }) + "</script>"
    sg = SeagmAdapter()
    sg_off = sg.parse_detail_jsonld(seagm_html, "https://www.seagm.com/en-us/apple-gift-card-us", sg, now)
    assert sg_off is not None and sg_off.price == 9.41 and sg_off.price_max == 94.1 and sg_off.currency == "CNY"

    eneba_html = '<script type="application/ld+json">' + json.dumps({
        "@type": "Product",
        "name": "Binance Gift Card 10 USDT",
        "offers": {"@type": "AggregateOffer", "lowPrice": "10.25", "priceCurrency": "EUR", "offerCount": 12},
    }) + "</script>"
    en = EnebaAdapter()
    en_off = en.parse_product_jsonld(eneba_html, "https://www.eneba.com/binance-gift-card-10-usdt", en, now)
    assert en_off is not None and en_off.price == 10.25 and en_off.currency == "EUR" and "12" in en_off.summary

    # 8. Turgame WooCommerce USD & TRY/TL fallback + empty range box
    tg = TurgameAdapter()
    tg_usd_html = '<h1 class="product_title entry-title">Apple 100 TL</h1><div class="summary-price-box"><bdi>1,97&nbsp;<span class="woocommerce-Price-currencySymbol">USD</span></bdi></div>'
    tg_usd = tg.parse_product_page(tg_usd_html, "https://www.turgame.com/apple-100-tl/", tg, now)
    assert tg_usd is not None and tg_usd.price == 1.97 and tg_usd.currency == "USD"

    tg_tl_html = '<h1 class="product_title">Apple 100 TL</h1><bdi>100,00&nbsp;<span>TL</span></bdi>'
    tg_tl = tg.parse_product_page(tg_tl_html, "https://www.turgame.com/apple-100-tl/", tg, now)
    assert tg_tl is not None and tg_tl.price == 100.0 and tg_tl.currency == "TRY"

    tg_try_html = '<h1 class="product_title">Apple 1000 TL</h1><bdi>1.250,50&nbsp;<span>₺</span></bdi>'
    tg_try = tg.parse_product_page(tg_try_html, "https://www.turgame.com/apple-1000-tl/", tg, now)
    assert tg_try is not None and tg_try.price == 1250.5 and tg_try.currency == "TRY"

    tg_empty_html = '<h1 class="product_title">100 - 2000 TL Range</h1><div class="summary-price-box"></div>'
    assert tg.parse_product_page(tg_empty_html, "https://www.turgame.com/100-2000-tl/", tg, now) is None


def test_new_auto_api_providers_and_channel_guides() -> None:
    """Offline tests for 6 Auto-API providers, 18 CPS guides, and 6-mode automation/docking classifier."""
    import settings as app_settings
    from supply.fulfillment import (
        ACTIVE_AUTO_API_IDS,
        API_CHANNEL_GUIDES,
        CPS_CHANNEL_GUIDES,
        classify_offer_automation,
        get_auto_provider,
    )

    assert len(CPS_CHANNEL_GUIDES) == 18
    assert len(API_CHANNEL_GUIDES) == 6
    assert len(ACTIVE_AUTO_API_IDS) == 6
    guide_ids = {g["source_id"] for g in CPS_CHANNEL_GUIDES} | {g["source_id"] for g in API_CHANNEL_GUIDES}
    assert guide_ids.issubset(set(app_settings.ENABLED_SOURCES) | set(app_settings.PAUSED_SOURCES))

    # 6 类自动化/可货源对接分类器精确验证
    assert classify_offer_automation(source_id="openprice", url="https://shop.wzyp.cn/a") == ("faka_dock", "发卡一键对接 · 链动小铺")
    assert classify_offer_automation(source_id="aiapiprice", url="https://pay.ldxp.cn/x") == ("faka_dock", "发卡一键对接 · 链动小铺")
    assert classify_offer_automation(source_id="cardnav", url="https://s.16688.store/i/1") == ("faka_dock", "发卡一键对接 · 16688卡网")
    assert classify_offer_automation(source_id="cardnav", url="https://www.catfk.com/links/X") == ("faka_dock", "发卡一键对接 · 云猫寄售")
    assert classify_offer_automation(source_id="kelie_faka", url="https://123456787kelie.top") == ("faka_dock", "发卡一键对接 · 异次元发卡 (ACG-Faka)")
    assert classify_offer_automation(source_id="qifeng_ai", url="https://shop.qifeng-ai.com") == ("faka_dock", "发卡一键对接 · 独角数卡 (Dujiao-Next)")
    assert classify_offer_automation(source_id="fivesim", url="https://5sim.net/free") == ("api_auto", "全自动采购API")
    assert classify_offer_automation(source_id="nf_video", url="https://nf.video/product/1") == ("cps_redirect", "一次配码CPS")
    assert classify_offer_automation(source_id="wmcentre", url="https://wmcentre.net/en/") == ("cps_redirect", "一次配码CPS")
    assert classify_offer_automation(source_id="mobimatter", url="https://mobimatter.com/travel-esim/x") == ("cps_redirect", "一次配码CPS · 兼API")
    assert classify_offer_automation(source_id="resellready", url="https://resellready.co/p/1") == ("buyout_plr", "买断自动发卡")
    assert classify_offer_automation(source_id="aiapiprice", url="https://aiapiprice.com/data/x") == ("radar_ref", "纯比价参照")
    assert classify_offer_automation(source_id="geopriced", url="https://geopriced.com/cheapest/gpt") == ("radar_ref", "纯比价参照")
    assert classify_offer_automation(source_id="funpay", url="https://funpay.com/en/lots/offer?id=1") == ("manual_only", "需人工下单")

    # Verify ZhangHaoYaAutoProvider import re fix
    zhy = get_auto_provider("zhanghaoya")
    assert zhy is not None
    zhy_stub = _StubHttpClient({
        "https://www.zhanghaoya.com/": HttpResponse(
            url="https://www.zhanghaoya.com/",
            status_code=200,
            text='<a class="goods-link" href="/goods/1142.html"><span class="goods-title">Outlook New</span><span class="goods-price">¥0.2</span><span class="goods-count">500</span></a>',
        ),
    })
    zhy_q = zhy.probe_quote(zhy_stub, query="outlook")  # type: ignore[arg-type]
    assert zhy_q.ok is True and zhy_q.items[0]["goods_id"] == "1142"

    # 1. OnlineSim
    osim = get_auto_provider("onlinesim")
    assert osim is not None
    osim_stub = _StubHttpClient({
        "https://onlinesim.io/api/getTariffs.php": HttpResponse(
            url="https://onlinesim.io/api/getTariffs.php",
            status_code=200,
            text=json.dumps({
                "response": 1,
                "services": {
                    "_google": {"id": 3, "count": 9999, "price": "2.47", "service": "Google (Youtube, Gmail)", "slug": "google"},
                },
            }),
        ),
        "https://onlinesim.io/api/getBalance.php": HttpResponse(
            url="https://onlinesim.io/api/getBalance.php",
            status_code=200,
            text=json.dumps({"response": "1", "balance": "18.50"}),
        ),
        "https://onlinesim.io/api/getNum.php": HttpResponse(
            url="https://onlinesim.io/api/getNum.php",
            status_code=200,
            text=json.dumps({"response": 1, "tzid": 99001, "number": "+15550001"}),
        ),
    })
    osim_q = osim.probe_quote(osim_stub, query="google")  # type: ignore[arg-type]
    assert osim_q.ok is True and osim_q.items[0]["cost_usd"] == 2.47
    osim_b = osim.check_balance(osim_stub, {"api_key": "k-osim"})  # type: ignore[arg-type]
    assert osim_b.ok is True and "18.50" in osim_b.balance_text
    assert osim.execute(osim_stub, {}, target="google:1", dry_run=False).ok is False  # type: ignore[arg-type]
    osim_exec = osim.execute(osim_stub, {"api_key": "k-osim"}, target="google:1", dry_run=False)  # type: ignore[arg-type]
    assert osim_exec.ok is True and osim_exec.payload["tzid"] == 99001

    # 2. SMSPVA
    pva = get_auto_provider("smspva")
    assert pva is not None
    pva_stub = _StubHttpClient({
        "https://smspva.com/country/united-kingdom": HttpResponse(
            url="https://smspva.com/country/united-kingdom",
            status_code=200,
            text="<div>Service OpenAI $0.12</div>",
        ),
        "https://smspva.com/priemnik.php": HttpResponse(
            url="https://smspva.com/priemnik.php",
            status_code=200,
            text=json.dumps({"response": "1", "balance": "12.34", "id": "5566", "number": "447700900"}),
        ),
    })
    assert pva.probe_quote(pva_stub, query="openai").ok is True  # type: ignore[arg-type]
    assert "12.34" in pva.check_balance(pva_stub, {"apikey": "k-pva"}).balance_text  # type: ignore[arg-type]
    assert pva.execute(pva_stub, {"apikey": "k-pva"}, target="opt29:UK", dry_run=False).ok is True  # type: ignore[arg-type]

    # 3. GoGetSSL (2-step form auth + Fail-Closed CSR guard)
    ssl_p = get_auto_provider("gogetssl")
    assert ssl_p is not None
    ssl_stub = _StubHttpClient({
        "https://www.gogetssl.com/dv-ssl/": HttpResponse(url="https://www.gogetssl.com/dv-ssl/", status_code=200, text="GoGetSSL DV $5.80"),
        "https://my.gogetssl.com/api/auth": HttpResponse(url="https://my.gogetssl.com/api/auth", status_code=200, text=json.dumps({"key": "sess-99"})),
        "https://my.gogetssl.com/api/account/details": HttpResponse(url="https://my.gogetssl.com/api/account/details", status_code=200, text=json.dumps({"balance": "42.00", "currency": "USD"})),
    })
    assert ssl_p.probe_quote(ssl_stub, query="dv").ok is True  # type: ignore[arg-type]
    ssl_bal = ssl_p.check_balance(ssl_stub, {"user": "u@e.com", "pass": "sec"})  # type: ignore[arg-type]
    assert ssl_bal.ok is True and "42.00" in ssl_bal.balance_text
    assert ssl_p.execute(ssl_stub, {"user": "u@e.com", "pass": "sec"}, target="45", dry_run=False).ok is False  # type: ignore[arg-type]

    # 4. Proxy-Seller (Fail-Closed missing countryId/periodId guard)
    px = get_auto_provider("proxy_seller")
    assert px is not None
    px_stub = _StubHttpClient({
        "https://proxy-seller.com/ipv4/": HttpResponse(url="https://proxy-seller.com/ipv4/", status_code=200, text="<span>$0.75</span>"),
        "https://proxy-seller.com/personal/api/v1/ps-key/balance/get": HttpResponse(
            url="https://proxy-seller.com/personal/api/v1/ps-key/balance/get",
            status_code=200,
            text=json.dumps({"status": "success", "data": {"summ": 25.5}, "errors": []}),
        ),
    })
    assert px.probe_quote(px_stub, query="ipv4").ok is True  # type: ignore[arg-type]
    px_bal = px.check_balance(px_stub, {"api_key": "ps-key"})  # type: ignore[arg-type]
    assert px_bal.ok is True and "25.5" in px_bal.balance_text
    assert px.execute(px_stub, {"api_key": "ps-key"}, target="ipv4", dry_run=False).ok is False  # type: ignore[arg-type]


def test_origin_platform_resolution_and_false_positive_guards() -> None:
    """SSOT origin_platform / origin_domain 精确归类、防误判护栏与协议适配器默认平台验证。"""
    from supply.fulfillment import classify_offer_automation
    from supply.origin import ALLOWED_ORIGIN_PLATFORMS, resolve_offer_origin

    cases = [
        ("openprice", "https://shop.wzyp.cn/a", {}, "ldxp", "shop.wzyp.cn"),
        ("aiapiprice", "https://pay.ldxp.cn/shop/1", {}, "ldxp", "pay.ldxp.cn"),
        ("cardnav", "https://www.16688.store/goods/G1", {}, "faka_16688", "16688.store"),
        ("cardnav", "https://catfk.com/item/x", {}, "catfk", "catfk.com"),
        ("openprice", "https://sub.1pvf.com/item/1", {}, "qingzhou", "sub.1pvf.com"),
        ("cardnav", "https://aixuvo.top/products/p1", {"platform": "自建站"}, "dujiao", "aixuvo.top"),
        ("aiapiprice", "https://123456787kelie.top/?cid=1", {}, "acg_faka", "123456787kelie.top"),
        ("plati_market", "https://plati.market/itm/1", {}, "digiseller", "plati.market"),
        ("openprice", "https://www.kmdian.com/item/KM1", {"platform": "卡密小店"}, "kmdian", "kmdian.com"),
        ("openprice", "https://goodyhop.com/products/1", {"platform": "自建站"}, "dujiao", "goodyhop.com"),
        ("openprice", "https://customshop.example/products/1", {"platform": "自建站"}, "independent", "customshop.example"),
        ("fivesim", "https://5sim.net/free", {}, "direct", "5sim.net"),
        ("aiguangchang", "https://www.aiguangchang.cn/site/20", {"system_name": "独角兽", "system_key": "aiaimallss"}, "dujiao", ""),
        ("aiguangchang", "https://www.aiguangchang.cn/site/99", {"system_name": "AI 站点通用", "system_key": "ai_shop"}, "unknown", ""),
        ("aiapiprice", "https://aiapiprice.com/api-transit/00ccc-cn", {"domain": "00ccc.cn"}, "unknown", ""),
        # 防误判护栏：不能读非聚合站 specs.platform，也不能用 16688/cat 子串匹配
        ("driffle", "https://driffle.com/p/1", {"platform": "Steam"}, "direct", "driffle.com"),
        ("quanqusou", "https://jzai1688.com/products/gpt", {"data_platform": "ChatGPT"}, "independent", "jzai1688.com"),
        ("quanqusou", "https://catcard.uk/products/91/", {"data_platform": "Gemini"}, "independent", "catcard.uk"),
    ]
    for sid, url, specs, exp_plat, exp_dom in cases:
        plat, dom = resolve_offer_origin(source_id=sid, url=url, specs=specs)
        assert plat == exp_plat and plat in ALLOWED_ORIGIN_PLATFORMS, f"failed plat for {sid} {url}: got {plat}"
        assert dom == exp_dom, f"failed dom for {sid} {url}: got {dom}"

        # 直接构造 SupplyOffer 也应自动补全相同值
        off = SupplyOffer(
            source_id=sid,
            external_id="id-1",
            title="Test",
            fetched_at="2026-12-04T00:00:00+00:00",
            url=url,
            specs=specs,
        )
        assert off.origin_platform == exp_plat
        assert off.origin_domain == exp_dom

    # 卡密小店仍保持 manual_only（未验证对接接口前默认保守）
    assert classify_offer_automation(source_id="openprice", url="https://www.kmdian.com/item/KM1", origin_platform="kmdian") == ("manual_only", "需人工下单")
    # AI广场识别出的独角兽站归入发卡对接，AI 站点通用归入纯比价参照
    assert classify_offer_automation(source_id="aiguangchang", url="https://www.aiguangchang.cn/site/20", origin_platform="dujiao") == ("faka_dock", "发卡一键对接 · 独角数卡 (Dujiao-Next)")
    assert classify_offer_automation(source_id="aiguangchang", url="https://www.aiguangchang.cn/site/99", origin_platform="unknown") == ("radar_ref", "纯比价参照")

    with pytest.raises(ValidationError):
        SupplyOffer(
            source_id="openprice",
            external_id="bad-origin",
            title="X",
            fetched_at="2026-12-04T00:00:00+00:00",
            origin_platform="nonexistent_platform",
        )

    # 协议级基类默认底层平台：即便部署在测试自定义域名也能自动标出 acg_faka / dujiao
    acg = AcgFakaAdapter(
        SourceMeta(
            source_id="custom_acg",
            display_name="Custom ACG",
            section=1,
            section_name="S1",
            homepage="https://acg.example",
        ),
        base_url="https://acg.example",
    )
    acg_offer = acg.make_offer(external_id="1", title="ACG Item", url="https://acg.example/item/1")
    assert acg_offer.origin_platform == "acg_faka"
    assert acg_offer.origin_domain == "acg.example"

    dj = DujiaoNextAdapter(
        SourceMeta(
            source_id="custom_dujiao",
            display_name="Custom Dujiao",
            section=1,
            section_name="S1",
            homepage="https://dj.example",
        ),
        base_url="https://dj.example",
    )
    dj_offer = dj.make_offer(external_id="2", title="DJ Item", url="https://dj.example/products/2")
    assert dj_offer.origin_platform == "dujiao"
    assert dj_offer.origin_domain == "dj.example"


def test_new_2026_12_07_sources_and_origin_guards() -> None:
    """Offline tests for aiprice_club, nine_aipay, yitai_ai, and upgraded AI z2u parser."""
    from supply.adapters.aggregators_extra import (
        AiPriceClubAdapter,
        NineAiPayAdapter,
    )
    from supply.adapters.sec7_gaming_gift_apis import _parse_z2u_offers
    from supply.fulfillment import classify_offer_automation

    # 1. AiPriceClubAdapter compact JSON parsing + currency + origin normalization
    ap_payload = {
        "v": 1,
        "s": [
            ["h1", "源头店A", "https://wzyp.cn/shop/a1", 1796586249000, 51.0, 1, 0, 0, "链动小铺", "ldxp-a1", 0],
            ["h2", "独立站B", "https://demoai.example", 1796586249000, 60.0, 1, 0, 0, "", "indep-b", 0],
        ],
        "c": ["Plus", "中转"],
        "u": ["$"],
        "p": [
            [0, 0, "Gemini Pro 3M", 18.5, None, "https://wzyp.cn/item/g3m", 12, 1, 1796586249000, 75.2, "h1:g3m", "gemini-pro"],
            [1, 1, "Relay Quota $10", 7.2, 0, "https://demoai.example/p/1", 0, 0, 1796586249000, 62.0, "h2:r1", "api-gateway"],
        ],
    }
    ap_res = AiPriceClubAdapter().fetch(
        _StubHttpClient({
            "https://aiprice.club/api/shop-products.json": HttpResponse(
                url="https://aiprice.club/api/shop-products.json",
                status_code=200,
                text=json.dumps(ap_payload),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert ap_res.status == FetchStatus.OK and len(ap_res.offers) == 2
    o0, o1 = ap_res.offers
    assert o0.price == 18.5 and o0.currency == "CNY" and o0.in_stock is True and o0.stock_count == 12
    assert o0.origin_platform == "ldxp" and o0.origin_domain == "wzyp.cn"
    assert o0.source_updated_at.startswith("2026-")
    assert o1.price == 7.2 and o1.currency == "USD" and o1.in_stock is False and o1.category == "ai_api"
    assert o1.origin_platform == "independent" and o1.origin_domain == "demoai.example"

    # 2. NineAiPayAdapter storefront parsing (price vs retailPrice + origin_domain suppression)
    nine_payload = {
        "offers": [
            {
                "id": "101",
                "supplierId": "7",
                "name": "ChatGPT Plus 官方代充",
                "category": "GPT",
                "specs": "独享月卡",
                "delivery": "<p>30天质保</p>",
                "supplier": "词元连接",
                "supplierMerchantId": "60282",
                "supplierCertified": True,
                "platform": "16688",
                "price": 109.0,
                "retailPrice": 128.0,
                "coverUrl": "/uploads/c1.webp",
                "stockStatus": "in_stock",
                "stockQuantity": 20,
                "status": "published",
                "riskPaused": False,
                "deletedAt": None,
                "riskTags": ["官充"],
                "syncedAt": "2026-12-06T19:00:00Z",
            },
            {
                "id": "102",
                "supplierId": "8",
                "name": "Deleted Offer",
                "platform": "链动小铺",
                "price": 50.0,
                "status": "published",
                "deletedAt": "2026-12-06T00:00:00Z",
            },
        ]
    }
    nine_res = NineAiPayAdapter().fetch(
        _StubHttpClient({
            "https://9aipay.com/api/storefront": HttpResponse(
                url="https://9aipay.com/api/storefront",
                status_code=200,
                text=json.dumps(nine_payload),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert nine_res.status == FetchStatus.OK and len(nine_res.offers) == 1
    no = nine_res.offers[0]
    assert no.price == 109.0 and no.original_price == 128.0 and no.currency == "CNY"
    assert no.in_stock is True and no.stock_count == 20
    assert no.url == "https://9aipay.com/offers/101"
    assert no.origin_platform == "faka_16688" and no.origin_domain == ""
    assert classify_offer_automation(source_id=no.source_id, url=no.url, origin_platform=no.origin_platform) == (
        "faka_dock",
        "发卡一键对接 · 16688卡网",
    )

    # 3. yitai_ai registered as AcgFakaAdapter with SSOT acg_faka origin
    reg = build_default_registry()
    yitai = reg.get("yitai_ai")
    assert yitai is not None and isinstance(yitai, AcgFakaAdapter)
    yt_offer = yitai.make_offer(external_id="9", title="Gemini Pro", url="https://google7676.top/?cid=9")
    assert yt_offer.origin_platform == "acg_faka" and yt_offer.origin_domain == "google7676.top"

    # 4. Upgraded Z2U AI parser on div.itemList card markup
    z2u_html = (
        '<div class="col-xs-12 col-md-3 itemList giftcard">'
        '<a class="productCardStyle-3" href="/product-7942/CG-Plus-Account.html">'
        '<div class="productPhoto"><img class="pcProductImg" lay-src="https://img.z2u.com/a.webp"/></div>'
        '<div class="productName"><span class="title">ChatGPT Plus 1 Month Exclusive Account</span></div>'
        '<h3 class="subtitle"><span class="fromCountry">Global</span> <span class="fromAttr">Account</span></h3>'
        '<div class="priceBar"><div class="offerItem"><span class="numberTxt">19 Offers</span></div>'
        '<div class="priceItem"><span class="smallTxt">from</span><span class="priceTxt">$6.8</span></div></div>'
        '</a></div>'
    )
    z2u_adp = reg.get("z2u")
    assert z2u_adp is not None
    z2u_offers = _parse_z2u_offers(
        z2u_adp,
        HttpResponse(url="https://www.z2u.com/chatgpt/accounts-5-20670", status_code=200, text=z2u_html),
        "2026-12-07T00:00:00+00:00",
    )
    assert len(z2u_offers) == 1
    assert z2u_offers[0].price == 6.8 and z2u_offers[0].currency == "USD"
    assert z2u_offers[0].category == "ai_subscription"
    assert z2u_offers[0].url == "https://www.z2u.com/product-7942/CG-Plus-Account.html"
    assert z2u_offers[0].specs["offers_hint"] == "19 Offers"


def test_hidden_gems_2026_12_07_adapters() -> None:
    """Offline unit tests for 7 new aggregators, 3 custom shops, and AcgFaka max_detail_fetches guardrail."""
    from supply.adapters.aggregators_extra import (
        AiHaotanAdapter,
        BiWuAiAdapter,
        KawangHubAdapter,
        MengzeShopAdapter,
        OpenPriceCcAdapter,
        PriceAiCcAdapter,
        PriceMemoAdapter,
    )
    from supply.adapters.sec1_radar_cardnets import (
        FanxiaoqinAdapter,
        _parse_accountboy,
        _parse_buyaccs,
    )

    reg = build_default_registry()

    # 1. PriceMemoAdapter (0.00 promo filtered, valid row mapped to ldxp / wzyp.cn)
    pm_payload = {
        "total": 2,
        "items": [
            {
                "product_slug": "promo",
                "product_name": "免费引流",
                "representative": {"id": 1, "original_name": "Free Promo", "price": "0.00", "currency": "CNY", "source_url": "https://wzyp.cn/item/free"},
            },
            {
                "product_slug": "gpt-plus",
                "product_name": "ChatGPT Plus",
                "offer_count": 12,
                "representative": {
                    "id": 88,
                    "original_name": "ChatGPT Plus 代充月卡",
                    "price": "108.00",
                    "market_price": "140.00",
                    "currency": "CNY",
                    "stock_count": 5,
                    "stock_status": "in_stock",
                    "auto_delivery": True,
                    "warranty": "30天质保",
                    "shop_name": "源头小铺",
                    "source_platform": "ldxp",
                    "source_url": "https://wzyp.cn/item/abc?utm_source=pm",
                    "last_seen_at": "2026-12-06T20:00:00Z",
                },
            },
        ],
    }
    pm_res = PriceMemoAdapter().fetch(
        _StubHttpClient({"https://ai.pricememo.cn/api/v1/catalog/groups": HttpResponse(url="https://ai.pricememo.cn/api/v1/catalog/groups", status_code=200, text=json.dumps(pm_payload))}),  # type: ignore[arg-type]
        {},
    )
    assert pm_res.status == FetchStatus.OK and len(pm_res.offers) == 1
    pm_o = pm_res.offers[0]
    assert pm_o.price == 108.0 and pm_o.original_price == 140.0 and pm_o.origin_platform == "ldxp" and pm_o.origin_domain == "wzyp.cn"
    assert pm_o.url == "https://wzyp.cn/item/abc"

    # 2. KawangHubAdapter
    kh_payload = {
        "total": 1,
        "page": 1,
        "pageSize": 100,
        "items": [
            {"name": "Gemini Ultra 成品", "price": 180, "stockCount": 9, "itemUrl": "https://wzyp.cn/item/k1", "category": "Gemini", "group": "Gemini", "shopId": "s1", "shopName": "星店", "shopUrl": "https://pay.ldxp.cn/shop/s1"}
        ],
    }
    kh_res = KawangHubAdapter().fetch(
        _StubHttpClient({"https://kawanghub.com/api/items": HttpResponse(url="https://kawanghub.com/api/items", status_code=200, text=json.dumps(kh_payload))}),  # type: ignore[arg-type]
        {},
    )
    assert kh_res.status == FetchStatus.OK and len(kh_res.offers) == 1
    assert kh_res.offers[0].origin_platform == "ldxp" and kh_res.offers[0].origin_domain == "wzyp.cn"

    # 3. BiWuAiAdapter & PriceAiCcAdapter (429 graceful handling on PriceAiCc)
    bw_payload = {
        "total": 1,
        "rows": [
            {
                "offer": {
                    "id": "bw-1",
                    "sourceTitle": "Claude Pro 官充",
                    "price": 135,
                    "currency": "CNY",
                    "status": "in_stock",
                    "stockCount": 4,
                    "url": "https://wzyp.cn/item/bw1",
                    "shopUrl": "https://wzyp.cn/shop/s2",
                    "sourceStoreName": "比物A店",
                },
                "product": {"platform": "Claude", "name": "Claude Pro"},
            }
        ],
    }
    bw_res = BiWuAiAdapter().fetch(
        _StubHttpClient({
            "https://biwu.ai/api/offers?limit=200&offset=0": HttpResponse(url="https://biwu.ai/api/offers", status_code=200, text=json.dumps(bw_payload)),
            "https://biwu.ai/api/offers": HttpResponse(url="https://biwu.ai/api/offers", status_code=200, text=json.dumps({"total": 1, "rows": []})),
        }),  # type: ignore[arg-type]
        {},
    )
    assert bw_res.status == FetchStatus.OK and len(bw_res.offers) == 1
    assert bw_res.offers[0].origin_platform == "ldxp" and bw_res.offers[0].origin_domain == "wzyp.cn"

    pa_res = PriceAiCcAdapter().fetch(
        _StubHttpClient({
            "https://priceai.cc/api/offers?limit=30&offset=0": HttpResponse(url="https://priceai.cc/api/offers", status_code=200, text=json.dumps(bw_payload)),
            "https://priceai.cc/api/offers?limit=30&offset=30": HttpResponse(url="https://priceai.cc/api/offers", status_code=429, text='{"error":"rate_limit"}'),
        }),  # type: ignore[arg-type]
        {},
    )
    assert pa_res.status == FetchStatus.PARTIAL and len(pa_res.offers) == 1

    # 4. OpenPriceCcAdapter (both RSC payload + static HTML product card markup)
    rsc_inner = json.dumps({"id": "opc-1", "title": "Gemini Pro 年卡", "price": 12.5, "status": "in_stock", "url": "https://wzyp.cn/item/g1", "shopName": "棉被铺", "shopUrl": "https://wzyp.cn/shop/CG", "channelType": "ldxp", "category": "Gemini", "platform": "Gemini", "updatedAt": "2026-12-06T20:00:00Z"})
    rsc_line = f'a:["$","div",null,{{"items":[{rsc_inner}]}}]\n'
    rsc_html = f'<script>self.__next_f.push([1,{json.dumps(rsc_line)}])</script>'
    card_html = (
        '<h1>ChatGPT Plus 充值</h1><div class="rounded-xl">'
        '<div><div><a href="https://wzyp.cn/shop/9shop?utm_medium=merchant_shop" target="_blank">9号小铺</a>'
        '<div><span>链动小铺</span></div></div><div><span>库存 5</span></div></div>'
        '<div class="break-words">Plus 2.6兑换码</div>'
        '<div><div class="items-baseline"><span>¥</span><span>92.59</span></div>'
        '<div><a href="https://wzyp.cn/item/4lbgam?source=openprice&utm_source=openprice&utm_medium=card_offer&utm_content=offer-5708">前往购买</a></div></div>'
        '</div>'
    )
    opc_res = OpenPriceCcAdapter().fetch(
        _StubHttpClient({
            "https://www.openprice.cc/sitemap.xml": HttpResponse(url="https://www.openprice.cc/sitemap.xml", status_code=200, text="<urlset><url><loc>https://www.openprice.cc/card-products/all</loc></url><url><loc>https://www.openprice.cc/card-products/chatgpt-plus-recharge</loc></url></urlset>"),
            "https://www.openprice.cc/card-products/all": HttpResponse(url="https://www.openprice.cc/card-products/all", status_code=200, text=rsc_html),
            "https://www.openprice.cc/card-products/chatgpt-plus-recharge": HttpResponse(url="https://www.openprice.cc/card-products/chatgpt-plus-recharge", status_code=200, text=card_html),
        }),  # type: ignore[arg-type]
        {},
    )
    assert opc_res.status == FetchStatus.OK and len(opc_res.offers) == 2
    assert opc_res.offers[0].origin_platform == "ldxp" and opc_res.offers[0].origin_domain == "wzyp.cn"
    assert opc_res.offers[1].external_id == "5708" and opc_res.offers[1].price == 92.59 and opc_res.offers[1].url == "https://wzyp.cn/item/4lbgam" and opc_res.offers[1].stock_count == 5

    # 5. AiHaotanAdapter & MengzeShopAdapter
    ah_res = AiHaotanAdapter().fetch(
        _StubHttpClient({
            "https://aihaotan.com/api/goods": HttpResponse(
                url="https://aihaotan.com/api/goods",
                status_code=200,
                text=json.dumps([{"guid": "g1", "title": "Grok 成品", "price": 66, "stock": 10, "shopName": "梦泽", "shopKey": "mengze", "shopUrl": "https://pay.ldxp.cn/shop/mengze", "linkUrl": "https://wzyp.cn/item/g1", "desc": "<p>售后24小时</p>", "updateTime": "2026-12-07"}]),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert ah_res.status == FetchStatus.OK and ah_res.offers[0].origin_platform == "ldxp" and "售后24小时" in ah_res.offers[0].detail_markdown

    mz_res = MengzeShopAdapter().fetch(
        _StubHttpClient({
            "https://compare.mengzeshop.com/api/items": HttpResponse(
                url="https://compare.mengzeshop.com/api/items",
                status_code=200,
                text=json.dumps({
                    "totalPages": 1,
                    "items": [
                        {"uid": "liandong:1", "shopId": "liandong", "shopName": "梦泽AI", "shopShortName": "梦泽AI", "shopUrl": "https://wzyp.cn/shop/mengze", "buyerUrl": "https://wzyp.cn/item/mz1", "title": "Claude 接码", "price": 1.7, "category": "接码", "stockStatus": "in_stock", "stockCount": 20, "onSale": True, "descriptionLines": ["自建接码"]},
                        {"uid": "liandong:2", "title": "下架品", "price": 9, "buyerUrl": "https://wzyp.cn/item/mz2", "onSale": False},
                    ],
                }),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert mz_res.status == FetchStatus.OK and len(mz_res.offers) == 1 and mz_res.offers[0].origin_platform == "ldxp"

    # 6. FanxiaoqinAdapter (rmbPrice preferred -> CNY, usdt stored in specs)
    fx_res = FanxiaoqinAdapter().fetch(
        _StubHttpClient({
            "https://shop.fanxiaoqin0852.com/api/products": HttpResponse(
                url="https://shop.fanxiaoqin0852.com/api/products",
                status_code=200,
                text=json.dumps({
                    "products": [
                        {"id": "p1", "name": "Grok Plus 独享", "price": 7.48, "rmbPrice": 52.0, "stock": 11, "saleEnabled": True, "purchaseAvailable": True, "categoryName": "Grok", "description": "独享月卡"},
                        {"id": "p2", "name": "Disabled", "price": 1.0, "rmbPrice": 7.0, "saleEnabled": False},
                    ]
                }),
            )
        }),  # type: ignore[arg-type]
        {},
    )
    assert fx_res.status == FetchStatus.OK and len(fx_res.offers) == 1
    assert fx_res.offers[0].price == 52.0 and fx_res.offers[0].currency == "CNY" and fx_res.offers[0].specs["usdt_price"] == 7.48

    # 7. _parse_buyaccs & _parse_accountboy
    ba_adp = reg.get("buyaccs")
    assert ba_adp is not None
    ba_html = '<table><tr class="product-row" data-product-id="78" data-product-name="Gmail.com 2024 PVA 2FA" data-price="2.3" data-stock="58" data-stock-state="in"><td>Gmail.com 2024 PVA 2FA</td></tr></table>'
    ba_offers = _parse_buyaccs(ba_adp, HttpResponse(url="https://buyaccs.com/en/", status_code=200, text=ba_html), "2026-12-07T00:00:00+00:00")
    assert len(ba_offers) == 1 and ba_offers[0].price == 2.3 and ba_offers[0].currency == "USD" and ba_offers[0].stock_count == 58 and "PVA" in ba_offers[0].tags

    ab_adp = reg.get("accountboy")
    assert ab_adp is not None
    ab_html = '<h1>ChatGPT 账号</h1><div class="sku-item" data-id="parent"><span class="name-text">账号</span></div><div class="sku-item isLeaf" data-id="1578300895"><span class="name-text">30天独享</span><span class="price">￥ 139.00</span></div>'
    ab_offers = _parse_accountboy(ab_adp, HttpResponse(url="https://accountboy.com/zh-cn-cny/buy-chatai", status_code=200, text=ab_html), "2026-12-07T00:00:00+00:00")
    assert len(ab_offers) == 1 and ab_offers[0].price == 139.0 and ab_offers[0].currency == "CNY" and "ChatGPT" in ab_offers[0].title and ab_offers[0].url.endswith("?id=1578300895")

    # 8. AcgFaka max_detail_fetches guardrail skips commodityDetail when items > limit
    guard_adp = AcgFakaAdapter(
        SourceMeta(source_id="tcc99", display_name="TCC99", section=1, section_name="S1", homepage="https://tcc99.top"),
        base_url="https://tcc99.top",
        max_detail_fetches=1,
    )
    stub_acg = _StubHttpClient({
        "https://tcc99.top/user/api/index/data": HttpResponse(url="https://tcc99.top/user/api/index/data", status_code=200, text=json.dumps({"data": [{"id": 1, "name": "Gmail"}]})),
        "https://tcc99.top/user/api/index/commodity?category_id=1": HttpResponse(
            url="https://tcc99.top/user/api/index/commodity?category_id=1",
            status_code=200,
            text=json.dumps({"data": [{"id": 10, "name": "Gmail A", "price": "2.5", "stock": "9", "delivery_way": 0}, {"id": 11, "name": "Gmail B", "price": "3.5", "stock": "4", "delivery_way": 0}]}),
        ),
    })
    guard_res = guard_adp.fetch(stub_acg, {})  # type: ignore[arg-type]
    assert guard_res.status == FetchStatus.OK and len(guard_res.offers) == 2 and "跳过详情页" in guard_res.data_quality_notes

    # 9. parse_html_soup suppresses XMLParsedAsHTMLWarning cleanly on XML-prefixed product HTML
    import warnings
    from bs4 import XMLParsedAsHTMLWarning
    from supply.base import parse_html_soup

    with warnings.catch_warnings(record=True) as caught:
        soup = parse_html_soup('<?xml version="1.0"?><p>hello</p>')
    assert soup.get_text(strip=True) == "hello"
    assert not any(issubclass(w.category, XMLParsedAsHTMLWarning) for w in caught)



