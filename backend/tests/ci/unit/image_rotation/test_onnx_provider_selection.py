"""ONNX 方向分类器 ExecutionProvider 选择与 CoreML 回落测试。"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

from apps.image_rotation.services.orientation.onnx_service import ONNXOrientationService, _select_onnx_providers

ENV_KEY = "FACHUAN_ONNX_ORIENTATION_EP"


def _mock_ort(available: object) -> MagicMock:
    ort = MagicMock()
    ort.get_available_providers.return_value = available
    return ort


class TestSelectOnnxProviders:
    def test_select_providers_auto_darwin_with_coreml(self, monkeypatch, tmp_path):
        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.delenv(ENV_KEY, raising=False)
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        providers = _select_onnx_providers(_mock_ort(["CoreMLExecutionProvider", "CPUExecutionProvider"]))

        assert providers[0][0] == "CoreMLExecutionProvider"
        options = providers[0][1]
        assert options["ModelCacheDirectory"].startswith(str(tmp_path))
        assert options["MLComputeUnits"] == "ALL"
        assert providers[1] == ("CPUExecutionProvider", {})
        assert (tmp_path / "Library" / "Caches" / "FachuanHybridSystem" / "coreml").is_dir()

    def test_select_providers_auto_non_darwin_cpu(self, monkeypatch, tmp_path):
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.delenv(ENV_KEY, raising=False)
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        providers = _select_onnx_providers(_mock_ort(["CoreMLExecutionProvider", "CPUExecutionProvider"]))

        assert providers == ["CPUExecutionProvider"]
        assert not (tmp_path / "Library").exists()

    def test_select_providers_cpu_forced_by_env(self, monkeypatch, tmp_path):
        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.setenv(ENV_KEY, "cpu")
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        providers = _select_onnx_providers(_mock_ort(["CoreMLExecutionProvider", "CPUExecutionProvider"]))

        assert providers == ["CPUExecutionProvider"]
        assert not (tmp_path / "Library").exists()

    def test_select_providers_magicmock_avail_not_list(self, monkeypatch, tmp_path):
        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.delenv(ENV_KEY, raising=False)
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        providers = _select_onnx_providers(MagicMock())

        assert providers == ["CPUExecutionProvider"]
        assert not (tmp_path / "Library").exists()

    def test_select_providers_darwin_without_coreml_cpu(self, monkeypatch, tmp_path):
        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.delenv(ENV_KEY, raising=False)
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        providers = _select_onnx_providers(_mock_ort(["CPUExecutionProvider"]))

        assert providers == ["CPUExecutionProvider"]


class TestSessionCoreMLFallback:
    def test_session_coreml_failure_falls_back_to_cpu(self, monkeypatch, tmp_path):
        monkeypatch.setattr(sys, "platform", "darwin")
        monkeypatch.delenv(ENV_KEY, raising=False)
        monkeypatch.setattr(Path, "home", lambda: tmp_path)

        model_file = tmp_path / "model.onnx"
        model_file.write_bytes(b"fake-onnx")

        mock_ort = MagicMock()
        mock_ort.get_available_providers.return_value = ["CoreMLExecutionProvider", "CPUExecutionProvider"]
        fallback_session = MagicMock()
        mock_ort.InferenceSession.side_effect = [RuntimeError("coreml boom"), fallback_session]

        svc = ONNXOrientationService(model_path=str(model_file))
        with patch.dict(sys.modules, {"onnxruntime": mock_ort}):
            assert svc.session is fallback_session

        calls = mock_ort.InferenceSession.call_args_list
        assert len(calls) == 2
        first_providers = calls[0].kwargs["providers"]
        assert first_providers[0][0] == "CoreMLExecutionProvider"
        assert calls[1].kwargs["providers"] == ["CPUExecutionProvider"]
