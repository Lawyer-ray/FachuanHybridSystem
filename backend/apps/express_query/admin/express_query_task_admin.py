from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable, Final

from django.contrib import admin, messages
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import SafeData

from apps.core.admin.filters import date_filter
from apps.express_query.models import ExpressCarrierType, ExpressQueryTask, ExpressQueryTool
from apps.express_query.services.task_service import create_and_enqueue_manual, create_and_enqueue_upload

# 运单号正则（与 TrackingExtractionService 保持一致）
_SF_PATTERN: Final[re.Pattern[str]] = re.compile(r"(?<![A-Z0-9])SF\d{10,20}(?![A-Z0-9])", re.IGNORECASE)
_EMS_PATTERN: Final[re.Pattern[str]] = re.compile(r"(?<!\d)\d{13}(?!\d)")


@admin.register(ExpressQueryTool)
class ExpressQueryToolAdmin(admin.ModelAdmin):  # pragma: no cover
    def changelist_view(  # pragma: no cover
        self,
        request: HttpRequest,
        extra_context: dict[str, Any] | None = None,
    ) -> TemplateResponse | HttpResponse:
        if request.method == "POST":
            return self._handle_post(request)

        context = {
            **self.admin_site.each_context(request),
            "title": "查询EMS/顺丰",
            "opts": self.model._meta,
            "has_view_permission": self.has_view_permission(request),
            "task_list_url": reverse("admin:express_query_expressquerytask_changelist"),
        }
        return TemplateResponse(request, "admin/express_query/workbench.html", context)

    def has_add_permission(self, request: HttpRequest) -> bool:  # pragma: no cover
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: ExpressQueryTool | None = None
    ) -> bool:  # pragma: no cover
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: ExpressQueryTool | None = None
    ) -> bool:  # pragma: no cover
        return False

    def get_model_perms(self, request: HttpRequest) -> dict[str, bool]:  # pragma: no cover
        return {"view": True}

    def _handle_post(self, request: HttpRequest) -> HttpResponseRedirect:  # pragma: no cover
        """处理POST请求：支持文件上传和手动输入运单号"""
        # 判断是文件上传还是手动输入
        tracking_number = str(request.POST.get("tracking_number", "")).strip().upper()
        carrier_type_raw = str(request.POST.get("carrier_type", "")).strip()

        if tracking_number and carrier_type_raw:
            # 手动输入模式
            return self._handle_manual_input(
                request=request,
                title=str(request.POST.get("title", "")).strip(),
                carrier_type=carrier_type_raw,
                tracking_number=tracking_number,
            )
        else:
            # 文件上传模式
            return self._handle_upload(request)

    def _handle_manual_input(  # pragma: no cover
        self,
        request: HttpRequest,
        title: str,
        carrier_type: str,
        tracking_number: str,
    ) -> HttpResponseRedirect:
        """处理手动输入运单号"""
        # 校验承运商
        if carrier_type not in {ExpressCarrierType.SF, ExpressCarrierType.EMS}:
            self.message_user(request, "不支持的承运商，仅允许顺丰(SF)和EMS(EMS)。", level=messages.ERROR)
            return HttpResponseRedirect(request.path)

        # 校验运单号格式
        if carrier_type == ExpressCarrierType.SF and not _SF_PATTERN.match(tracking_number):
            self.message_user(
                request,
                "顺丰单号格式错误：应为 SF 开头 + 10~20 位数字（如 SF1569188465678）。",
                level=messages.ERROR,
            )
            return HttpResponseRedirect(request.path)

        if carrier_type == ExpressCarrierType.EMS and not _EMS_PATTERN.match(tracking_number):
            self.message_user(
                request,
                "EMS 单号格式错误：应为 13 位纯数字（如 1313351023914）。",
                level=messages.ERROR,
            )
            return HttpResponseRedirect(request.path)

        # 建任务 + 入队下沉到 service：S39-03（2026-11-23 二轮审计）原实现把
        # 「建任务 → save → submit_task → 回写 queue_task_id」在上传路径里又抄了一遍，
        # 两条路径已经漂移 → 现在 admin 只做参数提取与 message_user。
        create_and_enqueue_manual(
            title=title,
            carrier_type=carrier_type,
            tracking_number=tracking_number,
            user=request.user,
        )

        self.message_user(
            request,
            "任务已创建并进入队列：%s-%s" % (carrier_type.upper(), tracking_number),
            level=messages.SUCCESS,
        )
        return HttpResponseRedirect(reverse("admin:express_query_expressquerytask_changelist"))

    def _handle_upload(self, request: HttpRequest) -> HttpResponseRedirect:  # pragma: no cover
        """处理文件上传"""
        upload_file = request.FILES.get("waybill_file")
        title = str(request.POST.get("title", "")).strip()

        if upload_file is None:
            self.message_user(request, "请先选择要上传的文件。", level=messages.ERROR)
            return HttpResponseRedirect(request.path)

        file_name = upload_file.name or ""
        if not file_name:
            self.message_user(request, "上传文件名无效。", level=messages.ERROR)
            return HttpResponseRedirect(request.path)

        extension = Path(file_name).suffix.lower()
        allowed_extensions = {".pdf", ".png", ".jpg", ".jpeg", ".webp"}
        if extension not in allowed_extensions:
            self.message_user(request, "仅支持 PDF、PNG、JPG、JPEG、WEBP 文件。", level=messages.ERROR)
            return HttpResponseRedirect(request.path)

        create_and_enqueue_upload(title=title, waybill_image=upload_file, user=request.user)

        self.message_user(request, "上传成功，任务已创建并进入队列。", level=messages.SUCCESS)
        return HttpResponseRedirect(reverse("admin:express_query_expressquerytask_changelist"))


@admin.register(ExpressQueryTask)
class ExpressQueryTaskAdmin(admin.ModelAdmin):  # pragma: no cover
    list_display = (
        "id",
        "title",
        "status_colored",
        "carrier_type",
        "tracking_number",
        "result_pdf_link",
        "created_by",
        "created_at",
    )
    list_per_page = 50
    list_filter = ("status", "carrier_type", date_filter("created_at"))
    search_fields = ("title", "tracking_number", "ocr_text", "error_message")
    readonly_fields = (
        "title",
        "waybill_image_link",
        "status",
        "carrier_type",
        "tracking_number",
        "ocr_text_display",
        "query_url_link",
        "result_pdf_link",
        "result_payload",
        "queue_task_id",
        "error_message",
        "created_by",
        "created_at",
        "started_at",
        "finished_at",
        "updated_at",
    )
    fieldsets = (
        ("上传信息", {"fields": ("title", "waybill_image_link")}),
        ("识别与查询结果", {"fields": ("status", "carrier_type", "tracking_number", "ocr_text_display")}),
        ("任务详情", {"fields": ("query_url_link", "result_pdf_link", "result_payload", "queue_task_id")}),
        ("错误信息", {"fields": ("error_message",), "classes": ("collapse",)}),
        ("时间信息", {"fields": ("created_by", "created_at", "started_at", "finished_at", "updated_at")}),
    )

    def has_add_permission(self, request: HttpRequest) -> bool:  # pragma: no cover
        return False

    def has_change_permission(
        self, request: HttpRequest, obj: ExpressQueryTask | None = None
    ) -> bool:  # pragma: no cover
        return False

    def has_delete_permission(
        self, request: HttpRequest, obj: ExpressQueryTask | None = None
    ) -> bool:  # pragma: no cover
        """删除必须同时满足：Django 模型 delete 权限 + 对象行级归属（管理员或创建人）。

        安全审计 146-be-express_query-1：原实现恒 return True，任何 is_staff 账号
        （即使对 express_query 无任何模型权限）都能直连 delete URL 删除他人快递任务，
        触发 post_delete 信号物理删除邮单影像与结果 PDF（不可逆）。
        """
        if not super().has_delete_permission(request, obj):
            return False
        if obj is None:
            return True
        return self._can_access_task(request.user, obj)

    def _can_access_task(self, user: Any, obj: ExpressQueryTask) -> bool:  # pragma: no cover
        from apps.core.security.admin_access import is_admin_user

        if is_admin_user(user):
            return True
        user_id = getattr(user, "id", None)
        return bool(user_id is not None and obj.created_by_id == user_id)

    def get_actions(self, request: HttpRequest, action_location: Any = ...) -> dict[str, Any]:  # pragma: no cover
        actions = super().get_actions(request)
        # 仅保留删除操作，移除其他批量操作
        if "delete_selected" in actions:
            return {"delete_selected": actions["delete_selected"]}
        return {}

    @admin.display(description="状态")
    def status_colored(self, obj: ExpressQueryTask) -> SafeData:  # pragma: no cover
        color_map: dict[str, str] = {
            "pending": "#ff9800",
            "ocr_parsing": "#8e24aa",
            "waiting_login": "#1e88e5",
            "querying": "#3949ab",
            "success": "#2e7d32",
            "failed": "#d32f2f",
        }
        color = color_map.get(obj.status, "#616161")
        return format_html('<span style="color:{};font-weight:700;">{}</span>', color, obj.status)

    @admin.display(description="邮单文件")
    def waybill_image_link(self, obj: ExpressQueryTask) -> SafeData | str:  # pragma: no cover
        if not obj.waybill_image:
            return "-"
        return format_html('<a href="{}" target="_blank">{}</a>', obj.waybill_image.url, obj.waybill_image.name)

    @admin.display(description="OCR 文本")
    def ocr_text_display(self, obj: ExpressQueryTask) -> SafeData | str:  # pragma: no cover
        if not obj.ocr_text:
            return "-"
        return format_html(
            '<div style="max-height:280px;overflow:auto;white-space:pre-wrap;'
            'background:#f5f5f5;padding:8px 10px;border-radius:4px;">{}</div>',
            obj.ocr_text,
        )

    @admin.display(description="查询URL")
    def query_url_link(self, obj: ExpressQueryTask) -> SafeData | str:  # pragma: no cover
        if not obj.query_url:
            return "-"
        return format_html('<a href="{}" target="_blank">{}</a>', obj.query_url, obj.query_url)

    @admin.display(description="结果 PDF")
    def result_pdf_link(self, obj: ExpressQueryTask) -> SafeData | str:  # pragma: no cover
        if not obj.result_pdf:
            return "-"
        return format_html('<a href="{}" target="_blank">{}</a>', obj.result_pdf.url, obj.result_pdf.name)

    def get_queryset(self, request: HttpRequest) -> QuerySet[ExpressQueryTask]:  # pragma: no cover
        """与 API `list_visible_tasks` 同口径：管理员看全量，其余只看自己创建的任务。"""
        from apps.core.security.admin_access import is_admin_user

        qs = super().get_queryset(request).select_related("created_by")
        user = getattr(request, "user", None)
        if user is None or not getattr(user, "is_authenticated", False):
            return qs.none()
        if is_admin_user(user):
            return qs
        return qs.filter(created_by=user)
