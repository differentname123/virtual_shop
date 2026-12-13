# -*- coding: utf-8 -*-
"""极简统一微信通知模块：持久化记录告警，并通过 WxPusher SPT 极简接口直推个人微信（绝不阻塞主提货链路）。"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Callable, Optional

import httpx

from core.config_loader import load_fulfillment_config
from fulfillment.schema import AlertLevel, FulfillmentAlert
from fulfillment.store import FulfillmentStoreProtocol

logger = logging.getLogger(__name__)

WXPUSHER_SIMPLE_PUSH_URL = "https://wxpusher.zjiecode.com/api/send/message/simple-push"


class AlertNotifier:
    """将待处理订单与履约异常持久化入库，并异步调用 WxPusher SPT 直推个人微信。"""

    def __init__(
        self,
        store: FulfillmentStoreProtocol,
        *,
        spt_provider: Optional[Callable[[], str]] = None,
        manage_url_provider: Optional[Callable[[], str]] = None,
        http_client: Optional[httpx.Client] = None,
    ) -> None:
        self.store = store
        self._spt_provider = spt_provider
        self._manage_url_provider = manage_url_provider
        self._injected_client = http_client

    def _resolve_spt(self) -> str:
        if self._spt_provider is not None:
            return str(self._spt_provider() or "").strip()
        env_spt = str(os.environ.get("VIRTUAL_SHOP_WXPUSHER_SPT") or "").strip()
        if env_spt:
            return env_spt
        return str(load_fulfillment_config().get("wxpusher_spt") or "").strip()

    def _resolve_manage_url(self) -> str:
        if self._manage_url_provider is not None:
            return str(self._manage_url_provider() or "").strip()
        base = str(load_fulfillment_config().get("redeem_base_url") or "").strip().rstrip("/")
        return f"{base}/manage" if base else ""

    def emit(
        self,
        *,
        level: AlertLevel,
        category: str,
        title: str,
        message: str,
        product_id: str = "",
        request_id: str = "",
        upstream_id: str = "",
        details: Optional[dict[str, Any]] = None,
    ) -> FulfillmentAlert:
        alert = FulfillmentAlert(
            level=level,
            category=category,
            title=title,
            message=message,
            product_id=product_id,
            request_id=request_id,
            upstream_id=upstream_id,
            details=dict(details or {}),
        )
        try:
            saved = self.store.create_alert(alert)
        except Exception as exc:
            logger.error("写入履约告警到数据库失败: %s", exc)
            saved = alert

        spt = self._resolve_spt()
        if spt:
            manage_url = self._resolve_manage_url()
            threading.Thread(
                target=self._push_wxpusher_with_retry,
                args=(spt, saved.title, saved.message, manage_url),
                daemon=True,
            ).start()
        return saved

    def send_test(self, *, spt_override: str = "") -> tuple[bool, str]:
        """同步发送一条测试消息到微信，方便配置后当场核验手机能否 1 秒收到。"""
        spt = str(spt_override or "").strip() or self._resolve_spt()
        if not spt:
            return False, "尚未配置 WxPusher SPT 密钥（请先在 WxPusher 公众号获取 SPT_xxx 并保存）"
        manage_url = self._resolve_manage_url()
        return self._post_wxpusher_once(
            spt=spt,
            summary="虚拟商品履约系统 · 微信通知测试",
            content="收到这条消息说明 WxPusher 微信通知已联通！后续买家提货或系统异常将 1 秒直达你的微信。",
            url=manage_url,
        )

    def _post_wxpusher_once(
        self,
        *,
        spt: str,
        summary: str,
        content: str,
        url: str = "",
    ) -> tuple[bool, str]:
        payload: dict[str, Any] = {
            "spt": spt,
            "summary": str(summary or "系统通知")[:100],
            "content": str(content or summary or ""),
            "contentType": 1,
        }
        if url:
            payload["url"] = url[:1000]

        should_close = self._injected_client is None
        client = self._injected_client or httpx.Client(timeout=8.0)
        try:
            resp = client.post(WXPUSHER_SIMPLE_PUSH_URL, json=payload)
            try:
                data = resp.json()
            except Exception:
                data = {}
            if resp.status_code == 200 and isinstance(data, dict) and data.get("code") == 1000:
                return True, "微信测试消息发送成功，请查看手机微信"
            msg = data.get("msg") if isinstance(data, dict) else resp.text[:200]
            return False, f"WxPusher 返回异常 (HTTP {resp.status_code}): {msg}"
        except Exception as exc:
            return False, f"WxPusher 网络请求异常: {exc}"
        finally:
            if should_close:
                client.close()

    def _push_wxpusher_with_retry(self, spt: str, title: str, message: str, url: str) -> None:
        # 轻量重试 1 次（隔 2 秒），避免偶发网络抖动丢单提醒，同时绝不无限重试
        for attempt in range(2):
            ok, err = self._post_wxpusher_once(
                spt=spt,
                summary=title,
                content=f"{title}\n\n{message}",
                url=url,
            )
            if ok:
                return
            logger.warning("WxPusher 推送失败 (第 %d 次): %s", attempt + 1, err)
            if attempt == 0:
                time.sleep(2.0)
