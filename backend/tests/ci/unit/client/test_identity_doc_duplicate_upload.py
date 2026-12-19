"""同类型证件重复上传：应得 409 提示且不多写一个孤儿文件（b-0081-f3）。"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.client.models import ClientIdentityDoc
from apps.client.services.client_identity_doc_service import ClientIdentityDocService
from apps.core.exceptions import ConflictError
from apps.testing.factories import ClientFactory, ClientIdentityDocFactory

pytestmark = pytest.mark.django_db


class TestDuplicateIdentityDoc:
    def test_add_duplicate_doc_type_raises_conflict(self) -> None:
        client = ClientFactory(client_type="natural")
        ClientIdentityDocFactory(client=client, doc_type="id_card")
        with pytest.raises(ConflictError) as exc_info:
            ClientIdentityDocService().add_identity_doc(
                client_id=client.pk, doc_type="id_card", file_path="client_docs/dup/second.jpg"
            )
        assert exc_info.value.code == "IDENTITY_DOC_DUPLICATED"

    def test_duplicate_upload_writes_no_extra_file(self) -> None:
        client = ClientFactory(client_type="natural")
        ClientIdentityDocFactory(client=client, doc_type="id_card")
        port = MagicMock()
        with pytest.raises(ConflictError):
            ClientIdentityDocService(file_upload_port=port).add_identity_doc_from_upload(
                client_id=client.pk, doc_type="id_card", uploaded_file=SimpleUploadedFile("second.jpg", b"img")
            )
        port.save_file.assert_not_called()
        assert ClientIdentityDoc.objects.filter(client=client).count() == 1


class TestDuplicateIdentityDocRace:
    """并发窗口：两个请求同时通过预检，后提交者撞唯一约束也不该以 IntegrityError 收场。"""

    def test_concurrent_duplicate_turns_integrity_error_into_conflict(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = ClientFactory(client_type="natural")
        service = ClientIdentityDocService()
        first = service.add_identity_doc(
            client_id=client.pk, doc_type="id_card", file_path="client_docs/race/first.jpg"
        )
        # 模拟预检窗口：预检那一刻同类型证件行还不可见，随后落库才撞唯一约束
        monkeypatch.setattr(ClientIdentityDocService, "_ensure_doc_type_not_taken", lambda *args, **kwargs: None)

        with pytest.raises(ConflictError) as exc_info:
            service.add_identity_doc(client_id=client.pk, doc_type="id_card", file_path="client_docs/race/second.jpg")

        assert exc_info.value.code == "IDENTITY_DOC_DUPLICATED"
        assert ClientIdentityDoc.objects.filter(client=client, doc_type="id_card").count() == 1
        assert ClientIdentityDoc.objects.get(client=client, doc_type="id_card").pk == first.pk
