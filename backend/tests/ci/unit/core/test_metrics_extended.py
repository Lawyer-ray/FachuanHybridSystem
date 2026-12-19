"""Extended tests for core.telemetry.metrics - covering record, snapshot, prometheus."""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

import pytest
from django.core.cache.backends.locmem import LocMemCache
from django.core.cache.backends.redis import RedisCache
from redis.exceptions import NoPermissionError, ResponseError
from redis.exceptions import TimeoutError as RedisTimeoutError

from apps.core.telemetry import metrics
from apps.core.telemetry.metrics import (
    DEFAULT_BUCKETS_MS,
    Histogram,
    _add_to_index,
    _finalize_cache_hit_rates,
    _histogram_summary,
    _last_minutes,
    _load_counter,
    _load_histogram,
    _merge_histograms,
    _minute_id,
    _stable_hash,
    _status_class,
    normalize_path_group,
    record_cache_access,
    record_cache_result,
    record_httpx,
    record_request,
    snapshot,
    snapshot_prometheus,
)


class TestMinuteId:
    def test_returns_12_digits(self) -> None:
        result = _minute_id()
        assert len(result) == 12
        assert result.isdigit()

    def test_with_custom_dt(self) -> None:
        dt = datetime(2026, 3, 15, 10, 30)
        result = _minute_id(dt)
        assert result == "202603151030"


class TestLastMinutes:
    @patch("apps.core.telemetry.metrics.timezone")
    def test_returns_correct_count(self, mock_tz) -> None:
        mock_tz.now.return_value = datetime(2026, 3, 15, 10, 30)
        result = _last_minutes(window_minutes=3)
        assert len(result) == 3
        # Should be in reverse chronological then reversed -> ascending
        assert result == sorted(result)

    @patch("apps.core.telemetry.metrics.timezone")
    def test_window_of_1(self, mock_tz) -> None:
        mock_tz.now.return_value = datetime(2026, 3, 15, 10, 30)
        result = _last_minutes(window_minutes=1)
        assert len(result) == 1

    @patch("apps.core.telemetry.metrics.timezone")
    def test_window_of_0_defaults_to_1(self, mock_tz) -> None:
        mock_tz.now.return_value = datetime(2026, 3, 15, 10, 30)
        result = _last_minutes(window_minutes=0)
        assert len(result) == 1


class TestNormalizePathGroup:
    def test_trailing_slash(self) -> None:
        assert normalize_path_group("/api/") == "/api"

    def test_max_segments_1(self) -> None:
        result = normalize_path_group("/api/v1/cases", max_segments=1)
        assert result == "/api"

    def test_hex_id_normalized(self) -> None:
        result = normalize_path_group("/api/abcdef1234567890abcdef1234567890/detail")
        assert ":id" in result

    def test_uuid_normalized(self) -> None:
        result = normalize_path_group("/api/550e8400-e29b-41d4-a716-446655440000/files")
        assert ":id" in result

    def test_empty_path(self) -> None:
        assert normalize_path_group("") == "/"
        assert normalize_path_group("/") == "/"

    def test_long_segment_truncated(self) -> None:
        long_seg = "a" * 100
        result = normalize_path_group(f"/api/{long_seg}")
        # Each segment is max 64 chars
        parts = result.split("/")
        assert len(parts[-1]) <= 64


class TestStatusClass:
    def test_200(self) -> None:
        assert _status_class(200) == "2xx"

    def test_404(self) -> None:
        assert _status_class(404) == "4xx"

    def test_500(self) -> None:
        assert _status_class(500) == "5xx"

    def test_503(self) -> None:
        assert _status_class(503) == "5xx"

    def test_type_error(self) -> None:
        assert _status_class("bad") == "unknown"  # type: ignore[arg-type]


class TestRecordRequest:
    @patch("apps.core.telemetry.metrics.cache")
    @patch("apps.core.telemetry.metrics._minute_id", return_value="202603151030")
    def test_records_count_and_sum(self, mock_minute, mock_cache) -> None:
        mock_cache.get.return_value = None
        mock_cache.add.return_value = None
        mock_cache.incr.return_value = 1
        mock_cache.set.return_value = None

        record_request(method="GET", path="/api/v1/cases", status_code=200, duration_ms=50)
        # Should have called incr for count and sum_ms
        assert mock_cache.incr.call_count >= 2

    @patch("apps.core.telemetry.metrics.cache")
    @patch("apps.core.telemetry.metrics._minute_id", return_value="202603151030")
    def test_records_5xx_error(self, mock_minute, mock_cache) -> None:
        mock_cache.get.return_value = None
        mock_cache.add.return_value = None
        mock_cache.incr.return_value = 1
        mock_cache.set.return_value = None

        record_request(method="POST", path="/api/v1/cases", status_code=500, duration_ms=100)
        # 5xx error counter should be incremented
        calls = [str(c) for c in mock_cache.incr.call_args_list]
        assert any("errors_5xx" in c for c in calls)

    def test_locmem_snapshot(self, monkeypatch) -> None:
        backend = LocMemCache("request-metrics-unit", {})
        monkeypatch.setattr(metrics, "cache", backend)
        monkeypatch.setattr(metrics, "_minute_id", lambda *_: "local")
        try:
            record_request(method="get", path="/items/123", status_code=200, duration_ms=-1)
            record_request(method="GET", path="/items/456", status_code=200, duration_ms=20)
            result = snapshot(window_minutes=1)
            assert result["requests"]["count"] == 2
            assert result["requests"]["avg_ms"] == 10
            assert result["requests_top_slowest"][0]["route_group"] == "/items/:id"
        finally:
            backend.clear()

    @pytest.mark.parametrize(
        ("error", "fallback"),
        [
            (NoPermissionError(), True),
            (ResponseError("unknown command 'EVALSHA'"), True),
            (ResponseError("script error after partial write"), False),
            (RedisTimeoutError(), False),
        ],
    )
    def test_script_failure_does_not_replay_ambiguous_writes(self, monkeypatch, error, fallback) -> None:
        backend = RedisCache("unix:///unused", {})
        monkeypatch.setattr(metrics, "cache", backend)
        client = MagicMock()
        client.register_script.return_value.side_effect = error
        with patch.object(backend._cache, "get_client", return_value=client), patch.object(metrics, "_incr") as incr:
            client.get.return_value = None
            record_request(method="GET", path="/items", status_code=200, duration_ms=3)
        client.register_script.return_value.assert_called_once()
        assert incr.call_count == (3 if fallback else 0)


@pytest.fixture
def request_redis(monkeypatch) -> Iterator[RedisCache]:
    """只启动私有 Unix socket；不读取项目 Redis 配置。"""
    server = shutil.which("redis-server") or shutil.which("valkey-server")
    if not server:
        pytest.skip("Redis/Valkey server unavailable")
    with TemporaryDirectory() as directory:
        socket = Path(directory) / "metrics.sock"
        args = [server, "--port", "0", "--unixsocket", str(socket), "--unixsocketperm", "700"]
        args.extend(["--save", "", "--appendonly", "no", "--dir", directory])
        process = subprocess.Popen(args, stdout=subprocess.DEVNULL)
        try:
            for _ in range(200):
                if socket.is_socket():
                    break
                assert process.poll() is None
                time.sleep(0.01)
            assert socket.is_socket()
            backend = RedisCache(f"unix://{socket}", {"KEY_PREFIX": "metrics-test", "VERSION": 7})
            monkeypatch.setattr(metrics, "cache", backend)
            monkeypatch.setattr(metrics, "_minute_id", lambda *_: "minute")
            yield backend
        finally:
            process.terminate()
            process.wait(timeout=5)


class TestRecordRequestRedis:
    def test_legacy_overlap_django_serialization_and_ttl(self, request_redis: RedisCache) -> None:
        backend = request_redis
        client = backend._cache.get_client(write=True)
        suffix = _stable_hash({"kind": "req", "method": "GET", "status": "5xx", "group": "/测试/:id"})
        prefix = f"metrics:req:minute:{suffix}"
        legacy = json.dumps(["legacy", suffix])
        backend.set("metrics:index:req:minute", legacy, timeout=90)
        backend.set("metrics:req:minute:legacy:count", 4, timeout=90)
        backend.set(f"{prefix}:count", 2, timeout=90)
        for window in (1, 10):
            record_request(method="get", path="/测试/123", status_code=503, duration_ms=47, window_minutes=window)
        assert backend.get("metrics:index:req:minute") == legacy
        assert backend.get(f"{prefix}:count") == 4
        assert backend.get(f"{prefix}:sum_ms") == 94
        assert backend.get(f"{prefix}:errors_5xx") == backend.get(f"{prefix}:bucket:50") == 2
        assert json.loads(backend.get(f"metrics:meta:req:{suffix}"))["group"] == "/测试/:id"
        for key in [
            f"{prefix}:count",
            f"{prefix}:sum_ms",
            f"metrics:meta:req:{suffix}",
            "metrics:index:req:list:minute",
        ]:
            assert 0 < client.ttl(f"metrics-test:7:{key}") <= 90
        assert snapshot(window_minutes=1)["requests"]["count"] == 8
        assert "fachuan_requests_total 8\n" in snapshot_prometheus(window_minutes=1)

    def test_concurrent_index_and_bounded_order(self, request_redis: RedisCache) -> None:
        def record(i: int) -> None:
            record_request(method="GET", path=f"/r{i}", status_code=200, duration_ms=12)

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(record, [*range(40), *range(40)]))
        data, total = metrics._collect_histogram_data(["minute"], "req", (25,))
        assert len(data) == 40
        assert total.total_count == total.counts[25] == 80
        assert total.total_sum_ms == 80 * 12
        assert all(h.total_count == 2 for h in data.values())

        for i in range(40, 241):
            record(i)
        record(41)
        client = request_redis._cache.get_client(write=True)
        index = client.lrange(request_redis.make_key("metrics:index:req:list:minute"), 0, -1)
        assert index == [
            _stable_hash({"kind": "req", "method": "GET", "status": "2xx", "group": f"/r{i}"}).encode()
            for i in range(41, 241)
        ]
        request_redis.set("metrics:index:req:minute", json.dumps(["legacy"]), timeout=90)
        data, total = metrics._collect_histogram_data(["minute"], "req", (25,))
        assert len(data) == 200 and "legacy" not in data
        assert total.total_count == 201


class TestRecordHttpx:
    @patch("apps.core.telemetry.metrics.cache")
    @patch("apps.core.telemetry.metrics._minute_id", return_value="202603151030")
    def test_records_count(self, mock_minute, mock_cache) -> None:
        mock_cache.get.return_value = None
        mock_cache.add.return_value = None
        mock_cache.incr.return_value = 1
        mock_cache.set.return_value = None

        record_httpx(host="example.com", method="GET", status_code=200, duration_ms=30)
        assert mock_cache.incr.call_count >= 2

    @patch("apps.core.telemetry.metrics.cache")
    @patch("apps.core.telemetry.metrics._minute_id", return_value="202603151030")
    def test_records_5xx_error(self, mock_minute, mock_cache) -> None:
        mock_cache.get.return_value = None
        mock_cache.add.return_value = None
        mock_cache.incr.return_value = 1
        mock_cache.set.return_value = None

        record_httpx(host="api.openai.com", method="POST", status_code=500, duration_ms=200)
        calls = [str(c) for c in mock_cache.incr.call_args_list]
        assert any("errors_5xx" in c for c in calls)

    @patch("apps.core.telemetry.metrics.cache")
    @patch("apps.core.telemetry.metrics._minute_id", return_value="202603151030")
    def test_records_none_status_as_error(self, mock_minute, mock_cache) -> None:
        mock_cache.get.return_value = None
        mock_cache.add.return_value = None
        mock_cache.incr.return_value = 1
        mock_cache.set.return_value = None

        record_httpx(host="api.openai.com", method="GET", status_code=None, duration_ms=5000)
        calls = [str(c) for c in mock_cache.incr.call_args_list]
        assert any("errors_5xx" in c for c in calls)


class TestRecordCacheResult:
    @patch("apps.core.telemetry.metrics.cache")
    @patch("apps.core.telemetry.metrics._minute_id", return_value="202603151030")
    def test_hit(self, mock_minute, mock_cache) -> None:
        mock_cache.get.return_value = None
        mock_cache.add.return_value = None
        mock_cache.incr.return_value = 1
        mock_cache.set.return_value = None

        record_cache_result(cache_kind="redis", name="user_profile", result="hit")
        assert mock_cache.incr.call_count >= 1

    @patch("apps.core.telemetry.metrics.cache")
    @patch("apps.core.telemetry.metrics._minute_id", return_value="202603151030")
    def test_miss(self, mock_minute, mock_cache) -> None:
        mock_cache.get.return_value = None
        mock_cache.add.return_value = None
        mock_cache.incr.return_value = 1
        mock_cache.set.return_value = None

        record_cache_result(cache_kind="redis", name="user_profile", result="miss")
        assert mock_cache.incr.call_count >= 1


class TestRecordCacheAccess:
    @patch("apps.core.telemetry.metrics.record_cache_result")
    def test_hit(self, mock_record) -> None:
        record_cache_access(cache_kind="redis", name="config", hit=True)
        mock_record.assert_called_once_with(cache_kind="redis", name="config", result="hit", window_minutes=10)

    @patch("apps.core.telemetry.metrics.record_cache_result")
    def test_miss(self, mock_record) -> None:
        record_cache_access(cache_kind="redis", name="config", hit=False)
        mock_record.assert_called_once_with(cache_kind="redis", name="config", result="miss", window_minutes=10)


class TestAddToIndex:
    @patch("apps.core.telemetry.metrics.cache")
    def test_first_entry(self, mock_cache) -> None:
        mock_cache.get.return_value = None
        mock_cache.set.return_value = None

        _add_to_index("idx:key", "value1", timeout=60)
        mock_cache.set.assert_called_once()

    @patch("apps.core.telemetry.metrics.cache")
    def test_existing_entry(self, mock_cache) -> None:
        import json

        mock_cache.get.return_value = json.dumps(["value1"])
        mock_cache.set.return_value = None

        _add_to_index("idx:key", "value2", timeout=60)
        # Should append value2
        call_args = mock_cache.set.call_args
        data = json.loads(call_args[0][1])
        assert "value2" in data

    @patch("apps.core.telemetry.metrics.cache")
    def test_duplicate_entry(self, mock_cache) -> None:
        import json

        mock_cache.get.return_value = json.dumps(["value1"])
        mock_cache.set.return_value = None

        _add_to_index("idx:key", "value1", timeout=60)
        # Should not set again since value already exists
        mock_cache.set.assert_not_called()


class TestFinalizeCacheHitRates:
    def test_calculates_rates(self) -> None:
        data = {
            "redis": {
                "total": 100,
                "hits": 80,
                "misses": 20,
                "hit_rate": 0.0,
                "by_name": {
                    "config": {"total": 50, "hits": 40, "misses": 10, "hit_rate": 0.0},
                    "user": {"total": 50, "hits": 40, "misses": 10, "hit_rate": 0.0},
                },
            }
        }
        _finalize_cache_hit_rates(data)
        assert data["redis"]["hit_rate"] == 0.8
        # by_name should be sorted by total
        names = [e["name"] for e in data["redis"]["by_name"]]
        assert len(names) == 2

    def test_zero_total(self) -> None:
        data = {"redis": {"total": 0, "hits": 0, "misses": 0, "hit_rate": 0.0, "by_name": {}}}
        _finalize_cache_hit_rates(data)
        assert data["redis"]["hit_rate"] == 0.0


class TestLoadHistogram:
    @patch("apps.core.telemetry.metrics.cache")
    def test_loads_from_cache(self, mock_cache) -> None:
        mock_cache.get.side_effect = lambda k: {
            "metrics:req:m1:s1:count": 10,
            "metrics:req:m1:s1:sum_ms": 500,
            "metrics:req:m1:s1:bucket:10": 5,
            "metrics:req:m1:s1:bucket:50": 3,
            "metrics:req:m1:s1:bucket:100": 2,
        }.get(k)

        result = _load_histogram(minute="m1", kind="req", suffix="s1", buckets_ms=(10, 50, 100))
        assert result.total_count == 10
        assert result.total_sum_ms == 500
        assert result.counts[10] == 5


class TestLoadCounter:
    @patch("apps.core.telemetry.metrics.cache")
    def test_loads_count(self, mock_cache) -> None:
        mock_cache.get.return_value = 42
        result = _load_counter(minute="m1", kind="cache", suffix="s1")
        assert result == 42

    @patch("apps.core.telemetry.metrics.cache")
    def test_loads_none_returns_0(self, mock_cache) -> None:
        mock_cache.get.return_value = None
        result = _load_counter(minute="m1", kind="cache", suffix="s1")
        assert result == 0


class TestSnapshot:
    @patch("apps.core.telemetry.metrics._collect_cache_data", return_value={})
    @patch("apps.core.telemetry.metrics._collect_histogram_data")
    @patch("apps.core.telemetry.metrics._last_minutes", return_value=["m1", "m2"])
    def test_basic_snapshot(self, mock_minutes, mock_hist, mock_cache) -> None:
        empty_h = Histogram(buckets_ms=DEFAULT_BUCKETS_MS, counts={}, total_count=0, total_sum_ms=0)
        mock_hist.return_value = ({}, empty_h)

        result = snapshot(window_minutes=10)
        assert "requests" in result
        assert "httpx" in result
        assert "cache_access" in result

    @patch("apps.core.telemetry.metrics._collect_cache_data", return_value={})
    @patch("apps.core.telemetry.metrics._collect_histogram_data")
    @patch("apps.core.telemetry.metrics._last_minutes", return_value=["m1"])
    def test_snapshot_has_top_slowest(self, mock_minutes, mock_hist, mock_cache) -> None:
        empty_h = Histogram(buckets_ms=DEFAULT_BUCKETS_MS, counts={}, total_count=0, total_sum_ms=0)
        mock_hist.return_value = ({}, empty_h)

        result = snapshot(window_minutes=5, top=3)
        assert "requests_top_slowest" in result
        assert "httpx_top_slowest" in result


class TestSnapshotWindowMinutesUpperBound:
    @patch("apps.core.telemetry.metrics._collect_cache_data", return_value={})
    @patch("apps.core.telemetry.metrics._collect_histogram_data")
    @patch("apps.core.telemetry.metrics._last_minutes", return_value=["m1"])
    def test_huge_window_minutes_is_clamped_before_scanning(self, mock_minutes, mock_hist, mock_cache) -> None:
        """window_minutes 无上界时分钟键扫描会随入参线性膨胀：一天 1440 分钟为硬上界。"""
        empty_h = Histogram(buckets_ms=DEFAULT_BUCKETS_MS, counts={}, total_count=0, total_sum_ms=0)
        mock_hist.return_value = ({}, empty_h)

        result = snapshot(window_minutes=10**7)

        assert mock_minutes.call_args.kwargs["window_minutes"] == 1440
        assert result["window_minutes"] == 1440

    @patch("apps.core.telemetry.metrics._collect_cache_data", return_value={})
    @patch("apps.core.telemetry.metrics._collect_histogram_data")
    @patch("apps.core.telemetry.metrics._last_minutes", return_value=["m1"])
    def test_window_minutes_within_bound_is_kept(self, mock_minutes, mock_hist, mock_cache) -> None:
        empty_h = Histogram(buckets_ms=DEFAULT_BUCKETS_MS, counts={}, total_count=0, total_sum_ms=0)
        mock_hist.return_value = ({}, empty_h)

        result = snapshot(window_minutes=5)

        assert mock_minutes.call_args.kwargs["window_minutes"] == 5
        assert result["window_minutes"] == 5


class TestSnapshotPrometheus:
    @patch("apps.core.telemetry.metrics.snapshot")
    def test_returns_prometheus_format(self, mock_snapshot) -> None:
        mock_snapshot.return_value = {
            "requests": {"count": 100, "avg_ms": 50, "p50_ms": 30, "p95_ms": 100, "p99_ms": 200},
            "httpx": {"count": 50, "avg_ms": 100, "p50_ms": 80, "p95_ms": 200, "p99_ms": 500},
            "cache_access": {
                "redis": {
                    "by_name": [
                        {"name": "config", "hits": 80, "misses": 20},
                        {"name": "user", "hits": 40, "misses": 10},
                    ]
                }
            },
        }
        result = snapshot_prometheus()
        assert "fachuan_requests_total 100" in result
        assert "fachuan_httpx_total 50" in result
        assert "fachuan_cache_access_total" in result
        assert 'result="hit"' in result
        assert 'result="miss"' in result

    @patch("apps.core.telemetry.metrics.snapshot")
    def test_empty_cache(self, mock_snapshot) -> None:
        mock_snapshot.return_value = {
            "requests": {"count": 0, "avg_ms": 0, "p50_ms": 0, "p95_ms": 0, "p99_ms": 0},
            "httpx": {"count": 0, "avg_ms": 0, "p50_ms": 0, "p95_ms": 0, "p99_ms": 0},
            "cache_access": {},
        }
        result = snapshot_prometheus()
        assert "fachuan_cache_access_total" not in result
