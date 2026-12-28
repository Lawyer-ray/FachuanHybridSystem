"""pydantic-ai 运行中控制面：``LiveBackendHandle``（插话 / 追问 / 中止 / 统计）与并发执行位。

- ``steer(message)``：通过自定义 ``AbstractCapability.before_model_request`` 在当前工具
  调用跑完后、下次 LLM 请求前把律师插话实时注入对话（与 ``pi`` 的 ``steer`` 语义严格一致）；
  最后一次模型请求之后的迟到插话转成 follow_up 或返回 ``dropped`` 回执，绝不静默丢；
- ``follow_up(message)``：入队追加轮次，在当前轮收尾后继续沿用结构化历史无缝执行；
  队列按 ``FACHUAN_PYDANTIC_AI_MAX_FOLLOW_UPS``（默认 8）限长，满后返回 ``queue_full``；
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
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

from .base import BackendError, BackendErrorKind, LiveBackendHandle

logger = logging.getLogger(__name__)

MAX_RUNS_ENV = "FACHUAN_PYDANTIC_AI_MAX_RUNS"
DEFAULT_MAX_RUNS = 8
BACKGROUND_MAX_RUNS_ENV = "FACHUAN_PYDANTIC_AI_BACKGROUND_MAX_RUNS"
DEFAULT_BACKGROUND_MAX_RUNS = 2
QUEUE_TIMEOUT_ENV = "FACHUAN_PYDANTIC_AI_QUEUE_TIMEOUT"
DEFAULT_QUEUE_TIMEOUT_SECONDS = 60.0
MAX_FOLLOW_UPS_ENV = "FACHUAN_PYDANTIC_AI_MAX_FOLLOW_UPS"
DEFAULT_MAX_FOLLOW_UPS = 8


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


def background_max_runs() -> int:
    """后台观察者/影子对照的独立并发上限（>=1），绝不挤占前台 ``/bot`` 槽位。"""
    raw = os.environ.get(BACKGROUND_MAX_RUNS_ENV, "").strip()
    if not raw:
        return DEFAULT_BACKGROUND_MAX_RUNS
    try:
        return max(1, int(raw))
    except ValueError:
        logger.warning("%s=%r 无法解析，使用默认 %s", BACKGROUND_MAX_RUNS_ENV, raw, DEFAULT_BACKGROUND_MAX_RUNS)
        return DEFAULT_BACKGROUND_MAX_RUNS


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


def max_follow_ups() -> int:
    """follow_up 队列上限（>=1，默认 8）。

    队列必须有界：一次运行结束才 pop 一条，律师连点「追问」时无上限队列只会
    把内存和下一轮的上下文一起撑大。设 0 或负数没有「不限」语义，统一夹到 1
    （避免配置笔误退化成无上限）。
    """
    raw = os.environ.get(MAX_FOLLOW_UPS_ENV, "").strip()
    if not raw:
        return DEFAULT_MAX_FOLLOW_UPS
    try:
        return max(1, int(raw))
    except ValueError:
        logger.warning("%s=%r 无法解析，使用默认 %s", MAX_FOLLOW_UPS_ENV, raw, DEFAULT_MAX_FOLLOW_UPS)
        return DEFAULT_MAX_FOLLOW_UPS


@dataclass
class _SlotWaiter:
    """单条跨 loop 排队条目（``settled`` 保证取消/超时/唤醒三路幂等，杜绝双释与泄漏）。"""

    loop: asyncio.AbstractEventLoop
    event: asyncio.Event
    settled: bool = False


class RunSlots:
    """进程级跨事件循环并发闸门（线程安全计数 + 跨 loop 公平排队 + 60s 超时 + 零泄漏取消）。"""

    def __init__(self, *, limit_fn: Callable[[], int] = max_runs) -> None:
        self._lock = threading.Lock()
        self._in_flight = 0
        self._waiters: deque[_SlotWaiter] = deque()
        self._limit_fn = limit_fn

    def try_acquire_or_enqueue(self) -> tuple[bool, int, _SlotWaiter | None]:
        """立即抢位，满载时先登记排队并返回位次（便于调用方在阻塞前即刻播报 ``queued`` 帧）。"""
        loop = asyncio.get_running_loop()
        limit = self._limit_fn()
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
        """归还一个执行位并在同一临界区内唤醒下一位活事件循环排队者（杜绝幽灵许可与递归）。"""
        with self._lock:
            while self._waiters:
                candidate = self._waiters.popleft()
                if candidate.loop.is_closed():
                    candidate.settled = True
                    continue
                try:
                    candidate.loop.call_soon_threadsafe(candidate.event.set)
                except RuntimeError:
                    # 目标事件循环在唤醒瞬间刚关闭：仍在锁内标记已结案并顺延下一位
                    candidate.settled = True
                    continue
                return
            self._in_flight = max(0, self._in_flight - 1)


_SLOTS = RunSlots()
_BACKGROUND_SLOTS = RunSlots(limit_fn=background_max_runs)


def get_run_slots() -> RunSlots:
    return _SLOTS


def get_background_run_slots() -> RunSlots:
    """后台低优先级并发池（供常驻观察者与影子对照使用，与前台对话完全隔离）。"""
    return _BACKGROUND_SLOTS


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
    #: steer 队列还有消费者吗：``before_model_request`` 置 True，模型给出无工具
    #: 调用的最终答复后置 False。False 时 ``steer`` 必须转 follow_up 或明确回执
    #: ``dropped``——继续塞进队列就是静默丢失（再也没有 drain 点）。
    steer_window_open: bool = True
    #: 本轮失败/中止收尾时仍留在队列里、再也没机会送达的插话与追问（N-R6-03）。
    #: 只在 :meth:`collect_undelivered` 里追加，供日志与错误帧 ``detail`` 引用。
    undelivered_steers: list[str] = field(default_factory=list)
    undelivered_follow_ups: list[str] = field(default_factory=list)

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

    def collect_undelivered(self, *, reason: str) -> dict[str, list[str]]:
        """轮次失败/中止收尾时把未消费的插话与追问取出并留痕（N-R6-03）。

        此前 ``_drive`` 只在正常收尾才 ``pop_follow_up``；主 run 抛异常（如
        ``ToolRetriesExceeded``）时队列随 ``LiveRunState`` 销毁，用户看到「排队条
        消失但消息既没送达也没落库」。这里一次性 drain 两个队列并写 warning，
        返回 ``{"steer": [...], "follow_up": [...]}``（空列表 = 没有遗留）；
        重复调用不会重复计数。日志只记条数，不把律师原文写进运维日志。
        """
        steers = self.drain_steers()
        follow_ups = self.drain_follow_ups()
        if steers or follow_ups:
            self.undelivered_steers.extend(steers)
            self.undelivered_follow_ups.extend(follow_ups)
            logger.warning(
                "本轮结束（%s）时仍有 %d 条已排队消息未送达：steer=%d follow_up=%d run=%s",
                reason,
                len(steers) + len(follow_ups),
                len(steers),
                len(follow_ups),
                self.run_id,
            )
        return {"steer": steers, "follow_up": follow_ups}


def _try_enqueue_follow_up(state: LiveRunState, text: str, *, source: str) -> bool:
    """有界入队；满则落 warning 并返回 ``False``（绝不阻塞等下一轮消化）。"""
    limit = max_follow_ups()
    queued = state.follow_up_queue.qsize()
    if queued >= limit:
        logger.warning("%s 被拒：follow_up 队列已满（%s/%s）run=%s", source, queued, limit, state.run_id)
        return False
    state.follow_up_queue.put_nowait(text)
    return True


def _promote_unconsumed_steers(state: LiveRunState) -> None:
    """把最终模型请求期间进入 steer 队列、再也不会被 drain 的消息转成 follow_up。

    ``before_model_request`` 一次只 drain 一次；如果律师在最后一次模型请求**正在
    生成**时插话，消息会落在队列里，而本轮结束后已无下一个 hook 消费它。
    ``after_model_request`` 一旦看到无工具调用的最终答复就调用这里；``_drive``
    接下来一定会 ``pop_follow_up``，所以转过去的消息有确定消费者。
    """
    steers = state.drain_steers()
    if not steers:
        return
    if state.aborted:
        # 已中止的轮次不会再 pop follow_up；如实留一条 warning，不假装已交付。
        logger.warning("本轮已中止，未消费 steer %s 条随中止丢弃 run=%s", len(steers), state.run_id)
        return
    # 与 before_model_request 的注入形状一致：多条插话合并成一条消息，
    # 只占一个 follow_up 名额（队列上限是产品约束，不能因回收而突破）。
    if _try_enqueue_follow_up(state, "\n\n".join(steers), source="steer 转 follow_up"):
        logger.info(
            "最后一次模型请求后回收未消费 steer %s 条，合并转为 1 条 follow_up run=%s", len(steers), state.run_id
        )
    else:
        logger.warning("最后一次模型请求后回收 steer 失败：%s 条未能转入 follow_up run=%s", len(steers), state.run_id)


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
        if self._state.aborted:
            logger.warning("steer 丢弃：本轮已中止 run=%s", self.run_id)
            return "dropped"
        if self._state.steer_window_open:
            await self._state.steer_queue.put(text)
            return "queued"
        return await self._late_steer(text)

    async def _late_steer(self, text: str) -> str:
        """最后一次 ``before_model_request`` 之后的 steer：转 follow_up 或明确丢弃。

        ``before_model_request`` 只在模型请求前 drain 一次；模型给出最终答复后本
        轮不会再有下一次请求，继续入 steer 队列就是静默丢失。此时若后台
        ``run_task`` 仍在跑（最后一段正文还在流出），``_drive`` 结束时会
        ``pop_follow_up`` 开下一轮，因此转 follow_up 一定能被消费；任务已结束
        则没有任何消费者，返回 ``dropped`` 并留 warning（不能假装成功）。
        """
        task = self._state.run_task
        if task is not None and not task.done():
            disposition = self._enqueue_follow_up(text)
            logger.info(
                "steer 迟到（本轮已过最后一次模型请求），转 follow_up run=%s disposition=%s",
                self.run_id,
                disposition,
            )
            return "follow_up" if disposition == "queued" else disposition
        logger.warning("steer 丢弃：run 已收尾且没有 follow_up 消费者 run=%s", self.run_id)
        return "dropped"

    async def follow_up(self, message: str) -> str:
        text = (message or "").strip()
        if not text:
            return "ignored"
        if self._state.aborted:
            logger.warning("follow_up 丢弃：本轮已中止 run=%s", self.run_id)
            return "dropped"
        return self._enqueue_follow_up(text)

    def _enqueue_follow_up(self, text: str) -> str:
        """有界入队：满则 ``queue_full``，绝不阻塞 HTTP 请求等下一轮消化。"""
        return "queued" if _try_enqueue_follow_up(self._state, text, source="follow_up") else "queue_full"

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
    from pydantic_ai.messages import BaseToolCallPart, ModelRequest, UserPromptPart

    class _SteerCapability(AbstractCapability[Any]):
        async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
            # 每次模型请求开始都重新打开 steer 窗口：follow_up 续跑会开新一轮，
            # 上一轮「最终答复后关闭」的标记不能带进来。
            state.steer_window_open = True
            steers = state.drain_steers()
            if not steers:
                return request_context
            joined = "\n\n".join(steers)
            injected = ModelRequest(parts=[UserPromptPart(content=f"[律师运行中插话补充指令]\n{joined}")])
            return replace(request_context, messages=[*request_context.messages, injected])

        async def after_model_request(self, ctx: Any, *, request_context: Any, response: Any) -> Any:
            # 无工具调用的响应 = 本轮最后一次模型请求；此后 before_model_request
            # 不会再被调用，steer 队列也就不会再有消费者。
            del ctx, request_context
            # 用 BaseToolCallPart 而不是 ToolCallPart：原生工具调用（provider built-in）
            # 不是 ToolCallPart 的子类，漏判会把「还要继续跑」的响应当成最终答复。
            state.steer_window_open = any(isinstance(part, BaseToolCallPart) for part in getattr(response, "parts", ()))
            if not state.steer_window_open:
                _promote_unconsumed_steers(state)
            return response

    return _SteerCapability()
