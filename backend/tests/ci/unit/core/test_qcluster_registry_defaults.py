"""Q_CLUSTER 配置注册表默认值 与 运行时解析器 / 任务提交守卫 的一致性测试。

覆盖：
1. ``performance.q_cluster.*`` 的 registry 默认值 == ``resolve_q_cluster()`` 的实际默认值
   （registry 曾写 timeout=60/retry=60/max_attempts=1，与运行时矛盾且形同死配置）。
2. ``retry > timeout``（django-q 的硬要求：retry 不大于 timeout 会先重投再杀进程）。
3. timeout/retry 的 max_value 容得下单任务 7200s 的合法取值。
4. ``TaskSubmissionService.submit`` 在显式 timeout >= Conf.RETRY 时告警，且**不改写**传入值。
"""

from __future__ import annotations

import logging
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.core.config.django_runtime import resolve_q_cluster
from apps.core.config.schema.registry import get_config_field
from apps.core.tasking.submission import TaskSubmissionService

_LEGACY_LONG_TASK_TIMEOUT_SECONDS = 7200


def _registry_field(suffix: str) -> Any:
    return get_config_field(f"performance.q_cluster.{suffix}")


@pytest.fixture
def _clean_q_cluster_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """清掉 DJANGO_Q_* 覆写，确保断言的是解析器内置默认值。"""
    for name in (
        "DJANGO_Q_WORKERS",
        "DJANGO_Q_TIMEOUT",
        "DJANGO_Q_RETRY",
        "DJANGO_Q_QUEUE_LIMIT",
        "DJANGO_Q_BULK",
        "DJANGO_Q_MAX_ATTEMPTS",
    ):
        monkeypatch.delenv(name, raising=False)


class TestQClusterRegistryDefaults:
    @pytest.mark.parametrize("field_name", ["workers", "timeout", "retry", "queue_limit", "bulk", "max_attempts"])
    def test_registry_default_matches_runtime_resolver(self, field_name: str, _clean_q_cluster_env: None) -> None:
        """registry 默认值必须与运行时真正生效的 resolve_q_cluster() 一致。"""
        assert _registry_field(field_name).default == resolve_q_cluster()[field_name]

    def test_timeout_retry_max_attempts_defaults(self) -> None:
        assert _registry_field("timeout").default == 600
        assert _registry_field("retry").default == 1200
        assert _registry_field("max_attempts").default == 3

    def test_retry_strictly_greater_than_timeout(self) -> None:
        """django-q 要求 retry > timeout，否则任务会在被杀前被重投。"""
        assert _registry_field("retry").default > _registry_field("timeout").default

    def test_max_value_allows_long_single_task_timeout(self) -> None:
        """单任务存在 7200s 的合法 timeout（doc_converter），上限不得低于它。"""
        for field_name in ("timeout", "retry"):
            max_value = _registry_field(field_name).max_value
            assert max_value is not None and max_value >= 86400
            assert max_value > _LEGACY_LONG_TASK_TIMEOUT_SECONDS


def _submit(timeout: Any | None, *, retry: int = 1200, redis_url: str | None = None) -> MagicMock:
    """用假的 Conf / async_task 走一次 submit，返回 async_task 的 mock。"""
    conf = MagicMock()
    conf.RETRY = retry
    conf.REDIS = redis_url
    with (
        patch("django_q.conf.Conf", conf),
        patch("django_q.tasks.async_task", return_value="task-id") as async_task_mock,
    ):
        TaskSubmissionService().submit("apps.demo.tasks.run", timeout=timeout)
    return async_task_mock


class TestSubmitTimeoutRetryGuard:
    def test_warns_when_timeout_reaches_retry(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger="apps.core.tasking"):
            async_task_mock = _submit(_LEGACY_LONG_TASK_TIMEOUT_SECONDS, retry=1200)

        assert "task_timeout_reaches_retry" in caplog.text
        assert "apps.demo.tasks.run" in caplog.text
        assert "timeout=7200" in caplog.text
        assert "retry=1200" in caplog.text
        assert "broker=orm" in caplog.text
        # 只告警：传入的 timeout 原样进队列，不被 clamp 到 retry
        assert async_task_mock.call_args.kwargs["timeout"] == _LEGACY_LONG_TASK_TIMEOUT_SECONDS

    def test_broker_hint_reflects_redis(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger="apps.core.tasking"):
            _submit(7200, retry=1200, redis_url="redis://localhost:6379/0")

        assert "broker=redis" in caplog.text

    def test_no_warning_when_timeout_below_retry(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger="apps.core.tasking"):
            async_task_mock = _submit(600, retry=1200)

        assert "task_timeout_reaches_retry" not in caplog.text
        assert async_task_mock.call_args.kwargs["timeout"] == 600

    def test_no_warning_when_timeout_not_given(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level(logging.WARNING, logger="apps.core.tasking"):
            async_task_mock = _submit(None, retry=1)

        assert "task_timeout_reaches_retry" not in caplog.text
        assert "timeout" not in async_task_mock.call_args.kwargs
