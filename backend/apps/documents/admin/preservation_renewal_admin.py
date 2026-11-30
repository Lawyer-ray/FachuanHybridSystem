"""续封申请书留痕 Admin：只读回看「当时识别成什么、出了哪份文件」。

为什么全字段只读：这张表是证据链（见 ``PreservationRenewalRecord`` 的模块注释），
改一行就等于伪造「当时识别到的内容」，所以后台只给看和下载，不给改。
删除保留——留痕里有失败记录和误上传件，需要能清理。
"""

from __future__ import annotations

import json
from typing import Any

from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest
from django.utils.html import format_html
from django.utils.safestring import SafeData

from apps.core.admin.filters import date_filter
from apps.documents.models import PreservationRenewalRecord


@admin.register(PreservationRenewalRecord)
class PreservationRenewalRecordAdmin(admin.ModelAdmin):  # pragma: no cover
    list_display = (
        "id",
        "original_names_display",
        "execution_number_display",
        "status_colored",
        "output_file_link",
        "created_by",
        "created_at",
    )
    list_per_page = 50
    #: 只按状态与时间筛：其余字段是 JSON，按它们筛既无索引也看不懂
    list_filter = ("status", date_filter("created_at"))
    #: JSONField 不支持 ``icontains``（Postgres 上 jsonb 没有 LIKE 语义），
    #: 所以搜索只落在 error_message 与人名上，别加 original_names / draft_json
    search_fields = ("error_message", "created_by__real_name")
    readonly_fields = (
        "original_names_display",
        "source_files_display",
        "status",
        "execution_number_display",
        "draft_json_display",
        "error_message",
        "output_file_link",
        "created_by",
        "created_at",
    )
    fieldsets = (
        ("上传信息", {"fields": ("original_names_display", "source_files_display")}),
        ("识别结果", {"fields": ("status", "execution_number_display", "draft_json_display")}),
        ("产物", {"fields": ("output_file_link",)}),
        ("错误信息", {"fields": ("error_message",), "classes": ("collapse",)}),
        ("时间信息", {"fields": ("created_by", "created_at")}),
    )

    def has_add_permission(self, request: HttpRequest) -> bool:  # pragma: no cover
        return False

    def has_change_permission(  # pragma: no cover
        self, request: HttpRequest, obj: PreservationRenewalRecord | None = None
    ) -> bool:
        return False

    def has_delete_permission(  # pragma: no cover
        self, request: HttpRequest, obj: PreservationRenewalRecord | None = None
    ) -> bool:
        return True

    def get_actions(self, request: HttpRequest, action_location: Any = ...) -> dict[str, Any]:  # pragma: no cover
        # 只留删除：续封留痕没有可以被批量改写的字段，其余批量动作都是噪音
        actions = super().get_actions(request)
        if "delete_selected" in actions:
            return {"delete_selected": actions["delete_selected"]}
        return {}

    def get_queryset(self, request: HttpRequest) -> QuerySet[PreservationRenewalRecord]:  # pragma: no cover
        return super().get_queryset(request).select_related("created_by")

    @admin.display(description="原文件名")
    def original_names_display(self, obj: PreservationRenewalRecord) -> str:  # pragma: no cover
        return "、".join(obj.original_names or []) or "-"

    @admin.display(description="执行案号")
    def execution_number_display(self, obj: PreservationRenewalRecord) -> str:  # pragma: no cover
        """取 draft_json 里的基础执行案号——这是律师认记录时唯一好认的锚点。"""
        return str((obj.draft_json or {}).get("execution_number") or "-")

    @admin.display(description="状态")
    def status_colored(self, obj: PreservationRenewalRecord) -> SafeData:  # pragma: no cover
        color_map: dict[str, str] = {
            PreservationRenewalRecord.Status.DRAFT: "#1e88e5",
            PreservationRenewalRecord.Status.SUCCESS: "#2e7d32",
            PreservationRenewalRecord.Status.FAILED: "#d32f2f",
        }
        color = color_map.get(obj.status, "#616161")
        return format_html('<span style="color:{};font-weight:700;">{}</span>', color, obj.get_status_display())

    @admin.display(description="产物文件")
    def output_file_link(self, obj: PreservationRenewalRecord) -> SafeData | str:  # pragma: no cover
        if not obj.output_file:
            return "-"
        return format_html('<a href="{}" target="_blank">{}</a>', obj.output_file.url, obj.output_file.name)

    @admin.display(description="上传件摘要")
    def source_files_display(self, obj: PreservationRenewalRecord) -> SafeData | str:  # pragma: no cover
        files = obj.source_files or []
        if not files:
            return "-"
        lines = [f"{item.get('name', '-')}（{item.get('size', '-')} 字节，{item.get('mime', '-')}）" for item in files]
        return format_html(
            '<div style="max-height:240px;overflow:auto;white-space:pre-wrap;'
            'background:#f5f5f5;padding:8px 10px;border-radius:4px;">{}</div>',
            "\n".join(lines),
        )

    @admin.display(description="识别结果")
    def draft_json_display(self, obj: PreservationRenewalRecord) -> SafeData | str:  # pragma: no cover
        if not obj.draft_json:
            return "-"
        return format_html(
            '<div style="max-height:400px;overflow:auto;white-space:pre-wrap;'
            'background:#f5f5f5;padding:8px 10px;border-radius:4px;">{}</div>',
            _pretty_json(obj.draft_json),
        )


def _pretty_json(payload: object) -> str:
    """缩进后的 JSON 文本；序列化失败时退回 ``str()``，后台不因展示失败而 500。"""
    try:
        return json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    except (TypeError, ValueError):
        return str(payload)
