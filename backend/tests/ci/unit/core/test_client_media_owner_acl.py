"""客户证件 / 工商报告行级 ACL（按 ``Client.owner`` 负责人隔离）回归。

2026-12-30 owner 决定：在保留 ``client.view_client`` 功能权限前置的前提下，
``_CLIENT_MEDIA_ROOTS`` 的媒体访问按客户负责人收紧：

- 负责人本人 / 管理员（``is_admin`` 或 ``is_superuser``）可读；
- 非负责人（即使有 ``client.view_client``）拒绝，原因码 ``client_media_not_owner``；
- 存量客户 ``owner`` 为空保持原功能权限行为（不破坏存量访问）；
- 无 ``client.view_client`` 仍按原原因码拒绝（功能权限不被 owner 规则绕过）；
- ``CLIENT_MEDIA_REQUIRE_CASE_ACCESS`` 开启时 owner 规则与案件范围规则叠加生效。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from django.contrib.auth.models import Permission
from django.test import RequestFactory, override_settings

import apiSystem.media_acl as media_acl
from apiSystem.media_acl import authorize_media_access
from apps.automation.models import GsxtReportTask
from apps.client.models import Client, ClientIdentityDoc, PropertyClue, PropertyClueAttachment
from apps.client.services.client_access_policy import ClientAccessPolicy
from apps.client.services.client_identity_doc_service import ClientIdentityDocService
from apps.core.exceptions import ForbiddenError
from apps.organization.models import LawFirm, Lawyer


def _firm() -> LawFirm:
    return LawFirm.objects.create(name=f"ACL-owner-{uuid4().hex[:10]}")


def _user(
    firm: LawFirm,
    *,
    is_admin: bool = False,
    is_superuser: bool = False,
    view_client: bool = True,
    change_client: bool = False,
) -> Lawyer:
    user = Lawyer.objects.create_user(username=f"acl-{uuid4().hex[:12]}", password=None, law_firm=firm)
    if is_admin or is_superuser:
        user.is_admin = is_admin
        user.is_superuser = is_superuser
        user.save(update_fields=["is_admin", "is_superuser"])
    if view_client:
        user.user_permissions.add(Permission.objects.get(content_type__app_label="client", codename="view_client"))
    if change_client:
        user.user_permissions.add(Permission.objects.get(content_type__app_label="client", codename="change_client"))
    return user


def _decision(user: Any, rel: str) -> Any:
    request = RequestFactory().get(f"/media/{rel}")
    request.user = user
    return authorize_media_access(request=request, user=user, rel_path=rel, abs_path=Path("/tmp") / rel)


def _registered_doc(*, owner: Lawyer | None, rel: str, client_type: str = Client.NATURAL) -> ClientIdentityDoc:
    legal_rep = "测试负责人" if client_type == Client.LEGAL else ""
    client = Client.objects.create(
        name=f"客户-{uuid4().hex[:8]}",
        client_type=client_type,
        legal_representative=legal_rep,
        owner=owner,
    )
    doc_type = ClientIdentityDoc.ID_CARD if client_type == Client.NATURAL else ClientIdentityDoc.BUSINESS_LICENSE
    return ClientIdentityDoc.objects.create(client=client, doc_type=doc_type, file_path=rel)


@pytest.mark.django_db
class TestClientDocsOwnerAcl:
    @pytest.mark.parametrize("prefix", ["client_docs", "client_identity_docs"])
    def test_owner_allowed_non_owner_denied(self, prefix: str) -> None:
        firm = _firm()
        owner = _user(firm)
        colleague = _user(firm)
        rel = f"{prefix}/owner_acl_{uuid4().hex[:8]}.pdf"
        _registered_doc(owner=owner, rel=rel)

        owner_decision = _decision(owner, rel)
        assert owner_decision.allowed is True
        assert owner_decision.reason == "client_media_owner"

        denied = _decision(colleague, rel)
        assert denied.allowed is False
        assert denied.reason == "client_media_not_owner"

    def test_unassigned_owner_keeps_legacy_view_client_behavior(self) -> None:
        firm = _firm()
        colleague = _user(firm)
        rel = f"client_docs/unassigned_{uuid4().hex[:8]}.pdf"
        _registered_doc(owner=None, rel=rel)

        decision = _decision(colleague, rel)
        assert decision.allowed is True
        assert decision.reason == "client_identity_doc"

    @pytest.mark.parametrize(
        ("is_admin", "is_superuser"),
        [(True, False), (False, True), (True, True)],
    )
    def test_admin_allowed_even_when_not_owner(self, is_admin: bool, is_superuser: bool) -> None:
        firm = _firm()
        owner = _user(firm)
        admin = _user(firm, is_admin=is_admin, is_superuser=is_superuser)
        rel = f"client_docs/admin_{uuid4().hex[:8]}.pdf"
        _registered_doc(owner=owner, rel=rel)

        decision = _decision(admin, rel)
        assert decision.allowed is True

    def test_owner_without_view_client_perm_still_denied(self) -> None:
        firm = _firm()
        owner_no_perm = _user(firm, view_client=False)
        rel = f"client_docs/no_perm_{uuid4().hex[:8]}.pdf"
        _registered_doc(owner=owner_no_perm, rel=rel)

        decision = _decision(owner_no_perm, rel)
        assert decision.allowed is False
        assert decision.reason == "client_docs_perm_denied"

    def test_non_owner_without_view_client_perm_keeps_perm_reason(self) -> None:
        firm = _firm()
        owner = _user(firm)
        no_perm = _user(firm, view_client=False)
        rel = f"client_identity_docs/no_perm_{uuid4().hex[:8]}.pdf"
        _registered_doc(owner=owner, rel=rel)

        decision = _decision(no_perm, rel)
        assert decision.allowed is False
        assert decision.reason == "client_docs_perm_denied"


@pytest.mark.django_db
class TestClientIdCardsOwnerAcl:
    def test_owner_allowed_non_owner_denied(self) -> None:
        firm = _firm()
        owner = _user(firm)
        colleague = _user(firm)
        rel = f"client_id_cards/merged_{uuid4().hex[:8]}.pdf"
        _registered_doc(owner=owner, rel=rel)

        owner_decision = _decision(owner, rel)
        assert owner_decision.allowed is True
        assert owner_decision.reason == "client_media_owner"

        denied = _decision(colleague, rel)
        assert denied.allowed is False
        assert denied.reason == "client_media_not_owner"

    def test_unassigned_owner_keeps_legacy_behavior(self) -> None:
        firm = _firm()
        colleague = _user(firm)
        rel = f"client_id_cards/merged_{uuid4().hex[:8]}.pdf"
        _registered_doc(owner=None, rel=rel)

        decision = _decision(colleague, rel)
        assert decision.allowed is True
        assert decision.reason == "client_id_cards"

    def test_admin_allowed(self) -> None:
        firm = _firm()
        owner = _user(firm)
        admin = _user(firm, is_admin=True)
        rel = f"client_id_cards/merged_{uuid4().hex[:8]}.pdf"
        _registered_doc(owner=owner, rel=rel)

        assert _decision(admin, rel).allowed is True


@pytest.mark.django_db
class TestGsxtReportsOwnerAcl:
    @staticmethod
    def _task(*, owner: Lawyer | None, rel: str) -> GsxtReportTask:
        client = Client.objects.create(
            name=f"企业客户-{uuid4().hex[:8]}",
            client_type=Client.LEGAL,
            legal_representative="测试法人",
            owner=owner,
        )
        return GsxtReportTask.objects.create(
            client=client,
            company_name=client.name,
            report_file=rel,
        )

    def test_owner_allowed_non_owner_denied(self) -> None:
        firm = _firm()
        owner = _user(firm)
        colleague = _user(firm)
        rel = f"gsxt_reports/report_{uuid4().hex[:8]}.pdf"
        self._task(owner=owner, rel=rel)

        owner_decision = _decision(owner, rel)
        assert owner_decision.allowed is True
        assert owner_decision.reason == "client_media_owner"

        denied = _decision(colleague, rel)
        assert denied.allowed is False
        assert denied.reason == "client_media_not_owner"

    def test_unassigned_owner_keeps_legacy_behavior(self) -> None:
        firm = _firm()
        colleague = _user(firm)
        rel = f"gsxt_reports/report_{uuid4().hex[:8]}.pdf"
        self._task(owner=None, rel=rel)

        decision = _decision(colleague, rel)
        assert decision.allowed is True
        assert decision.reason == "gsxt_report_client_perm"

    def test_admin_allowed(self) -> None:
        firm = _firm()
        owner = _user(firm)
        admin = _user(firm, is_superuser=True)
        rel = f"gsxt_reports/report_{uuid4().hex[:8]}.pdf"
        self._task(owner=owner, rel=rel)

        assert _decision(admin, rel).allowed is True


@pytest.mark.django_db
class TestPropertyClueAttachmentOwnerAcl:
    @staticmethod
    def _attachment(*, owner: Lawyer | None, rel: str) -> PropertyClueAttachment:
        client = Client.objects.create(
            name=f"线索客户-{uuid4().hex[:8]}",
            client_type=Client.NATURAL,
            owner=owner,
        )
        clue = PropertyClue.objects.create(client=client, clue_type=PropertyClue.BANK, content="")
        return PropertyClueAttachment.objects.create(property_clue=clue, file_path=rel, file_name="evidence.pdf")

    def test_owner_allowed_non_owner_denied(self) -> None:
        firm = _firm()
        owner = _user(firm)
        colleague = _user(firm)
        rel = f"property_clue_attachments/{uuid4().hex[:8]}/evidence.pdf"
        self._attachment(owner=owner, rel=rel)

        owner_decision = _decision(owner, rel)
        assert owner_decision.allowed is True
        assert owner_decision.reason == "client_media_owner"

        denied = _decision(colleague, rel)
        assert denied.allowed is False
        assert denied.reason == "client_media_not_owner"

    def test_unassigned_owner_keeps_legacy_behavior(self) -> None:
        firm = _firm()
        colleague = _user(firm)
        rel = f"property_clue_attachments/{uuid4().hex[:8]}/evidence.pdf"
        self._attachment(owner=None, rel=rel)

        decision = _decision(colleague, rel)
        assert decision.allowed is True
        assert decision.reason == "property_clue_attachment"


@pytest.mark.django_db
class TestOwnerWithCaseScope:
    def test_owner_still_requires_visible_case_when_scope_enabled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        firm = _firm()
        owner = _user(firm)
        rel = f"client_docs/case_scope_{uuid4().hex[:8]}.pdf"
        _registered_doc(owner=owner, rel=rel)
        monkeypatch.setattr(media_acl, "_client_has_visible_case", lambda _ctx, _client_id: False)

        with override_settings(CLIENT_MEDIA_REQUIRE_CASE_ACCESS=True):
            decision = _decision(owner, rel)
        assert decision.allowed is False
        assert decision.reason == "client_media_case_denied"

    def test_owner_with_visible_case_allowed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        firm = _firm()
        owner = _user(firm)
        rel = f"client_docs/case_scope_{uuid4().hex[:8]}.pdf"
        _registered_doc(owner=owner, rel=rel)
        monkeypatch.setattr(media_acl, "_client_has_visible_case", lambda _ctx, _client_id: True)

        with override_settings(CLIENT_MEDIA_REQUIRE_CASE_ACCESS=True):
            decision = _decision(owner, rel)
        assert decision.allowed is True
        assert decision.reason == "client_media_owner"

    def test_non_owner_denied_before_case_scope(self, monkeypatch: pytest.MonkeyPatch) -> None:
        firm = _firm()
        owner = _user(firm)
        colleague = _user(firm)
        rel = f"client_docs/case_scope_{uuid4().hex[:8]}.pdf"
        _registered_doc(owner=owner, rel=rel)
        monkeypatch.setattr(media_acl, "_client_has_visible_case", lambda _ctx, _client_id: True)

        with override_settings(CLIENT_MEDIA_REQUIRE_CASE_ACCESS=True):
            decision = _decision(colleague, rel)
        assert decision.allowed is False
        assert decision.reason == "client_media_not_owner"


class TestClientAccessPolicyRowLevel:
    def test_policy_matrix(self) -> None:
        from types import SimpleNamespace

        policy = ClientAccessPolicy()
        owner_obj = SimpleNamespace(id=7, is_authenticated=True, is_admin=False, is_superuser=False)
        colleague = SimpleNamespace(id=8, is_authenticated=True, is_admin=False, is_superuser=False)
        admin = SimpleNamespace(id=9, is_authenticated=True, is_admin=True, is_superuser=False)
        assigned = SimpleNamespace(owner_id=7)
        unassigned = SimpleNamespace(owner_id=None)

        assert policy.can_view_client(owner_obj, assigned) is True
        assert policy.can_view_client(colleague, assigned) is False
        assert policy.can_view_client(colleague, unassigned) is True
        assert policy.can_view_client(admin, assigned) is True
        assert policy.can_view_client(None, unassigned) is False


@pytest.mark.django_db
class TestIdentityDocServiceOwnerCheck:
    def test_get_identity_doc_owner_allowed_non_owner_denied(self) -> None:
        firm = _firm()
        owner = _user(firm)
        colleague = _user(firm)
        doc = _registered_doc(owner=owner, rel=f"client_docs/identity_owner_{uuid4().hex[:8]}.pdf")

        assert ClientIdentityDocService().get_identity_doc(doc.pk, user=owner).pk == doc.pk
        with pytest.raises(ForbiddenError, match="无权限查看客户证件"):
            ClientIdentityDocService().get_identity_doc(doc.pk, user=colleague)

    def test_get_identity_doc_unassigned_owner_allowed(self) -> None:
        firm = _firm()
        colleague = _user(firm)
        doc = _registered_doc(owner=None, rel=f"client_docs/identity_unassigned_{uuid4().hex[:8]}.pdf")

        assert ClientIdentityDocService().get_identity_doc(doc.pk, user=colleague).pk == doc.pk

    def test_add_identity_doc_checks_owner(self) -> None:
        firm = _firm()
        owner = _user(firm, change_client=True)
        colleague = _user(firm, change_client=True)
        client = Client.objects.create(name=f"添加证件客户-{uuid4().hex[:8]}", client_type=Client.NATURAL, owner=owner)

        with pytest.raises(ForbiddenError, match="无权限添加客户证件"):
            ClientIdentityDocService().add_identity_doc(
                client_id=client.pk, doc_type=ClientIdentityDoc.ID_CARD, file_path="", user=colleague
            )

        doc = ClientIdentityDocService().add_identity_doc(
            client_id=client.pk, doc_type=ClientIdentityDoc.ID_CARD, file_path="", user=owner
        )
        assert doc.client_id == client.pk

    def test_owner_without_perm_still_denied(self) -> None:
        firm = _firm()
        owner_no_perm = _user(firm, view_client=False)
        doc = _registered_doc(owner=owner_no_perm, rel=f"client_docs/identity_noperm_{uuid4().hex[:8]}.pdf")

        with pytest.raises(ForbiddenError, match="无权限查看客户证件"):
            ClientIdentityDocService().get_identity_doc(doc.pk, user=owner_no_perm)
