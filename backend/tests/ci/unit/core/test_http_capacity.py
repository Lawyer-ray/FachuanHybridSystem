"""HTTP 并发按 worker 与请求类型隔离，不让流、断连或慢上传占住所有普通槽。"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured

from apps.core.infrastructure.http_capacity import limit_http


@pytest.fixture(autouse=True)
def lanes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WEB_MAX_INFLIGHT", "1")
    monkeypatch.setenv("WEB_STREAM_MAX_INFLIGHT", "1")


def test_disabled_and_invalid_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    async def app(scope: Any, receive: Any, send: Any) -> None:
        raise AssertionError

    monkeypatch.delenv("WEB_MAX_INFLIGHT")
    with pytest.raises(ImproperlyConfigured):
        limit_http(app)
    monkeypatch.delenv("WEB_STREAM_MAX_INFLIGHT")
    assert limit_http(app) is app
    for bad in ("-1", "bad", "1.5", "1000000"):
        monkeypatch.setenv("WEB_STREAM_MAX_INFLIGHT", bad)
        with pytest.raises(ImproperlyConfigured):
            limit_http(app)


async def _request(app: Any, path: str, method: str = "GET", *, wait: asyncio.Event | None = None) -> list[Any]:
    messages = []

    async def send(message: Any) -> None:
        messages.append(message)

    async def receive() -> Any:
        raise AssertionError("拒绝请求时不应读取上传正文")

    await app(
        {"type": "http", "method": method, "root_path": "/law", "path": "/law" + path, "wait": wait}, receive, send
    )
    return messages


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "route",
    [
        "/api/v1/agent/sessions/example/messages/",
        "/api/v1/agent/sessions/example/regenerate",
        "/api/v1/llm/chat/stream",
        "/api/v1/documents/preservation-renewal/extract/stream",
    ],
)
async def test_streams_do_not_take_regular_slots(route: str) -> None:
    async def app(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200})
        if scope["wait"]:
            scope["wait"].set()
            await asyncio.Event().wait()
        await send({"type": "http.response.body", "body": b"ok"})

    wrapped = limit_http(app)
    started = asyncio.Event()
    stream = asyncio.create_task(_request(wrapped, route, "POST", wait=started))
    await asyncio.wait_for(started.wait(), 2)
    busy = await _request(wrapped, route, "POST")
    assert busy[0]["status"] == 503 and b"WEB_CAPACITY_EXCEEDED" in busy[1]["body"]
    headers = dict(busy[0]["headers"])
    assert headers[b"cache-control"] == b"no-store" and int(headers[b"retry-after"]) >= 1
    assert headers[b"x-web-capacity"] == b"busy"
    assert (await _request(wrapped, "/api/v1/agent/sessions/example/messages"))[0]["status"] == 200
    assert (await _request(wrapped, "/api/v1/agent/sessions/example/abort", "POST"))[0]["status"] == 200
    started.clear()
    ordinary = asyncio.create_task(_request(wrapped, "/business", wait=started))
    await asyncio.wait_for(started.wait(), 2)
    assert (await _request(wrapped, "/business", "HEAD"))[1]["body"] == b""
    assert (await _request(wrapped, "/api/v1/health/ready"))[0]["status"] == 503
    assert (await _request(wrapped, "/api/v1/health/live/extra"))[0]["status"] == 503
    assert (await _request(wrapped, "/health/"))[0]["status"] == 200
    assert (await _request(wrapped, "/api/v1/health/live"))[0]["status"] == 200
    for task in (ordinary, stream):
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert (await _request(wrapped, "/business"))[0]["status"] == 200
    assert (await _request(wrapped, route, "POST"))[0]["status"] == 200


@pytest.mark.asyncio
async def test_exception_does_not_leak_slot() -> None:
    async def app(scope: Any, receive: Any, send: Any) -> None:
        raise BrokenPipeError

    wrapped = limit_http(app)
    for _ in range(2):
        with pytest.raises(BrokenPipeError):
            await _request(wrapped, "/business")
