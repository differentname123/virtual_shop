# -*- coding: utf-8 -*-
"""配置加载模块（单一职责：加载本工具运行参数）。

支持 `config.local.json`（已忽略不入 git）覆盖默认值；
不依赖数据库、浏览器或 Web 框架。
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Any

from core.config_loader import get_proxy_url
from core.paths import DEFAULT_LOG_DIR, DEFAULT_SESSION_ROOT, resolve_cross_platform_path

TOOL_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOL_DIR.parent.parent
DEFAULT_CONFIG_PATH = TOOL_DIR / "config.local.json"
DEFAULT_DB_PATH = DEFAULT_LOG_DIR / "chatgpt_rebind.db"
DEFAULT_SCREENSHOT_DIR = DEFAULT_LOG_DIR / "chatgpt_rebind_screenshots"
DEFAULT_PROFILE_BASE_DIR = r"W:\temp\chatgpt_accounts"


@dataclass(frozen=True)
class RebindConfig:
    """ChatGPT 自助换绑服务运行配置。"""

    host: str = "127.0.0.1"
    port: int = 8092
    # 仅本机可访问的状态管理台（绝不配置 frpc 穿透，与公网 8092 物理隔离）
    admin_host: str = "127.0.0.1"
    admin_port: int = 8093
    # "auto"=读取仓库全局代理配置；""=直连不走代理；显式 "http://..." 或 "socks5://..." 则强制走指定代理
    proxy: str = "auto"
    # 默认 True（--headless=new 后台零窗口静默运行，完全不抢占宿主机前台操作）；仅需肉眼排错时可改为 False
    headless: bool = True
    # 分账号持久化浏览器目录根路径（与 google_login 一致，按原账号邮箱生成独立子目录，方便事后手动打开调试）
    profile_base_dir: str = DEFAULT_PROFILE_BASE_DIR
    db_path: str = str(DEFAULT_DB_PATH)
    screenshot_dir: str = str(DEFAULT_SCREENSHOT_DIR)
    key_prefix: str = "RB"
    site_title: str = "ChatGPT 邮箱自助换绑"
    support_qq: str = "2290583208"
    # 单机同时运行的浏览器上限；去掉会导致多请求同时启动 Chrome 吃爆内存并在同 IP 触发 Cloudflare 封控
    max_concurrent: int = 2
    # 最大排队等待数；去掉会导致堆积过期任务让用户长时间干等且耗尽内存
    max_queued: int = 6
    # 单张卡密允许失败重试的最大次数；去掉会让失效/异常账号无限占用本机浏览器与代理资源
    default_max_attempts: int = 5
    # 等待用户在线补填/重填 2FA 的超时（秒）；去掉会导致用户漏填 2FA 后关闭网页使 Chrome 进程长期挂死
    totp_timeout_sec: float = 180.0
    # 等待用户从新邮箱回填 6 位验证码的超时（秒）；去掉会导致用户关闭网页后 Chrome 进程长期挂死不释放
    email_code_timeout_sec: float = 300.0
    # 单段连续 Cloudflare 人机验证观察上限（秒）；去掉会导致卡死的风控页白白占满 420s 拖垮全站 2 路并发槽位
    cloudflare_timeout_sec: float = 120.0
    # 单次换绑任务硬超时上限（秒）；去掉会因页面卡死导致槽位永久不释放
    task_timeout_sec: float = 420.0
    # 失败调试截图最多保留张数；去掉会导致磁盘日志目录持续膨胀
    max_screenshots: int = 50
    # 首次本地启动数据库无任何卡密时自动生成一张本地测试卡密（生产部署请在 config.local.json 改为 false）
    auto_seed_dev_key: bool = True
    # 存在 tunnel/frpc.toml 与 frpc.exe 时随主服务自动拉起并守护内网穿透（无配置则静默仅本机运行）
    auto_start_tunnel: bool = True
    # 公网访问入口（仅用于隧道就绪时的控制台提示）
    public_url: str = "https://rebind.easyeverything.top"

    def resolve_proxy(self) -> str:
        """显式解析最终传给浏览器的代理地址（"" 表示直连）。"""
        raw = str(self.proxy or "").strip()
        if raw.lower() == "auto":
            return str(get_proxy_url() or "").strip()
        return raw

    def resolve_profile_base_dir(self) -> str:
        """解析分账号持久化目录根路径（跨平台兼容回落到仓库会话目录）。"""
        return str(
            resolve_cross_platform_path(
                self.profile_base_dir,
                DEFAULT_SESSION_ROOT / "chatgpt_accounts",
            )
        )


def _resolve_path(raw: str, fallback: Path) -> str:
    text = str(raw or "").strip()
    if not text:
        return str(fallback)
    p = Path(text)
    if p.is_absolute():
        return str(p)
    return str((REPO_ROOT / p).resolve())


def load_config(config_path: str | Path | None = None) -> RebindConfig:
    """加载 `config.local.json` 并与默认值合并（配置损坏时显式报错，绝不静默吞错）。"""
    path = Path(config_path) if config_path else Path(
        os.environ.get("CHATGPT_REBIND_CONFIG", "").strip() or DEFAULT_CONFIG_PATH
    )
    raw: dict[str, Any] = {}
    if path.is_file():
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError(f"配置文件格式错误（必须为 JSON 对象）: {path}")
        raw = loaded

    defaults = RebindConfig()
    return RebindConfig(
        host=str(raw.get("host", defaults.host)).strip() or defaults.host,
        port=int(raw.get("port", defaults.port)),
        admin_host=str(raw.get("admin_host", defaults.admin_host)).strip() or defaults.admin_host,
        admin_port=int(raw.get("admin_port", defaults.admin_port)),
        proxy=str(raw.get("proxy", defaults.proxy)).strip(),
        headless=bool(raw.get("headless", defaults.headless)),
        profile_base_dir=str(raw.get("profile_base_dir", defaults.profile_base_dir)).strip()
        or defaults.profile_base_dir,
        db_path=_resolve_path(str(raw.get("db_path", "")), DEFAULT_DB_PATH),
        screenshot_dir=_resolve_path(str(raw.get("screenshot_dir", "")), DEFAULT_SCREENSHOT_DIR),
        key_prefix=str(raw.get("key_prefix", defaults.key_prefix)).strip().upper() or defaults.key_prefix,
        site_title=str(raw.get("site_title", defaults.site_title)).strip() or defaults.site_title,
        support_qq=str(raw.get("support_qq", defaults.support_qq)).strip(),
        max_concurrent=max(1, int(raw.get("max_concurrent", defaults.max_concurrent))),
        max_queued=max(0, int(raw.get("max_queued", defaults.max_queued))),
        default_max_attempts=max(1, int(raw.get("default_max_attempts", defaults.default_max_attempts))),
        totp_timeout_sec=max(30.0, float(raw.get("totp_timeout_sec", defaults.totp_timeout_sec))),
        email_code_timeout_sec=max(30.0, float(raw.get("email_code_timeout_sec", defaults.email_code_timeout_sec))),
        cloudflare_timeout_sec=max(30.0, float(raw.get("cloudflare_timeout_sec", defaults.cloudflare_timeout_sec))),
        task_timeout_sec=max(60.0, float(raw.get("task_timeout_sec", defaults.task_timeout_sec))),
        max_screenshots=max(0, int(raw.get("max_screenshots", defaults.max_screenshots))),
        auto_seed_dev_key=bool(raw.get("auto_seed_dev_key", defaults.auto_seed_dev_key)),
        auto_start_tunnel=bool(raw.get("auto_start_tunnel", defaults.auto_start_tunnel)),
        public_url=str(raw.get("public_url", defaults.public_url)).strip() or defaults.public_url,
    )
