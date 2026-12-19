"""ScraperTask 状态 hook 必须在事务提交后才入队（transaction.on_commit）。

AFTER_UPDATE hook 跑在 save() 生命周期内；若调用方把 save() 包在 transaction.atomic()
里（pytest 的 django_db、将来 admin/usecase 包事务），同步 submit_task 会让 worker 在
事务提交前读库，读到的还是旧 status，handle_scraper_task_status_change 首行即早退，
CourtSMS 永久卡在 DOWNLOADING/MATCHING。
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from apps.automation.models import ScraperTask, ScraperTaskStatus, ScraperTaskType

_WORKER = "apps.automation.workers.court_sms_tasks.handle_scraper_task_status_change"


@pytest.mark.django_db
@pytest.mark.parametrize("status", [ScraperTaskStatus.SUCCESS, ScraperTaskStatus.FAILED])
def test_status_hook_enqueues_only_after_commit(status: str, django_capture_on_commit_callbacks: object) -> None:
    task = ScraperTask.objects.create(task_type=ScraperTaskType.COURT_DOCUMENT, url="https://example.com/court")

    with patch("apps.core.tasking.submit_task", return_value="queue-id") as mock_submit:
        with django_capture_on_commit_callbacks(execute=False) as callbacks:  # type: ignore[attr-defined]
            task.status = status
            task.save()

        assert mock_submit.call_count == 0, "状态 hook 不得在 save() 内同步入队"

        # django-lifecycle 自己也会注册一个状态重置回调，所以不校验回调个数，
        # 只校验「保存时不入队、提交后恰好入队一次」。
        for callback in callbacks:
            callback()

    mock_submit.assert_called_once_with(_WORKER, task.id, task_name=f"scraper_sms_flow_{task.id}")
