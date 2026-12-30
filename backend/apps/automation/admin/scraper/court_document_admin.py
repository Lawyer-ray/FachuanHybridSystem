"""
法院文书 Admin
提供文书记录的查看、搜索、过滤功能
"""

from __future__ import annotations

import logging
from typing import Any

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db.models import QuerySet
from django.http import HttpRequest
from django.utils.html import format_html
from django.utils.safestring import SafeString

from apps.automation.models import CourtDocument, DocumentDownloadStatus
from apps.core.admin.filters import date_filter

logger = logging.getLogger("apps.automation")


def _get_court_document_admin_service() -> Any:
    """工厂函数：创建法院文书管理服务"""
    from apps.automation.services.admin import CourtDocumentAdminService

    return CourtDocumentAdminService()


def _media_download_href(local_file_path: str) -> str:
    """构造 /media/ 下载链接的相对路径部分（兼容存量绝对/相对数据）。"""
    from apps.core.exceptions import ValidationException
    from apps.core.services.storage_service import normalize_to_media_rel

    try:
        return normalize_to_media_rel(local_file_path)
    except ValidationException:
        return local_file_path


@admin.register(CourtDocument)
class CourtDocumentAdmin(admin.ModelAdmin):  # pragma: no cover
    """
    法院文书管理 Admin

    功能：
    - 查看文书列表（文书名称、法院名称、下载状态、创建时间）
    - 查看文书详情（所有字段）
    - 搜索功能（文书名称、法院名称、文书编号）
    - 过滤器（下载状态、法院名称、创建时间）
    - 为已下载文书提供文件下载链接
    """

    list_display = [
        "id",
        "c_wsmc_display",
        "c_fymc_display",
        "download_status_display",
        "file_info_display",
        "created_at",
        "download_link",
    ]

    list_filter = [
        "download_status",
        "c_fymc",
        date_filter("created_at"),
        date_filter("downloaded_at"),
    ]

    search_fields = [
        "c_wsmc",
        "c_fymc",
        "c_wsbh",
        "c_sdbh",
    ]

    readonly_fields = [
        "id",
        "scraper_task",
        "case",
        "c_sdbh",
        "c_stbh",
        "wjlj",
        "c_wsbh",
        "c_wsmc",
        "c_fybh",
        "c_fymc",
        "c_wjgs",
        "dt_cjsj",
        "download_status",
        "local_file_path",
        "file_size",
        "file_size_display",
        "error_message",
        "created_at",
        "updated_at",
        "downloaded_at",
        "download_link_detail",
    ]

    fieldsets = (
        (
            "基本信息",
            {
                "fields": (
                    "id",
                    "scraper_task",
                    "case",
                )
            },
        ),
        (
            "文书信息",
            {
                "fields": (
                    "c_wsmc",
                    "c_wsbh",
                    "c_sdbh",
                    "c_stbh",
                    "c_fymc",
                    "c_fybh",
                    "c_wjgs",
                    "dt_cjsj",
                    "wjlj",
                )
            },
        ),
        (
            "下载状态",
            {
                "fields": (
                    "download_status",
                    "local_file_path",
                    "file_size",
                    "file_size_display",
                    "error_message",
                    "download_link_detail",
                )
            },
        ),
        (
            "时间信息",
            {
                "fields": (
                    "created_at",
                    "updated_at",
                    "downloaded_at",
                )
            },
        ),
    )

    ordering = ["-created_at"]
    date_hierarchy = "created_at"

    list_per_page = 20

    @admin.display(description="文书名称")
    def c_wsmc_display(self, obj: CourtDocument) -> SafeString:  # pragma: no cover
        """格式化显示文书名称"""
        return format_html(
            '<span style="font-weight: bold;">{}</span>',
            obj.c_wsmc[:50] + "..." if len(obj.c_wsmc) > 50 else obj.c_wsmc,
        )

    @admin.display(description="法院名称")
    def c_fymc_display(self, obj: CourtDocument) -> SafeString:  # pragma: no cover
        """格式化显示法院名称"""
        return format_html('<span style="color: var(--fc-primary);">{}</span>', obj.c_fymc)

    @admin.display(description="下载状态")
    def download_status_display(self, obj: CourtDocument) -> SafeString:  # pragma: no cover
        """带颜色的状态显示"""
        colors = {
            DocumentDownloadStatus.PENDING: "var(--fc-warning-text)",
            DocumentDownloadStatus.DOWNLOADING: "var(--fc-primary)",
            DocumentDownloadStatus.SUCCESS: "var(--fc-success-text)",
            DocumentDownloadStatus.FAILED: "var(--fc-error-text)",
        }
        icons = {
            DocumentDownloadStatus.PENDING: "⏳",
            DocumentDownloadStatus.DOWNLOADING: "⬇️",
            DocumentDownloadStatus.SUCCESS: "✅",
            DocumentDownloadStatus.FAILED: "❌",
        }
        color = colors.get(obj.download_status, "var(--fc-text-muted)")  # type: ignore[call-overload]
        icon = icons.get(obj.download_status, "")  # type: ignore[call-overload]

        return format_html(
            '<span style="color: {}; font-weight: bold;">{} {}</span>', color, icon, obj.get_download_status_display()
        )

    @admin.display(description="文件大小")
    def file_info_display(self, obj: CourtDocument) -> SafeString:  # pragma: no cover
        """显示文件信息"""
        if obj.file_size:
            size = obj.file_size
            if size >= 1024 * 1024:
                size_str = f"{size / (1024 * 1024):.2f} MB"
            elif size >= 1024:
                size_str = f"{size / 1024:.2f} KB"
            else:
                size_str = f"{size} B"

            return format_html('<span style="color: var(--fc-text-muted);">{}</span>', size_str)
        return format_html('<span style="color: var(--fc-text-disabled);">{}</span>', "-")

    @admin.display(description="文件大小")
    def file_size_display(self, obj: CourtDocument) -> SafeString:  # pragma: no cover
        """详情页显示文件大小"""
        if obj.file_size:
            size = obj.file_size
            if size >= 1024 * 1024:
                size_str = f"{size / (1024 * 1024):.2f} MB"
            elif size >= 1024:
                size_str = f"{size / 1024:.2f} KB"
            else:
                size_str = f"{size} B"

            return format_html(
                '<span style="color: var(--fc-primary); font-weight: bold;">{}</span> ({} 字节)', size_str, f"{size:,}"
            )
        return format_html('<span style="color: var(--fc-text-disabled);">{}</span>', "-")

    @admin.display(description="文件下载")
    def download_link(self, obj: CourtDocument) -> SafeString:  # pragma: no cover
        """列表页的下载链接"""
        if obj.download_status == DocumentDownloadStatus.SUCCESS and obj.local_file_path:
            return format_html(
                '<a href="/media/{}" target="_blank" '
                'style="background-color: var(--fc-success-text); color: var(--fc-bg-card); padding: 2px 8px; '
                "border-radius: 3px; text-decoration: none; display: inline-block; font-size: 12px; "
                'line-height: 1.4; white-space: nowrap;">'
                "{}</a>",
                _media_download_href(obj.local_file_path),
                "下载",
            )
        return format_html('<span style="color: var(--fc-text-disabled);">{}</span>', "-")

    @admin.display(description="文件下载")
    def download_link_detail(self, obj: CourtDocument) -> SafeString:  # pragma: no cover
        """详情页的下载链接"""
        if obj.download_status == DocumentDownloadStatus.SUCCESS and obj.local_file_path:
            from pathlib import Path

            filename = Path(obj.local_file_path).name

            return format_html(
                '<a href="/media/{}" target="_blank" title="{}" '
                'style="background-color: var(--fc-success-text); color: var(--fc-bg-card); padding: 6px 12px; '
                "border-radius: 4px; text-decoration: none; display: inline-block; font-size: 13px; "
                'line-height: 1.4; white-space: nowrap;">'
                "{}</a>",
                _media_download_href(obj.local_file_path),
                filename,
                "下载文件",
            )
        elif obj.download_status == DocumentDownloadStatus.FAILED:
            return format_html('<span style="color: var(--fc-error-text); font-weight: bold;">{}</span>', "下载失败")
        elif obj.download_status == DocumentDownloadStatus.DOWNLOADING:
            return format_html('<span style="color: var(--fc-primary); font-weight: bold;">{}</span>', "下载中...")
        else:
            return format_html('<span style="color: var(--fc-warning-text); font-weight: bold;">{}</span>', "待下载")

    def has_add_permission(self, request: HttpRequest) -> bool:  # pragma: no cover
        """禁用添加功能（文书记录由系统自动创建）"""
        return False

    def has_delete_permission(self, request: HttpRequest, obj: CourtDocument | None = None) -> bool:  # pragma: no cover
        """删除权限回到 Django 模型权限 `automation.delete_courtdocument`（superuser 仍为 True）。

        安全审计 036-be-automation-1：旧实现无条件 return True 绕过了 Admin 授权边界，
        任意 is_staff 即可直连 delete URL 删记录并触发 post_delete 清理物理文件。
        """
        return super().has_delete_permission(request, obj)

    def get_model_perms(self, request: HttpRequest) -> dict[str, bool]:  # pragma: no cover
        """隐藏 Admin 首页入口，但保留直接 URL 访问能力"""
        return {}

    # 定义批量操作
    actions = ["batch_download_documents", "batch_delete_with_files", "retry_failed_downloads"]

    @admin.action(description="批量下载选中的文书", permissions=["change"])
    def batch_download_documents(
        self, request: HttpRequest, queryset: QuerySet[CourtDocument]
    ) -> None:  # pragma: no cover
        """批量下载文书"""
        try:
            service = _get_court_document_admin_service()
            document_ids = list(queryset.values_list("id", flat=True))
            result = service.batch_download_documents(document_ids)

            self.message_user(request, f"✅ 已启动 {result['started_download']} 个文书的下载任务")

            if result["already_downloaded"] > 0:
                self.message_user(request, f"ℹ️ {result['already_downloaded']} 个文书已经下载完成")
        except Exception as e:
            self.message_user(request, f"❌ 批量下载失败: {e!s}", level=messages.ERROR)

    @admin.action(description="删除选中的文书（包含文件）", permissions=["delete"])
    def batch_delete_with_files(
        self, request: HttpRequest, queryset: QuerySet[CourtDocument]
    ) -> None:  # pragma: no cover
        """批量删除文书和文件（入口再做一次纵深校验，防直接调用绕过权限过滤）"""
        if not self.has_delete_permission(request):
            raise PermissionDenied
        document_ids = list(queryset.values_list("id", flat=True))
        logger.info(
            "Admin 请求批量删除法院文书",
            extra={
                "action": "batch_delete_with_files",
                "user_id": getattr(request.user, "pk", None),
                "document_ids": document_ids,
            },
        )
        try:
            service = _get_court_document_admin_service()
            result = service.batch_delete_documents(document_ids, delete_files=True)

            self.message_user(
                request, f"✅ 已删除 {result['deleted_records']} 条记录和 {result['deleted_files']} 个文件"
            )

            if result["file_errors"]:
                self.message_user(request, f"⚠️ {len(result['file_errors'])} 个文件删除失败", level=messages.WARNING)
        except Exception as e:
            self.message_user(request, f"❌ 批量删除失败: {e!s}", level=messages.ERROR)

    @admin.action(description="重试失败的下载", permissions=["change"])
    def retry_failed_downloads(
        self, request: HttpRequest, queryset: QuerySet[CourtDocument]
    ) -> None:  # pragma: no cover
        """重试失败的下载"""
        try:
            service = _get_court_document_admin_service()
            document_ids = list(queryset.values_list("id", flat=True))
            result = service.retry_failed_downloads(document_ids)

            self.message_user(request, result["message"])
        except Exception as e:
            self.message_user(request, f"❌ 重试失败: {e!s}", level=messages.ERROR)

    def get_queryset(self, request: HttpRequest) -> QuerySet[CourtDocument]:  # pragma: no cover
        """优化查询性能"""
        qs = super().get_queryset(request)
        return qs.select_related("scraper_task", "case")
