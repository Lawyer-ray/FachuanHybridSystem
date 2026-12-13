"""把本地面板解析（Docling TableFormer）量到的表格网格，翻译成 ``table_geometry``
认识的那种「引擎表」。

## 为什么需要这一层

``table_geometry_pass`` 现在只有一条路拿表格网格：调云端 PaddleOCR PP-Structure
逐页重算。实测一份 37 页卷宗里这一步占 **83s（全流程 157s 的 53%）**——而
Docling 在本机已经用 TableFormer 把同样的网格算出来过（`do_table_structure=True`），
只是没人把它接出来。

本模块只做**形状翻译**，不做任何判定：

    Docling 网格（千分比格子 + 每格文字）
        → {"cell_box_list", "pred_html", "image_size", "table_ocr_pred"}

## 一个刻意的技巧：image_size 用 1000×1000

``table_geometry`` 的量测入口是「像素框 + 该框所在帧的尺寸」，它内部再换算成页面
坐标。本模块手里只有**千分比**坐标，所以把「帧尺寸」也记成 1000×1000 ——
千分比除以 1000 正好就是 0–1 的页面坐标，换算恒等，不需要知道实际渲染尺寸，
也就不必为了量表格再渲染一次页面。

## 与云端引擎的取舍

本地网格的关键优势是**每格自带文字**（TableFormer 出的是结构化格子），所以
``table_ocr_pred`` 直接用格子文字拼，不必再跑一次 OCR。代价是：云端 PP-Structure
对中文表格的识别可能更好——本模块不负责判断谁更准，只负责让调用方**有得选**。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

#: 千分比基准：坐标除以它就是 0–1 的页面坐标（与 ``ocr_handler._VL_LAYOUT_SIDE`` 同量纲）
_PERMILLE_SIDE = 1000.0


def _escape_html(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _align_cells_to_grid(
    raw_cells: Iterable[Mapping[str, Any]], *, rows: int, cols: int
) -> list[tuple[Mapping[str, Any], list[float]]]:
    """按网格自带的行列号把格子框对齐（列宽用实测中位数，**不均分**）。

    ## 为什么不能直接把原始格子框丢给几何层

    实测：Docling 的格子框彼此有轻微抖动（同一列的左边沿差几个千分点），
    ``table_geometry`` 的列聚类会判「簇内抖动 / 簇间距不可信」→ 整表退回整表框
    （4 张表里 3 张）。但那套判据是给**云端 OCR 出的自由框**用的：格子本来就该按行列
    对齐，而 Docling 已经把 row/col 一起给了。

    所以这里用「同一列所有格子的左/右边沿中位数」当该列边界、同一行的上/下边沿中位数
    当该行边界，每格取（列左, 行上, 列右, 行下）。这样既**保留了实测宽度**（列宽不等
    也照实反映），又满足聚类的一致性前提——不是均分，也不是重造坐标。
    """
    with_bbox: list[tuple[Mapping[str, Any], list[float]]] = []
    for cell in raw_cells:
        if not isinstance(cell, Mapping):
            continue
        bbox = cell.get("bbox")
        if not isinstance(bbox, (list, tuple)) or len(bbox) < 4:
            continue
        try:
            with_bbox.append((cell, [float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])]))
        except (TypeError, ValueError):
            continue
    if not with_bbox:
        return []

    col_left: dict[int, list[float]] = {}
    col_right: dict[int, list[float]] = {}
    row_top: dict[int, list[float]] = {}
    row_bottom: dict[int, list[float]] = {}
    for cell, box in with_bbox:
        col = int(cell.get("col") or 0)
        row = int(cell.get("row") or 0)
        col_left.setdefault(col, []).append(box[0])
        col_right.setdefault(col, []).append(box[2])
        row_top.setdefault(row, []).append(box[1])
        row_bottom.setdefault(row, []).append(box[3])

    def _median(values: list[float]) -> float:
        ordered = sorted(values)
        middle = len(ordered) // 2
        return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2

    left = {col: _median(values) for col, values in col_left.items()}
    right = {col: _median(values) for col, values in col_right.items()}
    top = {row: _median(values) for row, values in row_top.items()}
    bottom = {row: _median(values) for row, values in row_bottom.items()}

    aligned: list[tuple[Mapping[str, Any], list[float]]] = []
    for cell, box in with_bbox:
        col = int(cell.get("col") or 0)
        row = int(cell.get("row") or 0)
        aligned.append(
            (cell, [left.get(col, box[0]), top.get(row, box[1]), right.get(col, box[2]), bottom.get(row, box[3])])
        )
    return aligned


def grid_entries_to_engine_tables(entries: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """一页的网格条目 → ``table_geometry`` 认识的引擎表列表。

    Args:
        entries: ``layout_backend.build_table_grids`` 的条目（同一页可有多张表）。

    Returns:
        每张表一个 dict，形状与 ``PaddleTableGeometryEngine.measure`` 的返回一致；
        **没有可解析格子框的表会被跳过**——``table_geometry`` 需要格子框才能建格子，
        只给 HTML 不给框等于让它去猜。
    """
    tables: list[dict[str, Any]] = []
    for entry in entries:
        rows = int(entry.get("rows") or 0)
        cols = int(entry.get("cols") or 0)
        raw_cells = entry.get("cells")
        if rows <= 0 or cols <= 0 or not isinstance(raw_cells, list):
            continue

        boxes: list[list[float]] = []
        texts: list[str] = []
        text_boxes: list[list[float]] = []
        aligned = _align_cells_to_grid(raw_cells, rows=rows, cols=cols)
        for cell, box in aligned:
            boxes.append(box)
            text = str(cell.get("text") or "").strip()
            if text:
                texts.append(text)
                text_boxes.append(box)

        if not boxes:
            continue

        # pred_html 只被用来推「期望行数/列数」（``html_grid_shape``），不参与渲染：
        # 用本地网格的行列数生成一张空表即可，格子文字走 table_ocr_pred。
        html_rows = "".join(f"<tr>{'<td></td>' * cols}</tr>" for _ in range(rows))
        tables.append(
            {
                # 表框（千分比）随表带出：候选页取并集时用它当锚点（本地判出有表、
                # 云端没判成表的页，靠这个框才能把几何挂回那个表块）。缺了它，
                # 完整模式在「两套引擎表页判定不一致」时就是一句空转。
                "bbox": entry.get("bbox"),
                "cell_box_list": boxes,
                "pred_html": f"<table>{html_rows}</table>",
                "image_size": [int(_PERMILLE_SIDE), int(_PERMILLE_SIDE)],
                "table_ocr_pred": {"rec_texts": texts, "rec_boxes": text_boxes},
            }
        )
    return tables


def tables_by_page(grids: Iterable[Mapping[str, Any]] | None) -> dict[int, list[dict[str, Any]]]:
    """``build_table_grids`` 的扁平条目 → ``{页号: [引擎表, ...]}``。

    页号缺失/非法的条目直接丢：把它挂到别的页上，几何会画到错误的页面去。
    """
    grouped: dict[int, list[Mapping[str, Any]]] = {}
    for entry in grids or []:
        if not isinstance(entry, Mapping):
            continue
        try:
            page_no = int(entry.get("page_no") or 0)
        except (TypeError, ValueError):
            continue
        if page_no <= 0:
            continue
        grouped.setdefault(page_no, []).append(entry)
    return {page_no: grid_entries_to_engine_tables(entries) for page_no, entries in grouped.items()}
