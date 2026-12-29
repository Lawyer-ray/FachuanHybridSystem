"""法律服务方案 admin 预览视图的同源 iframe 响应头（D-2）。

变更页 ``preview_html_field`` 用同源 ``<iframe src=".../preview/">`` 嵌入方案
HTML；全局 ``X_FRAME_OPTIONS=DENY`` 会拦掉它，预览视图现在只对自身放宽为
``SAMEORIGIN``（配合 admin CSP 的 ``frame-ancestors 'self'``）。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from django.test import RequestFactory

from apps.legal_solution.admin.task_admin import SolutionTaskAdmin


def _call_preview(html_content: str) -> Any:
    admin_obj = SolutionTaskAdmin.__new__(SolutionTaskAdmin)
    admin_obj.has_view_permission = lambda request, obj=None: True  # type: ignore[method-assign]
    admin_obj._get_accessible_task = lambda request, task_id: SimpleNamespace(html_content=html_content)  # type: ignore[method-assign]
    request = RequestFactory().get("/admin/legal_solution/solutiontask/1/preview/")
    return SolutionTaskAdmin.preview_view(admin_obj, request, 1)


def test_solution_preview_allows_same_origin_iframe() -> None:
    response = _call_preview("<p>示例方案</p>")
    assert response.status_code == 200
    assert response["X-Frame-Options"] == "SAMEORIGIN"


def test_solution_preview_sanitizes_html() -> None:
    response = _call_preview("<p>正文</p><script>alert(1)</script>")
    body = response.content.decode("utf-8")
    assert "正文" in body
    assert "<script" not in body
