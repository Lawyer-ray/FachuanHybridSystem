"""MCP 能力发现与会话级分组激活元工具（统一入口发现其他业务域与下游 MCP 源）。

## 设计原则

1. **绝不提供通用分发代理**：本模块只做「发现目录 / 搜索真名工具 / 按会话激活分组」，
   客户端发现工具后仍以**真名**调用（审批、审计、风险分级与外部只读策略零绕过）；
2. **双模式兼容外部客户端**：
   - 支持 ``notifications/tools/list_changed`` 的客户端：调用 ``select_mcp_groups`` 后
     自动推送列表变更通知，刷新即可看到新激活分组的真名工具；
   - 不支持动态刷新的客户端：返回明确可复制的 ``X-Fachuan-Tool-Groups`` 请求头与
     ``/mcp/external/<group>`` 虚拟子路径配置；
3. **租户隔离不越界**：平台公共下游 MCP（聚法、元典等）走 ``mcp_sources`` 聚合，
   个人/所内私有 MCP（``AgentMcpServer``）按当前验签 ``user_id`` 只读展示概览，
   绝不写入共享全局工具表，杜绝跨律师/跨律所串号。
"""

from __future__ import annotations

import logging
from typing import Annotated, Any, Literal

from pydantic import Field

from apps.agent.services.approval import classify_risk
from mcp_server.external_entry import external_principal, external_request, is_tool_allowed_for_external
from mcp_server.identity import current_user_id
from mcp_server.tool_groups import (
    BUILTIN_GROUP_METADATA,
    DISCOVERY_TOOLS,
    classify_tool_group,
    current_mcp_server_session,
    current_mcp_session_id,
    external_source_prefix,
    external_subpath_groups,
    get_session_groups,
    group_aliases_for_tool,
    is_external_unsupported,
    normalize_group_token,
    tool_matches_groups,
    update_session_groups,
)
from mcp_server.tool_tier_gate import is_direct_tool

logger = logging.getLogger(__name__)

_MAX_SAMPLE_TOOLS = 6
_MAX_VISIBLE_PREVIEW = 40
_DESC_PREVIEW_CHARS = 180


def _live_tools() -> list[Any]:
    """从活着的 MCPServer 同步读取已注册工具列表（纯内存，零 IO）。"""
    from mcp_server.server import mcp

    manager = getattr(mcp, "_tool_manager", None)
    if manager is None or not hasattr(manager, "list_tools"):
        return []
    return list(manager.list_tools())


def _tool_annotations_dict(tool: Any) -> dict[str, Any] | None:
    hints = getattr(tool, "annotations", None)
    if hints is None:
        return None
    return {
        "read_only_hint": getattr(hints, "read_only_hint", None),
        "destructive_hint": getattr(hints, "destructive_hint", None),
        "open_world_hint": getattr(hints, "open_world_hint", None),
    }


def _callable_tools_for_current_request() -> list[dict[str, Any]]:
    """按当前请求上下文（内部 vs 外部 + 令牌策略）筛选调用方有权使用的工具元数据。"""
    is_ext = external_request.get()
    principal = external_principal.get() if is_ext else None
    items: list[dict[str, Any]] = []
    for tool in _live_tools():
        name = str(getattr(tool, "name", "") or "").strip()
        if not name:
            continue
        ann = _tool_annotations_dict(tool)
        if is_ext:
            allowed, _ = is_tool_allowed_for_external(name, principal=principal, annotations=ann)
            if not allowed:
                continue
        description = " ".join(str(getattr(tool, "description", "") or "").split())
        level = classify_risk(name, {}, annotations=ann)
        group = classify_tool_group(name)
        items.append(
            {
                "name": name,
                "group": group,
                "aliases": sorted(group_aliases_for_tool(name)),
                "risk_level": getattr(level, "value", str(level)),
                "description": description,
                "is_external_source": bool(external_source_prefix(name)),
                "in_lite": name in DISCOVERY_TOOLS
                or (is_direct_tool(name) and (not is_ext or not is_external_unsupported(name))),
            }
        )
    items.sort(key=lambda item: item["name"])
    return items


def _active_groups_for_current_request() -> tuple[str, ...]:
    subpath = external_subpath_groups.get()
    session = get_session_groups()
    return tuple(dict.fromkeys((*subpath, *session)))


def _platform_mcp_sources_summary(callable_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """读取平台级下游 MCP 源注册表（聚法 / 元典等），与当前已注册工具对账。"""
    from apps.enterprise_data.services.mcp_sources import list_sources, source_ready

    by_prefix: dict[str, list[str]] = {}
    for item in callable_tools:
        prefix = external_source_prefix(item["name"])
        if prefix:
            by_prefix.setdefault(prefix, []).append(item["name"])

    principal = external_principal.get() if external_request.get() else None
    allowed_groups = principal.allowed_groups if principal is not None else frozenset()

    rows: list[dict[str, Any]] = []
    for spec in list_sources(only_enabled=False):
        prefix = normalize_group_token(spec.tool_prefix or spec.name)
        family = normalize_group_token(spec.family)
        if allowed_groups and not ({prefix, family, "external_sources"} & allowed_groups):
            continue
        registered = by_prefix.get(prefix, [])
        rows.append(
            {
                "name": spec.name,
                "display_name": spec.display_name,
                "family": family,
                "group_key": prefix,
                "group_aliases": sorted({alias for alias in (prefix, family, "external_sources") if alias}),
                "enabled": bool(spec.enabled),
                "ready": bool(source_ready(spec)),
                "registered_tool_count": len(registered),
                "sample_tools": registered[:_MAX_SAMPLE_TOOLS],
                "description": spec.description,
            }
        )
    return rows


def _tenant_mcp_servers_summary() -> list[dict[str, Any]]:
    """只读列出当前已认证律师可见的个人/律所自定义 MCP（零网络 IO，按用户隔离）。"""
    uid = current_user_id()
    if not uid:
        return []
    from django.contrib.auth import get_user_model
    from django.db import DatabaseError
    from django.db.models import Q

    from apps.agent.models import AgentMcpPreference, AgentMcpServer
    from apps.core.infrastructure.cache import CACHE_ERRORS

    tenant_read_errors: tuple[type[BaseException], ...] = (
        DatabaseError,
        RuntimeError,
        ValueError,
        TypeError,
        *CACHE_ERRORS,
    )

    try:
        lawyer = get_user_model().objects.filter(pk=uid).only("id", "law_firm_id").first()
        if lawyer is None:
            return []
        query = Q(scope=AgentMcpServer.Scope.LAWYER, lawyer_id=lawyer.pk, enabled=True)
        firm_id = getattr(lawyer, "law_firm_id", None)
        if firm_id is not None:
            query |= Q(scope=AgentMcpServer.Scope.LAW_FIRM, law_firm_id=firm_id, enabled=True)
        servers = list(AgentMcpServer.objects.filter(query).order_by("scope", "title"))
        if not servers:
            return []
        disabled_ids = set(
            AgentMcpPreference.objects.filter(
                user_id=lawyer.pk,
                server_id__in=[s.id for s in servers],
                enabled=False,
            ).values_list("server_id", flat=True)
        )
    except tenant_read_errors:
        logger.debug("读取当前律师私有 MCP 列表跳过（按空处理）")
        return []

    items: list[dict[str, Any]] = []
    for server in servers:
        if server.id in disabled_ids:
            continue
        cached = server.cached_tools if isinstance(server.cached_tools, list) else []
        sample_names = [
            str(entry.get("name", ""))
            for entry in cached[:_MAX_SAMPLE_TOOLS]
            if isinstance(entry, dict) and entry.get("name")
        ]
        items.append(
            {
                "runtime_key": server.runtime_server_key,
                "name": server.name,
                "title": server.title,
                "scope": server.scope,
                "transport": server.transport,
                "last_probe_status": server.last_probe_status,
                "cached_tool_count": len(cached),
                "sample_tools": sample_names,
                "description": server.description,
                "isolation_note": "租户隔离自定义 MCP（不混入全局静态注册表；内部会话自动按当前律师挂载）",
            }
        )
    return items


def list_mcp_capabilities(
    include_sources: Annotated[
        bool,
        Field(default=True, description="是否包含平台外部 MCP 源（聚法/元典等）与当前律师私有 MCP 概览"),
    ] = True,
) -> dict[str, Any]:
    """列出法穿统一 MCP 网关下当前有权访问的业务工具分组与下游 MCP 服务目录。

    这是通过法穿单一 MCP 入口发现其他业务域与下游 MCP 源的首选只读入口：
    返回的 ``group`` / ``group_key`` 可直接传给 ``select_mcp_groups`` 在当前会话激活，
    或配置到请求头 ``X-Fachuan-Tool-Groups`` / 虚拟子路径 ``/mcp/external/<group>``。
    """
    callable_tools = _callable_tools_for_current_request()
    active_groups = _active_groups_for_current_request()
    is_ext = external_request.get()
    principal = external_principal.get() if is_ext else None

    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in callable_tools:
        if item["is_external_source"]:
            continue
        grouped.setdefault(item["group"], []).append(item)

    domain_groups: list[dict[str, Any]] = []
    for key, meta in BUILTIN_GROUP_METADATA.items():
        bucket = grouped.get(key)
        if not bucket:
            continue
        domain_groups.append(
            {
                "group": key,
                "title": meta.title,
                "kind": meta.kind,
                "description": meta.description,
                "tool_count": len(bucket),
                "active": bool(active_groups and tool_matches_groups(bucket[0]["name"], active_groups)),
                "sample_tools": [entry["name"] for entry in bucket[:_MAX_SAMPLE_TOOLS]],
            }
        )

    payload: dict[str, Any] = {
        "total_callable_tools": len(callable_tools),
        "domain_groups": domain_groups,
        "session_context": {
            "is_external": is_ext,
            "session_id_present": bool(current_mcp_session_id.get()),
            "active_groups": list(active_groups),
            "token_allowed_groups": sorted(principal.allowed_groups) if principal is not None else [],
            "max_risk_level": principal.max_risk_level if principal is not None else "full",
            "how_to_enable": (
                "支持动态刷新的客户端可调用 select_mcp_groups(groups=[...]) 解锁对应分组的真名工具；"
                "静态客户端可在请求头设置 X-Fachuan-Tool-Groups: core,<group> 或连接 /mcp/external/<group>。"
            ),
        },
    }
    if include_sources:
        payload["external_mcp_sources"] = _platform_mcp_sources_summary(callable_tools)
        payload["tenant_mcp_servers"] = _tenant_mcp_servers_summary()
    return payload


def search_mcp_tools(
    query: Annotated[
        str,
        Field(description="搜索关键词（匹配工具真名、中文说明、分组名或下游 MCP 源名；多个词用空格分隔）"),
    ],
    group: Annotated[
        str | None,
        Field(default=None, description="可选：限定在指定分组或下游 MCP 源内搜索（如 cases / jufa / yuandian_law）"),
    ] = None,
    limit: Annotated[
        int,
        Field(default=15, ge=1, le=50, description="最多返回匹配工具数（1-50，默认 15）"),
    ] = 15,
) -> dict[str, Any]:
    """按关键词搜索法穿统一 MCP 网关下当前有权调用的真名工具（含内置域与下游 MCP 源）。

    返回每个匹配工具的精确真名、所属分组、风险等级与激活建议；
    若工具尚未出现在当前 ``tools/list`` 中，可调用 ``select_mcp_groups`` 按返回分组解锁后再以真名调用。
    """
    terms = [part.strip().lower() for part in (query or "").split() if part.strip()]
    group_filter = normalize_group_token(group or "")
    callable_tools = _callable_tools_for_current_request()

    scored: list[tuple[int, dict[str, Any]]] = []
    for item in callable_tools:
        if group_filter and not tool_matches_groups(item["name"], (group_filter,)):
            continue
        name_lower = item["name"].lower()
        desc_lower = item["description"].lower()
        aliases_lower = " ".join(item["aliases"]).lower()
        if not terms:
            score = 1
        else:
            score = 0
            matched_all = True
            for term in terms:
                if term == name_lower:
                    score += 100
                elif term in name_lower:
                    score += 40
                elif term in aliases_lower:
                    score += 25
                elif term in desc_lower:
                    score += 10
                else:
                    matched_all = False
                    break
            if not matched_all:
                continue
        scored.append((score, item))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["name"]))
    total = len(scored)
    top = [pair[1] for pair in scored[:limit]]
    suggested_groups = list(dict.fromkeys(entry["group"] for entry in top if entry["group"] != "core"))

    return {
        "query": query,
        "group_filter": group_filter or None,
        "total": total,
        "truncated": total > limit,
        "items": [
            {
                "name": entry["name"],
                "group": entry["group"],
                "aliases": entry["aliases"],
                "risk_level": entry["risk_level"],
                "in_lite": entry["in_lite"],
                "description": (
                    entry["description"][:_DESC_PREVIEW_CHARS] + "…"
                    if len(entry["description"]) > _DESC_PREVIEW_CHARS
                    else entry["description"]
                ),
            }
            for entry in top
        ],
        "suggested_groups": suggested_groups,
        "hint": (
            f"如需把命中分组加入当前会话 tools/list，请调用 select_mcp_groups(groups={suggested_groups!r})；"
            "若客户端不支持动态刷新，请改用请求头 X-Fachuan-Tool-Groups。"
            if suggested_groups
            else "命中工具已在默认核心面或无需额外激活；请直接以真名调用。"
        ),
    }


def _known_group_tokens(callable_tools: list[dict[str, Any]]) -> set[str]:
    known: set[str] = set(BUILTIN_GROUP_METADATA.keys()) | {"all", "*", "external_sources"}
    for item in callable_tools:
        known.update(item["aliases"])
    return known


async def select_mcp_groups(
    groups: Annotated[
        list[str],
        Field(
            description="要激活的工具分组或下游 MCP 源名列表，如 ['cases', 'jufa', 'yuandian_law']；mode='reset' 时可传空列表"
        ),
    ],
    mode: Annotated[
        Literal["add", "replace", "reset"],
        Field(default="add", description="add=在当前会话追加分组；replace=替换当前激活分组；reset=清空会话激活分组"),
    ] = "add",
) -> dict[str, Any]:
    """在当前 MCP 会话内按需激活指定业务分组或下游 MCP 源的真名工具。

    本工具仅调整当前 ``mcp-session-id`` 的 ``tools/list`` 可见集合并尝试推送
    ``notifications/tools/list_changed``，不会修改任何业务数据，也不绕过审批或只读策略。
    """
    is_ext = external_request.get()
    principal = external_principal.get() if is_ext else None
    callable_tools = _callable_tools_for_current_request()
    known = _known_group_tokens(callable_tools)
    allowed_scope = principal.allowed_groups if principal is not None else frozenset()

    accepted: list[str] = []
    rejected: list[dict[str, str]] = []

    if mode != "reset":
        for raw in groups or []:
            token = normalize_group_token(raw)
            if not token:
                continue
            if token == "ui" and is_ext:
                rejected.append({"group": token, "reason": "ui 分组仅限法穿内部会话使用，对外入口不可激活"})
                continue
            if token not in known:
                rejected.append(
                    {"group": token, "reason": "未识别的分组或下游 MCP 源（请先调用 list_mcp_capabilities 查看）"}
                )
                continue
            if allowed_scope and token not in {"all", "*"}:
                # 仅放行与令牌作用域有交集的分组（支持族名如 jufa 命中 jufa_case）
                matched_any = any(tool_matches_groups(item["name"], (token,)) for item in callable_tools)
                if not matched_any:
                    rejected.append(
                        {
                            "group": token,
                            "reason": f"超出当前外部令牌作用域 {sorted(allowed_scope)} 或当前无可用只读工具",
                        }
                    )
                    continue
            if token not in accepted:
                accepted.append(token)

    sid = current_mcp_session_id.get()
    active_groups = update_session_groups(accepted, mode=mode, session_id=sid)

    list_changed_sent = False
    session = current_mcp_server_session.get()
    send_notify = getattr(session, "send_tool_list_changed", None)
    if callable(send_notify):
        try:
            await send_notify()
            list_changed_sent = True
        except (RuntimeError, ValueError, OSError):
            # 无独立 SSE 通知流或测试桩未挂载推送通道时降级为 False，不阻断主结果返回
            logger.debug("推送 notifications/tools/list_changed 跳过（当前连接无活跃通知流）")

    visible_names = [
        item["name"]
        for item in callable_tools
        if item["name"] in DISCOVERY_TOOLS or (active_groups and tool_matches_groups(item["name"], active_groups))
    ]
    header_value = ",".join(active_groups) if active_groups else "core"
    return {
        "mode": mode,
        "session_id_present": bool(sid),
        "activated_groups": accepted,
        "active_groups": list(active_groups),
        "rejected_groups": rejected,
        "matched_tool_count": len(visible_names),
        "visible_tools_preview": visible_names[:_MAX_VISIBLE_PREVIEW],
        "visible_tools_truncated": len(visible_names) > _MAX_VISIBLE_PREVIEW,
        "list_changed_sent": list_changed_sent,
        "static_client_config": {
            "header": {"X-Fachuan-Tool-Groups": header_value},
            "subpath_example": f"/mcp/external/{header_value}",
            "note": (
                "若客户端未自动刷新 tools/list，请直接按上方 visible_tools_preview 中的真名调用，"
                "或在连接配置中设置 X-Fachuan-Tool-Groups / 虚拟子路径。"
            ),
        },
    }


__all__ = [
    "list_mcp_capabilities",
    "search_mcp_tools",
    "select_mcp_groups",
]
