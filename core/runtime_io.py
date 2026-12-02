# -*- coding: utf-8 -*-
"""统一运行时文件 I/O、原子持久化、有界 JSONL 日志与提示词热加载缓存。"""
from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Tuple

if os.name == "nt":
    import msvcrt
else:
    import fcntl

_PROMPT_CACHE_LOCK = threading.Lock()
_JSONL_LOCK = threading.Lock()
# path_str -> (mtime_ns, size, content)
_PROMPT_CACHE: Dict[str, Tuple[int, int, str]] = {}


class SyncLockBusyError(RuntimeError):
    """跨进程非阻塞文件锁已被另一进程持有时抛出。"""


def atomic_write_text(
    path: Path | str,
    text: str,
    *,
    encoding: str = "utf-8",
    fsync: bool = False,
    retries: int = 5,
) -> None:
    """原子写入文本文件：同目录临时文件 + 可选 fsync + Windows 并发替换退避重试。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{target.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with tmp.open("w", encoding=encoding, newline="\n") as fh:
            fh.write(text)
            if fsync:
                fh.flush()
                os.fsync(fh.fileno())
        attempts = max(1, int(retries))
        for attempt in range(attempts):
            try:
                os.replace(tmp, target)
                return
            except PermissionError:
                if attempt >= attempts - 1:
                    raise
                time.sleep(0.03 * (attempt + 1))
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def atomic_write_json(
    path: Path | str,
    data: Any,
    *,
    fsync: bool = False,
    retries: int = 5,
    indent: Optional[int] = 2,
) -> None:
    """原子写入 JSON 文件（复用 atomic_write_text 单一真源）。"""
    payload = json.dumps(data, ensure_ascii=False, indent=indent)
    atomic_write_text(path, payload, encoding="utf-8", fsync=fsync, retries=retries)


class CrossProcessFileLock:
    """跨平台（Windows msvcrt / POSIX fcntl）内核级文件锁，防止多进程并发冲突。"""

    def __init__(self, path: Path | str, *, blocking: bool = False) -> None:
        self.path = Path(path)
        self._blocking = blocking
        self._fd: Optional[int] = None

    def acquire(self, *, blocking: Optional[bool] = None) -> bool:
        """获取文件锁；非阻塞模式下若锁已被占用则返回 False。"""
        if self._fd is not None:
            return True
        use_blocking = self._blocking if blocking is None else bool(blocking)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOINHERIT", 0)
        fd = os.open(self.path, flags, 0o666)
        try:
            try:
                os.set_inheritable(fd, False)
            except Exception:
                pass
            if os.fstat(fd).st_size == 0:
                os.write(fd, b"L")
            while True:
                try:
                    if os.name == "nt":
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_LOCK if use_blocking else msvcrt.LK_NBLCK, 1)
                    else:
                        fcntl.flock(fd, fcntl.LOCK_EX if use_blocking else (fcntl.LOCK_EX | fcntl.LOCK_NB))
                    self._fd = fd
                    return True
                except OSError:
                    if not use_blocking:
                        os.close(fd)
                        return False
                    time.sleep(0.05)
        except BaseException:
            if self._fd is None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            raise

    def release(self) -> None:
        """确定性解锁并关闭文件描述符。"""
        fd = self._fd
        self._fd = None
        if fd is None:
            return
        try:
            if os.name == "nt":
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                os.close(fd)
            except OSError:
                pass

    def __enter__(self) -> "CrossProcessFileLock":
        if not self.acquire():
            raise SyncLockBusyError(f"同步锁已被另一进程持有: {self.path}")
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()


def append_bounded_jsonl(
    path: Path | str,
    lines: Iterable[str],
    *,
    max_bytes: int = 10 * 1024 * 1024,
    backup_count: int = 0,
) -> None:
    """线程安全且受磁盘容量上限约束地追加 JSONL；支持 .1/.2 滚动备份或就地折半截断。"""
    items = [line if line.endswith("\n") else f"{line}\n" for line in lines if line]
    if not items:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(items)
    encoded_len = len(payload.encode("utf-8", errors="ignore"))
    with _JSONL_LOCK:
        if backup_count > 0 and max_bytes > 0 and target.exists():
            try:
                cur_size = target.stat().st_size
                if cur_size + encoded_len > max_bytes:
                    for idx in range(int(backup_count), 0, -1):
                        src = target if idx == 1 else Path(f"{target}.{idx - 1}")
                        dst = Path(f"{target}.{idx}")
                        if src.exists():
                            try:
                                if dst.exists():
                                    dst.unlink()
                                os.replace(src, dst)
                            except OSError:
                                pass
            except OSError:
                pass
        with target.open("a", encoding="utf-8") as fh:
            fh.write(payload)
        if backup_count > 0 or max_bytes <= 0:
            return
        try:
            size = target.stat().st_size
            if size <= max_bytes:
                return
            keep_bytes = max(1024, max_bytes // 2)
            with target.open("rb") as rf:
                rf.seek(max(0, size - keep_bytes))
                raw = rf.read()
            nl = raw.find(b"\n")
            trimmed = raw[nl + 1 :] if nl >= 0 else raw
            tmp = target.parent / f".{target.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
            try:
                with tmp.open("wb") as wf:
                    wf.write(trimmed)
                os.replace(tmp, target)
            finally:
                if tmp.exists():
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
        except OSError:
            pass


def should_write_runtime_artifact(path: Path | str, protected_dir: Path | str) -> bool:
    """测试/无盘模式（VIRTUAL_SHOP_LOG_DIR='-' 或 WEB_LOG_DIR='-'）下保护默认日志目录不被污染。"""
    if (
        os.environ.get("VIRTUAL_SHOP_LOG_DIR", "").strip() != "-"
        and os.environ.get("WEB_LOG_DIR", "").strip() != "-"
    ):
        return True
    try:
        target = Path(path).resolve()
        base = Path(protected_dir).resolve()
        return target != base and base not in target.parents
    except OSError:
        return False


def load_prompt_cached(path: Path | str, *, encoding: str = "utf-8") -> str:
    """按文件 mtime_ns + size 自动热更新的线程安全提示词加载器。"""
    p = Path(path)
    key = str(p)
    stat = p.stat()
    sig = (int(stat.st_mtime_ns), int(stat.st_size))
    with _PROMPT_CACHE_LOCK:
        cached = _PROMPT_CACHE.get(key)
        if cached is not None and cached[:2] == sig:
            return cached[2]
    text = p.read_text(encoding=encoding)
    with _PROMPT_CACHE_LOCK:
        _PROMPT_CACHE[key] = (sig[0], sig[1], text)
    return text
