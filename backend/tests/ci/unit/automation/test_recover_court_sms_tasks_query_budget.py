"""recover_court_sms_tasks 恢复遍历的查询预算（DB 层验证）。

`test_recover_court_sms_tasks_coverage.py` 全用 MagicMock 绕开 ORM，测不出「遍历未完成
短信时逐行访问 sms.scraper_task」的 N+1。此处 ScraperTask 取 RUNNING，让
_recover_single_downloading 走「还在下载中，跳过」分支（循环内无写查询），
SQL 条数只反映读取侧；`submit_task` 被 patch，避免真往 django-q 推任务。
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.automation.models import CourtSMS, CourtSMSStatus, ScraperTask, ScraperTaskStatus, ScraperTaskType

_ROWS = 3


@pytest.mark.django_db
def test_recover_incomplete_tasks_prefetches_scraper_task() -> None:
    from apps.automation.management.commands.recover_court_sms_tasks import Command

    for i in range(_ROWS):
        task = ScraperTask.objects.create(
            task_type=ScraperTaskType.COURT_DOCUMENT,
            status=ScraperTaskStatus.RUNNING,
            url=f"https://example.invalid/case/{i}",
        )
        CourtSMS.objects.create(
            content=f"测试短信 {i}",
            received_at=timezone.now(),
            status=CourtSMSStatus.DOWNLOADING,
            scraper_task=task,
        )

    with patch("apps.core.tasking.submit_task"), CaptureQueriesContext(connection) as ctx:
        recovered = Command()._recover_incomplete_tasks(timezone.now() - timedelta(hours=24), verbose=False)

    # 连接级配置语句（statement_timeout 中间件的 set_config 等）不属业务查询预算
    business = [
        q["sql"] for q in ctx.captured_queries if not q["sql"].lstrip().upper().startswith(("SELECT SET", "SET "))
    ]
    assert recovered == 0  # 全部还在下载中，跳过
    assert len(business) == 1, f"恢复遍历 {len(business)} 条 SQL（应为 1 条），N+1 复发：{business}"
