# -*- coding: utf-8 -*-
"""`tools/google_qr_sms/aipax_qr_verify.py` 单元测试（覆盖末段拼接、Fail-Closed 拦截与全链路日志落盘）。"""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import unittest
from typing import Any

os.environ.setdefault("VIRTUAL_SHOP_LOG_DIR", "-")

from tools.google_qr_sms.aipax_qr_verify import (
    AipaxQrClient,
    AipaxQrError,
    _sanitize_raw_payload,
    execute_aipax_short_link,
    extract_verify_short_link,
    is_aipax_error_retryable,
    is_aipax_global_blocker,
    load_aipax_card_code,
    mask_card_code,
    verify_short_link,
)


class _FakeHttpResponse:
    def __init__(self, status: int, payload: Any) -> None:
        self.status = status
        self._raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> "_FakeHttpResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        return None


class _FakeOpener:
    """按调用顺序回放真实抓包结构的 HTTP 响应，并记录每次请求细节。"""

    def __init__(self, routes: list[tuple[str, str, int, Any]]) -> None:
        self.routes = list(routes)
        self.calls: list[dict[str, Any]] = []

    def open(self, req, timeout: float = 20.0):  # noqa: ANN001
        method = req.get_method().upper()
        url = req.full_url
        body = req.data.decode("utf-8") if req.data else ""
        self.calls.append({"method": method, "url": url, "body": json.loads(body) if body else None})
        if not self.routes:
            raise AssertionError(f"Unexpected HTTP call: {method} {url}")
        exp_method, exp_path_substr, status, payload = self.routes.pop(0)
        if exp_method.upper() != method or exp_path_substr not in url:
            raise AssertionError(
                f"Expected {exp_method} *{exp_path_substr}*, got {method} {url}"
            )
        return _FakeHttpResponse(status, payload)


class TestAipaxQrVerify(unittest.TestCase):
    def _live_public_config(self, maintenance: bool = False) -> dict[str, Any]:
        return {
            "ok": True,
            "hkNotice": "第一步：切换香港节点；第二步：重新生成二维码；验证成功才扣额度，失败不扣。",
            "maintenanceMode": maintenance,
            "maintenanceMessage": "系统维护中，请稍后再试",
            "siteTitle": "自助验证助手",
        }

    def _live_service_status(self) -> dict[str, Any]:
        return {"online": True, "queued": 0, "accepting": True, "unified_enabled": True}

    def _live_code_info(
        self,
        *,
        total: int = 5,
        used: int = 0,
        held: int = 0,
        available: int = 5,
        status: str = "active",
        consecutive_fails: int = 0,
    ) -> dict[str, Any]:
        return {
            "ok": True,
            "code": {
                "id": 154,
                "code_preview": "QR-R23M-****-****-HE8D",
                "note": "",
                "quota_total": total,
                "quota_used": used,
                "quota_held": held,
                "quota_available": available,
                "status": status,
                "consecutive_fails": consecutive_fails,
                "expires_at": None,
            },
            "hkNotice": "第一步：切换香港节点",
        }

    def test_extract_short_link_supports_suffix_full_url_and_blocks_garbage(self) -> None:
        # 1. 只填最后一段短码 -> 自动拼接
        self.assertEqual(extract_verify_short_link("DsCE2rRQ"), "https://g.co/verify/DsCE2rRQ")
        self.assertEqual(extract_verify_short_link("  UjaAEySm  "), "https://g.co/verify/UjaAEySm")
        self.assertEqual(extract_verify_short_link("verify/AbC123_xy"), "https://g.co/verify/AbC123_xy")
        # 2. 完整链接或整段文字中提取
        self.assertEqual(extract_verify_short_link("g.co/verify/DsCE2rRQ"), "https://g.co/verify/DsCE2rRQ")
        self.assertEqual(
            extract_verify_short_link("请访问 https://G.CO/verify/AbC123_xy-9 完成验证。"),
            "https://g.co/verify/AbC123_xy-9",
        )
        # 3. 严防误贴卡密、邮箱、普通网址或过短内容
        self.assertEqual(extract_verify_short_link("QR-R23M-RLQP-V5XH-HE8D"), "")
        self.assertEqual(extract_verify_short_link("G2FA-AAAA-BBBB-CCCC"), "")
        self.assertEqual(extract_verify_short_link("GM-UUTD-TTHV-NG55"), "")
        self.assertEqual(extract_verify_short_link("ABCD-1234-EFGH-5678"), "")
        self.assertEqual(extract_verify_short_link("https://accounts.google.com/signin"), "")
        self.assertEqual(extract_verify_short_link("alice@gmail.com"), "")
        self.assertEqual(extract_verify_short_link("123"), "")
        self.assertEqual(extract_verify_short_link("----"), "")
        self.assertEqual(mask_card_code("QR-R23M-RLQP-V5XH-HE8D"), "QR-R23M-****-HE8D")

    def test_reject_invalid_input_and_g2fa_without_network(self) -> None:
        opener = _FakeOpener([])
        cli = AipaxQrClient(opener_factory=lambda _p: opener)

        r1 = verify_short_link(
            "QR-R23M-RLQP-V5XH-HE8D",
            "QR-R23M-RLQP-V5XH-HE8D",
            client=cli,
            jsonl_path=None,
            text_log_path=None,
            echo_console=False,
        )
        self.assertFalse(r1.ok)
        self.assertEqual(r1.error_code, "invalid_short_link")
        self.assertEqual(len(opener.calls), 0)

        r2 = verify_short_link(
            "G2FA-AAAA-BBBB-CCCC",
            "DsCE2rRQ",
            client=cli,
            jsonl_path=None,
            text_log_path=None,
            echo_console=False,
        )
        self.assertFalse(r2.ok)
        self.assertEqual(r2.error_code, "unsupported_card_prefix")
        self.assertEqual(len(opener.calls), 0)

    def test_fail_closed_on_non_hk_ip(self) -> None:
        opener = _FakeOpener(
            [
                ("GET", "/api/public-config", 200, self._live_public_config()),
                ("GET", "/auto-api/public/status", 200, self._live_service_status()),
                ("GET", "/auto-api/public/client-ip", 200, {"ip": "140.235.143.21", "country": "US", "is_hk": False}),
            ]
        )
        cli = AipaxQrClient(opener_factory=lambda _p: opener)
        res = verify_short_link(
            "QR-R23M-RLQP-V5XH-HE8D",
            "DsCE2rRQ",
            client=cli,
            require_hk_ip=True,
            jsonl_path=None,
            text_log_path=None,
            echo_console=False,
        )
        self.assertFalse(res.ok)
        self.assertEqual(res.error_code, "non_hk_ip")
        self.assertFalse(res.billed)
        self.assertEqual(res.verify_link, "https://g.co/verify/DsCE2rRQ")
        self.assertEqual(len(opener.calls), 3)

    def test_fail_closed_on_exhausted_card(self) -> None:
        opener = _FakeOpener(
            [
                ("GET", "/api/public-config", 200, self._live_public_config()),
                ("GET", "/auto-api/public/status", 200, self._live_service_status()),
                ("GET", "/auto-api/public/client-ip", 200, {"ip": "140.235.141.45", "country": "HK", "is_hk": True}),
                ("POST", "/api/code/info", 200, self._live_code_info(used=5, available=0, status="exhausted")),
            ]
        )
        cli = AipaxQrClient(opener_factory=lambda _p: opener)
        res = verify_short_link(
            "QR-R23M-RLQP-V5XH-HE8D",
            "DsCE2rRQ",
            client=cli,
            require_hk_ip=True,
            jsonl_path=None,
            text_log_path=None,
            echo_console=False,
        )
        self.assertFalse(res.ok)
        self.assertEqual(res.error_code, "card_unusable")
        self.assertEqual(len(opener.calls), 4)

    def test_success_flow_with_bare_suffix_logs_both_files_and_redacts_secrets(self) -> None:
        opener = _FakeOpener(
            [
                ("GET", "/api/public-config", 200, self._live_public_config()),
                ("GET", "/auto-api/public/status", 200, self._live_service_status()),
                ("GET", "/auto-api/public/client-ip", 200, {"ip": "140.235.141.45", "country": "HK", "is_hk": True}),
                ("POST", "/api/code/info", 200, self._live_code_info(used=0, available=5)),
                (
                    "POST",
                    "/api/scan",
                    200,
                    {
                        "ok": True,
                        "job_id": "job_001",
                        "job_token": "secret_job_tok_xyz",
                        "job": {"state": "QUEUED", "progress": 15, "is_terminal": False},
                    },
                ),
                (
                    "GET",
                    "/api/jobs/job_001?token=secret_job_tok_xyz",
                    200,
                    {"job": {"state": "SENDING", "progress": 70, "is_terminal": False}},
                ),
                (
                    "GET",
                    "/api/jobs/job_001?token=secret_job_tok_xyz",
                    200,
                    {
                        "job": {
                            "state": "VERIFIED",
                            "progress": 100,
                            "billed": True,
                            "is_terminal": True,
                            "public_message": "验证成功",
                        }
                    },
                ),
                ("POST", "/api/code/info", 200, self._live_code_info(used=1, available=4)),
            ]
        )
        cli = AipaxQrClient(opener_factory=lambda _p: opener)
        clock = [0.0]

        def _sleep(sec: float) -> None:
            clock[0] += sec

        with tempfile.TemporaryDirectory() as tmp:
            jsonl_file = Path(tmp) / "aipax_runs.jsonl"
            text_file = Path(tmp) / "aipax_verify.log"
            old_env = os.environ.pop("VIRTUAL_SHOP_LOG_DIR", None)
            try:
                res = verify_short_link(
                    "QR-R23M-RLQP-V5XH-HE8D",
                    "DsCE2rRQ",  # 仅填最后一段短码
                    run_note="test_account@gmail.com",
                    client=cli,
                    require_hk_ip=True,
                    poll_interval_sec=2.0,
                    timeout_sec=60.0,
                    jsonl_path=jsonl_file,
                    text_log_path=text_file,
                    echo_console=False,
                    sleep_fn=_sleep,
                    monotonic_fn=lambda: clock[0],
                )
            finally:
                if old_env is not None:
                    os.environ["VIRTUAL_SHOP_LOG_DIR"] = old_env

            self.assertTrue(res.ok)
            self.assertTrue(res.billed)
            self.assertEqual(res.verify_link, "https://g.co/verify/DsCE2rRQ")
            self.assertEqual(res.raw_short_input, "DsCE2rRQ")
            self.assertEqual(res.job_id, "job_001")
            self.assertEqual(res.quota_used_delta, 1)
            self.assertEqual(res.consecutive_fails_delta, 0)
            self.assertEqual(res.code_before["available"], 5)
            self.assertEqual(res.code_after["available"], 4)

            # 校验 JSONL 与可读文本日志均落盘、含全轨迹且严禁泄露明文卡密与 job_token
            jsonl_raw = jsonl_file.read_text(encoding="utf-8")
            text_raw = text_file.read_text(encoding="utf-8")
            for content in (jsonl_raw, text_raw):
                self.assertNotIn("QR-R23M-RLQP-V5XH-HE8D", content)
                self.assertNotIn("secret_job_tok_xyz", content)
                self.assertIn("QR-R23M-****-****-HE8D", content)
                self.assertIn("https://g.co/verify/DsCE2rRQ", content)
                self.assertIn("test_account@gmail.com", content)
                self.assertIn(res.run_id, content)

            rec = json.loads(jsonl_raw.strip())
            self.assertEqual(rec["submit_raw"]["job_token"], "***")
            self.assertTrue(any(ev["event"] == "poll_state" for ev in rec["timeline"]))

        # 确认 /api/scan 提交体自动拼成了完整 https://g.co/verify/DsCE2rRQ
        scan_call = opener.calls[4]
        self.assertEqual(
            scan_call["body"],
            {
                "code": "QR-R23M-RLQP-V5XH-HE8D",
                "hk_confirmed": True,
                "verify_link": "https://g.co/verify/DsCE2rRQ",
            },
        )

    def test_failed_job_does_not_bill_and_records_consecutive_fails_delta(self) -> None:
        opener = _FakeOpener(
            [
                ("GET", "/api/public-config", 200, self._live_public_config()),
                ("GET", "/auto-api/public/status", 200, self._live_service_status()),
                ("GET", "/auto-api/public/client-ip", 200, {"ip": "140.235.141.45", "country": "HK", "is_hk": True}),
                ("POST", "/api/code/info", 200, self._live_code_info(used=0, available=5, consecutive_fails=0)),
                (
                    "POST",
                    "/api/scan",
                    200,
                    {"job_id": "job_002", "job_token": "tok_2", "job": {"state": "PROCESSING", "progress": 40}},
                ),
                (
                    "GET",
                    "/api/jobs/job_002?token=tok_2",
                    200,
                    {
                        "job": {
                            "state": "VERIFY_FAILED",
                            "progress": 100,
                            "billed": False,
                            "is_terminal": True,
                            "public_message": "二维码已过期",
                        }
                    },
                ),
                ("POST", "/api/code/info", 200, self._live_code_info(used=0, available=5, consecutive_fails=1)),
            ]
        )
        cli = AipaxQrClient(opener_factory=lambda _p: opener)
        res = verify_short_link(
            "QR-R23M-RLQP-V5XH-HE8D",
            "AbCd1234",
            client=cli,
            require_hk_ip=True,
            sleep_fn=lambda _: None,
            jsonl_path=None,
            text_log_path=None,
            echo_console=False,
        )
        self.assertFalse(res.ok)
        self.assertFalse(res.billed)
        self.assertEqual(res.error_code, "verify_failed")
        self.assertEqual(res.quota_used_delta, 0)
        self.assertEqual(res.consecutive_fails_delta, 1)

    def test_timeout_auto_cancels_and_releases_hold(self) -> None:
        opener = _FakeOpener(
            [
                ("GET", "/api/public-config", 200, self._live_public_config()),
                ("GET", "/auto-api/public/status", 200, self._live_service_status()),
                ("GET", "/auto-api/public/client-ip", 200, {"ip": "140.235.141.45", "country": "HK", "is_hk": True}),
                ("POST", "/api/code/info", 200, self._live_code_info(used=0, available=5)),
                (
                    "POST",
                    "/api/scan",
                    200,
                    {"job_id": "job_003", "job_token": "tok_3", "job": {"state": "POLLING", "progress": 90}},
                ),
                (
                    "GET",
                    "/api/jobs/job_003?token=tok_3",
                    200,
                    {"job": {"state": "POLLING", "progress": 90, "is_terminal": False}},
                ),
                (
                    "POST",
                    "/api/jobs/job_003/cancel?token=tok_3",
                    200,
                    {"ok": True, "status": "cancelled"},
                ),
                ("POST", "/api/code/info", 200, self._live_code_info(used=0, held=0, available=5)),
            ]
        )
        cli = AipaxQrClient(opener_factory=lambda _p: opener)
        clock = [0.0]

        def _sleep(sec: float) -> None:
            clock[0] += sec

        res = verify_short_link(
            "QR-R23M-RLQP-V5XH-HE8D",
            "AbCd1234",
            client=cli,
            require_hk_ip=True,
            poll_interval_sec=5.0,
            timeout_sec=5.0,
            cancel_on_timeout=True,
            sleep_fn=_sleep,
            monotonic_fn=lambda: clock[0],
            jsonl_path=None,
            text_log_path=None,
            echo_console=False,
        )
        self.assertFalse(res.ok)
        self.assertFalse(res.billed)
        self.assertEqual(res.error_code, "poll_timeout")
        self.assertTrue(res.cancelled_on_timeout)
        self.assertEqual(res.code_after["held"], 0)

    def test_readonly_retries_once_but_scan_never_retries(self) -> None:
        attempts = {"cfg": 0, "scan": 0}

        class _FlakyOpener:
            def open(self, req, timeout: float = 20.0):  # noqa: ANN001
                url = req.full_url
                if "/api/public-config" in url:
                    attempts["cfg"] += 1
                    if attempts["cfg"] == 1:
                        raise TimeoutError("simulated read timeout")
                    return _FakeHttpResponse(200, {"ok": True, "maintenanceMode": False})
                if "/api/scan" in url:
                    attempts["scan"] += 1
                    raise TimeoutError("simulated scan timeout")
                raise AssertionError(f"Unexpected url {url}")

        cli = AipaxQrClient(opener_factory=lambda _p: _FlakyOpener())
        cfg = cli.get_public_config()
        self.assertFalse(cfg.maintenance_mode)
        self.assertEqual(attempts["cfg"], 2)

        with self.assertRaises(AipaxQrError) as ctx:
            cli.submit_short_link("QR-R23M-RLQP-V5XH-HE8D", "AbCd1234")
        self.assertEqual(ctx.exception.code, "network_error")
        self.assertEqual(attempts["scan"], 1)

    def test_sanitize_raw_payload_preserves_error_codes_and_masks_cards(self) -> None:
        raw = {
            "ok": False,
            "error": "链接无效",
            "code": "LINK_INVALID",
            "job_token": "tok_secret_123",
            "nested": {
                "code": "QR-R23M-RLQP-V5XH-HE8D",
                "redeem_code": "G2FA-1111-2222-3333",
            },
        }
        cleaned = _sanitize_raw_payload(raw)
        self.assertEqual(cleaned["code"], "LINK_INVALID")
        self.assertEqual(cleaned["job_token"], "***")
        self.assertEqual(cleaned["nested"]["code"], "QR-R23M-****-HE8D")
        self.assertEqual(cleaned["nested"]["redeem_code"], "G2FA-1111-****-3333")

    def test_load_card_code_priority_and_executor_wrapper_and_error_classification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.local.json"
            cfg.write_text(json.dumps({"aipax": {"card_code": "QR-CFG1-2222-3333-4444"}}), encoding="utf-8")
            old_env = os.environ.pop("AIPAX_CARD_CODE", None)
            try:
                self.assertEqual(load_aipax_card_code(config_path=cfg), "QR-CFG1-2222-3333-4444")
                os.environ["AIPAX_CARD_CODE"] = "QR-ENV1-2222-3333-5555"
                self.assertEqual(load_aipax_card_code(config_path=cfg), "QR-ENV1-2222-3333-5555")
                self.assertEqual(load_aipax_card_code("qr-exp1-2222-3333-6666", config_path=cfg), "QR-EXP1-2222-3333-6666")
            finally:
                os.environ.pop("AIPAX_CARD_CODE", None)
                if old_env is not None:
                    os.environ["AIPAX_CARD_CODE"] = old_env

        self.assertTrue(is_aipax_global_blocker("card_unusable"))
        self.assertTrue(is_aipax_global_blocker("non_hk_ip"))
        self.assertTrue(is_aipax_global_blocker("hk_ip_check_network_error"))
        self.assertFalse(is_aipax_error_retryable("card_unusable"))
        self.assertTrue(is_aipax_error_retryable("verify_failed"))
        self.assertTrue(is_aipax_error_retryable("scan_http_400"))

        opener = _FakeOpener(
            [
                ("GET", "/api/public-config", 200, self._live_public_config()),
                ("GET", "/auto-api/public/status", 200, self._live_service_status()),
                ("GET", "/auto-api/public/client-ip", 200, {"ip": "140.235.141.45", "country": "HK", "is_hk": True}),
                ("POST", "/api/code/info", 200, self._live_code_info(used=1, available=4)),
            ]
        )
        cli = AipaxQrClient(opener_factory=lambda _p: opener)
        res = execute_aipax_short_link(
            "g.co/verify/ExecWrap1",
            card_code="QR-R23M-RLQP-V5XH-HE8D",
            client=cli,
            dry_run=True,
            echo_console=False,
            jsonl_path=None,
            text_log_path=None,
        )
        self.assertTrue(res.ok)
        self.assertEqual(res.verify_link, "https://g.co/verify/ExecWrap1")


if __name__ == "__main__":
    unittest.main()
