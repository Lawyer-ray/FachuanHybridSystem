"""工具收藏「首次初始化 / 主动清空」语义回归（b-0001-f3）。

默认收藏只在用户从未初始化过收藏时播种；用户把默认收藏全部取消后，
侧边栏不得回落到默认收藏，Hub 页也不得把默认收藏重新写回数据库。
"""

from __future__ import annotations

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.http import HttpRequest
from django.test import RequestFactory

from apiSystem import admin_customization
from apps.core.models import ToolFavorite


def _admin_request(user: object, path: str) -> HttpRequest:
    request = RequestFactory().get(path)
    request.user = user  # type: ignore[union-attr]
    return request


def _sidebar_other_tools_models(request: HttpRequest) -> list[dict[str, object]]:
    apps = admin.site.get_app_list(request)
    other_tools = next(app for app in apps if app["app_label"] == "other_tools")
    return list(other_tools["models"])


@pytest.mark.django_db
def test_hub_view_does_not_reseed_favorites_cleared_by_user() -> None:
    user = get_user_model().objects.create_superuser(
        username="fav_cleared", email="fav-cleared@example.org", password="x"
    )
    hub_request = _admin_request(user, "/admin/automation/other-tools/")
    cleared_filter = {"user": user, "tool_url__in": admin_customization._DEFAULT_FAV_URLS}

    admin_customization.other_tools_hub_view(hub_request)  # 首次访问：播种默认收藏
    ToolFavorite.objects.filter(**cleared_filter).delete()  # 用户取消全部收藏

    admin_customization.other_tools_hub_view(hub_request)
    assert not ToolFavorite.objects.filter(**cleared_filter).exists()


@pytest.mark.django_db
def test_sidebar_does_not_fall_back_to_defaults_after_user_clears_favorites() -> None:
    user = get_user_model().objects.create_superuser(
        username="fav_sidebar", email="fav-sidebar@example.org", password="x"
    )

    admin_customization.other_tools_hub_view(_admin_request(user, "/admin/automation/other-tools/"))
    ToolFavorite.objects.filter(user=user, tool_url__in=admin_customization._DEFAULT_FAV_URLS).delete()

    assert _sidebar_other_tools_models(_admin_request(user, "/admin/")) == []
