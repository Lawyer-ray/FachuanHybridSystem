"""Business logic services."""

from __future__ import annotations

import logging
from typing import Any, cast

from django.db.models import QuerySet

from apps.cases.models import Case, CaseLog
from apps.cases.services.case.case_access_policy import CaseAccessPolicy
from apps.core.exceptions import NotFoundError

from .case_log_query_repo import CaseLogQueryRepo

logger = logging.getLogger("apps.cases")


class CaseLogQueryService:
    def __init__(
        self,
        access_policy: CaseAccessPolicy | None = None,
        query_repo: CaseLogQueryRepo | None = None,
    ) -> None:
        self.access_policy = access_policy or CaseAccessPolicy()
        self.query_repo = query_repo or CaseLogQueryRepo()

    def list_logs(
        self,
        *,
        case_id: int | None = None,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> QuerySet[CaseLog, CaseLog]:
        qs = CaseLog.objects.all().order_by("-created_at").select_related("actor").prefetch_related("attachments")

        if case_id:
            qs = qs.filter(case_id=case_id)

        if perm_open_access:
            return qs

        allowed_case_ids_qs = self.access_policy.filter_queryset(
            Case.objects.all(),
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
        ).values_list("id", flat=True)
        return self.query_repo.filter_by_allowed_case_ids(qs, allowed_case_ids_qs)

    def list_logs_with_reminders(
        self,
        *,
        case_id: int | None = None,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[CaseLog]:
        """取日志列表并批量预热提醒缓存（单次查询，供 API 序列化）。

        async 视图里 Ninja 序列化不能触发同步 ORM；逐条预热是 N+1，
        这里用批量导出接口一次取全，写进每个对象已有的缓存属性。

        limit/offset 供 API 分页：日志表写入频繁，不传 case_id 的全量拉取
        会把整表（含正文与附件 prefetch）载入内存，必须设上限。
        """
        qs = self.list_logs(
            case_id=case_id,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
        )
        if limit is not None:
            qs = qs[offset : offset + limit]
        objs = list(qs)
        warm_reminder_cache(objs)
        return objs

    def get_log(
        self,
        *,
        log_id: int,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> CaseLog:
        log = self.get_log_internal(log_id=log_id)

        if perm_open_access:
            return cast(CaseLog, log)

        self.access_policy.ensure_access(
            case_id=log.case_id,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
            case=log.case,
            message="无权限访问此日志",
        )
        return cast(CaseLog, log)

    def get_log_internal(self, *, log_id: int) -> Any:
        try:
            return CaseLog.objects.select_related("actor", "case").prefetch_related("attachments").get(id=log_id)
        except CaseLog.DoesNotExist:
            raise NotFoundError("日志 %(log_id)s 不存在" % {"log_id": log_id}) from None


# ↓↓ 由 CaseLogQueryService 下沉的模块级纯函数（四层架构静态方法棘轮）
def warm_reminder_cache_for_cases(cases: list[Case]) -> None:
    """把一批（已 prefetch logs 的）案件里所有日志的提醒批量预热。

    S29-02（2026-11-23 二轮审计）：`get_case_queryset()` 没有 prefetch 提醒，案件
    列表/详情序列化时每条日志的 reminders / reminder_type / reminder_time 各自发一次
    `Reminder.objects.filter(case_log_id=...)`（200 案 × 每条日志一次 ≈ 上千次额外查询）。
    现在序列化前用一次批量导出写进 `_cached_exported_reminders`，序列化期零查询；
    仍走 service 的导出（按 due_at, id 升序并带 reminder_type_label），响应形状不变。
    """
    logs: list[CaseLog] = []
    for case in cases:
        logs.extend(case.logs.all())
    warm_reminder_cache(logs)


def warm_reminder_cache(objs: list[CaseLog]) -> None:
    """把批量提醒结果写入对象的 _cached_exported_reminders（幂等，零额外查询时跳过）。"""
    if not objs:
        return
    from apps.core.interfaces import ServiceLocator

    try:
        reminder_service = ServiceLocator.get_reminder_service()
        rows_by_log = reminder_service.export_case_log_reminders_batch_internal(
            case_log_ids=[obj.id for obj in objs if obj.id]
        )
    except Exception:
        logger.exception("批量预热日志提醒失败", extra={"count": len(objs)})
        rows_by_log = {}
    for obj in objs:
        obj._cached_exported_reminders = rows_by_log.get(obj.id, [])
