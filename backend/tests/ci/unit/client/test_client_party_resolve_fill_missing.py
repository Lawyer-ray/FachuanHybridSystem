"""ClientPartyResolveService 字段透传与补空回归。"""

from __future__ import annotations

import pytest

from apps.client.models import Client
from apps.client.services.client_party_resolve_service import ClientPartyResolveService


@pytest.mark.django_db
class TestResolveFields:
    def test_new_client_writes_all_fields(self) -> None:
        resolved = ClientPartyResolveService().resolve(
            name="某虚构新公司",
            is_our_client=True,
            client_type="legal",
            id_number="91440101MA59TEST11",
            address="虚构地址甲11号",
            legal_representative="王某某",
        )
        assert resolved is not None and resolved.created is True
        client = Client.objects.get(pk=resolved.client_id)
        assert client.id_number == "91440101MA59TEST11"
        assert client.address == "虚构地址甲11号"
        assert client.legal_representative == "王某某"
        assert client.client_type == "legal"

    def test_hit_existing_fills_missing_only(self) -> None:
        existing = Client.objects.create(
            name="某虚构既有公司",
            client_type=Client.LEGAL,
            legal_representative="原代表",
            is_our_client=False,
        )
        resolved = ClientPartyResolveService().resolve(
            name="某虚构既有公司",
            is_our_client=True,
            id_number="91440101MA59TEST12",
            address="虚构地址乙12号",
            legal_representative="新代表",
            promote_our_client=False,
        )
        assert resolved is not None and resolved.created is False
        existing.refresh_from_db()
        assert existing.id_number == "91440101MA59TEST12"
        assert existing.address == "虚构地址乙12号"
        assert existing.legal_representative == "原代表"
        assert existing.is_our_client is False

    def test_hit_existing_skips_conflicting_id_number(self) -> None:
        Client.objects.create(name="占用信用代码公司", id_number="91440101MA59TEST13")
        existing = Client.objects.create(name="某虚构冲突公司", client_type=Client.LEGAL)
        resolved = ClientPartyResolveService().resolve(
            name="某虚构冲突公司",
            is_our_client=False,
            id_number="91440101MA59TEST13",
            promote_our_client=False,
        )
        assert resolved is not None
        existing.refresh_from_db()
        assert existing.id_number is None

    def test_promote_default_preserves_oa_behavior(self) -> None:
        existing = Client.objects.create(name="某虚构OA公司", is_our_client=False)
        ClientPartyResolveService().resolve(name="某虚构OA公司", is_our_client=True)
        existing.refresh_from_db()
        assert existing.is_our_client is True

    def test_fill_missing_for_client_returns_fields(self) -> None:
        existing = Client.objects.create(name="某虚构ID补空公司", client_type=Client.LEGAL)
        fields = ClientPartyResolveService().fill_missing_for_client(
            client_id=existing.pk,
            id_number="91440101MA59TEST14",
            address="虚构地址丙14号",
        )
        assert fields == ["address", "id_number"]
        existing.refresh_from_db()
        assert existing.id_number == "91440101MA59TEST14"
        assert existing.address == "虚构地址丙14号"
