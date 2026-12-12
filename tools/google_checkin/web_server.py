# -*- coding: utf-8 -*-
"""
Google 账号登录登记与人工进度查询 Web 服务 (`google_checkin/web_server.py`)。

物理隔离设计：
- 独立端口 (`127.0.0.1:8089`)、独立域名 (`https://gemini.easyeverything.cn`)、独立 frpc 隧道
- 独立 SQLite 台账 (`logs/google_checkin_audit.db`)、独立密钥前缀 (`GM-`)、独立账号浏览器目录 (`W:\\temp\\google_checkin_accounts`)
- 独立审计日志 (`logs/google_checkin_audit.log`)、独立运行日志 (`logs/google_checkin.log`) 与独立失败截图目录 (`logs/google_checkin_screenshots/`)
- 代码层直接复用 `tools.google_login` 的登录、代理与 WebSocket 交互引擎，零重复造轮子
"""
import atexit
import os
from pathlib import Path
import sys
import threading
from typing import Any, Callable, Dict, Optional, Tuple

if __name__ == "__main__":
    os.environ.setdefault("GOOGLE_LOGIN_LOG_NAME", "google_checkin")
    os.environ.setdefault("GOOGLE_LOGIN_SCREENSHOT_DIR_NAME", "google_checkin_screenshots")

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel
import uvicorn

from core.config_loader import get_proxy_url
from core.paths import DEFAULT_LOG_DIR
from tools.google_checkin.key_store import (
    DEFAULT_CHECKIN_PROFILE_BASE_DIR,
    QUEUE_DISPLAY_BASE,
    SUPPORT_QQ,
    CheckinKeyStore,
    checkin_audit_logger,
    format_queue_message,
)
from tools.google_login.key_store import KeyRejectedError
from tools.google_login.login import DEFAULT_MAX_TASK_DURATION_SEC, LoginInteractionController
from tools.google_login.proxy_manager import (
    DEFAULT_CLASH_EXE,
    DEFAULT_PROXY_PORT,
    DEFAULT_PROXY_PROFILE,
    DedicatedProxySupervisor,
    get_windows_system_proxy_conflict,
    make_cached_proxy_checker,
    probe_proxy_connectivity,
)
from tools.google_login.web_server import (
    LoginTaskManager,
    TunnelSupervisor,
    _resolve_client_ip,
    create_app,
    get_lan_ipv4_addresses,
)

# ==============================================================================
# 常用服务配置（与 tools/google_login/web_server.py 物理隔离）
# ==============================================================================
PROFILE_BASE_DIR = DEFAULT_CHECKIN_PROFILE_BASE_DIR
PROXY: Optional[str] = "http://127.0.0.1:7891"  # 与主站一致，固定走 7891 代理端口
HOST = "127.0.0.1"
PORT = 8089

MAX_CONCURRENT_BROWSERS = 4
MAX_QUEUED_TASKS = 10
BACKGROUND_HEADLESS = True
MAX_TASK_DURATION_SEC = DEFAULT_MAX_TASK_DURATION_SEC
INTERACTION_TIMEOUT_SEC = 300.0
HEARTBEAT_TIMEOUT_SEC = 45.0
SUPPORT_CONTACT = f"售后 QQ：{SUPPORT_QQ}"

AUTO_START_TUNNEL = True
TUNNEL_DIR = Path(__file__).resolve().parent / "tunnel"
_LOCAL_FRPC_EXE = TUNNEL_DIR / ("frpc.exe" if sys.platform == "win32" else "frpc")
_SHARED_FRPC_EXE = (
    _PROJECT_ROOT
    / "tools"
    / "google_login"
    / "tunnel"
    / ("frpc.exe" if sys.platform == "win32" else "frpc")
)
FRPC_EXE_PATH = _LOCAL_FRPC_EXE if _LOCAL_FRPC_EXE.is_file() else _SHARED_FRPC_EXE
FRPC_CONFIG_PATH = TUNNEL_DIR / "frpc.toml"
PUBLIC_CHECKIN_URL = "https://gemini.easyeverything.cn"
AUDIT_LOG_PATH = DEFAULT_LOG_DIR / "google_checkin_audit.log"
AUDIT_LOG_DOWNLOAD_PATH = "/audit-log-9p3w6n2r"

# 独立代理配置（仅当 PROXY = None 时启用）
DEDICATED_PROXY_ENABLED = False
DEDICATED_PROXY_PORT = DEFAULT_PROXY_PORT
DEDICATED_PROXY_CLASH_EXE = DEFAULT_CLASH_EXE
DEDICATED_PROXY_PROFILE = DEFAULT_PROXY_PROFILE
DEDICATED_PROXY_NODE = "香港04"
DEDICATED_PROXY_FALLBACK_NODES = [
    "香港03",
    "香港05",
    "香港06",
    "香港家宽01",
    "香港家宽02",
]
DEDICATED_PROXY_INTERFACE = "auto"

STATIC_INDEX_PATH = Path(__file__).resolve().parent / "static" / "index.html"
SUCCESS_CHECKIN_MESSAGE = format_queue_message(QUEUE_DISPLAY_BASE)


class ProgressQueryRequest(BaseModel):
    access_key: str
    email: str


class CheckinInteractionController(LoginInteractionController):
    """拦截登录成功瞬间的文案，替换为统一排队提示（含实时人数），其余流程 100% 沿用底座。"""

    def __init__(
        self,
        *args: Any,
        message_provider: Optional[Callable[[str], str]] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._message_provider = message_provider

    def set_state(
        self,
        state: str,
        message: str,
        *,
        profile_dir: Optional[str] = None,
        screenshot_path: Optional[str] = None,
        context_screenshot_bytes: Optional[bytes] = None,
        clear_frame: bool = True,
    ) -> None:
        final_msg = message
        if state == "success":
            if callable(self._message_provider):
                try:
                    final_msg = self._message_provider(self.email)
                except Exception:
                    final_msg = SUCCESS_CHECKIN_MESSAGE
            else:
                final_msg = SUCCESS_CHECKIN_MESSAGE
        super().set_state(
            state,
            final_msg,
            profile_dir=profile_dir,
            screenshot_path=screenshot_path,
            context_screenshot_bytes=context_screenshot_bytes,
            clear_frame=clear_frame,
        )


def create_checkin_task_manager(
    *,
    key_store: Optional[CheckinKeyStore] = None,
    profile_base_dir: str = PROFILE_BASE_DIR,
    proxy: Optional[str] = PROXY,
    max_concurrent: int = MAX_CONCURRENT_BROWSERS,
    max_queued: int = MAX_QUEUED_TASKS,
    headless: bool = BACKGROUND_HEADLESS,
    interaction_timeout_sec: float = INTERACTION_TIMEOUT_SEC,
    max_task_duration_sec: float = MAX_TASK_DURATION_SEC,
    heartbeat_timeout_sec: float = HEARTBEAT_TIMEOUT_SEC,
    task_runner: Optional[Callable[..., Any]] = None,
    proxy_health_checker: Optional[Callable[[], Tuple[bool, str]]] = None,
) -> LoginTaskManager:
    """构建默认绑定 CheckinKeyStore 与独立账号目录的任务管理器。"""
    store = key_store or CheckinKeyStore()
    return LoginTaskManager(
        key_store=store,
        profile_base_dir=profile_base_dir,
        proxy=proxy,
        max_concurrent=max_concurrent,
        max_queued=max_queued,
        headless=headless,
        interaction_timeout_sec=interaction_timeout_sec,
        max_task_duration_sec=max_task_duration_sec,
        heartbeat_timeout_sec=heartbeat_timeout_sec,
        task_runner=task_runner,
        proxy_health_checker=proxy_health_checker,
        support_contact=SUPPORT_CONTACT,
        controller_factory=lambda *args, **kwargs: CheckinInteractionController(
            *args,
            message_provider=lambda email: store.build_queue_message(ensure_email_included=email),
            **kwargs,
        ),
    )


def create_checkin_app(
    task_manager: Optional[LoginTaskManager] = None,
    *,
    audit_log_path: Optional[Path] = None,
    audit_log_download_path: Optional[str] = None,
) -> FastAPI:
    holder: Dict[str, Optional[LoginTaskManager]] = {"mgr": task_manager}
    mgr_lock = threading.Lock()

    def _get_or_create_manager() -> LoginTaskManager:
        if holder["mgr"] is None:
            with mgr_lock:
                if holder["mgr"] is None:
                    holder["mgr"] = create_checkin_task_manager()
        return holder["mgr"]

    fastapi_app = create_app(
        task_manager=task_manager,
        audit_log_path=audit_log_path if audit_log_path is not None else AUDIT_LOG_PATH,
        audit_log_download_path=(
            AUDIT_LOG_DOWNLOAD_PATH
            if audit_log_download_path is None
            else audit_log_download_path
        ),
        task_manager_factory=_get_or_create_manager,
        index_html_path=STATIC_INDEX_PATH,
        app_title="Google 账号登记",
        shop_from_prefix="checkin",
        audit_log=checkin_audit_logger,
    )

    @fastapi_app.post("/api/progress")
    def query_progress(req: ProgressQueryRequest, request: Request) -> Dict[str, Any]:
        manager = _get_or_create_manager()
        client_ip = _resolve_client_ip(request)
        manager._check_bad_key_rate(client_ip)

        clean_key = str(req.access_key or "").strip()
        clean_email = str(req.email or "").strip()
        if not clean_key:
            raise HTTPException(status_code=400, detail="请输入访问密钥")
        if not clean_email or "@" not in clean_email:
            raise HTTPException(status_code=400, detail="请输入有效的 Google 账号邮箱")

        store = manager.key_store
        if not isinstance(store, CheckinKeyStore):
            raise HTTPException(status_code=500, detail="当前台账不支持进度查询")

        try:
            res = store.query_progress(clean_key, clean_email, client_ip=client_ip)
        except KeyRejectedError as exc:
            if exc.status_code == 403 and "不存在" in exc.detail:
                manager._record_bad_key_hit(client_ip)
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)

        manager._clear_bad_key_hits(client_ip)
        return res

    return fastapi_app


app = create_checkin_app()

if __name__ == "__main__":
    usable_cnt = CheckinKeyStore().count_usable_keys()
    print(f"当前可用登记密钥数: {usable_cnt}")
    print(f"浏览器运行模式: {'后台零窗口静默（不抢占主机焦点）' if BACKGROUND_HEADLESS else '可见窗口模式'}")
    if usable_cnt == 0:
        print("[提示] 当前暂无可用登记密钥，请运行 python tools/google_checkin/key_store.py --generate 20 生成密钥")
    print(f"本机访问地址: http://127.0.0.1:{PORT}")
    for lan_ip in get_lan_ipv4_addresses():
        print(f"手机/局域网访问地址: http://{lan_ip}:{PORT}")

    proxy_supervisor: Optional[DedicatedProxySupervisor] = None
    run_app = app
    if PROXY is None and DEDICATED_PROXY_ENABLED:
        proxy_supervisor = DedicatedProxySupervisor(
            clash_exe=DEDICATED_PROXY_CLASH_EXE,
            profile_path=DEDICATED_PROXY_PROFILE,
            primary_node=DEDICATED_PROXY_NODE,
            fallback_nodes=DEDICATED_PROXY_FALLBACK_NODES,
            listen_port=DEDICATED_PROXY_PORT,
            interface_name=DEDICATED_PROXY_INTERFACE,
        )
        try:
            proxy_supervisor.start(wait_ready_sec=10.0)
        except Exception as exc:
            print(f"[Proxy/严重错误] 独立登记代理启动失败: {exc}")
            raise SystemExit(1)
        atexit.register(proxy_supervisor.stop)
        run_app = create_checkin_app(
            create_checkin_task_manager(
                proxy=proxy_supervisor.proxy_url,
                proxy_health_checker=proxy_supervisor.check_available,
            )
        )
    elif PROXY is not None:
        print(f"[Proxy] 使用手动指定代理: {PROXY or '直连'}")
        conflict_tip = get_windows_system_proxy_conflict(PROXY)
        if conflict_tip:
            print(f"[Proxy/省流警告] {conflict_tip}")
        ok, ms, probe_err = probe_proxy_connectivity(PROXY, timeout_sec=6.0)
        if ok:
            print(f"[Proxy] 指定代理连通性自检通过 (Google 响应 {ms}ms)")
        else:
            print(f"[Proxy/警告] 指定代理暂未连通 ({probe_err})，客户提交时将提示联系售后")
        run_app = create_checkin_app(
            create_checkin_task_manager(
                proxy=PROXY,
                proxy_health_checker=make_cached_proxy_checker(PROXY),
            )
        )
    else:
        fallback_proxy = get_proxy_url()
        run_app = create_checkin_app(
            create_checkin_task_manager(
                proxy=None,
                proxy_health_checker=make_cached_proxy_checker(fallback_proxy),
            )
        )

    tunnel = TunnelSupervisor(
        exe_path=FRPC_EXE_PATH,
        config_path=FRPC_CONFIG_PATH,
        public_url=PUBLIC_CHECKIN_URL,
    )
    if AUTO_START_TUNNEL and tunnel.start():
        print(f"已随服务自动拉起内网穿透 -> 公网地址: {PUBLIC_CHECKIN_URL}")
        atexit.register(tunnel.stop)
    elif AUTO_START_TUNNEL:
        print(f"[提示] 未检测到内网穿透文件 ({FRPC_EXE_PATH} / {FRPC_CONFIG_PATH})，当前仅本机/局域网可访问")

    display_host = "127.0.0.1" if HOST in ("0.0.0.0", "::", "") else HOST
    print(f"[google_checkin] 本机页面（点击访问）: http://{display_host}:{PORT}")
    if AUDIT_LOG_DOWNLOAD_PATH:
        dl_route = AUDIT_LOG_DOWNLOAD_PATH if AUDIT_LOG_DOWNLOAD_PATH.startswith("/") else f"/{AUDIT_LOG_DOWNLOAD_PATH}"
        print(f"[google_checkin] 审计日志下载直链（仅内部使用）: http://{display_host}:{PORT}{dl_route}")
        if PUBLIC_CHECKIN_URL:
            print(f"[google_checkin] 公网审计日志下载直链: {PUBLIC_CHECKIN_URL.rstrip('/')}{dl_route}")
    try:
        uvicorn.run(run_app, host=HOST, port=PORT, workers=1)
    finally:
        tunnel.stop()
        if proxy_supervisor is not None:
            proxy_supervisor.stop()
