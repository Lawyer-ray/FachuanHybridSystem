"""MacVision 纯内存 OCR + 千分比 layout 单测（不调用真实 Vision）。"""

from __future__ import annotations

import tempfile
from types import SimpleNamespace
from typing import Any

import pytest

from apps.automation.services.ocr import mac_vision


class _FakeCandidate:
    def __init__(self, text: str, confidence: float) -> None:
        self._text = text
        self._confidence = confidence

    def string(self) -> str:
        return self._text

    def confidence(self) -> float:
        return self._confidence


class _FakeObservation:
    def __init__(self, candidates: list[Any], bounding_box: Any = None) -> None:
        self._candidates = candidates
        self._bounding_box = bounding_box

    def topCandidates_(self, _count: int) -> list[Any]:
        return self._candidates

    def boundingBox(self) -> Any:
        return self._bounding_box


class _FakeRequest:
    def __init__(self) -> None:
        self.observations: list[Any] = []
        self.recognition_level: int | None = None
        self.uses_language_correction: bool | None = None
        self.languages: list[str] | None = None

    @classmethod
    def alloc(cls) -> _FakeRequest:
        return cls()

    def init(self) -> _FakeRequest:
        return self

    def setRecognitionLevel_(self, level: int) -> None:
        self.recognition_level = level

    def setUsesLanguageCorrection_(self, enabled: bool) -> None:
        self.uses_language_correction = enabled

    def setRecognitionLanguages_(self, languages: list[str]) -> None:
        self.languages = languages

    def results(self) -> list[Any]:
        return self.observations


class _FakeHandler:
    def __init__(self, observations: list[Any], *, ok: bool = True, error: Any = None) -> None:
        self.observations = observations
        self.ok = ok
        self.error = error
        self.init_with_data: list[tuple[Any, Any]] = []
        self.init_with_url: list[tuple[Any, Any]] = []
        self.requests: list[_FakeRequest] = []

    def performRequests_error_(self, requests: list[_FakeRequest], _error: Any) -> tuple[bool, Any]:
        for request in requests:
            request.observations = self.observations
        self.requests.extend(requests)
        return self.ok, self.error


class _FakeHandlerAlloc:
    def __init__(self, handler: _FakeHandler) -> None:
        self._handler = handler

    def initWithData_options_(self, data: Any, options: Any) -> _FakeHandler:
        self._handler.init_with_data.append((data, options))
        return self._handler

    def initWithURL_options_(self, url: Any, options: Any) -> _FakeHandler:
        self._handler.init_with_url.append((url, options))
        return self._handler


def _install_fake_pyobjc(
    monkeypatch: pytest.MonkeyPatch, observations: list[Any], *, ok: bool = True
) -> dict[str, Any]:
    handler = _FakeHandler(observations, ok=ok, error=None if ok else "vision failed")
    records: dict[str, Any] = {
        "handler": handler,
        "nsdata_calls": [],
        "url_calls": [],
    }

    class _NSData:
        @classmethod
        def dataWithBytes_length_(cls, data: bytes, length: int) -> tuple[str, bytes, int]:
            records["nsdata_calls"].append((data, length))
            return ("NSData", data, length)

    class _NSURL:
        @classmethod
        def fileURLWithPath_(cls, path: str) -> tuple[str, str]:
            records["url_calls"].append(path)
            return ("NSURL", path)

    class _VNImageRequestHandler:
        @classmethod
        def alloc(cls) -> _FakeHandlerAlloc:
            return _FakeHandlerAlloc(handler)

    fake_vision = SimpleNamespace(
        VNImageRequestHandler=_VNImageRequestHandler,
        VNRecognizeTextRequest=_FakeRequest,
    )
    fake_foundation = SimpleNamespace(NSData=_NSData, NSURL=_NSURL)

    def fake_import(name: str) -> Any:
        if name == "Vision":
            return fake_vision
        if name == "Foundation":
            return fake_foundation
        raise ImportError(name)

    monkeypatch.setattr(mac_vision, "importlib_import", fake_import)
    return records


def _rect(x: float, y: float, w: float, h: float) -> SimpleNamespace:
    return SimpleNamespace(
        origin=SimpleNamespace(x=x, y=y),
        size=SimpleNamespace(width=w, height=h),
    )


def test_recognize_bytes_uses_nsdata_initwithdata(monkeypatch: pytest.MonkeyPatch) -> None:
    observation = _FakeObservation([_FakeCandidate("合同编号", 0.9)])
    records = _install_fake_pyobjc(monkeypatch, [observation])

    def _forbid_tempfile(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("recognize_bytes 不应再落临时文件")

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", _forbid_tempfile)

    text = mac_vision.MacVisionOCREngine().recognize_bytes(b"\x89PNG-bytes")

    assert text == "合同编号"
    assert records["nsdata_calls"] == [(b"\x89PNG-bytes", 10)]
    handler = records["handler"]
    assert handler.init_with_data == [(("NSData", b"\x89PNG-bytes", 10), None)]
    request = handler.requests[0]
    assert request.recognition_level == 0
    assert request.uses_language_correction is True
    assert request.languages == ["zh-Hans", "en-US"]


def test_recognize_path_still_uses_url_handler(monkeypatch: pytest.MonkeyPatch) -> None:
    observation = _FakeObservation([_FakeCandidate("路径识别", 0.8)])
    records = _install_fake_pyobjc(monkeypatch, [observation])

    text = mac_vision.MacVisionOCREngine().recognize("/tmp/a.png")

    assert text == "路径识别"
    assert records["url_calls"] == ["/tmp/a.png"]
    handler = records["handler"]
    assert handler.init_with_url == [(("NSURL", "/tmp/a.png"), None)]


def test_recognize_with_layout_bbox_flip_and_clamp(monkeypatch: pytest.MonkeyPatch) -> None:
    observations = [
        _FakeObservation([_FakeCandidate("首行", 0.91)], _rect(0.0497257, 0.5622102, 0.1405485, 0.1089129)),
        _FakeObservation([_FakeCandidate("越界", 0.5)], _rect(-0.05, -0.1, 0.2, 0.2)),
        _FakeObservation([], _rect(0.1, 0.1, 0.2, 0.2)),
        _FakeObservation([_FakeCandidate("零宽", 0.8)], _rect(0.3, 0.3, 0.0, 0.1)),
        _FakeObservation([_FakeCandidate("右下", 0.77)], _rect(0.95, 0.02, 0.1, 0.05)),
    ]
    _install_fake_pyobjc(monkeypatch, observations)

    blocks = mac_vision.MacVisionOCREngine().recognize_bytes_with_layout(b"img")

    assert blocks == [
        {"bbox": [50, 329, 190, 438], "text": "首行", "confidence": 0.91},
        {"bbox": [0, 900, 150, 1000], "text": "越界", "confidence": 0.5},
        {"bbox": [950, 930, 1000, 980], "text": "右下", "confidence": 0.77},
    ]


def test_recognize_bytes_raises_when_request_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_pyobjc(monkeypatch, [], ok=False)

    with pytest.raises(RuntimeError, match="macOS Vision OCR 执行失败"):
        mac_vision.MacVisionOCREngine().recognize_bytes(b"img")


def test_is_mac_vision_available_non_darwin_false(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac_vision.platform, "system", lambda: "Linux")

    def _should_not_import(name: str) -> Any:
        raise AssertionError(f"非 Darwin 不应导入 {name}")

    monkeypatch.setattr(mac_vision, "importlib_import", _should_not_import)

    assert mac_vision.is_mac_vision_available() is False


def test_warmup_skips_when_vision_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac_vision, "_WARMED", False)
    monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: False)

    mac_vision.MacVisionOCREngine().warmup()

    assert mac_vision._WARMED is False


def test_warmup_runs_memory_png_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac_vision, "_WARMED", False)
    monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: True)
    observation = _FakeObservation([_FakeCandidate(" ", 0.1)])
    records = _install_fake_pyobjc(monkeypatch, [observation])

    engine = mac_vision.MacVisionOCREngine()
    engine.warmup()
    engine.warmup()

    assert mac_vision._WARMED is True
    assert len(records["nsdata_calls"]) == 1
    png_bytes = records["nsdata_calls"][0][0]
    assert png_bytes.startswith(b"\x89PNG")


def test_warmup_swallows_import_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mac_vision, "_WARMED", False)
    monkeypatch.setattr(mac_vision, "is_mac_vision_available", lambda: True)

    def _boom(name: str) -> Any:
        raise ImportError(name)

    monkeypatch.setattr(mac_vision, "importlib_import", _boom)

    mac_vision.MacVisionOCREngine().warmup()

    assert mac_vision._WARMED is False
