"""证据清单体检：纯确定性规则，不调 LLM、不发请求、不读写库。

体检只陈述事实，不给结论：
  · 每条 finding 都指到一个具体条目（`item_id` + 「第 n 条」），说的是「这条有什么」，
    不是「这条该不该用」；
  · 每条 finding 都带 `detail`，写清依据（库里记的是什么、按什么算出来、建议怎么改）；
  · 证明力够不够、这份材料能不能当证据用是律师的判断，机器只把看得见的不一致摆出来。

分层：输入对象由调用方传入（清单 + 已按 order 排好的条目），本服务只用 `getattr` 读属性——
不 import Model、不查库、不写库、不 print（留痕走 logger），因此 API、后台任务、MCP 工具
可以复用同一份规则，单测也能用普通对象驱动。
"""

from __future__ import annotations

import logging
import re
from typing import Any

from .rules_pages import page_range_rows, total_pages_row
from .rules_text import text_signal_rows
from .types import AuditRow as _Row
from .types import PageEntry

logger = logging.getLogger(__name__)

# 严重度权重：red 是"不改就会让册子/编号出错"的事实，yellow 是"册子出得来，但律师引用时会踩空"。
# 同一色内先按条目顺序（item.order）再按规则编码排，保证同一份数据每次输出顺序一致。
_SEVERITY_RANK = {"red": 0, "yellow": 1}

# 规则产出的原始行：(item.order, item_id, code, severity, title, detail)。
# 先记行、出口统一转 finding，是因为排序要看 item.order，而 finding 对外只暴露 item_id。
_RankedFindings = list[tuple[int, dict[str, Any]]]


def _order_of(item: Any, *, fallback: int) -> int:
    """条目序号：优先 `item.order`；未落库的临时对象没有 order 时退回传入顺序。"""
    order = getattr(item, "order", None)
    return order if isinstance(order, int) else fallback


def _item_id(item: Any) -> int | None:
    """落库条目的主键；未落库的对象给 None（此时只能按「第 n 条」定位）。"""
    item_id = getattr(item, "id", None)
    return item_id if isinstance(item_id, int) else None


def _as_int(value: Any) -> int:
    """读页数这类计数字段：None/脏值一律按 0，体检不能因为脏数据自己抛异常。"""
    return value if isinstance(value, int) else 0


def _sorted_by_order(items: list[Any]) -> list[Any]:
    """按 (order, pk) 稳定排序。

    调用方给的多是 Queryset 顺序：order 撞车（拖拽、批量导入常见）时，页码累加与「先出现的那条」
    会随数据库返回顺序漂移，同一份数据时而报红时而正常。pk 兜底，判断口径才固定。
    """
    positioned = list(enumerate(items, start=1))
    positioned.sort(key=lambda pair: (_order_of(pair[1], fallback=pair[0]), _item_id(pair[1]) or 0))
    return [item for _, item in positioned]


# 「核对过原件」的正向写法：只有明确声称核对过原件，才可能与原件状态自相矛盾。
# 光出现「原件」两个字不算——「原件已遗失，仅有复印件」里也有「原件」，意思正好相反。
_MENTIONED_ORIGINAL = re.compile(r"核对(?:过|了)?原件|与原件(?:核对)?一致|原件已核对|已验原件")
# 同一句里出现这些词，正向写法就是否定语气（未核对原件／无法核对原件／原件遗失）。
_NEGATION = re.compile(r"未|没|无|无法|未能|遗失|丢失|不祥|不详")
# 「无误」「无异议」是肯定惯用语：判否定前先抹掉，否则「核对原件无误」会被读成否定。
_NEGATION_IDIOMS = re.compile(r"无误|无异议")
_SENTENCE_SPLIT = re.compile(r"[。！？；\n]")


def _claims_original_checked(reason: str) -> bool:
    """三性说明是否在某一（分）句里明确说核对过原件；同句有否定词的不算。"""
    for sentence in _SENTENCE_SPLIT.split(reason):
        if _NEGATION.search(_NEGATION_IDIOMS.sub("", sentence)):
            continue
        if _MENTIONED_ORIGINAL.search(sentence):
            return True
    return False


def _authenticity_reason(item: Any) -> str:
    """三性说明里「真实性」的理由原文；结构不合预期（None / 字符串 / 缺键）一律当空。"""
    properties = getattr(item, "three_properties", None)
    if not isinstance(properties, dict):
        return ""
    authenticity = properties.get("authenticity")
    if not isinstance(authenticity, dict):
        return ""
    return str(authenticity.get("reason") or "")


def _finding(*, code: str, severity: str, item_id: int | None, title: str, detail: str) -> dict[str, Any]:
    """findings 的统一形状：五个键固定，调用方按 code 分组、按 severity 上色。"""
    return {"code": code, "severity": severity, "item_id": item_id, "title": title, "detail": detail}


def _rank(rows: list[_Row]) -> _RankedFindings:
    """原始行转成 (item.order, finding)——规则方法只负责"命中什么"，形状转换集中在这里。"""
    return [
        (order, _finding(code=code, severity=sev, item_id=item_id, title=title, detail=detail))
        for order, item_id, code, sev, title, detail in rows
    ]


class EvidenceAuditService:
    """证据清单体检：把清单里"看得见的不一致"逐条列成 findings。

    体检只陈述事实，不给结论：说「第 3 条与第 1 条是同一份文件」，不说「这份证据不能用」；
    说「证明目的里的 50000 元在识别文本里找不到」，不说「金额写错了」。结论由律师下。
    """

    def audit_list(self, *, evidence_list: Any, items: list[Any]) -> list[dict[str, Any]]:
        """返回 findings；每条 {code, severity(red|yellow), item_id(int|None), title(一句人话), detail(证据/建议)}"""
        ordered = _sorted_by_order(items)
        rows: list[_Row] = []
        # 逐条规则都吃这个顺序（页码累加、重复文件"先出现的那条"）；清单级规则排在最后。
        for position, item in enumerate(ordered, start=1):
            rows.extend(self._item_rows(item=item, order=_order_of(item, fallback=position)))
        rows.extend(self._duplicate_rows(ordered))
        rows.extend(self._page_range_rows(evidence_list=evidence_list, items=ordered))
        rows.extend(self._total_pages_rows(evidence_list=evidence_list, items=ordered))

        ranked = _rank(rows)
        ranked.sort(key=lambda row: (_SEVERITY_RANK.get(row[1]["severity"], 9), row[0], row[1]["code"]))
        return [finding for _, finding in ranked]

    def counts(self, findings: list[dict[str, Any]]) -> dict[str, int]:
        """{"red": n, "yellow": m}"""
        red = sum(1 for finding in findings if finding.get("severity") == "red")
        yellow = sum(1 for finding in findings if finding.get("severity") == "yellow")
        return {"red": red, "yellow": yellow}

    def _item_rows(self, *, item: Any, order: int) -> list[_Row]:
        """一个条目自身的检查：缺文件、页数为 0、原件状态自相矛盾、证明目的占位、文本缺失/对不上。"""
        rows: list[_Row] = []
        item_id = _item_id(item)
        has_file = bool(getattr(item, "file", None))
        page_count = _as_int(getattr(item, "page_count", 0))

        def add(code: str, severity: str, title: str, detail: str) -> None:
            rows.append((order, item_id, code, severity, title, detail))

        if not has_file:
            title = f"第{order}条没有证据文件"
            detail = "item.file 为空：抽不出页数、合并时不占页、也没法核对文本；补传文件或把这条从清单里去掉。"
            add("EVID_NO_FILE", "yellow", title, detail)
        elif page_count <= 0:
            title = f"第{order}条页数为 0，合并/打印时不占页"
            detail = f"有文件但 page_count={page_count}：合并 PDF 时这条不占页，页码会与清单序号错位；建议重读页数。"
            add("EVID_PAGE_COUNT_ZERO", "yellow", title, detail)

        # 原件状态自相矛盾：三性说明说核对过原件，原件状态却是复印件（自相矛盾）或空着（无字段支撑）。
        reason = _authenticity_reason(item)
        original_status = str(getattr(item, "original_status", "") or "").strip()
        if _claims_original_checked(reason) and original_status in ("", "copy_only"):
            note = (
                "original_status 是 copy_only（仅复印件），两处自相矛盾"
                if original_status
                else "original_status 为空，没有字段支撑「核对过原件」"
            )
            title = "三性说明写了核对原件，但原件状态是「仅复印件」"
            detail = f"三性说明「{reason[:30]}」写了核对原件，但 {note}；请改状态或改说明。"
            add("EVID_ORIGINAL_CONFLICT", "yellow", title, detail)

        # 证明目的占位：去掉空白后不足 8 字，多是「详见」「同上」「待补」这类没信息量的写法。
        purpose = str(getattr(item, "purpose", "") or "")
        short_purpose = re.sub(r"\s+", "", purpose)
        if len(short_purpose) < 8:
            title = f"第{order}条证明目的不足 8 字，多为占位"
            detail = f"证明目的去掉空白后只有 {len(short_purpose)} 字：「{purpose.strip() or '（空）'}」；证据册要按证明目的分组论证。"
            add("EVID_PURPOSE_SHORT", "yellow", title, detail)

        # 文本类检查（金额/日期）只在有识别文本时做：没文本时"找不到"是必然的，报出来就是假警报——
        # 那种情况只报 EVID_NO_TEXT，不再追着报"金额缺失/日期缺失"。
        ocr_text = str(getattr(item, "ocr_text", "") or "")
        if has_file and not ocr_text.strip():
            title = f"第{order}条没有识别文本（扫描件/未 OCR），文本级核验做不了"
            detail = "ocr_text 为空：金额、日期这类文字级核对都无从比对（不判断内容有没有问题）；建议先跑 OCR 再体检。"
            add("EVID_NO_TEXT", "yellow", title, detail)
        elif has_file:
            rows.extend(text_signal_rows(purpose=purpose, ocr_text=ocr_text, order=order, item_id=item_id))

        return rows

    def _duplicate_rows(self, items: list[Any]) -> list[_Row]:
        """同一份文件在一份清单里出现两次：只报后出现的那条，detail 指向先出现的那条。"""
        rows: list[_Row] = []
        first_seen: dict[str, int] = {}  # file_hash -> 先出现那条的序号

        for position, item in enumerate(items, start=1):
            file_hash = str(getattr(item, "file_hash", "") or "").strip()
            if not file_hash:
                continue  # 没算过哈希的条目不参与比对：不能把"都是空"判成同一份文件
            order = _order_of(item, fallback=position)
            if file_hash not in first_seen:
                first_seen[file_hash] = order
                continue
            first_order = first_seen[file_hash]
            title = f"第{order}条与第{first_order}条是同一份文件"
            detail = (
                f"两条 file_hash 相同（{file_hash[:12]}…）：同一份材料在本清单出现两次，"
                f"先出现的是第{first_order}条，保留先出现的那条即可。"
            )
            rows.append((order, _item_id(item), "EVID_DUPLICATE_FILE", "yellow", title, detail))

        return rows

    def _page_entries(self, items: list[Any]) -> list[PageEntry]:
        """把页码体检要用的字段抽出来：页码规则只看数，不碰对象。"""
        return [
            PageEntry(
                order=_order_of(item, fallback=position),
                item_id=_item_id(item),
                page_count=_as_int(getattr(item, "page_count", 0)),
                page_start=getattr(item, "page_start", None),
                page_end=getattr(item, "page_end", None),
            )
            for position, item in enumerate(items, start=1)
        ]

    def _page_range_rows(self, *, evidence_list: Any, items: list[Any]) -> list[_Row]:
        """页码是否跟当前顺序对得上（累加规则与文案见 `rules_pages.page_range_rows`）。

        针对的是「拖拽排序后未重算页码」这个真实缺陷：排序改了 order，但 page_start/page_end
        还停在上一轮计算的值（或压根没算过），合并出来的册子会压页。只报不一致，不改数据。
        """
        start_page = getattr(evidence_list, "start_page", None)
        if not isinstance(start_page, int):
            logger.debug("证据清单缺 start_page，跳过页码体检：%r", start_page)
            return []
        return page_range_rows(start_page=start_page, entries=self._page_entries(items))

    def _total_pages_rows(self, *, evidence_list: Any, items: list[Any]) -> list[_Row]:
        """清单总页数 vs 明细合计：清单级问题没有条目序号，排在同色条目 finding 之后。"""
        detail_pages = sum(_as_int(getattr(item, "page_count", 0)) for item in items)
        return total_pages_row(
            total_pages=getattr(evidence_list, "total_pages", None),
            detail_pages=detail_pages,
            order=len(items) + 1,
        )
