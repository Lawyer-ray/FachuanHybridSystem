"""第二波安全修复回归：客户负责人行级 ACL 与既有客户 PII 披露收紧。

覆盖（全部用虚构占位数据，证件号为拼接构造的占位串）：
- 059-be-client-1：update_client / delete_client 对非负责人做 Client.owner 行级拒绝；
  create_client 落库时把 owner 设为当前 Lawyer（真实 Lawyer 实例才写，mock 不写）。
- 059-be-client-2：客户列表 / 当事人库 / 当事人检索按 Client.owner 收敛可见范围
  （非管理员只见本人负责 + 存量 owner 为空）。
- 060-be-client-1 / 058-be-client-2：财产线索 get / list / create / delete_attachment
  按 clue.client.owner 拒绝跨负责人访问（含附件按裸 attachment_id 跨负责人删除）。
- 058-be-client-1 / 061-be-client-1：enrich_parties 的既有客户档案（证件号/地址/电话）
  仅在 client.view_client 且 ClientAccessPolicy.can_view_client 通过时披露，否则 fail-closed。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from django.contrib.auth.models import Permission

from apps.client.models import Client, PropertyClue, PropertyClueAttachment
from apps.client.services.client_enterprise_prefill_service import ClientEnterprisePrefillService
from apps.client.services.client_mutation_service import ClientMutationService
from apps.client.services.client_query_builder import ClientQueryBuilder
from apps.client.services.property_clue_service import PropertyClueService
from apps.core.exceptions import ForbiddenError
from apps.organization.models import LawFirm, Lawyer

_RAW_ID = "110101" + "19900101" + "1234"
_RAW_PHONE = "138" + "1234" + "5678"


def _lawyer(
    *, view: bool = True, change: bool = False, delete: bool = False, add: bool = False, admin: bool = False
) -> Lawyer:
    firm = LawFirm.objects.create(name=f"ACL2-{uuid4().hex[:10]}")
    user = Lawyer.objects.create_user(username=f"acl2-{uuid4().hex[:12]}", password=None, law_firm=firm)
    if admin:
        user.is_admin = True
        user.is_superuser = True
        user.save(update_fields=["is_admin", "is_superuser"])
    for codename, granted in (
        ("view_client", view),
        ("change_client", change),
        ("delete_client", delete),
        ("add_client", add),
    ):
        if granted:
            user.user_permissions.add(Permission.objects.get(content_type__app_label="client", codename=codename))
    return user


def _client(*, owner: Lawyer | None, name: str | None = None) -> Client:
    return Client.objects.create(name=name or f"虚构当事人-{uuid4().hex[:8]}", client_type=Client.NATURAL, owner=owner)


# ── 059-be-client-1：客户更新/删除行级校验 + 创建落 owner ───────────────────


@pytest.mark.django_db
class TestClientMutationOwnerAcl:
    def test_update_other_owner_forbidden(self) -> None:
        owner = _lawyer(change=True)
        colleague = _lawyer(view=True, change=True)
        client = _client(owner=owner)

        with pytest.raises(ForbiddenError, match="无权限更新该客户"):
            ClientMutationService().update_client(client_id=client.id, data={"name": "被改"}, user=colleague)

        client.refresh_from_db()
        assert client.name != "被改"

    def test_delete_other_owner_forbidden(self) -> None:
        owner = _lawyer()
        colleague = _lawyer(view=True, delete=True)
        client = _client(owner=owner)

        with pytest.raises(ForbiddenError, match="无权限删除该客户"):
            ClientMutationService().delete_client(client_id=client.id, user=colleague)

        assert Client.objects.filter(pk=client.pk).exists()

    def test_admin_can_update_other_owner(self) -> None:
        owner = _lawyer()
        admin = _lawyer(admin=True)
        client = _client(owner=owner)

        result = ClientMutationService().update_client(client_id=client.id, data={"name": "管理员改"}, user=admin)
        assert result.name == "管理员改"

    def test_create_client_sets_owner_to_current_lawyer(self) -> None:
        creator = _lawyer(change=True, add=True)
        created = ClientMutationService().create_client(
            data={"name": "新建当事人", "client_type": Client.NATURAL}, user=creator
        )
        created.refresh_from_db()
        assert created.owner_id == creator.id

    def test_create_client_with_mock_user_leaves_owner_null(self) -> None:
        mock_policy = MagicMock()
        # 非真实 Lawyer（内部/单测 mock）不写 owner，保持存量兼容
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(ClientMutationService, "access_policy", property(lambda self: mock_policy))
            created = ClientMutationService().create_client(
                data={"name": "内部建当事人", "client_type": Client.NATURAL}, user=MagicMock()
            )
        assert created.owner_id is None


# ── 059-be-client-2：列表/当事人库/检索按 owner 收敛 ─────────────────────────


@pytest.mark.django_db
class TestClientListOwnerScope:
    def test_party_list_hides_other_owner_clients(self, client: Any) -> None:
        owner = _lawyer(view=True)
        colleague = _lawyer(view=True)
        mine = _client(owner=owner, name="我的当事人")
        tasks = _client(owner=colleague, name="别人当事人")
        legacy = _client(owner=None, name="存量无主当事人")

        # 用 facade 真实路径（user 透传 builder）
        client.force_login(colleague)
        resp = client.get("/api/v1/client/clients/paged", {"page_size": 100})
        assert resp.status_code == 200
        names = {item["name"] for item in resp.json()["items"]}
        assert names == {"别人当事人", "存量无主当事人"}
        # 别人的客户既不在 items，也不在 facets 计数里
        assert resp.json()["total"] == 2
        assert resp.json()["facets"]["total"] == 2
        assert "我的当事人" not in names
        assert tasks.pk == next(i["id"] for i in resp.json()["items"] if i["name"] == "别人当事人")
        assert mine.pk not in {i["id"] for i in resp.json()["items"]}
        assert legacy.pk in {i["id"] for i in resp.json()["items"]}

    def test_list_clients_and_search_scope(self, client: Any) -> None:
        owner = _lawyer(view=True)
        colleague = _lawyer(view=True)
        _client(owner=owner, name="甲当事人")
        _client(owner=colleague, name="乙当事人")

        client.force_login(colleague)
        list_resp = client.get("/api/v1/client/clients", {"limit": 100})
        assert list_resp.status_code == 200
        assert [c["name"] for c in list_resp.json()] == ["乙当事人"]

        search_resp = client.get("/api/v1/client/parties/search", {"keyword": "当事人"})
        assert search_resp.status_code == 200
        assert [c["name"] for c in search_resp.json()] == ["乙当事人"]

    def test_admin_sees_all_owners(self, client: Any) -> None:
        owner = _lawyer()
        admin = _lawyer(admin=True)
        _client(owner=owner, name="甲当事人")
        _client(owner=admin, name="乙当事人")

        client.force_login(admin)
        resp = client.get("/api/v1/client/clients/paged", {"page_size": 100})
        assert {i["name"] for i in resp.json()["items"]} == {"甲当事人", "乙当事人"}

    def test_builder_owner_scope_direct(self) -> None:
        owner = _lawyer()
        other = _lawyer()
        mine = _client(owner=owner, name="builder-我的")
        _client(owner=other, name="builder-别人")
        legacy = _client(owner=None, name="builder-无主")

        ids = set(ClientQueryBuilder().build_party_queryset(user=owner).values_list("id", flat=True))
        assert ids == {mine.id, legacy.id}


# ── 060-be-client-1 / 058-be-client-2：财产线索行级 ACL ─────────────────────


@pytest.mark.django_db
class TestPropertyClueOwnerAcl:
    @staticmethod
    def _clue(owner: Lawyer) -> PropertyClue:
        return PropertyClue.objects.create(client=_client(owner=owner), clue_type="bank", content="户名:虚构")

    def test_get_clue_other_owner_forbidden(self) -> None:
        owner = _lawyer()
        colleague = _lawyer(view=True)
        clue = self._clue(owner)
        with pytest.raises(ForbiddenError):
            PropertyClueService().get_clue(clue.id, user=colleague)

    def test_list_clues_other_owner_forbidden(self) -> None:
        owner = _lawyer()
        colleague = _lawyer(view=True)
        clue = self._clue(owner)
        with pytest.raises(ForbiddenError):
            PropertyClueService().list_clues_by_client(clue.client_id, user=colleague)

    def test_create_clue_other_owner_forbidden(self) -> None:
        owner = _lawyer()
        colleague = _lawyer(view=True, change=True)
        client = _client(owner=owner)
        with pytest.raises(ForbiddenError):
            PropertyClueService().create_clue(
                client_id=client.id, data={"clue_type": "bank", "content": "x"}, user=colleague
            )

    def test_update_delete_clue_other_owner_forbidden(self) -> None:
        owner = _lawyer()
        colleague = _lawyer(view=True, change=True, delete=True)
        clue = self._clue(owner)
        svc = PropertyClueService()
        with pytest.raises(ForbiddenError):
            svc.update_clue(clue.id, {"content": "篡改"}, user=colleague)
        with pytest.raises(ForbiddenError):
            svc.delete_clue(clue.id, user=colleague)
        clue.refresh_from_db()
        assert clue.content != "篡改"

    def test_delete_other_owner_attachment_forbidden(self) -> None:
        owner = _lawyer()
        colleague = _lawyer(delete=True)
        clue = self._clue(owner)
        attachment = PropertyClueAttachment.objects.create(
            property_clue=clue, file_path="property_clue_attachments/x/a.pdf", file_name="a.pdf"
        )
        with pytest.raises(ForbiddenError):
            PropertyClueService().delete_attachment(attachment.id, user=colleague)
        assert PropertyClueAttachment.objects.filter(pk=attachment.pk).exists()

    def test_owner_can_read_clue_and_attachment(self) -> None:
        owner = _lawyer(view=True, change=True, delete=True)
        clue = self._clue(owner)
        attachment = PropertyClueAttachment.objects.create(
            property_clue=clue, file_path="property_clue_attachments/y/a.pdf", file_name="a.pdf"
        )
        svc = PropertyClueService()
        assert svc.get_clue(clue.id, user=owner).id == clue.id
        assert len(svc.list_clues_by_client(clue.client_id, user=owner)) == 1
        svc.delete_attachment(attachment.id, user=owner)
        assert not PropertyClueAttachment.objects.filter(pk=attachment.pk).exists()


# ── 058-be-client-1 / 061-be-client-1：enrich_parties PII 披露收紧 ──────────


@pytest.mark.django_db
class TestEnrichPartiesDisclosureAcl:
    @staticmethod
    def _service() -> ClientEnterprisePrefillService:
        return ClientEnterprisePrefillService(enterprise_data_service=MagicMock())

    def test_anonymous_or_unprivileged_user_gets_no_profile(self) -> None:
        existing = Client.objects.create(
            name="虚构企业甲",
            client_type=Client.LEGAL,
            legal_representative="代表甲",
            id_number="PLACEHOLDER" + "CREDIT0001",
            phone=_RAW_PHONE,
            address="虚构地址甲",
        )
        svc = self._service()
        no_perm = SimpleNamespace(
            id=1, is_authenticated=True, is_admin=False, is_superuser=False, has_perm=lambda _p: False
        )
        for user in (None, no_perm):
            result = svc.enrich_parties(parties=[{"name": "虚构企业甲", "entity_type": "legal"}], user=user)
            item = result["items"][0]
            assert item["outcome"] != "matched_existing"
            assert "existing" not in item or item["existing"] is None
            assert _RAW_PHONE not in str(result)
            assert existing.id_number not in str(result)

    def test_view_permission_but_not_owner_gets_no_profile(self) -> None:
        owner = _lawyer()
        colleague = _lawyer(view=True)
        existing = Client.objects.create(
            name="虚构企业乙",
            client_type=Client.LEGAL,
            legal_representative="代表乙",
            id_number="PLACEHOLDER" + "CREDIT0002",
            owner=owner,
        )
        result = self._service().enrich_parties(
            parties=[{"name": "虚构企业乙", "entity_type": "legal"}], user=colleague
        )
        item = result["items"][0]
        assert item["outcome"] != "matched_existing"
        assert existing.id_number not in str(result)

    def test_owner_with_view_permission_gets_profile(self) -> None:
        owner = _lawyer(view=True)
        Client.objects.create(
            name="虚构企业丙",
            client_type=Client.LEGAL,
            legal_representative="代表丙",
            id_number="PLACEHOLDER" + "CREDIT0003",
            owner=owner,
        )
        result = self._service().enrich_parties(parties=[{"name": "虚构企业丙", "entity_type": "legal"}], user=owner)
        item = result["items"][0]
        assert item["outcome"] == "matched_existing"
        assert item["existing"]["name"] == "虚构企业丙"

    def test_admin_with_view_permission_gets_profile(self) -> None:
        owner = _lawyer()
        admin = _lawyer(admin=True, view=True)
        Client.objects.create(
            name="虚构企业丁",
            client_type=Client.LEGAL,
            legal_representative="代表丁",
            id_number="PLACEHOLDER" + "CREDIT0004",
            owner=owner,
        )
        result = self._service().enrich_parties(parties=[{"name": "虚构企业丁", "entity_type": "legal"}], user=admin)
        assert result["items"][0]["outcome"] == "matched_existing"

    def test_api_passes_request_user_and_hides_profile_for_non_owner(self) -> None:
        import asyncio

        from apps.client.api import client_enterprise_api
        from apps.client.schemas import EnterprisePartyEnrichIn, EnterprisePartyEnrichPartyIn

        owner = _lawyer()
        colleague = _lawyer(view=True)
        Client.objects.create(
            name="虚构企业戊", client_type=Client.LEGAL, owner=owner, id_number="PLACEHOLDER" + "CREDIT0005"
        )
        svc = self._service()
        payload = EnterprisePartyEnrichIn(
            parties=[EnterprisePartyEnrichPartyIn(name="虚构企业戊", entity_type="legal")]
        )
        with patch.object(client_enterprise_api, "_get_prefill_service", return_value=svc):
            result = asyncio.run(
                client_enterprise_api.enrich_enterprise_parties(
                    request=SimpleNamespace(user=colleague, auth=None), payload=payload
                )
            )
        assert result.items[0].outcome != "matched_existing"
        assert "PLACEHOLDERCREDIT0005" not in str(result)
