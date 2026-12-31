from __future__ import annotations

import json
import logging
import uuid
from typing import TYPE_CHECKING, Any, ClassVar

from django import forms
from django.contrib import admin
from django.db.models import Prefetch
from django.http import HttpRequest, JsonResponse
from django.template.response import TemplateResponse
from django.utils import timezone

logger = logging.getLogger(__name__)

from simple_history.admin import SimpleHistoryAdmin

from apps.cases.models import Case
from apps.cases.models import CaseAssignment as CaseAssignmentModel
from apps.cases.models import CaseLog, CaseParty
from apps.client.models import Client
from apps.contracts.admin.client_payment_admin import ClientPaymentRecordInline
from apps.contracts.admin.contract_inlines import (
    ContractAssignmentInline,
    ContractPartyInline,
    FinalizedMaterialInline,
    SupplementaryAgreementInline,
)
from apps.contracts.admin.contractpayment_admin import ContractPaymentInline
from apps.contracts.admin.mixins.action_mixin import ContractActionMixin
from apps.contracts.admin.mixins.display_mixin import ContractDisplayMixin
from apps.contracts.admin.mixins.save_mixin import ContractSaveMixin
from apps.contracts.models import (
    Contract,
    ContractAssignment,
    ContractFinanceLog,
    ContractParty,
    ContractStatus,
    FinalizedMaterial,
    SupplementaryAgreement,
    SupplementaryAgreementParty,
)
from apps.core.admin.base import BaseModelAdmin  # 解耦（2026-10-19）：nested_admin 兜底别名上提 core
from apps.core.admin.mixins import AdminImportExportMixin
from apps.core.models.enums import CaseStage

# --- Prefetch 优化：共享 Client queryset，避免重复查询 ---
_client_with_nested = Client.objects.prefetch_related("identity_docs", "property_clues__attachments")


def _client_file_path(client: Client) -> list[str]:
    """从 Client 的证件和财产线索附件中提取所有文件路径。"""
    paths: list[str] = []
    for doc in client.identity_docs.all():
        if doc.file_path:
            paths.append(doc.file_path)
    for clue in client.property_clues.all():
        for att in clue.attachments.all():
            if att.file_path:
                paths.append(att.file_path)
    return paths


if TYPE_CHECKING:
    from django.db.models import QuerySet


def serialize_contract_obj(obj: Any) -> dict[str, Any]:
    """将单个 Contract 实例序列化为 dict（供 ContractAdmin 和 CaseAdmin 共用）。"""
    from apps.contracts.services.contract.integrations import serialize_contract_obj as serialize_contract_obj_service

    result: dict[str, Any] = serialize_contract_obj_service(obj)
    return result


@admin.register(Contract)
class ContractAdmin(
    ContractDisplayMixin,
    ContractSaveMixin,
    ContractActionMixin,
    AdminImportExportMixin,
    SimpleHistoryAdmin,
    BaseModelAdmin,
):  # pragma: no cover
    class ContractAdminForm(forms.ModelForm[Contract]):  # pragma: no cover
        representation_stages = forms.MultipleChoiceField(
            choices=CaseStage.choices,
            required=False,
            widget=forms.SelectMultiple,
            label="代理阶段",
        )

        class Meta:  # pragma: no cover
            model = Contract
            fields = "__all__"

        def __init__(self, *args: Any, **kwargs: Any) -> None:  # pragma: no cover
            super().__init__(*args, **kwargs)
            if not getattr(self.instance, "pk", None):
                self.fields["status"].initial = ContractStatus.ACTIVE
                self.fields["specified_date"].initial = timezone.localdate()
            self.fields["representation_stages"].initial = list(
                getattr(self.instance, "representation_stages", []) or []
            )

        def clean(self) -> dict[str, Any]:  # pragma: no cover
            cleaned = super().clean() or {}

            # 顾问合同标题-日期一致性校验
            try:
                from apps.contracts.domain.validators import validate_advisor_contract_title_dates

                validate_advisor_contract_title_dates(
                    case_type=cleaned.get("case_type"),
                    title=cleaned.get("name"),
                    start_date=cleaned.get("start_date"),
                    end_date=cleaned.get("end_date"),
                )
            except Exception as exc:
                from apps.core.exceptions import ValidationException

                if isinstance(exc, ValidationException):
                    raise forms.ValidationError(str(exc)) from exc
                logger.exception("顾问合同标题日期校验异常")

            try:
                from apps.contracts.validators import normalize_representation_stages

                ctype = cleaned.get("case_type")
                rep = cleaned.get("representation_stages") or []
                cleaned["representation_stages"] = normalize_representation_stages(ctype, rep, strict=False)
            except Exception:
                logger.exception("contract_admin.clean: 规范化代理阶段失败")
            return cleaned

    form = ContractAdminForm
    list_display = (
        "id",
        "name_link",
        "case_type",
        "status",
        "get_primary_lawyer",
        "fee_mode",
        "fixed_amount",
        "risk_rate",
    )
    list_per_page = 50
    list_filter = ("case_type", "status", "fee_mode", "is_filed", ("specified_date", admin.DateFieldListFilter))
    search_fields = ("name", "filing_number", "law_firm_oa_case_number", "contract_parties__client__name")
    date_hierarchy = "specified_date"
    readonly_fields = (
        "get_primary_lawyer_display",
        "filing_number",
        "get_matched_template_display",
        "get_matched_folder_templates_display",
    )
    fieldsets = (
        (
            "基本信息",
            {
                "fields": ("name", "case_type", "status", "specified_date", "start_date", "end_date"),
            },
        ),
        (
            "收费信息",
            {
                "fields": ("fee_mode", "fixed_amount", "risk_rate", "custom_terms"),
            },
        ),
        (
            "建档信息",
            {
                "fields": ("is_filed", "filing_number"),
                "classes": ("collapse",),
            },
        ),
        (
            "代理阶段",
            {
                "fields": ("representation_stages",),
                "classes": ("collapse",),
            },
        ),
        (
            "律所OA信息",
            {
                "fields": ("law_firm_oa_url", "law_firm_oa_case_number", "law_firm_oa_guid"),
                "classes": ("collapse",),
            },
        ),
        (
            "归档设置",
            {
                "fields": ("compact_archive",),
                "classes": ("collapse",),
            },
        ),
    )
    export_model_name = "contract"
    import_required_fields = ("name",)
    actions = ["export_selected_as_json", "export_all_as_json", "archive_selected_contracts", "file_selected_contracts"]

    inlines: ClassVar = [
        ContractPartyInline,
        ContractAssignmentInline,
        SupplementaryAgreementInline,
        FinalizedMaterialInline,
        ContractPaymentInline,
        ClientPaymentRecordInline,
    ]

    class Media:  # pragma: no cover
        js = (
            "cases/admin_case_form_utils.js",
            "cases/admin_case_form_contract.js",
            "cases/admin_case_form.js",
        )

    change_form_template = "admin/contracts/contract/change_form.html"
    change_list_template = "admin/contracts/contract/change_list.html"

    @admin.action(description="批量归档选中合同")
    def archive_selected_contracts(self, request: HttpRequest, queryset: Any) -> None:  # pragma: no cover
        from django.db import transaction

        from apps.core.interfaces import ServiceLocator

        case_service = ServiceLocator.get_case_service()
        targets = list(queryset.exclude(status=ContractStatus.ARCHIVED))
        # 归档与结案同一事务：中途失败整体回滚；save() 而非 .update() 才能留 simple_history
        with transaction.atomic():
            for contract in targets:
                contract.status = ContractStatus.ARCHIVED
                contract.save(update_fields=["status", "updated_at"])
            # 逐个关闭关联案件（业务逻辑无法批量化）
            for contract in targets:
                closed = case_service.close_cases_by_contract_internal(contract.id)
                if closed:
                    logger.info("批量归档: 合同 %s 自动结案 %d 个关联案件", contract.id, closed)
        self.message_user(request, "已归档 %(count)d 个合同" % {"count": len(targets)})

    @admin.action(description="批量建档选中合同")
    def file_selected_contracts(self, request: HttpRequest, queryset: Any) -> None:  # pragma: no cover
        from django.db import transaction

        from apps.contracts.admin.wiring_admin import get_contract_admin_service

        service = get_contract_admin_service()
        saved_count = 0
        # 建档分配与落库同一事务：中途失败不留下「编号已分配、is_filed 仍 False」的半成品；
        # 逐条 save() 而非 .update() 才能写 simple_history
        with transaction.atomic():
            for contract in queryset.filter(is_filed=False):
                filing_number = service.handle_contract_filing_change(contract_id=contract.id, is_filed=True)
                if not filing_number:
                    continue
                contract.is_filed = True
                contract.filing_number = filing_number
                contract.save(update_fields=["is_filed", "filing_number", "updated_at"])
                saved_count += 1
        self.message_user(request, "已建档 %(count)d 个合同" % {"count": saved_count})

    def changelist_view(
        self, request: HttpRequest, extra_context: dict[str, Any] | None = None
    ) -> Any:  # pragma: no cover
        from django.http import HttpResponseRedirect

        if "status__exact" not in request.GET and not request.session.get("contract_changelist_visited"):
            request.session["contract_changelist_visited"] = True
            return HttpResponseRedirect(f"{request.path}?status__exact=active")
        # 保存筛选状态到 session，供详情页"返回列表"使用
        if request.GET:
            request.session["contract_changelist_filters"] = request.GET.urlencode()
        return super().changelist_view(request, extra_context=extra_context)

    def get_queryset(self, request: HttpRequest) -> Any:  # pragma: no cover
        qs = super().get_queryset(request)
        from apps.contracts.services.contract.domain.access_policy import ContractAccessPolicy
        from apps.core.security.admin_access import apply_admin_access_filter

        qs = apply_admin_access_filter(request, qs, ContractAccessPolicy())
        return qs.prefetch_related(
            "assignments__lawyer",
            "contract_parties__client",
            "supplementary_agreements__parties__client",
            "finalized_materials",
            "payments",
            "client_payment_records",
        )

    def get_urls(self) -> list[Any]:  # pragma: no cover
        from django.urls import path as urlpath

        urls = super().get_urls()
        custom = [
            # 新建页查 ID：合同尚无主键，走无 id 路由（查询逻辑不依赖 contract_id）
            urlpath(
                "lookup-oa-guid/",
                self.admin_site.admin_view(self.lookup_oa_guid_view),
                name="contracts_contract_lookup_oa_guid_add",
            ),
            # 新建页「同步」：按律所ID 拉 OA 案件详情回填表单（同样不依赖 contract_id）
            urlpath(
                "sync-oa-project/",
                self.admin_site.admin_view(self.sync_oa_project_view),
                name="contracts_contract_sync_oa_project_add",
            ),
            # 新建页「一键同步 OA」：按案号在同一 OA 会话内查 GUID + 拉详情回填表单
            urlpath(
                "sync-oa-by-case-no/",
                self.admin_site.admin_view(self.sync_oa_by_case_no_view),
                name="contracts_contract_sync_oa_by_case_no_add",
            ),
            urlpath(
                "batch-folder-binding/",
                self.admin_site.admin_view(self.batch_folder_binding_view),
                name="contracts_contract_batch_folder_binding",
            ),
            urlpath(
                "batch-folder-binding/preview/",
                self.admin_site.admin_view(self.batch_folder_binding_preview_view),
                name="contracts_contract_batch_folder_binding_preview",
            ),
            urlpath(
                "batch-folder-binding/save/",
                self.admin_site.admin_view(self.batch_folder_binding_save_view),
                name="contracts_contract_batch_folder_binding_save",
            ),
            urlpath(
                "batch-folder-binding/open-folder/",
                self.admin_site.admin_view(self.batch_folder_binding_open_folder_view),
                name="contracts_contract_batch_folder_binding_open_folder",
            ),
            urlpath(
                "<int:contract_id>/reorder-materials/",
                self.admin_site.admin_view(self.reorder_materials_view),
                name="contracts_contract_reorder_materials",
            ),
            urlpath(
                "<int:contract_id>/lookup-oa-guid/",
                self.admin_site.admin_view(self.lookup_oa_guid_view),
                name="contracts_contract_lookup_oa_guid",
            ),
            urlpath(
                "oa-sync/",
                self.admin_site.admin_view(self.oa_sync_view),
                name="contracts_contract_oa_sync",
            ),
            urlpath(
                "oa-sync/start/",
                self.admin_site.admin_view(self.oa_sync_start_view),
                name="contracts_contract_oa_sync_start",
            ),
            urlpath(
                "oa-sync/status/<int:session_id>/",
                self.admin_site.admin_view(self.oa_sync_status_view),
                name="contracts_contract_oa_sync_status",
            ),
            urlpath(
                "oa-sync/save/",
                self.admin_site.admin_view(self.oa_sync_save_view),
                name="contracts_contract_oa_sync_save",
            ),
            urlpath(
                "jtn-oa-import/",
                self.admin_site.admin_view(self.jtn_oa_import_view),
                name="contracts_contract_jtn_oa_import",
            ),
            # 拖拽导入合同：上传一份合同（docx/pdf），由 LLM 解析并回填新建表单
            urlpath(
                "auto-intake/options/",
                self.admin_site.admin_view(self.auto_intake_options_view),
                name="contracts_contract_auto_intake_options",
            ),
            urlpath(
                "auto-intake/analyze/",
                self.admin_site.admin_view(self.auto_intake_analyze_view),
                name="contracts_contract_auto_intake_analyze",
            ),
        ]
        return custom + urls  # type: ignore[no-any-return]

    def reorder_materials_view(self, request: HttpRequest, contract_id: int) -> Any:  # pragma: no cover
        if request.method != "POST":
            return JsonResponse({"error": "Method not allowed"}, status=405)
        if not self.has_change_permission(request):
            return JsonResponse({"error": "Permission denied"}, status=403)
        # 安全审计（2026-10-19）：补行级校验（口径同 display/archive mixin 各视图）
        from apps.contracts.admin.access import ensure_admin_contract_access

        ensure_admin_contract_access(request, contract_id)
        try:
            data = json.loads(request.body or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"error": "请求体不是合法 JSON"}, status=400)
        if not isinstance(data, dict) or not isinstance(data.get("ids", []), list):
            return JsonResponse({"error": "参数格式错误"}, status=400)
        ids: list[int] = []
        for raw_id in data.get("ids", []):
            if isinstance(raw_id, bool) or not isinstance(raw_id, (int, str)):
                return JsonResponse({"error": "参数格式错误"}, status=400)
            try:
                ids.append(int(raw_id))
            except (TypeError, ValueError):
                return JsonResponse({"error": "参数格式错误"}, status=400)
        order_by_id = {pk: i for i, pk in enumerate(ids)}
        materials = list(FinalizedMaterial.objects.filter(pk__in=ids, contract_id=contract_id))
        for material in materials:
            material.order = order_by_id.get(material.pk, 0)
        if materials:
            # 单条 bulk_update 语句本身原子：不会出现部分 order 生效、中途失败的半套排序
            FinalizedMaterial.objects.bulk_update(materials, ["order"])
        return JsonResponse({"ok": True})

    def lookup_oa_guid_view(
        self, request: HttpRequest, contract_id: int | None = None
    ) -> JsonResponse:  # pragma: no cover
        """按律所OA案件编号查询 OA 案件 GUID（案件管理页搜索，纯 HTTP 只读）。

        contract_id 仅服务于变更页旧路由（/<id>/lookup-oa-guid/），查询逻辑
        不依赖已保存的合同——新建页走无 id 路由直接查询。
        """
        if request.method != "POST":
            return JsonResponse({"ok": False, "error": "Method not allowed"}, status=405)
        if not self.has_change_permission(request):
            return JsonResponse({"ok": False, "error": "Permission denied"}, status=403)

        try:
            data = json.loads(request.body or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "请求体不是合法 JSON"}, status=400)

        case_no = str(data.get("case_no") or "").strip()
        if not case_no:
            return JsonResponse({"ok": False, "error": "请先填写律所OA案件编号"}, status=400)

        from apps.contracts.admin.wiring_admin import get_script_executor_service

        try:
            guids = get_script_executor_service().lookup_oa_case_guid(case_no=case_no, user=request.user)
        except RuntimeError as e:
            return JsonResponse({"ok": False, "error": str(e)})

        return JsonResponse({"ok": True, "guids": guids})

    def sync_oa_project_view(self, request: HttpRequest) -> JsonResponse:  # pragma: no cover
        """按律所ID（OA 案件 GUID）拉取 OA 案件详情，整形成新建合同表单的回填数据。

        纯 HTTP 读取 OA；用请求者本人的 OA 凭证。当事人名单会解析到本地 Client，
        本地缺失时按 OA 阵营自动建库（我方 / 非我方），便于前端直接勾选 inline 行。
        仅新建页使用（无行级对象可校验），权限门槛与「查询ID」一致。
        """
        if request.method != "POST":
            return JsonResponse({"ok": False, "error": "Method not allowed"}, status=405)
        if not self.has_change_permission(request):
            return JsonResponse({"ok": False, "error": "Permission denied"}, status=403)

        try:
            data = json.loads(request.body or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "请求体不是合法 JSON"}, status=400)

        guid = str(data.get("guid") or "").strip()
        if not guid:
            return JsonResponse({"ok": False, "error": "请先填写律所ID（可用「查询ID」按案号自动获取）"}, status=400)
        try:
            guid = str(uuid.UUID(guid))
        except ValueError:
            return JsonResponse({"ok": False, "error": "律所ID 格式不正确，应为 OA 案件 GUID"}, status=400)

        from apps.contracts.admin.wiring_admin import get_oa_party_resolution_service, get_script_executor_service
        from apps.contracts.services.contract.integrations.oa_project_sync_service import build_sync_payload

        try:
            oa_data = get_script_executor_service().fetch_oa_project_detail(keyid=guid, user=request.user)
        except RuntimeError as e:
            return JsonResponse({"ok": False, "error": str(e)})

        payload = build_sync_payload(oa_data)
        allow_create = request.user.has_perm("client.add_client")
        payload = get_oa_party_resolution_service().resolve_payload(payload, allow_create=allow_create)
        payload["auto_create_allowed"] = allow_create
        return JsonResponse({"ok": True, "data": payload})

    def sync_oa_by_case_no_view(self, request: HttpRequest) -> JsonResponse:  # pragma: no cover
        """按案号一键同步：同一 OA 会话内查 GUID 并拉详情，整形成新建合同表单回填数据。

        仅新建页使用（无行级对象可校验），权限门槛与「查询ID」「同步」一致。
        唯一命中返回 matched=1 + 可回填 payload；多命中返回 GUID 列表供前端选择；
        0 命中返回 ok=true/matched=0；OA 业务错误返回 ok=false + error 文案。
        """
        if request.method != "POST":
            return JsonResponse({"ok": False, "error": "Method not allowed"}, status=405)
        if not self.has_change_permission(request):
            return JsonResponse({"ok": False, "error": "Permission denied"}, status=403)

        try:
            data = json.loads(request.body or "{}")
        except json.JSONDecodeError:
            return JsonResponse({"ok": False, "error": "请求体不是合法 JSON"}, status=400)

        case_no = str(data.get("case_no") or "").strip()
        if not case_no:
            return JsonResponse({"ok": False, "error": "请先填写律所OA案件编号"}, status=400)

        from apps.contracts.admin.wiring_admin import get_oa_party_resolution_service, get_script_executor_service
        from apps.contracts.services.contract.integrations.oa_project_sync_service import build_sync_payload

        try:
            result = get_script_executor_service().lookup_and_fetch_oa_project(case_no=case_no, user=request.user)
        except RuntimeError as e:
            # 不回显异常原文（CodeQL py/stack-trace-exposure）：异常详情只进服务端日志，
            # 客户端拿到固定可操作提示（与 archive_mixin 同口径）。
            logger.warning("一键同步 OA 失败: %s", e)
            return JsonResponse({"ok": False, "error": "同步失败，请检查 OA 会话是否有效后重试"})

        matched = int(result.get("matched") or 0)
        if matched == 0:
            return JsonResponse({"ok": True, "matched": 0})
        if matched > 1:
            return JsonResponse({"ok": True, "matched": matched, "guids": list(result.get("guids") or [])})

        guid = str(result.get("guid") or "")
        oa_data = result.get("oa_data")
        if oa_data is None:
            return JsonResponse({"ok": False, "error": "未读到 OA 案件详情：律所ID 无效，或当前 OA 账号无权查看该案件"})
        payload = build_sync_payload(oa_data)
        allow_create = request.user.has_perm("client.add_client")
        payload = get_oa_party_resolution_service().resolve_payload(payload, allow_create=allow_create)
        payload["auto_create_allowed"] = allow_create
        return JsonResponse({"ok": True, "matched": 1, "guid": guid, "data": payload})

    # ── 拖拽导入合同（LLM 自动分析填充） ──────────────────────────────────

    def auto_intake_options_view(self, request: HttpRequest) -> JsonResponse:  # pragma: no cover
        """新建合同页初始化：返回可选大模型与上传限制。

        只读用户不应看到 AI 导入入口，因此要求 ``add`` 权限（本视图仅新建页用，
        无行级对象可校验）。
        """
        if not self.has_add_permission(request):
            return JsonResponse({"ok": False, "error": "无新增合同权限"}, status=403)

        from apps.contracts.services.contract.intake.intake_service import intake_options

        try:
            data = intake_options()
        except Exception:
            # 非预期异常不回显给客户端（CodeQL py/stack-trace-exposure）：异常详情
            # （堆栈 / 内部路径）只进服务端日志，客户端只拿到通用提示
            logger.exception("读取合同导入选项失败")
            return JsonResponse({"ok": False, "error": "读取模型列表失败，请稍后重试或联系管理员"}, status=500)
        return JsonResponse({"ok": True, "data": data})

    def auto_intake_analyze_view(self, request: HttpRequest) -> JsonResponse:  # pragma: no cover
        """接收一份合同文件，调用 LLM 解析并返回待回填草稿。

        刻意**不落业务表**：文件只进 ``MEDIA_ROOT/tmp/contract_intake/``，
        由既有定时任务按 mtime 清理；草稿由前端回填表单、用户复核后手动保存。
        """
        if request.method != "POST":
            return JsonResponse({"ok": False, "error": "Method not allowed"}, status=405)
        if not self.has_add_permission(request):
            return JsonResponse({"ok": False, "error": "无新增合同权限"}, status=403)

        upload = request.FILES.get("file")
        if upload is None:
            return JsonResponse({"ok": False, "error": "请选择要导入的合同文件"}, status=400)

        from apps.contracts.services.contract.intake.intake_service import (
            MAX_UPLOAD_BYTES,
            ContractIntakeError,
            analyze_contract,
            save_temp_upload,
        )

        if int(getattr(upload, "size", 0) or 0) > MAX_UPLOAD_BYTES:
            limit_mb = MAX_UPLOAD_BYTES // (1024 * 1024)
            return JsonResponse({"ok": False, "error": f"文件超过 {limit_mb}MB 上限"}, status=400)

        filename = str(getattr(upload, "name", "") or "")
        model_id = str(request.POST.get("model") or "").strip()
        temp_path: Any = None
        try:
            temp_path = save_temp_upload(upload, filename=filename)
            # 传 user：我方律所身份决定多律所合同的金额归属，登录律师兼承办人兜底
            result = analyze_contract(path=temp_path, filename=filename, model_id=model_id, user=request.user)
        except ContractIntakeError as exc:
            # 可预期错误（格式不支持 / 无文字层 / LLM 失败）：直接展示给用户
            return JsonResponse({"ok": False, "error": str(exc)}, status=400)
        except Exception:
            # 非预期异常不回显给客户端（CodeQL py/stack-trace-exposure）：异常详情
            # （堆栈 / 内部路径）只进服务端日志，客户端只拿到通用提示。
            # 注意上面 ContractIntakeError 分支是刻意的：那是我们自己编写的域错误，
            # 文案本就面向用户，保持原样透传。
            # extra 的 key 不能占用 LogRecord 内置属性名（filename/model 会冲突，ruff G101）
            logger.exception("合同自动分析失败", extra={"upload_name": filename, "llm_model": model_id})
            return JsonResponse({"ok": False, "error": "分析失败，请稍后重试或联系管理员"}, status=500)

        return JsonResponse({"ok": True, "data": result})

    def batch_folder_binding_view(self, request: HttpRequest) -> TemplateResponse:  # pragma: no cover
        if not self.has_view_permission(request):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied

        from apps.cloud_storage.browse_helper import list_active_cloud_accounts
        from apps.contracts.admin.wiring_admin import get_contract_batch_folder_binding_service

        service = get_contract_batch_folder_binding_service()
        context = self.admin_site.each_context(request)
        context.update(
            {
                "title": "合同批量绑定文件夹",
                "opts": self.model._meta,
                "cards": service.list_unbound_case_type_cards(),
                "cloud_accounts": list_active_cloud_accounts(),
                "batch_folder_binding_config": {
                    "previewUrl": "/admin/contracts/contract/batch-folder-binding/preview/",
                    "saveUrl": "/admin/contracts/contract/batch-folder-binding/save/",
                    "openFolderUrl": "/admin/contracts/contract/batch-folder-binding/open-folder/",
                    "changeListUrl": "/admin/contracts/contract/",
                },
            }
        )
        return TemplateResponse(request, "admin/contracts/contract/batch_folder_binding.html", context)

    def oa_sync_view(self, request: HttpRequest) -> TemplateResponse:  # pragma: no cover
        if not self.has_view_permission(request):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied

        from apps.contracts.admin.access import get_admin_accessible_contract_queryset
        from apps.contracts.admin.wiring_admin import get_contract_oa_sync_service

        service = get_contract_oa_sync_service()
        # 行级收敛（口径同 oa_sync_status_view S32-07）：list_missing_oa_contracts 无参、
        # 返回全库缺 OA 合同，必须按当前用户可访问合同过滤后再进模板上下文
        accessible_ids = set(get_admin_accessible_contract_queryset(request).values_list("id", flat=True))
        initial_contracts = [
            contract for contract in service.list_missing_oa_contracts() if contract.get("id") in accessible_ids
        ]
        context = self.admin_site.each_context(request)
        context.update(
            {
                "title": "合同OA信息同步",
                "opts": self.model._meta,
                "oa_sync_initial_contracts": initial_contracts,
                "oa_sync_config": {
                    "startUrl": "/admin/contracts/contract/oa-sync/start/",
                    "statusUrl": "/admin/contracts/contract/oa-sync/status/__SESSION_ID__/",
                    "saveUrl": "/admin/contracts/contract/oa-sync/save/",
                    "changeListUrl": "/admin/contracts/contract/",
                },
            }
        )
        return TemplateResponse(request, "admin/contracts/contract/oa_sync.html", context)

    def jtn_oa_import_view(self, request: HttpRequest) -> TemplateResponse:  # pragma: no cover
        """金诚同达OA导入独立页面 - 与列表页解耦，方便未来替换为其他律所OA"""
        if not self.has_change_permission(request):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied

        context = self.admin_site.each_context(request)
        context.update(
            {
                "title": "从OA导入案件",
                "opts": self.model._meta,
            }
        )
        return TemplateResponse(request, "admin/contracts/contract/jtn_oa_import.html", context)

    def response_add(self, request: Any, obj: Any, post_url_continue: Any = None) -> Any:  # pragma: no cover
        """新建合同后处理延迟文件夹绑定（新建页组件只记录选择，落库后补建绑定）。"""
        _apply_deferred_folder_binding(request, obj)
        return super().response_add(request, obj, post_url_continue)

    def oa_sync_start_view(self, request: HttpRequest) -> JsonResponse:  # pragma: no cover
        if request.method != "POST":
            return JsonResponse({"success": False, "message": "Method not allowed"}, status=405)
        if not self.has_change_permission(request):
            return JsonResponse({"success": False, "message": "Permission denied"}, status=403)

        from apps.contracts.admin.access import get_admin_accessible_contract_queryset
        from apps.contracts.admin.wiring_admin import get_contract_oa_sync_service

        # 后台任务 _build_missing_contract_queryset 无行级过滤、扫描全库合同；
        # 只允许对全库合同可见的用户发起（受限 staff 不得触发跨律所全量同步/复用全局会话）
        if get_admin_accessible_contract_queryset(request).count() != Contract.objects.count():
            return JsonResponse({"success": False, "message": "Permission denied"}, status=403)

        try:
            service = get_contract_oa_sync_service()
            session = service.create_or_get_active_session(started_by=request.user)
            session = service.submit_session_task(session=session)
            return JsonResponse(
                {
                    "success": True,
                    "message": "同步任务已启动",
                    "session_id": int(session.id),
                }
            )
        except (TypeError, ValueError) as exc:
            logger.exception("contract_oa_sync_start_failed")
            return JsonResponse({"success": False, "message": str(exc)}, status=400)

    def oa_sync_save_view(self, request: HttpRequest) -> JsonResponse:  # pragma: no cover
        if request.method != "POST":
            return JsonResponse({"success": False, "message": "Method not allowed"}, status=405)
        if not self.has_change_permission(request):
            return JsonResponse({"success": False, "message": "Permission denied"}, status=403)

        from apps.contracts.admin.wiring_admin import get_contract_oa_sync_service

        payload = self._parse_json_payload(request)
        entries = payload.get("entries")
        if not isinstance(entries, list):
            return JsonResponse({"success": False, "message": "参数格式错误"}, status=400)

        # 安全审计（2026-10-19）：补行级校验——entries 中涉及的存在合同必须可访问，
        # 无权合同整批 PermissionDenied（403）；不存在的合同 ID 留给 service 按行记 errors
        self._ensure_admin_contract_access_for_ids(
            request, [entry.get("id", entry.get("contract_id")) for entry in entries if isinstance(entry, dict)]
        )

        try:
            result = get_contract_oa_sync_service().save_manual_contract_oa_fields(updates=entries)
            # service 返回的 remaining_contracts 是全库清单（list_missing_oa_contracts 无参），
            # 必须按行级口径过滤，否则绕过 entries 校验泄漏全库缺 OA 合同
            remaining = result.get("remaining_contracts")
            if isinstance(remaining, list):
                from apps.contracts.admin.access import get_admin_accessible_contract_queryset

                accessible_ids = set(get_admin_accessible_contract_queryset(request).values_list("id", flat=True))
                result["remaining_contracts"] = [
                    contract for contract in remaining if contract.get("id") in accessible_ids
                ]
            message = "保存成功" if result.get("error_count", 0) == 0 else "部分保存成功，请检查错误项"
            return JsonResponse({"success": True, "message": message, **result})
        except Exception:
            logger.exception("contract_oa_sync_save_failed")
            return JsonResponse({"success": False, "message": "保存失败，请检查输入后重试"}, status=400)

    @staticmethod
    def _ensure_admin_contract_access_for_ids(request: HttpRequest, raw_contract_ids: list[Any]) -> None:
        """对一批合同 ID 做行级校验（仅校验存在的合同，无权即抛 PermissionDenied）。"""
        from apps.contracts.admin.access import ensure_admin_contract_access

        candidate_ids: set[int] = set()
        for raw_id in raw_contract_ids:
            try:
                cid = int(str(raw_id)) if raw_id is not None else 0
            except (TypeError, ValueError):
                continue  # 无效 ID 由各 service 按行记 errors
            if cid > 0:
                candidate_ids.add(cid)
        for existing_id in Contract.objects.filter(pk__in=candidate_ids).values_list("id", flat=True):
            ensure_admin_contract_access(request, existing_id)

    def oa_sync_status_view(self, request: HttpRequest, session_id: int) -> JsonResponse:  # pragma: no cover
        if request.method != "GET":
            return JsonResponse({"success": False, "message": "Method not allowed"}, status=405)
        if not self.has_view_permission(request):
            return JsonResponse({"success": False, "message": "Permission denied"}, status=403)

        from apps.contracts.admin.access import get_admin_accessible_contract_queryset
        from apps.contracts.admin.wiring_admin import get_contract_oa_sync_service

        service = get_contract_oa_sync_service()
        session = service.get_session(session_id=session_id)
        if session is None:
            return JsonResponse({"success": False, "message": "会话不存在"}, status=404)

        payload = service.build_status_payload(session=session)

        # S32-07（2026-11-23 二轮审计）：原实现只校验 ``has_view_permission``（模型级
        # contracts.view_contract），随后按纯 id 取会话并把 items / remaining_contracts
        # 原样返回——受限用户能从批量同步会话里读到**他人的**合同名、案号与 OA 候选。
        # 现在按 get_queryset 同款行级口径（get_admin_accessible_contract_queryset）
        # 逐项过滤这两个列表；总量/计数仍保留会话全局进度（那是批次进度，不按人切分）。
        accessible_ids = set(get_admin_accessible_contract_queryset(request).values_list("id", flat=True))
        payload["items"] = [item for item in payload.get("items") or [] if item.get("contract_id") in accessible_ids]
        payload["remaining_contracts"] = [
            contract for contract in payload.get("remaining_contracts") or [] if contract.get("id") in accessible_ids
        ]

        return JsonResponse({"success": True, **payload})

    def batch_folder_binding_preview_view(self, request: HttpRequest) -> JsonResponse:  # pragma: no cover
        if request.method != "POST":
            return JsonResponse({"success": False, "message": "Method not allowed"}, status=405)
        if not self.has_change_permission(request):
            return JsonResponse({"success": False, "message": "Permission denied"}, status=403)

        from apps.contracts.admin.access import get_admin_accessible_contract_queryset
        from apps.contracts.admin.wiring_admin import get_contract_batch_folder_binding_service

        payload = self._parse_json_payload(request)
        case_type_roots = payload.get("case_type_roots")
        if not isinstance(case_type_roots, list):
            return JsonResponse({"success": False, "message": "参数格式错误"}, status=400)

        try:
            # 安全审计（2026-10-19）：预览候选按行级口径过滤（同 get_queryset），
            # 不再泄漏无权合同的名称/案号；契约与 save 视图的行级校验口径一致
            data = get_contract_batch_folder_binding_service().preview(
                case_type_roots=case_type_roots,
                contract_qs=get_admin_accessible_contract_queryset(request),
            )
            return JsonResponse({"success": True, **data})
        except Exception as exc:
            logger.exception("contract_batch_folder_binding_preview_failed")
            return JsonResponse({"success": False, "message": str(exc)}, status=400)

    def batch_folder_binding_save_view(self, request: HttpRequest) -> JsonResponse:  # pragma: no cover
        if request.method != "POST":
            return JsonResponse({"success": False, "message": "Method not allowed"}, status=405)
        if not self.has_change_permission(request):
            return JsonResponse({"success": False, "message": "Permission denied"}, status=403)

        from apps.contracts.admin.wiring_admin import get_contract_batch_folder_binding_service

        payload = self._parse_json_payload(request)
        case_type_roots = payload.get("case_type_roots")
        contract_selections = payload.get("contract_selections")
        if not isinstance(case_type_roots, list) or not isinstance(contract_selections, list):
            return JsonResponse({"success": False, "message": "参数格式错误"}, status=400)

        # 安全审计（2026-10-19）：补行级校验——绑定的目标合同必须可访问，
        # 无权合同整批 PermissionDenied（403）
        self._ensure_admin_contract_access_for_ids(
            request,
            [item.get("contract_id") for item in contract_selections if isinstance(item, dict)],
        )

        try:
            result = get_contract_batch_folder_binding_service().save(
                case_type_roots=case_type_roots,
                contract_selections=contract_selections,
            )
            return JsonResponse({"success": True, **result})
        except Exception as exc:
            logger.exception("contract_batch_folder_binding_save_failed")
            return JsonResponse({"success": False, "message": str(exc)}, status=400)

    def batch_folder_binding_open_folder_view(self, request: HttpRequest) -> JsonResponse:  # pragma: no cover
        # 安全审计（2026-10-19）：本视图只按 root_path/folder_path 打开本地目录，
        # 不引用任何合同（无 contract_id 可供行级校验）；路径越界由
        # service._validate_selected_folder 的目录包含校验兜底
        if request.method != "POST":
            return JsonResponse({"success": False, "message": "Method not allowed"}, status=405)
        if not self.has_change_permission(request):
            return JsonResponse({"success": False, "message": "Permission denied"}, status=403)

        from apps.contracts.admin.wiring_admin import get_contract_batch_folder_binding_service

        payload = self._parse_json_payload(request)
        root_path = str(payload.get("root_path") or "").strip()
        folder_path = str(payload.get("folder_path") or "").strip()
        storage_type = str(payload.get("storage_type") or "local").strip()
        if not root_path or not folder_path:
            return JsonResponse({"success": False, "message": "缺少路径参数"}, status=400)

        from apps.core.exceptions import PermissionDenied as CorePermissionDenied

        try:
            get_contract_batch_folder_binding_service().open_folder(
                root_path=root_path,
                folder_path=folder_path,
                storage_type=storage_type,
            )
            return JsonResponse({"success": True, "message": "已打开文件夹"})
        except CorePermissionDenied as exc:
            # 安全审计（第三波 p2h-06 / 070-be-contracts-2）：越界路径 403
            logger.warning("contract_batch_folder_binding_open_folder_forbidden")
            return JsonResponse({"success": False, "message": str(exc.message)}, status=403)
        except Exception as exc:
            logger.exception("contract_batch_folder_binding_open_folder_failed")
            return JsonResponse({"success": False, "message": str(exc)}, status=400)

    def _parse_json_payload(self, request: HttpRequest) -> dict[str, Any]:  # pragma: no cover
        try:
            data = json.loads(request.body.decode("utf-8"))
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}

    def handle_json_import(  # pragma: no cover
        self, data_list: list[dict[str, Any]], user: str, zip_file: Any
    ) -> tuple[int, int, list[str]]:
        from apps.contracts.services.contract_import_service import build_contract_import_service_for_admin

        contract_svc = build_contract_import_service_for_admin()

        success = skipped = 0
        errors: list[str] = []
        for i, item in enumerate(data_list, 1):
            try:
                filing_number = item.get("filing_number")
                before = Contract.objects.filter(filing_number=filing_number).exists() if filing_number else False
                contract_svc.resolve(item)  # type: ignore[arg-type]
                if before:
                    skipped += 1
                else:
                    success += 1
            except Exception as exc:
                logger.exception("导入合同失败", extra={"index": i, "contract_name": item.get("name", "?")})
                # 汇总行只回错误类型名：异常原文可能带堆栈/内部路径，full detail 在服务端日志
                errors.append(f"[{i}] {item.get('name', '?')} ({type(exc).__name__})")
        return success, skipped, errors

    def serialize_queryset(self, queryset: QuerySet[Contract]) -> list[dict[str, Any]]:  # pragma: no cover
        result = []
        for obj in queryset.prefetch_related(
            # 合同当事人 + 客户（含证件、财产线索）
            Prefetch(
                "contract_parties",
                queryset=ContractParty.objects.prefetch_related(
                    Prefetch("client", queryset=_client_with_nested),
                ),
            ),
            # 律师指派（FK → select_related 减少查询）
            Prefetch("assignments", queryset=ContractAssignment.objects.select_related("lawyer")),
            "finalized_materials",
            # 补充协议 + 当事人
            Prefetch(
                "supplementary_agreements",
                queryset=SupplementaryAgreement.objects.prefetch_related(
                    Prefetch(
                        "parties",
                        queryset=SupplementaryAgreementParty.objects.prefetch_related(
                            Prefetch("client", queryset=_client_with_nested),
                        ),
                    ),
                ),
            ),
            "payments__invoices",
            # 财务日志（FK → select_related）
            Prefetch("finance_logs", queryset=ContractFinanceLog.objects.select_related("actor")),
            "client_payment_records",
            # 案件（嵌套 prefetch）
            Prefetch(
                "cases",
                queryset=Case.objects.prefetch_related(
                    Prefetch(
                        "parties",
                        queryset=CaseParty.objects.prefetch_related(
                            Prefetch("client", queryset=_client_with_nested),
                        ),
                    ),
                    Prefetch("assignments", queryset=CaseAssignmentModel.objects.select_related("lawyer")),
                    "supervising_authorities",
                    "case_numbers",
                    "chats",
                    Prefetch(
                        "logs",
                        queryset=CaseLog.objects.select_related("actor").prefetch_related("attachments"),
                    ),
                ),
            ),
        ):
            result.append(serialize_contract_obj(obj))
        return result

    def get_file_paths(self, queryset: QuerySet[Contract]) -> list[str]:  # pragma: no cover
        seen: set[str] = set()
        paths: list[str] = []

        def _add(p: str) -> None:  # pragma: no cover
            if p and p not in seen:
                seen.add(p)
                paths.append(p)

        for obj in queryset.prefetch_related(
            "finalized_materials",
            "client_payment_records",
            "payments__invoices",
            # 合同当事人 + 客户（含证件、财产线索），共享 Client queryset
            Prefetch(
                "contract_parties",
                queryset=ContractParty.objects.prefetch_related(
                    Prefetch("client", queryset=_client_with_nested),
                ),
            ),
        ):
            for m in obj.finalized_materials.all():
                _add(m.file_path)
            for r in obj.client_payment_records.all():
                _add(r.image_path)
            for p in obj.payments.all():
                for inv in p.invoices.all():
                    _add(inv.file_path)
            for p in obj.contract_parties.all():
                for path in _client_file_path(p.client):
                    _add(path)
        return paths


def _apply_deferred_folder_binding(request: HttpRequest, contract: Any) -> None:  # pragma: no cover
    """新建合同页的延迟文件夹绑定：把表单隐藏字段里的选择落到 ContractFolderBinding。

    前端 deferred 模式（合同尚无主键）只把选择写进 _add_folder_path 等隐藏
    字段随表单提交，本函数在合同落库后补建绑定；失败只提示不阻断（合同已
    保存，不能因绑定失败丢表单）。云存储账号沿用 API 层同一解析服务。
    """
    from django.contrib import messages

    folder_path = str(request.POST.get("_add_folder_path") or "").strip()
    if not folder_path:
        return

    from apps.contracts.admin.wiring_admin import get_contract_folder_binding_service

    storage_type = str(request.POST.get("_add_storage_type") or "local").strip() or "local"
    storage_account = None
    if storage_type != "local":
        account_id_raw = str(request.POST.get("_add_storage_account_id") or "").strip()
        if not account_id_raw.isdigit():
            messages.warning(request, "文件夹绑定未成功：云存储账号无效")
            return

        from asgiref.sync import async_to_sync

        from apps.cloud_storage.account_service import resolve_active_storage_account
        from apps.core.exceptions import ValidationException

        try:
            storage_account = async_to_sync(resolve_active_storage_account)(int(account_id_raw), storage_type)
        except (ValidationException, ValueError):
            messages.warning(request, "文件夹绑定未成功：云存储账号无效")
            return

    try:
        get_contract_folder_binding_service().create_binding(
            owner_id=contract.pk,
            folder_path=folder_path,
            storage_type=storage_type,
            storage_account=storage_account,
        )
    except Exception:
        logger.warning("新建合同延迟绑定文件夹失败: contract=%s path=%s", contract.pk, folder_path, exc_info=True)
        messages.warning(request, "文件夹绑定未成功，请联系管理员")
        return
    messages.success(request, f"已绑定文件夹：{folder_path}")
