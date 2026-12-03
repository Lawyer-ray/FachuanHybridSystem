"""
Unit tests for contracts/services/archive/generation/pdf_utils.py.

Covers:
  - Constants (A4 dimensions, tolerance)
  - scale_pages_to_a4 (no materials path)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.contracts.services.archive.generation.pdf_utils import A4_H, A4_W, TOLERANCE


class TestConstants:
    def test_a4_dimensions(self) -> None:
        assert A4_W == 595.0
        assert A4_H == 842.0

    def test_tolerance(self) -> None:
        assert TOLERANCE == 1.0


class TestScalePagesToA4:
    def test_no_materials(self) -> None:
        from apps.contracts.services.archive.generation.pdf_utils import scale_pages_to_a4

        contract = MagicMock()
        contract.id = 1
        with patch("apps.contracts.services.archive.generation.pdf_utils.FinalizedMaterial") as mock_model:
            mock_model.objects.filter.return_value.order_by.return_value = []
            result = scale_pages_to_a4(contract)
        assert result["success"] is True
        assert result["scaled_count"] == 0


class TestDocxPageSizes:
    """docx 的纸张尺寸（`sectPr/pgSz`，twips）——A4 体检不调 LibreOffice 的凭据。"""

    @staticmethod
    def _docx(tmp_path: Path, w_twips: str, h_twips: str) -> Path:
        import zipfile

        ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:document xmlns:w="{ns}"><w:body><w:sectPr>'
            f'<w:pgSz w:w="{w_twips}" w:h="{h_twips}"/>'
            "</w:sectPr></w:body></w:document>"
        )
        path = tmp_path / "doc.docx"
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("word/document.xml", xml)
        return path

    def test_a4_twips_become_a4_points(self, tmp_path: Path) -> None:
        from apps.contracts.services.archive.generation.pdf_utils import docx_page_sizes, is_a4_size

        sizes = docx_page_sizes(self._docx(tmp_path, "11906", "16838"))  # 210×297mm
        assert sizes is not None and len(sizes) == 1
        assert is_a4_size(*sizes[0]), "A4 的 twips 换算成 pt 后必须仍判成 A4"

    def test_letter_is_flagged(self, tmp_path: Path) -> None:
        from apps.contracts.services.archive.generation.pdf_utils import docx_page_sizes, is_a4_size

        sizes = docx_page_sizes(self._docx(tmp_path, "12240", "15840"))  # 8.5×11in
        assert sizes is not None
        assert not is_a4_size(*sizes[0]), "Letter 排版必须被标成非 A4（现场那份起诉状就是它）"

    def test_unreadable_returns_none(self, tmp_path: Path) -> None:
        from apps.contracts.services.archive.generation.pdf_utils import docx_page_sizes

        broken = tmp_path / "broken.docx"
        broken.write_bytes(b"not a zip")
        assert docx_page_sizes(broken) is None, "读不出来要记「没体检成」，不能当成非 A4"


class TestToA4Document:
    """合并前自动转 A4（2026-12-03：非 A4 的扫描件/截图页混进卷宗）。"""

    @staticmethod
    def _doc(*sizes: tuple[float, float]) -> Any:
        import pymupdf as fitz

        doc = fitz.open()
        for w, h in sizes:
            doc.new_page(width=w, height=h)
        return doc

    def test_letter_and_a5_are_fitted_and_landscape_is_kept(self) -> None:
        from apps.contracts.services.archive.generation.pdf_utils import to_a4_document

        doc = self._doc((A4_W, A4_H), (612, 792), (A4_H, A4_W), (420, 595))
        try:
            out, scaled = to_a4_document(doc)
            try:
                assert scaled == 2, "Letter 与 A5 两页应当被转换"
                assert out is not doc, "有非 A4 页时必须新建文档（不能就地改）"
                assert out.page_count == 4, "页数不能变"
                assert [(round(p.rect.width), round(p.rect.height)) for p in out] == [
                    (595, 842),  # 原 A4 纵向：原样搬
                    (595, 842),  # Letter → A4 纵向
                    (842, 595),  # A4 横向：保持横向，不硬压成纵向
                    (595, 842),  # A5 → A4 纵向
                ]
            finally:
                out.close()
        finally:
            doc.close()

    def test_all_a4_returns_same_doc_without_copy(self) -> None:
        from apps.contracts.services.archive.generation.pdf_utils import to_a4_document

        doc = self._doc((A4_W, A4_H), (A4_H, A4_W))
        try:
            out, scaled = to_a4_document(doc)
            assert scaled == 0
            assert out is doc, "全 A4 时不许复制（绝大多数卷宗走这条零成本路径）"
        finally:
            doc.close()


class TestAddPageNumbers:
    def test_function_callable(self) -> None:
        """Verify add_page_numbers function exists and is callable."""
        from apps.contracts.services.archive.generation.pdf_utils import add_page_numbers

        assert callable(add_page_numbers)
