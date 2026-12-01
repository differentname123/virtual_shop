# -*- coding: utf-8 -*-
"""极简扁平单文档数据契约（零嵌套，跨品类通用）。"""
from __future__ import annotations

import re
from typing import Any, Mapping

from pydantic import BaseModel, ConfigDict, Field, field_validator

_SLUG_RE = re.compile(r"^[A-Za-z0-9_-]+$")


class Item(BaseModel):
    """通用扁平条目：缩略图用前 7 个字段，详情页多加 content 与 url。"""

    model_config = ConfigDict(extra="ignore")

    slug: str
    title: str
    summary: str = ""
    cover: str = ""
    category: str = ""
    tags: list[str] = Field(default_factory=list)
    price: str = ""
    content: str = ""
    url: str = ""
    enabled: bool = True

    @field_validator("slug", mode="before")
    @classmethod
    def _validate_slug(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        if not text or not _SLUG_RE.match(text):
            raise ValueError("slug 仅允许字母、数字、'-' 和 '_'，且不能为空")
        return text

    @field_validator("title", mode="before")
    @classmethod
    def _validate_title(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        if not text:
            raise ValueError("title 不能为空")
        return text

    @field_validator("summary", "cover", "category", "price", "content", mode="before")
    @classmethod
    def _strip_optional(cls, value: Any) -> str:
        return "" if value is None else str(value).strip()

    @field_validator("tags", mode="before")
    @classmethod
    def _clean_tags(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, (list, tuple)):
            raise ValueError("tags 必须是列表")
        return [str(item).strip() for item in value if str(item).strip()]

    @field_validator("url", mode="before")
    @classmethod
    def _validate_url(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        if text and not text.startswith(("http://", "https://")):
            raise ValueError("url 必须以 http:// 或 https:// 开头")
        return text


def item_from_doc(doc: Mapping[str, Any]) -> Item:
    """将 MongoDB 文档转换为 Item，自动忽略 _id 与未知字段。"""
    cleaned = {k: v for k, v in doc.items() if k != "_id"}
    return Item.model_validate(cleaned)


def item_to_doc(item: Item) -> dict[str, Any]:
    """将 Item 序列化为干净的 MongoDB 文档字典。"""
    return item.model_dump(mode="python")
