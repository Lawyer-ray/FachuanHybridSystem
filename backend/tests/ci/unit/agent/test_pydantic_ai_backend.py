"""PydanticAiBackend 单元测试（不触真实库，不打真实外部网关）。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from apps.agent.backends import builtin as builtin_module
from apps.agent.backends import pydantic_ai_backend as mod
from apps.agent.backends import registry
from apps.agent.backends.base import AgentBackend, BackendError, BackendErrorKind, RunContext, SkillDelivery
from apps.agent.backends.gateway_cache import GatewaySettings

pytestmark = [pytest.mark.unit]


def _make_ctx(
    *,
    prompt: str = "请查询案件列表",
    model: str | None = "kimi-2.6",
    api_key: str | None = "sk-turn-key",
    user_token: str = "tok-lawyer-1",
    tool_selection: str | None = None,
    tool_exclude: frozenset[str] | None = None,
    multi_lane: bool = False,
    system_prompt: str | None = None,
    max_turns: int | None = None,
    isolated: bool = False,
    skill_block: str | None = None,
    skill_block_override: str | None = None,
) -> RunContext:
    return RunContext(
        run_id="sess-1:pydantic-ai:1",
        session=SimpleNamespace(session_id="sess-1"),
        user_id=42,
        prompt=prompt,
        user_token=user_token,
        model=model,
        tool_selection=tool_selection,
        api_key=api_key,
        multi_lane=multi_lane,
        tool_exclude=tool_exclude,
        system_prompt=system_prompt,
        max_turns=max_turns,
        isolated=isolated,
        skill_block=skill_block,
        skill_block_override=skill_block_override,
    )


class TestConfigAndCapabilities:
    def test_is_available_and_protocol(self) -> None:
        assert mod.is_available() is True
        backend = mod.PydanticAiBackend()
        assert isinstance(backend, AgentBackend)
        assert backend.kind == "pydantic-ai"
        assert backend.capabilities.streaming is True
        assert backend.capabilities.tool_calls is True
        assert backend.capabilities.concurrent_in_session is True
        assert backend.capabilities.compaction is False
        assert backend.capabilities.steer is False
        assert backend.capabilities.skill_delivery == SkillDelivery.PROMPT

    def test_approval_env_controls_capability(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(mod.APPROVAL_ENV, "0")
        assert mod.approval_enabled() is False
        assert mod.backend_capabilities().approval is False

        monkeypatch.setenv(mod.APPROVAL_ENV, "1")
        assert mod.approval_enabled() is True
        assert mod.backend_capabilities().approval is True

    def test_tool_tier_and_tool_search_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(mod.TOOL_TIER_ENV, raising=False)
        monkeypatch.delenv(mod.TOOL_SEARCH_ENV, raising=False)
        assert mod.tool_tier() == "lite"
        assert mod.tool_search_enabled() is False

        monkeypatch.setenv(mod.TOOL_TIER_ENV, "full")
        monkeypatch.setenv(mod.TOOL_SEARCH_ENV, "1")
        assert mod.tool_tier() == "full"
        assert mod.tool_search_enabled() is True

        monkeypatch.setenv(mod.TOOL_TIER_ENV, "invalid-value")
        assert mod.tool_tier() == "lite"


class TestGatewayThinkingAndPrompts:
    def test_thinking_extra_follows_gateway_profile(self) -> None:
        enabled_settings = GatewaySettings(name="gw", enable_thinking=True)
        wire_on, is_on = mod.thinking_extra(enabled_settings, "kimi-2.6")
        assert is_on is True
        assert wire_on.get("chat_template_kwargs") == {"thinking": True}
        assert "reasoning_effort" in wire_on

        disabled_settings = GatewaySettings(name="gw", enable_thinking=False)
        wire_off, is_off = mod.thinking_extra(disabled_settings, "kimi-2.6")
        assert is_off is False
        assert wire_off == {"chat_template_kwargs": {"thinking": False}}

        wire_plain, is_plain = mod.thinking_extra(enabled_settings, "gpt-4o-mini")
        assert is_plain is False
        assert wire_plain == {}

    def test_system_prompt_and_skill_block_invariants(self) -> None:
        ctx_normal = _make_ctx(skill_block="## 可用技能（法穿）\n- a")
        text_normal = mod._system_prompt_text(ctx_normal)
        assert "法穿" in text_normal
        assert "## 可用技能（法穿）" in text_normal

        # isolated=True 无 override 时不得注入 skill_block
        ctx_isolated = _make_ctx(isolated=True, skill_block="## 可用技能（法穿）\n- secret")
        text_isolated = mod._system_prompt_text(ctx_isolated)
        assert "## 可用技能（法穿）" not in text_isolated

        # isolated=True + skill_block_override 时仅注 override
        ctx_trial = _make_ctx(
            isolated=True,
            skill_block="## 可用技能（法穿）\n- ignored",
            skill_block_override="## 待审技能\n- trial-only",
        )
        text_trial = mod._system_prompt_text(ctx_trial)
        assert "## 待审技能" in text_trial
        assert "ignored" not in text_trial

        # ctx.system_prompt 全量替换默认身份
        ctx_synth = _make_ctx(isolated=True, system_prompt="你是客观综合结论裁判。")
        assert mod._system_prompt_text(ctx_synth) == "你是客观综合结论裁判。"


class TestToolFilterAndTranslation:
    def test_tool_allowed_rules(self) -> None:
        writes = frozenset({"rewrite_folder_file", "apply_file_write_patches"})
        assert mod._tool_allowed("delete_case", selection=(), excluded=frozenset(), multi_lane=False, multi_lane_writes=writes) is False
        assert mod._tool_allowed("get_case", selection=(), excluded=frozenset({"get_case"}), multi_lane=False, multi_lane_writes=writes) is False
        assert mod._tool_allowed("rewrite_folder_file", selection=(), excluded=frozenset(), multi_lane=True, multi_lane_writes=writes) is False
        assert mod._tool_allowed("rewrite_folder_file", selection=(), excluded=frozenset(), multi_lane=False, multi_lane_writes=writes) is True

        # 白名单兼容短名与 mcp__fachuan__ 前缀 glob
        sel = mod._parse_patterns("mcp__fachuan__get_*,list_*")
        assert mod._tool_allowed("get_case", selection=sel, excluded=frozenset(), multi_lane=False, multi_lane_writes=writes) is True
        assert mod._tool_allowed("list_contracts", selection=sel, excluded=frozenset(), multi_lane=False, multi_lane_writes=writes) is True
        assert mod._tool_allowed("update_case", selection=sel, excluded=frozenset(), multi_lane=False, multi_lane_writes=writes) is False

    def test_translate_events_and_usage(self) -> None:
        ev_start_text = SimpleNamespace(event_kind="part_start", part=SimpleNamespace(part_kind="text", content="你好"))
        assert mod._translate_event(ev_start_text) == [{"type": "delta", "content": "你好"}]

        ev_start_think = SimpleNamespace(event_kind="part_start", part=SimpleNamespace(part_kind="thinking", content="先查法条"))
        assert mod._translate_event(ev_start_think) == [{"type": "thinking", "content": "先查法条"}]

        ev_delta_text = SimpleNamespace(event_kind="part_delta", delta=SimpleNamespace(part_delta_kind="text", content_delta="世界"))
        assert mod._translate_event(ev_delta_text) == [{"type": "delta", "content": "世界"}]

        ev_delta_think = SimpleNamespace(event_kind="part_delta", delta=SimpleNamespace(part_delta_kind="thinking", content_delta="再核日期"))
        assert mod._translate_event(ev_delta_think) == [{"type": "thinking", "content": "再核日期"}]

        ev_call = SimpleNamespace(
            event_kind="function_tool_call",
            part=SimpleNamespace(tool_name="mcp__fachuan__get_case", tool_call_id="c1", args={"case_id": 7}),
        )
        assert mod._translate_event(ev_call) == [
            {"type": "tool_call", "tool_call_id": "c1", "name": "get_case", "arguments": '{"case_id": 7}'}
        ]

        ev_ok = SimpleNamespace(
            event_kind="function_tool_result",
            part=SimpleNamespace(tool_name="get_case", tool_call_id="c1", part_kind="tool-return", content="ok", outcome="success"),
        )
        assert mod._translate_event(ev_ok) == [
            {"type": "tool_result", "tool_call_id": "c1", "name": "get_case", "result": "ok", "is_error": False}
        ]

        ev_denied = SimpleNamespace(
            event_kind="function_tool_result",
            part=SimpleNamespace(tool_name="update_case", tool_call_id="c2", part_kind="tool-return", content="已拒绝", outcome="denied"),
        )
        assert mod._translate_event(ev_denied) == [
            {"type": "tool_result", "tool_call_id": "c2", "name": "update_case", "result": "已拒绝", "is_error": True}
        ]

        usage = SimpleNamespace(input_tokens=1000, output_tokens=200, cache_read_tokens=400, cache_write_tokens=50)
        assert mod._usage_frame(usage) == {
            "type": "usage",
            "input_tokens": 600,
            "output_tokens": 200,
            "cache_read_tokens": 400,
            "cache_write_tokens": 50,
        }

    def test_wrap_error_classification(self) -> None:
        err_401 = SimpleNamespace(status_code=401)
        class _HttpErr(RuntimeError):
            def __init__(self, code: int, msg: str = "err") -> None:
                super().__init__(msg)
                self.status_code = code

        assert err_401.status_code == 401
        assert mod.wrap_error(_HttpErr(401)).kind == BackendErrorKind.AUTH
        r429 = mod.wrap_error(_HttpErr(429))
        assert r429.kind == BackendErrorKind.RATE_LIMITED and r429.retryable is True
        r503 = mod.wrap_error(_HttpErr(503))
        assert r503.kind == BackendErrorKind.UNAVAILABLE and r503.retryable is True
        assert mod.wrap_error(RuntimeError("maximum context length exceeded")).kind == BackendErrorKind.CONTEXT_OVERFLOW
        assert mod.wrap_error(ConnectionError("refused")).kind == BackendErrorKind.UNAVAILABLE

        with pytest.raises(asyncio.CancelledError):
            mod.wrap_error(asyncio.CancelledError())


class TestEndToEndWithTestModel:
    @pytest.mark.asyncio
    async def test_stream_with_approval_denied_and_approved(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """用真实 Pydantic AI TestModel + FunctionToolset 验证流式、审批拒绝回流与批准执行。"""
        from pydantic_ai.models.test import TestModel
        from pydantic_ai.toolsets import FunctionToolset

        from apps.agent.services import approval as approval_svc

        backend = mod.PydanticAiBackend()
        settings = GatewaySettings(
            name="test-gw",
            base_url="http://127.0.0.1:4000/v1",
            api_keys=("sk-test-1",),
            models=("kimi-2.6",),
            default_model="kimi-2.6",
            enable_thinking=False,
        )
        monkeypatch.setattr(mod, "get_gateway_settings", lambda _hint: settings)
        monkeypatch.setattr(mod, "approval_enabled", lambda: True)

        executed: list[int] = []
        approval_calls: list[tuple[str, dict[str, Any]]] = []

        def _make_fake_toolset(_ctx: RunContext) -> tuple[Any, Any]:
            ts: FunctionToolset[None] = FunctionToolset()

            @ts.tool_plain
            def update_case_status(case_id: int) -> str:
                executed.append(case_id)
                return f"updated:{case_id}"

            return ts.approval_required(lambda _rc, td, _args: td.name == "update_case_status"), None

        monkeypatch.setattr(backend, "_build_mcp_toolset", _make_fake_toolset)
        # 拦截 OpenAIChatModel 构造，返回真实 TestModel（走完整 Agent.run_stream_events + HandleDeferredToolCalls）
        monkeypatch.setattr(
            "pydantic_ai.models.openai.OpenAIChatModel",
            lambda *_a, **_kw: TestModel(call_tools=["update_case_status"]),
        )

        # 1) 审批拒绝路径：工具不得执行，拒绝文案回流给模型并产出 tool_result(is_error=True)
        async def _deny(**kwargs: Any) -> tuple[bool, int | None, str]:
            approval_calls.append((kwargs["tool_name"], kwargs["tool_args"]))
            return False, 99, "请改用只读查询"

        monkeypatch.setattr(approval_svc, "request_approval", _deny)
        frames_denied = [f async for f in backend.stream(_make_ctx()) if f is not None]
        assert executed == []
        assert approval_calls == [("mcp__fachuan__update_case_status", {"case_id": 0})]
        assert any(f["type"] == "tool_call" and f["name"] == "update_case_status" for f in frames_denied)
        assert any(
            f["type"] == "tool_result" and f["is_error"] is True and "请改用只读查询" in (f["result"] or "")
            for f in frames_denied
        )
        assert any(f["type"] == "delta" for f in frames_denied)
        assert any(f["type"] == "usage" for f in frames_denied)
        assert not any(f["type"] == "done" for f in frames_denied)
        assert backend.result_for("sess-1:pydantic-ai:1") == mod.PydanticAiRunResult(model="kimi-2.6")

        # 2) 审批批准路径：工具真执行，返回 is_error=False
        async def _allow(**_kwargs: Any) -> tuple[bool, int | None, str]:
            return True, 100, ""

        monkeypatch.setattr(approval_svc, "request_approval", _allow)
        frames_ok = [f async for f in backend.stream(_make_ctx()) if f is not None]
        assert executed == [0]
        assert any(
            f["type"] == "tool_result" and f["is_error"] is False and "updated:0" in (f["result"] or "")
            for f in frames_ok
        )

    @pytest.mark.asyncio
    async def test_missing_llm_provider_raises_unavailable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        backend = mod.PydanticAiBackend()
        monkeypatch.setattr(mod, "get_gateway_settings", lambda _hint: None)
        with pytest.raises(BackendError) as exc_info:
            async for _ in backend.stream(_make_ctx()):
                pass
        assert exc_info.value.kind == BackendErrorKind.UNAVAILABLE

    @pytest.mark.asyncio
    async def test_build_mcp_toolset_sets_headers_on_http_client(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """实锤回归：MCPToolset 要求 headers 与 http_client 二选一，必须把头放进 http_client。"""
        backend = mod.PydanticAiBackend()
        monkeypatch.setattr(mod, "shared_enabled", lambda: True)
        monkeypatch.setattr(mod, "port_open", lambda _host, _port: True)
        toolset, mcp_http = backend._build_mcp_toolset(_make_ctx())
        assert toolset is not None
        assert mcp_http is not None
        try:
            assert mcp_http.headers["authorization"] == "Bearer tok-lawyer-1"
            assert mcp_http.headers["x-fachuan-session"] == "sess-1"
            assert mcp_http.headers["x-fachuan-tool-tier"] == "lite"
        finally:
            await mcp_http.aclose()


class TestRegistrationAndSessionApi:
    def test_builtin_registers_pydantic_ai(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(builtin_module, "_attempted", set())
        builtin_module.ensure_registered()
        assert "pydantic-ai" in registry.available_kinds()
        assert registry.get("pydantic-ai").kind == "pydantic-ai"
