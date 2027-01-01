# -*- coding: utf-8 -*-
"""核心履约流转引擎端到端测试：状态机并发、优先级切源、防双花、自有库存、协议签名与前后台接口。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import hashlib
import hmac
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from typing import Any, Optional

import httpx
from fastapi.testclient import TestClient

from catalog.schema import Item
from catalog.store import CatalogPage
from core.config_loader import invalidate_config_cache
from fulfillment.adapters.acg_faka import AcgFakaUpstreamAdapter, sign_acg_faka_params
from fulfillment.adapters.base import UpstreamAdapter
from fulfillment.adapters.dujiao_next import DujiaoNextUpstreamAdapter, sign_dujiao_next_request
from fulfillment.adapters.faka_16688 import Faka16688UpstreamAdapter, extract_16688_goods_no
from fulfillment.adapters.ldxp import LdxpUpstreamAdapter, extract_ldxp_goods_key
from fulfillment.adapters.local_stock import LocalInventoryAdapter
from fulfillment.notify import AlertNotifier
from fulfillment.procurement import ProcurementEngine
from fulfillment.redeem import RedeemService, normalize_key_code
from fulfillment.redeem_app import create_redeem_app
from fulfillment.schema import (
    AlertLevel,
    BalanceResult,
    FulfillmentOrder,
    FulfillmentStatus,
    KeyStatus,
    OrderAttemptStatus,
    ProductSourceBinding,
    PurchaseOutcome,
    PurchaseResult,
    QuoteResult,
    utc_now,
)
from fulfillment.session_keeper import ChannelSessionKeeper, SessionProbeResult
from fulfillment.store import MemoryFulfillmentStore
from gateway.app import create_app as create_gateway_app
from workbench.app import create_workbench_app


class _FakeItemStore:
    """轻量内存商品仓储，实现 ItemStoreProtocol 与工作台读取接口。"""

    def __init__(self, items: Optional[list[Item]] = None) -> None:
        self._items: dict[str, Item] = {it.slug: it for it in (items or [])}

    def ping(self) -> None:
        return None

    def list_items(self, category: Optional[str] = None) -> list[Item]:
        rows = [it for it in self._items.values() if it.enabled]
        if category:
            rows = [it for it in rows if it.category == category]
        return rows

    def list_all_items(self, *, only_managed: bool = False, limit: int = 300) -> list[Item]:
        del only_managed
        return list(self._items.values())[:limit]

    def count_source_buckets(self) -> dict[str, int]:
        return {"manual_total": len(self._items), "manual_enabled": len(self._items), "self_enabled": 0, "raw_enabled": 0}

    def list_categories(self) -> list[str]:
        return sorted({it.category for it in self._items.values() if it.enabled and it.category})

    def list_category_counts(self) -> list[tuple[str, int]]:
        counts: dict[str, int] = {}
        for it in self._items.values():
            if it.enabled and it.category:
                counts[it.category] = counts.get(it.category, 0) + 1
        return sorted(counts.items())

    def query_items(self, *, category=None, q=None, sort="default", page=1, page_size=24) -> CatalogPage:
        del q, sort
        items = self.list_items(category=category)
        return CatalogPage(items=items, total=len(items), page=page, page_size=page_size, total_pages=1)

    def get_by_slug(self, slug: str) -> Optional[Item]:
        it = self._items.get(slug)
        return it if (it is not None and it.enabled) else None

    def get_any_by_slug(self, slug: str) -> Optional[Item]:
        return self._items.get(slug)

    def save_item(self, item: Item) -> None:
        self._items[item.slug] = item

    def delete_item(self, slug: str) -> bool:
        return self._items.pop(slug, None) is not None


class _FakeSupplyStore:
    """仅满足 create_workbench_app 依赖的极简空桩。"""

    def close(self) -> None:
        return None


class _StubAdapter(UpstreamAdapter):
    """可控测试适配器，记录精确调用次数与耗时。"""

    adapter_type = "stub"
    display_name = "Stub"
    supports_auto_buy = True
    requires_upstream_config = False

    def __init__(
        self,
        *,
        quote_result: QuoteResult,
        buy_result: PurchaseResult,
        query_result: Optional[PurchaseResult] = None,
        buy_delay: float = 0.0,
    ) -> None:
        super().__init__("stub", {})
        self._quote_result = quote_result
        self._buy_result = buy_result
        self._query_result = query_result or PurchaseResult(
            outcome=PurchaseOutcome.AMBIGUOUS,
            error_code="STILL_UNKNOWN",
            error_msg="查单仍不明",
        )
        self._buy_delay = buy_delay
        self._lock = threading.Lock()
        self.quote_calls = 0
        self.buy_calls = 0
        self.query_calls = 0

    def quote(self, remote_sku_id: str) -> QuoteResult:
        del remote_sku_id
        with self._lock:
            self.quote_calls += 1
        return self._quote_result

    def buy(self, remote_sku_id: str, request_id: str, buyer_input=None, *, dry_run=False) -> PurchaseResult:
        del remote_sku_id, request_id, buyer_input, dry_run
        if self._buy_delay > 0:
            time.sleep(self._buy_delay)
        with self._lock:
            self.buy_calls += 1
        return self._buy_result

    def query_order(self, *, upstream_order_id: str = "", request_id: str = "") -> PurchaseResult:
        del upstream_order_id, request_id
        with self._lock:
            self.query_calls += 1
        return self._query_result

    def check_balance(self) -> BalanceResult:
        return BalanceResult(ok=True, balance=100.0, currency="CNY")


def _sample_items() -> list[Item]:
    return [
        Item(
            slug="gpt-plus-1m",
            title="ChatGPT Plus 月卡（自动秒发）",
            summary="支持 30 天质保",
            category="AI 订阅",
            price="¥128",
            price_value=128.0,
            currency="CNY",
            route_type="markup",
            fulfill_mode="auto",
            url="https://example.com/buy/gpt",
            enabled=True,
        ),
        Item(
            slug="claude-pro-recharge",
            title="Claude Pro 代充（需预定）",
            summary="下单后填写邮箱，1 小时内人工代充",
            category="AI 订阅",
            price="¥160",
            price_value=160.0,
            currency="CNY",
            route_type="markup",
            fulfill_mode="manual",
            required_inputs=["接收邮箱", "账号备注"],
            url="https://example.com/buy/claude",
            enabled=True,
        ),
    ]


class TestCoreRedeemAndProcurement(unittest.TestCase):
    """覆盖核心密钥状态机、并发锁、优先级切源、自有库存、防双花与宕机自愈。"""

    def test_key_generation_and_normalization(self) -> None:
        store = MemoryFulfillmentStore()
        items = _FakeItemStore(_sample_items())
        engine = ProcurementEngine(store)
        service = RedeemService(store, items, engine)

        # 下架/草稿商品仍允许生成密钥与老密钥正常提货（防止下架误伤已付买家）
        draft_item = Item(
            slug="draft-only-item",
            title="未公开测试草稿品",
            category="AI 订阅",
            price="¥10",
            price_value=10.0,
            currency="CNY",
            fulfill_mode="manual",
            enabled=False,
        )
        items.save_item(draft_item)
        draft_code = service.generate_keys("draft-only-item", 1)["codes"][0]
        draft_res = service.redeem_key(draft_code)
        self.assertTrue(draft_res["ok"])
        self.assertEqual(draft_res["status"], KeyStatus.PENDING_MANUAL.value)

        with self.assertRaises(ValueError):
            service.generate_keys("nonexistent-slug", 3)

        gen = service.generate_keys(
            "gpt-plus-1m",
            5,
            channel="16688",
            batch_id="BATCH_1",
            base_redeem_url="https://get.demo.test",
        )
        self.assertEqual(gen["count"], 5)
        self.assertEqual(len(set(gen["codes"])), 5)
        for code, line in zip(gen["codes"], gen["export_lines"]):
            # 密钥是纯高熵随机串，不包含商品 slug 特征
            self.assertNotIn("gpt", code.lower())
            self.assertEqual(len(code.replace("-", "")), 25)
            self.assertEqual(line, f"https://get.demo.test/get?k={code}")
            self.assertEqual(normalize_key_code(line), code)

    def test_concurrent_redeem_buys_strictly_once_and_idempotent_refresh(self) -> None:
        store = MemoryFulfillmentStore()
        items = _FakeItemStore(_sample_items())
        stub = _StubAdapter(
            quote_result=QuoteResult(available=True, unit_price=50.0, currency="CNY", stock=10),
            buy_result=PurchaseResult(
                outcome=PurchaseOutcome.SUCCESS,
                display_text="CARD-ONLY-ONCE-9999",
                upstream_order_id="UP-001",
                actual_cost=50.0,
                currency="CNY",
            ),
            buy_delay=0.05,
        )
        store.upsert_source_binding(
            ProductSourceBinding(
                product_id="gpt-plus-1m",
                priority=1,
                adapter_type="stub",
                upstream_id="stub1",
                remote_sku_id="sku1",
                max_cost=80.0,
                cost_currency="CNY",
            )
        )
        engine = ProcurementEngine(store, adapter_factory=lambda _b: stub)
        service = RedeemService(store, items, engine)
        code = service.generate_keys("gpt-plus-1m", 1)["codes"][0]

        # 10 个并发线程同时猛点同一个密钥提货 -> 必须严格只采购 1 次！
        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(lambda _: service.redeem_key(code, client_ip="1.2.3.4"), range(10)))

        self.assertEqual(stub.buy_calls, 1)
        delivered = [r for r in results if r.get("status") == KeyStatus.DELIVERED.value]
        self.assertGreaterEqual(len(delivered), 1)
        for r in delivered:
            self.assertEqual(r["delivery_payload"], "CARD-ONLY-ONCE-9999")

        # 后续任意次刷新重复提交 -> 幂等回显，绝不触发第二次采购
        for _ in range(5):
            again = service.redeem_key(code, client_ip="5.6.7.8")
            self.assertTrue(again["ok"])
            self.assertEqual(again["status"], KeyStatus.DELIVERED.value)
            self.assertEqual(again["delivery_payload"], "CARD-ONLY-ONCE-9999")
        self.assertEqual(stub.buy_calls, 1)

    def test_local_stock_first_then_priority_failover_with_cost_and_currency_guards(self) -> None:
        store = MemoryFulfillmentStore()
        items = _FakeItemStore(_sample_items())

        # 导入 2 件自有存货，绑定为 Priority=1
        added = store.add_local_stock("gpt-plus-1m", ["LOCAL-CARD-1", "LOCAL-CARD-2"])
        self.assertEqual(added, 2)
        store.upsert_source_binding(
            ProductSourceBinding(
                binding_id="b1",
                product_id="gpt-plus-1m",
                priority=1,
                adapter_type="local_stock",
                upstream_id="local",
                remote_sku_id="gpt-plus-1m",
                max_cost=0.0,
                cost_currency="CNY",
            )
        )
        # Priority=2：涨价超上限（报价 95 > max_cost 60），应拦截跳过
        overpriced = _StubAdapter(
            quote_result=QuoteResult(available=True, unit_price=95.0, currency="CNY", stock=10),
            buy_result=PurchaseResult(outcome=PurchaseOutcome.SUCCESS, display_text="SHOULD-NOT-BUY-2"),
        )
        store.upsert_source_binding(
            ProductSourceBinding(
                binding_id="b2",
                product_id="gpt-plus-1m",
                priority=2,
                adapter_type="stub_overprice",
                upstream_id="up2",
                remote_sku_id="s2",
                max_cost=60.0,
                cost_currency="CNY",
            )
        )
        # Priority=3：币种不匹配（USD != CNY），应 Fail-Closed 跳过
        wrong_cur = _StubAdapter(
            quote_result=QuoteResult(available=True, unit_price=10.0, currency="USD", stock=10),
            buy_result=PurchaseResult(outcome=PurchaseOutcome.SUCCESS, display_text="SHOULD-NOT-BUY-3"),
        )
        store.upsert_source_binding(
            ProductSourceBinding(
                binding_id="b3",
                product_id="gpt-plus-1m",
                priority=3,
                adapter_type="stub_usd",
                upstream_id="up3",
                remote_sku_id="s3",
                max_cost=60.0,
                cost_currency="CNY",
            )
        )
        # Priority=4：健康备用 API 货源（报价 48 CNY <= 60 CNY）
        backup_api = _StubAdapter(
            quote_result=QuoteResult(available=True, unit_price=48.0, currency="CNY", stock=5),
            buy_result=PurchaseResult(
                outcome=PurchaseOutcome.SUCCESS,
                display_text="API-BACKUP-CARD-3",
                upstream_order_id="API-ORD-3",
                actual_cost=48.0,
                currency="CNY",
            ),
        )
        store.upsert_source_binding(
            ProductSourceBinding(
                binding_id="b4",
                product_id="gpt-plus-1m",
                priority=4,
                adapter_type="stub_ok",
                upstream_id="up4",
                remote_sku_id="s4",
                max_cost=60.0,
                cost_currency="CNY",
            )
        )

        def factory(b: ProductSourceBinding) -> UpstreamAdapter:
            if b.adapter_type == "local_stock":
                return LocalInventoryAdapter("local", {"currency": b.cost_currency}, store=store)
            if b.binding_id == "b2":
                return overpriced
            if b.binding_id == "b3":
                return wrong_cur
            return backup_api

        engine = ProcurementEngine(store, adapter_factory=factory)
        service = RedeemService(store, items, engine)
        codes = service.generate_keys("gpt-plus-1m", 3)["codes"]

        # 第 1、2 把密钥直接从自有库存秒发，完全不触发任何外部源
        r1 = service.redeem_key(codes[0])
        r2 = service.redeem_key(codes[1])
        self.assertEqual(r1["delivery_payload"], "LOCAL-CARD-1")
        self.assertEqual(r2["delivery_payload"], "LOCAL-CARD-2")
        self.assertEqual(store.count_local_stock("gpt-plus-1m"), 0)
        self.assertEqual(overpriced.quote_calls, 0)
        self.assertEqual(backup_api.buy_calls, 0)

        # 第 3 把密钥：自有库存空 -> P2 涨价拦截 -> P3 币种不匹配拦截 -> P4 成功出货！
        r3 = service.redeem_key(codes[2])
        self.assertTrue(r3["ok"])
        self.assertEqual(r3["delivery_payload"], "API-BACKUP-CARD-3")
        self.assertEqual(overpriced.buy_calls, 0)
        self.assertEqual(wrong_cur.buy_calls, 0)
        self.assertEqual(backup_api.buy_calls, 1)

        # 确认审计表精确记录了跳过原因
        orders = store.list_orders(request_id=codes[2])
        statuses = {o.status for o in orders}
        self.assertIn(OrderAttemptStatus.SKIPPED_NO_STOCK, statuses)
        self.assertIn(OrderAttemptStatus.SKIPPED_OVERPRICE, statuses)
        self.assertIn(OrderAttemptStatus.SKIPPED_CURRENCY_MISMATCH, statuses)
        self.assertIn(OrderAttemptStatus.SUCCESS, statuses)

    def test_ambiguous_timeout_stops_failover_and_prevents_double_spend(self) -> None:
        store = MemoryFulfillmentStore()
        items = _FakeItemStore(_sample_items())

        p1 = _StubAdapter(
            quote_result=QuoteResult(available=True, unit_price=40.0, currency="CNY", stock=10),
            buy_result=PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                upstream_order_id="UP-TIMEOUT-1",
                error_code="NETWORK_TIMEOUT",
                error_msg="读取上游超时",
            ),
            query_result=PurchaseResult(
                outcome=PurchaseOutcome.AMBIGUOUS,
                upstream_order_id="UP-TIMEOUT-1",
                error_code="STILL_PROCESSING",
                error_msg="仍处理中",
            ),
        )
        p2 = _StubAdapter(
            quote_result=QuoteResult(available=True, unit_price=42.0, currency="CNY", stock=10),
            buy_result=PurchaseResult(outcome=PurchaseOutcome.SUCCESS, display_text="MUST-NEVER-CALL-P2"),
        )
        store.upsert_source_binding(
            ProductSourceBinding(binding_id="a1", product_id="gpt-plus-1m", priority=1, adapter_type="s1", upstream_id="u1", max_cost=60.0)
        )
        store.upsert_source_binding(
            ProductSourceBinding(binding_id="a2", product_id="gpt-plus-1m", priority=2, adapter_type="s2", upstream_id="u2", max_cost=60.0)
        )

        engine = ProcurementEngine(store, adapter_factory=lambda b: p1 if b.binding_id == "a1" else p2)
        service = RedeemService(store, items, engine)
        code = service.generate_keys("gpt-plus-1m", 1)["codes"][0]

        res = service.redeem_key(code)
        self.assertEqual(res["status"], KeyStatus.LOCKED.value)
        self.assertTrue(res.get("pending_check"))
        # 核心防双花铁律：P1 查单一次后仍不明，绝不触碰 P2！
        self.assertEqual(p1.query_calls, 1)
        self.assertEqual(p2.quote_calls, 0)
        self.assertEqual(p2.buy_calls, 0)
        # 密钥必须保持 LOCKED 且产生 CRITICAL 告警
        self.assertEqual(store.get_key(code).status, KeyStatus.LOCKED)
        alerts = store.list_alerts(unacked_only=True)
        self.assertTrue(any(a.category == "AMBIGUOUS_ORDER" for a in alerts))

    def test_ambiguous_auto_recovered_by_query_order(self) -> None:
        store = MemoryFulfillmentStore()
        items = _FakeItemStore(_sample_items())
        p1 = _StubAdapter(
            quote_result=QuoteResult(available=True, unit_price=40.0, currency="CNY", stock=10),
            buy_result=PurchaseResult(outcome=PurchaseOutcome.AMBIGUOUS, upstream_order_id="UP-REC-1"),
            query_result=PurchaseResult(
                outcome=PurchaseOutcome.SUCCESS,
                display_text="RECOVERED-BY-QUERY-888",
                upstream_order_id="UP-REC-1",
                actual_cost=40.0,
                currency="CNY",
            ),
        )
        store.upsert_source_binding(
            ProductSourceBinding(binding_id="r1", product_id="gpt-plus-1m", priority=1, adapter_type="s1", upstream_id="u1", max_cost=60.0)
        )
        engine = ProcurementEngine(store, adapter_factory=lambda _b: p1)
        service = RedeemService(store, items, engine)
        code = service.generate_keys("gpt-plus-1m", 1)["codes"][0]

        res = service.redeem_key(code)
        self.assertEqual(res["status"], KeyStatus.DELIVERED.value)
        self.assertEqual(res["delivery_payload"], "RECOVERED-BY-QUERY-888")
        self.assertEqual(p1.query_calls, 1)

    def test_crash_recovery_prevents_losing_goods_or_unlocking_paid_key(self) -> None:
        store = MemoryFulfillmentStore()
        items = _FakeItemStore(_sample_items())
        engine = ProcurementEngine(store)
        service = RedeemService(store, items, engine)
        code = service.generate_keys("gpt-plus-1m", 1)["codes"][0]

        # 模拟：密钥已 LOCKED，采购单已落库 SUCCESS，但在更新 redeem_keys 前进程崩了
        store.lock_key_for_redeem(code)
        store.create_order_attempt(
            FulfillmentOrder(
                request_id=code,
                product_id="gpt-plus-1m",
                status=OrderAttemptStatus.SUCCESS,
                display_text="SAVED-BEFORE-CRASH-777",
                upstream_order_id="UP-CRASH-1",
            )
        )

        # 运营误点 reset_stuck_lock 时必须被拦截并自动自愈为 DELIVERED
        ok, msg, healed = service.reset_stuck_lock(code)
        self.assertFalse(ok)
        self.assertIn("拦截解锁", msg)
        self.assertIsNotNone(healed)
        self.assertEqual(healed.status, KeyStatus.DELIVERED)
        self.assertEqual(healed.delivery_payload, "SAVED-BEFORE-CRASH-777")

    def test_void_key_and_manual_preorder_workflow(self) -> None:
        store = MemoryFulfillmentStore()
        items = _FakeItemStore(_sample_items())
        engine = ProcurementEngine(store)
        service = RedeemService(store, items, engine)

        # 1. 未使用作废
        k_void = service.generate_keys("gpt-plus-1m", 1)["codes"][0]
        ok, _, _ = service.void_key(k_void, reason="买家申请退款")
        self.assertTrue(ok)
        redeem_voided = service.redeem_key(k_void)
        self.assertFalse(redeem_voided["ok"])
        self.assertEqual(redeem_voided["code"], "KEY_VOIDED")

        # 2. 预定/人工处理商品：缺必填字段 -> 不加锁；填完 -> PENDING_MANUAL -> 人工交付 -> DELIVERED -> 禁止作废
        k_manual = service.generate_keys("claude-pro-recharge", 1)["codes"][0]
        r_missing = service.redeem_key(k_manual, buyer_input={"接收邮箱": "a@b.com"})
        self.assertFalse(r_missing["ok"])
        self.assertEqual(r_missing["code"], "MISSING_INPUT")
        self.assertEqual(store.get_key(k_manual).status, KeyStatus.UNUSED)

        r_ok = service.redeem_key(k_manual, buyer_input={"接收邮箱": "a@b.com", "账号备注": "个人号"})
        self.assertTrue(r_ok["ok"])
        self.assertEqual(r_ok["status"], KeyStatus.PENDING_MANUAL.value)

        ok_comp, _, comp_key = service.complete_manual_key(k_manual, "已充值完成，有效期至 2027-01-13")
        self.assertTrue(ok_comp)
        self.assertEqual(comp_key.status, KeyStatus.DELIVERED)

        # 已交付密钥严禁作废（防恶意退款）
        ok_void_delivered, msg_delivered, _ = service.void_key(k_manual)
        self.assertFalse(ok_void_delivered)
        self.assertIn("不可作废", msg_delivered)

    def test_all_sources_exhausted_rolls_back_key_to_unused(self) -> None:
        store = MemoryFulfillmentStore()
        items = _FakeItemStore(_sample_items())
        p1 = _StubAdapter(
            quote_result=QuoteResult(available=True, unit_price=40.0, currency="CNY", stock=10),
            buy_result=PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                error_code="INSUFFICIENT_BALANCE",
                error_msg="余额不足",
                low_balance=True,
            ),
        )
        store.upsert_source_binding(
            ProductSourceBinding(product_id="gpt-plus-1m", priority=1, adapter_type="s1", upstream_id="u1", max_cost=60.0)
        )
        engine = ProcurementEngine(store, adapter_factory=lambda _b: p1)
        service = RedeemService(store, items, engine)
        code = service.generate_keys("gpt-plus-1m", 1)["codes"][0]

        res = service.redeem_key(code)
        self.assertFalse(res["ok"])
        self.assertEqual(res["code"], "TEMP_UNAVAILABLE")
        # 确定未扣款时，密钥必须安全回滚为 UNUSED
        self.assertEqual(store.get_key(code).status, KeyStatus.UNUSED)
        categories = {a.category for a in store.list_alerts()}
        self.assertIn("LOW_BALANCE", categories)
        self.assertIn("ALL_SOURCES_EXHAUSTED", categories)


class TestUpstreamAdaptersAndSignatures(unittest.TestCase):
    """验证 4 个外部协议适配器的精确签名、响应解析、超时保护与 Fail-Closed 边界。"""

    def test_dujiao_next_signature_and_flow(self) -> None:
        body = b'{"sku_id":105,"quantity":1,"request_no":"REQ-1"}'
        ts, sig = sign_dujiao_next_request("POST", "/api/v1/upstream/orders?ignored=1", body, "sec_abc", timestamp=1700000000)
        expected_md5 = hashlib.md5(body).hexdigest()
        expected_sig = hmac.new(
            b"sec_abc",
            f"POST\n/api/v1/upstream/orders\n1700000000\n{expected_md5}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        self.assertEqual(ts, "1700000000")
        self.assertEqual(sig, expected_sig)

        def handler(req: httpx.Request) -> httpx.Response:
            path = req.url.path
            if path == "/api/v1/public/products/gpt-plus":
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "id": 10,
                            "title": {"zh-CN": "GPT Plus"},
                            "currency": "CNY",
                            "is_active": True,
                            "skus": [{"id": 105, "title": "月卡", "price": "38.5", "available_stock": 12, "is_active": True}],
                        }
                    },
                )
            if path == "/api/v1/upstream/orders" and req.method == "POST":
                assert req.headers.get("Dujiao-Next-Api-Key") == "ak_1"
                assert req.headers.get("Dujiao-Next-Signature")
                return httpx.Response(
                    200,
                    json={
                        "ok": True,
                        "data": {
                            "trade_no": "DJ20260001",
                            "status": "delivered",
                            "amount": "38.5",
                            "currency": "CNY",
                            "cards": [{"card_no": "acc1", "secret": "pwd1"}],
                        },
                    },
                )
            if path == "/api/v1/upstream/ping":
                return httpx.Response(200, json={"ok": True, "data": {"site_name": "上游A", "balance": "299.5", "currency": "CNY"}})
            return httpx.Response(404, json={"ok": False})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        adapter = DujiaoNextUpstreamAdapter(
            "dj1",
            {"base_url": "https://dj.test", "api_key": "ak_1", "api_secret": "sec_abc"},
            http_client=client,
        )
        q = adapter.quote("gpt-plus:105")
        self.assertTrue(q.available)
        self.assertEqual(q.unit_price, 38.5)
        self.assertEqual(q.currency, "CNY")
        self.assertEqual(q.stock, 12)

        buy_res = adapter.buy("gpt-plus:105", "REQ-1")
        self.assertEqual(buy_res.outcome, PurchaseOutcome.SUCCESS)
        self.assertIn("acc1", buy_res.display_text)
        self.assertIn("pwd1", buy_res.display_text)
        self.assertEqual(buy_res.upstream_order_id, "DJ20260001")

        bal = adapter.check_balance()
        self.assertTrue(bal.ok)
        self.assertEqual(bal.balance, 299.5)
        client.close()

    def test_acg_faka_signature_and_timeout_recovery(self) -> None:
        sig = sign_acg_faka_params({"num": 1, "app_id": "1001", "empty": "", "shared_code": "CODE9", "sign": "old"}, "secret99")
        expected = hashlib.md5(b"app_id=1001&num=1&shared_code=CODE9&key=secret99").hexdigest()
        self.assertEqual(sig, expected)

        state = {"trade_calls": 0}

        def handler(req: httpx.Request) -> httpx.Response:
            path = req.url.path
            if path == "/user/api/index/commodityDetail":
                return httpx.Response(
                    200,
                    json={"code": 200, "data": {"id": 42, "name": "次元测试卡", "shared_price": "19.9", "card_count": 7, "status": 1}},
                )
            if path == "/shared/commodity/trade":
                state["trade_calls"] += 1
                # 验证 app_key 绝不在请求体中明文发送
                assert "secret99" not in req.content.decode("utf-8")
                raise httpx.ReadTimeout("simulated timeout")
            if path == "/shared/commodity/queryByRequest":
                return httpx.Response(
                    200,
                    json={"code": 200, "data": {"trade_no": "ACG-999", "amount": "19.9", "secret": "ACG-CARD-WIN"}},
                )
            return httpx.Response(404)

        client = httpx.Client(transport=httpx.MockTransport(handler))
        adapter = AcgFakaUpstreamAdapter(
            "acg1",
            {"base_url": "https://acg.test", "app_id": "1001", "app_key": "secret99"},
            http_client=client,
        )
        q = adapter.quote("42:CODE9")
        self.assertTrue(q.available)
        self.assertEqual(q.unit_price, 19.9)
        self.assertEqual(q.currency, "CNY")

        # trade 超时后自动调 queryByRequest 找回卡密
        buy_res = adapter.buy("42:CODE9", "REQ-ACG-1")
        self.assertEqual(buy_res.outcome, PurchaseOutcome.SUCCESS)
        self.assertEqual(buy_res.display_text, "ACG-CARD-WIN")
        self.assertEqual(buy_res.upstream_order_id, "ACG-999")
        client.close()

    def test_acg_faka_live_contract_fixes_and_redeem_action_url(self) -> None:
        """回归验证 2026-12-30 实测契约修复（commodityId/stock_raw/children/device=0/18位request_no/tradeNo/connect）与提货动作链接。"""
        from urllib.parse import parse_qs
        from fulfillment.adapters.acg_faka import normalize_acg_request_no

        # 1. 确定性 18 位纯数字 request_no（25 位提货密必映射为 <=19 位且稳定复现）
        req_a = normalize_acg_request_no("A7K9M-2P4XQ-8R3TN-W6V5B-H9C2D", upstream_id="xiaotiaowaai")
        req_b = normalize_acg_request_no("A7K9M-2P4XQ-8R3TN-W6V5B-H9C2D", upstream_id="xiaotiaowaai")
        self.assertEqual(req_a, req_b)
        self.assertTrue(req_a.isdigit() and len(req_a) == 18)

        captured: dict[str, dict[str, list[str]]] = {}

        def handler(req: httpx.Request) -> httpx.Response:
            path = req.url.path
            if path == "/user/api/index/commodityDetail":
                # 必须使用 commodityId 参数而非 id
                self.assertEqual(req.url.params.get("commodityId"), "629")
                return httpx.Response(
                    200,
                    json={
                        "code": 200,
                        "data": {
                            "id": 629,
                            "name": "反重力扫码",
                            "code": "31DFD993A23E8DDB",
                            "price": "14.29",
                            "stock": "非常多",
                            "stock_raw": 152,
                            "stock_state": 4,
                            "status": 1,
                        },
                    },
                )
            body = parse_qs(req.content.decode("utf-8"))
            captured[path] = body
            # 绝不发送明文 app_key
            self.assertNotIn("app_key", body)
            if path == "/shared/commodity/valuation":
                # 返回钻石合伙人真实实价，优先于公开零售价
                return httpx.Response(200, json={"code": 200, "data": {"price": "13.50"}})
            if path == "/shared/authentication/connect":
                return httpx.Response(200, json={"code": 200, "data": {"shopName": "小跳蛙AI", "balance": "88.50"}})
            if path == "/shared/commodity/items":
                return httpx.Response(
                    200,
                    json={
                        "code": 200,
                        "data": [
                            {
                                "id": 13,
                                "name": "谷歌会员",
                                "children": [
                                    {"id": 629, "code": "31DFD993A23E8DDB", "name": "反重力扫码", "price": "14.29", "stock_raw": 152, "status": 1}
                                ],
                            }
                        ],
                    },
                )
            if path == "/shared/commodity/trade":
                # 校验恒定 num=1、必传 device=0、18 位纯数字 request_no、无 reservation_confirm
                self.assertEqual(body.get("num"), ["1"])
                self.assertEqual(body.get("device"), ["0"])
                self.assertEqual(body.get("request_no"), [req_a])
                self.assertNotIn("reservation_confirm", body)
                return httpx.Response(
                    200,
                    json={"code": 200, "data": {"tradeNo": "1232612310001", "amount": "13.50", "secret": "AG-DEMO-8888-9999"}},
                )
            if path == "/shared/commodity/query":
                self.assertEqual(body.get("tradeNo"), ["1232612310001"])
                return httpx.Response(200, json={"code": 200, "data": {"status": 1, "secret": "AG-DEMO-8888-9999"}})
            return httpx.Response(404)

        client = httpx.Client(transport=httpx.MockTransport(handler))
        adapter = AcgFakaUpstreamAdapter(
            "xiaotiaowaai",
            {"base_url": "https://xiaotiaowaai.com", "app_id": "49668", "app_key": "secret_demo"},
            http_client=client,
        )

        # 询价应拿到 stock_raw=152 且 valuation 覆盖真实账号实价 13.50
        q = adapter.quote("629:31DFD993A23E8DDB")
        self.assertTrue(q.available)
        self.assertEqual(q.stock, 152)
        self.assertEqual(q.unit_price, 13.5)

        # 目录回退应正确解包 data[].children[]
        q2 = adapter.quote("31DFD993A23E8DDB")
        self.assertTrue(q2.available)
        self.assertEqual(q2.unit_price, 13.5)

        # check_balance 应走 /shared/authentication/connect 返回真实余额与店名
        bal = adapter.check_balance()
        self.assertTrue(bal.ok)
        self.assertEqual(bal.balance, 88.5)
        self.assertEqual(bal.account_name, "小跳蛙AI")

        # 下单返回驼峰 tradeNo 且 query 传驼峰 tradeNo
        buy = adapter.buy("629:31DFD993A23E8DDB", "A7K9M-2P4XQ-8R3TN-W6V5B-H9C2D")
        self.assertEqual(buy.outcome, PurchaseOutcome.SUCCESS)
        self.assertEqual(buy.upstream_order_id, "1232612310001")
        self.assertEqual(buy.display_text, "AG-DEMO-8888-9999")
        q_ord = adapter.query_order(upstream_order_id="1232612310001")
        self.assertEqual(q_ord.outcome, PurchaseOutcome.SUCCESS)
        client.close()

        # 2. 验证提货页 delivery_note + action_url_template 安全拼接渲染（普通品留空不渲染）
        store = MemoryFulfillmentStore()
        item = Item(
            slug="antigravity-qr",
            title="反重力扫码过验",
            price="¥19.90",
            price_value=19.9,
            currency="CNY",
            url="https://www.16688.com.cn/goods/G19307935",
            delivery_note="请使用美国 IP 获取短链",
            action_url_template="http://127.0.0.1:8895/?card={secret}",
        )
        store.add_local_stock("antigravity-qr", ["AG-TEST-1111-2222"])
        store.upsert_source_binding(
            ProductSourceBinding(product_id="antigravity-qr", priority=1, adapter_type="local_stock", remote_sku_id="antigravity-qr", max_cost=0.0)
        )
        svc = RedeemService(store, _FakeItemStore([item]), ProcurementEngine(store))
        gen = svc.generate_keys("antigravity-qr", 1, channel="16688")
        key_code = gen["codes"][0]
        res = svc.redeem_key(key_code)
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"], "DELIVERED")
        self.assertEqual(res["delivery_note"], "请使用美国 IP 获取短链")
        self.assertEqual(res["action_url"], "http://127.0.0.1:8895/?card=AG-TEST-1111-2222")
        # 再次查询已交付密钥，幂等回显同样携带 delivery_note 与 action_url
        prev = svc.preview_key(key_code)
        self.assertEqual(prev["action_url"], "http://127.0.0.1:8895/?card=AG-TEST-1111-2222")

    def test_16688_and_ldxp_adapters_quote_and_fail_closed_buy(self) -> None:
        self.assertEqual(extract_16688_goods_no("https://www.16688.com.cn/shop/abc/goods/G64112613?ref=1"), "G64112613")
        self.assertEqual(extract_ldxp_goods_key("https://wzyp.cn/goods/2kntfp"), "2kntfp")

        def handler_16688(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/shopApi/goods/detail":
                return httpx.Response(
                    200,
                    json={
                        "code": 1,
                        "data": {
                            "goods_no": "G64112613",
                            "name": "测试 16688 商品",
                            "price": "12.50",
                            "stock_available_quantity": 20,
                            "stock_available_status": 1,
                        },
                    },
                )
            return httpx.Response(404)

        c1 = httpx.Client(transport=httpx.MockTransport(handler_16688))
        ad_16688 = Faka16688UpstreamAdapter("faka1", {}, http_client=c1)
        q1 = ad_16688.quote("G64112613")
        self.assertTrue(q1.available)
        self.assertEqual(q1.unit_price, 12.5)
        self.assertEqual(q1.currency, "CNY")
        b1 = ad_16688.buy("G64112613", "REQ-16688")
        self.assertEqual(b1.outcome, PurchaseOutcome.NOT_CHARGED)
        self.assertEqual(b1.error_code, "AUTO_BUY_UNSUPPORTED")
        c1.close()

        def handler_ldxp(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/shopApi/Shop/goodsInfo":
                return httpx.Response(
                    200,
                    json={"code": 1, "data": {"goods_key": "2kntfp", "name": "测试链动商品", "real_price": "9.90", "status": 1, "stock": 5}},
                )
            if req.url.path == "/shopApi/Order/info":
                return httpx.Response(
                    200,
                    json={"code": 1, "data": {"trade_no": "LD-100", "real_price": "9.90", "cards": ["LD-SECRET-1"]}},
                )
            return httpx.Response(404)

        c2 = httpx.Client(transport=httpx.MockTransport(handler_ldxp))
        ad_ldxp = LdxpUpstreamAdapter("ldxp1", {}, http_client=c2)
        q2 = ad_ldxp.quote("2kntfp")
        self.assertTrue(q2.available)
        self.assertEqual(q2.unit_price, 9.9)
        b2 = ad_ldxp.buy("2kntfp", "REQ-LDXP")
        self.assertEqual(b2.outcome, PurchaseOutcome.NOT_CHARGED)
        self.assertEqual(b2.error_code, "AUTO_BUY_UNSUPPORTED")
        qo = ad_ldxp.query_order(upstream_order_id="LD-100")
        self.assertEqual(qo.outcome, PurchaseOutcome.SUCCESS)
        self.assertEqual(qo.display_text, "LD-SECRET-1")
        c2.close()


class TestHttpEndpointsAndWorkbenchUI(unittest.TestCase):
    """验证独立纯净提货页、前台挂载、IP 限频以及工作台全套履约管理 API。"""

    def test_standalone_redeem_page_purity_and_rate_limit(self) -> None:
        store = MemoryFulfillmentStore()
        items = _FakeItemStore(_sample_items())
        store.add_local_stock("gpt-plus-1m", ["HTTP-LOCAL-CARD-01"])
        store.upsert_source_binding(
            ProductSourceBinding(
                product_id="gpt-plus-1m",
                priority=1,
                adapter_type="local_stock",
                upstream_id="local",
                remote_sku_id="gpt-plus-1m",
                max_cost=0.0,
                cost_currency="CNY",
            )
        )
        service = RedeemService(store, items, ProcurementEngine(store))
        code = service.generate_keys("gpt-plus-1m", 1)["codes"][0]

        app = create_redeem_app(redeem_service=service, rate_limit_per_min=3, support_contact="support@demo.test")
        client = TestClient(app)

        # 1. 纯净提货页不得出现任何商城导航、外链或返回首页链接
        page_resp = client.get(f"/get?k={code}")
        self.assertEqual(page_resp.status_code, 200)
        self.assertIn("noindex", page_resp.headers.get("x-robots-tag", "").lower())
        html_body = page_resp.text
        self.assertIn(code, html_body)
        self.assertIn("support@demo.test", html_body)
        self.assertNotIn('href="/"', html_body)
        self.assertNotIn("/p/", html_body)

        # 2. 预检 + 提货 + 幂等回显（共 3 次刚好命中窗口上限）
        prev = client.get(f"/api/redeem/preview?k={code}").json()
        self.assertTrue(prev["ok"])
        self.assertTrue(prev["can_redeem"])

        redeem_resp = client.post("/api/redeem", json={"key_code": code}).json()
        self.assertEqual(redeem_resp["status"], "DELIVERED")
        self.assertEqual(redeem_resp["delivery_payload"], "HTTP-LOCAL-CARD-01")

        again = client.post("/api/redeem", json={"key_code": code}).json()
        self.assertEqual(again["delivery_payload"], "HTTP-LOCAL-CARD-01")

        # 3. 第 4 次在 1 分钟内必须触发限频 429
        limited = client.post("/api/redeem", json={"key_code": code})
        self.assertEqual(limited.status_code, 429)
        self.assertEqual(limited.json()["code"], "RATE_LIMITED")

    def test_gateway_integration_and_robots_disallow(self) -> None:
        store = MemoryFulfillmentStore()
        items = _FakeItemStore(_sample_items())
        service = RedeemService(store, items, ProcurementEngine(store))
        app = create_gateway_app(store=items, redeem_service=service)
        client = TestClient(app)

        # 前台商品详情页正常展示履约提示与清晰购买按钮，无内部黑话
        r_auto = client.get("/p/gpt-plus-1m")
        self.assertEqual(r_auto.status_code, 200)
        self.assertIn("自动秒发", r_auto.text)
        self.assertIn("立即购买", r_auto.text)

        r_manual = client.get("/p/claude-pro-recharge")
        self.assertEqual(r_manual.status_code, 200)
        self.assertIn("需预定", r_manual.text)

        r_robots = client.get("/robots.txt")
        self.assertIn("Disallow: /get", r_robots.text)
        self.assertIn("Disallow: /manage", r_robots.text)

        r_get = client.get("/get")
        self.assertEqual(r_get.status_code, 200)

    def test_wxpusher_spt_and_manage_direct_table_edit_loop(self) -> None:
        captured_requests: list[dict[str, Any]] = []

        def wx_handler(req: httpx.Request) -> httpx.Response:
            captured_requests.append(json.loads(req.content.decode("utf-8")))
            return httpx.Response(200, json={"code": 1000, "msg": "处理成功"})

        wx_client = httpx.Client(transport=httpx.MockTransport(wx_handler))
        try:
            store = MemoryFulfillmentStore()
            items = _FakeItemStore(_sample_items())
            notifier = AlertNotifier(
                store,
                spt_provider=lambda: "SPT_TEST_12345",
                manage_url_provider=lambda: "https://get.demo.test/manage",
                http_client=wx_client,
            )
            service = RedeemService(store, items, ProcurementEngine(store, notifier=notifier), notifier=notifier)

            # 1. 未配置管理密码时 /manage 必须 Fail-Closed 返回 503
            app_closed = create_redeem_app(redeem_service=service, manage_password="")
            c_closed = TestClient(app_closed)
            self.assertEqual(c_closed.get("/manage").status_code, 503)
            self.assertEqual(c_closed.get("/api/manage/keys").status_code, 503)

            # 2. 配置管理密码后：未登录被拒 401 -> 错密码 401 -> 正确密码登录 -> 直接改表发货 -> 买家 /get 立刻查到
            app = create_redeem_app(redeem_service=service, manage_password="my-secret-pwd")
            client = TestClient(app)

            self.assertEqual(client.get("/api/manage/keys").status_code, 401)
            self.assertEqual(client.post("/api/manage/login", json={"password": "wrong"}).status_code, 401)

            # 买家先提交一笔预定单 -> PENDING_MANUAL
            code = service.generate_keys("claude-pro-recharge", 1)["codes"][0]
            r_buy = client.post(
                "/api/redeem",
                json={"key_code": code, "buyer_input": {"接收邮箱": "buyer@test.com", "账号备注": "月卡"}},
            )
            self.assertEqual(r_buy.json()["status"], "PENDING_MANUAL")

            # 管理员登录 /manage 并测试微信推送
            r_login = client.post("/api/manage/login", json={"password": "my-secret-pwd"})
            self.assertEqual(r_login.status_code, 200)
            r_wx = client.post("/api/manage/test-wechat")
            self.assertEqual(r_wx.status_code, 200)
            self.assertTrue(r_wx.json()["ok"])
            self.assertTrue(any(p.get("spt") == "SPT_TEST_12345" and p.get("url") == "https://get.demo.test/manage" for p in captured_requests))

            # 管理员查待处理列表 -> 直接改表写入卡密并置为 DELIVERED
            r_list = client.get("/api/manage/keys?status=PENDING_MANUAL")
            self.assertEqual(r_list.status_code, 200)
            self.assertEqual(len(r_list.json()["keys"]), 1)
            self.assertEqual(r_list.json()["keys"][0]["key_code"], code)

            r_upd = client.post(
                "/api/manage/keys/update",
                json={
                    "key_code": code,
                    "status": "DELIVERED",
                    "delivery_payload": "MANUAL-CARD-FROM-PHONE-8888",
                    "note": "手机改表发货",
                },
            )
            self.assertEqual(r_upd.status_code, 200)
            self.assertEqual(r_upd.json()["key"]["status"], "DELIVERED")

            # 买家在 /get 刷新查询同一张 redeem_keys 表 -> 立刻拿到卡密！
            r_check = client.get(f"/api/redeem/preview?k={code}").json()
            self.assertEqual(r_check["status"], "DELIVERED")
            self.assertEqual(r_check["delivery_payload"], "MANUAL-CARD-FROM-PHONE-8888")

            # 管理员在 /manage 直接查看商品、新建/上下架商品、绑货源、生成提货密钥、导/删存货、防呆校验
            r_sum = client.get("/api/manage/summary")
            self.assertEqual(r_sum.status_code, 200)
            self.assertEqual(r_sum.json()["key_summary"]["DELIVERED"], 1)

            # 防呆：已交付密钥严禁误降级回 UNUSED 或 VOIDED；只允许修订交付内容并保持 DELIVERED
            r_bad_void = client.post("/api/manage/keys/void", json={"key_code": code})
            self.assertEqual(r_bad_void.status_code, 400)
            r_bad_down = client.post("/api/manage/keys/update", json={"key_code": code, "status": "UNUSED"})
            self.assertEqual(r_bad_down.status_code, 400)
            r_revise = client.post(
                "/api/manage/keys/deliver",
                json={"key_code": code, "delivery_payload": "REVISED-CARD-9999"},
            )
            self.assertEqual(r_revise.status_code, 200)
            self.assertEqual(r_revise.json()["key"]["status"], "DELIVERED")
            self.assertEqual(store.get_key(code).delivery_payload, "REVISED-CARD-9999")

            # 手机端直接新建商品 + 紧急下架 + 绑货源
            r_newp = client.post(
                "/api/manage/products/save",
                json={
                    "slug": "phone-new-sku",
                    "title": "手机端新建商品",
                    "sell_price": 88.0,
                    "currency": "CNY",
                    "url": "https://www.16688.com.cn/goods/G64112613",
                    "fulfill_mode": "manual",
                    "enabled": True,
                },
            )
            self.assertEqual(r_newp.status_code, 200)
            self.assertEqual(r_newp.json()["product"]["slug"], "phone-new-sku")
            r_off = client.post("/api/manage/products/toggle", json={"slug": "phone-new-sku", "enabled": False})
            self.assertEqual(r_off.status_code, 200)
            self.assertFalse(items.get_any_by_slug("phone-new-sku").enabled)

            r_bind = client.post(
                "/api/manage/sources/save",
                json={"product_id": "phone-new-sku", "priority": 1, "adapter_type": "faka_16688", "remote_sku_id": "G64112613", "max_cost": 80.0},
            )
            self.assertEqual(r_bind.status_code, 200)
            bid = r_bind.json()["binding"]["binding_id"]
            # 停用/启用货源绑定
            r_tog_b = client.post("/api/manage/sources/toggle", json={"binding_id": bid, "enabled": False})
            self.assertEqual(r_tog_b.status_code, 200)
            self.assertFalse(r_tog_b.json()["binding"]["enabled"])
            self.assertEqual(client.post("/api/manage/sources/delete", json={"binding_id": bid}).status_code, 200)

            r_prods = client.get("/api/manage/products")
            self.assertEqual(r_prods.status_code, 200)
            self.assertGreaterEqual(len(r_prods.json()["products"]), 3)

            # 删除空闲商品应成功
            r_del_ok = client.post("/api/manage/products/delete", json={"slug": "phone-new-sku"})
            self.assertEqual(r_del_ok.status_code, 200)
            self.assertTrue(r_del_ok.json()["ok"])

            # 显式本机免密开关 VIRTUAL_SHOP_MANAGE_LOCAL_NO_AUTH=1：仅放行无代理头的本机回环，带 X-Forwarded-For 仍必须拒绝
            prev_env = os.environ.get("VIRTUAL_SHOP_MANAGE_LOCAL_NO_AUTH")
            try:
                os.environ["VIRTUAL_SHOP_MANAGE_LOCAL_NO_AUTH"] = "1"
                app_local = create_redeem_app(redeem_service=service, manage_password="my-secret-pwd")
                c_local = TestClient(app_local, client=("127.0.0.1", 50000))
                self.assertEqual(c_local.get("/api/manage/summary").status_code, 200)
                self.assertEqual(
                    c_local.get("/api/manage/summary", headers={"X-Forwarded-For": "1.2.3.4"}).status_code,
                    401,
                )
            finally:
                if prev_env is None:
                    os.environ.pop("VIRTUAL_SHOP_MANAGE_LOCAL_NO_AUTH", None)
                else:
                    os.environ["VIRTUAL_SHOP_MANAGE_LOCAL_NO_AUTH"] = prev_env

            r_mgen = client.post(
                "/api/manage/keys/generate",
                json={"product_id": "gpt-plus-1m", "count": 2, "channel": "16688"},
            )
            self.assertEqual(r_mgen.status_code, 200)
            new_codes = r_mgen.json()["codes"]
            self.assertEqual(len(new_codes), 2)

            r_mstk = client.post(
                "/api/manage/stock/import",
                json={"product_id": "gpt-plus-1m", "lines_text": "PHONE-STK-1\nPHONE-STK-2\nBAD-LINE", "auto_bind_priority1": True},
            )
            self.assertEqual(r_mstk.status_code, 200)
            self.assertEqual(r_mstk.json()["added"], 3)

            # 查看并删除误导入的 BAD-LINE 存货
            stk_rows = client.get("/api/manage/stock?product_id=gpt-plus-1m").json()["items"]
            bad_item = next(x for x in stk_rows if x["content"] == "BAD-LINE")
            self.assertEqual(client.post("/api/manage/stock/delete", json={"item_id": bad_item["item_id"]}).status_code, 200)
            self.assertEqual(store.count_local_stock("gpt-plus-1m"), 2)

            # 告警查看与标已读
            alerts_rows = client.get("/api/manage/alerts").json()["alerts"]
            self.assertGreaterEqual(len(alerts_rows), 1)
            self.assertEqual(client.post("/api/manage/alerts/ack", json={"alert_id": alerts_rows[0]["alert_id"]}).status_code, 200)

            # 用刚在 /manage 生成的密钥直接去 /get 提货 -> 立刻抽出刚导入的库存卡密！
            r_auto = client.post("/api/redeem", json={"key_code": new_codes[0]}).json()
            self.assertEqual(r_auto["status"], "DELIVERED")
            self.assertEqual(r_auto["delivery_payload"], "PHONE-STK-1")
        finally:
            wx_client.close()

    def test_workbench_fulfillment_tabs_and_apis(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.test.json"
            prev_env = os.environ.get("VIRTUAL_SHOP_CONFIG_FILE")
            os.environ["VIRTUAL_SHOP_CONFIG_FILE"] = str(cfg_path)
            invalidate_config_cache()
            try:
                ff_store = MemoryFulfillmentStore()
                item_store = _FakeItemStore(_sample_items())
                app = create_workbench_app(
                    supply_store=_FakeSupplyStore(),
                    item_store=item_store,
                    fulfillment_store=ff_store,
                )
                client = TestClient(app)

                # 1. 保存上游配置到本地 JSON（密钥脱敏且不写入 MongoDB）
                r_up = client.post(
                    "/api/fulfillment/upstreams/save",
                    json={
                        "upstream_id": "dj_test",
                        "fields": {
                            "adapter_type": "dujiao_next",
                            "base_url": "https://dj.example.com",
                            "api_key": "ak_secret_1234",
                            "api_secret": "sk_secret_9876",
                        },
                    },
                )
                self.assertEqual(r_up.status_code, 200)
                self.assertTrue(r_up.json()["ok"])

                # 2. 导入自有库存并自动绑定为 Priority=1
                r_stk = client.post(
                    "/api/fulfillment/stock/import",
                    json={
                        "product_id": "gpt-plus-1m",
                        "lines_text": "WB-CARD-A\nWB-CARD-B\n",
                        "auto_bind_priority1": True,
                    },
                )
                self.assertEqual(r_stk.status_code, 200)
                self.assertEqual(r_stk.json()["added"], 2)
                self.assertTrue(r_stk.json()["auto_bound"])

                # 3. 零扣款模拟试跑（命中 P1 自有库存但不扣减库存）
                r_dr = client.post("/api/fulfillment/dry-run", json={"product_id": "gpt-plus-1m"})
                self.assertEqual(r_dr.status_code, 200)
                self.assertEqual(r_dr.json()["result"]["status"], FulfillmentStatus.SUCCESS.value)
                self.assertEqual(ff_store.count_local_stock("gpt-plus-1m"), 2)

                # 4. 生成密钥 -> 作废其中 1 条
                r_gen = client.post(
                    "/api/fulfillment/keys/generate",
                    json={"product_id": "gpt-plus-1m", "count": 2, "channel": "16688"},
                )
                self.assertEqual(r_gen.status_code, 200)
                codes = r_gen.json()["codes"]
                self.assertEqual(len(codes), 2)

                r_void = client.post("/api/fulfillment/keys/void", json={"key_code": codes[0], "reason": "测试作废"})
                self.assertEqual(r_void.status_code, 200)
                self.assertEqual(r_void.json()["status"], "VOIDED")

                # 5. 所有 4 个工作台履约子页面均正常渲染 200，且不包含上游明文密钥
                for tab_name in ("keys", "sources", "upstreams", "orders"):
                    page = client.get(f"/fulfillment?tab={tab_name}")
                    self.assertEqual(page.status_code, 200)
                    self.assertNotIn("sk_secret_9876", page.text)
            finally:
                if prev_env is None:
                    os.environ.pop("VIRTUAL_SHOP_CONFIG_FILE", None)
                else:
                    os.environ["VIRTUAL_SHOP_CONFIG_FILE"] = prev_env
                invalidate_config_cache()

    def test_low_stock_threshold_and_retail_assist_links(self) -> None:
        store = MemoryFulfillmentStore()
        items = _FakeItemStore(_sample_items())
        store.add_local_stock("gpt-plus-1m", ["STK-A", "STK-B"])
        store.upsert_source_binding(
            ProductSourceBinding(
                product_id="gpt-plus-1m",
                priority=1,
                adapter_type="local_stock",
                upstream_id="local",
                remote_sku_id="gpt-plus-1m",
                max_cost=0.0,
                cost_currency="CNY",
                low_stock_threshold=1,
            )
        )
        # 为人工商品绑定 16688 与链动参考零售链接
        store.upsert_source_binding(
            ProductSourceBinding(
                product_id="claude-pro-recharge",
                priority=1,
                adapter_type="faka_16688",
                remote_sku_id="G64112613",
                max_cost=120.0,
            )
        )
        store.upsert_source_binding(
            ProductSourceBinding(
                product_id="claude-pro-recharge",
                priority=2,
                adapter_type="ldxp",
                remote_sku_id="2kntfp",
                max_cost=120.0,
            )
        )

        service = RedeemService(store, items, ProcurementEngine(store))
        codes = service.generate_keys("gpt-plus-1m", 2)["codes"]

        # 消耗第 1 件 -> 余量 1 <= threshold 1 -> 触发 WARNING
        r1 = service.redeem_key(codes[0])
        self.assertEqual(r1["delivery_payload"], "STK-A")
        low_alerts = [a for a in store.list_alerts() if a.category == "LOCAL_STOCK_LOW"]
        self.assertEqual(len(low_alerts), 1)
        self.assertEqual(low_alerts[0].level, AlertLevel.WARNING)

        # 消耗第 2 件 -> 余量 0 -> 触发 CRITICAL
        r2 = service.redeem_key(codes[1])
        self.assertEqual(r2["delivery_payload"], "STK-B")
        low_alerts = [a for a in store.list_alerts() if a.category == "LOCAL_STOCK_LOW"]
        self.assertEqual(len(low_alerts), 2)
        self.assertTrue(any(a.level == AlertLevel.CRITICAL for a in low_alerts))

        # 预定人工单告警里自动携带 16688 与链动直达采买链接
        km = service.generate_keys("claude-pro-recharge", 1)["codes"][0]
        rm = service.redeem_key(km, buyer_input={"接收邮箱": "u@demo.test", "账号备注": "月卡"})
        self.assertEqual(rm["status"], KeyStatus.PENDING_MANUAL.value)
        manual_alerts = [a for a in store.list_alerts() if a.category == "MANUAL_ORDER_PENDING"]
        self.assertEqual(len(manual_alerts), 1)
        self.assertIn("https://www.16688.com.cn/goods/G64112613", manual_alerts[0].message)
        self.assertIn("https://wzyp.cn/item/2kntfp", manual_alerts[0].message)

    def test_channel_session_keeper_isolation_pause_and_recovery(self) -> None:
        store = MemoryFulfillmentStore()
        notifier = AlertNotifier(store, spt_provider=lambda: "")
        probe_state = {"faka_16688": "ONLINE", "ldxp": "ONLINE"}
        probe_counts = {"faka_16688": 0, "ldxp": 0}

        def fake_probe(plat: str) -> SessionProbeResult:
            probe_counts[plat] += 1
            st = probe_state[plat]
            return SessionProbeResult(platform=plat, status=st, detail=f"sim:{st}")

        keeper = ChannelSessionKeeper(notifier=notifier, probe_fn=fake_probe, interval_seconds=600)

        # 1. 初始都在线
        r1 = keeper.check_all(force=False)
        self.assertEqual(r1["faka_16688"]["status"], "ONLINE")
        self.assertEqual(r1["ldxp"]["status"], "ONLINE")
        self.assertEqual(len(store.list_alerts()), 0)

        # 2. 16688 掉线，ldxp 仍在线 -> 仅 16688 触发 1 次掉线告警并暂停后台探测，ldxp 不受影响
        probe_state["faka_16688"] = "AUTH_EXPIRED"
        r2 = keeper.check_all(force=False)
        self.assertEqual(r2["faka_16688"]["status"], "AUTH_EXPIRED")
        self.assertTrue(r2["faka_16688"]["paused"])
        self.assertFalse(r2["ldxp"]["paused"])
        self.assertEqual(len(store.list_alerts()), 1)
        self.assertEqual(store.list_alerts()[0].category, "CHANNEL_SESSION_EXPIRED")

        # 3. 下一轮自动心跳跳过已暂停的 16688（绝不撞风控也不重复告警），仅探活 ldxp
        count_before = probe_counts["faka_16688"]
        keeper.check_all(force=False)
        self.assertEqual(probe_counts["faka_16688"], count_before)
        self.assertEqual(probe_counts["ldxp"], 3)
        self.assertEqual(len(store.list_alerts()), 1)

        # 4. 人工重新登录后通过工作台 API force 检测 -> 16688 恢复 ONLINE 且解除暂停
        probe_state["faka_16688"] = "ONLINE"
        app = create_workbench_app(
            supply_store=_FakeSupplyStore(),
            item_store=_FakeItemStore(_sample_items()),
            fulfillment_store=store,
            session_keeper=keeper,
        )
        client = TestClient(app)
        resp = client.post("/api/fulfillment/sessions/check", json={"platform": "faka_16688"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["results"]["faka_16688"]["status"], "ONLINE")
        self.assertFalse(resp.json()["results"]["faka_16688"]["paused"])

    def test_media_upload_security_dynamic_upstreams_catalog_and_ops_endpoints(self) -> None:
        """覆盖本地图片安全上传/防XSS、供货商动态配置/清密钥、目录与单品探测、批量测价、顺位重排与模拟推演。"""
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "cfg.json"
            media_dir = Path(tmp) / "media"
            prev_cfg = os.environ.get("VIRTUAL_SHOP_CONFIG_FILE")
            prev_media = os.environ.get("VIRTUAL_SHOP_MEDIA_DIR")
            os.environ["VIRTUAL_SHOP_CONFIG_FILE"] = str(cfg_path)
            os.environ["VIRTUAL_SHOP_MEDIA_DIR"] = str(media_dir)
            invalidate_config_cache()
            try:
                ff_store = MemoryFulfillmentStore()
                item_store = _FakeItemStore(_sample_items())
                ff_store.add_local_stock("gpt-plus-1m", ["TEST-LOCAL-001"])
                b1 = ff_store.upsert_source_binding(
                    ProductSourceBinding(
                        product_id="gpt-plus-1m",
                        priority=1,
                        adapter_type="local_stock",
                        upstream_id="local",
                        remote_sku_id="gpt-plus-1m",
                        max_cost=0.0,
                        cost_currency="CNY",
                    )
                )
                b2 = ff_store.upsert_source_binding(
                    ProductSourceBinding(
                        product_id="gpt-plus-1m",
                        priority=2,
                        adapter_type="local_stock",
                        upstream_id="local",
                        remote_sku_id="gpt-plus-1m",
                        max_cost=10.0,
                        cost_currency="CNY",
                    )
                )

                engine = ProcurementEngine(ff_store)
                service = RedeemService(ff_store, item_store, engine)
                app = create_gateway_app(store=item_store, redeem_service=service)
                # 通过环境变量注入密码，测试鉴权与新管理接口
                prev_pwd = os.environ.get("VIRTUAL_SHOP_MANAGE_PASSWORD")
                prev_noauth = os.environ.get("VIRTUAL_SHOP_MANAGE_LOCAL_NO_AUTH")
                os.environ["VIRTUAL_SHOP_MANAGE_PASSWORD"] = "test-secret-pwd"
                os.environ.pop("VIRTUAL_SHOP_MANAGE_LOCAL_NO_AUTH", None)
                try:
                    client = TestClient(app)
                    headers = {"X-Manage-Password": "test-secret-pwd"}

                    # 1. 图片上传安全：拒绝伪装 SVG / 文本（防存储型 XSS），放行真实 PNG 魔数并可被 /media 正常访问
                    bad_svg = client.post("/api/manage/media/upload", content=b"<svg onload=alert(1)>", headers=headers)
                    self.assertEqual(bad_svg.status_code, 400)
                    valid_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
                    ok_png = client.post("/api/manage/media/upload", content=valid_png, headers=headers)
                    self.assertEqual(ok_png.status_code, 200)
                    media_url = ok_png.json()["url"]
                    self.assertTrue(media_url.startswith("/media/") and media_url.endswith(".png"))

                    fetched = client.get(media_url)
                    self.assertEqual(fetched.status_code, 200)
                    self.assertEqual(fetched.content, valid_png)
                    self.assertEqual(fetched.headers.get("x-content-type-options"), "nosniff")
                    # 路径穿越必须 404
                    self.assertEqual(client.get("/media/../../etc/passwd").status_code, 404)
                    self.assertEqual(client.get("/media/bad.svg").status_code, 404)

                    # 保存商品含 /media/ 封面图，再显式传 cover="" 清空封面图
                    r_save = client.post(
                        "/api/manage/products/save",
                        json={
                            "slug": "gpt-plus-1m",
                            "title": "ChatGPT Plus 月卡（含图）",
                            "sell_price": 128,
                            "currency": "CNY",
                            "url": "https://example.com/buy/gpt",
                            "cover": media_url,
                            "content": f"详情图：\n\n![展示图]({media_url})",
                            "enabled": True,
                        },
                        headers=headers,
                    )
                    self.assertEqual(r_save.status_code, 200)
                    det = client.get("/p/gpt-plus-1m")
                    self.assertEqual(det.status_code, 200)
                    self.assertIn(media_url, det.text)

                    r_clear_cov = client.post(
                        "/api/manage/products/save",
                        json={
                            "slug": "gpt-plus-1m",
                            "title": "ChatGPT Plus 月卡（清图）",
                            "sell_price": 128,
                            "currency": "CNY",
                            "url": "https://example.com/buy/gpt",
                            "cover": "",
                            "enabled": True,
                        },
                        headers=headers,
                    )
                    self.assertEqual(r_clear_cov.status_code, 200)
                    self.assertEqual(item_store.get_any_by_slug("gpt-plus-1m").cover, "")

                    # 2. 动态供货商配置（含 dujiao_next api_key/api_secret 与 clear_secrets）
                    r_up = client.post(
                        "/api/manage/upstreams/save",
                        json={
                            "upstream_id": "dj_shop",
                            "adapter_type": "dujiao_next",
                            "base_url": "https://dj.example.com",
                            "api_key": "ak_123456",
                            "api_secret": "sec_abcdef",
                            "proxy_url": "http://127.0.0.1:7890",
                        },
                        headers=headers,
                    )
                    self.assertEqual(r_up.status_code, 200)
                    ups = client.get("/api/manage/upstreams", headers=headers).json()["upstreams"]
                    dj = next(u for u in ups if u["upstream_id"] == "dj_shop")
                    self.assertTrue(dj["ready_for_auth"])
                    self.assertEqual(dj["secret_fields_masked"]["api_secret"], "****cdef")
                    self.assertEqual(dj["proxy_url"], "http://127.0.0.1:7890")

                    # 清空 api_secret 后缺失字段提示应精确指出 API Secret
                    client.post(
                        "/api/manage/upstreams/save",
                        json={
                            "upstream_id": "dj_shop",
                            "adapter_type": "dujiao_next",
                            "base_url": "https://dj.example.com",
                            "clear_secrets": ["api_secret"],
                        },
                        headers=headers,
                    )
                    r_bal = client.post("/api/manage/upstreams/test-balance", json={"upstream_id": "dj_shop"}, headers=headers)
                    self.assertFalse(r_bal.json()["ok"])
                    self.assertIn("API Secret", r_bal.json()["message"])

                    # 3. 批量测价、顺位重排、零扣款模拟推演与审计流水接口
                    r_q = client.post("/api/manage/products/test-quotes", json={"product_id": "gpt-plus-1m"}, headers=headers)
                    self.assertEqual(r_q.status_code, 200)
                    self.assertEqual(r_q.json()["quotes"][b1.binding_id]["estimated_profit"], 128.0)

                    r_re = client.post(
                        "/api/manage/sources/reorder",
                        json={"product_id": "gpt-plus-1m", "binding_ids": [b2.binding_id, b1.binding_id]},
                        headers=headers,
                    )
                    self.assertEqual(r_re.status_code, 200)
                    reordered = ff_store.list_source_bindings(product_id="gpt-plus-1m")
                    self.assertEqual([b.binding_id for b in reordered], [b2.binding_id, b1.binding_id])

                    r_dry = client.post("/api/manage/products/dry-run", json={"product_id": "gpt-plus-1m"}, headers=headers)
                    self.assertEqual(r_dry.status_code, 200)
                    self.assertTrue(r_dry.json()["ok"])
                    # 推演绝不消耗真实库存
                    self.assertEqual(ff_store.count_local_stock("gpt-plus-1m"), 1)

                    r_ord = client.get("/api/manage/orders", headers=headers)
                    self.assertEqual(r_ord.status_code, 200)
                    self.assertIn("orders", r_ord.json())

                    # 3.5 下游收款渠道平行脚手架（列表、链接校验、安全绑定 URL）
                    r_ch = client.get("/api/manage/channels", headers=headers)
                    self.assertEqual(r_ch.status_code, 200)
                    plats = [c["platform"] for c in r_ch.json()["channels"]]
                    self.assertEqual(plats, ["faka_16688", "ldxp"])

                    r_vext = client.post(
                        "/api/manage/channels/verify-link",
                        json={"url": "https://example.com/buy/gpt", "product_id": "gpt-plus-1m"},
                        headers=headers,
                    )
                    self.assertEqual(r_vext.status_code, 200)
                    self.assertTrue(r_vext.json()["exists"])

                    r_vempty = client.post("/api/manage/channels/verify-link", json={"url": ""}, headers=headers)
                    self.assertFalse(r_vempty.json()["exists"])

                    r_bind_bad = client.post(
                        "/api/manage/channels/bind-url",
                        json={"slug": "gpt-plus-1m", "url": "javascript:alert(1)"},
                        headers=headers,
                    )
                    self.assertEqual(r_bind_bad.status_code, 400)

                    r_bind_ok = client.post(
                        "/api/manage/channels/bind-url",
                        json={"slug": "gpt-plus-1m", "url": "https://www.16688.com.cn/goods/G11111916"},
                        headers=headers,
                    )
                    self.assertEqual(r_bind_ok.status_code, 200)
                    self.assertEqual(item_store.get_any_by_slug("gpt-plus-1m").url, "https://www.16688.com.cn/goods/G11111916")
                    r_ch2 = client.get("/api/manage/channels", headers=headers)
                    c16688 = next(c for c in r_ch2.json()["channels"] if c["platform"] == "faka_16688")
                    self.assertEqual(c16688["linked_count"], 1)

                    # 4. ACG-Faka 公开目录降级与 inspect_sku 契约测试
                    def fake_acg_handler(req: httpx.Request) -> httpx.Response:
                        if req.url.path == "/user/api/index/commodity":
                            return httpx.Response(
                                200,
                                json={
                                    "code": 200,
                                    "data": [
                                        {
                                            "id": 629,
                                            "name": "全自动反重力扫码认证",
                                            "price": "14.29",
                                            "stock": "充足",
                                            "stock_state": 3,
                                            "status": 1,
                                            "delivery_way": 0,
                                            "category": {"name": "反重力"},
                                        }
                                    ],
                                },
                            )
                        if req.url.path == "/user/api/index/commodityDetail":
                            return httpx.Response(
                                200,
                                json={
                                    "code": 200,
                                    "data": {
                                        "id": 629,
                                        "name": "全自动反重力扫码认证",
                                        "price": "14.29",
                                        "stock": "充足",
                                        "stock_raw": 48,
                                        "stock_state": 3,
                                        "code": "31DFD993A23E8DDB",
                                        "status": 1,
                                        "delivery_way": 0,
                                    },
                                },
                            )
                        return httpx.Response(404)

                    mock_cli = httpx.Client(transport=httpx.MockTransport(fake_acg_handler))
                    acg = AcgFakaUpstreamAdapter(
                        upstream_id="xtw",
                        config={"base_url": "https://xtw.test", "currency": "CNY"},
                        http_client=mock_cli,
                    )
                    cat = acg.list_catalog(keyword="反重力")
                    self.assertTrue(cat["ok"])
                    self.assertEqual(cat["source_mode"], "public")
                    self.assertEqual(len(cat["items"]), 1)
                    self.assertTrue(cat["items"][0]["needs_detail"])

                    det_sku = acg.inspect_sku("629")
                    self.assertTrue(det_sku["available"])
                    self.assertEqual(det_sku["stock"], 48)
                    self.assertEqual(det_sku["binding_sku"], "629:31DFD993A23E8DDB")
                    mock_cli.close()
                finally:
                    if prev_pwd is None:
                        os.environ.pop("VIRTUAL_SHOP_MANAGE_PASSWORD", None)
                    else:
                        os.environ["VIRTUAL_SHOP_MANAGE_PASSWORD"] = prev_pwd
                    if prev_noauth is not None:
                        os.environ["VIRTUAL_SHOP_MANAGE_LOCAL_NO_AUTH"] = prev_noauth
            finally:
                if prev_cfg is None:
                    os.environ.pop("VIRTUAL_SHOP_CONFIG_FILE", None)
                else:
                    os.environ["VIRTUAL_SHOP_CONFIG_FILE"] = prev_cfg
                if prev_media is None:
                    os.environ.pop("VIRTUAL_SHOP_MEDIA_DIR", None)
                else:
                    os.environ["VIRTUAL_SHOP_MEDIA_DIR"] = prev_media
                invalidate_config_cache()


if __name__ == "__main__":
    unittest.main()
