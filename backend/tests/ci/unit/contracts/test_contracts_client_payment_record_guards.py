"""ClientPaymentRecord 金额 DB 约束与导入口查重键回归测试（b-0101-f2）。"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from django.db import IntegrityError, transaction

from apps.contracts.models import ClientPaymentRecord, Contract
from apps.contracts.services.contract_import_service import ContractImportService


@pytest.mark.django_db
class TestClientPaymentRecordGuards:
    def test_non_positive_amount_rejected_by_db_constraint(self) -> None:
        contract = Contract.objects.create(name="回款金额约束合同", case_type="civil")
        with pytest.raises(IntegrityError), transaction.atomic():
            ClientPaymentRecord.objects.create(contract=contract, amount=Decimal("0"))

    def test_import_keeps_equal_amount_records_with_distinct_note(self) -> None:
        service = ContractImportService(client_resolve=MagicMock(), lawyer_resolve=MagicMock())
        payload = {
            "name": "导入同额回款合同",
            "case_type": "civil",
            "client_payment_records": [
                {"amount": "5000.00", "note": "首期"},
                {"amount": "5000.00", "note": "二期"},
            ],
        }
        contract = service.resolve(payload)  # type: ignore[arg-type]
        notes = sorted(ClientPaymentRecord.objects.filter(contract=contract).values_list("note", flat=True))
        assert notes == ["二期", "首期"]
