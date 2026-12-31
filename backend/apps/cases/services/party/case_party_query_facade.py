"""Business logic services."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from django.db.models import QuerySet

from apps.cases.models import Case, CaseParty
from apps.core.security import DjangoPermsMixin

if TYPE_CHECKING:
    from apps.cases.services.case.case_access_policy import CaseAccessPolicy

    from .case_party_query_service import CasePartyQueryService


class CasePartyQueryFacade(DjangoPermsMixin):
    def __init__(
        self,
        *,
        query_service: CasePartyQueryService | None = None,
        access_policy: CaseAccessPolicy | None = None,
    ) -> None:
        self._query_service = query_service
        self._access_policy = access_policy

    @property
    def query_service(self) -> CasePartyQueryService:
        if self._query_service is None:
            from .case_party_query_service import CasePartyQueryService

            self._query_service = CasePartyQueryService()
        return self._query_service

    @property
    def access_policy(self) -> CaseAccessPolicy:
        if self._access_policy is None:
            from apps.cases.services.case.case_access_policy import CaseAccessPolicy

            self._access_policy = CaseAccessPolicy()
        return self._access_policy

    def list_parties(
        self,
        *,
        case_id: int | None = None,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> QuerySet[Case, Case]:
        qs = self.query_service.list_parties(case_id=case_id)
        if perm_open_access:
            return cast(QuerySet[Case, Case], qs)

        if case_id:
            self.access_policy.ensure_access(
                case_id=case_id,
                user=user,
                org_access=org_access,
                perm_open_access=perm_open_access,
            )
            return cast(QuerySet[Case, Case], qs)

        self.ensure_authenticated(user)
        # 安全修复（052-be-cases-4）：去掉 is_superuser（含律所管理员）全量捷径，
        # 统一走 CaseAccessPolicy.filter_queryset —— 律所管理员按 law_firm_id 收敛，
        # 仅未挂律所的平台级管理员保持全量可见（单律所部署行为不变）。
        allowed_case_ids = self.access_policy.filter_queryset(
            Case.objects.all(),
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
        ).values_list("id", flat=True)
        return cast(QuerySet[Case, Case], qs.filter(case_id__in=list(allowed_case_ids)))

    def get_party(
        self,
        *,
        party_id: int,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> CaseParty:
        party = self.query_service.get_party(party_id=party_id)
        self.access_policy.ensure_access(
            case_id=party.case_id,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
        )
        return party

    def get_available_legal_statuses(
        self,
        *,
        case_id: int,
        user: Any | None = None,
        org_access: dict[str, Any] | None = None,
        perm_open_access: bool = False,
    ) -> list[dict[str, Any]]:
        self.access_policy.ensure_access(
            case_id=case_id,
            user=user,
            org_access=org_access,
            perm_open_access=perm_open_access,
        )
        return self.query_service.get_available_legal_statuses(case_id=case_id)
