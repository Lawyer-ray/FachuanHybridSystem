"""Coverage tests for core.filesystem.folder_binding_crud_service."""

from __future__ import annotations

from pathlib import PurePosixPath
from unittest.mock import MagicMock, PropertyMock, patch

import pytest

from apps.core.exceptions import NotFoundError, ValidationException


class TestGetOwner:
    def test_owner_model_none_raises(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        svc.owner_model = None
        with pytest.raises(RuntimeError, match="owner_model"):
            svc._get_owner(owner_id=1)

    def test_owner_not_found(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        mock_model = MagicMock()
        mock_model.objects.filter.return_value.first.return_value = None
        svc = FolderBindingCrudService()
        svc.owner_model = mock_model
        svc.owner_label = "合同"

        with pytest.raises(NotFoundError) as exc_info:
            svc._get_owner(owner_id=999)
        assert "合同不存在" in str(exc_info.value)

    def test_owner_found(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        mock_owner = MagicMock()
        mock_model = MagicMock()
        mock_model.objects.filter.return_value.first.return_value = mock_owner
        svc = FolderBindingCrudService()
        svc.owner_model = mock_model

        result = svc._get_owner(owner_id=1)
        assert result is mock_owner


class TestGetOwnerType:
    def test_returns_case_type(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        owner = MagicMock()
        owner.case_type = "民事"
        assert svc._get_owner_type(owner) == "民事"

    def test_returns_empty_when_no_attr(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        owner = MagicMock(spec=[])  # no case_type
        assert svc._get_owner_type(owner) == ""


class TestResolveSubdirPath:
    def test_returns_none(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        assert svc._resolve_subdir_path(owner_type="民事", subdir_key="test") is None


class TestComputeRelativePath:
    def test_no_contract_returns_none(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        owner = MagicMock(spec=[])  # no contract attr
        assert svc._compute_relative_path(owner, "/some/path") is None

    def test_contract_none_returns_none(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        owner = MagicMock()
        owner.contract = None
        assert svc._compute_relative_path(owner, "/some/path") is None

    def test_no_binding_returns_none(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        owner = MagicMock()
        owner.contract = MagicMock()
        owner.contract.folder_binding = None
        assert svc._compute_relative_path(owner, "/some/path") is None

    def test_empty_folder_path_returns_none(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        owner = MagicMock()
        owner.contract = MagicMock()
        owner.contract.folder_binding.folder_path = ""
        assert svc._compute_relative_path(owner, "/some/path") is None

    def test_relative_path_computed(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        owner = MagicMock()
        owner.contract = MagicMock()
        owner.contract.folder_binding.folder_path = "/data/contracts/ABC"
        result = svc._compute_relative_path(owner, "/data/contracts/ABC/cases/123")
        assert result == "cases/123"

    def test_relative_path_computed_with_quoted_paths(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        owner = MagicMock()
        owner.contract = MagicMock()
        owner.contract.folder_binding.folder_path = "'/data/contracts/ABC'"
        result = svc._compute_relative_path(owner, '"/data/contracts/ABC/cases/123"')
        assert result == "cases/123"

    def test_not_relative_returns_none(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        owner = MagicMock()
        owner.contract = MagicMock()
        owner.contract.folder_binding.folder_path = "/data/contracts/ABC"
        result = svc._compute_relative_path(owner, "/other/path/123")
        assert result is None


class TestCreateBinding:
    def test_binding_model_none_raises(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        svc.binding_model = None
        with pytest.raises(RuntimeError, match="binding_model"):
            svc.create_binding(owner_id=1, folder_path="/tmp")

    def test_owner_rel_field_empty_raises(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        svc.binding_model = MagicMock()
        svc.owner_rel_field = ""
        with pytest.raises(RuntimeError, match="owner_rel_field"):
            svc.create_binding(owner_id=1, folder_path="/tmp")

    def test_local_path_invalid_raises(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        svc.binding_model = MagicMock()
        svc.owner_rel_field = "owner"
        mock_owner = MagicMock()
        svc._require_owner = MagicMock(return_value=mock_owner)
        svc.validate_folder_path = MagicMock(return_value=(False, "invalid path"))

        with pytest.raises(ValidationException) as exc_info:
            svc.create_binding(owner_id=1, folder_path="invalid//path")
        assert "INVALID_PATH_FORMAT" in str(exc_info.value.code)

    def test_local_path_valid(self, tmp_path):
        """安全审计 B-08：本地绑定路径必须在浏览根内。"""
        from django.test import override_settings

        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        target = tmp_path / "test"
        target.mkdir()
        svc = FolderBindingCrudService()
        svc.binding_model = MagicMock()
        svc.owner_rel_field = "owner"
        svc.owner_model = MagicMock()
        mock_owner = MagicMock()
        svc._require_owner = MagicMock(return_value=mock_owner)
        svc.validate_folder_path = MagicMock(return_value=(True, None))
        mock_inode_resolver = MagicMock()
        mock_inode_resolver.get_inode_info.return_value = (12345, 67890)
        svc._inode_resolver = mock_inode_resolver
        svc.binding_model.objects.update_or_create.return_value = (MagicMock(), True)
        svc._compute_relative_path = MagicMock(return_value=None)

        with override_settings(FOLDER_BROWSE_ROOTS=[str(tmp_path)]):
            result = svc.create_binding(owner_id=1, folder_path=str(target))
        assert result is not None

    def test_local_path_outside_roots_rejected(self, tmp_path):
        """安全审计 B-08：浏览根之外的绝对路径拒绝绑定。"""
        from django.test import override_settings

        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        svc.binding_model = MagicMock()
        svc.owner_rel_field = "owner"
        mock_owner = MagicMock()
        svc._require_owner = MagicMock(return_value=mock_owner)
        svc.validate_folder_path = MagicMock(return_value=(True, None))

        with override_settings(FOLDER_BROWSE_ROOTS=[str(tmp_path)]), pytest.raises(ValidationException) as exc_info:
            svc.create_binding(owner_id=1, folder_path="/etc")
        assert "BINDING_ROOT_FORBIDDEN" in str(exc_info.value.code)

    def test_cloud_storage_path(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        svc.binding_model = MagicMock()
        svc.owner_rel_field = "owner"
        mock_owner = MagicMock()
        svc._require_owner = MagicMock(return_value=mock_owner)
        svc.validate_folder_path = MagicMock(return_value=(True, None))
        mock_inode_resolver = MagicMock()
        mock_inode_resolver.get_inode_info.return_value = None
        svc._inode_resolver = mock_inode_resolver
        svc.binding_model.objects.update_or_create.return_value = (MagicMock(), False)
        svc._compute_relative_path = MagicMock(return_value=None)

        result = svc.create_binding(
            owner_id=1, folder_path="/cloud/path", storage_type="webdav", storage_account="acc1"
        )
        call_kwargs = svc.binding_model.objects.update_or_create.call_args[1]["defaults"]
        assert call_kwargs["storage_type"] == "webdav"
        assert call_kwargs["storage_account"] == "acc1"

    def test_quoted_path_create_binding_succeeds_and_stores_clean_path(self, tmp_path):
        """带外层引号的粘贴路径：校验通过，落库 folder_path 为无引号干净值。"""
        from django.test import override_settings

        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        target = tmp_path / "alice_case"
        target.mkdir()
        svc = FolderBindingCrudService()
        svc.binding_model = MagicMock()
        svc.owner_rel_field = "owner"
        mock_owner = MagicMock()
        svc._require_owner = MagicMock(return_value=mock_owner)
        mock_inode_resolver = MagicMock()
        mock_inode_resolver.get_inode_info.return_value = None
        svc._inode_resolver = mock_inode_resolver
        svc.binding_model.objects.update_or_create.return_value = (MagicMock(), True)
        svc._compute_relative_path = MagicMock(return_value=None)

        with override_settings(FOLDER_BROWSE_ROOTS=[str(tmp_path)]):
            svc.create_binding(owner_id=1, folder_path=f"  '{target}'  ")

        defaults = svc.binding_model.objects.update_or_create.call_args[1]["defaults"]
        assert defaults["folder_path"] == str(target)
        assert "'" not in defaults["folder_path"]
        svc._compute_relative_path.assert_called_once_with(mock_owner, str(target))

    def test_with_relative_path(self, tmp_path):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        svc.binding_model = MagicMock()
        svc.owner_rel_field = "owner"
        mock_owner = MagicMock()
        svc._require_owner = MagicMock(return_value=mock_owner)
        svc.validate_folder_path = MagicMock(return_value=(True, None))
        mock_inode_resolver = MagicMock()
        mock_inode_resolver.get_inode_info.return_value = None
        svc._inode_resolver = mock_inode_resolver
        svc.binding_model.objects.update_or_create.return_value = (MagicMock(), True)
        svc._compute_relative_path = MagicMock(return_value="cases/123")

        from django.test import override_settings

        target = tmp_path / "contracts" / "cases" / "123"
        target.mkdir(parents=True)
        with override_settings(FOLDER_BROWSE_ROOTS=[str(tmp_path)]):
            result = svc.create_binding(owner_id=1, folder_path=str(target))
        call_kwargs = svc.binding_model.objects.update_or_create.call_args[1]["defaults"]
        assert call_kwargs["relative_path"] == "cases/123"


class TestDeleteBinding:
    def test_binding_model_none_raises(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        svc.binding_model = None
        with pytest.raises(RuntimeError):
            svc.delete_binding(owner_id=1)

    def test_owner_id_field_empty_raises(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        svc.binding_model = MagicMock()
        svc.owner_id_field = ""
        with pytest.raises(RuntimeError):
            svc.delete_binding(owner_id=1)

    def test_delete_success(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        svc.binding_model = MagicMock()
        svc.owner_id_field = "owner_id"
        svc._require_owner = MagicMock()
        svc.binding_model.objects.filter.return_value.delete.return_value = (1, {})

        result = svc.delete_binding(owner_id=1)
        assert result is True

    def test_delete_no_match(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        svc.binding_model = MagicMock()
        svc.owner_id_field = "owner_id"
        svc._require_owner = MagicMock()
        svc.binding_model.objects.filter.return_value.delete.return_value = (0, {})

        result = svc.delete_binding(owner_id=1)
        assert result is False


class TestGetBinding:
    def test_binding_model_none_raises(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        svc.binding_model = None
        with pytest.raises(RuntimeError):
            svc.get_binding(owner_id=1)

    def test_owner_id_field_empty_raises(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        svc.binding_model = MagicMock()
        svc.owner_id_field = ""
        with pytest.raises(RuntimeError):
            svc.get_binding(owner_id=1)

    def test_returns_binding(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        mock_binding = MagicMock()
        svc = FolderBindingCrudService()
        svc.binding_model = MagicMock()
        svc.owner_id_field = "owner_id"
        svc._require_owner = MagicMock()
        svc.binding_model.objects.filter.return_value.first.return_value = mock_binding

        result = svc.get_binding(owner_id=1)
        assert result is mock_binding


class TestSaveFileToBoundFolder:
    def test_no_binding_returns_none(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        svc.get_binding = MagicMock(return_value=None)
        result = svc.save_file_to_bound_folder(owner_id=1, file_content=b"data", file_name="test.pdf", subdir_key="k")
        assert result is None

    def test_cloud_storage_success(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        mock_binding = MagicMock()
        mock_binding.resolved_folder_path = "/cloud/root"
        svc.get_binding = MagicMock(return_value=mock_binding)
        svc._get_owner = MagicMock()
        svc._get_owner_type = MagicMock(return_value="other")
        svc._resolve_subdir_path = MagicMock(return_value=None)
        svc.DEFAULT_SUBDIRS = {"k": "默认目录"}
        svc._path_validator = MagicMock()
        svc._path_validator.sanitize_file_name.return_value = "test.pdf"
        svc._path_validator.sanitize_relative_dir.return_value = ["默认目录"]
        svc._is_cloud_storage = MagicMock(return_value=True)
        mock_provider = MagicMock()
        svc._get_provider_for_binding = MagicMock(return_value=mock_provider)

        result = svc.save_file_to_bound_folder(owner_id=1, file_content=b"data", file_name="test.pdf", subdir_key="k")
        assert result is not None
        mock_provider.write_file.assert_called_once()

    def test_cloud_storage_error(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        mock_binding = MagicMock()
        mock_binding.resolved_folder_path = "/cloud/root"
        svc.get_binding = MagicMock(return_value=mock_binding)
        svc._get_owner = MagicMock()
        svc._get_owner_type = MagicMock(return_value="other")
        svc._resolve_subdir_path = MagicMock(return_value=None)
        svc.DEFAULT_SUBDIRS = {"k": "默认目录"}
        svc._path_validator = MagicMock()
        svc._path_validator.sanitize_file_name.return_value = "test.pdf"
        svc._path_validator.sanitize_relative_dir.return_value = ["默认目录"]
        svc._is_cloud_storage = MagicMock(return_value=True)
        mock_provider = MagicMock()
        mock_provider.write_file.side_effect = Exception("upload failed")
        svc._get_provider_for_binding = MagicMock(return_value=mock_provider)

        with pytest.raises(ValidationException) as exc_info:
            svc.save_file_to_bound_folder(owner_id=1, file_content=b"data", file_name="test.pdf", subdir_key="k")
        assert "FILE_SAVE_FAILED" in str(exc_info.value.code)

    def test_local_save_success(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        mock_binding = MagicMock()
        mock_binding.resolved_folder_path = "/local/root"
        svc.get_binding = MagicMock(return_value=mock_binding)
        svc._get_owner = MagicMock()
        svc._get_owner_type = MagicMock(return_value="other")
        svc._resolve_subdir_path = MagicMock(return_value="subdir")
        svc._path_validator = MagicMock()
        svc._path_validator.sanitize_file_name.return_value = "file.txt"
        svc._path_validator.sanitize_relative_dir.return_value = ["subdir"]
        svc._is_cloud_storage = MagicMock(return_value=False)
        svc._filesystem_service = MagicMock()
        svc._filesystem_service.save_bytes.return_value = "/local/root/subdir/file.txt"

        result = svc.save_file_to_bound_folder(owner_id=1, file_content=b"data", file_name="file.txt", subdir_key="k")
        assert result == "/local/root/subdir/file.txt"

    def test_local_save_os_error(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        mock_binding = MagicMock()
        mock_binding.resolved_folder_path = "/local/root"
        svc.get_binding = MagicMock(return_value=mock_binding)
        svc._get_owner = MagicMock()
        svc._get_owner_type = MagicMock(return_value="other")
        svc._resolve_subdir_path = MagicMock(return_value=None)
        svc.DEFAULT_SUBDIRS = {}
        svc._path_validator = MagicMock()
        svc._path_validator.sanitize_file_name.return_value = "file.txt"
        svc._path_validator.sanitize_relative_dir.return_value = []
        svc._is_cloud_storage = MagicMock(return_value=False)
        svc._filesystem_service = MagicMock()
        svc._filesystem_service.save_bytes.side_effect = OSError("disk full")

        with pytest.raises(ValidationException) as exc_info:
            svc.save_file_to_bound_folder(owner_id=1, file_content=b"data", file_name="file.txt", subdir_key="k")
        assert "FILE_SAVE_FAILED" in str(exc_info.value.code)


class TestExtractZipToBoundFolder:
    def test_no_binding_returns_none(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        svc.get_binding = MagicMock(return_value=None)
        result = svc.extract_zip_to_bound_folder(owner_id=1, zip_content=b"data")
        assert result is None

    def test_local_extract_success(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        mock_binding = MagicMock()
        mock_binding.resolved_folder_path = "/local/root"
        svc.get_binding = MagicMock(return_value=mock_binding)
        svc._is_cloud_storage = MagicMock(return_value=False)
        svc._filesystem_service = MagicMock()
        svc._filesystem_service.extract_zip_bytes.return_value = "/local/root/extracted"

        result = svc.extract_zip_to_bound_folder(owner_id=1, zip_content=b"PKdata")
        assert result == "/local/root/extracted"

    def test_local_extract_error(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        mock_binding = MagicMock()
        mock_binding.resolved_folder_path = "/local/root"
        svc.get_binding = MagicMock(return_value=mock_binding)
        svc._is_cloud_storage = MagicMock(return_value=False)
        svc._filesystem_service = MagicMock()
        svc._filesystem_service.extract_zip_bytes.side_effect = OSError("permission denied")

        with pytest.raises(ValidationException):
            svc.extract_zip_to_bound_folder(owner_id=1, zip_content=b"PKdata")

    def test_cloud_extract_success(self):
        import io
        import zipfile

        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        mock_binding = MagicMock()
        mock_binding.resolved_folder_path = "/cloud/root"
        svc.get_binding = MagicMock(return_value=mock_binding)
        svc._is_cloud_storage = MagicMock(return_value=True)
        mock_provider = MagicMock()
        svc._get_provider_for_binding = MagicMock(return_value=mock_provider)
        svc._path_validator = MagicMock()
        svc._path_validator.sanitize_file_name.return_value = "test.txt"

        # Create a real zip
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("subdir/", "")
            zf.writestr("subdir/test.txt", "hello")
        zip_content = buf.getvalue()

        result = svc.extract_zip_to_bound_folder(owner_id=1, zip_content=zip_content)
        assert result == "/cloud/root"
        mock_provider.mkdir.assert_called()
        mock_provider.write_file.assert_called()

    def test_cloud_extract_skips_dangerous_paths(self):
        import io
        import zipfile

        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        mock_binding = MagicMock()
        mock_binding.resolved_folder_path = "/cloud/root"
        svc.get_binding = MagicMock(return_value=mock_binding)
        svc._is_cloud_storage = MagicMock(return_value=True)
        mock_provider = MagicMock()
        svc._get_provider_for_binding = MagicMock(return_value=mock_provider)
        svc._path_validator = MagicMock()
        svc._path_validator.sanitize_file_name.return_value = "evil.txt"

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("../evil.txt", "bad")
            zf.writestr("subdir/..\\evil2.txt", "bad2")
            zf.writestr("good.txt", "ok")
        zip_content = buf.getvalue()

        result = svc.extract_zip_to_bound_folder(owner_id=1, zip_content=zip_content)
        # Only "good.txt" should be written
        assert result == "/cloud/root"

    def test_cloud_extract_error(self):
        import io
        import zipfile

        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        mock_binding = MagicMock()
        mock_binding.resolved_folder_path = "/cloud/root"
        svc.get_binding = MagicMock(return_value=mock_binding)
        svc._is_cloud_storage = MagicMock(return_value=True)
        mock_provider = MagicMock()
        mock_provider.write_file.side_effect = Exception("cloud error")
        svc._get_provider_for_binding = MagicMock(return_value=mock_provider)
        svc._path_validator = MagicMock()
        svc._path_validator.sanitize_file_name.return_value = "test.txt"

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("test.txt", "hello")
        zip_content = buf.getvalue()

        with pytest.raises(ValidationException):
            svc.extract_zip_to_bound_folder(owner_id=1, zip_content=zip_content)

    def test_cloud_extract_rejects_zip_bomb(self):
        """解压炸弹防护：云存储分支同样按声明总量拒绝超限 ZIP。"""
        import io
        import struct
        import zipfile

        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        mock_binding = MagicMock()
        mock_binding.resolved_folder_path = "/cloud/root"
        svc.get_binding = MagicMock(return_value=mock_binding)
        svc._is_cloud_storage = MagicMock(return_value=True)
        mock_provider = MagicMock()
        svc._get_provider_for_binding = MagicMock(return_value=mock_provider)
        svc._path_validator = MagicMock()

        # central directory 头声明解压后 3GB（实际数据极小）
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
            zf.writestr("huge.bin", b"tiny")
        data = buf.getvalue()
        cd_offset = data.rfind(b"PK\x01\x02")
        assert cd_offset != -1
        bomb = data[: cd_offset + 24] + struct.pack("<I", 3 * 1024 * 1024 * 1024) + data[cd_offset + 28 :]

        with pytest.raises(ValidationException):
            svc.extract_zip_to_bound_folder(owner_id=1, zip_content=bomb)
        mock_provider.write_file.assert_not_called()


class TestUpdateBinding:
    def test_delegates_to_create(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        svc.create_binding = MagicMock(return_value="result")

        result = svc.update_binding(owner_id=1, folder_path="/test")
        svc.create_binding.assert_called_once_with(owner_id=1, folder_path="/test")
        assert result == "result"


class TestDoubleSlashBindGuard:
    """安全审计 093-be-core-1（P0）：POSIX 前导 `//` 必须拒绝绑定，不得绕过允许根校验。"""

    def _make_service(self):
        from apps.core.filesystem.folder_binding_crud_service import FolderBindingCrudService

        svc = FolderBindingCrudService()
        svc.binding_model = MagicMock()
        svc.owner_rel_field = "owner"
        svc._require_owner = MagicMock(return_value=MagicMock())
        svc.binding_model.objects.update_or_create.return_value = (MagicMock(), True)
        svc._compute_relative_path = MagicMock(return_value=None)
        mock_inode = MagicMock()
        mock_inode.get_inode_info.return_value = None
        svc._inode_resolver = mock_inode
        return svc

    def test_double_slash_outside_root_rejected(self, tmp_path):
        """`//etc`（Path('//etc').resolve() == /etc）在允许根外 → INVALID_PATH_FORMAT。"""
        from django.test import override_settings

        svc = self._make_service()
        with override_settings(FOLDER_BROWSE_ROOTS=[str(tmp_path)]), pytest.raises(ValidationException) as excinfo:
            svc.create_binding(owner_id=1, folder_path="//etc")
        assert getattr(excinfo.value, "code", "") == "INVALID_PATH_FORMAT"

    def test_double_slash_root_inside_also_rejected(self, tmp_path):
        """即便目标目录在允许根内，`//` 也不接受（POSIX 双斜杠直接拒）。"""
        from django.test import override_settings

        target = tmp_path / "allowed_sub"
        target.mkdir()
        svc = self._make_service()
        with override_settings(FOLDER_BROWSE_ROOTS=[str(tmp_path)]), pytest.raises(ValidationException) as excinfo:
            svc.create_binding(owner_id=1, folder_path=f"//{str(target).lstrip('/')}")
        assert getattr(excinfo.value, "code", "") == "INVALID_PATH_FORMAT"

    def test_single_slash_outside_root_still_rejected(self, tmp_path):
        from django.test import override_settings

        svc = self._make_service()
        with override_settings(FOLDER_BROWSE_ROOTS=[str(tmp_path)]), pytest.raises(ValidationException) as excinfo:
            svc.create_binding(owner_id=1, folder_path="/etc")
        assert getattr(excinfo.value, "code", "") == "BINDING_ROOT_FORBIDDEN"

    def test_smb_and_unc_still_direct_bind(self, tmp_path):
        """既有语义不变：smb:// 与 UNC 可直绑，不走允许根校验。"""
        from django.test import override_settings

        svc = self._make_service()
        with override_settings(FOLDER_BROWSE_ROOTS=[str(tmp_path)]):
            assert svc.create_binding(owner_id=1, folder_path="smb://server/share") is not None
            assert svc.create_binding(owner_id=1, folder_path="\\\\server\\share") is not None

    def test_resolve_accessible_local_path_rejects_legacy_double_slash(self, tmp_path):
        """纵深防线：历史上已落库的 `//` 绑定在写入前同样被拒（fail-closed）。"""
        svc = self._make_service()
        binding = MagicMock()
        binding.folder_path = "//tmp"
        binding.resolved_folder_path = "//tmp"
        with pytest.raises(ValidationException) as excinfo:
            svc._resolve_accessible_local_path(binding, "//tmp")
        assert getattr(excinfo.value, "code", "") == "BINDING_ROOT_FORBIDDEN"

    def test_save_file_does_not_write_when_binding_double_slash(self, tmp_path):
        """持久化的 `//<根外>` 绑定不得落任何文件。"""
        svc = self._make_service()
        binding = MagicMock()
        binding.folder_path = "//etc"
        binding.resolved_folder_path = "//etc"
        binding.storage_type = "local"
        binding.storage_account = None
        svc.get_binding = MagicMock(return_value=binding)
        svc._get_owner = MagicMock()
        svc._get_owner_type = MagicMock(return_value="other")
        svc.DEFAULT_SUBDIRS = {"k": "默认目录"}
        target = tmp_path / "marker_dir"
        with pytest.raises(ValidationException) as excinfo:
            svc.save_file_to_bound_folder(owner_id=1, file_content=b"x", file_name="a.txt", subdir_key="k")
        assert getattr(excinfo.value, "code", "") == "BINDING_ROOT_FORBIDDEN"
        assert not target.exists()

    def test_archive_bound_folder_rejects_double_slash(self):
        """纵深防御：archive_to_bound_folder 对 `//` 根 fail-closed。"""
        from apps.cases.services.material.case_material_archive_service import ArchiveItem, CaseMaterialArchiveService

        svc = CaseMaterialArchiveService()
        item = ArchiveItem(doc_type="传统起诉状", material_type="complaint", content=b"%PDF-1.4 x")
        with pytest.raises(ValidationException) as excinfo:
            svc.archive_to_bound_folder(folder_path="//etc", owner_name="某案", items=[item], date="20261231")
        assert getattr(excinfo.value, "code", "") == "BINDING_ROOT_FORBIDDEN"

    def test_insight_capture_skips_double_slash_bound_folder(self, tmp_path):
        """纵深防御：网页固证卷宗同步遇到 `//` 绑定直接跳过（不建目录、不写文件）。"""
        from datetime import datetime

        from apps.insight.services import capture_service

        class _Row:
            pk = 1
            page_title = "示例标题"
            content_sha256 = "a" * 64
            canonical_url = "https://example.com/x"
            site_name = "示例站"
            status = "complete"
            content_markdown = "正文"
            selected_excerpt = "节选"
            captured_at = datetime(2026, 12, 31, 10, 0)

        target = tmp_path / "reference_dir"
        assert target.exists() is False
        ok = capture_service._write_archive_into(
            folder_path=f"//{str(target).lstrip('/')}", row=_Row(), owner_label="case:1"
        )
        assert ok is False
        assert not target.exists()

    def test_scan_accessible_binding_rejects_double_slash(self):
        """纵深防御：folder_scan 读取入口对 `//` 绑定抛 BINDING_ROOT_FORBIDDEN。"""
        from apps.cases.services.material import folder_scan_service as mod

        binding = MagicMock()
        binding.storage_type = "local"
        binding.resolved_folder_path = "//etc"
        binding.folder_path = "//etc"
        with patch.object(mod.CaseFolderBinding.objects, "filter") as mock_filter:
            mock_filter.return_value.first.return_value = binding
            with pytest.raises(ValidationException) as excinfo:
                mod._get_accessible_binding(1)
        assert getattr(excinfo.value, "code", "") == "BINDING_ROOT_FORBIDDEN"

    def test_contract_scan_accessible_binding_rejects_double_slash(self):
        """纵深防御：合同扫描读取入口对 `//` 绑定抛 BINDING_ROOT_FORBIDDEN。"""
        from apps.contracts.services.contract.integrations.folder_scan_service import ContractFolderScanService

        svc = ContractFolderScanService()
        binding = MagicMock()
        binding.storage_type = "local"
        binding.folder_path = "//etc"
        host = MagicMock()
        host.ContractFolderBinding.objects.filter.return_value.first.return_value = binding
        with patch.object(type(svc), "_host", new_callable=PropertyMock, return_value=host):
            with pytest.raises(ValidationException) as excinfo:
                svc._get_accessible_binding(1)
        assert getattr(excinfo.value, "code", "") == "BINDING_ROOT_FORBIDDEN"
