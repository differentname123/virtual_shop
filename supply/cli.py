# -*- coding: utf-8 -*-
"""Layer 1 CLI 入口：python -m supply.cli <list|fetch|enable|disable|report|stats>"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional

from core.logging_utils import configure_console_encoding
from supply.adapters import build_default_registry
from supply.canonicalizer import run_canonicalize_pass
from supply.registry import AdapterRegistry, set_source_enabled
from supply.runner import generate_markdown_report, run_ingestion
from supply.schema import SourceFetchResult
from supply.store import SupplyStore, SupplyStoreError, mask_mongo_uri, resolve_supply_mongo_config

DEFAULT_REPORT_PATH = Path(__file__).resolve().parent / "SOURCE_INGESTION_REPORT.md"


def _parse_csv_list(raw: Optional[str]) -> Optional[list[str]]:
    if not raw:
        return None
    items = [part.strip() for part in raw.split(",") if part.strip()]
    return items or None


def _parse_csv_ints(raw: Optional[str]) -> Optional[list[int]]:
    items = _parse_csv_list(raw)
    if not items:
        return None
    return [int(x) for x in items]


def _cmd_list(args: argparse.Namespace, registry: AdapterRegistry) -> int:
    store = SupplyStore()
    status_map = {}
    try:
        store.ping()
        status_map = {r.source_id: r for r in store.list_source_statuses()}
    except SupplyStoreError:
        status_map = {}
    finally:
        store.close()

    sections = _parse_csv_ints(args.section)
    adapters = registry.select(sections=sections, include_disabled=True, value_tier=args.tier)
    print(f"已注册适配器总数: {len(adapters)}")
    print(f"{'SEC':<3} {'SOURCE_ID':<22} {'TIER':<10} {'ENABLED':<7} {'PROXY':<5} {'STATUS':<18} {'ACTIVE':>6}  {'DISPLAY_NAME'}")
    print("-" * 108)
    for a in adapters:
        m = a.meta
        enabled = registry.is_enabled(a)
        rec = status_map.get(m.source_id)
        st = rec.status.value if rec else "not_run"
        if args.status and st != args.status:
            continue
        cnt = rec.active_db_count if rec else 0
        tier_short = "core" if m.value_tier == "core_high_value" else "excluded"
        print(
            f"{m.section:<3} {m.source_id:<22} {tier_short:<10} {str(enabled):<7} {str(m.requires_proxy):<5} "
            f"{st:<18} {cnt:>6}  {m.display_name}"
        )
    return 0


def _cmd_fetch(args: argparse.Namespace, registry: AdapterRegistry) -> int:
    sources = _parse_csv_list(args.sources)
    sections = _parse_csv_ints(args.section)
    exclude = _parse_csv_list(args.exclude)
    if not args.all and sources is None and sections is None:
        print("请指定 --all、--sources <id1,id2> 或 --section <1,2>。", file=sys.stderr)
        return 2

    store = None if args.dry_run else SupplyStore()

    def _on_progress(idx: int, total: int, res: SourceFetchResult) -> None:
        info = f"{len(res.offers)} offers" if res.offers else (res.blocker_type or res.blocker_detail[:50] or "-")
        print(
            f"[{idx:>3}/{total}] {res.meta.source_id:<22} | {res.status.value:<17} | "
            f"{res.method or '-':<14} | {res.duration_ms:>5}ms | {info}"
        )

    try:
        summary, _ = run_ingestion(
            registry,
            store,
            sources=sources,
            sections=sections,
            exclude=exclude,
            include_disabled=args.include_disabled,
            compliance_zone=args.zone,
            value_tier=args.tier,
            dry_run=args.dry_run,
            workers=args.workers,
            timeout=args.timeout,
            progress_cb=_on_progress,
        )
        print("-" * 90)
        print(
            f"Run {summary.run_id} 完成 | 选中 {summary.total_selected} 源 | "
            f"抓取 {summary.total_fetched_offers} 条 | 入库 {summary.total_upserted_offers} 条 | "
            f"耗时 {summary.duration_ms}ms | 状态统计: {summary.counts_by_status}"
        )
        return 0
    except (SupplyStoreError, ValueError) as exc:
        print(f"[supply] 执行失败: {exc}", file=sys.stderr)
        return 1
    finally:
        if store is not None:
            store.close()


def _cmd_toggle(source_id: str, enabled: bool, registry: AdapterRegistry) -> int:
    if registry.get(source_id) is None:
        print(f"未找到数据源: {source_id}", file=sys.stderr)
        return 1
    path = set_source_enabled(source_id, enabled)
    print(f"已将 {source_id} 设置为 enabled={enabled}，已写入 {path}")
    return 0


def _cmd_stats(args: argparse.Namespace) -> int:
    cfg = resolve_supply_mongo_config()
    store = SupplyStore(config=cfg)
    try:
        store.ping()
        stats = store.get_offer_stats(source_id=args.source)
        statuses = store.list_source_statuses()
        canon_stats = store.get_canonical_stats()
        print(f"MongoDB: {mask_mongo_uri(cfg.uri)} / {cfg.db}")
        print(f"活跃商品数: {stats['total_active']} (总记录含停用: {stats['total_all']}) | 已记录源状态数: {len(statuses)}")
        print(
            f"清洗打标进度: {canon_stats['active_tagged']}/{canon_stats['total_active']} ({canon_stats['coverage_pct']}%) | "
            f"L1组={canon_stats['groups_l1_count']} | L2组={canon_stats['groups_l2_count']}"
        )
        print("按合规域:", stats["by_zone"])
        print("按类目:", stats["by_category"])
        print("\nTop 数据源活跃条目数:")
        for row in stats["by_source"][:30]:
            print(f"  - {row['source_id']:<22}: {row['count']:>5} 条 (含数值价 {row['priced']:>5}, 币种 {row['currencies']})")
        return 0
    except SupplyStoreError as exc:
        print(f"[supply] 查询失败: {exc}", file=sys.stderr)
        return 1
    finally:
        store.close()


def _cmd_classify(args: argparse.Namespace) -> int:
    store = SupplyStore()
    try:
        res = run_canonicalize_pass(
            store,
            trigger="cli",
            batch_size=args.batch_size,
            workers=args.workers,
            max_batches=args.max_batches,
            retag=args.retag,
            preset_model_group=args.model_group,
        )
        print(
            f"清洗打标完成 [{res['run_id']}] 状态={res['status']} | 耗时={res['duration_ms']}ms | "
            f"本轮更新={res['offers_updated']} (规则={res['structured_applied']}, 缓存={res['cache_applied']}, "
            f"AI={res['llm_offers_applied']}) | AI批={res['llm_batches_ok']}/{res['llm_batches_total']} | "
            f"覆盖={res['active_offers_tagged']}/{res['active_offers_total']} ({res['coverage_pct']}%) | "
            f"分组 L1={res['groups_l1_count']} / L2={res['groups_l2_count']}"
        )
        if res.get("error_summary"):
            print(f"提示: {res['error_summary']}")
        return 0 if res["status"] != "error" else 1
    except SupplyStoreError as exc:
        print(f"[supply] 清洗失败: {exc}", file=sys.stderr)
        return 1
    finally:
        store.close()


def _cmd_report(args: argparse.Namespace, registry: AdapterRegistry) -> int:
    store = SupplyStore()
    try:
        try:
            import settings as app_settings  # type: ignore[import-not-found]
            enabled = getattr(app_settings, "ENABLED_SOURCES", None)
        except Exception:
            enabled = None
        out = generate_markdown_report(store, registry, Path(args.output), enabled_sources=enabled)
        print(f"报告已生成: {out}")
        return 0
    except SupplyStoreError as exc:
        print(f"[supply] 生成报告失败: {exc}", file=sys.stderr)
        return 1
    finally:
        store.close()


def main(argv: Optional[list[str]] = None) -> int:
    configure_console_encoding()
    registry = build_default_registry()

    parser = argparse.ArgumentParser(prog="python -m supply.cli", description="Virtual Shop 多源供给适配器 CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="列出所有已注册数据源与最新入库状态")
    p_list.add_argument("--section", help="按分区编号过滤，逗号分隔，如 1,4")
    p_list.add_argument("--status", help="按状态过滤，如 ok, partial, auth_required, challenge_blocked")
    p_list.add_argument("--tier", default="all", choices=["core_high_value", "commodity_excluded", "all"], help="按选品价值分层过滤")

    p_fetch = sub.add_parser("fetch", help="拉取一个或多个数据源并写入 MongoDB")
    p_fetch.add_argument("--all", action="store_true", help="拉取所有已启用数据源")
    p_fetch.add_argument("--sources", help="指定 source_id，逗号分隔")
    p_fetch.add_argument("--section", help="指定分区编号(1-7)，逗号分隔")
    p_fetch.add_argument("--exclude", help="排除 source_id，逗号分隔")
    p_fetch.add_argument("--include-disabled", action="store_true", help="包含默认禁用或手动禁用的源")
    p_fetch.add_argument("--zone", choices=["compliant", "isolated_grey"], help="按合规域过滤")
    p_fetch.add_argument("--tier", default="core_high_value", choices=["core_high_value", "commodity_excluded", "all"], help="选品分层（默认仅拉取 core_high_value）")
    p_fetch.add_argument("--dry-run", action="store_true", help="只抓不写库")
    p_fetch.add_argument("--workers", type=int, default=4, help="并发线程数（默认 4）")
    p_fetch.add_argument("--timeout", type=float, default=15.0, help="单次 HTTP 超时秒数（默认 15）")

    p_en = sub.add_parser("enable", help="在配置中启用指定数据源")
    p_en.add_argument("source_id")

    p_dis = sub.add_parser("disable", help="在配置中禁用指定数据源")
    p_dis.add_argument("source_id")

    p_stats = sub.add_parser("stats", help="查看 MongoDB 供给统计")
    p_stats.add_argument("--source", help="可选指定单个 source_id")

    p_rep = sub.add_parser("report", help="从 MongoDB 生成全量实证报告")
    p_rep.add_argument("--output", default=str(DEFAULT_REPORT_PATH), help="输出 Markdown 路径")

    p_cls = sub.add_parser("classify", help="对存量及未打标商品执行 9 维语义清洗打标与同品分组")
    p_cls.add_argument("--batch-size", type=int, default=30, help="每批送大模型处理的唯一标题数（默认 30）")
    p_cls.add_argument("--workers", type=int, default=2, help="并发批数（默认 2）")
    p_cls.add_argument("--max-batches", type=int, default=0, help="最多执行多少批（0=全部处理，默认 0）")
    p_cls.add_argument("--retag", action="store_true", help="忽略已有标签，全量重打")
    p_cls.add_argument("--model-group", default="low", choices=["low", "medium", "high"], help="选用模型组，不指定具体模型（默认 low）")

    args = parser.parse_args(argv)
    if args.command == "list":
        return _cmd_list(args, registry)
    if args.command == "fetch":
        return _cmd_fetch(args, registry)
    if args.command == "enable":
        return _cmd_toggle(args.source_id, True, registry)
    if args.command == "disable":
        return _cmd_toggle(args.source_id, False, registry)
    if args.command == "stats":
        return _cmd_stats(args)
    if args.command == "report":
        return _cmd_report(args, registry)
    if args.command == "classify":
        return _cmd_classify(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
