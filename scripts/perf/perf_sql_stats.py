"""基准用 SQL 统计中间件（仅 ``DJANGO_BENCH_SQL=1`` 时由 ``bench_settings`` 注入）。

统计进程内业务 SQL 的执行条数与总耗时，经响应头 ``X-Bench-SQL-Count`` /
``X-Bench-SQL-Time-Ms`` 返回：

- ``connection.execute_wrappers`` 是公开列表，``append(wrapper)`` 后持久生效；
  新线程建连时由 ``connection_created`` 信号再补挂一次（被测视图的 ORM 常经
  ``sync_to_async`` 落到 worker 线程，只在主线程挂一次不够）。
- 连接配置类语句（``SET ...`` / ``SELECT set_config(...)``）不计入业务 SQL，
  与 ``tests/ci/unit/cases/test_cases_slim_list.py::_business_queries`` 同口径。

**计数口径**：模块级 dict 由 wrapper 累加，中间件在请求开始清零、响应返回前读取。
并发压测时多请求交错相互覆盖，属近似值（``--concurrency 1`` 时准确）；结果 JSON
用 ``sql_count_scope: "process-global-approx"`` 标注。
"""

from __future__ import annotations

import threading
import time
from typing import Any

from asgiref.sync import iscoroutinefunction, markcoroutinefunction
from django.db.backends.signals import connection_created

_STATS_LOCK = threading.Lock()
_SQL_STATS: dict[str, Any] = {"count": 0, "time_ms": 0.0}
_INSTALLED = False


def _is_connection_config_sql(sql: Any) -> bool:
    head = str(sql).lstrip().upper()
    return head.startswith(("SET ", "SELECT SET_CONFIG"))


def sql_stats_wrapper(execute: Any, sql: Any, params: Any, many: bool, context: Any) -> Any:
    """execute_wrapper：累加业务 SQL 条数与耗时，配置语句原样放行不计数。"""
    if _is_connection_config_sql(sql):
        return execute(sql, params, many, context)
    started = time.perf_counter()
    try:
        return execute(sql, params, many, context)
    finally:
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        with _STATS_LOCK:
            _SQL_STATS["count"] += 1
            _SQL_STATS["time_ms"] += elapsed_ms


def _on_connection_created(sender: Any, connection: Any, **kwargs: Any) -> None:
    if sql_stats_wrapper not in connection.execute_wrappers:
        connection.execute_wrappers.append(sql_stats_wrapper)


def install_sql_stats() -> None:
    """挂 wrapper：主线程当前连接 + 以后新建的连接（connection_created 信号）。"""
    global _INSTALLED
    if _INSTALLED:
        return
    from django.db import connection

    if sql_stats_wrapper not in connection.execute_wrappers:
        connection.execute_wrappers.append(sql_stats_wrapper)
    connection_created.connect(_on_connection_created, dispatch_uid="perf_sql_stats_connection_created")
    _INSTALLED = True


def _reset_stats() -> None:
    with _STATS_LOCK:
        _SQL_STATS["count"] = 0
        _SQL_STATS["time_ms"] = 0.0


def _snapshot_stats() -> tuple[int, float]:
    with _STATS_LOCK:
        return int(_SQL_STATS["count"]), float(_SQL_STATS["time_ms"])


class BenchSqlStatsMiddleware:
    """把单请求业务 SQL 条数/耗时写入响应头。sync / async 双模式。"""

    sync_capable = True
    async_capable = True

    def __init__(self, get_response: Any) -> None:
        self.get_response = get_response
        self._is_async = iscoroutinefunction(get_response)
        if self._is_async:
            markcoroutinefunction(self)
        install_sql_stats()

    def __call__(self, request: Any) -> Any:
        if self._is_async:
            return self._call_async(request)
        return self._call_sync(request)

    def _call_sync(self, request: Any) -> Any:
        _reset_stats()
        response = self.get_response(request)
        self._write_headers(response)
        return response

    async def _call_async(self, request: Any) -> Any:
        _reset_stats()
        response = await self.get_response(request)
        self._write_headers(response)
        return response

    @staticmethod
    def _write_headers(response: Any) -> None:
        count, time_ms = _snapshot_stats()
        if response is not None:
            response["X-Bench-SQL-Count"] = str(count)
            response["X-Bench-SQL-Time-Ms"] = f"{time_ms:.3f}"
