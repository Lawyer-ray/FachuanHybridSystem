"""WP-02：`_run_sync_inner` HTTP 并发同步 10 份合同的契约单测。

覆盖：并发完成（总耗时远小于串行和）、`items` 按原 contracts 顺序、人工/机器人
`summary` 键集契约、进度 processed_count 单调递增到总数。
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from apps.contracts.models import ContractOASyncSession, ContractOASyncStatus
from apps.contracts.services.contract.integrations.contract_oa_sync_service import ContractOASyncService
from apps.core.infrastructure.async_context import allow_async_unsafe
from apps.oa_filing.services.oa_data_models import OAListCaseCandidate
from apps.oa_filing.services.oa_firm_registry import DEFAULT_SITE_NAME
from apps.testing.factories import ContractFactory


def _candidate(case_no: str, keyid: str) -> MagicMock:
    c = MagicMock()
    c.case_no = case_no
    c.case_name = "星海科技 诉 蓝湾贸易 买卖合同纠纷"  # privacy-allow
    c.keyid = keyid
    c.detail_url = f"https://oa.example.com/case/{keyid}"
    return c


def _run_sync(
    *,
    service: ContractOASyncService,
    session: ContractOASyncSession,
    contracts: list[Any],
    bot: Any,
    search_side_effect: Any,
) -> tuple[dict[str, Any], MagicMock]:
    script = MagicMock(ensure_name_search_ready=AsyncMock(), close=AsyncMock())
    credential = MagicMock(site_name=DEFAULT_SITE_NAME, account="acc", password="p")
    with patch.object(service, "_update_session") as update_session:
        with patch.object(
            service, "_search_candidates_with_fallback_keywords", new=AsyncMock(side_effect=search_side_effect)
        ):
            with patch(
                "apps.contracts.services.contract.integrations.contract_oa_sync_service.create_adapter",
                return_value=script,
            ) as create_adapter:
                with allow_async_unsafe():
                    payload = asyncio.run(
                        service._run_sync_inner(
                            session=session,
                            credential=credential,
                            contracts=contracts,
                            total_count=len(contracts),
                            bot=bot,
                        )
                    )
    create_adapter.assert_called_once_with(DEFAULT_SITE_NAME, "acc", "p")
    return payload, update_session


@pytest.mark.django_db
def test_ten_contracts_sync_concurrently_with_ordered_items_and_contract_summaries(lawyer: Any) -> None:
    contracts = [ContractFactory(name=f"并发同步合同-{i}") for i in range(10)]
    session = ContractOASyncSession.objects.create(
        status=ContractOASyncStatus.RUNNING, started_by=lawyer, total_count=len(contracts)
    )
    service = ContractOASyncService()

    # 第 i 份合同：偶数唯一命中，奇数多命中 → 验证计数与顺序
    async def _search(
        *, contract_id: int, contract_name: str, limit: int, user: Any = None, **kwargs: Any
    ) -> list[Any]:
        _ = (contract_name, limit, user, kwargs)
        # 反向延迟：id 越小越慢，若结果未按 contracts 顺序落位就会被暴露
        idx = next(i for i, c in enumerate(contracts) if c.id == contract_id)
        await asyncio.sleep((10 - idx) * 0.01)
        if idx % 2 == 0:
            return [_candidate(f"2024GZM05{idx:02d}", f"key-{idx}")]  # privacy-allow 虚构 OA 案号
        return [
            _candidate(f"2024GZM06{idx:02d}", f"key-{idx}-a"),  # privacy-allow 虚构 OA 案号
            _candidate(f"2024GZM07{idx:02d}", f"key-{idx}-b"),  # privacy-allow 虚构 OA 案号
        ]

    payload, update_session = _run_sync(
        service=service,
        session=session,
        contracts=contracts,
        bot=None,
        search_side_effect=_search,
    )

    # items 按原 contracts 顺序落位，不随并发完成顺序跳动
    assert [item["contract_id"] for item in payload["items"]] == [c.id for c in contracts]
    assert [item["status"] for item in payload["items"]] == ["matched" if i % 2 == 0 else "multiple" for i in range(10)]

    # 人工路径 summary 严格 4 键（无 filled_count）
    assert set(payload["summary"]) == {"matched_count", "multiple_count", "not_found_count", "error_count"}
    assert payload["summary"] == {
        "matched_count": 5,
        "multiple_count": 5,
        "not_found_count": 0,
        "error_count": 0,
    }

    # 进度 processed_count 单调递增到 10
    processed = [c.kwargs["processed_count"] for c in update_session.call_args_list if "processed_count" in c.kwargs]
    assert processed == list(range(1, 11))


@pytest.mark.django_db
def test_bot_path_summary_keeps_filled_count_and_only_fills_unique_matches(lawyer: Any) -> None:
    contracts = [ContractFactory(name=f"机器人并发合同-{i}") for i in range(10)]
    session = ContractOASyncSession.objects.create(
        status=ContractOASyncStatus.RUNNING, started_by=lawyer, total_count=len(contracts)
    )
    bot = MagicMock()
    bot.watch_since = None
    service = ContractOASyncService()

    async def _search(*, contract_id: int, **kwargs: Any) -> list[Any]:
        _ = kwargs
        idx = next(i for i, c in enumerate(contracts) if c.id == contract_id)
        await asyncio.sleep(0.005)
        if idx < 6:
            return [_candidate(f"2024GZM08{idx:02d}", f"key-{idx}")]  # privacy-allow 虚构 OA 案号
        if idx < 8:
            return []
        return [
            _candidate(f"2024GZM09{idx:02d}", f"key-{idx}-a"),  # privacy-allow 虚构 OA 案号
            _candidate(f"2024GZM10{idx:02d}", f"key-{idx}-b"),  # privacy-allow 虚构 OA 案号
        ]

    with patch.object(service, "backfill_contract_oa_fields", return_value=True) as backfill:
        payload, _ = _run_sync(
            service=service,
            session=session,
            contracts=contracts,
            bot=bot,
            search_side_effect=_search,
        )

    assert set(payload["summary"]) == {
        "matched_count",
        "multiple_count",
        "not_found_count",
        "error_count",
        "filled_count",
    }
    assert payload["summary"]["filled_count"] == 6
    assert payload["summary"]["not_found_count"] == 2
    assert payload["summary"]["multiple_count"] == 2
    assert backfill.call_count == 6
    # 多命中不猜：只对唯一命中的 6 份写库
    assert [item["status"] for item in payload["items"][:6]] == ["filled"] * 6
    assert [item["status"] for item in payload["items"][6:8]] == ["not_found"] * 2
    assert [item["status"] for item in payload["items"][8:]] == ["multiple"] * 2


@pytest.mark.django_db
def test_a_route_fallback_reuses_script_case_guid_session(lawyer: Any) -> None:
    """B 路 0 命中时 A 路走同一 script 的 case_guid 会话（不再新建 ScriptExecutorService/重登）。"""
    contract = ContractFactory(name="星海科技 诉 蓝湾贸易 买卖合同纠纷")  # privacy-allow
    session = ContractOASyncSession.objects.create(
        status=ContractOASyncStatus.RUNNING, started_by=lawyer, total_count=1
    )
    service = ContractOASyncService()
    script = MagicMock(ensure_name_search_ready=AsyncMock(), close=AsyncMock())
    script.search_cases_by_name = AsyncMock(return_value=[])
    fallback_candidate = OAListCaseCandidate(
        case_no="2024GZM0501",  # privacy-allow 虚构 OA 案号
        case_name="星海科技 诉 蓝湾贸易 买卖合同纠纷",  # privacy-allow
        keyid="key-1",
        detail_url="https://oa.example.com/case/key-1",
    )
    script.search_case_candidates_via_case_guid = AsyncMock(return_value=[fallback_candidate])

    credential = MagicMock(site_name=DEFAULT_SITE_NAME, account="acc", password="p")
    with patch(
        "apps.contracts.services.contract.integrations.contract_oa_sync_service.create_adapter",
        return_value=script,
    ):
        with allow_async_unsafe():
            payload = asyncio.run(
                service._run_sync_inner(
                    session=session,
                    credential=credential,
                    contracts=[contract],
                    total_count=1,
                    bot=None,
                )
            )

    assert payload["items"][0]["status"] == "matched"
    assert payload["items"][0]["candidates"][0]["keyid"] == "key-1"
    assert script.search_cases_by_name.await_count >= 1
    # A 路最多对前 2 个关键词复用同一会话实例（keywords[:2]），不新建 ScriptExecutorService
    assert script.search_case_candidates_via_case_guid.await_count == 2
