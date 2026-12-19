"""sms 提交 received_at 时区归一化测试（naive 时间不得把同一送达算成两条）。

幂等键的时间窗桶由 ``datetime.timestamp()`` 取整：aware 时间按自身时区取 epoch，
naive 时间按**进程 OS 时区**取 epoch，而落库时 Django 按 ``settings.TIME_ZONE``
（Asia/Shanghai）猜。两个时区来源不同源，进程时区≠Asia/Shanghai（UTC 的 CI runner、
非容器本机）时，同一条送达用 naive 与 aware 两种写法提交会落进相差 8 小时的两个桶。
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from apps.automation.models import CourtSMS
from apps.automation.services.sms.court_sms_service import CourtSMSService

# 与 settings.TIME_ZONE 同值：naive 时间应被按它补齐时区
DEFAULT_TZ = ZoneInfo("Asia/Shanghai")


@pytest.fixture
def utc_process_tz() -> Iterator[None]:
    """把进程 OS 时区临时切到 UTC，复现「进程时区 ≠ settings.TIME_ZONE」的主机。"""
    original = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    try:
        yield
    finally:
        if original is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = original
        time.tzset()


@pytest.mark.django_db
def test_naive_and_aware_same_wall_clock_hit_same_dedup_bucket(
    utc_process_tz: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同一送达用 naive 与 aware 各提交一次：必须落进同一去重桶、只留一条记录。"""
    monkeypatch.setattr("apps.automation.services.sms.court_sms_service.submit_task", lambda *a, **k: "task-tz")
    content = "【测试法院】时区归一化去重"

    first = CourtSMSService().submit_sms(content, received_at=datetime(2026, 1, 5, 10, 0, 0))
    second = CourtSMSService().submit_sms(content, received_at=datetime(2026, 1, 5, 10, 0, 0, tzinfo=DEFAULT_TZ))

    assert second.pk == first.pk
    assert CourtSMS.objects.filter(content=content).count() == 1
