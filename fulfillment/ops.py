# -*- coding: utf-8 -*-
"""运维管理统一服务层（SSOT）：供手机/公网 /manage 与本机工作台共享，消除双胞胎业务逻辑。"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import ipaddress
import threading
import time
from typing import Any, Mapping, Optional
from urllib.parse import urlsplit

from catalog.service import build_manual_item
from catalog.sync import is_valid_buy_url
from core.config_loader import (
    load_channel_accounts,
    load_fulfillment_config,
    load_fulfillment_upstreams,
    mask_secret,
    save_channel_account,
    save_fulfillment_settings,
    save_fulfillment_upstream_config,
)
from core.human_http import READ_CACHE, SESSION_POOL, get_http_safety_snapshot
from fulfillment.adapters import ADAPTER_REGISTRY, create_adapter, list_adapter_metadata
from fulfillment.adapters.faka_16688 import extract_16688_goods_no
from fulfillment.adapters.ldxp import extract_ldxp_goods_key
from fulfillment.direct_buy import DirectBuyService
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
        autopilot: Optional[Any] = None,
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
        self.autopilot = autopilot
        self.direct_buy = (
            autopilot.direct_buy
            if (autopilot is not None and getattr(autopilot, "direct_buy", None) is not None)
            else DirectBuyService(
                store,
                item_store=item_store,
                notifier=self.notifier,
            )
        )

    # ---------------- 总览与统计 ----------------

    @staticmethod
    def _is_public_redeem_base_url(raw_url: str) -> bool:
        """判断提货页主域名是否为公网可访问地址（拦截空值、localhost 与内网局域网 IP 误推外部平台）。"""
        url = str(raw_url or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            return False
        host = (urlsplit(url).hostname or "").strip().lower()
        if not host or host in ("localhost", "0.0.0.0") or host.endswith(".local"):
            return False
        try:
            ip_obj = ipaddress.ip_address(host)
            return not (ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved)
        except ValueError:
            return "." in host

    _PUBLIC_IP_LOCK = threading.Lock()
    _PUBLIC_IP_CACHE: dict[str, Any] = {"ip": "", "fetched_at": 0.0, "source": ""}

    def get_outbound_public_ip(self, *, force_refresh: bool = False) -> dict[str, Any]:
        """只读探测本机当前公网出口 IP（带 5 分钟缓存，便于供货商开放平台一键填 IP 白名单）。"""
        now = time.time()
        with self._PUBLIC_IP_LOCK:
            cached_ip = str(self._PUBLIC_IP_CACHE.get("ip") or "")
            fetched_at = float(self._PUBLIC_IP_CACHE.get("fetched_at") or 0.0)
            if cached_ip and not force_refresh and (now - fetched_at) < 300:
                return {"ok": True, "ip": cached_ip, "source": str(self._PUBLIC_IP_CACHE.get("source") or ""), "cached": True}

        probes = (
            ("ipify", "https://api.ipify.org?format=json", True),
            ("ipinfo", "https://ipinfo.io/ip", False),
            ("myip_cn", "https://4.ipw.cn", False),
        )
        last_err = ""
        client = SESSION_POOL.get_httpx_client("public_ip_probe", timeout=3.5)
        for name, url, is_json in probes:
            try:
                resp = client.get(url, headers={"Accept": "application/json, text/plain"})
                if resp.status_code != 200:
                    last_err = f"{name} HTTP {resp.status_code}"
                    continue
                candidate = str((resp.json() or {}).get("ip") or "").strip() if is_json else resp.text.strip()
                # 严格验证为合法公网 IP，防脏响应污染白名单输入
                ip_obj = ipaddress.ip_address(candidate)
                if ip_obj.is_private or ip_obj.is_loopback:
                    last_err = f"{name} 返回非公网地址"
                    continue
                with self._PUBLIC_IP_LOCK:
                    self._PUBLIC_IP_CACHE.update({"ip": str(ip_obj), "fetched_at": time.time(), "source": name})
                return {"ok": True, "ip": str(ip_obj), "source": name, "cached": False}
            except Exception as exc:
                last_err = f"{name}: {exc}"
        return {"ok": False, "ip": "", "error": last_err or "公网 IP 探测超时，请手工查询后填入"}

    def get_settings_view(self) -> dict[str, Any]:
        cfg = load_fulfillment_config()
        base_url = str(cfg.get("redeem_base_url") or "")
        raw_bal_thr = cfg.get("low_balance_threshold", 30.0)
        try:
            low_bal = float(raw_bal_thr) if raw_bal_thr not in (None, "") else 30.0
        except (TypeError, ValueError):
            low_bal = 30.0
        raw_shelf_thr = cfg.get("shelf_low_stock_threshold", 3)
        try:
            shelf_thr = int(raw_shelf_thr) if raw_shelf_thr not in (None, "") else 3
        except (TypeError, ValueError):
            shelf_thr = 3
        return {
            "store_db": str(cfg.get("store_db") or ""),
            "redeem_base_url": base_url,
            "redeem_base_url_is_public": self._is_public_redeem_base_url(base_url),
            "wxpusher_spt_masked": mask_secret(cfg.get("wxpusher_spt")),
            "manage_password_set": bool(str(cfg.get("manage_password") or "").strip()),
            "support_contact": str(cfg.get("support_contact") or ""),
            "rate_limit_per_min": int(cfg.get("rate_limit_per_min") or 20),
            "lock_timeout_seconds": int(cfg.get("lock_timeout_seconds") or 60),
            "low_balance_threshold": low_bal,
            "shelf_low_stock_threshold": shelf_thr,
            "autopilot_enabled": bool(cfg.get("autopilot_enabled", True)),
            "default_buyer_email": str(cfg.get("default_buyer_email") or "").strip(),
            "paybox_webhook_url": str(cfg.get("paybox_webhook_url") or "").strip(),
            "paybox_webhook_secret_masked": mask_secret(cfg.get("paybox_webhook_secret")),
        }

    def get_dashboard_summary(self) -> dict[str, Any]:
        settings_view = self.get_settings_view()
        key_summary = self.store.count_keys_summary()
        stuck_locks = self.store.list_stuck_locked_keys(timeout_seconds=settings_view["lock_timeout_seconds"])
        unacked_alerts = self.store.list_alerts(unacked_only=True, limit=50)
        stock_all = self.store.count_local_stock_all()
        total_stock = sum(int(v.get("available") or 0) for v in stock_all.values())
        dbuy_pending = len(
            self.store.list_direct_buy_jobs(status="AWAITING_PAYMENT,AWAITING_TRADE_NO", limit=50)
        )
        dbuy_audit = len(
            self.store.list_direct_buy_jobs(status="PARTIAL_AUDIT", limit=50)
        )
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
            "direct_buy_pending_count": dbuy_pending,
            "direct_buy_audit_count": dbuy_audit,
            "settings": settings_view,
            "adapters": list_adapter_metadata(),
            "autopilot": self.autopilot.snapshot() if self.autopilot is not None else {"running": False},
            "http_safety": get_http_safety_snapshot(),
        }

    def run_autopilot_once(self, *, scope: str = "all") -> dict[str, Any]:
        """立即执行一次后台巡检（悬单核查 / 上游 7 天保活与余额 / 下游多账号会话与低库存）。"""
        if self.autopilot is not None:
            return {"ok": True, **self.autopilot.run_once(scope=scope, force_paused=True)}
        if self.redeem is None:
            return {"ok": False, "error": "履约服务未就绪"}
        from fulfillment.autopilot import ShopAutopilot

        runner = ShopAutopilot(self.redeem, notifier=self.notifier)
        return {"ok": True, **runner.run_once(scope=scope, force_paused=True)}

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

    # ---------------- 下游收款多平台 × 多账号体系（与上游供货对称隔离） ----------------

    _LOGIN_JOBS_LOCK = threading.Lock()
    _LOGIN_JOBS: dict[str, dict[str, Any]] = {}
    _LOGIN_STOPS: dict[str, threading.Event] = {}

    @staticmethod
    def _detect_downstream_platform(url: str) -> str:
        from channels.registry import detect_channel_platform_from_url

        return detect_channel_platform_from_url(url)

    def list_downstream_platforms(self) -> list[dict[str, Any]]:
        """返回已适配的下游收款平台驱动元数据（供前端动态渲染新增账号表单）。"""
        from channels.registry import list_supported_channel_platforms

        return list_supported_channel_platforms()

    def _get_login_job_snapshot(self, account_id: str) -> dict[str, Any]:
        with self._LOGIN_JOBS_LOCK:
            job = self._LOGIN_JOBS.get(account_id)
            return dict(job) if isinstance(job, Mapping) else {"state": "idle", "phase": "", "message": ""}

    def list_downstream_accounts(self) -> list[dict[str, Any]]:
        """
        返回全部下游收款账号清单（支持同平台多账号，凭证全量脱敏，与 list_upstreams_masked 对称）：
        - 自动发现既有 default_16688 / default_ldxp 会话；
        - 每个账号拥有独立 alias（人话备注）、独立浏览器会话目录与独立故障域。
        """
        from channels.registry import CHANNEL_PLATFORM_SPECS, resolve_account_profile_dir

        accounts = load_channel_accounts(include_legacy_defaults=True)
        items = (
            list(self.item_store.list_all_items(only_managed=False, limit=300))
            if (self.item_store is not None and hasattr(self.item_store, "list_all_items"))
            else (list(self.item_store.list_items()) if self.item_store is not None else [])
        )
        linked_by_plat: dict[str, list[dict[str, Any]]] = {}
        for it in items:
            plat = self._detect_downstream_platform(it.url)
            if plat in CHANNEL_PLATFORM_SPECS:
                linked_by_plat.setdefault(plat, []).append(
                    {"slug": it.slug, "title": it.title, "url": it.url, "price": it.price}
                )

        out: list[dict[str, Any]] = []
        for aid, cfg in accounts.items():
            plat = str(cfg.get("platform") or "").strip()
            spec = CHANNEL_PLATFORM_SPECS.get(plat) or {}
            pdir = resolve_account_profile_dir(aid, cfg)
            has_profile = pdir.exists() and pdir.is_dir() and any(pdir.iterdir()) if pdir.exists() else False
            has_creds = bool(str(cfg.get("token") or "").strip() or str(cfg.get("cookie") or "").strip())
            linked = linked_by_plat.get(plat) or []
            out.append(
                {
                    "account_id": aid,
                    "platform": plat,
                    "platform_label": str(spec.get("label") or plat),
                    "short_label": str(spec.get("short_label") or plat),
                    "alias": str(cfg.get("alias") or aid),
                    "note": str(cfg.get("note") or ""),
                    "base_url": str(cfg.get("base_url") or spec.get("default_base_url") or ""),
                    "profile_dir": str(pdir),
                    "has_profile": bool(has_profile),
                    "has_credentials": bool(has_creds),
                    "token_masked": mask_secret(cfg.get("token")),
                    "cookie_masked": mask_secret(cfg.get("cookie")),
                    "device_key": str(cfg.get("device_key") or ""),
                    "visitor_key": str(cfg.get("visitor_key") or ""),
                    "enabled": bool(cfg.get("enabled", True)),
                    "is_legacy_default": bool(cfg.get("is_legacy_default", False)),
                    "capabilities": list(spec.get("capabilities") or []),
                    "login_tip": str(spec.get("login_tip") or ""),
                    "login_job": self._get_login_job_snapshot(aid),
                    "linked_count": len(linked),
                    "linked_products": linked,
                }
            )
        return out

    # 兼容别名
    def list_downstream_channels(self) -> list[dict[str, Any]]:
        return self.list_downstream_accounts()

    def _resolve_downstream_account(self, account_id: str) -> tuple[str, Optional[dict[str, Any]]]:
        """按 account_id 精确查找下游账号；兼容直接传平台名（如 faka_16688 / ldxp）匹配首个同平台账号。"""
        raw = str(account_id or "").strip()
        accounts = load_channel_accounts(include_legacy_defaults=True)
        if raw in accounts:
            return raw, accounts[raw]
        # 向后兼容：允许传平台标识匹配默认账号
        for cand_aid, cfg in accounts.items():
            if str(cfg.get("platform") or "").strip() == raw:
                return cand_aid, cfg
        return raw, None

    def save_downstream_account(
        self,
        account_id: str,
        fields: Mapping[str, Any],
        *,
        delete: bool = False,
    ) -> tuple[bool, str, Optional[dict[str, Any]]]:
        """新增、编辑或删除下游收款账号（同平台支持多号，自动分配隔离浏览器会话目录）。"""
        from channels.registry import CHANNEL_PLATFORM_SPECS, resolve_account_profile_dir, sanitize_account_id
        from channels.schema import ChannelValidationError, normalize_channel_platform

        raw_aid = str(account_id or "").strip()
        if delete:
            if not raw_aid:
                return False, "账号标识不能为空", None
            save_channel_account(raw_aid, {}, delete=True)
            return True, f"已移除下游收款账号「{raw_aid}」", None

        try:
            plat = normalize_channel_platform(str(fields.get("platform") or ""))
        except ChannelValidationError as exc:
            return False, str(exc), None

        spec = CHANNEL_PLATFORM_SPECS[plat]
        existing = load_channel_accounts(include_legacy_defaults=True)
        if raw_aid:
            aid = raw_aid if raw_aid in existing else sanitize_account_id(raw_aid)
        else:
            # 未手工填写英文代号时自动生成清晰编号，如 faka_16688_2 / ldxp_2
            idx = 1
            while f"{plat}_{idx}" in existing:
                idx += 1
            aid = f"{plat}_{idx}"

        if not aid:
            return False, "账号代号只能包含英文、数字、下划线或短横线", None

        alias = str(fields.get("alias") or "").strip() or (
            str((existing.get(aid) or {}).get("alias") or "").strip() or f"{spec['short_label']} ({aid})"
        )
        base_url = str(fields.get("base_url") or "").strip().rstrip("/") or str(
            (existing.get(aid) or {}).get("base_url") or spec["default_base_url"]
        )
        prev_profile = str((existing.get(aid) or {}).get("profile_dir") or "").strip()
        raw_profile = str(fields.get("profile_dir") or "").strip() or prev_profile
        resolved_profile = str(resolve_account_profile_dir(aid, {"profile_dir": raw_profile}))

        payload: dict[str, Any] = {
            "platform": plat,
            "alias": alias,
            "note": str(fields.get("note") or "").strip(),
            "base_url": base_url,
            "profile_dir": resolved_profile,
            "enabled": bool(fields.get("enabled", True)),
        }
        for k in ("token", "cookie", "device_key", "visitor_key"):
            if k in fields:
                payload[k] = str(fields.get(k) or "").strip()

        clear_keys = ["token", "cookie", "device_key", "visitor_key"] if bool(fields.get("clear_secrets")) else None
        save_channel_account(aid, payload, delete=False, clear_keys=clear_keys)
        READ_CACHE.invalidate_prefix(f"ch_inspect:{aid}:")
        READ_CACHE.invalidate_prefix(f"ch_cats:{aid}:")
        return True, f"收款账号「{alias}」已保存", {"account_id": aid, "platform": plat, "alias": alias}

    @staticmethod
    def _account_cred_fingerprint(cfg: Mapping[str, Any]) -> str:
        raw = f"{cfg.get('platform','')}|{cfg.get('base_url','')}|{cfg.get('token','')}|{cfg.get('cookie','')}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]

    def inspect_downstream_account(self, account_id: str, *, force_refresh: bool = False) -> dict[str, Any]:
        """只读检测指定下游收款账号的登录态并拉取商品与库存（带 45s 凭证指纹缓存 + Singleflight 防连点狂刷）。"""
        from channels.registry import create_channel_client_for_account
        from channels.schema import ChannelAuthError, ChannelChallengeError, ChannelValidationError

        aid, cfg = self._resolve_downstream_account(account_id)
        if cfg is None:
            return {
                "ok": False,
                "account_id": aid,
                "platform": "",
                "alias": aid,
                "status": "NOT_FOUND",
                "detail": f"未找到下游收款账号「{aid}」",
                "goods_total": 0,
                "goods": [],
                "elapsed_ms": 0,
            }

        plat = str(cfg.get("platform") or "")
        alias = str(cfg.get("alias") or aid)

        if not (str(cfg.get("token") or "").strip() or str(cfg.get("cookie") or "").strip()):
            return {
                "ok": False,
                "account_id": aid,
                "platform": plat,
                "alias": alias,
                "status": "NOT_CONFIGURED",
                "merchant_id": "",
                "detail": "该账号尚未登录或填写凭证，请点击「网页登录」完成授权。",
                "goods_total": 0,
                "goods": [],
                "elapsed_ms": 0,
            }

        cache_key = f"ch_inspect:{aid}:{self._account_cred_fingerprint(cfg)}"

        def _fetch() -> dict[str, Any]:
            t0 = time.perf_counter()
            try:
                with create_channel_client_for_account(aid, cfg) as client:
                    health = client.verify_auth()
                    if not (health.ok and health.auth_valid):
                        return {
                            "ok": False,
                            "account_id": aid,
                            "platform": plat,
                            "alias": alias,
                            "status": "AUTH_EXPIRED",
                            "merchant_id": str(health.merchant_id or ""),
                            "detail": str(health.detail or "商户登录态已过期，请重新网页登录"),
                            "goods_total": 0,
                            "goods": [],
                            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                        }
                    if self.autopilot is not None:
                        self.autopilot.resume_account(aid)
                    total, rows = client.list_goods(page=1, page_size=100, self_only=False)
                    goods_list = [
                        {
                            "goods_id": g.goods_id,
                            "name": g.name,
                            "price": g.price,
                            "on_shelf": g.on_shelf,
                            "is_proxy": bool(g.is_proxy),
                            "stock_count": g.stock_count,
                            # 仅对在售自营货架标低库存提醒（代理铺货由上游托管库存，无需本地补提货券）
                            "low_stock": bool(g.on_shelf and not g.is_proxy and g.stock_count is not None and g.stock_count <= 3),
                            "item_url": g.item_url,
                        }
                        for g in rows
                    ]
                    wallet_dict: Optional[dict[str, Any]] = None
                    if hasattr(client, "get_wallet_and_overview"):
                        try:
                            w = client.get_wallet_and_overview()
                            wallet_dict = {
                                "available_money": w.available_money,
                                "freeze_money": w.freeze_money,
                                "deposit_money": w.deposit_money,
                                "today_amount": w.today_amount,
                                "today_count": w.today_count,
                                "yesterday_amount": w.yesterday_amount,
                                "yesterday_count": w.yesterday_count,
                                "pending_orders": int(w.pending_orders or 0),
                                "pending_complaints": int(w.pending_complaints or 0),
                                "risk_count": int(w.risk_count or 0),
                            }
                        except ChannelChallengeError:
                            # 严禁吞掉 403/429/WAF 或本地冷却信号以免缓存半残状态或掩盖风控告警
                            raise
                        except Exception:
                            wallet_dict = None
                    return {
                        "ok": True,
                        "account_id": aid,
                        "platform": plat,
                        "alias": alias,
                        "status": "ONLINE",
                        "merchant_id": str(health.merchant_id or ""),
                        "detail": str(health.detail or "在线"),
                        "goods_total": int(total),
                        "goods": goods_list,
                        "wallet": wallet_dict,
                        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                    }
            except ChannelAuthError as exc:
                return {
                    "ok": False,
                    "account_id": aid,
                    "platform": plat,
                    "alias": alias,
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
                    "account_id": aid,
                    "platform": plat,
                    "alias": alias,
                    "status": "CHALLENGE_BLOCKED",
                    "merchant_id": "",
                    "detail": str(exc),
                    "goods_total": 0,
                    "goods": [],
                    "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                }
            except (ChannelValidationError, Exception) as exc:
                return {
                    "ok": False,
                    "account_id": aid,
                    "platform": plat,
                    "alias": alias,
                    "status": "ERROR",
                    "merchant_id": "",
                    "detail": str(exc),
                    "goods_total": 0,
                    "goods": [],
                    "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                }

        # 遵循 AGENTS.md §八.2：仅缓存确凿在线的正常结果，绝不缓存失败/风控/掉线状态
        return READ_CACHE.get_or_fetch(
            cache_key,
            ttl_seconds=45.0,
            fetch_fn=_fetch,
            should_cache=lambda r: bool(isinstance(r, dict) and r.get("ok")),
            force_refresh=force_refresh,
        )

    # 兼容旧方法名
    def inspect_downstream_channel(self, platform_or_account: str) -> dict[str, Any]:
        return self.inspect_downstream_account(platform_or_account)

    def fetch_downstream_orders(
        self,
        account_id: str,
        *,
        tab: str = "orders",
        page: int = 1,
        page_size: int = 20,
        keywords: str = "",
        pending_only: bool = False,
    ) -> dict[str, Any]:
        """只读拉取指定收款账号的平台成交订单或售后投诉（严禁暴露不可逆退款/裁决动作）。"""
        from channels.registry import create_channel_client_for_account
        from channels.schema import ChannelError

        aid, cfg = self._resolve_downstream_account(account_id)
        if cfg is None:
            return {"ok": False, "error": f"未找到下游收款账号「{aid}」"}
        plat = str(cfg.get("platform") or "")
        alias = str(cfg.get("alias") or aid)
        base_url = str(cfg.get("base_url") or ("https://www.16688.com.cn" if plat == "faka_16688" else "https://wzyp.cn")).rstrip("/")
        if not (str(cfg.get("token") or "").strip() or str(cfg.get("cookie") or "").strip()):
            return {"ok": False, "error": f"账号「{alias}」尚未登录，无法查询平台订单与投诉"}

        mode = "complaints" if str(tab or "").strip().lower() == "complaints" else "orders"
        t0 = time.perf_counter()
        backend_urls = {
            "orders_url": f"{base_url}/merchant/order/list",
            "complaints_url": f"{base_url}/merchant/complaint/list" if plat == "faka_16688" else f"{base_url}/merchant/complaint/index",
        }
        try:
            with create_channel_client_for_account(aid, cfg) as client:
                if mode == "complaints":
                    total, rows = client.list_complaints(
                        page=max(1, int(page or 1)),
                        page_size=max(1, min(50, int(page_size or 20))),
                        pending_only=bool(pending_only),
                        keywords=str(keywords or "").strip(),
                    )
                    items = [
                        {
                            "complaint_no": c.complaint_no,
                            "trade_no": c.trade_no,
                            "goods_name": c.goods_name,
                            "reason": c.reason,
                            "status_code": c.status_code,
                            "status_label": c.status_label,
                            "is_pending": c.is_pending,
                            "amount": c.amount,
                            "contact": c.contact,
                            "created_at": c.created_at,
                            "expire_at": c.expire_at,
                            "unread_count": c.unread_count,
                        }
                        for c in rows
                    ]
                else:
                    total, rows = client.list_orders(
                        page=max(1, int(page or 1)),
                        page_size=max(1, min(50, int(page_size or 20))),
                        keywords=str(keywords or "").strip(),
                    )
                    items = [
                        {
                            "trade_no": o.trade_no,
                            "goods_id": o.goods_id,
                            "goods_name": o.goods_name,
                            "quantity": o.quantity,
                            "total_amount": o.total_amount,
                            "cost_amount": o.cost_amount,
                            "profit_amount": o.profit_amount,
                            "refund_amount": o.refund_amount,
                            "status_code": o.status_code,
                            "status_label": o.status_label,
                            "is_proxy": o.is_proxy,
                            "contact": o.contact,
                            "created_at": o.created_at,
                        }
                        for o in rows
                    ]
                return {
                    "ok": True,
                    "account_id": aid,
                    "platform": plat,
                    "alias": alias,
                    "tab": mode,
                    "total": int(total),
                    "page": max(1, int(page or 1)),
                    "items": items,
                    **backend_urls,
                    "elapsed_ms": int((time.perf_counter() - t0) * 1000),
                }
        except ChannelError as exc:
            return {"ok": False, "account_id": aid, "platform": plat, "alias": alias, "error": str(exc), **backend_urls}
        except Exception as exc:
            return {"ok": False, "account_id": aid, "platform": plat, "alias": alias, "error": f"查询失败：{exc}", **backend_urls}

    def list_downstream_categories(self, account_id: str) -> dict[str, Any]:
        """只读拉取指定收款账号的店内分类列表（用于一键对接铺货时选择落位分类）。"""
        from channels.registry import create_channel_client_for_account
        from channels.schema import ChannelError

        aid, cfg = self._resolve_downstream_account(account_id)
        if cfg is None:
            return {"ok": False, "error": f"未找到下游收款账号「{aid}」", "categories": []}
        plat = str(cfg.get("platform") or "")
        alias = str(cfg.get("alias") or aid)
        if not (str(cfg.get("token") or "").strip() or str(cfg.get("cookie") or "").strip()):
            return {"ok": False, "error": f"账号「{alias}」尚未登录", "categories": []}
        cache_key = f"ch_cats:{aid}:{self._account_cred_fingerprint(cfg)}"

        def _fetch_cats() -> dict[str, Any]:
            try:
                with create_channel_client_for_account(aid, cfg) as client:
                    cats = client.list_categories()
                return {
                    "ok": True,
                    "account_id": aid,
                    "platform": plat,
                    "alias": alias,
                    "categories": [
                        {"category_id": c.category_id, "name": c.name, "status": c.status}
                        for c in cats
                    ],
                }
            except ChannelError as exc:
                return {"ok": False, "account_id": aid, "error": str(exc), "categories": []}
            except Exception as exc:
                return {"ok": False, "account_id": aid, "error": f"拉取分类失败：{exc}", "categories": []}

        return READ_CACHE.get_or_fetch(
            cache_key,
            ttl_seconds=300.0,
            fetch_fn=_fetch_cats,
            should_cache=lambda r: bool(isinstance(r, dict) and r.get("ok")),
        )

    def search_downstream_supply(
        self,
        account_id: str,
        *,
        keywords: str = "",
        dock_code: str = "",
        page: int = 1,
        page_size: int = 20,
        sort: str = "composite",
    ) -> dict[str, Any]:
        """只读检索 16688 / 链动小铺 货源广场可对接商品（支持关键词或对接码/代理码直达）。"""
        from channels.registry import create_channel_client_for_account
        from channels.schema import ChannelError

        aid, cfg = self._resolve_downstream_account(account_id)
        if cfg is None:
            return {"ok": False, "error": f"未找到下游收款账号「{aid}」", "items": []}
        plat = str(cfg.get("platform") or "")
        alias = str(cfg.get("alias") or aid)
        if not (str(cfg.get("token") or "").strip() or str(cfg.get("cookie") or "").strip()):
            return {"ok": False, "error": f"账号「{alias}」尚未登录，请先网页登录", "items": []}

        t0 = time.perf_counter()
        try:
            with create_channel_client_for_account(aid, cfg) as client:
                total, rows = client.search_supply_goods(
                    keywords=str(keywords or "").strip(),
                    dock_code=str(dock_code or "").strip(),
                    page=max(1, int(page or 1)),
                    page_size=max(1, min(50, int(page_size or 20))),
                    sort=str(sort or "composite").strip(),
                )
            return {
                "ok": True,
                "account_id": aid,
                "platform": plat,
                "alias": alias,
                "total": int(total),
                "page": max(1, int(page or 1)),
                "max_markup_rate": 25 if plat == "faka_16688" else 500,
                "markup_hint": "16688 平台规定代理铺货加价比例为 0%～25%" if plat == "faka_16688" else "按成本价百分比加价（自动遵守供货商最低控价）",
                "items": [
                    {
                        "goods_id": s.goods_id,
                        "name": s.name,
                        "wholesale_price": s.wholesale_price,
                        "retail_price": s.retail_price,
                        "min_retail_price": s.min_retail_price,
                        "stock_count": s.stock_count,
                        "sales_count": s.sales_count,
                        "goods_type": s.goods_type,
                        "delivery_label": s.delivery_label,
                        "supplier_id": s.supplier_id,
                        "supplier_name": s.supplier_name,
                        "category_name": s.category_name,
                        "image": s.image,
                        "item_url": s.item_url,
                        "dock_page_url": s.dock_page_url,
                        "linked": s.linked,
                        "description": s.description,
                    }
                    for s in rows
                ],
                "elapsed_ms": int((time.perf_counter() - t0) * 1000),
            }
        except ChannelError as exc:
            return {"ok": False, "account_id": aid, "platform": plat, "alias": alias, "error": str(exc), "items": []}
        except Exception as exc:
            return {"ok": False, "account_id": aid, "platform": plat, "alias": alias, "error": f"货源搜索异常：{exc}", "items": []}

    def dock_downstream_supply_goods(
        self,
        *,
        account_id: str,
        source_goods_id: str,
        supplier_id: str = "",
        markup_rate: float = 10.0,
        category_id: str = "",
        name: str = "",
        description: str = "",
        cost_price: Optional[float] = None,
        min_retail_price: Optional[float] = None,
    ) -> dict[str, Any]:
        """显式执行平台内「一键对接铺货」（零囤货，买家下单后平台自动向上游拿货直发，并读回本店新链）。"""
        from channels.registry import create_channel_client_for_account
        from channels.schema import ChannelError

        aid, cfg = self._resolve_downstream_account(account_id)
        if cfg is None:
            return {"ok": False, "error": f"未找到下游收款账号「{aid}」"}
        plat = str(cfg.get("platform") or "")
        alias = str(cfg.get("alias") or aid)
        if not (str(cfg.get("token") or "").strip() or str(cfg.get("cookie") or "").strip()):
            return {"ok": False, "error": f"账号「{alias}」尚未登录，无法对接铺货"}

        try:
            with create_channel_client_for_account(aid, cfg) as client:
                res = client.dock_supply_goods(
                    source_goods_id=str(source_goods_id or "").strip(),
                    supplier_id=str(supplier_id or "").strip(),
                    markup_rate=float(markup_rate),
                    category_id=str(category_id or "").strip(),
                    name=str(name or "").strip(),
                    description=str(description or ""),
                    cost_price=cost_price,
                    min_retail_price=min_retail_price,
                )
            return {
                "ok": bool(res.ok),
                "account_id": aid,
                "platform": plat,
                "alias": alias,
                "source_goods_id": res.source_goods_id,
                "supplier_id": res.supplier_id,
                "docked_goods_id": res.docked_goods_id,
                "docked_goods_name": res.docked_goods_name,
                "docked_price": res.docked_price,
                "docked_item_url": res.docked_item_url,
                "pending_approval": res.pending_approval,
                "already_linked": res.already_linked,
                "message": res.msg,
            }
        except ChannelError as exc:
            return {"ok": False, "account_id": aid, "platform": plat, "alias": alias, "error": str(exc)}
        except Exception as exc:
            return {"ok": False, "account_id": aid, "platform": plat, "alias": alias, "error": f"对接铺货失败：{exc}"}

    def set_downstream_goods_status(self, account_id: str, goods_id: str, on_shelf: bool) -> dict[str, Any]:
        """显式控制指定下游账号下某自营商品的上架/下架（强制读回校验 Fail-Closed）。"""
        from channels.registry import create_channel_client_for_account
        from channels.schema import ChannelError

        aid, cfg = self._resolve_downstream_account(account_id)
        gid = str(goods_id or "").strip()
        if cfg is None:
            return {"ok": False, "error": f"未找到下游收款账号「{aid}」"}
        if not gid:
            return {"ok": False, "error": "商品编号 goods_id 不能为空"}
        if not (str(cfg.get("token") or "").strip() or str(cfg.get("cookie") or "").strip()):
            return {"ok": False, "error": f"账号「{cfg.get('alias') or aid}」尚未登录，无法操作上下架"}

        target = bool(on_shelf)
        action_cn = "上架" if target else "下架"
        try:
            with create_channel_client_for_account(aid, cfg) as client:
                res = client.set_goods_status(gid, target, verify=True)
            READ_CACHE.invalidate_prefix(f"ch_inspect:{aid}:")
            return {
                "ok": True,
                "account_id": aid,
                "platform": str(cfg.get("platform") or ""),
                "alias": str(cfg.get("alias") or aid),
                "goods_id": res.goods_id,
                "on_shelf": int(res.status) == 1,
                "verified": res.verified,
                "message": f"已在「{cfg.get('alias') or aid}」完成商品 {res.goods_id} {action_cn}（已读回核验生效）",
            }
        except ChannelError as exc:
            return {"ok": False, "account_id": aid, "goods_id": gid, "error": f"{action_cn}失败：{exc}"}
        except Exception as exc:
            return {"ok": False, "account_id": aid, "goods_id": gid, "error": f"{action_cn}异常：{exc}"}

    def push_keys_to_downstream_goods(
        self,
        *,
        product_id: str,
        account_id: str,
        goods_id: str,
        count: int,
        channel: str = "",
        batch_id: str = "",
    ) -> dict[str, Any]:
        """
        高频省时闭环：预检目标账号与货架商品真实可用后，批量生成提货密并直推到下游货架库存。
        Fail-Closed 设计：
        1. 先校验账号在线 + 目标商品存在且非外部铺货商品，任何异常直接中止，绝不提前生成废码；
        2. 若生码后推送瞬间网络抖动失败，仍完整返回已生成的提货链接，绝不吞掉已落库的密钥。
        """
        from channels.registry import create_channel_client_for_account
        from channels.schema import ChannelError

        pid = str(product_id or "").strip()
        gid = str(goods_id or "").strip()
        if not pid:
            return {"ok": False, "error": "请选择要生成提货密的本店商品"}
        if not gid:
            return {"ok": False, "error": "请选择要推送的目标下游货架商品"}
        if self.item_store is not None:
            target_item = (
                self.item_store.get_any_by_slug(pid)
                if hasattr(self.item_store, "get_any_by_slug")
                else self.item_store.get_by_slug(pid)
            )
            if target_item is not None and target_item.fulfill_mode == "direct":
                return {
                    "ok": False,
                    "error": f"商品「{target_item.title}」已设为「平台直发」模式，收款平台直接发成品卡密/工具链接，无需推提货密",
                }
        try:
            qty = int(count)
        except (TypeError, ValueError):
            return {"ok": False, "error": "生成数量必须为正整数"}
        if qty < 1 or qty > 200:
            return {"ok": False, "error": "单次直推补货建议 1～200 张（推荐 5～20 张小批熔断）"}

        aid, cfg = self._resolve_downstream_account(account_id)
        if cfg is None:
            return {"ok": False, "error": f"未找到下游收款账号「{aid}」"}
        if not (str(cfg.get("token") or "").strip() or str(cfg.get("cookie") or "").strip()):
            return {"ok": False, "error": f"账号「{cfg.get('alias') or aid}」尚未登录，请先完成网页登录"}

        alias = str(cfg.get("alias") or aid)
        # 第 1 步：预检账号与目标商品（未通过绝不生成任何 RedeemKey）
        try:
            client = create_channel_client_for_account(aid, cfg)
        except Exception as exc:
            return {"ok": False, "error": f"初始化收款账号失败：{exc}"}

        try:
            with client:
                health = client.verify_auth()
                if not (health.ok and health.auth_valid):
                    return {"ok": False, "error": f"账号「{alias}」登录态已过期，未生成提货密；请重新登录后重试"}
                goods = client.get_goods(gid)
                if goods.is_proxy:
                    return {"ok": False, "error": f"商品 {gid}（{goods.name}）是外部铺货商品，不允许向其写入卡密"}
                stock_before = goods.stock_count

                # 第 2 步：生成本地高熵提货密（每行即买家直达提货链接）
                gen = self.generate_keys(
                    product_id=pid,
                    count=qty,
                    channel=str(channel or alias).strip(),
                    batch_id=str(batch_id or "").strip(),
                )
                export_lines = list(gen.get("export_lines") or [])
                if not export_lines:
                    return {"ok": False, "error": "未生成有效提货链接"}

                # 第 3 步：直推至下游货架并严格按确凿依据核验成功（绝不把 0 导入或未核实当作成功）
                try:
                    push_res = client.add_cards(gid, export_lines, remove_repeat=True, verify=True)
                except Exception as push_exc:
                    return {
                        "ok": False,
                        "keys_generated": True,
                        "batch_id": gen.get("batch_id", ""),
                        "keys": gen.get("keys", []),
                        "export_lines": export_lines,
                        "error": (
                            f"本地已生成 {len(export_lines)} 张提货密，但推送到「{alias} / {goods.name}」失败：{push_exc}。"
                            "请直接复制下方提货链接手工导入，避免重复生码。"
                        ),
                    }

                expected = len(export_lines)
                imported = push_res.imported_count
                stock_after = push_res.available_stock
                confirmed_by_count = imported is not None and imported == expected
                confirmed_by_stock = (
                    imported is None
                    and stock_before is not None
                    and stock_after is not None
                    and stock_after >= stock_before + expected
                )
                if not (confirmed_by_count or confirmed_by_stock):
                    return {
                        "ok": False,
                        "uncertain": True,
                        "keys_generated": True,
                        "account_id": aid,
                        "alias": alias,
                        "goods_id": goods.goods_id,
                        "goods_name": goods.name,
                        "batch_id": gen.get("batch_id", ""),
                        "requested_count": expected,
                        "imported_count": imported,
                        "duplicate_count": push_res.duplicate_count or 0,
                        "stock_before": stock_before,
                        "available_stock": stock_after,
                        "keys": gen.get("keys", []),
                        "export_lines": export_lines,
                        "error": (
                            f"推送结果未获确凿确认：预期导入 {expected} 张，"
                            f"平台回执导入 {imported if imported is not None else '未知'} 张，"
                            f"货架余量 {stock_before if stock_before is not None else '?'} → "
                            f"{stock_after if stock_after is not None else '?'}。"
                            "请登录平台货架核对，如确未入库可复制下方提货链接手工补传。"
                        ),
                    }

                confirmed_imported = imported if imported is not None else expected
                READ_CACHE.invalidate_prefix(f"ch_inspect:{aid}:")
                return {
                    "ok": True,
                    "verified": True,
                    "account_id": aid,
                    "alias": alias,
                    "platform": str(cfg.get("platform") or ""),
                    "goods_id": goods.goods_id,
                    "goods_name": goods.name,
                    "batch_id": gen.get("batch_id", ""),
                    "requested_count": push_res.requested_count,
                    "imported_count": confirmed_imported,
                    "duplicate_count": push_res.duplicate_count or 0,
                    "stock_before": stock_before,
                    "available_stock": stock_after,
                    "keys": gen.get("keys", []),
                    "export_lines": export_lines,
                    "message": (
                        f"已确凿生成并直推 {confirmed_imported} 张提货密到"
                        f"「{alias} · {goods.name}」"
                        + (f"（货架现存 {stock_after} 张）" if stock_after is not None else "")
                    ),
                }
        except ChannelError as exc:
            return {"ok": False, "error": f"预检失败（未生成提货密）：{exc}"}
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:
            return {"ok": False, "error": f"推码异常：{exc}"}

    def refresh_downstream_account_auth(self, account_id: str) -> dict[str, Any]:
        """从指定账号的隔离浏览器目录中无头刷新并校验登录凭证（仅回写该账号，绝不影响其他账号）。"""
        from channels.registry import extract_account_credentials_headless

        aid, cfg = self._resolve_downstream_account(account_id)
        if cfg is None:
            return {"ok": False, "account_id": aid, "error": f"未找到下游收款账号「{aid}」"}
        res = extract_account_credentials_headless(aid, cfg, verify=True)
        if not res.get("ok"):
            return {
                "ok": False,
                "account_id": aid,
                "status": str(res.get("status") or "refresh_failed"),
                "error": str(res.get("error") or "静默刷新失败，请点击「网页登录」重新授权"),
            }
        creds = dict(res.get("credentials") or {})
        if creds:
            save_channel_account(aid, creds, delete=False)
        READ_CACHE.invalidate_prefix(f"ch_inspect:{aid}:")
        READ_CACHE.invalidate_prefix(f"ch_cats:{aid}:")
        if self.autopilot is not None:
            self.autopilot.resume_account(aid)
        return {
            "ok": True,
            "account_id": aid,
            "platform": str(cfg.get("platform") or ""),
            "alias": str(cfg.get("alias") or aid),
            "merchant_id": str(res.get("merchant_id") or ""),
            "masked_token": str(res.get("masked_token") or ""),
            "message": f"「{cfg.get('alias') or aid}」凭证已静默刷新并验证在线",
        }

    def start_downstream_account_login(self, account_id: str) -> dict[str, Any]:
        """启动后台线程弹出该账号专属独立浏览器登录窗口（非阻塞，前端通过 login-status 轮询进度）。"""
        from channels.registry import run_account_interactive_login

        aid, cfg = self._resolve_downstream_account(account_id)
        if cfg is None:
            return {"ok": False, "account_id": aid, "error": f"未找到下游收款账号「{aid}」"}

        plat = str(cfg.get("platform") or "")
        alias = str(cfg.get("alias") or aid)

        with self._LOGIN_JOBS_LOCK:
            cur = self._LOGIN_JOBS.get(aid)
            if cur and cur.get("state") == "running":
                return {
                    "ok": True,
                    "already_running": True,
                    "job": dict(cur),
                    "message": f"「{alias}」的登录浏览器正在运行中，请在弹出窗口内完成登录后关闭窗口。",
                }
            stop_ev = threading.Event()
            self._LOGIN_STOPS[aid] = stop_ev
            job_state: dict[str, Any] = {
                "account_id": aid,
                "platform": plat,
                "alias": alias,
                "state": "running",
                "phase": "opening",
                "message": f"正在为「{alias}」启动隔离浏览器窗口…",
                "masked_token": "",
                "merchant_id": "",
                "error": "",
                "started_at": datetime.now(timezone.utc).isoformat(),
                "finished_at": "",
            }
            self._LOGIN_JOBS[aid] = job_state

        def _update_job(**patch: Any) -> None:
            with self._LOGIN_JOBS_LOCK:
                if aid in self._LOGIN_JOBS:
                    self._LOGIN_JOBS[aid].update(patch)

        def _worker() -> None:
            try:
                def _on_status(st: dict[str, Any]) -> None:
                    _update_job(
                        phase=str(st.get("phase") or "waiting_login"),
                        message=str(st.get("message") or ""),
                        masked_token=str(st.get("masked_token") or ""),
                    )

                res = run_account_interactive_login(
                    aid,
                    cfg,
                    timeout_seconds=300,
                    status_cb=_on_status,
                    stop_event=stop_ev,
                )
                if res.get("ok"):
                    creds = dict(res.get("credentials") or {})
                    if creds:
                        save_channel_account(aid, creds, delete=False)
                    if self.autopilot is not None:
                        self.autopilot.resume_account(aid)
                    _update_job(
                        state="succeeded",
                        phase="done",
                        merchant_id=str(res.get("merchant_id") or ""),
                        masked_token=str(res.get("masked_token") or ""),
                        error="",
                        message=f"「{alias}」登录成功并已验证在线，凭证仅保存至本账号！",
                        finished_at=datetime.now(timezone.utc).isoformat(),
                    )
                else:
                    err = str(res.get("error") or "登录未完成或凭证校验失败")
                    _update_job(
                        state="failed",
                        phase="failed",
                        error=err,
                        message=err,
                        finished_at=datetime.now(timezone.utc).isoformat(),
                    )
            except Exception as exc:
                err = f"登录流程异常：{exc}"
                _update_job(
                    state="failed",
                    phase="failed",
                    error=err,
                    message=err,
                    finished_at=datetime.now(timezone.utc).isoformat(),
                )
            finally:
                with self._LOGIN_JOBS_LOCK:
                    self._LOGIN_STOPS.pop(aid, None)

        t = threading.Thread(target=_worker, name=f"ch-login-{aid}", daemon=True)
        t.start()
        return {
            "ok": True,
            "already_running": False,
            "job": self._get_login_job_snapshot(aid),
            "message": f"正在为「{alias}」打开隔离浏览器，请在弹出窗口内登录后关闭窗口。",
        }

    def get_downstream_account_login_status(self, account_id: str = "") -> dict[str, Any]:
        aid = str(account_id or "").strip()
        if aid:
            return {"ok": True, "job": self._get_login_job_snapshot(aid)}
        with self._LOGIN_JOBS_LOCK:
            return {"ok": True, "jobs": {k: dict(v) for k, v in self._LOGIN_JOBS.items()}}

    def cancel_downstream_account_login(self, account_id: str) -> dict[str, Any]:
        aid = str(account_id or "").strip()
        with self._LOGIN_JOBS_LOCK:
            ev = self._LOGIN_STOPS.get(aid)
            if ev is not None:
                ev.set()
                return {"ok": True, "message": "已发送关闭信号，登录窗口即将退出"}
        return {"ok": False, "error": "该账号当前没有运行中的登录任务"}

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

        # 遵循 AGENTS.md §八.3：串行通过域名节流器依次询价，严禁多线程并发扫同一供货商触发限流
        results: dict[str, dict[str, Any]] = {}
        for b in bindings:
            bid, payload = _probe(b)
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

    def reconcile_locked_key(self, key_code: str, *, auto_unlock: bool = False) -> dict[str, Any]:
        if self.redeem is None:
            return {"ok": False, "verdict": "UNAVAILABLE", "message": "服务未就绪"}
        return self.redeem.reconcile_locked_key(key_code, auto_unlock_if_confirmed=auto_unlock)

    def reset_stuck_lock(
        self,
        key_code: str,
        *,
        note: str = "",
        force_manual_confirmed: bool = False,
    ) -> tuple[bool, str, str]:
        if self.redeem is None:
            return False, "服务未就绪", ""
        ok, msg, key = self.redeem.reset_stuck_lock(
            key_code,
            note=note,
            force_manual_confirmed=force_manual_confirmed,
        )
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
