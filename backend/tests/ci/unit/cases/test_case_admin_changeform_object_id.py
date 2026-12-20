"""CaseAdmin.changeform_view 非数字 object_id 的错误语义（审计 b-0063-f7）。

Django admin 的 change 路由是 ``<path:object_id>/change/``，任意字符串都能进视图；
mixin 若在 ``super()`` 之前裸 ``int(object_id)``，ValueError 会冒泡成 500，
而 Django 原生语义是 ``get_object()`` 捕获 ValueError 返回 None → 302 重定向回 admin 首页。
"""

from __future__ import annotations

from typing import Any

import pytest

from apps.organization.models import Lawyer


@pytest.mark.django_db
class TestCaseAdminChangeformObjectId:
    """change 路由的非法/不存在 object_id 不得返回 500"""

    def _login_admin(self, client: Any) -> Lawyer:
        user = Lawyer.objects.create_user(  # type: ignore[no-any-return]
            username="changeform_admin",
            real_name="变更页管理员",
            is_staff=True,
            is_superuser=True,
            is_admin=True,
            password="pw-not-secret",  # pragma: allowlist secret
        )
        client.force_login(user)
        return user

    def test_non_numeric_object_id_redirects_instead_of_500(self, client: Any) -> None:
        """``/admin/cases/case/not-a-number/change/`` 走 Django 原生兑底，不是 500"""
        self._login_admin(client)

        response = client.get("/admin/cases/case/not-a-number/change/")

        assert response.status_code in (302, 403)
        # 302 时必须回 admin 首页而不是指向敌对的 change URL；403 时不得泄漏下载 body
        if response.status_code == 302:
            assert response["Location"] == "/admin/"
        else:
            assert not response["Content-Type"].startswith("application/pdf")

    def test_unknown_numeric_object_id_redirects(self, client: Any) -> None:
        """对照：数字但不存在的主键同样是 302/403（回归基线）"""
        self._login_admin(client)

        response = client.get("/admin/cases/case/999999999/change/")

        assert response.status_code in (302, 403)
        # 不存在的主键不得渲染 change 表单（那正是「错 ID 当成真记录」的回归）：
        # 302 回 admin 首页；403 也必须没有 change 表单特征内容
        if response.status_code == 302:
            assert response["Location"] == "/admin/"
        else:
            assert "变更".encode() not in response.content
