import XCTest
@testable import FachuanKit

/// 审计 R1 契约回归：
/// - P2-6：`LiveCopilotAPI.createSession` 携带 `bot_id`（后端 `SessionIn.bot_id`）；空/空白/未传
///   时不发送该键（保持裸会话历史行为）；经 `any CopilotAPI` 存在类型调用时也能走到四参实现；
///   `BotScopedSessionCreating` 可选协议让旧三参 mock 零改动继续工作。
/// - P2-9：`GET /agent/approvals/pending` 的 `needs_second_confirmation` 解码透传；
///   旧后端没有该键时回落 `false`，不炸解码。
final class NetLiveCopilotAPIContractTests: XCTestCase {
    override func tearDown() {
        NetMockURLProtocol.reset()
        super.tearDown()
    }

    private func makeAPI(store: NetMockTokenStore = NetMockTokenStore(access: "token-1")) -> LiveCopilotAPI {
        LiveCopilotAPI(
            baseURL: URL(string: "https://example.test/api/v1")!,
            tokenStore: store,
            session: NetMockURLProtocol.makeSession()
        )
    }

    private func jsonBody(_ request: NetRecordedRequest) throws -> [String: Any] {
        let body = try XCTUnwrap(request.body)
        return try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
    }

    private func sessionJSON(botId: String? = nil) -> String {
        let botField = botId.map { "\"bot_id\":\"\($0)\"," } ?? ""
        return #"""
        {"session_id":"s-1","title":"","status":"idle","llm_model":"kimi-2.6","agent_kind":"pi","origin":"chat",\#(botField)"created_at":"2026-01-01T00:00:00Z","updated_at":"2026-01-01T00:00:00Z"}
        """#
    }

    // MARK: - P2-6 createSession bot_id

    func testCreateSessionSendsBotIdInSnakeCase() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(self.sessionJSON(botId: "b-1"))
        }

        let session = try await makeAPI().createSession(
            title: "", agentKind: "pi", scope: .chat, botId: "b-1"
        )
        XCTAssertEqual(session.botId, "b-1")

        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "POST")
        XCTAssertEqual(request.url?.path, "/api/v1/agent/sessions")
        let body = try jsonBody(request)
        XCTAssertEqual(body["bot_id"] as? String, "b-1")
        XCTAssertNil(body["botId"], "契约是 snake_case：不能把 Swift 属性名原样上行")
        XCTAssertEqual(body["origin"] as? String, "chat")
    }

    func testCreateSessionOmitsBotIdWhenNilEmptyOrWhitespace() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(self.sessionJSON())
        }
        let api = makeAPI()

        _ = try await api.createSession(title: "裸会话", agentKind: nil, scope: .chat, botId: nil)
        _ = try await api.createSession(title: "空串", agentKind: nil, scope: .chat, botId: "")
        _ = try await api.createSession(title: "空白", agentKind: nil, scope: .chat, botId: "   ")
        // 旧三参入口（既有调用方）等价于 botId: nil
        _ = try await api.createSession(title: "三参", agentKind: "dsh", scope: .chat)

        XCTAssertEqual(recorder.requests.count, 4)
        for (index, title) in ["裸会话", "空串", "空白", "三参"].enumerated() {
            let body = try jsonBody(recorder.requests[index])
            XCTAssertEqual(body["title"] as? String, title)
            XCTAssertNil(body["bot_id"], "\(title)：空/空白/未传不能发送 bot_id（否则后端 404 Bot 不存在）")
        }
    }

    func testCreateSessionWithBotIdTrimsWhitespaceAndKeepsScope() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(self.sessionJSON(botId: "b-case"))
        }

        _ = try await makeAPI().createSession(
            title: "", agentKind: nil,
            scope: SessionScope(kind: .caseGroup, refId: 7, title: "设备采购"),
            botId: "  b-case  "
        )
        let body = try jsonBody(try XCTUnwrap(recorder.requests.first))
        XCTAssertEqual(body["bot_id"] as? String, "b-case")
        XCTAssertEqual(body["origin"] as? String, "case")
        XCTAssertEqual(body["case_id"] as? Int, 7)
        XCTAssertNil(body["contract_id"])
    }

    func testCreateSessionWithBotIdDispatchesThroughExistentialCopilotAPI() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(self.sessionJSON(botId: "b-exist"))
        }
        // 调用方（CopilotStore）持有 `any CopilotAPI`：协议扩展必须运行时下探到 `BotScopedSessionCreating`，
        // 否则四参调用会落到三参默认实现、静默把 bot_id 丢掉（假切换复发）。
        let api: any CopilotAPI = makeAPI()
        let session = try await api.createSession(title: "", agentKind: nil, scope: .chat, botId: "b-exist")
        XCTAssertEqual(session.botId, "b-exist")
        let body = try jsonBody(try XCTUnwrap(recorder.requests.first))
        XCTAssertEqual(body["bot_id"] as? String, "b-exist")
    }

    // MARK: - P2-9 pendingApprovals needs_second_confirmation

    func testPendingApprovalsMapsNeedsSecondConfirmationTrueFalseAndMissing() async throws {
        NetMockURLProtocol.install { _ in
            .json(#"""
            [
              {"approval_id":"ap-critical","session_id":"s-1","tool_name":"mcp__fachuan__clear_all_data","tool_args":{},"risk_level":"critical","needs_second_confirmation":true,"created_at":"2026-01-01T00:00:00Z","waiter_dead":false},
              {"approval_id":"ap-high","session_id":"s-1","tool_name":"mcp__fachuan__delete_case","tool_args":{"case_id":1},"risk_level":"high","needs_second_confirmation":false,"created_at":"2026-01-01T00:00:00Z","waiter_dead":false},
              {"approval_id":"ap-legacy","session_id":"s-1","tool_name":"mcp__fachuan__update_case","tool_args":{},"risk_level":"high","created_at":"2026-01-01T00:00:00Z","waiter_dead":false}
            ]
            """#)
        }

        let approvals = try await makeAPI().pendingApprovals()
        XCTAssertEqual(approvals.map(\.approvalId), ["ap-critical", "ap-high", "ap-legacy"])
        // 服务端标记 true → 透传（不再硬编码 false）
        XCTAssertTrue(approvals[0].needsSecondConfirmation)
        // 服务端明确 false → false
        XCTAssertFalse(approvals[1].needsSecondConfirmation)
        // 旧后端没有该键 → 回落 false，解码不炸（`ApprovalCardModel` 仍有 critical 补偿）
        XCTAssertFalse(approvals[2].needsSecondConfirmation)
        // 既有字段不受影响
        XCTAssertEqual(approvals[0].riskLevel, "critical")
        XCTAssertEqual(approvals[1].toolArgs["case_id"]?.intValue, 1)
        XCTAssertEqual(approvals[0].waiterDead, false)
    }

    func testPendingApprovalsNeedsSecondConfirmationFeedsApprovalCardModel() throws {
        // 非 critical 但服务端明确要求二次确认（若后端未来调整策略）→ 卡片必须提示再确认。
        let approval = PendingApproval(
            approvalId: "ap-1", sessionId: "s-1", toolName: "mcp__fachuan__delete_case",
            riskLevel: "high", needsSecondConfirmation: true
        )
        let model = ApprovalCardModel(approval: approval)
        XCTAssertTrue(model.needsSecondConfirmation)
        // 现状补偿仍生效：critical + needsSecondConfirmation=false（如旧后端）→ 也需二次确认。
        let legacyCritical = PendingApproval(
            approvalId: "ap-2", sessionId: "s-1", toolName: "mcp__fachuan__delete_case",
            riskLevel: "critical", needsSecondConfirmation: false
        )
        XCTAssertTrue(ApprovalCardModel(approval: legacyCritical).needsSecondConfirmation)
    }
}
