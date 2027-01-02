# -*- coding: utf-8 -*-
"""下游收款平台多账号驱动注册表与隔离会话工厂（SSOT，对称于 fulfillment/adapters/__init__.py）。"""
from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from core.paths import PROJECT_ROOT

from channels.base import ChannelClient, create_pooled_chrome_transport
from channels.faka_16688_merchant import Faka16688MerchantChannel
from channels.ldxp_merchant import LdxpMerchantChannel
from channels.schema import ChannelValidationError, normalize_channel_platform

_SAFE_ACCOUNT_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")

CHANNEL_PLATFORM_SPECS: dict[str, dict[str, Any]] = {
    "faka_16688": {
        "platform": "faka_16688",
        "label": "16688 卡网",
        "short_label": "16688",
        "default_base_url": "https://www.16688.com.cn",
        "default_profile_name": "faka_16688_merchant",
        "login_tip": "弹出独立浏览器后完成 16688 商家后台登录，看到仪表盘即可关闭窗口自动回写该账号凭证。",
        "capabilities": [
            "verify_auth",
            "list_goods",
            "set_goods_status",
            "add_cards",
            "wallet_overview",
            "list_orders",
            "list_complaints",
            "supply_search",
            "supply_dock",
            "interactive_login",
            "headless_refresh",
        ],
        "credential_fields": [
            {"key": "token", "label": "Merchant-Token（可选，通常由网页登录自动抓取）", "secret": True},
            {"key": "cookie", "label": "Cookie（可选）", "secret": True},
            {"key": "device_key", "label": "Device-Key（可选）", "secret": False},
            {"key": "visitor_key", "label": "Visitor-Key（可选）", "secret": False},
        ],
    },
    "ldxp": {
        "platform": "ldxp",
        "label": "链动小铺 (wzyp.cn)",
        "short_label": "链动小铺",
        "default_base_url": "https://wzyp.cn",
        "default_profile_name": "ldxp_merchant",
        "login_tip": "弹出独立浏览器后完成链动小铺商家登录，进入商户后台即可关闭窗口自动回写该账号凭证。",
        "capabilities": [
            "verify_auth",
            "list_goods",
            "set_goods_status",
            "add_cards",
            "wallet_overview",
            "list_orders",
            "list_complaints",
            "supply_search",
            "supply_dock",
            "interactive_login",
            "headless_refresh",
        ],
        "credential_fields": [
            {"key": "token", "label": "Merchant-Token / auth-token（可选，通常由网页登录自动抓取）", "secret": True},
            {"key": "cookie", "label": "Cookie（可选）", "secret": True},
        ],
    },
}


def list_supported_channel_platforms() -> list[dict[str, Any]]:
    """返回所有已适配下游收款平台的元数据，供前端动态渲染新增账号表单。"""
    return [dict(v) for v in CHANNEL_PLATFORM_SPECS.values()]


def detect_channel_platform_from_url(url: str) -> str:
    """根据商品收款链接识别所属下游收款平台。"""
    low = str(url or "").strip().lower()
    if "16688.com.cn" in low:
        return "faka_16688"
    if "wzyp.cn" in low or "ldxp.cn" in low:
        return "ldxp"
    return "external" if low.startswith(("http://", "https://")) else ""


def sanitize_account_id(raw_id: str) -> str:
    """规范化账号标识（仅允许字母/数字/下划线/短横线，最长 48 字符）。"""
    cleaned = _SAFE_ACCOUNT_ID_RE.sub("_", str(raw_id or "").strip()).strip("_")
    return cleaned[:48]


def resolve_account_profile_dir(account_id: str, account_cfg: Mapping[str, Any]) -> Path:
    """
    为指定收款账号解析独立的持久化浏览器会话目录：
    - 优先使用该账号显式配置的 profile_dir；
    - 既有默认账号沿用既有目录以兼容旧工具；
    - 所有新建多账号强制分配独立子目录 `browser_sessions/ch_<account_id>`，彻底杜绝多号互相挤下线。
    """
    raw_dir = str(account_cfg.get("profile_dir") or "").strip()
    if raw_dir:
        p = Path(raw_dir).expanduser()
        return p if p.is_absolute() else (PROJECT_ROOT / p).resolve()

    aid = str(account_id or "").strip()
    if aid == "default_16688":
        return PROJECT_ROOT / "browser_sessions" / "faka_16688_merchant"
    if aid == "default_ldxp":
        return PROJECT_ROOT / "browser_sessions" / "ldxp_merchant"

    safe = sanitize_account_id(aid) or "unnamed"
    return PROJECT_ROOT / "browser_sessions" / f"ch_{safe}"


def create_channel_client_for_account(
    account_id: str,
    account_cfg: Mapping[str, Any],
    *,
    use_proxy: bool = False,
    http_client: Optional[Any] = None,
) -> ChannelClient:
    """
    按账号配置构造完全隔离的下游收款客户端：
    - 所有凭证与路径参数均显式传非 None 字符串（缺失传 ""），从源头切断隐式回落旧单例配置导致的串号风险；
    - 强制 auto_refresh_auth=False，避免底层冻结底座静默写回旧单例配置。
    """
    plat = normalize_channel_platform(str(account_cfg.get("platform") or ""))
    spec = CHANNEL_PLATFORM_SPECS[plat]
    base_url = str(account_cfg.get("base_url") or spec["default_base_url"]).strip().rstrip("/") or spec["default_base_url"]
    pdir = str(resolve_account_profile_dir(account_id, account_cfg))
    # 遵循 AGENTS.md §八：同账号复用进程级长连接 Chrome TLS 会话池，严格按 account_id 隔离 CookieJar 并支持按平台独立代理
    acct_proxy = account_cfg.get("proxy_url") if "proxy_url" in account_cfg else None
    effective_client = (
        http_client
        if http_client is not None
        else create_pooled_chrome_transport(
            pool_key=f"acct:{account_id}",
            platform=plat,
            proxy_url=acct_proxy,
        )
    )

    if plat == "faka_16688":
        return Faka16688MerchantChannel(
            token=str(account_cfg.get("token") or ""),
            cookie=str(account_cfg.get("cookie") or ""),
            device_key=str(account_cfg.get("device_key") or ""),
            visitor_key=str(account_cfg.get("visitor_key") or ""),
            base_url=base_url,
            profile_dir=pdir,
            http_client=effective_client,
            use_proxy=use_proxy,
            auto_refresh_auth=False,
        )
    if plat == "ldxp":
        return LdxpMerchantChannel(
            token=str(account_cfg.get("token") or ""),
            cookie=str(account_cfg.get("cookie") or ""),
            base_url=base_url,
            profile_dir=pdir,
            http_client=effective_client,
            use_proxy=use_proxy,
            auto_refresh_auth=False,
        )
    raise ChannelValidationError(f"暂未实现平台 {plat!r} 的多账号客户端构造")


def extract_account_credentials_headless(
    account_id: str,
    account_cfg: Mapping[str, Any],
    *,
    verify: bool = True,
    use_proxy: bool = False,
) -> dict[str, Any]:
    """
    从该账号专属的持久化浏览器目录中无头提取最新凭证（严禁写回旧单例配置）。
    返回字典含原始凭证字段（供上层写入 fulfillment.channel_accounts.<account_id>），对外输出前必须脱敏。
    """
    plat = normalize_channel_platform(str(account_cfg.get("platform") or ""))
    spec = CHANNEL_PLATFORM_SPECS[plat]
    base_url = str(account_cfg.get("base_url") or spec["default_base_url"]).strip().rstrip("/") or spec["default_base_url"]
    pdir = resolve_account_profile_dir(account_id, account_cfg)

    if plat == "faka_16688":
        from supply.faka_16688 import extract_faka_16688_credentials_headless

        res = extract_faka_16688_credentials_headless(
            profile_dir=pdir,
            base_url=base_url,
            save_to_config=False,
            verify=verify,
            use_proxy=use_proxy,
        )
        return {
            "ok": bool(res.get("ok")),
            "status": str(res.get("status") or ""),
            "error": str(res.get("error") or ""),
            "profile_dir": str(pdir),
            "merchant_id": str(res.get("merchant_no") or ""),
            "masked_token": str(res.get("masked_token") or ""),
            "credentials": {
                "token": str(res.get("token") or ""),
                "cookie": str(res.get("cookie") or ""),
                "device_key": str(res.get("device_key") or ""),
                "visitor_key": str(res.get("visitor_key") or ""),
                "profile_dir": str(pdir),
            }
            if res.get("ok")
            else {},
        }

    if plat == "ldxp":
        from supply.ldxp_square import extract_ldxp_credentials_headless

        res = extract_ldxp_credentials_headless(
            profile_dir=pdir,
            base_url=base_url,
            save_to_config=False,
            verify=verify,
            use_proxy=use_proxy,
        )
        return {
            "ok": bool(res.get("ok")),
            "status": str(res.get("status") or ""),
            "error": str(res.get("error") or ""),
            "profile_dir": str(pdir),
            "merchant_id": str(res.get("sample_merchant") or ""),
            "masked_token": str(res.get("masked_token") or ""),
            "credentials": {
                "token": str(res.get("token") or ""),
                "cookie": str(res.get("cookie") or ""),
                "profile_dir": str(pdir),
            }
            if res.get("ok")
            else {},
        }

    raise ChannelValidationError(f"平台 {plat!r} 暂不支持无头凭证刷新")


def run_account_interactive_login(
    account_id: str,
    account_cfg: Mapping[str, Any],
    *,
    timeout_seconds: int = 300,
    use_proxy: bool = False,
    status_cb: Optional[Callable[[dict[str, Any]], None]] = None,
    stop_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    """
    弹出该账号专属独立浏览器窗口完成人工登录/扫码续签，关窗后自动从该隔离目录抽取并验活凭证。
    全程 save_to_config=False，绝不覆盖旧单例或其他账号的凭证。
    """
    plat = normalize_channel_platform(str(account_cfg.get("platform") or ""))
    spec = CHANNEL_PLATFORM_SPECS[plat]
    base_url = str(account_cfg.get("base_url") or spec["default_base_url"]).strip().rstrip("/") or spec["default_base_url"]
    pdir = resolve_account_profile_dir(account_id, account_cfg)

    def _emit(info: dict[str, Any]) -> None:
        if status_cb is not None:
            try:
                status_cb(dict(info))
            except Exception:
                pass

    if plat == "faka_16688":
        from supply.faka_16688 import interactive_login_faka_16688

        login_res = interactive_login_faka_16688(
            profile_dir=pdir,
            base_url=base_url,
            timeout_seconds=timeout_seconds,
            save_to_config=False,
            verify=False,
            use_proxy=use_proxy,
            status_cb=_emit,
            stop_event=stop_event,
        )
    elif plat == "ldxp":
        from supply.ldxp_square import interactive_login_ldxp

        login_res = interactive_login_ldxp(
            profile_dir=pdir,
            base_url=base_url,
            timeout_seconds=timeout_seconds,
            save_to_config=False,
            verify=False,
            use_proxy=use_proxy,
            status_cb=_emit,
            stop_event=stop_event,
        )
    else:
        raise ChannelValidationError(f"平台 {plat!r} 暂不支持网页交互登录")

    if not login_res.get("ok"):
        return {
            "ok": False,
            "status": str(login_res.get("status") or "login_failed"),
            "error": str(login_res.get("error") or "未检测到有效登录，请登录后再关闭浏览器窗口"),
            "profile_dir": str(pdir),
            "merchant_id": "",
            "masked_token": str(login_res.get("masked_token") or ""),
            "credentials": {},
        }

    _emit({
        "phase": "verifying",
        "token_captured": True,
        "profile_dir": str(pdir),
        "message": "浏览器已关闭，正在从隔离目录读取并校验该账号凭证…",
    })
    extracted = extract_account_credentials_headless(
        account_id,
        {**dict(account_cfg), "profile_dir": str(pdir), "base_url": base_url},
        verify=True,
        use_proxy=use_proxy,
    )
    if not extracted.get("ok"):
        err_msg = str(extracted.get("error") or "读取隔离目录凭证失败")
        return {
            "ok": False,
            "status": str(extracted.get("status") or "extract_failed"),
            "error": f"{err_msg}（若遇无头风控拦截，可直接在该账号「备注/凭证」中手动粘贴 Token）",
            "profile_dir": str(pdir),
            "merchant_id": "",
            "masked_token": str(extracted.get("masked_token") or login_res.get("masked_token") or ""),
            "credentials": {},
        }

    return extracted
