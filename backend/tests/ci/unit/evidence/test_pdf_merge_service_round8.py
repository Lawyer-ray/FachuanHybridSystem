"""pdf_merge_service.py — round8 tests for remaining uncovered branches.

Covers 38 missing: PDFMergeWorkflow.merge_evidence_files, _merge_all_items,
_save_merged_pdf, _generate_merged_filename branches, _cleanup_temp_files,
convert_to_pdf, add_page_numbers, get_pdf_page_count, PDFMergeService delegation.
"""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, PropertyMock, patch

import pytest

from apps.core.exceptions import BusinessException, ValidationException
from apps.evidence.services.infrastructure.pdf_merge_service import PDFMergeService, PDFMergeValidator, PDFMergeWorkflow

# ── PDFMergeValidator.assert_supported_format ───────────────────────────


class TestAssertSupportedFormat:
    def test_valid_format(self):
        validator = PDFMergeValidator()
        # Should not raise
        validator.assert_supported_format(".pdf", "/tmp/test.pdf")

    def test_invalid_format(self):
        validator = PDFMergeValidator()
        with pytest.raises(BusinessException, match="不支持的文件格式"):
            validator.assert_supported_format(".xyz", "/tmp/test.xyz")


# ── PDFMergeWorkflow ──────────────────────────────────────────────────


class TestPDFMergeWorkflowInit:
    def test_default_init(self):
        wf = PDFMergeWorkflow()
        assert wf._validator is None

    def test_validator_lazy(self):
        wf = PDFMergeWorkflow()
        v = wf.validator
        assert isinstance(v, PDFMergeValidator)

    def test_injected_validator(self):
        v = MagicMock()
        wf = PDFMergeWorkflow(validator=v)
        assert wf.validator is v


# ── _generate_merged_filename ─────────────────────────────────────────


class TestGenerateMergedFilenameRound8:
    def test_evidence_list_title(self):
        wf = PDFMergeWorkflow()
        evidence_list = MagicMock()
        evidence_list.case.name = "Test"
        evidence_list.title = "证据清单一"
        evidence_list.export_version = 1

        with (
            patch("apps.evidence.services.infrastructure.pdf_merge_service.FilenameTemplateService") as MockFTS,
            patch("apps.evidence.services.infrastructure.pdf_merge_service.timezone") as mock_tz,
        ):
            mock_tz.now.return_value.strftime.return_value = "20260101"
            MockFTS.render_generated_doc.return_value = "result"
            result = wf._generate_merged_filename(evidence_list)
            assert result == "result.pdf"
            call_kwargs = MockFTS.render_generated_doc.call_args[1]
            assert "证据明细一" in call_kwargs["doc_type"]

    def test_supplement_title(self):
        wf = PDFMergeWorkflow()
        evidence_list = MagicMock()
        evidence_list.case.name = "Test"
        evidence_list.title = "补充证据清单二"
        evidence_list.export_version = 2

        with (
            patch("apps.evidence.services.infrastructure.pdf_merge_service.FilenameTemplateService") as MockFTS,
            patch("apps.evidence.services.infrastructure.pdf_merge_service.timezone") as mock_tz,
        ):
            mock_tz.now.return_value.strftime.return_value = "20260101"
            MockFTS.render_generated_doc.return_value = "result"
            result = wf._generate_merged_filename(evidence_list)
            call_kwargs = MockFTS.render_generated_doc.call_args[1]
            assert "证据明细二" in call_kwargs["doc_type"]

    def test_other_title(self):
        wf = PDFMergeWorkflow()
        evidence_list = MagicMock()
        evidence_list.case.name = "Test"
        evidence_list.title = "其他标题"
        evidence_list.export_version = 3

        with (
            patch("apps.evidence.services.infrastructure.pdf_merge_service.FilenameTemplateService") as MockFTS,
            patch("apps.evidence.services.infrastructure.pdf_merge_service.timezone") as mock_tz,
        ):
            mock_tz.now.return_value.strftime.return_value = "20260101"
            MockFTS.render_generated_doc.return_value = "result"
            result = wf._generate_merged_filename(evidence_list)
            call_kwargs = MockFTS.render_generated_doc.call_args[1]
            assert call_kwargs["doc_type"] == "证据明细"


# ── merge_evidence_files ──────────────────────────────────────────────


class TestMergeEvidenceFiles:
    def test_success_flow(self):
        wf = PDFMergeWorkflow()
        evidence_list = MagicMock()
        evidence_list.start_page = 1
        evidence_list.case.name = "Test"
        evidence_list.title = "证据清单一"
        evidence_list.export_version = 1
        evidence_list.merged_pdf.path = "/tmp/merged.pdf"

        item = MagicMock()
        item.file.path = "/tmp/test.pdf"
        item.file_name = "test.pdf"
        item.id = 1

        items_qs = MagicMock()
        items_qs.count.return_value = 1
        items_qs.__iter__ = MagicMock(return_value=iter([item]))

        wf._validator = MagicMock()
        wf._validator.get_items.return_value = items_qs

        with patch.dict("sys.modules", {"pikepdf": MagicMock()}) as mock_modules:
            mock_pikepdf = mock_modules["pikepdf"]
            mock_pdf = MagicMock()
            mock_pikepdf.Pdf.new.return_value = mock_pdf
            mock_pikepdf.open.return_value.__enter__.return_value = mock_pdf

            with patch.object(wf, "add_page_numbers", return_value=b"%PDF-1.4"):
                with patch.object(wf, "_save_merged_pdf"):
                    with patch.object(wf, "_cleanup_temp_files"):
                        with patch(
                            "apps.evidence.services.infrastructure.pdf_merge_service.FilenameTemplateService"
                        ) as MockFTS:
                            MockFTS.render_generated_doc.return_value = "result"
                            with patch("apps.evidence.services.infrastructure.pdf_merge_service.timezone") as mock_tz:
                                mock_tz.now.return_value.strftime.return_value = "20260101"
                                result = wf.merge_evidence_files(evidence_list)
        assert result == "/tmp/merged.pdf"

    def test_validation_exception_raised(self):
        wf = PDFMergeWorkflow()
        wf._validator = MagicMock()
        wf._validator.get_items.side_effect = ValidationException(message="no files", code="NO_FILES")

        evidence_list = MagicMock()
        with pytest.raises(ValidationException):
            wf.merge_evidence_files(evidence_list)

    def test_business_exception_raised(self):
        wf = PDFMergeWorkflow()
        wf._validator = MagicMock()
        wf._validator.get_items.side_effect = BusinessException(message="err", code="ERR")

        evidence_list = MagicMock()
        with pytest.raises(BusinessException):
            wf.merge_evidence_files(evidence_list)

    def test_general_exception_wrapped(self):
        wf = PDFMergeWorkflow()
        evidence_list = MagicMock()
        evidence_list.start_page = 1
        evidence_list.case.name = "Test"
        evidence_list.title = "证据清单一"
        evidence_list.export_version = 1

        items_qs = MagicMock()
        items_qs.count.return_value = 1

        wf._validator = MagicMock()
        wf._validator.get_items.return_value = items_qs

        with patch.dict("sys.modules", {"pikepdf": MagicMock()}) as mock_modules:
            mock_pikepdf = mock_modules["pikepdf"]
            mock_pikepdf.Pdf.new.side_effect = RuntimeError("pdf error")

            with pytest.raises(BusinessException, match="PDF 合并失败"):
                wf.merge_evidence_files(evidence_list)

    def test_with_progress_callback(self):
        wf = PDFMergeWorkflow()
        evidence_list = MagicMock()
        evidence_list.start_page = 1
        evidence_list.case.name = "Test"
        evidence_list.title = "证据清单一"
        evidence_list.export_version = 1
        evidence_list.merged_pdf.path = "/tmp/merged.pdf"

        item = MagicMock()
        item.file.path = "/tmp/test.pdf"
        item.file_name = "test.pdf"
        item.id = 1

        items_qs = MagicMock()
        items_qs.count.return_value = 1
        items_qs.__iter__ = MagicMock(return_value=iter([item]))

        wf._validator = MagicMock()
        wf._validator.get_items.return_value = items_qs
        progress = MagicMock()

        with patch.dict("sys.modules", {"pikepdf": MagicMock()}) as mock_modules:
            mock_pikepdf = mock_modules["pikepdf"]
            mock_pdf = MagicMock()
            mock_pikepdf.Pdf.new.return_value = mock_pdf
            mock_pikepdf.open.return_value.__enter__.return_value = mock_pdf

            with patch.object(wf, "add_page_numbers", return_value=b"%PDF-1.4"):
                with patch.object(wf, "_save_merged_pdf"):
                    with patch.object(wf, "_cleanup_temp_files"):
                        with patch(
                            "apps.evidence.services.infrastructure.pdf_merge_service.FilenameTemplateService"
                        ) as MockFTS:
                            MockFTS.render_generated_doc.return_value = "result"
                            with patch("apps.evidence.services.infrastructure.pdf_merge_service.timezone") as mock_tz:
                                mock_tz.now.return_value.strftime.return_value = "20260101"
                                wf.merge_evidence_files(evidence_list, progress_callback=progress)
        assert progress.call_count >= 2


# ── merge_evidence_files：临时文件路径 ───────────────────────────


def _fake_pikepdf(merged_bytes: bytes, saved_paths: list[str]) -> MagicMock:
    """最小 pikepdf 替身：save 真实写文件，便于断言落盘内容与临时文件清理。"""
    pikepdf_module = MagicMock()
    merged_pdf = MagicMock()
    merged_pdf.save.side_effect = lambda target: (
        saved_paths.append(str(target)),
        Path(target).write_bytes(merged_bytes),
    )
    pikepdf_module.Pdf.new.return_value = merged_pdf
    opened = MagicMock()
    opened.pages = ["page"]
    pikepdf_module.open.return_value.__enter__.return_value = opened
    return pikepdf_module


class TestMergeEvidenceFilesTempFiles:
    """合并改走临时文件后：内容正确、临时文件已清、旧文件删除语义不变。"""

    def _evidence_list(self, storage: MagicMock, saved: list[tuple[str, bytes]]) -> MagicMock:
        evidence_list = MagicMock()
        evidence_list.start_page = 3
        evidence_list.case.name = "Test"
        evidence_list.title = "证据清单一"
        evidence_list.export_version = 1
        merged_field = MagicMock()
        merged_field.name = "old_merged.pdf"
        merged_field.storage = storage
        merged_field.path = "/media/merged_final.pdf"
        merged_field.save.side_effect = lambda name, content: (
            saved.append((name, content.read())),
            setattr(merged_field, "name", name),
        )
        evidence_list.merged_pdf = merged_field
        return evidence_list

    def test_merge_writes_temp_files_then_cleans_them(self) -> None:
        wf = PDFMergeWorkflow()
        storage = MagicMock()
        saved: list[tuple[str, bytes]] = []
        evidence_list = self._evidence_list(storage, saved)

        item = MagicMock()
        item.file.path = "/tmp/test.pdf"
        item.file_name = "test.pdf"
        item.id = 1
        items_qs = MagicMock()
        items_qs.count.return_value = 1
        items_qs.__iter__ = MagicMock(return_value=iter([item]))
        wf._validator = MagicMock()
        wf._validator.get_items.return_value = items_qs

        saved_paths: list[str] = []
        recorded: dict[str, object] = {}
        fake_pikepdf = _fake_pikepdf(b"%PDF-merged", saved_paths)

        def fake_add_page_numbers(pdf_input: io.BytesIO, start_page: int = 1) -> bytes:
            recorded["merged_bytes"] = pdf_input.getvalue()
            recorded["start_page"] = start_page
            recorded["merged_temp_existed"] = Path(saved_paths[0]).exists()
            return b"%PDF-1.4-pages"

        with patch.dict("sys.modules", {"pikepdf": fake_pikepdf}):
            with patch.object(wf, "add_page_numbers", side_effect=fake_add_page_numbers):
                with patch.object(wf, "get_pdf_page_count", return_value=2) as mock_page_count:
                    with patch(
                        "apps.evidence.services.infrastructure.pdf_merge_service.FilenameTemplateService"
                    ) as MockFTS:
                        MockFTS.render_generated_doc.return_value = "result"
                        with patch("apps.evidence.services.infrastructure.pdf_merge_service.timezone") as mock_tz:
                            mock_tz.now.return_value.strftime.return_value = "20260101"
                            result = wf.merge_evidence_files(evidence_list)

        assert result == "/media/merged_final.pdf"
        # 合并中间 PDF 真的落到了临时文件，add_page_numbers 读到它；
        assert recorded == {"merged_bytes": b"%PDF-merged", "start_page": 3, "merged_temp_existed": True}
        # 最终内容正确（从加页码后的临时文件流式写入 storage）
        assert saved == [("result.pdf", b"%PDF-1.4-pages")]
        assert evidence_list.total_pages == 2
        evidence_list.save.assert_called_once_with(update_fields=["merged_pdf", "total_pages", "updated_at"])
        # 旧文件写库成功后才删
        storage.delete.assert_called_once_with("old_merged.pdf")
        # pikepdf 对象图落盘后立即释放，不等到函数返回
        fake_pikepdf.Pdf.new.return_value.close.assert_called_once()
        # 中间合并 PDF 与加页码后 PDF 两份临时文件都已清理
        merged_temp_path = saved_paths[0]
        pages_temp_path = mock_page_count.call_args[0][0]
        assert merged_temp_path != pages_temp_path
        assert not Path(merged_temp_path).exists()
        assert not Path(pages_temp_path).exists()

    def test_temp_file_cleaned_up_when_add_page_numbers_fails(self) -> None:
        wf = PDFMergeWorkflow()
        storage = MagicMock()
        saved: list[tuple[str, bytes]] = []
        evidence_list = self._evidence_list(storage, saved)

        item = MagicMock()
        item.file.path = "/tmp/test.pdf"
        item.file_name = "test.pdf"
        item.id = 1
        items_qs = MagicMock()
        items_qs.count.return_value = 1
        items_qs.__iter__ = MagicMock(return_value=iter([item]))
        wf._validator = MagicMock()
        wf._validator.get_items.return_value = items_qs

        saved_paths: list[str] = []
        fake_pikepdf = _fake_pikepdf(b"%PDF-merged", saved_paths)

        with patch.dict("sys.modules", {"pikepdf": fake_pikepdf}):
            with patch.object(wf, "add_page_numbers", side_effect=RuntimeError("bad pdf")):
                with pytest.raises(BusinessException, match="PDF 合并失败"):
                    wf.merge_evidence_files(evidence_list)

        # 异常路径也清理中间临时文件，且没写任何东西到 storage
        assert saved == []
        storage.delete.assert_not_called()
        assert not Path(saved_paths[0]).exists()


# ── _merge_all_items ──────────────────────────────────────────────────


class TestMergeAllItems:
    def test_non_pdf_file_converts(self):
        wf = PDFMergeWorkflow()
        wf._validator = MagicMock()

        item = MagicMock()
        item.file.path = "/tmp/test.doc"
        item.file_name = "test.doc"
        item.id = 1

        merged_pdf = MagicMock()

        with patch.dict("sys.modules", {"pikepdf": MagicMock()}) as mock_modules:
            mock_pikepdf = mock_modules["pikepdf"]
            mock_pdf = MagicMock()
            mock_pikepdf.open.return_value.__enter__.return_value = mock_pdf

            with patch.object(wf, "convert_to_pdf", return_value="/tmp/test.pdf"):
                wf._merge_all_items(merged_pdf, [item], [], 1, None)
                merged_pdf.pages.extend.assert_called_once()

    def test_item_processing_error(self):
        wf = PDFMergeWorkflow()
        wf._validator = MagicMock()

        item = MagicMock()
        item.file.path = None
        item.file_name = "bad.pdf"
        item.id = 1

        merged_pdf = MagicMock()

        with patch.dict("sys.modules", {"pikepdf": MagicMock()}) as mock_modules:
            mock_pikepdf = mock_modules["pikepdf"]
            mock_pikepdf.open.side_effect = Exception("open error")
            with pytest.raises(BusinessException, match="处理文件"):
                wf._merge_all_items(merged_pdf, [item], [], 1, None)


# ── _save_merged_pdf ──────────────────────────────────────────────────


def _pages_pdf(tmp_path: Path, data: bytes = b"%PDF") -> Path:
    """_save_merged_pdf 现在接收临时文件路径，不再接收整份字节。"""
    pdf_path = tmp_path / "pages.pdf"
    pdf_path.write_bytes(data)
    return pdf_path


class TestSaveMergedPdf:
    def test_saves_and_updates(self, tmp_path: Path):
        wf = PDFMergeWorkflow()
        evidence_list = MagicMock()
        evidence_list.merged_pdf = MagicMock()

        with patch.object(wf, "get_pdf_page_count", return_value=5) as mock_page_count:
            wf._save_merged_pdf(evidence_list, "file.pdf", _pages_pdf(tmp_path))
        evidence_list.merged_pdf.save.assert_called_once()
        assert evidence_list.total_pages == 5
        evidence_list.save.assert_called_once()
        # 页数从临时文件路径读，不再为读页数复制一份 BytesIO
        assert mock_page_count.call_args[0][0].endswith("pages.pdf")

    def test_saves_file_content_from_temp_path(self, tmp_path: Path):
        wf = PDFMergeWorkflow()
        evidence_list = MagicMock()
        evidence_list.merged_pdf = MagicMock()
        captured: list[tuple[str, bytes]] = []
        # 只能在 storage.save 调用当时读：_save_merged_pdf 返回前就关句柄
        evidence_list.merged_pdf.save.side_effect = lambda name, content: captured.append((name, content.read()))
        pdf_path = _pages_pdf(tmp_path, b"%PDF-pages")

        with patch.object(wf, "get_pdf_page_count", return_value=2):
            wf._save_merged_pdf(evidence_list, "file.pdf", pdf_path)
        assert captured == [("file.pdf", b"%PDF-pages")]

    def test_no_existing_merged_pdf(self, tmp_path: Path):
        wf = PDFMergeWorkflow()
        evidence_list = MagicMock()
        # merged_pdf is a MagicMock (truthy) but no delete needed
        evidence_list.merged_pdf = MagicMock()

        with patch.object(wf, "get_pdf_page_count", return_value=3):
            wf._save_merged_pdf(evidence_list, "file.pdf", _pages_pdf(tmp_path))
        evidence_list.merged_pdf.save.assert_called_once()

    def test_delete_existing_merged_pdf(self, tmp_path: Path):
        wf = PDFMergeWorkflow()
        evidence_list = MagicMock()
        existing = MagicMock()
        existing.name = "old.pdf"
        existing.save.side_effect = lambda name, content: setattr(existing, "name", "new_file.pdf")
        evidence_list.merged_pdf = existing

        with patch.object(wf, "get_pdf_page_count", return_value=1):
            wf._save_merged_pdf(evidence_list, "file.pdf", _pages_pdf(tmp_path))
        evidence_list.merged_pdf.save.assert_called_once()
        # 写库成功后旧文件才被删
        existing.storage.delete.assert_called_once_with("old.pdf")


# ── add_page_numbers ──────────────────────────────────────────────────


class TestAddPageNumbers:
    def test_delegates_to_utils(self):
        wf = PDFMergeWorkflow()
        with patch("apps.evidence.services.infrastructure.pdf_merge_service._get_pdf_merge_utils_module") as mock_mod:
            mock_mod.return_value.add_page_numbers.return_value = b"result"
            result = wf.add_page_numbers(io.BytesIO(b"input"), start_page=5)
            assert result == b"result"
            mock_mod.return_value.add_page_numbers.assert_called_once()


# ── get_pdf_page_count ────────────────────────────────────────────────


class TestGetPdfPageCount:
    def test_delegates_to_utils(self):
        wf = PDFMergeWorkflow()
        with patch("apps.evidence.services.infrastructure.pdf_utils.get_pdf_page_count") as mock_gpc:
            mock_gpc.return_value = 10
            result = wf.get_pdf_page_count(io.BytesIO(b"test"))
            assert result == 10


# ── PDFMergeService ───────────────────────────────────────────────────


class TestPDFMergeServiceRound8:
    def test_workflow_lazy(self):
        svc = PDFMergeService()
        w = svc.workflow
        assert isinstance(w, PDFMergeWorkflow)

    def test_merge_delegates(self):
        wf = MagicMock()
        wf.merge_evidence_files.return_value = "/tmp/merged.pdf"
        svc = PDFMergeService(workflow=wf)
        el = MagicMock()
        result = svc.merge_evidence_files(el)
        assert result == "/tmp/merged.pdf"

    def test_convert_delegates(self):
        wf = MagicMock()
        wf.convert_to_pdf.return_value = "/tmp/converted.pdf"
        svc = PDFMergeService(workflow=wf)
        result = svc.convert_to_pdf("/tmp/test.doc")
        assert result == "/tmp/converted.pdf"

    def test_add_page_numbers_delegates(self):
        wf = MagicMock()
        wf.add_page_numbers.return_value = b"pdf"
        svc = PDFMergeService(workflow=wf)
        result = svc.add_page_numbers(io.BytesIO(b"input"), start_page=1)
        assert result == b"pdf"

    def test_get_pdf_page_count_delegates(self):
        wf = MagicMock()
        wf.get_pdf_page_count.return_value = 5
        svc = PDFMergeService(workflow=wf)
        result = svc.get_pdf_page_count(io.BytesIO(b"test"))
        assert result == 5


# ── _cleanup_temp_files ───────────────────────────────────────────────


class TestCleanupTempFiles:
    def test_cleans_files(self):
        wf = PDFMergeWorkflow()
        with patch("apps.evidence.services.infrastructure.pdf_merge_service.Path") as MockPath:
            mock_path = MagicMock()
            MockPath.return_value = mock_path
            wf._cleanup_temp_files(["/tmp/f1.pdf", "/tmp/f2.pdf"])
            assert mock_path.unlink.call_count == 2

    def test_empty_list(self):
        wf = PDFMergeWorkflow()
        # Should not raise；空列表无文件可清
        assert wf._cleanup_temp_files([]) is None
