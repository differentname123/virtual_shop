# -*- coding: utf-8 -*-
"""qr.aipax.xyz（帕克商店 AIPAX / BIGBONG）短链接过验独立模块 (`tools/google_qr_sms/aipax_qr_verify.py`)。

极简职责（零浏览器依赖、零命令行参数）：
- 直接修改下方变量区的 `CARD_CODE` 与 `SHORT_URL` 后点击运行即可；
- `SHORT_URL` 直接填 `"g.co/verify/UjaAEySm"`（也兼容仅填末尾 `"UjaAEySm"` 或完整 `"https://g.co/verify/UjaAEySm"`），
  内部自动规范拼接为 `https://g.co/verify/<token>` 提交给 `qr.aipax.xyz`；
- 控制台 + `logs/aipax_qr_verify.log`（可读流水，5MB 轮转）+ `logs/aipax_qr_verify_runs.jsonl`（全字段账本）三处同步留痕，
  自动脱敏完整卡密与任务 `job_token`。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import sys
import threading
import time
from typing import Any, Callable, Mapping, Optional, Sequence
import urllib.error
import urllib.parse
import urllib.request

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core.logging_utils import is_file_logging_disabled
from core.paths import DEFAULT_LOG_DIR

# ==================== 直接改下面变量后运行即可 ====================
# 默认自动读取 `logs/aipax_qr_cards.txt`（每行一张 QR- 卡密，从上往下扫描可用卡，用完自动作废移除）；
# 仅在单次临时手动测试单卡时，可在此填写单张卡密覆盖。
CARD_CODE = ""

# 直接填 "g.co/verify/UjaAEySm"（也兼容只填末尾 "UjaAEySm" 或完整 "https://g.co/verify/UjaAEySm"）；
# 留空 "" 运行 = 只做 0 耗卡体检（查站点、香港 IP 与卡密列表余额）。
SHORT_URL = ""

# 可选测试备注（如测试邮箱或订单号，会写入日志方便追溯对账）
RUN_NOTE = ""

PROXY: Optional[str] = "http://127.0.0.1:7891"  # 香港代理；None=跟随系统代理，""=直连
REQUIRE_HK_IP = True                             # True=提交前强制确认出口为香港 HK，非香港直接拦截
POLL_INTERVAL_SEC = 2.5                          # 轮询间隔（秒）
JOB_TIMEOUT_SEC = 180.0                          # 最长等待秒数（超时自动取消释放冻结）
CANCEL_ON_TIMEOUT = True
DRY_RUN = False                                  # True=只跑前置校验，不提交 /api/scan
# ================================================================

BASE_URL = "https://qr.aipax.xyz"
DEFAULT_AIPAX_JSONL_PATH = DEFAULT_LOG_DIR / "aipax_qr_verify_runs.jsonl"
DEFAULT_AIPAX_TEXT_LOG_PATH = DEFAULT_LOG_DIR / "aipax_qr_verify.log"
DEFAULT_AIPAX_CARDS_PATH = DEFAULT_LOG_DIR / "aipax_qr_cards.txt"
DEFAULT_AIPAX_CARDS_RETIRED_LOG = DEFAULT_LOG_DIR / "aipax_qr_cards_retired.jsonl"
DEFAULT_CONFIG_LOCAL_PATH = Path(__file__).resolve().with_name("config.local.json")

_TZ_CN = timezone(timedelta(hours=8))
_TEXT_LOG_LOCK = threading.Lock()
_CARD_POOL_LOCK = threading.Lock()
_TEXT_LOG_MAX_BYTES = 5 * 1024 * 1024
_TEXT_LOG_BACKUP_COUNT = 3
_MAX_CONSECUTIVE_POLL_ERRORS = 8

_QR_SUCCESS_STATES = frozenset({"VERIFIED", "COMPLETED", "SUCCESS", "SUCCEEDED", "DONE"})
_QR_CANCELLED_STATES = frozenset({"CANCELLED", "CANCELED"})
_QR_FAILED_STATES = frozenset(
    {"FAILED", "FAILED_PRE_SEND", "SEND_FAILED", "SEND_UNCONFIRMED", "VERIFY_FAILED", "ERROR", "EXPIRED", "TIMEOUT", "REJECTED"}
)
_QR_INACTIVE_CARD_STATUSES = frozenset({"exhausted", "used", "paused", "revoked", "disabled", "expired"})
# 仅确定性用完/作废的状态才从本地列表永久移除；paused 与 held>0 属于暂态，只跳过不作废
_QR_RETIRE_CARD_STATUSES = frozenset({"exhausted", "used", "revoked", "disabled", "expired"})
_SENSITIVE_TOKEN_KEYS = frozenset({"token", "job_token", "jobToken", "access_token", "accessToken"})
_SENSITIVE_CARD_KEYS = frozenset({"code", "redeem_code"})

# 全局阻断错误码（命中后上层应立即停手/中止本轮扫描，不可盲目重试其余订单）
AIPAX_GLOBAL_BLOCKER_CODES = frozenset(
    {
        "card_unusable",
        "maintenance_mode",
        "backend_unconfigured",
        "non_hk_ip",
        "missing_card_code",
        "unsupported_card_prefix",
        "code_info_http_401",
        "code_info_http_403",
        "code_info_http_404",
    }
)
# 未扣次时允许上层换新鲜二维码重试的瞬态/通道错误码
AIPAX_RETRYABLE_ERROR_CODES = frozenset(
    {
        "verify_failed",
        "send_failed",
        "send_unconfirmed",
        "failed",
        "failed_pre_send",
        "expired",
        "timeout",
        "rejected",
        "error",
        "poll_timeout",
        "poll_aborted",
        "network_error",
        "scan_http_400",
        "scan_http_429",
        "scan_http_500",
        "scan_http_502",
        "scan_http_503",
        "scan_http_504",
    }
)

_VERIFY_SHORT_LINK_RE = re.compile(r"(?:https?://)?g\.co/verify/([A-Za-z0-9_-]{4,64})", re.IGNORECASE)
_VERIFY_PATH_ONLY_RE = re.compile(r"^/?verify/([A-Za-z0-9_-]{4,64})$", re.IGNORECASE)
_BARE_SHORT_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
_CARD_LIKE_PREFIX_RE = re.compile(r"^(?:QR|G2FA|GM|HS)-", re.IGNORECASE)
_MULTI_DASH_KEY_RE = re.compile(r"^[A-Za-z0-9]{2,8}(?:-[A-Za-z0-9]{3,}){2,}$")


def _now_cn() -> datetime:
    return datetime.now(tz=_TZ_CN)


def _now_iso_cn() -> str:
    return _now_cn().isoformat(timespec="seconds")


def _new_run_id() -> str:
    return f"{_now_cn().strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(3)}"


def _first_defined(*values: Any) -> Any:
    return next((v for v in values if v is not None), None)


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def mask_card_code(card_code: str) -> str:
    """脱敏卡密为 `QR-R23M-****-HE8D`，严禁在日志落盘明文卡密。"""
    s = str(card_code or "").strip().upper()
    if not s:
        return "-"
    parts = s.split("-")
    if len(parts) >= 4:
        return f"{parts[0]}-{parts[1]}-****-{parts[-1]}"
    return (s[:3] + "****") if len(s) <= 8 else f"{s[:4]}****{s[-4:]}"


def _sanitize_raw_payload(obj: Any) -> Any:
    if isinstance(obj, Mapping):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            ks = str(k)
            if ks in _SENSITIVE_TOKEN_KEYS and isinstance(v, str) and v.strip():
                out[ks] = "***"
            elif ks in _SENSITIVE_CARD_KEYS and isinstance(v, str) and v.strip():
                # 仅在值确实像卡密（QR-/G2FA-/多段密钥）时脱敏，避免把服务端错误码（如 LINK_INVALID）误脱敏
                if _CARD_LIKE_PREFIX_RE.match(v.strip()) or _MULTI_DASH_KEY_RE.match(v.strip()):
                    out[ks] = mask_card_code(v)
                else:
                    out[ks] = v
            else:
                out[ks] = _sanitize_raw_payload(v)
        return out
    if isinstance(obj, list):
        return [_sanitize_raw_payload(x) for x in obj]
    return obj


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(tmp_path, path)


def parse_aipax_card_codes(raw: Any) -> list[str]:
    """解析卡密列表（支持每行一张文本、逗号/分号分隔或序列），自动去注释、大写归一化并按顺序去重。"""
    items: list[str] = []
    if raw is None:
        return items
    if isinstance(raw, str):
        lines = raw.splitlines()
    elif isinstance(raw, Sequence) and not isinstance(raw, (bytes, bytearray)):
        lines = [str(x or "") for x in raw]
    else:
        lines = [str(raw)]

    seen: set[str] = set()
    for line in lines:
        no_comment = line.split("#", 1)[0].strip()
        if not no_comment:
            continue
        for part in re.split(r"[,;\s]+", no_comment):
            code = part.strip().upper()
            if code and code not in seen:
                seen.add(code)
                items.append(code)
    return items


def resolve_aipax_card_source(
    explicit_card_code: str | Sequence[str] = "",
    *,
    config_path: Optional[Path] = None,
    cards_path: Optional[Path] = None,
) -> tuple[list[str], Optional[Path]]:
    """单一真源解析卡密列表与可写卡密池文件路径。

    优先级：
    1. 显式传参（单卡或列表，不修改磁盘列表文件）；
    2. 环境变量 `AIPAX_CARD_CODES` / `AIPAX_CARD_CODE`；
    3. 显式指定的 `cards_path` 文本文件（每行一张，可热更新与自动作废）；
    4. `config.local.json` 的 `aipax.card_codes` / `aipax.card_code`；
    5. 默认本地卡密列表 `logs/aipax_qr_cards.txt`（文件存在即作为唯一真源，用空绝不回退复活旧卡）；
    6. 文件顶部 `CARD_CODE` 兜底。
    """
    explicit_list = parse_aipax_card_codes(explicit_card_code)
    if explicit_list:
        return explicit_list, None

    env_multi = parse_aipax_card_codes(os.getenv("AIPAX_CARD_CODES", ""))
    if env_multi:
        return env_multi, None
    env_single = parse_aipax_card_codes(os.getenv("AIPAX_CARD_CODE", ""))
    if env_single:
        return env_single, None

    if cards_path is not None:
        cp = Path(cards_path)
        if cp.is_file():
            with _CARD_POOL_LOCK:
                try:
                    return parse_aipax_card_codes(cp.read_text(encoding="utf-8")), cp
                except OSError:
                    return [], cp
        return [], cp

    cfg_file = config_path or DEFAULT_CONFIG_LOCAL_PATH
    if cfg_file.is_file():
        try:
            raw = json.loads(cfg_file.read_text(encoding="utf-8"))
            sec = raw.get("aipax") if isinstance(raw, Mapping) else None
            if isinstance(sec, Mapping):
                cfg_codes = parse_aipax_card_codes(sec.get("card_codes")) or parse_aipax_card_codes(sec.get("card_code"))
                if cfg_codes:
                    return cfg_codes, None
        except (OSError, ValueError):
            pass

    if config_path is None and DEFAULT_AIPAX_CARDS_PATH.is_file():
        with _CARD_POOL_LOCK:
            try:
                return parse_aipax_card_codes(DEFAULT_AIPAX_CARDS_PATH.read_text(encoding="utf-8")), DEFAULT_AIPAX_CARDS_PATH
            except OSError:
                return [], DEFAULT_AIPAX_CARDS_PATH

    return parse_aipax_card_codes(CARD_CODE), None


def load_aipax_card_codes(
    explicit_card_code: str | Sequence[str] = "",
    *,
    config_path: Optional[Path] = None,
    cards_path: Optional[Path] = None,
) -> list[str]:
    """按统一优先级读取有序卡密列表（每次调用热读取本地文件，新增卡密无需重启服务）。"""
    codes, _pool_path = resolve_aipax_card_source(
        explicit_card_code,
        config_path=config_path,
        cards_path=cards_path,
    )
    return codes


def load_aipax_card_code(
    explicit_card_code: str = "",
    *,
    config_path: Optional[Path] = None,
    cards_path: Optional[Path] = None,
) -> str:
    """兼容单卡读取入口：返回有序卡密列表中的第一张卡密（无卡返回空串）。"""
    codes = load_aipax_card_codes(explicit_card_code, config_path=config_path, cards_path=cards_path)
    return codes[0] if codes else ""


def _is_card_permanently_exhausted(info: Optional[AipaxCodeInfo]) -> bool:
    """仅当服务端明确返回已用完/停用/过期，或可用=0且冻结=0（非暂停态）时才判定为永久作废。"""
    if info is None:
        return False
    if info.status in _QR_RETIRE_CARD_STATUSES:
        return True
    if info.total > 0 and info.available == 0 and info.held == 0 and info.status != "paused":
        return True
    return False


def retire_aipax_card_code(
    card_code: str,
    *,
    reason: str = "exhausted",
    code_info: Optional[AipaxCodeInfo] = None,
    cards_path: Optional[Path] = DEFAULT_AIPAX_CARDS_PATH,
    retired_log_path: Optional[Path] = DEFAULT_AIPAX_CARDS_RETIRED_LOG,
) -> bool:
    """将已用完/失效的卡密原子移出本地卡密列表文件，并写入脱敏作废留痕（严禁落盘明文卡密）。"""
    target = str(card_code or "").strip().upper()
    if not target or cards_path is None:
        return False
    cp = Path(cards_path)
    removed = False
    remaining_count = 0
    with _CARD_POOL_LOCK:
        if not cp.is_file():
            return False
        try:
            raw_lines = cp.read_text(encoding="utf-8").splitlines()
        except OSError:
            return False
        kept_lines: list[str] = []
        for line in raw_lines:
            line_codes = parse_aipax_card_codes(line)
            if line_codes and all(c == target for c in line_codes):
                removed = True
                continue
            kept_lines.append(line)
        remaining_count = len(parse_aipax_card_codes("\n".join(kept_lines)))
        if removed:
            content = ("\n".join(kept_lines).rstrip("\n") + "\n") if kept_lines else ""
            try:
                _atomic_write_text(cp, content)
            except OSError:
                return False

    if removed and retired_log_path is not None:
        is_default_log = Path(retired_log_path) == DEFAULT_AIPAX_CARDS_RETIRED_LOG
        if not (is_default_log and is_file_logging_disabled()):
            rec = {
                "ts": _now_iso_cn(),
                "card_preview": mask_card_code(target),
                "reason": str(reason or "exhausted"),
                "status": code_info.status if code_info is not None else "",
                "used": code_info.used if code_info is not None else None,
                "total": code_info.total if code_info is not None else None,
                "remaining_cards_in_pool": remaining_count,
            }
            try:
                rp = Path(retired_log_path)
                rp.parent.mkdir(parents=True, exist_ok=True)
                with rp.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            except OSError:
                pass
    return removed


def is_aipax_global_blocker(error_code: str) -> bool:
    code = str(error_code or "").strip().lower()
    return (code in AIPAX_GLOBAL_BLOCKER_CODES) or code.startswith("hk_ip_check_")


def is_aipax_error_retryable(error_code: str) -> bool:
    code = str(error_code or "").strip().lower()
    if not code or is_aipax_global_blocker(code):
        return False
    return code in AIPAX_RETRYABLE_ERROR_CODES


def extract_verify_short_link(raw_text: str) -> str:
    """将 `g.co/verify/UjaAEySm`、末尾短码 `UjaAEySm` 或完整链接规范拼接为 `https://g.co/verify/<token>`；非法返回空串。"""
    text = str(raw_text or "").strip()
    if not text:
        return ""
    m = _VERIFY_SHORT_LINK_RE.search(text)
    if m:
        return f"https://g.co/verify/{m.group(1)}"
    m2 = _VERIFY_PATH_ONLY_RE.match(text)
    if m2:
        return f"https://g.co/verify/{m2.group(1)}"
    if _BARE_SHORT_TOKEN_RE.match(text):
        if _CARD_LIKE_PREFIX_RE.match(text) or _MULTI_DASH_KEY_RE.match(text) or not any(c.isalnum() for c in text):
            return ""
        return f"https://g.co/verify/{text}"
    return ""


def _append_text_log(path: Optional[Path], line: str) -> None:
    if path is None or is_file_logging_disabled():
        return
    with _TEXT_LOG_LOCK:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.is_file() and path.stat().st_size >= _TEXT_LOG_MAX_BYTES:
                oldest = path.with_name(f"{path.name}.{_TEXT_LOG_BACKUP_COUNT}")
                if oldest.exists():
                    oldest.unlink()
                for idx in range(_TEXT_LOG_BACKUP_COUNT - 1, 0, -1):
                    src, dst = path.with_name(f"{path.name}.{idx}"), path.with_name(f"{path.name}.{idx + 1}")
                    if src.exists():
                        src.replace(dst)
                path.replace(path.with_name(f"{path.name}.1"))
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass


def _append_jsonl_record(path: Optional[Path], record: Mapping[str, Any]) -> None:
    if path is None or is_file_logging_disabled():
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(dict(record), ensure_ascii=False) + "\n")
    except OSError:
        pass


class _RunLogger:
    def __init__(self, run_id: str, *, text_log_path: Optional[Path], echo: bool = True) -> None:
        self.run_id = run_id
        self.text_log_path = text_log_path
        self.echo = bool(echo)

    def _emit(self, level: str, msg: str) -> None:
        ts = _now_cn().strftime("%Y-%m-%d %H:%M:%S")
        for line in str(msg).splitlines() or [""]:
            formatted = f"{ts} [{level}] [AipaxQR:{self.run_id}] {line}"
            if self.echo:
                print(formatted, flush=True)
            _append_text_log(self.text_log_path, formatted)

    def info(self, msg: str) -> None:
        self._emit("INFO", msg)

    def warn(self, msg: str) -> None:
        self._emit("WARN", msg)

    def error(self, msg: str) -> None:
        self._emit("ERROR", msg)


class AipaxQrError(Exception):
    def __init__(self, code: str, message: str, *, http_status: int = 0, detail: Optional[dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.code = str(code or "aipax_error").strip()
        self.message = str(message or self.code).strip()
        self.http_status = int(http_status or 0)
        self.detail = dict(detail or {})


@dataclass(frozen=True)
class AipaxPublicConfig:
    maintenance_mode: bool
    maintenance_message: str
    hk_notice: str
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AipaxServiceStatus:
    online: bool
    queued: int
    accepting: bool
    unified_enabled: bool
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AipaxClientIp:
    ip: str
    country: str
    is_hk: bool
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AipaxCodeInfo:
    code_preview: str
    total: int
    used: int
    held: int
    available: int
    status: str
    status_label: str
    consecutive_fails: int
    expires_at: Optional[Any]
    is_usable: bool
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AipaxJobSnapshot:
    job_id: str
    job_token: str
    state: str
    stage: str
    progress: int
    stage_label: str
    message: str
    billed: bool
    is_success: bool
    is_cancelled: bool
    is_failed: bool
    is_terminal: bool
    http_status: int = 200
    code_info: Optional[AipaxCodeInfo] = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class AipaxVerifyResult:
    run_id: str
    ok: bool
    billed: bool
    card_preview: str
    raw_short_input: str
    verify_link: str
    run_note: str = ""
    proxy: Optional[str] = None
    require_hk_ip: bool = True
    job_id: str = ""
    final_state: str = ""
    final_stage: str = ""
    stage_label: str = ""
    message: str = ""
    error_code: str = ""
    elapsed_sec: float = 0.0
    polls: int = 0
    cancelled_on_timeout: bool = False
    client_ip: Optional[dict[str, Any]] = None
    service_status: Optional[dict[str, Any]] = None
    code_before: Optional[dict[str, Any]] = None
    code_after: Optional[dict[str, Any]] = None
    quota_used_delta: Optional[int] = None
    consecutive_fails_delta: Optional[int] = None
    submit_raw: Optional[dict[str, Any]] = None
    final_job_raw: Optional[dict[str, Any]] = None
    timeline: list[dict[str, Any]] = field(default_factory=list)
    started_at: str = ""
    finished_at: str = ""
    dry_run: bool = False

    def to_log_dict(self) -> dict[str, Any]:
        return asdict(self)


def normalize_code_info(raw: Mapping[str, Any], fallback_code: str = "") -> AipaxCodeInfo:
    root = dict(raw or {})
    src = root.get("code") if isinstance(root.get("code"), Mapping) else (root.get("data") if isinstance(root.get("data"), Mapping) else root)
    preview = str(_first_defined(src.get("code_preview"), src.get("code") if isinstance(src.get("code"), str) else None, mask_card_code(fallback_code), "")).strip()
    if fallback_code and preview.upper() == fallback_code.strip().upper():
        preview = mask_card_code(fallback_code)
    used = max(0, _safe_int(_first_defined(src.get("quota_used"), src.get("used_uses"), src.get("used"), 0)))
    held = max(0, _safe_int(_first_defined(src.get("quota_held"), src.get("frozen_uses"), src.get("frozen"), 0)))
    total_raw = _first_defined(src.get("quota_total"), src.get("total_uses"), src.get("total"))
    avail_raw = _first_defined(src.get("quota_available"), src.get("remaining_uses"), src.get("available"))
    has_num = (avail_raw is not None) or (total_raw is not None)
    total = max(0, _safe_int(total_raw)) if total_raw is not None else max(0, _safe_int(avail_raw) + used + held)
    available = max(0, _safe_int(avail_raw)) if avail_raw is not None else max(0, total - used - held)
    status = str(_first_defined(src.get("status"), "active" if available > 0 else ("processing" if held > 0 else "exhausted"))).strip().lower()
    labels = {"paused": "已暂停", "revoked": "已停用", "disabled": "已停用", "expired": "已过期"}
    status_label = labels.get(status, "可用" if available > 0 else ("处理中" if held > 0 else "次数已用完"))
    is_usable = (status not in _QR_INACTIVE_CARD_STATUSES) and (available > 0 if has_num else status in ("active", "unused"))
    return AipaxCodeInfo(
        code_preview=preview,
        total=total,
        used=used,
        held=held,
        available=available,
        status=status,
        status_label=status_label,
        consecutive_fails=max(0, _safe_int(src.get("consecutive_fails"), 0)),
        expires_at=src.get("expires_at"),
        is_usable=is_usable,
        raw=root,
    )


def normalize_job_snapshot(
    raw: Mapping[str, Any],
    *,
    fallback_job_id: str = "",
    fallback_token: str = "",
    fallback_card: str = "",
    http_status: int = 200,
) -> AipaxJobSnapshot:
    outer = dict(raw or {})
    obj = outer.get("job") if isinstance(outer.get("job"), Mapping) else outer
    job_id = str(_first_defined(outer.get("job_id"), outer.get("jobId"), obj.get("job_id"), obj.get("id"), fallback_job_id, "")).strip()
    job_token = str(_first_defined(outer.get("job_token"), outer.get("jobToken"), outer.get("token"), obj.get("job_token"), obj.get("token"), fallback_token, "")).strip()
    raw_state = str(_first_defined(obj.get("state"), obj.get("status"), "")).strip().upper()
    raw_stage = str(_first_defined(obj.get("stage"), obj.get("phase"), raw_state, "")).strip().upper()
    billed = obj.get("billed") is True
    is_success = billed or (raw_state in _QR_SUCCESS_STATES) or (raw_stage in _QR_SUCCESS_STATES)
    is_cancelled = (raw_state in _QR_CANCELLED_STATES) or (raw_stage in _QR_CANCELLED_STATES)
    is_failed = (not is_success) and (not is_cancelled) and (
        (raw_state in _QR_FAILED_STATES) or (raw_stage in _QR_FAILED_STATES) or (obj.get("is_terminal") is True)
    )
    is_terminal = is_success or is_cancelled or is_failed or (obj.get("is_terminal") is True)
    progress = max(0, min(100, _safe_int(obj.get("progress"), 100 if is_terminal else 25)))
    default_label = "验证成功" if is_success else ("已取消" if is_cancelled else ("验证未成功" if is_failed else "处理中"))
    stage_label = str(_first_defined(obj.get("status_label"), obj.get("stage_label"), default_label)).strip() or default_label
    message = str(_first_defined(obj.get("public_message"), obj.get("message"), obj.get("error"), obj.get("detail"), obj.get("reason"), outer.get("detail"), outer.get("message"), "")).strip()
    code_info = normalize_code_info(outer, fallback_code=fallback_card) if isinstance(outer.get("code"), Mapping) else None
    return AipaxJobSnapshot(
        job_id=job_id,
        job_token=job_token,
        state=raw_state,
        stage=raw_stage,
        progress=progress,
        stage_label=stage_label,
        message=message,
        billed=billed,
        is_success=is_success,
        is_cancelled=is_cancelled,
        is_failed=is_failed,
        is_terminal=is_terminal,
        http_status=int(http_status or 200),
        code_info=code_info,
        raw=outer,
    )


def _code_brief(info: Optional[AipaxCodeInfo]) -> Optional[dict[str, Any]]:
    if info is None:
        return None
    return {
        "code_preview": info.code_preview,
        "status": info.status,
        "status_label": info.status_label,
        "total": info.total,
        "used": info.used,
        "held": info.held,
        "available": info.available,
        "consecutive_fails": info.consecutive_fails,
        "is_usable": info.is_usable,
    }


class AipaxQrClient:
    """`https://qr.aipax.xyz` 短链接验证 HTTP 客户端（零浏览器依赖）。"""

    def __init__(
        self,
        *,
        base_url: str = BASE_URL,
        proxy: Optional[str] = PROXY,
        timeout_sec: float = 20.0,
        opener_factory: Optional[Callable[[Optional[str]], Any]] = None,
    ) -> None:
        self.base_url = str(base_url or BASE_URL).rstrip("/")
        self.proxy = proxy
        self.timeout_sec = max(5.0, float(timeout_sec))
        self._ssl_ctx = ssl.create_default_context()
        self._opener_factory = opener_factory

    def _build_opener(self):
        if self._opener_factory is not None:
            return self._opener_factory(self.proxy)
        handlers: list[Any] = []
        if self.proxy == "":
            handlers.append(urllib.request.ProxyHandler({}))
        elif self.proxy is not None and str(self.proxy).strip():
            p = str(self.proxy).strip()
            handlers.append(urllib.request.ProxyHandler({"http": p, "https": p}))
        handlers.append(urllib.request.HTTPSHandler(context=self._ssl_ctx))
        return urllib.request.build_opener(*handlers)

    def _request_json(self, method: str, path: str, *, payload: Optional[Mapping[str, Any]] = None, retries: int = 0) -> tuple[int, dict[str, Any]]:
        url = f"{self.base_url}{path}" if path.startswith("/") else path
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0 Safari/537.36", "Accept": "application/json"}
        body_bytes = None
        if payload is not None:
            body_bytes = json.dumps(dict(payload), ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"

        last_exc: Optional[Exception] = None
        status, raw_text = 0, ""
        attempts = max(1, int(retries) + 1)
        for idx in range(attempts):
            req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method.upper())
            try:
                with self._build_opener().open(req, timeout=self.timeout_sec) as resp:
                    status = int(getattr(resp, "status", 200))
                    raw_text = resp.read().decode("utf-8", "replace")
                last_exc = None
                break
            except urllib.error.HTTPError as exc:
                status, raw_text, last_exc = int(exc.code), exc.read().decode("utf-8", "replace"), None
                break
            except Exception as exc:
                last_exc = exc
                if idx + 1 < attempts:
                    time.sleep(1.0)
        if last_exc is not None:
            raise AipaxQrError("network_error", f"请求 {path} 失败: {type(last_exc).__name__}: {last_exc}") from last_exc
        try:
            obj = json.loads(raw_text) if raw_text.strip() else {}
            return status, (obj if isinstance(obj, dict) else {"data": obj})
        except json.JSONDecodeError:
            return status, {"raw_text": raw_text[:400]}

    def _check_http(self, status: int, data: dict[str, Any], err_prefix: str, fallback_msg: str) -> None:
        if status == 503:
            raise AipaxQrError("backend_unconfigured", str(data.get("detail") or "扫码后端暂不可用（HTTP 503）"), http_status=503, detail=data)
        if status < 200 or status >= 300 or data.get("ok") is False:
            msg = str(_first_defined(data.get("detail"), data.get("error"), data.get("message")) or f"{fallback_msg}（HTTP {status}）").strip()
            raise AipaxQrError(f"{err_prefix}_{status}", msg, http_status=status, detail=data)

    def get_public_config(self) -> AipaxPublicConfig:
        status, data = self._request_json("GET", "/api/public-config", retries=1)
        self._check_http(status, data, "http", "获取站点配置失败")
        obj = data.get("config") if isinstance(data.get("config"), Mapping) else data
        return AipaxPublicConfig(
            maintenance_mode=bool(_first_defined(obj.get("maintenanceMode"), obj.get("maintenance_mode"), False)),
            maintenance_message=str(_first_defined(obj.get("maintenanceMessage"), obj.get("maintenance_message"), "")).strip(),
            hk_notice=str(_first_defined(obj.get("hkNotice"), obj.get("announcement"), "")).strip(),
            raw=data,
        )

    def get_service_status(self) -> AipaxServiceStatus:
        status, data = self._request_json("GET", "/auto-api/public/status", retries=1)
        self._check_http(status, data, "http", "获取服务状态失败")
        return AipaxServiceStatus(
            online=bool(data.get("online")),
            queued=_safe_int(data.get("queued"), 0),
            accepting=bool(data.get("accepting")),
            unified_enabled=bool(data.get("unified_enabled")),
            raw=data,
        )

    def check_client_ip(self) -> AipaxClientIp:
        status, data = self._request_json("GET", "/auto-api/public/client-ip", retries=1)
        self._check_http(status, data, "http", "IP 地区检测失败")
        country = str(data.get("country") or "").strip().upper()
        return AipaxClientIp(ip=str(data.get("ip") or "").strip(), country=country, is_hk=bool(data.get("is_hk")) or country == "HK", raw=data)

    def get_code_info(self, card_code: str) -> AipaxCodeInfo:
        code = str(card_code or "").strip().upper()
        if not code:
            raise AipaxQrError("missing_card_code", "卡密不能为空。")
        status, data = self._request_json("POST", "/api/code/info", payload={"code": code}, retries=1)
        self._check_http(status, data, "code_info_http", "卡密查询失败")
        return normalize_code_info(data, fallback_code=code)

    def submit_short_link(self, card_code: str, short_url: str, *, hk_confirmed: bool = True) -> AipaxJobSnapshot:
        code = str(card_code or "").strip().upper()
        if not code:
            raise AipaxQrError("missing_card_code", "卡密不能为空。")
        if code.startswith("G2FA-"):
            raise AipaxQrError("unsupported_card_prefix", "G2FA- 卡密不支持短链接模式，请使用 QR- 通用卡密。")
        clean_link = extract_verify_short_link(short_url)
        if not clean_link:
            raise AipaxQrError("invalid_short_link", f"无法识别合法的短链接：{str(short_url or '')[:80]}")
        if not hk_confirmed:
            raise AipaxQrError("hk_not_confirmed", "短链接模式必须由香港（HK）IP 生成二维码并确认 hk_confirmed=True。")
        # POST /api/scan 绝不自动重试（retries=0），防止超时重复建单
        status, data = self._request_json("POST", "/api/scan", payload={"code": code, "hk_confirmed": True, "verify_link": clean_link}, retries=0)
        self._check_http(status, data, "scan_http", "提交扫码任务失败")
        snap = normalize_job_snapshot(data, fallback_card=code, http_status=status)
        if not snap.job_id and not snap.is_terminal:
            raise AipaxQrError("missing_job_id", f"提交成功但未返回 job_id：{json.dumps(_sanitize_raw_payload(data), ensure_ascii=False)[:240]}", http_status=status, detail=data)
        return snap

    def get_job(self, job_id: str, job_token: str = "", *, fallback_card: str = "") -> AipaxJobSnapshot:
        qs = f"?token={urllib.parse.quote(job_token, safe='')}" if job_token else ""
        status, data = self._request_json("GET", f"/api/jobs/{urllib.parse.quote(job_id, safe='')}{qs}", retries=1)
        self._check_http(status, data, "job_http", f"查询任务 {job_id} 失败")
        return normalize_job_snapshot(data, fallback_job_id=job_id, fallback_token=job_token, fallback_card=fallback_card, http_status=status)

    def cancel_job(self, job_id: str, job_token: str = "", *, fallback_card: str = "") -> AipaxJobSnapshot:
        qs = f"?token={urllib.parse.quote(job_token, safe='')}" if job_token else ""
        status, data = self._request_json("POST", f"/api/jobs/{urllib.parse.quote(job_id, safe='')}/cancel{qs}", retries=1)
        self._check_http(status, data, "cancel_http", f"取消任务 {job_id} 失败")
        merged = dict(data)
        if "status" not in merged and "state" not in merged and not isinstance(merged.get("job"), Mapping):
            merged["status"] = "cancelled"
        return normalize_job_snapshot(merged, fallback_job_id=job_id, fallback_token=job_token, fallback_card=fallback_card, http_status=status)


def verify_short_link(
    card_code: str | Sequence[str],
    short_code_or_url: str,
    *,
    run_note: str = "",
    client: Optional[AipaxQrClient] = None,
    base_url: str = BASE_URL,
    proxy: Optional[str] = PROXY,
    require_hk_ip: bool = REQUIRE_HK_IP,
    hk_confirmed: bool = True,
    poll_interval_sec: float = POLL_INTERVAL_SEC,
    timeout_sec: float = JOB_TIMEOUT_SEC,
    cancel_on_timeout: bool = CANCEL_ON_TIMEOUT,
    dry_run: bool = False,
    jsonl_path: Optional[Path] = DEFAULT_AIPAX_JSONL_PATH,
    text_log_path: Optional[Path] = DEFAULT_AIPAX_TEXT_LOG_PATH,
    echo_console: bool = True,
    on_progress: Optional[Callable[[AipaxJobSnapshot, int, float], None]] = None,
    on_card_retired: Optional[Callable[[str, str, Optional[AipaxCodeInfo]], None]] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    monotonic_fn: Callable[[], float] = time.monotonic,
) -> AipaxVerifyResult:
    """提交 `g.co/verify/...` 短链接（或末尾短码）完成一次过验；支持单卡或有序卡密列表自动顺扫与用完作废回调。"""
    run_id, started_at, t0 = _new_run_id(), _now_iso_cn(), monotonic_fn()
    candidates = parse_aipax_card_codes(card_code)
    code_norm = candidates[0] if candidates else ""
    raw_short = str(short_code_or_url or "").strip()
    clean_link = extract_verify_short_link(raw_short)
    cli = client or AipaxQrClient(base_url=base_url, proxy=proxy)
    rlog = _RunLogger(run_id, text_log_path=text_log_path, echo=echo_console)
    res = AipaxVerifyResult(
        run_id=run_id, ok=False, billed=False, card_preview=mask_card_code(code_norm),
        raw_short_input=raw_short, verify_link=clean_link, run_note=str(run_note or "").strip(),
        proxy=proxy, require_hk_ip=bool(require_hk_ip), started_at=started_at, dry_run=bool(dry_run),
    )

    def _ev(event: str, **kw: Any) -> None:
        res.timeline.append({"ts": _now_iso_cn(), "elapsed_sec": round(max(0.0, monotonic_fn() - t0), 2), "event": event, **kw})

    def _retire_if_enabled(target_code: str, reason: str, info: Optional[AipaxCodeInfo]) -> None:
        if dry_run or on_card_retired is None:
            return
        try:
            on_card_retired(target_code, reason, info)
        except Exception as exc:
            rlog.warn(f"[卡密作废回调异常] {mask_card_code(target_code)}: {exc}")

    def _done() -> AipaxVerifyResult:
        res.elapsed_sec = round(max(0.0, monotonic_fn() - t0), 2)
        res.finished_at = _now_iso_cn()
        _ev("final", ok=res.ok, billed=res.billed, final_state=res.final_state, error_code=res.error_code, message=res.message)
        verdict = "🧪 DRY_RUN 前置体检通过（未实际提交）" if (dry_run and res.ok) else ("✅ 验证成功" if res.ok else "❌ 未通过/已拦截")
        quota_line = "-"
        if res.code_before and res.code_after:
            b, a = res.code_before, res.code_after
            quota_line = f"可用 {b['available']}->{a['available']}/{a['total']} | 已用 {b['used']}->{a['used']} (Δ{res.quota_used_delta:+d}) | 冻结 {a['held']} | 连败 {b['consecutive_fails']}->{a['consecutive_fails']} (Δ{res.consecutive_fails_delta:+d})"
        elif res.code_before:
            b = res.code_before
            quota_line = f"可用 {b['available']}/{b['total']} | 已用 {b['used']} | 连败 {b['consecutive_fails']}"
        ip_line = f"{res.client_ip['ip']} ({res.client_ip['country'] or '?'} / is_hk={res.client_ip['is_hk']})" if res.client_ip else "-"
        lines = [
            "================ 运行总结 ================",
            f"结果: {verdict} | 计费: {'已扣 1 次' if res.billed else '未扣次'} | 总耗时: {res.elapsed_sec:.2f}s | 轮询: {res.polls} 次",
            f"卡密: {res.card_preview} | 余额: {quota_line}",
            f"短链: {res.verify_link or '(无效)'} (原输入: {res.raw_short_input or '(空)'})",
            f"任务: job_id={res.job_id or '-'} | 终态={res.final_state or '-'} | 错误码={res.error_code or '-'}",
            f"说明: {res.message or '-'}",
            f"出口IP: {ip_line} | 代理={res.proxy!r} | 强校验香港={res.require_hk_ip}",
        ]
        if res.run_note:
            lines.append(f"备注: {res.run_note}")
        if not is_file_logging_disabled():
            if text_log_path is not None:
                lines.append(f"流水日志: {text_log_path}")
            if jsonl_path is not None:
                lines.append(f"账本日志: {jsonl_path}")
        lines.append("==========================================")
        rlog.info("\n".join(lines))
        _append_jsonl_record(jsonl_path, res.to_log_dict())
        return res

    pool_hint = f"{res.card_preview} (共 {len(candidates)} 张候选)" if len(candidates) > 1 else res.card_preview
    rlog.info(f"开始执行 | 卡密={pool_hint} | 原输入={raw_short!r} -> 拼接={clean_link or '(无效)'} | 代理={proxy!r} | 强校验香港={require_hk_ip}" + (f" | 备注={res.run_note}" if res.run_note else ""))

    # 1. 参数与短链校验（0 网络请求）
    if not candidates:
        res.error_code, res.message = "missing_card_code", "卡密列表为空，请在 logs/aipax_qr_cards.txt 中每行填写一张 QR- 卡密。"
        rlog.error(f"[步骤1/参数校验] 拦截: {res.message}")
        return _done()
    if all(c.startswith("G2FA-") for c in candidates):
        res.error_code, res.message = "unsupported_card_prefix", "G2FA- 卡密不支持短链接模式，请使用 QR- 通用卡密。"
        rlog.error(f"[步骤1/参数校验] 拦截: {res.message}")
        return _done()
    if not clean_link:
        res.error_code = "invalid_short_link"
        res.message = f"无法识别合法短链（收到: {raw_short[:80]!r}）；请填如 \"g.co/verify/UjaAEySm\" 或末尾短码 \"UjaAEySm\"。"
        rlog.error(f"[步骤1/参数校验] 拦截: {res.message}")
        return _done()
    if not hk_confirmed:
        res.error_code, res.message = "hk_not_confirmed", "未确认香港 IP 生码（hk_confirmed=False），已拦截。"
        rlog.error(f"[步骤1/参数校验] 拦截: {res.message}")
        return _done()

    # 2. 站点配置与排队状态
    try:
        t_s = monotonic_fn()
        cfg = cli.get_public_config()
        rlog.info(f"[步骤2/站点配置] 正常 ({int((monotonic_fn() - t_s) * 1000)}ms) | maintenance={cfg.maintenance_mode}")
        if cfg.maintenance_mode:
            res.error_code, res.message = "maintenance_mode", cfg.maintenance_message or "qr.aipax.xyz 维护中。"
            rlog.error(f"[步骤2/站点配置] 拦截: {res.message}")
            return _done()
    except AipaxQrError as exc:
        res.error_code, res.message = exc.code, exc.message
        _ev("public_config_error", code=exc.code, http_status=exc.http_status, message=exc.message)
        rlog.error(f"[步骤2/站点配置] 失败 ({exc.code}): {exc.message}")
        return _done()

    try:
        svc = cli.get_service_status()
        res.service_status = {"online": svc.online, "queued": svc.queued, "accepting": svc.accepting, "unified_enabled": svc.unified_enabled}
        rlog.info(f"[步骤2/服务状态] online={svc.online} | accepting={svc.accepting} | queued={svc.queued}")
    except AipaxQrError as exc:
        rlog.warn(f"[步骤2/服务状态] 查询失败（非致命）: {exc.message}")

    # 3. 出口 IP 地区检测（必留痕；require_hk_ip=True 时非 HK 拦截）
    try:
        t_s = monotonic_fn()
        ip_info = cli.check_client_ip()
        res.client_ip = {"ip": ip_info.ip, "country": ip_info.country, "is_hk": ip_info.is_hk}
        _ev("ip_check_ok", **res.client_ip)
        rlog.info(f"[步骤3/出口IP检测] {ip_info.ip} ({ip_info.country or '?'}) | is_hk={ip_info.is_hk} ({int((monotonic_fn() - t_s) * 1000)}ms)")
        if require_hk_ip and not ip_info.is_hk:
            res.error_code = "non_hk_ip"
            res.message = f"当前代理出口 IP 为 {ip_info.ip}（{ip_info.country or 'UNKNOWN'}），非香港 HK 节点，已拦截提交（未耗卡）。"
            rlog.error(f"[步骤3/出口IP检测] 拦截: {res.message}")
            return _done()
    except AipaxQrError as exc:
        _ev("ip_check_error", code=exc.code, message=exc.message)
        if require_hk_ip:
            res.error_code, res.message = f"hk_ip_check_{exc.code}", f"无法确认出口是否香港 IP，保守中止：{exc.message}"
            rlog.error(f"[步骤3/出口IP检测] 拦截: {res.message}")
            return _done()
        rlog.warn(f"[步骤3/出口IP检测] 检测失败（REQUIRE_HK_IP=False，继续）: {exc.message}")

    # 4. 从上往下扫描卡密列表，找到第一张真正可用的卡密；确定性用完/失效的卡立即作废移除
    selected_code = ""
    before: Optional[AipaxCodeInfo] = None
    retired_in_scan = 0
    last_unusable_msg = ""
    last_404_err: Optional[AipaxQrError] = None
    for idx, cand in enumerate(candidates, start=1):
        cand_mask = mask_card_code(cand)
        if cand.startswith("G2FA-"):
            rlog.warn(f"[步骤4/查卡密 #{idx}/{len(candidates)}] 跳过不支持短链的 G2FA 卡密 {cand_mask}")
            continue
        try:
            t_s = monotonic_fn()
            cand_info = cli.get_code_info(cand)
            cand_preview = cand_info.code_preview or cand_mask
            rlog.info(
                f"[步骤4/查卡密 #{idx}/{len(candidates)}] {cand_preview} | {cand_info.status}({cand_info.status_label}) "
                f"| 可用={cand_info.available}/{cand_info.total} | 已用={cand_info.used} | 冻结={cand_info.held} "
                f"| 连败={cand_info.consecutive_fails} ({int((monotonic_fn() - t_s) * 1000)}ms)"
            )
            if cand_info.is_usable:
                selected_code = cand
                before = cand_info
                res.code_before = _code_brief(cand_info)
                res.card_preview = cand_preview
                _ev("code_before_ok", code_info=res.code_before, scanned_index=idx, pool_size=len(candidates))
                break
            res.code_before = _code_brief(cand_info)
            res.card_preview = cand_preview
            last_unusable_msg = (
                f"卡密不可用（状态={cand_info.status}/{cand_info.status_label}，"
                f"可用={cand_info.available}/{cand_info.total}，冻结={cand_info.held}）。"
            )
            if _is_card_permanently_exhausted(cand_info):
                retired_in_scan += 1
                retire_reason = cand_info.status if cand_info.status in _QR_RETIRE_CARD_STATUSES else "exhausted"
                _retire_if_enabled(cand, retire_reason, cand_info)
                _ev("card_retired_prescan", card_preview=cand_preview, status=cand_info.status, used=cand_info.used, total=cand_info.total)
                rlog.info(f"[步骤4/自动作废] {cand_preview} 次数已用完/失效，已作废移除并继续扫描下一张。")
            else:
                _ev("card_skipped_prescan", card_preview=cand_preview, status=cand_info.status, held=cand_info.held)
                rlog.info(f"[步骤4/跳过] {cand_preview} 暂时不可用（冻结={cand_info.held}/状态={cand_info.status}，不作废），尝试下一张。")
        except AipaxQrError as exc:
            if exc.http_status == 404:
                retired_in_scan += 1
                last_404_err = exc
                _retire_if_enabled(cand, "not_found_http_404", None)
                _ev("card_retired_404", card_preview=cand_mask, message=exc.message)
                rlog.warn(f"[步骤4/自动作废] {cand_mask} 服务端返回 404 不存在，已作废移除并继续扫描下一张。")
                continue
            res.error_code, res.message = exc.code, exc.message
            rlog.error(f"[步骤4/查卡密] 失败 ({exc.code}): {exc.message}")
            return _done()

    if before is None or not selected_code:
        if len(candidates) == 1 and last_404_err is not None:
            res.error_code, res.message = last_404_err.code, last_404_err.message
        else:
            res.error_code = "card_unusable"
            if len(candidates) > 1:
                res.message = (
                    f"卡密列表中 {len(candidates)} 张卡密均不可用（本次作废 {retired_in_scan} 张），"
                    "请在 logs/aipax_qr_cards.txt 补充新卡密。"
                )
            else:
                res.message = last_unusable_msg or "卡密不可用。"
        rlog.error(f"[步骤4/查卡密] 拦截: {res.message}")
        return _done()
    code_norm = selected_code

    if dry_run:
        res.ok, res.final_state, res.stage_label = True, "DRY_RUN_READY", "前置体检通过（未实际提交）"
        res.message = f"DRY_RUN 通过：卡密 {res.card_preview} 可用 {before.available}/{before.total} 次，拼接短链={clean_link}。"
        return _done()

    # 5. 提交短链接（绝不自动重试）
    t_s = monotonic_fn()
    rlog.info(f"[步骤5/提交短链] POST /api/scan | verify_link={clean_link}")
    try:
        snap = cli.submit_short_link(code_norm, clean_link, hk_confirmed=True)
    except AipaxQrError as exc:
        res.error_code, res.message = exc.code, exc.message
        res.submit_raw = _sanitize_raw_payload(exc.detail) or None
        _ev("submit_error", code=exc.code, http_status=exc.http_status, message=exc.message, detail=res.submit_raw)
        rlog.error(f"[步骤5/提交短链] 失败 ({exc.code}, HTTP {exc.http_status}): {exc.message} | 原始响应={json.dumps(res.submit_raw, ensure_ascii=False)}")
        return _done()

    res.job_id, job_token, res.submit_raw = snap.job_id, snap.job_token, _sanitize_raw_payload(snap.raw)
    _ev("submit_ok", job_id=snap.job_id, state=snap.state, progress=snap.progress, stage_label=snap.stage_label, message=snap.message)
    rlog.info(f"[步骤5/提交成功] job_id={snap.job_id} ({int((monotonic_fn() - t_s) * 1000)}ms) | state={snap.state or '-'} | {snap.progress}% | {snap.stage_label}" + (f" | msg={snap.message}" if snap.message else ""))
    if on_progress is not None:
        on_progress(snap, 0, round(monotonic_fn() - t0, 2))

    # 6. 轮询终态
    interval, deadline = max(1.0, float(poll_interval_sec)), t0 + max(5.0, float(timeout_sec))
    polls, consec_err, last_err = 0, 0, ""
    last_sig = (snap.state, snap.stage, snap.progress, snap.stage_label, snap.message)
    while not snap.is_terminal and monotonic_fn() < deadline:
        sleep_fn(min(interval, max(0.1, deadline - monotonic_fn())))
        polls += 1
        try:
            snap = cli.get_job(res.job_id, job_token, fallback_card=code_norm)
            consec_err, last_err = 0, ""
            el = round(monotonic_fn() - t0, 1)
            sig = (snap.state, snap.stage, snap.progress, snap.stage_label, snap.message)
            if sig != last_sig or snap.is_terminal:
                _ev("poll_state", poll=polls, state=snap.state, stage=snap.stage, progress=snap.progress, stage_label=snap.stage_label, billed=snap.billed, is_terminal=snap.is_terminal, message=snap.message)
                last_sig = sig
            rlog.info(f"[步骤6/轮询 #{polls:02d} +{el:5.1f}s] job={res.job_id} | state={snap.state or '-'} | {snap.progress:3d}% | {snap.stage_label}" + (f" | billed={snap.billed}" if snap.is_terminal else "") + (f" | msg={snap.message}" if snap.message else ""))
            if on_progress is not None:
                on_progress(snap, polls, el)
        except AipaxQrError as exc:
            consec_err += 1
            last_err = exc.message
            _ev("poll_error", poll=polls, consecutive_errors=consec_err, code=exc.code, message=exc.message)
            rlog.warn(f"[步骤6/轮询 #{polls:02d} 异常 {consec_err}/{_MAX_CONSECUTIVE_POLL_ERRORS}] ({exc.code}): {exc.message}")
            if consec_err >= _MAX_CONSECUTIVE_POLL_ERRORS:
                res.error_code, res.message = "poll_aborted", f"轮询连续失败 {consec_err} 次：{last_err}"
                break

    res.polls, res.final_job_raw = polls, _sanitize_raw_payload(snap.raw)

    # 7. 超时自动取消释放冻结
    if not snap.is_terminal and not res.error_code:
        res.error_code = "poll_timeout"
        res.message = f"等待任务 {res.job_id} 超时（>{timeout_sec:.0f}s，最后阶段={snap.stage_label} {snap.progress}%）"
        rlog.warn(f"[步骤7/超时处理] {res.message}")
        if cancel_on_timeout and res.job_id:
            try:
                snap = cli.cancel_job(res.job_id, job_token, fallback_card=code_norm)
                res.cancelled_on_timeout, res.final_job_raw = True, _sanitize_raw_payload(snap.raw)
                res.message += "；已自动发送取消释放冻结额度。"
                _ev("timeout_cancel_ok", raw=res.final_job_raw)
                rlog.info(f"[步骤7/超时取消] 已取消 job={res.job_id}")
            except AipaxQrError as exc:
                res.message += f"；自动取消失败（{exc.message}）。"
                rlog.error(f"[步骤7/超时取消失败] {exc.message}")

    # 8. 归整终态并打印脱敏原始响应
    res.final_state, res.final_stage, res.stage_label, res.billed = snap.state or ("TIMEOUT" if res.error_code == "poll_timeout" else ""), snap.stage, snap.stage_label, bool(snap.billed)
    if snap.is_success:
        res.ok, res.message = True, snap.message or "验证成功，请切回原谷歌页面继续。"
    elif not res.error_code:
        res.error_code = "job_cancelled" if snap.is_cancelled else (snap.state or "job_failed").lower()
        res.message = snap.message or ("任务已取消，本次未扣次。" if snap.is_cancelled else "验证未成功，本次未扣次。")
    rlog.info(f"[步骤8/服务端终态原始响应] {json.dumps(res.final_job_raw, ensure_ascii=False)}")

    # 9. 终态后余额复核（用完立刻作废移除，避免下次再查废卡）
    effective_after: Optional[AipaxCodeInfo] = None
    try:
        after = cli.get_code_info(code_norm)
        effective_after = after
        res.code_after = _code_brief(after)
        res.quota_used_delta = after.used - before.used
        res.consecutive_fails_delta = after.consecutive_fails - before.consecutive_fails
        if after.used > before.used:
            res.billed = True
        _ev("code_after_ok", code_info=res.code_after, quota_used_delta=res.quota_used_delta, consecutive_fails_delta=res.consecutive_fails_delta)
        rlog.info(f"[步骤9/余额复核] 可用={before.available}->{after.available}/{after.total} | 已用={before.used}->{after.used} (Δ{res.quota_used_delta:+d}) | 冻结={after.held} | 连败={before.consecutive_fails}->{after.consecutive_fails}")
    except AipaxQrError as exc:
        rlog.warn(f"[步骤9/余额复核] 复查失败: {exc.message}")
        if snap.code_info is not None:
            effective_after = snap.code_info
            res.code_after = _code_brief(snap.code_info)

    if _is_card_permanently_exhausted(effective_after):
        retire_reason = effective_after.status if effective_after.status in _QR_RETIRE_CARD_STATUSES else "exhausted"
        _retire_if_enabled(code_norm, retire_reason, effective_after)
        _ev("card_retired_postrun", card_preview=res.card_preview, status=effective_after.status, used=effective_after.used, total=effective_after.total)
        rlog.info(f"[步骤9/自动作废] 卡密 {res.card_preview} 次数已用完（已用 {effective_after.used}/{effective_after.total}），已从卡密列表自动作废移除。")

    return _done()


def execute_aipax_short_link(
    short_url: str,
    *,
    card_code: str | Sequence[str] = "",
    cards_path: Optional[Path] = None,
    config_path: Optional[Path] = None,
    retired_log_path: Optional[Path] = DEFAULT_AIPAX_CARDS_RETIRED_LOG,
    proxy: Optional[str] = PROXY,
    require_hk_ip: bool = REQUIRE_HK_IP,
    run_note: str = "",
    base_url: str = BASE_URL,
    poll_interval_sec: float = POLL_INTERVAL_SEC,
    timeout_sec: float = JOB_TIMEOUT_SEC,
    cancel_on_timeout: bool = CANCEL_ON_TIMEOUT,
    dry_run: bool = False,
    echo_console: bool = True,
    client: Optional[AipaxQrClient] = None,
    jsonl_path: Optional[Path] = DEFAULT_AIPAX_JSONL_PATH,
    text_log_path: Optional[Path] = DEFAULT_AIPAX_TEXT_LOG_PATH,
) -> AipaxVerifyResult:
    """供上层应用（如 `run.py` / `auto_worker.py`）直接调用的标准短链接过验执行器。

    单一职责：接收 `short_url`，热读取本地卡密列表（默认 `logs/aipax_qr_cards.txt`），从头顺序扫描找到可用卡完成过验，
    遇到用完/失效的卡自动从本地列表作废移除并脱敏留痕，返回结构化 `AipaxVerifyResult`。
    """
    candidates, active_pool_path = resolve_aipax_card_source(
        card_code,
        config_path=config_path,
        cards_path=cards_path,
    )
    retire_cb: Optional[Callable[[str, str, Optional[AipaxCodeInfo]], None]] = None
    if active_pool_path is not None:
        retire_cb = lambda c, r, info: retire_aipax_card_code(
            c,
            reason=r,
            code_info=info,
            cards_path=active_pool_path,
            retired_log_path=retired_log_path,
        )
    return verify_short_link(
        candidates,
        short_url,
        run_note=run_note,
        client=client,
        base_url=base_url,
        proxy=proxy,
        require_hk_ip=require_hk_ip,
        poll_interval_sec=poll_interval_sec,
        timeout_sec=timeout_sec,
        cancel_on_timeout=cancel_on_timeout,
        dry_run=dry_run,
        jsonl_path=jsonl_path,
        text_log_path=text_log_path,
        echo_console=echo_console,
        on_card_retired=retire_cb,
    )


def run_preflight_check(
    card_code: str | Sequence[str] = "",
    *,
    cards_path: Optional[Path] = None,
    base_url: str = BASE_URL,
    proxy: Optional[str] = PROXY,
    text_log_path: Optional[Path] = DEFAULT_AIPAX_TEXT_LOG_PATH,
    echo_console: bool = True,
) -> dict[str, Any]:
    """0 耗卡只读体检：站点状态 + 代理是否香港 HK + 有序卡密列表逐张余额。"""
    run_id = _new_run_id()
    rlog = _RunLogger(run_id, text_log_path=text_log_path, echo=echo_console)
    candidates = load_aipax_card_codes(card_code, cards_path=cards_path)
    cli = AipaxQrClient(base_url=base_url, proxy=proxy)
    rlog.info(f"开始 0 耗卡体检 | 候选卡密={len(candidates)} 张 | 代理={proxy!r}")
    cfg, svc, ip_info = cli.get_public_config(), cli.get_service_status(), cli.check_client_ip()
    cards_summary: list[dict[str, Any]] = []
    total_avail = 0
    for code in candidates:
        try:
            ci = cli.get_code_info(code)
            brief = _code_brief(ci) or {}
            cards_summary.append(brief)
            if ci.is_usable:
                total_avail += ci.available
        except AipaxQrError as exc:
            cards_summary.append({"code_preview": mask_card_code(code), "status": exc.code, "status_label": exc.message, "available": 0, "total": 0, "held": 0, "consecutive_fails": 0, "is_usable": False})
    first_usable = next((c for c in cards_summary if c.get("is_usable")), cards_summary[0] if cards_summary else {})
    hk_tag = "✅ 香港 HK（符合生码要求）" if ip_info.is_hk else f"❌ 非香港（{ip_info.country or '?'}）"
    card_lines = [
        f"  #{i} {c.get('code_preview', '-')} | {c.get('status', '-')}({c.get('status_label', '-')}) | 可用={c.get('available', '-')}/{c.get('total', '-')} | 冻结={c.get('held', '-')} | 连败={c.get('consecutive_fails', '-')}"
        for i, c in enumerate(cards_summary, start=1)
    ] or ["  (无可用卡密，请在 logs/aipax_qr_cards.txt 每行填写一张 QR- 卡密)"]
    rlog.info(
        "\n".join(
            [
                "================ 0 耗卡体检结果 ================",
                f"站点状态: online={svc.online} | accepting={svc.accepting} | queued={svc.queued} | maintenance={cfg.maintenance_mode}",
                f"代理出口: {ip_info.ip} -> {hk_tag} (proxy={proxy!r})",
                f"卡密池({len(cards_summary)} 张，合计可用 {total_avail} 次):",
                *card_lines,
                "================================================",
            ]
        )
    )
    return {
        "run_id": run_id, "maintenance_mode": cfg.maintenance_mode, "service_online": svc.online,
        "client_ip": {"ip": ip_info.ip, "country": ip_info.country, "is_hk": ip_info.is_hk},
        "code_info": first_usable, "cards": cards_summary, "total_available": total_avail,
    }


def run_configured() -> int:
    short_input = str(SHORT_URL or "").strip()
    if not short_input:
        rep = run_preflight_check(CARD_CODE, base_url=BASE_URL, proxy=PROXY)
        return 0 if (not rep["maintenance_mode"] and int(rep.get("total_available") or 0) > 0 and ((not REQUIRE_HK_IP) or rep["client_ip"]["is_hk"])) else 2
    res = execute_aipax_short_link(
        short_input, card_code=CARD_CODE, run_note=RUN_NOTE, base_url=BASE_URL, proxy=PROXY,
        require_hk_ip=REQUIRE_HK_IP, poll_interval_sec=POLL_INTERVAL_SEC,
        timeout_sec=JOB_TIMEOUT_SEC, cancel_on_timeout=CANCEL_ON_TIMEOUT, dry_run=DRY_RUN,
    )
    return 0 if res.ok else 1


if __name__ == "__main__":
    raise SystemExit(run_configured())
