"""配置与套餐定义模块。

单一职责：加载运行配置与套餐目录（config.local.json + 环境变量），不依赖网络、数据库或 Web 框架。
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
class PlanConfig:
    """单个对外售卖的接码套餐配置。"""

    plan_id: str
    name: str
    service: str
    country_id: int
    country_name: str
    dial_code: str
    max_price: float
    operator: str = ""
    fixed_price: bool = False
    # 每张卡密允许免费换号的默认上限；去掉会导致恶意用户无限刷取/取消号码触发上游风控或账号限流
    default_max_swaps: int = 5


@dataclass(frozen=True)
class AppConfig:
    """模块顶层运行配置。"""

    api_key: str = ""
    base_url: str = "https://hero-sms.com"
    proxy: str = ""
    timeout_sec: float = 20.0
    db_path: str = str(DEFAULT_DB_PATH)
    host: str = "127.0.0.1"
    port: int = 8090
    key_prefix: str = "HS"
    site_title: str = "短信验证码自助接码平台"
    plans: dict[str, PlanConfig] = field(default_factory=dict)


# 经 Hero-SMS 官方 getCountries 接口与实盘送达率核验的默认 Google 接码套餐
DEFAULT_PLANS: dict[str, PlanConfig] = {
    "google_poland": PlanConfig(
        plan_id="google_poland",
        name="Google 一次性验证码（波兰）",
        service="go",
        country_id=15,
        country_name="波兰 Poland",
        dial_code="+48",
        operator="",
        max_price=0.30,
        fixed_price=False,
        default_max_swaps=5,
    ),
    "google_portugal": PlanConfig(
        plan_id="google_portugal",
        name="Google 一次性验证码（葡萄牙）",
        service="go",
        country_id=117,
        country_name="葡萄牙 Portugal",
        dial_code="+351",
        operator="",
        max_price=0.20,
        fixed_price=False,
        default_max_swaps=5,
    ),
    "google_argentina": PlanConfig(
        plan_id="google_argentina",
        name="Google 一次性验证码（阿根廷）",
        service="go",
        country_id=39,
        country_name="阿根廷 Argentina",
        dial_code="+54",
        operator="",
        max_price=0.18,
        fixed_price=False,
        default_max_swaps=5,
    ),
    "google_canada": PlanConfig(
        plan_id="google_canada",
        name="Google 一次性验证码（加拿大）",
        service="go",
        country_id=36,
        country_name="加拿大 Canada",
        dial_code="+1",
        operator="",
        max_price=0.05,
        fixed_price=False,
        default_max_swaps=5,
    ),
}


def _parse_plan(plan_id: str, raw: dict[str, Any]) -> PlanConfig:
    if not isinstance(raw, dict):
        raise ValueError(f"套餐 {plan_id!r} 配置格式无效，必须为 JSON 对象")
    max_price = float(raw["max_price"])
    if max_price <= 0:
        raise ValueError(f"套餐 {plan_id!r} 的 max_price 必须大于 0（Fail-Closed 防爆价）")
    dial_code = str(raw.get("dial_code", "")).strip()
    if dial_code and not dial_code.startswith("+"):
        dial_code = f"+{dial_code}"
    return PlanConfig(
        plan_id=plan_id,
        name=str(raw.get("name") or plan_id).strip(),
        service=str(raw.get("service") or "go").strip(),
        country_id=int(raw["country_id"]),
        country_name=str(raw.get("country_name") or "").strip(),
        dial_code=dial_code,
        operator=str(raw.get("operator") or "").strip(),
        max_price=max_price,
        fixed_price=bool(raw.get("fixed_price", False)),
        default_max_swaps=max(0, int(raw.get("default_max_swaps", 5))),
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
            plans[str(pid).strip()] = _parse_plan(str(pid).strip(), pcfg)

    api_key = (
        os.environ.get("HERO_SMS_API_KEY")
        or str(data.get("api_key") or "")
    ).strip()
    base_url = (
        os.environ.get("HERO_SMS_BASE_URL")
        or str(data.get("base_url") or "https://hero-sms.com")
    ).strip().rstrip("/")
    proxy = (
        os.environ.get("HERO_SMS_PROXY")
        or str(data.get("proxy") or "")
    ).strip()
    db_raw = (
        os.environ.get("HERO_SMS_DB_PATH")
        or str(data.get("db_path") or DEFAULT_DB_PATH)
    ).strip()

    return AppConfig(
        api_key=api_key,
        base_url=base_url,
        proxy=proxy,
        timeout_sec=float(data.get("timeout_sec") or 20.0),
        db_path=_resolve_db_path(db_raw),
        host=str(data.get("host") or "127.0.0.1").strip(),
        port=int(data.get("port") or 8090),
        key_prefix=str(data.get("key_prefix") or "HS").strip().upper() or "HS",
        site_title=str(data.get("site_title") or "短信验证码自助接码平台").strip(),
        plans=plans,
    )
