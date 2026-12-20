"""OCRService 的 ``mac_vision`` provider 路由契约。

锁定四件事：
1. provider=mac_vision 且 macOS Vision 可用时，recognize / recognize_bytes / extract_text
   走 ``MacVisionOCREngine``，不碰 RapidOCR；
2. 非 Darwin / 缺 pyobjc（``is_mac_vision_available()`` 为 False）自动回落本地 RapidOCR；
3. Vision 抛出具体异常（RuntimeError/OSError/ValueError/ImportError/AttributeError）时
   同样回落 RapidOCR，不穿透、不吞成空串；
4. 默认 provider 为 auto（macOS Vision 可用时 mac_vision，否则 local），admin 枚举补上 auto/mac_vision。
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from apps.automation.services.ocr import mac_vision
from apps.automation.services.ocr.ocr_service import OCRService, OCRTextResult, _get_ocr_provider

_LOCAL_FALLBACK_TEXT = "本地 RapidOCR 兜底"


def _make_service(provider: str = "mac_vision") -> OCRService:
    """注入本地引擎桩：不读 SystemConfig、不建真实 RapidOCR 会话。"""
    service = OCRService(provider=provider)
    local_result = MagicMock()
    local_result.txts = [_LOCAL_FALLBACK_TEXT]
    service._ocr = MagicMock(return_value=local_result)
    return service


def _patch_vision(monkeypatch: pytest.MonkeyPatch, *, available: bool = True) -> MagicMock:
    """把 Vision 引擎替换成可控桩；返回该引擎实例。"""
    engine = MagicMock()
    monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: available)
    monkeypatch.setattr(mac_vision, "MacVisionOCREngine", MagicMock(return_value=engine))
    return engine


def test_provider_mac_vision_uses_engine_recognize(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _patch_vision(monkeypatch)
    engine.recognize.return_value = "Vision 路径识别"
    service = _make_service("mac_vision")

    assert service.recognize("/tmp/page.png") == "Vision 路径识别"

    engine.warmup.assert_called_once()
    engine.recognize.assert_called_once_with("/tmp/page.png")
    service._ocr.assert_not_called()


def test_provider_mac_vision_recognize_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _patch_vision(monkeypatch)
    engine.recognize_bytes.return_value = "Vision 字节识别"
    service = _make_service("mac_vision")

    assert service.recognize_bytes(b"image-bytes") == "Vision 字节识别"

    engine.warmup.assert_called_once()
    engine.recognize_bytes.assert_called_once_with(b"image-bytes")
    service._ocr.assert_not_called()


def test_provider_mac_vision_extract_text_cleans_lines(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = _patch_vision(monkeypatch)
    engine.recognize_bytes.return_value = " 判决书 \n12:30\n\n第 一 页"
    service = _make_service("mac_vision")

    result = service.extract_text(b"image-bytes")

    assert isinstance(result, OCRTextResult)
    assert result.raw_texts == ["判决书", "第一页"]
    assert result.text == "判决书|第一页"
    service._ocr.assert_not_called()


def test_provider_mac_vision_fallback_when_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: False)
    engine_cls = MagicMock(side_effect=AssertionError("不可用时不应构造 Vision 引擎"))
    monkeypatch.setattr(mac_vision, "MacVisionOCREngine", engine_cls)
    service = _make_service("mac_vision")

    assert service.recognize("/tmp/page.png") == _LOCAL_FALLBACK_TEXT
    assert service.recognize_bytes(b"image-bytes") == _LOCAL_FALLBACK_TEXT

    service._ocr.assert_any_call("/tmp/page.png")
    service._ocr.assert_any_call(b"image-bytes")
    engine_cls.assert_not_called()


@pytest.mark.parametrize("exc_type", [RuntimeError, OSError, ValueError, ImportError, AttributeError])
def test_provider_mac_vision_fallback_on_runtime_error(
    monkeypatch: pytest.MonkeyPatch, exc_type: type[Exception]
) -> None:
    engine = _patch_vision(monkeypatch)
    engine.recognize.side_effect = exc_type("vision boom")
    engine.recognize_bytes.side_effect = exc_type("vision boom")
    service = _make_service("mac_vision")

    assert service.recognize("/tmp/page.png") == _LOCAL_FALLBACK_TEXT
    assert service.recognize_bytes(b"image-bytes") == _LOCAL_FALLBACK_TEXT


def test_provider_mac_vision_extract_text_falls_back_when_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: False)
    service = _make_service("mac_vision")
    local_result = MagicMock()
    local_result.txts = ["本地兜底"]
    local_result.boxes = [[[0, 0], [1, 0], [1, 1], [0, 1]]]
    local_result.scores = [0.9]
    service._ocr = MagicMock(return_value=local_result)

    with patch("apps.automation.services.ocr.ocr_service.Image") as mock_image:
        mock_image.open.return_value.convert.return_value = MagicMock()
        result = service.extract_text(b"image-bytes")

    assert result.raw_texts == ["本地兜底"]


def test_default_provider_is_auto_without_mac_vision(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.core.services.system_config_service import SystemConfigService

    monkeypatch.setattr(SystemConfigService, "get_value", lambda self, key, default="": None)
    monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: False)
    assert _get_ocr_provider() == "auto"
    assert OCRService().provider == "local"


def test_auto_provider_uses_mac_vision_when_available(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.core.services.system_config_service import SystemConfigService

    monkeypatch.setattr(SystemConfigService, "get_value", lambda self, key, default="": "  ")
    monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: True)
    assert _get_ocr_provider() == "auto"
    assert OCRService().provider == "mac_vision"


def test_ocr_provider_enum_has_auto_and_mac_vision() -> None:
    from apps.core.admin._system_config_data._service_configs import get_ocr_configs
    from apps.core.admin.forms.system_config_admin_form import _ENUM_CONFIGS

    values = [value for value, _label in _ENUM_CONFIGS["OCR_PROVIDER"]]
    assert values[0] == "auto"
    assert {"paddleocr_api", "local", "mac_vision"} <= set(values)

    provider_cfg = next(item for item in get_ocr_configs() if item["key"] == "OCR_PROVIDER")
    assert provider_cfg["value"] == "auto"
    assert "auto" in provider_cfg["description"]
    assert "mac_vision" in provider_cfg["description"]
