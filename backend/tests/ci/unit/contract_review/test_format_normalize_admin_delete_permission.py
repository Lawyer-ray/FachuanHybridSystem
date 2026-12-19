"""审计 b-0090-f1：自定义写路由补齐 ReviewTask 模型权限（admin_view 只校验 is_staff）。"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission

from apps.contract_review.models import ReviewTask

BASE = "/admin/contract_review/formatnormalize/"
PASSWORD = "x-test-12345678"  # pragma: allowlist secret


@pytest.mark.django_db
@pytest.mark.parametrize("path", ("{}/delete/", "batch-delete/", "{}/execute/", "batch-execute/"))
def test_staff_without_permission_gets_403(client, django_user_model, path: str) -> None:
    staff = django_user_model.objects.create_user("audit_b0090f1_staff", password=PASSWORD, is_staff=True)
    task = ReviewTask.objects.create(original_file="audit_b0090f1/synthetic.docx")
    client.force_login(staff)

    resp = client.post(BASE + path.format(task.pk))

    assert resp.status_code == 403
    assert ReviewTask.objects.filter(pk=task.pk).exists()


@pytest.mark.django_db
def test_delete_permission_still_deletes(client, django_user_model) -> None:
    """补的是模型权限，不是把删除功能一刀切关掉。"""
    staff = django_user_model.objects.create_user("audit_b0090f1_staff_perm", password=PASSWORD, is_staff=True)
    staff.user_permissions.add(Permission.objects.get(codename="delete_reviewtask"))
    task = ReviewTask.objects.create(original_file="audit_b0090f1/synthetic.docx")
    client.force_login(staff)

    assert client.post(f"{BASE}{task.pk}/delete/").status_code == 302
    assert not ReviewTask.objects.filter(pk=task.pk).exists()
