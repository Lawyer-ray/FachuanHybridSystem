"""回传件归位的「版本漂移」检测（2026-12-02 真机事故的直接回归）。

## 现场

项目 457 的卷宗里已经是 V2：

```
甲方一：某某某（身份证…）
甲方二：某某市某某塑料制品有限公司
…
本合同正本一式 4 份，甲方持 2 份
```

客户寄回来的盖章件却是**改稿之前**那一版：

```
甲方：某某市某某塑料制品有限公司
…
本合同正本一式 3 份，甲方持 1 份
```

旧行为下这份旧版会被静默落盘：要么被安上卷宗里的版本号（看起来是最新），要么被当成
一份全新文书。**没有报错、没有任何告警**。本文件锁定的是：这种差异必须被识别出来，
并作为「待确认（version_drift）」交给律师。

## 为什么不用 compare_documents

回传件是一本装订在一起的「信封 + 合同 + 监督卡」，页数天生与卷宗里某一份文书不等，
`_package_findings` 的「页数不一致」会先开一条红线盖住真正该报的字段差异。
归位链路按段比对，页数这一维没有意义，所以只跑 `compare_texts`。
"""

from __future__ import annotations

from pathlib import Path

import pytest

docx = pytest.importorskip("docx")

from apps.message_hub.services.returned_scan_service import (
    ReturnedScanService,
    _document_text,
    _newest_same_doc,
    _version_of,
)
from apps.pdf_splitting.services.split.split_models import PageDescriptor

#: 卷宗里那一版（V2）：两个甲方 + 正本 4 份
V2_PARAGRAPHS = [
    "专项法律顾问聘用合同",
    "甲方一：某某某",
    "身份证号码：000000000000000000",
    "甲方二：某某市某某塑料制品有限公司",
    "统一社会信用代码：91440606MAKBK5CQ5D",  # privacy-allow 虚构信用代码
    "乙方：某某律师事务所",
    "本合同正本一式4份，甲方持2份，乙方及乙方律师共持2份，每份具有同等法律效力。",
]

#: 客户盖章寄回的那一版（V1）：只有一个甲方 + 正本 3 份
V1_TEXT = "\n".join(
    [
        "专项法律顾问聘用合同",
        "甲方：某某市某某塑料制品有限公司",
        "统一社会信用代码：91440606MAKBK5CQ5D",  # privacy-allow 虚构信用代码
        "乙方：某某律师事务所",
        "本合同正本一式3份，甲方持1份，乙方及乙方律师共持2份，每份具有同等法律效力。",
    ]
)


def _page(text: str, page_no: int) -> PageDescriptor:
    return PageDescriptor(
        page_no=page_no,
        text=text,
        normalized_text=text,
        head_text=text[:50],
        source_method="ocr",
        ocr_failed=False,
        top_candidates=[],
    )


def _contract_root(tmp_path: Path, *, name: str = "专项合同（某项目）V2_20261201.docx") -> Path:
    """搭一个合同卷宗目录：`1-律师资料/1-合同/<基线文书>`。"""
    contract_dir = tmp_path / "1-律师资料" / "1-合同"
    contract_dir.mkdir(parents=True)
    document = docx.Document()
    for line in V2_PARAGRAPHS:
        document.add_paragraph(line)
    document.save(str(contract_dir / name))
    return tmp_path


class TestBaselineLookup:
    def test_version_parsed_from_file_name(self) -> None:
        assert _version_of("专项合同（某项目）V2_20261201") == 2
        assert _version_of("专项合同（某项目）") == 0

    def test_finds_baseline_by_canonical_doc_type(self, tmp_path: Path) -> None:
        """拆解侧叫「专项法律顾问聘用合同」，卷宗里叫「专项合同」，要是同一身份。"""
        root = _contract_root(tmp_path)
        found = _newest_same_doc(root, "专项法律顾问聘用合同")
        assert found is not None
        assert found.parent.name == "1-合同"

    def test_returns_none_when_folder_has_nothing_comparable(self, tmp_path: Path) -> None:
        (tmp_path / "1-律师资料" / "1-合同").mkdir(parents=True)
        assert _newest_same_doc(tmp_path, "专项法律顾问聘用合同") is None

    def test_picks_the_newest_version(self, tmp_path: Path) -> None:
        contract_dir = tmp_path / "1-律师资料" / "1-合同"
        contract_dir.mkdir(parents=True)
        for suffix in ("V1_20261130.docx", "V3_20261201.docx"):
            document = docx.Document()
            document.add_paragraph("专项合同")
            document.save(str(contract_dir / f"专项合同（某项目）{suffix}"))
        found = _newest_same_doc(tmp_path, "专项合同")
        assert found is not None
        assert "V3_" in found.name


class TestDocumentText:
    def test_reads_docx_paragraphs(self, tmp_path: Path) -> None:
        root = _contract_root(tmp_path)
        baseline = _newest_same_doc(root, "专项合同")
        assert baseline is not None
        text = _document_text(baseline)
        assert "甲方一：某某某" in text
        assert "正本一式4份" in text

    def test_unknown_suffix_returns_empty(self, tmp_path: Path) -> None:
        path = tmp_path / "随便.txt"
        path.write_text("甲方：某某公司", encoding="utf-8")
        assert _document_text(path) == ""


class TestVersionDriftDetection:
    """旧版盖章件必须被拦下来。"""

    def _drift(self, root: Path, pages: list[PageDescriptor], segments: list[dict[str, object]]) -> list[dict]:
        return ReturnedScanService()._version_drift(pages=pages, segments=segments, root=root)

    def test_old_version_is_flagged(self, tmp_path: Path) -> None:
        root = _contract_root(tmp_path)
        pages = [_page(V1_TEXT, 1)]
        segments = [{"order": 0, "page_start": 1, "page_end": 1, "label": "专项法律顾问聘用合同"}]
        findings = self._drift(root, pages, segments)
        assert findings, "旧版盖章件必须被识别出来，否则会被静默当新版落盘"
        assert all(item["label"] == "专项法律顾问聘用合同" for item in findings)
        assert all(item["severity"] in {"red", "yellow"} for item in findings)
        # 差异要能指到具体字段/句子，而不是一句「不一样」
        assert any(item["expected"] or item["actual"] or item["detail"] for item in findings)

    def test_same_version_is_not_flagged(self, tmp_path: Path) -> None:
        root = _contract_root(tmp_path)
        pages = [_page("\n".join(V2_PARAGRAPHS), 1)]
        segments = [{"order": 0, "page_start": 1, "page_end": 1, "label": "专项法律顾问聘用合同"}]
        assert self._drift(root, pages, segments) == []

    def test_no_baseline_is_not_a_finding(self, tmp_path: Path) -> None:
        """卷宗里没有同名文书 → 没测，不是「没改」。"""
        (tmp_path / "1-办案").mkdir(parents=True)
        pages = [_page(V1_TEXT, 1)]
        segments = [{"order": 0, "page_start": 1, "page_end": 1, "label": "专项法律顾问聘用合同"}]
        assert self._drift(tmp_path, pages, segments) == []

    def test_missing_text_is_not_a_finding(self, tmp_path: Path) -> None:
        """基线取不到文本（扫描件 PDF 没文本层）→ 跳过，不当作没有差异。"""
        contract_dir = tmp_path / "1-律师资料" / "1-合同"
        contract_dir.mkdir(parents=True)
        (contract_dir / "专项合同（某项目）V2_20261201.pdf").write_bytes(b"%PDF-1.4 not a real pdf")
        pages = [_page(V1_TEXT, 1)]
        segments = [{"order": 0, "page_start": 1, "page_end": 1, "label": "专项法律顾问聘用合同"}]
        assert self._drift(tmp_path, pages, segments) == []

    def test_out_of_range_segment_pages_do_not_crash(self, tmp_path: Path) -> None:
        root = _contract_root(tmp_path)
        pages = [_page(V1_TEXT, 1)]
        segments = [{"order": 0, "page_start": 5, "page_end": 9, "label": "专项法律顾问聘用合同"}]
        assert self._drift(root, pages, segments) == []


class TestReportTitle:
    """首页那句话必须说清是**哪一种**「等你确认」。

    「认不出案件」与「盖章件是旧版」的处置完全不同：前者去找案件，后者去比对稿子。
    混成一句话，律师就会朝错的方向查。
    """

    def _title(self, **stats: int) -> str:
        from apps.message_hub.services.returned_scan_service import _report_title

        base = {"examined": 1, "filed": 0, "needs_confirm": 0, "skipped": 0, "version_drift": 0, "ambiguous": 0}
        base.update(stats)
        return _report_title(stats=base, pending=stats.get("pending", base["needs_confirm"]))

    def test_version_drift_is_named(self) -> None:
        title = self._title(needs_confirm=1, version_drift=1)
        assert "版本不一致" in title
        assert "认不出" not in title

    def test_ambiguous_is_named(self) -> None:
        title = self._title(needs_confirm=1, ambiguous=1)
        assert "多个候选" in title

    def test_not_found_is_named(self) -> None:
        title = self._title(needs_confirm=2)
        assert "认不出" in title

    def test_mixed_counts_are_all_mentioned(self) -> None:
        title = self._title(needs_confirm=3, version_drift=1, ambiguous=1)
        assert "版本不一致" in title and "多个候选" in title and "认不出" in title

    def test_clean_run_has_no_waiting_wording(self) -> None:
        title = self._title(filed=2)
        assert "等你确认" not in title


class TestNoiseFilters:
    """比对是「Word 基线 vs OCR 回传」，必须挡住排版噪声，否则真差异会被淹掉。"""

    def _f(self, **kwargs: object) -> dict:
        from apps.doc_verify.domain.contracts import AssertionKind, Finding

        base: dict = {"kind": AssertionKind.PARAGRAPH, "code": "X", "title": "少了一句", "expected": "", "actual": ""}
        base.update(kwargs)
        return Finding(**base)  # type: ignore[arg-type]

    def test_whitespace_only_difference_is_trivial(self) -> None:
        from apps.message_hub.services.returned_scan_service import _is_trivial_finding

        assert _is_trivial_finding(self._f(title="改了一句", expected="第 号", actual="第号")) is True
        assert _is_trivial_finding(self._f(title="改了一句", expected="甲方：某某公司", actual="甲方:某某公司")) is True

    def test_real_difference_is_not_trivial(self) -> None:
        from apps.message_hub.services.returned_scan_service import _is_trivial_finding

        assert _is_trivial_finding(self._f(expected="甲方一：某某某", actual="")) is False

    def test_one_sided_field_is_dropped(self) -> None:
        """OCR 没认出日期那行 → 不能报「客户改了日期」。"""
        from apps.doc_verify.domain.contracts import AssertionKind
        from apps.message_hub.services.returned_scan_service import _is_one_sided_field

        date_finding = self._f(kind=AssertionKind.FIELD, title="日期不一致", expected="2026年12月1日", actual="")
        assert _is_one_sided_field(date_finding) is True
        both_sides = self._f(kind=AssertionKind.FIELD, title="金额不一致", expected="1000", actual="100000")
        assert _is_one_sided_field(both_sides) is False
        paragraph = self._f(kind=AssertionKind.PARAGRAPH, title="少了一句", expected="甲方一：某某某")
        assert _is_one_sided_field(paragraph) is False

    def test_missing_lines_rank_before_layout_noise(self) -> None:
        from apps.message_hub.services.returned_scan_service import _finding_rank

        missing_address = {"severity": "yellow", "title": "少了一句", "expected": "地址：某某市某某路1号"}
        missing_phone = {"severity": "yellow", "title": "少了一句", "expected": "电话："}
        changed = {"severity": "yellow", "title": "改了一句", "expected": "某某律师事务所"}
        red = {"severity": "red", "title": "金额不一致", "expected": "1000"}
        ordered = sorted([changed, missing_phone, red, missing_address], key=_finding_rank)
        assert ordered[0] is red
        assert ordered[1] is missing_address
        assert ordered[2] is missing_phone
        assert ordered[3] is changed


class TestVersionDriftHint:
    """首页那一行必须说清「缺的是哪几段」，而不是只说「不一致」。"""

    def _filing(self, findings: list[dict], name: str = "某某律师函项目"):
        from types import SimpleNamespace

        return SimpleNamespace(review_reason="version_drift", case_name=name, version_findings=findings)

    def test_names_target_and_missing_lines(self) -> None:
        from apps.message_hub.services.returned_scan_service import _version_drift_hint

        hint = _version_drift_hint(
            self._filing(
                [
                    {"expected": "身份证号码:000000", "actual": ""},
                    {"expected": "地址:某某市", "actual": ""},
                    {"expected": "电话:", "actual": ""},
                ]
            )
        )
        assert "某某律师函项目" in hint
        assert "身份证号码" in hint and "地址" in hint
        assert "等 1 处" in hint

    def test_without_name_still_readable(self) -> None:
        from apps.message_hub.services.returned_scan_service import _version_drift_hint

        hint = _version_drift_hint(self._filing([{"expected": "甲方一：某某某", "actual": ""}], name=""))
        assert "甲方一" in hint
        assert "《》" not in hint

    def test_without_findings_does_not_lie(self) -> None:
        from apps.message_hub.services.returned_scan_service import _version_drift_hint

        assert "缺" not in _version_drift_hint(self._filing([]))
