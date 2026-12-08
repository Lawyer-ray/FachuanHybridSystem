"""TextExtractionService 单元测试 — 提取阶梯路由与校验。

PDF/图片的底层引擎（PyMuPDF、VLM、本地 OCR）全部 mock，只验证：
- 文件存在性/格式校验与策略路由
- pdf_direct → vlm → ocr 降级链
- 空格清理与字数限制
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.core.exceptions import ValidationException
from apps.document_recognition.services.text_extraction_service import (
    ANCHOR_PROBE_PAGES,
    SUPPORTED_EXTENSIONS,
    TextExtractionResult,
    TextExtractionService,
    _remove_all_spaces,
    get_supported_extensions,
)


def _make_file(tmp_path: Path, name: str) -> str:
    f = tmp_path / name
    f.write_bytes(b"data")
    return str(f)


class TestRemoveAllSpaces:
    def test_removes_all_whitespace(self) -> None:
        assert _remove_all_spaces(" 传 票\t号\n码\r\n2026 ") == "传票号码2026"

    def test_empty_and_none_safe(self) -> None:
        assert _remove_all_spaces("") == ""
        assert _remove_all_spaces("   ") == ""


class TestSupportedFormats:
    def test_supported_extensions_constant(self) -> None:
        assert {".pdf", ".jpg", ".jpeg", ".png"} == SUPPORTED_EXTENSIONS

    def test_is_supported_format(self) -> None:
        svc = TextExtractionService()
        assert svc.is_supported_format("/tmp/a.pdf") is True
        assert svc.is_supported_format("/tmp/a.JPG") is True
        assert svc.is_supported_format("/tmp/a.docx") is False
        assert svc.is_supported_format(".png") is True
        assert svc.is_supported_format(".txt") is False

    def test_get_supported_extensions(self) -> None:
        svc = TextExtractionService()
        assert set(svc.get_supported_extensions()) == SUPPORTED_EXTENSIONS
        assert set(get_supported_extensions()) == SUPPORTED_EXTENSIONS


class TestExtractTextValidation:
    def test_missing_file_raises(self, tmp_path: Path) -> None:
        with pytest.raises(ValidationException) as exc_info:
            TextExtractionService().extract_text(str(tmp_path / "missing.pdf"))
        assert exc_info.value.code == "FILE_NOT_FOUND"

    def test_unsupported_format_raises(self, tmp_path: Path) -> None:
        path = _make_file(tmp_path, "a.docx")
        with pytest.raises(ValidationException) as exc_info:
            TextExtractionService().extract_text(path)
        assert exc_info.value.code == "UNSUPPORTED_FILE_FORMAT"

    def test_routes_pdf_to_pdf_extractor(self, tmp_path: Path) -> None:
        svc = TextExtractionService()
        path = _make_file(tmp_path, "a.pdf")
        with patch.object(svc, "_extract_from_pdf", return_value=TextExtractionResult("t", "pdf_direct", True)) as m:
            result = svc.extract_text(path)
        assert result.success is True
        m.assert_called_once_with(path, max_pages=None)

    def test_routes_image_to_image_extractor(self, tmp_path: Path) -> None:
        svc = TextExtractionService()
        path = _make_file(tmp_path, "a.png")
        with patch.object(svc, "_extract_from_image", return_value=TextExtractionResult("t", "ocr", True)) as m:
            result = svc.extract_text(path)
        assert result.success is True
        m.assert_called_once_with(path)

    def test_constructor_max_pages_used_when_arg_none(self, tmp_path: Path) -> None:
        svc = TextExtractionService(max_pages=3)
        path = _make_file(tmp_path, "a.pdf")
        with patch.object(svc, "_extract_from_pdf") as m:
            svc.extract_text(path)
        m.assert_called_once_with(path, max_pages=3)

    def test_call_max_pages_overrides_constructor(self, tmp_path: Path) -> None:
        svc = TextExtractionService(max_pages=3)
        path = _make_file(tmp_path, "a.pdf")
        with patch.object(svc, "_extract_from_pdf") as m:
            svc.extract_text(path, max_pages=7)
        m.assert_called_once_with(path, max_pages=7)


class TestExtractFromPdf:
    def _svc(self, **kwargs: Any) -> TextExtractionService:
        return TextExtractionService(**kwargs)

    def test_direct_success_strips_spaces(self) -> None:
        svc = self._svc()
        with patch.object(svc, "_extract_pdf_text_direct", return_value="（2026）粤 0604\n民初 1号"):
            result = svc._extract_from_pdf("/tmp/a.pdf")
        assert result == TextExtractionResult("（2026）粤0604民初1号", "pdf_direct", True)

    def test_direct_empty_falls_to_vlm(self) -> None:
        """VLM 成功时用它当结果；但仍会跑 **1 页**本地 OCR 当锚点参照。

        这是 2026-12-08 起的契约变更（原先完全不跑本地 OCR）：多一页本地 OCR
        换「VLM 编了一整页」这个唯一独立证据。参照物足够时只会加 ``review_flags``，
        **绝不替换** VLM 文本。设计取舍与关闭方式见
        ``text_extraction_service.ANCHOR_PROBE_PAGES``。
        """
        svc = self._svc()
        vlm = TextExtractionResult("视觉转写文本", "vlm", True)
        with (
            patch.object(svc, "_extract_pdf_text_direct", return_value=""),
            patch.object(svc, "_extract_pdf_with_vlm", return_value=vlm) as m_vlm,
            patch.object(
                svc, "_extract_pdf_with_ocr", return_value=TextExtractionResult("本地", "ocr", False)
            ) as m_ocr,
        ):
            result = svc._extract_from_pdf("/tmp/a.pdf")
        assert result.extraction_method == "vlm"
        assert result.text == "视觉转写文本"
        m_vlm.assert_called_once()
        # 锚点校验的参照探针：恰好一次，且只探 ANCHOR_PROBE_PAGES 页
        m_ocr.assert_called_once_with("/tmp/a.pdf", max_pages=ANCHOR_PROBE_PAGES)
        # 参照物失败 → 无从判定 → 不加标记、不改文本
        assert result.review_flags == ()

    def test_vlm_failure_falls_to_local_ocr(self) -> None:
        svc = self._svc()
        with (
            patch.object(svc, "_extract_pdf_text_direct", return_value="   "),
            patch.object(svc, "_extract_pdf_with_vlm", return_value=TextExtractionResult("", "vlm", False)),
            patch.object(
                svc, "_extract_pdf_with_ocr", return_value=TextExtractionResult("本地OCR", "ocr", True)
            ) as m_ocr,
        ):
            result = svc._extract_from_pdf("/tmp/a.pdf")
        assert result.extraction_method == "ocr"
        assert result.success is True
        m_ocr.assert_called_once()


class TestExtractPdfTextDirect:
    def test_returns_extracted_text(self) -> None:
        svc = TextExtractionService(text_limit=100)
        with patch("apps.automation.services.document.document_processing.extract_pdf_text", return_value="内容") as m:
            assert svc._extract_pdf_text_direct("/tmp/a.pdf", max_pages=5) == "内容"
        m.assert_called_once_with("/tmp/a.pdf", limit=100, max_pages=5)

    def test_exception_returns_empty(self) -> None:
        svc = TextExtractionService()
        with patch(
            "apps.automation.services.document.document_processing.extract_pdf_text",
            side_effect=RuntimeError("fitz 挂了"),
        ):
            assert svc._extract_pdf_text_direct("/tmp/a.pdf") == ""


class TestExtractPdfWithVlm:
    _VLM = "apps.document_recognition.services.vlm_ocr_service.VLMTranscriptionService"

    def test_unavailable_returns_failure(self) -> None:
        svc = TextExtractionService()
        with (
            patch(self._VLM) as vlm_cls,
            patch("apps.document_recognition.services.text_extraction_service.is_available", return_value=False),
        ):
            result = svc._extract_pdf_with_vlm("/tmp/a.pdf")
        assert result == TextExtractionResult("", "vlm", False)
        vlm_cls.assert_not_called()

    def test_success_applies_text_limit(self) -> None:
        svc = TextExtractionService(text_limit=5)
        with (
            patch(self._VLM) as vlm_cls,
            patch("apps.document_recognition.services.text_extraction_service.is_available", return_value=True),
        ):
            vlm_cls.is_available.return_value = True
            vlm_cls.return_value.transcribe_pdf.return_value = "0123456789"
            result = svc._extract_pdf_with_vlm("/tmp/a.pdf", max_pages=2)
        assert result.success is True
        assert result.text == "01234"
        vlm_cls.return_value.transcribe_pdf.assert_called_once_with("/tmp/a.pdf", max_pages=2)

    def test_blank_transcription_returns_failure(self) -> None:
        svc = TextExtractionService()
        with (
            patch(self._VLM) as vlm_cls,
            patch("apps.document_recognition.services.text_extraction_service.is_available", return_value=True),
        ):
            vlm_cls.is_available.return_value = True
            vlm_cls.return_value.transcribe_pdf.return_value = "   "
            result = svc._extract_pdf_with_vlm("/tmp/a.pdf")
        assert result.success is False

    def test_transcribe_exception_returns_failure(self) -> None:
        svc = TextExtractionService()
        with (
            patch(self._VLM) as vlm_cls,
            patch("apps.document_recognition.services.text_extraction_service.is_available", return_value=True),
        ):
            vlm_cls.is_available.return_value = True
            vlm_cls.return_value.transcribe_pdf.side_effect = RuntimeError("vision down")
            result = svc._extract_pdf_with_vlm("/tmp/a.pdf")
        assert result.success is False


class TestExtractPdfWithOcr:
    def test_success_applies_limit(self) -> None:
        svc = TextExtractionService(text_limit=4)
        with patch.object(svc, "_ocr_pdf_pages", return_value="字 字 字 字 字"):
            result = svc._extract_pdf_with_ocr("/tmp/a.pdf")
        assert result == TextExtractionResult("字字字字", "ocr", True)

    def test_empty_text_returns_failure(self) -> None:
        svc = TextExtractionService()
        with patch.object(svc, "_ocr_pdf_pages", return_value=""):
            result = svc._extract_pdf_with_ocr("/tmp/a.pdf")
        assert result == TextExtractionResult("", "ocr", False)

    def test_exception_returns_failure(self) -> None:
        svc = TextExtractionService()
        with patch.object(svc, "_ocr_pdf_pages", side_effect=RuntimeError("渲染失败")):
            result = svc._extract_pdf_with_ocr("/tmp/a.pdf")
        assert result == TextExtractionResult("", "ocr", False)


class TestExtractFromImage:
    _VLM = "apps.document_recognition.services.vlm_ocr_service.VLMTranscriptionService"

    def test_vlm_success(self) -> None:
        svc = TextExtractionService()
        with (
            patch(self._VLM) as vlm_cls,
            patch("apps.document_recognition.services.text_extraction_service.is_available", return_value=True),
        ):
            vlm_cls.is_available.return_value = True
            vlm_cls.return_value.transcribe_image.return_value = "图 片 文 本"
            result = svc._extract_from_image("/tmp/a.png")
        assert result == TextExtractionResult("图片文本", "vlm", True)

    def test_vlm_blank_falls_back_to_local_ocr(self) -> None:
        svc = TextExtractionService()
        with (
            patch(self._VLM) as vlm_cls,
            patch("apps.document_recognition.services.text_extraction_service.is_available", return_value=True),
        ):
            vlm_cls.is_available.return_value = True
            vlm_cls.return_value.transcribe_image.return_value = " "
            with patch.object(svc, "_recognize_local", return_value="本地文本"):
                result = svc._extract_from_image("/tmp/a.png")
        assert result == TextExtractionResult("本地文本", "ocr", True)

    def test_vlm_unavailable_uses_local_ocr(self) -> None:
        svc = TextExtractionService()
        with (
            patch(self._VLM) as vlm_cls,
            patch("apps.document_recognition.services.text_extraction_service.is_available", return_value=True),
        ):
            vlm_cls.is_available.return_value = False
            with patch.object(svc, "_recognize_local", return_value="OCR 文本") as m_local:
                result = svc._extract_from_image("/tmp/a.jpg")
        assert result.text == "OCR文本"
        assert result.extraction_method == "ocr"
        m_local.assert_called_once_with("/tmp/a.jpg")

    def test_local_ocr_empty_returns_failure(self) -> None:
        svc = TextExtractionService()
        with (
            patch(self._VLM) as vlm_cls,
            patch("apps.document_recognition.services.text_extraction_service.is_available", return_value=True),
        ):
            vlm_cls.is_available.return_value = False
            with patch.object(svc, "_recognize_local", return_value=""):
                result = svc._extract_from_image("/tmp/a.jpg")
        assert result == TextExtractionResult("", "ocr", False)

    def test_local_ocr_exception_returns_failure(self) -> None:
        svc = TextExtractionService()
        with (
            patch(self._VLM) as vlm_cls,
            patch("apps.document_recognition.services.text_extraction_service.is_available", return_value=True),
        ):
            vlm_cls.is_available.return_value = False
            with patch.object(svc, "_recognize_local", side_effect=RuntimeError("ocr crash")):
                result = svc._extract_from_image("/tmp/a.jpg")
        assert result == TextExtractionResult("", "ocr", False)


class TestDefaultTextLimitIsFullDocument:
    """回归：默认字数上限不得沿用 document_processing 的预览默认值（1500）。

    事故（2026-11-14）：7 页民事判决书共 3900+ 字，TextExtractionService()
    无参实例化 → text_limit=None → 下层 extract_pdf_text(limit=None) 回落到
    DEFAULT_TEXT_LIMIT=1500 → 只读到前 3 页 1381 字 → 末页
    「如不服本判决…十五日内…上诉于…」整段丢失 → 日期候选为空。

    这里只断言「默认值被显式传给下层且远大于 1500」，真实 PDF 的端到端
    验证由 test_capture_extracts_appeal_deadline_from_full_document 守。
    """

    def test_default_limit_is_full_text_not_preview_limit(self) -> None:
        from apps.automation.services.document.document_processing import get_doc_config

        preview_limit = get_doc_config()["DEFAULT_TEXT_LIMIT"]
        svc = TextExtractionService()
        assert svc._text_limit is not None, "默认必须是显式值，否则下层会回落到预览默认值"
        assert svc._text_limit > preview_limit, "默认上限必须大于预览用的 DEFAULT_TEXT_LIMIT"

    def test_default_limit_passed_down_to_extract_pdf_text(self, tmp_path: Path) -> None:
        """无参实例化时，下层收到的 limit 是本服务的全文上限，而不是 None。"""
        svc = TextExtractionService()
        with patch("apps.automation.services.document.document_processing.extract_pdf_text") as extract:
            extract.return_value = "x"
            svc._extract_pdf_text_direct("/tmp/a.pdf")
        assert extract.call_args.kwargs["limit"] == TextExtractionService.DEFAULT_TEXT_LIMIT

    def test_spanning_multiple_pages_is_not_truncated(self, tmp_path: Path) -> None:
        """7 页判决书形态：中文正文（无空格，空格清理不改变长度）总长超 1500 字。"""
        # 每页 ~550 字的中文正文，共 7 页，末页才是上诉期条款
        page = "本院认为被告未按约支付租金已构成违约" * 22  # 平文 594 字
        appeal = "如不服本判决可以在判决书送达之日起十五日内向本院递交上诉状"
        full = "".join(page for _ in range(6)) + appeal
        assert len(full) > 1500

        svc = TextExtractionService()
        captured: dict[str, Any] = {}

        def _fake_extract(path: str, limit: int | None = None, max_pages: int | None = None) -> str:
            captured["limit"] = limit
            return full if limit is None else full[:limit]

        with patch("apps.automation.services.document.document_processing.extract_pdf_text", side_effect=_fake_extract):
            result = svc._extract_pdf_text_direct("/tmp/a.pdf")

        # 显式验证下层真的收到全文上限（而不是 None → 预览默认 1500）
        assert captured["limit"] == TextExtractionService.DEFAULT_TEXT_LIMIT
        assert "如不服" in result, "末页的上诉期条款被截断丢了"
        assert len(result) > 1500
