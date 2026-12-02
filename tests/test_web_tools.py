# -*- coding: utf-8 -*-
"""可拔插网页工具箱 (tools/web_tools) 离线自动化测试：热插拔生命周期、合规隔离、安全边界与全量插件验真。"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from tools.web_tools import cli as wt_cli
from tools.web_tools.app import create_app
from tools.web_tools.registry import (
    DEFAULT_PLUGINS_DIR,
    ToolRegistry,
    scaffold_plugin,
    set_tool_enabled,
    uninstall_plugin,
)
from tools.web_tools.schema import ToolBridge, ToolManifest

EXPECTED_SHIPPED_SLUGS = {
    "2fa-totp",
    "ai-cost-calculator",
    "ai-proxy-rules",
    "ai-text-cleaner",
    "base-converter",
    "base64-url-codec",
    "color-converter",
    "crontab-tool",
    "discord-embed",
    "discord-timestamp",
    "fps-sensitivity",
    "hash-text",
    "image-compress-kb",
    "json-formatter",
    "jwt-decoder",
    "llm-vram",
    "password-generator",
    "qr-code",
    "regex-tester",
    "text-case-stats",
    "text-diff",
    "url-parser",
    "us-address-generator",
    "uuid-generator",
}

ISOLATED_GREY_SLUGS = {
    "2fa-totp",
    "ai-cost-calculator",
    "ai-proxy-rules",
    "us-address-generator",
}
COMPLIANT_SLUGS = EXPECTED_SHIPPED_SLUGS - ISOLATED_GREY_SLUGS


def _copy_minimal_plugin(target_plugins_dir: Path, slug: str, zone: str = "compliant") -> Path:
    plugin_dir = target_plugins_dir / slug
    plugin_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "slug": slug,
        "title": f"工具-{slug}",
        "title_en": f"Tool {slug}",
        "summary": "测试摘要",
        "summary_en": "Test summary",
        "category": "测试分类",
        "category_en": "Test Cat",
        "compliance_zone": zone,
        "default_enabled": True,
        "order": 10,
        "bridge": {
            "title": "前往商品",
            "title_en": "Go Store",
            "description": "上下文跳转",
            "description_en": "Contextual bridge",
            "url": "/p/demo-item",
        },
    }
    (plugin_dir / "plugin.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    (plugin_dir / "view.html").write_text(f"<div id='tool-{slug}'>ok</div>", encoding="utf-8")
    return plugin_dir


def test_schema_rejects_unsafe_slug_and_bridge_url() -> None:
    with pytest.raises(ValidationError):
        ToolManifest(slug="../escape", title="Bad")

    with pytest.raises(ValidationError):
        ToolManifest(slug="BadUpper", title="Bad")

    with pytest.raises(ValidationError):
        ToolBridge(url="javascript:alert(1)")

    with pytest.raises(ValidationError):
        ToolBridge(url="//evil.example.com/phish")

    valid = ToolManifest(
        slug="valid-tool_1",
        title="合法工具",
        bridge=ToolBridge(url="https://example.com/offer"),
    )
    assert valid.slug == "valid-tool_1"


def test_hot_plug_disable_enable_and_uninstall_lifecycle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg_path = tmp_path / "config.local.json"
    cfg_path.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("VIRTUAL_SHOP_CONFIG_FILE", str(cfg_path))
    monkeypatch.delenv("VIRTUAL_SHOP_STORE_URL", raising=False)

    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir()
    _copy_minimal_plugin(plugins_dir, "alpha-tool", zone="compliant")

    # 放入一个损坏插件，验证故障隔离不会连坐正常插件
    broken_dir = plugins_dir / "broken-tool"
    broken_dir.mkdir()
    (broken_dir / "plugin.json").write_text("{bad json", encoding="utf-8")
    (broken_dir / "view.html").write_text("<div>broken</div>", encoding="utf-8")

    app = create_app(plugins_dir=plugins_dir, zone="all")
    client = TestClient(app)

    assert client.get("/t/alpha-tool").status_code == 200
    assert client.get("/t/broken-tool").status_code == 404
    api_data = client.get("/api/tools").json()
    assert api_data["count"] == 1
    assert "broken-tool" in api_data["load_errors"]

    # 1. 热插入新插件目录（无需重启应用）
    scaffold_plugin("beta-tool", plugins_dir=plugins_dir, title="Beta工具", title_en="Beta Tool")
    assert client.get("/t/beta-tool").status_code == 200
    assert "/t/beta-tool" in client.get("/sitemap.xml").text
    assert client.get("/t/beta-tool?lang=en").status_code == 200
    assert "Beta Tool" in client.get("/t/beta-tool?lang=en").text

    # 2. 通过配置热禁用（无需重启应用即生效）
    set_tool_enabled("beta-tool", False)
    assert client.get("/t/beta-tool").status_code == 404
    assert "/t/beta-tool" not in client.get("/sitemap.xml").text
    assert client.get("/api/tools").json()["count"] == 1

    # 3. 环境变量优先级覆盖配置
    monkeypatch.setenv("VIRTUAL_SHOP_TOOL_BETA_TOOL_ENABLED", "true")
    assert client.get("/t/beta-tool").status_code == 200
    monkeypatch.delenv("VIRTUAL_SHOP_TOOL_BETA_TOOL_ENABLED")

    # 4. 重新启用再物理卸载
    set_tool_enabled("beta-tool", True)
    assert client.get("/t/beta-tool").status_code == 200
    res = uninstall_plugin("beta-tool", plugins_dir=plugins_dir, purge=True)
    assert res["purged_dir"]
    assert not (plugins_dir / "beta-tool").exists()
    assert client.get("/t/beta-tool").status_code == 404
    assert client.get("/t/alpha-tool").status_code == 200


def test_compliance_zone_physical_isolation_and_assets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg_path = tmp_path / "config.local.json"
    cfg_path.write_text(
        json.dumps({"web_tools": {"store_base_url": "https://shop.example.com"}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("VIRTUAL_SHOP_CONFIG_FILE", str(cfg_path))

    plugins_dir = tmp_path / "plugins"
    alpha_dir = _copy_minimal_plugin(plugins_dir, "clean-tool", zone="compliant")
    _copy_minimal_plugin(plugins_dir, "grey-tool", zone="isolated_grey")

    assets_dir = alpha_dir / "assets"
    assets_dir.mkdir()
    (assets_dir / "data.json").write_text('{"ok": true}', encoding="utf-8")

    # 合规域实例绝不暴露 isolated_grey 工具
    compliant_client = TestClient(create_app(plugins_dir=plugins_dir, zone="compliant"))
    assert compliant_client.get("/t/clean-tool").status_code == 200
    assert compliant_client.get("/t/grey-tool").status_code == 404
    assert "/t/grey-tool" not in compliant_client.get("/sitemap.xml").text
    assert "https://shop.example.com/p/demo-item?from_tool=clean-tool" in compliant_client.get("/t/clean-tool").text

    # 私有静态资源安全分发 & 路径穿越拦截
    assert compliant_client.get("/t/clean-tool/assets/data.json").status_code == 200
    assert compliant_client.get("/t/clean-tool/assets/../../plugin.json").status_code == 404
    set_tool_enabled("clean-tool", False)
    assert compliant_client.get("/t/clean-tool/assets/data.json").status_code == 404

    # 隔离域实例绝不暴露 compliant 工具
    grey_client = TestClient(create_app(plugins_dir=plugins_dir, zone="isolated_grey"))
    assert grey_client.get("/t/grey-tool").status_code == 200
    assert grey_client.get("/t/clean-tool").status_code == 404


def test_shipped_plugins_all_load_and_render_bilingually(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg_path = tmp_path / "config.local.json"
    cfg_path.write_text(
        json.dumps({"web_tools": {"store_base_url": "https://store.example.com"}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("VIRTUAL_SHOP_CONFIG_FILE", str(cfg_path))

    registry = ToolRegistry(plugins_dir=DEFAULT_PLUGINS_DIR, zone="all")
    assert registry.load_errors == {}
    loaded_slugs = {p.slug for p in registry.all_plugins()}
    assert loaded_slugs == EXPECTED_SHIPPED_SLUGS

    client = TestClient(create_app(registry=registry))
    assert client.get("/healthz").json()["enabled_tools"] == len(EXPECTED_SHIPPED_SLUGS)
    assert client.get("/").status_code == 200
    assert client.get("/?lang=en").status_code == 200
    assert "User-agent: *" in client.get("/robots.txt").text
    llms_resp = client.get("/llms.txt")
    assert llms_resp.status_code == 200 and "/t/qr-code" in llms_resp.text
    sitemap = client.get("/sitemap.xml").text
    assert 'hreflang="en"' in sitemap

    for slug in sorted(EXPECTED_SHIPPED_SLUGS):
        spec_path = DEFAULT_PLUGINS_DIR / slug / "SPEC.md"
        assert spec_path.is_file(), f"缺少工具定义文档: {spec_path}"
        spec_text = spec_path.read_text(encoding="utf-8")
        assert "## 1." in spec_text and "## 7." in spec_text

        assert f"/t/{slug}</loc>" in sitemap
        zh_resp = client.get(f"/t/{slug}")
        en_resp = client.get(f"/t/{slug}?lang=en")
        assert zh_resp.status_code == 200
        assert en_resp.status_code == 200
        assert 'type="application/ld+json"' in zh_resp.text
        assert 'rel="canonical"' in zh_resp.text
        assert 'hreflang="en"' in zh_resp.text
        assert 'class="privacy-caption"' not in zh_resp.text
        assert f"from_tool={slug}" in zh_resp.text
        assert 'class="breadcrumb"' in zh_resp.text
        assert 'class="related-card"' in zh_resp.text
        script_pos = zh_resp.text.find('<script src="/static/common.js"></script>')
        main_pos = zh_resp.text.find("<main")
        assert script_pos != -1 and main_pos != -1 and script_pos < main_pos

        forbidden = (
            "P0 蓝海",
            "距成交0米",
            "转化利器",
            "0.5天极简",
            "P0 长尾",
            "教程必链",
            "Low KD",
            "ROI Core",
            "Zero Maint",
            "Zero Trust Req",
            "zone=isolated_grey",
            "zone=compliant",
        )
        for html in (zh_resp.text, en_resp.text):
            for term in forbidden:
                assert term not in html, f"{slug} 泄露了内部术语 {term!r}"


def test_launcher_blocks_quick_switcher_and_lang_query_preservation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg_path = tmp_path / "config.local.json"
    cfg_path.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("VIRTUAL_SHOP_CONFIG_FILE", str(cfg_path))

    client = TestClient(create_app(plugins_dir=DEFAULT_PLUGINS_DIR, zone="all"))
    hub_zh = client.get("/").text
    assert 'class="hub-section"' in hub_zh
    assert 'id="wt-sidebar"' in hub_zh
    assert 'id="wt-switcher"' in hub_zh
    for slug in EXPECTED_SHIPPED_SLUGS:
        assert f'href="/t/{slug}"' in hub_zh

    assert 'tool-shell-wide' in client.get("/t/discord-embed").text
    assert 'tool-shell-wide' in client.get("/t/text-diff").text
    assert 'tool-shell-compact' in client.get("/t/hash-text").text
    assert 'tool-shell-compact' in client.get("/t/qr-code").text

    # 检索词与群组参数在切换语种时完整保留
    search_resp = client.get("/?q=totp")
    assert search_resp.status_code == 200
    assert 'q=totp&amp;lang=en' in search_resp.text

    fps_resp = client.get("/t/fps-sensitivity?from=valorant&to=cs2")
    assert fps_resp.status_code == 200
    assert 'from=valorant&amp;to=cs2&amp;lang=en' in fps_resp.text

    # 合规域实例中，侧边栏、总台与快捷切换器必须包含全部 20 个 compliant 工具且绝不含 4 个 isolated_grey 工具
    compliant_client = TestClient(create_app(plugins_dir=DEFAULT_PLUGINS_DIR, zone="compliant"))
    comp_hub = compliant_client.get("/").text
    comp_tool = compliant_client.get("/t/discord-timestamp").text
    for grey_slug in ISOLATED_GREY_SLUGS:
        assert f"/t/{grey_slug}" not in comp_hub
        assert f"/t/{grey_slug}" not in comp_tool
    for ok_slug in COMPLIANT_SLUGS:
        assert f"/t/{ok_slug}" in comp_hub
        assert f"/t/{ok_slug}" in comp_tool


def test_cli_commands_work_end_to_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    cfg_path = tmp_path / "config.local.json"
    cfg_path.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("VIRTUAL_SHOP_CONFIG_FILE", str(cfg_path))
    plugins_dir = tmp_path / "plugins"
    plugins_dir.mkdir()

    assert wt_cli.main(["--plugins-dir", str(plugins_dir), "scaffold", "cli-demo", "--zone", "compliant"]) == 0
    assert (plugins_dir / "cli-demo" / "SPEC.md").is_file()
    assert wt_cli.main(["--plugins-dir", str(plugins_dir), "disable", "cli-demo"]) == 0
    assert wt_cli.main(["--plugins-dir", str(plugins_dir), "list"]) == 0
    out = capsys.readouterr().out
    assert "cli-demo" in out
    assert "disabled" in out

    assert wt_cli.main(["--plugins-dir", str(plugins_dir), "enable", "cli-demo"]) == 0
    assert wt_cli.main(["--plugins-dir", str(plugins_dir), "uninstall", "cli-demo", "--purge"]) == 0
    assert not (plugins_dir / "cli-demo").exists()
    shutil.rmtree(plugins_dir, ignore_errors=True)
