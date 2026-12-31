# -*- coding: utf-8 -*-
"""纯数据契约、状态常量与错误码定义（零外部依赖）。

单一职责：定义模块间通信的最小数据结构与语义边界。
不依赖数据库、浏览器或 Web 框架。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

# 任务运行态（前端轮询与服务编排共享的单一真源）
STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_WAITING_2FA = "waiting_2fa"
STATUS_VERIFYING_2FA = "verifying_2fa"
STATUS_WAITING_EMAIL_CODE = "waiting_email_code"
STATUS_VERIFYING_EMAIL_CODE = "verifying_email_code"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"

TERMINAL_STATUSES = frozenset({STATUS_COMPLETED, STATUS_FAILED, STATUS_CANCELLED})

# 卡密持久化状态
KEY_STATUS_UNUSED = "unused"
KEY_STATUS_ACTIVE = "active"
KEY_STATUS_COMPLETED = "completed"
KEY_STATUS_VOIDED = "voided"

# 失败错误码（Fail-Closed：除明确成功外，以下错误均不消耗卡密）
ERR_INVALID_INPUT = "INVALID_INPUT"
ERR_INVALID_KEY = "INVALID_KEY"
ERR_KEY_COMPLETED = "KEY_COMPLETED"
ERR_KEY_VOIDED = "KEY_VOIDED"
ERR_KEY_BUSY = "KEY_BUSY"
ERR_KEY_MAX_ATTEMPTS = "KEY_MAX_ATTEMPTS"
ERR_QUEUE_FULL = "QUEUE_FULL"
ERR_ACCOUNT_BUSY = "ACCOUNT_BUSY"
ERR_RATE_LIMITED = "RATE_LIMITED"
# 人机验证页超过单段观察上限仍未放行的错误码（不消耗卡密、不扣尝试次数）
ERR_CLOUDFLARE_BLOCKED = "CLOUDFLARE_BLOCKED"
ERR_OLD_EMAIL_LOCKED = "OLD_EMAIL_LOCKED"
ERR_WRONG_PASSWORD = "WRONG_PASSWORD"
ERR_WRONG_2FA = "WRONG_2FA"
ERR_ACCOUNT_NOT_FOUND = "ACCOUNT_NOT_FOUND"
ERR_ACCOUNT_UNAVAILABLE = "ACCOUNT_UNAVAILABLE"
ERR_EMAIL_EDIT_UNAVAILABLE = "EMAIL_EDIT_UNAVAILABLE"
ERR_NEW_EMAIL_REJECTED = "NEW_EMAIL_REJECTED"
ERR_UPSTREAM_RATE_LIMITED = "UPSTREAM_RATE_LIMITED"
ERR_EMAIL_CODE_TIMEOUT = "EMAIL_CODE_TIMEOUT"
ERR_EMAIL_CODE_FAILED = "EMAIL_CODE_FAILED"
ERR_VERIFY_UNCERTAIN = "VERIFY_UNCERTAIN"
ERR_TASK_TIMEOUT = "TASK_TIMEOUT"
ERR_CANCELLED = "CANCELLED"
ERR_BROWSER_ERROR = "BROWSER_ERROR"

# 基础设施/风控/频控/超时类错误（非客户账号或输入错误）：释放卡密且不扣减客户重试次数
INFRA_ERROR_CODES = frozenset(
    {
        ERR_CLOUDFLARE_BLOCKED,
        ERR_UPSTREAM_RATE_LIMITED,
        ERR_VERIFY_UNCERTAIN,
        ERR_BROWSER_ERROR,
        ERR_TASK_TIMEOUT,
        "INTERNAL_ERROR",
    }
)


class RebindServiceError(Exception):
    """对外可展示的确定性业务错误（不吞错、带明确错误码与 HTTP 状态）。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int = 400,
        key_verified: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = int(http_status)
        # Fail-Closed：仅当确认为真实有效卡密时才允许错误响应附带售后 QQ
        self.key_verified = bool(key_verified)


@dataclass(frozen=True)
class RebindPayload:
    """前端表单规范化后的执行载荷（完整信息仅留存本机后台库供兜底接管，严禁对外接口回传）。"""

    access_key: str
    old_email: str
    password: str
    totp_secret: str
    new_email: str
    contact_qq: str = ""


@dataclass(frozen=True)
class RebindResult:
    """单次自动换绑执行器返回的终态结果（零敏感明文）。"""

    success: bool
    stage: str
    message: str
    error_code: str = ""
    # 本次运行过程中是否遇到过 Cloudflare 人机验证（成功放行或超时均如实记录，用于统计风控发生率）
    cloudflare_hit: bool = False
    reauth_triggered: bool = False
    old_email_locked: bool = False
    profile_dir: str = ""
    screenshot_path: str = ""
    duration_sec: float = 0.0
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class TaskView:
    """对外暴露的脱敏任务状态快照（严禁包含密码或 2FA 密钥）。"""

    task_id: str
    status: str
    stage: str
    message: str
    old_email_masked: str
    new_email: str
    error_code: str = ""
    totp_error: str = ""
    totp_expires_at: float = 0.0
    code_error: str = ""
    key_consumed: bool = False
    code_expires_at: float = 0.0
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "status": self.status,
            "stage": self.stage,
            "message": self.message,
            "old_email_masked": self.old_email_masked,
            "new_email": self.new_email,
            "error_code": self.error_code,
            "totp_error": self.totp_error,
            "totp_expires_at": self.totp_expires_at,
            "code_error": self.code_error,
            "key_consumed": self.key_consumed,
            "code_expires_at": self.code_expires_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


ProgressCallback = Callable[[str, str], None]
EvidenceCallback = Callable[[str, str, bytes], None]
WaitTotpCallback = Callable[[str, float], Optional[str]]
WaitEmailCodeCallback = Callable[[str, float], Optional[str]]
CodeFeedbackCallback = Callable[[str], None]
CancelCheckCallback = Callable[[], bool]


def mask_email(email: str) -> str:
    """脱敏邮箱用于日志与前台展示（仅保留前 2 位与域名）。"""
    cleaned = str(email or "").strip()
    if "@" not in cleaned:
        return "***"
    local, domain = cleaned.split("@", 1)
    if len(local) <= 2:
        prefix = local[:1] + "*"
    else:
        prefix = local[:2] + "***"
    return f"{prefix}@{domain}"


def extract_email_domain(email: str) -> str:
    """提取邮箱域名后缀用于脱敏统计（不含用户名）。"""
    cleaned = str(email or "").strip().lower()
    if "@" not in cleaned:
        return ""
    return cleaned.split("@", 1)[1].strip()
