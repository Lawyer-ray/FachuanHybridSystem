"""归档落盘服务：目录定位、子目录映射、不覆盖命名、副本分离、核对说明。

假案件目录与命名沿用 `test_scan_archive_naming.py` 的脱敏案例（张某诉某公司买卖合同纠纷一案）。
落盘用 tmp_path 真实目录；「未绑定 / 无权限」走真实 `CaseFolderBinding` 行验证，
绑定服务注入与越界这类纯编排分支用 MagicMock 注入，不碰库。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from apps.cases.models import CaseFolderBinding
from apps.cases.services.material.case_material_archive_service import ArchiveItem, CaseMaterialArchiveService
from apps.cases.services.material.scan_archive_naming import DUPLICATE_SUBDIR
from apps.core.exceptions import ValidationException
from apps.testing.factories import CaseFactory

CASE_NAME = "张某诉某公司买卖合同纠纷一案"
DATE = "20261106"
LITIGATION_SUBDIRS = ["1-起诉状", "2-当事人身份证明", "4-证据目录", "9-其他立案材料"]
#: 单份 PDF 字节（内容不重要，只验证落盘字节与入参一致）
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def _real_pdf(pages: list[str]) -> tuple[bytes, list[list[float]]]:
    """造一份**真能渲染**的 PDF 并算逐页指纹。

    跨运行判重要读卷宗里已落盘的那份文件算指纹，假字节（`PDF`）渲染不出来，
    所以这类用例必须用真 PDF；指纹直接用同一份文件的，比对必然一致。
    """
    import pymupdf

    from apps.pdf_splitting.services.split.page_fingerprint import page_signature

    document = pymupdf.open()
    for text in pages:
        page = document.new_page()
        page.insert_text((60, 72), text, fontsize=14)
    content = document.tobytes()
    signatures = [[float(value) for value in page_signature(page)] for page in document]
    document.close()
    return content, signatures


@pytest.fixture
def svc() -> CaseMaterialArchiveService:
    return CaseMaterialArchiveService()


def _litigation_dir(tmp_path: Path, subdirs: list[str] | None = None) -> Path:
    """假案件目录：`<tmp>/3-一审/1-立案材料/{子目录…}`（不多建任何层级）。"""
    material = tmp_path / "3-一审" / "1-立案材料"
    material.mkdir(parents=True)
    for name in LITIGATION_SUBDIRS if subdirs is None else subdirs:
        (material / name).mkdir()
    return material


def _bound_case(tmp_path: Path, subdirs: list[str] | None = None) -> tuple[Path, int]:
    """建假案件目录 + 真实绑定行，返回（立案材料目录, case_id）。"""
    material = _litigation_dir(tmp_path, subdirs)
    case = CaseFactory(name=CASE_NAME)
    CaseFolderBinding.objects.create(case=case, folder_path=str(tmp_path))
    return material, case.id


def _lawyer_zone(tmp_path: Path, *, with_contract_subdir: bool = True) -> Path:
    """律师资料区：`<tmp>/1-律师资料/{1-合同,…}`（案件根下一层，模板固定名）。"""
    zone = tmp_path / "1-律师资料"
    zone.mkdir(parents=True)
    for name in ["1-合同", "2-补充协议", "3-发票"] if with_contract_subdir else ["3-发票"]:
        (zone / name).mkdir()
    return zone


def _lawyer_contract() -> ArchiveItem:
    return ArchiveItem(doc_type="诉讼_仲裁_案件专项代理合同", material_type="诉讼_仲裁_案件专项代理合同", content=PDF)


def _complaint(content: bytes = PDF, **kwargs) -> ArchiveItem:
    return ArchiveItem(doc_type="传统起诉状", material_type="complaint", content=content, **kwargs)


@pytest.mark.django_db
class TestArchivePlacement:
    def test_follows_existing_draft_ordinal_and_version(self, svc, tmp_path):
        """同目录已有 V4 草稿 → 扫描件沿用 1- 与 V4，不是 V1/V5。"""
        material, case_id = _bound_case(tmp_path)
        complaint_dir = material / "1-起诉状"
        (complaint_dir / f"1-传统起诉状（{CASE_NAME}）V4_20261106.docx").write_bytes(b"draft")

        result = svc.archive(case_id=case_id, items=[_complaint()], date=DATE, perm_open_access=True)

        assert len(result.written) == 1
        archived = result.written[0]
        assert archived.filename == f"1-传统起诉状（{CASE_NAME}）V4_20261106.pdf"
        assert archived.subdir == "3-一审/1-立案材料/1-起诉状"
        assert archived.is_duplicate is False
        assert archived.absolute_path == str(complaint_dir / archived.filename)
        assert Path(archived.absolute_path).read_bytes() == PDF
        assert result.root == str(tmp_path.resolve())
        assert (result.skipped, result.duplicates) == ([], [])

    def test_three_identical_copies_keep_only_the_primary_by_default(self, svc, tmp_path):
        """一案三份：**缺省只留一份**（律师口径：重复的材料只拿 1 份就好）。

        不落盘的副本不能静默消失：仍上报在 duplicates 里，并进核对说明的「未归档条目」。
        """
        material, case_id = _bound_case(tmp_path)
        complaint_dir = material / "1-起诉状"
        items = [
            _complaint(page_signatures=[[0.30, 0.70, 0.30, 0.70]]),
            _complaint(page_signatures=[[0.30, 0.70, 0.30, 0.71]]),
            _complaint(page_signatures=[[0.29, 0.70, 0.30, 0.70]]),
        ]

        result = svc.archive(case_id=case_id, items=items, date=DATE, perm_open_access=True)

        assert len(result.written) == 1
        assert result.written[0].is_duplicate is False
        assert result.duplicates == [["传统起诉状", "传统起诉状", "传统起诉状"]]
        assert [entry["reason"] for entry in result.skipped] == [
            "重复件（第2份），与正本同一份材料，未写入",
            "重复件（第3份），与正本同一份材料，未写入",
        ]
        assert list(complaint_dir.glob("*.pdf")) == [complaint_dir / result.written[0].filename]
        assert not (complaint_dir / DUPLICATE_SUBDIR).exists()
        notice = (material / "00-拆分与核对说明.md").read_text(encoding="utf-8")
        assert "## 未归档条目" in notice and "重复件（第3份）" in notice

    def test_three_identical_copies_split_primary_and_duplicates(self, svc, tmp_path):
        """显式要副本时（write_duplicates=True）：组内第一份进主目录，第 2、3 份进「其余副本」。"""
        material, case_id = _bound_case(tmp_path)
        complaint_dir = material / "1-起诉状"
        # 三份打印件的签章位置/噪点不同，平均差在阈值内 → 应判为同一份文书的重复件
        items = [
            _complaint(page_signatures=[[0.30, 0.70, 0.30, 0.70]]),
            _complaint(page_signatures=[[0.30, 0.70, 0.30, 0.71]]),
            _complaint(page_signatures=[[0.29, 0.70, 0.30, 0.70]]),
        ]

        result = svc.archive(case_id=case_id, items=items, date=DATE, perm_open_access=True, write_duplicates=True)

        base = f"1-传统起诉状（{CASE_NAME}）V1_20261106"
        assert [f.filename for f in result.written] == [f"{base}.pdf", f"{base}（第2份）.pdf", f"{base}（第3份）.pdf"]
        assert [f.is_duplicate for f in result.written] == [False, True, True]
        assert result.written[0].subdir == "3-一审/1-立案材料/1-起诉状"
        assert result.written[1].subdir == f"3-一审/1-立案材料/1-起诉状/{DUPLICATE_SUBDIR}"
        assert (complaint_dir / f"{base}.pdf").read_bytes() == PDF
        assert (complaint_dir / DUPLICATE_SUBDIR / f"{base}（第3份）.pdf").read_bytes() == PDF
        assert result.duplicates == [["传统起诉状", "传统起诉状", "传统起诉状"]]

    def test_write_duplicates_false_keeps_primary_and_still_reports(self, svc, tmp_path):
        """副本不落盘，但仍上报在 duplicates 里，且不创建副本目录。"""
        material, case_id = _bound_case(tmp_path)
        complaint_dir = material / "1-起诉状"
        items = [
            _complaint(page_signatures=[[0.30, 0.70, 0.30, 0.70]]),
            _complaint(page_signatures=[[0.30, 0.70, 0.30, 0.71]]),
        ]

        result = svc.archive(
            case_id=case_id,
            items=items,
            date=DATE,
            perm_open_access=True,
            write_duplicates=False,
        )

        assert [f.is_duplicate for f in result.written] == [False]
        assert result.duplicates == [["传统起诉状", "传统起诉状"]]
        # 「少写了一份」必须能看见：进 skipped 与核对说明，不静默丢
        assert [entry["reason"] for entry in result.skipped] == ["重复件（第2份），与正本同一份材料，未写入"]
        assert not (complaint_dir / DUPLICATE_SUBDIR).exists()

    def test_same_document_already_in_volume_is_not_written_again(self, svc, tmp_path):
        """跨运行判重：一式三份常常是三封邮件、三个归档任务，第二被看到时卷宗里已有一份。

        再写一遍就是卷宗里出现 `…合同.pdf` 与 `…合同_2.pdf`（真实卷宗里就是这样）。
        """
        material, case_id = _bound_case(tmp_path)
        content, signatures = _real_pdf(["CONTRACT page one", "CONTRACT page two"])
        first = ArchiveItem(
            doc_type="传统起诉状",
            material_type="complaint",
            content=content,
            page_signatures=signatures,
        )
        svc.archive(case_id=case_id, items=[first], date=DATE, perm_open_access=True)
        written_first = list((material / "1-起诉状").glob("*.pdf"))

        # 第二封邮件：同一份材料（另一次扫描，指纹细微不同），另起一次归档调用
        second = ArchiveItem(
            doc_type="传统起诉状",
            material_type="complaint",
            content=content,
            page_signatures=signatures,
        )
        result = CaseMaterialArchiveService().archive(
            case_id=case_id, items=[second], date="20261201", perm_open_access=True
        )

        assert result.written == []
        assert "是同一份材料" in result.skipped[0]["reason"]
        # 卷宗里的文件没有多出来（只是旧的那一份）
        assert list((material / "1-起诉状").glob("*.pdf")) == written_first

    def test_same_name_but_different_content_is_written(self, svc, tmp_path):
        """同名但内容不同（另一次修改稿）照常写：判重看的是逐页比对，不是名字。"""
        material, case_id = _bound_case(tmp_path)
        content_a, sig_a = _real_pdf(["CONTRACT page one"])
        svc.archive(
            case_id=case_id,
            items=[
                ArchiveItem(
                    doc_type="传统起诉状",
                    material_type="complaint",
                    content=content_a,
                    page_signatures=sig_a,
                )
            ],
            date=DATE,
            perm_open_access=True,
        )

        # 内容确实不同：整页不同的正文（同一行位置写一行字的两页在 8×8 块口径下会很像，
        # 那属于判据的已知边界，不是这个用例要证的事）
        content_b, sig_b = _real_pdf(["COMPLETELY DIFFERENT document 12345", "line two", "line three", "line four"])
        result = svc.archive(
            case_id=case_id,
            items=[
                ArchiveItem(
                    doc_type="传统起诉状",
                    material_type="complaint",
                    content=content_b,
                    page_signatures=sig_b,
                )
            ],
            date=DATE,
            perm_open_access=True,
        )

        assert len(result.written) == 1
        assert result.written[0].filename.endswith("_2.pdf")

    def test_write_duplicates_true_skips_the_cross_run_check(self, svc, tmp_path):
        """律师明确要留多份时（write_duplicates=True）不做跨运行判重。"""
        material, case_id = _bound_case(tmp_path)
        content, signatures = _real_pdf(["CONTRACT page one"])
        item = lambda: ArchiveItem(  # noqa: E731 - 用例内联构造，保持断言集中
            doc_type="传统起诉状",
            material_type="complaint",
            content=content,
            page_signatures=signatures,
        )
        svc.archive(case_id=case_id, items=[item()], date=DATE, perm_open_access=True, write_duplicates=True)

        result = svc.archive(case_id=case_id, items=[item()], date=DATE, perm_open_access=True, write_duplicates=True)

        assert len(result.written) == 1

    def test_items_without_signature_are_all_primary(self, svc, tmp_path):
        """没有页指纹一律当正本：第二份不覆盖第一份，只追加 _2。"""
        material, case_id = _bound_case(tmp_path)
        complaint_dir = material / "1-起诉状"

        result = svc.archive(case_id=case_id, items=[_complaint(), _complaint()], date=DATE, perm_open_access=True)

        base = f"1-传统起诉状（{CASE_NAME}）V1_20261106"
        assert [f.filename for f in result.written] == [f"{base}.pdf", f"{base}_2.pdf"]
        assert [f.is_duplicate for f in result.written] == [False, False]
        assert result.duplicates == []
        assert not (complaint_dir / DUPLICATE_SUBDIR).exists()

    def test_existing_target_file_is_not_overwritten(self, svc, tmp_path):
        """目标文件已存在 → 追加 _2，既有文件一个字节都不动。"""
        material, case_id = _bound_case(tmp_path)
        complaint_dir = material / "1-起诉状"
        existing = complaint_dir / f"1-传统起诉状（{CASE_NAME}）V1_20261106.pdf"
        existing.write_bytes(b"kept")

        result = svc.archive(case_id=case_id, items=[_complaint()], date=DATE, perm_open_access=True)

        assert result.written[0].filename == f"1-传统起诉状（{CASE_NAME}）V1_20261106_2.pdf"
        assert existing.read_bytes() == b"kept"
        assert (complaint_dir / result.written[0].filename).read_bytes() == PDF

    def test_item_subdir_wins_over_material_type(self, svc, tmp_path):
        _, case_id = _bound_case(tmp_path)
        item = ArchiveItem(doc_type="证据清单", material_type="complaint", content=PDF, subdir="4-证据目录")

        result = svc.archive(case_id=case_id, items=[item], date=DATE, perm_open_access=True)

        assert result.written[0].subdir == "3-一审/1-立案材料/4-证据目录"
        assert result.written[0].filename == f"1-证据清单（{CASE_NAME}）V1_20261106.pdf"

    def test_unknown_material_type_falls_back_to_other_materials(self, svc, tmp_path):
        _, case_id = _bound_case(tmp_path)
        item = ArchiveItem(doc_type="情况说明", material_type="mystery_doc", content=PDF)

        result = svc.archive(case_id=case_id, items=[item], date=DATE, perm_open_access=True)

        assert result.written[0].subdir == "3-一审/1-立案材料/9-其他立案材料"

    def test_without_matching_subdir_is_skipped(self, svc, tmp_path):
        """子目录都在但一个都不匹配（也没有「其他」）→ 记 skipped，不硬塞进别处。"""
        material, case_id = _bound_case(tmp_path, subdirs=["1-起诉状"])
        item = ArchiveItem(doc_type="财产保全申请书", material_type="mystery_doc", content=PDF)

        result = svc.archive(case_id=case_id, items=[item], date=DATE, perm_open_access=True)

        assert result.written == []
        assert result.skipped[0]["doc_type"] == "财产保全申请书"
        assert "未找到匹配的子目录" in result.skipped[0]["reason"]
        assert list(material.rglob("*.pdf")) == []

    def test_flat_material_dir_gets_the_file_directly(self, svc, tmp_path):
        """立案材料目录下没有子目录（模板未建层级）→ 直接落在它本身。"""
        material, case_id = _bound_case(tmp_path, subdirs=[])

        result = svc.archive(case_id=case_id, items=[_complaint()], date=DATE, perm_open_access=True)

        assert result.written[0].subdir == "3-一审/1-立案材料"
        assert (material / result.written[0].filename).read_bytes() == PDF

    def test_empty_content_is_skipped(self, svc, tmp_path):
        material, case_id = _bound_case(tmp_path)

        result = svc.archive(case_id=case_id, items=[_complaint(content=b"")], date=DATE, perm_open_access=True)

        assert result.written == []
        assert result.skipped == [{"doc_type": "传统起诉状", "reason": "内容为空"}]
        assert list(material.rglob("*.pdf")) == []

    def test_subdir_escaping_the_material_dir_is_skipped(self, svc, tmp_path):
        material, case_id = _bound_case(tmp_path)
        item = ArchiveItem(doc_type="传统起诉状", material_type="complaint", content=PDF, subdir="../逃逸")

        result = svc.archive(case_id=case_id, items=[item], date=DATE, perm_open_access=True)

        assert result.written == []
        assert "子目录越界" in result.skipped[0]["reason"]
        assert not (material.parent / "逃逸").exists()

    def test_shallow_litigation_dir_wins(self, svc, tmp_path):
        """绑定根下另一条更深的分支也叫「立案材料」时，取层级更浅的那个。"""
        deeper = tmp_path / "9-历史" / "2026" / "立案材料"
        deeper.mkdir(parents=True)
        material, case_id = _bound_case(tmp_path)

        result = svc.archive(case_id=case_id, items=[_complaint()], date=DATE, perm_open_access=True)

        assert result.written[0].subdir == "3-一审/1-立案材料/1-起诉状"
        assert (material / "1-起诉状" / result.written[0].filename).exists()
        assert list(deeper.rglob("*.pdf")) == []

    def test_unbound_case_raises_validation_error(self, svc, tmp_path):
        case = CaseFactory(name=CASE_NAME)

        with pytest.raises(ValidationException, match="案件未绑定文件夹"):
            svc.archive(case_id=case.id, items=[_complaint()], date=DATE, perm_open_access=True)

    def test_missing_folder_raises_instead_of_creating_tree(self, svc, tmp_path):
        """绑定目录已被删除 → 报错，不替用户把整棵案件目录树建出来。"""
        case = CaseFactory(name=CASE_NAME)
        gone = tmp_path / "已删除的案件目录"
        CaseFolderBinding.objects.create(case=case, folder_path=str(gone))

        with pytest.raises(ValidationException, match="案件文件夹不可访问"):
            svc.archive(case_id=case.id, items=[_complaint()], date=DATE, perm_open_access=True)

        assert not gone.exists()


@pytest.mark.django_db
class TestJunkPages:
    """信封 / 包装袋 / 空白页不是材料：不落盘，但要出现在核对说明的「未归档条目」里。"""

    def test_junk_items_are_not_written(self, svc, tmp_path):
        material, case_id = _bound_case(tmp_path)
        junk = [
            ArchiveItem(doc_type="信封", material_type="信封", content=PDF),
            ArchiveItem(doc_type="包装袋_快递袋", material_type="包装袋_快递袋", content=PDF),
            ArchiveItem(doc_type="空白页_未取到文字", material_type="空白页_未取到文字", content=PDF),
        ]

        result = svc.archive(case_id=case_id, items=junk, date=DATE, perm_open_access=True)

        assert result.written == []
        assert [entry["doc_type"] for entry in result.skipped] == ["信封", "包装袋_快递袋", "空白页_未取到文字"]
        assert all("废页" in entry["reason"] for entry in result.skipped)
        assert list(material.rglob("*.pdf")) == []
        assert "## 未归档条目" in (material / "00-拆分与核对说明.md").read_text(encoding="utf-8")

    def test_real_material_in_the_same_batch_still_written(self, svc, tmp_path):
        """废页跳过不能牵连同批的真材料（实测那批里还有监督卡与代理合同）。"""
        _, case_id = _bound_case(tmp_path)
        items = [ArchiveItem(doc_type="信封", material_type="信封", content=PDF), _complaint()]

        result = svc.archive(case_id=case_id, items=items, date=DATE, perm_open_access=True)

        assert len(result.written) == 1
        assert "传统起诉状" in result.written[0].filename
        assert [entry["doc_type"] for entry in result.skipped] == ["信封"]


@pytest.mark.django_db
class TestLawyerZone:
    """委托代理合同 / 风险告知书 / 监督卡 → `<案件根>/1-律师资料/1-合同`，不进立案材料。"""

    def test_contract_goes_to_lawyer_contract_dir(self, svc, tmp_path):
        material, case_id = _bound_case(tmp_path)
        zone = _lawyer_zone(tmp_path)

        result = svc.archive(case_id=case_id, items=[_lawyer_contract()], date=DATE, perm_open_access=True)

        assert result.written[0].subdir == "1-律师资料/1-合同"
        assert (zone / "1-合同" / result.written[0].filename).read_bytes() == PDF
        assert list(material.rglob("*.pdf")) == []

    def test_notice_follows_a_batch_that_landed_entirely_outside(self, svc, tmp_path):
        """整批都在律师资料 → 核对说明也写进那个目录，否则律师核对时看不到它。"""
        material, case_id = _bound_case(tmp_path)
        zone = _lawyer_zone(tmp_path)

        result = svc.archive(case_id=case_id, items=[_lawyer_contract()], date=DATE, perm_open_access=True)

        assert result.notice_path == str(zone / "1-合同" / "00-拆分与核对说明.md")
        assert not (material / "00-拆分与核对说明.md").exists()

    def test_mixed_batch_keeps_notice_in_material_dir(self, svc, tmp_path):
        """两边都有 → 仍只写一份在立案材料，不在案件根与律师资料里各流失一份。"""
        material, case_id = _bound_case(tmp_path)
        _lawyer_zone(tmp_path)

        result = svc.archive(
            case_id=case_id, items=[_lawyer_contract(), _complaint()], date=DATE, perm_open_access=True
        )

        assert result.notice_path == str(material / "00-拆分与核对说明.md")
        assert {item.subdir for item in result.written} == {"1-律师资料/1-合同", "3-一审/1-立案材料/1-起诉状"}

    def test_missing_lawyer_zone_is_skipped_not_dumped_into_filing_materials(self, svc, tmp_path):
        """没有律师资料区 → 跳过并给原因；绝不默默塞进 9-其他立案材料（这正是要修的错）。"""
        material, case_id = _bound_case(tmp_path)

        result = svc.archive(case_id=case_id, items=[_lawyer_contract()], date=DATE, perm_open_access=True)

        assert result.written == []
        assert "律师资料" in result.skipped[0]["reason"]
        assert list(material.rglob("*.pdf")) == []

    def test_missing_contract_subdir_is_created(self, svc, tmp_path):
        zone = _lawyer_zone(tmp_path, with_contract_subdir=False)
        _, case_id = _bound_case(tmp_path)

        result = svc.archive(case_id=case_id, items=[_lawyer_contract()], date=DATE, perm_open_access=True)

        assert result.written[0].subdir == "1-律师资料/1-合同"
        assert (zone / "1-合同" / result.written[0].filename).exists()

    def test_binding_root_at_stage_dir_finds_lawyer_zone_one_level_up(self, svc, tmp_path):
        """真实卷宗形状：绑定根是**阶段目录** `…/案名/3-一审`，`1-律师资料` 在案名下一层。

        按「绑定根下一层」找律师资料区会一律落空，律师资料类材料就全被判
        「未找到律师资料目录，未归档」——实测本案第一次重跑就是这么失败的。
        """
        case_root = tmp_path / "案名"
        (case_root / "1-律师资料" / "1-合同").mkdir(parents=True)
        material = case_root / "3-一审" / "1-立案材料"
        material.mkdir(parents=True)
        for name in LITIGATION_SUBDIRS:
            (material / name).mkdir()
        case = CaseFactory(name=CASE_NAME)
        CaseFolderBinding.objects.create(case=case, folder_path=str(case_root / "3-一审"))

        result = svc.archive(case_id=case.id, items=[_lawyer_contract()], date=DATE, perm_open_access=True)

        assert result.written[0].subdir == "1-律师资料/1-合同"
        # 核对说明也跟着进那个目录（整批都在立案材料之外）
        assert result.notice_path == str(case_root / "1-律师资料" / "1-合同" / "00-拆分与核对说明.md")
        assert list(material.rglob("*.pdf")) == []

    def test_reuses_existing_contract_name_ordinal_and_version(self, svc, tmp_path):
        """卷宗里已有 `1-民商事合同（案名）V2_…docx`，扫进来的签章件要沿用它的名字/序号/版本。

        真实事故：律所合同模板叫《民商事合同》，拆解侧按合同抬头写成
        「诉讼_仲裁_案件专项代理合同及民事诉讼风险告知书」，于是被当成一份**新文书**，
        命名成 `2-诉讼_仲裁_…V1_20261201.pdf`——序号、版本、文书名三样全错。
        """
        _lawyer_zone(tmp_path)
        _, case_id = _bound_case(tmp_path)
        contract_dir = tmp_path / "1-律师资料" / "1-合同"
        (contract_dir / f"1-民商事合同（{CASE_NAME}）V2_20261130.docx").write_bytes(b"draft")

        item = ArchiveItem(
            doc_type="诉讼_仲裁_案件专项代理合同及民事诉讼风险告知书",
            material_type="诉讼_仲裁_案件专项代理合同及民事诉讼风险告知书",
            content=PDF,
        )
        result = svc.archive(case_id=case_id, items=[item], date="20261201", perm_open_access=True)

        assert result.written[0].filename == f"1-民商事合同（{CASE_NAME}）V2_20261130.pdf"
        assert result.written[0].subdir == "1-律师资料/1-合同"
        # 草稿一个字节都不许动
        assert (contract_dir / f"1-民商事合同（{CASE_NAME}）V2_20261130.docx").read_bytes() == b"draft"

    def test_authorization_letter_stays_in_filing_materials(self, svc, tmp_path):
        """授权委托书 / 所函 的 segment_type 也是「委托材料」，不能被律师资料规则抢走。"""
        _lawyer_zone(tmp_path)
        _, case_id = _bound_case(tmp_path, subdirs=["1-起诉状", "3-委托材料", "9-其他立案材料"])
        items = [
            ArchiveItem(doc_type="授权委托书", material_type="authorization_materials", content=PDF),
            ArchiveItem(doc_type="所函", material_type="authorization_materials", content=PDF),
        ]

        result = svc.archive(case_id=case_id, items=items, date=DATE, perm_open_access=True)

        assert [item.subdir for item in result.written] == ["3-一审/1-立案材料/3-委托材料"] * 2


@pytest.mark.django_db
class TestNotice:
    def test_notice_lists_written_files(self, svc, tmp_path):
        material, case_id = _bound_case(tmp_path)

        result = svc.archive(case_id=case_id, items=[_complaint()], date=DATE, perm_open_access=True)

        notice = material / "00-拆分与核对说明.md"
        assert result.notice_path == str(notice)
        text = notice.read_text(encoding="utf-8")
        assert "本文件由系统自动生成" in text
        assert "| 序号 | 文书名 | 目标子目录 | 文件名 | 字节数 | 是否副本 |" in text
        assert (
            f"| 1 | 传统起诉状 | 3-一审/1-立案材料/1-起诉状 | {result.written[0].filename} | {len(PDF)} | 否 |" in text
        )

    def test_notice_lists_skipped_items(self, svc, tmp_path):
        material, case_id = _bound_case(tmp_path, subdirs=["1-起诉状"])
        item = ArchiveItem(doc_type="财产保全申请书", material_type="mystery_doc", content=PDF)

        svc.archive(case_id=case_id, items=[item], date=DATE, perm_open_access=True)

        text = (material / "00-拆分与核对说明.md").read_text(encoding="utf-8")
        assert "## 未归档条目" in text
        assert "财产保全申请书" in text

    def test_write_notice_false_writes_nothing(self, svc, tmp_path):
        material, case_id = _bound_case(tmp_path)

        result = svc.archive(
            case_id=case_id, items=[_complaint()], date=DATE, perm_open_access=True, write_notice=False
        )

        assert result.notice_path is None
        assert not (material / "00-拆分与核对说明.md").exists()


class TestBindingServiceInjection:
    def test_missing_binding_raises_and_access_args_are_forwarded(self):
        """绑定服务返回 None → 抛 ValidationException；权限口径原样交给绑定服务。"""
        binding_service = MagicMock()
        binding_service.get_binding.return_value = None
        svc = CaseMaterialArchiveService(binding_service=binding_service)

        with pytest.raises(ValidationException, match="案件未绑定文件夹"):
            svc.archive(case_id=7, items=[_complaint()], date=DATE, perm_open_access=True)

        binding_service.get_binding.assert_called_once_with(7, user=None, org_access=None, perm_open_access=True)
