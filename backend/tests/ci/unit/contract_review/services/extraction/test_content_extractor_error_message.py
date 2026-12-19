"""Tests for content_extractor 提取失败文案不泄漏服务端绝对路径（b-0091-f3）."""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.contract_review.services.exceptions import ExtractionError
from apps.contract_review.services.extraction.content_extractor import ContentExtractor


class TestExtractionErrorMessageNoServerPath:
    def test_non_zip_docx_error_message_hides_absolute_path(self, tmp_path: Path) -> None:
        """内容不是合法 zip 的 .docx：python-docx 的异常文本内嵌绝对路径，不能透出。"""
        bad_docx = tmp_path / "upload.docx"
        bad_docx.write_bytes(b"this is not a zip package")

        with pytest.raises(ExtractionError) as exc_info:
            ContentExtractor().extract_with_mapping(bad_docx)

        message = str(exc_info.value)
        assert str(tmp_path) not in message
        assert "/" not in message
        assert "\\" not in message

    def test_missing_file_error_message_hides_absolute_path(self, tmp_path: Path) -> None:
        """文件不存在时同样不得把 MEDIA_ROOT 绝对路径拼进文案。"""
        missing = tmp_path / "uploads" / "missing.docx"

        with pytest.raises(ExtractionError) as exc_info:
            ContentExtractor().extract_with_mapping(missing)

        message = str(exc_info.value)
        assert str(tmp_path) not in message
        assert "/" not in message
        assert "\\" not in message
