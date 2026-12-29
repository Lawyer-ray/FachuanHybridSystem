"""按页面文书标题切分段：多份独立文书不能合成同一个 PDF。

## 为什么需要这一层

LLM 分段与规则引擎都容易按「材料类别」而不是「文书份数」归并：同一份材料包里
「营业执照 + 法定代表人身份证 + 法定代表人身份证明书」会被合成一段
（``segment_type`` 同属主体资格），「授权委托书 + 法定代表人身份证明书」也会
被合成一段。类别相同不等于同一份文书——每份独立文书必须单独成段、单独导出。

判据只取**页面标题事实**，不猜语义：

1. 一页的文书标题只从页首取：版面标题（``layout_signals.title`` /
   ``layout_title``）或页首前几行里第一条像文书标题的短行；
2. 标题必须像一份文书的名称（短、无句读、以文书名后缀收尾，如
   「许可证 / 身份证 / 营业执照 / 委托书 / 证明书 / 确认书 / 合同 / 协议 /
   附件」），正文句子、条款行、列表项一律不算；
3. 同一段里相邻两页的标题**不同** → 在前一页之后切一刀；
   标题相同或后续页没有标题 → 视为同一份文书的续页，不切。

这条规则只按**页边界**切，页内切分仍由版面信号的页内切点负责；单份多页
文书（例如两页的送达地址确认书，第二页重复标题或没有标题）保持一份。
"""

from __future__ import annotations

import logging
import re
from dataclasses import replace
from typing import Any

from apps.core.services.storage_service import sanitize_upload_filename
from apps.pdf_splitting.services.template_registry import get_template_definition

from .split_models import SegmentDraft

logger = logging.getLogger("apps.pdf_splitting")

#: 文书标题的收尾词。只收「材料名」后缀，不收正文常用词：
#: 必须短且落在这些后缀上，才能把正文句子里的「合同」「证明」挡在外面。
DOC_TITLE_SUFFIXES: tuple[str, ...] = (
    "许可证",
    "身份证",
    "营业执照",
    "执照",
    "执业证",
    "律师证",
    "证明书",
    "证明",
    "委托书",
    "所函",
    "确认书",
    "申请书",
    "通知书",
    "清单",
    "目录",
    "报告",
    "回执",
    "回单",
    "凭证",
    "发票",
    "收据",
    "借条",
    "欠条",
    "流水",
    "合同书",
    "合同",
    "协议书",
    "协议",
    "起诉状",
    "上诉状",
    "答辩状",
    "代理词",
    "笔录",
    "意见书",
    "判决书",
    "裁定书",
    "调解书",
    "决定书",
    "承诺书",
    "告知书",
    "户口簿",
    "户口本",
    "结婚证",
    "出生医学证明",
    "证书",
    "计算表",
    "明细表",
    "保函",
    "监督卡",
    "权证",
    "登记证",
    "资格证",
)

#: 页首页面常见的非文书标题短行：含这些开头的不是文书名（「本合同」「该协议」…）。
_NOT_TITLE_PREFIXES: tuple[str, ...] = (
    "本",
    "该",
    "此",
    "上述",
    "下述",
    "前述",
    "有关",
    "相关",
    "根据",
    "按照",
    "依照",
    "依据",
    "鉴于",
    "兹",
    "今",
    "甲方",
    "乙方",
    "丙方",
    "委托方",
    "受托方",
)

#: 标题前可以安全剥掉的通用前缀（不影响「是不是同一份文书」的判断）。
_DOC_TITLE_COMMON_PREFIXES: tuple[str, ...] = ("中华人民共和国",)

#: 标题尾部的常见版式词：去掉后再判同一份（「营业执照复印件」= 「营业执照」）。
_COPY_SUFFIXES: tuple[str, ...] = ("复印件", "扫描件", "副本", "原件", "正本")

#: 页首扫描行数：标题在页顶，扫描过多反而容易把正文里的短行误当标题。
_PAGE_TITLE_SCAN_LINES = 3

#: 文书标题长度上限（字符，去空白后）。材料名是短语不是句子。
_DOC_TITLE_MAX_CHARS = 30

#: 附件类标题允许 `附件：xxx` / `附件1 xxx` 这种写法。
_ATTACHMENT_PREFIX = "附件"
_ATTACHMENT_TITLE_MAX_CHARS = 24

_HTML_TAG_RE = re.compile(r"<[^>]{1,200}>")
_TRAILING_PAREN_RE = re.compile(r"[（(][^（）()]{0,24}[）)]\s*$")
_CLAUSE_PREFIX_RE = re.compile(
    r"^(?:第[一二三四五六七八九十百\d]+[条章节款项]|[一二三四五六七八九十]+[、.．]|[（(][一二三四五六七八九十\d]+[）)]|\d+[、.．])"
)
_SENTENCE_PUNCT_RE = re.compile(r"[。；;，,!！?？]")
_COLON_RE = re.compile(r"[：:]")


def _compact_title(value: str) -> str:
    return re.sub(r"\s+", "", _HTML_TAG_RE.sub("", value or "")).strip("：:")


def _strip_layout_noise(text: str) -> str:
    """去尾括号/版式尾词（「（复印件）」等），只保留文书名主体。"""
    stripped = text
    previous = None
    while previous != stripped:
        previous = stripped
        stripped = _TRAILING_PAREN_RE.sub("", stripped).strip()
    for suffix in _COPY_SUFFIXES:
        if stripped.endswith(suffix) and len(stripped) > len(suffix):
            stripped = stripped[: -len(suffix)]
            break
    return stripped


def normalize_doc_title(value: str) -> str:
    """文书标题归一：去空白/标点/尾括号/通用前缀/版式尾词，去掉尾部「书」以便对齐。

    只做**精确相等前的归一**，不做模糊包含判断：``身份证`` 与
    ``法定代表人身份证`` 是两份不同文书，不能因为后者包含前者就当成同一份。
    """
    text = _strip_layout_noise(_compact_title(value))
    for prefix in _DOC_TITLE_COMMON_PREFIXES:
        if text.startswith(prefix) and len(text) > len(prefix):
            text = text[len(prefix) :]
    if len(text) > 3 and text.endswith("书"):
        text = text[:-1]
    return text.casefold()


def looks_like_doc_title(value: str) -> bool:
    """判断一行文字是否像一份独立文书的标题（不猜语义，只看形态）。"""
    compact = _compact_title(value)
    if len(compact) < 2 or len(compact) > _DOC_TITLE_MAX_CHARS:
        return False
    if _CLAUSE_PREFIX_RE.match(compact):
        return False
    if _SENTENCE_PUNCT_RE.search(compact):
        return False
    if compact.startswith(_NOT_TITLE_PREFIXES):
        return False
    if compact.startswith(_ATTACHMENT_PREFIX):
        return len(compact) <= _ATTACHMENT_TITLE_MAX_CHARS
    if _COLON_RE.search(compact):
        return False
    # 末尾标点/尾括号/复印件等版式词不影响判断；先做剥离再去匹配后缀
    core = _strip_layout_noise(compact)
    if not core:
        return False
    return any(core.endswith(suffix) for suffix in DOC_TITLE_SUFFIXES)


def _page_lines(page: Any) -> list[str]:
    signals = getattr(page, "layout_signals", None)
    body = getattr(signals, "body_text", None) if signals is not None else None
    source_text = body if isinstance(body, str) and body.strip() else getattr(page, "text", "")
    lines: list[str] = []
    for raw in str(source_text or "").splitlines():
        line = _HTML_TAG_RE.sub("", raw).strip()
        if line:
            lines.append(line)
        if len(lines) >= _PAGE_TITLE_SCAN_LINES:
            break
    return lines


def extract_page_doc_title(page: Any) -> str:
    """取一页的文书标题（页首第一条像标题的短行）；认不出返回空串。"""
    candidates: list[str] = []
    signals = getattr(page, "layout_signals", None)
    signal_title = getattr(signals, "title", None) if signals is not None else None
    if isinstance(signal_title, str) and signal_title.strip():
        candidates.append(signal_title.strip())
    layout_title = getattr(page, "layout_title", "") or ""
    if layout_title.strip():
        candidates.append(layout_title.strip())
    candidates.extend(_page_lines(page))
    for candidate in candidates:
        if looks_like_doc_title(candidate):
            return _compact_title(candidate)
    return ""


def _resolve_segment_type(title: str, template_key: str, fallback: str) -> str:
    """按标题在模板强关键词里找贴切类型；找不到保留原段类型（不硬塞错类型）。"""
    template = get_template_definition(template_key)
    normalized_title = normalize_doc_title(title)
    if not normalized_title:
        return fallback
    best_len = 0
    best_type = fallback
    for rule in template.rules:
        for keyword in rule.strong_keywords:
            normalized_keyword = normalize_doc_title(keyword)
            if not normalized_keyword:
                continue
            if normalized_keyword in normalized_title and len(normalized_keyword) > best_len:
                best_len = len(normalized_keyword)
                best_type = rule.segment_type
    return best_type


def _split_filename(title: str, fallback: str) -> str:
    safe = sanitize_upload_filename(title)
    if safe and safe != "file":
        return f"{safe}.pdf"
    return fallback


def _split_source_method(source_method: str) -> str:
    base = str(source_method or "").strip()
    if not base:
        return "title_split"
    if base.startswith("llm"):
        return f"{base}_title_split"
    return "title_split"


def _slice_cuts(cuts: list[dict[str, Any]], start: int, end: int) -> list[dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    for cut in cuts or []:
        page_no = cut.get("page_no") if isinstance(cut, dict) else None
        if page_no is None:
            kept.append(cut)
            continue
        try:
            if start <= int(page_no) <= end:
                kept.append(cut)
        except (TypeError, ValueError):
            continue
    return kept


def _make_part(
    draft: SegmentDraft,
    *,
    start: int,
    end: int,
    title: str,
    template_key: str,
) -> SegmentDraft:
    filename = _split_filename(title, draft.filename) if title else draft.filename
    segment_type = _resolve_segment_type(title, template_key, draft.segment_type) if title else draft.segment_type
    return replace(
        draft,
        page_start=start,
        page_end=end,
        segment_type=segment_type,
        filename=filename,
        source_method=_split_source_method(draft.source_method),
        cut_candidates=_slice_cuts(list(draft.cut_candidates), start, end),
    )


def split_segment_by_title_boundaries(
    draft: SegmentDraft,
    pages_by_no: dict[int, Any],
    *,
    template_key: str,
) -> list[SegmentDraft]:
    """把一段按内部页面标题的变化切成多个段；单份多页文书原样返回。"""
    start = int(draft.page_start)
    end = int(draft.page_end)
    if end <= start:
        return [draft]

    titles: dict[int, str] = {}
    for page_no in range(start, end + 1):
        page = pages_by_no.get(page_no)
        if page is not None:
            titles[page_no] = extract_page_doc_title(page)

    current_key = ""
    part_start = start
    part_title = ""
    parts: list[tuple[int, int, str]] = []

    for page_no in range(start, end + 1):
        title = titles.get(page_no, "")
        key = normalize_doc_title(title) if title else ""
        if not key:
            continue
        if not current_key:
            current_key = key
            part_title = title
            continue
        if key == current_key:
            continue
        parts.append((part_start, page_no - 1, part_title))
        part_start = page_no
        current_key = key
        part_title = title

    if not parts:
        return [draft]

    parts.append((part_start, end, part_title))
    return [
        _make_part(draft, start=part_start, end=part_end, title=title, template_key=template_key)
        for part_start, part_end, title in parts
        if part_start <= part_end
    ]


def split_segments_by_document_titles(
    drafts: list[SegmentDraft],
    pages: list[Any],
    *,
    template_key: str,
) -> list[SegmentDraft]:
    """对整份分段结果做标题边界切分；没切时原样返回（不重排 order）。"""
    pages_by_no: dict[int, Any] = {}
    for page in pages:
        try:
            pages_by_no[int(page.page_no)] = page
        except (TypeError, ValueError):
            continue
    result: list[SegmentDraft] = []
    split_count = 0
    for draft in drafts:
        parts = split_segment_by_title_boundaries(draft, pages_by_no, template_key=template_key)
        if len(parts) > 1:
            split_count += 1
        result.extend(parts)
    if split_count == 0:
        return list(drafts)

    start_order = 1 if all(int(getattr(item, "order", 0)) >= 1 for item in drafts) else 0
    renumbered = [replace(item, order=index + start_order) for index, item in enumerate(result)]
    logger.info(
        "pdf_split_segments_title_split",
        extra={"before": len(drafts), "after": len(renumbered), "split": split_count},
    )
    return renumbered


def _segment_title_key(segment: Any, pages_by_no: dict[int, Any]) -> str:
    """一段的文书标题键：只看该段**起始页**的页首标题。

    只看起始页而不是扫描全段：续页上的表格标题（如「还款明细表」）不是新材料
    标题，拿它当段身份会把同一份合同的续页误判成「两份不同文书」。
    """
    try:
        page_no = int(getattr(segment, "page_start", 0))
    except (TypeError, ValueError):
        return ""
    page = pages_by_no.get(page_no)
    if page is None:
        return ""
    title = extract_page_doc_title(page)
    return normalize_doc_title(title) if title else ""


def _pages_by_no(pages: list[Any] | None) -> dict[int, Any]:
    result: dict[int, Any] = {}
    for page in pages or []:
        try:
            result[int(page.page_no)] = page
        except (TypeError, ValueError):
            continue
    return result


def same_document_title(left: Any, right: Any, *, pages: list[Any] | None = None) -> bool:
    """两段是否是同一份文书（用于相邻同类型段的合并判定）。

    只有两侧都能解析出**相同**的文书标题才允许合并：同一份身份证正反面
    标题一致 → 合并；营业执照与身份证标题不同 → 必须分开。解析不出标题时
    返回 False（宁可分开，不误并）。
    """
    pages_by_no = _pages_by_no(pages)
    left_key = _segment_title_key(left, pages_by_no)
    right_key = _segment_title_key(right, pages_by_no)
    return bool(left_key and right_key and left_key == right_key)


def titles_conflict(left: Any, right: Any, *, pages: list[Any]) -> bool:
    """两段是否解析出了**不同**的文书标题（不同则禁止合并）。"""
    pages_by_no = _pages_by_no(pages)
    left_key = _segment_title_key(left, pages_by_no)
    right_key = _segment_title_key(right, pages_by_no)
    return bool(left_key and right_key and left_key != right_key)


__all__ = [
    "DOC_TITLE_SUFFIXES",
    "extract_page_doc_title",
    "looks_like_doc_title",
    "normalize_doc_title",
    "same_document_title",
    "split_segment_by_title_boundaries",
    "split_segments_by_document_titles",
    "titles_conflict",
]
