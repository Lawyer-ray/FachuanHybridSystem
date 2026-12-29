"""/social/<provider>/login/ 与 /callback/ 限流回归（安全审计 V2-new-3 / F2）。

两个 Django View 此前无任何限流；修复后在入口按 IP+路径套 AUTH 档
（5 次/60s），且计数层故障时独立 fail-closed（F1）。
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from asgiref.sync import async_to_sync
from django.contrib.sessions.backends.cache import SessionStore
from django.test import RequestFactory

from apps.core.infrastructure.throttling import get_rate_limit_config
from apps.social_auth.views import AuthorizationSession, SocialCallbackView, SocialLoginView


class TestSocialLoginViewRateLimit:
    def test_within_limit_redirects_to_provider(self) -> None:
        """正常路径：计数成功时走原逻辑 302 跳授权页。"""
        request = RequestFactory().get("/social/wechat/login/")
        session = AuthorizationSession(
            goto="https://example.invalid/oauth/authorize?state=s",
            state="s",
            auth_request=MagicMock(),
        )
        with (
            patch("apps.core.infrastructure.throttling.cache") as mock_cache,
            patch("apps.social_auth.views.build_authorization_session", return_value=session),
            patch("apps.social_auth.views.ProviderRegistry"),
        ):
            mock_cache.add.return_value = True
            response = SocialLoginView.as_view()(request, provider="wechat")
        assert response.status_code == 302
        assert response["Location"] == session.goto
        mock_cache.add.assert_called_once()

    def test_over_limit_returns_429(self) -> None:
        limit, _window = get_rate_limit_config("AUTH", fallback_requests=100, fallback_window=60)
        request = RequestFactory().get("/social/wechat/login/")
        with (
            patch("apps.core.infrastructure.throttling.cache") as mock_cache,
            patch("apps.social_auth.views.build_authorization_session") as mock_build,
        ):
            mock_cache.add.return_value = False
            mock_cache.incr.return_value = limit + 1
            response = SocialLoginView.as_view()(request, provider="wechat")
        assert response.status_code == 429
        assert response["Retry-After"] is not None
        assert "请求过于频繁" in response.content.decode()
        mock_build.assert_not_called()

    def test_counter_failure_fail_closed_with_global_fail_open(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FACHUAN_RL_FAIL_OPEN", "1")
        request = RequestFactory().get("/social/wechat/login/")
        with (
            patch("apps.core.infrastructure.throttling.cache") as mock_cache,
            patch("apps.social_auth.views.build_authorization_session") as mock_build,
        ):
            mock_cache.add.side_effect = RuntimeError("redis down")
            response = SocialLoginView.as_view()(request, provider="wechat")
        assert response.status_code == 429
        mock_build.assert_not_called()


class TestSocialCallbackViewRateLimit:
    def _request(self):
        request = RequestFactory().get("/social/feishu/callback/", {"code": "c", "state": "s"})
        request.session = SessionStore()
        return request

    def test_within_limit_reaches_callback_handler(self) -> None:
        """正常路径：计数成功时进入原回调逻辑（无 session state → invalid_session 跳回前端）。"""
        request = self._request()
        with patch("apps.core.infrastructure.throttling.cache") as mock_cache:
            mock_cache.aadd = AsyncMock(return_value=True)
            response = async_to_sync(SocialCallbackView.as_view())(request, provider="feishu")
        assert response.status_code == 302
        assert "error=invalid_session" in response["Location"]
        mock_cache.aadd.assert_awaited_once()

    def test_over_limit_returns_429(self) -> None:
        limit, _window = get_rate_limit_config("AUTH", fallback_requests=100, fallback_window=60)
        request = self._request()
        with patch("apps.core.infrastructure.throttling.cache") as mock_cache:
            mock_cache.aadd = AsyncMock(return_value=False)
            mock_cache.aincr = AsyncMock(return_value=limit + 1)
            response = async_to_sync(SocialCallbackView.as_view())(request, provider="feishu")
        assert response.status_code == 429
        assert response["Retry-After"] is not None
        assert "请求过于频繁" in response.content.decode()
        # 限流在读取 session 之前短路，oauth state 未被触碰
        assert "oauth" not in request.session

    def test_counter_failure_fail_closed_with_global_fail_open(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FACHUAN_RL_FAIL_OPEN", "1")
        request = self._request()
        with patch("apps.core.infrastructure.throttling.cache") as mock_cache:
            mock_cache.aadd = AsyncMock(side_effect=RuntimeError("redis down"))
            response = async_to_sync(SocialCallbackView.as_view())(request, provider="feishu")
        assert response.status_code == 429
        assert "请求过于频繁" in response.content.decode()
