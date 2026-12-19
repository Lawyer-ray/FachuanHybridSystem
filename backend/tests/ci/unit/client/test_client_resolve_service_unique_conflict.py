"""ClientResolveService.resolve 的 id_number 唯一约束并发兜底回归测试。"""

from __future__ import annotations

from typing import Any

import pytest
from django.db import IntegrityError

from apps.client.models import Client
from apps.client.services.client_resolve_service import ClientResolveService
from apps.testing.factories import ClientFactory

ID_NUMBER = "TEST-CLIENT-ID-0001"


@pytest.mark.django_db
def test_resolve_reuses_client_inserted_in_the_concurrent_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """「先查」看不到行 + 建时撞 id_number 唯一约束：复用对端那一行，不冒泡 IntegrityError。"""
    concurrent = ClientFactory(client_type="natural", id_number=ID_NUMBER, name="并发对端当事人")

    real_filter = Client.objects.filter
    calls = {"n": 0}

    def filter_blind_once(*args: Any, **kwargs: Any) -> Any:
        # 只盲「先查」这一次：撞约束后的复核必须走真实查询才能拿到对端那一行
        calls["n"] += 1
        return Client.objects.none() if calls["n"] == 1 else real_filter(*args, **kwargs)

    def get_or_create_bubbles(**kwargs: Any) -> Any:
        raise IntegrityError("duplicate key value violates unique constraint")

    monkeypatch.setattr(Client.objects, "filter", filter_blind_once)
    monkeypatch.setattr(Client.objects, "get_or_create", get_or_create_bubbles)

    client = ClientResolveService().resolve({"name": "本次导入当事人", "client_type": "natural", "id_number": ID_NUMBER})

    assert client.pk == concurrent.pk
    assert Client.objects.filter(id_number=ID_NUMBER).count() == 1
