"""「性能监控」5 个写端点的副作用契约测试（b-0039-f1）。

为什么值得单独测：
1. 修复前这 5 个端点的唯一副作用是写一条性能指标日志，却返回
   「已完成/已清除/已重置」文案——运维在 Token 故障期清缓存、清并发锁
   拿到的是虚假成功，系统状态没有任何变化；
2. 这 5 个函数历史上都挂着 `# pragma: no cover`，覆盖闸门看不到它们；
3. 清缓存在生产环境受门禁保护（仅 DEBUG 或 ALLOW_CACHE_CLEAR=true/1/yes），
   端点必须如实拒绝，而不是假装清过。
"""

from __future__ import annotations

from typing import Any

import pytest

from apps.automation.api import performance_monitor_api
from apps.core.exceptions import ConflictError

try:
    from plugins import has_court_login_plugin

    _HAS_LOGIN = has_court_login_plugin()
except ImportError:
    _HAS_LOGIN = False

pytestmark = pytest.mark.skipif(not _HAS_LOGIN, reason="court_login plugin not installed")


class _User:
    def __init__(self, user_id: int, *, is_admin: bool = True) -> None:
        self.id = user_id
        self.is_admin = is_admin
        self.is_superuser = False
        self.is_authenticated = True


class _Req:
    """最小请求替身：`ensure_admin_request` 只读 `user`。"""

    def __init__(self, user: _User | None) -> None:
        self.user = user


class _FakeCacheManager:
    def __init__(self, *, clear_allowed: bool) -> None:
        self.clear_allowed = clear_allowed
        self.clear_all_calls = 0
        self.warm_up_sites: list[str] = []

    def _is_cache_clear_allowed(self) -> bool:
        return self.clear_allowed

    def clear_all_cache(self) -> None:
        self.clear_all_calls += 1

    def warm_up_cache(self, site_name: str) -> None:
        self.warm_up_sites.append(site_name)


class _FakePerformanceMonitor:
    def __init__(self) -> None:
        self.reset_calls = 0

    def reset_metrics(self) -> None:
        self.reset_calls += 1


class _FakeConcurrencyOptimizer:
    def __init__(self) -> None:
        self.cleanup_calls = 0

    async def cleanup_resources(self) -> None:
        self.cleanup_calls += 1

    async def optimize_concurrency(self) -> dict[str, Any]:
        return {
            "current_usage": {"total_acquisitions": 0, "queue_size": 6},
            "recommendations": [{"type": "queue_backlog", "queue_size": 6}],
            "optimization_applied": False,
        }


class _Wired:
    """把 3 个插件单例换成可观测替身，同时记录指标留痕调用。"""

    def __init__(self, *, clear_allowed: bool) -> None:
        self.cache_manager = _FakeCacheManager(clear_allowed=clear_allowed)
        self.performance_monitor = _FakePerformanceMonitor()
        self.concurrency_optimizer = _FakeConcurrencyOptimizer()
        self.recorded_metrics: list[str] = []


def _wire(monkeypatch: pytest.MonkeyPatch, *, clear_allowed: bool = True) -> _Wired:
    wired = _Wired(clear_allowed=clear_allowed)

    class _FakeMonitorService:
        def record_performance_metric(self, metric_name: str, value: float, tags: dict[str, str] | None = None) -> None:
            wired.recorded_metrics.append(metric_name)

    monkeypatch.setattr(performance_monitor_api, "_get_performance_monitor_service", _FakeMonitorService)
    monkeypatch.setattr("plugins.court_automation.token.cache_manager.cache_manager", wired.cache_manager)
    monkeypatch.setattr(
        "plugins.court_automation.token.performance_monitor.performance_monitor", wired.performance_monitor
    )
    monkeypatch.setattr(
        "plugins.court_automation.token.concurrency_optimizer.concurrency_optimizer", wired.concurrency_optimizer
    )
    # 端点不做 DB 工作，但 run_coro_sync 收尾会 close_old_connections()，
    # 未标 django_db 的单测会撞上 pytest-django 的 DB 访问闸门，这里按仓内既有做法桩掉。
    monkeypatch.setattr("apps.core.infrastructure.sync_async_bridge.close_old_connections", lambda: None)
    return wired


def test_clear_cache_actually_clears_when_gate_allows(monkeypatch: pytest.MonkeyPatch) -> None:
    wired = _wire(monkeypatch)

    out = performance_monitor_api.clear_cache(_Req(_User(7)))

    assert wired.cache_manager.clear_all_calls == 1
    assert out["message"] == "所有Token相关缓存已清除"


def test_clear_cache_rejects_when_gate_denies(monkeypatch: pytest.MonkeyPatch) -> None:
    wired = _wire(monkeypatch, clear_allowed=False)

    with pytest.raises(ConflictError) as exc:
        performance_monitor_api.clear_cache(_Req(_User(7)))

    assert exc.value.code == "CACHE_CLEAR_NOT_ALLOWED"
    assert wired.cache_manager.clear_all_calls == 0


def test_warm_up_cache_warms_the_requested_site(monkeypatch: pytest.MonkeyPatch) -> None:
    wired = _wire(monkeypatch)

    out = performance_monitor_api.warm_up_cache(_Req(_User(7)), site_name="example-site")

    assert wired.cache_manager.warm_up_sites == ["example-site"]
    assert out["data"]["status"] == "completed"


def test_reset_performance_metrics_resets_counters(monkeypatch: pytest.MonkeyPatch) -> None:
    wired = _wire(monkeypatch)

    performance_monitor_api.reset_performance_metrics(_Req(_User(7)))

    assert wired.performance_monitor.reset_calls == 1


def test_cleanup_resources_cleans_concurrency_resources(monkeypatch: pytest.MonkeyPatch) -> None:
    wired = _wire(monkeypatch)

    performance_monitor_api.cleanup_resources(_Req(_User(7)))

    assert wired.concurrency_optimizer.cleanup_calls == 1


def test_optimize_concurrency_returns_recommendations(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch)

    out = performance_monitor_api.optimize_concurrency(_Req(_User(7)))

    data = out["data"]
    assert data["optimization_applied"] is False
    assert data["recommendations"] == [{"type": "queue_backlog", "queue_size": 6}]
    assert data["current_usage"]["queue_size"] == 6
