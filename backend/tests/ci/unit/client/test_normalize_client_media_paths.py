"""normalize_client_media_paths 的冲突/跳过明细回归测试（审计 b-0081-f9）。

撞 (client, file_path) 唯一约束的行只跳过并打印明细，不得中断整条命令；
落在 MEDIA_ROOT 之外与空值的跳过行要带行标识分桶输出。
"""

from __future__ import annotations

from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command
from django.test import override_settings

from apps.client.models import Client, ClientIdentityDoc

pytestmark = pytest.mark.django_db


def _doc(client: Client, doc_type: str, file_path: str | None) -> ClientIdentityDoc:
    return ClientIdentityDoc.objects.create(client=client, doc_type=doc_type, file_path=file_path)


def _run() -> str:
    out = StringIO()
    call_command("normalize_client_media_paths", stdout=out)
    return out.getvalue()


def test_conflict_row_skipped_instead_of_aborting(tmp_path: Path) -> None:
    base = Path(tmp_path).resolve()
    client = Client.objects.create(name="测试当事人", client_type=Client.NATURAL)
    _doc(client, ClientIdentityDoc.ID_CARD, "client_docs/x.jpg")  # 已归一化的同路径行
    conflict = _doc(client, ClientIdentityDoc.PASSPORT, f"{base}/client_docs/x.jpg")
    other = _doc(client, ClientIdentityDoc.HOUSEHOLD_REGISTER, f"{base}/client_docs/y.jpg")

    with override_settings(MEDIA_ROOT=str(base)):
        output = _run()

    conflict.refresh_from_db()
    other.refresh_from_db()
    assert conflict.file_path == f"{base}/client_docs/x.jpg", "撞唯一约束的行不得被改写"
    assert other.file_path == "client_docs/y.jpg", "冲突之外的其它行仍须完成归一化"
    assert "冲突" in output and str(conflict.pk) in output


def test_skipped_rows_report_identifiers_by_reason(tmp_path: Path) -> None:
    base = Path(tmp_path).resolve()
    client = Client.objects.create(name="测试当事人", client_type=Client.NATURAL)
    outside = _doc(client, ClientIdentityDoc.ID_CARD, str(base / "elsewhere" / "z.jpg"))
    empty = _doc(client, ClientIdentityDoc.PASSPORT, None)

    with override_settings(MEDIA_ROOT=str(base / "media")):
        output = _run()

    assert str(outside.pk) in output and "MEDIA_ROOT 之外" in output
    assert str(empty.pk) in output and "空值" in output
