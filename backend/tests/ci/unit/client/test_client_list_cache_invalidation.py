"""list_all_clients 整库列表缓存的失效回归（b-0082-f7）。

修复前：固定键缓存 5 分钟且全仓无失效点，建/删当事人后仍读到旧快照（含已删对象）。
"""

from __future__ import annotations

import pytest
from django.core.cache import cache

from apps.client.models import Client
from apps.client.services.client_internal_query_service import ClientInternalQueryService

_KEY = "internal:clients:all"
_NAME = "缓存失效回归当事人"


@pytest.fixture
def service() -> ClientInternalQueryService:
    cache.delete(_KEY)
    yield ClientInternalQueryService()
    cache.delete(_KEY)


@pytest.mark.django_db(transaction=True)
def test_list_all_clients_refreshes_after_client_create_and_delete(service: ClientInternalQueryService) -> None:
    assert _NAME not in {c.name for c in service.list_all_clients()}  # 预热：写入建之前的快照
    client = Client.objects.create(name=_NAME, client_type=Client.NATURAL)
    assert _NAME in {c.name for c in service.list_all_clients()}
    client.delete()
    assert _NAME not in {c.name for c in service.list_all_clients()}
