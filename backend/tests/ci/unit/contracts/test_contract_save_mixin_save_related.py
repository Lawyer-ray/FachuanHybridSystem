"""ContractSaveMixin.save_related 同步失败须上抛，由 admin 外层事务整体回滚（回归 b-0098-f4）。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from django.contrib.messages.storage.cookie import CookieStorage
from django.test import RequestFactory

from apps.contracts.admin.mixins.save_mixin import ContractSaveMixin


class _StubModelAdmin:
    def save_related(self, request: Any, form: Any, formsets: Any, change: bool) -> None:
        return None  # 替代 ModelAdmin.save_related，使纯 mixin 可独立调用


class _HarnessAdmin(ContractSaveMixin, _StubModelAdmin):
    pass  # 只测 save_related 失败语义的 admin 组合对象


class _FailingActionService:
    """记录调用后抛 RuntimeError 的 ContractAdminActionService 替身。"""

    def __init__(self) -> None:
        self.synced_contract_ids: list[int] = []

    def sync_case_assignments_from_contract(self, contract_id: int, user: Any | None = None) -> None:
        self.synced_contract_ids.append(contract_id)
        raise RuntimeError("sync case assignments failed")


def test_save_related_reraises_sync_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    service = _FailingActionService()
    monkeypatch.setattr("apps.contracts.admin.mixins.save_mixin._get_contract_admin_action_service", lambda: service)
    request = RequestFactory().post("/admin/contracts/contract/1/change/")
    request.user = SimpleNamespace(is_staff=True, is_superuser=True)
    request._messages = CookieStorage(request)
    form = SimpleNamespace(instance=SimpleNamespace(id=1))
    with pytest.raises(RuntimeError, match="sync case assignments failed"):
        _HarnessAdmin().save_related(request, form, [], change=True)
    assert service.synced_contract_ids == [1]
    assert list(request._messages) == []
