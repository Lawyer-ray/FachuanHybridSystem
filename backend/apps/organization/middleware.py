"""
组织访问控制中间件

OrgAccessMiddleware: 每个认证请求读取/计算 org_access，带 Redis 缓存。
ApiTrailingSlashMiddleware: 去除 API 路径尾部斜杠。
两者均为双模：sync 链直接执行，async 链返回协程。
"""

from __future__ import annotations

import inspect
import re
from typing import Any, cast

from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse

from apps.core.infrastructure.cache import CacheKeys, CacheTimeout
from apps.core.middleware.probe_paths import LIVENESS_PATHS, probe_path
from apps.organization.models import Lawyer

from .services.wiring import build_org_access_computation_service


class OrgAccessMiddleware:
    """为认证用户设置 request.org_access。双模：async 链使用 async cache + sync_to_async ORM。"""

    sync_capable = True
    async_capable = True

    def __init__(self, get_response: Any) -> None:
        self.get_response = get_response
        self._is_async = inspect.iscoroutinefunction(get_response)
        if self._is_async:
            inspect.markcoroutinefunction(self)

    def __call__(self, request: HttpRequest) -> Any:
        # 不求值 AuthMiddleware 的惰性用户：带 session cookie 的存活探针也不能碰 DB/缓存。
        if probe_path(request) in LIVENESS_PATHS:
            return self.get_response(request)
        user = getattr(request, "user", None)
        if self._is_async:
            return self._async_dispatch(request, user)
        if not user or not user.is_authenticated:
            return self.get_response(request)
        return self._sync_dispatch(request, user)

    def _sync_dispatch(self, request: HttpRequest, user: Any) -> HttpResponse:
        org_access = get_or_compute_org_access(user)
        request.org_access = org_access  # type: ignore[attr-defined]
        request.perm_open_access = bool(getattr(settings, "PERM_OPEN_ACCESS", False))  # type: ignore[attr-defined]
        return cast(HttpResponse, self.get_response(request))

    async def _async_dispatch(self, request: HttpRequest, user: Any) -> HttpResponse:
        from asgiref.sync import sync_to_async

        # 仅带 session 的请求需要在工作线程展开 SimpleLazyObject，避免同步 session I/O。
        if user is not None and request.COOKIES.get(settings.SESSION_COOKIE_NAME):
            await sync_to_async(bool)(user)
        if not user or not user.is_authenticated:
            return cast(HttpResponse, await self.get_response(request))

        cache_key = CacheKeys.user_org_access(user.id)
        org_access = await cache.aget(cache_key)

        if org_access is None:
            # ORM 查询用 sync_to_async 包装，cache 用原生 async
            compute = sync_to_async(build_org_access_computation_service().compute)
            org_access = await compute(user)
            await cache.aset(cache_key, org_access, CacheTimeout.MEDIUM)

        request.org_access = org_access  # type: ignore[attr-defined]
        request.perm_open_access = bool(getattr(settings, "PERM_OPEN_ACCESS", False))  # type: ignore[attr-defined]
        return cast(HttpResponse, await self.get_response(request))


def get_or_compute_org_access(user: Any) -> dict[str, Any] | None:
    """读取（带缓存）或补算用户的 org_access。

    时序坑：纯 JWT 请求的认证发生在视图期（django-ninja-jwt），OrgAccessMiddleware
    在中间件期只看得到匿名 user，不会设置 request.org_access。API 层在缺失时用本
    函数显式补算（缓存 key / 超时与中间件完全一致），确保 JWT 用户按团队/授权的
    行级过滤不退化为「仅本人」。
    """
    if not user or not getattr(user, "is_authenticated", False):
        return None

    cache_key = CacheKeys.user_org_access(user.id)
    org_access = cache.get(cache_key)
    if org_access is None:
        org_access = build_org_access_computation_service().compute(user)
        cache.set(cache_key, org_access, CacheTimeout.MEDIUM)
    return org_access


class ApiTrailingSlashMiddleware:
    """去除 /api/ 路径的尾部斜杠。双模：纯 CPU 无 I/O。

    两个例外必须保留尾斜杠（2026-12-28 DAST 探测发现）：
    - ``/api/``：重定向入口（``api_redirect`` 只认这个 path）；
    - ``/api/vN/``：API 版本根（Ninja 把 ``api_root`` 注册在 ``/api/v1/``，
      去掉尾斜杠后变成 ``/api/v1``，路由不存在 → 404，而 OpenAPI 契约里
      声明了 ``GET /api/v1/`` 返回 200）。原实现只豁免 ``/api/``，
      ``GET /api/v1/`` 一直 404（schemathesis 的 status_code_conformance 会报）。
    """

    sync_capable = True
    async_capable = True

    def __init__(self, get_response: Any) -> None:
        self.get_response = get_response
        self._is_async = inspect.iscoroutinefunction(get_response)
        if self._is_async:
            inspect.markcoroutinefunction(self)

    def __call__(self, request: HttpRequest) -> Any:
        path = request.path_info or ""
        stripped = path.rstrip("/")
        is_api_version_root = bool(re.fullmatch(r"/api/v\d+", stripped))
        if path.startswith("/api/") and path != "/api/" and path.endswith("/") and not is_api_version_root:
            request.path_info = stripped

        if self._is_async:
            return self._adispatch(request)
        return cast(HttpResponse, self.get_response(request))

    async def _adispatch(self, request: HttpRequest) -> HttpResponse:
        return cast(HttpResponse, await self.get_response(request))


def invalidate_user_org_cache(user_id: int) -> None:
    cache.delete(CacheKeys.user_org_access(user_id))
