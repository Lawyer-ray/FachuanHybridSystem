"""项目事项日志 Admin（常法顾问的「服务事项」）。

律师极少来这里——事项在项目页「＋记事项」里记。这张表的作用是**事后核对与批量
纠正**：谁在哪天记了什么、邮件往来导入进来的是哪些（`source_subfolder` 非空）。
"""

from __future__ import annotations

from typing import Any, ClassVar

from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest

from apps.contracts.models import ContractLog


@admin.register(ContractLog)
class ContractLogAdmin(admin.ModelAdmin):  # pragma: no cover
    list_display = ("event_date", "title", "contract", "actor", "source_subfolder", "created_at")
    list_filter = ("event_date", "created_at")
    search_fields = ("title", "content", "source_subfolder", "contract__name")
    autocomplete_fields: ClassVar = ["contract"]
    readonly_fields = ("created_at", "updated_at")
    date_hierarchy = "event_date"

    def get_queryset(self, request: HttpRequest) -> QuerySet[ContractLog, ContractLog]:  # pragma: no cover
        """行级过滤：仅保留可访问合同下的事项日志（is_admin 全量）。"""
        from apps.contracts.admin.access import apply_contract_related_admin_access_filter

        qs = super().get_queryset(request)
        filtered: QuerySet[ContractLog, ContractLog] = apply_contract_related_admin_access_filter(request, qs)
        return filtered

    def formfield_for_foreignkey(self, db_field: Any, request: HttpRequest, **kwargs: Any) -> Any:  # pragma: no cover
        """安全审计：contract FK 可选项按行级口径过滤（同 get_queryset），
        防止受限用户通过表单把事项日志挂到无权合同。"""
        if db_field.name == "contract":
            from apps.contracts.admin.access import get_admin_accessible_contract_queryset

            kwargs["queryset"] = get_admin_accessible_contract_queryset(request)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def save_model(self, request: HttpRequest, obj: ContractLog, form: Any, change: bool) -> None:  # pragma: no cover
        """保存前对 obj.contract 做行级二次校验（防表单可选项被绕过 / 陈旧选项写入他人合同）。"""
        from apps.contracts.admin.access import ensure_admin_contract_access

        if obj.contract_id:
            ensure_admin_contract_access(request, obj.contract_id)
        super().save_model(request, obj, form, change)
