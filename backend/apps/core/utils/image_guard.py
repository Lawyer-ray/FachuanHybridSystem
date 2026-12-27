"""PIL 解码炸弹统一预检（B-INJ-21）。

Pillow 的 ``Image.open`` 只在像素数超过 ``2 × Image.MAX_IMAGE_PIXELS``（默认
≈178M）时才抛 ``DecompressionBombError``；``MAX_IMAGE_PIXELS`` 到 2 倍之间只发
``DecompressionBombWarning`` 然后仍然解码，``convert("RGB")`` 会把几百 MB 位图
铺开。不同模块此前各自判断（有的用 40M、有的直接交给 Pillow 默认、有的忘了）。

本模块提供统一 helper：``open_image_checked`` 在 **只读头、未解码** 的阶段检查
像素数并拒绝超限，调用方只需把 ``Image.open(io.BytesIO(x))`` 换成
``open_image_checked(x)``。默认上限与身份证识别/证件合成的既有口径一致：40M
像素（A4 300dpi 扫描约 8.7M，40M 仍很宽裕）。

``check_image_pixels`` 也暴露出来，供已经自行 ``Image.open`` 的路径复用。
"""

from __future__ import annotations

import io
from typing import Any

#: 默认单图像素上限（与 `identity_extraction.ocr.MAX_RENDER_PIXELS`、
#: `IdCardMergeService.MAX_IMAGE_PIXELS` 同口径）。
DEFAULT_MAX_IMAGE_PIXELS = 40_000_000


def check_image_pixels(image: Any, *, max_pixels: int | None = None, context: str = "image") -> None:
    """检查一张已打开（仅读头）的 PIL Image 像素数；超限抛 ``ValueError``。

    只看 ``width * height``（Pillow 在 ``open()`` 时已读头填好，不解码像素）。
    """
    limit = DEFAULT_MAX_IMAGE_PIXELS if max_pixels is None else max_pixels
    if limit <= 0:
        return
    try:
        width = int(image.width)
        height = int(image.height)
    except (AttributeError, TypeError, ValueError):
        return
    if width > 0 and height > 0 and width * height > limit:
        raise ValueError(f"{context} 像素数 {width}x{height} 超过上限 {limit}，拒绝解码")


def open_image_checked(
    source: bytes | Any,
    *,
    max_pixels: int | None = None,
    context: str = "image",
) -> Any:
    """``Image.open`` 的统一安全入口：读头后先做像素上限预检再返回 Image。

    ``source`` 可以是 bytes（内部包 ``BytesIO``）或已打开的文件句柄。调用方仍应
    ``with`` 或 ``close()`` 释放——与直接 ``Image.open`` 的用法一致。
    """
    from PIL import Image

    handle = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source
    image = Image.open(handle)
    check_image_pixels(image, max_pixels=max_pixels, context=context)
    return image


__all__ = ["DEFAULT_MAX_IMAGE_PIXELS", "check_image_pixels", "open_image_checked"]
