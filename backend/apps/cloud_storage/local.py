"""Local filesystem provider — wraps pathlib, zero behavior change."""

from __future__ import annotations

import logging
import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .protocols import CloudFileInfo

logger = logging.getLogger(__name__)


class LocalProvider:
    """Read/write files on the local filesystem via pathlib."""

    def __init__(self, root: str = "/") -> None:
        self._root = Path(root).expanduser().resolve()

    def _resolve(self, path: str) -> Path:
        resolved = (self._root / path).resolve()
        if not resolved.is_relative_to(self._root):
            raise OSError(f"路径逃逸: {path} 不在根目录 {self._root} 内")
        return resolved

    def list_directory(self, path: str) -> list[CloudFileInfo]:
        target = self._resolve(path)
        results: list[CloudFileInfo] = []
        try:
            for child in target.iterdir():
                try:
                    stat = child.stat()
                    results.append(
                        CloudFileInfo(
                            name=child.name,
                            path=str(child.relative_to(self._root)),
                            is_dir=child.is_dir(),
                            size=stat.st_size if child.is_file() else 0,
                            modified_at=stat.st_mtime,
                        )
                    )
                except (OSError, PermissionError):
                    logger.debug("列目录时 stat 条目失败（已跳过）: path=%s", child, exc_info=True)
                    continue
        except (OSError, PermissionError):
            return []
        results.sort(key=lambda x: x.name.lower())
        return results

    def read_file(self, path: str) -> bytes:
        target = self._resolve(path)
        return target.read_bytes()

    async def aread_file(self, path: str) -> bytes:
        """异步读取文件内容"""
        import asyncio

        target = self._resolve(path)
        return await asyncio.to_thread(target.read_bytes)

    def write_file(self, path: str, content: bytes) -> None:
        target = self._resolve(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    def upload_file(self, local_path: str | Path, remote_path: str) -> None:
        """流式复制本地大文件到目标目录（适用于 Google Drive 桌面端同步目录/外置盘/NAS）。"""
        target = self._resolve(remote_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(Path(local_path), target)

    def test_connection(self) -> dict[str, Any]:
        """检查本地/挂载同步目录是否存在且可写，并返回磁盘空间信息。"""
        if not self._root.exists():
            raise FileNotFoundError(f"目录不存在：{self._root}")
        if not self._root.is_dir():
            raise NotADirectoryError(f"路径不是目录：{self._root}")
        if not os.access(self._root, os.W_OK):
            raise PermissionError(f"目录不可写：{self._root}")
        usage = shutil.disk_usage(self._root)
        return {
            "path": str(self._root),
            "total_bytes": usage.total,
            "used_bytes": usage.used,
            "free_bytes": usage.free,
            "writable": True,
        }

    def mkdir(self, path: str) -> None:
        target = self._resolve(path)
        target.mkdir(parents=True, exist_ok=True)

    def exists(self, path: str) -> bool:
        return self._resolve(path).exists()

    def is_dir(self, path: str) -> bool:
        return self._resolve(path).is_dir()

    def delete_file(self, path: str) -> None:
        target = self._resolve(path)
        if target.exists() and target.is_file():
            target.unlink()

    def get_file_info(self, path: str) -> CloudFileInfo | None:
        target = self._resolve(path)
        if not target.exists():
            return None
        try:
            stat = target.stat()
            return CloudFileInfo(
                name=target.name,
                path=str(target.relative_to(self._root)),
                is_dir=target.is_dir(),
                size=stat.st_size if target.is_file() else 0,
                modified_at=stat.st_mtime,
            )
        except (OSError, PermissionError):
            return None

    def walk(self, path: str) -> Iterator[tuple[str, list[str], list[CloudFileInfo]]]:
        target = self._resolve(path)
        for abs_root, dirs, files in os.walk(target):
            root_path = Path(abs_root)
            if not root_path.is_relative_to(self._root):
                break
            rel_root = str(root_path.relative_to(self._root))
            file_infos = []
            for f in files:
                fp = root_path / f
                try:
                    stat = fp.stat()
                    if not fp.is_relative_to(self._root):
                        continue
                    file_infos.append(
                        CloudFileInfo(
                            name=f,
                            path=str(fp.relative_to(self._root)),
                            is_dir=False,
                            size=stat.st_size,
                            modified_at=stat.st_mtime,
                        )
                    )
                except (OSError, PermissionError):
                    logger.debug("遍历目录时 stat 文件失败（已跳过）: path=%s", fp, exc_info=True)
                    continue
            yield (rel_root, dirs, file_infos)
