"""contract facets 缓存单元测试（ContractQueryService.contract_facets）。

facets 是 3 次全表 GROUP BY（status / case_type / fee_mode）；全库口径、与页码/筛选
无关，按权限 scope 缓存 300s，合同写入通过版本号 ``contracts:facets:ver`` 整体失效。
pytest 下服务默认绕过缓存防用例串数，本文件统一 monkeypatch ``_in_pytest`` 为 False
并换成本进程 locmem 缓存来覆盖缓存路径。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.contracts.models import ContractAssignment, ContractStatus, FeeMode
from apps.contracts.services.contract.query import service as contract_query_service_module
from apps.contracts.services.contract.query.service import ContractQueryService
from apps.core.models.enums import CaseType
from apps.testing.factories import ContractFactory, LawyerFactory


class _BrokenCache:
    """模拟 Redis 不可用：所有缓存操作都抛 OSError（CACHE_ERRORS 成员）。"""

    def get(self, *args: Any, **kwargs: Any) -> Any:
        raise OSError("cache down")

    def set(self, *args: Any, **kwargs: Any) -> None:
        raise OSError("cache down")

    def add(self, *args: Any, **kwargs: Any) -> bool:
        raise OSError("cache down")

    def incr(self, *args: Any, **kwargs: Any) -> int:
        raise OSError("cache down")


@pytest.fixture(autouse=True)
def _enable_facets_cache(settings: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """开启 facets 缓存路径（绕过 pytest 旁路）并隔离 locmem，不触碰开发机 Redis。"""
    settings.CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "contract-facets-cache-tests",
        }
    }
    monkeypatch.setattr(contract_query_service_module, "_in_pytest", lambda: False)
    cache.clear()
    yield
    cache.clear()


@pytest.mark.django_db
class TestContractFacetsCache:
    def _service(self) -> ContractQueryService:
        return ContractQueryService()

    def test_facets_cached_second_call_hits_cache(self) -> None:
        ContractFactory(
            name="facets-cache-seed",
            status=ContractStatus.UNSIGNED,
            case_type=CaseType.LABOR,
            fee_mode=FeeMode.FULL_RISK,
        )
        svc = self._service()

        with CaptureQueriesContext(connection) as first_ctx:
            first = svc.contract_facets(perm_open_access=True)
        assert len(first_ctx.captured_queries) == 3
        assert first["status_counts"].get(ContractStatus.UNSIGNED, 0) >= 1

        with CaptureQueriesContext(connection) as second_ctx:
            second = svc.contract_facets(perm_open_access=True)
        assert second_ctx.captured_queries == []
        assert second == first

    def test_facets_scope_isolated(self) -> None:
        lawyer_a = LawyerFactory()
        lawyer_b = LawyerFactory()
        for i in range(2):
            contract = ContractFactory(name=f"facets-scope-a-{i}", status=ContractStatus.UNSIGNED)
            ContractAssignment.objects.create(contract=contract, lawyer=lawyer_a)
        contract_b = ContractFactory(name="facets-scope-b-0", status=ContractStatus.ARCHIVED)
        ContractAssignment.objects.create(contract=contract_b, lawyer=lawyer_b)

        svc = self._service()
        facets_a = svc.contract_facets(user=lawyer_a, org_access=None)
        facets_b = svc.contract_facets(user=lawyer_b, org_access=None)
        facets_all = svc.contract_facets(perm_open_access=True)

        # 不同用户各自只看到自己名下的合同（缓存键漏 scope 时 B 会读到 A 的 2 份）
        assert facets_a["status_counts"] == {"unsigned": 2}
        assert facets_b["status_counts"] == {"archived": 1}
        assert facets_all["status_counts"].get(ContractStatus.UNSIGNED, 0) >= 2
        assert facets_all["status_counts"].get(ContractStatus.ARCHIVED, 0) >= 1

        # 同一用户但 org_access 多授权了 B：必须换一份缓存，合计 3 份
        facets_a_org_b = svc.contract_facets(user=lawyer_a, org_access={"lawyers": {lawyer_b.id}})
        assert facets_a_org_b["status_counts"] == {"unsigned": 2, "archived": 1}
        assert facets_a_org_b != facets_a

    def test_facets_invalidated_after_contract_write(self) -> None:
        svc = self._service()
        baseline = svc.contract_facets(perm_open_access=True)
        base_unsigned = baseline["status_counts"].get(ContractStatus.UNSIGNED, 0)
        base_archived = baseline["status_counts"].get(ContractStatus.ARCHIVED, 0)

        contract = ContractFactory(name="facets-invalidate-1", status=ContractStatus.UNSIGNED)
        after_create = svc.contract_facets(perm_open_access=True)
        assert after_create["status_counts"].get(ContractStatus.UNSIGNED, 0) == base_unsigned + 1

        contract.status = ContractStatus.ARCHIVED
        contract.save()
        after_update = svc.contract_facets(perm_open_access=True)
        assert after_update["status_counts"].get(ContractStatus.UNSIGNED, 0) == base_unsigned
        assert after_update["status_counts"].get(ContractStatus.ARCHIVED, 0) == base_archived + 1

        contract.delete()
        after_delete = svc.contract_facets(perm_open_access=True)
        assert after_delete["status_counts"].get(ContractStatus.UNSIGNED, 0) == base_unsigned
        assert after_delete["status_counts"].get(ContractStatus.ARCHIVED, 0) == base_archived

    def test_include_facets_false_keeps_empty_facets(self) -> None:
        ContractFactory(name="facets-disabled-seed", status=ContractStatus.UNSIGNED)
        svc = self._service()
        data = svc.list_contracts_page(page=1, page_size=10, include_facets=False, perm_open_access=True)
        assert data["status_counts"] == {}
        assert data["cat_counts"] == []
        assert data["fee_counts"] == []

        # include_facets=False 不写 facets 缓存：下一次真算 facets 仍要跑 3 条 GROUP BY
        with CaptureQueriesContext(connection) as ctx:
            svc.contract_facets(perm_open_access=True)
        assert len(ctx.captured_queries) == 3

    def test_facets_falls_back_to_db_when_cache_unavailable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        ContractFactory(name="facets-cache-down", status=ContractStatus.UNSIGNED)
        monkeypatch.setattr(contract_query_service_module, "cache", _BrokenCache())

        facets = self._service().contract_facets(perm_open_access=True)

        assert facets["status_counts"].get(ContractStatus.UNSIGNED, 0) >= 1

    def test_invalidate_tolerates_cache_backend_failure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(contract_query_service_module, "cache", _BrokenCache())
        # 写侧失效失败不得抛异常：读侧 TTL（300s）兜底
        result = contract_query_service_module.invalidate_contract_facets_cache()
        assert result is None
