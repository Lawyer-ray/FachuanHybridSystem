"""Business workflow orchestration."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import transaction

from apps.cases.domain.party_side_mapping import default_legal_status_for
from apps.cases.models import CaseAssignment, CaseAssignmentSource, SupervisingAuthority
from apps.contracts.models import Contract, ContractParty
from apps.core.exceptions import ValidationException

if TYPE_CHECKING:
    from apps.contracts.services.assignment.lawyer_assignment_service import LawyerAssignmentService
    from apps.contracts.services.payment.contract_finance_mutation_service import ContractFinanceMutationService
    from apps.contracts.services.supplementary.supplementary_agreement_service import SupplementaryAgreementService
    from apps.core.protocols import ICaseService

    from ..mutation import ContractMutationService


class ContractWorkflowService:
    def __init__(
        self,
        *,
        mutation_service: ContractMutationService,
        supplementary_agreement_service: SupplementaryAgreementService,
        finance_mutation_service: ContractFinanceMutationService,
        lawyer_assignment_service: LawyerAssignmentService,
        case_service: ICaseService,
    ) -> None:
        self.mutation_service = mutation_service
        self.supplementary_agreement_service = supplementary_agreement_service
        self.finance_mutation_service = finance_mutation_service
        self.lawyer_assignment_service = lawyer_assignment_service
        self.case_service = case_service

    @transaction.atomic
    def create_contract_with_cases(
        self,
        contract_data: dict[str, Any],
        cases_data: list[dict[str, Any]] | None = None,
        assigned_lawyer_ids: list[int] | None = None,
        payments_data: list[dict[str, Any]] | None = None,
        confirm_finance: bool = False,
        user: Any | None = None,
    ) -> Contract:
        if payments_data and not confirm_finance:
            raise ValidationException("关键财务操作需二次确认")

        supplementary_agreements_data = contract_data.pop("supplementary_agreements", None)

        lawyer_ids = contract_data.get("lawyer_ids") or assigned_lawyer_ids
        if lawyer_ids:
            contract_data["lawyer_ids"] = lawyer_ids

        contract = self.mutation_service.create_contract(contract_data)
        contract_id = getattr(contract, "pk", None)
        if contract_id is None:
            contract_id = contract.id

        if supplementary_agreements_data:
            for sa_data in supplementary_agreements_data:
                self.supplementary_agreement_service.create_supplementary_agreement(
                    contract_id=contract_id, name=sa_data.get("name"), party_ids=sa_data.get("party_ids")
                )

        if payments_data:
            self.finance_mutation_service.add_payments(
                contract_id=contract_id,
                payments_data=payments_data,
                user=user,
                confirm=True,
            )

        if cases_data:
            all_lawyers = self.lawyer_assignment_service.get_all_lawyers(contract_id)
            all_lawyer_ids = [lawyer.id for lawyer in all_lawyers]

            for case_data in cases_data:
                case_create_data = {
                    "name": case_data.get("name"),
                    "contract_id": contract_id,
                    "is_filed": case_data.get("is_filed", False),
                    "case_type": case_data.get("case_type"),
                    "target_amount": case_data.get("target_amount"),
                }
                # 案由与代理阶段也是「建案时就该落下」的字段：前端一句话建项目时，
                # 名字里认出的案由就装在这两个键里。`cases[]` 是裸 dict，不显式转发
                # 就等于把调用方给的案由与阶段悄悄丢掉——建出来的案件两栏都是空。
                if case_data.get("cause_of_action"):
                    case_create_data["cause_of_action"] = case_data["cause_of_action"]
                if case_data.get("current_stage"):
                    case_create_data["current_stage"] = case_data["current_stage"]
                case_dto = self.case_service.create_case(case_create_data)

                for lawyer_id in all_lawyer_ids:
                    self.case_service.create_case_assignment(case_dto.id, lawyer_id)
                CaseAssignment.objects.filter(case_id=case_dto.id).update(source=CaseAssignmentSource.CONTRACT)

                explicit_parties: list[dict[str, Any]] = []
                explicit_client_ids: set[int | None] = set()
                for party_data in case_data.get("parties") or []:
                    client_id = party_data.get("client_id")
                    if client_id in explicit_client_ids:
                        continue
                    explicit_client_ids.add(client_id)
                    explicit_parties.append(party_data)

                copied_client_ids = set(explicit_client_ids)
                for contract_party in ContractParty.objects.filter(contract_id=contract_id):
                    if contract_party.client_id in copied_client_ids:
                        continue
                    copied_client_ids.add(contract_party.client_id)
                    self.case_service.create_case_party(
                        case_id=case_dto.id,
                        client_id=contract_party.client_id,
                        legal_status=default_legal_status_for(case_data.get("case_type"), contract_party.role),
                    )
                for party_data in explicit_parties:
                    client_id = party_data.get("client_id")
                    if client_id is None:
                        continue
                    self.case_service.create_case_party(
                        case_id=case_dto.id,
                        client_id=client_id,
                        legal_status=party_data.get("legal_status"),
                    )

                for authority in case_data.get("supervising_authorities") or []:
                    authority_kwargs: dict[str, Any] = {
                        "case_id": case_dto.id,
                        "name": authority.get("name") or "",
                    }
                    if authority.get("authority_type"):
                        authority_kwargs["authority_type"] = authority["authority_type"]
                    SupervisingAuthority.objects.create(**authority_kwargs)

        return contract
