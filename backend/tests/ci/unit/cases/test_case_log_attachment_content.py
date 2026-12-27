"""B-INJ-15：日志附件入口复用统一魔数校验（内容与扩展名不符拒绝，认不出仍放行）。"""

from __future__ import annotations

import io

import pytest

from apps.core.exceptions import ValidationException

PNG_HEAD = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
PDF_HEAD = b"%PDF-1.7" + b"\x00" * 16


class _Upload(io.BytesIO):
    def __init__(self, data: bytes, name: str) -> None:
        super().__init__(data)
        self.name = name
        self.size = len(data)


class TestCaseLogAttachmentContentGate:
    def _svc(self):
        from apps.cases.services.log.case_log_attachment_service import CaseLogAttachmentService

        return CaseLogAttachmentService()

    def test_png_named_pdf_is_rejected(self):
        with pytest.raises(ValidationException) as excinfo:
            self._svc()._validate_attachment(_Upload(PNG_HEAD, "fake.pdf"))
        assert getattr(excinfo.value, "code", "") == "CONTENT_EXTENSION_MISMATCH"

    def test_real_pdf_passes(self):
        assert self._svc()._validate_attachment(_Upload(PDF_HEAD, "ok.pdf")) is None

    def test_unrecognized_content_is_allowed(self):
        # 宁放行不误杀：认不出的文件头不拦
        assert self._svc()._validate_attachment(_Upload(b"plain text", "note.pdf")) is None

    def test_unsupported_extension_still_rejected(self):
        with pytest.raises(ValidationException):
            self._svc()._validate_attachment(_Upload(PDF_HEAD, "evil.exe"))


class TestCaseLogAttachmentSizeLimit:
    def test_default_limit_is_bounded(self):
        from apps.cases.utils import CASE_LOG_MAX_FILE_SIZE

        assert CASE_LOG_MAX_FILE_SIZE > 0

    def test_over_limit_rejected(self):
        from apps.cases.utils import validate_case_log_attachment

        ok, err = validate_case_log_attachment("big.pdf", 10 * 1024 * 1024 * 1024)
        assert ok is False and err
