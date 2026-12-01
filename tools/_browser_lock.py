# -*- coding: utf-8 -*-
"""跨线程/跨进程可重入 user_data_dir 独占锁，供浏览器工具模块独立复用。"""
from __future__ import annotations

import atexit
from contextlib import contextmanager
import hashlib
import json
import logging
import os
import tempfile
import threading
import time

if os.name == "nt":
    import msvcrt
else:
    import fcntl

logger = logging.getLogger("tools.browser_lock")

USER_DATA_LOCK_TIMEOUT_SEC = 300

_PROCESS_LOCK_REGISTRY_GUARD = threading.Lock()
_PROCESS_LOCKS_BY_KEY = {}


class UserDataDirLockTimeoutError(TimeoutError):
    """等待 user_data_dir 独占锁超时。"""


def _normalize_user_data_dir_key(user_data_dir):
    raw = str(user_data_dir or "").strip()
    norm_path = os.path.normcase(os.path.abspath(raw))
    digest = hashlib.sha256(norm_path.encode("utf-8", errors="ignore")).hexdigest()[:24]
    return norm_path, digest


def _try_os_lock_fd(fd):
    if os.name == "nt":
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_os_lock_fd(fd):
    if os.name == "nt":
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(fd, fcntl.LOCK_UN)


def _clean_stale_chromium_singleton(user_data_dir):
    """清理上次异常强退可能遗留的 SingletonLock / SingletonCookie / SingletonSocket 标记。"""
    if not user_data_dir or not os.path.isdir(user_data_dir):
        return
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        p = os.path.join(user_data_dir, name)
        if os.path.exists(p) or os.path.islink(p):
            try:
                os.remove(p)
            except Exception:
                pass


class _ReentrantUserDataLock:
    """
    单目录锁管理器：
    1. 进程内通过 RLock + 线程递归计数支持多线程排队与同线程重入；
    2. 跨进程通过 OS 内核级文件描述符锁 + 禁止句柄继承，保证异常退出立即释放锁。
    """

    def __init__(self, norm_path, digest):
        self.norm_path = norm_path
        self.digest = digest
        self.rlock = threading.RLock()
        self.owner_thread_id = None
        self.depth = 0
        self.fd = None
        lock_dir = os.path.join(tempfile.gettempdir(), "playwright_userdata_locks")
        os.makedirs(lock_dir, exist_ok=True)
        self.lock_file_path = os.path.join(lock_dir, f"ud_{digest}.lock")
        self.meta_file_path = os.path.join(lock_dir, f"ud_{digest}.meta.json")

    def _read_holder_meta(self):
        try:
            if os.path.exists(self.meta_file_path):
                with open(self.meta_file_path, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            pass
        return {}

    def _write_holder_meta(self):
        try:
            payload = {
                "pid": os.getpid(),
                "thread_id": threading.get_ident(),
                "user_data_dir": self.norm_path,
                "acquired_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "timestamp": time.time(),
            }
            with open(self.meta_file_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
        except Exception:
            pass

    def acquire(self, timeout=USER_DATA_LOCK_TIMEOUT_SEC):
        start_ts = time.monotonic()
        deadline = start_ts + max(0.0, float(timeout))
        tid = threading.get_ident()

        remaining = max(0.0, deadline - time.monotonic())
        if not self.rlock.acquire(timeout=remaining if timeout > 0 else -1):
            meta = self._read_holder_meta()
            raise UserDataDirLockTimeoutError(
                f"等待同进程线程释放 user_data_dir 超时({timeout}s) | 目录: <{self.norm_path}> | 占用信息: {meta}"
            )

        try:
            if self.depth > 0 and self.owner_thread_id == tid:
                self.depth += 1
                return

            last_log_ts = 0.0
            while True:
                fd = None
                try:
                    flags = os.O_CREAT | os.O_RDWR
                    if hasattr(os, "O_NOINHERIT"):
                        flags |= os.O_NOINHERIT
                    fd = os.open(self.lock_file_path, flags, 0o666)
                    try:
                        os.set_inheritable(fd, False)
                    except Exception:
                        pass

                    if os.fstat(fd).st_size == 0:
                        os.write(fd, b"L")

                    _try_os_lock_fd(fd)

                    self.fd = fd
                    self.owner_thread_id = tid
                    self.depth = 1
                    self._write_holder_meta()
                    _clean_stale_chromium_singleton(self.norm_path)
                    waited = time.monotonic() - start_ts
                    if waited >= 1.0:
                        logger.info(
                            f"[并发锁/Lock] 已成功获取 user_data_dir 独占锁 (等待了 {waited:.1f}s) "
                            f"| 目录: <{self.norm_path}> | PID: 【{os.getpid()}】"
                        )
                    return
                except (OSError, IOError):
                    if fd is not None:
                        try:
                            os.close(fd)
                        except Exception:
                            pass

                    now = time.monotonic()
                    if now >= deadline:
                        meta = self._read_holder_meta()
                        raise UserDataDirLockTimeoutError(
                            f"等待 user_data_dir 跨进程锁超时({timeout}s)，其它程序仍在占用该目录 "
                            f"| 目录: <{self.norm_path}> | 占用方详情: {meta}"
                        )

                    if now - last_log_ts >= 10.0:
                        last_log_ts = now
                        meta = self._read_holder_meta()
                        left_sec = int(max(0.0, deadline - now))
                        logger.warning(
                            f"[并发锁/Wait] user_data_dir 正在被其它程序使用，排队等待中... "
                            f"| 目录: <{self.norm_path}> | 占用PID: 【{meta.get('pid', '未知')}】 "
                            f"| 剩余最长等待: 【{left_sec}s】"
                        )
                    time.sleep(min(0.5, max(0.05, deadline - now)))
        except BaseException:
            self.rlock.release()
            raise

    def release(self):
        tid = threading.get_ident()
        if self.depth <= 0 or self.owner_thread_id != tid:
            return
        try:
            self.depth -= 1
            if self.depth == 0:
                self.owner_thread_id = None
                fd = self.fd
                self.fd = None
                if fd is not None:
                    try:
                        _unlock_os_lock_fd(fd)
                    except Exception:
                        pass
                    try:
                        os.close(fd)
                    except Exception:
                        pass
                try:
                    if os.path.exists(self.meta_file_path):
                        os.remove(self.meta_file_path)
                except Exception:
                    pass
        finally:
            try:
                self.rlock.release()
            except Exception:
                pass

    def force_release_on_exit(self):
        fd = self.fd
        self.fd = None
        self.depth = 0
        self.owner_thread_id = None
        if fd is not None:
            try:
                _unlock_os_lock_fd(fd)
            except Exception:
                pass
            try:
                os.close(fd)
            except Exception:
                pass


def _get_user_data_lock_obj(user_data_dir):
    norm_path, digest = _normalize_user_data_dir_key(user_data_dir)
    with _PROCESS_LOCK_REGISTRY_GUARD:
        lock_obj = _PROCESS_LOCKS_BY_KEY.get(norm_path)
        if lock_obj is None:
            lock_obj = _ReentrantUserDataLock(norm_path, digest)
            _PROCESS_LOCKS_BY_KEY[norm_path] = lock_obj
        return lock_obj


@contextmanager
def _user_data_dir_lock(user_data_dir, timeout=USER_DATA_LOCK_TIMEOUT_SEC):
    """可重入的 user_data_dir 独占锁上下文管理器。"""
    lock_obj = _get_user_data_lock_obj(user_data_dir)
    lock_obj.acquire(timeout=timeout)
    try:
        yield lock_obj
    finally:
        lock_obj.release()


def _cleanup_all_locks_at_exit():
    with _PROCESS_LOCK_REGISTRY_GUARD:
        locks = list(_PROCESS_LOCKS_BY_KEY.values())
    for lk in locks:
        try:
            lk.force_release_on_exit()
        except Exception:
            pass


atexit.register(_cleanup_all_locks_at_exit)
