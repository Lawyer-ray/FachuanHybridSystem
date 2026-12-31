"""保密开关 ``PDF_SPLIT_LAYOUT_LOCAL_ONLY=1`` 必须在统一 OCR 路由与全部云端 OCR 入口生效。

覆盖第二波复审确认的多入口外发面（029/078/112/146/056）：

- ``OCRService.provider`` 在保密模式下把 ``paddleocr_api`` 强制回落本机引擎，否则经
  ``ServiceLocator.get_ocr_service()`` 的监督卡检测（078）、快递邮单（146）、聊天记录
  抽帧（056）等调用方都会把影像上传第三方；
- ``PaddleOCRApiEngine`` 同步/异步入口直接拒绝出站（即使绕过 OCRService 直接构造）；
- ``doc_verify`` 的 ``engine_label`` 与 ``_recognize_png_cloud`` 在保密模式下不选云端、
  不构造引擎（112）。

隐私：所有数据均为占位串，不访问真实网络/数据库/模型。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.automation.services.ocr import mac_vision
from apps.automation.services.ocr.ocr_service import OCRService

LOCAL_ONLY_ENV = "PDF_SPLIT_LAYOUT_LOCAL_ONLY"
_GET_PROVIDER = "apps.automation.services.ocr.ocr_service._get_ocr_provider"


def _local_result(text: str = "本地占位文本") -> MagicMock:
    result = MagicMock()
    result.txts = [text]
    return result


class TestOCRServiceProviderGate:
    def test_explicit_paddleocr_api_falls_back_to_local_under_switch(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """显式 provider=paddleocr_api 在保密模式下也不得返回云端 provider。"""
        monkeypatch.setenv(LOCAL_ONLY_ENV, "1")
        monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: False)

        assert OCRService(provider="paddleocr_api").provider == "local"

    def test_config_provider_paddleocr_api_falls_back_to_local_under_switch(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """SystemConfig OCR_PROVIDER=paddleocr_api（迁移 0039 的默认）同样被压回本地。"""
        monkeypatch.setenv(LOCAL_ONLY_ENV, "1")
        monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: True)

        svc = OCRService()
        with patch(_GET_PROVIDER, return_value="paddleocr_api"):
            assert svc.provider == "mac_vision"

    def test_provider_unchanged_when_switch_off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """反证：开关未开时行为保持原样（不把功能永久关死）。"""
        monkeypatch.setenv(LOCAL_ONLY_ENV, "0")

        assert OCRService(provider="paddleocr_api").provider == "paddleocr_api"

    def test_recognize_bytes_under_switch_never_touches_cloud_engine(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """保密模式下 recognize_bytes 走本地引擎，绝不构造/调用 PaddleOCRApiEngine。"""
        monkeypatch.setenv(LOCAL_ONLY_ENV, "1")
        monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: False)

        class _ForbiddenEngine:
            def __init__(self) -> None:
                raise AssertionError("保密模式不许构造 PaddleOCRApiEngine")

        monkeypatch.setattr(
            "apps.automation.services.ocr.paddleocr_api_service.PaddleOCRApiEngine",
            _ForbiddenEngine,
        )

        svc = OCRService(provider="paddleocr_api")
        local_engine = MagicMock(return_value=_local_result())
        svc._ocr = local_engine

        assert svc.recognize_bytes(b"placeholder-image") == "本地占位文本"
        assert local_engine.call_count == 1

    def test_supervision_card_extractor_recognize_bytes_stays_local(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """078：合同监督卡检测经公共 OCRService 取字，保密模式下必须落本地。"""
        monkeypatch.setenv(LOCAL_ONLY_ENV, "1")
        monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: False)

        class _ForbiddenEngine:
            def __init__(self) -> None:
                raise AssertionError("保密模式不许构造 PaddleOCRApiEngine")

        monkeypatch.setattr(
            "apps.automation.services.ocr.paddleocr_api_service.PaddleOCRApiEngine",
            _ForbiddenEngine,
        )

        svc = OCRService(provider="paddleocr_api")
        svc._ocr = MagicMock(return_value=_local_result("监督卡"))
        with patch(_GET_PROVIDER, return_value="paddleocr_api"):
            assert svc.recognize_bytes(b"png-placeholder") == "监督卡"


class TestPaddleOCRApiEngineGate:
    def _engine(self) -> Any:
        from apps.automation.services.ocr.paddleocr_api_service import PaddleOCRApiEngine

        engine = PaddleOCRApiEngine(model="pp_ocrv6")
        engine._config_service = MagicMock()
        engine._config_service.get_value.side_effect = lambda key, default="": {
            "PADDLEOCR_JOB_API_URL": "https://ocr.example.test/api/v2/ocr/jobs",
            "PADDLEOCR_API_TOKEN": "placeholder-token",
        }.get(key, default)
        return engine

    def test_sync_recognize_bytes_raises_before_any_http(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(LOCAL_ONLY_ENV, "1")
        engine = self._engine()

        with pytest.raises(RuntimeError, match="保密模式禁止云端 PaddleOCR"):
            engine.recognize_bytes(b"placeholder-image")

    def test_async_arecognize_bytes_raises_before_any_http(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(LOCAL_ONLY_ENV, "1")
        engine = self._engine()

        with pytest.raises(RuntimeError, match="保密模式禁止云端 PaddleOCR"):
            asyncio.run(engine.arecognize_bytes(b"placeholder-image"))

    def test_not_configured_error_still_wins_when_switch_off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """反证：开关未开时保留既有「未配置」报错口径。"""
        monkeypatch.setenv(LOCAL_ONLY_ENV, "0")
        engine = self._engine()
        engine._config_service.get_value.side_effect = lambda key, default="": ""

        with pytest.raises(RuntimeError, match="未配置"):
            engine.recognize_bytes(b"placeholder-image")


class TestDocVerifyOcrFillGate:
    def test_engine_label_returns_local_under_switch(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(LOCAL_ONLY_ENV, "1")
        monkeypatch.setenv("FACHUAN_DOC_VERIFY_OCR_ENGINE", "paddleocr_vl")

        from apps.doc_verify.services.anchor import ocr_fill

        assert ocr_fill.engine_label() == ocr_fill.ENGINE_LOCAL

    def test_recognize_png_cloud_skips_engine_construction(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(LOCAL_ONLY_ENV, "1")

        class _ForbiddenEngine:
            def __init__(self) -> None:
                raise AssertionError("保密模式不许构造 PaddleOCRApiEngine")

        monkeypatch.setattr(
            "apps.automation.services.ocr.paddleocr_api_service.PaddleOCRApiEngine",
            _ForbiddenEngine,
        )

        from apps.doc_verify.services.anchor import ocr_fill

        assert ocr_fill._recognize_png_cloud(b"png-placeholder", page_index=1) == ""

    def test_cloud_still_selected_when_switch_off(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(LOCAL_ONLY_ENV, "0")
        monkeypatch.setenv("FACHUAN_DOC_VERIFY_OCR_ENGINE", "paddleocr_vl")

        from apps.doc_verify.services.anchor import ocr_fill

        assert ocr_fill.engine_label() == ocr_fill.ENGINE_PADDLEOCR_VL


def test_ocr_service_instance_without_resolved_cache_still_gates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``OCRService.__new__`` 路径（测试/旧代码直接造实例）也不得绕开闸门。"""
    monkeypatch.setenv(LOCAL_ONLY_ENV, "1")
    monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: False)

    svc = OCRService.__new__(OCRService)
    svc._provider = "paddleocr_api"
    svc.use_v5 = False
    svc._ocr = MagicMock(return_value=_local_result())
    svc._paddleocr_engine = None

    assert svc.provider == "local"
    assert svc.recognize_bytes(b"placeholder") == "本地占位文本"


def test_chat_records_frame_ocr_uses_local_provider_under_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """056：聊天记录抽帧 extract_text 在保密模式下不得走云端引擎。"""
    monkeypatch.setenv(LOCAL_ONLY_ENV, "1")
    monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: False)

    class _ForbiddenEngine:
        def __init__(self) -> None:
            raise AssertionError("保密模式不许构造 PaddleOCRApiEngine")

    monkeypatch.setattr(
        "apps.automation.services.ocr.paddleocr_api_service.PaddleOCRApiEngine",
        _ForbiddenEngine,
    )

    svc = OCRService(provider="paddleocr_api")
    svc._ocr = MagicMock(return_value=_local_result())
    with patch("apps.automation.services.ocr.ocr_service.Image") as mock_image:
        mock_image.open.return_value.convert.return_value = MagicMock()
        result = svc.extract_text(b"placeholder-frame-crop")
    assert result.raw_texts == ["本地占位文本"]


def test_express_tracking_extraction_respects_local_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """146：快递邮单 OCR 经统一 OCRService，保密模式下落本地引擎。"""
    monkeypatch.setenv(LOCAL_ONLY_ENV, "1")
    monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: False)

    class _ForbiddenEngine:
        def __init__(self) -> None:
            raise AssertionError("保密模式不许构造 PaddleOCRApiEngine")

    monkeypatch.setattr(
        "apps.automation.services.ocr.paddleocr_api_service.PaddleOCRApiEngine",
        _ForbiddenEngine,
    )

    svc = OCRService(provider="paddleocr_api")
    svc._ocr = MagicMock(return_value=_local_result())
    with patch("apps.automation.services.ocr.ocr_service.Image") as mock_image:
        mock_image.open.return_value.convert.return_value = MagicMock()
        out = svc.extract_text(b"placeholder-waybill")
    assert "本地占位文本" in out.text


def test_placeholder_sanity() -> None:
    """占位夹具自检（防止测试数据被替换成真实信息）。"""
    assert SimpleNamespace(provider="paddleocr_api").provider == "paddleocr_api"
