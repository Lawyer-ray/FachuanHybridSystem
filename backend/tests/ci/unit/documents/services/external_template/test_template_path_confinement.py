"""B-INJ-17：ExternalTemplate.file_path 统一过 `to_media_abs` 收敛在 MEDIA_ROOT 内。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from apps.core.exceptions import ValidationException
from apps.documents.services.external_template.analysis_service import AnalysisService


def _service() -> AnalysisService:
    return AnalysisService(
        fingerprint_service=MagicMock(),
        llm_service=MagicMock(),
        placeholder_registry=MagicMock(),
    )


class TestExternalTemplatePathConfinement:
    def test_extract_structure_rejects_traversal(self):
        """file_path 带 `../` 时在打开文件前就被拒绝，不会读到 MEDIA_ROOT 外的文件。"""
        svc = _service()
        tpl = MagicMock()
        tpl.file_path = "../outside.docx"
        with patch("apps.documents.models.external_template.ExternalTemplate") as mock_tpl:
            mock_tpl.objects.get.return_value = tpl
            with pytest.raises(ValidationException) as excinfo:
                svc.extract_structure(1)
        assert getattr(excinfo.value, "code", "") == "FILE_PATH_OUTSIDE_MEDIA_ROOT"

    def test_extract_structure_rejects_absolute_path_outside_media_root(self, tmp_path):
        svc = _service()
        tpl = MagicMock()
        tpl.file_path = str(tmp_path / "outside.docx")
        with patch("apps.documents.models.external_template.ExternalTemplate") as mock_tpl:
            mock_tpl.objects.get.return_value = tpl
            with pytest.raises(ValidationException) as excinfo:
                svc.extract_structure(1)
        assert getattr(excinfo.value, "code", "") == "FILE_PATH_OUTSIDE_MEDIA_ROOT"
