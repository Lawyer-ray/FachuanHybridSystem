"""IntakeDraft Admin —— 建项草稿只读排查视图。

草稿内容（draft / provenance / instruction_text）可能含当事人隐私：后台只在详情页
只读展示，不写日志、不改状态、不提供新增/删除入口；状态流转只能走后续服务层。
"""

from __future__ import annotations

from typing import Any, ClassVar

from django.contrib import admin
from django.http import HttpRequest

from apps.intake.models import IntakeDraft, IntakeDraftCommand


class IntakeDraftCommandInline(admin.TabularInline):  # pragma: no cover
    """指令日志只读内联。"""

    model = IntakeDraftCommand
    extra = 0
    can_delete = False
    fields: ClassVar = ("id", "seq", "at", "actor", "actor_kind", "kind", "session", "request_id")
    readonly_fields: ClassVar = fields
    ordering: ClassVar = ("seq",)

    def has_add_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(IntakeDraft)
class IntakeDraftAdmin(admin.ModelAdmin[IntakeDraft]):  # pragma: no cover
    list_display = ("id", "status", "source_key", "created_by", "created_at", "committed_at")
    list_filter: ClassVar = ("status",)
    readonly_fields: ClassVar = (
        "source_key",
        "draft",
        "provenance",
        "commit_result",
        "created_at",
        "updated_at",
    )
    inlines = (IntakeDraftCommandInline,)
    date_hierarchy = "created_at"
    ordering: ClassVar = ("-created_at",)

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False
