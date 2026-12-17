from __future__ import annotations

from typing import Any

from django import forms
from django.contrib import admin
from django.db.models import QuerySet

from apps.contacts.models import CaseContact
from apps.core.admin.base import BaseModelAdmin, BaseTabularInline
from apps.core.models.enums import AuthorityType


def _resolve_authority(instance: CaseContact, authority_name: str, case: Any) -> None:  # pragma: no cover
    """按 authority_name 解析/补建同案主管机关；写库只发生在表单 save 阶段（B280-45）。"""
    if authority_name and case and case.pk:
        from apps.cases.models import SupervisingAuthority

        authority, _created = SupervisingAuthority.objects.get_or_create(
            case=case,
            name=authority_name,
            defaults={"authority_type": AuthorityType.TRIAL},
        )
        instance.authority = authority
    else:
        instance.authority = None


class CaseContactAdminForm(forms.ModelForm[CaseContact]):  # pragma: no cover
    """案件联系人表单 - 主管机关支持自动补全"""

    authority_name = forms.CharField(
        label="主管机关",
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": "vTextField js-court-autocomplete",
                "placeholder": "请输入法院/机关名称...",
                "autocomplete": "off",
            }
        ),
    )

    class Meta:  # pragma: no cover
        model = CaseContact
        fields = "__all__"
        exclude = ("authority",)

    def __init__(self, *args: Any, **kwargs: Any) -> None:  # pragma: no cover
        super().__init__(*args, **kwargs)
        self._authority_name = ""
        if self.instance and self.instance.pk and self.instance.authority:
            self.fields["authority_name"].initial = self.instance.authority.name

    def clean(self) -> dict[str, Any]:  # pragma: no cover
        cleaned = super().clean() or {}
        self._authority_name = cleaned.pop("authority_name", "").strip()
        return cleaned

    def save(self, commit: bool = True) -> CaseContact:  # pragma: no cover
        case = self.cleaned_data.get("case") or getattr(self.instance, "case", None)
        _resolve_authority(self.instance, self._authority_name, case)
        return super().save(commit=commit)


class CaseContactInlineForm(forms.ModelForm[CaseContact]):  # pragma: no cover
    """案件联系人内联表单 - 主管机关支持自动补全"""

    authority_name = forms.CharField(
        label="主管机关",
        required=False,
        widget=forms.TextInput(
            attrs={
                "class": "vTextField js-court-autocomplete",
                "placeholder": "搜索法院/机关名称...",
                "autocomplete": "off",
            }
        ),
    )

    class Meta:  # pragma: no cover
        model = CaseContact
        fields = "__all__"
        exclude = ("authority",)

    def __init__(self, *args: Any, **kwargs: Any) -> None:  # pragma: no cover
        super().__init__(*args, **kwargs)
        self._authority_name = ""
        if self.instance and self.instance.pk and self.instance.authority:
            self.fields["authority_name"].initial = self.instance.authority.name

    def clean(self) -> dict[str, Any]:  # pragma: no cover
        cleaned = super().clean() or {}
        self._authority_name = cleaned.pop("authority_name", "").strip()
        return cleaned

    def save(self, commit: bool = True) -> CaseContact:  # pragma: no cover
        case = self.cleaned_data.get("case") or getattr(self.instance, "case", None)
        _resolve_authority(self.instance, self._authority_name, case)
        return super().save(commit=commit)


class CaseContactInline(BaseTabularInline):  # pragma: no cover
    model = CaseContact
    form = CaseContactInlineForm
    extra = 1
    fields = ("name", "role", "phone", "stage", "authority_name", "note")


@admin.register(CaseContact)
class CaseContactAdmin(BaseModelAdmin):  # pragma: no cover
    form = CaseContactAdminForm
    list_display = ("id", "case", "name", "role", "phone", "stage", "authority")
    list_select_related = ("case", "authority")
    list_filter = ("role", "stage")
    search_fields = ("name", "phone", "case__name")
    autocomplete_fields = ("case",)

    class Media:  # pragma: no cover
        js = (
            "cases/js/autocomplete.js",
            "cases/js/autocomplete_init.js",
        )

    def has_module_permission(self, request: Any) -> bool:  # pragma: no cover
        """允许访问 - 通过其他工具页面管理"""
        return True

    def get_queryset(self, request: Any) -> QuerySet:  # pragma: no cover
        # 安全审计（2026-10-19）：列表行级案件过滤——非管理员仅可见本所指派/授权案件下的联系人
        # 解耦（2026-10-19）：不再跨 app import cases 的 admin 内部 helper，改经 core 泛型
        from apps.cases.models import Case
        from apps.cases.services.case.case_access_policy import CaseAccessPolicy
        from apps.core.security.admin_access import apply_related_admin_access_filter

        return apply_related_admin_access_filter(  # type: ignore[no-any-return]
            request, super().get_queryset(request), fk="case_id", model=Case, policy=CaseAccessPolicy()
        )
