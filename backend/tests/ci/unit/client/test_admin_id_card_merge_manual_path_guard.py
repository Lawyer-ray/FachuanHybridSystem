"""admin 手动合并视图的 temp/ 路径守卫（b-0080-f5）。

POST 的 front_image_path/back_image_path 必须落在 temp/ 下且不含 `..`，
否则 `temp/../a.jpg` 这类路径会收敛到 MEDIA_ROOT 内任意图片并被读走、清理掉。
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.client.admin import id_card_merge_view_admin

_CORNERS = "[[10, 10], [390, 10], [390, 250], [10, 250]]"
_MODULE = "apps.client.admin.id_card_merge_view_admin"


def _post_request(front_image_path: str, back_image_path: str) -> Any:
    request = MagicMock()
    request.method = "POST"
    request.POST = {
        "front_image_path": front_image_path,
        "back_image_path": back_image_path,
        "front_corners": _CORNERS,
        "back_corners": _CORNERS,
    }
    return request


def _call_view(front_image_path: str, back_image_path: str, service: Any) -> tuple[Any, Any, Any]:
    view = id_card_merge_view_admin.id_card_merge_manual_view
    with patch(f"{_MODULE}._get_id_card_merge_service", return_value=service):
        with patch(f"{_MODULE}.messages") as messages_mock:
            with patch(f"{_MODULE}.redirect", return_value="redirected") as redirect_mock:
                response = view.__wrapped__(_post_request(front_image_path, back_image_path))
    return response, messages_mock, redirect_mock


class TestIsTempMediaPath:
    @pytest.mark.parametrize("path", ["temp/front.jpg", "/media/temp/front.jpg", "temp/7/front.jpg"])
    def test_accepts_temp_image(self, path):
        assert id_card_merge_view_admin._is_temp_media_path(path) is True

    @pytest.mark.parametrize(
        "path",
        ["temp/../a.jpg", "/media/temp/../a.jpg", "uploads/a.jpg", "../temp/a.jpg", "temp", "", "temp2/a.jpg"],
    )
    def test_rejects_escape_and_non_temp(self, path):
        assert id_card_merge_view_admin._is_temp_media_path(path) is False


class TestIdCardMergeManualViewPathGuard:
    @pytest.mark.parametrize(
        ("front_image_path", "back_image_path"),
        [
            ("temp/../a.jpg", "temp/back.jpg"),
            ("temp/front.jpg", "/media/temp/../a.jpg"),
            ("uploads/a.jpg", "uploads/b.jpg"),
        ],
    )
    def test_rejects_illegal_paths_before_service(self, front_image_path, back_image_path):
        service = MagicMock()

        response, messages_mock, redirect_mock = _call_view(front_image_path, back_image_path, service)

        assert response == "redirected"
        service.merge_id_card_manual.assert_not_called()
        assert messages_mock.error.called
        redirect_mock.assert_called_once_with("admin:id_card_merge")

    def test_passes_temp_paths_to_service(self):
        service = MagicMock()
        service.merge_id_card_manual.return_value = {"success": True, "pdf_url": "/media/id_card_merged/a.pdf"}

        response, messages_mock, redirect_mock = _call_view("temp/7/front.jpg", "/media/temp/7/back.jpg", service)

        service.merge_id_card_manual.assert_called_once_with(
            front_image_path="temp/7/front.jpg",
            back_image_path="/media/temp/7/back.jpg",
            front_corners=[[10, 10], [390, 10], [390, 250], [10, 250]],
            back_corners=[[10, 10], [390, 10], [390, 250], [10, 250]],
        )
        assert response == "redirected"
        assert messages_mock.success.called
        redirect_mock.assert_called_once_with("admin:id_card_merge")
