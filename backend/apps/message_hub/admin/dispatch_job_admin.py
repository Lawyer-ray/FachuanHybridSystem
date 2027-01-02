"""DispatchJob & DispatchFollowUp Admin：只读审计台账。"""

from __future__ import annotations

from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from apps.message_hub.models import DispatchFollowUp, DispatchJob


@admin.register(DispatchJob)
class DispatchJobAdmin(admin.ModelAdmin):  # pragma: no cover
    """统一分诊派单台账（只读；人工拍板与改判统一走前台/API，避免审计线索失真）。"""

    list_display = ("id", "filename", "intent", "status", "confidence", "target_name", "created_at")
    list_filter = ("status", "intent", "target_kind")
    search_fields = ("filename", "target_name", "folder_path", "reason")
    readonly_fields = (
        "inbox_message",
        "part_index",
        "filename",
        "page_count",
        "dedupe_key",
        "intent",
        "status",
        "confidence",
        "signals",
        "conflict_flags",
        "reason",
        "sampled_pages",
        "target_kind",
        "case_id",
        "contract_id",
        "target_name",
        "candidates",
        "folder_path",
        "dest_paths",
        "files",
        "handler_key",
        "handler_ref_id",
        "human_override_intent",
        "decided_by",
        "decided_at",
        "error",
        "created_at",
        "updated_at",
    )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False


@admin.register(DispatchFollowUp)
class DispatchFollowUpAdmin(admin.ModelAdmin):  # pragma: no cover
    """分诊派生跟进台账（只读）。"""

    list_display = ("id", "parent_job", "kind", "status", "attempts", "next_run_at", "created_at")
    list_filter = ("kind", "status")
    readonly_fields = (
        "parent_job",
        "kind",
        "status",
        "next_run_at",
        "attempts",
        "payload",
        "last_error",
        "created_at",
        "updated_at",
    )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False
