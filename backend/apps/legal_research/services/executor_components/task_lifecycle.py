from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable, Iterable
from concurrent.futures import CancelledError, ThreadPoolExecutor
from typing import Any, TypeVar

from django.db import close_old_connections
from django.utils import timezone

from apps.legal_research.models import LegalResearchTask, LegalResearchTaskStatus

logger = logging.getLogger(__name__)
# 归类说明：这是模块级单 worker 的 **sync 函数排队执行器**（排队的是 ORM 兜底
# callable 而非协程），与 apps.core.infrastructure.sync_async_bridge 的协程桥
# 不是同一问题域，故不纳入统一桥接收敛范围。
_ORM_FALLBACK_TIMEOUT_SECONDS = 60
_ORM_FALLBACK_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="legal-research-orm")
_ORM_FALLBACK_EXECUTOR_LOCK = threading.Lock()
_T = TypeVar("_T")


def _isolate_stuck_orm_executor(stuck: ThreadPoolExecutor) -> None:
    """隔离已超时卡住的单 worker 执行器：重建全局池，旧池丢弃不等待。

    Python 无法强杀线程，卡住的 worker 只能留在旧池里；换新池后后续 ORM 调用
    不再排在它后面连锁超时，旧池队列里未执行的任务被 cancel 快速失败（调用方
    见 ``Future.cancelled()`` 会到新池重试）。
    """
    global _ORM_FALLBACK_EXECUTOR
    with _ORM_FALLBACK_EXECUTOR_LOCK:
        if _ORM_FALLBACK_EXECUTOR is not stuck:
            return
        _ORM_FALLBACK_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="legal-research-orm")
    stuck.shutdown(wait=False, cancel_futures=True)


class ExecutorTaskLifecycleMixin:
    @staticmethod
    def _run_orm_safely(operation: Callable[[], _T]) -> _T:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop is not None and loop.is_running():

            def _wrapped() -> _T:
                close_old_connections()
                try:
                    return operation()
                finally:
                    close_old_connections()

            # 单 worker 执行器：无界等待会让共享该执行器的后续 ORM 调用全部挂死排队，
            # 60s 超时让调用方（executor 的 except Exception → _mark_failed）能感知失败；
            # 超时后换新池隔离卡住的 worker，避免后续调用在其后排队连锁超时。
            while True:
                with _ORM_FALLBACK_EXECUTOR_LOCK:
                    executor = _ORM_FALLBACK_EXECUTOR
                    future = executor.submit(_wrapped)
                try:
                    return future.result(timeout=_ORM_FALLBACK_TIMEOUT_SECONDS)
                except CancelledError:
                    # 旧池因其他调用超时被隔离时，队列里尚未执行的本调用会被
                    # cancel_futures 取消——到新池重试；operation 内部抛出的
                    # CancelledError 则原样上抛（future.cancelled() 为 False）。
                    if not future.cancelled():
                        raise
                    continue
                except TimeoutError:
                    if future.done():
                        raise  # operation 自身抛的 TimeoutError，不是等待超时
                    logger.error(
                        "ORM 摆渡超时（%ss），隔离卡住的 worker 并重建执行器",
                        _ORM_FALLBACK_TIMEOUT_SECONDS,
                    )
                    _isolate_stuck_orm_executor(executor)
                    raise
        return operation()

    @classmethod
    def _save_task_safely(cls, task: LegalResearchTask, *, update_fields: Iterable[str]) -> None:
        fields = list(update_fields)
        cls._run_orm_safely(lambda: task.save(update_fields=fields))

    @classmethod
    def _update_progress(cls, *, task: LegalResearchTask, scanned: int, matched: int, skipped: int = 0) -> None:
        total = max(task.max_candidates, 1)
        attempted = min(total, scanned + skipped)
        progress = min(95, int(attempted * 100 / total))
        task.scanned_count = scanned
        task.matched_count = matched
        task.progress = progress
        skip_suffix = f"，跳过 {skipped}" if skipped else ""
        task.message = (
            f"扫描 {scanned}/{task.max_candidates}，已获取候选 {task.candidate_count}，"
            f"命中 {matched}/{task.target_count}{skip_suffix}"
        )
        cls._save_task_safely(
            task,
            update_fields=["scanned_count", "matched_count", "progress", "message", "updated_at", "llm_model"],
        )


# ↓↓ 由 ExecutorTaskLifecycleMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _acquire_task(task_id: str) -> tuple[LegalResearchTask | None, dict[str, Any] | None]:
    def _operation() -> tuple[int, LegalResearchTask | None]:
        now = timezone.now()
        updated = LegalResearchTask.objects.filter(
            id=task_id,
            status__in=[LegalResearchTaskStatus.PENDING, LegalResearchTaskStatus.QUEUED],
        ).update(
            status=LegalResearchTaskStatus.RUNNING,
            progress=0,
            error="",
            message="任务已启动",
            started_at=now,
            finished_at=None,
            updated_at=now,
        )
        task = (
            LegalResearchTask.objects.select_related("created_by", "credential", "credential__lawyer")
            .filter(id=task_id)
            .first()
        )
        return int(updated or 0), task

    updated, task = ExecutorTaskLifecycleMixin._run_orm_safely(_operation)
    if task is None:
        logger.error("案例检索任务不存在", extra={"task_id": task_id})
        return None, {"task_id": task_id, "status": "failed", "error": "任务不存在"}

    if updated == 1:
        return task, None

    if task.status in (
        LegalResearchTaskStatus.COMPLETED,
        LegalResearchTaskStatus.FAILED,
        LegalResearchTaskStatus.CANCELLED,
    ):
        return None, {"task_id": str(task.id), "status": task.status}

    if task.status == LegalResearchTaskStatus.RUNNING:
        return None, {"task_id": str(task.id), "status": task.status, "message": "任务已在执行中"}

    if task.status == LegalResearchTaskStatus.QUEUED:
        return None, {"task_id": str(task.id), "status": task.status, "message": "任务仍在排队中"}

    return None, {"task_id": str(task.id), "status": task.status, "message": "任务状态已变更，跳过本次执行"}


# ↓↓ 由 ExecutorTaskLifecycleMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _mark_completed(task: LegalResearchTask, *, message: str) -> None:
    task.status = LegalResearchTaskStatus.COMPLETED
    task.progress = 100
    task.message = message
    task.finished_at = timezone.now()
    ExecutorTaskLifecycleMixin._save_task_safely(
        task,
        update_fields=["status", "progress", "message", "finished_at", "updated_at"],
    )


# ↓↓ 由 ExecutorTaskLifecycleMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _mark_failed(task: LegalResearchTask, error_message: str) -> None:
    task.status = LegalResearchTaskStatus.FAILED
    task.message = "任务执行失败"
    task.error = error_message
    task.finished_at = timezone.now()
    ExecutorTaskLifecycleMixin._save_task_safely(
        task,
        update_fields=["status", "message", "error", "finished_at", "updated_at"],
    )


# ↓↓ 由 ExecutorTaskLifecycleMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _is_cancel_requested(task_id: str | int) -> bool:
    status = ExecutorTaskLifecycleMixin._run_orm_safely(
        lambda: LegalResearchTask.objects.filter(id=task_id).values_list("status", flat=True).first()
    )
    return status == LegalResearchTaskStatus.CANCELLED


# ↓↓ 由 ExecutorTaskLifecycleMixin 下沉的模块级纯函数（四层架构静态方法棘轮）
def _mark_cancelled(*, task: LegalResearchTask, scanned: int, matched: int, skipped: int = 0) -> None:
    task.status = LegalResearchTaskStatus.CANCELLED
    task.scanned_count = scanned
    task.matched_count = matched
    skip_suffix = f"，跳过 {skipped}" if skipped else ""
    task.message = (
        f"任务已取消，停止于扫描 {scanned}/{task.max_candidates}，命中 {matched}/{task.target_count}{skip_suffix}"
    )
    task.finished_at = timezone.now()
    ExecutorTaskLifecycleMixin._save_task_safely(
        task,
        update_fields=["status", "scanned_count", "matched_count", "message", "finished_at", "updated_at"],
    )
