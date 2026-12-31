# -*- coding: utf-8 -*-
"""tools/chatgpt_rebind 离线单测与全链路集成回归测试。"""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import time

from fastapi.testclient import TestClient
import pytest

from tools.chatgpt_rebind.browser_flow import (
    classify_new_email_dialog_error,
    classify_page_state,
    get_account_profile_dir,
)
from tools.chatgpt_rebind.config import RebindConfig, load_config
from tools.chatgpt_rebind.open_profile import _resolve_target_dir
from tools.chatgpt_rebind.models import (
    ERR_ACCOUNT_NOT_FOUND,
    ERR_CANCELLED,
    ERR_CLOUDFLARE_BLOCKED,
    ERR_INVALID_INPUT,
    ERR_INVALID_KEY,
    ERR_KEY_COMPLETED,
    ERR_OLD_EMAIL_LOCKED,
    ERR_UPSTREAM_RATE_LIMITED,
    ERR_WRONG_PASSWORD,
    KEY_STATUS_COMPLETED,
    KEY_STATUS_UNUSED,
    RebindPayload,
    RebindResult,
    RebindServiceError,
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_WAITING_2FA,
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

    # 6 位临时动态码必须直接拦截（第一性原理：30 秒即过期，绝不妥协放行）
    with pytest.raises(RebindServiceError) as exc3:
        validate_payload(
            access_key="RB-1",
            old_email="a@icloud.com",
            password="pwd",
            totp_secret="123456",
            new_email="b@qq.com",
        )
    assert exc3.value.code == ERR_INVALID_INPUT

    # 兼容粘贴 otpauth:// 导出串并清洗选填联系 QQ
    p_uri = validate_payload(
        access_key="RB-1",
        old_email="a@icloud.com",
        password="pwd",
        totp_secret=f"otpauth://totp/OpenAI:a@icloud.com?secret={VALID_BASE32_SECRET}&issuer=OpenAI",
        new_email="b@qq.com",
        contact_qq=" 123456789 ",
    )
    assert p_uri.totp_secret == VALID_BASE32_SECRET
    assert p_uri.contact_qq == "123456789"

    # 未开 2FA 的账号允许第一屏留空
    p_no_2fa = validate_payload(
        access_key="RB-1",
        old_email="a@icloud.com",
        password="pwd",
        totp_secret="",
        new_email="b@qq.com",
    )
    assert p_no_2fa.totp_secret == ""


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
    # 未注册邮箱跳转“即可创建你的账户”必须拦截为 auth_create_account（绝不误建空号）
    assert (
        classify_page_state(
            url="https://auth.openai.com/email-verification?auth_page=newacct",
            title="检查你的收件箱 - OpenAI",
            body_text="检查你的收件箱\n输入我们刚刚发送至 typo@example.com 的验证码，即可创建你的账户\n使用密码继续",
            has_code_input=True,
            has_password_link=True,
        )
        == "auth_create_account"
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
    # 生产实证：纯 Google / Apple / Microsoft 快捷登录账号会直接跳转第三方登录域，必须秒级拦截而非 45s 超时
    assert (
        classify_page_state(
            url="https://accounts.google.com/v3/signin/identifier?login_hint=user%40gmail.com&app_domain=https%3A%2F%2Fauth.openai.com",
            title="登录 - Google 账号",
            body_text="使用 Google 账号登录 继续前往 OpenAI",
            has_email_input=True,
        )
        == "auth_third_party_sso"
    )
    assert (
        classify_page_state(
            url="https://appleid.apple.com/auth/authorize?client_id=openai",
            title="Sign in with Apple",
            body_text="Use your Apple Account to sign in to OpenAI",
        )
        == "auth_third_party_sso"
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
        # 静态首页 5 栏精简明文输入（密码明文无遮挡、首页不收集联系 QQ）、失败后补填 QQ 及跨窗口恢复逻辑均存在
        html = client.get("/").text
        for field_id in ("accessKey", "oldEmail", "password", "totpSecret", "newEmail"):
            assert f'id="{field_id}"' in html
        assert 'id="contactQq"' not in html
        assert 'id="password" type="text"' in html
        assert 'id="failContactQqInput"' in html
        assert "resumeSavedTaskIfAny" in html
        assert "supportQqText" in html

        # 提交 6 栏任务
        resp = client.post(
            "/api/tasks",
            json={
                "access_key": key,
                "old_email": "old_user@icloud.com",
                "password": secret_pwd,
                "totp_secret": secret_totp,
                "new_email": "target@qq.com",
                "contact_qq": "987654321",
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
        assert "验证码" in view_retry["code_error"]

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

    # 单表一行完整留档断言：本机后台库留存完整账密/2FA/QQ 供售后兜底，但对外任务接口绝不回传明文
    rec = store.get_key(key)
    assert rec is not None
    assert rec.old_email == "old_user@icloud.com"
    assert rec.password == secret_pwd
    assert rec.totp_secret == secret_totp
    assert rec.new_email == "target@qq.com"
    assert rec.completed_new_email == "target@qq.com"
    assert rec.contact_qq == "987654321"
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
        # Cloudflare 属于我方网络/风控故障，不扣减客户 5 次重试额度
        assert store.get_key(key).attempt_count == 0
        assert store.get_key(key).cloudflare_hit is True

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
        # 账号级原邮锁死计 1 次尝试
        assert store.get_key(key).attempt_count == 1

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


def test_interactive_2fa_supply_and_retry_via_api(tmp_path: Path):
    cfg = _make_config(tmp_path)
    store = RebindStore(cfg.db_path)
    key = store.create_keys(1, prefix="RB", max_attempts=3)[0]

    def fake_executor(payload: RebindPayload, **kw) -> RebindResult:
        # 模拟用户首填为空 -> 触发 waiting_2fa -> 收到交互补填密钥后成功继续
        assert payload.totp_secret == ""
        supplied = kw["wait_totp"]("请补充 2FA 密钥", time.time() + 20.0)
        assert supplied == VALID_BASE32_SECRET
        code = kw["wait_email_code"](payload.new_email, time.time() + 20.0)
        assert code == "654321"
        return RebindResult(success=True, stage="completed", message="换绑成功")

    app = create_app(cfg, store=store, executor_fn=fake_executor)
    with TestClient(app) as client:
        assert "submitTotpRetry" in client.get("/").text
        r = client.post(
            "/api/tasks",
            json={
                "access_key": key,
                "old_email": "a@qq.com",
                "password": "pwd",
                "totp_secret": "",
                "new_email": "b@gmail.com",
            },
        )
        assert r.status_code == 200
        tid = r.json()["task"]["task_id"]

        v_2fa = _wait_until(
            lambda: (
                d["task"]
                if (d := client.get(f"/api/tasks/{tid}").json())["task"]["status"] == STATUS_WAITING_2FA
                else None
            )
        )
        assert v_2fa is not None

        # 非法格式与 6 位临时动态码均被 400 硬拒，不会中断会话
        bad = client.post(f"/api/tasks/{tid}/totp", json={"totp_secret": "INVALID###"})
        assert bad.status_code == 400
        bad_6 = client.post(f"/api/tasks/{tid}/totp", json={"totp_secret": "123456"})
        assert bad_6.status_code == 400
        assert "6 位" in bad_6.json()["message"]

        # 补填合法 Base32 固定密钥 -> 立即落库留档并继续到达 waiting_email_code
        ok_totp = client.post(f"/api/tasks/{tid}/totp", json={"totp_secret": VALID_BASE32_SECRET})
        assert ok_totp.status_code == 200
        assert store.get_key(key).totp_secret == VALID_BASE32_SECRET
        v_email = _wait_until(
            lambda: (
                d["task"]
                if (d := client.get(f"/api/tasks/{tid}").json())["task"]["status"] == STATUS_WAITING_EMAIL_CODE
                else None
            )
        )
        assert v_email is not None

        assert client.post(f"/api/tasks/{tid}/email-code", json={"code": "654321"}).status_code == 200
        done = _wait_until(
            lambda: (
                d["task"]
                if (d := client.get(f"/api/tasks/{tid}").json())["task"]["status"] == STATUS_COMPLETED
                else None
            )
        )
        assert done is not None and done["key_consumed"] is True


def test_100_cycles_delete_dir_and_retry_stress(tmp_path: Path):
    """100 次“删除目录 -> 重试多类异常/成功场景”压测：验证零卡密泄漏、零锁残留、零凭据落盘。"""
    import shutil

    cfg = _make_config(tmp_path, max_concurrent=2, max_queued=8, default_max_attempts=200)
    store = RebindStore(cfg.db_path)
    key = store.create_keys(1, prefix="RB", max_attempts=200)[0]
    profile_root = tmp_path / "profiles"

    scenario_cycle = [
        ("wrong_email", ERR_ACCOUNT_NOT_FOUND, False, False),
        ("wrong_pwd", ERR_WRONG_PASSWORD, False, False),
        ("cloudflare", ERR_CLOUDFLARE_BLOCKED, True, False),
        ("old_locked", ERR_OLD_EMAIL_LOCKED, False, True),
        ("cancel", ERR_CANCELLED, False, False),
    ]

    def stress_executor(payload: RebindPayload, **kw) -> RebindResult:
        pdir = Path(get_account_profile_dir(payload.old_email, str(profile_root)))
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "dummy_cookie").write_text("ok", encoding="utf-8")
        idx = int(payload.new_email.split("@")[0].split("_")[-1])
        kind, err_code, cf_hit, old_locked = scenario_cycle[idx % len(scenario_cycle)]
        if kind == "cancel":
            kw["wait_totp"]("需要 2FA", time.time() + 10.0)
            return RebindResult(success=False, stage="waiting_2fa", message="cancelled", error_code=ERR_CANCELLED, profile_dir=str(pdir))
        return RebindResult(
            success=False,
            stage="login",
            message=kind,
            error_code=err_code,
            cloudflare_hit=cf_hit,
            old_email_locked=old_locked,
            profile_dir=str(pdir),
        )

    svc = RebindService(cfg, store, executor_fn=stress_executor)
    try:
        for i in range(100):
            # 每轮前删除账号持久化目录模拟冷启动重试
            pdir = Path(get_account_profile_dir("stress@qq.com", str(profile_root)))
            if pdir.exists():
                shutil.rmtree(pdir, ignore_errors=True)
            t = svc.create_task(
                access_key=key,
                old_email="stress@qq.com",
                password="Secret_Stress_Password_XYZ",
                totp_secret=VALID_BASE32_SECRET,
                new_email=f"target_{i}@gmail.com",
            )
            if i % len(scenario_cycle) == 4:
                assert _wait_until(lambda: svc.get_task(t.task_id).status == STATUS_WAITING_2FA)
                svc.cancel_task(t.task_id)
            done = _wait_until(
                lambda: v if (v := svc.get_task(t.task_id)).status in (STATUS_FAILED, STATUS_CANCELLED) else None
            )
            assert done is not None and done.key_consumed is False
            assert pdir.is_dir()

        rec = store.get_key(key)
        assert rec is not None and rec.status == KEY_STATUS_UNUSED
        # 100 轮中 20 轮是 cancel、20 轮是 cloudflare（我方风控不扣次数），其余 60 轮账号类失败各计 1 次
        assert rec.attempt_count == 60
        assert rec.old_email == "stress@qq.com"
        assert rec.password == "Secret_Stress_Password_XYZ"
        assert rec.totp_secret == VALID_BASE32_SECRET
        stats = store.summarize_runs(limit=200)
        assert stats["total_runs"] == 100
        assert stats["cloudflare_hits"] == 20
        assert stats["old_email_locked_hits"] == 20
    finally:
        svc.close()


# ----------------------------------------------------------------------
# 8. 登录段人机验证“观察/点击而非遇 CF 即停”与回跳恢复测试（纯离线模拟）
# ----------------------------------------------------------------------


def _make_test_payload() -> RebindPayload:
    return RebindPayload(
        access_key="RB-TEST",
        old_email="tester@qq.com",
        password="TestOnlyPassword_123",
        totp_secret=VALID_BASE32_SECRET,
        new_email="",
    )


class _DummyControl:
    def __init__(self, tag: str, events: list):
        self.tag = tag
        self.events = events

    def click(self, *args, **kwargs):
        self.events.append(("click", self.tag))

    def is_disabled(self):
        return False

    def is_visible(self, *args, **kwargs):
        return True


class _DummyPage:
    url = "https://auth.openai.com/"

    def is_closed(self):
        return False


def _run_scripted_auth_round(monkeypatch, script_states, *, deadline_sec=15.0, on_event=None):
    """按给定状态序列驱动 `_run_auth_round`，返回 `(RebindResult|None, events, run_stats)`。"""
    from tools.chatgpt_rebind import browser_flow as bf

    events: list = []
    seq = list(script_states)
    idx = {"i": 0}

    def fake_inspect(_page):
        i = idx["i"]
        idx["i"] += 1
        st = seq[min(i, len(seq) - 1)]
        body = {
            "cloudflare": "正在进行安全验证",
            "auth_password": "输入密码",
            "auth_email_code_with_password_link": "检查你的收件箱 使用密码继续",
            "auth_2fa": "查看你的身份验证器应用 输入身份验证器",
            "chatgpt_logged_in": "ChatGPT 新聊天",
        }.get(st, "")
        events.append(("inspect", st))
        return st, body

    def fake_first_visible(_container, selectors, *, timeout_ms=0):
        sels = tuple(selectors)
        if "input[type=\"password\"]" in sels:
            return _DummyControl("password", events)
        if any("使用密码继续" in s or "Continue with password" in s or "/log-in/password" in s for s in sels):
            return _DummyControl("pwd_link", events)
        if any("name=\"code\"" in s or "one-time-code" in s for s in sels):
            return _DummyControl("totp", events)
        return None

    def fake_fill(loc, value, submit_loc=None):
        events.append(("fill", loc.tag, value))

    def fake_tick(_page, _tracker):
        events.append(("cf_tick", ""))
        return ""

    monkeypatch.setattr(bf, "_inspect_page_state", fake_inspect)
    monkeypatch.setattr(bf, "_first_visible", fake_first_visible)
    monkeypatch.setattr(bf, "_fill_and_submit", fake_fill)
    monkeypatch.setattr(bf, "_tick_human_verification", fake_tick)
    monkeypatch.setattr(bf, "_save_debug_screenshot", lambda *a, **k: "")
    monkeypatch.setattr(bf, "_human_pause", lambda a=0, b=0: time.sleep(0.01))
    monkeypatch.setattr(bf, "get_totp_code", lambda *a, **k: "123456")
    monkeypatch.setattr(bf, "_is_2fa_submitting", lambda _p: False)
    monkeypatch.setattr(bf, "AUTH_PASSWORD_RETRY_COOLDOWN_SEC", 0.05)
    monkeypatch.setattr(bf, "AUTH_2FA_RETRY_COOLDOWN_SEC", 0.05)
    monkeypatch.setattr(bf, "AUTH_2FA_ERR_GRACE_SEC", 0.05)
    monkeypatch.setattr(bf, "AUTH_EMAIL_RETRY_COOLDOWN_SEC", 0.05)
    monkeypatch.setattr(bf, "AUTH_EMAIL_LOCKED_CONFIRM_SEC", 0.3)

    started = time.monotonic()
    run_stats = {"cloudflare_hit": False}
    res = bf._run_auth_round(
        _DummyPage(),
        _make_test_payload(),
        totp_state={"secret": VALID_BASE32_SECRET},
        deadline=started + deadline_sec,
        round_label="login",
        totp_timeout_sec=10.0,
        on_progress=lambda s, m: events.append(("progress", m)) if on_event is None else on_event(s, m),
        wait_totp=None,
        is_cancelled=lambda: False,
        screenshot_dir="",
        max_screenshots=0,
        started_at=started,
        reauth_triggered=False,
        run_stats=run_stats,
    )
    return res, events, run_stats


def test_human_verification_decision_rules():
    from tools.chatgpt_rebind import browser_flow as bf

    # 转圈核验中与已发 token：无论等多久、是否有点击冷却，一律只等不点
    assert bf.decide_human_verification_action(
        cf_elapsed_sec=99, since_last_click_sec=99, clicks_done=0,
        confirm_button_texts=("确认",), has_turnstile_checkbox=True, is_verifying_spinner=True,
    ) == "wait"
    assert bf.decide_human_verification_action(
        cf_elapsed_sec=99, since_last_click_sec=99, clicks_done=0,
        confirm_button_texts=("确认",), has_turnstile_checkbox=True, turnstile_token_len=128,
    ) == "wait"

    # 首次观察窗口内不打断自动安全校验
    assert bf.decide_human_verification_action(
        cf_elapsed_sec=2.0, since_last_click_sec=1e9, clicks_done=0, confirm_button_texts=("确认",),
    ) == "wait"

    # 观察窗口结束后：优先点明确确认按钮，其次点 Turnstile 勾选框
    after_delay = bf.HUMAN_VERIFY_FIRST_CLICK_DELAY_SEC + 1
    assert bf.decide_human_verification_action(
        cf_elapsed_sec=after_delay, since_last_click_sec=1e9, clicks_done=0, confirm_button_texts=("Verify you are human",),
    ) == "click_confirm"
    assert bf.decide_human_verification_action(
        cf_elapsed_sec=after_delay, since_last_click_sec=1e9, clicks_done=0, has_turnstile_checkbox=True,
    ) == "click_turnstile"
    # 纯转圈页（无按钮无勾选框）：只等不点
    assert bf.decide_human_verification_action(
        cf_elapsed_sec=after_delay, since_last_click_sec=1e9, clicks_done=0,
    ) == "wait"

    # 点击冷却中与达到单段点击上限后：只等不点，绝不返回停止/终止信号
    assert bf.decide_human_verification_action(
        cf_elapsed_sec=99, since_last_click_sec=1.0, clicks_done=1, has_turnstile_checkbox=True,
    ) == "wait"
    assert bf.decide_human_verification_action(
        cf_elapsed_sec=999, since_last_click_sec=999, clicks_done=bf.HUMAN_VERIFY_MAX_CLICKS_PER_EPISODE,
        confirm_button_texts=("确认",), has_turnstile_checkbox=True,
    ) == "wait"


def test_confirm_and_login_button_whitelists_never_match_logout_or_oauth():
    from tools.chatgpt_rebind import browser_flow as bf

    for bad in ("退出登录", "Log out", "使用 Google 账户继续", "Continue with Google", "删除账户"):
        assert not bf._is_safe_confirm_text(bad)
    for good in ("确认", "确定", "继续", "确认继续", "Continue"):
        # “确认继续”不在白名单精确集合内应为 False，其余在集合内为 True
        assert bf._is_safe_confirm_text(good) == (good.lower() in bf._CONFIRM_BUTTON_TEXTS)
    assert all('has-text("登录")' not in sel for sel in bf._LOGIN_BUTTON_SELECTORS)


def test_mfa_path_with_lingering_password_input_classifies_as_2fa():
    st = classify_page_state(
        url="https://auth.openai.com/mfa-challenge/abc123",
        title="查看你的身份验证器应用 - OpenAI",
        body_text="查看你的身份验证器应用 输入身份验证器应用中为你的账户生成的当前 6 位验证码。",
        has_password_input=True,
        has_code_input=True,
    )
    assert st == "auth_2fa"


def test_run_auth_round_survives_cloudflare_and_completes_login(monkeypatch):
    script = (
        ["cloudflare"] * 6
        + ["auth_password", "auth_password"]
        + ["cloudflare"] * 5
        + ["chatgpt_logged_in", "chatgpt_logged_in"]
    )
    res, events, stats = _run_scripted_auth_round(monkeypatch, script, deadline_sec=20.0)
    assert res is None
    assert stats["cloudflare_hit"] is True
    assert sum(1 for e in events if e[0] == "cf_tick") >= 8
    assert sum(1 for e in events if e[0] == "fill" and e[1] == "password") >= 1


def test_run_auth_round_cf_bounce_to_email_code_does_not_trigger_old_email_locked(monkeypatch):
    # 输完密码 -> CF 人机验证 -> 放行后 OAuth 被重置回邮箱验证码页（有“使用密码继续”）-> 再回密码页 -> 2FA -> 登录成功
    script = (
        ["auth_password", "auth_password"]
        + ["cloudflare"] * 3
        + ["auth_email_code_with_password_link"] * 2
        + ["auth_password", "auth_password", "auth_password", "auth_password", "auth_password", "auth_password"]
        + ["auth_2fa", "auth_2fa", "auth_2fa", "auth_2fa", "auth_2fa", "auth_2fa"]
        + ["chatgpt_logged_in", "chatgpt_logged_in"]
    )
    res, events, stats = _run_scripted_auth_round(monkeypatch, script, deadline_sec=20.0)
    assert res is None, f"不应误判为终态失败，实际返回 {res}"
    pwd_fills = [e for e in events if e[0] == "fill" and e[1] == "password"]
    assert len(pwd_fills) >= 2  # CF 回跳后按冷却自动重输密码，而非一次性布尔开关只输一次
    assert any(e == ("click", "pwd_link") for e in events)
    assert any(e == ("fill", "totp", "123456") for e in events)


def test_run_auth_round_persistent_cloudflare_only_times_out_at_deadline(monkeypatch):
    t0 = time.monotonic()
    res, _events, stats = _run_scripted_auth_round(monkeypatch, ["cloudflare"], deadline_sec=1.2)
    elapsed = time.monotonic() - t0
    assert res is not None and not res.success
    assert res.error_code == ERR_CLOUDFLARE_BLOCKED
    assert res.cloudflare_hit is True and stats["cloudflare_hit"] is True
    assert "总时限" in res.message
    assert elapsed >= 1.1  # 证明不是一遇 CF 立即退出，而是持续观察到了 deadline


def test_run_auth_round_deadline_boundary_rechecks_logged_in(monkeypatch):
    from tools.chatgpt_rebind import browser_flow as bf

    seq = ["auth_redirecting"] * 3 + ["chatgpt_logged_in"]
    res, _events, _stats = _run_scripted_auth_round(monkeypatch, seq, deadline_sec=0.25)
    assert res is None


def test_inspect_human_verification_controls_suppresses_fallback_points_in_spinner(monkeypatch):
    from tools.chatgpt_rebind import browser_flow as bf

    monkeypatch.setattr(bf, "_turnstile_token_len", lambda _p: 0)
    monkeypatch.setattr(bf, "_safe_body_text", lambda _p: "auth.openai.com 正在验证您是否是真人。这可能需要几秒钟时间。")

    class _InvisibleCheckbox:
        def is_visible(self, timeout=0):
            return False

    class _LocList:
        def __init__(self, items):
            self._items = items

        def count(self):
            return len(self._items)

        def nth(self, i):
            return self._items[i]

    class _FrameEl:
        def bounding_box(self):
            return {"x": 42, "y": 280, "width": 300, "height": 65}

    class _FakeFrame:
        url = "https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/g/turnstile/if/ov2/av0/rcv/deadbeef/0x4AAAA/test/auto/"

        def locator(self, sel):
            if sel == "body":
                return type("B", (), {"inner_text": lambda self, timeout=0: "请验证您是真人"})()
            return _LocList([_InvisibleCheckbox()])

        def frame_element(self):
            return _FrameEl()

    fake_frame = _FakeFrame()
    fake_page = type(
        "P",
        (),
        {
            "frames": [fake_frame],
            "main_frame": object(),
            "locator": lambda self, sel: _LocList([]),
        },
    )()

    controls = bf._inspect_human_verification_controls(fake_page)
    assert controls["is_verifying_spinner"] is True
    assert controls["widget_click_points"] == []
    assert controls["has_turnstile"] is False



def test_ensure_logged_in_single_source_and_cookie_reset(monkeypatch):
    from tools.chatgpt_rebind import browser_flow as bf

    monkeypatch.setattr(bf, "_human_pause", lambda *a, **k: None)
    monkeypatch.setattr(bf, "_save_debug_screenshot", lambda *a, **k: "")

    class _Ctx:
        def __init__(self):
            self.cleared = 0

        def clear_cookies(self):
            self.cleared += 1

    class _Page:
        def __init__(self):
            self.goto_urls = []

        def goto(self, url, **kwargs):
            self.goto_urls.append(url)

    payload = _make_test_payload()

    def call_ensure(auth_results, session_results):
        ctx, page = _Ctx(), _Page()
        calls = {"auth": 0, "session": 0}

        def fake_auth(*a, **k):
            r = auth_results[min(calls["auth"], len(auth_results) - 1)]
            calls["auth"] += 1
            return r

        def fake_session(*a, **k):
            r = session_results[min(calls["session"], len(session_results) - 1)]
            calls["session"] += 1
            return r

        monkeypatch.setattr(bf, "_run_auth_round", fake_auth)
        monkeypatch.setattr(bf, "_confirm_expected_session", fake_session)
        res = bf._ensure_logged_in(
            ctx, page, payload,
            deadline=time.monotonic() + 60,
            totp_state={"secret": payload.totp_secret},
            totp_timeout_sec=10.0,
            on_progress=lambda s, m: None,
            wait_totp=None,
            is_cancelled=lambda: False,
            screenshot_dir="",
            max_screenshots=0,
            started_at=time.monotonic(),
            run_stats={"cloudflare_hit": False},
        )
        return res, ctx, calls

    # 1) 一次通过：不清理 Cookie
    res, ctx, calls = call_ensure([None], [(True, payload.old_email)])
    assert res is None and ctx.cleared == 0 and calls["auth"] == 1

    # 2) 目录残留别人 Cookie：清 Cookie 重登一次后成功
    res, ctx, calls = call_ensure(
        [None, None],
        [(False, "someone_else@qq.com"), (True, payload.old_email)],
    )
    assert res is None and ctx.cleared == 1 and calls["auth"] == 2

    # 3) 状态机返回明确硬错误：原样返回且不清理 Cookie
    hard_err = RebindResult(success=False, stage="login", message="密码错", error_code=ERR_WRONG_PASSWORD)
    res, ctx, calls = call_ensure([hard_err], [(False, "")])
    assert res is hard_err and ctx.cleared == 0

    # 4) 两个公开入口都确实调用唯一的 `_ensure_logged_in`（不各自维护一套登录流程）
    import inspect
    assert "_ensure_logged_in(" in inspect.getsource(bf.execute_login)
    assert "_ensure_logged_in(" in inspect.getsource(bf.execute_rebind)
    assert "def _relogin_once" not in inspect.getsource(bf.execute_login)


# ----------------------------------------------------------------------
# 9. 本轮实证缺陷回归测试（401 延迟跳转、2FA 旧红字缓冲、并发防重、限流与句柄释放）
# ----------------------------------------------------------------------


def test_reauth_waits_for_delayed_redirect_leaving_settings(monkeypatch):
    """回归：401 后网页在 edit_email_modal 停留数秒才跳去 auth.openai.com，绝不能提前误判重验完成。"""
    from tools.chatgpt_rebind import browser_flow as bf

    seq = (
        ["edit_email_modal"] * 4
        + ["auth_redirecting", "auth_password", "auth_password", "auth_2fa", "auth_2fa"]
        + ["chatgpt_settings_account", "chatgpt_settings_account"]
    )
    idx = {"i": 0}
    events: list = []

    def fake_inspect(_page):
        i = idx["i"]
        idx["i"] += 1
        st = seq[min(i, len(seq) - 1)]
        events.append(("inspect", st))
        return st, {"auth_password": "输入密码", "auth_2fa": "身份验证器"}.get(st, "")

    monkeypatch.setattr(bf, "_inspect_page_state", fake_inspect)
    monkeypatch.setattr(
        bf,
        "_first_visible",
        lambda _c, sels, timeout_ms=0: _DummyControl("pwd" if 'input[type="password"]' in sels else "totp", events),
    )
    monkeypatch.setattr(bf, "_fill_and_submit", lambda loc, val, sub=None: events.append(("fill", loc.tag, val)))
    monkeypatch.setattr(bf, "_save_debug_screenshot", lambda *a, **k: "")
    monkeypatch.setattr(bf, "_human_pause", lambda a=0, b=0: time.sleep(0.01))
    monkeypatch.setattr(bf, "get_totp_code", lambda *a, **k: "654321")
    monkeypatch.setattr(bf, "_is_2fa_submitting", lambda _p: False)
    monkeypatch.setattr(bf, "REAUTH_LEAVE_WAIT_SEC", 5.0)
    monkeypatch.setattr(bf, "AUTH_2FA_ERR_GRACE_SEC", 0.05)

    res = bf._run_auth_round(
        _DummyPage(),
        _make_test_payload(),
        totp_state={"secret": VALID_BASE32_SECRET},
        deadline=time.monotonic() + 15.0,
        round_label="reauth",
        totp_timeout_sec=10.0,
        on_progress=lambda s, m: None,
        wait_totp=None,
        is_cancelled=lambda: False,
        screenshot_dir="",
        max_screenshots=0,
        started_at=time.monotonic(),
        reauth_triggered=True,
        require_auth_visit=True,
    )
    assert res is None
    assert any(e[0] == "fill" and e[1] == "pwd" for e in events)
    assert any(e[0] == "fill" and e[1] == "totp" for e in events)


def test_2fa_stale_error_grace_prevents_premature_reprompt(monkeypatch):
    """回归：第一次 2FA 失败留有红字，补填正确密钥提交后在官方跳转期内绝不能被旧红字再次弹框卡死。"""
    from tools.chatgpt_rebind import browser_flow as bf

    submitted: list[str] = []
    submit_ts: list[float] = []
    prompts: list[str] = []

    def fake_inspect(_page):
        if len(submitted) == 0:
            return "auth_2fa", "查看你的身份验证器应用 验证码"
        if len(submitted) == 1:
            return "auth_2fa", "查看你的身份验证器应用 验证码无效"
        # 第二次提交了正确密钥，模拟 OpenAI 0.25s 后才跳转，期间旧红字仍在 DOM 中
        if time.monotonic() - submit_ts[-1] < 0.25:
            return "auth_2fa", "查看你的身份验证器应用 验证码无效"
        return "chatgpt_logged_in", "ChatGPT 新聊天"

    def fake_wait_totp(reason, _dl):
        prompts.append(reason)
        return VALID_BASE32_SECRET

    monkeypatch.setattr(bf, "_inspect_page_state", fake_inspect)
    monkeypatch.setattr(bf, "_first_visible", lambda *a, **k: _DummyControl("totp", []))
    monkeypatch.setattr(bf, "_fill_and_submit", lambda loc, val, sub=None: (submitted.append(val), submit_ts.append(time.monotonic())))
    monkeypatch.setattr(bf, "_save_debug_screenshot", lambda *a, **k: "")
    monkeypatch.setattr(bf, "_human_pause", lambda a=0, b=0: time.sleep(0.03))
    monkeypatch.setattr(bf, "get_totp_code", lambda sec, **k: "999999" if sec != VALID_BASE32_SECRET else "123456")
    monkeypatch.setattr(bf, "_is_2fa_submitting", lambda _p: False)
    monkeypatch.setattr(bf, "AUTH_2FA_ERR_GRACE_SEC", 0.6)

    started = time.monotonic()
    stats = {"cloudflare_hit": False, "deadline": started + 10.0}
    res = bf._run_auth_round(
        _DummyPage(),
        RebindPayload("", "tester@qq.com", "pwd", "AAAAAAAAAAAAAAAA", ""),
        totp_state={"secret": "AAAAAAAAAAAAAAAA"},
        deadline=started + 10.0,
        round_label="login",
        totp_timeout_sec=10.0,
        on_progress=lambda s, m: None,
        wait_totp=fake_wait_totp,
        is_cancelled=lambda: False,
        screenshot_dir="",
        max_screenshots=0,
        started_at=started,
        reauth_triggered=False,
        run_stats=stats,
    )
    assert res is None
    assert len(prompts) == 1  # 只弹窗补填了一次，没有被旧红字二次误杀
    assert submitted == ["999999", "123456"]
    assert stats["deadline"] >= started + 10.0


def test_same_email_dedup_and_queued_cancel_skips_executor(tmp_path: Path):
    import threading

    cfg = _make_config(tmp_path, max_concurrent=1, max_queued=3)
    store = RebindStore(cfg.db_path)
    k1, k2, k3 = store.create_keys(3)
    blocker = threading.Event()
    called_keys: list[str] = []

    def fake_exec(payload: RebindPayload, **kw) -> RebindResult:
        called_keys.append(payload.access_key)
        if payload.access_key == k1:
            blocker.wait(timeout=3.0)
        return RebindResult(success=False, stage="login", message="done", error_code=ERR_WRONG_PASSWORD)

    svc = RebindService(cfg, store, executor_fn=fake_exec)
    try:
        t1 = svc.create_task(
            access_key=k1, old_email="dup@qq.com", password="p", totp_secret="", new_email="n1@gmail.com"
        )
        # 同一原账号并发提交立刻 409 拒绝，绝不占槽等 300s 锁
        with pytest.raises(RebindServiceError) as dup_exc:
            svc.create_task(
                access_key=k2, old_email="DUP@qq.com", password="p", totp_secret="", new_email="n2@gmail.com"
            )
        assert dup_exc.value.http_status == 409

        # 不同原账号排队后被取消：状态立即变 cancelled 且轮到时绝不调用执行器
        t3 = svc.create_task(
            access_key=k3, old_email="other@qq.com", password="p", totp_secret="", new_email="n3@gmail.com"
        )
        snap = svc.cancel_task(t3.task_id)
        assert snap.status == STATUS_CANCELLED
        blocker.set()
        assert _wait_until(lambda: svc.get_task(t1.task_id).status == STATUS_FAILED)
        assert _wait_until(lambda: store.get_key(k3).status == KEY_STATUS_UNUSED)
        assert called_keys == [k1]
    finally:
        svc.close()


def test_anti_abuse_rate_limit_bad_key_and_health_protection(tmp_path: Path):
    cfg = _make_config(tmp_path)
    store = RebindStore(cfg.db_path)
    app = create_app(cfg, store=store, write_rate_limit=50, general_rate_limit=50)
    with TestClient(app) as client:
        # 1) 公网反代请求 /api/health 绝不暴露内部统计
        pub_h = client.get("/api/health", headers={"x-forwarded-for": "1.2.3.4"}).json()
        assert pub_h == {"ok": True}
        # 本机直连可见完整统计
        loc_h = client.get("/api/health").json()
        assert "stats" in loc_h

        # 2) 单 IP 连续输错卡密 10 次后触发 429 冷却防猜码
        for i in range(10):
            r = client.post(
                "/api/tasks",
                headers={"x-forwarded-for": "9.9.9.9"},
                json={
                    "access_key": f"RB-BAD-{i}",
                    "old_email": "a@qq.com",
                    "password": "p",
                    "totp_secret": "",
                    "new_email": "b@gmail.com",
                },
            )
            assert r.status_code == 404
        blocked = client.post(
            "/api/tasks",
            headers={"x-forwarded-for": "9.9.9.9"},
            json={
                "access_key": "RB-BAD-11",
                "old_email": "a@qq.com",
                "password": "p",
                "totp_secret": "",
                "new_email": "b@gmail.com",
            },
        )
        assert blocked.status_code == 429

    # 3) IP 写限流中间件触发 429
    app_rl = create_app(cfg, store=store, write_rate_limit=2, general_rate_limit=10)
    with TestClient(app_rl) as client_rl:
        for _ in range(2):
            client_rl.post(
                "/api/tasks",
                headers={"x-forwarded-for": "8.8.8.8"},
                json={
                    "access_key": "RB-X",
                    "old_email": "a@qq.com",
                    "password": "p",
                    "totp_secret": "",
                    "new_email": "b@gmail.com",
                },
            )
        rl_resp = client_rl.post(
            "/api/tasks",
            headers={"x-forwarded-for": "8.8.8.8"},
            json={
                "access_key": "RB-X",
                "old_email": "a@qq.com",
                "password": "p",
                "totp_secret": "",
                "new_email": "b@gmail.com",
            },
        )
        assert rl_resp.status_code == 429
        assert "Retry-After" in rl_resp.headers


def test_store_closes_sqlite_connections_cleanly_and_execute_login_handles_launch_error(monkeypatch, tmp_path: Path):
    from tools.chatgpt_rebind import browser_flow as bf

    # 1) 验证 SQLite 文件操作后立即关闭连接句柄（Windows 下直接删除 db 文件不报 WinError 32）
    db_file = tmp_path / "handle_check.db"
    st = RebindStore(db_file)
    k = st.create_keys(1)[0]
    st.acquire_key(k, "t1", old_email="a@qq.com", password="p", totp_secret=VALID_BASE32_SECRET, new_email="b@qq.com", contact_qq="10001")
    st.update_key_totp(k, "t1", VALID_BASE32_SECRET)
    st.settle_key(k, "t1", success=False, error_code=ERR_WRONG_PASSWORD)
    db_file.unlink()
    assert not db_file.exists()

    # 2) execute_login 启动浏览器前异常绝不再抛 UnboundLocalError
    class _BoomPW:
        def __enter__(self):
            class _P:
                class chromium:
                    @staticmethod
                    def launch_persistent_context(**_kw):
                        raise RuntimeError("simulated chrome crash")
            return _P()

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(bf, "sync_playwright", lambda: _BoomPW())
    res = bf.execute_login(
        RebindPayload("", "a@qq.com", "pwd", "", ""),
        profile_base_dir=str(tmp_path / "profiles"),
    )
    assert res.success is False and res.stage == "browser_error"


def test_tunnel_supervisor_config_detection_and_clean_stop(tmp_path: Path):
    import io
    from tools.chatgpt_rebind.web_server import TunnelSupervisor

    fake_exe = tmp_path / "frpc.exe"
    fake_cfg = tmp_path / "frpc.toml"
    sup_missing = TunnelSupervisor(exe_path=fake_exe, config_path=fake_cfg, public_url="https://rebind.easyeverything.top")
    assert sup_missing.is_configured() is False
    assert sup_missing.start() is False

    fake_exe.write_bytes(b"exe")
    fake_cfg.write_text("serverAddr = '43.131.225.155'\n", encoding="utf-8")

    started_cmds = []
    terminated = []

    class _FakeProc:
        def __init__(self):
            self._alive = True
            self.stdout = io.StringIO("start proxy success\n")

        def poll(self):
            return None if self._alive else 0

        def terminate(self):
            self._alive = False
            terminated.append(True)

        def wait(self, timeout=None):
            self._alive = False
            return 0

    def fake_popen(cmd, **_kw):
        started_cmds.append(cmd)
        return _FakeProc()

    sup = TunnelSupervisor(
        exe_path=fake_exe,
        config_path=fake_cfg,
        public_url="https://rebind.easyeverything.top",
        restart_delay_sec=5.0,
        popen_fn=fake_popen,
    )
    assert sup.is_configured() is True
    assert sup.start() is True
    assert _wait_until(lambda: len(started_cmds) == 1)
    sup.stop()
    assert started_cmds[0][0] == str(fake_exe)
    assert started_cmds[0][-1] == str(fake_cfg)


def test_support_qq_hidden_until_valid_key_verified(tmp_path: Path):
    """合规与黑盒边界：未验卡与正常运行期严禁暴露售后 QQ 或任何内部执行细节；仅失败/2FA受阻时按需下发售后 QQ。"""
    secret_qq = "2290583208"
    cfg = _make_config(tmp_path, support_qq=secret_qq)
    store = RebindStore(cfg.db_path)
    k_2fa, k_fail = store.create_keys(2, prefix="RB", max_attempts=3)

    def fake_executor(payload: RebindPayload, **kw) -> RebindResult:
        # 故意写入敏感内部技术词，验证对外接口严格黑盒屏蔽、绝不外泄
        kw["on_progress"]("open_settings", "正在启动独立浏览器并处理 Cloudflare 安全校验和代理切换…")
        if payload.access_key == k_fail:
            return RebindResult(
                success=False,
                stage="cloudflare",
                message="Cloudflare 拦截 Chrome 浏览器进程与代理出口",
                error_code=ERR_CLOUDFLARE_BLOCKED,
                cloudflare_hit=True,
            )
        supplied = kw["wait_totp"]("需要补充 2FA 固定密钥", time.time() + 15.0)
        if not supplied:
            return RebindResult(success=False, stage="waiting_2fa", message="cancelled", error_code=ERR_CANCELLED)
        return RebindResult(success=True, stage="completed", message="ok")

    app = create_app(cfg, store=store, executor_fn=fake_executor)
    with TestClient(app) as client:
        # 1) 初始页面 HTML 与 /api/config 严禁包含售后 QQ、4步条或底部说明大卡片
        html = client.get("/").text
        assert secret_qq not in html
        assert "tips-card" not in html
        assert "step1" not in html
        pub_cfg = client.get("/api/config").json()
        assert "support_qq" not in pub_cfg
        assert secret_qq not in json.dumps(pub_cfg)

        # 2) 未验卡或伪造卡密绝不暴露售后 QQ
        for bad_totp in ("123456", ""):
            r = client.post(
                "/api/tasks",
                json={
                    "access_key": "RB-FAKE-0000-0000",
                    "old_email": "a@icloud.com",
                    "password": "pwd",
                    "totp_secret": bad_totp,
                    "new_email": "b@qq.com",
                },
            )
            assert r.status_code in (400, 404)
            assert secret_qq not in r.text

        # 3) 伪造 task_id 探测 /totp 接口先返 404，绝不暴露售后 QQ
        r_fake_totp = client.post("/api/tasks/fake_task_id/totp", json={"totp_secret": "123456"})
        assert r_fake_totp.status_code == 404
        assert secret_qq not in r_fake_totp.text

        # 4) 有效卡密提交进入 queued/running：严格黑盒化（无 stage/error_code、无浏览器/Cloudflare字样、无售后QQ）
        r_ok = client.post(
            "/api/tasks",
            json={
                "access_key": k_2fa,
                "old_email": "a@icloud.com",
                "password": "pwd",
                "totp_secret": "",
                "new_email": "b@qq.com",
            },
        )
        assert r_ok.status_code == 200
        body_ok = r_ok.json()
        assert "support_qq" not in body_ok
        assert "stage" not in body_ok["task"]
        assert "error_code" not in body_ok["task"]
        for leaked in ("浏览器", "槽位", "Cloudflare", "Chrome", "代理"):
            assert leaked not in json.dumps(body_ok, ensure_ascii=False)
        tid = body_ok["task"]["task_id"]

        # 进入 waiting_2fa 后才下发售后 QQ（防无固定密钥客户卡死）
        v_2fa = _wait_until(
            lambda: (
                d
                if (d := client.get(f"/api/tasks/{tid}").json())["task"]["status"] == STATUS_WAITING_2FA
                else None
            )
        )
        assert v_2fa is not None and v_2fa["support_qq"] == secret_qq
        assert "stage" not in v_2fa["task"]

        r_mid_bad = client.post(f"/api/tasks/{tid}/totp", json={"totp_secret": "123456"})
        assert r_mid_bad.status_code == 400
        assert secret_qq in r_mid_bad.json()["message"]

        client.post(f"/api/tasks/{tid}/cancel")
        _wait_until(lambda: client.get(f"/api/tasks/{tid}").json()["task"]["status"] == STATUS_CANCELLED)

        # 5) 失败终态：按需下发售后 QQ，同时彻底屏蔽内部 Cloudflare/Chrome/代理细节（仅落本地库不外泄）
        r_f = client.post(
            "/api/tasks",
            json={
                "access_key": k_fail,
                "old_email": "c@icloud.com",
                "password": "pwd",
                "totp_secret": "",
                "new_email": "d@qq.com",
            },
        )
        assert r_f.status_code == 200
        tid_f = r_f.json()["task"]["task_id"]
        v_fail = _wait_until(
            lambda: (
                d
                if (d := client.get(f"/api/tasks/{tid_f}").json())["task"]["status"] == STATUS_FAILED
                else None
            )
        )
        assert v_fail is not None and v_fail["support_qq"] == secret_qq
        fail_raw = json.dumps(v_fail, ensure_ascii=False)
        assert "stage" not in v_fail["task"] and "error_code" not in v_fail["task"]
        for leaked in ("Cloudflare", "Chrome", "浏览器", "代理"):
            assert leaked not in fail_raw
        # 验证内部本地数据库仍完整记录真实技术故障原因，便于后台排查
        rec_f = store.get_key(k_fail)
        assert rec_f is not None and rec_f.last_error_code == ERR_CLOUDFLARE_BLOCKED and rec_f.cloudflare_hit is True

        # 6) 失败后用户可在售后卡内补填自己的联系 QQ，直接落库且假 task_id 返回 404
        assert client.post("/api/tasks/nonexistent/contact-qq", json={"contact_qq": "12345678"}).status_code == 404
        r_qq_bad = client.post(f"/api/tasks/{tid_f}/contact-qq", json={"contact_qq": "12"})
        assert r_qq_bad.status_code == 400
        r_qq_ok = client.post(f"/api/tasks/{tid_f}/contact-qq", json={"contact_qq": "88886666"})
        assert r_qq_ok.status_code == 200
        assert store.get_key(k_fail).contact_qq == "88886666"


def test_upstream_rate_limit_classification_and_stdout_white_logging(tmp_path: Path):
    """回归：OpenAI 提示“请求过多”属瞬态频控而非新邮箱无效，不扣减重试次数；且本机日志走 stdout 正常白字。"""
    import logging
    import sys
    from tools.chatgpt_rebind.web_server import configure_logging

    assert classify_new_email_dialog_error("你发送的请求过多。请稍后重试。如需帮助，请在帮助中心开启聊天。") == "rate_limit"
    assert classify_new_email_dialog_error("Too many requests, please try again later") == "rate_limit"
    assert classify_new_email_dialog_error("此电子邮箱已被使用") == "rejected"
    assert classify_new_email_dialog_error("This email address is already in use") == "rejected"
    assert classify_new_email_dialog_error("") == ""

    cfg = _make_config(tmp_path)
    store = RebindStore(cfg.db_path)
    k = store.create_keys(1, prefix="RB", max_attempts=3)[0]

    def fake_rl_exec(_payload: RebindPayload, **_kw) -> RebindResult:
        return RebindResult(
            success=False,
            stage="send_email_code",
            message="OpenAI 提示请求过多",
            error_code=ERR_UPSTREAM_RATE_LIMITED,
        )

    app = create_app(cfg, store=store, executor_fn=fake_rl_exec)
    with TestClient(app) as client:
        r = client.post(
            "/api/tasks",
            json={"access_key": k, "old_email": "a@qq.com", "password": "p", "totp_secret": "", "new_email": "b@163.com"},
        )
        tid = r.json()["task"]["task_id"]
        v = _wait_until(
            lambda: d if (d := client.get(f"/api/tasks/{tid}").json())["task"]["status"] == STATUS_FAILED else None
        )
        assert v is not None
        assert "频繁" in v["task"]["message"] and "已被使用" not in v["task"]["message"]
        # 瞬态频控绝不消耗客户 5 次尝试次数
        assert store.get_key(k).attempt_count == 0

    # 验证控制台日志输出流为 sys.stdout（PyCharm 正常白字而非红字 stderr）
    root_log = logging.getLogger("chatgpt_rebind")
    for h in list(root_log.handlers):
        root_log.removeHandler(h)
        h.close()
    configure_logging()
    stream_handlers = [h for h in root_log.handlers if type(h) is logging.StreamHandler]
    assert len(stream_handlers) == 1
    assert stream_handlers[0].stream is sys.stdout
    assert stream_handlers[0].formatter._fmt == "%(asctime)s %(message)s"


def test_precheck_failure_closed_loop_and_fake_key_isolation(tmp_path: Path):
    """未接入登录即受阻闭环：假卡密零引流零落库；真卡密记录到未成功、不扣次、展示售后 QQ 且支持留 QQ。"""
    secret_qq = "2290583208"
    cfg = _make_config(tmp_path, support_qq=secret_qq)
    store = RebindStore(cfg.db_path)
    k_precheck, k_done = store.create_keys(2, prefix="RB", max_attempts=3)

    # 先把 k_done 标为已完成，确认重试已核销卡密不会覆盖其已成功状态
    store.acquire_key(k_done, "t_done", old_email="done@qq.com", password="p1", new_email="done_new@163.com")
    store.settle_key(k_done, "t_done", success=True, new_email="done_new@163.com")

    app = create_app(cfg, store=store)
    with TestClient(app) as client:
        # 1) 伪造卡密提交 6 位 2FA 或调留 QQ 接口：必须 404 且绝不露出售后 QQ
        r_fake = client.post(
            "/api/tasks",
            json={
                "access_key": "RB-FAKE-XXXX-YYYY",
                "old_email": "fake@qq.com",
                "password": "pwd",
                "totp_secret": "123456",
                "new_email": "new@163.com",
            },
        )
        assert r_fake.status_code == 404
        assert secret_qq not in r_fake.text
        assert "support_qq" not in r_fake.json()

        r_fake_qq = client.post(
            "/api/keys/contact-qq",
            json={"access_key": "RB-FAKE-XXXX-YYYY", "contact_qq": "12345678"},
        )
        assert r_fake_qq.status_code == 404
        assert secret_qq not in r_fake_qq.text

        # 2) 真实卡密在接入前受阻（填了 6 位临时动态码）：返回售后 QQ、留档为 precheck、不消耗卡密也不计尝试次数
        r_pre = client.post(
            "/api/tasks",
            json={
                "access_key": k_precheck,
                "old_email": "stuck@qq.com",
                "password": "PwdStuck123",
                "totp_secret": "123456",
                "new_email": "stuck_new@163.com",
            },
        )
        assert r_pre.status_code == 400
        body_pre = r_pre.json()
        assert body_pre["support_qq"] == secret_qq
        assert body_pre["allow_contact_qq"] is True
        rec = store.get_key(k_precheck)
        assert rec is not None
        assert rec.status == KEY_STATUS_UNUSED
        assert rec.attempt_count == 0
        assert rec.last_stage == "precheck"
        assert rec.last_error_code == ERR_INVALID_INPUT
        assert rec.old_email == "stuck@qq.com"
        assert rec.password == "PwdStuck123"
        assert rec.totp_secret == "123456"
        assert rec.new_email == "stuck_new@163.com"

        # 3) 受阻后直接凭卡密登记客户联系 QQ
        assert client.post(
            "/api/keys/contact-qq",
            json={"access_key": k_precheck, "contact_qq": "123"},
        ).status_code == 400
        r_qq = client.post(
            "/api/keys/contact-qq",
            json={"access_key": k_precheck, "contact_qq": "77889900"},
        )
        assert r_qq.status_code == 200
        assert store.get_key(k_precheck).contact_qq == "77889900"

        # 4) 已成功卡密再次提交：返 409 且附带售后 QQ，但绝不把已成功覆盖成未成功
        r_done = client.post(
            "/api/tasks",
            json={
                "access_key": k_done,
                "old_email": "other@qq.com",
                "password": "x",
                "totp_secret": "123456",
                "new_email": "other2@163.com",
            },
        )
        assert r_done.status_code == 409
        assert r_done.json()["support_qq"] == secret_qq
        rec_done = store.get_key(k_done)
        assert rec_done is not None and rec_done.status == KEY_STATUS_COMPLETED
        assert rec_done.completed_new_email == "done_new@163.com"


def test_local_admin_dashboard_isolation_and_classification(tmp_path: Path):
    """本机管理台：严拒任何代理转发头；默认按接入时间倒序展示未成功（含未接入受阻与运行中），自动过滤空白库存。"""
    import threading
    from tools.chatgpt_rebind.web_server import create_admin_app

    cfg = _make_config(tmp_path)
    store = RebindStore(cfg.db_path)
    # 生成 5 张库存卡密，仅使用其中 4 张，剩余 1 张空白库存不应出现在列表里
    k_stock, k_done, k_fail, k_precheck, k_live = store.create_keys(5, prefix="RB", max_attempts=5)

    # 1) 已成功
    store.acquire_key(k_done, "t_done", old_email="ok@qq.com", password="p_ok", totp_secret=VALID_BASE32_SECRET, new_email="ok_new@163.com")
    store.settle_key(k_done, "t_done", success=True, new_email="ok_new@163.com")

    # 2) 中途失败（带合法截图）
    shot_dir = Path(cfg.screenshot_dir)
    shot_dir.mkdir(parents=True, exist_ok=True)
    shot_path = shot_dir / "fail_demo.png"
    shot_path.write_bytes(b"\x89PNG\r\n\x1a\nfake_png_bytes")
    store.acquire_key(k_fail, "t_fail", old_email="fail@qq.com", password="p_fail", totp_secret=VALID_BASE32_SECRET, new_email="fail_new@163.com", contact_qq="55667788")
    store.settle_key(
        k_fail,
        "t_fail",
        success=False,
        count_attempt=True,
        stage="login",
        error_code=ERR_WRONG_PASSWORD,
        error_message="原账号密码错误",
        screenshot_path=str(shot_path),
    )

    # 3) 未接入登录即受阻（填了 6 位 2FA）
    store.record_precheck_failure(
        k_precheck,
        old_email="pre@qq.com",
        password="p_pre",
        totp_secret="123456",
        new_email="pre_new@163.com",
        contact_qq="99001122",
        error_code=ERR_INVALID_INPUT,
        error_message="不能填写 6 位临时动态码",
    )

    # 人为拉开 updated_at，验证按接入时间严格倒序
    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute("UPDATE redeem_keys SET updated_at = 1700000100 WHERE code = ?", (k_fail,))
        conn.execute("UPDATE redeem_keys SET updated_at = 1700000200 WHERE code = ?", (k_precheck,))
        conn.commit()

    # 4) 实时等待补 2FA 中的任务
    hold = threading.Event()

    def live_exec(_payload: RebindPayload, **kw) -> RebindResult:
        kw["wait_totp"]("请补充 2FA", time.time() + 15.0)
        hold.wait(timeout=2.0)
        return RebindResult(success=False, stage="cancelled", message="cancelled", error_code=ERR_CANCELLED)

    pub_app = create_app(cfg, store=store, executor_fn=live_exec)
    admin_app = create_admin_app(cfg, store=store, service=pub_app.state.service, allow_testclient=True)

    with TestClient(pub_app) as pub_client, TestClient(admin_app) as admin_client:
        r_live = pub_client.post(
            "/api/tasks",
            json={"access_key": k_live, "old_email": "live@qq.com", "password": "p_live", "totp_secret": "", "new_email": "live_new@163.com"},
        )
        assert r_live.status_code == 200
        live_tid = r_live.json()["task"]["task_id"]
        assert _wait_until(lambda: pub_client.get(f"/api/tasks/{live_tid}").json()["task"]["status"] == STATUS_WAITING_2FA)

        # 安全隔离：带任意反代转发头一律 403 拦截
        for hdr in ("x-forwarded-for", "x-real-ip", "cf-connecting-ip", "forwarded"):
            blocked = admin_client.get("/api/admin/records", headers={hdr: "1.2.3.4"})
            assert blocked.status_code == 403

        # 首页可正常访问
        page_resp = admin_client.get("/")
        assert page_resp.status_code == 200
        assert "ChatGPT 邮箱换绑" in page_resp.text

        # 默认 category=unsuccessful：包含 live(最新) -> precheck -> fail，绝不含 k_stock 和 k_done
        unsucc = admin_client.get("/api/admin/records").json()
        assert unsucc["ok"] is True
        assert unsucc["counts"]["unused_stock"] == 1
        assert unsucc["counts"]["completed"] == 1
        assert unsucc["counts"]["unsuccessful"] == 3
        assert unsucc["counts"]["active"] == 1
        codes = [r["code"] for r in unsucc["records"]]
        assert codes == [k_live, k_precheck, k_fail]
        assert k_stock not in codes and k_done not in codes

        by_code = {r["code"]: r for r in unsucc["records"]}
        assert by_code[k_live]["display_status"] == "等补 2FA"
        assert by_code[k_live]["is_live"] is True
        assert by_code[k_precheck]["display_status"] == "未接入受阻"
        assert by_code[k_precheck]["contact_qq"] == "99001122"
        assert by_code[k_precheck]["totp_code"] == ""  # 6 位数字不能误算 TOTP
        assert by_code[k_fail]["display_status"] == "失败"
        assert len(by_code[k_fail]["totp_code"]) == 6 and by_code[k_fail]["totp_code"].isdigit()
        assert by_code[k_fail]["has_screenshot"] is True

        # 截图访问正常，且禁止路径穿越
        shot_resp = admin_client.get(f"/api/admin/records/{k_fail}/screenshot")
        assert shot_resp.status_code == 200
        assert shot_resp.content.startswith(b"\x89PNG")
        outside = tmp_path / "secret.txt"
        outside.write_text("nope", encoding="utf-8")
        with sqlite3.connect(cfg.db_path) as conn:
            conn.execute("UPDATE redeem_keys SET last_screenshot_path = ? WHERE code = ?", (str(outside), k_precheck))
            conn.commit()
        assert admin_client.get(f"/api/admin/records/{k_precheck}/screenshot").status_code == 404

        # 已成功分类只返回 k_done
        comp = admin_client.get("/api/admin/records?category=completed").json()
        assert [r["code"] for r in comp["records"]] == [k_done]
        assert comp["records"][0]["display_status"] == "已成功"

        # 保存内部备注不扰乱 updated_at 接入时间顺序
        before_ts = store.get_key(k_fail).updated_at
        r_note = admin_client.post(f"/api/admin/records/{k_fail}/note", json={"note": "已加QQ协助处理"})
        assert r_note.status_code == 200
        assert store.get_key(k_fail).note == "已加QQ协助处理"
        assert store.get_key(k_fail).updated_at == before_ts

        # 作废未核销卡密成功，作废已核销卡密返 409
        assert admin_client.post(f"/api/admin/records/{k_precheck}/void", json={"note": "退款作废"}).status_code == 200
        assert store.get_key(k_precheck).status == "voided"
        assert admin_client.post(f"/api/admin/records/{k_done}/void", json={"note": "尝试作废"}).status_code == 409

        # 清理实时线程
        hold.set()
        pub_client.post(f"/api/tasks/{live_tid}/cancel")
        _wait_until(lambda: pub_client.get(f"/api/tasks/{live_tid}").json()["task"]["status"] == STATUS_CANCELLED)


def test_evaluate_email_verify_result_strict_fail_closed_contract():
    """终态判定遵循真实 OpenAI 契约：仅认 200 success=true / 官方提示 / signout，严禁仅凭掉线误判成功。"""
    from tools.chatgpt_rebind.browser_flow import evaluate_email_verify_result

    # 真实观测到的 OpenAI 终态响应
    assert evaluate_email_verify_result(200, '{"success":true}') is True
    # 若 200 但显式返回 success=false，必须 Fail-Closed 拦截
    assert evaluate_email_verify_result(200, '{"success":false}') is False
    # 4xx/5xx 一律失败，即使伴随跳出登录或残留文本也绝不误判成功
    assert evaluate_email_verify_result(400, '{"detail":"invalid"}', signout_seen=True, body_text="电子邮箱已验证") is False
    assert evaluate_email_verify_result(401, "", signout_seen=True) is False
    # 未抓到 verify 响应时：单靠未登录空页不能判成功；有官方成功提示或 signout 200 才判成功
    assert evaluate_email_verify_result(0, "", signout_seen=False, body_text="登录或注册 ChatGPT") is False
    assert evaluate_email_verify_result(0, "", signout_seen=False, body_text="电子邮箱已验证") is True
    assert evaluate_email_verify_result(0, "", signout_seen=True, body_text="") is True


def test_evidence_gallery_and_quick_key_revoke_end_to_end(tmp_path: Path):
    """防扯皮证据链（按卡密独立留存、单卡上限 8 张、本机可看）与任意未用库存卡密快捷查询/注销。"""
    from tools.chatgpt_rebind.store import MAX_EVIDENCE_PER_KEY
    from tools.chatgpt_rebind.web_server import create_admin_app

    cfg = _make_config(tmp_path)
    store = RebindStore(cfg.db_path)
    k_stock, k_rebind = store.create_keys(2, prefix="RB", max_attempts=5)

    fake_png_a = b"\x89PNG\r\n\x1a\nEVIDENCE_IMAGE_A"
    fake_png_b = b"\x89PNG\r\n\x1a\nEVIDENCE_IMAGE_B"

    def exec_with_evidence(payload: RebindPayload, **kw) -> RebindResult:
        on_ev = kw.get("on_evidence")
        assert on_ev is not None
        on_ev("account_settings", "已进原账号设置页", fake_png_a)
        on_ev("rebind_verified", "换绑已确认生效", fake_png_b)
        return RebindResult(success=True, stage="completed", message="ok")

    pub_app = create_app(cfg, store=store, executor_fn=exec_with_evidence)
    admin_app = create_admin_app(cfg, store=store, service=pub_app.state.service, allow_testclient=True)

    with TestClient(pub_app) as pub_client, TestClient(admin_app) as admin_client:
        # 1) 跑完一次换绑，验证 2 张关键节点留证自动挂在对应卡密行上并可通过本机管理台读取
        r_go = pub_client.post(
            "/api/tasks",
            json={"access_key": k_rebind, "old_email": "ev@qq.com", "password": "pwd", "totp_secret": "", "new_email": "ev_new@163.com"},
        )
        assert r_go.status_code == 200
        tid = r_go.json()["task"]["task_id"]
        assert _wait_until(lambda: pub_client.get(f"/api/tasks/{tid}").json()["task"]["status"] == STATUS_COMPLETED)

        comp = admin_client.get("/api/admin/records?category=completed").json()
        assert len(comp["records"]) == 1
        rec_view = comp["records"][0]
        assert rec_view["evidence_count"] == 2
        assert [it["label"] for it in rec_view["evidence_gallery"]] == ["已进原账号设置页", "换绑已确认生效"]

        item0_id = rec_view["evidence_gallery"][0]["id"]
        img_resp = admin_client.get(f"/api/admin/records/{k_rebind}/evidence/{item0_id}")
        assert img_resp.status_code == 200
        assert img_resp.content == fake_png_a
        assert img_resp.headers["content-type"] == "image/png"
        assert admin_client.get(f"/api/admin/records/{k_rebind}/evidence/nonexistent").status_code == 404

        # 2) 单卡留证有界上限（超过 8 张自动淘汰最旧文件并清盘）
        for idx in range(MAX_EVIDENCE_PER_KEY + 2):
            store.append_evidence(k_rebind, stage=f"s{idx}", label=f"节点{idx}", image_bytes=fake_png_b)
        gallery_after = store.list_evidence(store.get_key(k_rebind))
        assert len(gallery_after) == MAX_EVIDENCE_PER_KEY
        assert len(list(store.evidence_dir.glob("ev_*.png"))) == MAX_EVIDENCE_PER_KEY

        # 3) 从未提交过的空白库存卡密：支持顶部按卡密查询并直接注销作废（防退款后继续使用）
        insp = admin_client.get(f"/api/admin/keys/inspect?access_key={k_stock}")
        assert insp.status_code == 200
        assert insp.json()["key"]["display_status"] == "未使用库存"

        v_resp = admin_client.post(
            "/api/admin/keys/void",
            json={"access_key": k_stock, "reason": "售后退款作废", "note": "订单号 202612310099 已全额退"},
        )
        assert v_resp.status_code == 200
        v_key = v_resp.json()["key"]
        assert v_key["status"] == "voided"
        assert v_key["display_status"] == "已作废"
        assert v_key["last_error"] == "售后退款作废"
        assert "202612310099" in v_key["note"]

        # 作废后立即进入“未成功”列表、库存清零，且前台尝试使用该卡密被 410 拦截
        unsucc = admin_client.get("/api/admin/records?category=unsuccessful").json()
        assert unsucc["counts"]["unused_stock"] == 0
        assert [r["code"] for r in unsucc["records"]] == [k_stock]
        pub_try = pub_client.post(
            "/api/tasks",
            json={"access_key": k_stock, "old_email": "x@qq.com", "password": "p", "totp_secret": "", "new_email": "y@163.com"},
        )
        assert pub_try.status_code == 410

        # 已成功核销卡密禁止注销
        assert admin_client.post("/api/admin/keys/void", json={"access_key": k_rebind}).status_code == 409


def test_verify_fallback_via_new_email_login_all_three_outcomes(monkeypatch):
    """兜底核验三态单测：确认已生效（含同账号 ID 校验）/ 明确未生效 / 仍待核实。"""
    from tools.chatgpt_rebind import browser_flow as bf

    class _FakeCtx:
        def __init__(self):
            self.cleared = 0

        def clear_cookies(self):
            self.cleared += 1

    class _FakePage:
        def is_closed(self):
            return False

        def goto(self, _url, **_kw):
            pass

        def screenshot(self, **_kw):
            return b"\x89PNG\r\n\x1a\nFALLBACK_SHOT"

    monkeypatch.setattr(bf, "_human_pause", lambda *a, **k: None)
    payload = RebindPayload("RB-FB", "old@qq.com", "pwd", VALID_BASE32_SECRET, "new@163.com")

    # 1) 新邮箱登录成功且同账号 ID 匹配 -> confirmed + 留证
    ev_captured: list[tuple[str, str]] = []
    monkeypatch.setattr(bf, "_ensure_logged_in", lambda *a, **k: None)
    monkeypatch.setattr(bf, "_fetch_session_info", lambda _ctx: (200, "new@163.com", "acc-123"))
    res1 = bf._verify_rebind_via_new_email_login(
        _FakeCtx(), _FakePage(), payload,
        expected_account_id="acc-123",
        totp_state={"secret": VALID_BASE32_SECRET},
        totp_timeout_sec=30.0, cloudflare_timeout_sec=30.0,
        on_progress=lambda *_: None,
        on_evidence=lambda st, lb, _b: ev_captured.append((st, lb)),
        wait_totp=None, is_cancelled=lambda: False,
        screenshot_dir="", max_screenshots=0, started_at=time.monotonic(),
        run_stats={"cloudflare_hit": False},
    )
    assert res1 == "confirmed"
    assert ev_captured == [("rebind_fallback_confirmed", "兜底核验已生效")]

    # 2) 新邮箱虽登录成功但账号 ID 不匹配 -> 保守判 uncertain，严防张冠李戴
    monkeypatch.setattr(bf, "_fetch_session_info", lambda _ctx: (200, "new@163.com", "acc-OTHER"))
    res2 = bf._verify_rebind_via_new_email_login(
        _FakeCtx(), _FakePage(), payload,
        expected_account_id="acc-123",
        totp_state={"secret": VALID_BASE32_SECRET},
        totp_timeout_sec=30.0, cloudflare_timeout_sec=30.0,
        on_progress=lambda *_: None, on_evidence=None,
        wait_totp=None, is_cancelled=lambda: False,
        screenshot_dir="", max_screenshots=0, started_at=time.monotonic(),
        run_stats={"cloudflare_hit": False},
    )
    assert res2 == "uncertain"

    # 3) 新邮箱提示未注册 -> 100% 确定尚未换绑 (not_changed)
    monkeypatch.setattr(
        bf, "_ensure_logged_in",
        lambda *a, **k: RebindResult(success=False, stage="verify_fallback", message="not found", error_code=ERR_ACCOUNT_NOT_FOUND),
    )
    res3 = bf._verify_rebind_via_new_email_login(
        _FakeCtx(), _FakePage(), payload,
        expected_account_id="acc-123",
        totp_state={"secret": VALID_BASE32_SECRET},
        totp_timeout_sec=30.0, cloudflare_timeout_sec=30.0,
        on_progress=lambda *_: None, on_evidence=None,
        wait_totp=None, is_cancelled=lambda: False,
        screenshot_dir="", max_screenshots=0, started_at=time.monotonic(),
        run_stats={"cloudflare_hit": False},
    )
    assert res3 == "not_changed"

    # 4) 兜底核验自身遇到 CF 风控超时 -> 保守判 uncertain
    monkeypatch.setattr(
        bf, "_ensure_logged_in",
        lambda *a, **k: RebindResult(success=False, stage="verify_fallback", message="cf", error_code=ERR_CLOUDFLARE_BLOCKED),
    )
    res4 = bf._verify_rebind_via_new_email_login(
        _FakeCtx(), _FakePage(), payload,
        expected_account_id="acc-123",
        totp_state={"secret": VALID_BASE32_SECRET},
        totp_timeout_sec=30.0, cloudflare_timeout_sec=30.0,
        on_progress=lambda *_: None, on_evidence=None,
        wait_totp=None, is_cancelled=lambda: False,
        screenshot_dir="", max_screenshots=0, started_at=time.monotonic(),
        run_stats={"cloudflare_hit": False},
    )
    assert res4 == "uncertain"


def test_cross_retry_uncertain_signal_and_admin_pending_verify_badge(tmp_path: Path):
    """提交 6 位码后若遇断网/待核实：不扣次、前台提醒用新邮箱试登或加售后、后台标「待核实」、重跑自动带自愈标记。"""
    from tools.chatgpt_rebind.models import ERR_VERIFY_UNCERTAIN
    from tools.chatgpt_rebind.web_server import create_admin_app

    cfg = _make_config(tmp_path, support_qq="2290583208")
    store = RebindStore(cfg.db_path)
    key = store.create_keys(1, prefix="RB", max_attempts=3)[0]
    seen_prior_flags: list[bool] = []

    def fake_exec(payload: RebindPayload, **kw) -> RebindResult:
        prior = bool(kw.get("prior_verify_uncertain", False))
        seen_prior_flags.append(prior)
        if not prior:
            code = kw["wait_email_code"](payload.new_email, time.time() + 15.0)
            assert code == "123456"
            return RebindResult(
                success=False,
                stage="verifying_email_code",
                message="网络波动待核实",
                error_code=ERR_VERIFY_UNCERTAIN,
            )
        # 重试时收到 prior_verify_uncertain=True -> 自愈确认成功
        return RebindResult(success=True, stage="completed", message="重查确认已换绑")

    pub_app = create_app(cfg, store=store, executor_fn=fake_exec)
    admin_app = create_admin_app(cfg, store=store, service=pub_app.state.service, allow_testclient=True)

    with TestClient(pub_app) as pub_client, TestClient(admin_app) as admin_client:
        # 第 1 轮：提交并回填 6 位码，随后模拟网络波动进入 VERIFY_UNCERTAIN
        r1 = pub_client.post(
            "/api/tasks",
            json={"access_key": key, "old_email": "u@qq.com", "password": "pwd", "totp_secret": "", "new_email": "u@163.com"},
        )
        tid1 = r1.json()["task"]["task_id"]
        assert _wait_until(lambda: pub_client.get(f"/api/tasks/{tid1}").json()["task"]["status"] == STATUS_WAITING_EMAIL_CODE)
        assert pub_client.post(f"/api/tasks/{tid1}/email-code", json={"code": "123456"}).status_code == 200
        v1 = _wait_until(
            lambda: d if (d := pub_client.get(f"/api/tasks/{tid1}").json())["task"]["status"] == STATUS_FAILED else None
        )
        assert v1 is not None
        assert v1["support_qq"] == "2290583208"
        assert "可能已换绑成功" in v1["task"]["message"]
        assert store.get_key(key).attempt_count == 0  # 网络波动不扣客户重试次数

        # 本机后台清晰显示「待核实」
        adm_list = admin_client.get("/api/admin/records?category=unsuccessful").json()["records"]
        assert len(adm_list) == 1 and adm_list[0]["display_status"] == "待核实"

        # 第 2 轮：客户同账号同新邮箱重试 -> 自动携带 prior_verify_uncertain=True 并自愈交付
        r2 = pub_client.post(
            "/api/tasks",
            json={"access_key": key, "old_email": "u@qq.com", "password": "pwd", "totp_secret": "", "new_email": "u@163.com"},
        )
        tid2 = r2.json()["task"]["task_id"]
        v2 = _wait_until(
            lambda: d if (d := pub_client.get(f"/api/tasks/{tid2}").json())["task"]["status"] == STATUS_COMPLETED else None
        )
        assert v2 is not None and v2["task"]["key_consumed"] is True
        assert seen_prior_flags == [False, True]







