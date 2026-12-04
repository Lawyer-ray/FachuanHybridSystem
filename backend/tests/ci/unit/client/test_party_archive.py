"""归档/反归档与 360 详情扩字段的契约门禁。

当事人 360 的 GET /clients/{id} 只加字段不删旧字段；归档是软下架：
默认 /clients/paged 不出现，include_archived=true 才回，详情仍可读。
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from django.utils import timezone

from apps.cases.models import CaseParty
from apps.client.models import Client
from apps.contracts.models import ContractParty
from apps.organization.models import Lawyer
from apps.testing.factories import CaseFactory, ClientFactory, ClientIdentityDocFactory, ContractFactory

PAGED_URL = "/api/v1/client/clients/paged"
DETAIL_URL = "/api/v1/client/clients/{client_id}"
ARCHIVE_URL = "/api/v1/client/clients/{client_id}/archive"


def _paged_ids(api, **params: object) -> set[int]:
    resp = api.get(PAGED_URL, params)
    assert resp.status_code == 200, resp.content
    return {item["id"] for item in resp.json()["items"]}


@pytest.mark.django_db
def test_detail_exposes_party_fields_without_dropping_old_ones(authenticated_client):
    client = ClientFactory(name="360当事人", client_type=Client.NATURAL, phone="138****0000")
    CaseParty.objects.create(case=CaseFactory(name="360案件"), client=client, legal_status="plaintiff")
    ContractParty.objects.create(contract=ContractFactory(name="360合同"), client=client)
    expiry = timezone.localdate() + timedelta(days=365)
    ClientIdentityDocFactory(client=client, expiry_date=expiry)

    resp = authenticated_client.get(DETAIL_URL.format(client_id=client.pk))
    assert resp.status_code == 200, resp.content
    data = resp.json()

    # 旧字段仍在（MCP 消费）
    assert data["name"] == "360当事人"
    assert data["client_type_label"] == "自然人"
    # 新字段
    assert data["case_count"] == 1
    assert data["contract_count"] == 1
    assert data["identity_doc_status"] == "complete"
    assert data["archived_at"] is None
    assert data["created_at"] and data["updated_at"]
    assert data["identity_docs"][0]["doc_type_label"] == "身份证"
    assert data["identity_docs"][0]["expiry_date"] == expiry.isoformat()


@pytest.mark.django_db
def test_archive_hides_from_default_list_and_detail_keeps_flag(authenticated_client):
    client = ClientFactory(name="待归档当事人", client_type=Client.NATURAL)
    assert client.pk in _paged_ids(authenticated_client)

    resp = authenticated_client.post(ARCHIVE_URL.format(client_id=client.pk))
    assert resp.status_code == 200, resp.content
    assert resp.json() == {"ok": True}

    client.refresh_from_db()
    archived_at = client.archived_at
    assert archived_at is not None

    assert client.pk not in _paged_ids(authenticated_client)
    assert client.pk in _paged_ids(authenticated_client, include_archived=True)

    detail = authenticated_client.get(DETAIL_URL.format(client_id=client.pk)).json()
    assert datetime.fromisoformat(detail["archived_at"]) == archived_at


@pytest.mark.django_db
def test_unarchive_restores_default_list(authenticated_client):
    client = ClientFactory(name="恢复当事人", client_type=Client.NATURAL)
    assert authenticated_client.post(ARCHIVE_URL.format(client_id=client.pk)).status_code == 200
    assert client.pk not in _paged_ids(authenticated_client)

    resp = authenticated_client.delete(ARCHIVE_URL.format(client_id=client.pk))
    assert resp.status_code == 200, resp.content
    assert resp.json() == {"ok": True}

    client.refresh_from_db()
    assert client.archived_at is None
    assert client.pk in _paged_ids(authenticated_client)


@pytest.mark.django_db
def test_archive_is_idempotent(authenticated_client):
    client = ClientFactory(name="重复归档当事人", client_type=Client.NATURAL)
    assert authenticated_client.post(ARCHIVE_URL.format(client_id=client.pk)).status_code == 200
    client.refresh_from_db()
    first_archived_at = client.archived_at
    assert first_archived_at is not None

    assert authenticated_client.post(ARCHIVE_URL.format(client_id=client.pk)).status_code == 200
    client.refresh_from_db()
    assert client.archived_at == first_archived_at

    assert authenticated_client.delete(ARCHIVE_URL.format(client_id=client.pk)).status_code == 200
    assert authenticated_client.delete(ARCHIVE_URL.format(client_id=client.pk)).status_code == 200
    client.refresh_from_db()
    assert client.archived_at is None


@pytest.mark.django_db
def test_archive_missing_client_404(authenticated_client):
    resp = authenticated_client.post(ARCHIVE_URL.format(client_id=999999))
    assert resp.status_code == 404


@pytest.mark.django_db
def test_archive_requires_change_permission(db):
    from django.test import Client as TestClient

    user = Lawyer.objects.create_user(username="no-client-perm", password="testpass123")
    client = ClientFactory(name="无权限归档当事人", client_type=Client.NATURAL)
    api = TestClient()
    api.force_login(user)

    resp = api.post(ARCHIVE_URL.format(client_id=client.pk))
    assert resp.status_code == 403
    assert Client.objects.get(pk=client.pk).archived_at is None

    # 读也要 view_client：无权限用户不能借分页/详情绕过
    assert api.get(PAGED_URL).status_code == 403
    assert api.get(DETAIL_URL.format(client_id=client.pk)).status_code == 403
