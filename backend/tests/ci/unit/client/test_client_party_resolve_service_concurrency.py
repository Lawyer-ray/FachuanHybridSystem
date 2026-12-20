"""ClientPartyResolveService 同名并发解析回归：同一个全新名称只允许落一行 Client。

原实现是纯 check-then-act（_find 未命中就 _create），Client.name 又没有唯一约束
（唯一键只在 id_number 上），两路并发解析同一个新名称时双方都查不到对方未提交的
insert，各自建库留下两条同名当事人。
"""

from __future__ import annotations

import threading
import time

import pytest
from django.db import connections

from apps.client.models import Client
from apps.client.services.client_party_resolve_service import ClientPartyResolveService


@pytest.mark.django_db(transaction=True)
def test_concurrent_resolve_creates_single_row_for_new_name(monkeypatch) -> None:
    """两线程同时解析同一个新名称：只落一行，且两边拿到同一个 client_id。"""
    name = "并发新当事人甲"
    original_normalize = ClientPartyResolveService._normalize_client_type

    def _slow_normalize(self, client_type: str | None, name: str) -> str:
        # 把「_find 未命中 → 落库」之间的窗口放大，让两线程必然重叠
        time.sleep(0.3)
        return original_normalize(self, client_type, name)

    monkeypatch.setattr(ClientPartyResolveService, "_normalize_client_type", _slow_normalize)

    results: list[int] = []
    errors: list[Exception] = []
    barrier = threading.Barrier(2)

    def _worker() -> None:
        try:
            barrier.wait()
            resolved = ClientPartyResolveService().resolve(name=name, is_our_client=True)
            assert resolved is not None
            results.append(resolved.client_id)
        except Exception as exc:  # 线程内异常带回主线程再断言
            errors.append(exc)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=_worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"并发解析抛异常: {errors[:3]}"
    assert Client.objects.filter(name=name).count() == 1
    assert len(set(results)) == 1
