"""企业信用报告上传校验回归测试（b-0080-f3）。

修复前：save_gsxt_report 直接 default_storage.save 落盘，绕过 storage_service.validate_upload，
任意扩展名与超大文件都能写进 MEDIA_ROOT；修复后在落盘前统一校验。
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from django.contrib import messages
from django.contrib.admin.sites import AdminSite
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory

from apps.client.admin.client_admin import ClientAdmin
from apps.client.models import Client
from apps.client.services.client_admin_service import ClientAdminService
from apps.core.exceptions import ValidationException
from apps.testing.factories import ClientFactory


class _StubUpload:
    """只需 name / size 的上传桩：validate_upload 只做不读内容的轻量校验。"""

    def __init__(self, name: str, size: int) -> None:
        self.name = name
        self.size = size


@pytest.mark.django_db
def test_upload_gsxt_report_view_rejects_non_pdf_upload() -> None:
    admin_obj = ClientAdmin(Client, AdminSite())
    client = ClientFactory(name="测试当事人")
    port = MagicMock()
    port.get_waiting_email_task.return_value = MagicMock(id=7, client=client)
    request = RequestFactory().post(
        "/admin/client/client/1/upload-gsxt-report/7/",
        data={"report_file": SimpleUploadedFile("report.html", b"<html></html>")},
    )
    with (
        patch.object(ClientAdmin, "message_user") as message_user,
        patch.object(ClientAdmin, "has_change_permission", return_value=True),
        patch("apps.client.admin.client_admin.get_gsxt_report_port", return_value=port),
        patch("apps.client.services.client_admin_service.get_gsxt_report_port", return_value=port),
        patch("apps.client.services.client_admin_service.default_storage.save") as saved,
        patch(
            "apps.client.services.client_admin_service.to_media_abs",
            return_value=MagicMock(read_bytes=MagicMock(return_value=b"%PDF-1.4")),
        ),
    ):
        response = admin_obj._upload_gsxt_report_view(request, client_id=client.pk, task_id=7)

    assert response.status_code == 302
    assert message_user.call_args[0][2] == messages.ERROR
    saved.assert_not_called()


@pytest.mark.django_db
def test_save_gsxt_report_rejects_oversized_pdf() -> None:
    client = ClientFactory(name="测试当事人")
    with (
        patch("apps.client.services.client_admin_service.default_storage.save") as saved,
        pytest.raises(ValidationException),
    ):
        ClientAdminService().save_gsxt_report(
            client=client,
            uploaded_file=_StubUpload("report.pdf", 21 * 1024 * 1024),
            task_id=1,
            include_content=False,
        )
    saved.assert_not_called()
