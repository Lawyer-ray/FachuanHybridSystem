"""DOC 转 DOCX 异步任务

Django Q2 入口：转换任务 `run_conversion_job`，以及过期/卡住任务的定时清理
`sweep_stale_jobs`（`cleanup_stale_doc_converter_jobs` 命令是它的手工入口）。
"""

from __future__ import annotations

import logging
import time
import uuid
import zipfile
from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from django.utils import timezone

from apps.core.dependencies.core import build_task_submission_service
from apps.core.services.storage_service import normalize_to_media_rel
from apps.core.tasking import TaskRunContext
from apps.doc_converter.models import DocConverterItem, DocConverterJob, DocConverterJobStatus
from apps.doc_converter.services.engine import batch_convert
from apps.doc_converter.services.storage import DocConverterStorage

logger = logging.getLogger("apps.doc_converter")

#: 提交给 django-q 的硬超时（秒）。
#:
#: ⚠️ `services/converter_service.py::create_job` 的 `_submit_task` 传的是同一个 7200
#: 字面量（该文件不在本次改动范围）。两处必须一致：本值决定任务**软截止**时刻
#: （`TaskRunContext.from_django_q` 减 30s 余量），而 `STALE_MAX_AGE_MINUTES` 又必须
#: 大于它——否则清理命令会把队列积压后晚开始的任务误判成卡死。
CONVERSION_TIMEOUT_SECONDS = 7200

#: 卡住任务的「心跳静默」阈值（分钟）。
#:
#: 判死只看 `updated_at`（心跳），**不看 `created_at`**：队列积压时任务可能很晚才开始，
#: `created_at` 很旧但 `updated_at` 很新，按 `created_at` 判就会把正在跑的任务判死。
#: 而心跳静默超过本值（2.5h）> 硬超时（7200s = 2h）= 可证明已死：活着的任务每批都会
#: 回写 progress + `updated_at`，被硬超时杀掉的任务也不可能再写。
STALE_MAX_AGE_MINUTES = 150

#: 终态任务（completed/failed/cancelled）的保留时长（分钟）。
#: 卡住任务先软收口成 FAILED 留在这里，窗口过后才删记录。
COMPLETED_MAX_AGE_MINUTES = 60

#: 定时清理在 Django-Q 里的名字、入口与间隔（分钟）。
CLEANUP_SCHEDULE_NAME = "doc_converter:stale_cleanup"
CLEANUP_FUNC = "apps.doc_converter.tasks.run_cleanup_sweep"
CLEANUP_INTERVAL_MINUTES = 10

_SOFT_DEADLINE_ERROR = "转换任务超过时间预算（{budget}s），已自行收尾并清理中间产物，请减少文件数量后重试。"
_STUCK_JOB_ERROR = "任务超过 {minutes} 分钟没有进度更新（worker 可能已被重启或杀掉），已标记失败并清理中间产物。"


def run_conversion_job(job_id: str) -> None:  # pragma: no cover
    """Django Q2 入口"""
    job_uuid = UUID(job_id)
    storage = DocConverterStorage(job_uuid)
    # 软截止：django-q 的硬超时（SIGALRM + guard terminate）会把 worker 直接销毁，
    # 任务自己的 except 拿不到那一次机会 —— job 会永远停在 converting、临时目录也没人清。
    # 所以在硬超时前 30s 自己收尾（每批前后各查一次）。
    ctx = TaskRunContext.from_django_q(timeout_seconds=CONVERSION_TIMEOUT_SECONDS)

    try:
        job = DocConverterJob.objects.get(id=job_uuid)
        storage.ensure_dirs()

        DocConverterJob.objects.filter(id=job_uuid).update(
            status=DocConverterJobStatus.CONVERTING,
            updated_at=timezone.now(),
        )

        items = list(job.items.all())
        if not items:
            now = timezone.now()
            DocConverterJob.objects.filter(id=job_uuid).update(
                status=DocConverterJobStatus.COMPLETED,
                progress=100,
                finished_at=now,
                updated_at=now,
            )
            return

        # 将 source_file 复制到 source_dir（soffice 需要本地文件路径）
        # 落盘文件名用 item.id，避免同名 original_name 落到同一路径互相覆盖
        doc_paths: list[str] = []
        item_path_map: dict[str, DocConverterItem] = {}
        for item in items:
            src = Path(item.source_file.path)
            dest = storage.source_dir / f"{item.id}{Path(item.original_name).suffix}"
            if not dest.exists():
                dest.write_bytes(src.read_bytes())
            doc_paths.append(str(dest))
            item_path_map[str(dest)] = item

        total = len(doc_paths)
        converted_count = 0
        failed_count = 0

        # 分批转换
        batch_size = 25
        for i in range(0, total, batch_size):
            if ctx.is_past_soft_deadline():
                _fail_on_soft_deadline(job_uuid, storage=storage, ctx=ctx)
                return

            # 检查取消
            job.refresh_from_db(fields=["cancel_requested"])
            if job.cancel_requested:
                now = timezone.now()
                DocConverterJob.objects.filter(id=job_uuid).update(
                    status=DocConverterJobStatus.CANCELLED,
                    finished_at=now,
                    updated_at=now,
                )
                _clear_removed_outputs(job_uuid, status=DocConverterJobStatus.CANCELLED, error="任务已取消")
                storage.cleanup()
                return

            batch = doc_paths[i : i + batch_size]
            batch_start = time.monotonic()

            result = batch_convert(batch, str(storage.output_dir), batch_size=batch_size)

            for doc_path in batch:
                item = item_path_map[doc_path]
                docx_path = result.get(doc_path)
                if docx_path:
                    # 用 UUID 重命名，避免中文长文件名超过 DB 字段 max_length=100
                    docx_p = Path(docx_path)
                    if not docx_p.exists():
                        # batch_convert 基于文件名推断路径，可能因字符编码差异找不到
                        # 回退：在 output_dir 中查找匹配 stem 的 .docx 文件
                        stem = Path(doc_path).stem
                        candidates = [
                            f
                            for f in storage.output_dir.iterdir()
                            if f.suffix.lower() == ".docx" and f.stem.startswith(stem[:10])
                        ]
                        if candidates:
                            docx_p = candidates[0]
                        else:
                            DocConverterItem.objects.filter(id=item.id).update(
                                status=DocConverterJobStatus.FAILED,
                                error="转换后文件未找到",
                            )
                            failed_count += 1
                            continue
                    new_name = f"{uuid.uuid4().hex}.docx"
                    new_path = docx_p.parent / new_name
                    docx_p.rename(new_path)
                    rel = normalize_to_media_rel(str(new_path))
                    DocConverterItem.objects.filter(id=item.id).update(
                        converted_file=rel,
                        status=DocConverterJobStatus.COMPLETED,
                        duration_ms=(time.monotonic() - batch_start) * 1000 / len(batch),
                    )
                    converted_count += 1
                else:
                    DocConverterItem.objects.filter(id=item.id).update(
                        status=DocConverterJobStatus.FAILED,
                        error="转换失败",
                    )
                    failed_count += 1

            # 进度回写必须显式带 updated_at：auto_now 只对 save() 生效，.update() 不触发它，
            # 而 `sweep_stale_jobs` 的判活口径正是这个心跳（不写 = 活任务也会被判死）。
            progress = min(99, int((i + len(batch)) / total * 100))
            DocConverterJob.objects.filter(id=job_uuid).update(
                converted_files=converted_count,
                failed_files=failed_count,
                progress=progress,
                updated_at=timezone.now(),
            )

            if ctx.is_past_soft_deadline():
                _fail_on_soft_deadline(job_uuid, storage=storage, ctx=ctx)
                return

        # 打包 ZIP（使用原始文件名而非 UUID 文件名）
        DocConverterJob.objects.filter(id=job_uuid).update(
            status=DocConverterJobStatus.PACKING,
            updated_at=timezone.now(),
        )
        name_map: dict[str, str] = {}
        for item in DocConverterItem.objects.filter(job_id=job_uuid, status=DocConverterJobStatus.COMPLETED).exclude(
            converted_file=""
        ):
            if not item.converted_file.name:
                continue
            uuid_filename = Path(item.converted_file.name).name
            original_stem = Path(item.original_name).stem
            name_map[uuid_filename] = f"{original_stem}.docx"
        _create_zip(storage, name_map)

        zip_relpath = normalize_to_media_rel(str(storage.export_zip_path))
        now = timezone.now()
        DocConverterJob.objects.filter(id=job_uuid).update(
            status=DocConverterJobStatus.COMPLETED,
            output_zip=zip_relpath,
            progress=100,
            converted_files=converted_count,
            failed_files=failed_count,
            finished_at=now,
            updated_at=now,
            error_message="",
        )
        logger.info("doc_converter_job_completed: %s (converted=%d, failed=%d)", job_id, converted_count, failed_count)

    except Exception as exc:
        logger.exception("doc_converter_job_failed: %s", job_id)
        now = timezone.now()
        DocConverterJob.objects.filter(id=job_uuid).update(
            status=DocConverterJobStatus.FAILED,
            error_message=str(exc)[:4000],
            finished_at=now,
            updated_at=now,
        )
        _clear_removed_outputs(job_uuid, status=DocConverterJobStatus.FAILED, error="任务失败，转换结果已清理")
        # 任务失败，清理上传的源文件和中间产物
        storage.cleanup()


def _fail_on_soft_deadline(job_uuid: UUID, *, storage: DocConverterStorage, ctx: TaskRunContext) -> None:
    """软截止收尾：在 django-q 硬超时杀掉 worker 之前把状态与目录收干净。

    为什么必须自己做：硬超时是 SIGALRM + guard `process.terminate()`，进程没了就没有
    `except` 可走，job 会永远停在 `converting`（前端进度条不动也不报错），
    `job_root` 下的源文件与中间产物也没人删。
    """
    budget = int(ctx.timeout_seconds)
    now = timezone.now()
    logger.warning("doc_converter_job_soft_deadline_exceeded: %s (budget=%ss)", job_uuid, budget)
    DocConverterJob.objects.filter(id=job_uuid).update(
        status=DocConverterJobStatus.FAILED,
        error_message=_SOFT_DEADLINE_ERROR.format(budget=budget),
        finished_at=now,
        updated_at=now,
    )
    _clear_removed_outputs(job_uuid, status=DocConverterJobStatus.FAILED, error="任务超时，转换结果已清理")
    storage.cleanup()


def _clear_removed_outputs(job_uuid: UUID, *, status: str, error: str) -> None:
    """job_root 被清理后同步清空已完成项的产物引用，避免继续下发失效的下载链接。"""
    DocConverterItem.objects.filter(
        job_id=job_uuid,
        status=DocConverterJobStatus.COMPLETED,
    ).update(status=status, converted_file="", error=error)


def _create_zip(storage: DocConverterStorage, name_map: dict[str, str] | None = None) -> None:
    """将 output_dir 中的 docx 文件打包为 ZIP。

    name_map: UUID 文件名 -> 原始文件名 的映射，用于在 ZIP 中使用可读的原始文件名。
    """
    output_dir = storage.output_dir
    if not output_dir.exists():
        return

    storage.export_zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(storage.export_zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for docx_file in sorted(output_dir.iterdir()):
            if docx_file.is_file() and docx_file.suffix.lower() == ".docx":
                arcname = (name_map or {}).get(docx_file.name, docx_file.name)
                zf.write(docx_file, arcname)


def _task_may_still_run(cancel_result: Mapping[str, Any]) -> bool:
    """取消结果里是否还留着「它还会跑」的可能。

    只认 `dequeued`（`TaskSubmissionService.cancel` 的「确认不会再跑」= 出队成功或任务
    已结束）。刻意**不看** `running`：Redis broker 下排队中的任务既不在 `OrmQ` 里、
    也还没有 `Task` 行，`running` 恒为 False —— 按 `running=False` 判死，就会把还在队列
    里等 worker 的任务当死任务清理掉（与 `request_cancel` 的 S20-01 同源）。
    """
    return not bool(cancel_result.get("dequeued"))


def _mark_stuck_job_failed(job: DocConverterJob, *, now: Any) -> None:
    """卡住任务的软收口：标 FAILED + 清目录，**记录本身留着**（见 `sweep_stale_jobs`）。"""
    silent_minutes = int((now - job.updated_at).total_seconds() // 60) if job.updated_at else 0
    DocConverterJob.objects.filter(id=job.id).update(
        status=DocConverterJobStatus.FAILED,
        error_message=_STUCK_JOB_ERROR.format(minutes=silent_minutes),
        finished_at=now,
        updated_at=now,
    )
    _clear_removed_outputs(job.id, status=DocConverterJobStatus.FAILED, error="任务已被判定卡死，转换结果已清理")
    DocConverterStorage(job.id).cleanup()


def sweep_stale_jobs(
    *,
    now: Any = None,
    completed_max_age_minutes: int = COMPLETED_MAX_AGE_MINUTES,
    stale_max_age_minutes: int = STALE_MAX_AGE_MINUTES,
    dry_run: bool = False,
) -> dict[str, Any]:
    """清理过期与卡住的 DOC 转换任务，返回汇总（供命令、定时入口与测试断言）。

    两类动作，**先软收口再删记录**：

    1. 卡住的任务（`pending/converting/packing` 且心跳静默超过 `stale_max_age_minutes`）
       → 标 FAILED + `storage.cleanup()`。**不直接删记录**：删记录会让「worker 其实还
       活着」变成「继续往已删目录写、留下孤儿文件」，律师那边也只看到任务凭空消失、
       看不到失败原因。记录留到窗口之后由第 2 类动作删。
    2. 终态任务（`completed/failed/cancelled`）且 `finished_at` 超过
       `completed_max_age_minutes` → 删记录（文件由 signals 的 post_delete 清）。

    判活口径见 `_task_may_still_run`；`dry_run=True` 时不动队列也不写库，只在
    `actions` 里回报「会做什么」。
    """
    now = now or timezone.now()
    actions: list[dict[str, Any]] = []

    terminal_cutoff = now - timedelta(minutes=completed_max_age_minutes)
    terminal_jobs = DocConverterJob.objects.filter(
        status__in=[
            DocConverterJobStatus.COMPLETED,
            DocConverterJobStatus.FAILED,
            DocConverterJobStatus.CANCELLED,
        ],
        finished_at__lt=terminal_cutoff,
    )
    for job in terminal_jobs:
        if dry_run:
            actions.append({"job_id": str(job.id), "action": "would_delete_terminal", "status": job.status})
            continue
        logger.info("cleanup_terminal_job: %s status=%s", job.id, job.status)
        job.delete()
        actions.append({"job_id": str(job.id), "action": "deleted_terminal", "status": job.status})

    stale_cutoff = now - timedelta(minutes=stale_max_age_minutes)
    stale_jobs = DocConverterJob.objects.filter(
        status__in=[
            DocConverterJobStatus.PENDING,
            DocConverterJobStatus.CONVERTING,
            DocConverterJobStatus.PACKING,
        ],
        updated_at__lt=stale_cutoff,
    )
    for job in stale_jobs:
        if dry_run:
            actions.append({"job_id": str(job.id), "action": "would_mark_failed", "status": job.status})
            continue
        if job.task_id and _task_may_still_run(build_task_submission_service().cancel(job.task_id)):
            logger.warning("cleanup_stuck_job_skipped_maybe_alive: %s task=%s", job.id, job.task_id)
            actions.append({"job_id": str(job.id), "action": "skipped_maybe_alive", "status": job.status})
            continue
        logger.info("cleanup_stuck_job: %s status=%s", job.id, job.status)
        _mark_stuck_job_failed(job, now=now)
        actions.append({"job_id": str(job.id), "action": "marked_failed", "status": job.status})

    return {
        "deleted_terminal": sum(1 for item in actions if item["action"] == "deleted_terminal"),
        "marked_failed": sum(1 for item in actions if item["action"] == "marked_failed"),
        "skipped_maybe_alive": sum(1 for item in actions if item["action"] == "skipped_maybe_alive"),
        "actions": actions,
    }


def run_cleanup_sweep() -> dict[str, Any]:
    """定时入口（Django-Q schedule func）：扫一次并记日志。

    刻意不吞异常：这是后台定时任务，真炸了应该让 django-q 记一条失败任务
    （`max_attempts` 内重试），而不是返回一个看起来成功的空汇总。
    """
    result = sweep_stale_jobs()
    actions = result["actions"]
    if actions:
        logger.warning("doc_converter_cleanup_acted", extra={"count": len(actions), "actions": actions})
    return result


def register_cleanup_schedule() -> None:
    """把清理任务注册进 Django-Q 计划任务（幂等：已存在则跳过，不覆盖用户改过的间隔）。

    在 `apps/doc_converter/apps.py::ready()` 里经 `run_startup_db_sync` + `allow_startup_db`
    调用：ASGI 下 `ready()` 跑在事件循环线程，直接查调度表抛 `SynchronousOnlyOperation`。
    失败不在这里吞，交给调用方按具体异常降级（不阻断 app 启动）。
    """
    from apps.core.tasking import ScheduleQueryService

    svc = ScheduleQueryService()
    if svc.schedule_exists(CLEANUP_SCHEDULE_NAME):
        return
    svc.create_interval_schedule(
        func=CLEANUP_FUNC,
        name=CLEANUP_SCHEDULE_NAME,
        minutes=CLEANUP_INTERVAL_MINUTES,
    )
    logger.info("已注册定时任务: %s（每 %d 分钟）", CLEANUP_SCHEDULE_NAME, CLEANUP_INTERVAL_MINUTES)
