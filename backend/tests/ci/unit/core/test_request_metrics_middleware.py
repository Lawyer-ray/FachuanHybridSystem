"""测试 apps.core.middleware.request_metrics.RequestMetricsMiddleware

覆盖：sync / async 双模记录、异常路径记 500、探活与监控自抓路径不记、
SETTINGS 开关关闭不记、写指标抛错不影响响应、settings 注册与开关一致性。
全部不建库不查库：get_response 是哑实现，record_request 被替换。
"""

from __future__ import annotations

import asyncio
import inspect
import threading
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.conf import settings
from django.core.cache import InvalidCacheBackendError
from django.http import HttpRequest, HttpResponse

from apps.core.middleware import request_metrics as mw_module
from apps.core.middleware.request_metrics import RequestMetricsMiddleware

_MIDDLEWARE_PATH = "apps.core.middleware.request_metrics.RequestMetricsMiddleware"
_REQUEST_ID_PATH = "apps.core.middleware.request_id.RequestIdMiddleware"
_EXCLUDED_PATHS = [
    "/health",
    "/api/v1/health",
    "/api/v1/health/live",
    "/api/v1/health/ready",
    "/resource/metrics",
    "/api/v1/resource/metrics",
    "/api/v1/resource/metrics/prometheus",
]


def _request(path: str = "/api/v1/cases/42", method: str = "GET") -> HttpRequest:
    request = HttpRequest()
    request.method = method
    request.path = path
    return request


@pytest.fixture
def metrics_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """测试进程 DEBUG=true，开关默认关；断言「有记录」的用例必须显式打开。"""
    monkeypatch.setattr(settings, "REQUEST_METRICS_ENABLED", True, raising=False)


class TestSyncChain:
    def test_records_method_path_status_and_duration(self, metrics_enabled: None) -> None:
        recorder = MagicMock()

        def view(request: HttpRequest) -> HttpResponse:
            return HttpResponse("ok", status=201)

        with patch.object(mw_module, "record_request", recorder):
            response = RequestMetricsMiddleware(view)(_request())

        assert response.status_code == 201
        recorder.assert_called_once()
        kwargs = recorder.call_args.kwargs
        assert kwargs["method"] == "GET"
        assert kwargs["path"] == "/api/v1/cases/42"
        assert kwargs["status_code"] == 201
        assert kwargs["duration_ms"] >= 0

    def test_exception_path_records_500_and_reraises(self, metrics_enabled: None) -> None:
        recorder = MagicMock()

        def view(request: HttpRequest) -> HttpResponse:
            raise RuntimeError("boom")

        with patch.object(mw_module, "record_request", recorder), pytest.raises(RuntimeError, match="boom"):
            RequestMetricsMiddleware(view)(_request())

        recorder.assert_called_once()
        assert recorder.call_args.kwargs["status_code"] == 500


class TestAsyncChain:
    @pytest.mark.asyncio
    async def test_async_call_returns_coroutine_and_records(self, metrics_enabled: None) -> None:
        recorder = MagicMock()
        awaited: list[HttpRequest] = []

        async def view(request: HttpRequest) -> HttpResponse:
            awaited.append(request)
            return HttpResponse("ok", status=200)

        instance = RequestMetricsMiddleware(view)
        request = _request(path="/api/v1/health-check-not-excluded", method="POST")
        with patch.object(mw_module, "record_request", recorder):
            pending = instance(request)
            assert inspect.iscoroutine(pending) is True
            response = await pending

        assert isinstance(response, HttpResponse)
        assert awaited == [request]
        recorder.assert_called_once()
        kwargs = recorder.call_args.kwargs
        assert kwargs["method"] == "POST"
        assert kwargs["status_code"] == 200

    @pytest.mark.asyncio
    @pytest.mark.parametrize("cancel", [False, True])
    async def test_slow_cache_does_not_block_loop(self, metrics_enabled: None, cancel: bool) -> None:
        loop = asyncio.get_running_loop()
        entered = asyncio.Event()
        release = threading.Event()
        expected = HttpResponse("ok", status=202)

        async def view(request: HttpRequest) -> HttpResponse:
            return expected

        def slow_record(**kwargs: Any) -> None:
            loop.call_soon_threadsafe(entered.set)
            assert release.wait(timeout=3), "缓存写入阻塞了唤醒它的事件循环"

        with patch.object(mw_module, "record_request", slow_record):
            task = asyncio.create_task(RequestMetricsMiddleware(view)(_request()))
            try:
                await asyncio.wait_for(entered.wait(), timeout=3)
                assert not task.done()
                if cancel:
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task
                else:
                    release.set()
                    assert await task is expected
            finally:
                release.set()

    @pytest.mark.asyncio
    async def test_metric_values_frozen_before_thread_queue(self, metrics_enabled: None) -> None:
        request = _request()
        response = HttpResponse(status=201)
        recorder = MagicMock()

        async def view(request: HttpRequest) -> HttpResponse:
            clock.monotonic.return_value = 1.125
            return response

        async def delayed(**kwargs: Any) -> None:
            clock.monotonic.return_value = 5.0
            request.path = "/changed"
            request.method = "DELETE"
            response.status_code = 500
            recorder(**kwargs)

        with (
            patch.object(mw_module, "time") as clock,
            patch.object(mw_module, "sync_to_async", return_value=delayed),
            patch.object(mw_module, "record_request", recorder),
        ):
            clock.monotonic.return_value = 1.0
            assert await RequestMetricsMiddleware(view)(request) is response

        recorder.assert_called_once_with(method="GET", path="/api/v1/cases/42", status_code=201, duration_ms=125)

    @pytest.mark.asyncio
    async def test_cancelled_view_propagates_without_recording(self, metrics_enabled: None) -> None:
        async def view(request: HttpRequest) -> HttpResponse:
            raise asyncio.CancelledError

        with patch.object(mw_module, "sync_to_async") as offload, pytest.raises(asyncio.CancelledError):
            await RequestMetricsMiddleware(view)(_request())
        offload.assert_not_called()

    @pytest.mark.asyncio
    async def test_async_exception_path_records_500(self, metrics_enabled: None) -> None:
        recorder = MagicMock()

        async def view(request: HttpRequest) -> HttpResponse:
            raise RuntimeError("boom")

        instance = RequestMetricsMiddleware(view)
        with patch.object(mw_module, "record_request", recorder), pytest.raises(RuntimeError, match="boom"):
            await instance(_request())

        recorder.assert_called_once()
        assert recorder.call_args.kwargs["status_code"] == 500


class TestExcludedPaths:
    @pytest.mark.parametrize("path", _EXCLUDED_PATHS)
    @pytest.mark.parametrize("suffix", ["", "/"])
    def test_probe_paths_are_not_recorded(self, metrics_enabled: None, path: str, suffix: str) -> None:
        recorder = MagicMock()

        def view(request: HttpRequest) -> HttpResponse:
            return HttpResponse("ok")

        with patch.object(mw_module, "record_request", recorder):
            RequestMetricsMiddleware(view)(_request(path=path + suffix))

        recorder.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("path", _EXCLUDED_PATHS)
    async def test_mounted_probes_skip_thread(self, metrics_enabled: None, path: str) -> None:
        async def view(request: HttpRequest) -> HttpResponse:
            return HttpResponse(status=503)

        request = _request(path="/mounted" + path + "/")
        request.path_info = path + "/"
        request.META["QUERY_STRING"] = "window_minutes=5"
        with patch.object(mw_module, "sync_to_async") as offload:
            response = await RequestMetricsMiddleware(view)(request)
        assert response.status_code == 503
        offload.assert_not_called()

    @pytest.mark.parametrize(
        "path",
        [
            "/health/detail",
            "/api/v1/health/detail",
            "/api/v1/resource/health",
            "/api/v1/health/live/extra",
            "/api/v1/health/ready-next",
            "/api/v1/resource/metrics/prometheus-extra",
        ],
    )
    def test_probe_prefix_is_not_a_match(self, metrics_enabled: None, path: str) -> None:
        """排除的是整条路径：诊断和业务路径仍要记。"""
        recorder = MagicMock()

        with patch.object(mw_module, "record_request", recorder):
            RequestMetricsMiddleware(lambda request: HttpResponse("ok"))(_request(path=path))

        recorder.assert_called_once()
        assert recorder.call_args.kwargs["path"] == path


class TestSwitchOff:
    def test_disabled_setting_records_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings, "REQUEST_METRICS_ENABLED", False, raising=False)
        recorder = MagicMock()

        with patch.object(mw_module, "record_request", recorder):
            response = RequestMetricsMiddleware(lambda request: HttpResponse("ok"))(_request())

        assert response.status_code == 200
        recorder.assert_not_called()


class TestMetricsFailureIsSideChannel:
    def test_record_request_error_does_not_affect_response(self, metrics_enabled: None) -> None:
        recorder = MagicMock(side_effect=ConnectionError("redis down"))

        with patch.object(mw_module, "record_request", recorder):
            response = RequestMetricsMiddleware(lambda request: HttpResponse("payload", status=200))(_request())

        assert response.status_code == 200
        assert response.content == b"payload"
        recorder.assert_called_once()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("error", [ConnectionError("redis down"), InvalidCacheBackendError("missing backend")])
    async def test_record_request_error_does_not_affect_async_response(
        self, metrics_enabled: None, error: Exception
    ) -> None:
        recorder = MagicMock(side_effect=error)

        async def view(request: HttpRequest) -> HttpResponse:
            return HttpResponse("payload", status=200)

        with patch.object(mw_module, "record_request", recorder):
            response = await RequestMetricsMiddleware(view)(_request())

        assert response.status_code == 200
        recorder.assert_called_once()

    @pytest.mark.asyncio
    async def test_failed_offload_preserves_view_exception(self, metrics_enabled: None) -> None:
        async def view(request: HttpRequest) -> HttpResponse:
            raise ValueError("view failed")

        with (
            patch.object(mw_module, "sync_to_async", side_effect=RuntimeError("executor unavailable")),
            pytest.raises(ValueError, match="view failed"),
        ):
            await RequestMetricsMiddleware(view)(_request())


class TestDualModeDeclaration:
    def test_capability_flags(self) -> None:
        assert RequestMetricsMiddleware.sync_capable is True
        assert RequestMetricsMiddleware.async_capable is True

    def test_instance_marked_coroutine_only_on_async_chain(self) -> None:
        async def async_view(request: HttpRequest) -> HttpResponse:
            return HttpResponse("ok")

        def sync_view(request: HttpRequest) -> HttpResponse:
            return HttpResponse("ok")

        async_instance: Any = RequestMetricsMiddleware(async_view)
        sync_instance: Any = RequestMetricsMiddleware(sync_view)

        assert inspect.iscoroutinefunction(async_instance) is True
        assert async_instance._is_async is True
        assert inspect.iscoroutinefunction(sync_instance) is False
        assert sync_instance._is_async is False


class TestSettingsRegistration:
    def test_middleware_registration_matches_setting(self) -> None:
        """开关与 MIDDLEWARE 字面表必须一致：env 关掉时整项不注册，开时紧跟 RequestId。"""
        registered = _MIDDLEWARE_PATH in settings.MIDDLEWARE
        assert registered is settings.REQUEST_METRICS_ENABLED
        if registered:
            index = settings.MIDDLEWARE.index(_MIDDLEWARE_PATH)
            assert settings.MIDDLEWARE[index - 1] == _REQUEST_ID_PATH
