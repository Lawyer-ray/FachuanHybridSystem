"""Tests for smoke_check management command uncovered branches."""

from __future__ import annotations

import subprocess
from typing import Any
from unittest.mock import MagicMock, PropertyMock, patch

import pytest
from django.core.management.base import CommandError
from django.test import Client


class TestMaybeSwitchSqliteDb:
    """Cover _maybe_switch_sqlite_db branches."""

    def _cmd(self):
        from apps.automation.management.commands.smoke_check import Command

        return Command()

    def test_none_path_returns_early(self):
        cmd = self._cmd()
        cmd._maybe_switch_sqlite_db(None)
        assert not hasattr(cmd, "_database_path") or cmd._database_path is None

    def test_non_sqlite_engine_ignored(self):
        cmd = self._cmd()
        with patch("apps.automation.management.commands.smoke_check.settings") as mock_settings:
            mock_settings.DATABASES = {"default": {"ENGINE": "django.db.backends.postgresql"}}
            cmd._maybe_switch_sqlite_db("/tmp/test.db")
        assert not hasattr(cmd, "_database_path") or cmd._database_path is None

    def test_sqlite_switches_db(self):
        cmd = self._cmd()
        with (
            patch("apps.automation.management.commands.smoke_check.settings") as mock_settings,
            patch("apps.automation.management.commands.smoke_check.connections") as mock_conn,
            patch("apps.automation.management.commands.smoke_check.Path") as mock_path_cls,
        ):
            mock_settings.DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3"}}
            mock_path_instance = MagicMock()
            mock_path_instance.parent = MagicMock()
            mock_path_cls.return_value = mock_path_instance
            mock_conn.all.return_value = []

            cmd._maybe_switch_sqlite_db("/tmp/test.db")
            # sqlite 引擎下应切换 DB：建父目录 + 记录路径 + 关闭连接
            mock_path_cls.assert_called_once_with("/tmp/test.db")
            mock_path_instance.parent.mkdir.assert_called_once_with(parents=True, exist_ok=True)
            assert cmd._database_path is not None
            assert mock_settings.DATABASES["default"]["NAME"] is not None
            mock_conn.all.assert_called_once()


class TestEnsureSmokeSuperuser:
    """Cover _ensure_smoke_superuser branches."""

    def _cmd(self):
        from apps.automation.management.commands.smoke_check import Command

        return Command()

    def test_existing_user_not_staff(self):
        cmd = self._cmd()
        mock_user = MagicMock()
        mock_user.is_staff = False
        mock_user.save = MagicMock()

        with patch("apps.automation.management.commands.smoke_check.get_user_model") as mock_get_model:
            mock_model = MagicMock()
            mock_model.objects.filter.return_value.first.return_value = mock_user
            mock_get_model.return_value = mock_model

            result = cmd._ensure_smoke_superuser()
            mock_user.save.assert_called_once_with(update_fields=["is_staff"])

    def test_existing_user_already_staff(self):
        cmd = self._cmd()
        mock_user = MagicMock()
        mock_user.is_staff = True

        with patch("apps.automation.management.commands.smoke_check.get_user_model") as mock_get_model:
            mock_model = MagicMock()
            mock_model.objects.filter.return_value.first.return_value = mock_user
            mock_get_model.return_value = mock_model

            result = cmd._ensure_smoke_superuser()
            mock_user.save.assert_not_called()

    def test_creates_new_superuser(self):
        cmd = self._cmd()
        with (
            patch("apps.automation.management.commands.smoke_check.get_user_model") as mock_get_model,
            patch("apps.automation.management.commands.smoke_check.settings") as mock_settings,
        ):
            mock_model = MagicMock()
            mock_model.objects.filter.return_value.first.return_value = None
            mock_model.objects.create_superuser.return_value = "new_user"
            mock_get_model.return_value = mock_model
            mock_settings.SMOKE_ADMIN_PASSWORD = "test_pass"

            result = cmd._ensure_smoke_superuser()
            # 安全审计 C-03：返回 (user, 是否新建)
            assert result[0] == "new_user"
            assert result[1] is True
            mock_model.objects.create_superuser.assert_called_once()


class TestCheckAdminPages:
    """Cover _check_admin_pages."""

    def _cmd(self):
        from apps.automation.management.commands.smoke_check import Command

        return Command()

    def test_success(self):
        cmd = self._cmd()
        client = MagicMock()
        client.get.return_value = MagicMock(status_code=200)
        cmd._check_admin_pages(client)
        # 三个 admin 页面全部 GET 且状态码 200，不抛 CommandError
        assert client.get.call_count == 3

    def test_failure_raises(self):
        from django.core.management.base import CommandError

        cmd = self._cmd()
        client = MagicMock()
        client.get.return_value = MagicMock(status_code=403)
        with pytest.raises(CommandError, match="Admin 冒烟失败"):
            cmd._check_admin_pages(client)


class TestCheckWebsocket:
    """Cover _check_websocket (should be a no-op now)."""

    def _cmd(self):
        from apps.automation.management.commands.smoke_check import Command

        return Command()

    def test_websocket_check_skipped(self):
        cmd = self._cmd()
        client = MagicMock()
        user = MagicMock()
        # websocket 已下线：应为 no-op 且不触碰 client/user
        result = cmd._check_websocket(client, user)
        assert result is None
        client.get.assert_not_called()


class TestCheckDiskSpace:
    """Cover _check_disk_space branches."""

    def _cmd(self):
        from apps.automation.management.commands.smoke_check import Command

        return Command()

    def test_critical_raises(self):
        from django.core.management.base import CommandError

        cmd = self._cmd()
        cmd.stdout = MagicMock()
        with patch("apps.core.tasking.cleanup_tasks.check_disk_space") as mock_check:
            mock_check.return_value = {"status": "critical", "used_pct": 96, "available_gb": 1, "total_gb": 50}
            with pytest.raises(CommandError, match="磁盘空间严重不足"):
                cmd._check_disk_space(85.0, 95.0)

    def test_warning_prints(self):
        cmd = self._cmd()
        cmd.stdout = MagicMock()
        with patch("apps.core.tasking.cleanup_tasks.check_disk_space") as mock_check:
            mock_check.return_value = {"status": "warning", "used_pct": 90, "available_gb": 5, "total_gb": 50}
            cmd._check_disk_space(85.0, 95.0)
        assert cmd.stdout.write.called

    def test_ok_prints(self):
        cmd = self._cmd()
        cmd.stdout = MagicMock()
        with patch("apps.core.tasking.cleanup_tasks.check_disk_space") as mock_check:
            mock_check.return_value = {"status": "ok", "used_pct": 50, "available_gb": 25, "total_gb": 50}
            cmd._check_disk_space(85.0, 95.0)
        assert cmd.stdout.write.called


class TestSmokeQTask:
    """Cover smoke_q_task."""

    def test_addition(self):
        from apps.automation.management.commands.smoke_check import smoke_q_task

        assert smoke_q_task(20, 22) == 42


class TestDummyServices:
    """Cover _DummyAutoNamerService and _DummyDocumentProcessorService."""

    def test_dummy_auto_namer(self):
        from apps.automation.management.commands.smoke_check import _DummyAutoNamerService

        svc = _DummyAutoNamerService()
        file_mock = MagicMock()
        file_mock.name = "test.pdf"
        result = svc.process_document_for_naming(file_mock, None, None)
        assert result["text"] == "ok"

    def test_dummy_doc_processor(self):
        from apps.automation.management.commands.smoke_check import _DummyDocumentProcessorService

        svc = _DummyDocumentProcessorService()
        file_mock = MagicMock()
        file_mock.name = "test.pdf"
        result = svc.process_uploaded_document(file_mock)
        assert result["text"] == "ok"
        assert result["file_name"] == "test.pdf"


def _daemon_proc() -> MagicMock:
    """常驻 qcluster 替身：没被 terminate/kill 之前 wait 必超时（真实 qcluster 不自退）。"""
    proc = MagicMock(returncode=None)

    def _wait(timeout: float | None = None) -> int:
        if proc.returncode is None:
            raise subprocess.TimeoutExpired(cmd="manage.py qcluster", timeout=timeout or 0)
        return proc.returncode

    proc.wait.side_effect = _wait
    proc.terminate.side_effect = lambda: setattr(proc, "returncode", 0)
    proc.kill.side_effect = lambda: setattr(proc, "returncode", -9)
    return proc


class TestCheckDjangoQ:
    """qcluster 是常驻进程：`_check_django_q` 的收尾必须先 terminate，不能裸 wait（审计 b-0040-f1）。"""

    def test_qcluster_is_stopped_instead_of_leaking(self) -> None:
        from apps.automation.management.commands.smoke_check import Command

        for task in (MagicMock(success=True, result="42"), MagicMock(success=False, stopped=True, result="boom")):
            proc = _daemon_proc()
            with (
                patch("apps.automation.management.commands.smoke_check.SubprocessRunner") as runner_cls,
                patch("apps.core.tasking.submit_task", return_value="smoke-task-id"),
                patch("django_q.models.Task") as task_model,
            ):
                runner_cls.return_value.popen.return_value = proc
                task_model.objects.filter.return_value.first.return_value = task
                try:
                    Command()._check_django_q()
                except CommandError:
                    pass
            assert proc.terminate.called
