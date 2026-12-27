"""chat SSE 保活（``: keepalive`` 注释帧）的纯异步单测。

覆盖 ``apps.agent.api.chat_api.with_keepalive`` / ``chat_sse_keepalive_seconds``
与 ``_sse_response`` 自动包装异步内容的行为：慢源穿插保活、快源不插、异常上抛、
空源正常结束、提前关闭/取消时收掉取帧任务与内层生成器、bytes/str 类型一致，
以及内层生成器跨帧的 ContextVar token 不因换 task 失效（守 ``async with`` 亲和性）。

不连 DB、不跑 Django ORM：只用 asyncio 事件循环。
"""

from __future__ import annotations

import asyncio
import contextvars
from collections.abc import AsyncIterator
from typing import Any

import pytest

from apps.agent.api import chat_api

KEEPALIVE_BYTES = b": keepalive\n\n"
KEEPALIVE_STR = ": keepalive\n\n"


async def _fast_bytes_source() -> AsyncIterator[bytes]:
    yield b"data: a\n\n"
    yield b"data: b\n\n"


async def _empty_source() -> AsyncIterator[bytes]:
    if False:  # pragma: no cover - 只用于让函数成为 async generator
        yield b""


def test_with_keepalive_inserts_comments_while_waiting_and_preserves_order() -> None:
    """等下一帧超过 interval：按 interval 反复吐 ``: keepalive``，门打开后业务帧原样到达（不丢、不重排）。"""

    async def run() -> list[bytes]:
        gate = asyncio.Event()

        async def gated() -> AsyncIterator[bytes]:
            yield b"data: first\n\n"
            await gate.wait()
            yield b"data: second\n\n"

        agen = chat_api.with_keepalive(gated(), interval=0.02)
        frames: list[bytes] = []
        frames.append(await anext(agen))
        # 源停在 gate 上：连续三次取帧都只能拿到保活注释。
        for _ in range(3):
            frames.append(await anext(agen))
        gate.set()
        frames.append(await anext(agen))
        with pytest.raises(StopAsyncIteration):
            await anext(agen)
        return frames

    frames = asyncio.run(run())
    assert frames == [
        b"data: first\n\n",
        KEEPALIVE_BYTES,
        KEEPALIVE_BYTES,
        KEEPALIVE_BYTES,
        b"data: second\n\n",
    ]
    assert all(isinstance(frame, bytes) for frame in frames)


def test_with_keepalive_does_not_insert_for_fast_source() -> None:
    """快源：不插任何 keepalive，帧序与内容完全不变。"""

    async def run() -> list[bytes]:
        return [frame async for frame in chat_api.with_keepalive(_fast_bytes_source(), interval=5.0)]

    assert asyncio.run(run()) == [b"data: a\n\n", b"data: b\n\n"]


def test_with_keepalive_empty_source_returns_empty() -> None:
    """空源：正常结束、不插 keepalive。"""

    async def run() -> list[bytes]:
        return [frame async for frame in chat_api.with_keepalive(_empty_source(), interval=5.0)]

    assert asyncio.run(run()) == []


def test_with_keepalive_propagates_source_exception_and_closes_source() -> None:
    """内层异常原样上抛（不吞、不转错误帧），且源生成器的 finally 已执行。"""
    closed = False

    async def boom() -> AsyncIterator[bytes]:
        nonlocal closed
        try:
            yield b"data: before\n\n"
            raise ValueError("source exploded")
        finally:
            closed = True

    async def run() -> list[bytes]:
        seen: list[bytes] = []
        with pytest.raises(ValueError, match="source exploded"):
            async for frame in chat_api.with_keepalive(boom(), interval=5.0):
                seen.append(frame)
        return seen

    assert asyncio.run(run()) == [b"data: before\n\n"]
    assert closed is True


def test_with_keepalive_preserves_str_frame_type() -> None:
    """str 源：keepalive 也是 str（不混 bytes，StreamingHttpResponse 才不会被 make_bytes 二次处理）。"""

    async def run() -> list[str]:
        gate = asyncio.Event()

        async def slow_str() -> AsyncIterator[str]:
            yield "data: ok\n\n"
            await gate.wait()
            yield "data: done\n\n"

        agen = chat_api.with_keepalive(slow_str(), interval=0.02)
        frames = [await anext(agen)]
        frames.append(await anext(agen))
        gate.set()
        frames.append(await anext(agen))
        with pytest.raises(StopAsyncIteration):
            await anext(agen)
        return frames

    frames = asyncio.run(run())
    assert frames == ["data: ok\n\n", KEEPALIVE_STR, "data: done\n\n"]
    assert all(isinstance(frame, str) for frame in frames)


def test_with_keepalive_early_close_cancels_pending_and_runs_finally() -> None:
    """提前关闭（客户端断开）：挂起的取帧被取消、源 finally 执行、不留悬挂任务。"""
    closed = False
    started = asyncio.Event()

    async def stalled() -> AsyncIterator[bytes]:
        nonlocal closed
        try:
            yield b"data: one\n\n"
            started.set()
            await asyncio.sleep(30)
            yield b"data: never\n\n"
        finally:
            closed = True

    async def run() -> tuple[list[bytes], set[asyncio.Task[Any]]]:
        agen = chat_api.with_keepalive(stalled(), interval=0.02)
        frames: list[bytes] = [await anext(agen), await anext(agen)]
        await started.wait()
        await agen.aclose()
        await asyncio.sleep(0)
        return frames, asyncio.all_tasks() - {asyncio.current_task()}

    frames, leaked = asyncio.run(run())
    assert frames == [b"data: one\n\n", KEEPALIVE_BYTES]
    assert closed is True
    assert leaked == set()


def test_with_keepalive_keeps_single_task_affinity_for_contextvars() -> None:
    """内层生成器全程必须跑在同一个 task：跨 task 取帧会让 ``set/reset`` 抛
    ``Token was created in a different Context``（anyio cancel scope 也会炸）。"""
    cv: contextvars.ContextVar[str] = contextvars.ContextVar("keepalive-affinity", default="unset")
    task_ids: set[int] = set()

    async def run() -> list[bytes]:
        gate = asyncio.Event()

        async def with_context_scope() -> AsyncIterator[bytes]:
            task_ids.add(id(asyncio.current_task()))
            token = cv.set("inside")
            try:
                yield b"data: 1\n\n"
                await asyncio.sleep(0)
                task_ids.add(id(asyncio.current_task()))
                yield b"data: 2\n\n"
                await gate.wait()
                task_ids.add(id(asyncio.current_task()))
                yield b"data: 3\n\n"
            finally:
                cv.reset(token)

        agen = chat_api.with_keepalive(with_context_scope(), interval=0.02)
        frames = [await anext(agen), await anext(agen), await anext(agen)]
        gate.set()
        frames.append(await anext(agen))
        with pytest.raises(StopAsyncIteration):
            await anext(agen)
        return frames

    frames = asyncio.run(run())
    assert frames == [b"data: 1\n\n", b"data: 2\n\n", KEEPALIVE_BYTES, b"data: 3\n\n"]
    assert len(task_ids) == 1
    assert cv.get() == "unset"


def test_with_keepalive_outer_task_cancellation_cleans_up() -> None:
    """外层消费 task 被取消：挂起的取帧被取消、源 finally 执行、不泄漏任务。"""
    closed = False

    async def stalled() -> AsyncIterator[bytes]:
        nonlocal closed
        try:
            yield b"data: first\n\n"
            await asyncio.sleep(30)
        finally:
            closed = True

    async def run() -> set[asyncio.Task[Any]]:
        async def consume() -> None:
            agen = chat_api.with_keepalive(stalled(), interval=0.01)
            async for _ in agen:
                pass

        task = asyncio.create_task(consume())
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0)
        return asyncio.all_tasks() - {asyncio.current_task()}

    assert asyncio.run(run()) == set()
    assert closed is True


def test_with_keepalive_does_not_prefetch_next_frame() -> None:
    """按需取帧：拉到第一帧后不得预取第二帧（保持与原 ``async for`` 一致的时序/背压）。"""
    pulled: list[int] = []

    async def counted() -> AsyncIterator[bytes]:
        for index in range(3):
            pulled.append(index)
            yield f"data: {index}\n\n".encode()

    async def run() -> bytes:
        agen = chat_api.with_keepalive(counted(), interval=5.0)
        first = await anext(agen)
        await asyncio.sleep(0)
        assert pulled == [0]
        await agen.aclose()
        return first

    assert asyncio.run(run()) == b"data: 0\n\n"


@pytest.mark.parametrize("bad", ["0", "-1", "nan", "inf", "not-a-number"])
def test_keepalive_seconds_env_falls_back_on_invalid(monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    monkeypatch.setenv(chat_api.CHAT_SSE_KEEPALIVE_SECONDS_ENV, bad)
    assert chat_api.chat_sse_keepalive_seconds() == chat_api.DEFAULT_CHAT_SSE_KEEPALIVE_SECONDS


def test_keepalive_seconds_env_override_and_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(chat_api.CHAT_SSE_KEEPALIVE_SECONDS_ENV, raising=False)
    assert chat_api.chat_sse_keepalive_seconds() == 20.0
    monkeypatch.setenv(chat_api.CHAT_SSE_KEEPALIVE_SECONDS_ENV, " 12.5 ")
    assert chat_api.chat_sse_keepalive_seconds() == 12.5


def test_sse_response_wraps_async_content_with_keepalive(monkeypatch: pytest.MonkeyPatch) -> None:
    """``_sse_response`` 自动包装异步生成器；响应头（含反代禁缓冲）保持不变。"""
    monkeypatch.setenv(chat_api.CHAT_SSE_KEEPALIVE_SECONDS_ENV, "0.02")

    async def slow() -> AsyncIterator[bytes]:
        yield b"data: x\n\n"
        await asyncio.sleep(0.08)
        yield b"data: y\n\n"

    response = chat_api._sse_response(slow())
    assert response.is_async is True
    assert response["Content-Type"].startswith("text/event-stream")
    assert response["Cache-Control"] == "no-cache"
    assert response["X-Accel-Buffering"] == "no"

    async def collect() -> list[bytes]:
        return [part async for part in response.streaming_content]

    parts = asyncio.run(collect())
    assert parts[0] == b"data: x\n\n"
    assert parts[-1] == b"data: y\n\n"
    assert KEEPALIVE_BYTES in parts


def test_sse_response_keeps_sync_iterables_working() -> None:
    """同步迭代器（立即结束的错误回执）不包保活、行为不变。"""
    response = chat_api._sse_response(iter([b"data: {}\n\n"]))
    assert response.is_async is False
    assert b"".join(response.streaming_content) == b"data: {}\n\n"
