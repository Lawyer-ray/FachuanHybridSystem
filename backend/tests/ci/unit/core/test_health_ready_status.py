"""`/api/v1/health/ready` 状态码契约 + 健康检查路径从 settings 推导。

就绪探针必须让编排器看得懂结果：``not_ready`` 回 503（K8s / 负载均衡据此摘流量），
``ready`` 回 200，两者的 JSON body 形状一致。依赖检查里的目录一律从 settings 推导，
不再硬编码容器 ``/app/*`` 路径，否则 Ubuntu 原生部署会被误判 DEGRADED。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from django.conf import settings
from django.core.cache import cache as django_cache
from django.test import RequestFactory

from apps.core.infrastructure import HealthChecker
from apps.core.infrastructure.health import _checkers as checkers_module
from apps.core.infrastructure.health._checker_class import READINESS_CACHE_KEY
from apps.core.infrastructure.health._checkers import check_cache, check_dependencies
from apps.core.infrastructure.health._models import ComponentHealth, HealthStatus
from apiSystem.api import readiness_probe

_CONTAINER_PATHS = ("/app/data", "/app/logs", "/app/media", "/app/staticfiles")


@pytest.fixture(autouse=True)
def _clear_readiness_cache() -> Iterator[None]:
    """就绪探针结果有 2s 级缓存（``health:ready:v1``）：用例间必须清掉，否则前一个
    用例的探针结果会被后一个用例直接命中（缓存与真实缓存后端共享同一份进程内数据）。"""
    django_cache.delete(READINESS_CACHE_KEY)
    yield
    django_cache.delete(READINESS_CACHE_KEY)


def _healthy_component() -> ComponentHealth:
    return ComponentHealth(name="x", status=HealthStatus.HEALTHY, message="ok")


def test_readiness_probe_returns_503_when_not_ready() -> None:
    """数据库不可用时 readiness_check 判 not_ready → HTTP 503。"""
    not_ready = {
        "status": "not_ready",
        "reason": "数据库不可用",
        "component": "database",
        "timestamp": 1700000000.0,
    }
    with patch.object(HealthChecker, "readiness_check", return_value=not_ready):
        response = readiness_probe(RequestFactory().get("/api/v1/health/ready"))

    assert response.status_code == 503
    assert response["Content-Type"].startswith("application/json")
    body = json.loads(response.content)
    assert body == not_ready
    assert body["status"] == "not_ready"


def test_readiness_probe_returns_200_when_ready() -> None:
    """依赖齐全时返回 200，body 与 503 分支同形。"""
    ready = {
        "status": "ready",
        "timestamp": 1700000000.0,
        "components": {"database": "healthy", "cache": "healthy", "llm_config": "healthy"},
    }
    with patch.object(HealthChecker, "readiness_check", return_value=ready):
        response = readiness_probe(RequestFactory().get("/api/v1/health/ready"))

    assert response.status_code == 200
    assert json.loads(response.content) == ready


def test_check_dependencies_paths_derived_from_settings() -> None:
    """important_paths 不再出现硬编码 /app/*，logs 目录与实际日志落盘位置同源。"""
    result = check_dependencies()
    important_paths = result.diagnostic_info["important_paths"]

    assert important_paths, "至少应检查 logs 目录"
    assert [path for path in important_paths if path in _CONTAINER_PATHS] == []

    backend_root = Path(str(settings.BASE_DIR)).parent
    assert str(backend_root / "logs") in important_paths
    # 列出的目录都必须真实存在：不存在的媒体/静态/数据目录不再参与检查
    assert all(Path(path).exists() for path in important_paths)


# ============================================================
# check_cache：并发探针互删不得误报 DEGRADED
# ============================================================


class _ScriptedCache:
    """最小可变缓存：在 ``get`` 时可插入一次钩子，用来确定性地复现并发交错。"""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.deleted: list[str] = []
        self._on_get: Callable[[], None] | None = None

    def set(self, key: str, value: str, timeout: int | None = None) -> None:
        self.store[key] = value

    def get(self, key: str) -> str | None:
        hook, self._on_get = self._on_get, None
        if hook is not None:
            hook()
        return self.store.get(key)

    def delete(self, key: str) -> None:
        self.deleted.append(key)
        self.store.pop(key, None)


def test_check_cache_interleaved_probes_both_healthy() -> None:
    """A 写 → B 全跑完（写/读/删）→ A 读：两个探针都必须判 HEALTHY。

    旧实现共用固定 key ``_health_check_``：B 的 delete 会把 A 刚写入的值一并删掉，
    A 随后读到 None → 被判 DEGRADED（健康的缓存被并发探针误报）。
    """
    fake = _ScriptedCache()
    results: list[ComponentHealth] = []

    def run_second_probe() -> None:
        results.append(check_cache())

    fake._on_get = run_second_probe
    with patch.object(checkers_module, "cache", fake):
        results.append(check_cache())

    assert [r.status for r in results] == [HealthStatus.HEALTHY, HealthStatus.HEALTHY]
    # 每次探针用自己的 key，且各自删的是自己的 key（无残留、不互删）
    assert len(set(fake.deleted)) == 2
    assert fake.store == {}


def test_check_cache_sequential_probes_use_distinct_keys() -> None:
    fake = _ScriptedCache()
    with patch.object(checkers_module, "cache", fake):
        first = check_cache()
        second = check_cache()

    assert first.status == second.status == HealthStatus.HEALTHY
    assert len(set(fake.deleted)) == 2
    assert fake.store == {}
    assert all(key.startswith("_health_check_") for key in fake.deleted)


def test_check_cache_still_deletes_key_when_read_fails() -> None:
    """读失败（缓存抖动）也要删掉本次写入的 key，不在缓存里留垃圾键。"""
    fake = _ScriptedCache()

    def boom(key: str) -> str | None:
        raise OSError("read failed")

    fake.get = boom  # type: ignore[method-assign]
    with patch.object(checkers_module, "cache", fake):
        result = check_cache()

    assert result.status == HealthStatus.DEGRADED
    assert len(fake.deleted) == 1
    assert fake.store == {}


# ============================================================
# readiness_check：2s 短 TTL 结果缓存
# ============================================================


def _run_readiness_twice() -> tuple[dict[str, Any], dict[str, Any], Any, Any]:
    healthy = _healthy_component()
    with (
        patch.object(HealthChecker, "check_database", return_value=healthy) as db_mock,
        patch.object(HealthChecker, "check_cache", return_value=healthy) as cache_mock,
        patch(
            "apps.core.llm.warmup.get_llm_warmup_state",
            return_value={"ok": True, "timestamp": "t", "error": None},
        ),
    ):
        first = HealthChecker.readiness_check()
        second = HealthChecker.readiness_check()
    return first, second, db_mock, cache_mock


def test_readiness_check_second_probe_hits_cache() -> None:
    """缓存命中的时候不得重复真查 DB / Cache。"""
    first, second, db_mock, cache_mock = _run_readiness_twice()

    assert first == second
    assert first["status"] == "ready"
    assert db_mock.call_count == 1
    assert cache_mock.call_count == 1


def test_readiness_result_cached_under_fixed_key() -> None:
    first, _, _, _ = _run_readiness_twice()

    assert django_cache.get(READINESS_CACHE_KEY) == first


def test_readiness_check_degrades_when_cache_layer_errors() -> None:
    """缓存层异常（连接断 / 反序列化失败）不能让探针 500，降级为真实检查。"""
    healthy = _healthy_component()
    with (
        patch.object(checkers_module, "cache") as fake_cache,
        patch.object(HealthChecker, "check_database", return_value=healthy) as db_mock,
        patch.object(HealthChecker, "check_cache", return_value=healthy),
        patch(
            "apps.core.llm.warmup.get_llm_warmup_state",
            return_value={"ok": True, "timestamp": "t", "error": None},
        ),
    ):
        fake_cache.get.side_effect = OSError("cache down")
        fake_cache.set.side_effect = OSError("cache down")
        result = HealthChecker.readiness_check()

    assert result["status"] == "ready"
    assert db_mock.call_count == 1


def test_readiness_check_ignores_non_dict_cache_value() -> None:
    """缓存里是脏数据（非 dict）时当未命中，不用脏值冒充探针结果。"""
    healthy = _healthy_component()
    django_cache.set(READINESS_CACHE_KEY, "stale-garbage", 30)
    with (
        patch.object(HealthChecker, "check_database", return_value=healthy) as db_mock,
        patch.object(HealthChecker, "check_cache", return_value=healthy),
        patch(
            "apps.core.llm.warmup.get_llm_warmup_state",
            return_value={"ok": True, "timestamp": "t", "error": None},
        ),
    ):
        result = HealthChecker.readiness_check()

    assert result["status"] == "ready"
    assert db_mock.call_count == 1
