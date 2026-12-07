# -*- coding: utf-8 -*-
"""双平台（16688 / 链动小铺）货架运维统一 CLI 与隔离实盘全量测试套组。"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time
from pathlib import Path
from typing import Any, Sequence

from core.logging_utils import configure_console_encoding

from channels import (
    ChannelApiError,
    ChannelAuthError,
    ChannelGoodsSpec,
    ChannelNotFoundError,
    ChannelValidationError,
    SUPPORTED_CHANNEL_PLATFORMS,
    create_channel_client,
    generate_redeem_codes,
    normalize_channel_platform,
)


def _dump_json(obj: Any) -> str:
    def _default(o: Any) -> Any:
        if dataclasses.is_dataclass(o):
            return dataclasses.asdict(o)
        return str(o)

    return json.dumps(obj, ensure_ascii=False, indent=2, default=_default)


def _iter_platforms(platform_arg: str) -> list[str]:
    if str(platform_arg or "").strip().lower() == "all":
        return list(SUPPORTED_CHANNEL_PLATFORMS)
    return [normalize_channel_platform(platform_arg)]


def run_live_selftest_for_platform(platform: str) -> dict[str, Any]:
    """
    对单个平台执行端到端隔离实盘全量测试（含异常校验、零残留清理）：
    - 测试商品标题带 `[AUTOTEST-DELETE]`，售价强制 999.99 / 888.88 防止误拍；
    - 全程不触碰既有线上商品；
    - `finally` 内强制下架 + 清未售卡密 + 删除测试商品，并复查列表快照零残留。
    """
    plat = normalize_channel_platform(platform)
    steps: dict[str, Any] = {"platform": plat, "checks": []}

    def _record(name: str, ok: bool, detail: Any = "") -> None:
        steps["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            raise AssertionError(f"[{plat}] 自检步骤 {name} 失败: {detail}")

    with create_channel_client(plat, auto_refresh_auth=False) as client:
        # 1. 前置快照 & 认证检测
        health = client.verify_auth()
        _record("verify_auth", health.ok and health.auth_valid, health.detail)

        if plat == "faka_16688":
            oa = client.probe_openapi_status()  # type: ignore[attr-defined]
            _record("probe_openapi", True, oa)

        # 错凭证 Fail-Closed 校验（绝不触发无头刷新，绝不泄露明文）
        bad_kw = (
            {"token": "invalid-token-000", "cookie": "", "device_key": "", "visitor_key": ""}
            if plat == "faka_16688"
            else {"token": "invalid-token-000", "cookie": ""}
        )
        with create_channel_client(plat, auto_refresh_auth=False, **bad_kw) as bad_cli:
            auth_err_caught = False
            try:
                bad_cli.verify_auth()
            except ChannelAuthError:
                auth_err_caught = True
            _record("invalid_token_raises_auth_error", auth_err_caught, "ChannelAuthError verified")

        # 2. 既有商品快照（零污染基线）
        before_total, before_list = client.list_goods(page=1, page_size=100, self_only=True)
        before_ids = [g.goods_id for g in before_list]
        _record("snapshot_before", True, {"total": before_total, "count": len(before_ids)})

        # 3. 异常入参 Fail-Closed 校验 & 不存在商品查询
        val_err_caught = False
        try:
            ChannelGoodsSpec(name="", price=0.01).validate(plat)
        except ChannelValidationError:
            val_err_caught = True
        _record("validation_fail_closed", val_err_caught)

        nf_err_caught = False
        bad_gid = "G_NOT_EXIST_99999999" if plat == "faka_16688" else "999999999"
        try:
            client.get_goods(bad_gid)
        except (ChannelNotFoundError, ChannelApiError) as exc:
            nf_err_caught = not isinstance(exc, ChannelAuthError)
            _record("nonexistent_goods_error_domain", nf_err_caught, f"{type(exc).__name__}: {exc}")
        if not nf_err_caught:
            _record("nonexistent_goods_error_domain", False, "未按预期抛出 NotFound/ApiError")

        # 4. 读取店内分类
        cats = client.list_categories()
        _record("list_categories", len(cats) > 0, {"count": len(cats), "first": cats[0].name if cats else ""})
        first_cat_id = cats[0].category_id if cats else ""

        created_goods_id = ""
        try:
            # 5. 创建隔离测试商品（默认 status=0 下架，价格 999.99）
            tag = f"[AUTOTEST-DELETE-{int(time.time())}]"
            spec_create = ChannelGoodsSpec(
                name=f"{tag} 自动化闭环测试商品",
                price=999.99,
                cost_price=10.0,
                description="<p>自动化接口联调测试商品，测试完成后立即删除。</p>",
                instruction="仅测试用自动提货说明",
                category_id=first_cat_id,
                auto_cover_text="测试商品" if plat == "faka_16688" else "",
                status=0,
                limit_quantity=1,
                warning_stock=3,
            )
            created = client.create_goods(spec_create)
            created_goods_id = created.goods_id
            _record(
                "create_goods_default_off_shelf",
                bool(created_goods_id) and created.status == 0 and abs(created.price - 999.99) < 0.01,
                {"goods_id": created_goods_id, "status": created.status, "price": created.price, "image": bool(created.image)},
            )

            # 6. 更新/改价（999.99 -> 888.88）并读回校验
            spec_update = ChannelGoodsSpec(
                name=f"{tag} 自动化闭环测试商品-已改价",
                price=888.88,
                cost_price=12.0,
                description="<p>已改价验证</p>",
                instruction="已更新使用说明",
                category_id=created.category_id or first_cat_id,
                image=created.image,
                status=0,
                limit_quantity=1,
                warning_stock=3,
            )
            updated = client.update_goods(created_goods_id, spec_update)
            _record(
                "update_goods_price",
                abs(updated.price - 888.88) < 0.01 and "已改价" in updated.name,
                {"price": updated.price, "name": updated.name},
            )

            # 6b. 代理分销开关与代理密价实测（全程保持下架状态）
            source_cat_id = 0
            if plat == "faka_16688":
                tree = client.list_source_categories()  # type: ignore[attr-defined]
                if tree:
                    children = tree[0].get("children")
                    if isinstance(children, list) and children and isinstance(children[0], dict):
                        source_cat_id = int(children[0].get("id") or 0)
                    else:
                        source_cat_id = int(tree[0].get("id") or 0)

            spec_agent_on = ChannelGoodsSpec(
                name=updated.name,
                price=888.88,
                cost_price=12.0,
                description="<p>已改价验证</p>",
                instruction="已更新使用说明",
                category_id=updated.category_id or first_cat_id,
                image=updated.image,
                status=0,
                limit_quantity=1,
                warning_stock=3,
                agent_status=1,
                agent_price=777.77,
                agent_price2=777.77,
                agent_price3=777.77,
                source_category_id=source_cat_id,
            )
            agent_on = client.update_goods(created_goods_id, spec_agent_on)
            agent_off = client.update_goods(created_goods_id, spec_update)
            _record(
                "agent_status_toggle",
                agent_on.agent_status == 1
                and abs((agent_on.agent_price or 0.0) - 777.77) < 0.01
                and agent_off.agent_status == 0,
                {
                    "enabled_agent_status": agent_on.agent_status,
                    "enabled_agent_price": agent_on.agent_price,
                    "disabled_agent_status": agent_off.agent_status,
                    "source_category_id": source_cat_id,
                },
            )

            # 7. 补卡密 5 张 + 重复去重补 2 旧 1 新
            batch1 = generate_redeem_codes(5, prefix="T1")
            res1 = client.add_cards(created_goods_id, batch1, first=False, remove_repeat=True, verify=True)
            _record(
                "add_cards_batch1",
                res1.available_stock == 5,
                {"requested": res1.requested_count, "imported": res1.imported_count, "stock": res1.available_stock, "msg": res1.msg},
            )

            batch2 = [batch1[0], batch1[1]] + generate_redeem_codes(1, prefix="T2")
            res2 = client.add_cards(created_goods_id, batch2, first=True, remove_repeat=True, verify=True)
            _record(
                "add_cards_dedup",
                res2.available_stock == 6,
                {"requested": res2.requested_count, "imported": res2.imported_count, "dup": res2.duplicate_count, "stock": res2.available_stock, "msg": res2.msg},
            )

            # 8. 卡密查询校验
            card_page = client.list_cards(created_goods_id, status="unsold", page=1, page_size=20)
            listed_codes = {it.content for it in card_page.items}
            _record(
                "list_cards_unsold",
                card_page.total == 6 and all(c in listed_codes for c in batch1),
                {"total": card_page.total, "unsold_count": card_page.unsold_count, "items_len": len(card_page.items)},
            )

            # 9. 自动低库存补码：充足时跳过；不足时触发
            skip_res = client.ensure_min_stock(created_goods_id, min_stock=5, refill_count=2, prefix="TS")
            _record("ensure_min_stock_skip", skip_res["refilled"] is False and skip_res["after_stock"] == 6, skip_res)

            refill_res = client.ensure_min_stock(created_goods_id, min_stock=8, refill_count=3, prefix="TR")
            _record(
                "ensure_min_stock_refill",
                refill_res["refilled"] is True and refill_res["after_stock"] == 9 and len(refill_res["added_codes"]) == 3,
                {"before": refill_res["before_stock"], "after": refill_res["after_stock"]},
            )

            # 10. 上架 -> 急停下架 -> 幂等重复下架并清空卡密
            on_res = client.set_on_shelf(created_goods_id, verify=True)
            _record("set_on_shelf", on_res.status == 1 and on_res.verified)

            halt1 = client.emergency_halt(created_goods_id, clear_cards=False, reason="selftest_halt")
            _record("emergency_halt_only", halt1["status"] == 0)

            halt2 = client.emergency_halt(created_goods_id, clear_cards=True, reason="selftest_halt_clear")
            _record(
                "emergency_halt_idempotent_clear",
                halt2["status"] == 0 and (halt2["stock_count"] in (0, None)) and halt2["clear_detail"]["remaining_unsold"] == 0,
                halt2,
            )
        finally:
            if created_goods_id:
                try:
                    client.set_off_shelf(created_goods_id, verify=False)
                except Exception:
                    pass
                try:
                    client.clear_unsold_cards(created_goods_id, reason="selftest_cleanup")
                except Exception:
                    pass
                client.delete_goods(created_goods_id)

        # 11. 零残留验证
        after_total, after_list = client.list_goods(page=1, page_size=100, self_only=True)
        after_ids = [g.goods_id for g in after_list]
        _record(
            "zero_residue_cleanup",
            before_ids == after_ids and before_total == after_total,
            {"before_total": before_total, "after_total": after_total},
        )

    steps["ok"] = all(c["ok"] for c in steps["checks"])
    return steps


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="双平台 (16688 / 链动小铺) 统一货架运维命令行")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_st = sub.add_parser("status", help="检查登录态与健康状态")
    p_st.add_argument("--platform", default="all", help="faka_16688 / ldxp / all")

    p_cat = sub.add_parser("categories", help="列出店内商品分类")
    p_cat.add_argument("--platform", required=True)

    p_goods = sub.add_parser("goods", help="列出店内自营商品")
    p_goods.add_argument("--platform", required=True)
    p_goods.add_argument("--keywords", default="")
    p_goods.add_argument("--page", type=int, default=1)
    p_goods.add_argument("--page-size", type=int, default=20)

    for action_name in ("on-shelf", "off-shelf", "halt"):
        pa = sub.add_parser(action_name, help=f"执行 {action_name}")
        pa.add_argument("--platform", required=True)
        pa.add_argument("--goods-id", required=True)
        if action_name == "halt":
            pa.add_argument("--clear-cards", action="store_true")
            pa.add_argument("--reason", default="manual_halt")

    p_add = sub.add_parser("add-cards", help="向指定商品批量导入随机兑换码或文件卡密")
    p_add.add_argument("--platform", required=True)
    p_add.add_argument("--goods-id", required=True)
    p_add.add_argument("--generate", type=int, default=0, help="生成指定数量高熵兑换码")
    p_add.add_argument("--prefix", default="")
    p_add.add_argument("--file", default="", help="按行读取的本地卡密文本路径")
    p_add.add_argument("--first", action="store_true")

    p_refill = sub.add_parser("refill", help="低库存自动补兑换码")
    p_refill.add_argument("--platform", required=True)
    p_refill.add_argument("--goods-id", required=True)
    p_refill.add_argument("--min-stock", type=int, required=True)
    p_refill.add_argument("--refill-count", type=int, required=True)
    p_refill.add_argument("--prefix", default="")

    p_self = sub.add_parser("selftest", help="运行隔离全量实盘闭环自检（自动清理零残留）")
    p_self.add_argument("--platform", default="all", help="faka_16688 / ldxp / all")
    p_self.add_argument("--confirm-live", action="store_true", help="显式确认在真实商家后台执行隔离测试")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    configure_console_encoding()
    args = build_parser().parse_args(argv)

    if args.cmd == "status":
        out = []
        for plat in _iter_platforms(args.platform):
            with create_channel_client(plat, auto_refresh_auth=True) as cli:
                res = dataclasses.asdict(cli.verify_auth())
                if plat == "faka_16688":
                    res["openapi_probe"] = cli.probe_openapi_status()  # type: ignore[attr-defined]
                out.append(res)
        print(_dump_json(out))
        return 0

    if args.cmd == "categories":
        with create_channel_client(args.platform, auto_refresh_auth=True) as cli:
            print(_dump_json(cli.list_categories()))
        return 0

    if args.cmd == "goods":
        with create_channel_client(args.platform, auto_refresh_auth=True) as cli:
            total, items = cli.list_goods(keywords=args.keywords, page=args.page, page_size=args.page_size)
            print(_dump_json({"total": total, "items": items}))
        return 0

    if args.cmd == "on-shelf":
        with create_channel_client(args.platform, auto_refresh_auth=True) as cli:
            print(_dump_json(cli.set_on_shelf(args.goods_id, verify=True)))
        return 0

    if args.cmd == "off-shelf":
        with create_channel_client(args.platform, auto_refresh_auth=True) as cli:
            print(_dump_json(cli.set_off_shelf(args.goods_id, verify=True)))
        return 0

    if args.cmd == "halt":
        with create_channel_client(args.platform, auto_refresh_auth=True) as cli:
            print(_dump_json(cli.emergency_halt(args.goods_id, clear_cards=bool(args.clear_cards), reason=args.reason)))
        return 0

    if args.cmd == "add-cards":
        cards: list[str] = []
        if args.file:
            cards.extend(Path(args.file).read_text(encoding="utf-8-sig").splitlines())
        if int(args.generate or 0) > 0:
            cards.extend(generate_redeem_codes(int(args.generate), prefix=args.prefix))
        with create_channel_client(args.platform, auto_refresh_auth=True) as cli:
            print(_dump_json(cli.add_cards(args.goods_id, cards, first=bool(args.first))))
        return 0

    if args.cmd == "refill":
        with create_channel_client(args.platform, auto_refresh_auth=True) as cli:
            print(_dump_json(cli.ensure_min_stock(
                args.goods_id,
                min_stock=args.min_stock,
                refill_count=args.refill_count,
                prefix=args.prefix,
            )))
        return 0

    if args.cmd == "selftest":
        if not args.confirm_live:
            print("请显式传入 --confirm-live 以确认在真实账号后台执行隔离测试（会自动清理零残留）。", file=sys.stderr)
            return 2
        results = [run_live_selftest_for_platform(plat) for plat in _iter_platforms(args.platform)]
        print(_dump_json(results))
        return 0 if all(r.get("ok") for r in results) else 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
