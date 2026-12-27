"""仪表盘聚合统计 Service"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from apps.cases.models import Case
from apps.contracts.models import Contract, ContractPayment
from apps.core.models.enums import CaseStatus, SimpleCaseType
from apps.reminders.models import Reminder


class DashboardService:
    """提供仪表盘所需的聚合统计数据。"""

    def get_stats(self, ctx: Any = None) -> dict[str, Any]:
        """返回完整的仪表盘统计数据。

        ``ctx`` 默认 None（全所口径，内部/admin 调用）；传非管理员请求的
        ``AccessContext`` 时各聚合按读范围过滤（与 ``agather_payload`` 同口径，A-10）。
        """
        today = timezone.localdate()
        now = timezone.now()
        month_start = today.replace(day=1)
        trend_start = today - timedelta(days=365)

        # 1 query: Case 活跃数 + 案件类型分布（同表、同 filter）
        case_type_dist, active_case_count = _case_type_stats(ctx)

        # 1 query: Case 趋势（按月）
        case_trend = _case_trend(trend_start, ctx)

        # 1 query: Case 状态分布（全部状态）
        case_status_dist = _case_status_distribution(ctx)

        # 1 query: ContractPayment 费用（本月 + 近 12 月趋势）
        monthly_fee, fee_trend = _fee_stats(month_start, today, trend_start, ctx)

        # 1 query: Reminder 计数（overdue + today）
        reminder_counts = _reminder_counts(now, ctx)

        # 1 query: Reminder 到期列表（需要实际对象数据，无法合并）
        upcoming_reminders = _upcoming_reminders(now, ctx)

        return {
            # 总量
            "client_count": _client_count(ctx),
            "contract_count": _contract_count(ctx),
            "case_count": active_case_count,
            "monthly_fee": monthly_fee,
            # 趋势
            "case_trend": case_trend,
            "contract_trend": _contract_trend(trend_start, ctx),
            "fee_trend": fee_trend,
            # 分布
            "case_type_distribution": case_type_dist,
            "case_status_distribution": case_status_dist,
            # 提醒
            "upcoming_reminders": upcoming_reminders,
            "overdue_count": reminder_counts["overdue_count"],
            "today_count": reminder_counts["today_count"],
        }

    async def agather_payload(self, ctx: Any = None) -> dict[str, Any]:
        """并发执行 9 条聚合查询，返回仪表盘接口的 payload。

        S23-05（2026-11-23 二轮审计）：原实现把下面 9 个模块级私有查询函数直接
        import 进 ``apps/core/api/dashboard_api.py``，并发编排、Semaphore 限流与
        「哪几条查询带读范围 ctx」的口径全摊在 API 层；与此同时 service 里那句
        ``service = DashboardService()`` 一次都没被用过（全函数零 ``service.`` 调用）。
        现在并发编排与读范围口径统一收在本方法内，API 层只
        ``await service.agather_payload(ctx)``。

        读范围口径（A-10 安全审计 2026-12-27 收紧）：

        - ctx 为 None（admin/首页内部调用）、perm_open_access 或管理员 → 全所口径（行为不变）；
        - 其余登录用户 → 案件/合同/收款/提醒四类聚合全部按 ``AccessContext`` 可读范围过滤
          （``CaseAccessPolicy.filter_queryset`` / ``ContractAccessPolicy.filter_queryset`` /
          ``scope_reminders_for_context``），不再返回全所金额与全所计数；
        - 客户无行级读范围策略（``ClientAccessPolicy`` 只有功能权限），非管理员的
          ``client_count`` 固定为 0（不暴露全所客户总数，产品口径待确认）。
        """
        import asyncio

        from apps.core.infrastructure.db_workers import parallel_db

        today = timezone.localdate()
        now = timezone.now()
        month_start = today.replace(day=1)
        trend_start = today - timedelta(days=365)

        # 限制并发线程数为 4，避免 9 线程同时抢占连接池
        sem = asyncio.Semaphore(4)

        async def _guarded(coro: Any) -> Any:
            async with sem:
                return await coro

        (
            case_type_dist_and_count,
            case_trend,
            case_status_dist,
            fee_stats,
            reminder_counts,
            upcoming_reminders,
            client_count,
            contract_count,
            contract_trend,
        ) = await asyncio.gather(
            # A-10：每个聚合都在自己的 worker 线程内按 ctx 决定是否套读范围过滤
            # （见各 ``_xxx(..., ctx)`` 的 docstring；ctx 只能是普通参数，不跨线程传 QuerySet）。
            _guarded(parallel_db(_case_type_stats)(ctx)),
            _guarded(parallel_db(_case_trend)(trend_start, ctx)),
            _guarded(parallel_db(_case_status_distribution)(ctx)),
            _guarded(parallel_db(_fee_stats)(month_start, today, trend_start, ctx)),
            _guarded(parallel_db(_reminder_counts)(now, ctx)),
            _guarded(parallel_db(_upcoming_reminders)(now, ctx)),
            _guarded(parallel_db(_client_count)(ctx)),
            _guarded(parallel_db(_contract_count)(ctx)),
            _guarded(parallel_db(_contract_trend)(trend_start, ctx)),
        )

        case_type_dist, active_case_count = case_type_dist_and_count
        monthly_fee, fee_trend = fee_stats

        return {
            "client_count": client_count,
            "contract_count": contract_count,
            "case_count": active_case_count,
            "monthly_fee": str(monthly_fee),
            "case_trend": case_trend,
            "contract_trend": contract_trend,
            "fee_trend": fee_trend,
            "case_type_distribution": case_type_dist,
            "case_status_distribution": case_status_dist,
            "upcoming_reminders": upcoming_reminders,
            "overdue_count": reminder_counts["overdue_count"],
            "today_count": reminder_counts["today_count"],
        }

    # ── 总量（独立小查询，无法合并）────────────────────────────────────────────

    # ── Case: 活跃数 + 类型分布（合并为 1 条查询）─────────────────────────────

    # ── Case 趋势（近 12 个月）────────────────────────────────────────────────

    # ── Case 状态分布 ─────────────────────────────────────────────────────────

    # ── Contract 趋势（近 12 个月）────────────────────────────────────────────

    # ── ContractPayment: 本月费用 + 费用趋势（合并为 1 条查询）────────────────

    # ── Reminder: overdue + today 计数（合并为 1 条查询）──────────────────────

    # ── Reminder 到期列表（需要实际对象数据）─────────────────────────────────


# ↓↓ 由 DashboardService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _is_full_scope(ctx: Any) -> bool:
    """仪表盘聚合是否走全所口径（A-10）。

    ``ctx is None``（admin/首页内部调用）、``perm_open_access`` 或管理员（``is_admin_user``：
    ``is_admin`` / ``is_superuser``）→ 全所口径，行为与 A-10 之前完全一致；
    其余登录用户 → 按 ``AccessContext`` 可读范围过滤（未认证 → 空集）。
    """
    from apps.core.security.admin_access import is_admin_user

    if ctx is None or getattr(ctx, "perm_open_access", False):
        return True
    user = getattr(ctx, "user", None)
    if not user or not getattr(user, "is_authenticated", False):
        return False
    return is_admin_user(user)


def _case_qs_for_ctx(qs: Any, ctx: Any) -> Any:
    """非管理员把案件 QuerySet 收窄到 ``AccessContext`` 可读范围（A-10）。

    用 ``id__in=<已过滤子查询>`` 而不是直接把策略的 ``filter_queryset`` 套在聚合 qs 上：
    策略里的 ``assignments__lawyer_id__in`` / ``extra_cases`` 带多表 join + distinct，
    直接套会让同一案件在多律师指派/多人团队下出现重复行，后续
    ``values(...).annotate(Count("id"))`` 会重复计数；子查询不污染外层 GROUP BY。
    """
    if _is_full_scope(ctx):
        return qs
    from apps.cases.models import Case
    from apps.cases.services.case.case_access_policy import CaseAccessPolicy

    visible_ids = (
        CaseAccessPolicy()
        .filter_queryset(Case.objects.all(), getattr(ctx, "user", None), getattr(ctx, "org_access", None))
        .values("id")
    )
    return qs.filter(id__in=visible_ids)


def _contract_qs_for_ctx(qs: Any, ctx: Any) -> Any:
    """非管理员把合同 QuerySet 收窄到 ``AccessContext`` 可读范围（A-10）（子查询，理由同上）。"""
    if _is_full_scope(ctx):
        return qs
    from apps.contracts.models import Contract
    from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

    visible_ids = (
        ContractAccessPolicy()
        .filter_queryset(Contract.objects.all(), getattr(ctx, "user", None), getattr(ctx, "org_access", None))
        .values("id")
    )
    return qs.filter(id__in=visible_ids)


# ↓↓ 由 DashboardService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _case_trend(start: date, ctx: Any = None) -> list[dict[str, Any]]:
    qs = _case_qs_for_ctx(Case.objects.filter(start_date__gte=start), ctx)
    qs = qs.annotate(month=TruncMonth("start_date")).values("month").annotate(count=Count("id")).order_by("month")
    return [{"month": r["month"].strftime("%Y-%m"), "count": r["count"]} for r in qs]


# ↓↓ 由 DashboardService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _case_status_distribution(ctx: Any = None) -> dict[str, int]:
    qs = _case_qs_for_ctx(Case.objects.all(), ctx).values("status").annotate(count=Count("id"))
    return {r["status"]: r["count"] for r in qs}


# ↓↓ 由 DashboardService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _contract_trend(start: date, ctx: Any = None) -> list[dict[str, Any]]:
    qs = _contract_qs_for_ctx(Contract.objects.filter(specified_date__gte=start), ctx)
    qs = qs.annotate(month=TruncMonth("specified_date")).values("month").annotate(count=Count("id")).order_by("month")
    return [{"month": r["month"].strftime("%Y-%m"), "count": r["count"]} for r in qs]


# ↓↓ 由 DashboardService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _upcoming_reminders(now: datetime, ctx: Any = None) -> list[dict[str, Any]]:
    from apps.reminders.models import ReminderType
    from apps.reminders.services.reminder_read_scope import scope_reminders_for_context

    type_label_map = {k: str(v) for k, v in ReminderType.choices}
    week_later = now + timedelta(days=7)
    # 安全审计（2026-10-19）：此前直接全表取前 20 条，暴露全所提醒 content 原文；
    # 接入提醒读范围过滤（可见案件/合同 + 本人创建的全局提醒，管理员全量）。
    # ctx 为 None（admin/首页内部调用）时不过滤，行为不变。
    qs = scope_reminders_for_context(Reminder.objects.filter(due_at__lte=week_later, is_completed=False), ctx).order_by(
        "due_at"
    )[:20]
    result = []
    for r in qs:
        result.append(
            {
                "id": r.id,
                "title": r.content,
                "due_at": r.due_at.isoformat(),
                "type_label": type_label_map.get(r.reminder_type, ""),
                "is_overdue": r.due_at < now,
            }
        )
    return result


# ↓↓ 由 DashboardService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _client_count(ctx: Any = None) -> int:
    if not _is_full_scope(ctx):
        # A-10：客户无行级读范围策略（ClientAccessPolicy 只有功能权限），
        # 非管理员不暴露全所客户总数（产品口径待确认：可改为按可见案件/合同关联客户计数）。
        return 0
    from apps.client.models import Client

    return Client.objects.count()


# ↓↓ 由 DashboardService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _contract_count(ctx: Any = None) -> int:
    if _is_full_scope(ctx):
        return int(Contract.objects.count())
    return int(_contract_qs_for_ctx(Contract.objects.all(), ctx).count())


# ↓↓ 由 DashboardService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _case_type_stats(ctx: Any = None) -> tuple[list[dict[str, Any]], int]:
    """一次查询同时返回活跃案件类型分布和活跃案件总数。"""
    label_map = {k: str(v) for k, v in SimpleCaseType.choices}
    scoped = _case_qs_for_ctx(Case.objects.filter(status=CaseStatus.ACTIVE), ctx)
    qs = scoped.values("case_type").annotate(count=Count("id")).order_by("-count")
    distribution = []
    total = 0
    for r in qs:
        count = r["count"]
        total += count
        distribution.append(
            {
                "type": r["case_type"] or "unknown",
                "label": label_map.get(r["case_type"] or "", "未分类"),
                "count": count,
            }
        )
    return distribution, total


# ↓↓ 由 DashboardService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _fee_stats(
    month_start: date, today: date, trend_start: date, ctx: Any = None
) -> tuple[Decimal, list[dict[str, Any]]]:
    """一次查询从 trend_start 到 today 的所有支付记录，
    同时计算本月费用和近 12 月趋势。

    A-10：非管理员只汇总自己可读合同（``ContractAccessPolicy.filter_queryset``）的收款，
    与 ``ContractPaymentService.list_payments`` 同口径；管理员/内部调用保持全所。
    """
    qs = ContractPayment.objects.filter(received_at__gte=trend_start, received_at__lte=today)
    if not _is_full_scope(ctx):
        from apps.contracts.models import Contract
        from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy

        accessible = (
            ContractAccessPolicy()
            .filter_queryset(Contract.objects.all(), getattr(ctx, "user", None), getattr(ctx, "org_access", None))
            .values("id")
        )
        qs = qs.filter(contract_id__in=accessible)
    # 本月费用
    monthly_result = qs.filter(
        received_at__gte=month_start,
    ).aggregate(total=Sum("amount"))
    monthly_fee: Decimal = monthly_result["total"] or Decimal("0")

    # 近 12 月趋势
    trend_qs = (
        qs.annotate(month=TruncMonth("received_at")).values("month").annotate(amount=Sum("amount")).order_by("month")
    )
    fee_trend = [{"month": r["month"].strftime("%Y-%m"), "amount": str(r["amount"] or 0)} for r in trend_qs]
    return monthly_fee, fee_trend


# ↓↓ 由 DashboardService 下沉的模块级纯函数（四层架构静态方法棘轮）
def _reminder_counts(now: datetime, ctx: Any = None) -> dict[str, int]:
    """一次条件聚合查询同时获取 overdue 和 today 的提醒数量。

    A-10：非管理员按 ``scope_reminders_for_context`` 与提醒列表同口径过滤，
    不再返回全所逾期/今日提醒计数；管理员/内部调用保持全所。
    """
    local_now = now if timezone.is_naive(now) else timezone.localtime(now)
    today_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    today_end = today_start + timedelta(days=1)
    qs = Reminder.objects.filter(
        Q(due_at__lt=now) | Q(due_at__gte=today_start, due_at__lt=today_end),
        is_completed=False,
    )
    if not _is_full_scope(ctx):
        from apps.reminders.services.reminder_read_scope import scope_reminders_for_context

        qs = scope_reminders_for_context(qs, ctx)
    return qs.aggregate(
        overdue_count=Count("id", filter=Q(due_at__lt=now)),
        today_count=Count("id", filter=Q(due_at__gte=today_start, due_at__lt=today_end)),
    )
