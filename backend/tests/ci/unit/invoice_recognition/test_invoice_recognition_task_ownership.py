"""InvoiceRecognitionService 任务归属过滤（created_by）：锁住超管客户端集成用例覆盖不到的四个象限。"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from apps.invoice_recognition.models import InvoiceRecognitionTask, InvoiceRecord
from apps.invoice_recognition.services.invoice_recognition_service import InvoiceRecognitionService
from apps.testing.factories import LawyerFactory


@pytest.mark.django_db
class TestTaskOwnershipFilter:
    @pytest.fixture
    def svc(self) -> InvoiceRecognitionService:
        return InvoiceRecognitionService(MagicMock(), MagicMock(), MagicMock())

    def test_owner_superuser_anonymous_pass(self, svc) -> None:
        owner = LawyerFactory()
        task = InvoiceRecognitionTask.objects.create(name="归属测试任务", created_by=owner)
        superuser = LawyerFactory(is_superuser=True)
        assert svc._get_task_for_user(task.id, owner).id == task.id
        assert svc._get_task_for_user(task.id, superuser).id == task.id
        assert svc._get_task_for_user(task.id, None).id == task.id  # user=None：匿名/系统调用不过滤
        assert svc.get_task_status(task.id, user=owner)["task"]["id"] == task.id

    def test_other_user_treated_as_missing(self, svc) -> None:
        owner, other_user = LawyerFactory(), LawyerFactory()
        task = InvoiceRecognitionTask.objects.create(name="归属测试任务", created_by=owner)
        with pytest.raises(InvoiceRecognitionTask.DoesNotExist):
            svc._get_task_for_user(task.id, other_user)
        with pytest.raises(InvoiceRecognitionTask.DoesNotExist):
            svc.get_task_status(task.id, user=other_user)

    def test_other_user_cannot_delete_record(self, svc) -> None:
        owner, other_user = LawyerFactory(), LawyerFactory()
        task = InvoiceRecognitionTask.objects.create(name="归属测试任务", created_by=owner)
        record = InvoiceRecord.objects.create(task=task, file_path="", original_filename="越权.pdf", status="success")
        with pytest.raises(InvoiceRecognitionTask.DoesNotExist):
            svc.delete_record(task.id, record.id, user=other_user)
        assert InvoiceRecord.objects.filter(pk=record.id).exists()
