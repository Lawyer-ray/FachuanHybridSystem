"""子 agent 后台执行器（django-q worker 内运行）。

## 为什么单独一个模块

`task_runner.run_agent_task` 是「任务式后台入口」的实现，服务的是律师主动
挂后台的长任务；本模块服务的是**主 agent 派出的只读调研子任务**。两者共享
`stream_chat` 这条唯一执行路径（审批、成本、落库都不能重写一遍），但入口、
工具面、失败处置完全不同：

| | task_runner | subtask_runner |
|:-|:-|:-|
| 谁发起 | 律师 | 主 agent |
| 工具面 | 全量业务工具 | **只读白名单** |
| 会话可见性 | 出现在会话列表 | 隐藏（origin=subtask） |
| 失败处置 | 写通知消息给律师 | 回传给主 agent，由它决定怎么说 |

## 为什么不在这里做「多子任务并发」

django-q 的并发由 worker 数量决定，这里再开线程只会把共享 MCP 打爆
（背后是真实数据库）。**并发闸在主会话那侧**（`subtask.dispatch` 的
`MAX_CONCURRENT_SUBTASKS`），本模块只负责「跑好这一个」。
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any, NamedTuple

from django.utils import timezone

from ..models import AgentSession, AgentSubtask
from . import subtask as subtask_service
from .event_bus import EventBus, get_bus

logger = logging.getLogger(__name__)

#: 子任务单轮超时（秒）。比任务式短：子任务是「查一下」，不是「梳理全部材料」。
SUBTASK_RUN_TIMEOUT = 300.0

#: 可以转发回父会话的帧类型：只放**纯展示**事件。
#:
#: 子 agent 的帧要流回父会话，律师才看得见「它在查什么」；但父会话那一轮有自己
#: 的状态机，转发错一类帧会把它搞坏：
#:
#: - ``done``：前端收到就把父轮收尾（子任务结束时父轮还在等结论）；
#: - ``approval_request`` / ``question_request``：子会话的等待者不在这条通道上，
#:   律师在父页面上点下去也没人收——那是一张点不动的孤儿卡；
#: - ``meta`` / ``error`` / ``compaction`` / ``usage`` / ``ui_action`` /
#:   ``ui_snapshot_request``：父轮已经发过自己的，重复会把栏、水位、错误或前端
#:   动作指令覆盖成子会话的。
_FORWARDED_EVENT_TYPES = frozenset({"delta", "thinking", "tool_call", "tool_result", "citations"})

#: ``activity.status`` 的降级取值（与 ``chat.multi.ACTIVITY_DEGRADED`` 同值）。
#:
#: 不 import 那个名字：``chat`` 包在 import 期会拉起整条编排链，而本模块在
#: django-q worker 里被单独加载。
_ACTIVITY_DEGRADED = "degraded"


def run_subtask(subtask_id: str) -> dict[str, Any]:
    """后台跑一个子任务（django-q worker 内调用的**同步**函数）。

    所有异常必须在这里收口——否则子任务状态会永远卡在 running，
    主 agent 那边会一直等到超时。
    """
    try:
        record = (
            AgentSubtask.objects.select_related("child_session", "parent_session")
            .filter(subtask_id=uuid.UUID(subtask_id))
            .first()
        )
    except (ValueError, AttributeError):
        logger.warning("子任务 id 非法: %s", subtask_id)
        return {"subtask_id": subtask_id, "state": "failed", "error": "id 非法"}

    if record is None:
        logger.warning("子任务不存在: %s", subtask_id)
        return {"subtask_id": subtask_id, "state": "failed", "error": "子任务不存在"}
    if record.status not in (AgentSubtask.Status.QUEUED, AgentSubtask.Status.RUNNING):
        # 已被取消/超时：不要覆盖已有结论
        logger.info("子任务状态为 %s，跳过执行: %s", record.status, subtask_id)
        return {"subtask_id": subtask_id, "state": record.status}

    child = record.child_session
    if child is None:
        _finish(record, AgentSubtask.Status.FAILED, error="子会话已被删除")
        return {"subtask_id": subtask_id, "state": "failed", "error": "子会话已被删除"}

    # 条件迁移：检查与更新之间若已被取消/超时（终态），不能再覆盖回 RUNNING。
    running_statuses = (AgentSubtask.Status.QUEUED, AgentSubtask.Status.RUNNING)
    claimed = AgentSubtask.objects.filter(pk=record.pk, status__in=running_statuses).update(
        status=AgentSubtask.Status.RUNNING
    )
    if not claimed:
        current = AgentSubtask.objects.filter(pk=record.pk).values_list("status", flat=True).first()
        logger.info("子任务状态已变更（%s），跳过执行: %s", current, subtask_id)
        return {"subtask_id": subtask_id, "state": current or AgentSubtask.Status.FAILED}
    started = time.monotonic()

    try:
        chars = _drain(child, record)
    except Exception as exc:
        logger.exception("子任务执行失败: %s", subtask_id)
        _finish(
            record,
            AgentSubtask.Status.FAILED,
            error=_humanize(exc),
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        return {"subtask_id": subtask_id, "state": "failed", "error": _humanize(exc)}

    text, tokens = subtask_service.extract_final_answer(child)
    duration_ms = int((time.monotonic() - started) * 1000)
    if not text.strip():
        _finish(
            record,
            AgentSubtask.Status.FAILED,
            error="子 agent 没有产出任何答复（可能工具面过窄或模型未响应）",
            tokens=tokens,
            duration_ms=duration_ms,
        )
        return {"subtask_id": subtask_id, "state": "failed", "error": "无答复"}

    _finish(
        record,
        AgentSubtask.Status.SUCCEEDED,
        result=text.strip()[:20000],
        tokens=tokens,
        duration_ms=duration_ms,
    )
    logger.info("子任务完成: %s (%d 字, %d tokens, %dms)", subtask_id, len(text), tokens, duration_ms)
    return {"subtask_id": subtask_id, "state": "succeeded", "chars": chars}


def _drain(child: AgentSession, record: AgentSubtask) -> int:
    """跑一轮 ``stream_chat`` 并抽干事件流（子会话没有前端消费）。

    为什么仍然要抽干：`tool_result` 落库、`usage` 累加、`AgentRun` 记录
    都在那条事件路径上——跳过就等于子任务不产生审计与成本记录。

    抽干的同时把**可展示**的帧转发到父会话总线（见 :func:`_forward_frame`）：
    子会话自己的 SSE 通道没人看，不转发的话律师只能等一条最终结论，看不到
    子 agent 在查什么、工具报了什么错。

    工具面在这里收窄为只读白名单（`readonly_tool_selection`）。这是**结构性**
    安全：子 agent 的进程里压根没有写工具可调，中途抓到的提示注入没有
    可作用的对象。
    """
    from .chat.persist import run_background_db
    from .chat_service import stream_chat

    selection = subtask_service.readonly_tool_selection()
    envelope = _forward_envelope(record)

    async def _run() -> int:
        count = 0
        bus = get_bus()
        forward = await _should_forward(bus, envelope, record.subtask_id)
        async for event in stream_chat(
            session=child,
            user_message=record.prompt,
            user_id=record.user_id,
            tool_selection=selection,
        ):
            count += 1
            if forward and _is_forwardable(event):
                await _forward_frame(bus, envelope, event)
        return count

    return asyncio.run(run_background_db(_run))


def _is_forwardable(event: dict[str, Any]) -> bool:
    """这一帧能不能进父会话（白名单见 :data:`_FORWARDED_EVENT_TYPES`）。

    ``activity`` 单独判：它是唯一既在「状态播报」又有编排含义的类型——
    ``status="degraded"`` 说的是「本轮少跑了几栏」，转发到父会话会被读成
    父轮降级，那是错的结论。
    """
    kind = event.get("type")
    if kind == "activity":
        return event.get("status") != _ACTIVITY_DEGRADED
    return kind in _FORWARDED_EVENT_TYPES


class _ForwardEnvelope(NamedTuple):
    """转发一帧要用的三个取值（在同步上下文里一次取齐，见 ``_forward_envelope``）。"""

    parent_session_id: str
    parent_run_id: str
    child_agent_kind: str


def _forward_envelope(record: AgentSubtask) -> _ForwardEnvelope:
    """取齐转发信封（**必须在事件循环外调**）。

    ``record.parent_session`` / ``child_session`` 是 FK 属性：在事件循环里读一个
    没预取的对象会退化成「异步上下文里的同步 ORM」而抛错。预取与否不该是调用
    方的隐性契约，所以在这里一次性取好。
    """
    parent = record.parent_session
    child = record.child_session
    return _ForwardEnvelope(
        parent_session_id=str(parent.session_id) if parent is not None else "",
        parent_run_id=record.parent_run_id,
        child_agent_kind=(getattr(child, "agent_kind", "") or "pi") if child is not None else "",
    )


async def _should_forward(bus: EventBus, envelope: _ForwardEnvelope, subtask_id: uuid.UUID) -> bool:
    """子帧该不该进父会话（不转发 = 降级为只看结论，行为与引入前一致）。

    两道闸都不能省：

    - ``parent_run_id`` 为空（旧数据 / 手工 stdio）：前端没有分栏依据，转发只会
      把子帧混进主栏，比不转发更糟；
    - 父会话没有订阅者（律师没开页面 / 任务式后台）：发了没人看，还会在 Redis
      Stream 里白存一份。
    """
    if not envelope.parent_run_id:
        logger.debug("子任务无父运行标识，不转发子帧: %s", subtask_id)
        return False
    if not envelope.parent_session_id:
        logger.debug("子任务找不到父会话，不转发子帧: %s", subtask_id)
        return False
    if await _has_listeners(bus, envelope.parent_session_id):
        return True
    logger.debug("父会话无订阅者，不转发子帧: subtask=%s parent=%s", subtask_id, envelope.parent_session_id)
    return False


async def _has_listeners(bus: EventBus, session_id: str) -> bool:
    """父会话是否有 SSE 订阅者（本进程 + 其他 worker）。

    多 worker 下子任务与父会话的 SSE 常常不在同一个进程：只查本地队列会永远
    为假，这条转发链路就只在单 worker 下工作。``getattr`` 兜底是给假总线用的
    （真总线一定有 ``remote_subscriber_count``）。
    """
    if await bus.has_subscribers(session_id):
        return True
    counter = getattr(bus, "remote_subscriber_count", None)
    if counter is None:
        return False
    return bool(await counter(session_id) or 0)


async def _forward_frame(bus: EventBus, envelope: _ForwardEnvelope, event: dict[str, Any]) -> None:
    """把子会话的一帧盖章后投进父会话总线。

    - ``session_id`` **保持子会话不动**（前端拿它回溯子会话）；
    - ``parent_run_id`` 是新增的唯一归属键，前端按 ``agent + parent_run_id``
      分栏；
    - ``agent`` **不覆盖**：子后端在中间事件上已写好自己的 kind，改写会让「子
      agent 用的是哪个后端」失真；只有缺这个键的帧（总线推到子会话的审批/提问
      等）用子会话的后端补上——``_RunScoped`` 契约要求每帧都有 ``agent``。
    """
    frame = dict(event)
    frame["parent_run_id"] = envelope.parent_run_id
    if not frame.get("agent"):
        frame["agent"] = envelope.child_agent_kind
    await bus.publish(envelope.parent_session_id, frame)


def _finish(
    record: AgentSubtask,
    status: str,
    *,
    result: str = "",
    error: str = "",
    tokens: int = 0,
    duration_ms: int = 0,
) -> None:
    """收尾落库（幂等：已被取消/超时的不覆盖）。"""
    AgentSubtask.objects.filter(
        pk=record.pk,
        status__in=(AgentSubtask.Status.QUEUED, AgentSubtask.Status.RUNNING),
    ).update(
        status=status,
        result=result,
        error=error,
        tokens=tokens,
        duration_ms=duration_ms,
        finished_at=timezone.now(),
    )


def _humanize(exc: BaseException) -> str:
    """把异常翻成人话（不含堆栈）：子任务的错误会进主 agent 上下文。"""
    name = type(exc).__name__
    if "QueueTimeout" in name or "queue_timeout" in str(exc).lower():
        return "系统繁忙（agent 进程池排队超时），请稍后重试"
    if "PiNotAvailable" in name:
        return "AI 运行时不可用"
    if "PiError" in name:
        return f"AI 运行时出错：{exc}"
    text = str(exc).strip()
    if text and len(text) <= 200:
        return text
    return f"{name}（子任务执行失败）"
