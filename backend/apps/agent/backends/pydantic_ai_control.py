"""pydantic-ai 运行中控制面：``LiveBackendHandle``（插话 / 追问 / 中止 / 统计）与并发执行位。

- ``steer(message)``：通过自定义 ``AbstractCapability.before_model_request`` 在当前工具
  调用跑完后、下次 LLM 请求前把律师插话实时注入对话（与 ``pi`` 的 ``steer`` 语义严格一致）；
- ``follow_up(message)``：入队追加轮次，在当前轮收尾后继续沿用结构化历史无缝执行；
- ``abort()``：触发 ``CancellationToken.cancel()`` 并取消后台 ``run_task``；
- ``get_stats()``：实时返回 token 用量与上下文水位；
- ``_RunSlots``：按 ``FACHUAN_PYDANTIC_AI_MAX_RUNS``（默认 8）限流并发，满载排队并播报位次。
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, replace
from typing import Any

from .base import LiveBackendHandle

logger = logging.getLogger(__name__)

MAX_RUNS_ENV = "FACHUAN_PYDANTIC_AI_MAX_RUNS"
DEFAULT_MAX_RUNS = 8


def max_runs() -> int:
    """并发运行上限（>=1），防高并发瞬间打满上游网关。"""
    raw = os.environ.get(MAX_RUNS_ENV, "").strip()
    if not raw:
        return DEFAULT_MAX_RUNS
    try:
        return max(1, int(raw))
    except ValueError:
        logger.warning("%s=%r 无法解析，使用默认 %s", MAX_RUNS_ENV, raw, DEFAULT_MAX_RUNS)
        return DEFAULT_MAX_RUNS


class RunSlots:
    """并发闸门（按事件循环自建 ``asyncio.Semaphore``，超出排队不拒绝）。"""

    def __init__(self) -> None:
        self._sem: asyncio.Semaphore | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._waiting = 0
        self._limit = 0

    def _ensure(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        limit = max_runs()
        if self._sem is None or self._loop is not loop or self._limit != limit:
            self._sem = asyncio.Semaphore(limit)
            self._loop = loop
            self._limit = limit
        return self._sem

    async def acquire(self) -> tuple[bool, int]:
        sem = self._ensure()
        position = self._waiting + 1
        waited = sem.locked()
        self._waiting += 1
        try:
            await sem.acquire()
        finally:
            self._waiting -= 1
        return waited, position

    def release(self) -> None:
        if self._sem is not None:
            self._sem.release()


_SLOTS = RunSlots()


def get_run_slots() -> RunSlots:
    return _SLOTS


@dataclass
class LiveRunState:
    """单轮可变的运行中控制与统计状态（供 ``PydanticAiHandle`` 与 ``SteerCapability`` 共享）。"""

    run_id: str
    cancel_token: Any
    steer_queue: asyncio.Queue[str]
    follow_up_queue: asyncio.Queue[str]
    run_task: asyncio.Task[Any] | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    context_used: int = 0
    context_total: int = 0
    aborted: bool = False

    def drain_steers(self) -> list[str]:
        items: list[str] = []
        while True:
            try:
                items.append(self.steer_queue.get_nowait())
            except asyncio.QueueEmpty:
                return items

    def drain_follow_ups(self) -> list[str]:
        items: list[str] = []
        while True:
            try:
                items.append(self.follow_up_queue.get_nowait())
            except asyncio.QueueEmpty:
                return items

    def pop_follow_up(self) -> str | None:
        try:
            return self.follow_up_queue.get_nowait()
        except asyncio.QueueEmpty:
            return None


class PydanticAiHandle(LiveBackendHandle):
    """``pydantic-ai`` 运行中控制柄（实现 ``LiveBackendHandle`` 协议）。"""

    kind = "pydantic-ai"

    def __init__(self, state: LiveRunState) -> None:
        self.run_id = state.run_id
        self._state = state

    async def steer(self, message: str) -> str:
        text = (message or "").strip()
        if not text:
            return "ignored"
        await self._state.steer_queue.put(text)
        return "queued"

    async def follow_up(self, message: str) -> str:
        text = (message or "").strip()
        if not text:
            return "ignored"
        await self._state.follow_up_queue.put(text)
        return "queued"

    async def clear_queue(self) -> list[str]:
        """撤回尚未消费的插话与追问队列，返回撤回的原文（对齐 ``DELETE /sessions/{id}/queue``）。"""
        return [*self._state.drain_steers(), *self._state.drain_follow_ups()]

    async def abort(self) -> bool:
        self._state.aborted = True
        cancel = getattr(self._state.cancel_token, "cancel", None)
        if callable(cancel):
            cancel()
        task = self._state.run_task
        if task is not None and not task.done():
            task.cancel()
            return True
        return False

    async def get_stats(self) -> dict[str, Any]:
        stats: dict[str, Any] = {}
        if self._state.input_tokens + self._state.output_tokens > 0:
            stats.update(
                {
                    "input_tokens": self._state.input_tokens,
                    "output_tokens": self._state.output_tokens,
                    "cache_read_tokens": self._state.cache_read_tokens,
                    "cache_write_tokens": self._state.cache_write_tokens,
                }
            )
        if self._state.context_used > 0:
            stats["context_used"] = self._state.context_used
            stats["context_total"] = self._state.context_total
        return stats


def build_steer_capability(state: LiveRunState) -> Any:
    """构造挂在 ``before_model_request`` 的实时插话注入 Capability。"""
    from pydantic_ai.capabilities import AbstractCapability
    from pydantic_ai.messages import ModelRequest, UserPromptPart

    class _SteerCapability(AbstractCapability[Any]):
        async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
            steers = state.drain_steers()
            if not steers:
                return request_context
            joined = "\n\n".join(steers)
            injected = ModelRequest(parts=[UserPromptPart(content=f"[律师运行中插话补充指令]\n{joined}")])
            return replace(request_context, messages=[*request_context.messages, injected])

    return _SteerCapability()
