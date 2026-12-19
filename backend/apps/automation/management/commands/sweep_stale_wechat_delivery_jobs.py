"""管理命令：收口卡在 `RUNNING` 的微信（本机）投递僵尸行

worker 在投递窗口内被 SIGKILL / 机器重启时 `wechat_tasks._mark_entry_failure` 不会执行，
该行永远停在 `RUNNING`，并长期占住 `idempotency_key`（provider 的去重会把同内容重发当成
「已入队」吞掉）。这里把超过预算的 `RUNNING` 收口为 `UNCERTAIN`「可能已发送」——与 helper
超时、退出码 5 同一条语义：只能人工核对微信后再决定是否重投，绝不自动重投。

用法: `python manage.py sweep_stale_wechat_delivery_jobs`
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.automation.models import WeChatDeliveryJob

logger = logging.getLogger("apps.automation")

#: 判死预算：认领后 helper 最坏耗时 = 发送超时 180s + 忙重试 3×5s + 最小间隔，15 分钟留足余量
DEFAULT_STALE_MINUTES = 15


def sweep_stale_running_jobs(*, stale_minutes: int = DEFAULT_STALE_MINUTES) -> list[int]:
    """把超预算（或 `started_at` 缺失）仍停在 RUNNING 的行收口为 UNCERTAIN，返回被收口的 job id（幂等）"""
    cutoff = timezone.now() - timedelta(minutes=stale_minutes)
    candidate_ids = list(
        WeChatDeliveryJob.objects.filter(status=WeChatDeliveryJob.Status.RUNNING)
        .exclude(started_at__gte=cutoff)
        .values_list("id", flat=True)
    )
    swept: list[int] = []
    for job_id in candidate_ids:
        # 带条件更新：只有仍停在 RUNNING 的一行才收口，worker 万一还活着自己写了终态就不覆盖
        updated = WeChatDeliveryJob.objects.filter(id=job_id, status=WeChatDeliveryJob.Status.RUNNING).update(
            status=WeChatDeliveryJob.Status.UNCERTAIN,
            last_error=f"worker 在投递中被强杀（{stale_minutes} 分钟无收尾）：可能已发送，请先在微信里人工核对",
            finished_at=timezone.now(),
        )
        if updated:
            swept.append(job_id)
            logger.error("微信（本机）投递僵尸行已收口为结果不明（可能已发送，需人工核对微信）: job=%s", job_id)
    return swept


class Command(BaseCommand):
    help = "把 worker 被强杀后卡在 RUNNING 的微信（本机）投递任务收口为 UNCERTAIN（可能已发送）"

    def handle(self, *args: Any, **options: Any) -> None:
        swept = sweep_stale_running_jobs()
        self.stdout.write(f"已收口 {len(swept)} 条卡在投递中的微信投递任务为 UNCERTAIN（请先核对微信）: {swept}")
