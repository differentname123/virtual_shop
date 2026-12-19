# -*- coding: utf-8 -*-
"""账号验证：一个地址进，回答“到底通过没通过”，并留下证据。

对外只有一个函数::

    from tools.verify_account import verify_account

    r = verify_account(r"W:\\temp\\google_checkin_accounts\\xxx_gmail_com")
    r.passed        # True / False
    r.code          # verified / pending_confirm / blocked / failed ...
    r.reason        # 一句话说清为什么
    r.evidence      # 截图与页面源码路径，失败也有

    # 最后一页“是，继续 / 不允许”要不要点，交给参数（默认不点）
    r = verify_account(path, click_confirm_choice=True)

判“通过”的唯一依据：点完之后再探一次账号状态，变成“无需验证 / 已验证”才算通过；
探不到就判失败，绝不猜。手机那一段由 tools.iphone_gate.pass_gate 负责。
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from tools.iphone_gate import pass_gate

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RUNS_ROOT = PROJECT_ROOT / "runtime" / "verify_account"
# 默认与 google_checkin / google_login 登记登录统一走 7891（香港）代理，避免跨区 IP 跳变触发 Google 2FA；
# 可通过环境变量 VERIFY_PROXY 或调用 verify_account(..., proxy=...) 显式覆写（"" 或 "direct" 表示直连）。
DEFAULT_PROXY = "http://127.0.0.1:7891"

#: 探测结果里表示“不用再验证了”的状态
PROBE_PASS = ("no_verification_needed", "already_verified")
#: 自动化不能也不该代做的状态
PROBE_MANUAL = ("oauth_2fa_required", "oauth_reauth_required")

STAGE_DEFS: tuple[tuple[str, str], ...] = (
    ("precheck", "地址预检"),
    ("probe", "前置探测（登录态 / 验证状态）"),
    ("gate", "手机过闸（只点一次蓝色「继续」）"),
    ("recheck", "复探测（到底通没通过）"),
)
STAGE_TEXT = {"pending": "未开始", "ok": "已完成", "skipped": "已跳过", "blocked": "被阻断", "failed": "失败"}

_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")


@dataclass
class VerifyResult:
    """一次验证的结论。`passed` 才是答案，其余都是解释与证据。"""

    passed: bool
    code: str
    reason: str
    address: str = ""
    hint: str = ""
    link: str = ""
    run_dir: Path | None = None
    stages: list[dict[str, Any]] = field(default_factory=list)
    evidence: list[dict[str, str]] = field(default_factory=list)
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    gate: dict[str, Any] | None = None
    elapsed: float = 0.0
    finished_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "code": self.code,
            "reason": self.reason,
            "hint": self.hint,
            "address": self.address,
            "link": self.link,
            "run_dir": str(self.run_dir) if self.run_dir else "",
            "stages": self.stages,
            "evidence": self.evidence,
            "before": self.before,
            "after": self.after,
            "gate": self.gate,
            "elapsed": round(self.elapsed, 2),
            "finished_at": self.finished_at,
        }


# ==============================================================================
# 主函数
# ==============================================================================
def verify_account(
    address: str | Path,
    *,
    click_confirm_choice: bool = False,
    clicks: int = 1,
    probe: Callable[..., dict[str, Any]] | None = None,
    gate: Callable[..., dict[str, Any]] | None = None,
    udid: str | None = None,
    runs_root: str | Path = RUNS_ROOT,
    proxy: str | None = None,
) -> VerifyResult:
    """跑一次完整验证。

    参数：
        address: 账号的 Chrome 登录目录。
        click_confirm_choice: 最后一页若是「是，继续 / 不允许」二选一，是否点肯定项。默认 False。
        clicks: 手机最多点几次（默认 1）。
        probe / gate: 可注入替身（单测用），默认走真实的浏览器探测与真机过闸。
        proxy: 探测浏览器与 OAuth/Cloud Code 接口使用的代理；None 时默认走 VERIFY_PROXY 或 7891 代理。
    """
    started = time.monotonic()
    probe = probe or _probe_profile
    gate = gate or pass_gate
    effective_proxy = _resolve_proxy(proxy)
    stages = _new_stages()
    result = VerifyResult(passed=False, code="failed", reason="", address=str(address), stages=stages)

    raw, profile, bad = _check_address(address)
    if bad:
        _set(stages, "precheck", "blocked", bad)
        _skip_after(stages, "precheck", "前置步骤未通过，未执行")
        return _done(result, "blocked", bad, started, hint="填写账号的 Chrome 登录目录")

    run_dir = _new_run_dir(runs_root, raw)
    result.run_dir = run_dir
    _set(stages, "precheck", "ok", f"目录可用：{profile}")

    before = probe(profile, screenshot_dir=run_dir / "probe", qr_dir=run_dir / "qr", proxy=effective_proxy)
    result.before = before
    before_status = str(before.get("status") or "")
    _add_evidence(result, before, "前置探测", run_dir)
    if before_status == "error":
        _set(stages, "probe", "failed", str(before.get("message") or "探测出错"))
        _skip_after(stages, "probe", "前置探测失败，未操作手机")
        return _done(result, "failed", f"前置探测出错：{before.get('message') or '无详细信息'}", started,
                     hint="看 evidence 里的探测截图与其 message")

    _set(stages, "probe", "ok", f"{before_status}｜{before.get('message') or ''}")

    if before_status in PROBE_PASS:
        _skip_after(stages, "probe", "前置探测已确认无需验证，未操作手机")
        return _done(result, "passed", "账号本来就不需要验证（前置探测即已通过）", started)

    if before_status == "not_logged_in":
        _skip_after(stages, "probe", "登录态已掉，未操作手机")
        return _done(result, "blocked", "登录态已掉（前置探测判为未登录）", started, hint="重新登录该账号后再跑")

    if before_status in PROBE_MANUAL:
        _skip_after(stages, "probe", "需要人工授权，未操作手机")
        return _done(result, "blocked", f"卡在人工授权环节（{before_status}）", started, hint="人工完成后再跑")

    if before_status == "forbidden":
        _skip_after(stages, "probe", "账号无权，未操作手机")
        return _done(result, "blocked", f"账号无权访问 Antigravity：{before.get('message') or ''}", started)

    link = str(before.get("short_url") or before.get("qr_url") or "")
    result.link = link
    if not link:
        _skip_after(stages, "probe", "没拿到验证链接，未操作手机")
        return _done(result, "blocked", f"需要验证但没取到手机短链（{before_status}）", started,
                     hint="看前置探测截图，可能是验证页结构变了或被风控")

    phone = gate(link, out_dir=run_dir / "phone", confirm_choice=click_confirm_choice,
                 clicks=clicks, udid=udid)
    result.gate = phone
    _add_gate_evidence(result, phone)
    gate_ok = bool(phone.get("ok"))
    gate_code = str(phone.get("code") or "")
    _set(stages, "gate", "ok" if gate_ok else ("failed" if gate_code.startswith("failed") else "blocked"),
         f"{gate_code}｜{phone.get('reason') or ''}")

    after = probe(profile, screenshot_dir=run_dir / "recheck", qr_dir=run_dir / "qr2", proxy=effective_proxy)
    result.after = after
    after_status = str(after.get("status") or "")
    _add_evidence(result, after, "复探测", run_dir)
    if after_status == "error":
        _set(stages, "recheck", "failed", str(after.get("message") or "探测出错"))
        return _done(result, "failed", f"复探测出错，无法确认是否通过：{after.get('message') or ''}", started,
                     hint="不要据此认为成功；重跑或人工确认")
    _set(stages, "recheck", "ok", after_status)

    if after_status in PROBE_PASS:
        return _done(result, "passed", "复探测显示无需验证，验证已通过", started)

    if after_status == "not_logged_in":
        return _done(result, "failed", "复探测显示登录态已掉，无法判定", started)

    # 到这里：账号确实仍需验证，属于“按约定停在最后一页之前”的正常中间态
    if gate_code == "ok":
        return _done(result, "pending_confirm",
                     "手机已停在「确定」页但按约定未点，账号仍需验证", started,
                     hint="点掉左下角「确定」后再跑一次，复探测应变为已通过")
    if gate_code == "stopped_choice":
        return _done(result, "pending_choice",
                     "手机停在「是，继续 / 不允许」二选一页（未选择），账号仍需验证", started,
                     hint="确认该页该选哪个；要自动点就传 click_confirm_choice=True")
    if gate_code.startswith("failed"):
        return _done(result, "failed", f"手机环节失败（{gate_code}）：{phone.get('reason') or ''}", started)
    return _done(result, "pending_other",
                 f"手机停在非终点页面（{gate_code}）：{phone.get('reason') or ''}", started,
                 hint="看 evidence 里的手机画面，确认是不是出现了新页面")


# ==============================================================================
# 历史记录（给页面用；也可自己调）
# ==============================================================================
def list_verify_runs(limit: int = 30, root: str | Path = RUNS_ROOT) -> list[dict[str, Any]]:
    """按时间倒序列出历史运行（直接读各目录下的 result.json，不额外维护索引）。"""
    base = Path(root)
    if not base.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for path in sorted(base.glob("*/result.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        rows.append({
            "run_id": path.parent.name,
            "address": data.get("address", ""),
            "passed": data.get("passed"),
            "code": data.get("code", ""),
            "reason": data.get("reason", ""),
            "finished_at": data.get("finished_at", ""),
            "elapsed": data.get("elapsed", 0),
        })
    return rows


def find_run_dir(run_id: str, root: str | Path = RUNS_ROOT) -> Path | None:
    """按 run_id 定位运行目录（只认直接子目录，防路径穿越）。"""
    base = Path(root).resolve()
    target = (base / str(run_id or "")).resolve()
    if target.parent != base or not (target / "result.json").is_file():
        return None
    return target


# ==============================================================================
# 内部：地址预检、探测、证据、收尾
# ==============================================================================
def _check_address(address: str | Path) -> tuple[str, Path | None, str]:
    """返回 (原始地址, 目录, 阻断原因)；原因非空即表示不能继续。"""
    raw = str(address or "").strip().strip("\"'").strip()
    if not raw:
        return raw, None, "地址为空"
    if _SCHEME_RE.match(raw):
        return raw, None, f"这是网址，不是账号的 Chrome 登录目录：{raw}"
    path = Path(raw).expanduser()
    if not path.exists():
        return raw, None, f"地址不存在：{path}"
    if not path.is_dir():
        return raw, None, f"地址不是文件夹：{path}"
    # 不像登录目录就直接挡掉，别让浏览器去启动一个空目录白等半分钟
    if not (path / "Default").is_dir() and not any(
        child.is_dir() and child.name.startswith("Profile ") for child in path.iterdir()
    ):
        return raw, None, f"目录里没有 Default/ 或 Profile */，不像 Chrome 登录目录：{path}"
    return raw, path, ""


def _resolve_proxy(explicit: str | None) -> str | None:
    if explicit is not None:
        return str(explicit).strip()
    env_val = os.environ.get("VERIFY_PROXY")
    if env_val is not None:
        return env_val.strip()
    return DEFAULT_PROXY


def _probe_profile(
    profile_dir: Path,
    *,
    screenshot_dir: Path,
    qr_dir: Path,
    proxy: str | None = None,
) -> dict[str, Any]:
    """默认探测实现：任何异常都收敛成 status=error 的字典。"""
    try:
        from tools.antigravity_verify_link import get_antigravity_verify_link

        result = get_antigravity_verify_link(
            str(profile_dir),
            proxy=_resolve_proxy(proxy),
            headless=True,
            fetch_qr_link=True,
            save_qr_image=True,
            save_error_screenshot=True,
            screenshot_dir=str(screenshot_dir),
            qr_dir=str(qr_dir),
        )
        return result if isinstance(result, dict) else {"status": "error", "message": "探测返回非字典"}
    except Exception as exc:  # noqa: BLE001 - 边界不抛
        return {"status": "error", "message": f"{type(exc).__name__}: {exc}"}


def _new_run_dir(root: str | Path, address: str) -> Path:
    slug = re.sub(r"[^0-9A-Za-z\u4e00-\u9fa5]+", "_", address).strip("_")[-40:] or "address"
    run_dir = Path(root) / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{slug}"
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def _new_stages() -> list[dict[str, Any]]:
    return [
        {"name": name, "title": title, "status": "pending", "status_label": STAGE_TEXT["pending"], "detail": ""}
        for name, title in STAGE_DEFS
    ]


def _set(stages: list[dict[str, Any]], name: str, status: str, detail: str = "") -> None:
    for stage in stages:
        if stage["name"] == name:
            stage["status"] = status
            stage["status_label"] = STAGE_TEXT.get(status, status)
            stage["detail"] = detail
            break


def _skip_after(stages: list[dict[str, Any]], name: str, detail: str) -> None:
    hit = False
    for stage in stages:
        if stage["name"] == name:
            hit = True
            continue
        if hit and stage["status"] == "pending":
            stage["status"] = "skipped"
            stage["status_label"] = STAGE_TEXT["skipped"]
            stage["detail"] = detail


def _add_evidence(result: VerifyResult, probe: dict[str, Any], label: str, run_dir: Path) -> None:
    for key, suffix in (("screenshot", "现场截图"), ("qr_image", "二维码")):
        path = str(probe.get(key) or "")
        if path:
            result.evidence.append({"label": f"{label}{suffix}", "path": path})


def _add_gate_evidence(result: VerifyResult, phone: dict[str, Any]) -> None:
    for path in phone.get("shots") or []:
        name = Path(str(path)).stem
        result.evidence.append({"label": f"手机画面 {name}", "path": str(path)})


def _done(
    result: VerifyResult,
    code: str,
    reason: str,
    started: float,
    *,
    hint: str = "",
) -> VerifyResult:
    result.code = code
    result.reason = reason
    result.hint = hint
    result.passed = code == "passed"
    result.elapsed = time.monotonic() - started
    result.finished_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if result.run_dir:
        try:
            (result.run_dir / "result.json").write_text(
                json.dumps(result.as_dict(), ensure_ascii=False, indent=2, default=str), encoding="utf-8"
            )
        except OSError:
            pass  # 落盘失败不影响返回结论（调用方拿到的仍是完整对象）
    return result
