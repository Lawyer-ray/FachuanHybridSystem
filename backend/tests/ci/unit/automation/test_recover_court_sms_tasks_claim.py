"""恢复命令对同一条短信只能入队一次（b-0040-f3：缺少原子认领，重复执行重复入队）。"""

from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.utils import timezone

from apps.automation.management.commands.recover_court_sms_tasks import Command, _recovery_claim_key
from apps.automation.models import CourtSMSStatus


def test_repeated_recovery_enqueues_same_pending_sms_only_once() -> None:
    sms = MagicMock(id=7, status=CourtSMSStatus.PENDING)
    cache.delete(_recovery_claim_key(sms.id))  # LocMem 缓存跨用例存活，先清一次

    max_age = timezone.now() - timedelta(hours=24)
    with (
        patch("apps.automation.models.CourtSMS") as mock_model,
        patch("apps.core.tasking.submit_task") as mock_submit,
    ):
        # 实际链路 filter(...) → select_related("scraper_task") → order_by(...)：
        # 只接 filter→order_by 的话迭代到的是 select_related 的 MagicMock（空），
        # recovered_count 恒 0。
        mock_model.objects.filter.return_value.select_related.return_value.order_by.return_value = [sms]
        cmd = Command()
        assert cmd._recover_incomplete_tasks(max_age, verbose=False) == 1
        assert cmd._recover_incomplete_tasks(max_age, verbose=False) == 0
        assert mock_submit.call_count == 1
