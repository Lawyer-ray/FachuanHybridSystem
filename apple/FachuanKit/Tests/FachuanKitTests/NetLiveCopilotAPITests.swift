import XCTest
@testable import FachuanKit

final class NetLiveCopilotAPITests: XCTestCase {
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

    func testCreateSessionSendsSnakeCaseAgentKind() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"""
            {"session_id":"s-1","title":"新会话","status":"idle","llm_model":"kimi-2.6","agent_kind":"dsh","created_at":"2026-01-01T00:00:00Z","updated_at":"2026-01-01T00:00:00Z"}
            """#)
        }

        let api = makeAPI()
        let session = try await api.createSession(title: "新会话", agentKind: "dsh")
        XCTAssertEqual(session.sessionId, "s-1")
        XCTAssertEqual(session.agentKind, "dsh")
        XCTAssertEqual(session.llmModel, "kimi-2.6")

        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "POST")
        XCTAssertEqual(request.url?.path, "/api/v1/agent/sessions")
        XCTAssertEqual(request.headers["Authorization"], "Bearer token-1")
        let body = try jsonBody(request)
        XCTAssertEqual(body["title"] as? String, "新会话")
        XCTAssertEqual(body["agent_kind"] as? String, "dsh")
        XCTAssertNil(body["agentKind"])

        _ = try await api.createSession(title: "无后端", agentKind: nil)
        let second = try jsonBody(try XCTUnwrap(recorder.requests.last))
        XCTAssertNil(second["agent_kind"])
        XCTAssertEqual(second["title"] as? String, "无后端")
    }

    func testPendingApprovalsMapsSnakeCaseDTO() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"""
            [{"approval_id":"ap-1","session_id":"s-1","tool_name":"write_file","tool_args":{"path":"合同.docx","count":3,"flags":{"dry_run":true}},"risk_level":"high","created_at":"2026-01-01T00:00:00Z","waiter_dead":false}]
            """#)
        }

        let approvals = try await makeAPI().pendingApprovals()
        XCTAssertEqual(approvals.count, 1)
        let approval = approvals[0]
        XCTAssertEqual(approval.approvalId, "ap-1")
        XCTAssertEqual(approval.sessionId, "s-1")
        XCTAssertEqual(approval.toolName, "write_file")
        XCTAssertEqual(approval.riskLevel, "high")
        XCTAssertEqual(approval.toolArgs["path"]?.stringValue, "合同.docx")
        XCTAssertEqual(approval.toolArgs["count"]?.intValue, 3)
        XCTAssertEqual(approval.toolArgs["flags"]?.objectValue?["dry_run"], .bool(true))

        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "GET")
        XCTAssertEqual(request.url?.path, "/api/v1/agent/approvals/pending")
    }

    func testPendingQuestionsDecodesQuestionSpec() async throws {
        NetMockURLProtocol.install { _ in
            .json(#"""
            [{"question_id":"q-1","session_id":"s-1","questions":[{"id":"q1","question":"选哪个","context":"背景","options":[{"label":"A","description":"方案甲"},{"label":"B","description":""}],"allow_freeform":true,"allow_multiple":false,"allow_comment":true}],"created_at":"2026-01-01T00:00:00Z"}]
            """#)
        }

        let pending = try await makeAPI().pendingQuestions()
        XCTAssertEqual(pending.count, 1)
        XCTAssertEqual(pending[0].questionId, "q-1")
        XCTAssertEqual(pending[0].sessionId, "s-1")
        XCTAssertEqual(pending[0].questions.count, 1)
        let spec = pending[0].questions[0]
        XCTAssertEqual(spec.id, "q1")
        XCTAssertEqual(spec.question, "选哪个")
        XCTAssertEqual(spec.options?.map(\.label), ["A", "B"])
        XCTAssertEqual(spec.allowFreeform, true)
        XCTAssertEqual(spec.allowMultiple, false)
        XCTAssertEqual(spec.allowComment, true)
    }

    func testSendMessageSendsSnakeCaseBodyAndStreamsSSE() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .sse([Data("data: {\"type\":\"done\",\"session_id\":\"s-1\",\"message_id\":9,\"finish_reason\":\"ok\"}\n\n".utf8)])
        }

        let stream = try await makeAPI().sendMessage(
            sessionId: "s-1",
            message: "你好",
            agents: [AgentSpec(kind: "pi", model: "kimi-2.6")],
            idempotencyKey: "idem-1"
        )
        var frames: [SSEFrame] = []
        for try await frame in stream { frames.append(frame) }
        XCTAssertEqual(frames.count, 1)
        XCTAssertEqual(frames[0].event.type, "done")
        XCTAssertEqual(frames[0].event.messageId, 9)

        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "POST")
        XCTAssertEqual(request.url?.path, "/api/v1/agent/sessions/s-1/messages")
        XCTAssertEqual(request.headers["Accept"], "text/event-stream")
        XCTAssertEqual(request.headers["Authorization"], "Bearer token-1")
        let body = try jsonBody(request)
        XCTAssertEqual(body["message"] as? String, "你好")
        XCTAssertEqual(body["idempotency_key"] as? String, "idem-1")
        XCTAssertNil(body["idempotencyKey"])
        let agents = try XCTUnwrap(body["agents"] as? [[String: Any]])
        XCTAssertEqual(agents.count, 1)
        XCTAssertEqual(agents[0]["kind"] as? String, "pi")
        XCTAssertEqual(agents[0]["model"] as? String, "kimi-2.6")
    }

    func testSendMessageOmitsEmptyAgentsAndIdempotencyKey() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .sse([Data("data: {\"type\":\"done\"}\n\n".utf8)])
        }

        let stream = try await makeAPI().sendMessage(
            sessionId: "s-1",
            message: "hi",
            agents: [],
            idempotencyKey: ""
        )
        for try await _ in stream {}
        let body = try jsonBody(try XCTUnwrap(recorder.requests.first))
        XCTAssertEqual(body["message"] as? String, "hi")
        XCTAssertNil(body["agents"])
        XCTAssertNil(body["idempotency_key"])
    }

    func testApprovalQuestionRatingAbortAndDeleteShapes() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            switch (request.httpMethod ?? "", request.url?.path ?? "") {
            case ("POST", "/api/v1/agent/approval/ap-1/decide"):
                return .json(#"{"success":true,"approved":false}"#)
            case ("POST", "/api/v1/agent/question/q-1/answer"):
                return .json(#"{"success":true,"accepted":true,"note":""}"#)
            case ("POST", "/api/v1/agent/messages/9/rating"):
                return .json(#"{"message_id":9,"rating":"up"}"#)
            case ("POST", "/api/v1/agent/sessions/s-1/abort"):
                return .json(#"{"success":true,"disposition":"aborted"}"#)
            case ("DELETE", "/api/v1/agent/sessions/s-1"):
                return .json(#"{"deleted":1}"#)
            default:
                return .json("{}", status: 404)
            }
        }

        let api = makeAPI()
        let decision = try await api.decideApproval(approvalId: "ap-1", approved: false, reason: "不需要")
        XCTAssertEqual(decision, ApprovalDecideResult(success: true, approved: false, error: nil))

        let receipt = try await api.answerQuestion(
            questionId: "q-1",
            answers: [QuestionAnswerItem(id: "q1", selections: ["A"], text: "补充", comment: "备注")],
            skipped: false
        )
        XCTAssertTrue(receipt.success)
        XCTAssertEqual(receipt.accepted, true)

        let rating = try await api.rateMessage(messageId: 9, rating: "up")
        XCTAssertEqual(rating, RatingReceipt(messageId: 9, rating: "up"))

        let abort = try await api.abort(sessionId: "s-1")
        XCTAssertEqual(abort, AbortReceipt(success: true, disposition: "aborted"))

        let deleted = try await api.deleteSession(sessionId: "s-1")
        XCTAssertEqual(deleted, 1)

        let requests = recorder.requests
        let decideBody = try jsonBody(requests[0])
        XCTAssertEqual(decideBody["approved"] as? Bool, false)
        XCTAssertEqual(decideBody["reason"] as? String, "不需要")

        let answerBody = try jsonBody(requests[1])
        XCTAssertEqual(answerBody["skipped"] as? Bool, false)
        let answers = try XCTUnwrap(answerBody["answers"] as? [[String: Any]])
        XCTAssertEqual(answers.first?["id"] as? String, "q1")
        XCTAssertEqual(answers.first?["selections"] as? [String], ["A"])
        XCTAssertEqual(answers.first?["text"] as? String, "补充")
        XCTAssertEqual(answers.first?["comment"] as? String, "备注")

        let ratingBody = try jsonBody(requests[2])
        XCTAssertEqual(ratingBody["rating"] as? String, "up")

        XCTAssertEqual(requests[4].method, "DELETE")
        XCTAssertEqual(requests[4].url?.path, "/api/v1/agent/sessions/s-1")
    }
}
