"""主动态势提醒（Proactive Counsel Nudge）纯规则打分与生成（零 IO、零 ORM、零 LLM）。

输入为 Service 层已按律师隔离、限量拉取的轻量信号；输出为统一的 Nudge 字典列表：
``{nudge_dedupe_key, category, severity, title, body, action_label, case_id, created_at}``。

规则清单（MAC-21）：
1. ``reminder_due``：提醒临期 / 逾期；
2. ``reminder_conflict``：同日多场开庭撞期；
3. ``filing_correction``：一张网立案退回补正未读未处理；
4. ``repeated_action``：``ActivityEvent`` 连续 3 次重复同一机械操作。

说明：``合同约定收款节点逾期且 PaymentIntake 有疑似未认领流水`` 规则暂未启用——
``contracts`` 当前只有 ``ContractPayment``（实收）与 ``PaymentIntake``（待认领到账），
不存在「合同约定收款节点/计划」模型，无法判断节点逾期；待模型补齐后在本模块增量接入。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

#: 临期窗口：72 小时内
REMINDER_SOON_HOURS = 72
#: 撞期检测窗口：未来 14 天
HEARING_CONFLICT_DAYS = 14
#: 重复操作判定：连续相同签名次数阈值与时间跨度
REPEATED_ACTION_THRESHOLD = 3
REPEATED_ACTION_WINDOW_MINUTES = 30
#: 单次返回上限（保持轻量）
MAX_NUDGE_COUNT = 20

_SEVERITY_WEIGHTS: dict[str, int] = {"high": 3, "medium": 2, "low": 1}
_CATEGORY_PRIORITY: dict[str, int] = {
    "filing_correction": 0,
    "reminder_conflict": 1,
    "reminder_due": 2,
    "repeated_action": 3,
}


@dataclass(frozen=True)
class ReminderSignal:
    """提醒查询行（``due_at`` 已转为本地时区）。"""

    id: int
    reminder_type: str
    content: str
    due_at: datetime
    case_id: int | None = None
    contract_id: int | None = None


@dataclass(frozen=True)
class ActivitySignal:
    """活动事件查询行（按时间倒序传入，``created_at`` 已转本地时区）。"""

    kind: str
    action: str
    route: str
    case_id: int | None
    created_at: datetime


def _truncate(text: str, limit: int) -> str:
    raw = " ".join(str(text or "").split())
    if len(raw) <= limit:
        return raw
    return raw[: max(0, limit - 1)] + "…"


def _make_nudge(
    *,
    dedupe_key: str,
    category: str,
    severity: str,
    title: str,
    body: str,
    action_label: str,
    case_id: int | None,
    created_at: datetime,
) -> dict[str, Any]:
    return {
        "nudge_dedupe_key": dedupe_key,
        "category": category,
        "severity": severity,
        "title": title,
        "body": body,
        "action_label": action_label,
        "case_id": case_id,
        "created_at": created_at.isoformat(),
    }


def build_reminder_nudges(
    reminders: Sequence[ReminderSignal],
    *,
    now: datetime,
    soon_hours: int = REMINDER_SOON_HOURS,
    conflict_days: int = HEARING_CONFLICT_DAYS,
) -> list[dict[str, Any]]:
    """生成提醒临期/逾期与同日开庭撞期两类 Nudge。"""
    nudges: list[dict[str, Any]] = []
    soon_cutoff = now + timedelta(hours=soon_hours)
    day_cutoff = now + timedelta(hours=24)
    conflict_cutoff = now + timedelta(days=conflict_days)

    for item in reminders:
        if item.due_at > soon_cutoff:
            continue
        overdue = item.due_at < now
        severity = "high" if (overdue or item.due_at <= day_cutoff) else "medium"
        content = _truncate(item.content or "未命名提醒", 60)
        due_text = item.due_at.strftime("%m-%d %H:%M")
        if overdue:
            title = f"已逾期：{content}"
            body = f"到期时间 {due_text}，请确认是否已处理。"
        else:
            hours_left = max(0, int((item.due_at - now).total_seconds() // 3600))
            title = f"即将到期：{content}"
            body = f"将于 {due_text} 到期（约 {hours_left} 小时后）。"
        nudges.append(
            _make_nudge(
                dedupe_key=f"reminder_due:{item.id}:{item.due_at.isoformat()}",
                category="reminder_due",
                severity=severity,
                title=title,
                body=body,
                action_label="查看提醒",
                case_id=item.case_id,
                created_at=item.due_at,
            )
        )

    hearings_by_day: dict[date, list[ReminderSignal]] = {}
    for item in reminders:
        if item.reminder_type != "hearing":
            continue
        if item.due_at < now or item.due_at > conflict_cutoff:
            continue
        hearings_by_day.setdefault(item.due_at.date(), []).append(item)

    for day in sorted(hearings_by_day):
        group = sorted(hearings_by_day[day], key=lambda r: (r.due_at, r.id))
        if len(group) < 2:
            continue
        summary = "；".join(f"{r.due_at.strftime('%H:%M')} {_truncate(r.content, 24)}" for r in group[:4])
        case_ids = {r.case_id for r in group}
        case_id = next(iter(case_ids)) if len(case_ids) == 1 and None not in case_ids else None
        nudges.append(
            _make_nudge(
                dedupe_key=f"reminder_conflict:{day.isoformat()}",
                category="reminder_conflict",
                severity="high",
                title=f"{day.strftime('%m月%d日')}有 {len(group)} 场开庭时间撞期",
                body=f"当日安排：{summary}。请确认是否需要申请延期开庭或调整出庭安排。",
                action_label="查看日程",
                case_id=case_id,
                created_at=group[0].due_at,
            )
        )

    return nudges


def build_filing_correction_nudges(
    *,
    unread_count: int,
    latest_received_at: datetime | None,
    now: datetime,
) -> list[dict[str, Any]]:
    """生成「一张网立案退回补正未处理」Nudge（未读计数 > 0 时只产出一条）。"""
    if unread_count <= 0:
        return []
    return [
        _make_nudge(
            dedupe_key="filing_correction_unread",
            category="filing_correction",
            severity="high",
            title=f"{unread_count} 条立案退回补正未处理",
            body="一张网发来立案退回补正/不予立案通知，请及时补正或确认，避免影响立案进度。",
            action_label="去处理",
            case_id=None,
            created_at=latest_received_at or now,
        )
    ]


def _activity_signature(event: ActivitySignal) -> str:
    return (event.action or event.route or "").strip()


def build_repeated_action_nudges(
    *,
    events: Sequence[ActivitySignal],
    now: datetime,
    repeat_threshold: int = REPEATED_ACTION_THRESHOLD,
    window_minutes: int = REPEATED_ACTION_WINDOW_MINUTES,
) -> list[dict[str, Any]]:
    """检测最近事件流中「连续 N 次相同机械操作」模式（events 须按时间倒序）。"""
    if repeat_threshold < 2 or not events:
        return []
    window = timedelta(minutes=window_minutes)

    index = 0
    while index < len(events):
        signature = _activity_signature(events[index])
        end = index
        while end + 1 < len(events) and _activity_signature(events[end + 1]) == signature:
            end += 1
        run = list(events[index : end + 1])
        index = end + 1
        if not signature or len(run) < repeat_threshold:
            continue
        if run[0].created_at - run[-1].created_at > window:
            continue
        if run[0].created_at - now > timedelta(minutes=1):
            continue
        case_ids = {event.case_id for event in run}
        case_id = next(iter(case_ids)) if len(case_ids) == 1 else None
        display = _truncate(signature, 60)
        return [
            _make_nudge(
                dedupe_key=f"repeated_action:{signature[:80]}:{case_id or 0}",
                category="repeated_action",
                severity="low",
                title="检测到重复操作模式",
                body=f"最近连续 {len(run)} 次执行相同操作「{display}」，可以交给 Copilot 一键处理。",
                action_label="查看",
                case_id=case_id,
                created_at=run[0].created_at,
            )
        ]
    return []


def rank_nudges(
    nudges: Sequence[Mapping[str, Any]],
    *,
    limit: int = MAX_NUDGE_COUNT,
) -> list[dict[str, Any]]:
    """按 dedupe_key 去重并按「严重度 → 类别优先级 → 时间倒序」打分排序。"""
    deduped: dict[str, dict[str, Any]] = {}
    for raw in nudges:
        key = str(raw.get("nudge_dedupe_key") or "")
        if not key or key in deduped:
            continue
        deduped[key] = dict(raw)
    ordered = list(deduped.values())
    ordered.sort(key=lambda item: str(item.get("created_at") or ""), reverse=True)
    ordered.sort(
        key=lambda item: (
            -_SEVERITY_WEIGHTS.get(str(item.get("severity") or ""), 0),
            _CATEGORY_PRIORITY.get(str(item.get("category") or ""), 99),
        )
    )
    bounded = max(1, limit)
    return ordered[:bounded]
