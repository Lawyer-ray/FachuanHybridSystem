"""批量打印任务状态收口：`recovery.sweep_stale_jobs`、超时估算与定时注册。

对应实现：`apps/batch_printing/services/job/recovery.py`（判活口径 = `updated_at` 心跳）、
`apps/batch_printing/services/job/job_service.py::estimate_job_timeout_seconds`。
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.utils import timezone

pytestmark = pytest.mark.django_db


def _make_processing_job(*, minutes_silent: int, items: list[str] | None = None) -> Any:
    """建一个 processing 的 job（可选带若干 item），并把心跳钉到指定分钟前。"""
    from apps.batch_printing.models import BatchPrintItem, BatchPrintItemStatus, BatchPrintJob, BatchPrintJobStatus

    job = BatchPrintJob.objects.create(status=BatchPrintJobStatus.PROCESSING, total_count=len(items or []))
    BatchPrintJob.objects.filter(id=job.id).update(
        started_at=timezone.now() - timedelta(minutes=minutes_silent),
        updated_at=timezone.now() - timedelta(minutes=minutes_silent),
    )
    for index, status in enumerate(items or [], start=1):
        BatchPrintItem.objects.create(
            job=job,
            order=index,
            source_original_name=f"材料{index}.pdf",
            source_relpath=f"batch_printing/jobs/{job.id}/source/{index}.pdf",
            file_type="pdf",
            status=status,
        )
    job.refresh_from_db()
    return job


def test_心跳新鲜的processing任务不被误杀():
    from apps.batch_printing.models import BatchPrintJobStatus
    from apps.batch_printing.services.job.recovery import sweep_stale_jobs

    job = _make_processing_job(minutes_silent=1, items=["pending"])

    with patch("apps.batch_printing.services.job.recovery.BatchPrintStorage") as mock_storage:
        result = sweep_stale_jobs()

    job.refresh_from_db()
    assert job.status == BatchPrintJobStatus.PROCESSING
    assert result["stale_found"] == 0
    mock_storage.assert_not_called()


def test_心跳超时的任务标失败_未完成项取消_并清理目录():
    from apps.batch_printing.models import BatchPrintItemStatus, BatchPrintJobStatus
    from apps.batch_printing.services.job.recovery import sweep_stale_jobs

    job = _make_processing_job(
        minutes_silent=30,
        items=[BatchPrintItemStatus.PENDING, BatchPrintItemStatus.PROCESSING, BatchPrintItemStatus.COMPLETED],
    )

    with patch("apps.batch_printing.services.job.recovery.BatchPrintStorage") as mock_storage:
        result = sweep_stale_jobs()

    job.refresh_from_db()
    assert job.status == BatchPrintJobStatus.FAILED
    assert "没有进度更新" in job.error_message
    assert job.finished_at is not None
    assert result["marked_failed"] == 1
    mock_storage.return_value.cleanup.assert_called_once()

    statuses = list(job.items.order_by("order").values_list("status", flat=True))
    assert statuses == [
        BatchPrintItemStatus.CANCELLED,
        BatchPrintItemStatus.CANCELLED,
        BatchPrintItemStatus.COMPLETED,
    ]


def test_巡检幂等_收口后不再被选中():
    from apps.batch_printing.services.job.recovery import sweep_stale_jobs

    _make_processing_job(minutes_silent=30)

    with patch("apps.batch_printing.services.job.recovery.BatchPrintStorage"):
        first = sweep_stale_jobs()
        second = sweep_stale_jobs()

    assert first["marked_failed"] == 1
    assert second["actions"] == []


@pytest.mark.parametrize(
    ("total_count", "expected"),
    [
        (0, 120),
        (1, 360),
        (10, 2520),
        (29, 7080),
        (30, 7200),
        (500, 7200),
    ],
)
def test_按文件数估算任务硬超时(total_count: int, expected: int) -> None:
    from apps.batch_printing.services.job.job_service import estimate_job_timeout_seconds

    assert estimate_job_timeout_seconds(total_count) == expected


def test_建任务时把估算的硬超时传给提交(settings: Any, tmp_path: Any) -> None:
    from django.core.files.uploadedfile import SimpleUploadedFile

    from apps.batch_printing.services.job.job_service import BatchPrintJobService, estimate_job_timeout_seconds

    settings.MEDIA_ROOT = tmp_path / "media"
    rule_service = MagicMock()
    rule_service.find_target.return_value = None
    file_prepare_service = MagicMock()
    file_prepare_service.get_capability_snapshot.return_value = {}
    preset_discovery_service = MagicMock()
    service = BatchPrintJobService(
        rule_service=rule_service,
        preset_discovery_service=preset_discovery_service,
        file_prepare_service=file_prepare_service,
        print_executor_service=MagicMock(),
    )

    upload = SimpleUploadedFile("起诉状.pdf", b"%PDF-1.4\n", content_type="application/pdf")
    submission = MagicMock()
    submission.submit.return_value = "task-xyz"
    with patch("apps.batch_printing.services.job.job_service.build_task_submission_service", return_value=submission):
        job = service.create_job(files=[upload])

    assert submission.submit.call_args.kwargs["timeout"] == estimate_job_timeout_seconds(1)
    assert job.task_id == "task-xyz"
    assert job.total_count == 1


def test_定时注册幂等且指向巡检入口():
    from django_q.models import Schedule

    from apps.batch_printing.services.job.recovery import (
        RECOVERY_FUNC,
        RECOVERY_INTERVAL_MINUTES,
        RECOVERY_SCHEDULE_NAME,
        register_recovery_schedule,
    )

    Schedule.objects.filter(name=RECOVERY_SCHEDULE_NAME).delete()
    register_recovery_schedule()
    entry = Schedule.objects.get(name=RECOVERY_SCHEDULE_NAME)
    assert entry.func == RECOVERY_FUNC
    assert entry.minutes == RECOVERY_INTERVAL_MINUTES

    register_recovery_schedule()
    assert Schedule.objects.filter(name=RECOVERY_SCHEDULE_NAME).count() == 1


def test_进度回写显式刷新心跳():
    """`execute_job` 的进度 `.update()` 必须带 updated_at，否则活任务会被 sweep 判死。"""
    from apps.batch_printing.models import BatchPrintItem, BatchPrintJob, BatchPrintJobStatus
    from apps.batch_printing.services.job.job_service import BatchPrintJobService

    job = BatchPrintJob.objects.create(status=BatchPrintJobStatus.PENDING, total_count=1)
    BatchPrintItem.objects.create(
        job=job,
        order=1,
        source_original_name="材料1.pdf",
        source_relpath=f"batch_printing/jobs/{job.id}/source/001_材料1.pdf",
        file_type="pdf",
    )
    before = timezone.now() - timedelta(minutes=200)
    BatchPrintJob.objects.filter(id=job.id).update(updated_at=before)

    service = BatchPrintJobService(
        rule_service=MagicMock(),
        preset_discovery_service=MagicMock(),
        file_prepare_service=MagicMock(),
        print_executor_service=MagicMock(),
    )
    service.execute_job(job_id=job.id)

    job.refresh_from_db()
    assert job.status == BatchPrintJobStatus.FAILED
    assert job.updated_at > before
