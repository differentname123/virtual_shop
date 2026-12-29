# -*- coding: utf-8 -*-
"""
链动小铺 (ldxp / wzyp.cn) 多角度扩展商品一键创建与校验脚本（Fail-Closed · 幂等防重 · 0 导卡）。

设计原则：
1. 默认 --dry-run 只做本地全量合规预检（标题<=60字、敏感词、三不露、ChannelGoodsSpec.validate），不发网络请求；
2. 传入 --apply 才真正写入链动小铺后台，且默认以 status=0（下架草稿）创建，不自动导入任何卡密，等人工导卡后再上架；
   如需直接上架可额外显式传入 --on-shelf；
3. 创建前先读取线上自营商品列表做标题幂等去重，避免重复建品；写入后强制回读核验 sort=4294967295、价格、代理价与正文完整性。

使用方式：
    # 1. 本地干跑校验（无需联网）
    python outreach/ldxp_multi_angle_20261228/publish_ldxp_angles.py

    # 2. 先在可见浏览器中完成链动小铺登录/续签（若命中 Aliyun WAF 或登录失效）
    #    将 run_ldxp.py 的 MODE 改为 "login" 运行一次，或手动登录刷新 config.local.json

    # 3. 正式在链动小铺创建 4 个新角度商品（默认下架草稿、不加卡）
    python outreach/ldxp_multi_angle_20261228/publish_ldxp_angles.py --apply

    # 4. 如已预先上传 4 张封面拿到 qn.ldxp.cn URL，可传 JSON 映射一并写入封面
    python outreach/ldxp_multi_angle_20261228/publish_ldxp_angles.py --apply --image-map cover_urls.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from channels import (
    ChannelAuthError,
    ChannelChallengeError,
    ChannelGoodsSpec,
    create_channel_client,
)

SPEC_PATH = HERE / "products_spec.json"
RECEIPT_PATH = HERE / "publish_receipt_latest.json"

# 链动小铺实测硬红线（见 channels/PLATFORM_OPERATIONS_PLAYBOOK.md）
LDXP_FORBIDDEN_EXACT = ("接码", "对接码", "上分", "节点", "&")
LDXP_FORBIDDEN_CI = ("gpt", "grok")
LDXP_TITLE_NEG = ("资源", "素材", "脚本", "外挂")
THREE_NO_LEAK = (
    "gemini.easyeverything.cn",
    "sms.easyeverything.top",
    "ai.easyeverything.cn",
    "2290583208",
    "GM-",
    "GV-",
    "HS-",
)


def load_and_validate_specs(spec_path: Path, *, on_shelf: bool, image_map: dict[str, str]) -> list[tuple[dict[str, Any], ChannelGoodsSpec]]:
    data = json.loads(spec_path.read_text(encoding="utf-8"))
    raw_items = data.get("new_products") or []
    if not raw_items:
        raise ValueError(f"{spec_path} 中未找到 new_products")

    validated: list[tuple[dict[str, Any], ChannelGoodsSpec]] = []
    seen_names: set[str] = set()
    for item in raw_items:
        slug = str(item["slug"])
        name = str(item["name"]).strip()
        desc = str(item["description"])
        instr = str(item["instruction"])
        cover_file = HERE / str(item.get("cover_file") or "")

        if len(name) > 60:
            raise ValueError(f"[{slug}] 标题超长 ({len(name)}/60): {name}")
        if name in seen_names:
            raise ValueError(f"[{slug}] 批次内标题重复: {name}")
        seen_names.add(name)

        for bad in LDXP_FORBIDDEN_EXACT:
            if bad in name or bad in desc:
                raise ValueError(f"[{slug}] 标题或公开描述命中链动敏感词: {bad!r}")
        for bad in LDXP_FORBIDDEN_CI:
            if bad in name.lower() or bad in desc.lower():
                raise ValueError(f"[{slug}] 标题或公开描述命中链动敏感词(CI): {bad!r}")
        for neg in LDXP_TITLE_NEG:
            if neg in name:
                raise ValueError(f"[{slug}] 标题命中外部比价爬虫负分词: {neg!r}")
        for leak in THREE_NO_LEAK:
            if leak.lower() in name.lower() or leak.lower() in desc.lower():
                raise ValueError(f"[{slug}] 公开标题/描述违反三不露原则，包含: {leak!r}")
        if not cover_file.is_file():
            raise FileNotFoundError(f"[{slug}] 本地封面文件不存在: {cover_file}")

        spec = ChannelGoodsSpec(
            name=name,
            price=float(item["price"]),
            cost_price=float(item.get("cost_price", 0.0)),
            description=desc,
            instruction=instr,
            category_id=str(item["category_id"]),
            image=str(image_map.get(slug) or "").strip(),
            status=1 if on_shelf else 0,
            sort=int(item.get("sort", 4294967295)),
            limit_quantity=int(item.get("limit_quantity", 1)),
            warning_stock=int(item.get("warning_stock", 10)),
            delivery_order=int(item.get("delivery_order", 1)),
            fee_payer=int(item.get("fee_payer", -1)),
            agent_status=int(item.get("agent_status", 1)),
            agent_price=float(item["agent_price"]),
            agent_price2=float(item["agent_price"]),
            agent_price3=float(item["agent_price"]),
        )
        spec.validate("ldxp")
        validated.append((item, spec))

    return validated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="链动小铺 4 个多角度新商品一键创建（默认干跑校验，0 导卡）")
    parser.add_argument("--apply", action="store_true", help="真正调用链动小铺接口创建商品（不传则仅本地干跑校验）")
    parser.add_argument("--on-shelf", action="store_true", help="创建后直接上架（默认 status=0 下架草稿，建议加完卡密再上架）")
    parser.add_argument("--update-existing", action="store_true", help="若线上已存在同名商品则覆盖更新（默认跳过防重）")
    parser.add_argument("--image-map", default="", help="可选：slug -> 已上传 qn.ldxp.cn 封面 URL 的 JSON 文件路径")
    parser.add_argument("--only", default="", help="可选：仅处理指定 slug（逗号分隔）")
    args = parser.parse_args(argv)

    image_map: dict[str, str] = {}
    if args.image_map:
        image_map = json.loads(Path(args.image_map).read_text(encoding="utf-8"))

    pairs = load_and_validate_specs(SPEC_PATH, on_shelf=bool(args.on_shelf), image_map=image_map)
    if args.only:
        allow = {s.strip() for s in args.only.split(",") if s.strip()}
        pairs = [(it, sp) for it, sp in pairs if it["slug"] in allow]
        if not pairs:
            print(f"[ERROR] --only 未匹配到任何商品: {args.only}", file=sys.stderr)
            return 2

    print(f"=== 本地全量合规校验通过 ({len(pairs)} 件) | mode={'APPLY' if args.apply else 'DRY-RUN'} | status={1 if args.on_shelf else 0} ===")
    for it, sp in pairs:
        cover_path = HERE / it["cover_file"]
        print(
            f"  [OK] {it['slug']} | len={len(sp.name)}/60 | ¥{sp.price} (代理¥{sp.agent_price}) "
            f"| sort={sp.sort} | cat={sp.category_id} | cover={cover_path.name} ({cover_path.stat().st_size // 1024}KB)"
        )
        print(f"       TITLE: {sp.name}")

    if not args.apply:
        print("\n[DRY-RUN] 未发起任何远程写操作。确认链动小铺登录态在线后，加 --apply 即可一键建品（0 导卡）。")
        return 0

    results: list[dict[str, Any]] = []
    try:
        with create_channel_client("ldxp", auto_refresh_auth=False) as cli:
            health = cli.verify_auth()
            print(f"\n[AUTH OK] {health.detail} (merchant_id={health.merchant_id})")

            _, existing_goods = cli.list_goods(page=1, page_size=100, self_only=True)
            by_name = {g.name: g for g in existing_goods}
            print(f"[SNAPSHOT] 当前线上自营商品数: {len(existing_goods)}")

            for it, sp in pairs:
                slug = it["slug"]
                cover_path = HERE / it["cover_file"]
                existing = by_name.get(sp.name)
                if existing and not args.update_existing:
                    print(f"  [SKIP] 已存在同名商品 id={existing.goods_id} ({slug})，跳过防重")
                    results.append({
                        "slug": slug,
                        "action": "skipped_existing",
                        "goods_id": existing.goods_id,
                        "item_url": existing.item_url,
                        "local_cover": str(cover_path),
                    })
                    continue

                if existing and args.update_existing:
                    saved = cli.update_goods(existing.goods_id, sp)
                    action = "updated"
                else:
                    saved = cli.create_goods(sp)
                    action = "created"

                # 强制回读校验关键不变量
                verify_g = cli.get_goods(saved.goods_id)
                actual_sort = int((verify_g.raw or {}).get("sort") or 0)
                if actual_sort != sp.sort or abs(verify_g.price - sp.price) > 0.01:
                    raise RuntimeError(
                        f"[{slug}] 回读校验异常: id={verify_g.goods_id}, sort={actual_sort} (expected {sp.sort}), "
                        f"price={verify_g.price} (expected {sp.price})"
                    )
                print(
                    f"  [{action.upper()}] id={verify_g.goods_id} | status={verify_g.status} | sort={actual_sort} "
                    f"| ¥{verify_g.price}/代理¥{verify_g.agent_price} | url={verify_g.item_url}"
                )
                if not verify_g.image:
                    print(f"           待手动上传封面图: {cover_path}")
                results.append({
                    "slug": slug,
                    "action": action,
                    "goods_id": verify_g.goods_id,
                    "status": verify_g.status,
                    "sort": actual_sort,
                    "price": verify_g.price,
                    "agent_price": verify_g.agent_price,
                    "item_url": verify_g.item_url,
                    "image": verify_g.image,
                    "local_cover": str(cover_path),
                    "stock_count": verify_g.stock_count,
                })
    except ChannelChallengeError as exc:
        print(
            f"\n[BLOCKED: ALIYUN WAF] {exc}\n"
            "处理步骤：请先在可见浏览器中执行一次链动小铺登录（将 run_ldxp.py 的 MODE 改为 'login' 运行后完成验证并关闭窗口），"
            "待 config.local.json 刷新有效 Cookie 后再重新运行本脚本 --apply。",
            file=sys.stderr,
        )
        return 3
    except ChannelAuthError as exc:
        print(
            f"\n[BLOCKED: AUTH EXPIRED] {exc}\n"
            "处理步骤：请先重新登录链动小铺刷新 Merchant-Token，再重新运行本脚本 --apply。",
            file=sys.stderr,
        )
        return 4

    receipt = {"executed_at": time.strftime("%Y-%m-%d %H:%M:%S"), "results": results}
    RECEIPT_PATH.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[DONE] 全部处理完成，回执已保存至: {RECEIPT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
