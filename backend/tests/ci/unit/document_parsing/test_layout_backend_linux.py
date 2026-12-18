"""Linux/Ubuntu 上的 LayoutBackend（Docling 版面后端）：平台不再是门槛

判据只看「docling 装没装」，平台差异只落在加速设备与 OCR 后端选择那一层
（见 ``layout_backend._docling_converter`` / ``_platform_ocr_options``）。这里不 import
真 docling：探测点与 ``_parse_with_docling`` 全部打桩，只验可用性门槛、降级兜底
与 OCR 后端的运行期挑选逻辑。
"""

import sys
from types import SimpleNamespace
from typing import Any

import pytest

from apps.document_parsing.protocols.document_parser_protocol import ParseCoverage, ParsedDocument
from apps.document_parsing.services.backends import layout_backend
from apps.document_parsing.services.backends.layout_backend import LayoutBackend, _platform_ocr_options
from apps.document_parsing.services.backends.local_backend import LocalBackend


class _RapidOcrOptions:
    """能正常构造的候选（用来验「拿第一个能构造的」）。"""


class _TesseractOcrOptions:
    """构造就抛错的候选（缺引擎依赖时的真实情形）：应被跳过。"""

    def __init__(self) -> None:
        raise RuntimeError("tesseract 未安装")


def _linux(monkeypatch: Any, *, docling_installed: bool) -> None:
    """把运行环境摆成 Linux + docling 装/没装。"""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(layout_backend, "_docling_module_missing", lambda: not docling_installed)


class TestPlatformIsNotAGate:
    """Linux 上 docling 装了就该走版面路径，不能因平台被拦下。"""

    def test_linux_with_docling_has_no_unavailable_reason(self, monkeypatch: Any) -> None:
        _linux(monkeypatch, docling_installed=True)

        assert layout_backend._is_macos() is False
        assert LayoutBackend()._layout_unavailable_reason("pdf") is None

    def test_linux_without_docling_reason_names_docling_only(self, monkeypatch: Any) -> None:
        _linux(monkeypatch, docling_installed=False)

        reason = str(LayoutBackend()._layout_unavailable_reason("pdf"))

        assert "docling 未安装" in reason
        assert "非 macOS" not in reason

    def test_linux_parse_goes_through_docling_path(self, tmp_path: Any, monkeypatch: Any) -> None:
        """docling 可用时 parse_document 真的进 ``_parse_with_docling``（不降级）。"""
        pdf = tmp_path / "case.pdf"
        pdf.write_bytes(b"%PDF-1.4 fake")
        _linux(monkeypatch, docling_installed=True)
        monkeypatch.setattr(
            LayoutBackend,
            "_parse_with_docling",
            lambda self, path, *, return_markdown: ParsedDocument(
                text="Docling 版面文本",
                metadata={"page_count": 1, "layout_backend": "docling"},
                parse_method="docling",
            ),
        )

        parsed = LayoutBackend().parse_document(str(pdf))

        assert parsed.parse_method == "docling"
        assert parsed.text == "Docling 版面文本"
        assert "layout_unavailable_reason" not in (parsed.metadata or {})


class TestLinuxFallbackStillGuards:
    """Linux 上 Docling 失败（如选不出 OCR 后端）仍降级 LocalBackend 并写明原因。"""

    def test_linux_docling_failure_falls_back_with_reason(self, tmp_path: Any, monkeypatch: Any) -> None:
        pdf = tmp_path / "case.pdf"
        pdf.write_bytes(b"%PDF-1.4 fake")
        _linux(monkeypatch, docling_installed=True)
        monkeypatch.setattr(
            LocalBackend,
            "parse_document",
            lambda self, file_path, **kwargs: ParsedDocument(
                text="本地兜底文本",
                metadata={"page_count": 1},
                parse_method="pymupdf",
            ),
        )

        def _boom(self: Any, path: Any, *, return_markdown: bool) -> ParsedDocument:
            raise RuntimeError("docling 没有可用的 OCR 后端")

        monkeypatch.setattr(LayoutBackend, "_parse_with_docling", _boom)

        parsed = LayoutBackend().parse_document(str(pdf))

        assert parsed.text == "本地兜底文本"
        assert parsed.parse_method == "pymupdf"
        assert "没有可用的 OCR 后端" in str((parsed.metadata or {})["layout_unavailable_reason"])
        assert parsed.coverage == ParseCoverage()


class TestPlatformOcrOptions:
    """非 macOS 的 OCR 后端运行期挑选：存在且能构造才用。"""

    def test_picks_first_constructible_candidate(self) -> None:
        fake_module = SimpleNamespace(RapidOcrOptions=_RapidOcrOptions, EasyOcrOptions=_RapidOcrOptions)

        assert isinstance(_platform_ocr_options(fake_module), _RapidOcrOptions)

    def test_skips_candidate_that_fails_to_construct(self) -> None:
        fake_module = SimpleNamespace(
            RapidOcrOptions=_TesseractOcrOptions,
            EasyOcrOptions=_RapidOcrOptions,
        )

        assert isinstance(_platform_ocr_options(fake_module), _RapidOcrOptions)

    def test_raises_with_candidates_listed_when_none_usable(self) -> None:
        fake_module = SimpleNamespace(TesseractOcrOptions=_TesseractOcrOptions)

        with pytest.raises(RuntimeError) as excinfo:
            _platform_ocr_options(fake_module)

        reason = str(excinfo.value)
        assert "TesseractOcrOptions: tesseract 未安装" in reason
        assert "RapidOcrOptions: 不存在" in reason


class TestLayoutEnvSelection:
    """设备与 OCR options 的 env 解析（默认保持历史行为）。"""

    def test_default_device_follows_platform(self, monkeypatch: Any) -> None:
        monkeypatch.delenv("FACHUAN_LAYOUT_DEVICE", raising=False)
        _linux(monkeypatch, docling_installed=True)
        assert layout_backend._layout_device_name() == "cpu"

        monkeypatch.setattr(sys, "platform", "darwin")
        assert layout_backend._layout_device_name() == "mps"

    def test_env_device_overrides_platform(self, monkeypatch: Any) -> None:
        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setenv("FACHUAN_LAYOUT_DEVICE", "CUDA")
        assert layout_backend._layout_device_name() == "cuda"

    def test_invalid_env_device_falls_back_to_platform(self, monkeypatch: Any) -> None:
        _linux(monkeypatch, docling_installed=True)
        monkeypatch.setenv("FACHUAN_LAYOUT_DEVICE", "tpu")
        assert layout_backend._layout_device_name() == "cpu"

    def test_default_ocr_option_name_follows_platform(self, monkeypatch: Any) -> None:
        monkeypatch.delenv("FACHUAN_LAYOUT_OCR", raising=False)
        _linux(monkeypatch, docling_installed=True)
        assert layout_backend._layout_ocr_option_name() == "auto"

        monkeypatch.setattr(sys, "platform", "darwin")
        assert layout_backend._layout_ocr_option_name() == "OcrMacOptions"

    def test_env_ocr_option_name_wins(self, monkeypatch: Any) -> None:
        _linux(monkeypatch, docling_installed=True)
        monkeypatch.setenv("FACHUAN_LAYOUT_OCR", "RapidOcrOptions")
        assert layout_backend._layout_ocr_option_name() == "RapidOcrOptions"

    def test_accelerator_device_maps_name_and_falls_back_to_cpu(self) -> None:
        class _Device:
            CPU = "cpu-member"
            MPS = "mps-member"

        assert layout_backend._accelerator_device(_Device, "mps") == "mps-member"
        # 本版 docling 没有 cuda 成员：退回 CPU，不让 env 把解析打成降级
        assert layout_backend._accelerator_device(_Device, "cuda") == "cpu-member"

    def test_ocr_options_for_explicit_name_and_unknown_name(self) -> None:
        class _RapidOcrOptions:
            pass

        fake_module = SimpleNamespace(RapidOcrOptions=_RapidOcrOptions)
        assert isinstance(layout_backend._ocr_options_for(fake_module, "RapidOcrOptions"), _RapidOcrOptions)

        with pytest.raises(RuntimeError, match="没有 OCR option"):
            layout_backend._ocr_options_for(fake_module, "NoSuchOptions")

    def test_ocr_options_auto_uses_platform_probe(self) -> None:
        class _RapidOcrOptions:
            pass

        fake_module = SimpleNamespace(RapidOcrOptions=_RapidOcrOptions)
        assert isinstance(layout_backend._ocr_options_for(fake_module, "auto"), _RapidOcrOptions)


class TestConverterCache:
    """进程级 DocumentConverter 缓存：同配置复用，env 变化重建。

    ``_build_docling_converter``（构造 DocumentConverter 的那一步，要加载模型）打桩计数，
    不 import 真 docling。
    """

    @pytest.fixture(autouse=True)
    def _clean_cache(self) -> Any:
        layout_backend.reset_docling_converter_cache()
        yield
        layout_backend.reset_docling_converter_cache()

    def _count_builds(self, monkeypatch: Any) -> list[tuple[str, str]]:
        calls: list[tuple[str, str]] = []

        def _fake_build(device_name: str, ocr_option_name: str) -> Any:
            calls.append((device_name, ocr_option_name))
            return SimpleNamespace(device=device_name, ocr=ocr_option_name)

        monkeypatch.setattr(layout_backend, "_build_docling_converter", _fake_build)
        return calls

    def test_two_backends_reuse_one_converter(self, monkeypatch: Any) -> None:
        _linux(monkeypatch, docling_installed=True)
        monkeypatch.delenv("FACHUAN_LAYOUT_DEVICE", raising=False)
        monkeypatch.delenv("FACHUAN_LAYOUT_OCR", raising=False)
        calls = self._count_builds(monkeypatch)

        first = LayoutBackend()._docling_converter()
        second = LayoutBackend()._docling_converter()

        assert first is second
        assert calls == [("cpu", "auto")]

    def test_device_env_change_rebuilds_converter(self, monkeypatch: Any) -> None:
        _linux(monkeypatch, docling_installed=True)
        monkeypatch.delenv("FACHUAN_LAYOUT_OCR", raising=False)
        monkeypatch.delenv("FACHUAN_LAYOUT_DEVICE", raising=False)
        calls = self._count_builds(monkeypatch)

        cpu_converter = LayoutBackend()._docling_converter()
        monkeypatch.setenv("FACHUAN_LAYOUT_DEVICE", "cuda")
        cuda_converter = LayoutBackend()._docling_converter()

        assert cuda_converter is not cpu_converter
        assert calls == [("cpu", "auto"), ("cuda", "auto")]

    def test_ocr_env_change_rebuilds_converter(self, monkeypatch: Any) -> None:
        _linux(monkeypatch, docling_installed=True)
        monkeypatch.delenv("FACHUAN_LAYOUT_DEVICE", raising=False)
        monkeypatch.delenv("FACHUAN_LAYOUT_OCR", raising=False)
        calls = self._count_builds(monkeypatch)

        LayoutBackend()._docling_converter()
        monkeypatch.setenv("FACHUAN_LAYOUT_OCR", "EasyOcrOptions")
        LayoutBackend()._docling_converter()

        assert calls == [("cpu", "auto"), ("cpu", "EasyOcrOptions")]

    def test_reset_cache_forces_rebuild(self, monkeypatch: Any) -> None:
        _linux(monkeypatch, docling_installed=True)
        monkeypatch.delenv("FACHUAN_LAYOUT_DEVICE", raising=False)
        monkeypatch.delenv("FACHUAN_LAYOUT_OCR", raising=False)
        calls = self._count_builds(monkeypatch)

        LayoutBackend()._docling_converter()
        layout_backend.reset_docling_converter_cache()
        LayoutBackend()._docling_converter()

        assert len(calls) == 2
