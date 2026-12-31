# -*- coding: utf-8 -*-
"""独立无状态白标核验壳（积木 4）离线单测：验证 5 接口透传、域名脱敏、?card= 页面与限频。"""
from __future__ import annotations

import json
import unittest

from fastapi.testclient import TestClient
import httpx

from tools.antigravity_shell.app import create_shell_app


class AntigravityShellTest(unittest.TestCase):
    def test_five_endpoints_and_domain_masking(self) -> None:
        seen: list[tuple[str, str, dict]] = []

        def handler(req: httpx.Request) -> httpx.Response:
            body = json.loads(req.content.decode("utf-8")) if req.content else {}
            seen.append((req.method, req.url.path, body))
            if req.url.path == "/api/site":
                return httpx.Response(
                    200,
                    json={
                        "ok": True,
                        "site_name": "上游原站名",
                        "enabled": True,
                        "closed": False,
                        "notice": "请访问 https://antigravity.88888888ai.com 查看",
                        "active_channel": 2,
                        "channel_name": "渠道二",
                    },
                )
            if req.url.path == "/api/card":
                if body.get("card") == "AG-BAD":
                    return httpx.Response(404, json={"ok": False, "error": "卡密不存在 https://antigravity.88888888ai.com"})
                return httpx.Response(
                    200,
                    json={
                        "ok": True,
                        "code": body.get("card"),
                        "status": "unused",
                        "status_text": "可使用",
                        "swappable": True,
                        "tasks": [],
                    },
                )
            if req.url.path == "/api/submit":
                return httpx.Response(
                    200,
                    json={
                        "ok": True,
                        "code": body.get("card"),
                        "status": "running",
                        "status_text": "验证中",
                        "tasks": [{"id": 88, "status": "queued", "cancelable": True, "link": body.get("link", "")}],
                    },
                )
            if req.url.path == "/api/cancel":
                return httpx.Response(
                    200,
                    json={"ok": True, "code": body.get("card"), "status": "unused", "tasks": []},
                )
            if req.url.path == "/api/swap":
                return httpx.Response(
                    200,
                    json={"ok": True, "code": f"{body.get('card')}-ABCD", "status": "unused", "swappable": False, "tasks": []},
                )
            return httpx.Response(404)

        upstream_client = httpx.Client(transport=httpx.MockTransport(handler))
        app = create_shell_app(
            upstream_base="https://antigravity.88888888ai.com",
            brand_name="自有白标核验台",
            http_client=upstream_client,
        )
        tc = TestClient(app)

        # 1. 首页白标与健康检查
        self.assertEqual(tc.get("/healthz").json()["brand"], "自有白标核验台")
        html_resp = tc.get("/?card=AG-1111")
        self.assertEqual(html_resp.status_code, 200)
        self.assertIn("自有白标核验台", html_resp.text)
        self.assertNotIn("88888888ai", html_resp.text)

        # 2. /api/site 站点名替换为自有品牌，公告中上游域名被脱敏
        site = tc.get("/api/site").json()
        self.assertEqual(site["site_name"], "自有白标核验台")
        self.assertNotIn("88888888ai", site["notice"])

        # 3. /api/card 无效卡报错中的上游域名也被脱敏
        bad = tc.post("/api/card", json={"card": "AG-BAD"})
        self.assertEqual(bad.status_code, 404)
        self.assertNotIn("88888888ai", bad.json()["error"])

        # 4. 有效卡查卡 -> 提交短链 -> 取消排队 -> 换卡全闭环
        c_ok = tc.post("/api/card", json={"card": "AG-1111-2222"})
        self.assertEqual(c_ok.status_code, 200)
        self.assertEqual(c_ok.json()["status"], "unused")

        sub = tc.post("/api/submit", json={"card": "AG-1111-2222", "method": "link", "link": "https://g.co/verify/TestLink"})
        self.assertEqual(sub.status_code, 200)
        self.assertEqual(sub.json()["status"], "running")

        can = tc.post("/api/cancel", json={"card": "AG-1111-2222", "task": 88})
        self.assertEqual(can.status_code, 200)
        self.assertEqual(can.json()["status"], "unused")

        swp = tc.post("/api/swap", json={"card": "AG-1111-2222"})
        self.assertEqual(swp.status_code, 200)
        self.assertEqual(swp.json()["code"], "AG-1111-2222-ABCD")
        upstream_client.close()

    def test_rate_limiter_blocks_burst(self) -> None:
        upstream_client = httpx.Client(
            transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"ok": True, "enabled": True}))
        )
        app = create_shell_app(rate_limit_per_min=5, http_client=upstream_client)
        tc = TestClient(app)
        for _ in range(5):
            self.assertEqual(tc.get("/api/site").status_code, 200)
        blocked = tc.get("/api/site")
        self.assertEqual(blocked.status_code, 429)
        upstream_client.close()


if __name__ == "__main__":
    unittest.main()
