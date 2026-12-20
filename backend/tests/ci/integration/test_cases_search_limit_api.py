"""search 端点 limit 上限夹紧回归测试（b-0063-f2）：CASES_MAX_LIMIT 口径此前只作用于 list_cases。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from apps.cases.api import case_api

MAX_LIMIT = case_api.CASES_MAX_LIMIT


async def _search_kwargs(limit: int | None, offset: int = 0) -> dict[str, object]:
    """打桩 facade 调 handler，返回传给 service.search_cases 的实参。"""
    ctx = MagicMock(user=None, org_access=None, perm_open_access=True)
    with (
        patch.object(case_api, "_get_case_query_facade") as facade,
        patch.object(case_api, "extract_request_context", return_value=ctx),
    ):
        facade.return_value.search_cases.return_value = []
        await case_api.search_cases(MagicMock(), q="案件", limit=limit, offset=offset)
        return dict(facade.return_value.search_cases.call_args.kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize("requested,expected", [(100_000, MAX_LIMIT), (MAX_LIMIT + 1, MAX_LIMIT), (None, 10), (0, 1), (-5, 1), (7, 7)])
async def test_search_limit_clamped(requested: int | None, expected: int):
    """超上限夹到 CASES_MAX_LIMIT；None 回落默认 10；<=0 夹到 1；offset 同样夹到 0。"""
    kwargs = await _search_kwargs(requested, offset=-3)
    assert (kwargs["limit"], kwargs["offset"]) == (expected, 0)


@pytest.mark.django_db
def test_search_endpoint_applies_max_limit(authenticated_client, monkeypatch):
    """端点级：上限临时压到 2 时，limit=100000 只能拿回 2 条。"""
    from apps.cases.models import Case
    from apps.contracts.models import Contract

    contract = Contract.objects.create(name="限额回归合同", case_type="civil")
    for idx in range(3):
        Case.objects.create(name=f"限额案件-{idx}", contract=contract, case_type="civil")
    monkeypatch.setattr(case_api, "CASES_MAX_LIMIT", 2)
    resp = authenticated_client.get("/api/v1/cases/cases/search", {"q": "限额案件", "limit": 100000})
    assert resp.status_code == 200
    assert len(resp.json()) == 2
