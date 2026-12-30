"""R2-10：Media ACL 残余收敛回归。

- 文档解析 / 文书识别的存量 NULL 归属任务：非管理员默认拒绝（仅管理员可读）；
- 法律检索结果 PDF：取消「同所即读他人结果」，按 created_by / credential owner / superuser 收敛；
- 客户证件 / 工商报告仍为功能级 ``client.view_client``（产品口径未定，代码注释明确登记为遗留）；
- 客户证件目录（``client_docs`` / ``client_identity_docs``）只认 DB 登记归属
  （``ClientIdentityDoc.file_path``），取消按路径里的客户 id 放行；
- 未绑案法院短信（``automation/uploads`` / ``court_sms/entry``）仅管理员或
  ``CourtSMS.created_by`` 本人可读，无主历史行仅管理员可见。
"""

from __future__ import annotations

from typing import Any

import pytest
from django.test import RequestFactory

from apiSystem.media_acl import authorize_media_access
from apps.organization.models import AccountCredential, LawFirm, Lawyer


def _media_user(firm: LawFirm, username: str) -> Lawyer:
    # 测试账号不需要可登录密码：password=None 由 Django 置为不可用密码（无明文凭据）
    return Lawyer.objects.create_user(username=username, password=None, law_firm=firm)


def _decision(user: Any, rel: str) -> Any:
    request = RequestFactory().get(f"/media/{rel}")
    request.user = user
    return authorize_media_access(
        request=request, user=user, rel_path=rel, abs_path=__import__("pathlib").Path("/tmp") / rel
    )


@pytest.mark.django_db
class TestDocumentParsingNullOwner:
    def test_null_owner_task_denied_for_regular_user(self) -> None:
        from apps.document_parsing.models import DocumentParsingTask

        firm = LawFirm.objects.create(name="ACL-R2-10-律所-1")
        user = _media_user(firm, "acl_r2_10_parse_user")
        rel = "document_parsing/uploads/null-owner.pdf"
        DocumentParsingTask.objects.create(file_name="null-owner.pdf", file_path=rel, created_by=None)

        decision = _decision(user, rel)
        assert decision.allowed is False
        assert decision.reason == "document_parsing_unowned_task"

    def test_null_owner_task_allowed_for_admin(self) -> None:
        from apps.document_parsing.models import DocumentParsingTask

        firm = LawFirm.objects.create(name="ACL-R2-10-律所-2")
        admin = _media_user(firm, "acl_r2_10_parse_admin")
        admin.is_superuser = True
        admin.save(update_fields=["is_superuser"])
        rel = "document_parsing/uploads/admin-owner.pdf"
        DocumentParsingTask.objects.create(file_name="admin-owner.pdf", file_path=rel, created_by=None)

        assert _decision(admin, rel).allowed is True

    def test_owner_task_allowed_for_owner_denied_for_other(self) -> None:
        from apps.document_parsing.models import DocumentParsingTask

        firm = LawFirm.objects.create(name="ACL-R2-10-律所-3")
        owner = _media_user(firm, "acl_r2_10_parse_owner")
        other = _media_user(firm, "acl_r2_10_parse_other")
        rel = "document_parsing/uploads/owned.pdf"
        DocumentParsingTask.objects.create(file_name="owned.pdf", file_path=rel, created_by=owner)

        assert _decision(owner, rel).allowed is True
        assert _decision(other, rel).allowed is False


@pytest.mark.django_db
class TestDocumentRecognitionNullOwner:
    def test_null_owner_task_denied_for_regular_user(self) -> None:
        from apps.document_recognition.models import DocumentRecognitionTask

        firm = LawFirm.objects.create(name="ACL-R2-10-律所-4")
        user = _media_user(firm, "acl_r2_10_recog_user")
        rel = "document_recognition/null-owner.pdf"
        DocumentRecognitionTask.objects.create(file_path=rel, original_filename="null-owner.pdf", created_by=None)

        decision = _decision(user, rel)
        assert decision.allowed is False
        assert decision.reason == "document_recognition_unowned_task"

    def test_owner_task_allowed_for_owner(self) -> None:
        from apps.document_recognition.models import DocumentRecognitionTask

        firm = LawFirm.objects.create(name="ACL-R2-10-律所-5")
        owner = _media_user(firm, "acl_r2_10_recog_owner")
        rel = "document_recognition/owned.pdf"
        DocumentRecognitionTask.objects.create(file_path=rel, original_filename="owned.pdf", created_by=owner)

        assert _decision(owner, rel).allowed is True


@pytest.mark.django_db
class TestLegalResearchOwnership:
    def _make_result(self, *, firm: LawFirm, owner: Lawyer) -> tuple[Any, str]:
        from apps.legal_research.models import LegalResearchResult, LegalResearchTask

        # 证书密码用变量占位，避免在测试源码里写静态口令字面量
        placeholder_value = "not-a-real-credential"
        credential = AccountCredential.objects.create(
            lawyer=owner,
            site_name="weike",
            url="https://example.invalid",
            account="acct",
            password=placeholder_value,
        )
        task = LegalResearchTask.objects.create(
            created_by=owner, credential=credential, keyword="合同", case_summary="案情"
        )
        rel = "legal_research/materials/case-a.pdf"
        result = LegalResearchResult.objects.create(task=task, source_doc_id="doc-1", pdf_file=rel)
        return result, rel

    def test_same_firm_colleague_denied(self) -> None:
        firm = LawFirm.objects.create(name="ACL-R2-10-律所-6")
        owner = _media_user(firm, "acl_r2_10_lr_owner")
        colleague = _media_user(firm, "acl_r2_10_lr_colleague")
        _result, rel = self._make_result(firm=firm, owner=owner)

        decision = _decision(colleague, rel)
        assert decision.allowed is False
        assert decision.reason == "legal_research_same_firm_not_shared"

    def test_owner_and_superuser_allowed(self) -> None:
        firm = LawFirm.objects.create(name="ACL-R2-10-律所-7")
        owner = _media_user(firm, "acl_r2_10_lr_owner2")
        admin = _media_user(firm, "acl_r2_10_lr_admin")
        admin.is_superuser = True
        admin.save(update_fields=["is_superuser"])
        _result, rel = self._make_result(firm=firm, owner=owner)

        assert _decision(owner, rel).allowed is True
        assert _decision(admin, rel).allowed is True


@pytest.mark.django_db
class TestClientDocsDbAttribution:
    """V2-new-2 / V2-new-4：客户证件目录前缀登记 + 去按路径段放行。"""

    @staticmethod
    def _view_client_user(username: str) -> Lawyer:
        from django.contrib.auth.models import Permission

        firm = LawFirm.objects.create(name=f"ACL-R2-10-律所-{username}")
        user = _media_user(firm, username)
        perm = Permission.objects.get(content_type__app_label="client", codename="view_client")
        user.user_permissions.add(perm)
        return user

    def test_client_identity_docs_registered_doc_allowed(self) -> None:
        from apps.client.models import Client, ClientIdentityDoc

        user = self._view_client_user("acl_r2_10_identity_doc_ok")
        client = Client.objects.create(name="ACL-R2-10-证件客户", client_type=Client.NATURAL)
        rel = "client_identity_docs/acl_placeholder_id_card.pdf"
        ClientIdentityDoc.objects.create(client=client, doc_type=ClientIdentityDoc.ID_CARD, file_path=rel)

        decision = _decision(user, rel)
        assert decision.allowed is True
        assert decision.reason == "client_identity_doc"

    def test_client_identity_docs_unregistered_doc_denied(self) -> None:
        user = self._view_client_user("acl_r2_10_identity_doc_deny")

        decision = _decision(user, "client_identity_docs/unregistered_placeholder.pdf")
        assert decision.allowed is False
        assert decision.reason == "client_docs_unmapped"

    def test_client_docs_unregistered_file_in_existing_client_dir_denied(self) -> None:
        from apps.client.models import Client

        user = self._view_client_user("acl_r2_10_client_dir_deny")
        client = Client.objects.create(name="ACL-R2-10-目录客户", client_type=Client.NATURAL)
        rel = f"client_docs/{client.pk}/unregistered_placeholder.pdf"

        decision = _decision(user, rel)
        assert decision.allowed is False
        assert decision.reason == "client_docs_unmapped"

    def test_client_docs_registered_doc_allowed(self) -> None:
        from apps.client.models import Client, ClientIdentityDoc

        user = self._view_client_user("acl_r2_10_client_dir_ok")
        client = Client.objects.create(name="ACL-R2-10-登记客户", client_type=Client.NATURAL)
        rel = f"client_docs/{client.pk}/registered_placeholder.pdf"
        ClientIdentityDoc.objects.create(client=client, doc_type=ClientIdentityDoc.BUSINESS_LICENSE, file_path=rel)

        decision = _decision(user, rel)
        assert decision.allowed is True
        assert decision.reason == "client_identity_doc"

    def test_client_docs_registered_doc_denied_without_view_client_perm(self) -> None:
        from apps.client.models import Client, ClientIdentityDoc

        firm = LawFirm.objects.create(name="ACL-R2-10-律所-无权限")
        user = _media_user(firm, "acl_r2_10_no_view_perm")
        client = Client.objects.create(name="ACL-R2-10-无权限客户", client_type=Client.NATURAL)
        rel = f"client_docs/{client.pk}/perm_placeholder.pdf"
        ClientIdentityDoc.objects.create(client=client, doc_type=ClientIdentityDoc.BUSINESS_LICENSE, file_path=rel)

        decision = _decision(user, rel)
        assert decision.allowed is False
        assert decision.reason == "client_docs_perm_denied"


@pytest.mark.django_db
class TestCourtSmsUnboundOwnership:
    """未绑案法院短信媒体：仅管理员或创建人本人可读（旁路同步收紧）。"""

    @staticmethod
    def _make_sms(rel: str, *, created_by: Any = None) -> Any:
        from django.utils import timezone

        from apps.automation.models import CourtSMS, CourtSMSStatus

        return CourtSMS.objects.create(
            content="【法院】送达通知",
            received_at=timezone.now(),
            status=CourtSMSStatus.PENDING,
            document_file_paths=[rel],
            case=None,
            created_by=created_by,
        )

    def test_unbound_sms_document_owner_and_admin_allowed_other_denied(self) -> None:
        firm = LawFirm.objects.create(name="ACL-COURT-SMS-律所-1")
        owner = _media_user(firm, "acl_court_sms_owner")
        other = _media_user(firm, "acl_court_sms_other")
        admin = _media_user(firm, "acl_court_sms_admin")
        admin.is_admin = True
        admin.save(update_fields=["is_admin"])
        rel = "automation/uploads/court-sms-owned.pdf"
        self._make_sms(rel, created_by=owner)

        assert _decision(owner, rel).allowed is True
        assert _decision(owner, rel).reason == "court_sms_owner"
        assert _decision(admin, rel).allowed is True
        denied = _decision(other, rel)
        assert denied.allowed is False
        assert denied.reason == "court_sms_document_denied"

    def test_unbound_unowned_sms_document_admin_only(self) -> None:
        firm = LawFirm.objects.create(name="ACL-COURT-SMS-律所-2")
        user = _media_user(firm, "acl_court_sms_user")
        admin = _media_user(firm, "acl_court_sms_admin2")
        admin.is_admin = True
        admin.save(update_fields=["is_admin"])
        rel = "automation/uploads/court-sms-unowned.pdf"
        self._make_sms(rel, created_by=None)

        assert _decision(user, rel).allowed is False
        assert _decision(admin, rel).allowed is True

    def test_court_sms_entry_unbound_owner_and_admin_only(self) -> None:
        firm = LawFirm.objects.create(name="ACL-COURT-SMS-律所-3")
        owner = _media_user(firm, "acl_court_sms_entry_owner")
        other = _media_user(firm, "acl_court_sms_entry_other")
        admin = _media_user(firm, "acl_court_sms_entry_admin")
        admin.is_admin = True
        admin.save(update_fields=["is_admin"])
        sms = self._make_sms("automation/uploads/court-sms-entry.pdf", created_by=owner)
        rel = f"court_sms/entry/{sms.pk}/document.pdf"

        assert _decision(owner, rel).allowed is True
        assert _decision(admin, rel).allowed is True
        denied = _decision(other, rel)
        assert denied.allowed is False
        assert denied.reason == "court_sms_entry_denied"
