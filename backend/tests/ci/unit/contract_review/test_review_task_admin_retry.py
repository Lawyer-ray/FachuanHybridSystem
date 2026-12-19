"""ReviewTaskAdmin.retry_selected_tasks 的入队失败回滚测试。"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from django.contrib.admin.sites import AdminSite
from django.test import RequestFactory

from apps.contract_review.admin.review_task_admin import ReviewTaskAdmin
from apps.contract_review.models import ReviewTask, TaskStatus


def _make_admin() -> ReviewTaskAdmin:
    admin = ReviewTaskAdmin(ReviewTask, AdminSite())
    admin.message_user = MagicMock()  # 动作只回传消息，测试不关心消息存储
    return admin


@pytest.mark.django_db
class TestRetrySelectedTasksEnqueueFailure:
    """入队失败必须退回原状态，不能留下无 job 的 CONFIRMED 僵尸任务。"""

    def test_attribute_error_from_enqueue_rolls_back_status(self):
        """队列客户端抛 AttributeError（broker 对象不完整）时状态回滚为 completed。"""
        task = ReviewTask.objects.create(original_file="a.docx", status=TaskStatus.COMPLETED)
        admin = _make_admin()
        request = RequestFactory().post("/admin/")

        with patch("apps.core.tasking.submit_task", side_effect=AttributeError("no rpush")):
            admin.retry_selected_tasks(request, ReviewTask.objects.filter(pk=task.pk))

        task.refresh_from_db()
        assert task.status == TaskStatus.COMPLETED
        messages = [call.args[1] for call in admin.message_user.call_args_list]
        assert "1 个审查任务重新提交失败" in messages

    def test_successful_enqueue_keeps_confirmed_status(self):
        """入队成功时任务停在 confirmed，等待 process_review 接手。"""
        task = ReviewTask.objects.create(original_file="a.docx", status=TaskStatus.COMPLETED)
        admin = _make_admin()
        request = RequestFactory().post("/admin/")

        with patch("apps.core.tasking.submit_task") as mock_submit:
            admin.retry_selected_tasks(request, ReviewTask.objects.filter(pk=task.pk))

        assert mock_submit.call_count == 1
        task.refresh_from_db()
        assert task.status == TaskStatus.CONFIRMED
