"""原生 PostgreSQL 池的 HTTP 生命周期。不开池时不包装 ASGI 应用。"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from asgiref.sync import ThreadSensitiveContext, sync_to_async
from asgiref.typing import ASGI3Application, ASGIReceiveCallable, ASGISendCallable, ASGISendEvent, Scope
from django.conf import settings
from django.db import DEFAULT_DB_ALIAS, close_old_connections, connection, connections
from django.db.backends.signals import connection_created
from django.dispatch import receiver


@dataclass
class _Request:
    # 仅是避免每个 SSE token 都跳线程的提示。子任务可能借过别的连接，
    # 因此真正释放时仍只检查本线程的 wrapper，绝不跨线程操作连接。
    used: bool = False


_request: ContextVar[_Request | None] = ContextVar("pooled_http_request", default=None)
_timeout_ms: ContextVar[int] = ContextVar("pooled_statement_timeout", default=0)


def pool_enabled() -> bool:
    options = settings.DATABASES[DEFAULT_DB_ALIAS].get("OPTIONS")
    return isinstance(options, dict) and bool(options.get("pool"))


def in_pooled_request() -> bool:
    return _request.get() is not None


@contextmanager
def statement_timeout(ms: int) -> Iterator[None]:
    """池化时每次借出再设超时，覆盖并行 ORM 和同一请求的再次借出。"""
    token = _timeout_ms.set(ms)
    try:
        yield
    finally:
        _timeout_ms.reset(token)


@receiver(connection_created, dispatch_uid="core.pooled_http.on_checkout")
def _on_checkout(*, connection: Any, **kwargs: Any) -> None:
    # Django 在 wrapper.connect（含 pool.getconn）后发送，而非仅在 TCP 建连时。
    if connection.alias != DEFAULT_DB_ALIAS or not connection.settings_dict["OPTIONS"].get("pool"):
        return
    request = _request.get()
    if request is not None:
        request.used = True
    ms = _timeout_ms.get()
    if ms > 0:
        with connection.cursor() as cursor:
            cursor.execute("SELECT set_config('statement_timeout', %s, false)", [str(ms)])


def reset_pool_connection(conn: Any) -> None:
    """psycopg 在归还后、再次分配前调用；reset 出错的连接由池丢弃。"""
    conn.autocommit = True
    conn.execute("RESET statement_timeout")


def _release_idle() -> None:
    if connection.connection is not None and not connection.in_atomic_block and connection.get_autocommit():
        connection.close()


async def release_request_slot() -> None:
    request = _request.get()
    if request is not None and request.used:
        request.used = False
        await sync_to_async(_release_idle)()


def close_request_connections(app: ASGI3Application) -> ASGI3Application:
    """非池化 ASGI：每请求独占线程，结束前在该线程内关闭连接。

    2026-12-19 故障：ASGI 下 Django 每个请求创建一个 ThreadSensitiveContext
    执行器线程，请求结束线程即销毁；``request_finished`` 触发的
    ``close_old_connections`` 只看 CONN_MAX_AGE，未过期的连接（默认 60/600s）
    跟着线程一起变成孤儿，物理连接留在 PG，直到 ``too many clients``。
    池化路径由 pooled_http 的借还生命周期处理；未开池时在这里用同一个
    执行器线程主动 ``close_all()``（``CONN_MAX_AGE=0`` 时是幂等空操作）。
    """

    async def handle(scope: Scope, receive: ASGIReceiveCallable, send: ASGISendCallable) -> None:
        async with ThreadSensitiveContext():
            try:
                await app(scope, receive, send)
            finally:
                await sync_to_async(connections.close_all)()

    return handle


def pooled_http(app: ASGI3Application) -> ASGI3Application:
    """沿用 Django 每请求独占的线程；在该线程结束前处理异常退出。"""

    async def handle(scope: Scope, receive: ASGIReceiveCallable, send: ASGISendCallable) -> None:
        sse = False

        async def forward(message: ASGISendEvent) -> None:
            nonlocal sse
            if message["type"] == "http.response.start":
                sse = any(
                    name.lower() == b"content-type" and value.lower().startswith(b"text/event-stream")
                    for name, value in message.get("headers", [])
                )
            # SSE 首帧前释放鉴权连接；生成器执行 ORM 后在下一帧归还。
            # 普通下载可能使用服务端游标，不能在中途释放。
            if sse:
                await release_request_slot()
            await send(message)

        # 默认 ThreadSensitiveContext 可重入。不能提供共享 executor，尤其不能
        # 把 SET、业务 SQL、close 调度到不同线程。
        async with ThreadSensitiveContext():
            token = _request.set(_Request())
            finished = False
            try:
                await app(scope, receive, forward)
                finished = True
            finally:
                _request.reset(token)
                if not finished:
                    # ASGI send 异常、服务端强制取消可能跳过 Django 的 request_finished。
                    await sync_to_async(close_old_connections)()

    return handle
