"""clientidentitydoc_api 手动合并端点限流测试（审计 b-0081-f6）。

merge-id-card-manual 走 cv2 读盘 + 透视变换 + PDF 渲染，是同文件最重的路径，
必须与 recognize / merge-id-card / merge-id-card-direct / recognize-submit 一样
挂 ``@rate_limit_from_settings("TASK", by_user=True)``。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.test import RequestFactory

from apps.client.api.clientidentitydoc_api import merge_id_card_manual
from apps.client.schemas import MergeIdCardManualIn
from apps.core.exceptions import RateLimitError
from apps.core.infrastructure.throttling import get_rate_limit_config

_factory = RequestFactory()


def _manual_payload() -> MergeIdCardManualIn:
    corners = [[0, 0], [100, 0], [100, 60], [0, 60]]
    return MergeIdCardManualIn(
        front_image_path="temp/front.jpg",
        back_image_path="temp/back.jpg",
        front_corners=corners,
        back_corners=corners,
    )


def test_merge_id_card_manual_rate_limited_after_bucket_exhausted() -> None:
    """桶打满后第 limit+1 次调用应抛 RateLimitError（未挂装饰器时永不触发）。"""
    # 与实现同口径：装饰器 rate_limit_from_settings("TASK", by_user=True) 在导入时
    # 用 fallback_requests=100 / fallback_window=60 求值。
    limit, _window = get_rate_limit_config("TASK", fallback_requests=100, fallback_window=60)
    request = _factory.post("/api/v1/client/identity-docs/merge-id-card-manual")
    # 限流 key 是 user:<id>（rate_limit_by_user），用随机 id 隔离混跑带来的桶污染
    request.user = SimpleNamespace(id=uuid4().hex, is_authenticated=True)
    payload = _manual_payload()

    with patch("apps.client.api.clientidentitydoc_api._get_id_card_merge_service") as mock_factory:
        mock_service = mock_factory.return_value
        mock_service.merge_id_card_manual.return_value = {"success": True}

        for _ in range(limit):
            merge_id_card_manual(request, payload)

        with pytest.raises(RateLimitError):
            merge_id_card_manual(request, payload)

        assert mock_service.merge_id_card_manual.call_count == limit
