"""发票识别任务 Django Admin."""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

from django.contrib import admin
from django.http import HttpRequest, HttpResponse
from django.utils.html import format_html
from django.utils.safestring import SafeString
from django.utils.translation import gettext_lazy as _

from apps.invoice_recognition.models import InvoiceRecognitionTask, InvoiceRecognitionTaskStatus

logger = logging.getLogger("apps.invoice_recognition")


def _to_script_json(value: Any) -> str:
    """把配置序列化成可以内联进 ``<script>`` 的 JSON。

    组名是用户输入：不转义 ``<`` 的话，一个叫 ``</script>`` 的组名就能提前结束脚本块
    （存储型 XSS）。``\\u003c`` 在 JSON 字符串里合法，浏览器解析后仍是原字符。
    """
    import json

    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


@admin.register(InvoiceRecognitionTask)
class InvoiceRecognitionTaskAdmin(admin.ModelAdmin):  # pragma: no cover
    """发票识别任务管理。"""

    list_display = [
        "name",
        "status_display",
        "record_count",
        "total_amount_display",
        "created_at",
    ]
    list_filter = ["status"]
    search_fields = ["name"]
    ordering = ["-created_at"]
    readonly_fields = [
        "status",
        "created_by",
        "created_at",
        "finished_at",
    ]
    change_form_template = "admin/invoice_recognition/invoicerecognitiontask/change_form.html"

    def get_queryset(self, request: HttpRequest) -> Any:  # pragma: no cover
        """列表页发票数/总金额走 annotate，替代 record_count / total_amount_display
        每行各一次的 records.count() 与 service 聚合查询。"""
        from django.db.models import Count, DecimalField, Q, Sum, Value
        from django.db.models.functions import Coalesce

        return (
            super()
            .get_queryset(request)
            .annotate(
                _record_count=Count("records", distinct=True),
                _total_amount=Coalesce(
                    Sum("records__total_amount", filter=Q(records__is_duplicate=False)),
                    Value(0),
                    output_field=DecimalField(),
                ),
            )
        )

    def get_fields(  # type: ignore[override]  # pragma: no cover
        self,
        request: HttpRequest,
        obj: InvoiceRecognitionTask | None = None,
    ) -> list[str]:
        if obj is None:
            return ["name"]
        return ["name", "status", "created_by", "created_at", "finished_at"]

    def save_model(  # pragma: no cover
        self,
        request: HttpRequest,
        obj: InvoiceRecognitionTask,
        form: Any,
        change: bool,
    ) -> None:
        if not change and obj.created_by_id is None:
            obj.created_by = request.user

        merge_config_raw = request.POST.get("merge_config", "")
        if merge_config_raw:
            import json

            try:
                obj.merge_config = json.loads(merge_config_raw)
            except (ValueError, TypeError):
                pass
        super().save_model(request, obj, form, change)
        # 用户手调的分组写进去了 → 「历史科目」学习结果立即失效，下一单就能用上
        from apps.invoice_recognition.services.invoice_recognition_service import reset_subject_map_cache

        reset_subject_map_cache()

    def change_view(  # pragma: no cover
        self,
        request: HttpRequest,
        object_id: str,
        form_url: str = "",
        extra_context: dict[str, Any] | None = None,
    ) -> HttpResponse:
        extra: dict[str, Any] = extra_context or {}
        try:
            task = InvoiceRecognitionTask.objects.get(pk=object_id)
            grouped_data: dict[str, Any] = self._get_service().get_grouped_records(task.id)
            extra["invoice_task"] = task
            extra["invoice_grouped_data"] = grouped_data
            # 首屏就按「已保存配置 + 科目自动补齐」渲染，避免先看到一堆碎组再跳变
            extra["invoice_merge_config_json"] = _to_script_json(
                self._get_service().get_effective_merge_config(task.id)
            )
        except InvoiceRecognitionTask.DoesNotExist:
            pass
        return super().change_view(request, object_id, form_url, extra_context=extra)

    def status_display(self, obj: InvoiceRecognitionTask) -> SafeString:  # pragma: no cover
        color_map: dict[str, str] = {
            InvoiceRecognitionTaskStatus.PENDING: "orange",
            InvoiceRecognitionTaskStatus.PROCESSING: "blue",
            InvoiceRecognitionTaskStatus.COMPLETED: "green",
            InvoiceRecognitionTaskStatus.FAILED: "red",
        }
        label_map: dict[str, str] = {
            InvoiceRecognitionTaskStatus.PENDING: str(_("待处理")),
            InvoiceRecognitionTaskStatus.PROCESSING: str(_("处理中")),
            InvoiceRecognitionTaskStatus.COMPLETED: str(_("已完成")),
            InvoiceRecognitionTaskStatus.FAILED: str(_("失败")),
        }
        color = color_map.get(obj.status, "gray")
        label = label_map.get(obj.status, obj.status)
        return format_html('<span style="color: {}; font-weight: bold;">{}</span>', color, label)

    status_display.short_description = _("状态")  # type: ignore[attr-defined]

    def record_count(self, obj: InvoiceRecognitionTask) -> int:  # pragma: no cover
        annotated = getattr(obj, "_record_count", None)
        return int(annotated) if annotated is not None else int(obj.records.count())

    record_count.short_description = _("发票数量")  # type: ignore[attr-defined]

    def total_amount_display(self, obj: InvoiceRecognitionTask) -> str:  # pragma: no cover
        annotated = getattr(obj, "_total_amount", None)
        if annotated is not None:
            return f"¥{annotated}"
        try:
            amount: Decimal = self._get_service().get_total_amount(obj.id)
            return f"¥{amount}"
        except (TypeError, ValueError) as exc:
            logger.error("获取总金额失败: task_id=%s, error=%s", obj.id, exc)
            return "-"

    total_amount_display.short_description = _("非重复总金额")  # type: ignore[attr-defined]

    def _get_service(self) -> Any:  # pragma: no cover
        from apps.invoice_recognition.services.wiring import get_invoice_recognition_service

        return get_invoice_recognition_service()
