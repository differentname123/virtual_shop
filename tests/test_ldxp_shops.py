# -*- coding: utf-8 -*-
"""链动小铺全网店铺档案汇总、公开接口解析与数据库仓储测试。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import pytest

from core.config_loader import invalidate_config_cache
from supply.http_client import ChallengeInfo, HttpResponse, SupplyHttpClient
from supply.ldxp_shops import (
    LdxpShopInfoClient,
    collect_ldxp_shop_seeds,
    compute_shop_llm_source_hash,
    export_ldxp_shops_csv_text,
    extract_ldxp_shop_agent_keys_with_llm,
    extract_ldxp_shop_slug,
    extract_ldxp_shop_slug_from_offer,
    sync_ldxp_shops,
)
from supply.schema import LdxpMerchant
from supply.ldxp_square import (
    LdxpChallengeError,
    _LdxpCurlTransport,
)
from supply.schema import FetchStatus, LdxpMerchant, LdxpShop
from supply.store import SupplyMongoConfig, SupplyStore, SupplyStoreError, resolve_supply_mongo_config


def _json_resp(url: str, payload: dict[str, Any], status_code: int = 200) -> HttpResponse:
    return HttpResponse(
        url=url,
        final_url=url,
        status_code=status_code,
        headers={"Content-Type": "application/json"},
        text=json.dumps(payload, ensure_ascii=False),
    )


class _StubClient:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def post(self, url: str, *, json_body: Any = None, **kwargs: Any) -> HttpResponse:
        body = dict(json_body or {})
        self.calls.append((url, body))
        return self._handler(url, body)

    def close(self) -> None:
        pass


class _FakeShopStore:
    def __init__(
        self,
        *,
        merchant_rows: Optional[list[dict[str, Any]]] = None,
        offer_rows: Optional[list[dict[str, Any]]] = None,
    ) -> None:
        self.merchant_rows = list(merchant_rows or [])
        self.offer_rows = list(offer_rows or [])
        self.shops: dict[str, LdxpShop] = {}
        self.merchants: dict[str, LdxpMerchant] = {}

    def ensure_indexes(self) -> None:
        pass

    def iter_ldxp_merchant_shop_rows(self) -> list[dict[str, Any]]:
        return list(self.merchant_rows)

    def iter_ldxp_offer_shop_rows(self) -> list[dict[str, Any]]:
        return list(self.offer_rows)

    def upsert_ldxp_shop_seeds(self, seeds: list[LdxpShop]) -> int:
        for s in seeds:
            prev = self.shops.get(s.shop_slug_key)
            if prev is None:
                self.shops[s.shop_slug_key] = s
            else:
                self.shops[s.shop_slug_key] = prev.model_copy(
                    update={
                        "shop_slug": s.shop_slug,
                        "shop_url": s.shop_url,
                        "in_square": s.in_square,
                        "agent_key": s.agent_key or prev.agent_key,
                        "discovered_sources": s.discovered_sources,
                        "wide_shop_names": s.wide_shop_names,
                        "wide_offer_count": s.wide_offer_count,
                        "seed_updated_at": s.seed_updated_at,
                    }
                )
        return len(seeds)

    def list_ldxp_shops_for_sync(self, *, only_without_agent_key: bool = False) -> list[LdxpShop]:
        items = [s for s in self.shops.values() if (not s.agent_key if only_without_agent_key else True)]
        items.sort(key=lambda s: (0 if not s.agent_key else 1, -int(s.wide_offer_count or 0), s.shop_slug_key))
        return items

    def update_ldxp_shop_info(self, shop_slug_key: str, **fields: Any) -> None:
        key = shop_slug_key.lower()
        base = self.shops.get(key) or LdxpShop(shop_slug_key=key)
        self.shops[key] = base.model_copy(update=fields)

    def list_ldxp_shops_for_llm_extract(self) -> list[LdxpShop]:
        items = [s for s in self.shops.values() if not s.agent_key]
        items.sort(key=lambda s: (-int(s.wide_offer_count or 0), s.shop_slug_key))
        return items

    def ensure_ldxp_discovered_merchants(
        self,
        shops: list[LdxpShop],
        *,
        fetched_at: str = "",
        base_url: str = "https://wzyp.cn",
    ) -> int:
        cnt = 0
        for s in shops:
            key = str(s.agent_key or "").strip()
            if not key or key in self.merchants:
                continue
            self.merchants[key] = LdxpMerchant(
                agent_key=key,
                nickname=s.nickname or (s.wide_shop_names[0] if s.wide_shop_names else key),
                intro=s.description,
                shop_url=s.shop_url,
                source="discovered_shop",
                in_square=bool(s.in_square),
                dock_page_url=f"{base_url.rstrip('/')}/merchant/my_parent/parent_goods?agent_key={key}",
                square_fetched_at=fetched_at,
            )
            cnt += 1
        return cnt


def test_extract_ldxp_shop_slug_and_offer_rules() -> None:
    # 1. URL 直接提取：覆盖 wzyp.cn / pay.ldxp.cn / 含点号 / URL 编码中文 / 大小写保留 / 非法域名 Fail-Closed
    assert extract_ldxp_shop_slug("https://wzyp.cn/shop/8L086BI5") == "8L086BI5"
    assert extract_ldxp_shop_slug("https://pay.ldxp.cn/shop/mmdou") == "mmdou"
    assert extract_ldxp_shop_slug("https://wzyp.cn/shop/ai.vip?foo=1") == "ai.vip"
    assert extract_ldxp_shop_slug("https://wzyp.cn/shop/%E6%98%9F%E5%90%AF%E9%93%BA") == "星启铺"
    assert extract_ldxp_shop_slug("https://wzyp.cn/shop/京东辅助") == "京东辅助"
    assert extract_ldxp_shop_slug("https://wzyp.cn/item/r0k1qn") == ""
    assert extract_ldxp_shop_slug("https://evilwzyp.cn/shop/abc") == ""
    assert extract_ldxp_shop_slug("ftp://wzyp.cn/shop/abc") == ""

    # 2. 报价行提取优先级：offer_url -> specs.shop_profile -> specs.platform -> 空（绝不瞎猜）
    assert extract_ldxp_shop_slug_from_offer({"url": "https://pay.ldxp.cn/shop/mmdou"}) == ("mmdou", "offer_url")
    assert extract_ldxp_shop_slug_from_offer({
        "url": "https://wzyp.cn/item/r0k1qn",
        "specs": {"shop_profile": "https://cardnav.xyz/market/shop/wzyp-xvylpogb"},
    }) == ("xvylpogb", "specs_shop_profile")
    assert extract_ldxp_shop_slug_from_offer({
        "url": "https://wzyp.cn/item/6s117h",
        "specs": {"shop_profile": "https://openprice.club/shops/ldxp-5yxpj3j7", "platform": "链动小铺 / 5YXPJ3J7"},
    }) == ("5yxpj3j7", "specs_shop_profile")
    assert extract_ldxp_shop_slug_from_offer({
        "url": "https://wzyp.cn/item/abc",
        "specs": {"platform": "链动小铺 / FHFENVK4"},
    }) == ("FHFENVK4", "specs_platform")
    # quanqusou 只有 /item/ 且无 specs 店铺线索 -> 严格 Fail-Closed 返回空
    assert extract_ldxp_shop_slug_from_offer({
        "url": "https://wzyp.cn/item/8rew9e",
        "specs": {"channel": "chatgpt-plus", "shop_domain": "wzyp.cn"},
    }) == ("", "")


def test_collect_ldxp_shop_seeds_merge_and_dedup() -> None:
    fake_store = _FakeShopStore(
        merchant_rows=[
            {"agent_key": "r4ge4igf", "nickname": "星棱AI严选", "shop_url": "https://wzyp.cn/shop/8L086BI5", "in_square": True, "source": "square"},
            {"agent_key": "ldxp", "nickname": "链动小铺", "shop_url": "https://wzyp.cn/shop/ldxp", "in_square": True, "source": "square"},
            {"agent_key": "ak_llm", "nickname": "模型店", "shop_url": "https://wzyp.cn/shop/llm_shop", "in_square": False, "source": "discovered_shop"},
        ],
        offer_rows=[
            # 大小写混合命中广场店 -> 合并同一 shop_slug_key="8l086bi5"，不重复建行
            {"source_id": "openprice", "url": "https://wzyp.cn/item/x1", "shop_name": "星棱AI", "specs": {"shop_profile": "https://openprice.club/shops/ldxp-8l086bi5"}},
            # 非广场店铺跨源命中 (pay.ldxp.cn + wzyp.cn specs)
            {"source_id": "aiapiprice", "url": "https://pay.ldxp.cn/shop/mmdou", "shop_name": "猫猫豆", "specs": {}},
            {"source_id": "cardnav", "url": "https://wzyp.cn/item/x2", "shop_name": "猫猫豆低价", "specs": {"shop_profile": "https://cardnav.xyz/market/shop/wzyp-MMDOU"}},
            # 无店铺线索的 quanqusou
            {"source_id": "quanqusou", "url": "https://wzyp.cn/item/x3", "shop_name": "纯单品店", "specs": {}},
        ],
    )
    seeds, stats = collect_ldxp_shop_seeds(fake_store, fetched_at="2026-12-07T04:00:00+00:00")
    assert stats["shops_total"] == 4
    assert stats["shops_in_square"] == 2
    assert stats["shops_without_agent_key"] == 1
    assert stats["wide_offers_matched"] == 3 and stats["wide_offers_unmatched"] == 1

    # 排序验证：缺对接码的非广场店 mmdou 必须排最前
    assert seeds[0].shop_slug_key == "mmdou"
    assert seeds[0].shop_url == "https://wzyp.cn/shop/mmdou"
    assert seeds[0].in_square is False and seeds[0].agent_key == ""
    assert seeds[0].wide_offer_count == 2
    assert seeds[0].discovered_sources == ["aiapiprice", "cardnav"]
    assert seeds[0].wide_shop_names == ["猫猫豆", "猫猫豆低价"]

    sq_map = {s.shop_slug_key: s for s in seeds}
    assert sq_map["8l086bi5"].agent_key == "r4ge4igf"
    assert sq_map["8l086bi5"].in_square is True
    assert sq_map["8l086bi5"].agent_key_source == "square"
    assert sq_map["8l086bi5"].discovered_sources == ["square", "openprice"]
    assert sq_map["llm_shop"].agent_key == "ak_llm"
    assert sq_map["llm_shop"].agent_key_source == "llm"


def test_shop_info_client_contract_and_fail_closed() -> None:
    std_cli = SupplyHttpClient(timeout=5.0)
    try:
        prod_cli = LdxpShopInfoClient(http_client=std_cli)
        try:
            assert isinstance(prod_cli._client, _LdxpCurlTransport)
            assert prod_cli.request_interval_seconds == 2.0
            assert prod_cli._ratelimit_waits == (65.0, 95.0)
        finally:
            prod_cli.close()
    finally:
        std_cli.close()

    def _handler(url: str, body: dict[str, Any]) -> HttpResponse:
        tok = body.get("token")
        if tok == "FHFENVK4":
            return _json_resp(url, {
                "code": 1,
                "data": {
                    "token": "FHFENVK4",
                    "link": "https://wzyp.cn/shop/FHFENVK4",
                    "nickname": "神奇的ai店铺",
                    "description": "=CMD('evil') 第一行\r\n分销码：7zey3gbb",
                    "avatar": "https://qn.ldxp.cn/a.png",
                    "contact_qq": "303767610",
                    "contact_wechat": "wx123",
                    "link_buttons": [
                        {"name": "代理对接码：btn777", "link": "https://wzyp.cn/shop/FHFENVK4"},
                        {"name": "售后群", "link": "javascript:bad"},
                    ],
                    "login_province": "深圳市",
                    "goods_count": 12,
                    "card_count": 10,
                    "sell_count": 321,
                    "deposit_money": 100,
                    "auth_status": 2,
                },
            })
        if tok == "gone":
            return _json_resp(url, {"code": 0, "msg": "店铺链接不存在", "data": None})
        return HttpResponse(
            url=url,
            final_url=url,
            status_code=403,
            text="<html>WAF</html>",
            challenge=ChallengeInfo(True, "aliyun_waf", "HTTP 403 WAF"),
        )

    cli = LdxpShopInfoClient(http_client=_StubClient(_handler), request_interval_seconds=0.15)
    tag1, fields1 = cli.fetch_shop_info("FHFENVK4", fetched_at="2026-12-07T04:01:00+00:00")
    assert tag1 == "active"
    assert fields1["shop_status"] == "active"
    assert fields1["nickname"] == "神奇的ai店铺"
    assert "分销码：7zey3gbb" in fields1["description"]
    assert fields1["link_buttons"] == [
        {"name": "代理对接码：btn777", "link": "https://wzyp.cn/shop/FHFENVK4"},
        {"name": "售后群", "link": ""},
    ]
    assert fields1["deposit_money"] == 100.0 and fields1["sell_count"] == 321

    tag2, fields2 = cli.fetch_shop_info("gone", fetched_at="2026-12-07T04:01:00+00:00")
    assert tag2 == "not_found" and fields2["shop_status"] == "not_found"

    # 普通 403 WAF（不含 ratelimit 头）必须立即 Fail-Closed 抛 LdxpChallengeError，绝不重试
    waf_calls = [0]

    def _waf_handler(url: str, body: dict[str, Any]) -> HttpResponse:
        waf_calls[0] += 1
        return HttpResponse(
            url=url,
            final_url=url,
            status_code=403,
            text="<html>WAF</html>",
            challenge=ChallengeInfo(True, "aliyun_waf", "HTTP 403 WAF"),
        )

    cli_waf = LdxpShopInfoClient(http_client=_StubClient(_waf_handler), request_interval_seconds=0.15, ratelimit_waits=(0.01, 0.01))
    with pytest.raises(LdxpChallengeError):
        cli_waf.fetch_shop_info("waf_shop")
    assert waf_calls[0] == 1

    # 含 x-tengine-error: denied by http_ratelimit 的 403 限流应退避并降速后重试成功
    rl_calls = [0]

    def _rl_handler(url: str, body: dict[str, Any]) -> HttpResponse:
        rl_calls[0] += 1
        if rl_calls[0] == 1:
            return HttpResponse(
                url=url,
                final_url=url,
                status_code=403,
                headers={"x-tengine-error": "denied by http_ratelimit"},
                text="<html>403</html>",
                challenge=ChallengeInfo(True, "http_403", "HTTP 403"),
            )
        return _json_resp(url, {"code": 1, "data": {"token": "rl_ok", "nickname": "恢复店铺"}})

    cli_rl = LdxpShopInfoClient(http_client=_StubClient(_rl_handler), ratelimit_waits=(0.01,))
    tag_rl, fields_rl = cli_rl.fetch_shop_info("rl_ok")
    assert tag_rl == "active" and fields_rl["nickname"] == "恢复店铺"
    assert rl_calls[0] == 2 and cli_rl.request_interval_seconds >= 2.5

    # 单店触发宝塔网站防火墙 403 HTML -> 归类为 waf_blocked，绝不误判为 ratelimit 或 not_found
    def _waf_handler(url: str, body: dict[str, Any]) -> HttpResponse:
        return HttpResponse(
            url=url,
            final_url=url,
            status_code=403,
            text="<html><head><title>网站防火墙</title></head><body>blocked</body></html>",
            challenge=ChallengeInfo(True, "http_403", "HTTP 403"),
        )

    cli_waf = LdxpShopInfoClient(http_client=_StubClient(_waf_handler), request_interval_seconds=0.15)
    tag_waf, fields_waf = cli_waf.fetch_shop_info("echo-dream")
    assert tag_waf == "waf_blocked" and fields_waf["shop_status"] == "waf_blocked"
    assert "源站防火墙" in fields_waf["last_info_error"]


def test_sync_ldxp_shops_incremental_and_csv() -> None:
    now_dt = datetime.now(timezone.utc)
    recent_iso = (now_dt - timedelta(minutes=5)).isoformat()
    old_iso = (now_dt - timedelta(minutes=60)).isoformat()

    store = _FakeShopStore(
        merchant_rows=[
            {"agent_key": "k_recent", "nickname": "刚拉店", "shop_url": "https://wzyp.cn/shop/recent1", "in_square": True, "source": "square"},
        ],
        offer_rows=[
            {"source_id": "openprice", "url": "https://wzyp.cn/shop/non_sq_old", "shop_name": "非广场老店", "specs": {}},
            {"source_id": "cardnav", "url": "https://wzyp.cn/shop/non_sq_fail", "shop_name": "非广场报错店", "specs": {}},
        ],
    )
    # 预置：recent1 在 5 分钟前已同步；non_sq_old 在 60 分钟前同步（应重拉）；non_sq_fail 上次遇到瞬态错误（应重拉）
    store.shops["recent1"] = LdxpShop(
        shop_slug_key="recent1",
        shop_slug="recent1",
        shop_url="https://wzyp.cn/shop/recent1",
        in_square=True,
        agent_key="k_recent",
        nickname="原官方名",
        description="原公告不可被seed覆盖",
        shop_status="active",
        info_synced_at=recent_iso,
    )
    store.shops["non_sq_old"] = LdxpShop(
        shop_slug_key="non_sq_old",
        shop_slug="non_sq_old",
        shop_url="https://wzyp.cn/shop/non_sq_old",
        shop_status="active",
        info_synced_at=old_iso,
    )
    store.shops["non_sq_fail"] = LdxpShop(
        shop_slug_key="non_sq_fail",
        shop_slug="non_sq_fail",
        shop_url="https://wzyp.cn/shop/non_sq_fail",
        shop_status="pending",
        info_synced_at="",
        last_info_error="timeout",
    )

    def _handler(url: str, body: dict[str, Any]) -> HttpResponse:
        tok = body.get("token")
        assert tok != "recent1"  # 30 分钟冷却必须跳过 recent1
        if tok == "non_sq_old":
            return _json_resp(url, {
                "code": 1,
                "data": {"token": "non_sq_old", "nickname": "非广场官方名", "description": "+危险公式 招代理码 abc999", "sell_count": 88},
            })
        if tok == "non_sq_fail":
            return HttpResponse(url=url, error="Read timed out", error_type="timeout")
        raise AssertionError(f"Unexpected token: {tok}")

    stub = _StubClient(_handler)
    # 1) only_without_agent_key=False 且 only_new_shops=False 时，5 分钟前同步过的 recent1 由 30 分钟冷却规则跳过，60 分钟前的 non_sq_old 会重拉
    res = sync_ldxp_shops(
        store,
        {"skip_recent_minutes": 30, "request_interval_seconds": 0.15},
        only_without_agent_key=False,
        only_new_shops=False,
        http_client=stub,
    )
    assert res["status"] == FetchStatus.PARTIAL.value
    assert res["shops_total_discovered"] == 3
    assert res["shops_recent_skipped"] == 1
    assert res["shops_total"] == 2
    assert res["shops_processed"] == 1 and res["shops_active"] == 1
    assert res["shops_failed"] == 1

    # 2) 默认 only_without_agent_key=True, only_new_shops=True 时：
    #    有对接码的 recent1 被前置过滤；无对接码但已同步且无报错的 non_sq_old 永久跳过；仅剩失败待重试的 non_sq_fail（真实进循环重试一次，依然保持 pending 待下次补全）
    res_def = sync_ldxp_shops(
        store,
        {"skip_recent_minutes": 0, "request_interval_seconds": 0.15},
        http_client=stub,
    )
    assert res_def["shops_already_synced_skipped"] == 1
    assert res_def["shops_total"] == 1 and res_def["shops_recent_skipped"] == 1
    assert res_def["shops_failed"] == 1
    # 验证已同步公告未被 seed 覆盖
    assert store.shops["recent1"].description == "原公告不可被seed覆盖"
    # 验证瞬态超时绝不能把 pending 污染成 not_found，也不能写入 info_synced_at
    assert store.shops["non_sq_fail"].shop_status == "pending"
    assert store.shops["non_sq_fail"].info_synced_at == ""
    assert "timed out" in store.shops["non_sq_fail"].last_info_error.lower()

    # CSV 导出验证 UTF-8 BOM + 公式中和 + 对接码来源列
    csv_txt = export_ldxp_shops_csv_text(list(store.shops.values()))
    assert csv_txt.startswith("\ufeff")
    assert "对接码来源" in csv_txt
    assert "'+危险公式 招代理码 abc999" in csv_txt


def test_sync_ldxp_shops_waf_isolated_vs_consecutive_abort() -> None:
    store = _FakeShopStore(
        offer_rows=[
            {"source_id": "openprice", "url": "https://wzyp.cn/shop/s1_waf", "shop_name": "S1", "specs": {}},
            {"source_id": "openprice", "url": "https://wzyp.cn/shop/s2_ok", "shop_name": "S2", "specs": {}},
            {"source_id": "openprice", "url": "https://wzyp.cn/shop/s3_waf", "shop_name": "S3", "specs": {}},
            {"source_id": "openprice", "url": "https://wzyp.cn/shop/s4_waf", "shop_name": "S4", "specs": {}},
            {"source_id": "openprice", "url": "https://wzyp.cn/shop/s5_waf", "shop_name": "S5", "specs": {}},
            {"source_id": "openprice", "url": "https://wzyp.cn/shop/s6_never", "shop_name": "S6", "specs": {}},
        ]
    )
    # 设定 wide_offer_count 保证执行顺序确定：s1_waf -> s2_ok -> s3_waf -> s4_waf -> s5_waf -> s6_never
    seeds, _ = collect_ldxp_shop_seeds(store)
    for idx, slug in enumerate(["s1_waf", "s2_ok", "s3_waf", "s4_waf", "s5_waf", "s6_never"]):
        for s in seeds:
            if s.shop_slug_key == slug:
                s.wide_offer_count = 100 - idx
    store.upsert_ldxp_shop_seeds(seeds)

    seen: list[str] = []

    def _handler(url: str, body: dict[str, Any]) -> HttpResponse:
        tok = str(body.get("token") or "")
        seen.append(tok)
        if tok == "s2_ok":
            return _json_resp(url, {"code": 1, "data": {"token": tok, "nickname": "正常店", "description": "可正常拉"}})
        return HttpResponse(
            url=url,
            final_url=url,
            status_code=403,
            text="<html><title>网站防火墙</title></html>",
            challenge=ChallengeInfo(True, "http_403", "HTTP 403"),
        )

    res = sync_ldxp_shops(
        store,
        {"request_interval_seconds": 0.15},
        http_client=_StubClient(_handler),
    )
    # s1_waf 后紧跟 s2_ok 清零计数；s3/s4/s5 连续 3 家 WAF 后熔断，不碰 s6_never
    assert seen == ["s1_waf", "s2_ok", "s3_waf", "s4_waf", "s5_waf"]
    assert res["shops_waf_blocked"] == 4
    assert res["shops_active"] == 1
    assert res["status"] == FetchStatus.CHALLENGE_BLOCKED.value
    assert "连续 3 家不同店铺" in res["error"]
    assert store.shops["s1_waf"].shop_status == "waf_blocked"
    assert store.shops["s6_never"].shop_status == "pending"


def test_extract_ldxp_shop_agent_keys_with_llm_batch_and_cache() -> None:
    import json

    store = _FakeShopStore()
    now = "2026-12-07T04:10:00+00:00"
    store.upsert_ldxp_shop_seeds([
        LdxpShop(shop_slug_key="sh1", shop_slug="sh1", shop_url="https://wzyp.cn/shop/sh1", nickname="对接马：ak_one1", description="稳定卡密", wide_offer_count=50),
        LdxpShop(shop_slug_key="sh2", shop_slug="sh2", shop_url="https://wzyp.cn/shop/sh2", nickname="普通店名", description="全网代理对接码 qingwa2 微信 qq888", wide_offer_count=40),
        LdxpShop(shop_slug_key="sh3", shop_slug="sh3", shop_url="https://wzyp.cn/shop/sh3", nickname="只有Q群", description="客服QQ：123456789 不写对接码", wide_offer_count=30),
        LdxpShop(shop_slug_key="sh4", shop_slug="sh4", shop_url="https://wzyp.cn/shop/sh4", nickname="噪声链接店", description="官网 https://wzyp.cn/shop/sh4", wide_offer_count=20),
        LdxpShop(shop_slug_key="sh5", shop_slug="sh5", shop_url="https://wzyp.cn/shop/sh5", nickname="暂无简介店", description="无", wide_offer_count=10),
    ])

    llm_calls: list[list[dict[str, Any]]] = []

    def _parse_prompt_rows(prompt: str) -> list[dict[str, Any]]:
        assert "Input items:\n" in prompt
        return json.loads(prompt.split("Input items:\n", 1)[1].strip())

    def _fake_llm_caller(prompt: str, **kwargs: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        assert kwargs.get("preset_model_group") == "low"
        batch_rows = _parse_prompt_rows(prompt)
        llm_calls.append(batch_rows)
        out_items = []
        for row in batch_rows:
            name = row["official_name"]
            if name == "对接马：ak_one1":
                out_items.append({"id": row["id"], "agent_key": "ak_one1"})
            elif name == "普通店名":
                out_items.append({"id": row["id"], "agent_key": "qingwa2"})
            elif name == "只有Q群":
                # 故意返回噪声 "无" 验证本地二次清洗拦截
                out_items.append({"id": row["id"], "agent_key": "无"})
            elif name == "噪声链接店":
                out_items.append({"id": row["id"], "agent_key": "https://wzyp.cn/shop/sh4"})
            else:
                out_items.append({"id": row["id"], "agent_key": ""})
        return {"items": out_items}, {"ok": True, "model_used": "gemini-3.5-flash-lite-thinking", "elapsed_ms": 120}

    res1 = extract_ldxp_shop_agent_keys_with_llm(store, batch_size=2, llm_caller=_fake_llm_caller)
    assert res1["ok"] is True
    assert res1["llm_batches_done"] == 3  # 5 家按 2 家/批分 3 批
    assert res1["llm_shops_processed"] == 5
    assert res1["llm_keys_found"] == 2
    assert res1["llm_merchants_added"] == 2
    assert store.shops["sh1"].agent_key == "ak_one1" and store.shops["sh1"].agent_key_source == "llm"
    assert store.shops["sh2"].agent_key == "qingwa2" and store.shops["sh2"].agent_key_source == "llm"
    assert store.shops["sh3"].agent_key == "" and store.shops["sh3"].llm_source_hash == compute_shop_llm_source_hash(store.shops["sh3"])
    assert store.shops["sh4"].agent_key == ""
    assert store.merchants["ak_one1"].source == "discovered_shop"
    assert store.merchants["qingwa2"].source == "discovered_shop"

    # 第二次在文本未变时直接命中 Hash 缓存：0 次 LLM 调用
    res2 = extract_ldxp_shop_agent_keys_with_llm(store, batch_size=2, llm_caller=_fake_llm_caller)
    assert len(llm_calls) == 3
    assert res2["llm_batches_done"] == 0 and res2["llm_skipped_cached"] == 3

    # 更新 sh3 的简介后，仅重跑 sh3 一家
    store.update_ldxp_shop_info("sh3", description="新增对接码：newkey88", info_synced_at=now)

    def _fake_llm_caller_2(prompt: str, **kwargs: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        rows = _parse_prompt_rows(prompt)
        assert [r["official_name"] for r in rows] == ["只有Q群"]
        return {"items": [{"id": rows[0]["id"], "agent_key": "newkey88"}]}, {"ok": True, "model_used": "low"}

    res3 = extract_ldxp_shop_agent_keys_with_llm(store, batch_size=2, llm_caller=_fake_llm_caller_2)
    assert res3["llm_batches_done"] == 1 and res3["llm_keys_found"] == 1
    assert store.shops["sh3"].agent_key == "newkey88"
    assert store.merchants["newkey88"].source == "discovered_shop"
    # 验证仅更新 link_buttons（多个按钮 name 自动拼接）时 Hash 必然变化，仅送入该家店铺给低档模型
    h_empty = compute_shop_llm_source_hash(LdxpShop(shop_slug_key="t0", nickname="店", description="公告"))
    h_empty_btns = compute_shop_llm_source_hash(LdxpShop(shop_slug_key="t0", nickname="店", description="公告", link_buttons=[]))
    assert h_empty == h_empty_btns
    h_with_btns = compute_shop_llm_source_hash(LdxpShop(shop_slug_key="t0", nickname="店", description="公告", link_buttons=[{"name": "按钮A", "link": "https://wzyp.cn"}]))
    assert h_with_btns != h_empty

    store.update_ldxp_shop_info(
        "sh5",
        link_buttons=[
            {"name": "售后群", "link": "https://t.me/not_passed_to_llm"},
            {"name": "代理对接码：btnKey99", "link": "https://wzyp.cn/shop/sh5"},
        ],
        info_synced_at=now,
    )

    def _fake_llm_caller_btn(prompt: str, **kwargs: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        rows = _parse_prompt_rows(prompt)
        assert [r["official_name"] for r in rows] == ["暂无简介店"]
        assert rows[0]["button_names"] == "售后群 | 代理对接码：btnKey99"
        assert "not_passed_to_llm" not in prompt
        return {"items": [{"id": rows[0]["id"], "agent_key": "btnKey99"}]}, {"ok": True, "model_used": "low"}

    res4 = extract_ldxp_shop_agent_keys_with_llm(store, batch_size=2, llm_caller=_fake_llm_caller_btn)
    assert res4["llm_batches_done"] == 1 and res4["llm_keys_found"] == 1
    assert store.shops["sh5"].agent_key == "btnKey99"
    assert store.merchants["btnKey99"].source == "discovered_shop"

    # CSV 导出需包含“按钮名称”列
    csv_llm = export_ldxp_shops_csv_text([store.shops["sh5"]])
    assert "按钮名称" in csv_llm and "售后群 | 代理对接码：btnKey99" in csv_llm


def test_mongo_ldxp_shops_roundtrip_when_available() -> None:
    invalidate_config_cache()
    base_cfg = resolve_supply_mongo_config()
    tmp_cfg = SupplyMongoConfig(uri=base_cfg.uri, db="virtual_shop_test_ldxp_shops_tmp")
    store = SupplyStore(tmp_cfg)
    try:
        try:
            store.ping()
            store.clear_all_supply_data()
            store.ensure_indexes()
        except SupplyStoreError:
            pytest.skip("本地 MongoDB 未运行或当前测试库无写权限，跳过临时库实测")

        now = "2026-12-07T04:05:00+00:00"
        store.upsert_ldxp_shop_seeds([
            LdxpShop(
                shop_slug_key="mmdou",
                shop_slug="mmdou",
                shop_url="https://wzyp.cn/shop/mmdou",
                discovered_sources=["aiapiprice"],
                wide_shop_names=["猫猫豆"],
                wide_offer_count=5,
                seed_updated_at=now,
            ),
            LdxpShop(
                shop_slug_key="8l086bi5",
                shop_slug="8L086BI5",
                shop_url="https://wzyp.cn/shop/8L086BI5",
                in_square=True,
                agent_key="r4ge4igf",
                discovered_sources=["square"],
                wide_offer_count=10,
                seed_updated_at=now,
            ),
        ])
        store.update_ldxp_shop_info(
            "mmdou",
            nickname="猫猫豆官方",
            description="对接马：mmdou 稳定售后",
            shop_status="active",
            sell_count=99,
            info_synced_at=now,
        )
        # 再次跑 seed 绝不能抹掉已拉取的 nickname / description / info_synced_at
        store.upsert_ldxp_shop_seeds([
            LdxpShop(
                shop_slug_key="mmdou",
                shop_slug="mmdou",
                shop_url="https://wzyp.cn/shop/mmdou",
                discovered_sources=["aiapiprice", "cardnav"],
                wide_shop_names=["猫猫豆", "猫猫豆小铺"],
                wide_offer_count=7,
                seed_updated_at="2026-12-07T04:06:00+00:00",
            )
        ])

        q_missing = store.query_ldxp_shops(filter_mode="missing_agent_key", q="对接马：mmdou")
        assert q_missing["total"] == 1
        assert q_missing["items"][0].nickname == "猫猫豆官方"
        assert q_missing["items"][0].wide_offer_count == 7
        assert q_missing["items"][0].discovered_sources == ["aiapiprice", "cardnav"]

        summary = store.get_ldxp_shops_summary()
        assert summary["shops_total"] == 2
        assert summary["shops_without_agent_key"] == 1
        assert summary["shops_active"] == 1
        assert summary["shops_with_description"] == 1

        # 真实 MongoDB 验证待提取列表与 discovered_shop 合并入口
        for_llm = store.list_ldxp_shops_for_llm_extract()
        assert [x.shop_slug_key for x in for_llm] == ["mmdou"]
        store.update_ldxp_shop_info(
            "mmdou",
            agent_key="mmdou",
            agent_key_source="llm",
            llm_source_hash=compute_shop_llm_source_hash(for_llm[0]),
            llm_extracted_at=now,
        )
        created = store.ensure_ldxp_discovered_merchants([store.query_ldxp_shops(q="mmdou")["items"][0]], fetched_at=now)
        assert created == 1
        # 不得覆写已有广场商家 r4ge4igf
        sq_m = store.query_ldxp_merchants(q="mmdou")
        assert sq_m["total"] == 1 and sq_m["items"][0].source == "discovered_shop"
        sh_sum2 = store.get_ldxp_shops_summary()
        assert sh_sum2["shops_agent_key_from_llm"] == 1 and sh_sum2["shops_llm_extracted"] == 1
    finally:
        try:
            store._client.drop_database("virtual_shop_test_ldxp_shops_tmp")
        except Exception:
            pass
        store.close()
