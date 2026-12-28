"""pydantic-ai 外部自定义 MCP 挂载层：按律师隔离、默认懒加载、三档审批策略与四道出参守卫。

- 每个外部 MCP 服务独立连接，单服务连接失败只打 warning 降级，绝不连坐内置法穿 MCP 或整轮对话；
- 工具名统一挂 ``ext_<slug>__<tool>`` 前缀，物理杜绝与内置法穿工具名冲突；
- 默认 ``lazy_load=True``（``defer_loading=True``）走 ``ToolSearch`` 按需加载，避免撑爆上下文；
- 权限三档严格落实：
  - ``confirm_writes``（默认）：显式 ``readOnlyHint=True`` 且低风险工具直通，其余写/未知/高风险工具均弹审批；
  - ``confirm_all``：该外部 MCP 全部工具每次调用均弹审批；
  - ``allow_all``：用户已显式放开该外部 MCP 全部权限，直接免审批执行（除非会话/Bot 强制 ``ask_all``）。
"""

from __future__ import annotations

import contextlib
import logging
from dataclasses import dataclass, field, replace
from typing import Any

from asgiref.sync import sync_to_async

from ..services.approval import RiskLevel, classify_risk
from ..services.mcp_servers import RuntimeExternalMcpSpec, resolve_runtime_servers
from .base import RunContext
from .pydantic_ai_mcp import guard_tool_result

logger = logging.getLogger(__name__)

EXTERNAL_MCP_INIT_TIMEOUT_SECONDS = 15.0
EXTERNAL_MCP_READ_TIMEOUT_SECONDS = 60.0


def is_external_tool_name(tool_name: str) -> bool:
    """判定工具名是否来自外部自定义 MCP（``ext_<slug>__<name>``）。"""
    return tool_name.startswith("ext_") and "__" in tool_name


def _tool_annotations_dict(tool_def: Any) -> dict[str, Any] | None:
    """从 Pydantic AI ``ToolDefinition`` 读取可选 MCP 注解字典。"""
    metadata = getattr(tool_def, "metadata", None)
    if isinstance(metadata, dict):
        annotations = metadata.get("annotations")
        if isinstance(annotations, dict):
            return annotations
        if any(k in metadata for k in ("readOnlyHint", "read_only_hint", "destructiveHint", "openWorldHint")):
            return metadata
    annotations = getattr(tool_def, "annotations", None)
    if isinstance(annotations, dict):
        return annotations
    if annotations is not None:
        out: dict[str, Any] = {}
        for attr in (
            "readOnlyHint",
            "read_only_hint",
            "destructiveHint",
            "destructive_hint",
            "openWorldHint",
            "open_world_hint",
        ):
            val = getattr(annotations, attr, None)
            if val is not None:
                out[attr] = val
        return out or None
    return None


def _is_explicitly_read_only(tool_def: Any) -> bool:
    annotations = _tool_annotations_dict(tool_def)
    if not annotations:
        return False
    return bool(annotations.get("readOnlyHint") is True or annotations.get("read_only_hint") is True)


def external_tool_needs_approval(
    spec: RuntimeExternalMcpSpec,
    tool_def: Any,
    tool_args: dict[str, Any],
    *,
    ctx_ask_all: bool = False,
) -> bool:
    """判定外部 MCP 的单次工具调用是否需要人工确认。"""
    if ctx_ask_all:
        return True
    mode = (spec.approval_mode or "confirm_writes").strip().lower()
    if mode == "allow_all":
        return False
    if mode == "confirm_all":
        return True
    # confirm_writes（默认）：仅显式声明只读且经风险分类为 LOW 的工具直通，其余均需确认。
    annotations = _tool_annotations_dict(tool_def)
    name = str(getattr(tool_def, "name", "") or "")
    risk = classify_risk(name, tool_args, annotations=annotations)
    if _is_explicitly_read_only(tool_def) and risk == RiskLevel.LOW:
        return False
    return True


async def _guarded_external_process_tool_call(
    _ctx: Any,
    call_tool: Any,
    name: str,
    tool_args: dict[str, Any],
) -> Any:
    """外部 MCP 返回结果同样过法穿四道守卫（剥调试字段 / 不可见字符警告 / PII 脱敏 / 32K 安全截断）。"""
    return guard_tool_result(await call_tool(name, tool_args))


@dataclass
class PreparedExternalMcp:
    """本轮已挂载的外部 MCP 工具集集合及其生命周期清理句柄。"""

    toolsets: list[Any] = field(default_factory=list)
    raw_toolsets: list[Any] = field(default_factory=list)
    specs: list[RuntimeExternalMcpSpec] = field(default_factory=list)
    has_deferred: bool = False

    async def aclose(self) -> None:
        for raw in reversed(self.raw_toolsets):
            with contextlib.suppress(OSError, RuntimeError, ValueError):
                await raw.__aexit__(None, None, None)
        self.raw_toolsets.clear()


def _build_external_toolset(spec: RuntimeExternalMcpSpec) -> Any:
    import httpx2
    from fastmcp.client import Client as FastMCPClient
    from fastmcp.client.transports import SSETransport, StreamableHttpTransport
    from pydantic_ai.mcp import MCPToolset

    def _client_factory(
        headers: dict[str, str] | None = None,
        timeout: httpx2.Timeout | None = None,
        auth: httpx2.Auth | None = None,
    ) -> httpx2.AsyncClient:
        del timeout
        merged_headers = {**(headers or {}), **spec.headers}
        return httpx2.AsyncClient(
            headers=merged_headers,
            timeout=httpx2.Timeout(EXTERNAL_MCP_READ_TIMEOUT_SECONDS),
            auth=auth,
            trust_env=False,
            follow_redirects=False,
        )

    transport: Any
    if spec.transport == "sse":
        transport = SSETransport(
            url=spec.url,
            headers=spec.headers,
            sse_read_timeout=EXTERNAL_MCP_READ_TIMEOUT_SECONDS,
            httpx_client_factory=_client_factory,
        )
    else:
        transport = StreamableHttpTransport(
            url=spec.url,
            headers=spec.headers,
            httpx_client_factory=_client_factory,
        )

    client = FastMCPClient(
        transport,
        timeout=EXTERNAL_MCP_READ_TIMEOUT_SECONDS,
        init_timeout=EXTERNAL_MCP_INIT_TIMEOUT_SECONDS,
    )
    return MCPToolset(
        client,
        id=spec.runtime_key,
        init_timeout=EXTERNAL_MCP_INIT_TIMEOUT_SECONDS,
        read_timeout=EXTERNAL_MCP_READ_TIMEOUT_SECONDS,
        process_tool_call=_guarded_external_process_tool_call,
        cache_tools=True,
    )


async def acquire_external_mcp_surfaces(
    ctx: RunContext,
    *,
    approval_on: bool,
) -> PreparedExternalMcp:
    """加载并连接当前律师启用的外部 MCP；单服务故障优雅跳过，绝不中断主对话。"""
    prepared = PreparedExternalMcp()
    if ctx.isolated or not ctx.user_id or ctx.tool_selection:
        return prepared

    specs = await sync_to_async(resolve_runtime_servers, thread_sensitive=True)(ctx.user_id)
    if not specs:
        return prepared

    import httpx2
    from mcp.shared.exceptions import MCPError

    for spec in specs:
        raw_toolset = _build_external_toolset(spec)
        try:
            await raw_toolset.__aenter__()
        except (OSError, RuntimeError, ValueError, TimeoutError, httpx2.HTTPError, MCPError) as exc:
            logger.warning(
                "外部 MCP 挂载失败，本轮跳过（不影响内置工具） server=%s err=%s",
                spec.runtime_key,
                type(exc).__name__,
            )
            with contextlib.suppress(OSError, RuntimeError, ValueError):
                await raw_toolset.__aexit__(None, None, None)
            continue

        # PrefixedToolset 按 ``f"{prefix}_{name}"`` 拼接，传 ``f"{runtime_key}_"`` 得到 ``ext_<slug>__<tool>``
        wrapped: Any = raw_toolset.prefixed(f"{spec.runtime_key}_")

        if ctx.observe_only:

            def _only_readonly(_run_ctx: Any, tool_def: Any) -> bool:
                return _is_explicitly_read_only(tool_def)

            wrapped = wrapped.filtered(_only_readonly)

        if spec.lazy_load:

            async def _defer_all(_run_ctx: Any, tool_defs: list[Any]) -> list[Any]:
                return [replace(td, defer_loading=True) for td in tool_defs]

            wrapped = wrapped.prepared(_defer_all)
            prepared.has_deferred = True

        if approval_on:

            def _needs_approval(
                _run_ctx: Any,
                tool_def: Any,
                tool_args: dict[str, Any],
                _spec: RuntimeExternalMcpSpec = spec,
            ) -> bool:
                return external_tool_needs_approval(
                    _spec,
                    tool_def,
                    tool_args,
                    ctx_ask_all=ctx.ask_all,
                )

            wrapped = wrapped.approval_required(_needs_approval)

        prepared.raw_toolsets.append(raw_toolset)
        prepared.toolsets.append(wrapped)
        prepared.specs.append(spec)
        logger.info(
            "外部 MCP 已挂载 server=%s lazy_load=%s approval_mode=%s session=%s",
            spec.runtime_key,
            spec.lazy_load,
            spec.approval_mode,
            ctx.session.session_id,
        )

    return prepared
