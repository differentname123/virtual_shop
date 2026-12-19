# -*- coding: utf-8 -*-
"""`google_checkin` 模块离线单元测试（零网络、零真实浏览器、零生产库污染）。"""
import json
import logging
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from fastapi.testclient import TestClient

from core.runtime_io import CrossProcessFileLock
import tools.google_checkin.key_store as _checkin_ks_mod
from tools.google_checkin.key_store import (
    DEFAULT_CHECKIN_KEY_PREFIX,
    QUEUE_DISPLAY_BASE,
    SUPPORT_QQ,
    CheckinKeyStore,
    format_queue_message,
    normalize_review_status,
)
from tools.google_checkin.ops_stats import collect_checkin_ops_stats, format_checkin_ops_report
from tools.google_checkin.web_server import (
    AUDIT_LOG_DOWNLOAD_PATH,
    AUTO_VERIFY_CLICK_CONFIRM_CHOICE,
    AUTO_VERIFY_MAX_CLICKS,
    PROXY,
    STATIC_INDEX_PATH,
    SUCCESS_CHECKIN_MESSAGE,
    PendingVerifyScheduler,
    create_auto_verify_scheduler,
    create_checkin_app,
    create_checkin_task_manager,
    format_auto_verify_status,
    scan_pending_accounts_readonly,
)
import tools.google_login.key_store as _login_ks_mod
from tools.google_login.key_store import KeyRejectedError, KeyStore
from tools.google_login.login import GoogleLoginResult, get_account_profile_dir
import tools.google_login.login as _login_mod
from tools.verify_account import VerifyResult, verify_account

_ORIG_LOGGER_STATES = []


def setUpModule():
    """单元测试期间静默生产日志文件句柄，避免测试噪音写入线上日志。"""
    _ORIG_LOGGER_STATES.clear()
    for lg in (_login_mod.logger, _login_ks_mod.audit_logger, _checkin_ks_mod.checkin_audit_logger):
        _ORIG_LOGGER_STATES.append((lg, list(lg.handlers), lg.propagate))
        lg.handlers = [logging.NullHandler()]
        lg.propagate = False


def tearDownModule():
    for lg, handlers, propagate in _ORIG_LOGGER_STATES:
        lg.handlers = handlers
        lg.propagate = propagate
    _ORIG_LOGGER_STATES.clear()


def _wait_task_done(client: TestClient, task_id: str, timeout_sec: float = 4.0):
    deadline = time.monotonic() + timeout_sec
    last = None
    while time.monotonic() < deadline:
        resp = client.get(f"/api/tasks/{task_id}")
        if resp.status_code == 200:
            last = resp.json()
            if last.get("state") in ("success", "failed"):
                return last
        time.sleep(0.03)
    return last


class TestGoogleCheckinKeyStore(unittest.TestCase):
    def test_key_prefix_and_cross_db_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            login_store = KeyStore(db_path=tmp_path / "login.db")
            checkin_store = CheckinKeyStore(db_path=tmp_path / "checkin.db")

            gv_keys = login_store.create_keys(count=2, note="主站")
            gm_keys = checkin_store.create_keys(count=2, note="登记")

            self.assertTrue(all(k.startswith("GV-") for k in gv_keys))
            self.assertTrue(all(k.startswith(f"{DEFAULT_CHECKIN_KEY_PREFIX}-") for k in gm_keys))

            # 两个数据库密钥绝对不互通
            with self.assertRaises(KeyRejectedError):
                checkin_store.acquire_for_task(gv_keys[0], "a@gmail.com", "t1")
            with self.assertRaises(KeyRejectedError):
                checkin_store.query_progress(gv_keys[0], "a@gmail.com")
            with self.assertRaises(KeyRejectedError):
                login_store.acquire_for_task(gm_keys[0], "a@gmail.com", "t2")

    def test_binding_attempts_recovery_and_reset_clears_review_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = CheckinKeyStore(db_path=Path(tmp) / "checkin.db")
            key = store.create_keys(count=1, max_attempts=2)[0]

            # 1) 模拟崩溃自愈：in_progress 退还占用
            store.acquire_for_task(key, "user1@gmail.com", "task-crash", password="pw")
            recovered = store.recover_stale_tasks()
            self.assertEqual(recovered, 1)
            info = store.inspect_key(key)
            self.assertEqual(info["status"], "unused")
            self.assertEqual(info["used_attempts"], 0)
            self.assertEqual(info["bound_email"], "")

            # 2) 失败 1 次后绑定邮箱，且不可换其他邮箱
            store.acquire_for_task(key, "user1@gmail.com", "task-fail", password="pw")
            st = store.finish_task(key, "task-fail", success=False, message="密码错误")
            self.assertEqual(st, "retryable")
            with self.assertRaises(KeyRejectedError):
                store.acquire_for_task(key, "other@gmail.com", "task-other", password="pw")

            # 3) reset_key 清空绑定、次数与人工审核字段
            reset_info = store.reset_key(key, reason="测试重置")
            self.assertEqual(reset_info["status"], "unused")
            self.assertEqual(reset_info["review_status"], "")
            self.assertEqual(reset_info["review_message"], "")
            self.assertEqual(reset_info["registered_at"], "")

    def test_finish_success_enters_pending_and_list_pending_fifo(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = CheckinKeyStore(db_path=Path(tmp) / "checkin.db")
            k1, k2 = store.create_keys(count=2)

            store.acquire_for_task(k1, "first@gmail.com", "t1", password="p1")
            st1 = store.finish_task(k1, "t1", success=True, message="ok")
            self.assertEqual(st1, "succeeded")

            store.acquire_for_task(k2, "second@gmail.com", "t2", password="p2")
            st2 = store.finish_task(k2, "t2", success=True, message="ok")
            self.assertEqual(st2, "succeeded")

            info1 = store.inspect_key(k1)
            self.assertEqual(info1["review_status"], "pending")
            self.assertTrue(bool(info1["registered_at"]))

            pending = store.list_pending()
            self.assertEqual([r["access_key"] for r in pending], [k1, k2])

            # 同一账号重复登记提示查看进度；不同账号提示已绑定
            with self.assertRaises(KeyRejectedError) as cm_same:
                store.acquire_for_task(k1, "first@gmail.com", "t3", password="p1")
            self.assertIn("查询进度", cm_same.exception.detail)
            with self.assertRaises(KeyRejectedError) as cm_diff:
                store.acquire_for_task(k1, "third@gmail.com", "t4", password="p1")
            self.assertIn("已绑定其他账号", cm_diff.exception.detail)

            # set_review_status 更新后离开 pending 队列
            updated = store.set_review_status(k1, "通过", "已开通完成")
            self.assertEqual(updated["review_status"], "approved")
            self.assertEqual(updated["review_message"], "已开通完成")
            self.assertTrue(bool(updated["reviewed_at"]))
            self.assertEqual([r["access_key"] for r in store.list_pending()], [k2])

            with self.assertRaises(ValueError):
                store.set_review_status(k2, "invalid_unknown_state")

    def test_normalize_review_status_fail_closed(self):
        self.assertEqual(normalize_review_status(""), "pending")
        self.assertEqual(normalize_review_status("排队中"), "pending")
        self.assertEqual(normalize_review_status("处理中"), "processing")
        self.assertEqual(normalize_review_status("通过"), "approved")
        self.assertEqual(normalize_review_status("APPROVED"), "approved")
        self.assertEqual(normalize_review_status("不通过"), "rejected")
        self.assertEqual(normalize_review_status("REJECTED"), "rejected")
        # 未知字符串保守走 custom，绝不误判为 approved
        self.assertEqual(normalize_review_status("待核实情况"), "custom")


class TestGoogleCheckinWebAndProgress(unittest.TestCase):
    def _build_test_client(self, tmp_dir: Path, runner_fn):
        db_path = tmp_dir / "checkin.db"
        store = CheckinKeyStore(db_path=db_path)
        mgr = create_checkin_task_manager(
            key_store=store,
            profile_base_dir=str(tmp_dir / "profiles"),
            proxy="",
            task_runner=runner_fn,
            heartbeat_timeout_sec=0.0,
        )
        app = create_checkin_app(
            mgr,
            audit_log_path=tmp_dir / "checkin_audit.log",
            audit_log_download_path=AUDIT_LOG_DOWNLOAD_PATH,
        )
        return TestClient(app), store, db_path

    def test_login_registration_and_progress_matrix(self):
        def fake_runner(**kwargs):
            ctrl = kwargs["controller"]
            ctrl.set_state("running", "正在验证...")
            return GoogleLoginResult(True, "登录成功，会话已保存到指定目录", kwargs["profile_base_dir"])

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            client, store, db_path = self._build_test_client(tmp_path, fake_runner)
            keys = store.create_keys(count=4, max_attempts=1, note="保密内部备注")
            k_main, k_second, k_exhaust, k_unused = keys
            self.assertEqual(QUEUE_DISPLAY_BASE, 23)
            self.assertIn("当前共 23 人排队", format_queue_message(0))

            # 0) 首页可打开
            home = client.get("/")
            self.assertEqual(home.status_code, 200)
            self.assertIn("Google 账号登记", home.text)

            # 1) unused 状态查询进度
            r_unused = client.post("/api/progress", json={"access_key": k_unused, "email": "u@gmail.com"})
            self.assertEqual(r_unused.status_code, 200)
            self.assertEqual(r_unused.json()["stage"], "not_registered")

            # 2) exhausted 状态查询进度
            store.acquire_for_task(k_exhaust, "ex@gmail.com", "t-ex", password="secret-pw", totp_secret="JBSWY3DPEHPK3PXP")
            store.finish_task(k_exhaust, "t-ex", success=False, message="密码错误")
            r_ex = client.post("/api/progress", json={"access_key": k_exhaust, "email": "ex@gmail.com"})
            self.assertEqual(r_ex.status_code, 200)
            self.assertEqual(r_ex.json()["stage"], "login_exhausted")
            self.assertIn(SUPPORT_QQ, r_ex.json()["message"])

            # 3) 完成登录登记 -> 自动进入 pending，文案与查询进度完全统一且含实时人数 (1 + 23 = 24)
            r_create = client.post(
                "/api/tasks",
                json={
                    "access_key": k_main,
                    "email": "Buyer@Gmail.com",
                    "password": "my-secret-password",
                    "totp_secret": "JBSWY3DPEHPK3PXP",
                },
            )
            self.assertEqual(r_create.status_code, 200)
            task_id = r_create.json()["task_id"]
            snap = _wait_task_done(client, task_id)
            self.assertEqual(snap["state"], "success")
            self.assertIn("当前共 24 人排队", snap["message"])
            self.assertNotIn("自行登录", snap["message"])

            # 同账号再提交不再开浏览器，提示去查询进度
            r_dup = client.post(
                "/api/tasks",
                json={"access_key": k_main, "email": "buyer@gmail.com", "password": "x"},
            )
            self.assertEqual(r_dup.status_code, 403)
            self.assertIn("查询进度", r_dup.json()["detail"])

            # 4) 默认 pending 进度查询：与登录成功页话术完全一致，绝不泄露敏感字段
            r_pending = client.post("/api/progress", json={"access_key": k_main, "email": "buyer@gmail.com"})
            self.assertEqual(r_pending.status_code, 200)
            p_data = r_pending.json()
            self.assertEqual(p_data["stage"], "pending")
            self.assertEqual(p_data["message"], snap["message"])
            self.assertIn("当前共 24 人排队", p_data["message"])
            self.assertIn("12 小时内一定会有结果", p_data["message"])
            self.assertIn("妥善保存好您的密钥", p_data["message"])
            self.assertNotIn("加急", p_data["message"])
            self.assertNotIn("加急", SUCCESS_CHECKIN_MESSAGE)
            for forbidden in ("password", "totp_secret", "submitted_phones", "profile_dir", "client_ip", "note"):
                self.assertNotIn(forbidden, p_data)

            # 第 2 个账号登记成功后人数升至 25；处理完第 1 个后人数降回 24
            r_create2 = client.post(
                "/api/tasks",
                json={"access_key": k_second, "email": "buyer2@gmail.com", "password": "pw2"},
            )
            self.assertEqual(r_create2.status_code, 200)
            snap2 = _wait_task_done(client, r_create2.json()["task_id"])
            self.assertEqual(snap2["state"], "success")
            self.assertIn("当前共 25 人排队", snap2["message"])
            r_pending2 = client.post("/api/progress", json={"access_key": k_second, "email": "buyer2@gmail.com"}).json()
            self.assertEqual(r_pending2["message"], snap2["message"])

            store.set_review_status(k_second, "approved", "已开通")
            r_after_one = client.post("/api/progress", json={"access_key": k_main, "email": "buyer@gmail.com"}).json()
            self.assertIn("当前共 24 人排队", r_after_one["message"])

            # 5) 错绑邮箱查询必须拦截，且绝不泄露 bound_email
            r_wrong = client.post("/api/progress", json={"access_key": k_main, "email": "intruder@gmail.com"})
            self.assertEqual(r_wrong.status_code, 403)
            self.assertNotIn("buyer@gmail.com", r_wrong.json()["detail"])

            # 6) 模拟人工直接改 SQLite 数据库（英文与中文手写兼容 + Fail-Closed）
            def _raw_update(rev_status: str, rev_msg: str):
                conn = sqlite3.connect(str(db_path))
                try:
                    conn.execute(
                        "UPDATE access_keys SET review_status = ?, review_message = ? WHERE access_key = ?",
                        (rev_status, rev_msg, k_main),
                    )
                    conn.commit()
                finally:
                    conn.close()

            _raw_update("处理中", "正在核对订阅区域")
            r_proc = client.post("/api/progress", json={"access_key": k_main, "email": "buyer@gmail.com"}).json()
            self.assertEqual(r_proc["stage"], "processing")
            self.assertEqual(r_proc["message"], "正在核对订阅区域")

            _raw_update("approved", "已办理完成，请登录查看")
            r_app = client.post("/api/progress", json={"access_key": k_main, "email": "buyer@gmail.com"}).json()
            self.assertEqual(r_app["stage"], "approved")
            self.assertEqual(r_app["message"], "已办理完成，请登录查看")

            _raw_update("通过", "")
            r_app_cn = client.post("/api/progress", json={"access_key": k_main, "email": "buyer@gmail.com"}).json()
            self.assertEqual(r_app_cn["stage"], "approved")
            self.assertIn("已处理通过", r_app_cn["message"])

            _raw_update("不通过", "账号存在历史异常")
            r_rej = client.post("/api/progress", json={"access_key": k_main, "email": "buyer@gmail.com"}).json()
            self.assertEqual(r_rej["stage"], "rejected")
            self.assertEqual(r_rej["message"], "账号存在历史异常")

            _raw_update("待人工二次确认", "")
            r_custom = client.post("/api/progress", json={"access_key": k_main, "email": "buyer@gmail.com"}).json()
            self.assertEqual(r_custom["stage"], "processing")
            self.assertNotEqual(r_custom["stage"], "approved")

            # 7) 连续输错不存在密钥触发防爆破限流 (429)
            for _ in range(10):
                bad = client.post("/api/progress", json={"access_key": "GM-NOPE-0000-0000", "email": "x@gmail.com"})
                self.assertEqual(bad.status_code, 403)
            limited = client.post("/api/progress", json={"access_key": "GM-NOPE-0000-0000", "email": "x@gmail.com"})
            self.assertEqual(limited.status_code, 429)

    def test_env_isolation_hooks_in_subprocess(self):
        code = (
            "import os\n"
            "os.environ['GOOGLE_LOGIN_LOG_NAME'] = 'google_checkin'\n"
            "os.environ['GOOGLE_LOGIN_SCREENSHOT_DIR_NAME'] = 'google_checkin_screenshots'\n"
            "import tools.google_login.login as lg\n"
            "assert lg.logger.name == 'google_checkin', lg.logger.name\n"
            "assert lg.SCREENSHOT_DIR.name == 'google_checkin_screenshots', lg.SCREENSHOT_DIR\n"
        )
        env = dict(os.environ)
        env["VIRTUAL_SHOP_LOG_DIR"] = "-"
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(Path(__file__).resolve().parents[1]),
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)

    def test_ops_stats_and_static_html_contacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "checkin.db"
            store = CheckinKeyStore(db_path=db_path)
            k1, k2 = store.create_keys(count=2)
            store.acquire_for_task(k1, "q1@gmail.com", "t1", password="p")
            store.finish_task(k1, "t1", success=True, message="ok")
            store.acquire_for_task(k2, "q2@gmail.com", "t2", password="p")
            store.finish_task(k2, "t2", success=True, message="ok")
            store.set_review_status(k2, "approved", "done")

            report = collect_checkin_ops_stats(
                db_path=db_path,
                audit_log_path=tmp_path / "none.log",
                screenshot_dir=tmp_path / "shots",
            )
            self.assertEqual(report["review_queue"]["counts"]["pending"], 1)
            self.assertEqual(report["review_queue"]["counts"]["approved"], 1)
            text = format_checkin_ops_report(report)
            self.assertIn("人工处理队列分布", text)
            self.assertIn("q1@gmail.com", text)

        html = STATIC_INDEX_PATH.read_text(encoding="utf-8")
        self.assertIn("查询进度", html)
        self.assertIn("2434954452", html)
        self.assertIn("售后 QQ", html)
        self.assertIn("https://t.me/+mrixspZCP4c4YzVl", html)
        self.assertNotIn("1047558954", html)
        self.assertNotIn("2912883162", html)
        self.assertNotIn("progress-steps", html)
        self.assertNotIn("progress-meta", html)
        self.assertNotIn("checkin-note-card", html)


def _silent_logger(name: str) -> logging.Logger:
    lg = logging.getLogger(name)
    lg.handlers = [logging.NullHandler()]
    lg.propagate = False
    return lg


def _snapshot_db(db_path: Path) -> dict:
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return {
            "access_keys": [dict(r) for r in conn.execute("SELECT * FROM access_keys ORDER BY access_key").fetchall()],
            "verify_logs": [dict(r) for r in conn.execute("SELECT * FROM verify_logs ORDER BY task_id").fetchall()],
        }
    finally:
        conn.close()


class TestGoogleCheckinAutoVerifyScheduler(unittest.TestCase):
    def _register_account(
        self,
        store: CheckinKeyStore,
        key: str,
        email: str,
        task_id: str,
        *,
        profile_dir: str = "",
        raw_review_status: str | None = None,
    ) -> None:
        store.acquire_for_task(key, email, task_id, password="pw")
        store.finish_task(key, task_id, success=True, message="ok", profile_dir=profile_dir)
        if raw_review_status is not None:
            conn = sqlite3.connect(str(store.db_path))
            try:
                conn.execute(
                    "UPDATE access_keys SET review_status = ? WHERE access_key = ?",
                    (raw_review_status, key),
                )
                conn.commit()
            finally:
                conn.close()

    def test_scan_pending_readonly_filters_aliases_and_resolves_profile_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            self.assertEqual(scan_pending_accounts_readonly(tmp_path / "missing.db"), [])

            db_path = tmp_path / "checkin.db"
            profiles_base = tmp_path / "profiles"
            store = CheckinKeyStore(db_path=db_path)
            keys = store.create_keys(count=9)
            (
                k_pending,
                k_cn_pending,
                k_empty,
                k_processing,
                k_approved,
                k_rejected,
                k_custom,
                k_retryable,
                k_unused,
            ) = keys

            explicit_dir = tmp_path / "custom_explicit_profile"
            (explicit_dir / "Default").mkdir(parents=True)

            self._register_account(store, k_pending, "p1@gmail.com", "t1", profile_dir=str(explicit_dir))
            self._register_account(store, k_cn_pending, "p2@gmail.com", "t2", profile_dir="", raw_review_status="待处理")
            self._register_account(store, k_empty, "p3@gmail.com", "t3", profile_dir="", raw_review_status="")
            self._register_account(store, k_processing, "proc@gmail.com", "t4", raw_review_status="处理中")
            self._register_account(store, k_approved, "ok@gmail.com", "t5", raw_review_status="通过")
            self._register_account(store, k_rejected, "rej@gmail.com", "t6", raw_review_status="不通过")
            self._register_account(store, k_custom, "cust@gmail.com", "t7", raw_review_status="待人工二次核实")

            store.acquire_for_task(k_retryable, "ret@gmail.com", "t8", password="pw")
            store.finish_task(k_retryable, "t8", success=False, message="密码错误")
            _ = k_unused

            rows = scan_pending_accounts_readonly(db_path, profile_base_dir=str(profiles_base))
            self.assertEqual([r["access_key"] for r in rows], [k_pending, k_cn_pending, k_empty])
            self.assertEqual(rows[0]["profile_dir"], str(explicit_dir))
            self.assertEqual(rows[1]["profile_dir"], get_account_profile_dir("p2@gmail.com", str(profiles_base)))
            self.assertEqual(rows[2]["profile_dir"], get_account_profile_dir("p3@gmail.com", str(profiles_base)))

            limited = scan_pending_accounts_readonly(db_path, profile_base_dir=str(profiles_base), limit=2)
            self.assertEqual([r["access_key"] for r in limited], [k_pending, k_cn_pending])

    def test_run_once_records_locally_and_never_modifies_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "checkin.db"
            profiles_base = tmp_path / "profiles"
            store = CheckinKeyStore(db_path=db_path)
            k_pass, k_choice, k_block, k_fail = store.create_keys(count=4)

            p_pass = Path(get_account_profile_dir("pass@gmail.com", str(profiles_base)))
            (p_pass / "Default").mkdir(parents=True)
            p_choice = Path(get_account_profile_dir("choice@gmail.com", str(profiles_base)))
            (p_choice / "Default").mkdir(parents=True)

            self._register_account(store, k_pass, "pass@gmail.com", "t1", profile_dir=str(p_pass))
            self._register_account(store, k_choice, "choice@gmail.com", "t2", profile_dir=str(p_choice))
            self._register_account(store, k_block, "block@gmail.com", "t3", profile_dir=str(tmp_path / "missing_dir"))
            self._register_account(store, k_fail, "fail@gmail.com", "t4", profile_dir=str(p_pass))

            db_before = _snapshot_db(db_path)
            calls = []

            def fake_verify(address, *, click_confirm_choice=False, clicks=1, udid=None, runs_root=None, proxy=None):
                calls.append(
                    {
                        "address": address,
                        "click_confirm_choice": click_confirm_choice,
                        "clicks": clicks,
                        "udid": udid,
                        "runs_root": str(runs_root),
                        "proxy": proxy,
                    }
                )
                idx = len(calls)
                if idx == 1:
                    # 直接走真实 verify_account() 编排契约（注入无硬件替身），验证对象对接严丝合缝
                    return verify_account(
                        address,
                        click_confirm_choice=click_confirm_choice,
                        clicks=clicks,
                        probe=lambda _p, **_kw: {"status": "no_verification_needed", "message": "已通过"},
                        gate=lambda *_a, **_kw: {"ok": True, "code": "ok"},
                        runs_root=runs_root,
                        proxy=proxy,
                    )
                if idx == 2:
                    return VerifyResult(
                        passed=False,
                        code="pending_choice",
                        reason="停在二选一页",
                        address=address,
                        before={"status": "qr_ready"},
                        gate={"ok": False, "code": "stopped_choice", "reason": "未选"},
                        after={"status": "qr_ready"},
                        elapsed=12.3,
                        finished_at="2026-12-16 08:00:12",
                    )
                if idx == 3:
                    return VerifyResult(
                        passed=False,
                        code="blocked",
                        reason="地址不存在",
                        address=address,
                        elapsed=0.01,
                        finished_at="2026-12-16 08:00:13",
                    )
                return VerifyResult(
                    passed=False,
                    code="failed",
                    reason="前置探测出错：Chrome 锁超时",
                    address=address,
                    before={"status": "error", "message": "Chrome 锁超时"},
                    elapsed=3.4,
                    finished_at="2026-12-16 08:00:16",
                )

            records_path = tmp_path / "auto_verify.jsonl"
            state_path = tmp_path / "auto_verify_state.json"
            lock_path = tmp_path / ".auto_verify.lock"
            runs_root = tmp_path / "runs"

            scheduler = create_auto_verify_scheduler(
                db_path=db_path,
                profile_base_dir=str(profiles_base),
                udid="TEST-UDID",
                runs_root=runs_root,
                records_path=records_path,
                state_path=state_path,
                lock_path=lock_path,
                verify_fn=fake_verify,
                logger=_silent_logger("test.auto_verify.ro"),
            )

            self.assertEqual(PROXY, "http://127.0.0.1:7891")
            self.assertTrue(AUTO_VERIFY_CLICK_CONFIRM_CHOICE)
            self.assertEqual(AUTO_VERIFY_MAX_CLICKS, 2)
            summary = scheduler.run_once(trigger="test_once")
            self.assertFalse(summary["db_modified"])
            self.assertEqual(summary["pending_scanned"], 4)
            self.assertEqual(summary["processed"], 4)
            self.assertEqual(summary["passed"], 1)
            self.assertEqual(summary["pending_manual"], 1)
            self.assertEqual(summary["blocked"], 1)
            self.assertEqual(summary["failed"], 1)
            self.assertEqual(len(calls), 4)
            self.assertEqual(calls[0]["udid"], "TEST-UDID")
            self.assertTrue(calls[0]["click_confirm_choice"])
            self.assertEqual(calls[0]["clicks"], 2)
            self.assertEqual(calls[0]["proxy"], "http://127.0.0.1:7891")

            # 硬断言：无论成功或失败，数据库所有表与字段 100% 未被修改
            db_after = _snapshot_db(db_path)
            self.assertEqual(db_before, db_after)

            # 本地 JSONL 明细：4 条账号记录 + 1 条轮次汇总
            jsonl_rows = [json.loads(line) for line in records_path.read_text(encoding="utf-8").splitlines() if line]
            self.assertEqual(len(jsonl_rows), 5)
            self.assertEqual([r["record_type"] for r in jsonl_rows], ["account_verify"] * 4 + ["round_summary"])
            self.assertTrue(jsonl_rows[0]["passed"])
            self.assertEqual(jsonl_rows[0]["code"], "passed")
            self.assertEqual(jsonl_rows[0]["proxy"], "http://127.0.0.1:7891")
            self.assertTrue(bool(jsonl_rows[0]["run_dir"]))
            self.assertEqual(jsonl_rows[1]["code"], "pending_choice")
            self.assertEqual(jsonl_rows[2]["code"], "blocked")
            self.assertEqual(jsonl_rows[3]["code"], "failed")

            # 本地状态快照与可读状态输出
            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertFalse(state["running"])
            self.assertFalse(state["db_modified"])
            self.assertEqual(state["proxy"], "http://127.0.0.1:7891")
            self.assertTrue(state["accounts"][k_pass]["passed"])
            self.assertEqual(state["accounts"][k_pass]["proxy"], "http://127.0.0.1:7891")
            self.assertTrue(bool(state["accounts"][k_pass]["last_passed_at"]))
            self.assertEqual(state["accounts"][k_fail]["consecutive_failures"], 1)

            status_text = format_auto_verify_status(state_path)
            self.assertIn("DB 零修改模式", status_text)
            self.assertIn("http://127.0.0.1:7891", status_text)
            self.assertIn(k_pass, status_text)
            self.assertIn("pass@gmail.com", status_text)
            self.assertIn("pending_choice", status_text)

    def test_skip_retry_policy_change_force_and_reregistration(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "checkin.db"
            profiles_base = tmp_path / "profiles"
            store = CheckinKeyStore(db_path=db_path)
            k_pass, k_choice, k_block, k_fail = store.create_keys(count=4)
            self._register_account(store, k_pass, "pass@gmail.com", "t1")
            self._register_account(store, k_choice, "choice@gmail.com", "t2")
            self._register_account(store, k_block, "block@gmail.com", "t3")
            self._register_account(store, k_fail, "fail@gmail.com", "t4")

            executed = []

            def fake_verify(address, *, click_confirm_choice=False, clicks=1, **_kw):
                executed.append((address, click_confirm_choice, clicks))
                if "pass_gmail_com" in address:
                    return VerifyResult(passed=True, code="passed", reason="ok", address=address)
                if "choice_gmail_com" in address:
                    if click_confirm_choice and clicks >= 2:
                        return VerifyResult(passed=True, code="passed", reason="点确认后通过", address=address)
                    return VerifyResult(
                        passed=False,
                        code="pending_choice",
                        reason="停在二选一",
                        address=address,
                        gate={"ok": False, "code": "stopped_choice"},
                    )
                if "block_gmail_com" in address:
                    return VerifyResult(passed=False, code="blocked", reason="登录态已掉", address=address)
                return VerifyResult(passed=False, code="failed", reason="临时探测失败", address=address)

            common_kw = dict(
                db_path=db_path,
                profile_base_dir=str(profiles_base),
                max_failed_retries=2,
                runs_root=tmp_path / "runs",
                records_path=tmp_path / "records.jsonl",
                state_path=tmp_path / "state.json",
                lock_path=tmp_path / ".lock",
                verify_fn=fake_verify,
                logger=_silent_logger("test.auto_verify.retry"),
            )

            # 第 1 轮：4 个全部执行
            s1 = PendingVerifyScheduler(click_confirm_choice=False, max_clicks=1, **common_kw)
            r1 = s1.run_once(trigger="r1")
            self.assertEqual(r1["processed"], 4)

            # 第 2 轮（同配置）：passed 与确定性停靠态自动跳过，仅重试非设备失败的 k_fail（第 2 次）
            executed.clear()
            r2 = s1.run_once(trigger="r2")
            self.assertEqual(r2["processed"], 1)
            self.assertEqual(r2["skipped_already_passed"], 1)
            self.assertEqual(r2["skipped_already_recorded"], 2)
            self.assertEqual(len(executed), 1)
            self.assertIn("fail_gmail_com", executed[0][0])

            # 第 3 轮：k_fail 已达连续失败上限 2，自动暂停重跑
            executed.clear()
            r3 = s1.run_once(trigger="r3")
            self.assertEqual(r3["processed"], 0)
            self.assertEqual(r3["skipped_retry_exhausted"], 1)

            # 第 4 轮：用户显式开启 click_confirm_choice=True, max_clicks=2 -> pending_choice 自动重新执行并通过
            executed.clear()
            s2 = PendingVerifyScheduler(click_confirm_choice=True, max_clicks=2, **common_kw)
            r4 = s2.run_once(trigger="r4")
            self.assertEqual(r4["processed"], 1)
            self.assertEqual(r4["passed"], 1)
            self.assertIn("choice_gmail_com", executed[0][0])

            # 第 5 轮：force=True 强制重跑全部 4 条
            executed.clear()
            r5 = s2.run_once(trigger="r5", force=True)
            self.assertEqual(r5["processed"], 4)

            # 密钥在数据库被手工改为新账号/新登记时间后，即便此前 passed 也会自动重新执行
            conn = sqlite3.connect(str(db_path))
            try:
                conn.execute(
                    "UPDATE access_keys SET bound_email = ?, registered_at = ? WHERE access_key = ?",
                    ("pass_new@gmail.com", "2026-12-16T23:59:59+08:00", k_pass),
                )
                conn.commit()
            finally:
                conn.close()
            executed.clear()
            r6 = s2.run_once(trigger="r6")
            self.assertEqual(r6["processed"], 1)
            self.assertIn("pass_new_gmail_com", executed[0][0])

    def test_device_fault_aborts_round_and_exception_does_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "checkin.db"
            profiles_base = tmp_path / "profiles"
            store = CheckinKeyStore(db_path=db_path)
            k1, k2 = store.create_keys(count=2)
            self._register_account(store, k1, "u1@gmail.com", "t1")
            self._register_account(store, k2, "u2@gmail.com", "t2")

            phase = {"mode": "locked"}
            seen = []

            def fake_verify(address, **_kw):
                seen.append(address)
                if phase["mode"] == "locked":
                    return VerifyResult(
                        passed=False,
                        code="failed",
                        reason="手机环节失败（failed_locked）：手机处于锁屏状态",
                        address=address,
                        gate={"ok": False, "code": "failed_locked", "reason": "手机处于锁屏状态"},
                    )
                if phase["mode"] == "boom_first":
                    if "u1_gmail_com" in address:
                        raise RuntimeError("unexpected boom")
                    return VerifyResult(passed=True, code="passed", reason="ok", address=address)
                return VerifyResult(passed=True, code="passed", reason="解锁后通过", address=address)

            state_path = tmp_path / "state.json"
            scheduler = create_auto_verify_scheduler(
                db_path=db_path,
                profile_base_dir=str(profiles_base),
                max_failed_retries=1,
                runs_root=tmp_path / "runs",
                records_path=tmp_path / "records.jsonl",
                state_path=state_path,
                lock_path=tmp_path / ".lock",
                verify_fn=fake_verify,
                logger=_silent_logger("test.auto_verify.fault"),
            )

            # 1) 第 1 个账号遇到手机锁屏 -> 立即中止本轮，不跑第 2 个，且不消耗 k1 的连续失败配额
            r_locked = scheduler.run_once(trigger="locked")
            self.assertEqual(r_locked["processed"], 1)
            self.assertEqual(r_locked["failed"], 1)
            self.assertIn("failed_locked", r_locked["aborted_reason"])
            self.assertEqual(len(seen), 1)
            st1 = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(st1["accounts"][k1]["consecutive_failures"], 0)
            self.assertTrue(st1["accounts"][k1]["device_fault"])

            # 2) k1 抛未捕获异常时记为失败，但继续执行 k2 不崩溃
            phase["mode"] = "boom_first"
            seen.clear()
            r_boom = scheduler.run_once(trigger="boom")
            self.assertEqual(r_boom["processed"], 2)
            self.assertEqual(r_boom["failed"], 1)
            self.assertEqual(r_boom["passed"], 1)
            st2 = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertIn("unexpected boom", st2["accounts"][k1]["reason"])
            self.assertEqual(st2["accounts"][k1]["consecutive_failures"], 1)

    def test_active_login_skip_cross_process_lock_and_lifespan_periodic_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "checkin.db"
            profiles_base = tmp_path / "profiles"
            store = CheckinKeyStore(db_path=db_path)
            k_busy, k_ready = store.create_keys(count=2)
            self._register_account(store, k_busy, "busy@gmail.com", "t1")
            self._register_account(store, k_ready, "ready@gmail.com", "t2")

            ran_event = threading.Event()
            seen = []

            def fake_verify(address, **_kw):
                seen.append(address)
                ran_event.set()
                return VerifyResult(passed=True, code="passed", reason="ok", address=address)

            lock_path = tmp_path / ".auto_verify.lock"
            state_path = tmp_path / "state.json"
            scheduler = create_auto_verify_scheduler(
                db_path=db_path,
                profile_base_dir=str(profiles_base),
                interval_sec=0.1,
                startup_delay_sec=0.0,
                runs_root=tmp_path / "runs",
                records_path=tmp_path / "records.jsonl",
                state_path=state_path,
                lock_path=lock_path,
                verify_fn=fake_verify,
                active_email_checker=lambda email: email == "busy@gmail.com",
                logger=_silent_logger("test.auto_verify.life"),
            )

            # 1) 跨进程锁被占用时直接跳过本轮
            with CrossProcessFileLock(lock_path, blocking=False):
                busy_res = scheduler.run_once(trigger="locked_test")
                self.assertTrue(busy_res["skipped"])
                self.assertEqual(busy_res["skip_reason"], "lock_busy")
                self.assertEqual(seen, [])

            # 2) 接入 FastAPI lifespan 后自动启动定时线程、跳过登录中账号、执行待验证账号并在退出时停机
            mgr = create_checkin_task_manager(
                key_store=store,
                profile_base_dir=str(profiles_base),
                proxy="",
                heartbeat_timeout_sec=0.0,
            )
            app = create_checkin_app(
                mgr,
                audit_log_path=tmp_path / "audit.log",
                auto_verify_scheduler=scheduler,
            )
            with TestClient(app) as client:
                self.assertEqual(client.get("/").status_code, 200)
                self.assertTrue(ran_event.wait(timeout=3.0))
                self.assertTrue(scheduler.is_running())
                # 等待首轮完整落盘（避免退出上下文提前触发 stop_event 影响 next_run_at 断言）
                deadline = time.monotonic() + 3.0
                state = {}
                while time.monotonic() < deadline:
                    if state_path.is_file():
                        try:
                            cand = json.loads(state_path.read_text(encoding="utf-8"))
                            if isinstance(cand.get("last_round"), dict) and not cand.get("running"):
                                state = cand
                                break
                        except json.JSONDecodeError:
                            pass
                    time.sleep(0.02)
                self.assertTrue(bool(state.get("last_round")))
                self.assertEqual(state["last_round"]["skipped_active_login"], 1)
                self.assertEqual(state["last_round"]["passed"], 1)
                self.assertTrue(bool(state.get("next_run_at")))

            self.assertFalse(scheduler.is_running())
            self.assertEqual(len(seen), 1)
            self.assertIn("ready_gmail_com", seen[0])

            # 3) CLI --verify-status 可正常退出
            env = dict(os.environ)
            env["VIRTUAL_SHOP_LOG_DIR"] = "-"
            proc = subprocess.run(
                [sys.executable, "tools/google_checkin/web_server.py", "--verify-status"],
                cwd=str(Path(__file__).resolve().parents[1]),
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)


if __name__ == "__main__":
    unittest.main()
