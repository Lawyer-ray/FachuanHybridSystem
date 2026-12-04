"""EnterpriseProviderRegistry 的 transport 选源回归（S33-08）。

企查查 6 个 MCP Server 端点全是 /stream，没有 SSE 端点，所以 transport 必须钉死
streamable_http、sse_url 必须为空；天眼查仍由 TIANYANCHA_MCP_TRANSPORT 决定。
`list_providers()` 报出去的 transport 必须与 `get_provider()` 真正交给 client 的一致。
"""

from __future__ import annotations

import pytest

from apps.enterprise_data.services import provider_registry as provider_registry_module
from apps.enterprise_data.services.provider_registry import EnterpriseProviderRegistry
from apps.enterprise_data.services.types import ProviderConfig


class _StubConfigService:
    """按 key 返值的 SystemConfigService 替身，避免测试触 DB。"""

    def __init__(self, values: dict[str, str]) -> None:
        self._values = values

    def get_value(self, key: str, default: str = "") -> str:
        return self._values.get(key, default)


def _registry(**values: str) -> EnterpriseProviderRegistry:
    return EnterpriseProviderRegistry(config_service=_StubConfigService(values))


def test_qichacha_transport_stays_streamable_http_when_tianyancha_transport_is_sse() -> None:
    """TIANYANCHA_MCP_TRANSPORT=sse 不得顺手把企查查 6 个 client 也切成 sse。"""
    registry = _registry(
        TIANYANCHA_MCP_TRANSPORT="sse",
        QCC_MCP_API_KEY="qcc-key",  # pragma: allowlist secret
    )

    provider = registry.get_provider("qichacha")

    assert provider.transport == "streamable_http"
    assert {client._transport for client in provider._clients.values()} == {"streamable_http"}


def test_qichacha_provider_config_has_streamable_http_and_empty_sse_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """企查查的 ProviderConfig：transport 钉死，sse_url 为空串（无 SSE 端点）。"""
    captured: dict[str, ProviderConfig] = {}

    class _RecordingQichachaProvider:
        # get_provider() 先用类名属性做分支判定，替身必须同名
        name = "qichacha"

        def __init__(self, *, config: ProviderConfig) -> None:
            captured["config"] = config

    monkeypatch.setattr(provider_registry_module, "QichachaMcpProvider", _RecordingQichachaProvider)
    registry = _registry(
        TIANYANCHA_MCP_TRANSPORT="sse",
        TIANYANCHA_MCP_SSE_URL="https://mcp.tianyancha.com/sse",
        QCC_MCP_API_KEY="qcc-key",  # pragma: allowlist secret
    )

    registry.get_provider("qichacha")

    config = captured["config"]
    assert config.transport == "streamable_http"
    assert config.sse_url == ""


@pytest.mark.parametrize("configured_transport", ["streamable_http", "sse"])
def test_tianyancha_still_follows_tianyancha_mcp_transport(configured_transport: str) -> None:
    """天眼查保持原行为：transport 与 sse 端点都来自 TIANYANCHA_MCP_* 配置。"""
    registry = _registry(
        TIANYANCHA_MCP_TRANSPORT=configured_transport,
        TIANYANCHA_MCP_SSE_URL="https://mcp.tianyancha.com/sse",
        TIANYANCHA_MCP_API_KEY="tyc-key",  # pragma: allowlist secret
    )

    provider = registry.get_provider("tianyancha")

    assert provider.transport == configured_transport
    assert provider._client._transport == configured_transport
    assert provider._client._sse_url == "https://mcp.tianyancha.com/sse"


@pytest.mark.parametrize("configured_transport", ["streamable_http", "sse"])
def test_list_providers_reports_the_transport_each_provider_actually_uses(configured_transport: str) -> None:
    """描述与行为同口径：list_providers() 报的 transport 等于 get_provider() 造出来的。"""
    registry = _registry(
        TIANYANCHA_MCP_TRANSPORT=configured_transport,
        TIANYANCHA_MCP_API_KEY="tyc-key",  # pragma: allowlist secret
        QCC_MCP_API_KEY="qcc-key",  # pragma: allowlist secret
    )

    described = {descriptor.name: descriptor.transport for descriptor in registry.list_providers()}

    assert described["tianyancha"] == registry.get_provider("tianyancha").transport
    assert described["qichacha"] == registry.get_provider("qichacha").transport
    assert described["qichacha"] == "streamable_http"
