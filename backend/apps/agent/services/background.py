"""「这个会话还有东西在后台跑」——三类后台工作的只读汇总。

## 为什么需要它

``AgentRun`` 只记**已结束**的轮次，于是「主会话界面空闲，但后台还在动」这件事
在界面上完全不可见，律师只能靠反复刷新猜。三类后台工作各有各的载体：

| kind | 载体 | 什么时候出现 |
|:-|:-|:-|
| ``turn`` | Redis hash ``fachuan:running:turns``（``services/running_registry.py``）+ 本进程的 :data:`~.chat.detached._running` 快照 | 断线/按停止后这一轮转后台续跑 |
| ``subtask`` | ``AgentSubtask``（django-q 进程跑） | 主 agent 派出的只读调研子任务 |
| ``task`` | ``AgentSession.task_state``（django-q 进程跑） | 任务式（``origin=task``）会话本身在排队/运行 |

三者的生命周期、状态字段、甚至所在进程都不同（turn 跨 worker 落在 Redis，本进程
还另有一份快照），所以必须**在这里汇总**而不是让前端各猜一处。

``turn`` 为什么要两源取并集：进程内快照只有**跑着那一轮的 worker** 读得到，而轮询
``GET /sessions/{id}/background`` 的请求可能落到别的 worker（生产多 worker）；反过来
Redis 抖动时注册表静默为空。缺任何一边都会出现「界面说后台空着，实际模型还在花
token」——这正是本模块存在的理由。

## 边界

- **只读**：本模块不创建、不取消、不改任何后台工作的状态。查询失败就让调用方
  报错——静默返回空清单等于告诉律师「后台什么也没跑」，那比报错更难发现。
- **一次查询**：子任务一条 ``filter(...)[:N]``（``queued``/``running`` 并发上限
  是 3，历史堆积才需要切片兜底）；turn 与 task 走内存/已取到的会话对象，不再查库。
- **只看本会话**：``turn`` 按 ``session_id`` 过滤——同一进程里可能同时有三四个
  会话在续跑。
"""

from __future__ import annotations

from typing import Any

from asgiref.sync import sync_to_async
from django.utils import timezone

from ..models import AgentSession, AgentSubtask
from .chat.detached import running_turns
from .running_registry import list_turns, reap_stale

#: 子任务条目的 label 上限（``AgentSubtask.prompt`` 是 TextField，最长 4000 字）。
SUBTASK_LABEL_CHARS = 60

#: 单次汇总最多列几条在跑的子任务。并发上限是 3，这里只是给历史堆积兜底
#: （一个卡在 ``running`` 上的僵尸子任务不该让响应无界增长）。
SUBTASK_ITEM_CAP = 20

#: 「还在跑」的 ``AgentSession.task_state`` 取值（``queued`` 还没开跑但用户要等）。
_RUNNING_TASK_STATES = (AgentSession.TaskState.QUEUED, AgentSession.TaskState.RUNNING)


def _session_turns(session_id: str) -> list[dict[str, Any]]:
    """本会话正在跑的 detached 轮次：Redis 注册表 ∪ 本进程快照，按 ``run_id`` 去重。

    同一个 worker 两边都有时保留快照那一条：它是内存里的最新值（还多一个只有本
    进程能算的 ``answer_chars``），Redis 那份是为别的 worker 准备的。排序按
    ``started_at``（先开始的在前），与 ``running_turns()`` 的口径一致。
    """
    merged: dict[str, dict[str, Any]] = {}
    for turn in running_turns():
        if turn.get("session_id") != session_id:
            continue
        merged[str(turn.get("run_id") or "")] = turn
    for turn in list_turns(session_id):
        merged.setdefault(str(turn.get("run_id") or ""), turn)
    return sorted(merged.values(), key=lambda turn: str(turn.get("started_at") or ""))


def _turn_items(session_id: str) -> list[dict[str, Any]]:
    """本会话在跑的轮次（``kind="turn"``，跨 worker 取并集）。"""
    items: list[dict[str, Any]] = []
    for turn in _session_turns(session_id):
        agent = str(turn.get("agent") or "")
        items.append(
            {
                "kind": "turn",
                # run_id 本身已经带 session/kind/turn 三段，直接当对外 id
                "id": str(turn.get("run_id") or ""),
                "label": f"{agent} 第 {turn.get('turn')} 轮（断线续跑）".strip(),
                "status": "running",
                "agent": agent,
                "started_at": str(turn.get("started_at") or ""),
            }
        )
    return items


def _reap_and_turn_items(session_id: str) -> list[dict[str, Any]]:
    """同步 Redis I/O（僵尸清理 + 注册表读）——调用方必须经 ``sync_to_async`` 包一层。

    ``collect_background`` 是 async 端点，直接在事件循环线程调 ``reap_stale`` /
    ``list_turns`` 的 Redis 同步 I/O，Redis 卡顿时会连所有 live SSE 对话一起停。
    """
    # 顺手清掉「进程被 kill、收尾没跑」留下的僵尸轮次：只有这里读那张表，
    # 清理也就放在这里（正常收尾由 detached 自己注销，见 running_registry）。
    reap_stale(timezone.now())
    return _turn_items(session_id)


async def _subtask_items(session: AgentSession) -> list[dict[str, Any]]:
    """本会话在跑的子任务（``kind="subtask"``，一条查询）。"""
    rows = AgentSubtask.objects.filter(
        parent_session_id=session.pk,
        status__in=(AgentSubtask.Status.QUEUED, AgentSubtask.Status.RUNNING),
    ).order_by("-created_at")[:SUBTASK_ITEM_CAP]
    return [
        {
            "kind": "subtask",
            "id": str(subtask.subtask_id),
            # 子任务的 prompt 是主 agent 写的任务说明，前 60 字足以认出「在查什么」
            "label": subtask.prompt[:SUBTASK_LABEL_CHARS],
            "status": subtask.status,
            # 子任务的「后端」是子会话自己选的，不在本会话对象上；不编造
            "agent": "",
            "started_at": subtask.created_at.isoformat(),
        }
        async for subtask in rows
    ]


def _task_items(session: AgentSession) -> list[dict[str, Any]]:
    """本会话自己作为任务式运行时的进度（``kind="task"``）。"""
    if session.task_state not in _RUNNING_TASK_STATES:
        return []
    return [
        {
            "kind": "task",
            "id": session.task_id,
            "label": session.title or "后台任务",
            "status": session.task_state,
            "agent": session.agent_kind,
            # 任务式会话的 ``created_at`` 就是入队时刻（``POST /agent/tasks`` 先建会话）
            "started_at": session.created_at.isoformat(),
        }
    ]


async def collect_background(session: AgentSession) -> dict[str, Any]:
    """汇总本会话仍在后台跑的三类工作，返回 ``BackgroundOut`` 的字段。

    Returns:
        ``{"session_id": str, "items": [BackgroundItemOut dict...], "running": int}``。
        ``running`` 就是 ``len(items)``（前端徽标上的 N）——两处口径必须一致，
        否则会出现「徽标说 2、展开只有 1 条」。
    """
    session_id = str(session.session_id)
    items = await sync_to_async(_reap_and_turn_items, thread_sensitive=True)(session_id)
    items.extend(await _subtask_items(session))
    items.extend(_task_items(session))
    return {"session_id": session_id, "items": items, "running": len(items)}
