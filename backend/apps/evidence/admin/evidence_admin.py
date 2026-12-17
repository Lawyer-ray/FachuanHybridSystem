"""Django admin configuration."""

import logging
from collections import defaultdict
from typing import Any, ClassVar

from django.contrib import admin
from django.core.exceptions import ValidationError
from django.db.models import Count, QuerySet
from django.http import HttpRequest
from django.urls import reverse
from django.utils.html import format_html

from apps.evidence.models import EvidenceList, EvidenceListProxy, ListType

from .evidence import EvidenceItemInline, EvidenceListForm
from .evidence.mixins import EvidenceListAdminActionsMixin, EvidenceListAdminSaveMixin, EvidenceListAdminViewsMixin
from .hearing_mode import HearingModeAdminMixin

logger = logging.getLogger(__name__)


class EvidenceListAdminForm(EvidenceListForm):  # pragma: no cover
    """证据清单 Admin 表单：案件 6 类清单类型已用尽时在表单校验阶段拦截。"""

    def clean(self) -> dict[str, Any]:
        cleaned_data = super().clean()
        if not isinstance(cleaned_data, dict):
            return {}
        case = cleaned_data.get("case")
        if case is not None and self.instance.pk is None:
            existing_types = set(EvidenceList.objects.filter(case=case).values_list("list_type", flat=True))
            if all(list_type in existing_types for list_type, _label in ListType.choices):
                raise ValidationError("该案件已创建所有证据清单类型(最多6个)")
        return cleaned_data


@admin.register(EvidenceListProxy)
class EvidenceListAdmin(  # type: ignore[misc]  # get_form 与 ModelAdmin 的 MRO 签名冲突，mixin 侧已对齐仍不满足
    HearingModeAdminMixin,
    EvidenceListAdminViewsMixin,
    EvidenceListAdminActionsMixin,
    EvidenceListAdminSaveMixin,
    admin.ModelAdmin,
):  # pragma: no cover
    form = EvidenceListAdminForm

    list_display = (
        "title",
        "case_display",
        "list_type",
        "item_count_display",
        "order_range_display",
        "total_pages_display",
        "page_range_display",
        "export_version",
        "has_merged_pdf_display",
        "actions_display",
        "hearing_mode_link",
        "updated_at",
    )

    list_filter = ("case", "list_type")
    search_fields = ("title", "case__name")
    ordering = ["case", "order"]
    autocomplete_fields = ("export_template",)

    readonly_fields = (
        "list_type",
        "order",
        "page_range_display",
        "order_range_display",
        "total_pages",
        "merged_pdf",
        "created_by",
        "created_at",
        "updated_at",
    )

    fieldsets = (
        (None, {"fields": ("case",)}),
        (
            "自动计算信息",
            {
                "fields": ("list_type", "order_range_display", "total_pages", "page_range_display"),
            },
        ),
        (
            "合并PDF",
            {
                "fields": ("merged_pdf",),
            },
        ),
        (
            "导出设置",
            {
                "fields": ("export_version", "export_template"),
                "classes": ("evidence-export-section",),
            },
        ),
        (
            "系统信息",
            {
                "fields": ("created_by", "created_at", "updated_at"),
                "classes": ("collapse",),
            },
        ),
    )

    inlines = [EvidenceItemInline]
    actions = ["merge_pdfs", "export_list_word", "export_list_zip"]
    list_select_related = ("case", "created_by")

    def get_queryset(self, request: Any) -> QuerySet:  # pragma: no cover
        # 安全审计（2026-10-19）：列表行级案件过滤——非管理员仅可见本所指派/授权案件下的证据清单
        from apps.evidence.admin.case_access import apply_case_related_admin_access_filter

        qs = apply_case_related_admin_access_filter(request, super().get_queryset(request))
        return qs.annotate(item_count=Count("items"))  # type: ignore[no-any-return]

    def formfield_for_foreignkey(self, db_field: Any, request: Any, **kwargs: Any) -> Any:  # pragma: no cover
        # 安全审计：case FK 可选项按行级案件口径过滤（同 get_queryset），防止跨案件越权写入
        if db_field.name == "case":
            from apps.evidence.admin.case_access import get_admin_accessible_case_queryset

            kwargs["queryset"] = get_admin_accessible_case_queryset(request)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def changelist_view(
        self, request: HttpRequest, extra_context: dict[str, Any] | None = None
    ) -> Any:  # pragma: no cover
        """覆写 changelist：批量预计算 start_order/start_page，消除链式遍历 N+1。

        对当前页涉及的每个 Case，一次性获取其所有 EvidenceList（含 item_count），
        按 order 排序后累加计算 start_order 和 start_page，写入实例 __dict__ 缓存。
        """
        response = super().changelist_view(request, extra_context)

        cl = getattr(self, "changelist_instance", None)
        if cl is None or not hasattr(cl, "result_list") or not cl.result_list:
            return response

        # 按 case_id 分组
        case_groups: dict[int, list[EvidenceList]] = defaultdict(list)
        for obj in cl.result_list:
            case_groups[obj.case_id].append(obj)

        for case_id, page_objs in case_groups.items():
            # 获取该 Case 的所有 EvidenceList（含 item_count 注解），按 order 排序
            all_lists = (
                EvidenceList.objects.filter(case_id=case_id)
                .annotate(_batch_item_count=Count("items"))
                .order_by("order", "pk")
                .only("pk", "order", "total_pages")
            )

            # 累加计算 start_order 和 start_page
            running_order = 1
            running_page = 1
            computed: dict[int, tuple[int, int]] = {}  # pk -> (start_order, start_page)
            for el in all_lists:
                computed[el.pk] = (running_order, running_page)
                item_cnt = getattr(el, "_batch_item_count", 0) or 0
                running_order += item_cnt
                running_page += el.total_pages or 0

            # 写入页面实例的 __dict__（@property 优先检查 __dict__）
            for obj in page_objs:
                start_o, start_p = computed.get(obj.pk, (1, 1))
                obj.__dict__["_cached_start_order"] = start_o
                obj.__dict__["_cached_start_page"] = start_p

        return response

    @admin.display(description="开庭")
    def hearing_mode_link(self, obj: EvidenceList) -> str:  # pragma: no cover
        url = reverse("admin:evidence_hearing_mode", args=[obj.case_id])
        return format_html('<a class="button" href="{}" target="_blank">⚖️</a>', url)

    class Media:  # pragma: no cover
        css = {"all": ("evidence/css/evidence_admin.css",)}
        js = (
            "evidence/js/evidence_sortable.js",
            "evidence/js/evidence_merge.js",
            "evidence/js/evidence_list_type.js",
        )
