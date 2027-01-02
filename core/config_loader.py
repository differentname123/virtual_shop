# -*- coding: utf-8 -*-
"""统一配置与代理地址加载器（优先读取根目录 settings.py 代码配置，兼容测试路径覆写与本地密钥文件）。"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

from core.paths import PROJECT_ROOT
from core.runtime_io import atomic_write_json

_CACHE_LOCK = threading.Lock()
_WRITE_LOCK = threading.Lock()
_CONFIG_CACHE: Dict[str, Any] = {"key": None, "data": {}}
_MISSING = object()


def _explicit_env_config_path() -> Optional[Path]:
    raw = (
        os.environ.get("VIRTUAL_SHOP_CONFIG_FILE")
        or os.environ.get("WEB_CONFIG_FILE")
        or ""
    ).strip()
    if not raw:
        return None
    p = Path(raw).expanduser()
    return p if p.is_absolute() else (PROJECT_ROOT / p).resolve()


def resolve_config_path() -> Path:
    """按 VIRTUAL_SHOP_CONFIG_FILE -> WEB_CONFIG_FILE -> PROJECT_ROOT/config.local.json 解析配置文件路径。"""
    explicit = _explicit_env_config_path()
    return explicit if explicit is not None else (PROJECT_ROOT / "config.local.json")


def _file_sig(path: Path) -> tuple[str, int, int]:
    try:
        st = path.stat()
        return (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        return (str(path), -1, -1)


def _merge_settings_into_config(base: Dict[str, Any]) -> Dict[str, Any]:
    """将根目录 settings.py 中的显式代码配置合并为主配置（环境变量指向测试 JSON 时不介入）。"""
    try:
        import settings as app_settings  # type: ignore[import-not-found]
    except Exception:
        return base

    merged = dict(base)
    if hasattr(app_settings, "PROXY_URL"):
        merged["proxy_url"] = getattr(app_settings, "PROXY_URL")
    raw_source_proxies = getattr(app_settings, "SOURCE_PROXY_URLS", None)
    if isinstance(raw_source_proxies, dict):
        sp_block = dict(merged.get("source_proxy_urls")) if isinstance(merged.get("source_proxy_urls"), dict) else {}
        for k, v in raw_source_proxies.items():
            key = str(k or "").strip().lower()
            if key and key not in sp_block:
                sp_block[key] = v
        merged["source_proxy_urls"] = sp_block
    if getattr(app_settings, "LOCAL_API_URL", ""):
        merged["local_api_url"] = str(app_settings.LOCAL_API_URL).strip()
    if getattr(app_settings, "LOCAL_API_KEY", ""):
        merged["local_api_key"] = str(app_settings.LOCAL_API_KEY).strip()
    if getattr(app_settings, "SITE_TITLE", ""):
        merged["site_title"] = str(app_settings.SITE_TITLE).strip()

    raw_mongo = getattr(app_settings, "MONGODB", None)
    if isinstance(raw_mongo, dict):
        mongo_block = dict(merged.get("mongodb")) if isinstance(merged.get("mongodb"), dict) else {}
        for k, v in raw_mongo.items():
            if isinstance(v, str) and v.strip():
                mongo_block[k] = v.strip()
        if mongo_block:
            merged["mongodb"] = mongo_block

    raw_api_sources = getattr(app_settings, "API_SOURCES", None)
    if isinstance(raw_api_sources, dict):
        supply_block = dict(merged.get("supply")) if isinstance(merged.get("supply"), dict) else {}
        sources_map = dict(supply_block.get("sources")) if isinstance(supply_block.get("sources"), dict) else {}
        for sid, entry in raw_api_sources.items():
            if not isinstance(entry, dict):
                continue
            cur = dict(sources_map.get(sid)) if isinstance(sources_map.get(sid), dict) else {}
            for k, v in entry.items():
                if v not in ("", None):
                    cur[k] = v
            sources_map[sid] = cur
        supply_block["sources"] = sources_map
        merged["supply"] = supply_block

    return merged


def load_config_dict() -> Dict[str, Any]:
    """加载配置字典：环境变量指定的测试文件优先；常规运行合并 settings.py 与可选本地密钥文件。"""
    explicit = _explicit_env_config_path()
    cfg_path = explicit if explicit is not None else (PROJECT_ROOT / "config.local.json")
    settings_path = PROJECT_ROOT / "settings.py"
    sig = (_file_sig(cfg_path), _file_sig(settings_path) if explicit is None else ("env", -1, -1))

    with _CACHE_LOCK:
        if _CONFIG_CACHE["key"] == sig and isinstance(_CONFIG_CACHE["data"], dict):
            return dict(_CONFIG_CACHE["data"])

    data: Dict[str, Any] = {}
    if cfg_path.exists():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}

    if explicit is None:
        data = _merge_settings_into_config(data)

    with _CACHE_LOCK:
        _CONFIG_CACHE["key"] = sig
        _CONFIG_CACHE["data"] = data
    return dict(data)


def get_config(key: str, default: Any = "") -> Any:
    """从配置字典读取指定键；不存在时返回 default。"""
    data = load_config_dict()
    return data[key] if key in data else default


def get_proxy_url(default: Optional[str] = "http://127.0.0.1:7890") -> Optional[str]:
    """
    统一获取代理地址：
    1. 优先读取 VIRTUAL_SHOP_PROXY -> AI_PIPELINE_PROXY
    2. 其次读取 settings.PROXY_URL / 配置项 "proxy_url"
    3. 若配置为 "" / None / "none" / "null" / "direct" / "false"，返回 None（直连）
    """
    for env_key in ("VIRTUAL_SHOP_PROXY", "AI_PIPELINE_PROXY"):
        env_val = os.environ.get(env_key)
        if env_val is not None:
            cleaned = env_val.strip()
            if cleaned.lower() in ("", "none", "null", "direct", "false"):
                return None
            return cleaned

    raw = get_config("proxy_url", default=_MISSING)
    if raw is not _MISSING:
        if raw is None or str(raw).strip().lower() in ("", "none", "null", "direct", "false"):
            return None
        return str(raw).strip()

    return default


def _normalize_optional_proxy_value(raw: Any) -> Optional[str]:
    """将配置项中的代理地址规范化：明确写 direct/none 返回 ''，有效 URL 返回原串，未配置返回 None。"""
    if raw is None:
        return None
    cleaned = str(raw).strip()
    if not cleaned:
        return None
    if cleaned.lower() in ("none", "null", "direct", "false"):
        return ""
    return cleaned


def lookup_source_proxy_override(
    platform: str,
    source_cfg: Optional[Mapping[str, Any]] = None,
) -> Optional[str]:
    """
    查询单平台/单域名显式代理覆写（SSOT）：
    - 返回 `""`：显式配置了 `"direct"` / `"none"` 强制直连；
    - 返回非空 URL：显式配置了独立代理端口；
    - 返回 `None`：未配置独立覆写（调用方可按 `use_proxy` 决定是否回退全局代理）。
    """
    if isinstance(source_cfg, Mapping) and "proxy_url" in source_cfg:
        norm = _normalize_optional_proxy_value(source_cfg.get("proxy_url"))
        if norm is not None:
            return norm

    plat = str(platform or "").strip().lower()
    aliases = [plat] if plat else []
    if plat in ("faka_16688", "16688", "16688.com.cn"):
        aliases = ["faka_16688", "16688"]
    elif plat in ("ldxp", "wzyp", "wzyp.cn", "ldxp.cn"):
        aliases = ["ldxp", "wzyp"]

    raw_map = get_config("source_proxy_urls", default={})
    if isinstance(raw_map, Mapping):
        lower_map = {str(k or "").strip().lower(): v for k, v in raw_map.items()}
        for key in aliases:
            if key in lower_map:
                norm = _normalize_optional_proxy_value(lower_map[key])
                if norm is not None:
                    return norm
    return None


def get_source_proxy_url(
    platform: str,
    source_cfg: Optional[Mapping[str, Any]] = None,
    *,
    use_proxy: bool = False,
) -> str:
    """
    单平台独立代理地址解析（SSOT）：
    1. 优先读取显式覆写（`source_cfg.proxy_url` 或 `settings.SOURCE_PROXY_URLS`，支持 `"direct"`/`"none"` 强制直连）；
    2. 若均未配置独立代理，仅当显式传入 `use_proxy=True` 时回退全局 `get_proxy_url()`；否则默认返回 `""`（直连）。
    """
    override = lookup_source_proxy_override(platform, source_cfg)
    if override is not None:
        return override
    if use_proxy:
        return get_proxy_url() or ""
    return ""


def invalidate_config_cache() -> None:
    """清空配置内存缓存，确保新写入的密钥与推广参数立即可读。"""
    with _CACHE_LOCK:
        _CONFIG_CACHE["key"] = None
        _CONFIG_CACHE["data"] = {}


def _read_raw_local_config(path: Path) -> Dict[str, Any]:
    """仅读取磁盘上的本地 JSON 文件本身，绝不混入 settings.py 字段写回磁盘。"""
    if not path.exists():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8-sig"))
        return dict(loaded) if isinstance(loaded, dict) else {}
    except Exception:
        return {}


def mask_secret(value: Any) -> str:
    """对密钥/Cookie 做脱敏掩码显示，严禁向界面或日志回传明文。"""
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) < 6:
        return "****"
    return f"****{text[-4:]}"


def _clean_param_map(raw: Mapping[str, Any]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for pk, pv in raw.items():
        k = str(pk).strip()
        v = str(pv).strip()
        if k and v:
            out[k] = v
    return out


def load_cps_sources(settings_obj: Any = None) -> Dict[str, Dict[str, str]]:
    """
    统一读取 CPS 推广参数（SSOT）：
    1. 常规模式或显式传入 settings_obj 时先读取 settings.AFFILIATE_QUERY_PARAMS / CPS_SOURCES；
    2. 再叠加本地 JSON（config.local.json / VIRTUAL_SHOP_CONFIG_FILE）中的 cps_sources（本地配置优先）。
    """
    merged: Dict[str, Dict[str, str]] = {}
    explicit = _explicit_env_config_path()

    src_settings = settings_obj
    if src_settings is None and explicit is None:
        try:
            import settings as app_settings  # type: ignore[import-not-found]
            src_settings = app_settings
        except Exception:
            src_settings = None

    if src_settings is not None:
        for attr in ("AFFILIATE_QUERY_PARAMS", "CPS_SOURCES"):
            val = getattr(src_settings, attr, None)
            if isinstance(val, Mapping):
                for k, p in val.items():
                    if isinstance(p, Mapping):
                        cleaned = _clean_param_map(p)
                        if cleaned:
                            merged[str(k).strip()] = cleaned

    raw_local_cps = load_config_dict().get("cps_sources")
    if isinstance(raw_local_cps, Mapping):
        for k, p in raw_local_cps.items():
            if isinstance(p, Mapping):
                cleaned = _clean_param_map(p)
                key = str(k).strip()
                if key and cleaned:
                    merged[key] = cleaned

    return merged


def save_cps_source(source_id: str, params: Mapping[str, Any]) -> str:
    """原子保存或清空单个数据源的 CPS 推广参数到本地 JSON（不污染其他配置）。"""
    sid = str(source_id or "").strip()
    if not sid:
        raise ValueError("source_id 不能为空")

    cfg_path = resolve_config_path()
    with _WRITE_LOCK:
        data = _read_raw_local_config(cfg_path)
        cps_block = dict(data.get("cps_sources")) if isinstance(data.get("cps_sources"), dict) else {}
        cleaned = _clean_param_map(params)
        if cleaned:
            cps_block[sid] = cleaned
        else:
            cps_block.pop(sid, None)

        if cps_block:
            data["cps_sources"] = cps_block
        else:
            data.pop("cps_sources", None)

        atomic_write_json(cfg_path, data)
        invalidate_config_cache()
    return str(cfg_path)


def save_supply_source_credentials(
    source_id: str,
    fields: Mapping[str, Any],
    *,
    clear: bool = False,
) -> str:
    """原子保存或清空单个数据源的 API 密钥字段；非空字段覆盖、留空不误删既有密钥。"""
    sid = str(source_id or "").strip()
    if not sid:
        raise ValueError("source_id 不能为空")

    cfg_path = resolve_config_path()
    with _WRITE_LOCK:
        data = _read_raw_local_config(cfg_path)
        supply_block = dict(data.get("supply")) if isinstance(data.get("supply"), dict) else {}
        sources_block = dict(supply_block.get("sources")) if isinstance(supply_block.get("sources"), dict) else {}
        entry = dict(sources_block.get(sid)) if isinstance(sources_block.get(sid), dict) else {}

        if clear:
            for raw_k in fields.keys():
                entry.pop(str(raw_k).strip(), None)
            if not entry:
                sources_block.pop(sid, None)
            else:
                sources_block[sid] = entry
        else:
            for raw_k, raw_v in fields.items():
                k = str(raw_k).strip()
                v = str(raw_v or "").strip()
                if k and v:
                    entry[k] = v
            if entry:
                sources_block[sid] = entry

        supply_block["sources"] = sources_block
        data["supply"] = supply_block
        atomic_write_json(cfg_path, data)
        invalidate_config_cache()
    return str(cfg_path)


def load_fulfillment_config() -> Dict[str, Any]:
    """统一读取本地履约核心配置（含上游平台凭证 upstreams、提货页主域与告警 Webhook）。"""
    raw = load_config_dict().get("fulfillment")
    return dict(raw) if isinstance(raw, Mapping) else {}


def load_fulfillment_upstreams() -> Dict[str, Dict[str, Any]]:
    """读取所有已配置的上游采购账户凭证映射（upstream_id -> config dict）。"""
    raw = load_fulfillment_config().get("upstreams")
    if not isinstance(raw, Mapping):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for uid, entry in raw.items():
        key = str(uid or "").strip()
        if key and isinstance(entry, Mapping):
            out[key] = dict(entry)
    return out


def save_fulfillment_upstream_config(
    upstream_id: str,
    fields: Mapping[str, Any],
    *,
    delete: bool = False,
    clear_keys: Optional[list[str]] = None,
) -> str:
    """原子保存或删除单个上游采购源的独立配置（密钥字段留空不覆盖既有值；显式传入 clear_keys 可清空指定字段）。"""
    uid = str(upstream_id or "").strip()
    if not uid:
        raise ValueError("upstream_id 不能为空")

    cfg_path = resolve_config_path()
    with _WRITE_LOCK:
        data = _read_raw_local_config(cfg_path)
        ff_block = dict(data.get("fulfillment")) if isinstance(data.get("fulfillment"), dict) else {}
        up_block = dict(ff_block.get("upstreams")) if isinstance(ff_block.get("upstreams"), dict) else {}

        if delete:
            up_block.pop(uid, None)
        else:
            entry = dict(up_block.get(uid)) if isinstance(up_block.get(uid), dict) else {}
            secret_keys = {"api_key", "api_secret", "app_key", "token", "cookie", "secret", "password"}
            for ck in (clear_keys or []):
                cleaned_ck = str(ck or "").strip()
                if cleaned_ck:
                    entry.pop(cleaned_ck, None)
            for raw_k, raw_v in fields.items():
                k = str(raw_k or "").strip()
                if not k:
                    continue
                if isinstance(raw_v, bool):
                    entry[k] = raw_v
                    continue
                v = str(raw_v if raw_v is not None else "").strip()
                if k in secret_keys and not v:
                    # 留空不误删既有密钥，确保编辑域名/代理时无需重复粘贴密钥
                    continue
                if v or k not in secret_keys:
                    entry[k] = v
            up_block[uid] = entry

        ff_block["upstreams"] = up_block
        data["fulfillment"] = ff_block
        atomic_write_json(cfg_path, data)
        invalidate_config_cache()
    return str(cfg_path)


_LEGACY_CHANNEL_DEFAULTS: dict[str, dict[str, str]] = {
    "default_16688": {
        "platform": "faka_16688",
        "supply_key": "faka_16688",
        "alias": "16688 主力号（既有会话）",
        "note": "自动继承既有本地 16688 商家会话",
        "base_url": "https://www.16688.com.cn",
        "profile_name": "faka_16688_merchant",
    },
    "default_ldxp": {
        "platform": "ldxp",
        "supply_key": "ldxp",
        "alias": "链动小铺主号（既有会话）",
        "note": "自动继承既有本地链动商家会话",
        "base_url": "https://wzyp.cn",
        "profile_name": "ldxp_merchant",
    },
}


def _extract_legacy_channel_account(account_id: str, cfg_data: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    meta = _LEGACY_CHANNEL_DEFAULTS.get(account_id)
    if meta is None:
        return None
    supply_sources = (cfg_data.get("supply") or {}).get("sources") if isinstance(cfg_data.get("supply"), Mapping) else {}
    raw_src = supply_sources.get(meta["supply_key"]) if isinstance(supply_sources, Mapping) else {}
    src = dict(raw_src) if isinstance(raw_src, Mapping) else {}

    explicit_env = _explicit_env_config_path()
    default_profile = PROJECT_ROOT / "browser_sessions" / meta["profile_name"]
    has_src_creds = any(str(src.get(k) or "").strip() for k in ("token", "cookie", "profile_dir"))
    has_profile_dir = explicit_env is None and default_profile.exists() and default_profile.is_dir()
    if not (has_src_creds or has_profile_dir):
        return None

    resolved_profile = str(src.get("profile_dir") or "").strip() or str(default_profile)
    out: Dict[str, Any] = {
        "platform": meta["platform"],
        "alias": meta["alias"],
        "note": meta["note"],
        "base_url": str(src.get("base_url") or meta["base_url"]).strip() or meta["base_url"],
        "profile_dir": resolved_profile,
        "token": str(src.get("token") or "").strip(),
        "cookie": str(src.get("cookie") or "").strip(),
        "enabled": True,
        "is_legacy_default": True,
    }
    if meta["platform"] == "faka_16688":
        out["device_key"] = str(src.get("device_key") or "").strip()
        out["visitor_key"] = str(src.get("visitor_key") or "").strip()
    return out


def load_channel_accounts(*, include_legacy_defaults: bool = True) -> Dict[str, Dict[str, Any]]:
    """
    统一读取下游收款多账号配置（account_id -> config dict，与 load_fulfillment_upstreams 对称）。
    - 支持同一平台挂载多个独立账号（如 16688_main / 16688_bak / ldxp_a / ldxp_b）；
    - 当本地尚未迁移既有单账号配置时，自动发现并展示既有的 default_16688 / default_ldxp 会话（只读继承，不破坏旧脚本）。
    """
    cfg_data = load_config_dict()
    ff = cfg_data.get("fulfillment") if isinstance(cfg_data.get("fulfillment"), Mapping) else {}
    raw_accts = ff.get("channel_accounts") if isinstance(ff.get("channel_accounts"), Mapping) else {}
    deleted_raw = ff.get("channel_accounts_deleted") if isinstance(ff.get("channel_accounts_deleted"), list) else []
    deleted_ids = {str(x or "").strip() for x in deleted_raw if str(x or "").strip()}

    out: Dict[str, Dict[str, Any]] = {}
    if include_legacy_defaults:
        for legacy_id in _LEGACY_CHANNEL_DEFAULTS:
            if legacy_id in raw_accts or legacy_id in deleted_ids:
                continue
            legacy_entry = _extract_legacy_channel_account(legacy_id, cfg_data)
            if legacy_entry is not None:
                out[legacy_id] = legacy_entry

    for raw_aid, entry in raw_accts.items():
        aid = str(raw_aid or "").strip()
        if aid and isinstance(entry, Mapping):
            rec = dict(entry)
            rec.setdefault("enabled", True)
            out[aid] = rec
    return out


def save_channel_account(
    account_id: str,
    fields: Mapping[str, Any],
    *,
    delete: bool = False,
    clear_keys: Optional[list[str]] = None,
) -> str:
    """
    原子保存或删除单个下游收款账号配置（严格按 account_id 隔离，绝不跨账号串写）。
    - 敏感字段（token / cookie / device_key / visitor_key）留空不覆盖既有值；显式传 clear_keys 可清空；
    - 首次编辑 default_16688 / default_ldxp 时自动保留其继承的既有凭证与目录，不因修改备注而掉线。
    """
    aid = str(account_id or "").strip()
    if not aid:
        raise ValueError("account_id 不能为空")

    cfg_path = resolve_config_path()
    with _WRITE_LOCK:
        data = _read_raw_local_config(cfg_path)
        ff_block = dict(data.get("fulfillment")) if isinstance(data.get("fulfillment"), dict) else {}
        accts_block = dict(ff_block.get("channel_accounts")) if isinstance(ff_block.get("channel_accounts"), dict) else {}
        deleted_list = [str(x).strip() for x in (ff_block.get("channel_accounts_deleted") or []) if str(x).strip()]

        if delete:
            accts_block.pop(aid, None)
            if aid in _LEGACY_CHANNEL_DEFAULTS and aid not in deleted_list:
                deleted_list.append(aid)
        else:
            if aid in deleted_list:
                deleted_list = [x for x in deleted_list if x != aid]
            if aid in accts_block and isinstance(accts_block[aid], dict):
                entry = dict(accts_block[aid])
            elif aid in _LEGACY_CHANNEL_DEFAULTS:
                seeded = _extract_legacy_channel_account(aid, data)
                entry = dict(seeded) if seeded else {}
                entry.pop("is_legacy_default", None)
            else:
                entry = {}

            secret_keys = {"token", "cookie", "device_key", "visitor_key", "api_key", "api_secret", "password"}
            for ck in (clear_keys or []):
                cleaned_ck = str(ck or "").strip()
                if cleaned_ck:
                    entry.pop(cleaned_ck, None)

            for raw_k, raw_v in fields.items():
                k = str(raw_k or "").strip()
                if not k or k == "is_legacy_default":
                    continue
                if isinstance(raw_v, bool):
                    entry[k] = raw_v
                    continue
                v = str(raw_v if raw_v is not None else "").strip()
                if k in secret_keys and not v:
                    continue
                if v or k not in secret_keys:
                    entry[k] = v

            entry.pop("is_legacy_default", None)
            accts_block[aid] = entry

        ff_block["channel_accounts"] = accts_block
        if deleted_list:
            ff_block["channel_accounts_deleted"] = deleted_list
        else:
            ff_block.pop("channel_accounts_deleted", None)
        data["fulfillment"] = ff_block
        atomic_write_json(cfg_path, data)
        invalidate_config_cache()
    return str(cfg_path)


def save_fulfillment_settings(fields: Mapping[str, Any]) -> str:
    """原子保存履约全局运行参数（提货页主域、WxPusher SPT、/manage 管理密码、限频与锁超时）。"""
    cfg_path = resolve_config_path()
    with _WRITE_LOCK:
        data = _read_raw_local_config(cfg_path)
        ff_block = dict(data.get("fulfillment")) if isinstance(data.get("fulfillment"), dict) else {}
        for k in ("redeem_base_url", "support_contact", "store_db", "default_buyer_email", "paybox_webhook_url"):
            if k in fields:
                val = str(fields.get(k) or "").strip()
                if k == "store_db" and not val:
                    continue
                ff_block[k] = val
        # 敏感配置：留空不覆盖既有值；如需清空可显式传 clear_<key>=True
        for sk in ("wxpusher_spt", "manage_password", "paybox_webhook_secret"):
            if fields.get(f"clear_{sk}"):
                ff_block.pop(sk, None)
            elif sk in fields:
                val = str(fields.get(sk) or "").strip()
                if val:
                    ff_block[sk] = val
        for k, lo, hi, default_val in (
            ("rate_limit_per_min", 2, 120, 20),
            ("lock_timeout_seconds", 15, 600, 60),
            ("shelf_low_stock_threshold", 0, 500, 3),
        ):
            if k in fields and fields.get(k) not in (None, ""):
                try:
                    val = int(fields[k])
                except (TypeError, ValueError):
                    val = default_val
                ff_block[k] = max(lo, min(hi, val))
        if "low_balance_threshold" in fields and fields.get("low_balance_threshold") not in (None, ""):
            try:
                bal_thr = float(fields["low_balance_threshold"])
            except (TypeError, ValueError):
                bal_thr = 30.0
            ff_block["low_balance_threshold"] = round(max(0.0, min(100000.0, bal_thr)), 2)
        if "autopilot_enabled" in fields:
            ff_block["autopilot_enabled"] = bool(fields["autopilot_enabled"])
        data["fulfillment"] = ff_block
        atomic_write_json(cfg_path, data)
        invalidate_config_cache()
    return str(cfg_path)
