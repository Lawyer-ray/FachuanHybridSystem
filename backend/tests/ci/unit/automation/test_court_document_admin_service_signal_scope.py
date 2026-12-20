"""b-0041-f3 回归：暂停文书清理必须限于当前上下文，不得改全局 post_delete 信号表。

不触库：假 Manager 替代 ORM 取数/删除，只执行 _delete_document_records 真实函数体。
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from django.db.models.signals import post_delete

from apps.automation.models import CourtDocument
from apps.automation.services.admin.court_document_admin_service import CourtDocumentAdminService


@pytest.fixture(autouse=True)
def _run_on_commit_immediately(monkeypatch: pytest.MonkeyPatch) -> None:
    """接收器用 transaction.on_commit 登记删文件；自动提交语义下等价立即执行。"""
    import django.db.transaction as dj_transaction

    monkeypatch.setattr(dj_transaction, "on_commit", lambda func, using=None, robust=False: func())


def test_delete_records_suppresses_cleanup_in_current_context_only(tmp_path: Path) -> None:
    file_a = tmp_path / "deleted_doc.pdf"
    file_b = tmp_path / "other_doc.pdf"
    file_a.write_bytes(b"b-0041-f3")
    file_b.write_bytes(b"b-0041-f3")
    loop_doc = CourtDocument(id=1, local_file_path=str(file_a))
    entered = threading.Event()
    release = threading.Event()

    class _FakeQuerySet:
        def __iter__(self) -> Any:
            return iter([loop_doc])

        def delete(self) -> tuple[int, dict[str, int]]:
            post_delete.send(sender=CourtDocument, instance=loop_doc)  # 删记录期间的自身清理
            entered.set()  # 停在删记录窗口内，模拟 delete() 的 DB I/O
            assert release.wait(10), "主线程未放行"
            return (1, {})

    class _FakeManager:
        def filter(self, **kwargs: Any) -> _FakeQuerySet:
            return _FakeQuerySet()

    raw_delete = getattr(CourtDocumentAdminService._delete_document_records, "__wrapped__", None)
    assert raw_delete is not None, "未找到 @transaction.atomic 包裹前的函数体"
    original_objects = CourtDocument.objects
    CourtDocument.objects = _FakeManager()  # type: ignore[misc,assignment]
    result: dict[str, Any] = {}

    def _deleting_thread() -> None:
        try:
            result["ret"] = raw_delete(CourtDocumentAdminService(), [1])
        except Exception as exc:
            result["err"] = repr(exc)

    worker = threading.Thread(target=_deleting_thread, name="court-document-delete")
    worker.start()
    assert entered.wait(10), "删记录线程未进入 delete() 窗口"
    try:
        assert file_a.exists(), "删记录期间的自身清理未被抑制，会绕过 delete_files 开关"
        # 另一线程（另一请求）删除自己那条带物理文件的 CourtDocument
        post_delete.send(sender=CourtDocument, instance=CourtDocument(id=2, local_file_path=str(file_b)))
        assert not file_b.exists(), "并发删除 CourtDocument 时清理信号被全局暂停，物理文件成为孤儿"
    finally:
        release.set()
        worker.join(timeout=15)
        CourtDocument.objects = original_objects  # type: ignore[misc]

    assert "err" not in result, result
    assert result.get("ret") == (1, [(1, str(file_a))]), result
