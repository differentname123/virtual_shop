# -*- coding: utf-8 -*-
"""16688 卡网 (16688.com.cn) 凭证规范化、持久化与只读校验客户端离线单测。"""
from __future__ import annotations

import json
import os
import tempfile
import types
import unittest
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from core.config_loader import invalidate_config_cache
from supply.dock_common import export_dock_csv_text, export_dock_shops_csv_text
from supply.faka_16688 import (
    Faka16688ApiError,
    Faka16688AuthError,
    Faka16688ChallengeError,
    Faka16688Client,
    _format_faka_16688_cookies,
    _persist_faka_16688_auth,
    normalize_faka_16688_token,
    parse_faka_16688_merchant_detail,
    parse_faka_16688_product_item,
    sync_faka_16688_square,
)
from supply.faka_16688_shops import (
    Faka16688PublicShopClient,
    collect_faka_16688_shop_seeds,
    extract_faka_16688_goods_no,
    extract_faka_16688_shop_slug,
    extract_faka_16688_shop_slug_from_offer,
    sync_faka_16688_shops,
)
from supply.http_client import ChallengeInfo, HttpResponse
from supply.schema import DockMerchant, DockShop, SupplyOffer
from supply.store import (
    LEGACY_LDXP_MERCHANTS_COLLECTION,
    LEGACY_LDXP_SHOPS_COLLECTION,
    SupplyMongoConfig,
    SupplyStore,
    resolve_supply_mongo_config,
)
from workbench.app import create_workbench_app


def _json_resp(url: str, payload: dict[str, Any], status_code: int = 200) -> HttpResponse:
    return HttpResponse(
        url=url,
        final_url=url,
        status_code=status_code,
        headers={"Content-Type": "application/json"},
        text=json.dumps(payload, ensure_ascii=False),
    )


class _StubHttpClient:
    """按路径回放 16688 真实响应契约并记录请求头的离线桩。"""

    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: list[tuple[str, dict[str, str], Any]] = []

    def post(
        self,
        url: str,
        *,
        use_proxy: bool = False,
        headers: dict[str, str] | None = None,
        json_body: Any = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> HttpResponse:
        hdrs = dict(headers or {})
        self.calls.append((url, hdrs, json_body))
        return self._handler(url, hdrs, json_body)


class TestFaka16688Auth(unittest.TestCase):
    def test_normalize_token_variants_and_expiry(self) -> None:
        self.assertEqual(normalize_faka_16688_token("  abc123token  "), "abc123token")
        self.assertEqual(normalize_faka_16688_token('"Merchant-Token: tok_xyz"'), "tok_xyz")
        self.assertEqual(normalize_faka_16688_token("Bearer bearer_tok_1"), "bearer_tok_1")

        valid_json = json.dumps({"value": "tok_live_999", "expiry": 2000000})
        self.assertEqual(normalize_faka_16688_token(valid_json, now_ms=1000000), "tok_live_999")

        expired_json = json.dumps({"value": "tok_expired", "expiry": 1500000})
        self.assertEqual(normalize_faka_16688_token(expired_json, now_ms=1500001), "")

    def test_format_cookies_filters_and_deduplicates(self) -> None:
        cookies = [
            {"domain": ".16688.com.cn", "name": "visitor-id", "value": "v-111"},
            {"domain": "www.16688.com.cn", "name": "visitor-id", "value": "v-duplicate"},
            {"domain": "sub.16688.store", "name": "sid", "value": "s-222"},
            {"domain": ".wzyp.cn", "name": "other_site", "value": "ignore"},
            {"domain": "evil16688.com.cn", "name": "bad", "value": "ignore"},
        ]
        self.assertEqual(_format_faka_16688_cookies(cookies), "visitor-id=v-111; sid=s-222")

    def test_verify_credentials_success_headers_and_no_pii(self) -> None:
        def handler(url: str, hdrs: dict[str, str], body: Any) -> HttpResponse:
            if url.endswith("/merchantApi/Auth/checkToken"):
                return _json_resp(url, {"code": 1, "msg": "ok", "data": None})
            if url.endswith("/merchantApi/Auth/merchantInfo"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "msg": "ok",
                        "data": {
                            "merchant_no": "M10086",
                            "auth": 1,
                            "create_time": "2026-01-01 00:00:00",
                            "email": "secret@example.com",
                            "mobile": "13800138000",
                        },
                    },
                )
            raise AssertionError(f"Unexpected URL: {url}")

        stub = _StubHttpClient(handler)
        client = Faka16688Client(
            token="tok_secret_123",
            cookie="visitor-id=v-uuid",
            device_key="dev-uuid",
            visitor_key="vis-uuid",
            http_client=stub,
        )
        res = client.verify_credentials()
        self.assertTrue(res["ok"])
        self.assertEqual(res["merchant_no"], "M10086")
        self.assertEqual(res["auth"], 1)
        self.assertNotIn("email", res)
        self.assertNotIn("mobile", res)

        self.assertEqual(len(stub.calls), 2)
        for _, sent_hdrs, _ in stub.calls:
            self.assertEqual(sent_hdrs.get("Merchant-Token"), "tok_secret_123")
            self.assertEqual(sent_hdrs.get("device-key"), "dev-uuid")
            self.assertEqual(sent_hdrs.get("visitor-key"), "vis-uuid")
            self.assertEqual(sent_hdrs.get("visitor_key"), "vis-uuid")
            self.assertEqual(sent_hdrs.get("Cookie"), "visitor-id=v-uuid")

    def test_verify_credentials_auth_and_challenge_errors(self) -> None:
        # Missing credentials -> Fail-Closed
        empty_client = Faka16688Client(http_client=_StubHttpClient(lambda *_: None))
        with self.assertRaises(Faka16688AuthError):
            empty_client.verify_credentials()

        # checkToken code=0 ("Token失效！")
        stub_expired = _StubHttpClient(
            lambda u, h, b: _json_resp(u, {"code": 0, "msg": "Token失效！", "data": None})
        )
        c_expired = Faka16688Client(token="tok", http_client=stub_expired)
        with self.assertRaises(Faka16688AuthError):
            c_expired.verify_credentials()

        # merchantInfo code=401 ("请先登录！")
        def handler_401(u: str, h: dict[str, str], b: Any) -> HttpResponse:
            if u.endswith("/checkToken"):
                return _json_resp(u, {"code": 1, "msg": "ok", "data": None})
            return _json_resp(u, {"code": 401, "msg": "请先登录！", "data": None})

        c_401 = Faka16688Client(token="tok", http_client=_StubHttpClient(handler_401))
        with self.assertRaises(Faka16688AuthError):
            c_401.verify_credentials()

        # Challenge blocked
        stub_chal = _StubHttpClient(
            lambda u, h, b: HttpResponse(
                url=u,
                final_url=u,
                status_code=403,
                text="Just a moment...",
                challenge=ChallengeInfo(True, "cloudflare_challenge", "blocked"),
            )
        )
        c_chal = Faka16688Client(token="tok", http_client=stub_chal)
        with self.assertRaises(Faka16688ChallengeError):
            c_chal.verify_credentials()

    def test_persist_auth_isolated_preserves_existing_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "config.local.json"
            cfg_file.write_text(
                json.dumps(
                    {
                        "proxy_url": "http://127.0.0.1:7890",
                        "supply": {"sources": {"ldxp": {"token": "keep_me"}}},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            profile_dir = Path(tmp) / "faka_16688_merchant"
            prev_env = os.environ.get("VIRTUAL_SHOP_CONFIG_FILE")
            os.environ["VIRTUAL_SHOP_CONFIG_FILE"] = str(cfg_file)
            invalidate_config_cache()
            try:
                _persist_faka_16688_auth(
                    {
                        "token": "tok_16688",
                        "cookie": "visitor-id=v1",
                        "device_key": "dev-1",
                        "visitor_key": "vis-1",
                    },
                    profile_dir,
                )
                saved = json.loads(cfg_file.read_text(encoding="utf-8"))
                self.assertEqual(saved["proxy_url"], "http://127.0.0.1:7890")
                self.assertEqual(saved["supply"]["sources"]["ldxp"]["token"], "keep_me")
                f16 = saved["supply"]["sources"]["faka_16688"]
                self.assertEqual(f16["token"], "tok_16688")
                self.assertEqual(f16["cookie"], "visitor-id=v1")
                self.assertEqual(f16["device_key"], "dev-1")
                self.assertEqual(f16["visitor_key"], "vis-1")
                self.assertEqual(f16["profile_dir"], str(profile_dir))
            finally:
                if prev_env is None:
                    os.environ.pop("VIRTUAL_SHOP_CONFIG_FILE", None)
                else:
                    os.environ["VIRTUAL_SHOP_CONFIG_FILE"] = prev_env
                invalidate_config_cache()


class TestFaka16688ShopsAndParsers(unittest.TestCase):
    def test_slug_and_goods_extraction_all_8_paths(self) -> None:
        self.assertEqual(extract_faka_16688_shop_slug("https://www.16688.com.cn/shop/s343514"), "s343514")
        self.assertEqual(extract_faka_16688_shop_slug("https://16688.store/shop/harvey?from=nav"), "harvey")
        self.assertEqual(extract_faka_16688_shop_slug("https://wzyp.cn/shop/abc"), "")

        self.assertEqual(extract_faka_16688_goods_no("https://www.16688.com.cn/goods/G2026ABC_1"), "G2026ABC_1")
        self.assertEqual(extract_faka_16688_goods_no("https://wzyp.cn/goods/G2026ABC_1"), "")

        cases = [
            ({"url": "https://www.16688.com.cn/shop/s1001"}, ("s1001", "offer_url")),
            ({"url": "https://www.16688.com.cn/goods/G12345", "specs": {"shop_url": "https://16688.store/shop/s1002"}}, ("s1002", "specs_shop_url")),
            ({"url": "https://openprice.club/go/1", "specs": {"shop_code": "s1003"}}, ("s1003", "specs_shop_code")),
            ({"url": "https://openprice.club/go/2", "specs": {"shop_slug": "16688-s1004"}}, ("s1004", "specs_shop_slug")),
            ({"url": "https://openprice.club/go/3", "specs": {"shop_token": "16688-s1005"}}, ("s1005", "specs_shop_token")),
            ({"url": "https://openprice.club/go/4", "specs": {"source_id": "16688-s1006"}}, ("s1006", "specs_source_id")),
            ({"url": "https://openprice.club/go/5", "specs": {"shop_profile": "https://aiprice.club/shop/16688-s1007"}}, ("s1007", "specs_shop_profile")),
            ({"url": "https://openprice.club/go/6", "specs": {"platform": "16688/s1008"}}, ("s1008", "specs_platform")),
            ({"url": "https://openprice.club/go/7", "specs": {"platform": "ldxp/abc"}}, ("", "")),
        ]
        for doc, expected in cases:
            self.assertEqual(extract_faka_16688_shop_slug_from_offer(doc), expected)

    def test_public_shop_client_detail_closed_not_found_and_catalog(self) -> None:
        def handler(url: str, hdrs: dict[str, str], body: Any) -> HttpResponse:
            if url.endswith("/shopApi/shop/detail"):
                sno = (body or {}).get("shop_no")
                if sno == "harvey":
                    return _json_resp(
                        url,
                        {
                            "code": 1,
                            "data": {
                                "shop_no": "s343514",
                                "shop_alias": "harvey",
                                "name": "哈维AI小铺",
                                "announcement": "对接码：harvey\r\n售后24小时",
                                "logo": "https://cdn.example.com/logo.png",
                                "contact_qq": "10001",
                                "contact_wechat": "wx_harvey",
                                "params": {"custom_navs": [{"title": "对接码harvey", "url": "https://t.me/test"}]},
                                "merchant": {
                                    "region": "广东",
                                    "auth_type": 2,
                                    "sales_count_text": "1000+",
                                    "joined_months": 12,
                                    "deposit_money": 500,
                                },
                            },
                        },
                    )
                if sno == "s_closed":
                    return _json_resp(url, {"code": 0, "msg": "该商户已关闭交易", "data": None})
                if sno == "s_dayang":
                    return _json_resp(url, {"code": 0, "msg": "店铺已打烊", "data": None})
                if sno == "s_missing":
                    return _json_resp(url, {"code": 0, "msg": "店铺不存在", "data": None})
                if sno == "s_chal":
                    return _json_resp(url, {"code": 0, "msg": "触发人机安全验证，请稍后再试", "data": None})
            if url.endswith("/shopApi/goods/detail"):
                return _json_resp(url, {"code": 1, "data": {"shop_no": "s343514", "shop_alias": "harvey"}})
            if url.endswith("/shopApi/goodsCategory/list"):
                return _json_resp(url, {"code": 1, "data": [{"goods_category_no": "C1", "name": "AI会员"}]})
            if url.endswith("/shopApi/goods/list"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "list": [
                                {
                                    "goods_no": "G1001",
                                    "goods_category_no": "C1",
                                    "stock_available_quantity": 25,
                                    "stock_available_status": "in_stock",
                                    "price": "19.9",
                                    "sales_count_text": "100+",
                                }
                            ]
                        },
                    },
                )
            raise AssertionError(f"Unexpected public shop URL: {url}")

        pub = Faka16688PublicShopClient(http_client=_StubHttpClient(handler), request_interval_seconds=0.15)
        tag, fields = pub.fetch_shop_detail("harvey")
        self.assertEqual(tag, "active")
        self.assertEqual(fields["shop_slug"], "s343514")
        self.assertEqual(fields["shop_alias"], "harvey")
        self.assertEqual(fields["sales_count_text"], "1000+")
        self.assertEqual(fields["joined_months"], 12)
        self.assertEqual(fields["link_buttons"][0]["name"], "对接码harvey")

        tag_c, f_c = pub.fetch_shop_detail("s_closed")
        self.assertEqual(tag_c, "closed")
        self.assertEqual(f_c["shop_status"], "closed")

        tag_d, f_d = pub.fetch_shop_detail("s_dayang")
        self.assertEqual(tag_d, "closed")
        self.assertEqual(f_d["shop_status"], "closed")

        tag_n, f_n = pub.fetch_shop_detail("s_missing")
        self.assertEqual(tag_n, "not_found")
        self.assertEqual(f_n["shop_status"], "not_found")

        with self.assertRaises(Faka16688ChallengeError):
            pub.fetch_shop_detail("s_chal")

        self.assertEqual(pub.resolve_goods_shop("G1001"), ("s343514", "harvey"))
        cat = pub.fetch_shop_goods_catalog("s343514")
        self.assertEqual(cat["G1001"]["stock_available_quantity"], 25)
        self.assertEqual(cat["G1001"]["category_name"], "AI会员")

    def test_merchant_client_and_product_parser_stock_and_fail_closed(self) -> None:
        def handler(url: str, hdrs: dict[str, str], body: Any) -> HttpResponse:
            if url.endswith("/merchantApi/Supply/resolveDockCode"):
                dc = (body or {}).get("dock_code")
                if dc == "harvey":
                    return _json_resp(
                        url,
                        {"code": 1, "data": {"merchant_no": "M80079297", "nickname": "哈维货源", "dock_code": "harvey"}},
                    )
                return _json_resp(url, {"code": 0, "msg": "未找到该对接码对应的货源商", "data": None})
            if url.endswith("/merchantApi/SourceMerchant/supplyList"):
                return _json_resp(url, {"code": 1, "data": {"total": 1, "list": [{"merchant_no": "M80079297", "goods_count": 2}]}})
            if url.endswith("/merchantApi/SourceGoods/leaderboardCards"):
                return _json_resp(url, {"code": 1, "data": {"list": []}})
            if url.endswith("/merchantApi/SourceGoods/list"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "total": 1,
                            "list": [
                                {
                                    "id": 10,
                                    "goods_no": "G9001",
                                    "name": "ChatGPT Plus 独享成品",
                                    "agent_price": "45.00",
                                    "price": "60.00",
                                    "delivery_method": 1,
                                    "status": 1,
                                    "linked": True,
                                    "merchant": {"merchant_no": "M80079297"},
                                }
                            ],
                        },
                    },
                )
            if url.endswith("/merchantApi/SourceMerchant/detail"):
                mno = (body or {}).get("merchant_no")
                audit = 1 if mno == "M80079297" else 0
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "merchant_no": mno,
                            "nickname": "哈维供货",
                            "announcement": "长期稳定货源",
                            "shop_url": "https://www.16688.com.cn/shop/s343514",
                            "deposit_money": "1000.00",
                            "sales_count": 55,
                            "agent_count": 12,
                            "new_agent_audit": audit,
                        },
                    },
                )
            raise AssertionError(f"Unexpected merchant API URL: {url}")

        cli = Faka16688Client(token="tok_ok", http_client=_StubHttpClient(handler), request_interval_seconds=0.15)
        self.assertIsNotNone(cli.resolve_dock_code("harvey"))
        self.assertIsNone(cli.resolve_dock_code("invalid_code"))

        dm = cli.fetch_merchant_detail("M80079297", agent_key="harvey", source="my_supply")
        self.assertIsNotNone(dm)
        assert dm is not None
        self.assertEqual(dm.new_agent_audit, 1)
        self.assertEqual(dm.deposit_money, 1000.0)

        dm0 = parse_faka_16688_merchant_detail({"merchant_no": "M1", "new_agent_audit": 0}, agent_key="k0")
        self.assertIsNotNone(dm0)
        assert dm0 is not None
        self.assertEqual(dm0.new_agent_audit, 0)

        raw_item = {
            "goods_no": "G9001",
            "name": "ChatGPT Plus 独享成品",
            "agent_price": "45.00",
            "price": "60.00",
            "status": 1,
            "delivery_method": 1,
            "linked": False,
        }
        # No stock map -> Fail-Closed in_stock=None
        off_no_stock = parse_faka_16688_product_item(raw_item, merchant_no="M80079297", agent_key="harvey", merchant=dm)
        self.assertIsNotNone(off_no_stock)
        assert off_no_stock is not None
        self.assertIsNone(off_no_stock.in_stock)
        self.assertIsNone(off_no_stock.stock_count)

        # Enriched from /shopApi/goods/list
        off_with_stock = parse_faka_16688_product_item(
            raw_item,
            merchant_no="M80079297",
            agent_key="harvey",
            merchant=dm0,
            shop_stock_map={"G9001": {"stock_available_quantity": 18, "category_name": "GPT成品"}},
        )
        self.assertIsNotNone(off_with_stock)
        assert off_with_stock is not None
        self.assertTrue(off_with_stock.in_stock)
        self.assertEqual(off_with_stock.stock_count, 18)
        self.assertEqual(off_with_stock.raw_category, "GPT成品")
        self.assertEqual(off_with_stock.specs["profit_gap"], 15.0)
        self.assertEqual(off_with_stock.specs["new_agent_audit"], 0)

        merchants, disc_stats = cli.discover_square_merchants(seed_keywords=("AI",), max_pages_per_seed=1)
        self.assertEqual(len(merchants), 1)
        self.assertGreaterEqual(disc_stats["detail_fetched"], 1)

    def test_code_zero_business_error_classification_and_precheck(self) -> None:
        calls: list[str] = []

        def handler(url: str, hdrs: dict[str, str], body: Any) -> HttpResponse:
            calls.append(url)
            if url.endswith("/merchantApi/Supply/resolveDockCode"):
                dc = (body or {}).get("dock_code")
                if dc == "BADFMT":
                    return _json_resp(url, {"code": 0, "msg": "对接码格式不正确（大写字母、数字与连字符，4～32 位）", "data": None})
                if dc == "RATE00":
                    return _json_resp(url, {"code": 0, "msg": "请求过于频繁，请稍后重试", "data": None})
                if dc == "OTHER0":
                    return _json_resp(url, {"code": 0, "msg": "商品状态异常", "data": None})
            return _json_resp(url, {"code": 0, "msg": "未知业务异常", "data": None})

        cli = Faka16688Client(token="tok_ok", http_client=_StubHttpClient(handler), request_interval_seconds=0.15)
        # Underscore alias ('TON_') fails regex locally -> zero network calls, no AuthError
        self.assertIsNone(cli.resolve_dock_code("TON_"))
        self.assertEqual(len(calls), 0)
        # Format mismatch from server -> returns None cleanly (not AuthError)
        self.assertIsNone(cli.resolve_dock_code("BADFMT"))
        # Challenge keywords in code=0 -> Faka16688ChallengeError (not AuthError)
        with self.assertRaises(Faka16688ChallengeError):
            cli.resolve_dock_code("RATE00")
        # Unknown code=0 business msg -> Faka16688ApiError (not AuthError)
        with self.assertRaises(Faka16688ApiError):
            cli.resolve_dock_code("OTHER0")
        # Unknown non-auth code=0 on fetch_merchant_goods -> Faka16688ApiError (does not abort whole pull)
        with self.assertRaises(Faka16688ApiError):
            cli.fetch_merchant_goods("M10001")

    def test_discover_square_always_runs_keyword_search_even_when_empty_kw_nonempty(self) -> None:
        observed_page_sizes: list[int] = []

        def handler(url: str, hdrs: dict[str, str], body: Any) -> HttpResponse:
            if url.endswith("/merchantApi/SourceMerchant/supplyList"):
                return _json_resp(url, {"code": 1, "data": {"total": 0, "list": []}})
            if url.endswith("/merchantApi/SourceGoods/leaderboardCards"):
                return _json_resp(url, {"code": 1, "data": {"list": []}})
            if url.endswith("/merchantApi/SourceGoods/list"):
                observed_page_sizes.append(int((body or {}).get("page_size") or 0))
                kw = (body or {}).get("keywords") or ""
                if kw == "":
                    return _json_resp(
                        url,
                        {
                            "code": 1,
                            "data": {
                                "total": 1,
                                "list": [{"goods_no": "G_SHOW1", "merchant": {"merchant_no": "M_SHOW"}}],
                            },
                        },
                    )
                if kw == "0":
                    return _json_resp(
                        url,
                        {
                            "code": 1,
                            "data": {
                                "total": 2,
                                "list": [
                                    {"goods_no": "G_KW1", "merchant": {"merchant_no": "M_KW"}},
                                    {"goods_no": "G_KW2", "merchant": {"merchant_no": "M_KW"}},
                                ],
                            },
                        },
                    )
                return _json_resp(url, {"code": 1, "data": {"total": 0, "list": []}})
            if url.endswith("/merchantApi/SourceMerchant/detail"):
                mno = (body or {}).get("merchant_no")
                return _json_resp(url, {"code": 1, "data": {"merchant_no": mno, "nickname": f"商家{mno}"}})
            raise AssertionError(f"Unexpected URL: {url}")

        cli = Faka16688Client(token="tok_ok", http_client=_StubHttpClient(handler), request_interval_seconds=0.15)
        merchants, disc_stats = cli.discover_square_merchants(seed_keywords=("0",), max_pages_per_seed=1)
        by_mno = {m.merchant_no: m for m in merchants}
        self.assertIn("M_SHOW", by_mno)
        self.assertIn("M_KW", by_mno)
        self.assertEqual(by_mno["M_KW"].goods_count, 2)
        self.assertGreaterEqual(disc_stats["discovery_pages"], 2)
        self.assertTrue(all(ps == 200 for ps in observed_page_sizes))

    def test_supply_list_nested_identity_and_apply_agent(self) -> None:
        def handler(url: str, hdrs: dict[str, str], body: Any) -> HttpResponse:
            if url.endswith("/merchantApi/SourceMerchant/supplyList"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "total": 1,
                            "list": [
                                {
                                    "status": 1,
                                    "merchant": {"merchant_no": "M12526061"},
                                    "supply": {"nickname": "派大星", "dock_code": "HARVEY"},
                                }
                            ],
                        },
                    },
                )
            if url.endswith("/merchantApi/SourceGoods/leaderboardCards"):
                return _json_resp(url, {"code": 1, "data": {"list": []}})
            if url.endswith("/merchantApi/SourceGoods/list"):
                return _json_resp(url, {"code": 1, "data": {"total": 0, "list": []}})
            if url.endswith("/merchantApi/SourceMerchant/detail"):
                return _json_resp(url, {"code": 1, "data": {"merchant_no": "M12526061", "nickname": "派大星"}})
            if url.endswith("/merchantApi/SourceMerchant/applyAgent"):
                mno = (body or {}).get("merchant_no")
                if mno == "M_ALREADY":
                    return _json_resp(url, {"code": 0, "msg": "您已是该货源商的代理", "data": None})
                return _json_resp(url, {"code": 1, "msg": "操作成功", "data": {"status": 1}})
            raise AssertionError(f"Unexpected URL: {url}")

        cli = Faka16688Client(token="tok_ok", http_client=_StubHttpClient(handler), request_interval_seconds=0.15)
        merchants, _ = cli.discover_square_merchants(seed_keywords=(), max_pages_per_seed=1)
        self.assertEqual(len(merchants), 1)
        self.assertEqual(merchants[0].merchant_no, "M12526061")
        self.assertEqual(merchants[0].agent_key, "HARVEY")

        r_new = cli.apply_agent("M_NEW")
        self.assertTrue(r_new["ok"] and not r_new["already"])
        r_dup = cli.apply_agent("M_ALREADY")
        self.assertTrue(r_dup["ok"] and r_dup["already"])

    def test_default_g_invariant_discovery_and_fallback_when_empty(self) -> None:
        seen_kws: list[str] = []

        def handler_g(url: str, hdrs: dict[str, str], body: Any) -> HttpResponse:
            if url.endswith("/merchantApi/SourceMerchant/supplyList"):
                return _json_resp(url, {"code": 1, "data": {"total": 0, "list": []}})
            if url.endswith("/merchantApi/SourceGoods/leaderboardCards"):
                return _json_resp(url, {"code": 1, "data": {"list": []}})
            if url.endswith("/merchantApi/SourceGoods/list"):
                kw = (body or {}).get("keywords") or ""
                seen_kws.append(kw)
                if kw == "G":
                    return _json_resp(url, {"code": 1, "data": {"total": 1, "list": [{"goods_no": "G100", "merchant": {"merchant_no": "M_G1"}}]}})
                return _json_resp(url, {"code": 1, "data": {"total": 0, "list": []}})
            if url.endswith("/merchantApi/SourceMerchant/detail"):
                return _json_resp(url, {"code": 1, "data": {"merchant_no": "M_G1", "nickname": "G店"}})
            raise AssertionError(f"Unexpected URL: {url}")

        cli_g = Faka16688Client(token="tok_ok", http_client=_StubHttpClient(handler_g), request_interval_seconds=0.15)
        merchants_g, _ = cli_g.discover_square_merchants()
        self.assertEqual([m.merchant_no for m in merchants_g], ["M_G1"])
        self.assertEqual(seen_kws, ["", "G"])

        seen_fb: list[str] = []

        def handler_fb(url: str, hdrs: dict[str, str], body: Any) -> HttpResponse:
            if url.endswith("/merchantApi/SourceMerchant/supplyList"):
                return _json_resp(url, {"code": 1, "data": {"total": 0, "list": []}})
            if url.endswith("/merchantApi/SourceGoods/leaderboardCards"):
                return _json_resp(url, {"code": 1, "data": {"list": []}})
            if url.endswith("/merchantApi/SourceGoods/list"):
                kw = (body or {}).get("keywords") or ""
                seen_fb.append(kw)
                if kw == "0":
                    return _json_resp(url, {"code": 1, "data": {"total": 1, "list": [{"goods_no": "X1", "merchant": {"merchant_no": "M_FB0"}}]}})
                return _json_resp(url, {"code": 1, "data": {"total": 0, "list": []}})
            if url.endswith("/merchantApi/SourceMerchant/detail"):
                return _json_resp(url, {"code": 1, "data": {"merchant_no": "M_FB0", "nickname": "兜底店"}})
            raise AssertionError(f"Unexpected URL: {url}")

        cli_fb = Faka16688Client(token="tok_ok", http_client=_StubHttpClient(handler_fb), request_interval_seconds=0.15)
        merchants_fb, _ = cli_fb.discover_square_merchants()
        self.assertEqual([m.merchant_no for m in merchants_fb], ["M_FB0"])
        self.assertEqual(seen_fb[:2], ["", "G"])
        self.assertIn("0", seen_fb)


class TestFaka16688SyncUnifiedMongoAndWorkbench(unittest.TestCase):
    _TEST_DB = "virtual_shop_test_dock_unified_tmp"

    def _new_clean_store(self) -> SupplyStore:
        cfg = SupplyMongoConfig(uri=resolve_supply_mongo_config().uri, db=self._TEST_DB)
        st = SupplyStore(cfg)
        st._client.drop_database(self._TEST_DB)
        st.ensure_indexes()
        return st

    def tearDown(self) -> None:
        st = SupplyStore(SupplyMongoConfig(uri=resolve_supply_mongo_config().uri, db=self._TEST_DB))
        try:
            st._client.drop_database(self._TEST_DB)
        finally:
            st.close()

    def test_real_temp_mongo_coexistence_migration_and_exports(self) -> None:
        store = self._new_clean_store()
        try:
            # Seed legacy collections directly as in pre-migration prod MongoDB
            store._db[LEGACY_LDXP_MERCHANTS_COLLECTION].insert_one(
                DockMerchant(
                    platform="ldxp",
                    agent_key="old_ldxp_key",
                    nickname="链动老店",
                    shop_url="https://wzyp.cn/shop/OLD1",
                    goods_count=5,
                ).model_dump(mode="python")
            )
            store._db[LEGACY_LDXP_SHOPS_COLLECTION].insert_one(
                DockShop(
                    platform="ldxp",
                    shop_slug_key="old1",
                    shop_slug="OLD1",
                    nickname="链动老铺",
                    description="对接码：old_ldxp_key",
                ).model_dump(mode="python")
            )

            dry_mig = store.migrate_legacy_ldxp_collections(drop_legacy=False)
            self.assertTrue(dry_mig["parity_ok"])
            self.assertEqual(dry_mig["legacy_merchants_count"], 1)
            self.assertEqual(dry_mig["legacy_shops_count"], 1)
            self.assertEqual(dry_mig["new_ldxp_merchants_count"], 1)
            self.assertEqual(dry_mig["new_ldxp_shops_count"], 1)
            self.assertFalse(dry_mig["dropped_legacy_merchants"])

            drop_mig = store.migrate_legacy_ldxp_collections(drop_legacy=True)
            self.assertTrue(drop_mig["parity_ok"])
            self.assertTrue(drop_mig["dropped_legacy_merchants"])
            self.assertTrue(drop_mig["dropped_legacy_shops"])
            names_after = set(store._db.list_collection_names())
            self.assertNotIn(LEGACY_LDXP_MERCHANTS_COLLECTION, names_after)
            self.assertNotIn(LEGACY_LDXP_SHOPS_COLLECTION, names_after)

            # Insert faka_16688 alongside migrated ldxp in unified collections
            m_16688 = DockMerchant(
                platform="faka_16688",
                agent_key="harvey",
                merchant_no="M80079297",
                nickname="16688哈维",
                shop_url="https://www.16688.com.cn/shop/s343514",
                goods_count=3,
                fetched_goods_count=1,
                in_stock_goods_count=1,
                min_cost_price=9.9,
            )
            store.upsert_dock_merchants([m_16688], platform="faka_16688")
            s_16688 = DockShop(
                platform="faka_16688",
                shop_slug_key="s343514",
                shop_slug="s343514",
                shop_alias="harvey",
                shop_url="https://www.16688.com.cn/shop/s343514",
                nickname="16688哈维店铺",
                agent_key="harvey",
                shop_status="active",
            )
            store.upsert_dock_shop_seeds([s_16688], platform="faka_16688")
            store.update_dock_shop_info("s343514", platform="faka_16688", shop_status="active", shop_alias="harvey")

            all_merchants = store.query_dock_merchants(platform="all")
            self.assertEqual(all_merchants["total"], 2)
            self.assertEqual(store.query_dock_merchants(platform="faka_16688")["total"], 1)
            self.assertEqual(store.query_dock_merchants(platform="ldxp")["total"], 1)

            all_shops = store.query_dock_shops(platform="all")
            self.assertEqual(all_shops["total"], 2)
            self.assertEqual(store.get_dock_square_summary(platform="all")["merchants_total"], 2)
            self.assertEqual(store.get_dock_shops_summary(platform="faka_16688")["shops_active"], 1)

            # CSV export contract checks
            m_csv = export_dock_csv_text(all_merchants["items"], view="merchants")
            self.assertIn("平台", m_csv)
            self.assertIn("16688卡网", m_csv)
            self.assertIn("链动小铺", m_csv)
            s_csv = export_dock_shops_csv_text(all_shops["items"])
            self.assertIn("店铺别名", s_csv)
            self.assertIn("harvey", s_csv)
        finally:
            store.close()

    def test_sync_faka_16688_square_full_orchestration_and_fail_closed(self) -> None:
        store = self._new_clean_store()
        try:
            # Pre-seed placeholder merchant (merchant_no == agent_key) that should upgrade to harvey,
            # plus wide aggregator offers covering alias URL (/shop/harvey), invalid LLM shop (/shop/s999999),
            # alias-probed shop (/shop/s555555 with alias myalias), and goods fallback (/goods/G777).
            store.upsert_dock_merchants(
                [
                    DockMerchant(
                        platform="faka_16688",
                        agent_key="M80079297",
                        merchant_no="M80079297",
                        nickname="占位名",
                        goods_synced_at="2026-12-01T00:00:00Z",
                    )
                ],
                platform="faka_16688",
            )
            store.upsert_dock_merchants(
                [
                    DockMerchant(
                        platform="faka_16688",
                        agent_key="bogus_code",
                        merchant_no="",
                        nickname="无效店铺",
                        source="discovered_shop",
                    )
                ],
                platform="faka_16688",
            )
            store.upsert_dock_shop_seeds(
                [
                    DockShop(
                        platform="faka_16688",
                        shop_slug_key="s999999",
                        shop_slug="s999999",
                        nickname="误提码店",
                        description="店铺微信号 bogus_code",
                        agent_key="bogus_code",
                        agent_key_source="llm",
                        agent_key_verified=None,
                        shop_status="active",
                    ),
                    DockShop(
                        platform="faka_16688",
                        shop_slug_key="s555555",
                        shop_slug="s555555",
                        shop_alias="goodalias",
                        nickname="别名自动探测店",
                        description="纯简介无明文码",
                        shop_status="active",
                    ),
                ],
                platform="faka_16688",
            )
            store.update_dock_shop_info(
                "s555555",
                platform="faka_16688",
                shop_status="active",
                shop_alias="goodalias",
                info_synced_at="2026-12-06T00:00:00Z",
            )
            store.update_dock_shop_info(
                "s999999",
                platform="faka_16688",
                shop_status="active",
                info_synced_at="2026-12-06T00:00:00Z",
                llm_source_hash="keep",
            )
            # Wide offer pointing to alias /shop/harvey (should merge into s343514) + stale direct offer G_OLD
            store.upsert_offers(
                "nine_aipay",
                [
                    SupplyOffer(
                        source_id="nine_aipay",
                        external_id="agg_1",
                        title="聚合测试商品",
                        price=10.0,
                        url="https://www.16688.com.cn/shop/harvey",
                        shop_name="哈维别名店",
                        origin_platform="faka_16688",
                        origin_domain="www.16688.com.cn",
                        fetched_at="2026-12-06T00:00:00Z",
                    ),
                    SupplyOffer(
                        source_id="nine_aipay",
                        external_id="agg_2",
                        title="无shop链接商品",
                        price=11.0,
                        url="https://www.16688.com.cn/goods/G777",
                        shop_name="无Slug反查店",
                        origin_platform="faka_16688",
                        origin_domain="www.16688.com.cn",
                        fetched_at="2026-12-06T00:00:00Z",
                    ),
                ],
            )
            store.upsert_offers(
                "faka_16688",
                [
                    SupplyOffer(
                        source_id="faka_16688",
                        external_id="G_STALE",
                        title="已下架旧品",
                        price=5.0,
                        url="https://www.16688.com.cn/goods/G_STALE",
                        shop_name="哈维",
                        specs={"merchant_no": "M80079297", "agent_key": "M80079297"},
                        origin_platform="faka_16688",
                        origin_domain="www.16688.com.cn",
                        fetched_at="2026-12-05T00:00:00Z",
                    )
                ],
            )

            def merchant_http(url: str, hdrs: dict[str, str], body: Any) -> HttpResponse:
                if url.endswith("/merchantApi/SourceMerchant/supplyList"):
                    return _json_resp(url, {"code": 1, "data": {"total": 1, "list": [{"merchant_no": "M80079297", "goods_count": 1}]}})
                if url.endswith("/merchantApi/SourceGoods/leaderboardCards"):
                    return _json_resp(url, {"code": 1, "data": {"list": []}})
                if url.endswith("/merchantApi/SourceGoods/list"):
                    mno = (body or {}).get("merchant_no")
                    if mno == "M80079297":
                        return _json_resp(
                            url,
                            {
                                "code": 1,
                                "data": {
                                    "total": 1,
                                    "list": [
                                        {
                                            "id": 1,
                                            "goods_no": "G_NEW",
                                            "name": "Cursor Pro 独享",
                                            "agent_price": "38.0",
                                            "price": "50.0",
                                            "status": 1,
                                            "delivery_method": 1,
                                        }
                                    ],
                                },
                            },
                        )
                    if mno == "M555555":
                        return _json_resp(url, {"code": 1, "data": {"total": 0, "list": []}})
                    return _json_resp(url, {"code": 1, "data": {"total": 1, "list": [{"merchant": {"merchant_no": "M80079297"}}]}})
                if url.endswith("/merchantApi/Supply/resolveDockCode"):
                    dc = (body or {}).get("dock_code")
                    if dc == "harvey":
                        return _json_resp(url, {"code": 1, "data": {"merchant_no": "M80079297", "dock_code": "harvey", "nickname": "哈维"}})
                    if dc == "goodalias":
                        return _json_resp(url, {"code": 1, "data": {"merchant_no": "M555555", "dock_code": "goodalias", "nickname": "别名店"}})
                    return _json_resp(url, {"code": 0, "msg": "未找到该对接码对应的货源商", "data": None})
                if url.endswith("/merchantApi/SourceMerchant/detail"):
                    mno = (body or {}).get("merchant_no")
                    if mno == "M555555":
                        return _json_resp(url, {"code": 1, "data": {"merchant_no": "M555555", "nickname": "别名店", "shop_url": "https://www.16688.com.cn/shop/s555555"}})
                    return _json_resp(url, {"code": 1, "data": {"merchant_no": "M80079297", "nickname": "哈维", "shop_url": "https://www.16688.com.cn/shop/s343514"}})
                raise AssertionError(f"Unexpected merchant URL: {url}")

            def pub_http(url: str, hdrs: dict[str, str], body: Any) -> HttpResponse:
                if url.endswith("/shopApi/goods/detail"):
                    return _json_resp(url, {"code": 1, "data": {"shop_no": "s343514", "shop_alias": "harvey"}})
                if url.endswith("/shopApi/shop/detail"):
                    return _json_resp(
                        url,
                        {
                            "code": 1,
                            "data": {
                                "shop_no": "s343514",
                                "shop_alias": "harvey",
                                "name": "哈维官方店",
                                "announcement": "对接码：harvey",
                                "params": {"custom_navs": []},
                                "merchant": {"sales_count_text": "500+", "joined_months": 6},
                            },
                        },
                    )
                if url.endswith("/shopApi/goodsCategory/list"):
                    return _json_resp(url, {"code": 1, "data": [{"goods_category_no": "C1", "name": "AI编程"}]})
                if url.endswith("/shopApi/goods/list"):
                    return _json_resp(url, {"code": 1, "data": {"list": [{"goods_no": "G_NEW", "goods_category_no": "C1", "stock_available_quantity": 42}]}})
                raise AssertionError(f"Unexpected pub URL: {url}")

            def fake_llm(prompt: str, **kwargs: Any) -> tuple[dict[str, Any], dict[str, Any]]:
                # Extract first shop -> harvey
                return ({"items": [{"id": 1, "agent_key": "harvey"}]}, {"ok": True, "model_used": "stub-low"})

            res = sync_faka_16688_square(
                store,
                {"token": "tok_ok", "skip_recent_minutes": 0},
                max_discovery_pages=1,
                request_interval_seconds=0.15,
                shop_interval_seconds=0.15,
                http_client=_StubHttpClient(merchant_http),
                shop_http_client=_StubHttpClient(pub_http),
                llm_caller=fake_llm,
                auto_headless_auth=False,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["llm_keys_verified"], 2)  # harvey + goodalias
            # Alias shop 'harvey' merged into canonical 's343514'
            self.assertIsNone(store._dock_shops.find_one({"platform": "faka_16688", "shop_slug_key": "harvey"}))
            canon = store._dock_shops.find_one({"platform": "faka_16688", "shop_slug_key": "s343514"})
            self.assertIsNotNone(canon)
            self.assertEqual(canon["agent_key"], "harvey")
            self.assertTrue(canon["agent_key_verified"])

            # Placeholder M80079297 upgraded to harvey, bogus_code purged
            self.assertIsNone(store._dock_merchants.find_one({"platform": "faka_16688", "agent_key": "M80079297"}))
            self.assertIsNone(store._dock_merchants.find_one({"platform": "faka_16688", "agent_key": "bogus_code"}))
            self.assertIsNotNone(store._dock_merchants.find_one({"platform": "faka_16688", "agent_key": "harvey"}))
            # s999999 invalid key cleared + verified False
            s999 = store._dock_shops.find_one({"platform": "faka_16688", "shop_slug_key": "s999999"})
            self.assertEqual(s999["agent_key"], "")
            self.assertFalse(s999["agent_key_verified"])
            # G_NEW active with enriched stock=42, G_STALE deactivated
            g_new = store._offers.find_one({"source_id": "faka_16688", "external_id": "G_NEW"})
            g_stale = store._offers.find_one({"source_id": "faka_16688", "external_id": "G_STALE"})
            self.assertTrue(g_new["active"])
            self.assertTrue(g_new["in_stock"])
            self.assertEqual(g_new["stock_count"], 42)
            self.assertFalse(g_stale["active"])

            # Verify Phase 1C auth error returns Fail-Closed cleanly without uncaught exception
            def auth_fail_in_1c(url: str, hdrs: dict[str, str], body: Any) -> HttpResponse:
                if url.endswith("/merchantApi/Supply/resolveDockCode"):
                    return _json_resp(url, {"code": 401, "msg": "请先登录！", "data": None})
                return merchant_http(url, hdrs, body)

            store.update_dock_shop_info("s999999", platform="faka_16688", agent_key="recheck", agent_key_verified=None)
            res_auth = sync_faka_16688_square(
                store,
                {"token": "tok_ok", "skip_recent_minutes": 0},
                max_discovery_pages=1,
                request_interval_seconds=0.15,
                shop_interval_seconds=0.15,
                http_client=_StubHttpClient(auth_fail_in_1c),
                shop_http_client=_StubHttpClient(pub_http),
                llm_caller=fake_llm,
                auto_headless_auth=False,
            )
            self.assertFalse(res_auth["ok"])
            self.assertEqual(res_auth["status"], "auth_required")

            # Verify lowercase unverified discovered_shop placeholder ('harvey') is purged when upgraded to 'HARVEY'
            store.upsert_dock_merchants(
                [DockMerchant(platform="faka_16688", agent_key="harvey", merchant_no="", source="discovered_shop")],
                platform="faka_16688",
            )
            store.update_dock_shop_info("s343514", platform="faka_16688", agent_key="harvey", agent_key_verified=None)
            store.update_dock_shop_info("s999999", platform="faka_16688", agent_key="", agent_key_verified=False)

            def upper_case_http(url: str, hdrs: dict[str, str], body: Any) -> HttpResponse:
                if url.endswith("/merchantApi/Supply/resolveDockCode") and (body or {}).get("dock_code") == "harvey":
                    return _json_resp(url, {"code": 1, "data": {"merchant_no": "M80079297", "dock_code": "HARVEY", "nickname": "哈维"}})
                return merchant_http(url, hdrs, body)

            res_upper = sync_faka_16688_square(
                store,
                {"token": "tok_ok", "skip_recent_minutes": 0},
                max_discovery_pages=1,
                request_interval_seconds=0.15,
                shop_interval_seconds=0.15,
                http_client=_StubHttpClient(upper_case_http),
                shop_http_client=_StubHttpClient(pub_http),
                llm_caller=fake_llm,
                auto_headless_auth=False,
            )
            self.assertTrue(res_upper["ok"])
            self.assertIsNone(store._dock_merchants.find_one({"platform": "faka_16688", "agent_key": "harvey"}))
            self.assertIsNotNone(store._dock_merchants.find_one({"platform": "faka_16688", "agent_key": "HARVEY"}))
        finally:
            store.close()

    def test_sync_faka_16688_shops_folds_known_alias_before_upsert_zero_refetch(self) -> None:
        store = self._new_clean_store()
        try:
            # Canonical s343514 already synced in DB with shop_alias='HARVEY'
            store.upsert_dock_shop_seeds(
                [
                    DockShop(
                        platform="faka_16688",
                        shop_slug_key="s343514",
                        shop_slug="S343514",
                        shop_alias="HARVEY",
                        shop_url="https://www.16688.com.cn/shop/S343514",
                        nickname="派大星",
                        agent_key="HARVEY",
                        shop_status="active",
                    )
                ],
                platform="faka_16688",
            )
            store.update_dock_shop_info(
                "s343514",
                platform="faka_16688",
                shop_alias="HARVEY",
                shop_status="active",
                info_synced_at="2026-12-06T00:00:00Z",
            )
            # Wide aggregator offer points to alias URL /shop/harvey
            store.upsert_offers(
                "nine_aipay",
                [
                    SupplyOffer(
                        source_id="nine_aipay",
                        external_id="agg_alias_1",
                        title="别名跳转测试品",
                        price=9.9,
                        url="https://www.16688.com.cn/shop/harvey",
                        shop_name="派大星",
                        origin_platform="faka_16688",
                        origin_domain="www.16688.com.cn",
                        fetched_at="2026-12-06T00:00:00Z",
                    )
                ],
            )
            http_calls: list[str] = []

            def fail_if_called(url: str, hdrs: dict[str, str], body: Any) -> HttpResponse:
                http_calls.append(url)
                raise AssertionError(f"Alias should have folded locally without HTTP call: {url}")

            res = sync_faka_16688_shops(
                store,
                only_new_shops=True,
                request_interval_seconds=0.15,
                http_client=_StubHttpClient(fail_if_called),
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["shops_processed"], 0)
            self.assertEqual(http_calls, [])
            self.assertIsNone(store._dock_shops.find_one({"platform": "faka_16688", "shop_slug_key": "harvey"}))
            canon = store._dock_shops.find_one({"platform": "faka_16688", "shop_slug_key": "s343514"})
            self.assertIsNotNone(canon)
            self.assertEqual(canon["wide_offer_count"], 1)
        finally:
            store.close()

    def test_auto_apply_agent_opt_in_default_off_and_upgrades_dock_codes(self) -> None:
        store = self._new_clean_store()
        try:
            store.upsert_dock_shop_seeds(
                [
                    DockShop(
                        platform="faka_16688",
                        shop_slug_key="s2002",
                        shop_slug="S2002",
                        nickname="未带码店铺",
                        shop_url="https://www.16688.com.cn/shop/S2002",
                        shop_status="active",
                    )
                ],
                platform="faka_16688",
            )
            store.update_dock_shop_info("s2002", platform="faka_16688", shop_status="active", info_synced_at="2026-12-06T00:00:00Z")

            apply_calls: list[str] = []
            bound_mnos: set[str] = {"M1001"}

            def m_http(url: str, hdrs: dict[str, str], body: Any) -> HttpResponse:
                if url.endswith("/merchantApi/SourceMerchant/supplyList"):
                    rows = [{"status": 1, "merchant": {"merchant_no": "M1001"}, "supply": {"dock_code": "CODE1"}}]
                    if "M2002" in bound_mnos:
                        rows.append({"status": 1, "merchant": {"merchant_no": "M2002"}, "supply": {"dock_code": "CODE2"}})
                    return _json_resp(url, {"code": 1, "data": {"total": len(rows), "list": rows}})
                if url.endswith("/merchantApi/SourceGoods/leaderboardCards"):
                    return _json_resp(url, {"code": 1, "data": {"list": []}})
                if url.endswith("/merchantApi/SourceGoods/list"):
                    kw = (body or {}).get("keywords") or ""
                    mno = (body or {}).get("merchant_no") or ""
                    if kw == "" and not mno:
                        return _json_resp(
                            url,
                            {
                                "code": 1,
                                "data": {
                                    "total": 2,
                                    "list": [
                                        {"goods_no": "G1", "merchant": {"merchant_no": "M1001"}},
                                        {"goods_no": "G2", "merchant": {"merchant_no": "M2002"}},
                                    ],
                                },
                            },
                        )
                    if mno == "M2002" and "M2002" in bound_mnos:
                        return _json_resp(
                            url,
                            {
                                "code": 1,
                                "data": {
                                    "total": 1,
                                    "list": [{"id": 2, "goods_no": "G_PRIV2", "name": "私密商品2", "agent_price": "12", "price": "20", "status": 1}],
                                },
                            },
                        )
                    return _json_resp(url, {"code": 1, "data": {"total": 0, "list": []}})
                if url.endswith("/merchantApi/SourceMerchant/detail"):
                    mno = (body or {}).get("merchant_no")
                    return _json_resp(
                        url,
                        {
                            "code": 1,
                            "data": {
                                "merchant_no": mno,
                                "nickname": f"店{mno}",
                                "shop_url": "https://www.16688.com.cn/shop/S2002" if mno == "M2002" else "",
                            },
                        },
                    )
                if url.endswith("/merchantApi/SourceMerchant/applyAgent"):
                    mno = (body or {}).get("merchant_no") or ""
                    apply_calls.append(mno)
                    if mno == "M2002":
                        bound_mnos.add("M2002")
                        return _json_resp(url, {"code": 1, "msg": "操作成功", "data": {"status": 1}})
                    return _json_resp(url, {"code": 0, "msg": "已达上限", "data": None})
                raise AssertionError(f"Unexpected URL: {url}")

            # 1. Default auto_apply_agent=False -> never calls applyAgent
            res_default = sync_faka_16688_square(
                store,
                {"token": "tok_ok", "skip_recent_minutes": 0},
                include_shop_discovery=False,
                enrich_public_stock=False,
                max_discovery_pages=1,
                request_interval_seconds=0.15,
                http_client=_StubHttpClient(m_http),
                auto_headless_auth=False,
            )
            self.assertTrue(res_default["ok"])
            self.assertEqual(apply_calls, [])

            # 2. Explicit auto_apply_agent=True -> skips M1001, binds M2002, upgrades M2002 -> CODE2 and pulls G_PRIV2
            res_optin = sync_faka_16688_square(
                store,
                {"token": "tok_ok", "skip_recent_minutes": 0},
                include_shop_discovery=False,
                enrich_public_stock=False,
                max_discovery_pages=1,
                request_interval_seconds=0.15,
                http_client=_StubHttpClient(m_http),
                auto_headless_auth=False,
                auto_apply_agent=True,
            )
            self.assertTrue(res_optin["ok"])
            self.assertEqual(apply_calls, ["M2002"])
            self.assertEqual(res_optin["agents_applied"], 1)
            self.assertEqual(res_optin["agents_already"], 1)
            self.assertIsNone(store._dock_merchants.find_one({"platform": "faka_16688", "agent_key": "M2002"}))
            m2 = store._dock_merchants.find_one({"platform": "faka_16688", "agent_key": "CODE2"})
            self.assertIsNotNone(m2)
            self.assertEqual(m2["fetched_goods_count"], 1)
            s2 = store._dock_shops.find_one({"platform": "faka_16688", "shop_slug_key": "s2002"})
            self.assertEqual(s2["agent_key"], "CODE2")
            g2 = store._offers.find_one({"source_id": "faka_16688", "external_id": "G_PRIV2"})
            self.assertIsNotNone(g2)
            self.assertEqual(g2["specs"]["agent_key"], "CODE2")
        finally:
            store.close()

    def test_workbench_routes_for_16688_and_unified_all(self) -> None:
        store = self._new_clean_store()
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "wb_config.json"
            prev_env = os.environ.get("VIRTUAL_SHOP_CONFIG_FILE")
            os.environ["VIRTUAL_SHOP_CONFIG_FILE"] = str(cfg_file)
            invalidate_config_cache()
            try:
                store.upsert_dock_merchants(
                    [
                        DockMerchant(
                            platform="faka_16688",
                            agent_key="harvey",
                            merchant_no="M80079297",
                            nickname="哈维16688",
                            shop_url="https://www.16688.com.cn/shop/s343514",
                            goods_count=2,
                        )
                    ],
                    platform="faka_16688",
                )
                store.upsert_dock_shop_seeds(
                    [
                        DockShop(
                            platform="faka_16688",
                            shop_slug_key="s343514",
                            shop_slug="s343514",
                            shop_alias="harvey",
                            nickname="哈维店铺",
                            agent_key="harvey",
                            shop_status="active",
                        )
                    ],
                    platform="faka_16688",
                )
                app = create_workbench_app(
                    supply_store=store,
                    settings_module=types.SimpleNamespace(SITE_TITLE="DemoShop", PUBLISH_MODE="monetized_only", ENABLED_SOURCES=[]),
                )
                client = TestClient(app)

                r16 = client.get("/ldxp-square?platform=faka_16688")
                self.assertEqual(r16.status_code, 200)
                self.assertIn("16688 卡网", r16.text)

                r_all = client.get("/ldxp-square?platform=all&view=merchants")
                self.assertEqual(r_all.status_code, 200)
                self.assertIn("哈维16688", r_all.text)

                r_alias = client.get("/dock-square?platform=faka_16688&view=shops")
                self.assertEqual(r_alias.status_code, 200)
                self.assertIn("哈维店铺", r_alias.text)

                # Config saving on faka_16688 stays isolated from ldxp
                r_cfg = client.post(
                    "/api/ldxp-square/config",
                    json={"platform": "faka_16688", "token": "SECRET_16688_8888", "extra_agent_keys": "harvey, M80079297"},
                )
                self.assertEqual(r_cfg.status_code, 200)
                cfg_data = r_cfg.json()
                self.assertEqual(cfg_data["platform"], "faka_16688")
                self.assertEqual(cfg_data["masked_token"], "****8888")
                self.assertNotIn("SECRET_16688_8888", r_cfg.text)
                saved = json.loads(cfg_file.read_text(encoding="utf-8"))
                self.assertEqual(saved["supply"]["sources"]["faka_16688"]["token"], "SECRET_16688_8888")
                self.assertNotIn("ldxp", saved.get("supply", {}).get("sources", {}))

                r_csv = client.get("/api/ldxp-square/export.csv?platform=faka_16688&view=shops")
                self.assertEqual(r_csv.status_code, 200)
                self.assertIn("s343514", r_csv.text)
                self.assertIn("harvey", r_csv.text)
            finally:
                if prev_env is None:
                    os.environ.pop("VIRTUAL_SHOP_CONFIG_FILE", None)
                else:
                    os.environ["VIRTUAL_SHOP_CONFIG_FILE"] = prev_env
                invalidate_config_cache()
                store.close()


if __name__ == "__main__":
    unittest.main()
