# -*- coding: utf-8 -*-
"""可拔插 Web 工具自动发现、热重载、config.local.json/env 启停与合规域物理隔离注册表。"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
from pathlib import Path
from typing import Any, Iterable, Optional

from core.config_loader import get_config, load_config_dict, resolve_config_path
from core.runtime_io import atomic_write_json
from tools.web_tools.schema import (
    SLUG_RE,
    ComplianceZone,
    ToolBridge,
    ToolFAQItem,
    ToolGuideItem,
    ToolManifest,
    ToolPlugin,
    ToolSEO,
    is_safe_href,
)

logger = logging.getLogger(__name__)

DEFAULT_PLUGINS_DIR = Path(__file__).resolve().parent / "plugins"
_ENV_BOOL_TRUE = frozenset({"1", "true", "yes", "on"})
_ENV_BOOL_FALSE = frozenset({"0", "false", "no", "off"})


def _parse_bool_env(val: str) -> Optional[bool]:
    cleaned = val.strip().lower()
    if cleaned in _ENV_BOOL_TRUE:
        return True
    if cleaned in _ENV_BOOL_FALSE:
        return False
    return None


def resolve_plugins_dir(explicit: Optional[Path | str] = None) -> Path:
    """按显式参数 -> VIRTUAL_SHOP_WEB_TOOLS_DIR -> 默认 plugins 目录解析。"""
    if explicit is not None:
        return Path(explicit).expanduser().resolve()
    env_dir = os.environ.get("VIRTUAL_SHOP_WEB_TOOLS_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    return DEFAULT_PLUGINS_DIR


def resolve_active_zone(explicit: Optional[str] = None) -> str:
    """解析当前部署进程的合规隔离域：all / compliant / isolated_grey。"""
    raw = (explicit if explicit is not None else os.environ.get("VIRTUAL_SHOP_WEB_TOOLS_ZONE", "all")).strip().lower()
    if raw in ("all", "compliant", "isolated_grey"):
        return raw
    raise ValueError(f"非法合规域配置: {raw!r}（仅支持 all / compliant / isolated_grey）")


def resolve_group_label(plugin: ToolPlugin, *, lang: str = "zh") -> str:
    """解析工具在总启动台中的所属场景板块名（缺省自动退回 category）。"""
    m = plugin.manifest
    if lang == "en":
        return (m.group_en or m.category_en or m.group or m.category).strip() or "Utilities"
    return (m.group or m.category or m.group_en or m.category_en).strip() or "通用工具"


class ToolRegistry:
    """
    基于目录自动扫描的真·可拔插工具注册中心：
    - 放入 plugins/<slug>/（含 plugin.json + view.html）即自动上线，无需改中心代码；
    - 删除目录或通过 config.local.json / env 置 enabled=false 即刻下线（支持 mtime 自动热更新）；
    - 支持按 compliance_zone（compliant / isolated_grey / all）物理隔离。
    """

    def __init__(
        self,
        plugins_dir: Optional[Path | str] = None,
        *,
        zone: Optional[str] = None,
        only: Optional[Iterable[str]] = None,
        exclude: Optional[Iterable[str]] = None,
    ) -> None:
        self.plugins_dir = resolve_plugins_dir(plugins_dir)
        self.zone = resolve_active_zone(zone)
        self.only_slugs = {s.strip() for s in only if s and s.strip()} if only else None
        self.exclude_slugs = {s.strip() for s in exclude if s and s.strip()} if exclude else set()
        self._lock = threading.Lock()
        self._dir_sig: Optional[tuple[tuple[str, int, int], ...]] = None
        self._plugins: dict[str, ToolPlugin] = {}
        self._load_errors: dict[str, str] = {}

    def _compute_dir_signature(self) -> tuple[tuple[str, int, int], ...]:
        if not self.plugins_dir.exists() or not self.plugins_dir.is_dir():
            return ()
        entries: list[tuple[str, int, int]] = []
        for child in sorted(self.plugins_dir.iterdir(), key=lambda p: p.name):
            if not child.is_dir() or child.name.startswith((".", "_")):
                continue
            manifest_path = child / "plugin.json"
            view_path = child / "view.html"
            m_mtime = manifest_path.stat().st_mtime_ns if manifest_path.exists() else -1
            v_mtime = view_path.stat().st_mtime_ns if view_path.exists() else -1
            entries.append((child.name, m_mtime, v_mtime))
        return tuple(entries)

    def refresh(self, *, force: bool = False) -> None:
        """检测目录及文件 mtime 变化并自动热刷新已加载插件（单插件损坏不影响其他插件）。"""
        with self._lock:
            sig = self._compute_dir_signature()
            if not force and self._dir_sig == sig:
                return

            loaded: dict[str, ToolPlugin] = {}
            errors: dict[str, str] = {}
            if self.plugins_dir.exists() and self.plugins_dir.is_dir():
                for child in sorted(self.plugins_dir.iterdir(), key=lambda p: p.name):
                    if not child.is_dir() or child.name.startswith((".", "_")):
                        continue
                    manifest_path = child / "plugin.json"
                    view_path = child / "view.html"
                    if not manifest_path.exists():
                        errors[child.name] = "缺少 plugin.json"
                        continue
                    if not view_path.exists():
                        errors[child.name] = "缺少 view.html"
                        continue
                    try:
                        raw_json = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
                        manifest = ToolManifest.model_validate(raw_json)
                        if manifest.slug != child.name:
                            raise ValueError(
                                f"目录名 {child.name!r} 与 plugin.json 中 slug {manifest.slug!r} 不一致"
                            )
                        assets_dir = child / "assets"
                        loaded[manifest.slug] = ToolPlugin(
                            manifest=manifest,
                            plugin_dir=child,
                            view_path=view_path,
                            assets_dir=assets_dir if assets_dir.is_dir() else None,
                        )
                    except Exception as exc:
                        logger.warning("跳过损坏工具插件 %s: %s", child.name, exc)
                        errors[child.name] = str(exc)

            self._plugins = loaded
            self._load_errors = errors
            self._dir_sig = sig

    @property
    def load_errors(self) -> dict[str, str]:
        self.refresh()
        return dict(self._load_errors)

    def all_plugins(self) -> list[ToolPlugin]:
        self.refresh()
        return sorted(
            self._plugins.values(),
            key=lambda p: (p.manifest.order, p.manifest.slug),
        )

    def tool_config(self, plugin: ToolPlugin) -> dict[str, Any]:
        """读取 config.local.json['web_tools']['tools'][slug] 与环境变量覆写。"""
        wt_cfg = get_config("web_tools", {})
        tools_map = wt_cfg.get("tools", {}) if isinstance(wt_cfg, dict) else {}
        raw = tools_map.get(plugin.slug, {}) if isinstance(tools_map, dict) else {}
        cfg: dict[str, Any] = dict(raw) if isinstance(raw, dict) else {}

        env_prefix = f"VIRTUAL_SHOP_TOOL_{plugin.slug.upper().replace('-', '_')}_"
        for key, val in os.environ.items():
            if not key.startswith(env_prefix):
                continue
            field = key[len(env_prefix) :].lower()
            if field == "enabled":
                parsed = _parse_bool_env(val)
                if parsed is not None:
                    cfg["enabled"] = parsed
            elif val.strip():
                cfg[field] = val.strip()

        if "enabled" not in cfg:
            cfg["enabled"] = plugin.manifest.default_enabled
        else:
            cfg["enabled"] = bool(cfg["enabled"])
        return cfg

    def is_allowed_in_zone(self, plugin: ToolPlugin) -> bool:
        if self.only_slugs is not None and plugin.slug not in self.only_slugs:
            return False
        if plugin.slug in self.exclude_slugs:
            return False
        if self.zone == "all":
            return True
        return plugin.manifest.compliance_zone == self.zone

    def is_enabled(self, plugin: ToolPlugin) -> bool:
        return self.is_allowed_in_zone(plugin) and bool(self.tool_config(plugin).get("enabled", True))

    def list_plugins(
        self,
        *,
        include_disabled: bool = False,
        category: Optional[str] = None,
        group: Optional[str] = None,
        q: Optional[str] = None,
        lang: str = "zh",
    ) -> list[ToolPlugin]:
        cat_filter = (category or "").strip()
        grp_filter = (group or "").strip()
        tokens = [t.lower() for t in (q or "").strip()[:100].split() if t][:5]
        result: list[ToolPlugin] = []

        for plugin in self.all_plugins():
            if not self.is_allowed_in_zone(plugin):
                continue
            if not include_disabled and not self.is_enabled(plugin):
                continue
            m = plugin.manifest
            if cat_filter:
                if lang == "en":
                    if m.category_en != cat_filter and m.category != cat_filter:
                        continue
                elif m.category != cat_filter:
                    continue
            if grp_filter:
                matched_groups = {
                    m.group.strip(),
                    m.group_en.strip(),
                    m.category.strip(),
                    m.category_en.strip(),
                    resolve_group_label(plugin, lang="zh"),
                    resolve_group_label(plugin, lang="en"),
                }
                if grp_filter not in matched_groups:
                    continue
            if tokens:
                haystack = " ".join(
                    [
                        m.slug,
                        m.title,
                        m.title_en,
                        m.summary,
                        m.summary_en,
                        m.category,
                        m.category_en,
                        m.group,
                        m.group_en,
                        " ".join(m.tags),
                        " ".join(m.tags_en),
                    ]
                ).lower()
                if not all(tok in haystack for tok in tokens):
                    continue
            result.append(plugin)
        return result

    def list_grouped_plugins(
        self,
        *,
        lang: str = "zh",
        category: Optional[str] = None,
        group: Optional[str] = None,
        q: Optional[str] = None,
    ) -> list[tuple[str, list[ToolPlugin]]]:
        """按首个命中工具的 order 保持场景板块顺序返回 (板块名, 工具列表)。"""
        grouped: dict[str, list[ToolPlugin]] = {}
        for plugin in self.list_plugins(
            include_disabled=False,
            category=category,
            group=group,
            q=q,
            lang=lang,
        ):
            label = resolve_group_label(plugin, lang=lang)
            grouped.setdefault(label, []).append(plugin)
        return list(grouped.items())

    def list_related_plugins(self, plugin: ToolPlugin, *, limit: int = 4) -> list[ToolPlugin]:
        """仅返回同属合规隔离安全边界内的协同工具（显式关联 + 同板块/同分类，绝不硬凑无关工具）。"""
        enabled = {p.slug: p for p in self.list_plugins(include_disabled=False)}
        selected: list[ToolPlugin] = []
        seen: set[str] = {plugin.slug}
        src_zone = plugin.manifest.compliance_zone

        def _append(candidate: Optional[ToolPlugin]) -> None:
            if candidate is None or candidate.slug in seen or len(selected) >= limit:
                return
            # 合规主域工具页面绝不向访客推荐 isolated_grey 工具
            if src_zone == "compliant" and candidate.manifest.compliance_zone != "compliant":
                return
            seen.add(candidate.slug)
            selected.append(candidate)

        for rel_slug in plugin.manifest.related_slugs:
            _append(enabled.get(rel_slug))

        target_group_zh = resolve_group_label(plugin, lang="zh")
        for cand in enabled.values():
            if resolve_group_label(cand, lang="zh") == target_group_zh or cand.manifest.category == plugin.manifest.category:
                _append(cand)

        return selected

    def get_plugin(self, slug: str, *, include_disabled: bool = False) -> Optional[ToolPlugin]:
        cleaned = (slug or "").strip()
        if not SLUG_RE.match(cleaned):
            return None
        self.refresh()
        plugin = self._plugins.get(cleaned)
        if plugin is None:
            return None
        if not self.is_allowed_in_zone(plugin):
            return None
        if not include_disabled and not self.is_enabled(plugin):
            return None
        return plugin

    def list_category_counts(self, *, lang: str = "zh") -> list[tuple[str, int]]:
        counts: dict[str, int] = {}
        for plugin in self.list_plugins(include_disabled=False):
            label = plugin.manifest.category_en if lang == "en" else plugin.manifest.category
            if label:
                counts[label] = counts.get(label, 0) + 1
        return sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))

    def resolve_public_base_url(self) -> str:
        env_url = os.environ.get("VIRTUAL_SHOP_TOOLS_BASE_URL", "").strip().rstrip("/")
        if env_url.startswith(("http://", "https://")) and is_safe_href(env_url):
            return env_url
        wt_cfg = get_config("web_tools", {})
        if isinstance(wt_cfg, dict):
            raw = str(wt_cfg.get("public_base_url", "")).strip().rstrip("/")
            if raw.startswith(("http://", "https://")) and is_safe_href(raw):
                return raw
        return ""

    def resolve_store_base_url(self) -> str:
        env_url = os.environ.get("VIRTUAL_SHOP_STORE_URL", "").strip().rstrip("/")
        if env_url and is_safe_href(env_url):
            return env_url
        wt_cfg = get_config("web_tools", {})
        if isinstance(wt_cfg, dict):
            raw = str(wt_cfg.get("store_base_url", "")).strip().rstrip("/")
            if raw and is_safe_href(raw):
                return raw
        return ""

    def resolve_bridge(self, plugin: ToolPlugin) -> Optional[dict[str, str]]:
        """解析工具输出下方的原生转化桥接卡片，支持 config.local.json 覆写目标店铺/商品 URL。"""
        bridge: Optional[ToolBridge] = plugin.manifest.bridge
        cfg = self.tool_config(plugin)
        raw_override = str(cfg.get("bridge_url", "")).strip()
        if raw_override and not is_safe_href(raw_override):
            raw_override = ""

        if bridge is None and not raw_override:
            return None

        target_url = raw_override or (bridge.url if bridge else "")
        store_base = self.resolve_store_base_url()
        if target_url.startswith("/") and store_base:
            target_url = f"{store_base}{target_url}"
        elif not target_url and store_base:
            cat = (bridge.category_hint if bridge else "") or ""
            if cat:
                from urllib.parse import urlencode

                target_url = f"{store_base}/?{urlencode({'category': cat})}"
            else:
                target_url = f"{store_base}/"

        if not target_url or not is_safe_href(target_url):
            return None

        sep = "&" if "?" in target_url else "?"
        tracked_url = f"{target_url}{sep}from_tool={plugin.slug}"
        return {
            "title": (bridge.title if bridge else "") or plugin.manifest.title,
            "title_en": (bridge.title_en if bridge else "") or plugin.manifest.title_en or plugin.manifest.title,
            "description": (bridge.description if bridge else "") or "",
            "description_en": (bridge.description_en if bridge else "") or "",
            "cta_label": (bridge.cta_label if bridge else "") or "查看方案",
            "cta_label_en": (bridge.cta_label_en if bridge else "") or "Explore Options",
            "url": tracked_url,
        }


def set_tool_enabled(slug: str, enabled: bool) -> str:
    """原子更新 config.local.json['web_tools']['tools'][slug]['enabled']，即刻生效。"""
    cleaned = (slug or "").strip()
    if not SLUG_RE.match(cleaned):
        raise ValueError(f"非法工具 slug: {slug!r}")
    cfg_path = resolve_config_path()
    data = load_config_dict()
    wt_block = data.get("web_tools")
    if not isinstance(wt_block, dict):
        wt_block = {}
    tools_block = wt_block.get("tools")
    if not isinstance(tools_block, dict):
        tools_block = {}
    entry = tools_block.get(cleaned)
    if not isinstance(entry, dict):
        entry = {}
    entry["enabled"] = bool(enabled)
    tools_block[cleaned] = entry
    wt_block["tools"] = tools_block
    data["web_tools"] = wt_block
    atomic_write_json(cfg_path, data)
    return str(cfg_path)


def scaffold_plugin(
    slug: str,
    *,
    plugins_dir: Optional[Path | str] = None,
    title: str = "",
    title_en: str = "",
    zone: ComplianceZone = "compliant",
) -> Path:
    """在 plugins/<slug>/ 一键生成标准化新工具脚手架，放好即自动可访问。"""
    cleaned = (slug or "").strip()
    if not SLUG_RE.match(cleaned):
        raise ValueError(f"非法工具 slug: {slug!r}")
    base_dir = resolve_plugins_dir(plugins_dir)
    target_dir = base_dir / cleaned
    if target_dir.exists():
        raise FileExistsError(f"工具目录已存在: {target_dir}")

    zh_title = title.strip() or f"自定义工具 · {cleaned}"
    en_title = title_en.strip() or cleaned.replace("-", " ").title()
    manifest = ToolManifest(
        slug=cleaned,
        title=zh_title,
        title_en=en_title,
        summary="纯浏览器本地运行的在线实用工具，打开即用",
        summary_en="Fast client-side online utility running locally in your browser.",
        category="效率工具",
        category_en="Productivity",
        icon="🧰",
        group="效率工具",
        group_en="Productivity",
        layout="compact",
        tags=["在线工具", "本地运行"],
        tags_en=["Online Tool", "Client-Side"],
        compliance_zone=zone,
        default_enabled=True,
        order=200,
        seo=ToolSEO(
            title=zh_title,
            title_en=en_title,
            description=f"{zh_title}：免登录、纯浏览器本地运行，保护输入隐私。",
            description_en=f"{en_title}: free, zero-login utility running locally in your browser.",
            keywords=[zh_title, f"{zh_title} 在线"],
            keywords_en=[en_title.lower(), f"{cleaned.replace('-', ' ')} online"],
            faq=[
                ToolFAQItem(
                    q="输入的数据会上传到服务器吗？",
                    q_en="Is my input data uploaded to a server?",
                    a="不会。全部计算均在您的浏览器本地即时完成，输入内容不会离开您的设备。",
                    a_en="No. All processing runs 100% locally in your browser without sending input data to any server.",
                )
            ],
            guides=[
                ToolGuideItem(
                    heading="典型使用场景与输入说明",
                    heading_en="Use Cases & Input Reference",
                    points=[
                        f"{zh_title}适用于零登录快速浏览器本地处理场景。",
                    ],
                    points_en=[
                        f"{en_title} works directly in your browser without accounts or uploads.",
                    ],
                )
            ],
        ),
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(target_dir / "plugin.json", manifest.model_dump(exclude_none=True))

    spec_md = f"""# `{cleaned}` · {zh_title}

> 状态：草稿脚手架 | 合规域：`{zone}` | 所属板块：`效率工具`

## 1. 工具定位与核心目的
说明本工具解决什么具体高频痛点，为何值得单独做一个开箱即用页面（参考 `tools/web_tools/README.md` 第三、四节默认规则）。

## 2. 目标用户与使用场景
- **典型用户**：填写目标受众与长尾搜索场景。
- **高频触发场景**：填写用户何时打开、输入什么、带走什么结果。

## 3. 设计理念与不可妥协原则
- **首屏 3~5 控件、低频进折叠、直觉零负担**。
- **宁缺毋滥**：严禁虚构输出或挂载无真实货源支持的商城 `bridge`。

## 4. 核心功能、算法口径与数据真源
- 列出输入项、计算公式 / 规则版本与输出动作（如支持 URL 查询参数预填请写明参数名）。

## 5. 用户体验关键打磨要点
- 默认示例可一键运行（点击预设不得粗暴覆盖用户已填内容）、有清晰的「清空/恢复」入口、复制有即时反馈；
- 使用 `--border` 与 `inherit`（禁用未定义的 `--line` / `--font-sans`）、`min-width: 0` 与 `.wt-wrap` 防长串溢出；
- 移动端 `390px` 无横向溢出、`/en/t/{cleaned}` 与 `?lang=en` 下严禁出现任何中文或错误货币单位。

## 6. 合规域归属与业务桥接策略
- 合规域：`{zone}`（`compliant` 页绝不互推 `isolated_grey` 工具）。
- 仅当 `settings.py` / 独立库具备真实承接商品且业务天然顺畅时才配置 `bridge`；否则保持省略。

## 7. 明确非目标与验收清单
- **非目标**：不接入外部付费 API / 不做账户登录墙 / 不放无意义装饰角标。
- **验收**：完善 `seo.keywords_en`、2~3 条直接可见高频 `seo.faq`，以及页底默认折叠的 `seo.guides` 长尾场景/规格/排查速查；通过 `pytest` 与无头浏览器桌面+移动端+英文纯度巡检。
"""
    (target_dir / "SPEC.md").write_text(spec_md, encoding="utf-8")

    starter_view = f"""<div class="tool-grid-single" data-tool="{cleaned}">
  <div class="field-group">
    <div class="card-head">
      <label class="field-label" for="tool-input" data-i18n-zh="输入内容" data-i18n-en="Input"></label>
      <button type="button" class="btn btn-ghost btn-sm" id="clear-btn" data-i18n-zh="清空" data-i18n-en="Clear"></button>
    </div>
    <textarea id="tool-input" class="input-textarea" rows="5" data-ph-zh="在此粘贴或输入内容..." data-ph-en="Paste or type here..."></textarea>
  </div>
  <div class="btn-row">
    <button type="button" class="btn btn-primary" id="run-btn" data-i18n-zh="立即处理" data-i18n-en="Process"></button>
    <button type="button" class="btn btn-ghost" id="copy-btn" data-i18n-zh="复制结果" data-i18n-en="Copy Result"></button>
  </div>
  <div class="field-group">
    <label class="field-label" for="tool-output" data-i18n-zh="输出结果" data-i18n-en="Output"></label>
    <pre id="tool-output" class="code-output wt-wrap"></pre>
  </div>
</div>
<script>
(function () {{
  const input = document.getElementById("tool-input");
  const output = document.getElementById("tool-output");
  if (window.WT && window.WT.refreshI18n) window.WT.refreshI18n();
  document.getElementById("run-btn").addEventListener("click", () => {{
    output.textContent = input.value.trim();
  }});
  document.getElementById("clear-btn").addEventListener("click", () => {{
    input.value = "";
    output.textContent = "";
    input.focus();
  }});
  document.getElementById("copy-btn").addEventListener("click", (e) => {{
    if (window.WT) window.WT.copyText(output.textContent, e.currentTarget);
  }});
}})();
</script>
"""
    (target_dir / "view.html").write_text(starter_view, encoding="utf-8")
    return target_dir


def uninstall_plugin(
    slug: str,
    *,
    plugins_dir: Optional[Path | str] = None,
    purge: bool = False,
) -> dict[str, Any]:
    """
    安全卸载工具：
    - 默认仅写入配置 disabled=false（软卸载，可随时恢复）；
    - purge=True 时先置 disabled，再安全校验路径边界后物理删除 plugins/<slug>/ 目录。
    """
    cleaned = (slug or "").strip()
    if not SLUG_RE.match(cleaned):
        raise ValueError(f"非法工具 slug: {slug!r}")
    cfg_path = set_tool_enabled(cleaned, False)
    removed_dir = ""
    if purge:
        base_dir = resolve_plugins_dir(plugins_dir).resolve()
        target_dir = (base_dir / cleaned).resolve()
        if target_dir.parent != base_dir or not target_dir.is_relative_to(base_dir):
            raise ValueError(f"拒绝删除越界目录: {target_dir}")
        if target_dir.exists() and target_dir.is_dir():
            shutil.rmtree(target_dir)
            removed_dir = str(target_dir)
    return {"slug": cleaned, "config_path": cfg_path, "purged_dir": removed_dir}
