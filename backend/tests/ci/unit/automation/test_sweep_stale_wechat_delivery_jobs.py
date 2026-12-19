"""卡在 RUNNING 的微信（本机）投递僵尸行必须有收口入口（finding b-0041-f7）

worker 在投递窗口内被 SIGKILL / 机器重启时 `wechat_tasks._mark_entry_failure` 不执行，
该行只会永远停在 RUNNING；收口入口 = `manage.py sweep_stale_wechat_delivery_jobs`。
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.automation.models import WeChatDeliveryJob

_COMMAND = "sweep_stale_wechat_delivery_jobs"


@pytest.mark.django_db
class TestSweepStaleWeChatDeliveryJobs:
    def test_stale_running_job_becomes_uncertain_while_fresh_one_stays(self) -> None:
        stale = WeChatDeliveryJob.objects.create(
            chat_name="测试会话A",
            status=WeChatDeliveryJob.Status.RUNNING,
            attempts=1,
            started_at=timezone.now() - timedelta(minutes=30),
        )
        fresh = WeChatDeliveryJob.objects.create(
            chat_name="测试会话B",
            status=WeChatDeliveryJob.Status.RUNNING,
            attempts=1,
            started_at=timezone.now() - timedelta(minutes=1),
        )

        call_command(_COMMAND)

        stale.refresh_from_db()
        fresh.refresh_from_db()
        assert stale.status == WeChatDeliveryJob.Status.UNCERTAIN
        assert "可能已发送" in stale.last_error
        assert stale.finished_at is not None
        assert fresh.status == WeChatDeliveryJob.Status.RUNNING
        assert fresh.finished_at is None

    def test_running_job_without_started_at_is_swept(self) -> None:
        job = WeChatDeliveryJob.objects.create(
            chat_name="测试会话C", status=WeChatDeliveryJob.Status.RUNNING, started_at=None
        )

        call_command(_COMMAND)

        job.refresh_from_db()
        assert job.status == WeChatDeliveryJob.Status.UNCERTAIN
