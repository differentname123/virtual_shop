# -*- coding: utf-8 -*-
"""一键打开可视化 iPhone 浏览器，方便手动浏览、验证兼容性并登录账号（自动启用仓库代理与会话持久化）。"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Optional, Sequence

if __package__ in (None, ""):
    _ROOT = Path(__file__).resolve().parents[2]
    if str(_ROOT) not in sys.path:
        sys.path.insert(0, str(_ROOT))

from core.config_loader import get_proxy_url
from tools.ios_webkit.runner import (
    VALID_ENGINES,
    check_proxy_reachable,
    default_session_dir_for_engine,
    open_interactive_browser,
)

# ===================== 快速切换方案（注释掉一个，保留另一个） =====================
# 方案 1（当前启用）：本机正版 Chrome + CDP 模拟 iPhone 15（自带原生地址栏/标签页，登 Google/YouTube 更稳）
DEFAULT_ENGINE = "chrome"

# 方案 2（备选）：Windows 版 Playwright WebKit 内核模拟 iPhone 15（真 WebKit 渲染内核，但窗口无原生地址栏）
# DEFAULT_ENGINE = "webkit"

# 启动时默认打开的网址（方案 1 留空即可在地址栏自己输入；若切换到方案 2 webkit，建议取消注释并填写目标网址）
DEFAULT_URL: Optional[str] = None
# DEFAULT_URL = "https://accounts.google.com"
# ==============================================================================


def _resolve_proxy(
    proxy_arg: Optional[str],
    use_proxy: bool = False,
    no_proxy: bool = False,
) -> Optional[str]:
    if proxy_arg and no_proxy:
        raise ValueError("--proxy 与 --no-proxy 不能同时指定")
    if use_proxy and no_proxy:
        raise ValueError("--use-proxy 与 --no-proxy 不能同时指定")
    if proxy_arg and use_proxy:
        raise ValueError("--proxy 与 --use-proxy 不能同时指定")
    if proxy_arg:
        return proxy_arg
    if no_proxy:
        return None
    configured = get_proxy_url(default=None)
    if use_proxy and not configured:
        raise ValueError("未配置代理地址（settings.PROXY_URL / VIRTUAL_SHOP_PROXY 为空），请改用 --proxy 显式传入")
    return configured


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python tools/ios_webkit/open_browser.py",
        description="打开模拟 iPhone 的可视浏览器窗口，供手动查看网页及登录账号（自动启用代理并保存登录态）。",
    )
    parser.add_argument("url", nargs="?", default=DEFAULT_URL, help="可选：启动后直接打开的网址（不填则打开空白浏览器自行输入）")
    parser.add_argument(
        "--engine",
        choices=VALID_ENGINES,
        default=DEFAULT_ENGINE,
        help="浏览器内核：chrome（默认，本机 Chrome 反检测 iPhone 模式，带原生地址栏）或 webkit",
    )
    parser.add_argument("--device", default="iPhone 15", help="模拟机型预设，默认 'iPhone 15'")
    parser.add_argument("--proxy", help="可选：显式指定代理地址，例如 http://127.0.0.1:7890")
    parser.add_argument("--use-proxy", action="store_true", help="显式强制使用仓库配置的代理地址（默认已自动启用）")
    parser.add_argument("--no-proxy", action="store_true", help="禁用代理，改为直连访问")
    parser.add_argument("--ignore-https-errors", action="store_true", help="忽略 HTTPS 证书校验错误")
    parser.add_argument("--raw-env", action="store_true", help="关闭 iOS 环境一致性加固，使用 Playwright 原始预设")
    parser.add_argument(
        "--profile-dir",
        default=None,
        help="可选：自定义会话保存目录（默认按内核分目录存放在 browser_sessions/）",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        proxy = _resolve_proxy(args.proxy, use_proxy=args.use_proxy, no_proxy=args.no_proxy)
    except ValueError as exc:
        print(f"参数错误: {exc}", file=sys.stderr)
        return 2

    reachable, proxy_msg = check_proxy_reachable(proxy)
    profile_dir = str(
        Path(args.profile_dir or default_session_dir_for_engine(args.engine)).expanduser().resolve()
    )
    print(f"正在打开模拟 iPhone 浏览器（内核: {args.engine}, 机型: {args.device}）...")
    print(f"网络模式: {proxy_msg}")
    if proxy and not reachable:
        print("警告: 代理端口当前不可达，Google/YouTube 等海外站点可能会打不开，请先确认代理软件已启动。", file=sys.stderr)
    print(f"会话保存目录: {profile_dir}")
    print("提示: 直接在浏览器地址栏输入网址访问并登录；直接关闭浏览器窗口即可自动保存所有登录态。")

    try:
        info = open_interactive_browser(
            args.url,
            device=args.device,
            engine=args.engine,
            harden_ios_env=not args.raw_env,
            user_data_dir=profile_dir,
            proxy=proxy,
            ignore_https_errors=args.ignore_https_errors,
            headless=False,
        )
        print(f"浏览器已退出，登录态已保存至: {info['user_data_dir']}")
        return 0
    except KeyboardInterrupt:
        print("\n已中断退出，当前浏览器会话已保存。")
        return 0
    except Exception as exc:
        print(f"打开浏览器失败: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
