# -*- coding: utf-8 -*-
"""统一配置与代理地址加载器（优先读取根目录 settings.py 代码配置，兼容测试路径覆写与本地密钥文件）。"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from core.paths import PROJECT_ROOT

_CACHE_LOCK = threading.Lock()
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
