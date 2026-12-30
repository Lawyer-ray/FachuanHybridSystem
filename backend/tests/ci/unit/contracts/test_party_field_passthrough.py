"""合同创建当事人要素透传回归：

`POST /contracts/full` 的 parties 项携带识别抽出的 id_number / address /
legal_representative / client_type（或 entity_type），新建 Client 时落库；
命中既有 Client 时只补空字段（非空不覆盖、is_our_client 不改、不 promote）；
律师手选的 role（我方/对方）原样落地，不被 is_our_client 反向纠正。
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from apps.client.models import Client
from apps.contracts.models import ContractParty, PartyRole
from apps.contracts.schemas.party_schemas import ContractPartyCreateIn
from apps.contracts.services.contract.mutation.service import ContractMutationService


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


class TestPartyschema:
    def test_optional_party_fields_default_empty(self) -> None:
        party = ContractPartyCreateIn(client_name="某虚构公司", role="OPPOSING")
        assert party.client_type == ""
        assert party.entity_type == ""
        assert party.id_number == ""
        assert party.address == ""
        assert party.legal_representative == ""

    def test_accepts_extracted_party_fields(self) -> None:
        party = ContractPartyCreateIn(
            client_name="某虚构公司",
            role="PRINCIPAL",
            entity_type="legal",
            id_number="91440101MA59TEST00",
            address="广东省广州市某区某路1号",
            legal_representative="张某某",
        )
        assert party.entity_type == "legal"
        assert party.id_number == "91440101MA59TEST00"
        assert party.address == "广东省广州市某区某路1号"
        assert party.legal_representative == "张某某"


@pytest.mark.django_db
class TestPartyFieldPassthrough:
    def test_new_client_receives_extracted_fields(self, mutation_service) -> None:
        data = {
            "name": "透传新当事人合同",
            "case_type": "civil",
            "parties": [
                {
                    "client_name": "某虚构委托人有限公司",
                    "role": "PRINCIPAL",
                    "entity_type": "legal",
                    "id_number": "91440101MA59TEST01",
                    "address": "广东省某市某区某路1号",
                    "legal_representative": "张某某",
                }
            ],
        }
        mutation_service.create_contract(data)
        client = Client.objects.get(name="某虚构委托人有限公司")
        assert client.client_type == "legal"
        assert client.id_number == "91440101MA59TEST01"
        assert client.address == "广东省某市某区某路1号"
        assert client.legal_representative == "张某某"
        assert client.is_our_client is True

    def test_client_type_takes_priority_over_entity_type(self, mutation_service) -> None:
        data = {
            "name": "主体类型优先合同",
            "case_type": "civil",
            "parties": [
                {
                    "client_name": "某虚构合伙企业",
                    "role": "OPPOSING",
                    "client_type": "non_legal_org",
                    "entity_type": "legal",
                }
            ],
        }
        mutation_service.create_contract(data)
        client = Client.objects.get(name="某虚构合伙企业")
        assert client.client_type == "non_legal_org"
        assert client.is_our_client is False

    def test_entity_type_fallback_and_natural(self, mutation_service) -> None:
        data = {
            "name": "自然人识别合同",
            "case_type": "civil",
            "parties": [
                {"client_name": "李某某", "role": "OPPOSING", "entity_type": "natural"},
                {"client_name": "另一个虚构人", "role": "OPPOSING", "entity_type": "unknown"},
            ],
        }
        mutation_service.create_contract(data)
        assert Client.objects.get(name="李某某").client_type == "natural"
        assert Client.objects.get(name="另一个虚构人").client_type == "natural"

    def test_existing_client_only_fills_missing_fields(self, mutation_service) -> None:
        existing = Client.objects.create(
            name="某既有虚构公司",
            client_type=Client.LEGAL,
            legal_representative="原有代表",
            address="原地址某区",
            is_our_client=False,
        )
        data = {
            "name": "补空字段合同",
            "case_type": "civil",
            "parties": [
                {
                    "client_name": "某既有虚构公司",
                    "role": "PRINCIPAL",
                    "entity_type": "legal",
                    "id_number": "91440101MA59TEST02",
                    "address": "新地址某区",
                    "legal_representative": "新代表",
                }
            ],
        }
        mutation_service.create_contract(data)
        existing.refresh_from_db()
        # 空字段补上
        assert existing.id_number == "91440101MA59TEST02"
        # 非空字段不覆盖
        assert existing.address == "原地址某区"
        assert existing.legal_representative == "原有代表"
        # 不改 is_our_client，不做 promote
        assert existing.is_our_client is False

    def test_existing_client_by_id_only_fills_missing_fields(self, mutation_service) -> None:
        existing = Client.objects.create(
            name="按ID命中公司",
            client_type=Client.LEGAL,
            legal_representative="代表甲",
            is_our_client=True,
        )
        data = {
            "name": "按ID补字段合同",
            "case_type": "civil",
            "parties": [
                {
                    "client_id": existing.pk,
                    "role": "OPPOSING",
                    "id_number": "91440101MA59TEST03",
                    "address": "某省某市某区某路3号",
                    "legal_representative": "代表乙",
                }
            ],
        }
        mutation_service.create_contract(data)
        existing.refresh_from_db()
        assert existing.id_number == "91440101MA59TEST03"
        assert existing.address == "某省某市某区某路3号"
        assert existing.legal_representative == "代表甲"
        assert existing.is_our_client is True

    def test_manual_role_is_kept_when_client_is_not_our_client(self, mutation_service) -> None:
        existing = Client.objects.create(
            name="非我方既有公司", client_type=Client.NATURAL, is_our_client=False
        )
        data = {
            "name": "律师手选身份合同",
            "case_type": "civil",
            "parties": [{"client_name": "非我方既有公司", "role": "PRINCIPAL"}],
        }
        contract = mutation_service.create_contract(data)
        party = ContractParty.objects.get(contract=contract, client=existing)
        assert party.role == PartyRole.PRINCIPAL.value
        existing.refresh_from_db()
        assert existing.is_our_client is False

    def test_legal_without_legal_rep_does_not_error(self, mutation_service) -> None:
        data = {
            "name": "法人缺法代兼容合同",
            "case_type": "civil",
            "parties": [{"client_name": "某虚构公司有限公司", "role": "PRINCIPAL", "entity_type": "legal"}],
        }
        contract = mutation_service.create_contract(data)
        client = Client.objects.get(name="某虚构公司有限公司")
        assert client.client_type == "legal"
        assert client.legal_representative == ""
        assert ContractParty.objects.filter(contract=contract, client=client).exists()

    def test_old_payload_without_new_fields_still_works(self, mutation_service) -> None:
        data = {
            "name": "旧请求兼容合同",
            "case_type": "civil",
            "parties": [{"client_name": "某旧请求公司", "role": "OPPOSING"}],
        }
        contract = mutation_service.create_contract(data)
        client = Client.objects.get(name="某旧请求公司")
        assert client.legal_representative == ""
        assert client.id_number is None
        assert ContractParty.objects.filter(contract=contract, client=client).exists()
