"""回传件归位安全回归（178-be-message_hub-1 / -3、182-be-message_hub-3）。

- 178-1：合同目标取绑定前必须先过合同行级 ACL（_target_folder_root 的 CONTRACT 分支）。
  合同侧 FolderBindingCrudService._require_owner 只查存在不校验权限，缺这一步时
  版本核对会读取他人合同卷宗基线文书并把差异写入 version_findings 回显。
- 178-3：版本核对日志不得写入基线/回传正文片段（正文不入日志红线）。
- 182-3：get_or_create_manual_source 只认 credential 为空的手工上传来源，不被挂了
  凭证的脏行劫持，也不因重复行撞 MultipleObjectsReturned。
"""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from apps.core.exceptions import PermissionDenied
from apps.doc_verify.domain.contracts import AssertionKind, Finding, Severity
from apps.message_hub.models import ReturnedFiling
from apps.message_hub.services.returned_scan_service import ReturnedScanService, _MatchOutcome
from apps.pdf_splitting.services.split.split_models import PageDescriptor

docx = pytest.importorskip("docx")


def _page(text: str, page_no: int = 1) -> PageDescriptor:
    return PageDescriptor(
        page_no=page_no,
        text=text,
        normalized_text=text,
        head_text=text[:50],
        source_method="ocr",
        ocr_failed=False,
        top_candidates=[],
    )


class TestContractTargetFolderRootAcl:
    """178-be-message_hub-1：版本核对取绑定根前必须先过合同 ACL。"""

    def _match(self) -> _MatchOutcome:
        return _MatchOutcome(
            target_kind=ReturnedFiling.TargetKind.CONTRACT,
            target_id=42,
            target_name="某项目",
            matched_by=ReturnedFiling.MatchedBy.CONTRACT_PARTY,
            candidates=[],
        )

    def test_contract_acl_denied_returns_none_without_reading_binding(self, monkeypatch: pytest.MonkeyPatch) -> None:
        msg = SimpleNamespace(source=SimpleNamespace(credential=SimpleNamespace(lawyer=SimpleNamespace(id=7))))
        svc = ReturnedScanService()

        def deny(*, contract_id: int, user: Any | None) -> None:
            raise PermissionDenied(message="无权限访问该合同", code="PERMISSION_DENIED")

        monkeypatch.setattr(ReturnedScanService, "_ensure_contract_access", staticmethod(deny))

        called: list[dict[str, Any]] = []

        class _BoomBindingService:
            def get_binding(self, **kwargs: Any) -> Any:
                called.append(kwargs)
                raise AssertionError("ACL 失败后不得再读取合同绑定")

        monkeypatch.setattr(
            "apps.contracts.services.folder.folder_binding_service.FolderBindingService",
            _BoomBindingService,
        )

        assert svc._target_folder_root(match=self._match(), msg=msg) is None
        assert called == [], "ACL 拒绝时不能读取绑定根（否则仍会暴露卷宗路径）"

    def test_contract_acl_runs_before_binding_lookup(self, monkeypatch: pytest.MonkeyPatch) -> None:
        msg = SimpleNamespace(source=SimpleNamespace(credential=SimpleNamespace(lawyer=SimpleNamespace(id=7))))
        svc = ReturnedScanService()
        order: list[str] = []

        def allow(*, contract_id: int, user: Any | None) -> None:
            order.append(f"acl:{contract_id}")

        class _FakeBindingService:
            def get_binding(self, **kwargs: Any) -> Any:
                order.append(f"binding:{kwargs.get('owner_id')}")
                return SimpleNamespace(folder_path="", resolved_folder_path="")

        monkeypatch.setattr(ReturnedScanService, "_ensure_contract_access", staticmethod(allow))
        monkeypatch.setattr(
            "apps.contracts.services.folder.folder_binding_service.FolderBindingService",
            _FakeBindingService,
        )

        assert svc._target_folder_root(match=self._match(), msg=msg) is None
        assert order == ["acl:42", "binding:42"]


class TestVersionDriftLogNoContent:
    """178-be-message_hub-3：丢弃字段断言的日志只记长度与代码，不记正文片段。"""

    def test_discarded_field_finding_log_omits_baseline_and_inbound_text(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        contract_dir = tmp_path / "1-律师资料" / "1-合同"
        contract_dir.mkdir(parents=True)
        document = docx.Document()
        document.add_paragraph("专项合同")
        document.save(str(contract_dir / "专项合同（某项目）V2_20261201.docx"))

        secret_expected = "甲方一：占位姓名甲（证件尾号000000000000000000）"
        secret_detail = "占位明细：基线正文片段不应进日志"
        finding = Finding(
            kind=AssertionKind.FIELD,
            code="FIELD_MISMATCH",
            title="字段不一致",
            severity=Severity.RED,
            detail=secret_detail,
            expected=secret_expected,
            actual="",
        )
        monkeypatch.setattr(
            "apps.message_hub.services.returned_scan_service.compare_texts",
            lambda baseline, inbound: [finding],
        )

        pages = [_page("专项合同\n占位回传正文片段", 1)]
        segments = [{"order": 0, "page_start": 1, "page_end": 1, "label": "专项法律顾问聘用合同"}]

        with caplog.at_level(logging.INFO, logger="apps.message_hub"):
            findings = ReturnedScanService()._version_drift(pages=pages, segments=segments, root=tmp_path)

        assert findings == []
        messages = "\n".join(record.getMessage() for record in caplog.records)
        assert "expected_len=" in messages and "actual_len=" in messages
        assert "占位姓名甲" not in messages
        assert "000000000000000000" not in messages
        assert secret_detail[:20] not in messages


@pytest.mark.django_db
class TestManualSourceNotHijackedByCredentialRow:
    """182-be-message_hub-3：挂了凭证的 manual_upload 脏行不得被当作全所手工来源。"""

    def test_ignores_credential_bound_manual_source_row(self) -> None:
        from django.utils import timezone

        from apps.message_hub.models import MessageSource, SourceType
        from apps.message_hub.services.manual_upload_service import get_or_create_manual_source
        from apps.organization.models import AccountCredential, LawFirm, Lawyer

        firm = LawFirm.objects.create(name="占位律所")
        lawyer = Lawyer.objects.create_user(username="placeholder_lawyer", password="x", law_firm=firm)
        cred = AccountCredential.objects.create(
            lawyer=lawyer,
            site_name="占位邮箱",
            account="placeholder@example.com",
            password="x",
        )
        poisoned = MessageSource.objects.create(
            source_type=SourceType.MANUAL_UPLOAD,
            display_name="被抢占的手工上传",
            credential=cred,
            sync_since=timezone.now(),
        )

        source = get_or_create_manual_source()
        assert source.pk != poisoned.pk
        assert source.credential_id is None
        assert source.source_type == SourceType.MANUAL_UPLOAD
