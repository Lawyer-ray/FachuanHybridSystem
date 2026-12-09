"""外部 MCP 源接入调试工作台 + 「鉴权失败」的语义映射。

## 锁的两组契约

1. **上游 JSON-RPC 鉴权拒绝必须长成 ``AuthenticationError``**：jufa案例鉴权失败是
   HTTP 200 + ``code=-32001`` + ``data.error_code=AUTH_TOKEN_INVALID``（不是 HTTP 401）。
   只有翻译成 ``AuthenticationError``，Key 池才会换下一个 key、把死 key 熔断 1 小时；
   其余 ``MCPError`` 继续走 ``MCP_REMOTE_ERROR``（既有契约，一条都不放宽）。
2. **工作台能调试任意已注册的外部 MCP 源**：``list_providers`` 追加外部源，
   ``provider=<外部源名>`` 的 describe/execute 走 ``RemoteSourceProvider``；工具面优先读
   离线快照，只有没有快照时才联网。

断言里出现的 key 全是单测桩值，没有任何真实凭据。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from mcp.shared.exceptions import MCPError

from apps.core.exceptions import AuthenticationError, ExternalServiceError, ValidationException
from apps.enterprise_data.services import mcp_sources
from apps.enterprise_data.services.clients.mcp_tool_client import McpToolClient
from apps.enterprise_data.services.mcp_sources import McpSourceSpec
from apps.enterprise_data.services.types import ProviderResponse
from apps.enterprise_data.services.workbench import remote_source as remote_source_module
from apps.enterprise_data.services.workbench import service as workbench_service_module
from apps.enterprise_data.services.workbench.remote_source import RemoteSourceProvider
from apps.enterprise_data.services.workbench.service import McpWorkbenchService

#: 单测桩值：不是真 key，断言里也只出现这一个假串。
_FAKE_API_KEY = "unit-test-placeholder-key"  # pragma: allowlist secret
_SECOND_FAKE_API_KEY = "unit-test-second-key"  # pragma: allowlist secret
_AUTH_MESSAGE = "token invalid"


# ── 公共桩 ──────────────────────────────────────────────────────────────────


def _make_client(*, api_keys: tuple[str, ...] = (_FAKE_API_KEY,)) -> McpToolClient:
    return McpToolClient(
        provider_name="jufa-case",
        transport="streamable_http",
        base_url="https://mcp.example.invalid/jufa/mcp",
        sse_url="",
        api_key=api_keys[0],
        api_keys=list(api_keys),
    )


def _auth_rejection(*, code: int = -32001) -> MCPError:
    return MCPError(code=code, message=_AUTH_MESSAGE, data={"error_code": "AUTH_TOKEN_INVALID"})


def _grouped(*exceptions: BaseException) -> ExceptionGroup:
    return ExceptionGroup("unhandled errors in a TaskGroup", list(exceptions))


def _make_spec(**overrides: Any) -> McpSourceSpec:
    values: dict[str, Any] = {
        "name": "jufa-case",
        "display_name": "聚法案例",  # privacy-allow 公开数据供应商（非当事人/客户）
        "family": "legal_research",
        "endpoint_url": "https://mcp.example.invalid/jufa/mcp",
        "transport": "streamable_http",
        "api_key_config_key": "JUFA_CASE_MCP_API_KEY",  # pragma: allowlist secret
        "tool_prefix": "jufa_case",
        "enabled": True,
        "risk_level": "low",
        "timeout_seconds": 60,
        "page_size_cap": 5,
        "tool_allowlist": (),
        "description": "jufa案例外部 MCP 源（单测桩）",
    }
    values.update(overrides)
    return McpSourceSpec(**values)


class _FakeMcpToolClient:
    """替代真联网客户端：记录构造参数、回固定 payload（任何网络访问都是测试失败）。"""

    instances: list[_FakeMcpToolClient] = []

    def __init__(self, **kwargs: Any) -> None:
        self.init_kwargs = dict(kwargs)
        type(self).instances.append(self)

    def describe_tools(self) -> list[dict[str, Any]]:
        return [{"name": "search_cases", "description": "案例检索", "input_schema": {"type": "object"}}]

    def list_tools(self) -> list[str]:
        return [item["name"] for item in self.describe_tools()]

    def call_tool(self, *, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return {
            "payload": {"items": [{"case_no": "（样例）"}]},
            "raw": {"is_error": False},
            "transport": "streamable_http",
            "requested_transport": "streamable_http",
            "duration_ms": 12,
            "attempt_count": 1,
            "api_key_pool_size": 1,
            "api_key_attempt_count": 1,
            "api_key_switched": False,
        }


def _make_registry_rejecting_external_names() -> MagicMock:
    registry = MagicMock()
    registry.get_default_provider_name.return_value = "tianyancha"
    registry.get_provider.side_effect = ValidationException(
        message="不支持的企业数据提供商: jufa-case",
        code="UNSUPPORTED_PROVIDER",
        errors={"provider": "jufa-case"},
    )
    return registry


def _snapshot_payload(name: str) -> dict[str, Any]:
    return {
        "source": name,
        "synced_at": "2026-12-09T00:00:00+00:00",
        "tools": [
            {"name": "search_cases", "description": " 案例检索 ", "input_schema": {"type": "object"}},
            {"name": "", "description": "缺名行应被丢弃", "input_schema": {}},
            "not-a-tool-dict",
        ],
    }


# ── 1. MCPError(-32001 / AUTH_TOKEN_INVALID) → AuthenticationError ──────────


class TestRemoteAuthRejectionTranslation:
    def test_minus_32001_inside_taskgroup_becomes_authentication_error(self) -> None:
        """线上真实形态：MCPError 埋在两层 ExceptionGroup 里。"""
        client = _make_client()

        with pytest.raises(AuthenticationError) as caught:
            client._raise_transport_error(
                action="call_tool:search_cases",
                exc=_grouped(_grouped(_auth_rejection())),
            )

        error = caught.value
        assert error.code == "MCP_AUTH_ERROR"
        assert error.errors["provider"] == "jufa-case"
        assert error.errors["action"] == "call_tool:search_cases"
        assert error.errors["remote_code"] == -32001
        assert error.errors["remote_error_code"] == "AUTH_TOKEN_INVALID"
        assert _AUTH_MESSAGE in str(error)
        # key 本体绝不进异常 / 结构化错误（日志同理，只打 provider + 上游原话）。
        assert _FAKE_API_KEY not in str(error)
        assert _FAKE_API_KEY not in repr(error.errors)

    def test_data_error_code_alone_is_enough(self) -> None:
        """有的网关 code 不是 -32001，但 data.error_code 是同一个信号。"""
        client = _make_client()

        with pytest.raises(AuthenticationError) as caught:
            client._raise_transport_error(
                action="call_tool:search_cases",
                exc=_auth_rejection(code=400),
            )

        assert caught.value.code == "MCP_AUTH_ERROR"
        assert caught.value.errors["remote_error_code"] == "AUTH_TOKEN_INVALID"

    def test_other_mcp_error_keeps_remote_error_contract(self) -> None:
        """对照：非鉴权的上游拒绝仍是 MCP_REMOTE_ERROR，原文可见（既有契约不放宽）。"""
        client = _make_client()
        remote_message = "当前用户未授权使用历史信息服务"

        with pytest.raises(ExternalServiceError) as caught:
            client._raise_transport_error(
                action="call_tool:search_cases",
                exc=_grouped(MCPError(403, remote_message)),
            )

        assert caught.value.code == "MCP_REMOTE_ERROR"
        assert caught.value.errors["remote_message"] == remote_message

    def test_auth_rejection_switches_api_key_and_does_not_for_other_remote_error(self) -> None:
        client = _make_client()

        assert client._should_switch_api_key(_grouped(_auth_rejection())) is True
        assert client._should_switch_api_key(_grouped(MCPError(403, "未授权使用历史信息服务"))) is False

    def test_auth_rejection_marks_key_auth_failed(self) -> None:
        client = _make_client()
        client._api_key_pool = MagicMock()

        client._mark_api_key_failure(api_key=_FAKE_API_KEY, exc=_grouped(_auth_rejection()))

        client._api_key_pool.mark_auth_failed.assert_called_once_with(_FAKE_API_KEY)

    def test_dead_key_failover_reaches_next_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """死 key（-32001）必须真的换到下一个 key，而不是第一次失败就收工。"""
        client = _make_client(api_keys=(_FAKE_API_KEY, _SECOND_FAKE_API_KEY))
        monkeypatch.setattr(client._api_key_pool, "ordered_keys", lambda: [_FAKE_API_KEY, _SECOND_FAKE_API_KEY])
        calls: list[str] = []

        def operation(api_key: str, transport: str) -> str:
            calls.append(api_key)
            if api_key == _FAKE_API_KEY:
                raise _grouped(_auth_rejection())
            return "ok"

        result, meta = client._execute_with_api_key_failover(
            action="call_tool:search_cases",
            operation=operation,
        )

        assert result == "ok"
        assert calls == [_FAKE_API_KEY, _SECOND_FAKE_API_KEY]
        assert meta["api_key_switched"] is True


# ── 2. RemoteSourceProvider：快照优先、按需联网、ProviderResponse 同形 ──────


class TestRemoteSourceProvider:
    def test_describe_tools_prefers_snapshot_without_network(self, monkeypatch: pytest.MonkeyPatch) -> None:
        provider = RemoteSourceProvider(_make_spec())
        monkeypatch.setattr(remote_source_module, "load_snapshot", lambda name: _snapshot_payload(name))

        def _no_network(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError("有快照时不该构造联网客户端")

        monkeypatch.setattr(remote_source_module, "McpToolClient", _no_network)

        assert provider.describe_tools() == [
            {"name": "search_cases", "description": "案例检索", "input_schema": {"type": "object"}}
        ]
        assert provider.list_tools() == ["search_cases"]

    def test_describe_tools_without_snapshot_uses_client(self, monkeypatch: pytest.MonkeyPatch) -> None:
        spec = _make_spec(transport="sse")
        provider = RemoteSourceProvider(spec)
        _FakeMcpToolClient.instances = []
        monkeypatch.setattr(remote_source_module, "load_snapshot", lambda name: None)
        monkeypatch.setattr(remote_source_module, "McpToolClient", _FakeMcpToolClient)
        monkeypatch.setattr(mcp_sources, "source_api_key", lambda spec: _FAKE_API_KEY)

        assert provider.list_tools() == ["search_cases"]

        (client,) = _FakeMcpToolClient.instances
        assert client.init_kwargs["provider_name"] == "jufa-case"
        assert client.init_kwargs["transport"] == "sse"
        assert client.init_kwargs["base_url"] == spec.endpoint_url
        # sse 传输只有一个端点：它同时就是 SSE URL。
        assert client.init_kwargs["sse_url"] == spec.endpoint_url
        assert client.init_kwargs["api_key"] == _FAKE_API_KEY
        assert client.init_kwargs["timeout_seconds"] == 60

    def test_execute_tool_returns_provider_response(self, monkeypatch: pytest.MonkeyPatch) -> None:
        provider = RemoteSourceProvider(_make_spec())
        _FakeMcpToolClient.instances = []
        monkeypatch.setattr(remote_source_module, "McpToolClient", _FakeMcpToolClient)
        monkeypatch.setattr(mcp_sources, "source_api_key", lambda spec: _FAKE_API_KEY)

        response = provider.execute_tool(tool_name="search_cases", arguments={"query": "（样例）"})

        assert isinstance(response, ProviderResponse)
        assert response.tool == "search_cases"
        assert response.data == {"items": [{"case_no": "（样例）"}]}
        assert response.raw == {"is_error": False}
        # 工作台的指标 / 历史从这几个键读传输与耗时，必须与内置 provider 同形。
        assert response.meta["transport"] == "streamable_http"
        assert response.meta["requested_transport"] == "streamable_http"
        assert response.meta["fallback_used"] is False
        assert response.meta["duration_ms"] == 12

    def test_execute_tool_rejects_blank_tool_name(self) -> None:
        provider = RemoteSourceProvider(_make_spec())

        with pytest.raises(ValidationException) as caught:
            provider.execute_tool(tool_name="   ", arguments={})

        assert caught.value.code == "INVALID_TOOL_NAME"


# ── 3. 工作台：provider=jufa-case 路由到外部源 ─────────────────────────────


class TestWorkbenchResolvesExternalSource:
    def test_resolve_provider_returns_remote_source_provider(self, monkeypatch: pytest.MonkeyPatch) -> None:
        spec = _make_spec()
        monkeypatch.setattr(mcp_sources, "get_source", lambda name: spec if name == spec.name else None)
        service = McpWorkbenchService(registry=_make_registry_rejecting_external_names(), enforce_superuser=False)

        provider = service._resolve_provider("jufa-case")

        assert isinstance(provider, RemoteSourceProvider)
        assert provider.name == "jufa-case"
        assert provider.transport == "streamable_http"

    def test_unknown_name_keeps_original_validation_exception(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(mcp_sources, "get_source", lambda name: None)
        service = McpWorkbenchService(registry=_make_registry_rejecting_external_names(), enforce_superuser=False)

        with pytest.raises(ValidationException) as caught:
            service._resolve_provider("jufa-case")

        assert caught.value.code == "UNSUPPORTED_PROVIDER"

    def test_describe_tools_serves_external_source_from_snapshot(self, monkeypatch: pytest.MonkeyPatch) -> None:
        spec = _make_spec()
        monkeypatch.setattr(mcp_sources, "get_source", lambda name: spec)
        monkeypatch.setattr(remote_source_module, "load_snapshot", lambda name: _snapshot_payload(name))
        _FakeMcpToolClient.instances = []
        monkeypatch.setattr(remote_source_module, "McpToolClient", _FakeMcpToolClient)
        monkeypatch.setattr(McpWorkbenchService, "_load_samples_batch", lambda self, *, provider, tool_names: {})
        cache_stub = MagicMock()
        cache_stub.get.return_value = None
        monkeypatch.setattr(workbench_service_module, "cache", cache_stub)

        service = McpWorkbenchService(registry=_make_registry_rejecting_external_names(), enforce_superuser=False)
        described = service.describe_tools(provider="jufa-case", actor_is_superuser=True)

        assert described["provider"] == "jufa-case"
        assert described["transport"] == "streamable_http"
        assert [tool["name"] for tool in described["tools"]] == ["search_cases"]
        assert _FakeMcpToolClient.instances == []

    def test_execute_tool_routes_to_external_source(self, monkeypatch: pytest.MonkeyPatch) -> None:
        spec = _make_spec()
        monkeypatch.setattr(mcp_sources, "get_source", lambda name: spec)
        monkeypatch.setattr(mcp_sources, "source_api_key", lambda spec: _FAKE_API_KEY)
        _FakeMcpToolClient.instances = []
        monkeypatch.setattr(remote_source_module, "McpToolClient", _FakeMcpToolClient)
        monkeypatch.setattr(workbench_service_module, "cache", MagicMock())

        service = McpWorkbenchService(
            registry=_make_registry_rejecting_external_names(),
            enforce_superuser=False,
            persist_history=False,
        )
        service._metrics = MagicMock()
        service._metrics.record.return_value = {}

        payload = service.execute_tool(
            provider="jufa-case",
            tool_name="search_cases",
            arguments={"query": "（样例）"},
            actor_username="tester",
            actor_is_superuser=True,
        )

        assert payload["provider"] == "jufa-case"
        assert payload["tool"] == "search_cases"
        assert payload["data"] == {"items": [{"case_no": "（样例）"}]}
        (client,) = _FakeMcpToolClient.instances
        assert client.init_kwargs["provider_name"] == "jufa-case"
        assert client.init_kwargs["api_key"] == _FAKE_API_KEY


# ── 4. 工作台：下拉里追加外部源 ────────────────────────────────────────────


class TestWorkbenchListsExternalSources:
    def test_list_providers_appends_registered_external_sources(self, monkeypatch: pytest.MonkeyPatch) -> None:
        spec = _make_spec(enabled=False)

        def _fake_list_sources(*, only_enabled: bool = True, refresh: bool = False) -> list[McpSourceSpec]:
            return [spec] if not only_enabled else []

        monkeypatch.setattr(mcp_sources, "list_sources", _fake_list_sources)
        registry = _make_registry_rejecting_external_names()
        registry.list_providers.return_value = [
            SimpleNamespace(
                name="tianyancha",
                enabled=True,
                is_default=True,
                transport="streamable_http",
                capabilities=["search_companies"],
                note="",
            )
        ]
        service = McpWorkbenchService(registry=registry, enforce_superuser=False)

        providers = service.list_providers()

        assert [item["name"] for item in providers] == ["tianyancha", "jufa-case"]
        # 内置 provider 的键集保持原样（模板按现有键渲染），只有外部源多一个 note。
        assert providers[0] == {
            "name": "tianyancha",
            "enabled": True,
            "is_default": True,
            "transport": "streamable_http",
            "capabilities": ["search_companies"],
        }
        assert providers[1] == {
            "name": "jufa-case",
            "enabled": False,
            "is_default": False,
            "transport": "streamable_http",
            "capabilities": [],
            "note": "外部 MCP 数据源",
        }
