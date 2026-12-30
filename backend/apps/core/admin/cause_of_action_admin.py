"""
案由 Admin

提供 Django Admin 界面来管理案由数据,包括初始化、查看层级结构等功能.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, ClassVar

from django.contrib import admin, messages
from django.db.models import Count, Q, QuerySet
from django.http import HttpRequest, HttpResponse, HttpResponseNotAllowed, HttpResponseRedirect
from django.urls import URLPattern, path, reverse
from django.utils.html import format_html
from django.utils.safestring import SafeString

from apps.core.models import CauseOfAction

if TYPE_CHECKING:
    from apps.core.services.cause_court_initialization_service import CauseCourtInitializationService

logger = logging.getLogger(__name__)


def _get_initialization_service() -> CauseCourtInitializationService:
    """工厂函数:创建初始化服务实例"""
    from apps.core.services.cause_court_initialization_service import CauseCourtInitializationService

    return CauseCourtInitializationService()


@admin.register(CauseOfAction)
class CauseOfActionAdmin(admin.ModelAdmin):  # pragma: no cover
    """
    案由管理 Admin

    功能:
    - 查看所有案由数据
    - 按案件类型、层级、状态过滤
    - 显示层级结构
    - 初始化案由数据(从法院系统 API 获取)
    """

    list_display = [
        "code",
        "name",
        "case_type_display",
        "level",
        "parent_display",
        "status_display",
        "updated_at",
    ]

    list_filter = [
        "case_type",
        "level",
        "is_active",
        "is_deprecated",
    ]

    search_fields = [
        "code",
        "name",
    ]

    readonly_fields = [
        "code",
        "created_at",
        "updated_at",
        "deprecated_at",
    ]

    fieldsets: ClassVar[tuple[Any, ...]] = (
        (
            "基本信息",
            {
                "fields": (
                    "code",
                    "name",
                    "case_type",
                    "level",
                    "parent",
                )
            },
        ),
        (
            "状态",
            {
                "fields": (
                    "is_active",
                    "is_deprecated",
                    "deprecated_at",
                    "deprecated_reason",
                )
            },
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

    ordering = ["case_type", "level", "code"]

    list_per_page: ClassVar[int] = 50

    change_list_template = "admin/core/causeofaction/change_list.html"

    def formfield_for_foreignkey(self, db_field: Any, request: HttpRequest, **kwargs: Any) -> Any:  # pragma: no cover
        """优化 parent FK 字段的查询集，只加载非叶子节点作为可选父级"""
        if db_field.name == "parent":
            kwargs["queryset"] = (
                CauseOfAction.objects.filter(children__isnull=False).distinct().order_by("case_type", "code")
            )
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def get_queryset(self, request: HttpRequest) -> QuerySet[CauseOfAction]:  # pragma: no cover
        """预加载 parent 及 parent.parent，避免 list_display 中 N+1 查询"""
        return super().get_queryset(request).select_related("parent", "parent__parent", "parent__parent__parent")

    @admin.display(description="案件类型", ordering="case_type")
    def case_type_display(self, obj: CauseOfAction) -> SafeString:  # pragma: no cover
        """带颜色的案件类型显示"""
        color_map: dict[str, str] = {
            str(CauseOfAction.CaseType.CIVIL): "#28a745",
            str(CauseOfAction.CaseType.CRIMINAL): "#dc3545",
            str(CauseOfAction.CaseType.ADMINISTRATIVE): "#007bff",
        }
        color = color_map.get(str(obj.case_type), "#6c757d")
        return format_html(
            '<span style="background-color: {}; color: white; padding: 2px 8px; '
            'border-radius: 4px; font-size: 12px;">{}</span>',
            color,
            obj.get_case_type_display(),
        )

    @admin.display(description="上级案由")
    def parent_display(self, obj: CauseOfAction) -> SafeString:  # pragma: no cover
        """显示父级案由"""
        if obj.parent:
            return format_html(
                '<span title="{}">{}</span>',
                obj.parent.full_path,
                obj.parent.name,
            )
        return format_html('<span style="color: #999;">{}</span>', "—")

    @admin.display(description="状态")
    def status_display(self, obj: CauseOfAction) -> SafeString:  # pragma: no cover
        """状态显示"""
        if obj.is_deprecated:
            return format_html('<span style="color: #dc3545;">{}</span>', "⚠️ 已废弃")
        if not obj.is_active:
            return format_html('<span style="color: #ffc107;">{}</span>', "⏸️ 已禁用")
        return format_html('<span style="color: #28a745;">{}</span>', "✅ 正常")

    def get_urls(self) -> list[URLPattern]:  # pragma: no cover
        """添加自定义 URL"""
        urls = super().get_urls()
        custom_urls = [
            path(
                "initialize/",
                self.admin_site.admin_view(self.initialize_causes_view),
                name="core_causeofaction_initialize",
            ),
        ]
        return custom_urls + urls

    def changelist_view(
        self, request: HttpRequest, extra_context: dict[str, Any] | None = None
    ) -> HttpResponse:  # pragma: no cover
        """自定义列表页面"""
        extra_context = extra_context or {}

        # 单条聚合查询替代 6 条 COUNT 查询
        stats = CauseOfAction.objects.aggregate(
            total_count=Count("id"),
            active_count=Count("id", filter=Q(is_active=True, is_deprecated=False)),
            deprecated_count=Count("id", filter=Q(is_deprecated=True)),
            civil_count=Count("id", filter=Q(case_type=CauseOfAction.CaseType.CIVIL)),
            criminal_count=Count("id", filter=Q(case_type=CauseOfAction.CaseType.CRIMINAL)),
            administrative_count=Count("id", filter=Q(case_type=CauseOfAction.CaseType.ADMINISTRATIVE)),
        )

        extra_context["statistics"] = stats
        extra_context["show_initialize_button"] = False

        return super().changelist_view(request, extra_context=extra_context)

    def initialize_causes_view(self, request: HttpRequest) -> HttpResponse:  # pragma: no cover
        """初始化案由数据视图。

        S33-05（2026-11-23 二轮审计）两处修正：
        ① 这个 URL 只经 `admin_site.admin_view`（= `is_staff` 即可），但它是**写操作**，
           必须再要 `change` 权限，否则任何 staff 都能重跑全量案由初始化；
        ② 原实现 `with ThreadPoolExecutor(...) as executor: future.result(timeout=300)` ——
           `__exit__` 会 `shutdown(wait=True)`，把超时语义整个抵消（请求照样阻塞到下完为止）。
           改成显式 shutdown(wait=False)，超时就真的返回。

        安全（096-be-core-1）：仅接受 POST，避免 GET 导航触发跨站请求伪造（CSRF）写操作。
        """
        import concurrent.futures

        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])

        if not self.has_change_permission(request):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied("初始化案由数据需要 change 权限")

        try:
            service = _get_initialization_service()

            def run_async_init() -> Any:  # pragma: no cover
                """在独立线程中运行异步初始化"""
                import asyncio

                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                try:
                    return loop.run_until_complete(service.initialize_causes(lawyer_id=request.user.id))
                finally:
                    loop.close()

            # 使用线程池执行器在独立线程中运行异步代码。
            # 注意：**不能**用 `with`（其 __exit__ 会 shutdown(wait=True)，把 timeout 抵消掉）。
            executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="cause-init")
            try:
                future = executor.submit(run_async_init)
                result = future.result(timeout=120)
            except concurrent.futures.TimeoutError:
                executor.shutdown(wait=False)  # 后台继续跑完，但请求先返回
                raise
            else:
                executor.shutdown(wait=False)

            # 构建消息
            if result.success:
                msg = (
                    f"案由数据初始化成功!"
                    f"新增 {result.created} 条,"
                    f"更新 {result.updated} 条,"
                    f"废弃 {result.deprecated} 条,"
                    f"删除 {result.deleted} 条."
                )
                messages.success(request, msg)

                # 显示警告信息
                for warning in result.warnings:
                    messages.warning(request, warning)
            else:
                msg = (
                    f"案由数据初始化部分失败.新增 {result.created} 条,更新 {result.updated} 条,失败 {result.failed} 条."
                )
                messages.warning(request, msg)

                # 显示错误信息
                for error in result.errors[:5]:  # 最多显示 5 条错误
                    messages.error(request, error)

        except concurrent.futures.TimeoutError:
            messages.error(request, "初始化案由数据超时,请稍后重试")

        except Exception as e:
            logger.exception("初始化案由数据失败")
            messages.error(request, f"初始化案由数据失败: {e}")

        return HttpResponseRedirect(reverse("admin:core_causeofaction_changelist"))

    def has_add_permission(self, request: HttpRequest) -> bool:  # pragma: no cover
        """禁用手动添加功能(数据应通过初始化导入)"""
        return False

    def has_delete_permission(self, request: HttpRequest, obj: CauseOfAction | None = None) -> bool:  # pragma: no cover
        """禁用删除功能(数据应通过初始化管理)"""
        return False
