# -*- coding: utf-8 -*-
"""可拔插网页工具箱独立模块（与主商店 gateway 物理隔离，禁止被 gateway 导入）。"""
from __future__ import annotations

from typing import Any

__all__ = ["ToolRegistry", "create_app"]


def __getattr__(name: str) -> Any:
    if name == "ToolRegistry":
        from tools.web_tools.registry import ToolRegistry

        return ToolRegistry
    if name == "create_app":
        from tools.web_tools.app import create_app

        return create_app
    raise AttributeError(f"module 'tools.web_tools' has no attribute {name!r}")
