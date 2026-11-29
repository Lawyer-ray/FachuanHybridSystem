"""Google Drive OAuth2 授权、GDriveProvider 增强与云端备份服务单测。"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from googleapiclient.errors import HttpError

from apps.cloud_storage.backup_service import (
    decrypt_backup_file,
    discover_latest_local_backups,
    encrypt_backup_file,
    format_bytes,
    probe_account_connection,
    resolve_backup_category,
    upload_backups_to_account,
)
from apps.cloud_storage.exceptions import CloudStorageRateLimitError, CloudStorageUploadLimitError
from apps.cloud_storage.factory import _build_gdrive_provider
from apps.cloud_storage.gdrive_oauth import (
    DEFAULT_GDRIVE_SCOPE,
    GDriveOAuthTokenManager,
    build_authorization_url,
    exchange_code_for_tokens,
    sign_oauth_state,
    verify_oauth_state,
)
from apps.cloud_storage.gdrive_provider import GDriveProvider, _execute_with_retry, _HttpxHttpAdapter
from apps.cloud_storage.null_provider import NullProvider
from apps.cloud_storage.protocols import CloudFileInfo


class _InlineOnlyProvider:
    """只有 ``write_file`` 的 provider —— WebDAV / OneDrive / Dropbox 的现状（没有上传流式能力）。"""

    def __init__(self) -> None:
        self.written: list[tuple[str, int]] = []
        self.deleted: list[str] = []
        self.closed = False

    def get_file_info(self, path: str) -> CloudFileInfo | None:
        for remote_path, size in self.written:
            if remote_path == path:
                return CloudFileInfo(Path(path).name, path.strip("/"), False, size, 0.0)
        return None

    def write_file(self, path: str, content: bytes) -> None:
        self.written.append((path, len(content)))

    def list_directory(self, path: str) -> list[CloudFileInfo]:
        return []

    def delete_file(self, path: str) -> None:
        self.deleted.append(path)

    def close(self) -> None:
        self.closed = True


def _make_fake_account(**overrides: object) -> MagicMock:
    defaults = {
        "id": 7,
        "name": "我的 Google One 5TB",
        "storage_type": "google_drive",
        "gdrive_auth_mode": "oauth",
        "gdrive_oauth_scope": DEFAULT_GDRIVE_SCOPE,
        "gdrive_client_id": "client-123.apps.googleusercontent.com",
        "gdrive_proxy_url": "",
        "gdrive_root_folder_id": "root",
        "gdrive_root_path": "/",
        "gdrive_token_expires_at": datetime.now(UTC) + timedelta(hours=1),
        "backup_remote_dir": "/FachuanBackups",
        "backup_keep_count": 2,
    }
    defaults.update(overrides)
    account = MagicMock(**defaults)
    account.get_decrypted_gdrive_client_secret.return_value = "secret-xyz"
    account.get_decrypted_gdrive_access_token.return_value = "access-valid"
    account.get_decrypted_gdrive_refresh_token.return_value = "refresh-abc"
    account.get_decrypted_gdrive_service_account_json.return_value = ""
    return account


class TestGDriveOAuth:
    def test_state_roundtrip_and_tamper(self) -> None:
        token = sign_oauth_state(42)
        assert verify_oauth_state(token) == 42

        with pytest.raises(ValueError, match="无效的 OAuth state"):
            verify_oauth_state(token + "tampered")

        with pytest.raises(ValueError, match="缺少 OAuth state"):
            verify_oauth_state("")

    def test_build_authorization_url(self) -> None:
        account = _make_fake_account()
        url = build_authorization_url(
            account,
            redirect_uri="http://127.0.0.1:8002/admin/cloud-storage/gdrive/callback/",
            state="signed-state",
        )
        assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
        assert "access_type=offline" in url
        assert "prompt=consent" in url
        assert "drive.file" in url
        assert "state=signed-state" in url

    def test_build_authorization_url_missing_secret(self) -> None:
        account = _make_fake_account(gdrive_client_id="")
        with pytest.raises(ValueError, match="OAuth Client ID"):
            build_authorization_url(account, redirect_uri="http://127.0.0.1:8002/cb", state="s")

    def test_exchange_code_for_tokens_saves_encrypted(self) -> None:
        account = _make_fake_account()
        fake_resp = httpx.Response(
            200,
            json={"access_token": "new-at", "refresh_token": "new-rt", "expires_in": 3600},
        )
        with (
            patch("apps.cloud_storage.gdrive_oauth.httpx.Client") as mock_client_cls,
            patch("apps.cloud_storage.gdrive_oauth.save_gdrive_tokens") as mock_save,
        ):
            mock_client_cls.return_value.__enter__.return_value.post.return_value = fake_resp
            data = exchange_code_for_tokens(account, code="code-1", redirect_uri="http://127.0.0.1:8002/cb")

        assert data.access_token == "new-at"
        assert data.refresh_token == "new-rt"
        mock_save.assert_called_once()

    def test_token_manager_uses_cached_or_refreshes(self) -> None:
        account = _make_fake_account()
        mgr = GDriveOAuthTokenManager(account)
        assert mgr.get_valid_token() == "access-valid"

        # 过期后自动用 refresh_token 刷新
        account.gdrive_token_expires_at = datetime.now(UTC) - timedelta(minutes=1)
        fake_resp = httpx.Response(200, json={"access_token": "refreshed-at", "expires_in": 3600})
        with (
            patch("apps.cloud_storage.gdrive_oauth.httpx.Client") as mock_client_cls,
            patch("apps.cloud_storage.gdrive_oauth.save_gdrive_tokens") as mock_save,
        ):
            mock_client_cls.return_value.__enter__.return_value.post.return_value = fake_resp
            assert mgr.get_valid_token() == "refreshed-at"
        mock_save.assert_called_once()


class TestGDriveProviderFixes:
    def _provider_with_mock_service(self) -> tuple[GDriveProvider, MagicMock]:
        provider = object.__new__(GDriveProvider)
        service = MagicMock()
        provider._service = service
        provider._root = ""
        provider._root_id = "root-id"
        from apps.cloud_storage.gdrive_provider import _PathResolver

        provider._resolver = _PathResolver(service, "root-id")
        return provider, service

    def test_write_file_auto_creates_parent_and_sets_supports_all_drives(self) -> None:
        provider, service = self._provider_with_mock_service()
        # 1) _resolve("db") -> empty; 2) mkdir("db") -> _find_child empty -> create folder;
        # 3) _resolve("db") -> cache hit; 4) _find_child("file.dump") -> empty -> create file
        service.files.return_value.list.return_value.execute.side_effect = [
            {"files": []},
            {"files": []},
            {"files": []},
        ]
        service.files.return_value.create.return_value.execute.side_effect = [
            {"id": "dir-db"},
            {"id": "file-1"},
        ]

        provider.write_file("/db/file.dump", b"payload")

        create_calls = service.files.return_value.create.call_args_list
        assert len(create_calls) == 2
        assert create_calls[1].kwargs["supportsAllDrives"] is True
        assert create_calls[1].kwargs["body"]["parents"] == ["dir-db"]

    def test_upload_file_streams_resumable_chunks(self, tmp_path: Path) -> None:
        src = tmp_path / "fachuan_dev-20261128.dump"
        src.write_bytes(b"chunk-data" * 100)
        provider, service = self._provider_with_mock_service()
        provider._resolver._cache["/db"] = "dir-db"
        service.files.return_value.list.return_value.execute.return_value = {"files": []}
        req = service.files.return_value.create.return_value
        req.next_chunk.side_effect = [(SimpleNamespace(progress=lambda: 0.5), None), (None, {"id": "f1"})]

        provider.upload_file(src, "/db/fachuan_dev-20261128.dump", chunk_size=256 * 1024)

        assert req.next_chunk.call_count == 2
        assert service.files.return_value.create.call_args.kwargs["supportsAllDrives"] is True

    def test_mkdir_ignores_empty_path(self) -> None:
        provider, service = self._provider_with_mock_service()
        provider.mkdir("/")
        provider.mkdir("")
        service.files.assert_not_called()

    def test_execute_with_retry_raises_rate_limit_on_403_reason(self) -> None:
        resp = SimpleNamespace(status=403, reason="Forbidden")
        body = json.dumps({"error": {"errors": [{"reason": "userRateLimitExceeded"}]}}).encode()
        req = MagicMock()
        req.execute.side_effect = HttpError(resp, body)
        with patch("apps.cloud_storage.gdrive_provider.time.sleep"):
            with pytest.raises(CloudStorageRateLimitError):
                _execute_with_retry(req)

    def test_test_connection_parses_5tb_quota(self) -> None:
        provider, service = self._provider_with_mock_service()
        service.about.return_value.get.return_value.execute.return_value = {
            "user": {"emailAddress": "me@example.com", "displayName": "Me"},
            "storageQuota": {"usage": str(100 * 1024**3), "limit": str(5 * 1024**4)},
        }
        info = provider.test_connection()
        assert info["email"] == "me@example.com"
        assert info["limit_bytes"] == 5 * 1024**4

    def test_httpx_http_adapter_accepts_http_proxy_and_returns_httplib2_response(self) -> None:
        adapter = _HttpxHttpAdapter(proxy_url="http://127.0.0.1:7897", timeout=15.0)
        try:
            assert adapter._proxy_url == "http://127.0.0.1:7897"
            fake_resp = httpx.Response(308, headers={"Range": "bytes=0-1023"}, content=b"")
            with patch.object(adapter._client, "request", return_value=fake_resp):
                resp, content = adapter.request("https://www.googleapis.com/upload/drive/v3/files", method="PUT")
            assert resp.status == 308
            assert resp["range"] == "bytes=0-1023"
            assert content == b""
        finally:
            adapter.close()


class TestFactoryGDriveSelection:
    def test_oauth_without_refresh_token_returns_null_provider(self) -> None:
        account = _make_fake_account()
        account.get_decrypted_gdrive_refresh_token.return_value = ""
        provider = _build_gdrive_provider(account)
        assert isinstance(provider, NullProvider)
        assert "OAuth2" in provider.reason

    def test_invalid_sa_json_returns_null_provider(self) -> None:
        account = _make_fake_account(gdrive_auth_mode="service_account")
        account.get_decrypted_gdrive_service_account_json.return_value = "{not-json"
        provider = _build_gdrive_provider(account)
        assert isinstance(provider, NullProvider)
        assert "格式无效" in provider.reason


class TestBackupService:
    def test_encrypt_decrypt_roundtrip_and_tamper(self, tmp_path: Path) -> None:
        src = tmp_path / "sample.dump"
        enc = tmp_path / "sample.dump.enc"
        dec = tmp_path / "sample.dump.dec"
        payload = b"PGDMP-secret-case-data-" * 1000
        src.write_bytes(payload)

        encrypt_backup_file(src, enc, "strong-passphrase")
        assert enc.read_bytes() != payload
        decrypt_backup_file(enc, dec, "strong-passphrase")
        assert dec.read_bytes() == payload

        with pytest.raises(ValueError, match="口令错误"):
            decrypt_backup_file(enc, tmp_path / "bad.dec", "wrong-passphrase")

        # 截断校验
        truncated = tmp_path / "trunc.enc"
        truncated.write_bytes(enc.read_bytes()[:-4])
        with pytest.raises(ValueError, match="截断"):
            decrypt_backup_file(truncated, tmp_path / "t.dec", "strong-passphrase")

    def test_category_and_discover_latest(self, tmp_path: Path) -> None:
        assert resolve_backup_category("fachuan_dev-20261128.dump") == "db"
        assert resolve_backup_category("media-20261128.tar.gz.enc") == "media"
        assert resolve_backup_category("notes.txt") == "files"
        assert format_bytes(5 * 1024**4) == "5.00 TB"

        old_dump = tmp_path / "fachuan_dev-20261127-023000.dump"
        new_dump = tmp_path / "fachuan_dev-20261128-023000.dump"
        media = tmp_path / "media-20261128-023000.tar.gz"
        old_dump.write_bytes(b"old")
        new_dump.write_bytes(b"new")
        media.write_bytes(b"tar")
        old_dump.touch()
        import os

        os.utime(old_dump, (1000, 1000))
        os.utime(new_dump, (2000, 2000))
        latest = discover_latest_local_backups(tmp_path)
        assert latest == [new_dump, media]

    def test_upload_encrypt_skip_prune_and_close(self, tmp_path: Path) -> None:
        dump = tmp_path / "fachuan_dev-20261128-023000.dump"
        dump.write_bytes(b"db-bytes")
        account = _make_fake_account(backup_keep_count=1)

        fake_provider = MagicMock()
        # 上传前查不到（None）；上传后回读到的必须就是刚传上去那个 .enc 的字节数
        uploaded_sizes: list[int] = []

        def _get_file_info(remote_path: str) -> CloudFileInfo | None:
            if not uploaded_sizes:
                return None
            return CloudFileInfo(Path(remote_path).name, remote_path.strip("/"), False, uploaded_sizes[-1], 200.0)

        fake_provider.upload_file.side_effect = lambda local_path, _remote: uploaded_sizes.append(
            Path(local_path).stat().st_size
        )
        fake_provider.get_file_info.side_effect = _get_file_info
        fake_provider.list_directory.return_value = [
            CloudFileInfo("fachuan_dev-20261128-023000.dump.enc", "x", False, 100, 200.0),
            CloudFileInfo("fachuan_dev-20261127-023000.dump.enc", "y", False, 100, 100.0),
        ]

        with patch("apps.cloud_storage.backup_service.create_provider_from_account", return_value=fake_provider):
            report = upload_backups_to_account(account, [dump], passphrase="pw")

        assert len(report.uploaded) == 1
        assert report.uploaded[0].encrypted is True
        assert report.uploaded[0].remote_path == "/FachuanBackups/db/fachuan_dev-20261128-023000.dump.enc"
        assert report.failed == []
        assert report.pruned == ["/FachuanBackups/db/fachuan_dev-20261127-023000.dump.enc"]
        fake_provider.upload_file.assert_called_once()
        fake_provider.delete_file.assert_called_once_with("/FachuanBackups/db/fachuan_dev-20261127-023000.dump.enc")
        fake_provider.close.assert_called_once()

    def test_upload_without_streaming_rejects_large_file(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """OneDrive / Dropbox / WebDAV 没有 upload_file：大文件必须明确报错，而不是 read_bytes 硬传。"""
        monkeypatch.setenv("FACHUAN_BACKUP_INLINE_UPLOAD_MB", "1")
        media = tmp_path / "media-20261128-023000.tar.gz"
        media.write_bytes(b"x" * (2 * 1024 * 1024))
        account = _make_fake_account(storage_type="onedrive", backup_keep_count=0)
        provider = _InlineOnlyProvider()

        with (
            patch("apps.cloud_storage.backup_service.create_provider_from_account", return_value=provider),
            pytest.raises(CloudStorageUploadLimitError) as excinfo,
        ):
            upload_backups_to_account(account, [media])

        message = str(excinfo.value)
        assert "OneDrive" in message  # 存储类型
        assert "2.00 MB" in message  # 待上传文件大小
        assert "1.00 MB" in message  # 本机阈值（有效上限）
        assert "250.00 MB" in message  # 该存储自己的单次 PUT 硬上限
        assert excinfo.value.provider == "OneDrive"
        assert provider.written == []  # 没有偷偷整文件进内存
        assert provider.closed is True  # 失败也要释放 provider

    def test_upload_without_streaming_keeps_small_file_inline(self, tmp_path: Path) -> None:
        dump = tmp_path / "fachuan_dev-20261128-023000.dump"
        dump.write_bytes(b"db-bytes")
        account = _make_fake_account(storage_type="webdav", backup_keep_count=0)
        provider = _InlineOnlyProvider()

        with patch("apps.cloud_storage.backup_service.create_provider_from_account", return_value=provider):
            report = upload_backups_to_account(account, [dump])

        remote_path = "/FachuanBackups/db/fachuan_dev-20261128-023000.dump"
        assert provider.written == [(remote_path, 8)]
        assert [item.remote_path for item in report.uploaded] == [remote_path]
        assert report.failed == []

    def test_upload_size_mismatch_is_recorded_as_failure(self, tmp_path: Path) -> None:
        dump = tmp_path / "fachuan_dev-20261128-023000.dump"
        dump.write_bytes(b"db-bytes")
        account = _make_fake_account(backup_keep_count=0)
        provider = MagicMock()
        # 上传前不存在；上传后云端只有 3 字节（本地 8 字节）
        provider.get_file_info.side_effect = [None, CloudFileInfo("x", "x", False, 3, 0.0)]

        with patch("apps.cloud_storage.backup_service.create_provider_from_account", return_value=provider):
            report = upload_backups_to_account(account, [dump])

        assert report.uploaded == []
        assert len(report.failed) == 1
        assert report.failed[0].remote_path == "/FachuanBackups/db/fachuan_dev-20261128-023000.dump"
        assert "不一致" in report.failed[0].reason
        assert "3 B" in report.failed[0].reason and "8 B" in report.failed[0].reason

    def test_prune_never_deletes_non_timestamped_names(self, tmp_path: Path) -> None:
        """非规范命名（如 --file /tmp/foo.dump 传上来的）没有时间戳可比，不能参与剪枝。"""
        dump = tmp_path / "fachuan_dev-20261128-023000.dump"
        dump.write_bytes(b"db-bytes")
        account = _make_fake_account(backup_keep_count=1)
        provider = MagicMock()
        provider.get_file_info.return_value = CloudFileInfo("x", "x", False, 8, 0.0)  # 已存在且同大小 → 跳过上传
        provider.list_directory.return_value = [
            # 字典序最大、且 mtime 最新 —— 旧实现会把它当「最新」留下，然后删掉真正的最新备份
            CloudFileInfo("zzz-manual.dump", "z", False, 10, 999.0),
            CloudFileInfo("fachuan_dev-20261128-023000.dump", "a", False, 8, 200.0),
            CloudFileInfo("fachuan_dev-20261127-023000.dump", "b", False, 8, 100.0),
        ]

        with patch("apps.cloud_storage.backup_service.create_provider_from_account", return_value=provider):
            report = upload_backups_to_account(account, [dump])

        assert report.pruned == ["/FachuanBackups/db/fachuan_dev-20261127-023000.dump"]
        assert not any("zzz-manual.dump" in path for path in report.pruned)
        provider.delete_file.assert_called_once_with("/FachuanBackups/db/fachuan_dev-20261127-023000.dump")

    def test_backup_command_turns_upload_limit_error_into_command_error(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        dump = tmp_path / "fachuan_dev-20261128-023000.dump"
        dump.write_bytes(b"db-bytes")
        account = _make_fake_account()
        limit_error = CloudStorageUploadLimitError(
            "OneDrive（onedrive）没有流式分块上传实现：待上传文件 2.00 MB 超过单次上限 1.00 MB", provider="OneDrive"
        )
        module = "apps.cloud_storage.management.commands.backup_to_cloud"
        with (
            patch(f"{module}.list_backup_target_accounts", return_value=[account]),
            patch(f"{module}.upload_backups_to_account", side_effect=limit_error),
            pytest.raises(CommandError, match="1/1 个云存储目标上传失败"),
        ):
            call_command("backup_to_cloud", "--file", str(dump))

        assert "OneDrive（onedrive）没有流式分块上传实现" in capsys.readouterr().err

    def test_probe_account_connection_formats_quota(self) -> None:
        account = _make_fake_account()
        fake_provider = MagicMock()
        fake_provider.test_connection.return_value = {
            "email": "me@example.com",
            "usage_bytes": 1024**3,
            "limit_bytes": 5 * 1024**4,
        }
        with patch("apps.cloud_storage.backup_service.create_provider_from_account", return_value=fake_provider):
            text = probe_account_connection(account)
        assert "me@example.com" in text
        assert "5.00 TB" in text
        fake_provider.close.assert_called_once()

    def test_local_desktop_sync_folder_backup_and_probe(self, tmp_path: Path) -> None:
        sync_root = tmp_path / "GoogleDriveSync"
        sync_root.mkdir()
        src_dump = tmp_path / "fachuan_dev-20261128-023000.dump"
        src_dump.write_bytes(b"PGDMP-local-sync-data")

        local_account = _make_fake_account(
            storage_type="local",
            local_root_path=str(sync_root),
            backup_remote_dir="/FachuanBackups",
            backup_keep_count=2,
        )
        summary = probe_account_connection(local_account)
        assert "目录可读写" in summary

        report = upload_backups_to_account(local_account, [src_dump])
        assert len(report.uploaded) == 1
        assert report.uploaded[0].skipped is False
        copied = sync_root / "FachuanBackups" / "db" / "fachuan_dev-20261128-023000.dump"
        assert copied.read_bytes() == b"PGDMP-local-sync-data"

        # 再次运行同名同大小应跳过
        report2 = upload_backups_to_account(local_account, [src_dump])
        assert report2.uploaded[0].skipped is True
