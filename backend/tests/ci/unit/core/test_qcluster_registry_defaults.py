"""Q_CLUSTER 配置注册表默认值 与 运行时解析器 / 任务提交守卫 的一致性测试。

覆盖：
1. ``performance.q_cluster.*`` 的 registry 默认值 == ``resolve_q_cluster()`` 的实际默认值
   （registry 曾写 timeout=60/retry=60/max_attempts=1，与运行时矛盾且形同死配置）。
2. ``retry > timeout``（django-q 的硬要求：retry 不大于 timeout 会先重投再杀进程）。
3. timeout/retry 的 max_value 容得下单任务 7200s 的合法取值。
4. ``TaskSubmissionService.submit`` 在显式 timeout >= Conf.RETRY 时告警，且**不改写**传入值。
5. 长任务分池（ALT_CLUSTERS）：Q_CLUSTER 永远带 ALT_CLUSTERS 键（django_q 用 conf.pop
   无默认值，缺键 KeyError），仅 DJANGO_Q_ENABLE_LONG_CLUSTER 为真时含 "long"；
   ``long_cluster_name()`` 开关语义与 submit 的 cluster 透传。
"""

from __future__ import annotations

import logging
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.core.config.django_runtime import resolve_q_cluster
from apps.core.config.schema.registry import get_config_field
from apps.core.tasking.submission import TaskSubmissionService, long_cluster_name

_LEGACY_LONG_TASK_TIMEOUT_SECONDS = 7200

_LONG_CLUSTER_ENV = (
    "DJANGO_Q_ENABLE_LONG_CLUSTER",
    "DJANGO_Q_LONG_WORKERS",
    "DJANGO_Q_LONG_TIMEOUT",
    "DJANGO_Q_LONG_RETRY",
    "DJANGO_Q_LONG_QUEUE_LIMIT",
)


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
        *_LONG_CLUSTER_ENV,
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


class TestLongTaskClusterPool:
    """长任务分池（ALT_CLUSTERS["long"]）的解析与开关语义。"""

    def test_alt_clusters_key_present_and_empty_by_default(self, _clean_q_cluster_env: None) -> None:
        """未启用时 ALT_CLUSTERS 必须存在且为 {}：django_q 用 conf.pop 无默认值。"""
        config = resolve_q_cluster()
        assert "ALT_CLUSTERS" in config
        assert config["ALT_CLUSTERS"] == {}

    def test_default_queue_fields_untouched_by_long_pool(self, _clean_q_cluster_env: None) -> None:
        """未启用长任务池时，Q_CLUSTER 自身字段完全不变（默认队列行为零改変）。"""
        config = resolve_q_cluster()
        assert config["workers"] == 4
        assert config["timeout"] == 600
        assert config["retry"] == 1200
        assert config["queue_limit"] == 50
        assert config["max_attempts"] == 3

    def test_long_pool_defaults(self, monkeypatch: pytest.MonkeyPatch, _clean_q_cluster_env: None) -> None:
        monkeypatch.setenv("DJANGO_Q_ENABLE_LONG_CLUSTER", "1")
        alt_clusters = resolve_q_cluster()["ALT_CLUSTERS"]

        assert isinstance(alt_clusters, dict)
        long_pool = alt_clusters["long"]
        assert long_pool == {
            "workers": 2,
            "timeout": 7200,
            "retry": 7500,
            "queue_limit": 20,
            "bulk": 10,
            "max_attempts": 1,
        }

    def test_long_pool_retry_exceeds_timeout(self, monkeypatch: pytest.MonkeyPatch, _clean_q_cluster_env: None) -> None:
        """django-q 硬要求 retry > timeout，否则长任务会在被杀前被重投一遍。"""
        monkeypatch.setenv("DJANGO_Q_ENABLE_LONG_CLUSTER", "true")
        long_pool = resolve_q_cluster()["ALT_CLUSTERS"]["long"]
        assert int(long_pool["retry"]) > int(long_pool["timeout"])

    @pytest.mark.parametrize("flag", ["1", "true", "yes"])
    def test_long_pool_flag_truthy_values(
        self, flag: str, monkeypatch: pytest.MonkeyPatch, _clean_q_cluster_env: None
    ) -> None:
        monkeypatch.setenv("DJANGO_Q_ENABLE_LONG_CLUSTER", flag)
        assert "long" in resolve_q_cluster()["ALT_CLUSTERS"]

    @pytest.mark.parametrize("flag", ["0", "false", "", "no"])
    def test_long_pool_flag_falsey_values(
        self, flag: str, monkeypatch: pytest.MonkeyPatch, _clean_q_cluster_env: None
    ) -> None:
        monkeypatch.setenv("DJANGO_Q_ENABLE_LONG_CLUSTER", flag)
        assert resolve_q_cluster()["ALT_CLUSTERS"] == {}

    def test_long_pool_env_overrides(self, monkeypatch: pytest.MonkeyPatch, _clean_q_cluster_env: None) -> None:
        monkeypatch.setenv("DJANGO_Q_ENABLE_LONG_CLUSTER", "1")
        monkeypatch.setenv("DJANGO_Q_LONG_WORKERS", "3")
        monkeypatch.setenv("DJANGO_Q_LONG_TIMEOUT", "5400")
        monkeypatch.setenv("DJANGO_Q_LONG_RETRY", "6000")
        monkeypatch.setenv("DJANGO_Q_LONG_QUEUE_LIMIT", "40")
        long_pool = resolve_q_cluster()["ALT_CLUSTERS"]["long"]

        assert long_pool["workers"] == 3
        assert long_pool["timeout"] == 5400
        assert long_pool["retry"] == 6000
        assert long_pool["queue_limit"] == 40

    def test_django_q_conf_loads_long_cluster(self, monkeypatch: pytest.MonkeyPatch, settings: Any) -> None:
        """Q_CLUSTER_NAME=long 时 django_q.conf 能把 ALT_CLUSTERS 合进来，不抛 KeyError。"""
        import importlib

        import django_q.conf as django_q_conf

        original_q_cluster = settings.Q_CLUSTER
        for name in _LONG_CLUSTER_ENV:
            monkeypatch.delenv(name, raising=False)
        try:
            monkeypatch.setenv("DJANGO_Q_ENABLE_LONG_CLUSTER", "1")
            monkeypatch.setenv("Q_CLUSTER_NAME", "long")
            settings.Q_CLUSTER = resolve_q_cluster(secret_key="test-secret")

            reloaded_conf = importlib.reload(django_q_conf).Conf
            assert reloaded_conf.CLUSTER_NAME == "long"
            assert reloaded_conf.WORKERS == 2
            assert reloaded_conf.TIMEOUT == 7200
            assert reloaded_conf.RETRY == 7500
            assert reloaded_conf.MAX_ATTEMPTS == 1
        finally:
            # 恢复全局 Conf：其他测试模块引用的是同一份 django_q.conf 模块状态
            monkeypatch.delenv("Q_CLUSTER_NAME", raising=False)
            monkeypatch.delenv("DJANGO_Q_ENABLE_LONG_CLUSTER", raising=False)
            settings.Q_CLUSTER = original_q_cluster
            importlib.reload(django_q_conf)


class TestLongClusterName:
    """``long_cluster_name()`` 的开关语义与 submit 的 cluster 透传。"""

    def test_none_when_alt_clusters_empty(self, settings: Any) -> None:
        settings.Q_CLUSTER = {"ALT_CLUSTERS": {}}
        assert long_cluster_name() is None

    def test_none_when_alt_clusters_key_missing(self, settings: Any) -> None:
        settings.Q_CLUSTER = {"name": "default"}
        assert long_cluster_name() is None

    def test_returns_long_when_pool_enabled(self, settings: Any) -> None:
        settings.Q_CLUSTER = {"ALT_CLUSTERS": {"long": {"workers": 2}}}
        assert long_cluster_name() == "long"

    def test_submit_passes_cluster_to_django_q(self, settings: Any) -> None:
        settings.Q_CLUSTER = {"ALT_CLUSTERS": {"long": {"workers": 2}}}
        with patch("django_q.tasks.async_task", return_value="task-id") as async_task_mock:
            TaskSubmissionService().submit("apps.demo.tasks.run", cluster=long_cluster_name())

        assert async_task_mock.call_args.kwargs["cluster"] == "long"

    def test_submit_omits_cluster_when_pool_disabled(self, settings: Any) -> None:
        """未启用时连 cluster 键都不传，默认队列行为与改前一致。"""
        settings.Q_CLUSTER = {"ALT_CLUSTERS": {}}
        with patch("django_q.tasks.async_task", return_value="task-id") as async_task_mock:
            TaskSubmissionService().submit("apps.demo.tasks.run", cluster=long_cluster_name())

        assert "cluster" not in async_task_mock.call_args.kwargs
