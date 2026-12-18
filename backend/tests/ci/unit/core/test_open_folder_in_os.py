"""「打开文件夹」OS 层结果回传（不再裸 Popen 假成功）。

覆盖: apps/core/filesystem/browse_policy.py::open_folder_in_os。
"""

from __future__ import annotations

import subprocess
from unittest.mock import MagicMock, patch

import pytest

from apps.core.filesystem import browse_policy
from apps.core.filesystem.browse_policy import open_folder_in_os

_NO_DESKTOP_REASON = "服务器无图形桌面，请在客户端打开或复制路径"


def _completed(returncode: int) -> MagicMock:
    return MagicMock(returncode=returncode, stdout=b"", stderr=b"")


def test_linux_without_display_fails_without_spawning() -> None:
    """Linux 无 DISPLAY/WAYLAND_DISPLAY：直接判定失败，不再启动 xdg-open。"""
    with (
        patch.object(browse_policy.sys, "platform", "linux"),
        patch.dict("os.environ", {"DISPLAY": "", "WAYLAND_DISPLAY": ""}),
        patch.object(browse_policy.subprocess, "run") as run_mock,
    ):
        ok, reason = open_folder_in_os("/mnt/case")
    assert ok is False
    assert reason == _NO_DESKTOP_REASON
    run_mock.assert_not_called()


def test_linux_wayland_only_is_treated_as_desktop() -> None:
    """只有 WAYLAND_DISPLAY 的桌面同样允许打开。"""
    with (
        patch.object(browse_policy.sys, "platform", "linux"),
        patch.dict("os.environ", {"DISPLAY": "", "WAYLAND_DISPLAY": "wayland-0"}),
        patch.object(browse_policy.shutil, "which", return_value="/usr/bin/xdg-open"),
        patch.object(browse_policy.subprocess, "run", return_value=_completed(0)),
    ):
        ok, reason = open_folder_in_os("/mnt/case")
    assert (ok, reason) == (True, "")


def test_linux_missing_xdg_open_fails() -> None:
    with (
        patch.object(browse_policy.sys, "platform", "linux"),
        patch.dict("os.environ", {"DISPLAY": ":0"}),
        patch.object(browse_policy.shutil, "which", return_value=None),
        patch.object(browse_policy.subprocess, "run") as run_mock,
    ):
        ok, reason = open_folder_in_os("/mnt/case")
    assert ok is False
    assert "xdg-open" in reason
    run_mock.assert_not_called()


def test_linux_success_returns_true() -> None:
    with (
        patch.object(browse_policy.sys, "platform", "linux"),
        patch.dict("os.environ", {"DISPLAY": ":0"}),
        patch.object(browse_policy.shutil, "which", return_value="/usr/bin/xdg-open"),
        patch.object(browse_policy.subprocess, "run", return_value=_completed(0)) as run_mock,
    ):
        ok, reason = open_folder_in_os("/mnt/case")
    assert (ok, reason) == (True, "")
    run_mock.assert_called_once_with(
        ["/usr/bin/xdg-open", "/mnt/case"],
        timeout=browse_policy.OPEN_FOLDER_TIMEOUT_SECONDS,
        capture_output=True,
        check=False,
    )


def test_nonzero_returncode_reports_failure() -> None:
    """xdg-open 返回非零（典型：没有桌面会话）：如实回传失败，不再假成功。"""
    with (
        patch.object(browse_policy.sys, "platform", "linux"),
        patch.dict("os.environ", {"DISPLAY": ":0"}),
        patch.object(browse_policy.shutil, "which", return_value="/usr/bin/xdg-open"),
        patch.object(browse_policy.subprocess, "run", return_value=_completed(3)),
    ):
        ok, reason = open_folder_in_os("/mnt/case")
    assert ok is False
    assert "退出码 3" in reason


def test_timeout_reports_failure() -> None:
    with (
        patch.object(browse_policy.sys, "platform", "linux"),
        patch.dict("os.environ", {"DISPLAY": ":0"}),
        patch.object(browse_policy.shutil, "which", return_value="/usr/bin/xdg-open"),
        patch.object(
            browse_policy.subprocess,
            "run",
            side_effect=subprocess.TimeoutExpired(cmd="xdg-open", timeout=5),
        ),
    ):
        ok, reason = open_folder_in_os("/mnt/case")
    assert ok is False
    assert "超时" in reason


def test_os_error_reports_failure(caplog: pytest.LogCaptureFixture) -> None:
    with (
        patch.object(browse_policy.sys, "platform", "linux"),
        patch.dict("os.environ", {"DISPLAY": ":0"}),
        patch.object(browse_policy.shutil, "which", return_value="/usr/bin/xdg-open"),
        patch.object(browse_policy.subprocess, "run", side_effect=OSError("no such file")),
        caplog.at_level("WARNING"),
    ):
        ok, reason = open_folder_in_os("/mnt/case")
    assert ok is False
    assert "无法启动 xdg-open" in reason
    # 异常原文不返回外部用户，只进服务端日志（CodeQL py/stack-trace-exposure）
    assert "no such file" not in reason
    assert "no such file" in caplog.text


@pytest.mark.parametrize(("platform", "program"), [("darwin", "open"), ("win32", "explorer")])
def test_macos_and_windows_use_native_program(platform: str, program: str) -> None:
    """Darwin 用 open、Windows 用 explorer，同样按 returncode 判定成败。"""
    with (
        patch.object(browse_policy.sys, "platform", platform),
        patch.object(browse_policy.shutil, "which", return_value=f"/usr/bin/{program}"),
        patch.object(browse_policy.subprocess, "run", return_value=_completed(0)) as run_mock,
    ):
        ok, reason = open_folder_in_os("/tmp/case")
    assert (ok, reason) == (True, "")
    assert run_mock.call_args.args[0] == [f"/usr/bin/{program}", "/tmp/case"]


@pytest.mark.parametrize(("platform", "program"), [("darwin", "open"), ("win32", "explorer")])
def test_macos_and_windows_nonzero_reports_failure(platform: str, program: str) -> None:
    with (
        patch.object(browse_policy.sys, "platform", platform),
        patch.object(browse_policy.shutil, "which", return_value=f"/usr/bin/{program}"),
        patch.object(browse_policy.subprocess, "run", return_value=_completed(1)),
    ):
        ok, reason = open_folder_in_os("/tmp/case")
    assert ok is False
    assert program in reason
