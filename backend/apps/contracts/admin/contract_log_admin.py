"""项目事项日志 Admin（常法顾问的「服务事项」）。

律师极少来这里——事项在项目页「＋记事项」里记。这张表的作用是**事后核对与批量
纠正**：谁在哪天记了什么、邮件往来导入进来的是哪些（`source_subfolder` 非空）。
"""

from __future__ import annotations

from typing import ClassVar

from django.contrib import admin

from apps.contracts.models import ContractLog


@admin.register(ContractLog)
class ContractLogAdmin(admin.ModelAdmin):  # pragma: no cover
    list_display = ("event_date", "title", "contract", "actor", "source_subfolder", "created_at")
    list_filter = ("event_date", "created_at")
    search_fields = ("title", "content", "source_subfolder", "contract__name")
    autocomplete_fields: ClassVar = ["contract"]
    readonly_fields = ("created_at", "updated_at")
    date_hierarchy = "event_date"
