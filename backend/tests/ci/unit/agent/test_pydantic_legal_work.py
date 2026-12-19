"""只用合成数据和 SDK 的离线模型，不访问上游、不执行真实业务动作。"""

from __future__ import annotations

import base64
import io
import json
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from docx import Document
from pydantic_ai import Agent, ModelRetry, Tool
from pydantic_ai.capabilities import ToolSearch
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from apps.agent.backends import pydantic_ai_backend as runtime
from apps.agent.backends import pydantic_ai_mcp as mcp
from apps.agent.backends.base import RunContext
from apps.agent.backends.pydantic_ai_brief import BriefItem, LegalBrief, render_brief
from apps.agent.backends.pydantic_ai_history import ContextGauge, build_compaction_capability
from apps.agent.backends.pydantic_ai_prompt import render_system_prompt
from apps.agent.backends.pydantic_ai_work import route_model, start_report
from apps.agent.backends.pydantic_ai_workspace import TurnWorkspace
from apps.agent.services import artifacts, bot_service
from apps.agent.services.approval import flow
from apps.agent.services.chat.detached import DetachedTurn
from apps.agent.services.chat.stream import _skill_index
from apps.agent.services.subtask import readonly_tool_selection
from apps.core.exceptions import ValidationException


def context(prompt: str = "准备开庭", **kwargs: Any) -> RunContext:
    session = SimpleNamespace(session_id=uuid4(), pk=1, user_id=5, agent_kind="pydantic-ai")
    return RunContext(
        session=session,
        user_id=5,
        user_token="offline",
        run_id="unit",
        prompt=prompt,
        model=kwargs.pop("model", None),
        tool_selection=kwargs.pop("tool_selection", None),
        **kwargs,
    )


@pytest.mark.asyncio
async def test_bot_binding_and_case_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    bot = SimpleNamespace(agent_kind="pydantic-ai", model="chosen", scope_origin="contract", scope_ref_id=4)
    verify = AsyncMock()
    monkeypatch.setattr(bot_service, "_visible_bot", AsyncMock(return_value=bot))
    monkeypatch.setattr(bot_service, "_ensure_scope_accessible", verify)
    user = SimpleNamespace(pk=5)
    bound = await bot_service.resolve_for_session("demo", user=user)
    assert bound.origin == "contract" and bound.contract_id == 4 and bound.model == "chosen"
    verify.assert_awaited_once_with("contract", 4, user=user)
    with patch("apps.agent.services.session_service.resolve_contract_id", AsyncMock(return_value=8)):
        with pytest.raises(ValidationException):
            await bot_service.resolve_for_session("demo", user=user, case_id=3, contract_id=4)


def test_artifact_refuses_other_sessions_and_invalid_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = context()
    save = MagicMock()
    monkeypatch.setattr(artifacts, "save_uploaded_file", save)
    for owner, data in [(6, "YQ=="), (5, "invalid!"), (5, "")]:
        response = artifacts.deliver_artifact(
            session=ctx.session, user_id=owner, result={"filename": "test.docx", "data_base64": data}
        )
        assert response["status"] == "delivery_failed"
        assert "data_base64" not in response
    save.assert_not_called()
    row = SimpleNamespace(storage_path="demo", session=ctx.session)
    monkeypatch.setattr(artifacts, "get_attachment_for_user", lambda **kw: row)
    assert artifacts.download_attachment(session_id=uuid4(), attachment_id=uuid4(), user_id=5) is None
    row.storage_path = ""
    assert artifacts.download_attachment(session_id=ctx.session.session_id, attachment_id=uuid4(), user_id=5) is None


def test_bot_prompt_skills_and_isolation(monkeypatch: pytest.MonkeyPatch) -> None:
    entries = [{"name": n, "key": n, "description": n} for n in ("regular", "pinned")]
    monkeypatch.setattr("apps.agent.services.skills.resolve.resolve_for_user", lambda _: entries)
    monkeypatch.setattr("apps.agent.services.skills.prompt_block._prompt_block_enabled", lambda: True)
    block, names, _ = _skill_index(5, ("pinned", "invisible"))
    assert names == ["pinned", "regular"] and "invisible" not in block
    assert block.startswith("## 可用技能") and "本 Bot 优先技能" in block
    assert "优先检查担保" in render_system_prompt(context(bot_instructions="优先检查担保"))
    assert "优先检查担保" not in render_system_prompt(context(isolated=True, bot_instructions="优先检查担保"))


def test_routing_respects_manual_choices_and_scopes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FACHUAN_PYDANTIC_AI_DEEP_MODEL", "deep")
    monkeypatch.setenv("FACHUAN_PYDANTIC_AI_FAST_MODEL", "fast")
    assert route_model(context("查询我的案件")) == "fast"
    assert route_model(context("合同审查")) == "deep"
    assert route_model(context("查询我的案件并评估风险")) is None
    assert route_model(context(model="chosen")) == "chosen"
    assert route_model(context(isolated=True)) is None
    assert route_model(context(multi_lane=True)) is None


@pytest.mark.asyncio
async def test_force_ask_does_not_honor_auto_allow(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(flow, "multi_lane_write_refusal", lambda **kw: None)
    monkeypatch.setattr(flow, "lookup_approval_policy", lambda **kw: "allow")
    monkeypatch.setattr(flow, "classify_risk", lambda *a: flow.RiskLevel.LOW)
    assert (await flow.request_approval(tool_name="get_case"))[0]
    pending = MagicMock()
    pending.exclude.return_value.order_by.return_value.afirst = AsyncMock(
        return_value=SimpleNamespace(expires_at=None, approval_id=uuid4())
    )
    monkeypatch.setattr(flow.AgentApproval.objects, "filter", lambda **kw: pending)
    for level in (flow.RiskLevel.LOW, flow.RiskLevel.HIGH):
        monkeypatch.setattr(flow, "classify_risk", lambda *a, current=level: current)
        ok, _, reason = await flow.request_approval(tool_name="get_case", force_ask=True)
        assert not ok and "等待审批" in reason


@pytest.mark.asyncio
async def test_sdk_discovery_is_filtered_and_budget_grows(monkeypatch: pytest.MonkeyPatch) -> None:
    def get_archive_checklist() -> str:
        """归档清单。"""
        return "ok"

    def confirm_archive() -> str:
        """归档清单确认。"""
        raise AssertionError("只读模式不可执行")

    def list_cases() -> str:
        return "ok"

    original = FunctionToolset([get_archive_checklist, confirm_archive, list_cases])
    monkeypatch.setattr(mcp, "shared_enabled", lambda: True)
    monkeypatch.setattr(mcp, "port_open", lambda *a: True)
    monkeypatch.setattr(mcp, "tool_tier", lambda: "full")
    monkeypatch.setattr(mcp, "tool_search_enabled", lambda: True)
    monkeypatch.setattr(mcp._POOL, "acquire", AsyncMock(return_value=SimpleNamespace(toolset=original)))
    ctx = context(observe_only=True, tool_selection=readonly_tool_selection())
    surface = await mcp.acquire_mcp_surface(ctx, approval_on=True)
    assert surface and surface.use_tool_search
    gauge = ContextGauge()
    costs: list[int] = []

    def reply(messages: Any, info: Any) -> ModelResponse:
        visible = {tool.name for tool in info.function_tools}
        assert "confirm_archive" not in visible
        costs.append(gauge.tool_schema_tokens)
        if len(costs) == 1:
            assert "get_archive_checklist" not in visible and "search_tools" in visible
            return ModelResponse(parts=[ToolCallPart("search_tools", {"queries": ["结案还缺哪些材料"]})])
        assert "get_archive_checklist" in visible
        return ModelResponse(parts=[TextPart("ok")])

    agent: Agent[None, str] = Agent(
        FunctionModel(reply),
        toolsets=[surface.toolset],
        capabilities=[
            build_compaction_capability(summary_model=None, gauge=gauge, sink=None),
            ToolSearch(strategy=mcp.search_legal_tools),
        ],
    )
    await agent.run("查缺")
    assert 0 < costs[0] < costs[1]


@pytest.mark.asyncio
async def test_numbering_evidence_and_work_replay() -> None:
    events: list[dict[str, Any]] = []
    ctx = context()
    ws = TurnWorkspace(ctx, events.append)
    assert "举证" in await ws.prepare()
    model_ctx = SimpleNamespace(deps=ws)
    data = {"items": [{"name": "示例案件", "id": 5}]}
    annotated = await mcp._guarded_process_tool_call(model_ctx, AsyncMock(return_value=data), "list_cases", {})
    assert annotated["_sources"]["[K1]"][2] == 5
    file_id = str(uuid4())
    raw = [{"filename": "原件.pdf", "strategy": "text", "attachment_id": file_id}, "依据合同分期付款。"]
    result = await ws.execute("read_agent_attachment", {"attachment_id": file_id}, AsyncMock(return_value=raw))
    assert "[K2]" in result[0]["_sources"]
    await ws.check_evidence(2, "分期付款")
    with pytest.raises(ModelRetry):
        await ws.check_evidence(2, "未出现的引文")
    turn = DetachedTurn(
        session=ctx.session,
        backend=SimpleNamespace(kind="pydantic-ai"),
        run_id="unit",
        turn_no=1,
        started=time.monotonic(),
    )
    for event in events:
        await turn._absorb(event)
    assert turn.citations.wire() == ws.citations.wire()
    assert turn.citations.wire()[1]["attachment_id"] == file_id
    assert turn.work and turn.work["quotes"] == [{"cite_no": 2, "quote": "分期付款"}]
    assert turn.work["steps"][1]["state"] == "received"
    ws.review_answer("观点[K1]，另一观点[K99]。")
    assert "未对应" in ws.report.notice
    await ws.execute("verify_citations", {}, AsyncMock(return_value={"coverage": "format_only", "references": []}))
    assert "未全部核实" in ws.report.notice


@pytest.mark.asyncio
async def test_renewal_conflicts_block_render_before_call() -> None:
    ws = TurnWorkspace(context("核对续封"), lambda e: None)
    draft = {"missing": [], "measures": [{"freeze_start": "2026-03-12", "freeze_end": "2027-04-12", "term_months": 12}]}
    tool = AsyncMock()
    result = await ws.execute("render_renewal_application", {"draft": draft}, tool)
    tool.assert_not_awaited()
    assert result["status"] == "blocked" and result["renewal_check"]["conflicts"]
    assert "court_name" in result["renewal_check"]["missing"]


@pytest.mark.asyncio
async def test_draft_rejects_unmatched_quotes_and_binary_uses_attachment(monkeypatch: pytest.MonkeyPatch) -> None:
    ws = TurnWorkspace(context(), lambda e: None)
    ws.citations.allocate([{"kind": "file", "name": "材料", "text": "分期支付货款"}])
    item = BriefItem(heading="付款", analysis="待复核", cite_no=1, quote="一次付清")
    draft = LegalBrief(title="证据梳理", items=[item])
    with pytest.raises(ValueError, match="逐字"):
        render_brief(draft, ws.citations.all)
    item.quote = "分期支付货款"
    content = render_brief(draft, ws.citations.all)
    assert len(content) > 32000
    assert any("分期支付货款" in p.text for p in Document(io.BytesIO(content)).paragraphs)
    saved: list[bytes] = []

    def fake_save(*, uploaded_file: Any, **kw: Any) -> tuple[str, str]:
        saved.append(uploaded_file.read())
        return "virtual", uploaded_file.name

    monkeypatch.setattr(artifacts, "save_uploaded_file", fake_save)
    monkeypatch.setattr(
        artifacts.AgentAttachment.objects, "create", lambda **kw: SimpleNamespace(attachment_id=uuid4(), **kw)
    )
    result = await ws.execute(
        "download_review_result",
        {},
        AsyncMock(
            return_value={
                "filename": "意见.docx",
                "data_base64": base64.b64encode(content).decode(),
            }
        ),
    )
    assert saved == [content] and len(ws.report.artifacts) == 1
    assert result["status"] == "ready" and "data_base64" not in result
    await ws.create_review_draft(draft)
    assert len(ws.report.artifacts) == 2


@pytest.mark.asyncio
async def test_resume_never_recycles_old_cite_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.agent.models import AgentMessage

    query = MagicMock()
    report = await start_report(context())
    report.steps[0].state = "received"
    data = report.model_dump()
    data["quotes"] = [{"cite_no": 1, "quote": "其他轮次"}]
    query.exclude.return_value.order_by.return_value.values_list.return_value.afirst = AsyncMock(
        return_value={"work": data}
    )
    mock = MagicMock(return_value=query)
    monkeypatch.setattr(AgentMessage.objects, "filter", mock)
    ctx = context("继续办理")
    resumed = await start_report(ctx)
    assert resumed.resumed and resumed.steps[0].state == "received"
    assert not resumed.quotes and mock.call_args.kwargs["session__user_id"] == 5


@pytest.mark.asyncio
@pytest.mark.parametrize("approved", [True, False])
async def test_real_sdk_stream_draft_approval_and_delivery(approved: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    from pydantic_ai import CancellationToken, UsageLimits

    from apps.agent.services import approval

    ctx = context()
    backend = runtime.PydanticAiBackend()
    sink = runtime._EventSink(ctx, backend.kind)
    ws = TurnWorkspace(ctx, sink.push)
    ws.citations.allocate([{"kind": "file", "name": "材料", "text": "分期支付货款"}])
    ask = AsyncMock(return_value=(approved, "demo", "已确认" if approved else "拒绝"))
    monkeypatch.setattr(approval, "request_approval", ask)
    persist = MagicMock(
        return_value={"status": "ready", "artifact_id": str(uuid4()), "filename": "条款.docx", "size": 35000}
    )
    monkeypatch.setattr(artifacts, "deliver_artifact", persist)
    args = {
        "title": "合同审查意见",
        "items": [{"heading": "付款", "analysis": "尚待核对", "cite_no": 1, "quote": "分期支付货款"}],
    }

    async def stream(messages: Any, info: Any) -> Any:
        if len(messages) == 1:
            yield {0: DeltaToolCall(name="create_review_draft", json_args=json.dumps(args), tool_call_id="draft")}
        else:
            yield "已处理"

    agent: Agent[TurnWorkspace, str] = Agent(
        FunctionModel(stream_function=stream),
        deps_type=TurnWorkspace,
        tools=[Tool(ws.create_review_draft, requires_approval=True)],
        capabilities=[backend._build_approval_capability(ctx)],
    )
    await backend._consume_stream(agent, "导出复核稿", [], sink, UsageLimits(request_limit=4), CancellationToken(), ws)
    assert ask.await_count == 1 and ask.await_args is not None and ask.await_args.kwargs["force_ask"]
    assert persist.call_count == int(approved)
    frames = sink.drain_nowait()
    assert any(e.get("work", {}).get("artifacts") for e in frames) is approved
    assert all("data_base64" not in str(e) for e in frames)
