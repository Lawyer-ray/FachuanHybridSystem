"""版面信号（``split/layout_signals.py``）的纯函数单测。

## 这个文件在守什么

``build_layout_signals`` 的产物是分段器判断「这一页要不要从中间劈开」的唯一依据，
它的三条失败路径**都不报错**，只会让律师看到错的分段：

1. **页眉页脚没剔干净**：每页那句「第 3 页 共 12 页」进了正文，页文本几乎页页雷同，
   按文本相似度做的分段会把这些页判成同一类，段名一类一个样；
2. **页内切点多切一刀**：在页首标题上切一刀，凭空多出一个只含标题的段；
3. **位置是编出来的**：无 bbox 的标题也产切点，等于让分段器按一个猜的坐标动手。

数据一律虚构（千分比坐标，与 MinerU / VL 兜底页同量纲），不连任何解析后端。
"""

from __future__ import annotations

from typing import Any

from apps.pdf_splitting.services.split.layout_signals import MID_PAGE_CUT_REASON, LayoutSignals, build_layout_signals
from apps.pdf_splitting.services.split.split_models import PageDescriptor, SegmentDraft


def _block(block_type: str, text: str, *, y0: float | None = None, **extra: Any) -> dict[str, Any]:
    """造一个解析器风格的块；``y0=None`` 表示这一块没有 bbox。"""
    block: dict[str, Any] = {"type": block_type, "text": text}
    if y0 is not None:
        block["bbox"] = [80, y0, 920, y0 + 40]
    block.update(extra)
    return block


class TestBodyText:
    """判据 1：页眉页脚按块类型剔除，正文按 bbox y0 升序。"""

    def test_header_footer_excluded_and_body_sorted_by_y(self) -> None:
        layout = {
            "blocks": [
                _block("footer", "第 3 页 共 12 页", y0=975),
                _block("text", "第二段正文", y0=420),
                _block("header", "借款合同 · 编号 A-91", y0=10),
                _block("text", "第一段正文", y0=120),
            ]
        }
        signals = build_layout_signals(layout, page_no=3)

        assert signals is not None
        # 页眉页脚不进正文，但留档在专用字段里（跨页判重复页眉时要用）
        assert signals.body_text == "第一段正文\n第二段正文"
        assert signals.header_text == "借款合同 · 编号 A-91"
        assert signals.footer_text == "第 3 页 共 12 页"

    def test_backend_aliases_still_count_as_non_body(self) -> None:
        """页眉页脚靠**归一化后的词汇**识别：Textin 的 page_header / page_number 同样剔除。"""
        layout = {
            "blocks": [
                _block("page_header", "页眉来回", y0=10),
                _block("NarrativeText", "正文一段", y0=200),
                _block("page_number", "- 5 -", y0=980),
            ]
        }
        signals = build_layout_signals(layout, page_no=5)

        assert signals is not None
        assert signals.body_text == "正文一段"
        assert signals.header_text == "页眉来回"
        assert signals.footer_text == "- 5 -"

    def test_block_without_bbox_is_kept_in_body(self) -> None:
        """无 bbox 的块宁多留不丢字：排在有坐标的块之后，但不能消失。"""
        layout = {
            "blocks": [
                _block("text", "有坐标的正文", y0=300),
                _block("text", "没坐标的正文"),
            ]
        }
        signals = build_layout_signals(layout, page_no=1)

        assert signals is not None
        assert signals.body_text == "有坐标的正文\n没坐标的正文"


class TestMidPageCuts:
    """判据 2：页内切点 = 标题类 + y0 >= 300 + 上方有正文，三条缺一不可。"""

    def test_page_top_title_has_no_cut(self) -> None:
        """页首标题上方没有正文 —— 切在它上面等于造一个空段。"""
        layout = {
            "blocks": [
                _block("header", "页眉", y0=10),
                _block("title", "借款合同", y0=60),
                _block("text", "合同正文第一段", y0=140),
            ]
        }
        signals = build_layout_signals(layout, page_no=2)

        assert signals is not None
        assert signals.title == "借款合同"
        assert signals.mid_page_cuts == []

    def test_title_with_text_above_but_in_upper_band_has_no_cut(self) -> None:
        """上方有正文但标题还在页面上段（y0 < 300）：那是续行/小标题，不是新材料开头。"""
        layout = {
            "blocks": [
                _block("text", "上一段的尾巴", y0=180),
                _block("title", "一、争议解决", y0=250),
                _block("text", "争议解决条款正文", y0=320),
            ]
        }
        signals = build_layout_signals(layout, page_no=2)

        assert signals is not None
        assert signals.mid_page_cuts == []

    def test_mid_page_title_produces_cut_with_page_no(self) -> None:
        """y=729 的标题上方有正文 —— 这是页内切点，必须带上页号供分段器定位。"""
        layout = {
            "blocks": [
                _block("header", "页眉", y0=10),
                _block("text", "借款合同正文末段", y0=120),
                _block("title", "收据", y0=729),
                _block("text", "今收到人民币伍万元整", y0=770),
            ]
        }
        signals = build_layout_signals(layout, page_no=7)

        assert signals is not None
        assert signals.mid_page_cuts == [
            {"page_no": 7, "y": 729.0, "text": "收据", "reason": MID_PAGE_CUT_REASON},
        ]

    def test_cuts_sorted_by_y(self) -> None:
        """一页里多个页内标题时按 y 升序 —— 切点是要照着从上往下切的。"""
        layout = {
            "blocks": [
                _block("text", "正文", y0=120),
                _block("title", "附件二", y0=800),
                _block("text", "附件二内容", y0=840),
                _block("title", "附件一", y0=600),
            ]
        }
        signals = build_layout_signals(layout, page_no=9)

        assert signals is not None
        assert [cut["text"] for cut in signals.mid_page_cuts] == ["附件一", "附件二"]

    def test_title_without_bbox_has_no_cut(self) -> None:
        """无 bbox 的标题不产切点：证不出位置就别猜（其他块有坐标，信号照常出）。"""
        layout = {
            "blocks": [
                _block("text", "正文", y0=500),
                _block("title", "收据"),
            ]
        }
        signals = build_layout_signals(layout, page_no=4)

        assert signals is not None
        assert signals.mid_page_cuts == []

    def test_text_above_must_have_bbox_to_count(self) -> None:
        """上方只有无坐标的 text 块不算「上方有正文」：没有 y 就证不出它在上面。"""
        layout = {
            "blocks": [
                _block("text", "没坐标的正文"),
                _block("title", "收据", y0=729),
            ]
        }
        signals = build_layout_signals(layout, page_no=4)

        assert signals is not None
        assert signals.mid_page_cuts == []


class TestTitleAndTableCount:
    """判据 4：title 取 topmost 标题块（≤48 字），table_count 数 table 块。"""

    def test_topmost_title_wins(self) -> None:
        layout = {
            "blocks": [
                _block("text", "正文", y0=120),
                _block("title", "下面的标题", y0=600),
                _block("heading", "页首标题", y0=60),
            ]
        }
        signals = build_layout_signals(layout, page_no=1)

        assert signals is not None
        assert signals.title == "页首标题"

    def test_oversize_title_ignored(self) -> None:
        """超过 48 字的「标题」多半是正文被标错，不拿它当段名。"""
        layout = {"blocks": [_block("title", "长" * 49, y0=60)]}
        signals = build_layout_signals(layout, page_no=1)

        assert signals is not None
        assert signals.title == ""
        assert signals.body_text == "长" * 49

    def test_table_count_and_has_table(self) -> None:
        layout = {
            "blocks": [
                _block("text", "正文", y0=120),
                _block("table", "| a | b |", y0=300),
                _block("table", "| c | d |", y0=500),
            ]
        }
        signals = build_layout_signals(layout, page_no=1)

        assert signals is not None
        assert signals.table_count == 2
        assert signals.has_table is True

    def test_page_without_table(self) -> None:
        signals = build_layout_signals({"blocks": [_block("text", "正文", y0=120)]}, page_no=1)

        assert signals is not None
        assert signals.table_count == 0
        assert signals.has_table is False


class TestNoPositionNoSignals:
    """判据 3：layout 为空 / 无块 / 全无 bbox 都返回 None（不知道 ≠ 没有）。"""

    def test_layout_none_returns_none(self) -> None:
        assert build_layout_signals(None, page_no=1) is None

    def test_malformed_layout_returns_none(self) -> None:
        assert build_layout_signals({}, page_no=1) is None
        assert build_layout_signals({"blocks": "not-a-list"}, page_no=1) is None
        assert build_layout_signals({"blocks": []}, page_no=1) is None

    def test_layout_without_any_bbox_returns_none(self) -> None:
        layout = {"blocks": [_block("text", "本地 OCR 逐行文本"), _block("title", "收据")]}
        assert build_layout_signals(layout, page_no=1) is None


class TestModelDefaults:
    """新字段必须带默认值：``pages.json`` 回读与已有构造点都靠它保持兼容。"""

    def test_page_descriptor_layout_signals_defaults_to_none(self) -> None:
        page = PageDescriptor(
            page_no=1,
            text="t",
            normalized_text="t",
            head_text="t",
            source_method="text_layer",
            ocr_failed=False,
            top_candidates=[],
        )
        assert page.layout_signals is None
        # 老的 ``PageDescriptor(**item)`` 回读路径：缺这个键也必须能构造
        assert "layout_signals" in PageDescriptor.__dataclass_fields__

    def test_segment_draft_cut_candidates_default_is_per_instance(self) -> None:
        def _draft(order: int) -> SegmentDraft:
            return SegmentDraft(
                order=order,
                page_start=order,
                page_end=order,
                segment_type="other",
                filename=f"{order}.pdf",
                confidence=0.9,
                source_method="text_layer",
                review_flag="",
            )

        first, second = _draft(1), _draft(2)
        assert first.cut_candidates == []
        # default_factory 而不是共享可变默认：两个草稿的列表不能是同一个对象
        assert first.cut_candidates is not second.cut_candidates

    def test_layout_signals_source_defaults_to_empty(self) -> None:
        signals = LayoutSignals(body_text="", title="", mid_page_cuts=[], has_table=False, table_count=0)
        assert signals.header_text == ""
        assert signals.footer_text == ""
        assert signals.source == ""


class TestHorizontalCentering:
    """判据 2 的第四条：页内标题必须**居中**，左起的标题块是段内小标题。

    真实 37 页行政卷宗实测（2026-12-13）：只用「标题 + 下段 + 上方有正文」时 14 个候选
    错 8 个，全是「（三）被告一未履行…」「性规定。」这类正文小标题/折行片段；它们的
    中心位（560/561/625/632/770/805/816）与真材料标题（454/499/499/500/500/501）
    在版面上一刀两断。
    """

    @staticmethod
    def _layout(x0: int, x1: int) -> dict[str, Any]:
        return {
            "blocks": [
                {"type": "text", "text": "上一段的正文", "bbox": [80, 150, 920, 190]},
                {"type": "title", "text": "催收通知书", "bbox": [x0, 700, x1, 740]},
                {"type": "text", "text": "通知书正文", "bbox": [80, 760, 920, 800]},
            ]
        }

    def test_centered_title_yields_cut(self) -> None:
        signals = build_layout_signals(self._layout(347, 654), page_no=4)  # 中心 500

        assert signals is not None
        assert [int(cut["y"]) for cut in signals.mid_page_cuts] == [700]

    def test_left_aligned_title_yields_no_cut(self) -> None:
        """左起 = 段内小标题：中心 632，远超 55‰ 容差。"""
        signals = build_layout_signals(self._layout(458, 806), page_no=27)

        assert signals is not None
        assert signals.mid_page_cuts == []

    def test_borderline_off_center_is_rejected(self) -> None:
        """容差边界：中心 560（真数据里最近的假阳性）必须被拒。"""
        signals = build_layout_signals(self._layout(318, 803), page_no=27)

        assert signals is not None
        assert signals.mid_page_cuts == []


class TestTitleLengthCap:
    """判据 2 的第五条：页内标题必须是**短语**（≤12 字），长句不是材料标题。

    云端 MinerU 通道实测漏网的那条：「(二)行政机关应当另查证手段,而非径行核定征收」
    中心位 536‰ 落在容差内、上方也有正文，只有长度能把它与真材料名分开
    （真名 4–9 字，它 20 字）。而「授权委托书」454‰ 离中线 46‰——想靠收紧容差
    挡住 536 就会连它一起挡掉，所以这条判据必须独立存在。
    """

    @staticmethod
    def _layout(title: str) -> dict[str, Any]:
        return {
            "blocks": [
                {"type": "text", "text": "上一段的正文", "bbox": [80, 150, 920, 190]},
                {"type": "title", "text": title, "bbox": [420, 700, 580, 740]},
                {"type": "text", "text": "正文", "bbox": [80, 760, 920, 800]},
            ]
        }

    def test_short_centered_title_yields_cut(self) -> None:
        signals = build_layout_signals(self._layout("行政起诉状"), page_no=6)

        assert signals is not None
        assert [int(cut["y"]) for cut in signals.mid_page_cuts] == [700]

    def test_long_centered_sentence_yields_no_cut(self) -> None:
        long_title = "(二)行政机关应当另查证手段,而非径行核定征收"
        assert len(long_title) > 12

        signals = build_layout_signals(self._layout(long_title), page_no=9)

        assert signals is not None
        assert signals.mid_page_cuts == []

    def test_twelve_chars_still_allowed(self) -> None:
        """边界：12 字允许，13 字拒绝。"""
        assert build_layout_signals(self._layout("一二三四五六七八九十一二"), page_no=1) is not None
        allowed = build_layout_signals(self._layout("一二三四五六七八九十一二"), page_no=1)
        assert allowed is not None and len(allowed.mid_page_cuts) == 1
        rejected = build_layout_signals(self._layout("一二三四五六七八九十一二三"), page_no=1)
        assert rejected is not None and rejected.mid_page_cuts == []
