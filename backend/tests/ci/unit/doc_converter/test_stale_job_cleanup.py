"""DOC 转 DOCX 任务状态收口：`sweep_stale_jobs`、定时注册与 `run_conversion_job` 软截止。

对应实现：`apps/doc_converter/tasks.py`（判活口径见 `_task_may_still_run`）。
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.utils import timezone

pytestmark = pytest.mark.django_db


def _make_job(status: str, *, minutes_silent: int, task_id: str = "", finished: bool = False) -> Any:
    from apps.doc_converter.models import DocConverterJob, DocConverterJobStatus

    job = DocConverterJob.objects.create(status=status, total_files=1, task_id=task_id)
    stale_at = timezone.now() - timedelta(minutes=minutes_silent)
    updates: dict[str, Any] = {"updated_at": stale_at, "created_at": stale_at}
    if finished:
        updates["finished_at"] = stale_at
        updates["status"] = DocConverterJobStatus.COMPLETED
    else:
        updates["status"] = status
    DocConverterJob.objects.filter(id=job.id).update(**updates)
    job.refresh_from_db()
    return job


def test_排队中的任务不被误判为死任务():
    """Redis broker 下排队任务 running=False、dequeued=False —— 不能据此清理。"""
    from apps.doc_converter.models import DocConverterJobStatus
    from apps.doc_converter.tasks import sweep_stale_jobs

    job = _make_job(DocConverterJobStatus.PENDING, minutes_silent=200, task_id="task-1")

    submission = MagicMock()
    submission.cancel.return_value = {"dequeued": False, "running": False, "finished": False}
    with (
        patch("apps.doc_converter.tasks.build_task_submission_service", return_value=submission),
        patch("apps.doc_converter.tasks.DocConverterStorage") as mock_storage,
    ):
        result = sweep_stale_jobs()

    job.refresh_from_db()
    assert job.status == DocConverterJobStatus.PENDING
    assert job.error_message == ""
    assert result["skipped_maybe_alive"] == 1
    assert result["marked_failed"] == 0
    mock_storage.assert_not_called()


def test_心跳超时的转换中任务标失败并清理目录():
    """静默超过 STALE_MAX_AGE_MINUTES（> 硬超时 7200s）的 converting 任务可证明已死。"""
    from apps.doc_converter.models import DocConverterJobStatus
    from apps.doc_converter.tasks import sweep_stale_jobs

    job = _make_job(DocConverterJobStatus.CONVERTING, minutes_silent=200, task_id="task-2")

    submission = MagicMock()
    # 出队成功（或任务已结束）→ 确认它不会再跑
    submission.cancel.return_value = {"dequeued": True, "running": False, "finished": True}
    with (
        patch("apps.doc_converter.tasks.build_task_submission_service", return_value=submission),
        patch("apps.doc_converter.tasks.DocConverterStorage") as mock_storage,
    ):
        result = sweep_stale_jobs()

    job.refresh_from_db()
    assert job.status == DocConverterJobStatus.FAILED
    assert "没有进度更新" in job.error_message
    assert job.finished_at is not None
    assert result["marked_failed"] == 1
    mock_storage.return_value.cleanup.assert_called_once()


def test_心跳新鲜的任务不被清理():
    from apps.doc_converter.models import DocConverterJobStatus
    from apps.doc_converter.tasks import sweep_stale_jobs

    job = _make_job(DocConverterJobStatus.CONVERTING, minutes_silent=1, task_id="task-3")

    with patch("apps.doc_converter.tasks.build_task_submission_service"):
        result = sweep_stale_jobs()

    job.refresh_from_db()
    assert job.status == DocConverterJobStatus.CONVERTING
    assert result["actions"] == []


def test_终态任务超过窗口后删除记录():
    from apps.doc_converter.models import DocConverterJob
    from apps.doc_converter.tasks import sweep_stale_jobs

    job = _make_job("completed", minutes_silent=90, finished=True)

    result = sweep_stale_jobs()

    assert not DocConverterJob.objects.filter(id=job.id).exists()
    assert result["deleted_terminal"] == 1


def test_dry_run_不改库也不动队列():
    from apps.doc_converter.models import DocConverterJob, DocConverterJobStatus
    from apps.doc_converter.tasks import sweep_stale_jobs

    stale = _make_job(DocConverterJobStatus.CONVERTING, minutes_silent=200, task_id="task-4")
    terminal = _make_job("completed", minutes_silent=90, finished=True)

    with patch("apps.doc_converter.tasks.build_task_submission_service") as mock_builder:
        result = sweep_stale_jobs(dry_run=True)

    stale.refresh_from_db()
    assert stale.status == DocConverterJobStatus.CONVERTING
    assert DocConverterJob.objects.filter(id=terminal.id).exists()
    mock_builder.assert_not_called()
    assert {item["action"] for item in result["actions"]} == {"would_mark_failed", "would_delete_terminal"}


def test_定时注册幂等且指向定时入口():
    from django_q.models import Schedule

    from apps.doc_converter.tasks import (
        CLEANUP_FUNC,
        CLEANUP_INTERVAL_MINUTES,
        CLEANUP_SCHEDULE_NAME,
        register_cleanup_schedule,
    )

    Schedule.objects.filter(name=CLEANUP_SCHEDULE_NAME).delete()
    register_cleanup_schedule()
    entry = Schedule.objects.get(name=CLEANUP_SCHEDULE_NAME)
    assert entry.func == CLEANUP_FUNC
    assert entry.minutes == CLEANUP_INTERVAL_MINUTES

    register_cleanup_schedule()
    assert Schedule.objects.filter(name=CLEANUP_SCHEDULE_NAME).count() == 1


def _make_job_with_item(settings: Any, tmp_path: Path) -> Any:
    """建一个带 1 个 item 的 job：源文件真的落在隔离后的 MEDIA_ROOT 下。"""
    from apps.doc_converter.models import DocConverterItem, DocConverterJob, DocConverterJobStatus

    settings.MEDIA_ROOT = tmp_path / "media"
    source_relpath = "doc_converter/source/example.doc"
    source_path = Path(settings.MEDIA_ROOT) / source_relpath
    source_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.write_bytes(b"fake-doc")

    job = DocConverterJob.objects.create(total_files=1, status=DocConverterJobStatus.PENDING)
    DocConverterItem.objects.create(job=job, original_name="示例.doc", source_file=source_relpath)
    return job


def test_软截止超时标失败并清理临时目录(settings: Any, tmp_path: Path):
    """硬超时前自己收尾：避免 worker 被杀后 job 永远停在 converting、目录没人清。"""
    from apps.core.tasking import TaskRunContext
    from apps.doc_converter.models import DocConverterJobStatus
    from apps.doc_converter.services.storage import DocConverterStorage
    from apps.doc_converter.tasks import run_conversion_job

    job = _make_job_with_item(settings, tmp_path)
    storage = DocConverterStorage(job.id)

    with patch.object(TaskRunContext, "is_past_soft_deadline", return_value=True):
        run_conversion_job(str(job.id))

    job.refresh_from_db()
    assert job.status == DocConverterJobStatus.FAILED
    assert "时间预算" in job.error_message
    assert job.finished_at is not None
    assert not storage.job_root.exists()


def test_进度回写显式刷新心跳(settings: Any, tmp_path: Path):
    """`updated_at` 是 sweep 的判活口径：`.update()` 不触发 auto_now，必须显式写。"""
    from apps.doc_converter.models import DocConverterJob, DocConverterJobStatus
    from apps.doc_converter.tasks import run_conversion_job

    job = _make_job_with_item(settings, tmp_path)
    before = timezone.now() - timedelta(minutes=200)
    DocConverterJob.objects.filter(id=job.id).update(updated_at=before)

    with patch("apps.doc_converter.tasks.batch_convert", return_value={}):
        run_conversion_job(str(job.id))

    job.refresh_from_db()
    assert job.status == DocConverterJobStatus.COMPLETED
    assert job.updated_at > before
