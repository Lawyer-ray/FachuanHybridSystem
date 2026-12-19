"""ASGI 入口按 Web worker 隔离普通请求和生成流；默认不改变部署容量。"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass

from asgiref.typing import ASGI3Application, ASGIReceiveCallable, ASGISendCallable, Scope
from django.core.exceptions import ImproperlyConfigured

from apps.core.middleware.probe_paths import LIVENESS_PATHS

logger = logging.getLogger(__name__)

_STREAM_PATHS = frozenset({"/api/v1/llm/chat/stream", "/api/v1/documents/preservation-renewal/extract/stream"})
_AGENT_STREAM = re.compile(r"/api/v1/agent/sessions/[^/]+/(messages|regenerate)")
_BUSY = '{"code":"WEB_CAPACITY_EXCEEDED","detail":"当前请求较多，请稍后重试。"}'.encode()


@dataclass
class _Lane:
    limit: int
    active: int = 0
    rejected: int = 0
    log_after: float = 0

    def reject(self, lane: str) -> None:
        self.rejected += 1
        now = time.monotonic()
        if now >= self.log_after:
            self.log_after = now + 10
            logger.warning("web_capacity_exceeded lane=%s limit=%d rejected_total=%d", lane, self.limit, self.rejected)


def _limit(name: str) -> int:
    raw = os.environ.get(name, "").strip() or "0"
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 6:
        raise ImproperlyConfigured(f"{name} 应为非负整数（最多 6 位）")
    return int(raw)


def limit_http(app: ASGI3Application) -> ASGI3Application:
    """在 Django 收请求体、分配线程和借连接之前快速拒绝，不在内存中无限排队。

    uvicorn 每个 worker 一个事件循环，检查和占用之间没有 await。直至 ASGI
    调用整体结束才归还，而不是在 view 返回 StreamingHttpResponse 时提前释放。
    """
    regular = _Lane(_limit("WEB_MAX_INFLIGHT"))
    stream = _Lane(_limit("WEB_STREAM_MAX_INFLIGHT"))
    if not regular.limit and not stream.limit:
        return app
    if not regular.limit or not stream.limit:
        raise ImproperlyConfigured("WEB_MAX_INFLIGHT 与 WEB_STREAM_MAX_INFLIGHT 应同时设为正数或同时关闭")

    async def handle(scope: Scope, receive: ASGIReceiveCallable, send: ASGISendCallable) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        path = scope["path"].rstrip("/")
        prefix = scope.get("root_path", "").rstrip("/")
        if prefix and path.startswith(prefix + "/"):
            path = path[len(prefix) :]
        if scope["method"] in {"GET", "HEAD"} and path in LIVENESS_PATHS:
            await app(scope, receive, send)
            return
        long_request = scope["method"] == "POST" and (path in _STREAM_PATHS or _AGENT_STREAM.fullmatch(path))
        lane = stream if long_request else regular
        if lane.active >= lane.limit:
            lane.reject("stream" if long_request else "regular")
            # 防止同时到达的一批客户端在同一秒重试。写入尚未进入应用，不在服务端重放。
            retry = str(2 + lane.rejected % 4).encode("ascii")
            await send(
                {
                    "type": "http.response.start",
                    "status": 503,
                    "trailers": False,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"cache-control", b"no-store"),
                        (b"retry-after", retry),
                        (b"x-web-capacity", b"busy"),
                    ],
                }
            )
            await send(
                {"type": "http.response.body", "body": b"" if scope["method"] == "HEAD" else _BUSY, "more_body": False}
            )
            return
        lane.active += 1
        try:
            await app(scope, receive, send)
        finally:
            lane.active -= 1
        return

    return handle
