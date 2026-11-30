"""EvidenceAuditService 体检规则测试。

一条规则至少一例，另外专门守住三类假警报：
  · 没有识别文本时不得报"金额/日期缺失"（那时"找不到"是必然的，只该报 EVID_NO_TEXT）；
  · 归一化过的写法（千分位/全角数字、`2024年3月1日` vs `2024-03-01`）不得误报；
  · 空 file_hash、三性说明结构异常、清单缺 start_page 这类"数据不全"不得当成缺陷。
"""

from __future__ import annotations

import ast
import inspect
from types import SimpleNamespace
from typing import Any

from apps.evidence.services.checks import (
    EvidenceAuditService,
    evidence_audit_service,
    rules_pages,
    rules_text,
    text_signals,
)


def _item(**overrides: Any) -> SimpleNamespace:
    """一条"体检干净"的证据：默认各字段自洽，用例只改自己关心的那一项。"""
    base: dict[str, Any] = {
        "id": 1,
        "order": 1,
        "name": "证据一",
        "file": "evidence/a.pdf",
        "page_count": 2,
        "page_start": 1,
        "page_end": 2,
        "file_hash": "",
        "original_status": "has_original",
        "three_properties": {},
        "purpose": "证明双方存在真实借款关系并已实际放款",
        "ocr_text": "借款合同，双方签字盖章。",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _list_items(count: int, **overrides: Any) -> list[SimpleNamespace]:
    """order 递增、页码自洽的若干条目：保证用例里不会混进 EVID_PAGE_RANGE_STALE。"""
    items: list[SimpleNamespace] = []
    for index in range(1, count + 1):
        items.append(_item(id=index, order=index, page_count=1, page_start=index, page_end=index, **overrides))
    return items


def _authenticity(reason: str) -> dict[str, Any]:
    """三性说明的 authenticity.reason：只关心真实性理由的用例用它拼装。"""
    return {"authenticity": {"reason": reason}}


def _audit(items: list[Any], *, start_page: int | None = 1, total_pages: int | None = None) -> list[dict[str, Any]]:
    evidence_list = SimpleNamespace(start_page=start_page, total_pages=total_pages)
    return EvidenceAuditService().audit_list(evidence_list=evidence_list, items=items)


def _codes(findings: list[dict[str, Any]]) -> list[str]:
    return [finding["code"] for finding in findings]


class TestCleanList:
    def test_clean_list_has_no_findings(self) -> None:
        assert _audit(_list_items(2)) == []

    def test_repeated_calls_return_identical_findings(self) -> None:
        """体检是纯函数：同一份数据连调两次，结果一模一样。"""
        svc = EvidenceAuditService()
        items = [_item(file="")]
        first = svc.audit_list(evidence_list=SimpleNamespace(start_page=1), items=items)
        second = svc.audit_list(evidence_list=SimpleNamespace(start_page=1), items=items)
        assert first == second


class TestFileRules:
    def test_no_file_reported(self) -> None:
        findings = _audit([_item(file="")])
        assert _codes(findings) == ["EVID_NO_FILE"]
        assert findings[0]["severity"] == "yellow"
        assert findings[0]["title"] == "第1条没有证据文件"
        assert findings[0]["item_id"] == 1

    def test_page_count_zero_needs_a_file(self) -> None:
        findings = _audit([_item(page_count=0, page_start=None, page_end=None)])
        assert _codes(findings) == ["EVID_PAGE_COUNT_ZERO"]
        assert findings[0]["title"] == "第1条页数为 0，合并/打印时不占页"

    def test_no_file_item_does_not_also_report_page_count_zero(self) -> None:
        findings = _audit([_item(file=None, page_count=0)])
        assert _codes(findings) == ["EVID_NO_FILE"]

    def test_unsaved_item_reports_none_item_id(self) -> None:
        findings = _audit([_item(id=None, file="")])
        assert findings[0]["item_id"] is None


class TestPageRange:
    def test_stale_ranges_after_reorder(self) -> None:
        # 排序已改成 1、2，页码却还停在上一次计算：第 1 条存 P3-4，第 2 条存 P1-2。
        items = [
            _item(id=1, order=1, page_count=2, page_start=3, page_end=4),
            _item(id=2, order=2, page_count=2, page_start=1, page_end=2),
        ]
        findings = _audit(items)
        assert _codes(findings) == ["EVID_PAGE_RANGE_STALE", "EVID_PAGE_RANGE_STALE"]
        assert {finding["severity"] for finding in findings} == {"red"}
        assert findings[0]["title"] == "第1条页码与当前顺序不符：应为 p1-p2，实为 p3-p4"
        assert findings[1]["title"] == "第2条页码与当前顺序不符：应为 p3-p4，实为 p1-p2"

    def test_expected_range_starts_from_list_start_page(self) -> None:
        findings = _audit([_item(page_count=3, page_start=1, page_end=3)], start_page=11)
        assert findings[0]["title"] == "第1条页码与当前顺序不符：应为 p11-p13，实为 p1-p3"

    def test_never_calculated_range_reported_as_unset(self) -> None:
        findings = _audit([_item(page_start=None, page_end=None)])
        assert findings[0]["title"] == "第1条页码与当前顺序不符：应为 p1-p2，实为 未设置"

    def test_zero_page_item_skipped_by_page_range_rule(self) -> None:
        findings = _audit([_item(page_count=0, page_start=None, page_end=None)])
        assert "EVID_PAGE_RANGE_STALE" not in _codes(findings)

    def test_missing_start_page_skips_page_range_rule(self) -> None:
        findings = _audit([_item(page_start=99, page_end=100)], start_page=None)
        assert findings == []


class TestDuplicateFile:
    def test_duplicate_reported_on_later_item_only(self) -> None:
        items = _list_items(3, file_hash="a" * 64)
        findings = _audit(items)
        assert _codes(findings) == ["EVID_DUPLICATE_FILE", "EVID_DUPLICATE_FILE"]
        assert findings[0]["item_id"] == 2
        assert findings[0]["title"] == "第2条与第1条是同一份文件"
        assert findings[1]["item_id"] == 3
        assert findings[1]["title"] == "第3条与第1条是同一份文件"

    def test_empty_hash_is_not_a_duplicate(self) -> None:
        """没算过哈希（空串）不能判成同一份文件。"""
        assert _audit(_list_items(3, file_hash="")) == []


class TestOriginalConflict:
    def test_copy_only_conflicts_with_checked_original(self) -> None:
        findings = _audit(
            [
                _item(
                    original_status="copy_only",
                    three_properties={"authenticity": {"reason": "已核对原件，与复印件一致"}},
                )
            ]
        )
        assert _codes(findings) == ["EVID_ORIGINAL_CONFLICT"]
        assert findings[0]["severity"] == "yellow"
        assert findings[0]["title"] == "三性说明写了核对原件，但原件状态是「仅复印件」"
        assert "copy_only" in findings[0]["detail"]

    def test_empty_original_status_also_conflicts(self) -> None:
        findings = _audit([_item(original_status="", three_properties={"authenticity": {"reason": "核对原件无误"}})])
        assert _codes(findings) == ["EVID_ORIGINAL_CONFLICT"]
        assert "original_status 为空" in findings[0]["detail"]

    def test_reason_without_original_word_not_reported(self) -> None:
        assert (
            _audit([_item(original_status="copy_only", three_properties={"authenticity": {"reason": "复印件清晰"}})])
            == []
        )

    def test_broken_three_properties_shape_ignored(self) -> None:
        assert _audit([_item(three_properties="不是字典")]) == []


class TestPurposeShort:
    def test_short_purpose_reported(self) -> None:
        findings = _audit([_item(purpose="同上")])
        assert _codes(findings) == ["EVID_PURPOSE_SHORT"]
        assert findings[0]["title"] == "第1条证明目的不足 8 字，多为占位"

    def test_whitespace_only_purpose_counts_as_short(self) -> None:
        findings = _audit([_item(purpose="   \u3000  ")])
        assert _codes(findings) == ["EVID_PURPOSE_SHORT"]
        assert "（空）" in findings[0]["detail"]

    def test_eight_chars_purpose_passes(self) -> None:
        assert _audit([_item(purpose="证明借款关系存在")]) == []


class TestNoText:
    def test_no_text_reported(self) -> None:
        findings = _audit([_item(ocr_text="")])
        assert _codes(findings) == ["EVID_NO_TEXT"]
        assert findings[0]["title"] == "第1条没有识别文本（扫描件/未 OCR），文本级核验做不了"

    def test_no_text_suppresses_money_and_date_checks(self) -> None:
        """假警报防护：没文本时"找不到金额/日期"是必然的，只报 EVID_NO_TEXT。"""
        findings = _audit([_item(purpose="证明借款50000元于2024年3月1日到期未还", ocr_text="  ")])
        assert _codes(findings) == ["EVID_NO_TEXT"]


class TestMoneyMissing:
    def test_money_absent_from_text_reported(self) -> None:
        findings = _audit([_item(purpose="证明借款50000元已交付且到期未还", ocr_text="借款合同，双方签字盖章。")])
        assert _codes(findings) == ["EVID_MONEY_MISSING"]
        assert "「50000元」" in findings[0]["title"]

    def test_money_present_in_text_not_reported(self) -> None:
        assert _audit([_item(purpose="证明借款50000元已交付", ocr_text="借款金额 50000 元")]) == []

    def test_thousands_separator_and_fullwidth_normalized(self) -> None:
        """假警报防护：`50,000 元`、`５００００元` 与 `50000元` 是同一笔钱。"""
        for text in ("借款 50,000 元整", "借款５００００元整"):
            assert _audit([_item(purpose="证明借款50000元已交付", ocr_text=text)]) == []


class TestDateMissing:
    def test_date_absent_from_text_reported(self) -> None:
        findings = _audit([_item(purpose="证明借款于2024年3月1日到期未还", ocr_text="借款合同，双方签字盖章。")])
        assert _codes(findings) == ["EVID_DATE_MISSING"]
        assert "2024年3月1" in findings[0]["title"]

    def test_date_present_in_text_not_reported(self) -> None:
        assert _audit([_item(purpose="证明借款于2024年3月1日到期", ocr_text="到期日为2024年3月1日")]) == []

    def test_date_format_mismatch_not_reported(self) -> None:
        """假警报防护：`2024年3月1日`、`2024-03-01`、`20240301` 是同一天。"""
        purpose = "证明借款于2024年3月1日到期未还"
        for text in ("到期日 2024-03-01", "到期日 2024/3/1", "到期日 20240301"):
            assert _audit([_item(purpose=purpose, ocr_text=text)]) == []


class TestOrderingAndCounts:
    def test_red_first_then_order_then_code(self) -> None:
        items = [
            _item(id=1, order=1, purpose="同上", page_count=2, page_start=1, page_end=2),
            _item(id=2, order=2, page_count=2, page_start=7, page_end=8, file_hash="b" * 64),
            _item(id=3, order=3, page_count=2, page_start=9, page_end=10, file_hash="b" * 64),
        ]
        findings = _audit(items)
        # 重复文件是 yellow（保留先出现的那条即可），所以 red 全排在前面，yellow 内再按条目序号。
        assert _codes(findings) == [
            "EVID_PAGE_RANGE_STALE",
            "EVID_PAGE_RANGE_STALE",
            "EVID_PURPOSE_SHORT",
            "EVID_DUPLICATE_FILE",
        ]

    def test_counts_split_red_and_yellow(self) -> None:
        items = [
            _item(id=1, order=1, purpose="同上", page_count=2, page_start=9, page_end=10),
            _item(id=2, order=2, page_count=1, page_start=3, page_end=3, file_hash=""),
        ]
        findings = _audit(items)
        assert EvidenceAuditService().counts(findings) == {"red": 1, "yellow": 1}

    def test_finding_shape(self) -> None:
        findings = _audit([_item(file="")])
        assert set(findings[0]) == {"code", "severity", "item_id", "title", "detail"}
        assert findings[0]["title"] and findings[0]["detail"]


class TestLayerContract:
    def test_service_imports_no_django_or_models(self) -> None:
        """分层硬约束：对象由调用方传入，checks 各模块自己不 import Model、不碰 django。"""
        for module in (evidence_audit_service, rules_pages, rules_text, text_signals):
            tree = ast.parse(inspect.getsource(module))
            imported: list[str] = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.extend(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.append(node.module)
            assert not [name for name in imported if name.startswith(("django", "apps."))], module.__name__


class TestOriginalPhrase:
    """假警报防护：出现「原件」两个字不等于核对过原件，否定句不能读成肯定。"""

    def test_negated_check_not_reported(self) -> None:
        assert (
            _audit([_item(original_status="copy_only", three_properties=_authenticity("未核对原件，仅有复印件"))]) == []
        )

    def test_lost_original_not_reported(self) -> None:
        assert (
            _audit([_item(original_status="copy_only", three_properties=_authenticity("原件已遗失，仅有复印件"))]) == []
        )

    def test_empty_reason_not_reported(self) -> None:
        assert _audit([_item(original_status="copy_only", three_properties=_authenticity(""))]) == []


class TestMoneyNormalization:
    """假警报防护：同一笔钱的不同写法（单位/千分位）不能报"找不到"。"""

    def test_unit_folded_amounts_not_reported(self) -> None:
        for purpose, ocr_text in (
            ("证明借款1000000元已交付且到期未还", "借款人民币100万元整"),
            ("证明借款10.5万元已交付且到期未还", "借款金额 105,000 元"),
        ):
            assert _audit([_item(purpose=purpose, ocr_text=ocr_text)]) == []

    def test_capital_chinese_amount_skips_money_rule(self) -> None:
        """大写汉字金额（伍万元整）没法按阿拉伯数字比：整条跳过，不报"找不到"。"""
        assert _audit([_item(purpose="证明借款50000元已交付且到期未还", ocr_text="人民币伍万元整")]) == []

    def test_amount_substring_is_not_a_hit(self) -> None:
        """反向护栏：50000 不能因为出现在 15000 后面就算命中。"""
        findings = _audit([_item(purpose="证明借款50000元已交付且到期未还", ocr_text="借款金额 15000 元")])
        assert _codes(findings) == ["EVID_MONEY_MISSING"]


class TestDateNormalization:
    def test_short_and_chinese_year_dates_not_reported(self) -> None:
        purpose = "证明借款于2024年3月1日到期未还"
        for ocr_text in (
            "到期日为2024/3/1",
            "到期日为24年3月1日",
            "到期日为二〇二四年3月1日",
            "到期日为二零二四年3月1日",
        ):
            assert _audit([_item(purpose=purpose, ocr_text=ocr_text)]) == []

    def test_short_year_of_another_year_not_matched(self) -> None:
        findings = _audit([_item(purpose="证明借款于2023年3月1日到期未还", ocr_text="到期日为24年3月1日")])
        assert _codes(findings) == ["EVID_DATE_MISSING"]

    def test_chinese_month_and_day_not_reported(self) -> None:
        """假警报防护（真实数据）：目的写 `2024年6月30日`、OCR 写「二〇二四年六月三十日」是同一天。"""
        findings = _audit([_item(purpose="证明借款于2024年6月30日到期未还", ocr_text="借款于二〇二四年六月三十日到期")])
        assert findings == []

    def test_chinese_two_digit_month_and_day_not_reported(self) -> None:
        """假警报防护：汉字月/日按位值折算（十二 = 12、廿五 = 25），不是一个字一位数字。"""
        for purpose, ocr_text in (
            ("证明借款于2024年12月1日到期未还", "到期日为二零二四年十二月一日"),
            ("证明借款于2025年1月2日到期未还", "到期日为二○二五年一月二日"),
            ("证明借款于2024年6月25日到期未还", "到期日为二〇二四年六月廿五日"),
        ):
            assert _audit([_item(purpose=purpose, ocr_text=ocr_text)]) == []

    def test_arabic_date_writing_still_matched(self) -> None:
        """四种写法里的阿拉伯写法照旧命中：目的与 OCR 都写 `2024年6月30日`。"""
        assert _audit([_item(purpose="证明借款于2024年6月30日到期未还", ocr_text="到期日为2024年6月30日")]) == []

    def test_absent_day_not_satisfied_by_neighbour_day(self) -> None:
        """反向护栏：目的写不存在的 2024年6月31日，OCR 只有 6月30日 → 仍要报「日期缺失」。"""
        findings = _audit([_item(purpose="证明借款于2024年6月31日到期未还", ocr_text="到期日为2024年6月30日")])
        assert _codes(findings) == ["EVID_DATE_MISSING"]


class TestListLevelRules:
    def test_duplicate_file_is_yellow_and_says_keep_first(self) -> None:
        findings = _audit(_list_items(2, file_hash="e" * 64))
        assert [finding["severity"] for finding in findings] == ["yellow"]
        assert "保留先出现的那条即可" in findings[0]["detail"]

    def test_total_pages_mismatch_reported(self) -> None:
        findings = _audit(_list_items(3), total_pages=5)
        assert _codes(findings) == ["EVID_TOTAL_PAGES_STALE"]
        assert findings[0]["severity"] == "red"
        assert findings[0]["item_id"] is None
        assert findings[0]["title"] == "清单总页数 5 与明细页数合计 3 不一致（合并/打印会错页）"

    def test_total_pages_match_or_missing_not_reported(self) -> None:
        assert _audit(_list_items(3), total_pages=3) == []
        assert _audit(_list_items(3)) == []  # 字段缺失不算缺陷（数据不全不等于不一致）


class TestStableOrder:
    def test_items_sorted_by_order_then_pk_before_audit(self) -> None:
        """order 撞车时按 pk 兜底：输入顺序反过来也得出同一个结论，不然会偶发报红。"""
        items = [
            _item(id=5, order=1, page_count=1, page_start=2, page_end=2),
            _item(id=3, order=1, page_count=1, page_start=1, page_end=1),
        ]
        assert _audit(items) == []
