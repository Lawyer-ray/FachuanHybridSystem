from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, ClassVar, cast

from django.contrib import admin
from django.http import HttpRequest
from django.utils.translation import gettext_lazy as _
from simple_history.admin import SimpleHistoryAdmin

from apps.cases.admin.base_admin import BaseModelAdmin, BaseStackedInline, BaseTabularInline
from apps.cases.admin.case_chat_admin import CaseChatInline
from apps.cases.admin.case_forms_admin import (
    CaseAdminForm,
    CasePartyInlineForm,
    CasePartyInlineFormSet,
    SupervisingAuthorityInlineForm,
)
from apps.cases.admin.case_payment_inline import CaseClientPaymentInline
from apps.cases.admin.mixins import (
    CaseAdminActionsMixin,
    CaseAdminSaveMixin,
    CaseAdminServiceMixin,
    CaseAdminViewsMixin,
)
from apps.cases.models import (
    Case,
    CaseAssignment,
    CaseLog,
    CaseLogAttachment,
    CaseNumber,
    CaseParty,
    SupervisingAuthority,
)
from apps.contacts.admin import CaseContactInline
from apps.core.admin.mixins import AdminImportExportMixin

if TYPE_CHECKING:
    from django.db.models import QuerySet

logger = logging.getLogger(__name__)


class CasePartyInline(BaseTabularInline):  # pragma: no cover
    """案件当事人内联编辑组件"""

    model = CaseParty
    form = CasePartyInlineForm
    formset = CasePartyInlineFormSet
    extra = 0
    fields = ("client", "legal_status")
    classes = ["contract-party-inline"]

    def formfield_for_foreignkey(self, db_field: Any, request: HttpRequest, **kwargs: Any) -> Any:  # pragma: no cover
        """限制 client 下拉框只显示关联合同/补充协议的当事人"""
        if db_field.name == "client":
            from apps.client.models import Client
            from apps.contracts.models import ContractParty, SupplementaryAgreementParty

            contract_id = self._get_contract_id_from_request(request)
            if contract_id:
                # 合同直接当事人
                contract_client_ids = list(
                    ContractParty.objects.filter(contract_id=contract_id).values_list("client_id", flat=True)
                )
                # 补充协议当事人
                sa_client_ids = list(
                    SupplementaryAgreementParty.objects.filter(
                        supplementary_agreement__contract_id=contract_id
                    ).values_list("client_id", flat=True)
                )
                all_client_ids = set(contract_client_ids) | set(sa_client_ids)
                if all_client_ids:
                    # 案件已有当事人可能不在合同范围内（历史数据/合同变更），保留其选项，
                    # 否则编辑保存时 ModelChoiceField 报 invalid_choice 导致整表失败。
                    case_id = self._get_case_id_from_request(request)
                    if case_id:
                        all_client_ids.update(
                            CaseParty.objects.filter(case_id=case_id).values_list("client_id", flat=True)
                        )
                    kwargs["queryset"] = Client.objects.filter(id__in=all_client_ids)
                # 合同尚无当事人时不限制下拉（否则 Client.objects.none() 无法新增当事人）

        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def _get_case_id_from_request(self, request: HttpRequest) -> int | None:  # pragma: no cover
        """从请求 URL 中获取当前案件 ID"""
        import re

        match = re.search(r"/cases/case/(\d+)/change", request.path)
        return int(match.group(1)) if match else None

    def _get_contract_id_from_request(self, request: HttpRequest) -> int | None:  # pragma: no cover
        """从请求 URL 中获取当前案件关联的合同 ID（结果缓存在 request 上避免重复查询）"""
        from apps.cases.models import Case

        cache_attr = "_caseparty_contract_id_cache"
        if hasattr(request, cache_attr):
            return getattr(request, cache_attr)  # type: ignore[no-any-return]

        case_id = self._get_case_id_from_request(request)
        if case_id is None:
            return None

        try:
            case = Case.objects.values("contract_id").get(pk=case_id)
            result = case["contract_id"]
        except Case.DoesNotExist:
            result = None

        setattr(request, cache_attr, result)
        return result

    class Media:  # pragma: no cover
        js = (
            "cases/admin_caseparty.js",
            "cases/admin_case_form_utils.js",
            "cases/admin_case_form_contract.js",
            "cases/admin_case_form.js",
        )
        css: ClassVar[dict[str, tuple[str, ...]]] = {"all": ("cases/admin_caseparty.css",)}


class CaseAssignmentInline(BaseTabularInline):  # pragma: no cover
    model = CaseAssignment
    extra = 1
    fields = ("lawyer",)
    autocomplete_fields = ("lawyer",)


class SupervisingAuthorityInline(BaseTabularInline):  # pragma: no cover
    """主管机关内联"""

    model = SupervisingAuthority
    form = SupervisingAuthorityInlineForm
    extra = 1
    fields = ("name", "authority_type")


class CaseLogAttachmentInline(BaseTabularInline):  # pragma: no cover
    model = CaseLogAttachment
    extra = 0


class CaseNumberInline(BaseStackedInline):  # pragma: no cover
    model = CaseNumber
    extra = 1
    fieldsets = (
        (
            None,
            {
                "classes": ("case-number-doc-fieldset",),
                "fields": (
                    "document_file",
                    ("number", "document_name", "is_active"),
                    "document_content",
                ),
            },
        ),
        (
            "执行参数",
            {
                "classes": ("case-number-execution-fieldset",),
                "fields": (
                    ("execution_cutoff_date", "execution_paid_amount", "execution_use_deduction_order"),
                    ("execution_year_days", "execution_date_inclusion"),
                    "execution_manual_text",
                ),
            },
        ),
    )


class CaseLogInline(BaseStackedInline):  # pragma: no cover
    model = CaseLog
    extra = 0
    fields = ("content", "created_at")
    exclude = ("actor",)
    readonly_fields = ("created_at",)
    show_change_link = True
    verbose_name = ""
    verbose_name_plural = "日志"

    if BaseModelAdmin is not admin.ModelAdmin:
        pass


def serialize_case_obj(obj: Case) -> dict[str, object]:
    """将单个 Case 实例序列化为 dict（供 CaseAdmin 和 ContractAdmin 共用）。"""
    from apps.cases.services.case.case_export_serializer_service import serialize_case_obj as serialize_case_obj_service

    return serialize_case_obj_service(obj)


@admin.register(Case)
class CaseAdmin(
    CaseAdminActionsMixin,
    CaseAdminSaveMixin,
    CaseAdminViewsMixin,
    CaseAdminServiceMixin,
    AdminImportExportMixin,
    BaseModelAdmin,
):  # pragma: no cover
    form = CaseAdminForm
    autocomplete_fields = ["contract", "previous_case"]
    fieldsets = (
        (
            None,
            {
                "fields": (
                    "contract",
                    "name",
                    "case_type",
                    "status",
                    "cause_of_action",
                )
            },
        ),
        (
            _("阶段与建档"),
            {
                "fields": (
                    "start_date",
                    "current_stage",
                    "is_filed",
                    "filing_number",
                    "effective_date",
                    "specified_date",
                    "yz_wid",
                ),
            },
        ),
        (
            _("案件关联"),
            {
                "classes": ("collapse",),
                "fields": ("previous_case",),
            },
        ),
        (
            _("金额信息"),
            {
                "classes": ("collapse",),
                "fields": (
                    "target_amount",
                    "preservation_amount",
                ),
            },
        ),
    )
    list_display = (
        "id_link",
        "name_link",
        "case_type_display",
        "current_stage_display",
        "assigned_lawyers",
        "status",
        "start_date",
    )
    list_display_links = None
    list_per_page = 50
    list_filter = ("status", "case_type", "current_stage")
    search_fields = ("name", "filing_number", "case_numbers__number", "cause_of_action")
    ordering = ("-start_date",)
    change_form_template = "admin/cases/case/change_form.html"
    readonly_fields = ("filing_number",)
    export_model_name = "case"
    import_required_fields = ("name",)
    actions = [
        "create_feishu_chat_for_selected_cases",
        "mark_as_closed",
        "mark_as_active",
        "export_selected_as_json",
        "export_all_as_json",
    ]

    def get_queryset(self, request: HttpRequest) -> QuerySet[Case]:  # pragma: no cover
        qs = super().get_queryset(request)
        from apps.cases.services.case.case_access_policy import CaseAccessPolicy
        from apps.core.security.admin_access import apply_admin_access_filter

        qs = apply_admin_access_filter(request, qs, CaseAccessPolicy())
        filtered_qs: QuerySet[Case] = qs
        return filtered_qs.select_related(
            "contract",
        ).prefetch_related(
            "assignments__lawyer",
            "parties__client",
            "supervising_authorities",
            "case_numbers",
            "chats",
            "logs__attachments",
            "logs__reminders",
        )

    def changelist_view(
        self, request: HttpRequest, extra_context: dict[str, Any] | None = None
    ) -> Any:  # pragma: no cover
        from django.http import HttpResponseRedirect

        if "status__exact" not in request.GET and not request.session.get("case_changelist_visited"):
            request.session["case_changelist_visited"] = True
            return HttpResponseRedirect(f"{request.path}?status__exact=active")
        return super().changelist_view(request, extra_context=extra_context)

    class Media:  # pragma: no cover
        js = (
            "cases/admin_case_form_utils.js",
            "cases/admin_case_form_contract.js",
            "cases/admin_case_form.js",
            "cases/js/autocomplete.js",
            "cases/js/autocomplete_init.js",
            "cases/js/case_log_sort.js",
            "cases/js/litigation_fee.js",
        )
        css = {"all": ("cases/css/case_log_admin.css",)}

    inlines = [
        CasePartyInline,
        CaseAssignmentInline,
        SupervisingAuthorityInline,
        CaseNumberInline,
        CaseChatInline,
        CaseLogInline,
        CaseContactInline,
        CaseClientPaymentInline,
    ]

    def handle_json_import(  # pragma: no cover
        self, data_list: list[dict[str, object]], user: str, zip_file: object
    ) -> tuple[int, int, list[str]]:
        from apps.cases.services.case_import_service import build_case_import_service_for_admin

        case_svc = build_case_import_service_for_admin()
        admin_service = self._get_case_admin_service()
        return admin_service.import_cases_from_json_data(data_list, case_import_service=case_svc)

    def serialize_queryset(self, queryset: QuerySet[Case]) -> list[dict[str, object]]:  # pragma: no cover
        service = self._get_case_admin_service()
        return service.serialize_queryset_for_export(queryset)

    def get_file_paths(self, queryset: QuerySet[Case]) -> list[str]:  # pragma: no cover
        service = self._get_case_admin_service()
        return service.collect_file_paths_for_export(queryset)
