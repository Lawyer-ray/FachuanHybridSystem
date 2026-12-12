"""LayoutBackend 测试（纯函数 + 伪造 Docling 对象，不 import 真 docling）

Linux CI 上没有 docling / ocrmac，所以这里从不 import 它们：把假的 DoclingDocument
（``pages`` / ``iterate_items`` / ``label`` / ``prov`` / ``bbox``）直接喂给
``build_layout_and_text``，parse_document 层则用 monkeypatch 顶掉「是否 macOS」
与「docling 是否安装」两个探测点。
"""

from types import SimpleNamespace
from typing import Any

from apps.document_parsing.protocols.document_parser_protocol import ParseCoverage, ParsedDocument
from apps.document_parsing.services.backends import layout_backend
from apps.document_parsing.services.backends.layout_backend import LayoutBackend, build_layout_and_text
from apps.document_parsing.services.backends.local_backend import LocalBackend
from apps.document_parsing.services.parser_factory import create_parser


def _bbox(left: float, top: float, right: float, bottom: float, *, origin: str = "TOPLEFT") -> SimpleNamespace:
    return SimpleNamespace(l=left, t=top, r=right, b=bottom, coord_origin=origin)


def _prov(page_no: int, bbox: Any = None) -> SimpleNamespace:
    return SimpleNamespace(page_no=page_no, bbox=bbox)


def _item(label: str, text: str = "", *, prov: list[Any] | None = None, markdown: str | None = None) -> Any:
    item = SimpleNamespace(label=label, text=text, prov=list(prov or []))
    if markdown is not None:
        item.export_to_markdown = lambda: markdown
    return item


def _document(items: list[Any], *, pages: dict[int, tuple[float, float]] | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        pages={
            page_no: SimpleNamespace(size=SimpleNamespace(width=width, height=height))
            for page_no, (width, height) in (pages or {}).items()
        },
        iterate_items=lambda: [(item, 0) for item in items],
    )


def _blocks_on(layout: dict[str, Any], page_no: int | None = 1) -> list[dict[str, Any]]:
    return next(page["blocks"] for page in layout["pages"] if page["page_no"] == page_no)


class TestBlockContract:
    """(a) label 归一化 + bbox 千分比换算。"""

    def test_labels_normalized_to_architecture_types(self) -> None:
        items = [
            _item("section_header", "第一章 总则", prov=[_prov(1, _bbox(0, 0, 10, 10))]),
            _item("title", "卷宗标题", prov=[_prov(1, _bbox(0, 0, 10, 10))]),
            _item("page_header", "某某法院", prov=[_prov(1, _bbox(0, 0, 10, 10))]),
            _item("page_footer", "第 1 页", prov=[_prov(1, _bbox(0, 0, 10, 10))]),
            _item("table", "| a | b |", prov=[_prov(1, _bbox(0, 0, 10, 10))], markdown="| a | b |"),
            _item("text", "正文", prov=[_prov(1, _bbox(0, 0, 10, 10))]),
            _item("paragraph", "段落", prov=[_prov(1, _bbox(0, 0, 10, 10))]),
            _item("list_item", "列表项", prov=[_prov(1, _bbox(0, 0, 10, 10))]),
            _item("picture", "", prov=[_prov(1, _bbox(0, 0, 10, 10))]),
            _item("figure", "", prov=[_prov(1, _bbox(0, 0, 10, 10))]),
        ]

        layout, text = build_layout_and_text(_document(items, pages={1: (600.0, 800.0)}))

        assert [block["type"] for block in _blocks_on(layout)] == [
            "title",
            "title",
            "header",
            "footer",
            "table",
            "text",
            "text",
            "text",
            "image",
            "image",
        ]
        assert all(block["text_level"] is None for block in _blocks_on(layout))
        # 页眉页脚不进正文；表格块取 Markdown 形态
        assert text.splitlines() == ["第一章 总则", "卷宗标题", "| a | b |", "正文", "段落", "列表项"]

    def test_top_left_origin_scaled_to_permille(self) -> None:
        items = [_item("text", "正文", prov=[_prov(1, _bbox(60, 80, 300, 120))])]

        layout, _ = build_layout_and_text(_document(items, pages={1: (600.0, 800.0)}))

        # 600x800pt 页：x 60→100、300→500；y 80→100、120→150（千分比，原点左上）
        assert _blocks_on(layout)[0]["bbox"] == [100.0, 100.0, 500.0, 150.0]

    def test_bottom_left_origin_flipped(self) -> None:
        # 左下原点：t=720 是距底边的上沿、b=680 是距底边的下沿 → 换算后与上面同一区块
        items = [_item("text", "正文", prov=[_prov(1, _bbox(60, 720, 300, 680, origin="BOTTOMLEFT"))])]

        layout, _ = build_layout_and_text(_document(items, pages={1: (600.0, 800.0)}))

        assert _blocks_on(layout)[0]["bbox"] == [100.0, 100.0, 500.0, 150.0]

    def test_page_geometry_recorded_as_permille_basis(self) -> None:
        items = [_item("text", "正文", prov=[_prov(1, _bbox(0, 0, 600, 800))])]

        layout, _ = build_layout_and_text(_document(items, pages={1: (600.0, 800.0)}))

        page = layout["pages"][0]
        assert (page["page_no"], page["width"], page["height"]) == (1, 1000.0, 1000.0)


class TestBlocksWithoutCoordinates:
    """(c) 无坐标块只保留 text，绝不丢块。"""

    def test_items_without_prov_keep_text(self) -> None:
        items = [_item("text", "无坐标段落一"), _item("section_header", "无坐标标题")]

        layout, text = build_layout_and_text(_document(items))

        blocks = _blocks_on(layout, page_no=None)
        assert [block["text"] for block in blocks] == ["无坐标段落一", "无坐标标题"]
        assert [block["type"] for block in blocks] == ["text", "title"]
        assert all("bbox" not in block for block in blocks)
        assert text.splitlines() == ["无坐标段落一", "无坐标标题"]

    def test_bbox_dropped_when_page_size_unknown(self) -> None:
        items = [_item("text", "有 bbox 但缺页面尺寸", prov=[_prov(1, _bbox(60, 80, 300, 120))])]

        layout, _ = build_layout_and_text(_document(items))

        page = layout["pages"][0]
        assert page["page_no"] == 1
        assert page["blocks"][0]["text"] == "有 bbox 但缺页面尺寸"
        assert "bbox" not in page["blocks"][0]

    def test_group_items_without_text_are_skipped(self) -> None:
        items = [_item("list", ""), _item("text", "正文")]

        layout, _ = build_layout_and_text(_document(items))

        assert [block["text"] for block in _blocks_on(layout, page_no=None)] == ["正文"]


class TestParseWithDocling:
    def _fake_converter(self, monkeypatch: Any, document: Any) -> None:
        monkeypatch.setattr(
            LayoutBackend,
            "_docling_converter",
            lambda self: SimpleNamespace(convert=lambda path: SimpleNamespace(document=document)),
        )

    def test_blocks_carry_bbox_and_full_coverage(self, tmp_path: Any, monkeypatch: Any) -> None:
        pdf = tmp_path / "case.pdf"
        pdf.write_bytes(b"%PDF-1.4 fake")
        monkeypatch.setattr(layout_backend, "_is_macos", lambda: True)
        monkeypatch.setattr(layout_backend, "_docling_module_missing", lambda: False)
        document = _document(
            [
                _item("section_header", "第一章", prov=[_prov(1, _bbox(0, 0, 600, 80))]),
                _item("text", "正文内容", prov=[_prov(1, _bbox(0, 80, 600, 160))]),
            ],
            pages={1: (600.0, 800.0)},
        )
        self._fake_converter(monkeypatch, document)

        parsed = LayoutBackend().parse_document(str(pdf))

        assert parsed.parse_method == "docling"
        assert [block.type for block in parsed.blocks or []] == ["title", "text"]
        assert [block.page_no for block in parsed.blocks or []] == [1, 1]
        assert (parsed.blocks or [])[0].bbox == [0.0, 0.0, 1000.0, 100.0]
        assert parsed.coverage == ParseCoverage(has_blocks=True, has_bbox=True, has_page_geometry=True)


class TestFallback:
    """(b) docling 不可用 / 非 macOS / 解析抛异常 → LocalBackend 兜底并写明原因。"""

    def _fake_local_parse(self, monkeypatch: Any) -> None:
        monkeypatch.setattr(
            LocalBackend,
            "parse_document",
            lambda self, file_path, **kwargs: ParsedDocument(
                text="本地兜底文本",
                metadata={"page_count": 1},
                parse_method="pymupdf",
            ),
        )

    def _pdf(self, tmp_path: Any) -> str:
        path = tmp_path / "case.pdf"
        path.write_bytes(b"%PDF-1.4 fake")
        return str(path)

    def test_docling_missing_falls_back_with_reason(self, tmp_path: Any, monkeypatch: Any) -> None:
        self._fake_local_parse(monkeypatch)
        monkeypatch.setattr(layout_backend, "_is_macos", lambda: True)
        monkeypatch.setattr(layout_backend, "_docling_module_missing", lambda: True)

        parsed = LayoutBackend().parse_document(self._pdf(tmp_path))

        assert parsed.text == "本地兜底文本"
        assert parsed.parse_method == "pymupdf"
        assert "docling 未安装" in str((parsed.metadata or {})["layout_unavailable_reason"])
        assert parsed.coverage.as_dict() == {
            "has_blocks": False,
            "has_bbox": False,
            "has_confidence": False,
            "has_page_geometry": False,
        }

    def test_non_macos_falls_back_with_reason(self, tmp_path: Any, monkeypatch: Any) -> None:
        self._fake_local_parse(monkeypatch)
        monkeypatch.setattr(layout_backend, "_is_macos", lambda: False)

        parsed = LayoutBackend().parse_document(self._pdf(tmp_path))

        assert parsed.text == "本地兜底文本"
        assert "非 macOS" in str((parsed.metadata or {})["layout_unavailable_reason"])

    def test_docling_failure_falls_back_with_reason(self, tmp_path: Any, monkeypatch: Any) -> None:
        self._fake_local_parse(monkeypatch)
        monkeypatch.setattr(layout_backend, "_is_macos", lambda: True)
        monkeypatch.setattr(layout_backend, "_docling_module_missing", lambda: False)

        def _boom(self: Any, path: Any, **kwargs: Any) -> ParsedDocument:
            raise RuntimeError("MPS 初始化失败")

        monkeypatch.setattr(LayoutBackend, "_parse_with_docling", _boom)

        parsed = LayoutBackend().parse_document(self._pdf(tmp_path))

        assert parsed.text == "本地兜底文本"
        assert "MPS 初始化失败" in str((parsed.metadata or {})["layout_unavailable_reason"])

    def test_non_pdf_falls_back_with_reason(self, tmp_path: Any, monkeypatch: Any) -> None:
        self._fake_local_parse(monkeypatch)
        monkeypatch.setattr(layout_backend, "_is_macos", lambda: True)
        monkeypatch.setattr(layout_backend, "_docling_module_missing", lambda: False)
        image = tmp_path / "case.jpg"
        image.write_bytes(b"\xff\xd8\xff\xe0")

        parsed = LayoutBackend().parse_document(str(image), file_type="jpg")

        assert parsed.text == "本地兜底文本"
        assert "只处理 PDF" in str((parsed.metadata or {})["layout_unavailable_reason"])


class TestRegistry:
    def test_layout_backend_registered_in_parser_factory(self) -> None:
        assert type(create_parser("layout")).__name__ == "LayoutBackend"
