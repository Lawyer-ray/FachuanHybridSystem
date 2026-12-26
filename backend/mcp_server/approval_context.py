"""当前 MCP 工具调用是否已经过人工批准（B-INJ-10 的「审批通过即视为确认」）。

## 为什么需要它

``remember`` / ``save_project_note`` / ``save_case_note`` / ``restore_memory`` 升为
HIGH 后，MCP 审批闸门会先弹卡、律师点同意才执行工具。工具执行时调 REST
（``POST /agent/memory`` 等），REST 需要区分：

- **经过人工审批的 agent 写入**：审批卡已把内容全文展示给律师、他点了同意 →
  写入可直接 ``active``（审批通过即视为确认）；
- **未经人工审批的 agent 写入**（闸门关闭 / dry 模式 / 未走审批的入口）→
  必须落 ``pending``，不进后续会话的 system prompt，等律师在记忆抽屉确认。

## 边界

本模块只依赖 stdlib（``ContextVar``）。ContextVar 在 ASGI 请求任务里设置，
``anyio.to_thread`` 把 context 拷贝进工具线程，所以工具里的 ``client._headers``
读得到；每次 ``tools/call`` 在闸门入口重置、出口恢复，不会漏到下一次调用。
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any

from apps.agent.backends.toolface import TOOL_APPROVAL_HEADER, TOOL_ORIGIN_HEADER

#: ``""`` = 当前没有批准上下文（默认）；``"1"`` = 已由人工审批放行。
_request_tool_approved: ContextVar[str] = ContextVar("fachuan_mcp_tool_approved", default="")
#: 当前是否处在一次 MCP ``tools/call`` 中（gate 入口置位，出口复位）。
_in_tool_call: ContextVar[bool] = ContextVar("fachuan_mcp_in_tool_call", default=False)


def mark_tool_approved() -> None:
    """标记当前工具调用已获人工批准（只由审批闸门在批准路径调用）。"""
    _request_tool_approved.set("1")


def clear_tool_approved() -> None:
    """清空当前请求的批准标记（闸门入口重置用，防同任务复用上下文泄漏）。"""
    _request_tool_approved.set("")


def current_tool_approved() -> bool:
    """当前工具调用是否已经过人工批准。"""
    return _request_tool_approved.get() == "1"


def enter_tool_call() -> Any:
    """标记进入一次 MCP ``tools/call``（返回 token，配 ``exit_tool_call`` 复位）。"""
    return _in_tool_call.set(True)


def exit_tool_call(token: Any) -> None:
    """复位 ``enter_tool_call`` 的上下文。"""
    _in_tool_call.reset(token)


def in_tool_call() -> bool:
    """当前是否处于 MCP ``tools/call`` 上下文（是 → client 附带来源头）。"""
    return bool(_in_tool_call.get())


__all__ = [
    "TOOL_APPROVAL_HEADER",
    "TOOL_ORIGIN_HEADER",
    "clear_tool_approved",
    "current_tool_approved",
    "enter_tool_call",
    "exit_tool_call",
    "in_tool_call",
    "mark_tool_approved",
]
