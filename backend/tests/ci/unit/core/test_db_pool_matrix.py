"""连接配置矩阵守卫：DEBUG × DB_POOL × DB_CONN_MAX_AGE 在 settings 里的求值结果。

真值来源是子进程导入 ``apiSystem.settings``（不 ``django.setup()``、不连库），
复用 ``devtools/perf_db_pool_matrix.py`` 的 ``probe_row``，矩阵口径只有一处。
完整矩阵与「当前 .env 取到什么」由 ``devtools/perf_db_pool_matrix.py`` 打印，
本文件只钉住不能回归的几条：默认关池、开池接管生命周期、pytest 强制关池。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest
from cryptography.fernet import Fernet

_MATRIX_PATH = Path(__file__).resolve().parents[4] / "devtools" / "perf_db_pool_matrix.py"


def _load_matrix() -> Any:
    spec = importlib.util.spec_from_file_location("perf_db_pool_matrix", _MATRIX_PATH)
    assert spec and spec.loader, f"无法加载矩阵探针：{_MATRIX_PATH}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def matrix() -> Any:
    return _load_matrix()


@pytest.fixture(scope="module")
def fernet_key() -> str:
    return Fernet.generate_key().decode()


class TestConnectionPoolMatrix:
    """把「默认现状」与「显式开池」的差异钉在 settings 求值层。"""

    def test_pool_unset_keeps_persistent_connection_defaults(self, matrix: Any, fernet_key: str) -> None:
        result = matrix.probe_row({"DJANGO_DEBUG": "true", "DB_POOL": "", "DB_CONN_MAX_AGE": ""}, fernet_key)
        assert result["pool"] is None
        assert result["conn_max_age"] == 60, "DEBUG 默认 60s（.env 可覆盖；此处 DB_CONN_MAX_AGE 置空）"
        assert result["health_checks"] is True

    def test_pool_enabled_takes_over_connection_lifetime(self, matrix: Any, fernet_key: str) -> None:
        """开池后 CONN_MAX_AGE 必须归零、探活交给池，ASGI 走 pooled_http 生命周期。"""
        result = matrix.probe_row({"DJANGO_DEBUG": "true", "DB_POOL": "1", "DB_CONN_MAX_AGE": ""}, fernet_key)
        assert result["pool"] == {
            "min_size": 2,
            "max_size": 16,
            "timeout": 10,
            "reset": "reset_pool_connection",
        }
        assert result["conn_max_age"] == 0
        assert result["health_checks"] is False

    def test_pool_size_env_overrides_defaults(self, matrix: Any, fernet_key: str) -> None:
        result = matrix.probe_row(
            {"DJANGO_DEBUG": "true", "DB_POOL": "1", "DB_POOL_MIN": "1", "DB_POOL_MAX": "8"}, fernet_key
        )
        assert (result["pool"]["min_size"], result["pool"]["max_size"]) == (1, 8)

    def test_pool_forced_off_under_pytest(self, matrix: Any, fernet_key: str) -> None:
        """测试库每次重建，池会持有失效连接——pytest 进程里 DB_POOL=1 必须无效。"""
        result = matrix.probe_row(
            {"DJANGO_DEBUG": "true", "DB_POOL": "1", "PERF100X_FAKE_PYTEST": "1", "DB_CONN_MAX_AGE": ""},
            fernet_key,
        )
        assert result["pool"] is None
        assert result["conn_max_age"] == 60
        assert result["health_checks"] is True

    def test_production_defaults_keep_metrics_middleware(self, matrix: Any, fernet_key: str) -> None:
        """DEBUG=false：中间件 21 层（含 RequestMetrics）、默认 600s 持久连接。"""
        result = matrix.probe_row({"DJANGO_DEBUG": "false", "DB_POOL": "", "DB_CONN_MAX_AGE": ""}, fernet_key)
        assert result["debug"] is False
        assert result["middleware"] == 21
        assert result["request_metrics_in_stack"] is True
        assert result["conn_max_age"] == 600
