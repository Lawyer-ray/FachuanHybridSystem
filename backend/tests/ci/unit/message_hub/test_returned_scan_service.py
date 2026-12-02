"""回传件归位（切单份 → 认案 → 落案件文件夹）的纯函数测试。

只测「错了会让材料落错卷宗」的那几件，其余（取字节、OCR、分段、写盘）留在服务里靠
集成链路覆盖：

1. **认案候选的去重与截断**：同一案件出现两次只留分数高的那条、顺序稳定（同输入同输出），
   否则「候选清单」每次刷新都在跳，人没法判断这次比上次多了还是少了哪个案子；
2. **逐页案号抽取**：回传件事先没有任何结构化信息，案号只可能印在扫描件里，抽错/抽漏
   直接决定「自动归位」成不成立；
3. **分段摘要**：人工确认就是靠 ``page_start/page_end`` 重放切份，label 错则落盘名错；
4. **PDF 附件筛选**：筛错等于对一份 Word 跑 ``analyze_pdf``（必炸），筛漏等于整条链路不触发；
5. **零查询契约**：自动归位挂在同步尾部，每轮同步都会调到这里，没开的来源一次 DB 往返都不该有。
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from apps.message_hub.models import ReturnedFiling
from apps.message_hub.services.returned_scan_service import (
    CANDIDATE_LIMIT,
    PARTY_MATCH_SCORE,
    _attachment_name,
    _candidate,
    _case_name_of,
    _dedupe_candidates,
    _doc_type_of,
    _is_pdf_attachment,
    _page_case_numbers,
    _pdf_attachments,
    _segment_summaries,
    auto_case_file_for_source,
    auto_case_file_ready,
)
from apps.pdf_splitting.services.split.split_models import SegmentDraft

CASE_NUMBER = "（2099）测01民初999001号"  # privacy-allow: 纯虚构案号，仅用于归一化断言
CASE_NUMBER_OTHER = "（2099）测01民初999002号"  # privacy-allow: 纯虚构案号，仅用于去重断言
#: 半角括号 + 无空格写法，用来验证归一化（同样是虚构案号）
CASE_NUMBER_HALF_WIDTH = "(20XX)粤02民终某某号"
CASE_NUMBER_HALF_WIDTH_NORMALIZED = "（20XX）粤02民终某某号"


def _draft(
    *,
    order: int = 1,
    page_start: int = 1,
    page_end: int = 2,
    filename: str = "起诉状.pdf",
    segment_type: str = "complaint",
) -> SegmentDraft:
    return SegmentDraft(
        order=order,
        page_start=page_start,
        page_end=page_end,
        segment_type=segment_type,
        filename=filename,
        confidence=0.9,
        source_method="llm",
        review_flag="",
    )


class TestPageCaseNumbers:
    """逐页抽案号：认案的唯一「确定命中」来源。"""

    def test_extracts_from_each_page(self) -> None:
        numbers = _page_case_numbers([f"案号：{CASE_NUMBER}", f"……{CASE_NUMBER_OTHER}……"])
        assert numbers == [CASE_NUMBER, CASE_NUMBER_OTHER]

    def test_normalizes_half_width_brackets_and_spaces(self) -> None:
        """扫描件里全角/半角括号、年份后多一个空格都是常态，归一化后才能与库里比对。"""
        numbers = _page_case_numbers(["(2099)测01民初999003号"])  # privacy-allow: 纯虚构案号
        assert numbers == ["（2099）测01民初999003号"]  # privacy-allow: 半角转全角的归一化断言

    def test_dedupes_across_pages_preserving_order(self) -> None:
        numbers = _page_case_numbers([CASE_NUMBER, CASE_NUMBER, CASE_NUMBER_OTHER])
        assert numbers == [CASE_NUMBER, CASE_NUMBER_OTHER]

    def test_returns_empty_when_no_case_number(self) -> None:
        """回传件里没印案号是常态（客户只签了字），不能抛错。"""
        assert _page_case_numbers(["授权委托书", "委托人名称：某某饲料实业有限公司"]) == []

    def test_ignores_dates(self) -> None:
        """「2025年12月17号」是日期不是案号：误当案号会去库里搜一个不存在的案件。"""
        assert _page_case_numbers(["签署日期：2025年12月17号"]) == []


class TestCandidates:
    """候选清单：给人点的，必须稳定、去重、可控长度。"""

    def test_candidate_shape_matches_ledger_contract(self) -> None:
        entry = _candidate(
            target_kind=ReturnedFiling.TargetKind.CASE,
            target_id=7,
            name="某某饲料诉某某公司案",
            reason="案号命中 X",
            score=1.0,
        )
        assert entry == {
            "target_kind": "case",
            "case_id": 7,
            "name": "某某饲料诉某某公司案",
            "reason": "案号命中 X",
            "score": 1.0,
        }

    def test_dedupes_same_case_keeping_higher_score(self) -> None:
        """同一案件既被案号命中（1.0）又被当事人命中（0.6）时，只留案号那条。"""
        entries = [
            {"case_id": 7, "name": "某案", "reason": "当事人命中 某某", "score": PARTY_MATCH_SCORE},
            {"case_id": 7, "name": "某案", "reason": "案号命中 某号", "score": 1.0},
        ]
        assert _dedupe_candidates(entries) == [{"case_id": 7, "name": "某案", "reason": "案号命中 某号", "score": 1.0}]

    def test_orders_by_case_id_ascending(self) -> None:
        entries = [
            _candidate(
                target_kind=ReturnedFiling.TargetKind.CASE,
                target_id=i,
                name=f"案{i}",
                reason="候选",
                score=PARTY_MATCH_SCORE,
            )
            for i in (9, 3)
        ]
        assert [item["case_id"] for item in _dedupe_candidates(entries)] == [3, 9]

    def test_truncates_to_limit(self) -> None:
        entries = [
            _candidate(
                target_kind=ReturnedFiling.TargetKind.CASE,
                target_id=i,
                name=f"案{i}",
                reason="候选",
                score=PARTY_MATCH_SCORE,
            )
            for i in range(1, 9)
        ]
        kept = _dedupe_candidates(entries)
        assert len(kept) == CANDIDATE_LIMIT
        assert [item["case_id"] for item in kept] == [1, 2, 3, 4, 5]

    def test_drops_invalid_case_ids(self) -> None:
        entries = [{"case_id": 0, "name": "", "reason": "", "score": 0.0}, {"case_id": "x", "name": "", "reason": ""}]
        assert _dedupe_candidates(entries) == []

    def test_case_name_lookup_by_case_id(self) -> None:
        entries = [
            _candidate(
                target_kind=ReturnedFiling.TargetKind.CASE,
                target_id=7,
                name="某案",
                reason="候选",
                score=1.0,
            )
        ]
        assert _case_name_of(entries, 7) == "某案"
        assert _case_name_of(entries, 8) == ""


class TestSegmentSummaries:
    """分段摘要 = 落盘名 + 人工确认的切份依据。"""

    def test_doc_type_is_filename_without_suffix(self) -> None:
        assert _doc_type_of(_draft(filename="起诉状.pdf")) == "起诉状"

    def test_doc_type_falls_back_to_segment_type(self) -> None:
        assert _doc_type_of(_draft(filename="", segment_type="authorization")) == "authorization"

    def test_doc_type_falls_back_to_placeholder(self) -> None:
        """空名会让 resolve_subdir 只能落兜底目录，且台账上看不出这是哪一份。"""
        assert _doc_type_of(_draft(filename="", segment_type="")) == "未识别材料"

    def test_summary_keeps_page_range_for_replay(self) -> None:
        segments = _segment_summaries([_draft(order=2, page_start=3, page_end=5, filename="授权委托书.pdf")])
        assert segments == [{"order": 2, "page_start": 3, "page_end": 5, "label": "授权委托书"}]


class TestPdfAttachments:
    """只有 PDF 能进 analyze_pdf；筛错等于对 Word 跑 OCR。"""

    def test_matches_by_content_type(self) -> None:
        assert _is_pdf_attachment({"filename": "扫描件", "content_type": "application/pdf"}) is True

    def test_matches_by_suffix_when_content_type_missing(self) -> None:
        """IMAP 来信的 content_type 常是 octet-stream，只看它会把真扫描件漏掉。"""
        assert _is_pdf_attachment({"filename": "回传件.PDF", "content_type": ""}) is True
        assert _is_pdf_attachment({"original_filename": "回传件.pdf"}) is True

    def test_rejects_non_pdf(self) -> None:
        assert _is_pdf_attachment({"filename": "合同.docx", "content_type": "application/msword"}) is False

    def test_keeps_order_and_drops_non_pdf(self) -> None:
        attachments = [
            {"filename": "封面.pdf", "part_index": 0},
            {"filename": "清单.xlsx", "part_index": 1},
            {"filename": "正文.pdf", "part_index": 2},
        ]
        assert [att["part_index"] for att in _pdf_attachments(attachments)] == [0, 2]

    def test_attachment_name_prefers_custom_name(self) -> None:
        assert _attachment_name({"custom_filename": "已改名.pdf", "filename": "1238_001.pdf"}, 0) == "已改名.pdf"
        assert _attachment_name({"filename": "1238_001.pdf"}, 0) == "1238_001.pdf"
        assert _attachment_name({}, 3) == "attachment_3"


def _source(since: date | None, source_type: str = "imap") -> SimpleNamespace:
    """够 ``auto_case_file_ready`` / ``auto_case_file_for_source`` 用的最小来源替身（不落库）。"""
    return SimpleNamespace(
        auto_case_file_since=since,
        source_type=source_type,
        display_name="测试邮箱",
    )


class TestAutoCaseFileGate:
    def test_disabled_without_since(self) -> None:
        assert auto_case_file_ready(_source(None)) is False

    def test_enabled_for_imap_with_since(self) -> None:
        assert auto_case_file_ready(_source(date(2026, 12, 1))) is True

    def test_non_imap_source_never_auto_files(self) -> None:
        """非 IMAP 来源配了起始时间也没有回传件可归位：若放行，每轮同步都会重试同一批
        消息并各写一条 failed 台账（它们永远成功不了）。"""
        assert auto_case_file_ready(_source(date(2026, 12, 1), source_type="court_inbox")) is False

    @pytest.mark.parametrize(
        ("since", "source_type"),
        [(None, "imap"), (date(2026, 12, 1), "court_inbox")],
    )
    def test_disabled_source_is_zero_query(self, since: date | None, source_type: str) -> None:
        """没开自动归位 → 直接全 0。

        本条**没有** ``pytest.mark.django_db``：实现若偷偷先查一次库，pytest-django 会直接报
        "Database access not allowed"——这条断言本身就是零查询契约。
        """
        assert auto_case_file_for_source(_source(since, source_type)) == {
            "examined": 0,
            "filed": 0,
            "needs_confirm": 0,
            "skipped": 0,
            "version_drift": 0,
            "ambiguous": 0,
        }
