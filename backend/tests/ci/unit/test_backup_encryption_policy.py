"""云备份上传策略。仅使用虚构文件名与模拟目标，不访问云端。"""

from unittest.mock import Mock, patch

import pytest
from django.core.management.base import CommandError

from apps.cloud_storage.management.commands import backup_to_cloud


def _run(*args):
    command = backup_to_cloud.Command()
    options = vars(command.create_parser("manage.py", "backup_to_cloud").parse_args(["--file", "example.dump", *args]))
    with patch.object(backup_to_cloud, "list_backup_target_accounts", return_value=[Mock()]):
        command.handle(**options)


@pytest.mark.parametrize(
    "setting,phrase,args",
    [
        ("1", "", []),
        ("", "  ", ["--require-encryption"]),
        ("yes", "test-only", ["--no-encrypt"]),
        ("true", "test-only", ["--file", "other.enc"]),
        ("invalid", "test-only", []),
    ],
)
def test_reject_before_first_upload(monkeypatch, setting, phrase, args):
    monkeypatch.setenv("FACHUAN_BACKUP_REQUIRE_ENCRYPTION", setting)
    monkeypatch.setenv("FACHUAN_BACKUP_PASSPHRASE", phrase)
    with patch.object(backup_to_cloud, "upload_backups_to_account") as upload, pytest.raises(CommandError):
        _run(*args)
    upload.assert_not_called()


@pytest.mark.parametrize("setting,phrase", [("1", "test-only"), ("", "")])
def test_backup_policy_preserves_upload_options(monkeypatch, setting, phrase):
    monkeypatch.setenv("FACHUAN_BACKUP_REQUIRE_ENCRYPTION", setting)
    monkeypatch.setenv("FACHUAN_BACKUP_PASSPHRASE", phrase)
    report = Mock(uploaded=[], failed=[], pruned=[], account_name="example", remote_dir="test")
    with patch.object(backup_to_cloud, "upload_backups_to_account", return_value=report) as upload:
        _run("--dry-run")
    upload.assert_called_once()
    assert upload.call_args.kwargs == {"passphrase": phrase, "dry_run": True}
