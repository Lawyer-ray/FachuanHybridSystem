"""回传件归位台账 Admin：只读（记录由归位服务写入，人工改它没有任何意义）。"""

from __future__ import annotations

from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from apps.message_hub.models import ReturnedFiling


@admin.register(ReturnedFiling)
class ReturnedFilingAdmin(admin.ModelAdmin):  # pragma: no cover
    """回传件归位台账：哪条邮件里的扫描件被切成了哪些文书、认到了哪个案件、落在哪。

    只读而不是可编辑：``folder_path`` / ``files`` 是「那一刻真的把这些文件写进了这个卷宗」
    的事实记录，允许改就等于允许人把审计线索改成与磁盘不一致的样子。
    要改判案件走收件箱页的「确认归位」（会真的重新落盘），不是在这里改字段。
    """

    list_display = ("id", "inbox_message", "status", "case_id", "case_name", "matched_by", "created_at")
    list_filter = ("status", "matched_by")
    search_fields = ("case_name", "folder_path", "inbox_message__subject")
    readonly_fields = (
        "inbox_message",
        "status",
        "case_id",
        "case_name",
        "matched_by",
        "folder_path",
        "files",
        "segments",
        "candidates",
        "error",
        "created_at",
    )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False  # 记录只能由归位服务产生，手建一条等于伪造「文件已落盘」

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False  # 已落盘的路径与文件清单是事实，不允许事后编辑（详情页仍可查看）
