# -*- coding: utf-8 -*-
"""自营直采与自动计量补货引擎（DirectBuyService，SSOT）。

核心定位：
- 彻底拒绝“代理铺货（is_proxy=True）”导致的下游无法代理问题，保持 100% 自营产权；
- 支持从 16688（全接口建单 + 自动轮询 + 免验证码提卡）与链动小铺（实时计价 + 订单号自动提卡）直接采买进货；
- 全链路自动计量：单价上限拦截、整单预算拦截、采购张数与实得卡密张数严格对账、累计进货成本台账、低水位自动批量补货；
- 付款执行层严格解耦（PaymentExecutor）：
  1. 默认最稳模式：批量计量进货（如一次 10~50 张）+ 微信 WxPusher 一键唤起支付宝付款（0 封号风险）；
  2. 可选无人值守外挂模式：配置 `paybox_webhook_url` 后，建单即带 HMAC 签名派发至本地硬件 PayBox 执行；
     一旦 PayBox 返回人脸验证/超额/超时，自动 Fail-Closed 回退微信通知人工接管，绝不丢单。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import inspect
import json
import logging
import threading
import time
from typing import Any, Callable, Mapping, Optional

import httpx

from core.config_loader import load_channel_accounts, load_fulfillment_config
from core.human_http import READ_CACHE, SESSION_POOL
from fulfillment.adapters.faka_16688 import Faka16688UpstreamAdapter, extract_16688_goods_no
from fulfillment.adapters.ldxp import LdxpUpstreamAdapter, extract_ldxp_goods_key
from fulfillment.notify import AlertNotifier
from fulfillment.schema import (
    AlertLevel,
    AutoRefillRule,
    DirectBuyDestType,
    DirectBuyJob,
    DirectBuyStatus,
    ProductSourceBinding,
    new_id,
    utc_now,
)
from fulfillment.store import FulfillmentStoreProtocol

logger = logging.getLogger("virtual_shop.direct_buy")


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def detect_direct_buy_platform(raw_sku_or_url: str, explicit_platform: str = "") -> tuple[str, str]:
    """从链接或货号中无歧义识别采购平台与标准商品编号（Fail-Closed）。"""
    plat = str(explicit_platform or "").strip().lower()
    raw = str(raw_sku_or_url or "").strip()
    low = raw.lower()
    if not plat:
        if "16688.com.cn" in low:
            plat = "faka_16688"
        elif "wzyp.cn" in low or "ldxp.cn" in low:
            plat = "ldxp"
        elif raw.upper().startswith("G") and len(raw) >= 5 and raw[1:].replace("_", "").replace("-", "").isalnum():
            plat = "faka_16688"
    if plat in ("16688", "faka16688", "faka_16688"):
        return "faka_16688", extract_16688_goods_no(raw)
    if plat in ("ldxp", "wzyp", "liandong"):
        return "ldxp", extract_ldxp_goods_key(raw)
    return plat, raw


class DirectBuyService:
    """自营直采自动计量引擎：单价/预算拦截 → 建单 → 派发付款 → 自动轮询提卡验数 → 幂等入库。"""

    def __init__(
        self,
        store: FulfillmentStoreProtocol,
        *,
        item_store: Optional[Any] = None,
        notifier: Optional[AlertNotifier] = None,
        adapter_factory: Optional[Callable[[str], Any]] = None,
        channel_client_factory: Optional[Callable[[str, dict[str, Any]], Any]] = None,
        paybox_http_client: Optional[httpx.Client] = None,
    ) -> None:
        self.store = store
        self.item_store = item_store
        self.notifier = notifier or AlertNotifier(store)
        self._adapter_factory = adapter_factory
        self._channel_client_factory = channel_client_factory
        self._paybox_http_client = paybox_http_client
        self._job_locks_guard = threading.Lock()
        self._job_locks: dict[str, threading.Lock] = {}
        self._last_poll_mono: dict[str, float] = {}

    def _get_job_lock(self, job_id: str) -> threading.Lock:
        with self._job_locks_guard:
            # 保持锁表有界，避免长期运行积累无用锁对象
            if len(self._job_locks) > 512:
                self._job_locks.clear()
            lock = self._job_locks.get(job_id)
            if lock is None:
                lock = threading.Lock()
                self._job_locks[job_id] = lock
            return lock

    def _make_adapter(self, platform: str) -> Any:
        if self._adapter_factory is not None:
            return self._adapter_factory(platform)
        if platform == "faka_16688":
            return Faka16688UpstreamAdapter(upstream_id="direct_16688", config={})
        if platform == "ldxp":
            return LdxpUpstreamAdapter(upstream_id="direct_ldxp", config={})
        raise ValueError(f"暂不支持直采平台：{platform}")

    def _make_channel_client(self, account_id: str, cfg: dict[str, Any]) -> Any:
        if self._channel_client_factory is not None:
            return self._channel_client_factory(account_id, cfg)
        from channels.registry import create_channel_client_for_account

        return create_channel_client_for_account(account_id, cfg)

    def _resolve_account(self, account_id: str) -> tuple[str, Optional[dict[str, Any]]]:
        aid = str(account_id or "").strip()
        accounts = load_channel_accounts(include_legacy_defaults=True)
        if aid in accounts:
            return aid, accounts[aid]
        return aid, None

    def _resolve_dest_label(
        self,
        dest_type: DirectBuyDestType,
        *,
        dest_product_id: str = "",
        dest_account_id: str = "",
        dest_goods_id: str = "",
        explicit_label: str = "",
    ) -> str:
        if str(explicit_label or "").strip():
            return str(explicit_label).strip()
        if dest_type == DirectBuyDestType.LOCAL_STOCK:
            title = dest_product_id
            if self.item_store is not None and dest_product_id:
                item = (
                    self.item_store.get_any_by_slug(dest_product_id)
                    if hasattr(self.item_store, "get_any_by_slug")
                    else self.item_store.get_by_slug(dest_product_id)
                )
                if item is not None:
                    title = item.title
            return f"自有现卡池 · {title}"
        if dest_type == DirectBuyDestType.CHANNEL_SHELF:
            _, cfg = self._resolve_account(dest_account_id)
            alias = str((cfg or {}).get("alias") or dest_account_id)
            return f"自营货架 · {alias} #{dest_goods_id}"
        return "仅存进货台账（随时复制）"

    def _precheck_destination(
        self,
        dest_type: DirectBuyDestType,
        *,
        dest_product_id: str = "",
        dest_account_id: str = "",
        dest_goods_id: str = "",
    ) -> tuple[bool, str, str]:
        """下单前 Fail-Closed 校验目标仓库合法性（严禁向代理铺货商品 is_proxy=True 灌卡）。"""
        if dest_type == DirectBuyDestType.RECORD_ONLY:
            return True, "", "仅存进货台账（随时复制）"

        if dest_type == DirectBuyDestType.LOCAL_STOCK:
            pid = str(dest_product_id or "").strip()
            if not pid:
                return False, "选择「放入独立站自有现卡池」时必须指定归属商品", ""
            return True, "", self._resolve_dest_label(dest_type, dest_product_id=pid)

        if dest_type == DirectBuyDestType.CHANNEL_SHELF:
            aid, cfg = self._resolve_account(dest_account_id)
            gid = str(dest_goods_id or "").strip()
            if cfg is None:
                return False, f"未找到目标自营货架账号「{aid}」", ""
            if not gid:
                return False, "选择「灌入我的自营货架」时必须选择具体自营商品", ""
            if not (str(cfg.get("token") or "").strip() or str(cfg.get("cookie") or "").strip()):
                return False, f"目标账号「{cfg.get('alias') or aid}」尚未登录，无法自动灌卡", ""
            try:
                with self._make_channel_client(aid, cfg) as client:
                    goods = client.get_goods(gid)
                    if goods.is_proxy:
                        return (
                            False,
                            f"目标商品「{goods.name} (#{gid})」是代理铺货商品，平台禁止写卡；请只选择 100% 自营货架！",
                            "",
                        )
                    label = f"自营货架 · {cfg.get('alias') or aid} · {goods.name}"
                    return True, "", label
            except Exception as exc:
                return False, f"目标自营货架预检失败（未建单）：{exc}", ""

        return False, f"不支持的入库去向：{dest_type}", ""

    # ---------------- 1. 实时计量报价 ----------------

    def quote_direct_buy(
        self,
        *,
        platform: str = "",
        source_goods_id: str,
        quantity: int = 1,
        pay_channel: str = "alipay",
        max_unit_cost: float = 0.0,
        budget_cap: float = 0.0,
    ) -> dict[str, Any]:
        """实时获取目标商品精确单价、手续费、总价与库存，并执行单价上限/整单预算预判。"""
        plat, gid = detect_direct_buy_platform(source_goods_id, platform)
        if plat not in ("faka_16688", "ldxp") or not gid:
            return {
                "ok": False,
                "can_proceed": False,
                "error_msg": "请填入有效的 16688（如 G24670373 / 链接）或链动小铺商品链接/编号",
            }
        try:
            qty = int(quantity)
        except (TypeError, ValueError):
            return {"ok": False, "can_proceed": False, "error_msg": "采购数量必须为正整数"}
        if qty < 1 or qty > 200:
            return {"ok": False, "can_proceed": False, "error_msg": "单次采购数量需在 1～200 张之间"}

        adapter = self._make_adapter(plat)
        q = adapter.quote_checkout(gid, quantity=qty, channel_code=pay_channel or "alipay")
        if not q.get("ok"):
            return {
                "ok": False,
                "can_proceed": False,
                "platform": plat,
                "source_goods_id": gid,
                "error_code": q.get("error_code", ""),
                "error_msg": q.get("error_msg", "询价失败"),
            }

        unit_price = float(q.get("unit_price") or 0.0)
        total_amount = float(q.get("total_amount") or 0.0)
        cap_u = max(0.0, float(max_unit_cost or 0.0))
        cap_b = max(0.0, float(budget_cap or 0.0))
        over_unit = bool(cap_u > 0 and unit_price > cap_u + 1e-9)
        over_budget = bool(cap_b > 0 and total_amount > cap_b + 1e-9)
        insufficient_stock = not bool(q.get("in_stock"))
        min_qty = max(1, int(q.get("min_quantity") or 1))
        below_min_qty = bool(qty < min_qty)

        block_reasons: list[str] = []
        if insufficient_stock:
            block_reasons.append(f"库存不足（当前余量 {q.get('stock')}，需要 {qty}）")
        if below_min_qty:
            block_reasons.append(f"低于平台最低起购数量（最少 {min_qty} 张）")
        if over_unit:
            block_reasons.append(f"实时单价 ¥{unit_price:g} 高于最高限价 ¥{cap_u:g}，已拦截防涨价")
        if over_budget:
            block_reasons.append(f"整单实付 ¥{total_amount:g} 超出预算上限 ¥{cap_b:g}，已拦截")

        return {
            **q,
            "source_goods_id": q.get("goods_no") or gid,
            "max_unit_cost": cap_u,
            "budget_cap": cap_b,
            "over_unit_cap": over_unit,
            "over_budget_cap": over_budget,
            "insufficient_stock": insufficient_stock,
            "below_min_qty": below_min_qty,
            "can_proceed": len(block_reasons) == 0,
            "block_reason": "；".join(block_reasons),
        }

    # ---------------- 2. 计量建单 + 可插拔付款派发 ----------------

    def create_direct_buy_job(
        self,
        *,
        platform: str = "",
        source_goods_id: str,
        quantity: int = 1,
        max_unit_cost: float = 0.0,
        budget_cap: float = 0.0,
        contact_email: str = "",
        pay_channel: str = "alipay",
        dest_type: str = DirectBuyDestType.LOCAL_STOCK.value,
        dest_product_id: str = "",
        dest_account_id: str = "",
        dest_goods_id: str = "",
        dest_label: str = "",
        rule_id: str = "",
        ttl_minutes: int = 20,
    ) -> dict[str, Any]:
        """
        执行完整 Fail-Closed 计量建单：
        1. 预检目标去向（严禁代理品）；
        2. 实时计价并校验库存 / 单价上限 / 预算上限；
        3. 16688 直接调用 /shopApi/order/create 生成真实待付单与支付链接（绑定 visitor_key）；
           链动生成待回填单号的直达进货单；
        4. 按配置派发付款指令（可选 PayBox 签名 Webhook -> 失败自动回退 WxPusher 微信一键付款）。
        """
        plat, gid = detect_direct_buy_platform(source_goods_id, platform)
        if plat not in ("faka_16688", "ldxp") or not gid:
            return {"ok": False, "error": "请填入有效的 16688 或链动商品链接/编号"}

        try:
            norm_dest = DirectBuyDestType(str(dest_type or DirectBuyDestType.LOCAL_STOCK.value).strip().upper())
        except ValueError:
            return {"ok": False, "error": f"不支持的卡密入库去向：{dest_type}"}

        # 第 1 步：建单前先校验目标仓是否合法且非代理品
        dest_ok, dest_err, resolved_label = self._precheck_destination(
            norm_dest,
            dest_product_id=dest_product_id,
            dest_account_id=dest_account_id,
            dest_goods_id=dest_goods_id,
        )
        if not dest_ok:
            return {"ok": False, "error": dest_err}
        final_dest_label = str(dest_label or "").strip() or resolved_label

        # 第 2 步：实时计价与单价/预算硬拦截
        q = self.quote_direct_buy(
            platform=plat,
            source_goods_id=gid,
            quantity=quantity,
            pay_channel=pay_channel,
            max_unit_cost=max_unit_cost,
            budget_cap=budget_cap,
        )
        if not q.get("ok"):
            return {"ok": False, "error": q.get("error_msg") or "实时询价失败"}
        if not q.get("can_proceed"):
            return {"ok": False, "error": q.get("block_reason") or "未通过计量风控拦截", "quote": q}

        cfg = load_fulfillment_config()
        resolved_email = str(contact_email or cfg.get("default_buyer_email") or "").strip()
        if plat == "faka_16688" and (not resolved_email or "@" not in resolved_email):
            return {"ok": False, "error": "请填写接收查单邮箱（或在「设置」中保存默认进货邮箱）"}

        adapter = self._make_adapter(plat)
        qty = int(q["quantity"])

        # 第 3 步：建单落库（复用刚核验的 quote 结果，避免重复发 goods/detail + payment/list + quotePrice）
        if plat == "faka_16688":
            create_kwargs: dict[str, Any] = {
                "quantity": qty,
                "contact_email": resolved_email,
                "channel_code": pay_channel or "alipay",
            }
            if "prefetched_quote" in inspect.signature(adapter.create_direct_order).parameters:
                create_kwargs["prefetched_quote"] = q
            created = adapter.create_direct_order(gid, **create_kwargs)
            if not created.get("ok"):
                return {"ok": False, "error": created.get("error_msg") or "16688 创建订单失败"}
            job = DirectBuyJob(
                platform=plat,
                source_goods_id=str(created.get("goods_no") or gid),
                source_goods_name=str(created.get("goods_name") or q.get("goods_name") or gid),
                source_shop_no=str(created.get("shop_no") or q.get("shop_no") or ""),
                source_item_url=str(created.get("item_url") or q.get("item_url") or ""),
                quantity=qty,
                expected_cards=qty,
                unit_price=created.get("unit_price"),
                fee=float(created.get("fee") or 0.0),
                total_amount=created.get("total_amount"),
                currency="CNY",
                max_unit_cost=max(0.0, float(max_unit_cost or 0.0)),
                budget_cap=max(0.0, float(budget_cap or 0.0)),
                contact_email=resolved_email,
                pay_channel=str(created.get("pay_channel") or pay_channel or "alipay"),
                visitor_key=str(created.get("visitor_key") or ""),
                trade_no=str(created.get("trade_no") or ""),
                pay_url=str(created.get("pay_url") or ""),
                alipay_scheme=str(created.get("alipay_scheme") or ""),
                dest_type=norm_dest,
                dest_product_id=str(dest_product_id or "").strip(),
                dest_account_id=str(dest_account_id or "").strip(),
                dest_goods_id=str(dest_goods_id or "").strip(),
                dest_label=final_dest_label,
                rule_id=str(rule_id or "").strip(),
                status=DirectBuyStatus.AWAITING_PAYMENT,
                ttl_minutes=max(1, min(120, int(ttl_minutes or 20))),
            )
        else:
            # 链动小铺：保留真实计价台账 + 官网页直达链接，付款后贴入单号即自动提卡验数入库
            job = DirectBuyJob(
                platform=plat,
                source_goods_id=str(q.get("goods_no") or gid),
                source_goods_name=str(q.get("goods_name") or gid),
                source_item_url=str(q.get("item_url") or ""),
                quantity=qty,
                expected_cards=qty,
                unit_price=q.get("unit_price"),
                fee=0.0,
                total_amount=q.get("total_amount"),
                currency="CNY",
                max_unit_cost=max(0.0, float(max_unit_cost or 0.0)),
                budget_cap=max(0.0, float(budget_cap or 0.0)),
                contact_email=resolved_email,
                pay_channel=str(pay_channel or "alipay"),
                pay_url=str(q.get("item_url") or ""),
                dest_type=norm_dest,
                dest_product_id=str(dest_product_id or "").strip(),
                dest_account_id=str(dest_account_id or "").strip(),
                dest_goods_id=str(dest_goods_id or "").strip(),
                dest_label=final_dest_label,
                rule_id=str(rule_id or "").strip(),
                status=DirectBuyStatus.AWAITING_TRADE_NO,
                ttl_minutes=max(1, min(120, int(ttl_minutes or 30))),
            )

        saved = self.store.create_direct_buy_job(job)

        # 第 4 步：派发付款通知（PayBox 硬件外挂优先，未配置或遇人脸/异常自动回退微信推送）
        dispatch_mode, paybox_note = self._dispatch_payment(saved)
        if dispatch_mode != saved.pay_dispatch_mode or paybox_note:
            saved = (
                self.store.update_direct_buy_job(
                    saved.job_id,
                    pay_dispatch_mode=dispatch_mode,
                    paybox_status=paybox_note,
                )
                or saved
            )

        return {
            "ok": True,
            "job": self._serialize_job(saved),
            "message": (
                f"已生成 16688 进货单 {saved.trade_no}（共 {saved.quantity} 张，实付 ¥{saved.total_amount:g}），"
                "付款后系统将自动提卡、核对张数并入库！"
                if saved.status == DirectBuyStatus.AWAITING_PAYMENT
                else f"已建立链动计量进货单（共 {saved.quantity} 张，预计 ¥{saved.total_amount:g}），请打开商品页下单后填入订单号自动提卡入库。"
            ),
        }

    def _dispatch_payment(self, job: DirectBuyJob) -> tuple[str, str]:
        """可插拔付款派发器：优先尝试可选本地硬件 PayBox Webhook，失败或未配则立即走微信一键推送。"""
        cfg = load_fulfillment_config()
        webhook_url = str(cfg.get("paybox_webhook_url") or "").strip()
        webhook_secret = str(cfg.get("paybox_webhook_secret") or "").strip()

        if webhook_url and job.status == DirectBuyStatus.AWAITING_PAYMENT and job.pay_url:
            payload = {
                "event": "direct_buy.pay_request",
                "job_id": job.job_id,
                "platform": job.platform,
                "trade_no": job.trade_no,
                "source_goods_id": job.source_goods_id,
                "source_goods_name": job.source_goods_name,
                "quantity": job.quantity,
                "unit_price": job.unit_price,
                "amount": job.total_amount,
                "max_amount": job.budget_cap if job.budget_cap > 0 else job.total_amount,
                "pay_channel": job.pay_channel,
                "pay_url": job.pay_url,
                "alipay_scheme": job.alipay_scheme,
                "dest_label": job.dest_label,
            }
            raw_body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            headers = {"Content-Type": "application/json; charset=utf-8"}
            if webhook_secret:
                sig = hmac.new(webhook_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
                headers["X-PayBox-Signature"] = f"sha256={sig}"
            client = self._paybox_http_client or SESSION_POOL.get_httpx_client("paybox_webhook", timeout=8.0)
            try:
                resp = client.post(webhook_url, content=raw_body, headers=headers)
                data = {}
                try:
                    data = resp.json() if resp.content else {}
                except Exception:
                    data = {}
                if 200 <= resp.status_code < 300 and (not isinstance(data, dict) or data.get("ok", True)):
                    msg = str((data.get("message") if isinstance(data, dict) else "") or "已派发至硬件 PayBox 执行付款")
                    return "paybox_webhook", msg
                reason = str((data.get("error") or data.get("message") if isinstance(data, dict) else "") or f"HTTP {resp.status_code}")
                fallback_note = f"PayBox 未受理（{reason}），已自动回退微信付款"
            except Exception as exc:
                fallback_note = f"PayBox 连接异常（{exc}），已自动回退微信付款"

            self._push_payment_wechat(job, extra_prefix=f"【PayBox 自动回退】{fallback_note}\n")
            return "paybox_fallback_wechat", fallback_note

        self._push_payment_wechat(job)
        return "wechat_manual", "已推送至管理台/微信等待付款"

    def _push_payment_wechat(self, job: DirectBuyJob, *, extra_prefix: str = "") -> None:
        if self.notifier is None:
            return
        title = f"🛒 自营进货待付款：{job.source_goods_name[:22]} ×{job.quantity}（¥{job.total_amount or 0:g}）"
        lines = [
            f"{extra_prefix}平台：{job.platform}｜单号：{job.trade_no or '待回填'}",
            f"商品：{job.source_goods_name}（#{job.source_goods_id}）",
            f"计量：{job.quantity} 张 × ¥{job.unit_price or 0:g}" + (f" + 手续费 ¥{job.fee:g}" if job.fee > 0 else "") + f" = 实付 ¥{job.total_amount or 0:g}",
            f"付款后自动入库：{job.dest_label}",
        ]
        if job.pay_url:
            lines.append(f"直接付款链接：{job.pay_url}")
        self.notifier.emit(
            level=AlertLevel.INFO,
            category="DIRECT_BUY_PAY_REQUIRED",
            title=title,
            message="\n".join(lines),
            product_id=job.dest_product_id,
            request_id=job.job_id,
            upstream_id=job.platform,
        )

    # ---------------- 3. 绑定单号（链动）+ 幂等自动轮询提卡入库 ----------------

    def bind_trade_no_and_poll(self, job_id: str, trade_no: str) -> dict[str, Any]:
        """为链动进货单回填订单号 trade_no，并立即触发一次自动提卡与入库。"""
        jid = str(job_id or "").strip()
        tno = str(trade_no or "").strip()
        if not jid or not tno:
            return {"ok": False, "error": "进货单编号与平台订单号均不能为空"}
        job = self.store.get_direct_buy_job(jid)
        if job is None:
            return {"ok": False, "error": f"未找到进货单 {jid}"}
        if job.status not in (DirectBuyStatus.AWAITING_TRADE_NO, DirectBuyStatus.AWAITING_PAYMENT, DirectBuyStatus.EXPIRED):
            return {"ok": False, "error": f"当前进货单状态为 {job.status.value}，不可重复绑定单号"}
        self.store.update_direct_buy_job(
            jid,
            trade_no=tno,
            status=DirectBuyStatus.AWAITING_PAYMENT,
            error_msg="",
        )
        return self.poll_job(jid, force=True)

    def poll_job(self, job_id: str, *, force: bool = False, min_gap_seconds: float = 4.5) -> dict[str, Any]:
        """
        单笔进货单幂等查账 + 自动提卡 + 张数核验 + 自动入库（并发安全，带服务端最小查账冷却防双轮询叠加）。
        """
        jid = str(job_id or "").strip()
        if not jid:
            return {"ok": False, "error": "job_id 不能为空"}
        lock = self._get_job_lock(jid)
        with lock:
            job = self.store.get_direct_buy_job(jid)
            if job is None:
                return {"ok": False, "error": f"未找到进货单 {jid}"}

            if job.status in (DirectBuyStatus.COMPLETED, DirectBuyStatus.CANCELLED, DirectBuyStatus.FAILED):
                return {"ok": True, "job": self._serialize_job(job), "changed": False}

            if job.status == DirectBuyStatus.PARTIAL_AUDIT:
                return {"ok": True, "job": self._serialize_job(job), "changed": False}

            if job.status == DirectBuyStatus.AWAITING_TRADE_NO:
                return {"ok": True, "job": self._serialize_job(job), "changed": False}

            if job.status == DirectBuyStatus.EXPIRED:
                return {"ok": True, "job": self._serialize_job(job), "changed": False}

            # 生产态服务端单任务最小查账间隔保护（防止前端定时轮询 + 后台守护 + 用户连点叠加轰炸 order/status）
            now_mono = time.monotonic()
            if self._adapter_factory is None and not force:
                last_m = self._last_poll_mono.get(jid, 0.0)
                if last_m > 0 and (now_mono - last_m) < max(1.0, float(min_gap_seconds)):
                    return {
                        "ok": True,
                        "job": self._serialize_job(job),
                        "changed": False,
                        "throttled": True,
                    }
            if len(self._last_poll_mono) > 512:
                self._last_poll_mono.clear()
            self._last_poll_mono[jid] = now_mono

            # AWAITING_PAYMENT 分支：先查平台订单状态（即使刚过 TTL 也先查一次防刚付完误标过期）
            adapter = self._make_adapter(job.platform)
            paid = False
            closed = False
            cards: list[str] = []
            instruction = ""
            needs_unlock = False
            actual_total = job.total_amount

            if job.platform == "faka_16688":
                st_res = adapter.check_direct_order_status(job.trade_no, visitor_key=job.visitor_key)
                if not st_res.get("ok"):
                    return {
                        "ok": True,
                        "job": self._serialize_job(job),
                        "changed": False,
                        "poll_warning": st_res.get("error_msg") or "查询状态暂不可达",
                    }
                paid = bool(st_res.get("paid"))
                closed = bool(st_res.get("closed"))
                if paid:
                    det = adapter.fetch_direct_order_cards(job.trade_no, visitor_key=job.visitor_key)
                    if det.get("ok"):
                        cards = list(det.get("cards") or [])
                        instruction = str(det.get("instruction") or "")
                        needs_unlock = bool(det.get("needs_unlock"))
                        if det.get("total_amount") is not None:
                            actual_total = float(det["total_amount"])
                    else:
                        return {
                            "ok": True,
                            "job": self._serialize_job(job),
                            "changed": False,
                            "poll_warning": det.get("error_msg") or "已检测到付款，等待平台吐卡…",
                        }
            else:
                det = adapter.fetch_direct_order_cards(job.trade_no)
                paid = bool(det.get("paid"))
                closed = bool(det.get("closed"))
                cards = list(det.get("cards") or [])
                instruction = str(det.get("instruction") or "")
                if det.get("total_amount") is not None:
                    actual_total = float(det["total_amount"])

            if closed and not paid:
                updated = self.store.update_direct_buy_job(
                    jid,
                    status=DirectBuyStatus.CANCELLED,
                    error_msg="平台订单已关闭或退款",
                )
                return {"ok": True, "job": self._serialize_job(updated or job), "changed": True}

            if not paid:
                # 检查 TTL 超时自动收口，确保后台轮询资源有界
                created_utc = _ensure_utc(job.created_at) or utc_now()
                if (utc_now() - created_utc) > timedelta(minutes=max(1, int(job.ttl_minutes or 20))):
                    updated = self.store.update_direct_buy_job(
                        jid,
                        status=DirectBuyStatus.EXPIRED,
                        error_msg=f"超过 {job.ttl_minutes} 分钟未检测到付款，已自动停止轮询（如刚付款可手动重查）",
                    )
                    return {"ok": True, "job": self._serialize_job(updated or job), "changed": True}
                return {"ok": True, "job": self._serialize_job(job), "changed": False}

            # 已确认付款！
            if not cards:
                # 已付款但平台尚未吐卡（如 status=1 待发卡，或意外需要邮箱解锁）
                if needs_unlock:
                    updated = self.store.update_direct_buy_job(
                        jid,
                        status=DirectBuyStatus.PARTIAL_AUDIT,
                        paid_at=job.paid_at or utc_now(),
                        total_amount=actual_total,
                        error_msg=(
                            f"订单 {job.trade_no} 已确认付款，但平台未直接返回卡密（可能需要邮箱解锁或手工发货），"
                            "请前往平台查单页提取后导入。"
                        ),
                    )
                    return {"ok": True, "job": self._serialize_job(updated or job), "changed": True}
                return {
                    "ok": True,
                    "job": self._serialize_job(job),
                    "changed": False,
                    "poll_warning": "已确认付款，等待平台系统发卡中…",
                }

            # 关键容灾：先把已提取的真实卡密持久落库，再执行目标仓库灌入（宕机也绝不丢卡）
            count_mismatch = len(cards) != int(job.quantity)
            persisted = (
                self.store.update_direct_buy_job(
                    jid,
                    fetched_cards=cards,
                    fetched_instruction=instruction,
                    total_amount=actual_total,
                    count_mismatch=count_mismatch,
                    paid_at=job.paid_at or utc_now(),
                )
                or job
            )
            return self._finalize_destination_sync(persisted)

    def _finalize_destination_sync(self, job: DirectBuyJob) -> dict[str, Any]:
        """将已落库的 fetched_cards 幂等导入目标仓库，并核验张数与回执。"""
        cards = list(job.fetched_cards or [])
        if not cards:
            return {"ok": False, "error": "进货单尚未提取到任何卡密", "job": self._serialize_job(job)}

        if job.destination_synced:
            return {"ok": True, "job": self._serialize_job(job), "changed": False}

        sync_ok = False
        imported_cnt = 0
        sync_err = ""

        if job.dest_type == DirectBuyDestType.RECORD_ONLY:
            sync_ok = True
            imported_cnt = len(cards)
        elif job.dest_type == DirectBuyDestType.LOCAL_STOCK:
            try:
                added = self.store.add_local_stock(
                    job.dest_product_id,
                    cards,
                    batch_id=job.job_id,
                    note=f"自营直采 {job.platform}:{job.trade_no}",
                )
                # 自动确保该商品已绑定 local_stock 为 Priority=1（若尚未绑定）
                existing_bindings = self.store.list_source_bindings(product_id=job.dest_product_id)
                if not any(b.adapter_type == "local_stock" for b in existing_bindings):
                    self.store.upsert_source_binding(
                        ProductSourceBinding(
                            product_id=job.dest_product_id,
                            priority=1,
                            adapter_type="local_stock",
                            upstream_id="local",
                            remote_sku_id=job.dest_product_id,
                            max_cost=0.0,
                            cost_currency="CNY",
                            low_stock_threshold=3,
                            enabled=True,
                            note="自动绑定：优先消耗自营直采现卡",
                        )
                    )
                imported_cnt = int(added)
                sync_ok = imported_cnt == len(cards)
                if not sync_ok:
                    sync_err = f"自有现卡入库张数不匹配：期望 {len(cards)}，实入 {imported_cnt}"
            except Exception as exc:
                sync_err = f"导入独立站自有现卡池失败：{exc}"
        elif job.dest_type == DirectBuyDestType.CHANNEL_SHELF:
            aid, cfg = self._resolve_account(job.dest_account_id)
            if cfg is None:
                sync_err = f"未找到目标自营货架账号「{aid}」"
            else:
                try:
                    with self._make_channel_client(aid, cfg) as client:
                        goods = client.get_goods(job.dest_goods_id)
                        if goods.is_proxy:
                            sync_err = f"目标商品 #{job.dest_goods_id} 为代理铺货品，已安全拒绝写卡（卡密已完整保存在本单）"
                        else:
                            stock_before = goods.stock_count
                            push_res = client.add_cards(job.dest_goods_id, cards, remove_repeat=True, verify=True)
                            imp = push_res.imported_count
                            stock_after = push_res.available_stock
                            confirmed_cnt = imp is not None and imp >= len(cards)
                            confirmed_stk = (
                                imp is None
                                and stock_before is not None
                                and stock_after is not None
                                and stock_after >= stock_before + len(cards)
                            )
                            if confirmed_cnt or confirmed_stk:
                                sync_ok = True
                                imported_cnt = int(imp if imp is not None else len(cards))
                                READ_CACHE.invalidate_prefix(f"ch_inspect:{aid}:")
                            else:
                                imported_cnt = int(imp or 0)
                                sync_err = (
                                    f"自营货架灌卡回执未完全确认：实提 {len(cards)} 张，"
                                    f"回执导入 {imp if imp is not None else '未知'} 张，"
                                    f"货架库存 {stock_before} → {stock_after}"
                                )
                except Exception as exc:
                    sync_err = f"灌入自营货架失败（卡密已完整保存在进货单，修复登录后点重推即可）：{exc}"

        mismatch_note = (
            f"注意：下单计量 {job.quantity} 张，实提 {len(cards)} 张（张数不一致，请核对平台订单）"
            if job.count_mismatch
            else ""
        )
        final_err = "；".join(p for p in (sync_err, mismatch_note) if p)
        final_status = (
            DirectBuyStatus.COMPLETED
            if (sync_ok and not job.count_mismatch)
            else DirectBuyStatus.PARTIAL_AUDIT
        )

        updated = (
            self.store.update_direct_buy_job(
                job.job_id,
                status=final_status,
                imported_count=imported_cnt,
                destination_synced=sync_ok,
                error_msg=final_err,
                completed_at=utc_now() if final_status == DirectBuyStatus.COMPLETED else None,
            )
            or job
        )

        # 发送到账入库回执通知
        if self.notifier is not None:
            real_unit = (
                round(float(updated.total_amount) / len(cards), 3)
                if (updated.total_amount is not None and len(cards) > 0)
                else updated.unit_price
            )
            if final_status == DirectBuyStatus.COMPLETED:
                self.notifier.emit(
                    level=AlertLevel.INFO,
                    category="DIRECT_BUY_COMPLETED",
                    title=f"✅ 自营进货已自动入库：{updated.source_goods_name[:18]} ×{imported_cnt}",
                    message=(
                        f"订单 {updated.trade_no} 已确认到账并自动提卡入库 {imported_cnt} 张！\n"
                        f"实付总额：¥{updated.total_amount or 0:g}（折合单价 ¥{real_unit or 0:g}）\n"
                        f"入库去向：{updated.dest_label}"
                    ),
                    product_id=updated.dest_product_id,
                    request_id=updated.job_id,
                    upstream_id=updated.platform,
                )
            else:
                self.notifier.emit(
                    level=AlertLevel.WARNING,
                    category="DIRECT_BUY_AUDIT_NEEDED",
                    title=f"⚠️ 自营进货需核对：{updated.source_goods_name[:18]}（已存 {len(cards)} 张卡）",
                    message=f"订单 {updated.trade_no} 已付款并安全保存 {len(cards)} 张卡密，但需人工确认：{final_err}",
                    product_id=updated.dest_product_id,
                    request_id=updated.job_id,
                    upstream_id=updated.platform,
                )

        return {"ok": True, "job": self._serialize_job(updated), "changed": True}

    def retry_destination_sync(self, job_id: str) -> dict[str, Any]:
        """针对 PARTIAL_AUDIT 进货单重新执行目标仓入库（绝不重新下单扣款）。"""
        jid = str(job_id or "").strip()
        lock = self._get_job_lock(jid)
        with lock:
            job = self.store.get_direct_buy_job(jid)
            if job is None:
                return {"ok": False, "error": f"未找到进货单 {jid}"}
            if not job.fetched_cards:
                # 若此前是 paid 但缺卡，尝试重新拉一次卡
                if job.trade_no:
                    self.store.update_direct_buy_job(jid, status=DirectBuyStatus.AWAITING_PAYMENT, error_msg="")
                else:
                    return {"ok": False, "error": "该进货单无已提取卡密且无平台订单号"}
            else:
                if job.destination_synced:
                    # 仅因张数不符标 PARTIAL_AUDIT，管理员人工确认后直接结单
                    updated = self.store.update_direct_buy_job(
                        jid,
                        status=DirectBuyStatus.COMPLETED,
                        completed_at=utc_now(),
                        error_msg=f"{job.error_msg}（已人工核对确认）".strip(),
                    )
                    return {"ok": True, "job": self._serialize_job(updated or job), "message": "已确认并完结进货单"}
                return self._finalize_destination_sync(job)
        return self.poll_job(jid)

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        """取消未付款的进货单（已入库或已提取卡密的单据严禁取消）。"""
        jid = str(job_id or "").strip()
        lock = self._get_job_lock(jid)
        with lock:
            job = self.store.get_direct_buy_job(jid)
            if job is None:
                return {"ok": False, "error": f"未找到进货单 {jid}"}
            if job.status not in (DirectBuyStatus.AWAITING_PAYMENT, DirectBuyStatus.AWAITING_TRADE_NO, DirectBuyStatus.EXPIRED):
                return {"ok": False, "error": f"状态为 {job.status.value} 的进货单不可取消"}
            updated = self.store.update_direct_buy_job(
                jid,
                status=DirectBuyStatus.CANCELLED,
                error_msg="已手动取消",
            )
            return {"ok": True, "job": self._serialize_job(updated or job), "message": "已取消该待付进货单"}

    def poll_all_pending_jobs(self, *, min_poll_gap_seconds: float = 12.0) -> dict[str, Any]:
        """供后台守护线程定期扫描全部待付款进货单并自动提卡入库（无待付单零请求，刚被前端查过的单自动跳过防重复）。"""
        pending = self.store.list_direct_buy_jobs(status=DirectBuyStatus.AWAITING_PAYMENT.value, limit=30)
        if not pending:
            return {"checked": 0, "completed": 0, "expired": 0, "audit": 0}
        completed = 0
        expired = 0
        audit = 0
        for job in pending:
            try:
                res = self.poll_job(job.job_id, force=False, min_gap_seconds=min_poll_gap_seconds)
                st = str((res.get("job") or {}).get("status") or "")
                if st == DirectBuyStatus.COMPLETED.value:
                    completed += 1
                elif st == DirectBuyStatus.EXPIRED.value:
                    expired += 1
                elif st == DirectBuyStatus.PARTIAL_AUDIT.value:
                    audit += 1
            except Exception as exc:
                logger.warning("[direct_buy] 轮询进货单 %s 异常: %s", job.job_id, exc)
        return {"checked": len(pending), "completed": completed, "expired": expired, "audit": audit}

    # ---------------- 4. 自动计量低水位补货规则 ----------------

    def save_refill_rule(self, body: Mapping[str, Any]) -> tuple[bool, str, Optional[dict[str, Any]]]:
        plat, gid = detect_direct_buy_platform(
            str(body.get("source_goods_id") or ""),
            str(body.get("source_platform") or ""),
        )
        if plat not in ("faka_16688", "ldxp") or not gid:
            return False, "请填写有效的 16688 或链动货源链接/编号", None
        try:
            dest_type = DirectBuyDestType(str(body.get("dest_type") or DirectBuyDestType.LOCAL_STOCK.value).strip().upper())
        except ValueError:
            return False, "入库去向无效", None
        if dest_type == DirectBuyDestType.RECORD_ONLY:
            return False, "自动低库存补货规则必须绑定「独立站自有现卡池」或「自营货架」以计量水位", None

        dest_pid = str(body.get("dest_product_id") or "").strip()
        dest_aid = str(body.get("dest_account_id") or "").strip()
        dest_gid = str(body.get("dest_goods_id") or "").strip()
        if dest_type == DirectBuyDestType.LOCAL_STOCK and not dest_pid:
            return False, "请选择要监控库存水位的本店商品", None
        if dest_type == DirectBuyDestType.CHANNEL_SHELF and (not dest_aid or not dest_gid):
            return False, "请选择要监控库存水位的自营收款账号与商品", None

        rid = str(body.get("rule_id") or "").strip()
        existing = self.store.get_auto_refill_rule(rid) if rid else None
        dest_label = self._resolve_dest_label(
            dest_type,
            dest_product_id=dest_pid,
            dest_account_id=dest_aid,
            dest_goods_id=dest_gid,
            explicit_label=str(body.get("dest_label") or ""),
        )
        rule = AutoRefillRule(
            rule_id=rid or new_id("rfl"),
            name=str(body.get("name") or "").strip() or f"{dest_label} 自动补货",
            enabled=bool(body.get("enabled", True)),
            source_platform=plat,
            source_goods_id=gid,
            source_goods_name=str(body.get("source_goods_name") or (existing.source_goods_name if existing else "") or gid).strip(),
            dest_type=dest_type,
            dest_product_id=dest_pid,
            dest_account_id=dest_aid,
            dest_goods_id=dest_gid,
            dest_label=dest_label,
            min_stock=max(0, min(5000, int(body.get("min_stock") if body.get("min_stock") is not None else 5))),
            refill_qty=max(1, min(200, int(body.get("refill_qty") or 10))),
            max_unit_cost=max(0.0, float(body.get("max_unit_cost") or 0.0)),
            budget_cap=max(0.0, float(body.get("budget_cap") or 0.0)),
            contact_email=str(body.get("contact_email") or "").strip(),
            pay_channel=str(body.get("pay_channel") or "alipay").strip().lower() or "alipay",
            last_stock_seen=existing.last_stock_seen if existing else None,
            last_checked_at=existing.last_checked_at if existing else None,
            last_triggered_at=existing.last_triggered_at if existing else None,
            last_job_id=existing.last_job_id if existing else "",
            last_note=existing.last_note if existing else "",
            created_at=existing.created_at if existing else utc_now(),
        )
        saved = self.store.upsert_auto_refill_rule(rule)
        return True, "自动计量补货规则已保存", saved.model_dump(mode="json")

    def delete_refill_rule(self, rule_id: str) -> tuple[bool, str]:
        ok = self.store.delete_auto_refill_rule(str(rule_id or "").strip())
        return (True, "已删除补货规则") if ok else (False, "未找到该补货规则")

    def _measure_rule_stock(
        self,
        rule: AutoRefillRule,
        *,
        prefetched_shelf: Optional[dict[tuple[str, str], Any]] = None,
    ) -> tuple[Optional[int], str]:
        if rule.dest_type == DirectBuyDestType.LOCAL_STOCK:
            return self.store.count_local_stock(rule.dest_product_id), ""
        if rule.dest_type == DirectBuyDestType.CHANNEL_SHELF:
            if prefetched_shelf is not None:
                cached_g = prefetched_shelf.get((rule.dest_account_id, str(rule.dest_goods_id or "").strip()))
                if cached_g is not None:
                    if getattr(cached_g, "is_proxy", False):
                        return None, "目标商品为代理铺货品，禁止计量补卡"
                    return getattr(cached_g, "stock_count", None), ""
            aid, cfg = self._resolve_account(rule.dest_account_id)
            if cfg is None:
                return None, f"账号 {aid} 不存在"
            if not (str(cfg.get("token") or "").strip() or str(cfg.get("cookie") or "").strip()):
                return None, f"账号 {cfg.get('alias') or aid} 未登录"
            try:
                with self._make_channel_client(aid, cfg) as client:
                    g = client.get_goods(rule.dest_goods_id)
                    if g.is_proxy:
                        return None, "目标商品为代理铺货品，禁止计量补卡"
                    return g.stock_count, ""
            except Exception as exc:
                return None, f"读取自营货架库存失败：{exc}"
        return None, "规则未绑定可计量库存"

    def evaluate_refill_rules(self) -> dict[str, Any]:
        """扫描所有启用的低水位补货规则：同账号多条货架规则合并 1 次 list_goods 减少出口 IP 请求量。"""
        rules = self.store.list_auto_refill_rules(enabled_only=True)
        checked = 0
        triggered = 0
        skipped_active = 0
        blocked = 0
        details: list[dict[str, Any]] = []

        # 保护出口 IP：同一收款账号挂载 ≥2 条线上货架规则时，用 1 次 list_goods(page_size=100) 合并读取库存，避免 N 次逐品请求
        shelf_counts: dict[str, int] = {}
        for r in rules:
            if r.dest_type == DirectBuyDestType.CHANNEL_SHELF and r.dest_account_id:
                shelf_counts[r.dest_account_id] = shelf_counts.get(r.dest_account_id, 0) + 1
        prefetched_shelf: dict[tuple[str, str], Any] = {}
        for aid, cnt in shelf_counts.items():
            if cnt < 2:
                continue
            _, cfg = self._resolve_account(aid)
            if cfg is None or not (str(cfg.get("token") or "").strip() or str(cfg.get("cookie") or "").strip()):
                continue
            try:
                with self._make_channel_client(aid, cfg) as client:
                    _, goods_list = client.list_goods(page=1, page_size=100)
                    for g in goods_list:
                        gid = str(getattr(g, "goods_id", "") or "").strip()
                        if gid:
                            prefetched_shelf[(aid, gid)] = g
            except Exception:
                continue

        for rule in rules:
            checked += 1
            now = utc_now()
            cur_stock, err = self._measure_rule_stock(rule, prefetched_shelf=prefetched_shelf)
            if cur_stock is None:
                rule.last_checked_at = now
                rule.last_note = f"跳过：{err}"
                self.store.upsert_auto_refill_rule(rule)
                details.append({"rule_id": rule.rule_id, "name": rule.name, "action": "error", "note": err})
                continue

            rule.last_stock_seen = cur_stock
            rule.last_checked_at = now

            if cur_stock > rule.min_stock:
                rule.last_note = f"库存充足（现存 {cur_stock} > 警戒 {rule.min_stock}）"
                self.store.upsert_auto_refill_rule(rule)
                details.append({"rule_id": rule.rule_id, "name": rule.name, "action": "sufficient", "stock": cur_stock})
                continue

            # 严格防重复建单：同规则只要已有待付款或待回填单号任务，绝不重复建单
            active_jobs = self.store.list_direct_buy_jobs(
                status=f"{DirectBuyStatus.AWAITING_PAYMENT.value},{DirectBuyStatus.AWAITING_TRADE_NO.value}",
                rule_id=rule.rule_id,
                limit=5,
            )
            if active_jobs:
                skipped_active += 1
                rule.last_note = f"余量 {cur_stock}，已有待付进货单 {active_jobs[0].trade_no or active_jobs[0].job_id} 处理中"
                self.store.upsert_auto_refill_rule(rule)
                details.append({"rule_id": rule.rule_id, "name": rule.name, "action": "already_pending", "job_id": active_jobs[0].job_id})
                continue

            res = self.create_direct_buy_job(
                platform=rule.source_platform,
                source_goods_id=rule.source_goods_id,
                quantity=rule.refill_qty,
                max_unit_cost=rule.max_unit_cost,
                budget_cap=rule.budget_cap,
                contact_email=rule.contact_email,
                pay_channel=rule.pay_channel,
                dest_type=rule.dest_type.value,
                dest_product_id=rule.dest_product_id,
                dest_account_id=rule.dest_account_id,
                dest_goods_id=rule.dest_goods_id,
                dest_label=rule.dest_label,
                rule_id=rule.rule_id,
            )
            if res.get("ok"):
                triggered += 1
                job_info = res["job"]
                rule.last_triggered_at = now
                rule.last_job_id = str(job_info.get("job_id") or "")
                rule.last_note = f"余量 {cur_stock} ≤ {rule.min_stock}，已自动建单 ×{rule.refill_qty}（单号 {job_info.get('trade_no') or job_info.get('job_id')}）"
                self.store.upsert_auto_refill_rule(rule)
                details.append({"rule_id": rule.rule_id, "name": rule.name, "action": "triggered", "job_id": rule.last_job_id})
            else:
                blocked += 1
                reason = str(res.get("error") or "建单被拦截")
                rule.last_note = f"触发补货被拦截：{reason}"
                self.store.upsert_auto_refill_rule(rule)
                if self.notifier is not None:
                    self.notifier.emit(
                        level=AlertLevel.WARNING,
                        category="AUTO_REFILL_BLOCKED",
                        title=f"⚠️ 自动计量补货被风控拦截：{rule.name}",
                        message=f"当前余量 {cur_stock} ≤ {rule.min_stock}，但自动建单未通过风控校验：{reason}",
                        product_id=rule.dest_product_id,
                        upstream_id=rule.source_platform,
                    )
                details.append({"rule_id": rule.rule_id, "name": rule.name, "action": "blocked", "note": reason})

        return {
            "ok": True,
            "checked": checked,
            "triggered": triggered,
            "skipped_active": skipped_active,
            "blocked": blocked,
            "details": details,
        }

    # ---------------- 5. 计量总览与序列化 ----------------

    @staticmethod
    def _serialize_job(job: DirectBuyJob) -> dict[str, Any]:
        d = job.model_dump(mode="json")
        d["fetched_count"] = len(job.fetched_cards or [])
        return d

    def get_overview(self, *, limit: int = 60) -> dict[str, Any]:
        jobs = self.store.list_direct_buy_jobs(limit=max(1, min(200, int(limit or 60))))
        rules = self.store.list_auto_refill_rules()
        cfg = load_fulfillment_config()

        pending_cnt = 0
        audit_cnt = 0
        completed_cnt = 0
        total_cards_bought = 0
        total_spent = 0.0
        for j in jobs:
            if j.status in (DirectBuyStatus.AWAITING_PAYMENT, DirectBuyStatus.AWAITING_TRADE_NO):
                pending_cnt += 1
            elif j.status == DirectBuyStatus.PARTIAL_AUDIT:
                audit_cnt += 1
                total_cards_bought += len(j.fetched_cards or [])
                if j.total_amount is not None:
                    total_spent += float(j.total_amount)
            elif j.status == DirectBuyStatus.COMPLETED:
                completed_cnt += 1
                total_cards_bought += int(j.imported_count or len(j.fetched_cards or []))
                if j.total_amount is not None:
                    total_spent += float(j.total_amount)

        avg_unit = round(total_spent / total_cards_bought, 3) if total_cards_bought > 0 else None
        return {
            "ok": True,
            "stats": {
                "pending_payment_count": pending_cnt,
                "audit_count": audit_cnt,
                "completed_count": completed_cnt,
                "total_cards_bought": total_cards_bought,
                "total_spent": round(total_spent, 2),
                "avg_unit_cost": avg_unit,
                "enabled_rules_count": sum(1 for r in rules if r.enabled),
            },
            "jobs": [self._serialize_job(j) for j in jobs],
            "rules": [r.model_dump(mode="json") for r in rules],
            "default_buyer_email": str(cfg.get("default_buyer_email") or "").strip(),
            "paybox_configured": bool(str(cfg.get("paybox_webhook_url") or "").strip()),
        }
