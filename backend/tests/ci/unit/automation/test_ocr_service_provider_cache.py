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


def test_config_generation_change_invalidates_cached_provider() -> None:
    """后台保存 OCR_PROVIDER 后跨进程代次 +1：下一次访问必须重读，不能等进程重启。"""
    svc = OCRService(use_v5=False)
    values = iter(["paddleocr_api", "local"])
    generation = {"value": 1}

    with (
        patch(_GET_PROVIDER, side_effect=lambda: next(values)) as mock_get,
        patch("apps.automation.services.ocr.ocr_service._config_generation", lambda: generation["value"]),
    ):
        assert svc.provider == "paddleocr_api"
        assert svc.provider == "paddleocr_api"
        mock_get.assert_called_once()

        # 模拟另一个进程（Admin）保存配置递增跨进程代次
        generation["value"] = 2
        assert svc.provider == "local"
        assert mock_get.call_count == 2


def test_system_config_save_ocr_provider_bumps_generation(monkeypatch: object) -> None:
    """post_save 回调只对 OCR_PROVIDER 触发跨进程代次递增（其它 key 不误触）。"""
    from apps.automation.apps import _invalidate_ocr_provider_on_system_config_save

    called: list[bool] = []
    monkeypatch.setattr(
        "apps.automation.services.ocr.ocr_service.invalidate_ocr_provider_cache",
        lambda: called.append(True),
    )  # type: ignore[attr-defined]

    class _INSTANCE:
        key = "OTHER_KEY"

    _invalidate_ocr_provider_on_system_config_save(None, _INSTANCE())
    assert called == []

    class _PROVIDER_INSTANCE:
        key = "OCR_PROVIDER"

    # on_commit 在没有事务时立即执行（TransactionManagementError 之外的 happy path）
    import django.db

    with patch.object(django.db.transaction, "on_commit", lambda fn, using=None: fn()):
        _invalidate_ocr_provider_on_system_config_save(None, _PROVIDER_INSTANCE())
    assert called == [True]
