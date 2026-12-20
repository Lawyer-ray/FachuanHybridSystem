"""LibreOffice headless 转换的 profile 隔离与超时进程组回收。

覆盖: apps/core/services/libreoffice.py 的 build_soffice_convert_command / run_soffice_convert。
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from apps.core.services.libreoffice import build_soffice_convert_command, run_soffice_convert


def test_build_soffice_convert_command_uses_isolated_user_profile(tmp_path: Path) -> None:
    profile = tmp_path / "profile"
    profile.mkdir()
    cmd = build_soffice_convert_command(
        "/usr/bin/soffice",
        convert_to="docx",
        output_dir=str(tmp_path / "out"),
        inputs=["/tmp/a.doc"],
        profile_dir=str(profile),
    )
    assert cmd[0] == "/usr/bin/soffice"
    assert "--headless" in cmd
    assert "--norestore" in cmd
    assert f"-env:UserInstallation={profile.as_uri()}" in cmd
    assert cmd[cmd.index("--convert-to") + 1] == "docx"
    assert cmd[cmd.index("--outdir") + 1] == str(tmp_path / "out")
    assert cmd[-1] == "/tmp/a.doc"


def test_run_soffice_convert_uses_distinct_profiles_per_call(tmp_path: Path) -> None:
    captured: list[list[str]] = []
    fake_proc = MagicMock()
    fake_proc.communicate.return_value = ("", "")
    fake_proc.returncode = 0

    def fake_popen(cmd: list[str], **kwargs: object) -> MagicMock:
        captured.append(list(cmd))
        return fake_proc

    with patch("apps.core.services.libreoffice.subprocess.Popen", side_effect=fake_popen):
        for _ in range(2):
            result = run_soffice_convert(
                "/usr/bin/soffice",
                convert_to="pdf",
                output_dir=str(tmp_path),
                inputs=[str(tmp_path / "a.docx")],
                timeout=10,
            )
            assert result.returncode == 0

    assert len(captured) == 2
    profile_args = [[arg for arg in cmd if arg.startswith("-env:UserInstallation=")] for cmd in captured]
    assert all(len(args) == 1 for args in profile_args)
    assert profile_args[0] != profile_args[1]
    for args in profile_args:
        profile_dir = Path(args[0].split("=", 1)[1].removeprefix("file://"))
        assert not profile_dir.exists()
    for cmd in captured:
        assert "--convert-to" in cmd
        assert "pdf" in cmd


def test_run_soffice_convert_timeout_kills_process_group(tmp_path: Path) -> None:
    fake_proc = MagicMock()
    fake_proc.pid = 4321
    fake_proc.communicate.side_effect = [
        subprocess.TimeoutExpired(cmd="soffice", timeout=5),
        ("", ""),
    ]
    with patch("apps.core.services.libreoffice.subprocess.Popen", return_value=fake_proc):
        with patch("apps.core.services.libreoffice.os.getpgid", return_value=4321):
            with patch("apps.core.services.libreoffice.os.killpg") as killpg:
                with pytest.raises(subprocess.TimeoutExpired):
                    run_soffice_convert(
                        "/usr/bin/soffice",
                        convert_to="pdf",
                        output_dir=str(tmp_path),
                        inputs=["/tmp/a.docx"],
                        timeout=5,
                    )
    killpg.assert_called_once()
    assert killpg.call_args.args[0] == 4321
