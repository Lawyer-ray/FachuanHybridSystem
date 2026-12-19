"""合同 OA 案号回填机器人 Admin 配置。

后台只承担两件事：翻 `is_enabled` 启停、以及排查"为什么没回填 / 为什么停了"。
因此除 `is_enabled` 外全部只读——`last_run_at` / `last_summary` /
`consecutive_failures` / `disabled_reason` 是服务运行态自己写的，手改只会
让下一次运行的判断依据失真。

机器人由前端项目列表页按当前登录律师创建（`owner` 决定用谁的 OA 凭证），
后台不是创建入口。
"""

from __future__ import annotations

from typing import Any

from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.db.models import QuerySet
from django.http import HttpRequest

from apps.contracts.models import ContractOaBackfillBot
from apps.core.security.admin_access import get_request_user, is_admin_user


@admin.register(ContractOaBackfillBot)
class ContractOaBackfillBotAdmin(admin.ModelAdmin):  # pragma: no cover
    """OA 案号回填机器人管理（运行态字段全只读）"""

    list_display = (
        "id",
        "owner",
        "is_enabled",
        "watch_since",
        "interval_minutes",
        "last_run_at",
        "consecutive_failures",
        "disabled_reason",
    )
    list_filter = ("is_enabled",)
    search_fields = ("owner__username", "owner__real_name")
    list_select_related = ("owner",)

    def get_queryset(self, request: HttpRequest) -> QuerySet[ContractOaBackfillBot, ContractOaBackfillBot]:
        """行级过滤：机器人按 owner 归属收敛，非管理员只见自己的那一条。

        机器人语义是「每律师一个」（`owner` 唯一），执行时用 owner 的 OA 凭证，
        因此跨 owner 可见即等于泄漏他人运行态。"""
        qs: QuerySet[ContractOaBackfillBot, ContractOaBackfillBot] = super().get_queryset(request)
        if is_admin_user(get_request_user(request)):
            return qs
        user = get_request_user(request)
        if user is None:
            return qs.none()
        return qs.filter(owner_id=user.pk)

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        """变更权限按 owner 收窄：`is_enabled` 是唯一可写字段，翻他人的开关等于停服他人回填。"""
        if not super().has_change_permission(request, obj):
            return False
        if obj is None or is_admin_user(get_request_user(request)):
            return True
        return bool(obj.owner_id == getattr(get_request_user(request), "pk", None))

    def save_model(self, request: HttpRequest, obj: ContractOaBackfillBot, form: Any, change: bool) -> None:
        """保存前对 owner 做行级二次校验（防对象来源被绕过）。"""
        user = get_request_user(request)
        if not is_admin_user(user) and (user is None or obj.owner_id != user.pk):
            raise PermissionDenied("无权限修改他人的 OA 案号回填机器人")
        super().save_model(request, obj, form, change)

    def has_add_permission(self, request: object) -> bool:
        """禁止后台新建：`owner` 与 `watch_since` 在新增页都是只读且有必填约束，
        手建必然 IntegrityError。机器人只由项目列表页按当前登录律师创建。"""
        return False

    readonly_fields = (
        "owner",
        "watch_since",
        "interval_minutes",
        "schedule_name",
        "last_run_at",
        "last_finished_at",
        "last_summary",
        "consecutive_failures",
        "disabled_reason",
        "last_session",
        "created_at",
        "updated_at",
    )
