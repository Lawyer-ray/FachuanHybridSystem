"""Tests for async evidence classification with parallel OCR.

方向检测默认走 ONNX 分类器 + 正向图单次 OCR（每张图 1 次 OCR）；
``FACHUAN_ORIENTATION_OCR_VOTING=1`` 时才回退旧的 4xOCR 投票（每张图 4 次）。
"""

from __future__ import annotations

import base64
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from apps.finance_doc_sorting.services.classifier import ClassifierService


def _make_image(text_content: str) -> dict:
    """Create a fake base64 image dict."""
    return {
        "filename": f"img_{text_content[:8].replace(' ', '_')}.jpg",
        "data": base64.b64encode(text_content.encode()).decode(),
    }


def _onnx_result(rotation: int = 0) -> dict:
    return {"rotation": rotation, "confidence": 0.95, "method": "onnx_classifier"}


@pytest.mark.asyncio
class TestClassifyImagesAsync:
    async def test_parallel_ocr_calls(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """每张图只取一次文（ONNX 判方向，不再 4xOCR 投票），且仍然并发处理。"""
        monkeypatch.delenv("FACHUAN_ORIENTATION_OCR_VOTING", raising=False)
        svc = ClassifierService()
        images = [_make_image(f"对账单 content {i}") for i in range(5)]

        ocr_calls = 0

        def fake_recognize_raw(image_bytes):
            nonlocal ocr_calls
            ocr_calls += 1
            return SimpleNamespace(txts=[image_bytes.decode("utf-8", errors="ignore")], scores=[0.9])

        mock_ocr = MagicMock()
        mock_ocr.recognize_raw = fake_recognize_raw
        mock_onnx = MagicMock()
        mock_onnx.detect_orientation.return_value = _onnx_result()

        with (
            patch.object(svc, "_get_ocr_service", return_value=mock_ocr),
            patch.object(svc, "_get_onnx_orientation_service", return_value=mock_onnx),
        ):
            result = await svc.classify_images_async(images)

        assert len(result.images) == 5
        # 旧投票法每张图 4 次 OCR（共 20 次）；ONNX 路径每张图 1 次
        assert ocr_calls == 5
        assert mock_onnx.detect_orientation.call_count == 5
        assert all(image.category == "statement" for image in result.images)

    async def test_error_handling_per_image(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """One failed image should not prevent others from being classified."""
        monkeypatch.delenv("FACHUAN_ORIENTATION_OCR_VOTING", raising=False)
        svc = ClassifierService()
        images = [_make_image("good content"), _make_image("bad")]

        def fake_recognize_raw(image_bytes):
            text = image_bytes.decode("utf-8", errors="ignore")
            if "bad" in text:
                raise RuntimeError("OCR failure")
            return SimpleNamespace(txts=[text], scores=[0.8])

        mock_ocr = MagicMock()
        mock_ocr.recognize_raw = fake_recognize_raw
        mock_onnx = MagicMock()
        mock_onnx.detect_orientation.return_value = _onnx_result()

        with (
            patch.object(svc, "_get_ocr_service", return_value=mock_ocr),
            patch.object(svc, "_get_onnx_orientation_service", return_value=mock_onnx),
        ):
            result = await svc.classify_images_async(images)

        assert len(result.images) == 2
        assert len(result.errors) == 1
        assert "OCR failure" in result.errors[0]

    async def test_voting_env_falls_back_to_four_way_ocr(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """``FACHUAN_ORIENTATION_OCR_VOTING=1`` 回退 OrientationDetectionService 投票。"""
        monkeypatch.setenv("FACHUAN_ORIENTATION_OCR_VOTING", "1")
        svc = ClassifierService()
        images = [_make_image("对账单")]

        voting_calls = 0

        def fake_detect_with_text(image_bytes):
            nonlocal voting_calls
            voting_calls += 1
            return {"ocr_text": "对账单", "rotation": 90, "confidence": 0.7, "method": "ocr_voting"}

        mock_voting = MagicMock()
        mock_voting.detect_orientation_with_text = fake_detect_with_text
        mock_onnx = MagicMock()

        with (
            patch.object(svc, "_get_orientation_service", return_value=mock_voting),
            patch.object(svc, "_get_onnx_orientation_service", return_value=mock_onnx),
        ):
            result = await svc.classify_images_async(images)

        assert voting_calls == 1
        mock_onnx.detect_orientation.assert_not_called()
        assert result.images[0].rotation == 90
        assert result.images[0].category == "statement"

    async def test_empty_images_list(self) -> None:
        """Empty images list should return empty result."""
        svc = ClassifierService()
        result = await svc.classify_images_async([])
        assert len(result.images) == 0
        assert len(result.errors) == 0
