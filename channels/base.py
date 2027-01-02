# -*- coding: utf-8 -*-
"""双平台渠道货架客户端抽象底座、安全兑换码生成、统一传输与故障域隔离（SSOT）。"""
from __future__ import annotations

import json
import logging
import secrets
import threading
import time
from abc import ABC, abstractmethod
from typing import Any, Callable, Mapping, Optional, Sequence

from core.http_contract import HttpResponse
from core.human_http import PooledHumanPostTransport
from supply.base import clean_text

from channels.schema import (
    ChannelApiError,
    ChannelAuthError,
    ChannelCardBatchResult,
    ChannelCardStockPage,
    ChannelCategory,
    ChannelChallengeError,
    ChannelComplaintItem,
    ChannelDockResult,
    ChannelGoods,
    ChannelGoodsSpec,
    ChannelHealthResult,
    ChannelNotFoundError,
    ChannelOrderItem,
    ChannelStatusResult,
    ChannelSupplyItem,
    ChannelTransportError,
    ChannelValidationError,
    ChannelWalletOverview,
)

logger = logging.getLogger("virtual_shop.channels")

# 剔除易混淆字符 0/O/1/I，避免买家人工抄录兑换码时看错
_REDEEM_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
MAX_BATCH_CARDS = 50_000

_AUTH_ERR_KEYWORDS = ("登录", "token", "未授权", "失效", "unauthorized", "expire", "过期")
_CHALLENGE_ERR_KEYWORDS = ("安全验证", "验证码", "人机", "频繁", "too many", "waf")
_NOT_FOUND_ERR_KEYWORDS = ("未找到", "不存在", "已删除", "未建立", "找不到", "not found")


def generate_redeem_codes(
    count: int,
    *,
    prefix: str = "",
    groups: int = 4,
    group_len: int = 4,
) -> list[str]:
    """
    使用密码学安全随机源 `secrets` 生成高熵、无歧义、批次内绝对唯一的兑换码列表。
    默认 4×4=16 位字符，单码熵约 80 bit，不可枚举预测。
    """
    try:
        n = int(count)
    except (TypeError, ValueError) as exc:
        raise ChannelValidationError(f"生成兑换码数量非法: {count!r}") from exc
    if n < 1 or n > MAX_BATCH_CARDS:
        raise ChannelValidationError(f"单次生成兑换码数量必须在 1～{MAX_BATCH_CARDS} 之间，收到: {n}")

    try:
        g = int(groups)
        gl = int(group_len)
    except (TypeError, ValueError) as exc:
        raise ChannelValidationError("兑换码分段参数 groups / group_len 必须为整数") from exc
    if g < 1 or g > 8 or gl < 2 or gl > 12:
        raise ChannelValidationError(f"兑换码分段参数超出允许范围: groups={g}, group_len={gl}")

    raw_prefix = str(prefix or "").strip().strip("-")
    if any(ch.isspace() for ch in raw_prefix):
        raise ChannelValidationError("兑换码前缀不能包含空白或换行字符")
    if len(raw_prefix) > 16:
        raise ChannelValidationError("兑换码前缀长度不能超过 16 位")

    codes: list[str] = []
    seen: set[str] = set()
    max_attempts = max(n * 10, 100)
    attempts = 0
    while len(codes) < n and attempts < max_attempts:
        attempts += 1
        body = "-".join(
            "".join(secrets.choice(_REDEEM_ALPHABET) for _ in range(gl))
            for _ in range(g)
        )
        code = f"{raw_prefix}-{body}" if raw_prefix else body
        if code not in seen:
            seen.add(code)
            codes.append(code)

    if len(codes) < n:
        raise ChannelValidationError("兑换码空间不足以生成指定数量的不重复随机码，请增加长度或减少单批数量")
    return codes


def sanitize_card_lines(cards: Sequence[str]) -> list[str]:
    """
    严格清洗待上传卡密列表：
    - 去除首尾空白并跳过全空白项；
    - 拒绝单条卡密内部夹带换行符（防止按行拆分时产生注入裂行）；
    - 批次内去重保序，并校验总数在 1～50,000 之间。
    """
    if isinstance(cards, (str, bytes)):
        raise ChannelValidationError("cards 参数必须是字符串序列，不能直接传单个字符串")
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in cards or ():
        s = str(raw or "")
        if "\n" in s or "\r" in s:
            raise ChannelValidationError("单条卡密内部不能包含换行符 (\\n / \\r)")
        item = s.strip()
        if not item:
            continue
        if item not in seen:
            seen.add(item)
            cleaned.append(item)

    if not cleaned:
        raise ChannelValidationError("有效卡密列表不能为空")
    if len(cleaned) > MAX_BATCH_CARDS:
        raise ChannelValidationError(f"单次最多上传 {MAX_BATCH_CARDS} 条卡密，当前: {len(cleaned)}")
    return cleaned


class PooledChromeTransport(PooledHumanPostTransport):
    """
    复用 `core/human_http.py` 进程级长连接会话池、跨进程冷却与按平台独立代理的 Chrome TLS 传输层。
    按 `pool_key`（如 `acct:<account_id>`）隔离账号 Cookie 与 TLS 会话，告别“一请求一握手”。
    """

    def __init__(
        self,
        *,
        pool_key: str,
        platform: str = "",
        timeout: float = 15.0,
        proxy_url: Optional[str] = None,
    ) -> None:
        super().__init__(
            pool_key=str(pool_key or "channels_default").strip(),
            platform=platform,
            timeout=timeout,
            proxy_url=proxy_url,
        )


def create_chrome_transport(
    *,
    timeout: float = 15.0,
    pool_key: str = "channels_default",
    platform: str = "",
    proxy_url: Optional[str] = None,
) -> Optional[PooledChromeTransport]:
    """
    创建支持 Chrome TLS HTTP/2 长连接复用与跨进程风控冷却的共享传输客户端；
    未安装 `curl_cffi` 时返回 `None`（保持历史 Fail-Closed 契约与既有测试桩兼容）。
    """
    try:
        import curl_cffi  # noqa: F401  # type: ignore[import-not-found]
    except Exception:
        return None
    return PooledChromeTransport(
        pool_key=pool_key,
        platform=platform,
        timeout=timeout,
        proxy_url=proxy_url,
    )


def create_pooled_chrome_transport(
    *,
    pool_key: str,
    platform: str = "",
    timeout: float = 15.0,
    proxy_url: Optional[str] = None,
) -> PooledChromeTransport:
    """创建按账号/业务域隔离的长连接 Chrome TLS 传输句柄。"""
    return PooledChromeTransport(
        pool_key=pool_key,
        platform=platform,
        timeout=timeout,
        proxy_url=proxy_url,
    )


class ChannelClient(ABC):
    """
    双平台（16688 / 链动小铺）统一货架操作抽象基类。
    所有动作遵循 Fail-Closed 原则与故障域隔离：不静默吞错、不在 429/网络抖动时误判商品状态。
    """

    platform: str = ""

    def __init__(
        self,
        *,
        base_url: str,
        http_client: Optional[Any] = None,
        request_interval_seconds: float = 0.4,
        timeout: float = 15.0,
        use_proxy: bool = False,
        auto_refresh_auth: bool = False,
    ) -> None:
        self.base_url = str(base_url or "").strip().rstrip("/")
        # 强制请求间隔不低于 0.2s，防止高频并发操作触发平台风控或 429 限流
        try:
            iv = float(request_interval_seconds)
        except (TypeError, ValueError):
            iv = 0.4
        self.request_interval_seconds = max(0.2, min(10.0, iv))
        self.timeout = max(5.0, float(timeout or 15.0))
        self.use_proxy = bool(use_proxy)
        self.auto_refresh_auth = bool(auto_refresh_auth)
        self._last_req_ts = 0.0
        self._rate_lock = threading.Lock()

        if http_client is not None:
            self._client = http_client
            self._own_client = False
        else:
            chrome_cli = create_chrome_transport(
                timeout=self.timeout,
                pool_key=f"ch_default:{self.platform or 'generic'}",
                platform=self.platform,
            )
            if chrome_cli is None:
                raise ChannelTransportError("缺少 curl_cffi 依赖，无法构建安全的 Chrome TLS 传输通道")
            self._client = chrome_cli
            self._own_client = True

    def __enter__(self) -> "ChannelClient":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        if self._own_client and hasattr(self._client, "close"):
            self._client.close()

    def _sleep_polite(self) -> None:
        # PooledChromeTransport 内部已执行进程级按域名串行拟人节流与随机抖动，避免重复休眠
        if getattr(self._client, "is_pooled_human_transport", False):
            return
        with self._rate_lock:
            now = time.monotonic()
            if self._last_req_ts > 0:
                wait_sec = self.request_interval_seconds - (now - self._last_req_ts)
                if wait_sec > 0:
                    time.sleep(wait_sec)
            self._last_req_ts = time.monotonic()

    @abstractmethod
    def _build_headers(self) -> dict[str, str]:
        """构建平台所需的认证与来源请求头。"""

    @abstractmethod
    def _has_credentials(self) -> bool:
        """判断当前内存态是否持有基本认证凭证。"""

    def _post_envelope(
        self,
        path: str,
        payload: Optional[Mapping[str, Any]] = None,
        *,
        allow_not_found: bool = False,
        _retry_auth: bool = True,
    ) -> dict[str, Any]:
        """
        统一的商户后台 JSON POST 请求执行器：
        - 严格分类 401/403/429/5xx/非 JSON/业务 code!=1；
        - 遇到 401/鉴权失效时，仅当 `auto_refresh_auth=True` 且本次尚未续签过，尝试一次无头续签并重放。
        """
        if not self._has_credentials():
            if self.auto_refresh_auth and _retry_auth and self.refresh_auth_headless():
                return self._post_envelope(
                    path,
                    payload,
                    allow_not_found=allow_not_found,
                    _retry_auth=False,
                )
            raise ChannelAuthError(f"[{self.platform}] 未配置登录凭证或已失效，请重新登录")

        url = f"{self.base_url}/{path.lstrip('/')}"
        rate_waits = (2.0, 5.0)
        rate_attempt = 0

        while True:
            self._sleep_polite()
            resp = self._client.post(
                url,
                use_proxy=self.use_proxy,
                headers=self._build_headers(),
                json_body=dict(payload or {}),
                timeout=self.timeout,
            )

            if resp.error:
                raise ChannelTransportError(f"[{self.platform}] {resp.error_type or 'http_error'}: {resp.error}")

            if resp.status_code == 401:
                if self.auto_refresh_auth and _retry_auth and self.refresh_auth_headless():
                    return self._post_envelope(
                        path,
                        payload,
                        allow_not_found=allow_not_found,
                        _retry_auth=False,
                    )
                raise ChannelAuthError(f"[{self.platform}] HTTP 401: 登录态已过期 ({path})")

            if resp.challenge and resp.challenge.blocked:
                if resp.challenge.blocker_type == "local_cooldown":
                    raise ChannelChallengeError(resp.challenge.detail or f"[{self.platform}] 域名冷却保护中")
                if resp.status_code == 429 and rate_attempt < len(rate_waits):
                    delay = rate_waits[rate_attempt]
                    rate_attempt += 1
                    logger.warning("[%s] HTTP 429 限流，%.1fs 后重试 (%s)", self.platform, delay, path)
                    time.sleep(delay)
                    continue
                raise ChannelChallengeError(
                    f"[{self.platform}] 命中风控拦截 ({resp.challenge.blocker_type}): {resp.challenge.detail}"
                )

            if resp.status_code == 403:
                try:
                    err_obj = json.loads(resp.text or "{}")
                except Exception:
                    err_obj = {}
                msg = clean_text(err_obj.get("msg") if isinstance(err_obj, Mapping) else "")
                if msg and any(k in msg.lower() for k in _AUTH_ERR_KEYWORDS):
                    if self.auto_refresh_auth and _retry_auth and self.refresh_auth_headless():
                        return self._post_envelope(
                            path,
                            payload,
                            allow_not_found=allow_not_found,
                            _retry_auth=False,
                        )
                    raise ChannelAuthError(f"[{self.platform}] HTTP 403 鉴权失败: {msg}")
                raise ChannelChallengeError(f"[{self.platform}] HTTP 403 被上游拒绝: {msg or 'Forbidden'}")

            if resp.status_code >= 500:
                raise ChannelTransportError(f"[{self.platform}] HTTP {resp.status_code} 服务异常 ({path})")

            if resp.status_code < 200 or resp.status_code >= 300:
                raise ChannelTransportError(f"[{self.platform}] HTTP {resp.status_code} 非预期响应 ({path})")

            try:
                body = json.loads(resp.text or "")
            except Exception as exc:
                raise ChannelTransportError(f"[{self.platform}] 响应非合法 JSON ({path}): {exc}") from exc

            if not isinstance(body, Mapping):
                raise ChannelTransportError(f"[{self.platform}] 响应体不是 JSON 对象 ({path})")

            code = body.get("code")
            if code != 1:
                msg = clean_text(body.get("msg") or body.get("message") or "")
                low = msg.lower()
                if code in (401, -1, 4001) or any(k in low for k in _AUTH_ERR_KEYWORDS):
                    if self.auto_refresh_auth and _retry_auth and self.refresh_auth_headless():
                        return self._post_envelope(
                            path,
                            payload,
                            allow_not_found=allow_not_found,
                            _retry_auth=False,
                        )
                    raise ChannelAuthError(f"[{self.platform}] 登录态失效 (code={code}): {msg}")
                if any(k in low for k in _CHALLENGE_ERR_KEYWORDS):
                    raise ChannelChallengeError(f"[{self.platform}] 触发风控限制 (code={code}): {msg}")
                if allow_not_found and any(k in low for k in _NOT_FOUND_ERR_KEYWORDS):
                    raise ChannelNotFoundError(f"[{self.platform}] 目标不存在 ({path}): {msg}")
                raise ChannelApiError(code, msg, path=path)

            return dict(body)

    # ------------------------------------------------------------------
    # 子类必须实现的统一平台操作原语
    # ------------------------------------------------------------------
    @abstractmethod
    def verify_auth(self) -> ChannelHealthResult:
        """检查当前凭证是否在线有效，返回脱敏健康摘要。"""

    @abstractmethod
    def refresh_auth_headless(self) -> bool:
        """从本地持久化浏览器目录无头提取并续签登录凭证，成功返回 True。"""

    @abstractmethod
    def list_categories(self) -> list[ChannelCategory]:
        """获取当前店铺卡密分类列表。"""

    @abstractmethod
    def list_goods(
        self,
        *,
        keywords: str = "",
        status: Optional[int] = None,
        page: int = 1,
        page_size: int = 20,
        self_only: bool = True,
    ) -> tuple[int, list[ChannelGoods]]:
        """分页查询店内卡密商品（默认仅自营商品 self_only=True，隔离铺货商品）。"""

    @abstractmethod
    def get_goods(self, goods_id: str) -> ChannelGoods:
        """按商品 ID/编号查询实时详情（含状态与可用库存）。"""

    @abstractmethod
    def create_goods(self, spec: ChannelGoodsSpec) -> ChannelGoods:
        """创建自营卡密商品（默认 Fail-Closed 下架，返回读回后的线上详情）。"""

    @abstractmethod
    def update_goods(self, goods_id: str, spec: ChannelGoodsSpec) -> ChannelGoods:
        """更新自营商品信息或改价（严禁误改外部铺货商品）。"""

    @abstractmethod
    def set_goods_status(self, goods_id: str, on_shelf: bool, *, verify: bool = True) -> ChannelStatusResult:
        """设置商品上架(True)/下架(False)；verify=True 时读回确认线上状态一致。"""

    @abstractmethod
    def delete_goods(self, goods_id: str) -> bool:
        """删除自营商品（移入回收站）。"""

    @abstractmethod
    def add_cards(
        self,
        goods_id: str,
        cards: Sequence[str],
        *,
        first: bool = False,
        remove_repeat: bool = True,
        verify: bool = True,
    ) -> ChannelCardBatchResult:
        """批量上传/补充卡密兑换码（默认去重，并校验导入结果）。"""

    @abstractmethod
    def list_cards(
        self,
        goods_id: str,
        *,
        status: Optional[str] = None,
        keywords: str = "",
        page: int = 1,
        page_size: int = 20,
    ) -> ChannelCardStockPage:
        """查询指定商品的卡密库存列表。"""

    @abstractmethod
    def clear_unsold_cards(self, goods_id: str, *, reason: str = "") -> dict[str, Any]:
        """一键作废或清空商品全部未售卡密。"""

    # ------------------------------------------------------------------
    # 双平台高频商户经营能力（钱包/订单/投诉/货源采集/一键对接铺货）
    # ------------------------------------------------------------------
    def get_wallet_and_overview(self) -> ChannelWalletOverview:
        """只读获取账号钱包余额、保证金、今日成交与待处理投诉概览。"""
        raise ChannelValidationError(f"[{self.platform}] 暂未实现钱包与经营概览接口")

    def list_orders(
        self,
        *,
        page: int = 1,
        page_size: int = 20,
        status: Optional[int] = None,
        keywords: str = "",
    ) -> tuple[int, list[ChannelOrderItem]]:
        """只读分页查询平台店铺成交订单列表。"""
        raise ChannelValidationError(f"[{self.platform}] 暂未实现平台订单查询接口")

    def list_complaints(
        self,
        *,
        page: int = 1,
        page_size: int = 20,
        pending_only: bool = False,
        keywords: str = "",
    ) -> tuple[int, list[ChannelComplaintItem]]:
        """只读分页查询平台售后投诉列表（严禁在此执行不可逆退款/判败操作）。"""
        raise ChannelValidationError(f"[{self.platform}] 暂未实现平台投诉查询接口")

    def search_supply_goods(
        self,
        *,
        keywords: str = "",
        dock_code: str = "",
        page: int = 1,
        page_size: int = 20,
        sort: str = "composite",
    ) -> tuple[int, list[ChannelSupplyItem]]:
        """只读搜索平台货源广场可对接商品（支持关键词或供货商对接码/代理码）。"""
        raise ChannelValidationError(f"[{self.platform}] 暂未实现货源广场实时搜品接口")

    def dock_supply_goods(
        self,
        *,
        source_goods_id: str,
        supplier_id: str = "",
        markup_rate: float = 10.0,
        pricing_mode: Optional[str] = None,
        markup_amount: Optional[float] = None,
        target_price: Optional[float] = None,
        category_id: str = "",
        name: str = "",
        description: str = "",
        cost_price: Optional[float] = None,
        retail_price: Optional[float] = None,
        min_retail_price: Optional[float] = None,
        auto_apply_agent: bool = True,
        update_if_linked: bool = False,
    ) -> ChannelDockResult:
        """代理指定货源商品到本店（支持按目标售价 target_price / 加价比例 markup_rate / 固定加价 markup_amount）。"""
        raise ChannelValidationError(f"[{self.platform}] 暂未实现平台内一键对接铺货接口")

    def update_proxy_goods_pricing(
        self,
        goods_id: str,
        *,
        pricing_mode: Optional[str] = None,
        markup_rate: Optional[float] = None,
        markup_amount: Optional[float] = None,
        target_price: Optional[float] = None,
        category_id: Optional[str] = None,
        sort: Optional[int] = None,
        remark: Optional[str] = None,
        fee_payer: Optional[int] = None,
    ) -> ChannelGoods:
        """更新已代理商品的定价（仅允许操作 is_proxy=True 代理品，严禁误改自营品）。"""
        raise ChannelValidationError(f"[{self.platform}] 暂未实现代理商品改价接口")

    # ------------------------------------------------------------------
    # 双平台共享高阶闭环动作（SSOT）
    # ------------------------------------------------------------------
    def set_off_shelf(self, goods_id: str, *, verify: bool = True) -> ChannelStatusResult:
        """急停下架快捷封装。"""
        return self.set_goods_status(goods_id, False, verify=verify)

    def set_on_shelf(self, goods_id: str, *, verify: bool = True) -> ChannelStatusResult:
        """恢复上架快捷封装。"""
        return self.set_goods_status(goods_id, True, verify=verify)

    def emergency_halt(
        self,
        goods_id: str,
        *,
        clear_cards: bool = False,
        reason: str = "",
    ) -> dict[str, Any]:
        """
        上游价格倒挂或断货时的一键幂等急停：
        1. 下架商品并强制读回核实 status == 0（已下架再次调用仍幂等成功）；
        2. 可选清空全部未售兑换码并复查未售库存归零。
        """
        gid = str(goods_id or "").strip()
        if not gid:
            raise ChannelValidationError("goods_id 不能为空")

        status_res = self.set_off_shelf(gid, verify=True)
        if status_res.status != 0:
            raise ChannelApiError("halt_verify_failed", f"商品 {gid} 急停下架后状态仍为 {status_res.status}")

        cleared_info: Optional[dict[str, Any]] = None
        if clear_cards:
            cleared_info = self.clear_unsold_cards(gid, reason=reason or "emergency_halt")

        latest = self.get_goods(gid)
        if latest.status != 0:
            raise ChannelApiError("halt_verify_failed", f"商品 {gid} 复查状态仍为 {latest.status}")

        return {
            "ok": True,
            "platform": self.platform,
            "goods_id": gid,
            "status": latest.status,
            "cleared_cards": bool(clear_cards),
            "clear_detail": cleared_info,
            "stock_count": latest.stock_count,
            "reason": str(reason or "").strip(),
        }

    def ensure_min_stock(
        self,
        goods_id: str,
        *,
        min_stock: int,
        refill_count: int,
        prefix: str = "",
        code_generator: Optional[Callable[[int], list[str]]] = None,
    ) -> dict[str, Any]:
        """
        低库存自动补兑换码：
        先检查当前可用未售库存，仅当 stock < min_stock 时按 refill_count 生成高熵兑换码并入库。
        """
        gid = str(goods_id or "").strip()
        if not gid:
            raise ChannelValidationError("goods_id 不能为空")
        min_val = int(min_stock)
        refill_val = int(refill_count)
        if min_val < 1:
            raise ChannelValidationError("min_stock 必须 >= 1")
        if refill_val < 1 or refill_val > MAX_BATCH_CARDS:
            raise ChannelValidationError(f"refill_count 必须在 1～{MAX_BATCH_CARDS} 之间")

        goods = self.get_goods(gid)
        before_stock = goods.stock_count
        if before_stock is None:
            page_info = self.list_cards(gid, status="unsold", page=1, page_size=1)
            before_stock = page_info.unsold_count if page_info.unsold_count is not None else page_info.total

        if before_stock >= min_val:
            return {
                "ok": True,
                "platform": self.platform,
                "goods_id": gid,
                "refilled": False,
                "before_stock": before_stock,
                "after_stock": before_stock,
                "added_codes": [],
                "batch_result": None,
            }

        if code_generator is not None:
            raw_codes = list(code_generator(refill_val))
        else:
            raw_codes = generate_redeem_codes(refill_val, prefix=prefix)
        clean_codes = sanitize_card_lines(raw_codes)

        batch_res = self.add_cards(gid, clean_codes, first=False, remove_repeat=True, verify=True)
        after_stock = batch_res.available_stock
        if after_stock is None:
            latest = self.get_goods(gid)
            after_stock = latest.stock_count

        return {
            "ok": True,
            "platform": self.platform,
            "goods_id": gid,
            "refilled": True,
            "before_stock": before_stock,
            "after_stock": after_stock,
            "added_codes": clean_codes,
            "batch_result": batch_res,
        }
