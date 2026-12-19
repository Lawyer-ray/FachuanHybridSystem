"""ClientAdmin._upload_gsxt_report_view 的上传结果提示口径测试（b-0080-f4）。

修复前：视图丢弃 save_gsxt_report 的返回值，upload_report 失败仍提示「报告已上传」；
修复后：按 upload_report 结果提示，失败时 WARNING 且任务状态保持 waiting_email。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.contrib import messages
from django.contrib.admin.sites import AdminSite
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory

from apps.automation.models.gsxt_report import GsxtReportStatus, GsxtReportTask
from apps.client.adapters.admin_adapters import GsxtReportAdapter
from apps.client.admin.client_admin import ClientAdmin
from apps.client.models import Client, ClientIdentityDoc
from apps.testing.factories import ClientFactory

SAVED_NAME = "client_docs/1/信用报告.pdf"


def _post_upload(client: Client, task_id: int, upload_ok: bool) -> MagicMock:
    """POST 上传视图，upload_report 打桩为 upload_ok，返回 message_user 的 mock。"""
    admin_obj = ClientAdmin(Client, AdminSite())
    request = RequestFactory().post(
        f"/admin/client/client/{client.pk}/upload-gsxt-report/{task_id}/",
        data={"report_file": SimpleUploadedFile("信用报告.pdf", b"%PDF-1.4", content_type="application/pdf")},
    )
    with (
        patch.object(ClientAdmin, "has_change_permission", return_value=True),
        patch.object(ClientAdmin, "message_user") as message_user,
        patch.object(GsxtReportAdapter, "upload_report", return_value=upload_ok),
        patch("apps.client.services.client_admin_service.default_storage.save") as saved,
        patch(
            "apps.client.services.client_admin_service.to_media_abs",
            return_value=MagicMock(read_bytes=MagicMock(return_value=b"%PDF-1.4")),
        ),
    ):
        saved.return_value = SAVED_NAME
        response = admin_obj._upload_gsxt_report_view(request, client_id=client.pk, task_id=task_id)

    assert response.status_code == 302
    return message_user


def _message_of(message_user: MagicMock) -> tuple[str, Any]:
    args = message_user.call_args[0]
    return args[1], args[2]


@pytest.mark.django_db
def test_upload_report_failure_warns_and_keeps_attachment() -> None:
    client = ClientFactory(name="甲公司")
    task = GsxtReportTask.objects.create(
        client=client,
        company_name="甲公司",
        status=GsxtReportStatus.WAITING_EMAIL,
    )

    message, level = _message_of(_post_upload(client, task.pk, upload_ok=False))

    assert level != messages.SUCCESS, f"上传失败不得提示成功: {message}"
    assert level == messages.WARNING
    assert "任务状态未更新" in message
    task.refresh_from_db()
    assert task.status == GsxtReportStatus.WAITING_EMAIL
    # 部分成功：营业执照附件已落库，仅任务状态未更新
    doc = ClientIdentityDoc.objects.get(client=client, doc_type=ClientIdentityDoc.BUSINESS_LICENSE)
    assert doc.file_path == SAVED_NAME


@pytest.mark.django_db
def test_upload_report_success_still_reports_success() -> None:
    client = ClientFactory(name="甲公司")
    task = GsxtReportTask.objects.create(
        client=client,
        company_name="甲公司",
        status=GsxtReportStatus.WAITING_EMAIL,
    )

    message, level = _message_of(_post_upload(client, task.pk, upload_ok=True))

    assert level == messages.SUCCESS
    assert "报告已上传" in message
