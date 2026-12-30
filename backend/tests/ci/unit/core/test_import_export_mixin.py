"""apps/core/admin/mixins/import_export_mixin.py 文件解压逻辑单元测试。

聚焦校验：
- 正常 files/ 成员走 default_storage.save() 还原；
- Zip Slip 恶意路径（..）被拒绝且不落盘；
- 已存在的 storage 键不会覆盖（保持原语义）。
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from apps.core.admin.mixins import import_export_mixin as mixin_mod
from apps.core.admin.mixins.import_export_mixin import AdminImportExportMixin


@pytest.fixture
def mixin() -> AdminImportExportMixin:
    return AdminImportExportMixin()


def _make_zip(members: list[tuple[str, bytes]]) -> zipfile.ZipFile:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in members:
            zf.writestr(name, content)
    buf.seek(0)
    return zipfile.ZipFile(buf)


def test_extract_files_saves_through_default_storage(mixin: AdminImportExportMixin) -> None:
    zf = _make_zip([("files/client_docs/a.pdf", b"pdf-bytes")])

    with (
        patch(
            "apps.core.services.storage_service._get_media_root",
            return_value=str(Path("/fake/media").resolve()),
        ),
        patch("django.core.files.storage.default_storage.save") as mock_save,
        patch("django.core.files.storage.default_storage.exists", return_value=False) as mock_exists,
    ):
        mixin._extract_files(zf)

    mock_exists.assert_called_once_with("client_docs/a.pdf")
    mock_save.assert_called_once()
    name_arg, file_arg = mock_save.call_args[0]
    assert name_arg == "client_docs/a.pdf"
    assert file_arg.read() == b"pdf-bytes"


def test_extract_files_skips_existing_storage_key(mixin: AdminImportExportMixin) -> None:
    zf = _make_zip([("files/client_docs/a.pdf", b"pdf-bytes")])

    with (
        patch(
            "apps.core.services.storage_service._get_media_root",
            return_value=str(Path("/fake/media").resolve()),
        ),
        patch("django.core.files.storage.default_storage.save") as mock_save,
        patch("django.core.files.storage.default_storage.exists", return_value=True),
    ):
        mixin._extract_files(zf)

    mock_save.assert_not_called()


def test_extract_files_rejects_zip_slip(mixin: AdminImportExportMixin) -> None:
    zf = _make_zip([("files/../../etc/passwd", b"evil")])

    with (
        patch(
            "apps.core.services.storage_service._get_media_root",
            return_value=str(Path("/fake/media").resolve()),
        ),
        patch("django.core.files.storage.default_storage.save") as mock_save,
    ):
        mixin._extract_files(zf)

    mock_save.assert_not_called()


# ── ZIP 解压上限（安全审计 B-INJ-08）─────────────────────────────


class _FakeUpload:
    def __init__(self, payload: bytes, *, declared_size: int | None = None) -> None:
        self._payload = payload
        self.size = len(payload) if declared_size is None else declared_size

    def read(self) -> bytes:
        return self._payload


def _zip_bytes(members: list[tuple[str, bytes]], *, compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression) as zf:
        for name, content in members:
            zf.writestr(name, content)
    return buf.getvalue()


def test_validate_zip_limits_rejects_compression_ratio_bomb(mixin: AdminImportExportMixin) -> None:
    """高压缩比（zip bomb 形态）必须拒绝——即使解压后大小远低于单成员上限。"""
    bomb = b"A" * (2 * 1024 * 1024)
    zf = zipfile.ZipFile(io.BytesIO(_zip_bytes([("data.json", bomb)])))

    with pytest.raises(ValueError, match="压缩比过高"):
        mixin._validate_zip_limits(zf)


def test_validate_zip_limits_rejects_oversized_member(mixin: AdminImportExportMixin) -> None:
    zf = zipfile.ZipFile(io.BytesIO(_zip_bytes([("files/a.bin", b"x" * 1024)], compression=zipfile.ZIP_STORED)))

    with patch.object(mixin_mod, "IMPORT_MAX_MEMBER_BYTES", 512):
        with pytest.raises(ValueError, match="解压后过大"):
            mixin._validate_zip_limits(zf)


def test_validate_zip_limits_rejects_oversized_total(mixin: AdminImportExportMixin) -> None:
    members = [(f"files/{i}.bin", b"x" * 600) for i in range(3)]
    zf = zipfile.ZipFile(io.BytesIO(_zip_bytes(members, compression=zipfile.ZIP_STORED)))

    with patch.object(mixin_mod, "IMPORT_MAX_TOTAL_BYTES", 1000):
        with pytest.raises(ValueError, match="解压后总量过大"):
            mixin._validate_zip_limits(zf)


def test_process_import_rejects_oversized_upload_by_declared_size(mixin: AdminImportExportMixin) -> None:
    payload = _zip_bytes([("data.json", b"{}")])
    uploaded = _FakeUpload(payload, declared_size=mixin_mod.IMPORT_MAX_ZIP_BYTES + 1)

    with pytest.raises(ValueError, match="ZIP 文件过大"):
        mixin._process_import(uploaded, "tester")


def test_process_import_rejects_oversized_upload_by_actual_bytes(mixin: AdminImportExportMixin) -> None:
    payload = _zip_bytes([("data.json", b"{}")])
    uploaded = _FakeUpload(payload, declared_size=10)  # 声明值不可信，按实际字节数兜底

    with patch.object(mixin_mod, "IMPORT_MAX_ZIP_BYTES", 10):
        with pytest.raises(ValueError, match="ZIP 文件过大"):
            mixin._process_import(uploaded, "tester")


def test_extract_files_also_enforces_zip_limits(mixin: AdminImportExportMixin) -> None:
    """直接调 _extract_files（绕过 _process_import）也必须走上限校验。"""
    zf = _make_zip([("files/a.bin", b"x" * 1024)])

    with patch.object(mixin_mod, "IMPORT_MAX_MEMBER_BYTES", 512):
        with pytest.raises(ValueError, match="解压后过大"):
            mixin._extract_files(zf)


# ── 导出 ZIP 路径逃逸（安全审计 096-be-core-2）──────────────────────


class _DummyExportAdmin(AdminImportExportMixin):
    export_model_name = "client"

    def __init__(self, file_paths: list[str]) -> None:
        self._file_paths = file_paths

    def serialize_queryset(self, queryset: object) -> list[dict[str, object]]:
        return [{"name": "placeholder"}]

    def get_file_paths(self, queryset: object) -> list[str]:
        return list(self._file_paths)


def _zip_members(response: object) -> tuple[list[str], dict[str, bytes]]:
    with zipfile.ZipFile(io.BytesIO(response.content)) as zf:  # type: ignore[attr-defined]
        names = zf.namelist()
        return names, {name: zf.read(name) for name in names}


class TestExportZipPathContainment:
    def test_relative_file_inside_media_root_is_packed(self, tmp_path: Path) -> None:
        media = tmp_path / "media"
        target = media / "client_docs" / "ok.pdf"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"placeholder-pdf")
        admin = _DummyExportAdmin(["client_docs/ok.pdf"])

        with patch("apps.core.services.storage_service._get_media_root", return_value=str(media)):
            response = admin._build_zip_response(object(), "out.zip")

        names, contents = _zip_members(response)
        assert "data.json" in names
        assert "files/client_docs/ok.pdf" in names
        assert contents["files/client_docs/ok.pdf"] == b"placeholder-pdf"

    def test_absolute_traversal_and_symlink_paths_are_skipped(self, tmp_path: Path) -> None:
        media = tmp_path / "media"
        (media / "client_docs").mkdir(parents=True)
        (media / "client_docs" / "ok.pdf").write_bytes(b"inside")
        outside = tmp_path / "outside-secret.txt"
        outside.write_text("outside-content", encoding="utf-8")
        symlink_escape = media / "client_docs" / "escape.txt"
        symlink_escape.symlink_to(outside)

        admin = _DummyExportAdmin(
            [
                str(outside),
                f"/{outside}",
                "../outside-secret.txt",
                "client_docs/../outside-secret.txt",
                "client_docs/../../outside-secret.txt",
                "client_docs\\..\\outside-secret.txt",
                "client_docs/escape.txt",
                "client_docs/ok.pdf",
            ]
        )

        with patch("apps.core.services.storage_service._get_media_root", return_value=str(media)):
            response = admin._build_zip_response(object(), "out.zip")

        names, contents = _zip_members(response)
        assert sorted(names) == ["data.json", "files/client_docs/ok.pdf"]
        assert b"outside-content" not in b"".join(contents.values())

    def test_missing_media_root_skips_all_files(self, tmp_path: Path) -> None:
        relative_file = tmp_path / "client_docs" / "ok.pdf"
        relative_file.parent.mkdir(parents=True)
        relative_file.write_bytes(b"placeholder")
        admin = _DummyExportAdmin(["client_docs/ok.pdf"])

        with patch("apps.core.services.storage_service._get_media_root", return_value=None):
            response = admin._build_zip_response(object(), "out.zip")

        names, _contents = _zip_members(response)
        assert names == ["data.json"]
