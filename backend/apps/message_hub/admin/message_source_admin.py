"""MessageSource Admin — 消息来源管理。"""

from __future__ import annotations

from typing import Any, ClassVar

from django.contrib import admin, messages
from django.http import HttpRequest, HttpResponse
from django.urls import path
from django.utils.html import format_html
from django.utils.safestring import SafeString

from apps.message_hub.models import MessageSource, SyncStatus


@admin.register(MessageSource)
class MessageSourceAdmin(admin.ModelAdmin):  # pragma: no cover
    list_display = [
        "id",
        "display_name",
        "source_type_badge",
        "credential",
        "is_enabled",
        "poll_interval_minutes",
        "sync_status_badge",
        "last_sync_at",
        "refresh_button",
    ]
    list_filter: ClassVar = ["source_type", "is_enabled", "last_sync_status"]
    search_fields: ClassVar = ("display_name", "credential__account", "credential__site_name")
    autocomplete_fields: ClassVar = ("credential",)
    readonly_fields: ClassVar = [
        "last_sync_at",
        "last_sync_status",
        "last_sync_error",
        "last_sync_new_count",
        "last_sync_duration_ms",
        "consecutive_failures",
        "last_synced_uid",
        "imap_uid_validity",
        "sync_cursor",
        "failed_uids",
        "created_at",
    ]

    class Media:  # pragma: no cover
        css = {"all": ("admin/css/message_source_admin.css",)}

    fieldsets: ClassVar = (
        (
            "基本配置",
            {
                "fields": (
                    "display_name",
                    "credential",
                    "source_type",
                    "is_enabled",
                    "poll_interval_minutes",
                    "sync_since",
                    "auto_sms_since",
                    "auto_archive_root",
                    "auto_case_file_since",
                    "auto_convert_since",
                    "auto_archive_since",
                )
            },
        ),
        (
            "发件人过滤",
            {"fields": ("sender_whitelist", "sender_blacklist")},
        ),
        (
            "邮件协议配置",
            {
                "fields": (
                    "mail_protocol",
                    "imap_host",
                    "imap_port",
                    "imap_use_ssl",
                    "imap_account",
                    "ews_url",
                    "watched_folders",
                ),
                "classes": ("collapse",),
            },
        ),
        (
            "同步状态",
            {
                "fields": (
                    "last_sync_at",
                    "last_sync_status",
                    "last_sync_error",
                    "last_sync_new_count",
                    "last_sync_duration_ms",
                    "consecutive_failures",
                    "last_synced_uid",
                    "imap_uid_validity",
                    "sync_cursor",
                    "failed_uids",
                    "created_at",
                )
            },
        ),
    )

    def get_urls(self) -> list[Any]:  # pragma: no cover
        urls = super().get_urls()
        custom = [
            path("<int:pk>/sync/", self.admin_site.admin_view(self._sync_view), name="message_hub_messagesource_sync"),
        ]
        return custom + urls

    def _sync_view(self, request: HttpRequest, pk: int) -> HttpResponse:  # pragma: no cover
        from django.shortcuts import redirect

        from apps.core.tasking import submit_task

        submit_task("apps.message_hub.tasks.sync_source_by_id", pk)
        self.message_user(request, "同步任务已提交，稍后刷新查看结果", messages.SUCCESS)
        return redirect("..")

    @admin.display(description="来源类型")
    def source_type_badge(self, obj: MessageSource) -> SafeString:  # pragma: no cover
        colors = {"imap": "#007bff", "court": "#6f42c1"}
        color = colors.get(obj.source_type, "#6c757d")
        return format_html(
            '<span style="background:{};color:#fff;padding:2px 8px;border-radius:4px;font-size:12px">{}</span>',
            color,
            obj.get_source_type_display(),
        )

    @admin.display(description="同步状态")
    def sync_status_badge(self, obj: MessageSource) -> SafeString:  # pragma: no cover
        colors = {
            SyncStatus.SUCCESS: "#28a745",
            SyncStatus.RUNNING: "#0d6efd",
            SyncStatus.FAILED: "#dc3545",
            SyncStatus.PENDING: "#6c757d",
        }
        color = colors.get(obj.last_sync_status, "#6c757d")  # type: ignore[call-overload]
        return format_html(
            '<span style="background:{};color:#fff;padding:2px 8px;border-radius:4px;font-size:12px">{}</span>',
            color,
            obj.get_last_sync_status_display(),
        )

    @admin.display(description="操作")
    def refresh_button(self, obj: MessageSource) -> SafeString:  # pragma: no cover
        from django.urls import reverse

        url = reverse("admin:message_hub_messagesource_sync", args=[obj.pk])
        return format_html(
            '<a class="button" href="{}" style="background:#17a2b8;color:#fff;padding:4px 10px;border-radius:4px;text-decoration:none;font-size:12px">立即同步</a>',
            url,
        )
