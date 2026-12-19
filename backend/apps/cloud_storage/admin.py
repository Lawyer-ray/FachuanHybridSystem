"""Admin registration for CloudStorageAccount."""

from __future__ import annotations

import logging
import threading
from typing import Any

import httpx
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.html import format_html

from apps.core.infrastructure.db_workers import db_worker
from apps.core.infrastructure.sync_async_bridge import run_coro_sync

from .exceptions import CloudStorageError
from .models import CloudStorageAccount

logger = logging.getLogger(__name__)

# In-memory store for pending device code auth: {account_id: {"user_code": ..., "verification_uri": ..., ...}}
_pending_auth: dict[int, dict[str, Any]] = {}


def _clear_onedrive_pending(account_id: int) -> None:  # pragma: no cover
    """清除 OneDrive 待轮询状态（内存 + 数据库）。"""
    _pending_auth.pop(account_id, None)
    try:
        from .models import CloudStorageAccount

        CloudStorageAccount.objects.filter(id=account_id).update(
            onedrive_pending_device_code="",
            onedrive_pending_expires_at=None,
        )
    except Exception:
        logger.debug("清除 OneDrive 待授权状态失败（已忽略）: account_id=%s", account_id, exc_info=True)


def _clear_dropbox_pending(account_id: int) -> None:  # pragma: no cover
    """清除 Dropbox 待轮询状态（内存 + 数据库）。"""
    _pending_auth.pop(account_id, None)
    try:
        from .models import CloudStorageAccount

        CloudStorageAccount.objects.filter(id=account_id).update(
            dropbox_pending_device_code="",
            dropbox_pending_expires_at=None,
        )
    except Exception:
        logger.debug("清除 Dropbox 待授权状态失败（已忽略）: account_id=%s", account_id, exc_info=True)


@db_worker
def _poll_device_code(account_id: int, device_code: str, interval: int, max_attempts: int) -> None:  # pragma: no cover
    """Background thread: poll Microsoft token endpoint until user authorizes or timeout.

    轮询实现收敛到 ``OAuthTokenManager.acomplete_device_code_flow``（唯一实现）；
    本函数只负责加载账号、用 run_coro_sync 驱动 async 版本（admin 视图是同步
    WSGI 语境，线程内新建事件循环可接受），并在结束后清理 pending 状态。
    """
    from .models import CloudStorageAccount
    from .onedrive_provider import OAuthTokenManager

    try:
        account = CloudStorageAccount.objects.get(id=account_id)
    except CloudStorageAccount.DoesNotExist:
        _clear_onedrive_pending(account_id)
        return

    manager = OAuthTokenManager(account)
    try:
        run_coro_sync(manager.acomplete_device_code_flow(device_code, interval=interval, max_attempts=max_attempts))
    except Exception:
        logger.debug("OneDrive 设备码轮询结束（未完成授权）: account_id=%s", account_id, exc_info=True)
    finally:
        # 成功时 provider 已写入 token，这里顺带清掉 pending 标记；
        # 失败/超时同样清掉，避免页面停留在「授权进行中」。
        _clear_onedrive_pending(account_id)


@db_worker
def _poll_dropbox_device_code(
    account_id: int, device_code: str, interval: int, max_attempts: int
) -> None:  # pragma: no cover
    """Background thread: poll Dropbox token endpoint until user authorizes or timeout.

    轮询实现收敛到 ``DropboxOAuthTokenManager.acomplete_device_code_flow``（唯一实现）。
    """
    from .dropbox_provider import DropboxOAuthTokenManager
    from .models import CloudStorageAccount

    try:
        account = CloudStorageAccount.objects.get(id=account_id)
    except CloudStorageAccount.DoesNotExist:
        _clear_dropbox_pending(account_id)
        return

    manager = DropboxOAuthTokenManager(account)
    try:
        run_coro_sync(manager.acomplete_device_code_flow(device_code, interval=interval, max_attempts=max_attempts))
    except Exception:
        logger.debug("Dropbox 设备码轮询结束（未完成授权）: account_id=%s", account_id, exc_info=True)
    finally:
        _clear_dropbox_pending(account_id)


@admin.register(CloudStorageAccount)
class CloudStorageAccountAdmin(admin.ModelAdmin):  # pragma: no cover
    list_display = [
        "name",
        "storage_type",
        "is_active",
        "is_backup_target",
        "gdrive_status",
        "onedrive_status",
        "dropbox_status",
        "created_at",
    ]
    list_filter = ["storage_type", "is_active", "is_backup_target"]
    search_fields = ["name"]

    FIELDSETS = [
        ("基本信息", {"fields": ["storage_type", "is_active"]}),
        (
            "WebDAV 设置",
            {
                "fields": ["webdav_url", "webdav_username", "webdav_password", "webdav_root_path"],
                "classes": ["collapse", "webdav-section"],
            },
        ),
        (
            "OneDrive",
            {
                "fields": [
                    "onedrive_client_id",
                    "onedrive_tenant_id",
                    "onedrive_root_path",
                ],
                "classes": ["collapse", "onedrive-section"],
            },
        ),
        (
            "S3 兼容存储",
            {
                "fields": [
                    "s3_access_key_id",
                    "s3_secret_access_key",
                    "s3_bucket_name",
                    "s3_endpoint_url",
                    "s3_region",
                    "s3_root_path",
                ],
                "classes": ["collapse", "s3-section"],
            },
        ),
        (
            "Google Drive",
            {
                "fields": [
                    "gdrive_auth_mode",
                    "gdrive_oauth_scope",
                    "gdrive_client_id",
                    "gdrive_client_secret",
                    "gdrive_proxy_url",
                    "gdrive_service_account_json",
                    "gdrive_root_folder_id",
                    "gdrive_root_path",
                ],
                "classes": ["collapse", "gdrive-section"],
            },
        ),
        (
            "Dropbox",
            {
                "fields": [
                    "dropbox_app_key",
                    "dropbox_app_secret",
                    "dropbox_root_path",
                ],
                "classes": ["collapse", "dropbox-section"],
            },
        ),
        (
            "本地文件系统",
            {
                "fields": ["local_root_path"],
                "classes": ["collapse", "local-section"],
            },
        ),
        (
            "系统备份设置",
            {
                "fields": ["is_backup_target", "backup_remote_dir", "backup_keep_count"],
                "classes": ["collapse", "backup-section"],
            },
        ),
    ]

    fieldsets = FIELDSETS  # type: ignore[assignment]
    change_form_template = "admin/cloud_storage/change_form.html"

    class Media:  # pragma: no cover
        js = ("admin/js/cloud_storage_admin.js",)

    def get_readonly_fields(self, request, obj=None):  # type: ignore[no-untyped-def]  # pragma: no cover
        readonly = []
        if obj and obj.pk:
            readonly.append("storage_type")
        if obj and obj.storage_type == "onedrive":
            readonly.extend(["onedrive_token_expires_at", "onedrive_access_token", "onedrive_refresh_token"])
        if obj and obj.storage_type == "dropbox":
            readonly.extend(["dropbox_token_expires_at", "dropbox_access_token", "dropbox_refresh_token"])
        if obj and obj.storage_type == "google_drive":
            readonly.extend(["gdrive_token_expires_at", "gdrive_access_token", "gdrive_refresh_token"])
        return readonly

    def get_urls(self):  # type: ignore[no-untyped-def]  # pragma: no cover
        from django.urls import path

        custom_urls = [
            path(
                "<int:object_id>/onedrive-start/",
                self.admin_site.admin_view(self._start_auth_view),
                name="cloud_storage_cloudstorageaccount_onedrive_start",
            ),
            path(
                "<int:object_id>/dropbox-start/",
                self.admin_site.admin_view(self._start_dropbox_auth_view),
                name="cloud_storage_cloudstorageaccount_dropbox_start",
            ),
            path(
                "<int:object_id>/gdrive-start/",
                self.admin_site.admin_view(self._start_gdrive_auth_view),
                name="cloud_storage_cloudstorageaccount_gdrive_start",
            ),
            path(
                "<int:object_id>/test-connection/",
                self.admin_site.admin_view(self._test_connection_view),
                name="cloud_storage_cloudstorageaccount_test_connection",
            ),
        ]
        return custom_urls + super().get_urls()

    def _start_auth_view(self, request: HttpRequest, object_id: int):  # type: ignore[no-untyped-def]  # pragma: no cover
        """POST endpoint: start OneDrive device code flow and redirect back to change form."""
        if not self.has_change_permission(request):
            raise PermissionDenied("启动云存储授权需要 change 权限")
        from .onedrive_provider import OAuthTokenManager

        if request.method != "POST":
            return redirect("admin:cloud_storage_cloudstorageaccount_change", object_id)

        try:
            account = self.model.objects.get(pk=object_id)
        except self.model.DoesNotExist:
            messages.error(request, "账号不存在")
            return redirect("admin:cloud_storage_cloudstorageaccount_changelist")

        try:
            result = OAuthTokenManager.start_device_code_flow(account)

            # 持久化 device_code 到数据库（进程重启后可恢复轮询）
            from datetime import UTC
            from datetime import datetime as dt
            from datetime import timedelta

            account.onedrive_pending_device_code = result["device_code"]
            account.onedrive_pending_expires_at = dt.now(UTC) + timedelta(seconds=result.get("expires_in", 900))
            account.save(update_fields=["onedrive_pending_device_code", "onedrive_pending_expires_at", "updated_at"])

            _pending_auth[object_id] = {
                "user_code": result["user_code"],
                "verification_uri": result["verification_uri"],
            }

            thread = threading.Thread(
                target=_poll_device_code,
                args=(object_id, result["device_code"], result.get("interval", 5), 180),
                daemon=True,
            )
            thread.start()

            messages.success(
                request,
                format_html(
                    "设备码已生成！请在浏览器打开下方链接，输入设备码完成授权，授权后刷新此页面：<br><br>"
                    '验证地址：<a href="{url}" target="_blank">{url}</a><br>'
                    '设备码：<b style="font-size:18px; background:#f0f0f0; padding:4px 12px; border-radius:4px;">{code}</b>',
                    url=result["verification_uri"],
                    code=result["user_code"],
                ),
            )
        except Exception as e:
            messages.error(request, f"启动授权失败：{e}")

        return redirect("admin:cloud_storage_cloudstorageaccount_change", object_id)

    def _start_dropbox_auth_view(self, request: HttpRequest, object_id: int):  # type: ignore[no-untyped-def]  # pragma: no cover
        """POST endpoint: start Dropbox device code flow and redirect back to change form."""
        if not self.has_change_permission(request):
            raise PermissionDenied("启动云存储授权需要 change 权限")
        if request.method != "POST":
            return redirect("admin:cloud_storage_cloudstorageaccount_change", object_id)

        try:
            account = self.model.objects.get(pk=object_id)
        except self.model.DoesNotExist:
            messages.error(request, "账号不存在")
            return redirect("admin:cloud_storage_cloudstorageaccount_changelist")

        try:
            from .dropbox_provider import DropboxOAuthTokenManager

            result = DropboxOAuthTokenManager.start_device_code_flow(account)

            # 持久化 device_code 到数据库
            from datetime import UTC
            from datetime import datetime as dt
            from datetime import timedelta

            account.dropbox_pending_device_code = result["device_code"]
            account.dropbox_pending_expires_at = dt.now(UTC) + timedelta(seconds=result.get("expires_in", 900))
            account.save(update_fields=["dropbox_pending_device_code", "dropbox_pending_expires_at", "updated_at"])

            _pending_auth[object_id] = {
                "user_code": result["user_code"],
                "verification_uri": result["verification_uri"],
            }

            thread = threading.Thread(
                target=_poll_dropbox_device_code,
                args=(object_id, result["device_code"], result.get("interval", 5), 180),
                daemon=True,
            )
            thread.start()

            messages.success(
                request,
                format_html(
                    "设备码已生成！请在浏览器打开下方链接，输入设备码完成授权，授权后刷新此页面：<br><br>"
                    '验证地址：<a href="{url}" target="_blank">{url}</a><br>'
                    '设备码：<b style="font-size:18px; background:#f0f0f0; padding:4px 12px; border-radius:4px;">{code}</b>',
                    url=result["verification_uri"],
                    code=result["user_code"],
                ),
            )
        except Exception as e:
            messages.error(request, f"启动授权失败：{e}")

        return redirect("admin:cloud_storage_cloudstorageaccount_change", object_id)

    def _start_gdrive_auth_view(self, request: HttpRequest, object_id: int):  # type: ignore[no-untyped-def]  # pragma: no cover
        """POST endpoint: redirect admin user to Google OAuth2 consent page."""
        if not self.has_change_permission(request):
            raise PermissionDenied("启动云存储授权需要 change 权限")
        from .gdrive_oauth import build_authorization_url, sign_oauth_state

        if request.method != "POST":
            return redirect("admin:cloud_storage_cloudstorageaccount_change", object_id)

        try:
            account = self.model.objects.get(pk=object_id)
        except self.model.DoesNotExist:
            messages.error(request, "账号不存在")
            return redirect("admin:cloud_storage_cloudstorageaccount_changelist")

        redirect_uri = request.build_absolute_uri(reverse("cloud_storage:gdrive_oauth_callback"))
        try:
            auth_url = build_authorization_url(account, redirect_uri=redirect_uri, state=sign_oauth_state(object_id))
        except ValueError as exc:
            messages.error(request, f"无法启动 Google 授权：{exc}")
            return redirect("admin:cloud_storage_cloudstorageaccount_change", object_id)

        return redirect(auth_url)

    def _test_connection_view(self, request: HttpRequest, object_id: int):  # type: ignore[no-untyped-def]  # pragma: no cover
        """POST endpoint: probe connectivity and (for Google Drive) show storage quota."""
        if not self.has_change_permission(request):
            raise PermissionDenied("测试云存储连接需要 change 权限")
        from googleapiclient.errors import HttpError

        from .backup_service import probe_account_connection

        if request.method != "POST":
            return redirect("admin:cloud_storage_cloudstorageaccount_change", object_id)

        try:
            account = self.model.objects.get(pk=object_id)
        except self.model.DoesNotExist:
            messages.error(request, "账号不存在")
            return redirect("admin:cloud_storage_cloudstorageaccount_changelist")

        try:
            summary = probe_account_connection(account)
        except (ValueError, RuntimeError, OSError, httpx.HTTPError, HttpError, CloudStorageError) as exc:
            messages.error(request, f"连接测试失败：{exc}")
        else:
            messages.success(request, f"连接成功！{summary}")

        return redirect("admin:cloud_storage_cloudstorageaccount_change", object_id)

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):  # type: ignore[no-untyped-def]  # pragma: no cover
        extra_context = extra_context or {}
        extra_context["gdrive_callback_url"] = request.build_absolute_uri(
            reverse("cloud_storage:gdrive_oauth_callback")
        )

        if object_id:
            try:
                obj = self.model.objects.get(pk=object_id)
                is_onedrive = obj.storage_type == "onedrive"
                is_dropbox = obj.storage_type == "dropbox"
                is_gdrive = obj.storage_type == "google_drive"

                extra_context["current_storage_type"] = obj.storage_type
                extra_context["show_test_connection"] = True
                extra_context["account_object_id"] = object_id
                extra_context["show_gdrive_auth"] = is_gdrive
                extra_context["gdrive_account_id"] = object_id
                extra_context["gdrive_auth_mode"] = obj.gdrive_auth_mode
                extra_context["gdrive_authorized"] = is_gdrive and bool(obj.gdrive_refresh_token)
                extra_context["gdrive_has_sa"] = is_gdrive and bool(obj.gdrive_service_account_json)

                extra_context["show_onedrive_auth"] = is_onedrive
                extra_context["onedrive_account_id"] = object_id
                extra_context["onedrive_pending"] = is_onedrive and (
                    obj.pk in _pending_auth or (obj.onedrive_pending_device_code and not obj.onedrive_refresh_token)
                )
                extra_context["onedrive_authorized"] = is_onedrive and bool(obj.onedrive_refresh_token)
                if is_onedrive and obj.pk in _pending_auth:
                    pending = _pending_auth[obj.pk]
                    extra_context["onedrive_device_code"] = pending.get("user_code", "")
                    extra_context["onedrive_verification_uri"] = pending.get("verification_uri", "")
                elif is_onedrive and obj.onedrive_pending_device_code and not obj.onedrive_refresh_token:
                    # 进程重启后从数据库恢复的 pending 状态
                    extra_context["onedrive_device_code"] = "(授权进行中，请在 Microsoft 页面完成授权后刷新)"
                    extra_context["onedrive_verification_uri"] = "https://microsoft.com/devicelogin"

                extra_context["show_dropbox_auth"] = is_dropbox
                extra_context["dropbox_account_id"] = object_id
                extra_context["dropbox_pending"] = is_dropbox and (
                    obj.pk in _pending_auth or (obj.dropbox_pending_device_code and not obj.dropbox_refresh_token)
                )
                extra_context["dropbox_authorized"] = is_dropbox and bool(obj.dropbox_refresh_token)
                if is_dropbox and obj.pk in _pending_auth:
                    pending = _pending_auth[obj.pk]
                    extra_context["dropbox_device_code"] = pending.get("user_code", "")
                    extra_context["dropbox_verification_uri"] = pending.get("verification_uri", "")
                elif is_dropbox and obj.dropbox_pending_device_code and not obj.dropbox_refresh_token:
                    extra_context["dropbox_device_code"] = "(授权进行中，请在 Dropbox 页面完成授权后刷新)"
                    extra_context["dropbox_verification_uri"] = "https://www.dropbox.com/oauth2/authorize"
            except Exception:
                logger.debug(
                    "构建云存储授权上下文失败（已忽略）: object_id=%s",
                    object_id,
                    exc_info=True,
                )

        return super().changeform_view(request, object_id, form_url, extra_context)

    def gdrive_status(self, obj):  # type: ignore[no-untyped-def]  # pragma: no cover
        if obj.storage_type != "google_drive":
            return "-"
        if obj.gdrive_auth_mode == "oauth":
            if obj.gdrive_refresh_token:
                return format_html('<span style="color:green">{}</span>', "已授权 (OAuth2)")
            if not obj.gdrive_client_id and obj.gdrive_service_account_json:
                return format_html('<span style="color:green">{}</span>', "已配置 (SA)")
            return format_html('<span style="color:red">{}</span>', "未授权 (OAuth2)")
        if obj.gdrive_service_account_json:
            return format_html('<span style="color:green">{}</span>', "已配置 (SA)")
        return format_html('<span style="color:red">{}</span>', "未配置 (SA)")

    gdrive_status.short_description = "Google Drive 状态"  # type: ignore[attr-defined]

    def onedrive_status(self, obj):  # type: ignore[no-untyped-def]  # pragma: no cover
        if obj.storage_type != "onedrive":
            return "-"
        if obj.onedrive_refresh_token:
            return format_html('<span style="color:green">{}</span>', "已授权")
        return format_html('<span style="color:red">{}</span>', "未授权")

    onedrive_status.short_description = "OneDrive 状态"  # type: ignore[attr-defined]

    def dropbox_status(self, obj):  # type: ignore[no-untyped-def]  # pragma: no cover
        if obj.storage_type != "dropbox":
            return "-"
        if obj.dropbox_refresh_token:
            return format_html('<span style="color:green">{}</span>', "已授权")
        return format_html('<span style="color:red">{}</span>', "未授权")

    dropbox_status.short_description = "Dropbox 状态"  # type: ignore[attr-defined]


def resume_pending_device_code_polls() -> None:  # pragma: no cover
    """进程启动时恢复未完成的 device code 轮询。

    解决 runserver auto-reload 杀死后台线程的问题：
    device_code 已持久化到数据库，进程重启后从此处恢复轮询。
    """
    import logging

    from django.db.models import Q
    from django.utils import timezone

    logger = logging.getLogger("apps.cloud_storage")

    now = timezone.now()

    # OneDrive: 查找有未完成 device_code 且未过期的账号
    onedrive_pending = CloudStorageAccount.objects.filter(
        Q(onedrive_pending_device_code__isnull=False) & ~Q(onedrive_pending_device_code=""),
        Q(onedrive_pending_expires_at__gt=now) | Q(onedrive_pending_expires_at__isnull=True),
        onedrive_refresh_token="",  # 尚未成功授权
    )
    for account in onedrive_pending:
        logger.info("恢复 OneDrive device code 轮询: account_id=%d", account.id)
        _pending_auth[account.id] = {"user_code": "(恢复中)", "verification_uri": "https://microsoft.com/devicelogin"}
        thread = threading.Thread(
            target=_poll_device_code,
            args=(account.id, account.onedrive_pending_device_code, 5, 180),
            daemon=True,
        )
        thread.start()

    # Dropbox
    dropbox_pending = CloudStorageAccount.objects.filter(
        Q(dropbox_pending_device_code__isnull=False) & ~Q(dropbox_pending_device_code=""),
        Q(dropbox_pending_expires_at__gt=now) | Q(dropbox_pending_expires_at__isnull=True),
        dropbox_refresh_token="",
    )
    for account in dropbox_pending:
        logger.info("恢复 Dropbox device code 轮询: account_id=%d", account.id)
        _pending_auth[account.id] = {
            "user_code": "(恢复中)",
            "verification_uri": "https://www.dropbox.com/oauth2/authorize",
        }
        thread = threading.Thread(
            target=_poll_dropbox_device_code,
            args=(account.id, account.dropbox_pending_device_code, 5, 180),
            daemon=True,
        )
        thread.start()

    # 清理已过期的 device_code
    expired_count = (
        CloudStorageAccount.objects.filter(
            onedrive_pending_expires_at__lte=now,
        )
        .exclude(onedrive_pending_device_code="")
        .update(
            onedrive_pending_device_code="",
            onedrive_pending_expires_at=None,
        )
    )
    expired_count += (
        CloudStorageAccount.objects.filter(
            dropbox_pending_expires_at__lte=now,
        )
        .exclude(dropbox_pending_device_code="")
        .update(
            dropbox_pending_device_code="",
            dropbox_pending_expires_at=None,
        )
    )
    if expired_count:
        logger.info("清理了 %d 个过期的 device code", expired_count)
