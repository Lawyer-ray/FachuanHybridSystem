"""身份证手动合并临时图归属校验（审计 b-0081-f5）。

临时图落盘在 temp/{user_id}/ 下，merge-id-card-manual 只接受当前用户自己目录里的图，
否则任一认证用户凭他人 temp 路径即可合并读走并删除对方的证件临时图。
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from apps.client.api.clientidentitydoc_api import merge_id_card_manual
from apps.client.schemas import MergeIdCardManualIn
from apps.client.services.id_card_merge.facade import IdCardMergeService
from apps.core.exceptions import ValidationException

_CORNERS: list[list[int]] = [[0, 0], [100, 0], [100, 63], [0, 63]]
_SERVICE_FACTORY = "apps.client.api.clientidentitydoc_api._get_id_card_merge_service"


def _request(user_id: int = 7) -> MagicMock:
    request = MagicMock()
    request.auth = SimpleNamespace(id=user_id)
    return request


def _payload(front_image_path: str, back_image_path: str) -> MergeIdCardManualIn:
    return MergeIdCardManualIn(
        front_image_path=front_image_path,
        back_image_path=back_image_path,
        front_corners=_CORNERS,
        back_corners=_CORNERS,
    )


def test_own_temp_images_allowed():
    service = MagicMock()
    service.merge_id_card_manual.return_value = {"success": True}
    with patch(_SERVICE_FACTORY, return_value=service):
        result = merge_id_card_manual(_request(7), _payload("/media/temp/7/front_abc123.jpg", "temp/7/back_def456.jpg"))
    assert result["success"] is True
    service.merge_id_card_manual.assert_called_once()


@pytest.mark.parametrize(
    ("front_image_path", "back_image_path"),
    [
        ("/media/temp/8/front_abc123.jpg", "temp/7/back_def456.jpg"),
        ("temp/front_abc123.jpg", "temp/7/back_def456.jpg"),
    ],
)
def test_foreign_or_unowned_temp_path_rejected(front_image_path: str, back_image_path: str):
    service = MagicMock()
    with patch(_SERVICE_FACTORY, return_value=service):
        with pytest.raises(ValidationException) as exc_info:
            merge_id_card_manual(_request(7), _payload(front_image_path, back_image_path))
    assert exc_info.value.code == "INVALID_IMAGE_PATH"
    service.merge_id_card_manual.assert_not_called()


def test_temp_image_saved_under_owner_directory():
    uploaded = MagicMock()
    uploaded.name = "id_card.jpg"
    uploaded.read.return_value = b"raw-image-bytes"
    with patch("apps.client.services.id_card_merge.image_io.default_storage") as storage:
        storage.save.return_value = "temp/7/front_abc123.jpg"
        IdCardMergeService()._save_temp_image(uploaded, "front", user=SimpleNamespace(id=7))
    saved_path = storage.save.call_args[0][0]
    assert saved_path.startswith("temp/7/front_")
    assert saved_path.endswith(".jpg")
