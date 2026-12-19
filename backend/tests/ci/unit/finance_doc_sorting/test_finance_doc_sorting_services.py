"""Tests for finance_doc_sorting classifier service."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock


class TestClassifierClassifyByKeywords:
    def _make_service(self):
        from apps.finance_doc_sorting.services.classifier import ClassifierService

        return ClassifierService()

    def test_statement_detected(self):
        svc = self._make_service()
        assert svc._classify_by_keywords("对账单 月度汇总", "img.jpg") == "statement"

    def test_delivery_detected(self):
        svc = self._make_service()
        assert svc._classify_by_keywords("出库单 发货单", "img.jpg") == "delivery"

    def test_receipt_detected(self):
        svc = self._make_service()
        assert svc._classify_by_keywords("收款 转账 银行回单", "img.jpg") == "receipt"

    def test_empty_text_png_defaults_statement(self):
        svc = self._make_service()
        assert svc._classify_by_keywords("", "screenshot.png") == "statement"

    def test_empty_text_jpg_defaults_other(self):
        svc = self._make_service()
        assert svc._classify_by_keywords("", "photo.jpg") == "other"

    def test_no_keywords_other(self):
        svc = self._make_service()
        assert svc._classify_by_keywords("hello world", "img.jpg") == "other"


class TestClassifierExtractDate:
    def _make_service(self):
        from apps.finance_doc_sorting.services.classifier import ClassifierService

        return ClassifierService()

    def test_chinese_date(self):
        svc = self._make_service()
        assert svc._extract_date("2026年1月15日") == "20260115"

    def test_iso_date(self):
        svc = self._make_service()
        assert svc._extract_date("2026-01-15") == "20260115"

    def test_slash_date(self):
        svc = self._make_service()
        assert svc._extract_date("2026/01/15") == "20260115"

    def test_no_date(self):
        svc = self._make_service()
        assert svc._extract_date("no date here") is None


class TestClassifierExtractAmount:
    def _make_service(self):
        from apps.finance_doc_sorting.services.classifier import ClassifierService

        return ClassifierService()

    def test_yuan_symbol(self):
        svc = self._make_service()
        assert svc._extract_amount("¥12345.67") == "12345.67"

    def test_chinese_yuan(self):
        svc = self._make_service()
        assert svc._extract_amount("12345.67元") == "12345.67"

    def test_colon_prefix(self):
        svc = self._make_service()
        assert svc._extract_amount("金额：12345") == "12345"

    def test_no_amount(self):
        svc = self._make_service()
        assert svc._extract_amount("hello world") is None

    def test_multiple_returns_max(self):
        svc = self._make_service()
        assert svc._extract_amount("¥100 ¥200") == "200"


class TestClassifierDetectSigned:
    def _make_service(self):
        from apps.finance_doc_sorting.services.classifier import ClassifierService

        return ClassifierService()

    def test_signed(self):
        svc = self._make_service()
        assert svc._detect_signed("已签名确认") is True

    def test_unsigned(self):
        svc = self._make_service()
        assert svc._detect_signed("普通文本") is False


class TestClassifierClassifyImages:
    def _make_service(self):
        from apps.finance_doc_sorting.services.classifier import ClassifierService

        return ClassifierService()

    def test_classify_single_image(self, monkeypatch):
        """默认路径：ONNX 判方向 + 正向图单次 OCR。"""
        monkeypatch.delenv("FACHUAN_ORIENTATION_OCR_VOTING", raising=False)
        svc = self._make_service()
        mock_ocr = MagicMock()
        mock_ocr.recognize_raw.return_value = SimpleNamespace(txts=["对账单"], scores=[0.9])
        mock_onnx = MagicMock()
        mock_onnx.detect_orientation.return_value = {"rotation": 0, "confidence": 0.95, "method": "onnx_classifier"}
        svc._ocr_service = mock_ocr
        svc._get_onnx_orientation_service = lambda: mock_onnx
        import base64

        data = base64.b64encode(b"fake_image").decode()
        result = svc.classify_images([{"filename": "test.jpg", "data": data}])
        assert len(result.images) == 1
        assert result.images[0].category == "statement"
        assert result.images[0].confidence == 0.95
        # 每张图只取一次文（旧投票法 4 次）
        assert mock_ocr.recognize_raw.call_count == 1

    def test_classify_single_image_voting_env_fallback(self, monkeypatch):
        """``FACHUAN_ORIENTATION_OCR_VOTING=1`` 回退 4xOCR 投票服务。"""
        monkeypatch.setenv("FACHUAN_ORIENTATION_OCR_VOTING", "1")
        svc = self._make_service()
        mock_voting = MagicMock()
        mock_voting.detect_orientation_with_text.return_value = {
            "ocr_text": "对账单",
            "rotation": 0,
            "confidence": 0.9,
        }
        svc._orientation_service = mock_voting
        import base64

        data = base64.b64encode(b"fake_image").decode()
        result = svc.classify_images([{"filename": "test.jpg", "data": data}])
        assert len(result.images) == 1
        assert result.images[0].category == "statement"
        assert mock_voting.detect_orientation_with_text.call_count == 1

    def test_classify_error_handling(self, monkeypatch):
        monkeypatch.delenv("FACHUAN_ORIENTATION_OCR_VOTING", raising=False)
        svc = self._make_service()
        mock_ocr = MagicMock()
        mock_ocr.recognize_raw.side_effect = Exception("OCR failed")
        mock_onnx = MagicMock()
        mock_onnx.detect_orientation.return_value = {"rotation": 0, "confidence": 0.95, "method": "onnx_classifier"}
        svc._ocr_service = mock_ocr
        svc._get_onnx_orientation_service = lambda: mock_onnx
        result = svc.classify_images([{"filename": "bad.jpg", "data": "invalid"}])
        assert len(result.images) == 1
        assert result.images[0].category == "other"
        assert len(result.errors) == 1
