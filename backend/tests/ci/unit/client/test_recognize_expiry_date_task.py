"""recognize_expiry_date_task 到期日合理性闸门测试。

识别结果无法保证准确，写库前须把荒谬日期挡在门外，否则会永久污染 ClientIdentityDoc.expiry_date 与到期预警。
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from apps.client import tasks


def _run_task(tmp_path: Path, extracted_data: dict[str, Any]) -> tuple[dict[str, Any], MagicMock]:
    media = tmp_path / "id_card.jpg"
    media.write_bytes(b"fake")
    doc = MagicMock(file_path="client_docs/id_card.jpg", doc_type="id_card")
    extractor = MagicMock()
    extractor.extract.return_value = MagicMock(extracted_data=extracted_data)
    doc_service = MagicMock()
    doc_service.get_identity_doc.return_value = doc
    with (
        patch.object(tasks, "to_media_abs", return_value=media),
        patch.object(tasks, "IdentityExtractionService", return_value=extractor),
        patch.object(tasks, "_resolve_expiry_model", return_value=""),
        patch("apps.client.services.client_identity_doc_service.ClientIdentityDocService", return_value=doc_service),
    ):
        return tasks.recognize_expiry_date_task(doc_id=1), doc_service


def test_implausible_expiry_dates_not_persisted(tmp_path: Path) -> None:
    """早于下限（1900-01-01）与晚于上限（2101 年）的识别结果一律不落库。"""
    for expiry_str in ("1900-01-01", "2101-01-01"):
        result, doc_service = _run_task(tmp_path, {"expiry_date": expiry_str})
        assert result["status"] == "implausible"
        doc_service.update_expiry_date.assert_not_called()


def test_long_term_and_normal_dates_persisted(tmp_path: Path) -> None:
    """「长期有效」被归一成 2099-12-31，与普通到期日一样必须仍能落库。"""
    for expiry_str, expected in (("2099-12-31", date(2099, 12, 31)), ("2030-12-31", date(2030, 12, 31))):
        result, doc_service = _run_task(tmp_path, {"expiry_date": expiry_str})
        assert result["status"] == "success"
        doc_service.update_expiry_date.assert_called_once_with(1, expected)
