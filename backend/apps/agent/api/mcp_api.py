"""外部 MCP 服务管理 REST API（挂载于 ``/api/v1/agent/mcp-servers``）。

遵循四层架构：本文件零 ORM、零业务逻辑，全部权限/SSRF/加密/事务都在 ``services/mcp_servers``。
"""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Callable
from typing import Any

from asgiref.sync import sync_to_async
from ninja import Router
from ninja.errors import HttpError

from apps.core.security.auth import JWTOrSessionAuth

from ..schemas import (
    ExternalMcpServerOut,
    McpServerCreateIn,
    McpServerDeleteOut,
    McpServerListOut,
    McpServerProbeOut,
    McpServerToggleIn,
    McpServerUpdateIn,
)
from ..services import mcp_servers as mcp_service
from ..services.mcp_servers import errors as mcp_errors
from ._helpers import _current_user

router = Router(tags=["Agent MCP"], auth=JWTOrSessionAuth())


@contextlib.asynccontextmanager
async def _translating() -> AsyncIterator[None]:
    try:
        yield
    except mcp_errors.McpServerNotFound as exc:
        raise HttpError(404, str(exc)) from exc
    except mcp_errors.McpServerForbidden as exc:
        raise HttpError(403, str(exc)) from exc
    except mcp_errors.McpServerConflict as exc:
        raise HttpError(409, str(exc)) from exc
    except mcp_errors.McpServerQuotaExceeded as exc:
        raise HttpError(429, str(exc)) from exc
    except mcp_errors.McpServerInvalid as exc:
        raise HttpError(422, str(exc)) from exc


async def _invoke[T](func: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    async with _translating():
        return await sync_to_async(func, thread_sensitive=True)(*args, **kwargs)


@router.get("/mcp-servers", response=McpServerListOut)
async def list_mcp_servers(request: Any) -> dict[str, Any]:
    return await _invoke(mcp_service.list_mcp_overview, _current_user(request))


@router.post("/mcp-servers", response=ExternalMcpServerOut)
async def create_mcp_server(request: Any, body: McpServerCreateIn) -> dict[str, Any]:
    return await _invoke(mcp_service.create_server, _current_user(request), body.dict())


@router.patch("/mcp-servers/{server_id}", response=ExternalMcpServerOut)
async def update_mcp_server(request: Any, server_id: str, body: McpServerUpdateIn) -> dict[str, Any]:
    return await _invoke(
        mcp_service.update_server,
        _current_user(request),
        server_id,
        body.dict(exclude_unset=True),
    )


@router.post("/mcp-servers/{server_id}/toggle", response=ExternalMcpServerOut)
async def toggle_mcp_server(request: Any, server_id: str, body: McpServerToggleIn) -> dict[str, Any]:
    return await _invoke(
        mcp_service.toggle_server,
        _current_user(request),
        server_id,
        enabled=body.enabled,
    )


@router.post("/mcp-servers/{server_id}/probe", response=McpServerProbeOut)
async def probe_mcp_server(request: Any, server_id: str) -> dict[str, Any]:
    async with _translating():
        return await mcp_service.probe_server(_current_user(request), server_id)


@router.delete("/mcp-servers/{server_id}", response=McpServerDeleteOut)
async def delete_mcp_server(request: Any, server_id: str) -> dict[str, bool]:
    await _invoke(mcp_service.delete_server, _current_user(request), server_id)
    return {"deleted": True}
