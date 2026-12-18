"""Module for middleware gzip sse safe."""

from __future__ import annotations

from django.http import HttpRequest, HttpResponseBase
from django.middleware.gzip import GZipMiddleware

_SSE_CONTENT_TYPE = "text/event-stream"


class SSESafeGZipMiddleware(GZipMiddleware):
    """对 SSE 响应跳过压缩的 GZipMiddleware。

    父类会把 text/event-stream 的 streaming_content 也套上 compress_sequence，
    客户端（EventSource / nginx）收到的不再是明文事件流：事件被塞进 gzip 成员，
    代理层无法按行转发，重连也拿不到已发事件。SSE 事件本身只有几十字节，压缩
    既无收益又破坏流式语义，因此 text/event-stream 一律放行，其余响应仍走父类。

    父类是 MiddlewareMixin（sync_capable + async_capable 双模，__call__ / __acall__
    已分别适配同步与异步链），所以这里只需覆写 process_response。
    """

    def process_response(self, request: HttpRequest, response: HttpResponseBase) -> HttpResponseBase:
        content_type = response.get("Content-Type", "")
        if content_type.startswith(_SSE_CONTENT_TYPE):
            return response
        return super().process_response(request, response)
