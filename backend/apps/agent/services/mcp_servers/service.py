"""外部 MCP 服务核心编排：内置概览 + 个人/所内 CRUD + 测活发现 + 运行时解析。"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from ...models import AgentMcpPreference, AgentMcpServer
from .errors import McpServerConflict, McpServerForbidden, McpServerInvalid, McpServerNotFound, McpServerQuotaExceeded
from .permissions import can_create_in_scope, can_edit, can_manage_firm, can_view
from .validation import (
    VALID_APPROVAL_MODES,
    VALID_SCOPES,
    VALID_TRANSPORTS,
    mask_secret,
    normalize_slug,
    parse_extra_headers,
    sanitize_probe_error,
    validate_auth_config,
    validate_choice,
    validate_description,
    validate_extra_headers,
    validate_mcp_url,
    validate_title,
)

logger = logging.getLogger(__name__)

MAX_PERSONAL_SERVERS = 20
MAX_FIRM_SERVERS = 30
MAX_CACHED_TOOLS = 200
PROBE_TIMEOUT_SECONDS = 15.0


@dataclass(frozen=True)
class RuntimeExternalMcpSpec:
    """运行期交给 Agent 后端挂载的外部 MCP 描述（密钥仅驻内存，不落盘）。"""

    id: str
    name: str
    runtime_key: str
    title: str
    description: str
    transport: str
    url: str
    headers: dict[str, str]
    lazy_load: bool
    approval_mode: str


def _parse_uuid(raw_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(raw_id))
    except ValueError as exc:
        raise McpServerNotFound("未找到指定的外部 MCP 服务") from exc


def _resolve_lawyer(user: Any) -> Any:
    if user is None or not getattr(user, "is_authenticated", False):
        raise McpServerForbidden("请先登录后再管理 MCP 服务")
    return user


def _build_runtime_headers(server: AgentMcpServer) -> dict[str, str]:
    headers = parse_extra_headers(server.extra_headers_encrypted or "")
    secret = (server.encrypted_secret or "").strip()
    if server.auth_type == AgentMcpServer.AuthType.BEARER and secret:
        headers["Authorization"] = f"Bearer {secret}"
    elif server.auth_type == AgentMcpServer.AuthType.HEADER and server.auth_header_name and secret:
        headers[server.auth_header_name] = secret
    return headers


def _serialize_server(
    server: AgentMcpServer,
    *,
    lawyer: Any,
    pref_enabled: bool | None = None,
) -> dict[str, Any]:
    effective_enabled = server.enabled if pref_enabled is None else (server.enabled and pref_enabled)
    extra_headers = parse_extra_headers(server.extra_headers_encrypted or "")
    tools_raw = server.cached_tools if isinstance(server.cached_tools, list) else []
    tools_preview = [
        {
            "name": str(item.get("name", "")),
            "description": str(item.get("description", "")),
            "read_only": item.get("read_only"),
        }
        for item in tools_raw[:MAX_CACHED_TOOLS]
        if isinstance(item, dict) and item.get("name")
    ]
    editable = can_edit(lawyer, server)
    return {
        "id": str(server.id),
        "scope": server.scope,
        "name": server.name,
        "runtime_key": server.runtime_server_key,
        "title": server.title,
        "description": server.description,
        "transport": server.transport,
        "url": server.url,
        "auth_type": server.auth_type,
        "auth_header_name": server.auth_header_name,
        "has_secret": server.has_secret,
        "secret_hint": mask_secret(server.encrypted_secret or ""),
        "extra_header_names": sorted(extra_headers.keys()),
        "enabled": effective_enabled,
        "server_enabled": server.enabled,
        "lazy_load": server.lazy_load,
        "approval_mode": server.approval_mode,
        "last_probe_status": server.last_probe_status,
        "last_probe_error": server.last_probe_error,
        "last_probed_at": server.last_probed_at.isoformat() if server.last_probed_at else None,
        "tool_count": len(tools_preview),
        "cached_tools": tools_preview,
        "can_edit": editable,
        "can_delete": editable,
    }


def _builtin_servers_overview() -> list[dict[str, Any]]:
    """内置本地/平台 MCP 只读概览（纯内存读配置，零外部网络 IO）。"""
    from ...backends.toolface import shared_enabled

    direct_count = 0
    total_hint = "400+"
    lazy_active = True
    try:
        from mcp_server.tool_tiers import DIRECT_TOOLS, tiers_enabled

        direct_count = len(DIRECT_TOOLS)
        lazy_active = tiers_enabled()
    except ImportError:
        logger.debug("mcp_server.tool_tiers 不可导入，使用默认工具面摘要")

    builtins: list[dict[str, Any]] = [
        {
            "id": "builtin:fachuan",
            "name": "fachuan",
            "title": "法穿本地业务 MCP",
            "description": (
                f"内置法律业务工具面（案件、合同、文书、期限、证据、法规等），"
                f"高频直连约 {direct_count or 30} 项，其余 {total_hint} 项自动按需懒加载。"
            ),
            "transport": "streamable_http",
            "enabled": shared_enabled(),
            "lazy_load": lazy_active,
            "direct_tool_count": direct_count,
            "approval_summary": "四级智能审批（高危/写文件自动拦截确认）",
        }
    ]
    try:
        from apps.core.services.yuandian_settings import (
            YUANDIAN_MCP_SERVERS,
            load_yuandian_settings,
            yuandian_mcp_enabled,
        )

        if yuandian_mcp_enabled() and load_yuandian_settings().api_keys:
            builtins.append(
                {
                    "id": "builtin:yuandian",
                    "name": "yuandian",
                    "title": "元典法律检索 MCP",
                    "description": f"律所统一接入的元典检索服务（{', '.join(YUANDIAN_MCP_SERVERS)}），按系统配置自动加载。",
                    "transport": "streamable_http",
                    "enabled": True,
                    "lazy_load": True,
                    "direct_tool_count": 0,
                    "approval_summary": "只读检索工具自动放行",
                }
            )
    except (ImportError, OSError, ValueError):
        logger.debug("读取元典 MCP 配置失败，跳过内置元典概览项")
    return builtins


def _visible_queryset(lawyer: Any) -> Any:
    firm_id = getattr(lawyer, "law_firm_id", None)
    query = Q(scope=AgentMcpServer.Scope.LAWYER, lawyer_id=lawyer.pk)
    if firm_id is not None:
        query |= Q(scope=AgentMcpServer.Scope.LAW_FIRM, law_firm_id=firm_id)
    return AgentMcpServer.objects.filter(query).order_by("scope", "title", "created_at")


def list_mcp_overview(user: Any) -> dict[str, Any]:
    """返回内置 MCP 概览 + 当前律师可见的外部 MCP 清单（个人 + 本所共享）。"""
    lawyer = _resolve_lawyer(user)
    servers = list(_visible_queryset(lawyer))
    prefs = {
        pref.server_id: pref.enabled
        for pref in AgentMcpPreference.objects.filter(user_id=lawyer.pk, server_id__in=[s.id for s in servers])
    }
    return {
        "builtin_servers": _builtin_servers_overview(),
        "external_servers": [_serialize_server(s, lawyer=lawyer, pref_enabled=prefs.get(s.id)) for s in servers],
        "can_manage_firm": can_manage_firm(lawyer),
    }


def _get_visible_server(lawyer: Any, server_id: str) -> AgentMcpServer:
    uid = _parse_uuid(server_id)
    server = AgentMcpServer.objects.filter(id=uid).first()
    if server is None or not can_view(lawyer, server):
        raise McpServerNotFound("未找到指定的外部 MCP 服务")
    return server


def create_server(user: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """新增一条外部 MCP 服务（校验作用域权限、配额、SSRF 并加密存储凭证）。"""
    lawyer = _resolve_lawyer(user)
    scope = validate_choice(str(payload.get("scope", "lawyer")), valid=VALID_SCOPES, label="作用域")
    if not can_create_in_scope(lawyer, scope):
        raise McpServerForbidden("只有律所管理员可以创建所内共享 MCP 服务")

    title = validate_title(str(payload.get("title", "")))
    name = normalize_slug(payload.get("name"), fallback_title=title)
    description = validate_description(payload.get("description"))
    transport = validate_choice(
        str(payload.get("transport", "streamable_http")),
        valid=VALID_TRANSPORTS,
        label="传输协议",
    )
    url = validate_mcp_url(str(payload.get("url", "")))
    auth_type, header_name, secret_value = validate_auth_config(
        auth_type=str(payload.get("auth_type", "none")),
        auth_header_name=payload.get("auth_header_name"),
        secret=payload.get("secret"),
        existing_has_secret=False,
    )
    extra_headers_json = validate_extra_headers(payload.get("extra_headers"))
    lazy_load = bool(payload.get("lazy_load", True))
    enabled = bool(payload.get("enabled", True))
    approval_mode = validate_choice(
        str(payload.get("approval_mode", AgentMcpServer.ApprovalMode.CONFIRM_WRITES)),
        valid=VALID_APPROVAL_MODES,
        label="审批策略",
    )

    with transaction.atomic():
        if scope == AgentMcpServer.Scope.LAWYER:
            existing = AgentMcpServer.objects.filter(scope=scope, lawyer_id=lawyer.pk).count()
            if existing >= MAX_PERSONAL_SERVERS:
                raise McpServerQuotaExceeded(f"个人外部 MCP 服务最多配置 {MAX_PERSONAL_SERVERS} 个")
            owner_kwargs: dict[str, Any] = {"lawyer_id": lawyer.pk, "law_firm_id": None}
        else:
            existing = AgentMcpServer.objects.filter(scope=scope, law_firm_id=lawyer.law_firm_id).count()
            if existing >= MAX_FIRM_SERVERS:
                raise McpServerQuotaExceeded(f"律所共享外部 MCP 服务最多配置 {MAX_FIRM_SERVERS} 个")
            owner_kwargs = {"lawyer_id": None, "law_firm_id": lawyer.law_firm_id}

        try:
            server = AgentMcpServer.objects.create(
                scope=scope,
                name=name,
                title=title,
                description=description,
                transport=transport,
                url=url,
                auth_type=auth_type,
                auth_header_name=header_name,
                encrypted_secret=secret_value or "",
                extra_headers_encrypted=extra_headers_json,
                enabled=enabled,
                lazy_load=lazy_load,
                approval_mode=approval_mode,
                created_by=lawyer,
                **owner_kwargs,
            )
        except IntegrityError as exc:
            raise McpServerConflict(f"同作用域下已存在标识为「{name}」的 MCP 服务") from exc

    logger.info(
        "创建外部 MCP 服务 id=%s scope=%s name=%s transport=%s lazy=%s approval=%s",
        server.id,
        server.scope,
        server.name,
        server.transport,
        server.lazy_load,
        server.approval_mode,
    )
    return _serialize_server(server, lawyer=lawyer)


def update_server(user: Any, server_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """局部更新外部 MCP 配置（省略 secret 保留旧密文；改 URL 重置测活状态并重过 SSRF）。"""
    lawyer = _resolve_lawyer(user)
    server = _get_visible_server(lawyer, server_id)
    if not can_edit(lawyer, server):
        raise McpServerForbidden("无权修改该外部 MCP 服务（律所共享服务需管理员编辑）")

    update_fields: list[str] = ["updated_at"]
    if "title" in payload and payload["title"] is not None:
        server.title = validate_title(str(payload["title"]))
        update_fields.append("title")
    if "description" in payload and payload["description"] is not None:
        server.description = validate_description(payload["description"])
        update_fields.append("description")
    if "transport" in payload and payload["transport"] is not None:
        server.transport = validate_choice(str(payload["transport"]), valid=VALID_TRANSPORTS, label="传输协议")
        update_fields.append("transport")
    if "url" in payload and payload["url"] is not None:
        new_url = validate_mcp_url(str(payload["url"]))
        if new_url != server.url:
            server.url = new_url
            server.last_probe_status = AgentMcpServer.ProbeStatus.UNKNOWN
            server.last_probe_error = ""
            server.cached_tools = []
            update_fields.extend(["url", "last_probe_status", "last_probe_error", "cached_tools"])
    if any(k in payload for k in ("auth_type", "auth_header_name", "secret", "clear_secret")):
        next_auth = str(payload.get("auth_type") or server.auth_type)
        next_header = payload["auth_header_name"] if "auth_header_name" in payload else server.auth_header_name
        auth_type, header_name, secret_update = validate_auth_config(
            auth_type=next_auth,
            auth_header_name=next_header,
            secret=payload.get("secret"),
            existing_has_secret=server.has_secret,
            clear_secret=bool(payload.get("clear_secret", False)),
        )
        server.auth_type = auth_type
        server.auth_header_name = header_name
        update_fields.extend(["auth_type", "auth_header_name"])
        if secret_update is not None:
            server.encrypted_secret = secret_update
            update_fields.append("encrypted_secret")
    if "extra_headers" in payload and payload["extra_headers"] is not None:
        server.extra_headers_encrypted = validate_extra_headers(payload["extra_headers"])
        update_fields.append("extra_headers_encrypted")
    if "enabled" in payload and payload["enabled"] is not None:
        server.enabled = bool(payload["enabled"])
        update_fields.append("enabled")
    if "lazy_load" in payload and payload["lazy_load"] is not None:
        server.lazy_load = bool(payload["lazy_load"])
        update_fields.append("lazy_load")
    if "approval_mode" in payload and payload["approval_mode"] is not None:
        server.approval_mode = validate_choice(
            str(payload["approval_mode"]),
            valid=VALID_APPROVAL_MODES,
            label="审批策略",
        )
        update_fields.append("approval_mode")

    server.save(update_fields=list(dict.fromkeys(update_fields)))
    pref = AgentMcpPreference.objects.filter(user_id=lawyer.pk, server_id=server.id).first()
    return _serialize_server(server, lawyer=lawyer, pref_enabled=pref.enabled if pref else None)


def toggle_server(user: Any, server_id: str, *, enabled: bool) -> dict[str, Any]:
    """启停外部 MCP：可编辑者直接改服务开关；普通律所成员改自己的个人偏好开关。"""
    lawyer = _resolve_lawyer(user)
    server = _get_visible_server(lawyer, server_id)
    if can_edit(lawyer, server):
        server.enabled = bool(enabled)
        server.save(update_fields=["enabled", "updated_at"])
        AgentMcpPreference.objects.filter(user_id=lawyer.pk, server_id=server.id).delete()
        return _serialize_server(server, lawyer=lawyer)

    pref, _ = AgentMcpPreference.objects.update_or_create(
        user_id=lawyer.pk,
        server_id=server.id,
        defaults={"enabled": bool(enabled)},
    )
    return _serialize_server(server, lawyer=lawyer, pref_enabled=pref.enabled)


def delete_server(user: Any, server_id: str) -> None:
    lawyer = _resolve_lawyer(user)
    server = _get_visible_server(lawyer, server_id)
    if not can_edit(lawyer, server):
        raise McpServerForbidden("无权删除该外部 MCP 服务")
    server_name = server.name
    server.delete()
    logger.info("已删除外部 MCP 服务 id=%s name=%s by=%s", server_id, server_name, lawyer.pk)


def _extract_tool_preview(tool: Any) -> dict[str, Any]:
    annotations = getattr(tool, "annotations", None)
    read_only = None
    if annotations is not None:
        read_only = getattr(annotations, "readOnlyHint", None)
        if read_only is None:
            read_only = getattr(annotations, "read_only_hint", None)
    desc = " ".join(str(getattr(tool, "description", "") or "").split())
    return {
        "name": str(getattr(tool, "name", "") or ""),
        "description": desc[:160],
        "read_only": read_only if isinstance(read_only, bool) else None,
    }


def _load_probe_target(user: Any, server_id: str) -> tuple[AgentMcpServer, RuntimeExternalMcpSpec]:
    lawyer = _resolve_lawyer(user)
    server = _get_visible_server(lawyer, server_id)
    # 测活前再做一次 SSRF 校验（防配置后 DNS 重绑定指向内网）
    safe_url = validate_mcp_url(server.url)
    spec = RuntimeExternalMcpSpec(
        id=str(server.id),
        name=server.name,
        runtime_key=server.runtime_server_key,
        title=server.title,
        description=server.description,
        transport=server.transport,
        url=safe_url,
        headers=_build_runtime_headers(server),
        lazy_load=server.lazy_load,
        approval_mode=server.approval_mode,
    )
    return server, spec


def _save_probe_result(
    server_id: uuid.UUID,
    *,
    ok: bool,
    tools: list[dict[str, Any]],
    error_text: str,
    lawyer: Any,
) -> dict[str, Any]:
    server = AgentMcpServer.objects.filter(id=server_id).first()
    if server is None:
        raise McpServerNotFound("未找到指定的外部 MCP 服务")
    server.last_probe_status = AgentMcpServer.ProbeStatus.OK if ok else AgentMcpServer.ProbeStatus.ERROR
    server.last_probe_error = "" if ok else error_text[:300]
    server.last_probed_at = timezone.now()
    if ok:
        server.cached_tools = tools[:MAX_CACHED_TOOLS]
    server.save(
        update_fields=[
            "last_probe_status",
            "last_probe_error",
            "last_probed_at",
            "cached_tools",
            "updated_at",
        ]
    )
    pref = AgentMcpPreference.objects.filter(user_id=lawyer.pk, server_id=server.id).first()
    return _serialize_server(server, lawyer=lawyer, pref_enabled=pref.enabled if pref else None)


async def probe_server(user: Any, server_id: str) -> dict[str, Any]:
    """显式测活并拉取外部 MCP 工具清单预览（15s 有界超时，绝不泄露密钥）。"""
    import httpx2
    from asgiref.sync import sync_to_async
    from fastmcp.client import Client as FastMCPClient
    from fastmcp.client.transports import SSETransport, StreamableHttpTransport
    from mcp.shared.exceptions import MCPError

    server, spec = await sync_to_async(_load_probe_target, thread_sensitive=True)(user, server_id)

    def _client_factory(
        headers: dict[str, str] | None = None,
        timeout: httpx2.Timeout | None = None,
        auth: httpx2.Auth | None = None,
    ) -> httpx2.AsyncClient:
        del timeout
        merged_headers = {**(headers or {}), **spec.headers}
        return httpx2.AsyncClient(
            headers=merged_headers,
            timeout=httpx2.Timeout(PROBE_TIMEOUT_SECONDS),
            auth=auth,
            trust_env=False,
            follow_redirects=False,
        )

    transport: Any
    if spec.transport == AgentMcpServer.Transport.SSE:
        transport = SSETransport(
            url=spec.url,
            headers=spec.headers,
            sse_read_timeout=PROBE_TIMEOUT_SECONDS,
            httpx_client_factory=_client_factory,
        )
    else:
        transport = StreamableHttpTransport(
            url=spec.url,
            headers=spec.headers,
            httpx_client_factory=_client_factory,
        )

    tools_preview: list[dict[str, Any]] = []
    ok = False
    error_text = ""
    try:
        async with FastMCPClient(
            transport,
            timeout=PROBE_TIMEOUT_SECONDS,
            init_timeout=PROBE_TIMEOUT_SECONDS,
        ) as client:
            raw_tools = await client.list_tools()
            tools_preview = [
                item for item in (_extract_tool_preview(t) for t in raw_tools[:MAX_CACHED_TOOLS]) if item["name"]
            ]
            ok = True
    except (OSError, RuntimeError, ValueError, TimeoutError, httpx2.HTTPError, MCPError) as exc:
        error_text = sanitize_probe_error(exc)
        logger.warning("外部 MCP 测活失败 id=%s name=%s err=%s", server.id, server.name, error_text)

    serialized = await sync_to_async(_save_probe_result, thread_sensitive=True)(
        server.id,
        ok=ok,
        tools=tools_preview,
        error_text=error_text,
        lawyer=user,
    )
    return {
        "ok": ok,
        "tool_count": len(tools_preview),
        "error": error_text,
        "server": serialized,
    }


def resolve_runtime_servers(user_id: int | None) -> list[RuntimeExternalMcpSpec]:
    """解析当前律师本轮生效的全部外部 MCP（个人 + 所属律所，扣掉个人停用项；跳过 SSRF 非法项）。"""
    if not user_id:
        return []
    from django.contrib.auth import get_user_model

    lawyer = get_user_model().objects.filter(pk=user_id).only("id", "law_firm_id").first()
    if lawyer is None:
        return []

    query = Q(scope=AgentMcpServer.Scope.LAWYER, lawyer_id=lawyer.pk, enabled=True)
    if lawyer.law_firm_id is not None:
        query |= Q(scope=AgentMcpServer.Scope.LAW_FIRM, law_firm_id=lawyer.law_firm_id, enabled=True)

    servers = list(AgentMcpServer.objects.filter(query).order_by("scope", "created_at"))
    if not servers:
        return []

    disabled_ids = set(
        AgentMcpPreference.objects.filter(
            user_id=lawyer.pk,
            server_id__in=[s.id for s in servers],
            enabled=False,
        ).values_list("server_id", flat=True)
    )

    specs: list[RuntimeExternalMcpSpec] = []
    seen_names: set[str] = set()
    # 个人优先于所内：若个人与所内恰好重名，个人覆盖所内
    ordered = sorted(servers, key=lambda item: (0 if item.scope == AgentMcpServer.Scope.LAWYER else 1, item.created_at))
    for server in ordered:
        if server.id in disabled_ids or server.name in seen_names:
            continue
        try:
            safe_url = validate_mcp_url(server.url)
        except McpServerInvalid as exc:
            logger.warning("运行时跳过未过 SSRF 校验的外部 MCP name=%s err=%s", server.name, exc)
            continue
        seen_names.add(server.name)
        specs.append(
            RuntimeExternalMcpSpec(
                id=str(server.id),
                name=server.name,
                runtime_key=server.runtime_server_key,
                title=server.title,
                description=server.description,
                transport=server.transport,
                url=safe_url,
                headers=_build_runtime_headers(server),
                lazy_load=server.lazy_load,
                approval_mode=server.approval_mode,
            )
        )
    return specs
