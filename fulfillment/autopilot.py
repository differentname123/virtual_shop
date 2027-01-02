# -*- coding: utf-8 -*-
"""店铺 24/7 轻量级自动巡检与自愈守护器（ShopAutopilot）。

核心设计原则（最小高性价比闭环，零多余数据库表、零外部调度依赖）：
1. 悬单自动追查自愈（每 45 秒，单笔有界最多自动追查 15 分钟 / 10 次）：
   对超时卡在 LOCKED 的订单自动向上游查单：确凿已出货则自动补全 DELIVERED 让买家无感拿到卡密；
   确凿未扣款则安全解锁回 UNUSED；仍不明则保持锁定并停追等人工。
2. 上游供货商 7 天防关停保活 + 低余额预警（每 12 小时）：
   自动对已配齐密钥的上游调用 check_balance()，彻底避免 ACG-Faka 连续 7 天无调用自动关闭 API，
   并在余额低于低水位阈值时提前发 1 次去重告警（充值恢复后自动清标）。
3. 下游多账号会话温和保活（每 25 分钟）+ 关联货架低库存预警（每 2 小时）：
   按 account_id 故障域严格隔离；某号掉线或遇风控立刻发 1 次告警并仅暂停该号轮询（绝不狂刷触发风控），
   其余账号照常守护；对绑定了在售本店商品且余量 <= 阈值的货架发去重补货提醒。
"""
from __future__ import annotations

from datetime import datetime, timezone
import logging
import threading
import time
from typing import Any, Callable, Optional

from core.config_loader import load_channel_accounts, load_fulfillment_config, load_fulfillment_upstreams
from fulfillment.adapters import ADAPTER_REGISTRY, create_adapter
from fulfillment.direct_buy import DirectBuyService
from fulfillment.notify import AlertNotifier
from fulfillment.redeem import RedeemService
from fulfillment.schema import AlertLevel, KeyStatus

logger = logging.getLogger("virtual_shop.autopilot")


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


class ShopAutopilot:
    """统一托管悬单自愈、上游保活/余额预警与下游多账号保活/货架低库存巡检的轻量守护线程。"""

    def __init__(
        self,
        redeem_service: RedeemService,
        *,
        notifier: Optional[AlertNotifier] = None,
        tick_seconds: float = 20.0,
        reconcile_interval_seconds: float = 45.0,
        direct_buy_interval_seconds: float = 20.0,   # 20 秒：有待付进货单时温和轮询提卡入库（无单零请求，刚被前端查过自动跳过）
        refill_rule_interval_seconds: float = 600.0, # 10 分钟：检查启用中的低库存自动计量补货规则
        upstream_interval_seconds: float = 43200.0,  # 12 小时：兼顾 ACG-Faka 7 天保活与余额预警
        channel_interval_seconds: float = 1500.0,    # 25 分钟：温和延长多账号会话
        shelf_interval_seconds: float = 7200.0,      # 2 小时：检查关联在售货架库存水位
        reconcile_min_age_seconds: float = 15.0,
        reconcile_max_age_seconds: float = 900.0,    # 单笔超时单最多自动追查 15 分钟（有界防无限循环）
        reconcile_max_attempts: int = 10,
        channel_client_factory: Optional[Callable[[str, dict[str, Any]], Any]] = None,
        upstream_adapter_factory: Optional[Callable[[str, str, dict[str, Any]], Any]] = None,
        direct_buy_service: Optional[DirectBuyService] = None,
    ) -> None:
        self.redeem = redeem_service
        self.store = redeem_service.store
        self.item_store = redeem_service.item_store
        self.notifier = notifier or redeem_service.notifier
        self.direct_buy = direct_buy_service or DirectBuyService(
            self.store,
            item_store=self.item_store,
            notifier=self.notifier,
            channel_client_factory=channel_client_factory,
        )

        self.tick_seconds = max(1.0, float(tick_seconds))
        self.reconcile_interval_seconds = max(1.0, float(reconcile_interval_seconds))
        self.direct_buy_interval_seconds = max(2.0, float(direct_buy_interval_seconds))
        self.refill_rule_interval_seconds = max(10.0, float(refill_rule_interval_seconds))
        self.upstream_interval_seconds = max(5.0, float(upstream_interval_seconds))
        self.channel_interval_seconds = max(5.0, float(channel_interval_seconds))
        self.shelf_interval_seconds = max(5.0, float(shelf_interval_seconds))
        self.reconcile_min_age_seconds = max(0.0, float(reconcile_min_age_seconds))
        self.reconcile_max_age_seconds = max(60.0, float(reconcile_max_age_seconds))
        self.reconcile_max_attempts = max(1, int(reconcile_max_attempts))
        self._channel_client_factory = channel_client_factory
        self._upstream_adapter_factory = upstream_adapter_factory

        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        # 周期调度时间戳（单调时钟）
        self._last_reconcile_mono = 0.0
        self._last_direct_buy_mono = 0.0
        self._last_refill_mono = 0.0
        self._last_upstream_mono = 0.0
        self._last_channel_mono = 0.0
        self._last_shelf_mono = 0.0

        # 运行态可观测状态（有界）
        self._reconcile_attempts: dict[str, int] = {}
        self._paused_accounts: set[str] = set()
        self._sent_alert_keys: set[str] = set()
        self._stats: dict[str, Any] = {
            "started_at": "",
            "last_reconcile_at": "",
            "last_direct_buy_at": "",
            "last_refill_at": "",
            "last_upstream_at": "",
            "last_channel_at": "",
            "last_shelf_at": "",
            "healed_delivered_count": 0,
            "auto_unlocked_count": 0,
            "direct_buy_completed_count": 0,
            "upstreams": {},
            "channels": {},
        }

    def start(self) -> bool:
        """幂等启动后台守护线程。"""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop_event.clear()
            self._stats["started_at"] = _now_iso()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="virtual-shop-autopilot",
                daemon=True,
            )
            self._thread.start()
            return True

    def stop(self, *, join_timeout: float = 2.0) -> None:
        """确定性停止后台守护线程并释放句柄。"""
        self._stop_event.set()
        with self._lock:
            th = self._thread
            self._thread = None
        if th is not None and th.is_alive():
            th.join(timeout=join_timeout)

    def snapshot(self) -> dict[str, Any]:
        """返回供管理台展示的线程安全运行快照。"""
        with self._lock:
            running = self._thread is not None and self._thread.is_alive()
            return {
                "running": running,
                "started_at": self._stats["started_at"],
                "last_reconcile_at": self._stats["last_reconcile_at"],
                "last_direct_buy_at": self._stats["last_direct_buy_at"],
                "last_refill_at": self._stats["last_refill_at"],
                "last_upstream_at": self._stats["last_upstream_at"],
                "last_channel_at": self._stats["last_channel_at"],
                "last_shelf_at": self._stats["last_shelf_at"],
                "healed_delivered_count": int(self._stats["healed_delivered_count"]),
                "auto_unlocked_count": int(self._stats["auto_unlocked_count"]),
                "direct_buy_completed_count": int(self._stats["direct_buy_completed_count"]),
                "paused_accounts": sorted(self._paused_accounts),
                "upstreams": {k: dict(v) for k, v in self._stats["upstreams"].items()},
                "channels": {k: dict(v) for k, v in self._stats["channels"].items()},
            }

    def resume_account(self, account_id: str) -> None:
        """人工重新登录或手动检测成功后解除该账号的后台暂停标记。"""
        aid = str(account_id or "").strip()
        if not aid:
            return
        with self._lock:
            self._paused_accounts.discard(aid)
            self._sent_alert_keys.discard(f"ch_auth:{aid}")
            self._sent_alert_keys.discard(f"ch_chal:{aid}")

    def run_reconcile_pass(self) -> dict[str, Any]:
        """扫描超时卡在 LOCKED 的悬单，向上游查单并做确定性自愈。"""
        now_utc = datetime.now(timezone.utc)
        healed = 0
        unlocked = 0
        checked = 0
        try:
            locked_keys = self.store.list_keys(status=KeyStatus.LOCKED.value, limit=30)
        except Exception as exc:
            logger.warning("[autopilot] 读取 LOCKED 悬单失败: %s", exc)
            return {"checked": 0, "healed": 0, "unlocked": 0, "error": str(exc)}

        active_codes = {k.key_code for k in locked_keys}
        with self._lock:
            # 清理已脱离 LOCKED 状态的计数键，保持字典有界
            for stale in [k for k in self._reconcile_attempts if k not in active_codes]:
                self._reconcile_attempts.pop(stale, None)

        for key in locked_keys:
            if key.locked_at is not None:
                locked_dt = key.locked_at if key.locked_at.tzinfo else key.locked_at.replace(tzinfo=timezone.utc)
                age_sec = (now_utc - locked_dt).total_seconds()
                if age_sec < self.reconcile_min_age_seconds or age_sec > self.reconcile_max_age_seconds:
                    continue
            with self._lock:
                cnt = self._reconcile_attempts.get(key.key_code, 0)
                if cnt >= self.reconcile_max_attempts:
                    continue
                self._reconcile_attempts[key.key_code] = cnt + 1

            checked += 1
            try:
                res = self.redeem.reconcile_locked_key(key.key_code, auto_unlock_if_confirmed=True)
                if res.get("healed"):
                    healed += 1
                elif res.get("unlocked"):
                    unlocked += 1
            except Exception as exc:
                logger.warning("[autopilot] 自动追查悬单 %s 异常: %s", key.key_code, exc)

        with self._lock:
            self._last_reconcile_mono = time.monotonic()
            self._stats["last_reconcile_at"] = _now_iso()
            self._stats["healed_delivered_count"] += healed
            self._stats["auto_unlocked_count"] += unlocked
        return {"checked": checked, "healed": healed, "unlocked": unlocked}

    def run_upstream_pass(self) -> dict[str, Any]:
        """巡检所有已配齐凭证的上游供货商：7 天防关闭保活 + 低余额提前预警。"""
        cfg_ff = load_fulfillment_config()
        raw_thr = cfg_ff.get("low_balance_threshold", 30.0)
        try:
            low_bal_thr = float(raw_thr) if raw_thr not in (None, "") else 30.0
        except (TypeError, ValueError):
            low_bal_thr = 30.0

        upstreams = load_fulfillment_upstreams()
        results: dict[str, Any] = {}

        for uid, ucfg in upstreams.items():
            atype = str(ucfg.get("adapter_type") or "acg_faka").strip()
            cls = ADAPTER_REGISTRY.get(atype)
            if cls is None or not cls.supports_auto_buy:
                continue
            # 未配齐必填凭证的备用源（例如只填了域名的备选站）静默跳过，绝不刷无意义报错
            missing = [
                str(f.get("key") or "")
                for f in cls.config_fields
                if f.get("required") and not str(ucfg.get(str(f.get("key") or "")) or "").strip()
            ]
            if missing:
                results[uid] = {"status": "INCOMPLETE", "detail": "未填齐密钥，已跳过保活"}
                continue

            try:
                adapter = (
                    self._upstream_adapter_factory(uid, atype, dict(ucfg))
                    if self._upstream_adapter_factory is not None
                    else create_adapter(atype, upstream_id=uid, config=dict(ucfg), store=self.store)
                )
                bal = adapter.check_balance()
            except Exception as exc:
                results[uid] = {"status": "ERROR", "detail": str(exc)}
                continue

            now_s = _now_iso()
            if bal.ok:
                self._clear_alert_flag(f"up_err:{uid}")
                results[uid] = {
                    "status": "ONLINE",
                    "balance": bal.balance,
                    "currency": bal.currency or str(ucfg.get("currency") or "CNY"),
                    "checked_at": now_s,
                    "detail": bal.message,
                }
                if low_bal_thr > 0 and bal.balance is not None and float(bal.balance) <= low_bal_thr:
                    self._emit_dedup(
                        flag_key=f"up_lowbal:{uid}",
                        level=AlertLevel.WARNING if float(bal.balance) > 0 else AlertLevel.CRITICAL,
                        category="LOW_BALANCE",
                        title=f"上游供货商余额偏低：{uid}（余 {bal.balance:g} {bal.currency or 'CNY'}）",
                        message=(
                            f"自动保活巡检检测到上游 {uid} 当前余额 {bal.balance:g} {bal.currency or 'CNY'}，"
                            f"已低于预警水位 {low_bal_thr:g}，请趁方便充值以免影响自动出货。"
                        ),
                        upstream_id=uid,
                    )
                else:
                    self._clear_alert_flag(f"up_lowbal:{uid}")
            else:
                results[uid] = {"status": "ERROR", "checked_at": now_s, "detail": bal.message}
                self._emit_dedup(
                    flag_key=f"up_err:{uid}",
                    level=AlertLevel.CRITICAL,
                    category="UPSTREAM_HEALTH_ERROR",
                    title=f"上游供货商接口连通异常：{uid}",
                    message=f"自动保活巡检失败：{bal.message}。请检查上游密钥、余额或接口是否被关闭。",
                    upstream_id=uid,
                )

        with self._lock:
            self._last_upstream_mono = time.monotonic()
            self._stats["last_upstream_at"] = _now_iso()
            self._stats["upstreams"] = results
        return results

    def run_channel_pass(self, *, check_shelf: bool = False, force_paused: bool = False) -> dict[str, Any]:
        """巡检所有已登录下游收款账号：温和会话保活 + 可选在售关联货架低库存扫描（账号级故障域隔离）。"""
        from channels.registry import create_channel_client_for_account
        from channels.schema import ChannelAuthError, ChannelChallengeError

        cfg_ff = load_fulfillment_config()
        try:
            shelf_thr = int(cfg_ff.get("shelf_low_stock_threshold", 3))
        except (TypeError, ValueError):
            shelf_thr = 3

        # 收集当前公开在售本店商品指向的收款链接集合，只对真正挂在商城卖的货架发低库存告警
        linked_urls: dict[str, str] = {}
        if check_shelf and self.item_store is not None:
            try:
                items = (
                    list(self.item_store.list_all_items(only_managed=False, limit=300))
                    if hasattr(self.item_store, "list_all_items")
                    else list(self.item_store.list_items())
                )
                for it in items:
                    if it.enabled and str(it.url or "").strip():
                        linked_urls[str(it.url).strip()] = it.title
            except Exception:
                linked_urls = {}

        accounts = load_channel_accounts(include_legacy_defaults=True)
        results: dict[str, Any] = {}

        for aid, acfg in accounts.items():
            if not acfg.get("enabled", True):
                continue
            alias = str(acfg.get("alias") or aid)
            if not (str(acfg.get("token") or "").strip() or str(acfg.get("cookie") or "").strip()):
                results[aid] = {"alias": alias, "platform": acfg.get("platform", ""), "status": "NOT_CONFIGURED"}
                continue

            with self._lock:
                if aid in self._paused_accounts and not force_paused:
                    prev = self._stats["channels"].get(aid) or {}
                    results[aid] = {**prev, "alias": alias, "paused": True}
                    continue

            now_s = _now_iso()
            try:
                client = (
                    self._channel_client_factory(aid, dict(acfg))
                    if self._channel_client_factory is not None
                    else create_channel_client_for_account(aid, acfg)
                )
                with client:
                    health = client.verify_auth()
                    if not (health.ok and health.auth_valid):
                        raise ChannelAuthError(health.detail or "登录态已过期")

                    self.resume_account(aid)
                    low_goods_count = 0
                    if check_shelf and shelf_thr >= 0:
                        _, goods_rows = client.list_goods(page=1, page_size=100, self_only=True)
                        for g in goods_rows:
                            if not g.on_shelf or g.stock_count is None:
                                continue
                            # 仅对“本店在售商品已指向该链接”的货架触发低库存提醒，避免无关历史测试品误报
                            matched_title = linked_urls.get(str(g.item_url or "").strip())
                            if not matched_title:
                                continue
                            flag_key = f"shelf_low:{aid}:{g.goods_id}"
                            if g.stock_count <= shelf_thr:
                                low_goods_count += 1
                                self._emit_dedup(
                                    flag_key=flag_key,
                                    level=AlertLevel.CRITICAL if g.stock_count == 0 else AlertLevel.WARNING,
                                    category="SHELF_LOW_STOCK",
                                    title=f"收款货架提货密{'已售罄' if g.stock_count == 0 else '偏低'}：{alias} · {g.name}（余 {g.stock_count}）",
                                    message=(
                                        f"在售商品「{matched_title}」指向的收款货架「{alias} / {g.name} (#{g.goods_id})」"
                                        f"当前仅剩 {g.stock_count} 张提货密（预警阈值 {shelf_thr}），"
                                        "请到管理台「3. 下游收款」点「补提货密」一键补货以免丢单。"
                                    ),
                                    upstream_id=aid,
                                )
                            else:
                                self._clear_alert_flag(flag_key)

                    results[aid] = {
                        "alias": alias,
                        "platform": acfg.get("platform", ""),
                        "status": "ONLINE",
                        "merchant_id": str(health.merchant_id or ""),
                        "paused": False,
                        "low_goods_count": low_goods_count,
                        "checked_at": now_s,
                    }
            except ChannelAuthError as exc:
                with self._lock:
                    self._paused_accounts.add(aid)
                results[aid] = {
                    "alias": alias,
                    "platform": acfg.get("platform", ""),
                    "status": "AUTH_EXPIRED",
                    "paused": True,
                    "detail": str(exc),
                    "checked_at": now_s,
                }
                self._emit_dedup(
                    flag_key=f"ch_auth:{aid}",
                    level=AlertLevel.CRITICAL,
                    category="CHANNEL_SESSION_EXPIRED",
                    title=f"下游收款账号已掉线：{alias}（待网页登录续签）",
                    message=(
                        f"账号「{alias}」登录态已过期（{exc}），已自动暂停该账号后台心跳防触发风控。\n"
                        "说明：已上架的提货密照常发货不丢单；请在管理台「3. 下游收款」点该账号「网页登录」续签。"
                    ),
                    upstream_id=aid,
                )
            except ChannelChallengeError as exc:
                with self._lock:
                    self._paused_accounts.add(aid)
                results[aid] = {
                    "alias": alias,
                    "platform": acfg.get("platform", ""),
                    "status": "CHALLENGE_BLOCKED",
                    "paused": True,
                    "detail": str(exc),
                    "checked_at": now_s,
                }
                self._emit_dedup(
                    flag_key=f"ch_chal:{aid}",
                    level=AlertLevel.CRITICAL,
                    category="CHANNEL_SESSION_CHALLENGED",
                    title=f"下游收款账号触发风控校验：{alias}（已自动暂停心跳）",
                    message=f"账号「{alias}」巡检命中校验（{exc}），已隔离暂停该账号巡检，其余账号不受影响。",
                    upstream_id=aid,
                )
            except Exception as exc:
                results[aid] = {
                    "alias": alias,
                    "platform": acfg.get("platform", ""),
                    "status": "ERROR",
                    "paused": False,
                    "detail": str(exc),
                    "checked_at": now_s,
                }

        with self._lock:
            now_m = time.monotonic()
            self._last_channel_mono = now_m
            self._stats["last_channel_at"] = _now_iso()
            if check_shelf:
                self._last_shelf_mono = now_m
                self._stats["last_shelf_at"] = _now_iso()
            self._stats["channels"] = results
        return results

    def run_direct_buy_pass(self) -> dict[str, Any]:
        """自动扫描待付款自营进货单：到账即提卡、验数、灌入自有库存或自营货架（与前端查账去重防叠加）。"""
        res = self.direct_buy.poll_all_pending_jobs(min_poll_gap_seconds=12.0)
        with self._lock:
            self._last_direct_buy_mono = time.monotonic()
            self._stats["last_direct_buy_at"] = _now_iso()
            self._stats["direct_buy_completed_count"] += int(res.get("completed") or 0)
        return res

    def run_refill_rules_pass(self) -> dict[str, Any]:
        """巡检启用中的低库存自动计量补货规则（库存 <= 警戒线且无待付单时自动建单）。"""
        res = self.direct_buy.evaluate_refill_rules()
        with self._lock:
            self._last_refill_mono = time.monotonic()
            self._stats["last_refill_at"] = _now_iso()
        return res

    def run_once(self, *, scope: str = "all", force_paused: bool = True) -> dict[str, Any]:
        """按需立即执行一次巡检（供管理台「立即巡检」按钮与单测调用）。"""
        sc = str(scope or "all").strip().lower()
        out: dict[str, Any] = {}
        if sc in ("all", "reconcile"):
            out["reconcile"] = self.run_reconcile_pass()
        if sc in ("all", "direct_buy"):
            out["direct_buy"] = self.run_direct_buy_pass()
        if sc in ("all", "refill"):
            out["refill"] = self.run_refill_rules_pass()
        if sc in ("all", "upstreams"):
            out["upstreams"] = self.run_upstream_pass()
        if sc in ("all", "channels"):
            out["channels"] = self.run_channel_pass(check_shelf=True, force_paused=force_paused)
        out["snapshot"] = self.snapshot()
        return out

    def _emit_dedup(
        self,
        *,
        flag_key: str,
        level: AlertLevel,
        category: str,
        title: str,
        message: str,
        upstream_id: str = "",
    ) -> None:
        with self._lock:
            if flag_key in self._sent_alert_keys:
                return
            self._sent_alert_keys.add(flag_key)
        if self.notifier is not None:
            self.notifier.emit(
                level=level,
                category=category,
                title=title,
                message=message,
                upstream_id=upstream_id,
            )

    def _clear_alert_flag(self, flag_key: str) -> None:
        with self._lock:
            self._sent_alert_keys.discard(flag_key)

    def _run_loop(self) -> None:
        # 启动后先温和等待 10 秒再做首次巡检，不抢占应用冷启动资源
        if self._stop_event.wait(10.0):
            return
        while not self._stop_event.is_set():
            now_m = time.monotonic()
            try:
                if (now_m - self._last_reconcile_mono) >= self.reconcile_interval_seconds:
                    self.run_reconcile_pass()
            except Exception as exc:
                logger.warning("[autopilot] reconcile 周期异常（已隔离）: %s", exc)

            if self._stop_event.is_set():
                break
            now_m = time.monotonic()
            try:
                if (now_m - self._last_direct_buy_mono) >= self.direct_buy_interval_seconds:
                    self.run_direct_buy_pass()
            except Exception as exc:
                logger.warning("[autopilot] direct_buy 轮询周期异常（已隔离）: %s", exc)

            if self._stop_event.is_set():
                break
            now_m = time.monotonic()
            try:
                if (
                    self._last_refill_mono == 0.0
                    or (now_m - self._last_refill_mono) >= self.refill_rule_interval_seconds
                ):
                    self.run_refill_rules_pass()
            except Exception as exc:
                logger.warning("[autopilot] refill 计量补货周期异常（已隔离）: %s", exc)

            if self._stop_event.is_set():
                break
            now_m = time.monotonic()
            try:
                if (
                    self._last_upstream_mono == 0.0
                    or (now_m - self._last_upstream_mono) >= self.upstream_interval_seconds
                ):
                    self.run_upstream_pass()
            except Exception as exc:
                logger.warning("[autopilot] upstream 保活周期异常（已隔离）: %s", exc)

            if self._stop_event.is_set():
                break
            now_m = time.monotonic()
            try:
                due_shelf = (
                    self._last_shelf_mono == 0.0
                    or (now_m - self._last_shelf_mono) >= self.shelf_interval_seconds
                )
                due_ch = (
                    self._last_channel_mono == 0.0
                    or (now_m - self._last_channel_mono) >= self.channel_interval_seconds
                )
                if due_ch or due_shelf:
                    self.run_channel_pass(check_shelf=due_shelf, force_paused=False)
            except Exception as exc:
                logger.warning("[autopilot] channel 保活周期异常（已隔离）: %s", exc)

            if self._stop_event.wait(self.tick_seconds):
                break
