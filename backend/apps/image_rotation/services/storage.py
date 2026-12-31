"""Business logic services."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.utils import timezone

from apps.core.filesystem.upload_paths import MediaEntity


def export_rel_path(filename: str) -> str:
    """导出文件在 media 下的相对路径（flat，兼容旧版即时导出）。"""
    return f"{MediaEntity.IMAGE_ROTATION}/{filename}"


def job_export_rel_path(job_id: str, filename: str) -> str:
    """任务专属导出路径：``image_rotation/jobs/{job_id}/exports/{filename}``。"""
    return f"{MediaEntity.IMAGE_ROTATION}/jobs/{job_id}/exports/{filename}"


def job_export_url_prefix(job_id: str) -> str:
    """任务专属导出 URL 前缀（含 media 前缀）。"""
    return f"{settings.MEDIA_URL}{job_export_rel_path(str(job_id), '')}"


def build_zip_filename(*, prefix: str = "rotated_images") -> str:
    timestamp = timezone.localtime().strftime("%Y%m%d_%H%M%S")
    unique_id = uuid.uuid4().hex[:8]
    return f"{prefix}_{timestamp}_{unique_id}.zip"


def build_pdf_filename(*, prefix: str = "rotated_pages") -> str:
    timestamp = timezone.localtime().strftime("%Y%m%d_%H%M%S")
    unique_id = uuid.uuid4().hex[:8]
    return f"{prefix}_{timestamp}_{unique_id}.pdf"


def to_media_url(filename: str) -> str:
    return f"{settings.MEDIA_URL}{MediaEntity.IMAGE_ROTATION}/{filename}"
