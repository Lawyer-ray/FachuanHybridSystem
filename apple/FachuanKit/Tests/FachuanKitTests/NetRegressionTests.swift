import XCTest
@testable import FachuanKit

/// reviewer 发现项的回归测试：嵌套 snake_case 解码、坏帧容错、SSE 401 重放、答案 accepted。
final class NetRegressionTests: XCTestCase {
    override func tearDown() {
        NetMockURLProtocol.reset()
        super.tearDown()
    }

    // MARK: - AgentStreamEvent nested snake_case

    func testCitationsEventDecodesSnakeCaseFields() throws {
        let json = #"""
        {"type":"citations","agent":"pi","citations":[{"cite_no":1,"kind":"statute","ref_id":7,"name":"示例法条","page":3,"chunk_id":9,"text":"原文"}]}
        """#
        let event = try FachuanJSON.decoder().decode(AgentStreamEvent.self, from: Data(json.utf8))
        XCTAssertEqual(event.type, "citations")
        let citations = try XCTUnwrap(event.citations)
        XCTAssertEqual(citations.count, 1)
        XCTAssertEqual(citations[0].citeNo, 1)
        XCTAssertEqual(citations[0].kind, "statute")
        XCTAssertEqual(citations[0].refId, 7)
        XCTAssertEqual(citations[0].page, 3)
        XCTAssertEqual(citations[0].chunkId, 9)
        XCTAssertEqual(citations[0].text, "原文")
    }

    func testQuestionRequestDecodesAllowFlags() throws {
        let json = #"""
        {"type":"question_request","question_id":"q-1","timeout_seconds":30,"questions":[{"id":"q1","question":"选哪个","options":[{"label":"A","description":"甲"}],"allow_freeform":true,"allow_multiple":false,"allow_comment":true}]}
        """#
        let event = try FachuanJSON.decoder().decode(AgentStreamEvent.self, from: Data(json.utf8))
        let questions = try XCTUnwrap(event.questions)
        XCTAssertEqual(questions.count, 1)
        XCTAssertEqual(questions[0].allowFreeform, true)
        XCTAssertEqual(questions[0].allowMultiple, false)
        XCTAssertEqual(questions[0].allowComment, true)
        XCTAssertEqual(questions[0].options?.first?.label, "A")
        XCTAssertEqual(event.timeoutSeconds, 30)
    }

    func testErrorDetailAndUnknownRawAreDecoded() throws {
        let errorJSON = #"""
        {"type":"error","message":"限流","code":"rate_limited","scope":"account","detail":{"retry_after":15,"provider":"acme"}}
        """#
        let error = try FachuanJSON.decoder().decode(AgentStreamEvent.self, from: Data(errorJSON.utf8))
        XCTAssertEqual(error.detail?["retry_after"]?.intValue, 15)
        XCTAssertEqual(error.detail?["provider"]?.stringValue, "acme")

        let unknownJSON = #"""
        {"type":"unknown","raw":{"k":"v"}}
        """#
        let unknown = try FachuanJSON.decoder().decode(AgentStreamEvent.self, from: Data(unknownJSON.utf8))
        XCTAssertEqual(unknown.raw?["k"]?.stringValue, "v")
    }

    // MARK: - SSE tolerance

    func testMalformedTailFrameDoesNotThrow() async throws {
        let payload = "data: {\"type\":\"delta\",\"content\":\"ok\"}\n\ndata: {\"type\":\"delta\",\"content\":\"trunc"
        NetMockURLProtocol.install { _ in
            .sse([Data(payload.utf8)])
        }
        let client = SSEClient(session: NetMockURLProtocol.makeSession())
        let request = URLRequest(url: URL(string: "https://example.test/api/v1/agent/sessions/s-1/messages")!)
        var frames: [SSEFrame] = []
        for try await frame in client.stream(request: request) {
            frames.append(frame)
        }
        XCTAssertEqual(frames.count, 1)
        XCTAssertEqual(frames[0].event.content, "ok")
    }

    func testSSE401RefreshesAndReplaysOnce() async throws {
        let store = NetMockTokenStore(
            access: "expired",
            refreshResult: .success(TokenPair(access: "fresh", refresh: "fresh-refresh"))
        )
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            if request.value(forHTTPHeaderField: "Authorization") == "Bearer fresh" {
                return .sse([Data("data: {\"type\":\"done\",\"session_id\":\"s-1\"}\n\n".utf8)])
            }
            return .json(#"{"detail":"expired"}"#, status: 401)
        }

        let api = LiveCopilotAPI(
            baseURL: URL(string: "https://example.test/api/v1")!,
            tokenStore: store,
            session: NetMockURLProtocol.makeSession()
        )
        let key = UUID().uuidString
        let stream = try await api.sendMessage(
            sessionId: "s-1",
            message: "hi",
            agents: [],
            idempotencyKey: key
        )
        var frames: [SSEFrame] = []
        for try await frame in stream { frames.append(frame) }
        XCTAssertEqual(frames.count, 1)
        XCTAssertEqual(frames[0].event.type, "done")

        let refreshCount = await store.refreshCount
        XCTAssertEqual(refreshCount, 1)
        XCTAssertEqual(recorder.requests.count, 2)
        XCTAssertEqual(recorder.requests.first?.headers["Authorization"], "Bearer expired")
        XCTAssertEqual(recorder.requests.last?.headers["Authorization"], "Bearer fresh")
        let original = try XCTUnwrap(recorder.requests.first?.body)
        XCTAssertEqual(recorder.requests.last?.body, original)
        let payload = try XCTUnwrap(JSONSerialization.jsonObject(with: original) as? [String: String])
        XCTAssertEqual(payload["idempotency_key"], key)
    }

    func testR05ExplicitMessageRetryKeepsExactJSONBytesIncludingModelAndMaterials() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .sse([])
        }
        let api = LiveCopilotAPI(baseURL: URL(string: "https://example.test/api/v1")!,
                                 tokenStore: NetMockTokenStore(access: nil), session: NetMockURLProtocol.makeSession())
        let key = UUID().uuidString
        let text = "核对\n\n[已上传附件：甲.pdf (attachment_id=test-id)]"
        let specs = [AgentSpec(kind: "pi", model: "sample", thinkingLevel: "high")]
        for _ in 0..<2 {
            let stream = try await api.sendMessage(sessionId: "example", message: text, agents: specs, idempotencyKey: key)
            for try await _ in stream { XCTFail("空流没有完成证据") }
        }
        XCTAssertEqual(recorder.requests.count, 2)
        let original = try XCTUnwrap(recorder.requests.first?.body)
        XCTAssertEqual(recorder.requests.last?.body, original)
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: original) as? [String: Any])
        XCTAssertEqual(json["idempotency_key"] as? String, key)
        XCTAssertEqual(json["message"] as? String, text)
        XCTAssertEqual(json["agents"] as? [[String: String]], [["kind": "pi", "model": "sample", "thinking_level": "high"]])
    }

    // MARK: - Store regressions

    @MainActor
    func testAnswerAcceptedWithSuccessFalseRemovesCard() async {
        let mock = NetStateMock()
        await mock.setAnswerReceipt(QuestionAnswerReceipt(success: false, accepted: true, note: "回答已记录，但本轮对话已按超时继续", error: nil))
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        let question = PendingQuestion(questionId: "q-1", sessionId: "s1", questions: [])
        store.questions = [question]
        await store.answer(question: question, answers: [QuestionAnswerItem(id: "q1", selections: ["A"])], skipped: false)
        XCTAssertTrue(store.questions.isEmpty)
        XCTAssertEqual(store.errorMessage, "回答已记录，但本轮对话已按超时继续")
    }

    @MainActor
    func testRateUsesServerProvidedRating() async {
        let mock = NetStateMock()
        let store = CopilotStore(api: mock)
        store.messages = [CopilotMessage(serverId: 5, role: .assistant, content: "答")]
        await store.rate(messageId: 5, rating: "none")
        XCTAssertNil(store.messages[0].rating)
        await store.rate(messageId: 5, rating: "up")
        XCTAssertEqual(store.messages[0].rating, "up")
    }

    @MainActor
    func testUploadFailureRollsBackLocalUserBubble() async {
        let mock = NetStateMock()
        await mock.setUploadError(.http(status: 400, body: "invalid file"))
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        // 用通过本地预检的文件触发服务端拒绝，不能把 .exe 在入口被拦截当作上传回滚成功。
        store.send(text: "带附件", attachments: [
            OutgoingAttachment(filename: "x.pdf", mime: "application/pdf", data: Data([1]))
        ])
        let deadline = Date().addingTimeInterval(3)
        while store.isStreaming && Date() < deadline {
            try? await Task.sleep(nanoseconds: 1_000_000)
        }
        XCTAssertFalse(store.isStreaming)
        let uploads = await mock.uploadCount
        XCTAssertEqual(uploads, 1)
        XCTAssertEqual(store.draft.text, "带附件")
        XCTAssertEqual(store.draft.attachments.map(\.filename), ["x.pdf"])
        XCTAssertTrue(store.messages.isEmpty)
        XCTAssertNotNil(store.errorMessage)
    }
}

// MARK: - Minimal mock

private actor NetStateMock: CopilotAPI {
    private var uploadError: FachuanAPIError?
    private var answerReceipt = QuestionAnswerReceipt(success: true, accepted: true, note: nil, error: nil)
    private var rating = ""

    func setUploadError(_ error: FachuanAPIError?) { uploadError = error }
    func setAnswerReceipt(_ receipt: QuestionAnswerReceipt) { answerReceipt = receipt }

    func listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?) async throws -> [AgentSession] {
        [AgentSession(sessionId: "s1", origin: "chat")]
    }
    func createSession(title: String, agentKind: String?, scope: SessionScope) async throws -> AgentSession { AgentSession(sessionId: "s1") }
    func renameSession(sessionId: String, title: String) async throws -> AgentSession { AgentSession(sessionId: sessionId, title: title) }
    func deleteSession(sessionId: String) async throws -> Int { 1 }
    func fetchHistory(sessionId: String, limit: Int, beforeId: Int?) async throws -> [AgentHistoryMessage] { [] }
    func fetchBackends() async throws -> [BackendOption] { [] }
    func sessionStats(sessionId: String) async throws -> SessionStats {
        SessionStats(outputTokens: 0, inputTokens: 0, cacheReadTokens: 0, cacheWriteTokens: 0,
                     contextUsedTokens: nil, contextTotalTokens: nil, contextPercent: nil)
    }
    func compact(sessionId: String) async throws -> CompactReceipt {
        CompactReceipt(compacted: true, contextUsedTokens: 1, contextTotalTokens: 10)
    }
    func fetchScopeOptions() async throws -> [ScopeOption] { [] }
    func steer(sessionId: String, message: String) async throws -> SteerReceipt {
        SteerReceipt(success: true, disposition: "queued")
    }
    func followUp(sessionId: String, message: String) async throws -> SteerReceipt {
        SteerReceipt(success: true, disposition: "queued")
    }
    func clearQueue(sessionId: String) async throws -> ClearQueueReceipt {
        ClearQueueReceipt(success: true, messages: [])
    }
    func cancelTool(sessionId: String, toolCallId: String) async throws -> ToolCancelReceipt {
        ToolCancelReceipt(ok: true, reason: "", toolCallId: toolCallId)
    }
    func replayEvents(sessionId: String, lastEventId: Int) async throws -> [AgentStreamEvent] { [] }
    func regenerate(sessionId: String, fromMessageId: Int, mode: RegenerateMode, agent: String?) async throws -> AsyncThrowingStream<SSEFrame, Error> {
        AsyncThrowingStream { $0.finish() }
    }
    func sendMessage(sessionId: String, message: String, agents: [AgentSpec], idempotencyKey: String) async throws -> AsyncThrowingStream<SSEFrame, Error> {
        AsyncThrowingStream { $0.finish() }
    }
    func abort(sessionId: String) async throws -> AbortReceipt { AbortReceipt(success: true, disposition: "aborted") }
    func decideApproval(approvalId: String, approved: Bool, reason: String) async throws -> ApprovalDecideResult {
        ApprovalDecideResult(success: true, approved: approved, error: nil)
    }
    func pendingApprovals() async throws -> [PendingApproval] { [] }
    func answerQuestion(questionId: String, answers: [QuestionAnswerItem], skipped: Bool) async throws -> QuestionAnswerReceipt {
        answerReceipt
    }
    func pendingQuestions() async throws -> [PendingQuestion] { [] }
    func rateMessage(messageId: Int, rating: String) async throws -> RatingReceipt {
        self.rating = rating == "none" ? "" : rating
        return RatingReceipt(messageId: messageId, rating: self.rating)
    }
    private(set) var uploadCount = 0
    func uploadAttachment(sessionId: String, filename: String, mime: String, data: Data) async throws -> AttachmentReceipt {
        uploadCount += 1
        if let uploadError { throw uploadError }
        return AttachmentReceipt(attachmentId: "att-1", filename: filename, size: data.count, mime: mime)
    }
}
