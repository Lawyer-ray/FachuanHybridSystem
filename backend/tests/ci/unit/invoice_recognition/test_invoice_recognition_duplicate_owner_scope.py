"""InvoiceRecognitionService._check_duplicate 跨任务分支按任务归属（created_by）收窄。"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from apps.invoice_recognition.models import InvoiceRecognitionTask, InvoiceRecord, InvoiceRecordStatus
from apps.invoice_recognition.services.invoice_recognition_service import InvoiceRecognitionService
from apps.testing.factories import LawyerFactory

INVOICE_NUMBER = "00000001"


@pytest.mark.django_db
class TestCrossTaskDuplicateOwnerScope:
    @pytest.fixture
    def svc(self) -> InvoiceRecognitionService:
        return InvoiceRecognitionService(MagicMock(), MagicMock(), MagicMock())

    def _record(self, task: InvoiceRecognitionTask, filename: str) -> InvoiceRecord:
        return InvoiceRecord.objects.create(
            task=task,
            file_path="",
            original_filename=filename,
            invoice_number=INVOICE_NUMBER,
            total_amount=Decimal("100.00"),
            status=InvoiceRecordStatus.SUCCESS,
        )

    def test_other_user_task_does_not_make_record_duplicate(self, svc) -> None:
        other, owner = LawyerFactory(), LawyerFactory()
        other_task = InvoiceRecognitionTask.objects.create(name="他人任务", created_by=other)
        owner_task = InvoiceRecognitionTask.objects.create(name="本人任务", created_by=owner)
        self._record(other_task, "他人.pdf")
        owner_record = self._record(owner_task, "本人.pdf")

        is_dup, dup_of_id = svc._check_duplicate(owner_record)
        owner_record.is_duplicate, owner_record.duplicate_of_id = is_dup, dup_of_id
        owner_record.save(update_fields=["is_duplicate", "duplicate_of_id"])

        assert (is_dup, dup_of_id) == (False, None)
        payload = svc.get_task_status(owner_task.id, user=owner)["records"][0]
        assert payload["duplicate_of_id"] is None
        assert svc.get_total_amount(owner_task.id) == Decimal("100.00")

    def test_same_owner_other_task_still_makes_record_duplicate(self, svc) -> None:
        owner = LawyerFactory()
        first_task = InvoiceRecognitionTask.objects.create(name="首任务", created_by=owner)
        second_task = InvoiceRecognitionTask.objects.create(name="次任务", created_by=owner)
        first_record = self._record(first_task, "首.pdf")
        second_record = self._record(second_task, "次.pdf")
        assert svc._check_duplicate(second_record) == (True, first_record.id)
