"""``_ocr_service`` 的全局 provider 分流契约：local 才建 ONNX，云端配置不得把回传件取字带上云。

为什么单独一层用例：``test_ocr_fill.py`` 把 ``_ocr_page`` / ``_ocr_service`` 整个替换掉了，
验的是选页 / 预算 / 失败分级；而「全局 provider 是 mac_vision / paddleocr_api 时
``_ocr_service`` 到底碰不碰本地 RapidOCR、会不会打云」恰好发生在 ``_ocr_service`` 里面。

**一律不跑真引擎**：``ServiceLocator.get_ocr_service`` / ``OCRService`` / 渲染与云端 helper
全部 monkeypatch。
"""

from __future__ import annotations

from typing import Any

import pytest

from apps.core.interfaces import ServiceLocator
from apps.doc_verify.services.anchor import ocr_fill
from apps.doc_verify.services.anchor.ocr_fill import ENGINE_LOCAL, OCR_ENGINE_ENV, fill_text_with_ocr

_OCR_SERVICE_CLASS = "apps.automation.services.ocr.ocr_service.OCRService"


class _GuardedEngineHolder:
    """替身：读 ``.ocr`` 就算失败（证明该 provider 不会白建本地 ONNX 会话）。"""

    def __init__(self, provider: Any) -> None:
        self.provider = provider
        self.ocr_reads = 0

    @property
    def ocr(self) -> Any:
        self.ocr_reads += 1
        raise AssertionError("provider 非 local 时不该访问 .ocr（会白建 RapidOCR ONNX 会话）")

    def recognize_bytes(self, image_bytes: bytes) -> str:
        raise AssertionError("不该调用全局云端 provider 的 recognize_bytes")


class _LocalEngineHolder:
    """local provider 的替身：记录 ``.ocr`` 是否被提前触发，可注入初始化异常。"""

    def __init__(self, failure: BaseException | None = None) -> None:
        self.provider: Any = "local"
        self.ocr_reads = 0
        self._failure = failure

    @property
    def ocr(self) -> Any:
        self.ocr_reads += 1
        if self._failure is not None:
            raise self._failure
        return object()


class _FakeAdapter:
    """模拟 ``OCRServiceAdapter``：真正的 provider / ``.ocr`` 持有者在 ``.service`` 上。"""

    def __init__(self, holder: Any) -> None:
        self._holder = holder

    @property
    def service(self) -> Any:
        return self._holder

    def recognize_bytes(self, image_bytes: bytes) -> str:
        return self._holder.recognize_bytes(image_bytes)


class _ReplacementLocalService:
    """替身 ``OCRService``：记录构造参数并返回固定文本，绝不触网。"""

    created: list[_ReplacementLocalService] = []

    def __init__(self, use_v5: bool = True, provider: str | None = None) -> None:
        self.use_v5 = use_v5
        self.provider = provider
        self.images: list[bytes] = []
        _ReplacementLocalService.created.append(self)

    def recognize_bytes(self, image_bytes: bytes) -> str:
        self.images.append(image_bytes)
        return "平台感知本地替身识别文本"


def _install_service(monkeypatch: pytest.MonkeyPatch, service: Any) -> None:
    monkeypatch.setattr(ServiceLocator, "get_ocr_service", lambda: service)


def _install_replacement_service(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_OCR_SERVICE_CLASS, _ReplacementLocalService)
    monkeypatch.setattr(_ReplacementLocalService, "created", [])


class TestMacVisionProviderSkipsLocalOnnx:
    @pytest.mark.parametrize("wrap_adapter", [False, True])
    def test_mac_vision_provider_returns_original_service_without_touching_ocr(
        self, monkeypatch: pytest.MonkeyPatch, wrap_adapter: bool
    ) -> None:
        holder = _GuardedEngineHolder("mac_vision")
        service: Any = _FakeAdapter(holder) if wrap_adapter else holder
        _install_service(monkeypatch, service)

        assert ocr_fill._ocr_service() is service
        assert holder.ocr_reads == 0

    def test_auto_provider_also_skips_local_onnx(self, monkeypatch: pytest.MonkeyPatch) -> None:
        holder = _GuardedEngineHolder("auto")
        _install_service(monkeypatch, _FakeAdapter(holder))

        assert ocr_fill._ocr_service().service is holder
        assert holder.ocr_reads == 0


class TestLocalProviderBuildsEngineEagerly:
    def test_local_provider_accesses_ocr(self, monkeypatch: pytest.MonkeyPatch) -> None:
        holder = _LocalEngineHolder()
        adapter = _FakeAdapter(holder)
        _install_service(monkeypatch, adapter)

        assert ocr_fill._ocr_service() is adapter
        assert holder.ocr_reads == 1

    @pytest.mark.parametrize("raw_provider", [None, "", "   ", 123])
    def test_non_string_or_blank_provider_is_treated_as_local(
        self, monkeypatch: pytest.MonkeyPatch, raw_provider: Any
    ) -> None:
        holder = _LocalEngineHolder()
        holder.provider = raw_provider
        _install_service(monkeypatch, _FakeAdapter(holder))

        assert ocr_fill._ocr_service().service is holder
        assert holder.ocr_reads == 1

    def test_local_engine_init_error_maps_to_unavailable(self, monkeypatch: pytest.MonkeyPatch) -> None:
        holder = _LocalEngineHolder(failure=RuntimeError("模型文件缺失"))
        _install_service(monkeypatch, _FakeAdapter(holder))

        with pytest.raises(ocr_fill._OcrUnavailable, match="OCR 服务不可用"):
            ocr_fill._ocr_service()

        assert holder.ocr_reads == 1


class TestPaddleApiProviderStaysLocal:
    def test_paddleocr_api_provider_returns_explicit_auto_service(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _install_replacement_service(monkeypatch)
        cloud_holder = _GuardedEngineHolder("paddleocr_api")
        cloud_adapter = _FakeAdapter(cloud_holder)
        _install_service(monkeypatch, cloud_adapter)

        service = ocr_fill._ocr_service()

        assert isinstance(service, _ReplacementLocalService)
        assert service.provider == "auto"
        assert service is not cloud_adapter
        assert cloud_holder.ocr_reads == 0
        assert _ReplacementLocalService.created == [service]

    def test_paddleocr_api_provider_never_reaches_cloud_split_under_local_env(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(OCR_ENGINE_ENV, ENGINE_LOCAL)
        _install_replacement_service(monkeypatch)
        cloud_calls: list[int] = []

        def _cloud(image_png: bytes, *, page_index: int) -> str:
            cloud_calls.append(page_index)
            raise AssertionError("FACHUAN_DOC_VERIFY_OCR_ENGINE=local 不该调用 _recognize_png_cloud")

        monkeypatch.setattr(ocr_fill, "_recognize_png_cloud", _cloud)
        monkeypatch.setattr(ocr_fill, "_render_page_png", lambda data, page_index: b"png-bytes")
        cloud_holder = _GuardedEngineHolder("paddleocr_api")
        _install_service(monkeypatch, _FakeAdapter(cloud_holder))

        result = fill_text_with_ocr(b"pdf", page_count=1, existing_text="")

        assert cloud_calls == []
        assert result.engine == ENGINE_LOCAL
        assert result.pages_filled == (1,)
        assert result.text == "平台感知本地替身识别文本"
        assert cloud_holder.ocr_reads == 0
        assert len(_ReplacementLocalService.created) == 1
        assert _ReplacementLocalService.created[0].provider == "auto"
        assert _ReplacementLocalService.created[0].images == [b"png-bytes"]
