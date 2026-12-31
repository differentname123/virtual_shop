# -*- coding: utf-8 -*-
"""轻量本地商品图片存储（魔数校验 + 内容哈希去重 + 严格防路径穿越，零外部依赖）。"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
from typing import Optional

from core.paths import PROJECT_ROOT

MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 单张上限 5MB，防止大文件撑爆内存或磁盘
_SAFE_FILENAME_RE = re.compile(r"^[a-f0-9]{16,64}\.(png|jpg|webp|gif)$")

_EXT_TO_MIME = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
}


def resolve_media_dir() -> Path:
    """解析本地上传图片存放目录（支持环境变量覆写用于隔离测试，默认项目 data/uploads）。"""
    env_dir = str(os.environ.get("VIRTUAL_SHOP_MEDIA_DIR") or "").strip()
    if env_dir:
        p = Path(env_dir).expanduser()
        return p if p.is_absolute() else (PROJECT_ROOT / p).resolve()
    return PROJECT_ROOT / "data" / "uploads"


def detect_image_format(data: bytes) -> Optional[tuple[str, str]]:
    """
    严格按文件魔数识别安全静态图片格式（Fail-Closed：绝不放行 SVG/HTML/脚本文件防存储型 XSS）。
    返回 (ext, mime) 或 None。
    """
    if not data or len(data) < 12:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("png", "image/png")
    if data.startswith(b"\xff\xd8\xff"):
        return ("jpg", "image/jpeg")
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ("gif", "image/gif")
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ("webp", "image/webp")
    return None


def validate_and_save_image(data: bytes, *, max_bytes: int = MAX_IMAGE_BYTES) -> tuple[str, str, int]:
    """
    校验图片魔数与大小后按 SHA-256 哈希原子落盘去重。
    返回 (public_url, content_type, byte_size)。
    """
    if not data:
        raise ValueError("未收到图片数据")
    if len(data) > max_bytes:
        limit_mb = round(max_bytes / (1024 * 1024), 1)
        raise ValueError(f"单张图片不能超过 {limit_mb:g} MB")

    detected = detect_image_format(data)
    if detected is None:
        raise ValueError("仅支持 PNG、JPG、WebP、GIF 真实图片文件")

    ext, mime = detected
    digest = hashlib.sha256(data).hexdigest()[:24]
    filename = f"{digest}.{ext}"

    media_dir = resolve_media_dir()
    media_dir.mkdir(parents=True, exist_ok=True)
    target = media_dir / filename
    if not target.exists():
        tmp = media_dir / f".{filename}.{os.getpid()}.tmp"
        try:
            tmp.write_bytes(data)
            os.replace(tmp, target)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

    return (f"/media/{filename}", mime, len(data))


def resolve_safe_media_file(filename: str) -> Optional[tuple[Path, str]]:
    """严格按哈希文件名白名单定位本地图片文件，数学级阻断路径穿越。"""
    cleaned = str(filename or "").strip()
    m = _SAFE_FILENAME_RE.match(cleaned)
    if not m:
        return None
    ext = m.group(1)
    mime = _EXT_TO_MIME.get(ext, "application/octet-stream")
    media_dir = resolve_media_dir().resolve()
    candidate = (media_dir / cleaned).resolve()
    try:
        candidate.relative_to(media_dir)
    except ValueError:
        return None
    if not candidate.is_file():
        return None
    return (candidate, mime)
