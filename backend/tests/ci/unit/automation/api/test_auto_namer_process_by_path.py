"""auto_namer /process-by-path 返回 dict llm_response 的回归测试。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, override_settings

from apps.automation.api.auto_namer_api import auto_namer_process_by_path
from apps.automation.schemas import AutoToolProcessIn


def test_process_by_path_returns_filename_dict(tmp_path) -> None:
    target = tmp_path / "sample.pdf"
    target.write_bytes(b"%PDF-1.4")
    request = RequestFactory().post("/api/v1/automation/auto-namer/process-by-path")
    request.user = SimpleNamespace(is_admin=True, is_authenticated=True, is_superuser=False, id=1)
    service = MagicMock()
    service.generate_filename.return_value = "借款合同.pdf"
    extraction = SimpleNamespace(text="合同正文内容")

    with (
        override_settings(MEDIA_ROOT=str(tmp_path)),
        patch("apps.automation.services.document.document_processing.extract_document_content", return_value=extraction),
        patch("apps.automation.api.auto_namer_api._get_auto_namer_service", return_value=service),
    ):
        out = asyncio.run(
            auto_namer_process_by_path(request, AutoToolProcessIn(file_path=str(target), prompt="命名"))
        )

    assert out.text == "合同正文内容"
    assert out.llm_response == {"filename": "借款合同.pdf"}
    assert out.error is None
