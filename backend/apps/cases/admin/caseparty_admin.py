from __future__ import annotations

from typing import Any

from django.contrib import admin
from django.http import HttpRequest, JsonResponse
from django.urls import URLPattern, path

from apps.cases.models import CaseParty


@admin.register(CaseParty)
class CasePartyAdmin(admin.ModelAdmin):  # pragma: no cover
    list_display = ("id", "case", "client", "is_our_client", "legal_status")
    list_select_related = ("case", "client")
    list_per_page = 50
    list_filter = ("legal_status",)
    search_fields = ("case__name", "client__name")

    def get_queryset(self, request: HttpRequest) -> Any:  # pragma: no cover
        """行级过滤：仅保留可访问案件下的当事人记录（is_admin 全量）。"""
        from apps.cases.admin.base_admin import apply_case_related_admin_access_filter

        return apply_case_related_admin_access_filter(request, super().get_queryset(request))

    def is_our_client(self, obj: CaseParty) -> bool:  # pragma: no cover
        return bool(getattr(obj.client, "is_our_client", False))

    is_our_client.boolean = True  # type: ignore[attr-defined]
    is_our_client.short_description = "是否为我方当事人"  # type: ignore[attr-defined]

    def get_urls(self) -> list[URLPattern]:  # pragma: no cover
        urls: list[URLPattern] = super().get_urls()
        custom: list[URLPattern] = [
            path(
                "is-our-client/<int:client_id>/",
                self.admin_site.admin_view(self.is_our_client_view),
                name="cases_caseparty_is_our_client",
            ),
        ]
        return custom + urls

    def is_our_client_view(self, request: HttpRequest, client_id: int) -> JsonResponse:  # pragma: no cover
        from apps.client.services.client_access_policy import ClientAccessPolicy
        from apps.core.interfaces import ServiceLocator

        user = getattr(request, "user", None)
        if not self.has_view_permission(request) or not ClientAccessPolicy().has_perm(user, "client.view_client"):
            return JsonResponse({"success": False, "message": "Permission denied"}, status=403)

        client_service = ServiceLocator.get_client_service()
        client_dto = client_service.get_client(client_id)
        val = bool(client_dto.is_our_client) if client_dto else False
        return JsonResponse({"is_our_client": val})
