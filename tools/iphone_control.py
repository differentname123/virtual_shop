# -*- coding: utf-8 -*-
"""单文件 iPhone 真机控制工具（打开网址、截图、点击、滑动、输入）。

特点：
- 单文件自包含，仅依赖 Python 标准库 + 本机已安装的 pymobiledevice3（无需额外 pip 安装）；
- 插上已信任且安装好 WebDriverAgentRunner 的 iPhone 后，运行即自动挂载镜像、拉起 WDA、转发端口；
- 退出时（含异常 / Ctrl+C）自动清理后台子进程，不留僵尸进程；
- 本地 WDA 请求强制绕过系统代理（Clash 等），截图默认保存在已 gitignore 的 runtime/iphone_screenshots/。

用法：
    1. 直接运行内置示例：
       python tools/iphone_control.py
    2. 命令行指定一个或多个网址依次访问并截图：
       python tools/iphone_control.py https://example.com https://www.baidu.com
    3. 在其他脚本中导入：
       from tools.iphone_control import IPhoneController
"""
from __future__ import annotations

import base64
import json
import re
import shutil
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SCREENSHOT_DIR = PROJECT_ROOT / "runtime" / "iphone_screenshots"
SAFARI_BUNDLE_ID = "com.apple.mobilesafari"
CHROME_BUNDLE_ID = "com.google.chrome.ios"

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


class IPhoneControlError(RuntimeError):
    """iPhone 控制或连接异常。"""


def _find_pymobiledevice3() -> str:
    """定位本机 pymobiledevice3 可执行文件。"""
    candidates = [
        shutil.which("pymobiledevice3"),
        str(Path(sys.executable).resolve().parent / "Scripts" / "pymobiledevice3.exe"),
        str(Path(sys.executable).resolve().parent / "pymobiledevice3.exe"),
        r"E:\install\conda\Scripts\pymobiledevice3.exe",
    ]
    for item in candidates:
        if item and Path(item).is_file():
            return item
    raise IPhoneControlError(
        "未找到 pymobiledevice3.exe，请确认 conda/Python 环境中已安装 pymobiledevice3。"
    )


def _run_json_cmd(cmd: list[str], timeout: float = 15.0) -> Any:
    """执行返回 JSON 的 CLI 命令并解析输出。"""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise IPhoneControlError(f"命令执行超时（{timeout}s）: {' '.join(cmd)}") from exc

    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise IPhoneControlError(f"命令失败 (code={proc.returncode}): {detail[:300]}")

    text = _ANSI_RE.sub("", proc.stdout or "").strip()
    start_candidates = [i for i in (text.find("["), text.find("{")) if i != -1]
    if not start_candidates:
        raise IPhoneControlError(f"命令未返回有效 JSON: {text[:200]}")
    start = min(start_candidates)
    end = max(text.rfind("]"), text.rfind("}"))
    if end < start:
        raise IPhoneControlError(f"命令 JSON 截断: {text[:200]}")
    return json.loads(text[start : end + 1])


class IPhoneController:
    """iPhone 真机控制器（支持 with 上下文自动启停 WDA）。"""

    def __init__(
        self,
        udid: str | None = None,
        port: int = 8100,
        timeout: float = 20.0,
        startup_timeout: float = 45.0,
        log_dir: Path = DEFAULT_SCREENSHOT_DIR,
    ) -> None:
        self.udid = udid
        self.port = port
        self.timeout = timeout
        self.startup_timeout = startup_timeout
        self.log_dir = Path(log_dir)
        self.base_url = f"http://127.0.0.1:{port}"
        self.session_id: str | None = None

        self._pym = _find_pymobiledevice3()
        # 本地回环地址必须绕过系统代理（防止 Clash 等劫持 127.0.0.1）
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._xcuitest_proc: subprocess.Popen[bytes] | None = None
        self._forward_proc: subprocess.Popen[bytes] | None = None
        self._log_handles: list[Any] = []
        self._window_size_cache: tuple[int, int] | None = None
        self._image_size_cache: tuple[int, int] | None = None

    # ------------------------------------------------------------------
    # 设备发现与生命周期管理
    # ------------------------------------------------------------------
    @classmethod
    def find_devices(cls) -> list[dict[str, Any]]:
        """返回当前通过 USB 连接的 iPhone 列表；未连接时返回空列表。"""
        pym = _find_pymobiledevice3()
        try:
            items = _run_json_cmd([pym, "usbmux", "list"], timeout=10.0)
        except IPhoneControlError:
            return []
        if not isinstance(items, list):
            return []
        return [
            d
            for d in items
            if isinstance(d, dict)
            and d.get("ConnectionType") == "USB"
            and d.get("UniqueDeviceID")
        ]

    def __enter__(self) -> IPhoneController:
        self.connect()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def connect(self) -> None:
        """连接手机并确保 WDA 就绪（若 8100 端口已有就绪 WDA 则直接复用）。"""
        if self._wda_ready():
            self._ensure_session()
            return

        devices = self.find_devices()
        if not devices:
            raise IPhoneControlError(
                "未检测到已通过 USB 连接的 iPhone。请检查数据线、已安装桌面版 iTunes 且手机已点“信任此电脑”。"
            )

        if self.udid:
            matched = [d for d in devices if d.get("UniqueDeviceID") == self.udid]
            if not matched:
                raise IPhoneControlError(f"未找到指定 UDID 的设备: {self.udid}")
            device = matched[0]
        else:
            device = devices[0]
            self.udid = str(device["UniqueDeviceID"])

        print(
            f"[iPhone] 已检测到设备: {device.get('DeviceName', 'iPhone')} "
            f"(iOS {device.get('ProductVersion', '?')}, UDID={self.udid})"
        )

        self._ensure_ddi_mounted(self.udid)
        bundle_id = self._find_wda_bundle_id(self.udid)
        print(f"[iPhone] 正在启动 WDA ({bundle_id}) 并转发端口 {self.port}...")

        self.log_dir.mkdir(parents=True, exist_ok=True)
        wda_log_path = self.log_dir / "_wda_runtime.log"
        # 写入独立日志文件而非管道，避免长跑时管道写满阻塞，也方便启动失败时查看报错
        log_fh = open(wda_log_path, "wb")
        self._log_handles.append(log_fh)

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self._xcuitest_proc = subprocess.Popen(
                [
                    self._pym,
                    "developer",
                    "dvt",
                    "xcuitest",
                    bundle_id,
                    "--udid",
                    self.udid,
                ],
                stdout=log_fh,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
            time.sleep(1.5)
            self._forward_proc = subprocess.Popen(
                [
                    self._pym,
                    "usbmux",
                    "forward",
                    str(self.port),
                    "8100",
                    "--udid",
                    self.udid,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )

            deadline = time.monotonic() + self.startup_timeout
            hint_printed = False
            start_ts = time.monotonic()
            while time.monotonic() < deadline:
                if self._xcuitest_proc.poll() is not None:
                    log_fh.flush()
                    tail = wda_log_path.read_text(encoding="utf-8", errors="replace")[-500:]
                    raise IPhoneControlError(
                        f"WDA 提前退出 (code={self._xcuitest_proc.returncode})，"
                        f"请检查手机是否已解锁或 7 天免费签名是否过期。\n{tail.strip()}"
                    )
                if self._wda_ready():
                    break
                if not hint_printed and time.monotonic() - start_ts >= 6.0:
                    hint_printed = True
                    print(
                        "[iPhone] 提示：若手机弹出「为“XCTest”输入 iPhone 密码 / Enable UI Automation」，"
                        "请在手机上输入一次锁屏密码..."
                    )
                time.sleep(0.5)
            else:
                raise IPhoneControlError(
                    f"等待 WDA 在 {self.base_url}/status 就绪超时（{self.startup_timeout}s）。"
                    "请检查手机是否弹出「为“XCTest”输入 iPhone 密码 (Enable UI Automation)」等待输入，"
                    "或 7 天免费签名是否已过期。"
                )

            self._ensure_session()
            if self.is_locked():
                print("[iPhone] 警告：手机当前处于锁屏状态，请先解锁屏幕再执行点击/浏览操作。")
            else:
                print(f"[iPhone] WDA 已就绪 ({self.base_url})")
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        """关闭 WDA 会话并确定性回收所有子进程与文件句柄。"""
        if self.session_id:
            try:
                self._request("DELETE", f"/session/{self.session_id}", timeout=3.0)
            except Exception:
                pass
            finally:
                self.session_id = None

        for proc in (self._forward_proc, self._xcuitest_proc):
            if proc is not None and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=3.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        self._forward_proc = None
        self._xcuitest_proc = None

        for fh in self._log_handles:
            try:
                fh.close()
            except Exception:
                pass
        self._log_handles.clear()

    def _ensure_ddi_mounted(self, udid: str) -> None:
        """确保 iOS 开发者磁盘镜像已挂载；未挂载时自动执行 auto-mount。"""
        mounted = _run_json_cmd([self._pym, "mounter", "list", "--udid", udid], timeout=12.0)
        if isinstance(mounted, list) and any(
            isinstance(item, dict) and item.get("IsMounted") for item in mounted
        ):
            return
        print("[iPhone] 正在自动挂载 iOS 开发者镜像...")
        proc = subprocess.run(
            [self._pym, "mounter", "auto-mount", "--udid", udid],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60.0,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise IPhoneControlError(f"开发者镜像自动挂载失败: {detail[:300]}")

    def _find_wda_bundle_id(self, udid: str) -> str:
        """从手机已安装的用户 App 中自动查找 WebDriverAgentRunner 的 Bundle ID。"""
        apps = _run_json_cmd(
            [self._pym, "apps", "list", "-t", "User", "--udid", udid],
            timeout=15.0,
        )
        if isinstance(apps, dict):
            for bundle_id in apps:
                if "WebDriverAgentRunner" in bundle_id:
                    return str(bundle_id)
        raise IPhoneControlError(
            "手机上未找到 WebDriverAgentRunner 应用，请先用 Sideloadly 签名安装 WDA。"
        )

    # ------------------------------------------------------------------
    # WDA HTTP 通信底层
    # ------------------------------------------------------------------
    def _wda_ready(self) -> bool:
        try:
            data = self._request("GET", "/status", timeout=2.0)
            val = data.get("value", {})
            return isinstance(val, dict) and val.get("state") == "success"
        except Exception:
            return False

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=timeout or self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise IPhoneControlError(
                f"WDA HTTP {exc.code} ({method} {path}): {err_body[:300]}"
            ) from exc
        except Exception as exc:
            raise IPhoneControlError(f"无法连接 WDA ({method} {path}): {exc}") from exc

        data = json.loads(raw)
        val = data.get("value")
        if isinstance(val, dict) and val.get("error"):
            raise IPhoneControlError(
                f"WDA 错误 ({val.get('error')}): {val.get('message', '')}"
            )
        return data

    def _ensure_session(self, force_new: bool = False) -> str:
        if self.session_id and not force_new:
            return self.session_id
        data = self._request(
            "POST",
            "/session",
            {"capabilities": {"alwaysMatch": {}, "firstMatch": [{}]}},
        )
        sid = data.get("sessionId") or (
            data["value"].get("sessionId") if isinstance(data.get("value"), dict) else None
        )
        if not sid:
            raise IPhoneControlError(f"创建 WDA 会话失败: {data}")
        self.session_id = str(sid)
        return self.session_id

    def _with_session(self, fn: Any) -> Any:
        sid = self._ensure_session()
        try:
            return fn(sid)
        except IPhoneControlError as exc:
            msg = str(exc).lower()
            if "invalid session" in msg or "session does not exist" in msg:
                sid = self._ensure_session(force_new=True)
                return fn(sid)
            raise

    # ------------------------------------------------------------------
    # 核心真机操作 API
    # ------------------------------------------------------------------
    def is_locked(self) -> bool:
        """检查手机是否处于锁屏状态。"""
        data = self._with_session(lambda sid: self._request("GET", "/wda/locked"))
        return bool(data.get("value"))

    def window_size(self) -> tuple[int, int]:
        """获取手机逻辑屏幕尺寸（如 iPhone 12 mini 为 375 x 812）。"""
        if self._window_size_cache is None:
            data = self._with_session(
                lambda sid: self._request("GET", f"/session/{sid}/window/size")
            )
            val = data.get("value", data)
            self._window_size_cache = (int(val["width"]), int(val["height"]))
        return self._window_size_cache

    def open_url(
        self,
        url: str,
        wait: float = 3.0,
        bundle_id: str | None = SAFARI_BUNDLE_ID,
    ) -> str:
        """使用手机浏览器打开指定网址（默认 Safari，可传入 CHROME_BUNDLE_ID 或 None）。"""
        target = url.strip()
        if "://" not in target:
            target = f"https://{target}"
        payload: dict[str, Any] = {"url": target}
        if bundle_id:
            payload["bundleId"] = bundle_id
        self._with_session(
            lambda sid: self._request("POST", f"/session/{sid}/url", payload)
        )
        if wait > 0:
            time.sleep(wait)
        return target

    def screenshot_bytes(self) -> bytes:
        """截取当前手机屏幕并直接返回 PNG 原始字节（不落盘），同时缓存截图分辨率。"""
        data = self._request("GET", "/screenshot")
        b64 = data.get("value")
        if not isinstance(b64, str) or not b64:
            raise IPhoneControlError("WDA 截图返回为空")
        raw = base64.b64decode(b64)

        # 直接从 PNG IHDR 头读取宽高（第 16~24 字节），零外部依赖
        if raw[:8] == b"\x89PNG\r\n\x1a\n" and len(raw) >= 24:
            img_w, img_h = struct.unpack(">II", raw[16:24])
            self._image_size_cache = (int(img_w), int(img_h))
        return raw

    def screenshot(self, save_path: str | Path) -> Path:
        """截取当前手机屏幕并保存为 PNG 文件，同时记录截图分辨率供 tap_pixel 换算。"""
        raw = self.screenshot_bytes()

        out = Path(save_path)
        if not out.is_absolute():
            out = DEFAULT_SCREENSHOT_DIR / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(raw)
        return out

    def _touch(self, steps: list[dict[str, Any]]) -> None:
        body = {
            "actions": [
                {
                    "type": "pointer",
                    "id": "finger1",
                    "parameters": {"pointerType": "touch"},
                    "actions": steps,
                }
            ]
        }
        self._with_session(
            lambda sid: self._request("POST", f"/session/{sid}/actions", body)
        )

    def tap(self, x: float, y: float, wait: float = 0.5) -> None:
        """按逻辑点坐标点击（例如 375x812 坐标系）。"""
        px, py = round(float(x), 2), round(float(y), 2)
        self._touch(
            [
                {"type": "pointerMove", "duration": 0, "x": px, "y": py},
                {"type": "pointerDown", "button": 0},
                {"type": "pause", "duration": 50},
                {"type": "pointerUp", "button": 0},
            ]
        )
        if wait > 0:
            time.sleep(wait)

    def tap_pixel(self, px: float, py: float, wait: float = 0.5) -> tuple[float, float]:
        """按截图实际像素坐标点击（直接用看图软件量出的 x, y 即可）。"""
        win_w, win_h = self.window_size()
        if self._image_size_cache is None:
            # 尚未截过图时先静默获取一次分辨率
            data = self._request("GET", "/screenshot")
            raw = base64.b64decode(data["value"])
            if len(raw) >= 24:
                self._image_size_cache = struct.unpack(">II", raw[16:24])
        if self._image_size_cache is None:
            raise IPhoneControlError("无法获取截图分辨率，请先调用 screenshot()")
        img_w, img_h = self._image_size_cache
        lx = float(px) * win_w / img_w
        ly = float(py) * win_h / img_h
        self.tap(lx, ly, wait=wait)
        return round(lx, 1), round(ly, 1)

    def tap_ratio(self, rx: float, ry: float, wait: float = 0.5) -> tuple[float, float]:
        """按屏幕宽高比例点击（rx、ry 范围 0.0 ~ 1.0，例如 (0.5, 0.5) 为正中央）。"""
        win_w, win_h = self.window_size()
        lx, ly = float(rx) * win_w, float(ry) * win_h
        self.tap(lx, ly, wait=wait)
        return round(lx, 1), round(ly, 1)

    def swipe(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        duration_ms: int = 400,
        wait: float = 0.5,
    ) -> None:
        """按逻辑点坐标从 (x1, y1) 滑动到 (x2, y2)。"""
        self._touch(
            [
                {"type": "pointerMove", "duration": 0, "x": round(x1, 2), "y": round(y1, 2)},
                {"type": "pointerDown", "button": 0},
                {
                    "type": "pointerMove",
                    "duration": int(duration_ms),
                    "x": round(x2, 2),
                    "y": round(y2, 2),
                },
                {"type": "pointerUp", "button": 0},
            ]
        )
        if wait > 0:
            time.sleep(wait)

    def type_text(self, text: str) -> None:
        """向当前已聚焦的输入框输入文本。"""
        self._with_session(
            lambda sid: self._request(
                "POST", f"/session/{sid}/wda/keys", {"value": list(text)}
            )
        )

    def source(self) -> str:
        """获取当前界面的可访问性树 XML（WDA page source），用于精确定位页面文字与按钮。"""
        data = self._with_session(
            lambda sid: self._request("GET", f"/session/{sid}/source")
        )
        val = data.get("value")
        if not isinstance(val, str) or not val.strip():
            raise IPhoneControlError("WDA 页面源码返回为空")
        return val


    def launch_app(self, bundle_id: str, wait: float = 1.0) -> None:
        """启动或切回指定 App（如 Safari / Chrome）。"""
        self._with_session(
            lambda sid: self._request(
                "POST", f"/session/{sid}/wda/apps/launch", {"bundleId": bundle_id}
            )
        )
        if wait > 0:
            time.sleep(wait)


    def press_home(self) -> None:
        """返回手机主屏幕。"""
        self._with_session(
            lambda sid: self._request(
                "POST", f"/session/{sid}/wda/pressButton", {"name": "home"}
            )
        )


# ======================================================================
# 示例入口：插上手机直接运行即可体验“访问网址 -> 截图 -> 点击 -> 下一网址”
# ======================================================================
def run_demo(urls: list[str] | None = None) -> None:
    devices = IPhoneController.find_devices()
    if not devices:
        print("当前未检测到 USB 连接的 iPhone，已跳过手机控制。")
        return

    with IPhoneController() as phone:
        # 命令行传入了网址时，依次打开并截图
        if urls:
            for idx, url in enumerate(urls, start=1):
                opened = phone.open_url(url, wait=3.5)
                shot = phone.screenshot(f"url_{idx}.png")
                print(f"[{idx}] 已访问 {opened} -> 截图已保存: {shot}")
            return

        # 默认演示流程：网址 1 -> 截图 -> 点击示例位置 -> 截图 -> 网址 2 -> 截图
        url_1 = "https://example.com"
        print(f"1) Safari 打开: {url_1}")
        phone.open_url(url_1, wait=3.5)
        shot_1 = phone.screenshot("demo_1_open.png")
        print(f"   截图 1 已保存: {shot_1} (分辨率={phone._image_size_cache})")

        # 2) 按截图位置点击（实际使用时可用画图/看图软件量出像素后改用 phone.tap_pixel(px, py)）
        print("2) 点击页面上的链接位置（演示按比例点击，后续可改 tap_pixel）")
        phone.tap_ratio(0.25, 0.35, wait=2.5)
        shot_2 = phone.screenshot("demo_2_after_tap.png")
        print(f"   截图 2 已保存: {shot_2}")

        # 3) 继续访问下一个链接并截图
        url_2 = "https://httpbin.org/get"
        print(f"3) Safari 打开下一个网址: {url_2}")
        phone.open_url(url_2, wait=3.5)
        shot_3 = phone.screenshot("demo_3_next_url.png")
        print(f"   截图 3 已保存: {shot_3}")

    print("全部演示步骤完成！")


if __name__ == "__main__":
    cli_urls = ["https://g.co/verify/bURbKVML"]
    run_demo(cli_urls or None)
