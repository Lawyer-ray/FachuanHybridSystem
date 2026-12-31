"""083-be-contracts-1 回归：收款写接口按管理员律所收敛（不再跨律所增/改/删收款）。

创建/更新/删除收款原先只过 ``ensure_admin``（全局 is_admin/is_superuser），
未接入 ``ContractAccessPolicy`` 的管理员律所收敛——挂 A 律所的管理员可对
仅有 B 所指派的合同增/改/删收款。修复后在写路径追加同一 policy 校验。
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client as TestClient

from apps.contracts.models import ContractAssignment, ContractPayment
from apps.contracts.services.payment.contract_payment_service import ContractPaymentService
from apps.core.exceptions import PermissionDenied
from apps.organization.models import LawFirm
from apps.testing.factories import ContractFactory, LawyerFactory


def _firm(name: str) -> LawFirm:
    return LawFirm.objects.create(name=name)


def _cross_firm_contract() -> tuple[LawFirm, LawFirm, Any, Any]:
    firm_a = _firm("收款甲所")
    firm_b = _firm("收款乙所")
    admin_a = LawyerFactory(is_admin=True, law_firm=firm_a)
    lawyer_b = LawyerFactory(law_firm=firm_b)
    contract = ContractFactory(fixed_amount=Decimal("50000"))
    ContractAssignment.objects.create(contract=contract, lawyer=lawyer_b)
    return firm_a, firm_b, admin_a, contract


@pytest.mark.django_db
class TestPaymentWriteFirmScoping:
    def test_cross_firm_admin_cannot_create_payment(self) -> None:
        _, _, admin_a, contract = _cross_firm_contract()
        svc = ContractPaymentService()
        with pytest.raises(PermissionDenied):
            svc.create_payment(
                contract_id=contract.id,
                amount=Decimal("1000"),
                user=admin_a,
                confirm=True,
            )
        assert not ContractPayment.objects.filter(contract=contract).exists()

    def test_cross_firm_admin_cannot_update_payment(self) -> None:
        _, _, admin_a, contract = _cross_firm_contract()
        payment = ContractPayment.objects.create(
            contract=contract, amount=Decimal("1000"), received_at=date(2026, 1, 5)
        )
        svc = ContractPaymentService()
        with pytest.raises(PermissionDenied):
            svc.update_payment(payment_id=payment.id, data={"note": "篡改"}, user=admin_a, confirm=True)
        payment.refresh_from_db()
        assert payment.note != "篡改"

    def test_cross_firm_admin_cannot_delete_payment(self) -> None:
        _, _, admin_a, contract = _cross_firm_contract()
        payment = ContractPayment.objects.create(
            contract=contract, amount=Decimal("1000"), received_at=date(2026, 1, 5)
        )
        svc = ContractPaymentService()
        with pytest.raises(PermissionDenied):
            svc.delete_payment(payment_id=payment.id, user=admin_a, confirm=True)
        assert ContractPayment.objects.filter(pk=payment.id).exists()

    def test_same_firm_admin_can_write_payment(self) -> None:
        firm = _firm("收款同所")
        admin = LawyerFactory(is_admin=True, law_firm=firm)
        member = LawyerFactory(law_firm=firm)
        contract = ContractFactory(fixed_amount=Decimal("50000"))
        ContractAssignment.objects.create(contract=contract, lawyer=member)

        svc = ContractPaymentService()
        payment = svc.create_payment(
            contract_id=contract.id,
            amount=Decimal("1000"),
            user=admin,
            confirm=True,
        )
        updated = svc.update_payment(payment_id=payment.id, data={"note": "本所可改"}, user=admin, confirm=True)
        assert updated.note == "本所可改"
        assert svc.delete_payment(payment_id=payment.id, user=admin, confirm=True) == {"success": True}

    def test_firmless_admin_keeps_full_visibility(self) -> None:
        _, _, _, contract = _cross_firm_contract()
        admin_platform = LawyerFactory(is_admin=True)
        svc = ContractPaymentService()
        payment = svc.create_payment(
            contract_id=contract.id,
            amount=Decimal("1000"),
            user=admin_platform,
            confirm=True,
        )
        assert payment.pk is not None

    def test_api_cross_firm_admin_post_payment_403(self) -> None:
        _, _, admin_a, contract = _cross_firm_contract()
        client = TestClient()
        client.force_login(admin_a)
        resp = client.post(
            "/api/v1/contracts/finance/payments",
            data={
                "contract_id": contract.id,
                "amount": 1000.0,
                "received_at": "2026-02-01",
                "note": "跨所注入",
                "confirm": True,
            },
            content_type="application/json",
            HTTP_HOST="localhost",
        )
        assert resp.status_code == 403, resp.content
        assert not ContractPayment.objects.filter(contract=contract).exists()
