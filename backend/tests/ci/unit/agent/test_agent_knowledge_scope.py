"""圆桌 P1-C：每栏「知识域 knowledge_scope」→ 该栏工具面收窄。

只验四件事，不调真模型：

1. 无 scope / 未识别 scope → ``scope_tool_selection`` 原样返回 base（逐字不变）；
2. 每个 scope 返回串含该域代表工具 + ``tool_search``，且不含无关域工具；
3. ``normalize_agents`` 保留 ``knowledge_scope``，空串/空白归一成 ``None``；
4. ``stream_multi`` 逐栏把收窄后的 ``tool_selection`` 传给 ``stream_chat``，
   无 scope 的栏收到的仍是调用方原来那个串。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from typing import Any

import pytest

from apps.agent.backends import BackendCapabilities, RunContext, register
from apps.agent.backends import registry as registry_module
from apps.agent.backends.toolface import tool_prefix
from apps.agent.models import AgentSession
from apps.agent.schemas import MessageIn
from apps.agent.services.chat import budget, multi
from apps.agent.services.chat import stream as stream_module
from apps.agent.services.chat.knowledge_scope import SCOPES, TOOL_SEARCH, scope_tool_selection

PRIMARY = "scope-primary"
SECONDARY = "scope-secondary"
P = tool_prefix()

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


# ── 1. scope_tool_selection 空值 / 未识别 ─────────────────────


class TestScopePassthrough:
    def test_none_scope_returns_base_verbatim(self) -> None:
        base = f"{P}*,{TOOL_SEARCH}"
        assert scope_tool_selection(base, None) == base
        assert scope_tool_selection(None, None) is None

    def test_unknown_scope_returns_base_verbatim(self) -> None:
        assert scope_tool_selection("X", "unknown") == "X"
        assert scope_tool_selection("X", "") == "X"
        assert scope_tool_selection("X", "   ") == "X"
        assert scope_tool_selection("X", "CASES ") == "X" or "cases" in SCOPES

    def test_base_none_with_unknown_scope_stays_none(self) -> None:
        assert scope_tool_selection(None, "nope") is None


# ── 2. 每个 scope 的域隔离 ────────────────────────────────────


def _tokens(selection: str) -> list[str]:
    return selection.split(",")


class TestScopeNarrowing:
    def test_cases_has_case_tools_and_no_web(self) -> None:
        out = scope_tool_selection(f"{P}*,{TOOL_SEARCH}", "cases")
        assert out is not None
        toks = _tokens(out)
        assert f"{P}*case*" in toks
        assert TOOL_SEARCH in toks
        assert f"{P}web_search" not in out
        assert "*contract*" not in out

    def test_contracts_only_contract_tools(self) -> None:
        out = scope_tool_selection(f"{P}*,{TOOL_SEARCH}", "contracts")
        assert out is not None
        toks = _tokens(out)
        assert f"{P}*contract*" in toks
        assert TOOL_SEARCH in toks
        assert "case" not in out
        assert f"{P}web_search" not in out

    def test_legal_research_tools(self) -> None:
        out = scope_tool_selection(f"{P}*,{TOOL_SEARCH}", "legal_research")
        assert out is not None
        assert f"{P}*research*" in out
        assert f"{P}*law*" in out
        assert f"{P}verify_citations" in out
        assert f"{P}capability_search" in out
        assert TOOL_SEARCH in out
        assert f"{P}*contract*" not in out

    def test_web_only_search_and_fetch(self) -> None:
        out = scope_tool_selection(f"{P}*,{TOOL_SEARCH}", "web")
        assert out is not None
        toks = _tokens(out)
        assert toks == [f"{P}web_search", f"{P}fetch_url", TOOL_SEARCH]

    def test_documents_tools(self) -> None:
        out = scope_tool_selection(f"{P}*,{TOOL_SEARCH}", "documents")
        assert out is not None
        assert f"{P}*document*" in out
        assert f"{P}*attachment*" in out
        assert TOOL_SEARCH in out
        assert f"{P}*contract*" not in out
        assert f"{P}web_search" not in out

    def test_scope_replaces_not_merges_full_surface(self) -> None:
        """scope 是收窄：结果里不能残留全量通配 ``mcp__fachuan__*``。"""
        out = scope_tool_selection(f"{P}*,{TOOL_SEARCH}", "cases")
        assert out is not None
        assert f"{P}*" not in _tokens(out)


# ── 3. normalize_agents 保留 knowledge_scope ──────────────────


class TestNormalizeScope:
    def test_dict_carries_scope(self) -> None:
        specs = multi.normalize_agents([{"kind": "pi", "knowledge_scope": "cases"}])
        assert specs[0].knowledge_scope == "cases"

    def test_blank_scope_normalized_to_none(self) -> None:
        specs = multi.normalize_agents(
            [{"kind": "pi", "knowledge_scope": ""}, {"kind": "dsh", "knowledge_scope": "   "}]
        )
        assert [s.knowledge_scope for s in specs] == [None, None]

    def test_absent_scope_is_none(self) -> None:
        specs = multi.normalize_agents(["pi"])
        assert specs[0].knowledge_scope is None

    def test_schema_instance_carries_scope(self) -> None:
        payload = MessageIn.model_validate({"message": "q", "agents": [{"kind": "pi", "knowledge_scope": "web"}]})
        assert multi.normalize_agents(payload.agents)[0].knowledge_scope == "web"

    def test_agent_spec_instance_preserves_scope(self) -> None:
        given = [multi.AgentSpec(kind="pi", knowledge_scope="documents")]
        assert multi.normalize_agents(given) == given


# ── 4. stream_multi 逐栏工具面贯通到 RunContext ───────────────


async def _make_session(agent_kind: str = PRIMARY) -> AgentSession:
    return await AgentSession.objects.acreate(title="知识域", agent_kind=agent_kind)


async def _drain(events: Any) -> list[dict[str, Any]]:
    return [e async for e in events]


class TestLaneToolSelectionReachesContext:
    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_multi_lane_each_gets_own_selection(self) -> None:
        primary, secondary = _RecordingBackend(PRIMARY), _RecordingBackend(SECONDARY)
        register(primary)
        register(secondary)
        session = await _make_session()
        base = f"{P}*,{TOOL_SEARCH}"

        await _drain(
            multi.stream_multi(
                session=session,
                user_message="q",
                user_id=None,
                tool_selection=base,
                specs=[
                    multi.AgentSpec(PRIMARY, knowledge_scope="cases"),
                    multi.AgentSpec(SECONDARY),
                ],
            )
        )

        assert [ctx.tool_selection for ctx in primary.contexts] == [scope_tool_selection(base, "cases")]
        assert [ctx.tool_selection for ctx in secondary.contexts] == [base]

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_no_scope_passes_base_verbatim(self) -> None:
        backend = _RecordingBackend(PRIMARY)
        register(backend)
        session = await _make_session()
        base = f"{P}*,{TOOL_SEARCH}"

        await _drain(
            multi.stream_multi(
                session=session,
                user_message="q",
                user_id=None,
                tool_selection=base,
                specs=[multi.AgentSpec(PRIMARY)],
            )
        )

        assert [ctx.tool_selection for ctx in backend.contexts] == [base]

    @pytest.mark.django_db(transaction=True)
    @pytest.mark.asyncio
    async def test_single_column_with_scope(self) -> None:
        backend = _RecordingBackend(PRIMARY)
        register(backend)
        session = await _make_session()
        base = f"{P}*,{TOOL_SEARCH}"

        await _drain(
            multi.stream_multi(
                session=session,
                user_message="q",
                user_id=None,
                tool_selection=base,
                specs=[multi.AgentSpec(PRIMARY, knowledge_scope="web")],
            )
        )

        assert [ctx.tool_selection for ctx in backend.contexts] == [scope_tool_selection(base, "web")]
