"""075-be-contracts-2 回归：OA 同步日志只记标量 ID/计数，不落合同名与候选案名。"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from apps.contracts.models import ContractOASyncSession, ContractOASyncStatus
from apps.contracts.services.contract.integrations.contract_oa_sync_service import ContractOASyncService
from apps.core.infrastructure.async_context import allow_async_unsafe
from apps.oa_filing.services.oa_data_models import OAListCaseCandidate
from apps.oa_filing.services.oa_firm_registry import DEFAULT_SITE_NAME
from apps.testing.factories import ContractFactory

_LOGGER = "apps.contracts.services.contract.integrations._oa_sync_task_mixin"


def test_search_logs_exclude_keyword_and_case_names(caplog: pytest.LogCaptureFixture) -> None:
    contract_name = "占位合同名称甲"
    candidate_name = "占位案件名称乙"
    script = MagicMock()
    script.search_cases_by_name = AsyncMock(return_value=[])
    script.search_case_candidates_via_case_guid = AsyncMock(
        return_value=[
            OAListCaseCandidate(
                case_no="PLACEHOLDER-CASE-NO-1",
                case_name=candidate_name,
                keyid="key-1",
                detail_url="https://oa.example.com/case/key-1",
            )
        ]
    )
    service = ContractOASyncService()
    with (
        patch.object(service, "_build_name_search_keywords", return_value=[contract_name]),
        caplog.at_level(logging.INFO, logger=_LOGGER),
    ):
        result = asyncio.run(
            service._search_candidates_with_fallback_keywords(
                script=script, contract_id=7, contract_name=contract_name, limit=6
            )
        )
    assert len(result) == 1
    rendered = "\n".join(record.getMessage() for record in caplog.records)
    assert contract_name not in rendered
    for record in caplog.records:
        assert "keyword" not in record.__dict__
        assert "sample_case_names" not in record.__dict__
        assert "contract_name" not in record.__dict__


@pytest.mark.django_db
def test_progress_log_excludes_contract_name(lawyer: Any, caplog: pytest.LogCaptureFixture) -> None:
    contract = ContractFactory(name="占位合同名称丙")
    session = ContractOASyncSession.objects.create(
        status=ContractOASyncStatus.RUNNING, started_by=lawyer, total_count=1
    )
    service = ContractOASyncService()
    credential = MagicMock(site_name=DEFAULT_SITE_NAME, account="acc", password="p")
    script = MagicMock(ensure_name_search_ready=AsyncMock(), close=AsyncMock())
    with (
        patch.object(service, "_update_session"),
        patch.object(service, "_search_candidates_with_fallback_keywords", new=AsyncMock(return_value=[])),
        patch(
            "apps.contracts.services.contract.integrations.contract_oa_sync_service.create_adapter",
            return_value=script,
        ),
        caplog.at_level(logging.INFO, logger=_LOGGER),
    ):
        with allow_async_unsafe():
            asyncio.run(
                service._run_sync_inner(
                    session=session, credential=credential, contracts=[contract], total_count=1, bot=None
                )
            )
    progress = [r for r in caplog.records if r.getMessage() == "contract_oa_sync_progress"]
    assert progress
    for record in progress:
        assert "contract_name" not in record.__dict__
        assert contract.name not in rendered_record(record)


def rendered_record(record: logging.LogRecord) -> str:
    return f"{record.getMessage()} {record.__dict__!r}"
