# -*- coding: utf-8 -*-
"""本地工作台的履约与密钥管理路由（薄 HTTP 壳，全部业务逻辑统一委托 FulfillmentOpsService）。"""
from __future__ import annotations

import json
from typing import Any, Callable, Mapping, Optional

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates

from core.config_loader import (
    load_fulfillment_upstreams,
    mask_secret,
    save_fulfillment_upstream_config,
)
from fulfillment.adapters import ADAPTER_REGISTRY, create_adapter, list_adapter_metadata
from fulfillment.notify import AlertNotifier
from fulfillment.ops import FulfillmentOpsService
from fulfillment.session_keeper import ChannelSessionKeeper
from fulfillment.store import FulfillmentStoreProtocol

_SECRET_KEYS = {"api_key", "api_secret", "app_key", "token", "cookie", "secret", "password"}


def _build_masked_upstreams(upstreams: Mapping[str, Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for uid, cfg in upstreams.items():
        atype = str(cfg.get("adapter_type") or "").strip()
        cls = ADAPTER_REGISTRY.get(atype)
        masked: dict[str, str] = {}
        for k, v in cfg.items():
            if k == "adapter_type":
                continue
            masked[k] = mask_secret(v) if k in _SECRET_KEYS else str(v or "")
        out[uid] = {
            "adapter_type": atype,
            "supports_auto_buy": bool(cls.supports_auto_buy) if cls else False,
            "masked_fields": masked,
        }
    return out


def mount_fulfillment_workbench_routes(
    app: FastAPI,
    *,
    templates: Jinja2Templates,
    ctx_base_fn: Callable[[str, Request], dict[str, Any]],
    item_store: Optional[Any],
    fulfillment_store: Optional[FulfillmentStoreProtocol],
    session_keeper: Optional[ChannelSessionKeeper] = None,
) -> ChannelSessionKeeper:
    """在本地工作台 FastAPI 实例上挂载 `/fulfillment` 与 `/api/fulfillment/*`。"""
    active_keeper = session_keeper or ChannelSessionKeeper(
        notifier=AlertNotifier(fulfillment_store) if fulfillment_store is not None else None
    )

    def _get_ops() -> Optional[FulfillmentOpsService]:
        if fulfillment_store is None:
            return None
        return FulfillmentOpsService(fulfillment_store, item_store)

    def _list_products() -> list[Any]:
        if item_store is None:
            return []
        try:
            if hasattr(item_store, "list_all_items"):
                return list(item_store.list_all_items(only_managed=False, limit=300))
            return list(item_store.list_items())
        except Exception:
            return []

    @app.get("/fulfillment", response_class=HTMLResponse)
    async def fulfillment_page(
        request: Request,
        tab: str = "keys",
        product_id: str = "",
        status: str = "",
        q: str = "",
    ) -> HTMLResponse:
        ctx = ctx_base_fn("fulfillment", request)
        active_tab = tab.strip().lower()
        if active_tab not in ("keys", "sources", "upstreams", "orders"):
            active_tab = "keys"

        ops = _get_ops()
        ff_settings = ops.get_settings_view() if ops is not None else {
            "redeem_base_url": "",
            "wxpusher_spt_masked": "",
            "manage_password_set": False,
            "support_contact": "",
            "rate_limit_per_min": 20,
            "lock_timeout_seconds": 60,
        }
        upstreams = load_fulfillment_upstreams()
        adapters = list_adapter_metadata()
        products = _list_products()

        error_msg = ""
        key_summary = {"UNUSED": 0, "LOCKED": 0, "DELIVERED": 0, "PENDING_MANUAL": 0, "VOIDED": 0, "TOTAL": 0}
        keys: list[Any] = []
        bindings: list[Any] = []
        orders: list[Any] = []
        alerts: list[Any] = []
        unacked_alerts: list[Any] = []
        stuck_locks: list[Any] = []
        local_stock_stats: dict[str, dict[str, int]] = {}

        if fulfillment_store is None:
            error_msg = "当前模式未连接履约数据库"
        else:
            try:
                key_summary = fulfillment_store.count_keys_summary()
                local_stock_stats = fulfillment_store.count_local_stock_all()
                stuck_locks = fulfillment_store.list_stuck_locked_keys(
                    timeout_seconds=ff_settings["lock_timeout_seconds"]
                )
                alerts = fulfillment_store.list_alerts(limit=50)
                unacked_alerts = [a for a in alerts if not a.acknowledged]
                if active_tab == "keys":
                    keys = fulfillment_store.list_keys(
                        product_id=product_id.strip() or None,
                        status=status.strip() or None,
                        q=q.strip() or None,
                        limit=100,
                    )
                elif active_tab == "sources":
                    bindings = fulfillment_store.list_source_bindings()
                elif active_tab == "orders":
                    orders = fulfillment_store.list_orders(limit=100)
            except Exception as exc:
                error_msg = str(exc)

        total_local_stock = sum(int(v.get("available") or 0) for v in local_stock_stats.values())
        ctx.update(
            {
                "page_title": "履约、货源与提货密钥",
                "tab": active_tab,
                "error_msg": error_msg,
                "ff_settings": ff_settings,
                "adapters": adapters,
                "adapters_json": json.dumps(adapters, ensure_ascii=False),
                "products": products,
                "upstreams": upstreams,
                "upstream_rows": _build_masked_upstreams(upstreams),
                "key_summary": key_summary,
                "keys": keys,
                "bindings": bindings,
                "orders": orders,
                "alerts": alerts,
                "unacked_alerts": unacked_alerts,
                "stuck_locks": stuck_locks,
                "local_stock_stats": local_stock_stats,
                "total_local_stock": total_local_stock,
                "session_status": active_keeper.snapshot(),
                "filter_product": product_id.strip(),
                "filter_status": status.strip(),
                "filter_q": q.strip(),
            }
        )
        return templates.TemplateResponse(request=request, name="fulfillment.html", context=ctx)

    @app.post("/api/fulfillment/keys/generate")
    async def api_generate_keys(request: Request) -> JSONResponse:
        ops = _get_ops()
        if ops is None or ops.redeem is None:
            return JSONResponse({"ok": False, "error": "履约或商品数据库未连接"}, status_code=503)
        try:
            body = await request.json()
            res = ops.generate_keys(
                product_id=str(body.get("product_id") or "").strip(),
                count=int(body.get("count") or 1),
                channel=str(body.get("channel") or "").strip(),
                batch_id=str(body.get("batch_id") or "").strip(),
                base_redeem_url=str(body.get("base_redeem_url") or "").strip(),
            )
            return JSONResponse({"ok": True, **res})
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/fulfillment/keys/void")
    async def api_void_key(request: Request) -> JSONResponse:
        ops = _get_ops()
        if ops is None:
            return JSONResponse({"ok": False, "error": "履约数据库未连接"}, status_code=503)
        try:
            body = await request.json()
            ok, msg, status = ops.void_key(
                str(body.get("key_code") or "").strip(),
                reason=str(body.get("reason") or "").strip(),
            )
            return JSONResponse({"ok": ok, "message": msg, "status": status}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/fulfillment/keys/complete")
    async def api_complete_key(request: Request) -> JSONResponse:
        ops = _get_ops()
        if ops is None:
            return JSONResponse({"ok": False, "error": "履约数据库未连接"}, status_code=503)
        try:
            body = await request.json()
            ok, msg, key_info = ops.deliver_key(
                str(body.get("key_code") or "").strip(),
                str(body.get("delivery_payload") or ""),
                note=str(body.get("note") or "").strip(),
            )
            return JSONResponse(
                {"ok": ok, "message": msg, "status": (key_info or {}).get("status", "")},
                status_code=200 if ok else 400,
            )
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/fulfillment/keys/complete-from-ldxp")
    async def api_complete_key_from_ldxp(request: Request) -> JSONResponse:
        ops = _get_ops()
        if ops is None:
            return JSONResponse({"ok": False, "error": "履约数据库未连接"}, status_code=503)
        try:
            body = await request.json()
            ok, msg, key_info = ops.deliver_key_from_ldxp(
                str(body.get("key_code") or "").strip(),
                str(body.get("trade_no") or "").strip(),
            )
            return JSONResponse(
                {
                    "ok": ok,
                    "message": msg,
                    "status": (key_info or {}).get("status", ""),
                    "delivery_payload": (key_info or {}).get("delivery_payload", ""),
                },
                status_code=200 if ok else 400,
            )
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/fulfillment/keys/reset-lock")
    async def api_reset_lock(request: Request) -> JSONResponse:
        ops = _get_ops()
        if ops is None:
            return JSONResponse({"ok": False, "error": "履约数据库未连接"}, status_code=503)
        try:
            body = await request.json()
            ok, msg, status = ops.reset_stuck_lock(
                str(body.get("key_code") or "").strip(),
                note=str(body.get("note") or "").strip(),
            )
            return JSONResponse({"ok": ok, "message": msg, "status": status}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/fulfillment/sources/save")
    async def api_save_source(request: Request) -> JSONResponse:
        ops = _get_ops()
        if ops is None:
            return JSONResponse({"ok": False, "error": "履约数据库未连接"}, status_code=503)
        try:
            body = await request.json()
            ok, msg, binding = ops.save_source_binding(body)
            return JSONResponse({"ok": ok, "message": msg, "binding": binding}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @app.post("/api/fulfillment/sources/toggle")
    async def api_toggle_source(request: Request) -> JSONResponse:
        ops = _get_ops()
        if ops is None:
            return JSONResponse({"ok": False, "error": "履约数据库未连接"}, status_code=503)
        try:
            body = await request.json()
            ok, msg, binding = ops.toggle_source_binding(
                str(body.get("binding_id") or "").strip(),
                bool(body.get("enabled", False)),
            )
            return JSONResponse({"ok": ok, "message": msg, "binding": binding}, status_code=200 if ok else 404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/fulfillment/sources/delete")
    async def api_delete_source(request: Request) -> JSONResponse:
        ops = _get_ops()
        if ops is None:
            return JSONResponse({"ok": False, "error": "履约数据库未连接"}, status_code=503)
        try:
            body = await request.json()
            ok, msg = ops.delete_source_binding(str(body.get("binding_id") or "").strip())
            return JSONResponse({"ok": ok, "message": msg}, status_code=200 if ok else 404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/fulfillment/stock/import")
    async def api_import_stock(request: Request) -> JSONResponse:
        ops = _get_ops()
        if ops is None:
            return JSONResponse({"ok": False, "error": "履约数据库未连接"}, status_code=503)
        try:
            body = await request.json()
            ok, msg, info = ops.import_local_stock(
                product_id=str(body.get("product_id") or "").strip(),
                lines_text=str(body.get("lines_text") or ""),
                batch_id=str(body.get("batch_id") or "").strip(),
                auto_bind_priority1=bool(body.get("auto_bind_priority1", True)),
                low_stock_threshold=int(body.get("low_stock_threshold") or 3),
            )
            return JSONResponse({"ok": ok, "message": msg, **info}, status_code=200 if ok else 400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @app.post("/api/fulfillment/upstreams/save")
    async def api_save_upstream(request: Request) -> JSONResponse:
        try:
            body = await request.json()
            uid = str(body.get("upstream_id") or "").strip()
            fields = body.get("fields")
            if not uid or not isinstance(fields, Mapping):
                return JSONResponse({"ok": False, "error": "upstream_id 与 fields 不能为空"}, status_code=400)
            atype = str(fields.get("adapter_type") or "").strip()
            if atype not in ADAPTER_REGISTRY or atype == "local_stock":
                return JSONResponse({"ok": False, "error": f"无效的上游适配器类型: {atype}"}, status_code=400)
            path = save_fulfillment_upstream_config(uid, fields)
            return JSONResponse({"ok": True, "message": f"已保存上游账户 {uid} 到 {path}"})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @app.post("/api/fulfillment/upstreams/delete")
    async def api_delete_upstream(request: Request) -> JSONResponse:
        try:
            body = await request.json()
            uid = str(body.get("upstream_id") or "").strip()
            if not uid:
                return JSONResponse({"ok": False, "error": "upstream_id 不能为空"}, status_code=400)
            save_fulfillment_upstream_config(uid, {}, delete=True)
            return JSONResponse({"ok": True, "message": f"已删除上游账户 {uid}"})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @app.post("/api/fulfillment/settings/save")
    async def api_save_settings(request: Request) -> JSONResponse:
        ops = _get_ops()
        try:
            body = await request.json()
            if not isinstance(body, Mapping):
                return JSONResponse({"ok": False, "error": "参数格式错误"}, status_code=400)
            if ops is not None:
                ok, msg = ops.save_settings(body)
                return JSONResponse({"ok": ok, "message": msg})
            from core.config_loader import save_fulfillment_settings
            path = save_fulfillment_settings(body)
            return JSONResponse({"ok": True, "message": f"全局履约参数已保存到 {path}"})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    @app.post("/api/fulfillment/test-wechat")
    async def api_test_wechat(request: Request) -> JSONResponse:
        ops = _get_ops()
        if ops is None:
            return JSONResponse({"ok": False, "error": "履约数据库未连接"}, status_code=503)
        try:
            body = await request.json()
        except Exception:
            body = {}
        ok, msg = ops.test_wechat(spt_override=str((body or {}).get("wxpusher_spt") or "").strip())
        return JSONResponse({"ok": ok, "message": msg}, status_code=200 if ok else 400)

    @app.post("/api/fulfillment/test-quote")
    async def api_test_quote(request: Request) -> JSONResponse:
        ops = _get_ops()
        if ops is None:
            return JSONResponse({"ok": False, "error": "履约数据库未连接"}, status_code=503)
        try:
            body = await request.json()
            ok, msg, quote = ops.test_binding_quote(str(body.get("binding_id") or "").strip())
            return JSONResponse({"ok": ok, "message": msg, "quote": quote}, status_code=200 if ok else 404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/fulfillment/test-balance")
    async def api_test_balance(request: Request) -> JSONResponse:
        try:
            body = await request.json()
            uid = str(body.get("upstream_id") or "").strip()
            upstreams = load_fulfillment_upstreams()
            cfg = dict(upstreams.get(uid) or {})
            if not cfg:
                return JSONResponse({"ok": False, "error": f"未找到上游账户配置: {uid}"}, status_code=404)
            atype = str(cfg.get("adapter_type") or "").strip()
            adapter = create_adapter(atype, upstream_id=uid, config=cfg, store=fulfillment_store)
            bal = adapter.check_balance()
            return JSONResponse({"ok": True, "balance": bal.model_dump(mode="json")})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/fulfillment/dry-run")
    async def api_dry_run(request: Request) -> JSONResponse:
        ops = _get_ops()
        if ops is None:
            return JSONResponse({"ok": False, "error": "履约数据库未连接"}, status_code=503)
        try:
            body = await request.json()
            pid = str(body.get("product_id") or "").strip()
            if not pid:
                return JSONResponse({"ok": False, "error": "请选择商品"}, status_code=400)
            res = ops.procurement.fulfill(pid, request_id=f"dryrun_{pid}", dry_run=True)
            return JSONResponse({"ok": True, "result": res.model_dump(mode="json")})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/fulfillment/alerts/ack")
    async def api_ack_alert(request: Request) -> JSONResponse:
        ops = _get_ops()
        if ops is None:
            return JSONResponse({"ok": False, "error": "履约数据库未连接"}, status_code=503)
        try:
            body = await request.json()
            ok = ops.ack_alert(str(body.get("alert_id") or "").strip())
            return JSONResponse({"ok": ok}, status_code=200 if ok else 404)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/fulfillment/sessions/check")
    async def api_check_sessions(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            body = {}
        plat = str((body or {}).get("platform") or "all").strip()
        try:
            if plat in ("", "all"):
                res = active_keeper.check_all(force=True)
            else:
                res = {plat: active_keeper.check_platform(plat, force=True)}
            return JSONResponse({"ok": True, "results": res, "snapshot": active_keeper.snapshot()})
        except ValueError as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)

    @app.post("/api/fulfillment/sessions/keepalive")
    async def api_toggle_keepalive(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            body = {}
        action = str((body or {}).get("action") or "").strip().lower()
        interval = (body or {}).get("interval_seconds")
        if action == "start":
            started = active_keeper.start_background(
                interval_seconds=int(interval) if interval not in (None, "") else None
            )
            return JSONResponse(
                {
                    "ok": True,
                    "started": started,
                    "message": "已启动 16688/链动后台低频保活守卫（掉线立即告警并暂停）",
                    "snapshot": active_keeper.snapshot(),
                }
            )
        if action == "stop":
            active_keeper.stop_background()
            return JSONResponse(
                {
                    "ok": True,
                    "message": "已停止后台保活守卫",
                    "snapshot": active_keeper.snapshot(),
                }
            )
        return JSONResponse({"ok": False, "error": "action 必须为 start 或 stop"}, status_code=400)

    return active_keeper
