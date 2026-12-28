"""Tests for contract_review.services.review.paragraph_text_index."""

from __future__ import annotations

from docx import Document

from apps.contract_review.services.formatting.docx_revision_tool import DocxRevisionTool
from apps.contract_review.services.review.paragraph_text_index import ParagraphTextIndex


class TestParagraphTextIndex:
    def test_candidates_returns_matches_in_document_order(self):
        doc = Document()
        doc.add_paragraph("无关条款")
        doc.add_paragraph("付款周期为三十日")
        doc.add_paragraph("付款周期为三十日的例外")
        index = ParagraphTextIndex(doc)

        hits = [(position, para.text) for position, para in index.candidates("付款周期")]

        assert [position for position, _ in hits] == [1, 2]

    def test_candidates_empty_original_yields_nothing(self):
        doc = Document()
        doc.add_paragraph("任意文本")
        assert list(ParagraphTextIndex(doc).candidates("")) == []

    def test_candidates_no_match_yields_nothing(self):
        doc = Document()
        doc.add_paragraph("任意文本")
        assert list(ParagraphTextIndex(doc).candidates("不存在的句子")) == []

    def test_cached_text_is_stale_until_refreshed(self):
        """段落被改写后缓存文本滞后，`refresh` 只让那一条失效。"""
        doc = Document()
        doc.add_paragraph("第一条")
        para = doc.add_paragraph("第二条")
        index = ParagraphTextIndex(doc)
        assert list(index.candidates("第二条")) != []

        para.add_run("新增内容")
        # 未刷新前缓存里还是旧文本：索引不自己重拼（这正是省掉 O(n²) 的来源）
        assert list(index.candidates("新增内容")) == []

        index.refresh(1)
        assert [position for position, _ in index.candidates("新增内容")] == [1]
        # 其它段落的缓存不受影响
        assert [position for position, _ in index.candidates("第一条")] == [0]

    def test_apply_to_any_paragraph_reuses_index_and_refreshes_hit(self):
        from apps.contract_review.services.formatting.docx_revision_tool import visible_text
        from apps.contract_review.services.review.review_service import _apply_to_any_paragraph

        doc = Document()
        doc.add_paragraph("前言")
        target = doc.add_paragraph("乙方应在三十日内付款")
        index = ParagraphTextIndex(doc)
        tool = DocxRevisionTool()

        assert _apply_to_any_paragraph(
            doc, tool, "乙方应在三十日内付款", "甲方应在六十日内付款", author="法穿SI", index=index
        )
        # 修订落在目标段落（python-docx 看不到 ins，改用现行文本口径复核）
        assert visible_text(target) == "甲方应在六十日内付款"
        assert doc.paragraphs[0].text == "前言"

        # 整段被替换后缓存文本已随落笔刷新（直接 run 空了）：旧文本不再命中
        assert list(index.candidates("乙方应在三十日内付款")) == []
        # 索引仍在且其余段落照旧命中
        assert [position for position, _ in index.candidates("前言")] == [0]

    def test_apply_to_any_paragraph_empty_original_returns_false(self):
        from apps.contract_review.services.review.review_service import _apply_to_any_paragraph

        doc = Document()
        doc.add_paragraph("任意文本")
        assert not _apply_to_any_paragraph(doc, DocxRevisionTool(), "", "x")
