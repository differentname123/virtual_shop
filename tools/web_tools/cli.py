# -*- coding: utf-8 -*-
"""可拔插 Web 工具管理与启停 CLI：python -m tools.web_tools.cli <list|enable|disable|scaffold|uninstall|serve>"""
from __future__ import annotations

import argparse
import sys
import threading
import webbrowser
from typing import Optional, Sequence

import uvicorn

from tools.web_tools.app import create_app
from tools.web_tools.registry import (
    ToolRegistry,
    scaffold_plugin,
    set_tool_enabled,
    uninstall_plugin,
)


def _cmd_list(args: argparse.Namespace) -> int:
    registry = ToolRegistry(plugins_dir=args.plugins_dir, zone=args.zone)
    plugins = registry.all_plugins()
    print(f"Plugins Dir: {registry.plugins_dir}")
    print(f"Active Zone: {registry.zone}")
    print("-" * 88)
    print(f"{'SLUG':<24} {'ZONE':<14} {'STATUS':<10} {'CATEGORY':<12} {'TITLE'}")
    print("-" * 88)
    for plugin in plugins:
        m = plugin.manifest
        zone_ok = registry.is_allowed_in_zone(plugin)
        enabled = registry.is_enabled(plugin)
        status = "enabled" if enabled else ("zone_hidden" if not zone_ok else "disabled")
        print(f"{m.slug:<24} {m.compliance_zone:<14} {status:<10} {m.category:<12} {m.title}")
    errors = registry.load_errors
    if errors:
        print("\n[!] 加载失败的插件：")
        for name, err in errors.items():
            print(f"  - {name}: {err}")
    return 0


def _cmd_toggle(slug: str, enabled: bool) -> int:
    try:
        cfg_path = set_tool_enabled(slug, enabled)
    except ValueError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1
    state = "已启用" if enabled else "已停用"
    print(f"[web_tools] 工具 {slug} {state}（写入 {cfg_path}，热重载无需重启）")
    return 0


def _cmd_scaffold(args: argparse.Namespace) -> int:
    try:
        created = scaffold_plugin(
            args.slug,
            plugins_dir=args.plugins_dir,
            title=args.title,
            title_en=args.title_en,
            zone=args.zone,
        )
    except Exception as exc:
        print(f"[error] 创建失败: {exc}", file=sys.stderr)
        return 1
    print(f"[web_tools] 新工具脚手架已生成：{created}")
    print(f"[web_tools] 立即访问：/t/{args.slug}（编辑 view.html 和 plugin.json 即可上线）")
    return 0


def _cmd_uninstall(args: argparse.Namespace) -> int:
    try:
        res = uninstall_plugin(args.slug, plugins_dir=args.plugins_dir, purge=args.purge)
    except Exception as exc:
        print(f"[error] 卸载失败: {exc}", file=sys.stderr)
        return 1
    print(f"[web_tools] 工具 {res['slug']} 已停用（{res['config_path']}）")
    if res["purged_dir"]:
        print(f"[web_tools] 已删除插件目录：{res['purged_dir']}")
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    only = [s.strip() for s in args.only.split(",") if s.strip()] if args.only else None
    exclude = [s.strip() for s in args.exclude.split(",") if s.strip()] if args.exclude else None
    app = create_app(
        plugins_dir=args.plugins_dir,
        zone=args.zone,
        only=only,
        exclude=exclude,
    )
    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::", "") else args.host
    if args.open:
        open_url = f"http://{display_host}:{args.port}/"
        timer = threading.Timer(0.8, webbrowser.open, args=(open_url,))
        timer.daemon = True
        timer.start()
    print(f"[web_tools] 服务启动（点击访问）：http://{display_host}:{args.port} (zone={args.zone})")
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tools.web_tools.cli", description="可拔插在线工具箱管理工具")
    parser.add_argument("--plugins-dir", default=None, help="覆写 plugins 目录路径")
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="列出全部已发现工具与状态")
    p_list.add_argument("--zone", default="all", choices=("all", "compliant", "isolated_grey"))

    p_en = sub.add_parser("enable", help="启用指定工具")
    p_en.add_argument("slug", help="工具 slug")

    p_dis = sub.add_parser("disable", help="停用（热下线）指定工具")
    p_dis.add_argument("slug", help="工具 slug")

    p_scaf = sub.add_parser("scaffold", help="一键创建新工具插件目录")
    p_scaf.add_argument("slug", help="新工具 slug（小写字母/数字/连字符）")
    p_scaf.add_argument("--title", default="", help="中文标题")
    p_scaf.add_argument("--title-en", default="", help="英文标题")
    p_scaf.add_argument("--zone", default="compliant", choices=("compliant", "isolated_grey"))

    p_un = sub.add_parser("uninstall", help="卸载指定工具（默认软停用，--purge 同时删目录）")
    p_un.add_argument("slug", help="工具 slug")
    p_un.add_argument("--purge", action="store_true", help="物理删除插件目录")

    p_srv = sub.add_parser("serve", help="启动工具箱 Web 服务")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8890)
    p_srv.add_argument("--zone", default="all", choices=("all", "compliant", "isolated_grey"))
    p_srv.add_argument("--only", default="", help="仅挂载逗号分隔的 slug")
    p_srv.add_argument("--exclude", default="", help="排除逗号分隔的 slug")
    p_srv.add_argument("--open", action="store_true", help="启动后自动打开浏览器进入总启动台")
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "list":
        return _cmd_list(args)
    if args.command == "enable":
        return _cmd_toggle(args.slug, True)
    if args.command == "disable":
        return _cmd_toggle(args.slug, False)
    if args.command == "scaffold":
        return _cmd_scaffold(args)
    if args.command == "uninstall":
        return _cmd_uninstall(args)
    if args.command == "serve":
        return _cmd_serve(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
