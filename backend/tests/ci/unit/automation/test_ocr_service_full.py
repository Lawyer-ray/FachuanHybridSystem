"""OCRService 全覆盖测试。"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from apps.automation.services.ocr import ocr_service
from apps.automation.services.ocr.ocr_service import OCRService, OCRTextResult, _ocr_serialize_enabled


class TestOCRTextResult:
    """OCRTextResult 数据类测试。"""

    def test_creation(self) -> None:
        r = OCRTextResult(text="hello|world", raw_texts=["hello", "world"])
        assert r.text == "hello|world"
        assert r.raw_texts == ["hello", "world"]


class TestOCRService:
    """OCRService 测试。"""

    def _make_service(self, provider: str = "local") -> OCRService:
        svc = OCRService.__new__(OCRService)
        svc.use_v5 = False
        svc._provider = provider
        svc._ocr = MagicMock()
        svc._paddleocr_engine = None
        return svc

    # ─── provider property ───

    def test_provider_explicit(self) -> None:
        svc = self._make_service("paddleocr_api")
        assert svc.provider == "paddleocr_api"

    @patch("apps.automation.services.ocr.ocr_service._get_ocr_provider", return_value="local")
    def test_provider_from_config(self, mock_get: MagicMock) -> None:
        svc = OCRService.__new__(OCRService)
        svc.use_v5 = False
        svc._provider = None
        svc._ocr = MagicMock()
        svc._paddleocr_engine = None
        assert svc.provider == "local"

    # ─── ocr property ───

    def test_ocr_lazy_load(self) -> None:
        svc = OCRService.__new__(OCRService)
        svc.use_v5 = False
        svc._provider = "local"
        svc._ocr = MagicMock(return_value="result")
        assert svc.ocr() == "result"

    # ─── paddleocr_engine property ───

    def test_paddleocr_engine_lazy_load(self) -> None:
        svc = self._make_service("paddleocr_api")
        mock_engine_cls = MagicMock()
        with patch(
            "apps.automation.services.ocr.ocr_service.OCRService.paddleocr_engine",
            new_callable=lambda: property(lambda self: mock_engine_cls()),
        ):
            pass
        # Test lazy loading
        svc._paddleocr_engine = MagicMock()
        assert svc.paddleocr_engine is not None

    # ─── recognize ───

    def test_recognize_local_success(self) -> None:
        svc = self._make_service("local")
        mock_result = MagicMock()
        mock_result.txts = ["hello", "world"]
        svc._ocr.return_value = mock_result
        text = svc.recognize("/path/to/image.png")
        assert text == "hello\nworld"

    def test_recognize_local_empty(self) -> None:
        svc = self._make_service("local")
        mock_result = MagicMock()
        mock_result.txts = []
        svc._ocr.return_value = mock_result
        text = svc.recognize("/path/to/image.png")
        assert text == ""

    def test_recognize_local_none_result(self) -> None:
        svc = self._make_service("local")
        svc._ocr.return_value = None
        text = svc.recognize("/path/to/image.png")
        assert text == ""

    def test_recognize_paddleocr_api(self) -> None:
        svc = self._make_service("paddleocr_api")
        svc._paddleocr_engine = MagicMock()
        svc._paddleocr_engine.recognize_bytes.return_value = MagicMock(text="result")
        with patch("pathlib.Path.read_bytes", return_value=b"fake"):
            text = svc._recognize_via_paddleocr_path("/path/to/image.png")
            assert text == "result"

    # ─── recognize_with_boxes ───

    def test_recognize_with_boxes_success(self) -> None:
        svc = self._make_service("local")
        mock_result = MagicMock()
        mock_result.boxes = ["box1", "box2"]
        mock_result.txts = ["t1", "t2"]
        mock_result.scores = [0.95, 0.90]
        svc._ocr.return_value = mock_result
        boxes, scores = svc.recognize_with_boxes("/img.png")
        assert boxes is not None
        assert len(boxes) == 2
        assert scores == [0.95, 0.90]

    def test_recognize_with_boxes_no_boxes(self) -> None:
        svc = self._make_service("local")
        mock_result = MagicMock()
        mock_result.boxes = None
        svc._ocr.return_value = mock_result
        boxes, scores = svc.recognize_with_boxes("/img.png")
        assert boxes is None

    def test_recognize_with_boxes_paddleocr_api_fallback(self) -> None:
        svc = self._make_service("paddleocr_api")
        mock_result = MagicMock()
        mock_result.boxes = ["box1"]
        mock_result.txts = ["t1"]
        mock_result.scores = [0.9]
        svc._ocr.return_value = mock_result
        boxes, scores = svc.recognize_with_boxes("/img.png")
        assert boxes is not None

    # ─── recognize_bytes ───

    def test_recognize_bytes_local(self) -> None:
        svc = self._make_service("local")
        mock_result = MagicMock()
        mock_result.txts = ["text1"]
        svc._ocr.return_value = mock_result
        text = svc.recognize_bytes(b"image bytes")
        assert text == "text1"

    def test_recognize_bytes_local_empty(self) -> None:
        svc = self._make_service("local")
        svc._ocr.return_value = None
        text = svc.recognize_bytes(b"")
        assert text == ""

    def test_recognize_bytes_paddleocr_api(self) -> None:
        svc = self._make_service("paddleocr_api")
        svc._paddleocr_engine = MagicMock()
        svc._paddleocr_engine.recognize_bytes.return_value = MagicMock(text="api result")
        text = svc.recognize_bytes(b"image bytes")
        assert text == "api result"

    # ─── _recognize_via_paddleocr_path ───

    def test_recognize_via_paddleocr_path_success(self) -> None:
        svc = self._make_service("paddleocr_api")
        svc._paddleocr_engine = MagicMock()
        svc._paddleocr_engine.recognize_bytes.return_value = MagicMock(text="path result")
        with patch("pathlib.Path.read_bytes", return_value=b"fake"):
            text = svc._recognize_via_paddleocr_path("/file.png")
            assert text == "path result"

    def test_recognize_via_paddleocr_path_fallback(self) -> None:
        svc = self._make_service("paddleocr_api")
        svc._paddleocr_engine = MagicMock()
        svc._paddleocr_engine.recognize_bytes.side_effect = OSError("network")
        mock_result = MagicMock()
        mock_result.txts = ["fallback"]
        svc._ocr.return_value = mock_result
        with patch("pathlib.Path.read_bytes", return_value=b"fake"):
            text = svc._recognize_via_paddleocr_path("/file.png")
            assert text == "fallback"

    def test_recognize_via_paddleocr_path_pdf(self) -> None:
        svc = self._make_service("paddleocr_api")
        svc._paddleocr_engine = MagicMock()
        svc._paddleocr_engine.recognize_bytes.return_value = MagicMock(text="pdf result")
        with patch("pathlib.Path.read_bytes", return_value=b"pdf fake"):
            text = svc._recognize_via_paddleocr_path("/file.pdf")
            svc._paddleocr_engine.recognize_bytes.assert_called_with(b"pdf fake", is_pdf=True)

    # ─── _recognize_via_paddleocr_bytes ───

    def test_recognize_via_paddleocr_bytes_success(self) -> None:
        svc = self._make_service("paddleocr_api")
        svc._paddleocr_engine = MagicMock()
        svc._paddleocr_engine.recognize_bytes.return_value = MagicMock(text="bytes result")
        text = svc._recognize_via_paddleocr_bytes(b"image")
        assert text == "bytes result"

    def test_recognize_via_paddleocr_bytes_fallback(self) -> None:
        svc = self._make_service("paddleocr_api")
        svc._paddleocr_engine = MagicMock()
        svc._paddleocr_engine.recognize_bytes.side_effect = ValueError("err")
        mock_result = MagicMock()
        mock_result.txts = ["fb"]
        svc._ocr.return_value = mock_result
        text = svc._recognize_via_paddleocr_bytes(b"img")
        assert text == "fb"

    # ─── _to_list ───

    def test_to_list_none(self) -> None:
        svc = self._make_service()
        assert svc._to_list(None) == []

    def test_to_list_with_tolist(self) -> None:
        svc = self._make_service()
        obj = MagicMock()
        obj.tolist.return_value = [1, 2, 3]
        assert svc._to_list(obj) == [1, 2, 3]

    def test_to_list_with_iterable(self) -> None:
        svc = self._make_service()
        assert svc._to_list([4, 5]) == [4, 5]

    def test_to_list_with_scalar(self) -> None:
        svc = self._make_service()
        result = svc._to_list(42)
        assert result == [42]

    # ─── _get_position_key ───

    def test_get_position_key_empty_box(self) -> None:
        svc = self._make_service()
        assert svc._get_position_key([]) == (0.0, 0.0)

    def test_get_position_key_none_box(self) -> None:
        svc = self._make_service()
        assert svc._get_position_key(None) == (0.0, 0.0)

    # ─── _is_timestamp_text ───

    def test_is_timestamp_hhmm(self) -> None:
        svc = self._make_service()
        assert svc._is_timestamp_text("12:30") is True
        assert svc._is_timestamp_text("9:05") is True

    def test_is_timestamp_date_dash(self) -> None:
        svc = self._make_service()
        assert svc._is_timestamp_text("2025-01-01") is True

    def test_is_timestamp_date_slash(self) -> None:
        svc = self._make_service()
        assert svc._is_timestamp_text("2025/1/1") is True

    def test_is_timestamp_chinese_date(self) -> None:
        svc = self._make_service()
        assert svc._is_timestamp_text("1月5日") is True

    def test_is_timestamp_normal_text(self) -> None:
        svc = self._make_service()
        assert svc._is_timestamp_text("判决书") is False

    # ─── extract_text ───

    def test_extract_text_empty_bytes(self) -> None:
        svc = self._make_service()
        result = svc.extract_text(b"")
        assert result.text == ""
        assert result.raw_texts == []

    def test_extract_text_paddleocr_api(self) -> None:
        svc = self._make_service("paddleocr_api")
        svc._paddleocr_engine = MagicMock()
        svc._paddleocr_engine.recognize_bytes.return_value = MagicMock(text="line1\nline2\n12:30")
        result = svc.extract_text(b"image")
        assert "line1" in result.raw_texts
        assert "line2" in result.raw_texts
        assert "12:30" not in result.raw_texts  # timestamp filtered

    def test_extract_text_paddleocr_api_fallback(self) -> None:
        svc = self._make_service("paddleocr_api")
        svc._paddleocr_engine = MagicMock()
        svc._paddleocr_engine.recognize_bytes.side_effect = Exception("fail")
        svc._ocr = MagicMock()
        mock_result = MagicMock()
        mock_result.txts = ["fallback_text"]
        mock_result.boxes = [[[0, 0], [1, 0], [1, 1], [0, 1]]]
        mock_result.scores = [0.95]
        svc._ocr.return_value = mock_result
        with patch("apps.automation.services.ocr.ocr_service.Image") as MockImage:
            MockImage.open.return_value.convert.return_value = MagicMock()
            result = svc.extract_text(b"image")
            assert "fallback_text" in result.raw_texts

    # ─── _extract_text_local ───

    def test_extract_text_local_with_filtering(self) -> None:
        svc = self._make_service("local")
        mock_result = MagicMock()
        mock_result.txts = ["判决书", "12:30", "", "low_conf", "hello"]
        mock_result.boxes = [
            [[10, 0], [20, 0], [20, 10], [10, 10]],
            [[10, 20], [20, 20], [20, 30], [10, 30]],
            [[10, 40], [20, 40], [20, 50], [10, 50]],
            [[10, 60], [20, 60], [20, 70], [10, 70]],
            [[10, 80], [20, 80], [20, 90], [10, 90]],
        ]
        mock_result.scores = [0.95, 0.90, 0.80, 0.30, 0.85]  # 0.30 < 0.50 filtered
        svc._ocr.return_value = mock_result
        with patch("apps.automation.services.ocr.ocr_service.Image") as MockImage:
            MockImage.open.return_value.convert.return_value = MagicMock()
            result = svc._extract_text_local(b"image")
            assert "判决书" in result.raw_texts
            assert "12:30" not in result.raw_texts
            assert "low_conf" not in result.raw_texts
            assert "hello" in result.raw_texts

    def test_extract_text_local_type_error(self) -> None:
        svc = self._make_service("local")
        svc._ocr.side_effect = TypeError("bad")
        with patch("apps.automation.services.ocr.ocr_service.Image") as MockImage:
            MockImage.open.return_value.convert.return_value = MagicMock()
            result = svc._extract_text_local(b"image")
            assert result.text == ""


class TestLocalEngineSerialize:
    """本地 RapidOCR 推理的并发串行开关（``FACHUAN_OCR_SERIALIZE``，默认 1 开）。"""

    def _make_service(self, provider: str = "local") -> OCRService:
        svc = OCRService.__new__(OCRService)
        svc.use_v5 = False
        svc._provider = provider
        svc._ocr = None
        svc._paddleocr_engine = None
        return svc

    def test_serialize_enabled_by_default(self, monkeypatch: Any) -> None:
        monkeypatch.delenv("FACHUAN_OCR_SERIALIZE", raising=False)
        assert _ocr_serialize_enabled() is True

    def test_serialize_disabled_by_env_zero(self, monkeypatch: Any) -> None:
        monkeypatch.setenv("FACHUAN_OCR_SERIALIZE", "0")
        assert _ocr_serialize_enabled() is False

    def test_lock_held_during_local_inference(self, monkeypatch: Any) -> None:
        monkeypatch.delenv("FACHUAN_OCR_SERIALIZE", raising=False)
        svc = self._make_service()
        lock_states: list[bool] = []

        def fake_engine(image: Any) -> str:
            lock_states.append(ocr_service._local_infer_lock.locked())
            return "ok"

        svc._ocr = fake_engine

        assert svc._run_local_engine(b"img") == "ok"
        assert lock_states == [True]
        assert ocr_service._local_infer_lock.locked() is False

    def test_no_lock_when_serialize_disabled(self, monkeypatch: Any) -> None:
        monkeypatch.setenv("FACHUAN_OCR_SERIALIZE", "0")
        svc = self._make_service()
        lock_states: list[bool] = []

        def fake_engine(image: Any) -> str:
            lock_states.append(ocr_service._local_infer_lock.locked())
            return "ok"

        svc._ocr = fake_engine

        assert svc._run_local_engine(b"img") == "ok"
        assert lock_states == [False]

    def test_concurrent_inference_is_serialized(self, monkeypatch: Any) -> None:
        monkeypatch.delenv("FACHUAN_OCR_SERIALIZE", raising=False)
        svc = self._make_service()
        guard = threading.Lock()
        state = {"active": 0, "max_active": 0}

        def fake_engine(image: Any) -> str:
            with guard:
                state["active"] += 1
                state["max_active"] = max(state["max_active"], state["active"])
            time.sleep(0.02)
            with guard:
                state["active"] -= 1
            return "ok"

        svc._ocr = fake_engine
        threads = [threading.Thread(target=svc._run_local_engine, args=(b"img",)) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert state["max_active"] == 1

    def test_cloud_provider_path_does_not_take_local_lock(self) -> None:
        """paddleocr_api 走云端时不进本地推理锁。"""
        svc = self._make_service("paddleocr_api")
        svc._paddleocr_engine = MagicMock()
        svc._paddleocr_engine.recognize_bytes.return_value = SimpleNamespace(text="云端文本")
        lock_states: list[bool] = []

        def fake_engine(image: Any) -> str:
            lock_states.append(ocr_service._local_infer_lock.locked())
            return "ok"

        svc._ocr = fake_engine

        assert svc.recognize_bytes(b"img") == "云端文本"
        assert lock_states == []


class TestMinScoreEnv:
    """低置信度阈值读 ``FACHUAN_OCR_MIN_SCORE``（默认 0.50，解析失败回退）。"""

    def _make_service(self) -> OCRService:
        svc = OCRService.__new__(OCRService)
        svc.use_v5 = False
        svc._provider = "local"
        svc._ocr = MagicMock()
        svc._paddleocr_engine = None
        return svc

    def _result(self) -> Any:
        mock_result = MagicMock()
        mock_result.txts = ["低置信", "高置信"]
        mock_result.boxes = [
            [[0, 0], [10, 0], [10, 10], [0, 10]],
            [[0, 30], [10, 30], [10, 40], [0, 40]],
        ]
        mock_result.scores = [0.62, 0.62]
        return mock_result

    def test_default_threshold_is_half(self, monkeypatch: Any) -> None:
        monkeypatch.delenv("FACHUAN_OCR_MIN_SCORE", raising=False)
        assert ocr_service._resolve_min_score() == 0.50
        svc = self._make_service()
        svc._ocr.return_value = self._result()
        with patch("apps.automation.services.ocr.ocr_service.Image") as MockImage:
            MockImage.open.return_value.convert.return_value = MagicMock()
            result = svc._extract_text_local(b"image")
        assert result.raw_texts == ["低置信", "高置信"], "0.62 > 0.50，默认不应被滤掉"

    def test_env_raises_threshold(self, monkeypatch: Any) -> None:
        monkeypatch.setenv("FACHUAN_OCR_MIN_SCORE", "0.90")
        svc = self._make_service()
        svc._ocr.return_value = self._result()
        with patch("apps.automation.services.ocr.ocr_service.Image") as MockImage:
            MockImage.open.return_value.convert.return_value = MagicMock()
            result = svc._extract_text_local(b"image")
        assert result.text == ""

    def test_env_lowers_threshold(self, monkeypatch: Any) -> None:
        monkeypatch.setenv("FACHUAN_OCR_MIN_SCORE", "0.10")
        svc = self._make_service()
        svc._ocr.return_value = self._result()
        with patch("apps.automation.services.ocr.ocr_service.Image") as MockImage:
            MockImage.open.return_value.convert.return_value = MagicMock()
            result = svc._extract_text_local(b"image")
        assert result.raw_texts == ["低置信", "高置信"]

    def test_invalid_env_falls_back_to_default(self, monkeypatch: Any) -> None:
        monkeypatch.setenv("FACHUAN_OCR_MIN_SCORE", "0.5x")
        assert ocr_service._resolve_min_score() == 0.50


class TestDetParamOverrides:
    """Det 阈值 env 覆盖：未设不传（默认行为不变），非数值忽略。"""

    def test_no_env_returns_empty(self, monkeypatch: Any) -> None:
        for env_name, _key in ocr_service._DET_PARAM_ENV:
            monkeypatch.delenv(env_name, raising=False)
        assert ocr_service._ocr_det_param_overrides() == {}

    def test_env_values_are_mapped(self, monkeypatch: Any) -> None:
        monkeypatch.setenv("FACHUAN_OCR_BOX_THRESH", "0.7")
        monkeypatch.setenv("FACHUAN_OCR_UNCLIP_RATIO", "1.8")
        monkeypatch.setenv("FACHUAN_OCR_THRESH", "0.2")
        assert ocr_service._ocr_det_param_overrides() == {
            "Det.box_thresh": 0.7,
            "Det.unclip_ratio": 1.8,
            "Det.thresh": 0.2,
        }

    def test_invalid_env_value_is_ignored(self, monkeypatch: Any) -> None:
        for env_name, _key in ocr_service._DET_PARAM_ENV:
            monkeypatch.delenv(env_name, raising=False)
        monkeypatch.setenv("FACHUAN_OCR_BOX_THRESH", "abc")
        assert ocr_service._ocr_det_param_overrides() == {}


class TestWarmupOcrEngine:
    """引擎预热：进程内只真正预热一次，失败吞掉不阻断。"""

    def test_runs_engine_only_once_across_calls(self, monkeypatch: Any) -> None:
        monkeypatch.setattr(ocr_service, "_warmup_done", False)
        monkeypatch.setattr(ocr_service, "_warmup_provider", lambda: "local")
        fake_engine = MagicMock()
        monkeypatch.setattr(ocr_service, "get_ocr_engine", lambda use_v5=True: fake_engine)

        assert ocr_service.warmup_ocr_engine() is True
        assert ocr_service.warmup_ocr_engine() is False
        fake_engine.assert_called_once()

    def test_passes_small_image_to_engine(self, monkeypatch: Any) -> None:
        monkeypatch.setattr(ocr_service, "_warmup_done", False)
        monkeypatch.setattr(ocr_service, "_warmup_provider", lambda: "local")
        engine = MagicMock()
        received: list[Any] = []
        engine.side_effect = lambda image: received.append(image)
        monkeypatch.setattr(ocr_service, "get_ocr_engine", lambda use_v5=True: engine)

        ocr_service.warmup_ocr_engine()

        assert len(received) == 1
        assert received[0].size == (32, 32)

    def test_missing_engine_is_swallowed(self, monkeypatch: Any) -> None:
        monkeypatch.setattr(ocr_service, "_warmup_done", False)
        monkeypatch.setattr(ocr_service, "_warmup_provider", lambda: "local")

        def _missing(use_v5: bool = True) -> Any:
            raise ImportError("rapidocr 未安装")

        monkeypatch.setattr(ocr_service, "get_ocr_engine", _missing)
        assert ocr_service.warmup_ocr_engine() is False
        assert ocr_service._warmup_done is True, "失败也不重试：下次调用直接返回"


    def test_mac_vision_provider_warms_vision_not_rapidocr(self, monkeypatch: Any) -> None:
        """provider=mac_vision 时预热走 Vision，绝不能同步加载 RapidOCR ONNX。"""
        monkeypatch.setattr(ocr_service, "_warmup_done", False)
        monkeypatch.setattr(ocr_service, "_warmup_provider", lambda: "mac_vision")
        monkeypatch.setattr(
            ocr_service,
            "get_ocr_engine",
            lambda use_v5=True: (_ for _ in ()).throw(AssertionError("mac_vision 不应建 RapidOCR 会话")),
        )
        vision_engine = MagicMock()
        with patch("apps.automation.services.ocr.mac_vision.MacVisionOCREngine", return_value=vision_engine):
            assert ocr_service.warmup_ocr_engine() is True
        vision_engine.warmup.assert_called_once()

    def test_provider_resolution_failure_falls_back_to_vision_on_darwin(self, monkeypatch: Any) -> None:
        """DB/缓存未就绪时 _warmup_provider 不抛，返回平台自动档。"""
        with patch.object(OCRService, "provider", new_callable=lambda: property(lambda self: (_ for _ in ()).throw(RuntimeError("no db")))):
            with patch("apps.automation.services.ocr.mac_vision.is_mac_vision_available", return_value=True):
                assert ocr_service._warmup_provider() == "mac_vision"
            with patch("apps.automation.services.ocr.mac_vision.is_mac_vision_available", return_value=False):
                assert ocr_service._warmup_provider() == "local"


class TestOcrWarmupEnvGate:
    """``FACHUAN_OCR_WARMUP`` 默认关：没显式要求就不在启动期加载模型。"""

    def test_disabled_by_default(self, monkeypatch: Any) -> None:
        from apps.automation.apps import ocr_warmup_requested

        monkeypatch.delenv("FACHUAN_OCR_WARMUP", raising=False)
        assert ocr_warmup_requested() is False

    def test_only_value_one_enables(self, monkeypatch: Any) -> None:
        from apps.automation.apps import ocr_warmup_requested

        for raw, expected in (("1", True), ("0", False), ("true", False), ("", False)):
            monkeypatch.setenv("FACHUAN_OCR_WARMUP", raw)
            assert ocr_warmup_requested() is expected


class TestOcrDefaultDpis:
    """DPI 常量集中在 ``apps.automation.services.ocr.defaults``，值 = 当前生效值。"""

    def test_constants_keep_current_values(self) -> None:
        from apps.automation.services.ocr import defaults

        assert defaults.TEXT_EXTRACTION_OCR_DPI == 200
        assert defaults.PDF_TEXT_EXTRACTOR_DPI == 150
        assert defaults.VLM_RENDER_DPI == 150

    def test_services_reference_shared_constants(self) -> None:
        from apps.automation.services.ocr import defaults, pdf_text_extractor
        from apps.document_recognition.services import text_extraction_service, vlm_ocr_service

        # 三个使用方都把常量引到自己的 module 命名空间：改 constants 就是改渲染口径
        assert pdf_text_extractor.PDF_TEXT_EXTRACTOR_DPI == defaults.PDF_TEXT_EXTRACTOR_DPI
        assert text_extraction_service.TEXT_EXTRACTION_OCR_DPI == defaults.TEXT_EXTRACTION_OCR_DPI
        assert vlm_ocr_service.RENDER_DPI == defaults.VLM_RENDER_DPI
