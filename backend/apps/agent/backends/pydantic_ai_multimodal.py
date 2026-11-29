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
4. **像素闸门**：长边超过 ``MAX_EDGE_PX``（与 ``attachment_render/types.py`` 页图渲染同源，
   默认 ``1568px``）的图，只读文件头量出宽高后**跳过并提示**，不在这里转档。
   为什么选「跳过+提示」而不是「转档」：转档要引一条 Pillow 降采样 + 重编码链路
   （``attachment_render.render_image`` 已有一份，走工具路径时用），直入路径本来是为了
   省掉一次工具往返，再养一份转档代码是本末倒置；而且 4000 万像素的图就算塞进去，
   上游也会先缩回 1568px，白花 token 还把合同小字糊掉。提示模型「图太大，请压缩重传
   或用工具读取」，比让它对着一张缩糊的图猜条款安全。
5. **跳过必提示**：任何一条没进视觉上下文的引用（id 查不到、``storage_path`` 为空、
   读写失败、体积/像素超限、魔数不符）都要落进 ``skip_notices`` 回写提示词——
   静默跳过会让模型以为「我看过了，图上没写」，这是最贵的一种幻觉。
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


def _max_edge_px() -> int:
    """直入图片的长边上限，与页图渲染共用同一个口径（``attachment_render.types.MAX_EDGE_PX``）。

    懒导入而不是模块级导入：``attachment_render`` 的包 ``__init__`` 会把 pdf/image/cache
    子模块一起拉起来，而本模块在 backend 注册表导入时就被加载（services 层一贯懒导入，
    同款见 ``services/attachments.py``）。这条路径只在真有图片要直入时走一次。
    """
    from ..services.attachment_render.types import MAX_EDGE_PX

    return MAX_EDGE_PX


def probe_image_edge(data: bytes) -> tuple[int, int] | None:
    """只读文件头解析图片宽高 ``(width, height)``，解不出返回 ``None``。

    为什么只读头：闸门在「已读盘、未发包」之间决定要不要跳过，为量个尺寸把一张
    16k×16k 的扫描件交给 Pillow 打开，本身就是一次内存放大事故。四种格式的尺寸都在
    文件头几百字节内：PNG 的 IHDR、JPEG 的第一个 SOF、GIF 的逻辑屏、WebP 的
    VP8/VP8L/VP8X 容器头。
    """
    if len(data) < 16:
        return None
    # PNG：8 字节签名 + 4 字节块长 + 4 字节块类型，IHDR 的宽高紧跟其后
    if data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR" and len(data) >= 24:
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    # GIF：逻辑屏宽高在 6..10（小端）。帧可以比逻辑屏大，但逻辑屏已足够做上限判断
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return _probe_webp_edge(data)
    if data.startswith(b"\xff\xd8\xff"):
        return _probe_jpeg_edge(data)
    return None


def _probe_jpeg_edge(data: bytes) -> tuple[int, int] | None:
    """扫描 JPEG 段表找到第一个 SOFn（宽在段内 +7..+9，高在 +5..+7）。"""
    pos = 2  # 跳过 SOI
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        if marker == 0xFF:  # 填充字节
            pos += 1
            continue
        # 无载荷段：TEM / RSTn / SOI
        if marker in (0x01, 0xD8) or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        # SOS 之后是熵编码数据、EOI 之后没有 SOF：都没必要再扫
        if marker in (0xDA, 0xD9):
            return None
        seg_len = int.from_bytes(data[pos + 2 : pos + 4], "big")
        if seg_len < 2:
            return None
        # SOF0..SOF15 里 0xC4(DHT)/0xC8(JPG)/0xCC(DAC) 不是 SOF
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            if pos + 9 > len(data):
                return None
            height = int.from_bytes(data[pos + 5 : pos + 7], "big")
            width = int.from_bytes(data[pos + 7 : pos + 9], "big")
            return width, height
        pos += 2 + seg_len
    return None


def _probe_webp_edge(data: bytes) -> tuple[int, int] | None:
    """WebP 三种容器头：VP8X（24 位画布减一）、VP8L（14 位有损）、VP8（帧头 14 位）。"""
    chunk = data[12:16]
    if chunk == b"VP8X" and len(data) >= 30:
        return int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
    if chunk == b"VP8L" and len(data) >= 25 and data[20] == 0x2F:
        bits = int.from_bytes(data[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    if chunk == b"VP8 " and len(data) >= 30 and data[23:26] == b"\x9d\x01\x2a":
        return int.from_bytes(data[26:28], "little") & 0x3FFF, int.from_bytes(data[28:30], "little") & 0x3FFF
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


def _sanitize_filename(name: str) -> str:
    """清理附件文件名里的括号与换行符，防伪造引用块注入提示词。"""
    cleaned = re.sub(r"[\r\n\[\]]+", " ", name or "").strip()
    return re.sub(r"\s+", " ", cleaned)[:120] or "attachment"


def _load_image_parts_sync(
    *,
    attachment_ids: list[str],
    session: Any,
    user_id: int | None,
) -> tuple[list[tuple[bytes, str]], list[str]]:
    """同步查库 + 读盘，返回 ``([(bytes, media_type), ...], skip_notices)``（严格隔离 + 魔数校验）。"""
    session_pk = getattr(session, "pk", None)
    if not attachment_ids or session_pk is None or user_id is None:
        return [], []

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
    skip_notices: list[str] = []
    total_bytes = 0
    max_edge = _max_edge_px()
    for aid in attachment_ids:
        row = by_id.get(aid)
        if row is None:
            # id 拼错 / 跨会话 / 跨律师：根本没读到字节，静默跳过等于骗模型「图已经看过了」
            skip_notices.append(f"{aid}（引用未找到：附件不存在、不属于本会话或不属于当前账号）")
            continue
        safe_name = _sanitize_filename(str(getattr(row, "filename", "") or aid))
        if not str(getattr(row, "storage_path", "") or ""):
            skip_notices.append(f"{safe_name}（附件文件路径为空，文件未落盘或已被清理）")
            continue
        declared_mime = _resolve_media_type(
            str(getattr(row, "mime", "") or ""), str(getattr(row, "filename", "") or "")
        )
        if declared_mime is None:
            continue
        if len(loaded) >= MAX_IMAGES_PER_TURN:
            skip_notices.append(f"{safe_name}（超过单轮最多 {MAX_IMAGES_PER_TURN} 张直入上限）")
            continue
        declared_size = int(getattr(row, "size", 0) or 0)
        if declared_size > MAX_SINGLE_IMAGE_BYTES:
            skip_notices.append(f"{safe_name}（单图超过 {MAX_SINGLE_IMAGE_BYTES // (1024 * 1024)} MiB 上限）")
            continue
        raw = _safe_read_media_bytes(str(row.storage_path), max_bytes=MAX_SINGLE_IMAGE_BYTES)
        if raw is None:
            skip_notices.append(f"{safe_name}（文件不可读或超出体积上限）")
            continue
        verified_mime = sniff_image_mime(raw)
        if verified_mime is None:
            logger.warning(
                "pydantic-ai 拒绝魔数不符的图片附件（疑似伪装文件）aid=%s declared=%s",
                aid,
                declared_mime,
            )
            skip_notices.append(f"{safe_name}（文件头非有效 PNG/JPEG/WEBP/GIF 图片）")
            continue
        edge = probe_image_edge(raw)
        if edge is not None and max(edge) > max_edge:
            # 只读头量尺寸后跳过（不转档，理由见模块 docstring 第 4 条）
            skip_notices.append(f"{safe_name}（{edge[0]}×{edge[1]}px，长边超过 {max_edge}px 直入上限，请压缩后重传）")
            continue
        if total_bytes + len(raw) > MAX_TOTAL_IMAGE_BYTES:
            # 用 continue 而非 break：允许后续体积更小的图片继续直入
            skip_notices.append(f"{safe_name}（超出单轮图片总大小上限）")
            continue
        loaded.append((raw, verified_mime))
        total_bytes += len(raw)
    return loaded, skip_notices


async def build_user_prompt(
    clean_prompt: str,
    *,
    session: Any,
    user_id: int | None,
    isolated: bool,
) -> str | list[Any]:
    """把含图片附件引用的用户消息升级为 Pydantic AI 原生多模态 ``[str, BinaryContent, ...]``。

    无图片附件、``isolated=True`` 或读盘失败时均原样返回 ``clean_prompt``；若有图片因超限或
    魔数校验被跳过，显式在文本中提示模型，避免模型误以为已经看到被跳过的图片。
    """
    if isolated:
        return clean_prompt
    attachment_ids = extract_attachment_ids(clean_prompt)
    if not attachment_ids:
        return clean_prompt

    try:
        result = await sync_to_async(_load_image_parts_sync, thread_sensitive=True)(
            attachment_ids=attachment_ids,
            session=session,
            user_id=user_id,
        )
    except (DatabaseError, RuntimeError):
        logger.debug("pydantic-ai 多模态图片直入降级为纯文本引用", exc_info=True)
        return clean_prompt

    # 兼容单测直接 monkeypatch `_load_image_parts_sync` 返回 list[(bytes, mime)]
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], list):
        images, skip_notices = result
    else:
        images, skip_notices = list(result), []

    prompt_text = clean_prompt
    if skip_notices:
        joined = "；".join(skip_notices)
        prompt_text = (
            f"{clean_prompt}\n\n"
            f"[系统提示：以下图片附件未直入本轮视觉上下文，请勿假定已看到其画面；"
            f"如需查看请提示用户压缩或使用工具读取：{joined}]"
        )

    if not images:
        return prompt_text

    from pydantic_ai.messages import BinaryContent

    parts: list[Any] = [prompt_text]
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
    "probe_image_edge",
    "sniff_image_mime",
]
