"""任务式（后台）入口 —— 挂上去跑，回来收结果。

## 为什么需要它

对话式入口要求「用户开着页面盯着」：SSE 连着、审批能弹窗、随时可插话。
但律师的真实场景常常是「这个案子帮我把材料梳理一遍」——这种活要跑几分钟，
人不可能一直盯着。没有后台入口，用户只能等，或者干脆不用。

## 与对话式入口的差别

| | 对话式 | **任务式** |
|:-|:-|:-|
| 触发 | POST 消息，SSE 占着连接 | 提交后立即返回，后台跑 |
| 用户在线 | 必须（审批弹窗、插话） | 不必 |
| 高危工具 | 弹窗审批 | 无人可问 → 挂起等离线审批（见 approval.py） |
| 结果 | 边流边看 | 跑完落库 + 通知 |

## 为什么复用 stream_chat

后台跑和前台跑是**同一套编排**：同样的历史、审批、上下文、成本记录。单独写
一条路径等于把审批漏判、把 AgentRun 漏记这些坑再踩一遍。这里只做三件事：
把事件流抽干（后台没有前端消费）、更新任务状态、完成后通知。

## 为什么用 django-q

项目已有 django-q 集群在跑（`apps/core/tasking`）。不引入新依赖，也天然获得
任务 id、失败重试与运维可见性（管理端能查到这个任务）。
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

from django.db import DatabaseError
from django.utils import timezone

from apps.core.infrastructure.cache import CACHE_ERRORS

from ..models import AgentMessage, AgentSession

logger = logging.getLogger(__name__)

#: 任务式单轮超时（秒）。后台任务要长一些：法律材料梳理常见 10 分钟以上。
TASK_TIMEOUT = 1800.0

#: 任务入队（django-q 派发）可预期的失败族：ORM broker 的数据库错误 + Redis broker 的
#: RedisError / 网络错误等（CACHE_ERRORS 覆盖该失败族，同 pdf_splitting 导出派发口径）。
_SUBMIT_ERRORS: tuple[type[BaseException], ...] = (DatabaseError, *CACHE_ERRORS)


def enqueue_task(*, session: AgentSession, user_message: str, user_id: int | None) -> str:
    """把一次 agent 运行丢到后台，返回 django-q 的 task id。

    调用方（API）只负责建会话 + 调这里，立即返回；前端通过会话的
    ``task_state`` / ``task_id`` 轮询进度，或用 ``/approvals/pending`` 处理
    离线审批。

    Args:
        session: 已创建的 ``origin=task`` 会话。
        user_message: 用户需求。
        user_id: 发起人（决定工具以谁的身份执行）。

    Returns:
        django-q task id（用于查询 / 取消）。

    Note:
        内部是同步 ORM + django-q 入队。**异步调用方**（Ninja 端点）必须用
        ``submit_task_async`` 包一层，否则抛 ``SynchronousOnlyOperation``。
    """
    # 走统一入口：业务层不得直接依赖 django-q（未来换 Celery 只改 core.tasking）
    from django.conf import settings

    from apps.core.tasking import submit_task

    session_id = str(session.session_id)
    AgentSession.objects.filter(pk=session.pk).update(task_state=AgentSession.TaskState.QUEUED)

    # django-q 的队列锁在 Q_CLUSTER['retry'] 后过期，任务 timeout 必须严格小于它，
    # 否则运行超过 retry 的任务会被另一个 worker 重投，同一轮对话并发执行两遍。
    retry = int((getattr(settings, "Q_CLUSTER", {}) or {}).get("retry", 1200) or 1200)
    timeout = max(1, min(int(TASK_TIMEOUT), retry - 1))
    try:
        task_id = submit_task(
            "apps.agent.services.task_runner.run_agent_task",
            session_id,
            user_message,
            user_id,
            task_name=f"agent-task:{session_id}",
            timeout=timeout,
        )
    except _SUBMIT_ERRORS:
        # 入队失败不能让会话永久停在 QUEUED 且 task_id 为空（取消端点也会因此 400）。
        AgentSession.objects.filter(pk=session.pk).update(
            task_state=AgentSession.TaskState.FAILED,
            task_finished_at=timezone.now(),
            task_error="任务入队失败，请稍后重试",
        )
        raise
    AgentSession.objects.filter(pk=session.pk).update(task_id=str(task_id))
    logger.info("agent 任务已入队 session=%s task=%s", session_id, task_id)
    return str(task_id)


def run_agent_task(session_id: str, user_message: str, user_id: int | None) -> dict[str, Any]:
    """后台执行一轮 agent（django-q worker 内调用，**同步**函数）。

    内部跑 ``stream_chat`` 并抽干事件流——后台没有前端消费，但事件仍然要过一遍：
    ``tool_result`` 的落库、``usage`` 的累加、``AgentRun`` 的记录都在那条路径上。

    Returns:
        ``{"session_id", "state", "error", "chars"}``，便于在管理端看结果。
    """
    session = AgentSession.objects.filter(session_id=session_id).first()
    if session is None:
        logger.warning("agent 任务找不到会话 session=%s", session_id)
        return {"session_id": session_id, "state": "failed", "error": "会话不存在"}

    AgentSession.objects.filter(pk=session.pk).update(task_state=AgentSession.TaskState.RUNNING)

    from apps.core.tasking.exceptions import TaskTimeoutError

    chars = 0
    error = ""
    try:
        chars = _drain_stream(session, user_message, user_id)
    # 后台任务必须收口所有异常，否则任务状态会永远卡在 running。
    # TaskTimeoutError（django-q SIGALRM 超时）继承 SystemExit（BaseException），不在 Exception 内。
    except (Exception, TaskTimeoutError) as exc:
        error = _humanize(exc)
        logger.exception("agent 任务执行失败 session=%s", session_id)

    state = AgentSession.TaskState.FAILED if error else AgentSession.TaskState.SUCCEEDED
    AgentSession.objects.filter(pk=session.pk).update(
        task_state=state,
        task_finished_at=timezone.now(),
        task_error=error[:255],
    )
    _notify_completion(session=session, state=state, error=error, chars=chars)
    return {"session_id": session_id, "state": state, "error": error, "chars": chars}


def _drain_stream(session: AgentSession, user_message: str, user_id: int | None) -> int:
    """在同步上下文里跑完 ``stream_chat``，返回产出的正文字符数。

    用 ``asyncio.run``：django-q worker 是同步的，而 stream_chat 是异步生成器。
    这与项目里其他后台任务（gsxt 登录、报表生成）的做法一致。
    """
    from .chat.persist import run_background_db
    from .chat_service import close_pool, stream_chat

    async def _run() -> int:
        chars = 0
        try:
            async for event in stream_chat(
                session=session, user_message=user_message, user_id=user_id, background=True
            ):
                if event.get("type") == "error":
                    raise RuntimeError("后台执行失败，请查看会话记录")
                if event.get("type") == "delta":
                    chars += len(str(event.get("content") or ""))
        finally:
            # 后台任务跑完就释放进程池：worker 进程可能长期存活，
            # 不关会把 pi 子进程留到进程退出。
            await close_pool()
        return chars

    return asyncio.run(run_background_db(_run))


def _humanize(exc: BaseException) -> str:
    """把异常翻成用户能看懂的一句话（不泄露堆栈 / 内部路径）。"""
    from apps.core.tasking.exceptions import TaskTimeoutError

    from ..pi.pool import PoolQueueTimeoutError
    from ..pi.rpc_client import PiError, PiNotAvailableError

    if isinstance(exc, TaskTimeoutError):
        return "任务执行超时，请缩短需求或稍后重试"
    if isinstance(exc, PiNotAvailableError):
        return "AI 运行时不可用，请联系管理员"
    if isinstance(exc, PoolQueueTimeoutError):
        return "当前使用人数较多，请稍后重试"
    if isinstance(exc, PiError):
        return "AI 运行失败，请稍后重试"
    return "任务执行失败，请稍后重试"


def _notify_completion(*, session: AgentSession, state: str, error: str, chars: int) -> None:
    """给发起人投递「跑完了」的通知。

    为什么必须通知：任务式入口的全部价值就是「人不在也能跑」。跑完不告诉用户，
    等于他得自己回来一个个点开看，还不如盯着。

    投递方式：写一条 ``AgentMessage``（system 提示语），让会话列表与回放里
    直接看得到结果状态——不引入新的通知表，也不依赖用户开着页面。
    失败只记日志：通知发不出去不能让已经成功的任务变成失败。
    """
    try:
        title = session.title or "后台任务"
        if state == AgentSession.TaskState.SUCCEEDED:
            text = f"【后台任务完成】{title}\n已生成回答（{chars} 字），可直接查看。"
        else:
            text = f"【后台任务失败】{title}\n原因：{error or '未知错误'}"
        AgentMessage.objects.create(
            session=session,
            role=AgentMessage.Role.ASSISTANT,
            content=text,
            metadata={"kind": "task_notification", "state": state},
        )
        AgentSession.objects.filter(pk=session.pk).update(notified=True)
    except Exception:
        logger.warning("任务完成通知写入失败 session=%s", session.session_id, exc_info=True)


def cancel_agent_task(session: AgentSession) -> dict[str, Any]:
    """取消后台任务（P1-4）：排队中→移出队列并置 cancelled。

    - 排队中（还没被 worker 领走）：OrmQ 删除即取消，立刻置 cancelled；
    - 运行中：**诚实拒绝**——pi 子进程跑在 worker 里，没有跨进程 abort
      通道（差距报告 P2-4 的领域），硬拆只会留僵尸；任务会跑到自然结束，
      用户可对结果置之不理；
    - 已结束：由调用方在 API 层先行拦截。
    """
    from apps.core.tasking.submission import TaskSubmissionService

    result = TaskSubmissionService().cancel(session.task_id)
    # S20-01 同口径：只认 `dequeued`（= 确认出队成功或已结束）。OrmQ 按集群名 key 删永远查不到
    # 该 task_id，Task 行又要等任务结束才建（running 恒 False）——按旧字段判定会把仍在排队/
    # 运行的任务报成「已结束」，取消静默失效。
    if result.get("dequeued"):
        AgentSession.objects.filter(pk=session.pk).update(
            task_state=AgentSession.TaskState.CANCELLED,
            task_finished_at=timezone.now(),
        )
        logger.info("agent 任务已取消（出队）session=%s task=%s", session.pk, session.task_id)
        return {"success": True, "task_state": "cancelled", "message": "已取消排队中的任务"}
    if result.get("running") or session.task_state == AgentSession.TaskState.RUNNING:
        return {
            "success": False,
            "task_state": "running",
            "message": "任务正在运行，暂不支持中途终止；它会跑到自然结束",
        }
    return {
        "success": False,
        "task_state": session.task_state,
        "message": "任务仍在队列中，当前队列不支持可靠出队（可能稍后照常执行）；可再试一次",
    }


async def submit_task_async(*, session: AgentSession, user_message: str, user_id: int | None) -> str:
    """``enqueue_task`` 的异步包装（Ninja 异步端点用）。

    入队要读会话、更新状态、写 django-q 队列——都是同步 IO，必须放线程里跑。
    """
    from asgiref.sync import sync_to_async

    return await sync_to_async(enqueue_task, thread_sensitive=True)(
        session=session,
        user_message=user_message,
        user_id=user_id,
    )


#: 定时任务：每周一早 8 点自动生成本周到期事项摘要写入会话（P2-6）
_SCHEDULE_NAME = "agent-weekly-deadlines"


def register_weekly_schedule() -> None:
    """注册/刷新定时任务（P2-6：agent 主动汇报，不只是被动响应）。

    必须在 Django AppConfig.ready() 或管理命令里调用（参照
    message_hub/tasks.py 的 _register_schedule 模式），否则是死代码。
    周期注册走 core.tasking 封装（django_q 直连业务层是被结构测试禁止的）。
    """
    # 下一个周一早 8 点（本地时区）：django-q WEEKLY 按 next_run 的星期对齐滚动
    from datetime import datetime, time

    from apps.core.tasking import ScheduleQueryService

    now = timezone.now()
    days_ahead = (7 - now.weekday()) % 7 or 7
    next_run = datetime.combine(now.date() + timedelta(days=days_ahead), time(8, 0), tzinfo=now.tzinfo)
    ScheduleQueryService().upsert_weekly_schedule(
        func="apps.agent.services.task_runner.run_scheduled_digest",
        name=_SCHEDULE_NAME,
        next_run=next_run,
    )


def run_scheduled_digest() -> dict[str, int]:
    """定时摘要入口（django-q worker 内调用）：为有到期事项的律师生成摘要。

    每位有活跃案件的律师得到一条 origin=task 的 agent 会话，消息为
    「帮我汇总本周到期事项」。有 SSE/审批的完整链路自然走通（离线审批
    / 任务通知 / 用量记录），复用 stream_chat 无另写编排。

    Returns:
        {"sessions": 创建会话数}（无到期事项的律师跳过）。
    """
    from django.apps import apps as django_apps

    # 跨 app 模型经 get_model 延迟解析（四层架构：不跨模块静态导入 Model）
    CaseAssignment = django_apps.get_model("cases", "CaseAssignment")
    Reminder = django_apps.get_model("reminders", "Reminder")

    now = timezone.now()
    week_end = now + timedelta(days=7)
    # 有未来 7 天内到期提醒的活跃案件 → 找到负责律师
    upcoming = Reminder.objects.filter(is_completed=False, due_at__lte=week_end, due_at__gte=now).values_list(
        "case_id", flat=True
    )
    case_ids = set(upcoming)
    if not case_ids:
        return {"sessions": 0}
    lawyers = (
        CaseAssignment.objects.filter(case_id__in=case_ids, case__status="active")
        .values_list("lawyer_id", flat=True)
        .distinct()
    )
    count = 0
    for lawyer_id in lawyers:
        if not lawyer_id:
            continue
        session = AgentSession.objects.create(
            title="本周到期事项摘要",
            user_id=lawyer_id,
            origin=AgentSession.Origin.TASK,
            task_state=AgentSession.TaskState.QUEUED,
        )
        enqueue_task(
            session=session,
            user_message=(
                f"帮我汇总本周（{now:%Y-%m-%d} 至 {week_end:%Y-%m-%d}）的到期事项，按紧急程度排序，标注案件与合同编号。"
            ),
            user_id=lawyer_id,
        )
        count += 1
    logger.info("定时摘要：为 %s 位律师创建会话", count)
    return {"sessions": count}
