"""请求级指标中间件：把每个请求的方法 / 路径 / 状态码 / 耗时记进 telemetry 分钟桶。

双模（sync / async）写法与 ``request_id.RequestIdMiddleware`` 一致：声明
``sync_capable`` / ``async_capable``，async 链上给实例打 ``inspect.markcoroutinefunction``，
Django 才按协程函数处理它——否则整条 ASGI 中间件栈会被降级成 sync_to_async 串行。

指标是旁路：写缓存（Redis）抖动、缓存未配置等失败只记 debug，绝不影响响应。
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import Callable
from typing import Any, TypedDict

from asgiref.sync import sync_to_async
from django.conf import settings
from django.core.cache import InvalidCacheBackendError
from django.http import HttpRequest

from apps.core.infrastructure.cache import CACHE_ERRORS
from apps.core.middleware.probe_paths import HEALTH_PROBE_PATHS, probe_path
from apps.core.telemetry.metrics import record_request

logger = logging.getLogger(__name__)
_METRIC_ERRORS: tuple[type[BaseException], ...] = (*CACHE_ERRORS, InvalidCacheBackendError)

#: 探活与监控自抓路径：无排障价值且频次极高（每分钟上百次），进桶只会把真实业务
#: 请求挤掉，故不记录。
_EXCLUDED_PATHS = HEALTH_PROBE_PATHS | {
    "/resource/metrics",
    "/api/v1/resource/metrics",
    "/api/v1/resource/metrics/prometheus",
}


class _RequestMetric(TypedDict):
    method: str
    path: str
    status_code: int
    duration_ms: int


def _metric_values(request: HttpRequest, status_code: int, started: float) -> _RequestMetric | None:
    if not getattr(settings, "REQUEST_METRICS_ENABLED", True) or probe_path(request) in _EXCLUDED_PATHS:
        return None
    # 在线程排队前冻结耗时与标量；工作线程不访问 request / response。
    return {
        "duration_ms": int((time.monotonic() - started) * 1000),
        "method": str(getattr(request, "method", "") or "UNKNOWN"),
        "path": str(getattr(request, "path", "") or "").partition("?")[0],
        "status_code": status_code,
    }


def _status_code_of(response: Any) -> int:
    """取响应状态码；拿不到（非正常响应对象）就按 500 记，指标宁粗勿丢。"""
    try:
        return int(getattr(response, "status_code", 500))
    except (TypeError, ValueError):
        return 500


class RequestMetricsMiddleware:
    """双模中间件：sync 链直接执行，async 链返回协程由 Django handler await。"""

    sync_capable = True
    async_capable = True

    _is_async: bool
    get_response: Callable[..., Any]

    def __init__(self, get_response: Callable[..., Any]) -> None:
        self.get_response = get_response
        self._is_async = inspect.iscoroutinefunction(get_response)
        if self._is_async:
            inspect.markcoroutinefunction(self)

    def __call__(self, request: HttpRequest) -> Any:
        if self._is_async:
            return self._async_dispatch(request)
        return self._sync_dispatch(request)

    async def _async_dispatch(self, request: HttpRequest) -> Any:
        started = time.monotonic()
        # 状态码先摆成 500：get_response 抛异常时 Django 把它变成 500（或继续上抛给
        # 更外层），两条路径都要按 500 记，所以计时与记录放在 finally 里统一收口。
        status_code: int | None = 500
        try:
            response = await self.get_response(request)
            status_code = _status_code_of(response)
            return response
        except asyncio.CancelledError:
            # 客户端断开不是 500，也不应让取消等待缓存写入。
            status_code = None
            raise
        finally:
            if status_code is not None and (metric := _metric_values(request, status_code, started)):
                try:
                    # 使用请求自己的线程，避免与等待数据库池槽的并行任务争用默认执行器。
                    await sync_to_async(record_request)(**metric)
                except _METRIC_ERRORS:
                    logger.debug("记录请求指标失败（已忽略）: path=%s", metric["path"], exc_info=True)

    def _sync_dispatch(self, request: HttpRequest) -> Any:
        started = time.monotonic()
        status_code = 500
        try:
            response = self.get_response(request)
            status_code = _status_code_of(response)
            return response
        finally:
            if metric := _metric_values(request, status_code, started):
                try:
                    record_request(**metric)
                except _METRIC_ERRORS:
                    logger.debug("记录请求指标失败（已忽略）: path=%s", metric["path"], exc_info=True)
