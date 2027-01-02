# -*- coding: utf-8 -*-
"""统一多上游接码配置与跨平台业务编码映射（SSOT）。

- 本地敏感密钥统一保存在 gitignored 的 `tools/sms_hub/config.local.json`；
- Hero-SMS 若本文件未单独填写密钥，自动回退读取 `tools/hero_sms/config.local.json`（零重复维护，绝不破坏现有运行配置）；
- 统一维护 15 个高价值消费者业务的跨平台标准服务映射。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HUB_DIR = Path(__file__).resolve().parent
REPO_ROOT = HUB_DIR.parent.parent
DEFAULT_CONFIG_PATH = HUB_DIR / "config.local.json"
LEGACY_HERO_CONFIG_PATH = REPO_ROOT / "tools" / "hero_sms" / "config.local.json"
DEFAULT_LEDGER_DB_PATH = REPO_ROOT / "logs" / "sms_hub_ledger.db"


# 15 个标准业务在 8 家上游的官方映射表（均为 2027-01-02 实时登录后台或官方接口核实）
# 缺省或为 None 表示该上游暂不支持该服务（Fail-Closed，绝不拿模糊项目顶替！）
CANONICAL_APP_CATALOG: dict[str, dict[str, Any]] = {
    "openai": {
        "display_name": "OpenAI / ChatGPT / Codex",
        "hero_sms": "dr",
        "5sim": "openai",
        "smspool": 671,
        "textverified": "openai",
        "nonvoip": "openai",
        "grizzlysms": "dr",
        "redline": "1096",
        "msg688_match": ("openai", "chatgpt"),
    },
    "google": {
        "display_name": "Google / Gmail / YouTube",
        "hero_sms": "go",
        "5sim": "google",
        "smspool": 395,
        "textverified": "google",
        "nonvoip": "google",
        "grizzlysms": "go",
        "redline": "1002",
        "msg688_match": ("gmail/google/youtube",),
    },
    "google_voice": {
        "display_name": "Google Voice",
        "hero_sms": "gf",
        "5sim": "googlevoice",
        "smspool": 396,
        "textverified": "googlevoice",
        "nonvoip": "googlevoice",
        "grizzlysms": "gf",
        "redline": None,
        "msg688_match": ("google voice",),
    },
    "claude": {
        "display_name": "Claude / Anthropic",
        "hero_sms": "acz",
        "5sim": None,  # 2027-01-02 实测 5SIM HTTP 400 不支持
        "smspool": 1371,
        "textverified": "claude",  # 2027-01-02 V2 API 实测服务列表存在 claude
        "nonvoip": "claude",
        "grizzlysms": "acz",
        "redline": "2313",
        "msg688_match": ("claude",),
    },
    "cursor": {
        "display_name": "Cursor / Grok",
        "hero_sms": None,  # 2027-01-02 实测 Hero-SMS 813 项无 Cursor
        "5sim": None,      # 2027-01-02 实测 5SIM 不支持
        "smspool": 1616,
        "textverified": "cursor",
        "nonvoip": "cursor",
        "grizzlysms": "crsr",  # 2027-01-02 实测 GrizzlySMS 官方服务码为 crsr
        "redline": "2907",
        "msg688_match": ("cursor/grok", "cursor"),
    },
    "apple": {
        "display_name": "Apple / iCloud",
        "hero_sms": "wx",
        "5sim": "apple",
        "smspool": 48,
        "textverified": "apple",  # 2027-01-02 V2 API 实测服务列表存在 apple
        "nonvoip": "apple",
        "grizzlysms": "wx",
        "redline": "1078",
        "msg688_match": ("apple",),
    },
    "microsoft": {
        "display_name": "Microsoft / Outlook / Azure",
        "hero_sms": "mm",
        "5sim": "microsoft",
        "smspool": 1072,
        "textverified": "microsoft",
        "nonvoip": "microsoft",
        "grizzlysms": "mm",
        "redline": "1203",
        "msg688_match": ("microsoft", "outlook"),
    },
    "tiktok": {
        "display_name": "TikTok",
        "hero_sms": "lf",
        "5sim": "tiktok",
        "smspool": 924,
        "textverified": "tiktok",
        "nonvoip": "tiktok",
        "grizzlysms": "lf",
        "redline": "1067",
        "msg688_match": ("tiktok",),
    },
    "instagram": {
        "display_name": "Instagram / Threads",
        "hero_sms": "ig",
        "5sim": "instagram",
        "smspool": 457,
        "textverified": "instagram",
        "nonvoip": "instagram",
        "grizzlysms": "ig",
        "redline": "1001",
        "msg688_match": ("instagram",),
    },
    "facebook": {
        "display_name": "Facebook",
        "hero_sms": "fb",
        "5sim": "facebook",
        "smspool": 329,
        "textverified": "facebook",
        "nonvoip": "facebook",
        "grizzlysms": "fb",
        "redline": None,
        "msg688_match": ("facebook",),
    },
    "meta_muse": {
        "display_name": "Meta / Muse",
        "hero_sms": None,
        "5sim": None,
        "smspool": 329,
        "textverified": None,
        "nonvoip": None,
        "grizzlysms": None,
        "redline": None,
        "msg688_match": ("meta/muse",),
    },
    "paypal": {
        "display_name": "PayPal",
        "hero_sms": "ts",
        "5sim": "paypal",
        "smspool": None,
        "textverified": "paypal",
        "nonvoip": "paypal",
        "grizzlysms": "ts",
        "redline": "1036",
        "msg688_match": ("paypal",),
    },
    "ebay": {
        "display_name": "eBay",
        "hero_sms": "dh",
        "5sim": "ebay",
        "smspool": 305,
        "textverified": "ebay",
        "nonvoip": "ebay",
        "grizzlysms": "dh",
        "redline": None,
        "msg688_match": ("ebay",),
    },
    "discord": {
        "display_name": "Discord",
        "hero_sms": "ds",
        "5sim": "discord",
        "smspool": None,
        "textverified": "discord",
        "nonvoip": "discord",
        "grizzlysms": "ds",
        "redline": None,
        "msg688_match": ("discord",),
    },
    "whatsapp": {
        "display_name": "WhatsApp",
        "hero_sms": "wa",
        "5sim": "whatsapp",
        "smspool": 1012,
        "textverified": "whatsapp",
        "nonvoip": "whatsapp",
        "grizzlysms": "wa",
        "redline": None,
        "msg688_match": ("whatsapp",),
    },
}


@dataclass(frozen=True)
class ProviderAccountConfig:
    """单个上游接入配置。"""

    enabled: bool = True
    api_key: str = ""
    api_username: str = ""
    base_url: str = ""
    fallback_base_urls: tuple[str, ...] = ()
    proxy: str = ""
    low_balance_threshold_cny: float = 15.0
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class HubConfig:
    """多上游中心顶层配置。"""

    usd_to_cny: float = 6.70
    usdt_to_cny: float = 6.70
    timeout_sec: float = 15.0
    quote_cache_ttl_sec: int = 240
    # 后端强制换号最小冷静期（秒），与前端 120s 一致，防止绕过前端按钮高频刷换号触发 5SIM 1 小时封禁
    min_swap_wait_sec: int = 120
    # 单张一次性卡密默认最大换号次数上限（与线上成熟标准对齐为 5 次），防止羊毛党反复试死号耗尽余额或触发上游封控
    default_max_swaps_disposable: int = 5
    # 单张美区长效卡密默认最大换号次数上限（msg688 出号不退，严控换号损耗）
    default_max_swaps_long_term: int = 3
    # pay_on_issue 类上游（如 msg688）实时成功率跌破该红线时自动停止“包来码低价档”放量
    pay_on_issue_min_success_rate: float = 50.0
    ledger_db_path: str = str(DEFAULT_LEDGER_DB_PATH)
    providers: dict[str, ProviderAccountConfig] = field(default_factory=dict)

    def get_provider(self, provider_id: str) -> ProviderAccountConfig:
        return self.providers.get(provider_id, ProviderAccountConfig(enabled=False))


def _load_legacy_hero_key() -> str:
    env_key = os.environ.get("HERO_SMS_API_KEY", "").strip()
    if env_key:
        return env_key
    if LEGACY_HERO_CONFIG_PATH.exists():
        try:
            raw = json.loads(LEGACY_HERO_CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return str(raw.get("api_key") or "").strip()
        except Exception:
            pass
    return ""


def load_hub_config(config_path: str | Path | None = None) -> HubConfig:
    """加载多上游统一配置（环境变量 > config.local.json > Hero-SMS 既有配置）。"""
    target = Path(config_path) if config_path is not None else DEFAULT_CONFIG_PATH
    raw: dict[str, Any] = {}
    if target.exists():
        parsed = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError(f"配置文件根节点必须为 JSON 对象: {target}")
        raw = parsed

    raw_providers = raw.get("providers") if isinstance(raw.get("providers"), dict) else {}
    providers: dict[str, ProviderAccountConfig] = {}
    known_ids = ("hero_sms", "5sim", "smspool", "textverified", "nonvoip", "grizzlysms", "redline", "msg688")
    for pid in known_ids:
        item = raw_providers.get(pid) if isinstance(raw_providers.get(pid), dict) else {}
        env_prefix = f"SMS_HUB_{pid.upper()}"
        api_key = (os.environ.get(f"{env_prefix}_API_KEY") or str(item.get("api_key") or "")).strip()
        if pid == "hero_sms" and not api_key:
            api_key = _load_legacy_hero_key()
        api_username = (os.environ.get(f"{env_prefix}_USERNAME") or str(item.get("api_username") or "")).strip()
        fb_raw = item.get("fallback_base_urls") or []
        fb_tuple = tuple(str(x).strip().rstrip("/") for x in fb_raw if str(x).strip()) if isinstance(fb_raw, list) else ()
        providers[pid] = ProviderAccountConfig(
            enabled=bool(item.get("enabled", True)),
            api_key=api_key,
            api_username=api_username,
            base_url=str(item.get("base_url") or "").strip().rstrip("/"),
            fallback_base_urls=fb_tuple,
            proxy=str(item.get("proxy") or raw.get("default_proxy") or "").strip(),
            low_balance_threshold_cny=float(item.get("low_balance_threshold_cny") or 15.0),
            extra={k: v for k, v in item.items() if k not in {
                "enabled", "api_key", "api_username", "base_url",
                "fallback_base_urls", "proxy", "low_balance_threshold_cny",
            }},
        )

    ledger_raw = str(raw.get("ledger_db_path") or DEFAULT_LEDGER_DB_PATH).strip()
    ledger_path = Path(ledger_raw)
    if not ledger_path.is_absolute():
        ledger_path = (REPO_ROOT / ledger_path).resolve()

    return HubConfig(
        usd_to_cny=float(raw.get("usd_to_cny") or 6.70),
        usdt_to_cny=float(raw.get("usdt_to_cny") or 6.70),
        timeout_sec=float(raw.get("timeout_sec") or 15.0),
        quote_cache_ttl_sec=max(30, int(raw.get("quote_cache_ttl_sec") or 240)),
        min_swap_wait_sec=max(0, int(raw.get("min_swap_wait_sec") or 120)),
        default_max_swaps_disposable=max(1, int(raw.get("default_max_swaps_disposable") or 6)),
        default_max_swaps_long_term=max(0, int(raw.get("default_max_swaps_long_term") or 3)),
        pay_on_issue_min_success_rate=float(raw.get("pay_on_issue_min_success_rate") or 50.0),
        ledger_db_path=str(ledger_path),
        providers=providers,
    )
