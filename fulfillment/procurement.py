# -*- coding: utf-8 -*-
"""模块 3：多源优先级采购编排引擎（完全独立于密钥、渠道与前台展示）。"""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional

from core.config_loader import load_fulfillment_upstreams
from fulfillment.adapters import ADAPTER_REGISTRY, create_adapter
from fulfillment.adapters.base import UpstreamAdapter
from fulfillment.notify import AlertNotifier
from fulfillment.schema import (
    AlertLevel,
    FulfillmentOrder,
    FulfillmentResult,
    FulfillmentStatus,
    OrderAttemptStatus,
    ProductSourceBinding,
    PurchaseOutcome,
    PurchaseResult,
)
from fulfillment.store import FulfillmentStoreProtocol

logger = logging.getLogger(__name__)

AdapterFactory = Callable[[ProductSourceBinding], UpstreamAdapter]


class ProcurementEngine:
    """
    核心采购编排引擎。
    职责边界：
    - 输入：(product_id, request_id, buyer_input)；
    - 动作：按 priority 升序遍历启用货源 -> 询价并核验币种/库存/成本上限 -> 落库 ATTEMPTING -> 调统一适配器 buy()；
    - 铁律：
      1. 成功后必须先将卡密落库到 fulfillment_orders，再返回给调用方（宕机不丢货）；
      2. 只有严格返回 NOT_CHARGED 时才允许切换下一优先级货源；
      3. 一旦返回 AMBIGUOUS，先自动补查一次；若仍不明，立即中止切换并告警（防双花）；
      4. 同一 request_id 若历史已有 SUCCESS 订单，直接幂等返回既有结果，绝不二次采购。
    """

    def __init__(
        self,
        store: FulfillmentStoreProtocol,
        *,
        notifier: Optional[AlertNotifier] = None,
        adapter_factory: Optional[AdapterFactory] = None,
        upstreams_provider: Optional[Callable[[], dict[str, dict[str, Any]]]] = None,
    ) -> None:
        self.store = store
        self.notifier = notifier or AlertNotifier(store)
        self._adapter_factory = adapter_factory
        self._upstreams_provider = upstreams_provider

    def _load_upstreams(self) -> dict[str, dict[str, Any]]:
        if self._upstreams_provider is not None:
            return dict(self._upstreams_provider())
        return load_fulfillment_upstreams()

    def _build_adapter(self, binding: ProductSourceBinding) -> tuple[Optional[UpstreamAdapter], str]:
        if self._adapter_factory is not None:
            return self._adapter_factory(binding), ""

        adapter_cls = ADAPTER_REGISTRY.get(binding.adapter_type)
        if adapter_cls is None:
            return None, f"未知的适配器类型: {binding.adapter_type}"

        upstreams = self._load_upstreams()
        upstream_cfg = dict(upstreams.get(binding.upstream_id) or {}) if binding.upstream_id else {}

        if binding.adapter_type == "local_stock":
            # 自有库存按绑定项的记账币种计为 0 边际成本（除非上游配置显式指定单件成本）
            upstream_cfg.setdefault("currency", binding.cost_currency)
            return (
                create_adapter(
                    "local_stock",
                    upstream_id=binding.upstream_id or "local",
                    config=upstream_cfg,
                    store=self.store,
                ),
                "",
            )

        if adapter_cls.requires_upstream_config and not upstream_cfg:
            return None, f"本地配置中未找到上游账户 '{binding.upstream_id}' 的密钥配置"

        return (
            create_adapter(
                binding.adapter_type,
                upstream_id=binding.upstream_id,
                config=upstream_cfg,
                store=self.store,
            ),
            "",
        )

    def fulfill(
        self,
        product_id: str,
        request_id: str,
        *,
        buyer_input: Optional[dict[str, str]] = None,
        dry_run: bool = False,
    ) -> FulfillmentResult:
        pid = str(product_id or "").strip()
        rid = str(request_id or "").strip()
        if not pid or not rid:
            return FulfillmentResult(
                status=FulfillmentStatus.UNAVAILABLE,
                message="product_id 与 request_id 不能为空",
            )

        # 幂等与宕机自愈：若该 request_id 已存在成功落库的采购单，直接回显，严禁重复购买
        if not dry_run:
            prior = self.store.get_latest_success_order(rid)
            if prior is not None and prior.display_text:
                return FulfillmentResult(
                    status=FulfillmentStatus.SUCCESS,
                    display_text=prior.display_text,
                    upstream_id=prior.upstream_id,
                    adapter_type=prior.adapter_type,
                    upstream_order_id=prior.upstream_order_id,
                    actual_cost=prior.actual_cost,
                    currency=prior.currency,
                    order_id=prior.order_id,
                    message="命中既有成功采购记录（幂等返回）",
                )

        bindings = self.store.list_source_bindings(product_id=pid, enabled_only=True)
        if not bindings:
            if not dry_run:
                self.notifier.emit(
                    level=AlertLevel.WARNING,
                    category="NO_SOURCE_BOUND",
                    title=f"商品 {pid} 未绑定可用货源",
                    message=f"请求 {rid} 无法自动采购：商品 {pid} 没有启用的货源绑定。",
                    product_id=pid,
                    request_id=rid,
                )
            return FulfillmentResult(
                status=FulfillmentStatus.UNAVAILABLE,
                message="该商品尚未配置任何启用的货源",
            )

        attempts_summary: list[dict[str, Any]] = []

        for binding in bindings:
            effective_sku = binding.remote_sku_id or pid
            adapter, build_err = self._build_adapter(binding)
            if adapter is None:
                self._record_skipped_attempt(
                    binding=binding,
                    request_id=rid,
                    product_id=pid,
                    status=OrderAttemptStatus.SKIPPED_QUOTE_ERROR,
                    error_code="ADAPTER_CONFIG_ERROR",
                    error_msg=build_err,
                    dry_run=dry_run,
                )
                attempts_summary.append(
                    {
                        "priority": binding.priority,
                        "adapter_type": binding.adapter_type,
                        "upstream_id": binding.upstream_id,
                        "result": "SKIPPED",
                        "reason": build_err,
                    }
                )
                continue

            # 1. 下单前先实时询价（核验可用性、币种与最高成本上限，Fail-Closed）
            try:
                quote = adapter.quote(effective_sku)
            except Exception as exc:
                msg = f"询价发生未捕获异常: {exc}"
                self._record_skipped_attempt(
                    binding=binding,
                    request_id=rid,
                    product_id=pid,
                    status=OrderAttemptStatus.SKIPPED_QUOTE_ERROR,
                    error_code="QUOTE_EXCEPTION",
                    error_msg=msg,
                    dry_run=dry_run,
                )
                attempts_summary.append(
                    {
                        "priority": binding.priority,
                        "adapter_type": binding.adapter_type,
                        "upstream_id": binding.upstream_id,
                        "result": "SKIPPED_QUOTE_ERROR",
                        "reason": msg,
                    }
                )
                continue

            if not quote.available:
                skip_status = (
                    OrderAttemptStatus.SKIPPED_NO_STOCK
                    if quote.error_code == "OUT_OF_STOCK"
                    else OrderAttemptStatus.SKIPPED_QUOTE_ERROR
                )
                reason = quote.error_msg or quote.error_code or "上游无货或不可售"
                self._record_skipped_attempt(
                    binding=binding,
                    request_id=rid,
                    product_id=pid,
                    status=skip_status,
                    quoted_price=quote.unit_price,
                    quoted_currency=quote.currency,
                    error_code=quote.error_code or "UNAVAILABLE",
                    error_msg=reason,
                    dry_run=dry_run,
                )
                attempts_summary.append(
                    {
                        "priority": binding.priority,
                        "adapter_type": binding.adapter_type,
                        "upstream_id": binding.upstream_id,
                        "result": skip_status.value,
                        "reason": reason,
                    }
                )
                continue

            if quote.unit_price is None:
                reason = "上游报价缺少单价，按 Fail-Closed 拦截"
                self._record_skipped_attempt(
                    binding=binding,
                    request_id=rid,
                    product_id=pid,
                    status=OrderAttemptStatus.SKIPPED_QUOTE_ERROR,
                    quoted_currency=quote.currency,
                    error_code="PRICE_MISSING",
                    error_msg=reason,
                    dry_run=dry_run,
                )
                attempts_summary.append(
                    {
                        "priority": binding.priority,
                        "adapter_type": binding.adapter_type,
                        "upstream_id": binding.upstream_id,
                        "result": "SKIPPED_QUOTE_ERROR",
                        "reason": reason,
                    }
                )
                continue

            if not quote.currency or quote.currency != binding.cost_currency:
                reason = f"币种不一致（上游返回 {quote.currency or '未知'}，绑定规则要求 {binding.cost_currency}）"
                self._record_skipped_attempt(
                    binding=binding,
                    request_id=rid,
                    product_id=pid,
                    status=OrderAttemptStatus.SKIPPED_CURRENCY_MISMATCH,
                    quoted_price=quote.unit_price,
                    quoted_currency=quote.currency,
                    error_code="CURRENCY_MISMATCH",
                    error_msg=reason,
                    dry_run=dry_run,
                )
                attempts_summary.append(
                    {
                        "priority": binding.priority,
                        "adapter_type": binding.adapter_type,
                        "upstream_id": binding.upstream_id,
                        "result": "SKIPPED_CURRENCY_MISMATCH",
                        "reason": reason,
                    }
                )
                continue

            # 成本上限护栏：上游涨价或漏配 max_cost（付费源 max_cost=0）时坚决止损跳过
            if quote.unit_price > binding.max_cost + 1e-9:
                reason = f"上游报价 {quote.unit_price} {quote.currency} 超出最高成本上限 {binding.max_cost} {binding.cost_currency}"
                self._record_skipped_attempt(
                    binding=binding,
                    request_id=rid,
                    product_id=pid,
                    status=OrderAttemptStatus.SKIPPED_OVERPRICE,
                    quoted_price=quote.unit_price,
                    quoted_currency=quote.currency,
                    error_code="OVERPRICE",
                    error_msg=reason,
                    dry_run=dry_run,
                )
                if not dry_run:
                    self.notifier.emit(
                        level=AlertLevel.WARNING,
                        category="OVERPRICE_SKIPPED",
                        title=f"上游涨价已自动拦截 ({pid})",
                        message=f"货源 {binding.upstream_id or binding.adapter_type}：{reason}",
                        product_id=pid,
                        request_id=rid,
                        upstream_id=binding.upstream_id,
                    )
                attempts_summary.append(
                    {
                        "priority": binding.priority,
                        "adapter_type": binding.adapter_type,
                        "upstream_id": binding.upstream_id,
                        "result": "SKIPPED_OVERPRICE",
                        "reason": reason,
                    }
                )
                continue

            # 2. 发起下单前先落库 ATTEMPTING（确保所有对外金钱调用有迹可循）
            attempt_order = FulfillmentOrder(
                request_id=rid,
                product_id=pid,
                binding_id=binding.binding_id,
                priority=binding.priority,
                adapter_type=binding.adapter_type,
                upstream_id=binding.upstream_id,
                remote_sku_id=effective_sku,
                status=OrderAttemptStatus.ATTEMPTING,
                quoted_price=quote.unit_price,
                quoted_currency=quote.currency,
            )
            if not dry_run:
                attempt_order = self.store.create_order_attempt(attempt_order)

            try:
                purchase = adapter.buy(
                    effective_sku,
                    rid,
                    buyer_input=buyer_input,
                    dry_run=dry_run,
                )
            except Exception as exc:
                # 任何未捕获异常发生在下单调用期间，均必须按可能已扣款（AMBIGUOUS）处理
                purchase = PurchaseResult(
                    outcome=PurchaseOutcome.AMBIGUOUS,
                    error_code="BUY_EXCEPTION",
                    error_msg=f"调用下单接口发生未捕获异常: {exc}",
                )

            # 3. 若返回 AMBIGUOUS，先自动执行一次查单确认，仍不明则坚决停机防双花
            if purchase.outcome == PurchaseOutcome.AMBIGUOUS and not dry_run:
                try:
                    queried = adapter.query_order(
                        upstream_order_id=purchase.upstream_order_id,
                        request_id=rid,
                    )
                    if queried.outcome in (PurchaseOutcome.SUCCESS, PurchaseOutcome.NOT_CHARGED):
                        purchase = queried
                except Exception as exc:
                    logger.warning("AMBIGUOUS 订单自动补查异常 (%s): %s", rid, exc)

            # 4. 严格按三态决定：交付 / 切下一个货源 / 立即中止
            # 铁律（确凿依据才算成功）：若上游声称 SUCCESS 但实际未返回非空交付内容，坚决降级为 AMBIGUOUS
            if purchase.outcome == PurchaseOutcome.SUCCESS and not str(purchase.display_text or "").strip():
                purchase = PurchaseResult(
                    outcome=PurchaseOutcome.AMBIGUOUS,
                    upstream_order_id=purchase.upstream_order_id,
                    actual_cost=purchase.actual_cost,
                    currency=purchase.currency,
                    raw_payload=purchase.raw_payload,
                    error_code="EMPTY_DELIVERY_PAYLOAD",
                    error_msg="上游返回成功但缺少有效交付卡密内容，按 Fail-Closed 拦截待核查",
                )

            if purchase.outcome == PurchaseOutcome.SUCCESS:
                final_cost = purchase.actual_cost if purchase.actual_cost is not None else quote.unit_price
                final_cur = purchase.currency or quote.currency
                if not dry_run:
                    # 铁律：先将拿到的卡密写入 fulfillment_orders，再返回给调用方
                    self.store.update_order_attempt(
                        attempt_order.order_id,
                        status=OrderAttemptStatus.SUCCESS,
                        actual_cost=final_cost,
                        currency=final_cur,
                        upstream_order_id=purchase.upstream_order_id,
                        display_text=purchase.display_text,
                        raw_payload=purchase.raw_payload,
                        error_code="",
                        error_msg="",
                    )
                    # 自有库存低水位预警：提醒运营趁方便批量补货，确保热销品不断货
                    if binding.adapter_type == "local_stock" and binding.low_stock_threshold > 0:
                        rem = self.store.count_local_stock(effective_sku)
                        if rem <= binding.low_stock_threshold:
                            self.notifier.emit(
                                level=AlertLevel.WARNING if rem > 0 else AlertLevel.CRITICAL,
                                category="LOCAL_STOCK_LOW",
                                title=f"自有库存低水位预警 ({pid}，剩余 {rem} 件)",
                                message=(
                                    f"商品 {pid} 自有库存桶 '{effective_sku}' 剩余 {rem} 件"
                                    f"（预警阈值 {binding.low_stock_threshold} 件），请及时批量补货。"
                                ),
                                product_id=pid,
                                request_id=rid,
                                upstream_id="local",
                                details={"remaining": rem, "threshold": binding.low_stock_threshold},
                            )
                attempts_summary.append(
                    {
                        "priority": binding.priority,
                        "adapter_type": binding.adapter_type,
                        "upstream_id": binding.upstream_id,
                        "result": "SUCCESS",
                        "cost": final_cost,
                        "currency": final_cur,
                    }
                )
                return FulfillmentResult(
                    status=FulfillmentStatus.SUCCESS,
                    display_text=purchase.display_text,
                    upstream_id=binding.upstream_id or binding.adapter_type,
                    adapter_type=binding.adapter_type,
                    upstream_order_id=purchase.upstream_order_id,
                    actual_cost=final_cost,
                    currency=final_cur,
                    order_id=attempt_order.order_id,
                    message="采购成功",
                    attempts=attempts_summary,
                )

            if purchase.outcome == PurchaseOutcome.NOT_CHARGED:
                if not dry_run:
                    self.store.update_order_attempt(
                        attempt_order.order_id,
                        status=OrderAttemptStatus.FAILED,
                        upstream_order_id=purchase.upstream_order_id,
                        raw_payload=purchase.raw_payload,
                        error_code=purchase.error_code or "NOT_CHARGED",
                        error_msg=purchase.error_msg,
                    )
                    if purchase.low_balance:
                        self.notifier.emit(
                            level=AlertLevel.CRITICAL,
                            category="LOW_BALANCE",
                            title=f"上游账户余额不足 ({binding.upstream_id or binding.adapter_type})",
                            message=f"采购 {pid} 时上游返回余额不足：{purchase.error_msg}，已自动尝试切换下一货源。",
                            product_id=pid,
                            request_id=rid,
                            upstream_id=binding.upstream_id,
                        )
                attempts_summary.append(
                    {
                        "priority": binding.priority,
                        "adapter_type": binding.adapter_type,
                        "upstream_id": binding.upstream_id,
                        "result": "NOT_CHARGED",
                        "reason": purchase.error_msg or purchase.error_code,
                    }
                )
                continue

            # AMBIGUOUS：严禁继续尝试下一优先级货源，立即中止并告警！
            if not dry_run:
                self.store.update_order_attempt(
                    attempt_order.order_id,
                    status=OrderAttemptStatus.UNKNOWN_TIMEOUT,
                    upstream_order_id=purchase.upstream_order_id,
                    raw_payload=purchase.raw_payload,
                    error_code=purchase.error_code or "AMBIGUOUS",
                    error_msg=purchase.error_msg,
                )
                self.notifier.emit(
                    level=AlertLevel.CRITICAL,
                    category="AMBIGUOUS_ORDER",
                    title=f"上游下单超时/结果不明，已中止切源 ({pid})",
                    message=(
                        f"请求 {rid} 在上游 {binding.upstream_id or binding.adapter_type} "
                        f"(upstream_order_id={purchase.upstream_order_id or '无'}) 返回不明状态：{purchase.error_msg}。"
                        "为防止重复扣款已中止切换备用货源，请核实后在工作台手工交付或解锁。"
                    ),
                    product_id=pid,
                    request_id=rid,
                    upstream_id=binding.upstream_id,
                    details={
                        "order_id": attempt_order.order_id,
                        "upstream_order_id": purchase.upstream_order_id,
                        "error_code": purchase.error_code,
                    },
                )
            attempts_summary.append(
                {
                    "priority": binding.priority,
                    "adapter_type": binding.adapter_type,
                    "upstream_id": binding.upstream_id,
                    "result": "AMBIGUOUS_STOPPED",
                    "reason": purchase.error_msg or purchase.error_code,
                }
            )
            return FulfillmentResult(
                status=FulfillmentStatus.PENDING_CHECK,
                upstream_id=binding.upstream_id or binding.adapter_type,
                adapter_type=binding.adapter_type,
                upstream_order_id=purchase.upstream_order_id,
                order_id=attempt_order.order_id,
                message=purchase.error_msg or "上游下单状态不明，已中止切换待核查",
                attempts=attempts_summary,
            )

        # 所有启用货源均明确未扣款且无法出货
        if not dry_run:
            self.notifier.emit(
                level=AlertLevel.CRITICAL,
                category="ALL_SOURCES_EXHAUSTED",
                title=f"商品 {pid} 全部货源采购失败",
                message=f"请求 {rid} 已依次尝试 {len(bindings)} 个启用货源，均未扣款且无法出货。",
                product_id=pid,
                request_id=rid,
                details={"attempts": attempts_summary},
            )
        return FulfillmentResult(
            status=FulfillmentStatus.UNAVAILABLE,
            message="所有启用货源均暂不可用（均未扣款）",
            attempts=attempts_summary,
        )

    def reconcile_request(self, request_id: str) -> dict[str, Any]:
        """
        向上游真实查单核实某 request_id 下的全部未决采购尝试（UNKNOWN_TIMEOUT / ATTEMPTING）：
        - 若本地已有 SUCCESS 落库记录，或向上游查单确凿拿到已支付已发货卡密 -> 落库并返回 HEALED_DELIVERED；
        - 若所有未决单均被上游明确证实未扣款（NOT_CHARGED），或库内本就无未决单 -> 返回 CONFIRMED_NOT_CHARGED；
        - 只要仍有任意 1 笔上游订单结果未明（AMBIGUOUS / 查无记录但无法证明未扣款 / 查单网络异常）-> 返回 STILL_AMBIGUOUS（Fail-Closed）。
        """
        rid = str(request_id or "").strip()
        if not rid:
            return {"verdict": "STILL_AMBIGUOUS", "message": "request_id 不能为空", "checked_orders": [], "ambiguous_orders": []}

        prior = self.store.get_latest_success_order(rid)
        if prior is not None and str(prior.display_text or "").strip():
            return {
                "verdict": "HEALED_DELIVERED",
                "display_text": prior.display_text,
                "order_id": prior.order_id,
                "upstream_id": prior.upstream_id,
                "upstream_order_id": prior.upstream_order_id,
                "checked_orders": [],
                "ambiguous_orders": [],
                "message": f"本地已存在成功采购单 {prior.order_id}，已自动补全交付",
            }

        orders = self.store.list_orders(request_id=rid, limit=30)
        unresolved = [
            o for o in orders
            if o.status in (OrderAttemptStatus.UNKNOWN_TIMEOUT, OrderAttemptStatus.ATTEMPTING)
        ]
        if not unresolved:
            return {
                "verdict": "CONFIRMED_NOT_CHARGED",
                "checked_orders": [],
                "ambiguous_orders": [],
                "message": "该单无任何未决上游下单尝试（确认未扣款），可安全解锁",
            }

        from fulfillment.adapters.acg_faka import normalize_acg_request_no

        checked_orders: list[dict[str, Any]] = []
        ambiguous_orders: list[dict[str, Any]] = []

        for order in unresolved:
            mapped_req_no = (
                normalize_acg_request_no(rid, upstream_id=order.upstream_id)
                if order.adapter_type == "acg_faka"
                else rid
            )
            binding = self.store.get_source_binding(order.binding_id) if order.binding_id else None
            if binding is None:
                binding = ProductSourceBinding(
                    binding_id=order.binding_id or f"recon_{order.order_id}",
                    product_id=order.product_id,
                    priority=order.priority,
                    adapter_type=order.adapter_type,
                    upstream_id=order.upstream_id,
                    remote_sku_id=order.remote_sku_id,
                    cost_currency=order.quoted_currency or order.currency or "CNY",
                )

            adapter, build_err = self._build_adapter(binding)
            if adapter is None:
                info = {
                    "order_id": order.order_id,
                    "upstream_id": order.upstream_id,
                    "adapter_type": order.adapter_type,
                    "upstream_order_id": order.upstream_order_id,
                    "mapped_request_no": mapped_req_no,
                    "outcome": "AMBIGUOUS",
                    "error_code": "ADAPTER_UNAVAILABLE",
                    "error_msg": build_err or "无法初始化上游适配器查单",
                }
                checked_orders.append(info)
                ambiguous_orders.append(info)
                continue

            try:
                queried = adapter.query_order(
                    upstream_order_id=order.upstream_order_id,
                    request_id=rid,
                )
            except Exception as exc:
                queried = PurchaseResult(
                    outcome=PurchaseOutcome.AMBIGUOUS,
                    upstream_order_id=order.upstream_order_id,
                    error_code="QUERY_EXCEPTION",
                    error_msg=f"查单异常: {exc}",
                )

            # 同样守住非空交付内容红线
            if queried.outcome == PurchaseOutcome.SUCCESS and not str(queried.display_text or "").strip():
                queried = PurchaseResult(
                    outcome=PurchaseOutcome.AMBIGUOUS,
                    upstream_order_id=queried.upstream_order_id or order.upstream_order_id,
                    error_code="EMPTY_DELIVERY_PAYLOAD",
                    error_msg="上游返回已成单但卡密内容为空，暂不可交付",
                    raw_payload=queried.raw_payload,
                )

            if queried.outcome == PurchaseOutcome.SUCCESS:
                final_cost = queried.actual_cost if queried.actual_cost is not None else order.quoted_price
                final_cur = queried.currency or order.quoted_currency or order.currency or "CNY"
                self.store.update_order_attempt(
                    order.order_id,
                    status=OrderAttemptStatus.SUCCESS,
                    actual_cost=final_cost,
                    currency=final_cur,
                    upstream_order_id=queried.upstream_order_id or order.upstream_order_id,
                    display_text=queried.display_text,
                    raw_payload=queried.raw_payload,
                    error_code="",
                    error_msg="",
                )
                return {
                    "verdict": "HEALED_DELIVERED",
                    "display_text": queried.display_text,
                    "order_id": order.order_id,
                    "upstream_id": order.upstream_id,
                    "upstream_order_id": queried.upstream_order_id or order.upstream_order_id,
                    "mapped_request_no": mapped_req_no,
                    "checked_orders": checked_orders,
                    "ambiguous_orders": [],
                    "message": f"已向上游 {order.upstream_id or order.adapter_type} 核实确认出货，自动落库补全交付",
                }

            if queried.outcome == PurchaseOutcome.NOT_CHARGED:
                self.store.update_order_attempt(
                    order.order_id,
                    status=OrderAttemptStatus.FAILED,
                    upstream_order_id=queried.upstream_order_id or order.upstream_order_id,
                    raw_payload=queried.raw_payload,
                    error_code=queried.error_code or "CONFIRMED_NOT_CHARGED",
                    error_msg=queried.error_msg or "上游查单确认未扣款",
                )
                checked_orders.append(
                    {
                        "order_id": order.order_id,
                        "upstream_id": order.upstream_id,
                        "adapter_type": order.adapter_type,
                        "upstream_order_id": queried.upstream_order_id or order.upstream_order_id,
                        "mapped_request_no": mapped_req_no,
                        "outcome": "NOT_CHARGED",
                        "error_code": queried.error_code,
                        "error_msg": queried.error_msg,
                    }
                )
                continue

            info = {
                "order_id": order.order_id,
                "upstream_id": order.upstream_id,
                "adapter_type": order.adapter_type,
                "upstream_order_id": queried.upstream_order_id or order.upstream_order_id,
                "mapped_request_no": mapped_req_no,
                "outcome": "AMBIGUOUS",
                "error_code": queried.error_code or "AMBIGUOUS",
                "error_msg": queried.error_msg or "上游暂未返回确凿结论",
            }
            checked_orders.append(info)
            ambiguous_orders.append(info)

        if not ambiguous_orders:
            return {
                "verdict": "CONFIRMED_NOT_CHARGED",
                "checked_orders": checked_orders,
                "ambiguous_orders": [],
                "message": f"已核实全部 {len(checked_orders)} 笔未决上游记录均确凿未扣款，可安全解锁",
            }
        return {
            "verdict": "STILL_AMBIGUOUS",
            "checked_orders": checked_orders,
            "ambiguous_orders": ambiguous_orders,
            "message": f"仍有 {len(ambiguous_orders)} 笔上游订单未取得确凿未扣款证明，按安全准则禁止盲目解锁",
        }

    def _record_skipped_attempt(
        self,
        *,
        binding: ProductSourceBinding,
        request_id: str,
        product_id: str,
        status: OrderAttemptStatus,
        error_code: str,
        error_msg: str,
        quoted_price: Optional[float] = None,
        quoted_currency: str = "",
        dry_run: bool = False,
    ) -> None:
        if dry_run:
            return
        self.store.create_order_attempt(
            FulfillmentOrder(
                request_id=request_id,
                product_id=product_id,
                binding_id=binding.binding_id,
                priority=binding.priority,
                adapter_type=binding.adapter_type,
                upstream_id=binding.upstream_id,
                remote_sku_id=binding.remote_sku_id or product_id,
                status=status,
                quoted_price=quoted_price,
                quoted_currency=quoted_currency,
                error_code=error_code,
                error_msg=error_msg,
            )
        )
