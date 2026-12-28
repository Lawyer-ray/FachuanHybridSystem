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


def _manual_payload(owner_id: str = "u1") -> MergeIdCardManualIn:
    """路径必须落在 ``temp/{owner_id}/`` 下：merge_id_card_manual 会用当前用户 id 校验归属段。"""
    corners = [[0, 0], [100, 0], [100, 60], [0, 60]]
    return MergeIdCardManualIn(
        front_image_path=f"temp/{owner_id}/front.jpg",
        back_image_path=f"temp/{owner_id}/back.jpg",
        front_corners=corners,
        back_corners=corners,
    )


def test_merge_id_card_manual_rate_limited_after_bucket_exhausted(monkeypatch: pytest.MonkeyPatch) -> None:
    """桶打满后第 limit+1 次调用应抛 RateLimitError（未挂装饰器时永不触发）。"""
    # 与实现同口径：装饰器 rate_limit_from_settings("TASK", by_user=True) 在导入时
    # 用 fallback_requests=100 / fallback_window=60 求值。
    limit, _window = get_rate_limit_config("TASK", fallback_requests=100, fallback_window=60)
    request = _factory.post("/api/v1/client/identity-docs/merge-id-card-manual")
    # 限流 key 是 user:<id>（rate_limit_by_user），用随机 id 隔离混跑带来的桶污染；
    # 同一 id 也要写进 payload 路径（temp/{user_id}/），否则归属校验先抛 ValidationException。
    owner_id = uuid4().hex
    request.user = SimpleNamespace(id=owner_id, is_authenticated=True)
    payload = _manual_payload(owner_id)
    # 固定窗口计数（bucket = int(time.time()) // window）：若 600 次调用恰好跨过
    # 60s 边界，计数会归新桶，第 601 次不抛 RateLimitError → 用例闪红
    # （2026-12-28 #903 / test_court_sms_collect_api 同型实测命中）。把 time.time
    # 钉在窗口正中，让计数窗口与墙钟解耦；不改被测限流逻辑。
    monkeypatch.setattr("apps.core.infrastructure.throttling.time.time", lambda: 3_600_030.0)

    with patch("apps.client.api.clientidentitydoc_api._get_id_card_merge_service") as mock_factory:
        mock_service = mock_factory.return_value
        mock_service.merge_id_card_manual.return_value = {"success": True}

        for _ in range(limit):
            merge_id_card_manual(request, payload)

        with pytest.raises(RateLimitError):
            merge_id_card_manual(request, payload)

        assert mock_service.merge_id_card_manual.call_count == limit
