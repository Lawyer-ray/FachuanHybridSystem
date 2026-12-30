"""对外统一 MCP 入口（WorkBuddy / Trae 等外部客户端）。

## 形态

与 pi 共用的共享 MCP 进程**同注册表**：``build_http_app(mcp)`` 不新建任何工具，
只把同一个 ``mcp`` 的 streamable-http app 挂到两条路径：

- ``/mcp`` —— 内部路径，沿用 :class:`mcp_server.identity.RequestAuthMiddleware`
  （律师 JWT，行为与改造前完全一致）；
- ``/mcp/external`` —— 对外统一入口（``FACHUAN_MCP_EXTERNAL_ENABLED=1`` 才启用，
  默认关闭），外层包 :class:`ExternalTokenMiddleware`（外部令牌鉴权）。

两条路径共用同一个 ``MCPServer`` 注册表（460+ 个内置/UI/插件/外部源工具），
零重复注册。一个 :class:`CombinedASGIApp` 把两条子 app 的 lifespan 一起跑。

## 凭证方案（第一版：环境变量令牌表 → 律师账号）

外部工具没有律师 JWT 会话，也不该拿律师密码换 token。第一版用**运维托管的外部令牌表**
：明文只存在 ``backend/.env``（不入库、不进日志、不进 URL query）。

``FACHUAN_MCP_EXTERNAL_TOKENS`` 多条用 ``os.pathsep``（``:`` on Linux）或换行分隔；
令牌本身请用 URL-safe 字符（不含冒号）。每条支持两种写法：

- ``<username>:<token>`` / ``<username>:<token>:<expires_at>``；
- ``<user_id>:<token>`` / ``<user_id>:<token>:<expires_at>``。

``expires_at`` 可选，Unix 秒或 ISO-8601（如 ``2027-01-01T00:00:00+08:00``）；过期即拒。
令牌长度必须 >= :data:`MIN_TOKEN_LENGTH`（24），比对用 :func:`hmac.compare_digest`
（每条都比对一次，不因命中位置不同而改变耗时）。命中后查库确认账号存在且
``is_active``（与 ``RequestAuthMiddleware`` 的 R2-06 同等级校验），否则 401。
HTTP 模式下**绝不**回退服务账号。

令牌命中后，中间件为该请求铸一张**短时（2 分钟）内部 access token**放进
``request_authorization`` ContextVar，下游 REST 透传与 workflow 直连 ORM 工具
走的仍是现有「以该律师身份执行」链路；外部令牌原文不会进入上游请求。

## 审批 / 危险工具策略

外部请求打标（ContextVar ``external_request`` + 服务端注入的
``X-Fachuan-External`` 请求头）。:class:`ExternalToolPolicyMiddleware` 挂在 MCP
中间件链最外层（审批闸门之前），只对打标请求生效：

- ``tools/call``：``classify_risk`` 非 LOW（MEDIUM/HIGH/CRITICAL）或命中
  :data:`mcp_server.tool_tiers.DIRECT_PATTERNS` 的破坏性名字 → **直接返回
  ``isError`` 拒绝，不发起审批、不等待 SSE**；
- LOW 只读工具：放行，继续走既有审批/取消闸门（低风险本就需要免审批）；
- 无打标请求（内部 pi / dsh）：全部原样透传，行为不变。

不变量：对外入口**不能**绕过审批/审计。也**不**提供任何 ``tool_call({name,args})``
通用分发代理（见 ``tool_tiers.py`` 的明确禁令）；客户端按全量或 lite 层里看到的
真名调用，审批/分级按真名判定。
"""

from __future__ import annotations

import hmac
import logging
import os
import time
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AsyncExitStack
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

#: 开关：默认关闭。``1``/``true``/``on`` 才在 HTTP 入口挂载 ``/mcp/external``。
EXTERNAL_ENABLED_ENV = "FACHUAN_MCP_EXTERNAL_ENABLED"

#: 令牌表环境变量（``<username|user_id>:<token>[:<expires_at>]``，冒号或换行分隔多条）。
EXTERNAL_TOKENS_ENV = "FACHUAN_MCP_EXTERNAL_TOKENS"

#: 对外路径（与 ``/mcp`` 并列，同一进程）。
EXTERNAL_PATH = "/mcp/external"

#: 内部路径。
INTERNAL_PATH = "/mcp"

#: 外部请求标记头：由服务端 ExternalTokenMiddleware 注入（不是客户端可自定义的身份）。
EXTERNAL_HEADER = "x-fachuan-external"

#: 令牌最小长度：短令牌等于共享口令，禁止。
MIN_TOKEN_LENGTH = 24

#: 铸给外部请求的内部 access token 寿命（秒）：只覆盖单次请求的 REST 透传窗口。
INTERNAL_TOKEN_LIFETIME_SECONDS = 120

#: 外部请求标记：工具调用链读它决定策略；无标记 = 内部 pi/dsh 路径，行为不变。
external_request: ContextVar[bool] = ContextVar("fachuan_external_request", default=False)


def external_enabled() -> bool:
    """是否启用对外 MCP 入口（默认关闭，安全侧）。"""
    raw = (os.environ.get(EXTERNAL_ENABLED_ENV, "") or "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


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


def match_external_token(raw_auth: str, *, now: float | None = None) -> int | None:
    """从 ``Authorization`` 头匹配外部令牌并解析 active 律师 id；任何失败回 ``None``。

    常数时间比对：每个未过期条目都跑一次 ``compare_digest``，不因命中位置早退。
    找不到令牌、令牌过期、账号不存在/停用都返回 ``None``（调用方 fail-closed 401）。
    """
    presented = _bearer_presented(raw_auth)
    if len(presented) < MIN_TOKEN_LENGTH:
        return None
    current_time = time.time() if now is None else now
    matched_identity = ""
    for identity, token, expires_at in _parse_token_table():
        if expires_at is not None and current_time >= expires_at:
            continue
        if hmac.compare_digest(presented, token):
            matched_identity = identity
    if not matched_identity:
        return None
    from django.db import DatabaseError

    try:
        return _resolve_external_user_id(matched_identity)
    except (DatabaseError, ValueError, TypeError):
        logger.warning("外部 MCP 令牌解析账号失败（按未认证处理）")
        return None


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
    """对外入口的纯 ASGI 鉴权壳：外部令牌 → active 律师 id → ContextVar。

    与 :class:`mcp_server.identity.RequestAuthMiddleware` 同等级校验：
    1. 缺/坏 ``Authorization: Bearer`` → 401（绝不回退服务账号，且不受
       ``FACHUAN_MCP_REQUIRE_AUTH=0`` 调试开关影响）；
    2. 令牌命中后查库确认账号存在且 ``is_active`` → 否则 401；
    3. 把验签后的 ``user_id`` 写入 ``request_user_id``；为本次请求铸短时内部 JWT
       放进 ``request_authorization``（下游 REST 透传/工作流工具照常以律师身份执行）；
       并把 ``external_request`` 标记为 ``True`` + 向内层 scope 注入
       ``X-Fachuan-External: 1``（跨 task 也可靠）；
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
        # ORM 解析账号必须在同步线程里跑（async 上下文直接查库会抛 SynchronousOnlyOperation）。
        from asgiref.sync import sync_to_async

        user_id = await sync_to_async(match_external_token, thread_sensitive=True)(raw_auth)
        internal_auth = f"Bearer {_mint_internal_access_token(user_id)}" if user_id is not None else ""
        auth_token = request_authorization.set(internal_auth)
        user_token = request_user_id.set(user_id)
        session_token = request_session_id.set("")
        verified_token = request_session_verified.set(None)
        run_token = request_run_id.set("")
        external_token = external_request.set(True)
        try:
            if user_id is None:
                logger.info("对外 MCP 入口拒绝未认证请求（缺少或无效外部令牌）")
                await _send_401(send)
                return
            inner_scope = dict(scope)
            headers = list(scope.get("headers") or [])
            headers.append((EXTERNAL_HEADER.encode(), b"1"))
            inner_scope["headers"] = headers
            await self._app(inner_scope, receive, send)
        finally:
            external_request.reset(external_token)
            request_run_id.reset(run_token)
            request_session_verified.reset(verified_token)
            request_session_id.reset(session_token)
            request_user_id.reset(user_token)
            request_authorization.reset(auth_token)


def _external_denied_result(tool_name: str, level: Any) -> Any:
    from mcp.types import CallToolResult, TextContent

    return CallToolResult(
        content=[
            TextContent(
                type="text",
                text=(
                    f"工具 {tool_name} 未执行：对外统一 MCP 入口（WorkBuddy/Trae）只允许只读/低风险工具。"
                    f"该工具风险等级={getattr(level, 'value', str(level))}，写操作与需审批/破坏性工具"
                    "必须回到法穿内部会话（带审批卡与 SSE 会话）执行。请勿重复调用同一工具。"
                ),
            )
        ],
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


class ExternalToolPolicyMiddleware:
    """MCP 中间件链上的外部策略：仅当外部请求标记为真时生效。

    - 非 ``tools/call``：透传；
    - ``tools/call``：``classify_risk`` 非 LOW 或命中 ``DIRECT_PATTERNS`` → 拒绝
      （不调用 ``call_next``，因此不会触发审批等待、工具不执行）；
    - LOW：放行（继续走既有审批/取消闸门）。
    """

    async def __call__(self, ctx: Any, call_next: Callable[[Any], Awaitable[Any]]) -> Any:
        if not _request_is_external(ctx) or ctx.method != "tools/call":
            return await call_next(ctx)
        import fnmatch

        from apps.agent.services.approval import RiskLevel, classify_risk
        from apps.agent.services.approval.risk import short_tool_name
        from mcp_server.tool_approval_gate import _parse_tool_call, annotations_for
        from mcp_server.tool_tiers import DIRECT_PATTERNS

        tool_name, tool_args = _parse_tool_call(ctx.params)
        if not tool_name:
            return await call_next(ctx)
        short = short_tool_name(tool_name)
        level = classify_risk(tool_name, tool_args, annotations=annotations_for(tool_name))
        destructive = any(fnmatch.fnmatchcase(short, pattern) for pattern in DIRECT_PATTERNS)
        if level != RiskLevel.LOW or destructive:
            from mcp_server.identity import current_user_id

            logger.info(
                "外部 MCP 入口拒绝非只读工具 tool=%s level=%s user=%s",
                short,
                getattr(level, "value", str(level)),
                current_user_id(),
            )
            return _external_denied_result(short, level)
        return await call_next(ctx)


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


def allowed_external_tools(server: Any) -> set[str]:
    """外部入口实际放行的工具名集合（只读/LOW 且非破坏性）——给测试/文档用。"""
    import fnmatch

    from apps.agent.services.approval import RiskLevel, classify_risk
    from mcp_server.tool_approval_gate import annotations_for
    from mcp_server.tool_tiers import DIRECT_PATTERNS

    names: set[str] = set()
    for tool in server._tool_manager.list_tools():
        name = getattr(tool, "name", "")
        level = classify_risk(name, {}, annotations=annotations_for(name))
        if level == RiskLevel.LOW and not any(fnmatch.fnmatchcase(name, pattern) for pattern in DIRECT_PATTERNS):
            names.add(name)
    return names
