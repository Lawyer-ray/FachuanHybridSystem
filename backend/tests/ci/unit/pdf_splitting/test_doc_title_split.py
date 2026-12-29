"""按页面文书标题拆段的单元测试（合成页 / 占位文本，不引用真实案件内容）。

真实痛点：系统自动拆分回传件材料包时，LLM 把多份独立文书按「同一材料类别」并成
同一段/同一份 PDF——「开户许可证 + 法定代表人身份证 + 营业执照」合成一段，
「授权委托书 + 法定代表人身份证明书」合成一段。每份独立文书必须单独成段、单独
导出；但同一份文书跨页（两页送达地址确认书）不能被误拆。
"""

from __future__ import annotations

import json
from typing import Any

from apps.pdf_splitting.models import PdfSplitReviewFlag, PdfSplitSegmentType
from apps.pdf_splitting.services.split.doc_title_split import (
    extract_page_doc_title,
    looks_like_doc_title,
    normalize_doc_title,
    same_document_title,
    split_segment_by_title_boundaries,
    split_segments_by_document_titles,
    titles_conflict,
)
from apps.pdf_splitting.services.split.pipeline import detect_segments_with_fallback
from apps.pdf_splitting.services.split.segment_detector import SegmentDetector
from apps.pdf_splitting.services.split.split_models import PageDescriptor, SegmentDraft

TEMPLATE_KEY = "filing_materials_v1"


def _page(page_no: int, text: str, *, layout_title: str = "") -> PageDescriptor:
    return PageDescriptor(
        page_no=page_no,
        text=text,
        normalized_text=text,
        head_text=text[:240],
        source_method="ocr",
        ocr_failed=False,
        top_candidates=[],
        layout_title=layout_title,
    )


def _draft(start: int, end: int, *, seg_type: str = "party_identity", filename: str = "主体资格.pdf") -> SegmentDraft:
    return SegmentDraft(
        order=1,
        page_start=start,
        page_end=end,
        segment_type=seg_type,
        filename=filename,
        confidence=0.9,
        source_method="llm",
        review_flag=str(PdfSplitReviewFlag.NORMAL),
    )


class TestTitleDetection:
    def test_常见文书标题可识别(self) -> None:
        for title in (
            "开户许可证",
            "中华人民共和国居民身份证",
            "营业执照",
            "授权委托书",
            "法定代表人身份证明书",
            "律师事务所函",
            "送达地址确认书",
            "诉讼费用退费账户确认书",
        ):
            assert looks_like_doc_title(title), title

    def test_正文句子与条款行不当标题(self) -> None:
        assert not looks_like_doc_title("5.4 借款人应在本合同签订后办理抵押登记手续")
        assert not looks_like_doc_title("本合同项下担保范围包括主债权本金、利息及违约金")
        assert not looks_like_doc_title("甲方：某公司，住所地某市某区")
        assert not looks_like_doc_title("一、甲方决定中途不卖")
        assert not looks_like_doc_title("兹证明甲某系我单位职工，特此证明")

    def test_归一化去掉版式词与通用前缀(self) -> None:
        assert normalize_doc_title("中华人民共和国居民身份证") == normalize_doc_title("居民身份证")
        assert normalize_doc_title("营业执照（复印件）") == normalize_doc_title("营业执照")
        assert normalize_doc_title("授权委托书") == normalize_doc_title("授权委托")
        # 不同文书不能因为包含关系被归一到一起
        assert normalize_doc_title("法定代表人身份证") != normalize_doc_title("居民身份证")

    def test_提取页首标题优先版面标题(self) -> None:
        page = _page(2, "开户许可证\n核准号：J00000000000001\n存款人：某有限公司", layout_title="开户许可证")
        assert extract_page_doc_title(page) == "开户许可证"

    def test_无标题续页返回空串(self) -> None:
        page = _page(
            3,
            "第三条 委托权限\n第四条 委托期限\n第五条 其他约定\n第六条 本合同自双方签字盖章之日起生效",
        )
        assert extract_page_doc_title(page) == ""


class TestSplitSegmentByTitleBoundaries:
    def test_多标题相邻页被拆成多段(self) -> None:
        """开户许可证 / 身份证 / 营业执照 合成一段时，按页标题拆成 3 段。"""
        pages = {
            2: _page(2, "开户许可证\n核准号：J00000000000001"),
            3: _page(3, "中华人民共和国\n居民身份证\n姓名：甲某"),
            4: _page(4, "营业执照\n统一社会信用代码：000000000000000000"),
        }
        parts = split_segment_by_title_boundaries(_draft(2, 4), pages, template_key=TEMPLATE_KEY)

        assert [(p.page_start, p.page_end) for p in parts] == [(2, 2), (3, 3), (4, 4)]
        assert [p.filename for p in parts] == ["开户许可证.pdf", "居民身份证.pdf", "营业执照.pdf"]
        assert all(p.source_method == "llm_title_split" for p in parts)

    def test_委托材料两标题被拆成两段(self) -> None:
        pages = {
            9: _page(9, "授权委托书\n委托人：某有限公司"),
            10: _page(10, "法定代表人身份证明书\n兹证明甲某系我公司法定代表人"),
        }
        parts = split_segment_by_title_boundaries(
            _draft(9, 10, seg_type="authorization_materials", filename="委托材料.pdf"),
            pages,
            template_key=TEMPLATE_KEY,
        )

        assert [(p.page_start, p.page_end) for p in parts] == [(9, 9), (10, 10)]
        assert [p.filename for p in parts] == ["授权委托书.pdf", "法定代表人身份证明书.pdf"]
        assert [p.segment_type for p in parts] == [
            PdfSplitSegmentType.AUTHORIZATION_MATERIALS,
            PdfSplitSegmentType.PARTY_IDENTITY,
        ]

    def test_单份多页文书不被拆(self) -> None:
        """两页送达地址确认书：第 2 页重复标题或没有新标题，必须保持一段。"""
        pages = {
            5: _page(5, "送达地址确认书\n当事人：某公司"),
            6: _page(6, "送达地址确认书（续）\n收件人：甲某"),
            7: _page(7, "确认事项如下\n1. 电子送达\n2. 邮寄送达"),
        }
        draft = _draft(5, 7, seg_type="delivery_address_confirmation", filename="送达地址确认书.pdf")
        parts = split_segment_by_title_boundaries(draft, pages, template_key=TEMPLATE_KEY)

        assert len(parts) == 1
        assert (parts[0].page_start, parts[0].page_end) == (5, 7)
        assert parts[0].filename == "送达地址确认书.pdf"

    def test_混合场景_多页单份后紧跟另一份文书(self) -> None:
        pages = {
            1: _page(1, "授权委托书\n委托人：某公司\n受托人：甲某"),
            2: _page(2, "委托权限与期限\n代理权限：特别授权\n委托期限：自签署之日起"),
            3: _page(3, "律师事务所函\n致：某人民法院"),
            4: _page(4, "律师执业证\n执业证号：00000000000000000"),
        }
        draft = _draft(1, 4, seg_type="authorization_materials", filename="授权委托材料.pdf")
        parts = split_segment_by_title_boundaries(draft, pages, template_key=TEMPLATE_KEY)

        assert [(p.page_start, p.page_end) for p in parts] == [(1, 2), (3, 3), (4, 4)]
        assert [p.filename for p in parts] == ["授权委托书.pdf", "律师事务所函.pdf", "律师执业证.pdf"]

    def test_单页段原样返回(self) -> None:
        draft = _draft(3, 3)
        pages = {3: _page(3, "营业执照")}
        assert split_segment_by_title_boundaries(draft, pages, template_key=TEMPLATE_KEY) == [draft]


class TestSplitSegmentsByDocumentTitles:
    def test_整份结果按标题拆并重排order(self) -> None:
        pages = [
            _page(1, "民事起诉状\n原告：某公司\n诉讼请求：判令被告还款"),
            _page(2, "开户许可证\n核准号：J00000000000001"),
            _page(3, "居民身份证\n姓名：甲某"),
            _page(4, "营业执照\n统一社会信用代码：000000000000000000"),
        ]
        drafts = [
            SegmentDraft(1, 1, 1, "complaint", "民事起诉状.pdf", 0.9, "llm", "normal"),
            SegmentDraft(2, 2, 4, "party_identity", "主体资格.pdf", 0.9, "llm", "normal"),
        ]
        result = split_segments_by_document_titles(drafts, pages, template_key=TEMPLATE_KEY)

        assert [(d.page_start, d.page_end) for d in result] == [(1, 1), (2, 2), (3, 3), (4, 4)]
        assert [d.order for d in result] == [1, 2, 3, 4]

    def test_无需切分时原样返回不改order(self) -> None:
        pages = [_page(1, "民事起诉状\n诉讼请求：判令被告还款")]
        drafts = [SegmentDraft(0, 1, 1, "complaint", "民事起诉状.pdf", 0.9, "llm", "normal")]
        result = split_segments_by_document_titles(drafts, pages, template_key=TEMPLATE_KEY)

        assert result == drafts
        assert result[0].order == 0


class TestTitleMergeGuards:
    def test_不同标题段禁止合并(self) -> None:
        pages = [
            _page(1, "营业执照\n统一社会信用代码：000000000000000000"),
            _page(2, "居民身份证\n姓名：甲某"),
        ]
        left = _draft(1, 1)
        right = _draft(2, 2)
        assert titles_conflict(left, right, pages=pages) is True
        assert same_document_title(left, right, pages=pages) is False

    def test_相同标题段允许合并且标题缺失不算同一份(self) -> None:
        pages = [
            _page(1, "送达地址确认书\n当事人：某公司"),
            _page(2, "送达地址确认书（续）\n收件人：甲某"),
            _page(3, "确认事项如下\n1. 电子送达"),
        ]
        assert same_document_title(_draft(1, 1), _draft(2, 2), pages=pages) is True
        assert same_document_title(_draft(2, 2), _draft(3, 3), pages=pages) is False

    def test_规则引擎相邻同类型不再误并不同标题的身份证明(self) -> None:
        pages = [
            _page(2, "开户许可证\n核准号：J00000000000001"),
            _page(3, "居民身份证\n姓名：甲某"),
            _page(4, "营业执照\n统一社会信用代码：000000000000000000"),
        ]
        for page in pages:
            page.top_candidates = [
                {
                    "segment_type": PdfSplitSegmentType.PARTY_IDENTITY,
                    "label": "双方当事人主体信息",
                    "score": 0.8,
                    "matched_strong": ["身份证"],
                    "matched_weak": [],
                }
            ]
        segments = [
            SegmentDraft(1, 2, 2, "party_identity", "a.pdf", 0.8, "rule", "normal"),
            SegmentDraft(2, 3, 3, "party_identity", "b.pdf", 0.8, "rule", "normal"),
            SegmentDraft(3, 4, 4, "party_identity", "c.pdf", 0.8, "rule", "normal"),
        ]
        result = SegmentDetector()._merge_adjacent_pack_segments(segments, pages=pages)
        assert [(s.page_start, s.page_end) for s in result] == [(2, 2), (3, 3), (4, 4)]

    def test_规则引擎相同标题的续页仍合并(self) -> None:
        pages = [
            _page(5, "送达地址确认书\n当事人：某公司"),
            _page(6, "送达地址确认书（续）\n收件人：甲某"),
        ]
        segments = [
            SegmentDraft(1, 5, 5, "party_identity", "送达地址确认书.pdf", 0.8, "rule", "normal"),
            SegmentDraft(2, 6, 6, "party_identity", "送达地址确认书.pdf", 0.8, "rule", "normal"),
        ]
        result = SegmentDetector()._merge_adjacent_pack_segments(segments, pages=pages)
        assert len(result) == 1
        assert (result[0].page_start, result[0].page_end) == (5, 6)

    def test_无页面信息时保留旧合并行为(self) -> None:
        """既有测试桩不传 pages，行为保持兼容（不引入必填参数）。"""
        segments = [
            SegmentDraft(1, 1, 2, "party_identity", "a.pdf", 0.8, "rule", "normal"),
            SegmentDraft(2, 3, 4, "party_identity", "b.pdf", 0.8, "rule", "normal"),
        ]
        result = SegmentDetector()._merge_adjacent_pack_segments(segments)
        assert len(result) == 1


class _CombinedLLM:
    """按预置分段原样返回（模拟 LLM 把多份独立文书合成一段）。"""

    def __init__(self, segments: list[dict[str, Any]]) -> None:
        self.segments = segments

    def detect(self, pages: list[Any], *, template_key: str) -> list[Any]:
        from apps.pdf_splitting.services.split.llm_segment_detector import parse_llm_segments

        return parse_llm_segments(
            json.dumps({"segments": self.segments}, ensure_ascii=False),
            total_pages=len(pages),
            template_key=template_key,
        )


class TestPipelineTitleSplit:
    def test_LLM合并段在pipeline出口按标题拆开(self) -> None:
        pages = [
            _page(1, "民事起诉状\n原告：某公司\n被告：甲某\n诉讼请求：判令被告还款"),
            _page(2, "开户许可证\n核准号：J00000000000001"),
            _page(3, "居民身份证\n姓名：甲某"),
            _page(4, "营业执照\n统一社会信用代码：000000000000000000"),
            _page(9, "授权委托书\n委托人：某公司\n受托人：乙某"),
            _page(10, "法定代表人身份证明书\n兹证明甲某系我公司法定代表人"),
        ]
        llm = _CombinedLLM(
            [
                {"page_start": 1, "page_end": 1, "type": "complaint", "label": "民事起诉状", "confidence": 0.9},
                {"page_start": 2, "page_end": 4, "type": "party_identity", "label": "主体资格材料", "confidence": 0.9},
                {
                    "page_start": 9,
                    "page_end": 10,
                    "type": "authorization_materials",
                    "label": "委托材料",
                    "confidence": 0.9,
                },
            ]
        )
        # 让页号 5..8 不出现（用前 5 页的合成页 + 9/10 页补在全覆盖输入里会更真实；
        # 这里直接构造 1..10 的页，5..8 放无标题正文）
        full_pages = [pages[0], pages[1], pages[2], pages[3]]
        full_pages += [_page(no, "中间正文页\n第%d页" % no) for no in range(5, 9)]
        full_pages += [pages[4], pages[5]]
        drafts, summary = detect_segments_with_fallback(full_pages, template_key=TEMPLATE_KEY, llm_segment_detector=llm)

        by_span = {(d.page_start, d.page_end): d for d in drafts}
        assert (2, 2) in by_span and by_span[(2, 2)].filename == "开户许可证.pdf"
        assert (3, 3) in by_span and by_span[(3, 3)].filename == "居民身份证.pdf"
        assert (4, 4) in by_span and by_span[(4, 4)].filename == "营业执照.pdf"
        assert (9, 9) in by_span and by_span[(9, 9)].filename == "授权委托书.pdf"
        assert (10, 10) in by_span and by_span[(10, 10)].filename == "法定代表人身份证明书.pdf"
        assert summary["segment_backend"] == "llm"

    def test_单份多页文书经pipeline仍是一段(self) -> None:
        pages = [
            _page(1, "送达地址确认书\n当事人：某公司"),
            _page(2, "送达地址确认书（续）\n收件人：甲某"),
        ]
        llm = _CombinedLLM(
            [
                {
                    "page_start": 1,
                    "page_end": 2,
                    "type": "delivery_address_confirmation",
                    "label": "送达地址确认书",
                    "confidence": 0.9,
                },
            ]
        )
        drafts, _summary = detect_segments_with_fallback(pages, template_key=TEMPLATE_KEY, llm_segment_detector=llm)

        assert [(d.page_start, d.page_end) for d in drafts] == [(1, 2)]
        assert drafts[0].filename == "送达地址确认书.pdf"
