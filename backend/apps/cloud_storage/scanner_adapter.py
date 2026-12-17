"""Cloud storage folder scanner — adapts CloudStorageProvider to BoundFolderScanService interface."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath

from apps.cloud_storage.protocols import CloudFileInfo, CloudStorageProvider


@dataclass(frozen=True)
class ScannedFile:
    """Lightweight wrapper that mirrors Path properties used by BoundFolderScanService."""

    _info: CloudFileInfo
    _root: str

    @property
    def name(self) -> str:
        return self._info.name

    @property
    def stem(self) -> str:
        return PurePosixPath(self._info.name).stem

    @property
    def suffix(self) -> str:
        return PurePosixPath(self._info.name).suffix

    @property
    def as_posix(self) -> str:
        return self._info.path

    @property
    def stat(self) -> _FakeStat:
        return _FakeStat(size=self._info.size, mtime=self._info.modified_at)

    def relative_to(self, other: str) -> PurePosixPath:
        return PurePosixPath(self._info.path).relative_to(other)

    @property
    def parent(self) -> _FakeParent:
        return _FakeParent(path=self._info.path)


@dataclass(frozen=True)
class _FakeStat:
    size: int
    mtime: float


class _FakeParent:
    def __init__(self, path: str) -> None:
        self._path = path

    @property
    def name(self) -> str:
        return PurePosixPath(self._path).parent.name

    def relative_to(self, other: str) -> PurePosixPath:
        parent_posix = str(PurePosixPath(self._path).parent)
        return PurePosixPath(parent_posix).relative_to(other)


class CloudFolderScanner:
    """Collects PDF files from a CloudStorageProvider, matching the interface BoundFolderScanService expects."""

    def __init__(self, provider: CloudStorageProvider, root_path: str) -> None:
        self._provider = provider
        self._root = root_path.rstrip("/")
        self._absolute_root = root_path.startswith("/")

    def collect_pdf_files(self) -> list[ScannedFile]:
        """Recursively collect all PDF files from the bound folder."""
        results: list[ScannedFile] = []
        for dirpath, _subdirs, files in self._provider.walk(self._root):
            for f in files:
                if f.name.lower().endswith(".pdf"):
                    # 保留扫描根前缀：read_file_bytes / 导入链路都按 provider 根相对路径读取，
                    # 改写成扫描根相对路径会在扫描根非 provider 根时 404 或读到根下同名错误文件。
                    dir_part = dirpath.strip("/")
                    provider_path = f"{dir_part}/{f.name}" if dir_part and dir_part != "." else f.name
                    if self._absolute_root:
                        provider_path = f"/{provider_path}"
                    full_info = CloudFileInfo(
                        name=f.name,
                        path=provider_path,
                        is_dir=f.is_dir,
                        size=f.size,
                        modified_at=f.modified_at,
                    )
                    results.append(ScannedFile(_info=full_info, _root=self._root))
        results.sort(key=lambda x: x.as_posix)
        return results

    def read_file_bytes(self, scanned: ScannedFile) -> bytes:
        """Read file content from cloud storage."""
        return self._provider.read_file(scanned._info.path)
