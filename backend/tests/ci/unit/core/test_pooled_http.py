"""模拟池槽，验证真实 asgiref 线程、事务边界和 ASGI 取消路径。"""

from __future__ import annotations

import asyncio
import threading
from typing import Any
from unittest.mock import MagicMock

import pytest
from asgiref.sync import sync_to_async
from django.http import HttpRequest, HttpResponse
from django.utils.functional import SimpleLazyObject

from apps.core.infrastructure import db_workers, pooled_http
from apps.core.middleware.db_statement_timeout import DbStatementTimeoutMiddleware
from apps.organization.middleware import OrgAccessMiddleware


def _connection() -> MagicMock:
    db = MagicMock(alias="default", settings_dict={"OPTIONS": {"pool": True}}, in_atomic_block=False)
    db.get_autocommit.return_value = True
    return db


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["return", "raise", "cancel"])
async def test_parallel_worker_returns_its_own_slot(monkeypatch: pytest.MonkeyPatch, outcome: str) -> None:
    calls: list[tuple[str, threading.Thread]] = []
    started = asyncio.Event()
    release = threading.Event()
    finished = asyncio.Event()
    loop = asyncio.get_running_loop()
    db = _connection()
    db.connection = None
    local = MagicMock()
    local.all.return_value = [db]
    monkeypatch.setattr(db_workers, "connections", local)

    def close() -> None:
        calls.append(("close", threading.current_thread()))
        loop.call_soon_threadsafe(finished.set)

    db.close_if_unusable_or_obsolete.side_effect = close

    def query(value: int) -> int:
        db.connection = object()
        calls.append(("borrow", threading.current_thread()))
        loop.call_soon_threadsafe(started.set)
        assert release.wait(3)
        if outcome == "raise":
            raise ValueError("query failed")
        return value

    task = asyncio.create_task(db_workers.parallel_db(query)(42))
    try:
        await asyncio.wait_for(started.wait(), 2)
        if outcome == "cancel":
            task.cancel()
    finally:
        release.set()
    if outcome == "return":
        assert await task == 42
    else:
        with pytest.raises(asyncio.CancelledError if outcome == "cancel" else ValueError):
            await task
    await asyncio.wait_for(finished.wait(), 2)
    assert [name for name, _ in calls] == ["borrow", "close"]
    assert calls[0][1] is calls[1][1] and calls[0][1] is not threading.current_thread()


@pytest.mark.asyncio
async def test_checkout_timeout_follows_parallel_queries_not_other_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("apps.core.middleware.db_statement_timeout.settings.DEBUG", False)
    monkeypatch.setenv("DB_WEB_STATEMENT_TIMEOUT_MS", "5100")
    monkeypatch.setenv("DB_HEALTH_STATEMENT_TIMEOUT_MS", "1200")

    def query(ms: int) -> None:
        db = _connection()
        pooled_http._on_checkout(connection=db)
        execute = db.cursor.return_value.__enter__.return_value.execute
        execute.assert_called_once_with("SELECT set_config('statement_timeout', %s, false)", [str(ms)])

    async def view(request: HttpRequest) -> HttpResponse:
        ms = 1200 if request.path_info.endswith("ready") else 5100
        await sync_to_async(query)(ms)
        await db_workers.parallel_db(query)(ms)
        await sync_to_async(query)(ms)
        return HttpResponse("ok")

    async def app(scope: Any, receive: Any, send: Any) -> None:
        request = HttpRequest()
        request.path_info = scope["path"]
        response = await DbStatementTimeoutMiddleware(view)(request)
        assert response.content == b"ok"
        db = _connection()
        pooled_http._on_checkout(connection=db)
        db.cursor.assert_not_called()

    wrapped: Any = pooled_http.pooled_http(app)
    await asyncio.gather(*(wrapped({"path": p}, None, None) for p in ("/api/v1/health/ready", "/business")))
    assert not pooled_http.in_pooled_request()
    raw = MagicMock()
    pooled_http.reset_pool_connection(raw)
    raw.execute.assert_called_once_with("RESET statement_timeout")


@pytest.mark.asyncio
@pytest.mark.parametrize("sse,atomic", [(True, False), (True, True), (False, False)])
async def test_stream_releases_only_idle_sse_and_handles_send_error(
    monkeypatch: pytest.MonkeyPatch, sse: bool, atomic: bool
) -> None:
    db = _connection()
    db.in_atomic_block = atomic
    monkeypatch.setattr(pooled_http, "connection", db)
    cleanup: list[threading.Thread] = []
    monkeypatch.setattr(pooled_http, "close_old_connections", lambda: cleanup.append(threading.current_thread()))

    async def app(scope: Any, receive: Any, send: Any) -> None:
        cleanup.append(await sync_to_async(threading.current_thread)())
        mime = b"text/event-stream; charset=utf-8" if sse else b"application/pdf"
        await sync_to_async(pooled_http._on_checkout)(connection=db)
        await send({"type": "http.response.start", "headers": [(b"Content-Type", mime)]})
        for _ in range(3):
            await send({"type": "http.response.body", "more_body": True})
        assert db.close.call_count == int(sse and not atomic)
        await sync_to_async(pooled_http._on_checkout)(connection=db)
        await send({"type": "http.response.body", "more_body": False})

    async def broken_send(message: dict[str, Any]) -> None:
        if message.get("more_body") is False:
            raise BrokenPipeError

    wrapped: Any = pooled_http.pooled_http(app)
    with pytest.raises(BrokenPipeError):
        await wrapped({}, None, broken_send)
    assert db.close.call_count == 2 * int(sse and not atomic)
    assert len(cleanup) == 2 and cleanup[0] is cleanup[1]
    assert not pooled_http.in_pooled_request()


@pytest.mark.asyncio
async def test_non_pooled_request_closes_connections_on_request_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    """非池化 ASGI：请求结束在同一条执行器线程上关闭连接，避免线程销毁后连接变孤儿。"""
    closed: list[threading.Thread] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await sync_to_async(lambda: closed.append(threading.current_thread()))()

    monkeypatch.setattr(
        pooled_http, "connections", MagicMock(close_all=lambda: closed.append(threading.current_thread()))
    )
    wrapped: Any = pooled_http.close_request_connections(app)
    await wrapped({}, None, None)
    # close_all 落在同一个 ThreadSensitiveContext 执行器线程上（与请求体同线程）
    assert len(closed) == 2 and closed[0] is closed[1] and closed[0] is not threading.current_thread()


@pytest.mark.asyncio
async def test_non_pooled_request_closes_connections_on_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[threading.Thread] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        raise BrokenPipeError

    monkeypatch.setattr(
        pooled_http, "connections", MagicMock(close_all=lambda: calls.append(threading.current_thread()))
    )
    wrapped: Any = pooled_http.close_request_connections(app)
    with pytest.raises(BrokenPipeError):
        await wrapped({}, None, None)
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/health/", "/api/v1/health/live/"])
async def test_liveness_does_not_resolve_session_user(path: str) -> None:
    def unavailable() -> None:
        raise AssertionError("must not fetch session from DB or cache")

    async def live(request: HttpRequest) -> HttpResponse:
        return HttpResponse("ok")

    request = HttpRequest()
    request.path_info = path
    request.user = SimpleLazyObject(unavailable)
    request.COOKIES["sessionid"] = "synthetic"
    response = await OrgAccessMiddleware(live)(request)
    assert response.content == b"ok"
