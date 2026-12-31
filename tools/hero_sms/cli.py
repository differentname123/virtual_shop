"""Hero-SMS 站长运维命令行入口。

单一职责：查看当前服务、预览「成功率分组 + 组内低价优先」实时购号榜、查余额、发卡、查账与启服务。
示例：
    python -m tools.hero_sms.cli plans
    python -m tools.hero_sms.cli balance
    python -m tools.hero_sms.cli rank
    python -m tools.hero_sms.cli gen --count 10
    python -m tools.hero_sms.cli list
    python -m tools.hero_sms.cli serve
"""

from __future__ import annotations

import argparse
from datetime import datetime
import os
from pathlib import Path
import sys
import time
from typing import Sequence

from .client import HeroSmsClient, HeroSmsError
from .config import REPO_ROOT, AppConfig, load_config
from .ranker import RankedRouteEntry, build_ranked_entries
from .store import SmsStore
from .web_server import run_server


def _build_client(cfg: AppConfig) -> HeroSmsClient:
    return HeroSmsClient(
        api_key=cfg.api_key,
        base_url=cfg.base_url,
        fallback_base_urls=cfg.fallback_base_urls,
        proxy=cfg.proxy,
        timeout_sec=cfg.timeout_sec,
    )


def _fmt_ts(epoch: int) -> str:
    if not epoch:
        return "-"
    return datetime.fromtimestamp(epoch).strftime("%m-%d %H:%M:%S")


def format_rank_table(entries: list[RankedRouteEntry], *, limit: int = 25) -> str:
    """将「成功率分组 + 组内低价优先」购号顺序整理成站长决策表格。"""
    if not entries:
        return "暂无满足当前价格上限与库存条件的可用国家。"

    lines = [
        f"{'顺位':<4} {'成功率组':<9} {'样本量':<6} {'国家ID':<6} {'国家名称':<22} {'12h送达率':<10} {'最低价':<9} {'上限':<8} 参考库存",
        "-" * 96,
    ]
    for item in entries[:limit]:
        price_txt = f"${item.min_price:.4f}" if item.min_price is not None else "-"
        stock_txt = str(item.stock) if item.stock > 0 else "-"
        lines.append(
            f"#{item.rank:<3} {item.tier_label:<9} {item.bucket:<6} {item.route.country_id:<6} "
            f"{item.route.country_name:<22} {item.success_rate:<9.1f}% {price_txt:<9} "
            f"${item.route.max_price:<7.2f} {stock_txt}"
        )
    return "\n".join(lines)


def _cmd_plans(cfg: AppConfig, _: argparse.Namespace) -> int:
    print(f"定时刷新周期: 每 {cfg.rank_refresh_sec // 60} 分钟自动刷新近 12 小时分组优选榜")
    print("-" * 88)
    for pid, plan in cfg.plans.items():
        mode = "开启（90%+ → 80~90% → 70~80%...，组内按最低价排序）" if plan.auto_rank else "关闭（仅按静态列表）"
        ttl_txt = f"{plan.default_ttl_sec // 60}分钟" if plan.default_ttl_sec > 0 else "不限"
        print(
            f"服务 [{pid}] {plan.name} | 上游业务码={plan.service} | 统一封顶价=${plan.max_price:.2f} "
            f"| 自动排名={mode} | 换号上限={plan.default_max_swaps} | 首次领号有效期={ttl_txt}"
        )
        print("  静态兜底/定制线路:")
        for idx, route in enumerate(plan.routes, start=1):
            op = route.operator or "不限运营商"
            print(
                f"    #{idx} {route.country_name} (ID={route.country_id}, {route.dial_code}) "
                f"| 封顶 ${route.max_price:.2f} | {op}"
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
    plan = cfg.plans.get(args.plan)
    if plan is None:
        print(f"[错误] 未找到服务 {args.plan!r}，可用服务: {', '.join(cfg.plans.keys())}", file=sys.stderr)
        return 2
    with _build_client(cfg) as client:
        entries = build_ranked_entries(client, plan)
    print(f"=== [{plan.plan_id}] 当前实际购号顺序（近12h · 10%成功率分组 · 组内最低价优先 · 封顶 ${plan.max_price:.2f}） ===")
    print(format_rank_table(entries, limit=args.limit))
    return 0


def _resolve_export_path(raw_out: str, *, plan_id: str, count: int) -> Path:
    if raw_out.strip().lower() == "auto":
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        return (REPO_ROOT / "logs" / "exports" / f"hero_sms_{plan_id}_{ts}_{count}pcs.txt").resolve()
    p = Path(raw_out)
    if p.is_absolute():
        return p
    return (Path.cwd() / p).resolve()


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
    base_url = (args.with_url or "").strip().rstrip("/")
    lines = [f"{code} | {base_url}/?code={code}" if base_url else code for code in codes]

    print(f"# 已生成 {len(codes)} 张卡密 | 服务: {plan.plan_id} ({plan.name}) | 换号上限: {max_swaps}")
    for line in lines:
        print(line)

    if args.out:
        out_path = _resolve_export_path(args.out, plan_id=plan.plan_id, count=len(codes))
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        if os.name != "nt":
            try:
                os.chmod(out_path, 0o600)
            except OSError:
                pass
        print(f"# 已导出卡密文件: {out_path}")
    return 0


def _cmd_list(cfg: AppConfig, args: argparse.Namespace) -> int:
    store = SmsStore(cfg.db_path)
    summary = store.get_summary()
    print(
        f"总览: unused={summary['unused']} | active={summary['active']} | "
        f"completed={summary['completed']} | expired={summary['expired']} | voided={summary['voided']} | "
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


def _cmd_backup(cfg: AppConfig, args: argparse.Namespace) -> int:
    store = SmsStore(cfg.db_path)
    backup_dir = Path(args.dir).resolve()
    backup_dir.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(backup_dir, 0o700)
        except OSError:
            pass
    stamp = datetime.now().strftime("%Y-%m-%d")
    dest = store.backup_to(backup_dir / f"hero_sms_{stamp}.db")
    if os.name != "nt":
        try:
            os.chmod(dest, 0o600)
        except OSError:
            pass

    removed = 0
    keep_days = max(1, int(args.keep_days))
    cutoff = time.time() - keep_days * 86400
    for old in backup_dir.glob("hero_sms_*.db"):
        if old.resolve() == dest.resolve():
            continue
        try:
            if old.stat().st_mtime < cutoff:
                old.unlink()
                removed += 1
        except OSError:
            continue
    print(f"已热备数据库: {dest} ({dest.stat().st_size} bytes, 清理过期快照 {removed} 份)")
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

    sub.add_parser("plans", help="查看当前服务、价格上限与兜底线路")
    sub.add_parser("balance", help="查询 Hero-SMS 账户美元余额")

    p_countries = sub.add_parser("countries", help="查询 Hero-SMS 官方国家 ID（无需 API Key）")
    p_countries.add_argument("--query", default="", help="按英文/中文/ID 过滤")
    p_countries.add_argument("--limit", type=int, default=40, help="最多显示条数")

    p_rank = sub.add_parser("rank", help="预览近 12 小时分组优选购号顺序（成功率分组 + 组内低价优先）")
    p_rank.add_argument("--plan", default="google", help="服务 ID（默认 google）")
    p_rank.add_argument("--limit", type=int, default=25, help="显示前 N 位国家")

    p_gen = sub.add_parser("gen", help="批量生成发卡卡密（支持直接导出 .txt 文件）")
    p_gen.add_argument("--plan", default="google", help="服务 ID（默认 google）")
    p_gen.add_argument("--count", type=int, default=1, help="生成张数")
    p_gen.add_argument("--max-swaps", type=int, default=None, help="覆盖默认换号次数上限（0=不限）")
    p_gen.add_argument("--note", default="", help="备注（如发货批次/渠道）")
    p_gen.add_argument("--out", default="", help="导出文件路径；传 auto 自动写入 logs/exports/ 目录")
    p_gen.add_argument("--with-url", default="", help="可选：在每行卡密后附带直达网址（如 https://sms.easyeverything.top）")

    p_list = sub.add_parser("list", help="查看卡密与成单成本汇总")
    p_list.add_argument("--status", choices=["unused", "active", "completed", "expired", "voided"], default=None)
    p_list.add_argument("--limit", type=int, default=30)

    p_void = sub.add_parser("void", help="作废指定卡密")
    p_void.add_argument("code", help="要作废的卡密")
    p_void.add_argument("--force", action="store_true", help="强制允许作废 active/completed 卡密")

    p_backup = sub.add_parser("backup", help="使用 SQLite 原生热备导出安全快照并自动清理旧备份")
    p_backup.add_argument("--dir", default="/root/backups/hero_sms", help="备份目录（默认 /root/backups/hero_sms）")
    p_backup.add_argument("--keep-days", type=int, default=14, help="保留最近 N 天备份（默认 14 天）")

    p_serve = sub.add_parser("serve", help="启动面向买家的独立接码网站（含每小时自动刷新排名）")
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
        "backup": _cmd_backup,
        "serve": _cmd_serve,
    }
    try:
        return handlers[args.command](cfg, args)
    except HeroSmsError as exc:
        print(f"[Hero-SMS 错误] {exc.code}: {exc.message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
