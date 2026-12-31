"""配置与服务线路定义模块。

单一职责：加载运行配置、对外服务、价格上限与静态兜底线路（config.local.json + 环境变量）。
不依赖网络、数据库或 Web 框架。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TOOL_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOL_DIR.parent.parent
DEFAULT_CONFIG_PATH = TOOL_DIR / "config.local.json"
DEFAULT_DB_PATH = REPO_ROOT / "logs" / "hero_sms.db"


@dataclass(frozen=True)
class RouteConfig:
    """单条接码线路（具体国家 + 价格上限 + 可选运营商）。"""

    country_id: int
    country_name: str
    dial_code: str
    max_price: float
    operator: str = ""
    fixed_price: bool = False


@dataclass(frozen=True)
class PlanConfig:
    """单个对外售卖的接码服务套餐。

    - max_price: 全服务统一的最高进货价（USD，Fail-Closed 防爆价）；
    - auto_rank: 开启后服务启动并每小时自动拉取近 12 小时送达率排行（<50 第一名 + >=50 依次顺延）；
    - routes:    离线或动态榜尚未就绪时的兜底国家列表，也可用于给特定国家单独覆盖上限或运营商。
    """

    plan_id: str
    name: str
    service: str
    max_price: float
    routes: tuple[RouteConfig, ...]
    auto_rank: bool = True
    # 每张卡密允许免费换号的默认上限；去掉会导致恶意用户无限刷取/取消号码触发上游风控或账号限流
    default_max_swaps: int = 5
    # 卡密自首次领号起的有效期（默认 3600 秒 = 1 小时）；去掉会导致单张卡密被无限期反复试号或转手滥用
    default_ttl_sec: int = 3600

    def find_route(self, country_id: int) -> RouteConfig | None:
        for route in self.routes:
            if route.country_id == country_id:
                return route
        return None


@dataclass(frozen=True)
class AppConfig:
    """模块顶层运行配置。"""

    api_key: str = ""
    base_url: str = "https://hero-sms.com"
    # 可选官方备用域名列表；None 表示当 base_url 为官方域名时自动启用 hero-sms.com <-> hero-sms.io 互备
    fallback_base_urls: tuple[str, ...] | None = None
    proxy: str = ""
    timeout_sec: float = 15.0
    db_path: str = str(DEFAULT_DB_PATH)
    host: str = "127.0.0.1"
    port: int = 8090
    key_prefix: str = "HS"
    site_title: str = "短信验证码自助接码平台"
    support_qq: str = "2290583208"
    # 云端独立卡密查询与作废页私密路径（Fail-Closed：未配置或过短则完全不注册路由返回 404）
    admin_path: str = ""
    # 每小时自动刷新一次实时国家优选排名（单位：秒）
    rank_refresh_sec: int = 3600
    plans: dict[str, PlanConfig] = field(default_factory=dict)


# 默认单品服务：Google 一次性短信验证码（统一 $0.30 封顶，开启每小时自动分组择优，内置兜底）
DEFAULT_PLANS: dict[str, PlanConfig] = {
    "google": PlanConfig(
        plan_id="google",
        name="Google 一次性短信验证码",
        service="go",
        max_price=0.30,
        auto_rank=True,
        default_max_swaps=5,
        default_ttl_sec=3600,
        routes=(
            RouteConfig(country_id=15, country_name="波兰 Poland", dial_code="+48", max_price=0.30),
            RouteConfig(country_id=117, country_name="葡萄牙 Portugal", dial_code="+351", max_price=0.30),
            RouteConfig(country_id=39, country_name="阿根廷 Argentina", dial_code="+54", max_price=0.30),
        ),
    ),
}


def _parse_route(plan_id: str, raw: dict[str, Any], default_max_price: float) -> RouteConfig:
    if not isinstance(raw, dict):
        raise ValueError(f"套餐 {plan_id!r} 的线路配置必须为 JSON 对象")
    max_price = float(raw.get("max_price", default_max_price))
    if max_price <= 0:
        raise ValueError(f"套餐 {plan_id!r} 的线路 max_price 必须大于 0（Fail-Closed 防爆价）")
    dial_code = str(raw.get("dial_code") or "").strip()
    if dial_code and not dial_code.startswith("+"):
        dial_code = f"+{dial_code}"
    return RouteConfig(
        country_id=int(raw["country_id"]),
        country_name=str(raw.get("country_name") or f"国家 #{raw['country_id']}").strip(),
        dial_code=dial_code,
        max_price=max_price,
        operator=str(raw.get("operator") or "").strip(),
        fixed_price=bool(raw.get("fixed_price", False)),
    )


def _parse_plan(plan_id: str, raw: dict[str, Any]) -> PlanConfig:
    if not isinstance(raw, dict):
        raise ValueError(f"套餐 {plan_id!r} 配置格式无效，必须为 JSON 对象")
    raw_routes = raw.get("routes")
    if not isinstance(raw_routes, list) or not raw_routes:
        raise ValueError(f"套餐 {plan_id!r} 必须包含至少一条非空 routes 兜底线路")

    if "max_price" in raw:
        plan_max_price = float(raw["max_price"])
    else:
        plan_max_price = max(float(r.get("max_price", 0)) for r in raw_routes if isinstance(r, dict))
    if plan_max_price <= 0:
        raise ValueError(f"套餐 {plan_id!r} 的 max_price 必须大于 0（Fail-Closed 防爆价）")

    routes = tuple(_parse_route(plan_id, item, plan_max_price) for item in raw_routes)
    return PlanConfig(
        plan_id=plan_id,
        name=str(raw.get("name") or plan_id).strip(),
        service=str(raw.get("service") or "go").strip(),
        max_price=plan_max_price,
        routes=routes,
        auto_rank=bool(raw.get("auto_rank", True)),
        default_max_swaps=max(0, int(raw.get("default_max_swaps", 5))),
        default_ttl_sec=max(0, int(raw.get("default_ttl_sec", 3600))),
    )


def _resolve_db_path(raw_path: str) -> str:
    p = Path(raw_path)
    if p.is_absolute():
        return str(p)
    return str((REPO_ROOT / p).resolve())


def load_config(config_path: str | Path | None = None) -> AppConfig:
    """加载配置：环境变量优先级高于本地配置文件，未配置的套餐保留内置默认值。"""
    target = Path(config_path) if config_path is not None else DEFAULT_CONFIG_PATH
    data: dict[str, Any] = {}
    if target.exists():
        data = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"配置文件根节点必须为 JSON 对象: {target}")

    plans = dict(DEFAULT_PLANS)
    raw_plans = data.get("plans")
    if isinstance(raw_plans, dict):
        for pid, pcfg in raw_plans.items():
            clean_id = str(pid).strip()
            plans[clean_id] = _parse_plan(clean_id, pcfg)

    api_key = (
        os.environ.get("HERO_SMS_API_KEY")
        or str(data.get("api_key") or "")
    ).strip()
    base_url = (
        os.environ.get("HERO_SMS_BASE_URL")
        or str(data.get("base_url") or "https://hero-sms.com")
    ).strip().rstrip("/")
    fallback_base_urls: tuple[str, ...] | None = None
    raw_fb_env = os.environ.get("HERO_SMS_FALLBACK_BASE_URLS")
    if raw_fb_env is not None:
        fallback_base_urls = tuple(
            u.strip().rstrip("/") for u in raw_fb_env.split(",") if u.strip()
        )
    elif "fallback_base_urls" in data and data.get("fallback_base_urls") is not None:
        raw_fb = data.get("fallback_base_urls")
        if isinstance(raw_fb, str):
            fallback_base_urls = tuple(u.strip().rstrip("/") for u in raw_fb.split(",") if u.strip())
        elif isinstance(raw_fb, list):
            fallback_base_urls = tuple(str(u or "").strip().rstrip("/") for u in raw_fb if str(u or "").strip())
    proxy = (
        os.environ.get("HERO_SMS_PROXY")
        or str(data.get("proxy") or "")
    ).strip()
    db_raw = (
        os.environ.get("HERO_SMS_DB_PATH")
        or str(data.get("db_path") or DEFAULT_DB_PATH)
    ).strip()
    support_qq = (
        os.environ["HERO_SMS_SUPPORT_QQ"]
        if "HERO_SMS_SUPPORT_QQ" in os.environ
        else str(data.get("support_qq", "2290583208") or "")
    ).strip()
    admin_path = (
        os.environ.get("HERO_SMS_ADMIN_PATH")
        or str(data.get("admin_path") or "")
    ).strip().strip("/")

    return AppConfig(
        api_key=api_key,
        base_url=base_url,
        fallback_base_urls=fallback_base_urls,
        proxy=proxy,
        timeout_sec=float(data.get("timeout_sec") or 15.0),
        db_path=_resolve_db_path(db_raw),
        host=str(data.get("host") or "127.0.0.1").strip(),
        port=int(data.get("port") or 8090),
        key_prefix=str(data.get("key_prefix") or "HS").strip().upper() or "HS",
        site_title=str(data.get("site_title") or "短信验证码自助接码平台").strip(),
        support_qq=support_qq,
        admin_path=admin_path,
        rank_refresh_sec=max(60, int(data.get("rank_refresh_sec") or 3600)),
        plans=plans,
    )
