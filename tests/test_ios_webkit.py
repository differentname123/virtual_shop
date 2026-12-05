# -*- coding: utf-8 -*-
"""tools.ios_webkit 单元测试与真实 WebKit 端到端测试。"""
from __future__ import annotations

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
from typing import Any, Iterator

import pytest

from tools.ios_webkit import (
    DEFAULT_IOS_USER_DATA_DIR,
    DEFAULT_REALISTIC_IOS_UA,
    IOSClickConfig,
    default_session_dir_for_engine,
    list_iphone_devices,
    normalize_nav_url,
    open_interactive_browser,
    run_ios_visit_and_click,
    run_self_test,
)
from tools.ios_webkit.cli import _parse_coords, build_parser, main as cli_main
from tools.ios_webkit.open_browser import _resolve_proxy
from tools.ios_webkit.runner import (
    _build_context_kwargs,
    _needs_webkit_storage_state_fallback,
)


@contextmanager
def _local_test_server(routes: dict[str, tuple[int, str, str]]) -> Iterator[tuple[str, list[dict[str, Any]]]]:
    """启动本地 HTTP 测试服务器，记录所有 POST /report 请求。"""
    reports: list[dict[str, Any]] = []

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            status, content_type, body_text = routes.get(
                path, (404, "text/plain; charset=utf-8", "Not Found")
            )
            body = body_text.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception:
                payload = {"raw": raw.decode("utf-8", errors="replace")}
            reports.append(payload)
            resp = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", reports
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 1. 离线单元测试
# ---------------------------------------------------------------------------

def test_config_validation_rejects_invalid_inputs() -> None:
    with pytest.raises(ValueError, match="http/https"):
        IOSClickConfig(url="ftp://example.com", selector="#btn").validate()

    with pytest.raises(ValueError, match="恰好指定 1 个"):
        IOSClickConfig(url="https://example.com").validate()

    with pytest.raises(ValueError, match="恰好指定 1 个"):
        IOSClickConfig(url="https://example.com", selector="#a", text="b").validate()

    with pytest.raises(ValueError, match="probe_only"):
        IOSClickConfig(url="https://example.com", selector="#a", probe_only=True).validate()

    with pytest.raises(ValueError, match="action"):
        IOSClickConfig(url="https://example.com", selector="#a", action="double_tap").validate()

    with pytest.raises(ValueError, match="wait_until"):
        IOSClickConfig(url="https://example.com", selector="#a", wait_until="invalid").validate()

    with pytest.raises(ValueError, match="engine"):
        IOSClickConfig(url="https://example.com", selector="#a", engine="firefox").validate()

    with pytest.raises(ValueError, match="match_index"):
        IOSClickConfig(url="https://example.com", selector="#a", match_index=-1).validate()

    with pytest.raises(ValueError, match="timeout_ms"):
        IOSClickConfig(url="https://example.com", selector="#a", timeout_ms=0).validate()

    with pytest.raises(ValueError, match="role_name"):
        IOSClickConfig(url="https://example.com", selector="#a", role_name="Submit").validate()

    with pytest.raises(ValueError, match="coords"):
        IOSClickConfig(url="https://example.com", coords=(-1, 10)).validate()

    with pytest.raises(ValueError, match="coords"):
        IOSClickConfig(url="https://example.com", coords=(float("nan"), 10)).validate()


def test_build_context_kwargs_strips_default_browser_type() -> None:
    preset = {
        "user_agent": "PresetUA",
        "viewport": {"width": 393, "height": 659},
        "device_scale_factor": 3,
        "is_mobile": True,
        "has_touch": True,
        "default_browser_type": "webkit",
    }
    cfg = IOSClickConfig(
        url="https://example.com",
        probe_only=True,
        user_agent="CustomUA",
        locale="en-US",
        timezone_id="America/New_York",
        ignore_https_errors=True,
    )
    kwargs = _build_context_kwargs(preset, cfg)
    assert "default_browser_type" not in kwargs
    assert kwargs["user_agent"] == "CustomUA"
    assert kwargs["locale"] == "en-US"
    assert kwargs["timezone_id"] == "America/New_York"
    assert kwargs["ignore_https_errors"] is True
    assert kwargs["is_mobile"] is True
    assert kwargs["has_touch"] is True

    iphone_preset = dict(preset, user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_5) Version/27.2")
    hardened_kw = _build_context_kwargs(
        iphone_preset, IOSClickConfig(url="https://example.com", probe_only=True, harden_ios_env=True)
    )
    assert hardened_kw["user_agent"] == DEFAULT_REALISTIC_IOS_UA
    raw_kw = _build_context_kwargs(
        iphone_preset, IOSClickConfig(url="https://example.com", probe_only=True, harden_ios_env=False)
    )
    assert raw_kw["user_agent"] == iphone_preset["user_agent"]


def test_cli_parser_and_coords_helper() -> None:
    assert _parse_coords("120, 340.5") == (120.0, 340.5)
    with pytest.raises(ValueError):
        _parse_coords("120")

    parser = build_parser()
    args = parser.parse_args(
        [
            "--url",
            "https://example.com",
            "--coords",
            "10,20",
            "--headed",
            "--self-test",
            "--list-devices",
        ]
    )
    assert args.url == "https://example.com"
    assert args.coords == "10,20"
    assert args.headed is True
    assert args.self_test is True
    assert args.list_devices is True


# ---------------------------------------------------------------------------
# 2. 真实 WebKit 端到端集成测试
# ---------------------------------------------------------------------------

def test_list_iphone_devices_contains_standard_presets() -> None:
    devices = list_iphone_devices()
    assert "iPhone 15" in devices
    assert "iPhone 13" in devices
    assert all("iPhone" in d for d in devices)


def test_real_webkit_self_test_verifies_ios_signals_and_trusted_tap() -> None:
    report = run_self_test(device="iPhone 15", engine="webkit", headless=True)
    assert report["verified"] is True
    res = report["result"]
    assert res["ok"] is True
    assert res["clicked"] is True
    assert "#clicked=1" in res["final_url"]
    fp = res["env_fingerprint"]
    assert "iPhone" in fp["userAgent"]
    assert "Version/18.2" in fp["userAgent"]
    assert "AppleWebKit" in fp["userAgent"]
    assert fp["platform"] == "iPhone"
    assert fp["vendor"] == "Apple Computer, Inc."
    assert fp["maxTouchPoints"] == 5
    assert fp["webdriver"] is False
    assert fp["hasOntouchstart"] is True
    assert fp["pointerCoarse"] is True
    assert fp["devicePixelRatio"] == 3
    srv = report["server_report"]
    assert srv["isTrusted"] is True
    evt_types = [e["type"] for e in srv["events"]]
    assert "touchstart" in evt_types
    assert "click" in evt_types


def test_real_webkit_tap_by_text_role_coords_and_popup() -> None:
    html = """<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <style>
    * { margin: 0; padding: 0; box-sizing: border-box; }
    #coord-btn { position: fixed; left: 0; top: 0; width: 160px; height: 60px; }
    #text-btn { margin-top: 80px; width: 200px; height: 48px; display: block; }
    #role-btn { margin-top: 12px; width: 200px; height: 48px; display: block; }
    #popup-link { margin-top: 12px; display: inline-block; padding: 12px; }
  </style>
</head>
<body>
  <button id="coord-btn" type="button">坐标按钮</button>
  <button id="text-btn" type="button">立即点击文本</button>
  <button id="role-btn" type="button" aria-label="角色确认">角色按钮</button>
  <a id="popup-link" href="/popup-target" target="_blank">打开新标签</a>
  <script>
    function report(kind) {
      fetch('/report', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind })
      });
    }
    document.getElementById('coord-btn').addEventListener('click', () => report('coords'));
    document.getElementById('text-btn').addEventListener('click', () => report('text'));
    document.getElementById('role-btn').addEventListener('click', () => report('role'));
  </script>
</body>
</html>"""
    popup_html = "<!doctype html><html><head><title>Popup Target</title></head><body>OK</body></html>"

    with _local_test_server(
        {
            "/": (200, "text/html; charset=utf-8", html),
            "/popup-target": (200, "text/html; charset=utf-8", popup_html),
        }
    ) as (base_url, reports):
        r_text = run_ios_visit_and_click(
            IOSClickConfig(url=f"{base_url}/", text="立即点击文本", post_click_wait_ms=300)
        )
        assert r_text.ok and r_text.clicked

        r_role = run_ios_visit_and_click(
            IOSClickConfig(
                url=f"{base_url}/",
                role="button",
                role_name="角色确认",
                post_click_wait_ms=300,
            )
        )
        assert r_role.ok and r_role.clicked

        r_coords = run_ios_visit_and_click(
            IOSClickConfig(url=f"{base_url}/", coords=(40, 25), post_click_wait_ms=300)
        )
        assert r_coords.ok and r_coords.clicked

        assert [item["kind"] for item in reports] == ["text", "role", "coords"]

        r_popup = run_ios_visit_and_click(
            IOSClickConfig(url=f"{base_url}/", selector="#popup-link", post_click_wait_ms=500)
        )
        assert r_popup.ok and r_popup.clicked
        assert any(u.endswith("/popup-target") for u in r_popup.popup_urls)


def test_real_webkit_persistent_user_data_dir_and_screenshots(tmp_path) -> None:
    html = """<!doctype html>
<html>
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Storage Test</title>
</head>
<body>
  <button id="save-btn" type="button">保存标记</button>
  <script>
    const prev = localStorage.getItem('visit_flag') || 'none';
    document.title = 'prev=' + prev;
    document.getElementById('save-btn').addEventListener('click', () => {
      localStorage.setItem('visit_flag', 'persisted_yes');
      document.title = 'saved_now';
    });
  </script>
</body>
</html>"""
    user_dir = tmp_path / "webkit_profile"
    before_png = tmp_path / "shots" / "before.png"
    after_png = tmp_path / "shots" / "after.png"

    with _local_test_server({"/": (200, "text/html; charset=utf-8", html)}) as (base_url, _):
        first = run_ios_visit_and_click(
            IOSClickConfig(
                url=f"{base_url}/",
                selector="#save-btn",
                user_data_dir=str(user_dir),
                before_screenshot_path=str(before_png),
                screenshot_path=str(after_png),
                post_click_wait_ms=200,
            )
        )
        assert first.ok and first.clicked
        assert first.page_title == "saved_now"
        assert before_png.exists() and before_png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
        assert after_png.exists() and after_png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")

        second = run_ios_visit_and_click(
            IOSClickConfig(
                url=f"{base_url}/",
                probe_only=True,
                user_data_dir=str(user_dir),
                post_click_wait_ms=100,
            )
        )
        assert second.ok
        assert second.clicked is False
        assert second.page_title == "prev=persisted_yes"


def test_real_webkit_missing_element_fails_closed() -> None:
    html = "<!doctype html><html><body><div>No button here</div></body></html>"
    with _local_test_server({"/": (200, "text/html; charset=utf-8", html)}) as (base_url, _):
        res = run_ios_visit_and_click(
            IOSClickConfig(
                url=f"{base_url}/",
                selector="#does-not-exist",
                timeout_ms=800,
                post_click_wait_ms=0,
            )
        )
        assert res.ok is False
        assert res.clicked is False
        assert res.error is not None
        assert "Timeout" in res.error


def test_cli_self_test_exit_code_zero(capsys) -> None:
    rc = cli_main(["--self-test", "--json"])
    assert rc == 0
    out = capsys.readouterr().out
    data = json.loads(out)
    assert data["verified"] is True


def test_normalize_nav_url_and_cli_saved_session_conflict(capsys) -> None:
    assert normalize_nav_url("") == ""
    assert normalize_nav_url("example.com/path") == "https://example.com/path"
    assert normalize_nav_url("http://127.0.0.1:8888") == "http://127.0.0.1:8888"
    with pytest.raises(ValueError, match="http/https"):
        normalize_nav_url("ftp://example.com")

    rc = cli_main(
        [
            "--url",
            "https://example.com",
            "--probe-only",
            "--use-saved-session",
            "--user-data-dir",
            "tmp_dir",
            "--json",
        ]
    )
    assert rc == 2
    err_data = json.loads(capsys.readouterr().out)
    assert err_data["ok"] is False
    assert "--use-saved-session" in err_data["error"]
    assert DEFAULT_IOS_USER_DATA_DIR.name == "ios_chrome"


def test_open_browser_proxy_resolution(monkeypatch) -> None:
    monkeypatch.setattr("tools.ios_webkit.open_browser.get_proxy_url", lambda default=None: "http://127.0.0.1:7890")
    assert _resolve_proxy(None) == "http://127.0.0.1:7890"
    assert _resolve_proxy(None, no_proxy=True) is None
    assert _resolve_proxy("http://127.0.0.1:9999") == "http://127.0.0.1:9999"
    with pytest.raises(ValueError, match="不能同时指定"):
        _resolve_proxy("http://127.0.0.1:7890", use_proxy=True)
    with pytest.raises(ValueError, match="不能同时指定"):
        _resolve_proxy("http://127.0.0.1:7890", no_proxy=True)
    with pytest.raises(ValueError, match="不能同时指定"):
        _resolve_proxy(None, use_proxy=True, no_proxy=True)

    monkeypatch.setattr("tools.ios_webkit.open_browser.get_proxy_url", lambda default=None: None)
    assert _resolve_proxy(None) is None
    with pytest.raises(ValueError, match="未配置代理地址"):
        _resolve_proxy(None, use_proxy=True)


def test_default_session_dir_isolation() -> None:
    w_dir = default_session_dir_for_engine("webkit")
    c_dir = default_session_dir_for_engine("chrome")
    assert w_dir.name == "ios_webkit"
    assert c_dir.name == "ios_chrome"
    assert w_dir != c_dir
    with pytest.raises(ValueError, match="engine"):
        default_session_dir_for_engine("edge")


def test_real_chrome_ios_mode_tap_and_fingerprint(tmp_path) -> None:
    html = """<!doctype html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body>
  <button id="chrome-ios-btn" type="button">Chrome iOS 点击</button>
  <script>
    document.getElementById('chrome-ios-btn').addEventListener('click', (e) => {
      window.location.hash = 'chrome_clicked=1';
      fetch('/report', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          isTrusted: Boolean(e.isTrusted),
          platform: navigator.platform,
          maxTouchPoints: navigator.maxTouchPoints,
          webdriver: Boolean(navigator.webdriver)
        })
      });
    });
  </script>
</body>
</html>"""
    profile_dir = tmp_path / "chrome_ios_profile"
    with _local_test_server({"/": (200, "text/html; charset=utf-8", html)}) as (base_url, reports):
        res = run_ios_visit_and_click(
            IOSClickConfig(
                url=f"{base_url}/",
                selector="#chrome-ios-btn",
                engine="chrome",
                user_data_dir=str(profile_dir),
                post_click_wait_ms=300,
            )
        )
        assert res.ok is True
        assert res.clicked is True
        assert res.engine == "patchright.chrome"
        assert "#chrome_clicked=1" in res.final_url
        fp = res.env_fingerprint
        assert "iPhone" in fp["userAgent"]
        assert "Version/18.2" in fp["userAgent"]
        assert fp["platform"] == "iPhone"
        assert fp["maxTouchPoints"] == 5
        assert fp["webdriver"] is False
        assert fp["hasOntouchstart"] is True
        assert fp["pointerCoarse"] is True
        assert fp["devicePixelRatio"] == 3
        assert reports and reports[0]["isTrusted"] is True


def test_real_interactive_browser_persists_session(tmp_path) -> None:
    login_html = """<!doctype html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body>
  <div id="done">OK</div>
  <script>
    localStorage.setItem('manual_login_token', 'user_abc_123');
    fetch('/report', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ logged_in: true })
    });
  </script>
</body>
</html>"""
    check_html = """<!doctype html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body>
  <script>
    document.title = 'token=' + (localStorage.getItem('manual_login_token') || 'missing');
  </script>
</body>
</html>"""
    profile_dir = tmp_path / "manual_session"
    blank_dir = tmp_path / "blank_session"

    blank_info = open_interactive_browser(
        None,
        user_data_dir=str(blank_dir),
        headless=True,
        max_idle_seconds=0.6,
    )
    assert blank_info["ok"] is True
    assert blank_info["engine"] == "patchright.chrome"

    with _local_test_server(
        {
            "/login": (200, "text/html; charset=utf-8", login_html),
            "/check": (200, "text/html; charset=utf-8", check_html),
        }
    ) as (base_url, reports):
        info = open_interactive_browser(
            f"{base_url}/login",
            user_data_dir=str(profile_dir),
            headless=True,
            max_idle_seconds=1.2,
        )
        assert info["ok"] is True
        assert info["engine"] == "patchright.chrome"
        assert info["last_url"].startswith(f"{base_url}/login")
        assert reports and reports[0]["logged_in"] is True

        res = run_ios_visit_and_click(
            IOSClickConfig(
                url=f"{base_url}/check",
                probe_only=True,
                user_data_dir=str(profile_dir),
                post_click_wait_ms=100,
            )
        )
        assert res.ok is True
        assert res.page_title == "token=user_abc_123"


def test_webkit_storage_state_fallback_detection(monkeypatch, tmp_path) -> None:
    profile = tmp_path / "wk_prof"
    profile.mkdir()

    monkeypatch.setattr("tools.ios_webkit.runner._playwright_version_tuple", lambda: (1, 58))
    assert _needs_webkit_storage_state_fallback("webkit", "http://127.0.0.1:7890", str(profile)) is True
    assert _needs_webkit_storage_state_fallback("webkit", None, str(profile)) is False
    assert _needs_webkit_storage_state_fallback("chrome", "http://127.0.0.1:7890", str(profile)) is False

    (profile / "storage_state.json").write_text('{"cookies":[],"origins":[]}', encoding="utf-8")
    assert _needs_webkit_storage_state_fallback("webkit", None, str(profile)) is True

    monkeypatch.setattr("tools.ios_webkit.runner._playwright_version_tuple", lambda: (1, 65))
    assert _needs_webkit_storage_state_fallback("webkit", "http://127.0.0.1:7890", str(profile)) is False


def test_real_webkit_storage_state_fallback_persists_session(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr("tools.ios_webkit.runner._playwright_version_tuple", lambda: (1, 58))
    login_html = """<!doctype html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body>
  <script>localStorage.setItem('wk_token', 'wk_persisted_99');</script>
</body>
</html>"""
    check_html = """<!doctype html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0"></head>
<body>
  <script>document.title = 'wk=' + (localStorage.getItem('wk_token') || 'none');</script>
</body>
</html>"""
    profile_dir = tmp_path / "wk_fallback_profile"
    state_file = profile_dir / "storage_state.json"

    with _local_test_server(
        {
            "/login": (200, "text/html; charset=utf-8", login_html),
            "/check": (200, "text/html; charset=utf-8", check_html),
        }
    ) as (base_url, _):
        # Force fallback activation during local server run via existing state file seed
        profile_dir.mkdir(parents=True, exist_ok=True)
        state_file.write_text('{"cookies":[],"origins":[]}', encoding="utf-8")

        info = open_interactive_browser(
            f"{base_url}/login",
            engine="webkit",
            user_data_dir=str(profile_dir),
            headless=True,
            max_idle_seconds=0.8,
        )
        assert info["ok"] is True
        assert state_file.exists()

        res = run_ios_visit_and_click(
            IOSClickConfig(
                url=f"{base_url}/check",
                engine="webkit",
                probe_only=True,
                user_data_dir=str(profile_dir),
                post_click_wait_ms=100,
            )
        )
        assert res.ok is True
        assert res.page_title == "wk=wk_persisted_99"
