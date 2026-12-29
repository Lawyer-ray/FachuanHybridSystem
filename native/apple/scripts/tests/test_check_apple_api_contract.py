#!/usr/bin/env python3
"""check-apple-api-contract.py 的单测（stdlib unittest + tempdir 合成 fixture）。

运行：
  python3 -m unittest discover -s native/apple/scripts/tests -p 'test_*.py' -v
"""
from __future__ import annotations

import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "check-apple-api-contract.py"
SPEC = importlib.util.spec_from_file_location("check_apple_api_contract", SCRIPT)
assert SPEC and SPEC.loader
contract = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(contract)
REPO_ROOT = SCRIPT.parents[3]

SSE_PY = """\
from typing import Literal
from pydantic import BaseModel

class _RunScoped(BaseModel):
    run_id: str = ""
    agent: str = ""

class MetaEvent(_RunScoped):
    type: Literal["meta"]
    session_id: str

class DeltaEvent(_RunScoped):
    type: Literal["delta"]
    content: str

class DoneEvent(_RunScoped):
    type: Literal["done"]
    session_id: str
    message_id: int | None = None
"""

SSE_TS = """\
export type AgentStreamEvent =
  | { type: 'meta'; session_id: string }
  | { type: 'delta'; content: string }
  | { type: 'done'; session_id: string; message_id?: number }
"""

TRANSCRIPT_SWIFT = """\
public struct AgentStreamEvent: Equatable, Sendable {
    public let type: String
    public var runId: String?
    public var agent: String?
    public var sessionId: String?
    public var content: String?
    public var messageId: Int?
}

extension AgentStreamEvent: Decodable {
    private enum CodingKeys: String, CodingKey { case type }
    public init(from decoder: Decoder) throws {
        let obj = try decoder.singleValueContainer().decode([String: JSONValue].self)
        func str(_ key: String) -> String? { nil }
        func int(_ key: String) -> Int? { nil }
        self.init(type: str("type") ?? "unknown")
        runId = str("run_id")
        agent = str("agent")
        sessionId = str("session_id")
        content = str("content")
        messageId = int("message_id")
    }
}

enum EventDispatch {
    static func route(_ type: String) -> Int {
        switch type {
        case "meta": return 1
        case "delta": return 2
        case "done": return 3
        default: return 0
        }
    }
}
"""

MODELS_SWIFT = """\
public struct AgentSession: Codable, Equatable, Identifiable, Sendable {
    public var sessionId: String
    public var llmModel: String
    public var id: String { sessionId }
}
"""

LIVE_COPILOT_SWIFT = """\
import Foundation

private struct PendingApprovalDTO: Decodable {
    let approvalId: String
    let sessionId: String?
    let toolName: String
}

private struct PendingQuestionDTO: Decodable {
    let questionId: String
    let sessionId: String?
}

public struct LiveCopilotAPI {
    private let client: APIClient
    public func listSessions() async throws -> [AgentSession] {
        return try await client.get("agent/sessions")
    }
    public func createSession() async throws -> AgentSession {
        return try await client.post("agent/sessions", body: body)
    }
    public func rename(sessionId: String) async throws {
        let _: AgentSession = try await client.patch("agent/sessions/\\(sessionId)", body: body)
    }
    public func send(sessionId: String) async throws {
        var request = client.makeRequest(method: "POST", path: "agent/sessions/\\(sessionId)/messages", body: data)
        _ = try await client.execute(request)
    }
    public func fetchEntries(kind: String, id: Int) async throws -> Folder {
        let path: String
        switch kind {
        case "case":
            path = "cases/\\(id)/folder-entries"
        case "contract":
            path = "contracts/\\(id)/folder-entries"
        default:
            throw FachuanAPIError.network("unsupported")
        }
        return try await client.get(path)
    }
}
"""

MENU_BAR_SWIFT = """\
import Foundation

public struct LiveMenuBarDomainAPI {
    private let client: APIClient
    public func fetchCourtSms() async throws -> CourtSmsPage {
        let page: CourtSmsPage = try await client.get("automation/court-sms")
        return page
    }
    public func fetchIntakes() async throws -> [PaymentIntakeItem] {
        return try await client.get("contracts/finance/intake/pending")
    }
    public func archive(messageId: Int) async throws {
        var request = client.makeRequest(method: "POST", path: "inbox/messages/\\(messageId)/archive")
        _ = try await client.execute(request)
    }
}
"""

DOC_WORKSPACE_SWIFT = """\
public struct DocApplyResponse: Codable, Equatable, Sendable {
    public var applied: Bool
    public var revIds: [Int]?
    public var previousSeq: Int?
    private enum CodingKeys: String, CodingKey {
        case applied, revIds,
             previousSeq
    }
}

public struct LiveDocWorkspaceAPI {
    private let client: APIClient
    public func apply() async throws {
        let _: DocApplyResponse = try await client.postWithStatus("doc-workspace/apply", body: body)
    }
    public func applyBatch() async throws {
        let _: DocApplyResponse = try await client.post("doc-workspace/apply-batch", body: body)
    }
}
"""

REMINDER_SWIFT = """\
public struct ReminderWire: Codable, Equatable, Sendable {
    public var id: Int
    public var caseId: Int?
    public var reminderType: String
    public var isCompleted: Bool
    enum CodingKeys: String, CodingKey {
        case id
        case caseId = "case"
        case reminderType
        case isCompleted
    }
}
"""

COURT_SMS_SWIFT = """\
public struct CourtSmsItem: Codable, Equatable, Identifiable, Sendable {
    public var id: Int
    public var receivedAt: String
    public var hasDocuments: Bool
    public var isPendingManual: Bool { false }
}
"""

FINANCE_SWIFT = """\
public struct PaymentIntakeItem: Codable, Equatable, Identifiable, Sendable {
    public var id: Int
    public var sender: String
    public var status: String
}
"""

INVOICE_SWIFT = """\
public struct InvoiceIntakeItem: Codable, Equatable, Identifiable, Sendable {
    public var id: Int
    public var isRed: Bool
    public var status: String
}
"""


def _ok(schema: dict) -> dict:
    return {"responses": {"200": {"description": "OK", "content": {"application/json": {"schema": schema}}}}}


def _array(ref: str) -> dict:
    return {"type": "array", "items": {"$ref": f"#/components/schemas/{ref}"}}


def _ref(name: str) -> dict:
    return {"$ref": f"#/components/schemas/{name}"}


def fixture_openapi() -> dict:
    return {
        "openapi": "3.1.0",
        "paths": {
            "/api/v1/agent/sessions": {
                "get": _ok(_array("SessionOut")), "post": _ok(_ref("SessionOut"))},
            "/api/v1/agent/sessions/{session_id}": {"patch": _ok(_ref("SessionOut"))},
            "/api/v1/agent/sessions/{session_id}/messages": {"post": _ok({"type": "object"})},
            "/api/v1/agent/approvals/pending": {"get": _ok(_array("PendingApprovalOut"))},
            "/api/v1/agent/questions/pending": {
                "get": _ok({"type": "array", "items": {"type": "object", "additionalProperties": True}})},
            "/api/v1/doc-workspace/apply": {"post": _ok(_ref("DocApplySpanOut"))},
            "/api/v1/doc-workspace/apply-batch": {"post": _ok(_ref("DocWriteResultOut"))},
            "/api/v1/reminders/list": {"get": _ok(_array("ReminderOut"))},
            "/api/v1/automation/court-sms": {"get": _ok(_ref("PagedCourtSMSListOut"))},
            "/api/v1/contracts/finance/intake/pending": {"get": _ok(_array("IntakeOut"))},
            "/api/v1/contracts/finance/invoice-intake/pending": {"get": _ok(_array("InvoiceIntakeOut"))},
            "/api/v1/cases/{case_id}/folder-entries": {"get": _ok({"type": "object"})},
            "/api/v1/contracts/{contract_id}/folder-entries": {"get": _ok({"type": "object"})},
            "/api/v1/inbox/messages/{message_id}/archive": {"post": _ok({"type": "object"})},
        },
        "components": {"schemas": {
            "SessionOut": {"type": "object", "properties": {
                "success": {"type": "boolean"}, "goto": {"type": "string"}, "state": {"type": "string"},
                "expires_in": {"type": "integer"}, "message": {"type": "string"}}},
            "PendingApprovalOut": {"type": "object", "properties": {
                "approval_id": {"type": "string"}, "session_id": {"type": "string"},
                "tool_name": {"type": "string"}}},
            "DocApplySpanOut": {"type": "object", "properties": {
                "applied": {"type": "boolean"}, "rev_ids": {"type": "array", "items": {"type": "integer"}}}},
            "DocWriteResultOut": {"type": "object", "properties": {
                "applied": {"type": "boolean"}, "rev_ids": {"type": "array", "items": {"type": "integer"}},
                "comment_ids": {"type": "array", "items": {"type": "integer"}},
                "failures": {"type": "array", "items": {"type": "object"}},
                "previous_seq": {"type": "integer"}}},
            "ReminderOut": {"type": "object", "properties": {
                "id": {"type": "integer"},
                "case": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
                "reminder_type": {"type": "string"}, "reminder_type_label": {"type": "string"},
                "content": {"type": "string"}, "due_at": {"type": "string"}, "is_completed": {"type": "boolean"}}},
            "CourtSMSListOut": {"type": "object", "properties": {
                "id": {"type": "integer"}, "content": {"type": "string"}, "received_at": {"type": "string"},
                "status": {"type": "string"}, "has_documents": {"type": "boolean"},
                "feishu_sent": {"type": "boolean"}, "created_at": {"type": "string"}}},
            "PagedCourtSMSListOut": {"type": "object", "properties": {
                "items": _array("CourtSMSListOut"), "count": {"type": "integer"}}},
            "IntakeOut": {"type": "object", "properties": {
                "id": {"type": "integer"}, "sender": {"type": "string"}, "status": {"type": "string"}}},
            "InvoiceIntakeOut": {"type": "object", "properties": {
                "id": {"type": "integer"}, "is_red": {"type": "boolean"}, "status": {"type": "string"}}},
        }},
    }


class ContractFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        self.swift_dir = self.root / "native" / "apple" / "FachuanKit" / "Sources" / "FachuanKit"
        self.swift_dir.mkdir(parents=True)
        (self.root / "backend" / "apps" / "agent").mkdir(parents=True)
        (self.root / "frontend" / "src" / "features" / "copilot").mkdir(parents=True)
        self.sse_py = self.root / "backend" / "apps" / "agent" / "sse_types.py"
        self.sse_ts = self.root / "frontend" / "src" / "features" / "copilot" / "sse-events.ts"
        self.openapi = self.root / "backend" / "openapi.json"
        for name, text in {
            "TranscriptModels.swift": TRANSCRIPT_SWIFT,
            "Models.swift": MODELS_SWIFT,
            "LiveCopilotAPI.swift": LIVE_COPILOT_SWIFT,
            "MenuBarDomainAPI.swift": MENU_BAR_SWIFT,
            "DocWorkspaceAPI.swift": DOC_WORKSPACE_SWIFT,
            "CaseDeadlineModel.swift": REMINDER_SWIFT,
            "MenuBarCourtSmsModels.swift": COURT_SMS_SWIFT,
            "MenuBarFinanceModels.swift": FINANCE_SWIFT,
            "MenuBarInvoiceModels.swift": INVOICE_SWIFT,
        }.items():
            (self.swift_dir / name).write_text(text, encoding="utf-8")
        self.sse_py.write_text(SSE_PY, encoding="utf-8")
        self.sse_ts.write_text(SSE_TS, encoding="utf-8")
        self.write_openapi(fixture_openapi())

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write_openapi(self, spec: dict) -> None:
        self.openapi.write_text(json.dumps(spec), encoding="utf-8")

    def run_cli(self, *extra: object) -> tuple[int, str]:
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = contract.main(["--repo-root", str(self.root), *[str(a) for a in extra]])
        return code, stdout.getvalue() + stderr.getvalue()


class PureParsingTests(unittest.TestCase):
    def test_path_normalization_and_openapi_template_match(self) -> None:
        self.assertEqual(contract.normalize_swift_api_path("agent/sessions/\\(sessionId)/messages"),
                         "/api/v1/agent/sessions/{param}/messages")
        self.assertEqual(contract.normalize_swift_api_path("/api/v1/cases/\\(ownerId)/folder-file"),
                         "/api/v1/cases/{param}/folder-file")
        self.assertEqual(contract.normalize_swift_api_path("search"), "/api/v1/search")
        self.assertEqual(contract.normalize_swift_api_path("agent/skills/\\(key)"),
                         contract.normalize_openapi_template("/api/v1/agent/skills/{key}"))
        self.assertEqual(contract.normalize_swift_api_path("cases/\\(id)/folder-file?subpath=\\(p)"),
                         "/api/v1/cases/{param}/folder-file")

    def test_camel_to_snake_and_coding_keys_inversion(self) -> None:
        self.assertEqual(contract.camel_to_snake("previousSeq"), "previous_seq")
        self.assertEqual(contract.camel_to_snake("revIds"), "rev_ids")
        self.assertEqual(contract.camel_to_snake("isRed"), "is_red")
        reminder = contract.parse_swift_struct(REMINDER_SWIFT, "ReminderWire")
        self.assertIsNotNone(reminder)
        properties, keys = reminder
        self.assertIn(("caseId", "Int?"), properties)
        self.assertEqual(contract.swift_wire_key("caseId", keys), "case")
        self.assertEqual(contract.swift_wire_key("reminderType", keys), "reminder_type")
        doc = contract.parse_swift_struct(DOC_WORKSPACE_SWIFT, "DocApplyResponse")
        self.assertIsNotNone(doc)
        _, doc_keys = doc
        self.assertEqual(contract.swift_wire_key("previousSeq", doc_keys), "previous_seq")
        self.assertEqual(contract.swift_wire_key("revIds", doc_keys), "rev_ids")

    def test_sse_types_ast_and_ts_parsing_with_inherited_fields(self) -> None:
        events = contract.parse_sse_types_py(SSE_PY)
        self.assertEqual(set(events), {"meta", "delta", "done"})
        meta_fields = {name: required for name, required, _ in events["meta"]["fields"]}
        self.assertEqual(meta_fields, {"session_id": True, "run_id": False, "agent": False})
        done_fields = {name: required for name, required, _ in events["done"]["fields"]}
        self.assertEqual(done_fields["message_id"], False)
        self.assertEqual(contract.parse_sse_types_ts(SSE_TS), ["meta", "delta", "done"])


class ContractCliTests(ContractFixture):
    def test_passing_fixture_exits_0_with_summary_json_and_documented_skips(self) -> None:
        code, out = self.run_cli()
        self.assertEqual(code, 0, out)
        self.assertIn("PASS apple-api-contract", out)
        self.assertIn("sse events=3", out)
        self.assertIn("SKIP 契约模型 AgentSession", out)
        self.assertIn("SKIP 契约模型 PendingQuestion", out)
        code, out = self.run_cli("--json")
        self.assertEqual(code, 0, out)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["errors"], [])
        self.assertEqual(len(payload["skips"]), 2)
        self.assertGreaterEqual(payload["stats"]["restCalls"], 8)
        self.assertGreater(payload["stats"]["contractFields"], 0)

    def test_unresolved_dynamic_rest_path_fails(self) -> None:
        path = self.swift_dir / "LiveCopilotAPI.swift"
        path.write_text(path.read_text(encoding="utf-8") + """
public func dynamicFetch() async throws {
    let dynamicPath = makePath()
    let _: Folder = try await client.get(dynamicPath)
}
""", encoding="utf-8")
        code, out = self.run_cli()
        self.assertEqual(code, 1, out)
        self.assertIn("REST 调用无法静态解析", out)
        self.assertIn("UNRESOLVED_REST_SKIPS", out)

    def test_rest_path_missing_in_openapi_fails(self) -> None:
        path = self.swift_dir / "LiveCopilotAPI.swift"
        path.write_text(path.read_text(encoding="utf-8") + """
public func ghost() async throws {
    let _: JSONValue = try await client.post("agent/ghost", body: body)
}
""", encoding="utf-8")
        code, out = self.run_cli()
        self.assertEqual(code, 1, out)
        self.assertIn("POST /api/v1/agent/ghost 在 openapi.json 不存在", out)

    def test_contract_missing_field_fails(self) -> None:
        spec = fixture_openapi()
        del spec["components"]["schemas"]["IntakeOut"]["properties"]["sender"]
        self.write_openapi(spec)
        code, out = self.run_cli()
        self.assertEqual(code, 1, out)
        self.assertIn("PaymentIntakeItem.sender", out)
        self.assertIn("破坏性缺失", out)
        self.assertIn("'sender'", out)

    def test_contract_array_element_type_mismatch_fails(self) -> None:
        spec = fixture_openapi()
        spec["components"]["schemas"]["DocWriteResultOut"]["properties"]["rev_ids"]["items"] = {"type": "string"}
        self.write_openapi(spec)
        code, out = self.run_cli()
        self.assertEqual(code, 1, out)
        self.assertIn("DocApplyResponse.revIds", out)
        self.assertIn("数组元素类型不兼容", out)

    def test_coding_keys_wrong_raw_value_is_detected(self) -> None:
        reminder = self.swift_dir / "CaseDeadlineModel.swift"
        reminder.write_text(REMINDER_SWIFT.replace('case caseId = "case"', 'case caseId = "case_id"'), encoding="utf-8")
        code, out = self.run_cli()
        self.assertEqual(code, 1, out)
        self.assertIn("ReminderWire.caseId", out)
        self.assertIn("'case_id'", out)

    def test_sse_new_type_and_missing_field_fail(self) -> None:
        self.sse_py.write_text(SSE_PY + """
class BrandNewEvent(_RunScoped):
    type: Literal["brand_new"]
    payload: str

class DeltaExtraEvent(_RunScoped):
    type: Literal["delta"]
    extra_required: str
""", encoding="utf-8")
        self.sse_ts.write_text(SSE_TS.replace("| { type: 'done'", "| { type: 'brand_new'; payload: string }\n  | { type: 'done'"),
                               encoding="utf-8")
        code, out = self.run_cli()
        self.assertEqual(code, 1, out)
        self.assertIn("SSE 事件类型 'brand_new' 在 Swift 源码中未见处理引用", out)
        self.assertIn("SSE brand_new.payload: AgentStreamEvent 未解码该字段", out)
        self.assertIn("SSE delta.extra_required: AgentStreamEvent 未解码该字段", out)

    def test_sse_ts_drift_from_python_source_fails(self) -> None:
        self.sse_ts.write_text(SSE_TS.replace("| { type: 'delta'; content: string }", ""), encoding="utf-8")
        code, out = self.run_cli()
        self.assertEqual(code, 1, out)
        self.assertIn("SSE 前端生成物与 sse_types.py 不同源", out)
        self.assertIn("'delta'", out)


class RealRepositoryGateTests(unittest.TestCase):
    def test_real_repo_contract_gate_passes(self) -> None:
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = contract.main(["--repo-root", str(REPO_ROOT)])
        output = stdout.getvalue() + stderr.getvalue()
        self.assertEqual(code, 0, output)
        self.assertIn("PASS apple-api-contract", output)
        self.assertNotIn("SKIP 契约模型 AgentSession", output)
        self.assertNotIn("SKIP 契约模型 PendingQuestion", output)


if __name__ == "__main__":
    unittest.main()
