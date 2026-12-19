"""证件识别错误文案不得回吐底层异常原文（b-0083-f6）：细节只进日志。"""

from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from apps.client.services.identity_extraction import ocr
from apps.client.services.identity_extraction.data_classes import OCRExtractionError
from apps.client.services.identity_extraction.extraction_service import IdentityExtractionService

_INTERNAL_DETAIL = "/srv/app/secret-config.ini 连接 upstream://internal-db 失败"


def test_extract_fallback_error_hides_internal_detail():
    """extract 兜底 except → ValidationException → safe_extract['error']。"""
    service = IdentityExtractionService(recognizer=MagicMock(), ocr_service=MagicMock())
    with patch.object(IdentityExtractionService, "_ocr_extract", side_effect=RuntimeError(_INTERNAL_DETAIL)):
        result = service.safe_extract(b"image", "id_card")
    assert result["success"] is False
    assert _INTERNAL_DETAIL not in result["error"]
    assert "证件信息提取失败" in result["error"]


def test_ocr_wrapper_error_hides_internal_detail():
    """_ocr_extract 包装分支 → OCRExtractionError → safe_extract['error']。"""
    recognizer = MagicMock()
    recognizer.classification.side_effect = OSError(_INTERNAL_DETAIL)
    service = IdentityExtractionService(recognizer=recognizer, ocr_service=MagicMock())
    result = service.safe_extract(b"image", "id_card")
    assert result["success"] is False
    assert _INTERNAL_DETAIL not in result["error"]
    assert "OCR" in result["error"]


def test_pdf_wrapper_error_hides_internal_detail(monkeypatch):
    """ocr._extract_from_pdf 包装分支：畸形 PDF 触发的底层异常原文不回吐。"""
    fake_fitz = SimpleNamespace(open=MagicMock(side_effect=ValueError(_INTERNAL_DETAIL)))
    monkeypatch.setitem(sys.modules, "pymupdf", fake_fitz)
    with pytest.raises(OCRExtractionError) as exc_info:
        ocr._extract_from_pdf(b"%PDF-1.4", MagicMock())
    assert _INTERNAL_DETAIL not in str(exc_info.value)
    assert "PDF" in str(exc_info.value)
