"""Tests for workflow/temporal/activities.py — Round 2 coverage.

Covers: _llm_chat, record_step, update_run_status, collect_case_facts,
suggest_arrangement, review_complaint_quality, generic_code_exec,
generic_llm_call, generic_delay, generic_http_request, execute_mcp_tool.

All activity functions use local imports, so we patch at the source module level.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ── _llm_chat helper ──


class TestLlmChatHelper:
    @pytest.mark.asyncio
    async def test_llm_chat_calls_service(self):
        mock_service_mod = MagicMock()
        mock_llm = AsyncMock()
        mock_llm.achat.return_value = MagicMock(content="response text")
        mock_service_mod.LLMService.create = AsyncMock(return_value=mock_llm)

        mock_config_mod = MagicMock()
        mock_config_mod.LLMConfig.get_default_backend_async = AsyncMock(return_value="default")

        with patch.dict(
            "sys.modules",
            {
                "apps.core.llm.service": mock_service_mod,
                "apps.core.llm.config": mock_config_mod,
            },
        ):
            import importlib

            import apps.workflow.temporal.activities as act_mod

            importlib.reload(act_mod)
            result = await act_mod._llm_chat("system prompt", "user prompt")
            assert result == "response text"
            # Restore original module
            importlib.reload(act_mod)


# ── record_step ──


class TestRecordStep:
    """G2（2026-11-23 二轮审计）：`started_at` 不能被后续状态推进抹成 None。"""

    @pytest.mark.asyncio
    async def test_running_sets_started_at(self):
        mock_se_mod = MagicMock()
        mock_obj = MagicMock()
        mock_obj.attempts = None
        mock_obj.started_at = None
        mock_obj.asave = AsyncMock()
        mock_se_mod.StepExecution.Status.RUNNING = "running"
        mock_se_mod.StepExecution.Status.SUCCESS = "success"
        mock_se_mod.StepExecution.Status.FAILED = "failed"
        mock_se_mod.StepExecution.objects.aupdate_or_create = AsyncMock(return_value=(mock_obj, True))

        mock_tz = MagicMock()
        mock_tz.now.return_value = "now"

        with patch.dict(
            "sys.modules",
            {
                "apps.workflow.models": mock_se_mod,
                "django.utils": MagicMock(timezone=mock_tz),
                "django.utils.timezone": mock_tz,
            },
        ):
            from apps.workflow.temporal.activities import record_step

            fn = record_step.fn if hasattr(record_step, "fn") else record_step
            result = await fn(1, "step1", "Step 1", "activity", "running")

        assert result is None
        assert mock_obj.started_at == "now", "首次进入 running 必须写开始时间"
        mock_obj.asave.assert_awaited()

    @pytest.mark.asyncio
    async def test_success_does_not_wipe_started_at(self):
        """历史 bug：success 分支把 started_at 写成 None，`ordering=["started_at"]` 下排序塌陷。"""
        mock_se_mod = MagicMock()
        mock_obj = MagicMock()
        mock_obj.attempts = 1
        mock_obj.started_at = "original-start"
        mock_obj.asave = AsyncMock()
        mock_se_mod.StepExecution.Status.RUNNING = "running"
        mock_se_mod.StepExecution.Status.SUCCESS = "success"
        mock_se_mod.StepExecution.Status.FAILED = "failed"
        mock_se_mod.StepExecution.objects.aupdate_or_create = AsyncMock(return_value=(mock_obj, False))

        mock_tz = MagicMock()
        mock_tz.now.return_value = "now"

        with patch.dict(
            "sys.modules",
            {
                "apps.workflow.models": mock_se_mod,
                "django.utils": MagicMock(timezone=mock_tz),
                "django.utils.timezone": mock_tz,
            },
        ):
            from apps.workflow.temporal.activities import record_step

            fn = record_step.fn if hasattr(record_step, "fn") else record_step
            await fn(1, "step1", "Step 1", "activity", "success")

        assert mock_obj.started_at == "original-start", "终态不得覆盖开始时间"
        assert mock_obj.attempts == 1, "非 running 状态不应累加 attempts"


# ── generic_code_exec ──


class TestGenericCodeExec:
    @pytest.mark.asyncio
    async def test_basic_code_execution(self):
        from apps.workflow.temporal.activities import generic_code_exec

        fn = generic_code_exec.fn if hasattr(generic_code_exec, "fn") else generic_code_exec
        result = await fn("x = 42", {"case_id": 1})
        assert result.get("x") == 42

    @pytest.mark.asyncio
    async def test_code_with_json(self):
        from apps.workflow.temporal.activities import generic_code_exec

        fn = generic_code_exec.fn if hasattr(generic_code_exec, "fn") else generic_code_exec
        result = await fn("result = json.dumps({'a': 1})", {"case_id": 1})
        assert "result" in result

    @pytest.mark.asyncio
    async def test_none_context(self):
        from apps.workflow.temporal.activities import generic_code_exec

        fn = generic_code_exec.fn if hasattr(generic_code_exec, "fn") else generic_code_exec
        result = await fn("y = 100", None)
        assert result.get("y") == 100


# ── suggest_arrangement ──


class TestSuggestArrangement:
    @pytest.mark.asyncio
    async def test_valid_json_response(self):
        with patch("apps.workflow.temporal.activities._llm_chat", new_callable=AsyncMock) as mock_llm:
            mock_llm.return_value = '[{"id": 1, "name": "Evidence A", "reason": "time order"}]'
            from apps.workflow.temporal.activities import suggest_arrangement

            fn = suggest_arrangement.fn if hasattr(suggest_arrangement, "fn") else suggest_arrangement
            result = await fn({"summary": "test"})
            assert len(result) == 1
            assert result[0]["id"] == 1

    @pytest.mark.asyncio
    async def test_json_with_code_block(self):
        with patch("apps.workflow.temporal.activities._llm_chat", new_callable=AsyncMock) as mock_llm:
            mock_llm.return_value = '```json\n[{"id": 2, "name": "B", "reason": "r"}]\n```'
            from apps.workflow.temporal.activities import suggest_arrangement

            fn = suggest_arrangement.fn if hasattr(suggest_arrangement, "fn") else suggest_arrangement
            result = await fn({"summary": "test"})
            assert len(result) == 1

    @pytest.mark.asyncio
    async def test_invalid_json_fallback(self):
        with patch("apps.workflow.temporal.activities._llm_chat", new_callable=AsyncMock) as mock_llm:
            mock_llm.return_value = "not valid json at all"
            from apps.workflow.temporal.activities import suggest_arrangement

            fn = suggest_arrangement.fn if hasattr(suggest_arrangement, "fn") else suggest_arrangement
            result = await fn({"summary": "test"})
            assert result[0]["name"] == "解析失败"


# ── review_complaint_quality ──


class TestReviewComplaintQuality:
    @pytest.mark.asyncio
    async def test_valid_json(self):
        with patch("apps.workflow.temporal.activities._llm_chat", new_callable=AsyncMock) as mock_llm:
            mock_llm.return_value = '{"score": 85, "issues": [], "suggestions": ["improve"]}'
            from apps.workflow.temporal.activities import review_complaint_quality

            fn = review_complaint_quality.fn if hasattr(review_complaint_quality, "fn") else review_complaint_quality
            result = await fn({"content": "draft"}, {"summary": "test"})
            assert result["score"] == 85

    @pytest.mark.asyncio
    async def test_json_with_code_block(self):
        with patch("apps.workflow.temporal.activities._llm_chat", new_callable=AsyncMock) as mock_llm:
            mock_llm.return_value = '```json\n{"score": 90, "issues": [], "suggestions": []}\n```'
            from apps.workflow.temporal.activities import review_complaint_quality

            fn = review_complaint_quality.fn if hasattr(review_complaint_quality, "fn") else review_complaint_quality
            result = await fn({"content": "draft"}, {"summary": "test"})
            assert result["score"] == 90

    @pytest.mark.asyncio
    async def test_invalid_json_fallback(self):
        with patch("apps.workflow.temporal.activities._llm_chat", new_callable=AsyncMock) as mock_llm:
            mock_llm.return_value = "not json"
            from apps.workflow.temporal.activities import review_complaint_quality

            fn = review_complaint_quality.fn if hasattr(review_complaint_quality, "fn") else review_complaint_quality
            result = await fn({"content": "draft"}, {"summary": "test"})
            assert result["score"] == 70
            assert "解析失败" in result["issues"]


# ── generic_llm_call ──


class TestGenericLlmCall:
    @pytest.mark.asyncio
    async def test_calls_llm_chat(self):
        with patch("apps.workflow.temporal.activities._llm_chat", new_callable=AsyncMock) as mock_llm:
            mock_llm.return_value = "LLM response"
            from apps.workflow.temporal.activities import generic_llm_call

            fn = generic_llm_call.fn if hasattr(generic_llm_call, "fn") else generic_llm_call
            result = await fn("system", "user")
            assert result == {"result": "LLM response"}


# ── generic_delay ──


class TestGenericDelay:
    @pytest.mark.asyncio
    async def test_delay_calls_sleep(self):
        with patch("asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
            from apps.workflow.temporal.activities import generic_delay

            fn = generic_delay.fn if hasattr(generic_delay, "fn") else generic_delay
            await fn(0.001)
            mock_sleep.assert_called_once()


# ── generic_http_request ──


class _AsyncBody:
    """模拟 aiohttp StreamReader.content：iter_chunked 返回异步迭代器（B-INJ-09 流式上限读取）。"""

    def __init__(self, chunks: list[bytes]):
        self._chunks = chunks

    def iter_chunked(self, _size: int):
        async def _gen():
            for chunk in self._chunks:
                yield chunk

        return _gen()


def _fake_http_response(body: bytes, *, status: int = 200, headers: dict[str, str] | None = None):
    resp = AsyncMock()
    resp.status = status
    resp.headers = headers or {"Content-Type": "application/json; charset=utf-8"}
    resp.content = _AsyncBody([body])
    return resp


class TestGenericHttpRequest:
    @pytest.mark.asyncio
    async def test_http_request_json_response(self):
        mock_resp = _fake_http_response(b'{"ok": true}')

        class _FakeCM:
            def __init__(self, val):
                self._val = val

            async def __aenter__(self):
                return self._val

            async def __aexit__(self, *a):
                pass

        class _FakeSession:
            def request(self, method, **kw):
                return _FakeCM(mock_resp)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                pass

        mock_aiohttp = MagicMock()
        mock_aiohttp.ClientTimeout.return_value = object()
        mock_aiohttp.ClientSession.return_value = _FakeSession()
        public_dns = [(None, None, None, "", ("93.184.216.34", 0))]

        with (
            patch.dict("sys.modules", {"aiohttp": mock_aiohttp}),
            patch("apps.core.utils.outbound_guard.socket.getaddrinfo", return_value=public_dns),
        ):
            from apps.workflow.temporal.activities import generic_http_request

            fn = generic_http_request.fn if hasattr(generic_http_request, "fn") else generic_http_request
            result = await fn("GET", "https://example.com")
            assert result["status_code"] == 200
            assert result["data"]["ok"] is True

    @pytest.mark.asyncio
    async def test_http_with_headers_and_body(self):
        mock_resp = _fake_http_response(b"text response", headers={"Content-Type": "text/plain; charset=utf-8"})

        class _FakeCM:
            def __init__(self, val):
                self._val = val

            async def __aenter__(self):
                return self._val

            async def __aexit__(self, *a):
                pass

        class _FakeSession:
            def request(self, method, **kw):
                return _FakeCM(mock_resp)

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                pass

        mock_aiohttp = MagicMock()
        mock_aiohttp.ClientTimeout.return_value = object()
        mock_aiohttp.ClientSession.return_value = _FakeSession()
        public_dns = [(None, None, None, "", ("93.184.216.34", 0))]

        with (
            patch.dict("sys.modules", {"aiohttp": mock_aiohttp}),
            patch("apps.core.utils.outbound_guard.socket.getaddrinfo", return_value=public_dns),
        ):
            from apps.workflow.temporal.activities import generic_http_request

            fn = generic_http_request.fn if hasattr(generic_http_request, "fn") else generic_http_request
            result = await fn(
                "POST",
                "https://example.com",
                headers='{"Content-Type": "application/json"}',
                body='{"key": "value"}',
            )
            assert result["status_code"] == 200
            assert result["data"] == "text response"


# ── execute_mcp_tool ──


class TestExecuteMcpTool:
    @pytest.mark.asyncio
    async def test_unknown_tool_raises(self):
        import apps.workflow.temporal.activities as act_mod

        # 工具表已收敛为模块级缓存（_get_mcp_tools），
        # 错误路径 = 表内查不到该工具名时抛 ValueError
        from apps.workflow.temporal.activities import execute_mcp_tool

        fn = execute_mcp_tool.fn if hasattr(execute_mcp_tool, "fn") else execute_mcp_tool
        with pytest.raises(ValueError, match="未知 MCP 工具"):
            await fn("__nonexistent_tool_xyz__", {"case_id": 1})

    def test_registry_cached_across_calls(self):
        """_get_mcp_tools 必须返回模块级缓存的同一张表（lazy init 真正生效）。"""
        import apps.workflow.temporal.activities as act_mod

        assert act_mod._get_mcp_tools() is act_mod._get_mcp_tools()

    def test_base_tools_registered(self):
        """基础工具映射保持不变。"""
        import apps.workflow.temporal.activities as act_mod

        tools = act_mod._get_mcp_tools()
        expected = {
            "get_case",
            "generate_complaint",
            "generate_defense",
            "download_litigation_document",
            "download_authorization_package",
            "download_full_preservation_package",
            "list_bind_candidates",
            "create_case_log",
            "execute_guarantee",
            "submit_court_sms",
            "search_companies",
            "get_company_profile",
            "get_company_risks",
            "create_research_task",
            "check_law_references",
            "create_new_reminder",
            "auto_namer_process",
            "process_document",
            "convert_document",
            "calculate_litigation_fee",
            "calculate_interest",
        }
        assert expected <= set(tools.keys())

    def test_court_filing_key_follows_plugin_flag(self):
        """execute_court_filing 仅在 court_automation 插件可用时并入路由表。

        回归：历史版本在表内赋值插件键后又整字典重新绑定，把该键丢掉，
        导致网上立案步骤永远查不到工具。
        """
        import apps.workflow.temporal.activities as act_mod

        original = act_mod._MCP_TOOLS
        act_mod._MCP_TOOLS = None  # 重置缓存，强制按当前插件状态重建
        try:
            tools = act_mod._get_mcp_tools()
            if act_mod._HAS_COURT_FILING:
                assert "execute_court_filing" in tools
            else:
                assert "execute_court_filing" not in tools
        finally:
            act_mod._MCP_TOOLS = original
