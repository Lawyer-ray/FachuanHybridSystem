"""Django 连接的所有权边界：请求线程、并行任务、一次性后台线程。

线程间只传任务和参数，不传 connection、cursor 或未求值的 QuerySet。
池化时 CONN_MAX_AGE=0，在借出线程内归还连接；
未开池时仍尊重 Django 的持久连接和健康检查策略。
"""

# ruff: noqa: UP047
# 不用 PEP 695 的泛型语法（def f[**P, R]）：CodeQL 解析不了它，会把 P 当成本地变量报
# py/uninitialized-local-variable（PR #765 实测 4 条 error，闸门要求新增 error=0）。
# 与 apps/core/infrastructure/sync_async_bridge.py 同口径保留 ParamSpec/TypeVar 写法。

from __future__ import annotations

from collections.abc import Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from functools import wraps
from typing import Any, ParamSpec, TypeVar

from asgiref.sync import sync_to_async
from django.db import connections

from .pooled_http import release_request_slot


def _close_worker_connections() -> None:
    # 嵌套调用、测试执行器内联执行时，不得关闭调用方尚未提交的事务。
    for db in connections.all(initialized_only=True):
        if db.connection is not None and not db.in_atomic_block:
            db.close_if_unusable_or_obsolete()


# 不用 PEP 695 的 `def db_worker[**P, R](...)` 泛型语法：CodeQL 解析不了它，
# 会把 P 当成本地变量报 `py/uninitialized-local-variable`（PR #765 实测 4 条 error，
# 闸门要求新增 error 必须 0）。显式 ParamSpec/TypeVar 两处等价且无此问题。
P = ParamSpec("P")
R = TypeVar("R")


def db_worker(fn: Callable[P, R]) -> Callable[P, R]:
    """只包装独立同步线程的入口，不能用在请求线程或现有事务内部。"""

    @wraps(fn)
    def work(*args: P.args, **kwargs: P.kwargs) -> R:
        _close_worker_connections()
        try:
            return fn(*args, **kwargs)
        finally:
            # 等待者取消后，正在执行的同步函数仍会在本线程跑完。
            _close_worker_connections()

    return work


def parallel_db(
    fn: Callable[P, R], *, executor: ThreadPoolExecutor | None = None
) -> Callable[P, Coroutine[Any, Any, R]]:
    """独立并行 ORM 单元。短查询直接用默认 sync_to_async，事务整体留在一个单元。"""
    run = sync_to_async(db_worker(fn), thread_sensitive=False, executor=executor)

    async def call(*args: P.args, **kwargs: P.kwargs) -> R:
        # 否则 N 个请求在鉴权后各占 1 个槽等子查询，池大小为 N 时互相饿死。
        await release_request_slot()
        return await run(*args, **kwargs)

    return call
