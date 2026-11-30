"""ContractOaBackfillBot 模型单元测试。

锁两类约束：
- 字段默认值（间隔 1440 分钟 / 默认启用 / 失败计数 0 / 摘要空字典）——服务层
  直接依赖这些默认值判断"要不要跑、跑了多久、是不是刚失败过"
- 一个律师一个机器人（`owner` 唯一）与 owner 删除级联——唯一约束是防"同一 OA
  账号跑两个机器人互相抢会话"的最后一道，绕过 service 直写也必须被拒
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.contracts.models import ContractOaBackfillBot
from apps.organization.models import Lawyer
from apps.testing.factories import LawyerFactory


def _create_bot(owner: Lawyer, **overrides: Any) -> ContractOaBackfillBot:
    """建机器人：`watch_since` 是唯一必填的运行参数，其余全部走模型默认值。"""
    fields: dict[str, Any] = {"owner": owner, "watch_since": timezone.now() - timedelta(days=1)}
    fields.update(overrides)
    return ContractOaBackfillBot.objects.create(**fields)


@pytest.mark.django_db
class TestContractOaBackfillBotDefaults:
    def test_default_interval_minutes_is_one_day(self) -> None:
        bot = _create_bot(LawyerFactory())
        assert bot.interval_minutes == 1440

    def test_enabled_by_default(self) -> None:
        bot = _create_bot(LawyerFactory())
        assert bot.is_enabled is True

    def test_consecutive_failures_starts_at_zero(self) -> None:
        bot = _create_bot(LawyerFactory())
        assert bot.consecutive_failures == 0

    def test_last_summary_starts_empty(self) -> None:
        bot = _create_bot(LawyerFactory())
        bot.refresh_from_db()
        assert bot.last_summary == {}


@pytest.mark.django_db
class TestContractOaBackfillBotOwner:
    def test_str_contains_id_and_owner_id(self) -> None:
        owner = LawyerFactory()
        bot = _create_bot(owner)
        result = str(bot)
        assert f"#{bot.id}" in result
        assert f"owner={owner.id}" in result

    def test_second_bot_for_same_owner_rejected(self) -> None:
        owner = LawyerFactory()
        _create_bot(owner)
        with pytest.raises(IntegrityError):
            with transaction.atomic():
                _create_bot(owner)

    def test_owner_delete_cascades(self) -> None:
        owner = LawyerFactory()
        bot = _create_bot(owner)
        owner.delete()
        assert not ContractOaBackfillBot.objects.filter(pk=bot.pk).exists()


@pytest.mark.django_db
class TestContractOaBackfillBotWatchSince:
    def test_watch_since_round_trips(self) -> None:
        watch_since = timezone.now() - timedelta(days=7)
        bot = _create_bot(LawyerFactory(), watch_since=watch_since)
        stored = ContractOaBackfillBot.objects.get(pk=bot.pk)
        assert stored.watch_since == watch_since

    def test_query_by_watch_since_range(self) -> None:
        """时间起点是合同侧闸门的比较基准，必须能按范围筛出该跑的机器人。"""
        now = timezone.now()
        recent = _create_bot(LawyerFactory(), watch_since=now - timedelta(days=1))
        _create_bot(LawyerFactory(), watch_since=now - timedelta(days=30))
        matched = ContractOaBackfillBot.objects.filter(watch_since__gte=now - timedelta(days=7))
        assert list(matched.values_list("pk", flat=True)) == [recent.pk]
