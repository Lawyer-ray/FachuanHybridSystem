"""会话产物：MCP 的二进制结果在进入模型前转为受权附件，不把票据写进历史。"""

from __future__ import annotations

import base64
import logging
import mimetypes
from pathlib import Path
from typing import Any
from uuid import UUID

from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError
from django.http import FileResponse

from apps.core.exceptions import ValidationException
from apps.core.filesystem.upload_paths import MediaEntity, sanitize_filename
from apps.core.services.storage_service import delete_media_file, save_uploaded_file

from ..models import AgentAttachment, AgentSession
from .attachments import MAX_SIZE_BYTES, get_attachment_for_user

logger = logging.getLogger(__name__)
_ARTIFACT_EXTENSIONS = [".pdf", ".docx", ".xlsx", ".doc", ".xls", ".zip", ".txt", ".png", ".jpg", ".jpeg"]


def save_artifact(*, session: AgentSession, user_id: int | None, result: dict[str, Any]) -> dict[str, Any]:
    """只接受有属主的真实会话；格式/尺寸不合法时不回显二进制，也不重做上游写操作。"""
    if user_id is None or session.user_id != user_id or not session.pk:
        raise ValueError("未绑定会话")
    encoded = result.get("data_base64")
    if not isinstance(encoded, str) or not encoded or len(encoded) > 4 * ((MAX_SIZE_BYTES + 2) // 3):
        raise ValueError("文件无效或过大")
    name = sanitize_filename(Path(str(result.get("filename") or "").replace("\\", "/")).name)
    payload = base64.b64decode(encoded, validate=True)
    if not payload or len(payload) > MAX_SIZE_BYTES:
        raise ValueError("文件无效或过大")
    path, filename = save_uploaded_file(
        uploaded_file=SimpleUploadedFile(name, payload, content_type=mimetypes.guess_type(name)[0] or ""),
        rel_dir=MediaEntity.AGENT_ATTACHMENTS,
        allowed_extensions=_ARTIFACT_EXTENSIONS,
        max_size_bytes=MAX_SIZE_BYTES,
    )
    try:
        attachment = AgentAttachment.objects.create(
            session=session,
            user_id=user_id,
            filename=filename,
            storage_path=path,
            mime=mimetypes.guess_type(filename)[0] or "",
            size=len(payload),
        )
    except (DatabaseError, ValueError):
        delete_media_file(path)
        raise
    return {
        "artifact_id": str(attachment.attachment_id),
        "filename": filename,
        "size": attachment.size,
        "status": "ready",
    }


def deliver_artifact(*, session: AgentSession, user_id: int | None, result: dict[str, Any]) -> dict[str, Any]:
    try:
        return save_artifact(session=session, user_id=user_id, result=result)
    except (ValidationException, ValueError, DatabaseError, OSError) as exc:
        logger.warning("会话产物保存失败 kind=%s", type(exc).__name__)
        return {
            "status": "delivery_failed",
            "error": "文件未交付，请核对来源、文件格式及 20 MB 上限。不要自动重复生成。",
        }


def download_attachment(*, session_id: UUID, attachment_id: UUID, user_id: int | None) -> FileResponse | None:
    attachment = get_attachment_for_user(attachment_id=str(attachment_id), user_id=user_id)
    if not attachment or attachment.session.session_id != session_id or not attachment.storage_path:
        return None
    try:
        stream = default_storage.open(attachment.storage_path, "rb")
    except FileNotFoundError:
        return None
    response = FileResponse(
        stream, as_attachment=True, filename=attachment.filename, content_type="application/octet-stream"
    )
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response
