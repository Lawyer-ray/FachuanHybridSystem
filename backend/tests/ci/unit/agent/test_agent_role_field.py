"""圆桌 P1-A：每栏角色 role 字段（后端最小闭环）。

只验三件事，不调真模型：

1. ``normalize_agents`` 三种输入形态都保留 role；空串/空白归一成 ``None``；
2. ``stream_multi`` 逐栏把 ``spec.role`` 传成 ``stream_chat(role_prompt=...)``
   （单栏与多栏两条路径都要）；
3. pi / claude-agent 把 ``ctx.role_prompt`` 拼进本轮系统提示；无 role 时与
   改动前逐字一致。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from typing import Any

import pytest

from apps.agent.backends import BackendCapabilities, RunContext, register
from apps.agent.backends import registry as registry_module
from apps.agent.models import AgentSession
from apps.agent.schemas import MessageIn
from apps.agent.services.chat import budget, multi
from apps.agent.services.chat import stream as stream_module

PRIMARY = "role-primary"
SECONDARY = "role-secondary"

_CAPS = BackendCapabilities(
    streaming=True,
    tool_calls=False,
    approval=False,
    compaction=False,
    steer=False,
)


class _RecordingBackend:
    def __init__(self, kind: str, text: str = "答") -> None:
        self.kind = kind
        self.capabilities = _CAPS
        self.contexts: list[RunContext] = []
        self._text = text

    def stream(self, ctx: RunContext) -> AsyncGenerator[dict[str, Any] | None, None]:
        return self._stream(ctx)

    async def _stream(self, ctx: RunContext) -> AsyncGenerator[dict[str, Any] | None, None]:
        self.contexts.append(ctx)
        await asyncio.sleep(0)
        yield {"type": "delta", "content": self._text}


@pytest.fixture(autouse=True)
def _isolated_registry(monkeypatch: pytest.MonkeyPatch) -> Any:
    registry_module.clear()
    budget._budget.reset()
    monkeypatch.setattr(stream_module, "ensure_registered", lambda: None)
    monkeypatch.setattr(multi, "ensure_registered", lambda: None)
    monkeypatch.delenv("FACHUAN_AGENT_AUX_SLOTS", raising=False)
    monkeypatch.delenv("FACHUAN_AGENT_AUX_RATIO", raising=False)
    yield
    registry_module.clear()
    budget._budget.reset()


# ── 1. 归一化 ────────────────────────────────────────────────


class TestNormalizeRole:
    def test_dicts_carry_role_per_column(self) -> None:
        specs = multi.normalize_agents([{"kind": "pi", "role": "你是对方律师"}, {"kind": "dsh"}])
        assert [s.role for s in specs] == ["你是对方律师", None]

    def test_schema_instances_carry_role(self) -> None:
        payload = MessageIn.model_validate(
            {"message": "q", "agents": [{"kind": "pi", "role": "你是法官"}, {"kind": "dsh", "role": "   "}]}
        )
        assert multi.normalize_agents(payload.agents) == [
            multi.AgentSpec(kind="pi", role="你是法官"),
            multi.AgentSpec(kind="dsh", role=None),
        ]

    def test_agent_spec_instance_preserves_role(self) -> None:
        given = [multi.AgentSpec(kind="pi", role="你是仲裁员")]
        assert multi.normalize_agents(given) == given

    def test_blank_role_normalized_to_none(self) -> None:
        specs = multi.normalize_agents([{"kind": "pi", "role": ""}, {"kind": "dsh", "role": "  "}])
        assert [s.role for s in specs] == [None, None]

    def test_absent_role_is_none(self) -> None:
        specs = multi.normalize_agents(["pi"])
        assert specs == [multi.AgentSpec(kind="pi")]
        assert specs[0].role is None


# ── 2. stream_chat / stream_multi 贯通到 RunContext ──────────


async def _make_session(agent_kind: str = PRIMARY) -> AgentSession:
    return await AgentSession.objects.acreate(title="角色字段", agent_kind=agent_kind)


async def _drain(events: Any) -> list[dict[str, Any]]:
    return [e async for e in events]


class TestRoleReachesRunContext:
    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_stream_chat_role_prompt_reaches_context(self) -> None:
        backend = _RecordingBackend(PRIMARY)
        register(backend)
        session = await _make_session()

        async for _ in stream_module.stream_chat(
            session=session, user_message="q", user_id=None, agent_kind=PRIMARY, role_prompt="你是对方律师"
        ):
            pass

        assert [ctx.role_prompt for ctx in backend.contexts] == ["你是对方律师"]

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_stream_chat_without_role_is_empty_string(self) -> None:
        backend = _RecordingBackend(PRIMARY)
        register(backend)
        session = await _make_session()

        async for _ in stream_module.stream_chat(session=session, user_message="q", user_id=None, agent_kind=PRIMARY):
            pass

        assert [ctx.role_prompt for ctx in backend.contexts] == [""]

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_stream_multi_each_column_gets_its_role(self) -> None:
        primary, secondary = _RecordingBackend(PRIMARY), _RecordingBackend(SECONDARY)
        register(primary)
        register(secondary)
        session = await _make_session()

        await _drain(
            multi.stream_multi(
                session=session,
                user_message="q",
                user_id=None,
                specs=[
                    multi.AgentSpec(PRIMARY, role="你是对方律师"),
                    multi.AgentSpec(SECONDARY, role="你是法官"),
                ],
            )
        )

        assert [ctx.role_prompt for ctx in primary.contexts] == ["你是对方律师"]
        assert [ctx.role_prompt for ctx in secondary.contexts] == ["你是法官"]

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_stream_multi_single_column_keeps_its_role(self) -> None:
        backend = _RecordingBackend(PRIMARY)
        register(backend)
        session = await _make_session()

        await _drain(
            multi.stream_multi(
                session=session,
                user_message="q",
                user_id=None,
                specs=[multi.AgentSpec(PRIMARY, role="你是仲裁员")],
            )
        )

        assert [ctx.role_prompt for ctx in backend.contexts] == ["你是仲裁员"]


# ── 3. 后端把 role 拼进系统提示 ──────────────────────────────


class _StubPiSession:
    turns_started = 0

    async def prompt(self, message: str) -> None:
        return None

    async def get_session_stats(self) -> dict[str, Any]:
        return {}

    async def abort(self) -> bool:
        return True


class _RecordingPool:
    waiting = 0
    saturated = False

    def __init__(self) -> None:
        self.kwargs: dict[str, Any] = {}

    def acquire(self, **kwargs: Any) -> Any:
        self.kwargs.clear()
        self.kwargs.update(kwargs)
        session = _StubPiSession()

        class _Acquire:
            async def __aenter__(self) -> _StubPiSession:
                return session

            async def __aexit__(self, *exc: object) -> bool:
                return False

        return _Acquire()


class _FakeLiveRegistry:
    async def register(self, session_id: str, session: Any) -> None:
        return None

    async def unregister(self, session_id: str, session: Any) -> None:
        return None


class _Session:
    session_id = "sess-role"


def _ctx(**overrides: Any) -> RunContext:
    fields: dict[str, Any] = {
        "run_id": "sess-role:pi:1",
        "session": _Session(),
        "user_id": None,
        "prompt": "你好",
        "user_token": "tok",
        "model": "kimi-2.6",
        "tool_selection": None,
    }
    fields.update(overrides)
    return RunContext(**fields)


@pytest.fixture()
def pi_acquire_kwargs(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    pool = _RecordingPool()

    async def fake_get_pool() -> Any:
        return pool

    async def fake_model() -> str | None:
        return "kimi-2.6"

    async def fake_stream(pi_session: Any, *, agent: str = "pi") -> Any:
        yield {"type": "delta", "content": "答"}
        yield {"type": "done"}

    monkeypatch.setattr("apps.agent.backends.pi_backend.chat_pool.get_pool", fake_get_pool)
    monkeypatch.setattr("apps.agent.backends.pi_backend.chat_pool._resolve_model", fake_model)
    monkeypatch.setattr("apps.agent.backends.pi_backend.stream_events", fake_stream)
    monkeypatch.setattr("apps.agent.backends.pi_backend.get_live_registry", _FakeLiveRegistry)
    monkeypatch.setattr("apps.agent.backends.pi_backend.register_live_route", lambda *a, **k: None)
    monkeypatch.setattr("apps.agent.backends.pi_backend.unregister_live_route", lambda *a, **k: None)
    return pool.kwargs


def _drain_pi(ctx: RunContext) -> None:
    from apps.agent.backends.pi_backend import PiBackend

    async def run() -> None:
        async for _event in PiBackend().stream(ctx):
            pass

    asyncio.run(run())


class TestPiAppendSystemPromptWithRole:
    def test_role_alone_is_appended(self, pi_acquire_kwargs: dict[str, Any]) -> None:
        _drain_pi(_ctx(role_prompt="你是对方律师"))
        assert pi_acquire_kwargs["append_system_prompt"] == "你是对方律师"

    def test_role_and_skill_block_joined(self, pi_acquire_kwargs: dict[str, Any]) -> None:
        _drain_pi(_ctx(role_prompt="你是对方律师", skill_block="技能索引块"))
        assert pi_acquire_kwargs["append_system_prompt"] == "你是对方律师\n\n技能索引块"

    def test_no_role_keeps_old_behavior(self, pi_acquire_kwargs: dict[str, Any]) -> None:
        _drain_pi(_ctx(skill_block="技能索引块"))
        assert pi_acquire_kwargs["append_system_prompt"] == "技能索引块"
        _drain_pi(_ctx())
        assert pi_acquire_kwargs["append_system_prompt"] is None


class TestClaudeInstructionsWithRole:
    def test_role_between_base_and_skill_block(self) -> None:
        from apps.agent.backends import claude_agent_backend

        ctx = _ctx(role_prompt="你是对方律师", skill_block="技能索引块")
        text = claude_agent_backend._instructions(ctx)
        assert text == (f"{claude_agent_backend.DEFAULT_INSTRUCTIONS}\n\n你是对方律师\n\n技能索引块")

    def test_no_role_is_byte_identical(self) -> None:
        from apps.agent.backends import claude_agent_backend

        ctx = _ctx(skill_block="技能索引块")
        assert claude_agent_backend._instructions(ctx) == (f"{claude_agent_backend.DEFAULT_INSTRUCTIONS}\n\n技能索引块")
        assert claude_agent_backend._instructions(_ctx()) == claude_agent_backend.DEFAULT_INSTRUCTIONS
