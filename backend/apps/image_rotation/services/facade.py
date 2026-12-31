"""Business logic services."""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any, ClassVar

from apps.core.exceptions import ValidationException
from apps.core.services.storage_service import sanitize_upload_filename

from . import validation
from .export import generate_pdf, generate_zip
from .transform import clean_image, normalize_rotation, resize_to_paper_size, rotate_image_for_output

logger = logging.getLogger("apps.image_rotation")


class ImageRotationService:
    SUPPORTED_FORMATS: ClassVar = {"jpeg", "jpg", "png"}
    MAX_FILE_SIZE = 20 * 1024 * 1024

    EXIF_ORIENTATION_TAG = 0x0112

    PAPER_SIZES: ClassVar = {
        "original": None,
        "a4": (210, 297),
        "a3": (297, 420),
        "letter": (216, 279),
    }

    DEFAULT_DPI = 150

    def export_images(
        self,
        images: list[dict[str, Any]],
        paper_size: str = "original",
        rename_map: dict[str, str] | None = None,
        job_id: str | None = None,
    ) -> dict[str, Any]:
        if not images:
            return {"success": False, "message": "没有图片需要导出"}

        processed_images, errors = self._process_all_images(images, paper_size, rename_map)

        if not processed_images:
            return {"success": False, "message": "所有图片处理失败", "errors": errors}

        try:
            zip_url = generate_zip(processed_images=processed_images, job_id=job_id)
            result: dict[str, Any] = {"success": True, "zip_url": zip_url}
            if errors:
                result["warnings"] = errors
            return result
        except Exception as e:
            logger.exception("ZIP 生成失败: %s", e)
            return {"success": False, "message": f"ZIP 生成失败: {e!s}"}

    def _process_all_images(
        self,
        images: list[dict[str, Any]],
        paper_size: str,
        rename_map: dict[str, str] | None,
    ) -> tuple[list[tuple[str, bytes, str]], list[str]]:
        """处理所有图片,返回 (processed_images, errors)"""
        processed_images: list[tuple[str, bytes, str]] = []
        errors: list[str] = []

        for idx, image_item in enumerate(images):
            try:
                result = self._process_single_image(image_item, paper_size)
                if result:
                    filename, image_bytes, img_format = result
                    if rename_map and filename in rename_map and rename_map[filename]:
                        # 安全审计（2026-10-19）：rename_map 目标名同样来自客户端，
                        # 进入 ZIP 条目前用 sanitize_upload_filename(Path(name).name) 清洗
                        filename = sanitize_upload_filename(Path(rename_map[filename]).name)
                    processed_images.append((filename, image_bytes, img_format))
            except ValidationException as e:
                errors.append(f"{image_item.get('filename', f'图片{idx + 1}')}: {e.message}")
            except Exception as e:
                logger.exception("处理图片失败: %s", e, extra={"file_name": image_item.get("filename")})
                errors.append(f"{image_item.get('filename', f'图片{idx + 1}')}: 处理失败")

        return processed_images, errors

    def export_as_pdf(
        self, pages: list[dict[str, Any]], paper_size: str = "original", job_id: str | None = None
    ) -> dict[str, Any]:
        if not pages:
            return {"success": False, "message": "没有页面需要导出"}

        processed_images: list[tuple[bytes, int]] = []
        errors: list[str] = []

        for idx, page_item in enumerate(pages):
            try:
                page_result = self._process_page_for_pdf(page_item, paper_size)
                if page_result:
                    processed_images.append(page_result)
            except ValidationException as e:
                errors.append(f"{page_item.get('filename', f'页面{idx + 1}')}: {e.message}")
            except Exception as e:
                logger.exception("处理页面失败: %s", e, extra={})
                errors.append(f"{page_item.get('filename', f'页面{idx + 1}')}: 处理失败")

        if not processed_images:
            return {"success": False, "message": "所有页面处理失败", "errors": errors}

        try:
            pdf_url = generate_pdf(processed_images=processed_images, job_id=job_id)
            result = {"success": True, "pdf_url": pdf_url}
            if errors:
                result["warnings"] = errors
            return result
        except Exception as e:
            logger.exception("PDF 生成失败: %s", e)
            return {"success": False, "message": f"PDF 生成失败: {e!s}"}

    def _process_single_image(
        self, image_item: dict[str, Any], paper_size: str = "original"
    ) -> tuple[str, bytes, str] | None:
        filename = image_item.get("filename", "")
        data = image_item.get("data", "")
        img_format = image_item.get("format", "jpeg")
        rotation = image_item.get("rotation", 0)

        normalized_format = validation.validate_image_format(
            img_format=img_format,
            supported_formats=self.SUPPORTED_FORMATS,
        )

        image_bytes = validation.decode_base64_payload(data)
        validation.validate_file_size(image_bytes=image_bytes, max_file_size=self.MAX_FILE_SIZE)

        processed_bytes = clean_image(
            image_bytes,
            img_format=normalized_format,
            exif_orientation_tag=self.EXIF_ORIENTATION_TAG,
        )

        # 应用手动旋转（前端给的是**顺时针**角度）
        # 2026-11-23 审计修复（P11-03）：这里原先又写了一次 `(-rotation) % 360`，
        # 而 rotate_image_for_output 内部已经用 to_pil_angle() 做过「顺时针 → PIL 逆时针」的
        # 唯一转换（apps/image_rotation/services/transform/angles.py 明确要求只在此处转换），
        # 两次取反相互抵消成「再反转」→ /export 的 90°/270° 结果与界面方向相反。
        # 语义约定：传进来的 rotation 就是界面/ONNX 的顺时针角，直接交给下游。
        # S27-19（2026-11-23 二轮审计）：原判据写成 `rotation in (90, 180, 270)`，只认这三个
        # 字面值——ONNX 输出的 -90/-270（angles.py:5-6 明确列举）与手动累加越过 360 的角（450）
        # 都被静默当成「不旋转」。现在先归一到 0/90/180/270 再决定是否旋转。
        normalized_rotation = normalize_rotation(rotation)
        if normalized_rotation:
            processed_bytes = rotate_image_for_output(
                processed_bytes,
                rotation=normalized_rotation,
                img_format=normalized_format,
            )

        if paper_size != "original":
            processed_bytes = resize_to_paper_size(
                processed_bytes,
                paper_size=paper_size,
                paper_sizes=self.PAPER_SIZES,  # type: ignore[arg-type]
                dpi=self.DEFAULT_DPI,
            )

        output_format = "jpeg" if normalized_format in ("jpg", "jpeg") else normalized_format
        return filename, processed_bytes, output_format

    def _process_page_for_pdf(
        self, page_item: dict[str, Any], paper_size: str = "original"
    ) -> tuple[bytes, int] | None:
        data = page_item.get("data", "")
        rotation = page_item.get("rotation", 0)

        image_bytes = validation.decode_base64_payload(data)

        rotation = normalize_rotation(rotation)

        if paper_size != "original":
            image_bytes = resize_to_paper_size(
                image_bytes,
                paper_size=paper_size,
                paper_sizes=self.PAPER_SIZES,  # type: ignore[arg-type]
                dpi=self.DEFAULT_DPI,
            )

        return image_bytes, rotation

    def _get_unique_filename(self, filename: str, used_names: dict[str, int]) -> str:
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
