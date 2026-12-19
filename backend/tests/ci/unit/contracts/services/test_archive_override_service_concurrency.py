"""归档占位符覆盖值并发合并回归：两路并发保存，谁的键都不能丢。"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connections

from apps.contracts.models import Contract
from apps.contracts.models.archive_override import ArchivePlaceholderOverride
from apps.contracts.services.archive.override_service import save_override


@pytest.mark.django_db(transaction=True)
def test_concurrent_save_override_keeps_both_keys(monkeypatch) -> None:
    """旧实现无锁读-改-写，后提交者会整列覆盖先提交者的键。"""
    cid = Contract.objects.create(name="并发覆盖合同", case_type="civil").id
    override = ArchivePlaceholderOverride.objects.create(contract_id=cid, template_subtype="case_cover")
    slow_save = ArchivePlaceholderOverride.save

    def _slow_save(self, *args, **kwargs):
        time.sleep(0.3)  # 放大「读到旧 overrides → 整列写回」窗口，让两线程必然重叠
        return slow_save(self, *args, **kwargs)

    monkeypatch.setattr(ArchivePlaceholderOverride, "save", _slow_save)
    barrier = threading.Barrier(2)

    def _worker(key: str) -> None:
        try:
            barrier.wait()
            save_override(cid, "case_cover", {key: "1"})
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(_worker, ("甲方键", "乙方键")))

    override.refresh_from_db()
    assert override.overrides == {"甲方键": "1", "乙方键": "1"}
