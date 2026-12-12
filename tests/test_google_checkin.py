# -*- coding: utf-8 -*-
"""`google_checkin` 模块离线单元测试（零网络、零真实浏览器、零生产库污染）。"""
import logging
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest

from fastapi.testclient import TestClient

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
    STATIC_INDEX_PATH,
    SUCCESS_CHECKIN_MESSAGE,
    create_checkin_app,
    create_checkin_task_manager,
)
import tools.google_login.key_store as _login_ks_mod
from tools.google_login.key_store import KeyRejectedError, KeyStore
from tools.google_login.login import GoogleLoginResult
import tools.google_login.login as _login_mod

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


if __name__ == "__main__":
    unittest.main()
