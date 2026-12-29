"""/admin/register/ 限流回归（安全审计 V2-new-3 / F2）。

register 视图匿名可 POST（含 auto_register 分支），此前没有任何限流。修复后
按 IP+路径套 AUTH 档（5 次/60s），且计数层故障时独立 fail-closed（F1）。
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from django.test import RequestFactory, override_settings

from apps.core.infrastructure.throttling import get_rate_limit_config
from apps.organization.views import register


@pytest.fixture
def rf() -> RequestFactory:
    return RequestFactory()


class TestRegisterRateLimit:
    @override_settings(ALLOW_ADMIN_REGISTER=True)
    @patch("apps.core.infrastructure.throttling.cache")
    def test_within_limit_renders_form(self, mock_cache: MagicMock, rf: RequestFactory) -> None:
        """正常路径（计数成功且未超限）仍然 200 渲染注册页。"""
        mock_cache.add.return_value = True
        request = rf.get("/admin/register/")
        with (
            patch("apps.organization.views._auth_service") as mock_svc,
            patch("apps.organization.views.render") as mock_render,
        ):
            mock_svc.is_first_user.return_value = False
            mock_svc.should_show_auto_register.return_value = False
            mock_render.return_value = MagicMock(status_code=200)
            response = register(request)
        assert response.status_code == 200
        mock_render.assert_called_once()
        # 限流确实走过：第一次请求走 add 建键
        mock_cache.add.assert_called_once()

    @patch("apps.core.infrastructure.throttling.cache")
    def test_over_limit_returns_429_before_any_view_logic(self, mock_cache: MagicMock, rf: RequestFactory) -> None:
        """桶打满后 POST 直接 429 + Retry-After，不再进入注册逻辑。"""
        limit, _window = get_rate_limit_config("AUTH", fallback_requests=100, fallback_window=60)
        mock_cache.add.return_value = False
        mock_cache.incr.return_value = limit + 1
        request = rf.post(
            "/admin/register/",
            {"username": "someone"},
        )
        with (
            patch("apps.organization.views._auth_service") as mock_svc,
            patch("apps.organization.views.redirect") as mock_redirect,
        ):
            response = register(request)
        assert response.status_code == 429
        assert response["Retry-After"] is not None
        assert "请求过于频繁" in response.content.decode()
        mock_svc.is_first_user.assert_not_called()
        mock_redirect.assert_not_called()

    @patch("apps.core.infrastructure.throttling.cache")
    def test_auto_register_branch_is_rate_limited_too(self, mock_cache: MagicMock, rf: RequestFactory) -> None:
        """auto_register 分支同样受限，攻击者不能靠该分支绕过。"""
        limit, _window = get_rate_limit_config("AUTH", fallback_requests=100, fallback_window=60)
        mock_cache.add.return_value = False
        mock_cache.incr.return_value = limit + 1
        request = rf.post("/admin/register/", {"action": "auto_register"})
        with (
            patch("apps.organization.views._auth_service") as mock_svc,
            patch("apps.organization.views.redirect") as mock_redirect,
        ):
            response = register(request)
        assert response.status_code == 429
        mock_svc.auto_register_superadmin.assert_not_called()
        mock_redirect.assert_not_called()

    @patch("apps.core.infrastructure.throttling.cache")
    def test_counter_failure_fail_closed_even_with_global_fail_open(
        self, mock_cache: MagicMock, rf: RequestFactory, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """F1：全局 FACHUAN_RL_FAIL_OPEN=1 时缓存故障仍拒绝（AUTH 独立 fail-closed）。"""
        monkeypatch.setenv("FACHUAN_RL_FAIL_OPEN", "1")
        mock_cache.add.side_effect = RuntimeError("redis down")
        request = rf.post("/admin/register/", {"action": "auto_register"})
        with patch("apps.organization.views._auth_service") as mock_svc:
            response = register(request)
        assert response.status_code == 429
        mock_svc.is_first_user.assert_not_called()
