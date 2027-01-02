"""对外统一 MCP 入口（WorkBuddy / Trae / Claude / Cursor 等外部客户端）。

## 形态

与 pi 共用的共享 MCP 进程**同注册表**：``build_http_app(mcp)`` 不新建任何工具，
只把同一个 ``mcp`` 的 streamable-http app 挂到两条路径：

- ``/mcp`` —— 内部路径，沿用 :class:`mcp_server.identity.RequestAuthMiddleware`
  （律师 JWT，行为与改造前完全一致）；
- ``/mcp/external``（及虚拟分组子路径 ``/mcp/external/<group>``）—— 对外统一入口
  （``FACHUAN_MCP_EXTERNAL_ENABLED=1`` 才启用，默认关闭），外层包
  :class:`ExternalTokenMiddleware`（外部令牌鉴权）。

两条路径共用同一个 ``MCPServer`` 注册表（465+ 个内置/UI/插件/外部源工具），
零重复注册。一个 :class:`CombinedASGIApp` 把两条子 app 的 lifespan 一起跑。

## 凭证方案（环境变量令牌表 + 数据库令牌模型双轨）

1. **环境变量令牌表**（``FACHUAN_MCP_EXTERNAL_TOKENS``）：运维托管，适合快速接入；
   每条 ``<username|user_id>:<token>[:<expires_at>]``，令牌长度 >= 24，
   全条目 ``hmac.compare_digest`` 常数时间比对；
2. **数据库令牌模型**（:class:`apps.agent.models.ExternalMcpToken`）：
   仅存 SHA-256 哈希、不存明文，支持按令牌配置 ``allowed_groups``（分组作用域）、
   ``max_risk_level``（默认 ``low``，最高 ``medium``，永不放行高危/破坏性）、
   ``rate_limit_per_minute``、``daily_quota``、过期时间与**在线即时吊销**（免重启）。

两轨命中后均查库确认绑定的律师账号存在且 ``is_active``（fail-closed 401，HTTP 模式
**绝不**回退服务账号），再为该请求铸一张**短时（2 分钟）内部 access token**放进
``request_authorization`` ContextVar；外部令牌原文不进入上游请求或日志。

## 工具面裁剪与能力发现（双侧对齐：看到的 = 能调的）

:class:`ExternalToolPolicyMiddleware` 挂在 MCP 中间件链最外层（审批闸门之前），
只对外部打标请求生效，**同时守护 ``tools/list`` 与 ``tools/call``**：

- **安全底线**：依赖内部 SSE 的 ``ui_*`` / ``ask_user`` / ``dispatch_research``，
  以及 ``HIGH`` / ``CRITICAL`` 与 ``DIRECT_PATTERNS`` 破坏性工具在 ``tools/list``
  中一律隐藏、在 ``tools/call`` 中一律拒绝；``MEDIUM`` 仅当数据库令牌显式授权
  ``max_risk_level="medium"`` 且参数未触发高危升级时放行；
- **分组与作用域**：支持令牌级 ``allowed_groups`` 硬边界，以及客户端级
  ``X-Fachuan-Tool-Groups`` 请求头、``/mcp/external/<group>`` 虚拟子路径、
  与 ``select_mcp_groups`` 会话级动态激活（支持推送 ``notifications/tools/list_changed``）；
- **发现元工具**：``list_mcp_capabilities`` / ``search_mcp_tools`` / ``select_mcp_groups``
  始终在外部入口可见，外部模型通过它们发现所有授权域与下游 MCP 源，再按**真名**调用；
- **禁止通用分发代理**：不提供 ``tool_call({name, args})``（见 ``tool_tiers.py`` 禁令）。
"""

from __future__ import annotations

import fnmatch
import hashlib
import hmac
import logging
import os
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AsyncExitStack
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote

from apps.agent.services.external_mcp_tokens import (
    ExternalTokenPrincipal,
    authenticate_db_token,
    check_and_consume_quota,
)
from mcp_server.tool_groups import (
    DISCOVERY_TOOLS,
    TOOL_GROUPS_HEADER,
    current_mcp_server_session,
    current_mcp_session_id,
    external_subpath_groups,
    get_session_groups,
    is_external_unsupported,
    parse_group_header,
    resolve_session_id_from_context,
    tool_matches_groups,
)

logger = logging.getLogger(__name__)

#: 开关：默认关闭。``1``/``true``/``on`` 才在 HTTP 入口挂载 ``/mcp/external``。
EXTERNAL_ENABLED_ENV = "FACHUAN_MCP_EXTERNAL_ENABLED"

#: 令牌表环境变量（``<username|user_id>:<token>[:<expires_at>]``，换行/逗号/分号分隔多条）。
EXTERNAL_TOKENS_ENV = "FACHUAN_MCP_EXTERNAL_TOKENS"

#: 环境变量令牌的默认每分钟限流（0 = 不限，兼容旧行为；生产建议显式配置）。
EXTERNAL_DEFAULT_RPM_ENV = "FACHUAN_MCP_EXTERNAL_DEFAULT_RPM"

#: 环境变量令牌的默认每日配额（0 = 不限，兼容旧行为）。
EXTERNAL_DEFAULT_DAILY_QUOTA_ENV = "FACHUAN_MCP_EXTERNAL_DEFAULT_DAILY_QUOTA"

#: 对外路径（与 ``/mcp`` 并列，同一进程）。
EXTERNAL_PATH = "/mcp/external"

#: 内部路径。
INTERNAL_PATH = "/mcp"

#: 外部请求标记头：由服务端 ExternalTokenMiddleware 注入（不是客户端可自定义的身份）。
EXTERNAL_HEADER = "x-fachuan-external"

#: 服务端从虚拟子路径（``/mcp/external/<groups>``）提取并注入的内部头。
EXTERNAL_SUBPATH_HEADER = "x-fachuan-subpath-groups"

#: 令牌最小长度：短令牌等于共享口令，禁止。
MIN_TOKEN_LENGTH = 24

#: 铸给外部请求的内部 access token 寿命（秒）：只覆盖单次请求的 REST 透传窗口。
INTERNAL_TOKEN_LIFETIME_SECONDS = 120

#: 外部请求标记：工具调用链读它决定策略；无标记 = 内部 pi/dsh 路径，行为不变。
external_request: ContextVar[bool] = ContextVar("fachuan_external_request", default=False)

#: 当前外部请求验签后的主体与授权策略（含 allowed_groups / max_risk_level / 限流配额）。
external_principal: ContextVar[ExternalTokenPrincipal | None] = ContextVar(
    "fachuan_external_principal",
    default=None,
)


def external_enabled() -> bool:
    """是否启用对外 MCP 入口（默认关闭，安全侧）。"""
    raw = (os.environ.get(EXTERNAL_ENABLED_ENV, "") or "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _env_non_negative_int(env_name: str, default: int = 0) -> int:
    raw = (os.environ.get(env_name, "") or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.warning("%s=%r 不是整数，回退默认 %d", env_name, raw, default)
        return default
    return max(0, value)


def _split_entries(raw: str) -> list[str]:
    """多条令牌按换行 / 逗号 / 分号分隔（不用 ``os.pathsep``：Linux 上是冒号，
    会与条目内部的 ``身份:令牌`` 分隔符冲突）。"""
    text = raw.replace("\r", "\n")
    for sep in (",", ";", "\n"):
        text = text.replace(sep, "\n")
    return [entry.strip() for entry in text.split("\n") if entry.strip()]


def _parse_expiry(raw: str) -> float:
    """解析 ``expires_at``；无法解析返回 ``0``（视为已过期，宁严不松）。"""
    text = (raw or "").strip()
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        pass
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def _parse_token_table(raw: str | None = None) -> list[tuple[str, str, float | None]]:
    """解析 ``FACHUAN_MCP_EXTERNAL_TOKENS`` → ``[(identity, token, expires_at), ...]``。

    identity 为用户名或数字 user_id（字符串原样，命中后解析）。非法条目只 warning，
    **不**打印令牌原文，也不中断其余条目。
    """
    source = os.environ.get(EXTERNAL_TOKENS_ENV, "") if raw is None else raw
    rows: list[tuple[str, str, float | None]] = []
    for entry in _split_entries(source):
        parts = entry.split(":")
        if len(parts) == 2:
            identity, token = (p.strip() for p in parts)
            expires_at: float | None = None
        elif len(parts) == 3:
            identity, token, expiry_raw = (p.strip() for p in parts)
            expires_at = _parse_expiry(expiry_raw)
            if expires_at == 0.0:
                logger.warning("%s 条目 expires_at 无法解析（该条按已过期处理，令牌不打印）", EXTERNAL_TOKENS_ENV)
        else:
            logger.warning("%s 存在无法解析的条目（已跳过，令牌不打印）", EXTERNAL_TOKENS_ENV)
            continue
        if not identity or len(token) < MIN_TOKEN_LENGTH:
            logger.warning(
                "%s 条目身份为空或令牌长度 < %d（已跳过，令牌不打印）", EXTERNAL_TOKENS_ENV, MIN_TOKEN_LENGTH
            )
            continue
        rows.append((identity, token, expires_at))
    return rows


def _resolve_external_user_id(identity: str) -> int | None:
    """把令牌绑定的身份（user_id 或 username）解析为 **active** 律师 id；失败回 ``None``。"""
    from django.contrib.auth import get_user_model

    user_model = get_user_model()
    if identity.isdigit():
        user = user_model.objects.filter(pk=int(identity)).first()
    else:
        user = user_model.objects.filter(username=identity).first()
    if user is None or not getattr(user, "is_active", False):
        return None
    return int(user.pk)


def _bearer_presented(raw_auth: str) -> str:
    text = (raw_auth or "").strip()
    if not text.lower().startswith("bearer"):
        return ""
    return text[len("bearer") :].strip()


def authenticate_external_token(raw_auth: str, *, now: float | None = None) -> ExternalTokenPrincipal | None:
    """校验外部令牌并返回完整主体与授权策略（先查 env 表，再查数据库 ``ExternalMcpToken``）。

    常数时间比对：env 表每个未过期条目都跑一次 ``compare_digest``，不因命中位置早退。
    找不到令牌、令牌过期/吊销、账号不存在/停用都返回 ``None``（调用方 fail-closed 401）。
    """
    presented = _bearer_presented(raw_auth)
    if len(presented) < MIN_TOKEN_LENGTH:
        return None
    current_time = time.time() if now is None else now
    matched_identity = ""
    matched_digest = ""
    for identity, token, expires_at in _parse_token_table():
        if expires_at is not None and current_time >= expires_at:
            continue
        if hmac.compare_digest(presented, token):
            matched_identity = identity
            matched_digest = hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]
    if matched_identity:
        from django.db import DatabaseError

        try:
            user_id = _resolve_external_user_id(matched_identity)
        except (DatabaseError, ValueError, TypeError):
            logger.warning("外部 MCP 令牌解析账号失败（按未认证处理）")
            return None
        if user_id is None:
            return None
        return ExternalTokenPrincipal(
            user_id=user_id,
            token_id=f"env:{matched_identity}:{matched_digest}",
            source="env",
            allowed_groups=frozenset(),
            max_risk_level="low",
            rate_limit_per_minute=_env_non_negative_int(EXTERNAL_DEFAULT_RPM_ENV, 0),
            daily_quota=_env_non_negative_int(EXTERNAL_DEFAULT_DAILY_QUOTA_ENV, 0),
            token_name=f"env:{matched_identity}",
        )

    now_dt = datetime.fromtimestamp(current_time, tz=UTC)
    return authenticate_db_token(presented, now=now_dt)


def match_external_token(raw_auth: str, *, now: float | None = None) -> int | None:
    """从 ``Authorization`` 头匹配外部令牌并解析 active 律师 id；任何失败回 ``None``。"""
    principal = authenticate_external_token(raw_auth, now=now)
    return principal.user_id if principal is not None else None


def _extract_subpath_groups(path: str) -> tuple[str, ...]:
    """从虚拟子路径 ``/mcp/external/<groups>`` 提取分组元组（纯路径 ``/mcp/external`` 返回空）。"""
    if not path.startswith(EXTERNAL_PATH + "/"):
        return ()
    tail = unquote(path[len(EXTERNAL_PATH) + 1 :]).strip("/")
    if not tail:
        return ()
    # 同时支持 /mcp/external/jufa、/mcp/external/cases,jufa 与 /mcp/external/cases/jufa
    return parse_group_header(tail.replace("/", ","))


def _mint_internal_access_token(user_id: int) -> str:
    """为已校验的外部身份铸一张短时内部 access token（不经服务账号，不落盘）。"""
    from datetime import timedelta
    from typing import Any as _Any

    from ninja_jwt.tokens import AccessToken

    token: _Any = AccessToken()
    token["user_id"] = user_id
    token["actor"] = "external_mcp"
    token.set_exp(lifetime=timedelta(seconds=INTERNAL_TOKEN_LIFETIME_SECONDS))
    return str(token)


async def _send_401(send: Any) -> None:
    """返回 401（JSON-RPC 风格 body，兼容 MCP 客户端错误展示；不回声令牌）。"""
    import json

    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "error": {
                "code": -32001,
                "message": "未认证：对外 MCP 入口要求有效的 Authorization: Bearer <外部令牌>",
            },
            "id": None,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(body)).encode()),
                (b"www-authenticate", b'Bearer realm="fachuan-mcp-external"'),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class ExternalTokenMiddleware:
    """对外入口的纯 ASGI 鉴权壳：外部令牌 → active 律师 id + 策略主体 → ContextVar。

    与 :class:`mcp_server.identity.RequestAuthMiddleware` 同等级校验：
    1. 缺/坏/过期/吊销令牌或账号停用 → 401（绝不回退服务账号，且不受
       ``FACHUAN_MCP_REQUIRE_AUTH=0`` 调试开关影响）；
    2. 把验签后的 ``user_id`` 与 ``ExternalTokenPrincipal`` 写入 ContextVar；
       为本次请求铸短时内部 JWT 放进 ``request_authorization``；
       并注入 ``X-Fachuan-External: 1`` 服务端头（先剥离客户端伪造头）；
    3. 支持虚拟子路径 ``/mcp/external/<groups>``：提取分组后重写内层路径为
       ``/mcp/external``，避免同一 MCP 注册表重复挂多套 Starlette app；
    4. finally 复位所有 ContextVar（并发请求互不串号）。
    """

    def __init__(self, app: Any) -> None:
        self._app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self._app(scope, receive, send)
            return

        from mcp_server.identity import (
            request_authorization,
            request_run_id,
            request_session_id,
            request_session_verified,
            request_user_id,
        )

        raw_auth = ""
        for name, value in scope.get("headers") or []:
            if name == b"authorization":
                raw_auth = value.decode("latin-1")
        # ORM 解析账号/令牌必须在同步线程里跑（async 上下文直接查库会抛 SynchronousOnlyOperation）。
        from asgiref.sync import sync_to_async

        principal = await sync_to_async(authenticate_external_token, thread_sensitive=True)(raw_auth)
        user_id = principal.user_id if principal is not None else None
        internal_auth = f"Bearer {_mint_internal_access_token(user_id)}" if user_id is not None else ""
        subpath_groups = _extract_subpath_groups(str(scope.get("path") or ""))

        auth_token = request_authorization.set(internal_auth)
        user_token = request_user_id.set(user_id)
        session_token = request_session_id.set("")
        verified_token = request_session_verified.set(None)
        run_token = request_run_id.set("")
        external_token = external_request.set(True)
        principal_token = external_principal.set(principal)
        subpath_token = external_subpath_groups.set(subpath_groups)
        try:
            if principal is None:
                logger.info("对外 MCP 入口拒绝未认证请求（缺少、无效、过期或已吊销外部令牌）")
                await _send_401(send)
                return
            inner_scope = dict(scope)
            if subpath_groups:
                inner_scope["path"] = EXTERNAL_PATH
                inner_scope["raw_path"] = EXTERNAL_PATH.encode("ascii")
            # 剥离客户端可能伪造的内部服务端头，再注入可信标记头
            strip_names = {EXTERNAL_HEADER.encode(), EXTERNAL_SUBPATH_HEADER.encode()}
            headers = [(k, v) for k, v in (scope.get("headers") or []) if k.lower() not in strip_names]
            headers.append((EXTERNAL_HEADER.encode(), b"1"))
            if subpath_groups:
                headers.append((EXTERNAL_SUBPATH_HEADER.encode(), ",".join(subpath_groups).encode("utf-8")))
            inner_scope["headers"] = headers
            await self._app(inner_scope, receive, send)
        finally:
            external_subpath_groups.reset(subpath_token)
            external_principal.reset(principal_token)
            external_request.reset(external_token)
            request_run_id.reset(run_token)
            request_session_verified.reset(verified_token)
            request_session_id.reset(session_token)
            request_user_id.reset(user_token)
            request_authorization.reset(auth_token)


def _external_denied_result(text: str) -> Any:
    from mcp.types import CallToolResult, TextContent

    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        is_error=True,
    )


def _request_is_external(ctx: Any) -> bool:
    """当前 MCP 请求是否来自对外入口（ContextVar 或服务端注入头任一命中）。"""
    if external_request.get():
        return True
    request = getattr(ctx, "request", None)
    headers = getattr(request, "headers", None)
    if headers is None:
        return False
    try:
        return str(headers.get(EXTERNAL_HEADER, "")).strip() == "1"
    except (TypeError, ValueError):
        return False


def _subpath_groups_from_context(ctx: Any) -> tuple[str, ...]:
    groups = external_subpath_groups.get()
    if groups:
        return groups
    request = getattr(ctx, "request", None)
    headers = getattr(request, "headers", None)
    if headers is None:
        return ()
    try:
        return parse_group_header(headers.get(EXTERNAL_SUBPATH_HEADER))
    except (TypeError, ValueError):
        return ()


def is_tool_allowed_for_external(
    tool_name: str,
    tool_args: dict[str, Any] | None = None,
    *,
    principal: ExternalTokenPrincipal | None = None,
    annotations: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """判定某个工具在对外统一入口上是否允许暴露/调用（``tools/list`` 与 ``tools/call`` 单一真相）。"""
    from apps.agent.services.approval import RiskLevel, classify_risk
    from apps.agent.services.approval.risk import short_tool_name
    from mcp_server.tool_approval_gate import annotations_for
    from mcp_server.tool_tiers import DIRECT_PATTERNS

    short = short_tool_name(tool_name)
    if not short:
        return False, "工具名为空"
    if short in DISCOVERY_TOOLS:
        return True, ""
    if is_external_unsupported(short):
        return (
            False,
            f"工具 {short} 未执行：该工具依赖法穿内部会话 SSE/前端页面通道，"
            "不能在对外统一 MCP 入口执行。请勿重复调用同一工具。",
        )

    eff_annotations = annotations if annotations is not None else annotations_for(tool_name)
    level = classify_risk(tool_name, tool_args or {}, annotations=eff_annotations)
    destructive = any(fnmatch.fnmatchcase(short, pattern) for pattern in DIRECT_PATTERNS)

    max_risk = principal.max_risk_level if principal is not None else "low"
    allowed_levels = {RiskLevel.LOW} if max_risk != "medium" else {RiskLevel.LOW, RiskLevel.MEDIUM}
    if level not in allowed_levels or destructive:
        return (
            False,
            f"工具 {short} 未执行：对外统一 MCP 入口仅允许最高风险等级={max_risk} 的非破坏性工具。"
            f"该工具风险等级={getattr(level, 'value', str(level))}，写操作与需审批/破坏性工具"
            "必须回到法穿内部会话（带审批卡与 SSE 会话）执行。请勿重复调用同一工具。",
        )

    if principal is not None and principal.allowed_groups:
        if not tool_matches_groups(short, principal.allowed_groups):
            allowed_list = ", ".join(sorted(principal.allowed_groups))
            return (
                False,
                f"工具 {short} 未执行：当前外部 MCP 令牌的作用域仅限于分组 [{allowed_list}]。"
                "可调用 list_mcp_capabilities 查看本令牌授权的工具分组，请勿重复调用未授权工具。",
            )

    return True, ""


def _filter_external_tools_list(
    tools: list[dict[str, Any]],
    *,
    ctx: Any,
    principal: ExternalTokenPrincipal | None,
) -> list[dict[str, Any]]:
    """对外入口的 ``tools/list`` 过滤：先过安全/作用域底线，再按 tier/groups/子路径/会话激活裁剪。"""
    from mcp_server.tool_tier_gate import TIER_LITE, is_direct_tool, requested_tier

    callable_tools: list[dict[str, Any]] = []
    for tool in tools:
        name = str(tool.get("name", ""))
        raw_ann = tool.get("annotations")
        ann = dict(raw_ann) if isinstance(raw_ann, Mapping) else None
        allowed, _ = is_tool_allowed_for_external(name, principal=principal, annotations=ann)
        if allowed:
            callable_tools.append(tool)

    request = getattr(ctx, "request", None)
    headers = getattr(request, "headers", None) if request is not None else None
    tier = requested_tier(headers)
    header_groups = parse_group_header(headers.get(TOOL_GROUPS_HEADER) if headers is not None else None)
    subpath_groups = _subpath_groups_from_context(ctx)
    session_groups = get_session_groups(resolve_session_id_from_context(ctx))
    requested_groups = tuple(dict.fromkeys((*subpath_groups, *header_groups, *session_groups)))

    if requested_groups:
        return [
            tool
            for tool in callable_tools
            if (
                str(tool.get("name", "")) in DISCOVERY_TOOLS
                or (tier == TIER_LITE and is_direct_tool(str(tool.get("name", ""))))
                or tool_matches_groups(str(tool.get("name", "")), requested_groups)
            )
        ]

    if tier == TIER_LITE:
        return [
            tool
            for tool in callable_tools
            if str(tool.get("name", "")) in DISCOVERY_TOOLS or is_direct_tool(str(tool.get("name", "")))
        ]

    return callable_tools


class ExternalToolPolicyMiddleware:
    """MCP 中间件链上的外部策略：仅当外部请求标记为真时生效。

    - ``tools/list``：先剔除所有外部不可调用工具（高危/破坏性/未授权写/UI SSE/越域工具），
      再按 ``X-Fachuan-Tool-Tier``、``X-Fachuan-Tool-Groups``、虚拟子路径与会话激活分组裁剪；
    - ``tools/call``：按同一判据校验风险与作用域，并扣减令牌级每分钟限流与日配额；
      未通过直接返回 ``isError=True``（不调用 ``call_next``，不触发审批等待、工具不执行）；
    - 无打标请求（内部 pi / dsh）：原样透传，行为逐字不变。
    """

    async def __call__(self, ctx: Any, call_next: Callable[[Any], Awaitable[Any]]) -> Any:
        if not _request_is_external(ctx):
            return await call_next(ctx)

        sid_token = current_mcp_session_id.set(resolve_session_id_from_context(ctx))
        sess_token = current_mcp_server_session.set(getattr(ctx, "session", None))
        try:
            principal = external_principal.get()

            if ctx.method == "tools/list":
                result = await call_next(ctx)
                if not isinstance(result, dict):
                    return result
                tools = result.get("tools")
                if not isinstance(tools, list):
                    return result
                filtered = _filter_external_tools_list(tools, ctx=ctx, principal=principal)
                logger.debug("外部 MCP tools/list 过滤 %d → %d 个工具", len(tools), len(filtered))
                return {**result, "tools": filtered}

            if ctx.method != "tools/call":
                return await call_next(ctx)

            from apps.agent.services.approval.risk import short_tool_name
            from mcp_server.tool_approval_gate import _parse_tool_call

            tool_name, tool_args = _parse_tool_call(ctx.params)
            if not tool_name:
                return await call_next(ctx)

            short = short_tool_name(tool_name)
            allowed, denial_reason = is_tool_allowed_for_external(tool_name, tool_args, principal=principal)
            if not allowed:
                from mcp_server.identity import current_user_id

                logger.info(
                    "外部 MCP 入口拒绝工具调用 tool=%s user=%s token=%s",
                    short,
                    current_user_id(),
                    principal.token_id if principal is not None else "unknown",
                )
                return _external_denied_result(denial_reason)

            if principal is not None and (principal.rate_limit_per_minute > 0 or principal.daily_quota > 0):
                from asgiref.sync import sync_to_async

                quota_ok, quota_reason = await sync_to_async(check_and_consume_quota, thread_sensitive=True)(principal)
                if not quota_ok:
                    logger.warning(
                        "外部 MCP 入口限流/配额拦截 tool=%s user=%s token=%s",
                        short,
                        principal.user_id,
                        principal.token_id,
                    )
                    return _external_denied_result(quota_reason)

            return await call_next(ctx)
        finally:
            current_mcp_server_session.reset(sess_token)
            current_mcp_session_id.reset(sid_token)


#: 进程级单例：幂等挂载的判据。
_EXTERNAL_POLICY = ExternalToolPolicyMiddleware()


def install_external_policy(server: Any) -> bool:
    """把外部策略中间件挂到 ``server.middleware``（幂等，插在用户中间件最外层）。

    插在**审批闸门之前**：外部请求拦高危工具必须是「直接拒绝、不排队等审批」。
    SDK 内置中间件（OpenTelemetry / RequestStateBoundary）保持在最外层不动。
    """
    chain = server.middleware
    if any(item is _EXTERNAL_POLICY for item in chain):
        return False
    insert_at = 0
    for index, item in enumerate(chain):
        module = type(item).__module__ or ""
        if module.startswith("mcp.server."):
            insert_at = index + 1
        else:
            break
    chain.insert(insert_at, _EXTERNAL_POLICY)
    logger.info("外部 MCP 策略中间件已挂载（仅 external_request 打标请求生效）")
    return True


#: 对外入口允许的 Host（DNS rebinding 保护）。未配 = 仅本机回环（与共享 MCP 默认一致）。
EXTERNAL_ALLOWED_HOSTS_ENV = "FACHUAN_MCP_EXTERNAL_ALLOWED_HOSTS"


def _transport_security_for_external() -> Any:
    """对外入口的 TransportSecuritySettings：从 ``FACHUAN_MCP_EXTERNAL_ALLOWED_HOSTS``
    读白名单（逗号分隔，如 ``mcp.example.com,127.0.0.1:*``）；未配时仅允许回环。

    为什么必须可配：nginx 反代会把外部域名原样放在 ``Host`` 头，SDK 默认的
    localhost-only 白名单会直接回 421。保持保护开启（可以关，但不默认关）。
    """
    from mcp.server.transport_security import TransportSecuritySettings

    raw = (os.environ.get(EXTERNAL_ALLOWED_HOSTS_ENV, "") or "").strip()
    if raw:
        hosts = [item.strip() for item in raw.replace(";", ",").split(",") if item.strip()]
        origins = [f"https://{h.split(':')[0]}" for h in hosts if not h.startswith(("127.", "localhost", "[::1]"))]
    else:
        hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*", "127.0.0.1", "localhost", "[::1]"]
        origins = []
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        allowed_origins=origins,
    )


def build_external_app(mcp: Any) -> Any:
    """构建对外统一入口的 ASGI app（同注册表 ``mcp``，路径 ``/mcp/external``）。"""
    install_external_policy(mcp)
    inner = mcp.streamable_http_app(
        streamable_http_path=EXTERNAL_PATH,
        transport_security=_transport_security_for_external(),
    )
    return ExternalTokenMiddleware(inner)


class CombinedASGIApp:
    """按路径前缀把多个子 ASGI app 组合起来（同时合并子 app 的 lifespan）。

    MCP 的 streamable-http 会话管理器需要在 lifespan 里 ``run()``；两条路径各自
    持有一个 session manager（同一个 lowlevel server），这里用 ``AsyncExitStack``
    在启动时依次进入、关闭时逆序退出。
    """

    def __init__(
        self, routes: list[tuple[str, Any]], *, not_found_headers: list[tuple[bytes, bytes]] | None = None
    ) -> None:
        self._routes = routes
        self._not_found_headers = not_found_headers or []

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "lifespan":
            await self._lifespan(receive, send)
            return
        path = str(scope.get("path") or "")
        for prefix, app in self._routes:
            if path == prefix or path.startswith(prefix + "/"):
                await app(scope, receive, send)
                return
        body = b'{"detail":"Not Found"}'
        await send(
            {
                "type": "http.response.start",
                "status": 404,
                "headers": [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"content-length", str(len(body)).encode()),
                    *self._not_found_headers,
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def _lifespan(self, receive: Any, send: Any) -> None:
        started = False
        try:
            await receive()  # lifespan.startup
            async with AsyncExitStack() as stack:
                for _, app in self._routes:
                    # 外层可能包着鉴权中间件（没有 ``.router``）；剥到里面的 Starlette app 再取 lifespan
                    inner = app
                    for _ in range(4):
                        if getattr(inner, "router", None) is not None:
                            break
                        inner = getattr(inner, "_app", None)
                        if inner is None:
                            break
                    router = getattr(inner, "router", None)
                    lifespan_context = getattr(router, "lifespan_context", None)
                    if lifespan_context is not None:
                        await stack.enter_async_context(lifespan_context(inner))
                await send({"type": "lifespan.startup.complete"})
                started = True
                while True:
                    message = await receive()
                    if message.get("type") == "lifespan.shutdown":
                        break
            await send({"type": "lifespan.shutdown.complete"})
        except BaseException as exc:  # 透传 Starlette 启动失败语义
            if started:
                await send({"type": "lifespan.shutdown.failed", "message": repr(exc)})
            else:
                await send({"type": "lifespan.startup.failed", "message": repr(exc)})
            raise


def build_http_app(mcp: Any, *, main_app: Any | None = None) -> Any:
    """构建 HTTP 入口（``__main__`` 用）：内部 ``/mcp`` + 可选的 ``/mcp/external``。"""
    if main_app is None:
        from mcp_server.identity import RequestAuthMiddleware

        main_app = RequestAuthMiddleware(mcp.streamable_http_app())
    if not external_enabled():
        return main_app
    external_app = build_external_app(mcp)
    logger.info("对外统一 MCP 入口已启用: %s（内部 %s 行为不变）", EXTERNAL_PATH, INTERNAL_PATH)
    return CombinedASGIApp([(EXTERNAL_PATH, external_app), (INTERNAL_PATH, main_app)])


def allowed_external_tools(server: Any, *, principal: ExternalTokenPrincipal | None = None) -> set[str]:
    """外部入口实际放行的工具名集合（与 ``ExternalToolPolicyMiddleware`` 同源判据）——给测试/文档用。"""
    names: set[str] = set()
    for tool in server._tool_manager.list_tools():
        name = getattr(tool, "name", "")
        allowed, _ = is_tool_allowed_for_external(name, principal=principal)
        if allowed:
            names.add(name)
    return names
