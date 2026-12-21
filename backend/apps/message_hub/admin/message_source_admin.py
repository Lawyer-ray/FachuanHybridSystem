"""MessageSource Admin — 消息来源管理。"""

from __future__ import annotations

from typing import Any, ClassVar

from django.contrib import admin, messages
from django.db import DatabaseError
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse
from django.urls import path
from django.utils.html import format_html
from django.utils.safestring import SafeString

from apps.message_hub.models import MessageSource, SourceType, SyncStatus
from apps.message_hub.services.base import DEFAULT_SYNC_WINDOW_DAYS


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
        "sync_metrics_badge",
        "court_token_badge",
        "last_sync_at",
        "refresh_button",
    ]
    actions = ["action_fast_sync", "action_full_backfill", "action_warm_court_tokens"]
    list_filter: ClassVar = ["source_type", "is_enabled", "last_sync_status"]
    list_select_related: ClassVar = ("credential",)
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
            path(
                "<int:pk>/full-sync/",
                self.admin_site.admin_view(self._full_sync_view),
                name="message_hub_messagesource_full_sync",
            ),
            path(
                "<int:pk>/warm-token/",
                self.admin_site.admin_view(self._warm_token_view),
                name="message_hub_messagesource_warm_token",
            ),
        ]
        return custom + urls

    def _sync_view(self, request: HttpRequest, pk: int) -> HttpResponse:  # pragma: no cover
        from django.shortcuts import redirect

        from apps.core.tasking import submit_task

        # 默认走增量快车道（最近 N 天 / 游标水位），秒级完成不翻全量历史
        submit_task(
            "apps.message_hub.tasks.sync_source_by_id",
            pk,
            DEFAULT_SYNC_WINDOW_DAYS,
            group="message_hub",
            timeout=300,
        )
        self.message_user(
            request,
            f"增量同步任务已提交（最近 {DEFAULT_SYNC_WINDOW_DAYS} 天 / 水位增量），稍后刷新查看结果",
            messages.SUCCESS,
        )
        return redirect("..")

    def _full_sync_view(self, request: HttpRequest, pk: int) -> HttpResponse:  # pragma: no cover
        from django.shortcuts import redirect

        from apps.core.tasking import submit_task

        self._reset_court_cursor_for_backfill(pk)
        submit_task(
            "apps.message_hub.tasks.sync_source_by_id",
            pk,
            None,
            group="message_hub",
            timeout=600,
        )
        self.message_user(request, "全量回填任务已提交（已重置增量游标，将按 sync_since 回填）", messages.SUCCESS)
        return redirect("..")

    def _warm_token_view(self, request: HttpRequest, pk: int) -> HttpResponse:  # pragma: no cover
        from django.shortcuts import redirect

        source = MessageSource.objects.select_related("credential").filter(pk=pk).first()
        if source is None or source.credential_id is None:
            self.message_user(request, "消息来源不存在或未绑定账号凭证", messages.ERROR)
            return redirect("..")
        try:
            from plugins.message_hub.services.court.court_session import refresh_court_token

            res = refresh_court_token(source.credential_id, fallback_login=True)
            self.message_user(
                request,
                f"一张网 Token 已就绪（方式: {res.get('method')}，耗时 {res.get('duration_ms')} ms）",
                messages.SUCCESS,
            )
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            self.message_user(request, f"一张网 Token 预热失败: {exc}", messages.ERROR)
        return redirect("..")

    @staticmethod
    def _reset_court_cursor_for_backfill(pk: int) -> None:  # pragma: no cover
        try:
            src = MessageSource.objects.filter(pk=pk).only("id", "sync_cursor").first()
            if src is None or not isinstance(src.sync_cursor, dict):
                return
            cleaned = {k: v for k, v in src.sync_cursor.items() if not k.startswith("court_")}
            if cleaned != src.sync_cursor:
                src.sync_cursor = cleaned
                src.save(update_fields=["sync_cursor"])
        except DatabaseError:
            pass

    @admin.action(description="批量快速增量同步（最近 7 天）")
    def action_fast_sync(self, request: HttpRequest, queryset: QuerySet[MessageSource]) -> None:  # pragma: no cover
        from apps.core.tasking import submit_task

        count = 0
        for pk in queryset.values_list("pk", flat=True):
            submit_task(
                "apps.message_hub.tasks.sync_source_by_id",
                pk,
                DEFAULT_SYNC_WINDOW_DAYS,
                group="message_hub",
                timeout=300,
            )
            count += 1
        self.message_user(request, f"已为 {count} 个消息来源提交快速增量同步任务", messages.SUCCESS)

    @admin.action(description="批量全量回填（重置一张网游标）")
    def action_full_backfill(self, request: HttpRequest, queryset: QuerySet[MessageSource]) -> None:  # pragma: no cover
        from apps.core.tasking import submit_task

        count = 0
        for pk in queryset.values_list("pk", flat=True):
            self._reset_court_cursor_for_backfill(pk)
            submit_task(
                "apps.message_hub.tasks.sync_source_by_id",
                pk,
                None,
                group="message_hub",
                timeout=600,
            )
            count += 1
        self.message_user(request, f"已为 {count} 个消息来源提交全量回填任务", messages.SUCCESS)

    @admin.action(description="批量预热 / 续期一张网 Token")
    def action_warm_court_tokens(
        self, request: HttpRequest, queryset: QuerySet[MessageSource]
    ) -> None:  # pragma: no cover
        try:
            from plugins.message_hub.services.court.court_session import refresh_court_token
        except ImportError:
            self.message_user(request, "未安装 plugins.message_hub，无法预热一张网 Token", messages.ERROR)
            return

        ok_count = 0
        fail_msgs: list[str] = []
        for src in queryset.select_related("credential").filter(source_type=SourceType.COURT):
            if not src.credential_id:
                continue
            try:
                refresh_court_token(src.credential_id, fallback_login=True)
                ok_count += 1
            except (OSError, RuntimeError, ValueError) as exc:
                fail_msgs.append(f"{src.display_name}: {exc}")
        if ok_count:
            self.message_user(request, f"已成功预热/续期 {ok_count} 个一张网热 Token", messages.SUCCESS)
        if fail_msgs:
            self.message_user(request, "部分预热失败: " + "；".join(fail_msgs[:5]), messages.WARNING)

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

    @admin.display(description="耗时 / 新增")
    def sync_metrics_badge(self, obj: MessageSource) -> SafeString:  # pragma: no cover
        dur_ms = int(getattr(obj, "last_sync_duration_ms", 0) or 0)
        new_cnt = int(getattr(obj, "last_sync_new_count", 0) or 0)
        fails = int(getattr(obj, "consecutive_failures", 0) or 0)
        if dur_ms <= 0 and new_cnt == 0 and fails == 0:
            return format_html('<span style="color:#888;font-size:12px">{}</span>', "—")
        dur_text = f"{dur_ms}ms" if dur_ms < 1000 else f"{dur_ms / 1000:.1f}s"
        if fails > 0:
            return format_html(
                '<span style="color:#dc3545;font-size:12px">{} · 连续失败 {}</span>',
                dur_text,
                fails,
            )
        return format_html(
            '<span style="color:#333;font-size:12px">{} · +{}</span>',
            dur_text,
            new_cnt,
        )

    @admin.display(description="Token 状态")
    def court_token_badge(self, obj: MessageSource) -> SafeString:  # pragma: no cover
        cred = obj.credential
        if obj.source_type != SourceType.COURT or cred is None:
            return format_html('<span style="color:#aaa;font-size:12px">{}</span>', "—")
        try:
            from plugins.message_hub.services.court.court_session import get_token_status_for_account

            st = get_token_status_for_account(cred.account)
        except (ImportError, OSError, RuntimeError, ValueError):
            return format_html('<span style="color:#aaa;font-size:12px">{}</span>', "未知")

        if st.get("alive"):
            rem_min = max(1, int(st.get("remaining_seconds", 0)) // 60)
            return format_html(
                '<span style="background:#198754;color:#fff;padding:2px 6px;border-radius:4px;font-size:11px">热 · {}m</span>',
                rem_min,
            )
        return format_html(
            '<span style="background:#6c757d;color:#fff;padding:2px 6px;border-radius:4px;font-size:11px">{}</span>',
            "冷",
        )

    @admin.display(description="操作")
    def refresh_button(self, obj: MessageSource) -> SafeString:  # pragma: no cover
        from django.urls import reverse

        sync_url = reverse("admin:message_hub_messagesource_sync", args=[obj.pk])
        full_url = reverse("admin:message_hub_messagesource_full_sync", args=[obj.pk])
        if obj.source_type == SourceType.COURT:
            warm_url = reverse("admin:message_hub_messagesource_warm_token", args=[obj.pk])
            return format_html(
                '<a class="button" href="{}" style="background:#17a2b8;color:#fff;padding:4px 8px;border-radius:4px;text-decoration:none;font-size:12px;margin-right:4px">立即同步</a>'
                '<a class="button" href="{}" style="background:#6f42c1;color:#fff;padding:4px 8px;border-radius:4px;text-decoration:none;font-size:12px;margin-right:4px">预热Token</a>'
                '<a class="button" href="{}" style="background:#6c757d;color:#fff;padding:4px 8px;border-radius:4px;text-decoration:none;font-size:12px">全量</a>',
                sync_url,
                warm_url,
                full_url,
            )
        return format_html(
            '<a class="button" href="{}" style="background:#17a2b8;color:#fff;padding:4px 10px;border-radius:4px;text-decoration:none;font-size:12px;margin-right:4px">立即同步</a>'
            '<a class="button" href="{}" style="background:#6c757d;color:#fff;padding:4px 8px;border-radius:4px;text-decoration:none;font-size:12px">全量</a>',
            sync_url,
            full_url,
        )
