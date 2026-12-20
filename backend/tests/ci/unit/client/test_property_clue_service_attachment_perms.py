"""b-0084-f1：财产线索附件写入必须校验 client.change_client 权限。"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from apps.client.services.property_clue_service import PropertyClueService
from apps.core.exceptions import ForbiddenError

ATTACHMENT_PATCH = "apps.client.services.property_clue_service.PropertyClueAttachment"


def _user(*perms: str) -> MagicMock:
    """已认证用户，has_perm 仅对给定权限返回 True。"""
    user = MagicMock(is_authenticated=True, is_admin=False, is_staff=False, is_superuser=False, id=7)
    user.has_perm.side_effect = lambda perm: perm in perms
    return user


def test_add_attachment_denied_for_view_only_user(db: object) -> None:
    svc = PropertyClueService()
    with patch.object(svc, "get_clue", return_value=MagicMock(id=1)), patch(ATTACHMENT_PATCH) as attachment_model:
        with pytest.raises(ForbiddenError):
            svc.add_attachment(clue_id=1, file_path="p/1/a.pdf", file_name="a.pdf", user=_user("client.view_client"))
    attachment_model.objects.create.assert_not_called()


def test_add_attachment_from_upload_denied_before_saving_file(db: object) -> None:
    port = MagicMock()
    svc = PropertyClueService(file_upload_port=port)
    uploaded = SimpleNamespace(name="a.pdf")
    with patch.object(svc, "get_clue", return_value=MagicMock(id=1)), patch(ATTACHMENT_PATCH) as attachment_model:
        with pytest.raises(ForbiddenError):
            svc.add_attachment_from_upload(clue_id=1, uploaded_file=uploaded, user=_user("client.view_client"))
    port.save_file.assert_not_called()
    attachment_model.objects.create.assert_not_called()


def test_add_attachment_allowed_with_change_perm(db: object) -> None:
    svc = PropertyClueService()
    change_user = _user("client.view_client", "client.change_client")
    with patch.object(svc, "get_clue", return_value=MagicMock(id=1)), patch(ATTACHMENT_PATCH) as attachment_model:
        result = svc.add_attachment(clue_id=1, file_path="p/1/a.pdf", file_name="a.pdf", user=change_user)
    assert result is attachment_model.objects.create.return_value
