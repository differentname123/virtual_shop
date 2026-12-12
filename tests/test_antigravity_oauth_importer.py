# -*- coding: utf-8 -*-
"""Unit tests for simplified single-flow tools/antigravity_oauth_importer.py."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set

import pytest

from tools import antigravity_oauth_importer as mod


class _FakeResponse:
    def __init__(self, status_code: int = 200, json_data: Any = None, text: str = "") -> None:
        self.status_code = status_code
        self._json_data = json_data
        self.text = text

    def json(self) -> Any:
        if isinstance(self._json_data, Exception):
            raise self._json_data
        if self._json_data is None:
            raise ValueError("no json")
        return self._json_data


class _FakeSession:
    def __init__(self, handler) -> None:
        self.trust_env = True
        self.calls: List[Dict[str, Any]] = []
        self._handler = handler

    def request(self, method: str, url: str, headers=None, timeout=None):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers or {}),
                "timeout": timeout,
            }
        )
        return self._handler(method, url, headers or {})


class _FakeProcess:
    def __init__(self, poll_sequence: Optional[List[Optional[int]]] = None) -> None:
        self._poll_sequence = list(poll_sequence or [None])
        self._idx = 0
        self.pid = 99999

    def poll(self) -> Optional[int]:
        if self._idx < len(self._poll_sequence):
            val = self._poll_sequence[self._idx]
            self._idx += 1
            return val
        return self._poll_sequence[-1]


class _FakeClient:
    def __init__(
        self,
        email_snapshots: Sequence[Set[str]],
        oauth_urls: Optional[Sequence[Any]] = None,
    ) -> None:
        self._snapshots = [set(s) for s in email_snapshots]
        self._snap_idx = 0
        self._oauth_urls = list(oauth_urls or [])
        self._oauth_idx = 0
        self.get_oauth_calls = 0

    def get_account_emails(self) -> Set[str]:
        if self._snap_idx < len(self._snapshots):
            val = set(self._snapshots[self._snap_idx])
            self._snap_idx += 1
            return val
        return set(self._snapshots[-1])

    def get_oauth_url(self) -> str:
        self.get_oauth_calls += 1
        item = self._oauth_urls[self._oauth_idx]
        self._oauth_idx += 1
        if isinstance(item, Exception):
            raise item
        return str(item)


# ---------------------------------------------------------------------------
# 1. Source invariants & preserved 44 user directories
# ---------------------------------------------------------------------------
def test_source_has_no_oauth_start_no_argparse_no_env_vars_and_keeps_44_dirs() -> None:
    src = Path(mod.__file__).read_text(encoding="utf-8")
    assert "argparse" not in src
    assert "ANTIGRAVITY_" not in src
    assert "/oauth/start" not in src
    assert len(mod.ACCOUNT_DIRS) == 44
    assert bool(mod.ADMIN_TOKEN)
    assert mod.ACCOUNT_DIRS[0].endswith("cambellcliona_gmail_com")
    assert mod.ACCOUNT_DIRS[-1].endswith("fernandoquinteros518_gmail_com")


def test_dedupe_and_infer_email(tmp_path: Path) -> None:
    d1 = tmp_path / "a_gmail_com"
    d2 = tmp_path / "b_gmail_com"
    assert mod.dedupe_account_dirs([str(d1), " ", str(d1), str(d2)]) == [str(d1), str(d2)]
    assert mod.infer_expected_email(r"W:\temp\google_accounts\zhuy90627_gmail_com") == "zhuy90627@gmail.com"
    assert mod.infer_expected_email(r"W:\temp\google_accounts\work_outlook_com") is None


# ---------------------------------------------------------------------------
# 2. Isolated Chrome command builder
# ---------------------------------------------------------------------------
def test_build_chrome_command_uses_isolated_profile_and_new_window() -> None:
    cmd = mod.build_chrome_command(
        chrome_exe=r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        user_data_dir=r"W:\temp\google_accounts\pesnellkristek_gmail_com",
        url="https://accounts.google.com/o/oauth2/v2/auth?state=1",
        proxy_server="http://127.0.0.1:7890",
    )
    joined = " ".join(cmd)
    assert any(arg.startswith("--user-data-dir=") and "pesnellkristek_gmail_com" in arg for arg in cmd)
    assert "--profile-directory=Default" in cmd
    assert "--new-window" in cmd
    assert "--no-first-run" in cmd
    assert "--no-default-browser-check" in cmd
    assert "--disable-restore-session-state" in cmd
    assert "--proxy-server=http://127.0.0.1:7890" in cmd
    assert "--proxy-bypass-list=localhost;127.0.0.1" in cmd
    assert "remote-debugging" not in joined
    assert "enable-automation" not in joined
    assert cmd[-1] == "https://accounts.google.com/o/oauth2/v2/auth?state=1"


# ---------------------------------------------------------------------------
# 3. AntigravityClient (read-only URL fetch & account listing)
# ---------------------------------------------------------------------------
def test_client_get_account_emails_and_read_only_oauth_url_fallback() -> None:
    def handler(method, url, headers):
        assert method == "GET"
        if url == "http://127.0.0.1:8045/api/accounts":
            return _FakeResponse(200, json_data={"data": [{"email": "UserA@Gmail.com "}]})
        if url == "http://127.0.0.1:8045/auth/url":
            # SPA HTML fallback should be ignored cleanly
            return _FakeResponse(200, json_data=ValueError("html"), text="<!doctype html><html></html>")
        if url == "http://127.0.0.1:8045/api/auth/url":
            return _FakeResponse(
                200,
                json_data={"url": "https://accounts.google.com/o/oauth2/v2/auth?state=api_ok"},
            )
        raise AssertionError(url)

    sess = _FakeSession(handler)
    client = mod.AntigravityClient(
        api_origin="http://127.0.0.1:8045/api",
        admin_token="tok-123",
        session=sess,  # type: ignore[arg-type]
    )
    assert sess.trust_env is False
    assert client.origin == "http://127.0.0.1:8045"
    assert client.get_account_emails() == {"usera@gmail.com"}
    assert client.get_oauth_url() == "https://accounts.google.com/o/oauth2/v2/auth?state=api_ok"
    assert sess.calls[0]["headers"]["Authorization"] == "Bearer tok-123"
    assert sess.calls[0]["headers"]["x-admin-token"] == "tok-123"


def test_client_raises_unavailable_when_no_readonly_endpoint_and_auth_on_401() -> None:
    client_401 = mod.AntigravityClient(
        session=_FakeSession(lambda *_a: _FakeResponse(401, text="denied"))  # type: ignore[arg-type]
    )
    with pytest.raises(mod.AntigravityAuthError) as exc_401:
        client_401.get_account_emails()
    assert "ADMIN_TOKEN" in str(exc_401.value)

    client_404 = mod.AntigravityClient(
        session=_FakeSession(lambda *_a: _FakeResponse(404, text="not found"))  # type: ignore[arg-type]
    )
    with pytest.raises(mod.OAuthUrlUnavailableError):
        client_404.get_oauth_url()


# ---------------------------------------------------------------------------
# 4. Single pipeline orchestration
# ---------------------------------------------------------------------------
def test_run_import_batch_skips_imported_opens_isolated_chrome_and_detects_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mod.time, "sleep", lambda _s: None)

    d_existing = tmp_path / "already_gmail_com"
    d_existing.mkdir()
    d_missing = tmp_path / "missing_gmail_com"
    d_ok = tmp_path / "pesnellkristek_gmail_com"
    d_ok.mkdir()
    d_mismatch = tmp_path / "wgkhwv_gmail_com"
    d_mismatch.mkdir()

    client = _FakeClient(
        email_snapshots=[
            {"already@gmail.com"},
            {"already@gmail.com"},
            {"already@gmail.com", "pesnellkristek@gmail.com"},
            {"already@gmail.com", "pesnellkristek@gmail.com"},
            {"already@gmail.com", "pesnellkristek@gmail.com", "other@gmail.com"},
        ],
        oauth_urls=[
            "https://accounts.google.com/o/oauth2/v2/auth?state=ok",
            "https://accounts.google.com/o/oauth2/v2/auth?state=mis",
        ],
    )

    launched: List[List[str]] = []
    closed: List[Any] = []
    summary = mod.run_import_batch(
        [str(d_existing), str(d_missing), str(d_ok), str(d_mismatch)],
        client=client,  # type: ignore[arg-type]
        chrome_exe="chrome.exe",
        poll_interval=0.3,
        wait_timeout=10.0,
        next_delay=0.0,
        launcher=lambda cmd: launched.append(list(cmd)) or _FakeProcess(),
        closer=lambda p: closed.append(p),
    )

    assert len(launched) == 2
    assert any(f"--user-data-dir={d_ok}" in arg for arg in launched[0])
    assert any(f"--user-data-dir={d_mismatch}" in arg for arg in launched[1])
    assert len(closed) == 2
    assert summary == {
        "already_imported": 1,
        "missing_dir": 1,
        "imported": 1,
        "imported_mismatch": 1,
    }


def test_run_import_batch_switches_to_clipboard_when_readonly_url_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mod.time, "sleep", lambda _s: None)

    d1 = tmp_path / "pesnellkristek_gmail_com"
    d2 = tmp_path / "wgkhwv_gmail_com"
    d1.mkdir()
    d2.mkdir()

    client = _FakeClient(
        email_snapshots=[
            set(),
            set(),
            {"pesnellkristek@gmail.com"},
            {"pesnellkristek@gmail.com"},
            {"pesnellkristek@gmail.com", "wgkhwv@gmail.com"},
        ],
        oauth_urls=[mod.OAuthUrlUnavailableError("404")],
    )

    clip_iter = iter(
        [
            "",
            "https://accounts.google.com/o/oauth2/v2/auth?state=c1",
            "https://accounts.google.com/o/oauth2/v2/auth?state=c1",
            "https://accounts.google.com/o/oauth2/v2/auth?state=c2",
        ]
    )
    launched: List[List[str]] = []
    summary = mod.run_import_batch(
        [str(d1), str(d2)],
        client=client,  # type: ignore[arg-type]
        chrome_exe="chrome.exe",
        poll_interval=0.3,
        wait_timeout=5.0,
        next_delay=0.0,
        launcher=lambda cmd: launched.append(list(cmd)) or _FakeProcess(),
        closer=lambda _p: None,
        clipboard_reader=lambda: next(clip_iter, ""),
    )

    assert client.get_oauth_calls == 1
    assert len(launched) == 2
    assert any(f"--user-data-dir={d1}" in arg for arg in launched[0])
    assert any(f"--user-data-dir={d2}" in arg for arg in launched[1])
    assert summary == {"imported": 2}
