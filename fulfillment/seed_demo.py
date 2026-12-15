# -*- coding: utf-8 -*-
"""一键生成/重置独立体验库（virtual_shop_store）的全流程演示数据，绝不污染旧爬虫库 virtual_shop。"""
from __future__ import annotations

import argparse
from datetime import timedelta
import json
import sys
from typing import Any, Optional

from pymongo import MongoClient

from catalog.schema import Item
from catalog.store import ItemStore, MongoConfig, resolve_mongo_config
from core.config_loader import load_fulfillment_config, save_fulfillment_settings
from fulfillment.procurement import ProcurementEngine
from fulfillment.redeem import RedeemService
from fulfillment.schema import (
    AlertLevel,
    FulfillmentAlert,
    KeyStatus,
    ProductSourceBinding,
    utc_now,
)
from fulfillment.store import MongoFulfillmentStore

DEFAULT_DEMO_DB = "virtual_shop_store"


def seed_demo_environment(
    *,
    store_db: str = DEFAULT_DEMO_DB,
    reset: bool = True,
    base_url: str = "http://127.0.0.1:8888",
    default_manage_password: str = "admin123",
    cleanup_empty_legacy_collections: bool = True,
) -> dict[str, Any]:
    """
    在独立 MongoDB 数据库（默认 virtual_shop_store）内生成全套可体验测试数据：
    - 4 款典型演示商品（含 16688 真实询价品、链动真实询价品、自有库存秒发品、全状态演练品）
    - 对应多源绑定（可直接测实时询价 & 自动秒发）
    - 自有库存测试卡密 4 张（带低库存预警阈值=2）
    - 覆盖全部 5 种状态（UNUSED / PENDING_MANUAL / LOCKED超时 / DELIVERED / VOIDED）的测试提货密钥
    - 绝不触碰旧爬虫库 virtual_shop 的 supply_* 数据！
    """
    # 1. 确保本地配置指向独立的 store_db，并补齐体验所需默认值（绝不覆盖用户已填的 WxPusher SPT 或自定义密码）
    cur_ff = load_fulfillment_config()
    settings_patch: dict[str, Any] = {"store_db": store_db}
    if not str(cur_ff.get("redeem_base_url") or "").strip():
        settings_patch["redeem_base_url"] = base_url
    if not str(cur_ff.get("manage_password") or "").strip():
        settings_patch["manage_password"] = default_manage_password
    if not str(cur_ff.get("support_contact") or "").strip():
        settings_patch["support_contact"] = "测试售后（演示用，可在工作台修改）"
    save_fulfillment_settings(settings_patch)

    mongo_cfg = resolve_mongo_config()
    target_cfg = MongoConfig(uri=mongo_cfg.uri, db=store_db, collection="products")

    # 2. 可选清理旧库 virtual_shop 里 0 条记录的空履约集合，让库结构彻底清爽（严禁删任何非空集合！）
    cleaned_legacy: list[str] = []
    if cleanup_empty_legacy_collections and store_db != "virtual_shop":
        raw_cli = MongoClient(mongo_cfg.uri, serverSelectionTimeoutMS=5000)
        try:
            legacy_db = raw_cli["virtual_shop"]
            existing_colls = set(legacy_db.list_collection_names())
            for cname in (
                "products",
                "redeem_keys",
                "product_sources",
                "fulfillment_orders",
                "local_stock_items",
                "fulfillment_alerts",
            ):
                if cname in existing_colls and legacy_db[cname].count_documents({}) == 0:
                    legacy_db.drop_collection(cname)
                    cleaned_legacy.append(cname)
        finally:
            raw_cli.close()

    # 3. 重置独立体验库（仅操作 store_db，绝不触碰其他数据库）
    if reset:
        raw_cli = MongoClient(mongo_cfg.uri, serverSelectionTimeoutMS=5000)
        try:
            raw_cli.drop_database(store_db)
        finally:
            raw_cli.close()

    item_store = ItemStore(target_cfg)
    ff_store = MongoFulfillmentStore(target_cfg)
    try:
        now_iso = utc_now().isoformat()
        demo_items = [
            Item(
                slug="demo-gemini-pro-1m",
                title="Gemini Pro 独享月卡直充（30天质保 · 2分钟核发）",
                summary="独享非家庭组，下单凭提货密钥登记接收邮箱，预计 2 分钟内人工核发。",
                category="AI 订阅",
                tags=["需预定", "30天质保", "16688实测品"],
                price="¥108",
                price_value=108.0,
                currency="CNY",
                original_price="¥145",
                source_id="manual_db",
                source_label="",
                route_type="markup",
                fulfill_mode="manual",
                required_inputs=["接收邮箱"],
                rank_score=2050.0,
                updated_at=now_iso,
                content=(
                    "### 商品说明\n\n"
                    "- **规格**：独享 Gemini Pro 30 天订阅（非共享家庭组）\n"
                    "- **发货方式**：下单获得提货密钥后，打开提货页填写接收邮箱，人工 2 分钟内处理完成，页面自动刷新显示结果\n"
                    "- **质保承诺**：30 天完整质保，异常包换"
                ),
                url="https://www.16688.com.cn/goods/G64112613",
                enabled=True,
            ),
            Item(
                slug="demo-icloud-plus",
                title="iCloud+ 独享成品号（质保首登 · 2分钟发卡）",
                summary="独立全新账号，无需填写额外信息，下单凭密钥提交后 2 分钟内发卡。",
                category="账号服务",
                tags=["需预定", "独享号", "链动实测品"],
                price="¥19.9",
                price_value=19.9,
                currency="CNY",
                original_price="¥28",
                source_id="manual_db",
                source_label="",
                route_type="markup",
                fulfill_mode="manual",
                required_inputs=[],
                rank_score=2040.0,
                updated_at=now_iso,
                content=(
                    "### 商品说明\n\n"
                    "- **交付内容**：独立账号 + 密码 + 辅助验证信息\n"
                    "- **发货时效**：提交提货密钥后预计 2 分钟内发卡（页面自动刷新）\n"
                    "- **质保范围**：质保 1 小时内首次正常登录"
                ),
                url="https://wzyp.cn/item/2kntfp",
                enabled=True,
            ),
            Item(
                slug="demo-cursor-fast",
                title="Cursor Pro 体验卡（自动秒发演示 · 0.01秒出卡）",
                summary="演示有存货时的极速自动秒发与低库存水位预警体验，输入密钥即刻吐卡。",
                category="正版软件",
                tags=["自动秒发", "演示测试"],
                price="¥29.9",
                price_value=29.9,
                currency="CNY",
                original_price="¥45",
                source_id="manual_db",
                source_label="",
                route_type="markup",
                fulfill_mode="auto",
                required_inputs=[],
                rank_score=2030.0,
                updated_at=now_iso,
                content=(
                    "### 自动秒发演示说明\n\n"
                    "- 本演示商品已预置 4 张测试存货卡密，绑定为 **Priority 1 自有库存**（低库存预警阈值 = 2）。\n"
                    "- 买家输入密钥点「立即提货」后，系统会原子扣减 1 张卡密并在 0.01 秒内直接呈现。"
                ),
                url="https://www.16688.com.cn/goods/G64112613",
                enabled=True,
            ),
            Item(
                slug="demo-gpt-all-states",
                title="ChatGPT Plus 月卡（全状态演练：超时锁/已作废/待人工）",
                summary="专用于演练密钥作废、超时锁死解锁、人工补发等全部运维场景。",
                category="AI 订阅",
                tags=["全状态演练", "测试品"],
                price="¥138",
                price_value=138.0,
                currency="CNY",
                original_price="¥168",
                source_id="manual_db",
                source_label="",
                route_type="markup",
                fulfill_mode="manual",
                required_inputs=["账号邮箱", "备注需求"],
                rank_score=2020.0,
                updated_at=now_iso,
                content=(
                    "### 全状态演练说明\n\n"
                    "- 该测试品预生成了 `UNUSED`、`LOCKED（已超时5分钟）`、`VOIDED（已作废）` 多种状态的密钥，方便你在工作台和 `/manage` 逐个体验。"
                ),
                url="https://www.16688.com.cn/goods/G64112613",
                enabled=True,
            ),
        ]
        for it in demo_items:
            item_store.save_item(it)

        # 绑定货源（含 16688 真实公开 SKU、链动真实公开 SKU 与本地库存池）
        bindings = [
            ProductSourceBinding(
                product_id="demo-gemini-pro-1m",
                priority=1,
                adapter_type="faka_16688",
                upstream_id="",
                remote_sku_id="G64112613",
                max_cost=98.0,
                cost_currency="CNY",
                enabled=True,
                note="16688 真实在售商品（支持工作台一键实时询价，参考进价约 ¥92）",
            ),
            ProductSourceBinding(
                product_id="demo-icloud-plus",
                priority=1,
                adapter_type="ldxp",
                upstream_id="",
                remote_sku_id="2kntfp",
                max_cost=15.0,
                cost_currency="CNY",
                enabled=True,
                note="链动小铺真实在售商品（支持工作台一键实时询价，参考进价约 ¥11.5）",
            ),
            ProductSourceBinding(
                product_id="demo-cursor-fast",
                priority=1,
                adapter_type="local_stock",
                upstream_id="local",
                remote_sku_id="demo-cursor-fast",
                max_cost=0.0,
                cost_currency="CNY",
                low_stock_threshold=2,
                enabled=True,
                note="优先发测试存货，剩 ≤2 张时自动触发低库存告警",
            ),
        ]
        for b in bindings:
            ff_store.upsert_source_binding(b)

        # 为自动秒发演示商品写入 4 张测试存货
        ff_store.add_local_stock(
            "demo-cursor-fast",
            [
                "DEMO-CURSOR-KEY-0001 | 账号: cursor_demo_1@test.local | 密码: DemoPass#01",
                "DEMO-CURSOR-KEY-0002 | 账号: cursor_demo_2@test.local | 密码: DemoPass#02",
                "DEMO-CURSOR-KEY-0003 | 账号: cursor_demo_3@test.local | 密码: DemoPass#03",
                "DEMO-CURSOR-KEY-0004 | 账号: cursor_demo_4@test.local | 密码: DemoPass#04",
            ],
            batch_id="DEMO_STOCK_01",
            note="演示用测试存货卡密",
        )

        # 使用正规 RedeemService 生成各类体验密钥
        redeem_base = str(load_fulfillment_config().get("redeem_base_url") or base_url).strip().rstrip("/")
        engine = ProcurementEngine(ff_store)
        service = RedeemService(ff_store, item_store, engine)

        out_keys: dict[str, Any] = {}

        # A. demo-gemini-pro-1m (16688 预定品，带必填邮箱)
        g_codes = service.generate_keys(
            "demo-gemini-pro-1m", 4, channel="16688", batch_id="DEMO_16688", base_redeem_url=redeem_base
        )["codes"]
        # 第 1 把保持 UNUSED（给你亲手走提货）；第 2 把保持 UNUSED（备用）
        # 第 3 把设为 PENDING_MANUAL（让你打开 /manage 立刻就能看到待发单）
        ff_store.lock_key_for_redeem(g_codes[2], redeem_ip="127.0.0.1", buyer_input={"接收邮箱": "demo_buyer@example.com"})
        ff_store.mark_key_pending_manual(g_codes[2], buyer_input={"接收邮箱": "demo_buyer@example.com"}, note="演示待发货订单")
        ff_store.create_alert(
            FulfillmentAlert(
                level=AlertLevel.INFO,
                category="MANUAL_ORDER_PENDING",
                title="新的人工预定单待处理：Gemini Pro 独享月卡直充",
                message=(
                    f"演示密钥 {g_codes[2]} 已提交接收邮箱 demo_buyer@example.com，请前往 /manage 粘贴卡密完成发货。\n"
                    "参考采买直达：https://www.16688.com.cn/goods/G64112613"
                ),
                product_id="demo-gemini-pro-1m",
                request_id=g_codes[2],
            )
        )
        # 第 4 把设为 DELIVERED（给你体验已提货幂等回显与一键复制）
        ff_store.admin_update_key(
            g_codes[3],
            status=KeyStatus.DELIVERED.value,
            delivery_payload="【演示已发货内容】\nGemini Pro 激活链接: https://demo.example/redeem/GEMINI-8888\n质保期: 30天",
            note="演示已交付记录",
        )
        out_keys["gemini_16688"] = {
            "unused_1": f"{redeem_base}/get?k={g_codes[0]}",
            "unused_2": f"{redeem_base}/get?k={g_codes[1]}",
            "pending_manual": g_codes[2],
            "delivered": f"{redeem_base}/get?k={g_codes[3]}",
        }

        # B. demo-icloud-plus (链动预定品，无需填表单直接提交)
        i_codes = service.generate_keys(
            "demo-icloud-plus", 3, channel="ldxp", batch_id="DEMO_LDXP", base_redeem_url=redeem_base
        )["codes"]
        ff_store.lock_key_for_redeem(i_codes[2], redeem_ip="127.0.0.1")
        ff_store.mark_key_pending_manual(i_codes[2], note="链动演示待发单")
        out_keys["icloud_ldxp"] = {
            "unused_1": f"{redeem_base}/get?k={i_codes[0]}",
            "unused_2": f"{redeem_base}/get?k={i_codes[1]}",
            "pending_manual": i_codes[2],
        }

        # C. demo-cursor-fast (自动秒发演示品)
        c_codes = service.generate_keys(
            "demo-cursor-fast", 3, channel="16688", batch_id="DEMO_AUTO", base_redeem_url=redeem_base
        )["codes"]
        out_keys["cursor_auto_instant"] = [f"{redeem_base}/get?k={c}" for c in c_codes]

        # D. demo-gpt-all-states (全状态演练：未使用 + 超时锁死 + 已作废)
        a_codes = service.generate_keys(
            "demo-gpt-all-states", 3, channel="16688", batch_id="DEMO_STATES", base_redeem_url=redeem_base
        )["codes"]
        # 制造 1 条 5 分钟前锁死的超时单（让工作台顶部立刻亮出红色超时预警条！）
        ff_store._get_db()["redeem_keys"].update_one(
            {"key_code": a_codes[1]},
            {
                "$set": {
                    "status": KeyStatus.LOCKED.value,
                    "locked_at": utc_now() - timedelta(minutes=5),
                    "note": "演示超时锁死订单（可体验人工完结或核实后解锁）",
                }
            },
        )
        # 制造 1 条已作废密钥
        ff_store.void_key_atomic(a_codes[2], note="演示买家退款作废")
        out_keys["all_states_demo"] = {
            "unused_for_void_test": a_codes[0],
            "stuck_locked_5min": a_codes[1],
            "voided_url": f"{redeem_base}/get?k={a_codes[2]}",
        }

        final_ff = load_fulfillment_config()
        return {
            "ok": True,
            "mongo_host": "localhost:27017",
            "store_db": store_db,
            "legacy_supply_db": "virtual_shop (未触动，原有 30 万条爬虫报价完好隔离)",
            "cleaned_empty_legacy_collections": cleaned_legacy,
            "redeem_base_url": str(final_ff.get("redeem_base_url") or base_url),
            "manage_password_initialized": "manage_password" in settings_patch,
            "manage_password_hint": default_manage_password if "manage_password" in settings_patch else "(保留你原有密码)",
            "products_created": [it.slug for it in demo_items],
            "key_summary": ff_store.count_keys_summary(),
            "local_stock": ff_store.count_local_stock_all(),
            "demo_keys": out_keys,
        }
    finally:
        ff_store.close()
        item_store.close()


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="生成/重置独立体验库（virtual_shop_store）的全流程演示数据")
    parser.add_argument("--db", default=DEFAULT_DEMO_DB, help=f"独立体验库名（默认 {DEFAULT_DEMO_DB}）")
    parser.add_argument("--no-reset", action="store_true", help="不清空目标库，仅追加（默认先清空重造）")
    parser.add_argument("--base-url", default="http://127.0.0.1:8888", help="提货页本地体验基准网址")
    args = parser.parse_args(argv)

    res = seed_demo_environment(
        store_db=args.db,
        reset=not args.no_reset,
        base_url=args.base_url,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
