"""页面质量画像的**聚合**：逐页 `assess_page_quality` → summary 里那一块字典。

判据本身不在这里（在 `page_quality.py`）：本模块只做编排——把每页调一遍、
按 kind 分桶、把 ``reason`` 原样搬进 ``details``。这样判据怎么改都只影响一张表，
接入层不跟着动。

## 为什么不阻塞流程

页面质量只写进 summary，**不拦任务、不改分段、不打回重跑**：

- 判据是启发式（字数 + 有没有成句中文 + 有没有 image 块）。被判成 graphic 的页
  大多数确实是图纸/印章/照片，但证件页、短通知页也会落进 sparse。拿它拦流程，
  律师会遇到「明明 164 页都读出来了，任务却说失败」。
- 律师要的是「这一页别只看我给的 Markdown，去翻原图」。这是个**提示**，不是结论，
  更不是校验门禁。提示必须在结果里看得见，而不是把结果扣住。
- 误报的代价不对称：漏报 → 律师照常读、没被提醒；误拦 → 整份卷宗用不成了。
  所以只提示、不阻断。

## 两阶段链路怎么带过去

`summary["page_quality"]` 在**取字阶段**算出来，`quality_flags` 却要在**分段阶段**
写到段上——两个阶段是两个 Django-Q 任务，中间只靠 job 目录里的文件传递。
所以聚合结果必须落盘（`PdfSplitStorage.page_quality_json_path`），分段阶段读回来用。
只写 DB summary 的话，分段阶段拿不到，`quality_flags` 会永远是空的。

## 为什么记来源与无坐标

开了「补版面」跑完，某些页仍可能一个框都点不出来。这时要回答的只有一句话：这页
**到底有没有走过能产出版面的取字路径**。把逐页 `source_method` 与「这页有没有块」
一起写进 summary，答案就是可判定的（`sources_by_page` / `no_bbox_pages` /
`no_bbox_reason`），不必让人翻 `pages.json` 反推：

- `local_ocr`：本地 OCR 兜底，本来就不产版面坐标（要框得换云端 / 补版面）；
- `text_layer`：文本层直取（fast_text 档下电子页的正常形态），要框得开版面；
- `no_layout`：云端方法（或认不出的来源）没给出版面结果；
- `empty_layout`：版面对象在，但里面一个块都没有（解析没出块）。

与前文同一条底线：这些只是**提示**，不拦任务、不改分段。没有框不等于内容不可用，
它只是让「该去哪几页翻原图 / 重跑」变得可指认。
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from .doc_type import missing_expected_fields
from .page_quality import PageQuality, assess_page_quality

#: 逐页判定的 kind → summary 里的分桶键。两者同名，但**显式列出来**：
#: 判据层将来加 kind 时，这里没跟上的话会直接在下面 KeyError，而不是静默丢页。
#:
#: ``ocr_failed`` 单独一桶、**不并进 blank**：前者是「我们没读出来」（要人去补），
#: 后者是「原件本来就没字」（不用管）。并成一桶就等于把律师最需要知道的那件事
#: 静默成了最不需要管的那件事（2026-11-25 一份真实卷宗的整页丢字事故）。
_KIND_BUCKETS = ("graphic", "sparse", "blank", "ocr_failed")

#: 本地 OCR 兜底的来源标记：这条路径只产出文字，**本来就不产版面坐标**。
_LOCAL_OCR_SOURCES = frozenset({"ocr", "ocr_failed"})

#: 文本层直取的来源标记：电子页在 fast_text 档下就是这个形态，要框得开版面。
#: 生产上目前只会出现 ``text``；另两个是取字链路允许的词形，认出来也不会说成 OCR。
_TEXT_LAYER_SOURCES = frozenset({"text", "text_layer"})
_TEXT_LAYER_PREFIX = "pdf_text"

#: ``no_bbox_reason`` 的全部成因码。值域固定，前端据此说人话；加码要同步前端文案。
NO_BBOX_REASONS = ("local_ocr", "text_layer", "no_layout", "empty_layout")


def build_page_quality_summary(pages: list[Any]) -> dict[str, Any]:
    """逐页判定 → summary 区块。

    Args:
        pages: ``PageDescriptor`` 列表（也可传 ``{page_no, text, layout}`` 形式的有
            ``layout`` 属性的对象）。

    Returns:
        ``{"graphic_pages": [...], "sparse_pages": [...], "blank_pages": [...],
        "no_bbox_pages": [147], "sources_by_page": {"147": "ocr"},
        "no_bbox_reason": {"147": "local_ocr"},
        "details": {"147": "疑似图形页（图纸/印章/照片），请核对原图"},
        "doc_hints": {"23": "id_card"}}``

        ``details`` 只收 ``needs_visual_review`` 为真的页——那是「这一页 Markdown
        不足以自证内容，请翻原图」的页。正常文本页不写进 details，否则 164 页
        全被列一遍，等于没提示。

        ``doc_hints`` 比 ``details`` 宽一档：凡是认得出材料类型的页都列（含 sparse），
        给前端一个**可选**的「这页是身份证」标签。判据层已经保证只有 sparse / graphic
        会带 ``doc_hint``，所以这里不必再按 kind 过滤。

        ``sources_by_page`` / ``no_bbox_pages`` / ``no_bbox_reason`` 回答的是另一个问题：
        「开了补版面，为什么这一页还是点不出框」。三者**恒存在**（空就是 ``{}`` / ``[]``），
        前端不必区分「老任务没这个键」与「这次没有这样的页」：

        - ``sources_by_page``：逐页 ``source_method`` 原样透出，只收非空值；
        - ``no_bbox_pages``：版面里一个块都没有的页（``layout`` 为 ``None`` / 空，或
          ``{"blocks": []}``）；
        - ``no_bbox_reason``：这些页各自属于哪一类成因（值域见 :data:`NO_BBOX_REASONS`）。

        成因按**事实**判：有没有块由版面对象定，是哪一类由来源标记定。两条判据分开算，
        所以 ``empty_layout`` 的页同样在 ``no_bbox_pages`` 里——它一样没框，只是原因不同。
    """
    buckets: dict[str, list[int]] = {kind: [] for kind in _KIND_BUCKETS}
    sources_by_page: dict[str, str] = {}
    no_bbox_pages: list[int] = []
    no_bbox_reason: dict[str, str] = {}
    details: dict[str, str] = {}
    doc_hints: dict[str, str] = {}
    doc_missing: dict[str, dict[str, Any]] = {}

    for page in pages:
        page_no = int(getattr(page, "page_no", 0))
        if page_no <= 0:
            continue
        text = str(getattr(page, "text", "") or "")
        layout = getattr(page, "layout", None)
        source_method = str(getattr(page, "source_method", "") or "")
        quality = assess_page_quality(
            page_no=page_no,
            text=text,
            layout=layout,
            ocr_failed=bool(getattr(page, "ocr_failed", False)),
        )
        if quality.kind in buckets:
            buckets[quality.kind].append(page_no)
        if source_method:
            # 原样透出（不 strip、不转小写）：律师侧的排障要拿它和 pages.json 逐页对账，
            # 这里顺手规整一下就会让两边对不上；分类时再自己归一化。
            sources_by_page[str(page_no)] = source_method
        if not _layout_has_blocks(layout):
            no_bbox_pages.append(page_no)
            no_bbox_reason[str(page_no)] = _no_bbox_reason_code(layout=layout, source_method=source_method)
        if quality.needs_visual_review:
            # 文案直接用判据层给的 reason，接入层不再造一套说法
            details[str(page_no)] = quality.reason
        if quality.doc_hint:
            doc_hints[str(page_no)] = quality.doc_hint
            # 结构化透出「该有但没有」的字段名，供前端列「待补录清单」。
            #
            # 为什么不复用 details 里那句自然语言：前端要按字段名呈现成列
            # （「缺：姓名 / 身份证号 / 住址」），从中文句子里正则切字段名
            # 是脆的 —— 后端改一个字前端就瞎。所以这里给结构化数据。
            #
            # missing 为空数组也照样出现：类型认出来了但字段都在时，律师
            # 仍值得知道「这页是身份证」（p42 那种满是乱码的情况尤其如此）。
            doc_missing[str(page_no)] = {
                "doc": quality.doc_hint,
                "missing": missing_expected_fields(quality.doc_hint, text),
            }

    return {
        "graphic_pages": sorted(buckets["graphic"]),
        "sparse_pages": sorted(buckets["sparse"]),
        "blank_pages": sorted(buckets["blank"]),
        # 取字彻底失败 / 部分失败的页。前端拿它出显式告警（不是「空白页」）。
        "ocr_failed_pages": sorted(buckets["ocr_failed"]),
        # 「这一页为什么点不出框」：来源 + 无坐标页 + 成因。与质量分桶是两个维度
        # （一页可以是 sparse 且无坐标），同样只作提示，不拦流程。
        "sources_by_page": sources_by_page,
        "no_bbox_pages": sorted(no_bbox_pages),
        "no_bbox_reason": no_bbox_reason,
        "details": details,
        "doc_hints": doc_hints,
        "doc_missing": doc_missing,
    }


def qualities_by_page(pages: list[Any]) -> dict[int, PageQuality]:
    """``{页号: PageQuality}``：分段阶段给每段贴 flag 时按页号查。

    与 :func:`build_page_quality_summary` 复用同一个判据入口，但保留完整对象
    （分段阶段要 kind 和 reason，不只是页号分桶）。
    """
    result: dict[int, PageQuality] = {}
    for page in pages:
        page_no = int(getattr(page, "page_no", 0))
        if page_no <= 0:
            continue
        result[page_no] = assess_page_quality(
            page_no=page_no,
            text=str(getattr(page, "text", "") or ""),
            layout=getattr(page, "layout", None),
            ocr_failed=bool(getattr(page, "ocr_failed", False)),
        )
    return result


def serialize_quality(
    *,
    summary: dict[str, Any],
    qualities: dict[int, PageQuality],
) -> dict[str, Any]:
    """落盘载荷：summary 区块 + 逐页画像（分段阶段据此贴 flag）。

    两者一起存而不是分成两个文件：``details`` 的文案就是逐页 ``reason``，
    分开存迟早会对不上（segments_md.json 的正文与 positioned 同源同文件，
    也是同一个理由）。
    """
    return {
        **summary,
        "pages": {str(page_no): asdict(quality) for page_no, quality in sorted(qualities.items())},
    }


def _layout_has_blocks(layout: Any) -> bool:
    """版面对象里真的有没有块：``None`` / ``{}`` / ``{"blocks": []}`` 一律算没有。

    只看「有没有块」，不猜布局好不好——判据就这一条，多一条就会把「块在但缺 bbox」
    这类别的问题混进来。
    """
    if not isinstance(layout, dict):
        return False
    blocks = layout.get("blocks")
    return isinstance(blocks, list) and bool(blocks)


def _no_bbox_reason_code(*, layout: Any, source_method: str) -> str:
    """这一页为什么没有框：先看有没有版面对象，再按**来源标记**定性。

    空 dict 与 ``None`` 同等对待：两者都等于「没有版面对象」，只能由来源解释；
    只有「对象在却一个块都没有」才是拿到了空版面（``empty_layout``）。
    来源认不出时一律 ``no_layout``，不硬猜本地还是云端——猜错会把律师指去
    「重跑云端」，而问题其实在别处。
    """
    if layout:
        return "empty_layout"
    name = str(source_method or "").strip().lower()
    if name in _LOCAL_OCR_SOURCES:
        return "local_ocr"
    if name in _TEXT_LAYER_SOURCES or name.startswith(_TEXT_LAYER_PREFIX):
        return "text_layer"
    return "no_layout"


def attach_page_quality_flags(
    segments_md: list[dict[str, Any]],
    qualities: dict[int, PageQuality],
) -> list[dict[str, Any]]:
    """把逐页质量画像兑现成**段级** ``quality_flags``（合并，不覆盖）。

    为什么必须做：判据层早就认出了「这页是身份证，但姓名 / 身份证号 / 住址均未读出」
    与「疑似图形页，请核对原图」，但这些话只落在 summary 的 ``page_quality`` 里。
    只读 ``content_md`` 的下游（起草 AI、MCP、归案后的案件侧）看不到 summary——
    于是「系统知道哪里缺」与「消费方知道这里缺」之间断了一层。段级 flag 是它们
    唯一会读到的提示通道。

    与 ``consistency_summary.attach_quality_flags_to_markdown`` 的分工：那个贴
    「疑似错字」，本函数贴「图形页 / 证件缺字段」。**必须在那个之后调用并合并**，
    直接赋值会把错字提示整批顶掉。

    文案一律用判据层给的 ``reason``（接入层不另造说法），前面加页号——
    一段跨十几页时，律师要知道是哪一页需要翻原图。
    """
    for entry in segments_md:
        start = int(entry.get("page_start") or 0)
        end = int(entry.get("page_end") or 0)
        flags = [str(item) for item in (entry.get("quality_flags") or []) if isinstance(item, str) and item]
        seen = set(flags)
        for page_no in range(start, end + 1):
            quality = qualities.get(page_no)
            if quality is None or not (quality.needs_visual_review or quality.doc_hint):
                continue
            flag = f"第{page_no}页：{quality.reason}"
            if flag in seen:
                continue
            seen.add(flag)
            flags.append(flag)
        entry["quality_flags"] = flags
    return segments_md
