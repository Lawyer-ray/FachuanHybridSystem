"""Business logic services."""

from __future__ import annotations

import logging
import warnings
from typing import Any

from apps.contracts.models import Contract, ContractAssignment, ContractParty
from apps.core.dto import PartyRoleDTO, SupplementaryAgreementDTO
from apps.core.exceptions import NotFoundError
from apps.core.interfaces import ContractDTO, ICaseService, LawyerDTO
from apps.core.security.access_context import AccessContext

from .contract_service import ContractService
from .query.contract_details_assembler import ContractDetailsAssembler
from .query.contract_dto_assembler import ContractDtoAssembler

logger = logging.getLogger("apps.contracts")


class ContractServiceAdapter:
    def __init__(
        self,
        contract_service: ContractService | None = None,
        case_service: ICaseService | None = None,
        dto_assembler: ContractDtoAssembler | None = None,
        details_assembler: ContractDetailsAssembler | None = None,
    ) -> None:
        if contract_service is not None:
            resolved_contract_service = contract_service
        else:
            if case_service is None:
                raise RuntimeError("ContractServiceAdapter 需要显式注入 case_service 或 contract_service")
            resolved_contract_service = ContractService(case_service=case_service)
        self.contract_service: ContractService = resolved_contract_service
        self.dto_assembler = dto_assembler or ContractDtoAssembler()
        self.details_assembler = details_assembler or ContractDetailsAssembler()

    def get_contract(self, contract_id: int, **kwargs: Any) -> Any:
        try:
            contract = self.contract_service.query_service.get_contract_internal(contract_id)
            return self.dto_assembler.to_dto(contract)
        except NotFoundError:
            return None

    def list_contracts(self, **kwargs: Any) -> Any:
        return self.contract_service.list_contracts(**kwargs)

    def create_contract_with_cases(self, **kwargs: Any) -> Any:
        return self.contract_service.create_contract_with_cases(**kwargs)

    def update_contract_with_finance(self, **kwargs: Any) -> Any:
        return self.contract_service.update_contract_with_finance(**kwargs)

    def update_contract_lawyers(self, **kwargs: Any) -> Any:
        return self.contract_service.update_contract_lawyers(**kwargs)

    def delete_contract(self, contract_id: int, **kwargs: Any) -> None:
        self.contract_service.delete_contract(contract_id, **kwargs)

    def get_contract_stages(self, contract_id: int) -> list[str]:
        """只读 ``representation_stages`` 一列（一条 SELECT 单列，无任何预取）。

        合同不存在时与旧实现（``get_contract_internal`` 抛 NotFoundError 被吞）同口径返回 ``[]``。
        """
        stages = Contract.objects.filter(id=contract_id).values_list("representation_stages", flat=True).first()
        return stages or []

    def validate_contract_active(self, contract_id: int) -> bool:
        """轻量判定：与 ``is_contract_active`` 同口径（同一条 ``EXISTS``）。"""
        return self.is_contract_active(contract_id)

    def is_contract_active(self, contract_id: int) -> bool:
        """轻量判定：合同存在且处于可建案状态（`active` / `unsigned`）。

        与 ``validate_contract_active`` **同口径**，但只发一条 ``EXISTS``：后者走
        ``get_contract_internal`` → 预取当事人/收付款/提醒/指派/补充协议…（实测 9 条查询）。
        建案成功路径只需要一个布尔值，不该为此把整棵合同树拉一遍
        （`tests/ci/integration/test_n_plus_one_detection.py` 的 15 条预算是这条的判据）。
        """
        return bool(Contract.objects.filter(id=contract_id, status__in=("active", "unsigned")).exists())

    def get_contracts_by_ids(self, contract_ids: list[int]) -> list[ContractDTO]:  # pragma: no cover
        contracts = Contract.objects.filter(id__in=contract_ids).prefetch_related("assignments__lawyer__law_firm")
        return [self.dto_assembler.to_dto(c) for c in contracts]

    def get_contract_assigned_lawyer_id(self, contract_id: int) -> int | None:
        """主办律师 ID：一条指派查询（主办优先，其次按 ``order`` / 最小 id）。

        旧实现走 ``get_contract_internal``（9 条查询）再逐层回退；合同不存在与「没有指派」
        在本方法里同解（都返回 None），所以无需先判合同是否存在。
        """
        assignment = (
            ContractAssignment.objects.filter(contract_id=contract_id)
            .order_by("-is_primary", "order", "id")
            .values_list("lawyer_id", flat=True)
            .first()
        )
        return int(assignment) if assignment is not None else None

    def get_contract_lawyers(self, contract_id: int) -> list[LawyerDTO]:
        """合同全部指派律师：一条 select_related 查询（主办优先，其次 ``order`` / 最小 id）。

        合同不存在时返回 ``[]``（旧实现经 ``get_contract_internal`` 抛 ``NotFoundError``，
        全仓无调用方依赖该差异；同类的 ``get_contract_assigned_lawyer_id`` 本来就返回 None）。
        """
        assignments = (
            ContractAssignment.objects.filter(contract_id=contract_id)
            .select_related("lawyer")
            .order_by("-is_primary", "order", "id")
        )
        return [LawyerDTO.from_model(assignment.lawyer) for assignment in assignments]

    def get_all_parties(self, contract_id: int) -> list[dict[str, Any]]:
        return self.contract_service.get_all_parties(contract_id)

    def get_contract_with_details_internal(self, contract_id: int) -> dict[str, Any] | None:
        contract = self.contract_service.query_service.get_contract_with_details_model_internal(contract_id)
        if not contract:
            return None
        return self.details_assembler.to_dict(contract)

    def get_party_roles_by_contract_internal(self, contract_id: int) -> list[PartyRoleDTO]:
        try:
            parties = ContractParty.objects.filter(contract_id=contract_id).select_related("client")
            return [
                PartyRoleDTO(
                    id=party.id,
                    contract_id=party.contract_id,
                    client_id=party.client_id,
                    client_name=party.client.name if party.client else "",
                    role_type=party.role,
                    is_our_client=(party.role == "PRINCIPAL"),
                )
                for party in parties
            ]
        except Exception:
            logger.exception("get_party_roles_by_contract_internal_failed", extra={"contract_id": contract_id})
            raise

    def get_fee_mode_display_internal(self, fee_mode: str) -> str:
        try:
            from apps.contracts.models.contract import FeeMode

            fee_mode_choices = dict(FeeMode.choices)
            return str(fee_mode_choices.get(fee_mode, fee_mode))
        except Exception:
            logger.exception("get_fee_mode_display_internal_failed", extra={"fee_mode": fee_mode})
            return fee_mode

    def get_opposing_parties_internal(self, contract_id: int) -> list[PartyRoleDTO]:
        all_parties = self.get_party_roles_by_contract_internal(contract_id)
        return [p for p in all_parties if p.role_type == "OPPOSING"]

    def get_principals_internal(self, contract_id: int) -> list[PartyRoleDTO]:
        all_parties = self.get_party_roles_by_contract_internal(contract_id)
        return [p for p in all_parties if p.role_type == "PRINCIPAL"]

    def get_supplementary_agreements_internal(self, contract_id: int) -> list[SupplementaryAgreementDTO]:
        return self.contract_service.supplementary_agreement_query_service.get_supplementary_agreements_internal(
            contract_id=contract_id,
        )

    def get_contract_model_internal(self, contract_id: int) -> Any | None:
        """返回原始 Contract Model 实例（供文档生成等内部使用）。

        .. deprecated::
            此方法直接返回原始 Model 实例，破坏适配器层 DTO 封装边界。
            请使用 ``get_contract_with_details_internal`` 获取字典格式数据。
        """
        warnings.warn(
            "get_contract_model_internal 已弃用，请使用 get_contract_with_details_internal 替代",
            DeprecationWarning,
            stacklevel=2,
        )
        try:
            return Contract.objects.prefetch_related("contract_parties__client", "assignments__lawyer").get(
                pk=contract_id
            )
        except Contract.DoesNotExist:
            return None

    def get_supplementary_agreement_model_internal(self, contract_id: int, agreement_id: int) -> Any | None:
        return self.contract_service.supplementary_agreement_query_service.get_supplementary_agreement_model_internal(
            contract_id=contract_id, agreement_id=agreement_id
        )

    def ensure_contract_access_ctx(self, contract_id: int, ctx: AccessContext) -> None:
        self.ensure_contract_access_ctx_internal(contract_id=contract_id, ctx=ctx)

    def ensure_contract_access_ctx_internal(self, contract_id: int, ctx: AccessContext) -> None:
        self.contract_service.access_policy.ensure_access_ctx(contract_id=contract_id, ctx=ctx)
