"""测试运行不往 api.log / error.log 里写：真错误要独占 error.log。

背景（2026-12-08 四天日志盘点）：``backend/logs/error.log`` 被 pytest 与开发
服务器共用，741 条 ERROR 里约 47% 是测试自己注入的假错误（``RuntimeError: boom``、
``db error``、``test.docx``、``broken.xml``）。判哪条是真错误只能拿 ``api.log``
里「注册占位符服务」每分钟上百条反推 pytest 的启动窗口——事后猜。

现在测试进程的文件日志统一收进 ``logs/test.log``，生产/开发形态不变。
"""

from __future__ import annotations

from pathlib import Path
from unittest import mock

import pytest

from apps.core.infrastructure import logging as logging_module


def _config(tmp_path: Path, *, test_run: bool) -> dict:
    """按指定形态生成 LOGGING 配置（配置项取默认值，日志目录落到 tmp_path）。"""
    with (
        mock.patch.object(logging_module, "_safe_get_config", lambda key, default=None: default),
        mock.patch.object(logging_module, "_is_docker_environment", return_value=False),
        mock.patch.object(logging_module, "_is_test_run", return_value=test_run),
    ):
        return logging_module.get_logging_config(tmp_path, debug=False)


class TestTestRunDetection:
    """三条判据各自独立可测，互不依赖进程环境。"""

    @pytest.mark.parametrize(
        "argv",
        [["pytest"], ["/venv/bin/pytest", "tests/ci"], ["py.test", "-q"], ["manage.py", "test", "apps.core"]],
    )
    def test_argv_marks_test(self, argv: list[str]):
        assert logging_module._argv_marks_test(argv) is True

    @pytest.mark.parametrize(
        "argv",
        [
            ["manage.py", "runserver"],
            ["manage.py", "qcluster"],
            ["gunicorn", "apiSystem.wsgi"],
            ["manage.py", "migrate"],
        ],
    )
    def test_argv_of_real_processes_is_not_test(self, argv: list[str]):
        assert logging_module._argv_marks_test(argv) is False

    def test_modules_marks_test(self):
        assert logging_module._modules_mark_test({"pytest": object()}) is True
        assert logging_module._modules_mark_test({"django": object()}) is False

    def test_pytest_current_test_env_marks_test_run(self, monkeypatch):
        monkeypatch.delenv("DJANGO_LOG_TO_TEST_FILE", raising=False)
        monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/x.py::test_y (call)")
        assert logging_module._is_test_run() is True

    def test_escape_hatch_forces_production_layout(self, monkeypatch):
        monkeypatch.setenv("DJANGO_LOG_TO_TEST_FILE", "0")
        monkeypatch.setenv("PYTEST_CURRENT_TEST", "tests/x.py::test_y (call)")
        assert logging_module._is_test_run() is False


class TestTestRunIsolation:
    def test_file_handlers_point_to_single_test_log(self, tmp_path: Path):
        config = _config(tmp_path, test_run=True)

        assert config["handlers"]["file_test"]["filename"] == str(tmp_path / "logs" / "test.log")

    @pytest.mark.parametrize("logger_name", ["api", "apps", "django", "plugins", "apps.core.llm", "mcp_server"])
    def test_no_production_file_handlers_attached(self, tmp_path: Path, logger_name: str):
        config = _config(tmp_path, test_run=True)

        handlers = config["loggers"][logger_name]["handlers"]
        for name in ("file_api", "file_error", "file_sql"):
            assert name not in handlers
        assert handlers.count("file_test") == 1

    def test_root_attaches_test_log_only(self, tmp_path: Path):
        config = _config(tmp_path, test_run=True)

        assert config["root"]["handlers"].count("file_test") == 1
        assert "file_error" not in config["root"]["handlers"]

    def test_db_backend_logger_writes_no_file(self, tmp_path: Path):
        """SQL 日志在测试里是纯噪声（每个用例几百条）。"""
        config = _config(tmp_path, test_run=True)

        assert config["loggers"]["django.db.backends"]["handlers"] == []

    def test_console_still_attached(self, tmp_path: Path):
        """收进 test.log 不等于不出终端：pytest 里 -s 仍要看得见。"""
        config = _config(tmp_path, test_run=True)

        assert "console" in config["loggers"]["apps"]["handlers"]


class TestProductionLayoutUnchanged:
    def test_error_log_attached_when_not_test_run(self, tmp_path: Path):
        config = _config(tmp_path, test_run=False)

        assert "file_error" in config["loggers"]["apps"]["handlers"]
        assert "file_api" in config["loggers"]["apps"]["handlers"]
        assert "file_test" not in config["handlers"]

    def test_error_log_filename_is_error_log(self, tmp_path: Path):
        config = _config(tmp_path, test_run=False)

        assert config["handlers"]["file_error"]["filename"] == str(tmp_path / "logs" / "error.log")
