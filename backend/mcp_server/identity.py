"""按请求透传用户身份 —— agent 的工具调用以真实律师身份执行。

## 为什么

``mcp_server`` 默认用服务账号（``FACHUAN_USERNAME``，超管）调 REST API。
共享 MCP（streamable-http）模式下所有用户的 agent 连的都是同一个 server
进程，若不区分身份，任何律师都能借 agent 读到全所数据，写操作的审计也
记在服务账号名下（confused deputy）。

## 机制

``apps/agent`` 为每轮对话铸「当前律师」的 access token，经 pi 的 ``mcp.json``
以 ``Authorization: Bearer ${FACHUAN_USER_TOKEN}`` 头发来。本模块的纯 ASGI
中间件把该头存入 ContextVar，``client.py`` 发上游请求时优先透传它：

- ContextVar 在 ASGI 请求任务里设置，Starlette → MCP 会话 → 工具协程同任务
  可见；anyio 的 ``to_thread`` 会把 context 拷贝进工作线程，**同步工具同样
  读得到**。
- 头的真伪由本模块**本地验签**（ninja_jwt 的 access token：签名 + ``exp`` +
  token 类型）判定，不看前缀/长度——否则任意 ``Bearer x`` 都能过；HTTP 模式下
  还会查库确认账号仍存在且 ``is_active``（R2-06，停用/已删账号的旧 token 立即 401）。
- stdio 模式 / 无 Authorization 头 / 头不是合法 Bearer：回退服务账号（保持
  既有行为，手工 ``pi``、脚本等场景不受影响）；HTTP 模式缺 Bearer 一律 401。

另一个请求头 ``X-Fachuan-Run-Id``（运行标识）走同一套 ContextVar 机制，但它
**不是身份**：缺失只是空串（``dispatch_research`` 据此记不下父运行、也就不
转发子帧），绝不影响上面的鉴权判定。
"""

from __future__ import annotations

import logging
from contextvars import ContextVar
from typing import Any

from .config import http_transport_enabled, require_request_auth

logger = logging.getLogger(__name__)

#: 当前 HTTP 请求的 Authorization 头原文（无则空串）
request_authorization: ContextVar[str] = ContextVar("fachuan_request_authorization", default="")

#: 验签通过的 access token 里的用户 id（``user_id`` claim）；无有效 Bearer 时为 ``None``。
#:
#: 为什么单独立一个 ContextVar：身份只能来自**验签结果**。若下游自己切分
#: ``request_authorization`` 再取 claim，就等于相信未验签的载荷（伪造 uid）。
request_user_id: ContextVar[int | None] = ContextVar("fachuan_request_user_id", default=None)

#: 当前 HTTP 请求携带的会话标识（来自 ``X-Fachuan-Session``）。
#:
#: 为什么需要它：``ask_user`` 要把提问推到**对的** SSE 通道，而 MCP 进程
#: 服务所有律师的所有会话。pi 每请求起一个进程，``chat_service`` 已把
#: ``FACHUAN_SESSION_ID`` 注入子进程 env，``mcp.json`` 再用 header 把它带过来。
request_session_id: ContextVar[str] = ContextVar("fachuan_request_session_id", default="")

#: 本请求内已校验的会话标识（``(校验时的当前值, 归一化 UUID)``）；未校验 / 不匹配时为空。
#: ``validated_session_id`` 是同步消费者（如 ``client._with_session_header``）的唯一出口，
#: 未经 ``verified_session_id()`` 校验的原始头永远读不到（fail-closed）。
request_session_verified: ContextVar[tuple[str, str] | None] = ContextVar(
    "fachuan_request_session_verified", default=None
)

#: 当前 HTTP 请求携带的运行标识（来自 ``X-Fachuan-Run-Id``）。
#:
#: 为什么需要它：``dispatch_research`` 要把「父运行」记进
#: ``AgentSubtask.parent_run_id``，前端才能把子 agent 的帧按 ``agent +
#: parent_run_id`` 分栏。而会话头给的是**调用方的**会话——子 agent 随后也用
#: 自己的会话 id 连同一个 MCP 服务，只看它会丢掉「父」这一级。
#:
#: 缺失 = 空串（与 ``request_session_id`` 同口径），**不影响鉴权**：身份只来自
#: Authorization。
request_run_id: ContextVar[str] = ContextVar("fachuan_request_run_id", default="")


SESSION_HEADER = "x-fachuan-session"
RUN_ID_HEADER = "x-fachuan-run-id"

#: 律师 id 在 access token 载荷里的 claim 名（ninja_jwt ``USER_ID_CLAIM`` 默认值）。
USER_ID_CLAIM = "user_id"


def current_user_id() -> int | None:
    """当前请求验签通过的用户 id；没有可信 Bearer 时为 ``None``。"""
    return request_user_id.get()


def current_session_id() -> str:
    """当前会话标识（无则空串；**未经归属校验**的原始请求头值）。

    会话头不是身份：它只说明调用方「声称」在哪个会话里，不证明这个会话属于当前
    用户。需要把会话头交给下游（发 SSE / 落审计 / 当幂等键）的入口一律不得直接用它，
    应使用 :func:`verified_session_id`（异步、查库校验归属），或在服务层传 ``user_id``
    做同款校验。
    """
    return request_session_id.get().strip()


async def verified_session_id() -> str:
    """当前会话标识（**已校验归属**）；缺身份 / 越权 / 不存在一律返回空串。

    共享 MCP 一份进程服务全所，``X-Fachuan-Session`` 又是调用方自报的普通请求头
    （无签名、无归属绑定）。若直接信任它，任意持有效律师 JWT 的调用方可把它改成
    他人会话 UUID，向他人 SSE 通道注入 ui_action / 审批卡，或把审批挂到他人会话上。

    因此：身份只取 Authorization 本地验签的 ``current_user_id()``，会话头必须能与
    ``AgentSession.user_id`` 对上才算数（同 :mod:`apps.agent.services.question` 的
    ``session.user_id != user_id`` 口径）。**无验签身份同样 fail-closed**（返回空串），
    绝不回退用会话自己的 ``user_id`` 当操作者。

    **校验通过后会把当前请求的会话 ContextVar 就地改写为规范化值（失败则写成空串）**：
    同一请求内后续的 ``client._headers`` 透传给 REST、``propose_write_patch`` 的
    ``session_id``、``ask_user`` 等消费者读到的都只会是已验过的值（或空），不需要
    各自再查一次库。一个 tools/call 里取消闸门 / 审批闸门 / 工具本体会多次调用本
    函数，侧写后再次进入只会对已验过的规范 UUID 再确认一次（单条 EXISTS，代价可忽略）。

    注意：本函数会查一次 DB（按 UUID + user_id 的存在性查询），只应在真正要消费
    会话头的入口调用（审批闸门 / 取消闸门 / 派子任务 / UI 动作），不要放进每个 HTTP
    请求都要跑的 ASGI 中间件。
    """
    raw = request_session_id.get().strip()
    if not raw:
        request_session_verified.set(None)
        return ""
    user_id = current_user_id()
    if user_id is None:
        logger.warning("收到 X-Fachuan-Session 但请求没有验签用户身份，按无会话处理")
        request_session_id.set("")
        request_session_verified.set(None)
        return ""
    from apps.agent.services.session_service import owned_session_id

    owned = await owned_session_id(raw, user_id)
    if not owned:
        logger.warning("X-Fachuan-Session 不属于当前用户（或不存在），按无会话处理: user=%s", user_id)
        request_session_id.set("")
        request_session_verified.set(None)
        return ""
    # 就地归一：同一请求后面的会话头消费者只能读到已校验的规范 UUID。
    request_session_id.set(owned)
    request_session_verified.set((owned, owned))
    return owned


def validated_session_id() -> str:
    """同步读取**已由 ``verified_session_id()`` 校验过**的会话标识；未校验一律空串。

    ``_with_session_header`` 等同步消费者只读这里，不再直接信任原始 ``X-Fachuan-Session``：
    即使某条链路没有经过校验中间件，原始头也不会被透传（fail-closed）。
    """
    current = request_session_id.get().strip()
    if not current:
        return ""
    verified = request_session_verified.get()
    if verified is None or verified[0] != current:
        return ""
    return verified[1]


def current_run_id() -> str:
    """当前运行标识（无则空串）。"""
    return request_run_id.get().strip()


def passthrough_authorization() -> str:
    """返回可直接用于上游请求的 Authorization 值；无有效 Bearer 时为空串。"""
    value = request_authorization.get().strip()
    if _bearer_token(value):
        return value
    return ""


class RequestAuthMiddleware:
    """纯 ASGI 中间件：把 Authorization 头写进 ContextVar，并在 HTTP 模式强制鉴权。

    ## 安全边界（2026-10-28 审计实测）

    本服务在 streamable-http 模式下绑 ``127.0.0.1:8011`` 常驻，一份进程服务全所。
    早期实现只写 ContextVar、不做任何校验：无 ``Authorization`` 头的请求会静默回退
    到 ``config.USERNAME/PASSWORD`` 换来的**服务账号（超管）** token。实测（无任何
    凭证）：

    ```
    POST /mcp {"method":"initialize"}              → 200
    POST /mcp {"method":"tools/call","list_cases"} → 返回真实客户案件
    ```

    即本机任意进程（其他用户 shell / 被 XSS 的前端 / 恶意依赖脚本 / 其他 agent
    会话）都能绕过 JWT、租户隔离与审批读到全所数据。

    因此 HTTP 模式下：**缺 Bearer 或 Bearer 验签不过（签名 / 过期 / 非 access
    token）一律 401**，不再回退。身份只能来自每个请求自带的 Authorization 头。
    R2-06 起还对验签通过的用户 id 查一次库：账号不存在或 ``is_active=False`` 同样
    401（停用/删除账号的旧 access token 不能继续驱动直连 ORM 工具）。
    """

    def __init__(self, app: Any) -> None:
        self._app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self._app(scope, receive, send)
            return

        raw_auth = session_id = run_id = ""
        for name, value in scope.get("headers") or []:
            if name == b"authorization":
                raw_auth = value.decode("latin-1")
            elif name == SESSION_HEADER.encode():
                session_id = value.decode("latin-1")
            elif name == RUN_ID_HEADER.encode():
                run_id = value.decode("latin-1")

        user_id = _verified_user_id(_bearer_token(raw_auth))
        # 五个值只在本次 HTTP 请求内生效。缺失的标识也要覆盖外层上下文。
        auth_token = request_authorization.set(raw_auth)
        user_token = request_user_id.set(user_id)
        session_token = request_session_id.set(session_id)
        verified_token = request_session_verified.set(None)
        run_token = request_run_id.set(run_id)
        try:
            if require_request_auth() and user_id is None:
                await _send_401(send)
                return
            # HTTP 模式下本地验签只回答「这张票是不是本系统签发」；账号是否还存在 /
            # 是否已停用必须再查一次库（fail-closed），否则已停用/已删账号的旧 token
            # 仍可经直连 ORM 的 workflow 工具读数据（R2-06）。
            if http_transport_enabled() and user_id is not None and not await _active_user_exists(user_id):
                await _send_401(send, message="未认证：账号不存在或已停用（请重新登录）")
                return

            await self._app(scope, receive, send)
        finally:
            request_run_id.reset(run_token)
            request_session_verified.reset(verified_token)
            request_session_id.reset(session_token)
            request_user_id.reset(user_token)
            request_authorization.reset(auth_token)


def _bearer_token(value: str) -> str:
    """从 ``Authorization`` 头里取出 Bearer 凭据原文；非 Bearer 形态时返回空串。"""
    text = value.strip()
    if not text.lower().startswith("bearer"):
        return ""
    return text[len("bearer") :].strip()


def _verified_user_id(token: str) -> int | None:
    """本地验签并取 ``user_id`` claim；凭据无效 / 过期 / 非 access token 返回 ``None``。

    只做纯 CPU 的验签（签名 + ``exp`` + token 类型），**不查库**：本函数只回答
    「这张票是不是本系统签发、过期没有」。「用户还在不在、是否已停用」由
    :class:`RequestAuthMiddleware` 在 HTTP 模式下调用 :func:`_active_user_exists`
    与工具层 :func:`load_active_user` 负责（R2-06）。
    """
    if not token:
        return None

    from ninja_jwt.exceptions import TokenError
    from ninja_jwt.tokens import AccessToken

    try:
        payload: Any = AccessToken(token)
    except (TokenError, ValueError, TypeError, KeyError):
        return None

    claimed = payload.get(USER_ID_CLAIM)
    return claimed if isinstance(claimed, int) else None


def load_active_user(user_id: int) -> Any | None:
    """按 id 取**已激活**用户；不存在 / 已停用时返回 None（调用方 fail-closed）。

    用 ``get_user_model()`` 而非 import ``Lawyer``（与 ``core.security.auth`` 同口径）。
    共享 MCP 的 Bearer 仅本地验签不查库；直连 ORM 的 workflow 工具必须经此统一加载，
    不能把「查不到/已停用」当成匿名跳过 ACL。
    """
    from django.contrib.auth import get_user_model

    user_model = get_user_model()
    try:
        user = user_model.objects.get(pk=user_id)
    except user_model.DoesNotExist:
        return None
    return user if getattr(user, "is_active", False) else None


async def _active_user_exists(user_id: int) -> bool:
    """HTTP 中间件用的异步活跃校验（查一次 DB；不存在/停用 → False）。"""
    from asgiref.sync import sync_to_async

    return await sync_to_async(load_active_user, thread_sensitive=True)(user_id) is not None


async def _send_401(send: Any, *, message: str | None = None) -> None:
    """返回 401（JSON-RPC 风格 body，兼容 MCP 客户端错误展示）。"""
    import json

    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "error": {
                "code": -32001,
                "message": message or "未认证：共享 MCP 要求每个请求携带 Authorization: Bearer <token>",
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
                (b"www-authenticate", b'Bearer realm="fachuan-mcp"'),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
