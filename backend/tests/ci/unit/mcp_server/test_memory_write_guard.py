"""B-INJ-10 回归门禁：持久化记忆/笔记的「未经审批先 pending」判定链。

无数据库：只测 API 层读请求头决定写入状态的纯函数、审批闸门/客户端的
批准上下文透传（``x-fachuan-tool-approved`` / ``x-fachuan-mcp-tool``）。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from apps.agent.backends.toolface import TOOL_APPROVAL_HEADER, TOOL_ORIGIN_HEADER
from apps.agent.services.approval.write_guard import (
    is_mcp_tool_request,
    is_tool_approved,
    persistent_memory_write_status,
)
from mcp_server.approval_context import (
    clear_tool_approved,
    current_tool_approved,
    enter_tool_call,
    exit_tool_call,
    in_tool_call,
    mark_tool_approved,
)


def _req(**headers: Any) -> SimpleNamespace:
    return SimpleNamespace(headers=headers)


class TestPersistentMemoryWriteStatus:
    def test_manual_page_save_keeps_default(self) -> None:
        """律师在页面手动保存（无 MCP 来源头、无会话头）→ None，保持默认 active。"""
        assert persistent_memory_write_status(_req()) is None
        assert persistent_memory_write_status(_req(**{"x-fachuan-tab-id": "t"})) is None

    def test_mcp_tool_without_approval_is_pending(self) -> None:
        assert is_mcp_tool_request(_req(**{TOOL_ORIGIN_HEADER: "1"})) is True
        assert persistent_memory_write_status(_req(**{TOOL_ORIGIN_HEADER: "1"})) == "pending"

    def test_mcp_tool_with_approval_is_active(self) -> None:
        req = _req(**{TOOL_ORIGIN_HEADER: "1", TOOL_APPROVAL_HEADER: "1"})
        assert is_tool_approved(req) is True
        assert persistent_memory_write_status(req) == "active"

    def test_agent_session_header_without_origin_is_also_pending(self) -> None:
        """旧版/直连 MCP 只带会话头（没有来源头）→ 同样按未经审批 pending 收紧。"""
        assert persistent_memory_write_status(_req(**{"x-fachuan-session": "sess-1"})) == "pending"

    def test_magicmock_headers_do_not_trip(self) -> None:
        """测试里常见 MagicMock request：headers.get 返回真值 Mock，必须不被当成会话/来源。"""
        from unittest import mock

        assert persistent_memory_write_status(mock.MagicMock()) is None


class TestApprovalContextPropagation:
    def test_client_headers_carry_origin_and_approval(self) -> None:
        from mcp_server.client import FachuanClient
        from mcp_server.identity import request_authorization, request_session_id, request_session_verified

        token_auth = request_authorization.set("Bearer lawyer-token")
        token_sess = request_session_id.set("sess-abc")
        # R2-07：会话头只有经 verified_session_id() 校验过才会被 client 透传。
        token_verified = request_session_verified.set(("sess-abc", "sess-abc"))
        client = FachuanClient()
        try:
            clear_tool_approved()
            assert client._headers() == {"Authorization": "Bearer lawyer-token", "x-fachuan-session": "sess-abc"}

            token_call = enter_tool_call()
            try:
                # MCP tools/call 上下文：附带来源头，但不是已批准
                headers = client._headers()
                assert headers[TOOL_ORIGIN_HEADER] == "1"
                assert TOOL_APPROVAL_HEADER not in headers

                mark_tool_approved()
                headers = client._headers()
                assert headers[TOOL_APPROVAL_HEADER] == "1"
                clear_tool_approved()
            finally:
                exit_tool_call(token_call)

            # 退出工具调用后恢复：不带来源/批准头，且 in_tool_call 复位
            assert in_tool_call() is False
            headers = client._headers()
            assert TOOL_ORIGIN_HEADER not in headers and TOOL_APPROVAL_HEADER not in headers
        finally:
            clear_tool_approved()
            request_session_verified.reset(token_verified)
            request_session_id.reset(token_sess)
            request_authorization.reset(token_auth)

    def test_gate_marks_approved_only_when_approval_granted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """审批闸门批准后工具执行期间 ``current_tool_approved()`` 为真，拒绝时为假。"""
        from mcp_server import tool_approval_gate as gate_module

        monkeypatch.delenv(gate_module.GATE_ENV, raising=False)
        gate = gate_module.ToolApprovalGateMiddleware()

        async def _run(approved: bool) -> tuple[bool, bool]:
            seen: dict[str, bool] = {}

            async def _inner(_ctx: Any) -> dict[str, Any]:
                seen["approved"] = current_tool_approved()
                seen["in_call"] = in_tool_call()
                return {"content": [{"type": "text", "text": "已执行"}], "isError": False}

            async def _fake_request(**kwargs: Any) -> tuple[bool, str, str]:
                return approved, "a" * 32, "用户同意" if approved else "用户拒绝"

            monkeypatch.setattr(gate_module, "request_approval", _fake_request)
            monkeypatch.setattr(gate_module, "_consume_db_grant", _async_false)
            monkeypatch.setattr(gate_module, "_consume_grant", lambda *_a, **_k: False)
            monkeypatch.setattr(gate_module, "_store_grant", lambda *_a, **_k: None)
            monkeypatch.setattr(gate_module, "verified_session_id", _async_empty)
            monkeypatch.setattr(gate_module, "current_user_id", lambda: 1)

            class _Ctx:
                method = "tools/call"
                params = {"name": "remember", "arguments": {"content": "以后先给结论"}}

            result = await gate(_Ctx(), _inner)
            is_error = bool(
                getattr(result, "is_error", None) if not isinstance(result, dict) else result.get("isError")
            )
            return bool(seen.get("approved")), is_error

        approved_seen, approved_error = asyncio_run(_run(True))
        denied_seen, denied_error = asyncio_run(_run(False))
        assert approved_seen is True and approved_error is False
        assert denied_seen is False and denied_error is True
        assert current_tool_approved() is False, "退出后批准标记不得泄漏"


async def _async_false(*_args: Any, **_kwargs: Any) -> bool:
    return False


async def _async_empty() -> str:
    return ""


def asyncio_run(coro: Any) -> Any:
    import asyncio

    return asyncio.run(coro)


class TestMemoryRiskTier:
    def test_persistent_memory_tools_are_high(self) -> None:
        from apps.agent.services.approval import RiskLevel, classify_risk

        for name in ("remember", "restore_memory", "save_project_note", "save_case_note"):
            assert classify_risk(f"mcp__fachuan__{name}") is RiskLevel.HIGH, f"{name} 应为 HIGH（审批卡全文展示）"

    def test_high_patterns_in_both_tables(self) -> None:
        from apps.agent.services.approval import DANGER_PATTERNS, WRITE_PREFIXES

        for name in ("remember", "restore_memory", "save_project_note", "save_case_note"):
            assert name in DANGER_PATTERNS
            assert name not in WRITE_PREFIXES
