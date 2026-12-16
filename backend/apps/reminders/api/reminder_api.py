"""API endpoints."""

from __future__ import annotations

from typing import Any

from django.http import HttpResponse
from ninja import Router

from apps.core.api.schema_utils import schema_to_update_dict
from apps.core.security import get_request_access_context
from apps.core.security.access_context import AccessContext

from ..schemas import (
    CalendarEventItemOut,
    CalendarMonthOut,
    CalendarStatsOut,
    ParsedReminderOut,
    ParseReminderIn,
    ReminderCompleteIn,
    ReminderCompleteOut,
    ReminderDeleteIn,
    ReminderDeleteOut,
    ReminderIn,
    ReminderOut,
    ReminderTypeItem,
    ReminderUpdate,
    TargetOptionsOut,
    list_reminder_types,
)
from ..services.wiring import get_reminder_service

router = Router()


def _get_reminder_service() -> Any:
    """工厂函数：获取 ReminderService 实例。"""
    return get_reminder_service()


def _ensure_target_access(
    ctx: AccessContext,
    contract_id: int | None = None,
    case_id: int | None = None,
    case_log_id: int | None = None,
) -> None:
    """验证用户对提醒关联实体（合同/案件/案件日志）的访问权限。"""
    if case_id is not None:
        from apps.cases.services.case.case_access_policy import CaseAccessPolicy

        CaseAccessPolicy().ensure_access_ctx(case_id=case_id, ctx=ctx)
    elif contract_id is not None:
        from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

        ContractAccessPolicy().ensure_access(
            contract_id=contract_id,
            user=ctx.user,
            org_access=ctx.org_access,
            perm_open_access=ctx.perm_open_access,
        )
    elif case_log_id is not None:
        from apps.cases.services.case.case_access_policy import CaseAccessPolicy

        # 案件日志 → 案件的定位查询已下沉至 CaseAccessPolicy（日志不存在则跳过）
        CaseAccessPolicy().ensure_case_log_access_ctx(case_log_id=case_log_id, ctx=ctx)


def _ensure_reminder_writable(ctx: AccessContext, reminder: Any) -> None:
    """提醒写权限（安全审计 M-1）：改 / 勾完成用。

    全局提醒（三个关联字段全空）是团队共享的：任何人可读，但改收敛到
    创建人与管理员。历史上此类提醒不走 _ensure_target_access（无关联对象
    可校验），任何登录用户都能改删全所任何人的全局提醒。

    关联了对象的提醒仍由 _ensure_target_access 决定，本函数直接放行——
    同案同事要能勾完成、改时间。删除另走 _ensure_reminder_deletable。
    """
    from ..services.reminder_access import ensure_can_write_reminder

    ensure_can_write_reminder(ctx.user, reminder)


def _ensure_reminder_deletable(ctx: AccessContext, reminder: Any) -> None:
    """提醒删除权限：仅创建人与管理员，不论是否关联案件 / 合同。

    删除不可逆，口径比写更严——A 律师不能删 B 律师建的日程，即使两人同在
    一个案件。调用方仍先过 _ensure_target_access（看不见的更不能删）。
    """
    from ..services.reminder_access import ensure_can_delete_reminder

    ensure_can_delete_reminder(ctx.user, reminder)


@router.post("/parse", response=list[ParsedReminderOut])
def parse_reminders(request: Any, payload: ParseReminderIn) -> list[ParsedReminderOut]:  # pragma: no cover
    """从文本中解析提醒事项。"""
    from ..services.reminder_parser_service import parse_reminders_from_text

    results = parse_reminders_from_text(payload.text)
    return [
        ParsedReminderOut(
            content=r.content,
            reminder_type=r.reminder_type,
            reminder_type_label=r.reminder_type_label,
            due_at=r.due_at,
            source_text=r.source_text,
        )
        for r in results
    ]


@router.get("/list", response=list[ReminderOut])
def list_reminders(  # pragma: no cover
    request: Any,
    contract_id: int | None = None,
    case_id: int | None = None,
    case_log_id: int | None = None,
) -> Any:
    ctx = get_request_access_context(request)
    _ensure_target_access(ctx, contract_id=contract_id, case_id=case_id, case_log_id=case_log_id)
    qs = _get_reminder_service().list_reminders(
        contract_id=contract_id,
        case_id=case_id,
        case_log_id=case_log_id,
    )
    if contract_id is None and case_id is None and case_log_id is None:
        # 安全审计（2026-10-19）：无过滤分支此前返回全库提醒；收敛为与日历同口径的
        # 可视范围（可见案件/合同 + 本人创建的全局提醒，管理员全量）
        from apps.reminders.services.reminder_read_scope import scope_reminders_for_context

        qs = scope_reminders_for_context(qs, ctx)
    return qs


@router.post("/create", response=ReminderOut)
def create_reminder(request: Any, payload: ReminderIn) -> Any:  # pragma: no cover
    ctx = get_request_access_context(request)
    _ensure_target_access(
        ctx, contract_id=payload.contract_id, case_id=payload.case_id, case_log_id=payload.case_log_id
    )
    return _get_reminder_service().create_reminder(
        contract_id=payload.contract_id,
        case_id=payload.case_id,
        case_log_id=payload.case_log_id,
        reminder_type=payload.reminder_type,
        content=payload.content,
        due_at=payload.due_at,
        metadata=payload.metadata,
        created_by=ctx.user,
    )


# 注意:/types、/target-options、/complete 必须在 /{reminder_id} 之前,否则会被当作 reminder_id 参数
@router.get("/types", response=list[ReminderTypeItem])
def get_types(request: Any) -> Any:  # pragma: no cover
    return list_reminder_types()


@router.get("/target-options", response=TargetOptionsOut)
def get_target_options(request: Any, q: str = "") -> Any:  # pragma: no cover
    """获取合同/案件/案件日志的关联选项，用于提醒表单的关联选择。

    安全审计：按查询用户过滤（合同/案件走各自 AccessPolicy，案件日志随案件）。
    """
    from ..services.target_query import get_target_options

    ctx = get_request_access_context(request)
    return get_target_options(keyword=q, ctx=ctx)


@router.get("/calendar", response=CalendarMonthOut)
def get_calendar_month(
    request: Any,
    year: int = 0,
    month: int = 0,
) -> Any:  # pragma: no cover
    """按月日历视图（首页工作台 / 前端日历）。

    返回「日 → 事件」与工作台统计。同一庭审被多次同步的情况已由后端合并，
    统计口径也按合并后计算——前端不要再自行合并或计数，否则两边会不一致。

    安全审计：按查询用户过滤（关联案件/合同走 AccessPolicy，
    个人提醒创建者本人+管理员可见），与 /list 口径一致。
    """
    from django.utils import timezone

    from ..services.calendar_month_service import CalendarMonthService

    today = timezone.localdate()
    view_year = year if year >= 1000 else today.year
    view_month = month if 1 <= month <= 12 else today.month

    ctx = get_request_access_context(request)
    service = CalendarMonthService()
    view = service.build_month(year=view_year, month=view_month, ctx=ctx)

    def to_out(item: Any) -> CalendarEventItemOut:
        return CalendarEventItemOut(
            id=item.id,
            kind=item.kind,
            kind_label=item.kind_label,
            title=item.title,
            content=item.content,
            day=item.day,
            time=item.time,
            time_range=item.time_range,
            place=item.place,
            person=item.person,
            case_no=item.case_no,
            hearing_type=item.hearing_type,
            target_type=item.target_type,
            target_name=item.target_name,
            case_id=item.case_id,
            is_today=item.is_today,
            is_overdue=item.is_overdue,
            reminder_type=item.reminder_type,
            is_completed=item.is_completed,
            members=item.members,
            member_ids=item.member_ids,
            can_delete=item.can_delete,
            can_edit=item.can_edit,
        )

    return CalendarMonthOut(
        year=view.year,
        month=view.month,
        stats=CalendarStatsOut(**vars(view.stats)),
        days={day: [to_out(item) for item in items] for day, items in view.days.items()},
    )


@router.post("/complete", response=ReminderCompleteOut)
def complete_reminders(request: Any, payload: ReminderCompleteIn) -> Any:  # pragma: no cover
    """批量标记提醒完成 / 取消完成（日历勾选）。

    一条日历事件可能由同一庭审的多条同步记录合并而成，前端勾选
    带全部 member_ids 过来，一次请求保持原子。
    """
    ctx = get_request_access_context(request)
    service = _get_reminder_service()
    for existing in service.list_reminders_by_ids(payload.reminder_ids):
        _ensure_target_access(
            ctx,
            contract_id=existing.contract_id,
            case_id=existing.case_id,
            case_log_id=existing.case_log_id,
        )
        _ensure_reminder_writable(ctx, existing)
    updated = service.set_completed(payload.reminder_ids, completed=payload.is_completed, user=ctx.user)
    return ReminderCompleteOut(updated=updated)


@router.post("/delete", response=ReminderDeleteOut)
def delete_reminders(request: Any, payload: ReminderDeleteIn) -> Any:  # pragma: no cover
    """批量删除提醒（日历事件删除）。

    合并事件带全部 member_ids 过来，一次请求保持原子。口径与单条 DELETE
    一致：仅创建人与管理员可删，任一条不满足整批 403、一条不删。
    """
    ctx = get_request_access_context(request)
    service = _get_reminder_service()
    for existing in service.list_reminders_by_ids(payload.reminder_ids):
        _ensure_target_access(
            ctx,
            contract_id=existing.contract_id,
            case_id=existing.case_id,
            case_log_id=existing.case_log_id,
        )
        _ensure_reminder_deletable(ctx, existing)
    deleted = service.delete_reminders(payload.reminder_ids)
    return ReminderDeleteOut(deleted=deleted)


@router.get("/{reminder_id}", response=ReminderOut)
def get_reminder(request: Any, reminder_id: int) -> Any:  # pragma: no cover
    reminder = _get_reminder_service().get_reminder(reminder_id, select_related=True)
    ctx = get_request_access_context(request)
    _ensure_target_access(
        ctx,
        contract_id=reminder.contract_id,
        case_id=reminder.case_id,
        case_log_id=reminder.case_log_id,
    )
    if reminder.is_global:
        # 安全审计 B250-01：全局提醒三关联全空，_ensure_target_access 是空操作；
        # 读权限必须与 /list、日历同口径（创建人本人 / 管理员）。
        from apps.core.exceptions import PermissionDenied

        from ..models import Reminder
        from ..services.reminder_read_scope import scope_reminders_for_context

        if not scope_reminders_for_context(Reminder.objects.filter(pk=reminder.pk), ctx).exists():
            raise PermissionDenied(message="无权限查看该提醒", code="REMINDER_ACCESS_DENIED")
    return reminder


@router.put("/{reminder_id}", response=ReminderOut)
def update_reminder(request: Any, reminder_id: int, payload: ReminderUpdate) -> Any:  # pragma: no cover
    existing = _get_reminder_service().get_reminder(reminder_id)
    ctx = get_request_access_context(request)
    _ensure_target_access(
        ctx,
        contract_id=existing.contract_id,
        case_id=existing.case_id,
        case_log_id=existing.case_log_id,
    )
    _ensure_reminder_writable(ctx, existing)
    data = schema_to_update_dict(payload)
    # S42-18（2026-11-23 二轮审计）：上面只校验了**原**关联对象的访问权，而
    # ReminderUpdate 允许改 contract_id / case_id / case_log_id，于是任何能改自己
    # 提醒的人都能把提醒改挂到他人案件/合同（水平越权写）。现在新绑定目标也过同一道
    # 访问校验（未传的字段不在 data 里，仍由上面按旧关联对象判定）。
    _ensure_target_access(
        ctx,
        contract_id=data.get("contract_id"),
        case_id=data.get("case_id"),
        case_log_id=data.get("case_log_id"),
    )
    return _get_reminder_service().update_reminder(reminder_id, data)


@router.delete("/{reminder_id}")
def delete_reminder(request: Any, reminder_id: int) -> HttpResponse:  # pragma: no cover
    existing = _get_reminder_service().get_reminder(reminder_id)
    ctx = get_request_access_context(request)
    _ensure_target_access(
        ctx,
        contract_id=existing.contract_id,
        case_id=existing.case_id,
        case_log_id=existing.case_log_id,
    )
    _ensure_reminder_deletable(ctx, existing)
    _get_reminder_service().delete_reminder(reminder_id)
    return HttpResponse(status=204)
