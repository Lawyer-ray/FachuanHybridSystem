"""Business logic services."""

from __future__ import annotations

import logging
from typing import Any

from django.db import transaction
from django.db.models import QuerySet

from apps.cases.domain.party_status import is_defendant_side, is_plaintiff_side
from apps.cases.models import CaseParty
from apps.cases.schemas.party_schemas import CasePartyUpdate
from apps.core.config.business_config import business_config
from apps.core.exceptions import ConflictError, NotFoundError, ValidationException
from apps.core.interfaces import IClientService, IContractService

from .repo import CasePartyCommandRepo

logger = logging.getLogger("apps.cases")


class CasePartyMutationService:
    def __init__(
        self,
        *,
        client_service: IClientService,
        contract_service: IContractService,
        repo: CasePartyCommandRepo | None = None,
    ) -> None:
        self.client_service = client_service
        self.contract_service = contract_service
        self.repo = repo or CasePartyCommandRepo()

    def validate_party_in_contract_scope(self, case_id: int, client_id: int) -> bool:
        case = self.repo.get_case(case_id)
        if not case:
            raise NotFoundError(
                message="案件不存在", code="CASE_NOT_FOUND", errors={"case_id": f"ID 为 {case_id} 的案件不存在"}
            )
        if case.contract_id is None:
            return True
        try:
            all_parties = self.contract_service.get_all_parties(case.contract_id)
        except NotFoundError:
            raise ValidationException(
                message="关联合同不存在",
                code="CONTRACT_NOT_FOUND",
                errors={"contract_id": f"案件关联的合同 {case.contract_id} 不存在"},
            ) from None
        valid_client_ids = {party["id"] for party in all_parties}
        if client_id not in valid_client_ids:
            raise ValidationException(
                message="当事人必须属于绑定合同的当事人范围",
                code="PARTY_NOT_IN_CONTRACT_SCOPE",
                errors={"client_id": "当事人必须属于绑定合同的当事人范围"},
            )
        return True

    def validate_legal_status_compatibility(
        self, *, case_id: int, legal_status: str, exclude_party_id: int | None = None, client_id: int | None = None
    ) -> bool:
        from apps.cases.models import Case

        case = Case.objects.filter(id=case_id).only("id", "case_type").first()
        if not case:
            raise NotFoundError(
                message="案件不存在", code="CASE_NOT_FOUND", errors={"case_id": f"ID 为 {case_id} 的案件不存在"}
            )
        parties_qs = CaseParty.objects.filter(case_id=case_id).select_related("client")
        if exclude_party_id:
            parties_qs = parties_qs.exclude(id=exclude_party_id)
        is_compatible = business_config.is_legal_status_valid_for_case_type(legal_status, case.case_type)
        # 检查与现有诉讼地位的兼容性（简单检查：同一案件不能有完全相同的诉讼地位组合冲突）
        if not is_compatible:
            raise ValidationException(
                message="诉讼地位 %(status)s 不适用于当前案件" % {"status": legal_status},
                code="INCOMPATIBLE_LEGAL_STATUS",
                errors={
                    "legal_status": "诉讼地位与现有当事人不兼容",
                    "attempted_status": legal_status,
                },
            )
        if client_id:
            self._validate_our_party_legal_status(
                case_id=case_id, legal_status=legal_status, client_id=client_id, parties_qs=parties_qs
            )
        return True

    def _validate_our_party_legal_status(
        self, *, case_id: int, legal_status: str, client_id: int, parties_qs: QuerySet[Any, Any]
    ) -> None:
        client_dto = self.client_service.get_client_internal(client_id)
        if not client_dto or not client_dto.is_our_client:
            return
        new_status_config = business_config.is_legal_status_valid_for_case_type(legal_status, None)
        if not new_status_config:
            return
        # 阵营判定必须走唯一权威（`apps/cases/domain/party_status.py`）。
        # 历史坑：本文件曾自建 `{"plaintiff_side": "defendant_side", ...}` 映射表，
        # 键用的是并不存在的 `*_side` 值（`LegalStatus` 真值是 `plaintiff/defendant/...`），
        # `get()` 恒 None → 整段冲突校验从未执行过。改回权威判定后中文历史值也一并覆盖。
        new_is_plaintiff_side = is_plaintiff_side(legal_status)
        new_is_defendant_side = is_defendant_side(legal_status)
        new_criminal_role = _criminal_role(legal_status)
        if not (new_is_plaintiff_side or new_is_defendant_side or new_criminal_role):
            return
        our_party_statuses = list(
            parties_qs.filter(client__is_our_client=True)
            .exclude(legal_status="")
            .values_list("legal_status", "client__name")
        )
        for existing_status, client_name in our_party_statuses:
            existing_criminal_role = _criminal_role(existing_status)
            existing_in_opposing = (
                (new_is_plaintiff_side and is_defendant_side(existing_status))
                or (new_is_defendant_side and is_plaintiff_side(existing_status))
                # 刑事：被告人 ↔ 被害人 是对立阵营（`party_status` 的民事分侧不覆盖这一对）；
                # 两侧都先归一为 canonical 角色，兼容生产库历史中文值。
                or (
                    new_criminal_role is not None
                    and existing_criminal_role is not None
                    and existing_criminal_role != new_criminal_role
                )
            )
            if existing_in_opposing:
                new_status_label = business_config.get_legal_status_label(legal_status)
                existing_status_label = business_config.get_legal_status_label(existing_status)
                conflict_msg = (
                    "我方当事人诉讼地位冲突:案件中已有我方当事人「%(name)s」"
                    "为%(existing)s,不能再添加我方当事人为%(new)s"
                ) % {"name": client_name, "existing": existing_status_label, "new": new_status_label}
                raise ValidationException(
                    message=conflict_msg,
                    code="OUR_PARTY_LEGAL_STATUS_CONFLICT",
                    errors={
                        "legal_status": "我方当事人不能同时处于对立诉讼地位",
                        "conflicting_party": client_name,
                        "conflicting_status": existing_status,
                    },
                )

    @transaction.atomic
    def create_party(
        self, *, case_id: int, client_id: int, legal_status: str | None = None, user: Any | None = None
    ) -> CaseParty:
        case = self.repo.get_case(case_id)
        if not case:
            raise NotFoundError(
                message="案件不存在", code="CASE_NOT_FOUND", errors={"case_id": f"ID 为 {case_id} 的案件不存在"}
            )
        if not self.client_service.validate_client_exists(client_id):
            raise NotFoundError(
                message="客户不存在",
                code="CLIENT_NOT_FOUND",
                errors={"client_id": f"ID 为 {client_id} 的客户不存在"},
            )
        if self.repo.party_exists(case_id=case_id, client_id=client_id):
            raise ConflictError(
                message="当事人已存在",
                code="PARTY_ALREADY_EXISTS",
                errors={"party": f"案件 {case_id} 中已存在客户 {client_id} 的当事人记录"},
            )
        self.validate_party_in_contract_scope(case_id, client_id)
        if legal_status:
            self.validate_legal_status_compatibility(case_id=case_id, legal_status=legal_status, client_id=client_id)
        party = self.repo.create_party(case=case, client_id=client_id, legal_status=legal_status)
        logger.info(
            "创建当事人成功",
            extra={
                "action": "create_party",
                "party_id": party.id,
                "case_id": case_id,
                "client_id": client_id,
                "legal_status": legal_status,
                "user_id": getattr(user, "id", None) if user else None,
            },
        )
        return party

    @transaction.atomic
    def update_party(
        self, *, party_id: int, data: dict[str, Any], user: Any | None = None
    ) -> CaseParty:  # pragma: no cover
        party = self.repo.get_party_for_update(party_id)
        if not party:
            raise NotFoundError(
                message="当事人不存在",
                code="PARTY_NOT_FOUND",
                errors={"party_id": f"ID 为 {party_id} 的当事人不存在"},
            )
        self._validate_update_references(data, party)
        new_case_id = data.get("case_id", party.case_id)
        new_client_id = data.get("client_id", party.client_id)
        self._validate_update_uniqueness(party_id, party, new_case_id, new_client_id)
        new_legal_status = data.get("legal_status")
        if new_legal_status and new_legal_status != party.legal_status:
            self.validate_legal_status_compatibility(
                case_id=new_case_id, legal_status=new_legal_status, exclude_party_id=party_id, client_id=new_client_id
            )
        if new_case_id != party.case_id or new_client_id != party.client_id:
            self.validate_party_in_contract_scope(new_case_id, new_client_id)
        allowed_keys = CasePartyUpdate.model_fields.keys()
        for key, value in data.items():
            if key in allowed_keys:
                setattr(party, key, value)
        party.save()
        logger.info(
            "更新当事人成功",
            extra={
                "action": "update_party",
                "party_id": party_id,
                "case_id": party.case_id,
                "client_id": party.client_id,
                "user_id": getattr(user, "id", None) if user else None,
            },
        )
        return party

    def _validate_update_references(self, data: dict[str, Any], party: CaseParty) -> None:
        """验证更新数据中引用的案件和客户是否存在"""
        case_id = data.get("case_id")
        if case_id and case_id != party.case_id and (not self.repo.get_case(case_id)):
            raise NotFoundError(
                message="案件不存在", code="CASE_NOT_FOUND", errors={"case_id": f"ID 为 {case_id} 的案件不存在"}
            )
        client_id = data.get("client_id")
        if client_id and client_id != party.client_id and (not self.client_service.validate_client_exists(client_id)):
            raise NotFoundError(
                message="客户不存在",
                code="CLIENT_NOT_FOUND",
                errors={"client_id": f"ID 为 {client_id} 的客户不存在"},
            )

    def _validate_update_uniqueness(
        self, party_id: int, party: CaseParty, new_case_id: Any, new_client_id: Any
    ) -> None:
        """验证更新后不会产生重复当事人"""
        if new_case_id == party.case_id and new_client_id == party.client_id:
            return
        if CaseParty.objects.filter(case_id=new_case_id, client_id=new_client_id).exclude(id=party_id).exists():
            raise ConflictError(
                message="当事人已存在",
                code="PARTY_ALREADY_EXISTS",
                errors={"party": f"案件 {new_case_id} 中已存在客户 {new_client_id} 的当事人记录"},
            )

    @transaction.atomic
    def delete_party(self, *, party_id: int, user: Any | None = None) -> dict[str, bool]:
        party = CaseParty.objects.filter(id=party_id).only("id", "case_id", "client_id").first()
        if not party:
            raise NotFoundError(
                message="当事人不存在",
                code="PARTY_NOT_FOUND",
                errors={"party_id": f"ID 为 {party_id} 的当事人不存在"},
            )
        case_id = party.case_id
        client_id = party.client_id
        party.delete()
        logger.info(
            "删除当事人成功",
            extra={
                "action": "delete_party",
                "party_id": party_id,
                "case_id": case_id,
                "client_id": client_id,
                "user_id": getattr(user, "id", None) if user else None,
            },
        )
        return {"success": True}

    @transaction.atomic
    def create_party_internal(self, *, case_id: int, client_id: int, legal_status: str | None = None) -> bool:
        case = self.repo.get_case(case_id)
        if not case:
            return False
        if self.repo.party_exists(case_id=case_id, client_id=client_id):
            return True
        self.repo.create_party(case=case, client_id=client_id, legal_status=legal_status)
        return True


#: 刑事案件的「对立阵营」：被告人 ↔ 被害人（含早期中文录入）。
_CRIMINAL_OPPOSING: dict[str, str] = {
    "criminal_defendant": "victim",
    "victim": "criminal_defendant",
    "刑事被告人": "victim",
    "被告人": "victim",
    "被害人": "criminal_defendant",
    "victim_side": "criminal_defendant",
}


def _criminal_opposing_role(status: object) -> str | None:
    """返回该刑事地位的对立角色（非刑事地位返回 None）。"""
    return _CRIMINAL_OPPOSING.get(str(status or "").strip())


def _criminal_role(status: object) -> str | None:
    """把刑事地位（含历史中文值）归一为 canonical 角色（criminal_defendant / victim）。"""
    opposing = _criminal_opposing_role(status)
    if not opposing:
        return None
    return _criminal_opposing_role(opposing)
