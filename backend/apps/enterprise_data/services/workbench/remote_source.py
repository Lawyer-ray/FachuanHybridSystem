"""把注册表里的外部 MCP 源接进调试工作台。

## 为什么只做一层薄适配，不当成第三个内置 provider

内置两个 provider 的价值在**业务语义归一化**（统一公司 id、风险类别、表格兜底解析）；
外部源的工具面、端点、鉴权全在 ``McpSourceSpec`` 里，新增一个源本该是「admin 里加一行」，
不该是「再写一个 provider 类」。所以这里 spec 进、``ProviderResponse`` 出，其余企业能力
（``search_companies`` 之类）**刻意不实现**：它们需要业务口径，不是「任意外部源」能回答的。

## 工具面优先读快照

``list_tools`` / ``describe_tools`` 是「看」的操作，用共享 MCP 注册期读的同一份快照
（``backend/.cache/mcp_sources/<name>.json``）就够，且完全离线；只有没有快照时才联网。
注册期绝不联网的理由见 ``mcp_server.mcp_sources.snapshot`` 的模块 docstring。
"""

from __future__ import annotations

from typing import Any

from apps.core.exceptions import ValidationException
from apps.enterprise_data.services import mcp_sources
from apps.enterprise_data.services.clients import McpToolClient
from apps.enterprise_data.services.types import ProviderResponse
from mcp_server.mcp_sources.snapshot import load_snapshot

_TRANSPORT_SSE = "sse"


class RemoteSourceProvider:
    """一条外部 MCP 源的工作台适配器（``name`` / ``transport`` 与内置 provider 同形）。"""

    def __init__(self, spec: mcp_sources.McpSourceSpec) -> None:
        self._spec = spec
        self.name = spec.name
        self.transport = spec.transport
        # 按需建 client：命中快照的离线路径连 key 都不读，调试台不该白查一次 SystemConfig。
        self._mcp_tool_client: McpToolClient | None = None

    def list_tools(self) -> list[str]:
        return [item["name"] for item in self.describe_tools() if item.get("name")]

    def describe_tools(self) -> list[dict[str, Any]]:
        """工具定义；形状与 ``McpToolClient._describe_tools_async`` 一致（工作台模板按它渲染）。"""
        snapshot = load_snapshot(self.name)
        if snapshot is not None:
            return _normalize_snapshot_tools(snapshot.get("tools"))
        return self._client().describe_tools()

    def execute_tool(self, *, tool_name: str, arguments: dict[str, Any]) -> ProviderResponse:
        normalized_tool = str(tool_name or "").strip()
        if not normalized_tool:
            raise ValidationException(
                message="tool_name 不能为空",
                code="INVALID_TOOL_NAME",
                errors={"provider": self.name},
            )
        result = self._client().call_tool(tool_name=normalized_tool, arguments=arguments)
        return ProviderResponse(
            data=result["payload"],
            raw=result["raw"],
            tool=normalized_tool,
            meta=_build_response_meta(result, transport=self.transport),
        )

    def _client(self) -> McpToolClient:
        if self._mcp_tool_client is None:
            self._mcp_tool_client = McpToolClient(
                provider_name=self.name,
                transport=self.transport,
                base_url=self._spec.endpoint_url,
                # 外部源只登记一个端点：sse 传输时它就是 SSE URL；streamable_http 下留空，
                # 免得失败后回退到同一地址再白撞一次（回退只在有独立 SSE 端点时才有意义）。
                sse_url=self._spec.endpoint_url if str(self.transport).strip().lower() == _TRANSPORT_SSE else "",
                api_key=mcp_sources.source_api_key(self._spec),
                timeout_seconds=self._spec.timeout_seconds,
            )
        return self._mcp_tool_client


# ↓↓ 由 RemoteSourceProvider 下沉的模块级纯函数（四层架构静态方法棘轮）
def _normalize_snapshot_tools(raw_tools: Any) -> list[dict[str, Any]]:
    """快照里的工具 → 工作台要的三字段；脏行直接丢（与 ``_describe_tools_async`` 同口径）。

    快照是本机运行期产物（人手改、旧版本残留都可能），所以按「外部输入」校验，
    缺名的工具没法渲染成可选项，留着只会让模板多出一行空 name。
    """
    if not isinstance(raw_tools, list):
        return []
    tools: list[dict[str, Any]] = []
    for item in raw_tools:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "") or "").strip()
        if not name:
            continue
        description = str(item.get("description", "") or "").strip()
        input_schema = item.get("input_schema")
        if not isinstance(input_schema, dict):
            input_schema = {}
        tools.append({"name": name, "description": description, "input_schema": input_schema})
    return tools


# ↓↓ 由 RemoteSourceProvider 下沉的模块级纯函数（四层架构静态方法棘轮）
def _build_response_meta(transport_result: dict[str, Any], *, transport: str) -> dict[str, Any]:
    """与内置 provider 同形的调用元信息。

    工作台的指标/历史只从这几个键读「实际传输 / 是否回退 / 耗时」，字段名必须和
    ``TianyanchaMcpProvider._build_response_meta`` 一致，否则外部源在历史表里
    永远显示成「没有 transport」。
    """
    requested_transport = str(transport_result.get("requested_transport", transport) or "").strip() or transport
    actual_transport = str(transport_result.get("transport", requested_transport) or "").strip() or requested_transport
    return {
        "transport": actual_transport,
        "requested_transport": requested_transport,
        "fallback_used": actual_transport != requested_transport,
        "duration_ms": max(0, int(transport_result.get("duration_ms", 0) or 0)),
        "attempt_count": max(1, int(transport_result.get("attempt_count", 1) or 1)),
        "api_key_pool_size": max(1, int(transport_result.get("api_key_pool_size", 1) or 1)),
        "api_key_attempt_count": max(1, int(transport_result.get("api_key_attempt_count", 1) or 1)),
        "api_key_switched": bool(transport_result.get("api_key_switched", False)),
    }


__all__ = ["RemoteSourceProvider"]
