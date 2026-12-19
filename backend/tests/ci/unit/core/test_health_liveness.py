"""`/health/` 纯 liveness 契约测试。

liveness 只回答「web 进程还活着」：DB 抖动时也必须 200，否则 systemd / nginx /
负载均衡会把进程判死并重启或摘流量。带依赖的就绪判断在 ``/api/v1/health/ready``
（查 DB + Cache + LLM），不查 DB 的应用存活判断在 ``/api/v1/health/live``。
"""

from __future__ import annotations

from unittest.mock import patch

from django.test import RequestFactory

from apiSystem import urls


def test_health_view_returns_ok_without_database() -> None:
    """直连视图函数：恒 200 且内容为 ``ok``。"""
    response = urls.health_view(RequestFactory().get("/health/"))
    assert response.status_code == 200
    assert response.content == b"ok"


def test_health_view_never_calls_ensure_connection() -> None:
    """DB 不可用（ensure_connection 抛错）时 liveness 仍须 200。"""
    with patch("django.db.connection.ensure_connection", side_effect=AssertionError("liveness 不得查 DB")):
        response = urls.health_view(RequestFactory().get("/health/"))
    assert response.status_code == 200
    assert response.content == b"ok"
