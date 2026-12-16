"""客户回款记录 Admin 配置"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from django import forms
from django.contrib import admin
from django.db import transaction
from django.db.models import QuerySet
from django.http import HttpRequest
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from simple_history.admin import SimpleHistoryAdmin

from apps.contracts.models import ClientPaymentRecord
from apps.core.admin.filters import date_filter

if TYPE_CHECKING:
    BaseTabularInline = admin.TabularInline
else:
    try:
        import nested_admin

        BaseTabularInline = nested_admin.NestedTabularInline
    except ImportError:
        BaseTabularInline = admin.TabularInline  # type: ignore[assignment,misc]


class ClientPaymentRecordAdminForm(forms.ModelForm[ClientPaymentRecord]):  # pragma: no cover
    """客户回款记录表单"""

    image = forms.ImageField(
        required=False,
        label=_("上传凭证图片"),
        help_text=_("支持 JPG、PNG、JPEG，最大 10MB"),
    )

    class Meta:  # pragma: no cover
        model = ClientPaymentRecord
        fields = ("contract", "case", "amount", "image", "note")
        widgets = {
            "note": forms.Textarea(attrs={"rows": 3, "cols": 40}),
        }

    def __init__(self, *args: Any, admin_request: HttpRequest | None = None, **kwargs: Any) -> None:  # pragma: no cover
        super().__init__(*args, **kwargs)

        from apps.cases.models import Case

        # 行级权限：GET initial / POST data 里的 contract 都不可信，只允许列出当前用户可访问合同下的案件
        accessible_contract_ids: Any = None
        if admin_request is not None:
            from apps.contracts.admin.access import get_admin_accessible_contract_queryset

            accessible_contract_ids = get_admin_accessible_contract_queryset(admin_request).values("pk")

        def _cases_for(contract_id: Any) -> Any:
            if accessible_contract_ids is None:
                return Case.objects.none()
            return Case.objects.filter(contract_id=contract_id, contract_id__in=accessible_contract_ids)

        # 如果是编辑模式，根据已有的 contract_id 过滤案件
        if self.instance and self.instance.pk and self.instance.contract_id:
            self.fields["case"].queryset = _cases_for(self.instance.contract_id)  # type: ignore[attr-defined]
        # 如果是新建模式，但通过 URL 参数传入了 contract_id
        elif "initial" in kwargs and "contract" in kwargs["initial"]:
            contract_id = kwargs["initial"]["contract"]
            self.fields["case"].queryset = _cases_for(contract_id)  # type: ignore[attr-defined]
        # 如果是新建模式且有 GET 参数 contract
        elif hasattr(self, "data") and self.data and "contract" in self.data:
            contract_id = self.data.get("contract")
            self.fields["case"].queryset = _cases_for(contract_id) if contract_id else Case.objects.none()  # type: ignore[attr-defined]
        else:
            # 默认为空（用户选择合同后会通过 JS 动态加载）
            self.fields["case"].queryset = Case.objects.none()  # type: ignore[attr-defined]

    def clean(self) -> dict[str, Any]:  # pragma: no cover
        cleaned_data = super().clean()
        if not isinstance(cleaned_data, dict):
            return {}
        contract = cleaned_data.get("contract")
        case = cleaned_data.get("case")

        # 验证案件归属
        if contract and case:
            if case.contract_id != contract.id:
                raise forms.ValidationError(_("所选案件不属于该合同"))

        return cleaned_data

    def save(self, commit: bool = True) -> ClientPaymentRecord:  # pragma: no cover
        """保存表单实例（凭证图片不在这里落盘）。

        S32-08（2026-11-23 二轮审计）：原实现在这里也处理图片（编辑态先删旧图、再把
        新图写到磁盘并把 ``instance.image_path`` 指向它），而 ``save_model`` 的编辑
        分支随后又「删一次旧图 → 再写一次」——删掉的正是这里刚写的那份，同一次上传
        写两遍磁盘、删一遍刚写的文件；第二次 ``save_image`` 失败（超 10MB / 扩展名
        不符）时，第一次写的文件还会残留成孤儿。现在图片只在
        ``ClientPaymentRecordAdmin.save_model`` 存一次（新建与编辑两条路径都在那里），
        本方法只负责普通的表单字段保存。
        """
        instance = super().save(commit=False)

        if commit:
            instance.save()

        return instance


class ClientPaymentRecordInline(BaseTabularInline[ClientPaymentRecord, ClientPaymentRecord]):  # pragma: no cover
    model = ClientPaymentRecord
    extra = 0
    fields = ("case", "amount", "note")
    verbose_name = _("客户回款")
    verbose_name_plural = _("客户回款")
    autocomplete_fields: ClassVar = ["case"]

    def get_formset(self, request: HttpRequest, obj: Any = None, **kwargs: Any) -> Any:  # pragma: no cover
        FormSet = super().get_formset(request, obj, **kwargs)

        contract_id = obj.pk if obj else None

        original_init = FormSet.__init__

        def patched_init(self_fs: Any, data: Any = None, files: Any = None, **kw: Any) -> None:  # pragma: no cover
            original_init(self_fs, data=data, files=files, **kw)
            from apps.cases.models import Case

            if contract_id:
                case_qs = Case.objects.filter(contract_id=contract_id)
            else:
                case_qs = Case.objects.none()
            for form in self_fs.forms:
                if "case" in form.fields:
                    form.fields["case"].queryset = case_qs

        FormSet.__init__ = patched_init  # type: ignore[assignment]
        return FormSet

    class Media:  # pragma: no cover
        css = {"all": ("contracts/css/client_payment_inline.css",)}


@admin.register(ClientPaymentRecord)
class ClientPaymentRecordAdmin(admin.ModelAdmin):  # pragma: no cover
    """客户回款记录 Admin"""

    form = ClientPaymentRecordAdminForm
    list_display = ("id", "contract", "case", "amount", "created_at")
    list_filter = ("contract", date_filter("created_at"))
    search_fields = ("contract__name", "note")
    autocomplete_fields = ("contract",)
    readonly_fields = ("created_at", "image_preview")
    fieldsets: ClassVar = (
        (
            None,
            {
                "fields": ("contract", "case", "amount", "note"),
            },
        ),
        (
            _("凭证图片"),
            {
                "fields": ("image", "image_preview"),
            },
        ),
        (
            _("系统信息"),
            {
                "fields": ("created_at",),
            },
        ),
    )

    def get_form(
        self, request: HttpRequest, obj: Any = None, change: bool = False, **kwargs: Any
    ) -> Any:  # pragma: no cover
        """把当前请求注入表单，供案件下拉按合同行级权限过滤（GET initial / POST data 均不可信）。"""
        form_class = ClientPaymentRecordAdminForm
        request_ref = request

        def _bound_init(form_self: Any, *args: Any, **init_kwargs: Any) -> None:
            init_kwargs["admin_request"] = request_ref
            form_class.__init__(form_self, *args, **init_kwargs)

        kwargs["form"] = type(
            "RequestBoundClientPaymentRecordAdminForm",
            (form_class,),
            {"__init__": _bound_init},
        )
        return super().get_form(request, obj=obj, change=change, **kwargs)

    def get_readonly_fields(self, request: HttpRequest, obj: Any = None) -> Any:  # pragma: no cover
        """编辑页合同不可改（save_model 的更新分支不改 contract_id，避免“保存成功但不生效”的静默失效）。"""
        fields = tuple(super().get_readonly_fields(request, obj))
        if obj is not None:
            return (*fields, "contract")
        return fields

    def get_queryset(
        self, request: HttpRequest
    ) -> QuerySet[ClientPaymentRecord, ClientPaymentRecord]:  # pragma: no cover
        """行级过滤：仅保留可访问合同下的回款记录（is_admin 全量）"""
        from apps.contracts.admin.access import apply_contract_related_admin_access_filter

        qs = super().get_queryset(request)
        return apply_contract_related_admin_access_filter(request, qs).select_related("contract", "case")  # type: ignore[no-any-return]

    def formfield_for_foreignkey(self, db_field: Any, request: HttpRequest, **kwargs: Any) -> Any:  # pragma: no cover
        """安全审计（2026-10-19）：contract FK 可选项按行级口径过滤（同 get_queryset），
        防止受限用户通过表单把回款记录挂到他人合同下（跨合同越权写入）。"""
        if db_field.name == "contract":
            from apps.contracts.admin.access import get_admin_accessible_contract_queryset

            kwargs["queryset"] = get_admin_accessible_contract_queryset(request)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    @admin.display(description=_("图片预览"))
    def image_preview(self, obj: ClientPaymentRecord) -> str:  # pragma: no cover
        """展示图片预览"""
        if not obj.pk or not obj.image_path:
            return "-"

        from apps.contracts.admin.wiring_admin import get_client_payment_image_service

        image_service = get_client_payment_image_service()
        url = image_service.get_image_url(obj.image_path)
        return format_html(
            '<a href="{}" target="_blank"><img src="{}" style="max-width:200px;max-height:200px;" /></a>',
            url,
            url,
        )

    def get_urls(self) -> list[Any]:  # pragma: no cover
        """添加自定义 URL"""
        from django.urls import path

        urls = super().get_urls()
        custom_urls = [
            path(
                "get-cases-by-contract/",
                self.admin_site.admin_view(self.get_cases_by_contract_view),
                name="contracts_clientpaymentrecord_get_cases",
            ),
        ]
        return custom_urls + urls

    def get_cases_by_contract_view(self, request: HttpRequest) -> Any:  # pragma: no cover
        """AJAX 端点：根据合同 ID 获取案件列表"""
        from django.http import JsonResponse

        from apps.cases.models import Case

        if not self.has_view_permission(request):
            return JsonResponse({"cases": [], "error": "无权限"}, status=403)

        contract_id = request.GET.get("contract_id")
        if not contract_id:
            return JsonResponse({"cases": []})

        # 安全审计（2026-10-19）：contract_id 补行级校验（口径同 get_queryset），
        # 无权合同直接 PermissionDenied（403），防止跨合同探测案件列表
        from apps.contracts.admin.access import ensure_admin_contract_access

        try:
            ensure_admin_contract_access(request, int(contract_id))
        except ValueError:
            return JsonResponse({"cases": [], "error": "参数无效"}, status=400)

        cases = Case.objects.filter(contract_id=contract_id).values("id", "name")
        return JsonResponse({"cases": list(cases)})

    def save_model(
        self, request: HttpRequest, obj: ClientPaymentRecord, form: Any, change: bool
    ) -> None:  # pragma: no cover
        """保存模型时调用 Service 层验证"""
        from apps.contracts.admin.access import ensure_admin_contract_access

        # 安全审计（2026-10-19）：保存前对 obj.contract 做行级二次校验
        # （防表单可选项被绕过 / 陈旧选项写入他人合同）
        if obj.contract_id:
            ensure_admin_contract_access(request, obj.contract_id)

        from apps.contracts.admin.wiring_admin import (
            get_client_payment_image_service,
            get_client_payment_record_service,
        )

        service = get_client_payment_record_service()
        uploaded_file = form.cleaned_data.get("image")

        if not change:
            # 新建：通过 Service 创建
            case_id = obj.case_id if obj.case_id else None
            created = service.create_payment_record(
                contract_id=obj.contract_id,
                amount=obj.amount,
                case_id=case_id,
                note=obj.note or "",
            )
            # 更新实例 ID
            obj.pk = created.pk
            obj.id = created.id

            # 处理图片上传
            if uploaded_file:
                image_service = get_client_payment_image_service()
                image_path = image_service.save_image(uploaded_file, created.id)
                created.image_path = image_path
                created.save(update_fields=["image_path"])
        else:
            # 更新：通过 Service 更新
            case_id = obj.case_id if obj.case_id else None
            service.update_payment_record(
                record_id=obj.id,
                amount=obj.amount,
                case_id=case_id,
                note=obj.note,
            )

            # 处理图片上传：先存新图，入库成功后再删旧图（新图被拒时旧凭证不能先丢）
            if uploaded_file:
                image_service = get_client_payment_image_service()
                old_image_path = obj.image_path
                image_path = image_service.save_image(uploaded_file, obj.id)
                obj.image_path = image_path
                obj.save(update_fields=["image_path"])
                if old_image_path and old_image_path != image_path:
                    transaction.on_commit(lambda: image_service.delete_image(old_image_path))

    def delete_model(self, request: HttpRequest, obj: ClientPaymentRecord) -> None:  # pragma: no cover
        """删除模型时调用 Service 层"""
        from apps.contracts.admin.wiring_admin import get_client_payment_record_service

        service = get_client_payment_record_service()
        service.delete_payment_record(obj.id)

    def delete_queryset(  # pragma: no cover
        self, request: HttpRequest, queryset: QuerySet[ClientPaymentRecord, ClientPaymentRecord]
    ) -> None:
        """批量删除时调用 Service 层（需逐条处理关联图片清理）"""
        from apps.contracts.admin.wiring_admin import get_client_payment_record_service

        service = get_client_payment_record_service()
        record_ids = list(queryset.values_list("id", flat=True))
        for record_id in record_ids:
            service.delete_payment_record(record_id)

    class Media:  # pragma: no cover
        js = ("admin/js/jquery.init.js", "contracts/js/client_payment_admin.js")
