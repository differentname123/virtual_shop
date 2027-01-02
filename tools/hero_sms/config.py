"""配置与多商品服务套餐定义模块（统一多上游版）。

单一职责：加载运行配置、对外商品套餐（前缀、目标平台、采购封顶价、默认允许来源、换号上限）
与上游中心配置路径。不依赖网络、数据库或 Web 框架。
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
DEFAULT_HUB_CONFIG_PATH = REPO_ROOT / "tools" / "sms_hub" / "config.local.json"
DEFAULT_DB_PATH = REPO_ROOT / "logs" / "hero_sms.db"
DEFAULT_RADAR_LOG_PATH = REPO_ROOT / "logs" / "market_radar.jsonl"

# 当前一次性动态池全部 7 家上游（全部支持收不到码自动退余额，按此顺序在后台展示）
DISPOSABLE_PROVIDER_IDS: tuple[str, ...] = (
    "hero_sms",
    "5sim",
    "smspool",
    "textverified",
    "nonvoip",
    "grizzlysms",
    "redline",
)

PROVIDER_DISPLAY_NAMES: dict[str, str] = {
    "hero_sms": "Hero-SMS",
    "5sim": "5SIM",
    "smspool": "SMSPool",
    "textverified": "TextVerified (美卡)",
    "nonvoip": "NonVoIP (美卡)",
    "grizzlysms": "GrizzlySMS (灰熊)",
    "redline": "Redline (红线)",
}

# 旧版两字母服务码到标准业务名的映射（向后兼容旧配置）
_LEGACY_SERVICE_TO_APP: dict[str, str] = {
    "go": "google",
    "gf": "google_voice",
    "dr": "openai",
    "acz": "claude",
    "wx": "apple",
    "mm": "microsoft",
    "lf": "tiktok",
    "ig": "instagram",
    "fb": "facebook",
    "ts": "paypal",
    "dh": "ebay",
    "ds": "discord",
    "wa": "whatsapp",
}


@dataclass(frozen=True)
class RouteConfig:
    """单条静态兜底线路（兼容旧单源配置与单测）。"""

    country_id: int
    country_name: str
    dial_code: str
    max_price: float
    operator: str = ""
    fixed_price: bool = False


@dataclass(frozen=True)
class PlanConfig:
    """单个对外售卖的一次性接码商品套餐。

    前台卖价与营销口径完全留在发卡商品页，后台只管客观采购边界：
    - canonical_app:     目标平台（google / openai / claude / cursor 等）；
    - key_prefix:        本商品专属卡密前缀（如 GG / OA / OAU / CL / CS）；
    - max_price_cny:     单号最高进货封顶价（人民币，Fail-Closed 防爆价）；
    - allowed_providers: 默认允许采购的上游来源白名单（可在管理页实时勾选覆盖）；
    - country_filter:    可选地区限定（空=全球优选，'US'=仅美国）；
    - default_max_swaps: 每张卡密免费换号次数上限（默认 5 次）；
    - default_ttl_sec:   首次领号起有效期（默认 3600 秒 = 1 小时）。
    """

    plan_id: str
    name: str
    service: str
    max_price: float
    routes: tuple[RouteConfig, ...] = ()
    canonical_app: str = "google"
    key_prefix: str = "GG"
    max_price_cny: float = 2.20
    allowed_providers: tuple[str, ...] = DISPOSABLE_PROVIDER_IDS
    country_filter: str = ""
    anti_mistake_tip: str = ""
    auto_rank: bool = True
    # 每张卡密允许免费换号的默认上限（与线上成熟标准对齐为 5 次）；去掉会导致恶意刷号触发上游风控
    default_max_swaps: int = 5
    # 卡密自首次领号起的有效期（默认 3600 秒 = 1 小时）；去掉会导致单卡被无限期反复试号滥用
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
    fallback_base_urls: tuple[str, ...] | None = None
    proxy: str = ""
    timeout_sec: float = 15.0
    db_path: str = str(DEFAULT_DB_PATH)
    hub_config_path: str = str(DEFAULT_HUB_CONFIG_PATH)
    radar_log_path: str = str(DEFAULT_RADAR_LOG_PATH)
    host: str = "127.0.0.1"
    port: int = 8090
    key_prefix: str = "GG"
    site_title: str = "短信验证码自助接码平台"
    support_qq: str = "2290583208"
    # 私密管理页路径（Fail-Closed：未配置或不足 12 位则不注册路由返回 404）
    admin_path: str = ""
    # 定时行情雷达刷新间隔（秒，默认 1800 秒 = 30 分钟，持续写入核心观测日志）
    rank_refresh_sec: int = 1800
    usd_to_cny: float = 6.70
    plans: dict[str, PlanConfig] = field(default_factory=dict)


_GOOGLE_FALLBACK_ROUTES: tuple[RouteConfig, ...] = (
    RouteConfig(country_id=15, country_name="波兰 Poland", dial_code="+48", max_price=0.30),
    RouteConfig(country_id=117, country_name="葡萄牙 Portugal", dial_code="+351", max_price=0.30),
    RouteConfig(country_id=39, country_name="阿根廷 Argentina", dial_code="+54", max_price=0.30),
)

# 默认多商品矩阵（全新规范前缀，全部基于同一套一次性动态收码引擎）
DEFAULT_PLANS: dict[str, PlanConfig] = {
    "google": PlanConfig(
        plan_id="google",
        name="Google 全能稳收验证码",
        service="go",
        canonical_app="google",
        key_prefix="GG",
        max_price=0.33,
        max_price_cny=2.20,
        allowed_providers=DISPOSABLE_PROVIDER_IDS,
        anti_mistake_tip="请先在验证页选对国家再粘贴纯手机号，不要重复填区号。",
        routes=_GOOGLE_FALLBACK_ROUTES,
    ),
    "google_lite": PlanConfig(
        plan_id="google_lite",
        name="Google 性价比版验证码",
        service="go",
        canonical_app="google",
        key_prefix="GGL",
        max_price=0.13,
        max_price_cny=0.85,
        allowed_providers=DISPOSABLE_PROVIDER_IDS,
        anti_mistake_tip="请先在验证页选对国家再粘贴纯手机号，不要重复填区号。",
        routes=_GOOGLE_FALLBACK_ROUTES,
    ),
    "openai": PlanConfig(
        plan_id="openai",
        name="OpenAI / Codex 全能稳收验证码",
        service="dr",
        canonical_app="openai",
        key_prefix="OA",
        max_price=0.30,
        max_price_cny=2.00,
        allowed_providers=DISPOSABLE_PROVIDER_IDS,
        anti_mistake_tip="若点击「用 Google / Apple 继续登录」弹出的验证请用对应平台接码；若默认跳 WhatsApp 请手动切回短信发送。",
    ),
    "openai_us": PlanConfig(
        plan_id="openai_us",
        name="OpenAI / Codex 美区高权验证码",
        service="dr",
        canonical_app="openai",
        key_prefix="OAU",
        max_price=0.33,
        max_price_cny=2.20,
        allowed_providers=("smspool", "textverified", "nonvoip", "grizzlysms", "redline"),
        country_filter="US",
        anti_mistake_tip="美区原生 +1 号码；若默认跳 WhatsApp 请手动切回短信发送，不要重复填 +1 区号。",
    ),
    "claude": PlanConfig(
        plan_id="claude",
        name="Claude 稳收验证码",
        service="acz",
        canonical_app="claude",
        key_prefix="CL",
        max_price=0.38,
        max_price_cny=2.50,
        allowed_providers=("hero_sms", "smspool", "textverified", "nonvoip", "grizzlysms", "redline"),
        anti_mistake_tip="若通过 Google 账号继续登录弹出的手机验证需使用 Google 接码；纯手机号验证请使用本卡。",
    ),
    "cursor": PlanConfig(
        plan_id="cursor",
        name="Cursor 稳收验证码",
        service="crsr",
        canonical_app="cursor",
        key_prefix="CS",
        max_price=0.33,
        max_price_cny=2.20,
        allowed_providers=("smspool", "nonvoip", "textverified", "grizzlysms", "redline"),
        anti_mistake_tip="验证页选对归属国家后只粘贴纯手机号，不要重复填区号。",
    ),
    "apple": PlanConfig(
        plan_id="apple",
        name="Apple / iCloud 验证码",
        service="wx",
        canonical_app="apple",
        key_prefix="AP",
        max_price=0.23,
        max_price_cny=1.50,
        allowed_providers=DISPOSABLE_PROVIDER_IDS,
    ),
    "microsoft": PlanConfig(
        plan_id="microsoft",
        name="Microsoft / Outlook 验证码",
        service="mm",
        canonical_app="microsoft",
        key_prefix="MS",
        max_price=0.15,
        max_price_cny=1.00,
        allowed_providers=DISPOSABLE_PROVIDER_IDS,
    ),
    "tiktok": PlanConfig(
        plan_id="tiktok",
        name="TikTok 验证码",
        service="lf",
        canonical_app="tiktok",
        key_prefix="TK",
        max_price=0.18,
        max_price_cny=1.20,
        allowed_providers=DISPOSABLE_PROVIDER_IDS,
    ),
    "instagram": PlanConfig(
        plan_id="instagram",
        name="Instagram / Threads 验证码",
        service="ig",
        canonical_app="instagram",
        key_prefix="IG",
        max_price=0.23,
        max_price_cny=1.50,
        allowed_providers=DISPOSABLE_PROVIDER_IDS,
    ),
    "paypal": PlanConfig(
        plan_id="paypal",
        name="PayPal 验证码",
        service="ts",
        canonical_app="paypal",
        key_prefix="PP",
        max_price=0.52,
        max_price_cny=3.50,
        allowed_providers=("5sim", "hero_sms", "textverified", "grizzlysms", "redline"),
        anti_mistake_tip="请确保 PayPal 账号注册地区与收到的号码国家一致，否则目标平台可能拒绝发送短信。",
    ),
    "ebay": PlanConfig(
        plan_id="ebay",
        name="eBay 验证码",
        service="dh",
        canonical_app="ebay",
        key_prefix="EB",
        max_price=0.27,
        max_price_cny=1.80,
        allowed_providers=DISPOSABLE_PROVIDER_IDS,
    ),
    "google_voice": PlanConfig(
        plan_id="google_voice",
        name="Google Voice 美区专用验证码",
        service="gf",
        canonical_app="google_voice",
        key_prefix="GV",
        max_price=0.33,
        max_price_cny=2.20,
        allowed_providers=("smspool", "nonvoip", "hero_sms", "5sim", "grizzlysms"),
        country_filter="US",
        anti_mistake_tip="仅限美国 +1 号码用于 Google Voice 验证，请配合干净美区节点使用。",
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


def _parse_plan(plan_id: str, raw: dict[str, Any], *, usd_to_cny: float) -> PlanConfig:
    if not isinstance(raw, dict):
        raise ValueError(f"套餐 {plan_id!r} 配置格式无效，必须为 JSON 对象")

    base_default = DEFAULT_PLANS.get(plan_id)
    raw_routes = raw.get("routes")
    if "routes" in raw:
        if not isinstance(raw_routes, list) or not raw_routes:
            raise ValueError(f"套餐 {plan_id!r} 必须包含至少一条非空 routes 兜底线路")
    elif base_default is not None:
        raw_routes = None
    else:
        raw_routes = []

    if "max_price_cny" in raw:
        max_price_cny = float(raw["max_price_cny"])
        if max_price_cny <= 0:
            raise ValueError(f"套餐 {plan_id!r} 的 max_price_cny 必须大于 0（Fail-Closed 防爆价）")
        plan_max_price = float(raw.get("max_price") or round(max_price_cny / usd_to_cny, 4))
    elif "max_price" in raw:
        plan_max_price = float(raw["max_price"])
        if plan_max_price <= 0:
            raise ValueError(f"套餐 {plan_id!r} 的 max_price 必须大于 0（Fail-Closed 防爆价）")
        max_price_cny = round(plan_max_price * usd_to_cny, 2)
    elif raw_routes:
        plan_max_price = max(float(r.get("max_price", 0)) for r in raw_routes if isinstance(r, dict))
        if plan_max_price <= 0:
            raise ValueError(f"套餐 {plan_id!r} 的 max_price 必须大于 0（Fail-Closed 防爆价）")
        max_price_cny = round(plan_max_price * usd_to_cny, 2)
    elif base_default is not None:
        plan_max_price = base_default.max_price
        max_price_cny = base_default.max_price_cny
    else:
        raise ValueError(f"套餐 {plan_id!r} 必须设置 max_price_cny 或 max_price（Fail-Closed 防爆价）")

    if raw_routes is None and base_default is not None:
        routes = base_default.routes
    else:
        routes = tuple(_parse_route(plan_id, item, plan_max_price) for item in (raw_routes or []))

    service = str(raw.get("service") or (base_default.service if base_default else "go")).strip()
    canonical_app = str(
        raw.get("canonical_app")
        or (base_default.canonical_app if base_default else _LEGACY_SERVICE_TO_APP.get(service, plan_id))
    ).strip().lower()
    key_prefix = str(
        raw.get("key_prefix")
        or (base_default.key_prefix if base_default else plan_id[:3].upper())
    ).strip().upper()

    raw_allowed = raw.get("allowed_providers")
    if isinstance(raw_allowed, list):
        allowed_providers = tuple(
            str(p).strip().lower()
            for p in raw_allowed
            if str(p).strip().lower() in DISPOSABLE_PROVIDER_IDS
        )
    elif base_default is not None:
        allowed_providers = base_default.allowed_providers
    else:
        allowed_providers = DISPOSABLE_PROVIDER_IDS

    return PlanConfig(
        plan_id=plan_id,
        name=str(raw.get("name") or (base_default.name if base_default else plan_id)).strip(),
        service=service,
        max_price=plan_max_price,
        routes=routes,
        canonical_app=canonical_app,
        key_prefix=key_prefix,
        max_price_cny=max_price_cny,
        allowed_providers=allowed_providers,
        country_filter=str(raw.get("country_filter", base_default.country_filter if base_default else "") or "").strip(),
        anti_mistake_tip=str(raw.get("anti_mistake_tip", base_default.anti_mistake_tip if base_default else "") or "").strip(),
        auto_rank=bool(raw.get("auto_rank", True)),
        default_max_swaps=max(0, int(raw.get("default_max_swaps", base_default.default_max_swaps if base_default else 5))),
        default_ttl_sec=max(0, int(raw.get("default_ttl_sec", base_default.default_ttl_sec if base_default else 3600))),
    )


def _resolve_repo_path(raw_path: str) -> str:
    p = Path(raw_path)
    if p.is_absolute():
        return str(p)
    return str((REPO_ROOT / p).resolve())


def load_config(config_path: str | Path | None = None) -> AppConfig:
    """加载配置：环境变量优先级高于本地配置文件，未覆盖的套餐保留内置默认值。"""
    target = Path(config_path) if config_path is not None else DEFAULT_CONFIG_PATH
    data: dict[str, Any] = {}
    if target.exists():
        data = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"配置文件根节点必须为 JSON 对象: {target}")

    usd_to_cny = float(data.get("usd_to_cny") or 6.70)
    plans = dict(DEFAULT_PLANS)
    raw_plans = data.get("plans")
    if isinstance(raw_plans, dict):
        for pid, pcfg in raw_plans.items():
            clean_id = str(pid).strip()
            plans[clean_id] = _parse_plan(clean_id, pcfg, usd_to_cny=usd_to_cny)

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
    hub_raw = (
        os.environ.get("SMS_HUB_CONFIG_PATH")
        or str(data.get("hub_config_path") or DEFAULT_HUB_CONFIG_PATH)
    ).strip()
    radar_raw = str(data.get("radar_log_path") or DEFAULT_RADAR_LOG_PATH).strip()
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
        db_path=_resolve_repo_path(db_raw),
        hub_config_path=_resolve_repo_path(hub_raw),
        radar_log_path=_resolve_repo_path(radar_raw),
        host=str(data.get("host") or "127.0.0.1").strip(),
        port=int(data.get("port") or 8090),
        key_prefix=str(data.get("key_prefix") or "GG").strip().upper() or "GG",
        site_title=str(data.get("site_title") or "短信验证码自助接码平台").strip(),
        support_qq=support_qq,
        admin_path=admin_path,
        rank_refresh_sec=max(60, int(data.get("rank_refresh_sec") or 1800)),
        usd_to_cny=usd_to_cny,
        plans=plans,
    )
