"""共享 MCP 侧的**协作式取消**：用户点「停止这个工具」时让工具自己退出。

## 能停在哪 / 停不了什么（必须原样写进 README 与前端文案，不许承诺更多）

- **能停在**：async 工具的 await 点（毫秒级）；所有 sync 工具的**两次上游
  请求之间**——唯一通用退出口是 ``client.get()`` / ``client.post()`` 入口的
  检查点（``should_abort()``），550 个 sync 工具都经过它。
- **停不了**：**单次**阻塞上游请求收不回（``legal_research`` /
  ``enterprise_data`` 单次 ``timeout=180``、``fetch_url`` 的 ``time.sleep``
  节流），最多等它自己超时返回。这不是实现取巧，是硬事实：MCP SDK 用
  ``anyio.to_thread.run_sync(abandon_on_cancel=False)`` 跑 sync 工具，线程
  停不下来。

取消**只影响那一次工具调用**，不影响本轮其它工具与正文：模型收到一条
``is_error=True`` 的结果「已按用户要求取消」，然后继续往下跑（不是整轮被杀）。

## 为什么不用 MCP 内建的 ``notifications/cancelled``

SDK 支持它（dispatcher 会 cancel 该请求的 anyio scope），但 pi **不发**这个
通知。所以走「Redis 旗标 + 协作式检查点」：agent 进程写旗标，MCP 进程的
``tool_cancel_gate`` 轮询它并置内存 token，工具在检查点读到 token 就抛
:class:`ToolCancelled`。

## 键与互操作

旗标键是**裸** Redis 键 ``fachuan:toolcancel:{session_id}``（TTL 300s，值
``{"tool_call_id","reason","ts"}`` 的 JSON）。写这一侧是 agent 进程
（``apps/agent/services/tool_cancel.py``，直接用原生 redis），所以这里**必须**
也用原生客户端：``django.core.cache`` 会把键再加工成
``{key}:{VERSION}:{KEY_PREFIX}``（``django.core.cache.backends.base.default_key_func``
实测：``fachuan:toolcancel:sess-1:1:lawfirm``），两边就对不上了。

## 为什么 ``should_abort()`` 里一行 IO 都不许有

它在每个上游请求前被调（550 个 sync 工具 × 每次重试），必须是一次
ContextVar 读：一旦它去碰 Redis/DB，就会在事件循环或工作线程里加一跳阻塞
IO——「取消能力」变成「每个工具都变慢」，而且 Redis 抖动会把所有工具拖死。
"""

from __future__ import annotations

import json
import logging
import time
from contextvars import ContextVar
from contextvars import Token as ContextToken
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from apps.core.infrastructure.cache import CACHE_ERRORS

logger = logging.getLogger(__name__)

#: 取消旗标键前缀（裸键，见模块 docstring「键与互操作」）。
CANCEL_KEY_PREFIX = "fachuan:toolcancel:"
#: 旗标存活时间：够覆盖「点停止」到「下一个检查点」的全部现实延迟，过期即自动失效。
CANCEL_TTL_SECONDS = 300


class ToolCancelled(ToolError):
    """检查点命中时抛它——工具调用提前结束，模型收到「已按用户要求取消」。

    继承 ``ToolError`` 是刻意的（契约原文只写了 ``Exception``）：SDK 对
    **非** ``ToolError`` 的异常一律包成 ``UnexpectedToolError("Error executing
    tool <name>")``（``mcp/server/mcpserver/tools/base.py`` 的 ``run``），
    原文一个字都不出网——那样模型只看得到「工具崩了」，看不到「是用户喊停的、
    别再原样重试」，与本模块承诺的语义相反。``FachuanApiError`` 出于同样理由
    也是 ``ToolError`` 子类。
    """


class CancelToken:
    """一次工具调用的取消旗标（**纯内存**）。

    为什么是可变对象而不是 ``ContextVar[bool]``：sync 工具跑在
    ``anyio.to_thread`` 的工作线程里，线程拿到的是 context 的**拷贝**
    （``identity.py`` 的 docstring 里那条「to_thread 会把 context 拷贝进工作
    线程」的同一机制）。``ContextVar.set()`` 改的是拷贝，父上下文看不到；
    而这里共享的是**对象本身**，任何拷贝里读到的都是同一个旗标。
    """

    __slots__ = ("_cancelled",)

    def __init__(self) -> None:
        self._cancelled = False

    def set(self) -> None:
        """置位（幂等）。"""
        self._cancelled = True

    def is_set(self) -> bool:
        return self._cancelled


#: 当前工具调用的取消旗标。无 context（命令行 / 测试直调工具 / 未经闸门）时
#: 是 ``None``——这正是 ``should_abort()`` 恒 ``False`` 的来源。
_current_cancel_token: ContextVar[CancelToken | None] = ContextVar("fachuan_tool_cancel_token", default=None)


def bind_token(token: CancelToken) -> ContextToken[CancelToken | None]:
    """把本次工具调用的旗标装进当前 context，返回复位句柄（``tool_cancel_gate`` 用）。"""
    return _current_cancel_token.set(token)


def unbind_token(handle: ContextToken[CancelToken | None]) -> None:
    """复位 ContextVar（``bind_token`` 的配对操作，必须放在 ``finally`` 里）。"""
    _current_cancel_token.reset(handle)


def should_abort() -> bool:
    """当前工具调用是否已被用户取消——**纯内存**，无 Redis / DB / 任何 IO。

    无 context 恒 ``False``：``python -c``、单测直调工具、未经闸门的调用路径
    都不能因为「没人装旗标」而炸。
    """
    token = _current_cancel_token.get()
    return token is not None and token.is_set()


def cancel_key(session_id: str) -> str:
    """会话的取消旗标键（裸键，与 agent 侧写入方共用一个字面量）。"""
    return f"{CANCEL_KEY_PREFIX}{session_id}"


def _redis_client() -> Any:
    """取**原生** Redis 客户端；未配 Redis（LocMem）或后端不可用时返回 ``None``。

    键必须与 agent 侧写的一致，所以绕过 Django cache 的键加工（见模块
    docstring）。取法沿用 ``apps/agent/services/event_bus._redis_client`` 的两种
    兼容形态（Django 5/6 的内建 ``RedisCache`` 与 ``django-redis`` 的
    ``get_client(write=True)``），区别只是不可用时返回 ``None`` 而不是抛错。
    """
    try:
        from django.conf import settings
        from django.core.cache import cache

        backend = str(((getattr(settings, "CACHES", None) or {}).get("default") or {}).get("BACKEND", ""))
        if "redis" not in backend.lower():
            return None
        inner = getattr(cache, "_cache", None)
        get_client = getattr(inner, "get_client", None)
        if callable(get_client):
            client = get_client(None, write=True)
            if client is not None and hasattr(client, "set"):
                return client
        legacy = getattr(cache, "client", None)
        if legacy is not None and hasattr(legacy, "get_client"):
            client = legacy.get_client(write=True)
            if client is not None and hasattr(client, "set"):
                return client
    except CACHE_ERRORS:
        logger.debug("取原生 Redis 客户端失败：取消旗标降级为不可用", exc_info=True)
    return None


def request_cancel(session_id: str, *, tool_call_id: str = "", reason: str = "") -> bool:
    """把「取消该会话在飞的那次工具调用」写进 Redis 旗标，返回是否**真的写了**。

    Redis 不可用 / 写失败一律返回 ``False`` 且不抛：取消是增值能力，不能因为
    它坏了就把「点停止」变成 500。调用方（agent 侧端点）按 ``False`` 回一句
    人话即可。
    """
    session = (session_id or "").strip()
    if not session:
        return False
    client = _redis_client()
    if client is None:
        logger.warning("取消请求未落地（无 Redis）：session=%s tool_call_id=%s", session, tool_call_id or "-")
        return False
    payload = json.dumps(
        {"tool_call_id": tool_call_id, "reason": reason, "ts": time.time()},
        ensure_ascii=False,
    )
    try:
        wrote = client.set(cancel_key(session), payload, ex=CANCEL_TTL_SECONDS)
    except CACHE_ERRORS:
        logger.warning("写取消旗标失败：session=%s", session, exc_info=True)
        return False
    return bool(wrote)


def pending_cancel(session_id: str) -> dict[str, Any] | None:
    """读该会话的取消旗标；无旗标 / Redis 不可用 / 内容坏掉一律 ``None``（不抛）。

    只给 gate 的 watcher 调（每 0.3s 一次，且在线程里跑），**不要**在工具热路径
    上调它——热路径只有 :func:`should_abort`。
    """
    session = (session_id or "").strip()
    if not session:
        return None
    client = _redis_client()
    if client is None:
        return None
    try:
        raw = client.get(cancel_key(session))
    except CACHE_ERRORS:
        logger.warning("读取消旗标失败：session=%s", session, exc_info=True)
        return None
    if raw is None:
        return None
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", "replace")
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        logger.warning("取消旗标内容不是合法 JSON：session=%s", session)
        return None
    if not isinstance(payload, dict):
        logger.warning("取消旗标内容不是 JSON 对象：session=%s type=%s", session, type(payload).__name__)
        return None
    return payload


def clear_cancel(session_id: str) -> None:
    """删掉该会话的取消旗标（watcher 消费后调；幂等，Redis 不可用也不抛）。

    必须在这里真的删掉：不删就靠 TTL 300s 兜底，而下一个工具调用会在 0.3s 内
    命中同一个旗标被误杀。
    """
    session = (session_id or "").strip()
    if not session:
        return
    client = _redis_client()
    if client is None:
        return
    try:
        client.delete(cancel_key(session))
    except CACHE_ERRORS:
        logger.warning("清取消旗标失败：session=%s", session, exc_info=True)
