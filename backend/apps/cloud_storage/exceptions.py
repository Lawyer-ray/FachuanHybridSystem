"""Cloud storage specific exceptions."""

from __future__ import annotations


class CloudStorageError(Exception):
    """Base exception for cloud storage operations.

    Attributes:
        provider: Storage provider name (e.g. "WebDAV", "OneDrive")
        retry_after: Suggested seconds to wait before retrying (None if unknown)
    """

    def __init__(self, message: str, *, provider: str = "", retry_after: int | None = None) -> None:
        super().__init__(message)
        self.provider = provider
        self.retry_after = retry_after


class CloudStorageUploadLimitError(CloudStorageError):
    """存储没有流式上传能力、文件又超过单次整文件上传上限时抛出。

    这类错误重试也不会好，只能换存储或调高 ``FACHUAN_BACKUP_INLINE_UPLOAD_MB``。
    """


class CloudStorageRateLimitError(CloudStorageError):
    """Raised when the cloud storage service returns a rate limit (HTTP 503/429)."""

    def __init__(self, message: str, *, provider: str = "", retry_after: int | None = None) -> None:
        super().__init__(message, provider=provider, retry_after=retry_after)
