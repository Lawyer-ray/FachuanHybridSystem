"""Google Drive storage provider supporting OAuth2 user credentials and Service Account."""

from __future__ import annotations

import io
import json
import logging
import mimetypes
import random
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx

from .exceptions import CloudStorageRateLimitError
from .protocols import CloudFileInfo

logger = logging.getLogger(__name__)

GDRIVE_FOLDER_MIME = "application/vnd.google-apps.folder"
_DEFAULT_UPLOAD_CHUNK_SIZE = 10 * 1024 * 1024  # 10 MiB（需为 256 KiB 的整数倍）

# ── Retry helper ─────────────────────────────────────────────

_MAX_RETRIES = 5
_MAX_BACKOFF = 32
_RATE_LIMIT_REASONS = frozenset({"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"})


def _is_retryable_http_error(error: Any) -> tuple[bool, bool]:
    """返回 ``(是否可重试, 是否为限流错误)``。"""
    status = getattr(getattr(error, "resp", None), "status", None)
    if status == 429:
        return True, True
    if status in (500, 502, 503):
        return True, False
    if status == 403 and _is_rate_limit_403(error):
        return True, True
    return False, False


def _is_rate_limit_403(error: Any) -> bool:
    """Google Drive 限流常返回 HTTP 403 + reason=rateLimitExceeded/userRateLimitExceeded。"""
    raw = getattr(error, "content", b"")
    if not raw:
        return False
    try:
        payload = json.loads(raw.decode("utf-8", errors="ignore") if isinstance(raw, bytes) else str(raw))
    except ValueError:
        return False
    errors = payload.get("error", {}).get("errors", []) if isinstance(payload, dict) else []
    return any(isinstance(item, dict) and item.get("reason") in _RATE_LIMIT_REASONS for item in errors)


def _execute_with_retry(request: Any) -> Any:
    """Execute a Google API request with exponential backoff on 429 / 403 rate-limit / 5xx."""
    from googleapiclient.errors import HttpError

    for attempt in range(_MAX_RETRIES):
        try:
            return request.execute()
        except HttpError as exc:
            retryable, is_rate_limit = _is_retryable_http_error(exc)
            if not retryable or attempt == _MAX_RETRIES - 1:
                if is_rate_limit:
                    raise CloudStorageRateLimitError(
                        "Google Drive 请求过于频繁，请稍后重试", retry_after=_MAX_BACKOFF
                    ) from exc
                raise
            wait = min(2**attempt + random.random(), _MAX_BACKOFF)
            logger.warning(
                "Drive API %s, retry %.1fs (attempt %d/%d)",
                exc.resp.status,
                wait,
                attempt + 1,
                _MAX_RETRIES,
            )
            time.sleep(wait)
    raise RuntimeError("unreachable")


def _next_chunk_with_retry(transfer: Any) -> tuple[Any, Any]:
    """Execute resumable upload/download ``next_chunk()`` with retry on transient errors."""
    from googleapiclient.errors import HttpError

    for attempt in range(_MAX_RETRIES):
        try:
            return transfer.next_chunk()  # type: ignore[no-any-return]
        except HttpError as exc:
            retryable, is_rate_limit = _is_retryable_http_error(exc)
            if not retryable or attempt == _MAX_RETRIES - 1:
                if is_rate_limit:
                    raise CloudStorageRateLimitError(
                        "Google Drive 传输触发限流，请稍后重试", retry_after=_MAX_BACKOFF
                    ) from exc
                raise
            wait = min(2**attempt + random.random(), _MAX_BACKOFF)
            logger.warning(
                "Drive chunk %s, retry %.1fs (attempt %d/%d)",
                exc.resp.status,
                wait,
                attempt + 1,
                _MAX_RETRIES,
            )
            time.sleep(wait)
    raise RuntimeError("unreachable")


class _HttpxHttpAdapter:
    """将 ``httpx.Client`` 适配为 ``httplib2.Http`` 接口。

    ``httplib2`` 在未安装 ``PySocks`` 时即使走普通 HTTP 代理也会因 ``socks=None`` 崩溃；
    用仓库已有的 ``httpx`` 承接传输层，可原生支持显式 ``gdrive_proxy_url`` 与系统 ``HTTPS_PROXY``。
    """

    def __init__(self, *, proxy_url: str = "", timeout: float = 60.0) -> None:
        self.timeout = timeout
        self.follow_redirects = True
        self.redirect_codes = {301, 302, 303, 307, 308}
        self.connections: dict[str, Any] = {}
        self._proxy_url = proxy_url.strip() or None
        self._client = httpx.Client(proxy=self._proxy_url, timeout=timeout, follow_redirects=True)

    def close(self) -> None:
        self._client.close()

    def request(
        self,
        uri: str,
        method: str = "GET",
        body: Any = None,
        headers: dict[str, str] | None = None,
        redirections: int = 5,
        connection_type: Any = None,
        **_kwargs: Any,
    ) -> tuple[Any, bytes]:
        import httplib2

        del connection_type
        content: bytes | str | None = body.read() if hasattr(body, "read") else body
        resp = self._client.request(
            method=method,
            url=uri,
            content=content,
            headers=headers,
            follow_redirects=bool(self.follow_redirects and redirections > 0),
        )
        hdrs: dict[str, str] = {k.lower(): v for k, v in resp.headers.items()}
        hdrs["status"] = str(resp.status_code)
        httplib2_resp = httplib2.Response(hdrs)
        httplib2_resp.reason = resp.reason_phrase
        return httplib2_resp, resp.content


def _build_drive_service(credentials: Any, *, proxy_url: str = "") -> Any:
    """构造 Drive v3 service；经 ``_HttpxHttpAdapter`` 显式支持本地代理并设置合理超时。"""
    import google_auth_httplib2
    from googleapiclient.discovery import build

    base_http = _HttpxHttpAdapter(proxy_url=proxy_url, timeout=60.0)
    authed_http = google_auth_httplib2.AuthorizedHttp(credentials, http=base_http)
    return build("drive", "v3", http=authed_http, cache_discovery=False)


# ── Path resolver ─────────────────────────────────────────────


class _PathResolver:
    """Resolves filesystem-like paths to Google Drive file IDs with caching."""

    def __init__(self, service: Any, root_folder_id: str = "root") -> None:
        self._service = service
        self._root_id = root_folder_id
        self._cache: dict[str, str] = {"/": root_folder_id}

    def set_root(self, root_folder_id: str) -> None:
        """Re-root resolver at ``root_folder_id`` and drop cache entries resolved from the old root."""
        self._root_id = root_folder_id
        self._cache = {"/": root_folder_id}

    def resolve(self, path: str) -> str | None:
        """Walk from root to resolve path segments to file IDs. Returns None if not found."""
        segments = [s for s in path.strip("/").split("/") if s]
        if not segments:
            return self._root_id

        current_id = self._root_id
        current_path = "/"

        for segment in segments:
            cache_key = f"{current_path.rstrip('/')}/{segment}"
            if cache_key in self._cache:
                current_id = self._cache[cache_key]
                current_path = cache_key
                continue

            request = self._service.files().list(
                q=f"'{current_id}' in parents and name='{_escape_gql(segment)}' and trashed=false",
                fields="files(id, name)",
                pageSize=1,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            results = _execute_with_retry(request)

            files = results.get("files", [])
            if not files:
                return None

            current_id = files[0]["id"]
            self._cache[cache_key] = current_id
            current_path = cache_key

        return current_id

    def invalidate(self, path: str) -> None:  # pragma: no cover
        """Remove cached entries at or under ``path``. Preserves root mapping."""
        prefix = path.strip("/")
        if not prefix:
            return
        exact = f"/{prefix}"
        nested = f"{exact}/"
        keys_to_remove = [k for k in self._cache if k == exact or k.startswith(nested)]
        for k in keys_to_remove:
            self._cache.pop(k, None)


def _escape_gql(value: str) -> str:  # pragma: no cover
    """Escape special characters for Google Drive query strings."""
    return value.replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"')


def _parse_gdrive_time(iso_str: str) -> float:  # pragma: no cover
    """Parse Google Drive ISO 8601 timestamp to epoch float."""
    if not iso_str:
        return 0.0
    try:
        from datetime import datetime

        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        return dt.timestamp()
    except (ValueError, TypeError):
        return 0.0


# ── Provider ──────────────────────────────────────────────────


class GDriveProvider:  # pragma: no cover
    """Read/write files on Google Drive via OAuth2 user credentials or Service Account."""

    def __init__(  # pragma: no cover
        self,
        service_account_json: dict[str, Any] | None = None,
        root_folder_id: str = "root",
        root_path: str = "",
        *,
        credentials: Any | None = None,
        proxy_url: str = "",
    ) -> None:
        if credentials is None:
            if service_account_json is None:
                raise ValueError("GDriveProvider 需要提供 credentials 或 service_account_json")
            from google.oauth2 import service_account

            credentials = service_account.Credentials.from_service_account_info(
                service_account_json,
                scopes=["https://www.googleapis.com/auth/drive"],
            )

        self._service = _build_drive_service(credentials, proxy_url=proxy_url)
        self._root = root_path.strip("/")
        self._root_id = root_folder_id or "root"
        self._resolver = _PathResolver(self._service, self._root_id)

        # If root_path is specified, resolve it to a folder ID
        if self._root:
            resolved = self._resolver.resolve(self._root)
            if resolved:
                self._resolver.set_root(resolved)
                self._root_id = resolved

    def close(self) -> None:
        """关闭底层 HTTP 连接。"""
        if hasattr(self._service, "close"):
            self._service.close()

    def __enter__(self) -> GDriveProvider:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def _resolve(self, path: str) -> str | None:
        """Resolve a path to a Drive file ID."""
        return self._resolver.resolve(path)

    def _find_child(self, parent_id: str, name: str, *, folders_only: bool = False) -> str | None:
        """Find a child by name under parent_id."""
        query = f"'{parent_id}' in parents and name='{_escape_gql(name)}' and trashed=false"
        if folders_only:
            query += f" and mimeType='{GDRIVE_FOLDER_MIME}'"
        request = self._service.files().list(
            q=query,
            fields="files(id, name)",
            pageSize=1,
            supportsAllDrives=True,
            includeItemsFromAllDrives=True,
        )
        results = _execute_with_retry(request)
        files = results.get("files", [])
        return files[0]["id"] if files else None

    def _ensure_parent_id(self, path: str) -> tuple[str, str]:
        """解析 ``path`` 的 ``(parent_id, file_name)``；父目录不存在时自动创建。"""
        parts = [p for p in path.strip("/").split("/") if p]
        if not parts:
            raise ValueError(f"无效的文件路径: {path!r}")
        file_name = parts[-1]
        parent_path = "/".join(parts[:-1])
        if not parent_path:
            return self._root_id, file_name
        parent_id = self._resolve(parent_path)
        if not parent_id:
            self.mkdir(parent_path)
            parent_id = self._resolve(parent_path)
        if not parent_id:
            raise FileNotFoundError(f"无法创建或定位父目录: {parent_path}")
        return parent_id, file_name

    # ── Diagnostics ────────────────────────────────────────────

    def test_connection(self) -> dict[str, Any]:
        """查询当前 Google Drive 账号邮箱与空间配额（验证凭据与网络连通性）。"""
        request = self._service.about().get(fields="user(emailAddress,displayName),storageQuota(limit,usage)")
        info: dict[str, Any] = _execute_with_retry(request)
        user = info.get("user") or {}
        quota = info.get("storageQuota") or {}
        return {
            "email": str(user.get("emailAddress") or ""),
            "display_name": str(user.get("displayName") or ""),
            "usage_bytes": int(quota.get("usage") or 0),
            "limit_bytes": int(quota.get("limit") or 0),
        }

    # ── Protocol implementation ────────────────────────────────

    def list_directory(self, path: str) -> list[CloudFileInfo]:
        folder_id = self._resolve(path)
        if not folder_id:
            return []

        results: list[CloudFileInfo] = []
        page_token = None
        while True:
            request = self._service.files().list(
                q=f"'{folder_id}' in parents and trashed=false",
                fields="nextPageToken, files(id, name, mimeType, size, modifiedTime)",
                pageSize=1000,
                pageToken=page_token,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            )
            resp = _execute_with_retry(request)
            for f in resp.get("files", []):
                is_folder = f["mimeType"] == GDRIVE_FOLDER_MIME
                name = f["name"]
                rel = f"{path.strip('/')}/{name}".lstrip("/")
                results.append(
                    CloudFileInfo(
                        name=name,
                        path=rel,
                        is_dir=is_folder,
                        size=int(f.get("size", 0)) if not is_folder else 0,
                        modified_at=_parse_gdrive_time(f.get("modifiedTime", "")),
                    )
                )
            page_token = resp.get("nextPageToken")
            if not page_token:
                break

        results.sort(key=lambda x: x.name.lower())
        return results

    def read_file(self, path: str) -> bytes:
        from googleapiclient.http import MediaIoBaseDownload

        file_id = self._resolve(path)
        if not file_id:
            raise FileNotFoundError(f"文件不存在: {path}")

        request = self._service.files().get_media(fileId=file_id, supportsAllDrives=True)
        buf = io.BytesIO()
        downloader = MediaIoBaseDownload(buf, request)
        done = False
        while not done:
            _, done = _next_chunk_with_retry(downloader)
        return buf.getvalue()

    def write_file(self, path: str, content: bytes) -> None:
        from googleapiclient.http import MediaIoBaseUpload

        parent_id, file_name = self._ensure_parent_id(path)
        mime_type = mimetypes.guess_type(file_name)[0] or "application/octet-stream"

        existing_id = self._find_child(parent_id, file_name)
        media = MediaIoBaseUpload(io.BytesIO(content), mimetype=mime_type, resumable=True)

        if existing_id:
            request = self._service.files().update(fileId=existing_id, media_body=media, supportsAllDrives=True)
        else:
            metadata = {"name": file_name, "parents": [parent_id]}
            request = self._service.files().create(body=metadata, media_body=media, fields="id", supportsAllDrives=True)

        _execute_with_retry(request)
        self._resolver.invalidate(path)

    def upload_file(
        self,
        local_path: str | Path,
        remote_path: str,
        *,
        chunk_size: int = _DEFAULT_UPLOAD_CHUNK_SIZE,
    ) -> None:
        """流式分块可恢复上传本地文件到 Google Drive，避免大备份文件撑爆内存。"""
        from googleapiclient.http import MediaFileUpload

        src = Path(local_path)
        if not src.is_file():
            raise FileNotFoundError(f"待上传的本地文件不存在: {src}")

        parent_id, file_name = self._ensure_parent_id(remote_path)
        mime_type = mimetypes.guess_type(file_name)[0] or "application/octet-stream"
        existing_id = self._find_child(parent_id, file_name)
        media = MediaFileUpload(str(src), mimetype=mime_type, chunksize=chunk_size, resumable=True)

        if existing_id:
            request = self._service.files().update(fileId=existing_id, media_body=media, supportsAllDrives=True)
        else:
            metadata = {"name": file_name, "parents": [parent_id]}
            request = self._service.files().create(body=metadata, media_body=media, fields="id", supportsAllDrives=True)

        response = None
        while response is None:
            _, response = _next_chunk_with_retry(request)
        self._resolver.invalidate(remote_path)

    def mkdir(self, path: str) -> None:
        parts = [p for p in path.strip("/").split("/") if p]
        if not parts:
            return
        current_id = self._root_id
        current_path = ""

        for part in parts:
            current_path = f"{current_path}/{part}" if current_path else f"/{part}"
            existing = self._find_child(current_id, part, folders_only=True)
            if existing:
                current_id = existing
            else:
                metadata = {
                    "name": part,
                    "mimeType": GDRIVE_FOLDER_MIME,
                    "parents": [current_id],
                }
                request = self._service.files().create(body=metadata, fields="id", supportsAllDrives=True)
                folder = _execute_with_retry(request)
                current_id = folder["id"]
            self._resolver._cache[current_path] = current_id

    def exists(self, path: str) -> bool:
        return self._resolve(path) is not None

    def is_dir(self, path: str) -> bool:
        file_id = self._resolve(path)
        if not file_id:
            return False
        request = self._service.files().get(fileId=file_id, fields="mimeType", supportsAllDrives=True)
        resp = _execute_with_retry(request)
        is_dir: bool = resp["mimeType"] == GDRIVE_FOLDER_MIME
        return is_dir

    def delete_file(self, path: str) -> None:
        file_id = self._resolve(path)
        if file_id:
            request = self._service.files().delete(fileId=file_id, supportsAllDrives=True)
            _execute_with_retry(request)
            self._resolver.invalidate(path)

    def get_file_info(self, path: str) -> CloudFileInfo | None:
        file_id = self._resolve(path)
        if not file_id:
            return None

        request = self._service.files().get(
            fileId=file_id,
            fields="name, mimeType, size, modifiedTime",
            supportsAllDrives=True,
        )
        resp = _execute_with_retry(request)

        is_folder: bool = resp["mimeType"] == GDRIVE_FOLDER_MIME
        name = resp["name"]
        return CloudFileInfo(
            name=name,
            path=path.strip("/"),
            is_dir=is_folder,
            size=int(resp.get("size", 0)) if not is_folder else 0,
            modified_at=_parse_gdrive_time(resp.get("modifiedTime", "")),
        )

    def walk(self, path: str) -> Iterator[tuple[str, list[str], list[CloudFileInfo]]]:
        yield from self._walk_recursive(path, set())

    def _walk_recursive(self, path: str, visited: set[str]) -> Iterator[tuple[str, list[str], list[CloudFileInfo]]]:
        file_id = self._resolve(path)
        if not file_id or file_id in visited:
            return
        visited.add(file_id)
        children = self.list_directory(path)
        subdirs = [c.name for c in children if c.is_dir]
        files = [c for c in children if not c.is_dir]
        yield (path, subdirs, files)
        for subdir in subdirs:
            sub_path = f"{path.rstrip('/')}/{subdir}"
            yield from self._walk_recursive(sub_path, visited)
