"""ASGI 全链路 async 化：自研中间件的双模能力与 async 链行为。

背景：settings.MIDDLEWARE 中第三方中间件都已 async_capable=True，只要有一个自研
中间件没有声明 async_capable，Django 6.1 的 BaseHandler.load_middleware 就会把
整条 ASGI 中间件栈降级为 sync 链路，用 sync_to_async(thread_sensitive=True)
单线程串行跑整个请求。此处用 ASGIHandler.load_middleware(is_async=True) 做确定性回归，
并逐类验证 Django 判定异步的真正依据——convert_exception_to_response 看的是
inspect.iscoroutinefunction(中间件实例)，仅设置 async_capable 不够，
async 链上实例必须被 inspect.markcoroutinefunction(self) 标记。

本文件不建库、不查库：所有 get_response 均为哑实现。
"""

from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.conf import settings
from django.core.handlers.asgi import ASGIHandler
from django.http import HttpRequest, HttpResponse
from django.utils.module_loading import import_string

# 自研（双模）中间件：字符串与 settings.MIDDLEWARE 注册项完全一致
# （三个 security 中间件由 apps.core.middleware.__init__ 兼容性再导出）。
SELF_BUILT_MIDDLEWARE = [
    "apps.core.middleware.db_statement_timeout.DbStatementTimeoutMiddleware",
    "apps.core.middleware.request_id.RequestIdMiddleware",
    "apps.core.middleware.token_rate_limit.TokenRateLimitMiddleware",
    "apps.organization.middleware.ApiTrailingSlashMiddleware",
    "apps.organization.middleware.OrgAccessMiddleware",
    "apps.core.middleware.SecurityHeadersMiddleware",
    "apps.core.middleware.PermissionsPolicyMiddleware",
    "apps.core.middleware.ServiceLocatorScopeMiddleware",
]


async def _async_ok_view(request: HttpRequest) -> HttpResponse:
    return HttpResponse("ok")


def _sync_ok_view(request: HttpRequest) -> HttpResponse:
    return HttpResponse("ok")


class TestAsyncMiddlewareStack:
    def test_asgi_handler_builds_async_middleware_chain(self) -> None:
        """整栈进入 async 的确定性判据：链顶仍是协程函数，未被降级为 sync_to_async 串行。"""
        handler = ASGIHandler()
        handler.load_middleware(is_async=True)
        assert asyncio.iscoroutinefunction(handler._middleware_chain) is True

    def test_all_registered_middleware_are_async_capable(self) -> None:
        missing = [
            path for path in settings.MIDDLEWARE if getattr(import_string(path), "async_capable", False) is not True
        ]
        assert missing == []

    def test_self_built_middleware_all_registered(self) -> None:
        for path in SELF_BUILT_MIDDLEWARE:
            assert path in settings.MIDDLEWARE

    @pytest.mark.parametrize("middleware_path", SELF_BUILT_MIDDLEWARE)
    def test_instance_marked_coroutine_only_on_async_chain(self, middleware_path: str) -> None:
        cls = import_string(middleware_path)

        async_instance = cls(_async_ok_view)
        sync_instance = cls(_sync_ok_view)

        # Django 的 convert_exception_to_response 以此判定实例是协程函数
        assert inspect.iscoroutinefunction(async_instance) is True
        assert async_instance._is_async is True
        # 同步链不标记，走原有 sync 分支
        assert inspect.iscoroutinefunction(sync_instance) is False
        assert sync_instance._is_async is False

    @pytest.mark.asyncio
    @pytest.mark.parametrize("middleware_path", SELF_BUILT_MIDDLEWARE)
    async def test_async_call_returns_coroutine_and_awaits_get_response(self, middleware_path: str) -> None:
        """async 链上 __call__ 返回协程，且异步分支确实 await 了 get_response。"""
        cls = import_string(middleware_path)
        awaited: list[HttpRequest] = []

        async def get_response(request: HttpRequest) -> HttpResponse:
            awaited.append(request)
            return HttpResponse("ok")

        # 固定 DEBUG=True，使 statement_timeout 中间件在哑 get_response 旁路下零 SQL
        with patch("apps.core.middleware.db_statement_timeout.settings", SimpleNamespace(DEBUG=True)):
            instance = cls(get_response)
            request = HttpRequest()
            pending = instance(request)
            assert inspect.iscoroutine(pending) is True
            response = await pending

        assert isinstance(response, HttpResponse)
        assert awaited == [request]
