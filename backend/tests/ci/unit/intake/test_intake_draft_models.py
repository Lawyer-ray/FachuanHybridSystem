"""IntakeDraft / IntakeDraftCommand 数据模型约束测试（全部虚构占位数据）。"""

from __future__ import annotations

import pytest
from django.db import IntegrityError, transaction

from apps.contracts.models import Contract
from apps.intake.models import IntakeDraft, IntakeDraftCommand

pytestmark = [pytest.mark.unit, pytest.mark.django_db]


def _draft(**kwargs: object) -> IntakeDraft:
    defaults: dict[str, object] = {"source_key": "upload:abc123"}
    defaults.update(kwargs)
    return IntakeDraft.objects.create(**defaults)


def test_default_status_is_draft() -> None:
    draft = _draft()
    assert draft.status == IntakeDraft.Status.DRAFT


def test_source_key_unique_conflict_raises_integrity_error() -> None:
    _draft(source_key="upload:dup")
    with pytest.raises(IntegrityError), transaction.atomic():
        _draft(source_key="upload:dup")


def test_committed_without_contract_or_case_fails_check_constraint() -> None:
    with pytest.raises(IntegrityError), transaction.atomic():
        _draft(source_key="upload:no-target", status=IntakeDraft.Status.COMMITTED)


def test_committed_with_contract_passes_check_constraint() -> None:
    contract = Contract.objects.create(name="甲某与乙公司委托合同", case_type="civil")
    draft = _draft(source_key="upload:with-contract", status=IntakeDraft.Status.COMMITTED, contract=contract)
    draft.refresh_from_db()
    assert draft.status == IntakeDraft.Status.COMMITTED
    assert draft.contract_id == contract.id


def test_non_committed_without_target_is_allowed() -> None:
    draft = _draft(source_key="upload:ready", status=IntakeDraft.Status.READY)
    assert draft.contract_id is None
    assert draft.case_id is None


def test_command_draft_seq_unique() -> None:
    draft = _draft(source_key="upload:cmds")
    IntakeDraftCommand.objects.create(draft=draft, seq=1, kind="analyze")
    with pytest.raises(IntegrityError), transaction.atomic():
        IntakeDraftCommand.objects.create(draft=draft, seq=1, kind="patch")


def test_command_empty_request_id_allows_multiple_rows() -> None:
    draft = _draft(source_key="upload:empty-req")
    IntakeDraftCommand.objects.create(draft=draft, seq=1, kind="analyze", request_id="")
    IntakeDraftCommand.objects.create(draft=draft, seq=2, kind="patch", request_id="")
    assert draft.commands.filter(request_id="").count() == 2


def test_command_non_empty_request_id_duplicate_raises_integrity_error() -> None:
    draft = _draft(source_key="upload:dup-req")
    IntakeDraftCommand.objects.create(draft=draft, seq=1, kind="analyze", request_id="req-001")
    with pytest.raises(IntegrityError), transaction.atomic():
        IntakeDraftCommand.objects.create(draft=draft, seq=2, kind="patch", request_id="req-001")


def test_command_same_request_id_allowed_on_different_drafts() -> None:
    draft_a = _draft(source_key="upload:draft-a")
    draft_b = _draft(source_key="upload:draft-b")
    IntakeDraftCommand.objects.create(draft=draft_a, seq=1, kind="analyze", request_id="req-shared")
    IntakeDraftCommand.objects.create(draft=draft_b, seq=1, kind="analyze", request_id="req-shared")
    assert IntakeDraftCommand.objects.filter(request_id="req-shared").count() == 2


def test_commands_cascade_deleted_with_draft() -> None:
    draft = _draft(source_key="upload:cascade")
    IntakeDraftCommand.objects.create(draft=draft, seq=1, kind="analyze")
    IntakeDraftCommand.objects.create(draft=draft, seq=2, kind="confirm")
    draft.delete()
    assert IntakeDraftCommand.objects.filter(draft_id=draft.id).count() == 0


def test_str_does_not_leak_draft_content() -> None:
    draft = _draft(
        source_key="upload:str-check",
        instruction_text="律师费写23000元",
        draft={"project": {"name": "甲某诉乙公司合同纠纷"}, "parties": [{"name": "甲某"}]},
        provenance={"project.name": {"file": "委托代理合同.pdf", "quote": "甲方：甲某"}},
    )
    text = str(draft)
    assert f"IntakeDraft#{draft.pk}" in text
    assert draft.status in text
    assert draft.source_key in text
    for secret in ("甲某", "乙公司", "23000", "委托代理合同.pdf", "甲方"):
        assert secret not in text
