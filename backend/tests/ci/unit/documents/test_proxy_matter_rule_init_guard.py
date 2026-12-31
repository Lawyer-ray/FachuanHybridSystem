"""ProxyMatterRuleAdmin initialize-defaults 写操作权限守卫（137-be-documents-2）。

修复前：只经 ``admin_site.admin_view``（is_staff 即可）且 GET 触发全量默认规则重写。
修复后与 core/admin/cause_of_action_admin 的 S33-05 同口径：POST-only + change 权限。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

pytestmark = pytest.mark.django_db

User = get_user_model()


def _service_mock() -> MagicMock:
    service = MagicMock()
    service.initialize_defaults.return_value = {"created": 0, "updated": 0}
    return service


def test_get_returns_405_without_calling_service(client: Any) -> None:
    """GET 是原绕过路径：修复后必须 405 且不触发写库。"""
    superuser = User.objects.create_superuser(username="pmr_guard_super_get", password="x", email=None)
    client.force_login(superuser)
    service = _service_mock()

    with patch("apps.documents.admin.proxy_matter_rule_admin._get_proxy_matter_rule_init_service", return_value=service):
        response = client.get(reverse("admin:documents_proxymatterrule_initialize"))

    assert response.status_code == 405
    assert response["Allow"] == "POST"
    service.initialize_defaults.assert_not_called()


def test_post_with_change_permission_runs_service(client: Any) -> None:
    superuser = User.objects.create_superuser(username="pmr_guard_super_post", password="x", email=None)
    client.force_login(superuser)
    service = _service_mock()

    with patch("apps.documents.admin.proxy_matter_rule_admin._get_proxy_matter_rule_init_service", return_value=service):
        response = client.post(reverse("admin:documents_proxymatterrule_initialize"))

    assert response.status_code == 302
    assert response.url == reverse("admin:documents_proxymatterrule_changelist")
    service.initialize_defaults.assert_called_once_with()


def test_post_without_change_permission_returns_403(client: Any) -> None:
    """只有 is_staff（无 ProxyMatterRule change 权限）的账号仍被拒绝。"""
    staff = User.objects.create_user(username="pmr_guard_staff", password="x", is_staff=True)
    client.force_login(staff)
    service = _service_mock()

    with patch("apps.documents.admin.proxy_matter_rule_admin._get_proxy_matter_rule_init_service", return_value=service):
        response = client.post(reverse("admin:documents_proxymatterrule_initialize"))

    assert response.status_code == 403
    service.initialize_defaults.assert_not_called()
