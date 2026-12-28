"""子 agent 会话信封的后端电源 —— 子帧带 ``parent_run_id`` 流回父会话。

## 为什么需要

SSE 契约里的 ``_RunScoped.parent_run_id``（``apps/agent/sse_types.py``）与前端
按 ``agent + parent_run_id`` 分栏早已就位，但**没有任何后端帧填它**：
``subtask_runner._drain`` 把子会话的事件数完就丢，律师只能等一条最终结论。

## 被测的四件事（对应实现四步）

1. ``X-Fachuan-Run-Id`` 从 pi 的 ``mcp.json`` 一路带到
   ``identity.current_run_id()``，并被 ``dispatch_research`` 传给 ``dispatch``
   落进 ``AgentSubtask.parent_run_id``；
2. ``_drain`` 只转发白名单类型（``delta / thinking / tool_call / tool_result /
   citations / activity``），且每帧带 ``parent_run_id``、原 ``session_id`` /
   ``run_id`` / ``agent`` 一律不改写；
3. ``done`` / ``approval_request`` 等会搞坏父轮状态机的帧**不转发**
   （转发 ``done`` 会让前端把父轮收尾；转发审批卡会给出律师点不动的孤儿卡）；
4. ``parent_run_id`` 为空 / 父会话没有订阅者时不 publish（降级为今天的行为）。

全部离线：``stream_chat`` 换成假事件流、总线换成假总线，不起 pi 进程、
不连 Redis、不调模型。
"""

from __future__ import annotations

import json
import logging
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any, AsyncGenerator

import pytest

from apps.agent.models import AgentSession, AgentSubtask
from apps.agent.services import chat_service
from apps.agent.services import subtask as subtask_service
from apps.agent.services import subtask_runner
from mcp_server import identity
from mcp_server.tools.core.subtask import dispatch_research

#: 父运行标识的构造口径与 ``stream.py`` 一致：``{session_id}:{agent_kind}:{轮次}``。
CHILD_RUN_ID = "child:pi:1"


class _FakeBus:
    """最小总线：只记录 publish（Redis/Stream 落盘不在这里测）。"""

    def __init__(self, *, listening: bool = True, remote: int = 0) -> None:
        self.published: list[tuple[str, dict[str, Any]]] = []
        self._listening = listening
        self._remote = remote

    async def has_subscribers(self, session_id: str) -> bool:
        return self._listening

    async def remote_subscriber_count(self, session_id: str) -> int:
        return self._remote

    async def publish(self, session_id: str, event: dict[str, Any]) -> int:
        self.published.append((session_id, event))
        return 1

    @property
    def forwarded_types(self) -> list[str]:
        return [str(event.get("type", "")) for _session_id, event in self.published]


@pytest.fixture(autouse=True)
def _reset_identity_contextvars() -> Any:
    """所有请求上下文 ContextVar 都是进程级状态，用例之间必须清干净。"""
    run_token = identity.request_run_id.set("")
    session_token = identity.request_session_id.set("")
    user_token = identity.request_user_id.set(None)
    try:
        yield
    finally:
        identity.request_run_id.reset(run_token)
        identity.request_session_id.reset(session_token)
        identity.request_user_id.reset(user_token)


def _make_subtask(*, parent_run_id: str, child_agent_kind: str = "") -> tuple[AgentSession, AgentSubtask]:
    """建父子会话 + 子任务记录（按 ``run_subtask`` 的口径预取两边 FK）。

    ``select_related`` 不是为了性能：``_drain`` 在事件循环里读 ``parent_session``
    / ``child_session``，没预取就会变成「异步上下文里的同步 ORM」而报错。
    """
    parent = AgentSession.objects.create(title="父会话")
    child_kwargs: dict[str, Any] = {"agent_kind": child_agent_kind} if child_agent_kind else {}
    child = AgentSession.objects.create(
        title="子任务：查类案",
        origin=AgentSession.Origin.SUBTASK,
        **child_kwargs,
    )
    record = AgentSubtask.objects.create(
        parent_session=parent,
        child_session=child,
        prompt="查一下类案",
        parent_run_id=parent_run_id,
    )
    loaded = AgentSubtask.objects.select_related("child_session", "parent_session").get(pk=record.pk)
    return parent, loaded


def _patch_stream(monkeypatch: pytest.MonkeyPatch, events: list[dict[str, Any]]) -> None:
    """把 ``stream_chat`` 换成一段固定的假事件流（``_drain`` 是唯一消费者）。"""

    async def fake_stream_chat(**_kwargs: Any) -> AsyncGenerator[dict[str, Any], None]:
        for event in events:
            yield event

    monkeypatch.setattr(chat_service, "stream_chat", fake_stream_chat)


# ===================================================================
# ① 派发：parent_run_id 落库 + MCP 头透传
# ===================================================================


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_dispatch_persists_parent_run_id() -> None:
    """``dispatch`` 必须把父运行落库——转发侧唯一的归属来源。"""
    parent = await AgentSession.objects.acreate(title="父会话")
    run_id = f"{parent.session_id}:pi:3"

    record = await subtask_service.dispatch(parent_session=parent, prompt="查类案", parent_run_id=run_id)

    stored = await AgentSubtask.objects.aget(pk=record.pk)
    assert stored.parent_run_id == run_id


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_dispatch_defaults_parent_run_id_to_empty() -> None:
    """拿不到运行标识（旧调用方 / 手工 stdio）时落空串，行为与引入前一致。"""
    parent = await AgentSession.objects.acreate(title="父会话")

    record = await subtask_service.dispatch(parent_session=parent, prompt="查类案")

    stored = await AgentSubtask.objects.aget(pk=record.pk)
    assert stored.parent_run_id == ""


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_dispatch_research_forwards_current_run_id(monkeypatch: pytest.MonkeyPatch) -> None:
    """``dispatch_research`` 是 MCP 侧唯一的派发入口：必须把请求头里的 run id 传下去"""
    from django.contrib.auth import get_user_model

    owner = await get_user_model().objects.acreate(username="subtask-run-owner")
    parent = await AgentSession.objects.acreate(title="父会话", user=owner)
    captured: dict[str, Any] = {}

    async def fake_dispatch(**kwargs: Any) -> Any:
        captured.update(kwargs)
        return SimpleNamespace(subtask_id=uuid.uuid4())

    async def fake_wait(subtask_id: Any, timeout: float = 0.0) -> dict[str, Any]:
        return {"status": "succeeded", "result": "结论"}

    monkeypatch.setattr(subtask_service, "dispatch", fake_dispatch)
    monkeypatch.setattr(subtask_service, "wait_for_result", fake_wait)
    identity.request_user_id.set(owner.pk)
    identity.request_session_id.set(str(parent.session_id))
    identity.request_run_id.set(f"{parent.session_id}:pi:2")

    result = await dispatch_research("查类案")

    assert captured["parent_run_id"] == f"{parent.session_id}:pi:2"
    assert captured["user_id"] == owner.pk, "操作者必须来自验签身份（A-04）"
    assert result["status"] == "succeeded"


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_dispatch_research_rejects_foreign_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """A-04：攻击者 A 拿自己的验签身份 + 受害者 B 的 session_id 头 → 拒绝，不建子任务。"""
    from django.contrib.auth import get_user_model

    user_model = get_user_model()
    attacker = await user_model.objects.acreate(username="subtask-attacker")
    victim = await user_model.objects.acreate(username="subtask-victim")
    victim_session = await AgentSession.objects.acreate(title="受害会话", user=victim)

    async def _boom(**kwargs: Any) -> Any:  # pragma: no cover - 走到就失败
        raise AssertionError("越权会话不得进入 subtask.dispatch")

    monkeypatch.setattr(subtask_service, "dispatch", _boom)
    identity.request_user_id.set(attacker.pk)
    identity.request_session_id.set(str(victim_session.session_id))

    result = await dispatch_research("读一下受害者的案子")

    assert result["status"] == "failed"
    assert "不属于当前用户" in result["error"]
    assert await AgentSubtask.objects.filter(parent_session=victim_session).acount() == 0


@pytest.mark.django_db(transaction=True)
@pytest.mark.asyncio
async def test_dispatch_research_rejects_without_verified_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    """A-04：只有会话头、没有验签身份（stdio / REQUIRE_AUTH=0）→ 拒绝，不回退 parent.user_id。"""
    from django.contrib.auth import get_user_model

    victim = await get_user_model().objects.acreate(username="subtask-noid-user")
    victim_session = await AgentSession.objects.acreate(title="有主会话", user=victim)

    async def _boom(**kwargs: Any) -> Any:  # pragma: no cover - 走到就失败
        raise AssertionError("无验签身份不得进入 subtask.dispatch")

    monkeypatch.setattr(subtask_service, "dispatch", _boom)
    identity.request_session_id.set(str(victim_session.session_id))

    result = await dispatch_research("读一下")

    assert result["status"] == "failed"
    assert "可信的用户身份" in result["error"]


@pytest.mark.asyncio
async def test_middleware_reads_run_id_header(monkeypatch: pytest.MonkeyPatch) -> None:
    """``X-Fachuan-Run-Id`` 走与 ``X-Fachuan-Session`` 同一套 ContextVar 机制。"""
    monkeypatch.delenv("FACHUAN_MCP_TRANSPORT", raising=False)
    seen: dict[str, str] = {}

    async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        seen["run_id"] = identity.current_run_id()

    await identity.RequestAuthMiddleware(app)(
        {"type": "http", "headers": [(b"x-fachuan-run-id", b"parent:pi:2")]}, None, None
    )

    assert seen["run_id"] == "parent:pi:2"


@pytest.mark.asyncio
async def test_middleware_missing_run_id_header_is_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    """没有头 = 空串（不是报错）：旧配置/手工 stdio 不该因为新头而改变行为。"""
    monkeypatch.delenv("FACHUAN_MCP_TRANSPORT", raising=False)
    seen: dict[str, str] = {}

    async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        seen["run_id"] = identity.current_run_id()

    await identity.RequestAuthMiddleware(app)({"type": "http", "headers": []}, None, None)

    assert seen["run_id"] == ""


def test_pi_mcp_config_carries_run_id_header(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """pi 的 ``mcp.json`` 必须以 env 引用带上运行标识，否则 MCP 侧永远拿不到父运行。"""
    from apps.agent.pi.shared_mcp import write_pi_mcp_config

    monkeypatch.setenv("FACHUAN_MCP_SHARED", "1")

    config_path = write_pi_mcp_config(tmp_path)
    server = json.loads(config_path.read_text(encoding="utf-8"))["mcpServers"]["fachuan"]

    assert server["headers"].get("X-Fachuan-Run-Id") == "${FACHUAN_RUN_ID}"


# ===================================================================
# ② / ③ 转发白名单：只放纯展示帧，每帧带 parent_run_id
# ===================================================================


@pytest.mark.django_db
def test_drain_forwards_only_whitelisted_types(monkeypatch: pytest.MonkeyPatch) -> None:
    """子帧的「活动」必须流回父会话，但只有白名单类型。"""
    parent, record = _make_subtask(parent_run_id="parent-run-id")
    child_session_id = str(record.child_session.session_id)
    bus = _FakeBus()
    events: list[dict[str, Any]] = [
        {"type": "meta", "session_id": child_session_id, "agent": "pi", "run_id": CHILD_RUN_ID},
        {"type": "activity", "status": "thinking", "agent": "pi", "run_id": CHILD_RUN_ID},
        {"type": "thinking", "content": "先查类案", "agent": "pi", "run_id": CHILD_RUN_ID},
        {
            "type": "delta",
            "content": "正在查",
            "session_id": child_session_id,
            "agent": "pi",
            "run_id": CHILD_RUN_ID,
        },
        {"type": "tool_call", "tool_call_id": "t1", "name": "list_cases", "agent": "pi", "run_id": CHILD_RUN_ID},
        {
            "type": "tool_result",
            "tool_call_id": "t1",
            "name": "list_cases",
            "result": "[]",
            "agent": "pi",
            "run_id": CHILD_RUN_ID,
        },
        {"type": "citations", "citations": [], "agent": "pi", "run_id": CHILD_RUN_ID},
        # 以下都必须留在子会话里：
        {"type": "usage", "output_tokens": 10, "input_tokens": 20, "agent": "pi", "run_id": CHILD_RUN_ID},
        {"type": "activity", "status": "degraded", "reason": "席位已满", "agent": "pi", "run_id": CHILD_RUN_ID},
        {"type": "compaction", "phase": "start", "agent": "pi", "run_id": CHILD_RUN_ID},
        {"type": "done", "session_id": child_session_id, "agent": "pi", "run_id": CHILD_RUN_ID},
    ]
    _patch_stream(monkeypatch, events)
    monkeypatch.setattr(subtask_runner, "get_bus", lambda: bus)

    count = subtask_runner._drain(record.child_session, record)

    assert count == len(events), "抽干计数不能变：落库与成本核算都挂在这条事件路径上"
    assert bus.forwarded_types == ["activity", "thinking", "delta", "tool_call", "tool_result", "citations"]
    assert [session_id for session_id, _event in bus.published] == [str(parent.session_id)] * len(bus.published)
    for _session_id, frame in bus.published:
        assert frame["parent_run_id"] == "parent-run-id"
        assert frame["run_id"] == CHILD_RUN_ID, "子运行 id 是分栏事实，不能被改写"
        assert frame["agent"] == "pi", "agent 不能在转发时被改写"
    delta_frame = bus.published[2][1]
    assert delta_frame["session_id"] == child_session_id, "子会话 session_id 必须保留（回溯子会话用）"


@pytest.mark.django_db
def test_approval_and_done_are_not_forwarded(monkeypatch: pytest.MonkeyPatch) -> None:
    """审批/提问/收尾这类帧进了父会话就是坏状态机或孤儿卡。"""
    _parent, record = _make_subtask(parent_run_id="parent-run-id")
    bus = _FakeBus()
    events: list[dict[str, Any]] = [
        {
            "type": "approval_request",
            "approval_id": "a1",
            "tool_name": "delete_case",
            "tool_args": {},
            "agent": "pi",
            "run_id": CHILD_RUN_ID,
        },
        {"type": "question_request", "question_id": "q1", "questions": [], "agent": "pi", "run_id": CHILD_RUN_ID},
        {"type": "error", "message": "限流", "code": "rate_limited", "agent": "pi", "run_id": CHILD_RUN_ID},
        {"type": "ui_action", "call_id": "c1", "action": "navigate", "arguments": {}, "agent": "pi"},
        {"type": "ui_snapshot_request", "request_id": "r1", "agent": "pi"},
        {"type": "done", "session_id": str(record.child_session.session_id), "agent": "pi", "run_id": CHILD_RUN_ID},
    ]
    _patch_stream(monkeypatch, events)
    monkeypatch.setattr(subtask_runner, "get_bus", lambda: bus)

    count = subtask_runner._drain(record.child_session, record)

    assert count == len(events)
    assert bus.published == [], f"这些帧不该进父会话: {bus.forwarded_types}"


@pytest.mark.django_db
def test_missing_agent_falls_back_to_child_backend_kind(monkeypatch: pytest.MonkeyPatch) -> None:
    """总线推进子会话的帧（审批等）可能没有 ``agent``；补齐用子会话的后端。"""
    _parent, record = _make_subtask(parent_run_id="parent-run-id", child_agent_kind="dsh")
    bus = _FakeBus()
    _patch_stream(monkeypatch, [{"type": "delta", "content": "字", "run_id": CHILD_RUN_ID}])
    monkeypatch.setattr(subtask_runner, "get_bus", lambda: bus)

    subtask_runner._drain(record.child_session, record)

    assert bus.published[0][1]["agent"] == "dsh"


# ===================================================================
# ④ 不转发（降级为今天的行为）：无父运行 / 父会话没人看
# ===================================================================


@pytest.mark.django_db
def test_no_publish_without_parent_run_id(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """``parent_run_id`` 为空时前端没有分栏依据，宁可不转发（并留一条 debug）。"""
    _parent, record = _make_subtask(parent_run_id="")
    bus = _FakeBus()
    _patch_stream(monkeypatch, [{"type": "delta", "content": "字", "agent": "pi", "run_id": CHILD_RUN_ID}])
    monkeypatch.setattr(subtask_runner, "get_bus", lambda: bus)

    with caplog.at_level(logging.DEBUG, logger="apps.agent.services.subtask_runner"):
        count = subtask_runner._drain(record.child_session, record)

    assert count == 1, "不转发不等于不抽干"
    assert bus.published == []
    assert any("无父运行标识" in record_.message for record_ in caplog.records), "降级必须可从日志看出来"


@pytest.mark.django_db
@pytest.mark.parametrize(("listening", "remote", "expected_publishes"), [(True, 0, 1), (False, 2, 1), (False, 0, 0)])
def test_publish_follows_parent_listener_state(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    listening: bool,
    remote: int,
    expected_publishes: int,
) -> None:
    """只有父会话**有人在看**才转发；多 worker 下订阅者在别的进程也算。"""
    _parent, record = _make_subtask(parent_run_id="parent-run-id")
    bus = _FakeBus(listening=listening, remote=remote)
    _patch_stream(monkeypatch, [{"type": "delta", "content": "字", "agent": "pi", "run_id": CHILD_RUN_ID}])
    monkeypatch.setattr(subtask_runner, "get_bus", lambda: bus)

    with caplog.at_level(logging.DEBUG, logger="apps.agent.services.subtask_runner"):
        subtask_runner._drain(record.child_session, record)

    assert len(bus.published) == expected_publishes
    if expected_publishes == 0:
        assert any("无订阅者" in record_.message for record_ in caplog.records), "降级必须可从日志看出来"
