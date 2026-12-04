"""QichachaMcpProvider 工具面探测的「单点失败」容错测试（fake client，无网络）。

背景（2026-12-04 实测）：``qichacha_history`` 子服务回 MCP 错误
「当前用户未授权使用历史信息服务」，该异常从 ``list_tools()`` 原样冒出，
``EnterpriseDataService._resolve_provider_tools`` 于是把企查查的工具列表降级成 ``[]``——
一个子服务没授权，整家 provider 看起来就没有任何能力。

这里钉死现在的口径：
- 部分 Server 失败 ⇒ 返回存活 Server 的工具并集，一次 warning 汇总失败项；
- 全部 Server 失败 ⇒ 仍然原样抛出第一个异常（全挂不该伪装成「没有工具」）。
"""

from __future__ import annotations

import logging
from typing import Any

import pytest

from apps.core.exceptions import ExternalServiceError
from apps.enterprise_data.services.providers.qichacha_mcp import _SERVER_PATHS, QichachaMcpProvider
from apps.enterprise_data.services.types import ProviderConfig

# 6 个子 Server 的真实键与顺序（company / risk / ipr / operation / executive / history）
SERVER_KEYS: tuple[str, ...] = tuple(_SERVER_PATHS)
PROVIDER_LOGGER = "apps.enterprise_data.services.providers.qichacha_mcp"


def _config() -> ProviderConfig:
    return ProviderConfig(
        name="qichacha",
        enabled=True,
        transport="streamable_http",
        base_url="http://qcc-mcp.local",
        sse_url="",
        api_key="k",
        timeout_seconds=30,
    )


class _StubServer:
    """``McpToolClient`` 的最小替身：只实现工具面探测的两个方法，并记录调用次数。"""

    def __init__(self, *, server_key: str, error: BaseException | None = None) -> None:
        self.server_key = server_key
        self.error = error
        self.list_tools_calls = 0
        self.describe_tools_calls = 0

    def list_tools(self) -> list[str]:
        self.list_tools_calls += 1
        if self.error is not None:
            raise self.error
        return [f"{self.server_key}_tool_a", f"{self.server_key}_tool_b"]

    def describe_tools(self) -> list[dict[str, Any]]:
        self.describe_tools_calls += 1
        if self.error is not None:
            raise self.error
        return [{"name": f"{self.server_key}_tool_a", "description": "", "input_schema": {}}]


def _build_provider(
    *, failing: dict[str, BaseException] | None = None
) -> tuple[QichachaMcpProvider, dict[str, _StubServer]]:
    """造一个 ``_clients`` 全被替身顶掉的 provider（顺序与 ``_SERVER_PATHS`` 一致）。"""
    provider = QichachaMcpProvider(config=_config())
    stubs = {
        server_key: _StubServer(server_key=server_key, error=(failing or {}).get(server_key))
        for server_key in SERVER_KEYS
    }
    provider._clients = stubs  # type: ignore[assignment]  # 探测工具面只用到 list_tools / describe_tools
    return provider, stubs


def _unauthorized_error(server_key: str) -> ExternalServiceError:
    """未授权子服务的**真实**失败形态。

    端上不会冒出裸 `RuntimeError`：`McpToolClient._raise_transport_error` 已把上游
    `MCPError` 归一化成 `ExternalServiceError(code="MCP_REMOTE_ERROR")`，带上上游原话。
    用真实类型才能钉住 `_PROBE_FAILURES` 那个窄口径。
    """
    return ExternalServiceError(
        message=f"qichacha_{server_key} 上游拒绝：当前用户未授权使用历史信息服务",
        code="MCP_REMOTE_ERROR",
        errors={"provider": f"qichacha_{server_key}", "remote_message": "当前用户未授权使用历史信息服务"},
    )


class TestListToolsPartialFailure:
    def test_one_server_failing_returns_union_of_the_other_five(self) -> None:
        provider, stubs = _build_provider(failing={"history": _unauthorized_error("history")})

        tools = provider.list_tools()

        expected = [
            name
            for server_key in SERVER_KEYS
            if server_key != "history"
            for name in (f"{server_key}_tool_a", f"{server_key}_tool_b")
        ]
        assert tools == expected
        # 6 个 Server 都要试过：失败的也要记调用，不许提前 break
        assert [stub.list_tools_calls for stub in stubs.values()] == [1] * len(SERVER_KEYS)

    def test_all_servers_failing_raises_first_error_instead_of_returning_empty(self) -> None:
        failing = {
            server_key: ExternalServiceError(message=f"{server_key} 网络连接失败", code="MCP_NETWORK_ERROR")
            for server_key in SERVER_KEYS
        }
        provider, stubs = _build_provider(failing=failing)

        # 全挂 = provider 整体不可用，必须继续向上抛（第一个 Server 的异常）
        with pytest.raises(ExternalServiceError, match=f"{SERVER_KEYS[0]} 网络连接失败"):
            provider.list_tools()

        assert [stub.list_tools_calls for stub in stubs.values()] == [1] * len(SERVER_KEYS)


class TestDescribeToolsPartialFailure:
    def test_one_server_failing_returns_union_of_the_other_five(self) -> None:
        provider, stubs = _build_provider(failing={"history": _unauthorized_error("history")})

        descriptions = provider.describe_tools()

        assert [item["name"] for item in descriptions] == [
            f"{server_key}_tool_a" for server_key in SERVER_KEYS if server_key != "history"
        ]
        assert [stub.describe_tools_calls for stub in stubs.values()] == [1] * len(SERVER_KEYS)

    def test_all_servers_failing_raises_first_error_instead_of_returning_empty(self) -> None:
        failing = {
            server_key: ExternalServiceError(message=f"{server_key} 网络连接失败", code="MCP_NETWORK_ERROR")
            for server_key in SERVER_KEYS
        }
        provider, _ = _build_provider(failing=failing)

        with pytest.raises(ExternalServiceError, match=f"{SERVER_KEYS[0]} 网络连接失败"):
            provider.describe_tools()


class TestPartialFailureWarning:
    def test_list_tools_logs_one_warning_summarising_failed_servers(self, caplog: pytest.LogCaptureFixture) -> None:
        provider, _ = _build_provider(failing={"history": _unauthorized_error("history")})

        with caplog.at_level(logging.WARNING, logger=PROVIDER_LOGGER):
            provider.list_tools()

        warnings = [record for record in caplog.records if record.levelno >= logging.WARNING]
        assert len(warnings) == 1
        record = warnings[0]
        assert record.provider == "qichacha"  # type: ignore[attr-defined]
        assert record.action == "list_tools"  # type: ignore[attr-defined]
        assert record.failed_servers == ["history"]  # type: ignore[attr-defined]
        assert record.succeeded_count == 5  # type: ignore[attr-defined]
        assert record.total_count == 6  # type: ignore[attr-defined]
        # 失败原因必须来自 _describe_exception（带异常类名 + 原文），不能只剩 server 名
        assert "ExternalServiceError" in caplog.text
        assert "当前用户未授权使用历史信息服务" in caplog.text

    def test_describe_tools_warning_is_tagged_with_describe_action(self, caplog: pytest.LogCaptureFixture) -> None:
        provider, _ = _build_provider(failing={"history": _unauthorized_error("history")})

        with caplog.at_level(logging.WARNING, logger=PROVIDER_LOGGER):
            provider.describe_tools()

        warnings = [record for record in caplog.records if record.levelno >= logging.WARNING]
        assert len(warnings) == 1
        assert warnings[0].action == "describe_tools"  # type: ignore[attr-defined]
        assert warnings[0].failed_servers == ["history"]  # type: ignore[attr-defined]

    def test_no_warning_when_every_server_answers(self, caplog: pytest.LogCaptureFixture) -> None:
        provider, _ = _build_provider()

        with caplog.at_level(logging.WARNING, logger=PROVIDER_LOGGER):
            provider.list_tools()

        assert [record for record in caplog.records if record.levelno >= logging.WARNING] == []

    def test_anyio_taskgroup_failure_is_also_skipped(self) -> None:
        """真实链路里 anyio 把异常裹成 ExceptionGroup，这层也必须被跳过。"""
        group = ExceptionGroup(
            "unhandled errors in a TaskGroup",
            [
                ExternalServiceError(
                    message="qichacha_history 上游拒绝：当前用户未授权使用历史信息服务", code="MCP_REMOTE_ERROR"
                )
            ],
        )
        provider, _ = _build_provider(failing={"history": group})

        tools = provider.list_tools()

        assert "history_tool_a" not in tools
        assert "company_tool_a" in tools
        assert provider.last_tool_probe_warnings and "history" in provider.last_tool_probe_warnings[0]

    def test_all_healthy_clears_previous_warnings(self) -> None:
        """降级痕迹不许粘住：下一次全好就必须回到空元组。"""
        provider, stubs = _build_provider(failing={"history": _unauthorized_error("history")})
        provider.list_tools()
        assert provider.last_tool_probe_warnings

        stubs["history"].error = None
        provider.list_tools()

        assert provider.last_tool_probe_warnings == ()
