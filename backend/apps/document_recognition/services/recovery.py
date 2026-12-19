"""文书识别任务的「卡死自救」巡检（stale reaper）。

## 为什么需要它

`tasks.execute_document_recognition_task` 先把行置成 `processing` 并写 `started_at`，
再调识别（正常 1-3 秒）。但 worker 进程可能在中途消失：开发环境 `qcluster` 被
`watchfiles` 包裹（任何 .py 变动即重启，见 Makefile `qcluster-dev`）、生产可能被
OOM 杀掉 / 发布重启 / 断电。此时行永远停在 `processing`：没有异常、没有日志、
没有 `error_message`。

前端能看出「疑似僵死」（`services/task_retry_service._is_stalled`，阈值 180s），
律师也可以手动点「重跑」——但**没有人点，它就永远是 `processing`**。本模块把这件事
自动做掉：把停留过久的 `processing` 行标成 `failed`，任务从「永远转圈」变成
「明确失败 + 可重跑」。

## 判活口径：只有一个时间字段可用

识别任务模型**没有心跳/updated_at 字段**，判死只能看 `started_at`（worker 置
`processing` 时与状态在同一次 `save` 里写入）；老数据/异常行为空时退回 `created_at`。
没有心跳意味着「长阻塞段」与「真死」无法区分，所以阈值必须显著大于单任务硬超时，
宁可晚发现，也不能误杀正在跑的任务。

## 阈值为什么是 1200s

提交识别任务的 `timeout` 是 600s（`api/document_recognition_api.py`、
`services/date_capture_service.py`、`services/task_retry_service.py` 三处提交点）。
django-q 到 600s 会自己把 worker 杀掉，所以「超过 600s 仍是 processing」理论上只剩
被硬杀 / 进程消失的残留行。取 1200s（= 2 倍硬超时）而不是 600s 整：硬超时到
terminate 之间本身有抖动（django-q 的 guard 循环、心跳/日志落盘），留一倍余量后
正常跑完的任务绝不会被误杀。可用环境变量 `DOCUMENT_RECOGNITION_STALE_SECONDS`
覆盖（紧急止血或调参不必发代码）。

## 为什么只标 FAILED，不自动重排

`apps/pdf_splitting/services/job_recovery.py` 的看门狗会自动重排任务，这里刻意
不照抄：重跑一次识别要真金白银调一次 LLM，而触发条件（worker 被杀）可能立刻再
发生一次，把队列和费用一起拖下水。标 `failed` 已经解决核心问题——任务从「无声
转圈」变成「明确失败」——律师在任务详情点「重跑」（`services/task_retry_service.py`
对 `failed` 放行）即可，决定权留在人手里。

## 调度

`apps.py::ready()` 注册每 5 分钟一条 Django-Q 计划任务（见
`register_stale_reaper_schedule`）。最坏检出延迟 = 阈值 20 分钟 + 一个扫描间隔。
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta
from typing import Any

from django.core.exceptions import SynchronousOnlyOperation
from django.db import Error as DatabaseError
from django.db.models import Q
from django.utils import timezone

logger = logging.getLogger("apps.document_recognition")

#: 本模块允许「接住就降级」的异常：库表未就绪（`DatabaseError`——`ready()` 里注册
#: 调度时必然遇到）、事件循环线程里跑 sync ORM（`SynchronousOnlyOperation`，Django 6.1
#: 里它直接继承 `Exception`，**不是** `DatabaseError`）、以及读写调度表时的常规环境故障。
#:
#: 不用 `except Exception`：仓库有结构性棘轮只许净减
#: （`backend/devtools/security_guard.py --check broad-except`），而且宽捕获会把
#: 编程错误一起吞掉，出事时只剩一句「巡检失败」。清单口径与
#: `apps/documents/services/generation/preservation_renewal/errors.py::RECOVERABLE_ERRORS`
#: 一致（`apps.py` 里还有一份就地副本，改这里要同步改那边）。
RECOVERABLE_ERRORS: tuple[type[BaseException], ...] = (
    DatabaseError,
    SynchronousOnlyOperation,
    OSError,
    ConnectionError,
    RuntimeError,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
)

#: 判死阈值（秒）：单任务硬超时 600s 的两倍。见模块 docstring「阈值为什么是 1200s」。
DEFAULT_STALE_SECONDS = 1200

#: 覆盖判死阈值的环境变量名。
STALE_SECONDS_ENV = "DOCUMENT_RECOGNITION_STALE_SECONDS"

#: 计划任务在 Django-Q 里的名字。幂等注册靠它去重。
STALE_REAPER_SCHEDULE_NAME = "document_recognition:stale_reaper"

#: 巡检间隔（分钟）。见模块 docstring「调度」。
STALE_REAPER_INTERVAL_MINUTES = 5

#: Django-Q 调用的入口点（无参，结果写日志即可）。
STALE_REAPER_FUNC = "apps.document_recognition.services.recovery.run_stale_reaper_sweep"


def resolve_stale_seconds() -> int:
    """判死阈值（秒）：默认 1200，可用 `DOCUMENT_RECOGNITION_STALE_SECONDS` 覆盖。

    非法值（非整数 / <= 0）不生效并告警：一个写错的环境变量不能变成「0 秒即判死」，
    把正在跑的识别任务整批标成失败。
    """
    raw = os.environ.get(STALE_SECONDS_ENV, "").strip()
    if not raw:
        return DEFAULT_STALE_SECONDS
    value = 0
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value <= 0:
        logger.warning(
            "忽略非法 %s=%r（应为正整数秒），沿用默认 %d",
            STALE_SECONDS_ENV,
            raw,
            DEFAULT_STALE_SECONDS,
        )
        return DEFAULT_STALE_SECONDS
    return value


def _stale_filter(threshold: datetime) -> Q:
    """「processing 且开始时间早于阈值」的筛选条件。

    `started_at` 为空时退回 `created_at`：拿不到时间就永不判死，等于把这批行
    永久漏在 `processing`（正是本模块要消除的症状）。
    """
    return Q(started_at__lt=threshold) | Q(started_at__isnull=True, created_at__lt=threshold)


def _reaped_message(task: Any, *, stale_seconds: int, now: datetime) -> str:
    """写进 `error_message` 的人话：律师要看得懂「它为什么自己失败了」和下一步做什么。"""
    started = getattr(task, "started_at", None) or getattr(task, "created_at", None)
    started_text = started.isoformat() if isinstance(started, datetime) else "未知时间"
    return (
        f"识别任务自 {started_text} 起一直停在「识别中」，超过 {stale_seconds} 秒没有结果，"
        f"已于 {now.isoformat()} 由看门狗标记为失败（多为 worker 重启或进程被杀）。"
        "请在任务上点「重跑」重新识别。"
    )


def sweep_stale_tasks(
    *,
    now: Any = None,
    stale_seconds: int | None = None,
    queryset: Any = None,
) -> dict[str, Any]:
    """扫一遍卡在 `processing` 的识别任务并标成 `failed`。返回计数，供日志与测试断言。

    只查 `processing`：`pending` 是正常排队，`success` / `failed` 是终态，都不动。
    被标 `failed` 的行下一轮不再是 `processing`，所以本函数天然幂等。

    落库用带条件的 `UPDATE`（同 pdf 看门狗 `_requeue` 的抢占写法）：扫描到落库
    之间任务可能刚好自己跑完或被人工重跑，`status`/时间条件不满足则更新 0 行，
    绝不覆盖别人的新状态。

    不做单轮条数上限：标 `failed` 只是一次 UPDATE，代价与条数无关（不像 pdf
    看门狗要重排任务、付第二次云端费用）。

    Args:
        now: 测试注入的当前时刻；缺省用 `timezone.now()`。
        stale_seconds: 判死阈值；`None` = `resolve_stale_seconds()`（含环境变量覆盖）。
        queryset: 测试注入的替身；缺省用 `DocumentRecognitionTask.objects.all()`。
    """
    from apps.document_recognition.models import DocumentRecognitionStatus, DocumentRecognitionTask

    current = now or timezone.now()
    threshold_seconds = resolve_stale_seconds() if stale_seconds is None else int(stale_seconds)
    threshold = current - timedelta(seconds=threshold_seconds)
    base = DocumentRecognitionTask.objects.all() if queryset is None else queryset

    candidates = list(base.filter(status=DocumentRecognitionStatus.PROCESSING).filter(_stale_filter(threshold)))
    reaped_ids: list[int] = []
    errors = 0

    for task in candidates:
        try:
            claimed = (
                base.filter(id=task.id, status=DocumentRecognitionStatus.PROCESSING)
                .filter(_stale_filter(threshold))
                .update(
                    status=DocumentRecognitionStatus.FAILED,
                    finished_at=current,
                    error_message=_reaped_message(task, stale_seconds=threshold_seconds, now=current),
                    # `notification_sent` 的清零是防御性的：识别成功才发通知（
                    # `tasks._send_recognition_notification` 在 status=success 之后），
                    # 所以 processing 行本不该为 True；万一有的情况下被清掉，重跑后
                    # 「通知已发」的记账不会误导成「不用再发」。
                    notification_sent=False,
                )
            )
        except RECOVERABLE_ERRORS as exc:
            # 单行失败不能中断整轮：否则一行坏数据会让其余卡死任务永远收不了尾。
            errors += 1
            logger.warning(
                "document_recognition_stale_reap_failed: task_id=%s %s: %s",
                task.id,
                type(exc).__name__,
                exc,
            )
            continue

        if not claimed:
            # 扫描到落库之间状态已变（跑完了 / 被人工重跑）：跳过，不覆盖。
            logger.info("document_recognition_stale_reap_skipped: task_id=%s", task.id)
            continue

        reaped_ids.append(int(task.id))
        logger.warning(
            "document_recognition_task_reaped",
            extra={
                "task_id": str(task.id),
                "stale_seconds": threshold_seconds,
                "started_at": str(getattr(task, "started_at", None)),
                "created_at": str(getattr(task, "created_at", None)),
            },
        )

    return {
        "scanned": len(candidates),
        "reaped": len(reaped_ids),
        "reaped_task_ids": reaped_ids,
        "errors": errors,
    }


def run_stale_reaper_sweep() -> dict[str, Any]:
    """Django-Q 定时入口：扫一次并记日志。

    刻意**不外抛**：这是后台定时任务，抛了只会让 Django-Q 记一条失败并在
    `max_attempts` 内反复重试同一轮扫描，对恢复毫无帮助。逐任务的失败信息已经由
    `sweep_stale_tasks` 写进日志与 `error_message`。
    """
    try:
        result: dict[str, Any] = sweep_stale_tasks()
    except RECOVERABLE_ERRORS as exc:
        logger.warning("document_recognition_stale_reaper_failed: %s: %s", type(exc).__name__, exc)
        return {"error": "sweep_failed"}
    return result


def register_stale_reaper_schedule() -> None:
    """把 reaper 注册进 Django-Q 计划任务（幂等）。

    与 `apps/pdf_splitting/services/recovery_schedule.py::register_watchdog_schedule`
    同款：已存在则跳过，不重复建、也不覆盖别人改过的间隔。

    `allow_startup_db` 守卫不在本函数内，而在唯一调用点
    `apps/document_recognition/apps.py::ready()`（`with allow_startup_db():`）。
    失败统一转 WARNING 不外抛：调用点在 app 启动路径上，抛出去会让整个 app 加载失败，
    比没有 reaper 严重得多。
    """
    try:
        from apps.core.tasking import ScheduleQueryService

        svc = ScheduleQueryService()
        if svc.schedule_exists(STALE_REAPER_SCHEDULE_NAME):
            return
        svc.create_interval_schedule(
            func=STALE_REAPER_FUNC,
            name=STALE_REAPER_SCHEDULE_NAME,
            minutes=STALE_REAPER_INTERVAL_MINUTES,
        )
        logger.info("已注册定时任务: %s（每 %d 分钟）", STALE_REAPER_SCHEDULE_NAME, STALE_REAPER_INTERVAL_MINUTES)
    except RECOVERABLE_ERRORS as exc:
        # 不打异常栈（刻意不用 exc_info=True）：`ready()` 阶段「无数据库」的
        # django.setup() 都会走到这里（CI 的 mypy 全量扫描 / 只读诊断命令），栈里的
        # `Traceback (most recent call last)` 会被 CI 的 mypy fail-closed 门禁误判成
        # 「mypy 崩了」。异常类型+消息内联成一行，诊断信息不丢。
        logger.warning(
            "文书识别 stale reaper 调度注册跳过（数据库未就绪或调度表异常）: %s: %s",
            type(exc).__name__,
            exc,
        )
