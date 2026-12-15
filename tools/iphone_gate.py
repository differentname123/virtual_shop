# -*- coding: utf-8 -*-
"""iPhone 过闸：打开一条验证链接 -> 等页面稳定 -> 点一次蓝色「继续」-> 停在「确定」/「二选一」前。

就一个函数::

    out = pass_gate("https://g.co/verify/xxx", out_dir=Path("runtime/demo"))
    out["ok"], out["code"], out["reason"], out["shots"]

判定只用两条，都是真机实测逼出来的：
1. 文案与矩形来自 WDA 可访问性树 —— 能把「点按即可继续」这个标题（StaticText）和「继续」按钮
   （Button）分开，OCR 做不到这一点；
2. “蓝不蓝”用截图取色统计 —— 能把蓝底实心按钮和白底蓝字链接分开，元素树单独做不到。

约定：最后一页的「确定」只截图不点；「是，继续 / 不允许」二选一默认也不点，
传 ``confirm_choice=True`` 才会点肯定项。
"""
from __future__ import annotations

import hashlib
import io
import re
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from PIL import Image

from tools.iphone_control import IPhoneControlError, IPhoneController

#: 触发“点它继续”的文案
POSITIVE = ("继续", "continue")
#: 终点“确定”的文案（只截图，不点）
CONFIRM = ("确定", "确认", "ok", "okay")
#: 否定项文案（任何情况下都不点它）
NEGATIVE = ("不允许", "不继续", "取消", "拒绝", "no", "don't", "do not", "deny", "cancel")
#: 网页内部报错的文案（链接失效 / 被风控 / 服务端出错）
ERROR_TEXT = ("出了点问题", "请重试", "无法打开", "something went wrong", "there was a problem")

#: 判定“蓝色实心按钮”的阈值：真机上蓝底胶囊 ≈0.99，白底蓝字 ≈0.20
BLUE_RATIO_MIN = 0.35

_TAG_RE = re.compile(r"<XCUIElementType(\w+)((?:\s+[^<>]*?)?)/?>")
_ATTR_RE = re.compile(r'([A-Za-z]+)="([^"]*)"')
_KIND_INTERACTIVE = ("button", "link", "cell", "switch")


# ==============================================================================
# 页面结构
# ==============================================================================
@dataclass(frozen=True)
class Item:
    """页面上的一个元素（按钮 / 链接 / 文字），坐标是逻辑点，可直接喂给 tap。"""

    kind: str
    text: str
    rect: tuple[int, int, int, int]
    blue: float = 0.0

    @property
    def interactive(self) -> bool:
        return self.kind in _KIND_INTERACTIVE

    @property
    def center(self) -> tuple[int, int]:
        x, y, w, h = self.rect
        return (x + w // 2, y + h // 2)

    @property
    def area(self) -> int:
        return max(0, self.rect[2]) * max(0, self.rect[3])


@dataclass
class PageView:
    """一次观测的结论：这是什么页面、该点哪里、哪些不能点。"""

    page: str                      # gate / confirm / choice / error / unknown
    items: list[Item] = field(default_factory=list)
    positive: Item | None = None    # 闸门里值得点的那个“继续”
    confirm: Item | None = None     # “确定”（只截图）
    choice_yes: Item | None = None  # 二选一的肯定项
    choice_no: Item | None = None   # 二选一的否定项
    bundle: str = ""
    address: str = ""
    digest: str = ""

    @property
    def texts(self) -> list[str]:
        return [item.text for item in self.items if not item.interactive and item.text]


def _hit(text: str, words: tuple[str, ...]) -> bool:
    """中文用包含匹配；英文按整词匹配，避免 "No" 命中 "Now" 这种误判。"""
    low = (text or "").lower()
    for word in words:
        if word.isascii() and word.replace("'", "").isalpha():
            if re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", low):
                return True
        elif word in low:
            return True
    return False


def _text_of(attrs: dict[str, str]) -> str:
    for key in ("label", "name", "value"):
        raw = (attrs.get(key) or "").replace("\u200b", "").replace("\u200c", "").strip()
        if raw:
            return raw
    return ""


def parse_items(source: str) -> list[Item]:
    """把 WDA 页面源码里可见、有矩形、有文案的元素抽出来（其余一律丢弃）。"""
    items: list[Item] = []
    seen: set[tuple[str, tuple[int, int, int, int]]] = set()
    for tag, body in _TAG_RE.findall(source or ""):
        attrs = dict(_ATTR_RE.findall(body))
        if attrs.get("visible") == "false":
            continue
        text = _text_of(attrs)
        if not text:
            continue
        try:
            rect = (int(float(attrs.get("x", 0))), int(float(attrs.get("y", 0))),
                    int(float(attrs.get("width", 0))), int(float(attrs.get("height", 0))))
        except ValueError:
            continue
        if rect[2] <= 0 or rect[3] <= 0:
            continue
        kind = tag.lower()
        # 同一按钮常被 <a><button> 嵌出两份同文案同矩形，按 (文案, 矩形) 去重，避免候选列表里出现双胞胎
        key = (text, rect)
        if key in seen:
            continue
        seen.add(key)
        items.append(Item(kind=kind, text=text, rect=rect))
    return items


def _blue_ratio(img: Image.Image, rect: tuple[int, int, int, int], window: tuple[int, int]) -> float:
    """在截图里按矩形统计蓝色像素占比（内收 12% 躲开圆角与描边）。"""
    x, y, w, h = rect
    sx = img.width / max(1, window[0])
    sy = img.height / max(1, window[1])
    inset = 0.12
    box = (
        int((x + w * inset) * sx), int((y + h * inset) * sy),
        int((x + w * (1 - inset)) * sx), int((y + h * (1 - inset)) * sy),
    )
    if box[2] <= box[0] or box[3] <= box[1]:
        return 0.0
    crop = img.crop(box).resize((24, 16))
    pixels = list(crop.getdata())
    if not pixels:
        return 0.0
    blue = sum(1 for r, g, b in pixels if b >= 110 and b - r >= 35 and b - g >= 10)
    return blue / len(pixels)


def _pick(candidates: list[Item]) -> Item | None:
    """蓝色优先，其次面积大（同文案多个时选视觉上更“实”的那个）。"""
    if not candidates:
        return None
    return max(candidates, key=lambda item: (item.blue >= BLUE_RATIO_MIN, item.blue, item.area))


def analyze(source: str, png: bytes, window: tuple[int, int]) -> PageView:
    """纯函数：源码 + 截图 -> 页面结论（不碰设备，便于用真机样本做回归测试）。"""
    img = Image.open(io.BytesIO(png)).convert("RGB")
    items = parse_items(source)
    for idx, item in enumerate(items):
        if item.interactive:
            items[idx] = Item(item.kind, item.text, item.rect, _blue_ratio(img, item.rect, window))

    bundle = ""
    m = re.search(r'<XCUIElementTypeApplication[^>]*bundleId="([^"]*)"', source or "")
    if m:
        bundle = m.group(1)
    view = PageView(page="unknown", items=items, bundle=bundle,
                    digest=hashlib.sha1((source or "").encode("utf-8")).hexdigest())

    texts = view.texts
    if any(_hit(text, ERROR_TEXT) for text in texts):
        view.page = "error"
        return view

    buttons = [item for item in items if item.interactive]
    confirms = [item for item in buttons if _hit(item.text, CONFIRM)]
    if confirms:
        view.confirm = _pick(confirms)
        view.page = "confirm"
        return view

    yes = [item for item in buttons if _hit(item.text, POSITIVE) and not _hit(item.text, NEGATIVE)]
    no = [item for item in buttons if _hit(item.text, NEGATIVE)]
    if yes and no:
        view.page = "choice"
        view.choice_yes = _pick(yes)
        view.choice_no = _pick(no)
        return view

    if yes:
        view.page = "gate"
        view.positive = _pick(yes)
        return view

    return view


# ==============================================================================
# 真机执行
# ==============================================================================
def _look(phone: IPhoneController, window: tuple[int, int]) -> tuple[PageView, bytes, str]:
    png = phone.screenshot_bytes()
    source = phone.source()
    return analyze(source, png, window), png, source


def _wait_settled(
    phone: IPhoneController,
    window: tuple[int, int],
    *,
    timeout: float,
    interval: float = 0.6,
) -> tuple[PageView, bytes, str]:
    """等到页面源码指纹连续两次一致（或超时）再返回最后一帧。

    内嵌 SafariView 加载慢、没有 Safari 的 IsPageLoaded 标记，只看“变不变”最稳。
    """
    deadline = time.monotonic() + timeout
    prev: tuple[PageView, bytes, str] | None = None
    while True:
        view, png, source = _look(phone, window)
        if prev is not None and view.digest == prev[0].digest and view.page != "unknown":
            return view, png, source
        prev = (view, png, source)
        if time.monotonic() >= deadline:
            return prev
        time.sleep(interval)


def pass_gate(
    url: str,
    *,
    out_dir: str | Path,
    confirm_choice: bool = False,
    clicks: int = 1,
    udid: str | None = None,
    port: int = 8100,
    settle_timeout: float = 25.0,
) -> dict[str, Any]:
    """在真机上过闸一次；所有异常都收敛成字典，不往上抛。

    返回：ok / code / reason / page / shots / sources / clicks / window / run_dir / elapsed
    """
    started = time.monotonic()
    out = Path(out_dir)
    (out / "shots").mkdir(parents=True, exist_ok=True)
    (out / "sources").mkdir(parents=True, exist_ok=True)
    shots: list[Path] = []
    sources: list[Path] = []
    clicked: list[dict[str, Any]] = []
    seq = {"n": 0}
    window: tuple[int, int] = (0, 0)

    def save(view: PageView, png: bytes, source: str, tag: str) -> None:
        seq["n"] += 1
        stem = f"{seq['n']:02d}_{tag}"
        shot = out / "shots" / f"{stem}.png"
        shot.write_bytes(png)
        src = out / "sources" / f"{stem}.xml"
        src.write_text(source, encoding="utf-8")
        shots.append(shot)
        sources.append(src)

    def result(ok: bool, code: str, reason: str, page: str = "") -> dict[str, Any]:
        return {
            "ok": ok, "code": code, "reason": reason, "page": page,
            "shots": [str(path) for path in shots],
            "sources": [str(path) for path in sources],
            "clicks": clicked,
            "window": list(window),
            "run_dir": str(out.resolve()),
            "elapsed": round(time.monotonic() - started, 2),
        }

    def tap(phone: IPhoneController, target: Item) -> None:
        phone.tap(target.center[0], target.center[1])
        clicked.append({"text": target.text, "center": list(target.center), "blue": round(target.blue, 3)})

    try:
        with IPhoneController(udid=udid, port=port, log_dir=out / "wda") as phone:
            if phone.is_locked():
                return result(False, "failed_locked", "手机处于锁屏状态，请解锁后重试")
            window = phone.window_size()
            phone.open_url(url)
            view, png, source = _wait_settled(phone, window, timeout=settle_timeout)
            save(view, png, source, "open")

            used = 0
            while True:
                if view.page == "confirm":
                    save(view, png, source, "confirm")
                    return result(True, "ok", f"已停在「{view.confirm.text if view.confirm else '确定'}」，按约定未点击", "confirm")
                if view.page == "error":
                    return result(False, "stopped_error", "网页内部报错（链接失效 / 已被使用 / 被风控）", "error")
                if view.page == "choice":
                    if not confirm_choice:
                        return result(
                            False, "stopped_choice",
                            "停在「是，继续 / 不允许」二选一页，按约定未选择（confirm_choice=True 才点肯定项）",
                            "choice",
                        )
                    target = view.choice_yes
                    if target is None:
                        return result(False, "stopped_unknown", "二选一页找不到可点的肯定项", "choice")
                elif view.page == "gate":
                    target = view.positive
                    if target is None:
                        return result(False, "stopped_not_blue", "页面上有「继续」但没有蓝色可点按钮", "gate")
                elif view.page == "unknown":
                    return result(False, "stopped_unknown", "没见过的页面（见截图）", "unknown")
                else:
                    return result(False, "stopped_unknown", f"未预期的页面类型：{view.page}", view.page)

                if used >= max(0, int(clicks)):
                    return result(False, "stopped_budget", f"已点 {used} 次仍停在「{view.page}」（可把 clicks 调大）", view.page)

                used += 1
                tap(phone, target)
                # 点完必须看到画面变化，否则重试一次；两次都不变才算失败（避免把“慢半拍”当成功）
                after, png2, source2 = _wait_settled(phone, window, timeout=settle_timeout)
                if after.digest == view.digest:
                    tap(phone, target)
                    after, png2, source2 = _wait_settled(phone, window, timeout=settle_timeout)
                    if after.digest == view.digest:
                        save(after, png2, source2, "no_effect")
                        return result(False, "failed_click", "点击后页面没有任何变化（两次）", view.page)
                view, png, source = after, png2, source2
                save(view, png, source, f"after_click{used}")
    except IPhoneControlError as exc:
        return result(False, "failed_device", f"设备 / WDA 异常：{exc}")
    except Exception as exc:  # noqa: BLE001 - 任何意外都要留一份可读结果
        return result(False, "failed_exception", f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=3)}")
