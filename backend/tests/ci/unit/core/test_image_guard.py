"""B-INJ-21：PIL 解码炸弹统一预检 helper。"""

from __future__ import annotations

import io

import pytest
from PIL import Image

from apps.core.utils.image_guard import DEFAULT_MAX_IMAGE_PIXELS, check_image_pixels, open_image_checked


def _png_bytes(width: int, height: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


class TestImageGuard:
    def test_small_image_passes(self) -> None:
        with open_image_checked(_png_bytes(10, 10)) as img:
            assert (img.width, img.height) == (10, 10)

    def test_oversized_pixels_rejected_before_decode(self) -> None:
        # 用一个假图对象绕开「造 40M 像素真文件」的开销：只测 check_image_pixels 的判据
        class _Fake:
            width = 10_000
            height = 10_000  # 100M > 40M

        with pytest.raises(ValueError, match="像素数"):
            check_image_pixels(_Fake(), context="test")

    def test_explicit_limit_respected(self) -> None:
        class _Fake:
            width = 100
            height = 100

        with pytest.raises(ValueError):
            check_image_pixels(_Fake(), max_pixels=5_000)
        check_image_pixels(_Fake(), max_pixels=10_000)  # 恰好等于上限放行

    def test_default_limit_matches_other_modules(self) -> None:
        from apps.client.services.identity_extraction.ocr import MAX_RENDER_PIXELS

        assert DEFAULT_MAX_IMAGE_PIXELS == MAX_RENDER_PIXELS

    def test_bad_input_raises(self) -> None:
        with pytest.raises(Exception):
            open_image_checked(b"not an image")
