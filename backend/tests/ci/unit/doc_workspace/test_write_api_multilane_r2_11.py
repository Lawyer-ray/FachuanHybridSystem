"""R2-11：文档工作面 / 文件夹落盘写端点的多栏拒写守卫 + 访问上下文统一。

覆盖：
- doc-workspace apply/apply-batch/comments/files/snapshots-restore/review start/decide/bulk-accept：
  多栏并答会话带 X-Fachuan-Session 时 409（ConflictError），单栏/无会话头放行；
- 案件/合同 folder-mkdir/upload/save/save-as/rename/copy/move/delete：同样 409；
- 异步/同步端点统一从 get_request_access_context 取 user/org_access/perm_open_access
  （request.org_access 存在时用它，而非 getattr(user, "org_access")）。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from django.test import RequestFactory

from apps.agent.services.approval.policy import clear_multi_lane_session, mark_multi_lane_session
from apps.agent.services.approval.write_guard import MULTI_LANE_WRITE_CODE, SESSION_HEADER
from apps.core.exceptions import ConflictError

MULTI = "r2-11-guard-multi"
SINGLE = "r2-11-guard-single"


@pytest.fixture
def multi_session() -> Any:
    mark_multi_lane_session(MULTI)
    try:
        yield MULTI
    finally:
        clear_multi_lane_session(MULTI)


@pytest.fixture
def single_session() -> Any:
    mark_multi_lane_session(SINGLE)
    clear_multi_lane_session(SINGLE)
    return SINGLE


def _post(session_id: str | None = None) -> Any:
    headers = {SESSION_HEADER: session_id} if session_id else {}
    return RequestFactory().post("/doc-workspace/apply", headers=headers)


def _assert_conflict(coro: Any) -> None:
    with pytest.raises(ConflictError) as exc:
        asyncio.run(coro)
    assert exc.value.code == MULTI_LANE_WRITE_CODE


# ── doc-workspace async 写端点 ───────────────────────────────────────────────


class TestDocWorkspaceWriteEndpointsMultiLane:
    def test_apply_batch_refused(self, multi_session: str, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.doc_workspace.api import write_api

        called: list[Any] = []
        monkeypatch.setattr(write_api.write_service, "apply_batch", lambda **kw: called.append(kw) or {})
        payload = write_api.DocApplyBatchIn(kind="contract", owner_id=1, subpath="a.docx", patches=[])
        _assert_conflict(write_api.apply_batch(_post(multi_session), payload))
        assert called == []

    def test_apply_span_refused(self, multi_session: str, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.doc_workspace.api import write_api

        called: list[Any] = []
        monkeypatch.setattr(write_api.write_service, "apply_span", lambda **kw: called.append(kw) or {})
        payload = write_api.DocApplySpanIn(kind="contract", owner_id=1, subpath="a.docx", selection="x", suggested="y")
        _assert_conflict(write_api.apply_span(_post(multi_session), payload))
        assert called == []

    def test_apply_comments_refused(self, multi_session: str, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.doc_workspace.api import write_api

        called: list[Any] = []
        monkeypatch.setattr(write_api.write_service, "apply_comments", lambda **kw: called.append(kw) or {})
        payload = write_api.DocApplyCommentsIn(kind="contract", owner_id=1, subpath="a.docx", comments=[])
        _assert_conflict(write_api.apply_comments(_post(multi_session), payload))
        assert called == []

    def test_restore_snapshot_refused(self, multi_session: str, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.doc_workspace.api import snapshot_api

        called: list[Any] = []
        monkeypatch.setattr(snapshot_api.snapshot_service, "restore", lambda **kw: called.append(kw) or {})
        payload = snapshot_api.DocRestoreIn(kind="contract", owner_id=1, subpath="a.docx", seq=1)
        _assert_conflict(snapshot_api.restore_snapshot(_post(multi_session), payload))
        assert called == []

    def test_start_review_refused(self, multi_session: str, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.doc_workspace.api import review_api

        called: list[Any] = []
        monkeypatch.setattr(review_api.review_pipeline, "create_run", lambda **kw: called.append(kw))
        payload = review_api.DocStartReviewIn(kind="contract", owner_id=1, subpath="a.docx")
        with pytest.raises(ConflictError):
            review_api.start_review(_post(multi_session), payload)
        assert called == []

    def test_decide_finding_refused(self, multi_session: str) -> None:
        from apps.doc_workspace.api import review_api

        payload = review_api.DocDecideIn(action="accept")
        with pytest.raises(ConflictError):
            review_api.decide_finding(_post(multi_session), 1, payload)

    def test_bulk_accept_refused(self, multi_session: str) -> None:
        from apps.doc_workspace.api import review_api

        payload = review_api.DocBulkAcceptIn(confirm=True)
        with pytest.raises(ConflictError):
            review_api.bulk_accept(_post(multi_session), 1, payload)

    def test_single_lane_and_no_header_pass_guard(self, single_session: str) -> None:
        from apps.doc_workspace.api import write_api

        # 无会话头（律师页面操作）与单栏会话都不得被守卫挡住（放行 = 不抛异常，返回 None）
        for request in (_post(None), _post(single_session)):
            assert asyncio.run(write_api._ensure_multi_lane_write(request, "unit")) is None


# ── 案件 / 合同 folder 写端点 ────────────────────────────────────────────────


class TestCaseFolderWriteEndpointsMultiLane:
    @pytest.mark.parametrize(
        "handler_name,payload_factory",
        [
            ("create_case_folder", lambda m: m.CaseFolderEntryNameIn(subpath="", name="新目录")),
            ("rename_case_folder_entry", lambda m: m.CaseFolderEntryNameIn(subpath="a.pdf", name="b.pdf")),
            ("copy_case_folder_entry", lambda m: m.CaseFolderCopyIn(subpath="a.pdf", dest_subpath="d")),
            ("delete_case_folder_entry", lambda m: m.CaseFolderPathIn(subpath="a.pdf")),
        ],
    )
    def test_case_folder_writes_refused(
        self,
        multi_session: str,
        monkeypatch: pytest.MonkeyPatch,
        handler_name: str,
        payload_factory: Any,
    ) -> None:
        import apps.cases.api.case_folder_browse_api as folder_api
        from apps.cases import schemas as case_schemas

        called: list[Any] = []

        async def fake_call_service(method: str, request: Any, case_id: int, **kwargs: Any) -> Any:
            called.append(method)
            return {"stub": True}

        monkeypatch.setattr(folder_api, "_call_service", fake_call_service)
        handler = getattr(folder_api, handler_name)
        with pytest.raises(ConflictError):
            asyncio.run(handler(_post(multi_session), 1, payload_factory(case_schemas)))
        assert called == []

    def test_case_folder_upload_refused(self, multi_session: str, monkeypatch: pytest.MonkeyPatch) -> None:
        import apps.cases.api.case_folder_browse_api as folder_api

        called: list[Any] = []

        async def fake_call_service(method: str, request: Any, case_id: int, **kwargs: Any) -> Any:
            called.append(method)
            return {"stub": True}

        monkeypatch.setattr(folder_api, "_call_service", fake_call_service)
        request = SimpleNamespace(
            headers={SESSION_HEADER: multi_session},
            META={"REMOTE_ADDR": "10.0.0.1"},
            path="/api/v1/cases/1/folder-upload",
            FILES=SimpleNamespace(getlist=lambda _name: []),
        )
        with pytest.raises(ConflictError):
            asyncio.run(folder_api.upload_case_folder_files(request, 1))
        assert called == []


class TestContractFolderWriteEndpointsMultiLane:
    @pytest.mark.parametrize(
        "handler_name,payload_factory",
        [
            ("create_contract_folder", lambda m: m.ContractFolderEntryNameIn(subpath="", name="新目录")),
            ("rename_contract_folder_entry", lambda m: m.ContractFolderEntryNameIn(subpath="a.docx", name="b.docx")),
            ("copy_contract_folder_entry", lambda m: m.ContractFolderCopyIn(subpath="a.docx", dest_subpath="d")),
            ("move_contract_folder_entry", lambda m: m.ContractFolderCopyIn(subpath="a.docx", dest_subpath="d")),
            ("delete_contract_folder_entry", lambda m: m.ContractFolderPathIn(subpath="a.docx")),
        ],
    )
    def test_contract_folder_writes_refused(
        self,
        multi_session: str,
        monkeypatch: pytest.MonkeyPatch,
        handler_name: str,
        payload_factory: Any,
    ) -> None:
        import apps.contracts.api.contract_folder_browse_api as folder_api
        from apps.contracts.schemas import folder_browse_schemas as ext_schemas

        called: list[Any] = []

        async def fake_call_service(method: str, request: Any, contract_id: int, **kwargs: Any) -> Any:
            called.append(method)
            return {"stub": True}

        monkeypatch.setattr(folder_api, "_call_service", fake_call_service)
        handler = getattr(folder_api, handler_name)
        with pytest.raises(ConflictError):
            asyncio.run(handler(_post(multi_session), 1, payload_factory(ext_schemas)))
        assert called == []

    @pytest.mark.parametrize("handler_name,extra", [("save_contract_folder_file", {}), ("save_file_as", {})])
    def test_contract_folder_upload_save_refused(
        self, multi_session: str, monkeypatch: pytest.MonkeyPatch, handler_name: str, extra: dict[str, Any]
    ) -> None:
        import apps.contracts.api.contract_folder_browse_api as folder_api

        called: list[Any] = []

        async def fake_read(request: Any) -> bytes:
            return b"data"

        async def fake_call_service(method: str, request: Any, contract_id: int, **kwargs: Any) -> Any:
            called.append(method)
            return {"stub": True}

        monkeypatch.setattr(folder_api, "_read_single_upload", fake_read)
        monkeypatch.setattr(folder_api, "_call_service", fake_call_service)
        request = RequestFactory().post("/api/v1/contracts/1/folder-save", headers={SESSION_HEADER: multi_session})
        if handler_name == "save_contract_folder_file":
            with pytest.raises(ConflictError):
                asyncio.run(folder_api.save_contract_folder_file(request, 1, "a.docx"))
        else:
            with pytest.raises(ConflictError):
                asyncio.run(folder_api.save_contract_folder_file_as(request, 1, "a.docx", "b.docx"))
        assert called == []

    def test_contract_folder_upload_refused(self, multi_session: str, monkeypatch: pytest.MonkeyPatch) -> None:
        import apps.contracts.api.contract_folder_browse_api as folder_api

        called: list[Any] = []

        async def fake_call_service(method: str, request: Any, contract_id: int, **kwargs: Any) -> Any:
            called.append(method)
            return {"stub": True}

        monkeypatch.setattr(folder_api, "_call_service", fake_call_service)
        request = SimpleNamespace(
            headers={SESSION_HEADER: multi_session}, FILES=SimpleNamespace(getlist=lambda _name: [])
        )
        with pytest.raises(ConflictError):
            asyncio.run(folder_api.upload_contract_folder_files(request, 1))
        assert called == []


# ── 访问上下文统一（R2-11 后半：org_access / perm_open_access） ────────────────


class TestAccessContextUsedByEndpoints:
    def test_apply_batch_uses_request_org_access(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.doc_workspace.api import write_api

        captured: dict[str, Any] = {}

        def fake_apply_batch(**kwargs: Any) -> dict[str, Any]:
            captured.update(kwargs)
            return {"applied": True}

        monkeypatch.setattr(write_api.write_service, "apply_batch", fake_apply_batch)
        request = _post(None)
        user = SimpleNamespace(id=7, username="u")
        request.user = user
        request.org_access = {"lawyers": [{"id": 7}]}
        payload = write_api.DocApplyBatchIn(kind="contract", owner_id=1, subpath="a.docx", patches=[])

        asyncio.run(write_api.apply_batch(request, payload))

        assert captured["user"] is user
        assert captured["org_access"] == {"lawyers": [{"id": 7}]}

    def test_restore_snapshot_uses_request_context_user(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from apps.doc_workspace.api import snapshot_api

        captured: dict[str, Any] = {}

        def fake_restore(**kwargs: Any) -> dict[str, Any]:
            captured.update(kwargs)
            return {"restored": True}

        monkeypatch.setattr(snapshot_api.snapshot_service, "restore", fake_restore)
        request = _post(None)
        user = SimpleNamespace(id=9, username="u9")
        request.user = user
        request.org_access = {"lawyers": []}
        payload = snapshot_api.DocRestoreIn(kind="contract", owner_id=1, subpath="a.docx", seq=2)

        result = asyncio.run(snapshot_api.restore_snapshot(request, payload))

        assert result.restored is True
        assert captured["user"] is user
        assert captured["org_access"] == {"lawyers": []}

    def test_case_folder_call_service_forwards_perm_open_access(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import apps.cases.api.case_folder_browse_api as folder_api

        captured: dict[str, Any] = {}

        class _Svc:
            def list_entries(self, **kwargs: Any) -> dict[str, Any]:
                captured.update(kwargs)
                return {"items": []}

        monkeypatch.setattr(folder_api, "_get_folder_browse_service", lambda: _Svc())
        request = RequestFactory().get("/api/v1/cases/1/folder-entries")
        user = SimpleNamespace(id=5, username="u5")
        request.user = user
        request.org_access = {"lawyers": []}
        request.perm_open_access = True

        asyncio.run(folder_api._call_service("list_entries", request, 1))

        assert captured["user"] is user
        assert captured["org_access"] == {"lawyers": []}
        assert captured["perm_open_access"] is True
