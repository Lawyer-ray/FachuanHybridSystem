"""主动态势（GET /api/v1/insight/nudges）服务：轻量只读聚合，零 LLM。

性能约束（P95 < 15ms 目标）：
- 全部为索引友好查询，单次请求固定 **3 条 SQL**（提醒 1、立案补正 1、活动事件 1）；
- 行数硬上限：提醒 100 行、活动事件 30 行，立案补正只做 ``COUNT/MAX`` 聚合不拉正文；
- 严格按 ``lawyer_id`` 隔离：提醒只看「本人创建 / 所属案件 / 所属合同」；
  立案退回补正只看本人账号凭证来源或本人上传；活动事件只看 ``lawyer_id`` 本人。

未启用规则：合同约定收款节点逾期且 `PaymentIntake` 有疑似未认领流水 —— `contracts`
当前没有「收款节点/收款计划」模型（只有实收 `ContractPayment` 与待认领 `PaymentIntake`），
无可判定的节点到期日，故按 MAC-21 规格跳过，待模型补齐后在 ``nudge_rules`` 增量接入。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from django.apps import apps as django_apps
from django.db.models import Count, Max, Q
from django.utils import timezone

from .nudge_rules import (
    ActivitySignal,
    ReminderSignal,
    build_filing_correction_nudges,
    build_reminder_nudges,
    build_repeated_action_nudges,
    rank_nudges,
)

logger = logging.getLogger("apps.insight")

#: 提醒回看/前瞻窗口与行数上限
REMINDER_LOOKBACK_DAYS = 7
REMINDER_LOOKAHEAD_DAYS = 14
REMINDER_ROW_LIMIT = 100
#: 活动事件拉取条数上限（足够识别连续 3 次重复模式）
ACTIVITY_ROW_LIMIT = 30


def list_lawyer_nudges(*, lawyer_id: int, now: datetime | None = None) -> list[dict[str, Any]]:
    """聚合当前律师的主动态势 Nudge 列表（纯规则，按严重度打分排序）。"""
    current = _localize(now) if now is not None else timezone.localtime()
    reminders = _load_reminder_signals(lawyer_id=lawyer_id, now=current)
    unread_count, latest_received_at = _load_filing_correction_summary(lawyer_id=lawyer_id)
    activities = _load_activity_signals(lawyer_id=lawyer_id)

    nudges: list[dict[str, Any]] = []
    nudges.extend(build_reminder_nudges(reminders, now=current))
    nudges.extend(
        build_filing_correction_nudges(
            unread_count=unread_count,
            latest_received_at=latest_received_at,
            now=current,
        )
    )
    nudges.extend(build_repeated_action_nudges(events=activities, now=current))
    return rank_nudges(nudges)


def _localize(value: datetime) -> datetime:
    if timezone.is_naive(value):
        return timezone.make_aware(value, timezone.get_current_timezone())
    return timezone.localtime(value)


def _load_reminder_signals(*, lawyer_id: int, now: datetime) -> list[ReminderSignal]:
    reminder_model = django_apps.get_model("reminders", "Reminder")
    case_assignment_model = django_apps.get_model("cases", "CaseAssignment")
    contract_assignment_model = django_apps.get_model("contracts", "ContractAssignment")

    case_ids = case_assignment_model.objects.filter(lawyer_id=lawyer_id).values("case_id")
    contract_ids = contract_assignment_model.objects.filter(lawyer_id=lawyer_id).values("contract_id")
    scope = Q(created_by_id=lawyer_id) | Q(case_id__in=case_ids) | Q(contract_id__in=contract_ids)
    start = now - timedelta(days=REMINDER_LOOKBACK_DAYS)
    end = now + timedelta(days=REMINDER_LOOKAHEAD_DAYS)
    rows = (
        reminder_model.objects.filter(scope, is_completed=False, due_at__gte=start, due_at__lte=end)
        .order_by("due_at", "id")
        .values("id", "reminder_type", "content", "due_at", "case_id", "contract_id")[:REMINDER_ROW_LIMIT]
    )
    return [
        ReminderSignal(
            id=int(row["id"]),
            reminder_type=str(row["reminder_type"] or ""),
            content=str(row["content"] or ""),
            due_at=_localize(row["due_at"]),
            case_id=row["case_id"],
            contract_id=row["contract_id"],
        )
        for row in rows
    ]


def _load_filing_correction_summary(*, lawyer_id: int) -> tuple[int, datetime | None]:
    inbox_model = django_apps.get_model("message_hub", "InboxMessage")
    scope = Q(source__credential__lawyer_id=lawyer_id) | Q(uploaded_by_id=lawyer_id)
    agg = inbox_model.objects.filter(
        scope,
        urgency_tag="filing_correction",
        read_at__isnull=True,
    ).aggregate(unread_count=Count("id"), latest_received_at=Max("received_at"))
    latest = agg["latest_received_at"]
    return int(agg["unread_count"] or 0), (_localize(latest) if latest is not None else None)


def _load_activity_signals(*, lawyer_id: int) -> list[ActivitySignal]:
    event_model = django_apps.get_model("insight", "ActivityEvent")
    rows = (
        event_model.objects.filter(lawyer_id=lawyer_id)
        .order_by("-created_at", "-id")
        .values("kind", "action", "route", "case_id", "created_at")[:ACTIVITY_ROW_LIMIT]
    )
    return [
        ActivitySignal(
            kind=str(row["kind"] or ""),
            action=str(row["action"] or ""),
            route=str(row["route"] or ""),
            case_id=row["case_id"],
            created_at=_localize(row["created_at"]),
        )
        for row in rows
    ]
