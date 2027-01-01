# -*- coding: utf-8 -*-
"""极简扁平 Item 契约与 gateway 网页/分页/搜索/真实币种排序/跳转路由离线回归测试。"""
from __future__ import annotations

import math
from typing import Optional

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from catalog.schema import Item, item_from_doc
from catalog.seed import SAMPLE_ITEMS
from catalog.store import CatalogPage, StoreError
from core.search_utils import matches_search_tokens
from gateway.app import create_app

_CUR_RANK = {"CNY": 0, "RMB": 0, "": 0, "USD": 1, "EUR": 2, "GBP": 3}


class FakeItemStore:
    """用于离线测试的内存仓储（实现分页、多词搜索、币种分组排序与客观分类计数）。"""

    def __init__(self, items: list[Item], fail_error: Optional[str] = None) -> None:
        self._items = list(items)
        self._fail_error = fail_error

    def ping(self) -> None:
        if self._fail_error:
            raise StoreError(self._fail_error)

    def list_items(self, category: Optional[str] = None) -> list[Item]:
        if self._fail_error:
            raise StoreError(self._fail_error)
        items = [i for i in self._items if i.enabled]
        if category:
            items = [i for i in items if i.category == category]
        return sorted(items, key=lambda i: (-i.rank_score, i.slug))

    def list_categories(self) -> list[str]:
        return [name for name, _ in self.list_category_counts()]

    def list_category_counts(self) -> list[tuple[str, int]]:
        if self._fail_error:
            raise StoreError(self._fail_error)
        counts: dict[str, int] = {}
        for item in self._items:
            if item.enabled and item.category:
                counts[item.category] = counts.get(item.category, 0) + 1
        return sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))

    def query_items(
        self,
        *,
        category: Optional[str] = None,
        q: Optional[str] = None,
        sort: str = "default",
        page: int = 1,
        page_size: int = 24,
    ) -> CatalogPage:
        if self._fail_error:
            raise StoreError(self._fail_error)
        items = [i for i in self._items if i.enabled]
        if category and category.strip():
            items = [i for i in items if i.category == category.strip()]
        if q and q.strip():
            items = [
                item
                for item in items
                if matches_search_tokens(
                    (
                        item.title,
                        item.summary,
                        item.category,
                        item.tags,
                        item.source_label,
                        item.slug,
                    ),
                    q,
                )
            ]

        if sort == "price_asc":
            items.sort(
                key=lambda i: (
                    1 if i.price_value is None else 0,
                    _CUR_RANK.get(i.currency, 4),
                    i.currency,
                    i.price_value or 0.0,
                    i.slug,
                )
            )
        elif sort == "price_desc":
            items.sort(
                key=lambda i: (
                    1 if i.price_value is None else 0,
                    _CUR_RANK.get(i.currency, 4),
                    i.currency,
                    -(i.price_value or 0.0),
                    i.slug,
                )
            )
        else:
            items.sort(key=lambda i: (-i.rank_score, i.slug))

        safe_size = min(max(1, int(page_size)), 60)
        total = len(items)
        total_pages = max(1, math.ceil(total / safe_size)) if total > 0 else 1
        safe_page = min(max(1, int(page)), total_pages) if total > 0 else 1
        start = (safe_page - 1) * safe_size
        return CatalogPage(
            items=items[start : start + safe_size],
            total=total,
            page=safe_page,
            page_size=safe_size,
            total_pages=total_pages,
        )

    def get_by_slug(self, slug: str) -> Optional[Item]:
        if self._fail_error:
            raise StoreError(self._fail_error)
        for i in self._items:
            if i.slug == slug and i.enabled:
                return i
        return None


def test_item_schema_validation_and_helpers() -> None:
    doc = {
        "_id": "mongo-oid-123",
        "slug": "demo-item_1",
        "title": "  测试条目  ",
        "price": "免费",
        "price_value": 0,
        "currency": "cny",
        "tags": ["免费", " ", "在线"],
        "unknown_extra_field": "ignored",
    }
    item = item_from_doc(doc)
    assert item.slug == "demo-item_1"
    assert item.title == "测试条目"
    assert item.price == "免费"
    assert item.price_value == 0.0
    assert item.currency == "CNY"
    assert item.tags == ["免费", "在线"]

    with pytest.raises(ValidationError):
        Item(slug="bad slug!", title="Valid")

    with pytest.raises(ValidationError):
        Item(slug="valid-slug", title="   ")

    with pytest.raises(ValidationError):
        Item(slug="valid-slug", title="Valid", url="javascript:alert(1)")

    with pytest.raises(ValidationError):
        Item(slug="valid-slug", title="Valid", cover="javascript:alert(1)")

    with pytest.raises(ValidationError):
        Item(slug="valid-slug", title="Valid", price_value=-1.0)


def test_index_renders_cards_filters_and_hides_disabled_or_url() -> None:
    hidden_item = Item(
        slug="hidden-draft",
        title="未上架草稿",
        category="草稿",
        enabled=False,
        url="https://example.com/hidden",
    )
    store = FakeItemStore(SAMPLE_ITEMS + [hidden_item])
    client = TestClient(create_app(store=store))

    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text
    assert "ChatGPT Plus 独立账号" in html
    assert "Python 工程化实战手册" in html
    assert "JSON 格式化与对比工具" in html
    assert "深空回响 · 科幻短篇集" in html
    assert "¥38/月" in html
    assert "免费" in html
    assert 'aria-label="商品分类"' in html
    assert "在线 4 件" not in html
    assert "未上架草稿" not in html
    assert "https://example.com/go/" not in html

    cat_resp = client.get("/?category=电子书")
    assert cat_resp.status_code == 200
    assert "Python 工程化实战手册" in cat_resp.text
    assert "ChatGPT Plus 独立账号" not in cat_resp.text


def test_index_search_sort_and_pagination() -> None:
    bulk_items: list[Item] = [
        Item(
            slug=f"item-{idx:03d}",
            title=f"软件授权 #{idx}",
            summary="正版软件特惠" if idx != 5 else "特定关键词 AdGuard 正版",
            category="正版软件",
            price=f"¥{10 + idx}",
            price_value=float(10 + idx),
            currency="CNY",
            original_price=f"¥{20 + idx}" if idx == 1 else "",
            rank_score=float(100 - idx),
            source_label="数码荔枝",
            url=f"https://example.com/item/{idx}",
        )
        for idx in range(1, 31)
    ]
    bulk_items.append(
        Item(
            slug="usd-item",
            title="海外软件 USD",
            category="正版软件",
            price="$5",
            price_value=5.0,
            currency="USD",
            rank_score=50.0,
            url="https://example.com/usd",
        )
    )
    bulk_items.append(
        Item(
            slug="unpriced-last",
            title="未定价软件咨询",
            category="正版软件",
            price="见详情",
            price_value=None,
            currency="",
            rank_score=200.0,
            url="https://example.com/unpriced",
        )
    )
    client = TestClient(create_app(store=FakeItemStore(bulk_items)))

    # 默认首页一页 24 条
    p1 = client.get("/")
    assert p1.status_code == 200
    assert "共 <strong>32</strong> 件商品" in p1.text
    assert "第 1 / 2 页" in p1.text
    assert "¥21" in p1.text  # original_price 划线原价
    assert "默认排序" in p1.text

    # 第二页与超界页码夹逼
    p2 = client.get("/?page=2")
    assert p2.status_code == 200
    assert "第 2 / 2 页" in p2.text
    assert "软件授权 #30" in p2.text
    assert "软件授权 #1<" not in p2.text

    p_over = client.get("/?page=999")
    assert p_over.status_code == 200
    assert "第 2 / 2 页" in p_over.text

    # 价格升序：按真实币种分组（CNY 先于 USD），price_value=None 沉底
    asc = client.get("/?sort=price_asc")
    assert asc.status_code == 200
    assert asc.text.index("软件授权 #1<") < asc.text.index("软件授权 #2<")
    assert "海外软件 USD" not in asc.text  # 30 条 CNY 排在 USD 前面，故 USD 在第 2 页
    assert "未定价软件咨询" not in asc.text

    # 价格降序
    desc = client.get("/?sort=price_desc")
    assert desc.status_code == 200
    assert desc.text.index("软件授权 #30<") < desc.text.index("软件授权 #29<")

    # 关键词检索
    search = client.get("/?q=AdGuard")
    assert search.status_code == 200
    assert "软件授权 #5" in search.text
    assert "软件授权 #1<" not in search.text


def test_detail_page_renders_two_blocks_and_sanitizes_markdown() -> None:
    rich_item = Item(
        slug="xss-check",
        title="安全测试条目",
        summary="验证引用、表格与脚本过滤",
        category="在线工具",
        tags=["标签1", "标签2", "标签3", "标签4"],
        price="免费",
        source_label="官方渠道",
        updated_at="2026-12-02T01:00:00+00:00",
        url="https://example.com/tool",
        content=(
            "> 这是一条提示引用。\n\n"
            "| 项目 | 值 |\n| --- | --- |\n| 费用 | 免费 |\n\n"
            "- 第一步：打开页面\n\n"
            "![本地截图](/static/images/demo.png)\n\n"
            "![外链图片](https://example.com/pic.png)\n\n"
            "![恶意图](javascript:alert(3))\n\n"
            "<script>alert(1)</script>\n\n"
            "[点我](javascript:alert(2))"
        ),
    )
    plain_article = Item(
        slug="plain-article",
        title="纯介绍文章",
        summary="没有外部链接时不应出现跳转按钮",
        content="正文内容",
        url="",
    )
    client = TestClient(create_app(store=FakeItemStore([rich_item, plain_article])))

    resp = client.get("/p/xss-check")
    assert resp.status_code == 200
    html = resp.text
    assert "<blockquote>" in html
    assert "<table>" in html
    assert "<ul>" in html
    assert 'src="/static/images/demo.png"' in html
    assert 'src="https://example.com/pic.png"' in html
    assert 'loading="lazy"' in html
    assert "渠道：官方渠道" in html
    assert "javascript:alert(3)" not in html
    assert "前往查看" in html
    assert "/go/xss-check" in html
    assert "标签4" not in html
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "javascript:alert(2)" not in html

    no_btn = client.get("/p/plain-article")
    assert no_btn.status_code == 200
    assert "前往查看" not in no_btn.text
    assert "/go/plain-article" not in no_btn.text


def test_outbound_redirect_and_error_states() -> None:
    no_url_item = Item(slug="no-url-item", title="无外链条目", url="")
    disabled_item = Item(slug="disabled-item", title="下架条目", url="https://example.com/x", enabled=False)
    store = FakeItemStore(SAMPLE_ITEMS + [no_url_item, disabled_item])
    client = TestClient(create_app(store=store))

    ok_go = client.get("/go/json-format-tool", follow_redirects=False)
    assert ok_go.status_code == 302
    assert ok_go.headers["location"] == "https://example.com/go/json-format-tool"

    assert client.get("/go/no-url-item", follow_redirects=False).status_code == 404
    assert client.get("/p/disabled-item").status_code == 404
    assert client.get("/go/disabled-item", follow_redirects=False).status_code == 404
    assert client.get("/p/not-found").status_code == 404
    assert client.get("/go/not-found", follow_redirects=False).status_code == 404

    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    svg_resp = client.get("/static/images/cover-ai.svg")
    assert svg_resp.status_code == 200
    assert "svg" in svg_resp.headers.get("content-type", "")


def test_store_error_fails_closed_with_503() -> None:
    broken_store = FakeItemStore([], fail_error="MongoDB unreachable")
    client = TestClient(create_app(store=broken_store))

    assert client.get("/").status_code == 503
    assert client.get("/p/chatgpt-plus-solo").status_code == 503
    health = client.get("/healthz")
    assert health.status_code == 503
    assert health.json() == {"status": "degraded"}


def test_outbound_custom_override_and_affiliate_params() -> None:
    nf_item = Item(
        slug="s-nf-1",
        title="银河录像局合租",
        source_id="nf_video",
        url="https://nf.video/goods/18?from=list",
    )
    gpt_item = Item(
        slug="s-iq6-1",
        title="GPT Plus 月卡",
        source_id="ai_iq6",
        url="https://ai.iq6.cn/products/gpt",
    )
    app = create_app(
        store=FakeItemStore([nf_item, gpt_item]),
        custom_outbound_urls={"ai.iq6.cn/products/gpt": "https://myshop.example/buy/gpt"},
        affiliate_query_params={"nf_video": {"aff": "mycode88"}},
    )
    client = TestClient(app)

    r_custom = client.get("/go/s-iq6-1", follow_redirects=False)
    assert r_custom.status_code == 302
    assert r_custom.headers["location"] == "https://myshop.example/buy/gpt"

    r_aff = client.get("/go/s-nf-1", follow_redirects=False)
    assert r_aff.status_code == 302
    assert r_aff.headers["location"] == "https://nf.video/goods/18?from=list&aff=mycode88"


def test_seo_endpoints_markup_privacy_and_telemetry_resilience() -> None:
    class _FakeTelemetry:
        def __init__(self, fail: bool = False) -> None:
            self.fail = fail
            self.events: list[dict[str, str]] = []

        def record_event(self, **kwargs: str) -> None:
            if self.fail:
                raise RuntimeError("telemetry db down")
            self.events.append(kwargs)

        def get_summary(self, *, days: int = 7) -> dict:
            return {"days": days, "total_views": len(self.events), "total_clicks": 0, "by_route": {}, "top_clicked": [], "top_viewed": []}

    markup_item = Item(
        slug="self-gpt-plus",
        title="GPT Plus 自营月卡",
        summary="30天质保",
        category="AI 订阅",
        price="¥139/月",
        price_value=139.0,
        currency="CNY",
        source_id="self",
        source_label="不应暴露的上游标签",
        route_type="markup",
        url="https://ldxp.example/buy/gpt",
        updated_at="2026-12-02T00:00:00+00:00",
    )
    cps_item = Item(
        slug="cps-nf",
        title="银河 GPT 拼车",
        source_id="nf_video",
        source_label="银河录像局",
        route_type="cps",
        url="https://nf.video/goods/18",
    )
    tel = _FakeTelemetry()
    client = TestClient(create_app(store=FakeItemStore([markup_item, cps_item]), telemetry=tel))

    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    assert "Sitemap:" in robots.text and "/sitemap.xml" in robots.text

    sitemap = client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    assert "application/xml" in sitemap.headers.get("content-type", "")
    assert "/p/self-gpt-plus" in sitemap.text
    assert "/p/cps-nf" in sitemap.text

    det = client.get("/p/self-gpt-plus")
    assert det.status_code == 200
    assert 'type="application/ld+json"' in det.text
    assert '"@type": "Product"' in det.text
    assert "渠道：不应暴露的上游标签" not in det.text

    go = client.get("/go/self-gpt-plus", follow_redirects=False)
    assert go.status_code == 302
    assert [(e["event_type"], e["route_type"], e["slug"]) for e in tel.events] == [
        ("view", "markup", "self-gpt-plus"),
        ("outbound_click", "markup", "self-gpt-plus"),
    ]

    # telemetry 异常时绝对不阻断正常详情页与 302 跳转
    broken_tel_client = TestClient(create_app(store=FakeItemStore([cps_item]), telemetry=_FakeTelemetry(fail=True)))
    assert broken_tel_client.get("/p/cps-nf").status_code == 200
    assert broken_tel_client.get("/go/cps-nf", follow_redirects=False).status_code == 302


def test_llms_txt_meta_and_itemlist_seo() -> None:
    item = Item(
        slug="self-gpt-plus",
        title="ChatGPT Plus 官方月卡",
        summary="30天质保官方订阅",
        price="¥139/月",
        price_value=139.0,
        currency="CNY",
        route_type="markup",
        url="https://ldxp.example/buy/gpt",
    )
    client = TestClient(create_app(store=FakeItemStore([item])))

    llms = client.get("/llms.txt")
    assert llms.status_code == 200
    assert "ChatGPT Plus 官方月卡" in llms.text and "/p/self-gpt-plus" in llms.text

    home = client.get("/")
    assert home.status_code == 200
    assert '<meta name="description"' in home.text
    assert '<link rel="canonical"' in home.text
    assert '"@type": "ItemList"' in home.text

    det = client.get("/p/self-gpt-plus")
    assert det.status_code == 200
    assert '<meta property="og:title"' in det.text
    # 立即购买必须在新标签页打开，且前台不出现多余的「已有提货密 / 去提货」干扰入口
    assert 'href="/go/self-gpt-plus" target="_blank" rel="noopener noreferrer"' in det.text
    assert "已有提货密" not in det.text
    assert 'href="/get"' not in det.text
    assert "已有提货密" not in home.text
    assert 'href="/get"' not in home.text
