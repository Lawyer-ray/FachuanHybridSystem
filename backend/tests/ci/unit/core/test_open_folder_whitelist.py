"""「打开文件夹」路径白名单与浏览根同源（覆盖 FOLDER_BROWSE_ROOTS 中的 /mnt 等）。

覆盖: apps/core/filesystem/browse_policy.py::is_open_folder_allowed。
"""

from __future__ import annotations

from pathlib import Path

from apps.core.filesystem.browse_policy import is_open_folder_allowed


def test_allows_path_under_configured_browse_root(tmp_path: Path, settings) -> None:  # type: ignore[no-untyped-def]
    root = tmp_path / "mnt"
    target = root / "case-folder"
    target.mkdir(parents=True)
    settings.FOLDER_BROWSE_ROOTS = [str(root)]
    settings.MEDIA_ROOT = str(tmp_path / "media")

    assert is_open_folder_allowed(str(target)) is True


def test_rejects_path_outside_browse_roots(tmp_path: Path, settings) -> None:  # type: ignore[no-untyped-def]
    root = tmp_path / "mnt"
    root.mkdir()
    outside = tmp_path / "secret"
    outside.mkdir()
    settings.FOLDER_BROWSE_ROOTS = [str(root)]
    settings.MEDIA_ROOT = str(tmp_path / "media")

    assert is_open_folder_allowed(str(outside)) is False
