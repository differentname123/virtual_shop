"""Hero-SMS 站长运维命令行入口。

单一职责：提供极简命令用于查看当前服务线路、查询余额与实时国家成功率/报价排行、批量发卡、查账与启服务。
示例：
    python -m tools.hero_sms.cli plans
    python -m tools.hero_sms.cli balance
    python -m tools.hero_sms.cli rank --service go
    python -m tools.hero_sms.cli gen --count 10
    python -m tools.hero_sms.cli list
    python -m tools.hero_sms.cli serve
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from typing import Any, Sequence

from .client import CountryInfo, HeroSmsClient, HeroSmsError
from .config import AppConfig, load_config
from .store import SmsStore
from .web_server import run_server


def _build_client(cfg: AppConfig) -> HeroSmsClient:
    return HeroSmsClient(
        api_key=cfg.api_key,
        base_url=cfg.base_url,
        proxy=cfg.proxy,
        timeout_sec=cfg.timeout_sec,
    )


def _fmt_ts(epoch: int) -> str:
    if not epoch:
        return "-"
    return datetime.fromtimestamp(epoch).strftime("%m-%d %H:%M:%S")


def _extract_deliverability_rows(payload: Any, service: str) -> list[dict[str, Any]]:
    """解析 REST v1 /api/v1/stats/deliverability 返回的国家送达率列表（按 OpenAPI 3.2.0 契约）。"""
    if not isinstance(payload, dict):
        return []
    container = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    rows = container.get(service)
    if isinstance(rows, list):
        return [r for r in rows if isinstance(r, dict) and "country" in r]
    return []


def _extract_offer_map(payload: Any, service: str) -> dict[int, dict[str, Any]]:
    """解析 REST v1 /api/v1/activations/offers/sms 返回的国家报价与库存映射。"""
    if not isinstance(payload, dict):
        return {}
    container = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    by_country = container.get(service)
    if not isinstance(by_country, dict):
        return {}
    result: dict[int, dict[str, Any]] = {}
    for cid_str, info in by_country.items():
        if isinstance(info, dict):
            try:
                result[int(cid_str)] = info
            except ValueError:
                continue
    return result


def format_rank_table(
    *,
    service: str,
    deliverability_payload: Any,
    offers_payload: Any,
    countries: list[CountryInfo],
    limit: int = 15,
) -> str:
    """将实时送达率、国家名称与报价库存整理成站长决策表格。"""
    country_map = {c.country_id: c for c in countries}
    rows = _extract_deliverability_rows(deliverability_payload, service)[:limit]
    offer_map = _extract_offer_map(offers_payload, service)

    if not rows:
        return f"暂无服务 {service!r} 的实时送达率数据。"

    lines = [
        f"{'排名':<4} {'国家ID':<6} {'国家名称':<24} {'送达率':<9} {'最低价':<9} {'参考库存':<10} 优选运营商",
        "-" * 92,
    ]
    for rank, row in enumerate(rows, start=1):
        cid = int(row["country"])
        rate = float(row.get("successRate") or 0.0)
        cinfo = country_map.get(cid)
        cname = f"{cinfo.chn} {cinfo.eng}".strip() if cinfo else f"Country #{cid}"

        offer = offer_map.get(cid, {})
        prices = offer.get("prices") if isinstance(offer.get("prices"), dict) else {}
        counts = offer.get("counts") if isinstance(offer.get("counts"), dict) else {}
        min_price = prices.get("min") or prices.get("default")
        total_cnt = counts.get("total")
        price_txt = f"${float(min_price):.4f}" if min_price is not None else "-"
        cnt_txt = str(int(total_cnt)) if total_cnt is not None else "-"

        ops = row.get("operators")
        top_ops: list[str] = []
        if isinstance(ops, list):
            sorted_ops = sorted(
                (o for o in ops if isinstance(o, dict) and o.get("code")),
                key=lambda o: float(o.get("successRate") or 0.0),
                reverse=True,
            )
            for op in sorted_ops[:2]:
                top_ops.append(f"{op['code']}({float(op.get('successRate') or 0.0):.1f}%)")
        op_txt = ", ".join(top_ops) if top_ops else "-"

        lines.append(
            f"{rank:<6} {cid:<8} {cname:<24} {rate:<8.1f}% {price_txt:<9} {cnt_txt:<10} {op_txt}"
        )
    return "\n".join(lines)


def _cmd_plans(cfg: AppConfig, _: argparse.Namespace) -> int:
    for pid, plan in cfg.plans.items():
        print(f"服务 [{pid}] {plan.name} | 上游业务码={plan.service} | 默认换号上限={plan.default_max_swaps}")
        for idx, route in enumerate(plan.routes, start=1):
            op = route.operator or "不限运营商"
            mode = "固定价" if route.fixed_price else "封顶价"
            print(
                f"  #{idx} {route.country_name} (ID={route.country_id}, {route.dial_code}) "
                f"| {mode} ${route.max_price:.4f} | {op}"
            )
    return 0


def _cmd_balance(cfg: AppConfig, _: argparse.Namespace) -> int:
    with _build_client(cfg) as client:
        bal = client.get_balance()
    print(f"Hero-SMS 当前余额: ${bal:.4f} USD")
    return 0


def _cmd_countries(cfg: AppConfig, args: argparse.Namespace) -> int:
    query = (args.query or "").strip().lower()
    with _build_client(cfg) as client:
        countries = client.get_countries()
    matched = [
        c
        for c in countries
        if not query
        or query in c.eng.lower()
        or query in c.chn.lower()
        or query == str(c.country_id)
    ]
    print(f"{'ID':<6} {'ENGLISH':<26} {'中文':<18} {'RETRY'}")
    print("-" * 62)
    for c in matched[: args.limit]:
        print(f"{c.country_id:<6} {c.eng:<26} {c.chn:<18} {'Y' if c.retry else 'N'}")
    print(f"\n共匹配 {len(matched)} 个国家（最多显示 {args.limit} 条）")
    return 0


def _cmd_rank(cfg: AppConfig, args: argparse.Namespace) -> int:
    with _build_client(cfg) as client:
        stats = client.get_deliverability(
            service=args.service,
            interval=args.interval,
            success_count=args.success_count,
            with_operators=True,
        )
        if args.raw:
            print(json.dumps(stats, ensure_ascii=False, indent=2))
            return 0
        rows = _extract_deliverability_rows(stats, args.service)[: args.limit]
        top_ids = [int(r["country"]) for r in rows]
        countries = client.get_countries()
        offers: Any = {}
        if top_ids:
            try:
                offers = client.get_offers(service=args.service, countries=top_ids)
            except HeroSmsError:
                offers = {}
    print(f"=== Hero-SMS 实时优选榜（业务={args.service}，近 {args.interval} 小时） ===")
    print(
        format_rank_table(
            service=args.service,
            deliverability_payload=stats,
            offers_payload=offers,
            countries=countries,
            limit=args.limit,
        )
    )
    return 0


def _cmd_gen(cfg: AppConfig, args: argparse.Namespace) -> int:
    plan = cfg.plans.get(args.plan)
    if plan is None:
        print(f"[错误] 未找到服务 {args.plan!r}，可用服务: {', '.join(cfg.plans.keys())}", file=sys.stderr)
        return 2
    max_swaps = plan.default_max_swaps if args.max_swaps is None else max(0, int(args.max_swaps))
    store = SmsStore(cfg.db_path)
    codes = store.create_codes(
        plan.plan_id,
        count=args.count,
        prefix=cfg.key_prefix,
        max_swaps=max_swaps,
        note=args.note or "",
    )
    route_names = " -> ".join(r.country_name for r in plan.routes)
    print(f"# 已生成 {len(codes)} 张卡密 | 服务: {plan.plan_id} ({plan.name}) | 换号上限: {max_swaps}")
    print(f"# 当前自动优选线路顺序: {route_names}")
    for code in codes:
        print(code)
    return 0


def _cmd_list(cfg: AppConfig, args: argparse.Namespace) -> int:
    store = SmsStore(cfg.db_path)
    summary = store.get_summary()
    print(
        f"总览: unused={summary['unused']} | active={summary['active']} | "
        f"completed={summary['completed']} | voided={summary['voided']} | "
        f"成功收码成本=${summary['received_cost_usd']:.4f} ({summary['received_activations']}单)"
    )
    print("-" * 104)
    print(f"{'CODE':<20} {'PLAN':<14} {'STATUS':<10} {'SWAPS':<7} {'SMS_CODE':<12} {'UPDATED':<15} NOTE")
    for rec in store.list_codes(status=args.status, limit=args.limit):
        swaps = f"{rec.swap_count}/{rec.max_swaps}"
        print(
            f"{rec.code:<20} {rec.plan_id:<14} {rec.status:<10} {swaps:<7} "
            f"{(rec.sms_code or '-'):<12} {_fmt_ts(rec.updated_at):<15} {rec.note}"
        )
    return 0


def _cmd_void(cfg: AppConfig, args: argparse.Namespace) -> int:
    store = SmsStore(cfg.db_path)
    try:
        rec = store.void_code(args.code, force=args.force)
    except (KeyError, ValueError) as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 2
    print(f"已作废卡密: {rec.code} (status={rec.status})")
    return 0


def _cmd_serve(cfg: AppConfig, args: argparse.Namespace) -> int:
    run_server(
        config_path=args.config,
        host=args.host or cfg.host,
        port=args.port or cfg.port,
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.hero_sms.cli",
        description="Hero-SMS 一次性短信验证码服务运维工具",
    )
    parser.add_argument("--config", default=None, help="自定义 config.local.json 路径")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("plans", help="查看当前配置的服务与自动优选线路顺序")
    sub.add_parser("balance", help="查询 Hero-SMS 账户美元余额")

    p_countries = sub.add_parser("countries", help="查询 Hero-SMS 官方国家 ID（无需 API Key）")
    p_countries.add_argument("--query", default="", help="按英文/中文/ID 过滤")
    p_countries.add_argument("--limit", type=int, default=40, help="最多显示条数")

    p_rank = sub.add_parser("rank", help="查看实时送达率 + 最低价 + 库存综合排行表")
    p_rank.add_argument("--service", default="go", help="业务代码，默认 go (Google)")
    p_rank.add_argument("--interval", type=int, default=12, help="统计窗口小时数 (1/6/12/24)")
    p_rank.add_argument("--success-count", default="medium", choices=["low", "medium", "high"])
    p_rank.add_argument("--limit", type=int, default=15, help="显示前 N 名国家")
    p_rank.add_argument("--raw", action="store_true", help="输出原始 JSON")

    p_gen = sub.add_parser("gen", help="批量生成发卡卡密")
    p_gen.add_argument("--plan", default="google", help="服务 ID（默认 google）")
    p_gen.add_argument("--count", type=int, default=1, help="生成张数")
    p_gen.add_argument("--max-swaps", type=int, default=None, help="覆盖默认换号次数上限（0=不限）")
    p_gen.add_argument("--note", default="", help="备注（如发货批次/渠道）")

    p_list = sub.add_parser("list", help="查看卡密与成单成本汇总")
    p_list.add_argument("--status", choices=["unused", "active", "completed", "voided"], default=None)
    p_list.add_argument("--limit", type=int, default=30)

    p_void = sub.add_parser("void", help="作废指定卡密")
    p_void.add_argument("code", help="要作废的卡密")
    p_void.add_argument("--force", action="store_true", help="强制允许作废 active/completed 卡密")

    p_serve = sub.add_parser("serve", help="启动面向买家的独立接码网站")
    p_serve.add_argument("--host", default=None)
    p_serve.add_argument("--port", type=int, default=None)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = load_config(args.config)

    handlers = {
        "plans": _cmd_plans,
        "balance": _cmd_balance,
        "countries": _cmd_countries,
        "rank": _cmd_rank,
        "gen": _cmd_gen,
        "list": _cmd_list,
        "void": _cmd_void,
        "serve": _cmd_serve,
    }
    try:
        return handlers[args.command](cfg, args)
    except HeroSmsError as exc:
        print(f"[Hero-SMS 错误] {exc.code}: {exc.message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
