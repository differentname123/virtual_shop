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
    export_ldxp_shops_csv_text,
    extract_ldxp_shop_slug,
    extract_ldxp_shop_slug_from_offer,
    sync_ldxp_shops,
)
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
    assert stats["shops_total"] == 3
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
    assert sq_map["8l086bi5"].discovered_sources == ["square", "openprice"]


def test_shop_info_client_contract_and_fail_closed() -> None:
    std_cli = SupplyHttpClient(timeout=5.0)
    try:
        prod_cli = LdxpShopInfoClient(http_client=std_cli)
        try:
            assert isinstance(prod_cli._client, _LdxpCurlTransport)
            assert prod_cli.request_interval_seconds == 3.0
            assert prod_cli._ratelimit_waits == (65.0,)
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
    assert rl_calls[0] == 2 and cli_rl.request_interval_seconds >= 3.75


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
    # 1) only_without_agent_key=False 时，5 分钟前同步过的 recent1 由 30 分钟冷却规则跳过
    res = sync_ldxp_shops(
        store,
        {"skip_recent_minutes": 30, "request_interval_seconds": 0.15},
        only_without_agent_key=False,
        http_client=stub,
    )
    assert res["status"] == FetchStatus.PARTIAL.value
    assert res["shops_total_discovered"] == 3
    assert res["shops_recent_skipped"] == 1
    assert res["shops_total"] == 2
    assert res["shops_processed"] == 1 and res["shops_active"] == 1
    assert res["shops_failed"] == 1

    # 2) 默认 only_without_agent_key=True 时，已有对接码的广场店 recent1（即使强设 0 分钟冷却）也直接过滤不入队列
    res_def = sync_ldxp_shops(
        store,
        {"skip_recent_minutes": 0, "request_interval_seconds": 0.15},
        dry_run=True,
        http_client=_StubClient(_handler),
    )
    assert res_def["shops_total"] == 2 and res_def["shops_recent_skipped"] == 0
    # 验证已同步公告未被 seed 覆盖
    assert store.shops["recent1"].description == "原公告不可被seed覆盖"
    # 验证瞬态超时绝不能把 pending 污染成 not_found，也不能写入 info_synced_at
    assert store.shops["non_sq_fail"].shop_status == "pending"
    assert store.shops["non_sq_fail"].info_synced_at == ""
    assert "timed out" in store.shops["non_sq_fail"].last_info_error.lower()

    # CSV 导出验证 UTF-8 BOM + 公式中和
    csv_txt = export_ldxp_shops_csv_text(list(store.shops.values()))
    assert csv_txt.startswith("\ufeff")
    assert "'+危险公式 招代理码 abc999" in csv_txt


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
    finally:
        try:
            store._client.drop_database("virtual_shop_test_ldxp_shops_tmp")
        except Exception:
            pass
        store.close()
