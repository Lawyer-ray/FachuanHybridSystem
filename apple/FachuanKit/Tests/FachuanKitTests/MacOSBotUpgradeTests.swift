import Foundation
import XCTest
@testable import FachuanKit

final class MacOSBotUpgradeTests: XCTestCase {
    private actor FakeCreds: RequestCredentials {
        func accessToken() async throws -> String? { "fake-access-token" } // pragma: allowlist secret
        func refreshTokens() async throws -> TokenPair {
            TokenPair(access: "fake-access-2", refresh: "fake-refresh-2") // pragma: allowlist secret
        }
    }

    override func tearDown() {
        NetMockURLProtocol.reset()
        super.tearDown()
    }

    func testFetchFolderFileRejectsUntrustedSubpath() async {
        NetMockURLProtocol.install { req in
            XCTFail("不应发出非法路径请求：\(req.url?.absoluteString ?? "")")
            return NetMockURLProtocol.Stub(statusCode: 200)
        }
        let api = LiveCopilotAPI(
            baseURL: URL(string: "http://127.0.0.1:8002/api/v1")!,
            tokenStore: FakeCreds(),
            session: NetMockURLProtocol.makeSession()
        )
        do {
            _ = try await api.fetchFolderFile(ownerKind: "case", ownerId: 1, subpath: "../secret.pdf")
            XCTFail("应当拒绝路径穿越")
        } catch {
            // 预期拦截
        }
    }

    func testFetchFolderFileFlagsDangerousHTMLAndDecodesPDF() async throws {
        NetMockURLProtocol.install { req in
            let url = req.url!.absoluteString
            if url.contains("evil.html") {
                return NetMockURLProtocol.Stub(
                    statusCode: 200,
                    headers: ["Content-Type": "text/html; charset=utf-8"],
                    chunks: [Data("<script>alert(1)</script>".utf8)]
                )
            }
            return NetMockURLProtocol.Stub(
                statusCode: 200,
                headers: ["Content-Type": "application/pdf", "Last-Modified": "Mon, 21 Dec 2026 01:00:00 GMT"],
                chunks: [Data("%PDF-1.4".utf8)]
            )
        }
        let api = LiveCopilotAPI(
            baseURL: URL(string: "http://127.0.0.1:8002/api/v1")!,
            tokenStore: FakeCreds(),
            session: NetMockURLProtocol.makeSession()
        )
        let html = try await api.fetchFolderFile(ownerKind: "contract", ownerId: 12, subpath: "evil.html")
        XCTAssertTrue(html.isDangerousInline)
        XCTAssertEqual(html.mimeType, "application/octet-stream")

        let pdf = try await api.fetchFolderFile(ownerKind: "case", ownerId: 9, subpath: "材料/起诉状.pdf")
        XCTAssertFalse(pdf.isDangerousInline)
        XCTAssertEqual(pdf.mimeType, "application/pdf")
        XCTAssertEqual(pdf.filename, "起诉状.pdf")
        XCTAssertNotNil(pdf.lastModified)
    }

    func testDecodeWeChatIntakeRecordsAndBots() throws {
        let intakeJSON = """
        {
          "total": 1,
          "items": [{
            "id": 7,
            "message_key": "k-1",
            "username": "wx-test",
            "local_id": 100,
            "file_title": "采购合同V2.docx",
            "file_path": "/tmp/a.docx",
            "file_ext": ".docx",
            "message_timestamp": 1766280000,
            "status": "review_created",
            "client_id": 3,
            "client_name": "示例公司",
            "contract_id": 18,
            "contract_name": "设备采购项目",
            "folder_subpath": "微信来件/采购合同V2.docx",
            "error_message": "",
            "created_at": "2026-12-21T03:00:00+08:00"
          }]
        }
        """
        let page = try FachuanJSON.decoder().decode(WeChatIntakeRecordsPage.self, from: Data(intakeJSON.utf8))
        XCTAssertEqual(page.total, 1)
        XCTAssertEqual(page.items.first?.contractId, 18)
        XCTAssertEqual(page.items.first?.fileTitle, "采购合同V2.docx")

        let botJSON = """
        [{
          "bot_id": "b-1",
          "name": "合同审查专家",
          "agent_kind": "pi",
          "model": "test-model",
          "scope_origin": "contract",
          "scope_ref_id": 18,
          "scope_title": "设备采购项目",
          "approval_tier": "standard",
          "skills": ["contract-review"],
          "instructions": "",
          "is_builtin": false,
          "owner_id": 1,
          "created_at": "2026-12-21T03:00:00+08:00",
          "updated_at": "2026-12-21T03:00:00+08:00"
        }]
        """
        let bots = try FachuanJSON.decoder().decode([AgentBotSummary].self, from: Data(botJSON.utf8))
        XCTAssertEqual(bots.count, 1)
        XCTAssertEqual(bots.first?.name, "合同审查专家")
    }

    @MainActor
    func testSelectBackendResetsUnsupportedThinkingLevel() async throws {
        let json = """
        [
          {"kind":"pi","label":"Pi","description":"","available":true,"reason":"","models":["m1"],"default_model":"m1","thinking_levels":["off","low","high","xhigh","max"]},
          {"kind":"dsh","label":"DSH","description":"","available":true,"reason":"","models":["m2"],"default_model":"m2","thinking_levels":["low","high"]}
        ]
        """
        let backends = try FachuanJSON.decoder().decode([BackendOption].self, from: Data(json.utf8))
        let store = CopilotStore(api: StubCopilotAPI())
        store.backends = backends
        store.selectBackend("pi")
        store.selectThinkingLevel("max")
        XCTAssertEqual(store.selectedThinkingLevel, "max")

        // 切到不支持 max 的后端时必须重置为空，防止发出网关 400
        store.selectBackend("dsh")
        XCTAssertEqual(store.selectedBackend, "dsh")
        XCTAssertEqual(store.selectedModel, "m2")
        XCTAssertEqual(store.selectedThinkingLevel, "")

        // 显式选不支持的 medium 也会被拦截清空
        store.selectThinkingLevel("medium")
        XCTAssertEqual(store.selectedThinkingLevel, "")
    }

    func testMemoryNoteListAndSnapshotWireDecoding() throws {
        let snapJSON = "{\"content\":\"## 团队笔记\\n- 先给结论\"}"
        let snap = try FachuanJSON.decoder().decode(MemorySnapshotResponse.self, from: Data(snapJSON.utf8))
        XCTAssertTrue(snap.content.contains("先给结论"))
    }
}

private struct StubCopilotAPI: CopilotAPI {
    func listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?) async throws -> [AgentSession] { [] }
    func createSession(title: String, agentKind: String?, scope: SessionScope) async throws -> AgentSession {
        AgentSession(sessionId: "s-stub", title: title)
    }
    func renameSession(sessionId: String, title: String) async throws -> AgentSession {
        AgentSession(sessionId: sessionId, title: title)
    }
    func deleteSession(sessionId: String) async throws -> Int { 1 }
    func fetchHistory(sessionId: String, limit: Int, beforeId: Int?) async throws -> [AgentHistoryMessage] { [] }
    func fetchBackends() async throws -> [BackendOption] { [] }
    func sessionStats(sessionId: String) async throws -> SessionStats {
        SessionStats(outputTokens: 0, inputTokens: 0, cacheReadTokens: 0, cacheWriteTokens: 0)
    }
    func compact(sessionId: String) async throws -> CompactReceipt { CompactReceipt(compacted: false) }
    func fetchScopeOptions() async throws -> [ScopeOption] { [] }
    func steer(sessionId: String, message: String) async throws -> SteerReceipt { SteerReceipt(success: false, disposition: "none") }
    func followUp(sessionId: String, message: String) async throws -> SteerReceipt { SteerReceipt(success: false, disposition: "none") }
    func clearQueue(sessionId: String) async throws -> ClearQueueReceipt { ClearQueueReceipt(success: true, messages: []) }
    func cancelTool(sessionId: String, toolCallId: String) async throws -> ToolCancelReceipt { ToolCancelReceipt(ok: false) }
    func replayEvents(sessionId: String, lastEventId: Int) async throws -> [AgentStreamEvent] { [] }
    func sendMessage(sessionId: String, message: String, agents: [AgentSpec], idempotencyKey: String) async throws -> AsyncThrowingStream<SSEFrame, Error> {
        AsyncThrowingStream { $0.finish() }
    }
    func regenerate(sessionId: String, fromMessageId: Int, mode: RegenerateMode, agent: String?) async throws -> AsyncThrowingStream<SSEFrame, Error> {
        AsyncThrowingStream { $0.finish() }
    }
    func abort(sessionId: String) async throws -> AbortReceipt { AbortReceipt(success: false, disposition: "not_running") }
    func decideApproval(approvalId: String, approved: Bool, reason: String) async throws -> ApprovalDecideResult {
        ApprovalDecideResult(success: false, approved: approved)
    }
    func pendingApprovals() async throws -> [PendingApproval] { [] }
    func answerQuestion(questionId: String, answers: [QuestionAnswerItem], skipped: Bool) async throws -> QuestionAnswerReceipt {
        QuestionAnswerReceipt(success: false)
    }
    func pendingQuestions() async throws -> [PendingQuestion] { [] }
    func rateMessage(messageId: Int, rating: String) async throws -> RatingReceipt { RatingReceipt(messageId: messageId, rating: rating) }
    func uploadAttachment(sessionId: String, filename: String, mime: String, data: Data) async throws -> AttachmentReceipt {
        AttachmentReceipt(attachmentId: "a-1", filename: filename, size: data.count, mime: mime)
    }
}
