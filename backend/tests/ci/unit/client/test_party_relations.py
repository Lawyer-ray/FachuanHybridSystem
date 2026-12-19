"""``GET /api/v1/client/clients/{id}/relations`` 契约门禁。

核心不是「五个数组有值」，而是**与删除守卫同一口径**：
页面上的 deletable/blockers 必须就是 DELETE 会被拦下的那些关联。
测试从两个方向钉住：同一份数据两边一致 + 守卫确实调用了同一个 service 函数。
"""

from __future__ import annotations

import pytest

from apps.automation.models import GsxtReportTask
from apps.cases.models import CaseParty
from apps.client.models import Client, PropertyClue
from apps.client.services.client_mutation_service import ClientMutationService
from apps.client.services.client_relation_service import DETAIL_LIMIT, ClientRelationService
from apps.contracts.models import ContractParty, SupplementaryAgreement, SupplementaryAgreementParty
from apps.core.exceptions import ValidationException
from apps.testing.factories import CaseFactory, ClientFactory, ContractFactory

URL_TEMPLATE = "/api/v1/client/clients/{client_id}/relations"


def _url(client_id: int) -> str:
    return URL_TEMPLATE.format(client_id=client_id)


def _seed_full_relations(client: Client) -> None:
    case = CaseFactory(name="关联案件")
    CaseParty.objects.create(case=case, client=client, legal_status="plaintiff")

    contract = ContractFactory(name="关联合同")
    ContractParty.objects.create(contract=contract, client=client, role="PRINCIPAL")

    agreement = SupplementaryAgreement.objects.create(contract=contract, name="补充协议一")
    SupplementaryAgreementParty.objects.create(supplementary_agreement=agreement, client=client)

    GsxtReportTask.objects.create(client=client, company_name="关联企业")
    PropertyClue.objects.create(client=client, clue_type=PropertyClue.BANK, content="某银行账户")


@pytest.mark.django_db
def test_relations_lists_five_categories(authenticated_client):
    client = ClientFactory(name="影响面客户", client_type=Client.NATURAL, is_our_client=True)
    _seed_full_relations(client)

    resp = authenticated_client.get(_url(client.pk))
    assert resp.status_code == 200, resp.content
    data = resp.json()

    assert [item["name"] for item in data["cases"]] == ["关联案件"]
    assert data["cases"][0]["legal_status"] == "plaintiff"
    assert [item["name"] for item in data["contracts"]] == ["关联合同"]
    assert data["contracts"][0]["role"] == "PRINCIPAL"
    assert [item["name"] for item in data["supplementary_agreements"]] == ["补充协议一"]
    assert [item["name"] for item in data["gsxt_tasks"]] == ["关联企业"]
    assert [item["name"] for item in data["property_clues"]] == ["某银行账户"]


@pytest.mark.django_db
def test_blockers_and_deletable_match_delete_guard(authenticated_client):
    client = ClientFactory(name="影响面客户", client_type=Client.NATURAL, is_our_client=True)
    _seed_full_relations(client)

    data = authenticated_client.get(_url(client.pk)).json()
    assert data["deletable"] is False
    assert {(item["kind"], item["label"], item["count"]) for item in data["blockers"]} == {
        ("case", "案件", 1),
        ("contract", "合同", 1),
        ("supplementary", "补充协议", 1),
        ("gsxt", "企查报告任务", 1),
        ("clue", "财产线索", 1),
    }

    # 同一个客户：删除守卫必须报出同一批 label/count
    with pytest.raises(ValidationException) as exc_info:
        ClientMutationService()._ensure_client_deletable(Client.objects.get(pk=client.pk))
    message = str(exc_info.value)
    for blocker in data["blockers"]:
        assert f"{blocker['label']} {blocker['count']} 条" in message


@pytest.mark.django_db
def test_guard_uses_the_same_relation_service(monkeypatch):
    """反向验证：守卫改走别的口径，这条会红。"""
    client = ClientFactory(name="守卫委托验证", client_type=Client.NATURAL)
    calls: list[int] = []

    def fake_build_blockers(self, target):
        calls.append(target.pk)
        return [{"kind": "case", "label": "案件", "count": 99}]

    monkeypatch.setattr(ClientRelationService, "build_blockers", fake_build_blockers)
    with pytest.raises(ValidationException, match="案件 99 条"):
        ClientMutationService()._ensure_client_deletable(client)
    assert calls == [client.pk]


@pytest.mark.django_db
def test_no_relations_is_deletable(authenticated_client):
    client = ClientFactory(name="无关联客户", client_type=Client.NATURAL)

    data = authenticated_client.get(_url(client.pk)).json()
    assert data["deletable"] is True
    assert data["blockers"] == []
    assert data["cases"] == []
    assert data["contracts"] == []
    assert data["supplementary_agreements"] == []
    assert data["gsxt_tasks"] == []
    assert data["property_clues"] == []


@pytest.mark.django_db
def test_relation_details_are_capped_while_blockers_keep_full_count(authenticated_client):
    """明细每组有上限，完整数量仍由 blockers 的 count 给出（deletable 口径不受截断影响）。"""
    client = ClientFactory(name="明细上限客户", client_type=Client.NATURAL, is_our_client=True)
    total = DETAIL_LIMIT + 5
    PropertyClue.objects.bulk_create(
        [PropertyClue(client=client, clue_type=PropertyClue.BANK, content=f"账户 {i}") for i in range(total)]
    )
    GsxtReportTask.objects.bulk_create([GsxtReportTask(client=client, company_name=f"企业 {i}") for i in range(total)])

    data = authenticated_client.get(_url(client.pk)).json()

    assert len(data["property_clues"]) == DETAIL_LIMIT
    assert len(data["gsxt_tasks"]) == DETAIL_LIMIT
    assert data["deletable"] is False
    assert {(item["kind"], item["count"]) for item in data["blockers"]} == {
        ("gsxt", total),
        ("clue", total),
    }


@pytest.mark.django_db
def test_relations_missing_client_404(authenticated_client):
    resp = authenticated_client.get(_url(999999))
    assert resp.status_code == 404
    # 不存在的客户不许漏出任何关系载荷（只看状态码验不出「空数组冒充 404」）
    assert "contracts" not in resp.json()
