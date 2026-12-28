"""运行中会话注册表 —— 让「插话」能找到正在跑的那个 pi 进程。

## 为什么需要它

pi 每请求一个新进程，`PiRpcSession` 的生命周期就包在 `stream_chat` 的
`async with pool.acquire(...)` 里。用户想在 agent 写到一半时插一句
（steer / follow_up），HTTP 请求必须能拿到**同一个**进程句柄——否则
要么找不到（连接已断开），要么起个新进程说给空气听。

这里用一张 `session_id -> PiRpcSession` 的表把二者接上：

    stream_chat 进入 async with  → register(session_id, pi_session)
    POST /sessions/{id}/steer    → get(session_id) → pi_session.steer(...)
    stream_chat 退出             → unregister(session_id, pi_session)

## 为什么是进程内表而不是 Redis

`PiRpcSession` 持有真实子进程的 stdin/stdout 管道，**无法序列化跨进程传递**。
多 worker 部署下，插话请求必须落到「跑着这个会话的 worker」才能生效。
这一点与审批相反：审批走 Redis 是因为「用户 SSE 在 A、审批回调在 B」，
而 steer 天然要求同 worker。跨 worker 时如实返回「会话不在本实例运行」，
由前端提示重试，绝不假装成功。

## 同会话并发

同一会话同时只允许一个运行中的 pi 进程（第二条消息会让模型看到两份
互相冲突的上下文）。`register` 遇到已存在的会话时抛 `SessionBusyError`。
"""

from __future__ import annotations

import asyncio
import hmac
import logging
import os
from typing import Any

import httpx

from .control_token import CONTROL_TOKEN_HEADER, mint_control_assertion

logger = logging.getLogger(__name__)


class SessionBusyError(RuntimeError):
    """同一会话已有运行中的 pi 进程。"""


class LiveSessionRegistry:
    """进程内「运行中会话」表（session_id → PiRpcSession）。"""

    def __init__(self) -> None:
        self._sessions: dict[str, Any] = {}
        self._lock = asyncio.Lock()

    async def register(self, session_id: str, pi_session: Any) -> None:
        """登记一个正在运行的 pi 会话。

        Raises:
            SessionBusyError: 该会话已有运行中的进程。
        """
        async with self._lock:
            existing = self._sessions.get(session_id)
            if existing is not None and existing is not pi_session:
                raise SessionBusyError(f"会话 {session_id} 已有运行中的对话")
            self._sessions[session_id] = pi_session

    async def unregister(self, session_id: str, pi_session: Any) -> None:
        """注销；只在表里存的仍是同一个进程时才删（防止误删后来者）。"""
        async with self._lock:
            if self._sessions.get(session_id) is pi_session:
                self._sessions.pop(session_id, None)

    async def get(self, session_id: str) -> Any | None:
        """取运行中的 pi 会话；没有则 ``None``（由调用方转成可读错误）。"""
        async with self._lock:
            return self._sessions.get(session_id)

    async def is_live(self, session_id: str) -> bool:
        return await self.get(session_id) is not None

    async def clear(self) -> None:
        """清空（测试收尾 / 进程关闭时用）。"""
        async with self._lock:
            self._sessions.clear()


_registry = LiveSessionRegistry()


def get_live_registry() -> LiveSessionRegistry:
    """进程级单例。"""
    return _registry


# ── P2-3 跨 Worker Steer 路由 ──────────────────────────────────────────────

LIVE_ROUTE_PREFIX = "agent:live:route:"
LIVE_ROUTE_TTL = 120

#: 服务间共享密钥（与审批回调同一把）。worker 转发必须带上它，否则接收端
#: 无法区分「另一个 worker 代表用户转发」和「匿名请求」。
INTERNAL_TOKEN_ENV = "FACHUAN_INTERNAL_TOKEN"
INTERNAL_TOKEN_HEADER = "X-Internal-Token"
#: 内部转发携带的原用户 id：接收端仍按它做会话归属过滤，token 本身不越过
#: 行级授权（空串表示无主会话）。
INTERNAL_USER_HEADER = "X-Internal-User-Id"
#: 控制端点统一前缀（转发 URL 与 handler 路由共用一处拼写）。
AGENT_API_PREFIX = "/api/v1/agent"
#: 控制转发超时（秒）。abort 要等后端撤队列 / 发中断 RPC（codex 自身超时 15s），
#: 给它更长的预算，否则远端已经停了、发起方却先超时并回退成「没在跑」。
FORWARD_TIMEOUT_SECONDS = 5.0
ABORT_FORWARD_TIMEOUT_SECONDS = 20.0


def _header_value(request: Any, name: str) -> str:
    """读请求头（Django ``HttpHeaders`` 大小写不敏感；fake request 用 dict 亦可）。"""
    headers = getattr(request, "headers", None)
    if headers is None:
        return ""
    value = headers.get(name)
    return "" if value is None else str(value)


def internal_token_ok(request: Any) -> bool:
    """校验 ``X-Internal-Token`` 服务间鉴权（常数时间比对）。

    与审批回调的区别：审批端点 ``auth=None`` 且调用方没有用户会话，未配置
    token 时只能在 DEBUG 放行；控制端点另有 JWT/session 主通路，配置缺失时
    必须直接判否（fail-closed）——否则开发态任何人都能靠一个自造的头部冒充
    内部 worker。
    """
    expected = os.environ.get(INTERNAL_TOKEN_ENV, "").strip()
    if not expected:
        return False
    provided = _header_value(request, INTERNAL_TOKEN_HEADER)
    return bool(provided) and hmac.compare_digest(provided.encode(), expected.encode())


def _route_client() -> Any:
    """原生 Redis 客户端（与 event_bus 同源）。"""
    from .event_bus import raw_redis_client

    return raw_redis_client()


def register_live_route(session_id: str, worker_id: str) -> None:
    """P2-3：注册本 worker 正在运行某会话（Redis 路由表）。"""
    client = _route_client()
    if client:
        try:
            client.set(f"{LIVE_ROUTE_PREFIX}{session_id}", worker_id, ex=LIVE_ROUTE_TTL)
        except Exception:
            # 路由表写失败 → 该会话的 steer 请求可能落到别的 worker，
            # 用户侧看到「插话没生效」。按根 CLAUDE.md 标准属用户可见的无法解释
            # 结果，必须 ≥ warning（同 approval.py 的门禁口径）。
            logger.warning("注册会话路由失败 session_id=%s", session_id, exc_info=True)


def unregister_live_route(session_id: str) -> None:
    """P2-3：会话结束，移除路由。"""
    client = _route_client()
    if client:
        try:
            client.delete(f"{LIVE_ROUTE_PREFIX}{session_id}")
        except Exception:
            # 删失败会在 TTL 内留下陈旧路由，期间 steer 可能被投到已结束的会话；
            # 同属用户可见异常，按根 CLAUDE.md 标准取 warning。
            logger.warning("注销会话路由失败 session_id=%s", session_id, exc_info=True)


def get_live_worker(session_id: str) -> str | None:
    """P2-3：查会话在哪个 worker 上运行（None=本 worker 或无人运行）。"""
    client = _route_client()
    if not client:
        return None
    try:
        raw = client.get(f"{LIVE_ROUTE_PREFIX}{session_id}")
        return raw.decode() if isinstance(raw, bytes) else raw
    except Exception:
        return None


def _route_identity(route_value: str) -> str:
    """路由值里的进程唯一码（``host:port#token`` → ``token``；兼容旧的裸值）。"""
    return route_value.rsplit("#", 1)[-1] if "#" in route_value else route_value


def _worker_base_url(target: str) -> str:
    """把路由值还原成转发 URL 前缀（地址段必须自带端口）。"""
    address = target.split("#", 1)[0].strip()
    if not address:
        return ""
    if address.startswith(("http://", "https://")):
        return address.rstrip("/")
    return f"http://{address}"


def _is_self_worker(target: str) -> bool:
    """目标 worker 就是本进程时跳过自转发，避免多一次无意义的本地 HTTP 回环。

    比较的是路由值里的进程唯一码而不是整串：地址段可能因配置写法不同而不同，
    但同一进程的唯一码不变。
    """
    from .chat import env as chat_env

    return bool(target) and _route_identity(target) == _route_identity(chat_env._worker_id())


async def _forward_to_worker(
    session_id: str,
    action: str,
    target: str,
    *,
    user_id: int | None,
    payload: dict[str, Any] | None = None,
    method: str = "post",
    timeout: float = FORWARD_TIMEOUT_SECONDS,
) -> dict[str, Any] | None:
    """把控制动作经 HTTP 转发到目标 worker。

    成功（200）返回响应 JSON 供调用方装配回执；自转发、配置缺失、网络失败或
    非 200 返回 ``None``，由调用方回退本 worker 处理（会话不在本实例时最终
    会得到可读的 409，而不是假装成功）。内部通路必须同时带 token 与原用户 id，
    接收端据此做行级归属校验。
    """
    if _is_self_worker(target):
        return None
    base = _worker_base_url(target)
    if not base:
        logger.warning("worker 路由目标为空，跳过 %s 转发 session=%s", action, session_id)
        return None
    internal_token = os.environ.get(INTERNAL_TOKEN_ENV, "").strip()
    if not internal_token:
        # 没有共享密钥就无法向另一个进程证明这是 worker 转发；发出一个注定被拒的
        # 请求再回退只会多绕一圈，直接如实回退。
        logger.warning(
            "未配置 %s，无法把 %s 转发到 %s（session=%s），回退本 worker",
            INTERNAL_TOKEN_ENV,
            action,
            target,
            session_id,
        )
        return None
    headers = {
        INTERNAL_TOKEN_HEADER: internal_token,
        INTERNAL_USER_HEADER: "" if user_id is None else str(user_id),
        # A-13：除共享密钥外再附一枚绑定 (session_id, user_id, action) 的短期断言。
        # 只泄漏共享密钥（没有 DJANGO_SECRET_KEY）无法伪造；换会话/换用户/换动作全部被拒。
        CONTROL_TOKEN_HEADER: mint_control_assertion(session_id=session_id, user_id=user_id, action=action),
    }
    try:
        # trust_env=False：worker 间是内网直连，不能被开发机/容器的 HTTPS_PROXY
        # 拐去外网代理（代理返回 403/404 会让控制动作静默失败）。
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as http:
            resp = await http.request(
                method,
                f"{base}{AGENT_API_PREFIX}/sessions/{session_id}/{action}",
                json=payload,
                headers=headers,
            )
            if resp.status_code == 200:
                return dict(resp.json())
            logger.warning(
                "跨 worker %s 转发被拒（target=%s status=%s session=%s），回退本 worker",
                action,
                target,
                resp.status_code,
                session_id,
            )
    except httpx.HTTPError:
        logger.warning("跨 worker %s 转发失败（%s），回退本 worker", action, target, exc_info=True)
    return None


async def forward_steer_to_worker(
    session_id: str, message: str, target: str, *, user_id: int | None = None
) -> dict[str, Any] | None:
    """P2-3：会话在其他 worker 运行时，把 steer 经 HTTP 转发到该 worker。"""
    return await _forward_to_worker(session_id, "steer", target, user_id=user_id, payload={"message": message})


async def forward_follow_up_to_worker(
    session_id: str, message: str, target: str, *, user_id: int | None = None
) -> dict[str, Any] | None:
    """跨 worker 转发追问（``POST /sessions/{id}/follow-up``），语义与 ``forward_steer_to_worker`` 一致。"""
    return await _forward_to_worker(session_id, "follow-up", target, user_id=user_id, payload={"message": message})


async def forward_clear_queue_to_worker(
    session_id: str, target: str, *, user_id: int | None = None
) -> dict[str, Any] | None:
    """跨 worker 转发撤回队列（``DELETE /sessions/{id}/queue``），语义与 ``forward_steer_to_worker`` 一致。"""
    return await _forward_to_worker(session_id, "queue", target, user_id=user_id, method="delete")


async def forward_abort_to_worker(session_id: str, target: str, *, user_id: int | None = None) -> dict[str, Any] | None:
    """跨 worker 转发中止（``POST /sessions/{id}/abort``），语义与 ``forward_steer_to_worker`` 一致。"""
    return await _forward_to_worker(session_id, "abort", target, user_id=user_id, timeout=ABORT_FORWARD_TIMEOUT_SECONDS)
