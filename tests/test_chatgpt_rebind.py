# -*- coding: utf-8 -*-
"""tools/chatgpt_rebind 离线单测与全链路集成回归测试。"""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import time

from fastapi.testclient import TestClient
import pytest

from tools.chatgpt_rebind.browser_flow import classify_page_state, get_account_profile_dir
from tools.chatgpt_rebind.config import RebindConfig, load_config
from tools.chatgpt_rebind.open_profile import _resolve_target_dir
from tools.chatgpt_rebind.models import (
    ERR_CANCELLED,
    ERR_CLOUDFLARE_BLOCKED,
    ERR_INVALID_INPUT,
    ERR_INVALID_KEY,
    ERR_KEY_COMPLETED,
    ERR_OLD_EMAIL_LOCKED,
    KEY_STATUS_COMPLETED,
    KEY_STATUS_UNUSED,
    RebindPayload,
    RebindResult,
    RebindServiceError,
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_WAITING_EMAIL_CODE,
)
from tools.chatgpt_rebind.service import RebindService, validate_payload
from tools.chatgpt_rebind.store import RebindStore
from tools.chatgpt_rebind.web_server import create_app


VALID_BASE32_SECRET = "JBSWY3DPEHPK3PXP"


def _make_config(tmp_path: Path, **overrides) -> RebindConfig:
    defaults = dict(
        host="127.0.0.1",
        port=8092,
        proxy="",
        headless=True,
        db_path=str(tmp_path / "rebind.db"),
        screenshot_dir=str(tmp_path / "shots"),
        key_prefix="RB",
        max_concurrent=2,
        max_queued=4,
        default_max_attempts=3,
        email_code_timeout_sec=30.0,
        task_timeout_sec=60.0,
        auto_seed_dev_key=False,
    )
    defaults.update(overrides)
    return RebindConfig(**defaults)


def _wait_until(predicate, *, timeout: float = 5.0, interval: float = 0.03):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        val = predicate()
        if val:
            return val
        time.sleep(interval)
    return predicate()


# ----------------------------------------------------------------------
# 1. Config & Input Validation
# ----------------------------------------------------------------------


def test_load_config_reads_local_json_and_explicit_proxy(tmp_path: Path):
    cfg_file = tmp_path / "config.local.json"
    cfg_file.write_text(
        json.dumps(
            {
                "port": 18092,
                "proxy": "http://127.0.0.1:7891",
                "headless": True,
                "default_max_attempts": 4,
            }
        ),
        encoding="utf-8",
    )
    cfg = load_config(cfg_file)
    assert cfg.port == 18092
    assert cfg.resolve_proxy() == "http://127.0.0.1:7891"
    assert cfg.headless is True
    assert cfg.default_max_attempts == 4


def test_validate_payload_enforces_all_five_fields():
    p = validate_payload(
        access_key=" rb-aaaa-bbbb-cccc ",
        old_email="old@icloud.com",
        password="SecretPassword123!",
        totp_secret=VALID_BASE32_SECRET,
        new_email="new@qq.com",
    )
    assert p.access_key == "RB-AAAA-BBBB-CCCC"
    assert p.old_email == "old@icloud.com"
    assert p.new_email == "new@qq.com"

    # 同邮箱必须拦截
    with pytest.raises(RebindServiceError) as exc1:
        validate_payload(
            access_key="RB-1",
            old_email="same@qq.com",
            password="pwd",
            totp_secret=VALID_BASE32_SECRET,
            new_email="SAME@qq.com",
        )
    assert exc1.value.code == ERR_INVALID_INPUT

    # 非法 Base32 2FA 必须拦截
    with pytest.raises(RebindServiceError) as exc2:
        validate_payload(
            access_key="RB-1",
            old_email="a@icloud.com",
            password="pwd",
            totp_secret="NOT_VALID_BASE32_###",
            new_email="b@qq.com",
        )
    assert exc2.value.code == ERR_INVALID_INPUT

    # 支持直接传 6 位动态码
    p_direct = validate_payload(
        access_key="RB-1",
        old_email="a@icloud.com",
        password="pwd",
        totp_secret="123456",
        new_email="b@qq.com",
    )
    assert p_direct.totp_secret == "123456"


# ----------------------------------------------------------------------
# 2. Pure Page-State Classifier (Grounded in Live OpenAI Pages)
# ----------------------------------------------------------------------


def test_classify_page_state_covers_live_openai_screens():
    # Cloudflare 最高优先级
    assert (
        classify_page_state(
            url="https://auth.openai.com/oauth/authorize",
            title="请稍候…",
            body_text="正在进行安全验证\n本网站使用安全服务防护恶意自动程序。",
            has_password_input=True,
        )
        == "cloudflare"
    )
    # 邮箱验证码页（带“使用密码继续”绕行口）
    assert (
        classify_page_state(
            url="https://auth.openai.com/email-verification?auth_page=abc",
            title="检查你的收件箱 - OpenAI",
            body_text="输入我们刚刚向 xxx@icloud.com 发送的验证码\n使用密码继续",
            has_code_input=True,
            has_password_link=True,
        )
        == "auth_email_code_with_password_link"
    )
    # /email-verification 白屏渲染期绝不能误判为旧邮锁死
    assert (
        classify_page_state(
            url="https://auth.openai.com/email-verification?auth_page=loading",
            title="",
            body_text="",
            has_code_input=False,
            has_password_link=False,
        )
        == "auth_redirecting"
    )
    # 强锁旧邮箱页（无密码入口）
    assert (
        classify_page_state(
            url="https://auth.openai.com/email-verification?auth_page=xyz",
            title="检查你的收件箱 - OpenAI",
            body_text="输入我们刚刚向 xxx@icloud.com 发送的验证码",
            has_code_input=True,
            has_password_link=False,
        )
        == "auth_email_code_locked"
    )
    # 密码页
    assert (
        classify_page_state(
            url="https://auth.openai.com/log-in/password?auth_page=abc",
            title="请先验证是你本人 - OpenAI",
            body_text="请输入当前密码",
            has_password_input=True,
        )
        == "auth_password"
    )
    # 2FA 身份验证器页（即便页面标题为“请先验证是你本人”且路径为 /challenge 也不能误判为旧邮锁死）
    assert (
        classify_page_state(
            url="https://auth.openai.com/challenge",
            title="请先验证是你本人 - OpenAI",
            body_text="请先验证是你本人\n请输入身份验证器应用中的 6 位代码",
            has_code_input=True,
        )
        == "auth_2fa"
    )
    # 首页弹出登录弹窗过渡态不能误判为已登录
    assert (
        classify_page_state(
            url="https://chatgpt.com/",
            title="ChatGPT",
            body_text="登录或注册",
            has_login_button=False,
            has_login_modal=True,
        )
        == "chatgpt_logged_out"
    )
    # /auth/login_with 跳转过渡页与空白页绝不能误判为已登录
    assert (
        classify_page_state(
            url="https://chatgpt.com/auth/login_with?login_hint=a%40qq.com",
            title="",
            body_text="",
            has_login_button=False,
        )
        == "auth_redirecting"
    )
    assert (
        classify_page_state(
            url="https://chatgpt.com/",
            title="",
            body_text="   ",
            has_login_button=False,
        )
        == "auth_redirecting"
    )
    # ChatGPT 设置页弹窗状态
    assert (
        classify_page_state(
            url="https://chatgpt.com/settings/account",
            title="设置",
            body_text="账户",
            has_edit_email_modal=True,
        )
        == "edit_email_modal"
    )
    assert (
        classify_page_state(
            url="https://chatgpt.com/settings/account",
            title="设置",
            body_text="账户",
            has_verify_email_modal=True,
        )
        == "verify_email_modal"
    )


# ----------------------------------------------------------------------
# 3. Store & Privacy Isolation
# ----------------------------------------------------------------------


def test_store_key_lifecycle_and_zero_credential_persistence(tmp_path: Path):
    store = RebindStore(tmp_path / "test.db")
    key = store.create_keys(1, prefix="RB", max_attempts=2)[0]

    # 锁定 -> 失败不核销，释放回 unused 并累计 1 次失败
    store.acquire_key(key, "task-1")
    consumed = store.settle_key(key, "task-1", success=False, count_attempt=True)
    assert consumed is False
    rec = store.get_key(key)
    assert rec is not None and rec.status == KEY_STATUS_UNUSED and rec.attempt_count == 1

    # 模拟进程重启恢复遗留占位锁
    store.acquire_key(key, "task-stale")
    assert store.recover_stale_active_keys() == 1
    assert store.get_key(key).status == KEY_STATUS_UNUSED

    # 成功则永久核销
    store.acquire_key(key, "task-2")
    consumed2 = store.settle_key(key, "task-2", success=True, new_email="ok@qq.com")
    assert consumed2 is True
    rec2 = store.get_key(key)
    assert rec2 is not None and rec2.status == KEY_STATUS_COMPLETED and rec2.completed_new_email == "ok@qq.com"

    # 再次使用已核销卡密必须 Fail-Closed 拒绝
    with pytest.raises(RebindServiceError) as exc:
        store.acquire_key(key, "task-3")
    assert exc.value.code == ERR_KEY_COMPLETED


# ----------------------------------------------------------------------
# 4. End-to-End FastAPI + Service Orchestration (Happy Path, Fail-Closed, Cancel)
# ----------------------------------------------------------------------


def test_e2e_happy_path_with_wrong_code_retry_and_privacy_check(tmp_path: Path):
    cfg = _make_config(tmp_path)
    store = RebindStore(cfg.db_path)
    key = store.create_keys(1, prefix="RB", max_attempts=3)[0]

    secret_pwd = "SUPER_SECRET_PWD_9988"
    secret_totp = VALID_BASE32_SECRET

    def fake_executor(payload: RebindPayload, **kw) -> RebindResult:
        kw["on_progress"]("login", "模拟自动登录完成")
        kw["on_progress"]("send_email_code", "已向新邮箱发码")
        dl = time.time() + 20.0
        code1 = kw["wait_email_code"](payload.new_email, dl)
        assert code1 == "111111"
        kw["on_code_feedback"]("验证码无效，请重填")
        code2 = kw["wait_email_code"](payload.new_email, dl)
        assert code2 == "307923"
        kw["on_progress"]("verifying_email_code", "正在验证")
        return RebindResult(
            success=True,
            stage="completed",
            message=f"换绑成功：{payload.new_email}",
            reauth_triggered=True,
            duration_sec=1.2,
        )

    app = create_app(cfg, store=store, executor_fn=fake_executor)
    with TestClient(app) as client:
        # 静态首页 5 栏输入框均存在
        html = client.get("/").text
        for field_id in ("accessKey", "oldEmail", "password", "totpSecret", "newEmail"):
            assert f'id="{field_id}"' in html

        # 提交 5 栏任务
        resp = client.post(
            "/api/tasks",
            json={
                "access_key": key,
                "old_email": "old_user@icloud.com",
                "password": secret_pwd,
                "totp_secret": secret_totp,
                "new_email": "target@qq.com",
            },
        )
        assert resp.status_code == 200
        task_id = resp.json()["task"]["task_id"]

        # 等到进入 waiting_email_code
        view = _wait_until(
            lambda: (
                d["task"]
                if (d := client.get(f"/api/tasks/{task_id}").json())["task"]["status"] == STATUS_WAITING_EMAIL_CODE
                else None
            )
        )
        assert view is not None

        # 提交非法格式码被 400 拦截
        bad_fmt = client.post(f"/api/tasks/{task_id}/email-code", json={"code": "12ab"})
        assert bad_fmt.status_code == 400

        # 第一次填错 6 位码 -> 收到错误提示并重新等待
        r1 = client.post(f"/api/tasks/{task_id}/email-code", json={"code": "111111"})
        assert r1.status_code == 200
        view_retry = _wait_until(
            lambda: (
                d["task"]
                if (d := client.get(f"/api/tasks/{task_id}").json())["task"]["code_error"]
                and d["task"]["status"] == STATUS_WAITING_EMAIL_CODE
                else None
            )
        )
        assert view_retry is not None
        assert "验证码无效" in view_retry["code_error"]

        # 第二次填对 6 位码 -> 完成并核销卡密
        r2 = client.post(f"/api/tasks/{task_id}/email-code", json={"code": "307923"})
        assert r2.status_code == 200
        done = _wait_until(
            lambda: (
                d["task"]
                if (d := client.get(f"/api/tasks/{task_id}").json())["task"]["status"] == STATUS_COMPLETED
                else None
            )
        )
        assert done is not None
        assert done["key_consumed"] is True
        assert secret_pwd not in json.dumps(done)
        assert secret_totp not in json.dumps(done)

        # 卡密已核销，重复使用返回 409 KEY_COMPLETED
        reuse = client.post(
            "/api/tasks",
            json={
                "access_key": key,
                "old_email": "old_user@icloud.com",
                "password": secret_pwd,
                "totp_secret": secret_totp,
                "new_email": "target2@qq.com",
            },
        )
        assert reuse.status_code == 409
        assert reuse.json()["error_code"] == ERR_KEY_COMPLETED

    # 硬核隐私断言：SQLite 原始文件内容绝不能出现密码或 2FA 密钥明文
    raw_db = Path(cfg.db_path).read_bytes()
    assert secret_pwd.encode() not in raw_db
    assert secret_totp.encode() not in raw_db
    assert store.summarize_runs()["succeeded"] == 1


def test_cloudflare_and_old_email_locked_do_not_consume_key(tmp_path: Path):
    cfg = _make_config(tmp_path)
    store = RebindStore(cfg.db_path)
    key = store.create_keys(1, prefix="RB", max_attempts=3)[0]

    outcomes = [
        RebindResult(
            success=False,
            stage="login",
            message="触发 Cloudflare",
            error_code=ERR_CLOUDFLARE_BLOCKED,
            cloudflare_hit=True,
        ),
        RebindResult(
            success=False,
            stage="reauth",
            message="强锁旧邮箱",
            error_code=ERR_OLD_EMAIL_LOCKED,
            old_email_locked=True,
        ),
    ]

    def fake_executor(_payload: RebindPayload, **_kw) -> RebindResult:
        return outcomes.pop(0)

    svc = RebindService(cfg, store, executor_fn=fake_executor)
    try:
        t1 = svc.create_task(
            access_key=key,
            old_email="a@icloud.com",
            password="pwd",
            totp_secret=VALID_BASE32_SECRET,
            new_email="b@qq.com",
        )
        done1 = _wait_until(lambda: v if (v := svc.get_task(t1.task_id)).status == STATUS_FAILED else None)
        assert done1 is not None and done1.key_consumed is False
        assert store.get_key(key).status == KEY_STATUS_UNUSED
        assert store.get_key(key).attempt_count == 1

        # 同一张卡密可直接重试
        t2 = svc.create_task(
            access_key=key,
            old_email="a@icloud.com",
            password="pwd",
            totp_secret=VALID_BASE32_SECRET,
            new_email="c@qq.com",
        )
        done2 = _wait_until(lambda: v if (v := svc.get_task(t2.task_id)).status == STATUS_FAILED else None)
        assert done2 is not None and done2.key_consumed is False
        assert store.get_key(key).status == KEY_STATUS_UNUSED
        assert store.get_key(key).attempt_count == 2

        stats = store.summarize_runs()
        assert stats["cloudflare_hits"] == 1
        assert stats["old_email_locked_hits"] == 1
    finally:
        svc.close()


def test_cancel_while_waiting_releases_key_without_counting_attempt(tmp_path: Path):
    cfg = _make_config(tmp_path)
    store = RebindStore(cfg.db_path)
    key = store.create_keys(1, prefix="RB", max_attempts=3)[0]

    def fake_executor(payload: RebindPayload, **kw) -> RebindResult:
        code = kw["wait_email_code"](payload.new_email, time.time() + 20.0)
        if code is None and kw["is_cancelled"]():
            return RebindResult(success=False, stage="waiting_email_code", message="已取消", error_code=ERR_CANCELLED)
        return RebindResult(success=True, stage="completed", message="ok")

    svc = RebindService(cfg, store, executor_fn=fake_executor)
    try:
        t = svc.create_task(
            access_key=key,
            old_email="a@icloud.com",
            password="pwd",
            totp_secret=VALID_BASE32_SECRET,
            new_email="b@qq.com",
        )
        assert _wait_until(lambda: svc.get_task(t.task_id).status == STATUS_WAITING_EMAIL_CODE)
        svc.cancel_task(t.task_id)
        done = _wait_until(lambda: v if (v := svc.get_task(t.task_id)).status == STATUS_CANCELLED else None)
        assert done is not None and done.key_consumed is False
        rec = store.get_key(key)
        assert rec.status == KEY_STATUS_UNUSED
        assert rec.attempt_count == 0
    finally:
        svc.close()


def test_invalid_key_rejected_with_404(tmp_path: Path):
    cfg = _make_config(tmp_path)
    store = RebindStore(cfg.db_path)
    app = create_app(cfg, store=store)
    with TestClient(app) as client:
        resp = client.post(
            "/api/tasks",
            json={
                "access_key": "RB-DOES-NOT-EXIST",
                "old_email": "a@icloud.com",
                "password": "pwd",
                "totp_secret": VALID_BASE32_SECRET,
                "new_email": "b@qq.com",
            },
        )
        assert resp.status_code == 404
        assert resp.json()["error_code"] == ERR_INVALID_KEY


def test_account_profile_dir_naming_and_open_profile_resolver(tmp_path: Path):
    base = str(tmp_path / "chatgpt_accounts")
    pdir = get_account_profile_dir("2434954452@qq.com", base)
    assert pdir.endswith("2434954452_qq_com")
    Path(pdir).mkdir(parents=True, exist_ok=True)

    # 支持传邮箱、仅目录名、完整路径三种方式解析到同一持久化目录
    assert Path(_resolve_target_dir("2434954452@qq.com", base)).resolve() == Path(pdir).resolve()
    assert Path(_resolve_target_dir("2434954452_qq_com", base)).resolve() == Path(pdir).resolve()
    assert Path(_resolve_target_dir(pdir, base)).resolve() == Path(pdir).resolve()

