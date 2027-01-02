"""统一分诊大脑核心单测（纯逻辑 + 临时 PDF 文件盘面验证，零真实库依赖）。"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pymupdf as fitz
import pytest

from apps.message_hub.models import DispatchFollowUp, DispatchJob, SourceType
from apps.message_hub.services.inbox_archive_service import _is_envelope_page, _party_candidates
from apps.message_hub.services.triage import (
    CourtNoticeFastRule,
    EnvelopeSignal,
    FastRuleMatch,
    FastRuleRegistry,
    FolderSlotResolver,
    InvoiceFastRule,
    SealSignal,
    TriageItem,
    TriageSignals,
    build_outbound_mail_folder_name,
    build_stamped_contract_filename,
    build_supervision_card_filename,
    decide_intent,
    infer_contract_short_title,
)
from apps.message_hub.services.triage.handlers import (
    FirmStampedArchiveHandler,
    HandlerContext,
    OutboundMailProofHandler,
)
from apps.message_hub.services.triage.visual_extractor import FirmProfile, _classify_envelope_page


def _make_blank_pdf(path: Path, pages: int) -> Path:
    with fitz.open() as doc:
        for _ in range(pages):
            doc.new_page(width=595, height=842)
        doc.save(path)
    return path


class TestFastRulesL0:
    def test_invoice_fast_rule_intercepts_subject_and_20_digit_no(self) -> None:
        rule = InvoiceFastRule()
        item = TriageItem(
            message_id=1,
            part_index=0,
            source_type=SourceType.IMAP,
            subject="【发票】2644200001522660",
            sender="billing@example.com",
            filename="2644200001522660.pdf",
            content_type="application/pdf",
            received_date="2026-12-31",
        )
        hit = rule.match(item)
        assert hit is not None
        assert hit.intent == DispatchJob.Intent.INVOICE_BYPASS

    def test_invoice_fast_rule_intercepts_sibling_xml_or_ofd(self) -> None:
        rule = InvoiceFastRule()
        item = TriageItem(
            message_id=2,
            part_index=0,
            source_type=SourceType.IMAP,
            subject="电子凭证",
            sender="finance@example.com",
            filename="document.pdf",
            content_type="application/pdf",
            received_date="2026-12-31",
            attachments_meta=({"filename": "dzfp_001.ofd"},),
        )
        hit = rule.match(item)
        assert hit is not None
        assert hit.intent == DispatchJob.Intent.INVOICE_BYPASS

    def test_court_notice_fast_rule_intercepts_court_source(self) -> None:
        rule = CourtNoticeFastRule()
        item = TriageItem(
            message_id=3,
            part_index=0,
            source_type=SourceType.COURT_NOTICE,
            subject="送达通知书",
            sender="court",
            filename="notice.pdf",
            content_type="application/pdf",
            received_date="2026-12-30",
        )
        hit = rule.match(item)
        assert hit is not None
        assert hit.intent == DispatchJob.Intent.COURT_NOTICE

    def test_fast_rule_registry_supports_custom_plugin_extension(self) -> None:
        class BankReceiptRule:
            key = "custom_bank_receipt"
            priority = 5

            def match(self, item: TriageItem) -> FastRuleMatch | None:
                if "电子回单" in item.subject:
                    return FastRuleMatch(intent="payment_in", reason="银行电子回单")
                return None

        reg = FastRuleRegistry()
        reg.register(InvoiceFastRule())
        reg.register(BankReceiptRule())
        item = TriageItem(
            message_id=4,
            part_index=0,
            source_type=SourceType.IMAP,
            subject="银行电子回单",
            sender="bank@example.com",
            filename="receipt.pdf",
            content_type="application/pdf",
            received_date="2026-12-30",
        )
        hit = reg.match_first(item)
        assert hit is not None
        assert hit.intent == "payment_in"


class TestDecisionMatrixSevenBenchmarks:
    """覆盖 7 类真实业务场景 + 客户单方盖章对照的决策矩阵单测。"""

    def test_case1_inbound_envelope_with_firm_seal_triggers_conflict(self) -> None:
        signals = TriageSignals(
            envelope=EnvelopeSignal(state="INBOUND_DELIVERY", carrier="sf", recipient_matched_firm=True, confidence=0.96),
            doc_family="LAW_FIRM_CONTRACT",
            seal=SealSignal(client_sealed=True, firm_sealed=True, has_contract_no=True, has_supervision_card=True),
        )
        res = decide_intent(signals)
        assert res.intent == DispatchJob.Intent.ANOMALY_HYBRID
        assert res.needs_human is True
        assert "inbound_envelope_with_firm_seal" in res.conflict_flags

    def test_case2_and_case6_outbound_stub_routes_to_scan_out_mail(self) -> None:
        for carrier, tracking in (("sf", "SF1234567890123"), ("ems", "1300000000001")):
            signals = TriageSignals(
                envelope=EnvelopeSignal(
                    state="OUTBOUND_STUB",
                    carrier=carrier,
                    tracking_no=tracking,
                    sender_signature_detected=True,
                    confidence=0.95,
                ),
                doc_family="LAW_FIRM_CONTRACT",
                seal=SealSignal(client_sealed=True, firm_sealed=True),
            )
            res = decide_intent(signals)
            assert res.intent == DispatchJob.Intent.SCAN_OUT_MAIL
            assert res.needs_human is False

    def test_case3_and_case7_no_envelope_firm_sealed_routes_to_stamped_archive(self) -> None:
        signals = TriageSignals(
            envelope=EnvelopeSignal(state="NONE", confidence=0.95),
            doc_family="LAW_FIRM_CONTRACT",
            seal=SealSignal(
                client_sealed=True,
                firm_sealed=True,
                has_contract_no=True,
                has_supervision_card=True,
                confidence=0.95,
            ),
        )
        res = decide_intent(signals)
        assert res.intent == DispatchJob.Intent.FIRM_STAMPED_ARCHIVE
        assert res.needs_human is False

    def test_case4_inbound_filing_material_routes_to_scan_in_filing(self) -> None:
        signals = TriageSignals(
            envelope=EnvelopeSignal(state="INBOUND_DELIVERY", carrier="sf", recipient_matched_firm=True, confidence=0.96),
            doc_family="CASE_FILING_MATERIAL",
            seal=SealSignal(client_sealed=True, firm_sealed=False),
        )
        res = decide_intent(signals)
        assert res.intent == DispatchJob.Intent.SCAN_IN_FILING
        assert res.needs_human is False

    def test_client_only_sealed_contract_goes_to_raw_archive_only(self) -> None:
        signals = TriageSignals(
            envelope=EnvelopeSignal(state="NONE", confidence=0.92),
            doc_family="LAW_FIRM_CONTRACT",
            seal=SealSignal(client_sealed=True, firm_sealed=False, confidence=0.90),
        )
        res = decide_intent(signals)
        assert res.intent == DispatchJob.Intent.SCAN_IN_RAW
        assert res.needs_human is False


class TestEnvelopeIsolationAndClassification:
    def test_envelope_manufacturer_is_never_extracted_as_party(self) -> None:
        sf_page = (
            "95338 www.sf-express.com\n"
            "运单区 备注：寄合同\n"
            "制造单位：示例纸业包装有限公司 数量：1000万个 生产日期：2026年07月\n"
            "包装编码 430300100095"
        )
        contract_page = "甲方：某甲方有限公司\n乙方：示例律师事务所\n案件专项代理合同"
        assert _is_envelope_page(sf_page) is True
        parties = _party_candidates([sf_page, contract_page], limit=5)
        assert "示例纸业包装有限公司" not in parties
        assert any("某甲方" in p for p in parties)

    def test_classify_inbound_vs_outbound_envelope(self) -> None:
        firm = FirmProfile(
            firm_names=("示例律师事务所",),
            address_tokens=("示例中心42楼",),
            member_names=("张律师",),
        )
        inbound_text = "SF 顺丰 95338 次晨10:30 020W-C4-JN-134 收：张* 示例中心42楼 运单号SF1234567890123"
        state_in, carrier_in, track_in, _, matched_firm, _, _ = _classify_envelope_page(
            inbound_text, firm=firm, doc_has_contract_after=True
        )
        assert state_in == "INBOUND_DELIVERY"
        assert carrier_in == "sf"
        assert track_in == "SF1234567890123"
        assert matched_firm is True

        outbound_text = "EMS 11183 EMS联 1300000000001 签名：张律师 备注：寄合同 热敏单粘贴处"
        state_out, carrier_out, track_out, remark, matched_out, sig_out, _ = _classify_envelope_page(
            outbound_text, firm=firm, doc_has_contract_after=True
        )
        assert state_out == "OUTBOUND_STUB"
        assert carrier_out == "ems"
        assert track_out == "1300000000001"
        assert "寄合同" in remark
        assert matched_out is False
        assert sig_out is True


class TestFolderSlotsAndHandlers:
    def test_folder_slot_resolver_matches_existing_and_builds_names(self, tmp_path: Path) -> None:
        proj = tmp_path / "2026.12.24-[民商事]张某诉某公司合同纠纷一案[一审]"
        (proj / "1-律师资料" / "1-合同").mkdir(parents=True)
        (proj / "3-邮件往来").mkdir(parents=True)

        resolver = FolderSlotResolver()
        assert resolver.resolve_contract_signed_dir(proj) == proj / "1-律师资料" / "1-合同"
        assert resolver.resolve_outbound_mail_root(proj) == proj / "3-邮件往来"

        assert (
            build_outbound_mail_folder_name(mail_date=date(2026, 12, 29), subject_target="合同", recipient_role="客户")
            == "2026.12.29-邮寄合同给客户"
        )
        short = infer_contract_short_title(["1-民商事合同（甲公司诉乙公司）V1_20261224.docx"])
        assert short == "民商事合同"
        assert (
            build_stamped_contract_filename(
                doc_short_title=short, project_name="甲公司诉乙公司", stamp_date=date(2026, 12, 29)
            )
            == "民商事合同（甲公司诉乙公司）_20261229盖章.pdf"
        )
        assert (
            build_supervision_card_filename(project_name="甲公司诉乙公司", stamp_date=date(2026, 12, 29))
            == "律师办案服务质量监督卡（甲公司诉乙公司）_20261229盖章.pdf"
        )

    def test_outbound_handler_preserves_original_filename_and_creates_followup(self, tmp_path: Path) -> None:
        proj = tmp_path / "2026.12.24-[常法顾问]甲餐饮2027年法律顾问"
        (proj / "3-邮件往来").mkdir(parents=True)
        src_pdf = _make_blank_pdf(tmp_path / "1648_001.pdf", pages=9)

        signals = TriageSignals(
            envelope=EnvelopeSignal(state="OUTBOUND_STUB", carrier="ems", tracking_no="1300000000001"),
            mail_subject_target="合同",
            mail_recipient_role="客户",
        )
        ctx = HandlerContext(
            job=SimpleNamespace(filename="1648_001.pdf"),  # type: ignore[arg-type]
            message=SimpleNamespace(),  # type: ignore[arg-type]
            signals=signals,
            pdf_path=src_pdf,
            project_root=proj,
            project_name="甲餐饮2027年法律顾问",
            received_date=date(2026, 12, 25),
        )
        res = OutboundMailProofHandler().execute(ctx)
        assert res.status == DispatchJob.Status.WAITING_FOLLOWUP
        expected = proj / "3-邮件往来" / "2026.12.25-邮寄合同给客户" / "1648_001.pdf"
        assert expected.is_file()
        assert res.files == ("1648_001.pdf",)
        assert len(res.follow_ups) == 1
        assert res.follow_ups[0].kind == DispatchFollowUp.Kind.EXPRESS_POLL
        assert res.follow_ups[0].payload["tracking_no"] == "1300000000001"

    def test_firm_stamped_handler_splits_contract_and_supervision_card(self, tmp_path: Path) -> None:
        proj = tmp_path / "2026.12.24-[民商事]张某诉某公司合同纠纷"
        contract_dir = proj / "1-律师资料" / "1-合同"
        contract_dir.mkdir(parents=True)
        (contract_dir / "1-民商事合同（张某诉某公司合同纠纷）V1_20261224.docx").write_bytes(b"docx")
        src_pdf = _make_blank_pdf(tmp_path / "1693_001.pdf", pages=10)

        signals = TriageSignals(
            doc_family="LAW_FIRM_CONTRACT",
            seal=SealSignal(firm_sealed=True, has_supervision_card=True, supervision_card_page=10),
        )
        ctx = HandlerContext(
            job=SimpleNamespace(filename="1693_001.pdf"),  # type: ignore[arg-type]
            message=SimpleNamespace(),  # type: ignore[arg-type]
            signals=signals,
            pdf_path=src_pdf,
            project_root=proj,
            project_name="张某诉某公司合同纠纷",
            received_date=date(2026, 12, 29),
        )
        res = FirmStampedArchiveHandler().execute(ctx)
        assert res.status == DispatchJob.Status.DONE
        assert len(res.files) == 2
        f_contract = contract_dir / "民商事合同（张某诉某公司合同纠纷）_20261229盖章.pdf"
        f_card = contract_dir / "律师办案服务质量监督卡（张某诉某公司合同纠纷）_20261229盖章.pdf"
        assert f_contract.is_file()
        assert f_card.is_file()
        with fitz.open(f_contract) as d1, fitz.open(f_card) as d2:
            assert d1.page_count == 9
            assert d2.page_count == 1


@pytest.mark.parametrize("filename", ["1647_001.pdf"])
def test_firm_stamped_handler_single_file_without_supervision_card(tmp_path: Path, filename: str) -> None:
    proj = tmp_path / "2026.12.24-[常法顾问]甲餐饮2027年法律顾问"
    contract_dir = proj / "1-律师资料" / "1-合同"
    contract_dir.mkdir(parents=True)
    (contract_dir / "顾问合同（甲餐饮2027年法律顾问）V1_20261224.docx").write_bytes(b"docx")
    src_pdf = _make_blank_pdf(tmp_path / filename, pages=8)

    signals = TriageSignals(
        doc_family="LAW_FIRM_CONTRACT",
        doc_title="常年法律顾问合同",
        seal=SealSignal(firm_sealed=True, has_supervision_card=False),
    )
    ctx = HandlerContext(
        job=SimpleNamespace(filename=filename),  # type: ignore[arg-type]
        message=SimpleNamespace(),  # type: ignore[arg-type]
        signals=signals,
        pdf_path=src_pdf,
        project_root=proj,
        project_name="甲餐饮2027年法律顾问",
        received_date=date(2026, 12, 25),
    )
    res = FirmStampedArchiveHandler().execute(ctx)
    assert res.status == DispatchJob.Status.DONE
    assert res.files == ("顾问合同（甲餐饮2027年法律顾问）_20261225盖章.pdf",)
