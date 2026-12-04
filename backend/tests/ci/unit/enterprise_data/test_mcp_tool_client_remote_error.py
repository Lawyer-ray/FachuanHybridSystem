"""上游 MCP 拒绝（如企查查「当前用户未授权使用历史信息服务」）必须原样透出。

## 背景（2026-12-04 企业搜索 5090 事故的最后一处信息损失）

企查查的 ``history`` 子服务对当前账号返回 JSON-RPC error，MCP SDK 于是抛
``mcp.shared.exceptions.MCPError(400, "当前用户未授权使用历史信息服务")``；它从 anyio 的
``TaskGroup`` 里冒出来，被裹成两层 ``ExceptionGroup``。而
``McpToolClient._raise_transport_error`` 之前只按类型扫四轮
（业务异常 / ``HTTPStatusError`` / ``TimeoutException`` / ``ConnectError``），
``MCPError`` 四轮都不匹配，于是落到兜底：用户唯一能照着做的那句
「当前用户未授权使用历史信息服务」被压成 ``MCP_TRANSPORT_ERROR / 调用异常``。

同一条兜底路径还有第二处噪声：``logger.exception`` 并不在 ``except`` 块里
（``_run_transport_attempts`` 早已返回），日志里只留下 ``NoneType: None``。

本测试锁四条契约：

1. ``MCPError``（无论是否被 ``ExceptionGroup`` 包裹）→ ``MCP_REMOTE_ERROR``，远端原文可见；
2. 其它未知异常仍走 ``MCP_TRANSPORT_ERROR`` 兜底（不静默改既有契约）；
3. 兜底日志是 ``warning`` + 真实原因摘要，不再是 ``NoneType: None``；
4. ``MCPError`` 不隔离传输——语义拒绝不是传输故障。
"""

from __future__ import annotations

import pytest
from mcp.shared.exceptions import MCPError

from apps.core.exceptions import ExternalServiceError
from apps.enterprise_data.services.clients.mcp_tool_client import McpToolClient, _describe_exception

_REMOTE_MESSAGE = "当前用户未授权使用历史信息服务"


def _make_client() -> McpToolClient:
    return McpToolClient(
        provider_name="qichacha",
        transport="streamable_http",
        base_url="https://mcp.qcc.com/mcp",
        sse_url="https://mcp.qcc.com/sse",
        api_key="key",  # pragma: allowlist secret —— 单测桩值，不是真 key
    )


def _grouped(*exceptions: BaseException) -> ExceptionGroup:
    return ExceptionGroup("unhandled errors in a TaskGroup", list(exceptions))


# ── 1. MCPError → MCP_REMOTE_ERROR ───────────────────────────────────────────


class TestRemoteErrorIsNotSwallowed:
    def test_mcp_error_inside_taskgroup_becomes_remote_error(self) -> None:
        """线上真实形态：MCPError 埋在两层 ExceptionGroup 里。"""
        exc = _grouped(_grouped(MCPError(400, _REMOTE_MESSAGE)))

        with pytest.raises(ExternalServiceError) as caught:
            _make_client()._raise_transport_error(action="history", exc=exc)

        error = caught.value
        assert error.code == "MCP_REMOTE_ERROR"
        assert error.message == f"qichacha 上游拒绝：{_REMOTE_MESSAGE}"
        assert _REMOTE_MESSAGE in str(error)
        assert error.errors["remote_message"] == _REMOTE_MESSAGE
        assert error.errors["remote_code"] == 400
        assert error.errors["provider"] == "qichacha"
        assert error.errors["action"] == "history"

    def test_plain_mcp_error_becomes_remote_error(self) -> None:
        exc = MCPError(403, _REMOTE_MESSAGE)

        with pytest.raises(ExternalServiceError) as caught:
            _make_client()._raise_transport_error(action="history", exc=exc)

        error = caught.value
        assert error.code == "MCP_REMOTE_ERROR"
        assert _REMOTE_MESSAGE in str(error)
        assert error.errors["remote_message"] == _REMOTE_MESSAGE
        assert error.errors["remote_code"] == 403

    def test_raise_keeps_cause_chain(self) -> None:
        exc = _grouped(MCPError(400, _REMOTE_MESSAGE))

        with pytest.raises(ExternalServiceError) as caught:
            _make_client()._raise_transport_error(action="history", exc=exc)

        assert caught.value.__cause__ is exc

    def test_unknown_exception_still_falls_back_to_transport_error(self) -> None:
        """对照：不动兜底契约，普通异常依旧是 MCP_TRANSPORT_ERROR。"""
        exc = _grouped(RuntimeError("boom"))

        with pytest.raises(ExternalServiceError) as caught:
            _make_client()._raise_transport_error(action="history", exc=exc)

        assert caught.value.code == "MCP_TRANSPORT_ERROR"


# ── 2. 兜底日志：warning + 真因，不再 NoneType: None ─────────────────────────


class TestFallbackLogCarriesCause:
    @staticmethod
    def _spy(monkeypatch: pytest.MonkeyPatch, method: str) -> list[tuple[tuple[object, ...], dict[str, object]]]:
        captured: list[tuple[tuple[object, ...], dict[str, object]]] = []

        def _record(*args: object, **kwargs: object) -> None:
            captured.append((args, kwargs))

        monkeypatch.setattr(f"apps.enterprise_data.services.clients.mcp_tool_client.logger.{method}", _record)
        return captured

    def test_fallback_logs_warning_with_described_cause(self, monkeypatch: pytest.MonkeyPatch) -> None:
        warning_calls = self._spy(monkeypatch, "warning")
        exception_calls = self._spy(monkeypatch, "exception")

        exc = _grouped(RuntimeError("kaboom"))
        with pytest.raises(ExternalServiceError):
            _make_client()._raise_transport_error(action="history", exc=exc)

        assert len(warning_calls) == 1
        args, kwargs = warning_calls[0]
        assert args == ("MCP transport failed: %s", "RuntimeError: kaboom")
        assert kwargs["extra"] == {"provider": "qichacha", "action": "history", "error_type": "ExceptionGroup"}
        # 不在 except 块里的 logger.exception 只会打 NoneType: None，已删掉。
        assert exception_calls == []


# ── 3. 传输隔离：语义拒绝不是传输故障 ───────────────────────────────────────


class TestQuarantineIgnoresRemoteRejection:
    def test_mcp_error_inside_taskgroup_does_not_quarantine(self) -> None:
        exc = _grouped(_grouped(MCPError(400, _REMOTE_MESSAGE)))
        assert _make_client()._should_quarantine_transport(transport="streamable_http", exc=exc) is False

    def test_plain_value_error_still_quarantines(self) -> None:
        """对照：既有契约——非网络类未知错误仍然隔离主传输。"""
        assert _make_client()._should_quarantine_transport(transport="streamable_http", exc=ValueError("x")) is True


# ── 4. 异常摘要：MCPError 只输出 .message，不输出元组 repr ───────────────────


class TestDescribeException:
    def test_mcp_error_renders_message_not_tuple_repr(self) -> None:
        assert _describe_exception(MCPError(400, _REMOTE_MESSAGE)) == f"MCPError: {_REMOTE_MESSAGE}"

    def test_mcp_error_inside_taskgroup_still_renders_message(self) -> None:
        exc = _grouped(_grouped(MCPError(400, _REMOTE_MESSAGE)))
        assert _describe_exception(exc) == f"MCPError: {_REMOTE_MESSAGE}"

    def test_other_exception_keeps_previous_rendering(self) -> None:
        assert _describe_exception(RuntimeError("kaboom")) == "RuntimeError: kaboom"
