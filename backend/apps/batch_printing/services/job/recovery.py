"""批量打印任务的「卡死自救」：心跳超时的 `processing` job 收口成 FAILED。

## 为什么需要它

`execute_job` 逐个文件跑 `subprocess.run(..., timeout=120)`，整批几分钟到十几分钟。
worker 被 OOM 杀掉、部署重启、`qcluster` 被 watchfiles 重启时，数据库里的 job 仍停在
`processing`：没有异常、没有 error_message、前端只能一直转圈。`tasks.py` 里那句
`except` 救不了它 —— 进程已经没了，`except` 拿不到这一次机会。

## 判活口径：心跳（`updated_at`）

`execute_job` 每 10 个文件回写一次进度，并**显式**写 `updated_at=timezone.now()`：
`auto_now` 只对 `save()` 生效，`.update()` 不触发它；不显式写的话心跳永远不会动，
本模块第一轮巡检就会把正在跑的任务全判死（所以那个字段是判活口径的一部分，
改动 `execute_job` 的回写点时必须一起看）。

阈值 `STALE_SECONDS = 900`（15 分钟）对齐两个已知耗时：

· 单个文件最坏 = prepare + lp 各 120s 上限 ≈ 4 分钟；
· 进度回写间隔 = 每 10 个文件一次，批量大时这一轮本身也要几分钟。

900s 覆盖「准备 + 打印」最坏情况仍有余，同时把律师的干等控制在一刻钟量级。
⚠️ 不要为了「更快恢复」把这个值调小：调小会把正经在跑的慢任务判死并清掉它的中间
产物（代价是整批要重新上传）。

## 收口动作（先软收口，不删记录）

job → `failed` + `error_message`（带静默分钟数）+ `finished_at`；
未完成的 item（`pending/processing`）→ `cancelled`；`BatchPrintStorage(job.id).cleanup()`
清掉中间产物。**不删 job 记录**：律师要能看到「为什么没打印出来」，运维也要能在日志
之外复核。

## 定时注册

`apps/batch_printing/apps.py::ready()` 把 `run_sweep` 注册成每 5 分钟的 Django-Q 计划
任务（幂等）。5 分钟 = 最坏恢复延迟 900 + 300 秒。
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from django.utils import timezone

from apps.batch_printing.models import BatchPrintItem, BatchPrintItemStatus, BatchPrintJob, BatchPrintJobStatus
from apps.batch_printing.services.storage import BatchPrintStorage

logger = logging.getLogger("apps.batch_printing")

#: 超过这个时长没有心跳，判定 worker 已死（与 `execute_job` 的回写间隔对齐，见模块 docstring）。
STALE_SECONDS = 900

#: 一次巡检最多收口几个 job，防止首轮上线一口气改太多行。
MAX_RECOVERY_PER_RUN = 5

#: 计划任务名（幂等去重靠它）、入口与间隔（分钟）。
RECOVERY_SCHEDULE_NAME = "batch_printing:recovery_sweep"
RECOVERY_FUNC = "apps.batch_printing.services.job.recovery.run_sweep"
RECOVERY_INTERVAL_MINUTES = 5

_STALE_MESSAGE = (
    "打印进程已 {silent_minutes} 分钟没有进度更新（worker 可能已被重启或杀掉），"
    "任务判定为卡死并标记失败，未打印的文件已取消，中间产物已清理。请重新上传后重试。"
)


def find_stale_jobs(
    *,
    now: Any = None,
    stale_seconds: int = STALE_SECONDS,
    limit: int = MAX_RECOVERY_PER_RUN,
) -> list[BatchPrintJob]:
    """列出「状态还是 processing，但心跳已经静默超过阈值」的 job。

    只查 `processing`：`pending` 是还没被 worker 捡起（队列忙时正常），
    `completed`/`partial_failed`/`failed`/`cancelled` 都是终态，均不该动。
    """
    now = now or timezone.now()
    cutoff = now - timedelta(seconds=stale_seconds)
    queryset = (
        BatchPrintJob.objects.filter(status=BatchPrintJobStatus.PROCESSING, updated_at__lt=cutoff)
        .order_by("updated_at")
        .only("id", "status", "updated_at", "processed_count", "total_count")
    )
    return list(queryset[:limit])


def recover_job(job: BatchPrintJob, *, now: Any = None) -> str:
    """对单个卡死 job 执行收口，返回实际动作名（用于日志与断言）。"""
    now = now or timezone.now()
    silent_minutes = int((now - job.updated_at).total_seconds() // 60) if job.updated_at else 0

    # 带条件的原子更新：只有仍停在 `processing` 的一方生效。worker 万一其实还活着
    # （已自己收尾成 completed/failed），这里不会把终态覆盖回 failed。
    claimed = BatchPrintJob.objects.filter(id=job.id, status=BatchPrintJobStatus.PROCESSING).update(
        status=BatchPrintJobStatus.FAILED,
        error_message=_STALE_MESSAGE.format(silent_minutes=silent_minutes),
        finished_at=now,
        updated_at=now,
    )
    if not claimed:
        return "skipped_not_processing"

    cancelled_items = BatchPrintItem.objects.filter(
        job_id=job.id,
        status__in=[BatchPrintItemStatus.PENDING, BatchPrintItemStatus.PROCESSING],
    ).update(status=BatchPrintItemStatus.CANCELLED, finished_at=now, updated_at=now)

    BatchPrintStorage(job.id).cleanup()
    return f"marked_failed(cancelled_items={cancelled_items})"


def sweep_stale_jobs(
    *,
    now: Any = None,
    stale_seconds: int = STALE_SECONDS,
    limit: int = MAX_RECOVERY_PER_RUN,
) -> dict[str, Any]:
    """巡检并收口卡死的批量打印 job，返回汇总（供定时入口与测试断言）。

    幂等：收口后 status 变 `failed`，重复调用不会再选中它。
    """
    now = now or timezone.now()
    stale = find_stale_jobs(now=now, stale_seconds=stale_seconds, limit=limit)
    actions: list[dict[str, Any]] = []
    for job in stale:
        action = recover_job(job, now=now)
        logger.warning(
            "batch_print_job_recovered",
            extra={
                "job_id": str(job.id),
                "action": action,
                "silent_seconds": None if job.updated_at is None else int((now - job.updated_at).total_seconds()),
                "processed_count": job.processed_count,
                "total_count": job.total_count,
            },
        )
        actions.append({"job_id": str(job.id), "action": action})
    return {
        "stale_found": len(stale),
        "marked_failed": sum(1 for item in actions if item["action"].startswith("marked_failed")),
        "actions": actions,
    }


def run_sweep() -> dict[str, Any]:
    """定时入口（Django-Q schedule func）：扫一次并记日志。

    只在真处理了 job 时记 warning：每 5 分钟一条 INFO 会把日志淹掉。
    刻意不吞异常：后台定时任务真炸了应该让 django-q 记一条失败任务（`max_attempts`
    内重试），而不是返回一个看起来成功的空汇总。
    """
    result = sweep_stale_jobs()
    if result["actions"]:
        logger.warning("batch_print_recovery_acted", extra={"count": len(result["actions"])})
    return result


def register_recovery_schedule() -> None:
    """把巡检注册进 Django-Q 计划任务（幂等：已存在则跳过，不覆盖用户改过的间隔）。

    调用方必须已在 `run_startup_db_sync` + `allow_startup_db` 里（见 `apps.py`）：
    ASGI 下 `ready()` 跑在事件循环线程，直接查调度表抛 `SynchronousOnlyOperation`。
    失败不在这里吞，交给调用方按具体异常降级（不阻断 app 启动）。
    """
    from apps.core.tasking import ScheduleQueryService

    svc = ScheduleQueryService()
    if svc.schedule_exists(RECOVERY_SCHEDULE_NAME):
        return
    svc.create_interval_schedule(
        func=RECOVERY_FUNC,
        name=RECOVERY_SCHEDULE_NAME,
        minutes=RECOVERY_INTERVAL_MINUTES,
    )
    logger.info("已注册定时任务: %s（每 %d 分钟）", RECOVERY_SCHEDULE_NAME, RECOVERY_INTERVAL_MINUTES)
