"""b-0083-f7：身份证合并临时原图目录（MEDIA_ROOT/temp/）必须纳入定期清理。"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

from apps.core.tasking.cleanup_tasks import TEMP_CLEANUP_DIR_NAMES, cleanup_temp_files


def _write_with_epoch_mtime(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("stale")
    os.utime(path, (0, 0))


def test_cleanup_temp_files_removes_stale_id_card_temp_image(tmp_path):
    """检测失败落盘的 temp/ 原图必须被定期清理任务删除（修复前只扫 tmp/，文件留存）。"""
    stale = tmp_path / "temp" / "front_0123456789ab.jpg"
    _write_with_epoch_mtime(stale)

    with patch("apps.core.tasking.cleanup_tasks.settings") as mock_settings:
        mock_settings.MEDIA_ROOT = str(tmp_path)
        result = cleanup_temp_files(max_age_hours=1)

    assert result["skipped"] is False
    assert result["removed"] >= 1
    assert not stale.exists()


def test_cleanup_temp_files_still_skips_when_no_temp_dirs(tmp_path):
    """tmp/ 与 temp/ 都不存在时仍返回 skipped，不影响既有调度语义。"""
    with patch("apps.core.tasking.cleanup_tasks.settings") as mock_settings:
        mock_settings.MEDIA_ROOT = str(tmp_path)
        result = cleanup_temp_files(max_age_hours=1)

    assert result["skipped"] is True
    assert result["removed"] == 0


def test_id_card_temp_image_prefix_is_scanned_by_cleanup():
    """image_io.save_temp_image 的落盘顶层目录必须落在清理任务的扫描目录内。"""
    from apps.client.services.id_card_merge import image_io

    saved: dict[str, str] = {}

    def fake_save(name, content):
        saved["name"] = name
        return name

    upload = MagicMock()
    upload.name = "id-card-front.jpg"
    upload.read.return_value = b"\xff\xd8\xff\xe0"

    with patch.object(image_io, "default_storage") as mock_storage:
        mock_storage.save.side_effect = fake_save
        image_io.save_temp_image(upload, prefix="front", logger=MagicMock())

    top_dir = saved["name"].split("/")[0]
    assert top_dir in TEMP_CLEANUP_DIR_NAMES
