"""parse_document_view_no_id 的 method 与权限校验测试（审计 b-0063-f4）.

同 mixin 的 parse_document_view / parse_execution_request_view 都先拒绝非 POST（405）
再要求 change 权限（403）；临时文件解析端点必须沿用同一契约。
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import RequestFactory

from apps.cases.admin.case_admin import CaseAdmin
from apps.cases.models import Case
from apps.organization.models import Lawyer

PARSE_URL = "/admin/cases/case/casenumber/parse-document/"


def _call_view(method: str, user: Any, payload: dict[str, Any] | None = None) -> Any:
    factory = RequestFactory()
    if payload is None:
        request = getattr(factory, method.lower())(PARSE_URL)
    else:
        request = factory.post(PARSE_URL, data=json.dumps(payload), content_type="application/json")
    request.user = user
    return CaseAdmin(Case, AdminSite()).parse_document_view_no_id(request)


@pytest.mark.django_db
class TestParseDocumentNoIdGuards:
    """临时文件解析端点的 405 / 403 护栏"""

    def test_non_post_rejected_with_405(self) -> None:
        staff = Lawyer.objects.create_user(username="pd_no_id_get", real_name="解析测试员", is_staff=True)
        response = _call_view("GET", staff)
        assert response.status_code == 405
        assert json.loads(response.content)["error"] == "仅支持 POST 请求"

    def test_staff_without_change_permission_gets_403(self) -> None:
        staff = Lawyer.objects.create_user(username="pd_no_id_view", real_name="仅查看测试员", is_staff=True)
        staff.user_permissions.add(Permission.objects.get(content_type__app_label="cases", codename="view_case"))
        staff = get_user_model().objects.get(pk=staff.pk)
        response = _call_view("POST", staff, {"temp_file_path": "case_documents/temp/missing.pdf"})
        assert response.status_code == 403
        assert json.loads(response.content)["error"] == "无权限"
