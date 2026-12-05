# -*- coding: utf-8 -*-
"""tools.ios_webkit 命令行入口。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Optional, Sequence

if __package__ in (None, ""):
    _ROOT = Path(__file__).resolve().parents[2]
    if str(_ROOT) not in sys.path:
        sys.path.insert(0, str(_ROOT))

from core.config_loader import get_proxy_url
from tools.ios_webkit.open_browser import DEFAULT_ENGINE
from tools.ios_webkit.runner import (
    IOSClickConfig,
    VALID_ENGINES,
    default_session_dir_for_engine,
    list_iphone_devices,
    run_ios_visit_and_click,
    run_self_test,
)


def _resolve_cli_proxy(proxy_arg: Optional[str], use_proxy: bool) -> Optional[str]:
    if proxy_arg and use_proxy:
        raise ValueError("--proxy 与 --use-proxy 不能同时指定")
    if proxy_arg:
        return proxy_arg
    if not use_proxy:
        return None
    val = get_proxy_url(default=None)
    if not val:
        raise ValueError("未配置代理地址（settings.PROXY_URL / VIRTUAL_SHOP_PROXY 为空），请改用 --proxy 显式传入")
    return val


def _parse_coords(raw: Optional[str]) -> Optional[tuple[float, float]]:
    if raw is None:
        return None
    parts = [p.strip() for p in raw.split(",")]
    if len(parts) != 2:
        raise ValueError(f"--coords 格式必须为 'x,y'，当前为: {raw!r}")
    return (float(parts[0]), float(parts[1]))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m tools.ios_webkit",
        description="Windows 下使用 Playwright WebKit 模拟 iPhone 访问网页并执行点击。",
    )
    parser.add_argument("--url", help="目标 http/https 网址")
    parser.add_argument("--selector", help="要点击的元素 CSS/Playwright 选择器")
    parser.add_argument("--text", help="按可见文本定位要点击的元素")
    parser.add_argument("--role", help="按 ARIA 角色定位元素（如 button / link）")
    parser.add_argument("--role-name", help="配合 --role 使用的可访问名称")
    parser.add_argument("--coords", help="按屏幕坐标点击，格式为 'x,y'")
    parser.add_argument("--probe-only", action="store_true", help="仅打开网页并探测 iOS 环境指纹，不执行点击")
    parser.add_argument("--action", choices=("tap", "click"), default="tap", help="点击动作类型，默认 tap")
    parser.add_argument("--device", default="iPhone 15", help="Playwright 设备预设名称，默认 'iPhone 15'")
    parser.add_argument(
        "--engine",
        choices=VALID_ENGINES,
        default=DEFAULT_ENGINE,
        help="浏览器内核：chrome（默认，Patchright 本机 Chrome iPhone 模式）或 webkit",
    )
    parser.add_argument("--raw-env", action="store_true", help="关闭 iOS 环境一致性加固，使用 Playwright 原始预设")
    parser.add_argument("--user-agent", help="覆盖预设 User-Agent")
    parser.add_argument("--locale", default="zh-CN", help="浏览器语言区域，默认 zh-CN")
    parser.add_argument("--timezone", default="Asia/Shanghai", help="时区 ID，默认 Asia/Shanghai")
    parser.add_argument("--proxy", help="代理地址，例如 http://127.0.0.1:7890")
    parser.add_argument("--use-proxy", action="store_true", help="使用仓库 settings.py 中配置的代理地址")
    parser.add_argument("--user-data-dir", help="持久化用户目录路径（跨次保留 Cookie/登录态）")
    parser.add_argument(
        "--use-saved-session",
        action="store_true",
        help="复用 open_browser.py 默认保存的登录会话目录（与 --user-data-dir 互斥）",
    )
    parser.add_argument("--headed", action="store_true", help="弹出可见浏览器窗口（默认无头运行）")
    parser.add_argument("--timeout-ms", type=int, default=30000, help="超时时间（毫秒），默认 30000")
    parser.add_argument("--pre-click-wait-ms", type=int, default=0, help="点击前额外等待（毫秒）")
    parser.add_argument("--post-click-wait-ms", type=int, default=1500, help="点击后等待（毫秒），默认 1500")
    parser.add_argument(
        "--wait-until",
        choices=("load", "domcontentloaded", "networkidle", "commit"),
        default="domcontentloaded",
        help="页面跳转等待阶段，默认 domcontentloaded",
    )
    parser.add_argument("--exact-text", action="store_true", help="配合 --text 使用精确文本匹配")
    parser.add_argument("--match-index", type=int, default=0, help="匹配多个元素时选择第几个（从 0 开始）")
    parser.add_argument("--expect-navigation", action="store_true", help="点击后等待页面发生跳转")
    parser.add_argument("--ignore-https-errors", action="store_true", help="忽略 HTTPS 证书错误")
    parser.add_argument("--screenshot", help="点击后截图保存路径（PNG）")
    parser.add_argument("--before-screenshot", help="点击前截图保存路径（PNG）")
    parser.add_argument("--json", action="store_true", dest="as_json", help="以 JSON 格式输出结果")
    parser.add_argument("--list-devices", action="store_true", help="列出全部可用的 iPhone 设备预设")
    parser.add_argument("--self-test", action="store_true", help="运行本地自检（真实 WebKit 模拟 iPhone 访问并点击）")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list_devices:
        devices = list_iphone_devices()
        if args.as_json:
            print(json.dumps({"devices": devices}, ensure_ascii=False, indent=2))
        else:
            for d in devices:
                print(d)
        return 0

    if args.self_test:
        report = run_self_test(
            device=args.device,
            engine=args.engine,
            headless=not args.headed,
            screenshot_path=args.screenshot,
        )
        if args.as_json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            res = report["result"]
            print(f"verified={report['verified']} ok={res['ok']} final_url={res['final_url']}")
            print(f"env={json.dumps(res['env_fingerprint'], ensure_ascii=False)}")
        return 0 if report.get("verified") else 1

    if not args.url:
        parser.error("必须提供 --url，或使用 --list-devices / --self-test")

    try:
        if args.use_saved_session and args.user_data_dir:
            raise ValueError("--use-saved-session 与 --user-data-dir 不能同时指定")
        proxy = _resolve_cli_proxy(args.proxy, args.use_proxy)
        user_data_dir = (
            str(default_session_dir_for_engine(args.engine))
            if args.use_saved_session
            else args.user_data_dir
        )
        coords = _parse_coords(args.coords)
        cfg = IOSClickConfig(
            url=args.url,
            selector=args.selector,
            text=args.text,
            role=args.role,
            role_name=args.role_name,
            coords=coords,
            exact_text=args.exact_text,
            match_index=args.match_index,
            probe_only=args.probe_only,
            action=args.action,
            device=args.device,
            engine=args.engine,
            harden_ios_env=not args.raw_env,
            user_agent=args.user_agent,
            locale=args.locale,
            timezone_id=args.timezone,
            headless=not args.headed,
            proxy=proxy,
            user_data_dir=user_data_dir,
            wait_until=args.wait_until,
            timeout_ms=args.timeout_ms,
            pre_click_wait_ms=args.pre_click_wait_ms,
            post_click_wait_ms=args.post_click_wait_ms,
            expect_navigation=args.expect_navigation,
            screenshot_path=args.screenshot,
            before_screenshot_path=args.before_screenshot,
            ignore_https_errors=args.ignore_https_errors,
        )
        cfg.validate()
    except ValueError as exc:
        if args.as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"参数错误: {exc}", file=sys.stderr)
        return 2

    result = run_ios_visit_and_click(cfg)
    if args.as_json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(
            f"ok={result.ok} clicked={result.clicked} status={result.http_status} "
            f"final_url={result.final_url} elapsed_ms={result.elapsed_ms}"
        )
        if result.error:
            print(f"error={result.error}", file=sys.stderr)
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
