"""pydantic-ai 原生多模态直入模块：把用户上传的图片附件映射为 ``BinaryContent``。

## 为什么做原生直入（而不是只靠模型再调一次工具）

前端上传附件后，会在消息尾部附加 ``[已上传附件：<文件名> (attachment_id=<uuid>)]``。
对多页 PDF / Word 文档，模型继续按需调用 MCP 工具 ``read_agent_attachment`` 分页读取；
但对律师随手拍的合同照片、庭审截图、微信聊天截屏等**单张/少量图片**，直接把图片字节
包装成 Pydantic AI 原生 ``BinaryContent(data=..., media_type=...)`` 随首轮 ``user_prompt``
直入视觉模型，可省去一次完整工具往返，首轮即看图作答。

## 安全红线

1. **严格归属校验**：必须同时匹配 ``attachment_id`` + ``session`` + ``user_id``（缺一不可），
   绝不跨会话、跨律师读取文件。
2. **路径越界防护**：``storage_path`` 解析后必须落在 ``settings.MEDIA_ROOT`` 之内。
3. **体积与数量封顶**：单图上限 ``4 MiB``、单轮最多直入 ``4`` 张、总计上限 ``10 MiB``；
   超限或非图片（PDF/DOCX/TXT）优雅跳过，保留原文本标签供 ``read_agent_attachment`` 处理。
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from asgiref.sync import sync_to_async
from django.db import DatabaseError

logger = logging.getLogger(__name__)

#: 匹配前端 ``outgoing.ts`` 注入的附件引用标记。
_ATTACHMENT_ID_RE = re.compile(
    r"attachment_id=([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
)

#: 允许直接转 ``BinaryContent`` 喂给多模态视觉模型的图片 MIME 白名单。
DIRECT_IMAGE_MIMES: frozenset[str] = frozenset({"image/png", "image/jpeg", "image/webp", "image/gif"})

#: 后缀兜底映射（部分浏览器上传的 mime 为空或 ``application/octet-stream``）。
_EXT_TO_MIME: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

MAX_IMAGES_PER_TURN = 4
MAX_SINGLE_IMAGE_BYTES = 4 * 1024 * 1024
MAX_TOTAL_IMAGE_BYTES = 10 * 1024 * 1024


def extract_attachment_ids(prompt: str) -> list[str]:
    """按出现顺序去重提取 ``prompt`` 中的 ``attachment_id`` 列表。"""
    if not prompt or "attachment_id=" not in prompt:
        return []
    seen: set[str] = set()
    ordered: list[str] = []
    for match in _ATTACHMENT_ID_RE.finditer(prompt):
        aid = match.group(1).lower()
        if aid not in seen:
            seen.add(aid)
            ordered.append(aid)
    return ordered


def sniff_image_mime(data: bytes) -> str | None:
    """按文件魔数校验真实图片格式，拒绝伪装成 PNG/JPG 的 SVG、HTML 或脚本载荷。"""
    if len(data) < 12:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


def _resolve_media_type(mime: str, filename: str, *, content: bytes | None = None) -> str | None:
    if content is not None:
        return sniff_image_mime(content)
    norm = (mime or "").strip().lower().split(";", 1)[0]
    if norm in DIRECT_IMAGE_MIMES:
        return norm
    suffix = Path(filename or "").suffix.lower()
    return _EXT_TO_MIME.get(suffix)


def _safe_read_media_bytes(storage_path: str, *, max_bytes: int) -> bytes | None:
    """仅允许读取 ``MEDIA_ROOT`` 内的常规文件，防路径遍历与超大文件 OOM。"""
    if not storage_path:
        return None
    from django.conf import settings

    raw_root = str(getattr(settings, "MEDIA_ROOT", "") or "").strip()
    if not raw_root:
        logger.warning("pydantic-ai MEDIA_ROOT 未配置，拒绝读取附件 path=%r", storage_path)
        return None
    media_root = Path(raw_root).resolve()
    candidate = (media_root / storage_path).resolve()
    if not candidate.is_relative_to(media_root):
        logger.warning("pydantic-ai 拒绝越界附件路径 path=%r", storage_path)
        return None
    try:
        if not candidate.is_file():
            return None
        size = candidate.stat().st_size
        if size <= 0 or size > max_bytes:
            return None
        return candidate.read_bytes()
    except OSError:
        logger.warning("pydantic-ai 读取图片附件失败 path=%r", storage_path, exc_info=True)
        return None


def _load_image_parts_sync(
    *,
    attachment_ids: list[str],
    session: Any,
    user_id: int | None,
) -> list[tuple[bytes, str]]:
    """同步查库 + 读盘，返回 ``[(bytes, media_type), ...]``（严格按用户与会话隔离 + 魔数校验）。"""
    session_pk = getattr(session, "pk", None)
    if not attachment_ids or session_pk is None or user_id is None:
        return []

    from ..models import AgentAttachment

    rows = list(
        AgentAttachment.objects.filter(
            attachment_id__in=attachment_ids,
            session_id=session_pk,
            user_id=user_id,
        )
    )
    by_id = {str(r.attachment_id).lower(): r for r in rows}

    loaded: list[tuple[bytes, str]] = []
    total_bytes = 0
    for aid in attachment_ids:
        if len(loaded) >= MAX_IMAGES_PER_TURN:
            break
        row = by_id.get(aid)
        if row is None or not getattr(row, "storage_path", ""):
            continue
        declared_mime = _resolve_media_type(
            str(getattr(row, "mime", "") or ""), str(getattr(row, "filename", "") or "")
        )
        if declared_mime is None:
            continue
        declared_size = int(getattr(row, "size", 0) or 0)
        if declared_size > MAX_SINGLE_IMAGE_BYTES:
            continue
        raw = _safe_read_media_bytes(str(row.storage_path), max_bytes=MAX_SINGLE_IMAGE_BYTES)
        if raw is None:
            continue
        verified_mime = sniff_image_mime(raw)
        if verified_mime is None:
            logger.warning(
                "pydantic-ai 拒绝魔数不符的图片附件（疑似伪装文件）aid=%s declared=%s",
                aid,
                declared_mime,
            )
            continue
        if total_bytes + len(raw) > MAX_TOTAL_IMAGE_BYTES:
            break
        loaded.append((raw, verified_mime))
        total_bytes += len(raw)
    return loaded


async def build_user_prompt(
    clean_prompt: str,
    *,
    session: Any,
    user_id: int | None,
    isolated: bool,
) -> str | list[Any]:
    """把含图片附件引用的用户消息升级为 Pydantic AI 原生多模态 ``[str, BinaryContent, ...]``。

    无图片附件、``isolated=True`` 或读盘失败时均原样返回 ``clean_prompt``（零破坏、零抛错）。
    """
    if isolated:
        return clean_prompt
    attachment_ids = extract_attachment_ids(clean_prompt)
    if not attachment_ids:
        return clean_prompt

    try:
        images = await sync_to_async(_load_image_parts_sync, thread_sensitive=True)(
            attachment_ids=attachment_ids,
            session=session,
            user_id=user_id,
        )
    except (DatabaseError, RuntimeError):
        logger.debug("pydantic-ai 多模态图片直入降级为纯文本引用", exc_info=True)
        return clean_prompt

    if not images:
        return clean_prompt

    from pydantic_ai.messages import BinaryContent

    parts: list[Any] = [clean_prompt]
    for data, media_type in images:
        parts.append(BinaryContent(data=data, media_type=media_type))
    return parts


__all__ = [
    "DIRECT_IMAGE_MIMES",
    "MAX_IMAGES_PER_TURN",
    "MAX_SINGLE_IMAGE_BYTES",
    "MAX_TOTAL_IMAGE_BYTES",
    "build_user_prompt",
    "extract_attachment_ids",
    "sniff_image_mime",
]
