"""Tests for core infrastructure throttling module."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.http import HttpRequest
from django.test import override_settings

from apps.core.exceptions import RateLimitError
from apps.core.infrastructure.throttling import (
    RateLimiter,
    auth_limiter,
    client_ip_key,
    default_limiter,
    get_rate_limit_config,
    ip_rate_limiter_from_settings,
    rate_limit,
    rate_limit_by_user,
    rate_limit_from_settings,
    strict_limiter,
)


class TestRateLimiter:
    def setup_method(self) -> None:
        self.limiter = RateLimiter(requests=5, window=60, key_prefix="test")

    def test_init(self) -> None:
        assert self.limiter.requests == 5
        assert self.limiter.window == 60
        assert self.limiter.key_prefix == "test"

    def test_get_client_ip_remote_addr(self) -> None:
        request = MagicMock(spec=HttpRequest)
        request.META = {"REMOTE_ADDR": "192.168.1.1"}
        assert self.limiter.get_client_ip(request) == "192.168.1.1"

    def test_get_client_ip_unknown(self) -> None:
        request = MagicMock(spec=HttpRequest)
        request.META = {}
        assert self.limiter.get_client_ip(request) == "unknown"

    def test_get_client_ip_forwarded_for(self) -> None:
        request = MagicMock(spec=HttpRequest)
        request.META = {
            "HTTP_X_FORWARDED_FOR": "10.0.0.1, 10.0.0.2",
            "REMOTE_ADDR": "192.168.1.1",
        }
        with patch.dict("os.environ", {"DJANGO_TRUST_X_FORWARDED_FOR": "true"}):
            result = self.limiter.get_client_ip(request)
        assert result in ("10.0.0.1", "192.168.1.1")

    def test_client_ip_header_default_none_unchanged(self) -> None:
        """未配置 DJANGO_CLIENT_IP_HEADER 时行为不变（回退 REMOTE_ADDR）。"""
        request = MagicMock(spec=HttpRequest)
        request.META = {
            "REMOTE_ADDR": "127.0.0.1",
            "HTTP_CF_CONNECTING_IP": "203.0.113.9",
        }
        with (
            override_settings(DJANGO_CLIENT_IP_HEADER=None),
            patch.dict("os.environ", {"DJANGO_TRUSTED_PROXY_IPS": "127.0.0.1"}),
        ):
            assert self.limiter.get_client_ip(request) == "127.0.0.1"

    def test_client_ip_header_used_when_trusted_proxy(self) -> None:
        """配置了专用头且直连对端是受信代理时，直接采用该头（CF Tunnel 场景）。"""
        request = MagicMock(spec=HttpRequest)
        request.META = {
            "REMOTE_ADDR": "127.0.0.1",
            "HTTP_CF_CONNECTING_IP": "203.0.113.9",
        }
        with (
            override_settings(DJANGO_CLIENT_IP_HEADER="CF-Connecting-IP"),
            patch.dict("os.environ", {"DJANGO_TRUSTED_PROXY_IPS": "127.0.0.1"}),
        ):
            assert self.limiter.get_client_ip(request) == "203.0.113.9"

    def test_client_ip_header_meta_key_style_supported(self) -> None:
        """META 键形式（HTTP_CF_CONNECTING_IP）与 HTTP 头名形式等价。"""
        request = MagicMock(spec=HttpRequest)
        request.META = {
            "REMOTE_ADDR": "127.0.0.1",
            "HTTP_CF_CONNECTING_IP": "198.51.100.7",
        }
        with (
            override_settings(DJANGO_CLIENT_IP_HEADER="HTTP_CF_CONNECTING_IP"),
            patch.dict("os.environ", {"DJANGO_TRUSTED_PROXY_IPS": "127.0.0.1"}),
        ):
            assert self.limiter.get_client_ip(request) == "198.51.100.7"

    def test_client_ip_header_ignored_when_proxy_untrusted(self) -> None:
        """直连对端不属于受信代理时忽略该头（防伪造，回退 REMOTE_ADDR）。"""
        request = MagicMock(spec=HttpRequest)
        request.META = {
            "REMOTE_ADDR": "203.0.113.50",
            "HTTP_CF_CONNECTING_IP": "203.0.113.9",
        }
        with (
            override_settings(DJANGO_CLIENT_IP_HEADER="CF-Connecting-IP"),
            patch.dict("os.environ", {"DJANGO_TRUSTED_PROXY_IPS": "127.0.0.1"}),
        ):
            assert self.limiter.get_client_ip(request) == "203.0.113.50"

    def test_client_ip_header_empty_falls_back(self) -> None:
        """头存在但为空时回退原有链路。"""
        request = MagicMock(spec=HttpRequest)
        request.META = {
            "REMOTE_ADDR": "127.0.0.1",
            "HTTP_CF_CONNECTING_IP": "  ",
        }
        with (
            override_settings(DJANGO_CLIENT_IP_HEADER="CF-Connecting-IP"),
            patch.dict("os.environ", {"DJANGO_TRUSTED_PROXY_IPS": "127.0.0.1"}),
        ):
            assert self.limiter.get_client_ip(request) == "127.0.0.1"

    def test_get_cache_key_default(self) -> None:
        request = MagicMock(spec=HttpRequest)
        request.META = {"REMOTE_ADDR": "1.2.3.4"}
        request.path = "/api/test"
        key = self.limiter.get_cache_key(request)
        assert key.startswith("test:")
        assert len(key) > 5

    def test_get_cache_key_custom_func(self) -> None:
        request = MagicMock(spec=HttpRequest)

        def custom_func(r):
            return "custom_key"

        key = self.limiter.get_cache_key(request, key_func=custom_func)
        assert "test:" in key

    @patch("apps.core.infrastructure.throttling.cache")
    def test_is_allowed_first_request(self, mock_cache: MagicMock) -> None:
        mock_cache.add.return_value = True
        request = MagicMock(spec=HttpRequest)
        request.META = {"REMOTE_ADDR": "1.2.3.4"}
        request.path = "/api/test"
        allowed, info = self.limiter.is_allowed(request)
        assert allowed is True
        assert info["limit"] == 5
        assert info["remaining"] == 4

    @patch("apps.core.infrastructure.throttling.cache")
    def test_is_allowed_exceeded(self, mock_cache: MagicMock) -> None:
        mock_cache.add.return_value = False
        mock_cache.incr.return_value = 10  # over limit
        request = MagicMock(spec=HttpRequest)
        request.META = {"REMOTE_ADDR": "1.2.3.4"}
        request.path = "/api/test"
        allowed, info = self.limiter.is_allowed(request)
        assert allowed is False
        assert info["remaining"] == 0

    @patch("apps.core.infrastructure.throttling.cache")
    def test_is_allowed_incr_value_error(self, mock_cache: MagicMock) -> None:
        """incr 抛 ValueError（key 恰好过期）：重新 add 争建，不用 set 覆盖已有计数。"""
        mock_cache.add.side_effect = [False, True]
        mock_cache.incr.side_effect = ValueError("key not found")
        request = MagicMock(spec=HttpRequest)
        request.META = {"REMOTE_ADDR": "1.2.3.4"}
        request.path = "/api/test"
        allowed, info = self.limiter.is_allowed(request)
        assert allowed is True
        assert info["remaining"] == 4
        assert mock_cache.add.call_count == 2
        mock_cache.set.assert_not_called()

    @patch("apps.core.infrastructure.throttling.cache")
    def test_is_allowed_cache_error_fails_open_by_default(self, mock_cache: MagicMock, monkeypatch: Any) -> None:
        """缓存故障 ≠ 攻击：默认放行（FACHUAN_RL_FAIL_OPEN 缺省 1）。"""
        monkeypatch.delenv("FACHUAN_RL_FAIL_OPEN", raising=False)
        mock_cache.add.side_effect = RuntimeError("redis down")
        request = MagicMock(spec=HttpRequest)
        request.META = {"REMOTE_ADDR": "1.2.3.4"}
        request.path = "/api/test"
        allowed, info = self.limiter.is_allowed(request)
        assert allowed is True
        assert info["limit"] == 5

    @patch("apps.core.infrastructure.throttling.cache")
    def test_is_allowed_cache_error_fail_closed_when_env_zero(self, mock_cache: MagicMock, monkeypatch: Any) -> None:
        """FACHUAN_RL_FAIL_OPEN=0：缓存故障时拒绝，而不是放行。"""
        monkeypatch.setenv("FACHUAN_RL_FAIL_OPEN", "0")
        mock_cache.add.side_effect = RuntimeError("redis down")
        request = MagicMock(spec=HttpRequest)
        request.META = {"REMOTE_ADDR": "1.2.3.4"}
        request.path = "/api/test"
        allowed, info = self.limiter.is_allowed(request)
        assert allowed is False
        assert info["remaining"] == 0

    @patch("apps.core.infrastructure.throttling.cache")
    def test_is_allowed_auth_limiter_fail_closed_even_when_global_fail_open(
        self, mock_cache: MagicMock, monkeypatch: Any
    ) -> None:
        """AUTH 类限流器在全局 fail-open 下仍独立拒绝（F1：缓存故障不能放大密码猜测）。"""
        monkeypatch.setenv("FACHUAN_RL_FAIL_OPEN", "1")
        mock_cache.add.side_effect = RuntimeError("redis down")
        auth = RateLimiter(requests=5, window=60, fail_closed_on_cache_error=True)
        request = MagicMock(spec=HttpRequest)
        request.META = {"REMOTE_ADDR": "1.2.3.4"}
        request.path = "/api/v1/organization/login"
        allowed, info = auth.is_allowed(request)
        assert allowed is False
        assert info["remaining"] == 0

    @patch("apps.core.infrastructure.throttling.cache")
    def test_is_allowed_non_auth_limiter_still_fail_open_by_default(
        self, mock_cache: MagicMock, monkeypatch: Any
    ) -> None:
        """普通档位保持全局 fail-open 的可用性取舍（不改默认值）。"""
        monkeypatch.setenv("FACHUAN_RL_FAIL_OPEN", "1")
        mock_cache.add.side_effect = RuntimeError("redis down")
        limiter = RateLimiter(requests=5, window=60)
        request = MagicMock(spec=HttpRequest)
        request.META = {"REMOTE_ADDR": "1.2.3.4"}
        request.path = "/api/v1/cases"
        allowed, info = limiter.is_allowed(request)
        assert allowed is True
        assert info["limit"] == 5


class TestPredefinedLimiters:
    def test_default_limiter(self) -> None:
        assert default_limiter.requests == 100
        assert default_limiter.window == 60
        assert default_limiter.fail_closed_on_cache_error is False

    def test_strict_limiter(self) -> None:
        assert strict_limiter.requests == 10

    def test_auth_limiter(self) -> None:
        assert auth_limiter.requests == 5
        assert auth_limiter.fail_closed_on_cache_error is True


class TestAuthFailClosedWiring:
    """rate_limit_from_settings / ip_rate_limiter_from_settings 的 AUTH/ADMIN 独立策略。"""

    def test_rate_limit_from_settings_auth_is_fail_closed(self) -> None:
        # by_user 模式生成的 limiter 存放在闭包/装饰器上不可直接读，改从行为验证：
        with (
            patch("apps.core.infrastructure.throttling.cache") as mock_cache,
            patch("apps.core.infrastructure.throttling.rate_limit_fail_open", return_value=True),
        ):
            mock_cache.add.side_effect = RuntimeError("redis down")
            request = MagicMock(spec=HttpRequest)
            request.META = {"REMOTE_ADDR": "1.2.3.4"}
            request.path = "/api/v1/organization/login"
            request.user = MagicMock(is_authenticated=False)

            @rate_limit_from_settings("AUTH")
            def view(request: HttpRequest) -> dict:
                return {"ok": True}

            with pytest.raises(RateLimitError):
                view(request)

    def test_rate_limit_from_settings_non_auth_still_fail_open(self) -> None:
        with (
            patch("apps.core.infrastructure.throttling.cache") as mock_cache,
            patch("apps.core.infrastructure.throttling.rate_limit_fail_open", return_value=True),
        ):
            mock_cache.add.side_effect = RuntimeError("redis down")
            request = MagicMock(spec=HttpRequest)
            request.META = {"REMOTE_ADDR": "1.2.3.4"}
            request.path = "/api/v1/cases"
            request.user = MagicMock(is_authenticated=False)

            @rate_limit_from_settings("EXPORT", by_user=False)
            def view(request: HttpRequest) -> dict:
                return {"ok": True}

            assert view(request) == {"ok": True}

    def test_ip_rate_limiter_kind_policy(self) -> None:
        auth = ip_rate_limiter_from_settings("AUTH")
        admin = ip_rate_limiter_from_settings("ADMIN")
        export = ip_rate_limiter_from_settings("EXPORT")
        assert auth.fail_closed_on_cache_error is True
        assert admin.fail_closed_on_cache_error is True
        assert export.fail_closed_on_cache_error is False
        assert auth.key_prefix == "ratelimit"
        assert export.key_prefix == "ratelimit:export"

    def test_client_ip_key_scope(self) -> None:
        request = MagicMock(spec=HttpRequest)
        request.META = {"REMOTE_ADDR": "203.0.113.5"}
        assert client_ip_key(request) == "ip:203.0.113.5"


class TestGetRateLimitConfig:
    def test_default_fallback(self) -> None:
        requests, window = get_rate_limit_config("EXPORT", fallback_requests=20, fallback_window=60)
        assert requests >= 20  # May use settings value if available
        assert window >= 60

    def test_returns_tuple(self) -> None:
        requests, window = get_rate_limit_config("AUTH", fallback_requests=5, fallback_window=60)
        assert isinstance(requests, int)
        assert isinstance(window, int)


class TestRateLimitDecorator:
    @patch("apps.core.infrastructure.throttling.cache")
    def test_allows_request(self, mock_cache: MagicMock) -> None:
        mock_cache.add.return_value = True

        @rate_limit(requests=10, window=60)
        def my_view(request: HttpRequest) -> dict:
            return {"ok": True}

        request = MagicMock(spec=HttpRequest)
        request.META = {"REMOTE_ADDR": "1.2.3.4"}
        request.path = "/api/test"
        result = my_view(request)
        assert result == {"ok": True}

    @patch("apps.core.infrastructure.throttling.cache")
    def test_blocks_request(self, mock_cache: MagicMock) -> None:
        mock_cache.add.return_value = False
        mock_cache.incr.return_value = 100

        @rate_limit(requests=5, window=60)
        def my_view(request: HttpRequest) -> dict:
            return {"ok": True}

        request = MagicMock(spec=HttpRequest)
        request.META = {"REMOTE_ADDR": "1.2.3.4"}
        request.path = "/api/test"
        with pytest.raises(RateLimitError):
            my_view(request)

    @patch("apps.core.infrastructure.throttling.cache")
    def test_preserves_function_name(self, mock_cache: MagicMock) -> None:
        mock_cache.add.return_value = True

        @rate_limit(requests=10, window=60)
        def my_view(request: HttpRequest) -> dict:
            return {"ok": True}

        assert my_view.__name__ == "my_view"


class TestRateLimitByUser:
    @patch("apps.core.infrastructure.throttling.cache")
    def test_authenticated_user(self, mock_cache: MagicMock) -> None:
        mock_cache.add.return_value = True

        @rate_limit_by_user(requests=10, window=60)
        def my_view(request: HttpRequest) -> dict:
            return {"ok": True}

        request = MagicMock(spec=HttpRequest)
        request.user = MagicMock()
        request.user.is_authenticated = True
        request.user.id = 42
        request.META = {"REMOTE_ADDR": "1.2.3.4"}
        request.path = "/api/test"
        result = my_view(request)
        assert result == {"ok": True}

    @patch("apps.core.infrastructure.throttling.cache")
    def test_anonymous_user(self, mock_cache: MagicMock) -> None:
        mock_cache.add.return_value = True

        @rate_limit_by_user(requests=10, window=60)
        def my_view(request: HttpRequest) -> dict:
            return {"ok": True}

        request = MagicMock(spec=HttpRequest)
        request.user = MagicMock()
        request.user.is_authenticated = False
        request.META = {"REMOTE_ADDR": "1.2.3.4"}
        request.path = "/api/test"
        result = my_view(request)
        assert result == {"ok": True}


class TestAsyncRateLimit:
    """异步限流路径：async 端点走 ais_allowed（aadd/aincr），不再阻塞事件循环。"""

    @staticmethod
    def _make_request() -> MagicMock:
        request = MagicMock(spec=HttpRequest)
        request.META = {"REMOTE_ADDR": "1.2.3.4"}
        request.path = "/api/test"
        return request

    @patch("apps.core.infrastructure.throttling.cache")
    def test_async_wrapper_awaits_ais_allowed(self, mock_cache: MagicMock) -> None:
        from unittest.mock import AsyncMock

        from asgiref.sync import async_to_sync

        mock_cache.aadd = AsyncMock(return_value=True)

        @rate_limit(requests=10, window=60)
        async def my_async_view(request: HttpRequest) -> dict:
            return {"ok": True}

        result = async_to_sync(my_async_view)(self._make_request())
        assert result == {"ok": True}
        mock_cache.aadd.assert_awaited_once()
        mock_cache.add.assert_not_called()  # 同步计数路径不应被触碰

    @patch("apps.core.infrastructure.throttling.cache")
    def test_async_wrapper_blocks_over_limit(self, mock_cache: MagicMock) -> None:
        from unittest.mock import AsyncMock

        from asgiref.sync import async_to_sync

        mock_cache.aadd = AsyncMock(return_value=False)
        mock_cache.aincr = AsyncMock(return_value=11)

        @rate_limit(requests=10, window=60)
        async def my_async_view(request: HttpRequest) -> dict:
            return {"ok": True}

        with pytest.raises(RateLimitError):
            async_to_sync(my_async_view)(self._make_request())

    @patch("apps.core.infrastructure.throttling.cache")
    def test_ais_allowed_incr_recovery_on_value_error(self, mock_cache: MagicMock) -> None:
        """异步版同样是「过期后重新 aadd 争建」，不再 aset 覆盖已有计数。"""
        from unittest.mock import AsyncMock

        from asgiref.sync import async_to_sync

        mock_cache.aadd = AsyncMock(side_effect=[False, True])
        mock_cache.aincr = AsyncMock(side_effect=ValueError("expired"))
        mock_cache.aset = AsyncMock(return_value=True)

        limiter = RateLimiter(requests=5, window=60)
        allowed, info = async_to_sync(limiter.ais_allowed)(self._make_request())
        assert allowed is True
        assert info["remaining"] == 4
        assert mock_cache.aadd.await_count == 2
        mock_cache.aset.assert_not_awaited()

    @patch("apps.core.infrastructure.throttling.cache")
    def test_ais_allowed_cache_error_fails_open_by_default(self, mock_cache: MagicMock, monkeypatch: Any) -> None:
        from unittest.mock import AsyncMock

        from asgiref.sync import async_to_sync

        monkeypatch.delenv("FACHUAN_RL_FAIL_OPEN", raising=False)
        mock_cache.aadd = AsyncMock(side_effect=RuntimeError("redis down"))
        limiter = RateLimiter(requests=5, window=60)
        allowed, _info = async_to_sync(limiter.ais_allowed)(self._make_request())
        assert allowed is True

    @patch("apps.core.infrastructure.throttling.cache")
    def test_ais_allowed_cache_error_fail_closed_when_env_zero(self, mock_cache: MagicMock, monkeypatch: Any) -> None:
        from unittest.mock import AsyncMock

        from asgiref.sync import async_to_sync

        monkeypatch.setenv("FACHUAN_RL_FAIL_OPEN", "0")
        mock_cache.aadd = AsyncMock(side_effect=RuntimeError("redis down"))
        limiter = RateLimiter(requests=5, window=60)
        allowed, info = async_to_sync(limiter.ais_allowed)(self._make_request())
        assert allowed is False
        assert info["remaining"] == 0

    @patch("apps.core.infrastructure.throttling.cache")
    def test_ais_allowed_auth_limiter_fail_closed_even_when_global_fail_open(
        self, mock_cache: MagicMock, monkeypatch: Any
    ) -> None:
        from unittest.mock import AsyncMock

        from asgiref.sync import async_to_sync

        monkeypatch.setenv("FACHUAN_RL_FAIL_OPEN", "1")
        mock_cache.aadd = AsyncMock(side_effect=RuntimeError("redis down"))
        limiter = RateLimiter(requests=5, window=60, fail_closed_on_cache_error=True)
        allowed, info = async_to_sync(limiter.ais_allowed)(self._make_request())
        assert allowed is False
        assert info["remaining"] == 0
