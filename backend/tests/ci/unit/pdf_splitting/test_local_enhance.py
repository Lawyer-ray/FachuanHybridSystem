"""完整模式（`PDF_SPLIT_LOCAL_ENHANCE=1`）的三个关键判据。

这一层是**叠加**在原有链路之上的：默认关，关掉时行为与改造前一模一样。
所以测试重点不是"新功能多好"，而是"叠加时不改写已有结果、缺件时干净退化"。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from apps.document_parsing.protocols.document_parser_protocol import ParsedBlock, ParsedDocument
from apps.document_parsing.services import parser_factory
from apps.pdf_splitting.services.split.local_table_engine import grid_entries_to_engine_tables, tables_by_page
from apps.pdf_splitting.services.split.page_text_extractor import PageTextExtractor, apply_local_layouts
from apps.pdf_splitting.services.split.split_models import PageDescriptor
from apps.pdf_splitting.services.split.table_geometry_pass import _candidates_from_tables


def _cell(row: int, col: int, bbox: list[float] | None, text: str) -> dict[str, Any]:
    item: dict[str, Any] = {"row": row, "col": col, "text": text}
    if bbox is not None:
        item["bbox"] = bbox
    return item


def _grid(cells: list[dict[str, Any]], *, page_no: int = 4) -> dict[str, Any]:
    return {"page_no": page_no, "bbox": [100, 200, 900, 600], "rows": 2, "cols": 2, "cells": cells}


class TestGridAdapter:
    """Docling 网格 → table_geometry 认识的引擎表。"""

    def test_two_by_two_grid_maps_to_engine_table(self) -> None:
        tables = grid_entries_to_engine_tables(
            [
                _grid(
                    [
                        _cell(0, 0, [100, 200, 500, 400], "序号"),
                        _cell(0, 1, [500, 200, 900, 400], "金额"),
                        _cell(1, 0, [100, 400, 500, 600], "1"),
                        _cell(1, 1, [500, 400, 900, 600], "1,200,000.00"),
                    ]
                )
            ]
        )

        assert len(tables) == 1
        table = tables[0]
        # 千分比当帧尺寸用：÷1000 就是 0–1 页面坐标，换算恒等（见模块 docstring）
        assert table["image_size"] == [1000, 1000]
        assert len(table["cell_box_list"]) == 4
        assert table["table_ocr_pred"]["rec_texts"] == ["序号", "金额", "1", "1,200,000.00"]
        assert table["pred_html"].count("<tr>") == 2

    def test_cell_without_bbox_is_dropped(self) -> None:
        """没坐标的格子连文字一起丢：格子与文字靠框配对，孤立文字会落到错格。"""
        tables = grid_entries_to_engine_tables(
            [
                _grid(
                    [
                        _cell(0, 0, [100, 200, 500, 400], "序号"),
                        _cell(0, 1, None, "没有坐标的格子"),
                    ]
                )
            ]
        )

        assert len(tables) == 1
        assert tables[0]["table_ocr_pred"]["rec_texts"] == ["序号"]

    def test_grid_without_any_bbox_yields_no_table(self) -> None:
        assert grid_entries_to_engine_tables([_grid([_cell(0, 0, None, "x")])]) == []

    def test_tables_by_page_groups_and_drops_bad_pages(self) -> None:
        grouped = tables_by_page(
            [
                _grid([_cell(0, 0, [100, 200, 500, 400], "a")], page_no=4),
                _grid([_cell(0, 0, [100, 200, 500, 400], "b")], page_no=4),
                _grid([_cell(0, 0, [100, 200, 500, 400], "c")], page_no=0),  # 页号非法
                {"rows": 1, "cols": 1, "cells": []},  # 缺页号
            ]
        )

        assert sorted(grouped) == [4]
        assert len(grouped[4]) == 2


class TestGeometryUsesLocalGrid:
    """本地网格能直接喂出候选表——这条通了，那些页就不必再上云。"""

    def test_local_grid_builds_candidate_with_cell_texts(self) -> None:
        tables = grid_entries_to_engine_tables(
            [
                _grid(
                    [
                        _cell(0, 0, [100, 200, 500, 400], "序号"),
                        _cell(0, 1, [500, 200, 900, 400], "金额"),
                        _cell(1, 0, [100, 400, 500, 600], "1"),
                        _cell(1, 1, [500, 400, 900, 600], "1200000"),
                    ]
                )
            ]
        )

        candidates, reason = _candidates_from_tables(tables, page_no=4)

        assert reason is None
        assert len(candidates) == 1
        texts = [cell.text for cell in candidates[0].cells]
        assert "金额" in texts and "1200000" in texts


class TestOnlyMissingLayout:
    """完整模式只补空缺：云端已经给了版面的页，一个字节都不改。"""

    @staticmethod
    def _page(page_no: int, layout: dict[str, Any] | None) -> PageDescriptor:
        return PageDescriptor(
            page_no=page_no,
            text="正文",
            normalized_text="正文",
            head_text="正文",
            source_method="mineru_ocr",
            ocr_failed=False,
            top_candidates=[],
            layout=layout,
        )

    def test_cloud_layout_is_preserved(self) -> None:
        cloud_layout = {"blocks": [{"type": "title", "text": "云端标题", "bbox": [480, 100, 520, 140]}]}
        page = self._page(1, cloud_layout)
        local = {1: {"blocks": [{"type": "title", "text": "本地标题", "bbox": [480, 100, 520, 140]}]}}

        applied = apply_local_layouts([page], local, only_missing=True)

        assert applied == 0
        assert page.layout == cloud_layout
        assert page.layout_signals is None

    def test_page_without_layout_gets_local_one(self) -> None:
        page = self._page(2, None)
        local = {
            2: {
                "blocks": [
                    # 上方先有一块正文，标题才够格当「页内切点」（判据见 layout_signals）
                    {"type": "text", "text": "上一段的正文", "bbox": [80, 150, 920, 190]},
                    {"type": "title", "text": "催收通知书", "bbox": [420, 700, 580, 740]},
                    {"type": "text", "text": "正文", "bbox": [80, 760, 920, 800]},
                ]
            }
        }

        applied = apply_local_layouts([page], local, only_missing=True)

        assert applied == 1
        assert page.layout is not None
        assert page.layout_signals is not None
        assert page.layout_signals.mid_page_cuts  # 页内标题 + 上方有正文 → 有候选

    def test_overwrite_mode_still_replaces(self) -> None:
        """本地独占模式（原有行为）仍然是整份覆盖——这条防止「只补空缺」被误用。"""
        page = self._page(1, {"blocks": [{"type": "title", "text": "云端", "bbox": [480, 100, 520, 140]}]})
        local = {1: {"blocks": [{"type": "title", "text": "本地", "bbox": [480, 100, 520, 140]}]}}

        applied = apply_local_layouts([page], local)

        assert applied == 1
        assert page.layout == local[1]


class TestLocalLayoutBackendRouting:
    """本地补版面按 ``resolve_local_layout_backend()`` 选路（不探真 sidecar）。"""

    def test_local_layout_uses_resolved_macos_accel_backend(self, tmp_path: Path) -> None:
        selected: list[str] = []
        parsed = ParsedDocument(
            text="正文",
            metadata={"parse_method": "macos_accel"},
            blocks=[ParsedBlock(type="text", text="正文", page_no=1)],
        )

        def _create_parser(backend: str) -> Any:
            selected.append(backend)
            return SimpleNamespace(parse_document=lambda path, *, file_type: parsed)

        stats: dict[str, Any] = {"cloud_backend": None}
        with (
            patch.object(parser_factory, "resolve_local_layout_backend", return_value="macos_accel"),
            patch.object(parser_factory, "create_parser", side_effect=_create_parser),
        ):
            layouts = PageTextExtractor()._parse_local_layouts(tmp_path / "case.pdf", stats=stats, want_layout=True)

        assert selected == ["macos_accel"]
        assert stats["layout_local_backend"] == "macos_accel"
        assert 1 in layouts
