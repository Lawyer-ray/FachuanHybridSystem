"""版面信号透出到任务详情响应：``pages[].layout_signals`` 与 ``segments[].cut_candidates``。

存在理由：页内切点（同一页上下游压着两份材料，如合同尾页压着收据）是「该在这里
切开」唯一的机器证据。它由取字 / 分段阶段算出来，落在 ``pages.json`` 与
``segments.json`` 两个侧车里；**没人读**就等于没算——本仓这类断链已经发生过两次
（``summary_contract`` 模块注释里的 engine_disagreements_judge / degenerate_pages）。
所以这里钉三件事：

1. **形状**：``pages`` 每项是 ``{page_no, layout_signals | None}``；没有版面信号的
   页必须是 ``None``，不能是伪造的空对象（前端会把空对象读成「确认没有切点」）；
2. **兜底**：侧车缺失 / JSON 损坏 / 旧任务没有该键时回空表，绝不让详情接口 500；
3. **存量契约**：``_serialize_segment`` 既有的键一个不少（加字段不许动老字段）。

上游兄弟模块（``split/layout_signals.py`` / ``segment_detector.attach_cut_candidates``）
现在给切点写的文本键是 ``text``，接口形状要的是 ``title``：兼容在
``_mid_page_cut_payload`` 一处收口，这里同时钉住两种键名都能读。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from apps.pdf_splitting.services.job_service import (
    PdfSplitJobService,
    load_pages_layout_signals,
    load_segments_cut_candidates,
)
from apps.pdf_splitting.services.storage import PdfSplitStorage

#: 侧车里一页的完整版面信号（形状 == ``asdict(PageDescriptor.layout_signals)``）
_LAYOUT_SIGNALS = {
    "body_text": "借款合同\n第一条 …",
    "title": "借款合同",
    "mid_page_cuts": [
        {"page_no": 3, "y": 512.0, "text": "收据", "reason": "页内标题且上方有正文"},
    ],
    "has_table": True,
    "table_count": 2,
    "header_text": "",
    "footer_text": "",
    "source": "mineru",
}


@pytest.fixture
def storage(tmp_path: Path, settings: Any) -> PdfSplitStorage:
    """MEDIA_ROOT 钉到临时目录：加载器按 storage 拼路径，绝不碰真实 media。"""
    settings.MEDIA_ROOT = tmp_path
    return PdfSplitStorage(uuid4())


def _write_pages(storage: PdfSplitStorage, pages: Any) -> None:
    storage.pages_json_path.parent.mkdir(parents=True, exist_ok=True)
    storage.pages_json_path.write_text(json.dumps(pages, ensure_ascii=False), encoding="utf-8")


def _write_segments(path: Path, segments: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(segments, ensure_ascii=False), encoding="utf-8")


class TestLoadPagesLayoutSignals:
    """``pages.json`` → ``[{page_no, layout_signals}]``。"""

    def test_有版面信号的页透出四个字段(self, storage: PdfSplitStorage) -> None:
        _write_pages(storage, [{"page_no": 3, "text": "整页文本", "layout_signals": _LAYOUT_SIGNALS}])

        pages = load_pages_layout_signals(storage)

        assert pages == [
            {
                "page_no": 3,
                "layout_signals": {
                    "title": "借款合同",
                    "has_table": True,
                    "table_count": 2,
                    # text → title 的兼容在这一层收口；y 取整（坐标是千分比，小数无意义）
                    "mid_page_cuts": [{"y": 512, "title": "收据", "reason": "页内标题且上方有正文"}],
                },
            }
        ]

    def test_无版面信号的页给None不伪造空对象(self, storage: PdfSplitStorage) -> None:
        """旧任务 / 本地 OCR 产的页没有 ``layout_signals`` 键：必须是 None。"""
        _write_pages(storage, [{"page_no": 1, "text": "纯文本层"}, {"page_no": 2, "layout_signals": None}])

        pages = load_pages_layout_signals(storage)

        assert pages == [
            {"page_no": 1, "layout_signals": None},
            {"page_no": 2, "layout_signals": None},
        ]

    def test_上游用title键也能读(self, storage: PdfSplitStorage) -> None:
        """兄弟 lane 可能把切点里的 ``text`` 改名成 ``title``：两种口径都得活。"""
        _write_pages(
            storage,
            [
                {
                    "page_no": 5,
                    "layout_signals": {
                        "title": "借条",
                        "mid_page_cuts": [{"page_no": 5, "y": 640, "title": "收据", "reason": "页内标题"}],
                    },
                }
            ],
        )

        pages = load_pages_layout_signals(storage)

        assert pages[0]["layout_signals"]["mid_page_cuts"] == [{"y": 640, "title": "收据", "reason": "页内标题"}]

    def test_y不可解析的切点被丢弃(self, storage: PdfSplitStorage) -> None:
        _write_pages(
            storage,
            [
                {
                    "page_no": 2,
                    "layout_signals": {
                        "title": "起诉状",
                        "mid_page_cuts": [{"text": "收据"}, {"y": "不是数字", "text": "收据"}],
                    },
                }
            ],
        )

        pages = load_pages_layout_signals(storage)

        assert pages[0]["layout_signals"]["mid_page_cuts"] == []

    def test_缺标题与表格计数时给安全默认值(self, storage: PdfSplitStorage) -> None:
        _write_pages(storage, [{"page_no": 1, "layout_signals": {"mid_page_cuts": []}}])

        pages = load_pages_layout_signals(storage)

        assert pages[0]["layout_signals"] == {
            "title": "",
            "has_table": False,
            "table_count": 0,
            "mid_page_cuts": [],
        }

    def test_产物缺失回空表(self, storage: PdfSplitStorage) -> None:
        assert load_pages_layout_signals(storage) == []

    def test_json损坏回空表(self, storage: PdfSplitStorage) -> None:
        storage.pages_json_path.parent.mkdir(parents=True, exist_ok=True)
        storage.pages_json_path.write_text("[{", encoding="utf-8")

        assert load_pages_layout_signals(storage) == []


class TestLoadSegmentsCutCandidates:
    """``segments.json`` → ``(order 索引, page_start 索引)``。"""

    def test_按order与page_start各建一份索引(self, tmp_path: Path) -> None:
        path = tmp_path / "segments.json"
        _write_segments(
            path,
            [
                {
                    "order": 1,
                    "page_start": 4,
                    "cut_candidates": [
                        {"page_no": 4, "y": 512.0, "text": "收据", "reason": "页内标题且上方有正文"}
                    ],
                },
            ],
        )

        by_order, by_page_start = load_segments_cut_candidates(path)

        expected = [{"y": 512, "title": "收据", "reason": "页内标题且上方有正文", "page_no": 4}]
        assert by_order == {1: expected}
        assert by_page_start == {4: expected}

    def test_确认过的产物没有order键时只能按page_start命中(self, tmp_path: Path) -> None:
        """``confirm_segments`` 写回的 segments.json 里没有 order：page_start 兜底。"""
        path = tmp_path / "segments.json"
        _write_segments(
            path,
            [
                {
                    "page_start": 12,
                    "page_end": 18,
                    "cut_candidates": [{"page_no": 12, "y": 700, "text": "还款明细"}],
                }
            ],
        )

        by_order, by_page_start = load_segments_cut_candidates(path)

        assert by_order == {}
        assert by_page_start == {12: [{"y": 700, "title": "还款明细", "reason": "", "page_no": 12}]}

    def test_缺页号的候选被丢弃(self, tmp_path: Path) -> None:
        """段级候选跨页，没有 page_no 就定位不回原页——宁可不给。"""
        path = tmp_path / "segments.json"
        _write_segments(path, [{"order": 1, "page_start": 1, "cut_candidates": [{"y": 400, "text": "收据"}]}])

        assert load_segments_cut_candidates(path) == ({}, {})

    def test_旧任务没有cut_candidates键回空表(self, tmp_path: Path) -> None:
        path = tmp_path / "segments.json"
        _write_segments(path, [{"order": 1, "page_start": 1, "filename": "起诉状.pdf"}])

        assert load_segments_cut_candidates(path) == ({}, {})

    def test_文件缺失回空表(self, tmp_path: Path) -> None:
        assert load_segments_cut_candidates(tmp_path / "缺失.json") == ({}, {})

    def test_json损坏回空表(self, tmp_path: Path) -> None:
        path = tmp_path / "segments.json"
        path.write_text("[{", encoding="utf-8")

        assert load_segments_cut_candidates(path) == ({}, {})

    def test_顶层不是列表回空表(self, tmp_path: Path) -> None:
        path = tmp_path / "segments.json"
        _write_segments(path, {"order": 1})

        assert load_segments_cut_candidates(path) == ({}, {})


class _FakeSegment:
    """``_serialize_segment`` 只按属性读 DB 段：给足它读的字段即可。"""

    id = 7
    order = 2
    page_start = 4
    page_end = 9
    segment_type = "complaint"
    filename = "起诉状.pdf"
    confidence = 0.87
    review_flag = "normal"
    source_method = "llm"

    @staticmethod
    def get_review_flag_display() -> str:
        return "正常"


class TestSerializeSegment:
    """存量契约：加 ``cut_candidates`` 不许动任何老键。"""

    #: 加字段之前的全部键（少一个 = 前端读不到，多一个 = 说明有人动了老契约）
    _LEGACY_KEYS = {
        "id",
        "order",
        "page_start",
        "page_end",
        "segment_type",
        "segment_label",
        "filename",
        "confidence",
        "review_flag",
        "review_flag_label",
        "source_method",
        "content_md",
        "positioned",
        "quality_flags",
        "page_spans",
    }

    def test_老键一个不少且新增cut_candidates(self) -> None:
        payload = PdfSplitJobService()._serialize_segment(_FakeSegment())

        assert set(payload) == self._LEGACY_KEYS | {"cut_candidates"}
        assert payload["cut_candidates"] == []

    def test_cut_candidates原样透出(self) -> None:
        candidates = [{"y": 512, "title": "收据", "reason": "页内标题且上方有正文", "page_no": 4}]

        payload = PdfSplitJobService()._serialize_segment(_FakeSegment(), cut_candidates=candidates)

        assert payload["cut_candidates"] == candidates
