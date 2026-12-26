"""B-INJ-01 路径注入回归：client 总闸门 + 逐工具 path 参数白名单 + 结构断言。

httpx 合并 URL 时会折叠 ``..`` 路径段：工具把外部可控字符串直接插进 path，
就能借 LOW/MEDIUM 工具名命中任意上游 REST 路由（绕过审批）。这些测试钉死三层防线：

1. ``FachuanClient`` 所有公共请求入口在发请求前拒绝非法路径（``..`` / ``.`` 段、
   query / fragment、``//``、百分号编码、空白 / 控制字符、反斜杠、非 ``/`` 开头）；
   合法路径（含走 ``params=`` 的查询参数）照常放行。
2. 所有把字符串参数插进 path 的工具在拼 URL 前做白名单校验，非法值直接抛
   ``ValueError`` 且一次请求都不发。
3. 结构断言：``mcp_server/tools/**/*.py`` 里所有 f-string 路径插值必须来自
   int 注解 / 白名单校验 helper 的返回值，未校验的裸插值会导致测试失败。
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any
from unittest import mock

import httpx
import pytest

from mcp_server.client import FachuanClient
from mcp_server.path_guard import validate_request_path

_BACKEND = Path(__file__).resolve().parents[4]
_MCP_ROOT = _BACKEND / "mcp_server"
_HOSTILE = "../../../contracts/1/archive/clear-all?x="
_HOSTILE_PATHS = [
    "/a/../b",
    "/a/./b",
    "/contracts/../contracts/1",
    "contracts/1",  # 非 / 开头
    "/contracts/1?x=1",
    "/contracts/1#frag",
    "//evil/x",
    "/a/%2e%2e/b",
    "/a\\..\\b",
    "/a/ /b",
    "/a/\n/b",
    "/a/\x00/b",
    "",
]


# ---------------------------------------------------------------------------
# 1. client 总闸门
# ---------------------------------------------------------------------------


class TestClientPathGate:
    @pytest.mark.parametrize("bad", _HOSTILE_PATHS)
    def test_all_verbs_reject_illegal_path_before_request(self, bad: str) -> None:
        fc = FachuanClient()
        fake_http = mock.MagicMock(spec=httpx.Client)
        fc._http = fake_http
        fc._access_token = "tok"
        fc._expires_at = float("inf")
        with mock.patch.object(fc, "_headers", return_value={"Authorization": "Bearer tok"}):
            for call in (
                lambda: fc.get(bad),
                lambda: fc.post(bad, json={}),
                lambda: fc.put(bad, json={}),
                lambda: fc.patch(bad, json={}),
                lambda: fc.delete(bad),
                lambda: fc.upload(bad, files={"f": ("a.txt", b"x", "text/plain")}),
                lambda: fc.download(bad),
                lambda: fc.download(bad, method="POST", json={}),
            ):
                with pytest.raises(ValueError):
                    call()
        assert fake_http.mock_calls == []

    def test_legal_path_and_params_pass(self) -> None:
        fc = FachuanClient()
        fake_http = mock.MagicMock(spec=httpx.Client)
        resp = mock.MagicMock(spec=httpx.Response)
        resp.status_code = 200
        resp.is_success = True
        resp.content = b'{"ok": true}'
        resp.json.return_value = {"ok": True}
        fake_http.get.return_value = resp
        fc._http = fake_http
        with mock.patch.object(fc, "_headers", return_value={"Authorization": "Bearer tok"}):
            assert fc.get("/contracts/contracts/1", params={"q": "a/b?c"}) == {"ok": True}
        fake_http.get.assert_called_once()
        args, kwargs = fake_http.get.call_args
        assert args[0] == "/contracts/contracts/1"
        assert kwargs["params"] == {"q": "a/b?c"}

    def test_validate_request_path_accepts_normal_routes(self) -> None:
        for good in (
            "/contracts/contracts/1/archive/clear-all",
            "/documents/placeholders/by-key/案件案号",
            "/cases/1/folder-scan/00000000-0000-4000-8000-000000000001",
            "/pdf-splitting/jobs/00000000-0000-4000-8000-000000000001/pages/3/preview",
        ):
            assert validate_request_path(good) == good


# ---------------------------------------------------------------------------
# 2. 逐工具白名单：恶意参数在 client 层之前被拒，一次请求都不发
# ---------------------------------------------------------------------------


class _SpyClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def _record(self, verb: str, path: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append((verb, path, kwargs))
        return {"ok": True}

    def get(self, path: str, **kwargs: Any) -> dict[str, Any]:
        return self._record("get", path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> dict[str, Any]:
        return self._record("post", path, **kwargs)

    def put(self, path: str, **kwargs: Any) -> dict[str, Any]:
        return self._record("put", path, **kwargs)

    def patch(self, path: str, **kwargs: Any) -> dict[str, Any]:
        return self._record("patch", path, **kwargs)

    def delete(self, path: str, **kwargs: Any) -> dict[str, Any]:
        return self._record("delete", path, **kwargs)

    def upload(self, path: str, **kwargs: Any) -> dict[str, Any]:
        return self._record("upload", path, **kwargs)

    def download(self, path: str, **kwargs: Any) -> tuple[bytes, str, str]:
        self.calls.append(("download", path, kwargs))
        return b"x", "x", "application/octet-stream"


def _patch_module_client(monkeypatch: pytest.MonkeyPatch, module: Any) -> _SpyClient:
    spy = _SpyClient()
    monkeypatch.setattr(module, "client", spy)
    return spy


def _assert_rejected(monkeypatch: pytest.MonkeyPatch, module: Any, call: Any) -> None:
    spy = _patch_module_client(monkeypatch, module)
    with pytest.raises(ValueError):
        call()
    assert spy.calls == [], "非法 path 参数必须在发请求前被拒绝"


def test_agent_memory_path_params_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_server.tools.core import agent_memory

    for call in (
        lambda: agent_memory.forget_memory(_HOSTILE),
        lambda: agent_memory.restore_memory(_HOSTILE),
        lambda: agent_memory.confirm_project_fact(_HOSTILE),
    ):
        _assert_rejected(monkeypatch, agent_memory, call)

    spy = _patch_module_client(monkeypatch, agent_memory)
    uid = "00000000-0000-4000-8000-000000000001"
    agent_memory.forget_memory(uid)
    agent_memory.restore_memory(uid)
    agent_memory.confirm_project_fact(uid)
    assert [c[1] for c in spy.calls] == [
        f"/agent/memory/{uid}",
        f"/agent/memory/{uid}/restore",
        f"/agent/memory/{uid}/confirm",
    ]


def test_placeholder_by_key_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_server.tools.documents import placeholder_ops

    _assert_rejected(monkeypatch, placeholder_ops, lambda: placeholder_ops.get_placeholder_by_key(_HOSTILE))
    spy = _patch_module_client(monkeypatch, placeholder_ops)
    placeholder_ops.get_placeholder_by_key("案件案号")
    assert spy.calls[0][1] == "/documents/placeholders/by-key/案件案号"


def test_pdf_splitting_job_id_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_server.tools.pdf_splitting import pdf_splitting

    calls = (
        lambda: pdf_splitting.archive_pdf_split_to_case_folder(_HOSTILE, 1, []),
        lambda: pdf_splitting.get_pdf_split_job(_HOSTILE),
        lambda: pdf_splitting.confirm_pdf_split(_HOSTILE, []),
        lambda: pdf_splitting.cancel_pdf_split(_HOSTILE),
        lambda: pdf_splitting.download_pdf_split_result(_HOSTILE),
        lambda: pdf_splitting.get_pdf_split_page_preview(_HOSTILE, 1),
        lambda: pdf_splitting.download_pdf_split_raw(_HOSTILE),
    )
    for call in calls:
        _assert_rejected(monkeypatch, pdf_splitting, call)

    spy = _patch_module_client(monkeypatch, pdf_splitting)
    uid = "00000000-0000-4000-8000-000000000002"
    pdf_splitting.get_pdf_split_job(uid)
    assert spy.calls[0][1] == f"/pdf-splitting/jobs/{uid}"


def test_contract_review_task_id_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_server.tools.contract_review import review

    calls = (
        lambda: review.get_review_status(_HOSTILE),
        lambda: review.confirm_party(_HOSTILE, "party_a"),
        lambda: review.download_review_result(_HOSTILE),
        lambda: review.download_review_original(_HOSTILE),
        lambda: review.download_normalized_result(_HOSTILE),
    )
    for call in calls:
        _assert_rejected(monkeypatch, review, call)

    spy = _patch_module_client(monkeypatch, review)
    uid = "00000000-0000-4000-8000-000000000003"
    review.get_review_status(uid)
    assert spy.calls[0][1] == f"/contract-review/{uid}/status"


def test_document_parsing_task_id_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_server.tools.documents import parsing

    _assert_rejected(monkeypatch, parsing, lambda: parsing.get_document_parsing_task(_HOSTILE))
    spy = _patch_module_client(monkeypatch, parsing)
    parsing.get_document_parsing_task("42")
    assert spy.calls[0][1] == "/document-parsing/task/42"


def test_enterprise_data_ids_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_server.tools.enterprise_data import enterprise_data

    calls = (
        lambda: enterprise_data.get_company_profile(_HOSTILE),
        lambda: enterprise_data.get_company_risks(_HOSTILE),
        lambda: enterprise_data.get_company_shareholders(_HOSTILE),
        lambda: enterprise_data.get_company_personnel(_HOSTILE),
        lambda: enterprise_data.get_person_profile(_HOSTILE),
    )
    for call in calls:
        _assert_rejected(monkeypatch, enterprise_data, call)

    spy = _patch_module_client(monkeypatch, enterprise_data)
    enterprise_data.get_company_profile("91310000ABC")
    assert spy.calls[0][1] == "/enterprise-data/companies/91310000ABC"


def test_task_queue_ids_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_server.tools.core import task_queue

    for call in (
        lambda: task_queue.delete_task(_HOSTILE),
        lambda: task_queue.delete_schedule(_HOSTILE),
        lambda: task_queue.resubmit_task(_HOSTILE),
    ):
        _assert_rejected(monkeypatch, task_queue, call)

    spy = _patch_module_client(monkeypatch, task_queue)
    qid = "0123456789abcdef0123456789abcdef"  # pragma: allowlist secret
    task_queue.delete_task(qid)
    task_queue.delete_schedule("7")
    task_queue.resubmit_task(qid)
    assert [c[1] for c in spy.calls] == [
        f"/task-queue/tasks/{qid}",
        "/task-queue/schedules/7",
        f"/task-queue/tasks/{qid}/resubmit",
    ]


def test_system_config_key_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_server.tools.core import system_config

    for call in (
        lambda: system_config.patch_system_config(_HOSTILE, {}),
        lambda: system_config.delete_system_config(_HOSTILE),
    ):
        _assert_rejected(monkeypatch, system_config, call)

    spy = _patch_module_client(monkeypatch, system_config)
    system_config.patch_system_config("FEISHU_APP_ID", {})
    system_config.delete_system_config("FEISHU_APP_ID")
    assert [c[1] for c in spy.calls] == [
        "/config/system-configs/FEISHU_APP_ID",
        "/config/system-configs/FEISHU_APP_ID",
    ]


def test_captcha_task_id_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_server.tools.automation import captcha

    for call in (
        lambda: captcha.get_captcha_image(_HOSTILE),
        lambda: captcha.submit_captcha_answer(_HOSTILE, "ABC"),
    ):
        _assert_rejected(monkeypatch, captcha, call)

    spy = _patch_module_client(monkeypatch, captcha)
    captcha.get_captcha_image("12")
    captcha.submit_captcha_answer("12", "ABC")
    assert [c[1] for c in spy.calls] == [
        "/automation/captcha/manual/12/image",
        "/automation/captcha/manual/12/answer",
    ]


def test_folder_scan_session_id_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_server.tools.cases import folder_scan as case_scan
    from mcp_server.tools.contracts import folder_scan as contract_scan

    for call in (
        lambda: case_scan.get_scan_status(1, _HOSTILE),
        lambda: case_scan.create_scan_stage(1, _HOSTILE, []),
    ):
        _assert_rejected(monkeypatch, case_scan, call)
    for call in (
        lambda: contract_scan.get_contract_scan_status(1, _HOSTILE),
        lambda: contract_scan.confirm_contract_scan(1, _HOSTILE),
    ):
        _assert_rejected(monkeypatch, contract_scan, call)

    uid = "00000000-0000-4000-8000-000000000004"
    spy_case = _patch_module_client(monkeypatch, case_scan)
    case_scan.get_scan_status(1, uid)
    assert spy_case.calls[0][1] == f"/cases/1/folder-scan/{uid}"
    spy_contract = _patch_module_client(monkeypatch, contract_scan)
    contract_scan.get_contract_scan_status(1, uid)
    assert spy_contract.calls[0][1] == f"/contracts/1/folder-scan/{uid}"


def test_archive_item_code_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_server.tools.contracts import archive

    _assert_rejected(monkeypatch, archive, lambda: archive.download_archive_item(1, _HOSTILE))
    spy = _patch_module_client(monkeypatch, archive)
    archive.download_archive_item(1, "lt_6")
    assert spy.calls[0][1] == "/contracts/1/archive/download-item/lt_6"


def test_identity_doc_task_id_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_server.tools.clients import clients

    _assert_rejected(monkeypatch, clients, lambda: clients.get_identity_doc_task(_HOSTILE))
    spy = _patch_module_client(monkeypatch, clients)
    clients.get_identity_doc_task("88")
    clients.get_identity_doc_task("0123456789abcdef0123456789abcdef")  # pragma: allowlist secret
    assert [c[1] for c in spy.calls] == [
        "/client/identity-doc/task/88",
        "/client/identity-doc/task/0123456789abcdef0123456789abcdef",  # pragma: allowlist secret
    ]


def test_llm_conversation_session_id_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_server.tools.core import llm_service

    _assert_rejected(monkeypatch, llm_service, lambda: llm_service.get_conversation_history(_HOSTILE))
    spy = _patch_module_client(monkeypatch, llm_service)
    llm_service.get_conversation_history("session_abc123")
    assert spy.calls[0][1] == "/llm/conversation/session_abc123/history"


def test_litigation_type_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_server.tools.documents import litigation

    for call in (
        lambda: litigation.preview_litigation_context(1, _HOSTILE),
        lambda: litigation.download_litigation_document(1, _HOSTILE),
    ):
        _assert_rejected(monkeypatch, litigation, call)

    spy = _patch_module_client(monkeypatch, litigation)
    litigation.preview_litigation_context(1, "complaint")
    litigation.download_litigation_document(1, "defense")
    assert spy.calls[0][1] == "/documents/cases/1/litigation/complaint/preview"
    assert spy.calls[1][1] == "/documents/cases/1/litigation/defense/download"


def test_async_task_status_task_id_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from mcp_server.tools.core import tasks

    _assert_rejected(monkeypatch, tasks, lambda: tasks.get_async_task_status("pdf_split", _HOSTILE))
    spy = _patch_module_client(monkeypatch, tasks)
    tasks.get_async_task_status("pdf_split", "7")
    assert spy.calls[0][1] == "/pdf-splitting/jobs/7"


# ---------------------------------------------------------------------------
# 3. 结构断言：f-string 路径插值必须经过白名单校验
# ---------------------------------------------------------------------------

#: 校验 helper（把参数收敛为白名单形态后再返回）。
_GUARD_HELPERS = frozenset(
    {
        "require_uuid",
        "require_matching",
        "require_choice",
        "require_positive_int",
        "_ensure_uuid",
        "_ensure_export_task_id",
        "_normalize_ref",
        "_require_job_id",
    }
)

#: 结构断言的显式例外：(相对 mcp_server/ 的路径, 函数名, 变量名) → 原因。
#: 这些值已在别处被收敛或被调用方保证形态，无法/不必在插值语句前重复赋值。
_ALLOWED_INTERPOLATIONS: dict[tuple[str, str, str], str] = {
    (
        "tools/core/agent_attachments.py",
        "_load_content",
        "attachment_id",
    ): "read_agent_attachment 入口已按 _ATTACHMENT_ID_RE 校验 UUID，helper 只被它调用",
    (
        "tools/core/agent_attachments.py",
        "_render_pages",
        "attachment_id",
    ): "read_agent_attachment 入口已按 _ATTACHMENT_ID_RE 校验 UUID，helper 只被它调用",
}

#: 结构断言的动态路径调用例外：(相对路径, 函数名) → 原因。
_ALLOWED_DYNAMIC_CALLS: dict[tuple[str, str], str] = {
    (
        "tools/core/tasks.py",
        "get_async_task_status",
    ): "模板来自本地 _KINDS 字面量表；task_id 已过 require_matching 白名单后才 format",
    (
        "tools/contracts/folder_file.py",
        "list_folder_files",
    ): "owner_kind 是字面量 cases/contracts，owner_id 经 int() 收敛（非法字符串直接 ValueError）",
}


def _is_int_annotation(annotation: ast.expr | None) -> bool:
    """注解是否只接受 int（``int`` 或 ``Annotated[int, ...]``）。"""
    if annotation is None:
        return False
    text = ast.unparse(annotation)
    if text == "int":
        return True
    if text.startswith("Annotated[int,"):
        return True
    return False


def _guard_assigned_names(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """收集函数内经过白名单 helper 校验的变量名（含 int 注解参数）。"""
    safe: set[str] = set()
    for arg in fn.args.args + fn.args.kwonlyargs:
        if _is_int_annotation(arg.annotation):
            safe.add(arg.arg)
    for node in ast.walk(fn):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            func = node.value.func
            name = func.id if isinstance(func, ast.Name) else (func.attr if isinstance(func, ast.Attribute) else "")
            if name in _GUARD_HELPERS:
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        safe.add(target.id)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            func = node.value.func
            name = func.id if isinstance(func, ast.Name) else (func.attr if isinstance(func, ast.Attribute) else "")
            if name in _GUARD_HELPERS:
                for arg in node.value.args:
                    if isinstance(arg, ast.Name):
                        safe.add(arg.id)
    return safe


def _mcp_client_module_files() -> list[Path]:
    """导入了 ``mcp_server.client.client`` 的工具模块（排除自建 httpx 客户端）。"""
    files: list[Path] = []
    for path in sorted((_MCP_ROOT / "tools").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imports_shared = any(
            isinstance(node, ast.ImportFrom)
            and node.module == "mcp_server.client"
            and any(a.name == "client" for a in node.names)
            for node in tree.body
        )
        if imports_shared:
            files.append(path)
    return files


def test_all_fstring_path_interpolations_are_whitelisted() -> None:
    """工具里所有 f-string path 插值必须来自 int 注解或白名单 helper 返回值。"""
    violations: list[str] = []
    checked = 0
    for path in _mcp_client_module_files():
        rel = str(path.relative_to(_MCP_ROOT))
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in ast.walk(tree):
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            safe_names = _guard_assigned_names(fn)
            for node in ast.walk(fn):
                if not (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "client"
                ):
                    continue
                if node.func.attr not in {"get", "post", "put", "patch", "delete", "upload", "download"}:
                    continue
                if not node.args:
                    continue
                first = node.args[0]
                if isinstance(first, ast.JoinedStr):
                    for value in first.values:
                        if not isinstance(value, ast.FormattedValue):
                            continue
                        checked += 1
                        expr = value.value
                        if isinstance(expr, ast.Name) and expr.id in safe_names:
                            continue
                        if isinstance(expr, ast.IfExp):
                            # 例：owner_kind in 三元表达式的字面量分支
                            continue
                        key = (rel, fn.name, ast.unparse(expr))
                        if key in _ALLOWED_INTERPOLATIONS:
                            continue
                        violations.append(f"{rel}:{node.lineno} {fn.name} 插值 {ast.unparse(expr)!r} 未经过白名单校验")
                elif not isinstance(first, ast.Constant):
                    key = (rel, fn.name)
                    if key in _ALLOWED_DYNAMIC_CALLS:
                        continue
                    # 局部变量 path / template.format(...) 等动态构造：要求其来源已校验
                    expr = ast.unparse(first)
                    if isinstance(first, ast.Name) and first.id in safe_names:
                        continue
                    violations.append(f"{rel}:{node.lineno} {fn.name} 动态路径 {expr!r} 未经过白名单校验")

    assert checked >= 150, f"f-string 路径插值只扫描到 {checked} 处，AST 解析可能失效"
    assert not violations, "发现未校验的 f-string 路径插值（httpx 会折叠 .. 打到任意上游路由）:\n" + "\n".join(
        f"  - {item}" for item in violations
    )


def test_hostile_value_is_rejected_by_client_even_if_tool_misses_guard() -> None:
    """纵深兜底：即使某个工具漏了白名单，client 总闸门仍拒绝 ``..`` / query。"""
    fc = FachuanClient()
    fake_http = mock.MagicMock(spec=httpx.Client)
    fc._http = fake_http
    fc._access_token = "tok"
    fc._expires_at = float("inf")
    with mock.patch.object(fc, "_headers", return_value={"Authorization": "Bearer tok"}):
        for bad_path in (
            "/agent/memory/../../../contracts/1/archive/clear-all?x=/restore",
            "/documents/placeholders/by-key/../../../organization/lawyers?x=",
            "/config/system-configs/../../../contracts/contracts/1?x=",
        ):
            with pytest.raises(ValueError):
                fc.post(bad_path, json={})
    assert fake_http.mock_calls == []
