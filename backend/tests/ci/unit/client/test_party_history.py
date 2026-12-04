"""``GET /api/v1/client/clients/{id}/history`` 契约门禁。

SimpleHistory 快照 → 字段级 old→new；归档/反归档必须与普通更新区分开

"""

from __future__ import annotations

import json

import pytest
from django.utils import timezone

from apps.client.models import Client
from apps.testing.factories import ClientFactory

HISTORY_TEMPLATE = "/api/v1/client/clients/{client_id}/history"
DETAIL_TEMPLATE = "/api/v1/client/clients/{client_id}"

ITEM_KEYS = {"at", "user", "action", "field", "field_label", "old_value", "new_value"}


def _history(api, client_id: int, **params: object) -> dict:
    resp = api.get(HISTORY_TEMPLATE.format(client_id=client_id), params)
    assert resp.status_code == 200, resp.content
    return resp.json()


@pytest.mark.django_db
def test_created_and_field_level_update(authenticated_client):
    client = ClientFactory(name="历史当事人", client_type=Client.NATURAL, phone="138****0000")

    resp = authenticated_client.put(
        DETAIL_TEMPLATE.format(client_id=client.pk),
        data=json.dumps({"phone": "139****1111"}),
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content

    data = _history(authenticated_client, client.pk)
    assert set(data) == {"items", "total"}
    assert data["total"] == len(data["items"])
    assert all(set(item) == ITEM_KEYS for item in data["items"])

    actions = [item["action"] for item in data["items"]]
    assert "created" in actions
    assert "updated" in actions

    updated = next(item for item in data["items"] if item["action"] == "updated")
    assert updated["field"] == "phone"
    assert updated["field_label"] == "联系电话"
    assert updated["old_value"] == "138****0000"
    assert updated["new_value"] == "139****1111"


@pytest.mark.django_db
def test_boolean_field_is_rendered_in_chinese(authenticated_client):
    client = ClientFactory(name="阵营变更当事人", client_type=Client.NATURAL, is_our_client=True)
    resp = authenticated_client.put(
        DETAIL_TEMPLATE.format(client_id=client.pk),
        data=json.dumps({"is_our_client": False}),
        content_type="application/json",
    )
    assert resp.status_code == 200, resp.content

    item = next(item for item in _history(authenticated_client, client.pk)["items"] if item["field"] == "is_our_client")
    assert item["field_label"] == "是否为我方当事人"
    assert (item["old_value"], item["new_value"]) == ("是", "否")


@pytest.mark.django_db
def test_history_pagination_counts_flat_items(authenticated_client):
    client = ClientFactory(name="历史分页当事人", client_type=Client.NATURAL, phone="138****0000")
    for phone in ("138****0001", "138****0002", "138****0003"):
        resp = authenticated_client.put(
            DETAIL_TEMPLATE.format(client_id=client.pk),
            data=json.dumps({"phone": phone}),
            content_type="application/json",
        )
        assert resp.status_code == 200, resp.content

    full = _history(authenticated_client, client.pk, page_size=100)
    first = _history(authenticated_client, client.pk, page=1, page_size=2)
    second = _history(authenticated_client, client.pk, page=2, page_size=2)

    def _keys(items: list[dict]) -> list[tuple]:
        return [(item["at"], item["action"], item["field"], item["new_value"]) for item in items]

    assert full["total"] == len(full["items"]) == 4  # 创建 + 三次改电话
    assert first["total"] == full["total"] == second["total"]
    assert _keys(first["items"]) + _keys(second["items"]) == _keys(full["items"])


@pytest.mark.django_db
def test_history_missing_client_404(authenticated_client):
    resp = authenticated_client.get(HISTORY_TEMPLATE.format(client_id=999999))
    assert resp.status_code == 404
    # 不存在的客户不许漏出任何条目载荷（只看状态码会把「返回空 items 的 200→404 改动」漏掉）
    assert "items" not in resp.json()
