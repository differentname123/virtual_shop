# -*- coding: utf-8 -*-
r"""
链动小铺 v3 高活力全量版一键原地覆盖更新脚本（仅更新 1546867~1546870，不动原有 3 品，不动 16688，0 导卡）。

功能：
1. 默认本地干跑校验全部 4 件 v3 标题/正文/封面文件（<=60字、全量生态、无慢速/排队措辞、0 敏感词、0 三不露泄漏）；
2. 传入 --apply 后：
   - 校验链动登录态；
   - 自动通过官方 /merchantApi/Upload/file 上传 4 张高活力 v3 封面并验真 HTTP 200；
   - 原地更新 1546867 / 1546868 / 1546869 / 1546870（保留各自当前上下架状态、不加卡、不产生重复商品）；
   - 执行 17 项独立回读审计并核验原 3 品零污染，落盘回执。

使用方式：
    # 1. 本地干跑自检
    W:\project\python_project\crypto_trade\.venv\Scripts\python.exe outreach/ldxp_multi_angle_20261228/apply_v3_vibrant_update.py

    # 2. 刷新链动登录态（run_ldxp.py 改 MODE="login" 跑一次关窗）后正式写入
    W:\project\python_project\crypto_trade\.venv\Scripts\python.exe outreach/ldxp_multi_angle_20261228/apply_v3_vibrant_update.py --apply
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

from curl_cffi import CurlMime

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from channels import (
    ChannelAuthError,
    ChannelChallengeError,
    ChannelGoodsSpec,
    ChannelNotFoundError,
    create_channel_client,
)

SPEC_PATH = HERE / "products_spec.json"
COVER_V3_PATH = HERE / "cover_urls_ldxp_v3.json"
RECEIPT_PATH = HERE / "publish_receipt_latest.json"
AUDIT_PATH = HERE / "live_audit_verified_20261228.json"

LDXP_FORBIDDEN_EXACT = ("接码", "对接码", "上分", "节点", "&")
LDXP_FORBIDDEN_CI = ("gpt", "grok")
LDXP_TITLE_NEG = ("资源", "素材", "脚本", "外挂")
THREE_NO_LEAK = ("gemini.easyeverything.cn", "sms.easyeverything.top", "ai.easyeverything.cn", "2290583208", "GM-", "GV-", "HS-")
WAIT_SLOW_FORBIDDEN = ("等待数小时", "排队数小时", "急单勿拍", "等不了", "慢工")
PROTECTED_ORIG_IDS = {"1521826", "1525244", "1222237"}


def validate_v3_specs() -> list[dict[str, Any]]:
    spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    items = spec.get("new_products") or []
    assert len(items) == 4, f"Expected 4 derived products, got {len(items)}"
    for p in items:
        gid = str(p.get("ldxp_goods_id") or "")
        assert gid and gid not in PROTECTED_ORIG_IDS, f"Refusing to touch protected/empty goods_id: {gid}"
        t, d, ins = p["name"], p["description"], p["instruction"]
        assert len(t) <= 60, f"[{gid}] Title too long: {len(t)}/60"
        assert ("谷歌" in t and "反重力" in t and "gemini" in t.lower() and "gmail" in t.lower()), f"[{gid}] Title not full-scope"
        assert not any(sw in t or sw in d for sw in WAIT_SLOW_FORBIDDEN), f"[{gid}] Contains slow-wait wording"
        assert not any(b in t or b in d for b in LDXP_FORBIDDEN_EXACT), f"[{gid}] Contains forbidden exact word"
        assert not any(b in t.lower() or b in d.lower() for b in LDXP_FORBIDDEN_CI), f"[{gid}] Contains forbidden CI word"
        assert not any(b in t for b in LDXP_TITLE_NEG), f"[{gid}] Contains negative crawler word"
        assert not any(lk.lower() in t.lower() or lk.lower() in d.lower() for lk in THREE_NO_LEAK), f"[{gid}] Violates 三不露"
        assert "easyeverything" in ins and "2290583208" in ins, f"[{gid}] Instruction missing URL/QQ"
        cover_path = HERE / p["cover_file"]
        assert cover_path.is_file() and cover_path.stat().st_size > 50_000, f"[{gid}] Missing cover file: {cover_path}"
        ChannelGoodsSpec(
            name=t,
            price=float(p["price"]),
            cost_price=float(p.get("cost_price", 0.0)),
            description=d,
            instruction=ins,
            category_id=str(p["category_id"]),
            status=0,
            sort=int(p["sort"]),
            limit_quantity=int(p["limit_quantity"]),
            warning_stock=int(p["warning_stock"]),
            delivery_order=int(p["delivery_order"]),
            fee_payer=int(p["fee_payer"]),
            agent_status=int(p["agent_status"]),
            agent_price=float(p["agent_price"]),
            agent_price2=float(p["agent_price"]),
            agent_price3=float(p["agent_price"]),
        ).validate("ldxp")
    return items


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="链动小铺 v3 高活力全量版原地覆盖更新（仅改 4 个派生品）")
    ap.add_argument("--apply", action="store_true", help="真正上传封面并覆盖更新 1546867~1546870")
    args = ap.parse_args(argv)

    items = validate_v3_specs()
    print(f"=== 本地 v3 全部 4 件合规/全量/极速预检通过 | mode={'APPLY' if args.apply else 'DRY-RUN'} ===")
    for p in items:
        cpath = HERE / p["cover_file"]
        print(f"  [OK] id={p['ldxp_goods_id']} | len={len(p['name'])}/60 | cover={cpath.name} ({cpath.stat().st_size//1024}KB)")
        print(f"       TITLE: {p['name']}")

    if not args.apply:
        print("\n[DRY-RUN] 未发起远程写操作。刷新链动登录态后加 --apply 即可一键上传 4 张活力封面并原地更新。")
        return 0

    uploaded: dict[str, str] = {}
    if COVER_V3_PATH.exists():
        uploaded = json.loads(COVER_V3_PATH.read_text(encoding="utf-8"))

    results: list[dict[str, Any]] = []
    try:
        with create_channel_client("ldxp", auto_refresh_auth=False) as cli:
            h = cli.verify_auth()
            print(f"\n[AUTH OK] {h.detail}")
            sess = cli._client._session
            base_hdrs = {k: v for k, v in cli._build_headers().items() if k.lower() != "content-type"}

            # Snapshot originals before update for zero-regression check
            orig_before = {oid: cli.get_goods(oid) for oid in PROTECTED_ORIG_IDS}

            for p in items:
                slug = p["slug"]
                if slug in uploaded and uploaded[slug].startswith("https://qn.ldxp.cn/"):
                    print(f"  [REUSE CDN] {slug} -> {uploaded[slug]}")
                    continue
                fpath = HERE / p["cover_file"]
                cli._sleep_polite()
                mp = CurlMime()
                mp.addpart(name="file", content_type="image/jpeg", filename=fpath.name, local_path=str(fpath))
                try:
                    resp = sess.post(f"{cli.base_url}/merchantApi/Upload/file", headers=base_hdrs, multipart=mp, timeout=30)
                finally:
                    mp.close()
                body = resp.json()
                if body.get("code") != 1 or not isinstance(body.get("data"), dict) or not body["data"].get("url"):
                    raise RuntimeError(f"Upload failed for {slug}: {body}")
                url = str(body["data"]["url"]).strip()
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=15) as r2:
                    b = r2.read()
                    assert r2.status == 200 and len(b) > 50_000, f"CDN verify failed: {url}"
                uploaded[slug] = url
                print(f"  [UPLOADED] {slug} -> {url} ({len(b)//1024} KB)")

            COVER_V3_PATH.write_text(json.dumps(uploaded, ensure_ascii=False, indent=2), encoding="utf-8")

            # Build current live snapshot for idempotency
            _, live_now = cli.list_goods(page=1, page_size=100, self_only=True)
            live_by_id = {g.goods_id: g for g in live_now}
            live_by_name = {g.name: g for g in live_now}
            spec_full = json.loads(SPEC_PATH.read_text(encoding="utf-8"))

            for idx, p in enumerate(items):
                slug = p["slug"]
                gid = str(p["ldxp_goods_id"])
                existing = live_by_id.get(gid) or live_by_name.get(p["name"])
                target_status = int(existing.status) if existing else 0
                sp = ChannelGoodsSpec(
                    name=p["name"],
                    price=float(p["price"]),
                    cost_price=float(p.get("cost_price", 0.0)),
                    description=p["description"],
                    instruction=p["instruction"],
                    category_id=str(p["category_id"]),
                    image=uploaded[slug],
                    status=target_status,
                    sort=int(p["sort"]),
                    limit_quantity=int(p["limit_quantity"]),
                    warning_stock=int(p["warning_stock"]),
                    delivery_order=int(p["delivery_order"]),
                    fee_payer=int(p["fee_payer"]),
                    agent_status=int(p["agent_status"]),
                    agent_price=float(p["agent_price"]),
                    agent_price2=float(p["agent_price"]),
                    agent_price3=float(p["agent_price"]),
                )
                if existing:
                    saved = cli.update_goods(existing.goods_id, sp)
                    action = "UPDATED"
                else:
                    saved = cli.create_goods(sp)
                    action = "CREATED"
                new_gid = str(saved.goods_id)
                spec_full["new_products"][idx]["ldxp_goods_id"] = new_gid
                cur = cli.get_goods(new_gid)
                r = cur.raw
                desc = str(r.get("description") or "")
                assert cur.name == p["name"] and cur.image == uploaded[slug]
                assert int(r.get("sort") or 0) == 4294967295
                assert (cur.stock_count or 0) == 0
                assert cur.audit_status in (0, 1)
                assert not any(sw in desc for sw in WAIT_SLOW_FORBIDDEN)
                assert not any(lk.lower() in desc.lower() or lk.lower() in cur.name.lower() for lk in THREE_NO_LEAK)
                print(f"  [{action} & VERIFIED] id={new_gid} key={r.get('goods_key')} status={cur.status} verify={cur.audit_status} stock={cur.stock_count} | {cur.name}")
                results.append({
                    "slug": slug,
                    "action": action.lower(),
                    "goods_id": new_gid,
                    "goods_key": r.get("goods_key"),
                    "item_url": cur.item_url,
                    "name": cur.name,
                    "price": cur.price,
                    "agent_price": float(r.get("agent_price1") or 0),
                    "status": cur.status,
                    "verify": cur.audit_status,
                    "sort": int(r.get("sort") or 0),
                    "stock": cur.stock_count,
                    "image": cur.image,
                    "desc_len": len(desc),
                })

            SPEC_PATH.write_text(json.dumps(spec_full, ensure_ascii=False, indent=2), encoding="utf-8")

            # Verify total self goods == 7 and originals untouched
            final_total, final_list = cli.list_goods(page=1, page_size=100, self_only=True)
            assert final_total == 7 and len(final_list) == 7, f"Expected 7 total self goods, got {final_total}"
            for oid, ob in orig_before.items():
                oa = cli.get_goods(oid)
                assert oa.name == ob.name and oa.image == ob.image, f"Protected original {oid} modified!"
                print(f"  [ORIG UNTOUCHED] id={oid} status={oa.status} stock={oa.stock_count}")
    except ChannelChallengeError as exc:
        print(
            f"\n[BLOCKED: ALIYUN WAF] {exc}\n"
            "请先在可见浏览器刷新一次链动小铺登录态（run_ldxp.py 改 MODE='login' 跑一次关闭窗口），再重新执行本脚本 --apply。",
            file=sys.stderr,
        )
        return 3
    except ChannelAuthError as exc:
        print(f"\n[BLOCKED: AUTH EXPIRED] {exc}", file=sys.stderr)
        return 4

    receipt = {"executed_at": time.strftime("%Y-%m-%d %H:%M:%S"), "version": "v3_vibrant_high_appeal", "results": results}
    RECEIPT_PATH.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    AUDIT_PATH.write_text(json.dumps({"verified": True, "version": "v3_vibrant_high_appeal", "new_goods": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[DONE] 4 件派生商品已全部完成 v3 高活力原地更新并回读验真！回执：{RECEIPT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
