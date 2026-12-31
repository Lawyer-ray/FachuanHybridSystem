"""Business logic services."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, cast

from django.db import transaction

from apps.client.services.client_party_resolve_service import ClientPartyResolveService
from apps.contracts.models import Contract, ContractAssignment, ContractParty, ContractStatus, PartyRole
from apps.core.exceptions import NotFoundError, ValidationException

logger = logging.getLogger("apps.contracts")

if TYPE_CHECKING:
    from apps.contracts.services.assignment.lawyer_assignment_service import LawyerAssignmentService
    from apps.core.protocols import ICaseService

    from ..domain import ContractValidator


class ContractMutationService:
    def __init__(
        self,
        *,
        validator: ContractValidator,
        lawyer_assignment_service: LawyerAssignmentService,
        case_service: ICaseService,
    ) -> None:
        self.validator = validator
        self.lawyer_assignment_service = lawyer_assignment_service
        self.case_service = case_service

    @transaction.atomic
    def create_contract(self, data: dict[str, Any]) -> Contract:  # pragma: no cover
        lawyer_ids = data.pop("lawyer_ids", None)
        parties_data = data.pop("parties", None)

        non_model_fields = {"cases", "payments", "reminders", "assignments", "supplementary_agreements"}
        for field in non_model_fields:
            data.pop(field, None)

        data = {k: v for k, v in data.items() if v is not None}

        self.validator.validate_fee_mode(data)

        case_type = data.get("case_type")
        representation_stages = data.get("representation_stages", [])
        if representation_stages:
            data["representation_stages"] = self.validator.validate_stages(representation_stages, case_type)

        contract = Contract.objects.create(**data)

        if lawyer_ids:
            self.lawyer_assignment_service.set_contract_lawyers(contract.pk, lawyer_ids)

        if parties_data:
            # 未建档当事人只给名称也自动建库：复用按名解析（含主体类型推断与同名复用），
            # 它直接建 Client 行，不要求法人填法代（手填建档表单才强制）。
            # 识别阶段抽到的信用代码/住所地/法代/主体类型随请求透传：新建时落库，
            # 命中既有档案时只补空字段（非空不覆盖、不改 is_our_client、不 promote）。
            # 当事人在我方/对方身份完全由调用方（合同页面律师手选）决定，后端不推断。
            resolver = ClientPartyResolveService()
            for party in parties_data:
                role = party.get("role", PartyRole.PRINCIPAL)
                desired_role = str(role)
                party_relation = str(party.get("relation") or "").strip()
                party_id_number = str(party.get("id_number") or "")
                party_address = str(party.get("address") or "")
                party_legal_rep = str(party.get("legal_representative") or "")
                client_id = party.get("client_id")
                if client_id:
                    resolver.fill_missing_for_client(
                        client_id=int(client_id),
                        id_number=party_id_number,
                        address=party_address,
                        legal_representative=party_legal_rep,
                    )
                else:
                    client_name = str(party.get("client_name") or "").strip()
                    if not client_name:
                        continue
                    resolved = resolver.resolve(
                        name=client_name,
                        is_our_client=desired_role != PartyRole.OPPOSING.value,
                        client_type=str(party.get("client_type") or party.get("entity_type") or ""),
                        id_number=party_id_number,
                        address=party_address,
                        legal_representative=party_legal_rep,
                        promote_our_client=False,
                    )
                    if resolved is None:
                        raise ValidationException(
                            message=f"当事人「{client_name}」自动建档失败",
                            code="PARTY_AUTO_CREATE_FAILED",
                        )
                    client_id = resolved.client_id
                party_row = ContractParty.objects.create(
                    contract=contract, client_id=client_id, role=role, relation=party_relation
                )
                # ContractParty.save() 会按 Client.is_our_client 把 PRINCIPAL 自动纠正成
                # OPPOSING；律师手选的身份必须原样落地（命中既有非我方档案也不改
                # is_our_client），故把调用方给的 role 写回。
                if party_row.role != desired_role:
                    ContractParty.objects.filter(pk=party_row.pk).update(role=desired_role)

        logger.info(
            "合同创建成功",
            extra={"contract_id": contract.pk, "lawyer_ids": lawyer_ids, "action": "create_contract"},
        )

        return contract

    @transaction.atomic
    def update_contract(self, contract_id: int, data: dict[str, Any]) -> Contract:  # pragma: no cover
        try:
            contract = Contract.objects.get(id=contract_id)
        except Contract.DoesNotExist:
            raise NotFoundError("合同 %(id)s 不存在" % {"id": contract_id}) from None

        # 检测合同状态是否将变更为已归档
        old_status = contract.status
        new_status = data.get("status")
        should_close_cases = new_status == ContractStatus.ARCHIVED and old_status != ContractStatus.ARCHIVED

        if any(key in data for key in ("fee_mode", "fixed_amount", "risk_rate", "custom_terms")):
            merged_data = {**contract.__dict__, **data}
            self.validator.validate_fee_mode(merged_data)

        if "representation_stages" in data:
            case_type = data.get("case_type", contract.case_type)
            data["representation_stages"] = self.validator.validate_stages(data["representation_stages"], case_type)

        from apps.contracts.schemas.contract_schemas import ContractUpdate

        updatable_fields = ContractUpdate.model_fields.keys()
        for key, value in data.items():
            if key in updatable_fields:
                setattr(contract, key, value)

        contract.save()

        # 合同状态变更为已归档时，自动将关联案件结案
        if should_close_cases:
            closed_count = self.case_service.close_cases_by_contract_internal(contract_id)
            if closed_count:
                logger.info(
                    "合同 %s 状态变更 %s→%s，自动结案 %d 个关联案件",
                    contract_id,
                    old_status,
                    new_status,
                    closed_count,
                    extra={
                        "contract_id": contract_id,
                        "old_status": old_status,
                        "new_status": new_status,
                        "closed_case_count": closed_count,
                    },
                )

        logger.info("合同更新成功", extra={"contract_id": contract_id, "action": "update_contract"})

        return contract

    @transaction.atomic
    def delete_contract(self, contract_id: int) -> None:
        try:
            contract = Contract.objects.get(id=contract_id)
        except Contract.DoesNotExist:
            raise NotFoundError("合同 %(id)s 不存在" % {"id": contract_id}) from None

        # Case.contract FK 为 PROTECT：合同下存在案件时禁止删除，
        # 避免静默级联抹掉案件及其日志、附件、证据、提醒等业务数据
        case_count = self.case_service.count_cases_by_contract(contract_id=contract.pk)
        if case_count > 0:
            raise ValidationException(f"合同下存在 {case_count} 个案件，请先处理案件后再删除")

        contract.delete()

        logger.info(
            "合同删除成功",
            extra={
                "contract_id": contract_id,
                "action": "delete_contract",
            },
        )

    @transaction.atomic
    def update_contract_lawyers(self, contract_id: int, lawyer_ids: list[int]) -> list[ContractAssignment]:
        return self.lawyer_assignment_service.set_contract_lawyers(contract_id, lawyer_ids)
