# -*- coding: utf-8 -*-
"""Layer 1 适配器注册表与按源/按分组启停配置中心（支持 config.local.json 与环境变量覆写）。"""
from __future__ import annotations

import os
from typing import Any, Iterable, Optional

from core.config_loader import get_config, load_config_dict, resolve_config_path
from core.runtime_io import atomic_write_json
from supply.base import BaseSourceAdapter


class AdapterRegistry:
    """所有上游数据源适配器的集中注册与灵活筛选器。"""

    def __init__(self) -> None:
        self._adapters: dict[str, BaseSourceAdapter] = {}

    def register(self, adapter: BaseSourceAdapter) -> BaseSourceAdapter:
        sid = adapter.meta.source_id
        if sid in self._adapters:
            raise ValueError(f"重复注册 source_id: {sid}")
        self._adapters[sid] = adapter
        return adapter

    def get(self, source_id: str) -> Optional[BaseSourceAdapter]:
        return self._adapters.get(source_id)

    def all_adapters(self) -> list[BaseSourceAdapter]:
        return sorted(
            self._adapters.values(),
            key=lambda a: (a.meta.section, a.meta.source_id),
        )

    def source_config(self, adapter: BaseSourceAdapter) -> dict[str, Any]:
        """读取 config.local.json['supply']['sources'][source_id] 与环境变量覆写。"""
        supply_cfg = get_config("supply", {})
        sources_map = supply_cfg.get("sources", {}) if isinstance(supply_cfg, dict) else {}
        raw = sources_map.get(adapter.meta.source_id, {}) if isinstance(sources_map, dict) else {}
        cfg: dict[str, Any] = dict(raw) if isinstance(raw, dict) else {}

        prefix = f"VIRTUAL_SHOP_SUPPLY_{adapter.meta.source_id.upper()}_"
        for key, val in os.environ.items():
            if key.startswith(prefix):
                field_name = key[len(prefix) :].lower()
                if field_name == "enabled":
                    cfg["enabled"] = val.strip().lower() in ("1", "true", "yes", "on")
                elif val.strip():
                    cfg[field_name] = val.strip()

        if "enabled" not in cfg:
            cfg["enabled"] = adapter.meta.default_enabled
        else:
            cfg["enabled"] = bool(cfg["enabled"])
        return cfg

    def is_enabled(self, adapter: BaseSourceAdapter) -> bool:
        return bool(self.source_config(adapter).get("enabled", True))

    def select(
        self,
        *,
        sources: Optional[Iterable[str]] = None,
        sections: Optional[Iterable[int]] = None,
        exclude: Optional[Iterable[str]] = None,
        include_disabled: bool = False,
        compliance_zone: Optional[str] = None,
        value_tier: Optional[str] = None,
    ) -> list[BaseSourceAdapter]:
        """按 source_id、section、排除项、启停状态、合规域与选品价值分层筛选适配器列表。"""
        wanted_ids = {s.strip() for s in sources if s and s.strip()} if sources else None
        wanted_secs = {int(s) for s in sections} if sections else None
        excluded_ids = {s.strip() for s in exclude if s and s.strip()} if exclude else set()
        zone_filter = compliance_zone.strip() if compliance_zone else None
        tier_filter = value_tier.strip() if value_tier else None

        if wanted_ids:
            missing = sorted(wanted_ids - set(self._adapters.keys()))
            if missing:
                raise ValueError(f"未注册的数据源 source_id: {', '.join(missing)}")

        selected: list[BaseSourceAdapter] = []
        for adapter in self.all_adapters():
            sid = adapter.meta.source_id
            if wanted_ids is not None and sid not in wanted_ids:
                continue
            if wanted_secs is not None and adapter.meta.section not in wanted_secs:
                continue
            if sid in excluded_ids:
                continue
            if zone_filter and adapter.meta.compliance_zone != zone_filter:
                continue
            if tier_filter and tier_filter != "all" and adapter.meta.value_tier != tier_filter:
                continue
            # 若显式指定了 --sources，则允许直接调试该源；否则按启停与 --include-disabled 筛选
            if wanted_ids is None and not include_disabled and not self.is_enabled(adapter):
                continue
            selected.append(adapter)
        return selected


def set_source_enabled(source_id: str, enabled: bool) -> str:
    """在配置文件（默认 config.local.json）中安全启停指定数据源，返回写入的配置文件路径。"""
    cfg_path = resolve_config_path()
    data = load_config_dict()
    supply_block = data.get("supply")
    if not isinstance(supply_block, dict):
        supply_block = {}
    sources_block = supply_block.get("sources")
    if not isinstance(sources_block, dict):
        sources_block = {}
    entry = sources_block.get(source_id)
    if not isinstance(entry, dict):
        entry = {}
    entry["enabled"] = bool(enabled)
    sources_block[source_id] = entry
    supply_block["sources"] = sources_block
    data["supply"] = supply_block
    atomic_write_json(cfg_path, data)
    return str(cfg_path)
