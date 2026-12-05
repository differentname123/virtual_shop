# -*- coding: utf-8 -*-
"""全项目多词空格分词检索单一真源（SSOT）：统一支持任意空白符拆词、跨字段/不相邻全部命中。"""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, Optional, Sequence

# 限制单次搜索输入长度，防止超长字符串触发正则与内存开销
MAX_SEARCH_QUERY_LEN: int = 200
# 限制单次拆分出的去重词元上限，防止过多 MongoDB $regex/$and 子句拖慢全表扫描
MAX_SEARCH_TOKENS: int = 10


def split_search_tokens(
    q: Optional[str],
    *,
    lowercase: bool = False,
    max_len: int = MAX_SEARCH_QUERY_LEN,
    max_tokens: int = MAX_SEARCH_TOKENS,
) -> list[str]:
    """按任意空白符（含半角空格、连续空格、Tab、中文全角空格）拆词，按小写去重保序并截断上限。"""
    cleaned = str(q or "").strip()[: max(0, int(max_len))]
    if not cleaned:
        return []
    cap = max(1, int(max_tokens))
    tokens: list[str] = []
    seen: set[str] = set()
    for part in cleaned.split():
        low = part.lower()
        if not low or low in seen:
            continue
        seen.add(low)
        tokens.append(low if lowercase else part)
        if len(tokens) >= cap:
            break
    return tokens


def build_mongo_token_clauses(
    q: Optional[str],
    fields: Sequence[str],
    *,
    max_len: int = MAX_SEARCH_QUERY_LEN,
    max_tokens: int = MAX_SEARCH_TOKENS,
) -> list[dict[str, Any]]:
    """为每个分词构造独立的不区分大小写转义 $regex 跨字段 $or 子句（各词元之间默认 AND 组合）。"""
    valid_fields = [str(f).strip() for f in fields if str(f).strip()]
    if not valid_fields:
        return []
    tokens = split_search_tokens(q, lowercase=False, max_len=max_len, max_tokens=max_tokens)
    if not tokens:
        return []

    clauses: list[dict[str, Any]] = []
    for tok in tokens:
        rx = {"$regex": re.escape(tok), "$options": "i"}
        if len(valid_fields) == 1:
            clauses.append({valid_fields[0]: rx})
        else:
            clauses.append({"$or": [{field: rx} for field in valid_fields]})
    return clauses


def apply_mongo_search_filter(
    query: dict[str, Any],
    q: Optional[str],
    fields: Sequence[str],
    *,
    max_len: int = MAX_SEARCH_QUERY_LEN,
    max_tokens: int = MAX_SEARCH_TOKENS,
) -> dict[str, Any]:
    """安全将多词分词子句合并进现有 MongoDB 查询字典，避免覆盖已有 $or/$and/同名字段条件。"""
    clauses = build_mongo_token_clauses(q, fields, max_len=max_len, max_tokens=max_tokens)
    if not clauses:
        return query
    if (
        len(clauses) == 1
        and "$or" not in query
        and "$and" not in query
        and not any(k in query for k in clauses[0])
    ):
        query.update(clauses[0])
    else:
        existing_and = query.get("$and")
        if isinstance(existing_and, list):
            existing_and.extend(clauses)
        else:
            query["$and"] = list(clauses)
    return query


def _flatten_text_parts(value: Any, out: list[str]) -> None:
    if value is None:
        return
    if isinstance(value, str):
        if value:
            out.append(value)
        return
    if isinstance(value, (bytes, bytearray)):
        decoded = bytes(value).decode("utf-8", errors="ignore")
        if decoded:
            out.append(decoded)
        return
    if isinstance(value, Iterable):
        for item in value:
            _flatten_text_parts(item, out)
        return
    out.append(str(value))


def matches_search_tokens(
    texts: str | Iterable[Any],
    q: Optional[str],
    *,
    max_len: int = MAX_SEARCH_QUERY_LEN,
    max_tokens: int = MAX_SEARCH_TOKENS,
) -> bool:
    """判断全部空格分词是否均独立出现在目标文本/多字段集合中（不要求相邻或同序，忽略大小写）。"""
    tokens = split_search_tokens(q, lowercase=True, max_len=max_len, max_tokens=max_tokens)
    if not tokens:
        return True
    parts: list[str] = []
    _flatten_text_parts(texts, parts)
    if not parts:
        return False
    haystack = " ".join(parts).lower()
    return all(tok in haystack for tok in tokens)
