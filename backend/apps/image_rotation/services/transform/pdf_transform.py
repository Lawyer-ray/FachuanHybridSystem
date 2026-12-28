"""Business logic services."""

import io
import logging

from PIL import Image

from .angles import to_pil_angle

logger = logging.getLogger(__name__)


def apply_rotation_for_pdf(image_bytes: bytes, rotation: int) -> bytes:
    pil_angle = to_pil_angle(rotation)

    if pil_angle == 0:
        try:
            from apps.core.utils.image_guard import open_image_checked

            img: Image.Image = open_image_checked(image_bytes, context="pdf-image")
            if img.format == "JPEG":
                return image_bytes
            output = io.BytesIO()
            img = _ensure_rgb(img)
            img.save(output, format="JPEG", quality=85, optimize=True)
            return output.getvalue()
        except Exception:
            logger.exception("pdf_transform.apply_rotation_for_pdf: 图片转 JPEG 失败")

            return image_bytes

    try:
        from apps.core.utils.image_guard import open_image_checked

        img2: Image.Image = open_image_checked(image_bytes, context="pdf-image-rotate")
        img2 = img2.rotate(pil_angle, expand=True)

        output = io.BytesIO()
        img2 = _ensure_rgb(img2)
        img2.save(output, format="JPEG", quality=85, optimize=True)
        return output.getvalue()
    except Exception as e:
        logger.warning("图片旋转失败,使用原始图片: %s", e)
        return image_bytes


def _ensure_rgb(img: Image.Image) -> Image.Image:
    if img.mode in ("RGBA", "P"):
        background = Image.new("RGB", img.size, (255, 255, 255))
        if img.mode == "RGBA":
            background.paste(img, mask=img.split()[3])
        else:
            background.paste(img)
        return background
    if img.mode != "RGB":
        return img.convert("RGB")
    return img
