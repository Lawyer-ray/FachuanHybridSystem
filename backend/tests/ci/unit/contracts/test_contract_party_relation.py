"""ContractParty.relation（委托人与犯罪嫌疑人/被告人的关系）模型、Schema 与服务透传回归。

虚构数据：甲方/乙某/某虚构公司；不涉及真实姓名、证件号、案号。
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from apps.contracts.models import ContractParty, PartyRole
from apps.contracts.schemas.party_schemas import ContractPartyCreateIn, ContractPartyIn, ContractPartyOut
from apps.contracts.services.contract.mutation.service import ContractMutationService
from apps.contracts.services.party.contract_party_service import ContractPartyService
from apps.testing.factories import ClientFactory, ContractFactory


@pytest.fixture
def mutation_service():
    validator = MagicMock()
    validator.validate_fee_mode.return_value = None
    validator.validate_stages.return_value = ["一审"]
    lawyer_service = MagicMock()
    lawyer_service.set_contract_lawyers.return_value = []
    case_service = MagicMock()
    return ContractMutationService(
        validator=validator,
        lawyer_assignment_service=lawyer_service,
        case_service=case_service,
    )


class TestPartyRelationSchema:
    def test_create_in_relation_defaults_empty(self) -> None:
        party = ContractPartyCreateIn(client_name="某虚构委托人甲", role="PRINCIPAL")
        assert party.relation == ""

    def test_create_in_accepts_relation(self) -> None:
        party = ContractPartyCreateIn(client_name="某虚构委托人甲", role="PRINCIPAL", relation="女儿")
        assert party.relation == "女儿"

    def test_party_in_has_relation(self) -> None:
        payload = ContractPartyIn(client_id=1, role="PRINCIPAL", relation="父亲")
        assert payload.relation == "父亲"

    def test_out_declares_relation_field(self) -> None:
        assert "relation" in ContractPartyOut.model_fields


@pytest.mark.django_db
class TestPartyRelationModel:
    def test_relation_persists_and_reads_back(self) -> None:
        contract = ContractFactory()
        client = ClientFactory(name="某虚构当事人甲", client_type="natural", is_our_client=True)
        party = ContractParty.objects.create(
            contract=contract, client=client, role=PartyRole.PRINCIPAL, relation="配偶"
        )
        party.refresh_from_db()
        assert party.relation == "配偶"

    def test_relation_defaults_to_empty_string(self) -> None:
        contract = ContractFactory()
        client = ClientFactory(name="某虚构当事人乙", client_type="natural", is_our_client=True)
        party = ContractParty.objects.create(contract=contract, client=client, role=PartyRole.PRINCIPAL)
        party.refresh_from_db()
        assert party.relation == ""


@pytest.mark.django_db
class TestCreateContractRelationPassthrough:
    def test_create_contract_persists_party_relation(self, mutation_service) -> None:
        data = {
            "name": "某虚构刑事委托合同",
            "case_type": "criminal",
            "parties": [
                {
                    "client_name": "某虚构委托人甲",
                    "role": "PRINCIPAL",
                    "relation": "父亲",
                }
            ],
        }
        contract = mutation_service.create_contract(data)
        party = ContractParty.objects.get(contract=contract, client__name="某虚构委托人甲")
        assert party.relation == "父亲"
        assert party.role == PartyRole.PRINCIPAL.value

    def test_create_contract_without_relation_stores_empty(self, mutation_service) -> None:
        data = {
            "name": "某虚构旧请求合同",
            "case_type": "civil",
            "parties": [{"client_name": "某虚构当事人乙", "role": "OPPOSING"}],
        }
        contract = mutation_service.create_contract(data)
        party = ContractParty.objects.get(contract=contract, client__name="某虚构当事人乙")
        assert party.relation == ""


@pytest.mark.django_db
class TestContractPartyServiceRelation:
    def test_add_party_creates_with_relation_and_keeps_manual_role(self) -> None:
        contract = ContractFactory()
        client = ClientFactory(name="某虚构委托人丙", client_type="natural", is_our_client=False)
        party = ContractPartyService().add_party(
            contract_id=contract.id,
            client_id=client.id,
            role=PartyRole.PRINCIPAL,
            relation="女儿",
        )
        party.refresh_from_db()
        assert party.relation == "女儿"
        assert party.role == PartyRole.PRINCIPAL.value

    def test_add_party_updates_relation_when_existing(self) -> None:
        contract = ContractFactory()
        client = ClientFactory(name="某虚构委托人丁", client_type="natural", is_our_client=True)
        existing = ContractParty.objects.create(
            contract=contract, client=client, role=PartyRole.PRINCIPAL, relation="妻子"
        )
        party = ContractPartyService().add_party(
            contract_id=contract.id,
            client_id=client.id,
            role=PartyRole.PRINCIPAL,
            relation="配偶",
        )
        assert party.pk == existing.pk
        party.refresh_from_db()
        assert party.relation == "配偶"

    def test_add_party_without_relation_keeps_existing_relation(self) -> None:
        contract = ContractFactory()
        client = ClientFactory(name="某虚构委托人戊", client_type="natural", is_our_client=True)
        ContractParty.objects.create(contract=contract, client=client, role=PartyRole.PRINCIPAL, relation="母亲")
        party = ContractPartyService().add_party(contract_id=contract.id, client_id=client.id)
        party.refresh_from_db()
        assert party.relation == "母亲"
