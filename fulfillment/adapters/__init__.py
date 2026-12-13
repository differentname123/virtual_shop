# -*- coding: utf-8 -*-
"""上游适配器统一注册表：新增任意外部平台只需 1 个适配器文件 + 在此处注册 1 行。"""
from __future__ import annotations

from typing import Any, Optional, Type

from fulfillment.adapters.acg_faka import AcgFakaUpstreamAdapter
from fulfillment.adapters.base import UpstreamAdapter
from fulfillment.adapters.dujiao_next import DujiaoNextUpstreamAdapter
from fulfillment.adapters.faka_16688 import Faka16688UpstreamAdapter
from fulfillment.adapters.ldxp import LdxpUpstreamAdapter
from fulfillment.adapters.local_stock import LocalInventoryAdapter

ADAPTER_REGISTRY: dict[str, Type[UpstreamAdapter]] = {
    LocalInventoryAdapter.adapter_type: LocalInventoryAdapter,
    DujiaoNextUpstreamAdapter.adapter_type: DujiaoNextUpstreamAdapter,
    AcgFakaUpstreamAdapter.adapter_type: AcgFakaUpstreamAdapter,
    Faka16688UpstreamAdapter.adapter_type: Faka16688UpstreamAdapter,
    LdxpUpstreamAdapter.adapter_type: LdxpUpstreamAdapter,
}


def register_adapter(adapter_cls: Type[UpstreamAdapter]) -> None:
    """动态注册自定义上游适配器（便于未来扩展或测试注入）。"""
    key = str(adapter_cls.adapter_type or "").strip()
    if not key:
        raise ValueError("adapter_type 不能为空")
    ADAPTER_REGISTRY[key] = adapter_cls


def create_adapter(
    adapter_type: str,
    *,
    upstream_id: str = "",
    config: Optional[dict[str, Any]] = None,
    store: Any = None,
) -> UpstreamAdapter:
    """按 adapter_type 构造统一适配器实例，未知类型显式报错（Fail-Closed）。"""
    key = str(adapter_type or "").strip()
    cls = ADAPTER_REGISTRY.get(key)
    if cls is None:
        raise ValueError(f"未注册的上游适配器类型: {key!r}，当前支持: {sorted(ADAPTER_REGISTRY.keys())}")
    return cls(upstream_id=upstream_id, config=config, store=store)


def list_adapter_metadata() -> list[dict[str, Any]]:
    """返回所有已注册适配器的能力元数据列表。"""
    return [cls.metadata() for cls in ADAPTER_REGISTRY.values()]
