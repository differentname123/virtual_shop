"""统一多上游一次性短信验证码运维命令行入口。

单一职责：查看商品套餐与生效来源、查 7 家上游余额、看双视图实时排名、跑单轮行情观测、批量按前缀发卡、查账与启服务。
示例：
    python -m tools.hero_sms.cli plans
    python -m tools.hero_sms.cli balance
    python -m tools.hero_sms.cli rank --plan google
    python -m tools.hero_sms.cli radar
    python -m tools.hero_sms.cli gen --plan openai --count 10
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

from tools.sms_hub.config import load_hub_config
from tools.sms_hub.router import MultiUpstreamRouter

from .client import HeroSmsClient, HeroSmsError
from .config import DISPOSABLE_PROVIDER_IDS, PROVIDER_DISPLAY_NAMES, REPO_ROOT, AppConfig, load_config
from .market_radar import MarketRadar
from .ranker import RankedRouteEntry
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
    """将「成功率分组 + 组内低价优先」购号顺序整理成站长决策表格（兼容单测与旧调用）。"""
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
    store = SmsStore(cfg.db_path)
    overrides = store.get_plan_overrides()
    print(f"定时行情观测周期: 每 {cfg.rank_refresh_sec // 60} 分钟自动刷新全 7 家上游行情并写入日志")
    print("-" * 108)
    for pid, plan in cfg.plans.items():
        ov = overrides.get(pid)
        allowed = ov.allowed_providers if ov else plan.allowed_providers
        ceiling = ov.max_price_cny if ov else plan.max_price_cny
        source_names = "、".join(PROVIDER_DISPLAY_NAMES.get(p, p) for p in allowed) or "（已全部关闭）"
        region_txt = f"仅限 {plan.country_filter}" if plan.country_filter else "全球优选"
        ov_mark = " [后台已自定义]" if ov else ""
        print(
            f"[{pid:<12}] {plan.name:<24} | 前缀={plan.key_prefix:<4} | 地区={region_txt:<6} "
            f"| 封顶=¥{ceiling:<5.2f} | 换号={plan.default_max_swaps}次{ov_mark}"
        )
        print(f"    允许采购来源: {source_names}")
    return 0


def _cmd_balance(cfg: AppConfig, _: argparse.Namespace) -> int:
    router = MultiUpstreamRouter(load_hub_config(cfg.hub_config_path))
    try:
        bals = [b for b in router.get_all_balances() if b.provider in DISPOSABLE_PROVIDER_IDS]
    finally:
        router.close()
    print(f"{'上游平台':<22} {'密钥':<6} {'状态':<8} {'原币余额':<14} {'折合人民币':<10} 说明")
    print("-" * 86)
    for b in bals:
        pname = PROVIDER_DISPLAY_NAMES.get(b.provider, b.provider)
        key_txt = "已配" if b.key_configured else "未配"
        st_txt = "正常" if b.ok else ("待配" if not b.key_configured else "异常")
        raw_txt = f"{b.balance_raw:.4f} {b.currency}" if b.ok else "-"
        cny_txt = f"¥{b.balance_cny:.2f}" if b.ok else "-"
        extra = ""
        if b.meta and "rating" in b.meta:
            extra = f"账号信用分={b.meta['rating']}"
        elif b.error:
            extra = b.error[:40]
        print(f"{pname:<22} {key_txt:<6} {st_txt:<8} {raw_txt:<14} {cny_txt:<10} {extra}")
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
    store = SmsStore(cfg.db_path)
    router = MultiUpstreamRouter(load_hub_config(cfg.hub_config_path))
    try:
        radar = MarketRadar(router=router, store=store, plans={plan.plan_id: plan}, log_jsonl_path=None)
        snap = radar.refresh_once(persist_log=False)
    finally:
        router.close()
    pview = snap["plans"][0]
    print(f"=== [{plan.plan_id}] {plan.name} | 封顶 ¥{pview['max_price_cny']:.2f} | 前缀 {plan.key_prefix}- ===")
    print("\n【全网理论第 1 名排行（不看余额，帮你决定往哪充钱）】")
    for idx, q in enumerate(pview["theoretical_top"][: args.limit], start=1):
        rt = f"{q['official_rate']:.1f}%" if q["official_rate"] is not None else "无官方率"
        print(f"  #{idx} {q['provider_name']} | {q['country_name']} ({q['dial_code']}) | 价格 ¥{q['price_cny']:.2f} | 胜率 {rt} | 库存 {q['stock']}")
    if not pview["theoretical_top"]:
        print("  （当前封顶价内暂无符合条件报价）")

    print("\n【当前实际会买谁（只看已勾选且当前有余额上游）】")
    for idx, q in enumerate(pview["actionable_top"][: args.limit], start=1):
        rt = f"{q['official_rate']:.1f}%" if q["official_rate"] is not None else "无官方率"
        print(f"  #{idx} {q['provider_name']} | {q['country_name']} ({q['dial_code']}) | 价格 ¥{q['price_cny']:.2f} | 胜率 {rt} | 库存 {q['stock']}")
    if not pview["actionable_top"]:
        print("  （当前允许来源中暂无有余额上游可买）")

    if pview["unrated_cheapest"]:
        print("\n【无官方实时率上游最低价对照（仅供参考）】")
        for q in pview["unrated_cheapest"]:
            print(f"  · {q['provider_name']} | {q['country_name']} ({q['dial_code']}) | 价格 ¥{q['price_cny']:.2f} | 库存 {q['stock']}")
    return 0


def _cmd_radar(cfg: AppConfig, _: argparse.Namespace) -> int:
    store = SmsStore(cfg.db_path)
    router = MultiUpstreamRouter(load_hub_config(cfg.hub_config_path))
    try:
        radar = MarketRadar(
            router=router,
            store=store,
            plans=cfg.plans,
            log_jsonl_path=cfg.radar_log_path,
        )
        snap = radar.refresh_once(persist_log=True)
    finally:
        router.close()
    print(f"已完成一轮 7 上游行情采集并落盘（时间: {snap['last_refreshed_text']}）")
    print(f"观测日志文件: {cfg.radar_log_path}")
    for p in snap["plans"]:
        t0 = p["theoretical_top"][0] if p["theoretical_top"] else None
        a0 = p["actionable_top"][0] if p["actionable_top"] else None
        t_txt = f"{t0['provider_name']} {t0['country_name']} ¥{t0['price_cny']:.2f}" if t0 else "无"
        a_txt = f"{a0['provider_name']} {a0['country_name']} ¥{a0['price_cny']:.2f}" if a0 else "暂无余额"
        print(f"  [{p['key_prefix']:<3}] {p['plan_name']:<22} | 理论第1: {t_txt:<32} | 实际会买: {a_txt}")
    return 0


def _resolve_export_path(raw_out: str, *, plan_id: str, count: int) -> Path:
    if raw_out.strip().lower() == "auto":
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        return (REPO_ROOT / "logs" / "exports" / f"sms_{plan_id}_{ts}_{count}pcs.txt").resolve()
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
    prefix = (args.prefix or plan.key_prefix or cfg.key_prefix).strip().upper()
    store = SmsStore(cfg.db_path)
    codes = store.create_codes(
        plan.plan_id,
        count=args.count,
        prefix=prefix,
        max_swaps=max_swaps,
        note=args.note or "",
    )
    base_url = (args.with_url or "").strip().rstrip("/")
    lines = [f"{code} | {base_url}/?code={code}" if base_url else code for code in codes]

    print(f"# 已生成 {len(codes)} 张卡密 | 服务: {plan.plan_id} ({plan.name}) | 前缀: {prefix}- | 换号上限: {max_swaps}")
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
        f"成功收码成本=¥{summary['received_cost_cny']:.2f} (${summary['received_cost_usd']:.4f}, {summary['received_activations']}单)"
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
        description="多上游一次性短信验证码自助服务运维工具",
    )
    parser.add_argument("--config", default=None, help="自定义 config.local.json 路径")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("plans", help="查看全部商品套餐、卡密前缀与当前生效采购来源")
    sub.add_parser("balance", help="查询全部 7 家一次性上游账户余额")
    sub.add_parser("radar", help="立即跑一轮全 7 上游行情采集并落盘观测日志")

    p_countries = sub.add_parser("countries", help="查询 Hero-SMS 官方国家 ID（无需 API Key）")
    p_countries.add_argument("--query", default="", help="按英文/中文/ID 过滤")
    p_countries.add_argument("--limit", type=int, default=40, help="最多显示条数")

    p_rank = sub.add_parser("rank", help="预览指定商品的双视图实时报价（理论第1名 vs 实际可买）")
    p_rank.add_argument("--plan", default="google", help="服务 ID（默认 google）")
    p_rank.add_argument("--limit", type=int, default=10, help="显示前 N 条")

    p_gen = sub.add_parser("gen", help="按商品专属前缀批量生成发卡卡密")
    p_gen.add_argument("--plan", default="google", help="服务 ID（默认 google，可传 openai/openai_us/claude/cursor 等）")
    p_gen.add_argument("--count", type=int, default=1, help="生成张数")
    p_gen.add_argument("--prefix", default="", help="可选覆盖卡密前缀（默认自动使用该商品专属前缀如 GG/OA/CL）")
    p_gen.add_argument("--max-swaps", type=int, default=None, help="覆盖默认换号次数上限（默认 5 次，0=不限）")
    p_gen.add_argument("--note", default="", help="备注（如发货批次/渠道）")
    p_gen.add_argument("--out", default="", help="导出文件路径；传 auto 自动写入 logs/exports/ 目录")
    p_gen.add_argument("--with-url", default="", help="可选：在每行卡密后附带直达网址")

    p_list = sub.add_parser("list", help="查看卡密与成单成本汇总")
    p_list.add_argument("--status", choices=["unused", "active", "completed", "expired", "voided"], default=None)
    p_list.add_argument("--limit", type=int, default=30)

    p_void = sub.add_parser("void", help="作废指定卡密")
    p_void.add_argument("code", help="要作废的卡密")
    p_void.add_argument("--force", action="store_true", help="强制允许作废 active/completed 卡密")

    p_backup = sub.add_parser("backup", help="使用 SQLite 原生热备导出安全快照并自动清理旧备份")
    p_backup.add_argument("--dir", default="/root/backups/hero_sms", help="备份目录")
    p_backup.add_argument("--keep-days", type=int, default=14, help="保留最近 N 天备份（默认 14 天）")

    p_serve = sub.add_parser("serve", help="启动本地接码网站与私密运营管理控制台")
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
        "radar": _cmd_radar,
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
