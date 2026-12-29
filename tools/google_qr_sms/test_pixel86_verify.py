# -*- coding: utf-8 -*-
"""`tools/google_qr_sms/pixel86_verify.py` 单元测试（覆盖契约、Cookie 导出规范、安全重试与 Fail-Closed）。"""
from __future__ import annotations

import json
import unittest

from tools.google_qr_sms.pixel86_verify import (
    CardCapability,
    Pixel86Client,
    Pixel86Error,
    convert_playwright_cookies_to_editor_json,
    infer_email_from_profile_dir,
    validate_account_line_for_card,
    verify_with_86ai,
)


class _StubOpener:
    """确定性 HTTP 桩，按调用队列返回 `(status, headers, json_or_str)`。"""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def __call__(self, method, url, data_bytes, headers, timeout):
        body = json.loads(data_bytes.decode("utf-8")) if data_bytes else None
        self.calls.append((method, url, body, headers))
        status, resp_hdrs, payload = self.handler(method, url, body, headers, len(self.calls))
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        return status, resp_hdrs, text


def _make_card_responses(card_code: str, *, total=1, used=0, supports_cookie=True, is_short_link=False, card_type=105):
    def handle_common(method, url, body, headers):
        if url.endswith("/cards/input-mode"):
            return 200, {}, {
                "success": True,
                "data": {
                    "mode": "short_link" if is_short_link else "account",
                    "is_short_link": is_short_link,
                    "supports_cookie": supports_cookie,
                    "card_type": card_type,
                },
            }
        if url.endswith("/cards/batch_status"):
            return 200, {}, {
                "success": True,
                "data": {
                    "items": [
                        {
                            "code": card_code,
                            "total_quota": total,
                            "used_quota": used,
                            "status": 1,
                            "status_desc": "启用",
                        }
                    ]
                },
            }
        if url.endswith("/cards/submission-confirmation"):
            return 200, {}, {"success": True, "data": {"type": card_type, "message": "不支持备用码提交，协议登陆支持2FA登陆 支持CK登陆"}}
        if f"/tasks/card/{card_code}" in url:
            return 200, {}, {"success": True, "data": {"card_code_obj": {"type": card_type, "type_name": "协议反重力过验（1-4次全过）"}}}
        return None

    return handle_common


class Pixel86VerifyTests(unittest.TestCase):
    def test_cookie_conversion_filters_google_and_checks_auth(self):
        cookies = [
            {"name": "SID", "value": "abc", "domain": ".google.com", "path": "/", "expires": 1899999999, "httpOnly": False, "secure": True, "sameSite": "None"},
            {"name": "other", "value": "xyz", "domain": ".example.com", "path": "/", "expires": -1, "httpOnly": True, "secure": False, "sameSite": "Lax"},
        ]
        raw_json, count, auth = convert_playwright_cookies_to_editor_json(cookies, email="a@gmail.com")
        parsed = json.loads(raw_json)
        self.assertEqual(count, 1)
        self.assertEqual(auth, ["SID"])
        self.assertEqual(parsed["email"], "a@gmail.com")
        self.assertEqual(parsed["authuser"], 0)
        self.assertEqual(parsed["cookies"][0]["sameSite"], "no_restriction")
        self.assertFalse(parsed["cookies"][0]["session"])

        with self.assertRaises(Pixel86Error) as ctx:
            convert_playwright_cookies_to_editor_json(
                [{"name": "NID", "value": "1", "domain": ".google.com", "path": "/"}],
                email="a@gmail.com",
            )
        self.assertEqual(ctx.exception.code, "NOT_LOGGED_IN_COOKIES")

    def test_account_validation_rejects_backup_code_for_type_105(self):
        cap = CardCapability(
            card_code="TESTCARD",
            mode="account",
            card_type=105,
            is_short_link=False,
            supports_cookie=True,
            total_quota=1,
            used_quota=0,
            status=1,
            confirm_message="不支持备用码提交",
        )
        with self.assertRaises(Pixel86Error) as ctx:
            validate_account_line_for_card("u@gmail.com|pass|12345678", cap)
        self.assertEqual(ctx.exception.code, "BACKUP_CODE_NOT_SUPPORTED")

        ok_line = validate_account_line_for_card("u@gmail.com----pass----" + "A" * 32, cap)
        self.assertEqual(ok_line, "u@gmail.com|pass|" + "A" * 32)

    def test_cookie_submit_retry_then_succeed(self):
        state = {"submit_n": 0, "poll_n": 0, "used": 0, "tasks": []}

        def handler(method, url, body, headers, idx):
            common = _make_card_responses("CARD1", total=1, used=state["used"])(method, url, body, headers)
            if common is not None:
                return common
            if method == "GET" and "/api/v1/tasks?" in url:
                return 200, {}, {"success": True, "code": "OK", "data": {"items": list(state["tasks"])}}
            if method == "POST" and url.endswith("/tasks/submit-cookies"):
                state["submit_n"] += 1
                tid = 100 + state["submit_n"]
                state["tasks"].insert(0, {"id": tid, "status": 1, "status_name": "等待中", "result": ""})
                return 200, {}, {"success": True, "message": "提交成功"}
            if method == "GET" and "/api/v1/tasks/101" in url:
                return 200, {}, {"success": True, "code": "OK", "data": {"id": 101, "status": 4, "status_name": "失败", "result": "节点波动超时"}}
            if method == "GET" and "/api/v1/tasks/102" in url:
                state["poll_n"] += 1
                if state["poll_n"] == 1:
                    return 200, {}, {"success": True, "code": "OK", "data": {"id": 102, "status": 2, "status_name": "处理中", "result": ""}}
                state["used"] = 1
                return 200, {}, {"success": True, "code": "OK", "data": {"id": 102, "status": 3, "status_name": "已完成", "result": "解锁成功"}}
            raise AssertionError(f"Unexpected call: {method} {url}")

        opener = _StubOpener(handler)
        client = Pixel86Client(opener=opener)
        res = verify_with_86ai(
            "CARD1",
            cookie_item={"email": "t@gmail.com", "authUser": "u/0", "rawJson": '{"cookies":[{"name":"SID","value":"1"}]}', "fileName": "t.json"},
            retry_on_fail=True,
            max_attempts=3,
            client=client,
            sleep_fn=lambda _: None,
            log_fn=lambda _: None,
        )
        self.assertTrue(res.ok)
        self.assertEqual(res.task_id, 102)
        self.assertEqual(res.status, 3)
        self.assertEqual(len(res.attempts), 2)
        self.assertEqual(res.remaining_quota_after, 0)

    def test_deterministic_failure_stops_without_retry(self):
        state = {"tasks": []}

        def handler(method, url, body, headers, idx):
            common = _make_card_responses("CARD2", total=1, used=0)(method, url, body, headers)
            if common is not None:
                return common
            if method == "GET" and "/api/v1/tasks?" in url:
                return 200, {}, {"success": True, "code": "OK", "data": {"items": list(state["tasks"])}}
            if method == "POST" and url.endswith("/tasks/submit-cookies"):
                state["tasks"].insert(0, {"id": 201, "status": 1, "status_name": "等待中", "result": ""})
                return 200, {}, {"success": True, "data": {"task_ids": [201]}}
            if method == "GET" and "/api/v1/tasks/201" in url:
                return 200, {}, {"success": True, "code": "OK", "data": {"id": 201, "status": 4, "status_name": "失败", "result": "账号已封禁"}}
            raise AssertionError(f"Unexpected call: {method} {url}")

        client = Pixel86Client(opener=_StubOpener(handler))
        res = verify_with_86ai(
            "CARD2",
            cookie_item={"email": "b@gmail.com", "authUser": "u/0", "rawJson": '{"cookies":[{"name":"SID","value":"1"}]}', "fileName": "b.json"},
            retry_on_fail=True,
            max_attempts=3,
            client=client,
            sleep_fn=lambda _: None,
            log_fn=lambda _: None,
        )
        self.assertFalse(res.ok)
        self.assertEqual(len(res.attempts), 1)
        self.assertEqual(res.remaining_quota_after, 1)

    def test_infer_email(self):
        self.assertEqual(infer_email_from_profile_dir(r"W:\temp\mingyangliang63_gmail_com"), "mingyangliang63@gmail.com")


if __name__ == "__main__":
    unittest.main()
