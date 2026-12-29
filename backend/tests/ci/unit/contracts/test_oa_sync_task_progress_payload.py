"""`_run_sync_inner` 不得每合同整包重写 `result_payload`（finding b-0110-f4：O(N²) 写入放大）。"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from apps.contracts.models import ContractOASyncSession, ContractOASyncStatus
from apps.contracts.services.contract.integrations.contract_oa_sync_service import ContractOASyncService
from apps.core.infrastructure.async_context import allow_async_unsafe
from apps.oa_filing.services.oa_firm_registry import DEFAULT_SITE_NAME
from apps.testing.factories import ContractFactory


@pytest.mark.django_db
def test_progress_updates_do_not_rewrite_result_payload_per_contract(lawyer: Any) -> None:
    contracts = [ContractFactory(name=f"测试合同-{i}") for i in range(8)]
    session = ContractOASyncSession.objects.create(
        status=ContractOASyncStatus.RUNNING, started_by=lawyer, total_count=len(contracts)
    )
    service, cred = ContractOASyncService(), MagicMock(site_name=DEFAULT_SITE_NAME, account="acc", password="p")
    script = MagicMock(ensure_name_search_ready=AsyncMock(), close=AsyncMock())
    with patch.object(service, "_update_session") as update_session:
        with patch.object(service, "_search_candidates_with_fallback_keywords", new=AsyncMock(return_value=[])):
            with patch(
                "apps.contracts.services.contract.integrations.contract_oa_sync_service.create_adapter",
                return_value=script,
            ):
                with allow_async_unsafe():  # 事件循环里 sync ORM 写进度（生产走 allow_async_unsafe=True）
                    final_payload = asyncio.run(
                        service._run_sync_inner(
                            session=session, credential=cred, contracts=contracts, total_count=8, bot=None
                        )
                    )

    writes = [c.kwargs["result_payload"] for c in update_session.call_args_list if "result_payload" in c.kwargs]
    # 哨兵：payload 写入次数与合同数无关（修复前 = 8 次，逐合同整包重写）；开跑快照须带全量缺 OA 清单
    assert [len(write["remaining_contracts"]) for write in writes] == [8]
    assert len(final_payload["items"]) == len(final_payload["remaining_contracts"]) == 8
