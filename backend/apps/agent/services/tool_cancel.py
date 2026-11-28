"""单点取消：请 MCP 侧在下一次检查点停下**那一次**工具调用（编排层入口）。

## 语义（``acp3-contract.md`` §C11，四条 lane 共用的口径）

用户点某一行工具的「停止」= 请求取消该会话当前在飞的那次工具调用，**不影响本轮
其它工具与正文**：MCP 侧在下一个检查点抛 ``ToolCancelled``，模型收到一条
``is_error=True`` 的结果「已按用户要求取消」后继续跑，而不是整轮被杀。

**能停在哪**（不许承诺更多；唯一实现处在 ``mcp_server/cancellation.py``）：

- async 工具的 await 点：毫秒级；
- sync 工具的**两次上游请求之间**（``client.get/post`` 入口的检查点）；
- 单次阻塞的上游请求**收不回**，最多等它自己超时返回。

## 为什么直接写裸 Redis，不 import ``mcp_server``

``backend/mcp_server`` 是**另一个进程、另一套依赖树**（MCP Python SDK），编排层
import 它会把两边的依赖绑死、也拖慢启动。两边共有的事实只有一个 key 名和一段
JSON 形状（``fachuan:toolcancel:{session_id}``，``{"tool_call_id","reason","ts"}``，
TTL 300s）：A lane 在 ``mcp_server/cancellation.py::request_cancel`` 写，这里写，
注释互相点名。

## 为什么还要推一条 ``tool_cancelled`` 帧

ACP v2 的 ``tool/cancel`` 语义在我们总线上的落点就是这条控制帧：前端按
``tool_call_id`` 立刻把那一行结算成「已停止」，不必等真实结果（MCP 侧的同步工具
可能还在别处跑，结果迟早会到，也可能先到）。**不落库**：写一条假的 ``tool_result``
会污染审计与历史回放（见 ``sse_types.ToolCancelledEvent`` 的说明）。

## 「有没有在飞工具」只能近似

编排层没有在飞工具的台账（工具调用活在 MCP 进程里，没有任何回写），所以
:func:`_turn_in_flight` 用「这一轮还在不在跑」当代理，三个信号取并集。判错的方向
刻意选**保守**：判定「没在跑」就不写旗标——这条 key 有 5 分钟 TTL，给一个空闲会话
写进去等于给**下一次**工具调用埋雷（它会在第一个检查点被当成用户取消）。
"""

from __future__ import annotations

import json
import logging
import time
from typing import Any, TypedDict

from ..models import AgentSession
from .event_bus import get_bus
from .live_sessions import get_live_registry
from .running_registry import list_turns

logger = logging.getLogger(__name__)

#: 与 ``mcp_server/cancellation.py`` 共用的 key（前缀 + 会话 id）。
TOOL_CANCEL_KEY_PREFIX = "fachuan:toolcancel:"

#: 旗标存活时间（秒）。过期即「没人来消费，作废」：取消只对**正在发生**的调用有意义。
TOOL_CANCEL_TTL_S = 300

#: 给律师看的一句话（回执 ``reason`` 与总线帧共用，两处文案不许漂移）。
CANCEL_REQUESTED_MESSAGE = "已请求取消，工具会在下一个检查点停止"

#: 可重试的缓存异常（与 ``event_bus._CACHE_ERRORS`` 同口径：这里失败降级为 ok=False）。
_CACHE_ERRORS: tuple[type[BaseException], ...] = (OSError, ValueError, TypeError, RuntimeError)
try:  # pragma: no cover - redis 一定装了（RedisCache 依赖），这里只为类型收敛
    from redis.exceptions import RedisError as _RedisError

    _CACHE_ERRORS = (*_CACHE_ERRORS, _RedisError)
except ImportError:  # pragma: no cover
    pass


class CancelResult(TypedDict):
    """取消回执（``ToolCancelOut`` 的字段来源）。

    ``ok=False`` 时 ``reason`` 是给律师看的一句话（前端就地显示，不弹全局错误），
    且**什么都没写**。
    """

    ok: bool
    reason: str


def _cancel_client() -> Any:
    """原生 Redis 客户端（与 event_bus / running_registry 同源）。

    缓存后端不是 Redis（开发环境 LocMemCache）时返回 ``None``。刻意**延迟 import**：
    测试经 ``event_bus`` 模块属性打桩，模块级具名导入会让桩静默失效。
    """
    from .event_bus import raw_redis_client

    return raw_redis_client()


def _write_cancel_flag(session_id: str, tool_call_id: str) -> bool:
    """把取消请求写进 MCP 侧读的同一个 key；写成功返回 ``True``。

    Returns:
        ``True`` = 旗标已落地（MCP 侧的轮询在 0.3s 内会看见）；``False`` = 缓存不是
        Redis / 客户端不可用 / 写失败。**不抛**。
    """
    client = _cancel_client()
    if client is None:
        return False
    payload = json.dumps(
        {"tool_call_id": tool_call_id, "reason": CANCEL_REQUESTED_MESSAGE, "ts": time.time()},
        ensure_ascii=False,
    )
    try:
        client.set(f"{TOOL_CANCEL_KEY_PREFIX}{session_id}", payload, ex=TOOL_CANCEL_TTL_S)
    except _CACHE_ERRORS:
        # 用户侧看得到（ok=False + 人话），按根 CLAUDE.md 的「用户可见异常」口径取 warning
        logger.warning("写工具取消旗标失败 session=%s tool_call_id=%s", session_id, tool_call_id, exc_info=True)
        return False
    return True


async def _turn_in_flight(session_id: str) -> bool:
    """本会话此刻有没有一轮在跑（= 可能有工具在飞）。

    没有任何单一信号覆盖全部后端，所以三个来源取并集：

    - ``live_sessions``：pi / codex 在跑时会登记（opencode/cline/qoder/dsh 明确不登记）；
    - 总线订阅者：SSE 连接还挂着就说明这一轮没结束（任何后端都成立；跨 worker 的
      订阅靠 Redis 计数 ``EventBus.remote_subscriber_count``）；
    - ``running_registry``：断线续跑的轮次——那时 SSE 已断、订阅者为 0。
    """
    if await get_live_registry().is_live(session_id):
        return True
    bus = get_bus()
    if await bus.has_subscribers(session_id) or await bus.remote_subscriber_count(session_id):
        return True
    return bool(list_turns(session_id))


async def cancel_running_tool(session: AgentSession, tool_call_id: str, name: str = "") -> CancelResult:
    """请求取消本会话里 ``tool_call_id`` 这一次工具调用。

    Args:
        session: 工具所属会话（调用方已按归属校验过；别人的会话到不了这里）。
        tool_call_id: 前端那条工具行带来的 id——MCP 侧按它匹配当前在飞的那次调用，
            匹配不上就什么都不发生（本系统没有在飞工具台账，没法预先校验归属）。
        name: 工具名，只进回执帧（前端按 id 归行，``name`` 是给人看的）。

    Returns:
        ``{"ok": bool, "reason": str}``。三条失败路径都是「不抛、给一句话」：缺
        ``tool_call_id`` / 这一轮根本没在跑 / 旗标写不进去。
    """
    session_id = str(session.session_id)
    if not tool_call_id:
        return {"ok": False, "reason": "缺少 tool_call_id，无法定位要取消的那次工具调用"}
    if not await _turn_in_flight(session_id):
        return {"ok": False, "reason": "该会话当前没有正在运行的一轮，没有可取消的工具"}
    if not _write_cancel_flag(session_id, tool_call_id):
        return {"ok": False, "reason": "取消请求没能写入（缓存不可用），请稍后再试"}
    # 旗标已落地：再推一条控制帧让界面立刻结算那一行（不落库，见模块 docstring）。
    await get_bus().publish(
        session_id,
        {
            "type": "tool_cancelled",
            "tool_call_id": tool_call_id,
            "name": name,
            "reason": CANCEL_REQUESTED_MESSAGE,
        },
    )
    return {"ok": True, "reason": CANCEL_REQUESTED_MESSAGE}
