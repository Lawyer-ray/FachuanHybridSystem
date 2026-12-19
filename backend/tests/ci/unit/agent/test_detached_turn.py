"""断线续跑（``services/chat/detached.py``）：断开不 abort，后台跑完并落库。

六条被测行为（对应 ``acp-contract.md`` C5）：

1. 正常跑完**不**触发 detach（行为与引入本能力前逐字一致）；
2. 中途 ``aclose()`` 外层生成器（= 客户端断开）→ 后台任务把后端消费到自然结束 →
   助手正文完整落库 + ``AgentRun`` ``ok`` + metadata ``detached: true``；
3. 续跑期间后端抛错：只留日志，不污染已关闭的 SSE 生成器（不刷
   "Task exception was never retrieved"），半截正文照样落库；
4. 超时（``DETACHED_TIMEOUT_S`` monkeypatch 到 0.1s）→ 消费被取消、流被关掉、
   半截正文照样落库但 ``status=error``；
5. 后台任务被**外部取消**（进程优雅退出 / worker 回收）：半截正文必须记成
   截断 + 非 ok——不能用 ``follow_ok`` 的初值把它伪装成「跑完了」；
6. ``detachable=False`` 的栏断连时**不**交接（见 ``test_multi_interleave`` 的多栏用例）。

全部离线：注册表注入假后端，不调模型、不起子进程。
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import AsyncGenerator
from contextvars import ContextVar
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from asgiref.sync import ThreadSensitiveContext, sync_to_async
from django.db import connections

from apps.agent.backends import BackendCapabilities, RunContext, register
from apps.agent.backends import registry as registry_module
from apps.agent.models import AgentMessage, AgentRun, AgentSession
from apps.agent.services import running_registry
from apps.agent.services.chat import budget, detached, multi, persist
from apps.agent.services.chat import stream as stream_module

#: 非真实 kind：真后端注册回注册表后 ``get_backend`` 会挑到它们并真的去连网关。
FAKE_KIND = "fake-detached"

_CAPS = BackendCapabilities(
    streaming=True,
    tool_calls=True,
    approval=False,
    compaction=False,
    steer=False,
)


class _ScriptedBackend:
    """按脚本吐事件的假后端；脚本里可以夹异常，也可以停在 ``BLOCK`` 上等人放行。

    帧形状与真实后端同形（补 ``agent`` / ``run_id``）：少了它，帧就没法按栏归集。
    """

    capabilities = _CAPS

    def __init__(self, kind: str, script: list[Any]) -> None:
        self.kind = kind
        self.script = script
        #: 测试放行 ``BLOCK`` 的闸（模拟「后端还在跑」）。
        self.release = asyncio.Event()
        #: 后端生成器是否已被关掉（超时/断连路径的泄漏断言）。
        self.closed = asyncio.Event()

    def stream(self, ctx: RunContext) -> AsyncGenerator[dict[str, Any] | None, None]:
        return self._stream(ctx)

    async def _stream(self, ctx: RunContext) -> AsyncGenerator[dict[str, Any] | None, None]:
        try:
            for item in self.script:
                # 每个事件之间让出一次控制权：否则后台任务一口气跑完，
                # 「断开时还没跑完」这个前提根本没成立。
                await asyncio.sleep(0)
                if isinstance(item, BaseException):
                    raise item
                if item is BLOCK:
                    await self.release.wait()
                    continue
                yield {**item, "agent": self.kind, "run_id": ctx.run_id}
            yield {"type": "done", "agent": self.kind, "run_id": ctx.run_id, "session_id": str(ctx.session.session_id)}
        finally:
            self.closed.set()


#: 脚本里的占位符：这里停下来等测试放行（模拟「后端还在跑」）。
BLOCK = object()


@pytest.fixture(autouse=True)
def _isolated_registry(monkeypatch: pytest.MonkeyPatch) -> Any:
    """注册表与 aux 计数是进程内全局状态：每条用例前后清空（同 ``test_agent_turn_finish_reason``）。"""
    registry_module.clear()
    budget._budget.reset()
    monkeypatch.setattr(stream_module, "ensure_registered", lambda: None)
    monkeypatch.setattr(multi, "ensure_registered", lambda: None)
    monkeypatch.delenv("FACHUAN_AGENT_AUX_SLOTS", raising=False)
    monkeypatch.delenv("FACHUAN_AGENT_AUX_RATIO", raising=False)
    yield
    registry_module.clear()
    budget._budget.reset()


async def _make_session() -> AgentSession:
    return await AgentSession.objects.acreate(title="断线续跑", agent_kind=FAKE_KIND)


def _open_stream(session: AgentSession) -> AsyncGenerator[dict[str, Any], None]:
    """打开一轮 SSE 生成器（调用方负责 ``aclose()`` / 抽干）。"""
    return stream_module.stream_chat(session=session, user_message="问题")


async def _drain_until_delta(agen: AsyncGenerator[dict[str, Any], None]) -> dict[str, Any]:
    """推进到第一段正文（meta / activity 之后），模拟「用户已经看到半段」。"""
    async for event in agen:
        if event.get("type") == "delta":
            return event
    raise AssertionError("流里没有 delta")


async def _wait_detached_idle(timeout: float = 5.0) -> None:
    """等所有 detached 任务结束（它们由 ``create_task`` 派发，不保证立刻完成）。"""
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if not detached.running_tasks():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("detached 任务没有在超时内结束")


async def _assistant_rows(session: AgentSession) -> list[AgentMessage]:
    return [
        row
        async for row in AgentMessage.objects.filter(session=session, role=AgentMessage.Role.ASSISTANT).order_by("id")
    ]


async def _runs(session: AgentSession) -> list[AgentRun]:
    return [run async for run in AgentRun.objects.filter(session=session).order_by("id")]


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_at", ["never", "drain", "save"])
async def test_hand_off_owns_db_thread_until_saved(monkeypatch: pytest.MonkeyPatch, cancel_at: str) -> None:
    """不连库：用真实 asgiref 线程代替 ORM，模拟先结束请求，再续跑/取消。"""
    turn = detached.DetachedTurn(
        session=AgentSession(pk=1, user_id=None), backend=None, run_id="test", turn_no=1, started=time.monotonic()
    )
    turn.parts.append("前")
    started, resume, saving, commit = (asyncio.Event() for _ in range(4))
    calls: list[tuple[str, threading.Thread]] = []
    marker = ContextVar[str]("marker")
    marker.set("turn")

    def record(step: str) -> None:
        calls.append((step, threading.current_thread()))

    async def events() -> AsyncGenerator[dict[str, Any] | None, None]:
        assert marker.get() == "turn"
        await sync_to_async(record)("drain")
        started.set()
        await resume.wait()
        yield {"type": "delta", "content": "后"}

    async def record_run(**kwargs: Any) -> None:
        await sync_to_async(record)("run")
        saving.set()
        await commit.wait()

    async def save(**kwargs: Any) -> Any:
        await sync_to_async(record)("save")
        return SimpleNamespace(pk=42)

    create = AsyncMock(side_effect=save)
    enqueue = AsyncMock()
    monkeypatch.setattr(running_registry, "_client", lambda: None)
    monkeypatch.setattr(connections, "close_all", lambda: record("close"))
    monkeypatch.setattr(persist, "_record_run", record_run)
    monkeypatch.setattr(AgentMessage.objects, "acreate", create)
    monkeypatch.setattr(detached, "parallel_db", lambda fn: enqueue)

    async with ThreadSensitiveContext():
        parent = await sync_to_async(threading.current_thread)()
        turn.hand_off(turn.watch(events()))
        await asyncio.wait_for(started.wait(), timeout=2)
    assert turn.task is not None
    if cancel_at == "drain":
        turn.task.cancel()
    else:
        resume.set()
    await asyncio.wait_for(saving.wait(), timeout=2)
    if cancel_at == "save":
        turn.task.cancel()
        await asyncio.sleep(0)
    commit.set()
    if cancel_at == "never":
        await turn.task
    else:
        with pytest.raises(asyncio.CancelledError):
            await turn.task

    assert [step for step, _ in calls] == ["drain", "run", "save", "close"]
    assert parent is not calls[0][1]
    assert len({thread for _, thread in calls}) == 1
    create.assert_awaited_once()
    assert create.await_args.kwargs["content"] == ("前" if cancel_at == "drain" else "前后")
    assert bool(create.await_args.kwargs["metadata"].get("truncated")) == (cancel_at == "drain")
    assert turn.assistant_message_id == 42
    enqueue.assert_awaited_once_with(turn.session_id)


@pytest.mark.asyncio
async def test_background_db_cancel_queues_close_behind_inflight_sql(monkeypatch: pytest.MonkeyPatch) -> None:
    """取消后线程里的同步操作仍在执行；另一个任务不应等它，也不应替它关连接。"""
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    release = threading.Event()
    order: list[str] = []
    closed: list[threading.Thread] = []

    def slow() -> None:
        loop.call_soon_threadsafe(started.set)
        release.wait(timeout=5)
        order.append("slow")

    def fail() -> None:
        order.append("fail")
        raise ValueError("offline")

    def close() -> None:
        order.append("close")
        closed.append(threading.current_thread())

    monkeypatch.setattr(connections, "close_all", close)
    pending = asyncio.create_task(persist.run_background_db(sync_to_async(slow)))
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        pending.cancel()
        with pytest.raises(ValueError, match="offline"):
            await asyncio.wait_for(persist.run_background_db(sync_to_async(fail)), timeout=2)
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await pending
    assert order == ["fail", "close", "slow", "close"]
    assert closed[0] is not closed[1]


class TestDetachedTurn:
    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_normal_run_never_detaches(self) -> None:
        """正常跑完：一次都不派后台任务，metadata 里也没有 ``detached``。"""
        register(_ScriptedBackend(FAKE_KIND, [{"type": "delta", "content": "完整回答"}]))
        session = await _make_session()

        events = [event async for event in _open_stream(session)]

        assert [e for e in events if e.get("type") == "done"], "正常路径必须收尾"
        assert detached.running_tasks() == frozenset()
        rows = await _assistant_rows(session)
        assert [row.content for row in rows] == ["完整回答"]
        assert "detached" not in rows[0].metadata
        assert rows[0].metadata["finish_reason"] == "ok"
        assert [run.status for run in await _runs(session)] == [AgentRun.Status.OK]

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_disconnect_keeps_running_and_persists_full_answer(self) -> None:
        """断开后后台跑完：助手正文完整、``AgentRun`` ok、metadata ``detached: true``。"""
        backend = _ScriptedBackend(
            FAKE_KIND,
            [
                {"type": "delta", "content": "第一段"},
                {"type": "usage", "input_tokens": 7, "output_tokens": 11},
                BLOCK,
                {"type": "delta", "content": "第二段"},
            ],
        )
        register(backend)
        session = await _make_session()
        agen = _open_stream(session)
        await _drain_until_delta(agen)

        await agen.aclose()  # 客户端断开：生成器收到 GeneratorExit
        assert len(detached.running_tasks()) == 1, "断开必须交接给后台任务，而不是 abort 后端"
        backend.release.set()  # 后端继续跑完
        await _wait_detached_idle()

        rows = await _assistant_rows(session)
        assert [row.content for row in rows] == ["第一段第二段"], "后台跑完的正文必须完整落库"
        assert rows[0].metadata["detached"] is True
        assert rows[0].metadata["finish_reason"] == "ok"
        assert "truncated" not in rows[0].metadata
        assert rows[0].metadata["output_tokens"] == 11
        assert [run.status for run in await _runs(session)] == [AgentRun.Status.OK]
        assert (await _runs(session))[0].output_tokens == 11

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_backend_error_during_detach_only_logs(self) -> None:
        """续跑期间后端抛错：只留日志；已关闭的 SSE 生成器不受影响，半截正文保住。"""
        backend = _ScriptedBackend(
            FAKE_KIND,
            [{"type": "delta", "content": "半段"}, BLOCK, RuntimeError("上游炸了")],
        )
        register(backend)
        session = await _make_session()
        agen = _open_stream(session)
        await _drain_until_delta(agen)

        await agen.aclose()
        assert detached.running_tasks(), "断开必须交接给后台任务"
        backend.release.set()  # 放行到那一步异常
        await _wait_detached_idle()

        rows = await _assistant_rows(session)
        assert [row.content for row in rows] == ["半段"]
        assert rows[0].metadata["detached"] is True
        assert rows[0].metadata["truncated"] is True
        assert rows[0].metadata["finish_reason"] == "error"
        assert [run.status for run in await _runs(session)] == [AgentRun.Status.ERROR]
        assert (await _runs(session))[0].error_kind == detached.DETACHED_ERROR_KIND

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_external_cancel_is_not_recorded_as_ok(self) -> None:
        """外部取消（部署时每次优雅退出都会发生）：半截回答不能记成 ``ok``。

        直接 ``task.cancel()`` 那个后台任务，模拟 uvicorn 优雅退出 / worker 回收 /
        ``asyncio.run`` 收尾。旧实现只 ``raise``，``follow_ok`` 还是初值 ``True``，
        于是收尾把半截回答写成 ``finish_reason=ok`` / ``status=OK`` / 无 ``truncated``
        ——从库里完全看不出这一轮被腰斩。
        """
        # 不放行 ``BLOCK``：取消必须落在「后台还在跑」的那一刻
        backend = _ScriptedBackend(FAKE_KIND, [{"type": "delta", "content": "半段"}, BLOCK])
        register(backend)
        session = await _make_session()
        agen = _open_stream(session)
        await _drain_until_delta(agen)

        await agen.aclose()
        running = detached.running_tasks()
        assert len(running) == 1, "断开必须交接给后台任务"
        # 先让后台任务真的跑起来（它被取消时已经停在 BLOCK 上）：进程退出取消的
        # 是一个**在跑**的任务，而不是还没被调度到的空壳（那种情况下协程体一行
        # 都跑不到，连 finally 都不会进）。
        await asyncio.sleep(0.05)
        next(iter(running)).cancel()  # 外部取消：进程要走人了
        await _wait_detached_idle()

        rows = await _assistant_rows(session)
        assert [row.content for row in rows] == ["半段"]
        assert rows[0].metadata["truncated"] is True, "被腰斩的半截正文必须标截断"
        assert rows[0].metadata["finish_reason"] != "ok", "取消的轮次不能记成正常跑完"
        runs = await _runs(session)
        assert [run.status for run in runs] == [AgentRun.Status.ERROR]
        assert runs[0].status != AgentRun.Status.OK
        assert runs[0].error_kind == detached.DETACHED_CANCELLED_KIND

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_timeout_cancels_the_detached_task(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """超时：消费被取消、后端流被关掉，半截正文仍落库但 ``status=error``。"""
        monkeypatch.setattr(detached, "DETACHED_TIMEOUT_S", 0.1)
        # 不放行 ``BLOCK``：后台任务永远等不到下一帧，只能被超时取消
        backend = _ScriptedBackend(FAKE_KIND, [{"type": "delta", "content": "半段"}, BLOCK])
        register(backend)
        session = await _make_session()
        agen = _open_stream(session)
        await _drain_until_delta(agen)

        await agen.aclose()
        assert detached.running_tasks(), "断开必须交接给后台任务"
        await _wait_detached_idle()

        assert backend.closed.is_set(), "超时必须把后端流关掉（否则进程/池槽泄漏）"
        rows = await _assistant_rows(session)
        assert [row.content for row in rows] == ["半段"]
        assert rows[0].metadata["truncated"] is True
        runs = await _runs(session)
        assert [run.status for run in runs] == [AgentRun.Status.ERROR]
        assert runs[0].error_kind == detached.DETACHED_TIMEOUT_KIND


class TestDeadStreamIsNeverRecordedAsOk:
    """6b：取消落进转发流内部（多栏断连的真实路径）时，交接必须被护栏挡下。

    缺陷现场（2026-12）：``multi._close_round`` 取消每一栏的 task，取消落在栏 task
    的 ``agen.__anext__()`` 里 → ``CancelledError`` 顺着 ``DetachedTurn._watched``
    把包装流和后端流一起打死 → ``hand_off`` 把一条**已关闭**的生成器交给后台任务
    → ``_drain`` 0 帧秒退 → 收尾按 ``follow_ok`` 初值把半截正文写成
    ``finish_reason=ok`` / ``status=OK`` 且无 ``truncated``。
    """

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_cancel_inside_watched_refuses_hand_off_and_records_cancelled(self) -> None:
        """直接构造「交接那一刻转发流已死」：取消落在 ``watched.__anext__()`` 里。"""
        # 不放行 ``BLOCK``：取消必须落在「还在等后端下一帧」的那一刻
        backend = _ScriptedBackend(FAKE_KIND, [{"type": "delta", "content": "半截"}, BLOCK])
        register(backend)
        session = await _make_session()
        before = detached.running_tasks()
        agen = _open_stream(session)
        await _drain_until_delta(agen)  # 此刻停在 ``stream_chat`` 的 yield 点

        # 再推一步：``stream_chat`` 会沉进 ``watched.__anext__()`` 并停在后端的
        # ``BLOCK`` 上。此时取消，CancelledError 打穿包装流——与多栏断连逐字同路。
        pending = asyncio.ensure_future(agen.__anext__())
        await asyncio.sleep(0.05)
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        await _wait_detached_idle()

        assert detached.running_tasks() == before, "流已死，交接出去的后台任务只会 0 帧秒退"
        rows = await _assistant_rows(session)
        assert [row.content for row in rows] == ["半截"], "半截正文照样落库"
        assert rows[0].metadata["truncated"] is True, "被腰斩的正文必须标截断"
        assert rows[0].metadata["finish_reason"] != "ok", "死流绝不能被记成正常跑完"
        runs = await _runs(session)
        assert [run.status for run in runs] == [AgentRun.Status.CANCELLED]
        assert runs[0].error_kind == detached.DETACHED_CANCELLED_KIND
