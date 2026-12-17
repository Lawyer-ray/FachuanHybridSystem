"""
法院 Admin

提供 Django Admin 界面来管理法院数据,包括初始化、查看层级结构等功能.
"""

import asyncio
import logging
from typing import Any

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q, QuerySet
from django.http import HttpRequest, HttpResponse, HttpResponseNotAllowed, HttpResponseRedirect
from django.urls import URLPattern, path, reverse
from django.utils.html import format_html
from django.utils.safestring import SafeString

from apps.core.models import Court

logger = logging.getLogger(__name__)


def _get_initialization_service() -> Any:
    """工厂函数:创建初始化服务实例"""
    from apps.core.services.cause_court_initialization_service import CauseCourtInitializationService

    return CauseCourtInitializationService()


@admin.register(Court)
class CourtAdmin(admin.ModelAdmin):  # pragma: no cover
    """
    法院管理 Admin

    功能:
    - 查看所有法院数据
    - 按省份、层级、状态过滤
    - 显示层级结构
    - 初始化法院数据(从法院系统 API 获取)
    """

    list_display = [
        "code",
        "name",
        "level",
        "parent_display",
        "status_display",
        "updated_at",
    ]

    list_filter = [
        "level",
        "is_active",
    ]

    search_fields = [
        "code",
        "name",
    ]

    readonly_fields = [
        "code",
        "created_at",
        "updated_at",
    ]

    fieldsets = (
        (
            "基本信息",
            {
                "fields": (
                    "code",
                    "name",
                    "level",
                    "parent",
                )
            },
        ),
        (
            "状态",
            {"fields": ("is_active",)},
        ),
        (
            "时间信息",
            {
                "fields": (
                    "created_at",
                    "updated_at",
                ),
                "classes": ("collapse",),
            },
        ),
    )

    autocomplete_fields = ["parent"]

    list_select_related = ["parent"]

    ordering = ["province", "level", "name"]

    list_per_page = 50

    change_list_template = "admin/core/court/change_list.html"

    def get_queryset(self, request: HttpRequest) -> QuerySet[Court]:  # pragma: no cover
        """预取完整父级链，避免 full_path 递归访问触发 N+1 查询.

        法院最多 4 层（省 -> 高院 -> 中院 -> 基层），select_related 4 级 parent
        可覆盖最深路径，使 full_path 遍历全部在内存中完成.
        """
        return (
            super()
            .get_queryset(request)
            .select_related("parent", "parent__parent", "parent__parent__parent", "parent__parent__parent__parent")
        )

    def parent_display(self, obj: Court) -> SafeString:  # pragma: no cover
        """显示父级法院"""
        if obj.parent:
            return format_html(
                '<span title="{}">{}</span>',
                obj.parent.full_path,
                obj.parent.name,
            )
        return format_html('<span style="color: #999;">{}</span>', "—")

    parent_display.short_description = "上级法院"  # type: ignore[attr-defined]

    def status_display(self, obj: Court) -> SafeString:  # pragma: no cover
        """状态显示"""
        if not obj.is_active:
            return format_html('<span style="color: #ffc107;">{}</span>', "⏸️ 已禁用")
        return format_html('<span style="color: #28a745;">{}</span>', "✅ 正常")

    status_display.short_description = "状态"  # type: ignore[attr-defined]

    def get_urls(self) -> list[URLPattern]:  # pragma: no cover
        """添加自定义 URL"""
        urls = super().get_urls()
        custom_urls: list[URLPattern] = [
            path(
                "initialize/",
                self.admin_site.admin_view(self.initialize_courts_view),
                name="core_court_initialize",
            ),
        ]
        return custom_urls + urls

    def changelist_view(
        self, request: HttpRequest, extra_context: dict[str, Any] | None = None
    ) -> HttpResponse:  # pragma: no cover
        """自定义列表页面"""
        ctx: dict[str, Any] = extra_context or {}

        # mypy 1.8.0 对 values().annotate() 链有内部错误，用 Any 绕过
        _court_mgr: Any = Court.objects
        # 合并 total/active 两次 count 为一次 aggregate 查询
        counts: dict[str, Any] = _court_mgr.aggregate(
            total_count=Count("id"),
            active_count=Count("id", filter=Q(is_active=True)),
        )
        province_stats: list[Any] = list(
            _court_mgr.values("province").annotate(count=Count("id")).order_by("-count")[:10]
        )
        level_stats: list[Any] = list(_court_mgr.values("level").annotate(count=Count("id")).order_by("level"))

        ctx["statistics"] = {
            "total_count": counts["total_count"],
            "active_count": counts["active_count"],
            "province_stats": province_stats,
            "level_stats": level_stats,
        }
        ctx["show_initialize_button"] = False

        return super().changelist_view(request, extra_context=ctx)

    def initialize_courts_view(self, request: HttpRequest) -> HttpResponse:  # pragma: no cover
        """初始化法院数据视图"""
        import concurrent.futures

        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not self.has_change_permission(request):
            raise PermissionDenied("初始化法院数据需要 change 权限")

        try:
            service = _get_initialization_service()

            def run_async_init() -> Any:  # pragma: no cover
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                try:
                    return loop.run_until_complete(service.initialize_courts(lawyer_id=request.user.id))
                finally:
                    loop.close()

            # 不能用 with：其 __exit__ 会 shutdown(wait=True)，把 result(timeout=300) 的超时语义抵消。
            executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="court-init")
            try:
                future = executor.submit(run_async_init)
                result = future.result(timeout=300)
            except concurrent.futures.TimeoutError:
                executor.shutdown(wait=False)  # 后台继续跑完，但请求先返回
                raise
            else:
                executor.shutdown(wait=False)

            if result.success:
                msg = f"法院数据初始化成功!新增 {result.created} 条,更新 {result.updated} 条,删除 {result.deleted} 条."
                messages.success(request, msg)
                for warning in result.warnings:
                    messages.warning(request, warning)
            else:
                msg = (
                    f"法院数据初始化部分失败.新增 {result.created} 条,更新 {result.updated} 条,失败 {result.failed} 条."
                )
                messages.warning(request, msg)
                for error in result.errors[:5]:
                    messages.error(request, error)

        except concurrent.futures.TimeoutError:
            messages.error(request, "初始化法院数据超时,请稍后重试")
        except Exception as e:
            logger.exception("初始化法院数据失败")
            messages.error(request, f"初始化法院数据失败: {e}")

        return HttpResponseRedirect(reverse("admin:core_court_changelist"))

    def has_add_permission(self, request: HttpRequest) -> bool:  # pragma: no cover
        """禁用手动添加功能(数据应通过初始化导入)"""
        return False

    def has_delete_permission(self, request: HttpRequest, obj: Court | None = None) -> bool:  # pragma: no cover
        """禁用删除功能(数据应通过初始化管理)"""
        return False
