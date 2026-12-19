"""格式规范化入口必须跳过 status=processing 的任务（b-0090-f9）。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from django.contrib.admin.sites import AdminSite
from django.test import RequestFactory

from apps.contract_review.admin.format_normalize_admin import FormatNormalizeAdmin
from apps.contract_review.admin.review_task_admin import ReviewTaskAdmin
from apps.contract_review.models import FormatNormalize, ReviewTask


@pytest.mark.django_db
def test_format_normalize_entries_skip_processing_tasks(tmp_path: Path) -> None:
    """processing 归 execute_view 的后台线程等另一个写者：再跑一遍会重复调用 LLM 并覆盖 output_file。"""
    source = tmp_path / "示例合同.docx"
    source.write_bytes(b"placeholder")
    for _ in range(2):
        ReviewTask.objects.create(original_file=str(source), output_file="", status="processing")
    batch_admin = FormatNormalizeAdmin(FormatNormalize, AdminSite())
    action_admin = ReviewTaskAdmin(ReviewTask, AdminSite())
    with (
        patch("apps.contract_review.admin.format_normalize_admin.messages"),
        patch.object(action_admin, "message_user"),
        patch("apps.contract_review.admin.format_normalize_admin.to_media_abs", side_effect=Path),
        patch("apps.contract_review.admin.review_task_admin.to_media_abs", side_effect=Path),
        patch(
            "apps.contract_review.services.format_normalizer.normalize_to_media",
            return_value="contract_review/output/示例合同_规范化.docx",
        ) as normalize,
    ):
        batch_admin.batch_execute_view(RequestFactory().get("/admin/contract_review/formatnormalize/batch-execute/"))
        action_admin.normalize_format(RequestFactory().get("/admin/"), list(ReviewTask.objects.all()))
    assert normalize.call_count == 0
