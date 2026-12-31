# -*- coding: utf-8 -*-
"""自有库存适配器：将提前囤好的卡密/成品无缝视为一种“零延迟、优先发”的上游货源。"""
from __future__ import annotations

from typing import Any, Optional

from fulfillment.adapters.base import UpstreamAdapter, parse_float
from fulfillment.schema import BalanceResult, PurchaseOutcome, PurchaseResult, QuoteResult


class LocalInventoryAdapter(UpstreamAdapter):
    """
    自有库存（发库）适配器。
    设计意义：
    - 有存货时绑定为 priority=1，毫秒级原子扣减发卡；
    - 存货发空时返回 NOT_CHARGED，采购引擎自动无缝切到 priority=2 的外部 API 货源；
    - 同一 request_id 重复调用天然幂等，绝不重复扣减两张卡密。
    """

    adapter_type = "local_stock"
    display_name = "自有库存（先发存货）"
    supports_auto_buy = True
    supports_catalog = True
    requires_upstream_config = False
    sku_hint = "留空则默认使用本商品 slug；也可填自定义库存桶标识"
    notes = "有存货时毫秒级原子扣减发卡；发空后自动返回无货并无缝切到下一优先级外部货源。"
    config_fields: tuple[dict[str, Any], ...] = ()

    def _resolve_currency(self) -> str:
        return str(self.config.get("currency") or "CNY").strip().upper() or "CNY"

    def _resolve_unit_cost(self) -> float:
        parsed = parse_float(self.config.get("unit_cost"))
        return parsed if parsed is not None and parsed >= 0 else 0.0

    def quote(self, remote_sku_id: str) -> QuoteResult:
        if self.store is None:
            return QuoteResult(
                available=False,
                error_code="STORE_MISSING",
                error_msg="自有库存适配器未注入存储实例",
            )
        bucket = str(remote_sku_id or "").strip()
        if not bucket:
            return QuoteResult(
                available=False,
                error_code="SKU_EMPTY",
                error_msg="未指定自有库存对应的商品标识",
            )
        count = int(self.store.count_local_stock(bucket))
        if count <= 0:
            return QuoteResult(
                available=False,
                unit_price=self._resolve_unit_cost(),
                currency=self._resolve_currency(),
                stock=0,
                title=f"自有库存[{bucket}]",
                error_code="OUT_OF_STOCK",
                error_msg="自有库存已发空",
            )
        return QuoteResult(
            available=True,
            unit_price=self._resolve_unit_cost(),
            currency=self._resolve_currency(),
            stock=count,
            title=f"自有库存[{bucket}]",
            raw_payload={"bucket": bucket, "available": count},
        )

    def buy(
        self,
        remote_sku_id: str,
        request_id: str,
        buyer_input: Optional[dict[str, str]] = None,
        *,
        dry_run: bool = False,
    ) -> PurchaseResult:
        del buyer_input
        if self.store is None:
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                error_code="STORE_MISSING",
                error_msg="自有库存适配器未注入存储实例",
            )
        bucket = str(remote_sku_id or "").strip()
        if not bucket:
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                error_code="SKU_EMPTY",
                error_msg="未指定自有库存商品标识",
            )
        if dry_run:
            q = self.quote(bucket)
            if not q.available:
                return PurchaseResult(
                    outcome=PurchaseOutcome.NOT_CHARGED,
                    error_code="OUT_OF_STOCK",
                    error_msg="模拟试跑：自有库存当前无可用存货",
                )
            return PurchaseResult(
                outcome=PurchaseOutcome.SUCCESS,
                display_text=f"[模拟试跑] 自有库存可用（余量 {q.stock} 件，未真实扣减）",
                upstream_order_id=f"dryrun_{bucket}",
                actual_cost=q.unit_price,
                currency=q.currency,
            )

        item = self.store.claim_local_stock_atomic(bucket, request_id)
        if item is None:
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                error_code="OUT_OF_STOCK",
                error_msg="自有库存已发空，可安全切换下一个货源",
            )
        return PurchaseResult(
            outcome=PurchaseOutcome.SUCCESS,
            display_text=item.content,
            upstream_order_id=item.item_id,
            actual_cost=self._resolve_unit_cost(),
            currency=self._resolve_currency(),
            raw_payload={
                "item_id": item.item_id,
                "product_id": item.product_id,
                "batch_id": item.batch_id,
                "used_by_request_id": item.used_by_request_id,
            },
        )

    def query_order(
        self,
        *,
        upstream_order_id: str = "",
        request_id: str = "",
    ) -> PurchaseResult:
        del upstream_order_id
        if self.store is None or not str(request_id or "").strip():
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                error_code="NOT_FOUND",
                error_msg="未找到对应的自有库存扣减记录",
            )
        item = self.store.get_local_stock_by_request(request_id)
        if item is None:
            return PurchaseResult(
                outcome=PurchaseOutcome.NOT_CHARGED,
                error_code="NOT_FOUND",
                error_msg="该请求未占用任何自有库存",
            )
        return PurchaseResult(
            outcome=PurchaseOutcome.SUCCESS,
            display_text=item.content,
            upstream_order_id=item.item_id,
            actual_cost=self._resolve_unit_cost(),
            currency=self._resolve_currency(),
            raw_payload={"item_id": item.item_id, "product_id": item.product_id},
        )

    def check_balance(self) -> BalanceResult:
        if self.store is None:
            return BalanceResult(ok=False, message="未注入存储实例")
        stats = self.store.count_local_stock_all()
        total_avail = sum(int(v.get("available") or 0) for v in stats.values())
        return BalanceResult(
            ok=True,
            balance=float(total_avail),
            currency="PCS",
            account_name="本地发卡库",
            message=f"共 {len(stats)} 个商品桶，当前可用存货 {total_avail} 件",
            raw_payload={"buckets": stats},
        )

    def list_catalog(self, *, keyword: str = "", limit: int = 100) -> dict[str, Any]:
        if self.store is None:
            return {"ok": False, "supported": True, "source_mode": "local", "items": [], "total": 0, "message": "未连接本地库"}
        kw = str(keyword or "").strip().lower()
        stats = self.store.count_local_stock_all()
        items: list[dict[str, Any]] = []
        for pid, st in sorted(stats.items()):
            if kw and kw not in pid.lower():
                continue
            avail = int(st.get("available") or 0)
            items.append(
                {
                    "id": pid,
                    "name": f"自有现卡桶 · {pid}",
                    "category": "自有现卡",
                    "price": self._resolve_unit_cost(),
                    "currency": self._resolve_currency(),
                    "stock_raw": avail,
                    "stock_label": f"{avail} 张",
                    "in_stock": avail > 0,
                    "delivery_way": "auto",
                    "shared_code": pid,
                    "binding_sku": pid,
                    "needs_detail": False,
                    "cover": "",
                }
            )
        return {
            "ok": True,
            "supported": True,
            "source_mode": "local",
            "items": items[: max(1, min(int(limit or 100), 200))],
            "total": len(items),
            "message": f"共有 {len(items)} 个本地存货桶",
        }
