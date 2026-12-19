"""ClientAdmin._fetch_gsxt_report_view 只允许 POST（CSRF 状态变更防护）"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.test import RequestFactory

from apps.client.admin.client_admin import ClientAdmin
from apps.client.models import Client

TEMPLATE = Path(__file__).resolve().parents[4] / "apps/client/templates/admin/client/change_form.html"


# GET 不得创建任务或启动登录：跨站 GET 无 CSRF token 即可触发状态变更
@pytest.mark.django_db
def test_get_rejected_without_side_effects():
    client = Client.objects.create(name="测试企业", client_type="legal")
    request = RequestFactory().get("/admin/client/client/1/fetch-gsxt-report/")
    request.user = get_user_model()(is_superuser=True, is_staff=True)
    with (
        patch("apps.client.admin.client_admin.get_credential_port"),
        patch("apps.client.admin.client_admin.get_gsxt_report_port") as gsxt_port,
    ):
        response = ClientAdmin(Client, AdminSite())._fetch_gsxt_report_view(request, client.pk)
    assert response.status_code == 405
    gsxt_port.assert_not_called()


def test_change_form_entry_uses_post_form():
    html = TEMPLATE.read_text(encoding="utf-8")
    idx = html.index("client_client_fetch_gsxt_report")
    form_start = html[:idx].rfind("<form")
    assert form_start > html[:idx].rfind("<a ")
    form_block = html[form_start : html.index("</form>", idx)]
    assert 'method="post"' in form_block and "{% csrf_token %}" in form_block
