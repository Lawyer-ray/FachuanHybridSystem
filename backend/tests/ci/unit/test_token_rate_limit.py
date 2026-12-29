"""Tests for apps.core.middleware.token_rate_limit."""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from apps.core.middleware.token_rate_limit import TokenRateLimitMiddleware


@pytest.fixture(autouse=True)
def _isolate_rate_limit_settings(monkeypatch):
    monkeypatch.delenv("FACHUAN_TOKEN_RL_FAIL_CLOSED", raising=False)
    monkeypatch.delenv("FACHUAN_RL_FAIL_OPEN", raising=False)


class TestTokenRateLimitMiddleware:
    def _make_request(self, path="/api/v1/token/", method="POST", ip="127.0.0.1"):
        request = MagicMock()
        request.path = path
        request.method = method
        request.META = {"REMOTE_ADDR": ip, "HTTP_X_FORWARDED_FOR": ""}
        return request

    def test_non_token_path_passes_through(self):
        get_response = MagicMock(return_value="ok")
        middleware = TokenRateLimitMiddleware(get_response)
        request = self._make_request(path="/api/v1/users/")
        result = middleware(request)
        assert result == "ok"

    def test_get_request_passes_through(self):
        get_response = MagicMock(return_value="ok")
        middleware = TokenRateLimitMiddleware(get_response)
        request = self._make_request(method="GET")
        result = middleware(request)
        assert result == "ok"

    def test_first_request_passes(self):
        get_response = MagicMock(return_value="ok")
        middleware = TokenRateLimitMiddleware(get_response)
        request = self._make_request()
        with patch("apps.core.middleware.token_rate_limit.cache") as mock_cache:
            mock_cache.add.return_value = True  # First request, key created
            result = middleware(request)
            assert result == "ok"

    def test_rate_limited(self):
        get_response = MagicMock(return_value="ok")
        middleware = TokenRateLimitMiddleware(get_response)
        request = self._make_request()
        with patch("apps.core.middleware.token_rate_limit.cache") as mock_cache:
            mock_cache.add.return_value = False  # Key already exists
            mock_cache.incr.return_value = 12  # Over limit
            result = middleware(request)
            assert result.status_code == 429
            # 429 响应应携带限流错误码与中文提示
            import json

            data = json.loads(result.content)
            assert data["code"] == "RATE_LIMITED"
            assert data["detail"] == "请求过于频繁，请稍后重试"
            # 触发限流后不应再调用下游视图
            get_response.assert_not_called()

    def test_increment_existing_count(self):
        get_response = MagicMock(return_value="ok")
        middleware = TokenRateLimitMiddleware(get_response)
        request = self._make_request()
        with patch("apps.core.middleware.token_rate_limit.cache") as mock_cache:
            mock_cache.add.return_value = False  # Key already exists
            mock_cache.incr.return_value = 5
            result = middleware(request)
            assert result == "ok"
            mock_cache.incr.assert_called()

    def test_cache_exception_blocks_by_default(self):
        """令牌端点默认 fail-closed：计数故障时 429，不把登录/刷新暴露给无上限猜测。"""
        get_response = MagicMock(return_value="ok")
        middleware = TokenRateLimitMiddleware(get_response)
        request = self._make_request()
        with patch("apps.core.middleware.token_rate_limit.cache") as mock_cache:
            mock_cache.add.side_effect = Exception("cache down")
            result = middleware(request)
        assert result.status_code == 429
        assert result.content
        get_response.assert_not_called()

    def test_cache_exception_passes_through_when_explicitly_disabled(self, monkeypatch):
        """显式 FACHUAN_TOKEN_RL_FAIL_CLOSED=0 时回退全局 fail-open（可用性 opt-out）。"""
        monkeypatch.setenv("FACHUAN_TOKEN_RL_FAIL_CLOSED", "0")
        monkeypatch.setenv("FACHUAN_RL_FAIL_OPEN", "1")
        get_response = MagicMock(return_value="ok")
        middleware = TokenRateLimitMiddleware(get_response)
        request = self._make_request()
        with patch("apps.core.middleware.token_rate_limit.cache") as mock_cache:
            mock_cache.add.side_effect = Exception("cache down")
            result = middleware(request)
        assert result == "ok"
        get_response.assert_called_once()

    def test_xff_ip(self):
        get_response = MagicMock(return_value="ok")
        middleware = TokenRateLimitMiddleware(get_response)
        request = self._make_request()
        request.META["HTTP_X_FORWARDED_FOR"] = "10.0.0.1, 10.0.0.2"
        with patch("apps.core.middleware.token_rate_limit.cache") as mock_cache:
            mock_cache.add.return_value = True
            result = middleware(request)
            assert result == "ok"

    def test_no_xff_uses_remote_addr(self):
        get_response = MagicMock(return_value="ok")
        middleware = TokenRateLimitMiddleware(get_response)
        request = self._make_request(ip="192.168.1.1")
        request.META["HTTP_X_FORWARDED_FOR"] = ""
        with patch("apps.core.middleware.token_rate_limit.cache") as mock_cache:
            mock_cache.add.return_value = True
            result = middleware(request)
            assert result == "ok"


class TestAsyncCheckRate:
    """异步链路计数应使用 aadd + aincr 原子语义（回归：aget+aset 并发丢计数）。"""

    @pytest.mark.asyncio
    async def test_first_request_uses_aadd(self):
        with patch("apps.core.middleware.token_rate_limit.cache") as mock_cache:
            mock_cache.aadd = AsyncMock(return_value=True)
            mock_cache.aincr = AsyncMock()
            count = await TokenRateLimitMiddleware._async_check_rate("bucket")
            assert count == 1
            mock_cache.aadd.assert_awaited_once()
            mock_cache.aincr.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_existing_key_increments_atomically(self):
        with patch("apps.core.middleware.token_rate_limit.cache") as mock_cache:
            mock_cache.aadd = AsyncMock(return_value=False)
            mock_cache.aincr = AsyncMock(return_value=4)
            count = await TokenRateLimitMiddleware._async_check_rate("bucket")
            assert count == 4
            mock_cache.aincr.assert_awaited_once_with("bucket")
            mock_cache.aset.assert_not_called()

    @pytest.mark.asyncio
    async def test_incr_value_error_retries_aadd_not_aset(self):
        """aincr 抛 ValueError（key 恰好过期）：重新 aadd 争建，不用 aset 覆盖已有计数。"""
        with patch("apps.core.middleware.token_rate_limit.cache") as mock_cache:
            mock_cache.aadd = AsyncMock(side_effect=[False, True])
            mock_cache.aincr = AsyncMock(side_effect=ValueError("key not found"))
            mock_cache.aset = AsyncMock()
            count = await TokenRateLimitMiddleware._async_check_rate("bucket")
            assert count == 1
            assert mock_cache.aadd.await_count == 2
            mock_cache.aset.assert_not_called()

    @pytest.mark.asyncio
    async def test_cache_exception_fails_closed_by_default(self, monkeypatch):
        """令牌端点默认 fail-closed（V2 F1）：全局 fail-open 不影响 token 端点。"""
        monkeypatch.setenv("FACHUAN_RL_FAIL_OPEN", "1")
        monkeypatch.delenv("FACHUAN_TOKEN_RL_FAIL_CLOSED", raising=False)
        with patch("apps.core.middleware.token_rate_limit.cache") as mock_cache:
            mock_cache.aadd = AsyncMock(side_effect=Exception("cache down"))
            count = await TokenRateLimitMiddleware._async_check_rate("bucket")
            assert count > 10

    @pytest.mark.asyncio
    async def test_cache_exception_fails_open_when_explicitly_disabled(self, monkeypatch):
        monkeypatch.setenv("FACHUAN_RL_FAIL_OPEN", "1")
        monkeypatch.setenv("FACHUAN_TOKEN_RL_FAIL_CLOSED", "0")
        with patch("apps.core.middleware.token_rate_limit.cache") as mock_cache:
            mock_cache.aadd = AsyncMock(side_effect=Exception("cache down"))
            count = await TokenRateLimitMiddleware._async_check_rate("bucket")
            assert count == 0

    @pytest.mark.asyncio
    async def test_cache_exception_fail_closed_when_env_zero(self, monkeypatch):
        """FACHUAN_RL_FAIL_OPEN=0：缓存故障时拒绝（返回超过阈值的计数 → 429）。"""
        monkeypatch.setenv("FACHUAN_RL_FAIL_OPEN", "0")
        with patch("apps.core.middleware.token_rate_limit.cache") as mock_cache:
            mock_cache.aadd = AsyncMock(side_effect=Exception("cache down"))
            count = await TokenRateLimitMiddleware._async_check_rate("bucket")
            assert count > 10  # _TOKEN_RATE_LIMIT


@pytest.mark.asyncio
@pytest.mark.parametrize(("global_open", "strict", "blocked"), [("1", "1", True), ("0", "0", True), ("1", "0", False)])
async def test_token_counter_failure_policy(monkeypatch, global_open, strict, blocked):
    monkeypatch.setenv("FACHUAN_RL_FAIL_OPEN", global_open)
    monkeypatch.setenv("FACHUAN_TOKEN_RL_FAIL_CLOSED", strict)
    with patch("apps.core.middleware.token_rate_limit.cache") as counter:
        counter.add.side_effect = RuntimeError("cache unavailable")
        counter.aadd = AsyncMock(side_effect=RuntimeError("cache unavailable"))
        sync_count = TokenRateLimitMiddleware._sync_check_rate("bucket")
        async_count = await TokenRateLimitMiddleware._async_check_rate("bucket")
    assert sync_count == async_count
    assert (sync_count > 10) is blocked


@pytest.mark.asyncio
async def test_token_counter_failure_defaults_to_fail_closed(monkeypatch):
    """两个开关都不设：token 端点默认 fail-closed（F1）。"""
    monkeypatch.delenv("FACHUAN_TOKEN_RL_FAIL_CLOSED", raising=False)
    monkeypatch.delenv("FACHUAN_RL_FAIL_OPEN", raising=False)
    with patch("apps.core.middleware.token_rate_limit.cache") as counter:
        counter.add.side_effect = RuntimeError("cache unavailable")
        counter.aadd = AsyncMock(side_effect=RuntimeError("cache unavailable"))
        assert TokenRateLimitMiddleware._sync_check_rate("bucket") > 10
        assert await TokenRateLimitMiddleware._async_check_rate("bucket") > 10


class TestSyncCountRecoveryAndFailMode:
    """同步计数路径：incr 过期恢复 + FACHUAN_RL_FAIL_OPEN 开关。"""

    def test_incr_value_error_retries_add_not_set(self):
        with patch("apps.core.middleware.token_rate_limit.cache") as mock_cache:
            mock_cache.add.side_effect = [False, True]
            mock_cache.incr.side_effect = ValueError("key expired")
            count = TokenRateLimitMiddleware._sync_check_rate("bucket")
            assert count == 1
            assert mock_cache.add.call_count == 2
            mock_cache.set.assert_not_called()

    def test_fail_closed_blocks_request_by_default(self, monkeypatch):
        monkeypatch.setenv("FACHUAN_RL_FAIL_OPEN", "1")
        monkeypatch.delenv("FACHUAN_TOKEN_RL_FAIL_CLOSED", raising=False)
        get_response = MagicMock(return_value="ok")
        middleware = TokenRateLimitMiddleware(get_response)
        request = MagicMock()
        request.path = "/api/v1/token/"
        request.method = "POST"
        request.META = {"REMOTE_ADDR": "127.0.0.1", "HTTP_X_FORWARDED_FOR": ""}
        with patch("apps.core.middleware.token_rate_limit.cache") as mock_cache:
            mock_cache.add.side_effect = RuntimeError("cache down")
            result = middleware(request)
        assert result.status_code == 429
        get_response.assert_not_called()

    def test_fail_closed_blocks_request_when_env_zero(self, monkeypatch):
        monkeypatch.setenv("FACHUAN_RL_FAIL_OPEN", "0")
        get_response = MagicMock(return_value="ok")
        middleware = TokenRateLimitMiddleware(get_response)
        request = MagicMock()
        request.path = "/api/v1/token/"
        request.method = "POST"
        request.META = {"REMOTE_ADDR": "127.0.0.1", "HTTP_X_FORWARDED_FOR": ""}
        with patch("apps.core.middleware.token_rate_limit.cache") as mock_cache:
            mock_cache.add.side_effect = RuntimeError("cache down")
            result = middleware(request)
        assert result.status_code == 429
        get_response.assert_not_called()
