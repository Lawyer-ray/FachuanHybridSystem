"""全批 0 条入册必须升级为任务级失败（b-0049-f6）：单份失败仍隔离，但下载成功却一条文书都没建
不能让任务空 error_message 停在 SUCCESS。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from apps.automation.services.scraper.scrapers.court_document.base_court_scraper import BaseCourtDocumentScraper
from apps.automation.services.scraper.scrapers.court_document.errors import CourtDocumentDownloadError
from apps.core.exceptions import ValidationException


def _make_scraper(document_service: Any) -> BaseCourtDocumentScraper:
    scraper = BaseCourtDocumentScraper.__new__(BaseCourtDocumentScraper)
    scraper.task = SimpleNamespace(id=42, case=None, case_id=None)
    scraper.debug_info = {}
    scraper._document_service = document_service
    return scraper


def test_all_saves_failed_raises_task_level_signal() -> None:
    """缺必填字段抛 ValidationException → 全批 0 条入册必须抛，而不是只返回 failed 计数。"""
    svc = MagicMock()
    svc.create_document_from_api_data.side_effect = ValidationException("缺少必需字段: c_wsmc")
    scraper = _make_scraper(svc)

    with pytest.raises(CourtDocumentDownloadError) as exc_info:
        scraper._save_documents_batch([({"c_wsmc": "告知书"}, (True, "/x/y.pdf", None))])

    exc = exc_info.value
    assert exc.code == "COURT_DOCUMENT_DB_SAVE_FAILED"
    assert (exc.retriable, exc.degradable) == (True, False), "重跑可能自愈；换浏览器修不好落库失败"
    assert exc.context == {"total": 1, "success": 0, "failed": 1}
