"""tool_favorite_toggle_view 的请求体校验（审计 b-0001-f1）。
顶层非对象的合法 JSON（[]/"x"/123/null）与超长字段都要按 400 拒绝：放行时前者在
``data.get`` 抛 AttributeError、后者在 PostgreSQL INSERT 抛 DataError，两者都是 500。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from django.http import HttpResponse
from django.test import RequestFactory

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
