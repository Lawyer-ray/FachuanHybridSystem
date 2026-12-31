"""ExpressQueryTaskAdmin 删除权限与行级归属回归测试（安全审计 146-be-express_query-1）。

修复前：`has_delete_permission` 无条件 return True → 任意 is_staff 账号（即使对
express_query 无任何模型权限）可 POST 直连 `/admin/express_query/expressquerytask/<id>/delete/`
删除他人快递任务，并触发 post_delete 信号物理删除邮单影像 / 结果 PDF（不可逆）。

修复后：`has_delete_permission` 回到 Django 模型权限判定 + 对象级归属（管理员或创建人），
`get_queryset` 非管理员只看自己创建的任务（与 API `list_visible_tasks` 同口径）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from django.contrib.admin.sites import AdminSite
from django.contrib.auth.models import Permission
from django.test import Client, RequestFactory
from django.urls import reverse

from apps.express_query.admin.express_query_task_admin import ExpressQueryTaskAdmin
from apps.express_query.models import ExpressQueryTask
from apps.organization.models import Lawyer


def _staff_user(username: str, *codenames: str) -> Lawyer:
    user = Lawyer.objects.create_user(username=username, password="sample-pass-only", is_staff=True)
    if codenames:
        perms = Permission.objects.filter(content_type__app_label="express_query", codename__in=codenames)
        assert perms.count() == len(codenames)
        user.user_permissions.add(*perms)
        user = Lawyer.objects.get(pk=user.pk)
    return user


def _task(created_by: Lawyer, title: str = "示例任务") -> ExpressQueryTask:
    return ExpressQueryTask.objects.create(title=title, created_by=created_by)


@pytest.fixture
def admin_obj() -> ExpressQueryTaskAdmin:
    return ExpressQueryTaskAdmin(ExpressQueryTask, AdminSite())


@pytest.mark.django_db
class TestExpressQueryTaskAdminDeletePermissions:
    def test_has_delete_permission_false_without_model_perm(self, admin_obj: ExpressQueryTaskAdmin) -> None:
        owner = Lawyer.objects.create_user(username="eq_owner_a", password="sample-pass-only")
        task = _task(owner)
        staff = _staff_user("eq_no_perm")
        request = RequestFactory().get("/admin/express_query/expressquerytask/")
        request.user = staff
        assert admin_obj.has_delete_permission(request, task) is False
        assert admin_obj.has_delete_permission(request) is False

    def test_staff_without_model_perm_delete_url_post_forbidden(self, admin_obj: ExpressQueryTaskAdmin) -> None:
        owner = Lawyer.objects.create_user(username="eq_owner_b", password="sample-pass-only")
        task = _task(owner)
        staff = _staff_user("eq_direct_post")
        client = Client()
        client.force_login(staff)

        response = client.post(
            reverse("admin:express_query_expressquerytask_delete", args=[task.pk]),
            {"post": "yes"},
            HTTP_HOST="localhost",
        )

        assert response.status_code == 403
        assert ExpressQueryTask.objects.filter(pk=task.pk).exists()

    def test_staff_with_delete_perm_but_not_owner_cannot_delete_others_task(
        self, admin_obj: ExpressQueryTaskAdmin
    ) -> None:
        owner = Lawyer.objects.create_user(username="eq_owner_c", password="sample-pass-only")
        task = _task(owner)
        other_staff = _staff_user("eq_perm_other", "view_expressquerytask", "delete_expressquerytask")
        request = RequestFactory().post("/admin/express_query/expressquerytask/")
        request.user = other_staff

        assert admin_obj.has_delete_permission(request, task) is False

    def test_owner_with_delete_perm_can_delete_own_task(self, admin_obj: ExpressQueryTaskAdmin) -> None:
        owner = Lawyer.objects.create_user(username="eq_owner_d", password="sample-pass-only", is_staff=True)
        perms = Permission.objects.filter(
            content_type__app_label="express_query",
            codename__in=["view_expressquerytask", "delete_expressquerytask"],
        )
        owner.user_permissions.add(*perms)
        owner = Lawyer.objects.get(pk=owner.pk)
        task = _task(owner)
        request = RequestFactory().post("/admin/express_query/expressquerytask/")
        request.user = owner

        assert admin_obj.has_delete_permission(request, task) is True

    def test_get_queryset_scopes_non_admin_to_own_tasks(self, admin_obj: ExpressQueryTaskAdmin) -> None:
        owner_a = Lawyer.objects.create_user(username="eq_scope_a", password="sample-pass-only")
        owner_b = Lawyer.objects.create_user(username="eq_scope_b", password="sample-pass-only")
        task_a = _task(owner_a, "任务A")
        task_b = _task(owner_b, "任务B")

        staff_a = _staff_user("eq_scope_staff_a", "view_expressquerytask")
        request = RequestFactory().get("/admin/express_query/expressquerytask/")
        request.user = staff_a
        visible = list(admin_obj.get_queryset(request))

        assert task_a.pk not in {t.pk for t in visible}
        assert task_b.pk not in {t.pk for t in visible}

        owner_req = RequestFactory().get("/admin/express_query/expressquerytask/")
        owner_req.user = owner_a
        own_visible = list(admin_obj.get_queryset(owner_req))
        assert {t.pk for t in own_visible} == {task_a.pk}

    def test_get_queryset_admin_sees_all(self, admin_obj: ExpressQueryTaskAdmin) -> None:
        owner_a = Lawyer.objects.create_user(username="eq_admin_a", password="sample-pass-only")
        owner_b = Lawyer.objects.create_user(username="eq_admin_b", password="sample-pass-only")
        task_a = _task(owner_a, "任务A")
        task_b = _task(owner_b, "任务B")
        admin = Lawyer.objects.create_superuser(username="eq_superuser", password="sample-pass-only")
        request = RequestFactory().get("/admin/express_query/expressquerytask/")
        request.user = admin

        visible = {t.pk for t in admin_obj.get_queryset(request)}
        assert {task_a.pk, task_b.pk} <= visible
