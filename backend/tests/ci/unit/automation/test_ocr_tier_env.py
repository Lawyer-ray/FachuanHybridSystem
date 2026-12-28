"""本地 OCR 档位（``FACHUAN_OCR_TIER``）：默认仍 PP-OCRv5 server，切档只换模型。

背景：``use_v5=True`` 的 PP-OCRv5 server 实测 rec 占 81–90% 墙钟，同线程比 RapidOCR
自带默认档 PP-OCRv6 small 慢 25–36×；三档都没做过真实扫描页精度抽测，所以档位收敛
成一个 env —— 默认不变（v5_server = 现行行为），把「换档」从改源码变成改配置。
"""

from __future__ import annotations

import logging
from typing import Any
from unittest.mock import patch

import pytest

from apps.automation.services.ocr import ocr_service
from apps.automation.services.ocr.ocr_service import (
    OCR_TIER_V5_MOBILE,
    OCR_TIER_V5_SERVER,
    OCR_TIER_V6_SMALL,
    OCRService,
    get_ocr_engine,
    resolve_ocr_tier,
)

_TIER_ENV = "FACHUAN_OCR_TIER"
_DET_PARAM_ENVS = ("FACHUAN_OCR_BOX_THRESH", "FACHUAN_OCR_UNCLIP_RATIO", "FACHUAN_OCR_THRESH")


@pytest.fixture
def no_tier_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """清掉所有会改变档位/构造参数的 env，测试只看自己要设的那一个。"""
    for name in (_TIER_ENV, "FACHUAN_OCR_THREADS", *_DET_PARAM_ENVS):
        monkeypatch.delenv(name, raising=False)


class TestResolveOcrTier:
    def test_default_tier_is_v5_server_when_env_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(_TIER_ENV, raising=False)
        spec = resolve_ocr_tier()
        assert spec.name == OCR_TIER_V5_SERVER
        assert spec.use_v5 is True
        assert (spec.ocr_version, spec.model_type) == ("PP-OCRv5", "server")

    def test_v6_small_maps_to_use_v5_false(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(_TIER_ENV, "v6_small")
        spec = resolve_ocr_tier()
        assert spec.name == OCR_TIER_V6_SMALL
        assert spec.use_v5 is False
        # 不传 Det/Rec params → 沿用 RapidOCR 自带默认模型（PP-OCRv6 small）
        assert (spec.ocr_version, spec.model_type) == (None, None)

    def test_v5_mobile_tier(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(_TIER_ENV, " V5_MOBILE ")
        spec = resolve_ocr_tier()
        assert spec.name == OCR_TIER_V5_MOBILE
        assert (spec.ocr_version, spec.model_type) == ("PP-OCRv5", "mobile")

    def test_unknown_tier_falls_back_to_default_with_warning(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setenv(_TIER_ENV, "v9_nonexistent")
        with caplog.at_level(logging.WARNING, logger=ocr_service.logger.name):
            assert resolve_ocr_tier().name == OCR_TIER_V5_SERVER
        assert "v9_nonexistent" in caplog.text

    def test_explicit_bool_wins_over_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """pdf_splitting / image_rotation 传的显式 ``use_v5`` 不受 env 影响。"""
        monkeypatch.setenv(_TIER_ENV, "v6_small")
        assert resolve_ocr_tier(True).name == OCR_TIER_V5_SERVER
        assert resolve_ocr_tier(False).name == OCR_TIER_V6_SMALL


class TestOCRServiceTier:
    def test_default_service_follows_env_tier(self, no_tier_env: None) -> None:
        svc = OCRService()
        assert svc.tier.name == OCR_TIER_V5_SERVER
        assert svc.use_v5 is True

    def test_v6_small_service_use_v5_false(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(_TIER_ENV, "v6_small")
        svc = OCRService()
        assert svc.tier.name == OCR_TIER_V6_SMALL
        assert svc.use_v5 is False

    def test_explicit_use_v5_wins_over_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(_TIER_ENV, "v6_small")
        assert OCRService(use_v5=True).tier.name == OCR_TIER_V5_SERVER

    def test_lazy_engine_requested_by_tier_name(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """懒加载拿引擎时传的是档位名（v5_mobile 不会被当成 v5_server）。"""
        monkeypatch.setenv(_TIER_ENV, "v5_mobile")
        svc = OCRService(provider="local")
        engine = object()
        with patch("apps.automation.services.ocr.ocr_service.get_ocr_engine", return_value=engine) as get_engine:
            assert svc.ocr is engine
        get_engine.assert_called_once_with(OCR_TIER_V5_MOBILE)


class TestGetOcrEnginePerTier:
    def _patch_build(self, monkeypatch: pytest.MonkeyPatch) -> list[str]:
        """替掉真实构造（不建 ONNX 会话），只记下建了哪几档。"""
        built: list[str] = []

        def fake_build(spec: Any) -> object:
            built.append(spec.name)
            return object()

        monkeypatch.setattr(ocr_service, "_ocr_engine_cache", {})
        monkeypatch.setattr(ocr_service, "_build_ocr_engine", fake_build)
        return built

    def test_engine_cache_bucketed_by_tier_name(self, no_tier_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
        """默认档与显式 True 同桶，与 False 分桶：fast/accurate 不会串用同一引擎。"""
        built = self._patch_build(monkeypatch)
        default_engine = get_ocr_engine()
        assert get_ocr_engine(True) is default_engine
        assert get_ocr_engine(False) is not default_engine
        assert built == [OCR_TIER_V5_SERVER, OCR_TIER_V6_SMALL]

    def test_env_tier_drives_default_engine(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(_TIER_ENV, "v5_mobile")
        built = self._patch_build(monkeypatch)
        assert get_ocr_engine() is get_ocr_engine(OCR_TIER_V5_MOBILE)
        assert built == [OCR_TIER_V5_MOBILE]

    def test_build_ocr_engine_params_per_tier(
        self, no_tier_env: None, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        """v5_server 传 PP-OCRv5 server、v5_mobile 传 mobile、v6_small 只设线程数。"""
        rapidocr = pytest.importorskip("rapidocr")
        built: list[dict[str, Any]] = []

        class _FakeRapidOCR:
            """替身：只记下 params，不加载模型文件。"""

            def __init__(self, params: dict[str, Any] | None = None) -> None:
                built.append(dict(params or {}))

        # 直接写模块 __dict__：rapidocr.__getattr__("RapidOCR") 会懒导入 rapidocr.main → omegaconf/ruamel，
        # 整套 unit 跑时曾因 yaml constructor 被其他测试污染而抛 ConstructorError；
        # 写 __dict__ 让 `from rapidocr import RapidOCR` 直接命中替身，不触发懒导入。
        monkeypatch.setitem(rapidocr.__dict__, "RapidOCR", _FakeRapidOCR)
        with caplog.at_level(logging.INFO, logger=ocr_service.logger.name):
            for tier in (OCR_TIER_V5_SERVER, OCR_TIER_V5_MOBILE, OCR_TIER_V6_SMALL):
                ocr_service._build_ocr_engine(resolve_ocr_tier(tier))

        v5_server, v5_mobile, v6_small = built
        assert v5_server["Det.ocr_version"] == rapidocr.OCRVersion.PPOCRV5
        assert v5_server["Det.model_type"] == rapidocr.ModelType.SERVER
        assert v5_server["Rec.ocr_version"] == rapidocr.OCRVersion.PPOCRV5
        assert v5_server["Rec.model_type"] == rapidocr.ModelType.SERVER
        assert v5_mobile["Det.model_type"] == rapidocr.ModelType.MOBILE
        assert v5_mobile["Rec.model_type"] == rapidocr.ModelType.MOBILE
        assert not [key for key in v6_small if key.startswith(("Det.", "Rec."))]
        assert all("EngineConfig.onnxruntime.intra_op_num_threads" in params for params in built)

        # 日志里报的档位名必须与实际加载的一致（过去 v6 small 被写成 PP-OCRv4）
        assert "PP-OCRv5 server" in caplog.text
        assert "PP-OCRv5 mobile" in caplog.text
        assert "PP-OCRv6 small" in caplog.text
        assert "PP-OCRv4" not in caplog.text
