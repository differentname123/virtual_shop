# -*- coding: utf-8 -*-
"""core/human_http.py 拟人化长连接、域名级节流、风控冷却与只读合并缓存全量离线单测。"""
from __future__ import annotations

import http.server
import json
import os
import re
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from core.config_loader import get_source_proxy_url, invalidate_config_cache
from core.human_http import (
    CHROME_USER_AGENT,
    HostCooldownError,
    HostTrafficGuard,
    HumanSessionPool,
    READ_CACHE,
    SESSION_POOL,
    SharedReadCache,
    build_browser_headers,
    resolve_pacing_for_host,
)
from fulfillment.adapters.faka_16688 import Faka16688UpstreamAdapter
from fulfillment.direct_buy import DirectBuyService
from fulfillment.ops import FulfillmentOpsService
from fulfillment.store import MemoryFulfillmentStore


class TestHumanHttpGovernance(unittest.TestCase):
    def setUp(self) -> None:
        READ_CACHE.clear()

    def test_host_pacing_serializes_same_host_and_isolates_cooldowns(self) -> None:
        guard = HostTrafficGuard()

        # 高敏站点自动匹配 0.65s+ 拟人节流，本地回环 0s 不拖慢本机测试
        iv_16688, jit_16688 = resolve_pacing_for_host("https://www.16688.com.cn/shopApi/goods/detail")
        self.assertGreaterEqual(iv_16688, 0.6)
        self.assertGreater(jit_16688, 0.0)
        self.assertEqual(resolve_pacing_for_host("http://127.0.0.1:8888/manage"), (0.0, 0.0))

        # 并发 3 条线程打同一域名：必须自动串行错峰（不允许同一时刻撞车）
        timestamps: list[float] = []
        ts_lock = threading.Lock()

        def worker() -> None:
            guard.wait_turn("https://www.16688.com.cn/test", min_interval=0.06, max_jitter=0.02)
            with ts_lock:
                timestamps.append(time.monotonic())

        threads = [threading.Thread(target=worker) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)

        self.assertEqual(len(timestamps), 3)
        timestamps.sort()
        self.assertGreaterEqual(timestamps[1] - timestamps[0], 0.045)
        self.assertGreaterEqual(timestamps[2] - timestamps[1], 0.045)

        # 域名级风控冷却隔离：wzyp.cn 触发 403 WAF 冷却后立刻本地拒发，但 16688 完全不受连坐
        dur = guard.trip_cooldown("https://wzyp.cn/merchantApi/Goods/list", kind="waf_403", reason="ESA 403")
        self.assertGreaterEqual(dur, 300.0)
        with self.assertRaises(HostCooldownError) as ctx:
            guard.wait_turn("https://wzyp.cn/shopApi/Shop/goodsInfo")
        self.assertEqual(ctx.exception.host, "wzyp.cn")
        self.assertGreater(ctx.exception.remaining_seconds, 200)

        # 不同域名严格隔离：16688 照常放行
        guard.wait_turn("https://www.16688.com.cn/shopApi/goods/detail", min_interval=0.0, max_jitter=0.0)
        snap = guard.snapshot()
        self.assertEqual(snap["blocked_by_cooldown"], 1)
        self.assertEqual(len(snap["active_cooldowns"]), 1)
        self.assertEqual(snap["active_cooldowns"][0]["host"], "wzyp.cn")

    def test_shared_read_cache_singleflight_and_never_caches_failures(self) -> None:
        cache = SharedReadCache(max_entries=16)
        calls = {"n": 0}
        barrier = threading.Barrier(4)
        results: list[dict] = []
        res_lock = threading.Lock()

        def slow_fetch() -> dict:
            calls["n"] += 1
            time.sleep(0.06)
            return {"ok": True, "val": calls["n"]}

        def worker() -> None:
            barrier.wait()
            r = cache.get_or_fetch("k:goods:G1", ttl_seconds=10.0, fetch_fn=slow_fetch, should_cache=lambda x: x["ok"])
            with res_lock:
                results.append(r)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)

        # 4 个并发请求合并成 1 次真实上游调用！
        self.assertEqual(calls["n"], 1)
        self.assertEqual(len(results), 4)
        self.assertTrue(all(r["val"] == 1 for r in results))

        # 绝不缓存失败结果（AGENTS.md §八.2）
        fail_calls = {"n": 0}

        def failing_fetch() -> dict:
            fail_calls["n"] += 1
            return {"ok": False, "err": "transient"}

        cache.get_or_fetch("k:bad", ttl_seconds=60.0, fetch_fn=failing_fetch, should_cache=lambda x: x["ok"])
        cache.get_or_fetch("k:bad", ttl_seconds=60.0, fetch_fn=failing_fetch, should_cache=lambda x: x["ok"])
        self.assertEqual(fail_calls["n"], 2)

        # 前缀失效
        removed = cache.invalidate_prefix("k:goods:")
        self.assertEqual(removed, 1)

    def test_keepalive_session_pool_reuses_same_key_and_isolates_accounts(self) -> None:
        pool = HumanSessionPool(max_sessions=8, idle_ttl_seconds=60.0)
        try:
            c1 = pool.get_httpx_client("acct:main")
            c2 = pool.get_httpx_client("acct:main")
            c_other = pool.get_httpx_client("acct:bak")
            self.assertIs(c1, c2)
            self.assertIsNot(c1, c_other)
            self.assertEqual(c1.headers.get("user-agent"), CHROME_USER_AGENT)

            hdrs = build_browser_headers("https://www.16688.com.cn/shopApi/goods/detail")
            self.assertEqual(hdrs["Sec-Fetch-Site"], "same-origin")
            self.assertEqual(hdrs["Origin"], "https://www.16688.com.cn")
            self.assertNotIn("virtual-shop", hdrs["User-Agent"].lower())
        finally:
            pool.close_all()
        self.assertEqual(pool.snapshot()["httpx_keepalive_clients"], 0)

    def test_16688_create_direct_buy_reuses_prefetched_quote_zero_duplicate_calls(self) -> None:
        """验证自营直采建单复用已核验的 quote 结果：goods/detail、payment/list、quotePrice、order/create 各仅发 1 次！"""
        counts: dict[str, int] = {}

        def handler(req: httpx.Request) -> httpx.Response:
            counts[req.url.path] = counts.get(req.url.path, 0) + 1
            if req.url.path == "/shopApi/goods/detail":
                return httpx.Response(
                    200,
                    json={
                        "code": 1,
                        "data": {
                            "goods_no": "G99",
                            "shop_no": "S9",
                            "name": "测试单品",
                            "price": "5.00",
                            "stock_available_quantity": 20,
                            "stock_available_status": "high",
                            "limit_quantity": 1,
                        },
                    },
                )
            if req.url.path == "/shopApi/payment/list":
                return httpx.Response(200, json={"code": 1, "data": [{"id": 1, "name": "支付宝", "paytype": {"code": "alipay"}}]})
            if req.url.path == "/shopApi/payment/quotePrice":
                return httpx.Response(
                    200,
                    json={"code": 1, "data": {"unit_price": "5.00", "goods_amount": "5.00", "fee": "0.00", "total_amount": "5.00"}},
                )
            if req.url.path == "/shopApi/order/create":
                return httpx.Response(
                    200,
                    json={"code": 1, "data": {"trade_no": "FF_SINGLE_1", "pay_url": "https://pay.test/1"}},
                )
            return httpx.Response(404)

        mock_http = httpx.Client(transport=httpx.MockTransport(handler))
        svc = DirectBuyService(
            MemoryFulfillmentStore(),
            adapter_factory=lambda _p: Faka16688UpstreamAdapter(config={"base_url": "https://www.16688.com.cn"}, http_client=mock_http),
        )
        res = svc.create_direct_buy_job(
            platform="faka_16688",
            source_goods_id="G99",
            quantity=1,
            contact_email="one@test.com",
            dest_type="RECORD_ONLY",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(counts.get("/shopApi/goods/detail"), 1)
        self.assertEqual(counts.get("/shopApi/payment/list"), 1)
        self.assertEqual(counts.get("/shopApi/payment/quotePrice"), 1)
        self.assertEqual(counts.get("/shopApi/order/create"), 1)
        mock_http.close()

    def test_ops_inspect_downstream_account_read_cache_and_force_refresh(self) -> None:
        """验证收款账号巡检默认 45s 只读缓存（连点不重复打上游），显式 force_refresh=True 穿透缓存。"""
        from channels.schema import ChannelGoods, ChannelHealthResult

        calls = {"n": 0}

        class _CountingClient:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return None

            def verify_auth(self):
                calls["n"] += 1
                return ChannelHealthResult(platform="faka_16688", ok=True, merchant_id="M1", auth_valid=True, detail="在线")

            def list_goods(self, **_kw):
                return 1, [ChannelGoods(platform="faka_16688", goods_id="G1", name="自营", price=10.0, status=1, stock_count=5)]

        fake_accounts = {"acct_c": {"platform": "faka_16688", "alias": "测试店", "token": "tok_cache_1"}}
        ops = FulfillmentOpsService(MemoryFulfillmentStore(), None)
        with patch("fulfillment.ops.load_channel_accounts", return_value=fake_accounts), patch(
            "channels.registry.create_channel_client_for_account", return_value=_CountingClient()
        ):
            r1 = ops.inspect_downstream_account("acct_c", force_refresh=False)
            r2 = ops.inspect_downstream_account("acct_c", force_refresh=False)
            self.assertTrue(r1["ok"] and r2["ok"])
            self.assertEqual(calls["n"], 1)  # 第 2 次命中缓存，0 次上游请求！

            r3 = ops.inspect_downstream_account("acct_c", force_refresh=True)
            self.assertTrue(r3["ok"])
            self.assertEqual(calls["n"], 2)  # 显式点刷新穿透缓存

    def test_curl_cffi_fingerprint_consistency_xhr_cleanup_and_dynamic_waf_cookie_merge(self) -> None:
        """
        本地真实回环实证单测：
        1. `curl_cffi` 发起 JSON POST 时，原生 `User-Agent` 版本/系统与 `sec-ch-ua`/`sec-ch-ua-platform` 严格一致；
        2. 导航专用头 `Sec-Fetch-User` 与 `Upgrade-Insecure-Requests` 已被剥离；
        3. 服务端动态下发 `acw_tc` / `cdn_sec_tc` 后，即便调用方持续传静态 Cookie，动态 WAF 令牌仍无重复生效；
        4. 当调用方换新登录态 Cookie（重新登录）时，新登录 Cookie 生效且 WAF 令牌保留；
        5. 连续 3 次请求全部复用同一条底层 TCP 连接（客户端端口数 == 1）。
        """
        received: list[dict] = []

        class _EchoHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args) -> None:  # noqa: ANN002
                return None

            def do_POST(self) -> None:
                ln = int(self.headers.get("Content-Length", "0") or "0")
                if ln > 0:
                    self.rfile.read(ln)
                received.append(
                    {
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "cookie_headers": list(self.headers.get_all("Cookie") or []),
                        "port": self.client_address[1],
                    }
                )
                body = b'{"code":1,"data":{}}'
                self.send_response(200)
                if self.path in ("/p1", "/pub1"):
                    self.send_header("Set-Cookie", "acw_tc=fresh_esa_1; Path=/")
                    self.send_header("Set-Cookie", "cdn_sec_tc=fresh_cdn_1; Path=/")
                    self.send_header("Set-Cookie", "PHPSESSID=refreshed_sid_1; Path=/")
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                self.wfile.write(body)

        srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _EchoHandler)
        srv.daemon_threads = True
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()

        pool = HumanSessionPool(max_sessions=4, idle_ttl_seconds=60.0)
        try:
            base = f"http://127.0.0.1:{port}"
            r1 = pool.request_chrome(
                "POST",
                f"{base}/p1",
                pool_key="test:cookie_merge",
                headers={"Cookie": "PHPSESSID=login_v1; acw_tc=stale_old"},
                json_body={"step": 1},
                is_json_api=True,
            )
            r2 = pool.request_chrome(
                "POST",
                f"{base}/p2",
                pool_key="test:cookie_merge",
                headers={"Cookie": "PHPSESSID=login_v1; acw_tc=stale_old"},
                json_body={"step": 2},
                is_json_api=True,
            )
            r3 = pool.request_chrome(
                "POST",
                f"{base}/p3",
                pool_key="test:cookie_merge",
                headers={"Cookie": "PHPSESSID=login_v2; acw_tc=stale_old"},
                json_body={"step": 3},
                is_json_api=True,
            )
            # 无静态 Cookie 的公开会话：第 1 包无 Cookie，第 2 包严格发 1 条动态 WAF Cookie 头
            r4 = pool.request_chrome("POST", f"{base}/pub1", pool_key="test:pub_cookie", json_body={"step": 4}, is_json_api=True)
            r5 = pool.request_chrome("POST", f"{base}/pub2", pool_key="test:pub_cookie", json_body={"step": 5}, is_json_api=True)
            self.assertTrue(r1.ok and r2.ok and r3.ok and r4.ok and r5.ok)
            self.assertEqual(len(received), 5)

            # 1) 同 pool_key 单 TCP 长连接复用验证
            self.assertEqual(len({rec["port"] for rec in received[:3]}), 1)
            self.assertEqual(len({rec["port"] for rec in received[3:]}), 1)

            # 2) UA 与 sec-ch-ua / sec-ch-ua-platform 严格一致 + XHR 无导航残余头
            h1 = received[0]["headers"]
            ua = h1.get("user-agent", "")
            ch_ua = h1.get("sec-ch-ua", "")
            ch_plat = h1.get("sec-ch-ua-platform", "")
            m_ua = re.search(r"Chrome/(\d+)", ua)
            m_ch = re.search(r'"Google Chrome";v="(\d+)"', ch_ua)
            self.assertIsNotNone(m_ua)
            if m_ch is not None:
                self.assertEqual(m_ua.group(1), m_ch.group(1))
            if "macos" in ch_plat.lower():
                self.assertIn("Macintosh", ua)
                self.assertNotIn("Windows NT", ua)
            self.assertNotIn("upgrade-insecure-requests", h1)
            self.assertNotIn("sec-fetch-user", h1)

            # 3) 网线级原始 Header 数量校验（严防 RFC 6265 违规的双份 Cookie 头！）
            self.assertEqual(len(received[0]["cookie_headers"]), 1)
            self.assertEqual(len(received[1]["cookie_headers"]), 1)
            self.assertEqual(len(received[2]["cookie_headers"]), 1)
            self.assertEqual(len(received[3]["cookie_headers"]), 0)
            self.assertEqual(len(received[4]["cookie_headers"]), 1)

            ck2 = received[1]["cookie_headers"][0]
            self.assertIn("acw_tc=fresh_esa_1", ck2)
            self.assertIn("cdn_sec_tc=fresh_cdn_1", ck2)
            self.assertIn("PHPSESSID=refreshed_sid_1", ck2)
            self.assertEqual(ck2.count("acw_tc="), 1)
            self.assertEqual(ck2.count("PHPSESSID="), 1)

            # 4) 调用方更换登录态 Cookie 后，唯一 Cookie 头里新 PHPSESSID=login_v2 生效且无旧值残留
            ck3 = received[2]["cookie_headers"][0]
            self.assertIn("PHPSESSID=login_v2", ck3)
            self.assertNotIn("login_v1", ck3)
            self.assertNotIn("refreshed_sid_1", ck3)
            self.assertIn("acw_tc=fresh_esa_1", ck3)
            self.assertIn("cdn_sec_tc=fresh_cdn_1", ck3)
            self.assertEqual(ck3.count("PHPSESSID="), 1)

            # 5) 公开会话第 2 包自动带上动态 WAF Cookie
            ck5 = received[4]["cookie_headers"][0]
            self.assertIn("acw_tc=fresh_esa_1", ck5)
            self.assertIn("cdn_sec_tc=fresh_cdn_1", ck5)
        finally:
            pool.close_all()
            srv.shutdown()
            srv.server_close()

    def test_cross_process_shared_cooldown_sync_between_guards(self) -> None:
        """验证跨进程冷却同步、按 (host, proxy_url) 出口隔离以及跨进程双向清除。"""
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "host_cooldowns.json"
            guard_sync = HostTrafficGuard(cooldown_state_path=state_file)
            guard_web = HostTrafficGuard(cooldown_state_path=state_file)

            # 进程 A (run_sync) 直连触发 wzyp.cn 403 WAF 冷却
            dur = guard_sync.trip_cooldown("https://wzyp.cn/shopApi/Shop/info", kind="waf_403", reason="ESA 403")
            self.assertGreaterEqual(dur, 300.0)
            self.assertTrue(state_file.exists())

            # 进程 B (run_web) 直连立即对 wzyp.cn Fail-Fast
            with self.assertRaises(HostCooldownError) as ctx:
                guard_web.wait_turn("https://wzyp.cn/merchantApi/Goods/list")
            self.assertEqual(ctx.exception.host, "wzyp.cn")
            self.assertIn("ESA 403", str(ctx.exception))

            # 出口通道隔离：切换到独立应急代理 7892（新 IP）后不被直连旧 IP 的冷却锁死
            guard_web.wait_turn(
                "https://wzyp.cn/merchantApi/Goods/list",
                proxy_url="http://127.0.0.1:7892",
                min_interval=0.0,
                max_jitter=0.0,
            )

            # 域名隔离：16688.com.cn 不受连坐
            guard_web.wait_turn("https://www.16688.com.cn/shopApi/goods/detail", min_interval=0.0, max_jitter=0.0)

            # 跨进程双向清除：即使由进程 B 调用 clear_cooldown，原始发起冷却的进程 A 也立即解除冷却
            guard_web.clear_cooldown("wzyp.cn")
            self.assertIsNone(guard_web.check_cooldown("wzyp.cn"))
            self.assertIsNone(guard_sync.check_cooldown("wzyp.cn"))

    def test_core_unidirectional_layering_and_supply_http_client_keepalive(self) -> None:
        """
        验证架构分层纯净性与 76 源统一收口：
        1. 独立进程 `import core.human_http` 绝不反向拉入 `supply` 或 `pymongo`；
        2. `SupplyHttpClient` 默认走 `core/human_http.py` 长连接池复用单 TCP 连接；
        3. `HostTrafficGuard.observe_response` 统一处理 429 / Tengine / 403 非 JSON WAF / 200 归零。
        """
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys, core.http_contract, core.human_http; "
                "assert 'pymongo' not in sys.modules; "
                "assert not any(m == 'supply' or m.startswith('supply.') for m in sys.modules); "
                "print('PURE_CORE_OK')",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("PURE_CORE_OK", proc.stdout)

        # 验证 observe_response SSOT 统一处理 403 WAF、Tengine 频控与 2xx 恢复
        g = HostTrafficGuard()
        ch_waf = g.observe_response("https://shop.example/api", 403, {"Content-Type": "text/html"}, "<html>Access Denied</html>")
        self.assertTrue(ch_waf.blocked)
        self.assertIsNotNone(g.check_cooldown("shop.example"))
        g.clear_cooldown("shop.example")
        ch_te = g.observe_response("https://wzyp.cn/shopApi/Shop/info", 403, {"x-tengine-error": "ratelimit"}, "")
        self.assertTrue(ch_te.blocked)
        self.assertIsNotNone(g.check_cooldown("wzyp.cn"))

        # 验证 SupplyHttpClient 默认走长连接复用单 TCP 端口（不再用 urllib 一请求一握手）
        ports: list[int] = []

        class _SupplyEcho(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args) -> None:  # noqa: ANN002
                return None

            def do_GET(self) -> None:
                ports.append(self.client_address[1])
                body = b"<html><body>ok</body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                self.wfile.write(body)

        srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _SupplyEcho)
        srv.daemon_threads = True
        srv_port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        from supply.http_client import SupplyHttpClient

        cli = SupplyHttpClient(timeout=5.0, max_retries=0, proxy_url="", pool_key="test:supply_ka")
        try:
            r1 = cli.get(f"http://127.0.0.1:{srv_port}/a")
            r2 = cli.get(f"http://127.0.0.1:{srv_port}/b")
            self.assertTrue(r1.ok and r2.ok)
            self.assertEqual(len(ports), 2)
            self.assertEqual(len(set(ports)), 1)
        finally:
            SESSION_POOL.close_all()
            cli.close()
            srv.shutdown()
            srv.server_close()

    def test_supply_clients_local_cooldown_fail_fast_and_pooled_transport_default(self) -> None:
        """验证 16688 与链动全部采集客户端均已默认收口到长连接池，且命中 local_cooldown 时 0 重试秒停。"""
        from channels import create_channel_client
        from channels.base import PooledChromeTransport
        from supply.faka_16688 import Faka16688ChallengeError, Faka16688Client, _Faka16688CurlTransport
        from supply.faka_16688_shops import Faka16688PublicShopClient
        from supply.http_client import ChallengeInfo, HttpResponse, SupplyHttpClient
        from supply.ldxp_shops import LdxpShopInfoClient
        from supply.ldxp_square import LdxpChallengeError, LdxpSquareClient, _LdxpCurlTransport

        # 1) 默认构造与注入标准库 SupplyHttpClient 均自动升级至 Chrome HTTP/2 长连接池
        std_cli = SupplyHttpClient(timeout=5.0)
        try:
            c16 = Faka16688Client(token="t", http_client=std_cli)
            s16 = Faka16688PublicShopClient(http_client=std_cli)
            cld = LdxpSquareClient(token="t", http_client=std_cli)
            sld = LdxpShopInfoClient(http_client=std_cli)
            self.assertIsInstance(c16._client, _Faka16688CurlTransport)
            self.assertIsInstance(s16._client, _Faka16688CurlTransport)
            self.assertIsInstance(cld._client, _LdxpCurlTransport)
            self.assertIsInstance(sld._client, _LdxpCurlTransport)
            for obj in (c16, s16, cld, sld):
                obj.close()
        finally:
            std_cli.close()

        # 2) channels 默认入口同样复用 PooledChromeTransport（如 ChannelSessionKeeper）
        with create_channel_client("ldxp", token="t") as ch_ld, create_channel_client("faka_16688", token="t") as ch_16:
            self.assertIsInstance(ch_ld._client, PooledChromeTransport)
            self.assertIsInstance(ch_16._client, PooledChromeTransport)

        # 3) 4 个采集客户端遇到 local_cooldown 均必须 1 次即停、绝不白等 65s+95s 重试
        class _CooldownStub:
            def __init__(self) -> None:
                self.calls = 0

            def post(self, url: str, **_kw) -> HttpResponse:
                self.calls += 1
                return HttpResponse(
                    url=url,
                    status_code=429,
                    challenge=ChallengeInfo(True, "local_cooldown", "本地冷却剩余 290 秒"),
                )

        for label, fn in [
            ("ldxp_square", lambda st: LdxpSquareClient(token="t", http_client=st).verify_credentials()),
            ("ldxp_shops", lambda st: LdxpShopInfoClient(http_client=st, ratelimit_waits=(65.0, 95.0)).fetch_shop_info("s1")),
            ("faka_16688", lambda st: Faka16688Client(token="t", http_client=st).verify_credentials()),
            ("faka_16688_shops", lambda st: Faka16688PublicShopClient(http_client=st, ratelimit_waits=(20.0, 45.0)).fetch_shop_detail("s1")),
        ]:
            stub = _CooldownStub()
            t0 = time.monotonic()
            with self.assertRaises((LdxpChallengeError, Faka16688ChallengeError), msg=label):
                fn(stub)
            self.assertEqual(stub.calls, 1, msg=f"{label} 不应重试 local_cooldown")
            self.assertLess(time.monotonic() - t0, 1.0, msg=f"{label} 不应休眠等待")

    def test_source_proxy_url_per_platform_isolation(self) -> None:
        """验证单平台独立代理配置与全局海外代理完全解耦（默认直连，按平台一行可切换应急端口）。"""
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "cfg.json"
            cfg_file.write_text(
                json.dumps(
                    {
                        "proxy_url": "http://127.0.0.1:7890",
                        "source_proxy_urls": {
                            "ldxp": "http://127.0.0.1:7892",
                            "faka_16688": None,
                        },
                    }
                ),
                encoding="utf-8",
            )
            prev = os.environ.get("VIRTUAL_SHOP_CONFIG_FILE")
            os.environ["VIRTUAL_SHOP_CONFIG_FILE"] = str(cfg_file)
            invalidate_config_cache()
            try:
                # 链动命中独立代理 7892，16688 保持直连 ""（不误走全局 7890）
                self.assertEqual(get_source_proxy_url("ldxp"), "http://127.0.0.1:7892")
                self.assertEqual(get_source_proxy_url("faka_16688"), "")
                # 显式传 use_proxy=True 时，未配独立代理的 16688 回退全局 7890
                self.assertEqual(get_source_proxy_url("faka_16688", use_proxy=True), "http://127.0.0.1:7890")
                # 显式 source_cfg["proxy_url"]="direct" 强制直连覆盖一切
                self.assertEqual(
                    get_source_proxy_url("ldxp", {"proxy_url": "direct"}, use_proxy=True),
                    "",
                )
            finally:
                if prev is None:
                    os.environ.pop("VIRTUAL_SHOP_CONFIG_FILE", None)
                else:
                    os.environ["VIRTUAL_SHOP_CONFIG_FILE"] = prev
                invalidate_config_cache()

    def test_p1_p2_concurrency_503_no_retry_direct_override_get_origin_and_sms_hub_safety(self) -> None:
        """
        集中回归验证 4 项实证缺陷修复：
        1. P1-1: SupplyHttpClient 按 host 拆 pool_key，跨不同域名并发不再互相阻塞；
        2. P1-2: HTTP 503 Cloudflare 挑战页绝不触发 5xx 重试（仅命中 1 次即停）；
        3. P2-1/P2-2: SOURCE_PROXY_URLS='direct' 严格强制直连；GET 网页导航不发多余 Origin 头；
        4. P1-3: tools/sms_hub 熔断线路绝不自动扣款、SQLite 连接关闭无 WinError 32、cf-mitigated 头精准识别。
        """
        from supply.http_client import SupplyHttpClient

        # --- P2-2: GET 导航无 Origin，POST / JSON API 保留 Origin ---
        h_get = build_browser_headers("https://example.com/page", is_json_api=False, method="GET")
        h_post = build_browser_headers("https://example.com/api", is_json_api=True, method="POST")
        self.assertNotIn("Origin", h_get)
        self.assertEqual(h_post.get("Origin"), "https://example.com")

        # --- P2-1: SOURCE_PROXY_URLS 显式 "direct" 强制覆盖 use_proxy=True ---
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "cfg.json"
            cfg_file.write_text(
                json.dumps({"proxy_url": "http://127.0.0.1:7890", "source_proxy_urls": {"example.com": "direct"}}),
                encoding="utf-8",
            )
            prev = os.environ.get("VIRTUAL_SHOP_CONFIG_FILE")
            os.environ["VIRTUAL_SHOP_CONFIG_FILE"] = str(cfg_file)
            invalidate_config_cache()
            try:
                cli_p = SupplyHttpClient(proxy_url="http://127.0.0.1:7890")
                self.assertEqual(cli_p._resolve_proxy("https://example.com/a", use_proxy=True), "")
                self.assertEqual(cli_p._resolve_proxy("https://other.com/a", use_proxy=True), "http://127.0.0.1:7890")
                cli_p.close()
            finally:
                if prev is None:
                    os.environ.pop("VIRTUAL_SHOP_CONFIG_FILE", None)
                else:
                    os.environ["VIRTUAL_SHOP_CONFIG_FILE"] = prev
                invalidate_config_cache()

        # --- P1-1 + P1-2: 跨域名真并行 & 503 Cloudflare 挑战零重试 ---
        cf_hits = {"n": 0}
        seen_origins: list[Optional[str]] = []

        class _SlowAndCfHandler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt: str, *args) -> None:  # noqa: ANN002
                return None

            def do_GET(self) -> None:
                if self.path == "/cf503":
                    cf_hits["n"] += 1
                    body = b"<html><title>Just a moment...</title>cf_chl_opt</html>"
                    self.send_response(503)
                    self.send_header("Content-Type", "text/html")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                seen_origins.append(self.headers.get("Origin"))
                time.sleep(0.45)
                body = b"<html>ok</html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                self.wfile.write(body)

        srv1 = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _SlowAndCfHandler)
        srv2 = socketserver.ThreadingTCPServer(("127.0.0.2", 0), _SlowAndCfHandler)
        srv1.daemon_threads = True
        srv2.daemon_threads = True
        sp1 = srv1.server_address[1]
        sp2 = srv2.server_address[1]
        threading.Thread(target=srv1.serve_forever, daemon=True).start()
        threading.Thread(target=srv2.serve_forever, daemon=True).start()
        cli = SupplyHttpClient(timeout=5.0, max_retries=2, proxy_url="", pool_key="test:par")
        try:
            # P1-2: max_retries=2 遇到 503 Cloudflare 挑战页只打 1 次！
            r_cf = cli.get(f"http://127.0.0.1:{sp1}/cf503")
            self.assertEqual(r_cf.status_code, 503)
            self.assertTrue(r_cf.challenge and r_cf.challenge.blocked)
            self.assertEqual(cf_hits["n"], 1)

            # P1-1: 并发请求 2 个不同 IPv4 主机（127.0.0.1 vs 127.0.0.2，各慢 0.45s）必须真并行完成（< 0.72s 而非串行 >= 0.90s）
            t0 = time.monotonic()
            t1 = threading.Thread(target=lambda: cli.get(f"http://127.0.0.1:{sp1}/slow1"))
            t2 = threading.Thread(target=lambda: cli.get(f"http://127.0.0.2:{sp2}/slow2"))
            t1.start()
            t2.start()
            t1.join(timeout=5.0)
            t2.join(timeout=5.0)
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 0.72, msg=f"跨不同域名被全局会话锁串行化了: {elapsed:.3f}s")
            self.assertEqual(len(seen_origins), 2)
            self.assertTrue(all(o is None for o in seen_origins))
        finally:
            SESSION_POOL.close_all()
            cli.close()
            srv1.shutdown()
            srv1.server_close()
            srv2.shutdown()
            srv2.server_close()

        # --- P1-3: sms_hub SQLite 句柄释放 + 熔断线路绝不自动下单 + cf-mitigated 头识别 ---
        from tools.sms_hub.config import HubConfig
        from tools.sms_hub.http_transport import PooledHttpTransport
        from tools.sms_hub.ledger import DeliverabilityLedger
        from tools.sms_hub.models import MarketQuote, ProviderBalance, ProviderCapability, ProviderError
        from tools.sms_hub.router import MultiUpstreamRouter

        # SQLite 临时目录清理不应抛 WinError 32
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test_sms.sqlite3"
            ledger = DeliverabilityLedger(db_path)
            ledger.record_issued(provider="p", canonical_app="google", country_code="US", order_id="o1", cost_cny=1.0)
            ok_swap, _, _ = ledger.check_swap_allowed(card_code="c1", order_created_at=0, min_wait_sec=1, max_swaps=3)
            self.assertTrue(ok_swap)

            # 熔断线路 (pay_on_issue 24.5% < 50%) 仅作展示，acquire_best 绝不调 buy_number 扣款
            buy_called = {"n": 0}

            class _TrippedProvider:
                provider_id = "msg688"
                account_cfg = type("_Acct", (), {"enabled": True})()
                capability = ProviderCapability(
                    provider_id="msg688",
                    display_name="Msg688",
                    pool_type="long_term",
                    billing_model="pay_on_issue",
                    currency="CNY",
                    has_live_success_rate=True,
                    min_cancel_wait_sec=0,
                    supports_cancel_refund=False,
                    supports_reuse=True,
                    supports_long_term=True,
                )

                is_key_configured = True

                def is_configured(self) -> bool:
                    return True

                def get_balance(self) -> ProviderBalance:
                    return ProviderBalance(provider="msg688", ok=True, balance_raw=100.0, currency="CNY", balance_cny=100.0, key_configured=True)

                def fetch_quotes(self, canonical_app: str, **_kw):
                    return [
                        MarketQuote(
                            provider="msg688",
                            pool_type="long_term",
                            billing_model="pay_on_issue",
                            canonical_app=canonical_app,
                            service_key="google",
                            country_code="HK",
                            country_name="Hong Kong",
                            dial_code="852",
                            operator_or_tier="30d",
                            nominal_price_raw=10.0,
                            currency="CNY",
                            nominal_price_cny=10.0,
                            effective_cost_cny=40.8,
                            stock=50,
                            official_success_rate=24.5,
                        )
                    ]

                def buy_number(self, *_a, **_kw):
                    buy_called["n"] += 1
                    raise AssertionError("熔断线路绝不允许触发真实买号扣款！")

                def close(self) -> None:
                    return None

            router = MultiUpstreamRouter(HubConfig(ledger_db_path=str(db_path)))
            for p_old in router.providers.values():
                p_old.close()
            router.providers = {"msg688": _TrippedProvider()}
            try:
                ranked = router.rank_quotes("google", pool_type="long_term")
                self.assertEqual(len(ranked), 1)
                self.assertEqual(ranked[0].score, -100.0)
                with self.assertRaises(ProviderError) as cm:
                    router.acquire_best("google", pool_type="long_term")
                self.assertEqual(cm.exception.code, "NO_ELIGIBLE_UPSTREAM")
                self.assertEqual(buy_called["n"], 0)
            finally:
                router.close()

        # cf-mitigated 响应头识别（即使响应体为空也触发 WAF_BLOCKED）
        tr = PooledHttpTransport("cf_test", ["https://cf.local.invalid"], min_interval_sec=0.0, max_jitter_sec=0.0)
        try:
            tr._client = httpx.Client(
                transport=httpx.MockTransport(
                    lambda _req: httpx.Response(403, headers={"cf-mitigated": "challenge"}, text="")
                )
            )
            with self.assertRaises(ProviderError) as cm_cf:
                tr.request("GET", "/api", idempotent=True)
            self.assertEqual(cm_cf.exception.code, "WAF_BLOCKED")
        finally:
            tr._guard.clear_cooldown("cf.local.invalid")
            tr.close()

    def test_high_signal_observability_real_reuse_metrics_and_dedup_events(self) -> None:
        """
        实证验证高价值零冗余可观测性：
        1. 真实回环 curl_cffi 连续发 5 次请求：仅第 1 次 new_connects=1，后 4 次 reused_connects=4（复用率 80.0%），且正常 200 零事件刷屏；
        2. HTTP 200 Aliyun WAF 挑战页触发跨进程冷却并记录 1 条 COOLDOWN_TRIP；
        3. 同一冷却窗口内被拦截 5 次仅记录 1 条 COOLDOWN_BLOCK（去重防刷屏）；
        4. audit_http_run_health 在复用率跌破 80%（请求>=20）时精准产出 REUSE_DEGRADED 告警；
        5. diff_http_metrics 与 format_http_metrics_compact 正确输出单行浓缩体检摘要。
        """
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from core.human_http import (
            HumanSessionPool,
            audit_http_run_health,
            clear_recent_http_events,
            diff_http_metrics,
            format_http_metrics_compact,
            get_recent_http_events,
        )

        clear_recent_http_events()

        class _ReuseHandler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:
                body = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return None

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _ReuseHandler)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        pool = HumanSessionPool()
        try:
            before = pool.metrics_snapshot(hosts=["127.0.0.1"])
            for idx in range(5):
                resp = pool.request_chrome("GET", f"http://127.0.0.1:{port}/p{idx}", pool_key="obs_test")
                self.assertEqual(resp.status_code, 200)
            after = pool.metrics_snapshot(hosts=["127.0.0.1"])
            delta = diff_http_metrics(before, after)
            self.assertEqual(delta["requests"], 5)
            self.assertEqual(delta["new_connects"], 1)
            self.assertEqual(delta["reused_connects"], 4)
            self.assertEqual(delta["reuse_rate_pct"], 80.0)
            # 正常 200 OK 零事件噪音
            self.assertEqual(get_recent_http_events(), [])
            compact = format_http_metrics_compact(delta, duration_ms=5000)
            self.assertIn("请求=5", compact)
            self.assertIn("新握手=1", compact)
            self.assertIn("复用=80.0%", compact)
            self.assertNotIn("错=", compact)
        finally:
            pool.close_all()
            srv.shutdown()
            srv.server_close()

        # 2 & 3. HTTP 200 Aliyun WAF 触发冷却 + COOLDOWN_BLOCK 同窗去重 + 跨进程同步记录
        with tempfile.TemporaryDirectory() as tmp:
            cd_path = Path(tmp) / "host_cooldowns.json"
            g = HostTrafficGuard(cooldown_state_path=cd_path)
            clear_recent_http_events()
            ch = g.observe_response(
                "https://wzyp.cn/merchantApi/GoodsPool/list",
                200,
                {"Content-Type": "text/html"},
                "<html><script>var arg1='ABC';acw_sc__v2='';</script></html>",
            )
            self.assertTrue(ch.blocked)
            self.assertEqual(ch.blocker_type, "aliyun_waf")

            # 连续撞 5 次冷却，只记 1 条 COOLDOWN_BLOCK
            for _ in range(5):
                err = g.check_cooldown("https://wzyp.cn/merchantApi/GoodsPool/list")
                self.assertIsNotNone(err)

            evs = get_recent_http_events(limit=20)
            trip_cnt = sum(1 for e in evs if e["event"] == "COOLDOWN_TRIP")
            blk_cnt = sum(1 for e in evs if e["event"] == "COOLDOWN_BLOCK")
            self.assertEqual(trip_cnt, 1)
            self.assertEqual(blk_cnt, 1)

        # 4. 长连接复用率退化自动诊断
        clear_recent_http_events()
        self.assertFalse(audit_http_run_health("dock:ldxp", "wzyp.cn", {"requests": 50, "new_connects": 1, "reused_connects": 49, "reuse_rate_pct": 98.0}))
        self.assertTrue(audit_http_run_health("dock:ldxp", "wzyp.cn", {"requests": 50, "new_connects": 30, "reused_connects": 20, "reuse_rate_pct": 40.0}))
        evs2 = get_recent_http_events(limit=5)
        self.assertEqual(evs2[0]["event"], "REUSE_DEGRADED")
        self.assertEqual(evs2[0]["host"], "wzyp.cn")

        # 5. TCP Reset 归类为 connect_error（允许 auto_proxy_fallback 切代理恢复），真实证书错保持 ssl_error
        from core.http_contract import classify_transport_error
        from core.human_http import is_high_sensitivity_host

        self.assertEqual(
            classify_transport_error(RuntimeError("SSLError: Failed to perform, curl: (35) Recv failure: Connection was reset")),
            "connect_error",
        )
        self.assertEqual(
            classify_transport_error(RuntimeError("SSLError: Failed to perform, curl: (35) TLS connect error: TLSV1_ALERT_UNRECOGNIZED_NAME")),
            "ssl_error",
        )
        # 6. 分级冷却：高敏核心站（wzyp.cn / 16688）严格 20s/300s，独立小站（funpay.com）温和 6s/120s 且域名互不连坐
        self.assertTrue(is_high_sensitivity_host("wzyp.cn"))
        self.assertTrue(is_high_sensitivity_host("www.16688.com.cn"))
        self.assertFalse(is_high_sensitivity_host("funpay.com"))
        g_tier = HostTrafficGuard()
        self.assertEqual(g_tier.trip_cooldown("wzyp.cn", kind="rate_429"), 20.0)
        self.assertEqual(g_tier.trip_cooldown("funpay.com", kind="rate_429"), 6.0)
        self.assertEqual(g_tier.trip_cooldown("www.16688.com.cn", kind="waf_403"), 300.0)
        self.assertEqual(g_tier.trip_cooldown("cardnav.xyz", kind="waf_403"), 120.0)


if __name__ == "__main__":
    unittest.main()
