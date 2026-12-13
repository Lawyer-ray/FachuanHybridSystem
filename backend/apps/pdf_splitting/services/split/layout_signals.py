"""版面信号：把解析器的 ``layout.blocks`` 派生成分段直接可用的信号。

## 为什么需要这一层

分段器原先只看得到「整页文本 + 模板候选分」（``PageDescriptor.text`` /
``top_candidates``），版面里的**位置**事实一律被丢掉。真卷宗里最贵的一种错误正是
页内切段：一页上上下压着两份不同材料（「借款合同」正文最后一页压着「收据」），
只按整页切，这两份材料必然被塞进同一段——律师导出的包要么混件，要么漏件。

块列表本身不能直接喂分段器：解析器词汇不统一（MinerU 的 ``text_level``、Textin 的
``heading``），页眉页脚混在正文里，块的顺序也不保证是从上到下。所以这里收敛成一套
**口径固定**的信号：正文（已剔页眉页脚、已按 y 排序）、标题、页内切点、有无表格。

## 三条判据，各自在防什么

1. **页眉页脚按块类型剔，不按关键词**：``header`` / ``footer`` 是解析器已经标注好的
   结构事实；按关键词（「编号」「第 X 页共 Y 页」）去剔必然误伤——合同正文里也这么写。
   归一化词汇见 ``document_parser_protocol.normalize_block_type``（``page_header`` /
   ``page_number`` 等别名一并消化）。**无 bbox 的块仍留在正文里**：它是字，只是没坐标；
   为了一份用不上的位置信息把它从正文删掉，等于让分段器看不见这行字。
2. **页内切点只认「标题 + 在页面下段 + 上方有正文」**，三条缺一不可：
   · 少了「标题」这一条，每个换行都可能被当成新材料开头；
   · 少了「在页面下段」（``y0 >= 300`` 千分比，约 30%），页首标题也会被切——那是这一页
     的**开始**，在上面切一刀等于凭空造出一个只含页眉的段；
   · 少了「上方有正文」，一页里一半以上的标题（尤其悬挂缩进的小标题）都会被当成新段起点。
   ``reason`` 只写一个固定文案：下游要据此在 summary / 界面上聚合并做统计，两个说法
   等于把同类事件拆成两份，排障时按字符串搜不到全量。
3. **无 bbox 的标题不产切点**：切点是要分段器**动手**的坐标，证不出位置就别猜；
   猜错的一刀（把一份材料劈成两半）比不切贵得多。同理，整页没有一个块带 bbox
   （本地 OCR 逐行文本、Office 结构 locator 都没有坐标）时整页返回 ``None``。

## 坐标量纲

``bbox`` 一律按**千分比**读（``y0`` 取值 0–1000）：MinerU 与 VL 兜底页都是这套量纲，
见 ``ocr_handler._VL_LAYOUT_SIDE``。这里刻意不换算成 0–1：下游要回答的是「这一页的
第几个位置」，保留解析器原值才能和 ``layout`` 原始 JSON 直接对照排障。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from apps.document_parsing.protocols.document_parser_protocol import (
    BLOCK_TYPE_FOOTER,
    BLOCK_TYPE_HEADER,
    BLOCK_TYPE_TABLE,
    BLOCK_TYPE_TEXT,
    BLOCK_TYPE_TITLE,
    NON_BODY_BLOCK_TYPES,
    normalize_block_type,
)

#: 页内切点的位置下限：标题块顶边 ``y0``（千分比）不低此值才可能是「页内」标题。
#:
#: 300 对应页面下 70%：合同/收据这类纸面材料的正文起点几乎不会落在更上方，
#: 而页眉、续行、上一段的尾巴都在上 30% 里。
MID_PAGE_MIN_Y0 = 300.0

#: 页内切点的**水平居中**容差（千分比）：标题块中心与页面中线（500）的距离上限。
#:
#: ## 为什么必须有这一条（真实 37 页行政卷宗实测，2026-12-13）
#:
#: 只用「标题块 + 在页面下段 + 上方有正文」时，该卷宗 14 个候选里错了 8 个——
#: Docling 把正文里的「（三）被告一未履行重大执法决定法制审核程序」「（一）基础数据
#: 计算存在明显错误」「性规定。」这类**段内小标题/折行片段**也标成了 title。
#: 而这些块与真材料标题（法定代表人身份证明书 / 授权委托书 / 行政起诉状 / 证据清单）
#: 在版面上有一条干净的分界线：**真标题居中，段内小标题左起**。
#:
#: 实测中心位（千分比，页宽 1000）：
#:   · 真材料标题：454 / 499 / 499 / 500 / 500 / 501
#:   · 段内小标题：560 / 561 / 625 / 632 / 770 / 805 / 816
#: 55‰ 的容差把两边一刀切开（最近的假阳性在 560，最近的真阳性在 454）。
#: 代价已知且可接受：营业执照那张证照上的标题（中心 645）会被漏掉——
#: 按「宁可少切、不误切」的取向，漏一个切点让律师手动切，比给他的每一页都画一条
#: 假线要好得多。
#:
#: 这条判据只用**版面事实**（块中心坐标），不猜语义、不看关键词。
MID_PAGE_CENTER_TOLERANCE = 55.0

#: 页内切点的**标题长度上限**（字符数，已去空白）。
#:
#: ## 为什么居中还不够（同一份卷宗、云端 MinerU 通道实测）
#:
#: 云端路径 7 个候选里有 1 个漏网：「(二)行政机关应当另查证手段,而非径行核定征收」
#: 中心位 536‰，落在 ±55 容差内。而真材料标题里离中线最远的是「授权委托书」454‰
#: （偏离 46）。想挡住 536 就得把容差压到 <36，那会把 454 一起挡掉——**单靠居中
#: 分不开**。
#:
#: 但两者在长度上分得很开：真材料名 4–9 字（营业执照/授权委托书/行政起诉状/证据清单），
#: 而漏网的那条是 20 字的句子。材料标题是**短语**，不是句子——这条判据与引擎无关，
#: 在 Docling 与 MinerU 两套 bbox 下同时成立。
#:
#: 上限取 12：「(一)基础数据计算存在明显错误」(14)、「在重大错误,依法应于撤销」(13)
#: 这类正文小标题也都在这条线上被挡住，而最长的真材料名是 9 字，留 3 字余量。
MID_PAGE_CUT_MAX_TITLE_CHARS = 12

#: 页内切点的固定原因文案（见模块注释：下游按它聚合，改文案 = 断掉统计）。
MID_PAGE_CUT_REASON = "页内标题且上方有正文"

#: 标题文本上限：与 ``split_models.extract_layout_title`` 同一口径（材料命名、边界提示用）。
_TITLE_MAX_CHARS = 48


@dataclass
class LayoutSignals:
    """一页版面派生出的分段信号；字段口径全部由 ``build_layout_signals`` 决定。

    刻意用 dataclass 而不是裸 dict：下游按属性读，拼错字段名当场 ``AttributeError``；
    ``dict.get`` 拼错只会静默拿到 ``None``，而那正好又是「本页没有信号」的合法值，
    这类错误会以「分类莫名其妙变差」的形式表现出来，极难定位。
    """

    #: 本页正文：已剔页眉页脚，按 bbox ``y0`` 升序，块间 ``\n`` 连接
    body_text: str
    #: 页首标题（topmost 标题块，去空白后 ≤48 字）；没有可用标题块时为 ""
    title: str
    #: 页内切点，按 y 升序；每项 ``{"page_no", "y", "text", "reason"}``
    mid_page_cuts: list[dict[str, Any]]
    #: 本页是否含表格（含表格的页往往不能被当成纯正文页整页切走）
    has_table: bool
    #: 表格块数量（``has_table`` 的原始计数，排障时看它才知道「1 张」还是「7 张」）
    table_count: int
    #: 页眉块文本（按 y 排序、``\n`` 连接）；无页眉时为 ""
    header_text: str = ""
    #: 页脚块文本（按 y 排序、``\n`` 连接）；无页脚时为 ""
    footer_text: str = ""
    #: 数据来源标记，由**调用方**按取字后端填写；本模块不猜（无从判断是谁产的 layout）
    source: str = ""


def _layout_blocks(layout: dict | None) -> list[dict[str, Any]]:
    """``layout`` → 块列表；容器结构不对（不是 dict / blocks 不是 list）按「没有块」处理。"""
    if not isinstance(layout, dict):
        return []
    raw = layout.get("blocks")
    if not isinstance(raw, list):
        return []
    # 非 dict 的垃圾块直接丢：读块属性的地方全靠它，留个 str 进来只会炸在半路
    return [block for block in raw if isinstance(block, dict)]


def _block_type(block: Mapping[str, Any]) -> str:
    """块的架构层类型（后端差异由 ``normalize_block_type`` 消化）。"""
    return normalize_block_type(block.get("type"))


def _block_text(block: Mapping[str, Any]) -> str:
    """块文本去空白；与 ``split_models.extract_layout_title`` 同一套规范化。

    两处刻意保持一字不差：同一个块在这里被判成「标题」、在那边被判成「不是标题」，
    界面上就会出现「段名叫做 X、切点却按 Y」，谁看都以为是数据错了。
    """
    return " ".join(str(block.get("text") or "").split()).strip(" #\t\r\n")


def _block_y0(block: Mapping[str, Any]) -> float | None:
    """块顶边 ``y``（千分比）；没有可解析坐标时返回 ``None``（不编坐标）。"""
    bbox = block.get("bbox")
    if not isinstance(bbox, (list, tuple)) or len(bbox) < 4:
        return None
    try:
        return float(bbox[1])
    except (TypeError, ValueError):
        return None


def _is_horizontally_centered(block: Mapping[str, Any]) -> bool:
    """标题块中心是否落在页面中线附近（千分比口径，中线 = 500）。

    没有可解析的横向坐标时返回 ``False``：**证不出居中就不切**——与「无 bbox 的
    标题不产切点」同一条取向，宁可漏切也不在正文小标题上画假线。
    """
    bbox = block.get("bbox")
    if not isinstance(bbox, (list, tuple)) or len(bbox) < 4:
        return False
    try:
        x0 = float(bbox[0])
        x1 = float(bbox[2])
    except (TypeError, ValueError):
        return False
    center = (x0 + x1) / 2
    return abs(center - 500.0) <= MID_PAGE_CENTER_TOLERANCE


def _is_title_block(block: Mapping[str, Any]) -> bool:
    """是否标题类块：归一化类型为 ``title``，或带非 0 的 ``text_level``（MinerU 层级标题）。"""
    if _block_type(block) == BLOCK_TYPE_TITLE:
        return True
    return block.get("text_level") not in (None, "", 0, "0")


def _y_order_key(index: int, y0: float | None) -> tuple[int, float, int]:
    """块排序键：有坐标的按 ``y0`` 升序排在前，无坐标的按原始顺序排在后面。

    无坐标的块**不能丢**（那是字），但也排不进位置序列：没有 y 就没有先后。
    用 ``index`` 兜底保证同一份 layout 每次产出的字符串一字不差。
    """
    return (1, 0.0, index) if y0 is None else (0, y0, index)


def build_layout_signals(layout: dict | None, *, page_no: int) -> LayoutSignals | None:
    """``layout.blocks`` → 本页分段信号；证明不了位置时返回 ``None``。

    Args:
        layout: 解析器落库/落盘的版面（``{"blocks": [...]}``，块含 ``type`` /
            ``text`` / ``bbox`` 千分比）。``None`` 或形状不对都按「没有版面」处理。
        page_no: 页号，原样写进每个页内切点——切点跨段比对时靠它定位回原页。

    Returns:
        ``LayoutSignals``；``layout`` 为空 / 没有块 / **整页没有任何块带 bbox** 时
        返回 ``None``（此时既无从排序也无从定位，交回上层按老路子处理）。
    """
    blocks = _layout_blocks(layout)
    if not blocks:
        return None
    ys = [_block_y0(block) for block in blocks]
    if all(y0 is None for y0 in ys):
        # 没坐标 = 这个后端不产位置（本地 OCR 逐行文本、Office locator）。
        # 返回 None 而不是返回一份「正文能拼、切点全空」的信号：后者会被下游
        # 当成「这页确认没有页内切点」，把「不知道」说成了「没有」。
        return None

    # 「标题上方有没有正文」是**全局**问题：先遇到的块未必在上方，流式扫描判不了，
    # 所以先收齐所有 text 块的 y。
    text_ys = [y0 for block, y0 in zip(blocks, ys) if y0 is not None and _block_type(block) == BLOCK_TYPE_TEXT]

    body_rows: list[tuple[tuple[int, float, int], str]] = []
    header_rows: list[tuple[tuple[int, float, int], str]] = []
    footer_rows: list[tuple[tuple[int, float, int], str]] = []
    title_rows: list[tuple[float, int, int, str]] = []
    cut_rows: list[tuple[float, dict[str, Any]]] = []
    table_count = 0

    for index, (block, y0) in enumerate(zip(blocks, ys)):
        block_type = _block_type(block)
        text = _block_text(block)
        if block_type == BLOCK_TYPE_TABLE:
            table_count += 1
        if block_type in NON_BODY_BLOCK_TYPES:
            # 剔出正文，但留档在专用字段里：跨页判「这页是不是重复页眉」还要用
            target = header_rows if block_type == BLOCK_TYPE_HEADER else footer_rows
            if text:
                target.append((_y_order_key(index, y0), text))
            continue
        if text:
            body_rows.append((_y_order_key(index, y0), text))
        if not text or not _is_title_block(block):
            continue
        # 命名要短（材料名按标题取），位置判定不挑长度：48 字以上的「标题」多半是
        # 正文被标错了，让它抢走段名比留空更糟；但它的位置信息仍然是可信的。
        if len(text) <= _TITLE_MAX_CHARS:
            title_rows.append((0.0 if y0 is None else y0, -len(text), index, text))
        if y0 is None or y0 < MID_PAGE_MIN_Y0:
            continue
        if not _is_horizontally_centered(block):
            # 左起的标题块是段内小标题（（一）（二）（三）、折行片段），不是新材料标题
            continue
        if len(text) > MID_PAGE_CUT_MAX_TITLE_CHARS:
            # 材料标题是短语不是句子：这条挡的是「居中但很长」的正文小标题
            # （云端实测漏网的那条 20 字，居中判据分不开——见上面的常量说明）
            continue
        if not any(text_y < y0 for text_y in text_ys):
            # 上方没有正文 = 这是页首标题，切在它上面等于造出一个空段
            continue
        cut_rows.append(
            (y0, {"page_no": page_no, "y": y0, "text": text, "reason": MID_PAGE_CUT_REASON}),
        )

    title_rows.sort()
    cut_rows.sort(key=lambda item: item[0])

    return LayoutSignals(
        body_text="\n".join(text for _, text in sorted(body_rows)),
        title=title_rows[0][3] if title_rows else "",
        mid_page_cuts=[row for _, row in cut_rows],
        has_table=table_count > 0,
        table_count=table_count,
        header_text="\n".join(text for _, text in sorted(header_rows)),
        footer_text="\n".join(text for _, text in sorted(footer_rows)),
    )


def coerce_layout_signals(value: Any) -> LayoutSignals | None:
    """把 ``pages.json`` 回读出来的 dict 还原成 :class:`LayoutSignals`。

    ## 为什么必须有这一步

    ``pages.json`` 是 ``asdict(page)`` 写的，所以带信号的页**回读时这个字段是 dict**，
    不是 dataclass。不还原的话，下游 ``getattr(signals, "body_text")`` 会一律拿到
    ``None``——表现为「版面信号静默失效」：不报错、不告警，只是摘要又变回带页眉页脚的
    老样子、切点全空。这类静默降级只能靠分段质量变差才看得出来，所以还原要写成
    **单一入口**（``split_models.page_descriptor_from_dict``），三个回读点都走它。

    Args:
        value: ``LayoutSignals`` / 它的 dict 形态 / ``None`` / 任何读不懂的东西。

    Returns:
        ``LayoutSignals`` 实例，或 ``None``（读不懂就当没有信号）。
    """
    if value is None or isinstance(value, LayoutSignals):
        return value
    if not isinstance(value, Mapping):
        # 旧产物里这个键可能是字符串/列表：一个坏字段不该让整本卷宗的分段全军覆没，
        # 按「没有信号」处理比 raise 更接近调用方能承受的结果。
        return None
    cuts = value.get("mid_page_cuts")
    try:
        table_count = int(value.get("table_count") or 0)
    except (TypeError, ValueError):
        table_count = 0
    return LayoutSignals(
        body_text=str(value.get("body_text") or ""),
        title=str(value.get("title") or ""),
        mid_page_cuts=[dict(cut) for cut in cuts if isinstance(cut, Mapping)] if isinstance(cuts, list) else [],
        has_table=bool(value.get("has_table")),
        table_count=table_count,
        header_text=str(value.get("header_text") or ""),
        footer_text=str(value.get("footer_text") or ""),
        source=str(value.get("source") or ""),
    )
