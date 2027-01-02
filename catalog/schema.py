# -*- coding: utf-8 -*-
"""极简扁平单文档数据契约（零嵌套，跨品类通用）。"""
from __future__ import annotations

import math
import re
from typing import Any, Mapping, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

_SLUG_RE = re.compile(r"^[A-Za-z0-9_-]+$")
ALLOWED_ROUTE_TYPES = frozenset({"", "markup", "cps", "direct"})
ALLOWED_FULFILL_MODES = frozenset({"auto", "manual", "direct"})


class Item(BaseModel):
    """通用扁平条目：缩略图用核心字段，详情页附加 content 与 url。"""

    model_config = ConfigDict(extra="ignore")

    slug: str
    title: str
    summary: str = ""
    cover: str = ""
    category: str = ""
    tags: list[str] = Field(default_factory=list)
    price: str = ""
    price_value: Optional[float] = None
    currency: str = ""
    original_price: str = ""
    source_id: str = ""
    source_label: str = ""
    route_type: str = ""
    rank_score: float = 0.0
    updated_at: str = ""
    content: str = ""
    url: str = ""
    enabled: bool = True
    fulfill_mode: str = "auto"
    required_inputs: list[str] = Field(default_factory=list)
    delivery_note: str = ""
    action_url_template: str = ""

    @field_validator("fulfill_mode", mode="before")
    @classmethod
    def _validate_fulfill_mode(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip().lower()
        if not text:
            return "auto"
        if text not in ALLOWED_FULFILL_MODES:
            raise ValueError(f"不支持的 fulfill_mode: {text}")
        return text

    @field_validator("required_inputs", mode="before")
    @classmethod
    def _clean_required_inputs(cls, value: Any) -> list[str]:
        if value is None or value == "":
            return []
        if isinstance(value, str):
            parts = [p.strip() for p in re.split(r"[\n,，]+", value) if p.strip()]
            return parts[:10]
        if isinstance(value, (list, tuple)):
            return [str(item).strip() for item in value if str(item).strip()][:10]
        raise ValueError("required_inputs 必须是列表或逗号/换行分隔字符串")

    @field_validator("route_type", mode="before")
    @classmethod
    def _validate_route_type(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip().lower()
        if text not in ALLOWED_ROUTE_TYPES:
            raise ValueError(f"不支持的 route_type: {text}")
        return text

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

    @field_validator(
        "summary",
        "category",
        "price",
        "original_price",
        "source_id",
        "source_label",
        "updated_at",
        "content",
        mode="before",
    )
    @classmethod
    def _strip_optional(cls, value: Any) -> str:
        return "" if value is None else str(value).strip()

    @field_validator("currency", mode="before")
    @classmethod
    def _normalize_currency(cls, value: Any) -> str:
        return "" if value is None else str(value).strip().upper()

    @field_validator("cover", mode="before")
    @classmethod
    def _validate_cover(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        if text and not text.lower().startswith(("http://", "https://", "/static/", "/media/")):
            raise ValueError("cover 仅允许 http://、https://、/static/ 或 /media/ 路径")
        return text

    @field_validator("price_value", mode="before")
    @classmethod
    def _validate_price_value(cls, value: Any) -> Optional[float]:
        if value is None or value == "":
            return None
        num = float(value)
        if not math.isfinite(num) or num < 0:
            raise ValueError("price_value 必须是大于等于 0 的有限数值")
        return num

    @field_validator("rank_score", mode="before")
    @classmethod
    def _validate_rank_score(cls, value: Any) -> float:
        if value is None or value == "":
            return 0.0
        num = float(value)
        if not math.isfinite(num):
            raise ValueError("rank_score 必须是有限数值")
        return num

    @field_validator("tags", mode="before")
    @classmethod
    def _clean_tags(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, (list, tuple)):
            raise ValueError("tags 必须是列表")
        return [str(item).strip() for item in value if str(item).strip()]

    @field_validator("url", "action_url_template", mode="before")
    @classmethod
    def _validate_url(cls, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        if text and not text.startswith(("http://", "https://")):
            raise ValueError("链接必须以 http:// 或 https:// 开头")
        return text

    @field_validator("delivery_note", mode="before")
    @classmethod
    def _strip_delivery_note(cls, value: Any) -> str:
        return "" if value is None else str(value).strip()[:1200]


def item_from_doc(doc: Mapping[str, Any]) -> Item:
    """将 MongoDB 文档转换为 Item，自动忽略 _id 与未知字段。"""
    cleaned = {k: v for k, v in doc.items() if k != "_id"}
    return Item.model_validate(cleaned)


def item_to_doc(item: Item) -> dict[str, Any]:
    """将 Item 序列化为干净的 MongoDB 文档字典。"""
    return item.model_dump(mode="python")
