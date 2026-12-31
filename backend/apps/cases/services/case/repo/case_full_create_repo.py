"""Data repository layer."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from apps.cases.domain.party_side_mapping import default_legal_status_for
from apps.cases.models import Case, CaseAssignment, CaseLog, CaseNumber, CaseParty, SupervisingAuthority
from apps.contracts.models import ContractParty
from apps.core.models.enums import AuthorityType


class CaseFullCreateRepo:
    def create_case_party(
        self, *, case: Case, client_id: int, legal_status: str | None
    ) -> CaseParty:  # pragma: no cover
        # legal_status 字段非空（blank=True，空串表示未指定），None 统一收敛为空串
        return CaseParty.objects.create(case=case, client_id=client_id, legal_status=legal_status or "")

    def create_case_assignment(
        self, *, case: Case, lawyer_id: int, source: str = "manual"
    ) -> CaseAssignment:  # pragma: no cover
        return CaseAssignment.objects.create(case=case, lawyer_id=lawyer_id, source=source)

    def contract_parties_for_case(self, *, contract_id: int, case_type: str | None) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        seen_client_ids: set[int] = set()
        for party in ContractParty.objects.filter(contract_id=contract_id):
            if party.client_id in seen_client_ids:
                continue
            seen_client_ids.add(party.client_id)
            results.append(
                {
                    "client_id": party.client_id,
                    "legal_status": default_legal_status_for(case_type, party.role),
                }
            )
        return results

    def create_case_log(
        self, *, case: Case, content: str, actor_id: int, event_date: str | None = None
    ) -> CaseLog:  # pragma: no cover
        create_kwargs: dict[str, Any] = {"case": case, "content": content, "actor_id": actor_id}
        if event_date:
            create_kwargs["event_date"] = event_date
        return CaseLog.objects.create(**create_kwargs)

    def create_supervising_authority(
        self,
        *,
        case: Case,
        name: str | None,
        authority_type: str | None,
    ) -> SupervisingAuthority:  # pragma: no cover
        # name/authority_type 均为非空 CharField，None 统一收敛为空串/模型默认值
        return SupervisingAuthority.objects.create(
            case=case, name=name or "", authority_type=authority_type or AuthorityType.TRIAL
        )

    def bulk_create_case_numbers(self, *, case: Case, numbers: Iterable[dict[str, Any]]) -> list[CaseNumber]:
        """建案时一并落的案号。

        空号直接丢（表单里留空的一行不该变成一条空案号）；`remarks` 是 NOT NULL 的 TextField，
        None 收敛成空串。
        """
        rows = [
            CaseNumber(case=case, number=str(item.get("number") or "").strip(), remarks=str(item.get("remarks") or ""))
            for item in numbers
        ]
        rows = [row for row in rows if row.number]
        return list(CaseNumber.objects.bulk_create(rows)) if rows else []

    def bulk_create_case_parties(self, *, case: Case, parties: Iterable[dict[str, Any]]) -> list[CaseParty]:
        results: list[Any] = []
        for party in parties:
            results.append(
                self.create_case_party(
                    case=case,
                    client_id=party["client_id"],
                    legal_status=party.get("legal_status"),
                )
            )
        return results

    def bulk_create_case_assignments(
        self, *, case: Case, assignments: Iterable[dict[str, Any]]
    ) -> list[CaseAssignment]:
        results: list[Any] = []
        for assignment in assignments:
            results.append(
                self.create_case_assignment(
                    case=case,
                    lawyer_id=assignment["lawyer_id"],
                    source=assignment.get("source") or "manual",
                )
            )
        return results

    def bulk_create_case_logs(self, *, case: Case, logs: Iterable[dict[str, Any]], actor_id: int) -> list[CaseLog]:
        results: list[Any] = []
        for log in logs:
            results.append(
                self.create_case_log(
                    case=case,
                    content=log["content"],
                    actor_id=actor_id,
                    event_date=log.get("event_date"),
                )
            )
        return results

    def bulk_create_supervising_authorities(
        self,
        *,
        case: Case,
        authorities: Iterable[dict[str, Any]],
    ) -> list[SupervisingAuthority]:
        results: list[Any] = []
        for authority in authorities:
            results.append(
                self.create_supervising_authority(
                    case=case,
                    name=authority.get("name"),
                    authority_type=authority.get("authority_type"),
                )
            )
        return results
