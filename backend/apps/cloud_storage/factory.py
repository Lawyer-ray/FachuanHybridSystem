"""Factory for creating the appropriate CloudStorageProvider."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

import httpx

from .local import LocalProvider
from .null_provider import NullProvider

if TYPE_CHECKING:
    from .protocols import CloudStorageProvider

logger = logging.getLogger(__name__)


def _build_gdrive_provider(account: Any) -> CloudStorageProvider:
    """按账号认证方式构造 ``GDriveProvider``（兼容个人 OAuth2 与历史 Service Account）。"""
    from .gdrive_oauth import GDriveOAuthTokenManager
    from .gdrive_provider import GDriveProvider

    auth_mode = str(getattr(account, "gdrive_auth_mode", "") or "service_account")
    root_folder_id = getattr(account, "gdrive_root_folder_id", "root") or "root"
    root_path = getattr(account, "gdrive_root_path", "/") or "/"
    proxy_url = getattr(account, "gdrive_proxy_url", "") or ""

    has_oauth_client = bool(str(getattr(account, "gdrive_client_id", "") or "").strip())
    sa_json_str = account.get_decrypted_gdrive_service_account_json()

    # 兼容迁移前的存量 Service Account 账号：未填 OAuth Client ID 但有 SA JSON 时沿用 SA。
    use_oauth = auth_mode == "oauth" and (has_oauth_client or not sa_json_str)
    if use_oauth:
        refresh_token = account.get_decrypted_gdrive_refresh_token()
        if not has_oauth_client or not refresh_token:
            logger.warning("Google Drive OAuth2 未授权: account_id=%s", getattr(account, "id", None))
            return NullProvider(
                reason="Google Drive OAuth2 尚未授权，请在 Admin 后台 -> 云存储账号 点击「授权 Google Drive」"
            )
        try:
            credentials = GDriveOAuthTokenManager(account).build_credentials()
        except (RuntimeError, ValueError, httpx.HTTPError, OSError) as exc:
            logger.warning("Google Drive OAuth2 凭据初始化失败: %s", exc)
            return NullProvider(reason=str(exc))
        return GDriveProvider(
            credentials=credentials,
            root_folder_id=root_folder_id,
            root_path=root_path,
            proxy_url=proxy_url,
        )

    if not sa_json_str:
        logger.warning("No Google Drive service account JSON configured")
        return NullProvider(reason="Google Drive 服务账号 JSON 未配置，请在 Admin 后台填写")
    try:
        sa_json = json.loads(sa_json_str)
    except json.JSONDecodeError:
        logger.warning("Google Drive service account JSON 格式无效")
        return NullProvider(reason="Google Drive 服务账号 JSON 格式无效，请检查后重新保存")
    return GDriveProvider(
        service_account_json=sa_json,
        root_folder_id=root_folder_id,
        root_path=root_path,
        proxy_url=proxy_url,
    )


def create_provider_for_binding(binding: Any) -> CloudStorageProvider:  # pragma: no cover
    """Create a provider based on the binding's storage_type and storage_account.

    CloudStorageAccount is the single source of truth for credentials.
    """
    storage_type = getattr(binding, "storage_type", "local")
    storage_account = getattr(binding, "storage_account", None)

    if storage_type == "local":
        return LocalProvider()

    if storage_type == "webdav":
        from .webdav_provider import WebDAVProvider

        if storage_account is not None:
            return WebDAVProvider(
                username=storage_account.webdav_username,
                app_password=storage_account.get_decrypted_webdav_password(),
                root_path=getattr(storage_account, "webdav_root_path", "/"),
                webdav_url=getattr(storage_account, "webdav_url", ""),
            )

        logger.warning("No WebDAV account linked to binding")
        return NullProvider(reason="WebDAV 账号未配置或已禁用，请在 Admin 后台 -> 云存储账号 中配置")

    if storage_type == "onedrive":
        from .onedrive_provider import OAuthTokenManager, OneDriveProvider

        if storage_account is not None:
            token_manager = OAuthTokenManager(storage_account)
            return OneDriveProvider(
                access_token=token_manager.get_valid_token(),
                root_path=getattr(storage_account, "onedrive_root_path", "/"),
            )

        logger.warning("No OneDrive account linked to binding")
        return NullProvider(reason="OneDrive 账号未配置或已禁用，请在 Admin 后台 -> 云存储账号 中配置")

    if storage_type == "s3":
        from .s3_provider import S3Provider

        if storage_account is not None:
            return S3Provider(
                access_key_id=storage_account.s3_access_key_id,
                secret_access_key=storage_account.get_decrypted_s3_secret_access_key(),
                bucket_name=storage_account.s3_bucket_name,
                endpoint_url=getattr(storage_account, "s3_endpoint_url", ""),
                region=getattr(storage_account, "s3_region", "us-east-1"),
                root_path=getattr(storage_account, "s3_root_path", "/"),
            )

        logger.warning("No S3 account linked to binding")
        return NullProvider(reason="S3 账号未配置或已禁用，请在 Admin 后台 -> 云存储账号 中配置")

    if storage_type == "google_drive":
        if storage_account is not None:
            return _build_gdrive_provider(storage_account)

        logger.warning("No Google Drive account linked to binding")
        return NullProvider(reason="Google Drive 账号未配置或已禁用，请在 Admin 后台 -> 云存储账号 中配置")

    if storage_type == "dropbox":
        from .dropbox_provider import DropboxOAuthTokenManager, DropboxProvider

        if storage_account is not None:
            dbx_token_manager = DropboxOAuthTokenManager(storage_account)
            return DropboxProvider(
                access_token=dbx_token_manager.get_valid_token(),
                app_key=storage_account.dropbox_app_key,
                app_secret=storage_account.get_decrypted_dropbox_app_secret(),
                root_path=getattr(storage_account, "dropbox_root_path", "/"),
            )

        logger.warning("No Dropbox account linked to binding")
        return NullProvider(reason="Dropbox 账号未配置或已禁用，请在 Admin 后台 -> 云存储账号 中配置")

    logger.warning("Unknown storage_type %r", storage_type)
    return NullProvider(reason=f"不支持的存储类型: {storage_type}")


def create_provider_from_account(account: Any) -> CloudStorageProvider:  # pragma: no cover
    """Create a provider directly from a CloudStorageAccount instance."""
    storage_type = account.storage_type

    if storage_type == "local":
        return LocalProvider(root=getattr(account, "local_root_path", "/"))

    if storage_type == "webdav":
        from .webdav_provider import WebDAVProvider

        return WebDAVProvider(
            username=account.webdav_username,
            app_password=account.get_decrypted_webdav_password(),
            root_path=getattr(account, "webdav_root_path", "/"),
            webdav_url=getattr(account, "webdav_url", ""),
        )

    if storage_type == "onedrive":
        from .onedrive_provider import OAuthTokenManager, OneDriveProvider

        token_manager = OAuthTokenManager(account)
        return OneDriveProvider(
            access_token=token_manager.get_valid_token(),
            root_path=getattr(account, "onedrive_root_path", "/"),
        )

    if storage_type == "s3":
        from .s3_provider import S3Provider

        return S3Provider(
            access_key_id=account.s3_access_key_id,
            secret_access_key=account.get_decrypted_s3_secret_access_key(),
            bucket_name=account.s3_bucket_name,
            endpoint_url=getattr(account, "s3_endpoint_url", ""),
            region=getattr(account, "s3_region", "us-east-1"),
            root_path=getattr(account, "s3_root_path", "/"),
        )

    if storage_type == "google_drive":
        return _build_gdrive_provider(account)

    if storage_type == "dropbox":
        from .dropbox_provider import DropboxOAuthTokenManager, DropboxProvider

        dbx_token_manager = DropboxOAuthTokenManager(account)
        return DropboxProvider(
            access_token=dbx_token_manager.get_valid_token(),
            app_key=account.dropbox_app_key,
            app_secret=account.get_decrypted_dropbox_app_secret(),
            root_path=getattr(account, "dropbox_root_path", "/"),
        )

    logger.warning("Unknown storage_type %r", storage_type)
    return NullProvider(reason=f"不支持的存储类型: {storage_type}")
