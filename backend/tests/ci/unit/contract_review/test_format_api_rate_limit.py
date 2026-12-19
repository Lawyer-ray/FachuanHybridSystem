"""format_api 重端点的限流回归测试（b-0090-f6）。

POST /contract-review/format/normalize 跑整篇 LLM 分析 + python-docx 全文读写 + 落盘，
GET /{task_id}/download-normalized 输出大文件；同 app 其他重端点都套了
@rate_limit_from_settings("TASK"/"EXPORT", by_user=True)，这两个端点曾漏套。
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import pytest
from asgiref.sync import async_to_sync

from apps.core.exceptions import RateLimitError


def _make_request() -> MagicMock:
    request = MagicMock()
    request.user = MagicMock()
    request.user.is_authenticated = True
    request.user.id = 7
    request.user.is_superuser = False
    request.META = {"REMOTE_ADDR": "203.0.113.7"}
    request.path = "/api/v1/contract-review/format/normalize"
    return request


class TestFormatNormalizeRateLimit:
    @patch("apps.core.infrastructure.throttling.cache")
    def test_normalize_format_rejected_when_task_bucket_exhausted(self, mock_cache: MagicMock) -> None:
        from apps.contract_review.api.format_api import normalize_format
        from apps.contract_review.schemas.format_schemas import FormatNormalizeIn

        mock_cache.aadd = AsyncMock(return_value=False)
        mock_cache.aincr = AsyncMock(return_value=10_000)
        payload = FormatNormalizeIn(task_id=uuid4())
        with pytest.raises(RateLimitError):
            async_to_sync(normalize_format)(_make_request(), payload)
        # 与同 app 其他重端点同口径：落 TASK 桶，不共用默认桶
        assert mock_cache.aadd.await_args.args[0].startswith("ratelimit:task:")

    @patch("apps.core.infrastructure.throttling.cache")
    def test_download_normalized_rejected_when_export_bucket_exhausted(self, mock_cache: MagicMock) -> None:
        from apps.contract_review.api.format_api import download_normalized

        mock_cache.add.return_value = False
        mock_cache.incr.return_value = 10_000
        with pytest.raises(RateLimitError):
            download_normalized(_make_request(), uuid4())
        # 与 review_api 的 download/download-original 同口径：落 EXPORT 桶
        assert mock_cache.add.call_args.args[0].startswith("ratelimit:export:")
