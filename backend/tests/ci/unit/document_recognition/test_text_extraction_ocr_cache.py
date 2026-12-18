"""``_ocr_pdf_pages`` 页 OCR 缓存：命中跳过渲染/识别，维度变化即失效。

缓存键 = 整份文件 sha256 + 档位（dpi/provider/模型/schema），页级文件为
``MEDIA_ROOT/document_recognition/ocr_cache/<sha256>/<profile>/page_XXXX.json``。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from django.test import override_settings

from apps.document_recognition.services import text_extraction_service as tes
from apps.document_recognition.services.text_extraction_service import TextExtractionService

_PROFILE = "dpi200-local-v5-schema1"


def _write_pdf(tmp_path: Path, content: bytes = b"%PDF-1.4 scanned", name: str = "a.pdf") -> str:
    path = tmp_path / name
    path.write_bytes(content)
    return str(path)


def _fake_doc(*, pages: int = 1, image: bytes = b"png-bytes") -> tuple[MagicMock, MagicMock]:
    """假的 ``pymupdf.open`` 上下文与页对象（每页各一个 page mock）。"""
    doc = MagicMock()
    doc.page_count = pages
    page = MagicMock()
    pix = MagicMock()
    pix.tobytes.return_value = image
    page.get_pixmap.return_value = pix
    doc.load_page.return_value = page
    ctx = MagicMock()
    ctx.__enter__.return_value = doc
    ctx.__exit__.return_value = False
    return ctx, page


def _cache_pages_dir(media_root: Path, pdf_path: str, profile: str = _PROFILE) -> Path:
    file_hash = hashlib.sha256(Path(pdf_path).read_bytes()).hexdigest()
    return media_root / "document_recognition" / "ocr_cache" / file_hash / profile


class TestOcrPageCache:
    def test_second_call_hits_cache_and_skips_render_and_recognize(self, tmp_path: Path) -> None:
        pdf = _write_pdf(tmp_path)
        media = tmp_path / "media"
        svc = TextExtractionService()
        ctx, page = _fake_doc()

        with (
            override_settings(MEDIA_ROOT=str(media)),
            patch.object(tes, "_ocr_cache_profile_key", return_value=_PROFILE),
            patch("pymupdf.open", return_value=ctx),
            patch.object(svc, "_recognize_local_bytes", return_value="识别文本") as recognize,
        ):
            first = svc._ocr_pdf_pages(pdf)
            second = svc._ocr_pdf_pages(pdf)

        assert first == second == "识别文本"
        recognize.assert_called_once_with(b"png-bytes")
        page.get_pixmap.assert_called_once_with(dpi=tes.TEXT_EXTRACTION_OCR_DPI)

    def test_cache_file_layout_and_payload(self, tmp_path: Path) -> None:
        pdf = _write_pdf(tmp_path)
        media = tmp_path / "media"
        svc = TextExtractionService()
        ctx, _page = _fake_doc()

        with (
            override_settings(MEDIA_ROOT=str(media)),
            patch.object(tes, "_ocr_cache_profile_key", return_value=_PROFILE),
            patch("pymupdf.open", return_value=ctx),
            patch.object(svc, "_recognize_local_bytes", return_value="识别文本"),
        ):
            svc._ocr_pdf_pages(pdf)

        cache_file = _cache_pages_dir(media, pdf) / "page_0000.json"
        assert cache_file.is_file()
        payload = json.loads(cache_file.read_text(encoding="utf-8"))
        assert payload["text"] == "识别文本"
        assert payload["dpi"] == tes.TEXT_EXTRACTION_OCR_DPI
        assert payload["schema"] == tes.OCR_CACHE_SCHEMA_VERSION

    def test_file_content_change_misses(self, tmp_path: Path) -> None:
        pdf = _write_pdf(tmp_path)
        media = tmp_path / "media"
        svc = TextExtractionService()
        ctx, _page = _fake_doc()

        with (
            override_settings(MEDIA_ROOT=str(media)),
            patch.object(tes, "_ocr_cache_profile_key", return_value=_PROFILE),
            patch("pymupdf.open", return_value=ctx),
            patch.object(svc, "_recognize_local_bytes", return_value="识别文本") as recognize,
        ):
            svc._ocr_pdf_pages(pdf)
            Path(pdf).write_bytes(b"%PDF-1.4 another scan")
            svc._ocr_pdf_pages(pdf)

        assert recognize.call_count == 2, "文件内容变了必须重新识别（哈希是键的一部分）"

    def test_profile_change_misses(self, tmp_path: Path) -> None:
        pdf = _write_pdf(tmp_path)
        media = tmp_path / "media"
        svc = TextExtractionService()
        ctx, _page = _fake_doc()

        with (
            override_settings(MEDIA_ROOT=str(media)),
            patch("pymupdf.open", return_value=ctx),
            patch.object(svc, "_recognize_local_bytes", return_value="识别文本") as recognize,
        ):
            with patch.object(tes, "_ocr_cache_profile_key", return_value="dpi150-local-v5-schema1"):
                svc._ocr_pdf_pages(pdf)
            with patch.object(tes, "_ocr_cache_profile_key", return_value=_PROFILE):
                svc._ocr_pdf_pages(pdf)

        assert recognize.call_count == 2, "档位（dpi/provider/模型/schema）变了不能复用缓存"

    def test_empty_result_is_not_cached(self, tmp_path: Path) -> None:
        pdf = _write_pdf(tmp_path)
        media = tmp_path / "media"
        svc = TextExtractionService()
        ctx, _page = _fake_doc()

        with (
            override_settings(MEDIA_ROOT=str(media)),
            patch.object(tes, "_ocr_cache_profile_key", return_value=_PROFILE),
            patch("pymupdf.open", return_value=ctx),
            patch.object(svc, "_recognize_local_bytes", return_value="") as recognize,
        ):
            assert svc._ocr_pdf_pages(pdf) == ""
            assert svc._ocr_pdf_pages(pdf) == ""

        assert not _cache_pages_dir(media, pdf).exists()
        assert recognize.call_count == 2, "空结果不写缓存，下次仍要重新识别"

    def test_corrupt_cache_file_falls_back_to_recognize(self, tmp_path: Path) -> None:
        pdf = _write_pdf(tmp_path)
        media = tmp_path / "media"
        svc = TextExtractionService()
        ctx, _page = _fake_doc()

        with (
            override_settings(MEDIA_ROOT=str(media)),
            patch.object(tes, "_ocr_cache_profile_key", return_value=_PROFILE),
            patch("pymupdf.open", return_value=ctx),
            patch.object(svc, "_recognize_local_bytes", return_value="识别文本") as recognize,
        ):
            cache_dir = _cache_pages_dir(media, pdf)
            cache_dir.mkdir(parents=True, exist_ok=True)
            (cache_dir / "page_0000.json").write_text("{半截 JSON", encoding="utf-8")
            text = svc._ocr_pdf_pages(pdf)

        assert text == "识别文本"
        recognize.assert_called_once()

    def test_schema_mismatch_is_a_miss(self, tmp_path: Path) -> None:
        pdf = _write_pdf(tmp_path)
        media = tmp_path / "media"
        svc = TextExtractionService()
        ctx, _page = _fake_doc()

        with (
            override_settings(MEDIA_ROOT=str(media)),
            patch.object(tes, "_ocr_cache_profile_key", return_value=_PROFILE),
            patch("pymupdf.open", return_value=ctx),
            patch.object(svc, "_recognize_local_bytes", return_value="新识别") as recognize,
        ):
            cache_dir = _cache_pages_dir(media, pdf)
            cache_dir.mkdir(parents=True, exist_ok=True)
            stale = {"text": "旧缓存", "dpi": 200, "schema": tes.OCR_CACHE_SCHEMA_VERSION + 1}
            (cache_dir / "page_0000.json").write_text(json.dumps(stale), encoding="utf-8")
            text = svc._ocr_pdf_pages(pdf)

        assert text == "新识别"
        recognize.assert_called_once()

    def test_cache_write_failure_does_not_break_recognition(self, tmp_path: Path) -> None:
        pdf = _write_pdf(tmp_path)
        media = tmp_path / "media"
        svc = TextExtractionService()
        ctx, _page = _fake_doc()
        broken_root = tmp_path / "not-a-dir"
        broken_root.write_text("占位文件", encoding="utf-8")

        with (
            override_settings(MEDIA_ROOT=str(broken_root)),
            patch.object(tes, "_ocr_cache_profile_key", return_value=_PROFILE),
            patch("pymupdf.open", return_value=ctx),
            patch.object(svc, "_recognize_local_bytes", return_value="识别文本"),
        ):
            assert svc._ocr_pdf_pages(pdf) == "识别文本"

    def test_unhashable_file_skips_cache_without_raising(self, tmp_path: Path) -> None:
        """文件读不到时缓存整体跳过（仍按老路渲染 + 识别）。"""
        svc = TextExtractionService()
        ctx, _page = _fake_doc()
        with (
            patch("pymupdf.open", return_value=ctx),
            patch.object(svc, "_recognize_local_bytes", return_value="识别文本") as recognize,
        ):
            assert svc._ocr_pdf_pages(str(tmp_path / "missing.pdf")) == "识别文本"
        recognize.assert_called_once()


class TestFileSha256:
    def test_matches_hashlib_over_full_content(self, tmp_path: Path) -> None:
        payload = b"x" * (2 * tes._HASH_CHUNK_SIZE + 7)  # 跨多个分块
        path = tmp_path / "big.pdf"
        path.write_bytes(payload)
        assert tes._file_sha256(str(path)) == hashlib.sha256(payload).hexdigest()

    def test_profile_key_carries_dpi_provider_model_and_schema(self) -> None:
        class _FakeService:
            use_v5 = True
            provider = "local"

        with patch("apps.automation.services.ocr.ocr_service.OCRService", _FakeService):
            key = tes._ocr_cache_profile_key()
        assert f"dpi{tes.TEXT_EXTRACTION_OCR_DPI}" in key
        assert "local" in key
        assert "v5" in key
        assert f"schema{tes.OCR_CACHE_SCHEMA_VERSION}" in key

        class _FakeV4(_FakeService):
            use_v5 = False
            provider: Any = "paddleocr_api"

        with patch("apps.automation.services.ocr.ocr_service.OCRService", _FakeV4):
            assert tes._ocr_cache_profile_key() != key
