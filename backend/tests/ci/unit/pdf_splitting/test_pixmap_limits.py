"""``safe_get_pixmap`` 像素护栏：正常不改参、超限等比缩、clip / env 两条口径。

护栏的价值是「不 OOM 且不静默降级」：没超限时调用参数必须与直接调 ``page.get_pixmap``
一字不差（否则所有既有渲染路径都会被悄悄改分辨率），超限时缩放后像素必须落回上限内
（不然就是缩了也没用）。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pymupdf as fitz
import pytest

from apps.pdf_splitting.services.split.pixmap_limits import (
    DEFAULT_MAX_PIXMAP_PIXELS,
    MAX_PIXMAP_PIXELS_ENV,
    safe_get_pixmap,
)


#: 像素数上限断言留 0.1% 浮点余量（sqrt 后再平方回不到整数不奇怪）。
_LIMIT_SLACK = 1.001


class _FakePage:
    """假页：只提供 ``rect`` 与记录参数的 ``get_pixmap``，返回 sentinel。"""

    def __init__(self, *, width: float, height: float, sentinel: Any) -> None:
        self.rect = SimpleNamespace(width=width, height=height)
        self.sentinel = sentinel
        self.calls: list[dict[str, Any]] = []

    def get_pixmap(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return self.sentinel


def _effect_pixels(width: float, height: float, kwargs: dict[str, Any]) -> float:
    """按护栏自己的口径复算一次渲染请求的像素数（dpi 优先于 matrix，同 fitz）。"""
    if kwargs.get("dpi") is not None:
        zoom_x = zoom_y = float(kwargs["dpi"]) / 72.0
    elif kwargs.get("matrix") is not None:
        matrix = kwargs["matrix"]
        zoom_x, zoom_y = float(matrix.a), float(matrix.d)
    else:
        zoom_x = zoom_y = 1.0
    clip = kwargs.get("clip")
    if clip is not None:
        width, height = float(clip.width), float(clip.height)
    return width * zoom_x * height * zoom_y


def test_normal_size_keeps_dpi_untouched() -> None:
    """A4@200dpi 远低于默认上限：dpi 必须原封不动（保既有渲染口径）。"""
    sentinel = object()
    page = _FakePage(width=595.0, height=842.0, sentinel=sentinel)

    result = safe_get_pixmap(page, dpi=200)

    assert result is sentinel
    assert page.calls == [{"dpi": 200}]
    assert _effect_pixels(595.0, 842.0, page.calls[0]) <= DEFAULT_MAX_PIXMAP_PIXELS


def test_oversized_dpi_is_scaled_down_to_limit() -> None:
    """A0 长卷 @600dpi 超限：等比缩小，缩放后估算像素 <= 上限，且方向不变（宽高同 factor）。"""
    page = _FakePage(width=3370.0, height=2384.0, sentinel=object())
    raw_pixels = 3370.0 * (600 / 72) * 2384.0 * (600 / 72)
    assert raw_pixels > DEFAULT_MAX_PIXMAP_PIXELS

    safe_get_pixmap(page, dpi=600)

    (call,) = page.calls
    scaled_dpi = call["dpi"]
    assert scaled_dpi < 600
    assert scaled_dpi == pytest.approx(600 * (DEFAULT_MAX_PIXMAP_PIXELS / raw_pixels) ** 0.5)
    assert _effect_pixels(3370.0, 2384.0, call) <= DEFAULT_MAX_PIXMAP_PIXELS * _LIMIT_SLACK


def test_oversized_matrix_is_scaled_down_to_limit() -> None:
    """matrix 调用口径同样按 (a,b)/(c,d) 推 zoom 并等比缩小，旋转分量被一并缩放。"""
    page = _FakePage(width=2000.0, height=2000.0, sentinel=object())

    safe_get_pixmap(page, matrix=fitz.Matrix(8.0, 8.0), max_pixels=4_000_000)

    (call,) = page.calls
    matrix = call["matrix"]
    assert "dpi" not in call
    assert matrix.a == pytest.approx(matrix.d, rel=1e-9)
    assert matrix.a < 8.0
    assert _effect_pixels(2000.0, 2000.0, call) <= 4_000_000 * _LIMIT_SLACK


def test_env_override_sets_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """``PDF_SPLIT_MAX_PIXMAP_PIXELS`` 覆盖默认上限：调低即触发缩放，调高即原样渲染。"""
    monkeypatch.setenv(MAX_PIXMAP_PIXELS_ENV, "400000")
    small_limit_page = _FakePage(width=595.0, height=842.0, sentinel=object())

    safe_get_pixmap(small_limit_page, dpi=100)

    (call,) = small_limit_page.calls
    assert call["dpi"] < 100
    assert _effect_pixels(595.0, 842.0, call) <= 400_000 * _LIMIT_SLACK

    monkeypatch.setenv(MAX_PIXMAP_PIXELS_ENV, "999999999")
    big_limit_page = _FakePage(width=595.0, height=842.0, sentinel=object())

    safe_get_pixmap(big_limit_page, dpi=100)

    assert big_limit_page.calls == [{"dpi": 100}]


def test_clip_region_is_used_for_estimate() -> None:
    """给了 clip 就按 clip 尺寸估算：整页很大但裁块很小，不该被误缩。"""
    page = _FakePage(width=10000.0, height=10000.0, sentinel=object())
    clip = SimpleNamespace(width=100.0, height=100.0)

    safe_get_pixmap(page, dpi=300, clip=clip)

    assert page.calls == [{"dpi": 300, "clip": clip}]


def test_clip_region_still_scaled_when_oversized() -> None:
    """裁块自身超限时照样缩，且 clip 原样透传（不能因缩放丢掉裁剪框）。"""
    page = _FakePage(width=100.0, height=100.0, sentinel=object())
    clip = SimpleNamespace(width=5000.0, height=5000.0)

    safe_get_pixmap(page, dpi=300, clip=clip, max_pixels=1_000_000)

    (call,) = page.calls
    assert call["clip"] is clip
    assert _effect_pixels(100.0, 100.0, call) <= 1_000_000 * _LIMIT_SLACK


def test_page_without_measurable_rect_renders_as_called() -> None:
    """测试桩（量不出尺寸的假页）按原参数渲染，护栏不退化成「拒渲染」。"""
    page = SimpleNamespace(get_pixmap=lambda **kwargs: ("sentinel", kwargs))

    assert safe_get_pixmap(page, dpi=200) == ("sentinel", {"dpi": 200})


def test_pixmap_options_are_forwarded_and_result_is_pixmap() -> None:
    """``colorspace`` 等选项原样透传；真实页上返回的仍是 Pixmap，可照旧 tobytes。"""
    doc = fitz.open()
    try:
        page = doc.new_page(width=595, height=842)
        pixmap = safe_get_pixmap(page, dpi=50, colorspace=fitz.csGRAY, alpha=False)
        assert isinstance(pixmap, fitz.Pixmap)
        assert pixmap.n == 1  # csGRAY 透传生效
        assert pixmap.tobytes("png")[:4] == b"\x89PNG"
    finally:
        doc.close()
