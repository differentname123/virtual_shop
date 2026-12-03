# -*- coding: utf-8 -*-
"""统一跨平台日志设施；仅在显式配置时创建文件，严格尊重无盘测试模式。"""
from __future__ import annotations

import logging
import os
import re
import sys
import threading
import time
from logging.handlers import RotatingFileHandler, TimedRotatingFileHandler
from pathlib import Path
from typing import Optional

from core.paths import DEFAULT_LOG_DIR, resolve_cross_platform_path

_LOCK = threading.RLock()

_SENSITIVE_EXC_PATTERN = re.compile(
    r"(https?://\S+|(?:app_?key|secret|sign|token|auth_token|access_token|password)\s*[=:]\s*[^\s,&;]+)",
    re.IGNORECASE,
)


class _WindowsSafeRolloverMixin:
    """Windows 下多进程或文件被占用时安全跳过本次滚动，避免抛 PermissionError 中断业务。"""

    def doRollover(self):
        try:
            super().doRollover()  # type: ignore[misc]
        except PermissionError:
            if getattr(self, "stream", None) is None:
                self.stream = self._open()  # type: ignore[attr-defined]
            if hasattr(self, "computeRollover") and hasattr(self, "rolloverAt"):
                self.rolloverAt = self.computeRollover(int(time.time()))  # type: ignore[attr-defined]


class WindowsSafeRotatingFileHandler(_WindowsSafeRolloverMixin, RotatingFileHandler):
    """Windows 下按体积滚动的安全文件日志处理器。"""


class WindowsSafeTimedRotatingFileHandler(_WindowsSafeRolloverMixin, TimedRotatingFileHandler):
    """Windows 下按时间滚动的安全文件日志处理器。"""


def is_file_logging_disabled() -> bool:
    """当环境设置 VIRTUAL_SHOP_LOG_DIR='-' 或 WEB_LOG_DIR='-' 时禁止创建日志文件。"""
    return (
        os.environ.get("VIRTUAL_SHOP_LOG_DIR", "").strip() == "-"
        or os.environ.get("WEB_LOG_DIR", "").strip() == "-"
    )


def format_exc_summary(exc: BaseException, *, include_message: bool = True, max_len: int = 160) -> str:
    """将异常浓缩为脱敏的单行摘要，防止签名 URL 或敏感凭据泄露到日志中。"""
    exc_type = type(exc).__name__
    if not include_message:
        return exc_type
    raw_msg = str(exc or "").strip().replace("\r", " ").replace("\n", " ")
    if not raw_msg:
        return exc_type
    clean_msg = _SENSITIVE_EXC_PATTERN.sub("[REDACTED]", raw_msg)
    if len(clean_msg) > max_len:
        clean_msg = clean_msg[:max_len] + "..."
    return f"{exc_type}: {clean_msg}"


def configure_console_encoding() -> None:
    """Windows 重定向输出统一使用 UTF-8，避免终端日志乱码。"""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="backslashreplace")
            except Exception:
                pass


def configure_named_logger(
    name: str,
    *,
    log_path: Optional[Path | str] = None,
    max_bytes: int = 10 * 1024 * 1024,
    backup_count: int = 3,
    level: int = logging.INFO,
    fmt: str = "%(asctime)s [%(levelname)s] %(message)s",
    datefmt: str = "%Y-%m-%d %H:%M:%S",
    stream_level: Optional[int] = None,
    timed_midnight: bool = False,
    timed_backup_count: int = 7,
) -> logging.Logger:
    """幂等配置独立命名日志器，严格尊重无盘禁用策略。"""
    target_logger = logging.getLogger(name)
    resolved_path = None if (log_path is None or is_file_logging_disabled()) else Path(log_path)
    sig = (resolved_path, level, fmt, datefmt, timed_midnight, max_bytes, backup_count, stream_level)
    with _LOCK:
        owned = [h for h in target_logger.handlers if getattr(h, "_named_logger_handler", False)]
        if getattr(target_logger, "_named_logger_sig", None) == sig and owned:
            return target_logger
        for h in owned:
            target_logger.removeHandler(h)
            try:
                h.close()
            except Exception:
                pass
        formatter = logging.Formatter(fmt, datefmt=datefmt)
        handlers = []
        sh = logging.StreamHandler(sys.stdout)
        if stream_level is not None:
            sh.setLevel(stream_level)
        handlers.append(sh)
        if resolved_path is not None:
            resolved_path.parent.mkdir(parents=True, exist_ok=True)
            if timed_midnight:
                fh = WindowsSafeTimedRotatingFileHandler(
                    resolved_path,
                    when="midnight",
                    backupCount=timed_backup_count,
                    encoding="utf-8",
                    delay=True,
                )
            else:
                fh = WindowsSafeRotatingFileHandler(
                    resolved_path,
                    maxBytes=max_bytes,
                    backupCount=backup_count,
                    encoding="utf-8",
                    delay=True,
                )
            handlers.append(fh)
        for h in handlers:
            h._named_logger_handler = True
            h.setFormatter(formatter)
            target_logger.addHandler(h)
        target_logger.setLevel(level)
        target_logger.propagate = False
        target_logger._named_logger_sig = sig
        return target_logger


def setup_logger(log_dir: Optional[str] = None, app_name: str = "virtual_shop") -> logging.Logger:
    """初始化独立命名日志器（供工具及各服务模块统一调用）。"""
    clean_name = str(app_name or "").strip() or "virtual_shop"
    resolved_dir = resolve_cross_platform_path(log_dir, DEFAULT_LOG_DIR)
    return configure_named_logger(
        clean_name,
        log_path=Path(resolved_dir) / f"{clean_name}.log",
        level=logging.INFO,
        max_bytes=10 * 1024 * 1024,
        backup_count=5,
    )
