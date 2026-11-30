"""页码类体检规则：条目页码区间与当前顺序、清单总页数与明细页数合计。

两条都是 red——页码错了，合并出来的册子会压页、错页，法官按清单翻页就翻不到。这里只陈述
「库里存的数与按 order 算出来的数对不上」，不改数据（重算页码是 EvidencePageRangeCalculator 的事）。

只吃 service 抽好的 `PageEntry` 与清单上的两个整数：不读 Model、不查库，纯函数。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, NamedTuple

if TYPE_CHECKING:  # 只为了类型注解：运行时由 service 调过来，不反向 import 形成环。
    from .evidence_audit_service import _Row

logger = logging.getLogger(__name__)


class PageEntry(NamedTuple):
    """参与页码体检的一条：条目序号、主键、页数、库里存的起止页。"""

    order: int
    item_id: int | None
    page_count: int
    page_start: Any
    page_end: Any


def _span(entry: PageEntry) -> str:
    """页码区间的可读形式；没存过就是「未设置」（同样是"与当前顺序不符"）。"""
    if isinstance(entry.page_start, int) and isinstance(entry.page_end, int):
        return f"p{entry.page_start}-p{entry.page_end}"
    return "未设置"


def page_range_rows(*, start_page: int, entries: list[PageEntry]) -> list[_Row]:
    """按 order 从清单起始页重新累加一遍期望区间，与库里存的区间逐条比对。"""
    rows: list[_Row] = []
    cursor = start_page
    for entry in entries:
        if entry.page_count <= 0:
            continue  # 不占页的条目不参与累加（页数为 0 另有 EVID_PAGE_COUNT_ZERO）
        expected_start, expected_end = cursor, cursor + entry.page_count - 1
        cursor = expected_end + 1
        if (entry.page_start, entry.page_end) == (expected_start, expected_end):
            continue
        span = _span(entry)
        title = f"第{entry.order}条页码与当前顺序不符：应为 p{expected_start}-p{expected_end}，实为 {span}"
        detail = (
            f"按 order 从起始页 p{start_page} 累加，第{entry.order}条应占 p{expected_start}-p{expected_end}，"
            f"实存 {span}；多半是拖拽排序后没重算页码（EvidencePageRangeCalculator.calculate_page_ranges），"
            "册子页码会与序号错开。"
        )
        rows.append((entry.order, entry.item_id, "EVID_PAGE_RANGE_STALE", "red", title, detail))
    return rows


def total_pages_row(*, total_pages: Any, detail_pages: int, order: int) -> list[_Row]:
    """清单上记的总页数与各条 page_count 合计对不上：合并/打印会错页（清单级问题，item_id 为 None）。"""
    if not isinstance(total_pages, int):
        logger.debug("证据清单缺 total_pages，跳过总页数体检：%r", total_pages)
        return []
    if total_pages == detail_pages:
        return []
    title = f"清单总页数 {total_pages} 与明细页数合计 {detail_pages} 不一致（合并/打印会错页）"
    detail = (
        f"evidence_list.total_pages={total_pages}，各条 page_count 合计 {detail_pages}；"
        "多半是加删/重排条目后没重算总页数，册子页数与清单对不上。"
    )
    return [(order, None, "EVID_TOTAL_PAGES_STALE", "red", title, detail)]
