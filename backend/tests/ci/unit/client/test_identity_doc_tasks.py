"""证件识别异步任务测试（审计 b-0085-f4）：失败写进 result 不外抛，源文件缺失退化为 skipped。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from django.test import override_settings

from apps.client.models import ClientIdentityDocParseTask
from apps.client.services.identity_doc_task_service import IdentityDocTaskService
from apps.client.tasks import execute_identity_doc_recognition
from apps.testing.factories import LawyerFactory

_REL_PATH = "client_docs/recognize/sample.jpg"


@pytest.mark.django_db
class TestExecuteIdentityDocRecognition:
    def test_failure_returns_failed_result_and_replay_returns_skipped(self, tmp_path: Path):
        abs_path = tmp_path / _REL_PATH
        abs_path.parent.mkdir(parents=True)
        abs_path.write_bytes(b"fake-id-card-bytes")
        service = MagicMock()
        service.extract.side_effect = RuntimeError("llm timeout")
        with (
            override_settings(MEDIA_ROOT=str(tmp_path)),
            patch("apps.client.tasks.IdentityExtractionService", return_value=service),
        ):
            failed = execute_identity_doc_recognition(_REL_PATH, "id_card")
            replay = execute_identity_doc_recognition(_REL_PATH, "id_card")
        assert failed["status"] == "failed" and "RuntimeError" in failed["error"]
        assert not abs_path.exists()  # 失败也删源文件（不留 PII）
        assert (replay["status"], replay["reason"]) == ("skipped", "file_missing")

    def test_polling_maps_failed_result_to_failure(self):
        record = ClientIdentityDocParseTask.objects.create(doc_type="id_card", q_task_id="q-1")
        info = {"task_id": "q-1", "status": "success", "result": {"status": "failed", "error": "RuntimeError"}}
        with patch("apps.client.services.identity_doc_task_service.TaskQueryService") as query:
            query.return_value.get_task_status.return_value = info
            result = IdentityDocTaskService().get_task_status(str(record.id), user=LawyerFactory(is_admin=True))
        assert result["status"] == "failure"
        record.refresh_from_db()
        assert record.status == ClientIdentityDocParseTask.Status.FAILED
