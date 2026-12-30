"""oa_filing 立案合同附件：上传契约解析 / 表单注入 / 来源解析 / 暂存 单元测试。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_MODULE = "apps.oa_filing.services.filing_attachment_service"


# ── LegalUp 上传响应解析 ───────────────────────────────────────────


class TestParseLegalupResponse:
    def _parse(self, text: str, filename: str = "合同.pdf"):
        from apps.oa_filing.services.oa_scripts.jtn.filing.http_filing import parse_legalup_response

        return parse_legalup_response(text, filename=filename)

    def test_success(self):
        result = self._parse('{"state":"SUCCESS","url":"/legalup/projectfiles/2026/a.pdf","original":"合同.pdf"}')
        assert result == {"original": "合同.pdf", "url": "/legalup/projectfiles/2026/a.pdf"}

    def test_original_missing_falls_back_to_filename(self):
        result = self._parse('{"state":"SUCCESS","url":"/u/a.pdf"}', filename="合同V2.pdf")
        assert result["original"] == "合同V2.pdf"

    def test_state_failure_raises(self):
        with pytest.raises(RuntimeError, match="state=ERROR"):
            self._parse('{"state":"ERROR"}')

    def test_missing_url_raises(self):
        with pytest.raises(RuntimeError, match="上传失败"):
            self._parse('{"state":"SUCCESS"}')

    def test_non_json_raises(self):
        with pytest.raises(RuntimeError, match="非 JSON"):
            self._parse("<html>error</html>")


# ── 隐藏域注入 ─────────────────────────────────────────────────────


class TestApplyAttachmentPayload:
    def test_injects_paired_hidden_fields(self):
        from apps.oa_filing.services.oa_scripts.jtn.filing.http_filing import apply_attachment_payload

        payload: dict[str, str] = {}
        uploads = [
            {"original": "合同.pdf", "url": "/u/1.pdf"},
            {"original": "合同.docx", "url": "/u/2.docx"},
        ]
        apply_attachment_payload(payload, uploads)
        name_fields = {k: v for k, v in payload.items() if k.startswith("filenamecontract_")}
        url_fields = {k: v for k, v in payload.items() if k.startswith("fileurlcontract_")}
        assert len(name_fields) == 2 and len(url_fields) == 2
        # 字段名前缀后的 guid 一一对应
        assert {k.removeprefix("filenamecontract_") for k in name_fields} == {
            k.removeprefix("fileurlcontract_") for k in url_fields
        }
        assert set(name_fields.values()) == {"合同.pdf", "合同.docx"}
        assert set(url_fields.values()) == {"/u/1.pdf", "/u/2.docx"}


# ── 上传 URL 构建 ──────────────────────────────────────────────────


class TestLegalupUploadUrl:
    def test_contains_required_params(self):
        from apps.oa_filing.services.oa_scripts.jtn.filing.http_filing import legalup_upload_url

        url = legalup_upload_url()
        assert "LegalUp.ashx" in url
        for param in ("action=uploadfile", "path=projectfiles", "encode=utf-8"):
            assert param in url


# ── 文件挑选：pdf 优先 / 同名多版本最新 ────────────────────────────


class TestPickLatestContractFile:
    def _make(self, path: str, mtime: float):
        return {"path": Path(path), "mtime": mtime, "stem_key": Path(path).stem.lower()}

    def test_empty_returns_none(self):
        from apps.oa_filing.services.filing_attachment_service import _pick_latest_contract_file

        assert _pick_latest_contract_file([]) is None

    def test_pdf_wins_over_newer_docx(self):
        from apps.oa_filing.services.filing_attachment_service import _pick_latest_contract_file

        candidates = [self._make("/tmp/合同.pdf", mtime=100.0), self._make("/tmp/其他合同.docx", mtime=999.0)]
        winner = _pick_latest_contract_file(candidates)
        assert winner["path"].name == "合同.pdf"

    def test_same_stem_latest_mtime_wins(self):
        from apps.oa_filing.services.filing_attachment_service import _pick_latest_contract_file

        candidates = [
            {**self._make("/tmp/合同 V1.pdf", mtime=100.0), "stem_key": "合同 v1"},
            {**self._make("/tmp/合同 V1.pdf", mtime=200.0), "stem_key": "合同 v1"},
        ]
        assert _pick_latest_contract_file(candidates)["mtime"] == 200.0

    def test_among_pdfs_latest_wins(self):
        from apps.oa_filing.services.filing_attachment_service import _pick_latest_contract_file

        candidates = [self._make("/tmp/a.pdf", mtime=100.0), self._make("/tmp/b.pdf", mtime=300.0)]
        assert _pick_latest_contract_file(candidates)["path"].name == "b.pdf"


# ── 合同正本判定（真实分类器） ─────────────────────────────────────


class TestIsContractOriginal:
    def _is(self, filename: str, source_path: str) -> bool:
        from apps.oa_filing.services.filing_attachment_service import _is_contract_original

        return _is_contract_original(filename, source_path)

    def test_contract_in_contract_folder(self):
        # 373 真实形态：文件名内嵌案由「借款合同纠纷」，但位于 1-合同 文件夹段
        assert self._is(
            "1-民商事合同（某某公司借款合同纠纷一案）V1_20261009.docx",
            "/tmp/root/1-律师资料/1-合同/1-民商事合同（某某公司借款合同纠纷一案）V1_20261009.docx",
        )

    def test_license_in_case_name_folder_excluded(self):
        # 373 实测 bug 回归：案由目录名含"合同"，整路径子串匹配曾把执业证误判进合同区
        assert not self._is(
            "黄崧_执业证.pdf",
            "/tmp/root/2026.10.09-[民商事]某某公司借款合同纠纷一案/3-执行/1-立案材料/3-委托材料/黄崧_执业证.pdf",
        )

    def test_non_contract_document_in_case_name_folder_excluded(self):
        assert not self._is(
            "6-通过媒体公布不履行义务信息的申请书（某某买卖合同纠纷一案）V1.docx",
            "/tmp/root/2026.10.09-[民商事]某某买卖合同纠纷一案/3-执行/1-立案材料/4-限制性措施/6-申请书.docx",
        )

    def test_plain_contract_filename_in_contract_folder(self):
        assert self._is("专项法律事务服务合同（张三）_20260424盖章.pdf", "/tmp/root/1-合同/xxx.pdf")

    def test_payment_note_in_contract_folder_excluded(self):
        # 342 真实形态：代付款情况说明躺在 1-合同 下，但文件名无 合同/协议
        assert not self._is("代付款情况说明(某案件)V2_20260623.pdf", "/tmp/root/1-合同/代付款情况说明.pdf")

    def test_invoice_in_contract_folder_excluded(self):
        assert not self._is("发票（张三）_20260424开具.pdf", "/tmp/root/1-合同/发票.pdf")

    def test_strong_keyword_outside_zone_accepted(self):
        assert self._is("委托合同.pdf", "/tmp/root/委托合同.pdf")

    def test_weak_keyword_outside_zone_rejected(self):
        assert not self._is("扫描合同.pdf", "/tmp/root/2026.09.01-某某合同纠纷一案/扫描合同.pdf")

    def test_case_name_filename_outside_zone_rejected(self):
        assert not self._is("民事起诉状（借款合同纠纷一案）.pdf", "/tmp/root/3-执行/民事起诉状.pdf")

    def test_client_material_contract_zone_excluded(self):
        # 445 真实 bug：客户资料下的「02-合同协议」放的是案件标的的合同
        # （采购框架协议/保密协议），不是律所与委托人签的委托代理合同。
        # 修复前它因「合同区 + 文件名含协议」被判为正本并抢走立案附件。
        assert not self._is(
            "01-采购框架协议（含采购供货协议+廉洁自律协议）24.11.18.pdf",
            "/root/2-客户资料/2026.11.02-第一次收到的材料/02-合同协议/01-采购框架协议24.11.18.pdf",
        )

    def test_client_material_zone_excluded_even_with_strong_keyword(self):
        # 客户资料下即使文件名命中强关键词（如「框架合同」）也不算正本
        assert not self._is(
            "框架合同.pdf",
            "/root/2-客户资料/一批/02-合同协议/框架合同.pdf",
        )

    def test_firm_retainer_still_accepted(self):
        # 修复后律所自己的委托代理合同仍必须被识别（真实 445 路径）
        assert self._is(
            "1-民商事合同（张某诉某公司买卖合同纠纷）V2_20261103.docx",
            "/root/1-律师资料/1-合同/1-民商事合同（张某诉某公司买卖合同纠纷）V2.docx",
        )


class TestRetainerRanking:
    """445 根因：旧排序把 pdf 当第一优先级，客户送来的标的合同 .pdf
    会盖过律所自己的委托代理合同 .docx。"""

    @staticmethod
    def _make(path: str, mtime: float) -> dict:
        from pathlib import Path

        return {"path": Path(path), "mtime": mtime, "stem_key": Path(path).stem.lower()}

    def test_retainer_docx_beats_client_pdf(self):
        from apps.oa_filing.services.filing_attachment_service import _pick_latest_contract_file

        retainer = self._make("/root/1-律师资料/1-合同/1-民商事合同（某案）V2.docx", mtime=100.0)
        client_pdf = self._make("/root/2-客户资料/一批/02-合同协议/01-采购框架协议.pdf", mtime=999.0)
        assert _pick_latest_contract_file([client_pdf, retainer])["path"].name == retainer["path"].name

    def test_retainer_wins_even_when_pdf_is_newer(self):
        from apps.oa_filing.services.filing_attachment_service import _pick_latest_contract_file

        retainer = self._make("/root/1-律师资料/1-合同/委托代理合同.pdf", mtime=100.0)
        other_pdf = self._make("/root/1-律师资料/1-合同/质量保证协议书.pdf", mtime=999.0)
        assert _pick_latest_contract_file([other_pdf, retainer])["path"].name == "委托代理合同.pdf"

    def test_pdf_priority_kept_when_no_retainer_keyword(self):
        # 无委托类关键词时保留原有 pdf 优先语义（不让修复改变通用行为）
        from apps.oa_filing.services.filing_attachment_service import _pick_latest_contract_file

        candidates = [self._make("/tmp/合同.pdf", 100.0), self._make("/tmp/其他合同.docx", 999.0)]
        assert _pick_latest_contract_file(candidates)["path"].name == "合同.pdf"


# ── 本地文件夹收集（临时目录） ─────────────────────────────────────


class TestCollectLocalContractFiles:
    def test_collects_only_contract_files(self, tmp_path):
        from apps.oa_filing.services.filing_attachment_service import _collect_local_contract_files

        contract_dir = tmp_path / "1-合同"
        contract_dir.mkdir()
        (contract_dir / "委托合同.pdf").write_bytes(b"pdf")
        (contract_dir / "发票.pdf").write_bytes(b"pdf")
        other_dir = tmp_path / "3-执行"
        other_dir.mkdir()
        (other_dir / "强制执行申请书.docx").write_bytes(b"docx")

        candidates = _collect_local_contract_files(tmp_path)
        names = [item["path"].name for item in candidates]
        assert names == ["委托合同.pdf"]

    def test_missing_root_returns_empty(self, tmp_path):
        from apps.oa_filing.services.filing_attachment_service import _collect_local_contract_files

        assert _collect_local_contract_files(tmp_path / "nonexistent") == []


# ── resolver 三级来源 ──────────────────────────────────────────────


class TestResolveFilingAttachments:
    @patch(f"{_MODULE}._latest_contract_original_material_path", return_value="/media/合同.pdf")
    @patch(f"{_MODULE}._latest_contract_file_from_binding", return_value="/folder/合同.pdf")
    def test_material_takes_priority(self, mock_folder, mock_material):
        from apps.oa_filing.services.filing_attachment_service import resolve_filing_attachments

        assert resolve_filing_attachments(1) == ["/media/合同.pdf"]
        mock_folder.assert_not_called()

    @patch(f"{_MODULE}._latest_contract_original_material_path", return_value=None)
    @patch(f"{_MODULE}._latest_contract_file_from_binding", return_value="/folder/合同.pdf")
    def test_folder_fallback(self, mock_folder, mock_material):
        from apps.oa_filing.services.filing_attachment_service import resolve_filing_attachments

        assert resolve_filing_attachments(1) == ["/folder/合同.pdf"]

    @patch(f"{_MODULE}._latest_contract_original_material_path", return_value=None)
    @patch(f"{_MODULE}._latest_contract_file_from_binding", return_value=None)
    def test_no_source_returns_empty(self, mock_folder, mock_material):
        from apps.oa_filing.services.filing_attachment_service import resolve_filing_attachments

        assert resolve_filing_attachments(1) == []


# ── 立案附件末页监督卡剔除 ──────────────────────────────────────────


def _write_pdf(path: Path, page_texts: list[str]) -> Path:
    import pymupdf as fitz

    doc = fitz.open()
    for text in page_texts:
        page = doc.new_page()
        page.insert_text((72, 72), text, fontname="china-s", fontsize=12)
    doc.save(str(path))
    doc.close()
    return path


def _page_texts(path: Path) -> list[str]:
    import pymupdf as fitz

    with fitz.open(str(path)) as doc:
        return [str(doc.load_page(i).get_text("text") or "").strip() for i in range(len(doc))]


def _page_count(path: Path) -> int:
    import pymupdf as fitz

    with fitz.open(str(path)) as doc:
        return len(doc)


class TestStripSupervisionCardPdf:
    def test_last_page_with_card_is_stripped(self, tmp_path: Path):
        from apps.oa_filing.services.filing_attachment_supervision import strip_supervision_card_for_upload

        source = _write_pdf(
            tmp_path / "虚构委托合同.pdf",
            ["委托代理合同正文", "合同条款与价款", "办案服务质量监督卡\n满意度调查"],
        )
        result = strip_supervision_card_for_upload(source.as_posix())

        assert result != source.as_posix()
        assert Path(result).suffix == ".pdf"
        assert _page_count(Path(result)) == 2
        assert _page_count(source) == 3
        assert _page_texts(source)[-1].startswith("办案服务质量监督卡")
        assert _page_texts(Path(result)) == ["委托代理合同正文", "合同条款与价款"]

    def test_second_last_page_hit_only_strips_that_page(self, tmp_path: Path):
        from apps.oa_filing.services.filing_attachment_supervision import strip_supervision_card_for_upload

        source = _write_pdf(
            tmp_path / "虚构委托合同.pdf",
            ["委托代理合同正文", "律师办案服务质量监督卡", "双方签字盖章"],
        )
        result = strip_supervision_card_for_upload(source.as_posix())

        assert result != source.as_posix()
        assert _page_count(Path(result)) == 2
        assert _page_texts(Path(result)) == ["委托代理合同正文", "双方签字盖章"]

    def test_ordinary_signature_last_page_kept(self, tmp_path: Path):
        from apps.oa_filing.services.filing_attachment_supervision import strip_supervision_card_for_upload

        source = _write_pdf(
            tmp_path / "虚构委托合同.pdf",
            ["委托代理合同正文", "合同条款与价款", "双方签字盖章"],
        )
        result = strip_supervision_card_for_upload(source.as_posix())

        assert result == source.as_posix()
        assert _page_count(source) == 3

    def test_text_layer_empty_uses_ocr_fallback(self, tmp_path: Path):
        from apps.oa_filing.services import filing_attachment_supervision as mod

        source = _write_pdf(tmp_path / "虚构扫描合同.pdf", ["第一页", "", ""])
        with patch.object(mod, "_ocr_page_text", return_value="办案服务质量监督卡"):
            result = mod.strip_supervision_card_for_upload(source.as_posix())

        assert result != source.as_posix()
        assert _page_count(Path(result)) == 2
        assert _page_count(source) == 3

    def test_ocr_failure_fail_open(self, tmp_path: Path):
        from apps.oa_filing.services import filing_attachment_supervision as mod

        source = _write_pdf(tmp_path / "虚构扫描合同.pdf", ["第一页", "", ""])
        with patch.object(mod, "_ocr_page_text", side_effect=RuntimeError("ocr unavailable")):
            result = mod.strip_supervision_card_for_upload(source.as_posix())

        assert result == source.as_posix()

    def test_missing_file_fail_open(self, tmp_path: Path):
        from apps.oa_filing.services.filing_attachment_supervision import strip_supervision_card_for_upload

        missing = (tmp_path / "不存在.pdf").as_posix()
        assert strip_supervision_card_for_upload(missing) == missing

    def test_unexpected_detection_error_fail_open(self, tmp_path: Path):
        from apps.oa_filing.services import filing_attachment_supervision as mod

        source = _write_pdf(tmp_path / "虚构委托合同.pdf", ["正文", "办案服务质量监督卡"])
        with patch.object(mod, "_find_supervision_card_page", side_effect=RuntimeError("boom")):
            result = mod.strip_supervision_card_for_upload(source.as_posix())

        assert result == source.as_posix()
        assert _page_count(source) == 2


class TestStripSupervisionCardDocx:
    def _docx(self, tmp_path: Path) -> Path:
        path = tmp_path / "虚构委托合同.docx"
        path.write_bytes(b"PK-fake-docx-bytes")
        return path

    def test_hit_returns_stripped_pdf_copy(self, tmp_path: Path):
        from apps.oa_filing.services import filing_attachment_supervision as mod

        docx = self._docx(tmp_path)
        converted = _write_pdf(tmp_path / "converted.pdf", ["正文", "办案服务质量监督卡"])
        with patch.object(mod, "_convert_docx_to_temp_pdf", return_value=converted):
            result = mod.strip_supervision_card_for_upload(docx.as_posix())

        assert result != docx.as_posix()
        assert Path(result).suffix == ".pdf"
        assert _page_count(Path(result)) == 1
        assert _page_texts(Path(result)) == ["正文"]

    def test_no_card_keeps_original_docx(self, tmp_path: Path):
        from apps.oa_filing.services import filing_attachment_supervision as mod

        docx = self._docx(tmp_path)
        converted = _write_pdf(tmp_path / "converted.pdf", ["正文", "双方签字盖章"])
        with patch.object(mod, "_convert_docx_to_temp_pdf", return_value=converted):
            result = mod.strip_supervision_card_for_upload(docx.as_posix())

        assert result == docx.as_posix()

    def test_conversion_failure_keeps_original_docx(self, tmp_path: Path):
        from apps.oa_filing.services import filing_attachment_supervision as mod

        docx = self._docx(tmp_path)
        with patch.object(mod, "_convert_docx_to_temp_pdf", return_value=None):
            result = mod.strip_supervision_card_for_upload(docx.as_posix())

        assert result == docx.as_posix()

    def test_missing_libreoffice_keeps_original_docx(self, tmp_path: Path):
        from apps.oa_filing.services import filing_attachment_supervision as mod

        docx = self._docx(tmp_path)
        with patch("apps.core.services.libreoffice.find_libreoffice", return_value=None):
            result = mod.strip_supervision_card_for_upload(docx.as_posix())

        assert result == docx.as_posix()

    def test_soffice_nonzero_exit_keeps_original_docx(self, tmp_path: Path):
        from apps.oa_filing.services import filing_attachment_supervision as mod

        docx = self._docx(tmp_path)
        failed = MagicMock(returncode=1, stderr="convert failed")
        with (
            patch("apps.core.services.libreoffice.find_libreoffice", return_value="/usr/bin/soffice"),
            patch("apps.core.services.libreoffice.run_soffice_convert", return_value=failed),
        ):
            result = mod.strip_supervision_card_for_upload(docx.as_posix())

        assert result == docx.as_posix()


class TestResolveFilingAttachmentsStripSupervision:
    @patch(f"{_MODULE}._latest_contract_file_from_binding", return_value=None)
    def test_material_path_card_is_stripped(self, mock_folder, tmp_path: Path):
        from apps.oa_filing.services.filing_attachment_service import resolve_filing_attachments

        source = _write_pdf(tmp_path / "虚构合同.pdf", ["正文", "办案服务质量监督卡"])
        with patch(f"{_MODULE}._latest_contract_original_material_path", return_value=source.as_posix()):
            result = resolve_filing_attachments(1)

        assert len(result) == 1
        assert result[0] != source.as_posix()
        assert _page_count(Path(result[0])) == 1
        assert _page_count(source) == 2

    def test_list_each_path_processed(self, tmp_path: Path):
        from apps.oa_filing.services.filing_attachment_service import _strip_supervision_cards

        first = _write_pdf(tmp_path / "虚构合同一.pdf", ["正文", "办案质量监督卡"])
        second = _write_pdf(tmp_path / "虚构合同二.pdf", ["正文", "双方签字盖章"])
        result = _strip_supervision_cards([first.as_posix(), second.as_posix()])

        assert result[0] != first.as_posix()
        assert result[1] == second.as_posix()
        assert _page_count(Path(result[0])) == 1
        assert _page_count(second) == 2


# ── adapter 附件解析容错 ───────────────────────────────────────────


class TestAdapterAttachmentFallback:
    @pytest.mark.asyncio
    @patch(f"{_MODULE}.resolve_filing_attachments", side_effect=RuntimeError("boom"))
    async def test_resolver_failure_returns_empty(self, mock_resolve):
        from apps.oa_filing.services.oa_scripts.jtn.adapter import resolve_filing_attachments_safe

        result = await resolve_filing_attachments_safe(1)
        assert result == []


# ── 暂存服务（DB） ─────────────────────────────────────────────────


@pytest.mark.django_db
class TestStageFilingAttachment:
    def _make_contract(self):
        from django.apps import apps as django_apps

        contract_model = django_apps.get_model("contracts", "Contract")
        return contract_model.objects.create(name="测试合同", case_type="civil")

    def _uploaded(self, content: bytes, name: str = "委托合同.pdf"):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return SimpleUploadedFile(name=name, content=content, content_type="application/pdf")

    def test_creates_contract_original_material(self):
        from django.apps import apps as django_apps

        from apps.oa_filing.services.filing_attachment_service import stage_filing_attachment

        contract = self._make_contract()
        result = stage_filing_attachment(contract.id, self._uploaded(b"contract-bytes"))

        material_model = django_apps.get_model("contracts", "FinalizedMaterial")
        material = material_model.objects.get(id=result["material_id"])
        assert material.category == "contract_original"
        assert material.original_filename == "委托合同.pdf"
        assert material.content_hash
        assert result["already_exists"] is False

    def test_identical_content_is_idempotent(self):
        from apps.oa_filing.services.filing_attachment_service import stage_filing_attachment

        contract = self._make_contract()
        first = stage_filing_attachment(contract.id, self._uploaded(b"same"))
        second = stage_filing_attachment(contract.id, self._uploaded(b"same"))
        assert second["already_exists"] is True
        assert second["material_id"] == first["material_id"]
