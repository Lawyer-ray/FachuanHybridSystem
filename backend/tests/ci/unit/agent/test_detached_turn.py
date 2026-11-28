"""断线续跑（``services/chat/detached.py``）：断开不 abort，后台跑完并落库。

四条被测行为（对应 ``acp-contract.md`` C5）：

1. 正常跑完**不**触发 detach（行为与引入本能力前逐字一致）；
2. 中途 ``aclose()`` 外层生成器（= 客户端断开）→ 后台任务把后端消费到自然结束 →
   助手正文完整落库 + ``AgentRun`` ``ok`` + metadata ``detached: true``；
3. 续跑期间后端抛错：只留日志，不污染已关闭的 SSE 生成器（不刷
   "Task exception was never retrieved"），半截正文照样落库；
4. 超时（``DETACHED_TIMEOUT_S`` monkeypatch 到 0.1s）→ 消费被取消、流被关掉、
   半截正文照样落库但 ``status=error``。

全部离线：注册表注入假后端，不调模型、不起子进程。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from typing import Any

import pytest

from apps.agent.backends import BackendCapabilities, RunContext, register
from apps.agent.backends import registry as registry_module
from apps.agent.models import AgentMessage, AgentRun, AgentSession
from apps.agent.services.chat import budget, detached, multi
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
