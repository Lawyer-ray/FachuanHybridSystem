"""OCRService.provider 缓存：首次解析后不再重复读 SystemConfig，并发首访也只解析一次。

背景：``provider`` 过去每次访问都调 ``_get_ocr_provider()``（一次 SystemConfig 查询），
即每页一次；``image_rotation.job_service.arun_ocr`` 现在用线程池并发识别多页，
于是多线程还会同时触发解析。
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch

from apps.automation.services.ocr.ocr_service import OCRService

_GET_PROVIDER = "apps.automation.services.ocr.ocr_service._get_ocr_provider"
_GET_ENGINE = "apps.automation.services.ocr.ocr_service.get_ocr_engine"


def test_provider_resolved_once_across_repeated_access() -> None:
    svc = OCRService(use_v5=False)
    with patch(_GET_PROVIDER, return_value="local") as mock_get:
        assert [svc.provider for _ in range(3)] == ["local", "local", "local"]
    mock_get.assert_called_once()


def test_explicit_provider_skips_config_read() -> None:
    svc = OCRService(use_v5=False, provider="paddleocr_api")
    with patch(_GET_PROVIDER, return_value="local") as mock_get:
        assert svc.provider == "paddleocr_api"
    mock_get.assert_not_called()


def test_recognize_bytes_resolves_provider_once_with_mock_engine() -> None:
    svc = OCRService(use_v5=False)
    engine = MagicMock()
    engine.return_value = MagicMock(txts=["第一页", "第二页"])
    with (
        patch(_GET_PROVIDER, return_value="local") as mock_get,
        patch(_GET_ENGINE, return_value=engine),
    ):
        texts = [svc.recognize_bytes(b"page") for _ in range(3)]

    assert texts == ["第一页\n第二页"] * 3
    assert engine.call_count == 3  # 引擎每条都真的跑，只是 provider 不再重解析
    mock_get.assert_called_once()


def test_concurrent_first_access_resolves_provider_once() -> None:
    svc = OCRService(use_v5=False)
    calls = 0
    calls_lock = threading.Lock()
    start = threading.Barrier(8, timeout=10)

    def fake_get_provider() -> str:
        nonlocal calls
        with calls_lock:
            calls += 1
        # 拉长窗口：没有锁时 8 个线程都会各读一次 SystemConfig
        time.sleep(0.05)
        return "local"

    def read_provider(_i: int) -> str:
        start.wait()
        return svc.provider

    with patch(_GET_PROVIDER, side_effect=fake_get_provider):
        with ThreadPoolExecutor(max_workers=8) as pool:
            resolved = list(pool.map(read_provider, range(8)))

    assert resolved == ["local"] * 8
    assert calls == 1
