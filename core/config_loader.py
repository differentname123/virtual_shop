# -*- coding: utf-8 -*-
"""统一配置与代理地址加载器（支持按 mtime+size 缓存与测试路径覆写）。"""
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


def resolve_config_path() -> Path:
    """按 VIRTUAL_SHOP_CONFIG_FILE -> WEB_CONFIG_FILE -> PROJECT_ROOT/config.local.json 解析配置文件路径。"""
    raw = (
        os.environ.get("VIRTUAL_SHOP_CONFIG_FILE")
        or os.environ.get("WEB_CONFIG_FILE")
        or ""
    ).strip()
    if raw:
        p = Path(raw).expanduser()
        return p if p.is_absolute() else (PROJECT_ROOT / p).resolve()
    return PROJECT_ROOT / "config.local.json"


def load_config_dict() -> Dict[str, Any]:
    """加载配置字典并按 (path, mtime_ns, size) 缓存；文件不存在或解析失败时返回空字典。"""
    cfg_path = resolve_config_path()
    try:
        st = cfg_path.stat()
    except OSError:
        return {}
    sig = (str(cfg_path), st.st_mtime_ns, st.st_size)
    with _CACHE_LOCK:
        if _CONFIG_CACHE["key"] == sig and isinstance(_CONFIG_CACHE["data"], dict):
            return dict(_CONFIG_CACHE["data"])
    try:
        loaded = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        data = loaded if isinstance(loaded, dict) else {}
    except Exception:
        return {}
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
    2. 其次读取配置项 "proxy_url"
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
