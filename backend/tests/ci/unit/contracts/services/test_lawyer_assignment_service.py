"""LawyerAssignmentService 重复 lawyer_ids 入参校验测试。"""

from __future__ import annotations

import pytest

from apps.contracts.models import ContractAssignment
from apps.contracts.services.assignment import LawyerAssignmentService
from apps.core.exceptions import ValidationException
from apps.organization.services import LawyerServiceAdapter
from apps.testing.factories import ContractFactory, LawyerFactory


@pytest.mark.django_db
class TestSetContractLawyersDuplicateIds:
    def test_duplicate_lawyer_ids_rejected_as_validation_error(self) -> None:
        """重复 lawyer_id 必须在业务层被拒（400），不能落到唯一约束抛 IntegrityError（500）。"""
        contract = ContractFactory()
        lawyer = LawyerFactory()
        service = LawyerAssignmentService(lawyer_service=LawyerServiceAdapter())

        with pytest.raises(ValidationException) as exc_info:
            service.set_contract_lawyers(contract.pk, [lawyer.pk, lawyer.pk])

        assert exc_info.value.code == "DUPLICATE_LAWYER_IDS"
        assert not ContractAssignment.objects.filter(contract=contract).exists()

    def test_distinct_lawyer_ids_still_assigned_in_order(self) -> None:
        contract = ContractFactory()
        first = LawyerFactory()
        second = LawyerFactory()
        service = LawyerAssignmentService(lawyer_service=LawyerServiceAdapter())

        assignments = service.set_contract_lawyers(contract.pk, [first.pk, second.pk])

        assert [(a.lawyer_id, a.is_primary, a.order) for a in assignments] == [
            (first.pk, True, 0),
            (second.pk, False, 1),
        ]
