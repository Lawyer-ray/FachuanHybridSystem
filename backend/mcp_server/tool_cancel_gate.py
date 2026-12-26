"""服务端取消闸门：把 agent 侧写的 Redis 旗标变成工具内的协作式检查点。

## 它做什么

``tools/call`` 期间按会话装一个内存 :class:`~mcp_server.cancellation.CancelToken`，
并起一个 anyio 后台任务每 :data:`POLL_INTERVAL_SECONDS` 秒读一次
``fachuan:toolcancel:{session}``：命中就 ``token.set()`` + ``clear_cancel()``。
工具在 ``client.get()`` / ``client.post()`` 入口调 ``should_abort()``（纯内存），
命中即抛 ``ToolCancelled``——模型收到一条 ``is_error=True`` 的「已按用户要求
取消」，本轮其它工具与正文不受影响。

能停在哪 / 停不了什么：见 ``mcp_server/cancellation.py`` 的模块 docstring
（唯一权威，README 与前端文案从那里同步）。

## 三条实现红线（都是「取消」这类增值能力的翻车点）

1. **watcher 绝不能让工具失败**：它和 ``call_next`` 在同一个 anyio task group 里，
   任何未捕获异常都会**取消整棵 scope**，也就是「取消功能坏了 = 所有工具随机
   崩」。所以 watcher 全身包一层 ``except Exception`` 只 warning（宽口径在这里是
   故意的：它接不住 ``Cancelled``，收尾取消照常生效；而放过任何一个 watcher
   自身 bug 的代价是「工具随机失效」，这个代价不对称）。
2. **Redis 读/删必须离开事件循环**：共享 MCP 是单进程单事件循环，一次阻塞
   Redis 调用就是 556 个工具一起卡住。用 ``anyio.to_thread.run_sync``；轮询侧
   ``abandon_on_cancel=True``（工具结束时不必等它回来），消费侧的删除不放弃
   （那条删除必须落地，否则旗标留到下个工具头上）。
3. **ContextVar 复位**：``bind_token`` / ``unbind_token`` 必须成对，否则同一个
   任务的后续请求会带着上一轮的旗标。

## 装配

``install_tool_cancel_gate`` 幂等地 append 到 ``server.middleware``（与
``tool_tier_gate`` / ``tool_approval_gate`` 同一套范式）。链是
**outermost-first**（``mcp/server/runner.py::_compose_server_middleware``），
所以**最后装 = 最内层**：轮询窗口正好是工具体本身，不含审批闸门的等待期。
"""

from __future__ import annotations

import logging
from typing import Any

import anyio
from mcp.server.context import CallNext, HandlerResult, ServerRequestContext

from mcp_server.cancellation import (
    CANCEL_KEY_PREFIX,
    CancelToken,
    bind_token,
    clear_cancel,
    pending_cancel,
    unbind_token,
)
from mcp_server.identity import verified_session_id

logger = logging.getLogger(__name__)

#: watcher 里可以安全吞掉的异常（**不含** ``asyncio.CancelledError``：它是 ``BaseException``，
#: 本来就不会被 ``Exception`` 接住；收尾时的取消必须照常生效）。
#:
#: 为什么不用裸 ``except Exception``：仓库有棘轮门禁（只许下调），而且「什么都吞」会把
#: 真编程错误埋进一条 warning 里。这里枚举的是 watcher 真会碰到的几类：Redis/网络
#: （``OSError``）、客户端状态（``RuntimeError``）、解析旗标（``ValueError``/``KeyError``/
#: ``TypeError``）。
_WATCH_ERRORS: tuple[type[BaseException], ...] = (OSError, RuntimeError, ValueError, KeyError, TypeError)
try:  # pragma: no cover - redis 一定装了，这里只为类型收敛
    from redis.exceptions import RedisError as _RedisError

    _WATCH_ERRORS = (*_WATCH_ERRORS, _RedisError)
except ImportError:  # pragma: no cover
    pass

#: 轮询间隔：0.3s（契约口径）。单次工具调用最多多一次 IPC，命中延迟 ≤0.3s +
#: 一次线程调度，相比「两次上游请求之间」的粒度完全够用。
POLL_INTERVAL_SECONDS = 0.3


async def _watch_cancel_flag(session_id: str, token: CancelToken) -> None:
    """轮询该会话的取消旗标，命中即置位 token、删旗标、退出。

    **除取消本身外永不向外抛**（红线 1）：它和工具调用同处一个 task group，
    漏出去的异常会连带取消工具。
    """
    try:
        while True:
            await anyio.sleep(POLL_INTERVAL_SECONDS)
            flag = await anyio.to_thread.run_sync(pending_cancel, session_id, abandon_on_cancel=True)
            if not flag:
                continue
            token.set()
            logger.info(
                "已按用户要求取消在飞工具：session=%s tool_call_id=%s reason=%s",
                session_id,
                flag.get("tool_call_id") or "-",
                flag.get("reason") or "-",
            )
            await anyio.to_thread.run_sync(clear_cancel, session_id)
            return
    except _WATCH_ERRORS:  # 红线 1：这些异常都只 warning（CancelledError 是 BaseException，不在此列）
        logger.warning("取消 watcher 异常，工具照常执行：session=%s", session_id, exc_info=True)


async def _call_with_cancel_watch(
    session_id: str,
    token: CancelToken,
    ctx: ServerRequestContext[Any, Any],
    call_next: CallNext,
) -> HandlerResult:
    """在 watcher 陪伴下执行 ``call_next``，返回/抛出与不带 watcher 时**完全一致**。

    为什么要「捕获 → 退出 task group → 外面原样重抛」：anyio 4.16 的
    ``TaskGroup.__aexit__`` 会把**任何**穿过它的异常重新包成
    ``BaseExceptionGroup``（已实测：工具抛 ``McpError``，过一层 task group 出来
    就是 ``ExceptionGroup``）。SDK 的 dispatcher 按异常类型决定回哪个 JSON-RPC
    错误，多包一层就把「未知工具」变成「服务器内部错误」——不取消时的行为必须
    逐字不变。外部取消（客户端断连）走同一条路，实测仍被外层 scope 正确接住。
    """
    error: BaseException | None = None
    result: HandlerResult = None
    async with anyio.create_task_group() as task_group:
        task_group.start_soon(_watch_cancel_flag, session_id, token)
        try:
            result = await call_next(ctx)
        except BaseException as exc:  # 原样重抛，见 docstring：这里只是绕开 anyio 的包裹
            error = exc
        finally:
            # 无论成功/失败/被取消都先停 watcher：工具已结束，旗标不该再被消费。
            task_group.cancel_scope.cancel()
    if error is not None:
        raise error
    return result


class ToolCancelGateMiddleware:
    """取消闸门（``(ctx, call_next) -> result``），只作用于 ``tools/call``。

    无会话（stdio / 无 ``X-Fachuan-Session``）时直接透传：没有会话就没有旗标
    键，也起不了 watcher，行为与改造前完全一致。
    """

    async def __call__(
        self,
        ctx: ServerRequestContext[Any, Any],
        call_next: CallNext,
    ) -> HandlerResult:
        if ctx.method != "tools/call":
            return await call_next(ctx)
        # 会话头未验签（C-07）：先校验它属于当前验签用户，否则误在他人会话的取消旗标上装 watcher；
        # 越权 / 无身份一律按无会话透传（fail-closed 不加机制）。
        session_id = await verified_session_id()
        if not session_id:
            return await call_next(ctx)
        token = CancelToken()
        handle = bind_token(token)
        try:
            return await _call_with_cancel_watch(session_id, token, ctx, call_next)
        finally:
            unbind_token(handle)


#: 进程级单例：幂等挂载的判据（与 ``tool_tier_gate`` / ``tool_approval_gate`` 同一套做法）。
_TOOL_CANCEL_GATE = ToolCancelGateMiddleware()


def install_tool_cancel_gate(server: Any) -> bool:
    """把取消闸门 append 到 ``server.middleware``（幂等）。

    返回 ``True`` 表示本次真的挂上了，``False`` 表示已经在链上。
    """
    chain = server.middleware
    if any(item is _TOOL_CANCEL_GATE for item in chain):
        return False
    chain.append(_TOOL_CANCEL_GATE)
    logger.info("工具取消闸门已挂载：轮询 %.1fs / 键 %s{session}", POLL_INTERVAL_SECONDS, CANCEL_KEY_PREFIX)
    return True
