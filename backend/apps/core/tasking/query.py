"""任务查询服务 — 封装 django_q.models 的 Task / OrmQ / Schedule 查询。

所有需要查询任务状态的代码应通过此模块，而非直接 import django_q.models。
这样未来迁移到 Celery 时，只需改这一个文件。
"""

from __future__ import annotations

from typing import Any


def _task_is_queued(task_id: str) -> bool:
    """判断任务是否仍在待执行队列（ORM / Redis 两种 broker）。

    django-q 的 ``OrmQ.key`` 存的是集群名而非 task id（task id 在签名 payload 的
    ``id`` 字段），旧实现 ``OrmQ.objects.filter(key=task_id)`` 永不命中。ORM broker
    按 payload 匹配；Redis broker 的排队任务不入 OrmQ 表，改查 Redis 队列列表。
    """
    from django_q.models import OrmQ

    from .redis_queue import get_queue_length, is_redis_broker, list_tasks

    # 兼容旧式 key=task_id 手工造数（真实 OrmQ.key 是集群名，不会与 UUID 任务 id 碰撞）
    if OrmQ.objects.filter(key=task_id).exists():
        return True
    if any(str(entry.task_id() or "") == task_id for entry in OrmQ.objects.all()):
        return True
    if not is_redis_broker():
        return False

    from redis.exceptions import RedisError

    try:
        queue_length = get_queue_length()
        if queue_length <= 0:
            return False
        return any(str(item.task_id) == task_id for item in list_tasks(limit=queue_length))
    except (RedisError, OSError, ValueError, TypeError):
        return False


class TaskQueryService:
    """异步任务状态查询"""

    def get_task_status(self, task_id: str) -> dict[str, Any]:
        """查询任务状态。

        Returns:
            dict 包含: task_id, status (pending/running/success/failure/not_found),
            result, started_at, finished_at
        """
        from django_q.models import Task

        task = Task.objects.filter(id=task_id).first()
        if task:
            status = "success" if task.success else "failure"
            if task.started and not task.stopped:
                status = "running"
            return {
                "task_id": task_id,
                "status": status,
                "result": task.result,
                "started_at": task.started.isoformat() if task.started else None,
                "finished_at": task.stopped.isoformat() if task.stopped else None,
            }

        if _task_is_queued(task_id):
            return {
                "task_id": task_id,
                "status": "pending",
                "result": None,
                "started_at": None,
                "finished_at": None,
            }

        return {
            "task_id": task_id,
            "status": "not_found",
            "result": None,
            "started_at": None,
            "finished_at": None,
        }

    def get_failed_task_info(self, task_id: str) -> dict[str, Any] | None:
        """获取失败任务的详细信息（用于错误回填）。

        Returns:
            dict 包含: task_id, stopped, result(error text), success；或 None
        """
        from django_q.models import Task

        q_task = Task.objects.filter(id=task_id).only("success", "stopped", "result").first()
        if q_task is None or q_task.stopped is None or q_task.success:
            return None
        return {
            "task_id": task_id,
            "stopped": q_task.stopped,
            "result": q_task.result,
            "success": q_task.success,
        }

    def get_task_by_id(self, task_id: str) -> Any:
        """获取原始 Task 对象（用于需要更多字段的场景）。

        注意：返回的是 django_q.models.Task 实例，未来迁移时需要调整调用方。
        """
        from django_q.models import Task

        return Task.objects.filter(id=task_id).first()

    def cancel_task(self, task_id: str) -> dict[str, Any]:
        """Best-effort 取消任务（转发给 ``TaskSubmissionService.cancel``）。

        - 排队中的任务从队列移除
        - 运行中的任务无法强制终止，调用方应使用协作式取消

        S20-02（2026-11-23 二轮审计）：原实现与 ``TaskSubmissionService.cancel``
        逐字重复（各自 ``OrmQ.delete()`` + ``Task`` 判定），两份都只看 OrmQ，
        在 Redis broker 下“从队列移除”恒为 0。→ 现在只保留一份实现：
        本方法转发给 ``TaskSubmissionService.cancel``（它已按 broker 类型如实返回
        ``broker`` / ``dequeued``）；方法本身保留为兼容入口。
        """
        from .submission import TaskSubmissionService

        return TaskSubmissionService().cancel(task_id)


class ScheduleQueryService:
    """定时调度查询与管理"""

    def schedule_exists(self, name: str) -> bool:
        """检查指定名称的调度是否已存在"""
        from django_q.models import Schedule

        return Schedule.objects.filter(name=name).exists()  # type: ignore[no-any-return]

    def get_schedule_by_name(self, name: str) -> Any:
        """按名称获取调度对象"""
        from django_q.models import Schedule

        return Schedule.objects.filter(name=name).first()

    def delete_schedules(self, *, name: str | None = None, func: str | None = None) -> int:
        """删除匹配的调度，返回删除数量"""
        from django_q.models import Schedule

        qs = Schedule.objects.all()
        if name is not None:
            qs = qs.filter(name=name)
        if func is not None:
            qs = qs.filter(func=func)
        count = qs.count()
        qs.delete()
        return count  # type: ignore[no-any-return]

    def create_once_schedule(
        self,
        *,
        func: str,
        args: str = "",
        name: str,
        next_run: Any,
    ) -> Any:
        """创建一次性调度任务。

        Args:
            func: 任务函数的 dotted path
            args: 位置参数字符串（django_q Schedule 的 args 字段格式）
            name: 调度名称
            next_run: 下次执行时间 (datetime)

        Returns:
            创建的 Schedule 对象
        """
        from django_q.models import Schedule

        return Schedule.objects.create(
            func=func,
            args=args,
            name=name,
            schedule_type=Schedule.ONCE,
            next_run=next_run,
        )

    def create_interval_schedule(
        self,
        *,
        func: str,
        name: str,
        minutes: int,
        args: str = "",
        repeats: int = -1,
    ) -> str:
        """创建间隔执行的调度任务。

        ``args`` 是 django-q ``Schedule.args`` 的**源码字符串**（如 ``"1, 'x'"``），
        空字符串表示无参数。

        **参数必须写回 ``Schedule.args`` 字段**：``django_q.tasks.schedule`` 的签名是
        ``schedule(func, *args, **kwargs)``，第二位起是**任务函数的位置参数**，
        既不是 ``Schedule.args`` 字段本身，也不会被自动序列化回该字段。
        旧实现写 ``schedule(func, args, ...)``：`args=""` 时落库成 `args="''"`，
        单值 `"a"` 时落库成裸 `args="a"`，两者都不是合法字面量，调度器触发时
        要么 `literal_eval` 抛错，要么得到 `("")` 把多余位置参数塞进零参任务，
        报 `takes 0 positional arguments but 1 was given`。

        这里改为直接构造 ``Schedule`` 行，`args` 存调度器看得懂的源码字面量
        （单值 `"'a'"`，多值 `"'a', 1"`），空参数存 None。

        Returns:
            task_id 字符串
        """
        from django.db import IntegrityError
        from django_q.models import Schedule

        if name and Schedule.objects.filter(name=name).exists():
            raise IntegrityError("A schedule with the same name already exists.")

        if isinstance(args, (list, tuple)):
            raw = ", ".join(repr(item) for item in args)
        elif args:
            # 单个字符串参数也要 repr，否则裸 "a" 会被 literal_eval 当成 ast.Name
            raw = repr(args)
        else:
            raw = ""
        created = Schedule.objects.create(
            func=func,
            args=raw or None,
            name=name,
            schedule_type=Schedule.MINUTES,
            minutes=minutes,
            repeats=repeats,
        )
        return str(created.pk)

    def create_monthly_schedule(
        self,
        *,
        func: str,
        name: str,
        next_run: Any,
        repeats: int = -1,
    ) -> Any:
        """创建每月执行的调度任务。

        Returns:
            创建的 Schedule 对象
        """
        from django_q.models import Schedule

        return Schedule.objects.create(
            name=name,
            func=func,
            schedule_type=Schedule.MONTHLY,
            repeats=repeats,
            next_run=next_run,
        )

    def upsert_weekly_schedule(
        self,
        *,
        func: str,
        name: str,
        next_run: Any,
        repeats: int = -1,
    ) -> Any:
        """按名字注册/刷新每周执行的调度任务（已存在则更新 func/next_run）。

        业务层（agent/message_hub 等）注册周期任务一律走本封装，
        不直接 import django_q（结构测试 test_no_django_q_leak 禁止）。

        Returns:
            创建或更新后的 Schedule 对象
        """
        from django_q.models import Schedule

        obj, _created = Schedule.objects.update_or_create(
            name=name,
            defaults={
                "func": func,
                "schedule_type": Schedule.WEEKLY,
                "repeats": repeats,
                "next_run": next_run,
            },
        )
        return obj
