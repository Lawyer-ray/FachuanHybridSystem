"""收件箱实时 SSE 事件流服务（基于 Valkey/Redis PubSub）。

当 IMAP IDLE 守护进程或手动/定时同步完成新邮件落库时，``publish_inbox_event``
向 Valkey 发布消息，本服务将事件实时推送给已打开 ``/material-prep`` 的浏览器标签页，
实现「秒级到达 + 自动刷新」，无需高频轮询。
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from django.conf import settings
from django.http import StreamingHttpResponse

from apps.message_hub.services.mail_common import INBOX_EVENTS_CHANNEL_PREFIX

logger = logging.getLogger("apps.message_hub")

_KEEPALIVE_SECONDS = 25.0


def _resolve_redis_url() -> str:
    url = getattr(settings, "REDIS_URL", None) or getattr(settings, "VALKEY_URL", None)
    if isinstance(url, str) and url:
        return url
    caches = getattr(settings, "CACHES", {})
    default_loc = caches.get("default", {}).get("LOCATION", "")
    if isinstance(default_loc, str) and default_loc.startswith(("redis://", "rediss://", "valkey://")):
        return default_loc
    return ""


async def _iter_inbox_sse(user_id: int | None, is_superuser: bool) -> AsyncIterator[str]:
    """异步生成 SSE 帧：连接成功发 ready，每 25 秒发 keepalive，有新邮件事件立即转发。"""
    yield f"event: ready\ndata: {json.dumps({'ok': True})}\n\n"

    redis_url = _resolve_redis_url()
    if not redis_url:
        # 无 Valkey 环境优雅退化为保活心跳流，不报错、不占满线程
        while True:
            await asyncio.sleep(_KEEPALIVE_SECONDS)
            yield ": keepalive\n\n"

    try:
        from valkey import asyncio as aiovalkey
    except ImportError:
        while True:
            await asyncio.sleep(_KEEPALIVE_SECONDS)
            yield ": keepalive\n\n"

    channel = (
        f"{INBOX_EVENTS_CHANNEL_PREFIX}all"
        if is_superuser or not user_id
        else f"{INBOX_EVENTS_CHANNEL_PREFIX}{user_id}"
    )
    client: Any = None
    pubsub: Any = None
    try:
        client = aiovalkey.Valkey.from_url(redis_url, socket_connect_timeout=3.0)
        pubsub = client.pubsub()
        await pubsub.subscribe(channel)
        while True:
            msg = await pubsub.get_message(ignore_subscribe_messages=True, timeout=_KEEPALIVE_SECONDS)
            if msg and msg.get("type") == "message":
                raw = msg.get("data")
                data_str = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw or "{}")
                yield f"event: inbox\ndata: {data_str}\n\n"
            else:
                yield ": keepalive\n\n"
    except (asyncio.CancelledError, GeneratorExit):
        return
    except (OSError, RuntimeError, ValueError) as exc:
        logger.debug("收件箱 SSE 订阅断开（客户端可自动重连）: %s", exc)
        yield f"event: error\ndata: {json.dumps({'retry': True})}\n\n"
    finally:
        if pubsub is not None:
            try:
                await pubsub.unsubscribe(channel)
                await pubsub.aclose()
            except (OSError, RuntimeError):
                pass
        if client is not None:
            try:
                await client.aclose()
            except (OSError, RuntimeError):
                pass


def build_inbox_events_response(user: Any) -> StreamingHttpResponse:
    """装配 SSE 响应（符合 gzip_sse_safe 门禁与 Nginx 无缓冲要求）。"""
    user_id = getattr(user, "id", None)
    is_superuser = bool(getattr(user, "is_superuser", False))
    response = StreamingHttpResponse(
        _iter_inbox_sse(user_id=user_id, is_superuser=is_superuser),
        content_type="text/event-stream; charset=utf-8",
    )
    response["Cache-Control"] = "no-cache, no-transform"
    response["X-Accel-Buffering"] = "no"
    return response
