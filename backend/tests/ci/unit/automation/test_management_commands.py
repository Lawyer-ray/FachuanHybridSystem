"""Tests for automation management commands."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.core.management.base import CommandError

try:
    from plugins.court_automation.token.cache_manager import TokenCacheManager

    _HAS_TOKEN_CACHE = True
except ImportError:
    _HAS_TOKEN_CACHE = False


class TestClearTokenCacheCommand:
    def test_plan_mode_site(self) -> None:
        from apps.automation.management.commands.clear_token_cache import Command

        cmd = Command()
        cmd.stdout = MagicMock()
        cmd._print_plan(site="test_site", accounts=[], do_blacklist=False, do_all=False)
        cmd.stdout.write.assert_called()

    def test_plan_mode_all(self) -> None:
        from apps.automation.management.commands.clear_token_cache import Command

        cmd = Command()
        cmd.stdout = MagicMock()
        cmd._print_plan(site=None, accounts=[], do_blacklist=False, do_all=True)
        cmd.stdout.write.assert_called()

    @pytest.mark.skipif(not _HAS_TOKEN_CACHE, reason="plugins.court_automation not installed")
    def test_all_with_site_raises(self) -> None:
        from apps.automation.management.commands.clear_token_cache import Command

        cmd = Command()
        cmd.stdout = MagicMock()
        with pytest.raises(CommandError):
            cmd.handle(all=True, site="test", account=[], blacklist=False, execute=False)

    @pytest.mark.skipif(not _HAS_TOKEN_CACHE, reason="plugins.court_automation not installed")
    def test_no_site_no_all_raises(self) -> None:
        from apps.automation.management.commands.clear_token_cache import Command

        cmd = Command()
        cmd.stdout = MagicMock()
        with pytest.raises(CommandError):
            cmd.handle(all=False, site=None, account=[], blacklist=False, execute=False)

    def test_missing_token_cache_manager_raises_command_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.automation.management.commands import clear_token_cache

        monkeypatch.setattr(clear_token_cache, "TokenCacheManager", None)
        cmd = clear_token_cache.Command()
        cmd.stdout = MagicMock()
        with pytest.raises(CommandError, match="TokenCacheManager"):
            cmd.handle(all=False, site="test_site", account=[], blacklist=False, execute=False)


class TestOptimizeTokenPerformanceCommand:
    def test_missing_plugin_raises_command_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.automation.management.commands import optimize_token_performance

        monkeypatch.setattr(optimize_token_performance, "history_recorder", None)
        cmd = optimize_token_performance.Command()
        cmd.stdout = MagicMock()
        with pytest.raises(CommandError, match="court_automation"):
            cmd.handle(
                cleanup_days=30,
                warm_cache=None,
                health_check=False,
                optimize_concurrency=False,
                reset_metrics=False,
            )


class TestDownloadOcrModelsCommand:
    def test_handle_success(self) -> None:
        from apps.automation.management.commands.download_ocr_models import Command

        cmd = Command()
        cmd.stdout = MagicMock()
        cmd.style = MagicMock()
        cmd.style.SUCCESS = lambda x: x
        cmd.style.ERROR = lambda x: x

        with patch("apps.automation.services.ocr.get_ocr_engine") as mock_ocr:
            mock_ocr.return_value = MagicMock()
            cmd.handle()
            # 本命令就是预下载 v5 server 模型，不跟随 FACHUAN_OCR_TIER
            mock_ocr.assert_called_once_with("v5_server")

    def test_handle_failure(self) -> None:
        from apps.automation.management.commands.download_ocr_models import Command

        cmd = Command()
        cmd.stdout = MagicMock()
        cmd.style = MagicMock()
        cmd.style.SUCCESS = lambda x: x
        cmd.style.ERROR = lambda x: x

        with patch("apps.automation.services.ocr.get_ocr_engine") as mock_ocr:
            mock_ocr.side_effect = RuntimeError("download failed")
            with pytest.raises(CommandError):
                cmd.handle()
            cmd.stdout.write.assert_called()

    def test_run_from_argv_failure_exits_nonzero(self) -> None:
        """模型初始化失败时命令必须以非 0 退出码结束，避免调用方误判为成功。"""
        from apps.automation.management.commands.download_ocr_models import Command

        with patch("apps.automation.services.ocr.get_ocr_engine") as mock_ocr:
            mock_ocr.side_effect = RuntimeError("download failed")
            with pytest.raises(SystemExit) as exc_info:
                Command().run_from_argv(["manage.py", "download_ocr_models"])

        assert exc_info.value.code != 0


class TestBenchHttpCommand:
    def test_build_report(self) -> None:
        from apps.automation.management.commands.bench_http import _build_report

        timings = [10.0, 20.0, 30.0, 40.0, 50.0]
        report = _build_report("http://test.com", "GET", 5, 1, {200: 5}, timings)
        assert report["url"] == "http://test.com"
        assert report["method"] == "GET"
        assert report["requests"] == 5
        assert report["latency_ms"]["min"] == 10.0
        assert report["latency_ms"]["max"] == 50.0

    def test_build_report_empty(self) -> None:
        from apps.automation.management.commands.bench_http import _build_report

        report = _build_report("http://test.com", "GET", 0, 1, {}, [])
        assert report["latency_ms"]["min"] is None


class TestBenchHttpBoundedDispatch:
    def test_task_count_bounded_by_concurrency(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from django.core.management import call_command

        from apps.automation.management.commands import bench_http

        concurrency = 4
        peak_tasks = 0

        class _FakeAsyncClient:
            status_code = 200

            def __init__(self, *args: object, **kwargs: object) -> None: ...

            async def __aenter__(self) -> _FakeAsyncClient:
                return self

            async def __aexit__(self, *exc: object) -> bool:
                return False

            async def request(self, method: str, url: str, **kwargs: object) -> _FakeAsyncClient:
                nonlocal peak_tasks
                await asyncio.sleep(0)
                peak_tasks = max(peak_tasks, len(asyncio.all_tasks()))
                return self

        monkeypatch.setattr(bench_http.httpx, "AsyncClient", _FakeAsyncClient)
        call_command(
            "bench_http", "--url", "http://127.0.0.1:1/bench", "--requests", "200", "--concurrency", str(concurrency)
        )

        # 事件循环里只应有 1 个 run() 主任务 + 至多 concurrency 个在飞任务
        assert peak_tasks <= concurrency + 1


class TestBenchHttpParseFunctions:
    def test_parse_headers_valid(self) -> None:
        from apps.automation.management.commands.bench_http import _parse_headers

        result = _parse_headers(["Content-Type: application/json", "Authorization: Bearer tok"])
        assert result["Content-Type"] == "application/json"
        assert result["Authorization"] == "Bearer tok"

    def test_parse_headers_invalid_raises(self) -> None:
        from apps.automation.management.commands.bench_http import _parse_headers

        with pytest.raises(CommandError, match="header"):
            _parse_headers(["no-colon"])

    def test_parse_json_body_none(self) -> None:
        from apps.automation.management.commands.bench_http import _parse_json_body

        assert _parse_json_body(None) is None

    def test_parse_json_body_valid(self) -> None:
        from apps.automation.management.commands.bench_http import _parse_json_body

        result = _parse_json_body('{"key": "value"}')
        assert result == {"key": "value"}

    def test_parse_json_body_invalid_raises(self) -> None:
        from apps.automation.management.commands.bench_http import _parse_json_body

        with pytest.raises(CommandError, match="JSON"):
            _parse_json_body("not json")
