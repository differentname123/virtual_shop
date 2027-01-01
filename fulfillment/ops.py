# -*- coding: utf-8 -*-
"""运维管理统一服务层（SSOT）：供手机/公网 /manage 与本机工作台共享，消除双胞胎业务逻辑。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import time
from typing import Any, Mapping, Optional

from catalog.service import build_manual_item
from catalog.sync import is_valid_buy_url
from core.config_loader import (
    load_fulfillment_config,
    load_fulfillment_upstreams,
    mask_secret,
    save_fulfillment_settings,
    save_fulfillment_upstream_config,
)
from fulfillment.adapters import ADAPTER_REGISTRY, create_adapter, list_adapter_metadata
from fulfillment.adapters.faka_16688 import extract_16688_goods_no
from fulfillment.adapters.ldxp import extract_ldxp_goods_key
from fulfillment.notify import AlertNotifier
from fulfillment.procurement import ProcurementEngine
from fulfillment.redeem import RedeemService, normalize_key_code
from fulfillment.schema import KeyStatus, ProductSourceBinding, PurchaseOutcome
from fulfillment.store import FulfillmentStoreProtocol


class FulfillmentOpsService:
    """
    单一真源的日常运维服务。
    职责边界：
    - 统一承载商品管理、货源绑定与询价、自有库存增删、密钥生成/发货/安全修订/作废/解锁、告警与通知自检；
    - HTTP 路由层（/manage 与 /fulfillment）仅做鉴权与参数转发，不再复制任何业务规则。
    """

    def __init__(
        self,
        store: FulfillmentStoreProtocol,
        item_store: Optional[Any],
        *,
        redeem_service: Optional[RedeemService] = None,
        procurement: Optional[ProcurementEngine] = None,
        notifier: Optional[AlertNotifier] = None,
    ) -> None:
        self.store = store
        self.item_store = item_store
        self.notifier = notifier or (redeem_service.notifier if redeem_service is not None else AlertNotifier(store))
        self.procurement = procurement or (
            redeem_service.procurement if redeem_service is not None else ProcurementEngine(store, notifier=self.notifier)
        )
        self.redeem = redeem_service or (
            RedeemService(store, item_store, self.procurement, notifier=self.notifier)
            if item_store is not None
            else None
        )

    # ---------------- 总览与统计 ----------------

    def get_settings_view(self) -> dict[str, Any]:
        cfg = load_fulfillment_config()
        return {
            "store_db": str(cfg.get("store_db") or ""),
            "redeem_base_url": str(cfg.get("redeem_base_url") or ""),
            "wxpusher_spt_masked": mask_secret(cfg.get("wxpusher_spt")),
            "manage_password_set": bool(str(cfg.get("manage_password") or "").strip()),
            "support_contact": str(cfg.get("support_contact") or ""),
            "rate_limit_per_min": int(cfg.get("rate_limit_per_min") or 20),
            "lock_timeout_seconds": int(cfg.get("lock_timeout_seconds") or 60),
        }

    def get_dashboard_summary(self) -> dict[str, Any]:
        settings_view = self.get_settings_view()
        key_summary = self.store.count_keys_summary()
        stuck_locks = self.store.list_stuck_locked_keys(timeout_seconds=settings_view["lock_timeout_seconds"])
        unacked_alerts = self.store.list_alerts(unacked_only=True, limit=50)
        stock_all = self.store.count_local_stock_all()
        total_stock = sum(int(v.get("available") or 0) for v in stock_all.values())
        return {
            "key_summary": key_summary,
            "stuck_locks_count": len(stuck_locks),
            "stuck_locks": [
                {
                    "key_code": k.key_code,
                    "product_id": k.product_id,
                    "locked_at": k.locked_at.isoformat() if k.locked_at else "",
                    "note": k.note,
                }
                for k in stuck_locks
            ],
            "unacked_alerts_count": len(unacked_alerts),
            "total_local_stock": total_stock,
            "settings": settings_view,
            "adapters": list_adapter_metadata(),
        }

    # ---------------- 商品管理（模块 1） ----------------

    def list_products_with_stats(self) -> list[dict[str, Any]]:
        if self.item_store is None:
            return []
        items = (
            list(self.item_store.list_all_items(only_managed=False, limit=300))
            if hasattr(self.item_store, "list_all_items")
            else list(self.item_store.list_items())
        )
        stock_map = self.store.count_local_stock_all()
        bindings_all = self.store.list_source_bindings()
        bindings_by_pid: dict[str, list[dict[str, Any]]] = {}
        for b in bindings_all:
            bindings_by_pid.setdefault(b.product_id, []).append(b.model_dump(mode="json"))

        # 统计每个商品各状态密钥水位（上限 500 条足以覆盖常规小店；超额仍准确按需检索）
        all_keys = self.store.list_keys(limit=500)
        key_counts: dict[str, dict[str, int]] = {}
        for k in all_keys:
            bucket = key_counts.setdefault(
                k.product_id,
                {"UNUSED": 0, "PENDING_MANUAL": 0, "LOCKED": 0, "DELIVERED": 0, "VOIDED": 0},
            )
            bucket[k.status.value] = bucket.get(k.status.value, 0) + 1

        out: list[dict[str, Any]] = []
        for it in items:
            stk = stock_map.get(it.slug) or {}
            kc = key_counts.get(it.slug) or {"UNUSED": 0, "PENDING_MANUAL": 0, "LOCKED": 0, "DELIVERED": 0, "VOIDED": 0}
            out.append(
                {
                    "slug": it.slug,
                    "title": it.title,
                    "category": it.category,
                    "summary": it.summary,
                    "price": it.price,
                    "sell_price": it.price_value if it.price_value is not None else 0.0,
                    "currency": it.currency or "CNY",
                    "original_price": it.original_price,
                    "url": it.url,
                    "cover": it.cover,
                    "tags": ", ".join(it.tags),
                    "route_type": it.route_type or "markup",
                    "fulfill_mode": it.fulfill_mode,
                    "required_inputs": ", ".join(it.required_inputs),
                    "delivery_note": it.delivery_note,
                    "action_url_template": it.action_url_template,
                    "content": it.content,
                    "enabled": it.enabled,
                    "stock_available": int(stk.get("available") or 0),
                    "stock_used": int(stk.get("used") or 0),
                    "key_counts": kc,
                    "bindings": bindings_by_pid.get(it.slug) or [],
                }
            )
        return out

    def save_product(self, payload: Mapping[str, Any]) -> tuple[bool, str, Optional[dict[str, Any]]]:
        if self.item_store is None:
            return False, "未连接商品数据库", None
        raw_slug = str(payload.get("slug") or "").strip().lower()
        existing = None
        if raw_slug:
            if hasattr(self.item_store, "get_any_by_slug"):
                existing = self.item_store.get_any_by_slug(raw_slug)
            else:
                existing = self.item_store.get_by_slug(raw_slug)
        item, err = build_manual_item(payload, existing=existing)
        if item is None:
            return False, err, None
        self.item_store.save_item(item)
        return True, f"商品 {item.slug} 已保存", {"slug": item.slug, "enabled": item.enabled, "title": item.title}

    def toggle_product(self, slug: str, enabled: bool) -> tuple[bool, str]:
        if self.item_store is None:
            return False, "未连接商品数据库"
        cleaned = str(slug or "").strip()
        if not cleaned:
            return False, "slug 不能为空"
        # 上架前 Fail-Closed 校验购买链接是否有效
        if enabled:
            existing = (
                self.item_store.get_any_by_slug(cleaned)
                if hasattr(self.item_store, "get_any_by_slug")
                else self.item_store.get_by_slug(cleaned)
            )
            if existing is None:
                return False, f"未找到商品 {cleaned}"
            if not str(existing.url or "").strip():
                return False, "该商品尚未填写购买跳转链接，禁止直接公开上架"
        if hasattr(self.item_store, "set_item_enabled"):
            ok = bool(self.item_store.set_item_enabled(cleaned, enabled))
            return (ok, "已上架" if enabled else "已下架") if ok else (False, "未找到该商品")
        # 兼容极简内存 ItemStore
        existing = self.item_store.get_any_by_slug(cleaned) if hasattr(self.item_store, "get_any_by_slug") else None
        if existing is None:
            return False, "未找到该商品"
        updated = existing.model_copy(update={"enabled": bool(enabled)})
        self.item_store.save_item(updated)
        return True, "已上架" if enabled else "已下架"

    def delete_product(self, slug: str) -> tuple[bool, str]:
        """安全删除商品（Fail-Closed：存在处理中/待人工订单时拒绝删除，防止孤儿单）。"""
        if self.item_store is None:
            return False, "未连接商品数据库"
        cleaned = str(slug or "").strip()
        if not cleaned:
            return False, "商品标识不能为空"
        locked_keys = self.store.list_keys(product_id=cleaned, status=KeyStatus.LOCKED.value, limit=1)
        pending_keys = self.store.list_keys(product_id=cleaned, status=KeyStatus.PENDING_MANUAL.value, limit=1)
        if locked_keys or pending_keys:
            return False, "该商品仍有「待人工」或「核查中」订单未处理完，请先处理或下架后再删除"
        if hasattr(self.item_store, "delete_item"):
            deleted = bool(self.item_store.delete_item(cleaned))
        else:
            deleted = False
        if not deleted:
            return False, f"未找到商品 {cleaned}"
        # 同步清理该商品的货源绑定（保留历史订单与已发密钥留证）
        for b in self.store.list_source_bindings(product_id=cleaned):
            self.store.delete_source_binding(b.binding_id)
        return True, f"已删除商品 {cleaned}"

    # ---------------- 上游供货商账户管理（配置密钥 & 测余额保活 & 浏览目录） ----------------

    def list_upstreams_masked(self) -> list[dict[str, Any]]:
        """列出本地配置中的上游供货商账户（动态携带协议字段元数据、缺失必填项与绑定计数，敏感密钥脱敏）。"""
        secret_keys = {"api_key", "api_secret", "app_key", "token", "cookie", "secret", "password"}
        bound_counts: dict[str, int] = {}
        for b in self.store.list_source_bindings():
            if b.upstream_id:
                bound_counts[b.upstream_id] = bound_counts.get(b.upstream_id, 0) + 1

        out: list[dict[str, Any]] = []
        for uid, cfg in load_fulfillment_upstreams().items():
            atype = str(cfg.get("adapter_type") or "acg_faka").strip()
            cls = ADAPTER_REGISTRY.get(atype)
            config_fields = list(cls.config_fields) if cls is not None else []
            non_secret_values: dict[str, str] = {}
            secret_fields_masked: dict[str, str] = {}
            missing_required: list[str] = []

            for f in config_fields:
                fk = str(f.get("key") or "").strip()
                if not fk:
                    continue
                raw_val = str(cfg.get(fk) or "").strip()
                is_secret = bool(f.get("secret")) or fk in secret_keys
                if is_secret:
                    secret_fields_masked[fk] = mask_secret(raw_val) if raw_val else ""
                else:
                    non_secret_values[fk] = raw_val
                if f.get("required") and not raw_val:
                    missing_required.append(str(f.get("label") or fk))

            has_secret = any(bool(str(cfg.get(sk) or "").strip()) for sk in secret_keys)
            masked_secret = ""
            for sk in ("app_key", "api_secret", "api_key", "token"):
                if str(cfg.get(sk) or "").strip():
                    masked_secret = mask_secret(cfg.get(sk))
                    break

            out.append(
                {
                    "upstream_id": uid,
                    "adapter_type": atype,
                    "display_name": cls.display_name if cls is not None else atype,
                    "supports_auto_buy": bool(cls.supports_auto_buy) if cls is not None else False,
                    "supports_catalog": bool(cls.supports_catalog) if cls is not None else False,
                    "base_url": str(cfg.get("base_url") or ""),
                    "app_id": str(cfg.get("app_id") or cfg.get("api_key") or ""),
                    "currency": str(cfg.get("currency") or "CNY"),
                    "proxy_url": str(cfg.get("proxy_url") or ""),
                    "values": non_secret_values,
                    "secret_fields_masked": secret_fields_masked,
                    "missing_required_fields": missing_required,
                    "ready_for_auth": len(missing_required) == 0,
                    "has_secret": has_secret,
                    "masked_secret": masked_secret,
                    "bound_count": bound_counts.get(uid, 0),
                }
            )
        return out

    def save_upstream(
        self,
        upstream_id: str,
        fields: Mapping[str, Any],
        *,
        delete: bool = False,
    ) -> tuple[bool, str]:
        uid = str(upstream_id or "").strip()
        if not uid:
            return False, "供货商代号不能为空（如 xiaotiaowaai）"
        if delete:
            save_fulfillment_upstream_config(uid, {}, delete=True)
            return True, f"已删除供货商配置 {uid}"
        atype = str(fields.get("adapter_type") or "acg_faka").strip()
        cls = ADAPTER_REGISTRY.get(atype)
        if cls is None:
            return False, f"不支持的协议类型：{atype}"

        secret_keys = {"api_key", "api_secret", "app_key", "token", "cookie", "secret", "password"}
        allowed_keys = {str(f.get("key") or "").strip() for f in cls.config_fields if f.get("key")}
        allowed_keys.update({"base_url", "currency", "proxy_url"})

        clean_fields: dict[str, Any] = {"adapter_type": atype}
        for key in allowed_keys:
            if key not in fields:
                continue
            val = str(fields.get(key) or "").strip()
            if key == "currency":
                clean_fields[key] = val.upper() or "CNY"
            elif key in secret_keys:
                if val:
                    clean_fields[key] = val
            else:
                clean_fields[key] = val

        # 兼容未通过 config_fields 显式传 currency 时的默认值
        clean_fields.setdefault("currency", str(fields.get("currency") or "CNY").strip().upper() or "CNY")

        raw_clear = fields.get("clear_secrets")
        clear_keys = [str(k).strip() for k in raw_clear if str(k).strip() in secret_keys] if isinstance(raw_clear, list) else []

        save_fulfillment_upstream_config(uid, clean_fields, delete=False, clear_keys=clear_keys)
        return True, f"供货商 {uid} 配置已保存"

    def test_upstream_balance(self, upstream_id: str) -> tuple[bool, str, Optional[dict[str, Any]]]:
        """实时检测上游供货商连通性与真实余额（兼作 ACG-Faka 连续 7 天防关闭保活心跳）。"""
        uid = str(upstream_id or "").strip()
        upstreams = load_fulfillment_upstreams()
        cfg = dict(upstreams.get(uid) or {})
        if not cfg:
            return False, f"未找到供货商 {uid} 的配置", None
        atype = str(cfg.get("adapter_type") or "acg_faka").strip()
        cls = ADAPTER_REGISTRY.get(atype)
        if cls is None:
            return False, f"未知的协议类型：{atype}", None

        missing = [
            str(f.get("label") or f.get("key"))
            for f in cls.config_fields
            if f.get("required") and not str(cfg.get(str(f.get("key") or "")) or "").strip()
        ]
        if missing:
            msg = f"尚未填写必填凭证：{'、'.join(missing)}（点击「配置接口」补全后即可查真实余额与自动下单）"
            return False, msg, {"ok": False, "missing_fields": missing, "message": msg, "elapsed_ms": 0}

        t0 = time.perf_counter()
        adapter = create_adapter(atype, upstream_id=uid, config=cfg, store=self.store)
        bal = adapter.check_balance()
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        dumped = bal.model_dump(mode="json")
        dumped["elapsed_ms"] = elapsed_ms
        return bal.ok, bal.message or ("连通正常" if bal.ok else "检测失败"), dumped

    def fetch_upstream_catalog(
        self,
        upstream_id: str,
        *,
        keyword: str = "",
        limit: int = 100,
    ) -> dict[str, Any]:
        """只读拉取指定供货商在售商品清单（价格、库存与货号），供选品与一键绑定。"""
        uid = str(upstream_id or "").strip()
        if uid == "local":
            adapter = create_adapter("local_stock", upstream_id="local", config={}, store=self.store)
            t0 = time.perf_counter()
            res = adapter.list_catalog(keyword=keyword, limit=limit)
            res["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
            return res

        upstreams = load_fulfillment_upstreams()
        cfg = dict(upstreams.get(uid) or {})
        if not cfg:
            return {"ok": False, "supported": False, "items": [], "total": 0, "message": f"未找到供货商 {uid}"}
        atype = str(cfg.get("adapter_type") or "acg_faka").strip()
        if atype not in ADAPTER_REGISTRY:
            return {"ok": False, "supported": False, "items": [], "total": 0, "message": f"不支持的协议：{atype}"}

        t0 = time.perf_counter()
        adapter = create_adapter(atype, upstream_id=uid, config=cfg, store=self.store)
        res = adapter.list_catalog(keyword=keyword, limit=limit)
        res["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
        res["upstream_id"] = uid
        res["adapter_type"] = atype
        return res

    def inspect_upstream_sku(self, upstream_id: str, remote_sku_id: str) -> dict[str, Any]:
        """精准查询某个供货商单品的实时价格、精确库存与标准绑定货号（如 629:31DFD993A23E8DDB）。"""
        uid = str(upstream_id or "").strip()
        sku = str(remote_sku_id or "").strip()
        if not sku:
            return {"ok": False, "error_msg": "请提供商品 ID 或货号"}
        upstreams = load_fulfillment_upstreams()
        cfg = dict(upstreams.get(uid) or {})
        if not cfg:
            return {"ok": False, "error_msg": f"未找到供货商 {uid}"}
        atype = str(cfg.get("adapter_type") or "acg_faka").strip()
        if atype not in ADAPTER_REGISTRY:
            return {"ok": False, "error_msg": f"不支持的协议：{atype}"}
        t0 = time.perf_counter()
        adapter = create_adapter(atype, upstream_id=uid, config=cfg, store=self.store)
        res = adapter.inspect_sku(sku)
        res["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
        res["upstream_id"] = uid
        res["adapter_type"] = atype
        return res

    # ---------------- 下游收款渠道脚手架（16688 / 链动小铺，与上游供货商平行） ----------------

    @staticmethod
    def _detect_downstream_platform(url: str) -> str:
        low = str(url or "").strip().lower()
        if "16688.com.cn" in low:
            return "faka_16688"
        if "wzyp.cn" in low or "ldxp.cn" in low:
            return "ldxp"
        return "external" if low.startswith(("http://", "https://")) else ""

    def list_downstream_channels(self) -> list[dict[str, Any]]:
        """
        返回已对接的下游收款渠道清单（与 list_upstreams_masked 对称）：
        - 复用既有 channels/ 底座，不新增多余表结构；
        - 预留后续订单拉取/经营分析挂载点，当前仅做最核心的在线检测、在售货架读取与链接存活性校验。
        """
        items = (
            list(self.item_store.list_all_items(only_managed=False, limit=300))
            if (self.item_store is not None and hasattr(self.item_store, "list_all_items"))
            else (list(self.item_store.list_items()) if self.item_store is not None else [])
        )
        linked_by_plat: dict[str, list[dict[str, Any]]] = {"faka_16688": [], "ldxp": []}
        for it in items:
            plat = self._detect_downstream_platform(it.url)
            if plat in linked_by_plat:
                linked_by_plat[plat].append({"slug": it.slug, "title": it.title, "url": it.url, "price": it.price})

        registry = (
            {
                "platform": "faka_16688",
                "label": "16688 卡网",
                "home_url": "https://www.16688.com.cn",
                "login_hint": "如会话掉线，在工作台或终端运行 python run_16688.py --mode login 续签",
                "capabilities": ["verify_auth", "list_goods", "verify_link"],
            },
            {
                "platform": "ldxp",
                "label": "链动小铺 (wzyp.cn)",
                "home_url": "https://wzyp.cn",
                "login_hint": "如会话掉线，在工作台或终端运行 python run_ldxp.py 续签",
                "capabilities": ["verify_auth", "list_goods", "verify_link"],
            },
        )
        out: list[dict[str, Any]] = []
        for meta in registry:
            linked = linked_by_plat.get(meta["platform"]) or []
            out.append({**meta, "linked_count": len(linked), "linked_products": linked})
        return out

    def inspect_downstream_channel(self, platform: str) -> dict[str, Any]:
        """只读检测下游收款平台登录态并拉取自营商品清单（按平台隔离故障域，绝不静默写操作）。"""
        from channels import create_channel_client
        from channels.schema import (
            ChannelAuthError,
            ChannelChallengeError,
            ChannelValidationError,
            normalize_channel_platform,
        )

        try:
            plat = normalize_channel_platform(platform)
        except ChannelValidationError as exc:
            return {"ok": False, "platform": str(platform or ""), "status": "INVALID", "detail": str(exc), "goods": []}

        t0 = time.perf_counter()
        try:
            with create_channel_client(plat, auto_refresh_auth=False) as client:
                health = client.verify_auth()
                if not (health.ok and health.auth_valid):
                    return {
                        "ok": False,
                        "platform": plat,
                        "status": "AUTH_EXPIRED",
                        "merchant_id": str(health.merchant_id or ""),
                        "detail": str(health.detail or "商户登录态已过期"),
                        "goods_total": 0,
                        "goods": [],
                        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                    }
                total, rows = client.list_goods(page=1, page_size=50, self_only=True)
                goods_list = [
                    {
                        "goods_id": g.goods_id,
                        "name": g.name,
                        "price": g.price,
                        "on_shelf": g.on_shelf,
                        "stock_count": g.stock_count,
                        "item_url": g.item_url,
                    }
                    for g in rows
                ]
                return {
                    "ok": True,
                    "platform": plat,
                    "status": "ONLINE",
                    "merchant_id": str(health.merchant_id or ""),
                    "detail": str(health.detail or "在线"),
                    "goods_total": int(total),
                    "goods": goods_list,
                    "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                }
        except ChannelAuthError as exc:
            return {
                "ok": False,
                "platform": plat,
                "status": "AUTH_EXPIRED",
                "merchant_id": "",
                "detail": str(exc),
                "goods_total": 0,
                "goods": [],
                "elapsed_ms": int((time.perf_counter() - t0) * 1000),
            }
        except ChannelChallengeError as exc:
            return {
                "ok": False,
                "platform": plat,
                "status": "CHALLENGE_BLOCKED",
                "merchant_id": "",
                "detail": str(exc),
                "goods_total": 0,
                "goods": [],
                "elapsed_ms": int((time.perf_counter() - t0) * 1000),
            }
        except Exception as exc:
            return {
                "ok": False,
                "platform": plat,
                "status": "ERROR",
                "merchant_id": "",
                "detail": str(exc),
                "goods_total": 0,
                "goods": [],
                "elapsed_ms": int((time.perf_counter() - t0) * 1000),
            }

    def verify_downstream_link(self, *, url: str = "", product_id: str = "") -> dict[str, Any]:
        """只读校验指定收款链接（或商品当前绑定链接）在下游平台是否真实存在、在售、现价与库存。"""
        target_url = str(url or "").strip()
        sell_price: Optional[float] = None
        pid = str(product_id or "").strip()
        if pid and self.item_store is not None:
            item = (
                self.item_store.get_any_by_slug(pid)
                if hasattr(self.item_store, "get_any_by_slug")
                else self.item_store.get_by_slug(pid)
            )
            if item is not None:
                if not target_url:
                    target_url = str(item.url or "").strip()
                sell_price = item.price_value

        if not target_url:
            return {"ok": False, "exists": False, "platform": "", "error_msg": "尚未填写收款平台链接"}

        plat = self._detect_downstream_platform(target_url)
        if plat not in ("faka_16688", "ldxp"):
            return {
                "ok": True,
                "exists": True,
                "platform": plat or "external",
                "url": target_url,
                "note": "外部非 16688/链动 链接，已确认 URL 格式合法",
                "elapsed_ms": 0,
            }

        t0 = time.perf_counter()
        goods_id = extract_16688_goods_no(target_url) if plat == "faka_16688" else extract_ldxp_goods_key(target_url)
        if not goods_id:
            return {
                "ok": False,
                "exists": False,
                "platform": plat,
                "url": target_url,
                "error_msg": "无法从链接中识别商品编号",
                "elapsed_ms": int((time.perf_counter() - t0) * 1000),
            }

        adapter = create_adapter(plat, upstream_id=f"downstream_{plat}", config={})
        q = adapter.quote(goods_id)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        exists = bool(q.available or q.unit_price is not None)
        price_match: Optional[bool] = None
        if sell_price is not None and q.unit_price is not None:
            price_match = abs(float(sell_price) - float(q.unit_price)) < 0.01

        return {
            "ok": exists,
            "exists": exists,
            "on_shelf": bool(q.available),
            "platform": plat,
            "goods_id": goods_id,
            "url": target_url,
            "title": q.title,
            "price": q.unit_price,
            "currency": q.currency or "CNY",
            "stock": q.stock,
            "sell_price": sell_price,
            "price_match": price_match,
            "error_code": q.error_code,
            "error_msg": q.error_msg,
            "elapsed_ms": elapsed_ms,
        }

    def bind_product_downstream_url(self, slug: str, url: str) -> tuple[bool, str]:
        """仅更新指定商品的下游收款链接，不触碰其余展示与履约字段（最小职责变更）。"""
        if self.item_store is None:
            return False, "未连接商品数据库"
        cleaned_slug = str(slug or "").strip()
        cleaned_url = str(url or "").strip()
        if not cleaned_slug:
            return False, "请选择要绑定的本店商品"
        if not cleaned_url or not is_valid_buy_url(cleaned_url):
            return False, "收款链接必须是有效的 http(s) 商品网址"
        existing = (
            self.item_store.get_any_by_slug(cleaned_slug)
            if hasattr(self.item_store, "get_any_by_slug")
            else self.item_store.get_by_slug(cleaned_slug)
        )
        if existing is None:
            return False, f"未找到商品 {cleaned_slug}"
        updated = existing.model_copy(update={"url": cleaned_url})
        self.item_store.save_item(updated)
        return True, f"已将「{existing.title}」的收款链接更新为 {cleaned_url}"

    # ---------------- 货源绑定与实时询价（模块 3 & 4） ----------------

    def save_source_binding(self, body: Mapping[str, Any]) -> tuple[bool, str, Optional[dict[str, Any]]]:
        atype = str(body.get("adapter_type") or "").strip()
        if atype not in ADAPTER_REGISTRY:
            return False, f"不支持的适配器类型: {atype}", None
        pid = str(body.get("product_id") or "").strip()
        if not pid:
            return False, "请选择要绑定的商品", None
        bid = str(body.get("binding_id") or "").strip()
        kwargs: dict[str, Any] = {
            "product_id": pid,
            "priority": int(body.get("priority") or 1),
            "adapter_type": atype,
            "upstream_id": str(body.get("upstream_id") or "").strip(),
            "remote_sku_id": str(body.get("remote_sku_id") or "").strip(),
            "max_cost": float(body.get("max_cost") or 0.0),
            "cost_currency": str(body.get("cost_currency") or "CNY").strip().upper() or "CNY",
            "low_stock_threshold": max(0, int(body.get("low_stock_threshold") or 0)),
            "enabled": bool(body.get("enabled", True)),
            "note": str(body.get("note") or "").strip(),
        }
        if bid:
            kwargs["binding_id"] = bid
        saved = self.store.upsert_source_binding(ProductSourceBinding(**kwargs))
        return True, "货源绑定已保存", saved.model_dump(mode="json")

    def toggle_source_binding(self, binding_id: str, enabled: bool) -> tuple[bool, str, Optional[dict[str, Any]]]:
        existing = self.store.get_source_binding(str(binding_id or "").strip())
        if existing is None:
            return False, "未找到该货源绑定", None
        existing.enabled = bool(enabled)
        saved = self.store.upsert_source_binding(existing)
        return True, "已更新", saved.model_dump(mode="json")

    def delete_source_binding(self, binding_id: str) -> tuple[bool, str]:
        ok = self.store.delete_source_binding(str(binding_id or "").strip())
        return (True, "已删除") if ok else (False, "未找到该货源绑定")

    def test_binding_quote(self, binding_id: str) -> tuple[bool, str, Optional[dict[str, Any]]]:
        binding = self.store.get_source_binding(str(binding_id or "").strip())
        if binding is None:
            return False, "未找到该货源绑定", None
        upstreams = load_fulfillment_upstreams()
        cfg = dict(upstreams.get(binding.upstream_id) or {}) if binding.upstream_id else {}
        if binding.adapter_type == "local_stock":
            cfg.setdefault("currency", binding.cost_currency)
        t0 = time.perf_counter()
        adapter = create_adapter(
            binding.adapter_type,
            upstream_id=binding.upstream_id,
            config=cfg,
            store=self.store,
        )
        q = adapter.quote(binding.remote_sku_id or binding.product_id)
        dumped = q.model_dump(mode="json")
        dumped["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
        dumped["over_limit"] = bool(
            binding.max_cost > 0
            and q.unit_price is not None
            and q.unit_price > binding.max_cost + 1e-9
        )
        dumped["max_cost"] = binding.max_cost
        dumped["binding_id"] = binding.binding_id
        return True, "询价完成", dumped

    def test_product_quotes(self, product_id: str) -> dict[str, Any]:
        """并发查询指定商品下全部货源的实时价格、库存与预估毛利。"""
        pid = str(product_id or "").strip()
        bindings = self.store.list_source_bindings(product_id=pid)
        sell_price: Optional[float] = None
        sell_currency = "CNY"
        if self.item_store is not None:
            item = (
                self.item_store.get_any_by_slug(pid)
                if hasattr(self.item_store, "get_any_by_slug")
                else self.item_store.get_by_slug(pid)
            )
            if item is not None:
                sell_price = item.price_value
                sell_currency = item.currency or "CNY"

        if not bindings:
            return {"ok": True, "product_id": pid, "sell_price": sell_price, "currency": sell_currency, "quotes": {}}

        def _probe(b: ProductSourceBinding) -> tuple[str, dict[str, Any]]:
            _, msg, q = self.test_binding_quote(b.binding_id)
            out = dict(q or {"available": False, "error_msg": msg})
            if (
                sell_price is not None
                and out.get("unit_price") is not None
                and (not out.get("currency") or out.get("currency") == sell_currency)
            ):
                profit = round(float(sell_price) - float(out["unit_price"]), 2)
                out["estimated_profit"] = profit
                out["margin_pct"] = round((profit / float(sell_price)) * 100.0, 1) if sell_price > 0 else 0.0
            return b.binding_id, out

        results: dict[str, dict[str, Any]] = {}
        workers = min(4, len(bindings))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for bid, payload in pool.map(_probe, bindings):
                results[bid] = payload
        return {
            "ok": True,
            "product_id": pid,
            "sell_price": sell_price,
            "currency": sell_currency,
            "quotes": results,
        }

    def dry_run_product(self, product_id: str) -> dict[str, Any]:
        """零扣款模拟出货推演：真实遍历该商品当前启用货源、核验库存/限价并返回命中链路。"""
        pid = str(product_id or "").strip()
        if not pid:
            return {"ok": False, "message": "商品标识不能为空"}
        t0 = time.perf_counter()
        res = self.procurement.fulfill(pid, request_id=f"DRY_RUN_{pid}", dry_run=True)
        dumped = res.model_dump(mode="json")
        dumped["ok"] = res.status.value == "SUCCESS"
        dumped["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
        return dumped

    def reorder_source_bindings(self, product_id: str, binding_ids: list[str]) -> tuple[bool, str]:
        """按给定顺序重写指定商品下货源绑定的 priority (1..N)。"""
        pid = str(product_id or "").strip()
        existing = self.store.list_source_bindings(product_id=pid)
        by_id = {b.binding_id: b for b in existing}
        ordered: list[ProductSourceBinding] = []
        seen: set[str] = set()
        for raw_bid in binding_ids:
            bid = str(raw_bid or "").strip()
            if bid in by_id and bid not in seen:
                ordered.append(by_id[bid])
                seen.add(bid)
        for b in existing:
            if b.binding_id not in seen:
                ordered.append(b)
        for idx, b in enumerate(ordered, start=1):
            if b.priority != idx:
                b.priority = idx
                self.store.upsert_source_binding(b)
        return True, "货源顺位已更新"

    def list_orders_enriched(
        self,
        *,
        product_id: str = "",
        request_id: str = "",
        status: str = "",
        limit: int = 60,
    ) -> list[dict[str, Any]]:
        """返回最近采购流水审计记录（含询价、实付成本、上游单号与跳源原因）。"""
        rows = self.store.list_orders(
            product_id=product_id.strip() or None,
            request_id=request_id.strip() or None,
            status=status.strip() or None,
            limit=min(max(1, int(limit or 60)), 200),
        )
        return [
            {
                "order_id": o.order_id,
                "request_id": o.request_id,
                "product_id": o.product_id,
                "priority": o.priority,
                "adapter_type": o.adapter_type,
                "upstream_id": o.upstream_id,
                "remote_sku_id": o.remote_sku_id,
                "status": o.status.value,
                "quoted_price": o.quoted_price,
                "quoted_currency": o.quoted_currency,
                "actual_cost": o.actual_cost,
                "currency": o.currency,
                "upstream_order_id": o.upstream_order_id,
                "error_code": o.error_code,
                "error_msg": o.error_msg,
                "created_at": o.created_at.isoformat(),
            }
            for o in rows
        ]

    # ---------------- 自有库存管理（模块 4 local_stock） ----------------

    def import_local_stock(
        self,
        *,
        product_id: str,
        lines_text: str,
        batch_id: str = "",
        auto_bind_priority1: bool = True,
        low_stock_threshold: int = 3,
    ) -> tuple[bool, str, dict[str, Any]]:
        pid = str(product_id or "").strip()
        lines = [ln.strip() for ln in str(lines_text or "").splitlines() if ln.strip()]
        if not pid or not lines:
            return False, "请选择商品并输入至少 1 行有效存货卡密", {}
        added = self.store.add_local_stock(pid, lines, batch_id=str(batch_id or "").strip())
        auto_bound = False
        if auto_bind_priority1:
            existing = self.store.list_source_bindings(product_id=pid)
            if not any(b.adapter_type == "local_stock" for b in existing):
                self.store.upsert_source_binding(
                    ProductSourceBinding(
                        product_id=pid,
                        priority=1,
                        adapter_type="local_stock",
                        upstream_id="local",
                        remote_sku_id=pid,
                        max_cost=0.0,
                        cost_currency="CNY",
                        low_stock_threshold=max(0, int(low_stock_threshold)),
                        enabled=True,
                        note="自动绑定：优先发自有存货",
                    )
                )
                auto_bound = True
        avail = self.store.count_local_stock(pid)
        msg = f"已导入 {added} 件库存卡密（当前可用 {avail} 件）" + ("，并已自动绑定为 Priority=1" if auto_bound else "")
        return True, msg, {"added": added, "available": avail, "auto_bound": auto_bound}

    def list_local_stock(self, product_id: str = "", status: str = "AVAILABLE", limit: int = 80) -> list[dict[str, Any]]:
        rows = self.store.list_local_stock(
            product_id=product_id.strip() or None,
            status=status.strip() or None,
            limit=min(max(1, int(limit or 80)), 200),
        )
        return [
            {
                "item_id": r.item_id,
                "product_id": r.product_id,
                "content": r.content,
                "status": r.status.value,
                "batch_id": r.batch_id,
                "used_by_request_id": r.used_by_request_id,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]

    def delete_local_stock_item(self, item_id: str) -> tuple[bool, str]:
        ok = self.store.delete_local_stock_item(str(item_id or "").strip())
        return (True, "已删除该条未使用的存货卡密") if ok else (False, "未找到该存货或已发出不可删除")

    # ---------------- 密钥生命周期管理（严格显式意图 + Fail-Closed 防呆） ----------------

    def list_keys_enriched(self, *, status: str = "", product_id: str = "", q: str = "", limit: int = 80) -> list[dict[str, Any]]:
        keys = self.store.list_keys(
            product_id=product_id.strip() or None,
            status=status.strip() or None,
            q=q.strip() or None,
            limit=min(max(1, int(limit or 80)), 200),
        )
        title_cache: dict[str, str] = {}
        links_cache: dict[str, list[str]] = {}
        rows: list[dict[str, Any]] = []
        for k in keys:
            pid = k.product_id
            if pid not in title_cache:
                item = None
                if self.item_store is not None:
                    item = (
                        self.item_store.get_any_by_slug(pid)
                        if hasattr(self.item_store, "get_any_by_slug")
                        else self.item_store.get_by_slug(pid)
                    )
                title_cache[pid] = item.title if item else pid
                links_cache[pid] = self.redeem._build_retail_assist_links(pid) if self.redeem is not None else []
            rows.append(
                {
                    "key_code": k.key_code,
                    "product_id": pid,
                    "product_title": title_cache[pid],
                    "status": k.status.value,
                    "channel": k.channel,
                    "batch_id": k.batch_id,
                    "buyer_input": k.buyer_input,
                    "delivery_payload": k.delivery_payload,
                    "redeem_ip": k.redeem_ip,
                    "note": k.note,
                    "retail_links": links_cache[pid],
                    "created_at": k.created_at.isoformat(),
                    "locked_at": k.locked_at.isoformat() if k.locked_at else "",
                    "redeemed_at": k.redeemed_at.isoformat() if k.redeemed_at else "",
                }
            )
        return rows

    def generate_keys(
        self,
        *,
        product_id: str,
        count: int,
        channel: str = "",
        batch_id: str = "",
        base_redeem_url: str = "",
    ) -> dict[str, Any]:
        if self.redeem is None:
            raise RuntimeError("商品库未连接，无法生成密钥")
        return self.redeem.generate_keys(
            product_id,
            count,
            channel=channel,
            batch_id=batch_id,
            base_redeem_url=base_redeem_url,
        )

    def deliver_key(self, key_code: str, delivery_payload: str, *, note: str = "") -> tuple[bool, str, Optional[dict[str, Any]]]:
        """显式发货：将 PENDING_MANUAL 或 LOCKED 密钥完结为 DELIVERED；已交付单则安全修订交付内容但不回退状态。"""
        if self.redeem is None:
            return False, "服务未就绪", None
        code = normalize_key_code(key_code)
        payload = str(delivery_payload or "").strip()
        if not code or not payload:
            return False, "密钥与发货卡密内容均不能为空", None

        current = self.store.get_key(code)
        if current is None:
            return False, f"密钥 {code} 不存在", None

        if current.status in (KeyStatus.PENDING_MANUAL, KeyStatus.LOCKED):
            ok, msg, updated = self.redeem.complete_manual_key(code, payload, note=note or "人工发货")
            return ok, msg, ({"key_code": updated.key_code, "status": updated.status.value, "delivery_payload": updated.delivery_payload} if updated else None)

        if current.status == KeyStatus.DELIVERED:
            # 防呆：允许更正已发卡密（如补发换号），但严禁把 DELIVERED 降级回 UNUSED/VOIDED
            updated = self.store.admin_update_key(
                code,
                status=None,
                delivery_payload=payload,
                note=note or current.note or "已更正交付内容",
            )
            return (
                True,
                f"密钥 {code} 交付内容已更新（保持 DELIVERED 状态与原提货时间凭据）",
                {"key_code": updated.key_code, "status": updated.status.value, "delivery_payload": updated.delivery_payload} if updated else None,
            )

        if current.status == KeyStatus.UNUSED:
            return False, f"密钥 {code} 尚未被买家提货（UNUSED），请等买家提交提货后再发货；如需作废请点「作废」", None

        return False, f"密钥 {code} 已作废（VOIDED），不可发货", None

    def deliver_key_from_ldxp(self, key_code: str, trade_no: str) -> tuple[bool, str, Optional[dict[str, Any]]]:
        code = normalize_key_code(key_code)
        tno = str(trade_no or "").strip()
        if not code or not tno:
            return False, "密钥与链动订单号 trade_no 不能为空", None
        adapter = create_adapter("ldxp", upstream_id="ldxp_retail", config={})
        pulled = adapter.query_order(upstream_order_id=tno)
        if pulled.outcome != PurchaseOutcome.SUCCESS or not pulled.display_text:
            return False, f"暂未拉取到链动订单卡密：{pulled.error_msg or pulled.outcome.value}", None
        return self.deliver_key(code, pulled.display_text, note=f"链动订单 {tno} 一键回填")

    def void_key(self, key_code: str, *, reason: str = "") -> tuple[bool, str, str]:
        if self.redeem is None:
            return False, "服务未就绪", ""
        ok, msg, key = self.redeem.void_key(key_code, reason=reason)
        return ok, msg, (key.status.value if key else "")

    def reset_stuck_lock(self, key_code: str, *, note: str = "") -> tuple[bool, str, str]:
        if self.redeem is None:
            return False, "服务未就绪", ""
        ok, msg, key = self.redeem.reset_stuck_lock(key_code, note=note)
        return ok, msg, (key.status.value if key else "")

    # ---------------- 告警与配置 ----------------

    def list_alerts(self, *, unacked_only: bool = False, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.store.list_alerts(unacked_only=unacked_only, limit=limit)
        return [
            {
                "alert_id": a.alert_id,
                "level": a.level.value,
                "category": a.category,
                "title": a.title,
                "message": a.message,
                "product_id": a.product_id,
                "request_id": a.request_id,
                "acknowledged": a.acknowledged,
                "created_at": a.created_at.isoformat(),
            }
            for a in rows
        ]

    def ack_alert(self, alert_id: str) -> bool:
        return self.store.ack_alert(str(alert_id or "").strip())

    def save_settings(self, fields: Mapping[str, Any]) -> tuple[bool, str]:
        path = save_fulfillment_settings(fields)
        return True, f"配置已保存（{path}），立即生效"

    def test_wechat(self, *, spt_override: str = "") -> tuple[bool, str]:
        return self.notifier.send_test(spt_override=spt_override)
