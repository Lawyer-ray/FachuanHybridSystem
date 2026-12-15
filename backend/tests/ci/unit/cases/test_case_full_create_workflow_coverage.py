"""Tests for case_full_create_workflow — coverage for uncovered branches."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apps.cases.services.case.workflows.case_full_create_workflow import CaseFullCreateWorkflow
from apps.core.exceptions import ConflictError, ValidationException


class TestCaseFullCreateWorkflowInit:
    def test_repo_property_creates_default(self) -> None:
        with patch("apps.cases.services.case.workflows.case_full_create_workflow.CaseFullCreateRepo"):
            wf = CaseFullCreateWorkflow(case_service=MagicMock())
            assert wf.repo is not None

    def test_repo_property_returns_injected(self) -> None:
        mock_repo = MagicMock()
        wf = CaseFullCreateWorkflow(case_service=MagicMock(), repo=mock_repo)
        assert wf.repo is mock_repo


@pytest.mark.django_db()
class TestCaseFullCreateWorkflowRun:
    """Tests for run() — @transaction.atomic on the source method uses savepoints inside pytest-django's test transaction."""

    def test_logs_without_actor_raises(self) -> None:
        wf = CaseFullCreateWorkflow(case_service=MagicMock())
        data = {
            "case": {},
            "parties": [],
            "assignments": [],
            "logs": [{"content": "test"}],
            "supervising_authorities": [],
        }
        with pytest.raises(ValidationException, match="操作人不能为空"):
            wf.run(data=data, actor_id=None)

    def test_duplicate_party_client_ids_raises(self) -> None:
        wf = CaseFullCreateWorkflow(case_service=MagicMock())
        mock_repo = MagicMock()
        wf._repo = mock_repo
        data = {
            "case": {},
            "parties": [{"client_id": 1}, {"client_id": 1}],
            "assignments": [],
            "logs": [],
            "supervising_authorities": [],
        }
        with pytest.raises(ConflictError, match="当事人数据重复"):
            wf.run(data=data)

    def test_duplicate_lawyer_ids_raises(self) -> None:
        wf = CaseFullCreateWorkflow(case_service=MagicMock())
        mock_repo = MagicMock()
        wf._repo = mock_repo
        data = {
            "case": {},
            "parties": [{"client_id": 1}, {"client_id": 2}],
            "assignments": [{"lawyer_id": 1}, {"lawyer_id": 1}],
            "logs": [],
            "supervising_authorities": [],
        }
        with pytest.raises(ConflictError, match="指派数据重复"):
            wf.run(data=data)

    def test_successful_create_no_logs(self) -> None:
        case_service = MagicMock()
        mock_case = SimpleNamespace(id=1)
        case_service.create_case.return_value = mock_case
        mock_repo = MagicMock()
        mock_repo.bulk_create_case_parties.return_value = [SimpleNamespace(id=1)]
        mock_repo.bulk_create_case_assignments.return_value = [SimpleNamespace(id=1)]
        wf = CaseFullCreateWorkflow(case_service=case_service, repo=mock_repo)
        data = {
            "case": {"name": "test"},
            "parties": [{"client_id": 1}],
            "assignments": [{"lawyer_id": 1}],
            "logs": [],
            "supervising_authorities": [],
        }
        result = wf.run(data=data)
        assert result["case"] is mock_case
        mock_repo.bulk_create_case_logs.assert_not_called()

    def test_successful_create_with_logs(self) -> None:
        case_service = MagicMock()
        mock_case = SimpleNamespace(id=1)
        case_service.create_case.return_value = mock_case
        mock_repo = MagicMock()
        mock_repo.bulk_create_case_parties.return_value = []
        mock_repo.bulk_create_case_assignments.return_value = []
        mock_repo.bulk_create_case_logs.return_value = [SimpleNamespace(id=1)]
        mock_repo.bulk_create_supervising_authorities.return_value = []
        wf = CaseFullCreateWorkflow(case_service=case_service, repo=mock_repo)
        data = {
            "case": {},
            "parties": [],
            "assignments": [],
            "logs": [{"content": "created"}],
            "supervising_authorities": [],
        }
        result = wf.run(data=data, actor_id=10)
        mock_repo.bulk_create_case_logs.assert_called_once()

    def test_with_supervising_authorities(self) -> None:
        case_service = MagicMock()
        mock_case = SimpleNamespace(id=1)
        case_service.create_case.return_value = mock_case
        mock_repo = MagicMock()
        mock_repo.bulk_create_case_parties.return_value = []
        mock_repo.bulk_create_case_assignments.return_value = []
        mock_repo.bulk_create_supervising_authorities.return_value = [SimpleNamespace(id=1)]
        wf = CaseFullCreateWorkflow(case_service=case_service, repo=mock_repo)
        data = {
            "case": {},
            "parties": [],
            "assignments": [],
            "logs": [],
            "supervising_authorities": [{"name": "court"}],
        }
        result = wf.run(data=data)
        mock_repo.bulk_create_supervising_authorities.assert_called_once()

    def test_empty_data(self) -> None:
        case_service = MagicMock()
        mock_case = SimpleNamespace(id=1)
        case_service.create_case.return_value = mock_case
        mock_repo = MagicMock()
        mock_repo.bulk_create_case_parties.return_value = []
        mock_repo.bulk_create_case_assignments.return_value = []
        wf = CaseFullCreateWorkflow(case_service=case_service, repo=mock_repo)
        result = wf.run(data={})
        assert result["case"] is mock_case


class TestCaseNumbersArePersisted:
    """`case_numbers` 曾经是死字段：schema 声明了，API handler 与 workflow 都不读。

    建案时带的案号被静默丢弃——不报错、也不落库，事后只能一个个补录。
    这两条钉住「传了就落、并出现在返回值里」。
    """

    @pytest.mark.django_db()
    def test_numbers_are_created_and_returned(self) -> None:
        case_service = MagicMock()
        mock_case = SimpleNamespace(id=1)
        case_service.create_case.return_value = mock_case
        mock_repo = MagicMock()
        mock_repo.bulk_create_case_parties.return_value = []
        mock_repo.bulk_create_case_assignments.return_value = []
        mock_repo.bulk_create_case_numbers.return_value = [SimpleNamespace(number="（20XX）示例民初1号")]
        wf = CaseFullCreateWorkflow(case_service=case_service, repo=mock_repo)

        result = wf.run(
            data={
                "case": {"name": "test"},
                "parties": [],
                "assignments": [],
                "logs": [],
                "supervising_authorities": [],
                "case_numbers": [{"number": "（20XX）示例民初1号"}],
            }
        )

        mock_repo.bulk_create_case_numbers.assert_called_once_with(
            case=mock_case, numbers=[{"number": "（20XX）示例民初1号"}]
        )
        assert len(result["case_numbers"]) == 1

    @pytest.mark.django_db()
    def test_no_numbers_means_no_write(self) -> None:
        case_service = MagicMock()
        case_service.create_case.return_value = SimpleNamespace(id=1)
        mock_repo = MagicMock()
        mock_repo.bulk_create_case_parties.return_value = []
        mock_repo.bulk_create_case_assignments.return_value = []
        wf = CaseFullCreateWorkflow(case_service=case_service, repo=mock_repo)

        result = wf.run(data={"case": {"name": "test"}, "parties": [], "assignments": [], "logs": []})

        mock_repo.bulk_create_case_numbers.assert_not_called()
        assert result["case_numbers"] == []


def test_case_create_full_accepts_numbers_without_case_id() -> None:
    """建案那一刻案件还不存在，所以 `case_numbers[]` 不能要求 `case_id`（`CaseNumberIn` 要）。"""
    from apps.cases.schemas.case_schemas import CaseCreateFull

    payload = CaseCreateFull.model_validate(
        {
            "case": {"name": "系列案之一", "case_type": "civil"},
            "case_numbers": [{"number": "（20XX）示例民初1号", "remarks": "立案通知"}],
            "parties": [],
        }
    )
    assert payload.case_numbers is not None
    assert payload.case_numbers[0].number == "（20XX）示例民初1号"


def test_case_update_can_regroup_after_creation() -> None:
    """案组两列必须出现在 `CaseUpdate` 里——`update_case` 按 `CaseUpdate.model_fields` 落列，
    漏了就等于「建的时候能归组、建完改不了」。"""
    from apps.cases.schemas.case_schemas import CaseUpdate

    assert "group_key" in CaseUpdate.model_fields
    assert "group_name" in CaseUpdate.model_fields
