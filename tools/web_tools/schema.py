# -*- coding: utf-8 -*-
"""可拔插网页工具清单与运行时模型契约（Pydantic 强校验 + Fail-Closed）。"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SAFE_URL_PREFIXES = ("http://", "https://", "/")
ComplianceZone = Literal["compliant", "isolated_grey"]


def is_safe_href(value: str) -> bool:
    """仅允许 http(s) 外链或站内相对路径 /，拒绝 javascript:/data: 等危险协议。"""
    cleaned = (value or "").strip()
    if not cleaned:
        return True
    lower = cleaned.lower()
    if lower.startswith("//"):
        return False
    return lower.startswith(SAFE_URL_PREFIXES)


class ToolFAQItem(BaseModel):
    """工具页直接可见的 FAQ 条目（用于高频核心问答与 FAQPage JSON-LD）。"""

    q: str = Field(..., min_length=1, max_length=240)
    q_en: str = Field("", max_length=240)
    a: str = Field(..., min_length=1, max_length=2000)
    a_en: str = Field("", max_length=2000)


class ToolGuideItem(BaseModel):
    """页底默认折叠参考区单组条目（承接长尾适用场景、支持规格与排查速查）。"""

    heading: str = Field(..., min_length=1, max_length=160)
    heading_en: str = Field("", max_length=160)
    points: list[str] = Field(default_factory=list)
    points_en: list[str] = Field(default_factory=list)

    @field_validator("points", "points_en", mode="before")
    @classmethod
    def _clean_points(cls, value: object) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError("points 必须为列表")
        return [str(v).strip() for v in value if str(v).strip()][:8]


class ToolSEO(BaseModel):
    """独立工具页的多语言 SEO 与结构化数据定义。"""

    title: str = Field("", max_length=160)
    title_en: str = Field("", max_length=160)
    description: str = Field("", max_length=320)
    description_en: str = Field("", max_length=320)
    keywords: list[str] = Field(default_factory=list)
    keywords_en: list[str] = Field(default_factory=list)
    faq: list[ToolFAQItem] = Field(default_factory=list)
    guides: list[ToolGuideItem] = Field(default_factory=list)

    @field_validator("keywords", "keywords_en", mode="before")
    @classmethod
    def _clean_keywords(cls, value: object) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError("keywords 必须为列表")
        return [str(v).strip() for v in value if str(v).strip()][:12]

    @field_validator("guides", mode="after")
    @classmethod
    def _cap_guides(cls, value: list[ToolGuideItem]) -> list[ToolGuideItem]:
        return value[:5]


class ToolBridge(BaseModel):
    """输出结果下方上下文原生桥接卡片（无打扰转化入口）。"""

    title: str = Field("", max_length=160)
    title_en: str = Field("", max_length=160)
    description: str = Field("", max_length=400)
    description_en: str = Field("", max_length=400)
    cta_label: str = Field("查看方案", max_length=60)
    cta_label_en: str = Field("Explore Options", max_length=60)
    url: str = Field("", max_length=1000)
    category_hint: str = Field("", max_length=80)

    @field_validator("url")
    @classmethod
    def _validate_bridge_url(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if cleaned and not is_safe_href(cleaned):
            raise ValueError(f"不安全的桥接链接协议: {cleaned}")
        return cleaned


class ToolManifest(BaseModel):
    """单个可拔插工具的声明清单（对应 plugins/<slug>/plugin.json）。"""

    slug: str = Field(..., min_length=1, max_length=64)
    title: str = Field(..., min_length=1, max_length=120)
    title_en: str = Field("", max_length=120)
    summary: str = Field("", max_length=240)
    summary_en: str = Field("", max_length=240)
    category: str = Field("通用工具", max_length=48)
    category_en: str = Field("Utilities", max_length=48)
    icon: str = Field("🧰", max_length=16)
    group: str = Field("", max_length=48)
    group_en: str = Field("", max_length=48)
    layout: Literal["compact", "wide"] = "compact"
    related_slugs: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    tags_en: list[str] = Field(default_factory=list)
    compliance_zone: ComplianceZone = "compliant"
    default_enabled: bool = True
    order: int = 100
    badge: str = Field("", max_length=32)
    badge_en: str = Field("", max_length=32)
    privacy_note: str = Field("", max_length=200)
    privacy_note_en: str = Field("", max_length=200)
    seo: ToolSEO = Field(default_factory=ToolSEO)
    bridge: Optional[ToolBridge] = None

    @field_validator("slug")
    @classmethod
    def _validate_slug(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not SLUG_RE.match(cleaned):
            raise ValueError(f"非法工具 slug: {value!r}（仅允许小写字母、数字、-_，且首字符为字母或数字）")
        return cleaned

    @field_validator("tags", "tags_en", mode="before")
    @classmethod
    def _clean_tags(cls, value: object) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError("tags 必须为列表")
        return [str(v).strip() for v in value if str(v).strip()][:8]

    @field_validator("related_slugs", mode="before")
    @classmethod
    def _clean_related_slugs(cls, value: object) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            raise ValueError("related_slugs 必须为列表")
        cleaned: list[str] = []
        seen: set[str] = set()
        for raw in value:
            slug = str(raw).strip()
            if slug and SLUG_RE.match(slug) and slug not in seen:
                seen.add(slug)
                cleaned.append(slug)
            if len(cleaned) >= 6:
                break
        return cleaned


class ToolPlugin(BaseModel):
    """已加载到内存的可运行工具插件实体（含清单与视图路径）。"""

    manifest: ToolManifest
    plugin_dir: Path
    view_path: Path
    assets_dir: Optional[Path] = None

    @property
    def slug(self) -> str:
        return self.manifest.slug

    def read_view_html(self) -> str:
        return self.view_path.read_text(encoding="utf-8")

    def lastmod_date(self) -> str:
        """返回插件清单或视图文件的最近修改日期（YYYY-MM-DD），用于 sitemap.xml。"""
        mtimes: list[float] = []
        for path in (self.view_path, self.plugin_dir / "plugin.json"):
            try:
                if path.exists():
                    mtimes.append(path.stat().st_mtime)
            except OSError:
                continue
        if not mtimes:
            return datetime.now(timezone.utc).strftime("%Y-%m-%d")
        return datetime.fromtimestamp(max(mtimes), tz=timezone.utc).strftime("%Y-%m-%d")
