"""Shared helpers for cloud storage folder browsing in API endpoints."""

from __future__ import annotations

import logging
from pathlib import PurePosixPath
from typing import Any

from asgiref.sync import sync_to_async

from apps.core.filesystem.path_validator import normalize_folder_path
from apps.core.infrastructure.db_workers import parallel_db

from .exceptions import CloudStorageRateLimitError
from .models import CloudStorageAccount

logger = logging.getLogger("apps.cloud_storage")


def list_active_cloud_accounts() -> list[dict[str, Any]]:
    """Return active cloud storage accounts for folder binding UI."""
    qs = CloudStorageAccount.objects.filter(is_active=True).values(
        "id",
        "name",
        "storage_type",
        "local_root_path",
        "webdav_root_path",
        "onedrive_root_path",
        "s3_root_path",
        "gdrive_root_path",
        "dropbox_root_path",
    )
    return list(qs)  # type: ignore[arg-type]


def browse_cloud_folder(
    *,
    storage_type: str,
    storage_account_id: int,
    path: str | None = None,
    include_hidden: bool = False,
) -> dict[str, Any]:
    """Browse a cloud storage folder, returning a standardised result dict.

    Returns a dict with keys: browsable, message, path, parent_path, entries, storage_type.
    Caller converts to its own Schema type.
    """
    from .factory import create_provider_from_account

    account = CloudStorageAccount.objects.filter(
        id=storage_account_id, storage_type=storage_type, is_active=True
    ).first()
    if not account:
        return _error_result("云存储账号不存在", path, storage_type)

    provider = create_provider_from_account(account)
    browse_path = normalize_folder_path(path).rstrip("/") or "/"

    try:
        children = provider.list_directory(browse_path)
    except CloudStorageRateLimitError as e:
        logger.warning("cloud_browse_rate_limited", extra={"path": browse_path, "account_id": storage_account_id})
        return _error_result(str(e), browse_path, storage_type)
    except Exception:
        logger.exception("cloud_browse_failed", extra={"path": browse_path, "account_id": storage_account_id})
        return _error_result("云存储目录访问失败，请稍后重试", browse_path, storage_type)

    entries: list[dict[str, str]] = []
    for child in children:
        if not child.is_dir:
            continue
        if not include_hidden and child.name.startswith("."):
            continue
        child_path = browse_path.rstrip("/") + "/" + child.name
        entries.append({"name": child.name, "path": child_path})
    entries.sort(key=lambda e: e["name"].lower())

    parent_path: str | None = None
    if browse_path != "/":
        parent_path = str(PurePosixPath(browse_path).parent)
        if parent_path == ".":
            parent_path = "/"
    else:
        parent_path = "/"

    return {
        "browsable": True,
        "message": None,
        "path": browse_path,
        "parent_path": parent_path,
        "entries": entries,
        "storage_type": storage_type,
    }


def _error_result(message: str, path: str | None, storage_type: str) -> dict[str, Any]:
    return {
        "browsable": False,
        "message": message,
        "path": path,
        "parent_path": None,
        "entries": [],
        "storage_type": storage_type,
    }


async def abrowse_cloud_folder(
    *,
    storage_type: str,
    storage_account_id: int,
    path: str | None = None,
    include_hidden: bool = False,
) -> dict[str, Any]:
    """Async version of :func:`browse_cloud_folder`.

    Uses ``provider.alist_directory`` for WebDAV/OneDrive providers and
    wraps the local provider with ``sync_to_async``.
    """
    from .factory import create_provider_from_account

    account = await CloudStorageAccount.objects.filter(
        id=storage_account_id, storage_type=storage_type, is_active=True
    ).afirst()
    if not account:
        return _error_result("云存储账号不存在", path, storage_type)

    # S25-06（2026-11-23 二轮审计）：原实现在事件循环里同步调 create_provider_from_account，
    # 凭证刷新路径（OAuthTokenManager.get_valid_token → httpx.post → Model.save()）在
    # OneDrive/Dropbox token 过期时会抛 SynchronousOnlyOperation。现在摆渡到线程执行。
    provider = await sync_to_async(create_provider_from_account)(account)
    browse_path = normalize_folder_path(path).rstrip("/") or "/"

    try:
        if hasattr(provider, "alist_directory"):
            children = await provider.alist_directory(browse_path)
        else:
            # 同步 provider 可能限速等待或刷新凭证；独立工作线程在返回时清理连接。
            children = await parallel_db(provider.list_directory)(browse_path)
    except CloudStorageRateLimitError as e:
        logger.warning("cloud_browse_rate_limited", extra={"path": browse_path, "account_id": storage_account_id})
        return _error_result(str(e), browse_path, storage_type)
    except Exception:
        logger.exception("cloud_browse_failed", extra={"path": browse_path, "account_id": storage_account_id})
        return _error_result("云存储目录访问失败，请稍后重试", browse_path, storage_type)

    entries: list[dict[str, str]] = []
    for child in children:
        if not child.is_dir:
            continue
        if not include_hidden and child.name.startswith("."):
            continue
        child_path = browse_path.rstrip("/") + "/" + child.name
        entries.append({"name": child.name, "path": child_path})
    entries.sort(key=lambda e: e["name"].lower())

    parent_path: str | None = None
    if browse_path != "/":
        parent_path = str(PurePosixPath(browse_path).parent)
        if parent_path == ".":
            parent_path = "/"
    else:
        parent_path = "/"

    return {
        "browsable": True,
        "message": None,
        "path": browse_path,
        "parent_path": parent_path,
        "entries": entries,
        "storage_type": storage_type,
    }
