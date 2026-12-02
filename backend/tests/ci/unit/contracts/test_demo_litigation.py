"""诉讼线演示服务与接口单测（数据库后缀硬门禁 + 证据/分段数据自洽）。"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from ninja.errors import HttpError

from apps.contracts.management.commands.seed_demo_litigation import (
    EVIDENCE_SEEDS,
    SCAN_PAGE_COUNT,
    SCAN_SEGMENT_SPECS,
    TARGET_AMOUNT,
)
from apps.contracts.services.demo_litigation_service import DemoLitigationService


def test_demo_service_rejects_non_demo_database() -> None:
    service = DemoLitigationService()
    with patch.dict("django.db.connection.settings_dict", {"NAME": "fachuan_dev"}):
        with pytest.raises(HttpError) as exc_info:
            service.ensure_demo_db()
    assert exc_info.value.status_code == 403
    with patch.dict("django.db.connection.settings_dict", {"NAME": "fachuan_dev"}):
        with pytest.raises(HttpError) as login_exc:
            service.issue_demo_tokens()
    assert login_exc.value.status_code == 403


def test_demo_service_allows_demo_database() -> None:
    service = DemoLitigationService()
    with patch.dict("django.db.connection.settings_dict", {"NAME": "fachuan_demo"}):
        assert service.ensure_demo_db() == "fachuan_demo"


def test_seed_constants_self_consistent() -> None:
    assert str(TARGET_AMOUNT) == "374928.87"
    assert sum(end - start + 1 for start, end, _ in SCAN_SEGMENT_SPECS) == SCAN_PAGE_COUNT
    assert sum(seed.page_end - seed.page_start + 1 for seed in EVIDENCE_SEEDS) == SCAN_PAGE_COUNT
    assert len(EVIDENCE_SEEDS) == 14
    assert len(SCAN_SEGMENT_SPECS) == 33
