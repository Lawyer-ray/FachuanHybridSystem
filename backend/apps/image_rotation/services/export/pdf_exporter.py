"""Business logic services."""

import io
import logging
from pathlib import Path
from typing import Any

import pymupdf as fitz
from PIL import Image

from apps.image_rotation.services import storage
from apps.image_rotation.services.transform import apply_rotation_for_pdf

logger = logging.getLogger("apps.image_rotation")


def generate_pdf(*, processed_images: list[tuple[bytes, int]], job_id: str | None = None) -> str:  # pragma: no cover
    from django.core.files.base import ContentFile
    from django.core.files.storage import default_storage

    pdf_filename = storage.build_pdf_filename()
    pdf_bytes = _create_pdf_from_images(processed_images)

    rel_path = storage.job_export_rel_path(job_id, pdf_filename) if job_id else storage.export_rel_path(pdf_filename)
    saved_path = default_storage.save(rel_path, ContentFile(pdf_bytes))

    logger.info(
        "PDF 文件生成成功",
        extra={
            "rel_path": saved_path,
            "page_count": len(processed_images),
        },
    )
    if job_id:
        return f"{storage.settings.MEDIA_URL}{saved_path}"
    return storage.to_media_url(Path(saved_path).name)


def _create_pdf_from_images(images: list[tuple[bytes, int]]) -> Any:  # pragma: no cover
    pdf_doc = fitz.open()
    try:
        for image_bytes, rotation in images:
            from apps.core.utils.image_guard import open_image_checked

            rotated_image_bytes = apply_rotation_for_pdf(image_bytes, rotation)
            img = open_image_checked(rotated_image_bytes, context="image-rotation-pdf-export")
            img_w, img_h = img.size
            # 使用 A4 点数 (595×842)，保持图片宽高比居中
            page_w, page_h = 595, 842
            scale = min(page_w / img_w, page_h / img_h)
            draw_w = img_w * scale
            draw_h = img_h * scale
            x0 = (page_w - draw_w) / 2
            y0 = (page_h - draw_h) / 2
            page = pdf_doc.new_page(width=page_w, height=page_h)
            rect = fitz.Rect(x0, y0, x0 + draw_w, y0 + draw_h)
            page.insert_image(rect, stream=rotated_image_bytes)
        return pdf_doc.tobytes()
    finally:
        pdf_doc.close()
