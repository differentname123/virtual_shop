# -*- coding: utf-8 -*-
"""模块 2：提货密钥生成、原子提货状态机与人工履约兜底服务（完全不感知上游货源数量与细节）。"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import quote as url_quote

from catalog.store import ItemStoreProtocol
from channels.base import generate_redeem_codes
from core.config_loader import load_fulfillment_config
from fulfillment.adapters.faka_16688 import extract_16688_goods_no
from fulfillment.adapters.ldxp import extract_ldxp_goods_key
from fulfillment.notify import AlertNotifier
from fulfillment.procurement import ProcurementEngine
from fulfillment.schema import (
    AlertLevel,
    FulfillmentStatus,
    KeyStatus,
    RedeemKey,
)
from fulfillment.store import FulfillmentStoreProtocol


def normalize_key_code(raw: str) -> str:
    """统一清理买家粘贴密钥时可能带入的首尾空白与大小写差异。"""
    text = str(raw or "").strip()
    # 兼容买家直接把整条提货链接粘进输入框的情况（提取 ?k=... 参数）
    if "k=" in text and ("http://" in text.lower() or "https://" in text.lower() or "/get?" in text.lower()):
        part = text.split("k=", 1)[1]
        text = part.split("&", 1)[0].split("#", 1)[0].strip()
    return text.upper()


def render_action_url(template: str, secret: str) -> str:
    """将交付后的卡密安全 URL 编码注入可选工具页跳转模板（普通商品留空则不返回）。"""
    tpl = str(template or "").strip()
    if not tpl or not tpl.lower().startswith(("http://", "https://")):
        return ""
    cleaned_secret = str(secret or "").strip()
    if "{secret}" in tpl:
        if not cleaned_secret:
            return ""
        return tpl.replace("{secret}", url_quote(cleaned_secret, safe=""))
    return tpl


def _lookup_catalog_item(item_store: Any, slug: str) -> Any:
    """履约层按 slug 查商品：优先查含草稿/已下架记录，避免商品下架后阻塞已购密钥提货。"""
    if hasattr(item_store, "get_any_by_slug"):
        return item_store.get_any_by_slug(slug)
    return item_store.get_by_slug(slug)


class RedeemService:
    """
    提货密钥状态机服务。
    职责边界：
    - 生成随机高熵密钥并在入库时 1 对 1 绑定商品 slug；
    - 买家提货时保证并发原子锁（严格 1 密钥 = 1 件，绝不重复出货）；
    - 自动商品只调用单一入口 procurement.fulfill(product_id, request_id=key_code)；
    - 预定/人工商品切入 PENDING_MANUAL 并触发提醒，人工录入后切为 DELIVERED；
    - 买家刷新已交付密钥永远幂等回显同一份卡密，不触发二次采购。
    """

    def __init__(
        self,
        store: FulfillmentStoreProtocol,
        item_store: ItemStoreProtocol,
        procurement: ProcurementEngine,
        *,
        notifier: Optional[AlertNotifier] = None,
    ) -> None:
        self.store = store
        self.item_store = item_store
        self.procurement = procurement
        self.notifier = notifier or AlertNotifier(store)

    def generate_keys(
        self,
        product_id: str,
        count: int,
        *,
        channel: str = "",
        batch_id: str = "",
        base_redeem_url: str = "",
    ) -> dict[str, Any]:
        """批量生成纯随机高熵提货密钥并 1 对 1 绑定指定商品 slug。"""
        pid = str(product_id or "").strip()
        if not pid:
            raise ValueError("product_id 不能为空")
        item = _lookup_catalog_item(self.item_store, pid)
        if item is None:
            raise ValueError(f"商品不存在: {pid}（请先在商品库中创建后再生成密钥）")
        if item.fulfill_mode == "direct":
            raise ValueError(
                f"商品「{item.title}」已设为「平台直发」模式：收款平台直接向买家发卡或工具入口，无需生成提货密"
            )

        qty = int(count)
        if qty < 1 or qty > 2000:
            raise ValueError("单批生成密钥数量必须在 1～2000 之间")

        resolved_batch = str(batch_id or "").strip() or datetime.now(timezone.utc).strftime("B%Y%m%d%H%M%S")
        # 5x5=25 位无歧义 Base32（~125 bit 熵），不含任何商品或批次特征，不可枚举猜测
        codes = generate_redeem_codes(qty, prefix="", groups=5, group_len=5)
        keys = [
            RedeemKey(
                key_code=code,
                product_id=pid,
                status=KeyStatus.UNUSED,
                channel=str(channel or "").strip(),
                batch_id=resolved_batch,
            )
            for code in codes
        ]
        inserted = self.store.insert_keys(keys)

        base_url = str(base_redeem_url or load_fulfillment_config().get("redeem_base_url") or "").strip().rstrip("/")
        export_lines = [
            f"{base_url}/get?k={code}" if base_url else code
            for code in codes
        ]
        return {
            "product_id": pid,
            "product_title": item.title,
            "batch_id": resolved_batch,
            "channel": str(channel or "").strip(),
            "count": inserted,
            "codes": codes,
            "export_lines": export_lines,
        }

    def _try_heal_locked_key(self, key: RedeemKey) -> RedeemKey:
        """宕机自愈：若 LOCKED 密钥在采购表中已有 SUCCESS 记录，自动补齐 DELIVERED 状态。"""
        if key.status != KeyStatus.LOCKED:
            return key
        prior = self.store.get_latest_success_order(key.key_code)
        if prior is not None and prior.display_text:
            healed = self.store.mark_key_delivered(
                key.key_code,
                delivery_payload=prior.display_text,
                fulfillment_order_id=prior.order_id,
                note="系统检测到已落库的成功采购单，已自动补全交付",
            )
            if healed is not None:
                return healed
        return key

    def preview_key(self, raw_key_code: str) -> dict[str, Any]:
        """只读预检密钥：展示商品名称、提货状态或需填写的预定表单字段（绝不触发采购，不暴露任何内部成本/上游信息）。"""
        code = normalize_key_code(raw_key_code)
        if not code:
            return {"ok": False, "code": "KEY_EMPTY", "message": "请输入您的提货密钥"}

        key = self.store.get_key(code)
        if key is None:
            return {"ok": False, "code": "KEY_NOT_FOUND", "message": "密钥不存在或格式有误，请核对后重试"}

        key = self._try_heal_locked_key(key)
        item = _lookup_catalog_item(self.item_store, key.product_id)
        product_title = item.title if item else key.product_id
        fulfill_mode = item.fulfill_mode if item else "auto"
        required_inputs = list(item.required_inputs) if item else []

        base_resp: dict[str, Any] = {
            "ok": True,
            "key_code": key.key_code,
            "status": key.status.value,
            "product_title": product_title,
            "fulfill_mode": fulfill_mode,
            "required_inputs": required_inputs,
        }

        if key.status == KeyStatus.DELIVERED:
            delivery_note = str(getattr(item, "delivery_note", "") or "").strip() if item else ""
            action_url = render_action_url(getattr(item, "action_url_template", "") if item else "", key.delivery_payload)
            base_resp.update(
                {
                    "can_redeem": False,
                    "delivery_payload": key.delivery_payload,
                    "delivery_note": delivery_note,
                    "action_url": action_url,
                    "redeemed_at": key.redeemed_at.isoformat() if key.redeemed_at else "",
                    "message": "该密钥已完成提货，以下为您之前领取的商品内容：",
                }
            )
            return base_resp

        if key.status == KeyStatus.VOIDED:
            base_resp.update(
                {
                    "ok": False,
                    "code": "KEY_VOIDED",
                    "can_redeem": False,
                    "message": "该密钥已作废，无法使用；如有疑问请联系卖家。",
                }
            )
            return base_resp

        if key.status == KeyStatus.PENDING_MANUAL:
            base_resp.update(
                {
                    "can_redeem": False,
                    "message": "您的订单已提交登记，当前正在人工处理中；完成后刷新本页即可领取结果。",
                }
            )
            return base_resp

        if key.status == KeyStatus.LOCKED:
            base_resp.update(
                {
                    "can_redeem": False,
                    "message": "系统正在为您出货中，请等待 10 秒后刷新查看，无需重复提交。",
                }
            )
            return base_resp

        # UNUSED
        base_resp.update(
            {
                "can_redeem": True,
                "message": (
                    "该商品需人工/预定处理，请填写以下信息后提交登记。"
                    if fulfill_mode == "manual"
                    else "密钥校验有效，点击下方按钮立即提货。"
                ),
            }
        )
        return base_resp

    def redeem_key(
        self,
        raw_key_code: str,
        *,
        client_ip: str = "",
        buyer_input: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """执行买家提货核心状态机（原子并发锁 + 幂等回显 + 安全回滚）。"""
        code = normalize_key_code(raw_key_code)
        if not code:
            return {"ok": False, "code": "KEY_EMPTY", "message": "请输入您的提货密钥"}

        existing = self.store.get_key(code)
        if existing is None:
            return {"ok": False, "code": "KEY_NOT_FOUND", "message": "密钥不存在或格式有误，请核对后重试"}

        existing = self._try_heal_locked_key(existing)
        item = _lookup_catalog_item(self.item_store, existing.product_id)
        product_title = item.title if item else existing.product_id

        # 已交付 / 已作废 / 人工处理中 / 处理中：直接幂等响应，绝不触发采购
        delivery_note = str(getattr(item, "delivery_note", "") or "").strip() if item else ""
        action_tpl = str(getattr(item, "action_url_template", "") or "").strip() if item else ""

        if existing.status == KeyStatus.DELIVERED:
            return {
                "ok": True,
                "status": KeyStatus.DELIVERED.value,
                "product_title": product_title,
                "delivery_payload": existing.delivery_payload,
                "delivery_note": delivery_note,
                "action_url": render_action_url(action_tpl, existing.delivery_payload),
                "redeemed_at": existing.redeemed_at.isoformat() if existing.redeemed_at else "",
                "message": "提货成功（已为您原样展示此前领取的商品内容）",
            }
        if existing.status == KeyStatus.VOIDED:
            return {
                "ok": False,
                "code": "KEY_VOIDED",
                "status": KeyStatus.VOIDED.value,
                "product_title": product_title,
                "message": "该密钥已作废，无法提货；如有疑问请联系卖家。",
            }
        if existing.status == KeyStatus.PENDING_MANUAL:
            return {
                "ok": True,
                "status": KeyStatus.PENDING_MANUAL.value,
                "product_title": product_title,
                "message": "您的预定信息已登记，正在人工处理中；完成后刷新本页即可查看交付结果。",
            }
        if existing.status == KeyStatus.LOCKED:
            return {
                "ok": True,
                "status": KeyStatus.LOCKED.value,
                "product_title": product_title,
                "message": "正在为您出货中，请等待 10 秒后刷新查看，请勿重复提交。",
            }

        if item is None:
            return {
                "ok": False,
                "code": "PRODUCT_MISSING",
                "message": "该密钥关联的商品已下线，请联系客服处理。",
            }

        # 校验必填表单字段（若有）—— 校验不通过时不加锁，允许买家补全后重新提交
        cleaned_input: dict[str, str] = {}
        if isinstance(buyer_input, dict):
            for k, v in buyer_input.items():
                ks = str(k or "").strip()
                vs = str(v or "").strip()
                if ks and vs:
                    cleaned_input[ks] = vs

        missing_fields = [f for f in item.required_inputs if not cleaned_input.get(f)]
        if missing_fields:
            return {
                "ok": False,
                "code": "MISSING_INPUT",
                "status": KeyStatus.UNUSED.value,
                "product_title": product_title,
                "required_inputs": list(item.required_inputs),
                "missing_fields": missing_fields,
                "message": f"请填写必填信息后再提货：{', '.join(missing_fields)}",
            }

        # 关键一步：数据库层单文档原子抢锁（UNUSED -> LOCKED）
        locked = self.store.lock_key_for_redeem(
            code,
            redeem_ip=client_ip,
            buyer_input=cleaned_input,
        )
        if locked is None:
            # 并发竞争落败：读取最新状态并温和返回，绝不触发第二次采购
            latest = self.store.get_key(code)
            if latest is not None:
                latest = self._try_heal_locked_key(latest)
                if latest.status == KeyStatus.DELIVERED:
                    return {
                        "ok": True,
                        "status": KeyStatus.DELIVERED.value,
                        "product_title": product_title,
                        "delivery_payload": latest.delivery_payload,
                        "delivery_note": delivery_note,
                        "action_url": render_action_url(action_tpl, latest.delivery_payload),
                        "message": "提货成功",
                    }
                if latest.status == KeyStatus.PENDING_MANUAL:
                    return {
                        "ok": True,
                        "status": KeyStatus.PENDING_MANUAL.value,
                        "product_title": product_title,
                        "message": "您的订单已登记，正在人工处理中。",
                    }
                if latest.status == KeyStatus.VOIDED:
                    return {
                        "ok": False,
                        "code": "KEY_VOIDED",
                        "status": KeyStatus.VOIDED.value,
                        "message": "该密钥已作废。",
                    }
            return {
                "ok": True,
                "status": KeyStatus.LOCKED.value,
                "product_title": product_title,
                "message": "正在为您出货中，请等待 10 秒后刷新查看。",
            }

        # 分支 0：若商品已切为平台直发模式，禁止盲目向第三方上游采购（Fail-Closed 退锁并明确提示）
        if item.fulfill_mode == "direct":
            self.store.reset_locked_key_to_unused(code, note="商品为平台直发模式，无需中转采购")
            return {
                "ok": False,
                "code": "DIRECT_MODE_PRODUCT",
                "status": KeyStatus.UNUSED.value,
                "product_title": product_title,
                "message": "该商品采用平台直发模式，请直接查看订单内已发卡密或联系卖家处理。",
            }

        # 分支 1：需预定 / 人工处理商品
        if item.fulfill_mode == "manual":
            self.store.mark_key_pending_manual(code, buyer_input=cleaned_input)
            retail_links = self._build_retail_assist_links(item.slug)
            link_hint = f"\n参考零售采买直达：{' | '.join(retail_links)}" if retail_links else ""
            self.notifier.emit(
                level=AlertLevel.INFO,
                category="MANUAL_ORDER_PENDING",
                title=f"新的人工预定单待处理：{item.title}",
                message=(
                    f"密钥 {code} 已提交预定信息 {cleaned_input or '（无附加字段）'}，"
                    f"请尽快采买并在工作台录入发货结果。{link_hint}"
                ),
                product_id=item.slug,
                request_id=code,
                details={"buyer_input": cleaned_input, "retail_links": retail_links},
            )
            return {
                "ok": True,
                "status": KeyStatus.PENDING_MANUAL.value,
                "product_title": product_title,
                "message": "您的预定需求已登记成功，人工处理完成后本页将自动更新交付结果。",
            }

        # 分支 2：自动出货商品 —— 模块 2 只调用单一采购入口，不关心上游细节
        fulfillment = self.procurement.fulfill(
            product_id=item.slug,
            request_id=code,
            buyer_input=cleaned_input,
        )

        if fulfillment.status == FulfillmentStatus.SUCCESS:
            self.store.mark_key_delivered(
                code,
                delivery_payload=fulfillment.display_text,
                fulfillment_order_id=fulfillment.order_id,
            )
            return {
                "ok": True,
                "status": KeyStatus.DELIVERED.value,
                "product_title": product_title,
                "delivery_payload": fulfillment.display_text,
                "delivery_note": delivery_note,
                "action_url": render_action_url(action_tpl, fulfillment.display_text),
                "message": "提货成功，请妥善保存以下商品信息（刷新本页仍可随时找回）：",
            }

        if fulfillment.status == FulfillmentStatus.PENDING_CHECK:
            # 严禁回滚为 UNUSED！保持 LOCKED 等运营核查上游订单，彻底杜绝双花
            return {
                "ok": True,
                "status": KeyStatus.LOCKED.value,
                "pending_check": True,
                "product_title": product_title,
                "message": "出货通道正在核对结果，预计稍后完成；请勿重复购买，请等待 1 分钟后刷新本页或联系客服。",
            }

        # UNAVAILABLE（所有货源 100% 确定未扣款）：安全回滚为 UNUSED，让买家稍后可凭原密钥再试
        self.store.unlock_key_to_unused(
            code,
            expected_status=KeyStatus.LOCKED.value,
            note="自动采购暂缺货，已安全回滚为未使用",
        )
        return {
            "ok": False,
            "code": "TEMP_UNAVAILABLE",
            "status": KeyStatus.UNUSED.value,
            "product_title": product_title,
            "message": "当前货源暂时缺货，您的密钥仍然有效且未被消耗，请稍后再试或联系客服。",
        }

    # ---------------- 运营管理动作 ----------------

    def void_key(
        self,
        raw_key_code: str,
        *,
        reason: str = "",
        allow_pending_manual: bool = True,
    ) -> tuple[bool, str, Optional[RedeemKey]]:
        """
        原子作废尚未出货的密钥（UNUSED 或 PENDING_MANUAL，用于防平台恶意退款与人工单退款取消）；
        LOCKED（须先查上游防双花）与 DELIVERED（已交付留证）严禁作废。
        """
        code = normalize_key_code(raw_key_code)
        updated = self.store.void_key_atomic(
            code,
            note=reason or "运营作废",
            allow_pending_manual=allow_pending_manual,
        )
        if updated is not None:
            return True, f"密钥 {code} 已安全作废（买家将无法再提货）", updated

        current = self.store.get_key(code)
        if current is None:
            return False, f"密钥 {code} 不存在", None
        if current.status == KeyStatus.DELIVERED:
            return (
                False,
                f"密钥 {code} 已于 {current.redeemed_at.isoformat() if current.redeemed_at else ''} 完成提货，不可作废（可作防恶意退款凭据）",
                current,
            )
        if current.status == KeyStatus.LOCKED:
            return (
                False,
                f"密钥 {code} 正在核查上游出货状态（LOCKED），请先点击「向上游查单核实」拿到确凿结论后再决定作废或交付",
                current,
            )
        return False, f"密钥 {code} 当前状态为 {current.status.value}，无法直接作废", current

    def complete_manual_key(
        self,
        raw_key_code: str,
        delivery_payload: str,
        *,
        note: str = "",
    ) -> tuple[bool, str, Optional[RedeemKey]]:
        """人工回填卡密/交付文本，将 PENDING_MANUAL 或 LOCKED 的密钥完结为 DELIVERED。"""
        code = normalize_key_code(raw_key_code)
        payload = str(delivery_payload or "").strip()
        if not payload:
            return False, "交付内容不能为空", None
        updated = self.store.mark_key_delivered(code, delivery_payload=payload, note=note or "人工交付")
        if updated is not None:
            return True, f"密钥 {code} 已完成人工交付，买家刷新提货页即可看到结果", updated
        current = self.store.get_key(code)
        if current is None:
            return False, f"密钥 {code} 不存在", None
        return False, f"密钥 {code} 当前状态为 {current.status.value}，仅 PENDING_MANUAL 或 LOCKED 允许人工交付", current

    def reconcile_locked_key(
        self,
        raw_key_code: str,
        *,
        auto_unlock_if_confirmed: bool = False,
    ) -> dict[str, Any]:
        """
        对处于 LOCKED 的悬单向上游真实查单核实（核心原则：拿确凿结果，绝不拍脑袋猜）：
        - 若上游确凿已出货 -> 自动落库并完结 DELIVERED（买家提货页即刻刷出卡密）；
        - 若上游确凿未扣款 -> 可选自动安全解锁回 UNUSED；
        - 若上游仍不明 -> 保持 LOCKED 并返回上游单号 / 18 位 request_no 供精准人工核对。
        """
        code = normalize_key_code(raw_key_code)
        current = self.store.get_key(code)
        if current is None:
            return {"ok": False, "verdict": "NOT_FOUND", "status": "", "message": f"密钥 {code} 不存在"}
        if current.status != KeyStatus.LOCKED:
            return {
                "ok": True,
                "verdict": "NOT_LOCKED",
                "status": current.status.value,
                "message": f"密钥 {code} 当前状态为 {current.status.value}，无需查单核实",
            }

        recon = self.procurement.reconcile_request(code)
        verdict = str(recon.get("verdict") or "STILL_AMBIGUOUS")

        if verdict == "HEALED_DELIVERED":
            healed = self.store.mark_key_delivered(
                code,
                delivery_payload=str(recon.get("display_text") or ""),
                fulfillment_order_id=str(recon.get("order_id") or ""),
                note=f"上游查单自愈交付（{recon.get('upstream_id') or ''}）",
            )
            return {
                "ok": True,
                "verdict": "HEALED_DELIVERED",
                "healed": True,
                "unlocked": False,
                "status": healed.status.value if healed else KeyStatus.DELIVERED.value,
                "delivery_payload": healed.delivery_payload if healed else str(recon.get("display_text") or ""),
                "upstream_order_id": str(recon.get("upstream_order_id") or ""),
                "message": str(recon.get("message") or "上游查单确认已出货，已自动补全交付"),
            }

        if verdict == "CONFIRMED_NOT_CHARGED":
            if auto_unlock_if_confirmed:
                unlocked = self.store.unlock_key_to_unused(
                    code,
                    expected_status=KeyStatus.LOCKED.value,
                    note="上游查单确凿证实未扣款，已自动安全解锁",
                )
                return {
                    "ok": True,
                    "verdict": "CONFIRMED_NOT_CHARGED",
                    "healed": False,
                    "unlocked": unlocked is not None,
                    "status": unlocked.status.value if unlocked else KeyStatus.LOCKED.value,
                    "checked_orders": recon.get("checked_orders") or [],
                    "message": "上游查单确凿证实未扣款，密钥已自动安全解锁回「未领」（买家可重试）",
                }
            return {
                "ok": True,
                "verdict": "CONFIRMED_NOT_CHARGED",
                "healed": False,
                "unlocked": False,
                "status": KeyStatus.LOCKED.value,
                "checked_orders": recon.get("checked_orders") or [],
                "message": str(recon.get("message") or "上游查单确凿证实未扣款，可安全解锁"),
            }

        return {
            "ok": False,
            "verdict": "STILL_AMBIGUOUS",
            "healed": False,
            "unlocked": False,
            "status": KeyStatus.LOCKED.value,
            "checked_orders": recon.get("checked_orders") or [],
            "ambiguous_orders": recon.get("ambiguous_orders") or [],
            "message": str(recon.get("message") or "上游暂未确认未扣款，禁止盲目解锁"),
        }

    def reset_stuck_lock(
        self,
        raw_key_code: str,
        *,
        note: str = "",
        force_manual_confirmed: bool = False,
    ) -> tuple[bool, str, Optional[RedeemKey]]:
        """
        将超时卡死的 LOCKED 密钥解锁回 UNUSED（严格确凿依据原则）：
        1. 永远先调 reconcile_locked_key() 向上游真实查单：
           - 若上游实际已出货 -> 立即拦截解锁并自动自愈交付为 DELIVERED（杜绝双花）；
           - 若上游确凿未扣款 -> 立即安全解锁回 UNUSED；
        2. 若上游仍返回 AMBIGUOUS（如查无此单但无法证明未扣款）：
           - 默认 Fail-Closed 拒绝解锁！必须调用方显式传 force_manual_confirmed=True 且填写人工核验依据后才放行。
        """
        code = normalize_key_code(raw_key_code)
        current = self.store.get_key(code)
        if current is None:
            return False, f"密钥 {code} 不存在", None
        if current.status != KeyStatus.LOCKED:
            return False, f"密钥 {code} 当前状态为 {current.status.value}，无需解锁", current

        recon = self.reconcile_locked_key(code, auto_unlock_if_confirmed=False)
        verdict = recon.get("verdict")
        if verdict == "HEALED_DELIVERED":
            healed = self.store.get_key(code)
            return (
                False,
                f"拦截解锁：{recon.get('message') or '检测到已有成功采购单，已自动恢复为 DELIVERED 防止重复采购'}",
                healed,
            )

        if verdict == "STILL_AMBIGUOUS":
            if not force_manual_confirmed:
                amb = recon.get("ambiguous_orders") or []
                hint_parts = [
                    f"{x.get('upstream_id') or x.get('adapter_type')} 请求号={x.get('mapped_request_no') or '-'} ({x.get('error_msg') or x.get('error_code')})"
                    for x in amb[:2]
                ]
                hint = "；".join(hint_parts)
                return (
                    False,
                    f"拦截解锁：上游查单仍无法确认未扣款（{hint or recon.get('message')}）。请先登录上游后台核对无扣款，再勾选人工复核强制解锁。",
                    current,
                )
            cleaned_note = str(note or "").strip()
            if not cleaned_note:
                return False, "人工复核强制解锁必须填写核实依据说明（例如上游后台查单时间与确认未扣款结果）", current
            final_note = f"[人工核实强制解锁] {cleaned_note}"
        else:
            final_note = str(note or "").strip() or "上游查单确凿证实未扣款后安全解锁"

        updated = self.store.unlock_key_to_unused(
            code,
            expected_status=KeyStatus.LOCKED.value,
            note=final_note,
        )
        if updated is not None:
            return True, f"密钥 {code} 已安全解锁回 UNUSED", updated
        latest = self.store.get_key(code)
        return False, f"密钥 {code} 当前状态已变更为 {latest.status.value if latest else '未知'}，无需解锁", latest

    def _build_retail_assist_links(self, product_id: str) -> list[str]:
        """为人工/半自动采买订单提取已绑定的 16688 / 链动零售商品直达链接，省去人工翻找。"""
        links: list[str] = []
        try:
            bindings = self.store.list_source_bindings(product_id=product_id, enabled_only=True)
        except Exception:
            return links
        for b in bindings:
            sku = str(b.remote_sku_id or "").strip()
            if not sku:
                continue
            if b.adapter_type == "faka_16688":
                gno = extract_16688_goods_no(sku)
                if gno:
                    links.append(f"https://www.16688.com.cn/goods/{gno}")
            elif b.adapter_type == "ldxp":
                gkey = extract_ldxp_goods_key(sku)
                if gkey:
                    links.append(f"https://wzyp.cn/item/{gkey}")
        return links

    def find_stuck_locks(self, timeout_seconds: Optional[int] = None) -> list[RedeemKey]:
        """巡检超时仍处于 LOCKED 状态的密钥，供工作台显著高亮告警。"""
        sec = timeout_seconds
        if sec is None:
            try:
                sec = int(load_fulfillment_config().get("lock_timeout_seconds") or 60)
            except (TypeError, ValueError):
                sec = 60
        return self.store.list_stuck_locked_keys(timeout_seconds=max(10, int(sec)))
