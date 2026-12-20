"""图片与坐标校验。"""

from pathlib import Path
from typing import Any

import numpy as np
from django.core.files.uploadedfile import UploadedFile
from numpy.typing import NDArray


def is_temp_media_path(path: str) -> bool:
    """只接受身份证合并临时目录（temp/）下的图片相对路径，拒绝读取其他 media 文件。"""
    normalized = (path or "").strip().lstrip("/")
    if normalized.startswith("media/"):
        normalized = normalized[len("media/") :]
    parts = [part for part in normalized.split("/") if part]
    return len(parts) >= 2 and parts[0] == "temp" and ".." not in parts


def validate_image_format(
    image: UploadedFile,
    *,
    supported_formats: set[str],
    supported_extensions: set[str],
) -> dict[str, Any] | None:
    content_type = getattr(image, "content_type", None)
    if content_type and content_type.lower() not in supported_formats:
        return {
            "success": False,
            "error": "INVALID_IMAGE_FORMAT",
            "message": "不支持的图片格式: %(ct)s，请上传 JPG 或 PNG 格式" % {"ct": content_type},
        }

    filename = getattr(image, "name", "")
    if filename:
        ext = Path(filename).suffix
        if ext.lower() not in supported_extensions:
            return {
                "success": False,
                "error": "INVALID_IMAGE_FORMAT",
                "message": "不支持的文件扩展名: %(ext)s，请上传 JPG 或 PNG 格式" % {"ext": ext},
            }
    return None


def validate_image_upload_size(image: Any, name: str, *, max_size_bytes: int) -> dict[str, Any] | None:
    size = int(getattr(image, "size", 0) or 0)
    if size > max_size_bytes:
        return {
            "success": False, "error": "FILE_TOO_LARGE",
            "message": f"{name}图片过大（{size / (1024 * 1024):.1f}MB），请上传不超过 {max_size_bytes // (1024 * 1024)}MB 的图片",
        }
    return None


def validate_image_size(
    image: NDArray[np.uint8], name: str, *, min_image_size: int, max_image_pixels: int | None = None
) -> dict[str, Any] | None:
    height, width = image.shape[:2]
    if width < min_image_size or height < min_image_size:
        return {
            "success": False,
            "error": "IMAGE_TOO_SMALL",
            "message": "%(name)s图片分辨率太低 (%(w)sx%(h)s)，请上传更高分辨率的图片"
            % {"name": name, "w": width, "h": height},
        }
    if max_image_pixels is not None and width * height > max_image_pixels:
        return {
            "success": False, "error": "IMAGE_TOO_LARGE",
            "message": "%(name)s图片分辨率过高 (%(w)sx%(h)s)，请上传像素更少的图片" % {"name": name, "w": width, "h": height},
        }
    return None


def order_corners(corners: NDArray[np.float32]) -> NDArray[np.float32]:
    corners = corners.astype(np.float32)
    sum_coords = corners[:, 0] + corners[:, 1]
    diff_coords = corners[:, 0] - corners[:, 1]

    ordered = np.zeros((4, 2), dtype=np.float32)
    ordered[0] = corners[np.argmin(sum_coords)]
    ordered[2] = corners[np.argmax(sum_coords)]
    ordered[1] = corners[np.argmax(diff_coords)]
    ordered[3] = corners[np.argmin(diff_coords)]
    return ordered


# 角点坐标上界：坐标跨度直接决定透视变换输出尺寸，不设界会让单次请求申请无界图像缓冲（OOM）
MAX_CORNER_COORDINATE = 10000


def validate_corners(corners: list[list[int]]) -> str | None:
    if not corners or len(corners) != 4:
        return "必须提供 4 个角点坐标"

    for i, point in enumerate(corners):
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            return "第 %(n)s 个点格式无效，应为 [x, y]" % {"n": i + 1}

        try:
            x, y = int(point[0]), int(point[1])
            if x < 0 or y < 0:
                return "第 %(n)s 个点坐标不能为负数" % {"n": i + 1}
            if x > MAX_CORNER_COORDINATE or y > MAX_CORNER_COORDINATE:
                return "第 %(n)s 个点坐标超出上限 %(max)s" % {"n": i + 1, "max": MAX_CORNER_COORDINATE}
        except (TypeError, ValueError):
            return "第 %(n)s 个点坐标必须为数字" % {"n": i + 1}

    corners_np = np.array(corners, dtype=np.float32)
    ordered = order_corners(corners_np)

    if not is_convex_quadrilateral(ordered):
        return "四角坐标不构成凸四边形"

    return None


def is_convex_quadrilateral(corners: NDArray[np.float32]) -> bool:
    n = len(corners)
    if n != 4:
        return False

    cross_products = []
    for i in range(n):
        p1 = corners[i]
        p2 = corners[(i + 1) % n]
        p3 = corners[(i + 2) % n]

        v1 = p2 - p1
        v2 = p3 - p2

        cross = v1[0] * v2[1] - v1[1] * v2[0]
        cross_products.append(cross)

    positive_count = sum(1 for cp in cross_products if cp > 1e-6)
    negative_count = sum(1 for cp in cross_products if cp < -1e-6)
    return positive_count == 4 or negative_count == 4
