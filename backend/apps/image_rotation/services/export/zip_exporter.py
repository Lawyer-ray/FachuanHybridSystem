"""Business logic services."""

from __future__ import annotations

import io
import logging
import uuid
import zipfile
from pathlib import Path

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

from apps.core.services.storage_service import sanitize_upload_filename
from apps.image_rotation.services import storage

logger = logging.getLogger("apps.image_rotation")


def generate_zip(
    *, processed_images: list[tuple[str, bytes, str]], job_id: str | None = None
) -> str:  # pragma: no cover
    zip_filename = storage.build_zip_filename()

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        used_names: dict[str, int] = {}
        for filename, image_bytes, _img_format in processed_images:
            # 安全审计（2026-10-19）：ZIP 条目名来自客户端（含 rename_map 改名），
            # 未清洗直接 writestr 会产生 "../" 路径穿越条目（zip-slip），
            # 统一用 sanitize_upload_filename(Path(name).name) 收敛为安全文件名
            safe_filename = sanitize_upload_filename(Path(filename).name)
            unique_filename = _get_unique_filename(safe_filename, used_names)
            zf.writestr(unique_filename, image_bytes)

    rel_path = storage.job_export_rel_path(job_id, zip_filename) if job_id else storage.export_rel_path(zip_filename)
    default_storage.save(rel_path, ContentFile(buffer.getvalue()))

    logger.info(
        "ZIP 文件生成成功",
        extra={
            "rel_path": rel_path,
            "file_count": len(processed_images),
        },
    )
    if job_id:
        return f"{storage.settings.MEDIA_URL}{rel_path}"
    return storage.to_media_url(zip_filename)


def _get_unique_filename(filename: str, used_names: dict[str, int]) -> str:
    if not filename:
        filename = f"image_{uuid.uuid4().hex[:8]}.jpg"

    if filename not in used_names:
        used_names[filename] = 1
        return filename

    name_parts = filename.rsplit(".", 1)
    if len(name_parts) == 2:
        base_name, ext = name_parts
    else:
        base_name = filename
        ext = ""

    count = used_names[filename]
    used_names[filename] = count + 1

    if ext:
        return f"{base_name}_{count}.{ext}"
    return f"{base_name}_{count}"
