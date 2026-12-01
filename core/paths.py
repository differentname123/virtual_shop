# -*- coding: utf-8 -*-
"""仓库路径单一真源（SSOT）与跨平台路径解析；导入时不创建任何运行期目录。"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, Union

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROMPT_DIR = PROJECT_ROOT / "prompts"
DEFAULT_LOG_DIR = PROJECT_ROOT / "logs"
DEFAULT_RUNTIME_DIR = DEFAULT_LOG_DIR / "runtime"
DEFAULT_SESSION_ROOT = PROJECT_ROOT / "browser_sessions"


def resolve_cross_platform_path(raw_path: Optional[str], fallback_path: Union[str, Path]) -> str:
    """
    将可能带有 Windows 盘符的配置路径安全解析为当前操作系统可用的路径。
    - 若在 Windows 上且对应盘符存在，保留原路径；
    - 若在 Linux/macOS 或目标盘符不存在，则回退到 fallback_path；
    - 若为相对路径，基于 PROJECT_ROOT 解析。
    """
    fallback_str = str(fallback_path)
    if not raw_path or not str(raw_path).strip():
        return fallback_str

    raw_str = str(raw_path).strip()
    is_win_drive = len(raw_str) >= 2 and raw_str[0].isalpha() and raw_str[1] == ":"
    if is_win_drive:
        if os.name == "nt":
            drive_root = raw_str[:2] + "\\"
            if os.path.exists(drive_root):
                return raw_str
        return fallback_str

    p = Path(os.path.expanduser(raw_str))
    if not p.is_absolute():
        p = (PROJECT_ROOT / p).resolve()
    return str(p)
