"""同案件文书内容指纹去重（CourtSMSContentDedupService）单元测试。

覆盖关键不变量：
1. 不同 sdbh / 不同通道（如双律师一张网账号、地方平台短信 + 一张网），落到同一案件且 PDF 字节完全一致 →
   ``skip_all``，标记已完成并留痕，不建 CaseLog、不归档、不发群通知；
2. 部分文书重复 + 部分是新文书 → ``filter_partial``，只保留增量新文件，绝不整条丢弃；
3. 纯文字通知（无附件）→ ``keep``，绝不误杀；
4. 不同案件相同文件字节 → ``keep``，跨案不误去重；
5. 超过 14 天窗口 → ``keep``。
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from django.test import override_settings
from django.utils import timezone

from apps.automation.models import CourtSMS, CourtSMSSource, CourtSMSStatus
from apps.automation.services.sms.court_sms_content_dedup import CourtSMSContentDedupService, compute_file_sha256
from apps.automation.services.sms.court_sms_service import CourtSMSService
from apps.cases.models import Case


def _make_case(name: str = "测试去重案件") -> Case:
    return Case.objects.create(name=name)


def _write_pdf(directory: Path, filename: str, payload: bytes) -> str:
    target = directory / filename
    target.write_bytes(payload)
    return str(target)


@pytest.mark.django_db
class TestCourtSMSContentDedup:
    def test_full_duplicate_across_different_sdbh_skips_all(self, tmp_path: Path) -> None:
        """双律师一张网账号（不同 sdbh、相同 PDF 字节）→ 第二条判为 skip_all。"""
        with override_settings(MEDIA_ROOT=str(tmp_path)):
            case = _make_case("双账号去重案")
            now = timezone.now()
            f1 = _write_pdf(tmp_path, "src1_summons.pdf", b"%PDF-1.4 identical-summons-bytes")
            f2 = _write_pdf(tmp_path, "src2_summons.pdf", b"%PDF-1.4 identical-summons-bytes")

            first = CourtSMS.objects.create(
                content="[来自收件箱][账号A]\n传票",
                received_at=now,
                status=CourtSMSStatus.COMPLETED,
                source_channel=CourtSMSSource.INBOX,
                delivery_event_id="sdbh_lawyer_a",
                case=case,
                document_file_paths=[f1],
            )
            second = CourtSMS.objects.create(
                content="[来自收件箱][账号B]\n传票",
                received_at=now + timedelta(minutes=2),
                status=CourtSMSStatus.MATCHING,
                source_channel=CourtSMSSource.INBOX,
                delivery_event_id="sdbh_lawyer_b",
                case=case,
                document_file_paths=[f2],
            )

            svc = CourtSMSContentDedupService()
            result = svc.evaluate(second)

            assert result.action == "skip_all"
            assert result.kept_paths == []
            assert result.skipped_paths == [f2]
            assert result.matched_sms_ids == [first.id]

            svc.apply_skip_all(second, result)
            second.refresh_from_db()
            assert second.status == CourtSMSStatus.COMPLETED
            assert f"#{first.id}" in second.error_message
            assert second.notification_results["deduplicated"]["skipped"] is True

    def test_partial_overlap_keeps_only_incremental_new_documents(self, tmp_path: Path) -> None:
        """第二批送达含 1 份已归档旧文书 + 1 份新裁定书 → 只保留新文书，绝不遗漏。"""
        with override_settings(MEDIA_ROOT=str(tmp_path)):
            case = _make_case("部分增量案")
            now = timezone.now()
            old_a = _write_pdf(tmp_path, "old_copy.pdf", b"%PDF-1.4 old-doc")
            dup_a = _write_pdf(tmp_path, "incoming_old.pdf", b"%PDF-1.4 old-doc")
            brand_new = _write_pdf(tmp_path, "incoming_new.pdf", b"%PDF-1.4 brand-new-ruling")

            first = CourtSMS.objects.create(
                content="第一批送达",
                received_at=now,
                status=CourtSMSStatus.COMPLETED,
                case=case,
                document_file_paths=[old_a],
            )
            second = CourtSMS.objects.create(
                content="第二批送达",
                received_at=now + timedelta(hours=1),
                status=CourtSMSStatus.MATCHING,
                case=case,
                document_file_paths=[dup_a, brand_new],
            )

            result = CourtSMSContentDedupService().evaluate(second)

            assert result.action == "filter_partial"
            assert result.kept_paths == [brand_new]
            assert result.skipped_paths == [dup_a]
            assert result.matched_sms_ids == [first.id]

    def test_text_only_notification_is_never_dropped(self, tmp_path: Path) -> None:
        """纯文字短信（无文件）即使与同案件文书送达同日到达也不被文件指纹误拦截。"""
        with override_settings(MEDIA_ROOT=str(tmp_path)):
            case = _make_case("纯文字不误杀案")
            now = timezone.now()
            doc = _write_pdf(tmp_path, "notice.pdf", b"%PDF-1.4 filing-notice")

            CourtSMS.objects.create(
                content="[来自收件箱] 文书送达",
                received_at=now,
                status=CourtSMSStatus.COMPLETED,
                case=case,
                document_file_paths=[doc],
            )
            text_only = CourtSMS.objects.create(
                content="【某某法院】您的案件已立案，请留意排期",
                received_at=now + timedelta(minutes=5),
                status=CourtSMSStatus.MATCHING,
                case=case,
                document_file_paths=[],
            )

            result = CourtSMSContentDedupService().evaluate(text_only)
            assert result.action == "keep"

    def test_same_file_on_different_case_is_not_deduplicated(self, tmp_path: Path) -> None:
        """不同案件即便收到相同模板文件也各自独立归档。"""
        with override_settings(MEDIA_ROOT=str(tmp_path)):
            case_a = _make_case("案件甲")
            case_b = _make_case("案件乙")
            now = timezone.now()
            f1 = _write_pdf(tmp_path, "a.pdf", b"%PDF-1.4 shared-template")
            f2 = _write_pdf(tmp_path, "b.pdf", b"%PDF-1.4 shared-template")

            CourtSMS.objects.create(
                content="甲案文书",
                received_at=now,
                status=CourtSMSStatus.COMPLETED,
                case=case_a,
                document_file_paths=[f1],
            )
            incoming = CourtSMS.objects.create(
                content="乙案文书",
                received_at=now,
                status=CourtSMSStatus.MATCHING,
                case=case_b,
                document_file_paths=[f2],
            )

            assert CourtSMSContentDedupService().evaluate(incoming).action == "keep"

    def test_outside_lookback_window_is_not_deduplicated(self, tmp_path: Path) -> None:
        """超过 14 天回溯窗口的送达不视为本次重复。"""
        with override_settings(MEDIA_ROOT=str(tmp_path)):
            case = _make_case("跨月送达案")
            now = timezone.now()
            f1 = _write_pdf(tmp_path, "old.pdf", b"%PDF-1.4 repeat-notice")
            f2 = _write_pdf(tmp_path, "new.pdf", b"%PDF-1.4 repeat-notice")

            CourtSMS.objects.create(
                content="上月送达",
                received_at=now - timedelta(days=20),
                status=CourtSMSStatus.COMPLETED,
                case=case,
                document_file_paths=[f1],
            )
            incoming = CourtSMS.objects.create(
                content="本月送达",
                received_at=now,
                status=CourtSMSStatus.MATCHING,
                case=case,
                document_file_paths=[f2],
            )

            assert CourtSMSContentDedupService().evaluate(incoming).action == "keep"

    def test_process_matching_skips_case_binding_and_renaming_on_full_duplicate(self, tmp_path: Path) -> None:
        """端到端校验：_process_matching 匹配到案件后命中全量重复时，不调 _create_case_binding 且直接 COMPLETED。"""
        with override_settings(MEDIA_ROOT=str(tmp_path)):
            case = _make_case("匹配阶段拦截案")
            now = timezone.now()
            f1 = _write_pdf(tmp_path, "archived.pdf", b"%PDF-1.4 same-order")
            f2 = _write_pdf(tmp_path, "incoming.pdf", b"%PDF-1.4 same-order")

            first = CourtSMS.objects.create(
                content="[来自收件箱] 裁定书",
                received_at=now,
                status=CourtSMSStatus.COMPLETED,
                case=case,
                document_file_paths=[f1],
            )
            second = CourtSMS.objects.create(
                content="【某某法院】短信送达裁定书",
                received_at=now + timedelta(minutes=10),
                status=CourtSMSStatus.MATCHING,
                document_file_paths=[f2],
            )

            matcher = MagicMock()
            matcher.match.return_value = SimpleNamespace(id=case.id)
            svc = CourtSMSService(matcher=matcher)
            svc._extract_and_update_sms_from_documents = MagicMock()
            svc._create_case_binding = MagicMock(return_value=True)

            result = svc._process_matching(second)

            assert result.status == CourtSMSStatus.COMPLETED
            assert result.case_id == case.id
            assert f"#{first.id}" in result.error_message
            svc._create_case_binding.assert_not_called()

    def test_compute_file_sha256_missing_returns_none(self, tmp_path: Path) -> None:
        assert compute_file_sha256(tmp_path / "missing.pdf") is None
