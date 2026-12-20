"""OCRService 的 Vision 原始结果 / 带框结果 / 版面结果路由契约。

锁定：
1. ``recognize_raw`` 在 mac_vision 下返回 RapidOCR 形状的 ``OCRRawResult``（四点像素框），
   不碰 RapidOCR；异常/不可用回落本地；
2. ``recognize_with_boxes`` 同样走 Vision 并回落；paddleocr_api 保持既有降级；
3. ``recognize_layout`` 在 mac_vision 下返回 ``PaddleOCRApiResult``，
   ``layout_results`` 的 ``prunedResult`` 为 1000×1000 千分比帧（供 vl_page_layout 消费），
   失败返回 None；
4. 显式 local 始终走 RapidOCR，不构造 Vision 引擎。
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from PIL import Image

from apps.automation.services.ocr import mac_vision
from apps.automation.services.ocr.ocr_service import OCRService
from apps.automation.services.ocr.paddleocr_response_parser import PaddleOCRApiResult
from apps.core.protocols.ocr_types import OCRRawResult

_LOCAL_TEXT = "本地 RapidOCR 兜底"
_VISION_BLOCKS: list[dict[str, Any]] = [
    {"bbox": [100, 200, 500, 400], "text": "甲方", "confidence": 0.98},
    {"bbox": [0, 500, 1000, 1000], "text": "乙方", "confidence": 0.91},
]
_VISION_PIXEL_BOXES = [
    [[20.0, 20.0], [100.0, 20.0], [100.0, 40.0], [20.0, 40.0]],
    [[0.0, 50.0], [200.0, 50.0], [200.0, 100.0], [0.0, 100.0]],
]
_VISION_LAYOUT_RESULTS = [
    {
        "prunedResult": {
            "width": 1000,
            "height": 1000,
            "parsing_res_list": [
                {"block_label": "text", "block_content": "甲方", "block_bbox": [100, 200, 500, 400]},
                {"block_label": "text", "block_content": "乙方", "block_bbox": [0, 500, 1000, 1000]},
            ],
        }
    }
]


def _png_bytes(width: int = 200, height: int = 100) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def _make_service(provider: str = "mac_vision") -> OCRService:
    """注入本地引擎桩：不读 SystemConfig、不建真实 RapidOCR 会话。"""
    service = OCRService(provider=provider)
    local_result = MagicMock()
    local_result.txts = [_LOCAL_TEXT]
    local_result.scores = [0.5]
    local_result.boxes = [[[1.0, 2.0], [3.0, 2.0], [3.0, 4.0], [1.0, 4.0]]]
    service._ocr = MagicMock(return_value=local_result)
    return service


def _patch_vision(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    engine = MagicMock()
    monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: True)
    monkeypatch.setattr(mac_vision, "MacVisionOCREngine", MagicMock(return_value=engine))
    return engine


def test_recognize_raw_mac_vision_returns_pixel_boxes(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _patch_vision(monkeypatch)
    engine.recognize_bytes_with_layout.return_value = _VISION_BLOCKS
    service = _make_service("mac_vision")

    result = service.recognize_raw(_png_bytes(200, 100))

    assert isinstance(result, OCRRawResult)
    assert result.txts == ["甲方", "乙方"]
    assert result.scores == [0.98, 0.91]
    assert result.boxes == _VISION_PIXEL_BOXES
    service._ocr.assert_not_called()


def test_recognize_raw_mac_vision_pil_failure_uses_1000_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _patch_vision(monkeypatch)
    engine.recognize_bytes_with_layout.return_value = [
        {"bbox": [100, 200, 500, 400], "text": "甲方", "confidence": 0.98}
    ]
    service = _make_service("mac_vision")

    result = service.recognize_raw(b"not-an-image")

    assert result.boxes == [[[100.0, 200.0], [500.0, 200.0], [500.0, 400.0], [100.0, 400.0]]]


@pytest.mark.parametrize("exc_type", [RuntimeError, OSError, ValueError, ImportError, AttributeError])
def test_recognize_raw_mac_vision_exception_falls_back_to_local(
    monkeypatch: pytest.MonkeyPatch, exc_type: type[Exception]
) -> None:
    engine = _patch_vision(monkeypatch)
    engine.recognize_bytes_with_layout.side_effect = exc_type("vision boom")
    service = _make_service("mac_vision")

    result = service.recognize_raw(b"image-bytes")

    assert result is service._ocr.return_value
    service._ocr.assert_called_once_with(b"image-bytes")


def test_recognize_raw_mac_vision_unavailable_falls_back_to_local(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: False)
    engine_cls = MagicMock(side_effect=AssertionError("不可用时不应构造 Vision 引擎"))
    monkeypatch.setattr(mac_vision, "MacVisionOCREngine", engine_cls)
    service = _make_service("mac_vision")

    result = service.recognize_raw(b"image-bytes")

    assert result is service._ocr.return_value
    engine_cls.assert_not_called()


def test_recognize_raw_vision_result_compatible_with_inbox_normalize(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.message_hub.api.inbox_api import _normalize_ocr_blocks

    engine = _patch_vision(monkeypatch)
    engine.recognize_bytes_with_layout.return_value = _VISION_BLOCKS
    service = _make_service("mac_vision")

    result = service.recognize_raw(_png_bytes(200, 100))
    blocks = _normalize_ocr_blocks(result, width=200, height=100)

    assert [(b.text, b.score, b.x, b.y, b.w, b.h) for b in blocks] == [
        ("甲方", 0.98, 0.1, 0.2, 0.4, 0.2),
        ("乙方", 0.91, 0.0, 0.5, 1.0, 0.5),
    ]


def test_recognize_with_boxes_mac_vision_returns_pixel_boxes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    engine = _patch_vision(monkeypatch)
    image_path = tmp_path / "page.png"
    image_path.write_bytes(_png_bytes(200, 100))
    engine.recognize_bytes_with_layout.return_value = _VISION_BLOCKS
    service = _make_service("mac_vision")

    boxes, scores = service.recognize_with_boxes(str(image_path))

    assert scores == [0.98, 0.91]
    assert boxes == [
        [_VISION_PIXEL_BOXES[0], "甲方", 0.98],
        [_VISION_PIXEL_BOXES[1], "乙方", 0.91],
    ]
    service._ocr.assert_not_called()


@pytest.mark.parametrize("exc_type", [RuntimeError, OSError, ValueError, ImportError, AttributeError])
def test_recognize_with_boxes_mac_vision_exception_falls_back_to_local(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, exc_type: type[Exception]
) -> None:
    engine = _patch_vision(monkeypatch)
    image_path = tmp_path / "page.png"
    image_path.write_bytes(b"image-bytes")
    engine.recognize_bytes_with_layout.side_effect = exc_type("vision boom")
    service = _make_service("mac_vision")

    boxes, scores = service.recognize_with_boxes(str(image_path))

    local_result = service._ocr.return_value
    assert boxes == [[local_result.boxes[0], _LOCAL_TEXT, 0.5]]
    assert scores == [0.5]
    service._ocr.assert_called_once_with(str(image_path))


def test_recognize_with_boxes_mac_vision_unavailable_falls_back_to_local(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: False)
    engine_cls = MagicMock(side_effect=AssertionError("不可用时不应构造 Vision 引擎"))
    monkeypatch.setattr(mac_vision, "MacVisionOCREngine", engine_cls)
    image_path = tmp_path / "page.png"
    image_path.write_bytes(b"image-bytes")
    service = _make_service("mac_vision")

    boxes, scores = service.recognize_with_boxes(str(image_path))

    assert boxes == [[service._ocr.return_value.boxes[0], _LOCAL_TEXT, 0.5]]
    assert scores == [0.5]
    engine_cls.assert_not_called()


def test_recognize_layout_mac_vision_builds_pruned_result(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _patch_vision(monkeypatch)
    engine.recognize_bytes_with_layout.return_value = _VISION_BLOCKS
    service = _make_service("mac_vision")

    result = service.recognize_layout(b"image-bytes")

    assert isinstance(result, PaddleOCRApiResult)
    assert result.model == "mac_vision"
    assert result.text == "甲方\n乙方"
    assert result.raw_texts == ["甲方", "乙方"]
    assert result.images == []
    assert result.layout_results == _VISION_LAYOUT_RESULTS
    service._ocr.assert_not_called()


@pytest.mark.parametrize("exc_type", [RuntimeError, OSError, ValueError, ImportError, AttributeError])
def test_recognize_layout_mac_vision_exception_returns_none(
    monkeypatch: pytest.MonkeyPatch, exc_type: type[Exception]
) -> None:
    engine = _patch_vision(monkeypatch)
    engine.recognize_bytes_with_layout.side_effect = exc_type("vision boom")
    service = _make_service("mac_vision")

    assert service.recognize_layout(b"image-bytes") is None


def test_recognize_layout_mac_vision_unavailable_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: False)
    engine_cls = MagicMock(side_effect=AssertionError("不可用时不应构造 Vision 引擎"))
    monkeypatch.setattr(mac_vision, "MacVisionOCREngine", engine_cls)
    service = _make_service("mac_vision")

    assert service.recognize_layout(b"image-bytes") is None
    engine_cls.assert_not_called()


def test_explicit_local_provider_stays_on_rapidocr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: True)
    engine_cls = MagicMock(side_effect=AssertionError("local provider 不应构造 Vision 引擎"))
    monkeypatch.setattr(mac_vision, "MacVisionOCREngine", engine_cls)
    service = _make_service("local")

    assert service.provider == "local"
    raw_result = service.recognize_raw(b"image-bytes")
    boxes, scores = service.recognize_with_boxes("/tmp/page.png")
    layout_result = service.recognize_layout(b"image-bytes")

    assert raw_result is service._ocr.return_value
    assert boxes == [[service._ocr.return_value.boxes[0], _LOCAL_TEXT, 0.5]]
    assert scores == [0.5]
    assert layout_result is None
    engine_cls.assert_not_called()
