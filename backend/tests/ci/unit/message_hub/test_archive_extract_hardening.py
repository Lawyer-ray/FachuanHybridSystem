"""B-INJ-13：bsdtar 解压加 `--no-same-permissions` + 解压后拒符号链接 / 硬链接。"""

from __future__ import annotations

import os
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from apps.core.exceptions import ValidationException


def _zip_bytes(entries: dict[str, bytes]) -> bytes:
    import io

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


class TestBsdtarHardening:
    def _fake_proc(self, returncode: int = 0, stderr: bytes = b"") -> Any:
        return subprocess.CompletedProcess(args=["bsdtar"], returncode=returncode, stdout=b"", stderr=stderr)

    def test_passes_no_same_permissions_flag(self, tmp_path: Path) -> None:
        from apps.message_hub.services.archive_extract_service import _expand_with_bsdtar

        captured: list[list[str]] = []

        def fake_run(cmd: list[str], **kwargs: Any) -> Any:
            captured.append(cmd)
            out = Path(cmd[cmd.index("-C") + 1])
            (out / "ok.txt").write_bytes(b"hi")
            return self._fake_proc()

        with (
            patch("apps.message_hub.services.archive_extract_service.shutil.which", return_value="/usr/bin/bsdtar"),
            patch("apps.message_hub.services.archive_extract_service.subprocess.run", side_effect=fake_run),
        ):
            result = _expand_with_bsdtar(tmp_path / "a.rar", "a.rar", tmp_path)
        assert [f.name for f in result] == ["ok.txt"]
        cmd = captured[0]
        assert "--no-same-permissions" in cmd
        assert "--no-same-owner" in cmd

    def test_symlink_in_extracted_tree_rejected(self, tmp_path: Path) -> None:
        from apps.message_hub.services.archive_extract_service import _expand_with_bsdtar

        def fake_run(cmd: list[str], **kwargs: Any) -> Any:
            out = Path(cmd[cmd.index("-C") + 1])
            (out / "escape").symlink_to("/etc/passwd")
            return self._fake_proc()

        with (
            patch("apps.message_hub.services.archive_extract_service.shutil.which", return_value="/usr/bin/bsdtar"),
            patch("apps.message_hub.services.archive_extract_service.subprocess.run", side_effect=fake_run),
            pytest.raises(ValidationException, match="符号链接"),
        ):
            _expand_with_bsdtar(tmp_path / "a.rar", "a.rar", tmp_path)

    def test_hardlink_in_extracted_tree_rejected(self, tmp_path: Path) -> None:
        from apps.message_hub.services.archive_extract_service import _expand_with_bsdtar

        def fake_run(cmd: list[str], **kwargs: Any) -> Any:
            out = Path(cmd[cmd.index("-C") + 1])
            original = out / "a.txt"
            original.write_bytes(b"hi")
            os.link(original, out / "b.txt")  # 同一 inode → st_nlink == 2
            return self._fake_proc()

        with (
            patch("apps.message_hub.services.archive_extract_service.shutil.which", return_value="/usr/bin/bsdtar"),
            patch("apps.message_hub.services.archive_extract_service.subprocess.run", side_effect=fake_run),
            pytest.raises(ValidationException, match="硬链接"),
        ):
            _expand_with_bsdtar(tmp_path / "a.rar", "a.rar", tmp_path)

    def test_bsdtar_zip_plumbing_still_works(self, tmp_path: Path) -> None:
        """既有行为不变：不含链接的条目正常展开。"""
        import shutil as _shutil

        from apps.message_hub.services.archive_extract_service import _expand_with_bsdtar

        if _shutil.which("bsdtar") is None:
            pytest.skip("本机无 bsdtar")
        tpath = tmp_path / "arch.bin"
        tpath.write_bytes(_zip_bytes({"a.txt": b"hi"}))
        result = _expand_with_bsdtar(tpath, "载荷.zip", tmp_path)
        assert [f.name for f in result] == ["a.txt"]


class TestNoSamePermissionsFlagOnRealBsdtar:
    def test_real_bsdtar_extract_ok(self) -> None:
        import shutil as _shutil

        if _shutil.which("bsdtar") is None:
            pytest.skip("本机无 bsdtar")
        with tempfile.TemporaryDirectory() as td:
            from apps.message_hub.services.archive_extract_service import _expand_with_bsdtar

            tpath = Path(td) / "arch.bin"
            tpath.write_bytes(_zip_bytes({"ok.pdf": b"%PDF-1.4"}))
            result = _expand_with_bsdtar(tpath, "载荷.zip", Path(td))
        assert result and result[0].name == "ok.pdf"
