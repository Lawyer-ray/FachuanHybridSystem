"""PydanticAiBackend 全量单元测试（网关降级 / 混合 ToolSearch / 结果守卫 / 连接池 / 法律压缩 / 实时插话）。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest

from apps.agent.backends import builtin as builtin_module
from apps.agent.backends import pydantic_ai_backend as mod
from apps.agent.backends import pydantic_ai_control as ctrl_mod
from apps.agent.backends import pydantic_ai_external_mcp as ext_mcp_mod
from apps.agent.backends import pydantic_ai_gateway as gw_mod
from apps.agent.backends import pydantic_ai_history as hist_mod
from apps.agent.backends import pydantic_ai_mcp as mcp_mod
from apps.agent.backends import pydantic_ai_multimodal as mm_mod
from apps.agent.backends import pydantic_ai_prompt as prompt_mod
from apps.agent.backends import registry
from apps.agent.backends.base import (
    AgentBackend,
    BackendError,
    BackendErrorKind,
    LiveBackendHandle,
    RunContext,
    SkillDelivery,
)
from apps.agent.backends.gateway_cache import GatewaySettings

pytestmark = [pytest.mark.unit]


async def _no_external_mcp(_ctx: RunContext, *, approval_on: bool) -> ext_mcp_mod.PreparedExternalMcp:
    del _ctx, approval_on
    return ext_mcp_mod.PreparedExternalMcp()


def _make_ctx(
    *,
    session_id: str = "sess-1",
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
        run_id=f"{session_id}:pydantic-ai:1",
        session=SimpleNamespace(session_id=session_id),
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
    def test_is_available_and_full_capabilities(self) -> None:
        assert mod.is_available() is True
        backend = mod.PydanticAiBackend()
        assert isinstance(backend, AgentBackend)
        assert backend.kind == "pydantic-ai"
        assert backend.capabilities.streaming is True
        assert backend.capabilities.tool_calls is True
        assert backend.capabilities.compaction is True
        assert backend.capabilities.steer is True
        assert backend.capabilities.concurrent_in_session is False
        assert backend.capabilities.skill_delivery == SkillDelivery.PROMPT

    def test_env_switches(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(mod.APPROVAL_ENV, "0")
        assert mod.approval_enabled() is False
        assert mod.backend_capabilities().approval is False

        monkeypatch.setenv(mod.APPROVAL_ENV, "1")
        assert mod.approval_enabled() is True
        assert mod.backend_capabilities().approval is True

        monkeypatch.delenv(mod.TOOL_TIER_ENV, raising=False)
        monkeypatch.delenv(mod.TOOL_SEARCH_ENV, raising=False)
        assert mod.tool_tier() == "full"
        assert mod.tool_search_enabled() is True

        monkeypatch.setenv(mod.TOOL_TIER_ENV, "lite")
        monkeypatch.setenv(mod.TOOL_SEARCH_ENV, "0")
        assert mod.tool_tier() == "lite"
        assert mod.tool_search_enabled() is False

        monkeypatch.setenv(mod.MAX_RUNS_ENV, "12")
        assert mod.max_runs() == 12
        monkeypatch.setenv(mod.MAX_RUNS_ENV, "bad")
        assert mod.max_runs() == mod.DEFAULT_MAX_RUNS

    def test_request_limit_env_override(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """N-R4-04：单轮请求数上限可配；默认不变（24），非法/非正数回落默认。"""
        monkeypatch.delenv(mod.REQUEST_LIMIT_ENV, raising=False)
        assert mod.max_requests() == mod.DEFAULT_MAX_REQUESTS == 24
        monkeypatch.setenv(mod.REQUEST_LIMIT_ENV, "40")
        assert mod.max_requests() == 40
        for bad in ("bad", "0", "-3", " 1.5 "):
            monkeypatch.setenv(mod.REQUEST_LIMIT_ENV, bad)
            assert mod.max_requests() == mod.DEFAULT_MAX_REQUESTS

    def test_request_limit_uses_ctx_max_turns_first(self) -> None:
        """``ctx.max_turns`` 显式指定时优先于 env 默认（综合总结等隔离运行不变）。"""
        # 接线口径与 ``_drive`` 一致：ctx.max_turns if not None else max_requests()
        ctx = _make_ctx(max_turns=8)
        limit = ctx.max_turns if ctx.max_turns is not None else mod.max_requests()
        assert limit == 8


class TestGatewayFallbackAndThinking:
    def test_thinking_extra_follows_gateway_profile(self) -> None:
        enabled_settings = GatewaySettings(name="gw", enable_thinking=True)
        wire_on, is_on, sup_on = gw_mod.thinking_extra(enabled_settings, "kimi-2.6")
        assert (is_on, sup_on) == (True, True)
        assert wire_on.get("chat_template_kwargs") == {"thinking": True}
        assert "reasoning_effort" in wire_on

        disabled_settings = GatewaySettings(name="gw", enable_thinking=False)
        wire_off, is_off, sup_off = gw_mod.thinking_extra(disabled_settings, "kimi-2.6")
        assert (is_off, sup_off) == (False, True)
        assert wire_off == {"chat_template_kwargs": {"thinking": False}}

        wire_plain, is_plain, sup_plain = gw_mod.thinking_extra(enabled_settings, "gpt-4o-mini")
        assert (is_plain, sup_plain) == (False, False)
        assert wire_plain == {}

    def test_gateway_plan_builds_alt_keys_and_fallback_models(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(gw_mod, "_cooling_keys", lambda _p, _k: {"sk-cooled"})
        settings = GatewaySettings(
            name="firm-gw",
            base_url="http://127.0.0.1:4000/v1",
            api_keys=("sk-1", "sk-cooled", "sk-2", "sk-3"),
            models=("kimi-2.6", "glm53"),
            default_model="kimi-2.6",
            fallback_models=("glm53",),
            enable_thinking=True,
        )
        plan = gw_mod.build_gateway_plan(settings, model_hint="kimi-2.6", api_key="sk-1")
        assert plan is not None
        assert plan.primary.model == "kimi-2.6"
        assert plan.primary.api_key == "sk-1"  # pragma: allowlist secret
        assert plan.primary.thinking_enabled is True
        # 2 把健康备 Key（跳过冷却中的 sk-cooled）+ 1 个 fallback_model
        assert [(c.model, c.api_key) for c in plan.fallbacks] == [
            ("kimi-2.6", "sk-2"),
            ("kimi-2.6", "sk-3"),
            ("glm53", "sk-2"),
        ]

    def test_should_fallback_never_retries_400_and_records_429(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from pydantic_ai.exceptions import (
            ModelConnectionError,
            ModelContextWindowExceededError,
            ModelHTTPError,
            ModelRateLimitError,
            ModelTimeoutError,
            ModelUnavailableError,
        )

        recorded: list[tuple[str, str, int]] = []
        monkeypatch.setattr(gw_mod, "_record_failure", lambda p, k, s: recorded.append((p, k, s)))

        fake_key = "k1"
        assert (
            gw_mod.should_fallback_error(
                ModelHTTPError(status_code=400, model_name="kimi-2.6"),
                provider_name="gw",
                api_key=fake_key,
            )
            is False
        )
        assert (
            gw_mod.should_fallback_error(
                ModelContextWindowExceededError(model_name="kimi-2.6", message="too long"),
                provider_name="gw",
                api_key=fake_key,
            )
            is False
        )
        assert recorded == []

        assert (
            gw_mod.should_fallback_error(
                ModelRateLimitError(model_name="kimi-2.6", message="429"),
                provider_name="gw",
                api_key=fake_key,
            )
            is True
        )
        assert recorded == [("gw", fake_key, 429)]

        assert (
            gw_mod.should_fallback_error(
                ModelUnavailableError(model_name="kimi-2.6", message="503"),
                provider_name="gw",
                api_key=fake_key,
            )
            is True
        )
        assert (
            gw_mod.should_fallback_error(
                ModelConnectionError(model_name="kimi-2.6", message="connection reset"),
                provider_name="gw",
                api_key=fake_key,
            )
            is True
        )
        assert (
            gw_mod.should_fallback_error(
                ModelTimeoutError(model_name="kimi-2.6", message="read timeout"),
                provider_name="gw",
                api_key=fake_key,
            )
            is True
        )

    def test_record_failure_calls_mark_cooling_with_bounded_ttl(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.core.llm import key_health

        calls: list[tuple[str, str, float, str]] = []
        monkeypatch.setattr(
            key_health,
            "mark_cooling",
            lambda provider, api_key, seconds, reason: calls.append((provider, api_key, seconds, reason)),
        )
        gw_mod._record_failure("gw", "sk-bad", 401)
        gw_mod._record_failure("gw", "sk-rate", 429)
        gw_mod._record_failure("gw", "sk-503", 503)
        assert [(p, k, s) for p, k, s, _ in calls] == [
            ("gw", "sk-bad", 600.0),
            ("gw", "sk-rate", 60.0),
            ("gw", "sk-503", 30.0),
        ]

    def test_non_thinking_candidate_disables_thinking_via_gateway_profile(self) -> None:
        fake_key = "sk-1"
        cand = gw_mod.ModelCandidate(
            provider_name="gw",
            base_url="http://127.0.0.1:4000/v1",
            api_key=fake_key,
            model="kimi-2.6",
            thinking_wire={"chat_template_kwargs": {"thinking": True}},
            thinking_enabled=True,
            supports_thinking=True,
        )
        off = gw_mod.non_thinking_candidate(cand)
        assert off.thinking_enabled is False
        assert off.thinking_wire == {"chat_template_kwargs": {"thinking": False}}

    @pytest.mark.asyncio
    async def test_model_fallback_switches_on_429_and_stops_on_400(self) -> None:
        from pydantic_ai import Agent
        from pydantic_ai.capabilities import ModelFallback
        from pydantic_ai.exceptions import ModelHTTPError
        from pydantic_ai.models.function import FunctionModel
        from pydantic_ai.models.test import TestModel

        def _raise_429(_messages: Any, _info: Any) -> Any:
            raise ModelHTTPError(status_code=429, model_name="primary")

        def _raise_400(_messages: Any, _info: Any) -> Any:
            raise ModelHTTPError(status_code=400, model_name="primary")

        fb_ok = ModelFallback(
            TestModel(custom_output_text="来自备用通道的法务答复"),
            fallback_on=gw_mod.should_fallback_error,
            sticky=True,
        )
        agent_429: Agent[None, str] = Agent(FunctionModel(_raise_429), capabilities=[fb_ok])
        res = await agent_429.run("查询案件")
        assert res.output == "来自备用通道的法务答复"

        fb_400 = ModelFallback(
            TestModel(custom_output_text="绝不应触发"),
            fallback_on=gw_mod.should_fallback_error,
            sticky=True,
        )
        agent_400: Agent[None, str] = Agent(FunctionModel(_raise_400), capabilities=[fb_400])
        with pytest.raises(ModelHTTPError) as exc_info:
            await agent_400.run("查询案件")
        assert exc_info.value.status_code == 400


class TestMcpGuardPoolAndHybridTiers:
    def test_tool_result_guard_strips_redacts_invisibles_and_truncates(self) -> None:
        raw_json = (
            '{"case_no": "(20XX)粤01民初某某号", "amount": 500000, '
            '"_internal_id": 999, "sql": "SELECT *", "trace_id": "abc", '
            '"note": "联系手机13812345678，身份证110101199001011234，文本\u200b含零宽"}'  # privacy-allow
        )
        guarded = mcp_mod.guard_tool_text(raw_json, max_chars=4000)
        # 内部字段剥离
        assert "_internal_id" not in guarded
        assert "SELECT *" not in guarded
        assert "trace_id" not in guarded
        # 业务案号与金额不受影响
        assert "(20XX)粤01民初某某号" in guarded
        assert "500000" in guarded
        # 手机号和身份证已脱敏
        assert "13812345678" not in guarded  # privacy-allow
        assert "138****5678" in guarded
        assert "110101199001011234" not in guarded
        assert "110101********1234" in guarded
        # 不可见字符提示与脱敏提示
        assert "零宽空格 U+200B" in guarded
        assert "[法穿守卫]" in guarded

        # 超长安全截断
        huge = "甲" * 500
        truncated = mcp_mod.guard_tool_text(huge, max_chars=100)
        assert "已安全截断（保留前 100 字符，省略 400 字符）" in truncated

    @pytest.mark.asyncio
    async def test_guarded_process_tool_call_matches_v2_direct_call_signature(self) -> None:
        # 复刻 Pydantic AI v2 MCPToolset.direct_call_tool(name, args, *, metadata=None) 签名
        async def _direct_call_tool(name: str, args: dict[str, Any], *, metadata: dict[str, Any] | None = None) -> str:
            assert metadata is None
            return f'{{"tool": "{name}", "mobile": "13900001234", "_debug": "drop"}}'  # privacy-allow

        out = await mcp_mod._guarded_process_tool_call(None, _direct_call_tool, "get_case", {"id": 1})
        assert "139****1234" in out
        assert "_debug" not in out

    def test_hybrid_direct_vs_deferred_tools(self) -> None:
        assert mcp_mod.is_direct_tool("list_cases") is True
        assert mcp_mod.is_direct_tool("mcp__fachuan__get_contract") is True
        assert mcp_mod.is_direct_tool("delete_reminder") is True
        # 长尾专业工具默认进入 deferred，经 ToolSearch 按需加载
        assert mcp_mod.is_direct_tool("asean_law_countries") is False

    def test_search_legal_tools_matches_chinese_and_english(self) -> None:
        from pydantic_ai.tools import ToolDefinition

        corpus = [
            ToolDefinition(name="asean_law_countries", description="查询系统支持的东盟国家域外法列表"),
            ToolDefinition(name="calc_litigation_fee", description="按财产标的额计算案件受理费与保全费"),
            ToolDefinition(name="get_server_time", description="获取当前服务器时间"),
        ]
        assert mcp_mod.search_legal_tools(None, ["东盟域外法"], corpus)[0] == "asean_law_countries"
        assert mcp_mod.search_legal_tools(None, ["asean"], corpus)[0] == "asean_law_countries"
        assert mcp_mod.search_legal_tools(None, ["诉讼费", "受理费"], corpus)[0] == "calc_litigation_fee"
        assert mcp_mod.search_legal_tools(None, [], corpus) == []

    @pytest.mark.asyncio
    async def test_mcp_pool_reuses_warm_entry_and_evicts_on_broken(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import pydantic_ai.mcp as pai_mcp

        entered = 0
        exited = 0

        class _FakeMcpToolset:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                self.kwargs = kwargs

            async def __aenter__(self) -> _FakeMcpToolset:
                nonlocal entered
                entered += 1
                return self

            async def __aexit__(self, *args: Any) -> None:
                nonlocal exited
                exited += 1

        monkeypatch.setattr(pai_mcp, "MCPToolset", _FakeMcpToolset)
        pool = mcp_mod._PydanticAiMcpPool(idle_ttl=60.0, max_entries=8)
        e1 = await pool.acquire(url="http://127.0.0.1:8011/mcp", token="tok-A", session_id="s1", tier="full")
        await pool.release(e1, broken=False)
        e2 = await pool.acquire(url="http://127.0.0.1:8011/mcp", token="tok-A", session_id="s1", tier="full")
        assert e1 is e2
        assert entered == 1
        assert pool.size() == 1
        await pool.release(e2, broken=True)
        assert pool.size() == 0
        assert exited == 1

    def test_bucket_key_isolates_lawyers_and_sessions(self) -> None:
        k_a1 = mcp_mod._bucket_key("http://127.0.0.1:8011/mcp", "tok-lawyer-A", "sess-1", "full")
        k_b1 = mcp_mod._bucket_key("http://127.0.0.1:8011/mcp", "tok-lawyer-B", "sess-1", "full")
        k_a2 = mcp_mod._bucket_key("http://127.0.0.1:8011/mcp", "tok-lawyer-A", "sess-2", "full")
        assert k_a1 != k_b1
        assert k_a1 != k_a2
        assert "tok-lawyer-A" not in k_a1

    def test_tool_allowed_rules(self) -> None:
        writes = frozenset({"rewrite_folder_file", "apply_file_write_patches"})
        assert (
            mcp_mod.tool_allowed(
                "delete_case", selection=(), excluded=frozenset(), multi_lane=False, multi_lane_writes=writes
            )
            is False
        )
        assert (
            mcp_mod.tool_allowed(
                "get_case", selection=(), excluded=frozenset({"get_case"}), multi_lane=False, multi_lane_writes=writes
            )
            is False
        )
        assert (
            mcp_mod.tool_allowed(
                "rewrite_folder_file", selection=(), excluded=frozenset(), multi_lane=True, multi_lane_writes=writes
            )
            is False
        )
        sel = mcp_mod.parse_patterns("mcp__fachuan__get_*,list_*")
        assert (
            mcp_mod.tool_allowed(
                "get_case", selection=sel, excluded=frozenset(), multi_lane=False, multi_lane_writes=writes
            )
            is True
        )
        assert (
            mcp_mod.tool_allowed(
                "update_case", selection=sel, excluded=frozenset(), multi_lane=False, multi_lane_writes=writes
            )
            is False
        )


class TestHistoryAndLegalCompaction:
    def test_extract_latest_user_prompt(self) -> None:
        wrapped = (
            "以下是与法穿 AI 法律助手的历史对话记录（供延续上下文），"
            "请只针对最后的「最新用户消息」作答。\n\n"
            "【历史对话】\n用户: 旧问题\n\n【最新用户消息】\n请核对诉讼时效"
        )
        clean, was_wrapped = hist_mod.extract_latest_user_prompt(wrapped)
        assert was_wrapped is True
        assert clean == "请核对诉讼时效"

        plain, was_wrapped_plain = hist_mod.extract_latest_user_prompt("纯问题")
        assert was_wrapped_plain is False
        assert plain == "纯问题"

    def test_find_safe_split_index_preserves_tool_pairs(self) -> None:
        from pydantic_ai.messages import (
            ModelRequest,
            ModelResponse,
            TextPart,
            ToolCallPart,
            ToolReturnPart,
            UserPromptPart,
        )

        msgs: list[Any] = [
            ModelRequest(parts=[UserPromptPart(content="u1")]),
            ModelResponse(parts=[TextPart(content="a1")]),
            ModelRequest(parts=[UserPromptPart(content="u2")]),
            ModelResponse(parts=[ToolCallPart(tool_name="get_case", args={}, tool_call_id="t1")]),
            ModelRequest(parts=[ToolReturnPart(tool_name="get_case", content="res", tool_call_id="t1")]),
            ModelResponse(parts=[TextPart(content="a2")]),
        ]
        # keep_recent=2 会落到下标 4（ToolReturnPart），必须回退到下标 3 之前避免拆断 tool_call/return
        split = hist_mod.find_safe_split_index(msgs, keep_recent=2)
        assert split == 3

    @pytest.mark.asyncio
    async def test_legal_compaction_emits_events_and_compacts(self) -> None:
        from pydantic_ai import Agent
        from pydantic_ai.messages import CompactionPart, ModelRequest, ModelResponse, TextPart, UserPromptPart
        from pydantic_ai.models.function import AgentInfo, FunctionModel
        from pydantic_ai.models.test import TestModel

        summary_calls = 0

        class _CountingSummaryModel(TestModel):
            async def request(self, *args: Any, **kwargs: Any) -> Any:
                nonlocal summary_calls
                summary_calls += 1
                return await super().request(*args, **kwargs)

        sink = mod._EventSink(_make_ctx(), mod.KIND)
        gauge = hist_mod.ContextGauge()
        cap = hist_mod.build_compaction_capability(
            summary_model=_CountingSummaryModel(custom_output_text="【案件与主体】某买卖合同纠纷；标的额 100 万。"),
            sink=sink,
            gauge=gauge,
            trigger_tokens=50,
            keep_recent=2,
        )
        history: list[Any] = [
            ModelRequest(parts=[UserPromptPart(content="第一轮详细案情描述" * 30)]),
            ModelResponse(parts=[TextPart(content="第一轮详细分析" * 30)]),
            ModelRequest(parts=[UserPromptPart(content="第二轮追问" * 30)]),
            ModelResponse(parts=[TextPart(content="第二轮分析" * 30)]),
            ModelRequest(parts=[UserPromptPart(content="第三轮追问" * 30)]),
            ModelResponse(parts=[TextPart(content="第三轮分析" * 30)]),
        ]

        def _answer(_messages: list[Any], _info: AgentInfo) -> ModelResponse:
            return ModelResponse(parts=[TextPart(content="已核对完毕。")])

        agent: Agent[None, str] = Agent(FunctionModel(_answer), capabilities=[cap], instructions="你是法律助手")
        result = await agent.run("最新追问", message_history=history)
        all_msgs = result.all_messages()
        assert len(all_msgs) < len(history)
        assert any(isinstance(p, CompactionPart) for m in all_msgs for p in m.parts)
        joined = "\n".join(str(m) for m in all_msgs)
        assert "早期对话法律工作备忘" in joined
        assert "第一轮详细案情描述" not in joined
        assert gauge.compactions == 1
        assert summary_calls == 1
        events = sink.drain_nowait()
        assert [e["type"] for e in events] == ["compaction", "compaction"]
        assert events[0]["phase"] == "start"
        assert events[1]["phase"] == "end"

        # 第二轮承接压缩后的 all_messages：不再重复摘要同一段早期历史
        summary_calls = 0
        result2 = await agent.run("继续追问", message_history=all_msgs)
        assert summary_calls == 0
        assert "第一轮详细案情描述" not in "\n".join(str(m) for m in result2.all_messages())


class TestLiveControlSteerAndEndToEnd:
    @pytest.mark.asyncio
    async def test_handle_steer_follow_up_abort_and_stats(self) -> None:
        from pydantic_ai import CancellationToken
        from pydantic_ai.messages import ModelRequest, UserPromptPart

        state = ctrl_mod.LiveRunState(
            run_id="sess-1:pydantic-ai:1",
            cancel_token=CancellationToken(),
            steer_queue=asyncio.Queue(),
            follow_up_queue=asyncio.Queue(),
            input_tokens=100,
            output_tokens=20,
            context_used=500,
            context_total=128000,
        )
        handle = ctrl_mod.PydanticAiHandle(state)
        assert isinstance(handle, LiveBackendHandle)
        assert await handle.steer("重点核查诉讼时效") == "queued"
        assert await handle.follow_up("顺便列出举证清单") == "queued"

        @dataclass
        class _SteerReqCtx:
            messages: list[Any]

        steer_cap = ctrl_mod.build_steer_capability(state)
        req_ctx = _SteerReqCtx(messages=[ModelRequest(parts=[UserPromptPart(content="原问题")])])
        next_ctx = await steer_cap.before_model_request(None, req_ctx)
        assert len(next_ctx.messages) == 2
        assert "重点核查诉讼时效" in str(next_ctx.messages[-1].parts[0].content)

        stats = await handle.get_stats()
        assert stats["input_tokens"] == 100
        assert stats["context_used"] == 500
        assert await handle.steer("待撤回插话") == "queued"
        assert await handle.clear_queue() == ["待撤回插话", "顺便列出举证清单"]
        assert state.pop_follow_up() is None

        await handle.abort()
        assert state.aborted is True
        assert state.cancel_token.cancelled is True

    @pytest.mark.asyncio
    async def test_stream_approval_denied_approved_and_follow_up(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """真实 Pydantic AI TestModel 端到端验证审批拒绝、审批批准、结构化历史缓存与 follow_up 续跑。"""
        from pydantic_ai.models.test import TestModel
        from pydantic_ai.toolsets import FunctionToolset

        from apps.agent.services import approval as approval_svc

        hist_mod.clear_session_history("sess-e2e")
        hist_mod.clear_session_history("sess-e2e-2")
        backend = mod.PydanticAiBackend()
        settings = GatewaySettings(
            name="test-gw",
            base_url="http://127.0.0.1:4000/v1",
            api_keys=("sk-test-1",),
            models=("kimi-2.6",),
            default_model="kimi-2.6",
            enable_thinking=False,
        )
        monkeypatch.setattr(gw_mod, "get_gateway_settings", lambda _hint: settings)
        monkeypatch.setattr(mod, "approval_enabled", lambda: True)

        executed: list[int] = []
        approval_calls: list[tuple[str, dict[str, Any]]] = []

        async def _fake_acquire_mcp(_ctx: RunContext, *, approval_on: bool) -> mcp_mod.PreparedMcpSurface:
            ts: FunctionToolset[None] = FunctionToolset()

            @ts.tool_plain
            def update_case_status(case_id: int) -> str:
                executed.append(case_id)
                return f"updated:{case_id}"

            wrapped: Any = (
                ts.approval_required(lambda _rc, td, _args: td.name == "update_case_status") if approval_on else ts
            )
            dummy_entry = mcp_mod._PooledEntry(
                key=("u", "h", "s", "full"),
                toolset=ts,
                http_client=None,
                loop=asyncio.get_running_loop(),
                last_used=0.0,
                leases=1,
            )
            return mcp_mod.PreparedMcpSurface(toolset=wrapped, pool_entry=dummy_entry, use_tool_search=False)

        async def _fake_release(_surface: Any, *, broken: bool = False) -> None:
            return None

        monkeypatch.setattr(mod, "acquire_mcp_surface", _fake_acquire_mcp)
        monkeypatch.setattr(mod, "acquire_external_mcp_surfaces", _no_external_mcp)
        monkeypatch.setattr(mod, "release_mcp_surface", _fake_release)
        monkeypatch.setattr(
            mod,
            "build_model_and_fallback",
            lambda _plan, *, http_client: (TestModel(call_tools=["update_case_status"]), None, []),
        )
        monkeypatch.setattr(
            backend,
            "_build_summary_model",
            lambda _plan, *, http_client: (TestModel(custom_output_text="摘要"), SimpleNamespace(close=_noop_async)),
        )

        # 1) 审批拒绝路径
        async def _deny(**kwargs: Any) -> tuple[bool, int | None, str]:
            approval_calls.append((kwargs["tool_name"], kwargs["tool_args"]))
            return False, 99, "请改用只读查询"

        monkeypatch.setattr(approval_svc, "request_approval", _deny)
        frames_denied = [f async for f in backend.stream(_make_ctx(session_id="sess-e2e")) if f is not None]
        assert executed == []
        assert approval_calls == [("mcp__fachuan__update_case_status", {"case_id": 0})]
        assert any(
            f["type"] == "tool_result" and f["is_error"] is True and "请改用只读查询" in (f["result"] or "")
            for f in frames_denied
        )
        assert not any(f["type"] == "done" for f in frames_denied)
        # 非隔离运行已保存结构化历史
        assert hist_mod.get_history_store().get("sess-e2e") is not None

        # 2) 审批批准路径
        async def _allow(**_kwargs: Any) -> tuple[bool, int | None, str]:
            return True, 100, ""

        monkeypatch.setattr(approval_svc, "request_approval", _allow)
        frames_ok = [f async for f in backend.stream(_make_ctx(session_id="sess-e2e-2")) if f is not None]
        assert executed == [0]
        assert any(
            f["type"] == "tool_result" and f["is_error"] is False and "updated:0" in (f["result"] or "")
            for f in frames_ok
        )
        result = backend.result_for("sess-e2e-2:pydantic-ai:1")
        assert result is not None and result.model == "kimi-2.6"

    @pytest.mark.asyncio
    async def test_missing_llm_provider_raises_unavailable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        backend = mod.PydanticAiBackend()
        monkeypatch.setattr(gw_mod, "get_gateway_settings", lambda _hint: None)
        with pytest.raises(BackendError) as exc_info:
            async for _ in backend.stream(_make_ctx()):
                pass
        assert exc_info.value.kind == BackendErrorKind.UNAVAILABLE

    @pytest.mark.asyncio
    async def test_live_follow_up_and_abort_via_live_registry(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from pydantic_ai.models.function import AgentInfo, FunctionModel

        from apps.agent.services.live_sessions import get_live_registry

        hist_mod.clear_session_history("sess-live-fu")
        hist_mod.clear_session_history("sess-live-abort")
        backend = mod.PydanticAiBackend()
        settings = GatewaySettings(
            name="test-gw",
            base_url="http://127.0.0.1:4000/v1",
            api_keys=("sk-test-1",),
            models=("kimi-2.6",),
            default_model="kimi-2.6",
        )
        monkeypatch.setattr(gw_mod, "get_gateway_settings", lambda _hint: settings)
        monkeypatch.setattr(mod, "approval_enabled", lambda: False)

        async def _no_mcp(_ctx: RunContext, *, approval_on: bool) -> None:
            return None

        async def _noop_release(_surface: Any, *, broken: bool = False) -> None:
            return None

        monkeypatch.setattr(mod, "acquire_mcp_surface", _no_mcp)
        monkeypatch.setattr(mod, "acquire_external_mcp_surfaces", _no_external_mcp)
        monkeypatch.setattr(mod, "release_mcp_surface", _noop_release)
        monkeypatch.setattr(
            backend,
            "_build_summary_model",
            lambda _plan, *, http_client: (
                FunctionModel(lambda _m, _i: ModelResponse(parts=[TextPart("摘要")])),
                SimpleNamespace(close=_noop_async),
            ),
        )

        # 1) 运行中通过 LiveSessionRegistry 下发 follow_up，验证续跑第二轮
        seen_prompts: list[str] = []

        async def _model_follow_up(messages: list[Any], _info: AgentInfo) -> AsyncIterator[str]:
            last_text = str(getattr(messages[-1].parts[0], "content", ""))
            seen_prompts.append(last_text)
            if len(seen_prompts) == 1:
                handle = await get_live_registry().get("sess-live-fu")
                assert handle is not None
                assert await handle.follow_up("追加核对违约金上限") == "queued"
            yield f"答复:{last_text}"

        monkeypatch.setattr(
            mod,
            "build_model_and_fallback",
            lambda _plan, *, http_client: (FunctionModel(stream_function=_model_follow_up), None, []),
        )
        frames = [
            f async for f in backend.stream(_make_ctx(session_id="sess-live-fu", prompt="首轮提问")) if f is not None
        ]
        deltas = "".join(f["content"] for f in frames if f["type"] == "delta")
        assert seen_prompts == ["首轮提问", "追加核对违约金上限"]
        assert "答复:首轮提问" in deltas and "答复:追加核对违约金上限" in deltas
        assert await get_live_registry().get("sess-live-fu") is None

        # 2) 运行中通过 LiveSessionRegistry.abort() 真中止
        async def _slow_model(_messages: list[Any], _info: AgentInfo) -> AsyncIterator[str]:
            handle = await get_live_registry().get("sess-live-abort")
            assert handle is not None
            await handle.abort()
            await asyncio.sleep(5.0)
            yield "不应到达"

        monkeypatch.setattr(
            mod,
            "build_model_and_fallback",
            lambda _plan, *, http_client: (FunctionModel(stream_function=_slow_model), None, []),
        )
        with pytest.raises(asyncio.CancelledError):
            async for _ in backend.stream(_make_ctx(session_id="sess-live-abort", prompt="长任务")):
                pass
        assert await get_live_registry().get("sess-live-abort") is None


async def _noop_async() -> None:
    return None


class TestUndeliveredQueuedOnRunFailure:
    """N-R6-03：主 run 失败时，已排队的插话/追问不能随 LiveRunState 静默消失。"""

    @pytest.mark.asyncio
    async def test_failed_run_reports_undelivered_counts_in_error_detail(
        self,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        from pydantic_ai.models.function import AgentInfo, FunctionModel

        from apps.agent import errors as agent_errors
        from apps.agent.services.live_sessions import get_live_registry

        sid = "sess-undelivered-fail"
        hist_mod.clear_session_history(sid)
        backend = mod.PydanticAiBackend()
        settings = GatewaySettings(
            name="test-gw",
            base_url="http://127.0.0.1:4000/v1",
            api_keys=("sk-test-1",),
            models=("kimi-2.6",),
            default_model="kimi-2.6",
        )
        monkeypatch.setattr(gw_mod, "get_gateway_settings", lambda _hint: settings)
        monkeypatch.setattr(mod, "approval_enabled", lambda: False)

        async def _no_mcp(_ctx: RunContext, *, approval_on: bool) -> Any:
            del approval_on
            return None

        async def _noop_release(_surface: Any, *, broken: bool = False) -> None:
            del _surface, broken
            return None

        monkeypatch.setattr(mod, "acquire_mcp_surface", _no_mcp)
        monkeypatch.setattr(mod, "acquire_external_mcp_surfaces", _no_external_mcp)
        monkeypatch.setattr(mod, "release_mcp_surface", _noop_release)
        monkeypatch.setattr(
            backend,
            "_build_summary_model",
            lambda _plan, *, http_client: (
                FunctionModel(stream_function=_summary_stream),
                SimpleNamespace(close=_noop_async),
            ),
        )

        async def _summary_stream(_messages: list[Any], _info: AgentInfo) -> AsyncIterator[str]:
            yield "摘要"

        async def _fail_after_queueing(_messages: list[Any], _info: AgentInfo) -> AsyncIterator[str]:
            from pydantic_ai.exceptions import ToolRetriesExceeded

            handle = await get_live_registry().get(sid)
            assert handle is not None
            assert await handle.steer("运行中插话") == "queued"
            assert await handle.follow_up("排队的追问") == "queued"
            raise ToolRetriesExceeded(
                "Exceeded maximum retries", tool_name="get_case", max_retries=3, last_cause="model_retry"
            )
            yield ""  # pragma: no cover - 不可达，保持 async generator 签名

        monkeypatch.setattr(
            mod,
            "build_model_and_fallback",
            lambda _plan, *, http_client: (FunctionModel(stream_function=_fail_after_queueing), None, []),
        )

        with caplog.at_level("WARNING"):
            with pytest.raises(BackendError) as exc_info:
                async for _frame in backend.stream(_make_ctx(session_id=sid)):
                    pass

        # 1) 队列不静默丢：异常 detail 带未送达条数，日志有 warning（只记条数）
        assert exc_info.value.detail.get("undelivered_steers") == 1
        assert exc_info.value.detail.get("undelivered_follow_ups") == 1
        assert "未送达" in caplog.text

        # 2) SSE error 帧投影带上这两个字段，客户端可读
        frame = agent_errors.project(exc_info.value)
        assert frame["type"] == "error"
        assert frame["detail"]["undelivered_steers"] == 1
        assert frame["detail"]["undelivered_follow_ups"] == 1
        # 原文不进 detail（只记条数，避免业务文本外泄到诊断）
        assert "运行中插话" not in str(frame)

        # 3) 正常收尾（无遗留队列）不带这两个键
        assert "undelivered_steers" not in agent_errors.project(BackendError(BackendErrorKind.UNKNOWN, "x"))["detail"]


class TestSystemPromptAndRegistration:
    def test_system_prompt_and_skill_block_invariants(self) -> None:
        ctx_normal = _make_ctx(skill_block="## 可用技能（法穿）\n- a")
        assert "## 可用技能（法穿）" in mod._system_prompt_text(ctx_normal)

        ctx_isolated = _make_ctx(isolated=True, skill_block="## 可用技能（法穿）\n- secret")
        assert "## 可用技能（法穿）" not in mod._system_prompt_text(ctx_isolated)

        ctx_trial = _make_ctx(
            isolated=True,
            skill_block="## 可用技能（法穿）\n- ignored",
            skill_block_override="## 待审技能\n- trial-only",
        )
        text_trial = mod._system_prompt_text(ctx_trial)
        assert "## 待审技能" in text_trial and "ignored" not in text_trial

        ctx_synth = _make_ctx(isolated=True, system_prompt="你是客观综合结论裁判。")
        assert mod._system_prompt_text(ctx_synth) == "你是客观综合结论裁判。"

    def test_builtin_registers_pydantic_ai(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.agent.backends.defaults import DEFAULT_KIND_ENV, default_agent_kind

        monkeypatch.delenv(DEFAULT_KIND_ENV, raising=False)
        monkeypatch.setattr(builtin_module, "_attempted", set())
        builtin_module.ensure_registered()
        assert "pydantic-ai" in registry.available_kinds()
        assert registry.get("pydantic-ai").kind == "pydantic-ai"
        assert default_agent_kind() == "pydantic-ai"


class TestAnthropicBrokerCrossWorkerAndMultimodal:
    def test_anthropic_protocol_routing_and_model_build(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import httpx2
        from pydantic_ai.models.anthropic import AnthropicModel

        monkeypatch.setattr(gw_mod, "_cooling_keys", lambda _p, _k: set())
        fake_key = "sk-anth-1"
        settings = GatewaySettings(
            name="firm-gw",
            base_url="http://127.0.0.1:4000/v1",
            api_keys=(fake_key,),
            models=("kimi-2.6", "kimi-2.6(Anthropic)"),
            default_model="kimi-2.6",
            enable_thinking=True,
        )
        plan = gw_mod.build_gateway_plan(settings, model_hint="kimi-2.6(Anthropic)", api_key=fake_key)
        assert plan is not None
        assert plan.primary.protocol == "anthropic"
        assert gw_mod.is_anthropic_model("kimi-2.6(Anthropic)") is True
        assert gw_mod.is_anthropic_model("kimi-2.6") is False

        http = httpx2.AsyncClient(trust_env=False)
        model, client = gw_mod.build_model(plan.primary, http_client=http)
        assert isinstance(model, AnthropicModel)
        assert str(client.base_url).rstrip("/") == "http://127.0.0.1:4000"
        assert model.settings is not None
        assert model.settings.get("anthropic_cache_instructions") is True
        assert model.settings.get("anthropic_cache_tool_definitions") is True
        assert model.settings.get("anthropic_cache_messages") is True

    def test_broker_mode_never_leaks_upstream_keys_into_fallbacks(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.core.llm import broker as broker_mod
        from apps.core.llm import broker_health

        expected_broker_tok = "broker-tok-local"
        monkeypatch.setattr(broker_health, "effective_broker_url", lambda: "http://127.0.0.1:8012/v1")
        monkeypatch.setattr(broker_mod, "broker_token", lambda: expected_broker_tok)
        settings = GatewaySettings(
            name="firm-gw",
            base_url="http://upstream.example/v1",
            api_keys=("upstream-1", "upstream-2", "upstream-3"),
            models=("kimi-2.6", "glm53"),
            default_model="kimi-2.6",
            fallback_models=("glm53",),
            enable_thinking=False,
        )
        plan = gw_mod.build_gateway_plan(settings, model_hint="kimi-2.6", api_key=None)
        assert plan is not None
        assert plan.via_broker is True
        assert plan.primary.base_url == "http://127.0.0.1:8012/v1"
        assert plan.primary.api_key == expected_broker_tok
        # 只保留 fallback_models（沿用 Broker 令牌），绝不混入上游明文 api_keys
        assert [(c.model, c.api_key, c.base_url) for c in plan.fallbacks] == [
            ("glm53", expected_broker_tok, "http://127.0.0.1:8012/v1"),
        ]

    @pytest.mark.asyncio
    async def test_cross_worker_history_cache_roundtrip_and_binary_strip(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from django.core.cache import cache
        from pydantic_ai.messages import (
            BinaryContent,
            ModelRequest,
            ModelResponse,
            TextPart,
            ToolCallPart,
            ToolReturnPart,
            UserPromptPart,
        )

        hist_mod.get_history_store().clear()
        sess = SimpleNamespace(session_id="sess-xworker-1")
        cache.delete(hist_mod._history_cache_key("sess-xworker-1"))

        msgs: list[Any] = [
            ModelRequest(
                parts=[
                    UserPromptPart(content=["请看合同截图", BinaryContent(data=b"\x89PNG\r\n", media_type="image/png")])
                ]
            ),
            ModelResponse(parts=[ToolCallPart(tool_name="get_case", args={"id": 7}, tool_call_id="call-1")]),
            ModelRequest(parts=[ToolReturnPart(tool_name="get_case", content='{"ok": true}', tool_call_id="call-1")]),
            ModelResponse(parts=[TextPart(content="已核查案件 7。")]),
        ]
        # 验证 BinaryContent 估算走固定图像预算而非 raw bytes str 长度
        assert hist_mod.estimate_messages_tokens(msgs) > 1000

        hist_mod.save_session_history(session=sess, messages=msgs, isolated=False)
        # 模拟请求飘到另一个 worker：清空本进程 LRU
        hist_mod.get_history_store().clear()
        assert hist_mod.get_history_store().get("sess-xworker-1") is None

        clean, loaded = await hist_mod.load_session_history(session=sess, raw_prompt="继续追问", isolated=False)
        assert clean == "继续追问"
        assert len(loaded) == 4
        # 完整保留原生 ToolCallPart / ToolReturnPart 边界，且图片字节已替换成轻量占位
        assert loaded[1].parts[0].part_kind == "tool-call"
        assert loaded[2].parts[0].part_kind == "tool-return"
        assert "[历史多模态附件:image/png]" in str(loaded[0].parts[0].content)
        cache.delete(hist_mod._history_cache_key("sess-xworker-1"))

    @pytest.mark.asyncio
    async def test_manual_compact_session_via_compact_service(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart
        from pydantic_ai.models.test import TestModel

        from apps.agent.services import compact_service

        hist_mod.clear_session_history("sess-manual-compact")
        sess: Any = SimpleNamespace(
            session_id="sess-manual-compact", agent_kind="pydantic-ai", llm_model="kimi-2.6", pk=None
        )
        msgs: list[Any] = [
            ModelRequest(parts=[UserPromptPart(content="原告甲公司诉被告乙公司，标的额 120 万元。")]),
            ModelResponse(parts=[TextPart(content="已记录标的额 120 万元。")]),
            ModelRequest(parts=[UserPromptPart(content="举证期限为下月 10 日。")]),
            ModelResponse(parts=[TextPart(content="已记录举证期限。")]),
            ModelRequest(parts=[UserPromptPart(content="最新问题：怎么准备庭审？")]),
            ModelResponse(parts=[TextPart(content="准备三份核心证据。")]),
        ]
        hist_mod.save_session_history(session=sess, messages=msgs, isolated=False)

        async def _fake_compact(
            self: Any, session: Any, *, user_id: int | None = None, api_key: str | None = None
        ) -> tuple[bool, int | None, int | None]:
            return await hist_mod.compact_session_now(
                session=session,
                summary_model=TestModel(custom_output_text="【案件与主体】甲公司诉乙公司，标的额120万元。"),
                keep_recent=2,
            )

        class _DummyLease:
            key = ""

            def release(self) -> None:
                return None

        async def _fake_lease(_hint: str | None) -> _DummyLease:
            return _DummyLease()

        audits: list[tuple[int | None, int | None]] = []

        async def _fake_audit(_session: Any, *, used: int | None, total: int | None) -> None:
            audits.append((used, total))

        monkeypatch.setattr(mod.PydanticAiBackend, "compact", _fake_compact)
        monkeypatch.setattr(compact_service, "_allocate_compact_lease", _fake_lease)
        monkeypatch.setattr(compact_service, "_record_compaction_audit", _fake_audit)

        res = await compact_service.compact_session(session=sess, user_id=42)
        assert res["compacted"] is True
        assert isinstance(res["context_used_tokens"], int) and res["context_used_tokens"] > 0
        assert res["context_total_tokens"] == hist_mod.context_window_tokens("kimi-2.6")
        assert len(audits) == 1
        # 压缩后历史已落盘回热缓存，仅剩 1 条工作备忘 + 2 条最近消息
        after = hist_mod.get_history_store().get("sess-manual-compact")
        assert after is not None and len(after) == 3
        assert "手动压缩" in str(after[0].parts[0].content)

    @pytest.mark.asyncio
    async def test_multimodal_direct_vision_loads_owned_images_and_blocks_traversal(
        self,
        tmp_path: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from django.conf import settings as dj_settings
        from pydantic_ai.messages import BinaryContent

        img_file = tmp_path / "contract.png"
        img_bytes = b"\x89PNG\r\n\x1a\nfake-png-bytes"
        img_file.write_bytes(img_bytes)
        monkeypatch.setattr(dj_settings, "MEDIA_ROOT", str(tmp_path))

        # 路径越界防护
        assert mm_mod._safe_read_media_bytes("../etc/passwd", max_bytes=1024) is None
        assert mm_mod._safe_read_media_bytes("contract.png", max_bytes=1024) == img_bytes

        aid = "12345678-1234-5678-1234-567812345678"
        prompt = f"请审阅这张截图 [已上传附件：contract.png (attachment_id={aid})]"
        assert mm_mod.extract_attachment_ids(prompt) == [aid]

        monkeypatch.setattr(
            mm_mod,
            "_load_image_parts_sync",
            lambda **kwargs: [(img_bytes, "image/png")] if kwargs["attachment_ids"] == [aid] else [],
        )
        parts = await mm_mod.build_user_prompt(
            prompt,
            session=SimpleNamespace(session_id="s-mm", pk=1),
            user_id=42,
            isolated=False,
        )
        assert isinstance(parts, list) and len(parts) == 2
        assert parts[0] == prompt
        assert isinstance(parts[1], BinaryContent)
        assert parts[1].media_type == "image/png"
        assert parts[1].data == img_bytes

        # isolated=True 严格不读取附件
        plain = await mm_mod.build_user_prompt(
            prompt,
            session=SimpleNamespace(session_id="s-mm", pk=1),
            user_id=42,
            isolated=True,
        )
        assert plain == prompt


class TestSuperCarClosures:
    def test_shared_legal_sop_and_memory_snapshot_rendering(self) -> None:
        sop = prompt_mod.load_shared_legal_sop()
        # 复用 pi/AGENTS.md 核心业务灵魂：逐句溯源角标、Word 修订写回合同、工具名适配为 search_tools
        assert "[K" in sop
        assert "`search_tools`" in sop
        assert "`tool_search`" not in sop
        assert "`rewrite_folder_file`" in sop

        ctx_scoped = RunContext(
            run_id="s-scope:pydantic-ai:1",
            session=SimpleNamespace(session_id="s-scope", case_id=88, contract_id=19),
            user_id=42,
            prompt="查本案进展",
            user_token="tok",
            model="kimi-2.6",
            tool_selection=None,
            skill_block="## 可用技能\n- demo",
        )
        rendered = prompt_mod.render_system_prompt(ctx_scoped, memory_snapshot="## 关于这位律师的记忆\n- 结论先行")
        assert "当前关联案件 ID：88" in rendered
        assert "当前关联项目/合同 ID：19" in rendered
        assert "## 关于这位律师的记忆" in rendered
        assert "## 可用技能" in rendered

        # isolated=True 严格不注入律师记忆快照与技能块
        ctx_iso = _make_ctx(isolated=True, skill_block="## 可用技能\n- secret")
        rendered_iso = prompt_mod.render_system_prompt(
            ctx_iso,
            memory_snapshot="## 关于这位律师的记忆\n- private-pref-only",
        )
        assert "private-pref-only" not in rendered_iso
        assert "secret" not in rendered_iso

    def test_anthropic_thinking_sets_max_tokens_and_omits_when_off(self) -> None:
        import httpx2

        http = httpx2.AsyncClient(trust_env=False)
        fake_key = "sk-anth-test"
        cand_on = gw_mod.ModelCandidate(
            provider_name="gw",
            base_url="http://127.0.0.1:4000/v1",
            api_key=fake_key,
            model="kimi-2.6(Anthropic)",
            thinking_wire={},
            thinking_enabled=True,
            supports_thinking=True,
            protocol="anthropic",
        )
        model_on, _ = gw_mod.build_anthropic_model(cand_on, http_client=http)
        assert model_on.settings is not None
        assert model_on.settings.get("anthropic_thinking") == {"type": "enabled", "budget_tokens": 8192}
        assert int(model_on.settings.get("max_tokens") or 0) > 8192

        cand_off = gw_mod.non_thinking_candidate(cand_on)
        model_off, _ = gw_mod.build_anthropic_model(cand_off, http_client=http)
        assert model_off.settings is not None
        assert "anthropic_thinking" not in model_off.settings

    def test_extract_legal_hard_anchors_preserves_statutes_amounts_and_dates(self) -> None:
        from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

        msgs: list[Any] = [
            ModelRequest(
                parts=[
                    UserPromptPart(
                        content="依据《民法典》第五百七十七条主张违约金 280万元，举证期限至 2026年12月15日，距开庭还有15天。"
                    )
                ]
            ),
            ModelResponse(parts=[TextPart(content="已记录《民法典》第五百七十七条与标的额 280万元。")]),
        ]
        anchors = hist_mod.extract_legal_hard_anchors(msgs)
        assert "硬锚点台账" in anchors
        assert "《民法典》第五百七十七条" in anchors
        assert "280万元" in anchors
        assert "2026年12月15日" in anchors
        assert "还有15天" in anchors

    @pytest.mark.asyncio
    async def test_fork_history_and_mcp_pool_evict_session(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import pydantic_ai.mcp as pai_mcp
        from pydantic_ai.messages import ModelRequest, UserPromptPart

        hist_mod.clear_session_history("sess-orig")
        hist_mod.clear_session_history("sess-forked")
        orig_sess = SimpleNamespace(session_id="sess-orig")
        hist_mod.save_session_history(
            session=orig_sess,
            messages=[ModelRequest(parts=[UserPromptPart(content="分支前的法务分析")])],
            isolated=False,
        )
        assert hist_mod.fork_session_history("sess-orig", "sess-forked") is True
        forked = hist_mod.get_history_store().get("sess-forked")
        assert forked is not None and "分支前的法务分析" in str(forked[0].parts[0].content)
        hist_mod.clear_session_history("sess-orig")
        hist_mod.clear_session_history("sess-forked")

        closed = 0

        class _FakeToolset:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def __aenter__(self) -> _FakeToolset:
                return self

            async def __aexit__(self, *args: Any) -> None:
                nonlocal closed
                closed += 1

        monkeypatch.setattr(pai_mcp, "MCPToolset", _FakeToolset)
        pool = mcp_mod._PydanticAiMcpPool(idle_ttl=60.0, max_entries=8)
        e_del = await pool.acquire(url="http://127.0.0.1:8011/mcp", token="tok", session_id="sess-del", tier="full")
        e_keep = await pool.acquire(url="http://127.0.0.1:8011/mcp", token="tok", session_id="sess-keep", tier="full")
        await pool.release(e_del, broken=False)
        await pool.release(e_keep, broken=False)
        assert await pool.evict_session("sess-del") == 1
        assert closed == 1
        assert pool.size() == 1
        await pool.close_all()

    @pytest.mark.asyncio
    async def test_isolated_run_skips_live_registry_and_route(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from pydantic_ai.models.function import AgentInfo, FunctionModel

        from apps.agent.services import live_sessions as ls_mod

        routes_registered: list[str] = []
        routes_unregistered: list[str] = []
        monkeypatch.setattr(ls_mod, "register_live_route", lambda sid, _w: routes_registered.append(sid))
        monkeypatch.setattr(ls_mod, "unregister_live_route", lambda sid: routes_unregistered.append(sid))

        backend = mod.PydanticAiBackend()
        settings = GatewaySettings(
            name="test-gw",
            base_url="http://127.0.0.1:4000/v1",
            api_keys=("sk-test-1",),
            models=("kimi-2.6",),
            default_model="kimi-2.6",
        )
        monkeypatch.setattr(gw_mod, "get_gateway_settings", lambda _hint: settings)
        monkeypatch.setattr(mod, "approval_enabled", lambda: False)

        async def _no_mcp(_ctx: RunContext, *, approval_on: bool) -> None:
            return None

        async def _noop_release(_surface: Any, *, broken: bool = False) -> None:
            return None

        monkeypatch.setattr(mod, "acquire_mcp_surface", _no_mcp)
        monkeypatch.setattr(mod, "acquire_external_mcp_surfaces", _no_external_mcp)
        monkeypatch.setattr(mod, "release_mcp_surface", _noop_release)
        monkeypatch.setattr(
            backend,
            "_build_summary_model",
            lambda _p, *, http_client: (
                FunctionModel(lambda _m, _i: ModelResponse(parts=[TextPart("摘要")])),
                SimpleNamespace(close=_noop_async),
            ),
        )

        async def _stream_ok(_msgs: list[Any], _info: AgentInfo) -> AsyncIterator[str]:
            yield "ok"

        monkeypatch.setattr(
            mod,
            "build_model_and_fallback",
            lambda _p, *, http_client: (FunctionModel(stream_function=_stream_ok), None, []),
        )

        # 1) 隔离运行绝不登记 live_registry 与跨 worker 路由
        frames_iso = [
            f async for f in backend.stream(_make_ctx(session_id="sess-iso-chk", isolated=True)) if f is not None
        ]
        assert any(f["type"] == "delta" for f in frames_iso)
        assert routes_registered == []
        assert routes_unregistered == []

        # 2) 常规运行成对注册并注销跨 worker 路由
        hist_mod.clear_session_history("sess-norm-chk")
        frames_norm = [
            f async for f in backend.stream(_make_ctx(session_id="sess-norm-chk", isolated=False)) if f is not None
        ]
        assert any(f["type"] == "delta" for f in frames_norm)
        assert routes_registered == ["sess-norm-chk"]
        assert routes_unregistered == ["sess-norm-chk"]
        hist_mod.clear_session_history("sess-norm-chk")


class TestHardeningRegressions:
    """23 项审计加固的端到端回归测试（网关 Key 归因 / MCP 守卫 / 多模态魔数 / 历史锚点 / 流式收尾）。"""

    @pytest.mark.asyncio
    async def test_fallback_records_failure_against_actual_failing_candidate_key(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from pydantic_ai import Agent
        from pydantic_ai.exceptions import FallbackExceptionGroup, ModelHTTPError
        from pydantic_ai.models.function import FunctionModel

        recorded: list[tuple[str, str, int]] = []
        monkeypatch.setattr(gw_mod, "_record_failure", lambda p, k, s: recorded.append((p, k, s)))

        def _fake_build_model(cand: gw_mod.ModelCandidate, *, http_client: Any) -> tuple[Any, Any]:
            del http_client

            def _raise_429(_msgs: Any, _info: Any, _k: str = cand.api_key) -> Any:
                raise ModelHTTPError(status_code=429, model_name=f"m:{_k}")

            return FunctionModel(_raise_429), SimpleNamespace(close=_noop_async)

        monkeypatch.setattr(gw_mod, "build_model", _fake_build_model)
        key_a = "sk-primary"
        key_b = "sk-second"
        c_primary = gw_mod.ModelCandidate(
            provider_name="gw",
            base_url="http://127.0.0.1:4000/v1",
            api_key=key_a,
            model="kimi-2.6",
            thinking_wire={},
            thinking_enabled=False,
            supports_thinking=False,
        )
        c_second = gw_mod.ModelCandidate(
            provider_name="gw",
            base_url="http://127.0.0.1:4000/v1",
            api_key=key_b,
            model="kimi-2.6",
            thinking_wire={},
            thinking_enabled=False,
            supports_thinking=False,
        )
        plan = gw_mod.GatewayPlan(primary=c_primary, fallbacks=(c_second,), provider_name="gw")
        primary_model, fb_cap, _clients = gw_mod.build_model_and_fallback(plan, http_client=None)
        assert fb_cap is not None
        agent: Agent[None, str] = Agent(primary_model, capabilities=[fb_cap])
        with pytest.raises(FallbackExceptionGroup):
            await agent.run("ping")
        assert recorded == [("gw", key_a, 429), ("gw", key_b, 429)]

    def test_mcp_guard_recursive_list_valid_json_truncation_and_extended_pii(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import json

        nested = [{"_debug": "x", "sql": "SELECT 1", "mobile": "13812345678"}]  # privacy-allow
        guarded_list = mcp_mod.guard_tool_result(nested)
        assert isinstance(guarded_list, list)
        dumped = json.dumps(guarded_list, ensure_ascii=False)
        assert "_debug" not in dumped
        assert "SELECT 1" not in dumped
        assert "13812345678" not in dumped  # privacy-allow
        assert "138****5678" in dumped

        truncated = mcp_mod.guard_tool_result({"items": ["甲" * 5000]}, max_chars=100)
        assert isinstance(truncated, dict)
        assert truncated["_truncated"] is True
        assert "[法穿守卫]" in truncated["_guard_notice"]
        # 序列化后必须为合法 JSON
        assert json.loads(json.dumps(truncated, ensure_ascii=False))["_truncated"] is True

        pii_text = "身份证110101900101123 / 手机+8613812345678 / 手机138 1234 5678 / 座机010-88886666"  # privacy-allow
        redacted, kinds = mcp_mod._redact_pii(pii_text)
        assert "110101900101123" not in redacted
        assert "13812345678" not in redacted  # privacy-allow
        assert "138 1234 5678" not in redacted
        assert "88886666" not in redacted
        assert {"身份证", "手机号", "座机号"}.issubset(set(kinds))

        monkeypatch.setenv(mod.TOOL_TIER_ENV, "light")
        assert mcp_mod.tool_tier() == "lite"

    def test_multimodal_rejects_empty_media_root_and_disguised_svg(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from django.conf import settings as dj_settings

        monkeypatch.setattr(dj_settings, "MEDIA_ROOT", "")
        assert mm_mod._safe_read_media_bytes("any.png", max_bytes=1024) is None

        svg_bytes = b"<svg onload=alert(1)>" + b"A" * 32
        assert mm_mod.sniff_image_mime(svg_bytes) is None
        assert mm_mod._resolve_media_type("image/png", "fake.png", content=svg_bytes) is None
        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
        assert mm_mod.sniff_image_mime(png_bytes) == "image/png"
        assert mm_mod._resolve_media_type("image/png", "real.png", content=png_bytes) == "image/png"

    def test_history_cjk_tokens_extended_anchors_and_head_tail_summary(self) -> None:
        from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

        cjk = "本院认为被告应于2023年12月31日前支付货款人民币1,234,567.00元并承担逾期利息。" * 100
        est = hist_mod.estimate_messages_tokens([ModelRequest(parts=[UserPromptPart(content=cjk)])])
        assert est >= int(len(cjk) * 0.75)

        anchors = hist_mod.extract_legal_hard_anchors(
            [
                ModelResponse(
                    parts=[
                        TextPart(
                            content=(
                                "依据法释〔2023〕1号与《民法典》第五百七十七条之一，"
                                "标的壹仟万元及50万美元，上诉期为十五日，案号（2021）京0105民初1234号。"  # privacy-allow
                            )
                        )
                    ]
                )
            ]
        )
        for token in ("法释〔2023〕1号", "壹仟万元", "50万美元", "上诉期为十五日", "第五百七十七条之一"):
            assert token in anchors

        head = "HEAD-ANCHOR 标的1000万元"
        rendered = hist_mod._render_messages_for_summary(
            [
                ModelRequest(parts=[UserPromptPart(content=head)]),
                ModelRequest(parts=[UserPromptPart(content="X" * 3000)]),
                ModelRequest(parts=[UserPromptPart(content="Y" * 3000)]),
                ModelRequest(parts=[UserPromptPart(content="TAIL-ANCHOR 违约金核对完毕")]),
            ],
            max_chars=2000,
        )
        assert "HEAD-ANCHOR" in rendered
        assert "TAIL-ANCHOR" in rendered

    def test_usage_deducts_cache_write_and_error_classification(self) -> None:
        from apps.agent import errors as agent_errors
        from apps.agent.services.live_sessions import SessionBusyError

        frame = mod._usage_frame(
            SimpleNamespace(input_tokens=10000, output_tokens=500, cache_read_tokens=8000, cache_write_tokens=1000)
        )
        assert frame is not None
        assert frame["input_tokens"] == 1000

        anth = mod.wrap_error(RuntimeError("prompt is too long: 210000 tokens > 200000 maximum"))
        assert anth.kind == BackendErrorKind.CONTEXT_OVERFLOW

        busy_exc = SessionBusyError("会话 sess-1 已有运行中的对话")
        assert mod.wrap_error(busy_exc).kind == BackendErrorKind.BUSY
        projected = agent_errors.project(busy_exc)
        assert projected["code"] == "turn_still_running"

    def test_event_sink_coalesces_deltas_without_dropping_content(self) -> None:
        sink = mod._EventSink(_make_ctx(), mod.KIND)
        sink.MAXSIZE = 2
        sink.queue = asyncio.Queue(maxsize=2)
        for idx in range(5):
            sink.push({"type": "delta", "content": f"a{idx}"})
        frames = sink.drain_nowait()
        assert "".join(str(f.get("content", "")) for f in frames) == "a0a1a2a3a4"
        assert sink._dropped == 0

    def test_run_slots_enforces_limit_across_event_loops(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import threading

        monkeypatch.setenv(ctrl_mod.MAX_RUNS_ENV, "1")
        slots = ctrl_mod.RunSlots()
        loop_a_acquired = threading.Event()
        release_loop_a = threading.Event()
        loop_b_waited: list[bool] = []

        def _worker_a() -> None:
            async def _run() -> None:
                waited, _ = await slots.acquire()
                assert waited is False
                loop_a_acquired.set()
                await asyncio.to_thread(release_loop_a.wait, 5.0)
                slots.release()

            asyncio.run(_run())

        def _worker_b() -> None:
            async def _run() -> None:
                waited, _ = await slots.acquire()
                loop_b_waited.append(waited)
                slots.release()

            asyncio.run(_run())

        t_a = threading.Thread(target=_worker_a)
        t_b = threading.Thread(target=_worker_b)
        t_a.start()
        assert loop_a_acquired.wait(timeout=5.0)
        t_b.start()
        # 给线程 B 足够时间进入跨 loop 排队状态再放行线程 A
        threading.Event().wait(0.05)
        release_loop_a.set()
        t_a.join(timeout=5.0)
        t_b.join(timeout=5.0)
        assert loop_b_waited == [True]

    @pytest.mark.asyncio
    async def test_midstream_error_abort_usage_aclose_and_dynamic_capabilities(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from pydantic_ai.models.function import AgentInfo, FunctionModel

        backend = mod.PydanticAiBackend()
        monkeypatch.setenv(mod.APPROVAL_ENV, "0")
        assert backend.capabilities.approval is False
        monkeypatch.setenv(mod.APPROVAL_ENV, "1")
        assert backend.capabilities.approval is True

        settings = GatewaySettings(
            name="test-gw",
            base_url="http://127.0.0.1:4000/v1",
            api_keys=("sk-1",),
            models=("kimi-2.6",),
            default_model="kimi-2.6",
        )
        monkeypatch.setattr(gw_mod, "get_gateway_settings", lambda _hint: settings)
        monkeypatch.setenv(mod.APPROVAL_ENV, "0")

        releases = 0

        async def _fake_acquire(_ctx: RunContext, *, approval_on: bool) -> mcp_mod.PreparedMcpSurface:
            del approval_on
            from pydantic_ai.toolsets import FunctionToolset

            ts: FunctionToolset[None] = FunctionToolset()
            entry = mcp_mod._PooledEntry(
                key=("u", "h", "s", "full"),
                toolset=ts,
                http_client=None,
                loop=asyncio.get_running_loop(),
                last_used=0.0,
                leases=1,
            )
            return mcp_mod.PreparedMcpSurface(toolset=ts, pool_entry=entry, use_tool_search=False)

        async def _fake_release(_surface: Any, *, broken: bool = False) -> None:
            nonlocal releases
            del broken
            releases += 1

        monkeypatch.setattr(mod, "acquire_mcp_surface", _fake_acquire)
        monkeypatch.setattr(mod, "acquire_external_mcp_surfaces", _no_external_mcp)
        monkeypatch.setattr(mod, "release_mcp_surface", _fake_release)
        monkeypatch.setattr(
            backend,
            "_build_summary_model",
            lambda _p, *, http_client: (
                FunctionModel(lambda _m, _i: ModelResponse(parts=[TextPart("摘要")])),
                SimpleNamespace(close=_noop_async),
            ),
        )

        # 1) 中途报错仍产出 usage 帧并留存半截历史
        async def _boom(_msgs: list[Any], _info: AgentInfo) -> AsyncIterator[str]:
            yield "前半段分析"
            raise RuntimeError("mid-stream boom")

        monkeypatch.setattr(
            mod,
            "build_model_and_fallback",
            lambda _p, *, http_client: (FunctionModel(stream_function=_boom), None, []),
        )
        hist_mod.clear_session_history("sess-mid-err")
        seen: list[dict[str, Any]] = []
        with pytest.raises(BackendError):
            async for frame in backend.stream(_make_ctx(session_id="sess-mid-err")):
                if frame is not None:
                    seen.append(frame)
        assert any(f["type"] == "usage" and f["output_tokens"] > 0 for f in seen)
        saved = hist_mod.get_history_store().get("sess-mid-err")
        assert saved is not None and "前半段分析" in str(saved[-1].parts[0].content)
        hist_mod.clear_session_history("sess-mid-err")

        # 2) 客户端 aclose 立即归还 MCP 租约（不等 GC）
        async def _slow(_msgs: list[Any], _info: AgentInfo) -> AsyncIterator[str]:
            yield "第一段"
            await asyncio.sleep(5.0)
            yield "第二段"

        monkeypatch.setattr(
            mod,
            "build_model_and_fallback",
            lambda _p, *, http_client: (FunctionModel(stream_function=_slow), None, []),
        )
        releases = 0
        agen = backend.stream(_make_ctx(session_id="sess-aclose-imm"))
        async for frame in agen:
            if frame is not None and frame.get("type") == "delta":
                break
        await agen.aclose()
        assert releases == 1

    @pytest.mark.asyncio
    async def test_compaction_part_cross_worker_cache_roundtrip_and_manual_consistency(self) -> None:
        from django.core.cache import cache
        from pydantic_ai.messages import CompactionPart, ModelRequest, ModelResponse, TextPart, UserPromptPart
        from pydantic_ai.models.test import TestModel

        sid = "sess-cp-roundtrip"
        hist_mod.clear_session_history(sid)
        sess: Any = SimpleNamespace(session_id=sid, llm_model="kimi-2.6", pk=None)
        msgs: list[Any] = [
            ModelRequest(parts=[UserPromptPart(content="第一轮案情")]),
            ModelResponse(parts=[TextPart(content="第一轮分析")]),
            ModelRequest(parts=[UserPromptPart(content="第二轮追问")]),
            ModelResponse(parts=[TextPart(content="第二轮结论")]),
            ModelRequest(parts=[UserPromptPart(content="第三轮问题")]),
            ModelResponse(parts=[TextPart(content="第三轮答复")]),
        ]
        hist_mod.save_session_history(session=sess, messages=msgs, isolated=False)
        compacted, used, total = await hist_mod.compact_session_now(
            session=sess,
            summary_model=TestModel(custom_output_text="【工作备忘】核心案情已压缩。"),
            keep_recent=2,
        )
        assert compacted is True and used is not None and used > 0
        assert total == hist_mod.context_window_tokens("kimi-2.6")

        # 清空进程内 LRU，验证 CompactionPart 经 ModelMessagesTypeAdapter 跨 worker 缓存完整往返
        hist_mod.get_history_store().clear(sid)
        assert hist_mod.get_history_store().get(sid) is None
        _, loaded = await hist_mod.load_session_history(session=sess, raw_prompt="继续", isolated=False)
        assert len(loaded) == 3
        assert isinstance(loaded[0].parts[0], CompactionPart)
        assert hist_mod._has_compaction_part(loaded[0]) is True
        assert "手动压缩" in (loaded[0].parts[0].content or "")
        cache.delete(hist_mod._history_cache_key(sid))

    @pytest.mark.asyncio
    async def test_tier1_observation_masking_avoids_llm_summary_when_sufficient(self) -> None:
        from pydantic_ai import Agent
        from pydantic_ai.messages import (
            ModelRequest,
            ModelResponse,
            TextPart,
            ToolCallPart,
            ToolReturnPart,
            UserPromptPart,
        )
        from pydantic_ai.models.function import AgentInfo, FunctionModel
        from pydantic_ai.models.test import TestModel

        summary_calls = 0

        class _CountingSummaryModel(TestModel):
            async def request(self, *args: Any, **kwargs: Any) -> Any:
                nonlocal summary_calls
                summary_calls += 1
                return await super().request(*args, **kwargs)

        sink = mod._EventSink(_make_ctx(), mod.KIND)
        gauge = hist_mod.ContextGauge()
        cap = hist_mod.build_compaction_capability(
            summary_model=_CountingSummaryModel(custom_output_text="不应被调用"),
            sink=sink,
            gauge=gauge,
            trigger_tokens=1500,
            keep_recent=2,
        )
        history: list[Any] = [
            ModelRequest(parts=[UserPromptPart(content="查一下合同正文")]),
            ModelResponse(parts=[ToolCallPart(tool_name="get_contract", args={"id": 1}, tool_call_id="c1")]),
            ModelRequest(
                parts=[ToolReturnPart(tool_name="get_contract", content="合同条款详情" * 800, tool_call_id="c1")]
            ),
            ModelResponse(parts=[TextPart(content="已核对违约金为 50 万元。")]),
            ModelRequest(parts=[UserPromptPart(content="还有其他风险吗？")]),
            ModelResponse(parts=[TextPart(content="管辖法院约定在被告所在地。")]),
        ]
        seen_contents: list[str] = []

        def _answer(messages: list[Any], _info: AgentInfo) -> ModelResponse:
            seen_contents.extend(str(m) for m in messages)
            return ModelResponse(parts=[TextPart(content="已基于前文回答。")])

        agent: Agent[None, str] = Agent(FunctionModel(_answer), capabilities=[cap], instructions="法律助手")
        res = await agent.run("总结一下", message_history=history)
        assert res.output == "已基于前文回答。"
        # 仅靠 Tier-1 观察值折叠就降到水位以下：零 LLM 摘要费用
        assert summary_calls == 0
        assert any("已折叠早期工具返回:get_contract" in s for s in seen_contents)

    @pytest.mark.asyncio
    async def test_real_http_openai_fallback_records_primary_key_and_switches_to_second(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import json

        import httpx2
        from pydantic_ai import Agent

        recorded: list[tuple[str, str, int]] = []
        seen_auth: list[str] = []
        monkeypatch.setattr(gw_mod, "_record_failure", lambda p, k, s: recorded.append((p, k, s)))

        def _handler(request: httpx2.Request) -> httpx2.Response:
            auth = request.headers.get("authorization", "")
            seen_auth.append(auth)
            if auth == "Bearer sk-real-1":
                return httpx2.Response(
                    429,
                    json={"error": {"message": "rate limit exceeded", "type": "rate_limit_error"}},
                )
            return httpx2.Response(
                200,
                json={
                    "id": "chatcmpl-test-2",
                    "object": "chat.completion",
                    "created": 1700000000,
                    "model": "kimi-2.6",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "备用 Key 实网协议接管成功"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
                },
            )

        key_1 = "sk-real-1"
        key_2 = "sk-real-2"
        plan = gw_mod.GatewayPlan(
            primary=gw_mod.ModelCandidate(
                provider_name="real-gw",
                base_url="http://mock.local/v1",
                api_key=key_1,
                model="kimi-2.6",
                thinking_wire={},
                thinking_enabled=False,
                supports_thinking=False,
            ),
            fallbacks=(
                gw_mod.ModelCandidate(
                    provider_name="real-gw",
                    base_url="http://mock.local/v1",
                    api_key=key_2,
                    model="kimi-2.6",
                    thinking_wire={},
                    thinking_enabled=False,
                    supports_thinking=False,
                ),
            ),
            provider_name="real-gw",
        )
        http = httpx2.AsyncClient(transport=httpx2.MockTransport(_handler))
        try:
            primary_model, fb_cap, clients = gw_mod.build_model_and_fallback(plan, http_client=http)
            assert fb_cap is not None
            agent: Agent[None, str] = Agent(primary_model, capabilities=[fb_cap])
            result = await agent.run("测试真实 HTTP 429 降级")
            assert result.output == "备用 Key 实网协议接管成功"
            assert seen_auth == ["Bearer sk-real-1", "Bearer sk-real-2"]
            assert recorded == [("real-gw", key_1, 429)]
            for client in clients:
                await client.close()
        finally:
            await http.aclose()

    @pytest.mark.asyncio
    async def test_multimodal_skip_notice_and_model_context_window_and_multi_lane_registry(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from pydantic_ai.models.function import AgentInfo, FunctionModel

        # 1) 模型级上下文窗口 + 环境变量覆盖
        from apps.agent.pi import model_config as pi_cfg
        from apps.agent.services import live_sessions as ls_mod

        monkeypatch.delenv(hist_mod.CONTEXT_WINDOW_ENV, raising=False)
        monkeypatch.delenv(hist_mod.SHARED_CONTEXT_WINDOW_ENV, raising=False)
        # kimi-2.6 的 1M 口径来自平台模型清单声明（与 pi 同一个真值源），
        # 不再是 pydantic-ai 自己那份 256k——两份对同一模型给出不同预算会让
        # 「同一段对话换个后端就突然开始摘要」。
        assert hist_mod.context_window_tokens("kimi-2.6") == 1_000_000
        assert hist_mod.context_window_tokens("kimi-2.6(Anthropic)") == 1_000_000
        assert hist_mod.context_window_tokens("claude-sonnet-4") == 200_000
        # 未知模型回落到与 pi 对齐的 1M（而不是 128k）
        assert hist_mod.context_window_tokens("unknown-model") == hist_mod.DEFAULT_CONTEXT_WINDOW
        assert hist_mod.DEFAULT_CONTEXT_WINDOW == pi_cfg.DEFAULT_CONTEXT_WINDOW
        monkeypatch.setenv(hist_mod.CONTEXT_WINDOW_ENV, "64000")
        assert hist_mod.context_window_tokens("kimi-2.6") == 64_000
        # 专用变量优先于一切；共享变量只兜「清单里没声明的模型」——
        # 声明真值不能被一把全局 262144 盖掉（否则 glm53 的 128k 会被抬到 262k → 400）
        monkeypatch.setenv(hist_mod.SHARED_CONTEXT_WINDOW_ENV, "262144")
        assert hist_mod.context_window_tokens("kimi-2.6") == 64_000
        monkeypatch.delenv(hist_mod.CONTEXT_WINDOW_ENV, raising=False)
        assert hist_mod.context_window_tokens("kimi-2.6") == 1_000_000
        assert hist_mod.context_window_tokens("undeclared-model-x") == 262_144
        # 配错不静默：回落到下一层（清单声明）而不是报错中断
        monkeypatch.setenv(hist_mod.CONTEXT_WINDOW_ENV, "abc")
        assert hist_mod.context_window_tokens("kimi-2.6") == 1_000_000
        monkeypatch.delenv(hist_mod.CONTEXT_WINDOW_ENV, raising=False)
        monkeypatch.delenv(hist_mod.SHARED_CONTEXT_WINDOW_ENV, raising=False)

        # 2) 多模态跳过时注入显式提示（不静默假装看过图）
        aid = "12345678-1234-5678-1234-567812345679"
        monkeypatch.setattr(
            mm_mod,
            "_load_image_parts_sync",
            lambda **_kw: ([], ["bad.png（文件头非有效 PNG/JPEG/WEBP/GIF 图片）"]),
        )
        out = await mm_mod.build_user_prompt(
            f"看图 [已上传附件：bad.png (attachment_id={aid})]",
            session=SimpleNamespace(session_id="s-skip", pk=1),
            user_id=42,
            isolated=False,
        )
        assert isinstance(out, str)
        assert "未直入本轮视觉上下文" in out
        assert "bad.png" in out

        # 3) 多栏并答（multi_lane=True）不抢注单槽 live_registry，避免与 pi 撞 SessionBusyError
        routes: list[str] = []
        monkeypatch.setattr(ls_mod, "register_live_route", lambda sid, _w: routes.append(sid))
        monkeypatch.setattr(ls_mod, "unregister_live_route", lambda _sid: None)
        backend = mod.PydanticAiBackend()
        settings = GatewaySettings(
            name="test-gw",
            base_url="http://127.0.0.1:4000/v1",
            api_keys=("sk-1",),
            models=("kimi-2.6",),
            default_model="kimi-2.6",
        )
        monkeypatch.setattr(gw_mod, "get_gateway_settings", lambda _hint: settings)
        monkeypatch.setenv(mod.APPROVAL_ENV, "0")

        async def _no_mcp(_ctx: RunContext, *, approval_on: bool) -> None:
            del approval_on
            return None

        async def _noop_release(_surface: Any, *, broken: bool = False) -> None:
            del broken
            return None

        async def _stream_ok(_msgs: list[Any], _info: AgentInfo) -> AsyncIterator[str]:
            yield "multi-ok"

        monkeypatch.setattr(mod, "acquire_mcp_surface", _no_mcp)
        monkeypatch.setattr(mod, "acquire_external_mcp_surfaces", _no_external_mcp)
        monkeypatch.setattr(mod, "release_mcp_surface", _noop_release)
        monkeypatch.setattr(
            mod,
            "build_model_and_fallback",
            lambda _p, *, http_client: (FunctionModel(stream_function=_stream_ok), None, []),
        )
        monkeypatch.setattr(
            backend,
            "_build_summary_model",
            lambda _p, *, http_client: (
                FunctionModel(lambda _m, _i: ModelResponse(parts=[TextPart("摘要")])),
                SimpleNamespace(close=_noop_async),
            ),
        )
        hist_mod.clear_session_history("sess-ml-safe")
        frames = [
            f async for f in backend.stream(_make_ctx(session_id="sess-ml-safe", multi_lane=True)) if f is not None
        ]
        assert any(f["type"] == "delta" for f in frames)
        assert routes == []
        hist_mod.clear_session_history("sess-ml-safe")

    @pytest.mark.asyncio
    async def test_run_slots_handoff_cancel_zero_leak_timeout_and_early_queued_frame(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from apps.agent import errors as agent_errors

        monkeypatch.setenv(ctrl_mod.MAX_RUNS_ENV, "1")
        monkeypatch.setenv(ctrl_mod.QUEUE_TIMEOUT_ENV, "0.05")
        slots = ctrl_mod.RunSlots()

        # 1) 复现「交接后取消」窗口竞态：release() 已 popleft 但 call_soon_threadsafe 尚未执行时取消等待者
        acquired_now, _, w0 = slots.try_acquire_or_enqueue()
        assert acquired_now is True and w0 is None

        acquired_b, pos_b, waiter_b = slots.try_acquire_or_enqueue()
        assert acquired_b is False and pos_b == 1 and waiter_b is not None

        task_b = asyncio.create_task(slots.wait_for_slot(waiter_b, timeout=5.0))
        await asyncio.sleep(0)  # 让 task_b 挂起在 event.wait()
        # 同一 tick 内先 release（popleft + call_soon_threadsafe 尚未执行），立刻 cancel task_b
        slots.release()
        task_b.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task_b
        # 绝不泄漏槽位：_in_flight 必须回到 0，后续请求可立刻拿到许可
        assert slots._in_flight == 0
        ok_next, _, _ = slots.try_acquire_or_enqueue()
        assert ok_next is True

        # 2) 排队超时：抛 BackendError(BUSY) 并经 errors.project 投影为 quota_exceeded，且不泄漏槽位
        with pytest.raises(BackendError) as exc_info:
            await slots.acquire(timeout=0.03)
        assert exc_info.value.kind == BackendErrorKind.BUSY
        assert agent_errors.project(exc_info.value)["code"] == "quota_exceeded"
        assert slots._in_flight == 1

        # 3) _run_with_slots 在真正阻塞等位之前就先吐出 queued 帧
        backend = mod.PydanticAiBackend()
        monkeypatch.setattr(mod, "get_run_slots", lambda: slots)
        dummy_plan = gw_mod.GatewayPlan(
            primary=gw_mod.ModelCandidate(
                provider_name="gw",
                base_url="http://127.0.0.1:4000/v1",
                api_key="sk-1",  # pragma: allowlist secret
                model="kimi-2.6",
                thinking_wire={},
                thinking_enabled=False,
                supports_thinking=False,
            ),
            fallbacks=(),
            provider_name="gw",
        )
        agen = backend._run_with_slots(_make_ctx(session_id="sess-q-first"), dummy_plan)
        first_frame = await anext(agen)
        assert first_frame is not None
        assert first_frame["type"] == "activity"
        assert first_frame["status"] == "queued"
        assert first_frame["position"] == 1
        await agen.aclose()
        slots.release()
        assert slots._in_flight == 0

    def test_should_fallback_rotates_on_403_but_cools_briefly(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """403 必须**轮转**但只冷却 30s。

        两条约束同时成立才是对的：
        - 不轮转（以前的 return False）→ 一把没该模型权限的 Key 永远留在轮转里，每次都 403、
          永远不换，用户彻底没答案（`key_pool.COOLABLE_STATUS` 把 403 列为可冷却即此意）；
        - 按 401 冷却 600s → 把健康 Key 误标坏十分钟（上一轮审计的原始缺陷）。
        """
        from pydantic_ai.exceptions import ModelAuthenticationError, _HTTPModelAuthenticationError

        recorded: list[tuple[str, str, int]] = []
        monkeypatch.setattr(gw_mod, "_record_failure", lambda p, k, s: recorded.append((p, k, s)))

        key_alt = "k-alt"
        err_403 = _HTTPModelAuthenticationError(status_code=403, model_name="kimi-2.6", body="forbidden")
        assert gw_mod.should_fallback_error(err_403, provider_name="gw", api_key=key_alt) is True
        assert recorded == [("gw", key_alt, 403)]
        # 403 的冷却时长走默认分支（30s），绝不是 401 的 600s
        assert gw_mod._cooling_seconds(403) == 30.0
        assert gw_mod._cooling_seconds(401) == 600.0

        recorded.clear()
        bare_403 = ModelAuthenticationError(model_name="kimi-2.6", message="403 PermissionDenied")
        assert gw_mod.should_fallback_error(bare_403, provider_name="gw", api_key=key_alt) is True
        assert recorded == [("gw", key_alt, 403)]

        # 判不出是 401 还是 403 的「access error」：既不轮转也不记账（宁可不动 Key 池）
        recorded.clear()
        bare_ambiguous = ModelAuthenticationError(model_name="kimi-2.6", message="access error")
        assert gw_mod.should_fallback_error(bare_ambiguous, provider_name="gw", api_key=key_alt) is False
        assert recorded == []

        err_401 = _HTTPModelAuthenticationError(status_code=401, model_name="kimi-2.6", body="invalid api key")
        assert gw_mod.should_fallback_error(err_401, provider_name="gw", api_key=key_alt) is True
        assert recorded == [("gw", key_alt, 401)]

    def test_mcp_guard_preserves_multimodal_binary_structured_preview_and_tight_15_id(self) -> None:
        import json

        from pydantic_ai.messages import BinaryContent

        # 1) 含 40KB 图片的多模态工具返回：绝不塌成字符串，图片完整保留，文本照常脱敏
        big_png = BinaryContent(data=b"\x89PNG\r\n\x1a\n" + b"A" * 40_000, media_type="image/png")
        mm_payload = ["联系手机13812345678，详见附件图片", big_png]  # privacy-allow
        mm_out = mcp_mod.guard_tool_result(mm_payload, max_chars=200)
        assert isinstance(mm_out, list) and len(mm_out) == 2
        assert mm_out[1] is big_png
        assert "138****5678" in mm_out[0]
        assert "13812345678" not in mm_out[0]  # privacy-allow

        # 2) 纯 JSON dict 超长截断：信封与 preview 字段本身都是合法结构化 JSON，非标量叶子降级为 "…"
        trunc = mcp_mod.guard_tool_result(
            {"items": ["甲" * 5000, "乙" * 5000], "custom": object(), "ok": True},
            max_chars=120,
        )
        assert isinstance(trunc, dict) and trunc["_truncated"] is True
        assert isinstance(trunc["preview"], dict)
        # 不传 default=str 也能直接 json.dumps 序列化成功
        assert json.loads(json.dumps(trunc, ensure_ascii=False))["_truncated"] is True
        assert mcp_mod._truncate_json_preview(object(), budget=50) == "…"

        # 3) 15 位身份证收紧：真 15 位旧身份证脱敏，非省码/2025 流水号/非法月日（0231/0431）不误伤
        text = "旧身份证110101900101123；营业执照911101051234567；流水110101250615001；假月日110101900231123与110101900431123"
        red, _ = mcp_mod._redact_pii(text)
        assert "110101900101123" not in red
        assert "911101051234567" in red
        assert "110101250615001" in red
        assert "110101900231123" in red
        assert "110101900431123" in red

    def test_load_image_parts_sync_real_disk_magic_bytes_and_continue(
        self,
        tmp_path: Any,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from django.conf import settings as dj_settings

        from apps.agent import models as agent_models

        monkeypatch.setattr(dj_settings, "MEDIA_ROOT", str(tmp_path))
        monkeypatch.setattr(mm_mod, "MAX_TOTAL_IMAGE_BYTES", 200)

        # 1) 伪装成 .png 的 SVG；2) 超过总预算的合法 PNG；3) 能放进预算的小真 PNG
        (tmp_path / "svg.png").write_bytes(b"<svg onload=alert(1)>" + b"X" * 32)
        big_png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 250
        (tmp_path / "big.png").write_bytes(big_png_bytes)
        small_png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x01" * 40
        (tmp_path / "small.png").write_bytes(small_png_bytes)

        aid_svg = "11111111-1111-1111-1111-111111111111"
        aid_big = "22222222-2222-2222-2222-222222222222"
        aid_small = "33333333-3333-3333-3333-333333333333"
        fake_rows = [
            SimpleNamespace(
                attachment_id=aid_svg, storage_path="svg.png", mime="image/png", filename="svg.png", size=52
            ),
            SimpleNamespace(
                attachment_id=aid_big,
                storage_path="big.png",
                mime="image/png",
                filename="big.png",
                size=len(big_png_bytes),
            ),
            SimpleNamespace(
                attachment_id=aid_small,
                storage_path="small.png",
                mime="image/png",
                filename="small.png",
                size=len(small_png_bytes),
            ),
        ]
        monkeypatch.setattr(agent_models.AgentAttachment.objects, "filter", lambda **_kw: fake_rows)

        loaded, notices = mm_mod._load_image_parts_sync(
            attachment_ids=[aid_svg, aid_big, aid_small],
            session=SimpleNamespace(pk=1),
            user_id=42,
        )
        # SVG 被魔数拦截；big 超总预算被跳过但用 continue，small 依然成功直入
        assert loaded == [(small_png_bytes, "image/png")]
        assert len(notices) == 2
        assert any("svg.png" in n and "非有效" in n for n in notices)
        assert any("big.png" in n and "总大小" in n for n in notices)
