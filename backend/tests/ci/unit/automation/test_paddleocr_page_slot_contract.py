"""逐页解析的页位契约：外层下标 = 页序，解不出页时**不编造页位**（b-0047-f7）。

带 ``ocrResults`` 却无 ``layoutParsingResults`` 的响应没有逐页结构，硬给一个页位会让外层
下标与真实页数脱钩（把 A 页的数据落到 B 页上）；此时返回空列表，交给调用方的长度闸门暴露。
"""

from __future__ import annotations

from typing import Any

from apps.automation.services.ocr import paddleocr_response_parser as parser

_TABLE: dict[str, Any] = {"cell_box_list": [[0, 0, 10, 10]], "pred_html": "<table><tr><td>a</td></tr></table>"}


def test_只有_ocrResults_的响应不编造页位() -> None:
    """多页 ocrResults 没有逐页结构 —— 不许给页位（改前恒返回 1 条 (0,0,0)）。"""
    ocr_only: dict[str, Any] = {"ocrResults": [{"prunedResult": {}}, {"prunedResult": {}}]}
    assert parser.parse_page_orientations(ocr_only) == []
    assert parser.parse_table_results_by_page(ocr_only) == []


def test_空页信封不编造页位() -> None:
    """``layoutParsingResults: []`` 是「0 页」，不是「1 页」。"""
    assert parser.parse_page_orientations({"layoutParsingResults": []}) == []
    assert parser.parse_table_results_by_page({"layoutParsingResults": []}) == []


def test_裸_prunedResult_片段仍按一页处理() -> None:
    """JSONL 切片里的裸片段行没有页信封，仍按它所属的那一页处理。"""
    pruned = {"width": 100, "height": 200, "doc_preprocessor_res": {"angle": 90}, "table_res_list": [_TABLE]}

    assert [(o.angle, o.width, o.height) for o in parser.parse_page_orientations(pruned)] == [(90, 100, 200)]
    grouped = parser.parse_table_results_by_page(pruned)
    assert len(grouped) == 1 and len(grouped[0]) == 1
