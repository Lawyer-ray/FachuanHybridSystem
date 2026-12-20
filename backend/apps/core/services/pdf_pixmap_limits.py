"""``Page.get_pixmap`` 的像素护栏：大幅面页按上限等比缩小，避免整页位图打爆内存。

## 为什么需要

热路径（OCR 渲染、表格几何裁图、页指纹、证据 / 回传件 OCR）都是「整页或整块渲染成
PNG 再送下游」。A4 在 300dpi 下约 2.5 千万像素；一张 A0 长卷、600dpi 拍照页或异常
超大 /MediaBox 的 PDF 轻松再乘几倍，单张 raw bitmap 就上 GB —— 进程不是变慢，是直接
OOM 被内核杀掉，日志里还看不出是哪一页。

## 缩的不是「随便小一点」，而是等比压到上限

像素数与 zoom 的平方成正比，所以按 ``sqrt(上限 / 估算像素)`` 缩 zoom，缩放后像素数
恰好落在上限上（因此下游 OCR / 量线只是分辨率低一档，仍能出结果，而不是「放弃这页」）。
裁剪框 ``clip``、色彩空间、``alpha`` 等语义原样透传，调用方拿到的仍是同一块区域、
同一种色彩空间，返回的仍是 ``pymupdf.Pixmap``，照旧 ``tobytes()`` / ``save()``。

估算口径：渲染区域（给了 ``clip`` 就用 clip 的宽高，否则 ``page.rect``）× zoom。
zoom 从调用方自己的参数推出（``dpi/72``，或 ``matrix`` 的缩放分量），不引入第二套默认值，
所以「没超限就一个参数都不改」—— 与原调用逐字等价。
"""

from __future__ import annotations

import logging
import math
import os
from typing import Any

import pymupdf as fitz

logger = logging.getLogger("apps.core.pdf_pixmap_limits")

#: 抬高上限的环境变量（测试 / 单机内存宽裕时用）；非法或非正值回落默认。
MAX_PIXMAP_PIXELS_ENV = "PDF_SPLIT_MAX_PIXMAP_PIXELS"
#: 默认上限：25_000_000 像素（RGB 约 75 MB raw），是 A4@300dpi 的量级。
DEFAULT_MAX_PIXMAP_PIXELS = 25_000_000
#: 没有任何 dpi / matrix 参数时 fitz 的默认 zoom（Identity 矩阵 = 72dpi）。
_BASE_DPI = 72.0


def _resolve_max_pixels(override: int | None) -> int:
    """上限优先级：显式入参 > 环境变量 > 默认值。"""
    if override is not None:
        return int(override)
    raw = os.environ.get(MAX_PIXMAP_PIXELS_ENV, "").strip()
    if raw:
        try:
            parsed = int(raw)
        except ValueError:
            parsed = 0
        if parsed > 0:
            return parsed
    return DEFAULT_MAX_PIXMAP_PIXELS


def _matrix_zoom(matrix: Any) -> tuple[float, float]:
    """``fitz.Matrix`` 的缩放分量。

    旋转矩阵的 ``a`` / ``d`` 可能是 0（如 90° 旋转），所以取 ``(a, b)`` / ``(c, d)``
    的模长：纯缩放时它就等于 ``a`` / ``d``，带旋转时仍是真实缩放。
    """
    zoom_x = math.hypot(float(matrix.a), float(matrix.b))
    zoom_y = math.hypot(float(matrix.c), float(matrix.d))
    return zoom_x or 1.0, zoom_y or 1.0


def _scale_matrix(matrix: Any, factor: float) -> fitz.Matrix:
    """按 ``factor`` 等比缩小矩阵（旋转分量同比例，平移 ``e`` / ``f`` 不动）。

    ``fitz.Matrix`` 的 4 参数形式是 shear 而非 2×2 矩阵，所以显式写满 6 个分量。
    """
    return fitz.Matrix(
        float(matrix.a) * factor,
        float(matrix.b) * factor,
        float(matrix.c) * factor,
        float(matrix.d) * factor,
        float(getattr(matrix, "e", 0.0)),
        float(getattr(matrix, "f", 0.0)),
    )


def _region_size(page: Any, clip: Any) -> tuple[float, float] | None:
    """渲染区域宽高（pt）：给了 ``clip`` 就用 clip，否则 ``page.rect``。

    测试桩（假页）量不出尺寸时返回 ``None``：宁可原样渲染，也不把护栏变成「拒渲染」。
    """
    region = clip if clip is not None else getattr(page, "rect", None)
    if region is None:
        return None
    try:
        return float(region.width), float(region.height)
    except (AttributeError, TypeError, ValueError):
        return None


def _zoom(dpi: float | None, matrix: Any) -> tuple[float, float]:
    """从调用方参数推 zoom：``dpi`` 优先语义与 fitz 一致（给了 dpi 时 matrix 被忽略）。"""
    if dpi is not None:
        return float(dpi) / _BASE_DPI, float(dpi) / _BASE_DPI
    if matrix is not None:
        return _matrix_zoom(matrix)
    return 1.0, 1.0


def _render(page: Any, *, dpi: float | None, matrix: Any, clip: Any, options: dict[str, Any]) -> Any:
    """按调用方原本的调用形状渲染：只传它自己给过的参数（不塞 ``None`` 占位）。

    为什么不给 ``get_pixmap`` 塞 ``matrix=None``：fitz 的 ``matrix`` 默认是 Identity
    而不是 None，显式传 None 会走进 displaylist 的矩阵构造。
    """
    kwargs: dict[str, Any] = dict(options)
    if dpi is not None:
        kwargs["dpi"] = dpi
    elif matrix is not None:
        kwargs["matrix"] = matrix
    if clip is not None:
        kwargs["clip"] = clip
    return page.get_pixmap(**kwargs)


def safe_get_pixmap(
    page: Any,
    *,
    dpi: float | None = None,
    matrix: Any = None,
    clip: Any = None,
    max_pixels: int | None = None,
    **pixmap_options: Any,
) -> Any:
    """渲染一页（或 ``clip`` 一块），估算像素超上限时等比缩小 zoom，返回 ``pymupdf.Pixmap``。

    ``pixmap_options``（``colorspace`` / ``alpha`` 等）原样透传给 ``page.get_pixmap``。
    未超限时调用参数与直接调 ``page.get_pixmap`` 完全一致；超限时记一条
    ``pdf_pixmap_scaled_down`` warning（含原参数 / 缩放后参数 / 估算像素），下游只需照旧
    ``tobytes()`` / ``save()``。
    """
    size = _region_size(page, clip)
    if size is None:
        return _render(page, dpi=dpi, matrix=matrix, clip=clip, options=pixmap_options)

    width, height = size
    zoom_x, zoom_y = _zoom(dpi, matrix)
    estimated = max(width, 0.0) * max(height, 0.0) * zoom_x * zoom_y
    limit = _resolve_max_pixels(max_pixels)
    if estimated <= limit or estimated <= 0.0:
        return _render(page, dpi=dpi, matrix=matrix, clip=clip, options=pixmap_options)

    factor = math.sqrt(limit / estimated)
    common: dict[str, Any] = {
        "limit_pixels": limit,
        "estimated_pixels": int(estimated),
        "scale": round(factor, 4),
        "region_pt": [round(width, 2), round(height, 2)],
        "clip": clip is not None,
    }
    if dpi is None and matrix is not None:
        scaled_matrix = _scale_matrix(matrix, factor)
        logger.warning(
            "pdf_pixmap_scaled_down",
            extra={
                **common,
                "matrix": [round(float(matrix.a), 4), round(float(matrix.d), 4)],
                "scaled_matrix": [round(float(scaled_matrix.a), 4), round(float(scaled_matrix.d), 4)],
            },
        )
        return _render(page, dpi=None, matrix=scaled_matrix, clip=clip, options=pixmap_options)

    base_dpi = float(dpi) if dpi is not None else _BASE_DPI
    scaled_dpi = base_dpi * factor
    logger.warning(
        "pdf_pixmap_scaled_down",
        extra={**common, "dpi": base_dpi, "scaled_dpi": round(scaled_dpi, 2)},
    )
    return _render(page, dpi=scaled_dpi, matrix=None, clip=clip, options=pixmap_options)
