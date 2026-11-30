"""收件箱归档记录 Admin：只读（记录由归档服务写入，人工改它没有任何意义）。"""

from __future__ import annotations

from typing import Any

from django.contrib import admin
from django.http import HttpRequest

from apps.message_hub.models import InboxArchive


@admin.register(InboxArchive)
class InboxArchiveAdmin(admin.ModelAdmin):  # pragma: no cover
    """附件归档记录：谁在什么时候把哪些附件复制到了哪个本地文件夹。

    只读而不是可编辑：``folder_path`` 是「那天真的把文件放到这儿了」的事实记录，
    允许改就等于允许人把审计线索改成与实际磁盘不一致的样子。
    """

    list_display = ("id", "folder_name", "inbox_message", "status", "trigger", "model_name", "created_at")
    list_filter = ("status", "trigger")
    search_fields = ("folder_name", "folder_path", "inbox_message__subject")
    readonly_fields = (
        "inbox_message",
        "folder_name",
        "folder_path",
        "file_names",
        "summary",
        "model_name",
        "trigger",
        "status",
        "error",
        "created_at",
    )

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False  # 记录只能由归档服务产生，手建一条等于伪造「文件已落盘」

    def has_change_permission(self, request: HttpRequest, obj: Any = None) -> bool:
        return False  # 已落盘的路径是事实，不允许事后编辑（详情页仍可查看）
