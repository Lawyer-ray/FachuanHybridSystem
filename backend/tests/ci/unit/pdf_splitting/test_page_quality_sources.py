"""页级取字来源 + 无坐标成因的聚合测试。

真实背景（旗舰 164 页任务实测）：缺 bbox 的 29 页**恰好等于** ``source_method=ocr``
的 29 页，而 ``pages.json`` 里这些页的 ``layout`` 是 ``None``——前端只看到「点不出框」，
看不出这一页到底有没有走过能产出版面的取字路径。本文件锁接入层为此新增的三个键：
``sources_by_page`` / ``no_bbox_pages`` / ``no_bbox_reason``。

页面一律用 ``SimpleNamespace`` 桩：聚合层只读 page_no / text / layout / source_method /
ocr_failed 五个属性（与 ``test_quality_integration`` 同一做法），而 ``PageDescriptor``
还带 normalized_text / head_text / top_candidates 三个与这里无关的字段。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from apps.pdf_splitting.services.split.page_quality_summary import NO_BBOX_REASONS, build_page_quality_summary


def _layout(*specs: tuple[str, int]) -> dict[str, Any]:
    """按「(类型, 文本字数)」造一份 MinerU 形态的版面。"""
    return {"blocks": [{"type": kind, "text": "文" * size} for kind, size in specs]}


def _page(
    page_no: int,
    *,
    text: str = "",
    layout: dict[str, Any] | None = None,
    source_method: str = "",
    ocr_failed: bool = False,
) -> Any:
    return SimpleNamespace(
        page_no=page_no,
        text=text,
        layout=layout,
        source_method=source_method,
        ocr_failed=ocr_failed,
    )


#: 60 字的短页（合同首页形态）：够不上「字极少」的图形判据，落 sparse。
_SPARSE_TEXT = "个人购房借款担保合同首页" * 5


class TestSourcesByPage:
    def test_键是字符串页号(self) -> None:
        summary = build_page_quality_summary(
            [
                _page(3, source_method="mineru_ocr", layout=_layout(("text", 300))),
                _page(11, source_method="paddleocr_vl_rotation", layout=_layout(("text", 300))),
            ]
        )

        assert summary["sources_by_page"] == {"3": "mineru_ocr", "11": "paddleocr_vl_rotation"}
        assert all(isinstance(page_no, str) for page_no in summary["sources_by_page"])

    def test_来源原样透出_不改大小写与空白(self) -> None:
        """律师侧要拿它和 pages.json 逐页对账，这里规整一下两边就对不上。"""
        summary = build_page_quality_summary(
            [_page(2, source_method=" MinerU_OCR ", layout=_layout(("text", 300)))]
        )

        assert summary["sources_by_page"] == {"2": " MinerU_OCR "}

    def test_空来源不收(self) -> None:
        summary = build_page_quality_summary([_page(1), _page(2, source_method="text")])

        assert summary["sources_by_page"] == {"2": "text"}


class TestNoBboxPages:
    def test_本地OCR页无版面_进清单且成因是local_ocr(self) -> None:
        summary = build_page_quality_summary([_page(7, text=_SPARSE_TEXT, source_method="ocr")])

        assert summary["no_bbox_pages"] == [7]
        assert summary["no_bbox_reason"] == {"7": "local_ocr"}

    def test_取字失败的页同样记本地OCR成因(self) -> None:
        summary = build_page_quality_summary([_page(8, source_method="ocr_failed", ocr_failed=True)])

        assert summary["no_bbox_pages"] == [8]
        assert summary["no_bbox_reason"] == {"8": "local_ocr"}

    def test_文本层页无版面_成因是text_layer(self) -> None:
        summary = build_page_quality_summary([_page(9, text=_SPARSE_TEXT, source_method="text")])

        assert summary["no_bbox_pages"] == [9]
        assert summary["no_bbox_reason"] == {"9": "text_layer"}

    def test_云端页有版面_不在清单里(self) -> None:
        summary = build_page_quality_summary(
            [_page(4, source_method="mineru_ocr", layout=_layout(("text", 300)))]
        )

        assert summary["no_bbox_pages"] == []
        assert summary["no_bbox_reason"] == {}

    def test_云端页无版面_成因是no_layout(self) -> None:
        summary = build_page_quality_summary([_page(12, text=_SPARSE_TEXT, source_method="textin_ocr")])

        assert summary["no_bbox_pages"] == [12]
        assert summary["no_bbox_reason"] == {"12": "no_layout"}

    def test_认不出的来源也不硬猜本地还是云端(self) -> None:
        summary = build_page_quality_summary([_page(13, text=_SPARSE_TEXT, source_method="dedupe_copy")])

        assert summary["no_bbox_reason"] == {"13": "no_layout"}

    def test_有版面对象但没有块_成因是empty_layout且仍算没框(self) -> None:
        """empty_layout 的页一样没框，只是原因不同——不能把它排除在清单外。"""
        summary = build_page_quality_summary(
            [_page(5, source_method="mineru_ocr", layout={"blocks": []})]
        )

        assert summary["no_bbox_pages"] == [5]
        assert summary["no_bbox_reason"] == {"5": "empty_layout"}

    def test_空版面对象等同没有版面_成因仍按来源定(self) -> None:
        summary = build_page_quality_summary(
            [_page(10, text=_SPARSE_TEXT, source_method="text", layout={})]
        )

        assert summary["no_bbox_pages"] == [10]
        assert summary["no_bbox_reason"] == {"10": "text_layer"}

    def test_成因码都在固定值域内(self) -> None:
        pages = [
            _page(1, text=_SPARSE_TEXT, source_method="ocr"),
            _page(2, text=_SPARSE_TEXT, source_method="text"),
            _page(3, text=_SPARSE_TEXT, source_method="mineru_ocr"),
            _page(4, source_method="mineru_ocr", layout={"blocks": []}),
        ]

        summary = build_page_quality_summary(pages)

        # 四种成因都能被真实输入触发，且**只**可能是这四种（值域与 NO_BBOX_REASONS 同源）
        assert set(summary["no_bbox_reason"].values()) == set(NO_BBOX_REASONS)


class TestNoInterference:
    def test_分桶与无坐标清单互不影响(self) -> None:
        pages = [
            _page(4, text="宗地图", source_method="mineru_ocr", layout=_layout(("table", 6))),
            _page(5, text=_SPARSE_TEXT, source_method="ocr"),
        ]

        summary = build_page_quality_summary(pages)

        assert summary["graphic_pages"] == [4]
        assert summary["sparse_pages"] == [5]
        assert summary["no_bbox_pages"] == [5]
        assert summary["no_bbox_reason"] == {"5": "local_ocr"}
        assert summary["sources_by_page"] == {"4": "mineru_ocr", "5": "ocr"}

    def test_没有页时三个键照样存在(self) -> None:
        summary = build_page_quality_summary([])

        assert summary["sources_by_page"] == {}
        assert summary["no_bbox_pages"] == []
        assert summary["no_bbox_reason"] == {}

    def test_既有键一个不少(self) -> None:
        summary = build_page_quality_summary([])

        assert set(summary) == {
            "graphic_pages",
            "sparse_pages",
            "blank_pages",
            "ocr_failed_pages",
            "sources_by_page",
            "no_bbox_pages",
            "no_bbox_reason",
            "details",
            "doc_hints",
            "doc_missing",
        }
