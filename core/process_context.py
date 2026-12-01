# -*- coding: utf-8 -*-
"""进程角色标识单一真源，用于多进程日志与统计文件物理隔离。"""
from __future__ import annotations

_PROCESS_ROLE: str = "app"


def set_process_role(role: str) -> None:
    """标记当前进程角色（如 'app' | 'web' | 'supply_worker'），用于跨进程快照隔离。"""
    global _PROCESS_ROLE
    clean = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in str(role or "").strip())
    if clean:
        _PROCESS_ROLE = clean[:32]


def get_process_role() -> str:
    """获取当前进程角色标识（单一真源）。"""
    return _PROCESS_ROLE
