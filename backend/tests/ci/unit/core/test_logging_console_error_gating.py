"""本机不再把每条 ERROR 打两遍：``console_error`` 只在 Docker 下挂。

2026-12-04：开发终端上 stdout 与 stderr 是同一个终端，一条失败请求的 ERROR 被
``console`` 与 ``console_error`` 各打一遍，看起来像两次失败，误导过一次排查方向。
Docker 下 stdout/stderr 分离是有意的（日志收集要分流），因此只在 ``is_docker`` 时挂。

``file_error`` 不受影响——终端降噪不等于丢日志，error.log 仍每条 ERROR 落一次。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from apps.core.infrastructure import logging as logging_module

#: 当前在 LOGGING 里显式列出 console_error 的 logger；新增条目应同时加进这里
_CONSOLE_ERROR_LOGGERS = (
    "django",
    "django.request",
    "api",
    "apps",
    "plugins",
    "apps.core.llm",
    "RapidOCR",
    "rapidocr",
    "onnxruntime",
    "mcp_server",
    "gunicorn.error",
)


@pytest.fixture(autouse=True)
def _default_log_file_handlers_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """本文件断言的是「文件日志还在」的生产形态：外部 shell 留着
    DJANGO_LOG_FILE_HANDLERS=0 的话，file_error 会被整批摘掉。"""
    monkeypatch.delenv("DJANGO_LOG_FILE_HANDLERS", raising=False)


def _config(tmp_path: Path, *, is_docker: bool, test_run: bool = False) -> dict[str, Any]:
    """按指定环境生成 LOGGING 配置（配置项取默认值，日志目录落到 tmp_path）。

    ``test_run`` 必须显式定下：这些用例断言的是**生产形态**的 handler 组，而它们
    本身就跑在 pytest 里——不钉住 ``_is_test_run`` 就会被「测试日志收进 test.log」
    那条分支改写（见 test_log_isolation.py）。
    """
    with (
        mock.patch.object(logging_module, "_safe_get_config", lambda key, default=None: default),
        mock.patch.object(logging_module, "_is_docker_environment", return_value=is_docker),
        mock.patch.object(logging_module, "_is_test_run", return_value=test_run),
    ):
        return logging_module.get_logging_config(tmp_path, debug=False)


class TestConsoleErrorGatedOffLocally:
    """非 Docker（本机开发终端）：ERROR 只走 stdout，不再镜像到 stderr。"""

    def test_api_logger_keeps_console_only(self, tmp_path: Path) -> None:
        config = _config(tmp_path, is_docker=False)

        handlers = config["loggers"]["api"]["handlers"]

        assert "console" in handlers
        assert "console_error" not in handlers

    @pytest.mark.parametrize("logger_name", _CONSOLE_ERROR_LOGGERS)
    def test_every_logger_drops_console_error(self, tmp_path: Path, logger_name: str) -> None:
        config = _config(tmp_path, is_docker=False)

        assert "console_error" not in config["loggers"][logger_name]["handlers"]

    def test_root_drops_console_error(self, tmp_path: Path) -> None:
        config = _config(tmp_path, is_docker=False)

        assert "console_error" not in config["root"]["handlers"]

    def test_file_error_still_attached(self, tmp_path: Path) -> None:
        config = _config(tmp_path, is_docker=False)

        assert "file_error" in config["loggers"]["api"]["handlers"]
        assert "file_error" in config["root"]["handlers"]

    def test_handler_definition_is_kept(self, tmp_path: Path) -> None:
        """部署侧仍按名字解析 console_error：定义本身不能删。"""
        config = _config(tmp_path, is_docker=False)

        handler = config["handlers"]["console_error"]

        assert handler["level"] == "ERROR"
        assert handler["class"] == "logging.StreamHandler"


class TestConsoleErrorAttachedInDocker:
    """Docker：stderr 分离有意义，console_error 必须照旧挂上。"""

    def test_api_logger_keeps_console_error(self, tmp_path: Path) -> None:
        config = _config(tmp_path, is_docker=True)

        assert "console_error" in config["loggers"]["api"]["handlers"]

    @pytest.mark.parametrize("logger_name", _CONSOLE_ERROR_LOGGERS)
    def test_every_logger_keeps_console_error(self, tmp_path: Path, logger_name: str) -> None:
        config = _config(tmp_path, is_docker=True)

        assert "console_error" in config["loggers"][logger_name]["handlers"]

    def test_root_keeps_console_error(self, tmp_path: Path) -> None:
        config = _config(tmp_path, is_docker=True)

        assert "console_error" in config["root"]["handlers"]
