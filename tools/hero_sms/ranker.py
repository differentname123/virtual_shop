"""每小时自动维护的优选国家排名模块（大样本第一名置顶 + 其余沿用成功率分组与组内低价优先）。

单一职责：每小时从 Hero-SMS 拉取最近 12 小时「<50 成功」与「>=50 成功」两档国家数据
及实时报价库存，按以下规则生成购号顺序表：
1. 过滤掉当前无库存或最低价高于价格上限（如 $0.30）的国家；
2. 其余国家按近 12 小时送达率以 10% 为档分组（90%+、80%~90%、70%~80%……），同组内低价优先、同价高送达率优先；
3. 将「大样本池（>=50）中符合预算上限与库存条件的送达率第一名」（同率低价优先）固定置顶到第 1 位，保证首号尽量一次成功；第 2 位起保持原顺序不变。
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

from .client import CountryInfo, HeroSmsClient, HeroSmsError
from .config import PlanConfig, RouteConfig

logger = logging.getLogger("hero_sms.ranker")

RANK_INTERVAL_HOURS = 12
FETCH_BUCKET_SIZE = 25


@dataclass(frozen=True)
class RankedRouteEntry:
    """单条排名结果（同时供购号排序和站长查看明细使用）。"""

    rank: int
    tier_label: str  # 如 "90%+"、"80%~90%"、"70%~80%"
    bucket: str  # "<50" | ">=50"
    route: RouteConfig
    success_rate: float
    min_price: float | None = None
    stock: int = 0


def _extract_rows(payload: Any, service: str) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    container = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    rows = container.get(service)
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict) and "country" in r]


def _extract_offer_map(payload: Any, service: str) -> dict[int, dict[str, Any]]:
    if not isinstance(payload, dict):
        return {}
    container = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    by_country = container.get(service)
    if not isinstance(by_country, dict):
        return {}
    result: dict[int, dict[str, Any]] = {}
    for cid_str, info in by_country.items():
        if isinstance(info, dict):
            try:
                result[int(cid_str)] = info
            except ValueError:
                continue
    return result


def _parse_offer_price_and_stock(info: dict[str, Any]) -> tuple[float | None, int]:
    """从 REST v1 offers 单国对象中解析 (真实最低有货价USD, 总库存)。

    Hero-SMS 实证契约：prices.min 仅是目录理论起步价，可能对应 0 库存（counts.defaultPrice=0）；
    实际可购买的最低价必须优先取 map 中 count>0 的最小报价，map 缺失时再回退 prices 字段。
    """
    prices = info.get("prices") if isinstance(info.get("prices"), dict) else {}
    counts = info.get("counts") if isinstance(info.get("counts"), dict) else {}
    price_map = info.get("map") if isinstance(info.get("map"), dict) else {}

    valid_prices: list[float] = []
    if price_map:
        for p_str, cnt in price_map.items():
            try:
                if int(cnt) > 0:
                    valid_prices.append(float(p_str))
            except (ValueError, TypeError):
                continue

    stock = 0
    if price_map and not valid_prices:
        # 已返回价格阶梯但所有档位均无库存时，直接按无货跳过
        stock = 0
    elif counts.get("total") is not None:
        stock = int(counts["total"])
    elif price_map:
        stock = max(int(v) for v in price_map.values() if isinstance(v, (int, float)) and v > 0)

    min_price: float | None = min(valid_prices) if valid_prices else None
    if min_price is None:
        for key in ("min", "default", "retail"):
            if prices.get(key) is not None:
                min_price = float(prices[key])
                break

    return min_price, stock


def _tier_index_and_label(rate: float) -> tuple[int, str]:
    idx = min(9, int(max(0.0, rate) // 10))
    label = "90%+" if idx == 9 else f"{idx * 10}%~{(idx + 1) * 10}%"
    return idx, label


def _format_country_name(cid: int, country_map: dict[int, CountryInfo], fallback_route: RouteConfig | None) -> str:
    if fallback_route is not None and fallback_route.country_name:
        return fallback_route.country_name
    info = country_map.get(cid)
    if info is not None:
        parts = [p for p in (info.chn, info.eng) if p]
        if parts:
            return " ".join(parts)
    return f"国家 #{cid}"


def build_ranked_entries(
    client: HeroSmsClient,
    plan: PlanConfig,
    *,
    country_map: dict[int, CountryInfo] | None = None,
) -> list[RankedRouteEntry]:
    """拉取近 12 小时 <50 与 >=50 两档送达率及实时报价，按「10%成功率分组 → 组内最低价优先」排序。"""
    cmap = country_map if country_map is not None else {c.country_id: c for c in client.get_countries()}

    low_payload = client.get_deliverability(
        plan.service,
        interval=RANK_INTERVAL_HOURS,
        success_count="low",
        size=FETCH_BUCKET_SIZE,
        with_operators=False,
    )
    main_payload = client.get_deliverability(
        plan.service,
        interval=RANK_INTERVAL_HOURS,
        success_count="medium",
        size=FETCH_BUCKET_SIZE,
        with_operators=False,
    )

    # 合并 >=50 与 <50 两个池子的所有候选国家（先写 >=50，保证同国同率时保留大样本标记）
    merged: dict[int, tuple[float, str]] = {}
    for bucket_label, payload in ((">=50", main_payload), ("<50", low_payload)):
        for row in _extract_rows(payload, plan.service):
            cid = int(row["country"])
            rate = float(row.get("successRate") or 0.0)
            prev = merged.get(cid)
            if prev is None or rate > prev[0]:
                merged[cid] = (rate, bucket_label)

    if not merged:
        return []

    offer_map: dict[int, dict[str, Any]] = {}
    try:
        offers_payload = client.get_offers(plan.service, countries=list(merged.keys()))
        offer_map = _extract_offer_map(offers_payload, plan.service)
    except HeroSmsError as exc:
        logger.warning("拉取实时报价失败，将仅按成功率分组排序（购买时仍受 max_price 保护）: %s", exc.message)

    sortable: list[tuple[tuple[int, float, float], RankedRouteEntry]] = []

    for cid, (rate, bucket_label) in merged.items():
        preset = plan.find_route(cid)
        ceiling = preset.max_price if preset else plan.max_price

        min_price: float | None = None
        stock = 0
        if cid in offer_map:
            min_price, stock = _parse_offer_price_and_stock(offer_map[cid])
            # 明确无库存或最低价已超过套餐封顶价的国家直接跳过，不浪费购买尝试
            if stock <= 0:
                continue
            if min_price is not None and min_price > ceiling:
                continue

        tier_idx, tier_label = _tier_index_and_label(rate)
        route = RouteConfig(
            country_id=cid,
            country_name=_format_country_name(cid, cmap, preset),
            dial_code=preset.dial_code if preset else "",
            max_price=ceiling,
            operator=preset.operator if preset else "",
            fixed_price=preset.fixed_price if preset else False,
        )
        entry = RankedRouteEntry(
            rank=0,
            tier_label=tier_label,
            bucket=bucket_label,
            route=route,
            success_rate=rate,
            min_price=min_price,
            stock=stock,
        )
        # 主排序：高成功率分组优先；组内：价格从低到高优先；同价：成功率高优先
        sort_key = (-tier_idx, min_price if min_price is not None else float("inf"), -rate)
        sortable.append((sort_key, entry))

    sortable.sort(key=lambda pair: pair[0])
    ordered = [entry for _, entry in sortable]

    # 首号稳妥优先：将大样本池(>=50)中预算上限内送达率第一名置顶，其余严格保持原排序不变
    main_candidates = [entry for entry in ordered if entry.bucket == ">=50"]
    if main_candidates:
        top_main = min(
            main_candidates,
            key=lambda e: (-e.success_rate, e.min_price if e.min_price is not None else float("inf")),
        )
        ordered = [top_main] + [e for e in ordered if e.route.country_id != top_main.route.country_id]

    return [
        RankedRouteEntry(
            rank=idx,
            tier_label=entry.tier_label,
            bucket=entry.bucket,
            route=entry.route,
            success_rate=entry.success_rate,
            min_price=entry.min_price,
            stock=entry.stock,
        )
        for idx, entry in enumerate(ordered, start=1)
    ]


class HourlyRouteRanker:
    """后台每小时自动刷新各服务优选国家列表（支持优雅启停与故障兜底）。"""

    def __init__(
        self,
        *,
        client: HeroSmsClient,
        plans: dict[str, PlanConfig],
        refresh_interval_sec: int = 3600,
    ) -> None:
        self._client = client
        self._plans = dict(plans)
        self._refresh_interval_sec = max(60, int(refresh_interval_sec))
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._country_map: dict[int, CountryInfo] = {}
        self._snapshots: dict[str, list[RouteConfig]] = {}
        self._last_updated_at: int = 0
        self._last_error: str = ""

    def refresh_once(self) -> bool:
        """立即刷新一次全部开启 auto_rank 的服务；全部成功返回 True。"""
        if not self._client.api_key:
            with self._lock:
                self._last_error = "未配置 API Key，使用静态兜底线路"
            return False

        all_ok = True
        try:
            if not self._country_map:
                countries = self._client.get_countries()
                with self._lock:
                    self._country_map = {c.country_id: c for c in countries}
        except HeroSmsError as exc:
            logger.warning("[告警] 拉取国家列表失败: %s", exc.message)

        with self._lock:
            cmap = dict(self._country_map)

        for pid, plan in self._plans.items():
            if not plan.auto_rank:
                continue
            try:
                entries = build_ranked_entries(self._client, plan, country_map=cmap)
                if entries:
                    routes = [e.route for e in entries]
                    with self._lock:
                        self._snapshots[pid] = routes
                        self._last_updated_at = int(time.time())
                        self._last_error = ""
                    preview = " → ".join(
                        f"{e.route.country_name}(${e.min_price:.3f})"
                        if e.min_price is not None
                        else e.route.country_name
                        for e in entries[:3]
                    )
                    logger.info("[榜单] 已更新 [%s] 共 %d 国: %s", pid, len(entries), preview)
                else:
                    all_ok = False
                    logger.warning("[告警] [%s] 暂无符合上限的可用国家，沿用现有线路", pid)
            except HeroSmsError as exc:
                all_ok = False
                with self._lock:
                    self._last_error = f"{exc.code}: {exc.message}"
                logger.warning("[告警] 刷新 [%s] 榜单失败，沿用上一版: %s", pid, exc.code)

        return all_ok

    def _run_loop(self) -> None:
        # 刷新失败时缩短至 5 分钟重试，避免短暂抖动后整整空等 1 小时才恢复实时榜
        retry_on_fail_sec = min(300, self._refresh_interval_sec)
        while not self._stop_event.is_set():
            ok = self.refresh_once()
            wait_sec = self._refresh_interval_sec if ok else retry_on_fail_sec
            if self._stop_event.wait(wait_sec):
                break

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="hero-sms-hourly-ranker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
            self._thread = None

    def get_routes(self, plan: PlanConfig) -> list[RouteConfig]:
        """获取当前生效的购号国家顺序（优先实时榜，未就绪时自动回退静态兜底）。"""
        if plan.auto_rank:
            with self._lock:
                live = self._snapshots.get(plan.plan_id)
                if live:
                    return list(live)
        return list(plan.routes)

    def get_country_name(self, country_id: int) -> str:
        with self._lock:
            info = self._country_map.get(country_id)
        if info is not None:
            parts = [p for p in (info.chn, info.eng) if p]
            if parts:
                return " ".join(parts)
        return ""

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "last_updated_at": self._last_updated_at,
                "last_error": self._last_error,
                "tracked_plans": {pid: len(routes) for pid, routes in self._snapshots.items()},
            }
