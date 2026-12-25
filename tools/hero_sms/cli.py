"""Hero-SMS 站长运维命令行入口。

单一职责：提供极简命令用于查询余额/送达率/报价、批量生成或管理卡密、启动独立接码 Web 服务。
示例：
    python -m tools.hero_sms.cli plans
    python -m tools.hero_sms.cli balance
    python -m tools.hero_sms.cli stats --service go
    python -m tools.hero_sms.cli offers --service go --countries 15,117,36
    python -m tools.hero_sms.cli gen --plan google_poland --count 5
    python -m tools.hero_sms.cli list
    python -m tools.hero_sms.cli serve
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from typing import Sequence

from .client import HeroSmsClient, HeroSmsError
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


def _cmd_plans(cfg: AppConfig, _: argparse.Namespace) -> int:
    print(f"{'PLAN_ID':<18} {'SERVICE':<7} {'COUNTRY':<10} {'DIAL':<6} {'OP':<10} {'MAX_USD':<8} {'SWAPS':<5} NAME")
    print("-" * 88)
    for pid, plan in cfg.plans.items():
        op = plan.operator or "any"
        print(
            f"{pid:<18} {plan.service:<7} {plan.country_id:<10} {plan.dial_code:<6} "
            f"{op:<10} ${plan.max_price:<7.4f} {plan.default_max_swaps:<5} {plan.name}"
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


def _cmd_stats(cfg: AppConfig, args: argparse.Namespace) -> int:
    with _build_client(cfg) as client:
        data = client.get_deliverability(
            service=args.service,
            interval=args.interval,
            success_count=args.success_count,
            with_operators=not args.no_operators,
        )
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


def _cmd_offers(cfg: AppConfig, args: argparse.Namespace) -> int:
    countries = [int(x.strip()) for x in args.countries.split(",") if x.strip()] if args.countries else None
    with _build_client(cfg) as client:
        data = client.get_offers(service=args.service, countries=countries)
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


def _cmd_gen(cfg: AppConfig, args: argparse.Namespace) -> int:
    plan = cfg.plans.get(args.plan)
    if plan is None:
        print(f"[错误] 未找到套餐 {args.plan!r}，可用套餐: {', '.join(cfg.plans.keys())}", file=sys.stderr)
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
    print(f"# 已生成 {len(codes)} 张卡密 | 套餐: {plan.plan_id} ({plan.name}) | 换号上限: {max_swaps}")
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
    print(f"{'CODE':<20} {'PLAN':<16} {'STATUS':<10} {'SWAPS':<7} {'SMS_CODE':<12} {'UPDATED':<15} NOTE")
    for rec in store.list_codes(status=args.status, limit=args.limit):
        swaps = f"{rec.swap_count}/{rec.max_swaps}"
        print(
            f"{rec.code:<20} {rec.plan_id:<16} {rec.status:<10} {swaps:<7} "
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

    sub.add_parser("plans", help="查看当前配置的接码套餐")
    sub.add_parser("balance", help="查询 Hero-SMS 账户美元余额")

    p_countries = sub.add_parser("countries", help="查询 Hero-SMS 官方国家 ID（无需 API Key）")
    p_countries.add_argument("--query", default="", help="按英文/中文/ID 过滤")
    p_countries.add_argument("--limit", type=int, default=40, help="最多显示条数")

    p_stats = sub.add_parser("stats", help="查询 REST API v1 实时送达率统计")
    p_stats.add_argument("--service", default="go", help="业务代码，默认 go (Google)")
    p_stats.add_argument("--interval", type=int, default=12, help="统计窗口小时数 (1/6/12/24)")
    p_stats.add_argument("--success-count", default="medium", choices=["low", "medium", "high"])
    p_stats.add_argument("--no-operators", action="store_true", help="不返回运营商明细")

    p_offers = sub.add_parser("offers", help="查询 REST API v1 实时价格档位与库存")
    p_offers.add_argument("--service", default="go", help="业务代码，默认 go")
    p_offers.add_argument("--countries", default="15,117,39,36", help="逗号分隔国家 ID")

    p_gen = sub.add_parser("gen", help="批量生成发卡卡密")
    p_gen.add_argument("--plan", required=True, help="套餐 ID（先用 plans 查看）")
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
        "stats": _cmd_stats,
        "offers": _cmd_offers,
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
