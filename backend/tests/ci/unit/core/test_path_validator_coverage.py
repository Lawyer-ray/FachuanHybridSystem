"""Coverage tests for core.filesystem.path_validator."""

from unittest.mock import MagicMock

import pytest

from apps.core.exceptions import ValidationException
from apps.core.filesystem.path_validator import FolderPathValidator, normalize_folder_path


class TestFolderPathValidator:
    def _make(self):
        return FolderPathValidator()

    # -- is_network_path --
    def test_is_network_path_smb(self):
        v = self._make()
        assert v.is_network_path("smb://server/share") is True

    def test_is_network_path_unc(self):
        v = self._make()
        assert v.is_network_path("\\\\server\\share") is True

    def test_is_network_path_posix_double_slash(self):
        """B-INJ-23：`//host/share` 在 POSIX 上 Path.resolve() 会折成 `/host/share`，
        必须归为网络路径，不能当本地路径浏览/绑定。"""
        v = self._make()
        assert v.is_network_path("//host/share") is True
        assert v.is_network_path("  //host/share/sub") is True

    def test_is_network_path_single_slash_still_local(self):
        v = self._make()
        assert v.is_network_path("/host/share") is False

    def test_is_network_path_local(self):
        v = self._make()
        assert v.is_network_path("/home/user") is False

    def test_is_network_path_empty(self):
        v = self._make()
        assert v.is_network_path("") is False

    # -- validate_folder_path --
    def test_validate_empty(self):
        v = self._make()
        ok, msg = v.validate_folder_path("")
        assert ok is False

    def test_validate_unix_valid(self):
        v = self._make()
        ok, msg = v.validate_folder_path("/home/user/docs")
        assert ok is True
        assert msg is None

    def test_validate_unix_bad_chars(self):
        v = self._make()
        ok, msg = v.validate_folder_path("/home/user<>")
        assert ok is False

    def test_validate_windows_valid(self):
        v = self._make()
        ok, msg = v.validate_folder_path("C:\\Users\\test")
        assert ok is True

    def test_validate_windows_double_colon(self):
        v = self._make()
        ok, msg = v.validate_folder_path("C:\\Users\\te:st")
        assert ok is False

    def test_validate_network_unc(self):
        v = self._make()
        ok, msg = v.validate_folder_path("\\\\server\\share")
        assert ok is True

    def test_validate_smb(self):
        v = self._make()
        ok, msg = v.validate_folder_path("smb://server/share")
        assert ok is True

    def test_validate_relative(self):
        v = self._make()
        ok, msg = v.validate_folder_path("just_a_name")
        assert ok is False

    # -- sanitize_file_name --
    def test_sanitize_file_name_valid(self):
        v = self._make()
        result = v.sanitize_file_name("test.docx")
        assert result == "test.docx"

    def test_sanitize_file_name_empty(self):
        v = self._make()
        with pytest.raises(ValidationException):
            v.sanitize_file_name("")

    def test_sanitize_file_name_with_slash(self):
        v = self._make()
        with pytest.raises(ValidationException):
            v.sanitize_file_name("dir/file.txt")

    def test_sanitize_file_name_dot_dot(self):
        v = self._make()
        with pytest.raises(ValidationException):
            v.sanitize_file_name("..")

    # -- sanitize_relative_dir --
    def test_sanitize_relative_dir_valid(self):
        v = self._make()
        parts = v.sanitize_relative_dir("a/b/c")
        assert parts == ["a", "b", "c"]

    def test_sanitize_relative_dir_empty(self):
        v = self._make()
        with pytest.raises(ValidationException):
            v.sanitize_relative_dir("")

    def test_sanitize_relative_dir_absolute(self):
        v = self._make()
        with pytest.raises(ValidationException):
            v.sanitize_relative_dir("/a/b")

    def test_sanitize_relative_dir_dot_dot(self):
        v = self._make()
        with pytest.raises(ValidationException):
            v.sanitize_relative_dir("../etc")

    # -- normalize_relative_path --
    def test_normalize_valid(self):
        v = self._make()
        result = v.normalize_relative_path("a/b/c")
        assert result == "a/b/c"

    def test_normalize_none(self):
        v = self._make()
        with pytest.raises(ValidationException):
            v.normalize_relative_path(None)

    def test_normalize_absolute(self):
        v = self._make()
        with pytest.raises(ValidationException):
            v.normalize_relative_path("/etc/passwd")

    def test_normalize_tilde(self):
        v = self._make()
        with pytest.raises(ValidationException):
            v.normalize_relative_path("~/.ssh")

    def test_normalize_dot_dot(self):
        v = self._make()
        with pytest.raises(ValidationException):
            v.normalize_relative_path("../secret")

    def test_normalize_bad_chars(self):
        v = self._make()
        with pytest.raises(ValidationException):
            v.normalize_relative_path("a<b")

    # -- sanitize_zip_member_path --
    def test_sanitize_zip_valid(self):
        v = self._make()
        parts = v.sanitize_zip_member_path("a/b.txt")
        assert parts == ["a", "b.txt"]

    def test_sanitize_zip_empty(self):
        v = self._make()
        with pytest.raises(ValidationException):
            v.sanitize_zip_member_path("")

    def test_sanitize_zip_dot_dot(self):
        v = self._make()
        with pytest.raises(ValidationException):
            v.sanitize_zip_member_path("../etc/passwd")

    def test_sanitize_zip_leading_slash(self):
        v = self._make()
        parts = v.sanitize_zip_member_path("/a/b.txt")
        assert parts == ["a", "b.txt"]

    # -- ensure_within_base --
    def test_ensure_within_base_ok(self):
        from apps.core.utils.path import Path

        v = self._make()
        # Should not raise
        assert v.ensure_within_base(Path("/base"), Path("/base/sub")) is None

    def test_ensure_within_base_violation(self):
        from apps.core.utils.path import Path

        v = self._make()
        with pytest.raises(ValidationException):
            v.ensure_within_base(Path("/base"), Path("/other"))

    # -- mkdirs --
    def test_mkdirs_makedirs_p(self):
        v = self._make()
        mock_path = MagicMock()
        mock_path.makedirs_p = MagicMock()
        v.mkdirs(mock_path)
        mock_path.makedirs_p.assert_called_once()

    def test_mkdirs_mkdir(self):
        v = self._make()
        mock_path = MagicMock(spec=["mkdir"])
        v.mkdirs(mock_path)
        mock_path.mkdir.assert_called_once_with(parents=True, exist_ok=True)

    def test_mkdirs_no_method(self):
        v = self._make()
        with pytest.raises(ValidationException):
            v.mkdirs("not_a_path_object")


class TestDoubleSlashBindGuard:
    """安全审计 093-be-core-1：POSIX 前导 `//` 不得当网络路径跳过绑定允许根校验。"""

    def _make(self):
        return FolderPathValidator()

    def test_is_smb_or_unc_only_remote(self):
        v = self._make()
        assert v.is_smb_or_unc_path("smb://server/share") is True
        assert v.is_smb_or_unc_path("\\\\server\\share") is True
        # POSIX 前导 // 不是远程路径：Path('//tmp').resolve() == /tmp
        assert v.is_smb_or_unc_path("//tmp") is False
        assert v.is_smb_or_unc_path("//host/share") is False
        assert v.is_smb_or_unc_path("/tmp") is False
        assert v.is_smb_or_unc_path("") is False

    def test_is_posix_double_slash_path(self):
        v = self._make()
        assert v.is_posix_double_slash_path("//tmp") is True
        assert v.is_posix_double_slash_path("  //host/share/sub  ") is True
        assert v.is_posix_double_slash_path("/tmp") is False
        assert v.is_posix_double_slash_path("\\\\server\\share") is False
        assert v.is_posix_double_slash_path("smb://server/share") is False
        assert v.is_posix_double_slash_path("") is False
        assert v.is_posix_double_slash_path(None) is False  # type: ignore[arg-type]

    @pytest.mark.parametrize("raw", ["//tmp", "//etc/passwd", "  //host/share  "])
    def test_validate_folder_path_rejects_posix_double_slash(self, raw):
        v = self._make()
        ok, msg = v.validate_folder_path(raw)
        assert ok is False
        assert msg == "不允许 POSIX 双斜杠绝对路径"

    def test_validate_folder_path_still_allows_single_slash_and_network(self):
        v = self._make()
        assert v.validate_folder_path("/home/user/docs") == (True, None)
        assert v.validate_folder_path("smb://server/share") == (True, None)
        assert v.validate_folder_path("\\\\server\\share") == (True, None)

    def test_ensure_not_posix_double_slash_raises(self):
        v = self._make()
        with pytest.raises(ValidationException) as excinfo:
            v.ensure_not_posix_double_slash("//tmp")
        assert getattr(excinfo.value, "code", "") == "BINDING_ROOT_FORBIDDEN"
        assert v.ensure_not_posix_double_slash("/tmp") is None
        assert v.ensure_not_posix_double_slash("smb://server/share") is None

    def test_is_network_path_browse_semantics_preserved(self):
        """B-INJ-23 浏览拒绝口径不变：smb:// / UNC / //host/share 仍属网络路径。"""
        v = self._make()
        assert v.is_network_path("//host/share") is True
        assert v.is_network_path("smb://server/share") is True
        assert v.is_network_path("\\\\server\\share") is True
        assert v.is_network_path("/host/share") is False


class TestNormalizeFolderPath:
    def test_strips_whitespace(self):
        assert normalize_folder_path("  /tmp/alice/docs  ") == "/tmp/alice/docs"

    @pytest.mark.parametrize(
        "raw",
        [
            "'/tmp/alice/docs'",
            '"/tmp/alice/docs"',
            "`/tmp/alice/docs`",
            "‘/tmp/alice/docs’",
            "“/tmp/alice/docs”",
            "「/tmp/alice/docs」",
            "『/tmp/alice/docs』",
            "＂/tmp/alice/docs＂",
        ],
    )
    def test_strips_outer_quote_pairs(self, raw):
        assert normalize_folder_path(raw) == "/tmp/alice/docs"

    def test_strips_nested_and_spaced_quotes(self):
        assert normalize_folder_path("  ' \"/tmp/alice/docs\" '  ") == "/tmp/alice/docs"
        assert normalize_folder_path("“'/tmp/alice/docs'”") == "/tmp/alice/docs"

    def test_blank_returns_empty(self):
        assert normalize_folder_path("   ") == ""
        assert normalize_folder_path("''") == ""
        assert normalize_folder_path(None) == ""  # type: ignore[arg-type]

    def test_middle_quotes_are_not_stripped(self):
        assert normalize_folder_path("/tmp/alice/'docs'") == "/tmp/alice/'docs'"
        assert normalize_folder_path('/tmp/alice/"docs"') == '/tmp/alice/"docs"'

    def test_unclosed_quote_kept_as_is(self):
        assert normalize_folder_path("'/tmp/alice/docs") == "'/tmp/alice/docs"
        assert normalize_folder_path("/tmp/alice/docs'") == "/tmp/alice/docs'"


class TestValidateQuotedFolderPath:
    def _make(self):
        return FolderPathValidator()

    @pytest.mark.parametrize(
        "raw",
        [
            "  '/tmp/alice/docs'  ",
            '"  /tmp/alice/docs  "',
            "`/tmp/alice/docs`",
            "‘/tmp/alice/docs’",
            "“/tmp/alice/docs”",
            "「/tmp/alice/docs」",
        ],
    )
    def test_validate_accepts_quoted_paths(self, raw):
        v = self._make()
        assert v.validate_folder_path(raw) == (True, None)

    def test_validate_quoted_posix_double_slash_still_rejected(self):
        v = self._make()
        ok, msg = v.validate_folder_path("'//host/share'")
        assert ok is False
        assert msg == "不允许 POSIX 双斜杠绝对路径"

    def test_validate_quoted_empty_still_rejected(self):
        v = self._make()
        assert v.validate_folder_path("''") == (False, "请输入文件夹路径")
        assert v.validate_folder_path("  ") == (False, "请输入文件夹路径")

    def test_validate_unclosed_quote_still_invalid(self):
        v = self._make()
        ok, msg = v.validate_folder_path("'/tmp/alice/docs")
        assert ok is False
        assert msg == "请输入有效的文件夹路径"

    def test_validate_quotes_in_middle_not_accepted_for_forbidden_chars(self):
        v = self._make()
        ok, msg = v.validate_folder_path('/tmp/alice/"docs"')
        assert ok is False
        assert msg == "路径包含非法字符"
