"""安全审计 P2：工作流 ``mcp_tool`` 步骤风险分级闸门（写入端 + 执行端双道）。

背景：Temporal 活动里没有审批弹窗，旧实现 ``execute_mcp_tool`` 直接调 MCP 工具函数，
HIGH/CRITICAL 工具（``execute_guarantee`` / ``submit_court_sms`` 等）会被工作流无人值守
自动执行，绕空 ``tool_approval_gate`` 的 ``classify_risk`` / 人工审批。

钉住：
1. 写入端校验：超管编排 HIGH 工具但步骤 config 无 ``allow_dangerous=true`` → 拒绝；
2. 显式 ``allow_dangerous=true``（仅超管可写模板）→ 放行；
3. 非超管一律 STEP_TYPE_REQUIRES_SUPERUSER（既有规则不退化）；
4. 低/中风险工具（``get_case`` / ``create_case_log``）行为不变；
5. 执行端纵深防御：HIGH 工具未显式确认 → 抛非重试 ApplicationError、不调用工具函数；
   已确认 → 调用且 ``allow_dangerous`` 不会泄漏进工具入参。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from apps.core.exceptions import ValidationException
from apps.workflow.services.mcp_tool_risk import CONFIG_ALLOW_DANGEROUS, classify_workflow_mcp_tool
from apps.workflow.services.template_service import WorkflowTemplateService


def _step(**kwargs: Any) -> SimpleNamespace:
    base: dict[str, Any] = {"type": "activity", "mcp_tool": "", "config": {}}
    base.update(kwargs)
    return SimpleNamespace(**base)


def _user(is_superuser: bool) -> MagicMock:
    u = MagicMock()
    u.is_superuser = is_superuser
    u.username = "tester"
    return u


class TestClassifyWorkflowMcpTool:
    def test_high_risk_tool_is_dangerous(self) -> None:
        risk, _label, dangerous = classify_workflow_mcp_tool("execute_guarantee")
        assert risk == "high" and dangerous is True

    def test_read_tool_is_not_dangerous(self) -> None:
        risk, _label, dangerous = classify_workflow_mcp_tool("get_case")
        assert risk == "low" and dangerous is False

    def test_medium_write_tool_is_not_dangerous(self) -> None:
        risk, _label, dangerous = classify_workflow_mcp_tool("create_case_log")
        assert risk == "medium" and dangerous is False


class TestTemplateValidationGate:
    def test_superuser_dangerous_tool_requires_explicit_ack(self) -> None:
        svc = WorkflowTemplateService()
        with pytest.raises(ValidationException) as exc_info:
            svc.validate_steps_for_user(_user(True), [_step(mcp_tool="execute_guarantee")])
        assert exc_info.value.code == "MCP_TOOL_DANGEROUS_NOT_ACKNOWLEDGED"
        assert exc_info.value.errors.get("mcp_tool") == "execute_guarantee"

    def test_superuser_dangerous_tool_allowed_with_ack(self) -> None:
        svc = WorkflowTemplateService()
        step = _step(mcp_tool="execute_guarantee", config={CONFIG_ALLOW_DANGEROUS: True})
        assert svc.validate_steps_for_user(_user(True), [step]) is None

    def test_ack_must_be_strict_true(self) -> None:
        svc = WorkflowTemplateService()
        step = _step(mcp_tool="execute_guarantee", config={CONFIG_ALLOW_DANGEROUS: "true"})
        with pytest.raises(ValidationException):
            svc.validate_steps_for_user(_user(True), [step])

    def test_non_superuser_still_requires_superuser(self) -> None:
        svc = WorkflowTemplateService()
        step = _step(mcp_tool="execute_guarantee", config={CONFIG_ALLOW_DANGEROUS: True})
        with pytest.raises(ValidationException) as exc_info:
            svc.validate_steps_for_user(_user(False), [step])
        assert exc_info.value.code == "STEP_TYPE_REQUIRES_SUPERUSER"

    def test_low_and_medium_tools_pass_for_superuser_without_ack(self) -> None:
        svc = WorkflowTemplateService()
        steps = [_step(mcp_tool="get_case"), _step(mcp_tool="create_case_log")]
        assert svc.validate_steps_for_user(_user(True), steps) is None


class TestExecuteMcpToolGate:
    @pytest.mark.asyncio
    async def test_dangerous_tool_without_ack_raises_non_retryable(self) -> None:
        from temporalio.exceptions import ApplicationError

        import apps.workflow.temporal.activities as act_mod

        tool_fn = MagicMock(return_value={"ok": True})
        with patch.object(act_mod, "_get_mcp_tools", return_value={"execute_guarantee": tool_fn}):
            fn = act_mod.execute_mcp_tool.fn if hasattr(act_mod.execute_mcp_tool, "fn") else act_mod.execute_mcp_tool
            with pytest.raises(ApplicationError) as exc_info:
                await fn("execute_guarantee", {"case_id": 1})
        assert exc_info.value.type == "McpToolApprovalRequired"
        assert exc_info.value.non_retryable is True
        tool_fn.assert_not_called()

    @pytest.mark.asyncio
    async def test_dangerous_tool_with_ack_runs_and_strips_flag(self) -> None:
        import apps.workflow.temporal.activities as act_mod

        captured: dict[str, Any] = {}

        def fake_tool(case_id: int, **extra: Any) -> dict:
            captured.update({"case_id": case_id, **extra})
            return {"ok": True}

        fake_tool.__name__ = "execute_guarantee"

        class _FakeParallelDb:
            def __init__(self, inner: Any) -> None:
                self._inner = inner

            async def __call__(self, **kwargs: Any) -> Any:
                return self._inner(**kwargs)

        with (
            patch.object(act_mod, "_get_mcp_tools", return_value={"execute_guarantee": fake_tool}),
            patch("apps.core.infrastructure.db_workers.parallel_db", lambda f: _FakeParallelDb(f)),
        ):
            fn = act_mod.execute_mcp_tool.fn if hasattr(act_mod.execute_mcp_tool, "fn") else act_mod.execute_mcp_tool
            result = await fn("execute_guarantee", {"case_id": 7, CONFIG_ALLOW_DANGEROUS: True})

        assert result == {"ok": True}
        assert captured == {"case_id": 7}
        assert CONFIG_ALLOW_DANGEROUS not in captured

    @pytest.mark.asyncio
    async def test_low_risk_tool_runs_without_ack(self) -> None:
        import apps.workflow.temporal.activities as act_mod

        captured: dict[str, Any] = {}

        def fake_tool(case_id: int) -> dict:
            captured["case_id"] = case_id
            return {"data": {"id": case_id}}

        fake_tool.__name__ = "get_case"

        class _FakeParallelDb:
            def __init__(self, inner: Any) -> None:
                self._inner = inner

            async def __call__(self, **kwargs: Any) -> Any:
                return self._inner(**kwargs)

        with (
            patch.object(act_mod, "_get_mcp_tools", return_value={"get_case": fake_tool}),
            patch("apps.core.infrastructure.db_workers.parallel_db", lambda f: _FakeParallelDb(f)),
        ):
            fn = act_mod.execute_mcp_tool.fn if hasattr(act_mod.execute_mcp_tool, "fn") else act_mod.execute_mcp_tool
            result = await fn("get_case", {"case_id": 3})

        assert result == {"data": {"id": 3}}
        assert captured == {"case_id": 3}
