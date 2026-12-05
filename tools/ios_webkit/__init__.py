# -*- coding: utf-8 -*-
"""Windows Playwright WebKit iPhone 模拟访问与自动点击工具（独立隔离工具区）。"""
from __future__ import annotations

from tools.ios_webkit.runner import (
    DEFAULT_IOS_USER_DATA_DIR,
    DEFAULT_REALISTIC_IOS_UA,
    VALID_ENGINES,
    IOSClickConfig,
    IOSClickResult,
    IOSWebKitRunner,
    check_proxy_reachable,
    default_session_dir_for_engine,
    list_iphone_devices,
    normalize_nav_url,
    open_interactive_browser,
    run_ios_visit_and_click,
    run_self_test,
)

__all__ = [
    "DEFAULT_IOS_USER_DATA_DIR",
    "DEFAULT_REALISTIC_IOS_UA",
    "VALID_ENGINES",
    "IOSClickConfig",
    "IOSClickResult",
    "IOSWebKitRunner",
    "check_proxy_reachable",
    "default_session_dir_for_engine",
    "list_iphone_devices",
    "normalize_nav_url",
    "open_interactive_browser",
    "run_ios_visit_and_click",
    "run_self_test",
]
