"""批量下载文书 ZIP 的资源闸门（b-0039-f8）：超件数 / 超总字节必须拒绝。"""

import asyncio

import pytest

from apps.automation.api import court_sms_api
from apps.automation.services.sms.court_sms_document_reference_service import CourtSMSDocumentReference
from apps.automation.services.sms.court_sms_repository import CourtSMSRepository
from apps.core.exceptions import ValidationException


def _download(tmp_path, monkeypatch, count, size=8):
    files = [tmp_path / f"doc_{i}.pdf" for i in range(count)]
    for fp in files:
        fp.write_bytes(b"%PDF-1.4" + b"x" * size)
    monkeypatch.setattr(CourtSMSRepository, "get_by_id_or_none", lambda self, sms_id: object())
    monkeypatch.setattr(court_sms_api, "_ensure_sms_readable", lambda request, sms: None)
    monkeypatch.setattr(
        "apps.automation.services.sms.court_sms_document_reference_service.CourtSMSDocumentReferenceService.collect",
        lambda self, sms, **kw: [CourtSMSDocumentReference(fp.name, str(fp), "sms_path") for fp in files],
    )
    return asyncio.run(court_sms_api.download_all_documents(object(), 1))


def test_rejects_over_file_count_and_total_bytes_limits(tmp_path, monkeypatch):
    with pytest.raises(ValidationException):
        _download(tmp_path, monkeypatch, getattr(court_sms_api, "COURT_SMS_DOCUMENTS_ZIP_MAX_FILES", 200) + 1)
    monkeypatch.setattr(court_sms_api, "COURT_SMS_DOCUMENTS_ZIP_MAX_TOTAL_BYTES", 1024, raising=False)
    with pytest.raises(ValidationException):
        _download(tmp_path, monkeypatch, 2, size=1024)
    assert _download(tmp_path, monkeypatch, 1).status_code == 200
