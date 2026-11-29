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
import threading
from collections import deque
from dataclasses import dataclass, replace
from typing import Any

from .base import BackendError, BackendErrorKind, LiveBackendHandle

logger = logging.getLogger(__name__)

MAX_RUNS_ENV = "FACHUAN_PYDANTIC_AI_MAX_RUNS"
DEFAULT_MAX_RUNS = 8
QUEUE_TIMEOUT_ENV = "FACHUAN_PYDANTIC_AI_QUEUE_TIMEOUT"
DEFAULT_QUEUE_TIMEOUT_SECONDS = 60.0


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


def queue_timeout_seconds() -> float:
    """并发槽位排队超时（秒，默认 60s 对齐 ``pi/pool.py``；``0`` 表示不设上限）。"""
    raw = os.environ.get(QUEUE_TIMEOUT_ENV, "").strip()
    if not raw:
        return DEFAULT_QUEUE_TIMEOUT_SECONDS
    try:
        return max(0.0, float(raw))
    except ValueError:
        logger.warning("%s=%r 无法解析，使用默认 %s", QUEUE_TIMEOUT_ENV, raw, DEFAULT_QUEUE_TIMEOUT_SECONDS)
        return DEFAULT_QUEUE_TIMEOUT_SECONDS


@dataclass
class _SlotWaiter:
    """单条跨 loop 排队条目（``settled`` 保证取消/超时/唤醒三路幂等，杜绝双释与泄漏）。"""

    loop: asyncio.AbstractEventLoop
    event: asyncio.Event
    settled: bool = False


class RunSlots:
    """进程级跨事件循环并发闸门（线程安全计数 + 跨 loop 公平排队 + 60s 超时 + 零泄漏取消）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._in_flight = 0
        self._waiters: deque[_SlotWaiter] = deque()

    def try_acquire_or_enqueue(self) -> tuple[bool, int, _SlotWaiter | None]:
        """立即抢位，满载时先登记排队并返回位次（便于调用方在阻塞前即刻播报 ``queued`` 帧）。"""
        loop = asyncio.get_running_loop()
        limit = max_runs()
        with self._lock:
            if self._in_flight < limit and not self._waiters:
                self._in_flight += 1
                return True, 0, None
            waiter = _SlotWaiter(loop=loop, event=asyncio.Event())
            self._waiters.append(waiter)
            return False, len(self._waiters), waiter

    def cancel_waiter(self, waiter: _SlotWaiter) -> None:
        """幂等撤销尚未完成获取的排队条目；若 ``release()`` 已将许可交接给它，立即归还。"""
        handed_slot = False
        with self._lock:
            if waiter.settled:
                return
            waiter.settled = True
            try:
                self._waiters.remove(waiter)
            except ValueError:
                # 队列里已找不到该条目：说明 release() 已将其 popleft 并把许可交接给本协程，
                # 无论 call_soon_threadsafe(event.set) 是否已执行，都必须归还许可，杜绝槽位永久泄漏。
                handed_slot = True
        if handed_slot:
            self.release()

    async def wait_for_slot(self, waiter: _SlotWaiter, *, timeout: float | None = None) -> None:
        """等待排队条目拿到许可（用 ``asyncio.timeout`` 避免 ``wait_for`` 跳过清理分支）。"""
        effective_timeout = queue_timeout_seconds() if timeout is None else timeout
        try:
            if effective_timeout > 0:
                async with asyncio.timeout(effective_timeout):
                    await waiter.event.wait()
            else:
                await waiter.event.wait()
        except TimeoutError as exc:
            self.cancel_waiter(waiter)
            raise BackendError(
                BackendErrorKind.BUSY,
                "当前使用人数较多，排队等待超时，请稍后重试",
                retryable=True,
            ) from exc
        except BaseException:
            self.cancel_waiter(waiter)
            raise
        with self._lock:
            waiter.settled = True

    async def acquire(self, *, timeout: float | None = None) -> tuple[bool, int]:
        acquired_now, position, waiter = self.try_acquire_or_enqueue()
        if acquired_now or waiter is None:
            return False, 0
        await self.wait_for_slot(waiter, timeout=timeout)
        return True, position

    def release(self) -> None:
        """归还一个执行位并迭代唤醒下一位活事件循环里的排队者（无递归，杜绝 RecursionError）。"""
        while True:
            wake: _SlotWaiter | None = None
            with self._lock:
                while self._waiters:
                    candidate = self._waiters.popleft()
                    if candidate.loop.is_closed():
                        candidate.settled = True
                        continue
                    wake = candidate
                    break
                if wake is None:
                    self._in_flight = max(0, self._in_flight - 1)
                    return
            try:
                wake.loop.call_soon_threadsafe(wake.event.set)
                return
            except RuntimeError:
                # 目标事件循环在唤醒瞬间刚关闭：继续迭代把许可转交下一位排队者
                with self._lock:
                    wake.settled = True
                continue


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
