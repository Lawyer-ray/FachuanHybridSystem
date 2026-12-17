from __future__ import annotations

from typing import Any, ClassVar

from django import forms
from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest
from django.utils.html import format_html
from simple_history.admin import SimpleHistoryAdmin

from apps.contracts.models import ContractPayment, Invoice, InvoiceStatus
from apps.core.admin.base import BaseModelAdmin, BaseTabularInline  # 解耦（2026-10-19）：nested_admin 兜底别名上提 core
from apps.core.admin.filters import date_filter

#: 上传发票时，除文件字段外还要从表单合并到 service 新建记录上的模型字段。
#: `InvoiceInline` 眼下只渲染 file/total_amount，其余字段留在这里是为了「哪天
#: 表单重新暴露它们时不会被静默丢弃」（见 `InvoiceAdminForm.save` 的 S32-09 注释）。
_MERGED_INVOICE_FORM_FIELDS = (
    "invoice_code",
    "invoice_number",
    "invoice_date",
    "amount",
    "tax_amount",
    "total_amount",
    "remark",
)


class InvoiceAdminForm(forms.ModelForm[Invoice]):  # pragma: no cover
    file = forms.FileField(
        required=False,
        label="上传发票",
        help_text="支持 PDF、JPG、JPEG、PNG，最大 20MB",
    )

    class Meta:  # pragma: no cover
        model = Invoice
        fields = (
            "file",
            "original_filename",
            "invoice_code",
            "invoice_number",
            "invoice_date",
            "amount",
            "tax_amount",
            "total_amount",
            "remark",
        )
        widgets = {
            "remark": forms.Textarea(attrs={"rows": 2, "cols": 20, "style": "width:160px;resize:vertical;"}),
        }

    def save(self, commit: bool = True) -> Invoice:  # pragma: no cover
        instance = super().save(commit=False)
        uploaded_file = self.cleaned_data.get("file")
        if uploaded_file:
            from apps.contracts.admin.wiring_admin import get_invoice_upload_service

            svc = get_invoice_upload_service()
            # Invoice.payment 现可为空（先开票挂合同的票也进同一张表）；本 inline 挂在
            # 收款页下，二者至少其一有值，取或即可
            payment_id: int | None = instance.payment_id or self.instance.payment_id
            saved = svc.save_invoice_file(uploaded_file, payment_id)
            # S32-09（2026-11-23 二轮审计）：原实现把 service 返回的裸文件记录直接当
            # 表单结果返回（只赋了两行到 ``instance`` 上再丢弃），用户在表单里填的
            # 票号/号码/开票日期/金额/税额/合计/备注被静默丢弃。现在把这些字段合并
            # 到该记录上再保存；``original_filename`` 不合并——它是 service 按真实
            # 上传文件名写的。
            for field in _MERGED_INVOICE_FORM_FIELDS:
                value = self.cleaned_data.get(field)
                if value not in (None, ""):
                    setattr(saved, field, value)
            saved.save()
            return saved  # type: ignore[no-any-return]
        if commit:
            instance.save()
        return instance


class InvoiceInline(BaseTabularInline):  # pragma: no cover
    model = Invoice
    form = InvoiceAdminForm
    extra = 1
    fields: ClassVar = (
        "file",
        "file_link",
        "total_amount",
    )
    readonly_fields: ClassVar = ("file_link",)

    # 隐藏 verbose_name_plural，避免显示识别结果
    verbose_name = "发票"
    verbose_name_plural = "发票"

    @admin.display(description="查看文件")
    def file_link(self, obj: Invoice) -> str:  # pragma: no cover
        if not obj.pk or not obj.file_path:
            return "-"
        from django.conf import settings

        # 确保 file_path 不为空字符串
        if not obj.file_path.strip():
            return "-"

        url = f"{settings.MEDIA_URL}{obj.file_path}"
        return format_html('<a href="{}" target="_blank">{}</a>', url, obj.original_filename or "查看")

    def delete_model(self, request: HttpRequest, obj: Invoice) -> None:  # pragma: no cover
        from apps.contracts.admin.wiring_admin import get_invoice_upload_service

        svc = get_invoice_upload_service()
        try:
            svc.delete_invoice(obj.pk)
        except Exception:
            # 即使 service 抛出，也确保 Admin 不崩溃
            obj.delete()


class ContractPaymentInline(BaseTabularInline):  # pragma: no cover
    model = ContractPayment
    extra = 0
    fields = ("amount", "received_at", "invoiced_amount", "invoice_status", "note")

    def get_formset(self, request: HttpRequest, obj: Any = None, **kwargs: Any) -> Any:  # pragma: no cover
        FormSet = super().get_formset(request, obj, **kwargs)

        original_clean = FormSet.clean

        def clean_fs(self: Any) -> None:  # pragma: no cover
            original_clean(self)
            for form in self.forms:
                if not hasattr(form, "cleaned_data") or form.cleaned_data.get("DELETE"):
                    continue
                amt = form.cleaned_data.get("amount")
                inv = form.cleaned_data.get("invoiced_amount") or 0
                if amt and inv is not None:
                    if float(inv) - float(amt) > 1e-6:
                        form.add_error("invoiced_amount", "开票金额不能大于收款金额")
                    else:
                        if float(inv) == 0:
                            status = InvoiceStatus.UNINVOICED
                        elif 0 < float(inv) < float(amt):
                            status = InvoiceStatus.INVOICED_PARTIAL
                        else:
                            status = InvoiceStatus.INVOICED_FULL
                        # FormSet.clean 在表单 _post_clean（把 cleaned_data 写进
                        # form.instance）之后才执行；formset.save() 只保存 form.instance，
                        # 因此两处都要写，否则推导出的开票状态不落库。
                        form.cleaned_data["invoice_status"] = status
                        form.instance.invoice_status = status

        FormSet.clean = clean_fs  # type: ignore[method-assign]
        return FormSet


@admin.register(ContractPayment)
class ContractPaymentAdmin(BaseModelAdmin):  # pragma: no cover
    change_form_template = "admin/contracts/contractpayment/change_form.html"
    list_display = ("id", "contract", "amount", "received_at", "invoice_status", "invoiced_amount")
    list_filter = ("invoice_status", date_filter("received_at"))
    search_fields = ("contract__name",)
    autocomplete_fields = ("contract",)
    inlines: ClassVar = [InvoiceInline]

    class Media:  # pragma: no cover
        css = {"all": ("contracts/css/invoice_recognition.css",)}
        js = ("contracts/js/invoice_recognition.js",)

    def get_queryset(self, request: HttpRequest) -> QuerySet[ContractPayment, ContractPayment]:  # pragma: no cover
        """行级过滤：仅保留可访问合同下的收款记录（is_admin 全量）。"""
        from apps.contracts.admin.access import apply_contract_related_admin_access_filter

        qs = super().get_queryset(request)
        return apply_contract_related_admin_access_filter(request, qs).select_related("contract")  # type: ignore[no-any-return]

    def formfield_for_foreignkey(self, db_field: Any, request: HttpRequest, **kwargs: Any) -> Any:  # pragma: no cover
        """安全审计（2026-10-19）：contract FK 可选项按行级口径过滤（同 get_queryset），
        防止受限用户通过表单把收款记录挂到他人合同下（跨合同越权写入）。"""
        if db_field.name == "contract":
            from apps.contracts.admin.access import get_admin_accessible_contract_queryset

            kwargs["queryset"] = get_admin_accessible_contract_queryset(request)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def save_model(
        self, request: HttpRequest, obj: ContractPayment, form: Any, change: bool
    ) -> None:  # pragma: no cover
        """保存前对 obj.contract 做行级二次校验（安全审计 2026-10-19，
        防表单可选项被绕过 / 陈旧选项写入他人合同）。"""
        from apps.contracts.admin.access import ensure_admin_contract_access

        if obj.contract_id:
            ensure_admin_contract_access(request, obj.contract_id)
        super().save_model(request, obj, form, change)
