# -*- coding: utf-8 -*-
"""多上游接码中心只读诊断与实时跨平台比价 CLI（绝不发起付费买号）。

用法示例：
  python -m tools.sms_hub.cli balances
  python -m tools.sms_hub.cli compare --app google --pool disposable --top 10
  python -m tools.sms_hub.cli matrix
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.sms_hub.config import CANONICAL_APP_CATALOG
from tools.sms_hub.router import MultiUpstreamRouter


def cmd_balances(router: MultiUpstreamRouter) -> int:
    print("=" * 102)
    print("8 家上游账户连通性、实时余额与风控状态（严格只读）")
    print("=" * 102)
    print(f"{'上游':14s} | {'密钥':6s} | {'状态':6s} | {'余额(原币)':14s} | {'折合人民币':10s} | {'低余额告警':8s} | 备注/状态")
    print("-" * 102)
    for b in router.get_all_balances():
        key_s = "已配置" if b.key_configured else "待填入"
        ok_s = "正常" if b.ok else "未就绪"
        raw_s = f"{b.balance_raw:.3f} {b.currency}" if b.ok else "-"
        cny_s = f"¥{b.balance_cny:.2f}" if b.ok else "-"
        low_s = "⚠️ 偏低" if (b.ok and b.low_balance) else ("正常" if b.ok else "-")
        extra = ""
        if b.ok and b.meta:
            parts = [f"{k}={v}" for k, v in b.meta.items() if v is not None and v != ""]
            extra = ", ".join(parts)
        note = extra if b.ok else b.error
        print(f"{b.provider:14s} | {key_s:6s} | {ok_s:6s} | {raw_s:14s} | {cny_s:10s} | {low_s:8s} | {note[:50]}")
    return 0


def cmd_compare(router: MultiUpstreamRouter, app: str, pool: str, top: int, country: str) -> int:
    ranked = router.rank_quotes(app, pool_type=pool, country_filter=country)  # type: ignore[arg-type]
    title = CANONICAL_APP_CATALOG[app]["display_name"]
    print("=" * 114)
    print(f"[{title}] 实时跨上游综合排名 | 池子={pool} | 候选总计={len(ranked)}")
    print("=" * 114)
    print(f"{'#':3s} | {'综合分':6s} | {'上游':12s} | {'国家/地区':22s} | {'通道/档位':16s} | {'标价':7s} | {'实成本':7s} | {'官方率':7s} | {'库存':7s} | 评分依据")
    print("-" * 114)
    for idx, s in enumerate(ranked[:top], 1):
        q = s.quote
        sr_s = f"{q.official_success_rate:.1f}%" if q.official_success_rate is not None else "待自测"
        print(
            f"{idx:3d} | {s.score:6.1f} | {q.provider:12s} | {q.country_name[:22]:22s} | "
            f"{q.operator_or_tier[:16]:16s} | ¥{q.nominal_price_cny:5.2f} | ¥{q.effective_cost_cny:5.2f} | "
            f"{sr_s:7s} | {q.stock:7d} | {s.reason}"
        )
    return 0


def cmd_matrix(router: MultiUpstreamRouter) -> int:
    core_apps = [
        "openai", "google", "google_voice", "claude", "cursor",
        "apple", "microsoft", "tiktok", "instagram", "facebook",
        "meta_muse", "paypal", "ebay", "whatsapp",
    ]
    print("=" * 124)
    print("全业务 × 全 8 家上游实时第一手比价矩阵（严格只读，含单次池 TOP3 + 长效实卡池 TOP2）")
    print("=" * 124)
    for app in core_apps:
        disp = router.rank_quotes(app, pool_type="disposable")
        lt = router.rank_quotes(app, pool_type="long_term")
        # 挑出每个上游的 Top 1 展示全局横评
        seen_p: set[str] = set()
        top_disp = []
        for s in disp:
            if s.quote.provider not in seen_p:
                seen_p.add(s.quote.provider)
                top_disp.append(s)
            if len(top_disp) >= 4:
                break
        disp_str = " | ".join(
            f"{s.quote.provider}:{s.quote.country_code} ¥{s.quote.effective_cost_cny:.2f}"
            + (f"({s.quote.official_success_rate:.0f}%)" if s.quote.official_success_rate is not None else "(待测)")
            for s in top_disp
        ) or "暂无"

        lt_valid = [s for s in lt if "熔断" not in s.reason]
        lt_blocked = [s for s in lt if "熔断" in s.reason]
        lt_parts = [
            f"{s.quote.provider}:{s.quote.operator_or_tier} 标¥{s.quote.nominal_price_cny:.2f}/实¥{s.quote.effective_cost_cny:.2f}"
            + (f"({s.quote.official_success_rate:.0f}%)" if s.quote.official_success_rate is not None else "")
            for s in lt_valid[:2]
        ]
        if not lt_parts and lt_blocked:
            b0 = lt_blocked[0]
            lt_parts.append(f"⚠️熔断:{b0.quote.provider} 标¥{b0.quote.nominal_price_cny:.2f} {b0.reason}")
        lt_str = " | ".join(lt_parts) or "暂无"

        print(f"\n>>> {CANONICAL_APP_CATALOG[app]['display_name']} ({app})")
        print(f"    [单次池] {disp_str}")
        print(f"    [长效池] {lt_str}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="多上游短信接码统一诊断 CLI（只读）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("balances", help="查看全部 8 家上游连通性与余额")
    p_cmp = sub.add_parser("compare", help="实时跨上游比价排行")
    p_cmp.add_argument("--app", required=True, choices=sorted(CANONICAL_APP_CATALOG.keys()))
    p_cmp.add_argument("--pool", default="disposable", choices=["disposable", "long_term"])
    p_cmp.add_argument("--top", type=int, default=12)
    p_cmp.add_argument("--country", default="")
    sub.add_parser("matrix", help="全品类 × 全上游实时横评矩阵")

    args = parser.parse_args()
    router = MultiUpstreamRouter()
    try:
        if args.cmd == "balances":
            return cmd_balances(router)
        if args.cmd == "compare":
            return cmd_compare(router, args.app, args.pool, args.top, args.country)
        if args.cmd == "matrix":
            return cmd_matrix(router)
        return 1
    finally:
        router.close()


if __name__ == "__main__":
    raise SystemExit(main())
