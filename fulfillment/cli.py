# -*- coding: utf-8 -*-
"""履约与密钥核心 CLI：支持生成/作废密钥、导入自有库存、绑定货源、实时询价测试与试跑。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Optional

from catalog.store import ItemStore
from core.config_loader import load_fulfillment_upstreams
from fulfillment.adapters import create_adapter, list_adapter_metadata
from fulfillment.notify import AlertNotifier
from fulfillment.procurement import ProcurementEngine
from fulfillment.redeem import RedeemService
from fulfillment.schema import ProductSourceBinding
from fulfillment.session_keeper import ChannelSessionKeeper
from fulfillment.store import MongoFulfillmentStore


def _build_services():
    item_store = ItemStore()
    ff_store = MongoFulfillmentStore()
    procurement = ProcurementEngine(ff_store)
    redeem = RedeemService(ff_store, item_store, procurement)
    return item_store, ff_store, procurement, redeem


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="virtual_shop 核心履约与密钥流转命令行工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("adapters", help="列出所有已注册上游适配器及能力说明")

    p_gen = sub.add_parser("gen-keys", help="为指定商品批量生成随机提货密钥（1 对 1 绑定商品 slug）")
    p_gen.add_argument("product_id", help="商品 slug")
    p_gen.add_argument("--count", type=int, default=10, help="生成数量（1~2000）")
    p_gen.add_argument("--channel", default="", help="投放渠道备注（如 16688 / ldxp）")
    p_gen.add_argument("--batch", default="", help="自定义批次号")
    p_gen.add_argument("--base-url", default="", help="提货页基准网址（如 https://get.example.com）")
    p_gen.add_argument("--out", default="", help="导出到指定文本文件路径（一行一条）")

    p_void = sub.add_parser("void-key", help="原子作废未使用的密钥（已交付不可作废）")
    p_void.add_argument("key_code")
    p_void.add_argument("--reason", default="运营作废")

    p_complete = sub.add_parser("complete-key", help="人工回填卡密/结果以完结 PENDING_MANUAL 或 LOCKED 密钥")
    p_complete.add_argument("key_code")
    p_complete.add_argument("payload", help="交付给买家的明文结果")
    p_complete.add_argument("--note", default="人工交付")

    p_unlock = sub.add_parser("reset-lock", help="确认上游未扣款后，将超时卡死的 LOCKED 密钥解锁回 UNUSED")
    p_unlock.add_argument("key_code")
    p_unlock.add_argument("--note", default="运营核实未扣款解锁")

    p_stock = sub.add_parser("import-stock", help="导入自有库存卡密（支持文本文件，每行一条）")
    p_stock.add_argument("product_id", help="商品 slug（或自定义库存桶标识）")
    p_stock.add_argument("--file", required=True, help="卡密文本文件路径（每行 1 件）")
    p_stock.add_argument("--batch", default="", help="库存批次号")

    p_bind = sub.add_parser("bind-source", help="为商品绑定一个优先级上游货源")
    p_bind.add_argument("product_id", help="商品 slug")
    p_bind.add_argument("--priority", type=int, required=True, help="优先级（1 最优先，依次递增）")
    p_bind.add_argument("--adapter", required=True, help="适配器类型（local_stock / dujiao_next / acg_faka / faka_16688 / ldxp）")
    p_bind.add_argument("--upstream-id", default="", help="本地配置中的上游账户 ID（local_stock 可留空）")
    p_bind.add_argument("--remote-sku", default="", help="上游商品 SKU / goods_no / goods_key（local_stock 可留空）")
    p_bind.add_argument("--max-cost", type=float, default=0.0, help="允许采购的最高成本上限")
    p_bind.add_argument("--currency", default="CNY", help="成本币种（CNY / USD 等）")

    p_quote = sub.add_parser("test-quote", help="对单个上游适配器执行只读实时询价")
    p_quote.add_argument("--adapter", required=True)
    p_quote.add_argument("--upstream-id", default="")
    p_quote.add_argument("--remote-sku", required=True)

    p_redeem = sub.add_parser("redeem", help="使用密钥执行一次真实提货或模拟试跑")
    p_redeem.add_argument("key_code")
    p_redeem.add_argument("--dry-run", action="store_true", help="仅走询价与路由试跑，不锁密钥也不真实下单")

    sub.add_parser("check-sessions", help="检测 16688 与链动小铺商户会话在线状态（掉线时写告警）")

    p_keep = sub.add_parser("keepalive", help="前台常驻温和保活 16688 与链动小铺会话（默认每 25 分钟一次，掉线即告警并暂停）")
    p_keep.add_argument("--interval", type=int, default=1500, help="保活检测间隔秒数（300~7200，默认 1500）")

    args = parser.parse_args(argv)

    if args.cmd == "adapters":
        print(json.dumps(list_adapter_metadata(), ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "test-quote":
        ff_store = MongoFulfillmentStore() if args.adapter == "local_stock" else None
        try:
            upstreams = load_fulfillment_upstreams()
            cfg = dict(upstreams.get(args.upstream_id) or {}) if args.upstream_id else {}
            adapter = create_adapter(args.adapter, upstream_id=args.upstream_id, config=cfg, store=ff_store)
            res = adapter.quote(args.remote_sku)
            print(json.dumps(res.model_dump(mode="json"), ensure_ascii=False, indent=2))
            return 0 if res.available else 2
        finally:
            if ff_store is not None:
                ff_store.close()

    item_store, ff_store, procurement, redeem = _build_services()
    try:
        if args.cmd == "gen-keys":
            res = redeem.generate_keys(
                args.product_id,
                args.count,
                channel=args.channel,
                batch_id=args.batch,
                base_redeem_url=args.base_url,
            )
            if args.out:
                Path(args.out).write_text("\n".join(res["export_lines"]) + "\n", encoding="utf-8")
                print(f"已生成 {res['count']} 条密钥（批次 {res['batch_id']}），已写入 {args.out}")
            else:
                for line in res["export_lines"]:
                    print(line)
            return 0

        if args.cmd == "void-key":
            ok, msg, _ = redeem.void_key(args.key_code, reason=args.reason)
            print(msg)
            return 0 if ok else 1

        if args.cmd == "complete-key":
            ok, msg, _ = redeem.complete_manual_key(args.key_code, args.payload, note=args.note)
            print(msg)
            return 0 if ok else 1

        if args.cmd == "reset-lock":
            ok, msg, _ = redeem.reset_stuck_lock(args.key_code, note=args.note)
            print(msg)
            return 0 if ok else 1

        if args.cmd == "import-stock":
            lines = Path(args.file).read_text(encoding="utf-8-sig").splitlines()
            added = ff_store.add_local_stock(args.product_id, lines, batch_id=args.batch)
            total = ff_store.count_local_stock(args.product_id)
            print(f"已为 {args.product_id} 导入 {added} 条自有库存，当前可用余量: {total}")
            return 0

        if args.cmd == "bind-source":
            saved = ff_store.upsert_source_binding(
                ProductSourceBinding(
                    product_id=args.product_id,
                    priority=args.priority,
                    adapter_type=args.adapter,
                    upstream_id=args.upstream_id,
                    remote_sku_id=args.remote_sku,
                    max_cost=args.max_cost,
                    cost_currency=args.currency,
                    enabled=True,
                )
            )
            print(json.dumps(saved.model_dump(mode="json"), ensure_ascii=False, indent=2))
            return 0

        if args.cmd == "redeem":
            if args.dry_run:
                key = ff_store.get_key(args.key_code)
                if key is None:
                    print("密钥不存在")
                    return 1
                res = procurement.fulfill(key.product_id, request_id=key.key_code, dry_run=True)
                print(json.dumps(res.model_dump(mode="json"), ensure_ascii=False, indent=2))
                return 0
            res = redeem.redeem_key(args.key_code, client_ip="cli")
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("ok") else 1

        if args.cmd == "check-sessions":
            keeper = ChannelSessionKeeper(notifier=AlertNotifier(ff_store))
            res = keeper.check_all(force=True)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if all(v.get("status") == "ONLINE" for v in res.values()) else 2

        if args.cmd == "keepalive":
            keeper = ChannelSessionKeeper(notifier=AlertNotifier(ff_store), interval_seconds=args.interval)
            print(f"[keepalive] 已启动 16688/链动温和保活，每 {keeper.interval_seconds} 秒检测一次（Ctrl+C 退出）...")
            keeper.start_background()
            try:
                import time
                while True:
                    time.sleep(1.0)
            except KeyboardInterrupt:
                keeper.stop_background()
                print("\n[keepalive] 已安全退出。")
                return 0
    finally:
        ff_store.close()
        item_store.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
