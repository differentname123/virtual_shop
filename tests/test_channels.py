# -*- coding: utf-8 -*-
"""channels 双平台货架运维底座全量离线单测（unittest + pytest 双兼容）。"""
from __future__ import annotations

import hashlib
import hmac
import json
import unittest
from typing import Any, Callable, Mapping, Optional
from unittest.mock import patch

from channels import (
    ChannelApiError,
    ChannelAuthError,
    ChannelChallengeError,
    ChannelGoodsSpec,
    ChannelNotFoundError,
    ChannelTransportError,
    ChannelValidationError,
    Faka16688MerchantChannel,
    LdxpMerchantChannel,
    create_channel_client,
    generate_redeem_codes,
    normalize_channel_platform,
    sanitize_card_lines,
    sign_16688_openapi_params,
)
from supply.http_client import ChallengeInfo, HttpResponse


class _StubHttpClient:
    """可编程 HTTP 桩，记录请求并按路由回调返回 HttpResponse。"""

    def __init__(self, handler: Callable[[str, Mapping[str, str], Any], HttpResponse]) -> None:
        self.handler = handler
        self.calls: list[dict[str, Any]] = []
        self.closed = False

    def post(
        self,
        url: str,
        *,
        use_proxy: bool = False,
        headers: Optional[Mapping[str, str]] = None,
        json_body: Any = None,
        timeout: Optional[float] = None,
    ) -> HttpResponse:
        self.calls.append(
            {"url": url, "headers": dict(headers or {}), "json_body": json_body, "use_proxy": use_proxy}
        )
        return self.handler(url, headers or {}, json_body)

    def close(self) -> None:
        self.closed = True


def _json_resp(url: str, body: Any, *, status_code: int = 200) -> HttpResponse:
    return HttpResponse(url=url, final_url=url, status_code=status_code, text=json.dumps(body, ensure_ascii=False))


class TestChannelsOffline(unittest.TestCase):
    def test_redeem_code_generation_and_sanitization(self) -> None:
        codes = generate_redeem_codes(200, prefix="VIP", groups=4, group_len=4)
        self.assertEqual(len(codes), 200)
        self.assertEqual(len(set(codes)), 200)
        for c in codes:
            self.assertTrue(c.startswith("VIP-"))
            body = c.split("-", 1)[1].replace("-", "")
            self.assertEqual(len(body), 16)
            for ch in "0O1I":
                self.assertNotIn(ch, body)

        with self.assertRaises(ChannelValidationError):
            generate_redeem_codes(0)
        with self.assertRaises(ChannelValidationError):
            generate_redeem_codes(10, prefix="BAD PREFIX")

        cleaned = sanitize_card_lines(["  AAA-1  ", "", "BBB-2", "AAA-1"])
        self.assertEqual(cleaned, ["AAA-1", "BBB-2"])
        with self.assertRaises(ChannelValidationError):
            sanitize_card_lines("SINGLE-STRING")  # type: ignore[arg-type]
        with self.assertRaises(ChannelValidationError):
            sanitize_card_lines(["LINE1\nLINE2"])
        with self.assertRaises(ChannelValidationError):
            sanitize_card_lines(["   ", ""])

    def test_goods_spec_fail_closed_validation(self) -> None:
        default_spec = ChannelGoodsSpec(name="测试品", price=9.9)
        self.assertEqual(default_spec.status, 0)

        default_spec.validate("faka_16688")
        with self.assertRaises(ChannelValidationError):
            default_spec.validate("ldxp")

        ChannelGoodsSpec(name="链动测试品", price=9.9, category_id="299547").validate("ldxp")

        with self.assertRaises(ChannelValidationError):
            ChannelGoodsSpec(name="", price=1.0).validate("faka_16688")
        with self.assertRaises(ChannelValidationError):
            ChannelGoodsSpec(name="低价拦截", price=0.01).validate("faka_16688")
        with self.assertRaises(ChannelValidationError):
            ChannelGoodsSpec(name="坏状态", price=1.0, status=2).validate("faka_16688")
        with self.assertRaises(ChannelValidationError):
            ChannelGoodsSpec(name="开代理未配源分类", price=10.0, agent_status=1, agent_price=8.0).validate("faka_16688")
        self.assertEqual(normalize_channel_platform("16688"), "faka_16688")
        self.assertEqual(normalize_channel_platform("wzyp"), "ldxp")

    def test_fault_domain_isolation_and_rate_limit_backoff(self) -> None:
        with patch("channels.base.time.sleep", lambda *_: None):
            attempts = {"n": 0}

            def h_429_recover(url: str, headers: Mapping[str, str], body: Any) -> HttpResponse:
                attempts["n"] += 1
                if attempts["n"] <= 2:
                    return HttpResponse(
                        url=url,
                        status_code=429,
                        challenge=ChallengeInfo(blocked=True, blocker_type="rate_limit", detail="429"),
                    )
                return _json_resp(url, {"code": 1, "msg": "ok", "data": {"goods_no": "G100"}})

            cli = Faka16688MerchantChannel(token="tok", http_client=_StubHttpClient(h_429_recover))
            res = cli._post_envelope("/merchantApi/Goods/detail", {"goods_no": "G100"})
            self.assertEqual(res["data"]["goods_no"], "G100")
            self.assertEqual(attempts["n"], 3)

            cli_429 = Faka16688MerchantChannel(
                token="tok",
                http_client=_StubHttpClient(
                    lambda u, *_: HttpResponse(
                        url=u,
                        status_code=429,
                        challenge=ChallengeInfo(blocked=True, blocker_type="rate_limit", detail="429"),
                    )
                ),
            )
            with self.assertRaises(ChannelChallengeError):
                cli_429.verify_auth()

        cli_esa = LdxpMerchantChannel(
            token="tok",
            http_client=_StubHttpClient(lambda u, *_: HttpResponse(url=u, status_code=403, text="<html>Forbidden</html>")),
        )
        with self.assertRaises(ChannelChallengeError):
            cli_esa.list_categories()

        cli_500 = LdxpMerchantChannel(
            token="tok",
            http_client=_StubHttpClient(lambda u, *_: HttpResponse(url=u, status_code=502, text="Bad Gateway")),
        )
        with self.assertRaises(ChannelTransportError):
            cli_500.list_categories()

        cli_bad_json = LdxpMerchantChannel(
            token="tok",
            http_client=_StubHttpClient(lambda u, *_: HttpResponse(url=u, status_code=200, text="<html>not json")),
        )
        with self.assertRaises(ChannelTransportError):
            cli_bad_json.list_categories()

        cli_401 = LdxpMerchantChannel(
            token="tok",
            http_client=_StubHttpClient(lambda u, *_: _json_resp(u, {"code": 401, "msg": "token过期"})),
        )
        with self.assertRaises(ChannelAuthError):
            cli_401.verify_auth()

    def test_bounded_one_shot_headless_auth_refresh(self) -> None:
        refresh_calls = {"n": 0}

        def fake_extract(**kwargs: Any) -> dict[str, Any]:
            refresh_calls["n"] += 1
            return {"ok": True, "token": "fresh-tok", "cookie": "c=1", "device_key": "dk", "visitor_key": "vk"}

        def handler(url: str, headers: Mapping[str, str], body: Any) -> HttpResponse:
            tok = headers.get("Merchant-Token", "")
            if tok != "fresh-tok":
                return _json_resp(url, {"code": 401, "msg": "未登录"}, status_code=401)
            if url.endswith("/Auth/checkToken"):
                return _json_resp(url, {"code": 1, "data": {}})
            if url.endswith("/Auth/merchantInfo"):
                return _json_resp(url, {"code": 1, "data": {"merchant_no": "M100", "auth": {"auth_status": 2}}})
            return _json_resp(url, {"code": 0, "msg": "unexpected"})

        with patch("channels.faka_16688_merchant.extract_faka_16688_credentials_headless", fake_extract):
            cli = Faka16688MerchantChannel(token="stale-tok", http_client=_StubHttpClient(handler), auto_refresh_auth=True)
            health = cli.verify_auth()
            self.assertTrue(health.ok)
            self.assertEqual(health.merchant_id, "M100")
            self.assertEqual(refresh_calls["n"], 1)

            refresh_calls["n"] = 0
            cli_fail = Faka16688MerchantChannel(
                token="stale-tok",
                http_client=_StubHttpClient(lambda u, *_: _json_resp(u, {"code": 401, "msg": "expired"}, status_code=401)),
                auto_refresh_auth=True,
            )
            with self.assertRaises(ChannelAuthError):
                cli_fail.verify_auth()
            self.assertEqual(refresh_calls["n"], 1)

    def test_16688_lifecycle_create_halt_and_refill(self) -> None:
        state: dict[str, Any] = {
            "goods": {
                "G24670373": {
                    "goods_no": "G24670373",
                    "name": "既有线上商品",
                    "price": 1.0,
                    "status": 1,
                    "parent_goods_id": 0,
                    "goodsStock": {"available_quantity": 10},
                },
                "GPROXY1": {
                    "goods_no": "GPROXY1",
                    "name": "外部铺货商品",
                    "price": 5.0,
                    "status": 1,
                    "parent_goods_id": 999,
                    "goodsStock": {"available_quantity": 10},
                },
            },
            "cards": {},
        }

        def handler(url: str, headers: Mapping[str, str], body: Any) -> HttpResponse:
            if url.endswith("/Common/cover"):
                return _json_resp(url, {"code": 1, "data": {"url": "https://img.example/auto.jpg"}})
            if url.endswith("/Goods/detail"):
                gno = body["goods_no"]
                g = state["goods"].get(gno)
                if not g:
                    return _json_resp(url, {"code": 0, "msg": "商品不存在"})
                return _json_resp(url, {"code": 1, "data": g})
            if url.endswith("/Goods/list"):
                rows = list(state["goods"].values())
                return _json_resp(url, {"code": 1, "data": {"total": len(rows), "list": rows}})
            if url.endswith("/Goods/update"):
                gno = body.get("goods_no") or "GNEW1"
                cur_status = state["goods"].get(gno, {}).get("status", 1 if not body.get("goods_no") else 0)
                cards_list = state["cards"].setdefault(gno, [])
                unsold = sum(1 for c in cards_list if c["status"] == 0)
                state["goods"][gno] = {
                    "goods_no": gno,
                    "name": body["name"],
                    "image": body["image"],
                    "price": body["price"],
                    "cost_price": body["cost_price"],
                    "status": cur_status,
                    "parent_goods_id": 0,
                    "category": {"goods_category_no": body["goods_category_no"], "name": "AI"},
                    "goodsStock": {"available_quantity": unsold},
                }
                return _json_resp(url, {"code": 1, "msg": "保存成功", "data": {"goods_no": gno}})
            if url.endswith("/Goods/changeStatus"):
                gno = body["goods_no"]
                if gno not in state["goods"]:
                    return _json_resp(url, {"code": 0, "msg": "未找到"})
                state["goods"][gno]["status"] = body["status"]
                return _json_resp(url, {"code": 1, "msg": "ok"})
            if url.endswith("/StockSecretBatch/add"):
                gno = body["goods_no"]
                lst = state["cards"].setdefault(gno, [])
                existing_codes = {c["secret"] for c in lst if c["status"] == 0}
                imp, dup = 0, 0
                for ln in body["content"].splitlines():
                    if body.get("remove_repeat") and ln in existing_codes:
                        dup += 1
                        continue
                    existing_codes.add(ln)
                    lst.append({"id": len(lst) + 1, "secret": ln, "status": 0, "first": body.get("first", 0)})
                    imp += 1
                unsold = sum(1 for c in lst if c["status"] == 0)
                state["goods"][gno]["goodsStock"]["available_quantity"] = unsold
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "msg": "导入成功",
                        "data": {"import_count": imp, "stock_dup_count": dup, "available_quantity": unsold},
                    },
                )
            if url.endswith("/StockSecret/list"):
                gno = body["goods_no"]
                lst = [
                    c
                    for c in state["cards"].get(gno, [])
                    if body.get("status", "") == "" or c["status"] == body["status"]
                ]
                return _json_resp(url, {"code": 1, "data": {"total": len(lst), "list": lst}})
            if url.endswith("/StockSecret/statistics"):
                gno = body["goods_no"]
                lst = state["cards"].get(gno, [])
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "unsold": sum(1 for c in lst if c["status"] == 0),
                            "sold": sum(1 for c in lst if c["status"] == 2),
                            "invalid": sum(1 for c in lst if c["status"] == 3),
                            "expired": 0,
                        },
                    },
                )
            if url.endswith("/StockSecret/batchInvalidateAll"):
                gno = body["goods_no"]
                for c in state["cards"].get(gno, []):
                    if c["status"] == 0:
                        c["status"] = 3
                state["goods"][gno]["goodsStock"]["available_quantity"] = 0
                return _json_resp(url, {"code": 1, "msg": "已作废"})
            if url.endswith("/Goods/delete"):
                state["goods"].pop(body["goods_no"], None)
                return _json_resp(url, {"code": 1, "msg": "删除成功"})
            raise AssertionError(f"Unexpected URL: {url}")

        stub = _StubHttpClient(handler)
        with create_channel_client("16688", token="tok", http_client=stub) as cli:
            with self.assertRaises(ChannelValidationError):
                cli.update_goods("GPROXY1", ChannelGoodsSpec(name="尝试覆写", price=10.0))

            with self.assertRaises(ChannelNotFoundError):
                cli.get_goods("G_MISSING")

            created = cli.create_goods(ChannelGoodsSpec(name="自生成兑换码品", price=19.9, category_id="C1"))
            self.assertEqual(created.goods_id, "GNEW1")
            self.assertEqual(created.status, 0)
            self.assertEqual(created.image, "https://img.example/auto.jpg")

            r1 = cli.ensure_min_stock("GNEW1", min_stock=3, refill_count=3, prefix="C16")
            self.assertTrue(r1["refilled"])
            self.assertEqual(r1["before_stock"], 0)
            self.assertEqual(r1["after_stock"], 3)

            r2 = cli.ensure_min_stock("GNEW1", min_stock=3, refill_count=3)
            self.assertFalse(r2["refilled"])
            self.assertEqual(r2["after_stock"], 3)

            cli.set_on_shelf("GNEW1", verify=True)
            self.assertEqual(state["goods"]["GNEW1"]["status"], 1)
            h1 = cli.emergency_halt("GNEW1", clear_cards=False)
            self.assertEqual(h1["status"], 0)
            self.assertEqual(h1["stock_count"], 3)
            h2 = cli.emergency_halt("GNEW1", clear_cards=True)
            self.assertEqual(h2["status"], 0)
            self.assertEqual(h2["stock_count"], 0)
            self.assertEqual(h2["clear_detail"]["remaining_unsold"], 0)

            cli.delete_goods("GNEW1")
            self.assertNotIn("GNEW1", state["goods"])
            self.assertIn("G24670373", state["goods"])
        # 外部注入的 http_client 所有权归调用方，with 退出不应越权关闭
        self.assertFalse(stub.closed)

        # 客户端自行创建的内部传输层应在 with 退出时确定性释放
        with patch("channels.base.create_chrome_transport", return_value=stub):
            with create_channel_client("16688", token="tok") as owned_cli:
                self.assertTrue(owned_cli._own_client)
        self.assertTrue(stub.closed)

    def test_ldxp_status_verify_mismatch_and_halt(self) -> None:
        def bad_verify_handler(url: str, headers: Mapping[str, str], body: Any) -> HttpResponse:
            if url.endswith("/Goods/statusUpdate"):
                return _json_resp(url, {"code": 1, "msg": "success"})
            if url.endswith("/Goods/info"):
                return _json_resp(
                    url,
                    {"code": 1, "data": {"id": 101, "name": "test", "price": 10, "status": 1, "parent_id": 0}},
                )
            return _json_resp(url, {"code": 0, "msg": "not found"})

        cli = LdxpMerchantChannel(token="tok", http_client=_StubHttpClient(bad_verify_handler))
        with self.assertRaises(ChannelApiError) as cm:
            cli.set_off_shelf("101", verify=True)
        self.assertEqual(cm.exception.code, "status_mismatch")

    def test_16688_invalidate_cards_and_openapi_probe(self) -> None:
        def handler(url: str, headers: Mapping[str, str], body: Any) -> HttpResponse:
            if url.endswith("/OpenApi/detail"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {"app_id": "20880001", "secret": "sec001", "gateway": "https://www.16688.com.cn/openApi"},
                    },
                )
            if url.endswith("/openApi/merchant/balance"):
                return _json_resp(
                    url,
                    {"code": 0, "msg": "短时间OpenAPI不再恢复", "data": None},
                )
            if url.endswith("/StockSecret/batchInvalidate"):
                return _json_resp(url, {"code": 1, "msg": "作废成功"})
            return _json_resp(url, {"code": 0, "msg": "unexpected"})

        cli = Faka16688MerchantChannel(token="tok", http_client=_StubHttpClient(handler))
        probe = cli.probe_openapi_status()
        self.assertFalse(probe["available"])
        self.assertEqual(probe["code"], 0)
        self.assertIn("不再恢复", probe["msg"])

        inv = cli.invalidate_cards("G1", [10, "11", 10], reason="price_inverted")
        self.assertTrue(inv["ok"])
        self.assertEqual(inv["ids"], [10, 11])
        with self.assertRaises(ChannelValidationError):
            cli.invalidate_cards("G1", [])

    def test_ldxp_full_lifecycle_create_update_cards_halt_and_proxy_guard(self) -> None:
        refresh_calls = {"n": 0}
        state: dict[str, Any] = {
            "goods": {
                "200": {
                    "id": 200,
                    "name": "外部链动铺货商品",
                    "price": 15.0,
                    "status": 1,
                    "parent_id": 8888,
                    "category_id": 299547,
                    "extend": {"stock_count": 5},
                }
            },
            "cards": {},
            "next_gid": 300,
            "next_cid": 1000,
        }

        def fake_extract_ldxp(**kwargs: Any) -> dict[str, Any]:
            refresh_calls["n"] += 1
            return {"ok": True, "token": "ldxp-fresh", "cookie": "ck=1"}

        def handler(url: str, headers: Mapping[str, str], body: Any) -> HttpResponse:
            if headers.get("Merchant-Token") != "ldxp-fresh":
                return _json_resp(url, {"code": 401, "msg": "token失效"}, status_code=401)
            if url.endswith("/goodsCategory/list"):
                return _json_resp(url, {"code": 1, "data": {"total": 1, "list": [{"id": 299547, "name": "Gemini", "status": 1, "sort": 1}]}})
            if url.endswith("/Goods/info"):
                gid = str(body["id"])
                g = state["goods"].get(gid)
                if not g:
                    return _json_resp(url, {"code": 0, "msg": "商品不存在"})
                return _json_resp(url, {"code": 1, "data": g})
            if url.endswith("/Goods/list"):
                rows = list(state["goods"].values())
                if body.get("is_proxy") == 0:
                    rows = [r for r in rows if int(r.get("parent_id") or 0) == 0]
                return _json_resp(url, {"code": 1, "data": {"total": len(rows), "list": rows}})
            if url.endswith("/Goods/update"):
                gid = int(body.get("id") or 0)
                if gid == 0:
                    state["next_gid"] += 1
                    gid = state["next_gid"]
                state["goods"][str(gid)] = {
                    "id": gid,
                    "name": body["name"],
                    "price": body["price"],
                    "cost_price": body["cost_price"],
                    "status": body["status"],
                    "category_id": body["category_id"],
                    "image": body["image"],
                    "agent_status": body["agent_status"],
                    "agent_price1": body["agent_price1"],
                    "parent_id": 0,
                    "extend": None,
                }
                state["cards"].setdefault(str(gid), [])
                # 故意返回空 data 测试 list_goods 精确反查新 ID 逻辑
                return _json_resp(url, {"code": 1, "msg": "success", "data": {}})
            if url.endswith("/Goods/statusUpdate"):
                gid = str(body["id"])
                if gid not in state["goods"]:
                    return _json_resp(url, {"code": 0, "msg": "不存在"})
                state["goods"][gid]["status"] = body["status"]
                return _json_resp(url, {"code": 1, "msg": "success"})
            if url.endswith("/GoodsCardStorage/add"):
                gid = str(body["goods_id"])
                lst = state["cards"].setdefault(gid, [])
                existing = {c["secret"] for c in lst if c["status"] == 0}
                imp, dup = 0, 0
                for ln in body["content"].splitlines():
                    if body.get("remove_repeat") and ln in existing:
                        dup += 1
                        continue
                    existing.add(ln)
                    state["next_cid"] += 1
                    lst.append({"id": state["next_cid"], "secret": ln, "status": 0, "first": body.get("first", 0)})
                    imp += 1
                return _json_resp(
                    url,
                    {"code": 1, "msg": f"共 {imp + dup} 张卡密，去除重复 {dup} 张，成功添加 {imp} 张卡密！", "data": None},
                )
            if url.endswith("/goodsCardStorage/list"):
                gid = str(body["goods_id"])
                lst = state["cards"].get(gid, [])
                st = body.get("status", "")
                if st != "":
                    lst = [c for c in lst if c["status"] == st]
                return _json_resp(url, {"code": 1, "data": {"total": len(lst), "list": lst}})
            if url.endswith("/goodsCardStorage/batchDelete"):
                gid = str(body["goods_id"])
                del_ids = set(body["ids"])
                state["cards"][gid] = [c for c in state["cards"].get(gid, []) if c["id"] not in del_ids]
                return _json_resp(url, {"code": 1, "msg": "删除成功"})
            if url.endswith("/GoodsCardStorage/batchClear"):
                gid = str(body["goods_id"])
                state["cards"][gid] = [c for c in state["cards"].get(gid, []) if c["status"] != 0]
                return _json_resp(url, {"code": 1, "msg": "success"})
            if url.endswith("/Goods/delete"):
                state["goods"].pop(str(body["id"]), None)
                return _json_resp(url, {"code": 1, "msg": "删除成功"})
            raise AssertionError(f"Unexpected ldxp URL: {url}")

        with patch("channels.ldxp_merchant.extract_ldxp_credentials_headless", fake_extract_ldxp):
            cli = LdxpMerchantChannel(token="ldxp-stale", http_client=_StubHttpClient(handler), auto_refresh_auth=True)
            cats = cli.list_categories()
            self.assertEqual(refresh_calls["n"], 1)
            self.assertEqual(cats[0].category_id, "299547")

            with self.assertRaises(ChannelValidationError):
                cli.update_goods("200", ChannelGoodsSpec(name="铺货拦截", price=20.0, category_id="299547"))

            created = cli.create_goods(
                ChannelGoodsSpec(name="链动兑换码新品", price=99.9, category_id="299547", agent_status=1, agent_price=66.6)
            )
            self.assertEqual(created.goods_id, "301")
            self.assertEqual(created.status, 0)
            self.assertEqual(created.agent_status, 1)
            self.assertEqual(created.agent_price, 66.6)

            add_res = cli.add_cards("301", ["L-AAAA", "L-BBBB"])
            self.assertEqual(add_res.imported_count, 2)
            self.assertEqual(add_res.available_stock, 2)

            refill_res = cli.ensure_min_stock("301", min_stock=4, refill_count=3, prefix="LD")
            self.assertTrue(refill_res["refilled"])
            self.assertEqual(refill_res["after_stock"], 5)

            page = cli.list_cards("301", status="unsold")
            cli.delete_cards("301", [page.items[0].card_id])
            self.assertEqual(cli.list_cards("301", status="unsold").total, 4)

            cli.set_on_shelf("301", verify=True)
            halt = cli.emergency_halt("301", clear_cards=True)
            self.assertEqual(halt["status"], 0)
            self.assertEqual(halt["clear_detail"]["remaining_unsold"], 0)

            cli.delete_goods("301")
            self.assertNotIn("301", state["goods"])
            self.assertIn("200", state["goods"])

    def test_16688_openapi_hmac_signature_matches_php_spec(self) -> None:
        params = {
            "app_id": "2088085623222072",
            "timestamp": 1710000000,
            "nonce": "a1b2c3d4e5f67890",
            "price": 10.0,
            "flag": True,
            "meta": {"z": "中文", "a": [1, False]},
        }
        got = sign_16688_openapi_params("stockSecret", "invalidateAll", params, "sec123")
        expected_plain = (
            "POST\n"
            "stocksecret\n"
            "invalidateall\n"
            'app_id=2088085623222072&flag=true&meta={"a":[1,false],"z":"中文"}&nonce=a1b2c3d4e5f67890&price=10&timestamp=1710000000'
        )
        expected = hmac.new(b"sec123", expected_plain.encode("utf-8"), hashlib.sha256).hexdigest()
        self.assertEqual(got, expected)

    def test_16688_wallet_orders_complaints_supply_and_dock(self) -> None:
        state = {"is_agent": False, "agent_status": 1, "docked": False}

        def handler(url: str, headers: Mapping[str, str], body: Any) -> HttpResponse:
            if url.endswith("/Wallet/info"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "platform": {"available_money": 369.309, "freeze_money": 19},
                            "deposit": {"available_money": 276},
                        },
                    },
                )
            if url.endswith("/dashboard/workplace"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "topbar": {"platform_money": 369.309, "order_pending_count": 1, "complaint_count": 2, "risk_count": 0},
                            "statistics": {"today_amount": 39.8, "today_count": 2, "yesterday_amount": 57, "yesterday_count": 3},
                        },
                    },
                )
            if url.endswith("/Order/list"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "total": 1,
                            "list": [
                                {
                                    "trade_no": "FF270102510065",
                                    "goods_no": "G55695353",
                                    "goods_name": "谷歌扫码处理",
                                    "parent_goods_id": 314904,
                                    "quantity": 1,
                                    "total_amount": 19.76,
                                    "cost_amount": 19,
                                    "profit_amount": 0.21,
                                    "refund_amount": 0,
                                    "status": 4,
                                    "contact_email": "buyer@example.com",
                                    "create_time": 1798827072,
                                }
                            ],
                        },
                    },
                )
            if url.endswith("/Complaint/list"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "total": 1,
                            "list": [
                                {
                                    "complaint_no": "SC11080581",
                                    "trade_no": "FF270101742447",
                                    "contact_email": "u@example.com",
                                    "reason": "卡密异常",
                                    "status": 0,
                                    "apply_time": 1798772836,
                                    "expire_time": 1798859236,
                                    "unread_count": 1,
                                    "order": {"goods_name": "扫码卡密", "total_amount": 19.9},
                                }
                            ],
                        },
                    },
                )
            if url.endswith("/Supply/resolveDockCode"):
                self.assertEqual(body["dock_code"], "GOODCODE")
                return _json_resp(url, {"code": 1, "data": {"merchant_no": "M12526061", "nickname": "源头大店"}})
            if url.endswith("/SourceGoods/list"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "total": 1,
                            "list": [
                                {
                                    "goods_no": "G86749701",
                                    "name": "Gemini Pro 月卡",
                                    "agent_price": 100,
                                    "price": 120,
                                    "delivery_method": 1,
                                    "sales_count": 88,
                                    "linked": False,
                                    "merchant": {"merchant_no": "M12526061"},
                                    "supply": {"nickname": "源头大店"},
                                    "sourceCategory": {"name": "AI与效率"},
                                }
                            ],
                        },
                    },
                )
            if url.endswith("/SourceMerchant/checkAgent"):
                return _json_resp(
                    url,
                    {"code": 1, "data": {"is_self": False, "is_agent": state["is_agent"], "status": state["agent_status"]}},
                )
            if url.endswith("/SourceMerchant/applyAgent"):
                state["is_agent"] = True
                return _json_resp(url, {"code": 1, "data": {"status": state["agent_status"]}})
            if url.endswith("/SourceGoods/batchLink"):
                self.assertEqual(body["scope"], "selected")
                self.assertEqual(body["goods_nos"], ["G86749701"])
                self.assertEqual(body["markup_rate"], 15.0)
                self.assertEqual(body["category_mode"], "assign")
                self.assertEqual(body["goods_category_no"], "C544387")
                state["docked"] = True
                return _json_resp(url, {"code": 1, "data": {"success_count": 1, "skip_count": 0, "fail_count": 0, "fail_list": []}})
            if url.endswith("/Goods/list"):
                rows = (
                    [
                        {
                            "goods_no": "G99900011",
                            "name": "Gemini Pro 月卡",
                            "price": 115.0,
                            "status": 1,
                            "parent_goods_id": 34765,
                            "goodsStock": {"available_quantity": 0},
                        }
                    ]
                    if state["docked"]
                    else []
                )
                return _json_resp(url, {"code": 1, "data": {"total": len(rows), "list": rows}})
            return _json_resp(url, {"code": 0, "msg": f"unexpected {url}"})

        with patch("channels.base.time.sleep", lambda *_: None):
            cli = Faka16688MerchantChannel(token="tok", http_client=_StubHttpClient(handler))
            w = cli.get_wallet_and_overview()
            self.assertEqual(w.available_money, 369.31)
            self.assertEqual(w.freeze_money, 19.0)
            self.assertEqual(w.deposit_money, 276.0)
            self.assertEqual(w.today_count, 2)
            self.assertEqual(w.pending_complaints, 2)

            tot_o, orders = cli.list_orders()
            self.assertEqual(tot_o, 1)
            self.assertTrue(orders[0].is_proxy)
            self.assertEqual(orders[0].status_label, "已发货")

            tot_c, comps = cli.list_complaints(pending_only=True)
            self.assertEqual(tot_c, 1)
            self.assertTrue(comps[0].is_pending)

            tot_s, sup = cli.search_supply_goods(dock_code="goodcode")
            self.assertEqual(tot_s, 1)
            self.assertEqual(sup[0].goods_id, "G86749701")
            self.assertEqual(sup[0].wholesale_price, 100.0)

            # Fail-Closed：16688 超 25% 加价直接拒绝不发请求
            with self.assertRaises(ChannelValidationError):
                cli.dock_supply_goods(source_goods_id="G86749701", supplier_id="M12526061", markup_rate=30.0)

            dock_res = cli.dock_supply_goods(
                source_goods_id="G86749701",
                supplier_id="M12526061",
                markup_rate=15.0,
                category_id="C544387",
                name="Gemini Pro 月卡",
            )
            self.assertTrue(dock_res.ok)
            self.assertFalse(dock_res.pending_approval)
            self.assertEqual(dock_res.docked_goods_id, "G99900011")
            self.assertEqual(dock_res.docked_item_url, "https://www.16688.com.cn/goods/G99900011")

    def test_ldxp_wallet_orders_complaints_supply_and_dock(self) -> None:
        captured: list[tuple[str, Any]] = []

        def handler(url: str, headers: Mapping[str, str], body: Any) -> HttpResponse:
            captured.append((url, body))
            if url.endswith("/wallet/info"):
                return _json_resp(url, {"code": 1, "data": {"platform": {"available_money": 88.5, "freeze_money": 10.0}}})
            if url.endswith("/dashboard/workplace"):
                return _json_resp(
                    url,
                    {"code": 1, "data": {"topbar": {"complaint_count": 1}, "statistics": {"today_amount": 25.0, "today_count": 1}}},
                )
            if url.endswith("/order/list"):
                self.assertEqual(body["status"], 999)
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "total": 1,
                            "list": [
                                {
                                    "trade_no": "LD20270102001",
                                    "goods_id": 55,
                                    "goods_name": "链动卡密品",
                                    "quantity": 1,
                                    "total_price": 25.0,
                                    "status": 2,
                                    "parent_id": 0,
                                }
                            ],
                        },
                    },
                )
            if url.endswith("/complaint/list"):
                self.assertEqual(body["page_status"], "Pedding")
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "total": 1,
                            "list": [{"id": 9, "trade_no": "LD20270102001", "goods_name": "链动卡密品", "reason": "无效", "status": 0}],
                        },
                    },
                )
            if url.endswith("/MyParent/searchGoodsList"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "total": 1,
                            "list": [
                                {
                                    "id": 888,
                                    "name": "链动源头商品",
                                    "cost_price": 10.0,
                                    "price": 15.0,
                                    "agent_price_limit": 13.0,
                                    "stock_count": 42,
                                    "goods_type": "card",
                                    "user": {"nickname": "一手商", "agent_key": "ak001"},
                                    "goods_key": "gkey888",
                                    "child": None,
                                }
                            ],
                        },
                    },
                )
            if url.endswith("/MyParent/connectGoods"):
                # 验证自动遵守最低控价 13.0（10 * 1.1 = 11 < 13 -> 自动对齐到 13.0 / +30%）
                self.assertEqual(body["goods_id"], 888)
                self.assertEqual(body["price"], 13.0)
                self.assertEqual(body["add_rate"], 30.0)
                self.assertEqual(body["add_type"], 1)
                return _json_resp(url, {"code": 1, "msg": "操作成功"})
            if url.endswith("/Goods/list"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "total": 1,
                            "list": [
                                {
                                    "id": 9901,
                                    "parent_id": 888,
                                    "name": "链动源头商品",
                                    "price": 13.0,
                                    "status": 1,
                                    "goods_key": "mykey9901",
                                }
                            ],
                        },
                    },
                )
            return _json_resp(url, {"code": 0, "msg": f"unexpected {url}"})

        with patch("channels.base.time.sleep", lambda *_: None):
            cli = LdxpMerchantChannel(token="tok", http_client=_StubHttpClient(handler))
            w = cli.get_wallet_and_overview()
            self.assertEqual(w.available_money, 88.5)
            self.assertEqual(w.pending_complaints, 1)

            tot_o, orders = cli.list_orders()
            self.assertEqual(tot_o, 1)
            self.assertEqual(orders[0].trade_no, "LD20270102001")

            tot_c, comps = cli.list_complaints(pending_only=True)
            self.assertEqual(tot_c, 1)
            self.assertTrue(comps[0].is_pending)

            with self.assertRaises(ChannelValidationError):
                cli.search_supply_goods(keywords="", dock_code="")

            tot_s, sup = cli.search_supply_goods(keywords="链动")
            self.assertEqual(tot_s, 1)
            self.assertEqual(sup[0].min_retail_price, 13.0)

            dock = cli.dock_supply_goods(
                source_goods_id="888",
                supplier_id="ak001",
                markup_rate=10.0,
                name="链动源头商品",
                cost_price=10.0,
                min_retail_price=13.0,
            )
            self.assertTrue(dock.ok)
            self.assertEqual(dock.docked_goods_id, "9901")
            self.assertEqual(dock.docked_item_url, "https://wzyp.cn/item/mykey9901")

    def test_16688_dock_with_target_price_and_fixed_markup_amount(self) -> None:
        state = {"price": 12.3, "updates": []}

        def handler(url: str, _headers: Mapping[str, str], body: Any) -> HttpResponse:
            if url.endswith("/SourceGoods/detail"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "id": 778899,
                            "goods_no": "G1001",
                            "name": "ChatGPT Go 月卡",
                            "agent_price": 10.0,
                            "price": 12.0,
                            "merchant": {"merchant_no": "M1001"},
                        },
                    },
                )
            if url.endswith("/SourceMerchant/checkAgent"):
                return _json_resp(url, {"code": 1, "data": {"is_self": False, "is_agent": True, "status": 1}})
            if url.endswith("/SourceGoods/batchLink"):
                self.assertEqual(body["goods_nos"], ["G1001"])
                self.assertEqual(body["markup_rate"], 23.4)
                return _json_resp(url, {"code": 1, "data": {"success_count": 1, "skip_count": 0, "fail_count": 0}})
            if url.endswith("/Goods/list"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "total": 1,
                            "list": [
                                {
                                    "goods_no": "G_PROXY_1",
                                    "name": "ChatGPT Go 月卡",
                                    "price": state["price"],
                                    "cost_price": 10.0,
                                    "status": 1,
                                    "parent_goods_id": 778899,
                                }
                            ],
                        },
                    },
                )
            if url.endswith("/Goods/detail"):
                if body.get("goods_no") == "G_SELF_1":
                    return _json_resp(url, {"code": 1, "data": {"goods_no": "G_SELF_1", "name": "自营", "price": 50.0, "cost_price": 20.0, "parent_goods_id": 0}})
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "goods_no": "G_PROXY_1",
                            "name": "ChatGPT Go 月卡",
                            "price": state["price"],
                            "cost_price": 10.0,
                            "status": 1,
                            "parent_goods_id": 778899,
                            "goods_category_no": "C001",
                            "sort": 0,
                            "remark": "",
                            "fee_payer": -1,
                        },
                    },
                )
            if url.endswith("/Goods/update"):
                state["updates"].append(dict(body))
                self.assertEqual(body["markup_type"], 1)
                self.assertEqual(body["markup_money"], 2.34)
                state["price"] = 12.34
                return _json_resp(url, {"code": 1, "msg": "保存成功"})
            return _json_resp(url, {"code": 0, "msg": f"unexpected {url}"})

        with patch("channels.base.time.sleep", lambda *_: None):
            cli = Faka16688MerchantChannel(token="tok", http_client=_StubHttpClient(handler))
            # 直接传 target_price（支持完整链接），自动推导 target_price 模式并精调到 ¥12.34
            res = cli.dock_supply_goods(
                source_goods_id="https://www.16688.com.cn/goods/g1001",
                target_price=12.34,
            )
            self.assertTrue(res.ok)
            self.assertEqual(res.docked_goods_id, "G_PROXY_1")
            self.assertEqual(res.docked_price, 12.34)
            self.assertEqual(len(state["updates"]), 1)

            # Fail-Closed：目标价超 16688 成本 +25% 上限直接拒发
            with self.assertRaises(ChannelValidationError):
                cli.dock_supply_goods(source_goods_id="G1001", supplier_id="M1001", cost_price=10.0, target_price=12.51)

            # Fail-Closed：禁止对自营商品调用代理改价接口，且改价必须显式指定定价参数
            with self.assertRaises(ChannelValidationError):
                cli.update_proxy_goods_pricing("G_SELF_1", target_price=55.0)
            with self.assertRaises(ChannelValidationError):
                cli.update_proxy_goods_pricing("G_PROXY_1")

    def test_16688_dock_reprice_fails_closed_when_parent_id_unmatched(self) -> None:
        update_calls: list[dict[str, Any]] = []

        def handler(url: str, _headers: Mapping[str, str], body: Any) -> HttpResponse:
            if url.endswith("/SourceGoods/detail"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "id": 778899,
                            "goods_no": "G1001",
                            "name": "同名商品",
                            "agent_price": 10.0,
                            "price": 12.0,
                            "merchant": {"merchant_no": "M1001"},
                        },
                    },
                )
            if url.endswith("/SourceMerchant/checkAgent"):
                return _json_resp(url, {"code": 1, "data": {"is_self": False, "is_agent": True, "status": 1}})
            if url.endswith("/SourceGoods/batchLink"):
                return _json_resp(url, {"code": 1, "data": {"success_count": 1, "skip_count": 0, "fail_count": 0}})
            if url.endswith("/Goods/list"):
                # 故意仅返回另一个不同 parent_goods_id 的同名代理品，严禁误改
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "total": 1,
                            "list": [
                                {
                                    "goods_no": "G_OTHER_PROXY",
                                    "name": "同名商品",
                                    "price": 11.0,
                                    "cost_price": 10.0,
                                    "status": 1,
                                    "parent_goods_id": 999999,
                                }
                            ],
                        },
                    },
                )
            if url.endswith("/Goods/update"):
                update_calls.append(dict(body))
                return _json_resp(url, {"code": 1, "msg": "保存成功"})
            return _json_resp(url, {"code": 0, "msg": f"unexpected {url}"})

        with patch("channels.base.time.sleep", lambda *_: None):
            cli = Faka16688MerchantChannel(token="tok", http_client=_StubHttpClient(handler))
            with self.assertRaises(ChannelApiError) as ctx:
                cli.dock_supply_goods(
                    source_goods_id="G1001",
                    supplier_id="M1001",
                    cost_price=10.0,
                    target_price=12.34,
                )
            self.assertEqual(ctx.exception.code, "dock_reprice_target_not_found")
            self.assertEqual(update_calls, [])

    def test_16688_dock_already_linked_updates_price_when_requested(self) -> None:
        update_calls: list[dict[str, Any]] = []

        def handler(url: str, _headers: Mapping[str, str], body: Any) -> HttpResponse:
            if url.endswith("/SourceGoods/detail"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "id": 778899,
                            "goods_no": "G1001",
                            "name": "已铺老品",
                            "agent_price": 10.0,
                            "price": 12.0,
                            "merchant": {"merchant_no": "M1001"},
                        },
                    },
                )
            if url.endswith("/SourceMerchant/checkAgent"):
                return _json_resp(url, {"code": 1, "data": {"is_self": False, "is_agent": True, "status": 1}})
            if url.endswith("/SourceGoods/batchLink"):
                return _json_resp(url, {"code": 1, "data": {"success_count": 0, "skip_count": 1, "fail_count": 0}})
            if url.endswith("/Goods/list"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "total": 1,
                            "list": [
                                {
                                    "goods_no": "G_OLD_PROXY",
                                    "name": "店主改过名",
                                    "price": 11.0,
                                    "cost_price": 10.0,
                                    "status": 1,
                                    "parent_goods_id": 778899,
                                }
                            ],
                        },
                    },
                )
            if url.endswith("/Goods/detail"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "goods_no": "G_OLD_PROXY",
                            "name": "店主改过名",
                            "price": 11.5 if update_calls else 11.0,
                            "cost_price": 10.0,
                            "status": 1,
                            "parent_goods_id": 778899,
                            "goods_category_no": "C001",
                        },
                    },
                )
            if url.endswith("/Goods/update"):
                update_calls.append(dict(body))
                return _json_resp(url, {"code": 1, "msg": "保存成功"})
            return _json_resp(url, {"code": 0, "msg": f"unexpected {url}"})

        with patch("channels.base.time.sleep", lambda *_: None):
            cli = Faka16688MerchantChannel(token="tok", http_client=_StubHttpClient(handler))
            res = cli.dock_supply_goods(
                source_goods_id="G1001",
                supplier_id="M1001",
                markup_rate=15.0,
                update_if_linked=True,
            )
            self.assertTrue(res.ok)
            self.assertTrue(res.already_linked)
            self.assertEqual(res.docked_goods_id, "G_OLD_PROXY")
            self.assertEqual(res.docked_price, 11.5)
            self.assertEqual(len(update_calls), 1)
            self.assertEqual(update_calls[0]["markup_type"], 0)
            self.assertEqual(update_calls[0]["markup_rate"], 15.0)

    def test_ldxp_dock_with_target_price_and_min_limit_guard(self) -> None:
        def handler(url: str, _headers: Mapping[str, str], body: Any) -> HttpResponse:
            if url.endswith("/MyParent/connectGoods"):
                self.assertEqual(body["goods_id"], 501)
                self.assertEqual(body["add_type"], 2)
                self.assertEqual(body["add_price"], 4.5)
                self.assertEqual(body["price"], 14.5)
                return _json_resp(url, {"code": 1, "msg": "操作成功"})
            if url.endswith("/Goods/list"):
                return _json_resp(
                    url,
                    {
                        "code": 1,
                        "data": {
                            "total": 1,
                            "list": [{"id": 9001, "parent_id": 501, "name": "链动品", "price": 14.5, "status": 1, "goods_key": "k9001"}],
                        },
                    },
                )
            return _json_resp(url, {"code": 0, "msg": f"unexpected {url}"})

        with patch("channels.base.time.sleep", lambda *_: None):
            cli = LdxpMerchantChannel(token="tok", http_client=_StubHttpClient(handler))
            with self.assertRaises(ChannelValidationError):
                cli.dock_supply_goods(source_goods_id="501", target_price=12.0, cost_price=10.0, min_retail_price=13.0)
            res = cli.dock_supply_goods(source_goods_id="501", target_price=14.5, cost_price=10.0, name="链动品")
            self.assertTrue(res.ok)
            self.assertEqual(res.docked_price, 14.5)


if __name__ == "__main__":
    unittest.main()
