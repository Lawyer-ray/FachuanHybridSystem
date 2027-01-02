"""验证 intake（建项草稿）已从侧边栏隐藏并收纳进「其他工具」聚合页。"""

from __future__ import annotations

from typing import Any

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.http import HttpRequest
from django.test import RequestFactory

from apiSystem.admin_customization import other_tools_hub_view
from apps.core.models import ToolFavorite


def _admin_request(user: Any, path: str) -> HttpRequest:
    request = RequestFactory().get(path)
    request.user = user
    return request


@pytest.mark.django_db
def test_intake_hidden_from_sidebar_and_listed_in_other_tools() -> None:
    user = get_user_model().objects.create_superuser(
        username="intake_hub_check", email="intake-hub-check@example.org", password="x"
    )

    sidebar_apps = admin.site.get_app_list(_admin_request(user, "/admin/"))
    assert all(app.get("app_label") != "intake" for app in sidebar_apps)

    # 直链 /admin/intake/（传 app_label="intake"）仍可访问
    direct_apps = admin.site.get_app_list(_admin_request(user, "/admin/intake/"), app_label="intake")
    assert [app.get("app_label") for app in direct_apps] == ["intake"]

    # 「其他工具」聚合页包含「建项草稿」卡片并自动发现 IntakeDraft 二级入口
    response = other_tools_hub_view(_admin_request(user, "/admin/automation/other-tools/"))
    assert response.context_data is not None
    sections = response.context_data["sections"]
    intake_section = next((s for s in sections if s["url"] == "/admin/intake/"), None)
    assert intake_section is not None
    assert str(intake_section["name"]) == "建项草稿"
    child_urls = [c["url"] for c in intake_section["children"]]
    assert "/admin/intake/intakedraft/" in child_urls

    # 收藏 /admin/intake/intakedraft/ 后出现在侧边栏「其他工具」下
    ToolFavorite.objects.create(user=user, tool_url="/admin/intake/intakedraft/", tool_name="建项草稿")
    updated_apps = admin.site.get_app_list(_admin_request(user, "/admin/"))
    other_tools = next(app for app in updated_apps if app["app_label"] == "other_tools")
    other_tool_urls = [m["admin_url"] for m in other_tools["models"]]
    assert "/admin/intake/intakedraft/" in other_tool_urls
