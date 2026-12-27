"""insight Django Admin 配置（只读审计视图，严禁实例化 Service）。"""

from __future__ import annotations

from typing import Any

from django.contrib import admin

from .models import ActivityEvent, CapturedSource


@admin.register(ActivityEvent)
class ActivityEventAdmin(admin.ModelAdmin):  # pragma: no cover
    list_display = (
        "id",
        "created_at",
        "lawyer",
        "source",
        "kind",
        "action",
        "case_id",
        "contract_id",
        "status_code",
        "dwell_ms",
    )
    list_filter = ("source", "kind", "status_code", "is_typing")
    search_fields = ("route", "action", "tab_id", "lawyer__username")
    readonly_fields = (
        "lawyer",
        "source",
        "kind",
        "tab_id",
        "route",
        "method",
        "action",
        "target_type",
        "target_id",
        "case_id",
        "contract_id",
        "status_code",
        "dwell_ms",
        "is_typing",
        "summary",
        "created_at",
    )
    date_hierarchy = "created_at"

    def has_add_permission(self, request: Any) -> bool:
        return False

    def has_change_permission(self, request: Any, obj: Any = None) -> bool:
        return False


@admin.register(CapturedSource)
class CapturedSourceAdmin(admin.ModelAdmin):  # pragma: no cover
    list_display = (
        "id",
        "captured_at",
        "lawyer",
        "status",
        "case",
        "contract",
        "page_title",
        "content_sha256",
    )
    list_filter = ("status", "captured_at")
    search_fields = ("canonical_url", "page_title", "site_name", "content_sha256", "lawyer__username")
    readonly_fields = (
        "lawyer",
        "case",
        "contract",
        "canonical_url",
        "page_title",
        "site_name",
        "selected_excerpt",
        "content_markdown",
        "screenshot_file",
        "content_sha256",
        "captured_at",
        "status",
    )
    date_hierarchy = "captured_at"

    def has_add_permission(self, request: Any) -> bool:
        return False

    def has_change_permission(self, request: Any, obj: Any = None) -> bool:
        return False
