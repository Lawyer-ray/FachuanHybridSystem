"""ClientDeletionWorkflow 清理物理文件前必须复核引用。

ClientIdentityDoc 的唯一约束是 (client, file_path)，不同 client 可共用同一 file_path，
删除其中一个客户时不得连带删掉另一条记录仍在引用的物理文件。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from django.test import override_settings

from apps.client.models import Client
from apps.client.workflows import ClientDeletionWorkflow
from apps.testing.factories import ClientFactory, ClientIdentityDocFactory

SHARED_PATH = "identity_docs/shared/shared.pdf"


def _put_shared_file(media_root: Path) -> Path:
    file_abs = media_root / SHARED_PATH
    file_abs.parent.mkdir(parents=True, exist_ok=True)
    file_abs.write_bytes(b"%PDF-1.4 shared")
    return file_abs


def _delete_client_files(client: Client, media_root: Path, capture: Any) -> None:
    """按 ClientMutationService.delete_client 的顺序：收集路径 → 删库 → on_commit 清理。"""
    workflow = ClientDeletionWorkflow()
    with override_settings(MEDIA_ROOT=str(media_root)), capture(execute=True):
        file_paths = workflow.collect_client_file_paths(client_id=client.pk)
        client.delete()
        workflow.cleanup_files_on_commit(file_paths=file_paths)


@pytest.mark.django_db
def test_shared_file_kept_when_other_client_still_references(
    tmp_path: Path, django_capture_on_commit_callbacks: Any
) -> None:
    file_abs = _put_shared_file(tmp_path)
    deleted_client = ClientFactory(client_type=Client.NATURAL)
    keeper_client = ClientFactory(client_type=Client.NATURAL)
    ClientIdentityDocFactory(client=deleted_client, file_path=SHARED_PATH)
    ClientIdentityDocFactory(client=keeper_client, file_path=SHARED_PATH)

    _delete_client_files(deleted_client, tmp_path, django_capture_on_commit_callbacks)

    assert file_abs.exists(), "仍被其它 client 引用的物理文件不得删除"


@pytest.mark.django_db
def test_exclusive_file_removed_after_client_deletion(
    tmp_path: Path, django_capture_on_commit_callbacks: Any
) -> None:
    file_abs = _put_shared_file(tmp_path)
    client = ClientFactory(client_type=Client.NATURAL)
    ClientIdentityDocFactory(client=client, file_path=SHARED_PATH)

    _delete_client_files(client, tmp_path, django_capture_on_commit_callbacks)

    assert not file_abs.exists(), "独占文件在引用记录删除后仍应被清理"
