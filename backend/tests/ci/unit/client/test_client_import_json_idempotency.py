"""JSON 批量导入无证件号条目的幂等与计数回归（b-0082-f11）。"""

from __future__ import annotations

import pytest

from apps.client.models import Client
from apps.client.services.client_admin_service import ClientAdminService

ITEM = {"name": "无证件号当事人", "client_type": "natural", "phone": "0571-00000000"}  # privacy-allow


@pytest.mark.django_db
def test_import_json_items_without_id_number_is_idempotent_and_counted():
    """无证件号条目：同批重复与重导入都只落一条，复用条目记为 skipped。"""
    svc = ClientAdminService()
    assert svc.import_json_items([dict(ITEM), dict(ITEM)]) == (1, 1, [])
    assert svc.import_json_items([dict(ITEM)]) == (0, 1, [])
    assert Client.objects.filter(name=ITEM["name"], id_number__isnull=True).count() == 1
