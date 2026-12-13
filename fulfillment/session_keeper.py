# -*- coding: utf-8 -*-
"""16688 / 链动小铺商户会话温和保活与掉线即时告警守卫（独立故障域、绝不死循环撞风控）。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import threading
from typing import Any, Callable, Optional

from fulfillment.notify import AlertNotifier
from fulfillment.schema import AlertLevel

logger = logging.getLogger(__name__)

MANAGED_CHANNEL_PLATFORMS: tuple[str, ...] = ("faka_16688", "ldxp")
_PLATFORM_LABELS: dict[str, str] = {
    "faka_16688": "16688 卡网",
    "ldxp": "链动小铺 (wzyp.cn)",
}
_LOGIN_HINTS: dict[str, str] = {
    "faka_16688": "请在工作台「1c. 货源广场」切至 16688 点击登录，或运行 python run_16688.py --mode login",
    "ldxp": "请在工作台「1c. 货源广场」点击链动登录，或运行 python run_ldxp.py 完成登录",
}


@dataclass(frozen=True)
class SessionProbeResult:
    """单次只读会话存活探测结果。"""

    platform: str
    status: str  # ONLINE / AUTH_EXPIRED / CHALLENGE_BLOCKED / ERROR
    merchant_id: str = ""
    detail: str = ""


ProbeFunc = Callable[[str], SessionProbeResult]


def default_probe_channel_session(platform: str) -> SessionProbeResult:
    """复用既有 channels 客户端执行单次只读 verify_auth（不自动弹窗、不绕过验证码）。"""
    from channels import create_channel_client
    from channels.schema import ChannelAuthError, ChannelChallengeError

    plat = str(platform or "").strip()
    try:
        with create_channel_client(plat, auto_refresh_auth=False) as client:
            health = client.verify_auth()
            return SessionProbeResult(
                platform=plat,
                status="ONLINE" if (health.ok and health.auth_valid) else "AUTH_EXPIRED",
                merchant_id=str(health.merchant_id or ""),
                detail=str(health.detail or "在线"),
            )
    except ChannelAuthError as exc:
        return SessionProbeResult(platform=plat, status="AUTH_EXPIRED", detail=str(exc))
    except ChannelChallengeError as exc:
        return SessionProbeResult(platform=plat, status="CHALLENGE_BLOCKED", detail=str(exc))
    except Exception as exc:
        return SessionProbeResult(platform=plat, status="ERROR", detail=str(exc))


class ChannelSessionKeeper:
    """
    16688 与链动小铺商户会话温和保活器：
    1. 每隔 interval_seconds（默认 25 分钟，极低频）调用一次平台只读心跳接口，延长滑动 Session；
    2. 按平台独立故障域隔离：一家掉线绝不影响另一家；
    3. 一旦检测到 AUTH_EXPIRED 或 CHALLENGE_BLOCKED，立刻发送 1 次掉线告警（含不丢单说明），
       并自动暂停该平台的后台轮询，直到人工续签登录后点「重新检测」，严禁对着过期会话狂刷触发风控。
    """

    def __init__(
        self,
        *,
        notifier: Optional[AlertNotifier] = None,
        probe_fn: Optional[ProbeFunc] = None,
        platforms: tuple[str, ...] = MANAGED_CHANNEL_PLATFORMS,
        interval_seconds: int = 1500,
    ) -> None:
        self.notifier = notifier
        self._probe_fn = probe_fn or default_probe_channel_session
        self.platforms = tuple(platforms)
        self.interval_seconds = max(300, min(7200, int(interval_seconds)))

        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._states: dict[str, dict[str, Any]] = {
            plat: {
                "platform": plat,
                "label": _PLATFORM_LABELS.get(plat, plat),
                "status": "UNKNOWN",
                "merchant_id": "",
                "detail": "尚未检测",
                "paused": False,
                "last_checked_at": "",
                "last_online_at": "",
                "alert_sent": False,
                "login_hint": _LOGIN_HINTS.get(plat, ""),
            }
            for plat in self.platforms
        }

    def snapshot(self) -> dict[str, Any]:
        """返回供工作台或 CLI 展示的线程安全状态快照。"""
        with self._lock:
            running = self._thread is not None and self._thread.is_alive()
            return {
                "running": running,
                "interval_seconds": self.interval_seconds,
                "platforms": {k: dict(v) for k, v in self._states.items()},
            }

    def check_platform(self, platform: str, *, force: bool = False) -> dict[str, Any]:
        """检测单个平台登录态；默认跳过已处于掉线暂停状态的平台，除非人工 force=True 触发重检。"""
        plat = str(platform or "").strip()
        with self._lock:
            state = self._states.get(plat)
            if state is None:
                raise ValueError(f"不支持的渠道平台: {plat}")
            if state["paused"] and not force:
                return dict(state)

        res = self._probe_fn(plat)
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        emit_alert = False
        alert_level = AlertLevel.CRITICAL
        alert_category = "CHANNEL_SESSION_EXPIRED"
        alert_title = ""
        alert_msg = ""

        with self._lock:
            state = self._states[plat]
            state["status"] = res.status
            state["merchant_id"] = res.merchant_id
            state["detail"] = res.detail
            state["last_checked_at"] = now_iso

            if res.status == "ONLINE":
                state["last_online_at"] = now_iso
                state["paused"] = False
                state["alert_sent"] = False
            elif res.status in ("AUTH_EXPIRED", "CHALLENGE_BLOCKED"):
                # 掉线或遇风控立刻暂停该平台后台探测，严禁死循环请求
                state["paused"] = True
                if not state["alert_sent"]:
                    state["alert_sent"] = True
                    emit_alert = True
                    label = state["label"]
                    if res.status == "AUTH_EXPIRED":
                        alert_category = "CHANNEL_SESSION_EXPIRED"
                        alert_title = f"{label} 商户会话已掉线（待扫码续签）"
                        alert_msg = (
                            f"{label} 后台登录态已过期（{res.detail}），已自动暂停后台心跳防止异常请求。\n"
                            f"说明：这不影响已上架提货密钥的买家付款与 /get 自助提货，仅影响补密钥/改价/货源广场同步。\n"
                            f"续签方式：{state['login_hint']}，续签后点击「立即检测」即可恢复保活。"
                        )
                    else:
                        alert_category = "CHANNEL_SESSION_CHALLENGED"
                        alert_title = f"{label} 触发上游风控校验，已暂停保活"
                        alert_msg = (
                            f"{label} 探测命中风控拦截（{res.detail}），已自动暂停探测等待人工排查。"
                        )
            out = dict(state)

        if emit_alert and self.notifier is not None:
            self.notifier.emit(
                level=alert_level,
                category=alert_category,
                title=alert_title,
                message=alert_msg,
                upstream_id=plat,
                details={"platform": plat, "status": res.status, "detail": res.detail},
            )
        return out

    def check_all(self, *, force: bool = False) -> dict[str, dict[str, Any]]:
        """依次检测所有托管平台（单平台异常不阻断另一平台）。"""
        results: dict[str, dict[str, Any]] = {}
        for plat in self.platforms:
            results[plat] = self.check_platform(plat, force=force)
        return results

    def start_background(self, *, interval_seconds: Optional[int] = None) -> bool:
        """启动后台低频温和保活线程（幂等：已运行则不重复启动）。"""
        with self._lock:
            if interval_seconds is not None:
                self.interval_seconds = max(300, min(7200, int(interval_seconds)))
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="channel-session-keeper",
                daemon=True,
            )
            self._thread.start()
            return True

    def stop_background(self, *, join_timeout: float = 2.0) -> None:
        """确定性停止后台保活线程。"""
        self._stop_event.set()
        with self._lock:
            th = self._thread
            self._thread = None
        if th is not None and th.is_alive():
            th.join(timeout=join_timeout)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.check_all(force=False)
            except Exception as exc:
                logger.warning("ChannelSessionKeeper 巡检异常（已隔离）: %s", exc)
            if self._stop_event.wait(self.interval_seconds):
                break
