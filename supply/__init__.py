# -*- coding: utf-8 -*-
"""Layer 1 (BLUEPRINT.md): 供给采集与事实归一化层（多源适配器、统一 MongoDB 仓储与实证报告）。"""
from supply.adapters import build_default_registry
from supply.registry import AdapterRegistry
from supply.schema import FetchStatus, SourceFetchResult, SourceMeta, SourceStatusRecord, SupplyOffer
from supply.store import SupplyStore, SupplyStoreError

__all__ = [
    "AdapterRegistry",
    "FetchStatus",
    "SourceFetchResult",
    "SourceMeta",
    "SourceStatusRecord",
    "SupplyOffer",
    "SupplyStore",
    "SupplyStoreError",
    "build_default_registry",
]
