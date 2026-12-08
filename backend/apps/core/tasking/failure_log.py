"""任务失败明细 sink：一条失败一行，带 task id / 函数 / 参数 / 出错帧。

为什么要有这东西（2026-12-08 四天日志盘点）：

1. django-q 的 monitor 日志只有 ``'<func>' (<随机名>) 失败 - <traceback>``，
   既没有 task id 也没有参数——要回查「是哪一次、跑的是哪个案件」只能去
   admin 里翻 ``Task`` 表碰运气；随机名还认不出是哪个业务任务。
2. 我们的降噪过滤器（``task_result_logging.TaskResultLogFilter``）把整段
   traceback 压成一行，异常末行留下了、**出错文件与行号**没留，于是
   ``TypeError: unsupported operand type(s) for -: 'float' and 'str'``
   这种错误在 error.log 里连错四天也定位不到。

所以这里接 django-q 的 ``post_execute`` 信号（那里拿得到完整 task 字典：
``id`` / ``func`` / ``args`` / ``kwargs`` / ``started`` / ``stopped`` /
``success`` / ``result``），失败时补一行可执行的明细：

    任务失败明细: task=<id> func=apps.core.tasking.cleanup_tasks.cleanup_temp_files
    args=('24',) kwargs={} 用时=0.1s -> TypeError: unsupported operand type(s) for -:
    'float' and 'str' @ apps/core/tasking/cleanup_tasks.py:34 cleanup_temp_files

只记失败；成功任务不产生任何日志（原始 monitor 的 INFO 已经够了）。
级别口径与 ``entries._is_expected_task_error`` 一致：外部环境不可用降 WARNING，
真代码缺陷保持 ERROR。
"""

from __future__ import annotations

import logging
from typing import Any

from apps.core.infrastructure.task_result_logging import is_expected_failure, summarize_failure_detail

logger = logging.getLogger("apps.core.tasking")

# 参数/结果字段单行上限（与 entries 的单行口径一致，避免把大对象整段刷进日志）
_FIELD_MAX = 160


def _preview(value: Any, *, limit: int = _FIELD_MAX) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else f"{text[:limit]}…"


def _elapsed(task: dict[str, Any]) -> str:
    try:
        return f"{float(task['stopped']) - float(task['started']):.1f}s"
    except (KeyError, TypeError, ValueError):
        return "?"


def log_failed_task(sender: Any, task: dict[str, Any], **_kwargs: Any) -> None:
    """``post_execute`` 接收者：失败任务补一行带 id / 参数 / 出错帧的明细。"""
    try:
        if not isinstance(task, dict) or task.get("success", True):
            return

        summary, frame = summarize_failure_detail(task.get("result") or "")
        detail = f"任务失败明细: task={task.get('id') or '?'} func={task.get('func') or '?'}"
        if task.get("args"):
            detail += f" args={_preview(task['args'])}"
        if task.get("kwargs"):
            detail += f" kwargs={_preview(task['kwargs'])}"
        detail += f" 用时={_elapsed(task)} -> {summary}"
        if frame:
            detail += f" @ {frame}"

        extra = {
            "task_id": task.get("id"),
            "task_func": _preview(task.get("func"), limit=200),
            "error": summary,
            "error_frame": frame,
        }
        if is_expected_failure(summary):
            logger.warning(detail, extra=extra)
        else:
            logger.error(detail, extra=extra)
    except Exception:  # pragma: no cover - 日志路径自身出错绝不能反过来打断 monitor 循环
        logger.debug("任务失败明细记录失败", exc_info=True)


def connect_failure_log() -> bool:
    """把 sink 接到 django-q 的 ``post_execute``（幂等；django-q 未装时返回 False）。"""
    try:
        from django_q.signals import post_execute
    except ImportError:  # pragma: no cover - 无 django-q 的精简部署
        return False

    post_execute.connect(log_failed_task, dispatch_uid="core.tasking.failure_log", weak=False)
    return True
