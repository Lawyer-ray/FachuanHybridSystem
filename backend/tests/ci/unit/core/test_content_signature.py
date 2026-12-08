"""上传内容与扩展名相符性：不信任声明值，只信文件头。

原校验链是「扩展名 + 客户端声明的 Content-Type + mimetypes 推测」——三样全是
**声明值互比**，一次没读文件头。把任意内容改名成 `.pdf` 就能进库，再交给
PyMuPDF / Pillow / python-docx 解析。

这一层只解决**正确性**（别让 .zip 冒充 .pdf 把解析器喂崩），**不防病毒**：
真正的木马在文件头层面与正常文件无法区分，恶意 PDF 本身就是合法 PDF。
"""

from __future__ import annotations

import io
from unittest.mock import patch

import pytest

from apps.core.filesystem.content_signature import (
    check_content_matches_extension,
    expected_family,
    extension_of,
    sniff_family,
)
from apps.core.services.storage_service import save_uploaded_file

PNG_HEAD = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
PDF_HEAD = b"%PDF-1.7" + b"\x00" * 8
ZIP_HEAD = b"PK\x03\x04" + b"\x00" * 12
OLE2_HEAD = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 8


class TestSniff:
    def test_recognises_common_containers(self):
        assert sniff_family(PDF_HEAD) == "pdf"
        assert sniff_family(PNG_HEAD) == "png"
        assert sniff_family(ZIP_HEAD) == "zip"
        assert sniff_family(OLE2_HEAD) == "ole2"

    def test_webp_requires_the_webp_tag_not_just_riff(self):
        assert sniff_family(b"RIFF\x00\x00\x00\x00WEBPxxxx") == "webp"
        assert sniff_family(b"RIFF\x00\x00\x00\x00WAVExxxx") is None

    def test_unknown_or_empty_is_none(self):
        assert sniff_family(b"") is None
        assert sniff_family(b"hello world, plain text") is None


class TestExtensionMapping:
    def test_extension_of_is_case_insensitive(self):
        assert extension_of("A.PDF") == ".pdf"
        assert extension_of(r"C:\dir\b.PNG") == ".png"
        assert extension_of("noext") == ""

    def test_office_modern_maps_to_zip(self):
        assert expected_family(".docx") == "zip"
        assert expected_family(".xlsx") == "zip"

    def test_plain_text_has_no_family(self):
        assert expected_family(".txt") is None


class TestMismatch:
    @pytest.mark.parametrize(
        ("head", "name", "want_ok"),
        [
            (PDF_HEAD, "a.pdf", True),
            (PNG_HEAD, "a.png", True),
            (ZIP_HEAD, "a.docx", True),
            # 真正的坑：内容与扩展名不符
            (PNG_HEAD, "a.pdf", False),
            (PDF_HEAD, "a.png", False),
            (ZIP_HEAD, "a.pdf", False),
            (OLE2_HEAD, "a.pdf", False),
            # 认不出的扩展名 / 文件头 → 一律放行（宁放行不误杀）
            (b"hello", "a.txt", True),
            (b"hello", "a.weird", True),
            (b"", "a.pdf", True),
        ],
    )
    def test_matrix(self, head: bytes, name: str, want_ok: bool):
        ok, _detail = check_content_matches_extension(head, name)
        assert ok is want_ok

    def test_detail_names_the_detected_type(self):
        ok, detail = check_content_matches_extension(PNG_HEAD, "a.pdf")
        assert ok is False
        assert "PNG" in detail and ".pdf" in detail, "错误文案必须说清检测到了什么，否则用户不知道怎么改"

    def test_office_container_pair_is_tolerated(self):
        """`.doc` 存成 `.docx`（或反过来）是常见的扩展名写错但内容完好，不误杀。"""
        assert check_content_matches_extension(OLE2_HEAD, "a.docx")[0] is True
        assert check_content_matches_extension(ZIP_HEAD, "a.doc")[0] is True


class _MemUpload(io.BytesIO):
    """最小上传替身。content_type 必须与扩展名一致，否则先被 MIME 一致性检查拦掉，
    测不到本层要测的东西。"""

    def __init__(self, data: bytes, name: str) -> None:
        super().__init__(data)
        self.name = name
        self.size = len(data)
        self.content_type = {
            ".pdf": "application/pdf",
            ".png": "image/png",
        }.get(name[name.rfind(".") :].lower(), "application/octet-stream")


class TestSaveUploadedFileGate:
    """收口点：`save_uploaded_file` 是全仓「存上传文件」的唯一入口。"""

    def test_png_named_pdf_is_rejected(self, tmp_path, settings):
        settings.MEDIA_ROOT = str(tmp_path)
        from apps.core.exceptions import ValidationException

        with pytest.raises(ValidationException) as excinfo:
            save_uploaded_file(_MemUpload(PNG_HEAD, "fake.pdf"), rel_dir="uploads")
        assert getattr(excinfo.value, "code", "") == "CONTENT_EXTENSION_MISMATCH"
        # 拒绝时不得留下半个文件
        assert not list(tmp_path.rglob("*.pdf"))

    def test_real_pdf_passes_and_is_byte_identical(self, tmp_path, settings):
        settings.MEDIA_ROOT = str(tmp_path)
        payload = PDF_HEAD + b"body"
        rel_path, _name = save_uploaded_file(_MemUpload(payload, "ok.pdf"), rel_dir="uploads")
        assert (tmp_path / rel_path).read_bytes() == payload, "校验读过文件头后必须 seek 回 0，否则写进去的是截断文件"

    def test_unresettable_stream_is_refused_not_truncated(self, tmp_path, settings):
        settings.MEDIA_ROOT = str(tmp_path)
        from apps.core.exceptions import ValidationException

        stream = _MemUpload(PNG_HEAD, "a.png")
        with patch.object(stream, "seek", side_effect=OSError("no seek")):
            with pytest.raises(ValidationException) as excinfo:
                save_uploaded_file(stream, rel_dir="uploads")
        assert getattr(excinfo.value, "code", "") == "UPLOAD_SEEK_FAILED"
