"""`TaskEditApplyIn.task_id` 必须是 UUID：非法值在入参校验期挡住，而不是落到 500。

裸 `str` 的 `task_id` 能通过 ninja 校验，直落 `apply_to_task` 的
`ReviewTask.objects.filter(id=task_id)`；`ReviewTask.id` 是 UUIDField，Django 在构造
查询时抛 `django.core.exceptions.ValidationError`，而全局处理器只注册了 ninja 的
ValidationError（`apps/core/exceptions/handlers.py`），于是落到兜底 500 INTERNAL_ERROR。

判据：与同包 `format_schemas.FormatNormalizeIn.task_id` 同口径——字段类型是 `UUID`，
非法值在 Schema 校验期抛 ValidationError（ninja 映射为 422），合法值解析成 `uuid.UUID`。
纯 Schema 校验，不连库。
"""

from __future__ import annotations

from uuid import UUID

import pytest
from pydantic import ValidationError

from apps.contract_review.schemas.direct_edit_schemas import TaskEditApplyIn
from apps.contract_review.schemas.format_schemas import FormatNormalizeIn

_VALID_TASK_ID = "3f6c1f1e-5b1a-4c62-9a5b-0d1e2f3a4b5c"


def test_invalid_task_id_rejected_at_schema_validation() -> None:
    """非法 UUID 必须在入参校验期就报错，不能一路透传到 queryset 过滤。"""
    with pytest.raises(ValidationError):
        TaskEditApplyIn(task_id="not-a-uuid", selection="原文段落", suggested="改写段落")


def test_valid_task_id_parses_to_uuid_like_format_normalize_in() -> None:
    """口径与 ``FormatNormalizeIn.task_id`` 对齐：合法值解析成 UUID，注解一致。"""
    payload = TaskEditApplyIn(task_id=_VALID_TASK_ID, selection="原文段落", suggested="改写段落")
    assert isinstance(payload.task_id, UUID)
    assert (
        TaskEditApplyIn.model_fields["task_id"].annotation
        is FormatNormalizeIn.model_fields["task_id"].annotation
    )
