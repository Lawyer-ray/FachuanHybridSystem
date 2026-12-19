"""测试 apps.core.middleware.gzip_sse_safe.SSESafeGZipMiddleware。

覆盖：text/event-stream 不被压缩（同步链与异步链各一次）、普通 JSON 仍压缩。
不依赖真实数据库与 URL 路由，get_response 直接返回构造好的响应。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator

from django.http import HttpRequest, HttpResponse, StreamingHttpResponse
from django.test import RequestFactory

from apps.core.middleware.gzip_sse_safe import SSESafeGZipMiddleware

_SSE_CHUNKS = (b"data: hello\n\n", b"data: world\n\n")


def _sse_stream() -> Iterator[bytes]:
    yield from _SSE_CHUNKS


async def _async_sse_stream() -> AsyncIterator[bytes]:
    for chunk in _SSE_CHUNKS:
        yield chunk


class TestSSENotCompressed:
    def test_sync_streaming_response_left_uncompressed(self) -> None:
        def get_response(request: HttpRequest) -> HttpResponse:
            return StreamingHttpResponse(_sse_stream(), content_type="text/event-stream")

        middleware = SSESafeGZipMiddleware(get_response)
        request = RequestFactory().get("/api/stream", HTTP_ACCEPT_ENCODING="gzip")

        response = middleware(request)

        assert "Content-Encoding" not in response
        assert b"".join(response.streaming_content) == b"".join(_SSE_CHUNKS)

    def test_async_streaming_response_left_uncompressed(self) -> None:
        async def get_response(request: HttpRequest) -> HttpResponse:
            return StreamingHttpResponse(_async_sse_stream(), content_type="text/event-stream")

        middleware = SSESafeGZipMiddleware(get_response)
        request = RequestFactory().get("/api/stream", HTTP_ACCEPT_ENCODING="gzip")

        async def _collect() -> tuple[HttpResponse, bytes]:
            response = await middleware(request)
            body = b"".join([chunk async for chunk in response.streaming_content])
            return response, body

        response, body = asyncio.run(_collect())

        assert "Content-Encoding" not in response
        assert body == b"".join(_SSE_CHUNKS)


class TestPlainJSONStillCompressed:
    def test_json_response_compressed(self) -> None:
        payload = '{"items":[' + ",".join(f'{{"id":{i},"name":"案件材料{i}"}}' for i in range(20)) + "]}"
        assert len(payload.encode()) > 200

        def get_response(request: HttpRequest) -> HttpResponse:
            return HttpResponse(payload, content_type="application/json")

        middleware = SSESafeGZipMiddleware(get_response)
        request = RequestFactory().get("/api/items", HTTP_ACCEPT_ENCODING="gzip")

        response = middleware(request)

        assert response["Content-Encoding"] == "gzip"
