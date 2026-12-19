"""tool_favorite_toggle_view 的请求体校验（审计 b-0001-f1）。
顶层非对象的合法 JSON（[]/"x"/123/null）与超长字段都要按 400 拒绝：放行时前者在
``data.get`` 抛 AttributeError、后者在 PostgreSQL INSERT 抛 DataError，两者都是 500。
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.db.models.query import QuerySet
from django.http import HttpResponse
from django.test import RequestFactory

from apps.core.models import ToolFavorite
from apps.organization.models import Lawyer

_TOGGLE_PATH = "/admin/automation/tool-favorite/toggle/"


def _post_raw(raw_body: str) -> HttpResponse:
    """以 staff 身份 POST 原始请求体，直接调用视图（跳过 admin_view 登录包装）。"""
    from apiSystem.admin_customization import tool_favorite_toggle_view

    request = RequestFactory().post(_TOGGLE_PATH, data=raw_body, content_type="application/json")
    request.user = SimpleNamespace(pk=1, is_staff=True)
    return tool_favorite_toggle_view(request)


@pytest.mark.parametrize("raw_body", ["[]", '"just-a-string"', "123", "null", "true"])
def test_non_object_json_body_returns_400(raw_body: str) -> None:
    """顶层非对象的合法 JSON → 400（修复前 ``data.get`` 抛 AttributeError）。"""
    response = _post_raw(raw_body)
    assert response.status_code == 400
    assert json.loads(response.content)["error"] == "Invalid JSON body"


def test_overlong_tool_url_returns_400() -> None:
    """tool_url 超过 255 字符 → 400（修复前 PostgreSQL INSERT 抛 DataError）。"""
    response = _post_raw(json.dumps({"url": "/admin/" + "a" * 249, "name": "工具"}))
    assert response.status_code == 400
    assert json.loads(response.content)["error"] == "Field too long"


def test_overlong_tool_name_returns_400() -> None:
    """tool_name 超过 100 字符 → 400。"""
    response = _post_raw(json.dumps({"url": "/admin/automation/other-tools/", "name": "n" * 101}))
    assert response.status_code == 400
    assert json.loads(response.content)["error"] == "Field too long"


@pytest.mark.django_db
def test_concurrent_toggle_create_conflict_returns_favorited() -> None:
    """并发 toggle（双击按钮 / 双标签页）不报 500（审计 b-0001-f2）。

    两个请求都读到「未收藏」时，后写的一方 create 撞 ``uniq_tool_favorite_user_url``；
    这里把「读仍为空、对端行已提交」这一竞态窗口用插桩固定下来（不开线程、不 flaky）。
    """
    from apiSystem.admin_customization import tool_favorite_toggle_view

    tool_url = "/admin/automation/other-tools/"
    user = Lawyer.objects.create(username="fav-toggle-race")
    ToolFavorite.objects.create(user=user, tool_url=tool_url, tool_name="其他工具")
    request = RequestFactory().post(
        _TOGGLE_PATH,
        data=json.dumps({"url": tool_url, "name": "其他工具"}),
        content_type="application/json",
    )
    request.user = user

    with patch.object(QuerySet, "first", lambda *_args, **_kwargs: None):
        response = tool_favorite_toggle_view(request)

    assert response.status_code == 200
    assert json.loads(response.content)["is_fav"] is True
    assert ToolFavorite.objects.filter(user=user, tool_url=tool_url).count() == 1
