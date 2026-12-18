"""Module for submission."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import replace
from typing import Any, cast

from apps.core.config.django_runtime import LONG_CLUSTER_NAME

from .context import TaskContext, get_current_request_id

logger = logging.getLogger("apps.core.tasking")


def long_cluster_name() -> str | None:
    """长任务提交应路由到的 ALT_CLUSTERS 名；未启用长任务池时返回 None。

    只有 DJANGO_Q_ENABLE_LONG_CLUSTER 开启时 settings.Q_CLUSTER["ALT_CLUSTERS"] 才含
    "long"（见 django_runtime._resolve_q_alt_clusters）。返回 None 时 submit() 不会把
    cluster 写进 async_task 的 kwargs（submit() 会把值为 None 的项从 task_kwargs 里滤掉），
    长任务照旧进默认队列。
    """
    from django.conf import settings

    q_cluster = getattr(settings, "Q_CLUSTER", None)
    if not isinstance(q_cluster, dict):
        return None
    alt_clusters = q_cluster.get("ALT_CLUSTERS")
    if isinstance(alt_clusters, dict) and LONG_CLUSTER_NAME in alt_clusters:
        return LONG_CLUSTER_NAME
    return None


def _warn_if_timeout_reaches_retry(target: str, timeout: Any) -> None:
    """单任务 timeout >= 集群 retry 时告警，只记录、不改写传入值。

    django-q 的 ``retry`` 是「等 worker 确认的秒数」：超过 retry 仍未 ack 的任务会被
    重投，所以 timeout 不短于 retry 时，任务会在被 worker 判超时杀掉之前先被跑第二遍。
    django-q 只在 Conf 载入时用全局 timeout 对比 retry 告一次警，看不见单任务覆写；
    这里对显式传入的 timeout 补一条，并如实带上 broker 类型。

    故意不做 clamp：Redis 等保证投递的 broker 下单任务显式长 timeout 是合法诉求
    （apps/doc_converter/services/converter_service.py 入队即用 7200s）。
    """
    from django_q.conf import Conf

    retry = getattr(Conf, "RETRY", None)
    try:
        timeout_seconds = float(timeout)
        retry_seconds = float(retry) if retry is not None else 0.0
    except (TypeError, ValueError):
        return
    if retry_seconds <= 0 or timeout_seconds < retry_seconds:
        return

    from .redis_queue import is_redis_broker

    broker = "redis" if is_redis_broker() else "orm"
    logger.warning(
        "task_timeout_reaches_retry: target=%s timeout=%s retry=%s broker=%s；"
        "timeout >= retry 时 django-q 会在 worker 判超时前重投任务（保证投递的 broker 会重投），"
        "可能重复执行；请调大 Q_CLUSTER.retry 或缩短该任务的 timeout",
        target,
        timeout_seconds,
        retry_seconds,
        broker,
    )


class TaskSubmissionService:
    def submit(
        self,
        target: str,
        *,
        args: Sequence[Any] | None = None,
        kwargs: dict[str, Any] | None = None,
        task_name: str | None = None,
        timeout: Any | None = None,
        group: str | None = None,
        hook: Any | None = None,
        context: TaskContext | None = None,
        cached: Any | None = None,
        sync: Any | None = None,
        save: Any | None = None,
        broker: Any | None = None,
        cluster: Any | None = None,
        ack_failure: Any | None = None,
        q_options: Any | None = None,
    ) -> str:
        from django_q.tasks import async_task

        base_request_id = get_current_request_id()
        ctx = context or TaskContext()
        if not ctx.request_id and base_request_id:
            ctx = replace(ctx, request_id=base_request_id)
        if task_name and not ctx.task_name:
            ctx = replace(ctx, task_name=task_name)

        task_kwargs: dict[str, Any] = {
            "task_name": task_name,
            "group": group,
            "hook": hook,
            "cached": cached,
            "sync": sync,
            "save": save,
            "broker": broker,
            "cluster": cluster,
            "ack_failure": ack_failure,
        }
        if timeout is not None:
            task_kwargs["timeout"] = timeout
            _warn_if_timeout_reaches_retry(target, timeout)
        if q_options is not None:
            if isinstance(q_options, dict):
                normalized_q_options = {k: v for k, v in q_options.items() if v is not None}
                if normalized_q_options:
                    task_kwargs["q_options"] = normalized_q_options
            else:
                task_kwargs["q_options"] = q_options
        task_kwargs = {k: v for k, v in task_kwargs.items() if v is not None}

        return cast(
            str,
            async_task(
                "apps.core.tasking.entries.run_task",
                target,
                list(args or []),
                kwargs or {},
                ctx.to_dict(),
                **task_kwargs,
            ),
        )

    def cancel(self, task_id: str) -> dict[str, Any]:
        """Best-effort cancellation for a Django-Q task id.

        - Queued tasks can be removed from OrmQ.
        - Running tasks cannot be force-killed here; caller should use cooperative
          cancellation in business logic.
        """
        from django_q.brokers import get_broker
        from django_q.models import OrmQ, Task

        queue_deleted, _ = OrmQ.objects.filter(key=task_id).delete()
        task = Task.objects.filter(id=task_id).first()

        running = bool(task and task.started and not task.stopped)
        finished = bool(task and task.stopped)
        # S20-01（2026-11-23 二轮审计）：`OrmQ` 只覆盖 **ORM broker**。配 Redis broker 时
        # 排队中的任务不在 OrmQ 里，`queue_deleted` 恒 0、`running` 也因还没有 Task 行而恒 False，
        # 调用方按 `not running` 判定就会把作业标成 CANCELLED —— 而任务其实还在 Redis 队列里，
        # 稍后照常执行（「取消了却还在跑」）。
        # 这里额外给出 `dequeued`：**只有能确认它不会再跑**时才是 True（出队成功或已结束）；
        # Redis broker 下没有可靠的单条出队 API，因此如实返回 False，调用方据此不要谎报已取消。
        broker_name = type(get_broker()).__name__
        dequeued = bool(queue_deleted) or finished
        return {
            "task_id": task_id,
            "queue_deleted": int(queue_deleted),
            "running": running,
            "finished": finished,
            "exists": task is not None,
            "broker": broker_name,
            "dequeued": dequeued,
        }
