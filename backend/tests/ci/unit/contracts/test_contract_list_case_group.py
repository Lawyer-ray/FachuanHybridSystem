"""合同列表 case_group（诉讼 / 非诉）分组筛选与按组分面计数的单元测试。

口径来源：`backend/apps/core/models/enums.py` 的 `LITIGATION_CASE_TYPES` /
`NON_LITIGATION_CASE_TYPES`（与前端 `frontend/src/lib/case-type.ts` 同口径）。
覆盖：

- 列表只返回所选分组的 case_type；
- 分组 + case_type 同时传入时取交集；
- facets 的 status_counts / cat_counts / fee_counts 都按组口径统计；
- facets 缓存键纳入 case_group，同权限 scope 下不同分组计数互不串。
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.contracts.models import ContractStatus, FeeMode
from apps.contracts.services.contract.query import service as contract_query_service_module
from apps.contracts.services.contract.query.service import ContractQueryService
from apps.core.models.enums import (
    CASE_TYPE_GROUPS,
    LITIGATION_CASE_TYPES,
    NON_LITIGATION_CASE_TYPES,
    CaseType,
    case_types_for_group,
)
from apps.testing.factories import ContractFactory


@pytest.fixture(autouse=True)
def _enable_facets_cache(settings: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """开启 facets 缓存路径（绕过 pytest 旁路）并隔离 locmem，不触碰开发机 Redis。"""
    settings.CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "contract-list-case-group-tests",
        }
    }
    monkeypatch.setattr(contract_query_service_module, "_in_pytest", lambda: False)
    cache.clear()
    yield
    cache.clear()


def _delta(after: dict[str, int], before: dict[str, int], key: str) -> int:
    return after.get(key, 0) - before.get(key, 0)


def _cat_map(facets: dict[str, Any]) -> dict[str, int]:
    return {row["value"]: row["n"] for row in facets["cat_counts"]}


def _fee_map(facets: dict[str, Any]) -> dict[str, int]:
    return {row["value"]: row["n"] for row in facets["fee_counts"]}


class TestCaseGroupConstants:
    """分组常量单一来源：覆盖全部 CaseType、两组互斥，与前端 case-type.ts 同口径。"""

    def test_groups_cover_all_case_types_disjointly(self) -> None:
        litigation = set(case_types_for_group("litigation"))
        nonlitigation = set(case_types_for_group("nonlitigation"))

        assert litigation == {"civil", "criminal", "administrative", "labor", "intl"}
        assert nonlitigation == {"special", "advisor"}
        assert litigation.isdisjoint(nonlitigation)
        assert litigation | nonlitigation == {ct.value for ct in CaseType}
        assert set(LITIGATION_CASE_TYPES) == litigation
        assert set(NON_LITIGATION_CASE_TYPES) == nonlitigation
        assert set(CASE_TYPE_GROUPS) == {"litigation", "nonlitigation"}

    def test_unknown_group_raises_value_error(self) -> None:
        with pytest.raises(ValueError):
            case_types_for_group("bogus")


@pytest.mark.django_db
class TestContractListCaseGroupFilter:
    """list_contracts_page 的 case_group 筛选。"""

    def _service(self) -> ContractQueryService:
        return ContractQueryService()

    def test_litigation_group_returns_only_litigation_case_types(self) -> None:
        tag = uuid.uuid4().hex[:8]
        lit_contracts = [
            ContractFactory(name=f"case-group-{tag}-lit-{ct}", case_type=ct) for ct in LITIGATION_CASE_TYPES
        ]
        nonlit_ids = {
            ContractFactory(name=f"case-group-{tag}-nonlit-{ct}", case_type=ct).id
            for ct in NON_LITIGATION_CASE_TYPES
        }

        data = self._service().list_contracts_page(
            page=1,
            page_size=500,
            case_group="litigation",
            search=f"case-group-{tag}-",
            include_facets=False,
            perm_open_access=True,
        )

        items = list(data["items"])
        ids = {c.id for c in items}
        assert ids == {c.id for c in lit_contracts}
        assert data["total"] == len(LITIGATION_CASE_TYPES)
        assert {c.case_type for c in items} == set(LITIGATION_CASE_TYPES)
        assert ids.isdisjoint(nonlit_ids)

    def test_nonlitigation_group_returns_only_special_and_advisor(self) -> None:
        tag = uuid.uuid4().hex[:8]
        nonlit_contracts = [
            ContractFactory(name=f"case-group-{tag}-nonlit-{ct}", case_type=ct)
            for ct in NON_LITIGATION_CASE_TYPES
        ]
        lit_ids = {ContractFactory(name=f"case-group-{tag}-lit-{ct}", case_type=ct).id for ct in LITIGATION_CASE_TYPES}

        data = self._service().list_contracts_page(
            page=1,
            page_size=500,
            case_group="nonlitigation",
            search=f"case-group-{tag}-",
            include_facets=False,
            perm_open_access=True,
        )

        items = list(data["items"])
        ids = {c.id for c in items}
        assert ids == {c.id for c in nonlit_contracts}
        assert data["total"] == len(NON_LITIGATION_CASE_TYPES)
        assert {c.case_type for c in items} == {"special", "advisor"}
        assert ids.isdisjoint(lit_ids)

    def test_case_group_intersects_with_case_type(self) -> None:
        tag = uuid.uuid4().hex[:8]
        advisor = ContractFactory(name=f"case-group-{tag}-advisor", case_type=CaseType.ADVISOR)
        ContractFactory(name=f"case-group-{tag}-special", case_type=CaseType.SPECIAL)
        ContractFactory(name=f"case-group-{tag}-civil", case_type=CaseType.CIVIL)
        svc = self._service()

        data = svc.list_contracts_page(
            page=1,
            page_size=500,
            case_group="nonlitigation",
            case_type=CaseType.ADVISOR,
            search=f"case-group-{tag}-",
            include_facets=False,
            perm_open_access=True,
        )
        assert data["total"] == 1
        assert [c.id for c in data["items"]] == [advisor.id]

        # 组与类目互斥（litigation + advisor）→ 交集为空
        empty = svc.list_contracts_page(
            page=1,
            page_size=500,
            case_group="litigation",
            case_type=CaseType.ADVISOR,
            search=f"case-group-{tag}-",
            include_facets=False,
            perm_open_access=True,
        )
        assert empty["total"] == 0
        assert list(empty["items"]) == []


@pytest.mark.django_db
class TestContractFacetsCaseGroup:
    """contract_facets 的按组分面计数。"""

    def _service(self) -> ContractQueryService:
        return ContractQueryService()

    def test_facets_count_only_current_group(self) -> None:
        svc = self._service()
        base_lit = svc.contract_facets(perm_open_access=True, case_group="litigation")
        base_non = svc.contract_facets(perm_open_access=True, case_group="nonlitigation")
        base_lit_status = dict(base_lit["status_counts"])
        base_non_status = dict(base_non["status_counts"])
        base_lit_cat = _cat_map(base_lit)
        base_non_cat = _cat_map(base_non)
        base_lit_fee = _fee_map(base_lit)
        base_non_fee = _fee_map(base_non)

        tag = uuid.uuid4().hex[:8]
        lit_specs = [
            (CaseType.CIVIL, ContractStatus.ACTIVE, FeeMode.FIXED),
            (CaseType.CRIMINAL, ContractStatus.ACTIVE, FeeMode.FULL_RISK),
            (CaseType.ADMINISTRATIVE, ContractStatus.UNSIGNED, FeeMode.FIXED),
            (CaseType.LABOR, ContractStatus.ARCHIVED, FeeMode.SEMI_RISK),
            (CaseType.INTL, ContractStatus.ACTIVE, FeeMode.CUSTOM),
        ]
        nonlit_specs = [
            (CaseType.SPECIAL, ContractStatus.ARCHIVED, FeeMode.FIXED),
            (CaseType.ADVISOR, ContractStatus.UNSIGNED, FeeMode.CUSTOM),
        ]
        for index, (case_type, status, fee_mode) in enumerate(lit_specs):
            ContractFactory(
                name=f"facets-group-{tag}-lit-{index}",
                case_type=case_type,
                status=status,
                fee_mode=fee_mode,
            )
        for index, (case_type, status, fee_mode) in enumerate(nonlit_specs):
            ContractFactory(
                name=f"facets-group-{tag}-nonlit-{index}",
                case_type=case_type,
                status=status,
                fee_mode=fee_mode,
            )

        lit = svc.contract_facets(perm_open_access=True, case_group="litigation")
        non = svc.contract_facets(perm_open_access=True, case_group="nonlitigation")

        lit_status = lit["status_counts"]
        non_status = non["status_counts"]
        # status_counts 只数本组：诉讼组 3 在办 / 1 未签约 / 1 已归档；非诉组 1 已归档 / 1 未签约，无在办
        assert _delta(lit_status, base_lit_status, ContractStatus.ACTIVE) == 3
        assert _delta(lit_status, base_lit_status, ContractStatus.UNSIGNED) == 1
        assert _delta(lit_status, base_lit_status, ContractStatus.ARCHIVED) == 1
        assert _delta(non_status, base_non_status, ContractStatus.ACTIVE) == 0
        assert _delta(non_status, base_non_status, ContractStatus.UNSIGNED) == 1
        assert _delta(non_status, base_non_status, ContractStatus.ARCHIVED) == 1

        lit_cat = _cat_map(lit)
        non_cat = _cat_map(non)
        # cat_counts 只含本组类目
        assert set(lit_cat) <= set(LITIGATION_CASE_TYPES)
        assert set(non_cat) <= set(NON_LITIGATION_CASE_TYPES)
        for ct in LITIGATION_CASE_TYPES:
            assert _delta(lit_cat, base_lit_cat, ct) == 1
        for ct in NON_LITIGATION_CASE_TYPES:
            assert _delta(non_cat, base_non_cat, ct) == 1

        # fee_counts 同样按组口径统计
        assert _delta(_fee_map(lit), base_lit_fee, FeeMode.FIXED) == 2
        assert _delta(_fee_map(lit), base_lit_fee, FeeMode.FULL_RISK) == 1
        assert _delta(_fee_map(lit), base_lit_fee, FeeMode.SEMI_RISK) == 1
        assert _delta(_fee_map(lit), base_lit_fee, FeeMode.CUSTOM) == 1
        assert _delta(_fee_map(non), base_non_fee, FeeMode.FIXED) == 1
        assert _delta(_fee_map(non), base_non_fee, FeeMode.CUSTOM) == 1
        assert _delta(_fee_map(non), base_non_fee, FeeMode.FULL_RISK) == 0
        assert _delta(_fee_map(non), base_non_fee, FeeMode.SEMI_RISK) == 0

    def test_facets_cache_isolated_by_case_group(self) -> None:
        svc = self._service()
        base_lit = svc.contract_facets(perm_open_access=True, case_group="litigation")
        base_non = svc.contract_facets(perm_open_access=True, case_group="nonlitigation")
        base_lit_unsigned = base_lit["status_counts"].get(ContractStatus.UNSIGNED, 0)
        base_non_archived = base_non["status_counts"].get(ContractStatus.ARCHIVED, 0)

        tag = uuid.uuid4().hex[:8]
        ContractFactory(
            name=f"facets-cache-{tag}-lit",
            case_type=CaseType.CIVIL,
            status=ContractStatus.UNSIGNED,
        )
        ContractFactory(
            name=f"facets-cache-{tag}-nonlit",
            case_type=CaseType.ADVISOR,
            status=ContractStatus.ARCHIVED,
        )

        # 同权限 scope 下先查 litigation：必须真正查库（缓存版本已被写入失效）
        with CaptureQueriesContext(connection) as lit_ctx:
            lit_first = svc.contract_facets(perm_open_access=True, case_group="litigation")
        assert len(lit_ctx.captured_queries) == 3
        # 再查 nonlitigation：缓存键必须不同，否则会 0 条 SQL 命中诉讼组计数
        with CaptureQueriesContext(connection) as non_ctx:
            non_first = svc.contract_facets(perm_open_access=True, case_group="nonlitigation")
        assert len(non_ctx.captured_queries) == 3

        assert lit_first["status_counts"].get(ContractStatus.UNSIGNED, 0) == base_lit_unsigned + 1
        assert non_first["status_counts"].get(ContractStatus.ARCHIVED, 0) == base_non_archived + 1
        assert CaseType.ADVISOR not in _cat_map(lit_first)
        assert CaseType.CIVIL not in _cat_map(non_first)

        # 各自二次查询走自己的缓存，且互不覆盖
        with CaptureQueriesContext(connection) as lit_second_ctx:
            lit_second = svc.contract_facets(perm_open_access=True, case_group="litigation")
        with CaptureQueriesContext(connection) as non_second_ctx:
            non_second = svc.contract_facets(perm_open_access=True, case_group="nonlitigation")
        assert lit_second_ctx.captured_queries == []
        assert non_second_ctx.captured_queries == []
        assert lit_second == lit_first
        assert non_second == non_first
        assert lit_second != non_second


@pytest.mark.django_db
class TestListContractsEndpointCaseGroup:
    """API 端点 case_group 参数接线与 Ninja 校验（非法值 422）。"""

    def test_endpoint_passes_case_group_and_rejects_invalid_value(self, authenticated_client: Any) -> None:
        tag = uuid.uuid4().hex[:8]
        civil = ContractFactory(name=f"endpoint-case-group-{tag}-civil", case_type=CaseType.CIVIL)
        ContractFactory(name=f"endpoint-case-group-{tag}-advisor", case_type=CaseType.ADVISOR)

        resp = authenticated_client.get(
            "/api/v1/contracts/contracts",
            {
                "case_group": "nonlitigation",
                "search": f"endpoint-case-group-{tag}-",
                "include_facets": "false",
            },
        )
        assert resp.status_code == 200, resp.content.decode("utf-8", errors="ignore")
        data = resp.json()
        assert data["total"] == 1
        assert [item["case_type"] for item in data["items"]] == [CaseType.ADVISOR]
        assert civil.id not in [item["id"] for item in data["items"]]

        bad = authenticated_client.get(
            "/api/v1/contracts/contracts",
            {"case_group": "bogus"},
        )
        assert bad.status_code == 422, bad.content.decode("utf-8", errors="ignore")
