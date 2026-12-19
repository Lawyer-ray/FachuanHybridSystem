"""格式规范化参考文档的对象级鉴权测试（b-0093-f1）。

`reference_file` 是客户端自由传入的路径：只允许引用本人任务已登记的文件，
无权与不存在同响应，且响应文案不携带服务器绝对路径。
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

_OWN_UPLOAD = "contract_review/uploads/a.docx"
_OTHER_UPLOAD = "contract_review/uploads/other_public.docx"
_MODEL = "apps.contract_review.services.format_service.ReviewTask"
_NORMALIZER = "apps.contract_review.services.format_service.normalize_to_media"


def _user(*, is_superuser: bool = False) -> MagicMock:
    user = MagicMock()
    user.id = 1
    user.is_superuser = is_superuser
    return user


@pytest.fixture
def media_root(tmp_path: Path, settings) -> Path:
    """把 MEDIA_ROOT 指到临时目录，真实走一遍 to_media_abs 的收敛校验。"""
    settings.MEDIA_ROOT = str(tmp_path)
    for rel in (_OWN_UPLOAD, _OTHER_UPLOAD):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b"docx")
    return tmp_path


def _normalize(reference_file: str, *, is_superuser: bool = False, owned: bool = True) -> tuple[Any, ...]:
    """跑一次 normalize_document，返回 (结果, normalizer mock, task, ReviewTask mock)。"""
    from apps.contract_review.services.format_service import FormatTaskService

    task = MagicMock()
    task.id = uuid.uuid4()
    task.user_id = 1
    task.original_file = _OWN_UPLOAD
    task.output_file = None
    with (
        patch(_MODEL) as mock_model,
        patch(_NORMALIZER, return_value="contract_review/output/规范化.docx") as mock_norm,
    ):
        mock_model.objects.get.return_value = task
        # 归属查询的结果：owned=False 即「该文件不属于当前用户的任何任务」
        mock_model.objects.filter.return_value.exists.return_value = owned
        result = FormatTaskService().normalize_document(
            task_id=task.id, user=_user(is_superuser=is_superuser), reference_file=reference_file
        )
    return result, mock_norm, task, mock_model


class TestReferenceFileOwnership:
    def test_other_users_file_is_rejected(self, media_root: Path):
        """他人任务的文件不能被当参考文档读取：failed + 固定文案，不落到 normalizer。"""
        result, mock_norm, task, _ = _normalize(_OTHER_UPLOAD, owned=False)
        assert result["status"] == "failed"
        assert result["message"] == "无效的参考文档路径"
        mock_norm.assert_not_called()
        task.save.assert_not_called()

    def test_own_file_is_accepted(self, media_root: Path):
        """本人任务已登记的文件照常作为参考文档传给 normalizer。"""
        result, mock_norm, _, _ = _normalize(_OWN_UPLOAD, owned=True)
        assert result["status"] == "success"
        assert mock_norm.call_args.kwargs["reference_path"] == media_root / _OWN_UPLOAD

    def test_missing_owned_file_message_hides_absolute_path(self, media_root: Path):
        """本人文件缺失时返回固定文案，不把 MEDIA_ROOT 绝对路径回传客户端。"""
        result, _, _, _ = _normalize("contract_review/uploads/gone.docx", owned=True)
        assert result["message"] == "参考文档不存在"
        assert str(media_root) not in result["message"]

    def test_superuser_is_not_ownership_filtered(self, media_root: Path):
        """超级用户沿用 check_task_access 的放行口径，不做归属查询。"""
        result, _, task, mock_model = _normalize(_OTHER_UPLOAD, is_superuser=True, owned=False)
        assert result["status"] == "success"
        # 唯一的 filter 是写回时的 CAS 条件更新（按 id），不带 user_id 归属条件
        ownership_filters = [c for c in mock_model.objects.filter.call_args_list if "user_id" in c.kwargs]
        assert ownership_filters == []
        mock_model.objects.filter.return_value.exclude.return_value.update.assert_called_once()
        assert mock_model.objects.filter.call_args_list[0].kwargs == {"id": task.id}
