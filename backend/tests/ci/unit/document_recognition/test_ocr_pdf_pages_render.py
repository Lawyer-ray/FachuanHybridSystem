"""_ocr_pdf_pages 渲染口径：DPI 取自集中常量 + 内存字节直传（不落 MEDIA_ROOT 临时文件）。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from apps.automation.services.ocr.defaults import TEXT_EXTRACTION_OCR_DPI
from apps.document_recognition.services.text_extraction_service import TextExtractionService


def test_ocr_pdf_pages_uses_200dpi_and_passes_bytes() -> None:
    assert TEXT_EXTRACTION_OCR_DPI == 200
    svc = TextExtractionService()
    page = MagicMock()
    pix = MagicMock()
    pix.tobytes.return_value = b"png-bytes"
    page.get_pixmap.return_value = pix
    doc = MagicMock()
    doc.page_count = 1
    doc.load_page.return_value = page
    ctx = MagicMock()
    ctx.__enter__.return_value = doc
    ctx.__exit__.return_value = False

    with patch("pymupdf.open", return_value=ctx):
        with patch.object(svc, "_recognize_local_bytes", return_value="识别文本") as recognize:
            text = svc._ocr_pdf_pages("/tmp/a.pdf")

    assert text == "识别文本"
    page.get_pixmap.assert_called_once_with(dpi=TEXT_EXTRACTION_OCR_DPI)
    pix.tobytes.assert_called_once_with("png")
    recognize.assert_called_once_with(b"png-bytes")
