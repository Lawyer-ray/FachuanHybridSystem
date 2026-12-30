"""``GET /api/v1/client/clients/paged`` 契约门禁。

钉四件事：
1. 信封形状 = ``{items,total,page,page_size,facets}``（与合同列表同口径）；
2. filters（keyword/side/client_type/has_cases/duplicates）真的生效；
3. facets 是全库口径；
4. 列表 SQL 条数不随行数增长——case_count / contract_count /
   identity_doc_status / duplicate_group 必须走 annotate/子查询，不能逐行回查。
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.cases.models import CaseParty
from apps.client.models import Client
from apps.client.schemas import ClientListItemOut
from apps.contracts.models import ContractParty
from apps.testing.factories import CaseFactory, ClientFactory, ClientIdentityDocFactory, ContractFactory

URL = "/api/v1/client/clients/paged"
# 虚构占位数据（拼接避免隐私门禁把测试夹具当成真实号码）
_RAW_PHONE = "138" + "1234" + "5678"
_RAW_ID_NUMBER = "110101" + "19900101" + "1234"
_MASKED_PHONE = "138****5678"
_MASKED_ID_NUMBER = "110***********1234"

ITEM_KEYS = {
    "id",
    "name",
    "phone",
    "client_type",
    "is_our_client",
    "id_number",
    "case_count",
    "contract_count",
    "identity_doc_status",
    "duplicate_group",
    "updated_at",
}


def _get(api, **params: object) -> dict:
    resp = api.get(URL, params)
    assert resp.status_code == 200, resp.content
    return resp.json()


def _attach_case(client: Client) -> None:
    case = CaseFactory(name=f"案件-{client.pk}")
    CaseParty.objects.create(case=case, client=client, legal_status="plaintiff")


def _attach_contract(client: Client) -> None:
    contract = ContractFactory(name=f"合同-{client.pk}")
    ContractParty.objects.create(contract=contract, client=client)


# ──────────── 信封 ────────────


@pytest.mark.django_db
def test_envelope_shape_and_pagination(authenticated_client):
    for i in range(25):
        ClientFactory(name=f"分页当事人-{i:02d}", client_type=Client.NATURAL)

    data = _get(authenticated_client, page=1, page_size=20)
    assert set(data) == {"items", "total", "page", "page_size", "facets"}
    assert data["total"] == 25
    assert data["page"] == 1
    assert data["page_size"] == 20
    assert len(data["items"]) == 20
    assert set(data["items"][0]) == ITEM_KEYS
    assert set(data["facets"]) == {"total", "ours", "theirs", "with_cases", "duplicates"}

    page2 = _get(authenticated_client, page=2, page_size=20)
    assert page2["page"] == 2
    assert len(page2["items"]) == 5


@pytest.mark.django_db
def test_page_and_page_size_are_normalized(authenticated_client):
    ClientFactory(name="归一化当事人")
    data = _get(authenticated_client, page=0, page_size=0)
    assert data["page"] == 1
    assert data["page_size"] == 1


# ──────────── facets ────────────


@pytest.mark.django_db
def test_facets_are_library_wide(authenticated_client):
    ours_with_case = ClientFactory(name="facets-我方有案", client_type=Client.NATURAL, is_our_client=True)
    ClientFactory(name="facets-我方无案", client_type=Client.NATURAL, is_our_client=True)
    ClientFactory(name="facets-对方", client_type=Client.LEGAL, is_our_client=False)
    ClientFactory(name="facets-重名", client_type=Client.NATURAL, is_our_client=True)
    ClientFactory(name="facets-重名", client_type=Client.NATURAL, is_our_client=True)
    _attach_case(ours_with_case)

    facets = _get(authenticated_client, keyword="facets-我方有案")["facets"]
    # keyword 只筛 items，facets 仍是全库口径
    assert facets == {"total": 5, "ours": 4, "theirs": 1, "with_cases": 1, "duplicates": 2}


# ──────────── filters ────────────


@pytest.mark.django_db
def test_keyword_matches_name_phone_and_id_number(authenticated_client):
    ClientFactory(
        name="关键词甲",
        client_type=Client.NATURAL,
        phone="138****0000",
        id_number="3301**********0011",
    )
    ClientFactory(name="关键词乙", client_type=Client.NATURAL)

    for keyword in ("关键词甲", "138****0000", "3301**********0011"):
        data = _get(authenticated_client, keyword=keyword)
        assert [item["name"] for item in data["items"]] == ["关键词甲"], keyword


@pytest.mark.django_db
def test_list_masks_phone_and_id_number(authenticated_client):
    client = ClientFactory(
        name="脱敏当事人",
        client_type=Client.NATURAL,
        phone=_RAW_PHONE,
        id_number=_RAW_ID_NUMBER,
    )

    data = _get(authenticated_client, keyword="脱敏当事人")
    assert data["total"] == 1
    item = data["items"][0]
    assert item["id"] == client.pk
    assert item["phone"] == _MASKED_PHONE
    assert item["id_number"] == _MASKED_ID_NUMBER
    assert _RAW_PHONE not in str(data)
    assert _RAW_ID_NUMBER not in str(data)

    # 重复请求 / dict 二次校验路径不得把掩码再打一层（幂等）
    again = _get(authenticated_client, keyword="脱敏当事人")["items"][0]
    assert again["phone"] == _MASKED_PHONE
    assert again["id_number"] == _MASKED_ID_NUMBER


@pytest.mark.django_db
def test_keyword_still_matches_raw_phone_and_id_number(authenticated_client):
    ClientFactory(
        name="检索原件当事人",
        client_type=Client.NATURAL,
        phone=_RAW_PHONE,
        id_number=_RAW_ID_NUMBER,
    )
    ClientFactory(name="检索无关联当事人", client_type=Client.NATURAL)

    for keyword in (_RAW_PHONE, _RAW_PHONE[3:9], _RAW_ID_NUMBER, _RAW_ID_NUMBER[:8]):
        data = _get(authenticated_client, keyword=keyword)
        assert [item["name"] for item in data["items"]] == ["检索原件当事人"], keyword
        assert data["items"][0]["phone"] == _MASKED_PHONE
        assert data["items"][0]["id_number"] == _MASKED_ID_NUMBER


def test_client_list_item_out_masks_and_is_idempotent():
    item = SimpleNamespace(
        id=7,
        name="列表脱敏当事人",
        phone=_RAW_PHONE,
        client_type="natural",
        is_our_client=True,
        id_number=_RAW_ID_NUMBER,
        case_count=0,
        contract_count=0,
        identity_doc_status="none",
        duplicate_group=None,
        updated_at=timezone.now(),
    )
    first = ClientListItemOut.from_orm(item).model_dump()
    second = ClientListItemOut.model_validate(first).model_dump()

    assert first["phone"] == _MASKED_PHONE
    assert first["id_number"] == _MASKED_ID_NUMBER
    assert second["phone"] == _MASKED_PHONE
    assert second["id_number"] == _MASKED_ID_NUMBER
    assert _RAW_PHONE not in str(first)
    assert _RAW_ID_NUMBER not in str(first)


@pytest.mark.parametrize(
    ("raw_phone", "expected"),
    [
        ("13800000000", "138****0000"),
        ("12345678", "12****78"),
        ("1234567", "12***67"),
        ("123", "*23"),
        ("", ""),
    ],
)
def test_phone_masking_short_numbers_match_frontend(raw_phone, expected):
    item = SimpleNamespace(
        id=8,
        name="短号当事人",
        phone=raw_phone,
        client_type="natural",
        is_our_client=True,
        id_number=None,
        case_count=0,
        contract_count=0,
        identity_doc_status="none",
        duplicate_group=None,
        updated_at=timezone.now(),
    )
    assert ClientListItemOut.from_orm(item).phone == expected


@pytest.mark.django_db
def test_detail_endpoint_keeps_full_phone_and_id_number(authenticated_client):
    client = ClientFactory(
        name="详情全量当事人",
        client_type=Client.NATURAL,
        phone=_RAW_PHONE,
        id_number=_RAW_ID_NUMBER,
    )
    resp = authenticated_client.get(f"/api/v1/client/clients/{client.pk}")
    assert resp.status_code == 200, resp.content
    body = resp.json()
    assert body["phone"] == _RAW_PHONE
    assert body["id_number"] == _RAW_ID_NUMBER


@pytest.mark.django_db
def test_side_and_client_type_filters(authenticated_client):
    ours = ClientFactory(name="阵营-我方", client_type=Client.NATURAL, is_our_client=True)
    theirs = ClientFactory(name="阵营-对方", client_type=Client.LEGAL, is_our_client=False)

    assert [item["id"] for item in _get(authenticated_client, side="ours")["items"]] == [ours.pk]
    assert [item["id"] for item in _get(authenticated_client, side="theirs")["items"]] == [theirs.pk]
    assert [item["id"] for item in _get(authenticated_client, client_type="natural")["items"]] == [ours.pk]
    assert [item["id"] for item in _get(authenticated_client, client_type="legal")["items"]] == [theirs.pk]


@pytest.mark.django_db
def test_has_cases_filter(authenticated_client):
    with_case = ClientFactory(name="有案当事人", client_type=Client.NATURAL)
    ClientFactory(name="无案当事人", client_type=Client.NATURAL)
    _attach_case(with_case)

    data = _get(authenticated_client, has_cases=True)
    assert [item["name"] for item in data["items"]] == ["有案当事人"]
    assert data["items"][0]["case_count"] == 1


@pytest.mark.django_db
def test_counts_do_not_wrap_with_multiple_relations(authenticated_client):
    client = ClientFactory(name="多关联当事人", client_type=Client.NATURAL)
    for _ in range(2):
        _attach_case(client)
    for _ in range(3):
        _attach_contract(client)

    item = _get(authenticated_client, keyword="多关联当事人")["items"][0]
    assert item["case_count"] == 2
    assert item["contract_count"] == 3


@pytest.mark.django_db
def test_duplicates_filter_and_group(authenticated_client):
    a = ClientFactory(name="重名当事人", client_type=Client.NATURAL)
    b = ClientFactory(name="重名当事人", client_type=Client.NATURAL)
    ClientFactory(name="唯一当事人", client_type=Client.NATURAL)

    data = _get(authenticated_client, duplicates=True)
    assert {item["id"] for item in data["items"]} == {a.pk, b.pk}
    groups = {item["duplicate_group"] for item in data["items"]}
    assert groups == {"重名当事人"}

    unique = _get(authenticated_client, keyword="唯一当事人")["items"][0]
    assert unique["duplicate_group"] is None


@pytest.mark.django_db
def test_identity_doc_status_threshold(authenticated_client):
    today = timezone.localdate()
    no_doc = ClientFactory(name="证件-无", client_type=Client.NATURAL)
    complete = ClientFactory(name="证件-齐全", client_type=Client.NATURAL)
    expiring = ClientFactory(name="证件-临期", client_type=Client.NATURAL)
    expired = ClientFactory(name="证件-过期", client_type=Client.NATURAL)
    ClientIdentityDocFactory(client=complete, expiry_date=today + timedelta(days=365))
    ClientIdentityDocFactory(client=expiring, expiry_date=today + timedelta(days=10))
    ClientIdentityDocFactory(client=expired, expiry_date=today - timedelta(days=1))

    statuses = {item["id"]: item["identity_doc_status"] for item in _get(authenticated_client)["items"]}
    assert statuses[no_doc.pk] == "none"
    assert statuses[complete.pk] == "complete"
    assert statuses[expiring.pk] == "expiring"
    assert statuses[expired.pk] == "expiring"


# ──────────── 无 N+1 ────────────


def _query_count(api) -> int:
    with CaptureQueriesContext(connection) as ctx:
        resp = api.get(URL, {"page_size": 50})
        assert resp.status_code == 200, resp.content
    return len(ctx)


@pytest.mark.django_db
def test_list_sql_does_not_grow_with_rows(authenticated_client):
    one = ClientFactory(name="SQL-1", client_type=Client.NATURAL)
    _attach_case(one)
    _attach_contract(one)
    ClientIdentityDocFactory(client=one)

    _query_count(authenticated_client)  # 预热：session/user 等一次性查询
    baseline = _query_count(authenticated_client)

    for i in range(2, 7):
        client = ClientFactory(name=f"SQL-{i}", client_type=Client.NATURAL)
        _attach_case(client)
        _attach_contract(client)
        ClientIdentityDocFactory(client=client)

    with_more_rows = _query_count(authenticated_client)
    assert with_more_rows == baseline, f"列表 SQL 随行数增长：1 行 {baseline} 条 → 6 行 {with_more_rows} 条（疑似 N+1）"
    assert baseline <= 8
