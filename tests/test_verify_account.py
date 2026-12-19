# -*- coding: utf-8 -*-
"""验证链路的测试：页面判定用真机样本回归，编排分支用替身，全程不碰设备。

真机样本来自 iPhone 实拍（`tests/fixtures/iphone_verify/`）：
    interstitial.*    「点按即可继续」闸门页
    confirm_choice.*  「Yes, continue / No, don't allow」二选一页
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.iphone_gate import Item, analyze
from tools.verify_account import DEFAULT_PROXY, VerifyResult, _probe_profile, find_run_dir, list_verify_runs, verify_account

FIXTURES = Path(__file__).parent / "fixtures" / "iphone_verify"
WINDOW = (375, 812)  # 真机逻辑分辨率；截图 1124x2436


def fixture(name: str) -> tuple[str, bytes]:
    return (FIXTURES / f"{name}.xml").read_text(encoding="utf-8"), (FIXTURES / f"{name}.png").read_bytes()


# ==============================================================================
# 页面判定（真机样本）
# ==============================================================================
def test_gate_page_picks_button_not_title():
    """标题「点按即可继续」是 StaticText，不能当按钮点；要点的必须是那个蓝色实心「继续」。"""
    source, png = fixture("interstitial")
    view = analyze(source, png, WINDOW)

    assert view.page == "gate"
    assert view.positive is not None
    assert view.positive.text == "继续"
    assert view.positive.blue > 0.9, "蓝底胶囊的蓝色占比应接近 1"
    assert all(not item.interactive or item.text != "点按即可继续" for item in view.items)


def test_choice_page_separates_yes_and_no():
    source, png = fixture("confirm_choice")
    view = analyze(source, png, WINDOW)

    assert view.page == "choice"
    assert view.choice_yes is not None and "Yes" in view.choice_yes.text
    assert view.choice_no is not None and "No" in view.choice_no.text
    assert view.choice_yes.blue > 0.9
    assert view.choice_no.blue < 0.35, "白底蓝字的否定项不能被当成蓝色按钮"


def test_confirm_page_is_detected_but_not_clicked():
    source = (
        '<XCUIElementTypeApplication bundleId="com.apple.mobilesafari">'
        '<XCUIElementTypeButton name="确定" label="确定" visible="true" x="10" y="600" width="120" height="44"/>'
        "</XCUIElementTypeApplication>"
    )
    png = (FIXTURES / "interstitial.png").read_bytes()
    view = analyze(source, png, WINDOW)
    assert view.page == "confirm" and view.confirm.text == "确定"


def test_english_short_word_does_not_hit_inside_other_words():
    """历史上 "No" 曾命中 "Now"（Just Now），导致把时间戳当成否定按钮。"""
    source = (
        '<XCUIElementTypeApplication bundleId="x">'
        '<XCUIElementTypeButton name="No" label="No" visible="true" x="1" y="600" width="80" height="40"/>'
        '<XCUIElementTypeButton name="Now" label="Just Now" visible="true" x="1" y="300" width="80" height="40"/>'
        "</XCUIElementTypeApplication>"
    )
    view = analyze(source, (FIXTURES / "interstitial.png").read_bytes(), WINDOW)
    assert view.page == "unknown"  # 只有一个否定按钮，没有肯定项，也就不是二选一


def test_error_page_is_recognized():
    source = (
        '<XCUIElementTypeApplication bundleId="com.apple.mobilesafari">'
        '<XCUIElementTypeStaticText value="出了点问题。请重试。" visible="true" x="20" y="300" width="300" height="40"/>'
        "</XCUIElementTypeApplication>"
    )
    view = analyze(source, (FIXTURES / "interstitial.png").read_bytes(), WINDOW)
    assert view.page == "error"


# ==============================================================================
# 编排分支（替身）
# ==============================================================================
def make_profile(tmp_path: Path, name: str = "acct") -> Path:
    profile = tmp_path / name
    (profile / "Default").mkdir(parents=True)
    return profile


class FakeProbe:
    def __init__(self, *results: dict) -> None:
        self.results = list(results)
        self.calls: list[dict] = []

    def __call__(self, profile_dir, **kwargs):
        self.calls.append({"profile_dir": str(profile_dir), **kwargs})
        if not self.results:
            raise AssertionError("探测调用次数超出预期")
        return dict(self.results.pop(0))


class FakeGate:
    def __init__(self, result: dict | None = None) -> None:
        self.result = result or {"ok": True, "code": "ok", "reason": "停在确定页", "page": "confirm",
                                 "shots": [], "clicks": [], "elapsed": 1.0}
        self.calls: list[dict] = []

    def __call__(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        return dict(self.result)


def probe(status: str, **extra) -> dict:
    return {"status": status, **extra}


@pytest.mark.parametrize(
    "address,keyword",
    [
        ("", "地址为空"),
        ("   ", "地址为空"),
        ("https://g.co/verify/abc", "这是网址"),
        ("W:\\definitely\\not\\here", "地址不存在"),
    ],
)
def test_bad_address_blocks_without_touching_browser_or_phone(tmp_path, address, keyword):
    probe_fn, gate_fn = FakeProbe(), FakeGate()
    result = verify_account(address, probe=probe_fn, gate=gate_fn, runs_root=tmp_path / "runs")

    assert result.passed is False
    assert result.code == "blocked"
    assert keyword in result.reason
    assert probe_fn.calls == [] and gate_fn.calls == []
    assert [s["status"] for s in result.stages] == ["blocked", "skipped", "skipped", "skipped"]


def test_file_path_is_blocked(tmp_path):
    target = tmp_path / "x.txt"
    target.write_text("x", encoding="utf-8")
    result = verify_account(str(target), probe=FakeProbe(), gate=FakeGate(), runs_root=tmp_path / "runs")
    assert result.code == "blocked" and "不是文件夹" in result.reason


def test_plain_dir_is_not_a_chrome_profile(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    result = verify_account(str(plain), probe=FakeProbe(), gate=FakeGate(), runs_root=tmp_path / "runs")
    assert "不像 Chrome 登录目录" in result.reason


def test_already_verified_skips_phone(tmp_path):
    profile = make_profile(tmp_path)
    probe_fn, gate_fn = FakeProbe(probe("no_verification_needed")), FakeGate()
    result = verify_account(str(profile), probe=probe_fn, gate=gate_fn, runs_root=tmp_path / "runs")

    assert result.passed is True and result.code == "passed"
    assert gate_fn.calls == [] and len(probe_fn.calls) == 1


@pytest.mark.parametrize(
    "status,keyword",
    [
        ("not_logged_in", "登录态已掉"),
        ("oauth_2fa_required", "人工授权"),
        ("forbidden", "无权访问"),
        ("qr_failed", "没取到手机短链"),
    ],
)
def test_probe_blocks_when_cannot_continue(tmp_path, status, keyword):
    profile = make_profile(tmp_path)
    gate_fn = FakeGate()
    result = verify_account(str(profile), probe=FakeProbe(probe(status, message="示例")),
                            gate=gate_fn, runs_root=tmp_path / "runs")
    assert result.code == "blocked" and keyword in result.reason
    assert gate_fn.calls == []


def test_probe_error_is_failure_not_block(tmp_path):
    profile = make_profile(tmp_path)
    result = verify_account(str(profile), probe=FakeProbe(probe("error", message="启动 Chrome 失败")),
                            gate=FakeGate(), runs_root=tmp_path / "runs")
    assert result.code == "failed" and "启动 Chrome 失败" in result.reason


def test_verified_after_phone(tmp_path):
    profile = make_profile(tmp_path)
    probe_fn = FakeProbe(probe("qr_ready", short_url="https://g.co/verify/abc"), probe("no_verification_needed"))
    gate_fn = FakeGate()
    result = verify_account(str(profile), probe=probe_fn, gate=gate_fn, runs_root=tmp_path / "runs")

    assert gate_fn.calls[0]["url"] == "https://g.co/verify/abc"
    assert gate_fn.calls[0]["confirm_choice"] is False and gate_fn.calls[0]["clicks"] == 1
    assert result.passed is True and result.code == "passed"
    assert [s["status"] for s in result.stages] == ["ok", "ok", "ok", "ok"]


def test_choice_page_is_pending_and_param_controls_it(tmp_path):
    profile = make_profile(tmp_path)
    probe_fn = FakeProbe(probe("qr_ready", short_url="https://g.co/verify/abc"), probe("qr_ready"))
    gate_fn = FakeGate({"ok": False, "code": "stopped_choice", "reason": "停在二选一页", "page": "choice",
                        "shots": [], "clicks": []})
    result = verify_account(str(profile), probe=probe_fn, gate=gate_fn, runs_root=tmp_path / "runs")
    assert result.passed is False and result.code == "pending_choice"
    assert "click_confirm_choice" in result.hint

    probe_fn = FakeProbe(probe("qr_ready", short_url="https://g.co/verify/abc"), probe("qr_ready"))
    gate_fn = FakeGate()
    verify_account(str(profile), click_confirm_choice=True, probe=probe_fn, gate=gate_fn,
                   runs_root=tmp_path / "runs")
    assert gate_fn.calls[0]["confirm_choice"] is True, "参数要真的传到手机那一段"


def test_reached_confirm_page_is_pending(tmp_path):
    profile = make_profile(tmp_path)
    probe_fn = FakeProbe(probe("qr_ready", short_url="https://g.co/verify/abc"), probe("qr_ready"))
    result = verify_account(str(profile), probe=probe_fn, gate=FakeGate(), runs_root=tmp_path / "runs")
    assert result.passed is False and result.code == "pending_confirm"
    assert "确定" in result.reason


def test_gate_failure_is_failure(tmp_path):
    profile = make_profile(tmp_path)
    probe_fn = FakeProbe(probe("qr_ready", short_url="https://g.co/verify/abc"), probe("qr_ready"))
    gate_fn = FakeGate({"ok": False, "code": "failed_click", "reason": "点击无变化", "page": "gate",
                        "shots": [], "clicks": []})
    result = verify_account(str(profile), probe=probe_fn, gate=gate_fn, runs_root=tmp_path / "runs")
    assert result.code == "failed" and "failed_click" in result.reason


def test_unexpected_page_is_reported_with_reason(tmp_path):
    profile = make_profile(tmp_path)
    probe_fn = FakeProbe(probe("qr_ready", short_url="https://g.co/verify/abc"), probe("qr_ready"))
    gate_fn = FakeGate({"ok": False, "code": "stopped_unknown", "reason": "没见过的页面", "page": "unknown",
                        "shots": ["/tmp/x/01_open.png"], "clicks": []})
    result = verify_account(str(profile), probe=probe_fn, gate=gate_fn, runs_root=tmp_path / "runs")
    assert result.code == "pending_other" and "stopped_unknown" in result.reason
    assert any(item["path"].endswith("01_open.png") for item in result.evidence)


def test_recheck_error_never_passes(tmp_path):
    profile = make_profile(tmp_path)
    probe_fn = FakeProbe(probe("qr_ready", short_url="https://g.co/verify/abc"),
                         probe("error", message="复探测崩溃"))
    result = verify_account(str(profile), probe=probe_fn, gate=FakeGate(), runs_root=tmp_path / "runs")
    assert result.passed is False and result.code == "failed"


# ==============================================================================
# 落盘与历史
# ==============================================================================
def test_result_is_written_and_listed(tmp_path):
    profile = make_profile(tmp_path)
    runs = tmp_path / "runs"
    probe_fn = FakeProbe(probe("qr_ready", short_url="https://g.co/verify/abc"), probe("no_verification_needed"))
    result = verify_account(str(profile), probe=probe_fn, gate=FakeGate(), runs_root=runs)

    assert isinstance(result, VerifyResult) and result.run_dir is not None
    saved = json.loads((result.run_dir / "result.json").read_text(encoding="utf-8"))
    assert saved["passed"] is True and saved["code"] == "passed"

    listed = list_verify_runs(root=runs)
    assert listed[0]["run_id"] == result.run_dir.name and listed[0]["passed"] is True

    assert find_run_dir(result.run_dir.name, root=runs) == result.run_dir.resolve()
    assert find_run_dir("..", root=runs) is None


def test_evidence_paths_survive_into_result(tmp_path):
    profile = make_profile(tmp_path)
    probe_fn = FakeProbe(
        probe("qr_ready", short_url="https://g.co/verify/abc", qr_image="C:/x/qr.png"),
        probe("no_verification_needed"),
    )
    gate_fn = FakeGate({"ok": True, "code": "ok", "reason": "停在确定页", "page": "confirm",
                        "shots": ["C:/x/01_open.png", "C:/x/02_confirm.png"], "clicks": []})
    result = verify_account(str(profile), probe=probe_fn, gate=gate_fn, runs_root=tmp_path / "runs")
    labels = [item["label"] for item in result.evidence]
    assert "前置探测二维码" in labels
    assert any("手机画面" in label for label in labels)


# ==============================================================================
# 网页接口
# ==============================================================================
@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    import tools.verify_console.app as app_module

    runs = tmp_path / "runs"
    monkeypatch.setattr(app_module, "list_verify_runs", lambda limit=30: list_verify_runs(limit, root=runs))
    monkeypatch.setattr(app_module, "find_run_dir", lambda run_id: find_run_dir(run_id, root=runs))
    monkeypatch.setattr(
        app_module, "verify_account",
        lambda address, click_confirm_choice=False: verify_account(
            address, click_confirm_choice=click_confirm_choice,
            probe=FakeProbe(probe("qr_ready", short_url="https://g.co/verify/abc"), probe("qr_ready")),
            gate=FakeGate({"ok": False, "code": "stopped_choice", "reason": "停在二选一页", "page": "choice",
                           "shots": [], "clicks": []}),
            runs_root=runs,
        ),
    )
    with TestClient(app_module.create_app()) as test_client:
        test_client.runs_root = runs  # 供断言用
        yield test_client


def test_index_page(client):
    resp = client.get("/")
    assert resp.status_code == 200 and "验证控制台" in resp.text


def test_api_verify_roundtrip(client, tmp_path):
    profile = make_profile(tmp_path)
    resp = client.post("/api/verify", json={"address": str(profile), "click_confirm_choice": False})
    assert resp.status_code == 200
    data = resp.json()
    assert data["code"] == "pending_choice" and data["passed"] is False

    run_id = Path(data["run_dir"]).name
    assert client.get(f"/api/runs/{run_id}").json()["code"] == "pending_choice"
    assert client.get("/api/runs").json()["runs"][0]["run_id"] == run_id


def test_api_rejects_second_concurrent_run(client, tmp_path):
    import tools.verify_console.app as app_module

    profile = make_profile(tmp_path)
    assert app_module._BUSY.acquire(blocking=False)
    try:
        resp = client.post("/api/verify", json={"address": str(profile)})
    finally:
        app_module._BUSY.release()
    assert resp.status_code == 409


def test_api_blocks_path_traversal(client, tmp_path):
    profile = make_profile(tmp_path)
    data = client.post("/api/verify", json={"address": str(profile)}).json()
    run_id = Path(data["run_dir"]).name
    assert client.get(f"/api/runs/{run_id}/file", params={"path": "../../../secret.txt"}).status_code == 404


def test_item_center_and_area():
    item = Item("button", "继续", (10, 20, 100, 40), blue=1.0)
    assert item.center == (60, 40) and item.area == 4000 and item.interactive


def test_proxy_defaults_to_7891_and_forwards_to_both_probes(tmp_path, monkeypatch):
    monkeypatch.delenv("VERIFY_PROXY", raising=False)
    profile = make_profile(tmp_path)
    assert DEFAULT_PROXY == "http://127.0.0.1:7891"

    probe_fn = FakeProbe(probe("qr_ready", short_url="https://g.co/verify/abc"), probe("no_verification_needed"))
    result = verify_account(str(profile), probe=probe_fn, gate=FakeGate(), runs_root=tmp_path / "runs")
    assert result.passed is True
    assert len(probe_fn.calls) == 2
    assert probe_fn.calls[0]["proxy"] == "http://127.0.0.1:7891"
    assert probe_fn.calls[1]["proxy"] == "http://127.0.0.1:7891"

    monkeypatch.setenv("VERIFY_PROXY", "http://127.0.0.1:8888")
    probe_env = FakeProbe(probe("no_verification_needed"))
    verify_account(str(profile), probe=probe_env, gate=FakeGate(), runs_root=tmp_path / "runs")
    assert probe_env.calls[0]["proxy"] == "http://127.0.0.1:8888"

    probe_explicit = FakeProbe(probe("no_verification_needed"))
    verify_account(str(profile), proxy="http://127.0.0.1:9999", probe=probe_explicit, gate=FakeGate(), runs_root=tmp_path / "runs")
    assert probe_explicit.calls[0]["proxy"] == "http://127.0.0.1:9999"

    probe_direct = FakeProbe(probe("no_verification_needed"))
    verify_account(str(profile), proxy="", probe=probe_direct, gate=FakeGate(), runs_root=tmp_path / "runs")
    assert probe_direct.calls[0]["proxy"] == ""


def test_default_probe_forwards_proxy_to_antigravity_verify_link(tmp_path, monkeypatch):
    import tools.antigravity_verify_link as link_mod

    seen = {}

    def fake_get_link(profile_dir, **kwargs):
        seen["profile_dir"] = profile_dir
        seen.update(kwargs)
        return {"status": "no_verification_needed", "message": "ok"}

    monkeypatch.setattr(link_mod, "get_antigravity_verify_link", fake_get_link)
    monkeypatch.delenv("VERIFY_PROXY", raising=False)
    out = _probe_profile(tmp_path, screenshot_dir=tmp_path / "s", qr_dir=tmp_path / "q")
    assert out["status"] == "no_verification_needed"
    assert seen["proxy"] == "http://127.0.0.1:7891"

    out2 = _probe_profile(tmp_path, screenshot_dir=tmp_path / "s", qr_dir=tmp_path / "q", proxy="http://127.0.0.1:7899")
    assert out2["status"] == "no_verification_needed"
    assert seen["proxy"] == "http://127.0.0.1:7899"
