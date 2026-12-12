"""分段器消费版面信号：LLM 逐页摘要与规则引擎切点候选。

本模块锁住两条红线：

1. **有信号时用结构化版面**：标题取 ``signals.title``（空则回退
   ``page.layout_title``）、正文取已剔页眉页脚的 ``signals.body_text``、
   含表格页在摘要末尾补一行提示——且正文仍走同一个首尾行窗口，摘要不变长。
2. **无信号时逐字不变**：旧调用方传进来的 PageDescriptor 没有
   ``layout_signals``，逐页摘要必须与改动前完全一致（prompt 快照与
   LLM/规则引擎 A/B 对比都依赖这点）。

信号模型由另一条 lane 并行添加到 ``split_models``，所以这里用
``SimpleNamespace`` 伪造、**不 import LayoutSignals**：被测代码同样只做
getattr 鸭子访问，缺字段即退回老行为。全部是纯函数，不触 DB / 网络。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from apps.pdf_splitting.services.split.llm_segment_detector import build_page_digests
from apps.pdf_splitting.services.split.segment_detector import SegmentDetector
from apps.pdf_splitting.services.split.split_models import PageDescriptor

TEMPLATE_KEY = "filing_materials_v1"


def _page(
    page_no: int,
    text: str = "",
    *,
    ocr_failed: bool = False,
    layout_title: str = "",
    top_candidates: list[dict[str, Any]] | None = None,
) -> PageDescriptor:
    page = PageDescriptor(
        page_no=page_no,
        text=text,
        normalized_text=text,
        head_text=text[:240],
        source_method="ocr" if text else "ocr_failed",
        ocr_failed=ocr_failed,
        top_candidates=top_candidates or [],
        layout=None,
        layout_title=layout_title,
    )
    return page


def _signals(**overrides: Any) -> SimpleNamespace:
    """伪造 LayoutSignals；字段名与上游契约一致（body_text/title/mid_page_cuts/...）。"""
    values: dict[str, Any] = {
        "body_text": "",
        "title": "",
        "mid_page_cuts": [],
        "has_table": False,
        "table_count": 0,
        "header_text": "",
        "footer_text": "",
        "source": "paddle_layout",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class TestDigestWithLayoutSignals:
    def test_标题取信号且页眉页脚不进摘要(self) -> None:
        page = _page(
            1,
            "某某人民法院民事卷宗\n民事起诉状\n原告：张三，被告：李四\n此致\n某某人民法院\n第 1 页 共 9 页",
            layout_title="张三诉李四卷宗",  # 解析器兜底名；信号标题才是版面判出的真标题
        )
        page.layout_signals = _signals(
            title="民事起诉状",
            body_text="民事起诉状\n原告：张三，被告：李四\n此致\n某某人民法院",
            header_text="某某人民法院民事卷宗",
            footer_text="第 1 页 共 9 页",
        )

        digest = build_page_digests([page])[0]

        assert digest == "【第1页｜标题：民事起诉状】\n民事起诉状\n原告：张三，被告：李四\n此致\n某某人民法院"
        assert "某某人民法院民事卷宗" not in digest  # 页眉
        assert "第 1 页 共 9 页" not in digest  # 页脚

    def test_信号标题为空时回退解析器标题(self) -> None:
        page = _page(4, "送达地址确认书\n确认人：张三", layout_title="送达地址确认书")
        page.layout_signals = _signals(title="", body_text="送达地址确认书\n确认人：张三")

        digest = build_page_digests([page])[0]

        assert digest == "【第4页｜标题：送达地址确认书】\n送达地址确认书\n确认人：张三"

    def test_含表格页在摘要末尾追加表格行(self) -> None:
        table_page = _page(2, "银行流水明细\n交易日期 对方账号 金额\n合计 10000.00")
        table_page.layout_signals = _signals(
            body_text="银行流水明细\n交易日期 对方账号 金额\n合计 10000.00",
            has_table=True,
            table_count=2,
        )
        plain_page = _page(3, "民事起诉状\n原告：张三")
        plain_page.layout_signals = _signals(body_text="民事起诉状\n原告：张三")

        table_digest = build_page_digests([table_page])[0]
        plain_digest = build_page_digests([plain_page])[0]

        assert table_digest.endswith("\n（本页含表格 2 张）")
        assert table_digest.startswith("【第2页】\n银行流水明细")
        assert "本页含表格" not in plain_digest


class TestDigestWithoutLayoutSignals:
    """无信号路径 = 改动前的逐页摘要，逐字钉死。"""

    def test_标题页与取字失败页与老实现一致(self) -> None:
        pages = [
            _page(1, "民事起诉状\n原告：张三", layout_title="民事起诉状"),
            _page(2, ocr_failed=True),
        ]

        digests = build_page_digests(pages)

        assert digests == [
            "【第1页｜标题：民事起诉状】\n民事起诉状\n原告：张三",
            "【第2页】（未取到文字）",
        ]

    def test_长页中略窗口与老实现一致(self) -> None:
        lines = [f"第{i}行 正文内容" for i in range(1, 21)]
        page = _page(3, "\n".join(lines))

        digest = build_page_digests([page])[0]

        head = "\n".join(lines[:10])
        tail = "\n".join(lines[-6:])
        assert digest == f"【第3页】\n{head}\n……（中略 4 行）……\n{tail}"
        assert "本页含表格" not in digest

    def test_无信号页不被追加任何版面提示(self) -> None:
        # 上游没送信号时不能自己编表格行/标题，哪怕正文里出现了表格字样
        digest = build_page_digests([_page(5, "证据清单\n表格一张")])[0]
        assert digest == "【第5页】\n证据清单\n表格一张"


class TestCutCandidates:
    def test_首页切点候选透出且分段页码不变(self) -> None:
        baseline = SegmentDetector().detect_segments(_split_pages(), template_key=TEMPLATE_KEY)

        pages = _split_pages()
        pages[0].layout_signals = _signals(
            body_text="民事起诉状\n原告：张三",
            mid_page_cuts=[
                {"y": 620, "title": "附件清单", "reason": "mid_page_title"},
                {"y": 880, "title": "落款", "reason": "signature", "page_no": 1},
            ],
        )
        detected = SegmentDetector().detect_segments(pages, template_key=TEMPLATE_KEY)

        assert [(d.page_start, d.page_end, d.confidence, d.filename) for d in detected] == [
            (d.page_start, d.page_end, d.confidence, d.filename) for d in baseline
        ]
        assert detected[0].page_start == 1
        assert detected[0].page_end == 2
        assert detected[0].cut_candidates == [
            {"y": 620, "title": "附件清单", "reason": "mid_page_title", "page_no": 1},
            {"y": 880, "title": "落款", "reason": "signature", "page_no": 1},
        ]
        # 首页无信号的段一个字段都不写（默认值可能是 []，也可能是属性不存在，两者都接受）
        assert getattr(detected[1], "cut_candidates", []) == []


def _split_pages() -> list[PageDescriptor]:
    """三页：第 1-2 页起诉状、第 3 页证据清单（规则引擎按 top_candidates 起段）。"""
    return [
        _page(
            1,
            "民事起诉状 原告张三 被告李四",
            top_candidates=[{"segment_type": "complaint", "score": 0.8, "label": "起诉状"}],
        ),
        _page(2, "事实与理由 借款到期未还"),
        _page(
            3,
            "证据清单 证据一 借条",
            top_candidates=[{"segment_type": "evidence_list", "score": 0.75, "label": "证据清单"}],
        ),
    ]
